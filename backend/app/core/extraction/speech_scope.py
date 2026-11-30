"""Is there usable speech? The scope rule for no-audio videos (T82; design §2, §3, §11).

Lead decision 2026-11-29: OCR is not used, and videos with no audio are out of scope. A
video whose transcription yields no usable speech ends as CANNOT_RECOGNIZE with the reason
``out_of_scope:no_audio`` and spends nothing on extraction, retrieval or verification
(``routing.NO_AUDIO_OUT_OF_SCOPE``; the graph's short-circuit is :func:`route_after_fusion`).

This module is the ONE definition of the rule. T83's eval runners import
:func:`has_usable_speech` and :data:`NO_AUDIO_REASON` by name; keep both names and this path.

**The rule.** It reads Whisper's segments only, never on-screen text.

1. Each segment's text is normalised (lower case, punctuation dropped). A segment is
   *non-speech* when nothing is left, when it is only a sound tag (``[Music]``,
   ``(applause)``, ``♪``), or when it is made only of phrases Whisper is known to produce
   on silence or music (``Thank you.``, ``you``, ``Thanks for watching!``, the Amara.org
   subtitle credit, and their common non-English forms), however often repeated.
2. Identical segments are counted once (Whisper loops one line over silence), and a segment
   that is a loop of a few words (``I'm sorry I'm sorry I'm sorry ...``: at least
   ``LOOP_MIN_TOKENS`` words of which at most ``LOOP_MAX_DISTINCT_SHARE`` are distinct)
   counts only its distinct words.
3. The remaining words are counted. Scripts written without spaces (Chinese, Japanese,
   Thai, ...) count characters instead (``_NO_SPACE_SCRIPTS``), so non-English speech is
   never undercounted into "no speech". Language itself is never a criterion.
4. Speech is usable when at least ``MIN_CONTENT_WORDS`` words remain and, only when the
   video's length is known, they come at least ``MIN_WORDS_PER_MINUTE`` per minute.

**Why these numbers (tune split only; evals/reports/T82/README.md,
scripts/t82_speech_scope.py).** On the 55 tune transcripts, every video an annotator
describes as having real speech keeps >= 23 content words and >= 100 words a minute;
the four without speech (v100, v144, v146: no segments; v110: one hallucinated "You" over
music) keep 0. ``MIN_CONTENT_WORDS = 3`` is the shortest a spoken health claim can be
("Vaccines cause autism"); anything shorter is a filler ("Oh, wow") that cannot carry one.
``MIN_WORDS_PER_MINUTE = 3`` sits over 30x below the slowest real speech on tune; it only
catches a long silent video where Whisper produced a few stray words. The rule is set low
on purpose: a real claim marked out of scope is lost, while silence kept in scope only
costs one extraction call and ends as "no checkable claims" as it did before T82.

**What it does not catch.** Song lyrics over music (tune v114 "I know it's getting late",
v160) are words, and text alone cannot tell lyrics from a short spoken sentence without
dropping real short claims, so they stay in scope. Per-segment speaking rate was tried and
dropped: real speech on tune has segments as slow as 0.25 words a second (v05 "It's okay,
it's okay." over 16 s), slower than the hallucinated "You" (0.5).
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, Iterable, Optional

NO_AUDIO_REASON = "out_of_scope:no_audio"
NO_AUDIO_TEXT = "This video has no speech, so it is outside what the monitor analyses."

MIN_CONTENT_WORDS = 3
MIN_WORDS_PER_MINUTE = 3.0
LOOP_MIN_TOKENS = 6
LOOP_MAX_DISTINCT_SHARE = 1 / 3

# Whole-segment phrases Whisper emits on silence, music or noise (compared after ``normalise``). Only a
# segment made of nothing else is dropped: "thank you doctor" is speech.
SILENCE_PHRASES: tuple[str, ...] = (
    # English
    "you", "thank you", "thank you very much", "thank you so much", "thanks", "thanks for watching",
    "thank you for watching", "thanks for watching and see you next time", "please subscribe",
    "subscribe", "like and subscribe", "please like and subscribe", "see you next time",
    "see you in the next video", "bye", "bye bye", "goodbye", "oh", "uh", "um", "hmm", "mm", "ah",
    "okay", "ok", "so", "music", "applause", "laughter", "silence", "the end",
    "subtitles by the amara org community", "transcription by castingwords", "i'm sorry",
    # Spanish, Portuguese, French, German, Italian, Russian, Japanese, Chinese, Korean
    "gracias", "muchas gracias", "gracias por ver", "gracias por ver el video", "subtítulos por la comunidad de amara org",
    "obrigado", "obrigada", "merci", "merci beaucoup", "sous-titres réalisés par la communauté d'amara.org",
    "danke", "vielen dank", "untertitel der amara org community", "grazie", "sottotitoli a cura di qtss",
    "спасибо", "продолжение следует", "субтитры сделал dimatorzok", "редактор субтитров а синецкая корректор а егорова",
    "ご視聴ありがとうございました", "ありがとうございました", "谢谢", "谢谢观看", "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目",
    "감사합니다", "시청해주셔서 감사합니다",
)
# A segment that is only a sound tag: [Music], (applause), *laughs*, ♪ ... ♪
_SOUND_TAG = re.compile(r"^\s*(?:(?:\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫][^♪♫]*[♪♫]?)\s*)+$")
# Characters of scripts written without spaces between words, and about how many make a word.
_NO_SPACE_SCRIPTS: tuple[tuple[str, int], ...] = (
    ("CJK", 2), ("HIRAGANA", 2), ("KATAKANA", 3), ("THAI", 4), ("LAO", 4), ("KHMER", 4), ("MYANMAR", 4),
)


@lru_cache(maxsize=1)
def _phrase_re() -> re.Pattern:
    phrases = sorted({normalise(p) for p in SILENCE_PHRASES}, key=len, reverse=True)
    return re.compile(r"(?:^|\s)(?:" + "|".join(re.escape(p) for p in phrases) + r")(?=\s|$)")



def _text(segment: Any) -> str:
    """A segment's text: a ``TranscriptSegment`` (``.text``), a dict (``["text"]``) or a str."""
    if isinstance(segment, str):
        return segment
    if isinstance(segment, dict):
        return str(segment.get("text") or "")
    return str(getattr(segment, "text", "") or "")


def normalise(text: str) -> str:
    """Lower case, punctuation and symbols to spaces, single spaces. Letters of every
    script and digits are kept."""
    text = unicodedata.normalize("NFKC", text).lower()
    out = "".join(ch if (unicodedata.category(ch)[0] in "LNM" or ch == "'") else " " for ch in text)
    return " ".join(w.strip("'") for w in out.split() if w.strip("'"))


def is_non_speech(text: str) -> bool:
    """True when a segment carries no speech: empty, a sound tag, or only phrases Whisper
    produces on silence (repeats included)."""
    if not text.strip() or _SOUND_TAG.match(text):
        return True
    norm = normalise(text)
    if not norm:
        return True
    rest = norm
    while True:  # strip silence phrases until none is left; repeats ("thank you thank you") go too
        stripped = " ".join(_phrase_re().sub(" ", " " + rest + " ").split())
        if stripped == rest:
            break
        rest = stripped
    return not rest


def _script_weight(word: str) -> Optional[int]:
    for ch in word:
        name = unicodedata.name(ch, "")
        for script, chars_per_word in _NO_SPACE_SCRIPTS:
            if name.startswith(script):
                return chars_per_word
    return None


def word_count(words: Iterable[str]) -> int:
    """Words, with runs of a no-space script counted as characters / chars-per-word."""
    n = 0
    for w in words:
        per = _script_weight(w)
        n += max(1, len(w) // per) if per else 1
    return n


def content_words(transcript_segments: Iterable[Any]) -> int:
    """How many words of real speech the segments hold (steps 1-3 of the rule)."""
    seen: set[str] = set()
    total = 0
    for seg in transcript_segments or []:
        text = _text(seg)
        if is_non_speech(text):
            continue
        norm = normalise(text)
        if norm in seen:  # Whisper repeating one line over silence
            continue
        seen.add(norm)
        tokens = norm.split()
        if len(tokens) >= LOOP_MIN_TOKENS and len(set(tokens)) <= LOOP_MAX_DISTINCT_SHARE * len(tokens):
            tokens = list(dict.fromkeys(tokens))  # a loop of a few words counts each once
        total += word_count(tokens)
    return total


def has_usable_speech(transcript_segments: Optional[Iterable[Any]], duration_seconds: Optional[float] = None) -> bool:
    """True when the transcript holds speech the monitor can analyse.

    ``transcript_segments``: Whisper's segments (``TranscriptSegment``, ``{"text": ...}``
    dicts or strings). ``duration_seconds``: the video's length when known; it adds the
    words-per-minute floor. Reads speech only; on-screen text never decides scope.
    """
    words = content_words(list(transcript_segments or []))
    if words < MIN_CONTENT_WORDS:
        return False
    if duration_seconds is not None and duration_seconds > 0:
        if words / (duration_seconds / 60.0) < MIN_WORDS_PER_MINUTE:
            return False
    return True


# ------------------------------------------------------------------ graph


def out_of_scope_no_audio(state: Any) -> bool:
    """The graph's scope check (switch ``routing.NO_AUDIO_OUT_OF_SCOPE``): on, and the
    run's transcript (``transcript_segments``, present) has no usable speech. Off: always False, so the graph and the judge
    behave exactly as before T82."""
    from app.core.graph import routing as r  # read at call time, so the switch can be flipped

    if not getattr(r, "NO_AUDIO_OUT_OF_SCOPE", False):
        return False
    if "transcript_segments" not in state:
        # Transcription never ran (or a replay of a stored state that did not keep it): the
        # speech is unknown, not absent. The graph's transcribe node always writes the key.
        return False
    return not has_usable_speech(state.get("transcript_segments") or [], state.get("video_duration_seconds"))


def out_of_scope_result(state: Any) -> bool:
    """The judge and validation's form of the check: out of scope and no claims were
    extracted (a run resumed from a checkpoint taken before the switch was turned on keeps
    its claims and is judged as before)."""
    return out_of_scope_no_audio(state) and not state.get("claims")


def route_after_fusion(state: Any) -> str:
    """No usable speech (switch on) -> straight to the judge, skipping extraction, stance,
    retrieval and verification, so no model is called. Otherwise -> claim extraction."""
    from app.core.graph import routing as r

    return r.JUDGE_CLASSIFICATION if out_of_scope_no_audio(state) else r.EXTRACT_CLAIMS
