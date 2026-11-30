"""T79 (1) gate: re-run the §10 quote check over stored TUNE states, switch off vs on.

The stored states (T66 on langgraph-build, T78 read with ``git show`` from ``origin/eval/T78``;
tune only) omit the segments, so they are rebuilt from the golden set's tune transcripts the
way the runs built them (``dataset.transcript_input`` -> ``graph_provider.segments_from_fusion``
-> ``nodes.fuse_by_overlap``). videos.csv is filtered to split == "tune" before any video,
claim or transcript is loaded, and every video is asserted tune.

For every quote_membership flag: does it still fire with ``routing.OCR_QUOTE_MATCH`` on, and
for each cleared one the OCR window that now contains it (a person checks it is not a
fabrication). Also checks that the switch-off recomputation reproduces the stored flags.

    python scripts/t79_quote_revalidation.py [--t78-ref origin/eval/T78] [--out ../evals/reports/T79/quote_revalidation.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = Path(os.environ.get("FP_BACKEND") or HERE.parent)  # the fingerprint gate runs it on the base too
REPO = HERE.parent.parent  # data and stored states: this checkout
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

from pydantic import TypeAdapter  # noqa: E402

from app.core.graph import routing as rt  # noqa: E402
from app.core.graph import validation as val  # noqa: E402
from app.core.graph.nodes import fuse_by_overlap  # noqa: E402
from app.core.graph.state import PipelineState  # noqa: E402
from app.core.inference.providers.graph_provider import segments_from_fusion  # noqa: E402
from app.evaluation.dataset import transcript_input  # noqa: E402

DATASET = REPO / "research" / "claim-level" / "dataset"
T66_DIR = REPO / "evals" / "reports" / "T66" / "videos"
T78_PATH = "evals/reports/T78/videos"
_STATE = TypeAdapter(PipelineState)


def tune_ids() -> set[str]:
    with open(DATASET / "videos.csv", newline="", encoding="utf-8") as f:
        tune = {r["video_id"] for r in csv.DictReader(f) if (r.get("split") or "").strip() == "tune"}
    assert tune, "no tune videos"
    return tune


def stored_runs(t78_ref: str | None, tune: set[str]) -> list[tuple[str, dict]]:
    runs = [("T66", json.loads(p.read_text())) for p in sorted(T66_DIR.glob("*.json"))]
    if t78_ref:
        names = subprocess.run(["git", "ls-tree", "--name-only", f"{t78_ref}:{T78_PATH}"], cwd=REPO,
                               capture_output=True, text=True, check=True).stdout.split()
        for n in sorted(names):
            vid = n.removesuffix(".json")
            if vid not in tune:  # never read a non-tune file
                continue
            text = subprocess.run(["git", "show", f"{t78_ref}:{T78_PATH}/{n}"], cwd=REPO,
                                  capture_output=True, text=True, check=True).stdout
            runs.append(("T78", json.loads(text)))
    out = []
    for run, rec in runs:
        assert rec["video_id"] in tune, f"{run} {rec['video_id']} is not a tune video"
        if rec.get("status") == "finished":
            out.append((run, rec))
    return out


def rebuilt_state(rec: dict) -> PipelineState:
    vid = rec["video_id"]
    ts, ocr, _ = segments_from_fusion(transcript_input(DATASET, vid, include_ocr=True).fusion)  # T79 measured OCR quotes
    state = _STATE.validate_python(rec["state"])
    state.update(transcript_segments=ts, ocr_segments=ocr, fused_segments=fuse_by_overlap(ts, ocr))
    return state


def quote_issues(state: PipelineState, on: bool) -> list[str]:
    old = rt.OCR_QUOTE_MATCH
    rt.OCR_QUOTE_MATCH = on
    try:
        return [str(i) for i in val.check_quotes(state)]
    finally:
        rt.OCR_QUOTE_MATCH = old


def where(state: PipelineState, issue: str) -> dict:
    """The quote, and the OCR window / transcript stretch that best shows where it came from."""
    q = issue.split(" quotes ", 1)[1].rsplit(", which is not in the video", 1)[0]
    quote = eval(q)  # noqa: S307 - the repr the validator wrote
    import re

    pieces = [val._compact(p) for p in re.split(r"\.\.\.|…", quote.rstrip("…").rstrip(".")) if val._norm(p)]
    hits = [w for w in val.ocr_windows(state) if all(p in w for p in pieces)]
    return {"quote": quote, "ocr_window": hits[0] if hits else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--t78-ref", default="origin/eval/T78")
    ap.add_argument("--out", default=str(REPO / "evals" / "reports" / "T79" / "quote_revalidation.json"))
    a = ap.parse_args(argv)
    tune = tune_ids()
    rows, mismatch = [], []
    n = {"stored": 0, "off": 0, "on": 0, "stored_cleared": 0}
    for run, rec in stored_runs(a.t78_ref, tune):
        state = rebuilt_state(rec)
        stored = sorted(e for e in rec["state"].get("validation_errors") or [] if e.startswith("quote_membership"))
        off, on = sorted(quote_issues(state, False)), sorted(quote_issues(state, True))
        assert all(i in off for i in on), "the switch must only clear flags"
        if off != stored:
            mismatch.append({"run": run, "video_id": rec["video_id"],
                             "stored_not_recomputed": [i for i in stored if i not in off],
                             "recomputed_not_stored": [i for i in off if i not in stored]})
        cleared = [i for i in off if i not in on]
        n["stored"] += len(stored)
        n["off"] += len(off)
        n["on"] += len(on)
        n["stored_cleared"] += sum(1 for i in stored if i in cleared)
        rows.append({"run": run, "video_id": rec["video_id"], "stored_flags": len(stored),
                     "flags_off": len(off), "flags_on": len(on),
                     "cleared": [{"issue": i, "was_stored": i in stored, **where(state, i)} for i in cleared],
                     "still_flagged": on})
    out = {"tune_only": True, "videos": len(rows), "stored_flags": n["stored"], "flags_off": n["off"],
           "flags_on": n["on"], "stored_flags_cleared": n["stored_cleared"],
           "off_matches_stored": not mismatch, "mismatch": mismatch, "t78_ref": a.t78_ref,
           "t78_commit": subprocess.run(["git", "rev-parse", a.t78_ref], cwd=REPO, capture_output=True,
                                        text=True).stdout.strip() if a.t78_ref else None,
           "rows": rows}
    Path(a.out).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: out[k] for k in ("videos", "stored_flags", "flags_off", "flags_on",
                                          "stored_flags_cleared", "off_matches_stored")}))
    for r in rows:
        for c in r["cleared"]:
            print("CLEARED", r["run"], r["video_id"], "stored" if c["was_stored"] else "rebuilt-only",
                  repr(c["quote"]), "->", c["ocr_window"])
        for s in r["still_flagged"]:
            print("STILL", r["run"], r["video_id"], s[:160])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
