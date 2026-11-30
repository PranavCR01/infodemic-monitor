"""T87: end-to-end TUNE run of the new retrieval stack (config A), reusing T66's runner.

Report-only helper. No product code, config or default is changed: every override below
is applied in this process only.

Run-local overrides (config A, confirmed by the lead in the T87 session, 2026-11-30):
  label_policy v1, then CLAIM_CONTEXT, RETRIEVAL_V2, RETRIEVAL_V3, RETRIEVAL_V4 and RERANK_LLM on,
  Europe PMC off (query_v4.USE_EUROPEPMC = False), extract_claims -> extract_v5, verify_claims ->
  verify_v4 (CLAIM_CONTEXT needs both). This is T85's measured ``v4_ctx_pubmed_only_llm``.
  Everything else is production: no OCR input (T83 loader default), NO_AUDIO_OUT_OF_SCOPE on,
  critic gpt-4o, the rest of routing.yaml as merged.

Budget: HARD CAP $25.00 (SpendGuard: Anthropic + OpenAI + web-search fees). Before each video,
stop when spent + the largest per-video cost so far would exceed the cap.
Abort: if either of the first 2 videos does not finish, or shows a graph fallback, a model-call
fallback or error, or a node error other than the judge's explanation-template fallback.
Rerank-llm lexical fallbacks (invalid batches) are recorded and reported, not an abort trigger.

From ``backend/``:
    python ../evals/reports/T87/run_t87.py check --data <tune copy>       # free: config + wiring, no calls
    python ../evals/reports/T87/run_t87.py run --data <tune copy> --max-usd 25
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
T66_DIR = HERE.parent / "T66"
spec = importlib.util.spec_from_file_location("run_t66", T66_DIR / "run_t66.py")
t66 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t66)  # also puts backend/ on sys.path

# T87 writes its own states and spend; T66's stay untouched.
t66.HERE = HERE
t66.VIDEOS_DIR = HERE / "videos"

PROMPT_OVERRIDES = {"extract_claims": "extract_v5", "verify_claims": "verify_v4"}
SWITCHES_ON = ("CLAIM_CONTEXT", "RETRIEVAL_V2", "RETRIEVAL_V3", "RETRIEVAL_V4", "RERANK_LLM")
JUDGE_TEMPLATE_MARKERS = ("template",)


def apply_overrides() -> dict:
    from app.core.graph import routing as r
    from app.core.retrieval import query_v4 as qv4
    from app.core.routing import config as rc

    r.apply_label_policy("v1")
    for s in SWITCHES_ON:
        setattr(r, s, True)
    qv4.USE_EUROPEPMC = False

    base_load = rc.load_routing

    def load_routing_t87(*a, **k):
        cfg = base_load(*a, **k)
        steps = dict(cfg.steps)
        for step, prompt in PROMPT_OVERRIDES.items():
            steps[step] = steps[step].model_copy(update={"prompt": prompt})
        return cfg.model_copy(update={"steps": steps})

    rc.load_routing = load_routing_t87
    cfg = load_routing_t87()
    return {
        "label_policy_base": "v1",
        "switches": {s: getattr(r, s) for s in (*SWITCHES_ON, "VERIFY_V5", "CLAIM_SELECTION", "CENTRAL_AGGREGATION",
                                                 "CONTEXT_MISMATCH_RULE", "NO_AUDIO_OUT_OF_SCOPE",
                                                 "KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED")},
        "europepmc": qv4.USE_EUROPEPMC,
        "routing": cfg.versions(),
        "switch_routes": {"search_assist": str(qv4.switch_route()), "rerank_llm": _rerank_route()},
    }


def _rerank_route():
    from app.core.retrieval import rerank_llm as rl
    return str(rl.switch_route())


def abort_reasons(rec: dict) -> list[str]:
    out = []
    if rec["status"] != "finished":
        out.append(f"status {rec['status']}")
    if rec.get("pipeline") != "graph" or rec.get("fallback_reason"):
        out.append(f"pipeline {rec.get('pipeline')} fallback {rec.get('fallback_reason')}")
    for m in rec.get("model_calls") or []:
        if m.get("step") == "judge_explanation":
            continue  # its failure is the explanation-template fallback: recorded, not an abort
        if m.get("fallback_used") or m.get("error"):
            out.append(f"model call {m.get('step')}: fallback={m.get('fallback_used')} error={str(m.get('error'))[:120]}")
    for e in (rec.get("state") or {}).get("errors") or []:
        node, msg = str(e.get("node")), str(e.get("message"))
        if node == "judge_classification" and any(t in msg.lower() for t in JUDGE_TEMPLATE_MARKERS):
            continue  # judge explanation-template fallback: recorded, not an abort
        out.append(f"node error {node}: {msg[:160]}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("check", "run"))
    ap.add_argument("--data", required=True)
    ap.add_argument("--max-usd", type=float, default=25.0)
    # Resume (lead, T87 session, after the OpenAI top-up): same cap; earlier spend counted; finished videos skipped;
    # the stop rule's "max per-video cost so far" seeded with the largest cost seen (incl. the unfinished v69).
    ap.add_argument("--already-spent", type=float, default=0.0)
    ap.add_argument("--seed-max", type=float, default=0.0)
    ap.add_argument("--log-name", default="run_log.json")
    a = ap.parse_args(argv)

    eff = apply_overrides()
    ds = t66.load_tune(Path(a.data), include_ocr=False)
    order = json.loads((HERE / "order.json").read_text())["order"]
    assert ds.hash == json.loads((HERE / "order.json").read_text())["dataset_hash"], "dataset hash differs from T66"
    assert order == t66.fixed_order(ds)[:18], "order is not T66's declared order"
    by_id = ds.inputs  # VideoInput (video_id + fusion), as run_evaluation passes it

    if a.cmd == "check":
        system, guard, flags, routing = t66.build_system(a.max_usd, 0.0)
        print(json.dumps({"effective_config": eff, "dataset_hash": ds.hash, "n_videos": len(order),
                          "routing_versions": routing.versions(), "guard_cap": guard.cap_usd}, indent=2, default=str))
        return 0

    (HERE / "effective_config.json").write_text(json.dumps(eff, indent=2, default=str))
    system, guard, flags, routing = t66.build_system(a.max_usd, a.already_spent)
    log = []
    max_cost = a.seed_max
    done = {p.stem for p in t66.VIDEOS_DIR.glob("*.json") if json.loads(p.read_text())["status"] == "finished"}
    stop_reason = None
    for i, vid in enumerate(order):
        if vid in done:
            continue  # a finished video is never paid for twice
        if guard.spent_usd + max_cost > a.max_usd:
            stop_reason = f"cap: spent ${guard.spent_usd:.2f} + max per-video ${max_cost:.2f} > ${a.max_usd:.2f} before {vid}"
            break
        system.reserve = 0.0
        try:
            system.predict(by_id[vid])
        except t66.StopRun as exc:
            log.append({"video_id": vid, "status": system.status.get(vid), "note": str(exc)})
            stop_reason = f"{vid}: {exc}"
            break
        except Exception as exc:  # noqa: BLE001
            log.append({"video_id": vid, "status": "error", "note": f"{type(exc).__name__}: {str(exc)[:300]}"})
            if i < 2:
                stop_reason = f"abort: {vid} raised {type(exc).__name__}"
                break
            continue
        rec = json.loads((t66.VIDEOS_DIR / f"{vid}.json").read_text())
        max_cost = max(max_cost, rec["cost_usd"])
        reasons = abort_reasons(rec)
        log.append({"video_id": vid, "status": rec["status"], "label": rec["label"], "cost_usd": rec["cost_usd"],
                    "spent_total": round(guard.spent_usd, 4), "abort_checks": reasons})
        print(json.dumps(log[-1]), flush=True)
        (HERE / a.log_name).write_text(json.dumps({"log": log, "stop_reason": stop_reason}, indent=1))
        if i < 2 and reasons:
            stop_reason = f"abort: {vid}: {reasons[:3]}"
            break
    t66.write_spend(guard, flags)
    (HERE / a.log_name).write_text(json.dumps({"log": log, "stop_reason": stop_reason,
                                                   "spend": guard.summary()}, indent=1, default=str))
    print(json.dumps({"stop_reason": stop_reason, "spend": guard.summary()}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
