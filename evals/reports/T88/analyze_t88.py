"""T88: does the critic help? Offline measurement on stored states. No model or API calls ($0).

Inputs (tune split only):

- T66 stored final states: ``evals/reports/T66/videos/<id>.json`` (pipeline 3372ef3, label_policy v1
  rules re-applied as T67/T72/T75 do: T64 guard + v1 switches). 18 finished videos; v21 was not run.
- T78 stored final states (real label_policy v2 run on the same 18 + v21 + v135), read from the git ref
  given as ``--t78-ref`` (default ``origin/eval/T78``; fetch it by name first:
  ``git fetch origin eval/T78``). Replayed under label_policy v2.
- Production fixtures ``backend/app/tests/fixtures/prod_*/``: only the three benzene jobs (golden tune
  v135, named in their provenance). The three vitamin K fixtures are left out: their video is not
  identifiable as a tune video (no golden id; no tune row mentions vitamin K). Fixtures are exported
  results, not states, so they enter (a) and (b) only.
- Golden set ``research/claim-level/dataset``: ``split == tune`` rows only (``t67.tune_rows``); claims are
  matched with T72's automatic heuristic (``analyze_t72.match_video``, manual overrides off).
- ``annotations.json`` (this directory): hand annotation of every model-written critic objection.

What a stored state does NOT contain: the verifier's verdict before the critic loop, and every critic
review but the last. ``verification_results`` holds the last verdict, ``critic_results`` the last review.
What is inferred (see README): ``verification_revisions[cid] == 1`` means one REVISE_VERIFICATION review
happened; a search round after the first round that returned records is a critic RETRIEVE_MORE round
(rounds before it are empty-result broadening, which the critic does not drive). A claim with neither
was never re-verified, so its stored verdict IS its pre-critic verdict. For a re-verified claim the
pre-critic verdict is unknown; (c) then reports the set of labels reachable over every possible
pre-critic verdict.

Run from ``backend/``:
    git fetch origin eval/T78
    python ../evals/reports/T88/analyze_t88.py --out ../evals/reports/T88/analysis.json
"""
from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import itertools
import json
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t67 = _load("t67", BACKEND / "scripts" / "t67_label_rules_replay.py")
t72 = _load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")

from app.core.graph import judge as jg  # noqa: E402
from app.core.graph import routing as rt  # noqa: E402
from app.core.graph.routing import DEFAULT_BUDGETS  # noqa: E402
from app.core.graph.state import Verdict  # noqa: E402

T66_DIR = REPO / "evals" / "reports" / "T66" / "videos"
T78_PATH = "evals/reports/T78/videos"
FIXTURES = BACKEND / "app" / "tests" / "fixtures"
TUNE_PROD = ("prod_008c97a3", "prod_cf2ea579", "prod_f85f2daa")  # benzene, golden tune v135
LEFT_OUT_PROD = ("prod_3d48e75e", "prod_5cc07f48", "prod_d2bf4179")  # vitamin K: not identifiable as tune
OBJECTIONS = ("REVISE_VERIFICATION", "RETRIEVE_MORE", "ESCALATE")
ALT_VERDICTS = (Verdict.SUPPORTED, Verdict.CONTRADICTED, Verdict.MIXED,
                Verdict.INSUFFICIENT_EVIDENCE, Verdict.UNSUPPORTED)
DECISIVE = {"SUPPORTED", "CONTRADICTED"}
_MODULES = {"routing": rt, "judge": jg}


def _v(x):
    return x.get("value", x) if isinstance(x, dict) else getattr(x, "value", x)


# ------------------------------------------------------------------ policy


@contextmanager
def policy(name: str, **overrides: bool):
    old = {(m, s): getattr(_MODULES[m], s) for m, s, _ in rt.LABEL_POLICY_SWITCHES if hasattr(_MODULES[m], s)}
    rt.apply_label_policy(name)
    for switch, value in overrides.items():
        mod = next(_MODULES[m] for m, s, _ in rt.LABEL_POLICY_SWITCHES if s == switch)
        setattr(mod, switch, value)
    try:
        yield
    finally:
        for (m, s), v in old.items():
            setattr(_MODULES[m], s, v)


# ------------------------------------------------------------------ loading


def load_t66() -> list[tuple[str, dict]]:
    out = []
    for p in sorted(T66_DIR.glob("*.json"), key=lambda p: int(p.stem[1:])):
        rec = json.loads(p.read_text())
        if rec.get("status") == "finished":
            out.append((rec["video_id"], rec))
    return out


def load_t78(ref: str) -> list[tuple[str, dict]]:
    names = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{T78_PATH}"], cwd=REPO,
                           capture_output=True, text=True, check=True).stdout.split()
    out = []
    for n in sorted(names, key=lambda n: int(n[1:-5])):
        rec = json.loads(subprocess.run(["git", "show", f"{ref}:{T78_PATH}/{n}"], cwd=REPO,
                                        capture_output=True, text=True, check=True).stdout)
        if rec.get("status") == "finished":
            out.append((rec["video_id"], rec))
    return out


def load_prod() -> list[tuple[str, dict]]:
    out = []
    for d in TUNE_PROD:
        (p,) = list((FIXTURES / d).glob("*.json"))
        rec = json.loads(p.read_text())
        assert rec.get("golden_video_id") == "v135", d
        out.append((d, rec))
    return out


# ------------------------------------------------------------------ (a) per claim


def critic_rounds(trail: list[dict], round_key: str, new_key: str) -> tuple[int, list[int], int]:
    """(first verified round, critic-driven rounds, records those rounds added). Rounds before the
    first round that returned records are broadening (routing.claims_to_broaden), not the critic."""
    by_round: dict[int, int] = defaultdict(int)
    for t in trail or []:
        by_round[int(t.get(round_key) or 1)] += int(t.get(new_key) or 0)
    first, cum = None, 0
    for rnd in sorted(by_round):
        cum += by_round[rnd]
        if cum > 0:
            first = rnd
            break
    if first is None:
        return (max(by_round) if by_round else 0), [], 0
    later = [r for r in sorted(by_round) if r > first]
    return first, later, sum(by_round[r] for r in later)


def claim_rows_state(setname: str, vid: str, st: dict, ann: dict) -> list[dict]:
    rows = []
    cr = st.get("critic_results") or {}
    revs = st.get("verification_revisions") or {}
    atts = st.get("retrieval_attempts") or {}
    trails = st.get("search_trail") or {}
    stances = st.get("stance_results") or {}
    texts = {c["claim_id"]: c["claim_text"] for c in st.get("claims") or []}
    for cid, v in (st.get("verification_results") or {}).items():
        c = cr.get(cid) or {}
        first, later, added = critic_rounds(trails.get(cid) or [], "round", "new_records")
        rows.append(_row(setname, vid, cid, texts.get(cid, ""), _v((stances.get(cid) or {}).get("stance")),
                         _v(v["verdict"]), c, int(revs.get(cid, 0)), int(atts.get(cid, 0)), first, later, added, ann))
    return rows


def claim_rows_prod(job: str, rec: dict, ann: dict) -> list[dict]:
    rows = []
    for c in rec["claims"]:
        if not c.get("critic_reviews"):
            continue  # not verified (no critic review recorded)
        trail = (c.get("search_trail") or {}).get("pubmed_queries") or []
        first, later, added = critic_rounds(trail, "round", "new_records")
        stance = (c.get("stances") or [{}])[0].get("stance")
        last = c["critic_reviews"][-1]
        rows.append(_row(job, "v135", c["claim_id"], c["text"], stance, c["verdict"], last,
                         int(c.get("revisions") or 0), int(c.get("retrieval_attempts") or 0), first, later, added, ann))
    return rows


def _row(setname, vid, cid, text, stance, verdict, c, revs, atts, first, later, added, ann) -> dict:
    decision = _v(c.get("decision")) if c else None
    checks = list(c.get("checks") or []) if c else []
    reverified = revs > 0 or bool(later)
    issues = [i for i in (c.get("issues") or []) if "budget exhausted" not in i] if c else []
    exhausted = any("budget exhausted" in i for i in (c.get("issues") or [])) if c else False
    a = ann.get(f"{setname}/{vid}/{cid}")
    if decision != "APPROVE" and "model" in checks:
        assert a is not None, f"missing annotation {setname}/{vid}/{cid}"
    return {
        "set": setname, "video_id": vid, "claim_id": cid, "claim_text": text, "stance": stance,
        "verdict_after": verdict,
        "verdict_before": None if reverified else verdict,
        "verdict_before_known": not reverified,
        "critic_decision": decision or "none",
        "critic_checks": checks,
        "critic_layer": ("model" if "model" in checks else "code" if any(x.startswith("code:") for x in checks)
                         else "model_unavailable" if "model_unavailable" in checks else "none"),
        "budget_exhausted_note": exhausted,
        "n_issues": len(issues),
        "revisions": revs,
        "retrieval_attempts": atts,
        "first_verified_round": first,
        "critic_retrieval_rounds": len(later),
        "critic_rounds_added_records": added,
        "re_retrieval_added_records": bool(later) and added > 0,
        "reverified": reverified,
        "reviews_inferred_min": 1 + revs + len(later),
        "issues_category": (a or {}).get("category"),
        "issues_propose": (a or {}).get("proposed"),
        "issues_propose_different_verdict": ((a or {}).get("category") in ("different_explicit", "different_implicit")),
    }


# ------------------------------------------------------------------ (b) gold


def attach_gold(rows: list[dict], gold_claims: dict[str, list[dict]]) -> None:
    by_video: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        by_video[(r["set"], r["video_id"])].append(r)
    for (setname, vid), rs in by_video.items():
        gold = gold_claims.get(vid, [])
        sys_claims = [SimpleNamespace(claim_id=r["claim_id"], claim_text=r["claim_text"]) for r in rs]
        m = t72.match_video(vid, sys_claims, gold, False)
        gid = {g["claim_id"]: g for g in gold}
        for r in rs:
            g = m[r["claim_id"]]["gold"]
            r["gold_claim"] = g
            r["gold_verdict"] = gid[g]["claim_verdict"] if g else None
            r["gold_stance"] = gid[g]["speaker_stance"] if g else None


def direction(stored: str, proposed: str | None, gold: str) -> str:
    """Would the critic's proposed verdict move the stored verdict toward gold?"""
    if proposed is None:
        return "no_direction"
    if proposed == "weaker":
        if stored not in DECISIVE:
            return "no_direction"
        target = gold not in DECISIVE
    else:
        target = proposed == gold
    if target:
        return "toward"
    if stored == gold:
        return "away"
    return "sideways"


def gold_section(rows: list[dict]) -> dict:
    m = [r for r in rows if r.get("gold_verdict")]
    out: dict = {"claims": len(rows), "matched": len(m)}

    def acc(rs):
        n = len(rs)
        ok = sum(r["verdict_after"] == r["gold_verdict"] for r in rs)
        return {"n": n, "correct": ok, "share": round(ok / n, 3) if n else None}

    groups = {
        "approved": [r for r in m if r["critic_decision"] == "APPROVE"],
        "approved_first_time": [r for r in m if r["critic_decision"] == "APPROVE" and not r["reverified"]],
        "approved_after_revision_or_search": [r for r in m if r["critic_decision"] == "APPROVE" and r["reverified"]],
        "objected_last_review": [r for r in m if r["critic_decision"] in OBJECTIONS],
        "revise_exhausted": [r for r in m if r["critic_decision"] == "REVISE_VERIFICATION"],
        "retrieve_more_last": [r for r in m if r["critic_decision"] == "RETRIEVE_MORE"],
        "escalate": [r for r in m if r["critic_decision"] == "ESCALATE"],
        "reverified": [r for r in m if r["reverified"]],
        "never_reverified": [r for r in m if not r["reverified"]],
    }
    out["verdict_accuracy_vs_gold"] = {k: acc(v) for k, v in groups.items()}
    # Objections the model wrote: does their direction point toward gold?
    dirs: dict = defaultdict(Counter)
    for r in m:
        if r["critic_decision"] in OBJECTIONS and r["issues_category"]:
            dirs[r["issues_category"]][direction(r["verdict_after"], r["issues_propose"], r["gold_verdict"])] += 1
            dirs["_verdict_correct_by_category:" + r["issues_category"]][
                "correct" if r["verdict_after"] == r["gold_verdict"] else "wrong"] += 1
    out["objection_direction_vs_gold"] = {k: dict(v) for k, v in sorted(dirs.items())}
    out["escalate_rows"] = [{k: r[k] for k in ("set", "video_id", "claim_id", "verdict_after", "gold_verdict",
                                                "issues_category")} for r in groups["escalate"]]
    return out


def a_summary(rows: list[dict]) -> dict:
    dec = Counter(r["critic_decision"] for r in rows)
    layer = Counter(f'{r["critic_decision"]}/{r["critic_layer"]}' for r in rows)
    revise_model = [r for r in rows if r["critic_decision"] == "REVISE_VERIFICATION" and r["critic_layer"] == "model"]
    cats = Counter(r["issues_category"] for r in revise_model)
    agree = cats["agrees_explicit"] + cats["agrees_implicit"]
    diff = cats["different_explicit"] + cats["different_implicit"]
    return {
        "claims_reviewed": len(rows),
        "last_decision": dict(dec),
        "last_decision_by_layer": dict(layer),
        "revised_at_least_once": sum(r["revisions"] > 0 for r in rows),
        "critic_retrieval_happened": sum(r["critic_retrieval_rounds"] > 0 for r in rows),
        "critic_retrieval_added_records": sum(r["re_retrieval_added_records"] for r in rows),
        "critic_retrieval_records_total": sum(r["critic_rounds_added_records"] for r in rows),
        "reverified": sum(r["reverified"] for r in rows),
        "verdict_before_known": sum(r["verdict_before_known"] for r in rows),
        "verdict_before_unknown": sum(not r["verdict_before_known"] for r in rows),
        "approved_first_review": sum(r["critic_decision"] == "APPROVE" and not r["reverified"] for r in rows),
        "revise_model_last_reviews": len(revise_model),
        "revise_issue_categories": dict(cats),
        "revise_issues_agree_with_verdict": agree,
        "revise_issues_agree_share": round(agree / len(revise_model), 3) if revise_model else None,
        "revise_issues_propose_different": diff,
        "revise_issues_propose_different_explicit": cats["different_explicit"],
        "all_objection_categories": dict(Counter(r["issues_category"] for r in rows
                                                 if r["critic_decision"] in OBJECTIONS and r["issues_category"])),
    }


# ------------------------------------------------------------------ (c) judge replays


def no_critic(state: dict, rows_by_cid: dict[str, dict], *, reset_attempts: bool) -> dict:
    s = dict(state)
    s["critic_results"] = {}
    if reset_attempts:
        att = dict(state.get("retrieval_attempts") or {})
        for cid, r in rows_by_cid.items():
            if r["critic_retrieval_rounds"]:
                att[cid] = r["first_verified_round"]
        s["retrieval_attempts"] = att
    return s


def keep_critic_only(state: dict, keep: set[str]) -> dict:
    """Option (ii) estimate: a challenge counts only where the annotation says the issues propose a
    different verdict; every other model REVISE is treated as APPROVE (code findings are kept)."""
    s = dict(state)
    cr = {}
    for cid, c in (state.get("critic_results") or {}).items():
        model_revise = c.decision.value == "REVISE_VERIFICATION" and "model" in (c.checks or []) \
            and not any(x.startswith("code:") for x in (c.checks or []))
        if model_revise and cid not in keep:
            c = c.model_copy(update={"decision": rt.CriticDecision.APPROVE, "issues": [], "requires_review": False})
        cr[cid] = c
    s["critic_results"] = cr
    return s


def judge(state: dict) -> dict:
    out = t67.run_judge(state)
    reasons = out["reasons"]
    kinds = Counter(x.split(":", 1)[0] for x in reasons)
    return {"label": out["label"], "rule": out["rule"], "deciding": out["deciding"], "review": out["review"],
            "reason_counts": dict(kinds), "n_reasons": len(reasons)}


def reachable_labels(state: dict, unknown: list[str]) -> list[str]:
    """Labels the judge can give when the verdicts of ``unknown`` claims may be anything (critic removed)."""
    views, _ = jg.claim_views(state, DEFAULT_BUDGETS)
    checkable = [c for c in state.get("claims") or [] if c.requires_verification]
    frame = state.get("video_frame")
    idx = {v.claim_id: i for i, v in enumerate(views)}
    unknown = [c for c in unknown if c in idx]

    def label_with(assign: dict[str, Verdict]) -> str:
        vs = list(views)
        for cid, verdict in assign.items():
            i = idx[cid]
            new = vs[i].verification.model_copy(update={"verdict": verdict, "supporting_evidence_ids": [],
                                                        "contradicting_evidence_ids": []})
            if verdict == Verdict.UNSUPPORTED and not rt.unproven_allowed(state, new, DEFAULT_BUDGETS):
                new = new.model_copy(update={"verdict": Verdict.INSUFFICIENT_EVIDENCE})
            vs[i] = dataclasses.replace(vs[i], verification=new)
        return jg.decide(vs, has_claims=bool(checkable), video_frame=frame).label.value

    labels: set[str] = set()
    if len(unknown) <= 6:
        for combo in itertools.product(ALT_VERDICTS, repeat=len(unknown)):
            labels.add(label_with(dict(zip(unknown, combo))))
        return sorted(labels)
    # Many unknown claims: only valid when the label depends on which (stance, verdict) pairs exist
    # (v1: no set-aside or central-aggregation switch on). Claims with the same stance are then
    # interchangeable, so each stance group needs only the subsets of verdicts it can show.
    assert not (jg.THIN_CONTRADICTION_RULE or rt.context_mismatch_rule_on() or rt.CENTRAL_AGGREGATION)
    groups: dict = defaultdict(list)
    for cid in unknown:
        groups[views[idx[cid]].stance].append(cid)
    options = []
    for _stance, cids in groups.items():
        opts = []
        for k in range(1, min(len(cids), len(ALT_VERDICTS)) + 1):
            for sub in itertools.combinations(ALT_VERDICTS, k):
                opts.append({cid: sub[i % k] for i, cid in enumerate(cids)})
        options.append(opts)
    for parts in itertools.product(*options):
        assign = {}
        for p in parts:
            assign.update(p)
        labels.add(label_with(assign))
    return sorted(labels)


def replay(setname: str, videos: list[tuple[str, dict]], pol: str, rows: list[dict], gold: dict,
           ann_keep: dict[str, set[str]], guard: bool, overrides: dict | None = None) -> list[dict]:
    by_vid: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in rows:
        by_vid[r["video_id"]][r["claim_id"]] = r
    out = []
    for vid, rec in videos:
        assert gold[vid]["split"] == "tune", vid
        state = t67._STATE.validate_python(rec["state"])
        if guard:
            state = t67.apply_t64_guard(state)
        rmap = by_vid.get(vid, {})
        unknown = [cid for cid, r in rmap.items() if r["reverified"]]
        with policy(pol, **(overrides or {})):
            row = {"video_id": vid, "gold": gold[vid]["video_level_label"], "stored_label": rec.get("label"),
                   "as_stored": judge(state),
                   "no_critic_reasons": judge(no_critic(state, rmap, reset_attempts=False)),
                   "no_critic_loop": judge(no_critic(state, rmap, reset_attempts=True)),
                   "structured_explicit": judge(keep_critic_only(state, ann_keep["explicit"].get(vid, set()))),
                   "structured_any": judge(keep_critic_only(state, ann_keep["any"].get(vid, set()))),
                   "reverified_claims": sorted(unknown, key=lambda c: int(c[1:]))}
            row["no_critic_loop_reachable_labels"] = reachable_labels(
                no_critic(state, rmap, reset_attempts=True), unknown)
        out.append(row)
    return out


CONFIGS = ("as_stored", "no_critic_reasons", "no_critic_loop", "structured_explicit", "structured_any")


def summarize(rows: list[dict], only: set[str] | None = None) -> dict:
    rs = [r for r in rows if only is None or r["video_id"] in only]
    out = {"videos": len(rs)}
    for k in CONFIGS:
        reasons = Counter()
        for r in rs:
            reasons.update(r[k]["reason_counts"])
        out[k] = {
            "correct": sum(r[k]["label"] == r["gold"] for r in rs),
            "sent_to_review": sum(r[k]["review"] for r in rs),
            "reason_counts": dict(sorted(reasons.items())),
            "budget_exhausted": reasons.get("budget_exhausted", 0),
            "second_check_disagreed": reasons.get("second_check_disagreed", 0),
            "critic_escalated": reasons.get("critic_escalated", 0),
            "second_check_group": sum(reasons.get(x, 0) for x in
                                      ("critic_escalated", "second_check_disagreed", "validation_failed", "low_confidence")),
            "incomplete_group": sum(reasons.get(x, 0) for x in
                                    ("analysis_incomplete", "verification_failed", "budget_exhausted", "guardrail")),
            "videos_with_incomplete_group": sum(
                any(r[k]["reason_counts"].get(x) for x in ("analysis_incomplete", "verification_failed",
                                                           "budget_exhausted", "guardrail")) for r in rs),
            "videos_with_second_check_group": sum(
                any(r[k]["reason_counts"].get(x) for x in ("critic_escalated", "second_check_disagreed",
                                                           "validation_failed", "low_confidence")) for r in rs),
        }
    out["label_changes_vs_as_stored"] = {
        k: [{"video_id": r["video_id"], "gold": r["gold"], "as_stored": r["as_stored"]["label"], k: r[k]["label"]}
            for r in rs if r[k]["label"] != r["as_stored"]["label"]] for k in CONFIGS[1:]}
    reach = [len(r["no_critic_loop_reachable_labels"]) for r in rs]
    out["no_critic_loop_reachable"] = {
        "videos_label_fixed_whatever_the_unknown_verdicts": sum(n == 1 for n in reach),
        "videos_gold_reachable": sum(r["gold"] in r["no_critic_loop_reachable_labels"] for r in rs),
        "videos_as_stored_correct": sum(r["as_stored"]["label"] == r["gold"] for r in rs),
        "best_case_correct": sum(r["gold"] in r["no_critic_loop_reachable_labels"] for r in rs),
        "worst_case_correct": sum(r["no_critic_loop_reachable_labels"] == [r["gold"]] for r in rs),
    }
    return out


# ------------------------------------------------------------------ main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--t78-ref", default="origin/eval/T78")
    ap.add_argument("--out", default=str(HERE / "analysis.json"))
    a = ap.parse_args(argv)

    gold, gclaims_list = t67.tune_rows()
    assert all(r["split"] == "tune" for r in gold.values())
    gclaims: dict[str, list[dict]] = defaultdict(list)
    for r in gclaims_list:
        gclaims[r["video_id"]].append(r)
    ann = json.loads((HERE / "annotations.json").read_text())["annotations"]

    t66 = load_t66()
    t78 = load_t78(a.t78_ref)
    prod = load_prod()
    for vid, _ in [*t66, *t78]:
        assert gold[vid]["split"] == "tune", vid

    rows66 = [r for vid, rec in t66 for r in claim_rows_state("T66", vid, rec["state"], ann)]
    rows78 = [r for vid, rec in t78 for r in claim_rows_state("T78", vid, rec["state"], ann)]
    rowsp = [r for job, rec in prod for r in claim_rows_prod(job, rec, ann)]
    for rows in (rows66, rows78, rowsp):
        attach_gold(rows, gclaims)
    used = {f'{r["set"]}/{r["video_id"]}/{r["claim_id"]}' for r in [*rows66, *rows78, *rowsp]}
    assert set(ann) <= used, sorted(set(ann) - used)

    def keep(rows, cats):
        k: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            if r["issues_category"] in cats:
                k[r["video_id"]].add(r["claim_id"])
        return {"explicit": k} if cats == ("different_explicit",) else {"any": k}

    def keeps(rows):
        return {**keep(rows, ("different_explicit",)), **keep(rows, ("different_explicit", "different_implicit"))}

    rep66 = replay("T66", t66, "v1", rows66, gold, keeps(rows66), guard=True)
    # T78 ran label_policy v2 as it was on 2026-11-29, with CENTRAL_AGGREGATION on (its preflight.json);
    # the lead turned that switch off in v2 afterwards. "As stored" = as run; v2 as it is now is a side table.
    t78_switches = json.loads(subprocess.run(["git", "show", f"{a.t78_ref}:evals/reports/T78/preflight.json"],
                                             cwd=REPO, capture_output=True, text=True, check=True).stdout)["applied"]
    t78_over = {k: v for k, v in t78_switches.items() if rt.LABEL_POLICIES["v2"].get(k) != v}
    rep78 = replay("T78", t78, "v2", rows78, gold, keeps(rows78), guard=False, overrides=t78_over)
    rep78_now = replay("T78", t78, "v2", rows78, gold, keeps(rows78), guard=False)

    # The as-stored replay must reproduce the stored T78 labels and T75's v1 labels on T66.
    t75 = {x["video_id"]: x["v1"]["label"] for x in json.loads(
        (REPO / "evals" / "reports" / "T75" / "replay.json").read_text())["A"]}
    for r in rep66:
        assert r["as_stored"]["label"] == t75[r["video_id"]], (r["video_id"], r["as_stored"]["label"], t75[r["video_id"]])
    for r in rep78:
        assert r["as_stored"]["label"] == r["stored_label"], (r["video_id"], r["as_stored"]["label"], r["stored_label"])

    t66_ids = {vid for vid, _ in t66}
    analysis = {
        "task": "T88",
        "spend_usd": 0.0,
        "model_calls": 0,
        "code_revision": t67.code_revision(),
        "inputs": {
            "t66": {"dir": "evals/reports/T66/videos", "videos": [v for v, _ in t66], "policy": "v1 (+T64 guard)",
                    "not_run": ["v21"]},
            "t78": {"ref": a.t78_ref, "videos": [v for v, _ in t78],
                    "policy": "v2 as run (preflight.json switches; CENTRAL_AGGREGATION on)"},
            "prod_fixtures_used": list(TUNE_PROD),
            "prod_fixtures_left_out": {d: "vitamin K video: not identifiable as a tune video" for d in LEFT_OUT_PROD},
            "gold": "research/claim-level/dataset, split == tune rows only; T72 automatic matching",
        },
        "missing_from_stored_states": [
            "the verifier's verdict before the critic loop (only the last verdict is stored)",
            "every critic review but the last one (critic_results keeps one review per claim)",
            "the critic's issues on the first review of a claim that was later approved",
            "which search rounds the critic asked for (inferred: rounds after the first round that returned records)",
        ],
        "a": {"T66": a_summary(rows66), "T78": a_summary(rows78), "prod_v135": a_summary(rowsp)},
        "b": {"T66": gold_section(rows66), "T78": gold_section(rows78), "prod_v135": gold_section(rowsp)},
        "c": {
            "T66_v1": summarize(rep66),
            "T78_v2_18": summarize(rep78, t66_ids),
            "T78_v2_all20": summarize(rep78),
            "T78_v2_as_run_overrides": t78_over,
            "T78_v2_current_18": summarize(rep78_now, t66_ids),
            "videos": {"T66": rep66, "T78": rep78, "T78_v2_current": rep78_now},
        },
        "claims": {"T66": rows66, "T78": rows78, "prod_v135": rowsp},
    }
    Path(a.out).write_text(json.dumps(analysis, indent=1, ensure_ascii=False) + "\n")
    for name in ("T66_v1", "T78_v2_18", "T78_v2_all20", "T78_v2_current_18"):
        s = analysis["c"][name]
        print(name, {k: (s[k]["correct"], s[k]["budget_exhausted"], s[k]["second_check_disagreed"],
                         s[k]["videos_with_incomplete_group"], s[k]["sent_to_review"]) for k in CONFIGS},
              s["no_critic_loop_reachable"])
    for name in ("T66", "T78", "prod_v135"):
        print(name, json.dumps(analysis["a"][name]))
        print(name, json.dumps(analysis["b"][name]["verdict_accuracy_vs_gold"]))
        print(name, json.dumps(analysis["b"][name]["objection_direction_vs_gold"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
