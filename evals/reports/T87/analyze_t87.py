"""T87 analysis: paired per-video comparison (new stack vs T66's v1 replay label vs gold) on the
videos T87 finished, plus per-claim retrieval, verdict and review figures. Free: reads stored
states only. Run from the repo root:

    python evals/reports/T87/analyze_t87.py --data <tune copy>

Inputs:
- T87 states: evals/reports/T87/videos/<id>.json (this branch).
- T66 states: origin/auto/T66:evals/reports/T66/videos/<id>.json (fetched by name).
- v1 baseline label per video: evals/reports/T83/rebaseline.json, A.videos[*].no_ocr.v1 (label_policy v1
  replayed by the judge on T66's states with OCR-only claims removed; 11/18). The with-OCR v1 replay is
  reported too (also 11/18).
- Gold: the tune copy's videos.csv / claims.csv (tune rows only).

Gold-claim matching: the two runs extract different claims, so each gold claim is matched to the system
claim with the highest word-overlap (Jaccard on content words, threshold 0.2) inside the same video. This is
an approximation and is reported with its score. "Gold record kept" is reported two ways: by the matched
claim, and anywhere in the video (any system claim's kept top 10 holds a PMID the gold claim cites).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
STOP = set("a an the and or of to in on for with is are be by as it this that from at not no can your you "
           "will may more than do does have has its into their they them which who what when how".split())


def words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if w not in STOP and len(w) > 2}


def jacc(a: str, b: str) -> float:
    x, y = words(a), words(b)
    return len(x & y) / len(x | y) if x | y else 0.0


def gold_pmids(*fields: str) -> list[str]:
    out = []
    for f in fields:
        for x in (f or "").split(";"):
            x = x.strip()
            if x.upper().startswith("PMID:") and x[5:].strip().isdigit():
                out.append(x[5:].strip())
    return list(dict.fromkeys(out))


def load_t66(vid: str) -> dict:
    txt = subprocess.run(["git", "show", f"origin/auto/T66:evals/reports/T66/videos/{vid}.json"], cwd=REPO,
                         capture_output=True, text=True, check=True).stdout
    return json.loads(txt)


def claims_of(rec: dict) -> list[dict]:
    st = rec["state"]
    ver = st.get("verification_results") or {}
    sta = st.get("stance_results") or {}
    kept = st.get("reranked_evidence") or {}
    out = []
    for c in st.get("claims") or []:
        cid = c["claim_id"]
        v = ver.get(cid) or {}
        out.append({"id": cid, "text": c.get("claim_text", ""),
                    "verify": bool(c.get("requires_verification", True)),
                    "verdict": v.get("verdict"), "stance": (sta.get(cid) or {}).get("stance"),
                    "kept_pmids": [e.get("pmid") for e in kept.get(cid) or [] if e.get("pmid")]})
    return out


def judge_label(rec: dict) -> dict:
    fr = rec["state"].get("final_result") or {}
    return {"label": rec["label"], "rule": fr.get("decision_rule"), "basis": fr.get("misinfo_basis"),
            "deciding": fr.get("deciding_claims") or fr.get("deciding_claim_ids")}


def review_counts(rec: dict) -> Counter:
    c = Counter()
    for r in rec["state"].get("review_reasons") or []:
        c[str(r).split(":")[0]] += 1
    return c


def rerank_stats(rec: dict) -> dict:
    trail = rec["state"].get("rerank_llm_trail") or {}
    claims = len(trail)
    status = Counter(str((t or {}).get("status", "")).split(":")[0] for t in trail.values())
    fallback_reasons = Counter(str(t.get("status")) for t in trail.values() if str(t.get("status", "")).startswith("fallback"))
    batches = invalid = 0
    for t in trail.values():
        for call in (t or {}).get("calls") or []:
            batches += 1
            s = str(call.get("status", "")) if isinstance(call, dict) else str(call)
            if s != "ok":
                invalid += 1
    return {"claims": claims, "status": dict(status), "fallback_reasons": dict(fallback_reasons),
            "batches": batches, "batches_not_ok": invalid}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    data = Path(a.data)
    gold_v = {r["video_id"]: r for r in csv.DictReader(open(data / "videos.csv")) if r["split"].strip() == "tune"}
    gold_c: dict[str, list[dict]] = {}
    for r in csv.DictReader(open(data / "claims.csv")):
        if r["video_id"] in gold_v:
            gold_c.setdefault(r["video_id"], []).append(r)
    order = json.loads((HERE / "order.json").read_text())["order"]
    t83 = {v["video_id"]: v for v in json.loads((REPO / "evals/reports/T83/rebaseline.json").read_text())["A"]["videos"]}

    finished = []
    for vid in order:
        p = HERE / "videos" / f"{vid}.json"
        if p.exists() and json.loads(p.read_text())["status"] == "finished":
            finished.append(vid)

    videos, claim_rows = [], []
    tot = {"new": Counter(), "t66": Counter()}
    rr_all = {"claims": 0, "batches": 0, "batches_not_ok": 0, "fallback_claims": 0, "fallback_reasons": Counter()}
    for vid in finished:
        new, old = json.loads((HERE / "videos" / f"{vid}.json").read_text()), load_t66(vid)
        g = gold_v[vid]["video_level_label"]
        v1 = t83[vid]["no_ocr"]["v1"]["label"]
        v1_ocr = t83[vid]["with_ocr"]["v1"]["label"]
        nc, oc = claims_of(new), claims_of(old)
        rr = rerank_stats(new)
        rr_all["claims"] += rr["claims"]; rr_all["batches"] += rr["batches"]; rr_all["batches_not_ok"] += rr["batches_not_ok"]
        rr_all["fallback_claims"] += rr["status"].get("fallback", 0); rr_all["fallback_reasons"].update(rr["fallback_reasons"])
        rv_new, rv_old = review_counts(new), review_counts(old)
        for side, cl in (("new", nc), ("t66", oc)):
            judged = [c for c in cl if c["verdict"]]
            tot[side]["claims"] += len(cl)
            tot[side]["judged"] += len(judged)
            tot[side]["insufficient"] += sum(1 for c in judged if c["verdict"] == "INSUFFICIENT_EVIDENCE")
            tot[side].update({f"verdict:{c['verdict']}": 1 for c in judged} and Counter(f"verdict:{c['verdict']}" for c in judged))
        tot["new"].update({f"review:{k}": n for k, n in rv_new.items()})
        tot["t66"].update({f"review:{k}": n for k, n in rv_old.items()})
        jl = judge_label(new)
        videos.append({
            "video_id": vid, "gold": g, "gold_basis": gold_v[vid].get("misinfo_basis") or None,
            "new": jl["label"], "new_rule": jl["rule"], "new_basis": jl["basis"],
            "v1_t66_no_ocr": v1, "v1_t66_with_ocr": v1_ocr, "t66_stored": old["label"],
            "new_correct": jl["label"] == g, "v1_correct": v1 == g,
            "cost_usd": new["cost_usd"], "t66_cost_usd": old["cost_usd"], "latency_s": round(new["latency_ms"] / 1000, 1),
            "claims_new": len(nc), "claims_t66": len(oc),
            "review_new": new["state"].get("requires_human_review"), "review_reasons_new": dict(rv_new),
            "review_reasons_t66": dict(rv_old), "rerank": rr,
            "judge_template_fallback": any(str(e.get("node")) == "judge_classification" and "template" in str(e.get("message"))
                                           for e in new["state"].get("errors") or []),
            "node_errors": [f"{e.get('node')}: {str(e.get('message'))[:140]}" for e in new["state"].get("errors") or []],
        })
        for gc in gold_c.get(vid, []):
            pm = gold_pmids(gc.get("evidence_supporting", ""), gc.get("evidence_contradicting", ""))
            row = {"video_id": vid, "gold_claim": gc["claim_id"], "gold_text": gc["claim_text"][:160],
                   "gold_verdict": gc.get("claim_verdict"), "gold_pmids": pm}
            for side, cl in (("new", nc), ("t66", oc)):
                best = max(cl, key=lambda c: jacc(c["text"], gc["claim_text"]), default=None)
                score = jacc(best["text"], gc["claim_text"]) if best else 0.0
                m = best if best and score >= 0.2 else None
                row[f"{side}_match"] = m["id"] if m else None
                row[f"{side}_match_score"] = round(score, 2)
                row[f"{side}_verdict"] = m["verdict"] if m else None
                row[f"{side}_gold_kept_matched"] = (any(p in m["kept_pmids"] for p in pm) if m else False) if pm else None
                row[f"{side}_gold_kept_video"] = any(p in c["kept_pmids"] for c in cl for p in pm) if pm else None
            claim_rows.append(row)

    n = len(videos)
    with_pm = [r for r in claim_rows if r["gold_pmids"]]
    summary = {
        "n_finished": n, "finished": finished,
        "labels_correct": {"new": sum(v["new_correct"] for v in videos), "v1_t66_no_ocr": sum(v["v1_correct"] for v in videos),
                           "v1_t66_with_ocr": sum(v["v1_t66_with_ocr"] == v["gold"] for v in videos),
                           "t66_stored": sum(v["t66_stored"] == v["gold"] for v in videos), "n": n},
        "label_changes_vs_v1": [(v["video_id"], v["v1_t66_no_ocr"], v["new"], v["gold"]) for v in videos if v["new"] != v["v1_t66_no_ocr"]],
        "gold_claims_with_pmids": len(with_pm),
        "gold_kept_matched": {s: sum(1 for r in with_pm if r[f"{s}_gold_kept_matched"]) for s in ("new", "t66")},
        "gold_kept_video": {s: sum(1 for r in with_pm if r[f"{s}_gold_kept_video"]) for s in ("new", "t66")},
        "gold_kept_changes": [(r["video_id"], r["gold_claim"], r["t66_gold_kept_video"], r["new_gold_kept_video"])
                              for r in with_pm if r["t66_gold_kept_video"] != r["new_gold_kept_video"]],
        "matched_verdict_changes": [(r["video_id"], r["gold_claim"], r["gold_verdict"], r["t66_verdict"], r["new_verdict"])
                                    for r in claim_rows if r["new_match"] and r["t66_match"] and r["new_verdict"] != r["t66_verdict"]],
        "matched_verdict_correct": {s: sum(1 for r in claim_rows if r[f"{s}_match"] and r[f"{s}_verdict"] == r["gold_verdict"])
                                    for s in ("new", "t66")},
        "gold_claims": len(claim_rows),
        "gold_claims_matched": {s: sum(1 for r in claim_rows if r[f"{s}_match"]) for s in ("new", "t66")},
        "insufficient_share": {s: round(tot[s]["insufficient"] / tot[s]["judged"], 3) if tot[s]["judged"] else None
                               for s in ("new", "t66")},
        "totals": {s: dict(tot[s]) for s in tot},
        "cost": {"new_total": round(sum(v["cost_usd"] for v in videos), 4), "t66_total": round(sum(v["t66_cost_usd"] for v in videos), 4),
                 "new_mean": round(sum(v["cost_usd"] for v in videos) / n, 4) if n else None},
        "rerank": {**{k: v for k, v in rr_all.items() if k != "fallback_reasons"}, "fallback_reasons": dict(rr_all["fallback_reasons"]),
                   "batch_invalid_rate": round(rr_all["batches_not_ok"] / rr_all["batches"], 4) if rr_all["batches"] else None,
                   "claim_fallback_rate": round(rr_all["fallback_claims"] / rr_all["claims"], 4) if rr_all["claims"] else None},
        "judge_template_fallbacks": [v["video_id"] for v in videos if v["judge_template_fallback"]],
    }
    (HERE / "analysis.json").write_text(json.dumps({"summary": summary, "videos": videos, "gold_claims": claim_rows},
                                                   indent=1, default=str))
    print(json.dumps(summary, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
