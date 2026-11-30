"""T85 (gate): with ``routing.RERANK_LLM`` off, output is byte-identical to before T85.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout of
the base (origin/auto/T84 while #176 is unmerged, else origin/langgraph-build) and compare the two
outputs with ``cmp``. It uses only APIs that exist in both trees (it never imports T85's modules).

1. Every part of T84's gate (``t84_off_fingerprint.py``): T75's full mocked graph runs, the judge +
   review replay on T66's tune states, T79's validation and v5 verifier, T73's retrieval nodes on
   T66, the v2 and v3 paths on every T78 state, the recall harness rows, the routing table
   (``config_hash``, ``routing_hash``, steps and routes: a new ``switch_routes`` entry changes none).
   Same exclusion as T84: T75's golden-state judge replay (reads a ``data/*`` branch).
2. The v4 path T85 sits on (``RETRIEVAL_V2`` + ``CLAIM_CONTEXT`` + ``RETRIEVAL_V3`` + ``RETRIEVAL_V4``
   on), with a fixed, deterministic query writer, over every T78 stored tune state: ``plan_retrieval``,
   one ``retrieve_evidence`` round against a fake PubMed that answers nothing, and ``rerank_evidence``
   on the stored retrieved records (the node T85 changes).
3. The recall harness rows of the v4 configurations, with the same fixed writer.

    python scripts/t85_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t85_off_fingerprint.py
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


t84 = _load("t84fp", HERE / "t84_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
t81 = t84.t81
sha = t84.sha

WRITTEN = {"queries": [
    {"kind": "pico", "intervention": [{"mesh": "Plant Oils", "tiab": ["seed oils"]}],
     "outcome": [{"mesh": "Cardiovascular Diseases", "tiab": ["heart disease"]}], "population": []},
    {"kind": "synthesis", "intervention": [{"mesh": "Linoleic Acid", "tiab": ["omega-6 fatty acids"]}],
     "outcome": [{"mesh": None, "tiab": ["cardiovascular disease"]}], "population": []},
    {"kind": "opposite", "intervention": [{"mesh": "Alcohol Drinking", "tiab": ["alcohol"]}],
     "outcome": [{"mesh": "Neoplasms", "tiab": ["cancer"]}], "population": []},
]}


def fixed_writer(text, context=(), topic=None):
    from app.core.retrieval import query_v4 as qv4

    return qv4.WriterResult(status="ok", output=qv4.parse_output(WRITTEN), prompt="search_assist_v3",
                            model="claude-haiku-5-5")


def v4_retrieval_nodes() -> dict:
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
    names = ("RETRIEVAL_V2", "CLAIM_CONTEXT", "RETRIEVAL_V3", "RETRIEVAL_V4")
    old = {k: getattr(r, k) for k in names}
    for k in names:
        setattr(r, k, True)
    try:
        out = {}
        for vid, raw in t81.t78_states().items():
            st = ta.validate_python(raw)
            base = {"claims": st.get("claims") or [], "claim_contexts": st.get("claim_contexts") or {}}
            if st.get("video_topic") is not None:
                base["video_topic"] = st["video_topic"]
            fake = Empty()
            nodes = make_retrieval_nodes(fake, query_writer=fixed_writer)
            plan = nodes[r.PLAN_RETRIEVAL](dict(base))
            ret = nodes[r.RETRIEVE_EVIDENCE]({**base, **plan})
            rer = nodes[r.RERANK_EVIDENCE]({**base, "retrieved_evidence": st.get("retrieved_evidence") or {}})
            out[vid] = {"plan": sha(plan), "retrieve": sha(ret), "rerank": sha(rer), "calls": sha(fake.calls)}
        return {"t78_videos": len(out), "sha": sha(out), "per_video": out}
    finally:
        for k, v in old.items():
            setattr(r, k, v)


def v4_recall_rows() -> dict:
    from app.core.graph.state import ClaimContext, ContextItem, EvidenceRecord
    from app.core.retrieval.retriever import RetrievalResult
    from app.evaluation.retrieval_recall import CONFIGS, ClaimCase, VideoCase, claim_result, run_video, switches

    class Fake:
        max_results = 20

        def retrieve(self, q, max_results=None):
            recs = [EvidenceRecord(evidence_id=f"ev_{i}", source="pubmed", pmid=str(i), title=t, abstract="cancer",
                                   publication_type=[p])
                    for i, t, p in ((7, "Alcohol and cancer risk", "Meta-Analysis"),
                                    (8, "Alcohol drinking and breast cancer", "Randomized Controlled Trial"),
                                    (9, "Alcohol policy", "Journal Article"))] if "lcohol" in q else []
            return RetrievalResult(query=q, records=recs, pmids_found=len(recs), network_requests=0)

    ctx = ClaimContext(claim_id="c4", scope="universal", subject=ContextItem(text="alcohol", segment_ids=["t3"]),
                       outcome=ContextItem(text="cancer", segment_ids=["t4"]))
    vc = VideoCase("vX", "", [ClaimCase("vX", "c4", "There's no amount that's been shown to be protective.",
                                        "research_question", ["7", "8"], "other_tune")], contexts={"c4": ctx})
    out = {}
    for name in ("v4_ctx", "v4_ctx_pubmed_only", "v4_ctx_no_term_rerank", "v4_ctx_depth20"):
        with switches(CONFIGS[name]):
            out[name] = claim_result(vc.claims[0], run_video(vc, Fake(), query_writer=fixed_writer))
    return {"sha": sha(out)}


def main() -> int:
    from app.core.graph import routing as r

    assert not getattr(r, "RERANK_LLM", False), "run with T85 off"
    assert not getattr(r, "RETRIEVAL_V4", False), "run with T84 off"
    import app.core.graph.retrieval_nodes as rn
    print(f"code under test: {rn.__file__}", file=sys.stderr)
    out = {"graph_runs": t84.graph_runs(), "t66_judge_replay": t84.t66_judge_replay(),
           "validation_tune_states": t81.t79.validation_fingerprints(),
           "verifier_v5": t81.t79.verifier_v5_fingerprints(),
           "t66_retrieval_nodes": t81.t73.t66_retrieval_nodes()["t66_retrieval_nodes"],
           "t78_v2_retrieval_nodes": t81.v2_retrieval_nodes(), "recall_harness_rows": t81.recall_harness_rows(),
           "t78_v3_retrieval_nodes": t84.v3_retrieval_nodes(), "v3_recall_rows": t84.v3_recall_rows(),
           "t78_v4_retrieval_nodes": v4_retrieval_nodes(), "v4_recall_rows": v4_recall_rows(),
           "routing_table": t84.routing_table(),
           "left_out": "T75 golden-state judge replay (needs origin/data/t38-frozen-evidence, a data/* branch)"}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
