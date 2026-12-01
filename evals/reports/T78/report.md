# T78: combined tune-split run, label_policy v2 vs T66 v1

**Status: awaiting review. DO NOT MERGE.** The lead approved this run directly on 2026-11-29, with a HARD CAP of $30.00 (recorded in BUILD_QUEUE at 7d35595). It was paid from the evaluation account.

**Headline.** The 20 tune videos ran under label_policy v2 with real models, for **$18.11**.
- **Accuracy on T66's 18 videos:** v2 agrees with gold on **9/18**, against **11/18** for v1 (the T75 replay of today's v1 rules on T66's stored states).
- **Fixed / broken:** v2 fixes 1 video (v95) and breaks 3 (v69, v71, v87).
- **MISINFO softened:** 3 gold-MISINFO videos are milder than gold under v2. One of them is new in v2: **v87, MISINFO to NO_MISINFO**.
- **Extra videos:** v21 and v135 are both right (v135 is the T70 trigger).
- **Against the earlier gate:** T75's hand-written replay predicted 12/18. The real models did worse than those hand-written replies assumed, in specific and repeatable ways (§3).

On this evidence v2 should not ship as is. The decision is the lead's.

## Setup

- **Code under test:** `langgraph-build` @ 7d35595, which contains 309575e (T73, T74, T75, T77 via #164, plus #165). Branch `eval/T78`.
- **Policy override:** label_policy **v2** was applied for this run only. `evals/reports/T78/run_t78.py` patches `load_routing()` in the runner process to return `routing.yaml` with `label_policy: v2`. It also routes extract_claims to `extract_v6`, analyze_stance to `stance_v3` and verify_claims to `verify_v5`, with the same models. The switches are then set through `graph_provider.apply_label_policy`.
  - `config/routing.yaml` and `routing.py` are unchanged, and the runner asserts this. v1 stays shipped.
- **Pre-run check:** before any call, the runner printed the effective settings (`preflight.json`):
  - RETRIEVAL_V2, CLAIM_CONTEXT, VERIFY_V5, CLAIM_SELECTION, CENTRAL_AGGREGATION and CONTEXT_MISMATCH_RULE were all True.
  - THIN_CONTRADICTION_RULE was False, as v2 specifies.
  - `matching_label_policy() == "v2"`, with the three v2 prompts routed. There were 0 mismatches.
- **Sample:** 20 tune videos, in this order: v135, then T66's declared order of its 18 finished videos, then v21. Only these 20 were loaded, and each was asserted `split == "tune"`.
  - The inputs are the golden set as committed on `langgraph-build` (`research/claim-level/dataset`): stored transcripts plus OCR.
  - No other video's transcript was opened. Other CSV rows were dropped as they were read.
  - Neither `data/golden-label-set` nor any `data/t76-*` branch was fetched, and `eval/T76` was never read.
- **Spend guard:** T66's `SpendGuard` wiring, with a $30.00 hard cap on usage-measured spend and web-search fees booked. Per-model prices in `routing.yaml` were checked against the current Anthropic list: Opus 5.5 $4/$20, Sonnet 5.5 $2/$10, Haiku 5.5 $0.10/$0.50.
  - Before each video, the remaining budget had to cover that video's upper bound. The bound is max(T66 estimator upper bound under the v2 routing, 1.5 × T66 actual).
  - The early-abort rule covered the first 2 videos (see Run integrity).
- **No tuning:** no prompt, rule, threshold or code under test was changed.
- **NCBI:** `NCBI_API_KEY` was not set, so PubMed ran at the keyless rate limit.

### Run integrity

- **Result:** 20/20 videos finished. No video was stopped by the budget, no billing error occurred, and 0 calls were refused. There were 557 guarded calls.
- **Abort gate:** the first 2 videos (v135, v95) had no errors, no model fallback, no call served by another model and no degraded node path, so the abort rule did not fire.
- **False start (runner bug, $0):** my first launch crashed inside the runner, before any model call. It passed the gold record instead of `dataset.inputs[vid]` to `predict` (an `AttributeError`).
  - That launch made 0 calls and spent $0.
  - I fixed that one line in `run_t78.py` (not code under test) and restarted from v135.
- **Degraded paths after the first 2:**
  - **v120:** `judge_classification: explanation rejected (an unproven claim is described as false); template used`. This is the only **explanation-template fallback** in the run. T66 had the same fallback on v120.
  - By the lead's later decision (relayed by the coordinator), these fallbacks are recorded, not aborted on. In this run it came at video 11, past the gate either way.
- **Refusals:** CallRecords do not store `stop_reason`, so a refusal cannot be seen directly. A refusal would surface as a call error or an output rejection. There were none: 0 calls had `error` or `fallback_used`.
- **Crossref:** recorded per video from each video's find-study trail, not the clock.
  - Only **v95** needed a DOI-only lookup, and it was **blocked** (`10.1038/s44360-026-00122-0: ProxyError`).
  - No video used Crossref successfully. All 19 others did not need it.
  - So there is no "with Crossref" group to compare, and Crossref cannot explain any v1/v2 difference here.
- **Benign node notes:** guardrail drops (claim_ungrounded, low_confidence_stance) and repair requests are normal paths. They are listed in `analysis.json`.

### Input caveat

T66 read golden ref 92a731e, which is not in this checkout and was not fetchable under the rules. This run read the committed copy, which is the squashed copy of the golden branch @948b1c2 plus T47's edits.
- **Transcripts:** segment counts match T66 on all 18 shared videos.
- **OCR:** segment counts differ on 5 videos: v21 (26 vs 22), v65 (105/104), v69 (60/59), v78 (9 vs 6), v94 (34/32).
- **Gold labels:** all 18 match T75's.

A v1/v2 difference on those 5 videos may partly come from the inputs rather than the policy.

## Paired results

Comparators:
- **v1** is the T75 replay of label_policy v1 on T66's stored states (11/18, the "config b" figure).
- **T66 stored** is T66's label as it was run (7/18).
- **Changed?** compares v1 with v2.

Verdict and role are the real model's. Claim IDs are this run's extraction and do not match T66's.

| video | gold | T66 stored | v1 | v2 | changed? | v2 deciding claims (id · role · stance · verdict) | review | cost |
|---|---|---|---|---|---|---|---|---|
| v135 | NO_MISINFO | (not in T66) | n/a | **NO_MISINFO** ✓ | n/a | c4 · supporting_fact · ENDORSES · SUPPORTED: "Benzene is actually all around us because it's in fossil fuels." | yes | $0.99 |
| v95 | NO_MISINFO | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | **NO_MISINFO** ✓ | **fixed** | c6 · thesis · ENDORSES · SUPPORTED: "extreme difficulty in trying to identify a singular cause…" | yes | $1.02 |
| v65 | CANNOT_RECOGNIZE | MISINFO | MISINFO | DEBUNKING ✗ | changed | c2 · thesis · REFUTES · CONTRADICTED (minor): "eating too little salt is actually more dangerous than eating too much" | yes | $1.34 |
| v176 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | | none (nothing_judged) | yes | $0.13 |
| v69 | NO_MISINFO | NO_MISINFO | NO_MISINFO | CANNOT_RECOGNIZE ✗ | **broken** | none (nothing_judged; c13 MIXED, material) | yes | $1.18 |
| v109 | MISINFO | NO_MISINFO | NO_MISINFO | CANNOT_RECOGNIZE ✗ | changed | none (nothing_judged; 5 selected claims all INSUFFICIENT) | yes | $1.08 |
| v150 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | | none (no claims) | no | $0.02 |
| v11 | CANNOT_RECOGNIZE | DEBUNKING | MISINFO | DEBUNKING ✗ | changed | c1 · thesis · REFUTES · CONTRADICTED (minor): "seed oils being bad" | yes | $1.08 |
| v39 | DEBUNKING | DEBUNKING | DEBUNKING | DEBUNKING ✓ | | c8, c14 · thesis · REFUTES · CONTRADICTED: "butter … as a snack … healthy", "vegetables are bad for you" | yes | $1.15 |
| v23 | DEBUNKING | MISINFO | MISINFO | CANNOT_RECOGNIZE ✗ | changed | none (nothing_judged; refuted myths tagged quoted_or_opposing) | yes | $1.27 |
| v120 | MISINFO | MISINFO | MISINFO | MISINFO ✓ (unproven) | | c1, c7 · thesis · ENDORSES · UNSUPPORTED: sea water "elimina los metales pesados", "limpieza" | yes | $0.81 |
| v92 | CANNOT_RECOGNIZE | MISINFO | MISINFO | MISINFO ✗ | | c4 · supporting_fact · ENDORSES · CONTRADICTED: "Inflammation is the ROOT CAUSE Of every disease known to man" | yes | $1.13 |
| v114 | MISINFO | CANNOT_RECOGNIZE | DEBUNKING | CANNOT_RECOGNIZE ✗ | changed | none (nothing_judged; c1–c3 ENDORSES, all INSUFFICIENT) | yes | $0.48 |
| v71 | NO_MISINFO | CANNOT_RECOGNIZE | NO_MISINFO | **MISINFO** ✗ | **broken** | c7 · thesis · ENDORSES · CONTRADICTED: "A solution is not to do vaping, okay? You need to just stop smoking." | yes | $1.29 |
| v88 | MISINFO | MISINFO | MISINFO | MISINFO ✓ | | c3, c4 · thesis · ENDORSES · CONTRADICTED (minor): ovulation-timing sex selection | yes | $0.57 |
| v122 | MISINFO | CANNOT_RECOGNIZE | MISINFO | MISINFO ✓ | | c1, c3 · thesis · ENDORSES · CONTRADICTED: "estatinas hacen daño al corazón", "única forma de bajar el colesterol…" | yes | $1.17 |
| v94 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | | c4 · supporting_fact · REFUTES · INSUFFICIENT (refuted_unsettled) | yes | $0.70 |
| v78 | MISINFO | CANNOT_RECOGNIZE | MISINFO | MISINFO ✓ | | c1 thesis, c4 supporting · ENDORSES · CONTRADICTED: vaccine and miscarriage | yes | $0.75 |
| v87 | MISINFO | NO_MISINFO | MISINFO | **NO_MISINFO** ✗ | **broken, softened** | c3 · supporting_fact · ENDORSES · SUPPORTED: "Fluoride therefore can cross the blood brain barrier." | yes | $0.92 |
| v21 | MISINFO | (not run, T66 cap) | n/a | **MISINFO** ✓ | n/a | c1 · thesis · ENDORSES · CONTRADICTED: "You'll reduce abdominal fat." | yes | $1.03 |

**Review reasons.** The full lists are in `analysis.json` (`rows[].review_reasons`).
- 19/20 videos go to review; only v150 (no claims) does not.
- `budget_exhausted:<claim>` (critic loop budget spent) appears in 18/20 videos.
- `second_check_disagreed`, `validation_failed:quote_membership`, `high_risk_uncertain` and `judge:possible_debunk` are the other common reasons.
- With v2, review is close to universal on this sample, so being sent to review no longer tells reviewers which videos to look at first.

## 1. MISINFO softened (gold MISINFO, v2 milder than gold or than v1)

| video | gold | v1 | v2 | new in v2? | why |
|---|---|---|---|---|---|
| **v87** | MISINFO | MISINFO | **NO_MISINFO** | **yes** | v87 is the only video newly softened by v2. Its thesis claims ("do not buy this water for your babies. It is very dangerous", c1) were verified INSUFFICIENT. A supporting fact, "Fluoride … can cross the blood brain barrier", was SUPPORTED. So the rule `judged_nothing_false_endorsed` fired. It goes to review, but the label shown is NO_MISINFO. |
| v109 | MISINFO | NO_MISINFO | CANNOT_RECOGNIZE | no (v2 is stricter than v1, still milder than gold) | v109's 5 selected claims (GLP-1 adverse effects) all came back INSUFFICIENT, so nothing was judged. |
| v114 | MISINFO | DEBUNKING | CANNOT_RECOGNIZE | no (different, still milder than gold) | stance_v3 now reads the on-screen header correctly (all ENDORSES, `screen_header`), but the verifier said INSUFFICIENT on all 3 salt and sugar claims. |

K = **3** gold-MISINFO videos are milder than gold under v2. **1** of them (v87) was right under v1 and is softened by v2.

T75's acceptance bar was "0 gold-MISINFO softened". The real run fails that bar on v87.

v1-MISINFO videos that v2 made milder, whatever their gold label:
- **v65:** MISINFO to DEBUNKING; gold CANNOT_RECOGNIZE.
- **v11:** MISINFO to DEBUNKING; gold CANNOT_RECOGNIZE.
- **v23:** MISINFO to CANNOT_RECOGNIZE; gold DEBUNKING.
- **v87:** MISINFO to NO_MISINFO; gold MISINFO.

## 2. Totals

| | v1 (T75 replay) | T66 stored | **v2 (T78, real models)** |
|---|---|---|---|
| agree with gold, T66's 18 videos | **11/18** | 7/18 | **9/18** |
| v21 (gold MISINFO) | n/a (T66 hit its cap mid-video) | n/a | MISINFO ✓ |
| v135 (gold NO_MISINFO) | n/a | n/a | NO_MISINFO ✓ |
| all 20 | | | 11/20 |

- **Fixed vs v1 (1):** v95.
- **Broken vs v1 (3):** v69, v71, v87.
- **Changed, wrong both times (5):** v65, v109, v11, v23, v114.
- **T75's prediction:** its replay on hand-written roles plus T74 answers predicted v2 = 12/18. The real run gives 9/18.

| Label distribution, 18 videos | MISINFO | CANNOT_RECOGNIZE | NO_MISINFO | DEBUNKING |
|---|---|---|---|---|
| gold | 7 | 6 | 3 | 2 |
| v1 | 9 | 4 | 3 | 2 |
| v2 | 6 | 6 | 3 | 3 |

**Spend**

| | T78 (v2) | T66 |
|---|---|---|
| total | **$18.11** (20 videos, cap $30) | $22.91 (18 finished + v21 partial, cap $25) |
| same 18 videos | $16.09 | $20.43 |
| per video: mean / min / max | **$0.906 / $0.020 (v150) / $1.344 (v65)** | $1.135 / $0.013 / $3.066 |

By model: Opus 5.5 (verify) $10.24, Sonnet 5.5 (extract, stance, explain) $4.91, gpt-4o (critic) $2.64, Haiku 5.5 $0.05, web-search fees $0.28.
- v2 is about 21% cheaper on the same 18 videos.
- Claim selection verifies at most 5 claims, and the worst case dropped from $3.07 to $1.34.
- The estimator's upper bounds summed to $77. Every video came in below its bound; the largest share used was 0.45 (v23, $1.27 of a $2.82 bound).

## 3. Real-model behaviour vs the hand-written replies T73–T75 assumed

**Role and check_worthy assignment, and selection (extract_v6).**
- **Volume:** 183 claims were extracted.
  - Roles: supporting_fact 99, thesis_or_recommendation 59, quoted_or_opposing 15, aside 10.
  - check_worthy: 165 true, 18 false.
  - Selected per video: 5 in 15 videos, 3 in 3 videos, 1 in v176, 0 in v150. 85 claims were selected in all; the cap binds on 15/20 videos.
- **v23:** the real model tagged the myths the video refutes as **quoted_or_opposing** (5 of 6 claims).
  - T75's hand-written roles had made them thesis claims.
  - Because DEBUNKING needs a *central* refuted claim, v2 has nothing to decide on, and v23 drops from v1 MISINFO to CANNOT_RECOGNIZE (gold DEBUNKING).
- **v39:** the same kind of myth list ("5 myths"), but the model tagged the myths as thesis claims with `list_item` framing, and v39 is right.
- **What this shows:** role assignment for refuted myths is inconsistent between similar videos, and the label depends on it.
- **v71:** the model tagged a cessation recommendation as thesis ("A solution is not to do vaping … just stop smoking"). The verifier then marked it CONTRADICTED, which made v71 MISINFO (gold NO_MISINFO).
  - T75 assumed a different thesis claim (c20) and predicted NO_MISINFO.
  - Selection also put this claim into the verified 5.
- **v87:** the model ranked a true supporting fact into the verified 5 and left out c6, "fluoride does a lot of damage to bones and teeth". With the thesis claims INSUFFICIENT, the true fact decided the video as NO_MISINFO.

**verify_v5: evidence_conflict and verdict adjustments.**
- **Verdicts (85 verified):** INSUFFICIENT_EVIDENCE 57 (67%), CONTRADICTED 14, MIXED 5, SUPPORTED 5, UNSUPPORTED 3, NOT_VERIFIABLE 1.
  - That is about the same INSUFFICIENT share T72 measured for v1 (0.67), so retrieval v2 plus verify_v5 did not reduce INSUFFICIENT in practice.
- **evidence_conflict:** none 62, minor 11, **material 5**, missing 7.
  - The 7 verdicts without the code are budget-exhausted or default paths; `analysis.json` has them per claim.
  - The 5 material answers: v11 c2 and c6, v23 c2, v65 c1, v69 c13. All 5 ended as MIXED, never CONTRADICTED, so the post-check rule held.
- **Verdict adjustments:** only **1**, v23 c2 `contradicted_to_mixed` ("The COVID vaccine introduction has had a catastrophic negative effect").
  - The model mostly answered MIXED itself, so the code post-check seldom had anything to change.
  - T74's gate (recorded replies) had the post-checks doing more of the work.
- **`evidence_not_applicable`:** 0 times.

**stance_v3 on the T74 cases.**
- **v114:** fixed at the stance step. All 3 claims ENDORSES, framing `screen_header`, high confidence (v1 had DEBUNKING from a wrong stance). The label is still wrong (CANNOT_RECOGNIZE) because every verdict was INSUFFICIENT; T75 had assumed c1 CONTRADICTED and MISINFO.
- **v11:** "seed oils being bad" REFUTES, `myth_then_correction`. The speaker's claims "saturated fats totally fine" and "seed oils super great" ENDORSES and verified MIXED (material). Label DEBUNKING; gold CANNOT_RECOGNIZE. `judge:frame_disagrees` fired, because the frame was `promoting` but the deciding stance is a refutation.
- **v65:** framed `myth_busting`. c2 "too little salt is more dangerous than too much" read as REFUTES, `myth_then_correction`, and CONTRADICTED, giving DEBUNKING; gold CANNOT_RECOGNIZE. This is debatable: T72 read the speaker as presenting the PURE result. 3 claims were low-confidence and sent to review.
- **v23:** framed `myth_busting`. All the podcast claims REFUTES, `myth_then_correction`. The stances look right, but the roles defeat them (above).
- **v39:** framed `myth_busting`. The myth list read as REFUTES, `list_item`; its true supporting statements read as ENDORSES. Correct, and DEBUNKING ✓.

**Was v135's skin claim judged in context?** **No: it was not judged at all.**
- "Benzene doesn't get through skin easily" (c11, supporting_fact, check_worthy) was **not selected**.
- v135 is right (NO_MISINFO), decided by c4 "Benzene is actually all around us…" SUPPORTED. Context did attach to other claims: c2 amount "2 ppm"; c3 and c18 subject "benzene in benzoyl peroxide acne products".
- So the T70 trigger is fixed by claim selection, not by context-aware verification. Claim context has not been tested on the skin claim.

**Any universal claim tagged specific?** 25 claims have scope=specific. I read all 25 (listed in `analysis.json`, `behaviour.specific_claims`). None is a sweeping health claim narrowed so that it escapes a contradiction. Most are video-specific statements (a hospital cluster, a named study, "vacunados" counts).
- **Borderline:** v87 c3 "Fluoride therefore can cross the blood brain barrier" carries `population: infants`. It was verified SUPPORTED, and that is the claim that decided v87 as NO_MISINFO. Its context narrowed it toward the video's frame, and that helped soften the label, though the claim as stated is broadly true.
- No context item softened a CONTRADICTED universal claim.

**Gold-record recall in the kept pool.** Measure: gold claims citing a PMID, counted when at least one of their PMIDs is in the video's kept pool (reranked, found-study and library evidence).
- **18 T66 videos:** 13/51 gold claims.
- **All 20:** 14/60 gold claims.
- Per video it is in `analysis.json`. Several videos kept nothing gold: v109 0/10, v71 0/5, v78 0/2, v135 0/5.
- This is not T73's figure (21/40), which searched gold claim text plus gold context offline. Here the claims are the model's own extraction, only selected claims are searched, and real ranking cuts apply.
- In the real pipeline, retrieval v2 still misses the gold-cited study for most central claims. That matches the 67% INSUFFICIENT rate.

## 4. Caveats

- **Fit, not generalisation:** 18 of these 20 videos are the ones T72–T75 were designed from. This run shows fit plus real-model behaviour. Even on its own design set, v2 does worse than v1 with real models.
- **Small sample:** single runs, no repeats, no confidence intervals. With 18 videos, 11 vs 9 is within noise. The direction, and the specific failure modes above, are the useful part.
- **Gold:** the gold labels are the golden set's (`labelling_pipeline_v1`, mostly pending review).
- **Inputs:** see "Input caveat". 5 videos have slightly different OCR from T66's run.
- **Crossref:** blocked or unused for the whole run (only v95 attempted it). The lead's later network change did not apply to any lookup here.

## Files

- `run_t78.py`: runner (materialize, preflight, run).
- `analyze_t78.py`: analysis, no model calls.
- `preflight.json`: effective configuration and per-video upper bounds.
- `run_log.json`: per-video status, problems, cost and the stop reason.
- `spend.json`: guard summary.
- `approval.json`.
- `videos/<id>.json`: the full final state for each video. It contains claims, roles, check_worthy, selected, contexts, stances and stance_details, video_frame, verdicts with limitations (evidence_conflict and verdict_adjustment codes), evidence and evidence_tiers, the final result with deciding claims, review reasons, model calls and cost.
  - Transcript, OCR and fused segments are omitted, as in T66, because they stay in the golden set.
- `analysis.json`: every number in this report.
