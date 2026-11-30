"""T84 (gate): with ``routing.RETRIEVAL_V4`` off, output is byte-identical to before T84.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout of
the base (origin/langgraph-build) and compare the two outputs with ``cmp``; it uses only APIs that
exist in both trees (it never imports T84's modules).

1. T81's fingerprint parts (``t81_off_fingerprint.py``) except one: T75's full mocked graph runs
   (sample + v135, with the job result), the judge + review replay on T66's stored tune states, the
   routing hashes; T79's validation on T66/T78 tune states and the v5 verifier; T73's retrieval nodes
   on the 18 T66 states; the v2 path on every T78 state; the recall harness rows. LEFT OUT: T75's
   judge replay on golden states, which reads ``origin/data/t38-frozen-evidence``, a ``data/*``
   branch T84 may not fetch (lead's rule). The judge replay on T66's real states stays in.
2. The v3 path T84 extends (``RETRIEVAL_V2`` + ``CLAIM_CONTEXT`` + ``RETRIEVAL_V3`` on) over every
   T78 stored tune state: ``plan_retrieval``, one ``retrieve_evidence`` round against a fake PubMed
   that answers nothing (every bundle query, its depth, the trail, the errors), ``rerank_evidence``
   on the stored retrieved records.
3. The recall harness rows of the v3 configurations (``v3_ctx``, ``v3_ctx_depth50``).
4. The routing table as loaded: ``config_hash``, the pipeline-version ``routing_hash``, the step
   list and each step's route (``switch_routes`` must change none of them).

    python scripts/t84_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t84_off_fingerprint.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t81 = _load("t81fp", HERE / "t81_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
sha = t81.sha


def v3_retrieval_nodes() -> dict:
    from pydantic import TypeAdapter

    from app.core.graph import routing as r
    from app.core.graph.retrieval_nodes import make_retrieval_nodes
    from app.core.graph.state import PipelineState
    from app.core.retrieval.retriever import RetrievalResult

    class Empty:
        max_results = 20

        def __init__(self):
            self.calls = []

        def retrieve(self, q, max_results=None):
            self.calls.append([q, max_results])
            return RetrievalResult(query=q, records=[], pmids_found=0, network_requests=0)

    ta = TypeAdapter(PipelineState)
    old = r.RETRIEVAL_V2, r.CLAIM_CONTEXT, r.RETRIEVAL_V3
    r.RETRIEVAL_V2, r.CLAIM_CONTEXT, r.RETRIEVAL_V3 = True, True, True
    try:
        out = {}
        for vid, raw in t81.t78_states().items():
            st = ta.validate_python(raw)
            base = {"claims": st.get("claims") or [], "claim_contexts": st.get("claim_contexts") or {}}
            if st.get("video_topic") is not None:
                base["video_topic"] = st["video_topic"]
            fake = Empty()
            nodes = make_retrieval_nodes(fake)
            plan = nodes[r.PLAN_RETRIEVAL](dict(base))
            ret = nodes[r.RETRIEVE_EVIDENCE]({**base, **plan})
            rer = nodes[r.RERANK_EVIDENCE]({**base, "retrieved_evidence": st.get("retrieved_evidence") or {}})
            out[vid] = {"plan": sha(plan), "retrieve": sha(ret), "rerank": sha(rer), "calls": sha(fake.calls)}
        return {"t78_videos": len(out), "sha": sha(out), "per_video": out}
    finally:
        r.RETRIEVAL_V2, r.CLAIM_CONTEXT, r.RETRIEVAL_V3 = old


def v3_recall_rows() -> dict:
    from app.core.graph.state import EvidenceRecord
    from app.core.retrieval.retriever import RetrievalResult
    from app.evaluation.retrieval_recall import CONFIGS, ClaimCase, VideoCase, claim_result, run_video, switches

    class Fake:
        max_results = 20

        def retrieve(self, q, max_results=None):
            recs = [EvidenceRecord(evidence_id="ev_7", source="pubmed", pmid="7", title="Alcohol and cancer risk",
                                   abstract="cancer", publication_type=["Meta-Analysis"])] if "lcohol" in q else []
            return RetrievalResult(query=q, records=recs, pmids_found=len(recs), network_requests=0)

    from app.core.graph.state import ClaimContext, ContextItem

    ctx = ClaimContext(claim_id="c4", scope="universal", subject=ContextItem(text="alcohol", segment_ids=["t3"]),
                       outcome=ContextItem(text="cancer", segment_ids=["t4"]))
    vc = VideoCase("vX", "", [ClaimCase("vX", "c4", "There's no amount that's been shown to be protective.",
                                        "research_question", ["7"], "other_tune")], contexts={"c4": ctx})
    out = {}
    for name in ("v3_ctx", "v3_ctx_depth50"):
        with switches(CONFIGS[name]):
            out[name] = claim_result(vc.claims[0], run_video(vc, Fake()))
    return {"sha": sha(out)}


def routing_table() -> dict:
    from app.core.routing.config import load_routing
    from app.core.routing.version import routing_snapshot

    cfg = load_routing()
    return {"config_hash": cfg.config_hash(), "routing_hash": routing_snapshot(cfg)["hash"],
            "steps": sorted(cfg.steps), "versions": sha(cfg.versions()), "label_policy": cfg.label_policy}


def t66_judge_replay() -> dict:
    """T75's judge + review replay, on T66's stored tune states only (no frozen evidence)."""
    from pydantic import TypeAdapter

    from app.core.graph import judge as jg
    from app.core.graph import review_policy as rp
    from app.core.graph.state import PipelineState

    t75 = t81.t79.t75
    t67 = t75._load("t67fp", t75.BACKEND / "scripts" / "t67_label_rules_replay.py")
    adapter = TypeAdapter(PipelineState)
    out = {}
    for path in sorted((t75.BACKEND.parent / "evals" / "reports" / "T66" / "videos").glob("*.json")):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        state = t67.apply_t64_guard(adapter.validate_python(rec["state"]))
        final, errors = jg.judge(state)
        s = dict(state)
        s["final_result"] = final
        s.setdefault("validation_errors", [])
        d = rp.evaluate(s)
        out[rec["video_id"]] = sha({"final": final, "errors": [e.message for e in errors], "review": d.requires_review,
                                    "reasons": list(d.reasons), "fired": {k: list(v) for k, v in d.fired.items()}})
    return {"t66_videos": len(out), "sha": sha(out)}


def graph_runs() -> dict:
    """T75's full mocked graph runs (label_policy v1 applied as the service does)."""
    import app.tests.test_graph_integration as gi
    from app.core.graph import routing as r
    from app.core.inference.providers.graph_provider import apply_label_policy
    from app.core.routing.config import load_routing

    t75 = t81.t79.t75
    cfg = load_routing()
    assert cfg.label_policy == "v1"
    apply_label_policy(cfg)
    assert r.matching_label_policy() == "v1"
    out = {"sample": t75.t70.run_one("sample", gi.fusion()), "v135_008c97a3": t75.t70.run_one("v135", t75.t70.v135_fusion())}
    out["sample"]["job_result"] = t75.t74.job_result_sha("sample", gi.fusion())
    out["v135_008c97a3"]["job_result"] = t75.t74.job_result_sha("v135", t75.t70.v135_fusion())
    out["routing"] = t75.routing_fingerprints()
    return out


def main() -> int:
    from app.core.graph import routing as r

    assert not getattr(r, "RETRIEVAL_V4", False), "run with T84 off"
    import app.core.graph.retrieval_nodes as rn
    print(f"code under test: {rn.__file__}", file=sys.stderr)
    out = {"graph_runs": graph_runs(), "t66_judge_replay": t66_judge_replay(),
           "validation_tune_states": t81.t79.validation_fingerprints(),
           "verifier_v5": t81.t79.verifier_v5_fingerprints(),
           "t66_retrieval_nodes": t81.t73.t66_retrieval_nodes()["t66_retrieval_nodes"],
           "t78_v2_retrieval_nodes": t81.v2_retrieval_nodes(), "recall_harness_rows": t81.recall_harness_rows(),
           "t78_v3_retrieval_nodes": v3_retrieval_nodes(), "v3_recall_rows": v3_recall_rows(),
           "routing_table": routing_table(),
           "left_out": "T75 golden-state judge replay (needs origin/data/t38-frozen-evidence, a data/* branch)"}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
