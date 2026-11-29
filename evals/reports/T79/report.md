# T79: OCR quote-check fix and diagnostic-sign verifier rule (both switches off)

Build-only. No paid model calls, no network calls. All data used is TUNE split only: videos.csv
is filtered to `split == "tune"` before any claim, transcript or stored state is read, and every
video is asserted tune in code. No test-split file was opened. The eval/T76 branch, the golden-set
data branch, `data/t76-*` branches and the trigger video were not touched.

| | Switch | Default | Where |
|---|---|---|---|
| (1) OCR quote check | `routing.OCR_QUOTE_MATCH` | off | `backend/app/core/graph/validation.py` (`check_quotes`, `ocr_windows`, `_compact`) |
| (2) Sign / diagnostic claims | `routing.VERIFY_V6` (needs `VERIFY_V5`) | off | `backend/app/core/graph/verifier.py` (`apply_sign_post_check`), prompt `verify_v6.md` |

Neither switch is in `LABEL_POLICIES` (v1 or v2).

## (1) quote_membership on on-screen text

**Defect.** `check_quotes` normalises case, punctuation and runs of whitespace. It does not remove
spaces, so OCR spacing errors ("Howto know ifyou have") never match a correctly spaced quote. Each
OCR line is also a separate source, so a quote that spans two lines shown together ("... have" +
"ADHD:") fails. The docstring says the check is accent-insensitive, but `_norm` keeps accents, and
OCR often drops them ("sintomas").

**Fix (switch on).** A quote that fails the existing check is tried once more against the screen
text only, in a compact form: no spaces, no accents, and 0/1 read as o/l (the two digit/letter
confusions seen in tune OCR: `5ooomg`, `t0`). The form is applied to the quote and the screen alike.
Screen windows are each OCR line, plus every run of up to `max_ocr_lines_joined = 3` adjacent lines
of one text block, joined in screen order. Lines are adjacent when the next one starts at the same
time (within 0.05 s) or before the previous one leaves the screen. The whole quote, or every piece
of an elided quote in order, must be one contiguous stretch of one window. Words the screen never
showed, lines in the wrong order, lines far apart in time and four-line joins all still fail (unit
tests). Speech and claim-text matching are unchanged: the tune states show transcript misses that
look similar (Whisper "making a sound" for "making it sound", "espermatosoides"), but they are
word-level ASR errors, not the spacing defect. Relaxing speech matching would need fuzzy matching,
which is a different and riskier change.

**Re-validation over stored tune states** (`scripts/t79_quote_revalidation.py`, output
`quote_revalidation.json`). 38 finished tune videos: T66's 18 (langgraph-build) and T78's 20
(read with `git show` from origin/eval/T78 @ a09ea86, T78's final results; tune only). Segments
are not stored, so they are rebuilt from the tune transcripts the way the runs built them. With the
switch off, the rebuild reproduces all 28 stored flags, plus one extra (T66 v65 c18, a small
difference in how the OCR lines were rebuilt; it is cleared too).

- Stored flags: **28**. Cleared with the switch on: **8**. Still flagged: **20**.

| Run | Video | Quote | Why it now passes | Fabrication? |
|---|---|---|---|---|
| T66 | v122 | "pueden causar una infinidad de síntomas musculares" | OCR has "sintomas" (accent lost) | no: verbatim screen text |
| T66 | v122 | "inhiben la absorcion de la vitamina B12, disminuyen la absorcion de la vitamina " | accent / spacing in the OCR line | no: verbatim screen text |
| T66 | v122 | "también bloquean la coenzima Q10, siendo esta la que disminuye el riesgo de muer" | OCR "tambien", "Q1O" | no: verbatim screen text |
| T66 | v65 | "DOCTORS DONT... THEIR PATIENTS" | elided; the screen interleaves the creator handle between the two halves | no: the elision drops the handle |
| T78 | v122 | "la coenzima Q10 que este fármaco bloquea, reduce la presión arterial, protege la" | accents, "Q1O" | no: verbatim screen text |
| T78 | v122 | "pueden causar una infinidad de síntomas musculares" | accent lost | no: verbatim screen text |
| T78 | v122 | "El tratamiento con estatinas se asoció con un 46 % más de riesgo de la diabetes " | accents, "46 %" spacing | no: verbatim screen text |
| T78 | v65 | "5000mg Daily" | OCR "5ooomg daily" (0 read as o) | no: verbatim screen text |
| (rebuild only) | v65 | "MOST GUIDELINES SUGGEST MODERATION" | verbatim in one OCR line | no |

The 20 that still fail are, in my reading, all genuine misquotes or text from outside the screen.
None is a spacing or line-split case:

- translations ("they lied to us" for "NOS MINTIERON");
- editorial insertions ("[no]", "5." list numbers);
- dropped, changed or rounded words ("de diabetes" for "de la diabetes", "has been disproven" for
  "that's basically been disproven", "82%" for "82.6%", "poco a poco" without "la dosis");
- quotes that run from the screen into speech (v39 c8);
- ASR errors ("making a sound", "espermatosoides", "siglo");
- OCR letter errors ("thank about it");
- OCR lines with a handle or another column's word in the middle (v65 c16 "IDEAL SALT CONSUMPTION
  ... 5000mg", v95 "none of them are hospital cancerous").

A contiguous match fails on these, and that is the conservative outcome.

**Does this defect trigger the explanation-template fallback?** No, not directly. The judge has
two ways to end up with the template:

1. `judge.explain()` replaces the model's explanation with the template, and records the error
   "explanation rejected (...); template used", when: the model call raises; the output fails the
   schema (`parse_output`); `check_explanation` raises; or the text is empty. `check_explanation`
   rejects when the text names another label (`_LABEL_WORDS`), uses an internal enum-like name
   (`[A-Z]{2,}(_[A-Z]+)+`), names a claim ID, calls an unproven claim "false" (`_FALSE_WORD`, on
   the unproven basis), or mentions evidence IDs or PMIDs the result doesn't cite. **None of these
   is quote_membership.** This is the path T76 v20 took, judging by its error message.
2. §10 repair: a `quote_membership:judge_classification` issue (a quote in the judge's own
   explanation) is repairable, so the judge re-runs with the template. No NodeError is recorded;
   only `validation_attempts` = 2 shows it. On the tune states this never happened (all 28 flags
   are on stance rationales). The fix also clears this path for screen quotes (unit test).

**Similar exact-match risk found (not fixed; for the lead).** `check_explanation` matches on the
raw text, including verbatim quotes of the video. Its label-word and enum-name patterns are
case-sensitive capitals, which is exactly what on-screen cards use. Reproduced in code:

- `"MYTH DEBUNKED: SALT IS POISON"` on a MISINFO video: rejected, "names label DEBUNKING".
- `"DOCTORS_DONT_TELL_YOU"`: rejected, "internal name".
- On an unproven-basis video, any quote of the video containing "false": rejected, "an unproven
  claim is described as false".

In the T66 states, 2 template fallbacks happened (v120 and v21), both "an unproven claim is
described as false". The rejected text isn't stored, so I can't tell whether the word came from a
quote. A follow-up could exempt spans that pass the quote check from these three patterns. That
changes the explanation step, so it is left to the lead.

**Ship decision for (1): behind a switch, default OFF; recommended ON.** It is a bug fix, but it
changes v1 output: review reasons, and which videos go to review (`requires_human_review`). Rule 1
asks for new behaviour behind a switch with byte-identical output when off, and the lead wanted to
decide. Labels never read it, so turning it on cannot change a label. Turning it on means setting
`OCR_QUOTE_MATCH = True` in `routing.py`, one line, independent of `label_policy`. If the lead
prefers it unconditional, delete the switch; the tests keep the off cases for reference.

## (2) Sign / diagnostic claims (verify_v6, `VERIFY_V6`)

`verify_v6` is `verify_v5` plus one section; `VERIFY_V6` needs `VERIFY_V5` on. The tool asks,
for every verdict:

- `claim_type`: `diagnostic_sign` (the viewer is asked to infer Y from X: a sign, symptom, test,
  red flag or way to know you have Y) or `other`, which covers what a condition is or does, and
  causal, treatment, prevention and harm claims.
- `specificity_supported`: `yes` / `no` / `unclear`.
- `specificity_evidence_ids`: the supporting papers that show specificity or diagnostic accuracy.

Code post-check, `apply_sign_post_check`. It runs before T74's post-check, so T74's
applicability and conflict rules also apply to a verdict it changes:

- `other`: unchanged.
- `yes` counts only if it names a paper cited as supporting. Otherwise it is read as `unclear`,
  with the code `sign_specificity_unbacked`. A fabricated ID is rejected and goes through the
  normal repair.
- SUPPORTED without specificity becomes CONTRADICTED when the answer is `no` and a contradicting
  paper is cited (X is common or nonspecific); otherwise it becomes INSUFFICIENT_EVIDENCE. The
  association-only papers are dropped from the supporting list.
- Other verdicts keep their verdict. Codes (`diagnostic_sign:specificity_<v>`,
  `sign_adjusted:supported_to_<contradicted|insufficient>`) are hidden from readers like T74's.

The prompt's examples are not the trigger video's: diabetes and thirst, and the two tune analogues.

**Tune analogues found** (search of tune claims.csv and tune transcripts for sign / symptom /
self-diagnosis wording; `python scripts/t79_sign_replay.py --search` reruns it):

- **v177** (gold MISINFO, schizophrenia and demons): "hearing voices, seeing things, multiple
  personality ... those are the three main signs of having a demon". Gold c1 "[schizophrenia]
  literally is hearing voices and seeing things" is a feature-of-condition claim (gold SUPPORTED).
- **v86** (gold MISINFO, HIV denialism): "their wounds don't heal properly because that's a sign
  that their immune system has become compromised".

Neither video is in the T66 or T78 stored states, and neither sign sentence is a golden claim. So
the replay uses the golden claims plus the sentences copied verbatim from the tune transcripts,
with **hand-written (SYNTHETIC) verifier replies and evidence records**
(`scripts/t79_sign_replay.py`, `sign_replay.json`). Off means VERIFY_V5 on with verify_v5 and the
reply without the sign fields; on means VERIFY_V6 too.

| Video | Claim | Source | Off | On | Label off -> on |
|---|---|---|---|---|---|
| v177 | c1 schizophrenia "is hearing voices" | golden | SUPPORTED | SUPPORTED (other) | MISINFO -> MISINFO (gold MISINFO) |
| v177 | c2, c3, c4 | golden | CONTRADICTED / NOT_VERIFIABLE / SUPPORTED | unchanged | |
| v177 | s1 "three main signs of having a demon" | transcript | NOT_VERIFIABLE | NOT_VERIFIABLE (sign, not SUPPORTED: untouched) | |
| v177 | s2 voices / seeing things as "the main signs" | transcript | SUPPORTED | **CONTRADICTED** (no; voice-hearing common in the general population) | now also a deciding claim |
| v86 | c1-c4 (treatment, causal, origin) | golden | as gold | unchanged | MISINFO -> MISINFO (gold MISINFO) |
| v86 | s1 slow wound healing "a sign" of immune compromise | transcript | SUPPORTED | **INSUFFICIENT_EVIDENCE** (unclear: association only) | |
| synthetic | "Not sitting still is a sign you have ADHD", association only | synthetic | SUPPORTED | **INSUFFICIENT_EVIDENCE** | one-claim video: NO_MISINFO -> CANNOT_RECOGNIZE |
| synthetic | same, nonspecific paper cited | synthetic | SUPPORTED | **CONTRADICTED** | one-claim video: NO_MISINFO -> MISINFO |
| synthetic | "Sugar causes hyperactivity in children" (causal) | synthetic | CONTRADICTED | unchanged | |

What this shows: what the code does with a reply. It does not show what a model would reply; that
needs a paid run, which is not proposed here.

## Gates

- **Unit tests** (`backend/app/tests/test_t79_quote_and_sign.py`, 29 tests, synthetic text):
  - a fabricated quote still fails;
  - a quote spanning the split OCR lines passes;
  - a causal claim that is not a sign claim is unchanged;
  - a sign claim with association-only evidence cannot be SUPPORTED;
  - plus ordering, time-gap and join-limit cases, elision, accents, the judge explanation quote,
    transcript unchanged, switch/prompt agreement, repair and rejection, and idempotence.
- **Switch off is byte-identical** (`scripts/t79_off_fingerprint.py`, output
  `off_fingerprints.json`): run in this tree and with `FP_BACKEND` at origin/langgraph-build
  @ d493a71 (no backend change since 093de10). The two outputs are identical, and the base run was confirmed to import the base
  code. The fingerprints cover:
  - T75's harness: full mocked graph runs on the sample and the v135 production transcript (every
    model request, state, classification, persistence, result API); judge replays on T66 states
    and golden tune claims; routing hashes;
  - `validate()` on all rebuilt tune states;
  - verifier v5 requests and results (VERIFY_V5 on, V6 off) on four synthetic cases.
- **Suites**:
  - Python 3.13: 2464 passed, 199 skipped.
  - /usr/bin/python3.11: 2465 passed, 198 skipped.
  - Skips: Postgres/pgvector tests (no `LIBRARY_TEST_PG_DSN`) and OCRmyPDF/Tesseract (not
    installed). CI runs those.
- **Frontend**: not touched, and no new review code (the sign codes are limitation codes hidden
  from readers), so `vocabulary.ts` is unchanged.

## Left for a person

1. Decide (1): turn `OCR_QUOTE_MATCH` on (recommended), or make it unconditional.
2. Decide (2): to add it to label_policy v2, add `("routing", "VERIFY_V6", "T79")` to
   `LABEL_POLICY_SWITCHES`, set `"VERIFY_V6": False` in v1 and `True` in v2, and change
   `LABEL_POLICY_PROMPTS["v2"]["verify_claims"]` to `"verify_v6"` (and routing.yaml when v2 is
   live). `test_sign_switch_defaults_off_and_not_in_label_policies` must then be updated.
3. The `check_explanation` exact-match risk on verbatim on-screen capitals and "false" (above).
4. Real-model behaviour of verify_v6 (whether the model types sign claims correctly) is
   unmeasured; it would need a paid run with the lead's approval and cap.
