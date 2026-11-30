"""T73 (d): recall of gold-cited records in the kept pool, no model calls.

For each measured claim, the retrieval nodes (``plan_retrieval`` -> ``retrieve_evidence`` ->
``rerank_evidence``) run exactly as in the graph, round after round while the graph would
search again without a critic (a claim whose searches found nothing, within its budget). No
verifier and no critic run, so a critic's RETRIEVE_MORE round never happens: this measures the
first search the graph makes, which for most claims is the only one.

What is counted, per claim (gold-cited records are PMIDs in the golden ``claims.csv``):

- ``retrieved``: gold PMIDs anywhere in the claim's retrieved pool;
- ``kept``: gold PMIDs among the (at most 10) records the reranker passed on to the verifier.

Switches are set per configuration by ``switches`` (a context manager over ``routing``), and
restored afterwards. Gold-derived context (``gold_context``) is the only context the claims
get: the golden video's ``topic`` after its last "/" (parentheticals removed) as the claim's
``subject``. It is read from the video row, never from a claim's notes or cited evidence.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from app.core.graph import routing as rt
from app.core.graph.state import ClaimContext, ContextItem, GraphClaim

CONFIGS: dict[str, dict] = {
    # name: switches, and whether the v2 extra lexicon is used
    "v1": {"RETRIEVAL_V2": False, "CLAIM_CONTEXT": False},
    "v1_ctx": {"RETRIEVAL_V2": False, "CLAIM_CONTEXT": True},
    "v2": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": False},
    "v2_ctx": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True},
    "v2_ctx_v1lex": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "v1_lexicon": True},
    # T81: retrieval v3 (on top of v2 + context), and v3 with Tier 1 fetched 50 deep (measured, not adopted).
    "v3_ctx": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True},
    "v3_ctx_depth50": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "tier1_depth": 50},
    # T84: retrieval v4 on top of v3 + context (model-written searches; needs a query writer). ``v4_ctx`` is v4
    # as built; the others take one part away each (Europe PMC, rerank on the model's terms, 40-deep pools).
    "v4_ctx": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "RETRIEVAL_V4": True},
    "v4_ctx_pubmed_only": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "RETRIEVAL_V4": True,
                           "europepmc": False},
    "v4_ctx_no_term_rerank": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True,
                              "RETRIEVAL_V4": True, "rerank_with_terms": False},
    "v4_ctx_depth20": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "RETRIEVAL_V4": True,
                       "v4_depth": 20},
    # T85: two-stage rerank (needs a record judge) on v4 with and without Europe PMC, and the same with the
    # diversity guard off (same model answers: only code selection differs).
    "v4_ctx_llm": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "RETRIEVAL_V4": True,
                   "RERANK_LLM": True},
    "v4_ctx_pubmed_only_llm": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True,
                               "RETRIEVAL_V4": True, "europepmc": False, "RERANK_LLM": True},
    "v4_ctx_llm_no_guard": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True, "RETRIEVAL_V4": True,
                            "RERANK_LLM": True, "diversity_guard": False},
    "v4_ctx_pubmed_only_llm_no_guard": {"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True, "RETRIEVAL_V3": True,
                                        "RETRIEVAL_V4": True, "europepmc": False, "RERANK_LLM": True,
                                        "diversity_guard": False},
}


@contextlib.contextmanager
def switches(cfg: dict):
    from app.core.retrieval import query_v3 as qv3
    from app.core.retrieval import query_v4 as qv4
    from app.core.retrieval import question as qmod
    from app.core.retrieval import rerank_llm as rl

    saved = {k: getattr(rt, k) for k in ("RETRIEVAL_V2", "CLAIM_CONTEXT", "RETRIEVAL_V3", "RETRIEVAL_V4",
                                         "RERANK_LLM")}
    saved_rl = (rl.STAGE1_N, rl.DIVERSITY_GUARD)
    saved_lex = qmod._V2_PATTERNS
    saved_depth = qv3.TIER1_DEPTH
    saved_v4 = (qv4.V4_DEPTH, qv4.RERANK_WITH_TERMS, qv4.USE_EUROPEPMC)
    try:
        rt.RETRIEVAL_V2 = bool(cfg.get("RETRIEVAL_V2"))
        rt.CLAIM_CONTEXT = bool(cfg.get("CLAIM_CONTEXT"))
        rt.RETRIEVAL_V3 = bool(cfg.get("RETRIEVAL_V3"))
        rt.RETRIEVAL_V4 = bool(cfg.get("RETRIEVAL_V4"))
        rt.RERANK_LLM = bool(cfg.get("RERANK_LLM"))
        rl.STAGE1_N = int(cfg.get("stage1_n") or saved_rl[0])
        rl.DIVERSITY_GUARD = bool(cfg.get("diversity_guard", saved_rl[1]))
        qv4.V4_DEPTH = int(cfg.get("v4_depth") or saved_v4[0])
        qv4.RERANK_WITH_TERMS = bool(cfg.get("rerank_with_terms", saved_v4[1]))
        qv4.USE_EUROPEPMC = bool(cfg.get("europepmc", saved_v4[2]))
        if cfg.get("tier1_depth"):
            qv3.TIER1_DEPTH = int(cfg["tier1_depth"])
        if cfg.get("v1_lexicon"):
            from app.core.retrieval.mesh import _PATTERNS

            qmod._V2_PATTERNS = _PATTERNS
        yield
    finally:
        for k, v in saved.items():
            setattr(rt, k, v)
        qmod._V2_PATTERNS = saved_lex
        qv3.TIER1_DEPTH = saved_depth
        qv4.V4_DEPTH, qv4.RERANK_WITH_TERMS, qv4.USE_EUROPEPMC = saved_v4
        rl.STAGE1_N, rl.DIVERSITY_GUARD = saved_rl


def topic_subject(topic: str) -> str:
    t = (topic or "").split("/")[-1]
    return re.sub(r"\s+", " ", re.sub(r"\(.*?\)", " ", t)).strip()


def gold_context(claim_id: str, subject: str) -> Optional[ClaimContext]:
    if not subject:
        return None
    return ClaimContext(claim_id=claim_id, subject=ContextItem(text=subject, segment_ids=["gold_topic"]),
                        scope="specific")


def gold_pmids(supporting: str, contradicting: str) -> list[str]:
    out = []
    for x in f"{supporting};{contradicting}".split(";"):
        x = x.strip()
        if x.upper().startswith("PMID:") and x[5:].strip().isdigit():
            out.append(x[5:].strip())
    return list(dict.fromkeys(out))


@dataclass
class ClaimCase:
    video_id: str
    claim_id: str  # the id the measured claim has in the state
    text: str
    kind: str
    gold: list[str]
    group: str  # "t72" (the 18 T72/T66 videos) or "other_tune"
    gold_claim_id: str = ""
    verdict: str = ""


@dataclass
class VideoCase:
    video_id: str
    subject: str
    claims: list[ClaimCase]
    context_claims: list[tuple[str, str, str]] = field(default_factory=list)  # (id, text, kind), not measured
    # T81: a real run's T70 contexts (claim id -> ClaimContext, any scope) and video topic, used
    # instead of the gold-derived subject when given.
    contexts: Optional[dict] = None
    topic: Optional[object] = None


def run_video(case: VideoCase, retriever, *, budgets=rt.DEFAULT_BUDGETS, max_rounds: int = 5,
              query_writer=None, europepmc=None, record_judge=None) -> dict:
    """Run the retrieval nodes over one video's measured claims; return the final state.
    ``query_writer`` / ``europepmc`` (T84) and ``record_judge`` (T85) are passed to the nodes only
    when given."""
    from app.core.graph.retrieval_nodes import make_retrieval_nodes
    from app.core.retrieval.planning import QueryPlanner

    def gc(cid: str, text: str, kind: str, verify: bool) -> GraphClaim:
        return GraphClaim(claim_id=cid, claim_text=text, claim_category="other", source_segment_ids=["g"],
                          start_seconds=0.0, end_seconds=0.0, requires_verification=verify,
                          claim_kind=kind if kind in ("research_question", "fact_of_record") else "research_question")

    claims = [gc(c.claim_id, c.text, c.kind, True) for c in case.claims]
    claims += [gc(i, t, k, False) for i, t, k in case.context_claims]
    state: dict = {"claims": claims}
    if case.contexts is not None:
        ctxs = dict(case.contexts)
    else:
        ctxs = {c.claim_id: gold_context(c.claim_id, case.subject) for c in case.claims}
        ctxs = {k: v for k, v in ctxs.items() if v is not None}
    if ctxs and rt.CLAIM_CONTEXT:
        state["claim_contexts"] = ctxs
    if case.topic is not None and rt.CLAIM_CONTEXT:
        state["video_topic"] = case.topic
    extra = {k: v for k, v in (("query_writer", query_writer), ("europepmc", europepmc),
                               ("record_judge", record_judge)) if v is not None}
    nodes = make_retrieval_nodes(retriever, planner=QueryPlanner(), budgets=budgets, **extra)
    for _ in range(max_rounds):
        if not rt.claims_to_retrieve(state, budgets):
            break
        for name in (rt.PLAN_RETRIEVAL, rt.RETRIEVE_EVIDENCE, rt.RERANK_EVIDENCE):
            upd = nodes[name](state)
            errs = upd.pop("errors", [])
            state.update(upd)
            state["errors"] = [*state.get("errors", []), *errs]
    return state


def claim_result(case: ClaimCase, state: dict) -> dict:
    from app.core.retrieval.question import claim_relation
    from app.core.retrieval.rerank import classify_study, drift_factor
    from app.core.retrieval.tiers import evidence_tier

    cid = case.claim_id
    pool = {e.pmid for e in (state.get("retrieved_evidence") or {}).get(cid, []) if e.pmid}
    kept_recs = (state.get("reranked_evidence") or {}).get(cid, [])
    kept = [e.pmid for e in kept_recs if e.pmid]
    relation = claim_relation(case.text)
    drift_kept = [e.evidence_id for e in kept_recs if drift_factor(relation, e, classify_study(e)) < 1.0]
    tiers = (state.get("evidence_tiers") or {}).get(cid)
    tier1_kept = sum(1 for e in kept_recs if evidence_tier(e)[0] == 1)
    queries = [q for rnd in (state.get("search_trail") or {}).get(cid, []) for q in [rnd.pubmed_query] if q]
    v2q = [q.query for rnd in (state.get("retrieval_v2_trail") or {}).get(cid, []) for q in rnd.queries]
    plan = ((state.get("search_trail") or {}).get(cid) or [None])[0]
    v3 = ((getattr(plan, "plan", None) or {}).get("v3")) if plan is not None else None
    v4 = ((getattr(plan, "plan", None) or {}).get("v4")) if plan is not None else None
    return {
        "video": case.video_id, "claim": cid, "gold_claim": case.gold_claim_id, "group": case.group,
        "gold_verdict": case.verdict, "text": case.text, "gold": case.gold,
        "retrieved": [p for p in case.gold if p in pool], "kept": [p for p in case.gold if p in kept],
        "n_retrieved": len(pool), "n_kept": len(kept_recs),
        "rounds": int((state.get("retrieval_attempts") or {}).get(cid, 0)),
        "queries": v2q or queries, "relation": relation, "drift_kept": len(drift_kept),
        "tier1_kept": tier1_kept,
        "kept_titles": [f"{e.pmid or e.evidence_id} [{e.study_type}] {e.title[:110]}" for e in kept_recs],
        "abstracts_filled": list(tiers.abstracts_filled) if tiers else [],
        **({"v3": v3} if v3 is not None else {}),
        **({"v4": v4} if v4 is not None else {}),
    }


def summarize(rows: Sequence[dict]) -> dict:
    def agg(rs: Iterable[dict]) -> dict:
        rs = list(rs)
        g = sum(len(r["gold"]) for r in rs)
        return {"claims": len(rs),
                "any_gold_retrieved": sum(bool(r["retrieved"]) for r in rs),
                "any_gold_kept": sum(bool(r["kept"]) for r in rs),
                "gold_records": g,
                "gold_records_retrieved": sum(len(r["retrieved"]) for r in rs),
                "gold_records_kept": sum(len(r["kept"]) for r in rs),
                "record_recall_kept": round(sum(len(r["kept"]) for r in rs) / g, 3) if g else None,
                "causal_claims": sum(r["relation"] == "causal" for r in rs),
                "drift_records_kept_causal": sum(r["drift_kept"] for r in rs if r["relation"] == "causal"),
                "tier1_kept": sum(r["tier1_kept"] for r in rs)}

    groups = sorted({r["group"] for r in rows})
    return {"all": agg(rows), **{g: agg(r for r in rows if r["group"] == g) for g in groups}}


__all__ = ["CONFIGS", "ClaimCase", "VideoCase", "claim_result", "gold_context", "gold_pmids", "run_video",
           "summarize", "switches", "topic_subject"]
