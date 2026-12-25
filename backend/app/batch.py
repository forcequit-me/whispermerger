"""Batch orchestration — the "transcription studio" (Method 2).

A batch is a sequential queue of projects. Each project is an ordered list of source files
that merge into one transcript (Method 1, via `run_merge_pipeline`), then auto-export all
formats to its own subfolder. Single GPU, so projects run one at a time; a failing project
is recorded and the queue continues. Caching makes a re-run skip already-transcribed audio.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from . import modelstore, serverlog
from .export import ExportOptions, export_all, export_times, without_fillers
from .merge import MergeOptions
from .models import MergedOutput
from .outfolder import check_folder
from .pipeline import FIRST_PASS, WAITING, WORD_TIMING, PreparedSource, run_merge_pipeline, run_per_file_pipeline
from .jobs import WAITING_ANSWER, canceled_message, fmt_duration
from .language_check import sentence
from .transcribe import asking, cache_tally, cancel_asked, card_warnings, hearing, holding_gpu_turn, reused_since

TranscribeFn = Callable[[str], dict]


class Status(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELED = "canceled"


class Cancelled(Exception):
    """Raised inside the pipeline (via the progress callback) when a cancel is requested."""


def _live_elapsed(started_at: float, finished_at: float,
                  paused_total: float, pause_started: float) -> float:
    """Wall time between start and finish (or now), minus time spent paused. Every timed row uses
    this so a paused run reports real working time, not clock time (the GPU sits idle while paused)."""
    if not started_at:
        return 0.0
    end = finished_at or time.time()
    ongoing = (time.time() - pause_started) if pause_started else 0.0
    return max(0.0, end - started_at - paused_total - ongoing)


@dataclass
class ProjectInput:
    name: str
    prepared: list[PreparedSource]
    per_file: bool = False                       # one transcript per source file (vs merge/sequence)
    formats: Optional[list[str]] = None          # which exports to write; None = all four
    options: Optional[MergeOptions] = None       # this project's merge settings; None = the batch's
    export: Optional[ExportOptions] = None       # this project's subtitle/export settings; None = defaults
    transcribe_fn: Optional[TranscribeFn] = None  # this project's own (e.g. without word timing); None = the batch's


@dataclass
class FileStatus:
    """One source file inside a per-file project — its own queue row, status and controls."""
    name: str
    status: Status = Status.QUEUED
    progress: float = 0.0
    step_end: float = 0.0                        # where its step ends while it runs (see jobs.Job.step_end)
    message: str = ""
    weight: float = 0.0                          # audio seconds × selected tracks (progress weight)
    track: int = 0                               # 1-based index of the track currently transcribing
    tracks: int = 0                              # total selected tracks in this file
    transcribed: int = 0                         # tracks finished (and cached) in this run
    extract_seconds: float = 0.0                 # real read + ffmpeg time (incl. when prefetched behind GPU)
    output_dir: Optional[str] = None
    error: Optional[str] = None
    started_at: float = 0.0
    finished_at: float = 0.0
    cancel_requested: bool = False
    paused_total: float = 0.0                     # total wall time spent paused (excluded from elapsed)
    pause_started: float = 0.0                    # start of the current pause, 0 when running
    # The finished transcript, kept so the app can open it in the editor (#34), and its source
    # for playback. ponytail: held in memory until the server restarts; fine for typical batches,
    # read it back from the written JSON if a huge library ever strains RAM.
    result: Optional[MergedOutput] = field(default=None, repr=False)
    source_path: Optional[str] = None
    heard: list[dict] = field(default_factory=list, repr=False)   # what transcribe.hearing reported in this run

    @property
    def language_warning(self) -> Optional[str]:
        return _language_warning(self)

    @property
    def elapsed(self) -> float:
        return _live_elapsed(self.started_at, self.finished_at, self.paused_total, self.pause_started)


@dataclass
class ProjectStatus:
    name: str
    status: Status = Status.QUEUED
    progress: float = 0.0
    step_end: float = 0.0                        # where its step ends while it runs (see jobs.Job.step_end)
    message: str = ""
    weight: float = 0.0                          # total audio seconds × tracks (for batch weighting)
    sources: int = 0                             # how many source files it has (see _used)
    duration: float = 0.0                        # their total length, each counted once (not per track)
    tracks: int = 0                              # selected tracks over all its files
    transcribed: int = 0                         # tracks finished (and cached) in this run, joined projects
    transcribed_share: float = 0.0               # their share of the bar, by length
    output_dir: Optional[str] = None
    error: Optional[str] = None
    started_at: float = 0.0
    finished_at: float = 0.0
    cancel_requested: bool = False               # cancel just this project (queue continues)
    paused_total: float = 0.0                     # total wall time spent paused (excluded from elapsed)
    pause_started: float = 0.0                    # start of the current pause, 0 when running
    files: list[FileStatus] = field(default_factory=list)   # per-file rows (per-file projects only)
    result: Optional[MergedOutput] = field(default=None, repr=False)   # merged project's transcript
    source_path: Optional[str] = None            # its source, when it has exactly one (playback)
    heard: list[dict] = field(default_factory=list, repr=False)   # as FileStatus.heard; joined projects only

    @property
    def language_warning(self) -> Optional[str]:
        return _language_warning(self)

    @property
    def elapsed(self) -> float:
        return _live_elapsed(self.started_at, self.finished_at, self.paused_total, self.pause_started)


@dataclass
class BatchStatus:
    id: str
    status: Status = Status.QUEUED
    projects: list[ProjectStatus] = field(default_factory=list)
    started_at: float = 0.0
    finished_at: float = 0.0
    cancelled: bool = False
    paused: bool = False                          # pause requested (queue halts at next boundary)
    gpu_freed: bool = False                       # the GPU has actually been released (worker parked)
    paused_total: float = 0.0                     # total wall time spent paused (excluded from elapsed)
    pause_started: float = 0.0                    # start of the current pause, 0 when running
    on_pause: Optional[Callable[[], None]] = field(default=None, repr=False)  # frees the GPU on park
    # Runs once when a run of the batch ends (not between its files), before it reads ended: frees the
    # card for another program (routes.api.release_after_run). An error in it never fails the batch.
    on_end: Optional[Callable[["BatchStatus"], None]] = field(default=None, repr=False)
    gpu_warning: Optional[str] = None             # other programs hold so much of the card that this run is squeezed
    gpu_blocked: Optional[bool] = None            # as jobs.Job.gpu_blocked
    gpu_released_at_end: bool = False             # the run unloaded its models when it ended, for those programs
    # Project indices requested for re-run while the worker is busy — the worker drains these
    # when it frees up (one GPU, so re-runs queue instead of starting a competing thread).
    rerun_pending: list[int] = field(default_factory=list)
    question: Optional[dict] = None               # what the batch is waiting for the user to answer
    answers: dict = field(default_factory=dict, repr=False)   # (row, detected language) -> (choice, language)
    _asked: Optional[tuple] = field(default=None, repr=False)   # the pending question's key in `answers`
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _wake: threading.Event = field(default_factory=threading.Event, repr=False)  # unblocks a paused worker

    @property
    def progress(self) -> float:
        """Overall fraction, weighted by each project's audio length × tracks so a long project
        moves the bar more than a short one. Falls back to a plain average if weights are absent."""
        if not self.projects:
            return 0.0
        total = sum(p.weight for p in self.projects)
        if total > 0:
            return sum(p.progress * p.weight for p in self.projects) / total
        return sum(p.progress for p in self.projects) / len(self.projects)

    @property
    def step_end(self) -> float:
        """Where the overall bar's current step ends: the running project's step end, weighted as in
        `progress`."""
        return _weighted_end(self.projects, self.progress)

    @property
    def elapsed(self) -> float:
        return _live_elapsed(self.started_at, self.finished_at, self.paused_total, self.pause_started)


def _language_warning(row) -> Optional[str]:
    """A row's wrong-language warning, as a job's (see jobs.Job.language_warning)."""
    return row.result.language_warning() if row.status is Status.DONE and row.result else sentence(row.heard)


def _weighted_end(rows: list, progress: float) -> float:
    """A parent row's step end: its progress, plus each running child's room to its own step end,
    weighted by length like the progress (a plain average when no row has a length). Rounded to 6
    places: recomputed from weighted figures on every poll, it would otherwise differ in its last
    digits while the step stays the same."""
    if not rows:
        return progress
    total = sum(r.weight for r in rows)
    room = [max(0.0, r.step_end - r.progress) if r.status is Status.RUNNING else 0.0 for r in rows]
    if total > 0:
        return round(min(1.0, progress + sum(x * r.weight for x, r in zip(room, rows)) / total), 6)
    return round(min(1.0, progress + sum(room) / len(rows)), 6)


def _safe_name(name: str) -> str:
    """Filesystem-safe folder/file base name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().strip(".")
    return cleaned or "project"


NAME_ROOM = 255                # the longest name a file or folder can have
# Names Windows keeps for devices, alone or before a dot ("AUX", "aux.part 1"): what is written there is lost
_DEVICE = re.compile(r"^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$)(?=\s*(\.|$))", re.I)


def _cut(name: str, room: int) -> str:
    """The start of `name` that fits in `room` characters, counted as Windows does (UTF-16)."""
    raw = name.encode("utf-16-le", "surrogatepass")
    return name if len(raw) <= 2 * room else raw[:2 * room].decode("utf-16-le", "ignore")


def _folder_name(name: str) -> str:
    """A project's folder: its safe name without the dots and spaces at its end (Windows drops them
    from a folder it makes, and then finds nothing under the full name), no device's name ("AUX_"), and
    cut where it is too long."""
    return _DEVICE.sub(r"\1_", _cut(_safe_name(name), NAME_ROOM - 1).rstrip(" .")) or "project"


def transcript_basename(base: str, when: Optional[float] = None, n: int = 1) -> str:
    """Self-describing export name: `<base> Transcript (M-D-YYYY h-mm AMPM)`, e.g.
    `Project 1 Transcript (6-19-2026 2-02 AM)`. Dash (not colon) in the time so it's a legal
    Windows filename. `when` defaults to now — pass it once per file so all formats share a stamp.
    `n`: from 2 on, `<base>_n Transcript (...)`. A base too long for a file name is cut to fit."""
    t = time.localtime(when)
    h = t.tm_hour % 12 or 12
    ap = "AM" if t.tm_hour < 12 else "PM"
    mark = "" if n == 1 else f"_{n}"
    end = f"{mark} Transcript ({t.tm_mon}-{t.tm_mday}-{t.tm_year} {h}-{t.tm_min:02d} {ap})"
    name = _DEVICE.sub(r"\1_", _safe_name(base + mark).removesuffix(mark) + end)
    return _cut(name.removesuffix(end), NAME_ROOM - len(f"{end}.json")) + end


_naming = threading.Lock()     # a transcript's name is chosen and its files written in one step (_write_new)


def _write_new(merged: MergedOutput, folder: Path, base: str, opts: ExportOptions,
               formats: Optional[list[str]], n: int = 1) -> int:
    """Write a transcript under a name no other transcript has, in any format: `base`, or `base`_2, _3, ...
    where that is taken this minute (by a file or project of the same name, of any batch). `n`: the
    number to start from. Returns the number used."""
    with _naming:
        when = time.time()
        while True:
            name = transcript_basename(base, when, n)
            if not any((folder / f"{name}.{ext}").exists() for ext in ("srt", "txt", "csv", "json")):
                break
            n += 1
        export_all(merged, folder, name, opts, formats=formats)
    return n


def check_output_folder(folder: Path, name: str = "") -> None:
    """check_folder, while no other batch is writing a transcript (it may be into the same folder)."""
    with _naming:
        check_folder(folder, name)


def _selected_count(prep: PreparedSource) -> int:
    return sum(1 for t in prep.input.tracks if t.selected)


def _source_weight(prep: PreparedSource) -> float:
    """Rough work estimate for one file: audio length × its selected track count (each track is a
    separate transcription pass of about the file's duration)."""
    return prep.input.duration * max(_selected_count(prep), 1)


def _used(project: ProjectInput) -> list[PreparedSource]:
    """The files a project's figures count: all of them, but in a joined project not those left out for
    having no ticked track (run_merge_pipeline). With none ticked in any file the project fails, as all its files."""
    return ([] if project.per_file else [p for p in project.prepared if _selected_count(p)]) or project.prepared


def _project_weight(project: ProjectInput) -> float:
    return sum(_source_weight(p) for p in _used(project))


def _file_statuses(project: ProjectInput) -> list[FileStatus]:
    """A per-file project shows one row per source file; merge projects have no per-file rows."""
    if not project.per_file:
        return []
    return [FileStatus(name=p.input.filename, weight=_source_weight(p)) for p in project.prepared]


def _project_output_parent(project: ProjectInput, output_mode: str, output_folder: Optional[str]) -> Path:
    if output_mode == "folder":
        if not output_folder:
            raise ValueError("output_folder required when output_mode='folder'")
        return Path(output_folder)
    # "source": alongside the project's first source file
    return Path(project.prepared[0].path).parent


IsCancelled = Callable[[], bool]


def _open_timed(batch: "BatchStatus"):
    """The batch plus whatever project/file is mid-run — the timers that should freeze while paused.
    Nothing else is running (one GPU, one worker), so this is the full set of open clocks."""
    yield batch
    for p in batch.projects:
        if p.started_at and not p.finished_at:
            yield p
        for f in p.files:
            if f.started_at and not f.finished_at:
                yield f


def _park(batch: "BatchStatus", waiting: Callable[[], bool]) -> None:
    """Block the worker here while `waiting()`: GPU freed, open clocks frozen. A batch cancel ends
    the wait too (a project or file cancel is part of `waiting`, see _gate and _asker)."""
    if batch.on_pause:
        batch.on_pause()                         # free the GPU (runs on the worker thread)
    batch.gpu_freed = True
    now = time.time()
    for obj in _open_timed(batch):
        obj.pause_started = now
    while waiting() and not batch.cancelled:
        batch._wake.wait()
        batch._wake.clear()
    now = time.time()
    for obj in _open_timed(batch):               # bank the paused gap so elapsed excludes it
        if obj.pause_started:
            obj.paused_total += now - obj.pause_started
            obj.pause_started = 0.0
    batch.gpu_freed = False


def _gate(batch: "BatchStatus") -> bool:
    """Cooperative checkpoint, called wherever a cancel would be checked. While paused it frees the
    GPU, freezes the open clocks, and blocks here until resume or cancel. Returns True if the run
    should stop (a cancel is pending). Zero cost when not paused. Inside the GPU turn (a track
    part-way through) it never parks: the pause lands at the next checkpoint after the track.
    A cancel of the project or file mid-run also skips the park, or ends it: that item stops at
    once (the caller checks its own flag next) and the batch parks again before anything else."""
    if batch.paused and not batch.cancelled and not holding_gpu_turn():
        # The row mid-run (a file, or a joined project) says so meanwhile, as the batch does, and
        # gets its line back on resume (as _asker does for a question).
        running = [p for p in batch.projects if p.status is Status.RUNNING]
        rows = [r for p in running for r in ([f for f in p.files if f.status is Status.RUNNING] if p.files else [p])]
        if any(r.cancel_requested for r in (*running, *rows)):
            return batch.cancelled
        before = [(r, r.message) for r in rows]
        for r in rows:
            r.message = "paused"
        for p in running:
            _recalc_project(p)
        _park(batch, lambda: batch.paused and not any(r.cancel_requested for r in (*running, *rows)))
        for r, message in before:
            r.message = message
        for p in running:
            _recalc_project(p)
    return batch.cancelled


def _running_row(ps: "ProjectStatus"):
    """The row a run in this project is about: the file in progress, or the joined project itself."""
    return next((f for f in ps.files if f.status is Status.RUNNING), ps)


def _asker(batch: "BatchStatus", ps: "ProjectStatus") -> Callable[[dict], tuple]:
    """How a run in this project asks the user something (see transcribe.asking): the question
    shows on the batch and on the row it is about, and the worker waits as if paused until it is
    answered, or the batch, the project or that file is canceled. Later tracks of the same file
    (or merged project) with the same detected language reuse the answer."""
    def ask(question: dict) -> tuple:
        row = _running_row(ps)
        key = (id(row), question["language"])
        if key not in batch.answers:
            before = row.message
            row.message = f"{WAITING_ANSWER}: {question['text']}"
            _recalc_project(ps)
            batch.question, batch._asked = {**question, "item": row.name}, key
            _park(batch, lambda: key not in batch.answers
                  and not (ps.cancel_requested or row.cancel_requested))
            batch.question = batch._asked = None
            row.message = before
            if key not in batch.answers:         # canceled while waiting
                raise Cancelled()
        return batch.answers[key]
    return ask


def _forget_answers(batch: "BatchStatus", rows: list) -> None:
    """Rows that are run again ask their questions again."""
    gone = {id(r) for r in rows}
    for key in [k for k in list(batch.answers) if k[0] in gone]:
        batch.answers.pop(key, None)


def _guard(cb, is_cancelled: IsCancelled):
    """Wrap a progress callback so every stage boundary is a cooperative cancel checkpoint."""
    def wrapped(frac: float, msg: str, step_end: Optional[float] = None) -> None:
        if is_cancelled():
            raise Cancelled()
        cb(frac, msg, step_end)
    return wrapped


def _notes(merged: MergedOutput) -> str:
    """" · English 97%" for a done line, when Auto-detect chose the language or word timing was skipped, and
    how many of a joined project's files were left out."""
    return "".join(f" · {note}" for note in (merged.language_note(), merged.left_out_note()) if note)


def _download_reporter(ps: ProjectStatus, is_cancelled: IsCancelled) -> Callable[[str], None]:
    """Progress line for a model download mid-run: shown on the project and its running file rows.
    The cancel check (which also parks on pause) is what lets Cancel stop the download."""
    def report(msg: str) -> None:
        if is_cancelled():
            raise Cancelled()
        ps.message = msg
        ps.step_end = ps.progress                # a download has no share of the bar: it holds
        for fs in ps.files:
            if fs.status is Status.RUNNING:
                fs.message = msg
                fs.step_end = fs.progress
    return report


def _process_project(
    project: ProjectInput,
    ps: ProjectStatus,
    transcribe_fn: TranscribeFn,
    *,
    output_mode: str,
    output_folder: Optional[str],
    options: Optional[MergeOptions],
    is_cancelled: IsCancelled,
    cancel_pending: IsCancelled = lambda: False,
) -> None:
    """Run one project to disk, mutating its ProjectStatus. Raises Cancelled if a cancel is
    requested at a file/stage boundary; any other failure is recorded on the status.
    `cancel_pending`: the same question as `is_cancelled`, asked without stopping for a pause."""
    ps.started_at = time.time()                  # its clock is this run's, less only this run's pauses
    ps.finished_at = ps.paused_total = ps.pause_started = 0.0
    ps.error = None
    ps.progress = ps.step_end = 0.0
    ps.status = Status.RUNNING
    options = project.options or options
    run_fn = project.transcribe_fn or transcribe_fn
    row = [ps]                                   # the row a finished track counts for (a file, per-file)
    # A joined project's track lengths, in the order its tracks are transcribed (run_merge_pipeline's).
    lengths = [p.input.duration for p in sorted(project.prepared, key=lambda p: p.input.sequence)
               for t in p.input.tracks if t.selected]

    def transcribe_fn(wav: str) -> dict:
        out = run_fn(wav)
        if out is not None:                      # None: a first pass (pipeline._first_pass), nothing cached
            row[0].transcribed += 1              # it returned, so it is in the cache
            if row[0] is ps:
                ps.transcribed_share = (sum(lengths[:ps.transcribed]) / sum(lengths) if sum(lengths)
                                        else ps.transcribed / len(lengths))
        return out

    ex = project.export or ExportOptions()
    tally = cache_tally()                        # to tell a reused result from a fresh run

    def write(merged, dest, base, n=1) -> int:
        # Same as the editor's Export: padding applies to every format's timecodes.
        return _write_new(export_times(without_fillers(merged), ex), dest, base, ex, project.formats, n)

    try:
        parent = _project_output_parent(project, output_mode, output_folder)
        base = _folder_name(project.name)
        out_dir = parent / base
        if project.per_file:
            # One transcript per source file, each its own tracked queue row (ps.files). In
            # "source" mode each lands next to its own source file (nested tree preserved);
            # otherwise all go to the project's output folder. Prefetch overlaps the next file's
            # extraction with the current file's transcription. Only files still QUEUED are
            # processed, so a single-file restart (which re-queues one file) re-runs just it.
            files = ps.files
            seen: dict[tuple[str, str], int] = {}
            tally_at: dict[int, tuple[int, int]] = {}   # the cache tally when each file started

            def on_wait(i: int, src: PreparedSource) -> None:
                # This file is now the active work; its audio is being read/extracted. The GPU clock
                # starts later (on_start) — the extraction time is measured separately and may have
                # overlapped the previous file's GPU run.
                fs = files[i]
                fs.status = Status.RUNNING
                fs.finished_at = 0.0
                fs.error = None
                fs.tracks = _selected_count(src)
                fs.message = "extracting audio"
                # The extraction and the model's loading start the first track's step (its first pass, or
                # its transcription): they have no share of the row.
                fs.step_end = (0.5 if modelstore.punctuation_pass() else 0.9) / max(fs.tracks, 1)
                _recalc_project(ps)

            # A first pass (pipeline._first_pass) is the first half of a file's row and of its GPU
            # clock; the file then waits for its usual pass, which is the second half.
            first_s: dict[int, float] = {}               # each file's first pass, in seconds

            def on_first_pass(i: int, j: int, total_tracks: int, frac: float, waiting: bool = False) -> None:
                fs = files[i]
                if j == total_tracks:                    # its first pass has ended: back in the queue
                    if fs.status is Status.RUNNING:
                        fs.message = ""                  # only its audio was extracted
                        if fs.started_at:
                            first_s[i] = fs.elapsed
                            fs.progress = fs.step_end = 0.5
                            fs.message = f"{FIRST_PASS} done"
                        fs.status, fs.started_at, fs.paused_total, fs.pause_started = Status.QUEUED, 0.0, 0.0, 0.0
                    _recalc_project(ps)
                    return
                fs.status = Status.RUNNING
                fs.started_at = fs.started_at or time.time()
                fs.tracks = total_tracks
                fs.progress = 0.5 * (j + frac) / max(total_tracks, 1)
                fs.step_end = fs.progress if waiting else 0.5 * (j + 1) / max(total_tracks, 1)
                fs.message = f"track {j + 1}/{total_tracks} · {FIRST_PASS}" + (f" · {WAITING}" if waiting else "")
                _recalc_project(ps)
                if (is_cancelled() if waiting else cancel_pending()) or fs.cancel_requested:   # as on_chunk
                    raise Cancelled()

            def on_start(i: int, src: PreparedSource, extract_s: float) -> None:
                fs = files[i]
                fs.status = Status.RUNNING
                fs.started_at = fs.started_at or time.time() - first_s.get(i, 0.0)   # GPU clock starts now
                fs.finished_at = 0.0
                fs.error = None
                fs.tracks = _selected_count(src)
                fs.message = "transcribing"
                lo = 0.5 if i in first_s else 0.0
                fs.step_end = max(fs.progress, lo + (1 - lo) * 0.9 / max(fs.tracks, 1))   # the first track's transcription
                # Real read + ffmpeg time for this file, measured around the extraction itself, so it
                # holds even when the work was prefetched behind the previous file's GPU run.
                fs.extract_seconds = extract_s
                tally_at[i] = cache_tally()
                _recalc_project(ps)

            label: dict[int, str] = {}                  # each file's current track line

            def on_track(i: int, j: int, total_tracks: int, speaker: str) -> None:
                fs = files[i]
                row[0] = fs
                fs.track = j + 1
                fs.tracks = total_tracks
                lo = 0.5 if i in first_s else 0.0
                fs.progress = lo + (1 - lo) * j / max(total_tracks, 1)
                fs.step_end = lo + (1 - lo) * (j + 0.9) / max(total_tracks, 1)
                fs.message = label[i] = f"track {j + 1}/{total_tracks} · {speaker}"
                _recalc_project(ps)

            def on_chunk(i: int, j: int, total_tracks: int, frac: float, waiting: bool = False,
                         detected: Optional[str] = None, aligning: bool = False) -> None:
                # Moves the row within a track; transcription is 90% of it, word timing the rest.
                # Steps: the transcription (to 90%), word timing (to the end); a wait for another run holds.
                lo = 0.5 if i in first_s else 0.0
                files[i].progress = lo + (1 - lo) * (j + 0.9 * frac) / max(total_tracks, 1)
                files[i].step_end = files[i].progress if waiting else \
                    lo + (1 - lo) * (j + (1.0 if aligning else 0.9)) / max(total_tracks, 1)
                if detected:                             # what Auto-detect chose stays on the track's line
                    label[i] += f" · {detected}"
                files[i].message = (f"{label[i]} · {WAITING}" if waiting else
                                    f"{label[i]} · {WORD_TIMING}" if aligning else label[i])
                _recalc_project(ps)
                # Waiting for the GPU is a checkpoint too (it reports every half second): a pause
                # or a cancel takes effect now, not after the other run and then this track.
                # Mid-track, every chunk is a cancel check, as for a job; it asks cancel_pending,
                # which never parks, so a pause still waits for the end of the track. The file's own
                # cancel is looked at last: a park while waiting ends when the file is canceled.
                if (is_cancelled() if waiting else cancel_pending()) or files[i].cancel_requested:
                    raise Cancelled()

            def on_done(i: int, src: PreparedSource, merged, seen=seen) -> None:
                fs = files[i]
                # Canceled after its last track's last chunk (during word timing): nothing is written,
                # as when it is canceled between tracks. That track is cached, so a retry reuses it.
                if fs.cancel_requested or cancel_pending():
                    return on_skip(i, src)
                dest = Path(src.path).parent if output_mode == "source" else out_dir
                stem = _safe_name(Path(src.input.filename).stem)
                seen[(str(dest), stem)] = write(merged, dest, stem, seen.get((str(dest), stem), 0) + 1)
                fs.result, fs.source_path = merged, src.path
                fs.status = Status.DONE
                fs.progress = fs.step_end = 1.0
                fs.finished_at = time.time()
                fs.output_dir = str(dest)
                reused = i in tally_at and reused_since(tally_at[i])
                fs.message = ("reused saved result" if reused else f"done in {fmt_duration(fs.elapsed)}") + _notes(merged)
                # Per-file timing split (also shown per-row in the UI): real read + ffmpeg time
                # (everything before the GPU) vs the GPU transcription itself, so a run reveals read-
                # vs GPU-bound files. Still printed to the console as a scrollback record.
                extract_s = fs.extract_seconds
                transcribe_s = fs.elapsed                       # elapsed is the GPU clock now
                bound = "READ-bound" if extract_s > transcribe_s else "GPU-bound"
                serverlog.log("timing", f"{src.path}: read + extracted in {fmt_duration(extract_s)} (pre-GPU) "
                                        f"· transcribed {fmt_duration(transcribe_s)} on GPU · {bound}", console="out")
                _recalc_project(ps)

            def on_error(i: int, src: PreparedSource, exc: Exception) -> None:
                fs = files[i]
                fs.status = Status.ERROR
                fs.error = str(exc)
                fs.finished_at = time.time()
                fs.message = "error"
                serverlog.log("run", f"{src.path} failed: {serverlog.error_text(exc)}", "error", exc=exc)
                _settle(fs)
                _recalc_project(ps)

            def on_skip(i: int, src: PreparedSource) -> None:
                fs = files[i]
                fs.status = Status.CANCELED
                fs.finished_at = time.time()
                fs.message = _canceled(fs)
                _settle(fs)
                _recalc_project(ps)

            pending = [k for k, fs in enumerate(files) if fs.status is Status.QUEUED]
            if output_mode == "folder":          # "source": next to the files, in folders that are there
                try:
                    check_output_folder(out_dir)
                except Exception as exc:
                    for k in pending:
                        on_error(k, project.prepared[k], exc)
                    pending = []
            run_per_file_pipeline(
                project.prepared, transcribe_fn, pending, options=options, is_cancelled=is_cancelled,
                on_start=on_start, on_track=on_track, on_done=on_done, on_error=on_error,
                on_skip=on_skip, is_file_cancelled=lambda i: files[i].cancel_requested,
                on_wait=on_wait, on_chunk=on_chunk, cancel_pending=cancel_pending, on_first_pass=on_first_pass)
            if cancel_pending():                 # not a park: a pause holds the next work, not this end
                raise Cancelled()
            ps.output_dir = str(parent if output_mode == "source" else out_dir)
        else:
            check_output_folder(out_dir, f"{transcript_basename(base)}.json")
            merged = run_merge_pipeline(
                project.prepared, transcribe_fn, options=options,
                progress_cb=_guard(lambda frac, msg, end=None: _set(ps, frac, msg, end), is_cancelled),
                is_cancelled=is_cancelled, cancel_pending=cancel_pending)
            write(merged, out_dir, base)
            ps.output_dir = str(out_dir)
            ps.result = merged
            # One source: the merged timeline is that file's, so playback lines up.
            ps.source_path = project.prepared[0].path if len(project.prepared) == 1 else None
        ps.finished_at = time.time()
        if ps.files and all(f.status is Status.CANCELED for f in ps.files):   # each canceled on its own
            ps.message = _file_summary(ps)
            ps.status = Status.CANCELED
            return
        # None done and one failed (the rest canceled, if any): nothing was written, so it failed.
        if ps.files and not any(f.status is Status.DONE for f in ps.files) \
                and any(f.status is Status.ERROR for f in ps.files):
            ps.message = _file_summary(ps)
            ps.error = f"No file was transcribed: {ps.message}"
            ps.status = Status.ERROR
            return
        if not project.per_file:                 # a per-file project's is its files' (_recalc_project)
            ps.progress = ps.step_end = 1.0
        ps.message = (_file_summary(ps) if project.per_file else
                      ("reused saved result" if reused_since(tally) else f"done in {fmt_duration(ps.elapsed)}") + _notes(merged))
        ps.status = Status.DONE
    except Cancelled:
        ps.finished_at = time.time()
        _mark_canceled(ps)
        raise
    except Exception as exc:  # record + let the queue continue to the next project
        serverlog.log("run", f"project {project.name!r} failed: {serverlog.error_text(exc)}", "error", exc=exc, console="err")
        ps.finished_at = time.time()
        ps.error = str(exc)
        ps.status = Status.ERROR
        if not ps.files:
            _settle(ps)


def _canceled(row) -> str:
    """A canceled row's message, with how far it got (see canceled_message)."""
    return canceled_message(row.transcribed, row.tracks)


def _settle(row) -> None:
    """A row that ended without its transcript (failed or canceled) counts as far as its finished
    tracks go, not the part of a track it was in: so an ended batch's % and its "... / ... audio"
    say how much was transcribed. By length in a joined project, whose files can differ; a file's
    tracks are all as long as the file."""
    if isinstance(row, ProjectStatus):
        row.progress = row.step_end = row.transcribed_share
    else:
        row.progress = row.step_end = row.transcribed / row.tracks if row.tracks else 0.0


def _mark_canceled(ps: ProjectStatus) -> None:
    """A canceled project, and its files that hadn't finished (or started)."""
    ps.message = "canceled" if ps.files else _canceled(ps)
    ps.status = Status.CANCELED
    for fs in ps.files:
        if fs.status in (Status.QUEUED, Status.RUNNING):
            fs.status = Status.CANCELED
            fs.finished_at = time.time()
            fs.message = _canceled(fs)
            _settle(fs)
    if ps.files:
        _roll_up(ps)
    else:
        _settle(ps)


def _run_projects(
    pairs: list[tuple[ProjectInput, ProjectStatus]],
    transcribe_fn: TranscribeFn,
    *,
    output_mode: str,
    output_folder: Optional[str],
    options: Optional[MergeOptions],
    is_cancelled: IsCancelled,
    batch: Optional[BatchStatus] = None,
) -> None:
    """Process (project, status) pairs in order; stop at the next boundary on cancel and
    mark any not-yet-finished ones CANCELED. `batch`: where a run's questions for the user go."""
    def batch_cancelled() -> bool:                    # the same, without stopping for a pause
        return batch.cancelled if batch else is_cancelled()

    for project, ps in pairs:
        if is_cancelled():
            break
        if batch:                                     # a retry asked before the queue got here: this run is it
            with batch.lock:
                k = batch.projects.index(ps)
                if k in batch.rerun_pending:
                    batch.rerun_pending.remove(k)
        if ps.cancel_requested:                       # this item canceled before it ran — skip it
            _mark_canceled(ps)
            continue

        def proj_cancelled(ps=ps) -> bool:            # batch-wide OR this one project
            return is_cancelled() or ps.cancel_requested

        def cancel_pending(ps=ps) -> bool:            # the same, without stopping for a pause
            return ps.cancel_requested or bool(batch and batch.cancelled)

        try:
            with modelstore.reporting(_download_reporter(ps, proj_cancelled)), \
                    asking(_asker(batch, ps) if batch else None), \
                    cancel_asked(lambda ps=ps: cancel_pending(ps) or _running_row(ps).cancel_requested), \
                    hearing(lambda track, ps=ps: _running_row(ps).heard.append(track)):
                _process_project(project, ps, transcribe_fn, output_mode=output_mode,
                                 output_folder=output_folder, options=options,
                                 is_cancelled=proj_cancelled, cancel_pending=cancel_pending)
        except Cancelled:
            if batch_cancelled():                     # whole-batch cancel stops the queue
                break
            # single-item cancel: this project is marked CANCELED, the queue continues (a pause
            # parks at the top of the loop, before the next project; with none left, it ends)
    if batch_cancelled():
        for _, ps in pairs:
            if ps.status in (Status.QUEUED, Status.RUNNING):
                _mark_canceled(ps)


def run_batch(
    batch: BatchStatus,
    projects: list[ProjectInput],
    transcribe_fn: TranscribeFn,
    *,
    output_mode: str,
    output_folder: Optional[str] = None,
    options: Optional[MergeOptions] = None,
) -> None:
    """Process every project in order, exporting each to disk. Mutates `batch` in place;
    stops at the next file/project boundary if `batch.cancelled` is set."""
    _run_projects(list(zip(projects, batch.projects)), transcribe_fn,
                  output_mode=output_mode, output_folder=output_folder,
                  options=options, is_cancelled=lambda: _gate(batch), batch=batch)


STOPPING = "the batch is still stopping; try again in a moment"


def canceling(batch: BatchStatus, ps: ProjectStatus, fs: Optional[FileStatus] = None) -> bool:
    """A cancel was asked for this row (the file, its project or the whole batch) and it hasn't
    stopped yet: the track in progress stops at its next chunk, or at the end of its word timing."""
    row = fs or ps
    return row.status in (Status.QUEUED, Status.RUNNING) and (
        row.cancel_requested or ps.cancel_requested or batch.cancelled)


def stopping(batch: BatchStatus) -> bool:
    """Canceled, and the run hasn't stopped yet (the track in progress stops at its next chunk, or
    at the end of its word timing; an audio extraction and a model beside Whisper stop at once). A retry or restart now is refused: the canceled run would
    sweep it up or drop it."""
    return batch.status is Status.RUNNING and batch.cancelled


def _cancel_queued(ps: ProjectStatus) -> None:
    """A re-run that was queued when the batch was canceled is canceled with it, not left queued."""
    if ps.status is Status.QUEUED:
        _mark_canceled(ps)
    queued = [fs for fs in ps.files if fs.status is Status.QUEUED]   # a restarted file of a finished project
    for fs in queued:
        fs.status = Status.CANCELED
        fs.finished_at = time.time()
        fs.message = _canceled(fs)
    if queued:
        _recalc_project(ps)


def _ended_canceled(batch: BatchStatus) -> bool:
    """A finished batch reads "canceled" when it was canceled, or when every project in it was."""
    return batch.cancelled or bool(batch.projects) and all(p.status is Status.CANCELED for p in batch.projects)


def _set(ps: ProjectStatus, frac: float, msg: str, step_end: Optional[float] = None) -> None:
    """A joined project's progress, as a job's (see jobs.Job._set_progress)."""
    ps.progress = max(0.0, min(1.0, frac))
    if step_end is not None:
        ps.step_end = min(1.0, step_end)
    ps.step_end = max(ps.step_end, ps.progress)
    ps.message = msg


def _file_summary(ps: ProjectStatus) -> str:
    """One-line tally of a per-file project's files, e.g. '28 done · 2 failed'."""
    c: dict[Status, int] = {}
    for f in ps.files:
        c[f.status] = c.get(f.status, 0) + 1
    order = [(Status.DONE, "done"), (Status.RUNNING, "running"), (Status.QUEUED, "queued"),
             (Status.ERROR, "failed"), (Status.CANCELED, "canceled")]
    parts = [f"{c[s]} {label}" for s, label in order if c.get(s)]
    return " · ".join(parts) or f"{len(ps.files)} files"


def source_counts(ps: ProjectStatus) -> dict[str, int]:
    """How many of a project's source files ended done, failed and canceled. A project joined into
    one transcript counts as every file in it; a one-transcript-per-file project counts its files, so
    one that finished "done" with a failed file says so. The failed and canceled ones are what a
    plain retry runs again."""
    rows = [f.status for f in ps.files] or [ps.status] * ps.sources
    return {"done": rows.count(Status.DONE), "failed": rows.count(Status.ERROR),
            "canceled": rows.count(Status.CANCELED)}


def _roll_up(ps: ProjectStatus) -> None:
    """A per-file project's progress: its files', weighted by length."""
    total = sum(f.weight for f in ps.files)
    if total > 0:
        ps.progress = sum(f.progress * f.weight for f in ps.files) / total
    else:
        ps.progress = sum(f.progress for f in ps.files) / len(ps.files)
    ps.step_end = _weighted_end(ps.files, ps.progress)


def _recalc_project(ps: ProjectStatus) -> None:
    """Roll a per-file project's file statuses up into its overall progress (length-weighted) and
    a short summary/current-file message."""
    if not ps.files:
        return
    _roll_up(ps)
    running = next((f for f in ps.files if f.status is Status.RUNNING), None)
    ps.message = f"{running.name} · {running.message}" if running else _file_summary(ps)


@dataclass
class _RunSpec:
    """Everything needed to re-run a batch's projects (for retry)."""
    projects: list[ProjectInput]
    transcribe_fn: TranscribeFn
    output_mode: str
    output_folder: Optional[str]
    options: Optional[MergeOptions]


class BatchRegistry:
    def __init__(self) -> None:
        self._batches: dict[str, BatchStatus] = {}
        self._specs: dict[str, _RunSpec] = {}
        self._lock = threading.Lock()

    def create(self, projects: list[ProjectInput]) -> BatchStatus:
        batch = BatchStatus(
            id=uuid.uuid4().hex,
            projects=[ProjectStatus(name=p.name, weight=_project_weight(p), sources=len(_used(p)),
                                    duration=sum(x.input.duration for x in _used(p)),
                                    tracks=sum(_selected_count(x) for x in p.prepared),
                                    files=_file_statuses(p))
                      for p in projects])
        with self._lock:
            self._batches[batch.id] = batch
        return batch

    def get(self, batch_id: str) -> Optional[BatchStatus]:
        with self._lock:
            return self._batches.get(batch_id)

    def all(self) -> list[BatchStatus]:
        with self._lock:
            return list(self._batches.values())

    def set_spec(self, batch_id: str, spec: _RunSpec) -> None:
        with self._lock:
            self._specs[batch_id] = spec

    def cancel(self, batch_id: str) -> bool:
        """Request cancellation; the track being transcribed stops at its next chunk (word timing: at
        the end of the track), an audio extraction at once, otherwise the worker stops at the next
        file/project boundary."""
        batch = self.get(batch_id)
        if batch is None:
            return False
        batch.cancelled = True
        batch._wake.set()                         # wake a paused worker so it can unwind
        return True

    def pause(self, batch_id: str) -> bool:
        """Request a pause; the worker stops taking new work at the next file/project boundary,
        frees the GPU, and the clocks freeze until resume()."""
        batch = self.get(batch_id)
        if batch is None:
            return False
        batch.paused = True
        return True

    def resume(self, batch_id: str) -> bool:
        """Lift a pause; the parked worker wakes, reloads the model, and continues."""
        batch = self.get(batch_id)
        if batch is None:
            return False
        batch.paused = False
        batch._wake.set()
        return True

    def cancel_project(self, batch_id: str, index: int) -> bool:
        """Cancel ONE project — the queue continues to the next. Takes effect at that project's
        next chunk of a track (word timing: the end of the track), at once during an audio
        extraction of it, at its next stage boundary
        otherwise (at once while the batch is parked for a pause, which then holds the rest), or
        when the queue reaches it if it hasn't started yet."""
        batch = self.get(batch_id)
        if batch is None or not (0 <= index < len(batch.projects)):
            return False
        ps = batch.projects[index]
        ps.cancel_requested = True
        if ps.status is Status.QUEUED:            # not started: it reads canceled now, not when the queue gets there
            ps.finished_at = time.time()
            _mark_canceled(ps)
        batch._wake.set()                         # it may be waiting for an answer: let it unwind
        return True

    def cancel_file(self, batch_id: str, pindex: int, findex: int) -> bool:
        """Cancel ONE file inside a per-file project — the other files keep going. Stops at the
        next chunk of its track (word timing: the end of the track; at once while the batch is
        parked for a pause), at once during its audio extraction (also one ahead of time, while
        another file transcribes), or is skipped when the queue reaches it if it hasn't started."""
        batch = self.get(batch_id)
        if batch is None or not (0 <= pindex < len(batch.projects)):
            return False
        ps = batch.projects[pindex]
        if not (0 <= findex < len(ps.files)):
            return False
        fs = ps.files[findex]
        fs.cancel_requested = True
        if fs.status is Status.QUEUED:            # not started: it reads canceled now, not when the queue gets there
            fs.status = Status.CANCELED
            fs.finished_at = time.time()
            fs.message = _canceled(fs)
            _settle(fs)
            _recalc_project(ps)
        batch._wake.set()                         # it may be waiting for an answer: let it unwind
        return True

    def answer(self, batch_id: str, choice: str, language: Optional[str] = None) -> bool:
        """The user's answer to the batch's pending question. False if it isn't asking."""
        batch = self.get(batch_id)
        key = batch._asked if batch else None
        if key is None:
            return False
        batch.answers[key] = (choice, language)
        batch._wake.set()
        return True

    def restart_file(self, batch_id: str, pindex: int, findex: int) -> bool:
        """Re-run ONE finished file. The file goes back to QUEUED and its project is queued for a
        re-run that processes only the still-QUEUED files; if the batch is idle a worker starts.
        Only a finished file (done/failed/canceled) can be restarted — that avoids racing the
        in-flight pass and double-exporting — and not while a canceled batch or project is still stopping."""
        batch = self.get(batch_id)
        spec = self._specs.get(batch_id)
        if batch is None or spec is None or not (0 <= pindex < len(batch.projects)):
            return False
        ps = batch.projects[pindex]
        if not (0 <= findex < len(ps.files)):
            return False
        if (ps.files[findex].status not in (Status.DONE, Status.ERROR, Status.CANCELED)
                or stopping(batch) or canceling(batch, ps)):
            return False
        self._reset_fs(ps.files[findex])
        _forget_answers(batch, [ps.files[findex]])
        if ps.status is not Status.RUNNING:      # the cancel of a project that has ended would cancel the file again
            ps.cancel_requested = False
        start = False
        with batch.lock:
            if pindex not in batch.rerun_pending:
                batch.rerun_pending.append(pindex)
            if batch.status is not Status.RUNNING:
                batch.status = Status.RUNNING
                batch.cancelled = False
                batch.paused = False                 # a new run: a pause the canceled run had doesn't hold it
                start = True
        if start:
            self.run(batch, lambda: None, what=f"batch file {findex + 1} of project {pindex + 1} run again")   # worker drains rerun_pending
        return True

    @staticmethod
    def _reset_ps(ps: ProjectStatus) -> None:
        """Put a project back to a fresh QUEUED state so it can run (again). For per-file projects,
        also re-queue its failed/canceled files (done files stay done) so a project retry re-runs
        only what didn't succeed; if every file already succeeded, re-queue them all (a Restart)."""
        ps.status = Status.QUEUED
        ps.error = None
        ps.progress = ps.step_end = 0.0
        ps.message = ""
        ps.started_at = 0.0
        ps.finished_at = 0.0
        ps.cancel_requested = False
        ps.paused_total = 0.0
        ps.pause_started = 0.0
        ps.transcribed, ps.transcribed_share = 0, 0.0
        ps.heard = []
        failed = [fs for fs in ps.files if fs.status in (Status.ERROR, Status.CANCELED)]
        for fs in failed or ps.files:
            BatchRegistry._reset_fs(fs)

    @staticmethod
    def _reset_fs(fs: FileStatus) -> None:
        fs.status = Status.QUEUED
        fs.error = None
        fs.progress = fs.step_end = 0.0
        fs.message = ""
        fs.track = 0
        fs.tracks = 0
        fs.transcribed = 0
        fs.extract_seconds = 0.0
        fs.started_at = 0.0
        fs.finished_at = 0.0
        fs.cancel_requested = False
        fs.paused_total = 0.0
        fs.pause_started = 0.0
        fs.heard = []

    def _run_indices(self, batch: BatchStatus, spec: _RunSpec, indices: list[int]) -> None:
        pairs = [(spec.projects[i], batch.projects[i]) for i in indices]
        _run_projects(pairs, spec.transcribe_fn, output_mode=spec.output_mode,
                      output_folder=spec.output_folder, options=spec.options,
                      is_cancelled=lambda: _gate(batch), batch=batch)

    def run(self, batch: BatchStatus, work: Callable[[], None], what: str = "batch") -> None:
        """Run `work` on a background thread, then keep draining any re-runs requested while it
        ran (so a single worker, single GPU, processes everything in sequence). `what`: the run as the
        server log names it when it starts; every entry written while it runs carries the batch's id."""
        def end() -> None:
            if batch.on_end:
                try:
                    batch.on_end(batch)
                except Exception as exc:
                    serverlog.log("run", f"freeing the card after the batch failed: {serverlog.error_text(exc)}", "error", exc=exc, console="err")

        def _target() -> None:
            with serverlog.run(batch.id):
                serverlog.log("run", f"{what} started")
                _work()
                serverlog.log("run", f"batch {batch.status.value} in {fmt_duration(batch.elapsed)}: "
                                     + "; ".join(f"{p.name!r} {p.status.value}" for p in batch.projects))

        def _work() -> None:
            # The batch clock is this run's (a retry or restart is a new run): not the earlier
            # run's end, nor its paused time. So is what it found on the card.
            batch.started_at = time.time()
            batch.finished_at = batch.paused_total = batch.pause_started = 0.0
            batch.gpu_warning, batch.gpu_blocked, batch.gpu_released_at_end = None, None, False
            batch.status = Status.RUNNING
            try:
                with card_warnings(lambda w: setattr(batch, "gpu_warning", w), lambda on: setattr(batch, "gpu_blocked", on)):
                    self._drain(batch, work, end)
            finally:
                if batch.status is Status.RUNNING:   # safety net if work() raised unexpectedly
                    end()
                    batch.finished_at = time.time()
                    batch.status = Status.CANCELED if _ended_canceled(batch) else Status.DONE
        threading.Thread(target=_target, daemon=True).start()

    def _drain(self, batch: BatchStatus, work: Callable[[], None], end: Callable[[], None]) -> None:
        """`work`, then every re-run asked for meanwhile; then the batch ends (`end` first)."""
        work()
        while True:
            spec = self._specs.get(batch.id)
            with batch.lock:
                pending = [] if (spec is None or batch.cancelled) else batch.rerun_pending
                if batch.cancelled:
                    for i in batch.rerun_pending:
                        _cancel_queued(batch.projects[i])
                batch.rerun_pending = []
                if not pending:
                    # Finalize under the lock so a re-run request can't slip in after we've
                    # decided to stop (it would see RUNNING, enqueue, and never get drained).
                    # A retry asked meanwhile waits for the card to be freed (about a second).
                    end()
                    batch.finished_at = time.time()
                    batch.status = Status.CANCELED if _ended_canceled(batch) else Status.DONE
                    return
            self._run_indices(batch, spec, pending)

    def retry(self, batch_id: str, indices: list[int]) -> bool:
        """Re-run the given project indices, reusing the same BatchStatus so the UI keeps polling
        one batch. If the batch is still running, the indices are queued and run when the GPU frees
        up; if idle, a worker starts immediately. False on unknown batch / bad indices, and while
        the batch is canceled but still stopping (see `stopping`)."""
        batch = self.get(batch_id)
        spec = self._specs.get(batch_id)
        if batch is None or spec is None or stopping(batch):
            return False
        if not all(0 <= i < len(batch.projects) for i in indices):
            return False
        for i in indices:
            ps = batch.projects[i]
            self._reset_ps(ps)
            _forget_answers(batch, [ps, *ps.files])
        start = False
        with batch.lock:
            for i in indices:
                if i not in batch.rerun_pending:
                    batch.rerun_pending.append(i)
            if batch.status is not Status.RUNNING:   # claim it so a second caller won't also start
                batch.status = Status.RUNNING
                batch.cancelled = False
                batch.paused = False                 # a new run: a pause the canceled run had doesn't hold it
                start = True
        if start:
            self.run(batch, lambda: None, what="batch retry of project(s) " + ", ".join(str(i + 1) for i in indices))   # worker drains rerun_pending
        return True
