"""Loop budgets, per-claim work sets and the graph's conditional edges (§4, §8, §11).

Everything here is plain code: the budgets are enforced by routing, not by prompts, and
every claim reaches a terminal state. Routers only read state; they never write it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.core.claim_category import is_evidence_meta
from app.core.graph.state import CriticDecision, PipelineState, Verdict, VerificationResult
from app.core.guardrails.injection import GUARDRAIL_ERROR_PREFIX


@dataclass(frozen=True)
class Budgets:
    """Per-claim loop limits (§6 "When nothing comes back", §8 "Budgets").

    ``max_retrieval_attempts`` counts every search round for a claim: the initial search
    plus 2 reformulations = 3. ``max_verification_revisions`` counts verifier re-runs
    requested by the critic's REVISE_VERIFICATION, on top of the first verification.
    """

    max_retrieval_attempts: int = 3
    max_verification_revisions: int = 1


DEFAULT_BUDGETS = Budgets()

# Node names (kept here so routers and the builder agree on them).
LOAD_ARTIFACTS = "load_artifacts"
TRANSCRIBE_AUDIO = "transcribe_audio"
EXTRACT_OCR = "extract_ocr"
FUSE_MODALITIES = "fuse_modalities"
EXTRACT_CLAIMS = "extract_claims"
ANALYZE_STANCE = "analyze_stance"
PLAN_RETRIEVAL = "plan_retrieval"
RETRIEVE_EVIDENCE = "retrieve_evidence"
RERANK_EVIDENCE = "rerank_evidence"
VERIFY_CLAIMS = "verify_claims"
CRITIQUE_VERIFICATION = "critique_verification"
JUDGE_CLASSIFICATION = "judge_classification"
VALIDATE_RESULT = "validate_result"
ROUTE_FOR_REVIEW = "route_for_review"
HUMAN_REVIEW = "human_review"
PERSIST_RESULT = "persist_result"


# ------------------------------------------------------------------ work sets


def verifiable_claim_ids(state: PipelineState) -> list[str]:
    """Claims that go through retrieval and verification. T75 (``CLAIM_SELECTION``, off): a
    claim extraction stored as not selected (``claim_roles[cid].selected`` False) is left
    out; a claim with no role record is kept (older states behave as before)."""
    ids = [c.claim_id for c in state.get("claims", []) if c.requires_verification]
    if CLAIM_SELECTION:
        roles = state.get("claim_roles") or {}
        ids = [cid for cid in ids if cid not in roles or roles[cid].selected]
    return ids


def _decision(state: PipelineState, claim_id: str) -> CriticDecision | None:
    result = state.get("critic_results", {}).get(claim_id)
    return result.decision if result else None


def unchanged_since_review(state: PipelineState, claim_id: str) -> bool:
    """True if nothing new happened to the claim since the critic last reviewed it:
    no further search round and no further revision. Only critics that record
    ``reviewed_attempt``/``reviewed_revision`` (the T07 node) can be judged this way;
    for any other critic result this is False, which keeps the T02 behaviour."""
    c = state.get("critic_results", {}).get(claim_id)
    if c is None or c.reviewed_attempt is None or c.reviewed_revision is None:
        return False
    return (
        state.get("retrieval_attempts", {}).get(claim_id, 0) == c.reviewed_attempt
        and state.get("verification_revisions", {}).get(claim_id, 0) == c.reviewed_revision
    )


def claims_to_broaden(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """Claims whose searches so far found nothing and that have budget left: planning
    retries them with broader terms before anything else happens (§6 "When nothing
    comes back"). Only claims the retriever has already searched count (their key is
    present in ``retrieved_evidence``)."""
    attempts = state.get("retrieval_attempts", {})
    evidence = state.get("retrieved_evidence", {})
    return [
        cid
        for cid in verifiable_claim_ids(state)
        if cid in evidence
        and not evidence[cid]
        and 0 < attempts.get(cid, 0) < budgets.max_retrieval_attempts
    ]


def claims_to_retrieve(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """Claims that need a (first or further) search round now: never searched, the
    critic asked for more evidence, or every search so far came back empty. All three
    draw on the same per-claim budget."""
    attempts = state.get("retrieval_attempts", {})
    broaden = set(claims_to_broaden(state, budgets))
    out = []
    for cid in verifiable_claim_ids(state):
        n = attempts.get(cid, 0)
        if n == 0 or cid in broaden:
            out.append(cid)
        elif _decision(state, cid) == CriticDecision.RETRIEVE_MORE and n < budgets.max_retrieval_attempts:
            out.append(cid)
    return out


def claims_to_verify(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """Claims the verifier should (re)judge now.

    A claim is verified when it has no verdict yet, when the critic asked for more
    evidence (the verifier must see the new papers), or when the critic asked for a
    revision and the revision budget allows it.
    """
    results = state.get("verification_results", {})
    revisions = state.get("verification_revisions", {})
    out = []
    for cid in verifiable_claim_ids(state):
        decision = _decision(state, cid)
        if cid not in results:
            out.append(cid)
        elif decision == CriticDecision.RETRIEVE_MORE:
            # Re-judge once the new search has run. A claim whose search budget ran
            # out gets no new evidence, so it is not re-verified while other claims
            # loop (T07; needs the critic's ``reviewed_attempt``).
            if not unchanged_since_review(state, cid):
                out.append(cid)
        elif (
            decision == CriticDecision.REVISE_VERIFICATION
            and revisions.get(cid, 0) < budgets.max_verification_revisions
        ):
            out.append(cid)
    return out


def claims_to_critique(state: PipelineState) -> list[str]:
    """Verified claims without a terminal critic decision (APPROVE / ESCALATE) whose
    verdict changed since the last review. An exhausted claim keeps its last review
    rather than being reviewed again on the same verdict."""
    terminal = {CriticDecision.APPROVE, CriticDecision.ESCALATE}
    return [
        cid
        for cid in verifiable_claim_ids(state)
        if cid in state.get("verification_results", {})
        and _decision(state, cid) not in terminal
        and not unchanged_since_review(state, cid)
    ]


def exhausted_claim_ids(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """Claims whose last critic decision asked for more work the budget can't give."""
    attempts = state.get("retrieval_attempts", {})
    revisions = state.get("verification_revisions", {})
    out = []
    for cid in verifiable_claim_ids(state):
        decision = _decision(state, cid)
        if decision == CriticDecision.RETRIEVE_MORE and attempts.get(cid, 0) >= budgets.max_retrieval_attempts:
            out.append(cid)
        elif (
            decision == CriticDecision.REVISE_VERIFICATION
            and revisions.get(cid, 0) >= budgets.max_verification_revisions
        ):
            out.append(cid)
    return out


# ------------------------------------------------------------------ unproven (T30)

# §7 UNSUPPORTED applies only to efficacy claims: "X cures, treats, prevents or
# reverses Y". Harm, mechanism and every other category stay INSUFFICIENT_EVIDENCE
# ("no evidence of harm is not evidence of harm").
UNPROVEN_CATEGORIES: frozenset[str] = frozenset({"treatment_efficacy", "prevention"})

# Any error from these nodes for a claim means its search did not run as planned, so
# "nothing was found" is not established (an outage must never read as "unproven").
_RETRIEVAL_NODES = frozenset({PLAN_RETRIEVAL, RETRIEVE_EVIDENCE, RERANK_EVIDENCE})

UNPROVEN_DOWNGRADE_LIMITATION = (
    "no evidence was found, but the conditions for an unsupported verdict were not met "
    "(efficacy claim, nothing cited, full search budget used, no search errors); "
    "recorded as insufficient evidence"
)


def retrieval_incomplete(state: PipelineState, claim_id: str) -> bool:
    """True if any search step recorded an error for this claim."""
    return any(
        e.claim_id == claim_id and e.node in _RETRIEVAL_NODES for e in state.get("errors") or []
    )


def unproven_category(state: PipelineState, claim_id: str) -> bool:
    """An efficacy claim (§7). T51: a statement about study design, quality or
    quantity that asserts no effect ("these studies are observational") never is,
    whatever category it carries: the fixed rules are checked here as well as in the extractor,
    so a claim from any path (an older run, the single-call fallback) is covered."""
    for c in state.get("claims") or []:
        if c.claim_id == claim_id:
            return (
                c.requires_verification
                and (c.claim_category or "").strip() in UNPROVEN_CATEGORIES
                and not is_evidence_meta(c.claim_text)
            )
    return False


def unproven_eligible(state: PipelineState, claim_id: str) -> bool:
    """The claim may be judged UNSUPPORTED at all: an efficacy claim whose searches ran
    without error. The verifier checks this before it accepts or produces the verdict."""
    return unproven_category(state, claim_id) and not retrieval_incomplete(state, claim_id)


def retrieval_budget_spent(state: PipelineState, claim_id: str, budgets: Budgets = DEFAULT_BUDGETS) -> bool:
    """The claim's full search budget (initial search + reformulations) has been used."""
    return state.get("retrieval_attempts", {}).get(claim_id, 0) >= budgets.max_retrieval_attempts


def unproven_allowed(
    state: PipelineState, v: VerificationResult, budgets: Budgets = DEFAULT_BUDGETS
) -> bool:
    """Whether an UNSUPPORTED verdict may reach the judge (§7, D1 = B): an efficacy
    claim, nothing cited either way, the full search budget used, no search errors."""
    return (
        not v.supporting_evidence_ids
        and not v.contradicting_evidence_ids
        and unproven_eligible(state, v.claim_id)
        and retrieval_budget_spent(state, v.claim_id, budgets)
    )


ABSTENTION_LIMITATION = (
    "the critic's objection was not resolved within the loop budget; "
    "verdict withheld (insufficient evidence)"
)

# T67 (1), lead 2026-11-26: when the budget runs out and the critic still objects, the
# judge uses the verifier's stored verdict and the case goes to review
# (``second_check_disagreed:<cid>``). Withdrawal (``ABSTENTION_LIMITATION``) is kept
# only for hard failures (:func:`verdict_hard_failure`).
# ON (lead decision 2026-11-27 ~00:10 UTC, overriding the replay gate): it fixed v71, v78,
# v87 and v122 and lost no correct tune label; T66 v114 (gold MISINFO) goes from one wrong
# label to another (CANNOT_RECOGNIZE -> DEBUNKING, through a REFUTES stance error on c1)
# and is sent to review with second_check_disagreed (evals/reports/T67/report.md).
KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED = True
SECOND_CHECK_REASON = "second_check_disagreed"

# T69 (lead-approved queue row, 2026-11-28; design §7 and §9): a context-mismatched
# contradiction can't decide MISINFO alone. When on, (1) the verifier's tool schema gains
# the structured field ``evidence_context`` (does the contradicting evidence study the
# claim's population and exposure setting?), recorded as a limitation code
# (``judge.CONTEXT_MISMATCH_LIMITATION``), and (2) the judge sets aside the only
# ENDORSES + CONTRADICTED claim when that code is present and every contradicting record
# it cites is a narrative review or a lab / modelling study: review reason
# ``contradiction_context_mismatch:<cid>`` and the label falls through (as T67's
# ``thin_contradiction`` does). Trigger: production jobs cf2ea579 / f85f2daa (tune v135,
# golden NO_MISINFO). OFF: with it off, the verifier's schema and prompt and every label
# are byte-identical to before T69. Turning it on is a lead decision.
CONTEXT_MISMATCH_RULE = False
CONTEXT_MISMATCH_LIMITATION = "evidence_context_mismatch"  # stored as "<code>:<kind>"
CONTEXT_MISMATCH_KINDS = ("different_population", "different_exposure_setting")
EVIDENCE_CONTEXT_VALUES = ("matches", *CONTEXT_MISMATCH_KINDS)

# T70 (lead-approved queue row, 2026-11-28; design §4, §6, §7, §9): judge each claim as
# meant in its video. When on: extraction (prompt extract_v5) adds a grounded, structured
# ``context`` per claim and a one-line video topic; the query planner adds the claim's
# grounded context to its searches; the verifier (prompt verify_v4) sees the context and
# fills T69's ``evidence_context`` field (one more value, ``partial``) for every verdict,
# from which code derives ``setting_match`` (same / partial / different); a claim the
# context softened (contradicted as stated, not as meant) is set aside by the judge and
# reviewed. Universal-scope claims are judged as stated. Turning it on also needs
# routing.yaml to route extract_claims to extract_v5 and verify_claims to verify_v4
# (checked when the nodes are built). OFF: every request, state and output is
# byte-identical to before T70. Turning it on is a lead decision.
CLAIM_CONTEXT = False
# evidence_context values with CLAIM_CONTEXT on (T69's three plus ``partial``) and the
# setting_match each maps to. One model field; setting_match is derived, never asked.
CLAIM_CONTEXT_EVIDENCE_VALUES = ("matches", "partial", *CONTEXT_MISMATCH_KINDS)
SETTING_MATCH = {"matches": "same", "partial": "partial",
                 "different_population": "different", "different_exposure_setting": "different"}
SETTING_MATCH_LIMITATION = "setting_match"  # stored as "setting_match:<same|partial|different>"
SOFTENED_LIMITATION = "softened_by_context"  # contradicted as stated, not as meant

# T73 (lead-approved queue row; design §6): retrieval v2. When on, each claim's first search round runs
# a bundle (PICO question from the claim + its T70 context, Tier 1 review/guideline filter, bare claim
# words), records each record's evidence tier, demotes cause-vs-treatment drift, fills missing abstracts
# by EFetch before verification, and (only if a Fact Check client is injected) looks up prior fact-checks.
# OFF: every request, state field and output is byte-identical to before T73. Turning it on is a lead decision.
RETRIEVAL_V2 = False

# T81 (design §6): retrieval v3, only with RETRIEVAL_V2 on. Universal claims are searched with their T70 subject/outcome
# filling an empty side, else the topic's one intervention; degenerate free-text rungs are not run; rerank uses the same frame.
# OFF: byte-identical to before T81. Not in any label policy; turning it on is a lead decision.
RETRIEVAL_V3 = False

# T84 (design §6): retrieval v4, only with RETRIEVAL_V2 on (extends the v2 or v3 plan). First round adds 3-5 searches written by
# the search_assist step (Haiku, prompt search_assist_v3; route in routing.yaml switch_routes), run 40 deep on PubMed and Europe
# PMC (deduplicated by PMID/DOI); rerank also scores the model's concepts. OFF: byte-identical. Not in any label policy.
RETRIEVAL_V4 = False

# T85 (design §6): two-stage rerank. The lexical reranker narrows each pool to its top 40 (rerank_llm.STAGE1_N); the rerank_llm
# step (Haiku, prompt rerank_v1; route in routing.yaml switch_routes) judges each against the claim + grounded context; code keeps
# the top 10 by model relevance (ties: evidence tier, lexical score) with a diversity guard. OFF: byte-identical. Not in any label policy.
RERANK_LLM = False


# T74 (design §5, §7): verifier and stance v5 (prompts verify_v5, stance_v3): contested evidence
# is MIXED, non-applicable evidence is INSUFFICIENT (code post-checks in verifier.py), one
# video-level frame, whole-video stance with myth/list/header rules. OFF: byte-identical.
VERIFY_V5 = False

# T75 (design §4, §9): claim selection and central-claim aggregation. Both OFF: byte-identical.
# CLAIM_SELECTION (§4): extraction (prompt extract_v6) gives each claim a structured ``role``
# (thesis_or_recommendation / supporting_fact / aside / quoted_or_opposing) and a
# ``check_worthy`` flag (health-harm relevant); code ranks them and only the top
# ``claim_selection.MAX_VERIFIED`` (3-5) are searched and verified. The rest are stored in
# ``claim_roles`` as not selected and shown as "not checked".
CLAIM_SELECTION = False
# CENTRAL_AGGREGATION (§9): only central (thesis / supporting) claims decide a label; MISINFO
# also needs the claim to be check-worthy, with no material evidence conflict and applicable
# evidence; a contradicted peripheral claim raises ``partly_inaccurate:<cid>`` and never decides;
# the video frame (T74) disagreeing with the label raises ``frame_disagrees`` (review only).
CENTRAL_AGGREGATION = False

# T79 (1) (design §10; bug from the T76 investigation): the quote check reads on-screen text
# whitespace-insensitively and across adjacent OCR lines of one text block. OCR drops or adds
# spaces ("Howto know ifyou have") and splits one caption into lines ("... have" + "ADHD:"
# at the same time), so a correct quote of the screen was flagged "not in the video" (review
# reason ``validation_failed:quote_membership:<cid>`` on every claim). Speech and claim-text
# matching are unchanged. Not a label rule (labels never read it), so it is not part of
# ``label_policy``. OFF: validation output is byte-identical to before T79. It changes which
# videos v1 sends to review, so turning it on is the lead's decision (recommended: on).
OCR_QUOTE_MATCH = False

# T79 (2) (design §7): sign / diagnostic claims ("X is a sign / symptom / test / way to know you
# have Y"). Needs VERIFY_V5 on too and verify_claims routed to prompt verify_v6 (verify_v5 plus
# this rule). The tool asks two structured questions, ``claim_type`` and
# ``specificity_supported`` (+ ``specificity_evidence_ids``), and a code post-check
# (``verifier.apply_sign_post_check``) never lets association-only evidence give SUPPORTED: no
# specificity -> CONTRADICTED when a cited record shows X is common / nonspecific, else
# INSUFFICIENT_EVIDENCE. OFF: byte-identical. Not in ``LABEL_POLICIES`` (v1 or v2): adding it to
# v2 is the lead's decision (see the T79 PR).
VERIFY_V6 = False
# T88 (design §8; measurement in evals/reports/T88): how the critic runs. Read when the critique node
# is built (critic.make_critique_verification). Not a label rule and not in LABEL_POLICIES.
# - "on" (default): today's behaviour, byte-identical to before T88 (sha256 test in test_critic_mode_t88.py).
# - "skip": the critic is not run: no model call and no code checks, so no critic_results, no
#   re-verification or critic-driven search round, and no critic_escalated / budget_exhausted /
#   second_check_disagreed reasons. Note: an UNSUPPORTED verdict then rarely reaches the judge (T30 needs
#   the full search budget, which the critic's search_budget check drives), so v120-style "unproven" labels
#   are lost (T88 replay).
# - "structured": the critic answers with prompt critic_v2, whose tool adds the required field
#   ``proposed_verdict``. A model REVISE_VERIFICATION counts only when ``proposed_verdict`` differs from
#   the verdict under review; otherwise the model's decision is APPROVE (its issues are kept as notes and
#   the check ``model:revise_not_counted`` is recorded). Code checks, RETRIEVE_MORE and ESCALATE are unchanged.
#   Needs routing.yaml to route ``critique`` to critic_v2 (checked when the node is built).
# Changing it is the lead's decision.
CRITIC_MODE = "on"
CRITIC_MODES = ("on", "skip", "structured")

NO_AUDIO_OUT_OF_SCOPE = True  # ON by the lead's decision of 2026-11-29 (no-audio videos are out of scope). T82 (§2, §11): no usable speech -> CANNOT_RECOGNIZE out_of_scope:no_audio, no model calls; rule in app.core.extraction.speech_scope. Not a label policy.


# ------------------------------------------------------------------ label policy (T75)

# One named setting for the whole rule combination (``label_policy`` in config/routing.yaml),
# so the live combination is explicit. Each entry lists every switch it sets: module, name,
# value. ``v1`` is today's shipped behaviour (the module defaults, checked by a test); ``v2``
# turns every newer rule on. ``RETRIEVAL_V2`` (T73) is set only when that switch exists in
# this module (T73 runs in parallel; the coordinator merges its line). Turning v2 on is a lead
# decision and also needs the v2 prompts in routing.yaml (checked when the nodes are built).
LABEL_POLICY_SWITCHES: tuple[tuple[str, str, str], ...] = (
    # (module, switch, what it is)
    ("routing", "KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED", "T67 change 1"),
    ("judge", "THIN_CONTRADICTION_RULE", "T67 change 2"),
    ("judge", "ANALYSIS_INCOMPLETE_RULE", "T67 change 3"),
    ("routing", "CONTEXT_MISMATCH_RULE", "T69"),
    ("routing", "CLAIM_CONTEXT", "T70"),
    ("routing", "RETRIEVAL_V2", "T73 (only when present)"),
    ("routing", "VERIFY_V5", "T74"),
    ("routing", "CLAIM_SELECTION", "T75 (a)"),
    ("routing", "CENTRAL_AGGREGATION", "T75 (b)"),
)
LABEL_POLICIES: dict[str, dict[str, bool]] = {
    "v1": {
        "KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED": True, "THIN_CONTRADICTION_RULE": False,
        "ANALYSIS_INCOMPLETE_RULE": True, "CONTEXT_MISMATCH_RULE": False, "CLAIM_CONTEXT": False,
        "RETRIEVAL_V2": False, "VERIFY_V5": False, "CLAIM_SELECTION": False, "CENTRAL_AGGREGATION": False,
    },
    # T67 change 2 (THIN_CONTRADICTION_RULE) stays off in v2: on the T75 replay it fixes no
    # video and makes three gold-MISINFO labels worse even with central aggregation on (T66 v88;
    # golden v119 and v177: well-cited Spanish and non-intervention contradictions read as thin).
    # Central aggregation already stops v65's thin peripheral claim (evals/reports/T75/report.md).
    # CENTRAL_AGGREGATION (T75 b) is OFF in v2 by the lead's decision (2026-11-29): on T78's
    # real-model tune states it was the only judge-layer switch that changed a label, and it lost
    # v23 (refuted myths tagged quoted_or_opposing left no central claim); T80 replay R1 10/18 vs
    # R0 9/18 (evals/reports/T80 on eval/T80, PR #170). The switch and its code stay.
    "v2": {
        "KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED": True, "THIN_CONTRADICTION_RULE": False,
        "ANALYSIS_INCOMPLETE_RULE": True, "CONTEXT_MISMATCH_RULE": True, "CLAIM_CONTEXT": True,
        "RETRIEVAL_V2": True, "VERIFY_V5": True, "CLAIM_SELECTION": True, "CENTRAL_AGGREGATION": False,
    },
}
DEFAULT_LABEL_POLICY = "v1"
# The prompts each policy needs in routing.yaml (the nodes check their own when built).
LABEL_POLICY_PROMPTS: dict[str, dict[str, str]] = {
    "v1": {},
    "v2": {"extract_claims": "extract_v6", "analyze_stance": "stance_v3", "verify_claims": "verify_v5"},
}


def _switch_modules() -> dict:
    import sys

    from app.core.graph import judge  # noqa: F401  (import here: judge imports this module)

    return {"routing": sys.modules[__name__], "judge": sys.modules["app.core.graph.judge"]}


def label_policy_values(name: str) -> dict[str, bool]:
    """The switch values a policy sets (unknown name: ``ValueError``)."""
    if name not in LABEL_POLICIES:
        raise ValueError(f"unknown label_policy {name!r}; known: {sorted(LABEL_POLICIES)}")
    return dict(LABEL_POLICIES[name])


def apply_label_policy(name: str) -> dict[str, bool]:
    """Set every switch the policy names; returns what was set. ``RETRIEVAL_V2`` is set only
    when the switch exists (T73). Called once, when the production graph is built."""
    values = label_policy_values(name)
    mods = _switch_modules()
    applied: dict[str, bool] = {}
    for module, switch, _what in LABEL_POLICY_SWITCHES:
        mod = mods[module]
        if not hasattr(mod, switch):
            continue  # T73's RETRIEVAL_V2 before it is merged
        setattr(mod, switch, values[switch])
        applied[switch] = values[switch]
    return applied


def current_label_policy() -> dict[str, bool]:
    """The live value of every policy switch present in the code."""
    mods = _switch_modules()
    return {switch: getattr(mods[m], switch) for m, switch, _ in LABEL_POLICY_SWITCHES if hasattr(mods[m], switch)}


def matching_label_policy() -> Optional[str]:
    """The policy whose switches all equal the live values, or None (a hand-mixed combination)."""
    live = current_label_policy()
    for name, values in LABEL_POLICIES.items():
        if all(values[k] == v for k, v in live.items()):
            return name
    return None


def check_label_policy_prompts(name: str, prompts: dict[str, str]) -> list[str]:
    """Steps whose routed prompt is not the one the policy needs (empty: fine)."""
    need = LABEL_POLICY_PROMPTS.get(name, {})
    return [f"{step} routes to {prompts.get(step)!r}, label_policy {name} needs {want!r}"
            for step, want in need.items() if prompts.get(step) != want]


def context_mismatch_rule_on() -> bool:
    """T69's set-aside reads the mismatch code under its own switch or under T70's."""
    return CONTEXT_MISMATCH_RULE or CLAIM_CONTEXT


SECOND_CHECK_LIMITATION = (
    "a second automated check still disagreed with this verdict when the review budget ran out; "
    "the verdict is kept and sent to a person"
)
_EVIDENCE_KEYS = ("retrieved_evidence", "reranked_evidence", "library_evidence", "found_study_evidence")


def _claim_evidence_ids(state: PipelineState, claim_id: str) -> set[str]:
    out: set[str] = set()
    for key in _EVIDENCE_KEYS:
        out.update(e.evidence_id for e in (state.get(key) or {}).get(claim_id) or [])
    return out


def verdict_hard_failure(state: PipelineState, v: VerificationResult) -> bool:
    """T67 (1): the verdict can't be trusted whatever the critic said: it cites evidence
    that was not retrieved for this claim (invalid / uncited evidence), a guardrail
    rejected something for this claim, or the verifier failed on it (an unretried
    model error). Repair requests that later succeeded are not failures."""
    cited = {*v.supporting_evidence_ids, *v.contradicting_evidence_ids}
    if cited - _claim_evidence_ids(state, v.claim_id):
        return True
    for e in state.get("errors") or []:
        if e.claim_id != v.claim_id:
            continue
        if e.message.startswith(GUARDRAIL_ERROR_PREFIX):
            return True
        if e.node == VERIFY_CLAIMS and e.retryable:
            return True
    return False


def _cites_something(v: VerificationResult) -> bool:
    return bool(v.supporting_evidence_ids or v.contradicting_evidence_ids)


def second_check_disagreed_ids(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """T67 (1): exhausted claims whose stored, cited verdict the judge keeps although the
    critic (shown to users as "a second automated check") still objected."""
    if not KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED:
        return []
    results = state.get("verification_results", {}) or {}
    out = []
    for cid in exhausted_claim_ids(state, budgets):
        v = results.get(cid)
        if v is None or not _cites_something(v) and v.verdict in (Verdict.INSUFFICIENT_EVIDENCE, Verdict.UNSUPPORTED):
            continue  # nothing cited: nothing objected-to is being kept (unchanged since T07)
        if verdict_hard_failure(state, v):
            continue
        out.append(cid)
    return out


def verdicts_for_judge(
    state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS
) -> dict[str, VerificationResult]:
    """The verdicts the judge may use (§8 "When the budget runs out, the claim ends as
    insufficient evidence or goes to review").

    T67 (1), lead 2026-11-26: a claim whose critic still asked for more work when the
    budget ran out keeps its stored verdict (with ``SECOND_CHECK_LIMITATION`` and the
    critic's issues appended to its limitations) and the case goes to review
    (``second_check_disagreed:<cid>``, from ``critic_review_reasons``). It abstains as
    INSUFFICIENT_EVIDENCE with no citations (T07) only on a hard failure
    (:func:`verdict_hard_failure`), or for every objected-to verdict when
    ``KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED`` is False. An ESCALATE keeps its
    verdict, so the reviewer sees a proposed label (§12). The stored
    ``verification_results`` are not changed.

    T30: an UNSUPPORTED verdict that fails ``unproven_allowed`` (not an efficacy claim,
    something cited, search budget not used up, or a search error) is passed on as
    INSUFFICIENT_EVIDENCE.
    """
    out = dict(state.get("verification_results", {}))
    kept = set(second_check_disagreed_ids(state, budgets))
    critics = state.get("critic_results", {}) or {}
    for cid in exhausted_claim_ids(state, budgets):
        v = out.get(cid)
        if v is None or v.verdict in (Verdict.INSUFFICIENT_EVIDENCE, Verdict.UNSUPPORTED) and not _cites_something(v):
            # Nothing cited: there is no objected-to evidence to withhold. An
            # UNSUPPORTED claim whose budget ran out is exactly "the full search found
            # nothing" (T30), so it keeps its verdict (gated below).
            continue
        if cid in kept:
            issues = [i for i in (getattr(critics.get(cid), "issues", None) or []) if i]
            note = SECOND_CHECK_LIMITATION + (": " + "; ".join(issues) if issues else "")
            out[cid] = v.model_copy(update={"limitations": [*v.limitations, note]})
            continue
        out[cid] = v.model_copy(update={
            "verdict": Verdict.INSUFFICIENT_EVIDENCE,
            "supporting_evidence_ids": [],
            "contradicting_evidence_ids": [],
            "limitations": [*v.limitations, ABSTENTION_LIMITATION],
        })
    # T30: an UNSUPPORTED verdict reaches the judge only if §7's conditions hold;
    # otherwise the claim is judged INSUFFICIENT_EVIDENCE.
    for cid, v in list(out.items()):
        if v.verdict == Verdict.UNSUPPORTED and not unproven_allowed(state, v, budgets):
            out[cid] = v.model_copy(update={
                "verdict": Verdict.INSUFFICIENT_EVIDENCE,
                "limitations": [*v.limitations, UNPROVEN_DOWNGRADE_LIMITATION],
            })
    return out


def critic_review_reasons(state: PipelineState, budgets: Budgets = DEFAULT_BUDGETS) -> list[str]:
    """Review reasons that come from the critic loop (§8, §12): an ESCALATE or a review
    flag from the critic, every claim whose budget ran out, and (T67) every exhausted
    claim whose verdict the judge kept although the critic still objected. T09: keep
    this call when replacing the ``route_for_review`` stub."""
    reasons: list[str] = []
    for cid, c in state.get("critic_results", {}).items():
        if c.decision == CriticDecision.ESCALATE or c.requires_review:
            reasons.append(f"critic_escalated:{cid}")
    reasons += [f"budget_exhausted:{cid}" for cid in exhausted_claim_ids(state, budgets)]
    reasons += [f"{SECOND_CHECK_REASON}:{cid}" for cid in second_check_disagreed_ids(state, budgets)]
    return list(dict.fromkeys(reasons))


# ------------------------------------------------------------------- routers


def route_after_stance(state: PipelineState) -> str:
    """No verifiable claims → straight to the judge (§4 "no claims at all")."""
    return PLAN_RETRIEVAL if verifiable_claim_ids(state) else JUDGE_CLASSIFICATION


def make_route_after_retrieval(budgets: Budgets = DEFAULT_BUDGETS):
    """Empty results with budget left → plan a broader query; otherwise rerank (§6)."""

    def route_after_retrieval(state: PipelineState) -> str:
        return PLAN_RETRIEVAL if claims_to_broaden(state, budgets) else RERANK_EVIDENCE

    return route_after_retrieval


def make_route_after_critic(budgets: Budgets = DEFAULT_BUDGETS):
    """Critic decision → retrieve more / re-verify / judge (§8).

    More evidence takes priority: a claim waiting on a revision is re-verified in the
    same pass after the new evidence arrives. ESCALATE and exhausted budgets go on to
    the judge, so the reviewer sees a proposed label; the review rule after validation
    then sends the case to a person (§11, §12).
    """

    def route_after_critic(state: PipelineState) -> str:
        if any(_decision(state, c) == CriticDecision.RETRIEVE_MORE for c in claims_to_retrieve(state, budgets)):
            return PLAN_RETRIEVAL
        if any(
            _decision(state, c) == CriticDecision.REVISE_VERIFICATION
            for c in claims_to_verify(state, budgets)
        ):
            return VERIFY_CLAIMS
        return JUDGE_CLASSIFICATION

    return route_after_critic


def route_after_validation(state: PipelineState) -> str:
    """Validation failed in the judge's own output, first time → re-run the judge once
    (§10 "one repair attempt"); otherwise on to the review rule, which sends any
    remaining failure to a person."""
    from app.core.graph.validation import needs_repair  # validation imports routing

    return JUDGE_CLASSIFICATION if needs_repair(state) else ROUTE_FOR_REVIEW


def route_after_policy(state: PipelineState) -> str:
    """Review rule outcome → human review or persist (§10–§12)."""
    return HUMAN_REVIEW if state.get("requires_human_review") else PERSIST_RESULT
