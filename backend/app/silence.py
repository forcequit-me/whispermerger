"""Silence in a track's own audio, and the "safe cut" times of transcript lines (#40).

A line's start and end come from word timing, which tends to put them a little inside the first and
last sound. A cut made there chops the sound. Each line therefore also gets a safe cut start and end:
the start moved back and the end moved forward to the nearest silence in its speaker's own track, by
at most SAFE_REACH. The tight times stay as they are (subtitles want them).

What counts as silence (measured and checked in #40 part 1; `edge_clip_measure.py` uses this same
code). Each track is cut into 10 ms frames and their level taken in dBFS. A frame is quiet when it is
below the track's noise floor (10th percentile of the frames that are not digital silence) plus 6 dB,
or more than 40 dB under the track's loud speech (95th percentile), whichever is higher. Silence is a
run of quiet frames at least 50 ms long. The start and the end of the track count as silence too.

An edge sits inside sound when at least INSIDE of sound lies outside it before the nearest silence (part
1's tolerance: less than that is one 10 ms frame, the frames' own resolution). A line whose safe cut
start or end still sits inside sound (no silence in reach, or the move was stopped by a neighbour) is
marked with the flag `unsafe_cut_start` or `unsafe_cut_end` (merge.add_safe_cuts).

Pure numpy apart from reading the wav; no GPU.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

HOP = 0.01             # frame length, seconds
FLOOR_PCT = 10         # noise floor: this percentile of the frames that aren't digital silence
FLOOR_MARGIN_DB = 6.0  # quiet: under the floor plus this...
RANGE_DB = 40.0        # ...or more than this under the track's loud speech (95th percentile)
DIGITAL_SILENCE_DB = -100.0
MIN_SILENCE = 0.05     # a silence is at least this long
SAFE_REACH = 0.2       # a safe cut time moves at most this far from the line's own time
INSIDE = 0.02          # an edge with at least this much sound outside it sits inside sound
# A line that starts or ends on a number is widened to the silence around it, by at most this much
# (merge.extend_number_edges). Measured (2026-11-29): the word-timing step left 0.55 to 0.98 s of a
# spoken number outside its line in generated files, 0.18 to 1.07 s on a real recording.
NUMBER_REACH = 1.5


def frame_db(x: np.ndarray, sr: int = 16000, hop: float = HOP) -> np.ndarray:
    """Level of each `hop`-second frame of mono samples, in dBFS (digital silence reads -120)."""
    n = int(round(sr * hop))
    m = len(x) // n
    f = np.asarray(x[: m * n], dtype=np.float64).reshape(m, n)
    return 10 * np.log10(np.maximum((f ** 2).mean(axis=1), 1e-12))


def wav_db(path, hop: float = HOP) -> np.ndarray:
    """frame_db of a mono wav, read in blocks so an hour-long track never lands whole in memory."""
    import soundfile as sf
    parts = []
    with sf.SoundFile(str(path)) as f:
        n = int(round(f.samplerate * hop))
        for block in f.blocks(blocksize=n * 6000, dtype="float32", always_2d=False):
            if block.ndim > 1:
                block = block.mean(axis=1)
            parts.append(frame_db(block[: len(block) // n * n], f.samplerate, hop))
    return np.concatenate(parts) if parts else np.zeros(0)


def quiet_threshold(db: np.ndarray) -> tuple[float, float, float]:
    """(threshold, noise floor, loud speech) in dBFS for one track's frame levels."""
    live = db[db > DIGITAL_SILENCE_DB]
    if len(live) == 0:
        return DIGITAL_SILENCE_DB, DIGITAL_SILENCE_DB, DIGITAL_SILENCE_DB
    floor = float(np.percentile(live, FLOOR_PCT))
    loud = float(np.percentile(live, 95))
    return max(floor + FLOOR_MARGIN_DB, loud - RANGE_DB), floor, loud


def silence_mask(quiet: np.ndarray, min_frames: int) -> np.ndarray:
    """True for frames inside a run of at least `min_frames` quiet frames."""
    q = np.asarray(quiet, dtype=bool)
    out = np.zeros(len(q), dtype=bool)
    edges = np.diff(np.concatenate([[0], q.astype(np.int8), [0]]))
    for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        if b - a >= min_frames:
            out[a:b] = True
    return out


class TrackSilence:
    """One track's silences, kept as runs of frames so an hour of track takes a few kilobytes."""

    def __init__(self, sil: np.ndarray, hop: float = HOP):
        sil = np.asarray(sil, dtype=bool)
        edges = np.diff(np.concatenate([[0], sil.astype(np.int8), [0]]))
        self.starts = np.flatnonzero(edges == 1)    # each run of silent frames is [start, end)
        self.ends = np.flatnonzero(edges == -1)
        self.n, self.hop = len(sil), hop

    @classmethod
    def from_db(cls, db: np.ndarray, threshold: float | None = None, hop: float = HOP) -> "TrackSilence":
        thr = quiet_threshold(db)[0] if threshold is None else threshold
        return cls(silence_mask(db < thr, int(round(MIN_SILENCE / hop))), hop)

    @classmethod
    def from_wav(cls, path: str | Path) -> "TrackSilence":
        return cls.from_db(wav_db(path))

    @classmethod
    def from_samples(cls, x: np.ndarray, sr: int = 16000) -> "TrackSilence":
        return cls.from_db(frame_db(x, sr))

    def _prev_silent(self, k: int) -> int:
        """The last silent frame at or before frame k; -1 (the track's start) when there's none."""
        r = int(np.searchsorted(self.starts, k, side="right")) - 1
        if r < 0:
            return -1
        return k if k < self.ends[r] else int(self.ends[r]) - 1

    def _next_silent(self, k: int) -> int:
        """The first silent frame at or after frame k; n (the track's end) when there's none."""
        r = int(np.searchsorted(self.ends, k, side="right"))
        return self.n if r >= len(self.starts) else max(k, int(self.starts[r]))

    def _outward(self, t: float, side: str) -> tuple[int, int]:
        """(k, j): the frame just outside edge `t` (before a start, after an end) and the nearest
        silent frame from there outward. j == k: the edge is in silence."""
        i = int(round(t / self.hop))               # frames < i lie before t
        if side == "start":
            k = min(i - 1, self.n - 1)
            return (k, k) if k < 0 else (k, self._prev_silent(k))
        k = max(0, i)
        return (k, k) if k >= self.n else (k, self._next_silent(k))

    def cut(self, t: float, side: str, within: float) -> float | None:
        """Seconds of sound between edge `t` and the nearest silence outward (before a start, after
        an end); 0 when the edge is in silence; None when there's no silence within `within`."""
        k, j = self._outward(t, side)
        d = abs(k - j) * self.hop
        return None if d > within + 1e-9 else round(d, 4)

    def safe_time(self, t: float, side: str, reach: float = SAFE_REACH) -> float | None:
        """Where a cut at edge `t` lands in silence: the edge itself when it is in silence, else the
        edge of the nearest silence outward (the start of the first sound frame before a start, the
        end of the last one after an end) when it lies within `reach`; None when none does."""
        k, j = self._outward(t, side)
        if j == k:
            return t
        target = (j + 1) * self.hop if side == "start" else j * self.hop
        return target if abs(target - t) <= reach + 1e-9 else None

    def in_sound(self, t: float, side: str) -> bool:
        """Whether a cut at edge `t` lands inside sound: at least INSIDE of sound outside it (before a
        start, after an end) before the nearest silence."""
        return self.cut(t, side, float("inf")) >= INSIDE - 1e-9
