// T77 test fixture: a pending result with many review reasons (22), modelled on the
// shape of a production result that showed 22 chips. Invented claims and text, in the
// API shape of backend/app/api/result_models.py; no real user data, ids or paths.

import type { RawClaim, RawReason, RawResult } from "@/lib/api/result-types";

type V = "SUPPORTED" | "CONTRADICTED" | "MIXED" | "INSUFFICIENT_EVIDENCE" | "NOT_VERIFIABLE" | "UNSUPPORTED" | string | null;

const claim = (n: number, verdict: V, opts: Partial<RawClaim> = {}): RawClaim => ({
  claim_id: `c${n}`,
  text: `Invented claim number ${n} about a remedy.`,
  category: "treatment_efficacy",
  start_seconds: n * 5,
  end_seconds: n * 5 + 4,
  deciding: false,
  stance: "ENDORSES",
  verdict: verdict as RawClaim["verdict"],
  verdict_explanation: verdict ? `Invented explanation for claim ${n}.` : "",
  limitations: [],
  modality: "speech",
  source_segment_ids: [],
  stance_rationale: "",
  stance_quotes: [],
  evidence: [],
  ...opts,
});

/** Claim verdicts, in time order. c3 decides the label; c8 is screen-only; c12 has an unknown verdict. */
const CLAIMS: RawClaim[] = [
  claim(1, "INSUFFICIENT_EVIDENCE"),
  claim(2, "SUPPORTED"),
  claim(3, "CONTRADICTED", { deciding: true }),
  claim(4, "NOT_VERIFIABLE"),
  claim(5, "MIXED"),
  claim(6, "INSUFFICIENT_EVIDENCE"),
  claim(7, "UNSUPPORTED"),
  claim(8, "INSUFFICIENT_EVIDENCE", {
    modality: "screen",
    text: "ON-SCREEN INVENTED CLAIM",
    quote_source: "screen",
    screen_quote: "ON-SCREEN INVENTED CLAIM",
    speaker_quote: null,
  }),
  claim(9, "INSUFFICIENT_EVIDENCE"),
  claim(10, "CONTRADICTED"),
  claim(11, "NOT_VERIFIABLE"),
  // A verdict value this frontend doesn't know yet (e.g. from a later backend task).
  claim(12, "PARTLY_INACCURATE"),
];

const r = (code: string, claimId: string | null, raw: string): RawReason => ({ code, rule: code, claim_id: claimId, text: "", raw });

/** 22 reasons: 5 known groups plus 2 unknown codes. Text is empty, so the UI uses its own wording. */
export const MANY_REASONS: RawReason[] = [
  r("weak_evidence", "c1", "weak_evidence:c1"),
  r("weak_evidence", "c6", "weak_evidence:c6"),
  r("weak_evidence", "c8", "weak_evidence:c8"),
  r("weak_evidence", "c9", "weak_evidence:c9"),
  r("weak_study_types", "c3", "weak_study_types:c3"),
  r("weak_study_types", "c7", "weak_study_types:c7"),
  r("high_risk_uncertain", "c1", "high_risk_uncertain:c1"),
  r("high_risk_uncertain", "c6", "high_risk_uncertain:c6"),
  r("unproven_claim", "c7", "unproven_claim:c7"),
  r("conflicting_evidence", "c5", "conflicting_evidence:c5"),
  r("mixed_evidence", "c5", "judge:mixed_evidence:c5"),
  r("critic_escalated", "c3", "critic_escalated:c3"),
  r("critic_escalated", "c10", "critic_escalated:c10"),
  r("second_check_disagreed", "c10", "second_check_disagreed:c10"),
  r("contradiction_context_mismatch", "c10", "judge:contradiction_context_mismatch:c10"),
  r("softened_by_context", "c3", "judge:softened_by_context:c3"),
  r("unclear_stance", "c4", "unclear_stance:c4"),
  r("budget_exhausted", "c9", "budget_exhausted:c9"),
  r("verification_failed", "c11", "judge:verification_failed:c11"),
  r("main_claims_unchecked", null, "main_claims_unchecked"),
  // Unknown to this frontend: must land in "Other reasons", never be dropped.
  r("evidence_conflict", "c2", "judge:evidence_conflict:c2"),
  r("verdict_adjustment", null, "verdict_adjustment"),
];

export const MANY_CHIPS: RawResult = {
  job_id: "mock-job-t77",
  video_id: "mock-video-t77",
  filename: "many-flags.mp4",
  status: "REVIEW_REQUIRED",
  label: "MISINFO",
  misinfo_basis: "contradicted",
  confidence: 0.5,
  explanation: "Invented explanation: the speaker promotes claim 3, which the evidence contradicts.",
  decision_rule: "endorsed_contradicted",
  deciding_claim_ids: ["c3"],
  transcript_segments: [],
  ocr_segments: [],
  review: {
    status: "REVIEW_REQUIRED",
    reasons: MANY_REASONS.map((x) => x.raw),
    case_status: "OPEN",
    resolved: false,
    reason_details: MANY_REASONS,
  },
  claims: CLAIMS,
};
