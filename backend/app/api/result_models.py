"""Typed response models for the result API (target design §12, §17; T26).

Every field the existing ``GET /jobs/{job_id}/result`` returned is kept with the same
name and meaning; T26's fields are additions. The current frontend reads ``review`` as
``{status, reasons: string[]} | null`` and ``claims[].evidence[]`` with
``evidence_id/title/pmid/url/study_type/relation``; those keep their shape.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_serializer

from app.core.schemas.search_trail import SearchTrailView
from app.services.review_reasons import ReasonView

Modality = Literal["speech", "screen", "both"]
SourceKind = Literal["pubmed", "reference", "library", "journal_doi", "other"]
# OPEN case → REVIEW_REQUIRED (what the current frontend checks). Resolved cases:
# APPROVE → VERIFIED; CORRECT / MARK_INSUFFICIENT → CORRECTED; REJECT → REJECTED;
# REQUEST_REANALYSIS → REANALYSIS_REQUESTED. T55: a case closed by a deliberate
# re-analysis before anyone decided it → SUPERSEDED.
ReviewStatus = Literal["REVIEW_REQUIRED", "VERIFIED", "CORRECTED", "REJECTED", "REANALYSIS_REQUESTED",
                       "SUPERSEDED"]


class SegmentView(BaseModel):
    """A transcript (speech) or OCR (screen) segment with its timestamps."""

    segment_id: str
    source: Literal["speech", "screen"]
    start_seconds: float
    end_seconds: float
    text: str
    confidence: Optional[float] = None  # OCR only


class EvidenceView(BaseModel):
    # unchanged fields (T11)
    evidence_id: str
    title: str
    pmid: Optional[str] = None
    url: Optional[str] = None
    study_type: Optional[str] = None
    relation: str  # SUPPORTS | CONTRADICTS | CONSIDERED
    # T26
    source_kind: SourceKind
    doi: Optional[str] = None
    year: Optional[int] = None
    publisher: Optional[str] = None
    publication_type: list[str] = Field(default_factory=list)
    abstract_snippet: str = ""
    relevance_score: Optional[float] = None
    rank: Optional[int] = None
    retrieved_at: Optional[str] = None
    snapshot_sha256: Optional[str] = None
    # T65 (f): PubMed journal abbreviation (ISO / MedlineTA, e.g. "JAMA") and
    # publication date, ISO "YYYY", "YYYY-MM" or "YYYY-MM-DD" as precise as PubMed
    # gives. ``pub_date`` falls back to ``year`` ("YYYY") on rows stored before T65;
    # ``journal`` is then null. For journal_doi records ``journal`` is the Crossref
    # journal (also in ``publisher``, as before).
    journal: Optional[str] = None
    pub_date: Optional[str] = None


class StudyTypeCountView(BaseModel):
    """How many cited sources of one study type back or contradict a claim (T65 c).
    Counted from the same ``study_type`` field the source list shows."""

    study_type: str
    relation: str  # SUPPORTS | CONTRADICTS
    count: int


class CriticView(BaseModel):
    decision: str
    issues: list[str] = Field(default_factory=list)
    requires_review: bool = False


class ClaimSeverityView(BaseModel):
    claim_id: str
    severity: Optional[str] = None          # effective: the override if any, else the table's
    table_severity: Optional[str] = None
    basis: list[str] = Field(default_factory=list)
    misinfo_relevant: bool = False
    override: Optional[dict[str, Any]] = None


class ContextItemView(BaseModel):
    """One grounded piece of a claim's context (T70)."""

    field: Literal["subject", "exposure", "amount", "population", "outcome"]
    label: str  # plain words for the field ("exposure route or setting")
    text: str
    segment_ids: list[str] = Field(default_factory=list)


class ClaimContextView(BaseModel):
    """What the claim means in its video (T70, switch CLAIM_CONTEXT). Only grounded items
    are shown; a universal claim was judged as stated."""

    scope: Literal["specific", "universal"]
    items: list[ContextItemView] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)  # items dropped as ungrounded
    video_topic: Optional[str] = None
    # The verifier's structured answer, derived from its evidence_context field: do the
    # papers study the claim's setting as meant? same / partial / different.
    setting_match: Optional[Literal["same", "partial", "different"]] = None
    softened: bool = False  # contradicted as worded, not as meant: set aside and reviewed
    search_facets: list[dict[str, str]] = Field(default_factory=list)


class StanceDetailView(BaseModel):
    """The stance step's structured answers (T74, switch VERIFY_V5)."""

    framing: Optional[Literal["direct", "myth_then_correction", "list_item", "screen_header",
                              "quoted_other"]] = None
    correction_segment_ids: list[str] = Field(default_factory=list)
    stance_confidence: Optional[Literal["high", "low"]] = None
    low_confidence: bool = False  # sent to review
    post_check: Optional[str] = None  # the code check that rejected the answer (stance UNCLEAR)


class VideoFrameView(BaseModel):
    """How the whole video presents its claims (T74, switch VERIFY_V5): promoting,
    myth_busting, testimonial, news_report, satire or mixed, with the segments it rests on.
    A model's reading; it never decides a stance or a label by itself."""

    frame: Literal["promoting", "myth_busting", "testimonial", "news_report", "satire", "mixed"]
    segment_ids: list[str] = Field(default_factory=list)
    rationale: str = ""


# T70 fields, left out of the JSON when empty, so results without claim context (the
# switch off) serialize exactly as before. T74's fields likewise (switch VERIFY_V5).
_T70_OPTIONAL = ("context", "context_text", "quote_source", "screen_quote",
                 "evidence_conflict", "verdict_adjustment", "stance_detail",
                 "role", "check_worthy", "verification_status")


class ClaimView(BaseModel):
    # unchanged fields (T11)
    claim_id: str
    text: str
    category: str
    start_seconds: float
    end_seconds: float
    label: Optional[str] = None
    deciding: bool = False
    stance: Optional[str] = None
    verdict: Optional[str] = None
    verdict_explanation: str = ""
    limitations: list[str] = Field(default_factory=list)
    evidence: list[EvidenceView] = Field(default_factory=list)  # cited papers only
    # T26
    id: str  # stable row id, for GET /v1/claims/{id}/evidence
    claim_kind: Optional[str] = None
    requires_verification: bool = True
    source_segment_ids: list[str] = Field(default_factory=list)
    modality: Optional[Modality] = None
    stance_rationale: str = ""
    stance_segment_ids: list[str] = Field(default_factory=list)
    stance_quotes: list[SegmentView] = Field(default_factory=list)
    retrieval_attempts: Optional[int] = None
    critic: Optional[CriticView] = None
    severity: Optional[ClaimSeverityView] = None
    # T31: "How we searched". Null when the claim was never searched, for
    # single-call results, and for rows stored before T31.
    search_trail: Optional[SearchTrailView] = None
    # T65 (e): "The speaker says": the transcript words that carry the claim, the
    # best-overlap segment(s) within the claim's span. Null when no segment in the span
    # shares a content word with the claim.
    speaker_quote: Optional[str] = None
    speaker_quote_segment_ids: list[str] = Field(default_factory=list)
    # T65 (c): counts of the cited sources (``evidence``) by ``study_type`` and relation.
    study_type_counts: list[StudyTypeCountView] = Field(default_factory=list)
    # T70 (switch CLAIM_CONTEXT): the claim's context and "In context: ..." line; and
    # where the quote comes from: a screen-only claim is quoted from the screen ("On
    # screen: ..."), never as "The speaker says". Omitted from the JSON when None.
    context: Optional[ClaimContextView] = None
    context_text: Optional[str] = None
    quote_source: Optional[Literal["speech", "screen"]] = None
    screen_quote: Optional[str] = None
    # T74 (switch VERIFY_V5): do credible sources disagree (none / minor / material), which
    # code post-check changed the verdict (contradicted_to_mixed / contradicted_to_insufficient),
    # and the stance step's structured answers. Omitted from the JSON when None.
    evidence_conflict: Optional[Literal["none", "minor", "material"]] = None
    verdict_adjustment: Optional[Literal["contradicted_to_mixed", "contradicted_to_insufficient"]] = None
    stance_detail: Optional[StanceDetailView] = None
    # T75 (switch CLAIM_SELECTION): the claim's place in the video's argument, whether it is
    # health-harm relevant, and whether it was checked ("checked") or left unverified by claim
    # selection ("not_selected": shown as not checked). Omitted from the JSON when None.
    role: Optional[Literal["thesis_or_recommendation", "supporting_fact", "aside", "quoted_or_opposing"]] = None
    check_worthy: Optional[bool] = None
    verification_status: Optional[Literal["checked", "not_selected"]] = None

    @model_serializer(mode="wrap")
    def _omit_empty_t70(self, handler):
        data = handler(self)
        for key in _T70_OPTIONAL:
            if key in data and data[key] is None:
                del data[key]
        return data


class ReviewView(BaseModel):
    """The review case. Not null once a case exists, also after it is resolved."""

    # unchanged fields (T09/T11)
    status: ReviewStatus
    reasons: list[str] = Field(default_factory=list)
    # T26
    review_id: str
    case_status: Literal["OPEN", "RESOLVED", "SUPERSEDED"]
    resolved: bool  # a reviewer decided it (false while OPEN and when SUPERSEDED)
    action: Optional[str] = None
    reason_details: list[ReasonView] = Field(default_factory=list)
    rules_fired: list[dict[str, Any]] = Field(default_factory=list)
    severity: Optional[str] = None
    claim_severities: list[ClaimSeverityView] = Field(default_factory=list)
    severity_table_version: Optional[str] = None
    proposed_label: Optional[str] = None
    corrected_label: Optional[str] = None
    decision_reason: Optional[str] = None
    created_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    # T55: the re-analysis that superseded this case (case_status SUPERSEDED).
    superseded_by_job_id: Optional[str] = None


class PreviousJobView(BaseModel):
    """An earlier finished analysis of the same video (T55)."""

    job_id: str
    finished_at: Optional[datetime] = None  # when its result was stored
    label: str
    label_display: Optional[str] = None
    pipeline_version: Optional[str] = None
    status: str  # job status: SUCCESS, REVIEW_REQUIRED, or FAILED (rejected by a reviewer)


class LatestJobView(BaseModel):
    """The video's newest job when it isn't the one shown (T55): a re-analysis still
    running (PENDING / STARTED), or one that failed."""

    job_id: str
    status: str
    state: str
    error_code: Optional[str] = None
    created_at: Optional[datetime] = None


class JobResultResponse(BaseModel):
    """``GET /jobs/{job_id}/result``: the existing response plus T26's fields."""

    job_id: str
    filename: Optional[str] = None
    label: str
    confidence: float
    explanation: str
    evidence_snippets: list[Any] = Field(default_factory=list)
    citations: Optional[list[Any]] = None
    provider: str
    model_used: str
    latency_ms: int
    submitted_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    pipeline: Optional[str] = None
    fallback_reason: Optional[str] = None
    review: Optional[ReviewView] = None
    claims: list[ClaimView] = Field(default_factory=list)
    # T26
    video_id: Optional[str] = None
    status: Optional[str] = None  # job state
    pipeline_version: Optional[str] = None
    decision_rule: Optional[str] = None
    deciding_claim_ids: list[str] = Field(default_factory=list)
    # T30 (§9): why a MISINFO label was given ("contradicted", "denies_supported",
    # "unproven"; null otherwise) and the label as the interface shows it
    # ("MISINFO (unproven)", "CANNOT RECOGNIZE"). ``label`` itself is unchanged.
    misinfo_basis: Optional[str] = None
    label_display: Optional[str] = None
    # T36: pipeline_version is graph_v1+<short git sha>+p<routing hash> on new graph
    # results (plain "graph_v1" on older ones); the snapshot holds the prompt version and
    # model per step that the hash covers, for reproducing a printed report.
    routing_snapshot: Optional[dict[str, Any]] = None
    transcript_segments: list[SegmentView] = Field(default_factory=list)
    ocr_segments: list[SegmentView] = Field(default_factory=list)
    # T33: who started the job (``jobs.user_id``, the JWT ``sub``); NULL on legacy jobs.
    submitted_by: Optional[str] = None
    # T55: versions. Other finished analyses of this video (same owner) that came before
    # this one, newest first; the job this one re-analysed; the video's current result
    # (its newest finished job) and whether this is it; and the newest job if it is a
    # later run that hasn't finished.
    previous_jobs: list[PreviousJobView] = Field(default_factory=list)
    previous_job_id: Optional[str] = None
    current_job_id: Optional[str] = None
    is_current: bool = True
    latest_job: Optional[LatestJobView] = None
    # T74 (switch VERIFY_V5): the video's rhetorical frame. Omitted from the JSON when None,
    # so results without it serialize exactly as before.
    video_frame: Optional[VideoFrameView] = None

    @model_serializer(mode="wrap")
    def _omit_empty_t74(self, handler):
        data = handler(self)
        if "video_frame" in data and data["video_frame"] is None:
            del data["video_frame"]
        return data


class ClaimsResponse(BaseModel):
    job_id: str
    video_id: str
    claims: list[ClaimView]


class ClaimEvidenceResponse(BaseModel):
    claim_id: str
    id: str
    job_id: str
    evidence: list[EvidenceView]  # every paper the verifier saw, CONSIDERED included
