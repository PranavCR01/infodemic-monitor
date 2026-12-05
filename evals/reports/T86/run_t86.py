"""T86: held-out baseline of the live (v1) system on 49 test-split videos.

Report-only script, not product code. Run from the repository root:

    python evals/reports/T86/run_t86.py dryrun                  # free: scope + cost estimate
    python evals/reports/T86/run_t86.py run --live --max-usd 50 --approved-by lead
    python evals/reports/T86/run_t86.py score                   # gold read for FINISHED videos only

Config is production as on langgraph-build: label_policy v1 (routing.yaml default), no
run-local overrides, no OCR input (speech transcript only, the T83 loader default),
NO_AUDIO_OUT_OF_SCOPE on (the graph returns CANNOT_RECOGNIZE out_of_scope:no_audio with
no model calls; such videos are recorded as out of scope, not scored, not errors).

Spend guard (CLAUDE.md rule 3; lead's HARD CAP $60, typed in this session 2026-11-30 across Anthropic + OpenAI):
- every model call goes through the routing experiment's SpendGuard (cap = --max-usd),
  plus find-the-study web-search fees; a refused call marks the video NOT RUN;
- before each video: stop if spent + max per-video cost seen so far > cap;
- abort if either of the first 2 videos errors, falls back to the single call, or has a
  model/refusal/degraded-node failure. The judge "explanation rejected; template used"
  fallback does not abort (lead, 2026-11-29); it is recorded per video. Both variants
  ("explanation rejected" and "explanation model call failed"; template used) count as
  that fallback, per the standing ruling restated by the orchestrator on 2026-11-30.

The test split is reserved: ``dryrun`` and ``run`` never read labels. ``score`` reads
the gold label only of the 49 sample videos that finished. Keys: Anthropic from
EVAL_ANTHROPIC_API_KEY, OpenAI through the environment proxy; never printed or written.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "backend"
DATA = REPO / "research" / "claim-level" / "dataset"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

# T76's seeded sample (seed 20261129), seeded order, v18 excluded (inspected in T76).
SAMPLE = ("v07,v13,v19,v20,v25,v28,v29,v30,v31,v32,v33,v35,v37,v38,v40,v41,v42,v52,v55,v61,v62,"
          "v63,v64,v66,v67,v72,v73,v74,v76,v77,v80,v82,v84,v91,v117,v118,v124,v126,v137,v149,v155,"
          "v157,v161,v165,v168,v170,v172,v174,v179").split(",")
VIDEOS_DIR = HERE / "videos"
BILLING_MARKERS = ("credit balance", "billing", "insufficient_quota", "payment")
OMIT = ("transcript_segments", "ocr_segments", "fused_segments")  # golden-set text stays in the golden set
EXEMPT_TEMPLATE = "template used"  # judge explanation fallback marker
EXEMPT_REJECTED = "explanation rejected"
ROUTINE = ("repair requested",)  # a retry the node asked for itself, not a fallback
LABELS = ("MISINFO", "NO_MISINFO", "DEBUNKING", "CANNOT_RECOGNIZE")
# T66 (v1, tune, 19 graph runs incl. v21's partial): real per-video cost, the dry-run prior.
T66_COSTS = [1.762264, 0.522927, 0.350135, 0.74192, 1.50036, 0.01268, 0.152709, 2.479389, 0.700085,
             2.25528, 2.39163, 2.087611, 3.065913, 0.527991, 1.246437, 0.35676, 0.778289, 0.448256, 1.528017]


def video_input(vid: str):
    from app.evaluation.dataset import transcript_input
    return transcript_input(DATA, vid)  # include_ocr=False: production inputs


def fusion_of(inp):
    return inp.fusion  # the shared loader's FusionResult, as every eval runner since T83


def in_scope(inp) -> bool:
    from app.core.extraction.speech_scope import has_usable_speech
    md = inp.fusion.metadata or {}
    return has_usable_speech(md.get("transcript_segments"), md.get("duration_seconds"))


BASE_SHA = "b395ffba46cd6403eb0989f67037b990ce8149c7"  # langgraph-build when eval/T86 branched; code under test


def git_sha() -> str:
    """Code under test: langgraph-build at BASE_SHA (eval/T86 adds only evals/reports/T86)."""
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    diff = subprocess.run(["git", "-C", str(REPO), "diff", "--name-only", BASE_SHA, "HEAD", "--", "backend", "frontend"],
                          capture_output=True, text=True).stdout.strip()
    assert not diff, f"eval/T86 changes product code vs {BASE_SHA}: {diff}"
    return BASE_SHA if head else BASE_SHA


# ------------------------------------------------------------------ dry run (free)


def dryrun(cap: float, seed: int = 20261130) -> dict:
    scope = {v: in_scope(video_input(v)) for v in SAMPLE}
    n = sum(scope.values())
    mean = sum(T66_COSTS) / len(T66_COSTS)
    rng = random.Random(seed)
    spends, fins = [], []
    for _ in range(10_000):  # the run's own stop rule applied to resampled T66 costs
        s = mx = 0.0
        k = 0
        for _i in range(n):
            if s + mx > cap:
                break
            c = rng.choice(T66_COSTS)
            s += c; mx = max(mx, c); k += 1
        spends.append(s); fins.append(k)
    spends.sort(); fins.sort()
    q = lambda xs, p: xs[int(p * (len(xs) - 1))]  # noqa: E731
    return {
        "paid_calls": 0, "sample": SAMPLE, "n_sample": len(SAMPLE),
        "out_of_scope_no_audio": [v for v, ok in scope.items() if not ok], "n_in_scope": n,
        "prior": "T66 real per-video cost under v1 (tune, n=19 incl. v21 partial)",
        "prior_mean_usd": round(mean, 3), "prior_max_usd": max(T66_COSTS),
        "expected_all_in_scope_usd": round(n * mean, 2),
        "t76_v2_reference_usd_per_video": 0.54,
        "note": "T76's $0.54/video was v2 (claim selection caps verified claims at 5) on 2 videos; v1 verifies every "
                "extracted claim, so T66's v1 mean is the better prior.",
        "simulated_under_cap": {"cap_usd": cap, "seed": seed, "resamples": 10_000,
                                "spend_p50": round(q(spends, .5), 2), "spend_p95": round(q(spends, .95), 2),
                                "finished_p5": q(fins, .05), "finished_p50": q(fins, .5), "finished_p95": q(fins, .95),
                                "p_all_in_scope_finish": round(sum(f == n for f in fins) / len(fins), 3)},
        "langgraph_build_sha": git_sha(),
    }


# ------------------------------------------------------------------ paid run


def classify_errors(state: dict) -> dict:
    errs = [e if isinstance(e, dict) else getattr(e, "model_dump", lambda: {"message": str(e)})()
            for e in (state.get("errors") or [])]
    out = {"template_rejected": [], "template_model_failed": [], "routine": [], "other": []}
    for e in errs:
        msg = str(e.get("message", ""))
        if EXEMPT_TEMPLATE in msg and EXEMPT_REJECTED in msg:
            out["template_rejected"].append(msg[:300])
        elif EXEMPT_TEMPLATE in msg:
            out["template_model_failed"].append(msg[:300])
        elif any(msg.startswith(r) for r in ROUTINE):
            out["routine"].append(msg[:300])
        else:
            out["other"].append(f"{e.get('node')}: {msg[:300]}")
    return out


def _jsonable(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return _jsonable(obj.model_dump(mode="json"))
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonable(v) for v in obj]
    if hasattr(obj, "value") and not isinstance(obj, (str, int, float)):
        return obj.value
    return obj


def run(cap: float) -> int:  # pragma: no cover - paid path
    from app.core.config import settings
    from app.core.graph import routing as gr
    from app.core.inference.providers.graph_provider import GraphProvider
    from app.core.retrieval.pubmed import PubMedClient, shared_rate_limiter
    from app.core.retrieval.references import ReferenceSearcher, load_reference_config
    from app.core.retrieval.references.snapshots import InMemorySnapshotStore
    from app.core.retrieval.retriever import EvidenceRetriever
    from app.core.routing.clients import default_clients
    from app.core.routing.config import load_routing
    from app.core.routing.router import ModelRouter
    from app.core.routing.version import analysis_version, routing_snapshot
    from app.core.schemas.pipeline import ClassificationResult, MisinfoLabel
    from app.evaluation.routing_experiment.cost import GuardedClient, SpendCapError, SpendGuard, experiment_pricing

    routing = load_routing()
    policy = gr.matching_label_policy()
    assert policy == "v1", f"live switches match label_policy {policy!r}, expected v1"
    assert gr.NO_AUDIO_OUT_OF_SCOPE and not gr.VERIFY_V6 and not gr.OCR_QUOTE_MATCH and not gr.RETRIEVAL_V3
    assert not getattr(gr, "RETRIEVAL_V4", False) and not getattr(gr, "RERANK_LLM", False)

    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    spend_path = HERE / "spend.json"
    prior = json.loads(spend_path.read_text()) if spend_path.exists() else {}
    guard = SpendGuard(cap_usd=cap, pricing=experiment_pricing(routing), spent_usd=prior.get("spent_usd", 0.0))
    for k, v in (prior.get("by_model") or {}).items():
        guard.by_model[k] = v
    flags = {"billing": None}

    class FeeGuardedClient(GuardedClient):
        def complete(self, model, request):
            if flags["billing"]:
                raise SpendCapError("stopped: billing error earlier")
            body = request.input if isinstance(request.input, dict) else {}
            max_fee = 0.01 * sum(int(t.get("max_uses") or 0) for t in body.get("tools") or []
                                 if isinstance(t, dict) and str(t.get("type", "")).startswith("web_search"))
            if max_fee and guard.spent_usd + max_fee > guard.cap_usd:
                guard.refused += 1; guard.exhausted = True
                raise SpendCapError(f"spend cap: web-search fees could cross ${guard.cap_usd:.2f}")
            try:
                resp = super().complete(model, request)
            except Exception as exc:
                if any(m in str(exc).lower() for m in BILLING_MARKERS):
                    flags["billing"] = f"{type(exc).__name__}: {str(exc)[:200]}"
                raise
            out = resp.output
            if max_fee and isinstance(out, dict):
                fee = 0.01 * int(out.get("web_search_requests") or len(out.get("web_queries") or []))
                guard.spent_usd += fee
                guard.by_model["web_search_fees"] = guard.by_model.get("web_search_fees", 0.0) + fee
            return resp

    clients = default_clients(anthropic_api_key=os.environ["EVAL_ANTHROPIC_API_KEY"],
                              openai_api_key="sk-proxy-injects-the-real-key",
                              timeout=settings.GRAPH_MODEL_TIMEOUT_SECONDS)
    router = ModelRouter(routing, {k: FeeGuardedClient(c, guard) for k, c in clients.items()})
    limiter = shared_rate_limiter(bool(settings.NCBI_API_KEY))
    retriever = EvidenceRetriever(
        PubMedClient(api_key=settings.NCBI_API_KEY, email=settings.NCBI_EMAIL, rate_limiter=limiter),
        None, max_results=settings.RETRIEVAL_MAX_RESULTS_PER_QUERY)
    references = ReferenceSearcher(load_reference_config(), snapshots=InMemorySnapshotStore(), rate_limiter=limiter)

    class NoFallback:  # the single call is not the system under test
        def classify(self, fusion):
            return ClassificationResult(label=MisinfoLabel.CANNOT_RECOGNIZE, confidence=0.0,
                                        explanation="graph fell back; single call not run (T86)",
                                        provider="none", model_used="none", latency_ms=0)

    graph = GraphProvider(caller=router, retriever=retriever, fallback=NoFallback(), references=references,
                          timeout_seconds=settings.GRAPH_TIMEOUT_SECONDS,
                          pipeline_version=analysis_version(settings.GRAPH_PIPELINE_VERSION, routing),
                          routing_snapshot=routing_snapshot(routing))

    def write_spend():
        spend_path.write_text(json.dumps({**guard.summary(), "billing_error": flags["billing"],
                                          "langgraph_build_sha": git_sha()}, indent=2))

    done = {p.stem: json.loads(p.read_text()) for p in VIDEOS_DIR.glob("*.json")}
    max_seen = max([d["cost_usd"] for d in done.values()] or [0.0])
    for idx, vid in enumerate(SAMPLE):
        if vid in done and done[vid]["status"] in ("finished", "out_of_scope_no_audio", "graph_fallback"):
            continue  # never pay twice
        if flags["billing"]:
            print(f"stop before {vid}: billing error"); break
        if guard.spent_usd + max_seen > cap:
            print(f"capped before {vid}: spent ${guard.spent_usd:.2f} + max/video ${max_seen:.2f} > ${cap:.2f}")
            break
        spent0, refused0 = guard.spent_usd, guard.refused
        t0 = time.perf_counter()
        fusion = fusion_of(video_input(vid))
        try:
            outcome = graph.run(fusion, job_id=f"t86-{vid}", video_id=vid,
                                video_duration_seconds=fusion.metadata.get("duration_seconds"))
            err = None
        except Exception as exc:  # noqa: BLE001
            outcome, err = None, f"{type(exc).__name__}: {str(exc)[:300]}"
        latency = int((time.perf_counter() - t0) * 1000)
        cost = guard.spent_usd - spent0
        st = dict((outcome.state if outcome else None) or {})
        errs = classify_errors(st)
        fr = _jsonable(st.get("final_result")) or {}
        if flags["billing"]:
            status = "not_run:billing"
        elif guard.refused > refused0:
            status = "not_run:budget_mid_video"
        elif err:
            status = "errored"
        elif outcome.fallback_used:
            status = "graph_fallback"
        elif "out_of_scope:no_audio" in json.dumps(fr, default=str) or "out_of_scope:no_audio" in str(st.get("review_reasons")):
            status = "out_of_scope_no_audio"
        else:
            status = "finished"
        seg_counts = {k: len(st.get(k) or []) for k in OMIT}
        for k in OMIT:
            st.pop(k, None)
        calls = _jsonable(outcome.model_calls) if outcome else []
        call_errors = [c for c in calls if isinstance(c, dict) and (c.get("error") or c.get("fallback_used"))]
        rec = {
            "video_id": vid, "order_index": idx, "status": status, "error": err,
            "pipeline": outcome.pipeline if outcome else None,
            "fallback_reason": outcome.fallback_reason if outcome else None,
            "label": outcome.classification.label.value if outcome else None,
            "requires_human_review": outcome.requires_human_review if outcome else None,
            "decision_rule": fr.get("decision_rule"), "misinfo_basis": fr.get("misinfo_basis"),
            "cost_usd": round(cost, 6), "latency_ms": latency,
            "template_fallback": bool(errs["template_rejected"] or errs["template_model_failed"]),
            "node_errors": errs, "model_call_errors": len(call_errors),
            "pipeline_version": outcome.pipeline_version if outcome else None,
            "langgraph_build_sha": git_sha(), "segment_counts_omitted": seg_counts,
            "model_calls": calls, "state": _jsonable(st),
        }
        (VIDEOS_DIR / f"{vid}.json").write_text(json.dumps(rec, indent=1, default=str))
        write_spend()
        max_seen = max(max_seen, cost)
        print(json.dumps({k: rec[k] for k in ("video_id", "status", "cost_usd", "template_fallback",
                                               "model_call_errors")} | {"spent": round(guard.spent_usd, 4)}), flush=True)
        if status.startswith("not_run"):
            break
        n_attempted = sum(1 for v in SAMPLE[: idx + 1] if (VIDEOS_DIR / f"{v}.json").exists())
        judge_call_errors = [c for c in call_errors if c.get("step") == "judge_explanation"]
        early_bad = (status in ("errored", "graph_fallback") or errs["other"]
                     or len(call_errors) > len(judge_call_errors))
        if n_attempted <= 2 and early_bad:
            print(f"ABORT: early video {vid} errored/fell back: {status} {errs['other'][:3]} "
                  f"{errs['template_model_failed'][:1]} call_errors={len(call_errors)}")
            (HERE / "ABORTED").write_text(f"{vid}: {status}\n")
            return 3
    write_spend()
    return 0


# ------------------------------------------------------------------ scoring (after the run)


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def macro_f1(pairs: list[tuple[str, str]]) -> float:
    classes = sorted({g for g, _ in pairs})  # classes present in gold
    f1s = []
    for c in classes:
        tp = sum(1 for g, s in pairs if g == c and s == c)
        fp = sum(1 for g, s in pairs if g != c and s == c)
        fn = sum(1 for g, s in pairs if g == c and s != c)
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * p * r / (p + r) if p + r else 0.0)
    return sum(f1s) / len(f1s) if f1s else float("nan")


def score(seed: int = 20261130, resamples: int = 10_000) -> dict:
    recs = {p.stem: json.loads(p.read_text()) for p in VIDEOS_DIR.glob("*.json")}
    finished = [v for v in SAMPLE if recs.get(v, {}).get("status") == "finished"]
    gold = {}
    with (DATA / "videos.csv").open() as fh:
        for row in csv.DictReader(fh):
            if row["video_id"] in finished:  # gold only for finished sample videos
                assert row["split"] == "test"
                gold[row["video_id"]] = row["video_level_label"]
    pairs = [(gold[v], recs[v]["label"]) for v in finished]
    n = len(pairs)
    k = sum(g == s for g, s in pairs)
    rng = random.Random(seed)
    boots = sorted(macro_f1([pairs[rng.randrange(n)] for _ in range(n)]) for _ in range(resamples)) if n else []
    per_class = {}
    for c in LABELS:
        tp = sum(1 for g, s in pairs if g == c and s == c)
        npred = sum(1 for _, s in pairs if s == c)
        ngold = sum(1 for g, _ in pairs if g == c)
        per_class[c] = {"precision": tp / npred if npred else None, "recall": tp / ngold if ngold else None,
                        "n_gold": ngold, "n_pred": npred}
    confusion = {g: {s: sum(1 for a, b in pairs if a == g and b == s) for s in LABELS} for g in LABELS}
    statuses = {v: recs[v]["status"] if v in recs else "not_run" for v in SAMPLE}
    costs = [recs[v]["cost_usd"] for v in finished]
    lo, hi = wilson(k, n)
    out = {
        "split": "test", "n_sample": len(SAMPLE),
        "counts": {s: list(statuses.values()).count(s) for s in sorted(set(statuses.values()))},
        "n_scored": n, "correct": k, "accuracy": k / n if n else None, "accuracy_wilson95": [lo, hi],
        "macro_f1": macro_f1(pairs) if n else None,
        "macro_f1_bootstrap95": [boots[int(.025 * (resamples - 1))], boots[int(.975 * (resamples - 1))]] if n else None,
        "bootstrap_seed": seed, "bootstrap_resamples": resamples,
        "per_class": per_class, "confusion_gold_x_system": confusion,
        "share_sent_to_review": sum(1 for v in finished if recs[v]["requires_human_review"]) / n if n else None,
        "cost_per_finished_video_mean": sum(costs) / n if n else None,
        "template_fallbacks": sum(1 for v in finished if recs[v]["template_fallback"]),
        "per_video": [{"video_id": v, "status": statuses[v], "gold": gold.get(v), "system": recs.get(v, {}).get("label"),
                       "decision_rule": recs.get(v, {}).get("decision_rule"),
                       "review": recs.get(v, {}).get("requires_human_review"),
                       "template_fallback": recs.get(v, {}).get("template_fallback"),
                       "cost_usd": recs.get(v, {}).get("cost_usd")} for v in SAMPLE],
    }
    (HERE / "scores.json").write_text(json.dumps(out, indent=2))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dryrun"); d.add_argument("--cap", type=float, default=50.0)
    r = sub.add_parser("run")
    r.add_argument("--live", action="store_true"); r.add_argument("--max-usd", type=float)
    r.add_argument("--approved-by")
    sub.add_parser("score")
    a = ap.parse_args(argv)
    if a.cmd == "dryrun":
        est = dryrun(a.cap)
        (HERE / "dryrun.json").write_text(json.dumps(est, indent=2))
        print(json.dumps(est, indent=2))
        return 0
    if a.cmd == "run":
        if not (a.live and a.max_usd and a.approved_by):
            print("refused: a paid run needs --live --max-usd <cap> --approved-by <name> (lead's direct approval)")
            return 2
        if a.max_usd > 60.0:
            print("refused: T86's hard cap is $60 (lead, typed in the T86 session 2026-11-30)"); return 2
        return run(a.max_usd)
    print(json.dumps(score(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
