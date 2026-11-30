"""T83 (c): the offline re-baseline's OCR filter, gold scope and network block. No model calls."""
from __future__ import annotations

import importlib.util
import os
import socket
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "t83_no_ocr_rebaseline.py"


@pytest.fixture(scope="module")
def t83():
    spec = importlib.util.spec_from_file_location("t83_no_ocr_rebaseline", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _state():
    return {
        "claims": [
            {"claim_id": "c1", "claim_text": "speech", "source_segment_ids": ["t1", "t2"]},
            {"claim_id": "c2", "claim_text": "card", "source_segment_ids": ["o1", "o2"]},
            {"claim_id": "c3", "claim_text": "both", "source_segment_ids": ["t3", "o3"]},
            {"claim_id": "c10", "claim_text": "speech, stance read the card", "source_segment_ids": ["t4"]},
        ],
        "stance_results": {"c1": {"stance_segment_ids": ["t1"]}, "c2": {"stance_segment_ids": ["o1"]},
                           "c3": {"stance_segment_ids": ["t3"]}, "c10": {"stance_segment_ids": ["t4", "o9"]}},
        "claim_contexts": {"c1": {"subject": {"segment_ids": ["o4"]}}},
        "verification_results": {"c1": {}, "c2": {}, "c3": {}, "c10": {}},
        "critic_results": {"c2": {}},
        "claim_roles": {"c2": {"selected": True}},
        "video_frame": {"frame": "promoting", "segment_ids": ["t1", "o1"]},
        "video_topic": {"text": "x", "segment_ids": ["t1"]},
        "final_result": {"claim_ids": ["c2"]},
    }


def test_drop_ocr_removes_only_ocr_only_claims(t83):
    state = _state()
    out, info = t83.drop_ocr(state)
    assert [c["claim_id"] for c in out["claims"]] == ["c1", "c3", "c10"]
    for key in ("stance_results", "verification_results", "critic_results", "claim_roles"):
        assert "c2" not in out[key]
    assert info["ocr_only_dropped"] == ["c2"] and info["mixed_kept"] == ["c3"]
    assert info["answers_cite_ocr"] == {"c1": ["o4"], "c10": ["o9"]}
    assert info["frame_cites_ocr"] == ["o1"] and info["topic_cites_ocr"] == []
    assert len(state["claims"]) == 4 and "c2" in state["stance_results"]  # input not modified


def test_segment_ids_are_read_strictly(t83):
    assert t83.is_ocr_segment("o12") and not t83.is_ocr_segment("t12")
    assert not t83.is_ocr_segment("other") and not t83.is_ocr_segment("o")
    assert t83.claim_origin({"source_segment_ids": []}) == "speech"


def test_scoped_gold_drops_screen_claims_and_rederives(t83):
    row = {"video_level_label": "MISINFO"}
    claims = [{"claim_id": "c1", "claim_source": "screen", "speaker_stance": "ENDORSES", "claim_verdict": "CONTRADICTED"},
              {"claim_id": "c2", "claim_source": "both", "speaker_stance": "ENDORSES", "claim_verdict": "SUPPORTED"}]
    g = t83.scoped_gold(row, claims)
    assert g["screen_only"] == ["c1"] and [c["claim_id"] for c in g["claims"]] == ["c2"]
    assert (g["labelled"], g["scored"]) == ("MISINFO", "NO_MISINFO")
    same = t83.scoped_gold(row, claims[1:])
    assert same["scored"] == "MISINFO" and same["screen_only"] == []  # labelled gold kept as is


def test_no_network_blocks_sockets_and_hides_keys(t83, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    with t83.no_network():
        assert "ANTHROPIC_API_KEY" not in os.environ and "OPENAI_API_KEY" not in os.environ
        with pytest.raises(t83.NetworkBlocked):
            socket.getaddrinfo("api.anthropic.com", 443)
        s = socket.socket()
        try:
            with pytest.raises(t83.NetworkBlocked):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()
    assert os.environ["ANTHROPIC_API_KEY"] == "dummy"
    assert socket.getaddrinfo is not None and socket.socket.connect.__name__ != "refuse"


def test_t80_source_runs_as_if_in_scripts(t83):
    mod = t83.load_t80("from pathlib import Path\nHERE = Path(__file__).resolve().parent\nX = 1\n")
    assert mod.X == 1 and mod.HERE == SCRIPT.parent


def test_paid_rerun_classification(t83):
    base = {"speech": {"usable": True}, "ocr_segments_in_input": 5, "screen_only_gold": [],
            "ocr": {"ocr_only_dropped": [], "mixed_kept": [], "answers_cite_ocr": {}, "frame_cites_ocr": []},
            "with_ocr": {"v1": {"label": "MISINFO", "deciding": ["c1"]}},
            "no_ocr": {"v1": {"label": "MISINFO", "deciding": ["c1"]}}}
    assert t83.paid_rerun_need(base, ["v1"])["verdict"].startswith("paid re-run advised")
    lean = {**base, "ocr": {**base["ocr"], "mixed_kept": ["c1"]}}
    assert t83.paid_rerun_need(lean, ["v1"])["verdict"] == "paid re-run needed"
    assert t83.paid_rerun_need({**base, "ocr_segments_in_input": 0}, ["v1"])["verdict"].startswith("exact")
    silent = {**base, "speech": {"usable": False}}
    assert t83.paid_rerun_need(silent, ["v1"])["reasons"] == ["out_of_scope:no_audio"]
