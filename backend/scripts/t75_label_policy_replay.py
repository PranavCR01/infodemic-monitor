"""T75 (d): offline replay of label_policy v1 vs v2. No model or API calls ($0).

Inputs (all already in the repo, plus the T38 frozen evidence that T67 / T72 / T74 also read):

A. **T66's 18 finished tune videos** (``evals/reports/T66/videos``, stored final states), with
   T72's harness (``evals/reports/T72_error_analysis/analyze_t72.py``: gold matching, the
   counterfactual state edits) and T74's recorded verify_v5 / stance_v3 answers
   (``app.evaluation.verify_v5_gate``). Configurations:
   - ``v1``: label_policy v1 on the stored states (T64 guard re-applied, as T67 / T72 do). It
     must reproduce T72's config-b label, rule and deciding claims on every video (asserted).
   - ``v2``: label_policy v2 = T74's overlay (code post-check on every verdict, the recorded
     answers on the T72 gate claims) + T75's recorded extraction answers (role, check_worthy;
     ``app.evaluation.claim_selection_gate``) + selection (unselected claims lose their verdicts)
     + T74's recorded frames.
   - decompositions: ``v2_stored_verdicts`` (no T74 overlay), ``v2_no_cap`` (roles, but every
     claim verified), ``v2_oracle_roles`` (T72's gold match as the role), and the THIN rule
     (T67 change 2) on top of v1 and of v2.
   - counterfactuals as T72's: gold verdicts on matched claims, and gold verdicts + stances,
     under v1 and v2; central-only under v1.
   - role sensitivity: each recorded answer flipped (central <-> peripheral) under v2.
B. **The golden set's own claims for every in-scope tune video** (T67's input B), reported for
   (i) T66's 18 and (ii) the other tune videos: v1; v2 (T74's code-only post-check; no role
   answers, so every claim is central and check-worthy); v2 + THIN; v1 + THIN; and v2 with
   every gold claim given the same role, so selection keeps the first five in video order
   (``v2_cap5_order``: what the cap alone costs).
C. **Central-claim extraction against gold**, meaning-based matching (``app.evaluation.
   error_analysis.matching.meaning_match``, deterministic): all system claims, central claims,
   central check-worthy claims and the selected claims, against the gold claims.

Test split never read: T67's ``tune_rows`` keeps ``split == tune`` rows of ``videos.csv`` and
then only those videos' claims; every row and every T66 video is asserted tune before use, and
the frozen evidence's keys are asserted to be tune videos.

    python scripts/t75_label_policy_replay.py --out ../evals/reports/T75/replay.json   # from backend/
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t67 = _load("t67", HERE / "t67_label_rules_replay.py")
t72 = _load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")

from app.core.graph import claim_selection as cs  # noqa: E402
from app.core.graph import judge as jg  # noqa: E402
from app.core.graph import routing as rt  # noqa: E402
from app.core.graph.state import ClaimRole  # noqa: E402
from app.evaluation import claim_selection_gate as gate  # noqa: E402
from app.evaluation import verify_v5_gate as g5  # noqa: E402
from app.evaluation.error_analysis.matching import meaning_match  # noqa: E402

T66_DIR = REPO / "evals" / "reports" / "T66" / "videos"
T72_ANALYSIS = REPO / "evals" / "reports" / "T72_error_analysis" / "analysis.json"
MILDER = {"MISINFO": 0, "CANNOT_RECOGNIZE": 1, "NO_MISINFO": 2, "DEBUNKING": 2}  # T67's distance
_MODULES = {"routing": rt, "judge": jg}


@contextmanager
def policy(name: str, **overrides: bool):
    """Apply a label policy (plus switch overrides) for the block, then restore every switch."""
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


def judge_under(state, name: str, **overrides) -> dict:
    with policy(name, **overrides):
        out = t67.run_judge(state)
    return {k: out[k] for k in ("label", "basis", "rule", "deciding", "review", "reasons")}


def with_frame(state, vid: str):
    frame = gate.frame_of(vid)
    if frame is None:
        return state
    out = dict(state)
    out["video_frame"] = frame
    return out


def all_selected(state, vid: str, source=None):
    """Roles recorded, every claim verified (no cap): the aggregation without selection."""
    answers = gate.answers_for(vid, state, source if source is not None else gate.RECORDED_ROLES)
    out = dict(state)
    out["claim_roles"] = {cid: ClaimRole(claim_id=cid, role=r, check_worthy=cw, selected=True)
                          for cid, (r, cw) in answers.items()}
    return out


def v2_state(base, vid: str, source=None, *, overlay: bool = True):
    s = g5.overlay_state(base, vid)[0] if overlay else base
    s, _ = gate.selection_state(s, vid, source)
    return with_frame(s, vid)


# ------------------------------------------------------------------ A


def replay_t66(gold_rows: dict) -> tuple[list[dict], dict]:
    t72_ref = json.loads(T72_ANALYSIS.read_text())["videos"]
    gold_claims: dict[str, list[dict]] = {}
    _, claims = t67.tune_rows()
    for r in claims:
        gold_claims.setdefault(r["video_id"], []).append(r)
    rows, sens = [], []
    for path in sorted(T66_DIR.glob("*.json"), key=lambda p: int(p.stem[1:])):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        vid = rec["video_id"]
        assert gold_rows[vid]["split"] == "tune", vid
        base = t67.apply_t64_guard(t67._STATE.validate_python(rec["state"]))
        gold = gold_claims.get(vid, [])
        gold_by_id = {g["claim_id"]: g for g in gold}
        m = t72.match_video(vid, list(base["claims"]), gold, False)
        matched = {cid for cid, x in m.items() if x["gold"]}
        overlay = g5.overlay_state(base, vid)[0]
        oracle = gate.oracle_roles(vid, matched, base)

        row = {"video_id": vid, "gold": gold_rows[vid]["video_level_label"]}
        row["v1"] = judge_under(base, "v1")
        ref = t72_ref[vid]["system"]
        assert (row["v1"]["label"], row["v1"]["rule"], row["v1"]["deciding"]) == (
            ref["label"], ref["rule"], ref["deciding"]), (vid, row["v1"], ref)
        v2s = v2_state(base, vid)
        row["v2"] = judge_under(v2s, "v2")
        roles = v2s.get("claim_roles") or {}
        row["selected"] = [cid for cid, x in roles.items() if x.selected]
        row["roles"] = {cid: [x.role, x.check_worthy, x.selected, x.rank] for cid, x in roles.items()}
        row["v2_stored_verdicts"] = judge_under(v2_state(base, vid, overlay=False), "v2")
        row["v2_no_cap"] = judge_under(with_frame(all_selected(overlay, vid), vid), "v2")
        row["v2_oracle_roles"] = judge_under(v2_state(base, vid, oracle), "v2")
        row["v1_thin"] = judge_under(base, "v1", THIN_CONTRADICTION_RULE=True)
        row["v2_thin"] = judge_under(v2s, "v2", THIN_CONTRADICTION_RULE=True)
        row["t74_recorded_v1_rules"] = judge_under(overlay, "v1")  # T74's 12/18 configuration
        # T72 counterfactuals, v1 (must match T72) and v2.
        cf_gv = t72.substitute(base, m, gold_by_id, verdict=True)
        cf_gvs = t72.substitute(base, m, gold_by_id, verdict=True, stance=True)
        row["cf_v1_central_only"] = judge_under(t72.keep_only(base, matched), "v1")
        row["cf_v1_gold_verdicts"] = judge_under(cf_gv, "v1")
        row["cf_v1_gold_verdicts_stances"] = judge_under(cf_gvs, "v1")
        assert row["cf_v1_central_only"]["label"] == t72_ref[vid]["auto"]["cf_central_only"]["label"], vid
        assert row["cf_v1_gold_verdicts"]["label"] == t72_ref[vid]["auto"]["cf_gold_verdicts"]["label"], vid
        ov_gv = t72.substitute(overlay, m, gold_by_id, verdict=True)
        ov_gvs = t72.substitute(overlay, m, gold_by_id, verdict=True, stance=True)
        row["cf_v2_gold_verdicts"] = judge_under(with_frame(gate.selection_state(ov_gv, vid)[0], vid), "v2")
        row["cf_v2_gold_verdicts_stances"] = judge_under(with_frame(gate.selection_state(ov_gvs, vid)[0], vid), "v2")
        row["gold_matched"] = sorted(matched, key=lambda c: int(c[1:]))
        rows.append(row)

        # Role sensitivity: flip one recorded answer at a time.
        for c in base["claims"]:
            key = (vid, c.claim_id)
            role, cw = gate.RECORDED_ROLES[key]
            flipped = (gate.A, cw) if cs.is_central(role) else (gate.T, cw)
            src = {**gate.RECORDED_ROLES, key: flipped}
            got = judge_under(v2_state(base, vid, src), "v2")
            if got["label"] != row["v2"]["label"]:
                sens.append({"video_id": vid, "claim": c.claim_id, "recorded": [role, cw], "flipped": list(flipped),
                             "label_v2": row["v2"]["label"], "label_flipped": got["label"], "gold": row["gold"]})
    return rows, {"flips_changing_label": sens, "claims_tried": sum(1 for _ in gate.RECORDED_ROLES)}


# ------------------------------------------------------------------ B


def replay_golden(gold_rows: dict, claims: list[dict]) -> list[dict]:
    frozen = t67.load_frozen(None)
    tune_ids = set(gold_rows)
    assert all(k.split(":", 1)[0] in tune_ids for k in (frozen.get("claims") or {})), "frozen evidence not tune-only"
    cache = t67.evidence_cache()
    by_video: dict[str, list[dict]] = {}
    for r in claims:
        by_video.setdefault(r["video_id"], []).append(r)
    out, missing = [], []
    for vid in sorted((v for v in gold_rows if t67.in_scope(gold_rows[v])), key=lambda x: (len(x), x)):
        assert gold_rows[vid]["split"] == "tune"
        state = t67.golden_state(vid, by_video.get(vid, []), frozen, cache, missing)
        v5, _ = _code_only(state)
        cap = dict(v5)
        cap["claim_roles"] = cs.select_claims(list(state["claims"]), {c.claim_id: (gate.T, True) for c in state["claims"]})
        skip = set(cs.unselected_ids(cap["claim_roles"]))
        cap["verification_results"] = {k: v for k, v in v5["verification_results"].items() if k not in skip}
        row = {"video_id": vid, "gold": gold_rows[vid]["video_level_label"], "in_t66": vid in g5.T66_VIDEOS,
               "n_claims": len(state["claims"]),
               "v1": judge_under(state, "v1"), "v2": judge_under(v5, "v2"),
               "v1_thin": judge_under(state, "v1", THIN_CONTRADICTION_RULE=True),
               "v2_thin": judge_under(v5, "v2", THIN_CONTRADICTION_RULE=True),
               "v2_cap5_order": judge_under(cap, "v2"), "cap5_dropped": sorted(skip, key=lambda c: int(c[1:]))}
        out.append(row)
    return out


def _code_only(state):
    """T74's code-only post-check on golden verdicts, with the claim's cited records."""
    evidence = state.get("retrieved_evidence") or {}
    results = dict(state["verification_results"])
    for cid, v in list(results.items()):
        results[cid] = g5.apply_v5_post_check(v, evidence.get(cid, []), evidence_conflict=None, evidence_context=None)
    out = dict(state)
    out["verification_results"] = results
    return out, None


# ------------------------------------------------------------------ C


def extraction(rows: list[dict], gold_rows: dict) -> dict:
    _, claims = t67.tune_rows()
    gold_claims: dict[str, list[str]] = {}
    for r in claims:
        gold_claims.setdefault(r["video_id"], []).append(r["claim_text"])
    per, tot = {}, Counter()
    for row in rows:
        vid = row["video_id"]
        rec = json.loads((T66_DIR / f"{vid}.json").read_text())
        sys_claims = {c["claim_id"]: c["claim_text"] for c in rec["state"].get("claims") or []}
        roles = row["roles"]
        sets = {
            "all": list(sys_claims),
            "central": [c for c in sys_claims if cs.is_central(roles[c][0])],
            "central_check_worthy": [c for c in sys_claims if cs.is_central(roles[c][0]) and roles[c][1]],
            "selected": [c for c in sys_claims if roles[c][2]],
        }
        gold = gold_claims.get(vid, [])
        per[vid] = {"gold": len(gold)}
        for name, ids in sets.items():
            pairs = meaning_match(gold, [sys_claims[c] for c in ids])
            per[vid][name] = {"pred": len(ids), "matched": len(pairs)}
            tot[f"{name}_pred"] += len(ids)
            tot[f"{name}_matched"] += len(pairs)
        tot["gold"] += len(gold)
    summary = {}
    for name in ("all", "central", "central_check_worthy", "selected"):
        p, mt = tot[f"{name}_pred"], tot[f"{name}_matched"]
        summary[name] = {"pred": p, "matched": mt, "gold": tot["gold"],
                         "precision": round(mt / p, 3) if p else None,
                         "recall": round(mt / tot["gold"], 3) if tot["gold"] else None}
    return {"summary": summary, "per_video": per,
            "matcher": "meaning_match (overlap coefficient >= 0.6, >= 2 shared content words, one-to-one)"}


# ------------------------------------------------------------------ summary


def correct(rows, key) -> list[str]:
    return [r["video_id"] for r in rows if r[key]["label"] == r["gold"]]


def softened(rows, a: str, b: str) -> list[dict]:
    return [{"video_id": r["video_id"], "gold": r["gold"], a: r[a]["label"], b: r[b]["label"],
             "rule": r[b]["rule"], "deciding": r[b]["deciding"], "review": r[b]["review"]}
            for r in rows if r[a]["label"] == "MISINFO" and MILDER[r[b]["label"]] > 0]


def summarise(a_rows, sens, b_rows, ext) -> dict:
    keys_a = ("v1", "v2", "v2_stored_verdicts", "v2_no_cap", "v2_oracle_roles", "v1_thin", "v2_thin",
              "t74_recorded_v1_rules", "cf_v1_central_only", "cf_v1_gold_verdicts", "cf_v1_gold_verdicts_stances",
              "cf_v2_gold_verdicts", "cf_v2_gold_verdicts_stances")
    v1_right = set(correct(a_rows, "v1"))
    a = {k: {"correct": len(correct(a_rows, k)), "n": len(a_rows), "ids": correct(a_rows, k)} for k in keys_a}
    a["v2_lost_vs_v1"] = sorted(v1_right - set(correct(a_rows, "v2")))
    a["v2_gained_vs_v1"] = sorted(set(correct(a_rows, "v2")) - v1_right)
    a["softened_misinfo_v1_to_v2"] = softened(a_rows, "v1", "v2")
    a["thin_changes_v2"] = [r["video_id"] for r in a_rows if r["v2"]["label"] != r["v2_thin"]["label"]]
    a["thin_changes_v1"] = [r["video_id"] for r in a_rows if r["v1"]["label"] != r["v1_thin"]["label"]]
    a["reviewed"] = {k: sum(r[k]["review"] for r in a_rows) for k in ("v1", "v2")}
    a["role_sensitivity"] = sens
    deciding = {}
    for r in a_rows:
        peripheral = [c for c in r["v2"]["deciding"] if not cs.is_central(r["roles"][c][0])]
        deciding[r["video_id"]] = {"v1": r["v1"]["deciding"], "v2": r["v2"]["deciding"],
                                   "v2_peripheral_deciding": peripheral,
                                   "v1_deciding_peripheral": [c for c in r["v1"]["deciding"]
                                                              if not cs.is_central(r["roles"][c][0])]}
    a["deciding"] = deciding

    def group(rows):
        out = {"videos": len(rows)}
        for k in ("v1", "v2", "v1_thin", "v2_thin", "v2_cap5_order"):
            out[k] = len(correct(rows, k))
        out["v2_changed_vs_v1"] = [r["video_id"] for r in rows if r["v1"]["label"] != r["v2"]["label"]]
        out["thin_changes_v2"] = [r["video_id"] for r in rows if r["v2"]["label"] != r["v2_thin"]["label"]]
        out["thin_worse_v2"] = [r["video_id"] for r in rows
                                if r["v2"]["label"] == r["gold"] and r["v2_thin"]["label"] != r["gold"]]
        out["thin_better_v2"] = [r["video_id"] for r in rows
                                 if r["v2"]["label"] != r["gold"] and r["v2_thin"]["label"] == r["gold"]]
        out["cap5_changes"] = [r["video_id"] for r in rows if r["v2"]["label"] != r["v2_cap5_order"]["label"]]
        out["cap5_worse"] = [r["video_id"] for r in rows
                             if r["v2"]["label"] == r["gold"] and r["v2_cap5_order"]["label"] != r["gold"]]
        out["softened_misinfo_v1_to_v2"] = softened(rows, "v1", "v2")
        out["softened_misinfo_v1_to_v2_cap5"] = softened(rows, "v1", "v2_cap5_order")
        return out

    return {"A_t66_18": a, "B_golden_t66_18": group([r for r in b_rows if r["in_t66"]]),
            "B_golden_other_tune": group([r for r in b_rows if not r["in_t66"]]),
            "C_extraction": ext["summary"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    gold_rows, claims = t67.tune_rows()
    assert all(r["split"] == "tune" for r in gold_rows.values())
    assert rt.matching_label_policy() == "v1", "run with the shipped switches (label_policy v1)"
    a_rows, sens = replay_t66(gold_rows)
    b_rows = replay_golden(gold_rows, claims)
    ext = extraction(a_rows, gold_rows)
    res = {"code_revision": t67.code_revision(), "policies": rt.LABEL_POLICIES,
           "synthetic": {"recorded_roles": gate.SYNTHETIC, "t74_recorded_replies": True},
           "summary": summarise(a_rows, sens, b_rows, ext), "A": a_rows, "B": b_rows, "C": ext}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    print(json.dumps(res["summary"], indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
