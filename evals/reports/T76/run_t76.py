"""T76: safety check of label_policy v2 on the 50-video T76 TEST sample. Not an accuracy run.

Approved directly by the lead on 2026-11-29 with a HARD CAP of $30.00 of real spend
(evaluation Anthropic account). Code under test: langgraph-build @ 28eca55.

This is the T66 runner (``evals/reports/T66/run_t66.py``: production graph wiring, every
provider client inside the routing experiment's ``SpendGuard`` plus the find-the-study
web-search fees, single-call fallback NOT called), with:

- label_policy v2 as a RUN-LOCAL override: ``routing_t76.yaml`` here is a copy of
  ``backend/config/routing.yaml`` @ 28eca55 with ``label_policy: v2`` and the three prompts
  v2 needs (extract_v6, stance_v3, verify_v5). ``load_routing()`` is pointed at that file for
  this process only, and the switches are set through the existing mechanism
  (``graph_provider.apply_label_policy``). The committed defaults are not touched.
- only the 50 T76 videos materialized (``materialize``: no other video's rows or transcript
  are written);
- the run order in ``order.json`` (gold-MISINFO videos first, then the rest, each in the
  seeded order; lead's instruction relayed by the coordinator 2026-11-29 ~17:40 UTC);
- before each video, the budget left must cover that video's upper-bound estimate (T66's
  estimator, v2 prompt sizes), else the run stops;
- the abort rule: if either of the first 2 videos errors or falls back (graph fallback, any
  model fallback, any refusal stop_reason, any node error other than guardrail/repair notes,
  any failed find-the-study lookup) the whole run stops;
- refusals are observed by wrapping the Anthropic SDK's ``Messages.create`` in this process
  (records ``stop_reason``; no behaviour change).

Never used for tuning. Subcommands, run from ``backend/``:

    python ../evals/reports/T76/run_t76.py materialize --out <dir>
    python ../evals/reports/T76/run_t76.py check --data <dir>      # no model calls
    python ../evals/reports/T76/run_t76.py run --data <dir> --max-usd 30 --approved-by lead --live
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

HARD_CAP_USD = 30.0
ROUTING_FILE = HERE / "routing_t76.yaml"
VIDEOS_DIR = HERE / "videos"
EXPECTED_SWITCHES = {
    "KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED": True, "THIN_CONTRADICTION_RULE": False,
    "ANALYSIS_INCOMPLETE_RULE": True, "CONTEXT_MISMATCH_RULE": True, "CLAIM_CONTEXT": True,
    "RETRIEVAL_V2": True, "VERIFY_V5": True, "CLAIM_SELECTION": True, "CENTRAL_AGGREGATION": True,
}
EXPECTED_PROMPTS = {"extract_claims": "extract_v6", "analyze_stance": "stance_v3", "verify_claims": "verify_v5"}
BENIGN_ERROR_PREFIXES = ("guardrail:", "repair requested")
REFUSALS: list[dict] = []


def _t66():
    spec = importlib.util.spec_from_file_location("run_t66", REPO / "evals/reports/T66/run_t66.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.VIDEOS_DIR = VIDEOS_DIR  # never write into T66's results
    mod.HERE = HERE
    return mod


def order() -> dict:
    return json.loads((HERE / "order.json").read_text())


# ------------------------------------------------------------------ materialize (50 videos only)


def materialize(t66, out: Path) -> dict:
    keep = set(order()["seeded_order"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "videos.csv").write_text(t66._filter_csv(t66._git_show("videos.csv"), lambda r: r["video_id"] in keep))
    (out / "claims.csv").write_text(t66._filter_csv(t66._git_show("claims.csv"), lambda r: r["video_id"] in keep))
    (out / "reference_citations.csv").write_text(
        t66._filter_csv(t66._git_show("reference_citations.csv"), lambda r: r.get("video_id") in keep))
    (out / "transcripts").mkdir(exist_ok=True)
    for vid in sorted(keep):
        (out / "transcripts" / f"{vid}.json").write_text(t66._git_show(f"transcripts/{vid}.json"))
    return {"golden_ref": t66.GOLDEN_REF, "videos": len(keep), "dir": str(out)}


def load(data: Path):
    from app.evaluation.dataset import load_dataset

    ds = load_dataset(data, version=f"golden@{'92a731e'}+T76-50", name="golden-T76")
    ids = {v.video_id for v in ds.videos + ds.excluded}
    assert ids == set(order()["seeded_order"]), "the copy holds other videos than the 50"
    return ds


# ------------------------------------------------------------------ run-local label_policy v2


def override_routing() -> None:
    from app.core.routing import config as rc

    if not hasattr(rc, "_T76_ORIGINAL_LOAD"):
        rc._T76_ORIGINAL_LOAD = rc.load_routing
        rc.load_routing = lambda path=None: rc._T76_ORIGINAL_LOAD(ROUTING_FILE)


def effective_config() -> dict:
    """Apply v2 through the existing mechanism and read back what the graph will use."""
    from app.core.graph import routing as rt
    from app.core.inference.providers.graph_provider import apply_label_policy
    from app.core.routing.config import load_routing

    routing = load_routing()
    applied = apply_label_policy(routing)
    live = rt.current_label_policy()
    prompts = {k: v.prompt for k, v in routing.steps.items()}
    models = {k: v.model for k, v in routing.steps.items()}
    problems = []
    if routing.label_policy != "v2":
        problems.append(f"label_policy is {routing.label_policy!r}")
    for k, want in EXPECTED_SWITCHES.items():
        if live.get(k) != want:
            problems.append(f"{k} = {live.get(k)!r}, want {want!r}")
    for k, want in EXPECTED_PROMPTS.items():
        if prompts.get(k) != want:
            problems.append(f"{k} routes to {prompts.get(k)!r}, want {want!r}")
    return {"label_policy": routing.label_policy, "applied": applied, "live_switches": live,
            "prompts": prompts, "models": models, "matching_policy": rt.matching_label_policy(),
            "routing_versions": routing.versions(), "problems": problems}


def instrument_refusals() -> None:
    from anthropic.resources.messages import Messages

    if getattr(Messages.create, "_t76", False):
        return
    orig = Messages.create

    def create(self, *a, **kw):
        resp = orig(self, *a, **kw)
        if getattr(resp, "stop_reason", None) == "refusal":
            sd = getattr(resp, "stop_details", None)
            REFUSALS.append({"model": kw.get("model"), "category": getattr(sd, "category", None)})
        return resp

    create._t76 = True
    Messages.create = create


# ------------------------------------------------------------------ checks per video


def degraded_signals(rec: dict, refusals: list[dict]) -> list[str]:
    out = []
    if rec["status"] != "finished":
        out.append(f"status {rec['status']}: {rec.get('fallback_reason')}")
    for c in rec.get("model_calls") or []:
        if isinstance(c, dict) and c.get("fallback_used"):
            out.append(f"model fallback on {c.get('step')}: {c.get('fallback_reason')}")
    for r in refusals:
        out.append(f"refusal on {r['model']} ({r['category']})")
    for e in (rec.get("state") or {}).get("errors") or []:
        msg = str(e.get("message") or "")
        if not msg.startswith(BENIGN_ERROR_PREFIXES):
            out.append(f"node error {e.get('node')}: {msg[:160]}")
    blob = json.dumps(rec.get("state") or {})
    n_lookup = blob.count('"outcome": "error"')
    if n_lookup:
        out.append(f"find-study lookup errors: {n_lookup}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("materialize"); m.add_argument("--out", required=True)
    c = sub.add_parser("check"); c.add_argument("--data", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", required=True)
    r.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--approved-by", required=True)
    r.add_argument("--live", action="store_true")
    a = ap.parse_args(argv)
    override_routing()  # before anything builds a graph
    t66 = _t66()
    if a.cmd == "materialize":
        print(json.dumps(materialize(t66, Path(a.out)), indent=2))
        return 0
    ds = load(Path(a.data))
    eff = effective_config()
    est = t66.estimate(ds)
    if a.cmd == "check":
        print(json.dumps({"effective": eff, "estimate_total_upper": est["total_upper_usd"],
                          "estimate_total_expected": est["total_expected_usd"],
                          "per_video": {v: est["per_video"].get(v) for v in order()["run_order"]},
                          "dataset_hash": ds.hash, "excluded": [v.video_id for v in ds.excluded]}, indent=2))
        return 0 if not eff["problems"] else 3
    if eff["problems"]:
        print("STOP: effective config does not match label_policy v2:", eff["problems"])
        return 3
    if not a.live or not (0 < a.max_usd <= HARD_CAP_USD) or not os.environ.get("EVAL_ANTHROPIC_API_KEY"):
        print("refused: needs --live, --max-usd in (0, 30] and EVAL_ANTHROPIC_API_KEY")
        return 2
    instrument_refusals()
    (HERE / "effective_config.json").write_text(json.dumps(eff, indent=2))
    (HERE / "estimate.json").write_text(json.dumps(est, indent=2))
    VIDEOS_DIR.mkdir(exist_ok=True)

    run_order = order()["run_order"]
    done = {}
    for p in VIDEOS_DIR.glob("*.json"):
        rec = json.loads(p.read_text())
        done[rec["video_id"]] = rec["status"]
    prior_spent = sum(json.loads(p.read_text()).get("cost_usd") or 0 for p in VIDEOS_DIR.glob("*.json"))
    system, guard, flags, routing = t66.build_system(a.max_usd, prior_spent)
    system.reserve = 0.0  # replaced by the per-video upper-bound check below
    assert routing.label_policy == "v2"
    by_id = {v.video_id: v for v in ds.videos + ds.excluded}
    log = {"approved_by": a.approved_by, "cap_usd": a.max_usd, "started": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
           "pipeline_version": system.versions()["pipeline_version"], "videos": [], "stop": None}
    logp = HERE / "run_log.json"
    if logp.exists():
        old = json.loads(logp.read_text())
        log["videos"] = old.get("videos", [])
    position = len([v for v in run_order if v in done])
    for vid in run_order:
        if vid in done:
            continue
        upper = est["per_video"][vid]["upper_usd"]
        left = guard.cap_usd - guard.spent_usd
        if flags["billing"]:
            log["stop"] = f"billing error: {flags['billing']}"; break
        if left < upper:
            log["stop"] = f"budget: ${left:.2f} left < {vid} upper-bound ${upper:.2f}"; break
        n_ref = len(REFUSALS)
        print(f"[{time.strftime('%H:%M:%S')}] {vid} start, spent ${guard.spent_usd:.2f}, upper ${upper:.2f}", flush=True)
        err = None
        try:
            system.predict(ds.inputs[vid])
        except t66.StopRun as exc:
            err = f"StopRun: {exc}"
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        path = VIDEOS_DIR / f"{vid}.json"
        if path.exists():
            rec = json.loads(path.read_text())
        else:
            rec = {"video_id": vid, "status": "errored", "cost_usd": None, "state": {}}
        if err and rec.get("status") == "finished":
            rec["status"] = "errored"
        refusals = REFUSALS[n_ref:]
        signals = degraded_signals(rec, refusals)
        rec["t76"] = {"run_position": position + 1, "upper_usd": upper, "error": err, "refusals": refusals,
                      "degraded_signals": signals, "label_policy": "v2"}
        path.write_text(json.dumps(rec, indent=1, default=str))
        t66.write_spend(guard, flags)
        position += 1
        log["videos"].append({"video_id": vid, "position": position, "status": rec["status"],
                              "label": rec.get("label"), "cost_usd": rec.get("cost_usd"), "signals": signals, "error": err})
        logp.write_text(json.dumps(log, indent=2))
        print(f"  -> {rec['status']} {rec.get('label')} ${rec.get('cost_usd')} signals={signals}", flush=True)
        if flags["billing"]:
            log["stop"] = f"billing error: {flags['billing']}"; break
        if rec["status"].startswith("not_run"):
            log["stop"] = f"{vid}: {rec['status']}"; break
        if position <= 2 and signals:
            log["stop"] = f"ABORT: video {position} ({vid}) errored or fell back: {signals}"; break
    else:
        log["stop"] = log["stop"] or "all videos run"
    log["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    log["spend"] = {**guard.summary(), "billing_error": flags["billing"]}
    logp.write_text(json.dumps(log, indent=2))
    t66.write_spend(guard, flags)
    print(json.dumps({"stop": log["stop"], "spend": log["spend"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
