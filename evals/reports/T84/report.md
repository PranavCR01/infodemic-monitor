# T84: model-written searches, Europe PMC and bigger pools (`RETRIEVAL_V4`, off)

> **Development numbers on the TUNE split, not product accuracy.**
> - `videos.csv` is filtered on `split == "tune"` before anything else is read, and every video is asserted tune in code (`t84_recall.cases`). No test-split file was opened.
> - Branches fetched by name only (`langgraph-build`, `eval/T78`). No `data/*` branch, eval/T76 or eval/T76b was fetched or read.
> - **Screen-only claims are excluded from every headline number** (lead's no-OCR decision): v114 c1 and c2 for real input, as in T81. They are reported apart.
> - Paid calls: **Haiku `search_assist` only**, evaluation Anthropic account, **$0.1097 actual** (hard cap $2.00). No Opus, Sonnet, verifier, critic or pipeline run.

## Headline

- **Primary metric (T78's real extracted claims; 31 claims with a gold-cited PMID): v4 keeps a gold record for 13/31.** That compares with T78 7/31 and T81 (v3) 12/31, so **+1 claim over v3**. It is within what one or two live-source changes can move (see "Live variance").
  - T66's 18 videos: 12/28, the same as v3.
  - Other tune videos: 1/3 (v3 0/3).
- **Retrieval improved a lot; the reranker then lost most of the gain.**
  - Claims with a gold record anywhere in the pool: 15 → **22** of 31.
  - Gold records never retrieved: 38 → **26** of 60.
  - Gold records dropped by the reranker: 5 → **15**.
  - Against v3, v4 **gains 6 claims and loses 5**. Every loss is a gold record that v3's own query still retrieves, now pushed out of the top 10 by the larger pool (237 records per claim vs 40).
- **On gold claim texts v4 is worse:** 28/73 vs 30/73 for v3.
- **The ablations point the same way.**
  - Without Europe PMC: real 14/31, gold 33/73.
  - Without the 40-deep pools (20 deep): 13/31 and 33/73.
  - So, as built, Europe PMC and the 40-deep pools crowd the cap of 10 more than they add.
  - The rerank on the model's terms does help: without it, real is 10/31.
- **Secondary (tune videos outside T66's 18), first measurement:** real claims 1/3 (v3 0/3). On gold texts 10/33 (v3 9/33).
  - 3 real claims is too few to conclude anything.
  - A bug was fixed after the first run; the numbers before and after are below.
- **The next bottleneck is the reranker, not the query.** Recommendation for the lead: if v4 is ever turned on, turn Europe PMC off (`query_v4.USE_EUROPEPMC = False`). I did not change that default, because I chose it after seeing the secondary numbers. Better still, fix the reranker first (see "Left for a person").
- **Kept but INSUFFICIENT (T78, verifier strictness): none.** All 7 T78 claims with a gold record in the verifier's pool got a non-INSUFFICIENT verdict (list below).

## What was built

Switch `routing.RETRIEVAL_V4` (default **off**; acts only with `RETRIEVAL_V2` on, and extends the v2 or v3 plan; not in `LABEL_POLICIES`). Modules: `app/core/retrieval/query_v4.py` and `app/core/retrieval/europepmc.py`. Wiring: `retrieval_nodes.py` and `graph_provider.retrieval_v4_helpers`.

| part | what it does |
|---|---|
| (a) `search_assist` step | One Haiku call per claim, prompt **`search_assist_v3`** (new; v1 and v2 are unchanged). Input: the claim; its grounded T70 context (universal claims: subject and outcome only, v3's guardrail); the video topic. Each is fenced as untrusted video text; `<`/`>` are stripped, so the text cannot close a fence. Context items or a topic grounded only in on-screen (`o*`) segments are not sent (no OCR). Output: a forced tool call with 3–5 searches: `pico`, `technical` (lay → indexed vocabulary), `synthesis`, `opposite` (contradicting outcome). Each search is PICO concepts (MeSH heading + ≤3 tiab synonyms), validated by pydantic. Every term goes through `assist.clean_term`: no PMIDs, DOIs, URLs, boolean operators or filler. **Code builds the queries** (concepts of one side OR, sides AND; synthesis gets the Tier 1 filter; fitted under PubMed's 400-character cap). Invalid output or a failed call leaves v2/v3 alone; the plan's `v4` block records status, prompt and model. When v3 plans no rung at all, the model's searches become the ladder. |
| route | `config/routing.yaml` → `switch_routes.RETRIEVAL_V4.search_assist: claude-haiku-5-5 / search_assist_v3`. It sits **outside** the hashed `routing:` block, so `config_hash` and the pipeline-version `routing_hash` are unchanged (tested). In production the writer runs on a router over the caller's clients and **shares its call records**, so the cost is counted with the video's. |
| (b) Europe PMC | `EuropePmcClient`: one fixed endpoint, `resultType=lite`, `SRC:MED`, `TITLE_ABS:` fields, 3 req/s, 15 s timeout, 2 MB cap, retries on 429/5xx. Each model search runs there after PubMed. Hits already in the claim's pool by PMID or DOI are dropped before fetching; the rest are fetched by PubMed EFetch, so the records have one shape. Provenance is `query = "europepmc: …"`. The host was reachable; nothing was blocked. |
| (c) pools | Model searches fetch `V4_DEPTH = 40` per source; v2/v3 rungs keep 20. |
| rerank | The frame is the claim + context (v3) **plus the model's intervention/outcome terms**, as synonyms of the side's first concept, or a new concept on an empty side. Population is never added. Cap 10 and threshold unchanged. |

**Process decisions (recorded in context/MULTI_AGENT.md §7ar):**
1. **`search_assist_v2` was superseded before any measurement.** It asked for the concepts of a side to be ANDed. Its 107 outputs showed the model listing distinct outcomes as separate concepts (`inflammation AND heart disease AND obesity`), which makes searches too narrow. v3 makes them alternatives. v2's file and responses are kept (`haiku_responses_search_assist_v2.json`); its spend ($0.0539) is in the total.
2. **Bug found during the first live run, fixed, measured again.** When v3 rejects every free-text rung (v135 c1 "a few might have about 20 parts per million"; v11 c3), no query was planned, so the model's searches never ran. Fixed in `V4Plan`, with a test (`test_model_searches_run_when_v3_plans_nothing`). The first run's log is kept (`first_run_log.txt`); before and after are below.
3. **Europe PMC prefetch.** Run sequentially, gold-text v4 would have taken over 2 h, almost all of it waiting on Europe PMC. So the harness pre-ran every Europe PMC search, 4 at a time, into the cache (`--prefetch-epmc`). Results are the same as a sequential run; the latency below is the sequential first run's.

## Data and what is live

| what | source | live or cached |
|---|---|---|
| T78 states | `evals/reports/T78/videos/*.json` on `origin/eval/T78`, read with `git show` | stored real-model run |
| Real claims (31 + 2 screen-only), contexts, topics | T81's `real_cases` (T72 matcher, as T80/T81) | stored |
| Gold claim texts (73 + 1 screen-only) | T73's `build_cases` | in-repo golden set, tune rows only |
| `search_assist` answers | Haiku, **live once** (2026-11-30), then cached in `haiku_responses.json` | every configuration read the same cached answers |
| PubMed | NCBI E-utilities, **live** 2026-11-30, through one file cache (not committed) | `NCBI_API_KEY` not set: keyless 2.5 req/s |
| Europe PMC | `www.ebi.ac.uk` REST, **live** 2026-11-30, same cache | — |
| Unit tests | Haiku mocked, fake PubMed, `httpx.MockTransport` Europe PMC | no network |

- **Live check:** v2_ctx and v3_ctx re-run live today reproduce T81's real-claim numbers exactly (7/31, 12/31; funnel 47/3/10).
- Gold texts give 30/73 for both, where T81 had 29/73: PubMed's order has moved by one record since.

## Recall by group

Each cell is claims with a gold record retrieved / **kept**, with gold records kept in brackets. Kept means among the ≤10 records passed to the verifier. Screen-only claims are excluded.

| config | real T66 (28) | real other (3) | **real all (31)** | gold T66 (40) | gold other (33) | gold all (73) |
|---|---|---|---|---|---|---|
| T78 as run (stored) | – | – | **7** (10 of 60) | – | – | – |
| v2_ctx (T78's retrieval, live) | 10 / **7** (10) | 0 / **0** (0) | 10 / **7** (10) | 24 / **21** (26) | 10 / **9** (9) | 34 / **30** (35) |
| v3_ctx (T81) | 15 / **12** (17) | 0 / **0** (0) | 15 / **12** (17) | 24 / **21** (26) | 10 / **9** (9) | 34 / **30** (35) |
| **v4_ctx (as built)** | 20 / **12** (18) | 2 / **1** (1) | 22 / **13** (19) | 31 / **18** (26) | 23 / **10** (11) | 54 / **28** (37) |
| v4 without Europe PMC | 20 / **13** (19) | 2 / **1** (1) | 22 / **14** (20) | 31 / **21** (30) | 22 / **12** (14) | 53 / **33** (44) |
| v4 without the term rerank | 20 / **9** (15) | 2 / **1** (1) | 22 / **10** (16) | 31 / **18** (26) | 23 / **11** (12) | 54 / **29** (38) |
| v4 with 20-deep pools | 18 / **12** (17) | 2 / **1** (1) | 20 / **13** (18) | 29 / **21** (28) | 22 / **12** (13) | 51 / **33** (41) |

**No-audio scope (T82/T83, merged during this task).** The gold-text input still holds one claim from a no-audio video, v110 c1 (as T81's did). No configuration keeps it, so excluding it changes only the denominators: gold all x/72, gold other x/32. The real input has no no-audio video.

**Screen-only, reported apart** (v114 c1, c2; 4 gold records): v2/v3 keep 0 claims. v4 keeps 1 (v114 c2, via the synthesis search) and retrieves another (v114 c1), which is then dropped.

## Funnel, before and after (real claims, 60 gold-cited records)

| stage | T78 as run (T81) | v2_ctx live | v3_ctx | **v4_ctx** | v4 no EPMC | v4 no term rerank | v4 depth 20 |
|---|---|---|---|---|---|---|---|
| never retrieved | 47 | 47 | 38 | **26** | 28 | 26 | 30 |
| retrieved, dropped by rerank | 3 | 3 | 5 | **15** | 12 | 18 | 12 |
| kept | 10 (all cited) | 10 | 17 | **19** | 20 | 16 | 18 |

- The harness runs no verifier, so there is no "cited" stage after T78. In T78 every kept record was cited.
- **What moved:** the model's searches pulled 12 more gold records into the pool (never retrieved 38 → 26). Only 2 of them survived to the verifier; the reranker dropped 10 more than under v3.
- The 26 still never retrieved, by claim:
  - v71 c1 ×4 and v71 c4 ×1 (clots, smoking);
  - v69 c5 ×3 (obesity and cancer);
  - v39 c8 ×2 (butter) and v39 c1 ×1;
  - v78 c1 ×2 and v78 c4 ×1 (the vaccine in pregnancy);
  - v11 c3 ×2 and v11 c6 ×1;
  - one each for v21 c5, v23 c2, v65 c2, v69 c14, v87 c1, v87 c2, v109 c5, v122 c2 and v122 c3.

## Per claim, real input

Cells are gold PMIDs retrieved/kept. "From" is where v4's kept or retrieved gold records came from: source / query kind (`question` = v2/v3's rung, `llm_*` = model search, `epmc:` = Europe PMC).

| claim | gold | v2 | v3 | **v4** | v4 no EPMC | v4 no term | v4 d20 | v4 from | text |
|---|---|---|---|---|---|---|---|---|---|
| v11 c2 | 2 | 1/1 | 1/1 | 2/1 | 1/1 | 2/1 | 2/1 | epmc:llm_pico (dropped), question | saturated fats, which are totally fine |
| **v11 c3** | 3 | 0/0 | 0/0 | **1/1** | 1/1 | 1/0 | 1/1 | pubmed llm_technical | in almost every study, the people are months later healthier |
| **v11 c6** | 4 | 1/0 | 1/0 | **3/2** | 2/1 | 3/0 | 2/1 | epmc:llm_synthesis, llm_pico; question (dropped) | seed oils are super great for your health |
| **v21 c1** | 1 | 0/0 | 0/0 | **1/1** | 1/1 | 1/1 | 1/1 | llm_technical | You'll reduce abdominal fat. |
| v21 c5 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | [Almonds] reduce your hunger. |
| v23 c2 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | The COVID vaccine introduction has had a catastrophic negative effect |
| v23 c6 | 2 | 1/1 | 1/1 | 2/1 | 2/1 | 2/2 | 1/1 | question; llm_synthesis (dropped) | you can reverse autism through diet |
| **v39 c1** | 2 | 0/0 | 0/0 | **1/1** | 1/1 | 1/0 | 0/0 | llm_synthesis | seed oils are unhealthy, leads to inflammation, heart disease |
| v39 c8 | 2 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | The butter should be eaten as a snack |
| v39 c14 | 2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | question | vegetables are bad for you |
| *v65 c2* | 2 | 1/1 | 1/1 | *1/0* | 1/0 | 1/1 | 1/0 | question (dropped) | eating too little salt is more dangerous than too much |
| v69 c4 | 2 | 0/0 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 | question | There's no amount that's been shown to be protective |
| v69 c5 | 3 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | Excess body fat is second only to smoking |
| v69 c13 | 3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | question | gotta cut out the processed meat |
| v69 c14 | 2 | 1/0 | 1/0 | 1/0 | 1/0 | 1/0 | 1/0 | question (dropped) | a colonoscopy … doesn't just detect |
| v71 c1 | 4 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | Over 80% of heart attacks and strokes are not plaque |
| v71 c4 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | Number one … is the inhalation of smoke |
| v78 c1 | 3 | 0/0 | 0/0 | 1/0 | 1/0 | 1/0 | 1/0 | llm_pico (dropped) | the vaccine and the booster was linked to miscarriages |
| v78 c4 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | 81 to 82% of women who got the vaccine |
| **v87 c1** | 2 | 0/0 | 0/0 | **1/1** | 1/1 | 1/0 | 1/1 | llm_synthesis | do not buy this water for your babies |
| v87 c2 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | The blood brain barrier is not fully formed until six months |
| v88 c3 | 2 | 1/1 | 1/1 | 2/2 | 2/2 | 2/2 | 2/2 | question, llm_pico | Si las relaciones ocurren muy cerca al día de la ovulación |
| *v88 c4* | 1 | 1/1 | 1/1 | *1/0* | 1/1 | 1/1 | 1/1 | question (dropped) | si las relaciones ocurren 3 días antes de la ovulación |
| *v109 c1* | 2 | 0/0 | 2/1 | *2/0* | 2/0 | 2/0 | 2/0 | question (dropped ×2) | Es un medicamento que trata diabetes tipo 2 |
| *v109 c2* | 2 | 0/0 | 2/1 | *2/0* | 2/0 | 2/0 | 2/0 | question (dropped ×2) | reduce el riesgo de un derrame cerebral |
| v109 c3 | 2 | 0/0 | 2/2 | 2/1 | 2/2 | 2/0 | 2/1 | question; 1 dropped | reduce los riesgos de ataques cardíacos |
| v109 c5 | 2 | 0/0 | 0/0 | 1/0 | 1/0 | 1/0 | 0/0 | llm_pico (dropped) | el cual si no está llevado de la mano con un médico |
| *v122 c1* | 1 | 0/0 | 1/1 | *1/0* | 1/0 | 1/1 | 1/0 | question (dropped) | esas estatinas, hacen daño al corazón |
| v122 c2 | 1 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | 0/0 | – | interfieren con la creación de COQ10 |
| **v122 c3** | 2 | 1/0 | 1/0 | **1/1** | 1/1 | 1/0 | 1/1 | question | La única forma de bajar el colesterol |
| v135 c1 | 1 | 0/0 | 0/0 | 1/0 | 1/0 | 1/0 | 1/0 | llm_pico (dropped) | a few might have about 20 parts per million |
| v114 c1 (screen-only) | 3 | 0/0 | 0/0 | 1/0 | 1/0 | 1/0 | 1/0 | llm_synthesis (dropped) | Eliminar toda la sal sube la presión arterial |
| v114 c2 (screen-only) | 1 | 0/0 | 0/0 | 1/1 | 1/1 | 1/0 | 1/1 | llm_synthesis | La causa de hipertensión prediabetes |

Bold marks a gain over v3 and italics a loss. All 5 losses are records found by v3's own `question` rung and dropped under v4: the larger pool outranks them.
- **v109 c1, c2:** the pool now holds many semaglutide trials and meta-analyses that score as high as the gold records.
- **v88 c4:** a near-duplicate claim's pool. The record is kept for v88 c3.

The per-claim rows for gold-text input, with each claim's v4 searches, are in `recall.json` (`configs.v4_ctx.gold.claims[*].v4.searches`).

## Generalisation (secondary: tune videos outside T66's 18)

| input | v3 | **v4 first measurement** | v4 after the bug fix | ablations after the fix (no EPMC / depth 20) |
|---|---|---|---|---|
| real claims (v21, v135; 3 claims) | 0/3 | **1/3** (v21 c1; log of the first run) | 1/3 (v135 c1 now retrieved but dropped) | 1/3 / 1/3 |
| gold texts (33 claims) | 9/33 | only v100 was reached (1/1) before the first run was stopped | **10/33** | 12/33 / 12/33 |

- The first run was stopped after the bug was found. Its gold-text pass had reached one video, so the first full gold-text number is the one after the fix.
- Nothing was tuned on these videos. The ablations were measured in the same pass as v4, not chosen afterwards.
- **3 real claims are too few to say anything about generalisation.** On gold texts the direction matches the primary: v4 as built +1; without Europe PMC or with shallower pools +3.

## Kept but INSUFFICIENT_EVIDENCE (T78, for a later task)

From T78's stored states: the matched claims where a gold-cited PMID was among the records the verifier received. **None had an INSUFFICIENT_EVIDENCE verdict**, so on this run there is no case of the verifier being too strict with a gold record in hand.

| claim | gold kept | T78 verdict | gold verdict |
|---|---|---|---|
| v11 c2 | 32428300 | MIXED | MIXED |
| v23 c6 | 28612113 | CONTRADICTED | CONTRADICTED |
| v39 c14 | 28338764, 33641343 | CONTRADICTED | CONTRADICTED |
| v65 c2 | 41243115 | CONTRADICTED | MIXED |
| v69 c13 | 40210826, 33838606, 34455534 | MIXED | SUPPORTED |
| v88 c3 | 7477165 | CONTRADICTED | CONTRADICTED |
| v88 c4 | 7477165 | CONTRADICTED | CONTRADICTED |

- Two verdicts differ from gold with the record in hand: v65 c2 and v69 c13. Neither is INSUFFICIENT.
- The 6 claims v4 newly brings a gold record to (v11 c3, v11 c6, v21 c1, v39 c1, v87 c1, v122 c3) have **not** been verified. Whether their verdicts would be INSUFFICIENT is unmeasured: it needs a paid verify replay.

## Latency and request counts

| per claim (107 claims, both inputs) | v3_ctx | **v4_ctx** | v4 no EPMC |
|---|---|---|---|
| NCBI esearch | 2.82 | **6.88** | 6.89 |
| NCBI efetch (upper bound: queries with records + abstract fill) | 2.49 | ~**9.9** | 6.45 |
| Europe PMC searches | 0 | **4.07** | 0 |
| Europe PMC hits dropped as PubMed duplicates | – | 39.0 of ~160 | – |
| pool size (records reranked), mean | 40 | **237** | 146 |
| Haiku calls | 0 | 1 (p50 2.4 s, p90 3.3 s; ~2,380 in / 570 out tokens) | 1 |

- **Cold, sequential wall time** (first run, real claims, keyless NCBI): v2_ctx 2.5 s/claim (cold); **v4_ctx 45 s/claim**. That includes the harness rewriting a ~20 MB cache file every 200 entries, which production does not do. v3 ran warm after v2, so it has no comparable figure.
- **Europe PMC dominates.**
  - Single 40-deep searches took 1.1 s, 8.8 s and 32.9 s (each ~35 KB).
  - In the prefetch, 62 of 644 searches (9.6%) **still failed after 3 attempts** (58 read timeouts at 15 s, 4 HTTP errors); 60 succeeded on a second pass.
  - In the node, a Europe PMC failure is recorded as an error and the claim goes on with PubMed (tested).
- **NCBI:** about 17 requests per claim, so about 7 s at the keyless 2.5/s and about 2 s with an API key (9/s). Set `NCBI_API_KEY` before turning v4 on.
- **Request totals:** the first (killed) run, the prefetch (967 Europe PMC requests for 644 searches, plus 87 on the second pass) and the final run share one cache. So the meaningful numbers are the per-claim counts above, which come from each claim's trail and are exact. The final run sent 198 esearch, 407 efetch and 2 Europe PMC requests for cache misses.

## Live variance

The first run was stopped mid-way, and the cache entries written after its last save were fetched again in the second run. v88 then read 2/2 in the first run and 1/2 in the second. Live PubMed and Europe PMC answers (order, hit sets) shift between fetches, and with 237-record pools one moved record changes what makes the top 10. Differences of ±1 claim between configurations here are within that noise.

## Spend

| step | estimate (dry run) | actual (API usage) |
|---|---|---|
| `search_assist_v2`, 107 calls (superseded) | $0.049 expected / $0.089 worst | **$0.0539** |
| `search_assist_v3`, 107 calls (measured) | $0.049 expected / $0.089 worst | **$0.0558** |
| **total** | | **$0.1097** of the $2.00 hard cap |

- The dry run is calls × estimated input tokens (~1,850) + output (550 expected, 1,200 cap) × Haiku $0.10/$0.50 per Mtok from routing.yaml.
- `SpendGuard` booked real usage. The v3 run's cap was set to the remaining $1.94, so the task-wide cap held. 0 calls refused, no claim cut.
- All 214 calls returned a valid tool call (`ok`). Every response is cached, so reruns are free.

## Switch off: byte-identical

`scripts/t84_off_fingerprint.py` was run in this tree and with `FP_BACKEND` pointing at a worktree of `origin/langgraph-build`: at d540981 before the rebase and at 7eb0c4b after it. Both times the outputs were **byte-identical** (`cmp`; 15,091 bytes each), and each side printed its own code path. Fingerprinted:
- T75's full mocked graph runs (sample + v135, with the job result);
- the judge + review replay on T66's tune states;
- routing hashes;
- T79's validation and v5 verifier;
- T73's retrieval nodes on T66;
- the v2 path and **the v3 path** (plan, one retrieve round with each query's depth, rerank) on all 20 T78 states;
- the recall harness rows for v1/v2 and v3;
- the loaded routing table: `config_hash`, `routing_hash` 70b785e4, the steps and their routes.

The T66 nodes, T78 v2 and recall-row hashes equal T81's published ones (`8a509f4c…`, `3e096211…`, `d41670ad…`).

**Left out:** T75's judge replay on *golden* states. It reads `origin/data/t38-frozen-evidence`, a `data/*` branch this task may not fetch.

## What is mocked

- **Unit tests** (`test_retrieval_v4_t84.py`, 25 tests): the Haiku step is a mocked caller (`MockCaller`, `MockWriter`, a mocked SDK client under a real `SpendGuard`); PubMed is a fake retriever; Europe PMC is `httpx.MockTransport`. No network, no model.
- **The measurement** runs no verifier and no critic. It measures what reaches the verifier, not verdicts.

## Left for a person

1. **Don't turn `RETRIEVAL_V4` on as built.** The gain on real claims is +1/31, within live noise, and on gold texts it loses 2/73. It costs about 4 Europe PMC searches (1–33 s each, ~10% timeouts) and 7 NCBI requests per claim.
2. **The reranker is now the bottleneck.** Under v4, 15 of 60 gold records reach the pool and are dropped. Options, none built:
   - the existing cross-encoder hook (`cross_encoder.py`), measured on these pools;
   - reserve kept slots for v3's own top records, so model searches can only add;
   - a per-claim model rerank (paid).
   This needs a decision before more query work, because better queries alone are now absorbed by the cap.
3. **If v4 is kept, turn Europe PMC off** (`query_v4.USE_EUROPEPMC = False`): 14/31 and 33/73 without it, vs 13/31 and 28/73 with it. Not changed here, because it was chosen after seeing the secondary numbers.
4. **Moving the route:** if the switch is turned on for good, move `search_assist` from `switch_routes` into the hashed `routing:` block, so pipeline_version names it.
5. **A paid verify replay** on the 6 claims v4 newly brings a gold record to would show whether verdicts follow. T81's proposal and costs apply.
6. **Still never retrieved after v4** (26 records): butter vs saturated fat (v39 c8), "the vaccine" vs mRNA COVID-19 vaccines (v78 c4), clots (v71). The model wrote the right concepts for several of these (v39 c8 `Butter` / `Milk Fat`), but the gold records do not rank in the top 40. Depth or indexing, not vocabulary.

## Files

- `recall.json`: every configuration × input: summary, funnel, request counts, per claim rows (`v4_ctx` rows carry each claim's searches and kept titles; ablation rows are trimmed), and the T78 kept-gold verdict list.
- `haiku_responses.json` / `haiku_responses_search_assist_v2.json`: every Haiku answer with usage and latency. These are the cache; no key or personal data.
- `spend.json` / `spend_search_assist_v2.json`: dry run + `SpendGuard` summary per prompt version.
- `prefetch_epmc.json`: the Europe PMC prefetch passes.
- `first_run_log.txt`: the first live run's per-video log, before the bug fix: the cold timings and the first secondary measurement.
- Scripts:
  - `backend/scripts/t84_recall.py`: dry run, query writing, prefetch, recall.
  - `t84_tables.py`: the tables above.
  - `t84_registry.py`: registry records.
  - `t84_off_fingerprint.py`: the off gate.
- Registry: `evals/registry/T84-*.json` (28 records, split tune, live and cached noted, screen-only excluded).
