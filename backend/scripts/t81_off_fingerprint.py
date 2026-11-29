"""T81 (gate): with ``routing.RETRIEVAL_V3`` off, output is byte-identical to before T81.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout of
the base (origin/langgraph-build) and compare; it uses only APIs that exist in both.

1. T79's harness unchanged (``t79_off_fingerprint.py``: T75's full mocked graph runs, judge
   replays and routing hashes; validation on T66 / T78 tune states; the v5 verifier).
2. T73's retrieval nodes over the 18 T66 stored states, switches as shipped (v1 retrieval).
3. The v2 retrieval path T81 extends, over every T78 stored tune state, with ``RETRIEVAL_V2`` and
   ``CLAIM_CONTEXT`` on (as T78 ran): ``plan_retrieval`` from the stored claims, contexts and
   topic; one ``retrieve_evidence`` round against a fake PubMed that answers every query with
   nothing (so every bundle query, the trail and the error list are fingerprinted, offline); and
   ``rerank_evidence`` on the stored retrieved evidence (real PubMed records).
4. The T73 recall harness's per-claim rows on a fixed fake answer set, v2 configuration.

    python scripts/t81_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t81_off_fingerprint.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t79 = _load("t79fp", HERE / "t79_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
t73 = _load("t73fp", HERE / "t73_off_fingerprint.py")
sha = t79.sha
T78_REF, T78_PATH = "origin/eval/T78", "evals/reports/T78/videos"


def t78_states() -> dict:
    names = subprocess.run(["git", "ls-tree", "--name-only", f"{T78_REF}:{T78_PATH}"], cwd=REPO,
                           capture_output=True, text=True, check=True).stdout.split()
    out = {}
    for n in sorted(names):
        rec = json.loads(subprocess.run(["git", "show", f"{T78_REF}:{T78_PATH}/{n}"], cwd=REPO,
                                        capture_output=True, text=True, check=True).stdout)
        out[rec["video_id"]] = rec["state"]
    return out


def v2_retrieval_nodes() -> dict:
    from pydantic import TypeAdapter

    from app.core.graph import routing as r
    from app.core.graph.retrieval_nodes import make_retrieval_nodes
    from app.core.graph.state import PipelineState
    from app.core.retrieval.retriever import RetrievalResult

    class Empty:
        max_results = 20

        def retrieve(self, q):
            return RetrievalResult(query=q, records=[], pmids_found=0, network_requests=0)

    ta = TypeAdapter(PipelineState)
    old = r.RETRIEVAL_V2, r.CLAIM_CONTEXT
    r.RETRIEVAL_V2, r.CLAIM_CONTEXT = True, True
    try:
        out = {}
        for vid, raw in t78_states().items():
            st = ta.validate_python(raw)
            base = {"claims": st.get("claims") or [], "claim_contexts": st.get("claim_contexts") or {}}
            if st.get("video_topic") is not None:
                base["video_topic"] = st["video_topic"]
            nodes = make_retrieval_nodes(Empty())
            plan = nodes[r.PLAN_RETRIEVAL](dict(base))
            ret = nodes[r.RETRIEVE_EVIDENCE]({**base, **plan})
            rer = nodes[r.RERANK_EVIDENCE]({**base, "retrieved_evidence": st.get("retrieved_evidence") or {}})
            out[vid] = {"plan": sha(plan), "retrieve": sha(ret), "rerank": sha(rer)}
        return {"t78_videos": len(out), "sha": sha(out), "per_video": out}
    finally:
        r.RETRIEVAL_V2, r.CLAIM_CONTEXT = old


def recall_harness_rows() -> dict:
    from app.core.graph.state import EvidenceRecord
    from app.core.retrieval.retriever import RetrievalResult
    from app.evaluation.retrieval_recall import CONFIGS, ClaimCase, VideoCase, claim_result, run_video, switches

    class Fake:
        max_results = 20

        def retrieve(self, q):
            recs = [EvidenceRecord(evidence_id="ev_7", source="pubmed", pmid="7", title="Semaglutide and stroke",
                                   abstract="stroke risk", publication_type=["Meta-Analysis"])] if "emaglutide" in q else []
            return RetrievalResult(query=q, records=recs, pmids_found=len(recs), network_requests=0)

    vc = VideoCase("vX", "semaglutide", [ClaimCase("vX", "c1", "reduce el riesgo de un derrame cerebral",
                                                    "research_question", ["7"], "other_tune")])
    out = {}
    for name in ("v1", "v2_ctx"):
        with switches(CONFIGS[name]):
            out[name] = claim_result(vc.claims[0], run_video(vc, Fake()))
    return {"sha": sha(out)}


def main() -> int:
    from app.core.graph import routing as r

    assert not getattr(r, "RETRIEVAL_V3", False), "run with T81 off"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        t79.main()
    t66 = t73.t66_retrieval_nodes()
    import app.core.graph.retrieval_nodes as rn
    print(f"code under test: {rn.__file__}", file=sys.stderr)
    out = {"t79_harness": json.loads(buf.getvalue()), "t66_retrieval_nodes": t66["t66_retrieval_nodes"],
           "t78_v2_retrieval_nodes": v2_retrieval_nodes(), "recall_harness_rows": recall_harness_rows()}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
