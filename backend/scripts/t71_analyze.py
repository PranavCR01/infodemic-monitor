"""T71 analysis (free, no model calls): Opus vs Sonnet on verify_claims from the paired run.

Reads ``per_item.json`` from ``t71_verify_paired.py`` and writes ``metrics.json``. Only
items both models finished (``complete_pair``) are scored. A model failure on a finished
item (provider error, invalid answer after repair) scores as wrong, as in selection.

Pre-registered before the paid run (T71 README):
- Primary set: every complete pair (claims decided in code with no evidence included,
  as production's verify step produces them; both models get the same verdict there).
  Secondary: model-called items only (the 39 no-evidence claims dropped).
- Difference: Sonnet minus Opus macro-F1. Paired bootstrap over claims, 10,000 resamples,
  seed 71, percentile 95% CI. Also a video-cluster bootstrap (same seed), since claims in
  one video share a speaker and topic.
- "Meaningful loss": 0.03 macro-F1. Switch only if BOTH CIs' lower bounds are above -0.03.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from app.evaluation import metrics as m
from app.evaluation.routing_experiment.items import VERDICT_LABELS
from app.evaluation.routing_experiment.runners import verify_extras

OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
SEED, RESAMPLES, MARGIN = 71, 10_000, 0.03
NONE = "__none__"


def _pred(row: dict, model: str) -> str:
    p = row["by_model"][model]["pred"]
    return str(p).upper() if p is not None else NONE


def _mf1(gold, pred) -> float:
    return m.macro_f1(gold, pred, list(VERDICT_LABELS)) or 0.0


def _ci(vals: list[float]) -> list[float]:
    s = sorted(vals)
    return [round(s[int(0.025 * len(s))], 4), round(s[int(0.975 * len(s)) - 1], 4)]


def bootstrap(rows: list[dict], *, cluster: bool) -> dict:
    rng = random.Random(SEED)
    gold = [r["gold"] for r in rows]
    po = [_pred(r, OPUS) for r in rows]
    ps = [_pred(r, SONNET) for r in rows]
    if cluster:
        groups: dict[str, list[int]] = defaultdict(list)
        for i, r in enumerate(rows):
            groups[r["item_id"].split(":")[0]].append(i)
        units = list(groups.values())
    else:
        units = [[i] for i in range(len(rows))]
    diffs, o_s, s_s = [], [], []
    for _ in range(RESAMPLES):
        idx = [i for u in (units[rng.randrange(len(units))] for _ in units) for i in u]
        g = [gold[i] for i in idx]
        a, b = _mf1(g, [po[i] for i in idx]), _mf1(g, [ps[i] for i in idx])
        o_s.append(a), s_s.append(b), diffs.append(b - a)
    return {"unit": "video" if cluster else "claim", "units": len(units), "resamples": RESAMPLES, "seed": SEED,
            "diff_sonnet_minus_opus_ci95": _ci(diffs), "opus_macro_f1_ci95": _ci(o_s),
            "sonnet_macro_f1_ci95": _ci(s_s),
            "p_diff_below_minus_margin": round(sum(d < -MARGIN for d in diffs) / RESAMPLES, 4),
            "p_sonnet_not_worse": round(sum(d >= 0 for d in diffs) / RESAMPLES, 4)}


def _r(x):
    return None if x is None else round(x, 4)


def summarize(rows: list[dict]) -> dict:
    gold = [r["gold"] for r in rows]
    out: dict = {"n": len(rows), "gold_counts": dict(Counter(gold))}
    preds = {}
    for model in (OPUS, SONNET):
        pred = [_pred(r, model) for r in rows]
        preds[model] = pred
        called = [r["by_model"][model] for r in rows if r["model_called"]]
        lat = [c["latency_ms"] for c in called]
        cost = sum(r["by_model"][model].get("cost_usd", 0.0) for r in rows)
        out[model] = {
            "macro_f1": _r(_mf1(gold, pred)),
            "accuracy": _r(m.accuracy(gold, pred)),
            "per_class": {k: {kk: _r(vv) if kk != "support" else vv for kk, vv in v.items()}
                          for k, v in m.per_class_prf(gold, pred, list(VERDICT_LABELS)).items()},
            "confusion": m.confusion_matrix(gold, pred, list(VERDICT_LABELS)),
            "failed_items": sum(p == NONE for p in pred),
            "cost_usd": round(cost, 4),
            "cost_per_item_usd": _r(cost / len(rows)) if rows else None,
            "cost_per_model_called_item_usd": _r(cost / len(called)) if called else None,
            "latency_ms_model_called": {k: _r(v) for k, v in m.latency_summary(lat).items()},
            "input_tokens": sum(c.get("input_tokens", 0) for c in called),
            "output_tokens": sum(c.get("output_tokens", 0) for c in called),
            "response_models": sorted({x for c in called for x in c.get("response_models", [])}),
            "extras": verify_extras(gold, [None if p == NONE else p for p in pred]),
        }
    by_class: dict = {}
    for label in list(VERDICT_LABELS):
        idx = [i for i, g in enumerate(gold) if g == label]
        if not idx:
            continue
        dis = sum(preds[OPUS][i] != preds[SONNET][i] for i in idx)
        by_class[label] = {"n": len(idx), "disagree": dis, "share": _r(dis / len(idx)),
                           "opus_only_right": sum(preds[OPUS][i] == label != preds[SONNET][i] for i in idx),
                           "sonnet_only_right": sum(preds[SONNET][i] == label != preds[OPUS][i] for i in idx)}
    dis_all = sum(a != b for a, b in zip(preds[OPUS], preds[SONNET]))
    out["disagreement"] = {"overall": {"n": len(rows), "disagree": dis_all, "share": _r(dis_all / len(rows)) if rows else None},
                           "by_gold_class": by_class}
    out["kappa_opus_vs_sonnet"] = _r(m.cohens_kappa(preds[OPUS], preds[SONNET]))
    out["diff_sonnet_minus_opus"] = _r(out[SONNET]["macro_f1"] - out[OPUS]["macro_f1"])
    out["bootstrap_claim"] = bootstrap(rows, cluster=False)
    out["bootstrap_video"] = bootstrap(rows, cluster=True)
    lows = [out["bootstrap_claim"]["diff_sonnet_minus_opus_ci95"][0], out["bootstrap_video"]["diff_sonnet_minus_opus_ci95"][0]]
    out["switch_rule"] = {"margin": MARGIN, "lower_bounds": lows, "excludes_meaningful_loss": all(lo > -MARGIN for lo in lows)}
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir", required=True)
    a = p.parse_args(argv)
    d = Path(a.run_dir)
    rows = [r for r in json.loads((d / "per_item.json").read_text()) if r["complete_pair"]]
    res = {"primary_all_complete_pairs": summarize(rows),
           "secondary_model_called_only": summarize([r for r in rows if r["model_called"]])}
    (d / "metrics.json").write_text(json.dumps(res, indent=2))
    for k, v in res.items():
        print(k, "n", v["n"], "opus", v[OPUS]["macro_f1"], "sonnet", v[SONNET]["macro_f1"], "diff", v["diff_sonnet_minus_opus"],
              "CI claim", v["bootstrap_claim"]["diff_sonnet_minus_opus_ci95"], "CI video", v["bootstrap_video"]["diff_sonnet_minus_opus_ci95"],
              "switch?", v["switch_rule"]["excludes_meaningful_loss"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
