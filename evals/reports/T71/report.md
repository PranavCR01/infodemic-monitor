# T71: verify step, Sonnet vs Opus (tune split)

**Result: keep Opus.** On 172 paired tune claims, Sonnet's macro-F1 is 0.006 below Opus's, a
difference close to zero. The 95% CI on that difference still reaches below the pre-registered
"meaningful loss" of 0.03, so the switch rule is not met. The data cannot tell "Sonnet is as
good" apart from "Sonnet is up to about 6 points worse". Sonnet costs half as much per claim and
its median latency is 40% lower.

Pre-registration (decision rule, exclusions, estimate): [README.md](README.md). Run 2026-12-02,
18:57 to 19:21 UTC, evaluation Anthropic account. **Spend $9.13 of the $11 HARD CAP** (lead's
confirmation in the T71 session). The guard refused no calls and every pair finished.

## Setup
- Step `verify_claims`, prompt `verify_v3`, candidates `claude-opus-5-5` (production) and
  `claude-sonnet-5-5`. Every response reported the requested model id.
- Evidence: frozen T38 tune evidence (sha256 `c4ff82bf…4ca5`, mode `retrieved+cited`), held fixed.
- Gold: `research/claim-level/dataset` on `langgraph-build` @ `5116f9e2cab9`, tune split.
  172 of 187 tune claims; 15 excluded because the frozen file has no evidence for their current
  text ([exclusions.json](exclusions.json)).
- 133 claims needed a model call. The other 39 had no evidence and were decided in code
  (INSUFFICIENT_EVIDENCE for both models).
- Driver `backend/scripts/t71_verify_paired.py` (T38 runner parts, paired per claim, order
  alternated per claim). Analysis `backend/scripts/t71_analyze.py`. Outputs:
  [per_item.json](per_item.json) (both models' verdict, tokens, cost and latency per claim),
  [metrics.json](metrics.json), [run.json](run.json).

## Headline (primary set: all 172 paired claims)

| | Opus | Sonnet | Sonnet − Opus |
|---|---|---|---|
| Macro-F1 (6 classes) | **0.494** | **0.488** | **−0.006** |
| 95% CI, claim bootstrap | [0.413, 0.566] | [0.398, 0.564] | **[−0.066, +0.050]** |
| 95% CI, video bootstrap (43 videos) | [0.396, 0.580] | [0.393, 0.561] | **[−0.055, +0.039]** |
| Macro-F1 without UNSUPPORTED (5 classes) | 0.593 | 0.585 | −0.007 |
| Accuracy | 0.703 | 0.692 | −0.012 |
| Failed claims | 0 | 0 | |
| Cost per claim (all 172) | $0.0354 | $0.0177 | −50% |
| Cost per model-called claim (133) | $0.0458 | $0.0228 | |
| Latency, median / p95 (model-called claims) | 6.1 s / 10.1 s | 3.6 s / 7.3 s | |
| Spend | $6.09 | $3.04 | |

Bootstrap: paired, 10,000 resamples, seed 71, percentile intervals.
P(difference < −0.03) is 0.22 (claim) and 0.16 (video). P(Sonnet ≥ Opus) is 0.41 and 0.40.

**Secondary set** (the 133 model-called claims only): Opus 0.526, Sonnet 0.541, difference
+0.014. CI [−0.097, +0.107] over claims and [−0.057, +0.106] over videos. Same reading: wider,
centred near zero.

## Per-class F1 (primary set)

| Gold class | n | Opus F1 | Sonnet F1 | Disagree | Opus only right | Sonnet only right |
|---|---|---|---|---|---|---|
| SUPPORTED | 47 | 0.857 | 0.828 | 6 (13%) | 4 | 1 |
| CONTRADICTED | 28 | **0.731** | **0.642** | 7 (25%) | 3 | 1 |
| MIXED | 12 | 0.316 | 0.444 | 2 (17%) | 0 | 1 |
| UNSUPPORTED | 7 | 0 | 0 | 0 | 0 | 0 |
| INSUFFICIENT_EVIDENCE | 66 | 0.726 | 0.727 | 7 (11%) | 2 | 5 |
| NOT_VERIFIABLE | 12 | 0.333 | 0.286 | 1 (8%) | 1 | 0 |
| **All** | 172 | | | **23 (13.4%)** | 10 | 8 |

Agreement between the models: Cohen's kappa 0.78.
INSUFFICIENT/UNSUPPORTED gold called CONTRADICTED: Opus 3, Sonnet 4.

Where they differ: Sonnet loses most on **CONTRADICTED** (F1 −0.09; Opus alone right on 3
claims, Sonnet alone on 1) and on SUPPORTED. It is alone right more often on
INSUFFICIENT_EVIDENCE (5 vs 2), where it is more cautious, though that class's F1 is equal for
both. It gains on MIXED (one claim). CONTRADICTED is the class behind MISINFO labels, so this is the weakest part
of the case for Sonnet. It rests on 4 claims, though, and these small counts cannot separate it
from noise.

## Recommendation
**Do not switch. Keep `claude-opus-5-5` for `verify_claims`.** `config/routing.yaml` is unchanged.

- The rule set in advance: switch only if the lower 95% bound on (Sonnet − Opus) macro-F1 is
  above **−0.03** in both the claim and the video bootstrap. The bounds are −0.066 and −0.055,
  so the rule is not met.
- **Why 0.03 counts as "meaningful":** the switch saves about $0.018 per claim, roughly $0.10 to
  $0.20 per video. Verify sets the label users see, and its errors land in the rare classes
  (CONTRADICTED, MIXED, UNSUPPORTED), where one or two flips move per-class F1 by 0.1 or more.
  A 3-point macro loss is about the smallest drop that changes several user-facing labels on
  this set. That is more than the saving buys.
- **This is not evidence that Sonnet is worse.** The point estimate is about zero and the CI
  covers +0.04 to +0.05. The run is underpowered for a 3-point margin: on 172 claims the CI is
  about ±0.05. To decide, you need more labelled claims, not a re-run. Sonnet's latency (−40%)
  and cost (−50%) advantages are real. If latency becomes the binding constraint, revisit this
  once the tune set is larger.

## Comparison with T38
T38 (same models, prompt and evidence; older gold `data/golden-label-set@0fbc68a`; 174 claims; no
per-item output, so no CI) reported Opus 0.676 and Sonnet 0.607, a gap of −0.069. T71 measures
−0.006 against current gold. Both sit inside T71's CI. Absolute macro-F1 is lower here for two
reasons:

1. **UNSUPPORTED scores F1 = 0 for both models** (7 gold claims, none predicted UNSUPPORTED by
   either), which takes about 0.1 off each macro-F1. 6 of the 7 claims were eligible
   (`allow_unsupported` true), so the model or the unproven guard turned them away. That is a
   verify_v3 / guard behaviour for both models, outside this comparison, and worth a separate
   look.
2. The gold was relabelled after T38. I could not quantify this: this task may not read T38's
   gold branch.

## Caveats
- **Frozen evidence:** retrieval is held fixed at the 2026-11-24 recording. This measures the
  verifier, not the end-to-end pipeline.
- **Tune split only.** These are development numbers, not product accuracy. The test split was
  not read.
- **Gold is model-drafted** (labelling_pipeline_v1) and mostly awaits human review. If the
  drafting model shares habits with either candidate, agreement with gold can favour that
  candidate in ways this run cannot detect.
- **15 claims excluded** because the frozen evidence predates their current text. 4 of them are
  UNSUPPORTED, which leaves that class with 7 claims.
- **Small classes:** MIXED (12), NOT_VERIFIABLE (12) and UNSUPPORTED (7) carry half the macro
  weight on few claims.
- Spend came in close to the calibrated estimate ($9.13 vs $8.95), 1.37x the runner's dry-run
  figure ($6.65). The runner's estimate is low for this step; use the T38/T71 actuals for
  budgeting.
- A first live attempt stopped at client construction (the runner's default factory also builds
  an OpenAI client and no OpenAI key was set) before any call, so it spent $0. The driver now
  builds the Anthropic client only.
