# T81: retrieval funnel on T78's real-model run, and retrieval v3 (`RETRIEVAL_V3`, off)

> **Development numbers on the TUNE split, not product accuracy.** No model calls ($0).
> - The test split was not read: `videos.csv` is filtered on `split == "tune"` before anything else, and every video is asserted tune.
> - eval/T76 and data/golden-label-set were never checked out or read. A bare `git fetch origin` did download their refs once; see "Process incident".

> **Screen-only claims are excluded from every headline number** (lead decision 2026-11-29: OCR is not used, and no-audio videos are out of scope).
> - Screen-only means the system claim cites only `o*` (on-screen) segments, or its gold claim has `claim_source = screen`.
> - **Real input:** v114 c1 and v114 c2 (4 gold records: 3 never retrieved, 1 dropped).
> - **Gold-text input:** v100 c1.
> - **Funnel:** 5 verified claims (v23 c3, v92 c4, v114 c1–c3).
> - None of these gained or lost a kept record under v3. Totals including them are given beside each table.
> - v3 reads no OCR segment. It uses the T70 context text and the topic, which come from speech once OCR is off.

## Headline

- **Retrieval is the bottleneck, not the verifier.** On T78's real-model run, the 31 speech-sourced verified claims that match a gold claim citing a PMID have 60 gold-cited PMIDs:
  - **47 never retrieved (78%)**;
  - 3 retrieved and dropped by the reranker (5%);
  - **0 kept but not cited**;
  - 10 kept and cited (17%).

  The verifier cited every gold record it was given. Including the screen-only claims: 64 records, 50/4/0/10.
- **Biggest fixable cause: lost referent.** The claim's subject is elsewhere in the video. Either T70 marked the claim `universal`, so `planner_hint` gives the planner no context at all, or only the video topic names the subject.
  - v69 c4 (context: alcohol, cancer) was searched as `there's protective none`.
  - v109's Ozempic claims were searched without semaglutide.
- **Built: `RETRIEVAL_V3` (off).** It fills a universal claim's empty side from its own T70 subject/outcome, or else from the topic's single intervention. It does not run degenerate free-text rungs. The reranker scores against the same filled frame.
- **Real T78 claims (live PubMed):** claims with a gold record kept go from **7/31 to 12/31**; gold records kept go from 11 to 18 of 60. That is 5 claims gained and 0 lost.
  - (i) T66's 18 videos: 7/28 → 12/28.
  - (ii) Other tune videos: 0/3 → 0/3.
  - Including screen-only claims: 7/33 → 12/33.
- **Gold claim texts (T73's input):** no change, 29/73 → 29/73 ((i) 21/40, (ii) 8/33).
  - This input gives every claim *specific* context, so the universal-claim gap never shows. That is part of why T73's offline gain did not carry over to real claims.
- **Not adopted: deeper Tier 1 (50 instead of 20).** It retrieves more gold records but keeps fewer, because extra syntheses push gold records past the cap of 10. Measured as `v3_ctx_depth50`; the knob stays at 20.
- **What remains is not a query-form problem.** 26 of the 47 never-retrieved records belong to claims whose best query was well formed, and 40 of the 47 are not in the top 200 of any query the claim ran.
  - These are concept and indexing gaps: seed oils vs linoleic acid, butter vs saturated fat, "the vaccine" vs mRNA COVID-19 vaccines.
  - The fixes there are lexicon growth or model-assisted query writing (`plan_search`). Both carry overfitting or cost risk (see "Left for a person").


## Data and what is live

| what | source | live or fixture |
|---|---|---|
| T78 states | `evals/reports/T78/videos/*.json` on `origin/eval/T78` @ a09ea86, read with `git show`, not copied | stored real-model run |
| Funnel stages, query classes, rerank replay | the stored states only | no network |
| Depth check of never-retrieved records (rank at depth 200), gold titles | NCBI E-utilities, 2026-11-29 | **live**, via a file cache |
| Recall before/after (both inputs, 3 configurations) | NCBI E-utilities, 2026-11-29 | **live**; every esearch and record went through one file cache, so all configurations saw the same responses |
| Abstract fill of kept records | NCBI EFetch | live; it bypasses the cache by design. It runs after the kept set is chosen, so it cannot change these numbers |
| Crossref | api.crossref.org | **live**, one lookup (below) |
| Unit tests (`test_retrieval_v3_t81.py`) | fake retrievers | no network |

- `NCBI_API_KEY` was not set, so the run used the keyless rate (2.5 requests/s).
- The raw responses are not committed. `funnel.json` and `recall.json` have every claim's queries, kept titles and results.
- **T78 reproduction:** with `v2_ctx`, the harness reproduces T78's queries exactly for 29/33 claims.
  - The other 4 (v87 c1, v109 c2, c3, c5) match on the first round. T78 ran extra rounds for them at the critic's request, and the harness runs no critic.
  - The harness's `v2_ctx` result, 7/33 claims kept, is the same as T80's figure from the stored states.

## (a) Funnel

**Stage of each gold-cited PMID** (`funnel.json`, `scripts/t81_funnel.py`), speech-sourced claims:

| group | never retrieved | retrieved, dropped | kept, not cited | kept and cited | total |
|---|---|---|---|---|---|
| (i) T66's 18 videos | 44 | 3 | 0 | 10 | 57 |
| (ii) other tune (v21, v135) | 3 | 0 | 0 | 0 | 3 |
| **all (31 claims)** | **47 (78%)** | **3 (5%)** | **0 (0%)** | **10 (17%)** | 60 |
| screen-only (v114 c1, c2), reported apart | 3 | 1 | 0 | 0 | 4 |

**Dropped (3),** from a replay of the v2 reranker on the stored pool. The replay reproduces T78's kept list exactly for these claims.
- **Over the cap of 10 (2):**
  - v69 c14 "AGA Clinical Practice Update on risk stratification…", relevance 0.84, rank 20;
  - v11 c6 "Are Seed Oils the Culprit…", relevance 0.5, rank 27.
- **Below the 0.4 threshold (1):** v122 c3 "Low-Fat and Low-Carbohydrate Diets … Lipid Levels", relevance 0.0.
- **Screen-only, also below threshold:** v114 c1 "Replacing salt with low-sodium salt substitutes … cardiovascular health", relevance 0.0. The lexicon terms are `salt intake` and `cardiovascular disease`, so it matches neither.

**Never retrieved (47), by the class of the claim's *best* query:**

| best query of the claim | records | example |
|---|---|---|
| stop-word / pronoun only | 6 | v69 c4 `there's protective none` (context: alcohol, cancer); v11 c3 `almost months healthier`; v135 c1 `about parts million` |
| fragment | 1 | v21 c1 `you'll abdominal fat` (context: almonds) |
| lost subject / referent | 10 | v109 c1–c3, c5 searched without semaglutide (only the topic names it: "…automedicar con Ozempic (semaglutida)"); v122 c1 statins without the outcome; v71 c4 smoking without clots |
| wrong concept (hand-labelled) | 4 | v71 c1 searched `calcium AND cardiovascular disease`, the terms the claim *denies*; the claim is about clots |
| well formed | 26 | v39 c1 seed oils (gold: linoleic acid meta-analyses); v39 c8 butter (gold: saturated fat); v78 c1 "Vaccines" AND miscarriage (gold: mRNA COVID-19 vaccines); v69 c5 obesity AND cancer (too many reviews) |

- So **21 of the 47 (45%)** come from a claim whose best query was degenerate, lost its subject, or used the wrong concept. These are what v3 targets.
- **Depth, checked live** (every query the claim ran, re-run at depth 200), for the 47 never-retrieved records:
  - 2 at ranks ≤ 20: PubMed's order has moved since T78 ran.
  - 3 at 21–50: v11 c6 rank 24, v23 c6 rank 30, v109 c5 rank 34.
  - 2 at 51–200.
  - **40 not in the top 200.** Depth is not where recall is lost.

**Queries** (188 distinct queries run for the 80 speech-sourced verified claims, Tier 1 wrapper stripped):

| class | queries | rule |
|---|---|---|
| well formed | 111 | concept query (MeSH/[tiab]) carrying the claim's referent, or free text naming a lexicon concept |
| untranslated non-English | 30 | free text of a non-English claim; translation was off in T78 (`translate_claims`). The concept rungs of the same claims are language-neutral |
| lost subject / referent | 23 | concept query missing a side the claim leaves empty, while its T70 subject/outcome (any scope) or the topic's one intervention names it |
| fragment | 11 | free text with no lexicon concept (`limit fda used before`) |
| stop-word / pronoun only | 9 | ≤ 1 meaningful word (`you'll mood`, `food million`) |
| wrong concept | 4 | hand label, v71 c1 and c3 (the negated terms were searched) |

- 19 of the 80 claims had a lost referent.
- Including the 5 screen-only verified claims: 197 queries on 85 claims.
- **Extraction cases noted, not in scope:**
  - v71 c7 merges "not vaping" and "just stop smoking" (T80).
  - v69 c4 lost its subject at extraction ("There's no amount…" without "[of alcohol]"); v3 recovers it from the context.

## (b) What was built, and why it follows from the funnel

Switch `routing.RETRIEVAL_V3` (default off; acts only with `RETRIEVAL_V2` on; not in `LABEL_POLICIES`). Module `app/core/retrieval/query_v3.py`, wired in `retrieval_nodes.py`.

| funnel loss | v3 change |
|---|---|
| lost referent on universal claims (v69 c4, v21, v122 c1) | **Referent fill.** For a universal claim, its grounded T70 `subject` and `outcome` may fill a side the claim leaves empty, by v2's rules (nothing the claim names is replaced). Population, exposure and amount are still never used, and no route facet comes with the subject. Specific claims are planned exactly as in v2. |
| subject only in the video topic (v109) | **Topic referent.** If nothing names an intervention, the topic's intervention fills it, only when the topic names exactly one and does not deny it. v71's topic "not plaque, cholesterol or calcium" gives none. |
| stop-word / fragment / untranslated rungs | **Not run.** Stop-word-only rungs are always dropped. Fragments and untranslated rungs are dropped unless nothing else remains. A rebuilt rung (intervention AND up to 2 of the claim's own words, e.g. `almond AND mood`) joins the first round. Rejections are recorded in the plan's `v3` block. |
| rerank scored the claim alone (v69 c4 kept an eviction-policy paper) | The reranker scores against the same filled question. |
| depth (3 of 50 at ranks 21–50) | Built as a knob (`TIER1_DEPTH`), measured at 50, **not adopted** (below). |
| dropped by threshold (2) | Not built: 2 records, and a lexicon fix. |
| Crossref blocked in T78 | Nothing to build. It now resolves live through the existing client: `10.1038/s44360-026-00122-0` gives "Environmental and lifestyle drivers of early-onset cancer", *Nature Health* 2026, no abstract in Crossref. The T78 failure was the proxy. |

**Design deviation the lead must approve before turning it on.** §4's scope guardrail says no context reaches the planner for a universal claim. v3 relaxes this **for retrieval only**, and only for the thing the claim is about. The verifier and judge still see the claim as stated. The design doc §6 now describes v3, behind its switch.

## (c) Recall before and after

Kept = any gold-cited PMID among the ≤ 10 records passed to verification. Each cell is claims retrieved / kept, with gold records kept in brackets. All numbers are **live** PubMed through the shared cache. Screen-only claims are excluded.

| config | gold text (i) T66, 40 | gold text (ii) other, 33 | gold text all, 73 (records of 115) | **real (i) T66, 28** | **real (ii) other, 3** | **real all, 31** (records of 60) |
|---|---|---|---|---|---|---|
| v2_ctx (T78's retrieval) | 24 / 21 | 9 / 8 | 33 / 29 (35) | 9 / 7 | 0 / 0 | 9 / **7** (11) |
| **v3_ctx (built)** | 24 / 21 | 9 / 8 | 33 / 29 (35) | 14 / **12** | 0 / 0 | 14 / **12** (18) |
| v3_ctx_depth50 (not adopted) | 26 / 19 | 11 / 10 | 37 / 29 (37) | 15 / 10 | 1 / 1 | 16 / 11 (18) |

Including screen-only claims (v100 c1 gold; v114 c1, c2 real):
- **Gold text:** 29/74 kept in every configuration.
- **Real:** 7/33 → 12/33, and 11/33 at depth 50.

- **v3 vs v2.**
  - Real input: 5 claims gain a kept gold record (v69 c4, v109 c1, v109 c2, v109 c3, v122 c1), and **0 lose** one.
  - Gold-text input: identical on all 73 claims (74 including screen-only). The rejected rungs never held a gold record.
- **Depth 50 vs depth 20.**
  - Real input: v109 c2 and v122 c1 lose the record that depth 20 had kept, and v21 c1 gains one.
  - Gold-text input: 3 claims v2 kept are lost (v109 c2, v109 c9, v122 c1) and 5 gain. The extra Tier 1 syntheses outrank the gold record.
- **Group (ii) is tiny for real claims.** T78 ran only two non-T66 videos (v21, v135), so 3 matched claims. No conclusion about generalisation can be drawn from it.

**Per claim, real input** (retrieved/kept gold PMIDs; **bold** = gain). "best query" is T78's, from the funnel:

| claim | group | gold PMIDs | T78 funnel stages | T78 best query | v2 | v3 | v3 d50 | v3 referents · rejected | text |
|---|---|---|---|---|---|---|---|---|---|
| v11 c2 | T66 | 2 | never×1, cited×1 | well_formed | 1/1 | 1/1 | 1/1 | – · – | saturated fats, which are totally fine |
| v11 c3 | T66 | 3 | never×3 | stopword_pronoun | 0/0 | 0/0 | 0/0 | – · stopword_pronoun | in almost every study, the people are months later healthier |
| v11 c6 | T66 | 4 | never×3, dropped×1 | well_formed | 1/0 | 1/0 | 2/0 | – · – | seed oils are super great for your health. They're totally fine |
| v21 c1 | other | 1 | never×1 | fragment | 0/0 | 0/0 | 1/1 | subject · fragment, stopword_pronoun | You'll reduce abdominal fat. |
| v21 c5 | other | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · – | [Almonds] reduce your hunger. |
| v23 c2 | T66 | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · – | The COVID vaccine introduction has had a catastrophic negative effect |
| v23 c6 | T66 | 2 | never×1, cited×1 | well_formed | 1/1 | 1/1 | 2/2 | – · – | you can reverse autism through diet |
| v39 c1 | T66 | 2 | never×2 | well_formed | 0/0 | 0/0 | 0/0 | – · – | seed oils are unhealthy, leads to inflammation, heart disease, obesity |
| v39 c8 | T66 | 2 | never×2 | well_formed | 0/0 | 0/0 | 0/0 | – · – | The butter should be eaten as a snack and it is healthy for you to do |
| v39 c14 | T66 | 2 | cited×2 | well_formed | 2/2 | 2/2 | 2/2 | – · stopword_pronoun | vegetables are bad for you |
| v65 c2 | T66 | 2 | never×1, cited×1 | well_formed | 1/1 | 1/1 | 2/1 | – · – | eating too little salt is actually more dangerous than eating too much |
| **v69 c4** | T66 | 2 | never×2 | stopword_pronoun | 0/0 | **2/2** | 2/2 | subject, outcome · stopword_pronoun | There's no amount that's been shown to be protective. Less is better, |
| v69 c5 | T66 | 3 | never×3 | well_formed | 0/0 | 0/0 | 0/0 | – · – | Excess body fat is second only to smoking as a modifiable cause of can |
| v69 c13 | T66 | 3 | cited×3 | lost_subject | 3/3 | 3/3 | 3/3 | outcome · fragment | gotta cut out the processed meat, the bacon, the hot dogs, the deli me |
| v69 c14 | T66 | 2 | never×1, dropped×1 | well_formed | 0/0 | 0/0 | 1/0 | – · – | a colonoscopy ... is one of the only tests in medicine that doesn't ju |
| v71 c1 | T66 | 4 | never×4 | wrong_concept | 0/0 | 0/0 | 0/0 | – · – | Over 80% of heart attacks and strokes are not plaque cholesterol or ca |
| v71 c4 | T66 | 1 | never×1 | lost_subject | 0/0 | 0/0 | 0/0 | outcome · – | Number one … is the inhalation of smoke from cigarettes. |
| v78 c1 | T66 | 3 | never×3 | well_formed | 0/0 | 0/0 | 0/0 | – · – | the vaccine and the booster was linked to miscarriages in pregnant wom |
| v78 c4 | T66 | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · – | 81 to 82% of women who got the vaccine in the first trimester experien |
| v87 c1 | T66 | 2 | never×2 | well_formed | 0/0 | 0/0 | 0/0 | – · – | do not buy this water for your babies. It is very dangerous. |
| v87 c2 | T66 | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · – | The blood brain barrier is not fully formed until six months of age. |
| v88 c3 | T66 | 2 | never×1, cited×1 | well_formed | 2/2 | 2/2 | 2/2 | – · untranslated | Si las relaciones ocurren muy cerca al día de la ovulación, pues hay m |
| v88 c4 | T66 | 1 | cited×1 | well_formed | 1/1 | 1/1 | 1/1 | – · untranslated | si las relaciones ocurren 3 días antes de la ovulación, la probabilida |
| **v109 c1** | T66 | 2 | never×2 | lost_subject | 0/0 | **2/1** | 2/1 | topic · untranslated | Es un medicamento que trata diabetes tipo 2 |
| **v109 c2** | T66 | 2 | never×2 | lost_subject | 0/0 | **2/1** | 2/0 | topic · untranslated | reduce el riesgo de un derrame cerebral |
| **v109 c3** | T66 | 2 | never×2 | lost_subject | 0/0 | **2/2** | 2/2 | topic · untranslated | reduce los riesgos de ataques cardíacos |
| v109 c5 | T66 | 2 | never×2 | lost_subject | 0/0 | 0/0 | 0/0 | topic · untranslated | el cual si no está llevado de la mano con un médico especialista, pued |
| v114 c1 (screen-only) | T66 | 3 | never×2, dropped×1 | well_formed | 0/0 | 0/0 | 1/0 | – · untranslated | Eliminar toda Ia sal sube la presion arterial,Y se tiene incidencia a |
| v114 c2 (screen-only) | T66 | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · untranslated | La causa de hipertension prediabetes, el es Ja azucar de los carbohidr |
| **v122 c1** | T66 | 1 | never×1 | lost_subject | 0/0 | **1/1** | 1/0 | subject · untranslated | esas estatinas, hacen daño al corazón |
| v122 c2 | T66 | 1 | never×1 | well_formed | 0/0 | 0/0 | 0/0 | – · untranslated | Está demostrado que interfieren con la creación de COQ10, que necesita |
| v122 c3 | T66 | 2 | never×1, dropped×1 | well_formed | 1/0 | 1/0 | 1/0 | – · untranslated | La única forma de bajar el colesterol es bajar los carbohidratos refin |
| v135 c1 | other | 1 | never×1 | stopword_pronoun | 0/0 | 0/0 | 0/0 | – · stopword_pronoun | a few might have about 20 parts per million |

- The gold-text per-claim rows are in `recall.json` (`configs.<name>.gold.claims`). `v3_ctx` equals `v2_ctx` on every one of them.
- v3 still misses three kinds of claim:
  - v135 c1: the topic names two interventions, so no topic fill.
  - v11 c3: nothing searchable is left.
  - v87 c2: its population "babies" is not used, because the claim is universal and the guardrail holds.

### Request volume (NCBI rate limits)

| config | esearch per claim (real / gold) | efetch per claim, upper bound (real / gold) |
|---|---|---|
| v2_ctx | 2.91 / 3.12 | 2.45 / 2.43 |
| v3_ctx | **2.76 / 2.85** | 2.55 / 2.46 |

- v3 sends fewer esearch requests, because rejected rungs are not run. The upper bound on efetch rises slightly: the rebuilt rung, and abstract fills for the newly kept records.
- At NCBI's keyless 3 requests/s, a 5-claim video's first round is about 27 requests, about 10 s. With a key (10/s) it is about 3 s.
- Cold-cache totals for the first configuration of this run (both inputs, 107 claims) were 268 esearch + 220 efetch.

## Switch off: byte-identical

`scripts/t81_off_fingerprint.py` ran in this tree and with `FP_BACKEND` pointing at a worktree of `origin/langgraph-build`: first at e285c4b, and again after rebasing onto 20347c0. **The two outputs are byte-identical both times** (`cmp`), with the same hashes, and each side printed its own code path. Fingerprinted:
- T79's full harness: T75's mocked graph runs, judge replays and routing hashes; validation on the T66/T78 tune states; the v5 verifier.
- T73's retrieval nodes on the 18 T66 states.
- The v2 path (RETRIEVAL_V2 + CLAIM_CONTEXT on, as T78 ran) on all 20 T78 states: `plan_retrieval`, one `retrieve_evidence` round (every bundle query, the trail and the errors) and `rerank_evidence` on the stored records.
- The recall harness's rows.

| part | sha256 |
|---|---|
| T78 v2 retrieval nodes (20 videos) | `3e0962118ac1ef58dce2f1b9b111b96e434ce46fcf1ee027dcb4160f554e0a14` |
| T66 retrieval nodes (v1) | `8a509f4cec5a43e48860caa03821502634b22a310594ceb9a91877538213b413` |
| recall harness rows | `d41670ad5c8d2aaa14dea73f1fc6fe7fac661cc5b300a16769d6dee7f949c4d6` |

## What is mocked

- **Unit tests:** PubMed is a fake retriever; the claims are T78's real wording, written into the tests.
- **No model-assisted step is used.**
  - v3 adds no model call.
  - `plan_search` (search assistant) and `translate_claim` stay as they were, unused here: translation was off in T78, and the harness runs none.
- **The measurement runs no verifier and no critic.** It measures what reaches the verifier, not verdicts.

## Proposed paid check (not run)

Replay `verify_claims` + `critique_verification` on T78's stored claims, contexts and selection (no re-extraction, no stance), with retrieval v3. Score each verdict against gold. Prices come from T78's own spend:
- verify: $0.068/call, about 1.78 calls per claim with revisions;
- critic: $0.0175/call.

| scope | calls (verify + critic) | estimate | suggested hard cap |
|---|---|---|---|
| the 31 speech-sourced matched claims with a gold PMID (direct test: do the 7 extra kept gold records turn INSUFFICIENT into the gold verdict?) | ~55 + 55 | **~$5** | $8 |
| all 85 verified claims of T78's 20 videos (also the label-level effect through T80's replay) | ~151 + 151 | **~$13** | $18 |
| optional: + translation on (`translate_claims`, Haiku) for the 25 Spanish claims | +25 | +<$0.05 | — |

This needs the lead's direct approval with a cap (CLAUDE.md rule 3).

## Process incident

Partway through, a bare `git fetch origin` (default refspec) downloaded the `origin/eval/T76` and `origin/data/golden-label-set` refs.
- They were never checked out, shown or read, and I deleted the remote-tracking refs.
- The sandbox refused the object prune. The container is ephemeral.
- Because the pinned golden-set commit was then present locally, `test_judge_crosscheck` ran and passed in the final suite runs instead of skipping. It compares a vendored fixture with that commit, which CI fetches on purpose.
- All later fetches named their branch.

## Left for a person

1. **Decide the scope-guardrail change for retrieval.** v3 lets a universal claim's subject and outcome reach the search, never its population, exposure or amount, and only when the claim leaves that side empty. Approve, reject, or narrow it, e.g. to subject only.
2. **Approve or decline the paid check above.** On this evidence, 5 more claims reach the verifier with a gold record. Whether the verdicts follow is unmeasured.
3. **Translation (`translate_claims`) was off in T78.** 33 of the 197 queries were untranslated Spanish free text. Translation costs model calls; it is a cost decision, not a code change.
4. **The remaining 29 never-retrieved records are concept and indexing gaps,** e.g. "seed oils" vs linoleic acid and "butter" vs saturated fat. There are two possible fixes:
   - lexicon synonyms, which risk overfitting the tune set (T73 saw this: its v2-only lexicon added nothing on unseen videos);
   - a model-assisted `plan_search` for well-formed but empty searches, which is paid.

   I built neither.
5. **The two below-threshold drops** (v114 c1, v122 c3) are lexicon rigidity: "salt substitutes … cardiovascular health" and "lipid levels". Not built, for the same overfitting reason.

## Files

- `funnel.json`: per gold PMID stage, per claim query classes, rerank replay, live depth ranks (`scripts/t81_funnel.py --live`).
- `recall.json`: per configuration and input, the summary and every claim's queries, retrieved, kept and kept titles, plus requests (`scripts/t81_recall.py`).
- Registry: `evals/registry/T81-*.json` (13 records, split tune, live noted, screen-only claims excluded).
