"""T83 (c): offline re-baseline of the judge replays with no OCR. No model or API calls ($0).

Lead decision 2026-11-29: OCR is not used, and videos with no audio are out of scope. Every
eval number before T83 was made on inputs that had the golden set's stored EasyOCR text
fused in. This script re-runs the existing judge replays on the stored tune states with the
OCR-derived parts taken out wherever the state allows, under the T83 eval scope
(``app.evaluation.scope``), and puts the old and new numbers side by side.

**What "taking OCR out of a stored state" can and cannot do.** The states were produced from
inputs that contained OCR text, and nothing upstream of the judge is re-run here. So:

- a claim whose ``source_segment_ids`` are all on-screen segments (``o*``) is an OCR-only
  claim: it is removed, with its stance, roles, evidence, verdict and critic result;
- a claim grounded in both speech and screen segments (``mixed``) is kept as it was. Its
  wording, stance, context and search may have leaned on the screen text, and that cannot be
  undone here; it is listed;
- kept claims whose stance, stance details, context, or the video's frame / topic cite an
  on-screen segment are listed: the stored answer used OCR;
- the claim set itself came from an extraction that saw the screen text. Extraction, stance,
  retrieval and verification are not re-run, so a fair no-OCR number for any video that had
  on-screen text in its input needs a new paid run. Only a video whose input had no OCR
  segments at all is exact.

Gold, in the T83 scope: screen-only gold claims (``claim_source == "screen"``) are left out
of matching and of the gold label (re-derived by the §9 rules when a video loses claims), and
videos with no usable speech (``speech_scope.has_usable_speech``, T82's rule) are out of the
headline denominator. Both are reported.

Harnesses re-run (each first reproduces its own recorded numbers on the unfiltered states):

A. **T66's 18 finished states** (``evals/reports/T66/videos``) through T67's
   (``t67_label_rules_replay``: T64 guard re-applied; configs b and f), T72's (gold matching
   and the gold-verdict counterfactual) and T75's (``t75_label_policy_replay``: label_policy
   v1 and v2 with T74's recorded answers and T75's recorded roles). Reproduction is asserted
   against ``T67/results.json`` and ``T75/replay.json``.
B. **T78's 20 states** through T80's harness (``t80_v2_attribution_replay.replay_video``:
   R0 v2 as T78 ran it, R1 aggregation off, R3 v1 rules with T74's post-check undone, R4, and
   the gold-verdict counterfactuals). T80's script and T78's states are read with ``git show``
   from ``origin/eval/T80`` and ``origin/eval/T78`` (read only; neither is merged). R0 must
   reproduce T78's stored result on every unfiltered state (asserted).

Network: outbound sockets and DNS are blocked and provider API keys are removed from the
environment for the whole replay (as T80 did); the only things that run before the block are
local ``git show`` reads.

TUNE only: ``t67.tune_rows`` keeps only ``split == tune`` rows of ``videos.csv`` and their
claims; every video is asserted tune before its state or transcript is read. No test-split
file is opened.

    python scripts/t83_no_ocr_rebaseline.py --out ../evals/reports/T83/rebaseline.json \\
        --tables ../evals/reports/T83/tables.md          # from backend/
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import socket
import subprocess
import sys
import types
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///:memory:")

T80_REF = "origin/eval/T80"
T80_SCRIPT = "backend/scripts/t80_v2_attribution_replay.py"
T66_DIR = REPO / "evals" / "reports" / "T66" / "videos"
T67_RESULTS = REPO / "evals" / "reports" / "T67" / "results.json"
T75_REPLAY = REPO / "evals" / "reports" / "T75" / "replay.json"
DATASET = REPO / "research" / "claim-level" / "dataset"
API_KEY_VARS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "NCBI_API_KEY",
                "EVAL_ANTHROPIC_API_KEY", "EVAL_OPENAI_API_KEY")

# Per-claim maps in a stored state (raw JSON), filtered when a claim is removed.
PER_CLAIM_KEYS = ("claim_contexts", "stance_results", "stance_details", "claim_roles", "retrieval_queries",
                  "retrieved_evidence", "retrieval_attempts", "reranked_evidence", "library_evidence", "search_trail",
                  "found_study_evidence", "find_study_trail", "shared_study_trail", "retrieval_v2_trail",
                  "evidence_tiers", "verification_results", "verification_revisions", "critic_results")
# Kept claims' stored answers that can cite segments.
CITING_KEYS = ("stance_results", "stance_details", "claim_contexts")
SHORT = {"MISINFO": "MISINFO", "NO_MISINFO": "NO_MISINFO", "DEBUNKING": "DEBUNKING", "CANNOT_RECOGNIZE": "CANNOT_REC"}


# ------------------------------------------------------------------ network block


class NetworkBlocked(RuntimeError):
    pass


@contextmanager
def no_network():
    """Refuse every outbound connection (and DNS) for the block, and hide provider keys."""
    saved_env = {k: os.environ.pop(k) for k in API_KEY_VARS if k in os.environ}
    orig = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def refuse(*_a, **_k):
        raise NetworkBlocked("T83 is an offline replay: network access is blocked")

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = refuse, refuse, refuse
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = orig
        os.environ.update(saved_env)


# ------------------------------------------------------------------ harness modules


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout


def load_t80(source: str | None = None):
    """T80's harness from ``origin/eval/T80`` (read only), run as if it sat in backend/scripts so
    its own imports of T67's and T72's harnesses resolve."""
    src = source if source is not None else _git("show", f"{T80_REF}:{T80_SCRIPT}")
    mod = types.ModuleType("t80")
    mod.__file__ = str(HERE / "t80_v2_attribution_replay.py")
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)  # noqa: S102 - a pinned, read-only report script
    return mod


t67 = _load("t67", HERE / "t67_label_rules_replay.py")
t72 = _load("t72", REPO / "evals" / "reports" / "T72_error_analysis" / "analyze_t72.py")
t75 = _load("t75", HERE / "t75_label_policy_replay.py")

from app.core.extraction.speech_scope import NO_AUDIO_REASON, has_usable_speech, speech_word_count  # noqa: E402
from app.core.graph import routing as rt  # noqa: E402
from app.evaluation import metrics  # noqa: E402
from app.evaluation.routing_experiment.items import transcript_segments  # noqa: E402


# ------------------------------------------------------------------ OCR in a stored state


def is_ocr_segment(sid: Any) -> bool:
    return isinstance(sid, str) and len(sid) > 1 and sid[0] == "o" and sid[1:].isdigit()


def cites_ocr(obj: Any) -> list[str]:
    """Every on-screen segment id cited under a ``*segment_ids`` key anywhere in ``obj``."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.endswith("segment_ids") and isinstance(v, list):
                found += [s for s in v if is_ocr_segment(s)]
            else:
                found += cites_ocr(v)
    elif isinstance(obj, list):
        for v in obj:
            found += cites_ocr(v)
    return found


def claim_origin(claim: dict) -> str:
    segs = list(claim.get("source_segment_ids") or [])
    ocr = [s for s in segs if is_ocr_segment(s)]
    if segs and len(ocr) == len(segs):
        return "ocr_only"
    return "mixed" if ocr else "speech"


def drop_ocr(state: dict) -> tuple[dict, dict]:
    """The stored state with OCR-only claims removed, and what OCR still touches."""
    claims = list(state.get("claims") or [])
    origin = {c["claim_id"]: claim_origin(c) for c in claims}
    drop = {cid for cid, o in origin.items() if o == "ocr_only"}
    out = copy.deepcopy(state)
    out["claims"] = [c for c in claims if c["claim_id"] not in drop]
    for key in PER_CLAIM_KEYS:
        if isinstance(out.get(key), dict):
            out[key] = {k: v for k, v in out[key].items() if k not in drop}
    kept = [c["claim_id"] for c in out["claims"]]
    answers_citing = {}
    for cid in kept:
        hits = sorted({s for key in CITING_KEYS for s in cites_ocr((state.get(key) or {}).get(cid))},
                      key=lambda s: int(s[1:]))
        if hits:
            answers_citing[cid] = hits
    info = {
        "claims": len(claims),
        "ocr_only_dropped": sorted(drop, key=lambda c: int(c[1:])),
        "mixed_kept": [cid for cid in kept if origin[cid] == "mixed"],
        "answers_cite_ocr": answers_citing,
        "frame_cites_ocr": cites_ocr(state.get("video_frame")),
        "topic_cites_ocr": cites_ocr(state.get("video_topic")),
    }
    return out, info


# ------------------------------------------------------------------ gold in the T83 scope


def scoped_gold(row: dict, gold_claims: list[dict]) -> dict:
    """Screen-only gold claims left out; label re-derived (§9) when any was."""
    screen = [g for g in gold_claims if (g.get("claim_source") or "").strip().lower() == "screen"]
    kept = [g for g in gold_claims if g not in screen]
    label = row["video_level_label"]
    if screen:
        label = metrics.judge_label([(g["speaker_stance"], g["claim_verdict"]) for g in kept])
    return {"labelled": row["video_level_label"], "scored": label, "claims": kept,
            "screen_only": [g["claim_id"] for g in screen]}


def speech_check(vid: str, row: dict) -> dict:
    assert (row.get("split") or "").strip() == "tune", f"{vid} is not a tune video"
    data = json.loads((DATASET / "transcripts" / f"{vid}.json").read_text(encoding="utf-8"))
    segs = transcript_segments(data)
    dur = (data.get("transcript") or {}).get("duration_seconds") if isinstance(data.get("transcript"), dict) else None
    return {"usable": has_usable_speech(segs, dur), "words": speech_word_count(segs), "duration_seconds": dur}


def tune_scope(gold_rows: dict, claims: list[dict]) -> dict:
    """The T83 scope over the in-scope tune split: no-audio exclusions and screen-only claims."""
    by_vid: dict[str, list[dict]] = {}
    for c in claims:
        by_vid.setdefault(c["video_id"], []).append(c)
    excluded, screen, scored = [], [], []
    for vid, row in sorted(gold_rows.items(), key=lambda kv: int(kv[0][1:])):
        if not t67.in_scope(row):
            continue
        sp = speech_check(vid, row)
        g = scoped_gold(row, by_vid.get(vid, []))
        if g["screen_only"]:
            screen.append({"video_id": vid, "claim_ids": g["screen_only"], "claims_left": len(g["claims"]),
                           "labelled_gold": g["labelled"], "scored_gold": g["scored"],
                           "excluded_no_audio": not sp["usable"]})
        if not sp["usable"]:
            excluded.append({"video_id": vid, "reason": NO_AUDIO_REASON, "speech_words": sp["words"],
                             "duration_seconds": sp["duration_seconds"], "gold": row["video_level_label"],
                             "case_tags": row.get("case_tags", "")})
        else:
            scored.append(vid)
    return {"in_scope_tune_videos": len(excluded) + len(scored), "excluded_no_audio": excluded,
            "scored_videos": len(scored), "screen_only_claims": screen,
            "screen_only_claims_total": sum(len(s["claim_ids"]) for s in screen),
            "screen_only_claims_in_scored_videos": sum(len(s["claim_ids"]) for s in screen
                                                       if not s["excluded_no_audio"])}


# ------------------------------------------------------------------ A: T66 states (T67 / T72 / T75)


def _short(x: dict) -> dict:
    return {k: x[k] for k in ("label", "rule", "deciding") if k in x}


def _t67(state, key: str) -> dict:
    with t67.config(*t67.CONFIGS[key]):
        return _short(t67.run_judge(state))


def judge_t66(state_json: dict, vid: str, gold_claims: list[dict]) -> dict:
    base = t67.apply_t64_guard(t67._STATE.validate_python(state_json))
    gold_by_id = {g["claim_id"]: g for g in gold_claims}
    m = t72.match_video(vid, list(base["claims"]), gold_claims, False)
    overlay = t75.g5.overlay_state(base, vid)[0]
    v2s = t75.v2_state(base, vid)
    cf = t72.substitute(base, m, gold_by_id, verdict=True)
    ov_cf = t72.substitute(overlay, m, gold_by_id, verdict=True)
    frame = t75.gate.frame_of(vid)
    cf2 = t75.with_frame(t75.gate.selection_state(ov_cf, vid)[0], vid)
    return {
        "t67_b": _t67(base, "b"), "t67_f": _t67(base, "f"),
        "v1": _short(t75.judge_under(base, "v1")),
        "v2": _short(t75.judge_under(v2s, "v2")),  # v2 as shipped now: CENTRAL_AGGREGATION off (#171)
        "v2_t75": _short(t75.judge_under(v2s, "v2", CENTRAL_AGGREGATION=True)),  # v2 as T75 replayed it
        "cf_v1_gold_verdicts": _short(t75.judge_under(cf, "v1")),
        "cf_v2_gold_verdicts": _short(t75.judge_under(cf2, "v2")),
        "cf_v2_gold_verdicts_t75": _short(t75.judge_under(cf2, "v2", CENTRAL_AGGREGATION=True)),
        "v2_selected": [cid for cid, r in (v2s.get("claim_roles") or {}).items() if r.selected],
        "v2_recorded_frame_cites_ocr": [s for s in (frame.segment_ids if frame else []) if is_ocr_segment(s)],
        "gold_matched": sorted({x["gold"] for x in m.values() if x["gold"]}, key=lambda c: int(c[1:])),
    }


T66_KEYS = ("t67_b", "t67_f", "v1", "v2_t75", "v2", "cf_v1_gold_verdicts", "cf_v2_gold_verdicts_t75",
            "cf_v2_gold_verdicts")
# Recorded in T75/replay.json; T75 ran v2 with CENTRAL_AGGREGATION on (since #171 v2 has it off).
T75_CHECK = {"v1": "v1", "v2_t75": "v2", "cf_v1_gold_verdicts": "cf_v1_gold_verdicts",
             "cf_v2_gold_verdicts_t75": "cf_v2_gold_verdicts"}


def replay_t66(gold_rows: dict, by_vid: dict) -> list[dict]:
    t67_ref = {r["video_id"]: r for r in json.loads(T67_RESULTS.read_text())["A"]}
    t75_ref = {r["video_id"]: r for r in json.loads(T75_REPLAY.read_text())["A"]}
    rows = []
    for path in sorted(T66_DIR.glob("*.json"), key=lambda p: int(p.stem[1:])):
        rec = json.loads(path.read_text())
        if rec.get("status") != "finished":
            continue
        vid = rec["video_id"]
        row = gold_rows[vid]
        assert row["split"] == "tune", vid
        gold_all = by_vid.get(vid, [])
        g = scoped_gold(row, gold_all)
        with_ocr = judge_t66(rec["state"], vid, gold_all)
        # The harnesses must reproduce their own recorded numbers before anything is changed.
        assert with_ocr["t67_b"]["label"] == t67_ref[vid]["b"]["label"], (vid, "T67 b")
        assert with_ocr["t67_f"]["label"] == t67_ref[vid]["f"]["label"], (vid, "T67 f")
        for key, ref_key in T75_CHECK.items():
            ref = t75_ref[vid][ref_key]
            assert (with_ocr[key]["label"], with_ocr[key]["rule"], with_ocr[key]["deciding"]) == (
                ref["label"], ref["rule"], ref["deciding"]), (vid, key, with_ocr[key], ref)
        filtered, info = drop_ocr(rec["state"])
        no_ocr = judge_t66(filtered, vid, g["claims"])
        rows.append({"video_id": vid, "gold": g["labelled"], "gold_scoped": g["scored"],
                     "screen_only_gold": g["screen_only"], "speech": speech_check(vid, row),
                     "ocr_segments_in_input": rec["segment_counts_omitted"]["ocr_segments"],
                     "ocr": info, "with_ocr": with_ocr, "no_ocr": no_ocr})
    return rows


# ------------------------------------------------------------------ B: T78 states (T80)


T80_KEYS = ("R0", "R1", "R3", "R4", "cf_gold_v1", "cf_gold_v2")
T80_CHECK = ("R0", "R1", "R3", "R4", "cf_gold_v1")  # against T80's replay.json (cf_gold_v2: v2 changed in #171)


def pin_t80_configs(t80) -> None:
    """T78 ran v2 with CENTRAL_AGGREGATION on; since #171 v2 has it off. Pin R0 to what T78 ran,
    so it still reproduces T78. R1 (v2, aggregation off) is now the same as shipped v2."""
    pol, over = t80.CONFIG_SWITCHES["R0"]
    assert pol == "v2" and over == {}, t80.CONFIG_SWITCHES["R0"]
    t80.CONFIG_SWITCHES["R0"] = ("v2", {"CENTRAL_AGGREGATION": True})


def _t80_short(row: dict) -> dict:
    return {k: _short(row[k]) for k in T80_KEYS}


def replay_t78(t80, recs: dict, gold_rows: dict, by_vid: dict, t80_ref: dict) -> list[dict]:
    pin_t80_configs(t80)
    rows = []
    for vid in t80.T78_ORDER:
        row = gold_rows[vid]
        assert row["split"] == "tune", f"{vid} is not a tune video"
        rec = recs[vid]
        assert rec["video_id"] == vid and rec["status"] == "finished", vid
        gold_all = by_vid.get(vid, [])
        g = scoped_gold(row, gold_all)
        base = t80.replay_video(rec, row, gold_all)
        if diffs := t80.check_r0(base):
            raise AssertionError(f"{vid}: R0 does not reproduce T78: {diffs}")
        for k in T80_CHECK:
            ref = t80_ref[vid][k]
            assert (base[k]["label"], base[k]["rule"], base[k]["deciding"]) == (
                ref["label"], ref["rule"], ref["deciding"]), (vid, k, "does not reproduce T80")
        filtered, info = drop_ocr(rec["state"])
        scoped_row = {**row, "video_level_label": g["scored"]}
        new = t80.replay_video({**rec, "state": filtered}, scoped_row, g["claims"])
        roles = (rec["state"].get("claim_roles") or {})
        dropped_selected = [c for c in info["ocr_only_dropped"] if (roles.get(c) or {}).get("selected")]
        rows.append({"video_id": vid, "gold": g["labelled"], "gold_scoped": g["scored"],
                     "screen_only_gold": g["screen_only"], "speech": speech_check(vid, row),
                     "ocr_segments_in_input": rec["segment_counts_omitted"]["ocr_segments"],
                     "ocr": {**info, "dropped_were_selected": dropped_selected},
                     "with_ocr": _t80_short(base), "no_ocr": _t80_short(new)})
    return rows


# ------------------------------------------------------------------ summary


def _ok(row: dict, mode: str, key: str) -> bool:
    gold = row["gold"] if mode == "with_ocr" else row["gold_scoped"]
    return row[mode][key]["label"] == gold


def totals(rows: list[dict], keys: Iterable[str], extra: Iterable[str] = ()) -> dict:
    extra = set(extra)
    base = [r for r in rows if r["video_id"] not in extra]  # T66's 18
    scoped = [r for r in base if r["speech"]["usable"]]
    scoped_all = [r for r in rows if r["speech"]["usable"]]
    out = {}
    for k in keys:
        out[k] = {
            "old_18": sum(_ok(r, "with_ocr", k) for r in base),
            "no_ocr_states_18": sum(_ok(r, "no_ocr", k) for r in base),
            "no_ocr_scoped": sum(_ok(r, "no_ocr", k) for r in scoped),
            "old_on_scoped_videos": sum(_ok(r, "with_ocr", k) for r in scoped),
            "n_scoped": len(scoped),
            "changed_vs_old": [r["video_id"] for r in base if r["no_ocr"][k]["label"] != r["with_ocr"][k]["label"]],
            "correctness_changed": [r["video_id"] for r in base if _ok(r, "no_ocr", k) != _ok(r, "with_ocr", k)],
        }
        if extra:
            out[k].update(old_all=sum(_ok(r, "with_ocr", k) for r in rows),
                          no_ocr_scoped_all=sum(_ok(r, "no_ocr", k) for r in scoped_all), n_scoped_all=len(scoped_all))
    return out


def paid_rerun_need(row: dict, keys: Iterable[str]) -> dict:
    """Why a fair no-OCR number for this video needs a new paid run (or why it doesn't)."""
    o = row["ocr"]
    reasons = []
    if not row["speech"]["usable"]:
        return {"verdict": "out of scope (no usable speech)", "reasons": [NO_AUDIO_REASON]}
    if row["ocr_segments_in_input"] == 0:
        return {"verdict": "exact (input had no on-screen text)", "reasons": []}
    deciding = {c for k in keys for c in row["no_ocr"][k]["deciding"]}
    if o["ocr_only_dropped"]:
        reasons.append(f"OCR-only claims removed: {', '.join(o['ocr_only_dropped'])}")
    if o.get("dropped_were_selected"):
        reasons.append(f"removed claims held selection slots ({', '.join(o['dropped_were_selected'])}); "
                       "the claims that would take them were never verified")
    lean = sorted(deciding & (set(o["mixed_kept"]) | set(o["answers_cite_ocr"])), key=lambda c: int(c[1:]))
    if lean:
        reasons.append(f"deciding claims grounded in or answered from screen text: {', '.join(lean)}")
    if o["frame_cites_ocr"] or row["with_ocr"].get("v2_recorded_frame_cites_ocr"):
        reasons.append("the video frame cites on-screen segments")
    if row["screen_only_gold"]:
        reasons.append(f"screen-only gold claims left out: {', '.join(row['screen_only_gold'])}")
    label_moved = any(row["no_ocr"][k]["label"] != row["with_ocr"][k]["label"] for k in keys)
    if label_moved:
        reasons.append("a label moved when OCR was taken out")
    strong = bool(lean or o["ocr_only_dropped"] or row["screen_only_gold"] or label_moved
                  or o.get("dropped_were_selected"))
    verdict = "paid re-run needed" if strong else "paid re-run advised (extraction saw screen text)"
    return {"verdict": verdict, "reasons": reasons or ["claims were extracted from an input with screen text"]}


# ------------------------------------------------------------------ tables


def _cell(row: dict, mode: str, key: str) -> str:
    x = row[mode][key]
    return f"{SHORT[x['label']]} {'✓' if _ok(row, mode, key) else '✗'}"


def table(rows: list[dict], keys: tuple[str, ...], tot: dict, title: str, extra: Iterable[str] = ()) -> list[str]:
    head = "| video | gold (scoped) | OCR segs | OCR-only claims dropped | " + " | ".join(
        f"{k} old → no OCR" for k in keys) + " |"
    out = [f"### {title}", "", head, "|---|---|---|---|" + "---|" * len(keys)]
    for r in rows:
        gold = SHORT[r["gold"]] + ("" if r["gold"] == r["gold_scoped"] else f" → {SHORT[r['gold_scoped']]}")
        if not r["speech"]["usable"]:
            gold += " (no audio: excluded)"
        cells = []
        for k in keys:
            a, b = _cell(r, "with_ocr", k), _cell(r, "no_ocr", k)
            cells.append(a if a == b and r["no_ocr"][k]["label"] == r["with_ocr"][k]["label"] else f"{a} → **{b}**")
        drops = ", ".join(r["ocr"]["ocr_only_dropped"]) or "–"
        tag = " *" if r["video_id"] in set(extra) else ""
        out.append(f"| {r['video_id']}{tag} | {gold} | {r['ocr_segments_in_input']} | {drops} | " + " | ".join(cells) + " |")
    out.append("| **correct, T66's 18 (old gold, with OCR)** | | | | " + " | ".join(str(tot[k]["old_18"]) for k in keys) + " |")
    out.append("| **correct, T66's 18, OCR out (scoped gold)** | | | | "
               + " | ".join(str(tot[k]["no_ocr_states_18"]) for k in keys) + " |")
    n = tot[keys[0]]["n_scoped"]
    out.append(f"| **correct / {n} in scope (no-audio out), OCR out** | | | | "
               + " | ".join(str(tot[k]["no_ocr_scoped"]) for k in keys) + " |")
    out.append(f"| correct / {n}, old (with OCR), same videos | | | | "
               + " | ".join(str(tot[k]["old_on_scoped_videos"]) for k in keys) + " |")
    if extra:
        out.append("| correct, all 20 old | | | | " + " | ".join(str(tot[k]["old_all"]) for k in keys) + " |")
        m = tot[keys[0]]["n_scoped_all"]
        out.append(f"| correct / {m} of the 20 in scope, OCR out | | | | "
                   + " | ".join(str(tot[k]["no_ocr_scoped_all"]) for k in keys) + " |")
    return out + [""]


def tables_md(res: dict) -> str:
    out = ["# T83 re-baseline tables (generated by backend/scripts/t83_no_ocr_rebaseline.py)", ""]
    out += table(res["A"]["videos"], T66_KEYS, res["A"]["totals"], "A. T66's 18 stored states (T67 / T72 / T75)")
    out += table(res["B"]["videos"], T80_KEYS, res["B"]["totals"], "B. T78's 20 stored states (T80)",
                 extra=res["B"]["extra"])
    out += ["`*` not one of T66's 18.", "", "### Where a fair no-OCR number needs a paid run", "",
            "| video | T66 states (A) | T78 states (B) |", "|---|---|---|"]
    a = {r["video_id"]: r["paid_rerun"] for r in res["A"]["videos"]}
    b = {r["video_id"]: r["paid_rerun"] for r in res["B"]["videos"]}
    for vid in sorted(set(a) | set(b), key=lambda v: int(v[1:])):
        def fmt(x):
            return "n/a" if x is None else f"**{x['verdict']}**" + (f": {'; '.join(x['reasons'])}" if x["reasons"] else "")
        out.append(f"| {vid} | {fmt(a.get(vid))} | {fmt(b.get(vid))} |")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tables", default=None)
    args = ap.parse_args(argv)
    # Local git reads only, before the network block.
    t80 = load_t80()
    recs = t80.load_t78(None)
    t80_ref = {r["video_id"]: r for r in json.loads(_git("show", f"{T80_REF}:evals/reports/T80/replay.json"))["videos"]}
    revisions = {"code": t67.code_revision(), "t80": _git("rev-parse", T80_REF).strip(),
                 "t78": _git("rev-parse", t80.T78_REF).strip()}
    with no_network():
        gold_rows, claims = t67.tune_rows()
        assert all((r.get("split") or "").strip() == "tune" for r in gold_rows.values()), "non-tune row"
        assert rt.matching_label_policy() == "v1", "run with the shipped switches (label_policy v1)"
        by_vid: dict[str, list[dict]] = {}
        for c in claims:
            by_vid.setdefault(c["video_id"], []).append(c)
        scope = tune_scope(gold_rows, claims)
        a_rows = replay_t66(gold_rows, by_vid)
        b_rows = replay_t78(t80, recs, gold_rows, by_vid, t80_ref)
        assert rt.matching_label_policy() == "v1", "switches not restored"
    for r in a_rows:
        r["paid_rerun"] = paid_rerun_need(r, ("v1", "v2"))
    for r in b_rows:
        r["paid_rerun"] = paid_rerun_need(r, T80_KEYS[:4])
    res = {
        "model_calls": 0, "network": "blocked during the replay; provider keys removed", "split": "tune",
        "inputs": {"include_ocr": False, "exclude_no_audio": True,
                   "note": "stored states were made WITH OCR text; only OCR-only claims are removed"},
        "revisions": revisions, "scope": scope,
        "A": {"source": "evals/reports/T66/videos (18 finished)", "keys": T66_KEYS,
              "totals": totals(a_rows, T66_KEYS), "videos": a_rows},
        "B": {"source": f"{t80.T78_REF}:{t80.T78_PATH} via {T80_REF}:{T80_SCRIPT}", "keys": T80_KEYS,
              "extra": list(t80.EXTRA), "totals": totals(b_rows, T80_KEYS, t80.EXTRA), "videos": b_rows},
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    if args.tables:
        Path(args.tables).write_text(tables_md(res))
    print(json.dumps({part: {k: [v["old_18"], v["no_ocr_states_18"], v["no_ocr_scoped"], v["n_scoped"]]
                             for k, v in res[part]["totals"].items()} for part in ("A", "B")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
