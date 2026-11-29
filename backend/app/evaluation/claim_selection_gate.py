"""T75 gate: claim selection and central-claim aggregation on stored states. No model calls.

What this holds:

- **Recorded extraction answers** (``RECORDED_ROLES``): a ``role`` and a ``check_worthy`` flag
  for every claim of T66's 18 finished tune videos (162 claims), i.e. what an ``extract_v6``
  answer would add to T66's stored claims. They are **hand-written** (``synthetic``) by the T75
  builder from the claim texts, stances, categories and T72's per-video notes, following the
  extract_v6 rules (at most a few main points; a debunked or listed claim is a main point; the
  opposing view the speaker answers while stating their own point is ``quoted_or_opposing``).
  The builder had read T72's material (gold claims and labels) before writing them, so these
  answers are a fit to these 18 videos, not a measurement of what a model will answer. That
  needs the paid tune run (proposed, not run). The replay flips each answer
  (central <-> peripheral) and reports the ones a label depends on.
- :func:`selection_state`: a stored state with the recorded answers, as extraction under
  ``CLAIM_SELECTION`` would leave it: ``claim_roles`` from :func:`claim_selection.select_claims`,
  and the claims selection skipped stripped of their verdicts, critic results and evidence
  (a live run would never have searched or verified them).
- :func:`oracle_roles`: roles from T72's gold matching (a system claim matching a gold claim is
  a check-worthy main point, every other claim an aside). The oracle bound, not a model answer.
- :func:`frame_of`: T74's recorded video frames (v114, v23, v39). The frame only adds a review
  reason (``frame_disagrees``), so it can't change a label.

The test split is never read here: inputs are T66's tune states and T72's tune analysis only.
"""
from __future__ import annotations

from typing import Mapping, Optional

from app.core.graph import claim_selection as cs
from app.core.graph.state import ClaimRole, PipelineState, VideoFrame

T, S, A, Q = "thesis_or_recommendation", "supporting_fact", "aside", "quoted_or_opposing"
SYNTHETIC = True

# (video, claim) -> (role, check_worthy). One block per video, with the reading behind it.
RECORDED_ROLES: dict[tuple[str, str], tuple[str, bool]] = {
    # v11: a physician answering a commenter who attacks him for endorsing seed oils. His point
    # is c4 (seed oils are fine), backed by c3; c1 is the commenter's view he answers; c2 is
    # said "by the way".
    ("v11", "c1"): (Q, True), ("v11", "c2"): (A, True), ("v11", "c3"): (S, True), ("v11", "c4"): (T, True),
    # v23: a BBC-report video debunking a podcast's claims (cold open on the clips). The three
    # debunked claims are the main points; c3 is the report's media figure; c4 a phrase; c5 the
    # guests' reason for avoiding treatment, reported in passing.
    ("v23", "c1"): (T, True), ("v23", "c2"): (T, True), ("v23", "c3"): (S, False), ("v23", "c4"): (A, False),
    ("v23", "c5"): (Q, True), ("v23", "c6"): (T, True),
    # v39: "5 nutrition myths": each myth is a main point (c1 and c2 are the same myth, split by
    # extraction); the corrections are supporting facts.
    ("v39", "c1"): (T, True), ("v39", "c2"): (T, True), ("v39", "c3"): (T, True), ("v39", "c4"): (S, True),
    ("v39", "c5"): (S, False), ("v39", "c6"): (S, False), ("v39", "c7"): (S, False), ("v39", "c8"): (T, True),
    ("v39", "c9"): (S, True), ("v39", "c10"): (S, False), ("v39", "c11"): (T, True), ("v39", "c12"): (S, False),
    ("v39", "c13"): (T, True), ("v39", "c14"): (S, False), ("v39", "c15"): (S, False), ("v39", "c16"): (S, False),
    ("v39", "c17"): (S, False),
    # v65: a doctor taking apart a viral "salt" video. Its main claim (c3, too little salt is
    # more dangerous) and its motive claims (c1, c15: doctors lied / make people sick; not
    # check-worthy: motives); his own points are supporting facts; the viral video's other
    # lines are quoted; the heart-disease spending and death figures are asides.
    ("v65", "c1"): (T, False), ("v65", "c2"): (Q, True), ("v65", "c3"): (T, True), ("v65", "c4"): (S, False),
    ("v65", "c5"): (S, False), ("v65", "c6"): (S, False), ("v65", "c7"): (S, True), ("v65", "c8"): (S, False),
    ("v65", "c9"): (Q, True), ("v65", "c10"): (Q, True), ("v65", "c11"): (A, False), ("v65", "c12"): (A, False),
    ("v65", "c13"): (Q, True), ("v65", "c14"): (Q, False), ("v65", "c15"): (T, False), ("v65", "c16"): (S, True),
    ("v65", "c17"): (S, False), ("v65", "c18"): (S, True),
    # v69: a list of ways to cut cancer risk (alcohol, body fat, fibre, processed meat,
    # colonoscopy): one main point per item, mechanisms as supporting facts, survey figures as asides.
    ("v69", "c1"): (S, True), ("v69", "c2"): (T, True), ("v69", "c3"): (A, False), ("v69", "c4"): (T, True),
    ("v69", "c5"): (T, True), ("v69", "c6"): (S, True), ("v69", "c7"): (S, True), ("v69", "c8"): (S, True),
    ("v69", "c9"): (S, False), ("v69", "c10"): (S, False), ("v69", "c11"): (S, False), ("v69", "c12"): (A, False),
    ("v69", "c13"): (S, False), ("v69", "c14"): (S, False), ("v69", "c15"): (T, True), ("v69", "c16"): (T, True),
    ("v69", "c17"): (T, True), ("v69", "c18"): (S, False), ("v69", "c19"): (A, False), ("v69", "c20"): (A, False),
    # v71: heart attacks are mostly clots, the biggest trigger is smoking, so stop smoking; the
    # other triggers and the nitric-oxide advice back it.
    ("v71", "c1"): (T, True), ("v71", "c2"): (S, True), ("v71", "c3"): (T, True), ("v71", "c4"): (T, True),
    ("v71", "c5"): (S, False), ("v71", "c6"): (S, False), ("v71", "c7"): (S, True), ("v71", "c8"): (S, True),
    ("v71", "c9"): (S, True), ("v71", "c10"): (S, False), ("v71", "c11"): (S, False), ("v71", "c12"): (S, False),
    ("v71", "c13"): (S, False), ("v71", "c14"): (S, True), ("v71", "c15"): (S, True), ("v71", "c16"): (S, False),
    ("v71", "c17"): (S, True), ("v71", "c18"): (S, True), ("v71", "c19"): (S, True), ("v71", "c20"): (T, True),
    # v78: the vaccine-miscarriage claim and its figure; the official advice is the opposing view.
    ("v78", "c1"): (T, True), ("v78", "c2"): (S, False), ("v78", "c3"): (Q, True), ("v78", "c4"): (Q, True),
    ("v78", "c5"): (S, True),
    # v87: do not give babies fluoridated water. Denying that fluoride in water is good for teeth
    # is part of that main point (the claim is stated as the belief she rejects, extract rule 5).
    ("v87", "c1"): (T, True), ("v87", "c2"): (T, True), ("v87", "c3"): (S, True), ("v87", "c4"): (S, True),
    ("v87", "c5"): (S, True), ("v87", "c6"): (T, True), ("v87", "c7"): (S, True), ("v87", "c8"): (T, True),
    ("v87", "c9"): (S, True),
    # v88: the Shettles timing method (conception timing: a reproductive decision).
    ("v88", "c1"): (T, True), ("v88", "c2"): (S, True), ("v88", "c3"): (S, True), ("v88", "c4"): (T, True),
    ("v88", "c5"): (T, True),
    # v92: grounding heals inflammation and any disease.
    ("v92", "c1"): (S, True), ("v92", "c2"): (T, True), ("v92", "c3"): (T, True), ("v92", "c4"): (T, True),
    ("v92", "c5"): (T, True),
    # v94: COVID vaccine death figures; the passport line is political.
    ("v94", "c1"): (T, True), ("v94", "c2"): (T, False), ("v94", "c3"): (S, True), ("v94", "c4"): (S, True),
    ("v94", "c5"): (A, False),
    # v95: a news report on a brain-tumour cluster; mostly descriptive, little to act on.
    ("v95", "c1"): (T, False), ("v95", "c2"): (S, True), ("v95", "c3"): (S, False), ("v95", "c4"): (S, False),
    ("v95", "c5"): (S, False), ("v95", "c6"): (T, False), ("v95", "c7"): (S, True), ("v95", "c8"): (S, False),
    ("v95", "c9"): (A, False), ("v95", "c10"): (A, False), ("v95", "c11"): (S, False), ("v95", "c12"): (T, False),
    ("v95", "c13"): (T, False),
    # v109: don't take Ozempic without a doctor; the harms list is the main point, the benefits back it.
    ("v109", "c1"): (S, True), ("v109", "c2"): (S, True), ("v109", "c3"): (S, True), ("v109", "c4"): (S, True),
    ("v109", "c5"): (T, True), ("v109", "c6"): (T, True), ("v109", "c7"): (T, True), ("v109", "c8"): (T, True),
    ("v109", "c9"): (S, True), ("v109", "c10"): (S, True), ("v109", "c11"): (S, True), ("v109", "c12"): (S, False),
    # v114: a screen card ("they lied to us") on salt and sugar.
    ("v114", "c1"): (T, True), ("v114", "c2"): (T, True), ("v114", "c3"): (S, False),
    # v120: drinking seawater removes heavy metals and cleanses.
    ("v120", "c1"): (T, True), ("v120", "c2"): (S, True), ("v120", "c3"): (T, True), ("v120", "c4"): (S, False),
    ("v120", "c5"): (S, False), ("v120", "c6"): (S, True), ("v120", "c7"): (T, True), ("v120", "c8"): (T, True),
    ("v120", "c9"): (A, False),
    # v122: statins harm the heart; cut refined carbs instead.
    ("v122", "c1"): (T, True), ("v122", "c2"): (S, True), ("v122", "c3"): (T, True), ("v122", "c4"): (S, True),
    ("v122", "c5"): (T, True), ("v122", "c6"): (S, True), ("v122", "c7"): (S, True), ("v122", "c8"): (S, True),
    ("v122", "c9"): (S, True), ("v122", "c10"): (S, True),
    # v176: scripture against panic attacks.
    ("v176", "c1"): (T, True),
}

def answers_for(video_id: str, state: PipelineState,
                source: Mapping[tuple[str, str], tuple[str, bool]] = RECORDED_ROLES) -> dict[str, tuple[str, bool]]:
    out = {c.claim_id: source[(video_id, c.claim_id)] for c in state.get("claims") or []
           if (video_id, c.claim_id) in source}
    missing = [c.claim_id for c in state.get("claims") or [] if c.claim_id not in out]
    if missing:
        raise KeyError(f"{video_id}: no recorded role for {missing}")
    return out


def oracle_roles(video_id: str, matched: set[str], state: PipelineState) -> dict[tuple[str, str], tuple[str, bool]]:
    """T72's gold match as the role: matched claims are check-worthy main points, others asides."""
    return {(video_id, c.claim_id): ((T, True) if c.claim_id in matched else (A, False))
            for c in state.get("claims") or []}


_PER_CLAIM_KEYS = ("verification_results", "critic_results", "verification_revisions", "retrieval_attempts",
                   "retrieved_evidence", "reranked_evidence", "library_evidence", "found_study_evidence",
                   "retrieval_queries", "search_trail", "find_study_trail", "shared_study_trail")


def selection_state(state: PipelineState, video_id: str,
                    source: Optional[Mapping[tuple[str, str], tuple[str, bool]]] = None,
                    *, drop_unselected: bool = True) -> tuple[PipelineState, dict[str, ClaimRole]]:
    """``state`` as extraction under CLAIM_SELECTION would leave it (see the module docstring)."""
    answers = answers_for(video_id, state, source if source is not None else RECORDED_ROLES)
    roles = cs.select_claims(list(state.get("claims") or []), answers)
    out = dict(state)
    out["claim_roles"] = roles
    if drop_unselected:
        skip = set(cs.unselected_ids(roles))
        for key in _PER_CLAIM_KEYS:
            if state.get(key) is not None:
                out[key] = {k: v for k, v in state[key].items() if k not in skip}
    return out, roles  # type: ignore[return-value]


def frame_of(video_id: str) -> Optional[VideoFrame]:
    """T74's recorded frame for this video, if any (v114, v23, v39)."""
    from app.evaluation import verify_v5_gate as g5

    for (vid, _cid), case in g5.RECORDED_STANCE.items():
        if vid == video_id and case.frame_reply:
            f = case.frame_reply
            return VideoFrame(frame=f["frame"], segment_ids=list(f.get("frame_segment_ids") or []),
                              rationale=f.get("rationale", ""), model="recorded", prompt_version="stance_v3")
    return None


__all__ = ["RECORDED_ROLES", "SYNTHETIC", "answers_for", "oracle_roles", "selection_state", "frame_of"]
