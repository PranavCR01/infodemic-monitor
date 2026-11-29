"""T81: retrieval v3, referent fill and degenerate-query rejection (design §6).

Switch ``routing.RETRIEVAL_V3`` (default OFF; works only on top of ``RETRIEVAL_V2``). No model
calls and no network: PubMed is a fake retriever. The claims are T78's real ones where the funnel
found the loss (v69 c4, v109 c1, v21 c8), written out here; no state file is read.
"""
from __future__ import annotations

import pytest

from app.core.graph import routing as r
from app.core.graph.nodes import NODE_OUTPUTS
from app.core.graph.retrieval_nodes import make_rerank_node, make_retrieval_nodes
from app.core.graph.state import ClaimContext, ContextItem, EvidenceRecord, GraphClaim, VideoTopic
from app.core.retrieval import query_v3 as v3
from app.core.retrieval import question as qn
from app.core.retrieval.retriever import EvidenceRetriever, RetrievalResult

ALCOHOL = '("Alcohol Drinking"[MeSH Terms] OR alcohol[tiab])'
SEMAGLUTIDE = "Semaglutide[MeSH Terms]"


@pytest.fixture
def v2(monkeypatch):
    monkeypatch.setattr(r, "RETRIEVAL_V2", True)
    monkeypatch.setattr(r, "CLAIM_CONTEXT", True)


@pytest.fixture
def v3_on(v2, monkeypatch):
    monkeypatch.setattr(r, "RETRIEVAL_V3", True)


def claim(cid="c1", text="There's no amount that's been shown to be protective. Less is better, and none is better "
                         "than less.", kind="research_question", verify=True):
    return GraphClaim(claim_id=cid, claim_text=text, claim_category="other", source_segment_ids=["t1"],
                      start_seconds=0.0, end_seconds=1.0, claim_kind=kind, requires_verification=verify)


def item(text):
    return ContextItem(text=text, segment_ids=["t3"])


def ctx(cid="c1", scope="universal", **fields):
    return ClaimContext(claim_id=cid, scope=scope, **{k: item(v) for k, v in fields.items()})


def rec(n, title, abstract="", types=("Journal Article",)):
    return EvidenceRecord(evidence_id=f"ev_{n}", source="pubmed", pmid=str(n), title=title, abstract=abstract,
                          publication_type=list(types))


class FakeRetriever:
    """Answers by substring; records each query and the depth it was asked for."""

    max_results = 20

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.calls: list[tuple[str, object]] = []

    def retrieve(self, query, max_results=None):
        self.calls.append((query, max_results))
        recs = next((rs for key, rs in self.answers.items() if key in query), [])
        return RetrievalResult(query=query, records=list(recs), pmids_found=len(recs), network_requests=1)

    @property
    def queries(self):
        return [q for q, _ in self.calls]


class PlainFake(FakeRetriever):
    """A retriever without the depth argument (every pre-T81 test double)."""

    def retrieve(self, query):  # noqa: D401 - same contract as before T81
        return super().retrieve(query)


def run_round(nodes, state):
    for name in (r.PLAN_RETRIEVAL, r.RETRIEVE_EVIDENCE, r.RERANK_EVIDENCE):
        upd = nodes[name](state)
        upd.pop("errors", None)
        assert set(upd) <= NODE_OUTPUTS[name], (name, set(upd) - NODE_OUTPUTS[name])
        state.update(upd)
    return state


V69 = {"claims": [claim()], "claim_contexts": {"c1": ctx(subject="alcohol", outcome="cancer")},
       "video_topic": VideoTopic(text="three things to make yourself cancer proof (alcohol, belly fat, fiber)",
                                 segment_ids=["t1"])}


# ------------------------------------------------------------------ the switch


def test_switch_defaults_off_and_is_in_no_label_policy():
    assert r.RETRIEVAL_V3 is False
    assert all("RETRIEVAL_V3" not in sw for sw in r.LABEL_POLICIES.values())
    assert all(name != "RETRIEVAL_V3" for _, name, _ in r.LABEL_POLICY_SWITCHES)


def test_off_v2_queries_are_unchanged(v2):
    """Off: the v2 path runs exactly v2's queries (the T78 v69 c4 loss is reproduced)."""
    ret = PlainFake()
    state = run_round(make_retrieval_nodes(ret), dict(V69))
    assert ret.queries == ["there's protective none"]
    assert "v3" not in state["search_trail"]["c1"][0].plan


def test_v3_without_v2_does_nothing(monkeypatch):
    monkeypatch.setattr(r, "RETRIEVAL_V3", True)
    a, b = PlainFake(), PlainFake()
    run_round(make_retrieval_nodes(a), dict(V69))
    monkeypatch.setattr(r, "RETRIEVAL_V3", False)
    run_round(make_retrieval_nodes(b), dict(V69))
    assert a.queries == b.queries and len(a.queries) == 1 and "[pt]" not in a.queries[0]


def test_retriever_depth_argument_defaults_to_its_own():
    class Client:
        request_count = 0

        def __init__(self):
            self.asked = []

        def search(self, q, n, f):
            self.asked.append(n)
            return []

        def fetch(self, ids):
            return []

    c = Client()
    ret = EvidenceRetriever(c, max_results=20)
    ret.retrieve("x")
    ret.retrieve("x", max_results=50)
    ret.retrieve("x")  # cached at depth 20: no new search
    assert c.asked == [20, 50]


# ------------------------------------------------------------------ query classes


@pytest.mark.parametrize("query,kind,lang,cls", [
    ("there's protective none", "keywords", "en", v3.STOPWORD_PRONOUN),
    ("you'll mood", "keywords", "und", v3.STOPWORD_PRONOUN),
    ("about parts million", "keywords", "en", v3.STOPWORD_PRONOUN),
    ("limit fda used before", "claim_text", "en", v3.FRAGMENT),
    ('medicamento trata diabetes "tipo 2"', "claim_text", "es", v3.UNTRANSLATED),
    ("benzene all around because fossil fuels", "claim_text", "en", v3.WELL_FORMED),
    (f"({ALCOHOL}) AND {qn.TIER1_FILTER}", "question", "en", v3.WELL_FORMED),
    ("anything at all", "question", "en", v3.WELL_FORMED),  # not free text: never rejected
])
def test_classify_query(query, kind, lang, cls):
    assert v3.classify_query(query, kind, lang) == cls


def test_translated_claim_words_are_not_untranslated():
    assert v3.classify_query("semaglutide stroke risk", "claim_text", "es", translated=True) == v3.WELL_FORMED


def test_strip_tier1():
    assert v3.strip_tier1(qn.tier1(ALCOHOL)) == ALCOHOL and v3.strip_tier1(ALCOHOL) == ALCOHOL


# ------------------------------------------------------------------ referents


def test_referent_hint_universal_is_subject_and_outcome_only():
    c = ctx(subject="alcohol", outcome="cancer", population="pregnant women", exposure="drinking wine daily")
    assert v3.referent_hint(c) == (("subject", "alcohol"), ("outcome", "cancer"))
    assert v3.referent_hint(None) == ()


def test_referent_hint_specific_is_v2s_hint_unchanged():
    hint = (("subject", "benzene"), ("exposure", "on the skin"))
    assert v3.referent_hint(ctx(scope="specific", subject="x"), specific_hint=hint) == hint


def test_topic_intervention_needs_exactly_one_undenied():
    assert v3.topic_intervention("Lo que puede pasar si te automedicas con Ozempic (semaglutida)").key == "semaglutide"
    assert v3.topic_intervention("three things: alcohol, belly fat, fiber") is None or \
        v3.topic_intervention("three things: alcohol, belly fat, fiber").key == "alcohol"
    assert v3.topic_intervention("alcohol and almonds") is None  # two: ambiguous
    # T78 v71: the topic names calcium only to deny it.
    assert v3.topic_intervention("heart attacks are not plaque, cholesterol or calcium blocking arteries") is None
    assert v3.topic_intervention(None) is None and v3.topic_intervention("") is None


# ------------------------------------------------------------------ planning


def test_universal_claim_is_searched_with_its_referent_v69_c4():
    p = v3.QuestionPlannerV3().plan(claim().claim_text, referents=(("subject", "alcohol"), ("outcome", "cancer")))
    q0 = p.rungs[0]
    assert q0.kind == "question" and ALCOHOL in q0.query and "Neoplasms" in q0.query
    assert ("there's protective none", "keywords", v3.STOPWORD_PRONOUN) in p.rejected
    assert all(r_.query != "there's protective none" for r_ in p.rungs)
    assert p.describe()["v3"]["referents"] == [{"field": "subject", "text": "alcohol"},
                                               {"field": "outcome", "text": "cancer"}]


def test_universal_referent_never_brings_a_route():
    """T78 v21: the universal subject "eat almonds every day" must not add an oral-route facet."""
    p = v3.QuestionPlannerV3().plan("You'll be in a good mood.", referents=(("subject", "eat almonds every day"),))
    assert not p.question.facets and all("Administration, Oral" not in x.query for x in p.rungs)
    rb = [x for x in p.rungs if x.kind == "referent_words"]
    assert rb and "almond" in rb[0].query and "mood" in rb[0].query
    assert any(b.kind == "referent_words" for b in p.bundle(p.rungs[0].query, True))


def test_context_never_replaces_what_the_claim_names():
    p = v3.QuestionPlannerV3().plan("Statins cause dementia", referents=(("subject", "alcohol"),))
    assert "statin" in p.rungs[0].query and "Alcohol" not in p.rungs[0].query


def test_topic_fills_a_missing_intervention_v109():
    p = v3.QuestionPlannerV3().plan("reduce el riesgo de un derrame cerebral",
                                    topic="automedicar con Ozempic (semaglutida)")
    assert SEMAGLUTIDE in p.rungs[0].query and "Stroke" in p.rungs[0].query
    assert ("topic", "automedicar con Ozempic (semaglutida)") in p.referents
    assert any(c == v3.UNTRANSLATED for _, _, c in p.rejected)


def test_topic_does_not_override_the_claims_own_intervention():
    p = v3.QuestionPlannerV3().plan("Almonds reduce hunger", topic="automedicar con Ozempic (semaglutida)")
    assert "Semaglutide" not in p.rungs[0].query


def test_specific_claim_plans_as_v2_except_rejected_rungs():
    text, hint = "reduce el riesgo de un derrame cerebral", (("subject", "semaglutide"),)
    p2 = qn.QuestionPlanner().plan(text, claim_context=hint)
    p3 = v3.QuestionPlannerV3().plan(text, claim_context=hint, referents=hint)
    rejected = {q for q, _, _ in p3.rejected}
    assert [x for x in p2.rungs if x.query not in rejected] == list(p3.rungs)
    assert p2.question == p3.question


def test_all_degenerate_keeps_the_least_bad_or_nothing():
    p = v3.QuestionPlannerV3().plan("limit fda used before")
    assert len(p.rungs) == 1 and v3.classify_query(p.rungs[0].query, p.rungs[0].kind) == v3.FRAGMENT
    assert all(c in (v3.FRAGMENT, v3.STOPWORD_PRONOUN) for _, _, c in p.rejected)
    p = v3.QuestionPlannerV3().plan("a few might have about 20 parts per million")
    assert not p.rungs and all(c == v3.STOPWORD_PRONOUN for _, _, c in p.rejected)


# ------------------------------------------------------------------ nodes


def test_v3_round_searches_the_referent(v3_on):
    ret = FakeRetriever({qn.TIER1_FILTER: [rec(1, "Alcohol consumption and cancer risk: a meta-analysis",
                                                "cancer risk rose with alcohol dose", ("Meta-Analysis",))]})
    state = run_round(make_retrieval_nodes(ret), dict(V69))
    assert "there's protective none" not in ret.queries
    t1 = [(q, d) for q, d in ret.calls if qn.TIER1_FILTER in q]
    t2 = [(q, d) for q, d in ret.calls if qn.TIER1_FILTER not in q]
    assert t1 and t2 and all(d is None for _, d in t1 + t2)  # Tier 1 stays at the retriever's depth
    assert all(ALCOHOL in q for q, _ in t1)
    assert state["search_trail"]["c1"][0].plan["v3"]["rejected"][0]["class"] == v3.STOPWORD_PRONOUN
    assert [e.pmid for e in state["reranked_evidence"]["c1"]] == ["1"]


def test_v3_reads_context_only_with_t70_on(monkeypatch):
    monkeypatch.setattr(r, "RETRIEVAL_V2", True)
    monkeypatch.setattr(r, "RETRIEVAL_V3", True)
    ret = FakeRetriever()
    run_round(make_retrieval_nodes(ret), {k: v for k, v in V69.items() if k != "video_topic"})
    assert not any("Alcohol" in q for q in ret.queries)


def test_v3_rerank_scores_against_the_referent(v3_on):
    """A universal claim's reranker frame includes its referent: an alcohol-cancer review ranks
    above an off-topic paper (T78 v69 c4 kept a housing-policy paper)."""
    good = rec(1, "Alcohol consumption and site-specific cancer risk", "alcohol and cancer incidence")
    off = rec(2, "Eviction defense policies and stress in survivors", "housing policy, none protective")
    state = {**V69, "retrieved_evidence": {"c1": [off, good]}, "retrieval_attempts": {"c1": 1}}
    out = make_rerank_node()[r.RERANK_EVIDENCE](state)
    assert [e.pmid for e in out["reranked_evidence"]["c1"]][0] == "1"


# ------------------------------------------------------------------ harness and firewall


def test_deeper_tier1_knob_reaches_only_tier1(v3_on, monkeypatch):
    monkeypatch.setattr(v3, "TIER1_DEPTH", 50)
    ret = FakeRetriever()
    run_round(make_retrieval_nodes(ret), dict(V69))
    assert all((d == 50) == (qn.TIER1_FILTER in q) for q, d in ret.calls)


def test_recall_harness_switches_restore_v3_and_depth(v2):
    from app.evaluation.retrieval_recall import CONFIGS, switches

    with switches(CONFIGS["v3_ctx_depth50"]):
        assert r.RETRIEVAL_V3 is True and v3.TIER1_DEPTH == 50
    assert r.RETRIEVAL_V3 is False and v3.TIER1_DEPTH == 20


def test_recall_harness_runs_real_contexts_and_topic():
    from app.evaluation.retrieval_recall import CONFIGS, ClaimCase, VideoCase, claim_result, run_video, switches

    gold = rec(7, "Alcohol and cancer: a meta-analysis", "alcohol cancer risk", ("Meta-Analysis",))
    ret = FakeRetriever({ALCOHOL: [gold]})
    vc = VideoCase("vX", "", [ClaimCase("vX", "c1", claim().claim_text, "research_question", ["7"], "t72")],
                   contexts={"c1": ctx(subject="alcohol", outcome="cancer")}, topic=None)
    with switches(CONFIGS["v2_ctx"]):
        before = claim_result(vc.claims[0], run_video(vc, ret))
    with switches(CONFIGS["v3_ctx"]):
        after = claim_result(vc.claims[0], run_video(vc, ret))
    assert before["kept"] == [] and after["kept"] == ["7"]
    assert "v3" not in before and after["v3"]["rejected"]


def test_t81_scripts_read_tune_rows_only():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "t81_funnel.py"
    spec = importlib.util.spec_from_file_location("t81_funnel", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    videos, claims = mod.tune_rows()
    assert videos and all(v["split"] == "tune" for v in videos.values())
    assert set(claims) <= set(videos)
    src = path.read_text()
    assert 'split") or "").strip() == "tune"' in src and "eval/T76" not in src.replace("never fetch eval/T76", "")


def test_screen_only_claims_are_flagged_for_exclusion():
    """Lead decision 2026-11-29 (OCR not used): screen-only claims leave the headline numbers."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "t81_funnel.py"
    spec = importlib.util.spec_from_file_location("t81_funnel_so", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.screen_only(["o3", "o4"], None)
    assert mod.screen_only(["t1"], {"claim_source": "screen"})
    assert not mod.screen_only(["t1", "o2"], {"claim_source": "both"})
    assert not mod.screen_only([], None)
