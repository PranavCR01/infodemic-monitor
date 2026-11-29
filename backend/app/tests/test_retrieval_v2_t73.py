"""T73: retrieval v2, tiered evidence and PICO question queries (design §6).

Switch ``routing.RETRIEVAL_V2`` (default OFF). No model calls anywhere. PubMed is a fake
retriever, the repo's recorded E-utilities fixtures (``RecordedPubMed``) or the T73
recordings in ``fixtures/pubmed_t73`` (real NCBI responses for T72's v95 c7 claim, recorded
live during the build). The Google Fact Check Tools API is a recorded response in the API's
own format (``fixtures/fact_check_t73``), served by ``httpx.MockTransport``: Tier 0 has never
been called live.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.core.graph import routing as r
from app.core.graph.nodes import NODE_OUTPUTS
from app.core.graph.retrieval_nodes import make_rerank_node, make_retrieval_nodes
from app.core.graph.state import (
    CHECKPOINT_TYPES,
    ClaimContext,
    ContextItem,
    EvidenceRecord,
    GraphClaim,
)
from app.core.retrieval import fact_check as fc
from app.core.retrieval import question as qn
from app.core.retrieval.abstracts import AbstractFiller
from app.core.retrieval.planning import QueryPlanner
from app.core.retrieval.pubmed import PubMedArticle
from app.core.retrieval.rerank import (
    DRIFT_FACTOR,
    NO_RISK_FACTOR,
    TIER1_RESERVED,
    Reranker,
    StudyType,
    drift_factor,
)
from app.core.retrieval.retriever import EvidenceRetriever, RetrievalResult
from app.core.retrieval.tiers import (
    EvidenceTierTrail,
    FactCheck,
    RetrievalV2Round,
    V2Query,
    evidence_tier,
)

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(r, "RETRIEVAL_V2", True)


@pytest.fixture
def ctx_on(monkeypatch):
    monkeypatch.setattr(r, "CLAIM_CONTEXT", True)


def claim(cid="c1", text="Semaglutide reduces the risk of stroke", kind="research_question", verify=True):
    return GraphClaim(claim_id=cid, claim_text=text, claim_category="other", source_segment_ids=["t1"],
                      start_seconds=0.0, end_seconds=1.0, claim_kind=kind, requires_verification=verify)


def rec(n, title, abstract="", types=("Journal Article",), **kw):
    return EvidenceRecord(evidence_id=f"ev_{n}", source="pubmed", pmid=str(n), title=title, abstract=abstract,
                          publication_type=list(types), **kw)


def subject_ctx(cid, text):
    return ClaimContext(claim_id=cid, subject=ContextItem(text=text, segment_ids=["t9"]), scope="specific")


class FakeRetriever:
    """Answers queries from a dict (substring match on the first key found); logs queries."""

    def __init__(self, answers=None, fail=()):
        self.answers = answers or {}
        self.fail = set(fail)
        self.queries: list[str] = []

    def retrieve(self, query):
        self.queries.append(query)
        if query in self.fail:
            raise RuntimeError("down")
        recs = []
        for key, rs in self.answers.items():
            if key in query:
                recs = rs
                break
        return RetrievalResult(query=query, records=list(recs), pmids_found=len(recs), network_requests=1)


def run_round(nodes, state):
    for name in (r.PLAN_RETRIEVAL, r.RETRIEVE_EVIDENCE, r.RERANK_EVIDENCE):
        upd = nodes[name](state)
        upd.pop("errors", None)
        assert set(upd) <= NODE_OUTPUTS[name], (name, set(upd) - NODE_OUTPUTS[name])
        state.update(upd)
    return state


# ------------------------------------------------------------------ the switch


def test_switch_defaults_off():
    assert r.RETRIEVAL_V2 is False


def test_off_writes_no_v2_field_and_runs_one_query():
    ret = FakeRetriever({"Semaglutide": [rec(1, "Semaglutide and stroke risk", "stroke risk fell")]})
    state = run_round(make_retrieval_nodes(ret), {"claims": [claim()]})
    assert "retrieval_v2_trail" not in state and "evidence_tiers" not in state
    assert len(ret.queries) == 1 and "[pt]" not in ret.queries[0]


def test_new_fields_are_owned_and_checkpointed():
    assert "retrieval_v2_trail" in NODE_OUTPUTS[r.RETRIEVE_EVIDENCE]
    assert "evidence_tiers" in NODE_OUTPUTS[r.RERANK_EVIDENCE]
    for t in (V2Query, FactCheck, RetrievalV2Round, EvidenceTierTrail):
        assert t in CHECKPOINT_TYPES


# --------------------------------------------------------------- (a) the question


def test_subject_fills_a_fragment_claims_missing_intervention():
    q = qn.question_frame("reduce el riesgo de un derrame cerebral",
                          claim_context=(("subject", "semaglutide (Ozempic) self-medication"),))
    assert [c.key for c in q.frame.intervention] == ["semaglutide"]
    assert [c.key for c in q.frame.outcome] == ["stroke"]
    assert ("subject", "semaglutide") in q.filled


def test_context_never_replaces_what_the_claim_names():
    q = qn.question_frame("Statins cause dementia", claim_context=(("subject", "semaglutide"),))
    assert [c.key for c in q.frame.intervention] == ["statins"]
    assert q.filled == ()


def test_narrower_subject_specialises_a_generic_term():
    # T72 v95 c7: "these types of tumors" in a video about brain tumours.
    text = "The most common environmental risk factor for these types of tumors is ionizing radiation"
    plain = qn.question_frame(text)
    assert [c.key for c in plain.frame.outcome] == ["cancer"]
    q = qn.question_frame(text, claim_context=(("subject", "brain tumour cluster"),))
    assert [c.key for c in q.frame.outcome] == ["brain_tumor"]


def test_population_and_route_from_context():
    q = qn.question_frame("Benzene gets through the skin",
                          claim_context=(("exposure", "one application of an acne cream"),
                                         ("population", "teenagers with acne")))
    assert [c.key for c in q.frame.population] == ["adolescents"]
    assert [n for n, _ in q.facets] == ["dermal", "cosmetic"]
    rungs = qn.question_rungs(q)
    assert rungs[0].kind == "question" and "Skin Absorption" in rungs[0].query and "Adolescent" in rungs[0].query


def test_no_context_question_is_the_claim():
    q = qn.question_frame("Garlic prevents the common cold")
    assert [c.key for c in q.frame.intervention] == ["garlic"] and q.filled == ()


def test_lists_of_outcomes_are_ored():
    q = qn.question_frame("seed oils are unhealthy, leads to inflammation, heart disease, obesity")
    first = qn.question_rungs(q)[0].query
    assert ") OR (" in first and first.count(" AND ") == 1


def test_ladder_citation_first_claim_words_last():
    qp = qn.QuestionPlanner()
    plan = qp.plan("A 2026 JAMA study of 5 million babies found vitamin K shots prevent bleeding")
    kinds = [x.kind for x in plan.rungs]
    assert kinds[0] == "citation" and kinds[1] == "question" and kinds[-1] == "claim_text"
    assert len({x.query for x in plan.rungs}) == len(plan.rungs)


def test_claim_text_rung_drops_filler():
    ct = qn.claim_text_rung("Babies who didn't get the shot are 81 times more likely to bleed")
    assert ct is not None and "didn't" not in ct.query and "81" not in ct.query


def test_first_round_bundle_and_later_rounds():
    qp = qn.QuestionPlanner()
    plan = qp.plan("Statins cause dementia in older adults")
    first = plan.rungs[0].query
    b = plan.bundle(first, first_round=True)
    assert [(x.tier, x.kind) for x in b][:3] == [(1, "question"), (1, "question_core"), (2, "question")]
    assert b[-1].kind == "claim_text" and all(qn.TIER1_FILTER in x.query for x in b if x.tier == 1)
    later = plan.bundle(plan.rungs[2].query, first_round=False)
    assert [x.tier for x in later] == [1, 2]
    critic = plan.bundle("statin AND memory", first_round=False)
    assert [(x.tier, x.kind) for x in critic] == [(2, "critic")]


# ------------------------------------------------------------- the v2 nodes


def test_v2_round_runs_the_bundle_and_records_it(on):
    sr = rec(1, "Semaglutide and stroke: a systematic review", "risk of stroke", ("Systematic Review",))
    rct = rec(2, "Semaglutide and cardiovascular outcomes", "stroke risk was lower", ("Randomized Controlled Trial",))
    ret = FakeRetriever({'"systematic review"[pt]': [sr], "Semaglutide": [rct]})
    state = run_round(make_retrieval_nodes(ret), {"claims": [claim(text="Semaglutide reduces the risk of stroke in older adults")]})
    assert len(ret.queries) == 4 and sum(qn.TIER1_FILTER in q for q in ret.queries) == 2
    [rnd] = state["retrieval_v2_trail"]["c1"]
    assert [q.tier for q in rnd.queries] == [1, 1, 2, 2] and rnd.fact_check_status == "not_configured"
    assert rnd.question["intervention"] == ["semaglutide"]
    [sround] = state["search_trail"]["c1"]
    assert sround.pubmed_query == state["retrieval_queries"]["c1"][0] and sround.query_kind == "question"
    tiers = state["evidence_tiers"]["c1"].tiers
    assert tiers["ev_1"].tier == 1 and tiers["ev_2"].tier == 2
    assert {e.evidence_id for e in state["reranked_evidence"]["c1"]} == {"ev_1", "ev_2"}


def test_v2_broadening_round_skips_queries_a_bundle_ran(on):
    ret = FakeRetriever()  # nothing found: the claim is broadened
    nodes = make_retrieval_nodes(ret)
    state = run_round(nodes, {"claims": [claim()]})
    first = list(ret.queries)
    run_round(nodes, state)
    second = ret.queries[len(first):]
    assert second and not set(second) & set(first)
    assert state["retrieval_attempts"]["c1"] == 2 and len(state["retrieval_v2_trail"]["c1"]) == 2


def test_v2_ladder_runs_out_without_repeating(on):
    ret = FakeRetriever()
    nodes = make_retrieval_nodes(ret, budgets=r.Budgets(max_retrieval_attempts=50))
    state = {"claims": [claim(text="Garlic prevents colds")]}
    for _ in range(12):
        if not r.claims_to_retrieve(state, r.Budgets(max_retrieval_attempts=50)):
            break
        run_round(nodes, state)
    assert len(ret.queries) == len(set(ret.queries))
    assert state["search_trail"]["c1"][-1].ladder_exhausted


def test_v2_uses_t70_context_only_with_t70_on(on):
    ret = FakeRetriever()
    c = claim(text="reduce el riesgo de un derrame cerebral")
    state = {"claims": [c], "claim_contexts": {"c1": subject_ctx("c1", "semaglutide")}}
    run_round(make_retrieval_nodes(ret), dict(state))
    assert not any("Semaglutide" in q for q in ret.queries)  # T70 off: context is not read


def test_v2_with_t70_context(on, ctx_on):
    ret = FakeRetriever()
    c = claim(text="reduce el riesgo de un derrame cerebral")
    state = run_round(make_retrieval_nodes(ret), {"claims": [c], "claim_contexts": {"c1": subject_ctx("c1", "semaglutide")}})
    assert "Semaglutide" in state["retrieval_queries"]["c1"][0]
    assert state["retrieval_v2_trail"]["c1"][0].question["from_context"] == [{"field": "subject", "value": "semaglutide"}]


def test_v2_a_failed_query_is_recorded_and_the_rest_run(on):
    qp = qn.QuestionPlanner()
    plan = qp.plan(claim().claim_text, context=(claim().claim_text,))
    t1 = plan.bundle(plan.rungs[0].query, True)[0].query
    ret = FakeRetriever({"Semaglutide": [rec(2, "Semaglutide and stroke", "stroke risk")]}, fail={t1})
    state = {"claims": [claim()]}
    nodes = make_retrieval_nodes(ret)
    upd = nodes[r.PLAN_RETRIEVAL](state)
    state.update(upd)
    upd = nodes[r.RETRIEVE_EVIDENCE](state)
    assert upd["errors"] and upd["retrieval_v2_trail"]["c1"][0].queries[0].error == "RuntimeError"
    assert upd["retrieved_evidence"]["c1"]


def test_v2_fact_checker_tier0(on):
    calls = []

    class FC:
        def search(self, text):
            calls.append(text)
            return fc.FactCheckResult("ok", [FactCheck(claim_text="Ozempic causes strokes", publisher="X",
                                                       url="https://x.org/a", rating="False", relevance=0.5)])

    state = run_round(make_retrieval_nodes(FakeRetriever(), fact_checker=FC()), {"claims": [claim()]})
    [rnd] = state["retrieval_v2_trail"]["c1"]
    assert rnd.fact_check_status == "ok" and rnd.fact_checks[0].rating == "False" and len(calls) == 1
    assert all(e.source != "fact_check" for e in state["reranked_evidence"].get("c1", []))  # never evidence


def test_full_mocked_graph_runs_with_the_switch_on(on):
    import app.tests.test_graph_integration as gi

    out = gi.make_provider(gi.ScriptedClient()).run(gi.fusion(), job_id="job-t73", video_id="vid-1")
    st = out.state
    assert st["retrieval_v2_trail"] and st["evidence_tiers"]
    assert out.classification.label is not None


# ---------------------------------------------------------------- (b) tiers


@pytest.mark.parametrize("types,source,journal,tier", [
    (("Systematic Review",), "pubmed", None, 1),
    (("Meta-Analysis",), "pubmed", None, 1),
    (("Practice Guideline",), "pubmed", None, 1),
    (("Journal Article",), "pubmed", "Cochrane Database Syst Rev", 1),
    (("Randomized Controlled Trial",), "pubmed", None, 2),
    (("Editorial",), "pubmed", None, 2),
])
def test_evidence_tier(types, source, journal, tier):
    assert evidence_tier(rec(1, "t", types=types, journal=journal))[0] == tier


def test_reference_is_tier1():
    ref = EvidenceRecord(evidence_id="ref_1", source="reference", title="WHO fact sheet", abstract="x")
    assert evidence_tier(ref) == (1, "reference")


# ------------------------------------------------------------- the reranker


def test_reranker_v1_unchanged_by_default():
    recs = [rec(1, "Garlic for the common cold", "garlic reduced colds", ("Randomized Controlled Trial",))]
    a = Reranker().rerank("Garlic prevents colds", recs)
    b = Reranker().rerank("Garlic prevents colds", recs, frame=None, v2=False)
    assert a.kept == b.kept and a.drift_demoted == [] and a.tier1_reserved == []


def test_reranker_scores_against_the_question_frame():
    text = "reduce el riesgo de un derrame cerebral"
    paper = rec(1, "Semaglutide and stroke outcomes", "stroke was reduced with semaglutide")
    alone = Reranker().rerank(text, [paper]).scored[0].relevance
    q = qn.question_frame(text, claim_context=(("subject", "semaglutide"),))
    framed = Reranker().rerank(text, [paper], frame=q.frame, v2=True).scored[0].relevance
    off_topic = rec(2, "Stroke rehabilitation in the elderly", "stroke patients walked more")
    other = Reranker().rerank(text, [off_topic], frame=q.frame, v2=True).scored[0].relevance
    assert framed >= alone and framed > other


def test_drift_check_causal_claim_vs_treatment_paper():
    causal = "Ionizing radiation causes brain tumors"
    tx = rec(1, "FLASH radiotherapy for brain tumors", "ionizing radiation dose delivery to tumors")
    epi = rec(2, "Ionizing radiation and the risk of brain tumors", "risk increased with dose")
    assert drift_factor(qn.claim_relation(causal), tx, StudyType.NARRATIVE_REVIEW) == pytest.approx(
        DRIFT_FACTOR * NO_RISK_FACTOR)
    assert drift_factor(qn.claim_relation(causal), epi, StudyType.OBSERVATIONAL) == 1.0
    # A treatment claim is never demoted by this check.
    assert drift_factor(qn.claim_relation("Radiotherapy cures brain tumors"), tx, StudyType.RCT) == 1.0
    res = Reranker().rerank(causal, [tx, epi], v2=True)
    assert res.drift_demoted == ["ev_1"] and res.kept[0].evidence_id == "ev_2"


def test_tier1_reserve_keeps_reviews_past_the_cap():
    prim = [rec(i, f"Garlic and the common cold trial {i}", "garlic common cold", ("Randomized Controlled Trial",))
            for i in range(1, 13)]
    sr = [rec(100 + i, f"Garlic supplements {i}", "a review mentioning the common cold once", ("Systematic Review",))
          for i in range(4)]
    v1 = Reranker().rerank("Garlic prevents the common cold", [*prim, *sr])
    v2 = Reranker().rerank("Garlic prevents the common cold", [*prim, *sr], v2=True)
    t1 = lambda kept: sum(evidence_tier(e)[0] == 1 for e in kept)  # noqa: E731
    assert len(v2.kept) == 10 and t1(v2.kept) >= min(TIER1_RESERVED, len(sr))
    assert t1(v2.kept) >= t1(v1.kept) and set(v2.tier1_reserved) <= {e.evidence_id for e in v2.kept}


def test_recorded_v95_drift_case(on, ctx_on):
    """Real NCBI responses recorded for T72 v95 c7 (``fixtures/pubmed_t73``). v1 keeps
    radiotherapy / tumour-biology papers; v2 with the video's subject keeps reviews of
    radiation as a risk factor for brain tumours, and none of v1's drift papers lead."""
    from app.tests.pubmed_fixtures import RecordedPubMed

    text = "The most common environmental risk factor for these types of tumors is ionizing radiation"
    srv = RecordedPubMed(FIX / "pubmed_t73")
    ret = EvidenceRetriever(srv.client(), max_results=10)
    c = claim("c7", text)
    state = run_round(make_retrieval_nodes(ret), {"claims": [c], "claim_contexts": {"c7": subject_ctx("c7", "brain tumour cluster")}})
    kept = state["reranked_evidence"]["c7"]
    assert kept and "brain" in kept[0].title.lower() and "radiotherap" not in kept[0].title.lower()
    assert sum(evidence_tier(e)[0] == 1 for e in kept) >= 1
    assert not srv.unknown_queries  # every query v2 ran was recorded


# ------------------------------------------------------- (c) abstracts by EFetch


class FakeClient:
    def __init__(self, arts, doi_pmids=None, fail=False):
        self.arts = {a.pmid: a for a in arts}
        self.doi_pmids = doi_pmids or {}
        self.fetches: list[list[str]] = []
        self.fail = fail

    def fetch(self, pmids):
        if self.fail:
            raise RuntimeError("down")
        self.fetches.append(list(pmids))
        return [self.arts[p] for p in pmids if p in self.arts]

    def search(self, query, n, filters):
        doi = query.split('"')[1]
        return [self.doi_pmids[doi]] if doi in self.doi_pmids else []


def test_abstract_filler_pubmed_and_doi():
    title_only = rec(1, "A trial", "")
    has = rec(2, "Another", "already here")
    doi_rec = EvidenceRecord(evidence_id="doi_x", source="journal_doi", doi="10.1/abc", title="DOI paper")
    client = FakeClient([PubMedArticle("1", "A trial", "the abstract"),
                         PubMedArticle("9", "DOI paper", "doi abstract", doi="10.1/ABC")], {"10.1/abc": "9"})
    f = AbstractFiller(client)
    out = f.fill([title_only, has, doi_rec])
    assert [r.abstract for r in out.records] == ["the abstract", "already here", "doi abstract"]
    assert out.filled == ["ev_1", "doi_x"] and out.records[2].evidence_id == "doi_x"
    f.fill([title_only])
    assert len(client.fetches) == 1  # each id tried once


def test_abstract_filler_records_none_and_errors():
    f = AbstractFiller(FakeClient([PubMedArticle("1", "Editorial", "")]))
    out = f.fill([rec(1, "Editorial", "")])
    assert out.filled == [] and out.missing == ["ev_1"]
    bad = AbstractFiller(FakeClient([], fail=True)).fill([rec(3, "x", "")])
    assert bad.error == "RuntimeError" and bad.records[0].abstract == ""


def test_doi_mismatch_is_not_filled():
    doi_rec = EvidenceRecord(evidence_id="doi_x", source="journal_doi", doi="10.1/abc", title="DOI paper")
    client = FakeClient([PubMedArticle("9", "Other", "other abstract", doi="10.9/zzz")], {"10.1/abc": "9"})
    out = AbstractFiller(client).fill([doi_rec])
    assert out.records[0].abstract == "" and out.missing == ["doi_x"]


def test_rerank_node_fills_abstracts_before_verification(on):
    client = FakeClient([PubMedArticle("1", "Semaglutide and stroke", "stroke risk fell with semaglutide")])
    node = make_rerank_node(abstract_filler=AbstractFiller(client))[r.RERANK_EVIDENCE]
    state = {"claims": [claim()], "retrieved_evidence": {"c1": [rec(1, "Semaglutide and stroke risk", "")]}}
    upd = node(state)
    assert upd["reranked_evidence"]["c1"][0].abstract.startswith("stroke risk")
    assert upd["evidence_tiers"]["c1"].abstracts_filled == ["ev_1"]


def test_rerank_node_off_does_not_fill(monkeypatch):
    client = FakeClient([PubMedArticle("1", "Semaglutide and stroke", "stroke risk fell")])
    node = make_rerank_node(abstract_filler=AbstractFiller(client))[r.RERANK_EVIDENCE]
    upd = node({"claims": [claim()], "retrieved_evidence": {"c1": [rec(1, "Semaglutide and stroke risk", "")]}})
    assert upd["reranked_evidence"]["c1"][0].abstract == "" and "evidence_tiers" not in upd and not client.fetches


# -------------------------------------------------------- (b) Tier 0 fact-checks

NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)


def recorded_fact_checks():
    return json.loads((FIX / "fact_check_t73" / "claims_search_semaglutide.json").read_text())


def test_parse_date_filter_relevance_and_untrusted_text():
    checks = fc.parse_claims(recorded_fact_checks(), "Ozempic causes thyroid cancer", now=NOW, max_age_days=365 * 5)
    urls = [c.url for c in checks]
    assert "https://factcheck.example.org/ozempic-thyroid" in urls
    assert "https://old.example.org/2015" not in urls  # older than five years
    assert "https://future.example.org/x" not in urls  # dated in the future
    assert "https://other.example.org/garlic" not in urls  # about something else
    assert "http://insecure.example.org/a" not in urls  # not https
    top = checks[0]
    assert top.relevance >= fc.MIN_RELEVANCE and "<" not in top.title and ">" not in top.title
    assert top.publisher == "Example Fact Check" and top.review_date == "2024-03-10"


def test_fenced_marks_text_untrusted():
    checks = fc.parse_claims(recorded_fact_checks(), "Ozempic causes thyroid cancer", now=NOW)
    block = fc.fenced(checks)
    assert block.startswith('<prior_fact_checks untrusted="true">') and block.endswith("</prior_fact_checks>")
    assert fc.fenced([]) == ""


def test_client_against_recorded_response_and_key_handling():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        assert request.url.host == fc.FACT_CHECK_HOST and request.url.path == "/v1alpha1/claims:search"
        return httpx.Response(200, json=recorded_fact_checks(), request=request)

    client = fc.FactCheckClient("TEST-KEY", httpx.Client(transport=httpx.MockTransport(handler)), clock=lambda: NOW)
    res = client.search("Ozempic causes thyroid cancer")
    assert res.status == "ok" and res.checks
    params = seen[0].url.params
    assert params["maxAgeDays"] == str(fc.DEFAULT_MAX_AGE_DAYS) and params["key"] == "TEST-KEY"

    def boom(request):
        raise httpx.ConnectError("refused " + str(request.url))

    bad = fc.FactCheckClient("TEST-KEY", httpx.Client(transport=httpx.MockTransport(boom)), clock=lambda: NOW)
    out = bad.search("Ozempic causes thyroid cancer")
    assert out.status == "error:ConnectError" and "TEST-KEY" not in out.status


def test_disabled_unless_the_lead_sets_it_up():
    assert fc.fact_checker_from_env({}) is None
    assert fc.fact_checker_from_env({fc.ENV_KEY: "k"}) is None  # key alone is not enough
    assert fc.fact_checker_from_env({fc.ENV_ENABLED: "true"}) is None  # switch alone is not enough
    assert isinstance(fc.fact_checker_from_env({fc.ENV_ENABLED: "true", fc.ENV_KEY: "k"}), fc.FactCheckClient)
    with pytest.raises(ValueError):
        fc.FactCheckClient("")


# ------------------------------------------------------------------ (d) harness


def test_recall_harness_counts_gold_records(on):
    from app.evaluation.retrieval_recall import ClaimCase, VideoCase, claim_result, run_video, summarize, switches

    gold = rec(7, "Semaglutide and stroke: a meta-analysis", "stroke risk", ("Meta-Analysis",))
    ret = FakeRetriever({'"systematic review"[pt]': [gold]})
    vc = VideoCase("vX", "semaglutide", [ClaimCase("vX", "c1", "reduce el riesgo de un derrame cerebral",
                                                    "research_question", ["7", "8"], "other_tune")])
    with switches({"RETRIEVAL_V2": True, "CLAIM_CONTEXT": True}):
        st = run_video(vc, ret)
        row = claim_result(vc.claims[0], st)
    assert row["kept"] == ["7"] and row["retrieved"] == ["7"] and row["tier1_kept"] == 1
    s = summarize([row])
    assert s["all"]["any_gold_kept"] == 1 and s["all"]["record_recall_kept"] == 0.5
    assert r.RETRIEVAL_V2 is True  # the fixture's value is restored by ``switches``


def test_topic_subject():
    from app.evaluation.retrieval_recall import topic_subject

    assert topic_subject("medicines / semaglutide (Ozempic) self-medication") == "semaglutide self-medication"
    assert topic_subject("cancer prevention") == "cancer prevention"


def test_fact_check_relevance_requires_shared_topic():
    assert fc.relevance("Ozempic causes thyroid cancer", "Garlic cures colds")[0] < fc.MIN_RELEVANCE

