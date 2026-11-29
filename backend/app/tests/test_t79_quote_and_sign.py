"""T79: (1) the §10 quote check on OCR text (switch ``routing.OCR_QUOTE_MATCH``, off) and
(2) the verifier's sign / diagnostic-claim rule (switch ``routing.VERIFY_V6``, off; prompt
verify_v6 on top of VERIFY_V5).

No model or network calls. Every video text and model reply here is SYNTHETIC, written to copy
the pattern found in the T76 investigation (split, badly spaced OCR lines; a sign claim answered
SUPPORTED on association-only evidence). No test-split material is used.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.graph import routing as r
from app.core.graph import validation as val
from app.core.graph import verifier as vf
from app.core.graph.state import (
    EvidenceRecord,
    GraphClaim,
    OcrSegment,
    Stance,
    StanceResult,
    TranscriptSegment,
    Verdict,
    VerificationResult,
)
from app.core.graph.stance import load_prompt


# ------------------------------------------------------------------ (1) quote check


def _state(ocr, rationale, speech=("So today we talk about attention.",), claim_text="Fidgeting is a sign"):
    ts = [TranscriptSegment(segment_id=f"t{i}", start=float(i * 3), end=float(i * 3 + 3), text=t)
          for i, t in enumerate(speech, start=1)]
    os_ = [OcrSegment(segment_id=f"o{i}", start=s, end=e, text=t, confidence=1.0)
           for i, (s, e, t) in enumerate(ocr, start=1)]
    claim = GraphClaim(claim_id="c1", claim_text=claim_text, claim_category="diagnosis",
                       source_segment_ids=["o1"], start_seconds=0.0, end_seconds=4.0)
    stance = StanceResult(claim_id="c1", stance=Stance.ENDORSES, rationale=rationale,
                          stance_segment_ids=["o1"])
    return {"video_id": "v-syn", "transcript_segments": ts, "ocr_segments": os_, "fused_segments": [],
            "claims": [claim], "stance_results": {"c1": stance}}


SPLIT = [(2.0, 6.0, "Howto know ifyou have"), (2.0, 6.0, "ADHD:")]  # synthetic, the T76 pattern
QUOTE = 'The screen card "How to know if you have ADHD:" presents the list as signs.'


@pytest.fixture
def ocr_on(monkeypatch):
    monkeypatch.setattr(r, "OCR_QUOTE_MATCH", True)


def test_ocr_switch_defaults_off():
    assert r.OCR_QUOTE_MATCH is False


def test_split_ocr_quote_flagged_with_switch_off():
    issues = val.check_quotes(_state(SPLIT, QUOTE))
    assert [i.code for i in issues] == ["quote_membership:analyze_stance:c1"]


def test_split_ocr_quote_passes_with_switch_on(ocr_on):
    assert val.check_quotes(_state(SPLIT, QUOTE)) == []


def test_fabricated_quote_still_fails(ocr_on):
    fake = 'The card says "How to know if you have ADHD for sure" and the speaker agrees.'
    assert [i.code for i in val.check_quotes(_state(SPLIT, fake))] == ["quote_membership:analyze_stance:c1"]
    words = 'The card says "know if you have autism" here.'
    assert len(val.check_quotes(_state(SPLIT, words))) == 1


def test_words_from_lines_far_apart_in_time_do_not_join(ocr_on):
    apart = [(2.0, 4.0, "Howto know ifyou have"), (30.0, 33.0, "ADHD:")]
    assert len(val.check_quotes(_state(apart, QUOTE))) == 1


def test_adjacent_timestamps_of_one_block_join(ocr_on):
    # the second line appears one frame later, while the first is still on screen
    block = [(2.0, 6.0, "Howto know"), (4.0, 8.0, "ifyou have ADHD:")]
    assert val.check_quotes(_state(block, QUOTE)) == []


def test_join_limit_is_conservative(ocr_on):
    lines = [(2.0, 6.0, "How"), (2.0, 6.0, "to know"), (2.0, 6.0, "if you"), (2.0, 6.0, "have ADHD")]
    assert len(val.check_quotes(_state(lines, QUOTE))) == 1  # four lines: more than max_ocr_lines_joined


def test_order_on_screen_matters(ocr_on):
    rev = [(2.0, 6.0, "ADHD:"), (2.0, 6.0, "Howto know ifyou have")]  # o1 then o2 at the same time
    assert len(val.check_quotes(_state(rev, QUOTE))) == 1


def test_accents_and_ocr_digit_confusion_on_screen(ocr_on):
    ocr = [(1.0, 5.0, "pueden causar una infinidad de sintomas musculares"), (6.0, 9.0, "IDEAL 5ooomg Daily")]
    ok = 'It shows "pueden causar una infinidad de síntomas musculares" and "IDEAL 5000mg Daily".'
    assert val.check_quotes(_state(ocr, ok)) == []


def test_elided_quote_across_split_lines(ocr_on):
    ocr = [(2.0, 6.0, "DOCTORS DONT"), (2.0, 6.0, "TELL THEIR PATIENTS")]
    assert val.check_quotes(_state(ocr, 'The card says "DOCTORS DONT... THEIR PATIENTS" loudly.')) == []
    assert len(val.check_quotes(_state(ocr, 'It says "DOCTORS DONT... THEIR NURSES" loudly.'))) == 1


def test_transcript_matching_unchanged(ocr_on):
    # speech spacing is not relaxed: Whisper text is matched as before
    s = _state([], 'The speaker says "today wetalk about attention" here.')
    assert len(val.check_quotes(s)) == 1
    s = _state([], 'The speaker says "today we talk about attention" here.')
    assert val.check_quotes(s) == []


def test_judge_explanation_quote_also_uses_screen_rule(ocr_on):
    from app.core.graph.state import FinalClassification, MisinfoLabel

    s = _state(SPLIT, "No quote here.")
    s["final_result"] = FinalClassification(
        video_id="v-syn", classification=MisinfoLabel.CANNOT_RECOGNIZE, claim_ids=[], evidence_ids=[],
        explanation='The video shows "How to know if you have ADHD:" on screen.', limitations=[],
        decision_rule="no_checkable_claims")
    assert val.check_quotes(s) == []


# ------------------------------------------------------------------ (2) sign / diagnostic claims


@pytest.fixture
def v6_on(monkeypatch):
    monkeypatch.setattr(r, "VERIFY_V5", True)
    monkeypatch.setattr(r, "VERIFY_V6", True)


class Caller:
    def __init__(self, outputs, version):
        self.outputs, self.version, self.calls = list(outputs), version, []

    def route(self, step):
        return SimpleNamespace(prompt=self.version)

    def call(self, step, input, *, system=None):
        self.calls.append(SimpleNamespace(step=step, input=input, system=system))
        return SimpleNamespace(output=self.outputs.pop(0),
                               record=SimpleNamespace(model="mock", prompt_version=self.version))


def rec(eid, study_type="observational"):
    return EvidenceRecord(evidence_id=eid, source="pubmed", title=f"paper {eid}", abstract="synthetic abstract",
                          study_type=study_type)


SIGN = GraphClaim(claim_id="c1", claim_text="Not sitting still is a sign you have ADHD",  # synthetic
                  claim_category="diagnosis", source_segment_ids=["o1"], start_seconds=0, end_seconds=3)
CAUSAL = GraphClaim(claim_id="c1", claim_text="Sugar causes hyperactivity in all children",  # synthetic
                    claim_category="causation", source_segment_ids=["t1"], start_seconds=0, end_seconds=3)
EVIDENCE = [rec("ev_1"), rec("ev_2"), rec("ev_3", "systematic_review")]


def answer(verdict="SUPPORTED", sup=("ev_1",), con=(), claim_type="diagnostic_sign", spec="unclear", spec_ids=(),
           conflict="none", context="matches"):
    return {"verdict": verdict, "supporting_evidence_ids": list(sup), "contradicting_evidence_ids": list(con),
            "explanation": "Hyperactivity is a core feature of ADHD.",
            "limitations": ["no paper names this as a specific sign", "no diagnostic-accuracy study"],
            "raw_confidence": 0.7, "evidence_conflict": conflict, "evidence_context": context,
            "claim_type": claim_type, "specificity_supported": spec, "specificity_evidence_ids": list(spec_ids)}


def run(claim, out, version="verify_v6"):
    caller = Caller([out], version)
    res, errs = vf.verify_claim(claim, EVIDENCE, caller, load_prompt(version), version, v5=True, v6=True)
    return res, errs, caller


def test_sign_switch_defaults_off_and_not_in_label_policies():
    assert r.VERIFY_V6 is False
    assert all("VERIFY_V6" not in v for v in r.LABEL_POLICIES.values())
    assert all(s != "VERIFY_V6" for _, s, _ in r.LABEL_POLICY_SWITCHES)


def test_sign_claim_association_only_cannot_be_supported(v6_on):
    res, errs, _ = run(SIGN, answer(spec="unclear"))
    assert res.verdict == Verdict.INSUFFICIENT_EVIDENCE
    assert res.supporting_evidence_ids == []
    assert "diagnostic_sign:specificity_unclear" in res.limitations
    assert "sign_adjusted:supported_to_insufficient" in res.limitations
    assert not errs


def test_sign_claim_nonspecific_evidence_is_contradicted(v6_on):
    res, _, _ = run(SIGN, answer(sup=("ev_1",), con=("ev_3",), spec="no"))
    assert res.verdict == Verdict.CONTRADICTED
    assert res.contradicting_evidence_ids == ["ev_3"] and res.supporting_evidence_ids == []
    assert "sign_adjusted:supported_to_contradicted" in res.limitations


def test_sign_claim_no_without_contradicting_record_is_insufficient(v6_on):
    res, _, _ = run(SIGN, answer(spec="no"))
    assert res.verdict == Verdict.INSUFFICIENT_EVIDENCE


def test_sign_claim_yes_must_name_a_cited_supporting_record(v6_on):
    res, _, _ = run(SIGN, answer(spec="yes", spec_ids=()))
    assert res.verdict == Verdict.INSUFFICIENT_EVIDENCE
    assert vf.SIGN_UNBACKED_LIMITATION in res.limitations
    res, _, _ = run(SIGN, answer(sup=("ev_1",), spec="yes", spec_ids=("ev_2",)))  # retrieved but not cited
    assert res.verdict == Verdict.INSUFFICIENT_EVIDENCE


def test_sign_claim_with_specificity_evidence_stays_supported(v6_on):
    res, _, _ = run(SIGN, answer(sup=("ev_3",), spec="yes", spec_ids=("ev_3",)))
    assert res.verdict == Verdict.SUPPORTED and res.supporting_evidence_ids == ["ev_3"]
    assert "diagnostic_sign:specificity_yes" in res.limitations


def test_causal_claim_not_a_sign_is_unchanged(v6_on):
    out = answer(verdict="CONTRADICTED", sup=(), con=("ev_3",), claim_type="other")
    res, _, _ = run(CAUSAL, out)
    assert res.verdict == Verdict.CONTRADICTED
    assert not any(x.startswith(("diagnostic_sign", "sign_adjusted")) for x in res.limitations)
    sup = answer(verdict="SUPPORTED", sup=("ev_1",), claim_type="other")
    res, _, _ = run(CAUSAL, sup)
    assert res.verdict == Verdict.SUPPORTED and res.supporting_evidence_ids == ["ev_1"]


def test_sign_claim_other_verdicts_kept(v6_on):
    res, _, _ = run(SIGN, answer(verdict="CONTRADICTED", sup=(), con=("ev_3",), spec="no"))
    assert res.verdict == Verdict.CONTRADICTED
    assert not any(x.startswith("sign_adjusted") for x in res.limitations)


def test_sign_codes_hidden_from_readers():
    for code in ("diagnostic_sign:specificity_no", "sign_adjusted:supported_to_insufficient",
                 vf.SIGN_UNBACKED_LIMITATION):
        assert vf.is_v5_code(code)
    assert not vf.is_v5_code("diagnostic_sign: a note")


def test_post_check_is_idempotent():
    base = VerificationResult(claim_id="c1", verdict=Verdict.SUPPORTED, supporting_evidence_ids=["ev_1"],
                              contradicting_evidence_ids=["ev_3"], explanation="x", limitations=["note"])
    once = vf.apply_sign_post_check(base, claim_type="diagnostic_sign", specificity_supported="no",
                                    specificity_evidence_ids=[])
    twice = vf.apply_sign_post_check(once, claim_type="diagnostic_sign", specificity_supported="no",
                                     specificity_evidence_ids=[])
    assert once == twice and once.verdict == Verdict.CONTRADICTED


def test_v6_request_asks_the_sign_questions(v6_on):
    _, _, caller = run(SIGN, answer(sup=("ev_3",), spec="yes", spec_ids=("ev_3",)))
    req = caller.calls[0].input
    props = req["tools"][0]["input_schema"]["properties"]
    assert {"claim_type", "specificity_supported", "specificity_evidence_ids"} <= set(props)
    assert "claim_type" in req["tools"][0]["input_schema"]["required"]
    assert "diagnostic_sign claim is SUPPORTED only" in req["messages"][0]["content"]


def test_v6_missing_answers_are_repaired_then_rejected(v6_on):
    bad = {k: v for k, v in answer().items() if k != "claim_type"}
    caller = Caller([bad, bad], "verify_v6")
    res, errs = vf.verify_claim(SIGN, EVIDENCE, caller, load_prompt("verify_v6"), "verify_v6", v5=True, v6=True)
    assert res.verdict == Verdict.INSUFFICIENT_EVIDENCE and len(caller.calls) == 2
    assert any("guardrail" in e.message for e in errs)


def test_v6_fabricated_specificity_id_rejected(v6_on):
    with pytest.raises(vf.InvalidVerification) as exc:
        vf.parse_verification(answer(spec="yes", spec_ids=("ev_99",)), ["ev_1", "ev_2", "ev_3"], v5=True, v6=True)
    assert exc.value.kind == "fabricated_citation"


def test_v6_fields_rejected_with_switch_off():
    out = answer()
    with pytest.raises(vf.InvalidVerification) as exc:
        vf.parse_verification(out, ["ev_1"], v5=True)
    assert "claim_type" in exc.value.reason


def test_v6_prompt_and_switch_must_agree(monkeypatch):
    with pytest.raises(ValueError):
        vf.check_v6_prompt("verify_v6", False)  # switch off, prompt v6
    monkeypatch.setattr(r, "VERIFY_V6", True)
    with pytest.raises(ValueError):
        vf.check_v6_prompt("verify_v6", False)  # VERIFY_V5 off
    with pytest.raises(ValueError):
        vf.check_v6_prompt("verify_v5", True)
    assert vf.check_v6_prompt("verify_v6", True) is True
    monkeypatch.setattr(r, "VERIFY_V5", True)
    assert vf.check_v5_prompt("verify_v6") is True


def test_make_verify_claims_off_is_v5_unchanged(monkeypatch):
    monkeypatch.setattr(r, "VERIFY_V5", True)
    caller = Caller([], "verify_v5")
    node = vf.make_verify_claims(caller)
    assert callable(node)


def test_verify_v6_prompt_is_v5_plus_the_sign_section():
    v5, v6 = load_prompt("verify_v5"), load_prompt("verify_v6")
    assert "Sign and diagnostic claims" in v6 and "Sign and diagnostic claims" not in v5
    assert "ADHD" not in v6  # the trigger video's example is not written into the prompt
