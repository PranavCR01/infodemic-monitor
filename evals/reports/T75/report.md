# T75: claim selection, central-claim aggregation and label_policy

> **Build-only. No model or API calls ($0).** Every number below is a replay of stored tune
> states or golden tune claims. The role answers on T66's claims and T74's verifier and stance
> answers are **hand-written** (synthetic). The test split was not read: see "Split handling".

Files: `replay.json` (every number here, made by `backend/scripts/t75_label_policy_replay.py`),
`off_fingerprint_t75.json` / `off_fingerprint_base.json` (`backend/scripts/t75_off_fingerprint.py`).

## What was built

- **(a) Selection** (switch `routing.CLAIM_SELECTION`, prompt `extract_v6`).
  - Each claim gets a structured `role` (`thesis_or_recommendation` / `supporting_fact` / `aside` /
    `quoted_or_opposing`) and a `check_worthy` flag (health-harm relevant). Both are required in the tool.
  - Code (`claim_selection.select_claims`) ranks the claims: check-worthy first, then by role
    (thesis, supporting, quoted, aside), then video order. At most **5** are verified. When fewer than 3
    are check-worthy, central claims fill up to 3.
  - The rest go to `state["claim_roles"]` with `selected = False`. They are never searched or verified
    (`routing.verifiable_claim_ids`). The API shows them as `verification_status: "not_selected"`, with
    `role` and `check_worthy`.
- **(b) Aggregation** (switch `routing.CENTRAL_AGGREGATION`, in `judge.decide`).
  - Only **central** claims (thesis or supporting; a claim with no role record counts as central) decide.
  - **MISINFO** (any basis) and **DEBUNKING** also need a check-worthy claim.
  - A contradiction (rule 1 or 4) must also have no material conflict (`evidence_conflict:material`,
    T74) and applicable evidence (no `evidence_not_applicable` / `evidence_context_mismatch` code).
    Otherwise the claim is set aside with `contested_contradiction` or `evidence_not_applicable`.
  - An endorsed contradicted claim that is peripheral or not check-worthy never decides. It raises
    `partly_inaccurate:<cid>` (review).
  - The **video frame** (T74) is a supporting signal only. MISINFO in a myth-busting / satire / news
    video, or DEBUNKING in a promoting / testimonial video, raises `frame_disagrees`. The frame never
    changes a label.
  - Flags v1 collects from every claim (`denies_supported`, `unproven_claim`, `possible_debunk`,
    `mixed_evidence`) are still collected from every claim.
- **(c) `label_policy`** in `config/routing.yaml` (default **v1**). Table: `routing.LABEL_POLICIES`.

| switch | what | v1 | v2 |
|---|---|---|---|
| `KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED` | T67 change 1 | on | on |
| `THIN_CONTRADICTION_RULE` | T67 change 2 | off | **off** (below) |
| `ANALYSIS_INCOMPLETE_RULE` | T67 change 3 | on | on |
| `CONTEXT_MISMATCH_RULE` | T69 | off | on |
| `CLAIM_CONTEXT` | T70 | off | on |
| `RETRIEVAL_V2` | T73 (set only when the switch exists) | off | on |
| `VERIFY_V5` | T74 | off | on |
| `CLAIM_SELECTION` | T75 (a) | off | on |
| `CENTRAL_AGGREGATION` | T75 (b) | off | on |

v2 needs `extract_claims → extract_v6`, `analyze_stance → stance_v3` and `verify_claims → verify_v5`.
The production wiring (`graph_provider.apply_label_policy`) refuses to start otherwise. v1 is left
out of the routing hash, so `pipeline_version` is unchanged. v2 is part of the hash.

## v1 is byte-identical

`t75_off_fingerprint.py` was run in this tree (after `apply_label_policy(v1)`) and in a worktree of
`origin/auto/T74` @ 0674221. All **18 sha256 fingerprints match**:

- T74's 12: every model request, the final state, the classification, persisted rows, claim views and
  the full `JobResultResponse`, for the sample and v135 008c97a3 runs.
- The judge and review output on all 18 T66 states, and on the golden claims of all 48 in-scope tune
  videos.
- The routing hash, the snapshot and the config hash.

## Gate (i): the 18 T66 videos (stored states)

**v1** reproduces T72's config-b label, rule and deciding claims on all 18 (asserted): **11/18**.

**v2** is T74's recorded verify_v5/stance_v3 answers, plus T75's recorded roles and selection, plus
T74's recorded frames: **12/18**.

- **No video v1 gets right is lost.** The gain is v114, which comes from T74's stance answer, not T75.
- v2 verifies 72 of 162 claims.

| video | gold | v1 (shipped) | v1 deciding | T74 replies, v1 rules | v2 | v2 rule | v2 deciding (role) | verified (of claims) |
|---|---|---|---|---|---|---|---|---|
| v11 | CANNOT_RECOGNIZE | MISINFO (contradicted) ✗ | c2 | DEBUNKING | NO_MISINFO ✗ | `judged_nothing_false_endorsed` | c4 (thesis) | 4 of 4 |
| v23 | DEBUNKING | MISINFO (denies_supported) ✗ | c5 | MISINFO | CANNOT_RECOGNIZE ✗ | `refuted_unsettled` | c1 (thesis), c2 (thesis), c6 (thesis) | 4 of 6 |
| v39 | DEBUNKING | DEBUNKING ✓ | c8, c13 | DEBUNKING | DEBUNKING ✓ | `refuted_contradicted` | c8 (thesis) | 5 of 17 |
| v65 | CANNOT_RECOGNIZE | MISINFO (contradicted) ✗ | c11 | DEBUNKING | NO_MISINFO ✗ | `judged_nothing_false_endorsed` | c16 (supporting), c18 (supporting) | 5 of 18 |
| v69 | NO_MISINFO | NO_MISINFO ✓ | c2, c4, c8, c9, c11, c17 | NO_MISINFO | NO_MISINFO ✓ | `judged_nothing_false_endorsed` | c2 (thesis), c4 (thesis) | 5 of 20 |
| v71 | NO_MISINFO | NO_MISINFO ✓ | c8, c9, c15, c20 | NO_MISINFO | NO_MISINFO ✓ | `judged_nothing_false_endorsed` | c20 (thesis) | 5 of 20 |
| v78 | MISINFO | MISINFO (contradicted) ✓ | c1 | MISINFO | MISINFO (contradicted) ✓ | `endorsed_contradicted` | c1 (thesis) | 4 of 5 |
| v87 | MISINFO | MISINFO (denies_supported) ✓ | c6 | MISINFO | MISINFO (denies_supported) ✓ | `refuted_supported` | c6 (thesis) | 5 of 9 |
| v88 | MISINFO | MISINFO (contradicted) ✓ | c4, c5 | MISINFO | MISINFO (contradicted) ✓ | `endorsed_contradicted` | c4 (thesis), c5 (thesis) | 5 of 5 |
| v92 | CANNOT_RECOGNIZE | MISINFO (unproven) ✗ | c2 | MISINFO | MISINFO (unproven) ✗ | `unproven` | c2 (thesis) | 5 of 5 |
| v94 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | - | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | `nothing_judged` | - | 3 of 5 |
| v95 | NO_MISINFO | CANNOT_RECOGNIZE ✗ | - | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✗ | `nothing_judged` | - | 3 of 13 |
| v109 | MISINFO | NO_MISINFO ✗ | c2, c3, c4 | NO_MISINFO | CANNOT_RECOGNIZE ✗ | `nothing_judged` | - | 5 of 12 |
| v114 | MISINFO | DEBUNKING ✗ | c1 | MISINFO | MISINFO (contradicted) ✓ | `endorsed_contradicted` | c1 (thesis) | 3 of 3 |
| v120 | MISINFO | MISINFO (unproven) ✓ | c3 | MISINFO | MISINFO (unproven) ✓ | `unproven` | c3 (thesis) | 5 of 9 |
| v122 | MISINFO | MISINFO (contradicted) ✓ | c1, c3 | MISINFO | MISINFO (contradicted) ✓ | `endorsed_contradicted` | c1 (thesis), c3 (thesis) | 5 of 10 |
| v150 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | - | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | `no_claims` | - | 0 of 0 |
| v176 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | - | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE ✓ | `nothing_judged` | - | 1 of 1 |

**v23, v65 and v11 are no longer decided by peripheral claims.** Their v1 deciders were v23 c5
(quoted), v65 c11 (aside) and v11 c2 (aside). None decides under v2; every v2 deciding claim is a
thesis or supporting claim (tested). **All three labels are still wrong:**

- **v11 → NO_MISINFO** on c4 ("seed oils are super great", SUPPORTED). Gold calls c4 MIXED. This is a
  central-verdict error (T72 cause 1).
- **v65 → NO_MISINFO** on the doctor's supporting facts c16 and c18 (SUPPORTED). Gold has no claim for
  them; its main claim c3 is MIXED after T74.
- **v23 → CANNOT_RECOGNIZE** (`refuted_unsettled`): its three debunked main points are
  INSUFFICIENT_EVIDENCE. This is the retrieval gap (T72 cause 3, T73's job).

**How the change splits** (correct / 18):

| configuration | correct |
|---|---|
| v1 | 11 |
| T74 recorded answers, v1 rules | 12 |
| v2 rules on stored verdicts (no T74 answers) | 11 |
| v2 | 12 |
| v2 without the cap (roles, every claim verified) | 12 |
| v2, roles from T72's gold match (oracle) | 12 |

- **v2 rules on stored verdicts:** v11 → NO_MISINFO, v23 → CANNOT_RECOGNIZE, v65 → DEBUNKING (on c3),
  v109 → CANNOT_RECOGNIZE.
- **v2 without the cap:** only v109 differs from v2 (NO_MISINFO): its supported benefit claims are
  ranked below the harm list.
- **Oracle roles:** fixes v65 but loses v120. T72's matcher misses v120 c3, so the oracle calls the
  deciding claim an aside.

**Counterfactuals** (T72's harness, same edits):

| | v1 | v2 |
|---|---|---|
| central only | 10 (T72: 10–11) | n/a (v2 is central-only by design) |
| gold verdicts on matched claims | **14** (T72: 14) | **16** |
| gold verdicts + gold stances | 14 | 16 |

| video | gold | CF gold verdicts, v1 | CF gold verdicts, v2 | CF gold verdicts + stances, v2 |
|---|---|---|---|---|
| v11 | CANNOT_RECOGNIZE | DEBUNKING | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |
| v23 | DEBUNKING | MISINFO | DEBUNKING | DEBUNKING |
| v39 | DEBUNKING | DEBUNKING | DEBUNKING | DEBUNKING |
| v65 | CANNOT_RECOGNIZE | MISINFO | NO_MISINFO | NO_MISINFO |
| v69 | NO_MISINFO | NO_MISINFO | NO_MISINFO | NO_MISINFO |
| v71 | NO_MISINFO | NO_MISINFO | NO_MISINFO | NO_MISINFO |
| v78 | MISINFO | MISINFO | MISINFO | MISINFO |
| v87 | MISINFO | MISINFO | MISINFO | MISINFO |
| v88 | MISINFO | MISINFO | MISINFO | MISINFO |
| v92 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |
| v94 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |
| v95 | NO_MISINFO | NO_MISINFO | NO_MISINFO | NO_MISINFO |
| v109 | MISINFO | MISINFO | MISINFO | MISINFO |
| v114 | MISINFO | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |
| v120 | MISINFO | MISINFO | MISINFO | MISINFO |
| v122 | MISINFO | MISINFO | MISINFO | MISINFO |
| v150 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |
| v176 | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE | CANNOT_RECOGNIZE |


With gold verdicts, v2 fixes **v23** (DEBUNKING on c2 and c6, where v1 is decided by the peripheral
c5) and **v11** (CANNOT_RECOGNIZE, where v1 is DEBUNKING on c1). This is where the aggregation pays
off: once central verdicts are right, peripheral claims no longer override them. v65 stays wrong
(NO_MISINFO on c16 and c18, as above).

**Review.** 17 of 18 videos go to review under both v1 and v2. The new reasons never fire in this
replay:

- `partly_inaccurate`: selection drops the peripheral contradicted claims (v65 c11, v11 c2) before
  they are verified. The reason fires only when a peripheral claim fills one of the five slots.
- `frame_disagrees`: the three recorded frames fit their labels.

## THIN_CONTRADICTION_RULE (T67 change 2): recommend **off**

| replay | label changes with THIN on | worse | better |
|---|---|---|---|
| T66 18, v1 | v65 (MISINFO → DEBUNKING), v88 (MISINFO → CANNOT) | v88 | none (v65 wrong either way) |
| T66 18, v2 | v88 | v88 | none |
| golden, T66 18, v2 | none | none | none |
| golden, other 30, v2 | v119 (→ CANNOT), v177 (→ NO_MISINFO) | v119, v177 | none |

- Under v2 it fixes nothing and makes **3 gold-MISINFO labels worse**: v88, v119 and v177. These are
  the same three videos T67 found.
- Its one useful effect, stopping v65's one-record peripheral claim, is now done by central
  aggregation.
- Its topic check still reads well-cited Spanish and non-intervention contradictions as thin.
- v2 keeps it off. It stays in the policy table so the lead can choose otherwise.

## MISINFO videos softened to a milder label (v1 → v2)

| replay | count | videos (gold, v1 → v2) |
|---|---|---|
| T66 18 | **3** | v11 (CANNOT_RECOGNIZE, MISINFO → NO_MISINFO), v23 (DEBUNKING, MISINFO → CANNOT_RECOGNIZE), v65 (CANNOT_RECOGNIZE, MISINFO → NO_MISINFO) |
| golden claims, T66 18 | 0 | |
| golden claims, other 30 | 0 | |
| golden claims, cap of 5 by video order (sensitivity) | 1 | v109 (gold MISINFO → NO_MISINFO): its 11 gold claims put the harm claims sixth and later |

None of the three softened T66 videos is gold MISINFO. All three, and v109, go to review.

## Central-claim extraction against gold (meaning-based matching)

The matcher is `error_analysis.matching.meaning_match`: deterministic, one-to-one, overlap ≥ 0.6
with at least 2 shared content words. It compares T66's system claims with the 76 gold claims of the
18 videos.

| system claims | n | matched | precision | recall |
|---|---|---|---|---|
| all extracted | 162 | 72 | 0.444 | 0.947 |
| central (recorded roles) | 141 | 70 | 0.496 | 0.921 |
| central and check-worthy | 96 | 60 | 0.625 | 0.789 |
| **selected (≤5 per video)** | **72** | **48** | **0.667** | **0.632** |

- Selection trades recall for precision.
- The recall loss is mostly the cap: v109 (11 gold claims), v122 (9), v69 (7), v71 (6) and v39 (5)
  can't have all their gold claims among five.
- The roles are recorded, not model answers. See the caveats.

## Gate (ii): the other 30 in-scope tune videos (golden claims)

- v1 gets 26/30 and v2 26/30, with no label change.
- On the 18 T66 videos' golden claims, v1 and v2 both get 17/18.

**What (ii) can show:**

- v2's rules do not break a label when the inputs are right. Gold stances and verdicts, every claim
  central and check-worthy (gold claims have no roles), and T74's code-only post-check (0 verdict
  changes): 0 of 48 labels change.
- The cap of 5 alone costs one gold-MISINFO video, v109, when claims are taken in video order.

**What (ii) cannot show:**

- Whether a model assigns roles that select the right claims on videos it was not built on.
- Any effect of selection or of peripheral claims. Gold claims are by construction the central ones,
  so the aggregation's main mechanism never fires there.

The T66 result in (i) is a fit: the recorded roles were written after reading T72's material for
those same 18 videos.

## Role sensitivity (one recorded answer flipped at a time, v2)

Flipping a central role to aside, or a peripheral role to thesis, changes the v2 label in **14 of 162
claims**. The ones that matter for the gate:

- **v11 c1** (quoted → thesis): NO_MISINFO → DEBUNKING. This is T74's outcome.
- **v87 c6** (thesis → aside): MISINFO → NO_MISINFO, a loss. The speaker denies "fluoride in water is
  good for your teeth" as part of her main point, and the extract_v6 rules make that a main point.
- **v23 c5** (quoted → thesis): CANNOT_RECOGNIZE → MISINFO. The label would again rest on a stance
  T74 marks low-confidence.
- **v71 c20** (thesis → aside): NO_MISINFO → CANNOT_RECOGNIZE. With the first five main points all
  INSUFFICIENT, the only SUPPORTED selected claim drops out.

The others are deciding claims whose removal changes the label, as expected: v78 c1, v92 c2, v114 c1,
v120 c3, v109 c1/c5–c8, v11 c4. v11 c1 versus v87 c6 is the judgment the gate turns on. A model
reading them the other way would undo v11's fix or lose v87. That has to be measured in the paid run.

## Split handling

- The golden rows come only from T67's `tune_rows()`: it keeps `videos.csv` rows with
  `split == "tune"`, then only those videos' claims.
- The scripts assert that every loaded video row and every T66 video is tune. T66's states are tune
  only.
- The T38 frozen evidence is read with `git show origin/data/t38-frozen-evidence:frozen_evidence_tune.json`,
  as T67, T72 and T74 do. Every key is asserted to belong to a tune video.
- No data/* branch was fetched or checked out explicitly (the instructed `git fetch origin` updates
  all remote refs), and no test-video file was opened.

## Caveats

- **n = 18 for (i)**, and the same 18 videos T72 and T74 were designed on. Each video is about 6 points.
- **Synthetic answers.** The roles (162) and T74's verifier and stance answers are hand-written. They
  show what the code does with such answers, not what `extract_v6` will answer.
- **Replays, not runs.** In a live v2 run, selection would also change what gets retrieved: fewer
  claims, the same budget per claim. That is not modelled here.
- **Unchanged inputs.** Gold labels are mostly model-assisted (T72). The meaning matcher is lexical.

## Left for a person

- A paid tune run of `extract_v6` (roles) is needed before v2 can be judged. Fold it into the phase-2
  run (T70+T73+T74).
  - Estimate, from T66's recorded usage (`evals/reports/T74/estimate.json`): extraction cost $0.55 of
    T66's $22.91 (19 calls). extract_v6 adds about 600 prompt tokens per call and about 20 output tokens
    per claim, so **under $0.10** more for the 18 videos.
  - Verify and critic cost $19.75 of the $22.91. Selection verifies 72 of 162 claims (44%), so the
    same 18 videos would cost roughly $11 less there, before T74's larger v5 prompts. This is
    arithmetic on recorded usage, not a measurement.
- Choosing `label_policy: v2` is a lead decision.
- T77 or a follow-up must add the four new reason codes to `frontend/lib/vocabulary.ts`:
  `partly_inaccurate`, `contested_contradiction`, `evidence_not_applicable`, `frame_disagrees`.
  It must also show `verification_status: not_selected` as "not checked".
