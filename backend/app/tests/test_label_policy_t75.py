"""T75: claim selection, central-claim aggregation and the label_policy setting.

No model or network calls: models are scripted, PubMed comes from the recorded fixtures, and
the replay tests read T66's stored tune states only.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.core.graph import claim_selection as cs
from app.core.graph import judge as jg
from app.core.graph import routing as r
from app.core.graph.judge import ClaimView, decide
from app.core.graph.state import (
    ClaimRole,
    EvidenceRecord,
    GraphClaim,
    Stance,
    Verdict,
    VerificationResult,
    VideoFrame,
)
from app.core.schemas.pipeline import MisinfoLabel

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
SWITCHES = [(m, s) for m, s, _ in r.LABEL_POLICY_SWITCHES]


def _mod(name):
    return {"routing": r, "judge": jg}[name]


@pytest.fixture
def restore_switches():
    old = {(m, s): getattr(_mod(m), s) for m, s in SWITCHES if hasattr(_mod(m), s)}
    yield
    for (m, s), v in old.items():
        setattr(_mod(m), s, v)


@pytest.fixture
def v2(restore_switches):
    r.apply_label_policy("v2")


@pytest.fixture
def agg(monkeypatch):
    monkeypatch.setattr(r, "CENTRAL_AGGREGATION", True)


# ------------------------------------------------------------------ (c) label_policy


def test_v1_is_the_shipped_switches():
    """label_policy v1 = the module defaults today: nothing changes until v2 is chosen."""
    live = r.current_label_policy()
    assert live == {k: v for k, v in r.LABEL_POLICIES["v1"].items() if k in live}
    assert r.matching_label_policy() == "v1"


def test_policy_table_covers_every_named_switch():
    named = {"KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED", "THIN_CONTRADICTION_RULE", "ANALYSIS_INCOMPLETE_RULE",
             "CONTEXT_MISMATCH_RULE", "CLAIM_CONTEXT", "RETRIEVAL_V2", "VERIFY_V5", "CLAIM_SELECTION",
             "CENTRAL_AGGREGATION"}
    assert {s for _, s in SWITCHES} == named
    for name, values in r.LABEL_POLICIES.items():
        assert set(values) == named, name
    assert all(r.LABEL_POLICIES["v2"][k] for k in named - {"THIN_CONTRADICTION_RULE", "CENTRAL_AGGREGATION"})
    assert r.LABEL_POLICIES["v2"]["THIN_CONTRADICTION_RULE"] is False  # T75 recommendation: off
    assert r.LABEL_POLICIES["v2"]["CENTRAL_AGGREGATION"] is False  # lead 2026-11-29, after T78/T80


def test_apply_label_policy_sets_and_names_the_combination(restore_switches):
    applied = r.apply_label_policy("v2")
    assert applied["VERIFY_V5"] and r.VERIFY_V5 and r.CLAIM_CONTEXT and r.CLAIM_SELECTION
    assert not r.CENTRAL_AGGREGATION  # off in v2 (lead 2026-11-29)
    assert jg.ANALYSIS_INCOMPLETE_RULE and not jg.THIN_CONTRADICTION_RULE
    assert r.matching_label_policy() == "v2"
    r.CLAIM_CONTEXT = False
    assert r.matching_label_policy() is None  # a hand-mixed combination has no name
    r.apply_label_policy("v1")
    assert r.matching_label_policy() == "v1" and not r.VERIFY_V5
    with pytest.raises(ValueError):
        r.apply_label_policy("v3")


def test_retrieval_v2_is_set_only_when_the_switch_exists(restore_switches, monkeypatch):
    if hasattr(r, "RETRIEVAL_V2"):  # T73 merged: the policy reads it
        assert "RETRIEVAL_V2" in r.apply_label_policy("v2") and r.RETRIEVAL_V2 is True
        return
    assert "RETRIEVAL_V2" not in r.apply_label_policy("v2")
    assert not hasattr(r, "RETRIEVAL_V2")
    monkeypatch.setattr(r, "RETRIEVAL_V2", False, raising=False)  # as T73 will add it
    assert r.apply_label_policy("v2")["RETRIEVAL_V2"] is True and r.RETRIEVAL_V2 is True


def test_routing_yaml_label_policy_v1_leaves_hash_and_version_unchanged():
    from app.core.routing.config import load_routing, parse_routing
    from app.core.routing.version import analysis_version, routing_snapshot
    import yaml

    data = yaml.safe_load((BACKEND / "config" / "routing.yaml").read_text())
    assert data["label_policy"] == "v1"
    cfg = load_routing()
    without = parse_routing({k: v for k, v in data.items() if k != "label_policy"})
    assert cfg.label_policy == without.label_policy == "v1"
    assert routing_snapshot(cfg) == routing_snapshot(without)
    assert cfg.config_hash() == without.config_hash()
    env = {"GIT_SHA": "abcdef0"}
    assert analysis_version("graph_v1", cfg, env=env) == analysis_version("graph_v1", without, env=env)
    v2cfg = parse_routing({**data, "label_policy": "v2"})
    assert routing_snapshot(v2cfg)["hash"] != routing_snapshot(cfg)["hash"]  # v2 is named in pipeline_version
    assert routing_snapshot(v2cfg)["label_policy"] == "v2" and "label_policy" not in routing_snapshot(cfg)
    with pytest.raises(Exception):
        parse_routing({**data, "label_policy": "v9"})


def test_config_and_graph_tables_agree():
    from typing import get_args

    from app.core.routing.config import LabelPolicy

    assert set(get_args(LabelPolicy)) == set(r.LABEL_POLICIES) == set(r.LABEL_POLICY_PROMPTS)
    for name, need in r.LABEL_POLICY_PROMPTS.items():
        for prompt in need.values():
            assert (BACKEND / "app/core/graph/prompts" / f"{prompt}.md").exists(), (name, prompt)


def test_provider_wiring_applies_policy_and_refuses_unrouted_prompts(restore_switches):
    from app.core.inference.providers.graph_provider import apply_label_policy
    from app.core.routing.config import load_routing

    cfg = load_routing()
    assert apply_label_policy(cfg)["CLAIM_SELECTION"] is False and r.matching_label_policy() == "v1"
    with pytest.raises(ValueError, match="extract_v6"):
        apply_label_policy(cfg.model_copy(update={"label_policy": "v2"}))
    assert r.matching_label_policy() == "v1"  # nothing was switched
    steps = dict(cfg.steps)
    for step, prompt in r.LABEL_POLICY_PROMPTS["v2"].items():
        steps[step] = steps[step].model_copy(update={"prompt": prompt})
    apply_label_policy(cfg.model_copy(update={"label_policy": "v2", "steps": steps}))
    assert r.matching_label_policy() == "v2"


# ------------------------------------------------------------------ (a) selection


def _claim(cid, verify=True, text=None):
    return GraphClaim(claim_id=cid, claim_text=text or f"claim {cid} text", claim_category="treatment_efficacy",
                      source_segment_ids=["t1"], start_seconds=0.0, end_seconds=1.0, requires_verification=verify)


T, S, A, Q = cs.THESIS, cs.SUPPORTING, cs.ASIDE, cs.OPPOSING


def test_select_ranks_check_worthy_then_role_then_order_and_caps_at_five():
    claims = [_claim(f"c{i}") for i in range(1, 9)]
    answers = {"c1": (A, True), "c2": (S, True), "c3": (T, True), "c4": (Q, True), "c5": (T, False),
               "c6": (S, True), "c7": (T, True), "c8": (A, True)}
    roles = cs.select_claims(claims, answers)
    chosen = [cid for cid, x in sorted(roles.items(), key=lambda kv: kv[1].rank) if x.selected]
    assert chosen == ["c3", "c7", "c2", "c6", "c4"]  # thesis, supporting, opposing; asides and c5 out
    assert roles["c3"].rank == 1 and not roles["c5"].selected and not roles["c1"].selected
    assert len(chosen) == cs.MAX_VERIFIED


def test_select_fills_to_three_with_central_claims_only():
    claims = [_claim(f"c{i}") for i in range(1, 6)]
    answers = {"c1": (T, True), "c2": (A, False), "c3": (S, False), "c4": (Q, False), "c5": (T, False)}
    roles = cs.select_claims(claims, answers)
    assert {c for c, x in roles.items() if x.selected} == {"c1", "c5", "c3"}  # never the aside / opposing


def test_select_never_picks_unverifiable_and_skips_claims_without_answers():
    claims = [_claim("c1", verify=False), _claim("c2"), _claim("c3")]
    roles = cs.select_claims(claims, {"c1": (T, True), "c2": (T, True)})
    assert not roles["c1"].selected and roles["c1"].rank is None
    assert roles["c2"].selected and "c3" not in roles


def test_merge_roles_keeps_most_central_and_any_check_worthy():
    assert cs.merge_roles([(A, False), (S, True), (Q, False)]) == (S, True)


def test_is_central():
    assert cs.is_central(T) and cs.is_central(S) and cs.is_central(None)
    assert not cs.is_central(A) and not cs.is_central(Q)


def test_v6_tool_and_schema_require_role_and_check_worthy():
    from app.core.graph.claims import EXTRACT_TOOL, extract_tool, CATEGORIES

    tool = cs.extract_tool_v6(extract_tool(CATEGORIES))
    item = tool["input_schema"]["properties"]["claims"]["items"]
    assert {"role", "check_worthy"} <= set(item["required"])
    assert item["properties"]["role"]["enum"] == list(r_roles())
    assert "role" not in EXTRACT_TOOL["input_schema"]["properties"]["claims"]["items"]["properties"]  # v1 unchanged
    ok = {"claim_text": "Garlic stops colds", "claim_category": "prevention", "source_segment_ids": ["f1"],
          "role": T, "check_worthy": True}
    assert cs.ExtractionOutputV6.model_validate({"claims": [ok]}).claims[0].role == T
    for bad in ({k: v for k, v in ok.items() if k != "role"}, {**ok, "role": "headline"}):
        with pytest.raises(Exception):
            cs.ExtractionOutputV6.model_validate({"claims": [bad]})


def r_roles():
    from app.core.graph.state import CLAIM_ROLES

    return CLAIM_ROLES


def test_prompt_check(monkeypatch):
    cs.check_prompts("extract_v3")  # off: anything goes
    monkeypatch.setattr(r, "CLAIM_SELECTION", True)
    with pytest.raises(ValueError, match="extract_v6"):
        cs.check_prompts("extract_v5")
    cs.check_prompts("extract_v6")


def test_extract_v6_prompt_is_new_file_and_v5_untouched():
    p = BACKEND / "app/core/graph/prompts"
    v5, v6 = (p / "extract_v5.md").read_text(), (p / "extract_v6.md").read_text()
    assert "Role (role, per claim)" in v6 and "check_worthy" in v6
    assert "Role (role" not in v5 and "check_worthy" not in v5
    assert v6.startswith(v5.split("9. Context")[0])  # rules 1-8 unchanged


class _Caller:
    def __init__(self, outputs, version):
        self.outputs, self.version, self.requests = list(outputs), version, []

    def route(self, step):
        from types import SimpleNamespace

        return SimpleNamespace(prompt=self.version)

    def call(self, step, inp, *, system=None):
        from types import SimpleNamespace

        self.requests.append(inp)
        return SimpleNamespace(output=self.outputs.pop(0), record=None)


def _segments():
    from app.core.graph.state import FusedSegment, TranscriptSegment

    texts = ["Garlic stops colds every winter.", "Vitamin C cures pneumonia fast.", "I love tea a lot today.",
             "My aunt says ginger cures migraines.", "Zinc shortens colds by days."]
    fused = [FusedSegment(segment_id=f"f{i}", start=float(i), end=float(i) + 1, spoken=t, sources=[f"t{i}"])
             for i, t in enumerate(texts, start=1)]
    trans = [TranscriptSegment(segment_id=f"t{i}", start=float(i), end=float(i) + 1, text=t)
             for i, t in enumerate(texts, start=1)]
    return {"fused_segments": fused, "transcript_segments": trans, "ocr_segments": []}


def _extract_answer(with_roles: bool):
    rows = [("Garlic stops colds every winter", "f1", T, True), ("Vitamin C cures pneumonia fast", "f2", S, True),
            ("I love tea a lot today", "f3", A, False), ("ginger cures migraines", "f4", Q, True),
            ("Zinc shortens colds by days", "f5", S, False)]
    out = []
    for text, seg, role, cw in rows:
        c = {"claim_text": text, "claim_category": "treatment_efficacy", "source_segment_ids": [seg]}
        if with_roles:
            c.update(role=role, check_worthy=cw)
        out.append(c)
    return {"claims": out}


def test_extraction_with_selection_writes_roles_and_selects(monkeypatch):
    from app.core.graph.claims import make_extract_claims

    monkeypatch.setattr(r, "CLAIM_SELECTION", True)
    caller = _Caller([_extract_answer(True)], "extract_v6")
    out = make_extract_claims(caller)(_segments())
    tool = caller.requests[0]["tools"][0]
    assert "role" in tool["input_schema"]["properties"]["claims"]["items"]["properties"]
    assert "give role and check_worthy" in caller.requests[0]["messages"][0]["content"]
    roles = out["claim_roles"]
    assert [c.claim_id for c in out["claims"]] == ["c1", "c2", "c3", "c4", "c5"]
    assert {c for c, x in roles.items() if x.selected} == {"c1", "c2", "c4"}  # 3 check-worthy
    assert roles["c3"].role == A and not roles["c3"].check_worthy and not roles["c5"].selected
    state = {**_segments(), **out}
    assert r.verifiable_claim_ids(state) == ["c1", "c2", "c4"]


def test_extraction_off_sends_the_same_request_and_writes_no_roles():
    from app.core.graph.claims import make_extract_claims

    a = _Caller([_extract_answer(False)], "extract_v5")
    out = make_extract_claims(a)(_segments())
    assert "claim_roles" not in out and len(out["claims"]) == 5
    assert "role" not in json.dumps(a.requests[0]["tools"])
    assert "check_worthy" not in a.requests[0]["messages"][0]["content"]
    # extract_v6 routed with the switch off: same tool as before, no roles stored.
    b = _Caller([_extract_answer(False)], "extract_v6")
    assert "claim_roles" not in make_extract_claims(b)(_segments())
    assert "role" not in json.dumps(b.requests[0]["tools"])


def test_verifiable_ids_ignore_roles_when_off():
    state = {"claims": [_claim("c1"), _claim("c2")],
             "claim_roles": {"c2": ClaimRole(claim_id="c2", role=A, check_worthy=False, selected=False)}}
    assert r.verifiable_claim_ids(state) == ["c1", "c2"]


def test_dedup_merged_claim_gets_most_central_role(monkeypatch):
    from app.core.graph.claims import make_extract_claims

    monkeypatch.setattr(r, "CLAIM_SELECTION", True)
    segs = _segments()
    ans = {"claims": [
        {"claim_text": "Garlic stops colds every winter", "claim_category": "prevention",
         "source_segment_ids": ["f1"], "role": A, "check_worthy": False},
        {"claim_text": "Garlic stops colds every winter", "claim_category": "prevention",
         "source_segment_ids": ["f1"], "role": T, "check_worthy": True}]}
    out = make_extract_claims(_Caller([ans], "extract_v6"))(segs)
    assert len(out["claims"]) == 1 and out["claim_roles"]["c1"].role == T and out["claim_roles"]["c1"].check_worthy


# ------------------------------------------------------------------ (b) aggregation


def _view(cid, stance, verdict, role=None, cw=None, lims=(), con=("e1",), sup=(), pos=1):
    v = VerificationResult(claim_id=cid, verdict=verdict, supporting_evidence_ids=list(sup),
                           contradicting_evidence_ids=list(con) if verdict == Verdict.CONTRADICTED else [],
                           limitations=list(lims))
    ev = tuple(EvidenceRecord(evidence_id=e, source="pubmed", title="t", study_type="rct") for e in (*con, *sup))
    return ClaimView(claim=_claim(cid), stance=stance, verification=v,
                     allowed_evidence_ids=frozenset(e.evidence_id for e in ev), position=pos, evidence=ev,
                     role=role, check_worthy=cw)


E, R, C = Stance.ENDORSES, Stance.REFUTES, Verdict.CONTRADICTED


def test_peripheral_contradiction_alone_is_partly_inaccurate_never_misinfo(agg):
    for role in (A, Q):
        d = decide([_view("c1", E, C, role, True), _view("c2", E, Verdict.SUPPORTED, T, True, con=(), sup=("e2",))])
        assert d.label == MisinfoLabel.NO_MISINFO and d.claim_ids == ["c2"]
        assert "partly_inaccurate:c1" in d.review_flags and "partly_inaccurate:c1" in d.rule_review_reasons
        d = decide([_view("c1", E, C, role, True)])
        assert d.label != MisinfoLabel.MISINFO and "partly_inaccurate:c1" in d.review_flags


def test_central_check_worthy_contradiction_is_misinfo(agg):
    for role in (T, S, None):
        d = decide([_view("c1", E, C, role, True if role else None)])
        assert d.label == MisinfoLabel.MISINFO and d.rule == jg.RULE_ENDORSED_CONTRADICTED and d.claim_ids == ["c1"]


def test_not_check_worthy_central_contradiction_never_misinfo(agg):
    d = decide([_view("c1", E, C, T, False)])
    assert d.label != MisinfoLabel.MISINFO and "partly_inaccurate:c1" in d.review_flags


def test_material_conflict_or_non_applicable_evidence_cannot_decide(agg):
    d = decide([_view("c1", E, C, T, True, lims=["evidence_conflict:material"])])
    assert d.label != MisinfoLabel.MISINFO and "contested_contradiction:c1" in d.review_flags
    d = decide([_view("c1", E, C, T, True, lims=["evidence_not_applicable:different_population"])])
    assert d.label != MisinfoLabel.MISINFO and "evidence_not_applicable:c1" in d.review_flags
    d = decide([_view("c1", E, C, T, True, lims=["evidence_context_mismatch:different_exposure_setting"])])
    assert d.label != MisinfoLabel.MISINFO and "evidence_not_applicable:c1" in d.review_flags
    d = decide([_view("c1", E, C, T, True, lims=["evidence_conflict:minor"])])
    assert d.label == MisinfoLabel.MISINFO  # a minor conflict still decides
    d = decide([_view("c1", R, C, T, True, lims=["evidence_conflict:material"])])
    assert d.label != MisinfoLabel.DEBUNKING and "contested_contradiction:c1" in d.review_flags


def test_debunking_needs_a_central_refuted_contradicted_claim(agg):
    sup = _view("c2", E, Verdict.SUPPORTED, T, True, con=(), sup=("e2",), pos=2)
    d = decide([_view("c1", R, C, Q, True), sup])  # v11's pattern: refuted opposing view
    assert d.label == MisinfoLabel.NO_MISINFO and d.claim_ids == ["c2"]
    d = decide([_view("c1", R, C, T, True), sup])  # v39's pattern: a debunked myth is a main point
    assert d.label == MisinfoLabel.DEBUNKING and d.claim_ids == ["c1"]
    d = decide([_view("c1", R, C, T, False), sup])  # not health-relevant: no debunk label
    assert d.label == MisinfoLabel.NO_MISINFO


def test_peripheral_denial_does_not_decide_but_is_still_flagged(agg):
    d = decide([_view("c1", R, Verdict.SUPPORTED, Q, True, con=(), sup=("e1",)),
                _view("c2", R, Verdict.INSUFFICIENT_EVIDENCE, T, True, con=(), pos=2)])
    assert d.label == MisinfoLabel.CANNOT_RECOGNIZE and d.rule == jg.RULE_REFUTED_UNSETTLED  # v23's pattern
    assert "denies_supported:c1" in d.review_flags and "possible_debunk:c2" in d.review_flags


def test_peripheral_unproven_does_not_decide(agg):
    d = decide([_view("c1", E, Verdict.UNSUPPORTED, A, True, con=())])
    assert d.label != MisinfoLabel.MISINFO and "unproven_claim:c1" in d.review_flags


def test_only_central_claims_make_no_misinfo(agg):
    d = decide([_view("c1", E, Verdict.SUPPORTED, A, True, con=(), sup=("e1",)),
                _view("c2", E, Verdict.INSUFFICIENT_EVIDENCE, T, True, con=(), pos=2)])
    assert d.label == MisinfoLabel.CANNOT_RECOGNIZE and d.rule == jg.RULE_NOTHING_JUDGED


def test_frame_is_a_supporting_signal_only(agg):
    myth = VideoFrame(frame="myth_busting", segment_ids=["t1"])
    promo = VideoFrame(frame="promoting", segment_ids=["t1"])
    mis = [_view("c1", E, C, T, True)]
    deb = [_view("c1", R, C, T, True)]
    assert decide(mis, video_frame=myth).label == MisinfoLabel.MISINFO  # the frame never decides
    assert "frame_disagrees" in decide(mis, video_frame=myth).review_flags
    assert "frame_disagrees" not in decide(mis, video_frame=promo).review_flags
    assert decide(deb, video_frame=promo).label == MisinfoLabel.DEBUNKING
    assert "frame_disagrees" in decide(deb, video_frame=promo).review_flags
    assert "frame_disagrees" not in decide(deb, video_frame=myth).review_flags
    assert "frame_disagrees" not in decide(deb).review_flags


def test_aggregation_off_ignores_roles_and_frame():
    views = [_view("c1", E, C, A, False), _view("c2", R, C, Q, True, pos=2)]
    plain = [_view("c1", E, C), _view("c2", R, C, pos=2)]
    a = decide(views, video_frame=VideoFrame(frame="myth_busting", segment_ids=[]))
    b = decide(plain)
    assert (a.label, a.rule, a.claim_ids, a.review_flags) == (b.label, b.rule, b.claim_ids, b.review_flags)
    assert a.label == MisinfoLabel.MISINFO


def test_every_new_flag_has_plain_text_in_backend_constants():
    from app.services.review_reasons import REASON_TEXT, parse_reason

    for flag in (jg.FLAG_PARTLY_INACCURATE, jg.FLAG_CONTESTED_CONTRADICTION, jg.FLAG_EVIDENCE_NOT_APPLICABLE,
                 jg.FLAG_FRAME_DISAGREES):
        assert flag in REASON_TEXT and flag in jg._FLAG_TEXT
        assert "_" not in jg.flag_text(f"{flag}:c1", {"c1": "the first claim"})
    v = parse_reason("judge:partly_inaccurate:c3")
    assert v.claim_id == "c3" and "partly inaccurate" in v.text and "c3" not in v.text


def test_judge_and_validation_agree_with_roles_and_frame(v2, agg):
    from app.core.graph.judge import judge
    from app.core.graph.validation import check_consistency

    claims = [_claim("c1"), _claim("c2")]
    ev = {"c1": [EvidenceRecord(evidence_id="e1", source="pubmed", title="t", study_type="rct")],
          "c2": [EvidenceRecord(evidence_id="e2", source="pubmed", title="t", study_type="rct")]}
    from app.core.graph.state import StanceResult

    state = {"video_id": "v", "claims": claims, "retrieved_evidence": ev,
             "stance_results": {"c1": StanceResult(claim_id="c1", stance=R, stance_segment_ids=[]),
                                "c2": StanceResult(claim_id="c2", stance=E, stance_segment_ids=[])},
             "verification_results": {
                 "c1": VerificationResult(claim_id="c1", verdict=C, contradicting_evidence_ids=["e1"]),
                 "c2": VerificationResult(claim_id="c2", verdict=Verdict.SUPPORTED, supporting_evidence_ids=["e2"])},
             "claim_roles": {"c1": ClaimRole(claim_id="c1", role=T, check_worthy=True),
                             "c2": ClaimRole(claim_id="c2", role=S, check_worthy=True)},
             "video_frame": VideoFrame(frame="promoting", segment_ids=["t1"])}
    final, _ = judge(state)
    assert final.classification == MisinfoLabel.DEBUNKING and "frame_disagrees" in final.review_flags
    assert check_consistency({**state, "final_result": final}) == []


# ------------------------------------------------------------------ end to end, label_policy v2


def test_full_graph_with_label_policy_v2(v2, monkeypatch):
    """The production wiring with every v2 switch on and the v2 prompts routed: roles from
    extraction, only selected claims searched and verified, the rest stored and shown as not
    checked; persistence and the result API carry role / check_worthy / verification_status."""
    import re

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.tests.test_graph_integration as gi
    from app.core.graph import stance as sa
    from app.core.routing.config import load_routing
    from app.db.base import Base
    import app.db.models  # noqa: F401
    from app.db.models.job import Job, JobStatus
    from app.db.models.result import Result
    from app.db.models.video import Video
    from app.services import pipeline_result_service as prs
    from app.services import result_view_service as rvs

    base = load_routing()
    steps = dict(base.steps)
    for step, prompt in r.LABEL_POLICY_PROMPTS["v2"].items():
        steps[step] = steps[step].model_copy(update={"prompt": prompt})
    monkeypatch.setattr(gi, "load_routing", lambda path=None: base.model_copy(
        update={"steps": steps, "label_policy": "v2"}))

    def script(step, inp):
        if step == "analyze_stance" and inp["tools"][0]["name"] == sa.FRAME_TOOL_NAME:
            seg = re.search(r'"id": "([^"]+)"', gi._content(inp)).group(1)
            return {"frame": "promoting", "frame_segment_ids": [seg], "rationale": "promotes hot water"}
        out = gi.default_script(step, inp)
        if step == "extract_claims":
            for c in out["claims"]:
                hot = "hot water" in c["claim_text"].lower()
                c.update(role=cs.THESIS if hot else cs.ASIDE, check_worthy=hot)
        if step == "analyze_stance":
            refutes = out["stance"] == "REFUTES"
            out.update(framing="myth_then_correction" if refutes else "direct",
                       correction_segment_ids=out["stance_segment_ids"] if refutes else [], stance_confidence="high")
        if step == "verify_claims":
            out.update(evidence_conflict="none", evidence_context="matches")
        return out

    client = gi.ScriptedClient(script)
    fusion = gi.fusion()
    outcome = gi.make_provider(client).run(fusion, job_id="job-v2", video_id="vid-1")
    st = outcome.state
    roles = st["claim_roles"]
    hot = next(c.claim_id for c in st["claims"] if "hot water" in c.claim_text.lower())
    garlic = next(c.claim_id for c in st["claims"] if c.claim_id != hot)
    assert roles[hot].selected and not roles[garlic].selected
    assert set(st["verification_results"]) == {hot}  # the unselected claim was never verified
    assert garlic not in (st.get("retrieved_evidence") or {})
    assert [q for q in client.requests if q.step == "verify_claims"]
    assert st["final_result"].classification == MisinfoLabel.MISINFO
    assert st["final_result"].claim_ids == [hot]

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Video(id="vid-1", filename="v.mp4", file_path="/tmp/v.mp4", file_size=1))
    db.add(Job(id="job-1", video_id="vid-1", status=JobStatus.STARTED))
    db.commit()
    prs.persist_outcome(db, "job-1", fusion, outcome)
    view = rvs.job_result(db, db.get(Job, "job-1"), db.query(Result).one())
    data = view.model_dump(mode="json")
    by_id = {c["claim_id"]: c for c in data["claims"]}
    assert by_id[hot]["role"] == cs.THESIS and by_id[hot]["verification_status"] == "checked"
    assert by_id[garlic]["verification_status"] == "not_selected" and by_id[garlic]["verdict"] is None
    assert by_id[garlic]["check_worthy"] is False
    assert data["video_frame"]["frame"] == "promoting"
    assert by_id[hot].get("search_trail") is not None or by_id[hot]["evidence"]


def test_api_omits_selection_fields_when_absent():
    from app.api.result_models import ClaimView as ApiClaimView

    base = dict(claim_id="c1", text="t", category="other", start_seconds=0.0, end_seconds=1.0, id="x")
    data = ApiClaimView(**base).model_dump(mode="json")
    assert not {"role", "check_worthy", "verification_status"} & set(data)
    data = ApiClaimView(**base, role=cs.ASIDE, check_worthy=False, verification_status="not_selected").model_dump(
        mode="json")
    assert data["role"] == cs.ASIDE and data["verification_status"] == "not_selected"


# ------------------------------------------------------------------ (d) gate on stored states


def _replay():
    spec = importlib.util.spec_from_file_location("t75replay", BACKEND / "scripts" / "t75_label_policy_replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def t66_rows():
    rp = _replay()
    gold, _ = rp.t67.tune_rows()
    assert all(x["split"] == "tune" for x in gold.values())
    rows = {}
    for path in sorted(rp.T66_DIR.glob("*.json")):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        vid = rec["video_id"]
        base = rp.t67.apply_t64_guard(rp.t67._STATE.validate_python(rec["state"]))
        st = rp.v2_state(base, vid)
        # T75's gate as designed: v2 WITH central aggregation. v2 itself now has it off (lead
        # 2026-11-29, after T78/T80), so the override pins this historical gate to what T75 tested.
        rows[vid] = {"gold": gold[vid]["video_level_label"], "v1": rp.judge_under(base, "v1"),
                     "v2": rp.judge_under(st, "v2", CENTRAL_AGGREGATION=True), "roles": st.get("claim_roles") or {},
                     "v2_thin": rp.judge_under(st, "v2", CENTRAL_AGGREGATION=True, THIN_CONTRADICTION_RULE=True)}
    return rows


def test_gate_recorded_roles_cover_every_t66_claim():
    from app.evaluation import claim_selection_gate as gate

    assert gate.SYNTHETIC and len(gate.RECORDED_ROLES) == 162
    assert {v for v, _ in gate.RECORDED_ROLES} <= set(__import__("app.evaluation.verify_v5_gate",
                                                                 fromlist=["T66_VIDEOS"]).T66_VIDEOS)


def test_gate_v23_v65_v11_no_longer_decided_by_peripheral_claims(t66_rows):
    for vid, v1_decider in (("v23", "c5"), ("v65", "c11"), ("v11", "c2")):
        row = t66_rows[vid]
        assert v1_decider in row["v1"]["deciding"] and row["v1"]["label"] == "MISINFO"
        assert v1_decider not in row["v2"]["deciding"]
        assert all(cs.is_central(row["roles"][c].role) for c in row["v2"]["deciding"]), (vid, row["v2"])
        assert row["v2"]["label"] != "MISINFO"


def test_gate_no_regression_on_the_videos_v1_gets_right(t66_rows):
    right = [v for v, x in t66_rows.items() if x["v1"]["label"] == x["gold"]]
    assert len(right) == 11
    assert [v for v in right if t66_rows[v]["v2"]["label"] != t66_rows[v]["gold"]] == []
    assert sum(x["v2"]["label"] == x["gold"] for x in t66_rows.values()) == 12  # + v114 (T74's stance)


def test_gate_softened_misinfo_are_not_gold_misinfo(t66_rows):
    soft = [v for v, x in t66_rows.items() if x["v1"]["label"] == "MISINFO" and x["v2"]["label"] != "MISINFO"]
    assert sorted(soft) == ["v11", "v23", "v65"]
    assert all(t66_rows[v]["gold"] != "MISINFO" for v in soft)


def test_gate_thin_rule_only_hurts(t66_rows):
    worse = [v for v, x in t66_rows.items() if x["v2"]["label"] == x["gold"] and x["v2_thin"]["label"] != x["gold"]]
    better = [v for v, x in t66_rows.items() if x["v2"]["label"] != x["gold"] and x["v2_thin"]["label"] == x["gold"]]
    assert worse == ["v88"] and better == []


def test_committed_replay_report_matches_and_is_tune_only():
    res = json.loads((REPO / "evals/reports/T75/replay.json").read_text())
    a = res["summary"]["A_t66_18"]
    assert a["v1"]["correct"] == 11 and a["v2"]["correct"] == 12 and a["v2_lost_vs_v1"] == []
    assert a["cf_v1_gold_verdicts"]["correct"] == 14 and a["cf_v1_central_only"]["correct"] == 10
    assert res["summary"]["B_golden_other_tune"]["v2_changed_vs_v1"] == []
    assert res["synthetic"]["recorded_roles"] is True
