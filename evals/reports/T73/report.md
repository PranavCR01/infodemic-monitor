# T73: retrieval v2, tiered evidence and PICO question queries (`RETRIEVAL_V2`, off)

> **Development numbers on the TUNE split, not product accuracy.** I made no model calls ($0). I did not read the test split (`scripts/t73_gold_recall.py` drops test rows unread).

**PubMed was live.** The NCBI E-utilities (esearch and efetch) were reached from the build environment on 2026-11-29, through a file cache, so every configuration saw the same PubMed response for the same query. The raw responses are not committed. `results.json` has, per claim, the queries, the gold PMIDs retrieved and kept, and the kept titles. The unit tests use recorded fixtures (`backend/app/tests/fixtures/pubmed_t73`, real responses for v95 c7).

**Fact checks were never called live.** Tier 0 (Google Fact Check Tools) is tested only on a hand-written response in the API's format (`fixtures/fact_check_t73`). The host is not allowed from this environment (proxy 403).

## What is measured

For every claim, the graph's own retrieval nodes (`plan_retrieval` → `retrieve_evidence` → `rerank_evidence`) run round after round. A further round runs only when the graph would search again without a critic, that is, when a claim's search came back empty.

Two counts per claim:
- **retrieved**: any gold-cited PMID in the claim's retrieved pool;
- **kept**: any gold-cited PMID among the at most 10 records passed to the verifier.

**Context** is gold-derived only. It is the golden video's `topic` after its last "/" (with any parentheses removed), given as the claim's T70 `subject`. For example, "medicines / semaglutide (Ozempic) self-medication" gives "semaglutide self-medication". I never used a claim's notes or cited evidence. Context is used only where T70's switch is on (`*_ctx` configurations).

**Claim sets:**
- **gold**: 74 tune claims whose gold verdict is SUPPORTED or CONTRADICTED and that cite at least one PMID (116 gold PMIDs), using the gold claim text.
  - **(i) t72**: the 18 T72/T66 videos (40 claims).
  - **(ii) other_tune**: the other tune videos (34 claims).
- **t72_system**: T72's 26 decisive central claims that the system left INSUFFICIENT, using the system claim text from the T66 stored states. T72's baseline was 3/26 with any gold record *retrieved*, in T66's own run on older PubMed results. Today's v1 re-run gives 2/26.

## Results (claims with any gold record retrieved / kept)

| config | gold (i) t72, 40 | gold (ii) other tune, 34 | gold all, 74 | gold PMIDs kept (of 116) | t72_system, 26 |
|---|---|---|---|---|---|
| v1 (shipped) | 4 / 4 | 7 / 6 | 11 / 10 | 10 | 2 / 2 |
| v1 + T70 context | 4 / 4 | 7 / 6 | 11 / 10 | 10 | 2 / 2 |
| v2, no context | 15 / 12 | 10 / 8 | 25 / 20 | 23 | 5 / 5 |
| **v2 + context** | **24 / 21** | **11 / 9** | **35 / 30** | **35** | **9 / 8** |
| v2 + context, v1 lexicon | 18 / 15 | 11 / 9 | 29 / 24 | 27 | 6 / 5 |

**No claim loses a gold record v1 kept** (v2 + context vs v1, gold set).

**Generalisation, said plainly:**
- On the 18 videos v2 was designed from, the gain is large: 4 → 21 of 40 claims.
- On the other tune videos it is small: 6 → 9 of 34 claims kept.
- The v2-only lexicon entries were grown from (i) and add nothing on (ii). Without them, (ii) is the same 9/34 and (i) falls to 15/40.

**How "unseen" (ii) is.** (ii) was unseen for the first measurement: (i) 4 → 21, (ii) 6 → 7 kept.

I then looked at (ii)'s misses and made three generic changes. Each one fixed a failure or a regression, and none adds lexicon:
- A claim naming two interventions and no outcome is searched with both, as v1 does. Before this, v135 c6 had lost a record v1 kept.
- A claim whose concepts all come from context is scored on its own remaining words (v22 c1).
- That second rule is skipped when the claim frames itself. Without this, v88 c2 and c3 had regressed.

After these changes (ii) is 9/34. So (ii) is no longer fully unseen.

Most of (ii)'s misses have no searchable concept, for example:
- "Que no se digiere";
- "El Cancer es un hongo";
- untranslated Spanish fragments.

The measurement runs no translator, because a translator is a model.

## Topic drift (cause vs treatment)

T72 v95 c7 reads "The most common environmental risk factor for these types of tumors is ionizing radiation".

**v1 kept:**
- Editorial: Ionizing radiation reprograms tumor immune microenvironment...
- Redox signaling in cancer biology
- Emergence of miR-34a in radiation therapy
- ...

No gold record was kept.

**v2 + context keeps:**
- dental X-ray / meningioma meta-analyses;
- **22952197**, "Ionizing radiation and the risk of brain and central nervous system tumors: a systematic review" (gold);
- early-life radiation and cancer risk meta-analyses;
- ...

Two things change this result:
- the video's subject narrows "tumors" to Brain Neoplasms;
- the Tier 1 filter.

The drift check then demotes the remaining radiotherapy and mechanism papers.

**Drift papers kept across the causal claims** (17 in the gold set) went from 33 to 2. This count uses the same wording rule the reranker applies (`rerank.drift_factor`). It shows that the rule is applied. It does not show independently that those papers were off topic.

**Remaining drift case:** "Radiation chronotherapy-clinical impact of treatment time-of-day: a systematic review" is still kept for v95 c7. Its abstract has risk wording, so the check lets it through.

## Per-claim results

v1 vs v2 + context, shown as retrieved/kept gold PMIDs. The gold set is in `results.json` (`configs.<name>.gold.claims`).

**t72_system** (system claim text):

| claim | gold PMIDs | v1 | v2 + ctx | text |
|---|---|---|---|---|
| v23 c2 (gold c2) | 1 | 0/0 | 0/0 | The COVID vaccine introduction has had a catastrophic negative effect. |
| v23 c6 (gold c3) | 2 | 0/0 | 1/1 | you can reverse autism through diet |
| v39 c1 (gold c1) | 2 | 0/0 | 0/0 | seed oils are unhealthy, leads to inflammation, heart disease, obesity |
| v39 c2 (gold c1) | 2 | 0/0 | 0/0 | if you eat seed oils it leads to inflammation |
| v69 c1 (gold c1) | 2 | 0/0 | 2/2 | Alcohol is a group one carcinogen, same category as tobacco and asbest |
| v69 c5 (gold c3) | 3 | 0/0 | 0/0 | Excess body fat is second only to smoking as a modifiable cause of can |
| v69 c6 (gold c3) | 3 | 0/0 | 0/0 | [Excess body fat] is linked to 13 of them |
| v69 c13 (gold c5) | 2 | 0/0 | 0/0 | fiber feeds the bacteria that produce something called butyrate |
| v69 c14 (gold c5) | 2 | 0/0 | 0/0 | [butyrate] is what the cells lining your colon run on |
| v69 c16 (gold c6) | 3 | 0/0 | 3/3 | gotta cut out the processed meat, the bacon, the hot dogs, the deli me |
| v69 c18 (gold c7) | 2 | 0/0 | 0/0 | they'll take out a polyp before it even moves into the next state |
| v71 c5 (gold c2) | 1 | 0/0 | 0/0 | Now your arteries are exposed to all these chemicals and it's going to |
| v71 c11 (gold c4) | 1 | 0/0 | 0/0 | There's something called the broken heart syndrome, where someone has  |
| v78 c2 (gold c1) | 3 | 0/0 | 0/0 | Dr. Fauci knew it |
| v78 c5 (gold c2) | 1 | 0/0 | 0/0 | 81 to 82% of women who got the vaccine in the first trimester experien |
| v87 c3 (gold c1) | 1 | 0/0 | 0/0 | babies' brains, the blood brain barrier is not fully formed until six  |
| v95 c4 (gold c2) | 1 | 0/0 | 0/0 | The most common types of benign brain tumors include meningiomas, whic |
| v95 c7 (gold c3) | 2 | 0/0 | 1/1 | The most common environmental risk factor for these types of tumors is |
| v109 c1 (gold c1) | 2 | 0/0 | 2/1 | Es un medicamento que trata diabetes tipo 2 |
| v109 c5 (gold c5) | 2 | 0/0 | 1/0 | si no está llevado de la mano con un médico especialista, puede llegar |
| v109 c7 (gold c8) | 1 | 0/0 | 0/0 | [Ozempic] puedes desarrollar diabetes tipo 2 |
| v109 c8 (gold c9) | 2 | 2/1 | 2/1 | [Ozempic] derrames cerebrales entre otras tragedias que te pueden lleg |
| v109 c11 (gold c11) | 1 | 0/0 | 1/1 | obviamente vas a regresar a tu peso en el que estabas |
| v122 c2 (gold c2) | 1 | 0/0 | 0/0 | Está demostrado que interfieren con la creación de COQ10, que necesita |
| v122 c7 (gold c6) | 1 | 0/0 | 0/0 | El tratamiento con estatinas se asocio con un 46 % mas de riesgo de la |
| v122 c9 (gold c8) | 1 | 1/1 | 1/1 | Tambien bloquean la coenzima q10, siendo esta la que disminuye el ries |
**gold** (gold claim text):

| group | claim | gold verdict | gold PMIDs | v1 | v2 + ctx | text |
|---|---|---|---|---|---|---|
| other_tune | v100 c1 | SUPP | 1 | 1/0 | 1/0 | Logran revertir la diabetes tipo 1 ... mediante reprogramacion celular |
| t72 | v109 c1 | SUPP | 2 | 0/0 | 2/1 | Es un medicamento que trata diabetes tipo 2 |
| t72 | v109 c2 | SUPP | 2 | 0/0 | 2/1 | reduce el riesgo de un derrame cerebral |
| t72 | v109 c3 | SUPP | 2 | 0/0 | 2/2 | reduce los riesgos de ataques cardíacos |
| t72 | v109 c4 | SUPP | 1 | 0/0 | 1/1 | reduce los riesgos de la muerte causada por diabetes tipo 2 |
| t72 | v109 c5 | SUPP | 2 | 0/0 | 1/0 | si no está llevado de la mano con un médico especialista, puede llegar |
| t72 | v109 c6 | CONT | 2 | 0/0 | 1/1 | [puede llegar a darte] pancreatitis |
| t72 | v109 c7 | CONT | 2 | 0/0 | 1/1 | [puede llegar a darte] convulsiones |
| t72 | v109 c8 | CONT | 1 | 0/0 | 0/0 | puedes desarrollar diabetes tipo 2 |
| t72 | v109 c9 | CONT | 2 | 0/0 | 2/1 | derrames cerebrales entre otras tragedias que te pueden llegar a pasar |
| t72 | v109 c11 | SUPP | 1 | 0/0 | 1/1 | obviamente vas a regresar a tu peso en el que estabas |
| other_tune | v110 c1 | SUPP | 2 | 0/0 | 0/0 | Sabías que puedes cambiar el color de tus ojos? |
| other_tune | v111 c2 | CONT | 1 | 0/0 | 0/0 | Que no se digiere |
| other_tune | v111 c5 | CONT | 2 | 0/0 | 0/0 | hay gente que piensa que la legumbre es sana, pero no lo es |
| t72 | v114 c1 | CONT | 1 | 0/0 | 1/1 | Eliminar toda la sal sube la presión arterial |
| t72 | v114 c5 | SUPP | 1 | 0/0 | 0/0 | sin embargo el azúcar sí [puede fabricar el cuerpo] |
| other_tune | v119 c4 | CONT | 2 | 0/0 | 0/0 | El Cancer es un hongo |
| other_tune | v121 c2 | SUPP | 3 | 0/0 | 0/0 | Aún cosas naturales pueden irritar la mucosa vaginal |
| other_tune | v121 c3 | SUPP | 2 | 0/0 | 0/0 | No todo lo que pica en los genitales son … |
| t72 | v122 c1 | CONT | 1 | 0/0 | 1/1 | los medicamentos para el colesterol, los que llaman las famosas estati |
| t72 | v122 c2 | SUPP | 1 | 0/0 | 0/0 | Está demostrado que interfieren con la creación de COQ10, que necesita |
| t72 | v122 c3 | CONT | 2 | 0/0 | 1/0 | La única forma de bajar el colesterol es bajar los carbohidratos refin |
| t72 | v122 c4 | CONT | 1 | 1/1 | 1/1 | [las estatinas] trae demencia |
| t72 | v122 c5 | SUPP | 1 | 0/0 | 1/1 | Las estatinas pueden causar una infinidad de síntomas musculares, dolo |
| t72 | v122 c6 | SUPP | 1 | 0/0 | 0/0 | El tratamiento con estatinas se asoció con un 46% más de riesgo de la  |
| t72 | v122 c8 | SUPP | 1 | 1/1 | 1/1 | la coenzima q10 ... disminuye el riesgo de muerte en pacientes con ins |
| other_tune | v131 c1 | CONT | 1 | 0/0 | 1/1 | [Sugar in a baby's brain] is called ADHD |
| other_tune | v131 c4 | SUPP | 1 | 1/1 | 1/1 | Sugar in your teeth is called cavities |
| other_tune | v131 c7 | SUPP | 1 | 0/0 | 0/0 | Sugar in your blood is called diabetes |
| other_tune | v135 c1 | SUPP | 1 | 0/0 | 0/0 | it looks like most of them are quite low, but a few might have about 2 |
| other_tune | v135 c3 | SUPP | 1 | 0/0 | 0/0 | Yes, it is a known carcinogen and there's no safe level, but that does |
| other_tune | v135 c5 | SUPP | 1 | 0/0 | 0/0 | Benzoyl peroxide has been used for acne for 60 years and there's no re |
| other_tune | v135 c6 | SUPP | 1 | 1/1 | 1/1 | this study didn't find higher benzene levels in people who use sunscre |
| other_tune | v141 c3 | SUPP | 1 | 0/0 | 0/0 | la crème médicament imiquimode. Efficace |
| other_tune | v177 c1 | SUPP | 2 | 0/0 | 0/0 | [schizophrenia] literally is hearing voices and seeing things |
| other_tune | v177 c2 | CONT | 3 | 0/0 | 0/0 | And multiple personality. Yes, and multiple |
| other_tune | v177 c4 | SUPP | 1 | 0/0 | 0/0 | There's no like brain scan |
| other_tune | v21 c1 | SUPP | 1 | 0/0 | 0/0 | You'll reduce abdominal fat. Studies show that almonds can help you lo |
| other_tune | v21 c2 | CONT | 1 | 0/0 | 0/0 | Almonds are rich in unsaturated fats that promote good cholesterol |
| other_tune | v22 c1 | SUPP | 2 | 0/0 | 1/1 | You're going to be consuming the best quality protein. Your muscles, y |
| other_tune | v22 c3 | SUPP | 2 | 1/1 | 1/1 | Eggs are also high in something called choline, which is really good t |
| other_tune | v22 c5 | SUPP | 2 | 1/1 | 2/1 | Even though eggs are high in cholesterol, you're going to find that yo |
| t72 | v23 c2 | CONT | 1 | 0/0 | 0/0 | The COVID vaccine introduction has had a catastrophic negative effect |
| t72 | v23 c3 | CONT | 2 | 0/0 | 1/1 | you can reverse autism through diet |
| other_tune | v24 c2 | SUPP | 1 | 1/1 | 1/1 | when research actually studied this further and looked at glyphosate i |
| other_tune | v27 c2 | SUPP | 1 | 0/0 | 0/0 | Cancer also loves an acid environment |
| other_tune | v27 c3 | CONT | 1 | 0/0 | 0/0 | what is the most acid substance you can put into your body? Refined su |
| other_tune | v27 c4 | CONT | 2 | 0/0 | 0/0 | Cancer is not happy when you create an alkaline environment in the ... |
| t72 | v39 c1 | CONT | 2 | 0/0 | 0/0 | seed oils are unhealthy, leads to inflammation, heart disease, obesity |
| t72 | v39 c5 | CONT | 2 | 0/0 | 2/2 | that vegetables are bad for you |
| other_tune | v51 c1 | SUPP | 1 | 0/0 | 0/0 | smoking marijuana regularly increases your risk of coronary disease an |
| t72 | v69 c1 | SUPP | 2 | 0/0 | 1/0 | Alcohol is a group one carcinogen, same category as tobacco and asbest |
| t72 | v69 c2 | SUPP | 2 | 0/0 | 2/2 | There's no amount [of alcohol] that's been shown to be protective. Les |
| t72 | v69 c3 | SUPP | 3 | 0/0 | 0/0 | Excess body fat is second only to smoking as a modifiable cause of can |
| t72 | v69 c5 | SUPP | 2 | 0/0 | 0/0 | fiber feeds the bacteria that produce something called butyrate, which |
| t72 | v69 c6 | SUPP | 3 | 0/0 | 3/3 | gotta cut out the processed meat, the bacon, the hot dogs, the deli me |
| t72 | v69 c7 | SUPP | 2 | 0/0 | 0/0 | a colonoscopy ... is one of the only tests in medicine that doesn't ju |
| t72 | v71 c2 | SUPP | 1 | 0/0 | 0/0 | Number one, and people know this, is the inhalation of smoke from ciga |
| t72 | v71 c3 | SUPP | 2 | 0/0 | 0/0 | Birth control pills or hormone replacement therapy is another thing th |
| t72 | v71 c4 | SUPP | 1 | 0/0 | 0/0 | there's something called the broken heart syndrome, where someone has  |
| t72 | v78 c1 | CONT | 3 | 0/0 | 0/0 | the vaccine and the booster was linked to miscarriages in pregnant wom |
| t72 | v78 c2 | CONT | 1 | 0/0 | 0/0 | 81 to 82% of women who got the vaccine in the first trimester experien |
| other_tune | v79 c1 | CONT | 2 | 0/0 | 1/1 | at year one, you should have five separate visits for vaccines rather  |
| other_tune | v79 c2 | SUPP | 2 | 0/0 | 1/0 | The combination MMR vaccine has been shown to be safe. There is no evi |
| other_tune | v79 c3 | SUPP | 2 | 1/1 | 1/1 | there has been no evidence that any of the childhood vaccinations caus |
| other_tune | v86 c2 | CONT | 2 | 0/0 | 0/0 | in the 1980s, the gay men were taking these party drugs called poppers |
| other_tune | v86 c3 | SUPP | 1 | 0/0 | 0/0 | this had to come from a monkey in Africa that one person slept with, h |
| other_tune | v86 c4 | CONT | 1 | 0/0 | 0/0 | if you start taking these medications, what does this do to your immun |
| t72 | v87 c1 | CONT | 1 | 0/0 | 0/0 | babies' brains, the blood brain barrier is not fully formed until six  |
| t72 | v87 c3 | CONT | 2 | 0/0 | 1/1 | Some people believe that fluoride is good for your teeth if you put in |
| t72 | v88 c2 | CONT | 2 | 1/1 | 1/1 | Si las relaciones ocurren muy cerca al día de la ovulación, pues hay m |
| t72 | v88 c3 | CONT | 1 | 1/1 | 1/1 | si las relaciones ocurren 3 días antes de la ovulación, la probabilida |
| t72 | v95 c2 | SUPP | 1 | 0/0 | 0/0 | The most common types of benign brain tumors include meningiomas ... p |
| t72 | v95 c3 | SUPP | 2 | 0/0 | 1/1 | The most common environmental risk factor for these types of tumors is |
## (c) Abstracts by EFetch

On the T66 stored states, the reranker kept 78 title-only PubMed records (57 distinct PMIDs). A live EFetch of all 57 returned no abstract for any of them: they are editorials, letters and comments with no abstract in PubMed. The step is built and tested (PMID, and DOI → PMID with a DOI match check). Its value on real data is limited to DOI-only `journal_doi` records and records that reached the state without an abstract.

## Cost of v2 in PubMed calls (no money)

**v1** runs about 2 requests (esearch and efetch) per claim on its first round.

**v2** runs up to 4 esearch and 4 efetch requests on the first round, plus one efetch to fill abstracts when a kept record has none. That is about 4 times the requests. At NCBI's keyless 3 requests a second (2.5 used), it takes about 3.5 s per claim. An `NCBI_API_KEY` (10 a second) is recommended before turning v2 on.

## Caveats

- **The gold citations are a sample.** Gold cites 1 to 3 records per claim. A kept pool without them may still hold adequate evidence, so this is a lower bound on useful recall.
- **The gold-derived context is thinner than T70's.** It gives a topic subject only: no population, exposure or outcome.
- **No critic rounds.** A critic's RETRIEVE_MORE could add rounds in a live run.
- **PubMed changes over time.** The v1 re-run gives 2/26 on t72_system where T66's own run gave 3/26.
- **Small sample.** n = 74 claims (40 + 34), with gold that is mostly model-labelled.
