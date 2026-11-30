# T88: Does the critic help? (tune split, $0)

**Status: awaiting review. DO NOT MERGE without the lead.** This was a free task: no model call of any
kind was made, and nothing was turned on. It replays stored states only, on the tune split only.

**Answer.** On this sample, the GPT-4o critic does not measurably help, and it causes most of the review
noise.

- **Labels.** With the critic's review reasons removed, **0 of 18 labels change**, on T66 (v1, 11/18) and
  on T78 (v2 as run, 9/18). Under v1 the judge keeps the verdict when the critic's budget runs out
  (T67 change 1). So in today's policy an objection from the critic never changes a label. It only adds
  review reasons.
- **Noise.** Those reasons are 105 `budget_exhausted` and 43 `second_check_disagreed` on T66's 18
  videos, and 54 and 21 on T78's 18. Without them, the "analysis was incomplete" group shows on 1 of 18
  videos instead of 17 (T66), and on 6 instead of 16 (T78).
- **REVISE objections often agree with the verdict.** About half of them do: 48/89 on T66 (54%), 28/51
  on T78 (55%) and 7/15 in the tune prod fixtures. This was hand-annotated and is not a model
  measurement.
- **When the critic does propose another verdict, it is not right more often than wrong.** Among
  gold-matched claims, the proposals point toward gold 11 times, away from gold 13 times and sideways
  6 times (T66 + T78).
- **What the critic still contributes:**
  1. Its deterministic code checks drive the search rounds that T30's "unproven" rule needs.
  2. The claims it objects to are wrong more often than the ones it approves first time:
     - T66: 46% of objected verdicts are correct, against 72% of verdicts approved on first review.
     - T78: 44% against 70%.
  3. On T78 one model ESCALATE is the only reason a wrong MISINFO video (v71) goes to review.
- **Built:** `routing.CRITIC_MODE` (default `"on"`, byte-identical, 406/406 sha256 fingerprints equal to
  origin/langgraph-build). It offers `"skip"` and `"structured"`.
- **Recommendation: `"structured"`.** It keeps the code checks and ESCALATE, and lets a REVISE count only
  when a required structured field proposes a different verdict. Estimated effect: −68% `budget_exhausted`
  on T66 and −61% on T78, no label change, and v71 is still reviewed. Turning it on is the lead's
  decision, and so is a paid check that GPT-4o fills the field as the hand annotation assumes.

**Limit.** The most important question is whether the critic's revisions made verdicts better or worse.
**This cannot be answered from the stored states**, because they do not keep the pre-critic verdict
(§1). Everything below follows from that gap.

## 0. Inputs

| set | what | policy replayed | claims with a critic review |
|---|---|---|---|
| T66 | `evals/reports/T66/videos` (pipeline 3372ef3), 18 finished tune videos. v21 was not run. | label_policy v1 (+ T64 guard), as T67/T72/T75 do. Reproduces T75's v1 labels on all 18 (asserted). | 162 |
| T78 | `origin/eval/T78` (fetched by name), the same 18 + v21 + v135 | label_policy v2 **as run**: the switches in its `preflight.json`, with CENTRAL_AGGREGATION on. Reproduces all 20 stored labels (asserted). v2 as it is now (CENTRAL_AGGREGATION off) is in `analysis.json → c.T78_v2_current_18`; same conclusions. | 85 |
| prod fixtures | `prod_008c97a3`, `prod_cf2ea579`, `prod_f85f2daa`: three production jobs of the benzene video, golden **tune v135** (named in their provenance) | exported results, not states: (a) and (b) only | 44 |
| left out | `prod_3d48e75e`, `prod_5cc07f48`, `prod_d2bf4179` (vitamin K) | no golden id, and no tune row mentions vitamin K, so they are not identifiable as tune | — |

- **Gold:** `research/claim-level/dataset` on langgraph-build, `split == tune` rows only (`t67.tune_rows`).
  System claims are matched to gold claims with T72's automatic heuristic (manual overrides off). That
  matches 84/162 (T66), 55/85 (T78) and 18/44 (prod) claims.
- **Not read:** no test row was read, and no `eval/T76*`, `eval/T86`, `eval/T87` or `data/*` branch was
  fetched or read.
- **Generalisation.** T66 and T78 are the same 18 tune videos, the design set. T78 adds v21 and v135. The
  prod fixtures add three real production runs of one video (v135) under a different code version: one
  more look at the critic's behaviour, not a new population. In total that is **20 distinct tune
  videos**. These numbers describe this design set. They are not a generalisation estimate, and no CI
  is given.

## 1. What the stored states lack, and what was inferred

**Missing** (identical in T66, T78 and the prod exports):

1. The verifier's verdict **before** the critic loop. `verification_results` keeps only the last verdict.
2. Every critic review except the last. `critic_results` keeps one review per claim, so the issues of a
   first REVISE that was later approved are lost.
3. Which search rounds the critic asked for.

**Inferred**, from code facts in `routing.py`:

- `verification_revisions[cid] == 1` means exactly one REVISE_VERIFICATION review happened (only REVISE
  increments it).
- A search round after the first round that returned records is a critic RETRIEVE_MORE round. Earlier
  rounds are broadening, which routing does without the critic.
- A claim with neither was **never re-verified**, so its stored verdict *is* its pre-critic verdict
  (exact).
- A **stored** REVISE always has `reviewed_revision == 1`: it is the **second** objection to a verdict
  the verifier had already revised once. So the issues annotated in §2 are the critic's view of the
  revised verdict.

**Pre-critic verdict known exactly:** 40/162 claims (T66), 18/85 (T78) and 21/44 (prod). It is
**unknown** for the 122, 67 and 23 re-verified claims.

## 2. (a) Per-claim critic behaviour

Every claim row (decision, layer, revisions, critic rounds and the records they added, before/after
verdict, annotation, gold) is in `analysis.json → claims`. Summary of the last stored review per claim:

| | T66 | T78 | prod v135 ×3 |
|---|---|---|---|
| claims with a critic review | 162 | 85 | 44 |
| last decision APPROVE | 56 (49 model, 7 code-only/no evidence) | 21 | 22 |
| last decision REVISE_VERIFICATION (all model, all at the revision budget) | **89** | **51** | 15 |
| last decision RETRIEVE_MORE | 16 (12 code `relevance`, 4 model) | 10 (6 code, 4 model) | 6 (code) |
| last decision ESCALATE | 1 | 3 | 1 |
| revised at least once (`verification_revisions = 1`) | 105 | 55 | 21 |
| critic-driven search round happened | 42 | 19 | 5 |
| … and it added records | 36 (714 records) | 16 (349 records) | 5 (92) |
| approved on the first review (never re-verified) | 39 | 15 | 16 |
| verdict before the loop known / unknown | 40 / 122 | 18 / 67 | 21 / 23 |

**Do the REVISE issues propose a different verdict?** The critic's schema has no structured field for
this, so every model-written objection (168: T66, T78 and prod) was **hand-annotated by the build agent**
in `annotations.json`. The annotation is measurement only; no rule reads it. Categories:

- **agrees_explicit:** the issues say the verdict is appropriate or correct, and ask only for wording.
  Typical: "The verdict of INSUFFICIENT_EVIDENCE is appropriate, but the explanation should clarify…".
- **agrees_implicit:** every issue is consistent with the verdict.
- **different_explicit:** the issues name another verdict, or say the verdict is too strong or too weak.
- **different_implicit:** the issues only undercut the cited support.
- **search:** the issues ask for another search, not another verdict.
- **unclear**.

| last stored REVISE (model) | T66 (89) | T78 (51) | prod (15) |
|---|---|---|---|
| agrees_explicit | 26 | 18 | 2 |
| agrees_implicit | 22 | 10 | 5 |
| **agree, total** | **48 (54%)** | **28 (55%)** | **7 (47%)** |
| different_explicit | 18 | 13 | 4 |
| different_implicit | 15 | 5 | 3 |
| search | 2 | 1 | 0 |
| unclear | 6 | 4 | 1 |

**Caveat.** This is one annotator, with no second labeller and no agreement figure. The "agrees" share
is a lower bound on wasted revisions: a first-round REVISE that the verifier then satisfied is not
stored.

## 3. (b) Against golden tune verdicts (matched claims only)

**Verdicts the critic loop changed: not measurable.** Of the re-verified claims, 0 have a stored
pre-critic verdict: 122 on T66, 67 on T78, 23 in prod. The question "toward / away / sideways" can
therefore only be asked of what *is* stored:

**(i) The critic's own proposals.** These are the hand-annotated objections that propose a different
verdict. Would the proposed verdict move the stored verdict toward gold?

| | toward gold | away from gold (stored verdict already = gold) | sideways |
|---|---|---|---|
| T66 (17 gold-matched) | 6 | 8 | 3 |
| T78 (13) | 5 | 5 | 3 |
| prod (1) | 0 | 1 | 0 |

When the critic says "change the verdict", it is right about as often as it is wrong.

**(ii) Does the critic pick out wrong verdicts?** Stored verdict against gold, exact match, by the
critic's last decision:

| | T66 | T78 | prod |
|---|---|---|---|
| approved on the first review | 13/18 (72%) | 7/10 (70%) | 4/7 |
| approved after a revision or search | 1/5 | 4/4 | 0/1 |
| last review objected (REVISE / RETRIEVE_MORE / ESCALATE) | 28/61 (46%) | 18/41 (44%) | 3/10 |
| … REVISE at the budget | 22/51 (43%) | 14/32 (44%) | 1/4 |
| … ESCALATE | 0 matched | **0/3** | 0 matched |

- **There is a signal.** Verdicts the critic objects to are wrong more often. Part of this is selection:
  objections concentrate on INSUFFICIENT_EVIDENCE claims, which are wrong against gold more often.
- **The signal does not reach the label.** Under v1/v2 the verdict is kept and only review reasons are
  added, and 17 of 18 videos go to review anyway (§4).
- **Agreeing objections often sit on wrong verdicts.** Where the critic *agreed* with the verdict
  ("INSUFFICIENT_EVIDENCE is appropriate, but…"), the stored verdict was wrong 14/26 times on T66 and
  10/17 on T78. So these objections are not catching the errors either.
- **ESCALATE** (T78, 3 matched): all three are INSUFFICIENT_EVIDENCE where gold is SUPPORTED, SUPPORTED
  or NOT_VERIFIABLE. The escalation was right to ask for a person. On v71 it is the only reason the
  video, which has a wrong MISINFO label, goes to review (§4).

## 4. (c) Label effect: judge replay with the critic loop removed vs as stored

Configurations, run by the repo's own `judge.judge` and `review_policy.evaluate`:

- **as stored:** the states as they ran.
- **no critic reasons:** `critic_results` removed, stored verdicts. This is the pure effect of the
  critic's review reasons and budget handling.
- **no critic loop:** as above, and every critic-driven search round is also undone in
  `retrieval_attempts`, so T30's "full search budget" gate sees what a run without the critic would have
  done. Stored verdicts stand in for the unknown pre-critic ones.
- **structured (estimate):** model REVISE reviews kept only where the annotation says
  `different_explicit`; every other model REVISE becomes APPROVE. Code findings, RETRIEVE_MORE and
  ESCALATE are kept. "any" also keeps `different_implicit`.

| T66, label_policy v1 (18 videos) | correct /18 | sent to review | budget_exhausted | second_check_disagreed | critic_escalated | videos showing "analysis was incomplete" | videos showing "a second check disagreed" |
|---|---|---|---|---|---|---|---|
| as stored | **11** | 17 | **105** | 43 | 1 | **17** | 15 |
| no critic reasons | 11 | 17 | 0 | 0 | 0 | 1 | 10 |
| no critic loop | 11 (v92 fixed, v120 lost) | 17 | 0 | 0 | 0 | 1 | 10 |
| structured (estimate, explicit) | 11 | 17 | 34 | 16 | 1 | 14 | 13 |
| structured (estimate, any) | 11 | 17 | 49 | 31 | 1 | 14 | 14 |

| T78, label_policy v2 as run (the same 18) | correct /18 | sent to review | budget_exhausted | second_check_disagreed | critic_escalated | videos "incomplete" | videos "second check" |
|---|---|---|---|---|---|---|---|
| as stored | **9** | 17 | **54** | 21 | 2 | **16** | 16 |
| no critic reasons | 9 | 16 (v71 not reviewed) | 0 | 0 | 0 | 6 | 13 |
| no critic loop | 8 (v120 lost) | 16 | 0 | 0 | 0 | 6 | 13 |
| structured (estimate, explicit) | 9 | 17 | 21 | 9 | 2 | 15 | 16 |
| structured (estimate, any) | 9 | 17 | 25 | 13 | 2 | 16 | 16 |

All 20 T78 videos: as stored 11/20, no critic reasons 11/20, no critic loop 10/20 (`analysis.json → c.T78_v2_all20`).

What the tables show:

- **The critic's review reasons change no label**, on either policy: 0/18 and 0/18.
- **They are most of the review reasons.** Removing them takes "analysis was incomplete" from 17 → 1
  videos (T66) and 16 → 6 (T78). The few that remain come from other rules.
- **Video-level review barely moves.** It goes from 17 → 17 videos (T66) and 17 → 16 (T78), because
  other rules (weak evidence, high-risk uncertain, nothing judged, validation) already send almost
  every video.
  - **The one exception matters:** T78 **v71** (gold NO_MISINFO, ours MISINFO). Its only review reasons
    are the critic's: the model ESCALATE on c4 and the exhausted REVISE on c7. Without the critic, a
    wrong MISINFO label would be published unreviewed.
- **The critic's *code* layer carries T30's unproven rule.** UNSUPPORTED may reach the judge only after
  the full search budget, and the critic's `search_budget` / `relevance` checks request those rounds.
  - Undo them and T66 v120 (gold MISINFO, unproven) is lost and T66 v92 (gold CANNOT_RECOGNIZE, ours
    MISINFO unproven) is fixed: net 0.
  - On T78, v120 is lost: −1.
- **The verdict effect of the loop is unbounded by this data.** Allow every re-verified claim's
  pre-critic verdict to be anything, and the reachable correct count is 2–16 of 18 (T66) or 2–17 (T78).
  The stored data cannot exclude that revisions helped or that they hurt.

## 5. (d) What was built: `routing.CRITIC_MODE` (default `"on"`)

Since (a)–(c) show the critic adds little and costs a lot of noise, the switch was built. **Nothing is
turned on.**

- **`"on"` (default).** Today's behaviour, byte-identical:
  - `app/tests/test_critic_mode_t88.py::test_default_is_on_and_byte_identical_to_before_t88` checks a
    sha256 fingerprint of the critic's requests, results (all four decisions, a guardrail rejection,
    code-only, budget-edge notes), tool schema and prompt. The constant
    `d72fa672…7572` was computed on origin/langgraph-build @ 97b4b85 with the same function.
  - `backend/scripts/t88_off_fingerprint.py` is T85's whole gate (T75's full mocked graph runs, the T66
    judge replay, validation, the v5 verifier, retrieval v2/v3/v4 nodes, recall rows, routing table)
    plus the critic node on every T66 and T78 stored state with a scripted critic, the code-only critic,
    budget-edge reviews and critic_eval. Run in this tree and in a worktree of origin/langgraph-build @
    97b4b85: **406/406 fingerprints identical** (`off_fingerprint_base.json` = `off_fingerprint_t88.json`, `cmp`).
- **`"skip"`.** The critic is not run at all: no model call, no code checks, no `critic_results`, no
  re-verification, no critic-driven search, no critic reasons. Its replay is the "no critic loop" row:
  same 11/18 on T66, 8/18 on T78. It loses v120's unproven MISINFO and v71's review.
- **`"structured"`.** The critic asks with the new prompt **`critic_v2`** (CLAUDE.md rule 7; `critic_v1`
  is unchanged).
  - **New field:** the tool gains the **required** field `proposed_verdict`, one of the Verdict values.
  - **When a REVISE counts:** a model REVISE_VERIFICATION counts only when `proposed_verdict` ≠ the
    verdict under review. Otherwise the model's decision becomes APPROVE, the issues are kept as notes
    and the check `model:revise_not_counted` is recorded. The proposal is recorded as
    `model:proposed:<VERDICT>` in `checks`.
  - **What it does not touch:** code findings (stricter wins, as before), RETRIEVE_MORE and ESCALATE are
    unchanged. An answer without the field is a guardrail error (ESCALATE), as for any broken answer.
  - **No prose matching (rule 2):** only the structured field is read. Prose is not matched.
  - **Routing:** it needs `routing.yaml` to route `critique` to `critic_v2` (a hashed routing change).
    A mismatch in either direction fails when the node is built.
- **Not part of `LABEL_POLICIES`.** No label rule reads the switch.

**Recommendation: `"structured"`**, over "skip".

- It keeps what measurably helps: the code checks behind T30's unproven path and on-topic re-search, and
  the ESCALATE that sends v71 to review.
- By the annotation estimate it removes about two thirds of `budget_exhausted` (105 → 34; 54 → 21) and
  `second_check_disagreed` (43 → 16; 21 → 9), with no label change.
- **Honest limits:**
  - The estimate assumes GPT-4o answers `proposed_verdict` the way the annotation reads its issues.
    That is unmeasured, and needs a small paid tune run with the lead's approval and cap (rule 3).
  - At video level, the "incomplete" group still shows on 14/18 videos (T66), because a third of the
    REVISE objections do propose another verdict.
  - It does not settle whether revisions improve verdicts. That needs the pre-critic verdict to be
    stored.
- **A cheap follow-up (not built):** record the first verdict and every critic review, so the next run
  can answer that question.

## Files

- `analyze_t88.py`: every number above, written to `analysis.json`. Run from `backend/` after
  `git fetch origin eval/T78`.
- `annotations.json`: the hand annotation of 168 objections.
- `registry_t88.py`: writes `evals/registry/T88-*.json` from `analysis.json`.
- `off_fingerprint_base.json` and `off_fingerprint_t88.json`: the byte-identity gate.
- Code: `backend/app/core/graph/routing.py` (`CRITIC_MODE`), `critic.py`, `prompts/critic_v2.md`,
  `guardrails/outputs.py` (`CriticOutputV2`), and the tests in `app/tests/test_critic_mode_t88.py`.
