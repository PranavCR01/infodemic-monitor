"""T74: cost of the PROPOSED paid verify/stance tune re-run. PROPOSE ONLY; makes no calls.

Basis: T66's recorded per-call usage on the same tune videos (``evals/reports/T66/videos/*.json``
``model_calls``: tokens and billed cost per step, $22.91 in all). What changes with
``routing.VERIFY_V5`` on, per step, priced at T66's own effective $/input-token for that step:

- analyze_stance: every stance call sees the whole video instead of a ±15 s window. The video
  is sized from T66's extraction calls (input tokens per video minus the extraction system
  prompt); the system prompt grows from stance_v1 to stance_v3. Plus one frame call per video,
  plus repairs (assumed rate, below).
- verify_claims: the verify_v5 system prompt is longer than verify_v3; the two new fields add a
  few output tokens; repairs for a missing field (assumed rate).
- every other step: unchanged (T66's actual).

Tokens are estimated as characters / 4. Assumed rates are stated in the output. From backend/:

    python scripts/t74_estimate.py > ../evals/reports/T74/estimate.json
"""
from __future__ import annotations

import json
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
T66 = BACKEND.parent / "evals" / "reports" / "T66" / "videos"
PROMPTS = BACKEND / "app" / "core" / "graph" / "prompts"
STANCE_REPAIR_RATE = 0.10  # assumed: share of stance calls needing a consistency repair
VERIFY_REPAIR_RATE = 0.05  # assumed: share of verify calls missing a v5 field once
FRAME_OUTPUT_TOKENS = 120
VERIFY_EXTRA_OUTPUT_TOKENS = 30
OUTPUT_PRICE_RATIO = 5.0  # output/input price ratio for the routed Anthropic models


def tok(name: str) -> int:
    return len((PROMPTS / f"{name}.md").read_text(encoding="utf-8")) // 4


def main() -> int:
    steps: dict[str, dict] = {}
    videos = 0
    actual = 0.0
    for p in sorted(T66.glob("*.json")):
        rec = json.loads(p.read_text())
        videos += 1
        actual += float(rec.get("cost_usd") or 0)
        for c in rec.get("model_calls") or []:
            s = steps.setdefault(c["step"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
            s["calls"] += 1
            s["input_tokens"] += int(c.get("input_tokens") or 0)
            s["output_tokens"] += int(c.get("output_tokens") or 0)
            s["cost_usd"] += float(c.get("cost_usd") or 0)

    def per_in(step):  # $ per input-token equivalent (output weighted by the price ratio)
        s = steps[step]
        return s["cost_usd"] / (s["input_tokens"] + OUTPUT_PRICE_RATIO * s["output_tokens"])

    ex, st, vf = steps["extract_claims"], steps["analyze_stance"], steps["verify_claims"]
    video_tokens = ex["input_tokens"] / ex["calls"] - tok("extract_v3")
    stance_in_v1 = st["input_tokens"] / st["calls"]
    stance_in_v3 = stance_in_v1 - tok("stance_v1") + tok("stance_v3") + video_tokens
    stance_calls = st["calls"] * (1 + STANCE_REPAIR_RATE)
    stance_out = st["output_tokens"] / st["calls"] + 40
    stance_cost = stance_calls * (stance_in_v3 + OUTPUT_PRICE_RATIO * stance_out) * per_in("analyze_stance")
    frame_cost = videos * (tok("stance_v3") + video_tokens + OUTPUT_PRICE_RATIO * FRAME_OUTPUT_TOKENS) * per_in("analyze_stance")
    verify_in = vf["input_tokens"] / vf["calls"] - tok("verify_v3") + tok("verify_v5") + 60
    verify_out = vf["output_tokens"] / vf["calls"] + VERIFY_EXTRA_OUTPUT_TOKENS
    verify_cost = vf["calls"] * (1 + VERIFY_REPAIR_RATE) * (verify_in + OUTPUT_PRICE_RATIO * verify_out) * per_in("verify_claims")
    others = sum(s["cost_usd"] for k, s in steps.items() if k not in ("analyze_stance", "verify_claims"))
    total = others + stance_cost + frame_cost + verify_cost
    out = {
        "basis": "T66 recorded model_calls on its 19 tune video records (18 finished + v21 cut by the cap)",
        "t66_videos": videos, "t66_actual_usd": round(actual, 2),
        "t66_by_step": {k: {**v, "cost_usd": round(v["cost_usd"], 3)} for k, v in steps.items()},
        "assumptions": {"tokens": "chars/4", "stance_repair_rate": STANCE_REPAIR_RATE,
                        "verify_repair_rate": VERIFY_REPAIR_RATE, "output_price_ratio": OUTPUT_PRICE_RATIO},
        "video_tokens_avg": round(video_tokens), "stance_input_tokens_per_call": {"t66": round(stance_in_v1),
                                                                                "v5": round(stance_in_v3)},
        "verify_input_tokens_per_call": {"t66": round(vf["input_tokens"] / vf["calls"]), "v5": round(verify_in)},
        "estimate_usd": {"analyze_stance": round(stance_cost, 2), "video_frame": round(frame_cost, 2),
                         "verify_claims": round(verify_cost, 2), "other_steps_unchanged": round(others, 2),
                         "total_full_rerun": round(total, 2),
                         "increment_over_t66": round(total - actual, 2)},
        "proposed_cap_usd_standalone": 35.0,
        "proposed_increment_for_combined_phase2_run_usd": 8.0,
        "status": "PROPOSED, NOT RUN: needs the lead's direct approval and cap",
    }
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
