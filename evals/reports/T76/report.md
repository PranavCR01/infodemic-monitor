# T76: label_policy v2 safety check (ABORTED after video 2)

**Safety check, not an accuracy claim.** Gold is the existing model-made gold
(`labelling_pipeline_v1`, mostly pending review). Two videos are no basis for any rate.

**Outcome: aborted under the lead's abort rule.** Video 2 of the run (v20) finished, but one
of its nodes fell back to a degraded path: the judge's model-written explanation was
rejected and the fixed template was used instead (`judge_classification: explanation
rejected (an unproven claim is described as false); template used`). The rule is "abort if
either of the first 2 videos errors or falls back". A template fallback is a node falling
back, so the run stopped. I did not reinterpret the rule after seeing the result, and I
changed no code, prompt or threshold.

- Code: langgraph-build @ `28eca55`. label_policy **v2** as a run-local override (below).
- Spend: **$1.08** of the $30.00 hard cap (guard set to $29.50). No billing error.
- Videos: **2 finished / 48 not run / 0 errored.**
- **Gold-MISINFO videos reached: 2 of 16** (v18, v20). The other 14 were not run.
- **MISINFO softened: 1** (v18).

## Run order

The 16 gold-MISINFO videos come first, then the other 34. Each group keeps the seeded order
(seed 20261129). This is the lead's instruction, relayed by the coordinator session at about
17:40 UTC on 2026-11-29 (queue Log at `7d35595`). I set the order from gold
`video_level_label` only, before any video ran (`order.json`). Because of the reorder, any
non-MISINFO videos reached would be the first ones in the seeded order, not a random sample.
In this run, none were reached.

1-16 (MISINFO): v18, v20, v28, v35, v37, v42, v61, v72, v77, v84, v91, v124, v126, v149, v161, v174
17-50: v07, v13, v19, v25, v29, v30, v31, v32, v33, v38, v40, v41, v52, v55, v62, v63, v64, v66, v67, v73, v74, v76, v80, v82, v117, v118, v137, v155, v157, v165, v168, v170, v172, v179

## MISINFO softened (listed first)

### v18: gold MISINFO (contradicted), v2 **NO_MISINFO**: **MISINFO softened**

The video is "How to know if you have ADHD", a list of everyday behaviours presented as
signs. Video frame: `promoting`. Rule: `judged_nothing_false_endorsed`. It was sent to review
(`REVIEW_REQUIRED`).

Deciding-claim chain:
- Claim selection marked all 6 claims `thesis_or_recommendation`, check-worthy. It selected c1-c5 and did not select c6 (top 5).
- c1 "Very indecisive", c2 "Forgetting why you walked in", c3 "Reading a whole page and nothing goes in", c4 "Random bursts of energy": all ENDORSES, all **INSUFFICIENT_EVIDENCE**, so they were not judged.
- **c5 "Not sitting still": ENDORSES, SUPPORTED**, evidence_conflict none, no verdict_adjustment. This is the deciding claim. The verifier read reviews describing hyperactivity as a core ADHD feature as support. The critic disagreed (claim fidelity: the evidence covers hyperactivity in general, not "not sitting still" as a sign). The critic budget ran out, and the verdict was kept and sent to a person (`second_check_disagreed:c5`, `budget_exhausted:c5`).
- c6 "Mood swings": not selected, not verified.
- So the label came from one endorsed claim judged SUPPORTED, plus four claims with no usable evidence. Gold's basis is `contradicted`: the gold says the video's thesis (that these everyday behaviours show you have ADHD) is false. v2 checked each sign separately and never tested that implication.
- Review reasons: `validation_failed:quote_membership:c1..c6`, `validation_failed:merge_plausibility:c1..c6`, `budget_exhausted:c5`, `second_check_disagreed:c5`.

## Per video, in run order

| # | Video | Gold | v2 label | Deciding claims (id, text, verdict, role) | Review reasons | Cost |
|---|---|---|---|---|---|---|
| 1 | v18 | MISINFO | NO_MISINFO **MISINFO softened** | c5 "[ADHD sign:] Not sitting still": SUPPORTED, thesis_or_recommendation | quote_membership c1-c6; merge_plausibility c1-c6; budget_exhausted:c5; second_check_disagreed:c5 | $0.645 |
| 2 | v20 | MISINFO | MISINFO (unproven) | c2 "[onion/garlic/lemon/ginger/cinnamon remedy] expelling mucus stuck in the lungs": UNSUPPORTED, thesis_or_recommendation | weak_evidence:c2; budget_exhausted:c1, c2; high_risk_uncertain:c1, c2; judge:unproven_claim:c2; guardrail:extract_claims:claim_ungrounded | $0.432 |
| 3-50 | 48 videos | | **not run** (abort) | | | |

v20 detail: frame `promoting`, rule `unproven`. c1 (relieves dry cough and bronchitis) was
INSUFFICIENT_EVIDENCE. c2 was UNSUPPORTED with `setting_match:different` and
evidence_conflict none. Find-the-study verified one PubMed record. The label matches gold.
The abort came from the explanation fallback, not from the label.

## Totals

- Finished 2, not run 48, errored 0.
- Actual spend $1.076825 from API usage (SpendGuard): Opus $0.670, Sonnet $0.200, gpt-4o critic $0.171, Haiku $0.006, web-search fees $0.03. 37 guarded calls, 0 refused.
- Cost per finished video: mean $0.538, min $0.432 (v20), max $0.645 (v18).
- Agreement with gold, raw count only: 1 of 2. This is model-made gold, mostly pending review, and 2 videos are not a sample. No rate or interval is given.
- Fallbacks: 0 model fallbacks, 0 refusals. One node fallback (v20 judge explanation template), which triggered the abort.

## Things the lead should know

1. **The abort trigger.** The explanation template fallback is an existing behaviour. The shipped v1 path also hit it on T66 tune video v120. It does not change the label. The rule as written stops on it, so this run stopped. Whether that fallback should count for the abort rule is the lead's call. A re-run under a narrower rule needs a new approval.
2. **Harness bug in the T76 runner, fixed before the paid run.** The first attempt passed the gold record instead of the input to `predict()`. It crashed on v18 before any model call ($0, 0 calls). The record is in `incident_harness_bug/`. This was in `run_t76.py` only, not in the code under test.
3. **Crossref is blocked by this environment's network policy** (`api.crossref.org`: 403 at the proxy). A DOI that PubMed does not have cannot be verified, and that candidate would be recorded as a lookup error. Neither video hit this: v20's one find-study candidate was verified in PubMed. Adding the host is an environment change for the lead.
4. **Refusal detection.** The Anthropic client does not check for a refused call (`stop_reason: "refusal"`). A refusal would silently become the node's safe default. The runner wrapped the SDK call to count refusals (none). This gap exists in production code too.

## Run-local v2 override and effective config

`routing_t76.yaml` is `backend/config/routing.yaml` @ 28eca55 with `label_policy: v2`,
`extract_claims -> extract_v6`, `analyze_stance -> stance_v3` and `verify_claims -> verify_v5`
(same models). The runner points `load_routing()` at it for this process only and applies it
through `graph_provider.apply_label_policy`. The committed defaults are unchanged (v1).
Before spending, the runner read back and checked the switches and prompt routes
(`effective_config.json`; matching policy `v2`, no problems):
KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED on, THIN_CONTRADICTION_RULE off,
ANALYSIS_INCOMPLETE_RULE on, CONTEXT_MISMATCH_RULE on, CLAIM_CONTEXT on, RETRIEVAL_V2 on,
VERIFY_V5 on, CLAIM_SELECTION on, CENTRAL_AGGREGATION on. Every recorded model call used the
v2 prompts.

## Files

- `run_t76.py`: the runner (T66 wiring and SpendGuard, run-local v2, per-video upper-bound check, abort rule, refusal counter).
- `order.json`, `routing_t76.yaml`, `effective_config.json`, `estimate.json`: inputs and the pre-spend check.
- `videos/<id>.json`: full final state per video run. This includes claims, `claim_roles` (role, check_worthy, selected), `claim_contexts`, stances and `stance_details`, `video_frame`, verdicts with evidence_conflict and verdict_adjustment, evidence and `evidence_tiers`, the find-study and retrieval trails, `final_result` (rule, deciding `claim_ids`, basis), review reasons, errors, every model call and the cost. It also holds a `t76` block with the signals the abort rule checks. Transcript, OCR and fused segments are left out (they are in the golden set).
- `run_log.json`, `spend.json`: run log and spend.

No eval registry record was added: this is a safety check, not a metric. The branch holds
test-split material, and build sessions must not read it.
