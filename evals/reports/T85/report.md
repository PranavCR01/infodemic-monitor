# T85: two-stage rerank, lexical top 40 then a model judgement (`RERANK_LLM`, off)

> **Status: built and tested; NOT measured. Blocked on two inputs that only a person can give.**
> - **No pools.** T84's PubMed / Europe PMC file cache (`/tmp/t84_cache.json`, ~20 MB) lived in T84's
>   container and was never committed (T84 report, "Data and what is live": "through one file cache
>   (not committed)"). `recall.json` keeps only the kept titles, not the ~237-record pools. The task
>   says to measure offline on those pools and to run no new searches, so there is nothing to rerank.
> - **No paid call was made: $0.00 spent.** The approval for Haiku spend reached this session only inside
>   an automated task message, not from the lead in this session. CLAUDE.md rule 3 requires the lead's
>   direct approval, so I did not treat the relayed approval as that.
> - Tune split only, asserted in code. Branches fetched by name only (`langgraph-build`, `auto/T84`,
>   `eval/T78`). No test-split file, `eval/T76*` or `data/*` branch was fetched or read.

## Headline

- **Primary metric (real T78 claims with a gold record kept): not measured.** The baselines to beat are
  T84 13/31 and T84 without Europe PMC 14/31.
- **Stage-1 ceiling** (gold records inside the lexical top 40): **not measured**. It needs the pools. The
  harness computes it for free (no model call) in its dry run, as soon as a pool cache exists.
- **Diversity guard firing rate, gold displaced:** not measured. Same reason.
- **Cost estimate (analytic, not a dry run):** about **$0.53 expected, $0.87 worst case** for both Europe PMC
  settings. The basis is 107 claims × 2 pool settings × 4 calls of 10 records, ~4,600 estimated input tokens a
  call and 32 output tokens a record (900 worst case a call), at routing.yaml's Haiku $0.10 / $0.50 per
  Mtok. That is about $0.0025 per claim. The guard-off ablation reuses the same answers, so it is free.
- **Switch off is byte-identical** to `origin/auto/T84` (bd8df48). `cmp` passes, 22,229 bytes each side;
  details below.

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

## Measurement plan (ready, not run)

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

1. **Pools: pick one.**
   - **(a)** If T84's container or cache still exists anywhere, give its path. This is the measurement as specified.
   - **(b)** Approve rebuilding the pools live. This is free: NCBI keyless, Europe PMC. T84's sequential first run took ~45 s/claim; with the Europe PMC prefetch, plan on about 1–2 h. Live drift means T84's 13/31 and 14/31 are no longer the exact baselines, so the harness re-measures the lexical configurations on the same rebuilt pools. Compare against those, not against T84's figures. If you choose (b), commit a trimmed pool snapshot (stage-1 records only, abstracts cut, ~5–10 MB of public PubMed metadata) so this doesn't happen again.
2. **Paid calls.** Confirm the Haiku spend (estimate ~$0.53, cap $2.00, evaluation account) directly in this session. I will then run steps 1–3, write the results here and update the PR.
3. **The 18/31 trigger** for proposing a paid end-to-end run on T66's 18 videos can't be evaluated until then.

## Tests and gate

- `app/tests/test_rerank_llm_t85.py`, 25 tests, Haiku mocked, no network. They cover:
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

- **Full backend suite: 2663 passed, 199 skipped on both Python 3.13 and /usr/bin/python3.11.** The skips are:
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
- No registry record: nothing was measured, and a record with no value would read as a result. The registry still validates and its test passes.
