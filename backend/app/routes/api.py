"""HTTP API (PRD §11.1.5): upload+probe, start transcription job, poll progress,
get merged result, export. Routes stay thin — they wire request data into the engine
modules and the job registry held on app.state.
"""

from __future__ import annotations

import contextlib
import io
import itertools
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

from .. import NO_WINDOW, benchmark, fillers, leftovers, modelstore, serverlog
from ..batch import (STOPPING, ProjectInput, Status, _RunSpec, canceling, check_output_folder, run_batch, source_counts,
                     stopping)
from ..diarize import detect_speech, transcribe_regions
from ..export import (ExportOptions, excerpt, export_times, preview_stretch, srt_excerpt, to_csv, to_json, to_srt,
                      to_txt, without_fillers)
from ..extract import (ExtractionStopped, compute_peaks, concat_wavs, extract_clip, extract_sample, extract_track,
                       fine_peaks, peaks_window, stop_all as stop_extractions)
from ..jobs import WAITING_ANSWER, JobCancelled, JobStatus, canceled_message
from ..merge import BackchannelRender, MergeOptions
from ..models import InputSource, MergedOutput, Track
from ..pipeline import PreparedSource, run_merge_pipeline
from ..probe import probe
from ..speaker_names import name_key, track_names
from ..transcribe import card_notes, gpu_memory_mb, models_on_gpu, release_models, run_card_note, run_warning, transcribe_track, unload_models

def _not_stopping(request: Request) -> None:
    """Once Shutdown is accepted, every request is refused in the moment before the server exits,
    so no job is accepted and then lost, and status (CLI / MCP) reads the server as stopped at once."""
    if request.app.state.stopping:
        raise HTTPException(503, "the server is shutting down")


router = APIRouter(dependencies=[Depends(_not_stopping)])


# --- server lifecycle ------------------------------------------------------------------

@router.post("/shutdown")
def shutdown(request: Request) -> dict:
    """Stop the local server from the web UI / Shutdown.bat. Hard exit on a background thread
    after the response flushes — safe here because temp working files are wiped on next startup.
    An audio extraction still running is ended first, with what it had written: its ffmpeg would
    otherwise run on after the server, to the end of the file. The server exits whatever comes of that: a
    part another program holds open can't be deleted (the next start does), and an ffmpeg may not end."""
    request.app.state.stopping = True
    serverlog.log("server", "shutting down: asked to stop")
    def _die() -> None:
        time.sleep(0.3)
        try:
            ending = threading.Thread(target=stop_extractions, daemon=True)   # an error in it goes to the server log
            ending.start()
            ending.join(5)
            serverlog.ended()
        finally:
            os._exit(0)
    threading.Thread(target=_die, daemon=True).start()
    return {"stopping": True}


@router.get("/cache/stats")
def cache_stats(request: Request) -> dict:
    """Number of cached transcriptions and their total size, shown on the Clear cache button."""
    return request.app.state.cache.stats()


@router.post("/cache/clear")
def clear_cache(request: Request) -> dict:
    """Wipe the WhisperX-output cache so the next run transcribes cold (e.g. to benchmark real
    GPU time). Returns how many cached entries were removed."""
    return {"cleared": request.app.state.cache.clear()}


# --- the GPU, for another program that wants it (CLI / MCP status and release-gpu) -------

def _gpu_runs(state) -> list[dict]:
    """Every run using the GPU or holding a place for it: a transcription (Transcribe), a Label
    Track run, a Benchmark or a batch that is queued, running, pausing, paused or waiting for an
    answer, that is, not yet done, failed or canceled. A model download alone doesn't count: it uses
    no GPU."""
    def state_of(run, queued: bool) -> str:
        if run.question:
            return WAITING_ANSWER
        if run.paused:
            return "paused" if run.gpu_freed else "pausing"
        return "queued" if queued else "running"

    runs = [{"kind": "benchmark" if j.id in state.benchmarks else
                     "label_track" if j.label_track else "transcription",
             "id": j.id, "state": state_of(j, j.status is JobStatus.PENDING)}
            for j in state.jobs.all() if j.status in (JobStatus.PENDING, JobStatus.RUNNING)]
    return runs + [{"kind": "batch", "id": b.id, "state": state_of(b, b.status is Status.QUEUED)}
                   for b in state.batches.all() if b.status in (Status.QUEUED, Status.RUNNING)]


def _in_progress(state) -> list:
    """The jobs and batches _gpu_runs lists, as objects."""
    return ([j for j in state.jobs.all() if j.status in (JobStatus.PENDING, JobStatus.RUNNING)]
            + [b for b in state.batches.all() if b.status in (Status.QUEUED, Status.RUNNING)])


@router.get("/gpu")
def gpu(request: Request) -> dict:
    """Whether the GPU is in use (any run in _gpu_runs), the models on it, and the GPU memory this
    server process holds (MB, None if unknown). Also the model downloads queued or running, which
    use no GPU, and `busy`: whether anything at all is in progress that stopping the server would
    cut off (a run or a download). `gpu_warning`: the busy-card warning of a run in progress
    (transcribe.run_warning), else None. Answers at once: it waits for nothing."""
    state = request.app.state
    runs = _gpu_runs(state)
    downloading = [{"model": d.id, "state": d.status, "progress": d.describe()}
                   for d in list(modelstore.downloads.downloads.values()) if d.active]
    warning = next((w for r in _in_progress(state) if (w := run_warning(r))), None)
    return {"busy": bool(runs or downloading), "gpu_busy": bool(runs), "busy_with": runs,
            "downloading": downloading, "models_on_gpu": models_on_gpu(), "gpu_memory_mb": gpu_memory_mb(),
            "gpu_warning": warning}


def release_after_run(state, run) -> None:
    """A transcription, Label Track run or batch ending (`run`, a Job or a BatchStatus, still reading
    running) after it found the card busy (its gpu_warning) hands the card back, as release-gpu does:
    another program holding that much of it, such as LM Studio with a large context, stays slow while
    this server keeps its models there (2026-12-08). Not on a card that had room: its models stay
    loaded for the next run, as before. Not while another run is in progress (release-gpu refuses
    then too): that run's own end decides. Not for a program that only computed (run.gpu_blocked): it
    lacks time on the card, not memory. Sets run.gpu_released_at_end when a model was unloaded;
    a pause or a question has unloaded them already, and then nothing is said."""
    if not run.gpu_warning or any(r is not run for r in _in_progress(state)):
        return
    loaded = release_models()
    if loaded and any(loaded.values()):
        run.gpu_released_at_end = True
        serverlog.log("gpu", f"the run ended with the card busy: unloaded the "
                             f"{' and '.join(k.replace('_', '-') for k, on in loaded.items() if on)} model(s)",
                      console="out")


@router.post("/gpu/release")
def release_gpu(request: Request) -> dict:
    """Unload the models and hand their GPU memory back, while no run is in progress. The server
    stays up; the models load again at the next run."""
    runs = _gpu_runs(request.app.state)
    if runs:
        # "a label_track" is no wording for a person
        what = [f"a {'Label Track run' if r['kind'] == 'label_track' else r['kind']} is {r['state']}" for r in runs]
        listed = what[0] if len(what) == 1 else f"{', '.join(what[:-1])} and {what[-1]}"
        it = "it" if len(runs) == 1 else "them"
        raise HTTPException(409, f"{listed}; nothing was released: cancel {it} or let {it} finish first")
    before = gpu_memory_mb()
    loaded = release_models()
    if loaded is None:                       # a run took its GPU turn since the check above
        raise HTTPException(409, "a run has just started on the GPU; nothing was released")
    unloaded = [k for k, on in loaded.items() if on]
    names = " and ".join(k.replace("_", "-") for k in unloaded)
    return {"released": bool(unloaded), "unloaded": unloaded,
            "gpu_memory_mb_before": before, "gpu_memory_mb_after": gpu_memory_mb(),
            "message": f"unloaded the {names} model{'s' if len(unloaded) > 1 else ''}; "
                       f"{'they load' if len(unloaded) > 1 else 'it loads'} again at the next run"
                       if unloaded else "no model was loaded; nothing to release"}


# --- request/response schemas ----------------------------------------------------------

class UploadItem(BaseModel):
    file_id: str
    source: InputSource
    folder: str = ""          # the folder the file is in: where the editor's Export starts
    path: str = ""            # the file itself: the page registers it again by this after a server restart
    unreadable: bool = False  # ffprobe couldn't read it (a file that merely has no audio isn't)


class TrackSelection(BaseModel):
    track_index: int
    speaker: str
    selected: bool = True
    bleed_from: list[int] = []               # other tracks of this file (track_index) it picks up as bleed


class SourceSelection(BaseModel):
    file_id: str
    sequence: int = 0
    tracks: list[TrackSelection]


class MergeOptionsIn(BaseModel):
    detect_conflicts: bool = True
    backchannel_max_words: int = 4
    backchannel_render: BackchannelRender = BackchannelRender.PARENTHETICAL
    overlap_min_seconds: float = 2.0
    bleed_window_seconds: float = 2.0
    bleed_similarity: float = 0.7
    bleed_prefer_ratio: float = 1.5

    def to_options(self) -> MergeOptions:
        return MergeOptions(**self.model_dump())


class TranscribeRequest(BaseModel):
    sources: list[SourceSelection]
    options: MergeOptionsIn = MergeOptionsIn()
    language: str | None = None              # force a language code; None = auto-detect
    word_timing: bool = True                 # False: skip word timing (faster; line timings only)


class JobCreated(BaseModel):
    job_id: str
    card_note: str | None = None             # its Whisper model is too big for this card (transcribe.card_note)


class ProgressResponse(BaseModel):
    status: str
    progress: float
    step_end: float = 0.0                    # where the step under way ends (never below progress)
    message: str
    elapsed: float = 0.0
    error: str | None = None
    paused: bool = False                     # pause requested
    gpu_freed: bool = False                  # the GPU has actually been released (worker parked)
    reused: bool = False                     # done, and every track came from the cache
    language: str = ""                       # done: what Auto-detect chose, e.g. "English 97%"
    question: dict | None = None             # the job waits for the user to answer this (POST /answer)
    gpu_warning: str | None = None           # other programs squeeze or nearly stop the run (transcribe.run_warning)
    gpu_released_at_end: bool = False        # the run unloaded its models when it ended, for those programs
    language_warning: str | None = None      # a track clearly sounds like another language than the one chosen


class AnswerIn(BaseModel):
    """The answer to a run's question (see transcribe.ASK_CHOICES)."""
    choice: Literal["download", "skip", "language"]
    language: str | None = None              # for choice "language": the code to use, e.g. "en" or "pt-PT"

    def checked(self) -> tuple:
        if self.choice != "language":
            return self.choice, None
        if not self.language or not _known_language(self.language, variants=True):
            raise HTTPException(400, f"unknown language code {self.language!r} (e.g. en, pt-PT)")
        return self.choice, self.language


def _known_language(code: str, variants: bool = False) -> bool:
    """Whether Whisper has this language code (or, with `variants`, it's one of our dropdown variants)."""
    from faster_whisper.tokenizer import _LANGUAGE_CODES
    return code in _LANGUAGE_CODES or (variants and code in modelstore.LANGUAGE_VARIANTS)


class ExportOptionsIn(BaseModel):
    apply_limits: bool = True
    chars_per_line: int = 42
    max_lines: int = 2
    min_duration: float = 1.0
    show_speakers: bool = True
    pad_seconds: float = 0.0
    edited_timing: Literal["align", "even", "whole"] = "align"   # SRT timing for edited lines
    label_on_change: bool = False            # SRT: name the speaker only when the speaker changes
    txt_timestamps: bool = True              # TXT: "[start --> end]" before each line
    safe_cut: bool = False                   # every format: the lines' safe cut times (#40) for their own

    def to_options(self) -> ExportOptions:
        if self.pad_seconds < 0:
            raise HTTPException(400, f"the padding can't be below 0 ({self.pad_seconds:g} given): "
                                     "a line could end before it starts")
        return ExportOptions(**self.model_dump())


class ExportRequest(BaseModel):
    """Used by the Edit Transcript tab to export an edited transcript directly."""
    merged: MergedOutput
    options: ExportOptionsIn = ExportOptionsIn()
    filename: str = "transcript"
    raw: bool = False        # the stored text, filler words kept whatever "Remove filler words" says


class ExportToFolderRequest(ExportRequest):
    """The editor's Export into a folder, and the CLI / MCP `export`: the server writes the files."""
    folder: str
    formats: list[str] = ["srt"]
    replace: bool = False    # write over files of the same name (the CLI); else add _2, _3 as Batch does


class ExportPreviewRequest(ExportRequest):
    """The Export pop-up's preview, and the CLI / MCP `export --preview`: nothing is written."""
    formats: list[str] = ["srt"]


class BatchProjectIn(BaseModel):
    name: str
    sources: list[SourceSelection]
    per_file: bool = False                  # one transcript per file (vs merge/sequence)
    formats: list[str] | None = None        # which exports to write; None = all four
    options: MergeOptionsIn | None = None   # per-project override; None = the batch's settings
    export: ExportOptionsIn | None = None   # per-project override; None = the batch's settings
    word_timing: bool | None = None         # per-project override; None = the batch's setting


class BatchRequest(BaseModel):
    projects: list[BatchProjectIn]
    output_mode: Literal["folder", "source"] = "folder"
    output_folder: str | None = None
    options: MergeOptionsIn = MergeOptionsIn()
    export: ExportOptionsIn = ExportOptionsIn()   # subtitle/export settings for every written file
    language: str | None = None              # force a language code; None = auto-detect
    word_timing: bool = True                 # False: skip word timing (faster; line timings only)


class BatchCreated(BaseModel):
    batch_id: str
    card_note: str | None = None             # as JobCreated's


class RetryRequest(BaseModel):
    projects: list[int] | None = None        # project indices to retry; None = all failed/canceled


class FileStatusOut(BaseModel):
    name: str
    status: str
    progress: float
    step_end: float = 0.0                    # where the step under way ends (never below progress)
    message: str
    track: int = 0                           # 1-based index of the track currently transcribing
    tracks: int = 0                          # total selected tracks in this file
    extract_seconds: float = 0.0             # real read + ffmpeg time (incl. when prefetched behind GPU)
    elapsed: float = 0.0
    output_dir: str | None = None
    error: str | None = None
    canceling: bool = False                  # a cancel was asked and the file hasn't stopped yet
    language_warning: str | None = None      # as ProgressResponse's, for this file


class ProjectStatusOut(BaseModel):
    name: str
    status: str
    progress: float
    step_end: float = 0.0                    # where the step under way ends (never below progress)
    message: str
    weight: float = 0.0                       # total audio-seconds × tracks (what the % is measured against)
    sources: int = 0                          # how many source files it has
    duration: float = 0.0                     # their total length in seconds, each counted once
    files_done: int = 0                       # of those, how many ended done, failed and canceled
    files_failed: int = 0                     # (a joined project counts as every file in it)
    files_canceled: int = 0
    elapsed: float = 0.0
    output_dir: str | None = None
    error: str | None = None
    canceling: bool = False                  # a cancel was asked and the project hasn't stopped yet
    language_warning: str | None = None      # as ProgressResponse's; a per-file project's are its files'
    files: list[FileStatusOut] = []          # per-file rows (per-file projects only)


class BatchStatusOut(BaseModel):
    id: str
    status: str
    progress: float
    step_end: float = 0.0                     # where the step under way ends (never below progress)
    elapsed: float = 0.0
    paused: bool = False                      # pause requested
    gpu_freed: bool = False                   # the GPU has actually been released (worker parked)
    question: dict | None = None              # the batch waits for the user to answer this (POST .../answer)
    gpu_warning: str | None = None            # other programs squeeze or nearly stop the run (transcribe.run_warning)
    gpu_released_at_end: bool = False         # the run unloaded its models when it ended, for those programs
    projects: list[ProjectStatusOut]


class RegionOut(BaseModel):
    start: float
    end: float


class DiarizeRequest(BaseModel):
    file_id: str
    track_index: int = 0
    speakers: dict[str, list[list[float]]]   # speaker name -> [[start, end], ...]
    options: MergeOptionsIn = MergeOptionsIn()
    language: str | None = None              # force a language code; None = auto-detect
    bridge_pauses: bool = False              # keep a line whole across a pause under 1 s (Label Track's tick box)
    unassigned: list[list[float]] = []       # regions on the track left without a speaker: [[start, end], ...]


class CombineFile(BaseModel):
    file_id: str
    track_index: int = 0


class CombineRequest(BaseModel):
    files: list[CombineFile]                 # in sequence order


class CombineResult(BaseModel):
    file_id: str
    duration: float
    boundaries: list[float]                  # start time of each file in the combined timeline


# --- input: local path (FR-IN, large files) + upload (small files) ---------------------

class AddPathRequest(BaseModel):
    paths: list[str]


class AddFolderRequest(BaseModel):
    path: str | None = None                  # a folder to scan, instead of the native picker
    unreadable: bool = False                 # answer with the files that couldn't be read too (no tracks)


# Audio/video extensions the batch "Folder" picker ingests (recursively).
_MEDIA_EXTS = {
    ".mkv", ".mov", ".mp4", ".m4v", ".avi", ".webm", ".flv", ".ts", ".m2ts", ".mpg", ".mpeg",
    ".wmv", ".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif",
}


def _register(app_state, file_path: Path, display_name: str) -> UploadItem:
    """Probe a file already on disk and register it in place (no copy). A file ffprobe can't read
    at all comes back as one with no audio tracks, as a file without audio does."""
    file_id = uuid.uuid4().hex
    unreadable = False
    try:
        source = probe(file_path)
    except (subprocess.CalledProcessError, ValueError):
        unreadable = True
        source = InputSource(filename=display_name, duration=0.0, tracks=[])
    source.filename = display_name
    app_state.uploads[file_id] = {"path": str(file_path), "source": source}
    full = Path(os.path.abspath(file_path))
    return UploadItem(file_id=file_id, source=source, folder=str(full.parent), path=str(full), unreadable=unreadable)


# The header that names the file a refusal is about, so the page can register it again by its path.
UNKNOWN_FILE_HEADER = "X-Unknown-File"


def _upload(app_state, file_id: str) -> dict:
    """The registered file `file_id`. The server keeps these only in memory, so after a restart an
    id from before is refused with a plain sentence, and the id in UNKNOWN_FILE_HEADER."""
    entry = app_state.uploads.get(file_id)
    if entry is None:
        raise HTTPException(404, "the server no longer has this file open, probably because it restarted; "
                                 "add the file again", headers={UNKNOWN_FILE_HEADER: file_id})
    return entry


def _uploads(app_state, sub: str | None = None) -> Path:
    """The page's working files, or the folder `sub` in them: UPLOADS in the working folder in use, asked
    for each time, so a drive unplugged or plugged back in while the app runs is followed
    (leftovers.working_dir_in_use), with no restart; WM_UPLOAD_DIR (tests) replaces it. Made if it isn't there; kept in app_state.upload_dir.
    leftovers.NoWorkingFolder when no folder can be used, or `sub` takes no new files: answered as a 503
    with its reason (main)."""
    if os.environ.get("WM_UPLOAD_DIR"):
        path = app_state.upload_dir / (sub or "")
        path.mkdir(parents=True, exist_ok=True)
        return path
    folder = leftovers.working_dir()
    app_state.upload_dir = leftovers.uploads_dir(folder)
    return leftovers.uploads_dir(folder, sub)


@router.post("/add-path", response_model=list[UploadItem])
def add_path(request: Request, body: AddPathRequest) -> list[UploadItem]:
    """Register local files by path (programmatic / scriptable). The UI uses /browse. A file with
    no audio in it (a silent video, or one ffprobe can't read) comes back with no tracks, as from
    /browse: the page refuses it, add_files says so beside it, transcribe and run_batch refuse it."""
    items: list[UploadItem] = []
    for raw in body.paths:
        p = Path(raw.strip().strip('"'))
        if not p.is_file():
            raise HTTPException(404, f"not a file: {raw}")
        items.append(_register(request.app.state, p, p.name))
    return items


# Native OS file picker, run in a subprocess so tkinter stays on its own main thread
# (FastAPI handlers run in a worker thread, where Tk is unsafe).
_PICKER = (
    "import tkinter as tk; from tkinter import filedialog\n"
    "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
    "paths = filedialog.askopenfilenames(title='Select recordings')\n"
    "r.destroy()\n"
    "import sys; sys.stdout.write('\\n'.join(paths))\n"
)


def _native_pick() -> list[str]:
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", _PICKER],    # utf8: a name can hold any letter
                         capture_output=True, encoding="utf-8", errors="replace", timeout=600,
                         creationflags=NO_WINDOW)
    return [p for p in out.stdout.splitlines() if p.strip()]


@router.post("/browse", response_model=list[UploadItem])
def browse(request: Request) -> list[UploadItem]:
    """Open a native file picker on the server (same machine) and register the chosen files
    in place. No upload, no copy — ffmpeg reads the originals and pulls only the audio streams.
    The only way to get real local paths, since browsers hide them from the web file picker.
    A chosen file with no audio in it comes back with no tracks (and isn't kept), so the page can
    say so where the file was being added."""
    items: list[UploadItem] = []
    for raw in _native_pick():
        p = Path(raw)
        if not p.is_file():
            continue
        item = _register(request.app.state, p, p.name)
        if not item.source.tracks:
            request.app.state.uploads.pop(item.file_id, None)
        items.append(item)
    return items


_DIR_PICKER = (
    "import tkinter as tk; from tkinter import filedialog\n"
    "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)\n"
    "d = filedialog.askdirectory(title='Select output folder')\n"
    "r.destroy()\n"
    "import sys; sys.stdout.write(d or '')\n"
)


def _native_pick_dir() -> str:
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", _DIR_PICKER],
                         capture_output=True, encoding="utf-8", errors="replace", timeout=600,
                         creationflags=NO_WINDOW)
    path = out.stdout.strip()
    # Tk writes "C:/…" on Windows; hand on the system's own form. "" (none chosen) stays "", not ".".
    return os.path.normpath(path) if path else ""


@router.post("/browse-folder")
def browse_folder() -> dict:
    """Native folder picker — used to choose the batch output directory."""
    return {"path": _native_pick_dir()}


@router.post("/add-folder", response_model=list[UploadItem])
def add_folder(request: Request, body: AddFolderRequest | None = None) -> list[UploadItem]:
    """Native folder picker (or `path`, for the CLI / MCP) → register every audio/video file under
    it (recursively), in place. The 'Folder' counterpart to /browse for a batch project's add
    button. Display name is the path relative to the chosen folder so nested files stay
    distinguishable; unreadable / audio-less files are skipped rather than failing the whole scan.
    The unreadable ones are named in the server log, and with `unreadable` they are in the answer
    too, marked so and with no tracks."""
    body = body or AddFolderRequest()
    folder = body.path if body.path is not None else _native_pick_dir()
    if not folder:
        return []
    root = Path(folder)
    if not root.is_dir():
        raise HTTPException(404, f"not a folder: {folder}")
    items: list[UploadItem] = []
    unreadable: list[str] = []
    for p in sorted(root.rglob("*")):
        if not (p.is_file() and p.suffix.lower() in _MEDIA_EXTS):
            continue
        try:
            item = _register(request.app.state, p, str(p.relative_to(root)))
        except Exception:
            continue
        if item.unreadable:
            unreadable.append(item.source.filename)
        if not (item.source.tracks or item.unreadable and body.unreadable):
            continue
        items.append(item)
    if unreadable:
        serverlog.log("add folder", f"{root}: couldn't read {len(unreadable)} file(s): {', '.join(unreadable)}", "warning")
    return items


# --- audition (FR-TK-3) ----------------------------------------------------------------

@contextlib.contextmanager
def _whole_file(dest: Path):
    """A path to write `dest` under until it is finished: it gets its own name when the block ends, so
    a file that is there is always a whole one. An error leaves nothing."""
    part = dest.with_name(f"{uuid.uuid4().hex}.part")
    try:
        yield part
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def _made_once(entry: dict, dest: Path, make, released=lambda: False) -> Path:
    """`dest`, a file kept for the registered file `entry`; `make(path)` writes it when it isn't there.
    A request for one being made waits for it. `released()`: the file was let go of meanwhile, so what
    was made is deleted again (ExtractionStopped)."""
    with entry.setdefault("making", {}).setdefault(str(dest), threading.Lock()):
        if not dest.exists():
            with _whole_file(dest) as part:
                make(part)
            if released():
                dest.unlink(missing_ok=True)
                raise ExtractionStopped()
    return dest


@router.get("/audition/{file_id}/{track_index}")
def audition(request: Request, file_id: str, track_index: int) -> FileResponse:
    """Serve a short sample of one track so the user can confirm its label."""
    entry = _upload(request.app.state, file_id)
    samples = _uploads(request.app.state, "samples")
    dest = samples / f"{file_id}_t{track_index}.wav"
    _made_once(entry, dest, lambda part: extract_sample(entry["path"], track_index, part))
    return FileResponse(dest, media_type="audio/wav")


@router.get("/clip/{file_id}")
def clip(request: Request, file_id: str, start: float = 0.0, dur: float = 5.0,
         track: int | None = None) -> FileResponse:
    """Preview clip starting at `start`. Downmix of all tracks by default; pass `track` to
    isolate one speaker's stream (per-line preview in the multi-track editor). Powers
    jump-to-line and jump-to-position — input-seek makes it instant even on huge files."""
    entry = _upload(request.app.state, file_id)
    dur = max(0.5, min(dur, 120.0))  # cap clip length
    clips = _uploads(request.app.state, "clips")
    dest = clips / f"{file_id}_{start:.2f}_{dur:.2f}_{track}.wav"

    def make(part: Path) -> None:
        extract_clip(entry["path"], part, start, dur, len(entry["source"].tracks), track=track)
        _prune_oldest(clips, _CLIP_KEEP - 1)     # this one makes it _CLIP_KEEP
    _made_once(entry, dest, make)
    return FileResponse(dest, media_type="audio/wav")


_CLIP_KEEP = 200   # preview clips are a replay cache; ~1 MB each, so this caps the folder near 200 MB


def _prune_oldest(folder: Path, keep: int) -> None:
    """Delete all but the `keep` newest .wav files in `folder`."""
    files = sorted(folder.glob("*.wav"), key=lambda p: p.stat().st_mtime)
    for p in files[:-keep]:
        try:
            p.unlink()
        except OSError:          # still being served (Windows locks open files) — next prune gets it
            pass


# The editor's fine waveform values (2 bytes a value: about 2 MB a file up to 83 minutes, 4.3 MB for
# 3 hours) are kept for the most recently used files up to this total, so well over a hundred
# typical files stay instant while a long session can't grow without end; remaking a dropped file's
# values is one downmix. Tests lower it.
_FINE_PEAKS_KEEP = 256 * 2**20
# _fine_lock guards every entry's "fine_peaks" and "peaks_used". It is only held briefly and taken
# last, never while waiting for a file's peaks_lock, so dropping one file can't deadlock with another.
_fine_lock = threading.Lock()
_fine_clock = itertools.count()    # "peaks_used": higher is more recent


def _drop_fine_peaks(uploads: dict, keep: dict) -> None:
    """Drop the least recently used files' fine peaks until those kept fit in _FINE_PEAKS_KEEP; never
    `keep`'s (the file just asked for), even when it alone is over. Call with _fine_lock held."""
    held = sorted((e for e in list(uploads.values()) if "fine_peaks" in e), key=lambda e: e["peaks_used"])
    total = sum(e["fine_peaks"][0].nbytes for e in held)
    for e in held:
        if total <= _FINE_PEAKS_KEEP:
            break
        if e is not keep:
            total -= e.pop("fine_peaks")[0].nbytes


@router.get("/peaks/{file_id}")
def peaks(request: Request, file_id: str, buckets: int = 2000, track: int | None = None,
          start: float | None = None, end: float | None = None) -> dict:
    """Downsampled waveform peaks for the editor (downmix of all streams, matching /clip).
    Browser draws these instead of downloading audio — scales to huge files. The first call
    makes a full-length downmix, keeps its fine peaks (about 5 ms a value, see fine_peaks) with
    the file and deletes the wav; every call, whole file or a `start`/`end` window (zoomed in),
    is then answered from those values, scaled by the file's loudest point, with the `start` and
    `end` they really cover and their `grain` (seconds a value). The most recently used files'
    values are kept up to _FINE_PEAKS_KEEP in all (see _drop_fine_peaks); a dropped file's are
    made again when next asked for.
    `track`: one stream only (Label Track's stacked view), from the same full-track wav Label
    Track already extracts, so it's freed with the file (/release). With `start`/`end` it's just
    that window (zoomed in), scaled by the whole track's loudest point so it matches; not cached."""
    entry = _upload(request.app.state, file_id)
    if track is not None:
        wav = _track_wav(request.app.state, file_id, track)
        cache = entry.setdefault("track_peaks", {})        # raw whole-track peaks
        whole = (track, buckets if start is None and end is None else 4000)
        if whole not in cache:
            cache[whole] = compute_peaks(wav, whole[1], normalize=False)
        raw = cache[whole] if start is None and end is None else \
            compute_peaks(wav, buckets, start, end, normalize=False)
        scale = max(cache[whole], default=0.0) or 1.0
        return {"duration": entry["source"].duration, "peaks": [round(p / scale, 4) for p in raw]}
    with entry.setdefault("peaks_lock", threading.Lock()):   # one downmix per file, however many ask
        with _fine_lock:
            got = entry.get("fine_peaks")
            entry["peaks_used"] = next(_fine_clock)
        if got is None:
            if not Path(entry["path"]).is_file():          # moved, renamed or deleted since it was added
                raise HTTPException(404, "the recording is no longer where it was")
            out_dir = _uploads(request.app.state, "peaks")
            dest = out_dir / f"{file_id}.wav"
            extract_clip(entry["path"], dest, 0.0, entry["source"].duration,
                         len(entry["source"].tracks))
            try:
                got = fine_peaks(dest)
            finally:
                dest.unlink(missing_ok=True)   # the downmix is only needed for its peaks
            with _fine_lock:
                entry["fine_peaks"] = got
                _drop_fine_peaks(request.app.state.uploads, entry)
    fine, grain = got   # this answer's own reference: dropping the file's values meanwhile can't touch it
    vals, a, b = peaks_window(fine, grain, start, end, buckets)
    return {"duration": entry["source"].duration, "peaks": vals, "start": a, "end": b, "grain": grain}


# --- v2 single-track diarization (PRD §11.4) -------------------------------------------

def _track_wav(app_state, file_id: str, track_index: int) -> Path:
    """Extract one track to a cached mono/16k wav (the whole track — VAD/diarize need it).
    Kept until Label Track releases the file (/release) or the server restarts. A combined
    recording is already mono/16k, so it's used as-is rather than copied again. A release while it is
    being extracted ends the extraction, and nothing of it is kept."""
    entry = _upload(app_state, file_id)
    if "boundaries" in entry:                # combined recording (see /combine)
        return Path(entry["path"])
    out_dir = _uploads(app_state, "diar")
    dest = out_dir / f"{file_id}_t{track_index}.wav"
    before = entry.get("releases", 0)
    released = lambda: entry.get("releases", 0) != before
    try:
        _made_once(entry, dest, lambda part: extract_track(entry["path"], track_index, part, released), released)
    except ExtractionStopped:
        raise HTTPException(409, "the file was removed from Label Track while its audio was being read")
    return dest


@router.post("/release/{file_id}")
def release(request: Request, file_id: str) -> dict:
    """Label Track is done with this file: delete its full-track wavs (and, for a combined
    recording, the combined wav and its registration). Unknown ids are a no-op. Cleanup follows
    what the user removes, so nothing still in use is ever deleted."""
    state = request.app.state
    entry = state.uploads.get(file_id)
    if entry:
        entry["releases"] = entry.get("releases", 0) + 1     # first: ends an extraction still running (_track_wav)
    paths = list((_uploads(state) / "diar").glob(f"{file_id}_t*.wav"))
    if entry and "boundaries" in entry:
        paths.append(Path(entry["path"]))
        del state.uploads[file_id]
        state.combined = {k: v for k, v in state.combined.items() if v != file_id}
    for p in paths:
        try:
            p.unlink(missing_ok=True)
        except OSError:                      # still being served (Windows locks open files); restart wipes it
            pass
    return {"released": len(paths)}


@router.get("/track-audio/{file_id}/{track_index}")
def track_audio(request: Request, file_id: str, track_index: int) -> FileResponse:
    """Serve the full track as mono/16k wav (range-supported) for the WaveSurfer waveform."""
    wav = _track_wav(request.app.state, file_id, track_index)
    return FileResponse(wav, media_type="audio/wav")


@router.post("/vad/{file_id}/{track_index}", response_model=list[RegionOut])
def vad(request: Request, file_id: str, track_index: int) -> list[RegionOut]:
    """Detect speech regions on a single track — seeds the manual-labeling UI."""
    wav = _track_wav(request.app.state, file_id, track_index)
    return [RegionOut(start=s, end=e) for s, e in detect_speech(wav)]


@router.post("/combine", response_model=CombineResult)
def combine(request: Request, body: CombineRequest) -> CombineResult:
    """Concatenate several files' tracks into one combined single-track recording (sequence
    order) and register it as a normal source. The Label Track UI then labels/transcribes it
    like any single file — the combined timeline is already the sequenced one."""
    if not body.files:
        raise HTTPException(400, "no files")
    state = request.app.state
    combo_key = "|".join(f"{f.file_id}:{f.track_index}" for f in body.files)
    cached_id = state.combined.get(combo_key)
    if cached_id and cached_id in state.uploads:
        e = state.uploads[cached_id]
        return CombineResult(file_id=cached_id, duration=e["source"].duration,
                             boundaries=e["boundaries"])

    wavs = [_track_wav(state, f.file_id, f.track_index) for f in body.files]
    out_dir = _uploads(state, "combined")
    file_id = uuid.uuid4().hex               # its own file too, so two requests at once can't write into one
    dest = out_dir / f"{file_id}.wav"
    with _whole_file(dest) as part:
        total, boundaries = concat_wavs(wavs, part)

    source = InputSource(filename=f"Combined ({len(body.files)} files)", duration=total,
                         tracks=[Track(track_index=0, speaker="Speaker 1")])
    state.uploads[file_id] = {"path": str(dest), "source": source, "boundaries": boundaries}
    state.combined[combo_key] = file_id
    return CombineResult(file_id=file_id, duration=total, boundaries=boundaries)


@router.post("/diarize", response_model=JobCreated)
def diarize(request: Request, body: DiarizeRequest) -> JobCreated:
    """Transcribe each speaker on only their labeled regions, remapped + merged. Job-based."""
    wav = _track_wav(request.app.state, body.file_id, body.track_index)
    cache = request.app.state.cache
    speaker_regions = {name: [(r[0], r[1]) for r in regions]
                       for name, regions in body.speakers.items()}
    options = body.options.to_options()
    job = request.app.state.jobs.create()
    job.label_track = True

    def work(progress) -> MergedOutput:
        done = []                                 # speakers finished, so cached: a cancel says how many

        def fn(w):
            out = transcribe_track(w, cache=cache, language=body.language)
            done.append(w)
            return out

        try:
            return transcribe_regions(str(wav), speaker_regions, fn, options=options, progress=progress,
                                      bridge_pauses=body.bridge_pauses,
                                      unassigned=[(r[0], r[1]) for r in body.unassigned])
        except JobCancelled:
            if done:
                raise JobCancelled(canceled_message(len(done), len(speaker_regions), unit="speaker"))
            raise

    note = run_card_note(body.language)           # before the run starts: nothing beside its first imports
    state = request.app.state
    state.jobs.run(job, work, on_pause=unload_models, on_end=partial(release_after_run, state),
                   what=f"Label Track run on {wav}: {len(speaker_regions)} speaker(s)")
    return JobCreated(job_id=job.id, card_note=note)


# --- transcribe + merge (FR-TR-*, FR-MD-1) ---------------------------------------------

def _prepare_sources(app_state, sources: list[SourceSelection]) -> list[PreparedSource]:
    """Resolve a list of file_id selections into PreparedSources for the pipeline. Ticked tracks of one
    file with the same speaker name get their track number on it (speaker_names)."""
    prepared: list[PreparedSource] = []
    for sel in sources:
        entry = _upload(app_state, sel.file_id)
        base: InputSource = entry["source"]
        have = {t.track_index for t in base.tracks}
        for t in sel.tracks:
            for j in t.bleed_from:
                if j == t.track_index:
                    raise HTTPException(400, f"track {j + 1} can't pick up bleed from itself")
                if j not in have:
                    raise HTTPException(400, f"track {t.track_index + 1} can't pick up bleed from track {j + 1}: "
                                             f"{base.filename} has no track {j + 1}")
        names = track_names([(t.track_index + 1, t.speaker, t.selected) for t in sel.tracks])
        source = InputSource(
            filename=base.filename,
            duration=base.duration,
            sequence=sel.sequence,
            tracks=[Track(track_index=t.track_index, speaker=name, selected=t.selected,
                          bleed_from=sorted(set(t.bleed_from)))
                    for t, name in zip(sel.tracks, names)],
        )
        prepared.append(PreparedSource(path=entry["path"], input=source, same_voice={
            t.track_index: name_key(t.speaker) for t, name in zip(sel.tracks, names) if name != t.speaker}))
    return prepared


@router.post("/transcribe", response_model=JobCreated)
def transcribe(request: Request, body: TranscribeRequest) -> JobCreated:
    cache = request.app.state.cache
    prepared = _prepare_sources(request.app.state, body.sources)
    options = body.options.to_options()
    job = request.app.state.jobs.create()

    def work(progress) -> MergedOutput:
        done = []                                 # tracks finished, so cached: a cancel says how many

        def fn(wav):
            out = transcribe_track(wav, cache=cache, language=body.language, word_timing=body.word_timing)
            if out is not None:                   # None: a first pass, nothing cached (see pipeline._first_pass)
                done.append(wav)
            return out

        try:
            return run_merge_pipeline(prepared, fn, options=options, progress_cb=progress,
                                      cancel_pending=job.cancel_requested)
        except JobCancelled:
            if done:
                raise JobCancelled(canceled_message(len(done), sum(
                    1 for p in prepared for t in p.input.tracks if t.selected)))
            raise

    note = run_card_note(body.language)           # before the run starts, as in diarize
    state = request.app.state
    tracks = sum(1 for p in prepared for t in p.input.tracks if t.selected)
    state.jobs.run(job, work, on_pause=unload_models, on_end=partial(release_after_run, state),
                   what=f"transcription of {len(prepared)} file(s), {tracks} track(s) "
                        f"({', '.join(str(p.path) for p in prepared)})")
    return JobCreated(job_id=job.id, card_note=note)


# --- progress + result (FR-TR-4) -------------------------------------------------------

@router.get("/progress/{job_id}", response_model=ProgressResponse)
def progress(request: Request, job_id: str) -> ProgressResponse:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    return ProgressResponse(status=job.status.value, progress=job.progress,
                            step_end=max(job.step_end, job.progress), message=job.message, elapsed=job.elapsed, error=job.error,
                            # an ended run isn't pausing any more, whatever was asked before it ended
                            paused=job.paused and job.status in (JobStatus.PENDING, JobStatus.RUNNING),
                            gpu_freed=job.gpu_freed, reused=job.reused,
                            language=job.language, question=job.question,
                            gpu_warning=run_warning(job), gpu_released_at_end=job.gpu_released_at_end,
                            language_warning=job.language_warning)


@router.get("/result/{job_id}", response_model=MergedOutput)
def result(request: Request, job_id: str) -> MergedOutput:
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    if job.result is None:
        raise HTTPException(409, f"job not done (status={job.status.value})")
    return job.result


@router.put("/result/{job_id}", response_model=MergedOutput)
def save_result(request: Request, job_id: str, body: MergedOutput) -> MergedOutput:
    """Replace a finished job's transcript with an edited one (the CLI / MCP `edit_lines`), so
    later reads and exports of the job use the edits."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    if job.result is None:
        raise HTTPException(409, f"job not done (status={job.status.value})")
    job.result = body
    return body


@router.post("/cancel/{job_id}")
def cancel_job(request: Request, job_id: str) -> dict:
    """Request job cancellation — takes effect at the next checkpoint: the next chunk of a track
    being transcribed, the next small group of audio in its speech detection, or the end of its word timing.
    A model beside Whisper stops at once (its worker is ended), except in the Benchmark. An audio extraction in progress (its own or the next file's, extracted ahead) stops at once."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    job.cancel()
    return {"canceling": True}


@router.post("/answer/{job_id}")
def answer_job(request: Request, job_id: str, body: AnswerIn) -> dict:
    """Answer the question a job is waiting on (its progress has `question`); it then carries on."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    if not job.answer(*body.checked()):
        raise HTTPException(409, "that job isn't waiting for an answer")
    return {"answered": True}


@router.post("/pause/{job_id}")
def pause_job(request: Request, job_id: str) -> dict:
    """Pause a job — the track being transcribed finishes first (Label Track: the speaker,
    Benchmark: the model), then the GPU is freed and the clock stops until /resume; a job waiting
    for the GPU pauses at once. The model reloads on resume."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    job.pause()
    return {"pausing": True}


@router.post("/resume/{job_id}")
def resume_job(request: Request, job_id: str) -> dict:
    """Resume a paused job — reloads the model and continues where it left off."""
    job = request.app.state.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    job.resume()
    return {"resuming": True}


# --- export (FR-EX-*) ------------------------------------------------------------------

_FORMATS = {
    "srt": (to_srt, "application/x-subrip", "srt"),
    "txt": (to_txt, "text/plain", "txt"),
    "csv": (to_csv, "text/csv", "csv"),
    "json": (to_json, "application/json", "json"),
}


def _render(merged: MergedOutput, fmt: str, opts: ExportOptions) -> tuple[str, str, str]:
    """One format -> (body, media type, extension)."""
    if fmt not in _FORMATS:
        raise HTTPException(400, f"unsupported format {fmt}")
    _, media_type, ext = _FORMATS[fmt]
    # all formats carry the safe cut (if chosen) and padded timecodes
    return _body(export_times(merged, opts), fmt, opts), media_type, ext


def _body(timed: MergedOutput, fmt: str, opts: ExportOptions) -> str:
    """The file's text, from lines already at their export times (export_times)."""
    fn = _FORMATS[fmt][0]
    return fn(timed, opts) if fmt in ("srt", "txt") else fn(timed)


def _clock(seconds: float) -> str:
    """12:34, or 1:02:03 from an hour on."""
    s = int(max(seconds, 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _preview(timed: MergedOutput, fmt: str, opts: ExportOptions, first: int, end: int) -> dict:
    """The lines first..end-1 as the file of `fmt` writes them: cut out of the whole file, written by
    the code that writes it, so the preview can't differ from the file."""
    if first == end:   # no lines to write
        return {"format": fmt, "sample": _body(timed, fmt, opts), "start": None, "first_line": 0, "last_line": 0,
                "lines": 0, "cut_short": False, "from": "No lines to write"}
    start = timed.segments[first].start
    if fmt == "srt":   # an SRT file numbers subtitles, and a long line splits into several
        sample, a, b = srt_excerpt(timed, opts, first, end)
        cut, lines = False, f"subtitle {a}" if a == b else f"subtitles {a}-{b}"
    else:
        upto = lambda k: _body(timed.model_copy(update={"segments": timed.segments[:k]}), fmt, opts)
        text = _body(timed, fmt, opts)
        if fmt == "json" and end == len(timed.segments):
            # A stretch that ends on the last line: the file written with that line once more agrees with
            # the whole file only up to that line's end, so the cut stops there, before the "languages".
            text = _body(timed.model_copy(update={"segments": timed.segments + timed.segments[-1:]}), fmt, opts)
        sample, cut = excerpt(text, upto(first), upto(end), fmt)
        lines = f"line {first + 1}" if end - first == 1 else f"lines {first + 1}-{end}"
    return {"format": fmt, "sample": sample, "start": start, "first_line": first + 1, "last_line": end,
            "lines": len(timed.segments), "cut_short": cut,
            "from": f"From {_clock(start)} ({lines}" + (", the first part of their JSON)" if cut else ")")}


def _attachment(name: str) -> dict:
    """The header that downloads an answer as the file `name`. A header takes plain letters only: any
    other name is also sent encoded (filename*), which browsers then use."""
    plain = re.sub(r'[^ -~]|["\\]', "_", name)
    encoded = "" if plain == name else f"; filename*=UTF-8''{quote(name, safe='')}"
    return {"Content-Disposition": f'attachment; filename="{plain}"{encoded}'}


def _export(merged: MergedOutput, formats: str, filename: str, opts: ExportOptions) -> Response:
    """`formats` is one format or several, comma-separated. One downloads as that file; several as
    `<filename>.zip` holding `<filename>.<ext>` for each."""
    fmts = list(dict.fromkeys(f.strip() for f in formats.split(",") if f.strip())) or ["srt"]
    files = [_render(merged, f, opts) for f in fmts]
    if len(files) == 1:
        body, media_type, ext = files[0]
        name, content = f"{filename}.{ext}", body
    else:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for body, _, ext in files:
                z.writestr(f"{filename}.{ext}", body)
        media_type, name, content = "application/zip", f"{filename}.zip", buf.getvalue()
    return Response(content=content, media_type=media_type, headers=_attachment(name))


@router.post("/export/{job_id}")
def export_job(request: Request, job_id: str, format: str = "srt",
               filename: str = "transcript", options: ExportOptionsIn | None = None) -> Response:
    job = request.app.state.jobs.get(job_id)
    if job is None or job.result is None:
        raise HTTPException(404, "no result for job")
    return _export(without_fillers(job.result), format, filename, (options or ExportOptionsIn()).to_options())


@router.post("/export")
def export_inline(body: ExportRequest, format: str = "srt") -> Response:
    """Export a transcript posted from the editor (Transcribe & Merge or Edit Transcript).
    `format` may list several, comma-separated, for one zip."""
    return _export(without_fillers(body.merged, body.raw), format, body.filename, body.options.to_options())


@router.post("/export-preview")
def export_preview(body: ExportPreviewRequest) -> dict:
    """A few lines of each format as Export would write them, with the same settings; writes nothing.
    With two or more speakers, a stretch where the speaker changes (export.preview_stretch)."""
    fmts = list(dict.fromkeys(body.formats))
    if not fmts:
        raise HTTPException(400, "choose at least one format")
    bad = [f for f in fmts if f not in _FORMATS]
    if bad:
        raise HTTPException(400, f"unsupported format {', '.join(bad)}")
    opts = body.options.to_options()
    timed = export_times(without_fillers(body.merged, body.raw), opts)
    first, end = preview_stretch(timed.segments)
    return {"previews": [_preview(timed, f, opts, first, end) for f in fmts]}


_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')   # what Windows refuses in a file name


@router.post("/export-to-folder")
def export_to_folder(request: Request, body: ExportToFolderRequest) -> dict:
    """Write a transcript posted from the editor (or the CLI / MCP) into `folder`, as
    `<filename>.<ext>` for each format: the same bytes /export gives for that format. The folder
    must already exist and take files. Without `replace`, a name already there gets _2, _3 (as a
    Batch project does). Returns the files and an id that /export-folder/{id}/open takes."""
    raw = body.folder.strip().strip('"')
    if not raw:
        raise HTTPException(400, "no folder given")
    folder = Path(raw)
    if not folder.is_absolute():
        raise HTTPException(400, f"the folder must be a full path, such as C:\\Recordings, not {raw}")
    if not folder.exists():
        raise HTTPException(404, f"the folder {folder} doesn't exist")
    if not folder.is_dir():
        raise HTTPException(400, f"{folder} is a file, not a folder")
    name = body.filename.strip()
    if not name or _BAD_NAME.search(name):
        raise HTTPException(400, 'a filename can\'t be empty or contain \\ / : * ? " < > |')
    fmts = list(dict.fromkeys(body.formats))
    if not fmts:
        raise HTTPException(400, "choose at least one format")
    merged = without_fillers(body.merged, body.raw)
    files = [_render(merged, f, body.options.to_options()) for f in fmts]
    # Can it take a new file? Tried once (tempfile retries a refusal on Windows, endlessly).
    probe = folder / f".whispermerger-{uuid.uuid4().hex}"
    try:
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        probe.unlink()
    except OSError as exc:
        raise HTTPException(403, f"the folder {folder} can't be written to ({exc.strerror or exc})")
    stem, n = name, 1
    while not body.replace and any((folder / f"{stem}.{ext}").exists() for _, _, ext in files):
        n += 1
        stem = f"{name}_{n}"
    written = []
    for text, _, ext in files:
        dest = folder / f"{stem}.{ext}"
        try:
            dest.write_bytes(text.encode("utf-8"))    # as /export sends it: no newline translation
        except OSError as exc:
            raise HTTPException(500, f"{dest.name} couldn't be written ({exc.strerror or exc})")
        written.append(str(dest))
    # Remember the folder for Open folder, under an id of our own: the page never sends a path to open.
    ids = request.app.state.export_folders
    folder_id = next((k for k, v in ids.items() if v == str(folder)), None) or uuid.uuid4().hex
    ids[folder_id] = str(folder)
    return {"folder": str(folder), "folder_id": folder_id, "files": written}


@router.post("/export-folder/{folder_id}/open")
def open_export_folder(request: Request, folder_id: str) -> dict:
    """Open a folder this server wrote an export into since it started, by the id /export-to-folder gave."""
    folder = request.app.state.export_folders.get(folder_id)
    if folder is None:
        raise HTTPException(404, "this server hasn't exported into that folder since it started")
    return _open_folder(folder)


# --- batch / studio (Method 1 + 2) -----------------------------------------------------

@router.post("/batch", response_model=BatchCreated)
def start_batch(request: Request, body: BatchRequest) -> BatchCreated:
    if body.output_mode == "folder" and not body.output_folder:
        raise HTTPException(400, "output_folder required when output_mode='folder'")
    cache = request.app.state.cache

    def transcribe_fn(wav: str, word_timing: bool = body.word_timing) -> dict:
        return transcribe_track(wav, cache=cache, language=body.language, word_timing=word_timing)

    projects = []
    for p in body.projects:
        if p.formats is not None and not p.formats:
            raise HTTPException(400, "choose at least one format")
        if bad := [f for f in p.formats or [] if f not in _FORMATS]:
            raise HTTPException(400, f"unsupported format {', '.join(bad)}")
        projects.append(ProjectInput(
            name=p.name,
            prepared=_prepare_sources(request.app.state, p.sources),
            per_file=p.per_file,
            formats=p.formats,
            options=(p.options or body.options).to_options(),
            export=(p.export or body.export).to_options(),
            transcribe_fn=None if p.word_timing is None else partial(transcribe_fn, word_timing=p.word_timing),
        ))
    if body.output_mode == "folder":             # now, not when the first transcript is written
        try:
            check_output_folder(Path(body.output_folder))
        except RuntimeError as exc:
            raise HTTPException(400, str(exc))
    options = body.options.to_options()
    note = run_card_note(body.language)          # before the run starts, as in diarize
    batch = request.app.state.batches.create(projects)
    batch.on_pause = unload_models               # free the GPU when the worker parks on a pause
    batch.on_end = partial(release_after_run, request.app.state)   # and when it ends with the card busy

    request.app.state.batches.set_spec(batch.id, _RunSpec(
        projects=projects, transcribe_fn=transcribe_fn,
        output_mode=body.output_mode, output_folder=body.output_folder, options=options))
    request.app.state.batches.run(batch, lambda: run_batch(
        batch, projects, transcribe_fn,
        output_mode=body.output_mode, output_folder=body.output_folder, options=options),
        what=f"batch of {len(projects)} project(s): "
             + "; ".join(f"{p.name!r}: {', '.join(str(s.path) for s in p.prepared)}" for p in projects))
    return BatchCreated(batch_id=batch.id, card_note=note)


def _batch_out(batch) -> BatchStatusOut:
    return BatchStatusOut(
        id=batch.id, status=batch.status.value, progress=batch.progress, step_end=max(batch.step_end, batch.progress),
        elapsed=batch.elapsed,
        paused=batch.paused and batch.status in (Status.QUEUED, Status.RUNNING),   # not once it has ended
        gpu_freed=batch.gpu_freed, question=batch.question,
        gpu_warning=run_warning(batch), gpu_released_at_end=batch.gpu_released_at_end,
        projects=[ProjectStatusOut(name=p.name, status=p.status.value, progress=p.progress,
                                   step_end=max(p.step_end, p.progress), message=p.message, weight=p.weight, sources=p.sources,
                                   duration=p.duration,
                                   **{f"files_{k}": n for k, n in source_counts(p).items()},
                                   elapsed=p.elapsed,
                                   output_dir=p.output_dir, error=p.error,
                                   canceling=canceling(batch, p), language_warning=p.language_warning,
                                   files=[FileStatusOut(name=f.name, status=f.status.value,
                                                        progress=f.progress, step_end=max(f.step_end, f.progress),
                                                        message=f.message,
                                                        track=f.track, tracks=f.tracks,
                                                        extract_seconds=f.extract_seconds,
                                                        elapsed=f.elapsed, output_dir=f.output_dir,
                                                        error=f.error, canceling=canceling(batch, p, f),
                                                        language_warning=f.language_warning)
                                          for f in p.files])
                  for p in batch.projects],
    )


@router.get("/batch/{batch_id}", response_model=BatchStatusOut)
def batch_status(request: Request, batch_id: str) -> BatchStatusOut:
    batch = request.app.state.batches.get(batch_id)
    if batch is None:
        raise HTTPException(404, "unknown batch")
    return _batch_out(batch)


@router.post("/batch/{batch_id}/cancel")
def cancel_batch(request: Request, batch_id: str) -> dict:
    """Request batch cancellation — the track being transcribed stops at its next chunk (word
    timing: at the end of the track), an audio extraction stops at once; nothing of the item in
    progress is written, and the remaining projects are marked canceled."""
    if not request.app.state.batches.cancel(batch_id):
        raise HTTPException(404, "unknown batch")
    return {"canceling": True}


@router.post("/batch/{batch_id}/answer")
def answer_batch(request: Request, batch_id: str, body: AnswerIn) -> dict:
    """Answer the question a batch is waiting on (its status has `question`); it then carries on."""
    if request.app.state.batches.get(batch_id) is None:
        raise HTTPException(404, "unknown batch")
    if not request.app.state.batches.answer(batch_id, *body.checked()):
        raise HTTPException(409, "that batch isn't waiting for an answer")
    return {"answered": True}


@router.post("/batch/{batch_id}/pause")
def pause_batch(request: Request, batch_id: str) -> dict:
    """Pause the whole batch — the track currently transcribing finishes, then the GPU is freed and
    the queue + clocks halt until /resume; a batch waiting for the GPU pauses at once. The model
    reloads on resume."""
    if not request.app.state.batches.pause(batch_id):
        raise HTTPException(404, "unknown batch")
    return {"pausing": True}


@router.post("/batch/{batch_id}/resume")
def resume_batch(request: Request, batch_id: str) -> dict:
    """Resume a paused batch — reloads the model and continues the queue where it left off."""
    if not request.app.state.batches.resume(batch_id):
        raise HTTPException(404, "unknown batch")
    return {"resuming": True}


@router.post("/batch/{batch_id}/project/{idx}/cancel")
def cancel_batch_project(request: Request, batch_id: str, idx: int) -> dict:
    """Cancel one project in a batch — its track being transcribed stops at the next chunk (word
    timing: at the end of the track), an audio extraction of it stops at once, that project is
    marked canceled, and the queue continues to the next project (unlike whole-batch cancel)."""
    if not request.app.state.batches.cancel_project(batch_id, idx):
        raise HTTPException(404, "unknown batch or project")
    return {"canceling": True}


@router.post("/batch/{batch_id}/project/{pidx}/file/{fidx}/cancel")
def cancel_batch_file(request: Request, batch_id: str, pidx: int, fidx: int) -> dict:
    """Cancel one file inside a per-file project — its track being transcribed stops at the next
    chunk (word timing: at the end of the track), its audio extraction (also one ahead of time,
    while another file transcribes) stops at once, nothing of it is written, and the other files
    keep going."""
    if not request.app.state.batches.cancel_file(batch_id, pidx, fidx):
        raise HTTPException(404, "unknown batch / project / file")
    return {"canceling": True}


def _batch_item(request: Request, batch_id: str, pidx: int, fidx: int | None = None):
    """A batch's project, or one file of a per-file project, that has a finished transcript."""
    b = request.app.state.batches.get(batch_id)
    item = project = b.projects[pidx] if b and 0 <= pidx < len(b.projects) else None
    if project and fidx is not None:
        item = project.files[fidx] if 0 <= fidx < len(project.files) else None
    if item is None or item.result is None:
        raise HTTPException(404, "no finished transcript for that item" + (
            " (this project has one transcript per file: name the file)"
            if project and project.files and fidx is None else ""))
    return item


def _batch_result(item) -> dict:
    return {"merged": item.result.model_dump(mode="json"), "source_path": item.source_path,
            "output_dir": item.output_dir}


@router.get("/batch/{batch_id}/project/{pidx}/result")
def batch_project_result(request: Request, batch_id: str, pidx: int) -> dict:
    """A finished merged project's transcript, to open in the editor, and its source when single."""
    return _batch_result(_batch_item(request, batch_id, pidx))


@router.get("/batch/{batch_id}/project/{pidx}/file/{fidx}/result")
def batch_file_result(request: Request, batch_id: str, pidx: int, fidx: int) -> dict:
    """A finished file's transcript (per-file project), to open in the editor, and its source."""
    return _batch_result(_batch_item(request, batch_id, pidx, fidx))


def _open_in_explorer(folder: str) -> None:
    """Show a folder in the system's file explorer (tests replace this, so they open no window)."""
    if sys.platform == "win32":
        os.startfile(folder)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder], creationflags=NO_WINDOW)


@router.post("/batch/{batch_id}/project/{pidx}/open-folder")
def open_batch_folder(request: Request, batch_id: str, pidx: int) -> dict:
    """Open a batch project's output folder in the file explorer. The folder comes from the batch's
    own record, never from the request: the project's folder when it (or one of its files) wrote a
    transcript there, otherwise the folder of its first file that did."""
    b = request.app.state.batches.get(batch_id)
    if b is None or not 0 <= pidx < len(b.projects):
        raise HTTPException(404, "unknown batch / project")
    p = b.projects[pidx]
    if p.files:
        written = [f.output_dir for f in p.files if f.status is Status.DONE and f.output_dir]
    else:
        written = [p.output_dir] if p.status is Status.DONE and p.output_dir else []
    if not written:
        raise HTTPException(409, "this project hasn't written any transcripts yet")
    return _open_folder(p.output_dir if p.output_dir in written else written[0])


def _open_folder(folder: str) -> dict:
    """Open a folder the server itself knows (a batch's, or one it exported into) in the file explorer."""
    if not Path(folder).is_dir():
        raise HTTPException(404, f"the folder {folder} no longer exists")
    try:
        _open_in_explorer(folder)
    except OSError as exc:
        raise HTTPException(500, f"the file explorer didn't open ({exc})")
    return {"opened": folder}


@router.put("/batch/{batch_id}/project/{pidx}/result", response_model=MergedOutput)
@router.put("/batch/{batch_id}/project/{pidx}/file/{fidx}/result", response_model=MergedOutput)
def save_batch_result(request: Request, batch_id: str, pidx: int, body: MergedOutput,
                      fidx: int | None = None) -> MergedOutput:
    """Replace a finished batch transcript with an edited one (the CLI / MCP `edit_lines`), so later
    reads and exports of it use the edits. The files the batch already wrote stay as they are."""
    _batch_item(request, batch_id, pidx, fidx).result = body
    return body


@router.post("/batch/{batch_id}/project/{pidx}/file/{fidx}/restart")
def restart_batch_file(request: Request, batch_id: str, pidx: int, fidx: int) -> dict:
    """Re-run one finished file. Queues it to run when the GPU frees up (or starts a worker if
    the batch is idle); only files that already finished can be restarted, and not while a
    canceled batch or project is still stopping."""
    batch = request.app.state.batches.get(batch_id)
    if batch is not None and stopping(batch):
        raise HTTPException(409, STOPPING)
    if batch is not None and 0 <= pidx < len(batch.projects) and canceling(batch, batch.projects[pidx]):
        raise HTTPException(409, "the project is still stopping; try again in a moment")
    if not request.app.state.batches.restart_file(batch_id, pidx, fidx):
        raise HTTPException(409, STOPPING if batch is not None and stopping(batch) else "cannot restart that file")
    return {"restarting": True}


@router.post("/batch/{batch_id}/retry", response_model=BatchStatusOut)
def retry_batch(request: Request, batch_id: str,
                body: RetryRequest | None = None) -> BatchStatusOut:
    """Re-run projects in a batch (default: all errored/canceled ones, and the projects that
    finished with an errored/canceled file, where only those files run again), reusing the same
    batch + its persisted run spec. Caching makes already-transcribed files instant. Refused while
    a canceled batch is still stopping (its rows still read running)."""
    batch = request.app.state.batches.get(batch_id)
    if batch is None:
        raise HTTPException(404, "unknown batch")
    if stopping(batch):
        raise HTTPException(409, STOPPING)
    if body and body.projects:
        indices = [i for i in body.projects if 0 <= i < len(batch.projects)]
    else:
        failed = (Status.ERROR, Status.CANCELED)
        indices = [i for i, p in enumerate(batch.projects)
                   if p.status in failed or (p.status is Status.DONE and any(f.status in failed for f in p.files))]
    if not indices:
        raise HTTPException(400, "nothing failed or canceled to retry")
    busy = [i for i in indices if batch.projects[i].status in (Status.RUNNING, Status.QUEUED)]
    if busy:
        p = batch.projects[busy[0]]
        raise HTTPException(409, f'project {busy[0] + 1} "{p.name}" is still {p.status.value}: '
                                 "wait for it to finish, or cancel it first")
    if not request.app.state.batches.retry(batch_id, indices):
        raise HTTPException(409, STOPPING if stopping(batch) else "batch cannot be retried")
    return _batch_out(batch)


# --- models: catalog, downloads, removal (Models tab) ----------------------------------

def _model_or_404(model_id: str) -> modelstore.ModelEntry:
    e = modelstore.get(model_id)
    if e is None:
        raise HTTPException(404, f"unknown model {model_id}")
    return e


@router.get("/models")
def list_models() -> dict:
    """Every model the app can use, whether it's on disk, any download in progress, and the hint for a
    Whisper model too big for this graphics card (transcribe.card_note)."""
    out, notes = [], card_notes()
    for e in modelstore.entries():
        d = modelstore.downloads.downloads.get(e.id)
        installed = modelstore.is_installed(e)
        out.append({"id": e.id, "kind": e.kind, "name": e.name, "size_mb": e.size_mb, "info": e.info,
                    "installed": installed,
                    "card_note": notes.get(e.id.partition(":")[2]) if e.kind == "whisper" else None,
                    "partial": not installed and modelstore.has_partial(e),   # Resume / Remove
                    "download": d.to_dict() if d else None})
    return {"active": modelstore.active_speech(), "models": out,
            "auto_portuguese": modelstore.pt_default(),
            "my_languages": modelstore.my_languages(),
            "pt_punctuation": modelstore.pt_punctuation(),
            "pt_model": modelstore.pt_model(),
            "working_folder": str(modelstore.working_folder()),
            "working_folder_default": str(modelstore.default_working_folder()),
            "working_folder_problem": leftovers.working_folder_problem(),
            "disk_free": modelstore.disk_free(),     # bytes, for the Download all warning
            # what each dropdown variant needs on disk, so the dropdowns can show the download size
            "variants": {"pt-PT": ["align:pt", f"whisper:{modelstore.portugal_model()}"]
                         + (["whisper:large-v3"] if modelstore.punctuation_pass() else []),
                         "pt-BR": ["align:pt"]}}


class AutoPortugueseIn(BaseModel):
    value: Literal["pt-PT", "pt-BR"] | None = None


@router.post("/settings/auto-portuguese")
def set_auto_portuguese(body: AutoPortugueseIn) -> dict:
    """What Auto-detect treats detected Portuguese as (saved across restarts)."""
    modelstore.set_pt_default(body.value)
    return {"auto_portuguese": body.value}


class MyLanguagesIn(BaseModel):
    value: list[str] = []


@router.post("/settings/my-languages")
def set_my_languages(body: MyLanguagesIn) -> dict:
    """The languages the user's recordings are in, as Whisper codes; empty = not set (saved across
    restarts). Auto-detect leans on them, see modelstore.my_languages."""
    bad = [c for c in body.value if not _known_language(c)]
    if bad:
        raise HTTPException(400, f"unknown language code {', '.join(bad)}")
    modelstore.set_my_languages(body.value)
    return {"my_languages": modelstore.my_languages()}


class PtPunctuationIn(BaseModel):
    value: bool


@router.post("/settings/pt-punctuation")
def set_pt_punctuation(body: PtPunctuationIn) -> dict:
    """Portugal runs: also run large-v3 for capitalization and punctuation (saved across restarts)."""
    modelstore.set_pt_punctuation(body.value)
    return {"pt_punctuation": body.value}


class PtModelIn(BaseModel):
    value: Literal["large-v3", "camoes"]


@router.post("/settings/pt-model")
def set_pt_model(body: PtModelIn) -> dict:
    """The Portugal model: what writes European Portuguese, large-v3 or CAMOES (saved across restarts)."""
    modelstore.set_pt_model(body.value)
    return {"pt_model": body.value}


class WorkingFolderIn(BaseModel):
    value: str | None = None


@router.post("/settings/working-folder")
def set_working_folder(request: Request, body: WorkingFolderIn) -> dict:
    """The folder the app keeps its working files in (saved across restarts); empty or None goes back
    to the default, refused when that can't be used. Also refused while a run or a model download is in
    progress: their files are in the folder in use. See app.leftovers."""
    state = request.app.state
    runs = _gpu_runs(state)
    if runs or any(d.active for d in list(modelstore.downloads.downloads.values())):
        what = "a model download" if not runs else "a Label Track run" if runs[0]["kind"] == "label_track" else f"a {runs[0]['kind']}"
        raise HTTPException(409, f"{what} is in progress and keeps its files in the working folder: "
                                 "change it once nothing is running")
    try:
        if body.value and body.value.strip():
            path = leftovers.check_working_folder(body.value)
        else:
            path = None
            leftovers.check_default_folder()
    except ValueError as e:
        raise HTTPException(400, str(e))
    modelstore.set_working_folder(path)
    with contextlib.suppress(leftovers.NoWorkingFolder):   # saved; a preview says what is wrong
        _uploads(state)                              # the page's own working files go there from now on
    return {"working_folder": str(modelstore.working_folder())}


@router.get("/settings/fillers")
def get_fillers() -> dict:
    """"Remove filler words": whether it is on, every language's list (the defaults where the user
    changed nothing), the defaults, and "Languages I use" (the lists a line of unknown language uses)."""
    return {"on": modelstore.remove_fillers(), "words": fillers.lists(modelstore.filler_words()),
            "defaults": fillers.DEFAULTS, "my_languages": modelstore.my_languages()}


class RemoveFillersIn(BaseModel):
    value: bool


@router.post("/settings/remove-fillers")
def set_remove_fillers(body: RemoveFillersIn) -> dict:
    """Leave filler words out of what is shown and exported (saved across restarts)."""
    modelstore.set_remove_fillers(body.value)
    return {"remove_fillers": body.value}


class FillerWordsIn(BaseModel):
    language: str
    words: list[str] | None = None     # None: back to the default list


@router.post("/settings/filler-words")
def set_filler_words(body: FillerWordsIn) -> dict:
    """Replace one language's filler word list (saved across restarts); words null puts back its default."""
    lang = modelstore.LANGUAGE_VARIANTS.get(body.language, body.language)
    if not _known_language(lang):
        raise HTTPException(400, f"unknown language code {body.language!r} (e.g. en, pt, de)")
    words = None
    if body.words is not None:
        words = []
        for w in body.words:
            if len(w.split()) > 1:
                raise HTTPException(400, f'"{w.strip()}" is more than one word: add one word at a time')
            n = fillers.normalize(w)
            if not n:
                raise HTTPException(400, f'"{w.strip()}" has no letters or digits in it')
            words.append(n)
    modelstore.set_filler_words(lang, words)
    return {"language": lang, "words": fillers.lists(modelstore.filler_words()).get(lang, [])}


@router.post("/models/{model_id}/download")
def download_model(model_id: str) -> dict:
    return modelstore.downloads.start(_model_or_404(model_id)).to_dict()


@router.post("/models/{model_id}/cancel")
def cancel_model_download(model_id: str) -> dict:
    """Stop a download; the partial file stays, so downloading again resumes it."""
    _model_or_404(model_id)
    return {"canceling": modelstore.downloads.cancel(model_id)}


@router.delete("/models/{model_id}")
def remove_model(request: Request, model_id: str) -> dict:
    e = _model_or_404(model_id)
    if model_id in (modelstore.active_speech(), f"whisper:{modelstore.active_whisper()}"):
        raise HTTPException(409, "that's the speech model in use; choose another one first")
    d = modelstore.downloads.downloads.get(model_id)
    if d and d.active:
        raise HTTPException(409, "cancel the download first")
    if e.kind in ("whisper", "speech") and any(r["kind"] == "benchmark" for r in _gpu_runs(request.app.state)):
        raise HTTPException(409, "a Benchmark is in progress and tests every downloaded speech model: "
                                 "cancel it or let it finish first")
    modelstore.remove(e)
    modelstore.downloads.downloads.pop(model_id, None)   # its "canceled" / "done" note went with the files
    return {"removed": True}


@router.post("/models/{model_id}/use")
def use_model(model_id: str) -> dict:
    """Make a downloaded speech model the one every run uses (saved across restarts): a Whisper
    model ("whisper:large-v3") or a model beside Whisper ("speech:parakeet-ultra")."""
    e = _model_or_404(model_id)
    if e.kind not in ("whisper", "speech"):
        raise HTTPException(400, "only speech models can be chosen")
    if not modelstore.is_installed(e):
        raise HTTPException(409, "download it first")
    try:
        if e.kind == "speech":
            modelstore.set_active_speech(model_id)
        else:
            modelstore.set_active_whisper(model_id.partition(":")[2])
    except ValueError as exc:                # a one-language model (used automatically for it)
        raise HTTPException(400, str(exc))
    unload_models()                          # free the old model's memory (ends an engine worker); the new one loads on next run
    return {"active": model_id}


class BenchRecordingIn(BaseModel):
    path: str
    track: int = 0                           # 0-based among the file's audio tracks
    language: str | None = None              # a language code (e.g. en, pt-PT); None = detect it
    text: str = ""                           # exactly what is said in it


class BenchmarkIn(BaseModel):
    recording: BenchRecordingIn | None = None   # this run only; None = the remembered one, if any


def _check_recording(rec: dict, need_text: bool) -> dict:
    """The recording as the Benchmark keeps it (its absolute path), or a refusal that says what is
    wrong: no such file, no audio in it, no such track, an unknown language, no text."""
    p = Path(rec["path"].strip().strip('"'))
    if not p.is_file():
        raise HTTPException(404, f"not a file: {rec['path']}")
    try:
        tracks = len(probe(p).tracks)
    except (subprocess.CalledProcessError, ValueError):
        tracks = 0
    if not tracks:
        raise HTTPException(400, f"no audio could be read from {p.name}")
    if not 0 <= rec["track"] < tracks:
        raise HTTPException(400, f"{p.name} has {tracks} audio track{'s' if tracks > 1 else ''}; "
                                 f"track {rec['track'] + 1} isn't one of them")
    if rec["language"] and not _known_language(rec["language"], variants=True):
        raise HTTPException(400, f"unknown language code {rec['language']!r} (e.g. en, pt-PT)")
    if need_text and not benchmark.tidy(rec["text"], rec["language"] or "xx"):
        raise HTTPException(409, f"the text of what is said in {p.name} is empty: paste it in first, "
                                 "or remove the recording")
    return {**rec, "path": os.path.abspath(p)}


def _recording_answer() -> dict:
    """The remembered recording, as the page shows it: whether it is still there, its length and
    number of audio tracks (both 0 when it isn't)."""
    rec = modelstore.bench_recording()
    if rec is None:
        return {"recording": None}
    p = Path(rec["path"])
    duration, tracks = 0.0, 0
    if p.is_file():
        try:
            source = probe(p)
            duration, tracks = source.duration, len(source.tracks)
        except (subprocess.CalledProcessError, ValueError):
            pass
    return {"recording": {**rec, "file": p.name, "found": p.is_file(), "duration": round(duration, 1), "tracks": tracks}}


@router.get("/benchmark/recording")
def get_bench_recording() -> dict:
    """The recording of their own the Benchmark also tests every model on (remembered across
    restarts), or {"recording": null}."""
    return _recording_answer()


@router.put("/benchmark/recording")
def set_bench_recording(body: BenchRecordingIn) -> dict:
    """Remember a recording for the Benchmark: its path, track, language and text (which may still be
    empty here: a run refuses it then)."""
    modelstore.set_bench_recording(_check_recording(body.model_dump(), need_text=False))
    return _recording_answer()


@router.delete("/benchmark/recording")
def clear_bench_recording() -> dict:
    """Forget the Benchmark's own recording: runs go back to the built-in test only."""
    modelstore.set_bench_recording(None)
    return {"recording": None}


@router.post("/benchmark", response_model=JobCreated)
def start_benchmark(request: Request, body: BenchmarkIn | None = None) -> JobCreated:
    """Time every downloaded speech model on the built-in test (the recording that ships with the
    app, else a sentence spoken by the Windows voice) and on the person's own recording: the one in
    the body, else the remembered one. A remembered one that is no longer there is left out, and the
    answer's notes say so. Job-based: poll /progress/{job_id}, then read /benchmark/{job_id}. A
    canceled or failed run keeps the models it timed before it stopped, and any run that timed one
    is kept in the history."""
    if not benchmark.downloaded():                # any speech model, Whisper or beside it
        raise HTTPException(409, "download a speech model first")
    rec = body.recording.model_dump() if body and body.recording else modelstore.bench_recording()
    if rec and (body and body.recording or Path(rec["path"]).is_file()):
        rec = _check_recording(rec, need_text=True)
    state = request.app.state
    job = state.jobs.create()
    run = state.benchmarks[job.id] = {"results": [], "info": {}}

    def work(progress):
        status, error = JobStatus.DONE, None
        try:
            return benchmark.run(progress, results=run["results"], recording=rec, info=run["info"])
        except JobCancelled:
            status = JobStatus.CANCELED
            raise
        except Exception as exc:
            status, error = JobStatus.ERROR, str(exc)
            raise
        finally:
            if run["results"]:                     # a run that timed a model is kept
                try:
                    benchmark.keep(_bench_answer(job, run, status, error, sort=False))
                except OSError as exc:
                    serverlog.log("benchmark", f"couldn't keep run {job.id} in the history: {serverlog.error_text(exc)}", "warning",
                                  exc=exc, console="out")

    state.jobs.run(job, work, on_pause=unload_models, what="Benchmark")
    return JobCreated(job_id=job.id)


def _bench_answer(job, run: dict, status, error, sort: bool = True) -> dict:
    info = run["info"]
    return {"id": job.id, "status": getattr(status, "value", status), "date": benchmark.now_iso(job.started_at),
            "elapsed_s": round(job.elapsed, 1), "error": error, "tests": info.get("tests", []),
            "expected": {t["test"]: t["said"] for t in info.get("tests", [])},
            "notes": info.get("notes", []), "skipped": info.get("skipped", []),
            "results": best_first(run["results"]) if sort else list(run["results"])}


@router.get("/benchmarks")
def benchmark_history() -> dict:
    """The kept Benchmark runs, newest first ("runs"), and the ids of history files that can't be
    read ("unreadable": damaged, or from a newer version of the app)."""
    runs, unreadable = benchmark.history()
    return {"runs": runs, "unreadable": unreadable}


@router.get("/benchmark/{job_id}")
def benchmark_result(request: Request, job_id: str) -> dict:
    """A Benchmark run: one going or finished since the server started, else one in the history."""
    job = request.app.state.jobs.get(job_id)
    if job is not None:
        if job_id not in request.app.state.benchmarks:      # a transcription's or Label Track's job
            raise HTTPException(404, f"{job_id} isn't a Benchmark run")
        run = request.app.state.benchmarks[job_id]
        if run is None:
            raise HTTPException(404, f"Benchmark run {job_id} was removed from the history")
        return _bench_answer(job, run, job.status, job.error)
    try:
        kept = benchmark.kept(job_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if kept is None:
        raise HTTPException(404, "unknown job: no Benchmark run has that id, running or in the history")
    kept.pop("version", None)
    return {**kept, "results": best_first(kept["results"])}


@router.delete("/benchmark/{job_id}")
def remove_benchmark(request: Request, job_id: str) -> dict:
    """Remove a run from the Benchmark history. Refused while it is still running."""
    state = request.app.state
    job = state.jobs.get(job_id)
    if job is not None and job_id in state.benchmarks and job.status in (JobStatus.PENDING, JobStatus.RUNNING):
        raise HTTPException(409, "it is still running: cancel it first")
    removed = benchmark.forget(job_id)
    if job is not None and state.benchmarks.get(job_id) is not None:
        state.benchmarks[job_id] = None
        removed = True
    if not removed:
        raise HTTPException(404, "unknown job: no Benchmark run has that id in the history")
    return {"removed": True}


def best_first(results: list[dict]) -> list[dict]:
    """The Benchmark's rows in the order the page shows by default: tests in the order they were run,
    and within each the fewest word errors first, the fastest first among equal ones. A new list, so
    a run still filling its own keeps going undisturbed."""
    tests = list(dict.fromkeys(r["test"] for r in results))
    return sorted(results, key=lambda r: (tests.index(r["test"]), *benchmark.rank(r)))


# --- the server log (#41) --------------------------------------------------------------

class ClientCall(BaseModel):
    """A command from the CLI or a tool call from the MCP server, sent by actions.call once it has
    ended. `args` never holds transcript text or speaker names (actions.LEFT_OUT)."""
    client: str                       # "cli", "mcp" or "script"
    action: str
    args: dict = {}
    outcome: str                      # "ok", "refused", "error" or "interrupted"
    error: str | None = None
    seconds: float = 0.0
    job: str | None = None
    debug: bool = False               # a poll (status, get_progress, get_batch)


@router.post("/log/client")
def log_client(body: ClientCall) -> dict:
    level = ("debug" if body.debug and body.outcome == "ok" else "error" if body.outcome == "error"
             else "warning" if body.outcome == "refused" else "info")
    message = f"{body.action}: {body.outcome} in {body.seconds:.2f} s" + (f": {body.error}" if body.error else "")
    serverlog.log(body.client, message, level, job=body.job,
                  details={"action": body.action, "args": body.args, "outcome": body.outcome, "seconds": body.seconds})
    return {"logged": True}


@router.get("/log")
def read_log(level: str | None = None, search: str | None = None, job: str | None = None,
             since: str | None = None, limit: int = 200, before: str | None = None,
             after: str | None = None) -> dict:
    """Entries of the server log that pass every filter, oldest first (serverlog.read): the newest
    `limit`, older ones with `before` (an entry's id), or with `after` the ones written since that
    entry (what the Log view asks for while it follows the log)."""
    try:
        return serverlog.read(level=level, search=search, job=job, since=since, limit=limit,
                              before=before, after=after)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/log/runs")
def log_runs() -> list[dict]:
    """The latest runs in the log, newest first: job (its id), time and message (what started)."""
    return serverlog.runs()


@router.get("/log/download")
def download_log() -> StreamingResponse:
    """Every log file, oldest entry first, as one text file (the Log view's Download all)."""
    name = f"whispermerger-log-{time.strftime('%Y-%m-%d_%H-%M')}.txt"
    return StreamingResponse(serverlog.all_as_text(), media_type="text/plain; charset=utf-8",
                             headers=_attachment(name))
