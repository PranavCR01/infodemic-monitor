"""T74 (d): offline replay of the verifier v5 post-checks. No model or API calls ($0).

Three measurements, all with the judge and review rule as merged and T67's config b (the
config T72 analysed: change 1 on, changes 2 and 3 off):

A. **T66's 18 finished tune videos** (``evals/reports/T66/videos``, stored final states):
   1. ``code-only``: ``verifier.apply_v5_post_check`` on every stored verdict with no model
      answer (``evidence_conflict`` / ``evidence_context`` unknown). Only the code rule (a
      credible record cited on each side of a CONTRADICTED / MIXED verdict) can fire.
   2. ``recorded``: (1) plus T74's hand-written verify_v5 answers for the gate claims and the
      recorded stance for v114 c1 (``app.evaluation.verify_v5_gate``). The answers are
      synthetic; this shows what the code does with such answers, not what a model answers.
B. **The golden set's own claims for every in-scope tune video** (T67's input B: golden
   stances and verdicts, cited records from the offline evidence cache): the code-only
   post-check on the gold verdicts. Reported separately for (i) T66's 18 videos and (ii) the
   other tune videos. Gold verdicts are the right answer by construction, so every change
   here would be the post-check overriding a correct verdict.

The test split is never read: T67's ``tune_rows`` keeps ``split == tune`` rows only.

    python scripts/t74_verify_v5_replay.py --out ../evals/reports/T74/replay.json   # from backend/
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND))

spec = importlib.util.spec_from_file_location("t67", HERE / "t67_label_rules_replay.py")
t67 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t67)

from app.evaluation import verify_v5_gate as gate  # noqa: E402

T66_DIR = BACKEND.parent / "evals" / "reports" / "T66" / "videos"
CONFIG_B = t67.CONFIGS["b"]


def _label(state) -> dict:
    with t67.config(*CONFIG_B):
        out = t67.run_judge(state)
    return {k: out[k] for k in ("label", "basis", "rule", "deciding", "review")}


def replay_t66(gold: dict) -> list[dict]:
    rows = []
    for path in sorted(T66_DIR.glob("*.json")):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        vid = rec["video_id"]
        assert gold[vid]["split"] == "tune"
        base = t67.apply_t64_guard(t67._STATE.validate_python(rec["state"]))
        code, code_changes = gate.code_only_state(base)
        over, over_changes = gate.overlay_state(base, vid)
        rows.append({"video_id": vid, "gold": gold[vid]["video_level_label"], "config_b": _label(base),
                     "code_only": _label(code), "code_only_changes": code_changes,
                     "recorded": _label(over), "recorded_changes": over_changes,
                     "gate_video": vid in gate.GATE_VIDEOS})
    return rows


def replay_golden(gold: dict, claims: list[dict]) -> list[dict]:
    frozen = t67.load_frozen(None)
    cache = t67.evidence_cache()
    by_video: dict[str, list[dict]] = {}
    for r in claims:
        by_video.setdefault(r["video_id"], []).append(r)
    out, missing = [], []
    for vid in sorted((v for v in gold if t67.in_scope(gold[v])), key=lambda x: (len(x), x)):
        state = t67.golden_state(vid, by_video.get(vid, []), frozen, cache, missing)
        evidence = state.get("retrieved_evidence") or {}
        changes = []
        results = dict(state["verification_results"])
        for cid, v in list(results.items()):
            new = gate.apply_v5_post_check(v, evidence.get(cid, []), evidence_conflict=None, evidence_context=None)
            if new.verdict != v.verdict:
                changes.append({"claim": cid, "from": v.verdict.value, "to": new.verdict.value})
            results[cid] = new
        after = dict(state)
        after["verification_results"] = results
        out.append({"video_id": vid, "gold": gold[vid]["video_level_label"], "in_t66": vid in gate.T66_VIDEOS,
                    "n_claims": len(results),
                    "n_contradicted": sum(v.verdict.value == "CONTRADICTED" for v in state["verification_results"].values()),
                    "before": _label(state)["label"], "after": _label(after)["label"], "changes": changes})
    return out


def summarise(a: list[dict], b: list[dict]) -> dict:
    def ok(rows, key):
        return sum(r[key]["label"] == r["gold"] for r in rows)

    def group(rows):
        return {"videos": len(rows), "gold_contradicted_claims": sum(r["n_contradicted"] for r in rows),
                "verdict_changes": sum(len(r["changes"]) for r in rows),
                "label_correct_before": sum(r["before"] == r["gold"] for r in rows),
                "label_correct_after": sum(r["after"] == r["gold"] for r in rows)}

    return {
        "A_t66_18": {"videos": len(a), "correct_config_b": ok(a, "config_b"), "correct_code_only": ok(a, "code_only"),
                     "correct_recorded": ok(a, "recorded"),
                     "code_only_verdict_changes": sum(len(r["code_only_changes"]) for r in a),
                     "recorded_verdict_changes": sum(1 for r in a for c in r["recorded_changes"]
                                                     if c["kind"] == "verdict" and c["from"] != c["to"]),
                     "recorded_stance_changes": sum(1 for r in a for c in r["recorded_changes"] if c["kind"] == "stance")},
        "B_golden_t66_18": group([r for r in b if r["in_t66"]]),
        "B_golden_other_tune": group([r for r in b if not r["in_t66"]]),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    gold, claims = t67.tune_rows()
    assert all(r["split"] == "tune" for r in gold.values())
    rows_a = replay_t66(gold)
    rows_b = replay_golden(gold, claims)
    res = {"code_revision": t67.code_revision(), "config": "T67 config b (change 1 on)",
           "summary": summarise(rows_a, rows_b), "A": rows_a, "B": rows_b,
           "recorded_replies": {f"{v}:{c}": {"verdict": r.verdict, "evidence_conflict": r.evidence_conflict,
                                              "evidence_context": r.evidence_context, "gold_verdict": r.gold_verdict,
                                              "why": r.why, "synthetic": True}
                                for (v, c), r in gate.RECORDED_VERIFY.items()}}
    Path(a.out).write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
    print(json.dumps(res["summary"], indent=1))
    for r in rows_a:
        if r["code_only_changes"] or r["recorded_changes"]:
            print(r["video_id"], "gold", r["gold"], "| b", r["config_b"]["label"], "| code", r["code_only"]["label"],
                  "| recorded", r["recorded"]["label"], r["recorded"]["rule"], r["recorded"]["deciding"],
                  r["recorded_changes"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
