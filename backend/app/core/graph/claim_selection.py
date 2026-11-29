"""Claim selection (T75, design §4): which claims are central and which get verified.

Switch: ``routing.CLAIM_SELECTION`` (default OFF; part of ``label_policy: v2``). With it off
nothing here is called and every request, state and output is as before.

With it on, extraction (prompt ``extract_v6``) gives each claim two structured answers:

- ``role``: the claim's place in the video's argument.
  - ``thesis_or_recommendation``: a main point of the video, what it wants viewers to believe
    or do; in a video built to debunk or list claims, each debunked or listed claim.
  - ``supporting_fact``: a fact the video offers as backing for a main point.
  - ``aside``: a passing remark the main point does not need (a background statistic, a
    digression, a joke).
  - ``quoted_or_opposing``: someone else's claim, or the opposing view, that the speaker
    reports or answers while making their own point.
- ``check_worthy``: the claim is health-harm relevant: someone could act on it, or be misled
  by it, about their health (a treatment, prevention, risk, diet, dose, reproductive or medical
  decision). False for trivia, motives ("doctors lied"), media figures and opinions.

Code then ranks the verifiable claims (:func:`select_claims`): check-worthy first, then by role
(thesis, supporting, quoted/opposing, aside), then in video order. The first ``MAX_VERIFIED``
check-worthy claims are selected; when fewer than ``MIN_VERIFIED`` are check-worthy, the next
central claims fill up to ``MIN_VERIFIED`` (they are verified, but a claim that is not
check-worthy can never make a video MISINFO or DEBUNKING, §9). Every other claim is stored with
``selected = False``: it is not searched or verified (``routing.verifiable_claim_ids``) and is
shown as not checked.

**Central** (:func:`is_central`): ``thesis_or_recommendation`` and ``supporting_fact``. A claim
with no role record (an older state, a prompt that does not ask) counts as central and
check-worthy, so nothing is softened without a structured answer.

The role and the flag are a model's reading of untrusted video material (§15): they choose
what is checked and which claims may decide, never a verdict or a stance.
"""
from __future__ import annotations

from typing import Iterable, Literal, Mapping, Optional, Sequence

from pydantic import Field

from app.core.graph import routing as r
from app.core.graph.claim_context import ExtractedContext, ExtractedContextItem
from app.core.graph.state import CLAIM_ROLES, ClaimRole, GraphClaim
from app.core.guardrails.outputs import _Out

SELECTION_PROMPTS = frozenset({"extract_v6"})  # extraction prompts that ask for role / check_worthy
MAX_VERIFIED = 5
MIN_VERIFIED = 3

THESIS, SUPPORTING, ASIDE, OPPOSING = CLAIM_ROLES[0], CLAIM_ROLES[1], CLAIM_ROLES[2], CLAIM_ROLES[3]
CENTRAL_ROLES = frozenset({THESIS, SUPPORTING})
ROLE_PRIORITY = {THESIS: 0, SUPPORTING: 1, OPPOSING: 2, ASIDE: 3}
ROLE_LABELS = {  # plain words for readers (API); the frontend wording is T77's
    THESIS: "main point", SUPPORTING: "supporting fact", ASIDE: "aside",
    OPPOSING: "quoted or opposing view",
}
NOT_SELECTED_STATUS = "not_selected"  # API verification_status for a claim selection skipped


# ------------------------------------------------------------------ model output (strict)


class ExtractedClaimV6(_Out):
    """T70's ``ExtractedClaimV5`` plus ``role`` and ``check_worthy`` (both required)."""

    claim_text: str = Field(min_length=3, max_length=500)
    claim_category: str = Field(default="other", max_length=64)
    source_segment_ids: list[str] = Field(min_length=1, max_length=50)
    requires_verification: bool = True
    claim_kind: Optional[str] = Field(default=None, max_length=32)
    context: Optional[ExtractedContext] = None
    role: Literal["thesis_or_recommendation", "supporting_fact", "aside", "quoted_or_opposing"]
    check_worthy: bool


class ExtractionOutputV6(_Out):
    claims: list[ExtractedClaimV6] = Field(default_factory=list, max_length=200)
    video_topic: Optional[ExtractedContextItem] = None


# ------------------------------------------------------------------ tool schema

ROLE_SCHEMA: dict = {
    "type": "string", "enum": list(CLAIM_ROLES),
    "description": "The claim's place in the video's argument: thesis_or_recommendation (a main point, "
                   "or each debunked or listed claim in a myth or list video), supporting_fact (backs a "
                   "main point), aside (a passing remark), quoted_or_opposing (someone else's claim or the "
                   "opposing view, reported or answered while the speaker makes their own point).",
}
CHECK_WORTHY_SCHEMA: dict = {
    "type": "boolean",
    "description": "True if someone could act on this claim, or be misled by it, about their health. False "
                   "for trivia, motives, media figures and opinions.",
}


def extract_tool_v6(base: dict) -> dict:
    """``base`` (the record_claims tool, with T70's context fields when that switch is on) with
    ``role`` and ``check_worthy`` per claim, both required."""
    schema = base["input_schema"]
    item = schema["properties"]["claims"]["items"]
    item = {**item, "properties": {**item["properties"], "role": ROLE_SCHEMA, "check_worthy": CHECK_WORTHY_SCHEMA},
            "required": [*item.get("required", []), "role", "check_worthy"]}
    props = {**schema["properties"], "claims": {**schema["properties"]["claims"], "items": item}}
    return {**base, "input_schema": {**schema, "properties": props}}


ROLE_INSTRUCTION = (
    "\nFor every claim also give role and check_worthy (see the rules). They decide which claims are "
    "checked first; they are not a judgment of whether the claim is true.\n"
)


def check_prompts(extract_version: Optional[str]) -> None:
    """With the switch on, a prompt that does not ask for roles is a configuration error,
    caught when the node is built."""
    if not r.CLAIM_SELECTION:
        return
    if extract_version not in SELECTION_PROMPTS:
        raise ValueError(f"routing.CLAIM_SELECTION is on but extract_claims routes to {extract_version!r}; "
                         f"route it to one of {sorted(SELECTION_PROMPTS)} in config/routing.yaml")


# ------------------------------------------------------------------ selection


def is_central(role: Optional[str]) -> bool:
    """Thesis and supporting claims are central; no role record (None) counts as central."""
    return role is None or role in CENTRAL_ROLES


def merge_roles(roles: Sequence[tuple[str, bool]]) -> tuple[str, bool]:
    """One role for claims the dedup step merged: the most central role, check-worthy if any is."""
    role = min((x for x, _ in roles), key=lambda x: ROLE_PRIORITY[x])
    return role, any(cw for _, cw in roles)


def select_claims(
    claims: Sequence[GraphClaim], answers: Mapping[str, tuple[str, bool]],
    *, max_verified: int = MAX_VERIFIED, min_verified: int = MIN_VERIFIED,
) -> dict[str, ClaimRole]:
    """Rank and select (see the module docstring). ``answers``: claim_id -> (role, check_worthy).
    Claims without an answer are not given a record (they stay verifiable, as before). A claim
    that does not require verification is never selected."""
    order = {c.claim_id: i for i, c in enumerate(claims)}
    known = [c for c in claims if c.claim_id in answers]
    candidates = [c for c in known if c.requires_verification]
    ranked = sorted(candidates, key=lambda c: (not answers[c.claim_id][1], ROLE_PRIORITY[answers[c.claim_id][0]],
                                               order[c.claim_id]))
    chosen = [c.claim_id for c in ranked if answers[c.claim_id][1]][:max_verified]
    if len(chosen) < min_verified:
        for c in ranked:
            if len(chosen) >= min_verified:
                break
            if c.claim_id not in chosen and is_central(answers[c.claim_id][0]):
                chosen.append(c.claim_id)
    rank = {c.claim_id: i for i, c in enumerate(ranked, start=1)}
    chosen_set = set(chosen)
    return {
        c.claim_id: ClaimRole(claim_id=c.claim_id, role=answers[c.claim_id][0], check_worthy=answers[c.claim_id][1],
                              selected=c.claim_id in chosen_set, rank=rank.get(c.claim_id))
        for c in known
    }


def unselected_ids(roles: Mapping[str, ClaimRole]) -> list[str]:
    return [cid for cid, x in roles.items() if not x.selected]


# ------------------------------------------------------------------ persistence / API


def selection_payload(role: Optional[ClaimRole]) -> Optional[dict]:
    """What persistence keeps with the claim (search-trail JSON, as T70/T74 do: no migration)."""
    if role is None:
        return None
    return {"role": role.role, "check_worthy": role.check_worthy, "selected": role.selected, "rank": role.rank}


def payload_role(payload: Optional[dict]) -> Optional[ClaimRole]:
    if not isinstance(payload, dict):
        return None
    try:
        return ClaimRole(claim_id="_", role=payload.get("role"), check_worthy=bool(payload.get("check_worthy")),
                         selected=bool(payload.get("selected", True)), rank=payload.get("rank"))
    except ValueError:
        return None


def roles_of(views: Iterable) -> dict[str, Optional[str]]:
    return {v.claim_id: getattr(v, "role", None) for v in views}


__all__ = [
    "SELECTION_PROMPTS", "MAX_VERIFIED", "MIN_VERIFIED", "CENTRAL_ROLES", "ROLE_PRIORITY", "ROLE_LABELS",
    "ExtractionOutputV6", "extract_tool_v6", "check_prompts", "is_central", "merge_roles", "select_claims",
    "unselected_ids", "selection_payload", "payload_role", "NOT_SELECTED_STATUS", "ROLE_INSTRUCTION",
]
