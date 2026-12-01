"""T78 analysis: no model calls. Reads evals/reports/T78/videos/*.json (this run), T66's stored
results, T75's v1 replay on T66's states, and the gold labels/claims of the 20 T78 tune
videos (the materialized copy passed as --data). Writes analysis.json; report.md is written
by hand from it.

    python evals/reports/T78/analyze_t78.py --data <materialized dir>
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
T66 = REPO / "evals/reports/T66"
T75 = REPO / "evals/reports/T75/replay.json"
T66_SPEND = 22.908653
STANCE_FOCUS = ("v114", "v11", "v65", "v23", "v39")
PMID = re.compile(r"(?:PMID[:\s]*)?(\d{6,9})", re.I)


def _v(x):
    return x.get("value", x) if isinstance(x, dict) else x


def conflict_of(lims):
    for x in lims or []:
        if isinstance(x, str) and x.startswith("evidence_conflict:"):
            return x.split(":", 1)[1]
    return None


def adjustment_of(lims):
    for x in lims or []:
        if isinstance(x, str) and x.startswith("verdict_adjusted:"):
            return x.split(":", 1)[1]
    return None


def not_applicable_of(lims):
    for x in lims or []:
        if isinstance(x, str) and x.startswith("evidence_not_applicable:"):
            return x.split(":", 1)[1]
    return None


def record_ids(rec: dict) -> set[str]:
    ids = set()
    for k in ("pmid", "evidence_id", "source_id", "url", "doi", "identifier"):
        val = rec.get(k)
        if isinstance(val, str):
            ids |= set(PMID.findall(val)) if k != "doi" else {val.lower()}
    return ids


def kept_pool(st: dict) -> dict[str, list[dict]]:
    pool: dict[str, list[dict]] = {}
    for field in ("reranked_evidence", "found_study_evidence", "library_evidence"):
        for cid, recs in (st.get(field) or {}).items():
            pool.setdefault(cid, []).extend(recs or [])
    return pool


def label_rank(label: str) -> int:
    # How strong a warning the label is, for "milder": MISINFO highest.
    return {"MISINFO": 3, "DEBUNKING": 1, "CANNOT_RECOGNIZE": 1, "NO_MISINFO": 0}.get(label, 1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    a = ap.parse_args(argv)
    data = Path(a.data)
    gold = {r["video_id"]: r for r in csv.DictReader(open(data / "videos.csv", encoding="utf-8"))}
    assert all(r["split"] == "tune" for r in gold.values())
    gclaims: dict[str, list[dict]] = {}
    for r in csv.DictReader(open(data / "claims.csv", encoding="utf-8")):
        gclaims.setdefault(r["video_id"], []).append(r)
    rep = json.load(open(T75))
    v1 = {x["video_id"]: x["v1"]["label"] for x in rep["A"]}
    order = json.load(open(HERE / "run_log.json"))["order"]
    log = json.load(open(HERE / "run_log.json"))

    rows, beh = [], {"roles": Counter(), "check_worthy": Counter(), "selected_per_video": {},
                     "claims_per_video": {}, "conflict": Counter(), "adjustment": Counter(),
                     "not_applicable": Counter(), "verdicts": Counter(), "scope": Counter(),
                     "frames": {}, "stance_focus": {}, "specific_claims": [], "recall": {}}
    for vid in order:
        p = HERE / "videos" / f"{vid}.json"
        t66p = T66 / "videos" / f"{vid}.json"
        t66 = json.load(open(t66p)) if t66p.exists() else None
        row = {"video": vid, "gold": gold[vid]["video_level_label"],
               "t66_stored": t66["label"] if t66 and t66["status"] == "finished" else None,
               "t66_status": t66["status"] if t66 else "not in T66",
               "v1": v1.get(vid), "t66_cost": t66["cost_usd"] if t66 else None}
        if not p.exists():
            row.update(status=log["videos"].get(vid, {}).get("status", "not run"), v2=None)
            rows.append(row)
            continue
        rec = json.load(open(p))
        st = rec["state"]
        claims = {c["claim_id"]: c for c in st.get("claims") or []}
        roles = st.get("claim_roles") or {}
        ver = st.get("verification_results") or {}
        stn = st.get("stance_results") or {}
        sd = st.get("stance_details") or {}
        ctx = st.get("claim_contexts") or {}
        fr = st.get("final_result") or {}
        deciding = []
        for cid in fr.get("claim_ids") or []:
            vr = ver.get(cid) or {}
            deciding.append({"id": cid, "text": (claims.get(cid) or {}).get("claim_text"),
                             "role": (roles.get(cid) or {}).get("role"),
                             "stance": _v((stn.get(cid) or {}).get("stance")),
                             "verdict": _v(vr.get("verdict")),
                             "conflict": conflict_of(vr.get("limitations")),
                             "adjustment": adjustment_of(vr.get("limitations"))})
        cands = [c for tr in (st.get("find_study_trail") or {}).values() for c in (tr.get("candidates") or [])]
        cr_ok = sum(1 for c in cands if c.get("via") == "crossref")
        cr_err = [f"{c.get('doi')}: {c.get('reason')}" for c in cands
                  if not c.get("pmid") and c.get("doi") and c.get("outcome") == "error"]
        crossref = "used" if cr_ok else ("blocked" if cr_err else "not needed")
        template = any("template used" in str(e.get("message", "")) for e in st.get("errors") or [])
        row.update(crossref=crossref, crossref_ok=cr_ok, crossref_errors=cr_err, explanation_template=template)
        row.update(status=rec["status"], v2=rec["label"], cost=rec["cost_usd"],
                   rule=fr.get("decision_rule"), basis=fr.get("misinfo_basis"),
                   deciding=deciding, review=st.get("requires_human_review"),
                   review_reasons=st.get("review_reasons") or [], video_topic=(st.get("video_topic") or {}).get("text"),
                   frame=(st.get("video_frame") or {}).get("frame"), n_claims=len(claims),
                   n_selected=sum(1 for r in roles.values() if r.get("selected")),
                   node_errors=[f"{e.get('node')}: {e.get('message', '')[:120]}" for e in st.get("errors") or []])
        rows.append(row)
        # behaviour
        beh["claims_per_video"][vid] = len(claims)
        beh["selected_per_video"][vid] = row["n_selected"]
        beh["frames"][vid] = row["frame"]
        for r in roles.values():
            beh["roles"][r.get("role")] += 1
            beh["check_worthy"][bool(r.get("check_worthy"))] += 1
        for cid, vr in ver.items():
            beh["verdicts"][_v(vr.get("verdict"))] += 1
            beh["conflict"][conflict_of(vr.get("limitations"))] += 1
            if adjustment_of(vr.get("limitations")):
                beh["adjustment"][f"{vid}/{cid}: {adjustment_of(vr.get('limitations'))}"] += 1
            if not_applicable_of(vr.get("limitations")):
                beh["not_applicable"][not_applicable_of(vr.get("limitations"))] += 1
        for cid, c in ctx.items():
            beh["scope"][c.get("scope")] += 1
            if c.get("scope") == "specific":
                items = {k: (c.get(k) or {}).get("text") for k in ("subject", "exposure", "amount", "population", "outcome")
                         if c.get(k)}
                beh["specific_claims"].append({"video": vid, "claim": cid, "text": (claims.get(cid) or {}).get("claim_text"),
                                               "context": items, "verdict": _v((ver.get(cid) or {}).get("verdict"))})
        if vid in STANCE_FOCUS or vid == "v135":
            beh["stance_focus"][vid] = [{
                "id": cid, "text": c.get("claim_text"), "role": (roles.get(cid) or {}).get("role"),
                "selected": (roles.get(cid) or {}).get("selected"),
                "stance": _v((stn.get(cid) or {}).get("stance")),
                "framing": (sd.get(cid) or {}).get("framing"),
                "stance_confidence": (sd.get(cid) or {}).get("stance_confidence"),
                "post_check": (sd.get(cid) or {}).get("post_check"),
                "verdict": _v((ver.get(cid) or {}).get("verdict")),
                "conflict": conflict_of((ver.get(cid) or {}).get("limitations")),
                "not_applicable": not_applicable_of((ver.get(cid) or {}).get("limitations")),
                "adjustment": adjustment_of((ver.get(cid) or {}).get("limitations")),
                "context": {k: (ctx.get(cid, {}).get(k) or {}).get("text") for k in
                            ("subject", "exposure", "amount", "population", "outcome") if ctx.get(cid, {}).get(k)},
                "scope": ctx.get(cid, {}).get("scope")} for cid, c in claims.items()]
        # gold-record recall in the kept pool (video level and per gold claim)
        pool = kept_pool(st)
        pool_ids = set().union(*[record_ids(r) for recs in pool.values() for r in recs]) if pool else set()
        gc = gclaims.get(vid, [])
        with_gold = [g for g in gc if (g["evidence_supporting"] or g["evidence_contradicting"])]
        hit = [g["claim_id"] for g in with_gold
               if set(PMID.findall(g["evidence_supporting"] + ";" + g["evidence_contradicting"])) & pool_ids]
        beh["recall"][vid] = {"gold_claims_with_records": len(with_gold), "gold_claims_with_a_record_kept": len(hit),
                              "pool_records": sum(len(v) for v in pool.values())}

    def agree(key, vids):
        return sum(1 for r in rows if r["video"] in vids and r.get(key) and r[key] == r["gold"])

    t66_18 = [r["video"] for r in rows if r["t66_status"] == "finished"]
    fin = [r["video"] for r in rows if r.get("status") == "finished"]
    both = [v for v in t66_18 if v in fin]
    rmap = {r["video"]: r for r in rows}
    fixed = [v for v in both if rmap[v]["v2"] == rmap[v]["gold"] != rmap[v]["v1"]]
    broken = [v for v in both if rmap[v]["v1"] == rmap[v]["gold"] != rmap[v]["v2"]]
    softened = [{"video": v, "gold": rmap[v]["gold"], "v1": rmap[v]["v1"], "v2": rmap[v]["v2"],
                 "new_in_v2": rmap[v]["v1"] == "MISINFO"}
                for v in fin if rmap[v]["gold"] == "MISINFO" and rmap[v]["v2"] != "MISINFO"]
    v1_misinfo_softened = [v for v in both if rmap[v]["v1"] == "MISINFO" and rmap[v]["v2"] != "MISINFO"]
    costs = [rmap[v]["cost"] for v in fin]
    spend = log.get("spend", {})
    out = {
        "rows": rows,
        "totals": {
            "finished": len(fin), "finished_ids": fin, "t66_18_finished_in_t78": len(both),
            "v1_agree_on_18": agree("v1", t66_18), "t66_stored_agree_on_18": agree("t66_stored", t66_18),
            "v2_agree_on_finished_of_18": agree("v2", both), "v1_agree_on_same_videos": agree("v1", both),
            "v2_extra": {v: {"gold": rmap[v]["gold"], "v2": rmap[v].get("v2")} for v in ("v21", "v135")},
            "fixed": fixed, "broken": broken, "softened_gold_misinfo": softened,
            "v1_misinfo_to_milder": v1_misinfo_softened,
            "spend_total": spend.get("spent_usd"), "spend_by_model": spend.get("by_model"),
            "per_video_mean": round(sum(costs) / len(costs), 4) if costs else None,
            "per_video_min": min(costs) if costs else None, "per_video_max": max(costs) if costs else None,
            "t66_spend": T66_SPEND, "stopped": log.get("stopped")},
        "behaviour": {k: (dict(v) if isinstance(v, Counter) else v) for k, v in beh.items()},
    }
    out["behaviour"]["roles"] = {str(k): v for k, v in beh["roles"].items()}
    out["behaviour"]["check_worthy"] = {str(k): v for k, v in beh["check_worthy"].items()}
    out["behaviour"]["conflict"] = {str(k): v for k, v in beh["conflict"].items()}
    out["behaviour"]["scope"] = {str(k): v for k, v in beh["scope"].items()}
    (HERE / "analysis.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out["totals"], indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
