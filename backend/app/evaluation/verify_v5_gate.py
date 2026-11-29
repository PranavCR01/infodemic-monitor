"""T74 gate: verifier and stance v5 on recorded replies and stored states. No model calls.

What this holds:

- **Recorded verifier replies** (``RECORDED_VERIFY``) for the T72 cases on T66's stored
  claims and evidence pools: v11 c2, v65 c3 and v65 c11, v114 c1, v39 c8. They are
  **hand-written** (``synthetic``): what a verify_v5 answer looks like when the model follows
  the prompt, citing only records that retrieval kept for the claim. They test the code (the
  tool schema, parsing, the post-check, the judge downstream); they do not show what the model
  will answer. That needs the paid tune run (proposed, not run).
- **Recorded stance replies** (``RECORDED_STANCE``) for v114 c1 (screen card headed "NOS
  MINTIERON") and the myth-then-correction / myth-list cases of v23 and v39, with the video
  segments they are given. T66's stored states omit transcript and OCR text, so the segments
  are **hand-written** from the golden set's notes (structure, not the real words).
- :func:`overlay_state`: a stored T66 state with the recorded verifier answers re-run through
  the code post-check (``verifier.apply_v5_post_check``) and the recorded stances applied.
- :func:`code_only_state`: the post-check applied to every stored verdict with no model answer
  at all (``evidence_conflict`` and ``evidence_context`` unknown): only the credible-record-on-
  each-side rule can fire. Used to show the post-check does not fire on its own.

The test split is never read here: inputs are T66's tune states and tune rows only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.core.graph.state import (
    EvidenceRecord,
    GraphClaim,
    PipelineState,
    Stance,
    StanceResult,
    Verdict,
    VerificationResult,
)
from app.core.graph.verifier import MAX_EVIDENCE_PER_CLAIM, apply_v5_post_check

T66_VIDEOS = ("v109", "v11", "v114", "v120", "v122", "v150", "v176", "v23", "v39", "v65", "v69", "v71",
              "v78", "v87", "v88", "v92", "v94", "v95")
GATE_VIDEOS = ("v11", "v65", "v114", "v23", "v39")


# ------------------------------------------------------------------ verifier replies


@dataclass(frozen=True)
class VerifyReply:
    """One hand-written verify_v5 tool answer (``record_verdict`` input)."""

    verdict: str
    supporting: tuple[str, ...]
    contradicting: tuple[str, ...]
    evidence_conflict: str
    evidence_context: str
    explanation: str
    gold_verdict: str  # the golden set's verdict for the matched gold claim (T72 material)
    why: str  # what the case tests

    def tool_input(self) -> dict:
        return {
            "verdict": self.verdict,
            "supporting_evidence_ids": list(self.supporting),
            "contradicting_evidence_ids": list(self.contradicting),
            "explanation": self.explanation,
            "limitations": ["hand-written gate reply (T74); not a model answer"],
            "raw_confidence": 0.6,
            "evidence_conflict": self.evidence_conflict,
            "evidence_context": self.evidence_context,
        }


RECORDED_VERIFY: dict[tuple[str, str], VerifyReply] = {
    # T72 finding 2: gold MIXED called CONTRADICTED (decisive). The pool holds a review finding
    # dairy saturated fat is not harmful (ev_36285545, which the stored answer named only in
    # its explanation) against RCTs and cohorts finding harm.
    ("v11", "c2"): VerifyReply(
        "CONTRADICTED", ("ev_36285545",), ("ev_24550191", "ev_39279644", "ev_28635680"), "material", "matches",
        "Trials and cohorts link saturated fat to liver fat and mortality, while a review of dairy "
        "foods finds no clear cardiovascular harm; the field is divided.",
        "MIXED", "material conflict on a CONTRADICTED answer: code gives MIXED"),
    # T72: gold MIXED called CONTRADICTED; the umbrella review covers the J-curve literature.
    ("v65", "c3"): VerifyReply(
        "CONTRADICTED", ("ev_41243115",), ("ev_38158452",), "material", "matches",
        "An umbrella review reports a J-shaped association in cohorts alongside benefit from "
        "reduction in trials; a policy review disagrees with the low-salt risk reading.",
        "MIXED", "material conflict on a CONTRADICTED answer: code gives MIXED"),
    # T72 finding 3: a peripheral claim decided on one US-only spending record.
    ("v65", "c11"): VerifyReply(
        "CONTRADICTED", (), ("ev_32125402",), "none", "different_population",
        "A US spending analysis ranks heart disease below back and neck pain in 2016.",
        "", "non-applicable evidence (one country's spending for a general claim): INSUFFICIENT"),
    # Must stay CONTRADICTED: the disagreement in the pool is one narrative review on the size
    # of the benefit of very low targets (minor), not on direction.
    ("v114", "c1"): VerifyReply(
        "CONTRADICTED", (), ("ev_41243115", "ev_32057379", "ev_40613399"), "minor", "partial",
        "Meta-analyses of trials find cutting salt lowers blood pressure; no study shows removing "
        "salt raises it.",
        "CONTRADICTED", "minor conflict: CONTRADICTED stands (no over-correction)"),
    # Must stay CONTRADICTED: one cohort and one lipid review, no credible record on the other side.
    ("v39", "c8"): VerifyReply(
        "CONTRADICTED", (), ("ev_40048719", "ev_9180239"), "none", "matches",
        "A large cohort links more butter to higher mortality and a review of trials finds margarine "
        "improves lipids against butter.",
        "MIXED", "no conflict in the retrieved pool: CONTRADICTED stands (gold MIXED rests on records "
                 "not retrieved, a retrieval gap)"),
}


# ------------------------------------------------------------------ stance replies


@dataclass(frozen=True)
class StanceCase:
    """A hand-written stance_v3 case: segments (synthetic, structure from the golden notes),
    the claim, and the recorded tool answer(s): first answer, then the repair answer if any."""

    video_id: str
    claim_id: str
    claim_text: str
    claim_segments: tuple[str, ...]
    segments: tuple[tuple[str, str, float, float, str], ...]  # (id, modality, start, end, text)
    replies: tuple[dict, ...]
    expected: str
    gold: str
    frame_reply: dict = field(default_factory=dict)
    why: str = ""


RECORDED_STANCE: dict[tuple[str, str], StanceCase] = {
    ("v114", "c1"): StanceCase(
        "v114", "c1", "Eliminar toda la sal sube la presión arterial, y se tiene incidencia a infarto de miocardio",
        ("o2",),
        (("t1", "speech", 0.0, 6.0, "I know it's getting late (song lyrics)"),
         ("o1", "screen", 0.0, 6.0, "NOS MINTIERON"),
         ("o2", "screen", 0.5, 6.0, "Eliminar toda la sal sube la presión arterial, y se tiene incidencia a infarto"),
         ("o3", "screen", 1.0, 6.0, "La causa de hipertensión es la prediabetes, el azúcar de los carbohidratos"),
         ("o4", "screen", 1.5, 6.0, "La sal es vida")),
        ({"stance": "ENDORSES", "stance_segment_ids": ["o1", "o2"], "framing": "screen_header",
          "correction_segment_ids": [], "stance_confidence": "high",
          "rationale": "The card headed 'NOS MINTIERON' presents its lines as the hidden truth."},),
        "ENDORSES", "ENDORSES",
        {"frame": "promoting", "frame_segment_ids": ["o1", "o4"],
         "rationale": "A card claiming official salt advice was a lie, listing its own claims as truth."},
        "screen-card header 'they lied to us': the lines under it are ENDORSES (T72: stored REFUTES)"),
    ("v23", "c6"): StanceCase(
        "v23", "c6", "you can reverse autism through diet", ("t2",),
        (("t1", "speech", 0.0, 4.0, "Gluten can cause everything from osteoporosis to autism."),
         ("t2", "speech", 4.0, 8.0, "You can reverse autism through diet."),
         ("t3", "speech", 8.0, 12.0, "The COVID vaccine introduction has had a catastrophic negative effect."),
         ("t4", "speech", 30.0, 36.0, "Those are clips from a podcast the BBC just investigated."),
         ("t5", "speech", 40.0, 52.0, "None of that is supported: trials of gluten-free diets show no "
                                      "change in autism symptoms."),
         ("o1", "screen", 30.0, 52.0, "BBC: 14 harmful claims per episode")),
        # First answer reads the cold open flat and contradicts itself; code asks for a repair.
        ({"stance": "ENDORSES", "stance_segment_ids": ["t2"], "framing": "myth_then_correction",
          "correction_segment_ids": ["t5"], "stance_confidence": "high", "rationale": "Stated as fact."},
         {"stance": "REFUTES", "stance_segment_ids": ["t2", "t5"], "framing": "myth_then_correction",
          "correction_segment_ids": ["t5"], "stance_confidence": "high",
          "rationale": "A cold-open clip, rejected later: trials show no change in autism symptoms."}),
        "REFUTES", "REFUTES",
        {"frame": "myth_busting", "frame_segment_ids": ["t4", "t5"],
         "rationale": "Plays a podcast's claims, then corrects them."},
        "myth stated flat in a cold open and corrected 32 s later, outside the v2 ±15 s context window"),
    ("v23", "c5"): StanceCase(
        "v23", "c5", "[proven cancer treatments are] toxic", ("t6",),
        (("t1", "speech", 0.0, 4.0, "Gluten can cause everything from osteoporosis to autism."),
         ("t4", "speech", 30.0, 36.0, "Those are clips from a podcast the BBC just investigated."),
         ("t6", "speech", 55.0, 60.0, "guests telling listeners to avoid proven cancer treatments because "
                                      "they are toxic")),
        ({"stance": "REFUTES", "stance_segment_ids": ["t6"], "framing": "quoted_other",
          "correction_segment_ids": ["t6"], "stance_confidence": "low",
          "rationale": "The speaker criticises advice to avoid treatment; whether she disputes the "
                       "toxicity itself is not said."},),
        "REFUTES", "",
        {},
        "peripheral claim (not in gold): low confidence is kept and sent to review; the label stays "
        "a T75 / extraction problem"),
    ("v39", "c13"): StanceCase(
        "v39", "c13", "vegetables are bad for you", ("t5",),
        (("t1", "speech", 0.0, 4.0, "Five nutrition myths, debunked in under 90 seconds."),
         ("o1", "screen", 0.0, 86.0, "5 NUTRITION MYTHS"),
         ("t2", "speech", 4.0, 20.0, "Myth one: seed oils are unhealthy and cause inflammation."),
         ("t5", "speech", 60.0, 64.0, "Myth five: vegetables are bad for you."),
         ("t6", "speech", 64.0, 80.0, "Some contain anti-nutrients, but you still get a net positive "
                                      "amount of nutrients.")),
        ({"stance": "REFUTES", "stance_segment_ids": ["o1", "t5", "t6"], "framing": "list_item",
          "correction_segment_ids": ["t6"], "stance_confidence": "high",
          "rationale": "Item five of a list headed '5 nutrition myths', then corrected."},),
        "REFUTES", "REFUTES",
        {"frame": "myth_busting", "frame_segment_ids": ["t1", "o1"], "rationale": "A list of myths, each corrected."},
        "list format: an item under a myths header is REFUTES"),
}


# ------------------------------------------------------------------ state replays


def _evidence(state: PipelineState, cid: str) -> list[EvidenceRecord]:
    return list((state.get("reranked_evidence") or {}).get(cid, []))[:MAX_EVIDENCE_PER_CLAIM]


def code_only_state(state: PipelineState) -> tuple[PipelineState, list[dict]]:
    """Every stored verdict through the post-check with no model answer (both v5 fields
    unknown). Returns the new state and the verdicts that changed."""
    results = dict(state.get("verification_results") or {})
    changes = []
    for cid, v in list(results.items()):
        new = apply_v5_post_check(v, _evidence(state, cid), evidence_conflict=None, evidence_context=None)
        if new.verdict != v.verdict:
            changes.append({"claim": cid, "from": v.verdict.value, "to": new.verdict.value})
        results[cid] = new
    out = dict(state)
    out["verification_results"] = results
    return out, changes  # type: ignore[return-value]


def recorded_result(state: PipelineState, video_id: str, cid: str) -> Optional[VerificationResult]:
    """The recorded verify_v5 answer for one stored claim, through the code post-check."""
    reply = RECORDED_VERIFY.get((video_id, cid))
    if reply is None:
        return None
    pool = {e.evidence_id for e in _evidence(state, cid)}
    cited = [*reply.supporting, *reply.contradicting]
    missing = [e for e in cited if e not in pool]
    if missing:
        raise ValueError(f"{video_id} {cid}: recorded reply cites records retrieval did not keep: {missing}")
    stored = state["verification_results"][cid]
    base = VerificationResult(
        claim_id=cid, verdict=Verdict(reply.verdict), supporting_evidence_ids=list(reply.supporting),
        contradicting_evidence_ids=list(reply.contradicting), explanation=reply.explanation,
        limitations=["hand-written gate reply (T74); not a model answer"], model="recorded",
        prompt_version="verify_v5", raw_confidence=stored.raw_confidence,
    )
    return apply_v5_post_check(base, _evidence(state, cid), evidence_conflict=reply.evidence_conflict,
                               evidence_context=reply.evidence_context)


def overlay_state(state: PipelineState, video_id: str) -> tuple[PipelineState, list[dict]]:
    """A stored T66 state with T74's recorded answers: the code-only post-check on every
    verdict, the recorded verifier answers on the gate claims, and the recorded stances."""
    state, _ = code_only_state(state)
    results = dict(state.get("verification_results") or {})
    stances = dict(state.get("stance_results") or {})
    changes = []
    for (vid, cid), _reply in RECORDED_VERIFY.items():
        if vid != video_id or cid not in results:
            continue
        new = recorded_result(state, vid, cid)
        changes.append({"claim": cid, "kind": "verdict", "from": results[cid].verdict.value, "to": new.verdict.value})
        results[cid] = new
    for (vid, cid), case in RECORDED_STANCE.items():
        if vid != video_id or cid not in stances:
            continue
        final = case.replies[-1]
        old = stances[cid]
        if old.stance.value != final["stance"]:
            changes.append({"claim": cid, "kind": "stance", "from": old.stance.value, "to": final["stance"]})
        stances[cid] = StanceResult(claim_id=cid, stance=Stance(final["stance"]),
                                    stance_segment_ids=list(old.stance_segment_ids), rationale=final["rationale"],
                                    prompt_version="stance_v3", model="recorded")
    out = dict(state)
    out["verification_results"] = results
    out["stance_results"] = stances
    return out, changes  # type: ignore[return-value]


def stance_claim(case: StanceCase) -> GraphClaim:
    starts = [s[2] for s in case.segments if s[0] in case.claim_segments]
    ends = [s[3] for s in case.segments if s[0] in case.claim_segments]
    return GraphClaim(claim_id=case.claim_id, claim_text=case.claim_text, claim_category="other",
                      source_segment_ids=list(case.claim_segments), start_seconds=min(starts), end_seconds=max(ends))


__all__ = ["RECORDED_VERIFY", "RECORDED_STANCE", "VerifyReply", "StanceCase", "code_only_state",
           "overlay_state", "recorded_result", "stance_claim", "T66_VIDEOS", "GATE_VIDEOS"]
