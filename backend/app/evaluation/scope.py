"""The evaluation scope: what production analyses, and so what an eval scores (§14, T83).

Lead decision 2026-11-29: OCR is not used, and videos with no audio are out of scope.
Two rules follow for every run (``RunConfig.inputs`` records both):

1. **No usable speech -> excluded.** A video whose transcript has no usable speech
   (``app.core.extraction.speech_scope.has_usable_speech``, T82's rule) is left out of the
   scored videos and listed in the run's scope report with ``NO_AUDIO_REASON``.
   Production answers such a video with an explicit out-of-scope result, not an analysis.
2. **Screen-only gold claims -> reported, not scored.** A gold claim with
   ``claim_source == "screen"`` cannot be found from speech alone. It is listed
   separately and dropped from the gold the headline numbers score against. When a video
   loses claims this way, its gold label is re-derived from its remaining claims with the
   §9 rules (``metrics.judge_label``); the labelled and the re-derived labels are both
   reported. A video that keeps all its claims keeps its labelled gold unchanged.

Nothing here reads files: the no-audio rule looks only at inputs the caller has already
built (``Dataset.inputs``), so it never opens a video the caller did not load.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field

from app.core.extraction.speech_scope import NO_AUDIO_REASON, has_usable_speech, speech_word_count
from app.core.schemas.pipeline import MisinfoLabel
from app.evaluation import metrics
from app.evaluation.dataset import GoldVideo, VideoInput

SCREEN = "screen"


class NoAudioExclusion(BaseModel):
    video_id: str
    reason: str = NO_AUDIO_REASON
    speech_words: int
    duration_seconds: Optional[float] = None
    gold_label: str


class ScreenOnlyClaims(BaseModel):
    video_id: str
    claim_ids: list[str]
    claims_left: int
    labelled_gold: str
    scored_gold: str  # re-derived from the remaining claims when any was dropped


class ScopeReport(BaseModel):
    include_ocr: bool
    exclude_no_audio: bool
    excluded_no_audio: list[NoAudioExclusion] = Field(default_factory=list)
    screen_only_claims: list[ScreenOnlyClaims] = Field(default_factory=list)
    n_videos_before: int = 0
    n_videos_scored: int = 0

    @property
    def gold_label_changed(self) -> list[str]:
        return [s.video_id for s in self.screen_only_claims if s.labelled_gold != s.scored_gold]


def segments_of(video: VideoInput) -> list[Any]:
    """The speech segments of an input: the timed segments when there are any, else the
    transcript text as one segment (``inputs.jsonl`` fixtures carry no timings)."""
    segs = (video.fusion.metadata or {}).get("transcript_segments")
    if segs:
        return list(segs)
    return [{"text": video.fusion.transcript}] if video.fusion.transcript else []


def usable_speech(video: VideoInput) -> bool:
    return has_usable_speech(segments_of(video), (video.fusion.metadata or {}).get("duration_seconds"))


def without_screen_claims(video: GoldVideo) -> tuple[GoldVideo, Optional[ScreenOnlyClaims]]:
    """The gold video the headline numbers score: screen-only claims removed and, when any
    was, the label re-derived from the rest (§9)."""
    dropped = [c for c in video.claims if (c.source or "").lower() == SCREEN]
    if not dropped:
        return video, None
    kept = [c for c in video.claims if (c.source or "").lower() != SCREEN]
    pairs = [(c.stance, c.verdict) for c in kept]
    label = metrics.judge_label(pairs)
    scored = video.model_copy(update={
        "claims": kept, "label": MisinfoLabel(label),
        "misinfo_basis": metrics.misinfo_basis(pairs) if label == "MISINFO" else None,
    })
    return scored, ScreenOnlyClaims(
        video_id=video.video_id, claim_ids=[c.claim_id for c in dropped], claims_left=len(kept),
        labelled_gold=video.label.value, scored_gold=label,
    )


def apply_scope(
    videos: Iterable[GoldVideo],
    inputs: dict[str, VideoInput],
    *,
    include_ocr: bool = False,
    exclude_no_audio: bool = True,
) -> tuple[list[GoldVideo], ScopeReport]:
    """The gold videos to score, and the report of what the scope rules changed.

    ``include_ocr`` is the comparison mode with runs before T83: the stored OCR text is in
    the inputs, so screen-only claims stay in the gold as they were labelled. The no-audio
    rule applies either way unless ``exclude_no_audio`` is off.
    """
    videos = list(videos)
    report = ScopeReport(include_ocr=include_ocr, exclude_no_audio=exclude_no_audio, n_videos_before=len(videos))
    out: list[GoldVideo] = []
    for v in videos:
        x = inputs.get(v.video_id)
        if exclude_no_audio and x is not None and not usable_speech(x):
            report.excluded_no_audio.append(NoAudioExclusion(
                video_id=v.video_id, speech_words=speech_word_count(segments_of(x)),
                duration_seconds=(x.fusion.metadata or {}).get("duration_seconds"), gold_label=v.label.value,
            ))
            continue
        if not include_ocr:
            v, screen = without_screen_claims(v)
            if screen:
                report.screen_only_claims.append(screen)
        out.append(v)
    report.n_videos_scored = len(out)
    return out, report
