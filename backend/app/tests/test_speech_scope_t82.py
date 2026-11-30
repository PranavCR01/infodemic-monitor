"""T82: no-audio videos get an explicit out-of-scope result (design §2, §11).

The rule (``app.core.extraction.speech_scope.has_usable_speech``), the graph's
short-circuit behind ``routing.NO_AUDIO_OUT_OF_SCOPE`` (no model call, OCR never decides),
the judge / validation / review outcome, the reason wording, and the threshold on the
golden set's TUNE split (the test split is never read). No model or network call.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from app.core.extraction import speech_scope as ss
from app.core.extraction.speech_scope import NO_AUDIO_REASON, has_usable_speech
from app.core.graph import routing as r
from app.core.graph.builder import compile_graph, run_config
from app.core.graph.nodes import SampleVideo, make_stub_nodes
from app.core.graph.state import FinalClassification, OcrSegment, TranscriptSegment, initial_state
from app.core.schemas.pipeline import FusionResult, MisinfoLabel
from app.services.review_reasons import parse_reason

REPO = Path(__file__).resolve().parents[3]
DATASET = REPO / "research" / "claim-level" / "dataset"


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setattr(r, "NO_AUDIO_OUT_OF_SCOPE", True)


def seg(text: str, start: float = 0.0, end: float = 3.0, sid: str = "t1") -> TranscriptSegment:
    return TranscriptSegment(segment_id=sid, start=start, end=end, text=text)


# ------------------------------------------------------------------ the rule


def test_public_names_t83_imports():
    assert NO_AUDIO_REASON == "out_of_scope:no_audio"
    from app.core.extraction.speech_scope import has_usable_speech as f  # T83 imports this by name

    assert f([], None) is False and f(["Vaccines cause autism."]) is True


@pytest.mark.parametrize("segments", [None, [], [""], ["   "]])
def test_no_segments_is_not_usable(segments):
    assert has_usable_speech(segments) is False


@pytest.mark.parametrize("texts", [
    ["[Music]"], ["♪♪"], ["♪ ♪ ♪"], ["(applause)"], ["*laughs*"], ["[Music]", "(upbeat music)", "♪"],  # music-only
    ["..."], ["Hmm."], ["Oh."],                                                                       # near-silent
])
def test_music_only_and_near_silent_audio_is_not_usable(texts):
    assert has_usable_speech(texts, 30.0) is False
    assert has_usable_speech(texts) is False


@pytest.mark.parametrize("texts", [
    ["You"],                                                   # tune v110: one "You" over music
    ["Thank you."], ["Thank you. Thank you. Thank you."],      # "Thank you." on silence, repeated
    ["Thanks for watching!"] * 5,                              # one line looped over silence
    ["you you you you you you you"],                           # repeated tokens
    ["I'm sorry, I'm sorry, I'm sorry, I'm sorry, I'm sorry"],
    ["Subtitles by the Amara.org community"],
    ["Sous-titres réalisés par la communauté d'Amara.org"],
    ["ご視聴ありがとうございました"], ["Продолжение следует..."], ["Gracias."],
    ["Thank you.", "you", "Bye."],
    ["la la la la la la la la"],                               # a loop of one word: 1 distinct word
])
def test_whisper_hallucination_on_silence_is_not_usable(texts):
    assert has_usable_speech(texts) is False


def test_very_low_word_rate_is_not_usable_only_when_the_length_is_known():
    words = ["Okay let's go now."]  # 4 words: enough on their own
    assert has_usable_speech(words) is True
    assert has_usable_speech(words, 60.0) is True           # 4 a minute
    assert has_usable_speech(words, 120.0) is False         # 2 a minute: stray words on a silent video
    assert has_usable_speech(words, 0.0) is True            # unknown length is not a length


@pytest.mark.parametrize("text", [
    "Vaccines cause autism.",                       # 3 words: the shortest claim; stays in scope
    "Garlic cures cancer, eat it daily.",
    "Thank you doctor, garlic cures colds.",        # a silence phrase inside real speech is speech
])
def test_very_short_real_speech_stays_in_scope(text):
    assert has_usable_speech([text]) is True
    assert has_usable_speech([text], 30.0) is True


def test_two_words_are_below_the_minimum():
    assert ss.MIN_CONTENT_WORDS == 3
    assert has_usable_speech(["Bleach cures."]) is False


@pytest.mark.parametrize("text", [
    "El ajo cura el cáncer.",                       # Spanish
    "Le citron guérit le cancer.",                  # French
    "लहसुन कैंसर ठीक करता है",                         # Hindi (combining vowel signs kept)
    "الثوم يعالج السرطان",                            # Arabic
    "大蒜可以治愈癌症",                                # Chinese: no spaces, counted by characters
    "ニンニクはがんを治す",                            # Japanese
    "กระเทียมรักษามะเร็งได้",                         # Thai
])
def test_non_english_speech_stays_in_scope(text):
    assert has_usable_speech([text]) is True


def test_segments_may_be_models_dicts_or_strings():
    t = "Drinking hot water every morning cures the flu."
    assert has_usable_speech([seg(t)]) is True
    assert has_usable_speech([{"start": 0, "end": 3, "text": t}]) is True
    assert has_usable_speech([t]) is True
    assert has_usable_speech([seg("You"), {"text": "Thank you."}, "[Music]"]) is False


# ------------------------------------------------------------------ tune data


def test_threshold_on_tune_split_catches_only_videos_without_speech():
    """The threshold's evidence (evals/reports/T82): on the 55 TUNE videos it marks exactly
    the four that annotators describe as having no speech, and none with real speech.
    Test-split files are never opened."""
    rows = [row for row in csv.DictReader((DATASET / "videos.csv").open()) if row["split"] == "tune"]
    assert rows and all(row["split"] == "tune" for row in rows)
    assert len(rows) == 55
    out = set()
    for row in rows:
        t = json.loads((DATASET / "transcripts" / f"{row['video_id']}.json").read_text())["transcript"]
        assert t is not None
        if not has_usable_speech(t["segments"], t.get("duration_seconds")):
            out.add(row["video_id"])
        if not has_usable_speech(t["segments"]):
            out.add(row["video_id"])  # without the length (production today) the set is the same
    assert out == {"v100", "v110", "v144", "v146"}


# ------------------------------------------------------------------ graph


def _run(transcript, *, ocr=None, extra=None):
    nodes = make_stub_nodes()
    called: list[str] = []

    def tracked(name, fn):
        def wrapped(state):
            called.append(name)
            return fn(state)
        return wrapped

    for name in (r.EXTRACT_CLAIMS, r.ANALYZE_STANCE, r.PLAN_RETRIEVAL, r.RETRIEVE_EVIDENCE,
                 r.RERANK_EVIDENCE, r.VERIFY_CLAIMS, r.CRITIQUE_VERIFICATION):
        nodes[name] = tracked(name, nodes[name])
    nodes[r.TRANSCRIBE_AUDIO] = lambda s: {"transcript_segments": list(transcript)}
    if ocr is not None:
        nodes[r.EXTRACT_OCR] = lambda s: {"ocr_segments": list(ocr)}
    g = compile_graph(nodes)
    state = g.invoke(initial_state(job_id="j", video_id="v", media_uri="x", pipeline_version="p", **(extra or {})),
                     run_config("j"))
    return state, called


def _sha(state) -> str:
    def enc(v):
        return v.model_dump(mode="json") if hasattr(v, "model_dump") else str(v)
    return hashlib.sha256(json.dumps(state, default=enc, sort_keys=True).encode()).hexdigest()


def test_switch_is_on_by_lead_decision_and_is_not_a_label_policy():
    # Lead decision 2026-11-29: videos with no audio are out of scope.
    assert r.NO_AUDIO_OUT_OF_SCOPE is True
    assert all("NO_AUDIO_OUT_OF_SCOPE" not in v for v in r.LABEL_POLICIES.values())
    assert all(name != "NO_AUDIO_OUT_OF_SCOPE" for _, name, _ in r.LABEL_POLICY_SWITCHES)


def test_switch_off_no_speech_runs_as_before(monkeypatch):
    monkeypatch.setattr(r, "NO_AUDIO_OUT_OF_SCOPE", False)
    state, called = _run([])
    assert r.EXTRACT_CLAIMS in called  # unchanged: extraction still runs on whatever there is
    assert state["final_result"].decision_rule != NO_AUDIO_REASON


def test_switch_on_does_not_change_a_video_with_speech(monkeypatch):
    monkeypatch.setattr(r, "NO_AUDIO_OUT_OF_SCOPE", False)
    off, called_off = _run(SampleVideo().transcript)
    monkeypatch.setattr(r, "NO_AUDIO_OUT_OF_SCOPE", True)
    on, called_on = _run(SampleVideo().transcript)
    assert _sha(on) == _sha(off) and called_on == called_off


def test_switch_on_no_speech_short_circuits_with_no_model_step(switch_on):
    # On-screen text is present (a claim card) and must not decide anything.
    ocr = [OcrSegment(segment_id="o1", start=0, end=4, text="HOT WATER CURES THE FLU", confidence=0.99)]
    state, called = _run([seg("You", 1.0, 3.0)], ocr=ocr, extra={"video_duration_seconds": 30.0})
    assert called == []  # no extraction, stance, retrieval, verification or critic
    f: FinalClassification = state["final_result"]
    assert f.classification == MisinfoLabel.CANNOT_RECOGNIZE
    assert f.decision_rule == NO_AUDIO_REASON
    assert f.explanation == "This video has no speech, so it is outside what the monitor analyses."
    assert f.claim_ids == [] and f.evidence_ids == [] and f.review_flags == [] and f.model is None
    assert state["validation_errors"] == []
    assert state["requires_human_review"] is False and state["review_reasons"] == []
    assert "claims" not in state or state["claims"] == []


def test_judge_keeps_claims_of_a_run_that_already_extracted_them(switch_on):
    """A run resumed from a checkpoint taken before the switch was turned on keeps its
    claims: the judge only gives the out-of-scope result when nothing was extracted."""
    from app.core.graph.judge import judge
    from app.core.graph.state import GraphClaim

    claim = GraphClaim(claim_id="c1", claim_text="x", claim_category="other", source_segment_ids=["t1"],
                       start_seconds=0, end_seconds=1)
    state = {"video_id": "v", "transcript_segments": [], "claims": [claim]}
    final, _ = judge(state)
    assert final.decision_rule != NO_AUDIO_REASON
    final, _ = judge({"video_id": "v", "transcript_segments": []})
    assert final.decision_rule == NO_AUDIO_REASON


def test_state_without_a_transcript_is_unknown_not_silent(switch_on):
    """Replays of stored states that did not keep the transcript are judged as before."""
    from app.core.graph.judge import judge

    assert ss.out_of_scope_no_audio({"video_id": "v"}) is False
    final, _ = judge({"video_id": "v"})
    assert final.decision_rule == "no_claims"


def test_validation_rejects_a_wrong_label_for_a_video_without_speech(switch_on):
    from app.core.graph import validation as val

    bad = FinalClassification(video_id="v", classification=MisinfoLabel.NO_MISINFO, claim_ids=[], evidence_ids=[],
                              explanation="x", decision_rule="no_claims")
    issues = val.check_consistency({"video_id": "v", "transcript_segments": [], "final_result": bad})
    assert issues and "no usable speech" in issues[0].message


# ------------------------------------------------------------------ provider (no model spend)


def test_graph_provider_spends_nothing_on_a_video_without_speech(switch_on):
    from app.tests.test_graph_integration import FakeSingleCall, ScriptedClient, make_provider

    client, single = ScriptedClient(), FakeSingleCall()
    provider = make_provider(client, fallback=single)
    fusion = FusionResult(transcript="You", visual_text="GARLIC CURES CANCER",
                          combined_content="[AUDIO TRANSCRIPT]\nYou",
                          metadata={"transcript_segments": [{"start": 1.0, "end": 3.0, "text": "You"}],
                                    "ocr_segments": [{"start": 0, "end": 5, "text": "GARLIC CURES CANCER"}]})
    out = provider.run(fusion, job_id="t82-silent")
    assert client.requests == [] and out.model_calls == [] and single.calls == 0
    assert out.pipeline == "graph" and out.fallback_reason is None and not out.requires_human_review
    assert out.classification.label == MisinfoLabel.CANNOT_RECOGNIZE
    assert out.state["final_result"].decision_rule == NO_AUDIO_REASON
    assert len(NO_AUDIO_REASON) <= 64  # results.decision_rule is String(64); no migration


# ------------------------------------------------------------------ wording


def test_reason_code_and_wording():
    v = parse_reason(NO_AUDIO_REASON)
    assert v.code == NO_AUDIO_REASON and v.claim_id is None and v.detail is None
    assert v.text == "This video has no speech, so it is outside what the monitor analyses."
    assert v.text == ss.NO_AUDIO_TEXT
    assert parse_reason("out_of_scope:other").code == "out_of_scope:other"  # unknown scope: generic text
    j = parse_reason("judge:" + NO_AUDIO_REASON)  # as the review rule would store it, if sent to review
    assert (j.code, j.claim_id, j.text) == (NO_AUDIO_REASON, None, ss.NO_AUDIO_TEXT)
    assert parse_reason("judge:possible_debunk:c2").code == "possible_debunk"  # unchanged
