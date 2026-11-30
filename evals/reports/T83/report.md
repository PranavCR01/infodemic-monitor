# T83: eval runners mirror production (no OCR, no-audio videos excluded)

**Status: awaiting review.** This was build-only work plus a free offline replay: **0 model calls, $0**. No product pipeline code, verifier, judge, prompt or label policy changed.

## Headline

Taking OCR out of the stored states moves **one label: v114**. It changes under every v1 and v2 configuration of T66's states, and it is the only video that changes correctness: under v2 it was right (MISINFO, decided on an on-screen card) and is now wrong.

- v114's three claims all came only from the screen. Its "speech" is five sung words.
- T82's scope rule keeps v114 in scope, because lyrics are words. So v114 stays in the denominator and counts as a no-OCR miss.
- No other video changes label, in either harness.

| harness, configuration | old: T66's 18, with OCR | new: T66's 18, OCR out (scoped gold) |
|---|---|---|
| T75 v1 on T66's states (shipped `label_policy` v1) | **11/18** | **11/18** |
| T67 config b (T64 guard + change 1) | 11/18 | 11/18 |
| T67 config f (change 3 only) | 7/18 | 7/18 |
| T75 v2 as T75 replayed it (CENTRAL_AGGREGATION on) | 12/18 | **11/18** (v114 lost) |
| v2 as shipped now (CENTRAL_AGGREGATION off, #171) on T66's states | 12/18 | **11/18** (v114 lost) |
| T72 gold verdicts on matched claims, v1 | 14/18 | 14/18 |
| T75 gold verdicts, v2 (aggregation on / off) | 16/18 / 14/18 | 16/18 / 14/18 |
| **T80 R0: v2 as T78 really ran it** | **9/18** | **9/18** |
| **T80 R1: v2, aggregation off** | **10/18** | **10/18** |
| T80 R3: v1 rules on T78's verdicts, post-check undone | 10/18 | 10/18 |
| T80 R4: R1 with post-check undone | 10/18 | 10/18 |
| T80 gold verdicts, v1 / v2 (now aggregation off) | 14/18 / 14/18 | 14/18 / 14/18 |
| T80 on all 20 of T78's videos: R0 / R1 | 11/20 / 12/20 | 11/20 / 12/20 |

None of T66's 18 or T78's 20 videos has no usable speech under T82's rule, so the denominators stay the same.

Reference points from the task: T66 18 v1 replay 11/18 → **11/18**; T78 real v2 9/18 → **9/18**; T80 R1 10/18 → **10/18**. On T66's states, v2's one-video lead over v1 (12 vs 11) came from OCR: without it, v1 and v2 are level at 11/18.

**Read this as a lower bound on how much OCR mattered, not as a no-OCR measurement.** The stored states were produced from inputs with on-screen text. The replay can remove claims that came only from the screen, but it cannot redo extraction, stance, retrieval or verification without that text. 17 of T66's 18 videos, and 19 of T78's 20, had on-screen text in their input. Their fair no-OCR numbers need a new paid run (table at the end).

## (a) The loader

`app.evaluation.dataset` is the shared input loader. T66's runner uses it, and T70, T76 and T78 reuse that runner.

- `transcript_input(dir, vid, *, include_ocr=False)`, `load_dataset(..., include_ocr=False)` and `load_inputs(path, *, include_ocr=False)`. By default the input is the speech only:
  - `visual_text` is empty;
  - `combined_content` is `[SPEECH]\n<transcript>`;
  - there is no `metadata["ocr_segments"]`;
  - `metadata` gains `include_ocr: false` and `duration_seconds`.
- `include_ocr=True` is the comparison mode. It rebuilds the pre-T83 input byte for byte. A test builds the old input the old way and compares the JSON.
- `Dataset.include_ocr` keeps the flag, and `Dataset.input()` builds on-demand inputs with it.
- `RunConfig.inputs` = `{include_ocr: false, exclude_no_audio: true}`. `run_evaluation` loads with that flag, and refuses a dataset loaded with the other one.
- Every `RunRecord` now stores `effective_config` (the whole config with defaults filled in, so `inputs.include_ocr` is always recorded) and `scope` (what the scope rules changed). Records written before T83 still load; both fields are then empty.
- T66's runner gained `--include-ocr` on `dryrun` and `run` (default off), passed to the loader and the RunConfig.
- `t79_quote_revalidation.py` now asks for `include_ocr=True` explicitly. It measured OCR quotes, so its numbers are unchanged.
- T78's runner (`eval/T78`, not merged) calls `load_dataset` without the flag. If it is merged after this, it gets no-OCR inputs by default.

## (b) Scope rules and exclusion list

`app.evaluation.scope.apply_scope` runs inside `run_evaluation`, after the split is chosen and before any prediction:

1. **No usable speech → excluded.** The rule is `app.core.extraction.speech_scope.has_usable_speech(transcript_segments, duration_seconds=None)`, with reason `NO_AUDIO_REASON = "out_of_scope:no_audio"`. Excluded videos are never sent to the system, so they cost nothing, and they are listed in the run's `scope.excluded_no_audio`.
2. **Screen-only gold claims (`claim_source == "screen"`) → reported, not scored.**
   - They are listed in `scope.screen_only_claims` and dropped from the gold.
   - When a video loses claims this way, its gold label is re-derived from the remaining claims by the §9 rules (`metrics.judge_label`). Both labels are reported.
   - A video that keeps all its claims keeps its labelled gold unchanged.
   - With `include_ocr=True`, screen claims stay in the gold.

The scope rules read only inputs the caller has already loaded. They never open a file.

**T82 shim.** T82 is building `has_usable_speech` in parallel. It opened PR #173 (branch `auto/T82` @ e17694e) while this task was finishing, and that PR is not merged.

- `backend/app/core/extraction/speech_scope.py` is a shim marked "replaced by T82". It copies the rule part of T82's file unchanged: same names, signature, constants and logic. So the eval scope uses exactly the rule production will use. T82's graph helpers and result wording are left out.
- Nothing in the product pipeline imports it.
- **Whichever of T82 / T83 merges second must reconcile the file: take T82's version as it is.** If T82's rule changes before it merges, re-run `scripts/t83_no_ocr_rebaseline.py` and update this report.
- T82's rule:
  - It reads Whisper's segments only.
  - Segments that are only sound tags or stock silence phrases ("you", "thank you", ...) are dropped. Repeated segments count once.
  - Speech is usable with at least 3 content words, and at least 3 words a minute when the length is known.

**Tune split under the T83 scope** (48 in-scope tune videos; the 7 `out_of_scope` ones are left out as before):

| excluded video | reason | content words | duration | gold | case tags |
|---|---|---|---|---|---|
| v100 | out_of_scope:no_audio | 0 (no segments) | 5.0 s | NO_MISINFO | screen_only; other_language |
| v110 | out_of_scope:no_audio | 0 (Whisper's "You" over music) | 30.4 s | NO_MISINFO | screen_only; other_language |
| v144 | out_of_scope:no_audio | 0 (no segments) | 30.2 s | CANNOT_RECOGNIZE | satire; no_claims |
| v146 | out_of_scope:no_audio | 0 (no segments) | 14.3 s | CANNOT_RECOGNIZE | no_claims |

That leaves **44 scored tune videos**. T82's report states that its rule catches no video with real speech.

v114 (5 sung words over a text card, tagged `screen_only`) stays in scope under T82's rule. A first version of the T83 shim (at least 8 words) excluded it. That version was dropped in favour of T82's rule, so the eval scope and production cannot disagree.

v114 and v110 are tagged `screen_only`, but their gold claims are labelled `claim_source = both`. So the screen-only rule below does not remove them. For v114 this matters: its gold stays MISINFO, while a system without OCR has nothing to extract from five sung words. **Lead's call:** relabel those claims `screen`, which would make v114's scored gold CANNOT_RECOGNIZE, or keep them as they are. The golden set was not edited here.

**Screen-only gold claims in the tune split** (16 claims in 3 videos; 13 in scored videos):

| video | screen-only claims | claims left | labelled gold → scored gold | note |
|---|---|---|---|---|
| v36 | c6–c17 (12) | 5 | MISINFO → **CANNOT_RECOGNIZE** | not in T66's or T78's runs |
| v92 | c3 (1) | 2 | CANNOT_RECOGNIZE → CANNOT_RECOGNIZE | in both runs; gold unchanged |
| v100 | c1–c3 (3) | 0 | NO_MISINFO → CANNOT_RECOGNIZE | excluded anyway (no audio) |

v36 is the one video whose headline gold label changes. Its MISINFO label rests on on-screen claims a no-OCR system cannot see.

The test split was not read. The same rules apply to it when the final held-out evaluation runs.

## (c) Re-baseline: method

`backend/scripts/t83_no_ocr_rebaseline.py` (from `backend/`):
`python scripts/t83_no_ocr_rebaseline.py --out ../evals/reports/T83/rebaseline.json --tables ../evals/reports/T83/tables.md`

- **No model calls.** Only deterministic code runs: `judge.judge` with no model caller, `review_policy.evaluate`, the T64 guard, T74's code-only post-check and recorded answers, T75's recorded roles and selection, and T80's post-check undo.
  - Outbound `socket.connect`, `connect_ex` and `getaddrinfo` raise for the whole replay, and provider key variables are removed from the environment (as T80 did). A test checks the block.
  - The only things that run before the block are local `git show` reads: T80's script and replay.json from `origin/eval/T80` @ 63dc640, and T78's states from `origin/eval/T78` @ a09ea86. Neither branch is merged or copied here.
- **Each harness reproduces its recorded numbers first, on the unfiltered states.** The script asserts all of these and stops otherwise:
  - T67 configs b and f against `T67/results.json`;
  - T75's v1, v2 and both gold-verdict counterfactuals against `T75/replay.json` (label, rule, deciding claims);
  - T80's R0 against T78's stored result (label, rule, deciding, review, reasons);
  - R1, R3, R4 and cf_gold_v1 against T80's replay.json.
  - Since #171, `label_policy` v2 has CENTRAL_AGGREGATION off, but T75 and T78 ran v2 with it on. The reproduction pins it on (`v2_t75`, and T80's R0). The table also shows v2 as shipped now. T80's R1 is now the same as shipped v2.
- **What "OCR out" does to a stored state:**
  - A claim whose `source_segment_ids` are all on-screen (`o*`) is removed, together with its stance, stance details, context, role, evidence, verdict and critic result.
  - Claims grounded in both speech and screen are kept unchanged and listed. So are kept claims whose stance, stance details or context cite an on-screen segment, and frames or topics that cite one. The stored answer used OCR, and only a new run can take that out.
- **Gold in the T83 scope:** screen-only gold claims are left out of matching and the label (see (b)), and no-audio videos are left out of the headline denominator. None of T66's 18 or T78's 20 videos is a no-audio video.
- **TUNE only:**
  - `t67.tune_rows` keeps only `split == tune` rows of `videos.csv` and their claims.
  - Each video is asserted tune before its state or transcript is read.
  - No test-split file, eval/T76, data/golden-label-set or data/t76-* branch was opened.

## (c) Re-baseline: per video

✓/✗ is agreement with the scoped gold. An arrow marks a change. `tables.md` has every configuration; `rebaseline.json` has the deciding claims and the OCR details per video.

**A. T66's 18 stored states.**

| video | gold (scoped) | OCR segs in input | OCR-only claims removed | v1 (T75) | T67 b | v2 (T75, agg on) | v2 now (agg off) | gold verdicts v1 |
|---|---|---|---|---|---|---|---|---|
| v11 | CANNOT_REC | 27 | – | MISINFO ✗ | MISINFO ✗ | NO_MISINFO ✗ | DEBUNKING ✗ | DEBUNKING ✗ |
| v23 | DEBUNKING | 42 | – | MISINFO ✗ | MISINFO ✗ | CANNOT_REC ✗ | MISINFO ✗ | MISINFO ✗ |
| v39 | DEBUNKING | 35 | – | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ |
| v65 | CANNOT_REC | 104 | – | MISINFO ✗ | MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | MISINFO ✗ |
| v69 | NO_MISINFO | 59 | – | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v71 | NO_MISINFO | 43 | – | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v78 | MISINFO | 6 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v87 | MISINFO | 3 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v88 | MISINFO | 10 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v92 | CANNOT_REC | 15 | c1 | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | CANNOT_REC ✓ |
| v94 | CANNOT_REC | 32 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v95 | NO_MISINFO | 44 | – | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | NO_MISINFO ✓ |
| v109 | MISINFO | 28 | – | NO_MISINFO ✗ | NO_MISINFO ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | MISINFO ✓ |
| **v114** | MISINFO | 1 | c1, c2, c3 (all) | DEBUNKING ✗ → CANNOT_REC ✗ | DEBUNKING ✗ → CANNOT_REC ✗ | **MISINFO ✓ → CANNOT_REC ✗** | **MISINFO ✓ → CANNOT_REC ✗** | CANNOT_REC ✗ |
| v120 | MISINFO | **0** | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v122 | MISINFO | 21 | c6–c10 | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v150 | CANNOT_REC | 3 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v176 | CANNOT_REC | 19 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| **correct, 18 old** | | | | 11 | 11 | 12 | 12 | 14 |
| **correct, 18, OCR out** | | | | **11** | **11** | **11** | **11** | **14** |

**B. T78's 20 stored states (T80's harness).** v135 and v21 are not among T66's 18.

| video | gold (scoped) | OCR segs | OCR-only claims removed | R0 (v2 as run) | R1 (agg off) | R3 (v1 rules) | gold verdicts v1 |
|---|---|---|---|---|---|---|---|
| v135 | NO_MISINFO | 27 | c12, c17 | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v95 | NO_MISINFO | 44 | – | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v65 | CANNOT_REC | 105 | – | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | CANNOT_REC ✓ |
| v176 | CANNOT_REC | 19 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v69 | NO_MISINFO | 60 | – | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | NO_MISINFO ✓ |
| v109 | MISINFO | 28 | – | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | NO_MISINFO ✗ |
| v150 | CANNOT_REC | 3 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v11 | CANNOT_REC | 27 | – | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ |
| v39 | DEBUNKING | 35 | – | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ |
| v23 | DEBUNKING | 42 | c3 (selected) | CANNOT_REC ✗ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ |
| v120 | MISINFO | **0** | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v92 | CANNOT_REC | 15 | c4 (selected) | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | CANNOT_REC ✓ |
| **v114** | MISINFO | 1 | c1, c2, c3 (all, all selected) | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ |
| v71 | NO_MISINFO | 43 | – | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ |
| v88 | MISINFO | 10 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v122 | MISINFO | 21 | c6–c10 | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v94 | CANNOT_REC | 34 | – | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v78 | MISINFO | 9 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v87 | MISINFO | 3 | – | NO_MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | MISINFO ✓ |
| v21 | MISINFO | 26 | – | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | NO_MISINFO ✗ |
| **correct, T66's 18 old** | | | | 9 | 10 | 10 | 14 |
| **correct, T66's 18, OCR out** | | | | **9** | **10** | **10** | **14** |

No label in B changes when OCR is taken out.

- In v114 all three claims were OCR-only. With them gone the state has no claims, and the label stays CANNOT_REC.
- The OCR-only claims removed elsewhere (v135, v23, v92, v122) never decided a label.

**Which videos change:** only v114. Its label changes in A under v1, T67 b and both v2s, and its correctness changes under both v2s (✓ → ✗). In B it was already CANNOT_REC. No other video changes label or correctness in any configuration of either harness.

## Where a fair no-OCR number needs a new paid run

Removing OCR from a stored state only changes what the judge sees. Every deciding claim flagged below is a kept claim whose `source_segment_ids` mix speech and on-screen segments, so its wording, stance and search may have used the screen text. **For every video below except v120, a fair no-OCR number needs a new paid run.** v120's input had no on-screen text, so its stored state already is a no-OCR run. "Needed" means the state shows OCR feeding something that decides the label. "Advised" means only that extraction saw the screen text.

| video | T66's states (v1 / v2 replays) | T78's states (T80) |
|---|---|---|
| v11 | needed: deciding c1 grounded in speech + screen | needed: deciding c1 grounded in speech + screen |
| v21 | (not in T66's 18) | needed: deciding c1 grounded in speech + screen |
| v23 | needed: deciding c5 grounded in speech + screen | needed: OCR-only c3 held a selection slot (the claim that would take it was never verified); deciding c2, c6 grounded in speech + screen |
| v39 | needed: deciding c8, c13 grounded in speech + screen; T74's recorded frame cites on-screen segments | needed: deciding c8, c14 grounded in speech + screen |
| v65 | needed: deciding c11, c16, c18 grounded in speech + screen | needed: deciding c2 grounded in speech + screen |
| v69 | needed: deciding c2, c4, c8, c9, c11, c17 grounded in speech + screen | advised |
| v71 | needed: deciding c8, c9, c15 grounded in speech + screen | needed: deciding c7 grounded in speech + screen |
| v78 | advised | needed: deciding c4 grounded in speech + screen |
| v87 | advised | advised |
| v88 | advised | needed: deciding c3, c4 grounded in speech + screen |
| **v92** | needed: OCR-only c1 removed; deciding c2 grounded in speech + screen; screen-only gold c3 left out | needed: OCR-only c4 removed while selected; deciding c3 grounded in speech + screen; screen-only gold c3 left out |
| v94 | advised | advised |
| v95 | advised | advised |
| v109 | needed: deciding c2, c3, c4 grounded in speech + screen | advised |
| **v114** | needed: all 3 claims OCR-only and removed; its label moved; T74's recorded frame cites on-screen segments | needed: all 3 claims OCR-only and removed (all selected); the frame cites on-screen segments |
| v120 | exact | exact |
| v122 | needed: 5 OCR-only claims removed; deciding c1, c3 grounded in speech + screen | needed: 5 OCR-only claims removed; deciding c1, c3 grounded in speech + screen; frame cites on-screen segments |
| v135 | (not in T66's 18) | needed: OCR-only c12, c17 removed |
| v150 | advised | advised |
| v176 | advised | advised |

Two videos need special mention:

- **v114.** Its stance depended on the on-screen "NOS MINTIERON" header:
  - T66's stance_v1 read the header as the speaker rejecting the claims (REFUTES → DEBUNKING).
  - T78's stance_v3 read it as the card endorsing them.

  Every earlier v114 number, right or wrong, measured an OCR configuration. Without OCR, all that is left is five sung words, so the replay's CANNOT_REC is very likely what a real no-OCR run gives. Confirming it costs about one extraction call. It stays a miss against its MISINFO gold unless the lead relabels its claims `screen` (see (b)).
- **Screen-only claims:**
  - v92's screen-only gold claim c3 is out of the gold. Its gold label does not change, but its stored claims include an OCR-only claim, and a speech-grounded claim drew on the screen text.
  - v36 (12 screen-only claims; gold MISINFO → CANNOT_RECOGNIZE in scope) was in neither run. Its first no-OCR number needs a paid run.

A paid run is not part of this task. It needs the lead's direct approval with a cap (CLAUDE.md rule 3). As a size guide, T78 spent $18.11 on 20 videos.

## Files

- `backend/app/evaluation/dataset.py`, `runner.py`, `records.py`, `scope.py` (new): the loader flag, `RunConfig.inputs`, `effective_config` and `scope` on run records, and the scope rules.
- `backend/app/core/extraction/speech_scope.py` (new): T82 shim, the rule part of T82's file @ e17694e.
- `backend/scripts/t83_no_ocr_rebaseline.py` (new): this replay.
- `backend/app/tests/test_eval_scope_t83.py`, `backend/app/tests/test_t83_rebaseline.py` (new).
- `evals/reports/T66/run_t66.py`: `--include-ocr`.
- `backend/scripts/t79_quote_revalidation.py`: explicit `include_ocr=True`.
- `evals/reports/T83/rebaseline.json`, `tables.md`, this report.
- `evals/registry/T83-*.json`.
- `docs/target-system-design.md` §14.
