"""In-process job registry + progress (PRD §11.1.5: start a job, poll progress, get result).

Single-user local app, so no Celery/Redis — one background thread per job, polled over HTTP.
WhisperX transcription is blocking/GPU-bound, so a thread (not asyncio) is the right fit.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from . import modelstore, serverlog
from .language_check import sentence
from .transcribe import asking, cache_tally, cancel_asked, card_warnings, hearing, holding_gpu_turn, reused_since
from .models import MergedOutput


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELED = "canceled"


class JobCancelled(Exception):
    """Raised through the progress callback when a job cancel is requested. Its text, if any, is
    the job's message (see canceled_message)."""


def fmt_duration(seconds: float) -> str:
    """A duration as the app shows it everywhere: "42s", "8m 12s", "1h 05m 12s" (whole seconds)."""
    s = int(round(seconds or 0))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}h {m:02d}m {sec:02d}s" if h else f"{m}m {sec:02d}s" if m else f"{s}s"


def canceled_message(transcribed: int = 0, tracks: int = 0, unit: str = "track") -> str:
    """"canceled", and how far the run got when some of its tracks (Label Track: speakers) were
    transcribed first. Nothing of it is written, but every finished one is in the cache, so running
    it again reuses them."""
    if not transcribed:
        return "canceled"
    return f"canceled · {transcribed} of {tracks} {unit}{'s' if tracks != 1 else ''} transcribed, kept for a retry"


WAITING_ANSWER = "waiting for your answer"       # status line while a run has a question for the user

# A pipeline reports progress through this callback: fraction in [0,1], a status message, and
# optionally where the current step ends (step_end, see Job.step_end).
ProgressCb = Callable[..., None]


@dataclass
class Job:
    id: str
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    # Where the step the job is in ends, as a fraction like `progress` (never below it): a track's
    # transcription, its word timing, the merge. The page glides the bar up to it between figures.
    step_end: float = 0.0
    message: str = ""
    result: Optional[MergedOutput] = None
    error: Optional[str] = None
    reused: bool = False                          # every track came from the cache
    label_track: bool = False                     # a Label Track run (GET /api/gpu names its kind)
    language: str = ""                            # what Auto-detect chose, e.g. "English 97%"
    question: Optional[dict] = None               # what the job is waiting for the user to answer
    gpu_warning: Optional[str] = None             # other programs hold so much of the card that this run is squeezed
    gpu_blocked: Optional[bool] = None            # another program's computing nearly stops it: now, before (False), never (None); see transcribe.run_warning
    gpu_released_at_end: bool = False             # the run unloaded its models when it ended, for those programs
    started_at: float = 0.0
    finished_at: float = 0.0
    paused: bool = False
    gpu_freed: bool = False                       # the GPU has actually been released (worker parked)
    paused_total: float = 0.0                     # total wall time spent paused (excluded from elapsed)
    pause_started: float = 0.0                    # start of the current pause, 0 when running
    heard: list[dict] = field(default_factory=list, repr=False)   # what transcribe.hearing reported so far
    _thread: Optional[threading.Thread] = field(default=None, repr=False)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _wake: threading.Event = field(default_factory=threading.Event, repr=False)
    _on_pause: Optional[Callable[[], None]] = field(default=None, repr=False)
    _answers: dict = field(default_factory=dict, repr=False)   # detected language -> (choice, language)

    def cancel(self) -> None:
        """Request cancellation; takes effect at the next progress checkpoint (stage boundary), or
        between the small groups of audio speech detection works in. An audio extraction in progress and
        a model beside Whisper stop at once (see cancel_requested)."""
        self._cancel.set()
        self._wake.set()                          # wake a paused job so it can unwind

    def cancel_requested(self) -> bool:
        """Whether a cancel was asked, without stopping for a pause as the progress checkpoint does:
        what a running audio extraction, speech detection and a model beside Whisper ask, so a cancel ends
        them and a pause waits for them."""
        return self._cancel.is_set()

    def pause(self) -> None:
        """Request a pause; takes effect at the next progress checkpoint outside the GPU turn (the
        track being transcribed finishes first), then the GPU is freed and the clock stops until
        resume()."""
        self.paused = True

    def resume(self) -> None:
        self.paused = False
        self._wake.set()

    def _park(self, waiting: Callable[[], bool], message: str) -> None:
        """Wait here, on the worker thread, while `waiting()`: GPU freed, clock stopped. A cancel
        ends the wait too."""
        if self._on_pause:
            self._on_pause()                      # free the GPU (runs on the worker thread)
        self.gpu_freed = True
        self.pause_started = time.time()
        self.message = message
        while waiting() and not self._cancel.is_set():
            self._wake.wait()
            self._wake.clear()
        if self.pause_started:                    # bank the paused gap so elapsed excludes it
            self.paused_total += time.time() - self.pause_started
            self.pause_started = 0.0
        self.gpu_freed = False

    def ask(self, question: dict) -> tuple:
        """Stop and ask the user (called on the worker thread, see transcribe.asking): the job waits
        as if paused until answer() or cancel(). A later track of this job with the same detected
        language reuses the answer."""
        key = question["language"]
        if key not in self._answers:
            before = self.message
            self.question = question
            self._park(lambda: key not in self._answers, f"{WAITING_ANSWER}: {question['text']}")
            self.question = None
            if self._cancel.is_set():
                raise JobCancelled()
            self.message = before
        return self._answers[key]

    def answer(self, choice: str, language: Optional[str] = None) -> bool:
        """The user's answer to the pending question. False if the job isn't asking."""
        q = self.question
        if q is None:
            return False
        self._answers[q["language"]] = (choice, language)
        self._wake.set()
        return True

    def _set_progress(self, fraction: float, message: str, step_end: Optional[float] = None) -> None:
        """`step_end`: where the step now under way ends; None keeps the one before."""
        # Never parks inside the GPU turn: the pause waits for the end of the track (see holding_gpu_turn).
        if self.paused and not self._cancel.is_set() and not holding_gpu_turn():
            self._park(lambda: self.paused, "paused · GPU released")
        if self._cancel.is_set():
            # What this report brings was reached before the cancel (a track that ended meanwhile, say),
            # and the canceled message counts it, so the bar does too.
            self.progress = max(self.progress, min(1.0, fraction))
            raise JobCancelled()
        self.progress = max(0.0, min(1.0, fraction))
        if step_end is not None:
            self.step_end = min(1.0, step_end)
        self.step_end = max(self.step_end, self.progress)
        self.message = message

    @property
    def language_warning(self) -> Optional[str]:
        """The wrong-language warning, from the first track that sounds like another language on; once
        done, the transcript's own (it follows renamed and removed speakers)."""
        return self.result.language_warning() if isinstance(self.result, MergedOutput) else sentence(self.heard)

    @property
    def elapsed(self) -> float:
        """Total wall time across all stages (extraction + transcription + merge), minus any time
        spent paused (the GPU is idle then, so it would otherwise inflate the reported duration)."""
        if not self.started_at:
            return 0.0
        end = self.finished_at or time.time()
        ongoing = (time.time() - self.pause_started) if self.pause_started else 0.0
        return max(0.0, end - self.started_at - self.paused_total - ongoing)


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self) -> Job:
        job = Job(id=uuid.uuid4().hex)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    def run(self, job: Job, work: Callable[[ProgressCb], MergedOutput],
            *, on_pause: Optional[Callable[[], None]] = None,
            on_end: Optional[Callable[[Job], None]] = None, what: str = "run") -> None:
        """Run `work` in a background thread, streaming progress into the job. `on_pause` (if given)
        runs on the worker thread when the job parks on a pause — used to free the GPU. `on_end` (if
        given) runs on it once the work has ended, done, canceled or failed, while the job still
        reads running, so whatever it does is in place when the job reads ended: it frees the card
        for another program (routes.api.release_after_run). An error in it never fails the job.
        `what`: the run as the server log names it when it starts (its kind, files and tracks); every
        entry written while it runs carries its id."""
        job._on_pause = on_pause

        def end(status: JobStatus, message: Optional[str] = None) -> None:
            """`message` comes with the status, after on_end: "done in 1m 04s" on a run that still reads
            running got the page's own time after it for as long as the models took to unload."""
            if on_end:
                try:
                    on_end(job)
                except Exception as exc:
                    serverlog.log("run", f"freeing the card after the run failed: {serverlog.error_text(exc)}", "error", exc=exc, console="err")
            if message is not None:
                job.message = message
            job.status = status

        def _target() -> None:
            with serverlog.run(job.id):
                _work()

        def _work() -> None:
            serverlog.log("run", f"{what} started")
            job.started_at = time.time()
            job.status = JobStatus.RUNNING
            tally = cache_tally()
            try:
                # A model download inside the work reports on the job's progress line; that same
                # call is the pause/cancel checkpoint, so Cancel also stops the download.
                # A download is a step of its own with no share of the bar: the bar holds while it runs.
                with modelstore.reporting(lambda msg: job._set_progress(job.progress, msg, job.progress)), \
                        asking(job.ask), hearing(job.heard.append), cancel_asked(job.cancel_requested), \
                        card_warnings(lambda w: setattr(job, "gpu_warning", w), lambda on: setattr(job, "gpu_blocked", on)):
                    job.result = work(job._set_progress)
                job.finished_at = time.time()
                job.progress = job.step_end = 1.0
                job.reused = reused_since(tally)
                job.language = job.result.language_note() if isinstance(job.result, MergedOutput) else ""
                message = ("reused saved result" if job.reused else f"done in {fmt_duration(job.elapsed)}") \
                    + (f" · {job.language}" if job.language else "")
                if isinstance(job.result, MergedOutput) and (left_out := job.result.left_out_note()):
                    message += f" · {left_out}"
                end(JobStatus.DONE, message)
                serverlog.log("run", f"{what}: {job.message}")
            except JobCancelled as exc:  # cooperative cancel at a stage boundary
                job.finished_at = time.time()
                end(JobStatus.CANCELED, str(exc) or canceled_message())
                serverlog.log("run", f"{what}: {job.message} after {fmt_duration(job.elapsed)}")
            except Exception as exc:  # surface failure via the job, not a crashed thread
                # the job keeps the message; the log the whole story
                serverlog.log("run", f"{what} failed after {fmt_duration(time.time() - job.started_at)}: {serverlog.error_text(exc)}",
                              "error", exc=exc, console="err")
                job.finished_at = time.time()
                job.error = str(exc)
                end(JobStatus.ERROR)

        job._thread = threading.Thread(target=_target, daemon=True)
        job._thread.start()
