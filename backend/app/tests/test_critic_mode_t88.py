"""T88: ``routing.CRITIC_MODE`` ("on" default, "skip", "structured"). Design §8; measurement in
evals/reports/T88.

No network and no real model: every model is a fake ``StepCaller`` (T07's ``FakeCaller`` from
test_critic). "on" is checked byte-identical to the base tree with a sha256 fingerprint of the critic's
requests, results, tool schema and prompt; the constant was computed on origin/langgraph-build @ 97b4b85
(before T88) with the same function, and scripts/t88_off_fingerprint.py extends the check to every stored
tune state and to the full mocked graph runs.
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from app.core.graph import critic as cr
from app.core.graph import routing as r
from app.core.graph import verifier as vf
from app.core.graph.builder import compile_graph, run_config
from app.core.graph.checkpoint import memory_checkpointer
from app.core.graph.state import (
    CriticDecision,
    EvidenceRecord,
    GraphClaim,
    Stance,
    StanceResult,
    Verdict,
    VerificationResult,
    initial_state,
)
from app.core.guardrails.injection import GUARDRAIL_ERROR_PREFIX
from app.core.guardrails.outputs import CriticOutputV2, OutputViolation, parse_output
from app.tests.test_critic import FakeCaller, _graph_input, critique, paper, state, verdict

BASE_FINGERPRINT = "d72fa6723143e552118a4b7034cb1a512512dcdb36706f224990fc9171617572"  # origin/langgraph-build @ 97b4b85


def critic_fingerprint() -> str:
    """Uses only APIs present before T88 (the same function computed BASE_FINGERPRINT there)."""
    answers = [
        {"decision": "APPROVE", "issues": [], "suggested_queries": [], "requires_review": False},
        {"decision": "REVISE_VERIFICATION", "issues": ["The verdict of X is appropriate, but say more."],
         "suggested_queries": [], "requires_review": False},
        {"decision": "RETRIEVE_MORE", "issues": ["off topic"], "suggested_queries": ["hot water flu", "x"],
         "requires_review": False},
        {"decision": "ESCALATE", "issues": ["ambiguous"], "suggested_queries": [], "requires_review": True},
        {"decision": "REVISE_VERIFICATION", "issues": ["too strong"], "suggested_queries": [], "requires_review": False},
        {"decision": "BOGUS", "issues": [], "suggested_queries": [], "requires_review": False},
    ]

    class Caller:
        def __init__(self):
            self.calls, self.i = [], 0

        def call(self, step, input, *, system=None):
            self.calls.append([step, input, system])
            out = answers[self.i % len(answers)]
            self.i += 1
            return SimpleNamespace(output=out, record=SimpleNamespace(model="fake-critic", prompt_version=None))

    def pap(eid, st="rct"):
        return EvidenceRecord(evidence_id=eid, source="pubmed", pmid=eid[3:], title=f"Paper {eid}",
                              abstract="A trial.", study_type=st, publication_type=["Journal Article"])

    verdicts = [("SUPPORTED", ["ev_1"], []), ("CONTRADICTED", [], ["ev_2"]), ("MIXED", ["ev_1"], ["ev_2"]),
                ("INSUFFICIENT_EVIDENCE", [], []), ("UNSUPPORTED", [], []), ("CONTRADICTED", [], [])]
    s = initial_state(job_id="j", video_id="v", media_uri="mem://v", pipeline_version="t")
    claims, stances, vr, ev = [], {}, {}, {}
    for i, (v, sup, con) in enumerate(verdicts, start=1):
        cid = f"c{i}"
        claims.append(GraphClaim(claim_id=cid, claim_text=f"Claim {i} cures the flu", claim_category="treatment_efficacy",
                                 source_segment_ids=["t1"], start_seconds=0.0, end_seconds=1.0))
        stances[cid] = StanceResult(claim_id=cid, stance=Stance.ENDORSES, stance_segment_ids=["t1"])
        vr[cid] = VerificationResult(claim_id=cid, verdict=Verdict(v), supporting_evidence_ids=sup,
                                     contradicting_evidence_ids=con, explanation="because")
        ev[cid] = [pap("ev_1"), pap("ev_2", "animal")]
    s.update(claims=claims, stance_results=stances, verification_results=vr, retrieved_evidence=ev,
             reranked_evidence=ev, retrieval_attempts={c.claim_id: 1 for c in claims})
    out = {}
    caller = Caller()
    out["node"] = cr.make_critique_verification(caller)(s)
    out["requests"] = caller.calls
    out["code_only"] = cr.make_critique_verification(None)(s)
    edge = Caller()
    out["edge"] = [cr.review_claim(claims[i], stances[f"c{i+1}"], vr[f"c{i+1}"], ev[f"c{i+1}"], edge, "SYS", "critic_v1",
                                   attempts=3, revisions=1) for i in range(len(claims))]
    out["edge_requests"] = edge.calls
    out["tool"], out["choice"] = cr.CRITIC_TOOL, cr.TOOL_CHOICE
    out["prompt"] = cr.load_prompt("critic_v1")

    def canon(x):
        if hasattr(x, "model_dump"):
            return canon(x.model_dump(mode="json"))
        if isinstance(x, dict):
            return {str(k): canon(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [canon(v) for v in x]
        return x

    return hashlib.sha256(json.dumps(canon(out), sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


@pytest.fixture
def mode(monkeypatch):
    def set_mode(value: str):
        monkeypatch.setattr(r, "CRITIC_MODE", value)
    return set_mode


def structured_answer(decision="APPROVE", proposed="CONTRADICTED", issues=(), queries=(), review=False) -> dict:
    return {**critique(decision, issues, queries, review), "proposed_verdict": proposed}


# ------------------------------------------------------------------ "on" (default)


def test_default_is_on_and_byte_identical_to_before_t88():
    assert r.CRITIC_MODE == "on"
    assert r.CRITIC_MODES == ("on", "skip", "structured")
    assert critic_fingerprint() == BASE_FINGERPRINT


def test_v2_tool_is_a_copy_and_leaves_the_v1_tool_untouched():
    assert "proposed_verdict" not in cr.CRITIC_TOOL["input_schema"]["properties"]
    assert cr.CRITIC_TOOL["input_schema"]["required"] == ["decision", "issues", "suggested_queries", "requires_review"]
    props = cr.CRITIC_TOOL_V2["input_schema"]["properties"]
    assert set(props["proposed_verdict"]["enum"]) == {v.value for v in Verdict}
    assert cr.CRITIC_TOOL_V2["input_schema"]["required"][-1] == "proposed_verdict"
    assert cr.CRITIC_TOOL_V2["input_schema"]["additionalProperties"] is False


def test_critic_v2_prompt_is_a_new_version_and_v1_is_unchanged():
    v1, v2 = cr.load_prompt("critic_v1"), cr.load_prompt("critic_v2")
    assert "proposed_verdict" not in v1 and "proposed_verdict" in v2
    assert v2.startswith(v1.split("issues: one short sentence")[0])


def test_unknown_mode_and_mismatched_prompt_fail_when_the_node_is_built(mode):
    mode("off")
    with pytest.raises(ValueError, match="CRITIC_MODE"):
        cr.make_critique_verification(FakeCaller())
    mode("on")
    with pytest.raises(ValueError, match="needs routing.CRITIC_MODE 'structured'"):
        cr.make_critique_verification(FakeCaller(), prompt_version="critic_v2")
    mode("structured")
    with pytest.raises(ValueError, match="critique routes to 'critic_v1'"):
        cr.make_critique_verification(FakeCaller(), prompt_version="critic_v1")
    cr.make_critique_verification(None)  # the code-only critic has no prompt: allowed in every mode


# ------------------------------------------------------------------ "skip"


def test_skip_makes_no_call_and_writes_nothing(mode):
    mode("skip")
    caller = FakeCaller(critic=lambda cid, n: critique("REVISE_VERIFICATION", ["x"]))
    assert cr.make_critique_verification(caller)(state()) == {}
    assert caller.calls == []


def run(caller, *, prompt_version=None):
    nodes = {r.CRITIQUE_VERIFICATION: cr.make_critique_verification(caller, prompt_version=prompt_version),
             r.VERIFY_CLAIMS: vf.make_verify_claims(caller)}
    graph = compile_graph(nodes, checkpointer=memory_checkpointer())
    order: list[str] = []
    for chunk in graph.stream(_graph_input("job-t88"), run_config("job-t88"), stream_mode="updates"):
        order.extend(chunk)
    return graph.get_state(run_config("job-t88")).values, order


CRITIC_REASONS = ("critic_escalated", "budget_exhausted", "second_check_disagreed")


def test_skip_in_the_graph_verifies_once_and_raises_no_critic_reason(mode):
    mode("skip")
    caller = FakeCaller(critic=lambda cid, n: critique("REVISE_VERIFICATION", ["x"]))
    out, order = run(caller)
    assert order[-1] == r.PERSIST_RESULT
    assert order.count(r.VERIFY_CLAIMS) == 1 and order.count(r.PLAN_RETRIEVAL) == 1
    assert not out.get("critic_results")
    assert caller.n(cr.STEP, "c1") == 0 and caller.n(vf.STEP, "c1") == 1
    assert not [x for x in out["review_reasons"] if x.startswith(CRITIC_REASONS)]


# ------------------------------------------------------------------ "structured"


def review_structured(answer, s=None):
    caller = FakeCaller(critic=lambda cid, n: answer)
    out = cr.make_critique_verification(caller, prompt_version="critic_v2")(s or state())
    return out, caller


def test_structured_asks_for_the_proposed_verdict_with_critic_v2(mode):
    mode("structured")
    out, caller = review_structured(structured_answer("APPROVE", "CONTRADICTED"))
    (call,) = caller.calls
    assert call.input["tools"] == [cr.CRITIC_TOOL_V2]
    assert call.input["tool_choice"] == cr.TOOL_CHOICE
    assert call.system.startswith(cr.load_prompt("critic_v2").strip()[:40])
    res = out["critic_results"]["c1"]
    assert res.decision == CriticDecision.APPROVE
    assert res.prompt_version == "critic_v2"
    assert "model:proposed:CONTRADICTED" in res.checks


def test_structured_revise_that_keeps_the_verdict_is_a_note_not_a_challenge(mode):
    mode("structured")
    out, _ = review_structured(structured_answer(
        "REVISE_VERIFICATION", "CONTRADICTED", ["The verdict of CONTRADICTED is appropriate, but explain more."]))
    res = out["critic_results"]["c1"]
    assert res.decision == CriticDecision.APPROVE
    assert "model:revise_not_counted" in res.checks
    assert res.issues == ["The verdict of CONTRADICTED is appropriate, but explain more."]


def test_structured_revise_with_another_verdict_still_counts(mode):
    mode("structured")
    out, _ = review_structured(structured_answer("REVISE_VERIFICATION", "INSUFFICIENT_EVIDENCE", ["too strong"]))
    res = out["critic_results"]["c1"]
    assert res.decision == CriticDecision.REVISE_VERIFICATION
    assert "model:revise_not_counted" not in res.checks
    assert "model:proposed:INSUFFICIENT_EVIDENCE" in res.checks


@pytest.mark.parametrize("decision", ["RETRIEVE_MORE", "ESCALATE"])
def test_structured_leaves_retrieve_more_and_escalate_alone(mode, decision):
    mode("structured")
    out, _ = review_structured(structured_answer(decision, "CONTRADICTED", ["x"], ["hot drinks flu"], decision == "ESCALATE"))
    assert out["critic_results"]["c1"].decision == CriticDecision(decision)


def test_structured_code_findings_still_win(mode):
    mode("structured")
    s = state(verdict("CONTRADICTED", con=()))  # contradicted without a contradicting paper (code: strength)
    out, _ = review_structured(structured_answer("REVISE_VERIFICATION", "CONTRADICTED", ["wording"]), s)
    res = out["critic_results"]["c1"]
    assert res.decision == CriticDecision.REVISE_VERIFICATION
    assert "code:strength" in res.checks and "model:revise_not_counted" in res.checks


@pytest.mark.parametrize("bad", [
    {"decision": "APPROVE", "issues": [], "suggested_queries": [], "requires_review": False},  # field missing
    {"decision": "APPROVE", "issues": [], "suggested_queries": [], "requires_review": False, "proposed_verdict": "FALSE"},
])
def test_structured_answer_without_a_valid_proposed_verdict_is_a_guardrail_error(mode, bad):
    mode("structured")
    with pytest.raises(OutputViolation):
        parse_output(cr.STEP, bad, CriticOutputV2)
    out, _ = review_structured(bad)
    assert out["critic_results"]["c1"].decision == CriticDecision.ESCALATE
    assert out["errors"][0].message.startswith(GUARDRAIL_ERROR_PREFIX)


def test_structured_in_the_graph_does_not_revise_or_exhaust_on_agreeing_issues(mode):
    mode("structured")

    def critic(cid, n):
        return structured_answer("REVISE_VERIFICATION", "CONTRADICTED", ["CONTRADICTED is appropriate, but..."])

    caller = FakeCaller(critic=critic)
    out, order = run(caller, prompt_version="critic_v2")
    assert order[-1] == r.PERSIST_RESULT
    assert not out.get("verification_revisions")
    assert caller.n(vf.STEP, "c1") == 1 and caller.n(cr.STEP, "c1") == 1
    assert not [x for x in out["review_reasons"] if x.startswith(CRITIC_REASONS)]

    # The same critic under "on" sends both claims back and ends with budget_exhausted.
    mode("on")
    caller = FakeCaller(critic=lambda cid, n: critique("REVISE_VERIFICATION", ["CONTRADICTED is appropriate, but..."]))
    out, _ = run(caller)
    assert out["verification_revisions"] == {"c1": 1, "c2": 1}
    assert "budget_exhausted:c1" in out["review_reasons"]


def test_structured_needs_routing_yaml_to_route_critique_to_critic_v2(mode):
    from app.core.routing import ModelRouter, load_routing
    from app.core.routing.mock import MockModelClient

    config = load_routing()
    assert config.route(cr.STEP).prompt == "critic_v1"  # shipped routing: "on"
    mode("structured")
    route = config.route(cr.STEP)
    with pytest.raises(ValueError, match="critic_v2"):
        cr.make_critique_verification(ModelRouter(config, {route.provider: MockModelClient(lambda m, q: {})}))


def test_paper_helper_still_shared():
    # The T07 fixtures are reused as-is (no copy drifts from them).
    assert paper("ev_9").evidence_id == "ev_9"
