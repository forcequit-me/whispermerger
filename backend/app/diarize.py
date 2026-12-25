"""v2 single-track manual diarization — headless engine (PRD §11.4, Phase A).

For recordings with no stems (one mixed track, multiple speakers). The user labels speech
regions per speaker (in the UI, Phase B); here we:
  1. detect_speech()      — VAD over the track → candidate speech regions (seed the UI)
  2. transcribe_regions() — per speaker, stitch only their regions into one audio, transcribe,
     then remap word timestamps back onto the ORIGINAL timeline, and merge speakers.

The remap is the crux: a speaker's regions are concatenated, so a word at time t in the
concatenated audio must be mapped back to where that slice actually sits in the source.
GPU-independent except the injected transcribe_fn; fully testable with a stub.
"""

from __future__ import annotations

import re
import threading
from bisect import bisect_left, bisect_right
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .leftovers import make_dir
from .merge import MergeOptions, merge
from .models import MergedOutput
from .pipeline import WAITING
from .silence import NUMBER_REACH, TrackSilence
from .transcribe import chunk_progress

Region = tuple[float, float]            # (start, end) seconds on the original timeline
TranscribeFn = Callable[[str], dict]    # wav path -> WhisperX output dict

SR = 16000  # tracks are extracted to mono/16k
# Padding silero-VAD adds to each side of a region. Its own 30 ms left the quiet start of a word
# outside 40% of the regions on a real recording; 100 ms left 7% (#40). Where two regions are closer
# than twice this, the library splits the gap between them, so they meet but never overlap.
SPEECH_PAD_MS = 100
# Label Track's "keep a sentence together across a pause": a line may run over a gap between two of its
# speaker's regions shorter than this, when no other region (another speaker's or an unassigned one)
# lies in it. The speech detector leaves a breath out of its regions; a longer gap is a new line.
PAUSE_BRIDGE = 1.0


# --- VAD -------------------------------------------------------------------------------

_vad_model = None
# silero-VAD keeps internal state between chunks, so one model must never run on two threads at
# once. The server runs each request on its own thread, and switching tracks in Label Track fires a
# new detection while the last is still running: sharing the model then corrupted memory and the
# server quit with no error (#25). One detection at a time.
_vad_lock = threading.Lock()


def speech_spans(wav) -> list[Region]:
    """Run silero-VAD over mono/16k samples (a tensor) and return speech regions (seconds)."""
    global _vad_model
    from silero_vad import get_speech_timestamps, load_silero_vad
    with _vad_lock:
        if _vad_model is None:
            _vad_model = load_silero_vad()
        spans = get_speech_timestamps(wav, _vad_model, sampling_rate=SR, return_seconds=True,
                                      speech_pad_ms=SPEECH_PAD_MS)
    return [(float(s["start"]), float(s["end"])) for s in spans]


def detect_speech(wav_path: str | Path) -> list[Region]:
    """Run silero-VAD over a mono/16k wav and return speech regions (seconds)."""
    from silero_vad import read_audio
    return speech_spans(read_audio(str(wav_path), sampling_rate=SR))


# --- timeline remapping (pure, GPU-independent) ----------------------------------------

def _union(regions: list[Region]) -> list[Region]:
    """A speaker's regions in order, those that overlap joined into one (Region pad can make them):
    the stretch they share would otherwise be transcribed twice."""
    out: list[list[float]] = []
    for start, end in sorted(regions):
        if out and start < out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(s, e) for s, e in out]


def _concat_regions(audio: np.ndarray, regions: list[Region], sr: int = SR):
    """Concatenate a speaker's region slices. Returns (concat_audio, mapping) where mapping
    is a list of (concat_start, orig_start, duration) — one piece per region, in order."""
    pieces, mapping, cursor = [], [], 0.0
    for start, end in _union(regions):
        i0, i1 = max(0, int(round(start * sr))), min(len(audio), int(round(end * sr)))
        if i1 <= i0:
            continue
        pieces.append(audio[i0:i1])
        dur = (i1 - i0) / sr
        mapping.append((cursor, i0 / sr, dur))
        cursor += dur
    concat = np.concatenate(pieces) if pieces else np.zeros(0, dtype=audio.dtype)
    return concat, mapping


def _map_time(t: float, mapping: list[tuple[float, float, float]]) -> float:
    """Map a time in the concatenated audio back to the original timeline. Each piece owns
    the half-open span [concat_start, concat_start+dur), so a time exactly on a seam belongs
    to the later piece (where the next word actually starts)."""
    for concat_start, orig_start, dur in mapping:
        if t < concat_start + dur:
            return orig_start + max(0.0, t - concat_start)
    if mapping:  # at/past the end -> clamp to the last region's end
        concat_start, orig_start, dur = mapping[-1]
        return orig_start + dur
    return t


def _piece_of(start: float, end: float, mapping: list[tuple[float, float, float]], starts: list[float]) -> int:
    """The piece of the joined audio that holds most of [start, end] (the earlier one on a tie).
    `starts`: each piece's concat_start, for the search."""
    first = max(0, bisect_right(starts, start) - 1)
    last = max(first, bisect_left(starts, end))
    ks = range(first, min(last, len(mapping) - 1) + 1)
    return max(ks, key=lambda k: (min(end, mapping[k][0] + mapping[k][2]) - max(start, mapping[k][0]), -k))


def _gap_between(a: int, b: int, mapping: list[tuple[float, float, float]], bridged: frozenset = frozenset()) -> bool:
    """Whether the original timeline has a stretch outside the speaker's regions between pieces a < b,
    other than the pauses in `bridged` (a piece's index: the gap before that piece may be spanned)."""
    return any(mapping[k][1] - (mapping[k - 1][1] + mapping[k - 1][2]) > 1e-6 and k not in bridged
               for k in range(a + 1, b + 1))


def _bridged_pauses(mapping: list[tuple[float, float, float]], others: list[Region]) -> frozenset:
    """The pieces whose gap before them a line may span: shorter than PAUSE_BRIDGE, with no region of
    `others` (the other speakers' and the unassigned ones) anywhere in it."""
    out = set()
    for k in range(1, len(mapping)):
        a, b = mapping[k - 1][1] + mapping[k - 1][2], mapping[k][1]
        if 1e-6 < b - a < PAUSE_BRIDGE - 1e-6 and not any(s < b - 1e-6 and e > a + 1e-6 for s, e in others):
            out.add(k)
    return frozenset(out)


def _split_text(text: str, runs: list[list[dict]]) -> list[str]:
    """`text` cut where each run of words after the first begins, so nothing is lost or doubled."""
    cuts, pos = [], 0
    for k, run in enumerate(runs):
        for i, w in enumerate(run):
            found = text.find(w.get("word", "").strip(), pos)
            if found < 0:                                   # not found as written: words joined instead
                return [" ".join(x.get("word", "") for x in r) for r in runs]
            if i == 0 and k:
                cuts.append(found)
            pos = found + len(w.get("word", "").strip())
    bounds = [0] + cuts + [len(text)]
    return [text[a:b].strip() for a, b in zip(bounds, bounds[1:])]


def _remap_output(wx: dict, mapping: list[tuple[float, float, float]], bridged: frozenset = frozenset()) -> dict:
    """Remap a WhisperX output (on concat timeline) onto the original timeline. Segment
    bounds are recomputed from remapped words so region seams don't distort them.

    The joined audio has no pauses at its seams, and two faults of the word timing showed there
    (Label Track's same-speaker lines overlapped, 2026-11-29). Its last letter of a line can end up to
    one frame (20 ms) after the end of the stretch Whisper heard, so where two of those stretches meet
    a line ran 20 ms into the next one; and a word or a line the timing ran across a seam was mapped
    across the whole stretch between the two regions (up to minutes), over the next line too when the
    seam fell in those 20 ms. So: a line never ends after the next one starts; each word lies in the
    one region that holds most of it; and a line whose words lie in regions with a stretch between
    them is split there, into one line per stretch of regions (its text cut between the words).
    A line without word times can't be split and keeps its own times. `bridged`: the short pauses
    (see _bridged_pauses) a line is not split at."""
    segs = wx.get("segments", [])
    starts = [c for c, _, _ in mapping]
    out_segments = []
    for n, seg in enumerate(segs):
        limit = float(segs[n + 1]["start"]) if n + 1 < len(segs) else float("inf")
        runs: list[list[dict]] = []                         # words, one run per stretch of regions
        last = None
        for w in seg.get("words", []):
            if w.get("start") is None or w.get("end") is None:
                if runs:
                    runs[-1].append(w)                      # untimed: its text stays with its neighbour
                continue
            start = float(w["start"])
            end = max(start, min(float(w["end"]), limit))
            k = _piece_of(start, end, mapping, starts)
            c, o, d = mapping[k]
            word = {**w, "start": o + min(max(start, c), c + d) - c, "end": o + min(max(end, c), c + d) - c}
            if last is None or _gap_between(last, k, mapping, bridged):
                runs.append([])
            runs[-1].append(word)
            last = k
        if not runs:
            out_segments.append({"start": _map_time(float(seg.get("start", 0.0)), mapping),
                                 "end": _map_time(float(seg.get("end", 0.0)), mapping),
                                 "text": seg.get("text", ""), "words": []})
            continue
        texts = [seg.get("text", "")] if len(runs) == 1 else _split_text(seg.get("text", ""), runs)
        for run, text in zip(runs, texts):
            words = [w for w in run if w.get("start") is not None and w.get("end") is not None]
            out_segments.append({"start": min(x["start"] for x in words), "end": max(x["end"] for x in words),
                                 "text": text, "words": words})
    # the language (and how sure Auto-detect was, or which other one was heard), the model that wrote
    # the text and the mark of a run without word timing ride along into the merged result
    return {**{k: wx[k] for k in ("language", "language_probability", "model", "heard", "heard_confidence",
                                  "word_timing") if k in wx},
            "segments": out_segments}


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip() or "spk"


# --- per-speaker transcription ---------------------------------------------------------

def transcribe_regions(
    track_wav: str | Path,
    speaker_regions: dict[str, list[Region]],
    transcribe_fn: TranscribeFn,
    *,
    options: Optional[MergeOptions] = None,
    progress: Optional[Callable[..., None]] = None,
    bridge_pauses: bool = False,
    unassigned: Optional[list[Region]] = None,
) -> MergedOutput:
    """Transcribe each speaker on only their labeled regions, remap onto the original
    timeline, and merge. `track_wav` is the single track extracted to mono/16k.
    `bridge_pauses`: a line is kept whole across a gap between its speaker's regions shorter than
    PAUSE_BRIDGE when no other speaker's region and none of `unassigned` (regions on the track left
    without a speaker) lies in it; off, a line is split at every gap.
    `progress(frac, msg, step_end)` fires before each speaker, weighted by labeled seconds, with
    step_end where that speaker's share ends (a wait for another run: frac, the bar holds); it is also the
    job's pause/cancel checkpoint, so a pause takes effect between speakers, and both at once while a
    speaker waits for another run to finish with the GPU."""
    import soundfile as sf

    audio, sr = sf.read(str(track_wav), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    outputs: list[dict] = []
    labels: list[str] = []
    secs = {spk: sum(e - s for s, e in regs) for spk, regs in speaker_regions.items()}
    total, done = sum(secs.values()) or 1.0, 0.0
    tmpdir = make_dir("wm_diar_")
    try:
        for k, (speaker, regions) in enumerate(speaker_regions.items(), 1):
            line = f"transcribing {speaker} ({k}/{len(speaker_regions)})"
            end = (done + secs[speaker]) / total
            if progress:
                progress(done / total, line, end)

            # The wait for the GPU says so, and is a checkpoint (pause and cancel at once); Auto-detect's
            # choice and the model writing the text (a model beside Whisper, or the one used in its
            # place) join the line and stay. The speaker's own chunks aren't reported; a
            # cancel is looked for at each all the same (transcribe._stop_if_canceled).
            def on_chunk(f, waiting=False, detected=None, aligning=False, frac=done / total, line=[line],
                         end=end) -> None:
                if detected:
                    line[0] += f" · {detected}"
                if progress and (waiting or detected or not f):
                    progress(frac, f"{line[0]} · {WAITING}" if waiting else line[0], frac if waiting else end)
            done += secs[speaker]
            concat, mapping = _concat_regions(audio, regions, sr)
            if len(concat) == 0:
                continue
            clip = tmpdir / f"{_safe(speaker)}.wav"
            sf.write(str(clip), concat, sr, subtype="PCM_16")
            with chunk_progress(on_chunk, speaker if len(speaker_regions) > 1 else None):
                wx = transcribe_fn(str(clip))
            others = [r for spk, regs in speaker_regions.items() if spk != speaker for r in regs]
            bridged = _bridged_pauses(mapping, others + list(unassigned or [])) if bridge_pauses else frozenset()
            outputs.append(_remap_output(wx, mapping, bridged))
            labels.append(speaker)
    finally:
        for p in tmpdir.glob("*"):
            p.unlink(missing_ok=True)
        tmpdir.rmdir()

    # Every speaker's lines sit on the one track, so its silence gives them all their safe cut times.
    silence = TrackSilence.from_samples(audio, sr)
    regions_of = [_union(speaker_regions[spk]) for spk in labels]

    def sound_end(i: int, t: float, side: str) -> Optional[float]:
        """Where the sound at a line's edge ends (a line on a number), kept inside the line's region."""
        x = silence.safe_time(t, side, NUMBER_REACH)
        # the region the edge lies in (a start at a seam is the later region's, an end the earlier's)
        inside = [(s, e) for s, e in regions_of[i] if s - 1e-3 <= t <= e + 1e-3]
        if x is None or not inside:
            return None
        s, e = inside[-1] if side == "start" else inside[0]
        return min(max(x, s), e)

    merged = merge(outputs, labels, [0.0] * len(outputs), options=options,
                   silence_fn=lambda i, t, side: silence.safe_time(t, side),
                   sound_fn=lambda i, t, side: silence.in_sound(t, side), sound_end_fn=sound_end)
    # Where two speakers' labeled regions overlap, the user marked deliberate talk-over (e.g. a
    # duplicated region), so both copies transcribe the same audio — that's overlap, not bleed.
    # ponytail: O(regions²) pairwise scan; fine for hand-labeled counts, sweep-line if it ever isn't.
    spans = list(speaker_regions.items())
    shared = [(max(a0, b0), min(a1, b1))
              for x, (_, ra) in enumerate(spans) for _, rb in spans[x + 1:]
              for a0, a1 in ra for b0, b1 in rb if min(a1, b1) > max(a0, b0)]
    for seg in merged.segments:
        if "bleed_suspected" in seg.flags and any(seg.start < e and seg.end > s for s, e in shared):
            seg.flags = [f for f in seg.flags if f != "bleed_suspected"]
            if "overlap" not in seg.flags:
                seg.flags.append("overlap")
    return merged
