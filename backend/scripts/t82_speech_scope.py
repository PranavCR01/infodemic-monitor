"""T82: the no-speech threshold on the golden set's TUNE split ($0, no model call).

For every tune video: Whisper segments, raw words, content words after
``speech_scope`` drops non-speech segments, words a minute, and whether
``has_usable_speech`` keeps it in scope (with and without the video length). Also lists
every segment the rule treats as non-speech, so a reader can check none is real speech.

FIREWALL: reads ``videos.csv`` rows with ``split == "tune"`` only (asserted) and only
those videos' transcript files. The test split is never opened.

    python scripts/t82_speech_scope.py            # from backend/; writes evals/reports/T82/speech_scope.json
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.core.extraction import speech_scope as ss  # noqa: E402

DATASET = REPO / "research" / "claim-level" / "dataset"
OUT = REPO / "evals" / "reports" / "T82" / "speech_scope.json"


def tune_rows() -> list[dict]:
    rows = [row for row in csv.DictReader((DATASET / "videos.csv").open()) if row["split"] == "tune"]
    assert rows and all(row["split"] == "tune" for row in rows), "tune split only"
    return rows


def main() -> int:
    per, dropped = [], []
    for row in tune_rows():
        assert row["split"] == "tune"
        t = json.loads((DATASET / "transcripts" / f"{row['video_id']}.json").read_text())["transcript"]
        segs = t["segments"] or []
        dur = t.get("duration_seconds")
        content = ss.content_words(segs)
        for s in segs:
            if ss.is_non_speech(s["text"]):
                dropped.append({"video_id": row["video_id"], "start": s["start"], "end": s["end"], "text": s["text"]})
        per.append({
            "video_id": row["video_id"], "language": t.get("language"), "duration_seconds": dur,
            "segments": len(segs), "raw_words": sum(len(s["text"].split()) for s in segs),
            "content_words": content,
            "content_words_per_minute": round(content / (dur / 60), 1) if dur else None,
            "in_scope": ss.has_usable_speech(segs, dur),
            "in_scope_without_length": ss.has_usable_speech(segs),
            "gold_label": row["video_level_label"], "text_type": row["text_type"], "case_tags": row["case_tags"],
        })
    out_ids = [p["video_id"] for p in per if not p["in_scope"]]
    kept = [p for p in per if p["in_scope"]]
    report = {
        "split": "tune", "videos": len(per),
        "rule": {"MIN_CONTENT_WORDS": ss.MIN_CONTENT_WORDS, "MIN_WORDS_PER_MINUTE": ss.MIN_WORDS_PER_MINUTE,
                 "LOOP_MIN_TOKENS": ss.LOOP_MIN_TOKENS, "LOOP_MAX_DISTINCT_SHARE": round(ss.LOOP_MAX_DISTINCT_SHARE, 3)},
        "out_of_scope": out_ids,
        "out_of_scope_without_length": [p["video_id"] for p in per if not p["in_scope_without_length"]],
        "in_scope_min_content_words": min(p["content_words"] for p in kept),
        "in_scope_min_words_per_minute": min(p["content_words_per_minute"] for p in kept if p["content_words_per_minute"]),
        "non_speech_segments": dropped,
        "per_video": sorted(per, key=lambda p: p["content_words"]),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("per_video", "non_speech_segments")}, indent=1))
    print("non-speech segments:", [(d["video_id"], d["text"]) for d in dropped])
    for p in report["per_video"][:10]:
        print(p["video_id"], p["content_words"], p["content_words_per_minute"], p["in_scope"], p["case_tags"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
