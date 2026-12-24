"""Speech models beside Whisper (modelstore.ENGINE_MODELS), run in the engine worker (app.engine_worker).

One worker process runs one model. It is ended on every model change and every unload, never reused
for another model: the engine's own close() kept about 2 GB on the card after a model change, while
ending the process gives all of it back within 1 s (spike, 2026-12-05). A new worker starts in about
0.5 s. The same model can run any number of pieces and tracks in one worker.

EngineModel.transcribe takes the pieces WhisperX's voice detection cut (30 s or less) and returns
WhisperX's shape, {"segments": [{"text", "start", "end"}], "language"}, so word timing and everything
after it stay as they are.

Graphics memory: running out gives no error on this engine. Windows moves what doesn't fit into
system memory and the run gets 6 to 29 times slower. So the batch is fitted before the model loads
(fit_batch, from each model's measured peaks and the whole card's free memory), and while the worker
lives, a watch reads its "shared" graphics memory, where that overflow shows up (normally at most
110 MiB). Past SPILL_LIMIT_MIB it ends the worker and the run stops with the same message as a batch
that doesn't fit: "needs about X GB free on the graphics card, Y GB is free; close other programs
using it". Phonon runs on the processor and needs neither.
"""

from __future__ import annotations

import collections
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import NO_WINDOW, modelstore, serverlog
from .engine_worker import process_gpu_mib

BACKEND_DIR = Path(__file__).resolve().parent.parent
BATCHES = (8, 4, 1)          # the batch sizes measured (modelstore's gpu_peak_mib); largest first
# Added to each measured peak: the whole card rose by up to 0.36 GB more than the worker's own peak in
# the spike's runs (other programs moving in between, or memory the counter doesn't show). And only
# batch 1, 4 and 8 were measured, while a track's last group can be any size from 1 to 7: Qwen3-ASR
# 1.7B at batch 2 peaked at 4,328 MiB, 392 MiB above its highest measured peak (2026-12-05).
MARGIN_GB = 0.6
# Room kept for one word-timing model (transcribe.ALIGN_MODEL_GB): it loads after the text is
# written and stays on the card. A run without word timing passes reserve_gb=0.
ALIGN_RESERVE_GB = 1.3
SPILL_LIMIT_MIB = 500        # the worker's "shared" graphics memory past this = it ran out of room
WATCH_EVERY_S = 0.25         # how often the watch reads the worker's memory
SETTLE_S = 1.0               # after ending a spilled worker: time for the card to free its memory
START_TIMEOUT_S = 60         # worker start to "ready" (Python, numpy, the Vulkan device)


class EngineError(RuntimeError):
    """The engine failed: it couldn't start or load, or the worker stopped."""


class EngineMemoryError(EngineError):
    """Not enough free graphics memory for the model."""
    card_warning: Optional[str] = None   # from load_model: the busy-card warning, when other programs hold the memory it lacks


class EngineCanceled(EngineError):
    """The run was canceled (cancel() ended the worker)."""


def need_gb(key: str, batch: int) -> float:
    """Free graphics memory model `key` needs at `batch`, in GB: the highest peak measured at that
    batch size or a smaller one (the last group of a track can be smaller than the batch), plus
    MARGIN_GB. 0 for a model that runs on the processor."""
    peaks = modelstore.ENGINE_MODELS[key].get("gpu_peak_mib")
    if not peaks:
        return 0.0
    return max(mib for b, mib in peaks.items() if b <= batch) * 2**20 / 1e9 + MARGIN_GB


def memory_message(key: str, free_gb: Optional[float], reserve_gb: float = ALIGN_RESERVE_GB,
                   need: Optional[float] = None) -> str:
    """"<model> needs about X GB free on the graphics card, Y GB is free; close other programs using
    it". X is `need` (default: the need at one piece at a time) plus `reserve_gb`, rounded up to two
    decimals, and Y is rounded down, so a need above the free memory never reads as the same number
    (rounded to one decimal, 2.83 needed with 2.81 free read "2.8 GB, 2.8 GB")."""
    need = (need_gb(key, min(BATCHES)) if need is None else need) + reserve_gb
    free = "an unknown amount" if free_gb is None else f"{math.floor(max(free_gb, 0) * 100 + 1e-9) / 100:.2f} GB"
    return (f"{modelstore.ENGINE_MODELS[key]['label']} needs about {math.ceil(need * 100 - 1e-9) / 100:.2f} GB "
            f"free on the graphics card, {free} is free; close other programs using it")


def fit_batch(key: str, free_gb: Optional[float], reserve_gb: float = ALIGN_RESERVE_GB) -> int:
    """The largest batch (8, 4, 1) whose need, plus `reserve_gb` kept for word timing, fits in
    `free_gb` (the whole card's free memory, read before the worker starts). None (can't be read):
    the largest, and the spill watch guards it. Raises EngineMemoryError when even the smallest need
    doesn't fit. Always 1 for a model on the processor (it takes one piece at a time)."""
    if not modelstore.ENGINE_MODELS[key].get("gpu_peak_mib"):
        return 1
    if free_gb is None:
        return BATCHES[0]
    for b in BATCHES:
        if need_gb(key, b) + reserve_gb <= free_gb:
            return b
    raise EngineMemoryError(memory_message(key, free_gb, reserve_gb))


def model_file(key: str) -> str:
    """The downloaded model to load: the GGUF file in the Hugging Face cache at the pinned revision,
    or Phonon's unpacked folder. Raises EngineError when it isn't downloaded."""
    e = modelstore.speech_entry(key)
    if not modelstore.is_installed(e):
        raise EngineError(f"{e.name} isn't downloaded")
    if e.info["engine"] == "phonon":
        return str(modelstore._phonon_dir(e))
    from huggingface_hub import try_to_load_from_cache
    return try_to_load_from_cache(e.repo, e.file, revision=e.revision)


def _card_free_gb() -> Optional[float]:
    from .transcribe import _card_free_gb
    return _card_free_gb()


def _end_process(pid: Optional[int]) -> None:
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)       # Windows: TerminateProcess, at once
        except OSError:
            pass                               # already gone


class EngineModel:
    """One model in one worker process. load() fits the batch, starts the worker and loads the model;
    transcribe() runs pieces; close() ends the worker; cancel() ends it at once from any thread.

    `file` overrides where the model is read from (default: the app's download, model_file).
    `engine` overrides the worker's engine (default: the catalogue's; the tests pass a stand-in)."""

    def __init__(self, key: str, file: Optional[str] = None, engine: Optional[str] = None):
        self.key = key
        self.meta = modelstore.ENGINE_MODELS[key]
        self.file = file
        self.engine = engine or self.meta["engine"]
        self.on_gpu = self.meta["device"] == "gpu"
        self.batch = 1
        self.proc: Optional[subprocess.Popen] = None
        self.pid: Optional[int] = None     # the worker's own process id (Popen's is the venv launcher's)
        self.start_mib: Optional[int] = None   # the worker's memory once started, before the model loads
        self.load_s: Optional[float] = None
        self.peak = {"dedicated_mib": 0, "shared_mib": 0}   # highest the watch saw while the worker lived
        self._canceled = False
        self._timed_out = False
        self._spill: Optional[int] = None  # the shared figure that ended the worker
        self._free_after_spill: Optional[float] = None
        self._reserve_gb = ALIGN_RESERVE_GB
        self.free_gb: Optional[float] = None   # the card's free memory the batch was fitted to
        self.others_gb: Optional[float] = None # other programs' memory then (transcribe.card_others_gb)
        self.card_warning: Optional[str] = None   # other programs squeezed the batch (transcribe.busy_card_warning)
        self._stderr: collections.deque = collections.deque(maxlen=20)
        self._lock = threading.Lock()      # one command at a time
        self.run_id: Optional[str] = None  # the run that last loaded or used it: the spill watch's entries name it

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # --- start and load -------------------------------------------------------------------------

    def load(self, reserve_gb: float = ALIGN_RESERVE_GB,
             started: Optional[Callable[["EngineModel"], None]] = None) -> "EngineModel":
        """Fit the batch to the card's free memory, then start the worker and load the model.
        `started(self)` is called once the worker is up (its pid known), just before the model loads:
        the Benchmark times the load and reads the worker's memory from there.
        Raises EngineMemoryError (nothing started) when even the smallest batch doesn't fit, and
        EngineError when the model isn't downloaded or doesn't load."""
        self._reserve_gb = reserve_gb
        self.run_id = serverlog.current_run()
        file = self.file or model_file(self.key)
        if self.on_gpu:
            self.free_gb = _card_free_gb()
            from .transcribe import card_others_gb, fit_warning
            self.others_gb = card_others_gb(self.free_gb)
            self.card_warning = fit_warning(self.free_gb, self.others_gb,
                                            lambda free: fit_batch(self.key, free, reserve_gb))
            self.batch = fit_batch(self.key, self.free_gb, reserve_gb)
            if self.card_warning:
                serverlog.log("engine", f"{self.key}: batch size {self.batch}: {self.card_warning}", "warning",
                              console="out")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "app.engine_worker", self.engine], cwd=str(BACKEND_DIR),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self._drain = threading.Thread(target=self._drain_stderr, daemon=True)
        self._drain.start()
        try:
            ready = self._read(timeout=START_TIMEOUT_S)
            if not ready.get("ok"):
                raise EngineError(f"the speech engine didn't start: {ready.get('error')}")
            self.pid, self.start_mib = ready["pid"], ready.get("dedicated_mib")
            if self.on_gpu:
                self._watcher = threading.Thread(target=self._watch, daemon=True)
                self._watcher.start()
            if started:
                started(self)
            cache = str(modelstore.fermion_dir()) if self.engine == "phonon" else None
            ans = self._ask({"cmd": "load", "file": file, "cache": cache})
            if not ans.get("ok"):
                raise EngineError(f"couldn't load {self.meta['label']}: {ans.get('error')}")
            self.load_s = ans["load_s"]
        except BaseException:
            self.cancel()
            raise
        return self

    def fits_with(self, reserve_gb: float) -> bool:
        """Whether the running worker's batch still fits with `reserve_gb` kept, by the free memory it
        was fitted to: a worker started for a run without word timing, asked for a run with it."""
        if reserve_gb <= self._reserve_gb or not self.on_gpu:
            return True
        try:
            return fit_batch(self.key, self.free_gb, reserve_gb) == self.batch
        except EngineMemoryError:
            return False

    def card_moved(self) -> bool:
        """Whether the card changed since the batch was fitted so that a fresh load would fit it
        differently (transcribe.card_moved), with the word-timing room this fit kept. One step down
        (8 to 4) loads again: a step halves the batch, and MARGIN_GB is already spoken for."""
        if not self.on_gpu:
            return False
        from .transcribe import card_moved
        return card_moved(self.key, self.free_gb, self.others_gb, self.batch, self.card_warning,
                          lambda free: fit_batch(self.key, free, self._reserve_gb), free_now=_card_free_gb())

    def busy_now(self) -> Optional[str]:
        """Whether other programs squeeze this model now (transcribe.busy_now), with the word-timing
        room its fit kept."""
        from .transcribe import busy_now
        return busy_now(self.free_gb, self.others_gb, lambda free: fit_batch(self.key, free, self._reserve_gb),
                        free_now=_card_free_gb())

    def _spill_need_gb(self) -> float:
        """What a worker the spill watch ended needs, without the word-timing room: what it reached on
        the card and in system memory together, plus MARGIN_GB, and never less than the measured need
        at one piece. The free memory beside it is read once the worker has ended, without it, the
        same way as the need, so the message never names more free memory than needed (with the
        measured need alone it read "needs about 2.8 GB …, 3.3 GB is free" after a worker reached 4.2 GB,
        2026-12-09)."""
        reached = (self.peak["dedicated_mib"] + self.peak["shared_mib"]) * 2**20 / 1e9 + MARGIN_GB
        return max(need_gb(self.key, min(BATCHES)), reached)

    def _drain_stderr(self) -> None:
        for line in iter(self.proc.stderr.readline, b""):
            self._stderr.append(line.decode("utf-8", "replace").rstrip())

    # --- talking to the worker ------------------------------------------------------------------

    def _read(self, timeout: Optional[float] = None) -> dict:
        """The worker's next answer. An ended worker raises: EngineCanceled after cancel(),
        EngineMemoryError after the spill watch ended it, EngineError when it stopped by itself."""
        if timeout is not None:                   # only the start waits with a limit
            timer = threading.Timer(timeout, self._start_timed_out)
            timer.start()
        try:
            line = self.proc.stdout.readline()
        finally:
            if timeout is not None:
                timer.cancel()
        if line:
            return json.loads(line)
        self._ended()

    def _start_timed_out(self) -> None:
        self._timed_out = True
        self._kill()

    def _ended(self):
        """Raise the reason the worker is gone."""
        try:
            code = self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            code = None
        self._drain.join(timeout=1)               # its last words, if any
        if self._timed_out:
            raise EngineError(f"the speech engine didn't start within {START_TIMEOUT_S} s")
        if self._spill is not None:
            self._watcher.join(timeout=SETTLE_S + 15)   # it reads the free memory once the card freed ours
            raise EngineMemoryError(memory_message(self.key, self._free_after_spill, self._reserve_gb,
                                                   need=self._spill_need_gb()))
        if self._canceled:
            raise EngineCanceled("canceled")
        last = next((s for s in reversed(self._stderr) if s.strip()), "")
        raise EngineError(f"the speech engine stopped unexpectedly (exit code {code})"
                          + (f": {last[:300]}" if last else ""))

    def _ask(self, msg: dict, raw: bytes = b"") -> dict:
        with self._lock:
            if not self.alive:
                self._ended()
            try:
                self.proc.stdin.write(json.dumps(msg).encode() + b"\n" + raw)
                self.proc.stdin.flush()
            except OSError:
                self._ended()
            return self._read()

    # --- running ----------------------------------------------------------------------------------

    def transcribe(self, pieces: list[dict], language: Optional[str] = None, batch: Optional[int] = None,
                   progress: Optional[Callable[[float], None]] = None) -> dict:
        """Write the text of `pieces` ({"start", "end", "audio"}: seconds in the track, and 16 kHz mono
        float32 samples), `batch` at a time (default: the fitted one). `language` is passed to the
        model, except to an English-only one or Phonon, which take none. `progress(share done)` is
        called after each group. Returns {"segments": [{"text", "start", "end"}], "language"} (the
        given language, else the one the engine reported), plus "engine_errors" when the engine cut
        pieces short: [{"piece", "error"}], their text kept as far as it got (a repetition or length
        stop)."""
        import numpy as np
        self.run_id = serverlog.current_run()
        lang = None if self.meta["english_only"] or self.meta["engine"] == "phonon" else language
        batch = max(1, batch or self.batch)
        segments, errors, reported = [], [], None
        for g in range(0, len(pieces), batch):
            group = pieces[g:g + batch]
            pcms = [np.ascontiguousarray(p["audio"], dtype=np.float32) for p in group]
            ans = self._ask({"cmd": "run", "language": lang, "pieces": [len(x) for x in pcms]},
                            b"".join(x.tobytes() for x in pcms))
            if not ans.get("ok"):
                raise EngineError(f"{self.meta['label']} failed: {ans.get('error')}")
            for i, (p, r) in enumerate(zip(group, ans["results"])):
                segments.append({"text": r["text"].strip(), "start": round(p["start"], 3),
                                 "end": round(p["end"], 3)})
                if r.get("error"):
                    errors.append({"piece": g + i, "error": r["error"]})
                reported = reported or r.get("language")
            if progress:
                progress((g + len(group)) / len(pieces))
        out = {"segments": segments, "language": language or reported}
        if errors:
            out["engine_errors"] = errors
        return out

    def memory(self) -> dict:
        """The worker's own graphics memory: {"pid", "dedicated_mib", "shared_mib"}."""
        ans = self._ask({"cmd": "memory"})
        return {k: ans.get(k) for k in ("pid", "dedicated_mib", "shared_mib")}

    def _watch(self) -> None:
        """While the worker lives: keep its memory peaks, and end it when it spills."""
        while self.alive:
            m = process_gpu_mib(self.pid)
            for k in self.peak:
                if m.get(k) is not None:
                    self.peak[k] = max(self.peak[k], m[k])
            if (m.get("shared_mib") or 0) > SPILL_LIMIT_MIB and self.alive:
                self._spill = m["shared_mib"]
                serverlog.log("engine", f"{self.key} spilled {m['shared_mib']} MiB into system memory; ending it",
                              "warning", job=self.run_id, console="out")   # this thread runs for no run
                self._kill()
                time.sleep(SETTLE_S)
                self._free_after_spill = _card_free_gb()
                return
            time.sleep(WATCH_EVERY_S)

    # --- ending -----------------------------------------------------------------------------------

    def _kill(self) -> None:
        """End the worker at once: its own process first (ending the launcher may leave it running),
        then the launcher. Closing its stdin would end it too, a moment later."""
        _end_process(self.pid)
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
            try:
                self.proc.stdin.close()
            except OSError:
                pass

    def cancel(self) -> None:
        """End the worker at once (from any thread); a run in progress raises EngineCanceled."""
        self._canceled = True
        self._kill()
        if self.proc is not None:
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def close(self) -> None:
        """End the worker: ask it to close the model and exit; end it if it hasn't within 5 s."""
        if not self.alive:
            return
        self._canceled = True                     # a run on another thread stops as canceled
        try:
            self.proc.stdin.write(b'{"cmd": "close"}\n')
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self._kill()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# --- the one model loaded ---------------------------------------------------------------------------

_current: Optional[EngineModel] = None
_current_lock = threading.Lock()


def load_model(key: str, file: Optional[str] = None, engine: Optional[str] = None,
               reserve_gb: float = ALIGN_RESERVE_GB,
               started: Optional[Callable[[EngineModel], None]] = None) -> EngineModel:
    """The loaded model `key`: the running one if it is that model, its worker lives and its batch
    fits with `reserve_gb` kept, else a new worker, after the one before has ended. So a worker
    started without room for word timing starts again, fitted with it, for a track with word timing
    on, when that room changes its batch (or no longer fits): the worker keeps the memory of the
    batch it ran. `started`: see EngineModel.load (not called when the running one is returned)."""
    global _current
    with _current_lock:
        if _current is not None and _current.key == key and _current.alive and _current.fits_with(reserve_gb):
            return _current
        if _current is not None:
            if _current.key == key and _current.alive:      # its batch doesn't fit with the room kept
                serverlog.log("engine", f"{key}: loading again with room for word timing (batch size "
                                        f"{_current.batch} was fitted without it)", console="out")
            _current.close()
            _current = None
        # Known from the start, so status counts the worker's memory while the model loads (seconds)
        model = _current = EngineModel(key, file, engine)
        began = time.perf_counter()
        try:
            model.load(reserve_gb, started)
            serverlog.log("engine", f"loaded {key} in {time.perf_counter() - began:.1f} s (batch size {model.batch})")
            return model
        except BaseException as exc:
            _current = None
            if isinstance(exc, EngineMemoryError):
                exc.card_warning = model.card_warning
            raise


def loaded() -> Optional[EngineModel]:
    """The model loaded now, or None."""
    m = _current
    return m if m is not None and m.alive else None


def unload() -> bool:
    """End the worker, if one is running; whether one was."""
    global _current
    with _current_lock:
        m, _current = _current, None
    was = m is not None and m.alive
    if m is not None:
        m.close()
    return was


def cancel() -> None:
    """End the running worker at once: a run in progress raises EngineCanceled."""
    m = _current
    if m is not None:
        m.cancel()
