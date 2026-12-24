"""Merge engine — pure Python, the core of WhisperMerger (PRD §8.4).

Takes per-track WhisperX outputs + speaker labels + per-track time offsets and returns a
single merged, conflict-flagged `MergedOutput`. GPU-independent: no model load, fully
testable with synthetic WhisperX JSON.

Conflict hierarchy applied per pair of time-overlapping segments from *different* speakers:
  FR-MG-1  no overlap          -> interleave by start time (the default; nothing flagged)
  FR-MG-4  bleed               -> near-duplicate text in a small window (mic catching the
                                  other stream); flag `bleed_suspected`, prefer the louder
                                  source via an optional RMS hook (`preferred`), or the
                                  declared source when one track says it picks up the
                                  other's voice (`bleed_from`)
  FR-MG-2  backchannel         -> short segment fully inside another ("yeah", "right");
                                  flag `backchannel`, render per `BackchannelRender`
  FR-MG-3  genuine overlap     -> multi-second simultaneous speech; flag `overlap`

Precedence note: bleed is checked before backchannel/overlap because near-duplicate text
masquerades as simultaneous speech and must not be mistaken for it.

Tracks that were given the same speaker name (`voices`) are one voice recorded twice: their lines are
not compared with each other, only with the other tracks'.
"""

from __future__ import annotations

import difflib
import re
import time
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional, Sequence

from . import serverlog
from .models import InputSource, MergedOutput, Segment, TrackLanguage, Word

# Optional hook: given (track index into `outputs`, start, end) return the RMS loudness of that
# track's audio in that window, in the track's own time (offset removed). Used only to pick the
# `preferred` side of a suspected bleed (FR-MG-4). Keyed by track, not speaker, since two tracks
# may share a label.
RmsFn = Callable[[int, float, float], float]

# Optional hook for the safe cut times (#40): given (track index into `outputs`, a line edge in the
# track's own time, "start" or "end") return where a cut there lands in the track's own silence
# (`TrackSilence.safe_time`): the edge itself, the nearest silence outward within reach, or None when
# there is none within reach.
SilenceFn = Callable[[int, float, str], Optional[float]]
# With it, the companion hook: (track index, edge time in the track's own time, side) -> whether a cut
# there lands inside sound (`TrackSilence.in_sound`), for the unsafe cut marks.
SoundFn = Callable[[int, float, str], bool]

# The flags of a line whose safe cut start or end still sits inside sound (#40): no silence within reach,
# or the move to it was stopped by the same speaker's neighbouring line or by another speaker's line.
UNSAFE_CUT = {"start": "unsafe_cut_start", "end": "unsafe_cut_end"}

# Optional hook for lines that start or end on a number (see extend_number_edges): (track index, a line
# edge in the track's own time, "start" or "end") -> where the sound at that edge gives way to silence,
# outward within silence.NUMBER_REACH (the edge itself when it is in silence); None when there is none.
SoundEndFn = Callable[[int, float, str], Optional[float]]

# Said but not spelled with letters at a word's edge are digits and symbols ("$4,000", "10%"); these
# around a word are punctuation (the last line's: Hindi and its neighbours, Arabic and Urdu, Chinese
# and Japanese) or the note Whisper writes for music, not said.
_UNSAID = (".,!?;:\"'()[]{}…¿¡«»“”‘’-–—♪"
           "।॥،؛؟۔。、，．！？：；・（）「」『』【】《》〈〉")


# The letters of scripts written without spaces between words: Thai, Lao, Burmese, Khmer, Japanese and
# Chinese. Their vowel and tone marks are left out: these are part of the letter they stand on.
_UNSPACED = re.compile("[\u0e01-\u0e30\u0e32\u0e33\u0e40-\u0e46\u0e81-\u0eb0\u0eb2\u0eb3\u0ec0-\u0ec6\u0edc-\u0edf"
                       "\u1000-\u102a\u103f\u1780-\u17b3\u3005-\u3007\u3041-\u3096\u30a1-\u30fa\u30fc"
                       "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9d\U00020000-\U0003ffff]")


class BackchannelRender(str, Enum):
    PARENTHETICAL = "parenthetical"  # keep as its own line, text wrapped in ( )
    SEPARATE = "separate"            # keep as its own line, text unchanged
    SKIP = "skip"                    # drop the backchannel entirely


@dataclass
class MergeOptions:
    detect_conflicts: bool = True           # off -> just interleave by time, no conflict flags
    backchannel_max_words: int = 4          # FR-MG-2: "under N words"
    backchannel_render: BackchannelRender = BackchannelRender.PARENTHETICAL  # OQ-2 default
    overlap_min_seconds: float = 2.0        # FR-MG-3: "several seconds"
    bleed_window_seconds: float = 2.0       # FR-MG-4: "small time window"
    bleed_similarity: float = 0.7           # difflib ratio threshold for "similar text"
    bleed_prefer_ratio: float = 1.5         # mark `preferred` only if one side is >= this many times
                                            # louder (RMS); closer than that -> leave it to the user


def _to_segments(output: dict, speaker: str, offset: float) -> list[Segment]:
    """Parse one WhisperX result dict into Segments, applying the time offset.

    Accepts WhisperX align output where each word uses key `word` (falls back to `text`).
    """
    segments: list[Segment] = []
    for raw in output.get("segments", []):
        words = [
            Word(
                word=w.get("word", w.get("text", "")),
                start=float(w["start"]) + offset,
                end=float(w["end"]) + offset,
            )
            for w in raw.get("words", [])
            if w.get("start") is not None and w.get("end") is not None
        ]
        segments.append(
            Segment(
                speaker=speaker,
                start=float(raw["start"]) + offset,
                end=float(raw["end"]) + offset,
                text=raw.get("text", "").strip(),
                words=words,
            )
        )
    return segments


def _word_count(seg: Segment) -> int:
    """The words of a line, from its text where they weren't timed. A script written without spaces
    counts one word per character, as word timing counts Japanese and Chinese."""
    if seg.words:
        return len(seg.words)
    rest, characters = _UNSPACED.subn(" ", seg.text)
    if not characters:
        return len(seg.text.split())
    return characters + sum(any(c.isalnum() for c in w) for w in rest.split())


def _overlap_seconds(a: Segment, b: Segment) -> float:
    return min(a.end, b.end) - max(a.start, b.start)


def _contains(outer: Segment, inner: Segment) -> bool:
    return outer.start <= inner.start and inner.end <= outer.end


def _similar(a: Segment, b: Segment, threshold: float) -> bool:
    # autojunk off: from 200 characters on, difflib otherwise skips every common letter, and finds little
    # in common between two long lines that say the same.
    ratio = difflib.SequenceMatcher(None, a.text.lower(), b.text.lower(), autojunk=False).ratio()
    return ratio >= threshold


def _add_flag(seg: Segment, flag: str) -> None:
    if flag not in seg.flags:
        seg.flags.append(flag)


def _classify_pair(a: Segment, b: Segment, opts: MergeOptions,
                   loudness: Optional[Callable[[Segment, float, float], float]],
                   source: Optional[Segment] = None) -> None:
    """Flag a pair of overlapping, different-speaker segments in place per the hierarchy.
    `source`: a or b, when the other one's track is declared to pick up this one's track as bleed
    (and not the other way round); on a bleed it is then the preferred line, whatever the loudness."""
    # FR-MG-4 bleed: near-duplicate text within a small window.
    if (
        abs(a.start - b.start) <= opts.bleed_window_seconds
        and _similar(a, b, opts.bleed_similarity)
    ):
        _add_flag(a, "bleed_suspected")
        _add_flag(b, "bleed_suspected")
        if source is not None:
            _add_flag(source, "preferred")
        elif loudness is not None:
            # Compare both mics over the same moment: the stretch where the two lines overlap.
            s, e = max(a.start, b.start), min(a.end, b.end)
            ra, rb = loudness(a, s, e), loudness(b, s, e)
            if max(ra, rb) > 0 and max(ra, rb) >= opts.bleed_prefer_ratio * min(ra, rb):
                _add_flag(a if ra >= rb else b, "preferred")
        return

    # FR-MG-2 backchannel: one short segment fully inside the other.
    inner = outer = None
    if _contains(a, b):
        outer, inner = a, b
    elif _contains(b, a):
        outer, inner = b, a
    if inner is not None and _word_count(inner) < opts.backchannel_max_words:
        _add_flag(inner, "backchannel")
        return

    # FR-MG-3 genuine overlap: multi-second simultaneous speech.
    if _overlap_seconds(a, b) >= opts.overlap_min_seconds:
        _add_flag(a, "overlap")
        _add_flag(b, "overlap")


def _apply_backchannel_render(segments: list[Segment], render: BackchannelRender) -> list[Segment]:
    out: list[Segment] = []
    for seg in segments:
        if "backchannel" not in seg.flags:
            out.append(seg)
            continue
        if render is BackchannelRender.SKIP:
            continue
        if render is BackchannelRender.PARENTHETICAL and seg.text:
            seg.text = f"({seg.text})"
        out.append(seg)
    return out


def number_edge(word: str, side: str) -> bool:
    """Whether `word` starts ("start") or ends ("end") on a digit or a symbol, punctuation aside. A
    combining mark (a vowel sign of Hindi, Thai or Arabic) is part of a letter."""
    w = word.strip().strip(_UNSAID)
    c = w[:1] if side == "start" else w[-1:]
    return bool(c) and not c.isalpha() and not unicodedata.category(c).startswith("M")


def extend_number_edges(segments: Sequence[Segment], sound_end: Callable[[Segment, str], Optional[float]]) -> None:
    """Widen, in place, the lines that start or end on a number to the sound around that number.

    The word-timing model knows only letters. It still gives a number such as "$4,000" a time, but
    squeezes it into the first few frames after the word before it, so a line ending on one ends
    about half a second before the speaker finishes saying it, and a cut there chops the number off
    (#40). Such an end moves forward to where the sound after it gives way to silence, a start back
    to where the silence before it ends: `sound_end(line, side)`, at most silence.NUMBER_REACH away,
    None when no silence lies within that. Never past the same speaker's neighbouring line (the
    number is said before that line's first word), and never inward. The number's own word moves with
    the edge, so word times stay inside the line. Numbers inside a line keep their times."""
    own: dict[str, list[Segment]] = {}
    for s in sorted(segments, key=lambda s: (s.start, s.end)):
        own.setdefault(s.speaker, []).append(s)
    for lines in own.values():
        for k, seg in enumerate(lines):
            if not seg.words:
                continue
            if number_edge(seg.words[0].word, "start") and (t := sound_end(seg, "start")) is not None:
                t = max(t, lines[k - 1].end) if k else t
                if t < seg.start:
                    seg.start = seg.words[0].start = t
            if number_edge(seg.words[-1].word, "end") and (t := sound_end(seg, "end")) is not None:
                t = min(t, lines[k + 1].start) if k + 1 < len(lines) else t
                if t > seg.end:
                    seg.end = seg.words[-1].end = t


def add_safe_cuts(segments: Sequence[Segment], safe_fn: Callable[[Segment, str], Optional[float]],
                  in_sound: Optional[Callable[[Segment, str, float], bool]] = None,
                  voice_of: Optional[dict[str, str]] = None) -> None:
    """Give every line its safe cut start and end (#40), in place. `safe_fn(line, "start" | "end")`
    is where a cut at that edge lands in the line's own track's silence (None: no silence in reach).

    An edge moves out to that silence only when the move stays clear of every neighbour: it never
    passes the middle of the gap to the same speaker's previous (or next) line, so two lines of one
    speaker never get overlapping safe cut times (they may meet in the middle); and the stretch it
    adds never overlaps another speaker's line, since a cut there would land in that speaker's sound
    (a line flagged as bleed is the same voice on another microphone, so it doesn't count; nor does a
    line of a speaker with the same voice in `voice_of`, speaker -> voice). Otherwise, and when there's no silence in reach, the safe cut time is the line's own time.

    A line whose safe cut time stayed on its own time inside sound gets the flag UNSAFE_CUT[side]: a cut
    there chops a sound. `in_sound(line, side, t)` says whether a cut at t, that edge's safe cut time as
    stored (rounded to 1 ms), lands inside sound (at least silence.INSIDE of sound outside it); without
    it, any edge safe_fn doesn't report as in silence is."""
    def mid(a: float, b: float) -> float:
        return (a + b) / 2

    # Other speakers' lines, sorted by start, with the latest end so far: "does any of them overlap
    # (a, b)" is then a binary search.
    others = [s for s in segments if "bleed_suspected" not in s.flags]
    voice = lambda spk: (voice_of or {}).get(spk, spk)
    reach_of = {}
    for spk in {s.speaker for s in segments}:
        spans = sorted((s.start, s.end) for s in others if voice(s.speaker) != voice(spk))
        ends, latest = [], float("-inf")
        for _, e in spans:
            latest = max(latest, e)
            ends.append(latest)
        reach_of[spk] = ([a for a, _ in spans], ends)

    def clear(spk: str, a: float, b: float) -> bool:
        starts, ends = reach_of[spk]
        k = bisect_left(starts, b)               # the other lines that start before b
        return k == 0 or ends[k - 1] <= a

    own: dict[str, list[Segment]] = {}
    for s in sorted(segments, key=lambda s: (s.start, s.end)):
        own.setdefault(s.speaker, []).append(s)
    def unsafe(seg: Segment, side: str, found: Optional[float]) -> bool:
        """The edge stays on its own time: whether that is inside sound."""
        if in_sound is not None:
            return in_sound(seg, side, seg.safe_start if side == "start" else seg.safe_end)
        return found is None or abs(found - (seg.start if side == "start" else seg.end)) > 1e-6

    for spk, lines in own.items():
        for k, seg in enumerate(lines):
            lo = mid(lines[k - 1].end, seg.start) if k else float("-inf")
            hi = mid(seg.end, lines[k + 1].start) if k + 1 < len(lines) else float("inf")
            fa, fb = safe_fn(seg, "start"), safe_fn(seg, "end")
            a, b = fa, fb
            if a is None or a >= seg.start or a < lo - 1e-9 or not clear(spk, a, seg.start):
                a = seg.start
            if b is None or b <= seg.end or b > hi + 1e-9 or not clear(spk, seg.end, b):
                b = seg.end
            seg.safe_start, seg.safe_end = round(a, 3), round(b, 3)
            seg.flags = [f for f in seg.flags if f not in UNSAFE_CUT.values()]
            if a == seg.start and unsafe(seg, "start", fa):
                seg.flags.append(UNSAFE_CUT["start"])
            if b == seg.end and unsafe(seg, "end", fb):
                seg.flags.append(UNSAFE_CUT["end"])


def merge(
    outputs: Sequence[dict],
    labels: Sequence[str],
    offsets: Optional[Sequence[float]] = None,
    *,
    options: Optional[MergeOptions] = None,
    sources: Optional[Sequence[InputSource]] = None,
    rms_fn: Optional[RmsFn] = None,
    silence_fn: Optional[SilenceFn] = None,
    sound_fn: Optional[SoundFn] = None,
    sound_end_fn: Optional[SoundEndFn] = None,
    bleed_from: Optional[Sequence[Sequence[int]]] = None,
    voices: Optional[Sequence[Optional[str]]] = None,
) -> MergedOutput:
    """Merge per-track WhisperX outputs into one conflict-flagged transcript.

    outputs  : WhisperX result dicts (each with a "segments" list), one per track.
    labels   : speaker name per output (same length as `outputs`).
    offsets  : absolute start offset (s) per output. None -> all zero (concurrent
               multi-track, UC1). For sequential files (UC2) pass cumulative durations so
               each file lands after the previous on the merged timeline.
    options  : conflict thresholds + backchannel render preference.
    sources  : optional InputSource list embedded in the result's `sources`.
    rms_fn   : optional loudness hook (track index, local start, local end) -> RMS, used only to
               pick the `preferred` side of a bleed.
    silence_fn: optional hook (track index, local edge time, "start" | "end") -> where a cut there
               lands in that track's silence; with it every line gets its safe cut times
               (add_safe_cuts). Without it they stay unset.
    sound_fn : with silence_fn, optional hook (track index, local edge time, "start" | "end") ->
               whether a cut there lands inside sound, for the unsafe cut flags (add_safe_cuts).
    sound_end_fn: optional hook (track index, local edge time, "start" | "end") -> where the sound at
               that edge gives way to silence, within silence.NUMBER_REACH; with it, lines that start
               or end on a number are widened to cover it (extend_number_edges), before anything else
               looks at their times.
    bleed_from: optional, per output, the outputs (indices) whose voices that track's microphone is
               declared to pick up as bleed. On a pair flagged bleed_suspected where one line's track
               declares the other's and not the reverse, the other (the source) is preferred and
               rms_fn isn't consulted; declared both ways, or not at all, loudness decides as usual.
    voices   : optional, per output, the voice it shares with other outputs (the same microphone
               recorded twice), None for one of its own. Outputs of one voice are not compared with
               each other: no flags between them (a bleed_from between them does nothing), and they
               don't hold back each other's safe cut times.
    """
    started = time.perf_counter()
    if len(outputs) != len(labels):
        raise ValueError("outputs and labels must be the same length")
    opts = options or MergeOptions()
    offs = list(offsets) if offsets is not None else [0.0] * len(outputs)
    if len(offs) != len(outputs):
        raise ValueError("offsets must match outputs length")
    if bleed_from is not None and len(bleed_from) != len(outputs):
        raise ValueError("bleed_from must match outputs length")
    if voices is not None and len(voices) != len(outputs):
        raise ValueError("voices must match outputs length")
    voice_of = {label: v for label, v in zip(labels, voices or []) if v is not None}

    # Parse + offset every track, tagging each segment with its source index so we never
    # compare two segments from the same track against each other.
    tagged: list[tuple[int, Segment]] = []
    for i, (out, label, off) in enumerate(zip(outputs, labels, offs)):
        for seg in _to_segments(out, label, off):
            tagged.append((i, seg))

    # rms_fn speaks in (track index, track-local time); segments carry merged-timeline time.
    track_of = {id(seg): i for i, seg in tagged}
    if sound_end_fn is not None:
        def sound_end(seg: Segment, side: str) -> Optional[float]:
            i = track_of[id(seg)]
            t = sound_end_fn(i, (seg.start if side == "start" else seg.end) - offs[i], side)
            return None if t is None else t + offs[i]
        extend_number_edges([seg for _, seg in tagged], sound_end)
    loudness = None
    if rms_fn is not None:
        loudness = lambda seg, s, e: rms_fn(track_of[id(seg)], s - offs[track_of[id(seg)]],
                                            e - offs[track_of[id(seg)]])

    # Pairwise conflict detection across tracks of different voices only.
    if opts.detect_conflicts:
        for x in range(len(tagged)):
            ix, a = tagged[x]
            for y in range(x + 1, len(tagged)):
                iy, b = tagged[y]
                if ix == iy or (voices and voices[ix] is not None and voices[ix] == voices[iy]):
                    continue
                if _overlap_seconds(a, b) > 0:
                    picks_b = bool(bleed_from) and iy in bleed_from[ix]    # a's mic hears b's track
                    picks_a = bool(bleed_from) and ix in bleed_from[iy]
                    source = (b if picks_b else a) if picks_a != picks_b else None
                    _classify_pair(a, b, opts, loudness, source)

    segments = [seg for _, seg in tagged]
    segments = _apply_backchannel_render(segments, opts.backchannel_render)
    # FR-MG-1: interleave by start time (stable on end for deterministic ties).
    segments.sort(key=lambda s: (s.start, s.end))
    if silence_fn is not None:
        def safe_fn(seg: Segment, side: str) -> Optional[float]:
            i = track_of[id(seg)]
            t = silence_fn(i, (seg.start if side == "start" else seg.end) - offs[i], side)
            return None if t is None else t + offs[i]

        def in_sound(seg: Segment, side: str, t: float) -> bool:
            i = track_of[id(seg)]
            return sound_fn(i, t - offs[i], side)
        add_safe_cuts(segments, safe_fn, in_sound if sound_fn is not None else None, voice_of)

    serverlog.log("merge", f"{len(outputs)} track(s) into {len(segments)} line(s) in "
                           f"{time.perf_counter() - started:.2f} s")
    return MergedOutput(
        version="1.0",
        sources=list(sources) if sources is not None else [],
        segments=segments,
        languages=[TrackLanguage(speaker=label, language=o["language"],
                                 confidence=o.get("language_probability"),
                                 word_timing=o.get("word_timing", True), model=o.get("model"),
                                 heard=o.get("heard"), heard_confidence=o.get("heard_confidence"))
                   for o, label in zip(outputs, labels) if o.get("language")],
    )
