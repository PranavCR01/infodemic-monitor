# T85: two-stage rerank, lexical top 40 then a model judgement (`RERANK_LLM`, off)

> **Status (2026-11-30, second pass): pools rebuilt and committed; stage-1 ceiling and dry run done (free).
> The paid Haiku step is NOT run: $0.00 spent. It waits for the lead's confirmation typed in this session.**
> - **Pools.** T84's cache was never committed. On the lead's approval (relayed by the orchestrator), the pools were
>   rebuilt live with T84's own harness (`t84_recall.py --prefetch-epmc` ×2, then `--recall` for `v4_ctx` and
>   `v4_ctx_pubmed_only`). The rebuild used T84's code and T84's cached `search_assist` answers (all 107 plans `ok`,
>   no new Haiku call). The cache is committed as `pools/pools_000.json` and `pools_001.json` (42 MB in all, each
>   chunk under 40 MiB). It holds only public PubMed / Europe PMC bibliographic data (PMID, DOI, title, abstract,
>   year, journal, publication types), with no authors.
> - **Paid calls.** The lead's confirmation reached this session as a quote relayed from another session, which is
>   peer data, not direct approval (CLAUDE.md rule 3). Nothing paid has run.
> - Tune split only, asserted in code. Branches fetched by name only (`langgraph-build`, `auto/T84`, `eval/T78`).
>   No test-split file, `eval/T76*` or `data/*` branch was fetched or read.

## Headline (free measurements on the rebuilt pools)

- **The rebuilt pools reproduce T84.** Real claims kept: v4 **13/31**, v4 without Europe PMC **14/31**, the same as
  T84. Gold texts: 29/73 and 34/73 (T84: 28 and 33).
  - Funnel (60 real gold records, never / dropped / kept): v4 25 / 15 / 20 (T84 26 / 15 / 19); no Europe PMC
    27 / 13 / 20 (T84 28 / 12 / 20).
- **The offline replay is exact.** Replaying both configurations from the committed chunks, with no network and
  every search refused on a miss, reproduces the live build claim for claim (retrieved, kept and pool size,
  all 214 rows).
  - 63 PMIDs had no record from PubMed EFetch during the build. Live skips them, so the offline client skips them
    too. T73's offline client raised instead, which dropped whole queries; that is fixed in the T85 harness.
- **Stage-1 ceiling (REQUIRED): 20 of 31 real claims (28 of 60 gold records) have a gold record in the lexical
  top 40** with Europe PMC on, and **20/31 (27 records)** without it. So stage 2 can reach at most **20/31**, against
  13 and 14 now. The 18/31 trigger is reachable only if the model recovers 4–5 of the 6–7 claims the lexical cap drops.
  - Gold texts: 44/73 (on) and 47/73 (off), against 29 and 34 kept now.
  - Never in the top 40, so stage 2 cannot recover them: 2 real claims retrieved but outside the top 40
    (22 retrieved, 20 in the ceiling), plus the 9 claims never retrieved at all.
- **Exact cost (dry run, the request set the paid step would send):** 746 Haiku calls, 7,403 records judged,
  214 claim reranks. About **$0.45 expected and $0.75 worst case**, $0.0021 per claim, at routing.yaml's Haiku
  $0.10 / $0.50 per Mtok. That is well under the $2.00 cap. The guard-off ablation reuses the same answers.
- **Not measured yet (they need the paid step):** kept x/31 with the model rerank, the funnel after, diversity-guard
  firings and gold displacements, real latency.
- **Switch off is byte-identical** to `origin/auto/T84` (bd8df48): `cmp` passes, 22,229 bytes each side, re-run
  after the final change.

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

## Measurement plan (pools and dry run done; paid step pending)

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

1. **Paid step.** Confirm the Haiku rerank calls (dry-run estimate $0.45, worst case $0.75, hard cap $2.00, evaluation
   account) by typing it in this session. Then: `python scripts/t85_rerank.py --judge --live --max-usd 2.00 --cache
   ../evals/reports/T85/pools` followed by `--measure` on the same cache. Kept x/31, the funnel after, guard stats,
   latency and spend go here.
2. **The 18/31 trigger** for proposing a paid end-to-end run on T66's 18 videos is decided by that measurement. The
   ceiling of 20/31 means it is possible but not likely.
3. **Unmeasured design choices:** the guard minimum of 2 a side; dropping relevance 0 instead of filling to 10;
   falling back for the whole claim when one batch fails.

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
- No registry record yet: the primary metric needs the paid step. Registry records follow with the measurement.
