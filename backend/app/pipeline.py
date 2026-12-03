"""Pipeline — extract -> transcribe -> merge (PRD §11.1, FR-TR-5 auto-merge).

Ties the engine modules into one call. `transcribe_fn` is injected (in production it's
`transcribe.transcribe_track`; in tests a synthetic stub) so the whole flow is GPU-independent
to test. Offsets: tracks of one file share that file's base offset (concurrent, UC1); each
sequential file is offset by the cumulative duration of files before it (UC2).
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .extract import ExtractionStopped, extract_ahead, extract_tracks, loudness_profile, span_rms
from .leftovers import owned
from .merge import MergeOptions, merge
from .models import InputSource, MergedOutput
from .silence import NUMBER_REACH, TrackSilence
from .transcribe import chunk_progress

WAITING = "waiting for another run to finish"   # shown while another job has the GPU
WORD_TIMING = "word timing"                     # shown once a track is transcribed, while its words are timed

# transcribe_fn(audio_path) -> WhisperX output dict ({"segments": [...]})
TranscribeFn = Callable[[str], dict]
ProgressCb = Callable[[float, str], None]
IsCancelled = Callable[[], bool]


class _FileCancelled(Exception):
    """Internal: one file in a per-file run was canceled — skip it, keep the rest going."""


@dataclass
class PreparedSource:
    path: str               # real path to the source file on disk
    input: InputSource      # filename, duration, tracks (with selected + speaker), sequence


def _rms_from(profiles: list):
    """merge()'s loudness hook over per-track profiles; None when none were measured."""
    return (lambda i, s, e: span_rms(profiles[i], s, e)) if profiles else None


def _silence_from(silences: list[TrackSilence]):
    """merge()'s safe cut hook over per-track silences (#40)."""
    return lambda i, t, side: silences[i].safe_time(t, side)


def _sound_from(silences: list[TrackSilence]):
    """merge()'s unsafe cut hook over the same silences (#40): is a cut at that edge inside sound."""
    return lambda i, t, side: silences[i].in_sound(t, side)


def _sound_end_from(silences: list[TrackSilence]):
    """merge()'s hook for lines that start or end on a number: where the sound at that edge ends."""
    return lambda i, t, side: silences[i].safe_time(t, side, NUMBER_REACH)


def _bleed_from(sources: list[InputSource]) -> list[list[int]]:
    """merge()'s bleed_from: for each selected track, in the order they're transcribed (by source,
    then track), the outputs of the same file it picks up bleed from. A track not selected has no
    output, so a declaration naming one does nothing."""
    at = {(n, t.track_index): k for k, (n, t) in enumerate(
        (n, t) for n, src in enumerate(sources) for t in src.tracks if t.selected)}
    return [[at[n, j] for j in t.bleed_from if (n, j) in at]
            for n, src in enumerate(sources) for t in src.tracks if t.selected]


def _extract_into(tmpdir: Path, p: "PreparedSource", stop: IsCancelled) -> dict:
    """Extract a source's selected tracks (one ffmpeg pass) into a fresh subdir of `tmpdir`.
    A unique subdir per file keeps prefetched files (which coexist on disk) from colliding on
    the shared `track_<n>.wav` names. `stop()` true ends the extraction at once (ExtractionStopped)."""
    selected = [t for t in p.input.tracks if t.selected]
    dest = Path(tempfile.mkdtemp(prefix="src_", dir=tmpdir))
    return extract_tracks(p.path, [t.track_index for t in selected], dest, stop=stop)


def _close(ahead, finished: threading.Event) -> None:
    """End the prefetch when a pass ends early (a cancel or an error): an extraction still running
    is stopped (`finished` is part of its stop check) and waited for, so no ffmpeg outlives the pass
    and its temp folder can be deleted."""
    finished.set()
    ahead.close()


def _stopped_is_cancel(ahead, report: ProgressCb, fraction: Callable[[], float]):
    """The prefetch's items, where an extraction stopped by a cancel is the cancel: the progress
    checkpoint raises it (a job's JobCancelled, a batch's Cancelled), so the run ends canceled as it
    does at any checkpoint."""
    try:
        yield from ahead
    except ExtractionStopped:
        report(fraction(), "canceled")
        raise


def run_merge_pipeline(
    prepared: list[PreparedSource],
    transcribe_fn: TranscribeFn,
    *,
    options: Optional[MergeOptions] = None,
    progress_cb: Optional[ProgressCb] = None,
    is_cancelled: Optional[IsCancelled] = None,
    cancel_pending: Optional[IsCancelled] = None,
) -> MergedOutput:
    """`cancel_pending`: whether a cancel was asked, without stopping for a pause. An extraction
    (prefetched or not) asks it as it runs and stops at once; the cancel then takes effect at the
    progress checkpoint, as at any other (progress_cb raises the caller's cancel)."""
    prepared = sorted(prepared, key=lambda p: p.input.sequence)
    total = sum(1 for p in prepared for t in p.input.tracks if t.selected) or 1
    # Progress is weighted by audio length × tracks (a track-pass takes ~the file's duration), so
    # the bar tracks real time remaining instead of just counting tracks.
    total_weight = sum(p.input.duration * sum(1 for t in p.input.tracks if t.selected)
                       for p in prepared) or 1.0

    outputs: list[dict] = []
    labels: list[str] = []
    offsets: list[float] = []
    sources: list[InputSource] = []

    def report(frac: float, msg: str) -> None:
        if progress_cb:
            progress_cb(frac, msg)

    # Prefetch: while the GPU transcribes file N, file N+1's audio extracts in the background, so
    # the GPU never waits on ffmpeg/disk between files (the main idle we're removing). Each file's
    # tracks come out in one ffmpeg pass; each temp wav is deleted right after it transcribes.
    base = 0.0
    done = 0
    done_weight = 0.0
    profiles: list = []                        # per-track loudness, for the bleed `preferred` pick
    silences: list[TrackSilence] = []          # per-track silence, for the lines' safe cut times
    detect = (options or MergeOptions()).detect_conflicts
    tmpdir = Path(tempfile.mkdtemp(prefix=owned("wm_pipe_")))
    finished = threading.Event()
    stop = lambda: finished.is_set() or bool(cancel_pending and cancel_pending())
    ahead = _stopped_is_cancel(
        extract_ahead(prepared, lambda src: _extract_into(tmpdir, src, stop), is_cancelled=is_cancelled),
        report, lambda: done_weight / total_weight)
    try:
        if prepared:
            report(0.0, f"Extracting audio · {prepared[0].input.filename}")
        for p, wavs in ahead:
            sources.append(p.input)
            for track in (t for t in p.input.tracks if t.selected):
                n = done + 1
                label = f"Transcribing track {n}/{total} · {track.speaker}"
                report(done_weight / total_weight, label)

                # ponytail: chunks fill 90% of the track's share; word timing (no progress hook) the rest
                def on_chunk(f: float, waiting=False, detected=None, aligning=False, w=p.input.duration,
                             d=done_weight, label=[label]) -> None:
                    if detected:                   # what Auto-detect chose stays on this track's line
                        label[0] += f" · {detected}"
                    now = WAITING if waiting else WORD_TIMING if aligning else f"{int(f * 100)}%"
                    report((d + 0.9 * f * w) / total_weight, f"{label[0]} · {now}")

                with chunk_progress(on_chunk):     # moves the bar while this track transcribes
                    outputs.append(transcribe_fn(str(wavs[track.track_index])))
                if detect:                                         # measure before the wav goes
                    profiles.append(loudness_profile(wavs[track.track_index]))
                silences.append(TrackSilence.from_wav(wavs[track.track_index]))
                wavs[track.track_index].unlink(missing_ok=True)   # free it right away
                labels.append(track.speaker)
                offsets.append(base)
                done += 1
                done_weight += p.input.duration
            base += p.input.duration

        report(0.99, "Merging tracks…")
        return merge(outputs, labels, offsets, options=options, sources=sources,
                     rms_fn=_rms_from(profiles), silence_fn=_silence_from(silences),
                     sound_fn=_sound_from(silences), sound_end_fn=_sound_end_from(silences),
                     bleed_from=_bleed_from(sources))
    finally:
        _close(ahead, finished)
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_per_file_pipeline(
    prepared: list[PreparedSource],
    transcribe_fn: TranscribeFn,
    indices: list[int],
    *,
    options: Optional[MergeOptions] = None,
    is_cancelled: Optional[IsCancelled] = None,
    on_start: Callable[[int, "PreparedSource", float], None],
    on_track: Callable[[int, int, int, str], None],
    on_done: Callable[[int, "PreparedSource", MergedOutput], None],
    on_error: Callable[[int, "PreparedSource", Exception], None],
    on_skip: Callable[[int, "PreparedSource"], None],
    is_file_cancelled: Callable[[int], bool],
    on_wait: Optional[Callable[[int, "PreparedSource"], None]] = None,
    on_chunk: Optional[Callable[..., None]] = None,
    cancel_pending: Optional[IsCancelled] = None,
) -> None:
    """Transcribe the given file positions (one transcript each) with depth-1 prefetch: while one
    file transcribes, the next extracts in the background. Per-file lifecycle is reported through
    callbacks (start / per-track / done / error / skip) so the caller tracks and exports each file.
    A per-file cancel (`is_file_cancelled`) skips just that file; a project/batch cancel
    (`is_cancelled`) stops the whole pass. A file's extraction, prefetched or not, stops at once when
    that file is canceled or `cancel_pending()` (the project/batch cancel, asked without stopping for
    a pause) is true; the file in progress is not disturbed by a later file's cancel. This runs ONE
    pass over `indices`; a single-file restart is just a later call with that file back in `indices`."""
    def cancelled() -> bool:
        return bool(is_cancelled and is_cancelled())

    detect = (options or MergeOptions()).detect_conflicts
    tmpdir = Path(tempfile.mkdtemp(prefix=owned("wm_perfile_")))
    finished = threading.Event()
    extract_secs: dict[int, float] = {}

    def extract_one(it):
        # Time the real read + ffmpeg pass for this file — even when it runs prefetched in the
        # background behind the previous file's GPU work. This is the file's true pre-GPU cost,
        # not the (near-zero) idle wait the consumer sees once the audio is already prepped.
        t0 = time.perf_counter()
        stop = lambda i=it[0]: finished.is_set() or is_file_cancelled(i) or bool(cancel_pending and cancel_pending())
        try:
            wavs = _extract_into(tmpdir, it[1], stop)
        except Exception as exc:     # hand it to the consumer so only this file fails (a stop: is canceled)
            return exc
        extract_secs[it[0]] = time.perf_counter() - t0
        return wavs

    items = [(i, prepared[i]) for i in indices]
    ahead = extract_ahead(items, extract_one, is_cancelled=cancelled,
                          on_wait=(lambda it: on_wait(it[0], it[1])) if on_wait else None)
    try:
        for (i, p), wavs in ahead:
            if cancelled():
                break
            if is_file_cancelled(i):
                on_skip(i, p)
                continue
            if isinstance(wavs, Exception):          # extraction failed — isolate like a transcribe error
                on_error(i, p, wavs)
                continue
            on_start(i, p, extract_secs.get(i, 0.0))
            try:
                selected = [t for t in p.input.tracks if t.selected]
                outputs: list[dict] = []
                labels: list[str] = []
                profiles: list = []
                silences: list[TrackSilence] = []
                completed = True
                for j, track in enumerate(selected):
                    if cancelled():
                        completed = False
                        break
                    if is_file_cancelled(i):         # after: a pause parks above until the file is canceled
                        raise _FileCancelled()
                    on_track(i, j, len(selected), track.speaker)
                    # on_chunk(i, j, tracks, share of this track's chunks done, ...) while it transcribes
                    report_chunk = (lambda f, waiting=False, detected=None, aligning=False, i=i, j=j, n=len(selected):
                                    on_chunk(i, j, n, f, waiting, detected, aligning)) if on_chunk else None
                    with chunk_progress(report_chunk):
                        outputs.append(transcribe_fn(str(wavs[track.track_index])))
                    if detect:
                        profiles.append(loudness_profile(wavs[track.track_index]))
                    silences.append(TrackSilence.from_wav(wavs[track.track_index]))
                    wavs[track.track_index].unlink(missing_ok=True)
                    labels.append(track.speaker)
                if completed:
                    merged = merge(outputs, labels, [0.0] * len(outputs),
                                   options=options, sources=[p.input], rms_fn=_rms_from(profiles),
                                   silence_fn=_silence_from(silences), sound_fn=_sound_from(silences),
                                   sound_end_fn=_sound_end_from(silences),
                                   bleed_from=_bleed_from([p.input]))
                    on_done(i, p, merged)
            except _FileCancelled:
                on_skip(i, p)
            except Exception as exc:                 # per-file isolation — keep the rest going
                if is_file_cancelled(i):             # canceled mid-track, or while it waited for the user's answer
                    on_skip(i, p)
                elif cancelled():                    # e.g. a model download stopped by Cancel
                    raise
                else:
                    on_error(i, p, exc)
    finally:
        _close(ahead, finished)
        shutil.rmtree(tmpdir, ignore_errors=True)
