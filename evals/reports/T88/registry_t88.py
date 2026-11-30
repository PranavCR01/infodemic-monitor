"""Write T88's evals/registry records from analysis.json (no model calls).

    python ../evals/reports/T88/registry_t88.py          # from backend/
    python -m app.evaluation.registry validate
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
REG = REPO / "evals" / "registry"
A = json.loads((HERE / "analysis.json").read_text())

CRITIC = {"provider": "openai", "model": "gpt-4o-2024-08-06", "prompt": "critic_v1",
          "role": "critic whose stored reviews are measured (no new call)"}
VERIFY = {
    "T66": {"provider": "anthropic", "model": "claude-opus-5-5", "prompt": "verify_v3",
            "role": "verifier whose stored verdicts are judged (no new call)"},
    "T78": {"provider": "anthropic", "model": "claude-opus-5-5", "prompt": "verify_v5",
            "role": "verifier whose stored verdicts are judged (no new call)"},
}
NOTE = ("Tune split only, $0: replay of stored states (T66 @ 3372ef3; T78 on eval/T78), no model call. "
        "Same 18 tune videos in both sets (the design set): not a generalisation estimate. No CI.")


def rec(run_id, group, step, variant, metric, value, n, unit, models, notes):
    return {"schema_version": "1", "task": "T88", "split": "tune", "ci95": None, "synthetic": False,
            "report_path": "evals/reports/T88/README.md",
            "golden_set_ref": "in-repo research/claim-level/dataset (tune split only)",
            "pipeline_step": step, "date": "2026-11-30", "run_group": group, "run_id": run_id,
            "variant": variant, "models": models, "cost_usd": 0.0, "metric_name": metric, "value": value,
            "n_items": n, "n_unit": unit, "notes": f"{NOTE} {notes}"}


def directions(s: str) -> tuple[int, int, int]:
    d = A["b"][s]["objection_direction_vs_gold"]
    t = sum(d.get(k, {}).get("toward", 0) for k in ("different_explicit", "different_implicit"))
    a = sum(d.get(k, {}).get("away", 0) for k in ("different_explicit", "different_implicit"))
    w = sum(d.get(k, {}).get("sideways", 0) for k in ("different_explicit", "different_implicit"))
    return t, a, w


def main() -> int:
    out = []
    for s in ("T66", "T78"):
        a = A["a"][s]
        out.append(rec(f"T88-critic-revise_agree_share-{s}", "T88-critic-behaviour", "critique_verification",
                       f"{s.lower()}_stored", "revise_issues_agree_with_verdict_share", a["revise_issues_agree_share"],
                       a["revise_model_last_reviews"], "last critic reviews with decision REVISE_VERIFICATION (model)",
                       [CRITIC], "Hand annotation by the build agent (evals/reports/T88/annotations.json); "
                       f"categories {a['revise_issue_categories']}."))
        t, aw, w = directions(s)
        out.append(rec(f"T88-critic-proposal_toward_gold_share-{s}", "T88-critic-behaviour", "critique_verification",
                       f"{s.lower()}_stored", "critic_proposal_toward_gold_share", round(t / (t + aw + w), 3),
                       t + aw + w, "gold-matched objections whose issues propose a different verdict",
                       [CRITIC], f"toward/away/sideways = {t}/{aw}/{w}."))
        acc = A["b"][s]["verdict_accuracy_vs_gold"]
        for g in ("approved_first_time", "objected_last_review"):
            out.append(rec(f"T88-verdict_accuracy-{s}-{g}", "T88-critic-behaviour", "critique_verification",
                           f"{s.lower()}_{g}", "verdict_exact_match_gold", acc[g]["share"], acc[g]["n"],
                           "gold-matched claims (T72 automatic matching)", [CRITIC, VERIFY[s]],
                           f"{acc[g]['correct']}/{acc[g]['n']}; grouped by the critic's last decision."))
    for key, s, pol in (("T66_v1", "T66", "label_policy v1"), ("T78_v2_18", "T78", "label_policy v2 as run")):
        c = A["c"][key]
        for cfg in ("as_stored", "no_critic_reasons", "no_critic_loop", "structured_explicit"):
            x = c[cfg]
            out.append(rec(f"T88-judge_replay-{s}-{cfg}-labels_correct", f"T88-judge-replay-{s}", "judge_classification",
                           cfg, "label_accuracy", round(x["correct"] / c["videos"], 3), c["videos"], "tune videos",
                           [], f"{pol}; {x['correct']}/{c['videos']} correct; budget_exhausted reasons "
                           f"{x['budget_exhausted']}, second_check_disagreed {x['second_check_disagreed']}, videos sent "
                           f"to review {x['sent_to_review']}. no_critic_loop uses stored verdicts as a proxy for the "
                           "unknown pre-critic verdicts; structured_explicit is an estimate from the hand annotation."))
    for r in out:
        (REG / f"{r['run_id']}.json").write_text(json.dumps(r, indent=2) + "\n")
    print(len(out), "records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
