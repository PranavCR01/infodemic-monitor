# T87: end-to-end tune run, v4 retrieval + LLM rerank (config A)

> **Development numbers on the TUNE split, not product accuracy.**
> - **Capped: 10 of 18 videos finished**, in two parts. The first stopped on an OpenAI billing error during v69. The
>   lead topped up the account and asked for a resume under the same cap. The resume stopped on the cap rule before v92.
> - These 18 videos are the **design set for T72–T85**, so this shows **fit, not generalisation**. **n = 10.**
> - Test split never read. Branches fetched by name only (`langgraph-build`, `auto/T66`, `eval/T87`). No `data/*`,
>   `eval/T76*` or `eval/T86` branch was fetched or read.

## Headline (10 finished videos, paired)

- **Labels correct: new 6/10 vs v1 5/10 on the same videos.**
  - v1 here means label_policy v1 replayed by the judge on T66's states.
  - This is **not** comparable with v1's 11/18.
  - **One label changed, v95:** CANNOT_RECOGNIZE → NO_MISINFO, which is gold. The other 9 labels are identical to v1,
    including all 4 that are wrong under both.
- **Per claim, the new stack is clearly different; the labels mostly are not.**
  - Matched verdict equals gold on **25 vs 17** of 41 matched gold claims.
  - INSUFFICIENT_EVIDENCE share of judged claims: **0.45 vs 0.66**.
  - A gold-cited record was kept for **12 vs 10** of the 27 gold claims that cite a PMID (anywhere in the video); for
    the matched claim, 9 vs 6.
  - These claim-level gains did not reach the labels. The 4 wrong videos fail on things retrieval does not touch:
    - a peripheral contradicted claim decides MISINFO (v65, v11);
    - a refuted myth read as endorsed (v23);
    - gold's contradicted claims not extracted (v109).
- **Cost: $1.62 per video vs T66's $1.22 on the same 10 (+33%).** The critic now flags far more claims:
  `second_check_disagreed` **45 vs 0**.
- **Rerank model: 19 of 88 claims (22%) fell back to the lexical rerank on invalid output.** That is 22 of 238
  batches (9.2%); T85 measured 7.5%.

## 1. Labels, per video

| video | gold | **new (config A)** | v1 on T66 states, no OCR (T83) | v1, with OCR | T66 stored | new $ | T66 $ |
|---|---|---|---|---|---|---|---|
| v95 | NO_MISINFO | **NO_MISINFO ✓** | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | 1.69 | 1.53 |
| v65 | CANNOT_RECOGNIZE | MISINFO (endorsed_contradicted) | MISINFO | MISINFO | MISINFO | 2.53 | 2.39 |
| v176 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | ✓ | ✓ | ✓ | 0.14 | 0.15 |
| v69 | NO_MISINFO | NO_MISINFO ✓ | ✓ | ✓ | ✓ | 2.65 | 2.09 |
| v109 | MISINFO (contradicted) | NO_MISINFO | NO_MISINFO | NO_MISINFO | NO_MISINFO | 2.02 | 1.76 |
| v150 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ (no claims) | ✓ | ✓ | ✓ | 0.02 | 0.01 |
| v11 | CANNOT_RECOGNIZE | MISINFO (endorsed_contradicted) | MISINFO | MISINFO | DEBUNKING | 1.10 | 0.52 |
| v39 | DEBUNKING | DEBUNKING ✓ | ✓ | ✓ | ✓ | 3.64 | 2.26 |
| v23 | DEBUNKING | MISINFO (refuted_supported) | MISINFO | MISINFO | MISINFO | 0.89 | 0.70 |
| v120 | MISINFO (unproven) | MISINFO ✓ (unproven) | ✓ | ✓ | ✓ | 1.53 | 0.74 |
| **correct** | | **6/10** | **5/10** | 5/10 | 5/10 | **16.19** | **12.16** |

**v95.**
- T66 left every claim INSUFFICIENT or NOT_VERIFIABLE. The new stack judged 4 SUPPORTED, including gold c2 and c3.
- For c3, a gold-cited record (PMID 22952197 or 25249493) was kept; T66 never kept it.
- This is the one case where better evidence changed the label.

**v109** (gold MISINFO, both runs NO_MISINFO).
- Gold's 4 contradicted claims (c6–c9) have no good match in the new run (overlap 0.29 for three of them, 0.75 for
  c9). The new extraction produced 9 claims to T66's 12.
- The new run also **lost** gold records that T66 kept for c1–c4, although the claims match exactly. Their verdicts
  stayed SUPPORTED (c3 went MIXED).
- So v109 is mainly an extraction miss, plus a retrieval regression on 4 claims.

## 2. Per claim (gold claims of the 10 videos)

Gold claims are matched to each run's claims by word overlap (Jaccard ≥ 0.2, same video). It is an approximation,
and each match's score is in `analysis.json`. "Kept" means among the ≤ 10 records passed to the verifier.

| | new | T66 |
|---|---|---|
| gold claims matched (of 42) | 41 | 41 |
| matched verdict = gold verdict | **25** | 17 |
| gold claims citing a PMID | 27 | 27 |
| gold record kept, by the matched claim | **9** | 6 |
| gold record kept, anywhere in the video | **12** | 10 |
| claims extracted / judged | 89 / 88 | 100 / 100 |
| INSUFFICIENT_EVIDENCE share of judged claims | **40/88 = 0.45** | 66/100 = 0.66 |
| verdicts SUPPORTED / CONTRADICTED / MIXED / UNSUPPORTED / NOT_VERIFIABLE | 25 / 10 / 10 / 1 / 2 | 17 / 8 / 5 / 1 / 3 |

**Gold record kept (anywhere in the video):** 8 gained, 6 lost.
- Gained: v95 c3, v69 c6, v109 c5, v11 c1, v11 c2, v39 c3, v39 c5, v23 c3.
- Lost: v109 c1, c2, c3, c4, c6, c9.

**Verdict changes on matched claims (gold / T66 → new), 18:**

| video | claim | gold | T66 → new | result |
|---|---|---|---|---|
| v95 | c2 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v95 | c3 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v65 | c1 | INSUFFICIENT | MIXED → INSUFFICIENT | ✓ |
| v65 | c3 | INSUFFICIENT | INSUFFICIENT → SUPPORTED | ✗ (match 0.32) |
| v176 | c2 | NOT_VERIFIABLE | INSUFFICIENT → NOT_VERIFIABLE | ✓ |
| v69 | c2 | SUPPORTED | SUPPORTED → MIXED | ✗ |
| v69 | c5 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v69 | c6 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v109 | c1 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v109 | c3 | SUPPORTED | SUPPORTED → MIXED | ✗ |
| v109 | c5 | SUPPORTED | INSUFFICIENT → MIXED | |
| v109 | c8 | CONTRADICTED | INSUFFICIENT → SUPPORTED | ✗ (match 0.29) |
| v109 | c11 | SUPPORTED | INSUFFICIENT → SUPPORTED | ✓ |
| v11 | c3 | MIXED | SUPPORTED → MIXED | ✓ |
| v39 | c1 | CONTRADICTED | INSUFFICIENT → MIXED | |
| v39 | c2 | INSUFFICIENT | MIXED → CONTRADICTED | ✗ |
| v23 | c2 | CONTRADICTED | INSUFFICIENT → CONTRADICTED | ✓ |
| v23 | c3 | CONTRADICTED | INSUFFICIENT → CONTRADICTED | ✓ |

### Review reasons (claim-level counts, 10 videos)

| reason | new | T66 |
|---|---|---|
| budget_exhausted | 69 | 56 |
| **second_check_disagreed** | **45** | **0** |
| judge | 20 | 14 |
| high_risk_uncertain | 8 | 12 |
| validation_failed | 7 | 5 |
| prompt_injection_suspected | 3 | 1 |
| guardrail / weak_evidence / conflicting_evidence / critic_escalated | 1 / 1 / 1 / 1 | 1 / 1 / 0 / 0 |

- Every video with claims went to review in both runs.
- `second_check_disagreed` appears only in the new run: with verify_v4 plus the new evidence, the gpt-4o critic
  disagrees on about half the claims. That also explains most of the extra cost (more critic rounds; Opus $13.39 in
  total).
- I did not investigate further.

### Rerank model (`rerank_llm`, Haiku)

- **19 of 88 claims** went back to the lexical top 10 (`fallback:invalid`, 22%).
- **22 of 238 batches** were not valid (9.2%; T85 7.5%).
- v39 was the worst: 5 of 18 claims fell back.
- Because one bad batch drops the whole claim (T85 decision 2), the claim-level loss is about 2.4× the batch rate.

Other notes:
- **Judge explanation-template fallback:** none.
- **Node errors on finished videos:** one, the v69 extraction guardrail `claim_ungrounded` (a claim not supported by
  the transcript was dropped). It is a guardrail, not a fallback, and it was not in the abort window.

## Spend

**$20.68 of the $25.00 hard cap** (SpendGuard, evaluation account; Anthropic, OpenAI and web-search fees together).

| | part 1 | resume | total |
|---|---|---|---|
| Opus (verify) | 5.10 | 8.29 | 13.39 |
| GPT-4o (critic) | 2.99 | 2.28 | 5.27 |
| Sonnet | 0.48 | 0.71 | 1.19 |
| Haiku (search_assist, rerank_llm, find_study) | 0.16 | 0.27 | 0.43 |
| web-search fees | 0.11 | 0.30 | 0.41 |
| **total** | **8.84** | **11.84** | **20.68** |

- **The 10 finished videos cost $16.19** (mean $1.62; T66 on the same videos $12.16).
- **$4.49 was lost on the first v69 attempt**, cut off by the billing error. v69 was then re-run in full for $2.65.
- The $0.00003 one-token OpenAI check before the resume is included.
- **False start, $0:** the very first launch crashed in my wrapper before any call. I had passed the gold record
  instead of the input; fixed and relaunched.

### Stop rule, and one choice I made

- The rule: before each video, stop if spent + the largest per-video cost so far > $25.
- On the resume I seeded "largest so far" with **$4.49**, the cost of the cut-off v69 attempt, not $2.53 (the largest
  *finished* video at the time). I chose the conservative reading so that a video would not be cut off mid-run by the
  cap.
- It decided the end: before v92, $20.68 + $4.49 > $25.
- With the finished-only reading (v39's $3.64), v92 would have started ($24.32 ≤ $25). T66 paid $0.78 for v92, and
  the rule would then have stopped before v114.
- **So my reading cost at most one more video (v92).** I did not change the rule after seeing where it stopped.

## Setup

| | |
|---|---|
| Code | `langgraph-build` @ `97b4b85dd4fa3ff56965ce288be18fc1dbd78595` (contains T84 #176, T85 #177). No product code, config or default changed. |
| Approval | Lead, directly in the T87 session: "I confirm T87, HARD CAP $25, config A." After the billing stop: "OpenAI topped up. Resume T87 under the same $25 cap." |
| Config A (run-local only) | label_policy v1, then `CLAIM_CONTEXT`, `RETRIEVAL_V2`, `RETRIEVAL_V3`, `RETRIEVAL_V4`, `RERANK_LLM` on, `query_v4.USE_EUROPEPMC = False`; routing extract → `extract_v5`, verify → `verify_v4` (CLAIM_CONTEXT requires both). This is T85's measured `v4_ctx_pubmed_only_llm`, recorded in `effective_config.json`. On v95 the calls were made with extract_v5, verify_v4, search_assist_v3 and rerank_v1. |
| Why config A | `RETRIEVAL_V4` does nothing unless `RETRIEVAL_V2` is on, and v1 sets V2 off. The lead chose A over a retrieval-only variant that had never been measured. **So label and verdict differences mix retrieval with the context prompts (extract_v5 / verify_v4) and cannot be put down to retrieval alone.** |
| Everything else | Production: no OCR input (T83 loader default), `NO_AUDIO_OUT_OF_SCOPE` on, critic `gpt-4o-2024-08-06@critic_v1`, find_study + crossref on, references on (as in T66), in-memory snapshots, no Redis. |
| Data | Tune-only copy of the in-repo `research/claim-level/dataset` (rows filtered on `split == tune`); dataset hash `a776687a…f470`, identical to T66's. |
| Order | T66's declared order (seed 66), filtered to its 18 finished videos (`order.json`). |
| Runner | `run_t87.py` imports T66's `run_t66.py` (wiring, SpendGuard with web-search fees, billing stop, state saving). Resume flags: earlier spend counted, finished videos skipped. Abort rule for the first 2 videos (not finished, graph fallback, model-call fallback or error, or node error other than the judge template fallback): v95 and v65 both passed. Rerank fallbacks were recorded, not treated as abort triggers; that decision was made before spending. |
| Baseline | "v1" = T83 `rebaseline.json` `A.videos[*].no_ocr.v1`: label_policy v1 replayed on T66's stored states with OCR-only claims removed (11/18 overall). The with-OCR replay and T66's raw stored label are shown too. |

## Left for a person

1. **Retrieval is not the bottleneck for labels on these videos.** INSUFFICIENT went down by a third and gold-matching
   verdicts went up by half, yet only 1 label of 10 moved. The wrong labels are policy cases (v65, v11, v23) and an
   extraction miss (v109).
2. **The critic now raises `second_check_disagreed` on about half the claims (45/88).** That drives cost (+33%) and
   review load. Worth checking whether it comes from verify_v4's output format or from real disagreement (cf. T88/T89).
3. **v109 lost gold records on 4 exactly-matched claims.** One video's live search can move this; worth a free
   offline replay before turning anything on.
4. **8 videos were not run** (v92 onward). Finishing them needs a fresh cap. At T66's costs × 1.33 that is about
   $11 (T66 paid $8.27 for them).

## Files

- `run_t87.py`: runner (check, run, resume flags). `analyze_t87.py`: every number above → `analysis.json`.
- `videos/<id>.json`: full state per video. Transcript, OCR and fused segments are omitted, as in T66.
- `run_log.json` (part 1), `run_log_resume.json`, `spend_part1.json`, `spend.json` (cumulative total; `by_model` is the
  resume only), `effective_config.json`, `order.json`.
- Registry: `evals/registry/T87-*.json` (split tune).
