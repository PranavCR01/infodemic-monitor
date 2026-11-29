# T82: no-audio videos get an explicit out-of-scope result

Lead decision 2026-11-29: OCR is not used, and videos with no audio are out of scope.
Build-only: no model call, no PubMed call, $0. Tune split only; the test split, `eval/T76`
and `data/*` branches were not read.

## What it does

With `routing.NO_AUDIO_OUT_OF_SCOPE` on (default **off**), a video whose transcript has no
usable speech goes from `fuse_modalities` straight to the judge. Claim extraction, stance,
retrieval, verification, the critic and the judge's explanation model are all skipped, so no
model is called. The result:

| Field | Value |
|---|---|
| label | `CANNOT_RECOGNIZE` (no new label value, no migration) |
| `decision_rule` | `out_of_scope:no_audio` (fits `results.decision_rule`, String(64)) |
| explanation | "This video has no speech, so it is outside what the monitor analyses." |
| claims, evidence, review flags | none |
| review | not sent (nothing the monitor analyses is left to check; see below) |

The rule reads Whisper's segments only. On-screen text is never consulted, even when OCR
produced a claim card (tested).

## The rule (`app.core.extraction.speech_scope.has_usable_speech`)

1. A segment is non-speech when it is empty, only a sound tag (`[Music]`, `(applause)`, `♪`),
   or made only of phrases Whisper produces on silence (`You`, `Thank you.`, `Thanks for
   watching!`, the Amara.org credit, and common non-English forms), however often repeated.
2. Identical segments count once. A loop (at least 6 words, at most a third of them
   distinct) counts its distinct words only.
3. Words are counted. Scripts written without spaces (Chinese, Japanese, Thai, ...) are
   counted by characters, so non-English speech is never undercounted. Language is not a
   criterion.
4. Usable means **at least 3 content words** and, only when the video's length is known, **at
   least 3 content words a minute**.

Production does not pass the video's length to the graph today (`video_duration_seconds` is
unset), so in production only the 3-word floor applies. On tune the result is the same with
or without the length.

## Evidence (tune split, 55 videos; `speech_scope.json`)

`python scripts/t82_speech_scope.py` (from `backend/`) writes `speech_scope.json`.

**Out of scope: 4 of 55.**

| Video | Whisper output | Annotator notes |
|---|---|---|
| v100 | no segments | "Five seconds with no speech: a news card" (screen-only claims) |
| v110 | one segment, "You" (2 s) | "no speech (whisper returned one 'You' over music)" |
| v144 | no segments | "A silent gym meme" |
| v146 | no segments | "No speech; the only on-screen text is fragments" |

**None with real speech is caught.** Among the 51 kept videos, the ones with real speech
have at least 23 content words (v150, a Spanish skit) and at least 100.9 content words a
minute (v122). The 3-word floor is the shortest a spoken claim can be ("Vaccines cause
autism"). The 3-a-minute floor sits more than 30 times below the slowest real speech.

**Kept in scope on purpose (known misses):** v114 (5 words, song lyrics "I know it's getting
late") and v160 (13 words, a song lyric). From text alone, lyrics look like a short spoken
sentence, so a rule strict enough to catch them would drop real short claims. Keeping silence
in scope costs one extraction call and ends as "no checkable claims", as it did before T82.
Dropping a real claim would lose it.

**Segments treated as non-speech in kept videos** (they do not change scope): v05 "Oh, thank
you.", "Okay."; v16 "Thanks for watching."; v24 "Okay, bye."; v58 "You" (trailing
hallucination); v68 "Oh."; v152 "You". None of them is a claim.

**Tried and dropped: per-segment speaking rate.** Real speech on tune has segments as slow
as 0.25 words a second (v05 "It's okay, it's okay." over 16 s). That is slower than the
hallucinated "You" (0.5 words a second), so the rate cannot separate them.

## Byte-identical (`fingerprint_*.json`)

`scripts/t82_off_fingerprint.py` runs T79's harness unchanged, plus the stub-node graph on
every tune transcript. T79's harness covers T75's mocked full-graph runs with every model
request, state, classification, persistence and result API; the judge replays on T66 states
and on golden tune claims; the routing hashes; validation on the T78 tune states; and the v5
verifier. Each run was compared with `origin/langgraph-build` (`fingerprint_base.json`):

- **Switch off** (`fingerprint_off.json`): identical to the base in every fingerprint.
- **Switch on** (`fingerprint_on.json`): identical to the base everywhere except the 4 tune
  videos without speech (`tune_graph.no_speech_*`). The 51 videos with speech
  (`tune_graph.speech_sha`), the judge replays and the full-graph runs are unchanged.

A state that has no `transcript_segments` key (a stored replay state, or a run whose
transcription never ran) counts as unknown speech, not as no speech, so it is judged as
before.

## Ship decision (for the lead)

Behind a switch, default off: CLAUDE.md rule 1, with rollback by turning it off. Recommended
**on**: it carries out the lead's 2026-11-29 decision and only changes silent videos. To turn
it on, set `NO_AUDIO_OUT_OF_SCOPE = True` in `backend/app/core/graph/routing.py` (one line).
It is not in `LABEL_POLICIES`.

**Not sent to review.** A person could only confirm that the video is silent. If the lead
wants these videos reviewed (for example, to catch on-screen misinformation the monitor no
longer reads), add `NO_AUDIO_REASON` to the out-of-scope result's `review_flags` in
`judge.out_of_scope_classification`. The reason already has wording and a group
("Outside what the monitor analyses") in the backend and frontend.
