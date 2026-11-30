# T85: two-stage rerank, lexical top 40 then a model judgement (`RERANK_LLM`, off)

> **Development numbers on the TUNE split, not product accuracy.**
> - `videos.csv` is filtered on `split == "tune"` before anything else is read, and every video is asserted tune in code.
>   No test-split file was opened. Branches fetched by name only (`langgraph-build`, `auto/T84`, `eval/T78`). No
>   `eval/T76*` or `data/*` branch was fetched or read.
> - Screen-only claims (v114 c1, c2 for real input; v100 c1 for gold texts) are excluded from every headline
>   number and reported apart, as in T81 and T84.
> - **Paid calls: Haiku `rerank_llm` only, $0.5538 real of the $2.00 hard cap** (evaluation account). The lead
>   confirmed this directly in the T85 session. No Opus, Sonnet, verifier, critic or pipeline run.
> - **Pools:** T84's cache was never committed, so the pools were rebuilt live with T84's own harness and T84's cached
>   `search_assist` answers, then committed (`pools/`, 42 MB, public bibliographic data only). Every number here
>   replays them offline, with no new search, and the replay reproduces the live build claim for claim.

## Headline

- **Primary (T78 real claims with a gold record kept; 31 claims): the model rerank keeps 16/31 with Europe PMC on
  and 17/31 with it off.** The lexical rerank on the same pools keeps 13/31 and 14/31, the same as T84.
  - That is +3 in each setting: **3 gains, 0 losses**.
  - The gains: v65 c2 and v135 c1 in both settings, plus v88 c4 (Europe PMC on) or v122 c1 (off).
- **Stage-1 ceiling (REQUIRED): 20/31** in both settings (28 and 27 of 60 gold records in the lexical top 40). The
  model rerank gets 16–17 of that possible 20.
- **Below the 18/31 trigger, so no paid end-to-end run is proposed.** The best configuration, v4 without Europe PMC
  plus the T85 rerank, is 17/31. ±1 claim is within live-source noise.
- **Gold claim texts:** 29 → **37**/73 (Europe PMC on), 34 → **40**/73 (off). The ceilings are 44 and 47.
- **Other tune videos (first measurement, nothing tuned):**
  - real 1/3 → **2/3** in both settings (v135 c1 gained);
  - gold texts 11 → **15**/33 (on), 12 → **16**/33 (off).
- **Diversity guard:** fired on 5/31 (on) and 2/31 (off) real claims, and on 4/73 and 7/73 gold texts. It **never
  displaced or added a gold record**. With it off, every kept count is identical.
- **Reliability is the main weakness: 56 of 746 calls (7.5%) returned an invalid tool call.**
  - 47 returned `judgements` as a malformed string holding a single truncated item.
  - 9 were empty at the 900-token output cap.
  - Because one bad batch sends the whole claim back to lexical (decision 2), **8/31 and 9/31 real claims fell back**.
  - With Europe PMC on, 3 of those fallbacks had a gold record in the top 40 (v69 c14, v109 c2, v122 c1), so a fix
    could add at most 3 claims there. With it off, no fallback claim had one, so the fix would add nothing.
  - Nothing was changed after seeing this; see "Left for a person".
- **Europe PMC:** off is better or equal everywhere (real 17 vs 16, gold 40 vs 37), consistent with T84's
  recommendation.
- **Cost and latency (measured):**
  - **$0.5538 for 746 calls**, $0.00074 a call, about **$0.0026 per claim rerank** (214 claim reranks, 2 pool settings).
  - Mean **5,483 input / 388 output tokens** a call. The dry-run estimate undershot input by ~24%: it predicted
    $0.45, and actual spend was $0.55.
  - Call latency p50 **1.5 s**, p90 **2.7 s**. A claim's batches run 4 in parallel, so about **5 s per claim** (p50
    estimate) is added to the rerank step.
  - **Production estimate:** a claim reranked once costs about $0.003 and adds about 5 s.

### Funnel, before and after (real claims, 60 gold-cited records)

| stage | v4 lexical | **v4 + T85** | v4 no-EPMC lexical | **v4 no-EPMC + T85** |
|---|---|---|---|---|
| never retrieved | 25 | 25 | 27 | 27 |
| retrieved, outside the lexical top 40 | 7 | 7 | 6 | 6 |
| in the top 40, not kept | 8 | 7 | 7 | 4 |
| **kept** | **20** | **21** | **20** | **23** |
| claims kept (of 31) | 13 | **16** | 14 | **17** |

The "outside the top 40" row is records the lexical stage-1 cut loses before the model sees them. It is computed as
retrieved minus the stage-1 ceiling records (35 − 28 and 33 − 27).

### Recall by group (claims with a gold record kept)

| config | real T66 (28) | real other (3) | **real all (31)** | gold T66 (40) | gold other (33) | gold all (73) |
|---|---|---|---|---|---|---|
| v4 lexical (rebuilt; T84 13/31, 28/73) | 12 | 1 | **13** | 18 | 11 | 29 |
| **v4 + T85** | 14 | 2 | **16** | 22 | 15 | **37** |
| v4 no-EPMC lexical (T84 14/31, 33/73) | 13 | 1 | **14** | 22 | 12 | 34 |
| **v4 no-EPMC + T85** | 15 | 2 | **17** | 24 | 16 | **40** |
| either + T85 with the guard off | same as with the guard | | | | | |

Screen-only, reported apart: 1 of 2 real (v114 c2) kept in every configuration; v100 c1 is not kept.

### Where the remaining claims are lost (no-EPMC + T85, 31 real claims)

- 9 claims: gold never retrieved (T84 list: clots v71, butter v39 c8, "the vaccine" v78, …).
- 2 claims: gold retrieved but outside the lexical top 40 (stage 1).
- 3 claims: gold in the top 40, judged by the model and not kept, because other records outranked it:
  - v69 c14: relevance 1, "no";
  - v109 c1: relevance 2, "partly";
  - v109 c2: relevance 2, "partly".
  - These are the semaglutide claims where many trials score 3.

### Bugs found and fixed in this pass (before any paid call)
1. **Trail overwritten by a later re-rank.** The node's shared-cited-study step (T57) re-ranks a claim's kept 10
   plus shared studies, and adopts the result only if a shared study is kept. That call overwrote the T85 trail,
   so for some claims the trail's stage-1 candidates were ~11 records instead of 40. That made the first dry run's
   ceiling and lexical counts wrong (15/31 instead of 14/31). The kept output was unaffected. Now only the own-pool
   rerank writes the trail, and `kept` and `kept_changed_later` record the claim's final set (test added).
2. **Offline client dropped whole queries** when one PMID had no cached record (see above; test added).

## What was built

Switch `routing.RERANK_LLM` (default **off**; in no label policy). Module `app/core/retrieval/rerank_llm.py`.
Wiring: `retrieval_nodes.make_rerank_node` and `graph_provider.rerank_llm_helpers`. Prompt `rerank_v1` (new).
Route: `config/routing.yaml` → `switch_routes.RERANK_LLM.rerank_llm: claude-haiku-5-5 / rerank_v1`, beside T84's
`search_assist`, outside the hashed `routing:` block (both hashes unchanged, tested).

| part | what it does |
|---|---|
| stage 1 | The existing lexical / term reranker, with every rule it has (threshold, drift check, Tier 1 reserve), cap raised to `STAGE1_N` = **40** (a knob; the harness can set `stage1_n` per config). Nothing above the threshold means nothing is kept and no call is made, so the library fallback fires as before. |
| stage 2 | `RecordJudge`, the `rerank_llm` step. Input: the claim plus its grounded T70 context and the topic (the same inputs as T84's `search_assist`; items grounded only on screen are never sent), and **10 records a call** (id, title, study type, year, abstract cut to 900 characters). Claim, context, topic and records are each fenced as untrusted, and `<`/`>` are stripped (tested: nothing closes a fence early). A claim's batches run in parallel (4 workers). Output is a forced tool call, validated by pydantic: `relevance` 0–3, `tests_claim` yes/partly/no, `direction` supports/contradicts/unclear. Ids not in the batch, out-of-range values and duplicates are ignored. Judgements are memoised per (claim, record), so later rounds and shared cited studies don't pay twice. |
| selection (code) | Keep relevance ≥ 1, ordered by relevance (desc), then evidence tier (SR / guideline / reference, then RCT, then the rest), then lexical rank score (desc), then lexical order. Records the model skipped follow, in lexical order. The top 10 are kept. Relevance 0 is dropped. |
| diversity guard | If the judged candidates hold both supporting and contradicting records of relevance ≥ 2, the kept 10 hold at least `min(2, available)` of each. An added record displaces the lowest-ranked kept record that the other side doesn't need. Every firing, addition and displacement is in the trail. Knob `DIVERSITY_GUARD`. |
| failure | A failed or invalid batch, or no judgement at all, gives that claim the **lexical top 10 unchanged**, with the reason in the trail (`fallback:<reason>`). |
| trail | `rerank_llm_trail[claim]`, written only with the switch on: status, prompt, model, stage-1 ids, judgements, kept ids, lexical-kept ids, guard firing / added / displaced, calls, errors. Ids only, never record text. |

**Decisions**, also recorded in context/MULTI_AGENT.md §7as:
1. **Relevance 0 is dropped, not used to fill to 10.** The model read the abstract and said the record doesn't bear on the claim. §6: forty off-topic papers are the same failure as none.
2. **A batch failure falls back for the whole claim**, not just for that batch. Mixing judged and unjudged records from a failed call would make the kept set depend on which call timed out.
3. **The tie-break groups SR and guideline together at tier 0, RCT at tier 1.** This follows the task's "SR / guideline / RCT first". Authoritative references (T17) also sit at tier 0, as `tiers.evidence_tier` puts them in Tier 1.
4. **The diversity minimum is 2 a side.** The task says "some of each". 2 is my choice, it is a knob, and it is unmeasured.
5. **The switch acts with or without `RETRIEVAL_V2`.** Stage 1 is whichever lexical path is in use.

## How it was measured

`backend/scripts/t85_rerank.py`. Every step refuses a cache miss for PubMed and Europe PMC (`--offline` is the
default; `--allow-new-searches` exists but is outside T85's approval). It also refuses to start without the cache.

| step | command | cost |
|---|---|---|
| 1. dry run: exact request set, estimate, **stage-1 ceiling** | `python scripts/t85_rerank.py --dry-run --cache <pools>` | free |
| 2. Haiku judgements (hard cap) | `python scripts/t85_rerank.py --judge --live --max-usd 2.00 --cache <pools>` | ≤ $2.00 real, `SpendGuard` on API usage |
| 3. measure everything from caches | `python scripts/t85_rerank.py --measure --cache <pools>` | free |

Configurations (`retrieval_recall.CONFIGS`):
- `v4_ctx` and `v4_ctx_pubmed_only` (lexical, re-measured on the same pools);
- `v4_ctx_llm` and `v4_ctx_pubmed_only_llm`;
- the two LLM configurations with the guard off (same answers, so free).

Outputs:
- per group (real T66 / other, gold T66 / other, screen-only apart): the funnel (never / retrieved-dropped / kept);
- the stage-1 ceiling;
- guard firings and gold records displaced or added;
- latency p50 / p90 and cost per claim from the cached usage.

The pipeline was checked end to end against an empty cache: 31 real and 73 gold claims, all tune, no request
sent, everything 0.

## Left for a person

1. **No end-to-end proposal.** The best configuration is 17/31, below the 18/31 trigger.
2. **If T85 is pursued:**
   - Retry an invalid batch once, and fall back per batch rather than per claim. That is ~8% more calls.
   - This was not built or measured, because it was seen only after the measurement.
   - It can add at most 3 claims with Europe PMC on and 0 with it off.
3. **Stage 1 is now the binding limit.**
   - 7 / 6 gold records are retrieved but cut by the lexical top 40, and 25–27 are never retrieved.
   - Raising `STAGE1_N` to 60–80 costs ~50–100% more calls (~$0.004 per claim). Its ceiling is free to compute
     with `--dry-run` and the `stage1_n` config knob. Not done here: no tuning after seeing results.
4. **Turning RERANK_LLM on** is a lead decision. It adds ~$0.003 and ~5 s per claim. Turn Europe PMC off too
   (`query_v4.USE_EUROPEPMC = False`). If kept, move the route into the hashed `routing:` block, as T84 notes for
   `search_assist`.
5. **Unmeasured design choices:**
   - the guard minimum of 2 a side (the guard changed no outcome either way);
   - dropping relevance 0 instead of filling to 10.
6. **Abstract fill.** 79 PMIDs had no cached record in the offline replay: 63 that PubMed returned nothing for, plus
   kept records whose abstract fill was not cached. Abstract fill runs after rerank, so it does not change any kept
   count.

## Tests and gate

- `app/tests/test_rerank_llm_t85.py`, 28 tests, Haiku mocked, no network. They cover:
  - the switch defaults off and is in no label policy;
  - the route, and the unchanged hashes;
  - prompt versioning and fencing;
  - output validation;
  - the tie-break order (relevance → tier → lexical score → order);
  - unjudged records;
  - the diversity guard (fires only with both sides at relevance ≥ 2, keeps the other side's minimum, records displacements, the knob);
  - the stage-1 top-N limit and 10-record batching;
  - fallback on failed or invalid batches;
  - the memo;
  - the node with the switch off (byte-identical, judge never called, with v2 off and on) and on (kept follows the model; OCR-only context is never sent);
  - provider wiring;
  - the harness caller (cache, cap, refuses other steps, dry mode) and its refusal of a missing pool cache.
- `scripts/t85_off_fingerprint.py` covers:
  - T84's whole gate;
  - the v4 path (fixed writer) over all 20 T78 states: plan, retrieve, and **rerank** (the node T85 changes);
  - the v4 recall rows.
- Run in this tree and with `FP_BACKEND` on a worktree of `origin/auto/T84`, the two outputs are byte-identical. Same exclusion as T84: the golden-state judge replay (it reads a `data/*` branch).

- **Full backend suite: 2666 passed, 199 skipped on both Python 3.13 and /usr/bin/python3.11.** The skips are:
  - Postgres / pgvector DSNs not set (126);
  - OCRmyPDF / Tesseract not installed (4);
  - the `data/golden-label-set` commit, which this task may not fetch (1);
  - other environment-gated tests, as in T84's run.
- `python -m app.evaluation.registry validate`: ok, 159 records.

## Files

- `backend/app/core/retrieval/rerank_llm.py`
- `backend/app/core/graph/prompts/rerank_v1.md`
- `backend/scripts/t85_rerank.py`
- `backend/scripts/t85_off_fingerprint.py`
- `backend/app/tests/test_rerank_llm_t85.py`
- `pools/pools_000.json`, `pools/pools_001.json`: the rebuilt pool cache (read-only input for every T85 step).
- `spend.json`: the dry run (exact request set, estimate, stage-1 ceiling and the lexical baselines it reproduces).
- `recall.json`: every configuration x input: summary, funnel, stage-2 stats per group, per-claim rows with stage-1 gold, the model's judgement of each gold record, and guard additions and displacements; plus latency and cost.
- `haiku_responses.json`: all 746 Haiku answers with usage and latency, the cache (no key, no personal data).
- Registry: `evals/registry/T85-*.json` (35 records; split tune; cached vs live noted), from `backend/scripts/t85_registry.py`. Validated.
