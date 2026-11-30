"""Real ``plan_retrieval``, ``retrieve_evidence`` (T03, #31) and ``rerank_evidence``
(T05, #32) nodes (§6).

Both are deterministic code over ``app.core.retrieval``; no model is called unless the
caller injects a search assistant into the planner (§6 step 3), and then only when the
rules find no concept in a claim.

- ``plan_retrieval`` (owns ``retrieval_queries``) appends exactly one query per claim
  per round: the critic's suggestion when it asked for more evidence (sanitised, §15),
  otherwise the next rung of the planner's narrow-to-broad ladder that hasn't run.
- ``retrieve_evidence`` (owns ``retrieved_evidence`` and ``retrieval_attempts``) runs
  each claim's newest query, merges the records into what the claim already has
  (PMID/DOI dedup) and counts the round. A PubMed failure is recorded in ``errors`` and
  still counts as a round, so a dead PubMed can't loop a claim forever.
- ``rerank_evidence`` (owns ``reranked_evidence``) re-scores every claim's full
  retrieved set from scratch each round (deterministic, so re-running is idempotent):
  relevance and study type, papers below the relevance threshold dropped, at most 10
  kept (``app.core.retrieval.rerank``). If scoring a claim fails, the error is recorded
  and that claim falls back to its first 10 papers in PubMed's order, unscored. With an
  offline library injected (T12), a claim left with no paper that clears the threshold
  falls back to the library (owns ``library_evidence`` too).
- Authoritative references (T17, §6 "Trusted sources beyond PubMed"): with a
  ``ReferenceSearcher`` injected, ``retrieve_evidence`` also searches the allow-listed
  references for every claim whose ``claim_kind`` is ``fact_of_record``, once, in the
  claim's first round, alongside PubMed (not as a fallback). The ``ref_<hash>`` records
  join the claim's ``retrieved_evidence``, so citation checks, the judge and
  persistence treat them like papers. ``rerank_evidence`` passes the claim's kind to
  the reranker: references first for facts of record, studies first otherwise.
  Research questions never touch the references. A reference failure is recorded in
  ``errors`` and the claim goes on with PubMed.
- "How we searched" (T31): ``retrieve_evidence`` also owns ``search_trail``, one
  ``SearchRound`` per claim per round (the PubMed query run, hits, records after
  filters, whether it came from the cache, the references consulted, what the round
  added). It only observes: what is retrieved, merged and reranked is unchanged.
- Claim context (T70, switch ``routing.CLAIM_CONTEXT``, off): a claim with grounded,
  specific context is planned with it (``QueryPlanner.plan(claim_context=...)``): its
  exposure route / setting, population and condition become extra rungs run first, and
  the plan in the search trail records which. A universal claim is planned as stated.
- A study the video cites (T57, §6): after find_study, ``rerank_evidence`` offers every
  verified cited-study record one claim holds (find_study's, or the citation lookup's
  best) to the video's other claims. Their reranker and the T49 on-topic check decide
  whether each keeps it; ``shared_study_trail`` records what was offered, from which
  claim (``shared_from``) and the outcome. No model call, no web search
  (``app.core.graph.shared_study``).
- Retrieval v2 (T73, switch ``routing.RETRIEVAL_V2``, off): planning uses
  ``app.core.retrieval.question`` (the claim as a PICO question completed from its T70
  context, the bare claim words last); a claim's first round runs a bundle (Tier 1 review /
  guideline filter of the question and its core, the question, the claim words), later rounds
  the next rung at both tiers (``retrieval_v2_trail``); an injected fact-checker adds Tier 0
  (``fact_check.py``, not wired: off); the reranker scores against the question, demotes
  cause-vs-treatment drift and keeps up to 3 Tier 1 records; kept records without an abstract
  get one by EFetch (``abstracts.py``); ``evidence_tiers`` records each kept record's tier.
  With the switch off none of this runs and no v2 field is written.
- Retrieval v3 (T81, switch ``routing.RETRIEVAL_V3``, off; only with v2 on): planning uses
  ``app.core.retrieval.query_v3``. A universal claim's T70 subject / outcome may fill a side the
  claim leaves empty (never its population, exposure or amount), else the video topic's single
  intervention; free-text rungs that are stop words only, fragments or untranslated are not run
  (the plan's ``v3`` block records them and the referents used); a rebuilt rung (intervention AND
  the claim's leftover words) joins the first round; Tier 1 may fetch ``TIER1_DEPTH`` PMIDs (20).
  The reranker scores against the same v3 frame. Off: byte-identical (``t81_off_fingerprint.py``).

Use them by overriding the stubs:

    nodes = make_retrieval_nodes(retriever)
    graph = compile_graph(nodes, checkpointer=...)

The default graph keeps the stubs until the integration task (T11) wires these in.
"""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

from app.core.graph import claim_context as cx
from app.core.graph import routing as r
from app.core.graph.nodes import NodeFn
from app.core.graph.routing import Budgets, DEFAULT_BUDGETS
from app.core.graph.state import (
    FindStudyCandidate,
    FindStudyTrail,
    NodeError,
    PipelineState,
    ReferenceConsulted,
    SearchRound,
)
from app.core.graph.shared_study import share_cited_studies
from app.core.retrieval.abstracts import AbstractFiller
from app.core.retrieval.find_study import FindStudyStep
from app.core.retrieval.library.fallback import LibraryFallback, merge_library_evidence, should_fire
from app.core.retrieval.planning import QueryPlanner, SearchPlan
from app.core.retrieval.question import QuestionPlanner, V2Plan
from app.core.retrieval import query_v3 as qv3
from app.core.retrieval import query_v4 as qv4
from app.core.retrieval.query_v4 import QuestionPlannerV4
from app.core.retrieval.query_v3 import QuestionPlannerV3, referent_hint
from app.core.retrieval.pubmed import PubMedClient
from app.core.retrieval.references.search import ReferenceSearcher
from app.core.retrieval.rerank import MAX_EVIDENCE_PER_CLAIM, Reranker
from app.core.retrieval.rerank_llm import RerankLlmTrail, TwoStageReranker
from app.core.retrieval.retriever import EvidenceRetriever, _dedup_keys, merge_evidence
from app.core.retrieval.tiers import (
    EvidenceTier,
    EvidenceTierTrail,
    RetrievalV2Round,
    V2Query,
    evidence_tier,
)


def make_retrieval_nodes(
    retriever: EvidenceRetriever,
    planner: Optional[QueryPlanner] = None,
    budgets: Budgets = DEFAULT_BUDGETS,
    reranker: Optional[Reranker] = None,
    library: Optional[LibraryFallback] = None,
    references: Optional[ReferenceSearcher] = None,
    find_study: Optional[FindStudyStep] = None,
    fact_checker=None,
    abstract_filler: Optional[AbstractFiller] = None,
    query_writer=None,
    europepmc=None,
    record_judge=None,
) -> dict[str, NodeFn]:
    """``fact_checker`` (T73 Tier 0, e.g. ``fact_check.FactCheckClient``) and
    ``abstract_filler`` are used only with ``routing.RETRIEVAL_V2`` on; with it on and no
    filler given, one is built on the retriever's PubMed client. ``query_writer``
    (``query_v4.ModelQueryWriter``) and ``europepmc`` (``europepmc.EuropePmcSearcher``) are used
    only with ``routing.RETRIEVAL_V4`` on (T84); either may be None (v4 then runs without it).
    ``record_judge`` (``rerank_llm.RecordJudge``) is used only with ``routing.RERANK_LLM`` on (T85);
    None keeps the lexical result."""
    planner = planner or QueryPlanner()
    qplanner = QuestionPlanner(planner)
    qplanner3 = QuestionPlannerV3(planner)  # T81, used only with routing.RETRIEVAL_V3 on
    qplanner4 = QuestionPlannerV4(writer=query_writer, europepmc=europepmc is not None)  # T84, RETRIEVAL_V4 only
    if abstract_filler is None and getattr(retriever, "client", None) is not None:
        abstract_filler = AbstractFiller(retriever.client)

    def context_of(state: PipelineState) -> tuple[str, ...]:
        return tuple(c.claim_text for c in state.get("claims", []))

    def plan_for(state: PipelineState, claim) -> SearchPlan:
        hint = cx.planner_hint(cx.context_of(state, claim.claim_id))  # T70: empty unless the switch is on
        if hint:
            return planner.plan(claim.claim_text, claim_kind=claim.claim_kind, context=context_of(state),
                                claim_context=hint)
        return planner.plan(claim.claim_text, claim_kind=claim.claim_kind, context=context_of(state))

    def plan_v2(state: PipelineState, claim) -> V2Plan:
        if r.RETRIEVAL_V3:
            inner = plan_v3(qplanner3, state, claim, context_of(state))
        else:
            hint = cx.planner_hint(cx.context_of(state, claim.claim_id))
            inner = qplanner.plan(claim.claim_text, claim_kind=claim.claim_kind, context=context_of(state),
                                  claim_context=hint)
        if r.RETRIEVAL_V4:
            return plan_v4(qplanner4, state, claim, inner)
        return inner

    def plan_retrieval_v2(state: PipelineState) -> dict:
        queries = {cid: list(qs) for cid, qs in state.get("retrieval_queries", {}).items()}
        claims = {c.claim_id: c for c in state.get("claims", [])}
        critic = state.get("critic_results", {})
        v2trail = state.get("retrieval_v2_trail", {})
        for cid in r.claims_to_retrieve(state, budgets):
            already = queries.get(cid, [])
            ran = [*already, *(q.query for rnd in v2trail.get(cid, []) for q in rnd.queries)]
            c = critic.get(cid)
            suggestions = tuple(c.suggested_queries) if c is not None and c.decision.value == "RETRIEVE_MORE" else ()
            try:
                plan = plan_v2(state, claims[cid])
            except Exception:  # noqa: BLE001 - planning helpers are optional; rules-only plan
                plan = QuestionPlanner().plan(claims[cid].claim_text, claim_kind=claims[cid].claim_kind,
                                              context=context_of(state))
            q = qplanner.next_query(ran, suggestions, plan)
            if q is None:
                continue
            queries[cid] = [*already, q]
        return {"retrieval_queries": queries}

    def plan_retrieval(state: PipelineState) -> dict:
        if r.RETRIEVAL_V2:
            return plan_retrieval_v2(state)
        queries = {cid: list(qs) for cid, qs in state.get("retrieval_queries", {}).items()}
        claims = {c.claim_id: c for c in state.get("claims", [])}
        critic = state.get("critic_results", {})
        for cid in r.claims_to_retrieve(state, budgets):
            already = queries.get(cid, [])
            suggestions = ()
            c = critic.get(cid)
            if c is not None and c.decision.value == "RETRIEVE_MORE":
                suggestions = tuple(c.suggested_queries)
            try:
                plan = plan_for(state, claims[cid])
            except Exception:  # noqa: BLE001 - planning helpers are optional; rules-only plan
                plan = QueryPlanner().plan(claims[cid].claim_text, claim_kind=claims[cid].claim_kind,
                                           context=context_of(state))
            q = planner.next_query(claims[cid].claim_text, already, suggestions, plan=plan)
            if q is None:
                # Every rung has run (T50 d): no query is added and retrieve_evidence
                # records that the ladder ran out, instead of re-running one from cache.
                continue
            queries[cid] = [*already, q]
        return {"retrieval_queries": queries}

    def consulted_view(item) -> ReferenceConsulted:
        config = getattr(references, "config", None)
        source = config.source(item.source_id) if config is not None else None
        site = urlsplit(item.url).hostname if item.url else None
        if site is None and source is not None and source.allowed_hosts:
            site = source.allowed_hosts[0]
        return ReferenceConsulted(
            source_id=item.source_id, source_name=source.name if source else item.source_id,
            publisher=source.publisher if source else "", site=site, item=item.item,
            mode=item.mode, outcome=item.outcome, url=item.url)

    def retrieve_evidence(state: PipelineState) -> dict:
        if r.RETRIEVAL_V2:
            return retrieve_evidence_v2(state)
        evidence = {cid: list(recs) for cid, recs in state.get("retrieved_evidence", {}).items()}
        attempts = dict(state.get("retrieval_attempts", {}))
        trail = {cid: list(rounds) for cid, rounds in state.get("search_trail", {}).items()}
        errors: list[NodeError] = []
        claims = {c.claim_id: c for c in state.get("claims", [])}
        for cid in r.claims_to_retrieve(state, budgets):
            planned = state.get("retrieval_queries", {}).get(cid, [])
            first_round = attempts.get(cid, 0) == 0
            attempts[cid] = attempts.get(cid, 0) + 1
            evidence.setdefault(cid, [])
            before = len(evidence[cid])
            step: dict = {"round": attempts[cid]}
            claim = claims.get(cid)
            if (references is not None and first_round and claim is not None
                    and claim.claim_kind == "fact_of_record"):
                try:
                    found = references.search(claim.claim_text)
                except Exception as exc:  # noqa: BLE001 - recorded in state, not raised
                    errors.append(NodeError(
                        node=r.RETRIEVE_EVIDENCE, claim_id=cid, retryable=True,
                        message=f"reference search failed: {type(exc).__name__}: {exc}"[:500],
                    ))
                    step["reference_error"] = type(exc).__name__
                else:
                    evidence[cid] = merge_evidence(evidence[cid], found.records)
                    errors += [
                        NodeError(node=r.RETRIEVE_EVIDENCE, claim_id=cid,
                                  message=f"reference source degraded: {e}"[:500])
                        for e in found.errors
                    ]
                    try:  # the trail only observes: never let it fail the round
                        step["references"] = [consulted_view(i) for i in getattr(found, "consulted", [])]
                    except Exception:  # noqa: BLE001
                        step["references"] = []
                    step["reference_passages"] = len(found.records)
            plan: Optional[SearchPlan] = None
            if claim is not None:
                try:
                    plan = plan_for(state, claim)
                except Exception:  # noqa: BLE001 - the trail only observes
                    plan = None
            if first_round and plan is not None:
                step["plan"] = plan.describe()
            already_ran = [rnd.pubmed_query for rnd in trail.get(cid, []) if rnd.pubmed_query]
            if planned and planned[-1] in already_ran and len(planned) <= len(already_ran):
                # The plan ran out of new queries (T50 d): stop this claim's search and
                # say so, rather than re-running the same query from the cache.
                step["ladder_exhausted"] = True
                attempts[cid] = max(attempts[cid], budgets.max_retrieval_attempts)
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
                continue
            if not planned:
                why = plan.no_query_reason if plan is not None and plan.no_query_reason else None
                errors.append(NodeError(node=r.RETRIEVE_EVIDENCE, claim_id=cid,
                                        message="no query planned" + (f": {why}" if why else "")))
                if why:
                    step["ladder_exhausted"] = True  # nothing to search; recorded with the plan's reason
                    attempts[cid] = max(attempts[cid], budgets.max_retrieval_attempts)
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
                continue
            query = planned[-1]
            step["pubmed_query"] = query
            kind = plan.kind_of(query) if plan is not None else None
            step["query_kind"] = kind or ("critic" if plan is not None else None)
            try:
                result = retriever.retrieve(query)
            except Exception as exc:  # noqa: BLE001 - recorded in state, not raised
                errors.append(
                    NodeError(
                        node=r.RETRIEVE_EVIDENCE, claim_id=cid, retryable=True,
                        message=f"PubMed retrieval failed for query {query!r}: {type(exc).__name__}: {exc}"[:500],
                    )
                )
                step["pubmed_error"] = type(exc).__name__
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
                continue
            evidence[cid] = merge_evidence(evidence[cid], result.records)
            requests = getattr(result, "network_requests", None)
            trail.setdefault(cid, []).append(SearchRound(
                **step, pubmed_hits=int(getattr(result, "pmids_found", len(result.records))),
                pubmed_records=len(result.records),
                from_cache=(requests == 0) if isinstance(requests, int) else None,
                new_records=len(evidence[cid]) - before,
            ))
        update: dict = {"retrieved_evidence": evidence, "retrieval_attempts": attempts,
                        "search_trail": trail}
        if errors:
            update["errors"] = errors
        return update

    def retrieve_evidence_v2(state: PipelineState) -> dict:
        """v2 round per claim: references (facts of record, first round, as v1), Tier 0
        (first round, only with a fact-checker), then the round's bundle of PubMed queries.
        The ``SearchRound`` keeps v1's shape: its query is the round's rung, its counts that
        query's; ``retrieval_v2_trail`` has every query of the bundle."""
        evidence = {cid: list(recs) for cid, recs in state.get("retrieved_evidence", {}).items()}
        attempts = dict(state.get("retrieval_attempts", {}))
        trail = {cid: list(rounds) for cid, rounds in state.get("search_trail", {}).items()}
        v2trail = {cid: list(rounds) for cid, rounds in state.get("retrieval_v2_trail", {}).items()}
        errors: list[NodeError] = []
        claims = {c.claim_id: c for c in state.get("claims", [])}
        for cid in r.claims_to_retrieve(state, budgets):
            planned = state.get("retrieval_queries", {}).get(cid, [])
            first_round = attempts.get(cid, 0) == 0
            attempts[cid] = attempts.get(cid, 0) + 1
            evidence.setdefault(cid, [])
            before = len(evidence[cid])
            step: dict = {"round": attempts[cid]}
            v2: dict = {"round": attempts[cid]}
            claim = claims.get(cid)
            if (references is not None and first_round and claim is not None
                    and claim.claim_kind == "fact_of_record"):
                try:
                    found = references.search(claim.claim_text)
                except Exception as exc:  # noqa: BLE001 - recorded in state, not raised
                    errors.append(NodeError(
                        node=r.RETRIEVE_EVIDENCE, claim_id=cid, retryable=True,
                        message=f"reference search failed: {type(exc).__name__}: {exc}"[:500],
                    ))
                    step["reference_error"] = type(exc).__name__
                else:
                    evidence[cid] = merge_evidence(evidence[cid], found.records)
                    errors += [
                        NodeError(node=r.RETRIEVE_EVIDENCE, claim_id=cid,
                                  message=f"reference source degraded: {e}"[:500])
                        for e in found.errors
                    ]
                    try:
                        step["references"] = [consulted_view(i) for i in getattr(found, "consulted", [])]
                    except Exception:  # noqa: BLE001
                        step["references"] = []
                    step["reference_passages"] = len(found.records)
            if first_round and claim is not None:
                if fact_checker is None:
                    v2["fact_check_status"] = "not_configured"
                else:
                    try:
                        fc = fact_checker.search(claim.claim_text)
                        v2["fact_checks"] = list(fc.checks)
                        v2["fact_check_status"] = fc.status
                    except Exception as exc:  # noqa: BLE001 - Tier 0 is optional
                        v2["fact_check_status"] = f"error:{type(exc).__name__}"
            plan: Optional[V2Plan] = None
            if claim is not None:
                try:
                    plan = plan_v2(state, claim)
                except Exception:  # noqa: BLE001 - the trail only observes
                    plan = None
            if first_round and plan is not None:
                step["plan"] = plan.describe()
                v2["question"] = plan.question.describe()
            already_ran = [rnd.pubmed_query for rnd in trail.get(cid, []) if rnd.pubmed_query]
            already_ran += [q.query for rnd in v2trail.get(cid, []) for q in rnd.queries]
            if planned and planned[-1] in already_ran and len(planned) <= len(trail.get(cid, [])):
                step["ladder_exhausted"] = True
                attempts[cid] = max(attempts[cid], budgets.max_retrieval_attempts)
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
                v2trail.setdefault(cid, []).append(RetrievalV2Round(**v2))
                continue
            if not planned:
                why = plan.base.no_query_reason if plan is not None and plan.base.no_query_reason else None
                errors.append(NodeError(node=r.RETRIEVE_EVIDENCE, claim_id=cid,
                                        message="no query planned" + (f": {why}" if why else "")))
                if why:
                    step["ladder_exhausted"] = True
                    attempts[cid] = max(attempts[cid], budgets.max_retrieval_attempts)
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
                v2trail.setdefault(cid, []).append(RetrievalV2Round(**v2))
                continue
            query = planned[-1]
            step["pubmed_query"] = query
            kind = plan.kind_of(query) if plan is not None else None
            step["query_kind"] = kind or ("critic" if plan is not None else None)
            bundle = plan.bundle(query, first_round) if plan is not None else []
            if not any(b.query == query for b in bundle):
                bundle.append(_bq(2, step["query_kind"] or "critic", query))
            ran: list[V2Query] = []
            primary = None
            for b in bundle:
                n0 = len(evidence[cid])
                try:
                    if r.RETRIEVAL_V4 and qv4.is_epmc(b.kind):
                        if europepmc is None:
                            continue
                        pool = frozenset(k for e in evidence[cid] for k in _dedup_keys(e))
                        result = europepmc.retrieve(b.query, qv4.V4_DEPTH, pool)
                    elif r.RETRIEVAL_V4 and qv4.is_llm(b.kind):
                        result = retriever.retrieve(b.query, max_results=qv4.V4_DEPTH)
                    elif r.RETRIEVAL_V3 and b.tier == 1 and qv3.TIER1_DEPTH > getattr(retriever, "max_results", 0):
                        result = retriever.retrieve(b.query, max_results=qv3.TIER1_DEPTH)
                    else:
                        result = retriever.retrieve(b.query)
                except Exception as exc:  # noqa: BLE001 - recorded in state, not raised
                    src = "Europe PMC" if r.RETRIEVAL_V4 and qv4.is_epmc(b.kind) else "PubMed"
                    errors.append(NodeError(
                        node=r.RETRIEVE_EVIDENCE, claim_id=cid, retryable=True,
                        message=f"{src} retrieval failed for query {b.query!r}: {type(exc).__name__}: {exc}"[:500]))
                    ran.append(V2Query(tier=b.tier, kind=b.kind, query=b.query, error=type(exc).__name__))
                    if b.query == query:
                        primary = ("error", type(exc).__name__)
                    continue
                evidence[cid] = merge_evidence(evidence[cid], result.records)
                requests = getattr(result, "network_requests", None)
                cached = (requests == 0) if isinstance(requests, int) else None
                hits = int(getattr(result, "pmids_found", len(result.records)))
                ran.append(V2Query(tier=b.tier, kind=b.kind, query=b.query, hits=hits,
                                   records=len(result.records), new_records=len(evidence[cid]) - n0,
                                   from_cache=cached))
                if b.query == query:
                    primary = ("ok", hits, len(result.records), cached)
            v2["queries"] = ran
            if primary is not None and primary[0] == "error":
                step["pubmed_error"] = primary[1]
                trail.setdefault(cid, []).append(SearchRound(**step, new_records=len(evidence[cid]) - before))
            else:
                _, hits, recs, cached = primary if primary is not None else ("ok", 0, 0, None)
                trail.setdefault(cid, []).append(SearchRound(
                    **step, pubmed_hits=hits, pubmed_records=recs, from_cache=cached,
                    new_records=len(evidence[cid]) - before))
            v2trail.setdefault(cid, []).append(RetrievalV2Round(**v2))
        update: dict = {"retrieved_evidence": evidence, "retrieval_attempts": attempts,
                        "search_trail": trail, "retrieval_v2_trail": v2trail}
        if errors:
            update["errors"] = errors
        return update

    return {
        r.PLAN_RETRIEVAL: plan_retrieval,
        r.RETRIEVE_EVIDENCE: retrieve_evidence,
        **make_rerank_node(reranker, library, find_study=find_study, planner=planner, budgets=budgets,
                           question_planner=qplanner, abstract_filler=abstract_filler,
                           question_planner4=qplanner4, record_judge=record_judge),
    }


def make_rerank_node(
    reranker: Optional[Reranker] = None,
    library: Optional[LibraryFallback] = None,
    *,
    find_study: Optional[FindStudyStep] = None,
    planner: Optional[QueryPlanner] = None,
    budgets: Budgets = DEFAULT_BUDGETS,
    question_planner: Optional[QuestionPlanner] = None,
    abstract_filler: Optional[AbstractFiller] = None,
    question_planner4: Optional[QuestionPlannerV4] = None,
    record_judge=None,
) -> dict[str, NodeFn]:
    """The real ``rerank_evidence`` node on its own, for graphs that keep other stubs.

    With ``library`` (T12), a claim whose PubMed papers all fall below the relevance
    threshold, or that has none, falls back to the offline library (§6 "When it runs"):
    library passages go through the same reranker and cap, and everything the library
    returned is kept in ``library_evidence`` so citations to it can be checked. Without
    ``library`` the node behaves exactly as before.
    """
    reranker = reranker or Reranker()
    if library is not None and library.reranker is not reranker:
        library = LibraryFallback(library.searcher, reranker, library.candidates)
    qplanner = question_planner or QuestionPlanner(planner or QueryPlanner())
    qplanner3 = QuestionPlannerV3(qplanner.planner)  # T81, used only with routing.RETRIEVAL_V3 on
    qplanner4 = question_planner4 or QuestionPlannerV4()  # T84, used only with routing.RETRIEVAL_V4 on
    two_stage = TwoStageReranker(record_judge)  # T85, used only with routing.RERANK_LLM on

    def v2_frame(state: PipelineState, claim):
        """T73: the claim's question frame (claim + context), for scoring."""
        try:
            ctx = tuple(c.claim_text for c in state.get("claims", []))
            if r.RETRIEVAL_V4:
                if r.RETRIEVAL_V3:
                    inner = plan_v3(qplanner3, state, claim, ctx)
                else:
                    inner = qplanner.plan(claim.claim_text, claim_kind=claim.claim_kind, context=ctx,
                                          claim_context=cx.planner_hint(cx.context_of(state, claim.claim_id)))
                p4 = plan_v4(qplanner4, state, claim, inner)
                return qv4.frame_with_terms(p4.question.frame, p4.searches)
            if r.RETRIEVAL_V3:
                return plan_v3(qplanner3, state, claim, ctx).question.frame
            hint = cx.planner_hint(cx.context_of(state, claim.claim_id))
            return qplanner.plan(claim.claim_text, claim_kind=claim.claim_kind, context=ctx,
                                 claim_context=hint).question.frame
        except Exception:  # noqa: BLE001 - score against the claim alone
            return None

    def rerank_evidence(state: PipelineState) -> dict:
        v2_on = r.RETRIEVAL_V2
        v2_info: dict[str, dict] = {}
        frames: dict = {}
        llm_on = r.RERANK_LLM
        llm_trail: dict[str, RerankLlmTrail] = {}

        def two_stage_kept(claim, records, lexical_kept, frame, v2, primary):
            """T85: stage 2 over the lexical top N. Context and topic as plan_v4 reads them. Only the
            claim's own-pool rerank (``primary``) writes the trail; a later re-rank (shared cited
            studies) is reflected by ``kept`` / ``kept_changed_later`` at the end of the node."""
            raw = (state.get("claim_contexts") or {}).get(claim.claim_id) if r.CLAIM_CONTEXT else None
            topic = state.get("video_topic") if r.CLAIM_CONTEXT else None
            kept, trail = two_stage.rerank(reranker, claim.claim_text, records, claim.claim_kind,
                                           lexical_kept=lexical_kept, frame=frame, v2=v2,
                                           context=qv4.model_context(raw), topic=qv4.model_topic(topic))
            if primary:
                llm_trail[claim.claim_id] = trail
            return kept

        def rerank_claim(claim, records, primary=True):
            if not v2_on:
                kept = reranker.rerank(claim.claim_text, records, claim.claim_kind).kept
                return two_stage_kept(claim, records, kept, None, False, primary) if llm_on else kept
            if claim.claim_id not in frames:
                frames[claim.claim_id] = v2_frame(state, claim)
            res = reranker.rerank(claim.claim_text, records, claim.claim_kind,
                                  frame=frames[claim.claim_id], v2=True)
            info = v2_info.setdefault(claim.claim_id, {"drift": [], "reserved": []})
            info["drift"] = list(dict.fromkeys([*info["drift"], *res.drift_demoted]))
            info["reserved"] = list(dict.fromkeys([*info["reserved"], *res.tier1_reserved]))
            if llm_on:
                return two_stage_kept(claim, records, res.kept, frames[claim.claim_id], True, primary)
            return res.kept

        claims = {c.claim_id: c for c in state.get("claims", [])}
        reranked = {}
        library_evidence = {cid: list(recs) for cid, recs in state.get("library_evidence", {}).items()}
        errors: list[NodeError] = []
        for cid, records in state.get("retrieved_evidence", {}).items():
            claim = claims.get(cid)
            if claim is None:
                continue
            try:
                reranked[cid] = rerank_claim(claim, records)
            except Exception as exc:  # noqa: BLE001 - recorded in state, not raised
                errors.append(
                    NodeError(
                        node=r.RERANK_EVIDENCE, claim_id=cid,
                        message=f"reranking failed, kept PubMed order: {type(exc).__name__}: {exc}"[:500],
                    )
                )
                reranked[cid] = list(records)[:MAX_EVIDENCE_PER_CLAIM]
            if library is None or not should_fire(reranked[cid]):
                continue
            try:
                outcome = library.run(claim.claim_text, reranked[cid])
            except Exception as exc:  # noqa: BLE001 - the claim goes on with what PubMed gave
                errors.append(
                    NodeError(
                        node=r.RERANK_EVIDENCE, claim_id=cid,
                        message=f"library fallback failed: {type(exc).__name__}: {exc}"[:500],
                    )
                )
                library_evidence.setdefault(cid, [])
                continue
            library_evidence[cid] = merge_library_evidence(library_evidence.get(cid, []), outcome.candidates)
            reranked[cid] = outcome.kept
            errors += [
                NodeError(node=r.RERANK_EVIDENCE, claim_id=cid, message=f"library search degraded: {e}"[:500])
                for e in outcome.errors
            ]
        found = {cid: list(recs) for cid, recs in state.get("found_study_evidence", {}).items()}
        study_trail = dict(state.get("find_study_trail", {}))
        if find_study is not None:
            context = tuple(c.claim_text for c in state.get("claims", []))
            # An empty search with budget left is broadened next round (§6); the
            # fallback waits for that rather than paying for a web search now.
            broadening = set(r.claims_to_broaden(state, budgets))
            for cid in list(reranked):
                claim = claims.get(cid)
                if claim is None or cid in study_trail:
                    continue  # at most once per claim
                reason = _find_study_reason(claim, reranked[cid], context, planner)
                if reason is None or (reason == "nothing_on_topic" and cid in broadening):
                    continue
                hints = _screen_hints(claim, state, reason)
                # T68: documents shown on screen are a search hint, only when there are some,
                # so a run without OCR documents makes the same call as before.
                outcome = (find_study.run(claim.claim_text, reason, hints=hints) if hints
                           else find_study.run(claim.claim_text, reason))
                found[cid] = merge_evidence(found.get(cid, []), outcome.records)
                study_trail[cid] = FindStudyTrail(
                    reason=reason, round=int(state.get("retrieval_attempts", {}).get(cid, 0)),
                    web_queries=outcome.web_queries[:10], web_searches=outcome.web_searches,
                    candidates=[FindStudyCandidate(**c.to_json()) for c in outcome.candidates],
                    verified=len(outcome.records), model=outcome.model, cost_usd=outcome.cost_usd,
                    latency_ms=outcome.latency_ms, error=outcome.error)
                if outcome.error:
                    errors.append(NodeError(node=r.RERANK_EVIDENCE, claim_id=cid,
                                            message=f"find-the-study step failed: {outcome.error}"))
        # T57: a study the video cites, verified for one claim, is offered to the others;
        # their reranker and the T49 on-topic check decide (app.core.graph.shared_study).
        shared_trail: dict = {}
        try:
            shared_trail = share_cited_studies(
                claims, reranked, state.get("retrieved_evidence", {}), found, state.get("search_trail", {}),
                lambda claim, recs: rerank_claim(claim, recs, primary=False),
                on_error=lambda cid, exc: errors.append(NodeError(
                    node=r.RERANK_EVIDENCE, claim_id=cid,
                    message=f"reranking shared cited studies failed: {type(exc).__name__}: {exc}"[:500])))
        except Exception as exc:  # noqa: BLE001 - claims go on with their own evidence
            errors.append(NodeError(node=r.RERANK_EVIDENCE,
                                    message=f"sharing cited studies failed: {type(exc).__name__}: {exc}"[:500]))
        for cid, recs in found.items():
            if cid in reranked and recs:
                # Verified against the claim, so kept ahead of the reranker's picks (§6 cap).
                pinned = [rec for rec in recs]
                ids = {rec.evidence_id for rec in pinned}
                reranked[cid] = (pinned + [rec for rec in reranked[cid] if rec.evidence_id not in ids
                                           and not (rec.pmid and any(p.pmid == rec.pmid for p in pinned))]
                                 )[:MAX_EVIDENCE_PER_CLAIM]
        if v2_on:
            tiers: dict[str, EvidenceTierTrail] = {}
            for cid in list(reranked):
                info = v2_info.get(cid, {})
                filled: list[str] = []
                missing: list[str] = []
                fill_error = None
                if abstract_filler is not None and reranked[cid]:
                    try:
                        res = abstract_filler.fill(reranked[cid])
                    except Exception as exc:  # noqa: BLE001 - verification goes on with titles
                        fill_error = type(exc).__name__
                    else:
                        reranked[cid], filled, missing, fill_error = res.records, res.filled, res.missing, res.error
                kept_ids = {e.evidence_id for e in reranked[cid]}
                tiers[cid] = EvidenceTierTrail(
                    tiers={e.evidence_id: EvidenceTier(tier=t, basis=b)
                           for e in reranked[cid] for t, b in [evidence_tier(e)]},
                    abstracts_filled=filled, abstracts_missing=missing, abstract_fill_error=fill_error,
                    drift_demoted=list(info.get("drift", [])),
                    tier1_reserved=[x for x in info.get("reserved", []) if x in kept_ids])
        update: dict = {"reranked_evidence": reranked}
        if v2_on:
            update["evidence_tiers"] = tiers
        if library is not None:
            update["library_evidence"] = library_evidence
        if find_study is not None or found:
            update["found_study_evidence"] = found
            update["find_study_trail"] = study_trail
        if shared_trail or "shared_study_trail" in state:
            update["shared_study_trail"] = shared_trail
        if llm_on:
            for cid, t in list(llm_trail.items()):
                final = [e.evidence_id for e in reranked.get(cid, [])]
                if final != (t.kept or t.lexical_kept):
                    llm_trail[cid] = t.model_copy(update={"kept": final, "kept_changed_later": True})
            update["rerank_llm_trail"] = {**(state.get("rerank_llm_trail") or {}), **llm_trail}
        if errors:
            update["errors"] = errors
        return update

    return {r.RERANK_EVIDENCE: rerank_evidence}


def plan_v3(qplanner3: QuestionPlannerV3, state: PipelineState, claim, context: tuple[str, ...]):
    """T81: the claim's v3 plan. A specific claim gets v2's context hint; a universal one only
    its grounded subject / outcome (``query_v3.referent_hint``); the video topic may fill a
    missing intervention. Context is read only with ``routing.CLAIM_CONTEXT`` on, as v2 does."""
    hint = cx.planner_hint(cx.context_of(state, claim.claim_id))
    raw = (state.get("claim_contexts") or {}).get(claim.claim_id) if r.CLAIM_CONTEXT else None
    topic = state.get("video_topic")
    return qplanner3.plan(claim.claim_text, claim_kind=claim.claim_kind, context=context, claim_context=hint,
                          referents=referent_hint(raw, specific_hint=hint),
                          topic=getattr(topic, "text", None) if topic is not None else None)


def plan_v4(qplanner4: QuestionPlannerV4, state: PipelineState, claim, inner: V2Plan):
    """T84: ``inner`` (the claim's v2 or v3 plan) plus the model's searches. The writer sees the
    claim, its grounded context (universal claims: subject / outcome only) and the topic, never an
    item grounded only on screen. Context and topic are read only with ``routing.CLAIM_CONTEXT`` on."""
    raw = (state.get("claim_contexts") or {}).get(claim.claim_id) if r.CLAIM_CONTEXT else None
    topic = state.get("video_topic") if r.CLAIM_CONTEXT else None
    return qplanner4.plan(inner, claim.claim_text, context=qv4.model_context(raw), topic=qv4.model_topic(topic))


def _bq(tier: int, kind: str, query: str):
    from app.core.retrieval.question import BundleQuery

    return BundleQuery(tier, kind, query)


def _screen_hints(claim, state: PipelineState, reason: Optional[str] = None) -> list[str]:
    """Notes of the documents shown on screen near the claim (T68; ``screen_text.hints_for``);
    a claim that cites a study may use any document the video shows."""
    docs = state.get("screen_documents") or []
    if not docs:
        return []
    from app.core.extraction.screen_text import hints_for

    return hints_for(claim.start_seconds, claim.end_seconds, docs, fallback_all=reason == "cites_study")


def _find_study_reason(claim, kept: list, context: tuple[str, ...],
                       planner: Optional[QueryPlanner]) -> Optional[str]:
    """Why the find-the-study step should run for this claim now, or None (T50 i):
    ``cites_study`` when the claim names a study (journal, year, sample size,
    institution); ``nothing_on_topic`` when nothing the reranker kept is on topic: for
    a claim with a recognised intervention, the T49 deterministic check; otherwise one
    of the claim's concepts (or most of its content words) in a title or abstract."""
    from app.core.graph.unproven_guard import intervention_terms, on_topic_ids
    from app.core.retrieval.citation import citation_cue
    from app.core.retrieval.find_study import topic_match
    from app.core.retrieval.planning import normalize_claim

    if citation_cue(normalize_claim(claim.claim_text)).cites_study:
        return "cites_study"
    if intervention_terms(claim.claim_text).source == "concept":
        on_topic = bool(on_topic_ids(claim, kept))
    else:
        # No recognised intervention ("This bleeding is called VKDB"): the T49 check
        # would call every record off topic, so the claim's own concepts decide.
        on_topic = any(topic_match(claim.claim_text, e.title, e.abstract) for e in kept)
    return None if on_topic else "nothing_on_topic"


def retriever_from_settings(cache=None) -> EvidenceRetriever:
    """A retriever configured from app settings (NCBI key and contact email are
    optional; the key raises the rate limit from 3 to 10 requests a second)."""
    from app.core.config import settings

    client = PubMedClient(api_key=settings.NCBI_API_KEY, email=settings.NCBI_EMAIL)
    return EvidenceRetriever(client, cache, max_results=settings.RETRIEVAL_MAX_RESULTS_PER_QUERY)
