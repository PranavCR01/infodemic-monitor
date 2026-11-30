"""T85: registry records (``evals/registry/T85-*.json``) from ``evals/reports/T85/recall.json`` and
``spend.json``. Split tune; pools from the committed rebuilt cache (built live 2026-11-30, replayed
offline: no new search), rerank_llm answers from the response cache (paid once).

    python scripts/t85_registry.py && python -m app.evaluation.registry validate
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
T85 = REPO / "evals" / "reports" / "T85"
REG = REPO / "evals" / "registry"
HAIKU = {"provider": "anthropic", "model": "claude-haiku-5-5", "prompt": "rerank_v1",
         "role": "rerank_llm record judge (10 records a call, cached; no verifier or critic)"}
WRITER = {"provider": "anthropic", "model": "claude-haiku-5-5", "prompt": "search_assist_v3",
          "role": "T84 search_assist query writer (T84's cached answers; no new call)"}
BASE = {"schema_version": "1", "task": "T85", "split": "tune", "ci95": None, "synthetic": False,
        "report_path": "evals/reports/T85/report.md",
        "golden_set_ref": "in-repo research/claim-level/dataset (tune split only)",
        "pipeline_step": "rerank_evidence"}
MAIN = ("v4_ctx", "v4_ctx_pubmed_only", "v4_ctx_llm", "v4_ctx_pubmed_only_llm")
GROUPS = {"real": {"all": "T78 real claims, all tune", "t72": "T78 real claims, T66's 18 videos",
                   "other_tune": "T78 real claims, other tune videos"},
          "gold": {"all": "gold claim texts, all tune", "t72": "gold claim texts, T66's 18 videos",
                   "other_tune": "gold claim texts, other tune videos"}}
INPUTS = ("Pools: T84 v4 retrieval rebuilt live 2026-11-30 (NCBI E-utilities, Europe PMC) with T84's cached "
          "search_assist answers, committed as evals/reports/T85/pools and replayed offline (no new search; the "
          "replay reproduces the live build claim for claim). ")


def main() -> int:
    d = json.loads((T85 / "recall.json").read_text())
    spend = json.loads((T85 / "spend.json").read_text())
    cost = round(spend["live"]["guard"]["spent_usd"], 4)
    date = d["inputs"]["measured_at"][:10]
    n = 0
    for name, c in d["configs"].items():
        llm = bool(c["switches"].get("RERANK_LLM"))
        models = [WRITER, HAIKU] if llm else [WRITER]
        for inp in ("real", "gold"):
            summ = c[inp]["summary"]
            for grp in (("all", "t72", "other_tune") if name in MAIN else ("all",)):
                s = summ[grp]
                gname = "t66" if grp == "t72" else grp
                rid = f"T85-recall-{inp}_{gname}-{name}"
                extra = ""
                if llm:
                    L = summ["llm"][grp]
                    extra = (f"Stage-1 ceiling (gold in lexical top 40) {L['stage1_ceiling_claims']} claims; "
                             f"statuses {L['statuses']}; diversity guard fired {L['diversity_fired']}, gold displaced "
                             f"{L['diversity_gold_displaced']}. ")
                rec = {**BASE, "date": date, "run_group": "T85-recall", "run_id": rid, "variant": name,
                       "models": models, "cost_usd": cost,
                       "metric_name": "claims_with_gold_pmid_kept", "value": float(s["any_gold_kept"]),
                       "n_items": s["claims"],
                       "n_unit": f"claims ({GROUPS[inp][grp]}) with a gold-cited PMID; screen-only excluded",
                       "notes": (f"Tune split: development numbers. {INPUTS}"
                                 f"{'rerank_llm answers from the response cache (paid once, Haiku, evaluation account). ' if llm else 'Lexical rerank, no model call at rerank. '}"
                                 f"No verifier, no critic: measures what reaches the verifier (kept = a gold PMID among the "
                                 f"<=10 reranked records). Gold records kept {s['gold_records_kept']} of {s['gold_records']}; "
                                 f"claims retrieved {s['any_gold_retrieved']}. {extra}cost_usd is the T85 group's Haiku "
                                 f"rerank spend. "
                                 f"{'Other tune videos: first measurement, nothing tuned. ' if grp == 'other_tune' else ''}No CI.")}
                (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
                n += 1
        if name not in MAIN:
            continue
        f = c["real"]["summary"]["funnel"]["all"]
        tot = sum(f.values())
        rid = f"T85-funnel-real-kept_share-{name}"
        rec = {**BASE, "date": date, "run_group": "T85-recall", "run_id": rid, "variant": name, "models": models,
               "cost_usd": cost, "metric_name": "gold_records_kept_share", "value": round(f["kept"] / tot, 3),
               "n_items": tot, "n_unit": "gold-cited PMIDs of T78 real speech-sourced matched claims",
               "notes": f"Tune. never/dropped/kept = {f['never']}/{f['dropped']}/{f['kept']}. {INPUTS}No CI."}
        (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
        n += 1
    for name in ("v4_ctx_llm", "v4_ctx_pubmed_only_llm"):
        L = d["configs"][name]["real"]["summary"]["llm"]["all"]
        rid = f"T85-stage1_ceiling-real-{name}"
        rec = {**BASE, "date": date, "run_group": "T85-recall", "run_id": rid, "variant": name, "models": [],
               "cost_usd": cost, "metric_name": "claims_with_gold_pmid_in_lexical_top40",
               "value": float(L["stage1_ceiling_claims"]), "n_items": L["claims_reranked"],
               "n_unit": "T78 real claims with a gold-cited PMID; screen-only excluded",
               "notes": (f"Tune. Upper bound for any stage-2 rerank: gold records in the lexical top 40 "
                         f"({L['stage1_ceiling_records']}); computed by code, no model call. {INPUTS}No CI.")}
        (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
        n += 1
    g = spend["live"]["guard"]
    rid = "T85-spend-rerank_llm"
    rec = {**BASE, "date": date, "run_group": "T85-spend", "run_id": rid, "variant": "rerank_v1",
           "models": [HAIKU], "cost_usd": cost, "metric_name": "actual_spend_usd", "value": cost,
           "n_items": g["calls"], "n_unit": "Haiku rerank_llm calls (live once, then cached)",
           "notes": (f"Tune. SpendGuard on real API usage, hard cap ${g['cap_usd']:.2f}, refused {g['refused_calls']}. "
                     f"Dry-run estimate ${spend['dry_run']['expected_usd']} expected / ${spend['dry_run']['worst_case_usd']} "
                     f"worst for {spend['dry_run']['calls_not_cached']} calls. Evaluation account. No Opus, Sonnet or pipeline run.")}
    (REG / f"{rid}.json").write_text(json.dumps(rec, indent=2) + "\n")
    n += 1
    print(f"{n} records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
