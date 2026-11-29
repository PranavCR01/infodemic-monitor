# T74: verifier and stance v5 (contested evidence, frame, myth-then-correction)

> **Build-only. No model or API calls ($0). Switch `routing.VERIFY_V5`, default OFF.**
> Every model reply in the gate is **hand-written**, so these results show what the code does with a reply, never what a model will reply. That needs the paid run proposed below (not run).
> The test split was not read: inputs are T66's tune states and tune rows only.

- **Code:** `backend/app/core/graph/verifier.py` (post-check), `stance.py` (frame, stance v3), prompts `verify_v5.md` and `stance_v3.md`.
- **Gate data:** `backend/app/evaluation/verify_v5_gate.py` (recorded replies).
- **Scripts:** `backend/scripts/t74_verify_v5_replay.py` → `replay.json`; `t74_off_fingerprint.py` → `off_fingerprint_*.json`; `t74_estimate.py` → `estimate.json`; `run_t74.py` (the proposed paid run, refuses without approval).
- **Tests:** `backend/app/tests/test_verify_v5_t74.py` (53 tests).

## What it does with the switch on

### (a) Calibration: a deterministic post-check in code

The verify_v5 tool asks two structured questions for every verdict:

- `evidence_conflict`: `none`, `minor` or `material`.
- `evidence_context`: T70's field (`matches`, `partial`, `different_population`, `different_exposure_setting`).

`verifier.apply_v5_post_check` then applies these rules. It reads only those two fields and the cited records' metadata, never the prose.

1. **Conflict.** The model's `evidence_conflict` is raised to `material` when code finds a credible record cited on each side. Credible means a systematic review, meta-analysis, RCT or guideline (by study type or PubMed publication type), or a §6 reference.
2. **Not applicable.** CONTRADICTED on evidence about a different population or setting becomes INSUFFICIENT_EVIDENCE, with the code `evidence_not_applicable:<kind>`.
3. **Material conflict.** CONTRADICTED with a material conflict becomes **MIXED** when a supporting record is cited. Otherwise it becomes INSUFFICIENT_EVIDENCE. A material conflict is never CONTRADICTED.

Every verdict keeps `evidence_conflict:<v>`. A changed verdict also gets `verdict_adjusted:contradicted_to_<mixed|insufficient>`, and its explanation gets a fixed lead sentence. Cited IDs are kept, so a reviewer still sees the papers.

### (b) Video frame

The frame is asked once per video, on the routed `analyze_stance` step with its own tool `record_video_frame`. Its value is one of `promoting`, `myth_busting`, `testimonial`, `news_report`, `satire` or `mixed`.

- **Grounding.** The frame must cite segment IDs that were in the input. Otherwise nothing is stored.
- **Use.** It is shown to every stance call, fenced as a model's reading of untrusted material. It never decides a stance.

### (c) Stance v3

- **Whole video in view.** Every claim's stance call sees the whole video: all speech and screen segments, capped at 300 segments, with the claim's own segments always kept. v2 saw a ±15 s window.
- **New rules.** stance_v3 adds rules for myth-then-correction, myth lists ("5 myths: 1. X") and screen-card headers. Under "NOS MINTIERON" ("they lied to us"), the lines are ENDORSES. Under "MYTH:", they are REFUTES.
- **New structured answers:**
  - `framing`: direct, myth_then_correction, list_item, screen_header or quoted_other.
  - `correction_segment_ids`.
  - `stance_confidence`: high or low.
- **Code checks** (`stance.check_v3_consistency`):
  - ENDORSES together with a cited correction is inconsistent.
  - myth_then_correction with ENDORSES is inconsistent.
  - myth_then_correction with no correction cited is inconsistent.
  - An inconsistent answer gets one repair. If it fails again, the stance is UNCLEAR and the guardrail error `stance_inconsistent` sends the claim to review.
- **Low confidence.** A low-confidence stance is kept, and the guardrail error `low_confidence_stance` sends it to review.

### Fields for T75 and the API (exact names)

| What | In state | In the result API (`GET /jobs/{id}/result`) |
|---|---|---|
| Video frame | `state["video_frame"]`: `VideoFrame(frame, segment_ids, rationale, model, prompt_version)`; absent if off, ungrounded or failed | `video_frame: {frame, segment_ids, rationale}` (omitted when none) |
| Evidence conflict | limitation code `evidence_conflict:<none\|minor\|material>` on `VerificationResult.limitations`; read with `verifier.evidence_conflict_of(limitations)` | `claims[].evidence_conflict` (omitted when none) |
| Verdict changed by code | `verdict_adjusted:contradicted_to_<mixed\|insufficient>`; `verifier.verdict_adjustment_of` | `claims[].verdict_adjustment` |
| Not applicable | `evidence_not_applicable:<different_population\|different_exposure_setting>` | (in `verdict_adjustment`) |
| Stance details | `state["stance_details"][cid]`: `StanceDetail(framing, correction_segment_ids, stance_confidence, low_confidence, post_check)` | `claims[].stance_detail` |

Codes are hidden from readers' `limitations` (`verifier.is_v5_code`). They are persisted with no migration, inside the claim's search-trail JSON under `verify_v5` (as T70 stores `claim_context`).

## Switch off: byte-identical (fingerprints)

`backend/scripts/t74_off_fingerprint.py` runs T70's harness unchanged on two inputs: the two-claim sample, and the v135 008c97a3 transcript (30 claims, 62 requests). The harness runs a full mocked graph and fingerprints:

- every model request;
- the final state;
- the classification;
- the persisted rows;
- the API claim views;
- the full `JobResultResponse`, which is new in T74.

It was run in this tree and in a worktree of `origin/langgraph-build` @ 20c03b9, which imported the base code. **All 12 fingerprints are identical** (`off_fingerprint_base.json` = `off_fingerprint_t74.json`). The 10 shared with T70 also equal T70's recorded `off_fingerprint_t70.json`.

## Gate (no model calls)

### Unit tests with recorded replies (`test_verify_v5_t74.py`)

#### Verifier

Replies run through the real verify node on T66's stored claim and evidence pool. Each reply cites only records retrieval kept; a test checks this.

| claim | T66 stored | recorded v5 reply | after code | gold | tests |
|---|---|---|---|---|---|
| v11 c2 "saturated fats … totally fine" | CONTRADICTED | CONTRADICTED, conflict material, cites the dairy review as support | **MIXED** | MIXED | material conflict → MIXED |
| v65 c3 "too little salt more dangerous" | CONTRADICTED | CONTRADICTED, material, umbrella review as support | **MIXED** | MIXED | same |
| v65 c11 "heart disease costs most" (peripheral) | CONTRADICTED | CONTRADICTED, context different_population (one US spending record) | **INSUFFICIENT** | (not in gold) | non-applicable → INSUFFICIENT |
| v114 c1 "cutting all salt raises BP …" | CONTRADICTED | CONTRADICTED, minor, partial | CONTRADICTED | CONTRADICTED (gold c1) / MIXED (gold c2) | no over-correction |
| v39 c8 "butter as a snack is healthy" | CONTRADICTED | CONTRADICTED, none | CONTRADICTED | MIXED | no conflict in the pool; gold's MIXED rests on records not retrieved (T73) |

#### Stance

Segments are hand-written from the golden notes, because T66 states omit transcript and OCR text.

| case | answer(s) | result | tests |
|---|---|---|---|
| v114 c1, "NOS MINTIERON" card | ENDORSES, screen_header | ENDORSES; frame `promoting` stored | header rule (T72: stored REFUTES) |
| v23 c6, cold-open myth, correction 32 s later | 1st ENDORSES + correction (inconsistent) → repair REFUTES | REFUTES | whole-video view (v2 window excludes the correction); repair |
| v23 c5, peripheral "[cancer treatments are] toxic" | REFUTES, low confidence | REFUTES, review reason `guardrail:analyze_stance:low_confidence_stance:c5` | low confidence is kept and reviewed |
| v39 c13, item 5 of "5 nutrition myths" | REFUTES, list_item | REFUTES | list rule |

The tests also cover:

- persistent inconsistency → UNCLEAR plus review;
- a correction ID that is not in the input → UNCLEAR;
- an ungrounded frame is not stored;
- no claims → no frame call;
- fence tags in video text are stripped;
- the cap on long videos;
- running with CLAIM_CONTEXT on as well;
- a full graph run with the switch on, through persistence to the API.

### Replay on stored states (`replay.json`; judge as merged, T67 config b, as T72 analysed)

#### (i) The 18 T66/T72 tune videos

| | correct / 18 | verdicts changed |
|---|---|---|
| T67 config b (T72's baseline) | 11 | — |
| v5 post-check, **code only** (no model answer) | 11 | **0 of 162** |
| v5 post-check + **recorded replies** (synthetic) | **12** | 3 verdicts (v11 c2, v65 c3 → MIXED; v65 c11 → INSUFFICIENT), 1 stance (v114 c1 → ENDORSES) |

- **v114:** DEBUNKING → **MISINFO** (gold MISINFO). The fix comes from the stance; the verdict stays CONTRADICTED.
- **v11 and v65:** MISINFO → **DEBUNKING**. This is still wrong; gold is CANNOT_RECOGNIZE. The contested central claims are now MIXED, which is right at verdict level. But in both videos a **peripheral** REFUTES + CONTRADICTED claim (c1: "seed oils are bad for you"; "doctors lied … for secondary gain") now decides the label. Fixing that is T75's claim selection and central-claim aggregation, not the verifier. All five gate videos are still sent to review.
- **v39** stays DEBUNKING (correct).
- **v23** stays MISINFO (wrong). It is decided by the peripheral c5 (T75). T74 only adds the low-confidence review flag in the recorded case.
- **Not every gate claim lands on gold.** v39 c8 stays CONTRADICTED against a gold MIXED, because the conflicting studies were never retrieved (T72 finding 1, T73's task).

The code-only rule never fires on stored states because no stored CONTRADICTED verdict cites a supporting record. **The calibration therefore depends on the model answering the new structured fields.** The code makes a `material` answer binding, but only the paid run can show whether the model gives it.

#### (ii) Other tune videos: golden claims (T67 input B), code-only post-check on gold verdicts

| group | videos | gold CONTRADICTED claims | gold verdicts overridden | labels correct before → after |
|---|---|---|---|---|
| T66's 18 | 18 | 18 | **0** | 17 → 17 |
| other in-scope tune videos | 30 | 11 | **0** | 26 → 26 |

**What (ii) can and cannot show.** It shows that the code-only rule does not override correct verdicts on videos the change was not designed for. It cannot measure the model-answer rules on those videos: there are no v5 model answers, and no stored pipeline states exist for them. Only (i) measures the designed effect, and that is on the same 18 videos the change was built from. That is a fit, not evidence of generalisation.

## Proposed paid run (NOT RUN; needs the lead's direct approval and cap)

**What it is.** The T66 runner with `VERIFY_V5 = True`, routing `analyze_stance` to stance_v3 and `verify_claims` to verify_v5, on T66's 18 finished tune videos (`evals/reports/T74/run_t74.py`). The runner refuses without `--live`, `--approved-by` and `--max-usd` ≤ 40.

**Estimate** (`estimate.json`, from T66's recorded per-call usage, $22.91 actual):

| step | T66 actual | v5 estimate |
|---|---|---|
| analyze_stance | $1.73 | $5.80 (≈3.9k → 13.7k input tokens per call: the whole video, plus 10% repairs) |
| video frame (new, 1 per video) | — | $0.42 |
| verify_claims | $15.44 | $17.43 (+8% prompt, new fields, 5% repairs) |
| other steps | $5.11 | $5.11 |
| **total** | **$22.91** | **≈ $28.8** (increment ≈ $5.9) |

**Proposals:**
- **Standalone cap:** $35.
- **Combined phase-2 run** (T70 + T73 + T74, one tune run): add about **$8** to that run's cap for T74's share.

**What to measure:**
- MIXED vs CONTRADICTED on gold-MIXED central claims (T72: 4/8 wrong).
- How often verify_v5 answers `material`.
- Stance agreement on matched claims (T72: 0.94).
- The rate of `low_confidence_stance`.
- How often the frame agrees with the golden tags (`debunking`, …).
- Labels, reported separately for the 18 videos and any others run.

## Decisions and deviations

- **Codes in `limitations`, not new `VerificationResult` fields**, following the T69/T70 precedent. With the switch off, state, persistence and API stay byte-identical with no serializer changes to the record. T75 reads the codes through `verifier.evidence_conflict_of` / `verdict_adjustment_of`.
- **INSUFFICIENT, not a repair, when the conflict is material and no supporting record is cited.** MIXED needs a record on each side (§7/§10 citation rule), so code cannot make MIXED. CONTRADICTED is forbidden. The answer is kept as INSUFFICIENT with `contradicted_to_insufficient`.
- **Applicability applies only to CONTRADICTED.** Applying it to SUPPORTED would raise the INSUFFICIENT share, which T72 found already too high (0.67 vs 0.33). It also applies to universal claims: "different population" is judged against the claim as stated, so it does not narrow the claim as T70's context can. Under VERIFY_V5, T69's mismatch code is superseded, because a non-applicable CONTRADICTED verdict never survives.
- **The frame uses the existing `analyze_stance` route and the stance_v3 prompt, not a new routing.yaml step.** A new step would change the routing hash, and so `pipeline_version`, even with the switch off.
- **Low-confidence and inconsistent stances reach review through the existing guardrail path** (`guardrail:analyze_stance:<kind>:<cid>`), because review_policy and judge.py are not T74's. T75 may give them a dedicated rule.
- **`StanceResult.confidence` stays None** (§5). The low/high answer is a structured flag in `stance_details`, not a number.
- **No PubMed or NCBI calls.** Everything runs on T66's stored pools and the recorded fixtures.
