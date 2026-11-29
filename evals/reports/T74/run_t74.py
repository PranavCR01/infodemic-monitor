"""T74: the PROPOSED paid tune-split run with verifier and stance v5 on. PROPOSE ONLY.

Nothing here spends money unless the lead approves the run and its cap directly. The run
is the T66 runner (``evals/reports/T66/run_t66.py``, the full production graph wiring,
every provider client inside the routing experiment's ``SpendGuard``) with two changes:

- ``routing.VERIFY_V5 = True`` before the graph is built (T70's CLAIM_CONTEXT stays as merged:
  off; for the combined phase-2 run set both and use the same prompts below);
- routing.yaml as merged, with ``analyze_stance`` on ``stance_v3`` and ``verify_claims`` on
  ``verify_v5`` (the prompts the switch requires; same models).

Subcommands, run from ``backend/``:

    python ../evals/reports/T74/run_t74.py materialize --out <dir>     # tune split only
    python ../evals/reports/T74/run_t74.py estimate --data <dir>       # no model calls
    python ../evals/reports/T74/run_t74.py run --data <dir> --max-usd X --approved-by NAME --live
        PAID. Refused unless --live, --approved-by and --max-usd are all given, --max-usd is
        at most HARD_CAP_USD, and EVAL_ANTHROPIC_API_KEY is set. Runs the proposed videos
        (T66's 18 finished videos) in T66's declared order. Each video's
        full state goes to ``videos/<id>.json``.

The test split is never read: ``materialize`` keeps tune rows only (T66's function).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

HARD_CAP_USD = 40.0  # the runner refuses any larger --max-usd; the lead sets the real cap
V5_PROMPTS = {"analyze_stance": "stance_v3", "verify_claims": "verify_v5"}
T66_DIR = REPO / "evals" / "reports" / "T66"


def _t66():
    spec = importlib.util.spec_from_file_location("run_t66", T66_DIR / "run_t66.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.VIDEOS_DIR = HERE / "videos"  # never write into T66's results
    mod.HERE = HERE  # run records go under T74/runs
    return mod


def v5_routing():
    """routing.yaml as merged, with the two v5 prompts (same models)."""
    from app.core.routing import config as rc

    base = rc._T74_ORIGINAL_LOAD() if hasattr(rc, "_T74_ORIGINAL_LOAD") else rc.load_routing()
    steps = dict(base.steps)
    for step, prompt in V5_PROMPTS.items():
        steps[step] = steps[step].model_copy(update={"prompt": prompt})
    return base.model_copy(update={"steps": steps})


def switch_on() -> None:
    """VERIFY_V5 on and every load_routing() returning the v5 routing."""
    from app.core.graph import routing as rt
    from app.core.routing import config as rc

    rt.VERIFY_V5 = True
    if not hasattr(rc, "_T74_ORIGINAL_LOAD"):
        rc._T74_ORIGINAL_LOAD = rc.load_routing
        rc.load_routing = lambda path=None: v5_routing()


def proposed_videos(t66) -> list[str]:
    finished = sorted(p.stem for p in (T66_DIR / "videos").glob("*.json"))
    order = json.loads((T66_DIR / "order.json").read_text())["order"]
    return [v for v in order if v in set(finished)]


def estimate(data: Path) -> dict:
    """No calls. The calibrated estimate is ``backend/scripts/t74_estimate.py`` (from T66's
    recorded per-call usage); this prints T66's own estimator with the v5 prompts for comparison."""
    t66 = _t66()
    ds = t66.load_tune(data)
    switch_on()
    return {"videos": proposed_videos(t66), "t66_estimator_v5_prompts": t66.estimate(ds),
            "routing": v5_routing().versions(), "dataset_hash": ds.hash}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("materialize"); m.add_argument("--out", required=True)
    e = sub.add_parser("estimate"); e.add_argument("--data", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", required=True)
    r.add_argument("--max-usd", type=float, required=True)
    r.add_argument("--approved-by", required=True, help="who approved this run and cap, as recorded in the queue")
    r.add_argument("--live", action="store_true", help="really call the models (paid)")
    r.add_argument("--reserve", type=float, default=2.5)
    a = ap.parse_args(argv)
    t66 = _t66()
    if a.cmd == "materialize":
        print(json.dumps(t66.materialize(Path(a.out)), indent=2))
        return 0
    if a.cmd == "estimate":
        print(json.dumps(estimate(Path(a.data)), indent=2))
        return 0
    if not a.live:
        print("refused: a paid run needs --live (and the lead's direct approval of the run and its cap)")
        return 2
    if not (0 < a.max_usd <= HARD_CAP_USD):
        print(f"refused: --max-usd must be in (0, {HARD_CAP_USD}]")
        return 2
    if not a.approved_by.strip() or not os.environ.get("EVAL_ANTHROPIC_API_KEY"):
        print("refused: --approved-by and EVAL_ANTHROPIC_API_KEY are required")
        return 2
    switch_on()
    (HERE / "videos").mkdir(exist_ok=True)
    (HERE / "approval.json").write_text(json.dumps({"approved_by": a.approved_by, "max_usd": a.max_usd}, indent=2))
    order = json.loads((T66_DIR / "order.json").read_text())
    # T66's run(): same order check, same guard, same NOT RUN rules; only our videos.
    order_path = HERE / "order.json"
    order_path.write_text(json.dumps(order, indent=2))
    return t66.main(["run", "--data", a.data, "--max-usd", str(a.max_usd), "--reserve", str(a.reserve),
                     "--order", str(order_path), "--only", *proposed_videos(t66)])


if __name__ == "__main__":
    raise SystemExit(main())
