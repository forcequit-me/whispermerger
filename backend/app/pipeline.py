"""Pipeline — extract -> transcribe -> merge (PRD §11.1, FR-TR-5 auto-merge).

Ties the engine modules into one call. `transcribe_fn` is injected (in production it's
`transcribe.transcribe_track`; in tests a synthetic stub) so the whole flow is GPU-independent
to test. Offsets: tracks of one file share that file's base offset (concurrent, UC1); each
sequential file is offset by the cumulative duration of files before it (UC2).
"""

from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import modelstore, serverlog
from .extract import ExtractionStopped, extract_ahead, extract_tracks, loudness_profile, no_track, span_rms
from .leftovers import make_dir, new_dir
from .merge import MergeOptions, merge
from .models import InputSource, MergedOutput
from .silence import NUMBER_REACH, TrackSilence
from .transcribe import chunk_progress, first_pass, first_pass_results

WAITING = "waiting for another run to finish"   # shown while another job has the GPU
WORD_TIMING = "word timing"                     # shown once a track is transcribed, while its words are timed
FIRST_PASS = "punctuation (large-v3)"           # shown while a track's first pass runs (see _first_pass)
# A first pass covers files until it has this much track audio (duration × tracks), about 230 MB of
# extracted audio waiting on disk for the usual pass; then that group's usual pass runs.
FIRST_PASS_GROUP_S = 2 * 3600

# transcribe_fn(audio_path) -> WhisperX output dict ({"segments": [...]})
TranscribeFn = Callable[[str], dict]
ProgressCb = Callable[..., None]           # (fraction, message, step_end): see jobs.Job.step_end
MERGE_AT = 0.99                             # where the merge starts on the bar; it ends at 1
IsCancelled = Callable[[], bool]


class _FileCancelled(Exception):
    """Internal: one file in a per-file run was canceled — skip it, keep the rest going."""


@dataclass
class PreparedSource:
    path: str               # real path to the source file on disk
    input: InputSource      # filename, duration, tracks (with selected + speaker), sequence
    # The tracks (by track_index) that were given the same name, so they are one voice, and that name
    # (speaker_names); their speaker here has the track number on it. The merge doesn't compare them.
    same_voice: dict[int, str] = field(default_factory=dict)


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


def _voices(prepared: list[PreparedSource]) -> list[Optional[str]]:
    """merge()'s voices: for each selected track, in the order they're transcribed, the name it shares
    with another track of its file; None for a track with a name of its own."""
    return [p.same_voice.get(t.track_index) for p in prepared for t in p.input.tracks if t.selected]


def _extract_into(tmpdir: Path, p: "PreparedSource", stop: IsCancelled) -> dict:
    """Extract a source's selected tracks (one ffmpeg pass) into a fresh subdir of `tmpdir`.
    A unique subdir per file keeps prefetched files (which coexist on disk) from colliding on
    the shared `track_<n>.wav` names. `stop()` true ends the extraction at once (ExtractionStopped)."""
    selected = [t for t in p.input.tracks if t.selected]
    if not selected:                     # a file with a transcript of its own (a joined one is left out before)
        raise RuntimeError(no_track([p.input.filename]))
    dest = new_dir(tmpdir, "src_")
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


def _first_pass(ahead, source_of: Callable, run_track: Callable, stop: IsCancelled,
                item_done: Callable = lambda item: None):
    """The prefetched items, after a first pass over each group of them when Portugal runs add
    large-v3's punctuation to CAMOES (see transcribe.first_pass_results): for each item, in order,
    `run_track(item, j, n, track, wav)` runs track j of its n selected tracks inside first_pass();
    False skips the item's other tracks. The items and their extracted audio wait until their group
    has FIRST_PASS_GROUP_S of track audio, or the items end; then the group is yielded, for the usual
    pass. `item_done(item)` follows each item's first pass. `stop()` true (a cancel; a pause parks in
    it) ends the first pass: the rest pass straight through. Without the punctuation pass, items pass
    straight through."""
    try:
        if not modelstore.punctuation_pass():
            yield from ahead
            return
        group, size = [], 0.0
        for item, wavs in ahead:
            group.append((item, wavs))
            selected = [t for t in source_of(item).input.tracks if t.selected]
            if not isinstance(wavs, Exception):
                for j, t in enumerate(selected):
                    if stop():
                        item_done(item)
                        yield from group
                        yield from ahead
                        return
                    if not run_track(item, j, len(selected), t, str(wavs[t.track_index])):
                        break
            item_done(item)
            size += source_of(item).input.duration * len(selected)
            if size >= FIRST_PASS_GROUP_S:
                yield from group
                group, size = [], 0.0
        yield from group
    finally:
        ahead.close()                    # a pass ended early: stop the extraction behind it (see _close)


@first_pass_results()                  # the first pass's results live as long as the run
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
    progress checkpoint, as at any other (progress_cb raises the caller's cancel).
    A file with no ticked track is left out: nothing of it is extracted, and its length still counts
    in the joined timeline. With no ticked track in any file, the run fails and says so (no_track)."""
    prepared = sorted(prepared, key=lambda p: p.input.sequence)
    used = [p for p in prepared if any(t.selected for t in p.input.tracks)]
    if prepared and not used:
        raise RuntimeError(no_track([p.input.filename for p in prepared]))
    starts: dict[int, float] = {}              # where each file starts in the joined timeline, by id()
    base = 0.0
    for p in prepared:
        starts[id(p)] = base
        base += p.input.duration
    total = sum(1 for p in prepared for t in p.input.tracks if t.selected) or 1
    # Progress is weighted by audio length × tracks (a track-pass takes ~the file's duration), so
    # the bar tracks real time remaining instead of just counting tracks.
    total_weight = sum(p.input.duration * sum(1 for t in p.input.tracks if t.selected)
                       for p in prepared) or 1.0

    outputs: list[dict] = []
    labels: list[str] = []
    offsets: list[float] = []
    sources = [p.input for p in prepared]

    def report(frac: float, msg: str, step_end: Optional[float] = None) -> None:
        """`step_end`: where the step under way ends (the bar glides up to it between reports);
        None: the step goes on. Steps end no later than MERGE_AT, where the merge starts."""
        if progress_cb:
            progress_cb(frac, msg, None if step_end is None else min(step_end, MERGE_AT))

    # Prefetch: while the GPU transcribes file N, file N+1's audio extracts in the background, so
    # the GPU never waits on ffmpeg/disk between files (the main idle we're removing). Each file's
    # tracks come out in one ffmpeg pass; each temp wav is deleted right after it transcribes.
    done = 0
    done_weight = 0.0
    profiles: list = []                        # per-track loudness, for the bleed `preferred` pick
    silences: list[TrackSilence] = []          # per-track silence, for the lines' safe cut times
    detect = (options or MergeOptions()).detect_conflicts
    tmpdir = make_dir("wm_pipe_")
    finished = threading.Event()
    stop = lambda: finished.is_set() or bool(cancel_pending and cancel_pending())
    # With a first pass (see _first_pass), each track's weight is shared: half for its first pass,
    # half for the usual one.
    share = 0.5 if modelstore.punctuation_pass() else 1.0
    first_done = 0
    several = len({t.speaker for p in used for t in p.input.tracks if t.selected}) > 1
    named = lambda speaker: speaker if several else None

    def first_track(p: PreparedSource, j: int, n: int, track, wav: str) -> bool:
        nonlocal first_done, done_weight
        label = f"{FIRST_PASS.capitalize()} · track {first_done + 1}/{total} · {track.speaker}"
        w, d = (1 - share) * p.input.duration, done_weight
        report(d / total_weight, label, (d + w) / total_weight)

        def on_chunk(f: float, waiting=False, detected=None, aligning=False) -> None:
            # Waiting for another run is a step of its own: the bar holds.
            frac = (d + f * w) / total_weight
            report(frac, f"{label} · {WAITING if waiting else f'{int(f * 100)}%'}",
                   frac if waiting else (d + w) / total_weight)

        try:
            with chunk_progress(on_chunk), first_pass():
                transcribe_fn(wav)
        except Exception as exc:                 # a cancel ends the run; a failure is left to the usual pass
            if cancel_pending and cancel_pending():
                raise
            serverlog.log("first pass", f"{p.input.filename}: {serverlog.error_text(exc)}; its usual pass runs that track instead",
                          "warning", exc=exc, console="out")
            return False
        finally:
            first_done += 1
            done_weight += w
        return True

    ahead = _stopped_is_cancel(
        _first_pass(extract_ahead(used, lambda src: _extract_into(tmpdir, src, stop), is_cancelled=is_cancelled),
                    lambda src: src, first_track, lambda: bool(is_cancelled and is_cancelled())),
        report, lambda: done_weight / total_weight)
    try:
        if used:
            # The extraction and the model's loading have no share of the bar: they are the start of
            # the first step, the first track's first pass or its transcription.
            report(0.0, f"Extracting audio · {used[0].input.filename}",
                   (1 - share if share < 1 else 0.9) * used[0].input.duration / total_weight)
        for p, wavs in ahead:
            for track in (t for t in p.input.tracks if t.selected):
                n = done + 1
                label = f"Transcribing track {n}/{total} · {track.speaker}"
                w = share * p.input.duration
                report(done_weight / total_weight, label, (done_weight + 0.9 * w) / total_weight)

                # ponytail: chunks fill 90% of the track's share; word timing (no progress hook) the rest.
                # Steps: the transcription (to 90%), word timing (to the end); a wait for another run holds.
                def on_chunk(f: float, waiting=False, detected=None, aligning=False, w=w,
                             d=done_weight, label=[label]) -> None:
                    if detected:                   # what Auto-detect chose stays on this track's line
                        label[0] += f" · {detected}"
                    now = WAITING if waiting else WORD_TIMING if aligning else f"{int(f * 100)}%"
                    frac = (d + 0.9 * f * w) / total_weight
                    report(frac, f"{label[0]} · {now}",
                           frac if waiting else (d + (1.0 if aligning else 0.9) * w) / total_weight)

                with chunk_progress(on_chunk, named(track.speaker)):   # moves the bar while this track transcribes
                    outputs.append(transcribe_fn(str(wavs[track.track_index])))
                if detect:                                         # measure before the wav goes
                    profiles.append(loudness_profile(wavs[track.track_index]))
                silences.append(TrackSilence.from_wav(wavs[track.track_index]))
                wavs[track.track_index].unlink(missing_ok=True)   # free it right away
                labels.append(track.speaker)
                offsets.append(starts[id(p)])
                done += 1
                done_weight += share * p.input.duration

        if progress_cb:
            progress_cb(MERGE_AT, "Merging tracks…", 1.0)
        return merge(outputs, labels, offsets, options=options, sources=sources,
                     rms_fn=_rms_from(profiles), silence_fn=_silence_from(silences),
                     sound_fn=_sound_from(silences), sound_end_fn=_sound_end_from(silences),
                     bleed_from=_bleed_from(sources), voices=_voices(prepared))
    finally:
        _close(ahead, finished)
        shutil.rmtree(tmpdir, ignore_errors=True)


@first_pass_results()                  # the first pass's results live as long as the run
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
    on_first_pass: Optional[Callable[..., None]] = None,
) -> None:
    """Transcribe the given file positions (one transcript each) with depth-1 prefetch: while one
    file transcribes, the next extracts in the background. Per-file lifecycle is reported through
    callbacks (start / per-track / done / error / skip) so the caller tracks and exports each file.
    A per-file cancel (`is_file_cancelled`) skips just that file; a project/batch cancel
    (`is_cancelled`) stops the whole pass. A file's extraction, prefetched or not, stops at once when
    that file is canceled or `cancel_pending()` (the project/batch cancel, asked without stopping for
    a pause) is true; the file in progress is not disturbed by a later file's cancel. This runs ONE
    pass over `indices`; a single-file restart is just a later call with that file back in `indices`.
    With a first pass (see _first_pass), `on_first_pass(i, j, tracks, share of track j done, waiting)`
    reports it, and once more with j == tracks when the file's first pass has ended; the file then
    waits for its usual pass, which on_start begins as before. A failed first pass is left to the
    usual pass, which runs that track the usual way."""
    def cancelled() -> bool:
        return bool(is_cancelled and is_cancelled())

    detect = (options or MergeOptions()).detect_conflicts
    tmpdir = make_dir("wm_perfile_")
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

    def first_track(item, j: int, n: int, track, wav: str) -> bool:
        i, p = item
        if is_file_cancelled(i):
            return False
        report = (lambda f, waiting=False, detected=None, aligning=False:
                  on_first_pass(i, j, n, f, waiting)) if on_first_pass else None
        try:
            if report:
                report(0.0)
            with chunk_progress(report), first_pass():
                transcribe_fn(wav)
        except Exception as exc:
            if is_file_cancelled(i):
                return False
            if cancelled():
                raise
            serverlog.log("first pass", f"{p.input.filename}: {serverlog.error_text(exc)}; its usual pass runs that track instead",
                          "warning", exc=exc, console="out")
            return False
        return True

    def first_done(item) -> None:
        i, p = item
        if on_first_pass:
            n = sum(1 for t in p.input.tracks if t.selected)
            on_first_pass(i, n, n, 1.0, False)

    items = [(i, prepared[i]) for i in indices]
    ahead = _first_pass(extract_ahead(items, extract_one, is_cancelled=cancelled,
                                      on_wait=(lambda it: on_wait(it[0], it[1])) if on_wait else None),
                        lambda it: it[1], first_track, cancelled, first_done)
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
                    with chunk_progress(report_chunk, track.speaker if len({t.speaker for t in selected}) > 1 else None):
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
                                   bleed_from=_bleed_from([p.input]), voices=_voices([p]))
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
