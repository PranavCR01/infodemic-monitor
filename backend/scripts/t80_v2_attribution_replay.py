"""T80: free offline replay attributing label_policy v2's drop on T78's real-model states.

**No model or API calls ($0).** Only the deterministic downstream code runs: ``judge.judge``
with no model caller (template explanation), ``review_policy.evaluate`` and, where a
configuration needs it, the T74 post-check undone from its own stored codes. The script also
blocks outbound sockets and clears provider API keys before it reads anything (``no_network``),
so a model client constructed by mistake fails instead of calling out.

Input: T78's per-video final states (``evals/reports/T78/videos/<id>.json`` on
``origin/eval/T78``, PR #168), read with ``git show`` (default) or from ``--t78-dir``. They
carry the real-model claims, roles, check_worthy, selection, stances, frames, verdicts (after the
critic loop and the T74 post-check), evidence and review inputs. Nothing upstream of the judge is
re-run.

Configurations (switches set through ``routing.apply_label_policy`` plus overrides, then
restored):

- ``R0``: label_policy v2 exactly as T78 ran it. Must reproduce T78's stored label, rule,
  deciding claims and review reasons on every video (asserted; the script stops otherwise).
- ``R1``: v2 with ``CENTRAL_AGGREGATION`` off: every verified claim can decide.
- ``R2``: v2 with ``CLAIM_SELECTION`` and ``CENTRAL_AGGREGATION`` off. The judge never reads
  ``CLAIM_SELECTION`` (it only picks which claims are searched and verified), and unselected
  claims have no verdict in the stored state, so R2 judges exactly the verified claims and is
  identical to R1 by construction (asserted). It is a lower bound on "selection off": the
  unselected claims were never checked.
- ``R3``: label_policy v1 (T67 changes as shipped; CONTEXT_MISMATCH_RULE, CLAIM_CONTEXT,
  VERIFY_V5, CLAIM_SELECTION, CENTRAL_AGGREGATION off) on T78's verdicts with the T74 post-check
  adjustments undone (``undo_v5``). ``R3_stored`` is the same rules on the stored (adjusted)
  verdicts, for sensitivity.
- ``R4``: R1 with the T74 post-check adjustments undone (the model's raw verdict wherever a
  ``verdict_adjusted:contradicted_to_*`` code records that the post-check changed it).
- Gold-verdict counterfactual (T72's harness: ``match_video`` + ``substitute``): gold verdicts
  on matched *verified* claims, judged under v1 and v2 (``cf_gold_v1``, ``cf_gold_v2``); and an
  upper bound that also gives matched *unselected* claims their gold verdict (they have a
  real-model stance but were never verified): ``cf_gold_all_v1`` / ``cf_gold_all_v2``.
- ``S_keep_off`` (sensitivity only): R3 with T67 change 1 off (a verdict the critic still
  objected to when its budget ran out abstains). Change 1 is on in both v1 and v2.

Retrieval (T73): for every verified claim, the matched gold claim's cited PMIDs found in the
claim's retrieved and kept pools (T72's ``gold_cited_presence``), and the INSUFFICIENT rate.

Test split never read: ``t67.tune_rows`` keeps only ``split == tune`` rows of ``videos.csv``
(and only those videos' claims); every T78 video is asserted tune before its state is used.

    python scripts/t80_v2_attribution_replay.py --out ../evals/reports/T80/replay.json   # from backend/
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

T78_REF = "origin/eval/T78"
T78_PATH = "evals/reports/T78/videos"
# T78's run order: v135, T66's 18 in T66's declared order, then v21.
T78_ORDER = ("v135", "v95", "v65", "v176", "v69", "v109", "v150", "v11", "v39", "v23", "v120", "v92", "v114",
             "v71", "v88", "v122", "v94", "v78", "v87", "v21")
EXTRA = ("v135", "v21")  # not in T66's 18
CONFIGS = ("R0", "R1", "R2", "R3", "R3_stored", "R4", "S_keep_off")
API_KEY_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "NCBI_API_KEY")


class NetworkBlocked(RuntimeError):
    pass


@contextmanager
def no_network():
    """Refuse every outbound connection (and DNS) for the block, and hide provider keys."""
    saved_env = {k: os.environ.pop(k) for k in API_KEY_VARS if k in os.environ}
    orig_connect, orig_connect_ex, orig_gai = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def refuse(*_a, **_k):
        raise NetworkBlocked("T80 is an offline replay: network access is blocked")

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = refuse, refuse, refuse
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = orig_connect, orig_connect_ex, orig_gai
        os.environ.update(saved_env)


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t67 = _load("t67", HERE / "t67_label_rules_replay.py")
t72 = _load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")

from app.core.graph import judge as jg  # noqa: E402
from app.core.graph import routing as rt  # noqa: E402
from app.core.graph import verifier as vf  # noqa: E402
from app.core.graph.state import Stance, Verdict, VerificationResult  # noqa: E402

_MODULES = {"routing": rt, "judge": jg}
T75_REPLAY = REPO / "evals" / "reports" / "T75" / "replay.json"


# ------------------------------------------------------------------ switches


@contextmanager
def policy(name: str, **overrides: bool):
    """Apply a label policy plus overrides for the block, then restore every switch."""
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


CONFIG_SWITCHES = {
    "R0": ("v2", {}),
    "R1": ("v2", {"CENTRAL_AGGREGATION": False}),
    "R2": ("v2", {"CLAIM_SELECTION": False, "CENTRAL_AGGREGATION": False}),
    "R3": ("v1", {}),
    "R3_stored": ("v1", {}),
    "R4": ("v2", {"CENTRAL_AGGREGATION": False}),
    # Sensitivity, not one of R0-R4: R3 with T67 change 1 off (a verdict the critic still
    # objected to when its budget ran out abstains). Change 1 is on in both v1 and v2.
    "S_keep_off": ("v1", {"KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED": False}),
}
UNDO_V5 = {"R3", "R4", "S_keep_off"}


def judge_under(state, name: str, **overrides) -> dict:
    with policy(name, **overrides):
        out = t67.run_judge(state)
        used = rt.verdicts_for_judge(state)
    roles = state.get("claim_roles") or {}
    stances = state.get("stance_results") or {}
    res = {k: out[k] for k in ("label", "basis", "rule", "deciding", "review", "reasons", "judge_errors")}
    res["deciding_detail"] = [
        [cid, roles[cid].role if cid in roles else None,
         stances[cid].stance.value if cid in stances else None, used[cid].verdict.value]
        for cid in out["deciding"]]
    return res


# ------------------------------------------------------------------ T74 post-check, undone


_PREFIXES = (vf.MIXED_PREFIX, vf.CONFLICT_INSUFFICIENT_PREFIX, vf.NOT_APPLICABLE_PREFIX)


def raw_verdict(v: VerificationResult) -> VerificationResult:
    """The verdict before the T74 post-check, when its stored code says the post-check changed
    it (both adjustments start from CONTRADICTED). The adjustment and not-applicable codes are
    dropped; the conflict code is kept (only CENTRAL_AGGREGATION reads it). Otherwise unchanged."""
    if vf.verdict_adjustment_of(v.limitations) is None:
        return v
    explanation = v.explanation
    for p in _PREFIXES:
        if explanation.startswith(p):
            explanation = explanation[len(p):]
    lims = [x for x in v.limitations if not (isinstance(x, str) and (
        x.startswith(vf.ADJUSTED_LIMITATION + ":") or x.startswith(vf.NOT_APPLICABLE_LIMITATION + ":")))]
    return v.model_copy(update={"verdict": Verdict.CONTRADICTED, "explanation": explanation, "limitations": lims})


def undo_v5(state) -> tuple[dict, list[dict]]:
    out = dict(state)
    results, undone = {}, []
    for cid, v in (state.get("verification_results") or {}).items():
        adj = vf.verdict_adjustment_of(v.limitations)
        results[cid] = raw_verdict(v)
        if adj:
            undone.append({"claim_id": cid, "adjustment": adj, "stored": v.verdict.value, "raw": "CONTRADICTED"})
    out["verification_results"] = results
    return out, undone


# ------------------------------------------------------------------ inputs


def load_t78(t78_dir: str | None) -> dict[str, dict]:
    out = {}
    for vid in T78_ORDER:
        if t78_dir:
            text = (Path(t78_dir) / f"{vid}.json").read_text()
        else:
            text = subprocess.run(["git", "show", f"{T78_REF}:{T78_PATH}/{vid}.json"], cwd=REPO,
                                  capture_output=True, text=True, check=True).stdout
        out[vid] = json.loads(text)
    return out


def t78_revision() -> str | None:
    p = subprocess.run(["git", "rev-parse", T78_REF], cwd=REPO, capture_output=True, text=True)
    return p.stdout.strip() or None


def stored_result(rec: dict) -> dict:
    s = rec["state"]
    fr = s.get("final_result") or {}
    return {"label": fr.get("classification"), "rule": fr.get("decision_rule"), "deciding": list(fr.get("claim_ids") or []),
            "review": bool(s.get("requires_human_review")), "reasons": list(s.get("review_reasons") or [])}


# ------------------------------------------------------------------ per video


def claim_table(state) -> dict[str, dict]:
    roles = state.get("claim_roles") or {}
    stances = state.get("stance_results") or {}
    details = state.get("stance_details") or {}
    verdicts = state.get("verification_results") or {}
    out = {}
    for c in state.get("claims") or []:
        cid = c.claim_id
        role = roles.get(cid)
        v = verdicts.get(cid)
        d = details.get(cid)
        out[cid] = {
            "text": c.claim_text, "category": c.claim_category, "requires_verification": c.requires_verification,
            "role": role.role if role else None, "check_worthy": role.check_worthy if role else None,
            "selected": role.selected if role else None, "rank": role.rank if role else None,
            "stance": stances[cid].stance.value if cid in stances else None,
            "framing": getattr(d, "framing", None) if d else None,
            "verdict": v.verdict.value if v else None,
            "evidence_conflict": vf.evidence_conflict_of(v.limitations) if v else None,
            "adjustment": vf.verdict_adjustment_of(v.limitations) if v else None,
        }
    return out


def gold_recall(state, matches: dict, gold_by_id: dict) -> dict[str, dict]:
    out = {}
    for cid, v in (state.get("verification_results") or {}).items():
        gid = (matches.get(cid) or {}).get("gold")
        rec = {"verdict": v.verdict.value, "gold_claim": gid}
        if gid:
            g = gold_by_id[gid]
            p = t72.gold_cited_presence(g, cid, state)
            rec.update(gold_verdict=g["claim_verdict"], gold_stance=g["speaker_stance"],
                       gold_cited=p["gold_cited"],
                       gold_cited_pmids=[x for x in p["gold_cited"] if x.strip().upper().startswith("PMID:")],
                       in_retrieved=p["in_retrieved"], in_kept=p["in_kept"])
        out[cid] = rec
    return out


def gold_all(state, matches: dict, gold_by_id: dict) -> dict:
    """Upper bound with selection off: gold verdicts on matched verified claims (T72's
    ``substitute``) and on matched claims that were never verified (no citations, no critic)."""
    s = t72.substitute(state, matches, gold_by_id, verdict=True)
    vr = dict(s["verification_results"])
    for cid, m in matches.items():
        if m["gold"] and cid not in vr:
            vr[cid] = VerificationResult(claim_id=cid, verdict=Verdict(gold_by_id[m["gold"]]["claim_verdict"]),
                                         supporting_evidence_ids=[], contradicting_evidence_ids=[],
                                         explanation="gold verdict substituted (T80 counterfactual)")
    s["verification_results"] = vr
    return s


def replay_video(rec: dict, gold_row: dict, gold_claims: list[dict]) -> dict:
    vid = rec["video_id"]
    state = t67._STATE.validate_python(rec["state"])
    raw, undone = undo_v5(state)
    row = {"video_id": vid, "gold": gold_row["video_level_label"], "split": gold_row["split"],
           "t78_stored": stored_result(rec), "v5_undone": undone}
    for name in CONFIGS:
        pol, over = CONFIG_SWITCHES[name]
        row[name] = judge_under(raw if name in UNDO_V5 else state, pol, **over)
    gold_by_id = {g["claim_id"]: g for g in gold_claims}
    state = {**state, "verification_results": state.get("verification_results") or {},
             "stance_results": state.get("stance_results") or {}}
    matches = t72.match_video(vid, list(state.get("claims") or []), gold_claims, False)
    cf = t72.substitute(state, matches, gold_by_id, verdict=True)
    cf_all = gold_all(state, matches, gold_by_id)
    row["cf_gold_v1"] = judge_under(cf, "v1")
    row["cf_gold_v2"] = judge_under(cf, "v2")
    row["cf_gold_all_v1"] = judge_under(cf_all, "v1")
    row["cf_gold_all_v2"] = judge_under(cf_all, "v2")
    row["matches"] = {cid: m["gold"] for cid, m in matches.items()}
    row["claims"] = claim_table(state)
    row["recall"] = gold_recall(state, matches, gold_by_id)
    row["video_frame"] = getattr(state.get("video_frame"), "frame", None)
    return row


def check_r0(row: dict) -> list[str]:
    """R0 must equal T78's stored final result (label, rule, deciding, review, reasons)."""
    got, want = row["R0"], row["t78_stored"]
    diffs = [f"{k}: replay {got[k]!r} != stored {want[k]!r}" for k in ("label", "rule", "deciding", "review")
             if got[k] != want[k]]
    if sorted(got["reasons"]) != sorted(want["reasons"]):
        diffs.append(f"reasons: replay {got['reasons']!r} != stored {want['reasons']!r}")
    return diffs


# ------------------------------------------------------------------ summary


def correct(rows, key) -> list[str]:
    return [r["video_id"] for r in rows if r[key]["label"] == r["gold"]]


def summarise(rows: list[dict], v1_t66: dict[str, dict]) -> dict:
    t66 = [r for r in rows if r["video_id"] not in EXTRA]
    keys = (*CONFIGS, "cf_gold_v1", "cf_gold_v2", "cf_gold_all_v1", "cf_gold_all_v2")
    totals = {k: {"t66_18": len(correct(t66, k)), "all_20": len(correct(rows, k)),
                  "correct_18": correct(t66, k), "correct_20": correct(rows, k)} for k in keys}
    totals["v1_on_T66_states(T75)"] = {"t66_18": sum(1 for r in t66 if v1_t66[r["video_id"]]["label"] == r["gold"])}
    changes = {k: [r["video_id"] for r in rows if r[k]["label"] != r["R0"]["label"]] for k in keys if k != "R0"}
    verified = [c for r in rows for c in r["recall"].values()]
    matched = [c for c in verified if c.get("gold_claim")]
    with_pmid = [c for c in matched if c.get("gold_cited_pmids")]
    retrieval = {
        "verified_claims": len(verified),
        "insufficient": sum(c["verdict"] == "INSUFFICIENT_EVIDENCE" for c in verified),
        "matched_to_gold": len(matched),
        "matched_insufficient": sum(c["verdict"] == "INSUFFICIENT_EVIDENCE" for c in matched),
        "matched_with_gold_pmid": len(with_pmid),
        "matched_gold_pmid_in_retrieved": sum(bool(c["in_retrieved"]) for c in with_pmid),
        "matched_gold_pmid_in_kept": sum(bool(c["in_kept"]) for c in with_pmid),
        "verdict_equals_gold_on_matched": sum(c["verdict"] == c["gold_verdict"] for c in matched),
    }
    return {"totals": totals, "label_changes_vs_R0": changes, "retrieval": retrieval,
            "v5_adjustments_undone": [{"video_id": r["video_id"], **u} for r in rows for u in r["v5_undone"]]}


SHORT = {"MISINFO": "MISINFO", "NO_MISINFO": "NO_MISINFO", "DEBUNKING": "DEBUNKING", "CANNOT_RECOGNIZE": "CANNOT_REC"}
ROLE_SHORT = {"thesis_or_recommendation": "thesis", "supporting_fact": "supporting", "aside": "aside",
              "quoted_or_opposing": "quoted", None: "no role"}
TABLE_KEYS = ("R0", "R1", "R2", "R3", "R4", "R3_stored", "S_keep_off", "cf_gold_v1", "cf_gold_v2",
              "cf_gold_all_v1", "cf_gold_all_v2")


def _cell(row: dict, key: str) -> str:
    x = row[key]
    mark = "✓" if x["label"] == row["gold"] else "✗"
    changed = " **(Δ)**" if key != "R0" and x["label"] != row["R0"]["label"] else ""
    return f"{SHORT[x['label']]} {mark}{changed}"


def _deciding(x: dict) -> str:
    if not x["deciding_detail"]:
        return f"none ({x['rule']})"
    return "; ".join(f"{c} · {ROLE_SHORT.get(r, r)} · {st} · {v}" for c, r, st, v in x["deciding_detail"]) + f" ({x['rule']})"


def tables_md(res: dict) -> str:
    rows = res["videos"]
    out = ["| video | gold | v1 on T66 (T75) | " + " | ".join(TABLE_KEYS) + " |",
           "|---|---|---|" + "---|" * len(TABLE_KEYS)]
    for r in rows:
        v1 = r["v1_t66_t75"]
        v1c = f"{SHORT[v1['label']]} {'✓' if v1['label'] == r['gold'] else '✗'}" if v1 else "n/a"
        out.append(f"| {r['video_id']} | {SHORT[r['gold']]} | {v1c} | " + " | ".join(_cell(r, k) for k in TABLE_KEYS) + " |")
    tot = res["summary"]["totals"]
    out.append("| **correct, T66's 18** | | 11 | " + " | ".join(str(tot[k]["t66_18"]) for k in TABLE_KEYS) + " |")
    out.append("| **correct, all 20** | | n/a | " + " | ".join(str(tot[k]["all_20"]) for k in TABLE_KEYS) + " |")
    out += ["", "Deciding claims (id · role · stance · verdict the judge used; for the gold rows, the gold verdict):", "",
            "| video | R0 | where R1-R4 / S differ from R0 | cf_gold_v1 | cf_gold_v2 |", "|---|---|---|---|---|"]
    for r in rows:
        diffs = [f"{k}: {_deciding(r[k])}" for k in ("R1", "R2", "R3", "R4", "R3_stored", "S_keep_off")
                 if (r[k]["label"], r[k]["deciding"]) != (r["R0"]["label"], r["R0"]["deciding"])]
        out.append(f"| {r['video_id']} | {_deciding(r['R0'])} | {'<br>'.join(diffs) or 'same'} | "
                   f"{_deciding(r['cf_gold_v1'])} | {_deciding(r['cf_gold_v2'])} |")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tables", default=None, help="also write the per-video markdown tables here")
    ap.add_argument("--t78-dir", default=None, help="directory of T78 v*.json (default: git show origin/eval/T78)")
    args = ap.parse_args(argv)
    recs = load_t78(args.t78_dir)  # git show runs locally; the network block starts below
    with no_network():
        gold_rows, claims = t67.tune_rows()
        assert all(r["split"] == "tune" for r in gold_rows.values())
        assert rt.matching_label_policy() == "v1", "run with the shipped switches (label_policy v1)"
        by_video: dict[str, list[dict]] = {}
        for c in claims:
            by_video.setdefault(c["video_id"], []).append(c)
        v1_t66 = {r["video_id"]: r["v1"] for r in json.loads(T75_REPLAY.read_text())["A"]}
        rows, mismatches = [], {}
        for vid in T78_ORDER:
            assert vid in gold_rows and gold_rows[vid]["split"] == "tune", f"{vid} is not a tune video"
            rec = recs[vid]
            assert rec["video_id"] == vid and rec["status"] == "finished", vid
            row = replay_video(rec, gold_rows[vid], by_video.get(vid, []))
            row["v1_t66_t75"] = v1_t66.get(vid)
            if d := check_r0(row):
                mismatches[vid] = d
            for k in ("label", "rule", "deciding", "reasons"):
                assert row["R2"][k] == row["R1"][k], (vid, k, "R2 must equal R1 on stored states")
            rows.append(row)
        if mismatches:
            print(json.dumps({"R0_does_not_reproduce_T78": mismatches}, indent=1))
            return 2
        assert rt.matching_label_policy() == "v1", "switches not restored"
        res = {"code_revision": t67.code_revision(), "t78_ref": T78_REF, "t78_revision": t78_revision(),
               "policies": rt.LABEL_POLICIES, "configs": {k: [p, o, k in UNDO_V5] for k, (p, o) in CONFIG_SWITCHES.items()},
               "model_calls": 0, "summary": summarise(rows, v1_t66), "videos": rows}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    if args.tables:
        Path(args.tables).write_text(tables_md(res))
    print(json.dumps({k: [v["t66_18"], v.get("all_20")] for k, v in res["summary"]["totals"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
