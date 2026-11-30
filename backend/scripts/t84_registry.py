"""T84: registry records (``evals/registry/T84-*.json``) from ``evals/reports/T84/recall.json`` and
``spend*.json``. Split tune; live PubMed / Europe PMC (file cache) and cached Haiku answers noted.

    python scripts/t84_registry.py && python -m app.evaluation.registry validate
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
T84 = REPO / "evals" / "reports" / "T84"
REG = REPO / "evals" / "registry"
HAIKU = {"provider": "anthropic", "model": "claude-haiku-5-5", "prompt": "search_assist_v3",
         "role": "search_assist query writer (one call per claim, cached; no verifier or critic)"}
BASE = {"schema_version": "1", "task": "T84", "split": "tune", "ci95": None, "synthetic": False,
        "report_path": "evals/reports/T84/report.md",
        "golden_set_ref": "in-repo research/claim-level/dataset (tune split only)",
        "pipeline_step": "rerank_evidence"}
MAIN = ("v2_ctx", "v3_ctx", "v4_ctx")  # by group; the ablations get the overall numbers only
GROUPS = {"real": {"all": "T78 real claims, all tune", "t72": "T78 real claims, T66's 18 videos",
                   "other_tune": "T78 real claims, other tune videos"},
          "gold": {"all": "gold claim texts, all tune", "t72": "gold claim texts, T66's 18 videos",
                   "other_tune": "gold claim texts, other tune videos"}}


def spend() -> float:
    total = 0.0
    for p in sorted(T84.glob("spend*.json")):
        total += json.loads(p.read_text())["live"]["guard"]["spent_usd"]
    return round(total, 4)


def main() -> int:
    d = json.loads((T84 / "recall.json").read_text())
    date = d["inputs"]["measured_at"][:10]
    cost = spend()
    n = 0
    for name, c in d["configs"].items():
        v4 = bool(c["switches"].get("RETRIEVAL_V4"))
        for inp in ("real", "gold"):
            summ = c[inp]["summary"]
            for grp in (("all", "t72", "other_tune") if name in MAIN else ("all",)):
                s = summ[grp]
                gname = "t66" if grp == "t72" else grp
                rid = f"T84-recall-{inp}_{gname}-{name}"
                rec = {**BASE, "date": date, "run_group": "T84-recall", "run_id": rid, "variant": name,
                       "models": [HAIKU] if v4 else [], "cost_usd": cost,
                       "metric_name": "claims_with_gold_pmid_kept", "value": float(s["any_gold_kept"]),
                       "n_items": s["claims"],
                       "n_unit": f"claims ({GROUPS[inp][grp]}) with a gold-cited PMID; screen-only excluded",
                       "notes": (f"Tune split: development numbers. Live NCBI E-utilities"
                                 f"{' and Europe PMC' if v4 else ''} through one file cache ({date}); "
                                 f"{'search_assist answers from the response cache (paid once, Haiku, evaluation account); ' if v4 else 'no model call; '}"
                                 f"no verifier, no critic: measures what reaches the verifier. Kept = a gold PMID among the "
                                 f"<=10 reranked records. Gold records kept {s['gold_records_kept']} of {s['gold_records']}; "
                                 f"claims retrieved {s['any_gold_retrieved']}. cost_usd is the whole T84 group's Haiku spend "
                                 f"(both prompt versions). "
                                 f"{'Secondary (other tune videos): nothing tuned on them; measured after the T84 bug fix (real input: the first run also gave 1/3 for v4; gold input: the first run reached one video only, see report). ' if grp == 'other_tune' else ''}"
                                 f"No CI.")}
                (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
                n += 1
        if name not in MAIN:
            continue
        f = c["real"]["summary"]["funnel"]["all"]
        tot = sum(f.values())
        rid = f"T84-funnel-real-never_share-{name}"
        rec = {**BASE, "date": date, "run_group": "T84-recall", "run_id": rid, "variant": name,
               "pipeline_step": "retrieve_evidence", "models": [HAIKU] if v4 else [], "cost_usd": cost,
               "metric_name": "gold_records_never_retrieved_share", "value": round(f["never"] / tot, 3) if tot else None,
               "n_items": tot, "n_unit": "gold-cited PMIDs of T78 real speech-sourced matched claims",
               "notes": f"Tune. never/dropped/kept = {f['never']}/{f['dropped']}/{f['kept']} (no verifier, so no 'cited' "
                        f"stage). T78 stored states (T81): 47/3/10 of 60. Live PubMed/Europe PMC via file cache. No CI."}
        (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
        n += 1
    rid = "T84-spend-search_assist"
    rec = {**BASE, "date": date, "run_group": "T84-spend", "run_id": rid, "variant": "search_assist_v2 + v3",
           "pipeline_step": "plan_retrieval", "models": [HAIKU, {**HAIKU, "prompt": "search_assist_v2",
                                                                "role": "superseded before any measurement"}],
           "cost_usd": cost, "metric_name": "actual_spend_usd", "value": cost, "n_items": 214,
           "n_unit": "Haiku calls (107 per prompt version: 33 real + 74 gold-text claims)",
           "notes": "REAL spend from API usage under a SpendGuard, hard cap $2.00 for the task (v3 run capped at the "
                    "remaining $1.94). Dry-run estimate per version $0.049 expected / $0.089 worst. "
                    "search_assist_v2 was superseded after inspecting its outputs, before any recall was measured."}
    (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
    print(f"{n + 1} records, cost ${cost}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
