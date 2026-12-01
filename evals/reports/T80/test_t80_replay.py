"""Tests for backend/scripts/t80_v2_attribution_replay.py (T80). No model calls, no network.

Run from backend/:  python -m pytest ../evals/reports/T80/test_t80_replay.py
(kept next to the report, outside app/tests, because T80 changes no product code; CI does not
collect it).
"""
from __future__ import annotations

import importlib.util
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))

_spec = importlib.util.spec_from_file_location("t80", BACKEND / "scripts" / "t80_v2_attribution_replay.py")
t80 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t80)

from app.core.graph import routing as rt  # noqa: E402
from app.core.graph import verifier as vf  # noqa: E402
from app.core.graph.state import (  # noqa: E402
    ClaimRole,
    GraphClaim,
    Stance,
    StanceResult,
    Verdict,
    VerificationResult,
    initial_state,
)


def _vr(cid: str, verdict: Verdict, lims=(), expl="text", sup=(), con=()) -> VerificationResult:
    return VerificationResult(claim_id=cid, verdict=verdict, explanation=expl, limitations=list(lims),
                              supporting_evidence_ids=list(sup), contradicting_evidence_ids=list(con))


def _state(claims: dict[str, tuple[str, Stance, Verdict]]):
    """claims: cid -> (role, stance, verdict)."""
    s = initial_state(job_id="j80", video_id="v80", media_uri="mem://v80", pipeline_version="test")
    s.update(
        claims=[GraphClaim(claim_id=c, claim_text=f"claim {c}", claim_category="unknown", source_segment_ids=["t1"],
                           start_seconds=0.0, end_seconds=1.0) for c in claims],
        stance_results={c: StanceResult(claim_id=c, stance=st, stance_segment_ids=["t1"]) for c, (_, st, _) in claims.items()},
        verification_results={c: _vr(c, v) for c, (_, _, v) in claims.items()},
        claim_roles={c: ClaimRole(claim_id=c, role=role, check_worthy=True, selected=True, rank=i)
                     for i, (c, (role, _, _)) in enumerate(claims.items(), start=1)},
        retrieval_attempts={c: 1 for c in claims},
    )
    return s


def test_raw_verdict_undoes_both_adjustments_and_nothing_else():
    mixed = _vr("c1", Verdict.MIXED, ["evidence_conflict:material", "verdict_adjusted:contradicted_to_mixed"],
                expl=vf.MIXED_PREFIX + "body", sup=["a"], con=["b"])
    out = t80.raw_verdict(mixed)
    assert out.verdict == Verdict.CONTRADICTED and out.explanation == "body"
    assert out.limitations == ["evidence_conflict:material"]
    na = _vr("c2", Verdict.INSUFFICIENT_EVIDENCE, ["evidence_conflict:none", "evidence_not_applicable:different_population",
                                                   "verdict_adjusted:contradicted_to_insufficient"],
             expl=vf.NOT_APPLICABLE_PREFIX + "body", con=["b"])
    out = t80.raw_verdict(na)
    assert out.verdict == Verdict.CONTRADICTED and out.contradicting_evidence_ids == ["b"]
    assert vf.verdict_adjustment_of(out.limitations) is None
    plain = _vr("c3", Verdict.MIXED, ["evidence_conflict:material"])
    assert t80.raw_verdict(plain) is plain  # the model's own MIXED is not undone


def test_raw_verdict_is_inverse_of_the_post_check():
    """Undoing what apply_v5_post_check did gives back the model's CONTRADICTED verdict."""
    model = _vr("c1", Verdict.CONTRADICTED, expl="body", sup=["a"], con=["b"])
    adjusted = vf.apply_v5_post_check(model, [], evidence_conflict="material", evidence_context="matches")
    assert adjusted.verdict == Verdict.MIXED
    back = t80.raw_verdict(adjusted)
    assert back.verdict == model.verdict and back.explanation == model.explanation


def test_no_network_blocks_and_restores(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    before = socket.socket.connect
    with t80.no_network():
        with pytest.raises(t80.NetworkBlocked):
            socket.create_connection(("example.com", 443), timeout=1)
        import os
        assert "ANTHROPIC_API_KEY" not in os.environ
    assert socket.socket.connect is before
    import os
    assert os.environ["ANTHROPIC_API_KEY"] == "dummy"


def test_policy_restores_every_switch():
    before = rt.current_label_policy()
    with t80.policy("v2", CENTRAL_AGGREGATION=False):
        assert rt.CENTRAL_AGGREGATION is False and rt.CLAIM_SELECTION is True and rt.VERIFY_V5 is True
    assert rt.current_label_policy() == before and rt.matching_label_policy() == "v1"


def test_aggregation_off_lets_a_quoted_refuted_claim_decide():
    """The v23 mechanism: a refuted myth tagged quoted_or_opposing decides only with R1."""
    s = _state({"c1": ("quoted_or_opposing", Stance.REFUTES, Verdict.CONTRADICTED)})
    assert t80.judge_under(s, "v2")["label"] == "CANNOT_RECOGNIZE"
    r1 = t80.judge_under(s, "v2", CENTRAL_AGGREGATION=False)
    assert (r1["label"], r1["deciding"]) == ("DEBUNKING", ["c1"])
    assert r1["deciding_detail"] == [["c1", "quoted_or_opposing", "REFUTES", "CONTRADICTED"]]
    assert t80.judge_under(s, "v1")["label"] == "DEBUNKING"


def test_selection_switch_does_not_change_the_judge():
    """R2 == R1: CLAIM_SELECTION is not read by the judge or the review rule."""
    s = _state({"c1": ("thesis_or_recommendation", Stance.ENDORSES, Verdict.SUPPORTED),
                "c2": ("aside", Stance.ENDORSES, Verdict.CONTRADICTED)})
    r1 = t80.judge_under(s, "v2", CENTRAL_AGGREGATION=False)
    r2 = t80.judge_under(s, "v2", CENTRAL_AGGREGATION=False, CLAIM_SELECTION=False)
    assert r1 == r2 and r1["label"] == "MISINFO"


def test_gold_all_fills_unselected_matched_claims_only():
    s = _state({"c1": ("thesis_or_recommendation", Stance.ENDORSES, Verdict.INSUFFICIENT_EVIDENCE)})
    s["claims"] = [*s["claims"], GraphClaim(claim_id="c2", claim_text="claim c2", claim_category="unknown",
                                            source_segment_ids=["t1"], start_seconds=0.0, end_seconds=1.0)]
    s["stance_results"]["c2"] = StanceResult(claim_id="c2", stance=Stance.ENDORSES, stance_segment_ids=["t1"])
    gold = {"g1": {"claim_verdict": "SUPPORTED", "speaker_stance": "ENDORSES"},
            "g2": {"claim_verdict": "CONTRADICTED", "speaker_stance": "ENDORSES"}}
    out = t80.gold_all(s, {"c1": {"gold": "g1"}, "c2": {"gold": "g2"}}, gold)
    assert out["verification_results"]["c1"].verdict == Verdict.SUPPORTED
    assert out["verification_results"]["c2"].verdict == Verdict.CONTRADICTED
    assert "c2" not in s["verification_results"]  # input untouched


def _t78_available() -> bool:
    return subprocess.run(["git", "rev-parse", "--verify", "-q", t80.T78_REF], cwd=REPO,
                          capture_output=True).returncode == 0


@pytest.mark.skipif(not _t78_available(), reason="origin/eval/T78 not fetched")
def test_r0_reproduces_t78_on_v23_and_v87():
    recs = t80.load_t78(None)
    gold_rows, claims = t80.t67.tune_rows()
    for vid in ("v23", "v87"):
        assert gold_rows[vid]["split"] == "tune"
        with t80.no_network():
            row = t80.replay_video(recs[vid], gold_rows[vid], [c for c in claims if c["video_id"] == vid])
        assert t80.check_r0(row) == []
    assert rt.matching_label_policy() == "v1"
