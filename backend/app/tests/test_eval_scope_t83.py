"""T83: eval inputs mirror production (no OCR) and the eval scope (no-audio videos out,
screen-only gold claims reported but not scored). Fixtures only; no model calls."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from app.core.extraction import speech_scope
from app.core.extraction.speech_scope import NO_AUDIO_REASON, has_usable_speech
from app.core.schemas.pipeline import MisinfoLabel
from app.evaluation.dataset import (
    FusionResult,
    VideoInput,
    load_dataset,
    load_inputs,
    transcript_input,
)
from app.evaluation.records import VideoPrediction
from app.evaluation.routing_experiment.items import ocr_segments, transcript_segments
from app.evaluation.runner import InputOptions, RunConfig, load_run, run_evaluation
from app.evaluation.scope import apply_scope, without_screen_claims

FIXTURES = Path(__file__).parent / "fixtures" / "eval"

VIDEO_COLS = ["video_id", "source_url", "platform", "topic", "video_level_label", "misinfo_basis", "review_reasons",
              "text_type", "case_tags", "split", "annotator", "confidence", "review_status", "reviewer",
              "reviewer_notes", "notes"]
CLAIM_COLS = ["video_id", "claim_id", "claim_text", "claim_source", "claim_kind", "start_seconds", "end_seconds",
              "speaker_stance", "claim_verdict", "evidence_supporting", "evidence_contradicting", "annotator",
              "confidence", "review_status", "reviewer", "reviewer_notes", "notes"]

SPEECH = "Drinking hot water every morning cures the flu and every cold, trust me on this one."
OCR = [{"time": 0.0, "text": "HOT WATER CURES FLU", "confidence": 0.9},
       {"time": 2.0, "text": "HOT WATER CURES FLU", "confidence": 0.9},
       {"time": 4.0, "text": "DOCTORS HATE THIS", "confidence": 0.8}]


def _transcript(vid: str, segments: list[str], duration: float = 30.0) -> dict:
    return {
        "video_id": vid,
        "transcript": {"language": "en", "duration_seconds": duration,
                       "segments": [{"id": f"t{i + 1}", "start": 2.0 * i, "end": 2.0 * i + 2, "text": t}
                                    for i, t in enumerate(segments)]},
        "ocr": {"engine": "easyocr"},
        "on_screen": {"frames_sampled": 3, "detections": OCR},
    }


@pytest.fixture
def golden(tmp_path) -> Path:
    """Three tune videos: speech (with one screen-only gold claim), a text card over music,
    and Whisper's stock output on silence."""
    d = tmp_path / "golden"
    (d / "transcripts").mkdir(parents=True)
    videos = [
        {"video_id": "s1", "video_level_label": "MISINFO", "misinfo_basis": "contradicted", "case_tags": "multi_claim"},
        {"video_id": "s2", "video_level_label": "MISINFO", "misinfo_basis": "contradicted", "case_tags": "screen_only"},
        {"video_id": "s3", "video_level_label": "NO_MISINFO", "case_tags": "screen_only"},
    ]
    claims = [
        {"video_id": "s1", "claim_id": "c1", "claim_text": "Hot water cures the flu", "claim_source": "both",
         "speaker_stance": "ENDORSES", "claim_verdict": "CONTRADICTED"},
        {"video_id": "s1", "claim_id": "c2", "claim_text": "Doctors hate hot water", "claim_source": "screen",
         "speaker_stance": "ENDORSES", "claim_verdict": "INSUFFICIENT_EVIDENCE"},
        {"video_id": "s2", "claim_id": "c1", "claim_text": "Salt raises blood pressure", "claim_source": "screen",
         "speaker_stance": "ENDORSES", "claim_verdict": "CONTRADICTED"},
        {"video_id": "s3", "claim_id": "c1", "claim_text": "Walking is good for you", "claim_source": "both",
         "speaker_stance": "ENDORSES", "claim_verdict": "SUPPORTED"},
    ]
    for name, cols, rows in (("videos.csv", VIDEO_COLS, videos), ("claims.csv", CLAIM_COLS, claims)):
        with open(d / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            extra = {"claim_kind": "research_question"} if name == "claims.csv" else {"split": "tune"}
            for r in rows:
                w.writerow({**{c: "" for c in cols}, **extra, **r})
    for vid, segs in (("s1", [SPEECH]), ("s2", ["[Music]", "♪ ♪"]), ("s3", ["You"])):
        (d / "transcripts" / f"{vid}.json").write_text(json.dumps(_transcript(vid, segs)))
    return d


# --- (a) the loader ------------------------------------------------------------

def test_transcript_input_has_no_ocr_by_default(golden):
    f = transcript_input(golden, "s1").fusion
    assert f.visual_text == "" and "ocr_segments" not in f.metadata
    assert f.combined_content == f"[SPEECH]\n{SPEECH}"
    assert f.metadata["include_ocr"] is False and f.metadata["visual_length_chars"] == 0
    assert f.metadata["duration_seconds"] == 30.0
    assert f.metadata["transcript_segments"] == [{"start": 0.0, "end": 2.0, "text": SPEECH}]


def test_include_ocr_is_byte_identical_to_the_input_before_t83(golden):
    """The comparison mode rebuilds exactly what the pre-T83 loader built."""
    data = json.loads((golden / "transcripts" / "s1.json").read_text())
    speech, captions = transcript_segments(data), ocr_segments(data)
    transcript = " ".join(s.text for s in speech)
    visual = "\n".join(c.text for c in captions)
    before = VideoInput(video_id="s1", fusion=FusionResult(
        transcript=transcript, visual_text=visual,
        combined_content="\n".join(p for p in (f"[SPEECH]\n{transcript}", f"[ON-SCREEN TEXT]\n{visual}") if p),
        metadata={
            "source": "golden:transcripts/s1.json",
            "audio_length_chars": len(transcript),
            "visual_length_chars": len(visual),
            "transcript_segments": [s.model_dump(include={"start", "end", "text"}) for s in speech],
            "ocr_segments": [c.model_dump(include={"start", "end", "text"}) for c in captions],
        },
    ))
    now = transcript_input(golden, "s1", include_ocr=True)
    assert visual  # the fixture does have screen text
    assert now.model_dump_json() == before.model_dump_json()


def test_load_dataset_carries_the_flag(golden):
    assert load_dataset(golden).include_ocr is False
    ds = load_dataset(golden, include_ocr=True)
    assert ds.include_ocr is True and ds.inputs["s1"].fusion.visual_text
    assert ds.input("s1").fusion.visual_text  # built on demand with the same flag


def test_inputs_jsonl_drops_visual_text_unless_asked(tmp_path):
    p = tmp_path / "inputs.jsonl"
    p.write_text(json.dumps({"video_id": "v1", "transcript": "speech here", "visual_text": "CARD",
                             "combined_content": "[SPEECH]\nspeech here\n[ON-SCREEN TEXT]\nCARD",
                             "metadata": {"ocr_segments": [{"start": 0, "end": 1, "text": "CARD"}], "k": 1}}) + "\n")
    off = load_inputs(p)["v1"].fusion
    assert off.visual_text == "" and off.combined_content == "[SPEECH]\nspeech here"
    assert off.metadata == {"k": 1, "include_ocr": False}
    on = load_inputs(p, include_ocr=True)["v1"].fusion
    assert on.visual_text == "CARD" and "CARD" in on.combined_content
    assert on.metadata == {"ocr_segments": [{"start": 0, "end": 1, "text": "CARD"}], "k": 1}


# --- (b) scope -------------------------------------------------------------------

def test_speech_rule_names_and_cases():
    assert NO_AUDIO_REASON == "out_of_scope:no_audio"
    assert not has_usable_speech([])
    assert not has_usable_speech(None, duration_seconds=5.0)
    assert not has_usable_speech([{"text": "You"}])
    assert not has_usable_speech([{"text": "[Music]"}, {"text": "Thank you."}, {"text": "Thank you."}])
    assert has_usable_speech([{"text": "Vaccines cause autism"}])  # T82: a short claim is speech
    assert has_usable_speech([{"text": SPEECH}])
    assert has_usable_speech(["¿Cómo escoger el sexo de tu bebé? Parte 2. ¿Sabías que"])  # any script
    assert speech_scope.MIN_CONTENT_WORDS == 3


def test_screen_only_claims_leave_the_gold_and_the_label_is_rederived(golden):
    ds = load_dataset(golden)
    s1, rep1 = without_screen_claims(ds.video("s1"))
    assert [c.claim_id for c in s1.claims] == ["c1"] and s1.label == MisinfoLabel.MISINFO
    assert rep1.claim_ids == ["c2"] and rep1.labelled_gold == rep1.scored_gold == "MISINFO"
    s2, rep2 = without_screen_claims(ds.video("s2"))
    assert s2.claims == [] and s2.label == MisinfoLabel.CANNOT_RECOGNIZE and s2.misinfo_basis is None
    assert (rep2.labelled_gold, rep2.scored_gold) == ("MISINFO", "CANNOT_RECOGNIZE")
    s3, rep3 = without_screen_claims(ds.video("s3"))
    assert rep3 is None and s3 is ds.video("s3")


def test_apply_scope_excludes_no_audio_and_reports(golden):
    ds = load_dataset(golden)
    videos, rep = apply_scope(ds.videos, ds.inputs)
    assert [v.video_id for v in videos] == ["s1"]
    assert [(x.video_id, x.reason, x.speech_words) for x in rep.excluded_no_audio] == [
        ("s2", NO_AUDIO_REASON, 0), ("s3", NO_AUDIO_REASON, 0)]
    assert [x.video_id for x in rep.screen_only_claims] == ["s1"] and rep.gold_label_changed == []
    # Comparison mode: screen claims stay; the no-audio rule can be turned off too.
    ds_ocr = load_dataset(golden, include_ocr=True)
    videos, rep = apply_scope(ds_ocr.videos, ds_ocr.inputs, include_ocr=True, exclude_no_audio=False)
    assert [v.video_id for v in videos] == ["s1", "s2", "s3"] and rep.screen_only_claims == []
    assert len(videos[0].claims) == 2


class Recorder:
    name = "recorder"

    def __init__(self):
        self.seen: list[VideoInput] = []

    def predict(self, video):
        self.seen.append(video)
        return VideoPrediction(video_id=video.video_id, label=MisinfoLabel.MISINFO)

    def versions(self):
        return {}


def _cfg(golden, **inputs):
    return RunConfig(benchmark="t83", dataset={"path": str(golden)}, split="tune",
                     inputs=InputOptions(**inputs), metrics=["accuracy"])


def test_run_records_the_flag_and_scope_and_skips_no_audio(golden, tmp_path):
    sys_ = Recorder()
    rec = run_evaluation(_cfg(golden), sys_, output_dir=tmp_path, code_revision="x")
    assert [v.video_id for v in sys_.seen] == ["s1"]  # no-audio videos are never sent to the system
    assert all(v.fusion.visual_text == "" for v in sys_.seen)
    assert rec.effective_config["inputs"] == {"include_ocr": False, "exclude_no_audio": True}
    assert [x["video_id"] for x in rec.scope["excluded_no_audio"]] == ["s2", "s3"]
    assert rec.scope["screen_only_claims"][0]["claim_ids"] == ["c2"]
    assert rec.n_videos == 1 and rec.metrics["accuracy"] == 1.0
    again = load_run(Path(rec.output_dir))
    assert again.effective_config["inputs"]["include_ocr"] is False and again.scope == rec.scope


def test_run_in_comparison_mode(golden, tmp_path):
    sys_ = Recorder()
    rec = run_evaluation(_cfg(golden, include_ocr=True, exclude_no_audio=False), sys_, output_dir=tmp_path,
                         code_revision="x")
    assert len(sys_.seen) == 3 and sys_.seen[0].fusion.visual_text
    assert rec.effective_config["inputs"] == {"include_ocr": True, "exclude_no_audio": False}
    assert rec.scope["excluded_no_audio"] == [] and rec.scope["screen_only_claims"] == []


def test_flag_and_dataset_must_agree(golden, tmp_path):
    with pytest.raises(ValueError, match="include_ocr"):
        run_evaluation(_cfg(golden), Recorder(), dataset=load_dataset(golden, include_ocr=True), output_dir=tmp_path)


def test_flag_changes_the_config_hash(golden):
    assert _cfg(golden).config_hash() != _cfg(golden, include_ocr=True).config_hash()
    assert RunConfig(benchmark="b", dataset={"path": "p"}).inputs.include_ocr is False


def test_old_run_records_still_load(tmp_path):
    rec = dict(run_id="r", benchmark="b", system="s", split="tune", started_at="", finished_at="", config_hash="h",
               code_revision=None, dataset_name="d", dataset_version="v", dataset_hash="x", n_videos=0, n_errors=0,
               metrics={}, tracked_failures={})
    (tmp_path / "run.json").write_text(json.dumps(rec))
    old = load_run(tmp_path)
    assert old.effective_config == {} and old.scope == {}
