"""Does a video have usable speech? (design §3, §14; lead decision 2026-11-29).

**Shim: replaced by T82.** T82 owns this rule and is being built in parallel. This minimal
version exists only so T83's evaluation scope can import the rule by its final name
(``has_usable_speech`` and ``NO_AUDIO_REASON``, same module path, same signature). Whichever
of T82 / T83 merges second must reconcile the two: keep T82's rule and delete this text.
Nothing in the product pipeline imports this module; it changes no product behaviour.

Rule (shim): a video has usable speech when its transcript segments hold at least
``MIN_WORDS`` words in total. Words are runs of letters or digits in any script (an inner
apostrophe keeps a word whole). The threshold sits between what the tune split shows for
no speech and for real speech:

- no speech: no segments at all (v100, v144, v146), Whisper's stock output on silence
  ("You", v110: 1 word), a sung line over a text card (v114: 5 words in 6 s);
- real speech: the shortest tune transcripts with speech have 13 words (v160) and 23
  words (v150); every other tune video with a speech or both-source gold claim has
  >= 29 (v110 and v114 carry ``both`` claims but are tagged ``screen_only``: their claims
  are read off the screen, and their "speech" is the 1 and 5 words above).

``duration_seconds`` is accepted for T82's signature and not used by the shim.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

NO_AUDIO_REASON = "out_of_scope:no_audio"
MIN_WORDS = 8

_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*", re.UNICODE)  # "it's" is one word


def _text(segment: Any) -> str:
    if isinstance(segment, str):
        return segment
    if isinstance(segment, dict):
        return str(segment.get("text") or "")
    return str(getattr(segment, "text", "") or "")


def speech_word_count(transcript_segments: Optional[Iterable[Any]]) -> int:
    return sum(len(_WORD.findall(_text(s))) for s in transcript_segments or [])


def has_usable_speech(transcript_segments: Optional[Iterable[Any]], duration_seconds: Optional[float] = None) -> bool:
    """True when the transcript has enough words to analyse (shim; see the module text)."""
    return speech_word_count(transcript_segments) >= MIN_WORDS
