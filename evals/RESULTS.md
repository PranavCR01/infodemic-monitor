# WHO Infodemic Monitor: evaluation and test results

Compiled 2026-11-29 on `langgraph-build` at 28eca55. Every number below is quoted as its report
states it, with the report path. Paths are relative to this file (`evals/`) unless they start with
`backend/`, `research/`, `automation/` or `context/`, which are relative to the repository root.
The production observations in section 4.12 come from the project coordinator and are not in the
repository.

## 1. Top summary

- **One live end-to-end run exists: T66.** 18 of the 48 in-scope tune videos finished before the
  $25 cap. Video-label accuracy was 0.389 (7/18), 95% CI [0.167, 0.611]. Replaying the same stored
  runs with the rule shipped in T67 (change 1, switched on by the lead at merge) gives 11/18. Every
  later label-rule result (T69, T70, T74, T75) is an offline replay of those same 18 videos.
- **The held-out test split has never been evaluated.** Every number here is from the tune split or
  from synthetic fixtures. Gold labels are model-drafted and mostly not yet reviewed by a person.
- **Confidence is low.** Samples are small (18 videos end to end), several gates used hand-written
  model replies, and the label rules after T67 were designed on the videos they are scored on.
- **Main known error sources (T72, offline).** Central claims get the wrong verdict, mostly
  INSUFFICIENT_EVIDENCE: for 23 of 26 such claims none of gold's cited records was retrieved (by
  ID, an upper bound). The system's INSUFFICIENT_EVIDENCE share is 0.67, against 0.33 in gold.
- **Component status:**
  - extraction: extract_v3 live, strict F1 0.528 on tune (T61); over-extracts.
  - stance: stance_v1 live; stance_v2 showed no difference (T61).
  - retrieval: rules plus find_study live; retrieval v2 built, switched off (T73).
  - reranker: lexical, kept over MedCPT (T60).
  - verifier: Opus with verify_v3 live; verify_v5 built, off, never run on a real model (T74).
  - critic: GPT-4o live; the model critic has never been measured.
  - judge: label_policy v1 live; v2 built, untested on unseen videos (T75).
  - vision OCR: off (`OCR_PROVIDER=none`), model choice not measured (T68g blocked).

## 2. Read me first

- **Tune numbers are development numbers, not product accuracy.** The tune split was used to choose
  models and prompts and to design label rules. Scores on it overstate what the system would do on
  new videos.
- **The test split was never evaluated end to end.** T14 (graph vs single-call baseline on held-out
  data) is blocked, waiting for the human-reviewed golden set. T76 (a paid run on a 50-video test
  sample) is queued as `todo` and needs the lead's approval (`automation/BUILD_QUEUE.md`).
- **Gold is model-drafted.** All 181 videos in `research/claim-level/dataset/videos.csv` have
  annotator `labelling_pipeline_v1`. Their `review_status` is 165 `pending`, 9 `verified` and 7
  `corrected`. On the 55 tune videos it is 45 pending, 5 corrected and 5 verified. T72 notes that
  12 of the 18 T66 videos are pending and that 3 of them (v11, v65, v109) have arguable gold.
- **Many gates used hand-written model replies.** These are marked **synthetic** in the table and
  the text. They show what the code does with a given reply. They do not show what a model will
  reply. This applies to T04–T07, T68, T70, T74 and T75, and to the "upper" bounds of T69/T70.
- **Sample sizes are small.** End to end: 18 videos, so one video is about 6 points. Stance
  macro-F1 rests on 16 REFUTES, 3 QUOTES and 1 UNCLEAR gold claims (T61). The reranker set has 9
  claims with a strictly relevant record (T60). Few experiments report confidence intervals.
- **Replays reuse stored states.** T67–T75 re-apply code to T66's stored pipeline states, which
  came from code at 3372ef3. They do not re-run extraction, retrieval or verification.
- **Gold versions changed between experiments.** T38 used golden commit 0fbc68a; T43/T45 used
  948b1c2; T61 and later used 92a731e. T38 and T61 numbers are therefore not comparable (T61
  README says so).

## 3. All experiments, in date order

Data: split and n. Mode: **live** = real model or API calls; **replay** = code re-run on stored or
golden inputs, no model calls; **synthetic** = hand-written inputs or model replies. Cost is what
the report states as spent.

| task | date | question | data (split, n) | mode | key result | cost | main caveat | report |
|---|---|---|---|---|---|---|---|---|
| T04 | 2026-11-22 | Does the stance node and its harness work? | Unit set, 27 examples (not golden) | synthetic | Keyword heuristic floor: macro-F1 0.58, debunk recall 0.78. LLM not run. | $0 | One labeller; examples written by the build agent | `context/MULTI_AGENT.md` §7c; `backend/app/tests/fixtures/stance/RESULTS.md` |
| T05 | 2026-11-22 | Does the lexical reranker beat PubMed order? | 12 invented claims × 10 invented papers | synthetic | P@5 strict 0.383 → 0.533; nDCG@10 0.686 → 0.896; recall@10 1.000 → 0.917 | $0 | Papers and labels written by the reranker's author; "not much" trust (report) | `context/MULTI_AGENT.md` §7f; `registry/T05-*.json` |
| T06 | 2026-11-22 | Does the verify node and its harness work? | 20 claims, synthetic abstracts | synthetic | Heuristic floor: accuracy 0.85, macro-F1 0.87 | $0 | Score "inflated by construction" (fixture README) | `context/MULTI_AGENT.md` §7g; `backend/app/tests/fixtures/verify/RESULTS.md` |
| T07 | 2026-11-22 | Does the code-only critic catch planted errors? | 16 claims (8 planted errors) | synthetic | Defect detection 0.50 (4/8); unnecessary retry 0.00 | $0 | LLM critic never run | `context/MULTI_AGENT.md` §7i; `registry/T07-*.json` |
| T18 | 2026-11-22 | Does the real-model graph run, and what does it cost? | 10 golden transcripts (split not stated), speech only | live | Graph median $0.41 / 76 s per video; baseline $0.0026 / 1.5 s; 7 integration bugs fixed | $6.66 (cap $15) | No accuracy numbers by design | `context/MULTI_AGENT.md` §7o |
| T24 | 2026-11-23 | Does the backend judge match the golden set's own judge? | Whole golden set @ 45244b0, 82 videos (both splits) | replay | Labels 82/82; deciding claims 66/66; review reasons exact 48/66 (0.7273) | $0 | Same inputs on both sides; checks code, not accuracy | `context/MULTI_AGENT.md` §7s; `registry/T24-*.json` |
| T25 | 2026-11-23 | Do more evidence sources resolve "source says false, evidence silent" videos? | 39 videos, 60 INSUFFICIENT claims (split not stated) | live search, hand-judged | 0/60 claims and 0/39 videos change | $0 | Verdicts judged by hand under §7 | `reports/T25_extra_sources.md` |
| T38 | 2026-11-24 | Which model per step? | Tune, golden 0fbc68a: 48 extraction items, 174 stance/verify claims | live | Winners: extract sonnet 0.4193; stance sonnet 0.6436; verify opus 0.6759. OpenAI won no step. | $14.00 (cap $40) | No CIs; prompts tuned on Claude; OpenAI models barely reasoned | `reports/T38_routing/combined/report.md` |
| T43 | 2026-11-24 | Why are T38 scores what they are? | Tune; 26 blind-sample videos for the ceiling | replay | Second-labeller ceiling: strict F1 0.680 (0.586–0.761), meaning F1 0.787 (0.708–0.856). Found the Devanagari tokeniser bug. | $0 | T38 kept no per-item outputs, so most planned analysis was impossible | `reports/T43_error_analysis.md` |
| T45 | 2026-11-25 | Unicode fix; new prompt candidates | Tune, 187 claims @ 948b1c2 | replay (dry run) | Claims failing self-grounding 4 → 0; paid re-run estimate $5.31 / $16.42 upper | $0 | Estimate only | `reports/T45/README.md` |
| T49 | 2026-11-26 | Does the unproven guard keep the tune "unproven" videos? | Tune, 5 videos, T38 frozen evidence | replay | 0/5 keep MISINFO (unproven) in both evidence modes | $0 | Frozen searches were broken (empty or off-topic) | `reports/T49/report.md` |
| T50 | 2026-11-26 | Does the search rewrite find on-topic records? | Tune, 187 claims; vitamin K job, 13 claims | live PubMed, no model | Lenient (intervention) 27.8% → 60.4%; lenient (claim) 40.1% → 79.7%; strict 3.4% → 13.6%. T49 replay 4/5. Vitamin K 8/8. | $0 | On-topic check partly circular; lexicon grown from tune claims | `reports/T50/recall.md`, `reports/T50/README.md` |
| T53 (T50 paid run) | 2026-11-26 | What do the model helpers add? | Tune, 187 claims; vitamin K c2–c5 | live | Helpers on: lenient (claim) 83.4%, (intervention) 63.6%, strict 15.3%. JAMA paper kept for 2 of 4 claims. | $1.1324 (cap $5.00) | Live PubMed not frozen between runs | `reports/T50/paid_run.md` |
| T60 | 2026-11-26 | Lexical reranker or MedCPT? | Tune, 30 claims × up to 20 records (599 records) | replay (local model) | MedCPT − lexical strict recall −0.385 [−0.719, −0.067]; MedCPT 12.9 s (1 vCPU) / 6.7 s (2 vCPU) per claim | $0 | Labels by one AI labeller; only 9 claims have a strictly relevant record | `reports/T60/README.md` |
| T61 | 2026-11-26 | Do extract_v3 and stance_v2 beat the live prompts? | Tune @ 92a731e: 187 claims, 48 videos | live | Stance v2 − v1 macro-F1 −0.090 [−0.270, +0.027]. Extract v3 − v2 strict F1 +0.091 [+0.040, +0.155]; meaning F1 +0.041 [−0.001, +0.092]. No-OCR comparison incomplete. | $6.8442 token-priced ($7.9680 booked; cap $10) | One run per candidate; provider ran out of credit in run 3 | `reports/T61/README.md` |
| T64 | 2026-11-26 | Do the unproven-label fixes change tune labels? | Tune, 55 videos (frozen and live evidence); prod job d2bf4179 | replay | 0 of 55 tune labels change; d2bf4179 MISINFO → NO_MISINFO | $0 | Golden claims carry no categories, so (f) barely fires | `reports/T64/report.md` |
| T66 | 2026-11-26 | End-to-end label accuracy and error causes | Tune, 18 of 48 in-scope videos | live | Accuracy 0.389 [0.167, 0.611]; macro-F1 0.399 [0.134, 0.624]; review agreement 0.61 [0.39, 0.83], κ 0.14 | $22.91 (cap $25) | Partial run, n = 18; no baseline comparison | `reports/T66/README.md` |
| T67 | 2026-11-26 | Three label rules: critic budget, thin contradiction, analysis incomplete | A: T66's 18 stored states; B: 48 golden tune videos | replay | A: T64 only 7/18, +change 1 11/18, +change 2 7/18, both 10/18. B: 43/48, 43/48, 41/48, 41/48. | $0 | B uses golden verdicts; small n | `reports/T67/report.md` |
| T68 | 2026-11-28 | Does on-screen text routing send the right text to extraction? | Tune, 2 videos (v36, v135) | synthetic (mocked vision replies) | v36 screen-only input recall 12/12 (9/12 if the infographic is read as a document); v135 screen characters 4,292 → 238 | $0 | Kinds assigned by hand; no model ran | `reports/T68/README.md` |
| T69 | 2026-11-28 | Can a context-mismatched contradiction be stopped from deciding? | A: 18 stored states; B: 48 golden tune videos | replay; upper bound synthetic | A 11/18 off, on and upper; B 43/48 off and on, 42/48 upper (v119) | $0 | Stored verdicts predate the new field, so "on" cannot fire | `reports/T69/report.md` |
| T70 | 2026-11-28 | Does claim context fix v135? | 3 prod v135 jobs; vitamin K fixtures; A 18; B 48 | replay + synthetic replies | v135 → NO_MISINFO + review on mocked "uses context" replies; A 11/18 and B 43/48 unchanged; upper_soft 8/18, 28/48 | $0 | Model behaviour unmeasured | `reports/T70/report.md` |
| T72 | 2026-11-28 | Why are the 7 remaining labels wrong? | T66's 18 stored states, config b | replay (analysis) | Counterfactuals: system 11; central claims only 10; gold verdicts 14; gold verdicts + stances 17 (of 18) | $0 | n = 18; lexical matching heuristic | `reports/T72_error_analysis/README.md` |
| T73 | 2026-11-29 | Does retrieval v2 find the gold-cited studies? | Tune: 74 gold claims (40 on T72's videos, 34 other); 26 T72 system claims | live PubMed, no model | Claims with a gold PMID kept: v1 10/74 → v2 + context 30/74; on other tune videos 6 → 9 of 34 | $0 | Large gain only on the videos v2 was designed from | `reports/T73/report.md` |
| T74 | 2026-11-29 | Does verify_v5 / stance_v3 code calibrate CONTRADICTED and fix stance? | A: 18 stored states; B: 48 golden tune videos | replay + synthetic replies | Code only: 0 of 162 verdicts change, 11/18. With hand-written replies: 12/18. B: 0 gold verdicts overridden. | $0 | Effect depends entirely on unmeasured model answers | `reports/T74/report.md` |
| T75 | 2026-11-29 | Does claim selection plus central aggregation (label_policy v2) help? | A: 18 stored states; B: 30 other golden tune videos | replay + synthetic roles | v1 11/18, v2 12/18; gold-verdict counterfactual 14 → 16; B 26/30 both; selected-claim precision 0.667, recall 0.632 | $0 | Roles hand-written after reading T72's material for the same 18 videos | `reports/T75/report.md` |
| Production demo | 2026-11-28/29 | Live system on three tune videos | v39, v78, v71 (tune) | live (production) | 3/3 labels match gold (see 4.12) | $4.97 | Coordinator data, not in repo; videos are among T66's 18 | coordinator |

Tasks with no evaluation numbers are left out. Also left out: the golden-set relabelling tasks
(T42, T44, T46, T47), which appear in section 4.1.

## 4. Results by area

### 4.1 Golden set and label agreement

**Contents** (`research/claim-level/dataset/videos.csv`, `claims.csv`):

- 181 videos and 550 claims.
- Split: 55 tune and 126 test. In scope: 48 tune and 114 test (T46 row in
  `automation/BUILD_QUEUE.md`).
- Every video has annotator `labelling_pipeline_v1`.
- Review status: 165 pending, 9 verified, 7 corrected.
- Tune video labels: CANNOT_RECOGNIZE 23, MISINFO 18, NO_MISINFO 11, DEBUNKING 3. Test-split
  labels were not read for this document.

**Gold versions used.** 0fbc68a (T38) → dcf77b0 (model-assisted adjudication) → 948b1c2 (A2–A4
rule sweep) → 92a731e (T47 sarcasm rule). Between 0fbc68a and 948b1c2, 21 tune claims changed:
13 added, 2 reworded and 8 verdicts changed, with 0 stance changes (`reports/T43_error_analysis.md`
§2). T47 relabelled 1 tune row (v86 c3, UNCLEAR → REFUTES) and changed no video label
(`research/claim-level/dataset/blind/sarcasm_sweep.md`). The in-repo dataset is byte-identical to
92a731e (`reports/T72_error_analysis/README.md`).

**Blind second pass** (`research/claim-level/dataset/blind/model_relabel_comparison.md`). Two Claude
labelling passes over 41 blind-sample videos, which include test-split videos. The report says:
"Model-model agreement … Not human inter-annotator agreement; errors may be correlated."

| measure | agreement | Cohen's κ |
|---|---|---|
| Claims: first pass 141, second pass 153, matched 124 (88% / 81%) | — | — |
| Stance on matched claims | 98.4% (122/124) | 0.83 |
| Verdict on matched claims | 79.0% (98/124) | 0.71 |
| Video label | 82.9% (34/41) | 0.75 |
| misinfo_basis | 85.4% (35/41) | 0.73 |
| Label + basis | 82.9% (34/41) | 0.77 |
| Video label, both passes in scope (n = 38) | 81.6% (31/38) | 0.73 |
| out_of_scope tag | 90.2% (37/41) | 0.55 |

The same comparison lists 7 video-level disagreements, 27 matched-claim disagreements and 46
claims extracted by one pass only. The claim-extraction F1 between passes is 0.84 over all 41
videos (T43's arithmetic, using the report's matcher plus 8 hand matches).

**Tune-only extraction ceiling** (T43 §3b, 26 tune blind videos, true two-pass agreement against
0fbc68a):

- Strict F1 0.680 (0.586–0.761).
- Meaning-based F1 0.787 (0.708–0.856).
- The strict matcher alone costs a second labeller 0.11 F1 (paired CI 0.06–0.16).

**Other agreement reports.** Both cover more than the tune split, and both are aggregate
comparisons, not inter-annotator agreement:

- Collector folder vs derived label: 24/39 (62%), κ 0.47
  (`research/claim-level/dataset/collector_agreement.md`).
- Source labels vs derived label, M4Health excluded: 24/74 (32%), κ 0.14. This is not blind: the
  labellers had seen the source labels (`research/claim-level/dataset/external_agreement.md`).

**Judge cross-check.** These runs reproduce gold labels from gold inputs, so they check code, not
accuracy:

- T24: 82/82 labels and 66/66 deciding claims; review reasons exact on 48/66.
- T64 at 92a731e: label 162/162, basis 162/162, deciding 162/162, review reasons exact 149/162. The
  golden judge reproduces `videos.csv` 181/181 (`reports/T64/report.md`).

### 4.2 Extraction

**T38** (tune, 48 items, strict claim F1, golden 0fbc68a):

- Sonnet 0.4193.
- Haiku 0.3601.
- gpt-5.6-luna 0.3237.

No CIs; the per-item outputs were not kept.

**T43 diagnosis.** Sonnet's 0.42 is about 62% of what a second labeller reaches under the same
matcher. Two problems were found:

- A tokeniser bug made every Devanagari claim ungrounded. The 4 Hindi gold claims in v167 were
  unreachable.
- extract_v2 did not ask for the golden set's quoting conventions. 62 of 178 tune claims (35%) are
  non-English, 23 use `[brackets]` and 25 use `…`.

T45 fixed the tokeniser: claims failing self-grounding went from 4 to 0.

**T61** (Sonnet, 48 tune videos, 187 gold claims, OCR on, paired bootstrap B = 10,000):

| metric | extract_v2 | extract_v3 | v3 − v2 | 95% CI |
|---|---|---|---|---|
| strict precision | 0.331 | 0.389 | +0.059 | [+0.012, +0.117] |
| strict recall | 0.642 | 0.818 | +0.176 | [+0.104, +0.251] |
| strict F1 | 0.436 | 0.528 | +0.091 | [+0.040, +0.155] |
| meaning precision | 0.413 | 0.433 | +0.019 | [−0.026, +0.067] |
| meaning recall | 0.802 | 0.909 | +0.107 | [+0.041, +0.181] |
| meaning F1 | 0.545 | 0.586 | +0.041 | [−0.001, +0.092] |

- The guardrail dropped 44 v2 claims as ungrounded and 10 v3 claims.
- Both prompts over-extract (precision 0.33–0.43).
- extract_v3 is the live prompt (`backend/config/routing.yaml`).
- The no-OCR comparison is incomplete (extract_v3 failed 34/48 for lack of credit). For extract_v2
  alone, with OCR vs without: strict F1 0.436 vs 0.414 and meaning F1 0.545 vs 0.540. These are two
  runs, not a paired comparison.

**End to end** (T66, extract_v3):

- 162 claims extracted, against 76 in gold, on the 18 videos; median 7.5 per video.
- T72 proxy: precision 84/162 = 0.52, recall 74/76 = 0.97.
- T75 meaning matcher: precision 72/162 = 0.444, recall 0.947.
- T75 selection (≤5 per video, synthetic roles): precision 0.667, recall 0.632.

**Not measured on a model.** extract_v5 (T70 context) and extract_v6 (T75 roles) exist only with
hand-written replies.

### 4.3 Stance

**T38** (174 tune claims, macro-F1, golden 0fbc68a):

- Sonnet 0.6436 (debunk recall 0.800, n = 15 refutes).
- Haiku 0.5230 (0.667).
- gpt-5.6-luna 0.4977 (0.600).

**T61** (187 tune claims @ 92a731e):

- stance_v1 0.546 vs stance_v2 0.456.
- Difference −0.090 [−0.270, +0.027]: no demonstrated difference.
- Per-class recall: ENDORSES (n = 167) 0.988 vs 0.976; REFUTES (n = 16) 0.813 vs 0.875; QUOTES
  (n = 3) 0.333 vs 0.000; UNCLEAR (n = 1) 0 vs 0.
- The gap is "mostly v2 losing the one QUOTES hit". stance_v1 stays live.

**End to end:**

- Stance agreement on matched claims is 0.94 (T72).
- One wrong label is primarily a stance error: v114, read as REFUTES where gold says ENDORSES
  (T66, T72).

**T74.** stance_v3 sees the whole video and adds structured framing fields. On hand-written replies
it turns v114 into ENDORSES, which makes the label correct. Real-model behaviour is unmeasured.

**Unit level** (T04, synthetic, 27 examples): the keyword heuristic scored macro-F1 0.58. No LLM
row was ever recorded.

### 4.4 Retrieval and reranking

**Extra sources** (T25): Cochrane, Europe PMC, ClinicalTrials.gov and the allow-list resolved 0 of
60 INSUFFICIENT claims and 0 of 39 videos.

**Unproven guard on broken searches** (T49): on T38's frozen evidence, 0 of 5 tune "unproven"
videos kept MISINFO (unproven).

**Search rewrite, rules only** (T50, `reports/T50/recall.md`, tune, 187 claims):

| set | lenient, intervention | lenient, claim-concept | strict (golden PMID kept) |
|---|---|---|---|
| all | 52/187 (27.8%) → 113/187 (60.4%) | 75/187 (40.1%) → 149/187 (79.7%) | 4/118 (3.4%) → 16/118 (13.6%) |
| English | 51/128 (39.8%) → 87/128 (68.0%) | 67/128 (52.3%) → 107/128 (83.6%) | 4/84 (4.8%) → 12/84 (14.3%) |
| non-English | 1/59 (1.7%) → 26/59 (44.1%) | 8/59 (13.6%) → 42/59 (71.2%) | 0/34 (0.0%) → 4/34 (11.8%) |

- Golden PMID retrieved at all: 5.9% → 16.1% (`recall.md`). The T50 README says 16.9%.
- T49 replay on the new evidence: 4/5 tune unproven videos regain MISINFO (unproven).
- Vitamin K job: 8/8 expected claims keep a vitamin K paper.
- Caveats from the report:
  - The on-topic check uses the same lexicon the planner searches with, so it is partly circular.
  - The lexicon was grown from tune claims.

**Model helpers** (T53, `reports/T50/paid_run.md`):

- With the helpers on: lenient (claim) 156/187 (83.4%), lenient (intervention) 119 (63.6%),
  strict 18/118 (15.3%).
- Every gain came from find_study. Translation and plan_search changed no outcome.
- find_study fired on 40 claims and verified a record for 9 (22%).
- Vitamin K: the JAMA paper was kept for c2 and c4, not c3 or c5.
- Production decision: find_study and crossref on; search assistant and translator off
  (`backend/config/pipeline.yaml`).

**Retrieval v2** (T73, live PubMed, no model, switch `RETRIEVAL_V2` off). Claims with any gold PMID
retrieved / kept:

| config | T72 videos (40) | other tune (34) | all (74) | gold PMIDs kept (of 116) | T72 system claims (26) |
|---|---|---|---|---|---|
| v1 (shipped) | 4 / 4 | 7 / 6 | 11 / 10 | 10 | 2 / 2 |
| v2, no context | 15 / 12 | 10 / 8 | 25 / 20 | 23 | 5 / 5 |
| v2 + context | 24 / 21 | 11 / 9 | 35 / 30 | 35 | 9 / 8 |
| v2 + context, v1 lexicon | 18 / 15 | 11 / 9 | 29 / 24 | 27 | 6 / 5 |

- No claim loses a gold record that v1 kept.
- The gain is large on the 18 videos v2 was designed from (4 → 21 of 40 kept). It is small on the
  others (6 → 9 of 34), and those were not fully unseen after three generic fixes.
- Drift papers kept across 17 causal claims: 33 → 2.
- v2 makes about 4× the PubMed requests, about 3.5 s per claim without an NCBI key.
- Context in this measurement is derived from gold, not from extract_v5.

**Reranker** (T60, 30 tune claims, 599 records, labelled by one AI assistant):

| scorer | threshold | P@3 lenient | P@10 lenient | recall lenient | recall strict (of 16) | records kept / label 0 |
|---|---|---|---|---|---|---|
| lexical | 0.4 (default) | 0.355 | 0.283 | 0.573 | 0.812 | 209 / 150 |
| MedCPT | 0.5 | 0.417 | 0.350 | 0.544 | 0.562 | 132 / 76 |

- Paired difference, MedCPT − lexical:
  - P@3 +0.028 (−0.083 … +0.148);
  - P@10 +0.025 (−0.035 … +0.097);
  - recall lenient −0.034 (−0.189 … +0.123);
  - recall strict −0.385 (−0.719 … −0.067).
- MedCPT took 12.9 s per claim on 1 vCPU and 6.7 s on 2, with about 1.6 GB peak RSS. Lexical took
  11 ms.
- Decision: keep lexical. The synthetic T05 set (P@5 strict 0.383 → 0.533 over PubMed order) only
  shows the mechanics.

**End to end.** T66 recorded retrieval gaps as 0 primary causes, but the report calls this weak
evidence. T72 later found that for 23 of 26 decisive central claims left INSUFFICIENT, none of
gold's cited records was retrieved (checked by ID, so an upper bound).

### 4.5 Verification

**T38** (174 tune claims, frozen evidence, macro-F1):

- Opus 0.6759.
- Sonnet 0.6073.
- gpt-5.6-terra 0.4919.

Unsupported recall was 1.0 (n = 5) for all three. "Insufficient called contradicted" was 4 for Opus
and Sonnet and 2 for terra. No CIs.

**End to end** (T66, T72):

- Verdict agreement on matched claims is 0.50.
- The system returns INSUFFICIENT_EVIDENCE on 0.67 of claims (0.68 of central claims), against
  0.33 in gold.
- 26 of 42 gold SUPPORTED/CONTRADICTED central claims came out INSUFFICIENT.
- 4 of 8 gold MIXED central claims came out CONTRADICTED.
- 3 of 11 wrong T66 labels are primarily verdict errors (v95, v109, v92).

**verify_v5** (T74, switch `VERIFY_V5` off):

- The code-only post-check changes 0 of 162 stored verdicts. It can only act when the model answers
  the new `evidence_conflict` / `evidence_context` fields.
- With hand-written replies, v11 c2 and v65 c3 become MIXED (matching gold) and v65 c11 becomes
  INSUFFICIENT.
- On golden claims: 0 gold verdicts overridden (18 + 30 videos).

**Unit level** (T06, synthetic): heuristic accuracy 0.85, macro-F1 0.87, "inflated by
construction".

### 4.6 Critic

- **Model critic:** gpt-4o-2024-08-06 with critic_v1 is live. Its accuracy has never been measured.
- **Code-only critic** (T07, synthetic, 16 claims): defect detection 0.50 (4/8) and unnecessary
  retry 0.00. The LLM row "waits for API keys (T14)" and was never filled.
- **Effect seen in T66:**
  - The critic-budget abstention withdrew 43 of 162 verdicts, in 13 of 18 videos.
  - It was the primary cause of 4 of the 11 wrong labels (v71, v122, v78, v87).
  - Applying the rules to the stored verdicts instead gives 11/18.
- **T67 change 1** keeps the verdict and adds the review reason `second_check_disagreed`. It fixes
  those 4 and makes v114 worse. The lead switched it on at merge (log 2026-11-27 01:55 UTC), and
  `routing.KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED = True` on this branch.
- In T66 the critic cost $3.76 on the finished videos (T66 §4). T18 put it at 19% of spend.
- T70 notes that the critic does not see claim context. In production it pushed back on the v135
  skin verdict.

### 4.7 Judge and label rules (offline replays)

A = T66's 18 stored states. B = golden claims of the 48 in-scope tune videos. All entries are $0
replays.

| task | configuration | A (of 18) | B (of 48) | notes |
|---|---|---|---|---|
| T64 | unproven fixes (a, b, c, e, f) | not replayed on A (T67 (a) = T64 only) | 0 of 55 tune labels change (frozen and live evidence) | prod d2bf4179: MISINFO (unproven) → NO_MISINFO |
| T67 | (a) T64 only | 7 | 43 | |
| T67 | (b) + change 1, critic budget (shipped ON) | 11 | 43 | fixes v71, v78, v87, v122; worse: v114 |
| T67 | (c) + change 2, thin contradiction (OFF) | 7 | 41 | fixes v65; worse: v88 (A), v119, v177 (B) |
| T67 | (d) changes 1 + 2 | 10 | 41 | |
| T67 | change 3, analysis_incomplete (ON) | no tune change | no tune change | prod 3d48e75e: NO_MISINFO → CANNOT_RECOGNIZE (10 of 11 claims failed) |
| T69 | context mismatch off / on / upper | 11 / 11 / 11 | 43 / 43 / 42 | upper bound costs v119 |
| T70 | claim context off / on / upper_mismatch / upper_soft | 11 / 11 / 11 / 8 | 43 / 43 / 42 / 28 | upper_soft: every softened video still goes to review |
| T74 | verify_v5 code only / with recorded replies | 11 / 12 | 0 gold overrides | the gain is v114 via stance |
| T75 | label_policy v1 / v2 | 11 / 12 | v1 and v2 both 17/18 + 26/30 = 43/48 | v2 has no label change on the other 30 videos |

**T75 detail** (synthetic roles and replies):

- Counterfactual with gold verdicts on matched claims: v1 14 → v2 16.
- Under v2, v11, v23 and v65 are no longer decided by peripheral claims, but all three are still
  wrong.
- Flipping one role answer at a time changes the v2 label in 14 of 162 claims.
- 3 MISINFO videos are softened (v11, v23, v65); none of them is gold MISINFO.
- With a cap of 5 claims taken in video order, v109 (gold MISINFO) would become NO_MISINFO.
- THIN_CONTRADICTION_RULE is recommended off: it fixes nothing under v2 and makes v88, v119 and v177
  worse.

**T72 counterfactuals** (config b, `reports/T72_error_analysis/README.md`):

| | correct / 18 |
|---|---|
| System (config b) | 11 |
| Only gold-matched (central) claims may decide | 10 (11 with hand-matched pairs) |
| Gold verdicts on matched claims | 14 |
| Both, plus gold stances | 17 |

**Primary causes of T72's 7 wrong labels:**

| cause | videos |
|---|---|
| central claim, wrong verdict | v11, v92, v109 |
| peripheral claim decided | v23, v65 |
| evidence missing | v95 |
| central claim, wrong stance | v114 |

T72 adds that the rules, fed gold inputs, reproduce every gold label.

**Shipped state on this branch.**

- `label_policy: v1`.
- T67 change 1 on, change 2 off, change 3 on.
- CONTEXT_MISMATCH_RULE, CLAIM_CONTEXT, RETRIEVAL_V2, VERIFY_V5, CLAIM_SELECTION and
  CENTRAL_AGGREGATION are all off.
- Each switch-off change was shown byte-identical by fingerprints:
  - T70: 10/10;
  - T74: 12/12;
  - T75: 17/17.

### 4.8 End to end (T66) and the T72 counterfactuals

**T66 setup:**

- Code at 3372ef3.
- Routing: extract sonnet@extract_v3, stance sonnet@stance_v1, verify opus@verify_v3, critic
  gpt-4o@critic_v1, judge sonnet@explain_v2.
- OCR on. The single-call fallback was never used.
- Order: a seeded shuffle of 48 videos. 18 finished; v21 hit the cap mid-video and counts as not
  run; 29 were not started.

| gold \ ours | MISINFO | NO_MISINFO | DEBUNKING | CANNOT_RECOGNIZE | n |
|---|---|---|---|---|---|
| MISINFO | 2 | 2 | 0 | 3 | 7 |
| NO_MISINFO | 0 | 1 | 0 | 2 | 3 |
| DEBUNKING | 1 | 0 | 1 | 0 | 2 |
| CANNOT_RECOGNIZE | 2 | 0 | 1 | 3 | 6 |

- **Overall:** accuracy 0.389 (7/18) [0.167, 0.611]; macro-F1 0.399 [0.134, 0.624].
- **Per-class F1:** MISINFO 0.33 (precision 0.40, recall 0.29), NO_MISINFO 0.33, DEBUNKING 0.50,
  CANNOT_RECOGNIZE 0.43.
- **Review routing:**
  - 17 of 18 videos were sent to review; agreement with gold is 0.61 [0.39, 0.83], κ 0.14.
  - All 11 wrong labels were sent to review.
  - `budget_exhausted` was raised on 105 claims.
- **Primary causes of the 11 wrong labels:**
  - critic-budget abstention, 4;
  - verdict, 3;
  - extra extracted claim, 3 (2 of them ambiguous);
  - stance, 1;
  - retrieval gap, 0 (weak evidence, see 4.4).
- **No baseline comparison.** T18 stored no baseline predictions, and the baseline was not in the
  approved spend.
- **Runner metrics.** The runner's own `run.json` metrics (0.36 / 0.30) are not the result: they
  count not-run videos as CANNOT_RECOGNIZE.

**After T66.** With T67 change 1 (shipped), the same stored states give 11/18 (0.611). T74 and T75
with hand-written replies give 12/18. The T72 and T75 counterfactuals with gold verdicts give 14/18
(v1) and 16/18 (v2). All of these are replays of the same 18 videos that the later rules were
designed on.

### 4.9 On-screen text (OCR)

- **T68** (synthetic: the vision replies are mocked fixtures marked `synthetic: true`, kinds
  assigned by hand). It tests the routing code only.

| video | variant | screen-only recall after (before) | segments to extraction | characters | new-content segments |
|---|---|---|---|---|---|
| v36 | as labelled | 12/12 (12/12) | 7 (9) | 1,439 (2,439) | 5 (7) |
| v36 | infographic read as document | 9/12 (10/12) | 6 (9) | 1,006 (2,459) | 4 (7) |
| v135 | as labelled | 0/0 | 3 (14) | 238 (4,292) | 2 (10) |

- **What T68 shows:**
  - "No new claims" for v135 is not guaranteed: a "Known carcinogen" explainer card still reaches
    extraction.
  - The weak point is the card/document boundary on v36.
- **T68g** (vision model comparison):
  - Approved with a hard cap of $2.00. Estimate $0.52 expected, $1.86 upper bound for 30 frames.
  - Blocked in phase 1 because the tune MP4s are not in the environment. $0 spent.
  - Its GPT-6.x prices are assumptions.
- **Status:**
  - `OCR_PROVIDER` defaults to `"none"` (`backend/app/core/config.py`).
  - The queue log (2026-11-27 05:50 UTC) says vision OCR is "not covered by the T66/T67 gates, so
    keep it off for the demo unless measured".
  - `use_ocr: true` in `backend/config/pipeline.yaml` still feeds OCR text to extraction. T66 used
    the golden set's stored OCR, not vision OCR.
- **OCR's value for extraction** was compared only on extract_v2, in two unpaired runs (T61): strict
  F1 0.436 with OCR vs 0.414 without.

### 4.10 Model routing (T38, including OpenAI)

**Setup** (`reports/T38_routing/combined/report.md`):

- Tune split, golden 0fbc68a.
- Frozen evidence, sha256 `c4ff82bf…d4ca5`, used for both providers.

| step | candidate | score | cost/item | p50 / p95 ms |
|---|---|---|---|---|
| extract (claim F1) | claude-haiku-5-5 | 0.3601 | $0.00124 | 2,678 / 5,503 |
| | **claude-sonnet-5-5** | **0.4193** | $0.02510 | 4,639 / 10,415 |
| | gpt-5.6-luna | 0.3237 | $0.00200 | 7,067 / 17,577 |
| stance (macro-F1) | claude-haiku-5-5 | 0.5230 | $0.00040 | 947 / 1,199 |
| | **claude-sonnet-5-5** | **0.6436** | $0.00805 | 2,042 / 3,951 |
| | gpt-5.6-luna | 0.4977 | $0.00046 | 1,521 / 1,885 |
| verify (macro-F1) | claude-sonnet-5-5 | 0.6073 | $0.01777 | 3,707 / 6,539 |
| | **claude-opus-5-5** | **0.6759** | $0.03441 | 6,113 / 9,556 |
| | gpt-5.6-terra | 0.4919 | $0.00973 | 3,337 / 6,412 |

**Caveats stated by the report:**

- No confidence intervals.
- The OpenAI models barely reasoned: luna on 1 of 174 stance calls and 20 of 50 extraction calls;
  terra on 114 of 135 verify calls. A forced tool choice may suppress reasoning.
- Prompts were developed against Claude.
- 1 run per candidate.

**Other notes:**

- The first OpenAI smoke test failed: all 7 calls returned HTTP 400 because function tools with
  `reasoning_effort` were not supported on `/v1/chat/completions`. The T41 Responses-API client
  fixed it.
- Resulting routing: extract sonnet, stance sonnet, verify opus. This is the live table, with
  extract_v3 since T61. The critic and judge explanation were not part of the experiment.

### 4.11 Cost and latency

| source | what | cost per video | latency per video |
|---|---|---|---|
| T18 (10 transcripts, OCR off) | graph | median $0.41, mean $0.54, max $1.24 | median 76 s, mean 90 s, max 184 s |
| T18 | single-call baseline (gpt-4o) | median $0.0026 | median 1.5 s |
| T66 (18 tune videos) | graph, routing as merged | median $0.76, p90 $2.30, max $3.07 (v71), total $20.43 | median 111 s, p90 311 s, max 411 s (v71) |
| Production demo (coordinator) | 3 videos | $4.97 total ($2.66 for v39 + v78, $2.31 for v71) | not given |

**Cost by step:**

- T66, 18 finished videos:
  - verify (Opus) $13.75, which is 67%;
  - critic $3.76;
  - stance $1.58;
  - extract $0.52;
  - judge $0.16;
  - find_study $0.09, plus $0.57 in web-search fees.
- T18 shares: verify 67%, critic 19%, stance 11%.
- Cost is driven by the number of claims × verify revisions (T66). Model calls per video: median
  34.5.

**Retrieval helpers** (T53):

- $0.0056 per claim on average.
- find_study $0.0258 per call including fees, which are about 86% of helper spend.
- Claim latency median 1.8 s, p90 8.5 s.

**MedCPT** (T60): 6.7–12.9 s per claim on CPU, so it was not adopted.

**Projected:**

- T70 run, about $24.27–$26 (20 videos).
- T74 run, about $28.8 (18 videos).
- T75 selection would cut verify+critic by roughly $11 on the 18 videos, before T74's larger
  prompts. This is arithmetic, not a measurement.

### 4.12 Production observations (from the project coordinator, not in the repository)

These have not been checked against repository files, except where noted.

**Demo runs, 2026-11-28/29** (live system, label_policy v1):

- v39 "nutrition myths" (tune) → DEBUNKING. Correct; gold DEBUNKING.
- v78 "vaccines in pregnancy" (tune) → MISINFO (contradicted). Correct.
- v71 "blood clotting" (tune) → NO_MISINFO. Matches gold, but 13 of 17 claims were
  INSUFFICIENT_EVIDENCE, and the label rests on peripheral SUPPORTED claims.
- Cost $4.97 for the three: $2.66 for the first two, $2.31 for v71.
- Two of the three runs failed the `merge_plausibility` consistency check. T18 had already noted
  that this check flags claims whose segments are 3–6 s apart and that "the gap threshold needs
  tuning on real data" (`context/MULTI_AGENT.md` §7o).
- All three videos are among T66's 18, the set the T67–T75 rules were designed and replayed on.
  These runs are not independent evidence of accuracy.

**v135 (labmuffin benzene, gold NO_MISINFO):**

- Came out MISINFO in production three times: jobs cf2ea579, f85f2daa and 008c97a3.
- Each was decided by "Benzene doesn't get through skin easily", judged against
  occupational-solvent evidence.
- This matches the trigger described in `reports/T70/report.md` (T69 names the first two jobs).
- The fix (T70 CLAIM_CONTEXT, T74 VERIFY_V5) is off and has been shown only on mocked replies.

**Vision OCR in production:**

- The first attempt returned an empty tool reply, an output-token overflow fixed in #153. The queue
  log records #153 as "OCR batching", merged to main at 12589dc.
- After the fix it read 16/16 frames. It added about 7 claims: about 3 useful and 3–4 junk.
- It was switched off on 2026-11-28 02:44 UTC, pending T68.

**Cost per video, "in production (T66 data)":**

- Median $0.76, p90 $2.30; the Opus verifier is about 67% of spend.
- These figures match `reports/T66/README.md` §4. That run was the tune-split evaluation, not
  production jobs.

## 5. What is NOT known yet

- **Real-model behaviour of the new prompts:**
  - verify_v5, stance_v3 and extract_v6, and also extract_v5 and verify_v4. Every gate for them
    (T70, T74, T75) used hand-written replies.
  - In particular, how often the verifier answers `material` conflict or a context mismatch, and
    how often extraction marks a universal claim `specific` (T70's residual softening risk).
  - The proposed paid tune runs (T70 cap $30, T74 cap $35, T75 folded into a phase-2 run) have not
    been approved or run.
- **The effect of label_policy v2 on unseen videos.** v2's 12/18 is on the 18 videos its roles and
  replies were written for. On the other 30 tune videos only golden claims were replayed (26/30,
  no change), and those cannot exercise selection or peripheral claims.
- **Held-out (test-split) accuracy.** It has never been measured. T14 is blocked on the
  human-reviewed golden set, and T76 is queued and unapproved. No paired comparison against the
  single-call baseline exists either: T18 stored no baseline predictions.
- **Sonnet vs Opus with confidence intervals.** T38's verify margin (+0.069 macro-F1) and
  extraction margin (+0.059) have no CIs, because the runner kept no per-item outputs. T43 says the
  extraction margin is comparable to the likely CI half-width (±0.06–0.07). Gold has also changed
  since (21 tune claims). No re-run on the current gold has been done for verify.
- **OCR model choice.** T68g (Haiku/Sonnet/GPT-6.x on 20–30 labelled frames) is blocked on access
  to the videos. Vision OCR's effect on labels has not been measured offline.
- **Also unmeasured:**
  - the model critic's accuracy (T07's LLM row);
  - confidence calibration (T15, waiting on T14);
  - human agreement on the golden set (only model-model agreement exists);
  - MedCPT on translated claim text;
  - Tier 0 fact-check retrieval against the live API (T73 used a hand-written response).

## 6. Spend ledger

Paid evaluation runs, as stated in the reports. "Booked" is SpendGuard's figure, which includes
worst-case reservations for failed calls. "Actual" is provider-billed or token-priced, as the
report gives it.

| run | date | actual | booked | cap | source |
|---|---|---|---|---|---|
| T18 real-model smoke run (10 videos, plus re-runs and probes) | 2026-11-22 | $6.66 | — | $15 | `context/MULTI_AGENT.md` §7o |
| T38 first smoke test (v11; OpenAI calls all HTTP 400) | 2026-11-24 | ~$0.27 | $0.4769 | $1 | `reports/T38_routing/README.md` |
| T38 Claude full run (tune) | 2026-11-24 | $11.8135 | $11.8135 | $25 | `reports/T38_routing/report.md` |
| T38 OpenAI smoke test (v11) | 2026-11-24 | $0.0498 | — | $1 | `reports/T38_routing/openai/README.md` |
| T38 OpenAI full run (tune) | 2026-11-24 | $1.8693 | — | $27.86 | `reports/T38_routing/openai/README.md` |
| *T38 subtotal* | | *$14.00* | *$14.21* | *$40 overall* | `reports/T38_routing/combined/report.md` |
| T53 vitamin K job (T50 paid run 2) | 2026-11-26 | $0.0903 | — | $1.50 | `reports/T50/paid_run.md` |
| T53 tune recall (T50 paid run 3) | 2026-11-26 | $1.0421 | — | $4.85 | `reports/T50/paid_run.md` |
| *T53 subtotal* | | *$1.1324* | | *$5.00 overall* | |
| T61 stance (run 1) | 2026-11-26 | $3.3656 | $3.3656 | $10.00 | `reports/T61/README.md` |
| T61 extract, OCR (run 2) | 2026-11-26 | $2.4613 | $2.4613 | $6.6344 (remaining) | same |
| T61 extract, no OCR (run 3, incomplete) | 2026-11-26 | $1.0172 | $2.1411 | $4.1731 (remaining) | same |
| *T61 subtotal* | | *$6.8442* | *$7.9680* | *$10 overall* | |
| T66 end to end (incl. $1.53 v95 smoke and $2.48 on unfinished v21) | 2026-11-26 | $22.91 | $22.91 | $25 | `reports/T66/README.md`, `reports/T66/spend.json` |
| **Total, repository-recorded evaluation spend** | | **$51.55** | **$52.88** | | sum of the rows above |

The booked total uses the booked figure where one exists, and the actual figure elsewhere.

**Production spend** (coordinator, not an evaluation run, no cap stated): the demo runs of
2026-11-28/29 cost $4.97. With it, the total is $56.52 actual.

**Approved or proposed, $0 spent:**

| run | status | estimate | cap |
|---|---|---|---|
| T68g vision OCR comparison | approved; blocked, no videos | $0.52 expected, $1.86 upper | $2.00 |
| T70 claim-context tune run | proposed | $24.27 (≈ $26 cross-check) | $30 proposed |
| T74 verify_v5/stance_v3 tune run | proposed | ≈ $28.8 | $35 proposed, or +$8 in a combined run |
| T75 extract_v6 | proposed, to fold into phase 2 | < $0.10 extra for extraction | — |
| T76 safety check, 50-video test sample | queued (`todo`) | — | $30 (revised; earlier $35 tune + $150 held-out) |

Free runs ($0, no model calls): T04–T07, T24, T25, T43, T45, T49, T50 (rules only), T60, T64, T67,
T68, T69, T70, T72, T73, T74, T75.

## 7. Numbers that differ between sources

- **T50 old rules-only baseline.** `reports/T50/recall.md` gives lenient 52/187 (27.8%) and 75/187
  (40.1%), with English at 51 and 67. `reports/T50/paid_run.md` gives 51 (27.3%) and 74 (39.6%),
  with English at 50 and 66, for the same commit b52e952. The registry uses the `recall.md` values.
  These are probably two recordings of live PubMed; the reports don't say so.
- **Golden PMID retrieved at all, after T50.** `reports/T50/recall.md` says 19/118 (16.1%);
  `reports/T50/README.md` says 16.9%.
- **Vitamin K expected claims.** `reports/T50/vitamin_k.md` says 8/8 (c1, c3–c7, c9, c12). The T50
  row in `automation/BUILD_QUEUE.md` says "9/9".
- **T50 vitamin K cost estimate.** `reports/T50/cost_estimate.md` gives $0.1248 expected / $0.3933
  upper. The T50 queue row gives $0.17 / $0.52. The tune estimates agree ($0.84 / $2.65).
- **T67 shipped state.** `reports/T67/report.md` says change 1 is switched off. The queue log
  (2026-11-27 01:55 UTC) says #147 merged with change 1 ON per the lead. The code has
  `KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED = True`, and T69/T70/T72/T75 use 11/18 as the
  baseline.
- **T66 cost by step vs T74's "T66 actual".** `reports/T66/README.md` gives verify $13.75, critic
  $3.76, stance $1.58 and extract $0.52 (18 finished videos). `reports/T74/estimate.json` gives
  $15.44, $4.31, $1.73 and $0.55 (19 videos including v21). Same run, different scope.
- **Verifier share of spend.** 67% of model-call spend (`reports/T66/README.md`) vs "63% of T66's
  spend" (`reports/T70/report.md`, which matches Opus's $14.46 of $22.91). Different denominators.
- **Extraction precision on T66 claims.** 84/162 = 0.52 (T72 proxy matcher) vs 72/162 = 0.444
  (T75 meaning matcher). Different matchers.
- **Stance_v1 and extract_v2 scores.** T38 gives 0.6436 and 0.4193; T61 gives 0.546 and 0.436.
  Gold, matcher and prompt changed in between; T61 says they are not comparable.
- **T72 system claims with a gold record retrieved.** 3/26 in T72 (T66's run) vs 2/26 in T73's
  re-run of v1. T73 attributes this to PubMed changing.
- **T41 OpenAI estimate.** $6.81 / $16.49 in the queue log vs $6.82 / $16.50 in
  `reports/T38_routing/openai/full/report.md` (rounding).
- **Coordinator cost figures.** The coordinator describes median $0.76 / p90 $2.30 as production
  cost per video. In the repository these come from the T66 tune-split evaluation run, not
  production jobs.
