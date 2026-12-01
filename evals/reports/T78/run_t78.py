"""T78: combined tune-split run of label_policy v2 (lead approved directly 2026-11-29, HARD CAP $30).

Built on the T66 runner (``evals/reports/T66/run_t66.py``: production graph wiring, every
provider client inside the routing experiment's ``SpendGuard``, web-search fees booked) and
T70's run-local routing override. Differences from T70's proposed runner:

- label_policy v2 as a RUN-LOCAL override: a routing config with ``label_policy: v2`` and the
  three v2 prompts (extract_v6, stance_v3, verify_v5), applied through
  ``graph_provider.apply_label_policy`` (which calls ``routing.apply_label_policy``). Nothing
  in config/routing.yaml or routing.py is changed; v1 stays shipped.
- inputs: the golden set as committed on langgraph-build (``research/claim-level/dataset``),
  only the 20 T78 videos are copied, each asserted ``split == "tune"``. No other video's
  transcript is opened; other CSV rows are dropped as they are read.
- order: v135 first, then T66's declared order, then v21.
- before each video the remaining budget must cover that video's upper-bound estimate, else
  the run stops. Upper bound = max(T66 estimator's upper bound under the v2 routing,
  1.5 x the video's T66 actual spend).
- the first 2 videos abort the run on any error or fallback: status not ``finished``, any
  model call with ``fallback_used``/``error`` or served by a model other than the one asked
  for, or any degraded node path (a ``NodeError`` other than a guardrail drop or a repair
  request). After the first 2, the same problems are recorded and the run continues.
- a credit/billing error stops the run at once. No retries.

Subcommands, run from ``backend/``:

    python ../evals/reports/T78/run_t78.py materialize --out <dir>
    python ../evals/reports/T78/run_t78.py preflight --data <dir>         # no model calls
    python ../evals/reports/T78/run_t78.py run --data <dir> --max-usd 30 --approved-by NAME --live   # PAID
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

HARD_CAP_USD = 30.0  # the lead's cap; the runner refuses anything larger
GOLDEN = REPO / "research" / "claim-level" / "dataset"
T66_DIR = REPO / "evals" / "reports" / "T66"
VIDEOS_DIR = HERE / "videos"
POLICY = "v2"
V2_PROMPTS = {"extract_claims": "extract_v6", "analyze_stance": "stance_v3", "verify_claims": "verify_v5"}
V2_SWITCHES_ON = ("RETRIEVAL_V2", "CLAIM_CONTEXT", "VERIFY_V5", "CLAIM_SELECTION", "CENTRAL_AGGREGATION")
FIRST_N_STRICT = 2
BENIGN_NODE_ERRORS = ("guardrail:", "repair requested:")


def _t66():
    spec = importlib.util.spec_from_file_location("run_t66", T66_DIR / "run_t66.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.VIDEOS_DIR = VIDEOS_DIR  # never write into T66's results
    mod.HERE = HERE
    return mod


def run_order() -> list[str]:
    t66_finished = {p.stem for p in (T66_DIR / "videos").glob("*.json")
                    if json.loads(p.read_text())["status"] == "finished"}
    declared = json.loads((T66_DIR / "order.json").read_text())["order"]
    middle = [v for v in declared if v in t66_finished]
    assert len(middle) == 18, middle
    return ["v135", *middle, "v21"]


# ------------------------------------------------------------------ inputs (tune only, 20 videos)


def materialize(out: Path) -> dict:
    want = set(run_order())
    out.mkdir(parents=True, exist_ok=True)

    def filt(name: str, check_split: bool = False) -> int:
        with open(GOLDEN / name, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            buf = io.StringIO()
            w = csv.DictWriter(buf, fieldnames=reader.fieldnames, lineterminator="\n")
            w.writeheader()
            n = 0
            for row in reader:
                if row.get("video_id") not in want:
                    continue  # any other video's row is dropped unread
                if check_split:
                    assert (row.get("split") or "").strip() == "tune", f"{row['video_id']} is not tune"
                w.writerow(row)
                n += 1
        (out / name).write_text(buf.getvalue(), encoding="utf-8")
        return n

    n_videos = filt("videos.csv", check_split=True)
    assert n_videos == len(want), f"expected {len(want)} tune rows, found {n_videos}"
    n_claims = filt("claims.csv")
    n_refs = filt("reference_citations.csv")
    (out / "transcripts").mkdir(exist_ok=True)
    for vid in sorted(want):
        shutil.copyfile(GOLDEN / "transcripts" / f"{vid}.json", out / "transcripts" / f"{vid}.json")
    return {"source": "research/claim-level/dataset (langgraph-build)", "videos": n_videos, "claims": n_claims,
            "reference_citations": n_refs, "dir": str(out)}


def load_20(data: Path):
    from app.evaluation.dataset import load_dataset

    ds = load_dataset(data, version="golden@langgraph-build+T78-20", name="golden-tune-T78")
    ids = {v.video_id for v in ds.videos}
    assert ids == set(run_order()), sorted(ids ^ set(run_order()))
    assert not ds.excluded, [v.video_id for v in ds.excluded]
    assert all(v.split == "tune" for v in ds.videos), "non-tune video loaded"
    return ds


# ------------------------------------------------------------------ the run-local v2 override


def v2_routing():
    from app.core.routing import config as rc

    base = rc._T78_ORIGINAL_LOAD() if hasattr(rc, "_T78_ORIGINAL_LOAD") else rc.load_routing()
    steps = dict(base.steps)
    for step, prompt in V2_PROMPTS.items():
        steps[step] = steps[step].model_copy(update={"prompt": prompt})
    return base.model_copy(update={"steps": steps, "label_policy": POLICY})


def switch_on() -> dict:
    """Patch load_routing for this process only and set the v2 switches through the
    production function. Returns what it applied."""
    from app.core.inference.providers import graph_provider as gp
    from app.core.routing import config as rc

    if not hasattr(rc, "_T78_ORIGINAL_LOAD"):
        rc._T78_ORIGINAL_LOAD = rc.load_routing
        rc.load_routing = lambda path=None: v2_routing()
    return gp.apply_label_policy(rc.load_routing())


def effective() -> dict:
    from app.core.graph import routing as rt
    from app.core.routing import config as rc

    r = rc.load_routing()
    return {"label_policy": r.label_policy, "matching_policy": rt.matching_label_policy(),
            "switches": rt.current_label_policy(),
            "prompts": {k: v.prompt for k, v in r.steps.items()},
            "models": {k: v.model for k, v in r.steps.items()}}


def check_effective(eff: dict) -> list[str]:
    bad = []
    if eff["label_policy"] != POLICY or eff["matching_policy"] != POLICY:
        bad.append(f"policy {eff['label_policy']}/{eff['matching_policy']} != {POLICY}")
    for s in V2_SWITCHES_ON:
        if eff["switches"].get(s) is not True:
            bad.append(f"{s} = {eff['switches'].get(s)}")
    for step, p in V2_PROMPTS.items():
        if eff["prompts"].get(step) != p:
            bad.append(f"{step} -> {eff['prompts'].get(step)} (want {p})")
    return bad


def committed_defaults_untouched() -> list[str]:
    import yaml

    from app.core.graph import routing as rt

    y = yaml.safe_load((BACKEND / "config" / "routing.yaml").read_text())
    bad = []
    if y.get("label_policy") != "v1":
        bad.append(f"routing.yaml label_policy = {y.get('label_policy')}")
    if rt.DEFAULT_LABEL_POLICY != "v1":
        bad.append("routing.DEFAULT_LABEL_POLICY changed")
    return bad


# ------------------------------------------------------------------ budget


def upper_bounds(t66, ds) -> dict[str, dict]:
    est = t66.estimate(ds)["per_video"]  # load_routing is patched: v2 prompt sizes
    out = {}
    for vid in run_order():
        p = T66_DIR / "videos" / f"{vid}.json"
        t66_cost = float(json.loads(p.read_text()).get("cost_usd") or 0.0) if p.exists() else 0.0
        out[vid] = {"estimator_upper_usd": est[vid]["upper_usd"], "expected_usd": est[vid]["expected_usd"],
                    "t66_cost_usd": round(t66_cost, 4),
                    "upper_usd": round(max(est[vid]["upper_usd"], 1.5 * t66_cost), 4)}
    return out


# ------------------------------------------------------------------ problems in a finished video


def problems(rec: dict) -> list[str]:
    out = []
    if rec["status"] != "finished":
        out.append(f"status {rec['status']} ({rec.get('fallback_reason')})")
    for c in rec.get("model_calls") or []:
        if c.get("fallback_used"):
            out.append(f"model fallback: {c['step']} -> {c.get('model')} ({c.get('fallback_reason')})")
        if c.get("error"):
            out.append(f"call error: {c['step']}: {str(c['error'])[:160]}")
        rm = c.get("response_model")
        if rm and c.get("model") and not str(rm).startswith(str(c["model"])):
            out.append(f"served by {rm}, asked {c['model']} ({c['step']})")
    for e in (rec.get("state") or {}).get("errors") or []:
        msg = str(e.get("message", ""))
        if not msg.startswith(BENIGN_NODE_ERRORS):
            out.append(f"degraded node path: {e.get('node')}: {msg[:160]}")
    return out


# ------------------------------------------------------------------ main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("materialize"); m.add_argument("--out", required=True)
    p = sub.add_parser("preflight"); p.add_argument("--data", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", required=True)
    r.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--approved-by", required=True)
    r.add_argument("--live", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "materialize":
        print(json.dumps(materialize(Path(a.out)), indent=2))
        return 0

    t66 = _t66()
    ds = load_20(Path(a.data))
    applied = switch_on()
    eff = effective()
    bad = check_effective(eff) + committed_defaults_untouched()
    ub = upper_bounds(t66, ds)
    pre = {"applied": applied, "effective": eff, "mismatches": bad, "order": run_order(),
           "dataset_hash": ds.hash, "upper_bounds": ub,
           "sum_upper_usd": round(sum(v["upper_usd"] for v in ub.values()), 2),
           "sum_expected_usd": round(sum(v["expected_usd"] for v in ub.values()), 2),
           "ncbi_api_key": bool(os.environ.get("NCBI_API_KEY"))}
    (HERE / "preflight.json").write_text(json.dumps(pre, indent=2))
    print(json.dumps({k: v for k, v in pre.items() if k != "upper_bounds"}, indent=2))
    if bad:
        print("STOP: effective configuration does not match T78:", bad)
        return 3
    if a.cmd == "preflight":
        return 0

    if not a.live or not (0 < a.max_usd <= HARD_CAP_USD) or not a.approved_by.strip() \
            or not os.environ.get("EVAL_ANTHROPIC_API_KEY"):
        print(f"refused: needs --live, --approved-by, 0 < --max-usd <= {HARD_CAP_USD}, EVAL_ANTHROPIC_API_KEY")
        return 2
    (HERE / "approval.json").write_text(json.dumps({"approved_by": a.approved_by, "max_usd": a.max_usd}, indent=2))
    VIDEOS_DIR.mkdir(exist_ok=True)
    system, guard, flags, routing = t66.build_system(a.max_usd, 0.0)
    assert routing.label_policy == POLICY and check_effective(effective()) == []
    by_id = dict(ds.inputs)  # VideoInput (video_id + fusion), as app.evaluation.runner passes
    log = {"order": run_order(), "videos": {}, "stopped": None}

    def save_log():
        log["spend"] = {**guard.summary(), "billing_error": flags["billing"]}
        (HERE / "run_log.json").write_text(json.dumps(log, indent=2))

    for i, vid in enumerate(run_order()):
        left = guard.cap_usd - guard.spent_usd
        need = ub[vid]["upper_usd"]
        if flags["billing"]:
            log["stopped"] = f"billing error before {vid}: {flags['billing']}"; break
        if left < need:
            log["stopped"] = f"budget: ${left:.2f} left < {vid} upper bound ${need:.2f}"; break
        system.reserve = need
        t0 = time.time()
        err = None
        try:
            system.predict(by_id[vid])
        except Exception as exc:  # noqa: BLE001  (StopRun or an unexpected crash)
            err = f"{type(exc).__name__}: {str(exc)[:300]}"
        path = VIDEOS_DIR / f"{vid}.json"
        rec = json.loads(path.read_text()) if path.exists() else None
        probs = problems(rec) if rec else [f"no state saved ({err})"]
        if err and rec:
            probs.append(f"exception: {err}")
        log["videos"][vid] = {"index": i, "status": rec["status"] if rec else "crashed",
                              "label": rec["label"] if rec else None,
                              "cost_usd": rec["cost_usd"] if rec else None, "problems": probs,
                              "wall_s": round(time.time() - t0, 1)}
        save_log()
        print(json.dumps({vid: log["videos"][vid], "spent": round(guard.spent_usd, 4)}), flush=True)
        if flags["billing"]:
            log["stopped"] = f"billing error during {vid}: {flags['billing']}"; break
        if i < FIRST_N_STRICT and probs:
            log["stopped"] = f"ABORT: early video {vid} (#{i + 1}) errored or fell back: {probs}"; break
        if rec and rec["status"].startswith("not_run"):
            log["stopped"] = f"{vid}: {rec['status']}"; break
    save_log()
    print(json.dumps({"stopped": log["stopped"], "spend": log["spend"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
