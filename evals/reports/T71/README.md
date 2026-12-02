# T71: verify step, Sonnet vs Opus (tune split). PRE-REGISTRATION

Written before any paid call. The results go in `report.md` next to this file.

## Question
Production routes `verify_claims` to `claude-opus-5-5` with `verify_v3`. Does
`claude-sonnet-5-5` on the same prompt match it, and what does it cost?

## Inputs
- Evidence: `frozen_evidence_tune.json` from `data/t38-frozen-evidence`, sha256
  `c4ff82bf69dc85c3b80503a2b7d559b820255b1a90ac3a3fc069593e8d4d4ca5` (verified). It was recorded
  2026-11-24 against an older golden set. Mode `retrieved+cited`.
- Gold: `research/claim-level/dataset/` on `langgraph-build` @ `5116f9e2cab9`, tune split only.
  187 tune claims; **172 scored**. 15 excluded because the frozen file has no evidence for
  their current text: 13 added after the freeze (v21:c7, v36:c6 to c17) and 2 reworded (v21:c2,
  v23:c1). See `exclusions.json`. Re-freezing them would mix retrieval from another date into
  a frozen comparison, so they are left out. 4 of the 11 UNSUPPORTED gold claims are among the
  exclusions, so UNSUPPORTED has only 7 scored claims.
- Of the 172, 133 need a model call. 39 have no evidence and are decided in code with the
  same verdict for both models.

## Method
- Driver: `backend/scripts/t71_verify_paired.py`, a thin wrapper over the T38 runner
  (`build_plan`, `check_live`, `experiment_base`, `SpendGuard`, `RUNNERS["verify_claims"]`). It
  runs each item on both models before moving on, alternating which model goes first, and at
  the cap keeps only items both models finished. The stock runner runs all of one candidate
  and then all of the other, and drops a candidate the cap interrupts. Model choice is in
  `candidates_t71.yaml`; `config/routing.yaml` is unchanged.
- Analysis: `backend/scripts/t71_analyze.py` (free).

## Decision rule (fixed now)
- Primary set: all complete pairs. Secondary set: model-called items only.
- Metric: verdict macro-F1 over the 6 labels (repo `metrics.macro_f1`; classes absent from
  gold are skipped). A model failure scores as wrong.
- Difference = Sonnet minus Opus. Paired percentile bootstrap, 10,000 resamples, seed 71,
  over claims and over videos (cluster).
- **Meaningful loss = 0.03 macro-F1.** Recommend switching only if the lower 95% bound of the
  difference is above -0.03 on both the claim and the video bootstrap of the primary set.
  Why 0.03: the switch saves about $0.02 per model-called claim, roughly $0.10 to $0.20 per
  video. Verify sets the label users see, and its losses fall on the rare, high-stakes classes
  (CONTRADICTED, UNSUPPORTED, MIXED), where one or two flips move per-class F1 by 0.1 or more.
  A 3-point macro loss is about the smallest drop that changes several user-facing labels on
  this set, and it is well above what the saving would justify.

## Estimate
Runner dry run: $6.65 expected (Opus $4.43, Sonnet $2.22), upper bound $20.80. Calibrated on
T38's actual spend for this step, prompt and evidence (Opus $5.99 + Sonnet $3.09 for 135
calls, 1.37x the estimate): **about $8.95 for all 133 model-called pairs**. At a $9 cap the
guard will likely stop a few items early, at roughly 120 to 130 pairs. Items run in natural
video order, so a capped run drops the last videos (v8x and above) rather than a random
sample.

## Prior result (context, not reused)
T38 (same models, prompt and evidence; older gold; 174 claims; no per-item output, so no CI):
Opus 0.676, Sonnet 0.607 macro-F1.

## Cap (added at run time, 2026-12-02)
The lead confirmed in this session: "I confirm T71, HARD CAP $11." That is $2 above the
planned $9 and covers the calibrated $8.95 estimate. Overnight spend before T71 was $67.64
(T85 $0.55, T86 $46.41, T87 $20.68), so with T71 the total is at most $78.64 of the $95 plan
cap. The decision rule above is unchanged.
