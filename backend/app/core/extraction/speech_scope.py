"""Does a video have usable speech? (design §3, §14; lead decision 2026-11-29).

**Shim: replaced by T82.** T82 owns this rule (PR #173, branch ``auto/T82``, not merged when
T83 was finished). This file copies the rule part of T82's ``speech_scope.py`` at commit
e17694e unchanged (same names, same signature, same numbers), so T83's eval scope uses
exactly the rule production will use. It leaves out T82's graph helpers and wording.
Nothing in the product pipeline imports this module; it changes no product behaviour.
**Whichever of T82 / T83 merges second must reconcile it: take T82's file as it is.**

T82's rule in short: Whisper's segments only, never on-screen text; segments that are only
sound tags or phrases Whisper produces on silence ("you", "thank you", ...) are dropped,
repeated segments count once, loops count their distinct words; speech is usable with at
least ``MIN_CONTENT_WORDS`` content words and, when the length is known, at least
``MIN_WORDS_PER_MINUTE`` of them a minute. See T82's module text for the reasoning.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any, Iterable, Optional

NO_AUDIO_REASON = "out_of_scope:no_audio"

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
