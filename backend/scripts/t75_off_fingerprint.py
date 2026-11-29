"""T75 (gate): with ``label_policy: v1`` output is byte-identical to before T75.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout
of the base (origin/auto/T74, or origin/langgraph-build once #160 has merged) and compare; it
uses only APIs that exist in both. Fingerprinted:

1. T74's harness (``t74_off_fingerprint.py``, itself T70's): a full mocked graph run (no network,
   scripted models, recorded PubMed fixtures) on the suite's two-claim sample and on the v135
   008c97a3 production transcript: every model request, the final state, the classification,
   what persistence writes, the claim views and the full ``JobResultResponse``. In this tree it
   runs after ``apply_label_policy(v1)`` (what the production wiring now does at start-up).
2. The judge and review rule on every stored T66 state (18 tune videos, T64 guard re-applied
   as T67 / T72 do) and on the golden claims of every in-scope tune video (T67's input B): the
   full ``FinalClassification`` and review decision of each, one fingerprint per input set.
3. The routing hash, ``routing_snapshot`` and the config hash of ``config/routing.yaml``.

    python scripts/t75_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t75_off_fingerprint.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = Path(os.environ.get("FP_BACKEND") or HERE.parent)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t74 = _load("t74fp", HERE / "t74_off_fingerprint.py")  # sets sys.path to BACKEND (FP_BACKEND honoured)
t70 = t74.t70


def judge_fingerprints() -> dict:
    from pydantic import TypeAdapter

    from app.core.graph import judge as jg
    from app.core.graph import review_policy as rp
    from app.core.graph.state import PipelineState

    t67 = _load("t67fp", BACKEND / "scripts" / "t67_label_rules_replay.py")
    adapter = TypeAdapter(PipelineState)

    def run(state) -> dict:
        final, errors = jg.judge(state)
        s = dict(state)
        s["final_result"] = final
        s.setdefault("validation_errors", [])
        d = rp.evaluate(s)
        return {"final": final, "errors": [e.message for e in errors], "review": d.requires_review,
                "reasons": list(d.reasons), "fired": {k: list(v) for k, v in d.fired.items()}}

    t66 = {}
    for path in sorted((BACKEND.parent / "evals" / "reports" / "T66" / "videos").glob("*.json")):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        t66[rec["video_id"]] = run(t67.apply_t64_guard(adapter.validate_python(rec["state"])))
    gold, claims = t67.tune_rows()
    assert all(r["split"] == "tune" for r in gold.values())
    frozen = t67.load_frozen(None)
    cache = t67.evidence_cache()
    by_video: dict = {}
    for r in claims:
        by_video.setdefault(r["video_id"], []).append(r)
    golden, missing = {}, []
    for vid in sorted(v for v in gold if t67.in_scope(gold[v])):
        golden[vid] = run(t67.golden_state(vid, by_video.get(vid, []), frozen, cache, missing))
    return {"t66_states": t70.sha(t66), "t66_n": len(t66), "golden_claims": t70.sha(golden), "golden_n": len(golden),
            "t66_labels": {k: v["final"].classification.value for k, v in sorted(t66.items())}}


def routing_fingerprints() -> dict:
    from app.core.routing.config import load_routing
    from app.core.routing.version import routing_snapshot

    cfg = load_routing()
    snap = routing_snapshot(cfg)
    return {"routing_hash": snap["hash"], "snapshot": t70.sha(snap), "config_hash": cfg.config_hash()}


def main() -> int:
    import app.tests.test_graph_integration as gi
    from app.core.graph import routing as r

    policy = None
    if hasattr(r, "apply_label_policy"):  # this tree (T75); the base has no policy table
        from app.core.inference.providers.graph_provider import apply_label_policy
        from app.core.routing.config import load_routing

        cfg = load_routing()
        assert cfg.label_policy == "v1", "run with label_policy: v1"
        apply_label_policy(cfg)
        policy = r.matching_label_policy()
        assert policy == "v1"
    assert not getattr(r, "VERIFY_V5", False) and not getattr(r, "CLAIM_CONTEXT", False)
    assert not getattr(r, "CLAIM_SELECTION", False) and not getattr(r, "CENTRAL_AGGREGATION", False)
    out = {"sample": t70.run_one("sample", gi.fusion()), "v135_008c97a3": t70.run_one("v135", t70.v135_fusion())}
    out["sample"]["job_result"] = t74.job_result_sha("sample", gi.fusion())
    out["v135_008c97a3"]["job_result"] = t74.job_result_sha("v135", t70.v135_fusion())
    out["judge_replays"] = judge_fingerprints()
    out["routing"] = routing_fingerprints()
    out["label_policy_applied"] = policy
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
