"""Evidence tiers and the retrieval-v2 trail records (T73, design §6; switch
``routing.RETRIEVAL_V2``, off).

- **Tier 0**: prior fact-checks (ClaimReview, ``fact_check.py``). Held in the trail, not
  passed to the verifier: how a verdict may use a prior fact-check is the verifier's
  decision (T74 owns it), and a fact-check is not evidence about the health effect itself.
- **Tier 1**: evidence syntheses and guidance: systematic reviews and meta-analyses
  (including Cochrane reviews), practice guidelines, and the allow-listed authoritative
  references (T17).
- **Tier 2**: everything else: primary studies (trials, cohorts, case reports, animal and
  lab work) and the rest (narrative reviews, opinion, untyped records). The study type in
  ``basis`` says which.

``evidence_tier`` is a lookup on fields every record already carries (source, study type,
journal), so the tier of any stored record can be recomputed. The records below are the
graph-state shapes v2 writes (``retrieval_v2_trail``, ``evidence_tiers``); they are
written only with the switch on, so states without it are unchanged.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.core.retrieval.schemas import EvidenceRecord

TIER_FACT_CHECK = 0
TIER_SYNTHESIS = 1
TIER_PRIMARY = 2
_TIER1_TYPES = frozenset({"systematic_review", "guideline"})


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def evidence_tier(record: EvidenceRecord) -> tuple[int, str]:
    """``(tier, basis)`` of one record: 1 for a reference, a systematic review or
    meta-analysis, a guideline or a Cochrane review; 2 otherwise."""
    if record.source == "reference":
        return TIER_SYNTHESIS, "reference"
    st = record.study_type
    if st is None:
        from app.core.retrieval.rerank import classify_study

        st = classify_study(record).value
    if st in _TIER1_TYPES:
        return TIER_SYNTHESIS, f"study_type:{st}"
    if "cochrane" in (record.journal or "").lower():
        return TIER_SYNTHESIS, "cochrane"
    return TIER_PRIMARY, f"study_type:{st}"


class V2Query(_Record):
    """One query a v2 round ran (``tier`` 1: Tier 1 filter; 2: as planned)."""

    tier: int
    kind: str
    query: str
    hits: Optional[int] = None
    records: Optional[int] = None
    new_records: int = 0
    from_cache: Optional[bool] = None
    error: Optional[str] = None  # exception type only, never its message


class FactCheck(_Record):
    """One prior fact-check (Tier 0) from a ClaimReview. Every text field is untrusted
    third-party text, sanitised and truncated; it is shown fenced, never followed."""

    claim_text: str
    claimant: str = ""
    claim_date: Optional[str] = None
    publisher: str = ""
    site: str = ""
    url: str = ""
    title: str = ""
    review_date: Optional[str] = None
    rating: str = ""
    language: str = ""
    relevance: float = 0.0


class RetrievalV2Round(_Record):
    """What one v2 ``retrieve_evidence`` round did for one claim, next to its
    ``SearchRound`` (same round number). ``question`` is on the first round only."""

    round: int
    queries: list[V2Query] = Field(default_factory=list)
    question: Optional[dict] = None
    fact_checks: list[FactCheck] = Field(default_factory=list)
    # off | not_configured | ok | no_match | error:<type>
    fact_check_status: Optional[str] = None


class EvidenceTier(_Record):
    tier: int
    basis: str


class EvidenceTierTrail(_Record):
    """Per claim, written by ``rerank_evidence`` each round: the tier of every record the
    claim kept, which records got their abstract by EFetch, which the drift check
    demoted, and which Tier 1 records were kept by the reserve rule."""

    tiers: dict[str, EvidenceTier] = Field(default_factory=dict)
    abstracts_filled: list[str] = Field(default_factory=list)
    abstracts_missing: list[str] = Field(default_factory=list)  # tried, PubMed has none
    abstract_fill_error: Optional[str] = None
    drift_demoted: list[str] = Field(default_factory=list)
    tier1_reserved: list[str] = Field(default_factory=list)


__all__ = [
    "EvidenceTier", "EvidenceTierTrail", "FactCheck", "RetrievalV2Round", "TIER_FACT_CHECK", "TIER_PRIMARY",
    "TIER_SYNTHESIS", "V2Query", "evidence_tier",
]
