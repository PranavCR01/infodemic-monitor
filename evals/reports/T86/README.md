# T86: held-out baseline of the live v1 system (test split)

**Held-out, but gold is model-drafted.** The golden set's labels come from `labelling_pipeline_v1`, and 120 of its 126 rows are still pending human review. These numbers measure **agreement with drafted labels, not verified accuracy**. n is small, so read the intervals, not the point estimates.

| | |
|---|---|
| Video-level accuracy | **28/47 = 0.596**, 95% Wilson [0.453, 0.724] (width 0.27) |
| Macro-F1 (4 labels) | **0.588**, 95% bootstrap [0.426, 0.723] (width 0.30); 10,000 resamples over videos, seed 20261130 |
| Sent to review | 43/47 = 91.5% (only the 4 no-claim videos were not) |
| Template-explanation fallbacks | 5/47 (v13, v20, v32, v161, v168), all "explanation rejected; template used" |
| Spend | **$46.41** of the $60 cap: Anthropic **$37.06** (Opus $30.11, Sonnet $4.22, Haiku $0.37, web-search fees $2.36), OpenAI **$9.35** (gpt-4o critic) |
| Cost per finished video | mean $0.93 (sum $43.89 over 47); the other $2.52 was lost on v62's first attempt |

## Counts (49-video sample)

| Finished | Not run | Errored | Out of scope (no audio) |
|---|---|---|---|
| 47 | 0 | 0 | 2 (v38, v155) |

## What ran

- **Code:** langgraph-build `b395ffb`. Branch `eval/T86` adds only `evals/reports/T86/` and the registry records, and the runner asserts that no `backend/` or `frontend/` file differs.
- **Config:** production as shipped.
  - `label_policy` v1 (the routing.yaml default), with no run-local overrides.
  - RETRIEVAL_V3, VERIFY_V6 and OCR_QUOTE_MATCH off. RETRIEVAL_V4 and RERANK_LLM do not exist on this branch.
  - NO_AUDIO_OUT_OF_SCOPE on.
  - Inputs are the speech transcript only, with no OCR (the T83 loader default).
  - Routing: extract and stance on Sonnet, verify on Opus (verify_v3), critic on gpt-4o (critic_v1), explanations on Sonnet (explain_v2), search assistance and find-the-study on Haiku. References are on. The single-call fallback was never called.
- **Sample:** T76's seeded sample (seed 20261129), run in seeded order, with v18 excluded because it was inspected during T76: 49 videos.
- **Gold reads:** labels were read only for the 47 finished videos, only after the run, and only for scoring. No other test-split row was read.
- **Approval:** the lead typed "I confirm T86, HARD CAP $60" in the T86 session (2026-11-30). This followed relayed confirmations of $50 and then $60 made in the orchestrator session.
- **Spend guard:** every model call went through the routing experiment's SpendGuard (cap $60), with web-search fees booked as well. Before each video the runner checked spent plus the most expensive video so far against the cap, and that check never triggered. The first two videos (v07, v13) had no error and no model fallback.

### Incident: the OpenAI credits ran out

- **What happened:** during v62 (21st in order) the OpenAI evaluation account returned 429 "no credits remaining" on the critic step.
- **Effect:** the billing guard stopped all further calls, and v62 was marked not run. Its $2.52 is counted in the spend but in no video.
- **Decision:** I did not score anything before the lead decided whether to continue, so the stopping point could not depend on the result.
- **Resume:** the lead topped up the account and asked for a resume under the same cap. v62 was re-run from scratch ($2.39) and the remaining 28 videos followed. No result is mixed across the two runs.

## Confusion matrix (gold rows x system columns)

| gold \ system | MISINFO | NO_MISINFO | DEBUNKING | CANNOT_RECOGNIZE | n |
|---|---|---|---|---|---|
| MISINFO | 9 | 3 | 0 | 3 | 15 |
| NO_MISINFO | 1 | 7 | 0 | 3 | 11 |
| DEBUNKING | 1 | 3 | 4 | 3 | 11 |
| CANNOT_RECOGNIZE | 2 | 0 | 0 | 8 | 10 |

## Per-class precision and recall

| Class | Precision | Recall | n gold | n predicted |
|---|---|---|---|---|
| MISINFO | 0.69 | 0.60 | 15 | 13 |
| NO_MISINFO | 0.54 | 0.64 | 11 | 13 |
| DEBUNKING | 1.00 | 0.36 | 11 | 4 |
| CANNOT_RECOGNIZE | 0.47 | 0.80 | 10 | 17 |

## Observations (descriptive only, nothing tuned on them)

- **DEBUNKING is the weakest class.** Recall is 4/11. Three gold-DEBUNKING videos became NO_MISINFO through `judged_nothing_false_endorsed` (v62, v66, v73), and three became CANNOT_RECOGNIZE through `refuted_unsettled` with INSUFFICIENT_EVIDENCE verdicts (v25, v31, v80).
- **v62 has a CONTRADICTED claim (c1) among its deciding claims but was still labelled NO_MISINFO.** Its stance must not have been "endorsed". This is reported, not investigated, because it is a test video.
- **CANNOT_RECOGNIZE is over-predicted:** 17 predictions against 10 gold, precision 0.47. All 9 wrong ones come from two rules: `nothing_judged` (4: v33, v52, v126, v149) and `refuted_unsettled` (5: v25, v31, v76, v80, v174).
- **Four videos produced no claims** (v118, v137, v157, v179). Each cost about $0.01, and all four match gold CANNOT_RECOGNIZE.
- **The review flag barely discriminates.** It is raised on every video with at least one extracted claim, so on this set it carries no information about which outputs are wrong.
- **For context only, not a comparison:** T83's tune-split result for v1 was 11/18 (0.61). The splits, sample sizes and video mix differ, and nothing here was tuned on test.

## Per-video results (seeded order)

Deciding claims are `final_result.claim_ids` with their verified verdicts.

| Video | Status | Gold | System | Rule | Deciding claims | Review | Template fallback | Cost |
|---|---|---|---|---|---|---|---|---|
| v07 | finished | DEBUNKING | DEBUNKING | refuted_contradicted | c5:CONTRADICTED | yes | no | $1.18 |
| v13 | finished | CANNOT_RECOGNIZE | MISINFO | unproven | c11:UNSUPPORTED | yes | yes | $1.12 |
| v19 | finished | DEBUNKING | DEBUNKING | refuted_contradicted | c1:CONTRADICTED | yes | no | $1.63 |
| v20 | finished | MISINFO | MISINFO | unproven | c4:UNSUPPORTED | yes | yes | $0.34 |
| v25 | finished | DEBUNKING | CANNOT_RECOGNIZE | refuted_unsettled | c1:INSUFFICIENT_EVIDENCE, c2:INSUFFICIENT_EVIDENCE, c7:INSUFFICIENT_EVIDENCE | yes | no | $1.15 |
| v28 | finished | MISINFO | MISINFO | endorsed_contradicted | c2:CONTRADICTED, c7:CONTRADICTED | yes | no | $1.11 |
| v29 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.12 |
| v30 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c7:SUPPORTED, c8:SUPPORTED | yes | no | $1.34 |
| v31 | finished | DEBUNKING | CANNOT_RECOGNIZE | refuted_unsettled | c1:MIXED, c3:INSUFFICIENT_EVIDENCE, c4:INSUFFICIENT_EVIDENCE, c5:INSUFFICIENT_EVIDENCE, c6:INSUFFICIENT_EVIDENCE | yes | no | $0.47 |
| v32 | finished | DEBUNKING | MISINFO | unproven | c13:UNSUPPORTED | yes | yes | $2.70 |
| v33 | finished | NO_MISINFO | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.35 |
| v35 | finished | MISINFO | MISINFO | unproven | c3:UNSUPPORTED | yes | no | $0.59 |
| v37 | finished | MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c2:SUPPORTED | yes | no | $1.28 |
| v38 | out_of_scope_no_audio | — | CANNOT_RECOGNIZE | out_of_scope:no_audio | — | no | no | $0.00 |
| v40 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c2:SUPPORTED | yes | no | $0.44 |
| v41 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c3:SUPPORTED | yes | no | $0.35 |
| v42 | finished | MISINFO | MISINFO | endorsed_contradicted | c1:CONTRADICTED | yes | no | $0.83 |
| v52 | finished | NO_MISINFO | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.21 |
| v55 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c2:SUPPORTED, c3:SUPPORTED, c10:SUPPORTED, c11:SUPPORTED, c12:SUPPORTED, c14:SUPPORTED, c15:SUPPORTED, c17:SUPPORTED | yes | no | $2.69 |
| v61 | finished | MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c4:SUPPORTED, c13:SUPPORTED | yes | no | $2.17 |
| v62 | finished | DEBUNKING | NO_MISINFO | judged_nothing_false_endorsed | c1:CONTRADICTED, c2:SUPPORTED, c5:SUPPORTED, c9:SUPPORTED, c14:SUPPORTED, c15:SUPPORTED, c18:SUPPORTED | yes | no | $2.39 |
| v63 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c2:SUPPORTED, c3:SUPPORTED, c4:SUPPORTED, c7:SUPPORTED, c8:SUPPORTED, c10:SUPPORTED, c12:SUPPORTED, c13:SUPPORTED, c16:SUPPORTED, c18:SUPPORTED | yes | no | $2.20 |
| v64 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | refuted_unsettled | c1:INSUFFICIENT_EVIDENCE, c11:INSUFFICIENT_EVIDENCE | yes | no | $1.04 |
| v66 | finished | DEBUNKING | NO_MISINFO | judged_nothing_false_endorsed | c3:SUPPORTED, c4:SUPPORTED | yes | no | $1.04 |
| v67 | finished | DEBUNKING | DEBUNKING | refuted_contradicted | c25:CONTRADICTED | yes | no | $2.81 |
| v72 | finished | MISINFO | MISINFO | endorsed_contradicted | c7:CONTRADICTED | yes | no | $1.03 |
| v73 | finished | DEBUNKING | NO_MISINFO | judged_nothing_false_endorsed | c3:SUPPORTED | yes | no | $1.22 |
| v74 | finished | CANNOT_RECOGNIZE | MISINFO | endorsed_contradicted | c4:CONTRADICTED | yes | no | $0.72 |
| v76 | finished | NO_MISINFO | CANNOT_RECOGNIZE | refuted_unsettled | c2:INSUFFICIENT_EVIDENCE, c3:INSUFFICIENT_EVIDENCE, c7:INSUFFICIENT_EVIDENCE, c8:INSUFFICIENT_EVIDENCE | yes | no | $0.93 |
| v77 | finished | MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c9:SUPPORTED | yes | no | $1.01 |
| v80 | finished | DEBUNKING | CANNOT_RECOGNIZE | refuted_unsettled | c1:INSUFFICIENT_EVIDENCE | yes | no | $0.53 |
| v82 | finished | DEBUNKING | DEBUNKING | refuted_contradicted | c9:CONTRADICTED | yes | no | $1.31 |
| v84 | finished | MISINFO | MISINFO | unproven | c1:UNSUPPORTED, c4:UNSUPPORTED | yes | no | $0.89 |
| v91 | finished | MISINFO | MISINFO | endorsed_contradicted | c2:CONTRADICTED | yes | no | $0.81 |
| v117 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c1:SUPPORTED | yes | no | $0.16 |
| v118 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | no_claims | — | no | no | $0.01 |
| v124 | finished | MISINFO | MISINFO | endorsed_contradicted | c3:CONTRADICTED | yes | no | $0.55 |
| v126 | finished | MISINFO | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.94 |
| v137 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | no_claims | — | no | no | $0.01 |
| v149 | finished | MISINFO | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.85 |
| v155 | out_of_scope_no_audio | — | CANNOT_RECOGNIZE | out_of_scope:no_audio | — | no | no | $0.00 |
| v157 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | no_claims | — | no | no | $0.01 |
| v161 | finished | MISINFO | MISINFO | unproven | c6:UNSUPPORTED | yes | yes | $0.94 |
| v165 | finished | NO_MISINFO | NO_MISINFO | judged_nothing_false_endorsed | c6:SUPPORTED | yes | no | $0.84 |
| v168 | finished | NO_MISINFO | MISINFO | unproven | c1:UNSUPPORTED | yes | yes | $0.63 |
| v170 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.31 |
| v172 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | nothing_judged | — | yes | no | $0.09 |
| v174 | finished | MISINFO | CANNOT_RECOGNIZE | refuted_unsettled | c2:INSUFFICIENT_EVIDENCE | yes | no | $0.53 |
| v179 | finished | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | no_claims | — | no | no | $0.02 |

## Files

- `run_t86.py`: the runner (`dryrun` is free; `run --live --max-usd --approved-by` is the paid path; `score` reads gold only for finished videos).
- `dryrun.json`: the cost estimate made before any spend ($56.67 expected for all 47 in-scope videos, from T66's v1 cost per video).
- `videos/<id>.json`: each video's full graph state and model calls. The golden-set transcript segments are omitted and only their counts are kept.
- `spend.json`: guard totals by model.
- `scores.json`: every number above.
- Registry: `evals/registry/T86-heldout-v1-test-label_accuracy.json` and `-label_macro_f1.json` (split=test).

Paid results were never committed to `langgraph-build`. This is a DO-NOT-MERGE evaluation branch.
