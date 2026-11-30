"""T82 (gate): byte-identical output with the switch off, and for every video with speech
with it on.

Prints sha256 fingerprints. Run it in this tree and with ``FP_BACKEND`` pointing at a checkout
of the base (origin/langgraph-build) and compare; it uses only APIs that exist in both.
``FP_T82=on`` turns ``routing.NO_AUDIO_OUT_OF_SCOPE`` on in this tree before anything runs
(the base has no switch, so it is compared as is).

1. T79's harness unchanged (``t79_off_fingerprint.py``: T75's full mocked graph runs on the
   sample and the v135 production transcript with every model request, state,
   classification, persistence and result API; judge replays on T66 states and golden tune
   claims; routing hashes; validation on stored T78 tune states; the v5 verifier).
2. The default (stub-node) graph on every TUNE transcript, as Whisper gave it: the final
   state of each run, split into videos with usable speech and the four without
   (v100, v110, v144, v146). With the switch on, only the second set may change.

FIREWALL: tune rows only (asserted); test-split transcripts are never opened.

    python scripts/t82_off_fingerprint.py                     # from backend/
    FP_T82=on python scripts/t82_off_fingerprint.py
    FP_BACKEND=/path/to/base/backend python scripts/t82_off_fingerprint.py
"""
from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DATASET = REPO / "research" / "claim-level" / "dataset"
NO_SPEECH = ("v100", "v110", "v144", "v146")  # from scripts/t82_speech_scope.py


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


t79 = _load("t79fp", HERE / "t79_off_fingerprint.py")  # sets sys.path to FP_BACKEND when given
sha = t79.sha


def tune_graph_fingerprints() -> dict:
    from app.core.graph.builder import compile_graph, run_config
    from app.core.graph.nodes import make_stub_nodes
    from app.core.graph.state import TranscriptSegment, initial_state

    rows = [row for row in csv.DictReader((DATASET / "videos.csv").open()) if row["split"] == "tune"]
    assert rows and all(row["split"] == "tune" for row in rows), "tune split only"
    speech, silent = {}, {}
    for row in rows:
        vid = row["video_id"]
        t = json.loads((DATASET / "transcripts" / f"{vid}.json").read_text())["transcript"]
        segs = [TranscriptSegment(segment_id=f"t{i}", start=float(s["start"]), end=max(float(s["start"]), float(s["end"])),
                                  text=s["text"].strip())
                for i, s in enumerate((x for x in t["segments"] if x["text"].strip()), start=1)]
        nodes = make_stub_nodes()
        nodes["transcribe_audio"] = lambda s, segs=segs: {"transcript_segments": list(segs)}
        nodes["extract_ocr"] = lambda s: {"ocr_segments": []}  # no OCR (lead decision 2026-11-29)
        g = compile_graph(nodes)
        state = g.invoke(initial_state(job_id=f"fp-{vid}", video_id=vid, media_uri=f"fusion://{vid}",
                                       pipeline_version="graph_v1"), run_config(f"fp-{vid}"))
        state = {k: v for k, v in state.items()}
        (silent if vid in NO_SPEECH else speech)[vid] = sha(state)
    return {"speech_videos": len(speech), "speech_sha": sha(speech),
            "no_speech_videos": len(silent), "no_speech_sha": sha(silent), "no_speech_per_video": silent}


def main() -> int:
    from app.core.graph import routing as r

    if os.environ.get("FP_T82") == "on" and hasattr(r, "NO_AUDIO_OUT_OF_SCOPE"):
        r.NO_AUDIO_OUT_OF_SCOPE = True
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        t79.main()
    print(f"code under test: {r.__file__}; NO_AUDIO_OUT_OF_SCOPE={getattr(r, 'NO_AUDIO_OUT_OF_SCOPE', 'absent')}",
          file=sys.stderr)
    out = {"t79_harness": json.loads(buf.getvalue()), "tune_graph": tune_graph_fingerprints()}
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
