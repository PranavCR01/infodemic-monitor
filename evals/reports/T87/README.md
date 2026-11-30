# T87: end-to-end tune run, v4 retrieval + LLM rerank (config A)

> **Development numbers on the TUNE split, not product accuracy.**
> - **PARTIAL, stopped by billing:** **3 of 18 videos finished**. The OpenAI account behind the critic returned
>   `429 You have no credits remaining` during the 4th video (v69). That was not the $25 cap; only $8.84 had been spent.
> - These 18 videos are the **design set for T72–T85**, so anything here shows **fit, not generalisation**. And with
>   **n = 3**, this cannot say whether the new stack is better.
> - Test split never read. Branches fetched by name only (`langgraph-build`, `auto/T66`, `eval/T87`). No `data/*`,
>   `eval/T76*` or `eval/T86` branch was fetched or read.

## Result (3 finished videos, paired)

| video | gold | **new (config A)** | v1 on T66 states (T83, no OCR) | v1 on T66 states (with OCR) | T66 stored label | new cost | T66 cost |
|---|---|---|---|---|---|---|---|
| v95 | NO_MISINFO | **NO_MISINFO** ✓ | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | $1.69 | $1.53 |
| v65 | CANNOT_RECOGNIZE | MISINFO (endorsed_contradicted) | MISINFO | MISINFO | MISINFO | $2.53 | $2.39 |
| v176 | CANNOT_RECOGNIZE | **CANNOT_RECOGNIZE** ✓ | CANNOT_RECOGNIZE ✓ | CANNOT_RECOGNIZE ✓ | CANNOT_RECOGNIZE ✓ | $0.14 | $0.15 |
| **correct** | | **2/3** | **1/3** | 1/3 | 1/3 | | |

- **One label changed vs v1, and it moved to the right answer: v95** (CANNOT_RECOGNIZE → NO_MISINFO = gold).
  - T66 left all 13 of v95's claims at INSUFFICIENT_EVIDENCE or NOT_VERIFIABLE.
  - The new stack judged 4 SUPPORTED. Two of them match gold SUPPORTED claims (c2, c3).
  - For gold c3, a gold-cited record (PMID 22952197 or 25249493) was in the kept top 10. T66 never kept it.
- **v65 is still wrong in the same way as v1:** a contradicted claim decides MISINFO where gold is CANNOT_RECOGNIZE.
  This is the T72 "single peripheral claim" pattern. Retrieval does not touch it.
- **Not to be compared with v1's 11/18.** v1's figure on these same 3 videos is 1/3.

## Per claim (gold claims of the 3 finished videos)

Gold claims are matched to each run's claims by word overlap (Jaccard ≥ 0.2, same video). This is an approximation; scores are in `analysis.json`.

| | new | T66 |
|---|---|---|
| gold claims matched (of 9) | 8 | 8 |
| matched verdict = gold verdict | **6** | 3 |
| gold claims citing a PMID | 3 | 3 |
| gold record kept, by the matched claim | 1 | 1 |
| gold record kept, anywhere in the video | **2** | 1 |
| INSUFFICIENT_EVIDENCE share of judged claims | 15/26 = **0.58** | 19/32 = 0.59 |

Verdict changes on matched claims (gold / T66 → new):

- v95 c2 SUPPORTED / INSUFFICIENT → **SUPPORTED**
- v95 c3 SUPPORTED / INSUFFICIENT → **SUPPORTED** (gold record now kept)
- v65 c1 INSUFFICIENT / MIXED → **INSUFFICIENT**
- v65 c3 INSUFFICIENT / INSUFFICIENT → SUPPORTED (weak match, 0.32)
- v176 c2 NOT_VERIFIABLE / INSUFFICIENT → **NOT_VERIFIABLE**

The gold-record change: v95 c3 gained one. v65 c2 kept its gold record in both runs, but in the new run it sat
under a different claim than the matched one.

**Review reasons** (claim-level counts, 3 videos):

| reason | new | T66 |
|---|---|---|
| budget_exhausted | 18 | 21 |
| second_check_disagreed | 12 | 0 |
| judge | 5 | 5 |
| validation_failed | 2 | 3 |
| high_risk_uncertain | 1 | 1 |

- All 3 videos went to review in both runs.
- `second_check_disagreed` is new: 0 in T66, 12 here. With these prompts the critic disagrees more often. I did not
  dig into it; n is too small to call it a trend.

**Rerank (`rerank_llm`, Haiku).**
- **8 of 93 batches (8.6%) returned an invalid output.** T85 measured 7.5%.
- Each invalid batch sends the whole claim back to the lexical rerank: **7 of 26 claims (27%)**, all `fallback:invalid`.
- No judge explanation-template fallback. No node errors on the finished videos.

## Spend

**$8.84 of the $25.00 hard cap** (SpendGuard, evaluation account; Anthropic, OpenAI and web-search fees together):

| | $ |
|---|---|
| Opus (verify) | 5.10 |
| GPT-4o (critic) | 2.99 |
| Sonnet | 0.48 |
| Haiku (search_assist, rerank_llm, find_study) | 0.16 |
| web-search fees | 0.11 |
| **3 finished videos** | **4.35** (mean $1.45; T66 on the same videos $4.07) |
| **v69, not finished** (billing stop) | **4.49** |

- **v69 is NOT RUN, never wrong.**
  - It used 175 calls and 527 s before its 32nd critic call returned 429.
  - That was already more than T66's whole v69 ($2.09). With 18 claims and 72 rerank batches, the new stack ran 31
    critic calls on it.
  - Its partial state is saved (`videos/v69.json`, status `not_run:billing`) and is not scored.
- **False start, $0.** The first launch crashed in my wrapper before any model call: I had passed the gold record
  instead of the input. I fixed the wrapper and relaunched. No call was made or paid.

## Setup

| | |
|---|---|
| Code | `langgraph-build` @ `97b4b85dd4fa3ff56965ce288be18fc1dbd78595` (contains T84 #176, T85 #177). No product code, config or default changed. |
| Approval | Lead in this session: "I confirm T87, HARD CAP $25, config A." (The original relay was $10; the lead raised it to $25 via the orchestrator and confirmed here.) |
| Config A (run-local only) | label_policy v1, then `CLAIM_CONTEXT`, `RETRIEVAL_V2`, `RETRIEVAL_V3`, `RETRIEVAL_V4`, `RERANK_LLM` on, `query_v4.USE_EUROPEPMC = False`; routing extract → `extract_v5`, verify → `verify_v4` (CLAIM_CONTEXT requires both). This is T85's measured `v4_ctx_pubmed_only_llm`. Recorded in `effective_config.json`; checked live on v95 (calls by prompt: extract_v5, verify_v4, search_assist_v3, rerank_v1). |
| Why not literally "V4 + rerank on, everything else v1" | `RETRIEVAL_V4` does nothing unless `RETRIEVAL_V2` is on, and v1 sets V2 off. The lead chose config A over a retrieval-only variant B (never measured). **So label differences mix retrieval with the context prompts (extract_v5 / verify_v4)**; they cannot be put down to retrieval alone. |
| Everything else | Production: no OCR input (T83 loader default), `NO_AUDIO_OUT_OF_SCOPE` on, critic `gpt-4o-2024-08-06@critic_v1`, find_study + crossref on, references on (as in T66), in-memory snapshots, no Redis. |
| Data | Tune-only copy of the in-repo `research/claim-level/dataset` (rows filtered on `split == tune` before use); dataset hash `a776687a…f470`, identical to T66's. |
| Order | T66's declared order (seed 66), filtered to its 18 finished videos (`order.json`). |
| Runner | `run_t87.py`: imports T66's `run_t66.py` (wiring, SpendGuard with web-search fees, billing stop, state saving). Stop rule: before each video, stop if spent + max per-video cost so far > $25. Abort rule: either of the first 2 videos not finished, or a graph fallback, model-call fallback or error, or a node error other than the judge's explanation-template fallback. Both v95 and v65 passed the abort checks. |
| Rerank fallbacks | Recorded, not an abort trigger (decision recorded before spending). They are the invalid-output rate this report measures, and T85's 7.5% would almost certainly have aborted the run. |
| Baseline | "v1" = T83 `rebaseline.json` `A.videos[*].no_ocr.v1`: the judge's label_policy v1 replay on T66's stored states with OCR-only claims removed (11/18 overall). The with-OCR replay and T66's raw stored label are shown too. |

## Left for a person

1. **Top up the OpenAI evaluation account, or decide not to.** The run resumes cleanly: finished videos are kept,
   and $16.16 of the $25 cap is left. On T66's costs plus the ~7% overhead seen here, the other 15 videos need about
   $17.5, and v69 alone came to $4.49 before it stopped. **So a resume within this cap will not finish all 18.** A
   fresh cap from the lead would be needed for that.
2. Whether `second_check_disagreed` 0 → 12 is real, and whether it comes from verify_v4's output or from new
   evidence. That needs more videos.

## Files

- `run_t87.py`: runner (check, run). `analyze_t87.py`: every number above → `analysis.json`.
- `videos/<id>.json`: full state per video. Transcript, OCR and fused segments are omitted, as in T66.
- `run_log.json`, `spend.json`, `effective_config.json`, `order.json`.
- Registry: `evals/registry/T87-*.json` (split tune).
