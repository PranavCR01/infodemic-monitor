"""T71: verify_claims, claude-opus-5-5 vs claude-sonnet-5-5 on verify_v3, PAIRED per item.

A thin driver over the T38 routing-experiment runner (app.evaluation.routing_experiment).
It reuses the runner's plan (``build_plan``: tune split only, frozen evidence), its live-run
checks (``check_live``), its fallback-free base config (``experiment_base``), its
``SpendGuard`` and its per-item node runner (``RUNNERS["verify_claims"]``: the production
verifier node plus the unproven guard). The one difference from ``live_run``: the stock
runner runs every item for candidate A, then every item for B, and drops a candidate
that the cap interrupts, so a capped run can leave nothing paired. Here each item runs on
both candidates before the next item (the order alternates per item), and at the cap the
run stops and keeps only the items both models finished.

Model choice is run-local (``evals/reports/T71/candidates_t71.yaml`` via
``--candidates``); ``config/routing.yaml`` is not read for routing changes, only for
prices and the base config, and is never written.

    # free: dry run with the runner's estimate (no client is built)
    python scripts/t71_verify_paired.py --frozen-evidence F --golden-dir G --out D
    # free: plumbing check with a mock client (no network)
    python scripts/t71_verify_paired.py ... --mock --max-usd 9
    # PAID (needs the lead's confirmation in this session)
    python scripts/t71_verify_paired.py ... --live --max-usd 9
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from app.core.routing.config import load_routing
from app.core.routing.router import ModelRouter, single_step_config
from app.evaluation.routing_experiment import cost as c
from app.evaluation.routing_experiment import experiment as ex
from app.evaluation.routing_experiment.frozen import FrozenEvidence
from app.evaluation.routing_experiment.golden import DirSource, TuneSet
from app.evaluation.routing_experiment.runners import RUNNERS, requests_for

STEP = "verify_claims"
REPO = Path(__file__).resolve().parents[2]
DEFAULT_CANDIDATES = REPO / "evals" / "reports" / "T71" / "candidates_t71.yaml"


def _mock_factory():
    from app.core.routing.mock import MockModelClient

    def responder(model, request):
        return {"verdict": "INSUFFICIENT_EVIDENCE", "supporting_evidence_ids": [],
                "contradicting_evidence_ids": [], "explanation": "mock", "limitations": []}

    return lambda: {"anthropic": MockModelClient(responder, input_tokens=6000, output_tokens=400)}


def _anthropic_factory():
    """Anthropic only: both candidates are Claude models. The runner's default factory also
    builds an OpenAI client, which fails without an OpenAI key. The key is read from the
    environment here and passed straight to the SDK; it is never logged or written."""
    import os

    from app.core.routing.clients import AnthropicModelClient

    key = os.environ.get("EVAL_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "")
    return {"anthropic": AnthropicModelClient(api_key=key)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--frozen-evidence", required=True)
    p.add_argument("--golden-dir", required=True)
    p.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    p.add_argument("--out", required=True)
    p.add_argument("--live", action="store_true", help="PAID calls (needs --max-usd)")
    p.add_argument("--mock", action="store_true", help="mock client, no network (plumbing check)")
    p.add_argument("--max-usd", type=float, default=None)
    p.add_argument("--limit", type=int, default=None, help="first N items only (mock checks)")
    a = p.parse_args(argv)

    routing = load_routing()
    cands = ex.load_candidates(a.candidates)
    tune = TuneSet(DirSource(Path(a.golden_dir)))
    frozen = FrozenEvidence.load(Path(a.frozen_evidence))
    plan = ex.build_plan(tune, cands, routing, steps=[STEP], frozen=frozen)
    items = plan.items[STEP][: a.limit] if a.limit else plan.items[STEP]
    est = ex.estimate(plan)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "estimate.json").write_text(json.dumps(est, indent=2))
    if not (a.live or a.mock):
        print(ex.render_markdown(est))
        return 0
    if a.live and a.mock:
        print("refused: --live and --mock together", file=sys.stderr)
        return 2
    try:
        ex.check_live(plan, live=True, max_usd=a.max_usd, est=est)
    except ex.LiveRunRefused as exc:
        print(f"refused before any call: {exc}", file=sys.stderr)
        return 2

    factory = _mock_factory() if a.mock else _anthropic_factory
    guard = c.SpendGuard(cap_usd=float(a.max_usd), pricing=dict(routing.pricing))
    clients = {name: guard.wrap(cl) for name, cl in factory().items()}
    base = ex.experiment_base(routing)
    order = list(cands.candidates[STEP])
    routers = {ex.candidate_key(cd): ModelRouter(single_step_config(base, STEP, cd.ref, cd.prompt), clients)
               for cd in order}
    run_item = RUNNERS[STEP]

    rows: list[dict] = []
    stopped = None
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for idx, item in enumerate(items):
        seq = order if idx % 2 == 0 else list(reversed(order))
        row = {"item_id": item.item_id, "gold": item.gold,
               "model_called": bool(requests_for(STEP, item, order[0].prompt)), "by_model": {}}
        cap_hit = False
        for cd in seq:
            key = ex.candidate_key(cd)
            router = routers[key]
            start = len(router.records)
            t0 = time.monotonic()
            try:
                output = run_item(router, item)
            except c.SpendCapError as exc:  # defensive: the node normally catches it
                output, cap_hit = None, True
                recs = router.records[start:]
                row["by_model"][cd.model] = {"pred": None, "error": f"spend_cap: {exc}"}
                break
            wall_ms = int((time.monotonic() - t0) * 1000)
            recs = router.records[start:]
            errs = [r.error for r in recs if r.error]
            if any("spend cap" in (e or "") for e in errs):
                cap_hit = True
            failed = bool(errs) or any(r.fallback_used for r in recs)
            row["by_model"][cd.model] = {
                "pred": None if failed else output,
                "raw_output": output,
                "calls": len(recs),
                "latency_ms": sum(r.latency_ms for r in recs),
                "wall_ms": wall_ms,
                "input_tokens": sum(r.input_tokens for r in recs),
                "output_tokens": sum(r.output_tokens for r in recs),
                "cost_usd": round(sum(r.cost_usd or 0.0 for r in recs), 6),
                "response_models": sorted({r.response_model for r in recs if r.response_model}),
                "errors": [e[:300] for e in errs],
            }
            if cap_hit:
                break
        complete = (not cap_hit) and len(row["by_model"]) == len(order)
        row["complete_pair"] = complete
        rows.append(row)
        if cap_hit or guard.exhausted:
            stopped = (f"stopped at the spend cap during item {idx + 1} of {len(items)} ({item.item_id}); "
                       f"${guard.spent_usd:.4f} of ${guard.cap_usd:.2f}")
            break
        if (idx + 1) % 10 == 0:
            print(f"[{idx + 1}/{len(items)}] spent ${guard.spent_usd:.4f}", file=sys.stderr, flush=True)

    result = {
        "task": "T71", "mode": "mock" if a.mock else "live", "split": "tune", "step": STEP,
        "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "candidates": [ex.candidate_key(cd) for cd in order], "golden": plan.golden,
        "evidence_mode": plan.evidence_mode, "items_planned": len(items),
        "items_complete_pairs": sum(r["complete_pair"] for r in rows),
        "spend": guard.summary(), "stopped": stopped, "estimate_expected_usd": est["total_expected_usd"],
        "estimate_upper_usd": est["total_upper_bound_usd"],
    }
    (out / "per_item.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    (out / "run.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 3 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
