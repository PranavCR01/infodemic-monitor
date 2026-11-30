"""T88 (gate): with ``routing.CRITIC_MODE`` at its default ("on"), output is byte-identical to before T88.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout of the
base (origin/langgraph-build) and compare the two outputs with ``cmp``. It uses only APIs that exist in
both trees (it never reads ``CRITIC_MODE`` or anything else T88 adds).

1. Every part of T85's gate (``t85_off_fingerprint.py``): T75's full mocked graph runs (sample + v135,
   with the job result), the judge + review replay on T66's tune states, T79's validation and v5
   verifier, the retrieval nodes on T66 / T78, the recall harness rows and the routing table.
2. The critic node T88 changes, on every stored tune state of T66 (18) and T78 (20), with the stored
   critic results cleared:
   - a scripted model critic (``Scripted``: each answer is chosen from the claim's id, the video and the
     call count, so every decision, issue list and query list occurs) — requests, system prompts and
     results;
   - the same node a second time on its own output (claims routed back with REVISE / RETRIEVE_MORE at
     the stored revision and attempt counts, so the budget-exhausted notes appear);
   - the code-only critic (``caller=None``).
3. The critic's tool schema, the critic_v1 prompt bytes, and ``critic_eval`` with its offline callers.

    python scripts/t88_off_fingerprint.py                     # from backend/
    FP_BACKEND=/path/to/base/backend python scripts/t88_off_fingerprint.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t85 = _load("t85fp", HERE / "t85_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
t84, t81 = t85.t84, t85.t81
sha = t85.sha
REPO = HERE.parents[1]
T66_DIR = REPO / "evals" / "reports" / "T66" / "videos"

DECISIONS = ("APPROVE", "REVISE_VERIFICATION", "RETRIEVE_MORE", "ESCALATE")


def _h(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


class Scripted:
    """A deterministic stand-in for the critic model (``StepCaller``)."""

    def __init__(self, vid: str):
        self.vid = vid
        self.calls: list = []
        self.n: dict = {}

    def call(self, step, input, *, system=None):
        content = input["messages"][0]["content"]
        cid = content.split("Review the verdict on claim ", 1)[1].split(" ", 1)[0]
        self.n[cid] = self.n.get(cid, 0) + 1
        k = _h(self.vid, cid, self.n[cid])
        self.calls.append({"step": step, "input": input, "system": system})
        out = {"decision": DECISIONS[k % 4],
               "issues": [f"issue {i} on {cid}" for i in range(k % 3)],
               "suggested_queries": [f"query {cid} {i}" for i in range((k >> 3) % 3)],
               "requires_review": bool((k >> 5) % 2)}
        return SimpleNamespace(output=out, record=SimpleNamespace(model="fake-critic", prompt_version=None))


def _states() -> dict:
    from pydantic import TypeAdapter

    from app.core.graph.state import PipelineState

    ta = TypeAdapter(PipelineState)
    out = {}
    for p in sorted(T66_DIR.glob("*.json")):
        rec = json.loads(p.read_text())
        if rec.get("status") == "finished":
            out[f"T66/{rec['video_id']}"] = ta.validate_python(rec["state"])
    for vid, raw in t81.t78_states().items():
        out[f"T78/{vid}"] = ta.validate_python(raw)
    return out


def _dump(update: dict) -> dict:
    return {k: ({cid: c.model_dump(mode="json") for cid, c in v.items()} if k == "critic_results"
                else [e.model_dump(mode="json") for e in v]) for k, v in update.items()}


def critic_node_runs() -> dict:
    from app.core.graph import critic as cr

    out = {}
    for key, st in _states().items():
        base = dict(st)
        base["critic_results"] = {}
        caller = Scripted(key)
        node = cr.make_critique_verification(caller)
        first = node(base)
        again = dict(base)
        again.update(first)
        second = node(again)  # nothing changed since review: only claims with a new verdict are re-reviewed
        code_only = cr.make_critique_verification(None)(base)
        out[key] = {"first": sha(_dump(first)), "second": sha(_dump(second)),
                    "requests": sha(caller.calls), "n_calls": len(caller.calls),
                    "code_only": sha(_dump(code_only))}
    return {"states": len(out), "sha": sha(out), "per_state": out}


def critic_review_exhausted() -> dict:
    """``review_claim`` at the budget edge (revisions 1, attempts 3) on every T66 / T78 claim."""
    from app.core.graph import critic as cr

    out = {}
    for key, st in _states().items():
        claims = {c.claim_id: c for c in st.get("claims") or []}
        stances = st.get("stance_results") or {}
        rr = st.get("reranked_evidence") or {}
        rt = st.get("retrieved_evidence") or {}
        res = {}
        for cid, v in (st.get("verification_results") or {}).items():
            caller = Scripted(key + "/edge")
            r, errs = cr.review_claim(claims[cid], stances.get(cid), v, rr.get(cid, []), caller,
                                      "SYSTEM", "critic_v1", retrieved=rt.get(cid, []), attempts=3, revisions=1)
            res[cid] = [r.model_dump(mode="json"), [e.model_dump(mode="json") for e in errs], caller.calls]
        out[key] = sha(res)
    return {"sha": sha(out)}


def critic_static() -> dict:
    from app.core.graph import critic as cr
    from app.core.graph import critic_eval as ce

    examples = ce.load_examples()
    evals = {"code": sha(ce.run_examples(None, examples)),
             "oracle": sha(ce.run_examples(ce.OracleCaller(examples), examples)),
             "always": sha(ce.run_examples(ce.AlwaysChallengeCaller(), examples))}
    return {"tool": sha(cr.CRITIC_TOOL), "tool_choice": sha(cr.TOOL_CHOICE),
            "prompt_critic_v1": hashlib.sha256(cr.load_prompt("critic_v1").encode()).hexdigest(),
            "default_prompt_version": cr.DEFAULT_PROMPT_VERSION, "critic_eval": evals}


def main() -> int:
    import app.core.graph.critic as crm

    print(f"code under test: {crm.__file__}", file=sys.stderr)
    from app.core.graph import routing as r

    assert getattr(r, "CRITIC_MODE", "on") == "on", "run with CRITIC_MODE at its default"
    out = {"graph_runs": t84.graph_runs(), "t66_judge_replay": t84.t66_judge_replay(),
           "validation_tune_states": t81.t79.validation_fingerprints(),
           "verifier_v5": t81.t79.verifier_v5_fingerprints(),
           "t66_retrieval_nodes": t81.t73.t66_retrieval_nodes()["t66_retrieval_nodes"],
           "t78_v2_retrieval_nodes": t81.v2_retrieval_nodes(), "recall_harness_rows": t81.recall_harness_rows(),
           "t78_v3_retrieval_nodes": t84.v3_retrieval_nodes(), "v3_recall_rows": t84.v3_recall_rows(),
           "t78_v4_retrieval_nodes": t85.v4_retrieval_nodes(), "v4_recall_rows": t85.v4_recall_rows(),
           "routing_table": t84.routing_table(),
           "critic_node_runs": critic_node_runs(), "critic_review_exhausted": critic_review_exhausted(),
           "critic_static": critic_static(),
           "left_out": "T75 golden-state judge replay (needs origin/data/t38-frozen-evidence, a data/* branch)"}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
