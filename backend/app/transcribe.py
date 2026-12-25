"""WhisperX wrapper — the chosen Whisper model (large-v3 by default) + wav2vec2 forced alignment (FR-TR-1/2/3).

float16, VAD on (WhisperX strips silence at transcription), cache-aware (§8.8). This is the
only GPU-touching module. whisperx is imported lazily so the rest of the package imports
without it installed (e.g. for the GPU-independent tests).

Output shape matches what merge.py consumes:
    {"language": "en", "segments": [{"start","end","text","words":[{word,start,end}]}]}
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import subprocess
import sys
import threading
import time
import weakref
from contextlib import contextmanager, nullcontext, suppress
from functools import lru_cache, partial
from pathlib import Path
from typing import Callable, Iterator, Optional

from .cache import Cache, cache_key, file_sha256
from . import NO_WINDOW, card_load, language_check, modelstore, serverlog
from .modelstore import EXTRA_ALIGN_MODELS   # extra word-timing models (e.g. Swedish)
from .punctmerge import merge_punctuation


def _ensure_cuda_dlls() -> None:
    """ctranslate2 4.4.0 needs the cuDNN 8 / cuBLAS / nvRTC DLLs on the Windows search
    path. torch bundles cuDNN 9, so we install the cu12 cuDNN-8 wheels and register their
    bin dirs here. No-op off Windows or if the packages aren't present (no-GPU test imports)."""
    if not hasattr(os, "add_dll_directory"):
        return
    for pkg in ("nvidia.cudnn", "nvidia.cublas", "nvidia.cuda_nvrtc"):
        spec = importlib.util.find_spec(pkg)
        if spec and spec.submodule_search_locations:
            bin_dir = Path(spec.submodule_search_locations[0]) / "bin"
            if bin_dir.is_dir():
                os.add_dll_directory(str(bin_dir))
                # ctranslate2's native loader resolves cuDNN transitively via PATH,
                # which add_dll_directory alone doesn't cover.
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


_ensure_cuda_dlls()

COMPUTE_TYPE = "float16"
DEVICE = "cuda"
# Transcription batch size (WhisperX batched inference). Higher = more GPU throughput per pass,
# at the cost of VRAM. 16 is safe on 12 GB / large-v3 fp16; bump (24, 32) and validate no OOM on
# a real run. Not part of cache_key, so changing it never busts the cache. The text is nearly but
# not always the same at every batch size: on a 9-minute European Portuguese piece, batch 1 left out
# 2 of 1,593 words and split one sentence in two against batch 15, while two batch-15 runs matched
# exactly (2026-12-08). A track cached at a small batch (another program holding the card) keeps
# that text until Clear cache.
BATCH_SIZE = int(os.environ.get("WHISPERMERGER_BATCH_SIZE", "16"))
# The batch size actually used is BATCH_SIZE or less: whatever fits the VRAM left once the model is
# loaded (#37). Measured on a 3080 Ti, 2026-11-09: on top of the loaded model a batch needs at most
# ~0.4 GB per item (large-v3 at 16: 5.8 GB, at 4: 0.6 GB). A batch that doesn't fit spills into
# system memory and runs 4x+ slower, while a smaller one costs far less (8: +22%, 4: +77%). On a free
# 12 GB card this picks 14; with another app holding VRAM it shrinks instead of spilling.
GB_PER_BATCH_ITEM = 0.37          # measured 0.36 at 16 (less per item at smaller batches)
# Left for ~0.6 GB the speech model takes on its first run, after free VRAM was read. The free VRAM
# is the whole card's (see _card_free_gb), so the desktop and other apps are already out of it. On a
# free 12 GB card this picks 14, the size that ran without spilling (16 spilled 0.4-0.7 GB once the
# word-timing model was in and ran ~2x slower, CAMOES and large-v3 alike, 2026-11-09).
VRAM_MARGIN_GB = 0.6
# Without nvidia-smi, PyTorch's free VRAM less this: on a free card it read 0.3 GB more than
# nvidia-smi (7.6 against 7.3 GB with large-v3 loaded, 2026-12-05), so the batch comes out the same.
TORCH_READING_EXTRA_GB = 0.3
# The word-timing model loads after the speech model and stays on the GPU (one at a time, see
# _load_align): leave room for it, or a batch sized before it loaded spills once it's there.
# Measured on a free 3080 Ti: speech model + batch 16 + one word-timing model leaves ~0.5 GB.
# Kept only for a run with word timing on (see _load_whisper and _align_reserve_gb).
ALIGN_MODEL_GB = 1.3


def _ask_nvidia_smi(fields: str, *card: str) -> list[list[str]]:
    """nvidia-smi's answer for `fields` (its --query-gpu names): one row per card, or of `card` alone
    (its --id). Raises when it can't be asked."""
    out = subprocess.run(["nvidia-smi", *card, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW, check=True).stdout
    return [[v.strip() for v in line.split(",")] for line in out.strip().splitlines()]


def _loaded_torch():
    """PyTorch when this process has loaded it, else None. For a thread beside a run, which must not import it:
    two threads importing it at the same time broke the first run of a new server (2026-12-25)."""
    torch = sys.modules.get("torch")
    return None if torch is None or getattr(torch.__spec__, "_initializing", False) else torch


def _nvidia_smi(fields: str) -> Optional[list[float]]:
    """What nvidia-smi says of this server's card for `fields` (its --query-gpu names, numbers only);
    None where it can't be read."""
    try:
        import torch
        uuid = torch.cuda.get_device_properties(torch.cuda.current_device()).uuid
        return [float(v) for v in _ask_nvidia_smi(fields, f"--id=GPU-{uuid}")[0]]
    except Exception:
        return None


def _card_free_gb() -> Optional[float]:
    """Free memory on the whole graphics card in GB, other programs' memory included, from one
    nvidia-smi call (about 45 ms); None where it can't be read. PyTorch's own reading
    (torch.cuda.mem_get_info) doesn't do: on a Windows display card it counts only this process until
    the card is nearly full. With another program holding 3 GB it still read 7.6 GB free, the batch
    stayed at 14 and spilled 0.9 GB into system memory, and runs took 2 to 3 times longer (2026-12-05)."""
    mib = _nvidia_smi("memory.used,memory.total")
    return (mib[1] - mib[0]) * 2**20 / 1e9 if mib else None


_total_gb: Optional[float] = None


def _card_total_gb() -> Optional[float]:
    """The graphics card's whole memory in GB, from nvidia-smi; None where it can't be read. Read
    once: it never changes (a None is read again the next time). It never imports PyTorch: a request asks
    for it too (card_note), beside a run (see _loaded_torch). With one card in the PC that is the one; with several, PyTorch says which one it works
    on, once it is loaded, as it always is by the time a model is."""
    global _total_gb
    if _total_gb is None:
        try:
            cards = _ask_nvidia_smi("uuid,memory.total")
            if len(cards) > 1:
                if (torch := _loaded_torch()) is None:
                    return None
                uuid = torch.cuda.get_device_properties(torch.cuda.current_device()).uuid
                cards = [c for c in cards if c[0] == f"GPU-{uuid}"]
            _total_gb = float(cards[0][1]) * 2**20 / 1e9
        except Exception:
            return None
    return _total_gb


# Another program holding much of the card (LM Studio with a model loaded, a game) gets the run a
# warning, when a model is fitted and while it works (see _RunCard), and gets the card back when the
# run ends (see busy_card_warning). Measured with LM
# Studio on a 12 GB card (2026-12-08): a run then drops to batch 1, both programs are several times
# slower while it runs (LM Studio at about a third of its speed, or nearly stalled; WhisperMerger 6 to
# 9 times slower), and with LM Studio's large default context it stays at a third of its speed until
# WhisperMerger lets go of the card. With LM Studio's model loaded but idle (2026-12-10), two short
# English clips ran no slower than on a free card, so the warning says "can", not "will".
BUSY_CARD_WARNING = ("another program is using so much of the graphics card that this run and that "
                     "program can both be much slower while that program is working")
# What other programs hold that counts as the desktop's, never as another program squeezing the run:
# 0.3 to 1.07 GB on a quiet PC in the card checks of 2026-12-08.
OTHERS_ALLOWANCE_GB = 1.0


def card_others_gb(free_gb: Optional[float], own_mb: Optional[int] = None) -> Optional[float]:
    """Other programs' memory on the card, in GB: the card's used memory (from `free_gb`) less this
    server's own (`own_mb`, default: this process's, the engine worker left out: it never runs while a
    model is fitted). None when the card's size, its free memory or this server's memory can't be read."""
    total, own = _card_total_gb(), _own_gpu_mb() if own_mb is None else own_mb
    if free_gb is None or total is None or own is None:
        return None
    return total - free_gb - own * 2**20 / 1e9


def busy_card_warning(free_gb: Optional[float], batch: int, fit: Callable[[float], int],
                      others_gb: Optional[float] = None) -> Optional[str]:
    """The warning for a run whose batch other programs squeezed, or None. Other programs' memory is
    `others_gb` (default: card_others_gb). It warns when that memory, beyond OTHERS_ALLOWANCE_GB, cuts
    the batch to half or less of what `fit(free GB)` would give without it: a model beside Whisper at
    4 or 1 instead of 8, large-v3 at 7 or less instead of 15. None when other programs' memory can't
    be read."""
    others = card_others_gb(free_gb) if others_gb is None else others_gb
    total = _card_total_gb()
    if others is None or free_gb is None or total is None:
        return None
    if others <= OTHERS_ALLOWANCE_GB or batch * 2 > fit(free_gb + others - OTHERS_ALLOWANCE_GB):
        return None
    return f"{BUSY_CARD_WARNING} (other programs hold {others:.1f} of {total:.1f} GB)"


def fit_warning(free_gb: Optional[float], others_gb: Optional[float], fit: Callable[[float], int]) -> Optional[str]:
    """busy_card_warning for the batch `fit` gives at `free_gb`. A model beside Whisper that doesn't fit
    at all is squeezed when it would fit without the other programs, else None: it isn't their doing."""
    try:
        batch = fit(free_gb)
    except Exception:                  # it doesn't fit
        batch = 0
    try:
        return busy_card_warning(free_gb, batch, fit, others_gb=others_gb)
    except Exception:                  # nor without the other programs
        return None


def _since_fit(fit_free: Optional[float], fit_others: Optional[float],
               free_now: Optional[float] = None) -> Optional[tuple[float, float]]:
    """(the free memory a model's fit would read now, other programs' memory now), in GB: the free
    memory it did read, moved by what other programs took or let go of since. `free_now`: the card's
    free memory now (default: read it). None when any of it can't be read, or couldn't be then."""
    if fit_free is None or fit_others is None:
        return None
    if free_now is None:
        free_now = _card_free_gb()
    own = gpu_memory_mb(exact=True)
    others = None if own is None else card_others_gb(free_now, own)
    return None if others is None else (fit_free + fit_others - others, others)


def busy_now(fit_free: Optional[float], fit_others: Optional[float], fit: Callable[[float], int],
             free_now: Optional[float] = None) -> Optional[str]:
    """The warning busy_card_warning would give a loaded model if it were fitted now: its text, "" for
    none, None when the card can't be read. The free memory is moved as for card_moved, so this
    server's own memory never counts as another program's."""
    since = _since_fit(fit_free, fit_others, free_now)
    return None if since is None else fit_warning(*since, fit) or ""


def card_moved(name: str, fit_free: Optional[float], fit_others: Optional[float], batch: int,
               warning: Optional[str], fit: Callable[[float], int], free_now: Optional[float] = None,
               slack: int = 0) -> bool:
    """Whether a model kept loaded from before should load again at this run's start (see
    card_warnings), because the card changed since its batch was fitted: the fit would now come out
    smaller by more than `slack` batch items, or squeezed where it wasn't, or not squeezed where it
    was. The fit read `fit_free` GB free while other programs held `fit_others` GB; what they took or
    let go of since moves the free memory by as much, and `fit` is run on both, so the answer compares
    one reading with the next (a batch fitted from a reading a moment earlier can sit a step away from
    fit(fit_free)). This server's own memory since then (CTranslate2 keeps the working memory of the
    batches it ran; the word-timing model; the engine worker) counts as its own, as a fresh load would
    count it. A bigger batch alone doesn't load the model again. `free_now`: the card's free memory
    now (default: read it). False when the card or this server's memory can't be read now or couldn't
    be then: the model stays, as before."""
    since = _since_fit(fit_free, fit_others, free_now)
    if since is None:
        return False
    free, others = since
    try:
        was, now = fit(fit_free), fit(free)
    except Exception:                  # a model beside Whisper that no longer fits: its load says so
        was, now = batch, 0
    squeezed = bool(now) and busy_card_warning(free, now, fit, others_gb=others) is not None
    if now >= was - slack and squeezed == bool(warning):
        return False
    serverlog.log("gpu", f"{name}: loading again at this run's start, other programs now hold {others:.1f} GB "
                         f"({fit_others:.1f} GB when its batch size {batch} was fitted)", console="out")
    return True


# Another program that needs nearly all of the card's computing time stops a run, however little memory it
# holds: beside a 3D scene of 25 ms a frame, a run wrote no text in 48 s (2026-12-25). Its share is the lower
# of two figures, since each alone can mislead: Windows' (card_load) reads far too high while the card
# isn't contested, NVIDIA's whole-card one includes this server's own load. At this limit in two looks in a
# row, the recorded runs that nearly stopped warn, and none of the others: the desktop, a video, and loads
# that cost a run up to 1.65 times the time. No limit tells those apart from each other.
CARD_BLOCKED_PCT = 90
CARD_BLOCKED = ("another program keeps the graphics card so busy that this run hardly moves until that "
                "program stops")
CARD_WAS_BLOCKED = ("another program kept the graphics card so busy that this run hardly moved for part of "
                    "the time")


def others_busy() -> Optional[float]:
    """Other programs' share of the card's computing time, in percent (see CARD_BLOCKED_PCT), since the
    call before; None when it can't be read. NVIDIA's figure is asked only when Windows' reaches the limit."""
    from . import engines
    worker = engines.loaded()
    share = card_load.others(worker.pid if worker else None)
    if share is None or share < CARD_BLOCKED_PCT:
        return share
    if _loaded_torch() is None:                  # the run is still importing it, and _nvidia_smi would, too
        return None
    card = _nvidia_smi("utilization.gpu")
    return min(share, card[0]) if card else None


def run_warning(run) -> Optional[str]:
    """A job's or a batch's `gpu_warning` as everyone reads it: other programs' memory (run.gpu_warning),
    and their computing (run.gpu_blocked): while it lasts, and once the run has ended, that there was some."""
    blocked = None
    if run.status.value not in ("pending", "queued", "running"):
        blocked = CARD_WAS_BLOCKED if run.gpu_blocked is not None else None
    elif run.gpu_blocked:
        blocked = CARD_BLOCKED
    return "; also, ".join(w for w in (run.gpu_warning, blocked) if w) or None


# How often a run looks at the card while it uses it. Two looks in a row must agree, so a
# warning comes 5 to 10 s after another program filled the card (the slow runs this is for last
# minutes), and memory held for a moment (a program starting, this server's own models moving between
# the two figures one look reads) doesn't warn. A look costs one nvidia-smi call, about 50 ms, on a
# thread of its own.
CARD_LOOK_S = 5.0


class _RunCard:
    """What one run (a job, a batch) knows of the card, and what it tells the run: through `fn` a busy-card
    warning (other programs' memory), or None, and through `blocked_fn` whether another program's
    computing nearly stops it now (CARD_BLOCKED_PCT).

    From the first model a track loads, or the speech detection before a model beside Whisper, until the
    thread's GPU turn ends (_gpu_turn), a thread looks at the card every CARD_LOOK_S (watch).

    Memory: each track that uses a model reports that model's warning (use). From then on the thread warns
    when another program came to hold so much of the card that the same rule (busy_card_warning) would
    warn. It changes nothing else: the model and its batch stay as they are. The warning stays for the
    rest of the track, also when the other program lets go: it says why the track was slow. The next
    track that uses a model takes the card as it is then.

    Computing: two looks in a row set it, two clear it, and so does the end of the turn. It is about now.

    `lock` is held only to change these fields and call `fn` or `blocked_fn`, never while the card is read,
    so the run never waits for a look."""

    def __init__(self, fn: Optional[Callable[[Optional[str]], None]],
                 blocked_fn: Optional[Callable[[bool], None]] = None):
        self.fn = fn
        self.blocked_fn = blocked_fn
        self.run_id = serverlog.current_run()      # the watching thread runs for no run
        self.began = time.monotonic()
        self.seen = weakref.WeakSet()              # models used in this run, checked at their first use (card_moved)
        self.fresh = weakref.WeakSet()             # those fitted, or checked so, in this track: their fit's warning holds
        self.told = weakref.WeakSet()              # models a track has reported for (not only checked the language with)
        self.lock = threading.Lock()
        self.shown: Optional[str] = None           # what the run was told last
        self.kept: Optional[str] = None            # the warning this track keeps to its end
        self.stop: Optional[threading.Event] = None    # ends the watching thread, if there is one
        self.using: Optional[tuple] = None         # the model whose memory the thread watches: (its name, its busy_now)
        self.hits = 0                              # looks in a row that found the card full
        self.looked = 0.0                          # when the last look was, or the last fit
        self.off_card = False                      # a step that doesn't use the card (_off_card)
        self.blocked = False                       # what blocked_fn was told last
        self.changed = 0                           # looks in a row that found the opposite
        self.read = 0.0                            # when others_busy was asked last

    def next_track(self) -> None:
        self.kept = None
        self.fresh.clear()

    def tell(self, warning: Optional[str]) -> None:
        with self.lock:
            self.kept = self.shown = self.kept or warning
            if self.fn:
                self.fn(self.shown)

    def use(self, model, name: str, warning: Optional[str], now: Callable[[], Optional[str]]) -> None:
        """A track uses `model` on the card, whose fit gave `warning`; `now()` is its busy_now. The
        fit's warning holds in the track it was fitted in. In a later one the card is read again when
        the run warns, so a program that has gone clears it and one that is still there doesn't, and
        when no track has reported for the model yet."""
        self.using = None                          # no look at the model used before in this turn, if any
        first = model not in self.told
        self.told.add(model)
        if first or self.shown:                    # fitted, or read just below: the count starts again
            self.hits, self.looked = 0, time.monotonic()
        if model not in self.fresh:
            warning = None
            if not self.kept and (first or self.shown):
                found = now()
                warning = self.shown if found is None else found or None
        self.tell(warning)
        self.using = (name, now)
        self.watch()

    def watch(self) -> None:
        """Look at the card from here to the end of the GPU turn (or on, when it does already)."""
        if self.stop is None:
            self.stop = threading.Event()
            threading.Thread(target=self._watch, args=(self.stop,), name="card-watch", daemon=True).start()

    def end_watch(self) -> None:
        """No warning comes from the watching thread after this. The thread itself ends at once, or
        with the look it is in."""
        if self.stop is not None:
            with self.lock:
                self.stop.set()
                if self.blocked:
                    self._tell_blocked(False)
            self.stop = self.using = None

    def _tell_blocked(self, on: bool) -> None:
        self.blocked, self.changed = on, 0
        if self.blocked_fn:
            self.blocked_fn(on)

    def _watch(self, stop: threading.Event) -> None:
        if time.monotonic() - self.read > CARD_LOOK_S:     # else short tracks share the looks, as below
            self.changed = 0
            self._others_busy()                    # what it averages counts from here; the first one opens the counters
        # Short tracks share the looks: the wait counts from the last one, whichever track it was in.
        while not stop.wait(max(0.0, self.looked + CARD_LOOK_S - time.monotonic())):
            using = self.using
            if time.monotonic() < self.looked + CARD_LOOK_S:   # a model was fitted during the wait: it counts from there
                continue
            self._look_at_memory(stop, using)
            self._look_at_load(stop)
            if stop.is_set():
                return
            self.looked = time.monotonic()

    def _look_at_memory(self, stop: threading.Event, using: Optional[tuple]) -> None:
        if using is None or self.kept:
            return
        name, now = using
        try:
            found = now()
        except Exception:                          # a look that fails is no warning, and never the run's fault
            found = None
        if stop.is_set() or self.using is not using:
            return
        self.hits = self.hits + 1 if found else 0
        if self.hits < 2:
            return
        with self.lock:
            if stop.is_set() or self.using is not using:
                return
            self.kept = self.shown = found
            if self.fn:
                self.fn(found)
        self._log(f"{name}: {{}} into the run, {found}", "warning")

    def _look_at_load(self, stop: threading.Event) -> None:
        if time.monotonic() - self.read < CARD_LOOK_S / 2:     # counted from a moment ago: no average yet
            return
        share = self._others_busy()
        if stop.is_set():                          # the turn ended meanwhile: this look counts for no later one
            return
        busy = share is not None and share >= CARD_BLOCKED_PCT and not self.off_card
        self.changed = self.changed + 1 if busy != self.blocked else 0
        if self.changed < 2:
            return
        with self.lock:
            if stop.is_set():
                return
            self._tell_blocked(busy)
        if busy:
            self._log(f"{{}} into the run, {CARD_BLOCKED} (its share of the card: {share:.0f}%)", "warning")
        elif share is not None and share < CARD_BLOCKED_PCT:   # else it may still be busy: a step off the card, or unreadable
            self._log("{} into the run, no other program keeps the graphics card that busy any more", "info")

    def _others_busy(self) -> Optional[float]:
        try:
            return others_busy()
        except Exception:                          # as for the memory
            return None
        finally:
            self.read = time.monotonic()

    def _log(self, text: str, level: str) -> None:
        from .jobs import fmt_duration
        serverlog.log("gpu", text.format(fmt_duration(time.monotonic() - self.began)), level, job=self.run_id, console="out")


_card = threading.local()              # .run: the _RunCard of the run on this thread


def _run_card() -> Optional[_RunCard]:
    return getattr(_card, "run", None)


@contextmanager
def card_warnings(fn: Optional[Callable[[Optional[str]], None]], blocked: Optional[Callable[[bool], None]] = None):
    """Send this thread's busy-card reports to `fn`, and to `blocked` whether another program's computing
    nearly stops the run now, while inside (see _RunCard; both are also called from
    the thread that watches the card). Inside is one run (a job, a batch): the first time it uses a
    model kept loaded from before, the model's fit is checked against the card as it is now, and the
    model loads again when the answer changed (card_moved)."""
    prev = _run_card()
    run = _card.run = _RunCard(fn, blocked)
    try:
        yield
    finally:
        run.end_watch()
        _card.run = prev


@contextmanager
def _off_card(off: bool = True):
    """A step of a track that doesn't use the card, when `off`: a download, or a model on the processor.
    Another program's computing doesn't hold the run up meanwhile."""
    if run := _run_card():
        run.off_card = off
    try:
        yield
    finally:
        if run:
            run.off_card = False


def _first_use_this_run(model) -> bool:
    """Whether this run hasn't used `model` yet, a model kept loaded from before; marks it used.
    False outside a run (card_warnings)."""
    run = _run_card()
    if run is None or model in run.seen:
        return False
    _mark_used(model)
    return True


def _mark_used(model) -> None:
    """A model fitted in this track, or checked against the card at its first use: no check at its next
    use in this run."""
    run = _run_card()
    if run is not None:
        run.seen.add(model)
        run.fresh.add(model)


def _fit_batch(cap: int, word_timing: bool = True, free_gb: Optional[float] = None,
               reserve_gb: Optional[float] = None) -> int:
    """The largest batch up to `cap` that fits the free VRAM now (with the speech model loaded),
    keeping room for one word-timing model when `word_timing` is on. `free_gb`: the card's free
    memory to fit to (default: read it now). `reserve_gb`: the room to keep, in place of the room
    `word_timing` gives now (card_moved re-checks a fit with the room it had)."""
    try:
        import torch
        if free_gb is None:
            free_gb = _card_free_gb()
        if free_gb is None:
            free_gb = torch.cuda.mem_get_info()[0] / 1e9 - TORCH_READING_EXTRA_GB
        # a word-timing model already loaded is torch memory, already out of free_gb
        reserve = reserve_gb if reserve_gb is not None else \
            max(0.0, ALIGN_MODEL_GB - torch.cuda.memory_allocated() / 1e9) if word_timing else 0.0
    except Exception:                  # no CUDA: nothing to fit
        return cap
    return max(1, min(cap, int((free_gb - VRAM_MARGIN_GB - reserve) / GB_PER_BATCH_ITEM)))
ALIGN_TAG = "wav2vec2"  # alignment method, part of the cache key (FR-CA-2)
NO_WORDS_TAG = "no-words"  # in its place for a run asked to go without word timing (#39)
# Optional language override: set WHISPERMERGER_LANGUAGE=en to skip auto-detect (and the
# per-language align-model download it can trigger). Unset = auto-detect (original behavior).
LANGUAGE = os.environ.get("WHISPERMERGER_LANGUAGE") or None

_torch_load_patched = False


def _allow_full_torch_load() -> None:
    """torch 2.6 flipped torch.load to weights_only=True, which rejects the omegaconf
    globals in whisperx's pyannote VAD / wav2vec2 checkpoints. These come from trusted HF
    repos, so load them in full. Idempotent; applied before any model load."""
    global _torch_load_patched
    if _torch_load_patched:
        return
    import torch
    _orig = torch.load

    def _full_load(*args, **kwargs):
        # Force, not setdefault: lightning's cloud_io passes weights_only=True explicitly.
        kwargs["weights_only"] = False
        return _orig(*args, **kwargs)

    torch.load = _full_load
    _guard_lazy_modules()
    _torch_load_patched = True


def _guard_lazy_modules() -> None:
    """Loading a checkpoint, Lightning calls inspect.stack(), and inspect reads __file__ on every
    module the first time a frame's file is new to it. speechbrain (imported by pyannote) puts lazy
    modules in sys.modules that import on that read, and one needs k2, which isn't installed: "Lazy
    import of LazyModule(... speechbrain.integrations.k2_fsa ...) failed". speechbrain means them to
    look absent to inspect, but its check expects "/inspect.py" and Windows paths use "\\". A second
    voice-detection model (for a model beside Whisper, see _load_vad) made the first Whisper load
    after it hit this on a 2026-12-06 card run. So a lazy module not imported yet has no __file__."""
    try:
        from speechbrain.utils.importutils import LazyModule
    except Exception:                      # no speechbrain: nothing to guard
        return
    original = LazyModule.__getattr__

    def getattr_(self, attr):
        if attr == "__file__" and self.lazy_module is None:
            raise AttributeError(attr)
        return original(self, attr)

    LazyModule.__getattr__ = getattr_


# CTranslate2 keeps a model's VRAM after Python lets go of it, until unload_model() is called. So
# without an explicit unload, every model loaded after the first in a process (the Portugal merge's
# large-v3 pass, resume after Pause, each Benchmark model) ran ~10x slower: 66.6 s vs 6.5 s for the
# same 7 min clip on a free 3080 Ti, 2026-11-09. Jobs share no GPU lock, so the hard unload only
# happens when no other thread is mid-transcription; otherwise the old behaviour (drop references).
_loaded: list = []                 # pipelines _load_model built and hasn't unloaded yet
# Each CTranslate2 model object that has run leaves about 18 MB on the GPU when it is deleted,
# whatever the model's size (which part of CTranslate2 holds them isn't known). With a new object for every load, the
# server kept ~320 MB more after each Benchmark run (18 loads with all 17 models downloaded) and
# 36 MB more for each Portugal track with punctuation (two loads), so the batch size shrank run
# after run (3080 Ti, 2026-12-03).
# So each speech model's object is built once and kept: unload_model() frees its weights, and the
# next load reads them back into the same object (its load_model()), which leaves nothing behind.
# A pipeline dropped without an unload (another thread mid-transcription, which the GPU turn rules
# out today) would now stay loaded in here until its model loads again.
_kept: dict[tuple, object] = {}    # (model path, compute type, device) -> faster-whisper model
_kept_from: dict[tuple, Optional[str]] = {}   # the same key -> the downloaded folder it was built from
_gpu_users: dict[int, int] = {}    # thread id -> transcriptions it has in progress
_gpu_users_lock = threading.Lock()


@contextmanager
def gpu_user():
    """Mark this thread as using the loaded models, so another thread won't unload them under it."""
    tid = threading.get_ident()
    with _gpu_users_lock:
        _gpu_users[tid] = _gpu_users.get(tid, 0) + 1
    try:
        yield
    finally:
        with _gpu_users_lock:
            _gpu_users[tid] -= 1
            if not _gpu_users[tid]:
                del _gpu_users[tid]


def _release_loaded() -> None:
    """Unload the speech models built so far, for real, if no other thread is using them."""
    with _gpu_users_lock:
        others = any(tid != threading.get_ident() for tid in _gpu_users)
    while _loaded:
        pipe = _loaded.pop()
        if not others:
            try:
                pipe.model.model.unload_model()
            except Exception:
                pass


# One model built at a time, process-wide. transformers (4.57) builds every model empty on the "meta"
# device by patching torch.nn.Module.register_parameter for the WHOLE process, then fills the
# weights in. A model built on another thread meanwhile comes out with empty (meta) layers, and two
# overlapping patches can restore each other out of order. The server builds models on several
# threads (jobs, batch, Benchmark), and a first run in a new language failed with "Cannot copy out
# of meta tensor" while a retry worked (2026-11-09). So every model load takes this lock.
MODEL_LOAD_LOCK = threading.RLock()

# One transcription at a time, process-wide. The speech model is shared, and a run changes it while
# it works: WhisperX sets its tokenizer for the run's language and clears it at the end, and
# _transcribe_counted puts a progress hook on it. Two runs at once (a batch plus a Transcribe job,
# or the CLI/MCP while the app is busy) crashed one of them ("'NoneType' object has no attribute
# 'sot_sequence'", then "no attribute '__call__'"), 2026-11-09. One card can't run two side by side
# anyway, so the second waits for its turn. Cache hits don't wait.
GPU_TURN = threading.Lock()


_whisper_name: Optional[str] = None   # the Whisper model _load_model holds now, if any


@lru_cache(maxsize=1)
def _load_model(model_name: str, compute_type: str, device: str):
    global _whisper_name
    with MODEL_LOAD_LOCK:
        try:
            pipe = _build_model(model_name, compute_type, device)
        except BaseException:              # the model held until now is unloaded already: don't hand it out again
            _load_model.cache_clear()
            _whisper_name = None
            raise
        _whisper_name = model_name
        return pipe


def _kept_key(model_name: str, compute_type: str, device: str) -> tuple:
    """A model's key in _kept. A catalog model may name its own repo and precision (e.g. an int8
    conversion)."""
    compute_type = modelstore.WHISPER_MODELS.get(model_name, {}).get("compute_type", compute_type)
    return modelstore.model_path(model_name), compute_type, device


def _source_dir(model_name: str) -> Optional[str]:
    return modelstore.local_dir(modelstore.whisper_entry(model_name))


def model_built(model_name: str, compute_type: str, device: str) -> bool:
    """Whether this server has built the model's object (kept in _kept, its weights loaded or not)
    from the files on disk now. A model removed and downloaded again at a newer revision is in a new
    folder: its kept object can't read its weights back and is built again on its next load."""
    key = _kept_key(model_name, compute_type, device)
    return key in _kept and _kept_from.get(key) == _source_dir(model_name)


def _build_model(model_name: str, compute_type: str, device: str):
    import whisperx
    _release_loaded()                  # the cache is replacing its model: free the old one's VRAM
    _allow_full_torch_load()
    key = _kept_key(model_name, compute_type, device)
    compute_type = key[1]
    kept = _kept.get(key)
    if kept is not None and not kept.model.model_is_loaded:
        try:
            kept.model.load_model()
        except Exception:              # its files are no longer where it read them (the model was
            kept = None                # removed and downloaded again at a newer revision): a new object
    # A downloaded model is read from its files alone. Otherwise faster-whisper first asks Hugging
    # Face which revision is current (0.15 to 0.95 s online, per model, 2026-12-05) and would fetch a
    # newer one by itself. A model not downloaded yet downloads as before.
    local = modelstore.is_installed(modelstore.whisper_entry(model_name))
    began = time.perf_counter()
    try:
        pipe = whisperx.load_model(key[0], device, compute_type=compute_type, model=kept,
                                   local_files_only=local)
    except Exception:                  # the rest of the pipeline failed (no memory for the VAD model):
        if kept is not None:           # the weights read back above are in no list that unloads them
            kept.model.unload_model()
        raise
    _kept[key] = pipe.model
    _kept_from[key] = _source_dir(model_name)
    # A conversion without preprocessor_config.json gets faster-whisper's 80-band default; large-v3
    # derivatives (e.g. CAMOES int8) need 128. Take the band count from the model itself.
    wm = pipe.model
    if wm.feat_kwargs.get("feature_size", 80) != wm.model.n_mels:
        from faster_whisper.feature_extractor import FeatureExtractor
        wm.feat_kwargs["feature_size"] = wm.model.n_mels
        wm.feature_extractor = FeatureExtractor(**wm.feat_kwargs)
    _loaded.append(pipe)
    # Measured once, right after loading: CTranslate2 keeps memory it has used, so free VRAM read
    # later would shrink after every run. An app grabbing VRAM mid-run gets the run a warning
    # (_RunCard); the batch stays until the next run's start, which checks the fit against other
    # programs' memory (card_moved), or a reload.
    # fit_batch keeps room for word timing; _load_whisper takes plain_batch for a run without it.
    pipe.fit_batch = pipe.words_batch = _fit_batch(BATCH_SIZE)
    pipe.plain_batch = max(pipe.words_batch, _fit_batch(BATCH_SIZE, word_timing=False))
    # one line per load, so a run's loads can be counted
    serverlog.log("gpu", f"loaded {model_name} in {time.perf_counter() - began:.1f} s (batch size {pipe.fit_batch})",
                  console="out")
    if pipe.fit_batch < BATCH_SIZE:
        serverlog.log("gpu", f"{model_name}: batch size {pipe.fit_batch} (not {BATCH_SIZE}) to fit the free GPU "
                             "memory; close other GPU apps for full speed", "warning", console="out")
    return pipe


def _load_whisper(model_name: str, compute_type: str, device: str, word_timing: bool, report: bool = True):
    """_load_model for a track, its batch fitted to the track's word timing. The first track on a
    fresh load decides: without word timing it takes the batch that keeps no room for the word-timing
    model. A later track with word timing on (a run with it after one without, while the model stayed
    loaded: a batch's next project, Label Track, another job) then loads the model again, since
    CTranslate2 keeps the memory of the bigger batch it ran, and the new load fits the batch with the
    room kept. Not when the room changes nothing (the same batch either way). A model fitted with the
    room keeps it for a track without word timing: the word-timing model is on the card by then.
    The first track also decides whether other programs squeezed that batch (busy_card_warning). Every
    track tells its run (_RunCard.use), which watches the card for other programs' memory from here until the GPU
    turn ends; not with `report` False: a model that only checks the language for another one. A run's first track on
    a model kept loaded from before checks that answer against the card now, and loads the model again
    when it changed (card_moved)."""
    run = _run_card()
    if run is not None:
        run.watch()                              # from the load on: a busy card holds that up too
    pipe = _load_model(model_name, compute_type, device)
    if not hasattr(pipe, "words_batch"):         # a stand-in in tests
        return pipe
    if not getattr(pipe, "fitted", False):
        pipe.fitted = True
        _mark_used(pipe)
        if not word_timing and pipe.plain_batch != pipe.fit_batch:
            pipe.fit_batch = pipe.plain_batch
            serverlog.log("gpu", f"{model_name}: batch size {pipe.fit_batch} without word timing (no room kept for "
                                 "a word-timing model)", console="out")
        # what the fit found, for card_moved at a later run's start
        pipe.fit_free, pipe.fit_reserve = _card_free_gb(), _align_reserve_gb(word_timing)
        pipe.fit_others = card_others_gb(pipe.fit_free)
        pipe.card_warning = busy_card_warning(pipe.fit_free, pipe.fit_batch, _whisper_fit(pipe),
                                              others_gb=pipe.fit_others)
        if pipe.card_warning:
            serverlog.log("gpu", f"{model_name}: batch size {pipe.fit_batch}: {pipe.card_warning}", "warning",
                          console="out")
    # A batch one item smaller than the fit is still safe: the fit counts 0.37 GB an item where ~0.32
    # was measured (2026-11-09), 0.7 GB over at 14, and 15 ran on a free 12 GB card with 2 GB to spare
    # (2026-12-05). So one step down keeps the model; a reload costs a few seconds.
    elif _first_use_this_run(pipe) and card_moved(model_name, pipe.fit_free, pipe.fit_others, pipe.fit_batch,
                                                  pipe.card_warning, _whisper_fit(pipe), slack=1):
        _drop_whisper()
        return _load_whisper(model_name, compute_type, device, word_timing, report)
    elif word_timing and pipe.fit_batch > pipe.words_batch:
        serverlog.log("gpu", f"{model_name}: loading again with room for word timing (batch size {pipe.fit_batch} "
                             f"was fitted without it)", console="out")
        _drop_whisper()
        return _load_whisper(model_name, compute_type, device, word_timing, report)
    if run is not None and report:
        # numbers only: a look still going when the model is dropped must not hold it
        run.use(pipe, model_name, pipe.card_warning,
                partial(busy_now, pipe.fit_free, pipe.fit_others, _whisper_fit(pipe)))
    return pipe


def _whisper_fit(pipe) -> Callable[[float], int]:
    """The batch `pipe`'s fit gives for a free memory, with the word-timing room it kept."""
    return partial(_fit_batch, BATCH_SIZE, True, reserve_gb=pipe.fit_reserve)


# One word-timing model on the GPU at a time (~1.3 GB each): several cached together pushed a
# 12 GB card into system memory mid-batch, several times slower (2026-11-09). Another language
# reloads from disk in a few seconds.
@lru_cache(maxsize=1)
def _load_align(language: str, device: str):
    import whisperx
    with MODEL_LOAD_LOCK:
        _drop_align()                      # drop the previous language's model before loading this one
        _allow_full_torch_load()
        # A downloaded Hugging Face model loads from its folder, with no request to Hugging Face (see
        # modelstore.local_dir); torchaudio's (English and four more) are a local file already.
        entry = modelstore.align_entry(language)
        model_name = (modelstore.local_dir(entry) if entry else None) or EXTRA_ALIGN_MODELS.get(language)
        began = time.perf_counter()
        try:
            loaded = whisperx.load_align_model(language_code=language, device=device, model_name=model_name)
            serverlog.log("gpu", f"loaded the {language} word-timing model in {time.perf_counter() - began:.1f} s")
            return loaded
        except (RuntimeError, NotImplementedError) as exc:
            if "meta tensor" not in str(exc):
                raise
            # Safety net for the case above: the model came out with empty layers. A second load
            # worked when this happened, so try once more, and say so in the server console.
            serverlog.log("models", f"loading the {language} word-timing model left empty (meta) weights; "
                                    "loading it again", "warning", exc=exc, console="out")
            return whisperx.load_align_model(language_code=language, device=device, model_name=model_name)


# Voice detection for a model beside Whisper: the same object and options WhisperX builds for its
# own pipeline (whisperx.load_model), so the pieces sent to the engine are the ones Whisper gets.
VAD_OPTIONS = {"chunk_size": 30, "vad_onset": 0.500, "vad_offset": 0.363}


def _print_without_text(*args, **kw) -> None:
    """`print` for whisperx.alignment, which prints the text of a line it can't time ('Failed to align
    segment ("..."): why'): the reason stays, the text goes, so the server's console and
    backend/tmp/server.log never hold a transcript's words. A web address goes without its query. A console that can't take it (closed) never
    fails the run."""
    said = " ".join(map(str, args))
    if said.startswith("Failed to align segment"):
        _, found, why = said.rpartition('"): ')          # the last one: the text may hold it too
        args = ("Failed to align segment" + (f": {why}" if found else ""),)
    args = [serverlog.without_query(str(a)) for a in args]
    with suppress(OSError, ValueError):
        print(*args, **kw)


@lru_cache(maxsize=1)
def _load_vad(device: str):
    import torch
    from whisperx.vads import Pyannote
    with MODEL_LOAD_LOCK:
        _allow_full_torch_load()
        return Pyannote(torch.device(device), use_auth_token=None, **VAD_OPTIONS)


def _cut_pieces(audio, device: str) -> list[dict]:
    """The track's speech in pieces of 30 s or less, as WhisperX cuts it for Whisper:
    [{"start", "end", "audio"}] (seconds in the track, and the piece's samples)."""
    from whisperx.audio import SAMPLE_RATE
    from whisperx.vads import Pyannote
    vad = _load_vad(device)
    with _cancel_during_speech_detection(vad):
        spans = vad({"waveform": Pyannote.preprocess_audio(audio), "sample_rate": SAMPLE_RATE})
    spans = Pyannote.merge_chunks(spans, VAD_OPTIONS["chunk_size"], onset=VAD_OPTIONS["vad_onset"],
                                  offset=VAD_OPTIONS["vad_offset"])
    return [{"start": s["start"], "end": s["end"],
             "audio": audio[int(s["start"] * SAMPLE_RATE):int(s["end"] * SAMPLE_RATE)]} for s in spans]


def _drop_align() -> None:
    """Take the word-timing model off the GPU."""
    _load_align.cache_clear()
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


# Per-chunk progress while a track transcribes (#33). The pipeline sets a callback for its thread;
# transcribe_track reports the share of VAD chunks done (0..1) through it, fn(0.0, waiting=True)
# while it waits for another run to finish with the GPU (GPU_TURN), fn(0.0, detected="English 97%")
# once Auto-detect has chosen the language, and fn(1.0, aligning=True) when word timing starts.
_chunk = threading.local()


@contextmanager
def chunk_progress(fn: Optional[Callable[..., None]], speaker: Optional[str] = None):
    """Report this thread's transcription progress (0..1, per VAD chunk) to `fn` while inside (None: off).
    `speaker`: whose track it is, for the wrong-language warning; None when the run has only one."""
    prev = getattr(_chunk, "fn", None), getattr(_chunk, "speaker", None)
    _chunk.fn, _chunk.speaker = fn, speaker
    try:
        yield
    finally:
        _chunk.fn, _chunk.speaker = prev


# A run's progress reports are where a cancel stops it, but steps that report nothing can last long,
# above all while another program blocks the card. Those ask here whether a cancel is waiting.
_cancel = threading.local()


@contextmanager
def cancel_asked(fn: Callable[[], bool]):
    """`fn()`: whether a cancel was asked for what this thread runs, without stopping for a pause. It is
    also called from another thread (_cancel_ends_worker)."""
    prev = getattr(_cancel, "fn", None)
    _cancel.fn = fn
    try:
        yield
    finally:
        _cancel.fn = prev


def _stop_if_canceled(*args, **kw) -> None:
    """Stop the run here if a cancel was asked: its progress report raises the cancel, as at any other
    one. Takes and ignores what the speech detection tells its hook."""
    asked, fn = getattr(_cancel, "fn", None), getattr(_chunk, "fn", None)
    if asked and fn and asked():
        fn(0.0)


@contextmanager
def _cancel_during_speech_detection(vad):
    """While inside, `vad` (WhisperX's voice detection) asks for a cancel before its first group of audio and
    after each (32 stretches of 5 s, half a second apart: some 16 s of the recording). WhisperX passes no hook on to
    the library's detector, so this one goes in at the detector itself; it only looks, the pieces stay the same."""
    detector = vad.vad_pipeline._segmentation
    slide = detector.slide
    detector.slide = lambda waveform, sample_rate, hook=None: slide(waveform, sample_rate, hook=_stop_if_canceled)
    try:
        yield
    finally:
        del detector.slide


@contextmanager
def _cancel_ends_worker():
    """While inside, a cancel ends the engine worker at once, whether it loads or writes, and the run ends
    canceled, not failed: any error after the cancel is its doing. The next run starts a new worker."""
    from . import engines
    asked, done = getattr(_cancel, "fn", None), threading.Event()

    def watch() -> None:
        while not done.wait(engines.WATCH_EVERY_S):
            if asked() and engines.loaded():
                engines.cancel()

    watcher = threading.Thread(target=watch, name="cancel-watch", daemon=True) if asked else None
    if watcher:
        watcher.start()
    try:
        yield
    except Exception:
        _stop_if_canceled()
        raise
    finally:
        done.set()
        if watcher:
            watcher.join()                       # the next worker, maybe another run's, is never ended by it


def cache_tally() -> tuple[int, int]:
    """(saved results reused, tracks transcribed fresh) by transcribe_track on this thread so far."""
    return getattr(_chunk, "hits", 0), getattr(_chunk, "fresh", 0)


def reused_since(tally: tuple[int, int]) -> bool:
    """Whether everything transcribe_track did on this thread since `tally` came from the cache,
    so a run can say "reused saved result" where "done in 0s" would read as if nothing happened."""
    hits, fresh = cache_tally()
    return hits > tally[0] and fresh == tally[1]


def _transcribe_counted(pipe, audio, lo: float = 0.0, hi: float = 1.0, **kw) -> dict:
    """pipe.transcribe(audio, **kw), reporting chunk progress scaled into [lo, hi]. WhisperX's loop
    calls `self.__call__(chunks)`, so a wrapper set on the instance sees each chunk as it finishes,
    without copying WhisperX's loop or parsing its printed "Progress: X%"."""
    if "batch_size" in kw:             # never more than fits the VRAM (#37)
        kw["batch_size"] = min(kw["batch_size"], getattr(pipe, "fit_batch", kw["batch_size"]))
    fn = getattr(_chunk, "fn", None)
    if fn is None:
        return pipe.transcribe(audio, **kw)
    orig = pipe.__call__

    def counted(inputs, *a, **k):
        items = list(inputs)                       # the VAD chunks (views into the audio, no copy)
        n = max(len(items), 1)
        # Hand them over as a generator: given a list, the transformers pipeline computes every
        # chunk before returning anything, and the progress would all land at the end.
        for i, out in enumerate(orig((x for x in items), *a, **k), 1):
            fn(lo + (hi - lo) * i / n)
            _stop_if_canceled()                    # Label Track doesn't report a speaker's chunks
            yield out

    pipe.__call__ = counted
    vad = getattr(pipe, "vad_model", None)         # none in a stand-in in tests
    try:
        with _cancel_during_speech_detection(vad) if vad else nullcontext():
            return pipe.transcribe(audio, **kw)
    finally:
        del pipe.__call__


def has_align_model(language: str) -> bool:
    """Whether word-level timing is available for this language code."""
    from whisperx.alignment import DEFAULT_ALIGN_MODELS_HF, DEFAULT_ALIGN_MODELS_TORCH
    return (language in EXTRA_ALIGN_MODELS or language in DEFAULT_ALIGN_MODELS_HF
            or language in DEFAULT_ALIGN_MODELS_TORCH)


@contextmanager
def _gpu_turn():
    """This thread's turn on the shared models (GPU_TURN), counted as a GPU user meanwhile so
    another thread can't unload them under it. While another run has the GPU, say so, every half
    second: that report is also where a waiting run is paused (it blocks) or canceled (it raises),
    while it holds nothing yet."""
    global _unload_after_turn
    fn = getattr(_chunk, "fn", None)
    waited = not GPU_TURN.acquire(blocking=not fn)
    if waited:
        _chunk.waiting = True                         # unload_models leaves the other run's models alone
        try:
            while True:
                fn(0.0, waiting=True)
                if GPU_TURN.acquire(timeout=0.5):
                    break
        finally:
            _chunk.waiting = False
    _chunk.turn = getattr(_chunk, "turn", 0) + 1
    try:
        with gpu_user():
            if waited:
                fn(0.0)                               # our turn: back to the normal label
            yield
    finally:
        _chunk.turn -= 1
        if run := _run_card():
            run.end_watch()                           # the models may be another run's from here on
        with _unload_lock:                            # a run parked meanwhile asked for the GPU back
            try:
                if _unload_after_turn:
                    _unload_after_turn = False
                    _free_models()
            finally:
                GPU_TURN.release()


def holding_gpu_turn() -> bool:
    """Whether this thread is inside its GPU turn. A pause asked for meanwhile doesn't stop the run
    there: it would keep every other run waiting, and unloading the model under a track part-way
    through broke the rest of it ("The model for this translator was unloaded"). It lands at the
    run's next checkpoint after the turn, when the track is done. Cancel still stops it at once."""
    return getattr(_chunk, "turn", 0) > 0


# Auto-detect listens to speech from across the file. It used to take the first 30 s, so a
# recording that opens with music or silence got a random guess: an English 2-hour stream came out
# as Nynorsk at 0.36, which pulled a 3.9 GB word-timing model mid-job (#38).
DETECT_WINDOWS = 4                 # spots spread over the file, up to 30 s of speech from each
DETECT_PROBE_S = 45                # audio searched for speech at each spot: the VAD costs ~0.5 s per spot,
                                   # whatever the file's length (2 s in all for a 2-hour file, 3080 Ti PC)
DETECT_MIN_SPEECH_S = 5            # a spot with less speech than this doesn't vote
# A guess outside the languages the user says they use (Models tab) must be at least this sure;
# under it, the best-scoring language of theirs is used instead. 0.6, not 0.5 (2026-12-06): with
# large-v3 on 164 FLEURS items outside the list, 0.6 kept 162, as 0.5 did, and fixed an English
# meeting line called Norwegian at 52%; from 0.7 up, real Galician, Norwegian and Catalan speakers
# start being switched to a listed language.
OUTSIDE_LIST_MIN = 0.6
# Auto-detect never downloads a word-timing model bigger than this for a language outside that
# list on its own: the run stops and asks (see asking()). The usual ones are about 1.26 GB and
# download without asking (at 1 GB nearly every language asked on first use); the unusually big
# ones ask (the Norwegian ones are 3.9 GB).
ASK_OVER_MB = 1500
ASK_CHOICES = {"download": "download the model and continue",
               "skip": "continue without word timing for this file (line timings only)",
               "language": "use a different language instead (give its code, e.g. en)"}


def _speech_spots(audio) -> Iterator:
    """speech_windows, one by one: a spot is searched for speech only once it is asked for."""
    import numpy as np
    import torch
    from .diarize import SR, speech_spans
    probe = DETECT_PROBE_S * SR
    n = max(1, min(DETECT_WINDOWS, len(audio) // probe))
    part = len(audio) // n
    for i in range(n):
        start = i * part + max(0, part - probe) // 2          # the middle of each part
        chunk = audio[start:start + min(part, probe)]
        speech = [chunk[int(s * SR):int(e * SR)] for s, e in speech_spans(torch.from_numpy(chunk))]
        if sum(len(x) for x in speech) >= DETECT_MIN_SPEECH_S * SR:
            yield np.concatenate(speech)[:30 * SR]


def speech_windows(audio) -> list:
    """Up to DETECT_WINDOWS clips of speech (30 s at most each) from spots spread evenly over
    `audio` (mono/16k samples). Empty when no spot has enough speech."""
    return list(_speech_spots(audio))


def _window_probs(pipe, window) -> dict[str, float]:
    """Each language's probability for one clip of 30 s or less."""
    from whisperx.audio import N_SAMPLES, log_mel_spectrogram
    mel = log_mel_spectrogram(window, n_mels=pipe.model.feat_kwargs.get("feature_size") or 80,
                              padding=N_SAMPLES - len(window))
    return {token[2:-2]: p for token, p in pipe.model.model.detect_language(pipe.model.encode(mel))[0]}   # "<|en|>" -> "en"


def language_probs(pipe, audio) -> dict[str, float]:
    """Each language's probability for `audio`, averaged over its speech windows (its first 30 s
    when no speech was found, as before)."""
    from whisperx.audio import N_SAMPLES
    windows = speech_windows(audio) or [audio[:N_SAMPLES]]
    probs: dict[str, float] = {}
    for w in windows:
        for code, p in _window_probs(pipe, w).items():
            probs[code] = probs.get(code, 0.0) + p / len(windows)
    return probs


def choose_language(probs: dict[str, float], mine: list[str]) -> str:
    """The language to run with: the top guess, unless the user listed their languages (`mine`)
    and the guess is outside them without being sure; then the best-scoring one of theirs."""
    top = max(probs, key=probs.get)
    if not mine or top in mine or probs[top] >= OUTSIDE_LIST_MIN:
        return top
    return max(mine, key=lambda c: probs.get(c, 0.0))


# A question for the user mid-run. Whoever runs the work (a job, a batch) sets the way to ask for
# its thread; transcribe_track asks through it before a big download nobody chose.
_asker = threading.local()


@contextmanager
def asking(fn: Optional[Callable[[dict], tuple]]):
    """Route this thread's questions to `fn(question) -> (choice, language)` while inside. `fn`
    blocks until the user answers (choice is one of ASK_CHOICES; language is set for "language")."""
    prev = getattr(_asker, "fn", None)
    _asker.fn = fn
    try:
        yield
    finally:
        _asker.fn = prev


def _ask_download(language: str, confidence: float, entry, probs: dict[str, float]) -> tuple:
    """Ask before downloading `entry` for an auto-detected language. Nobody to ask (a script calling
    transcribe_track directly): no download, line timings only."""
    fn = getattr(_asker, "fn", None)
    if fn is None:
        return "skip", None
    name = modelstore.LANG_NAMES.get(language, language)
    size = f"{entry.size_mb / 1000:.1f} GB"
    others = sorted((c for c in probs if c != language), key=probs.get, reverse=True)[:3]
    return fn({
        "text": f"This sounds like {name} ({confidence:.0%} sure). Its word-timing model is a {size} "
                "download that isn't on this computer yet.",
        "language": language, "confidence": round(confidence, 3), "size_mb": entry.size_mb,
        "others": [{"language": c, "confidence": round(probs[c], 3)} for c in others],
        "choices": ASK_CHOICES})


def _note_detected(language: str, confidence: float) -> None:
    """Tell the run's progress line what Auto-detect chose, and the server console."""
    text = f"{modelstore.LANG_NAMES.get(language, language)} {confidence:.0%}"
    serverlog.log("language", f"detected {language} ({confidence:.2f}) from speech across the file", console="out")
    fn = getattr(_chunk, "fn", None)
    if fn:
        fn(0.0, detected=text)
    else:                                             # no per-chunk progress (Label Track)
        modelstore.report(f"detected {text}")


def _note(text: str) -> None:
    """Add `text` to the track's progress line (as _note_detected does), e.g. the model writing it."""
    serverlog.log("speech", text, console="out")
    fn = getattr(_chunk, "fn", None)
    if fn:
        fn(0.0, detected=text)
    else:
        modelstore.report(text)


# A track with a chosen language that clearly sounds like another one (language_check) is reported
# through this thread's callback (hearing), before its text is written.
_hearing = threading.local()


@contextmanager
def hearing(fn: Optional[Callable[[dict], None]]):
    """Send this thread's wrong-language reports to `fn` while inside: one per such track, as
    language_check.sentence takes them. `fn` must not raise."""
    prev = getattr(_hearing, "fn", None)
    _hearing.fn = fn
    try:
        yield
    finally:
        _hearing.fn = prev


def _report_heard(output: dict) -> None:
    """Tell the run on this thread which other language `output`'s track sounds like, if it does."""
    fn = getattr(_hearing, "fn", None)
    if fn and output.get("heard"):
        fn({"speaker": getattr(_chunk, "speaker", None), "language": output["language"], "heard": output["heard"]})


def _listen(pipe, audio, language: str) -> dict:
    """{"heard", "heard_confidence"} when `audio` clearly sounds like another language than the chosen
    `language`, else {}. `pipe` is the loaded model that writes the text. One spot of speech is
    enough for a right choice, all of them (DETECT_WINDOWS) are listened to otherwise. A failure is
    logged and never fails the run."""
    try:
        from .diarize import SR
        # Loading the voice detection sets PyTorch to one thread for the whole app, as for Auto-detect.
        # It must stay so: on 16 threads, with the processor busy, one spot took over a minute instead of 1 s.
        found = language_check.disagreement(
            language, ((_window_probs(pipe, w), len(w) / SR) for w in _speech_spots(audio)))
    except Exception as exc:
        serverlog.log("language", f"couldn't check the chosen language: {serverlog.error_text(exc)}", "warning", exc=exc)
        return {}
    if not found:
        return {}
    serverlog.log("language", f"sounds like {modelstore.language_name(found[0])} ({found[1]:.2f}), but Language is set "
                              f"to {modelstore.language_name(language)}", "warning", console="out")
    return {"heard": found[0], "heard_confidence": round(found[1], 3)}


# With a model beside Whisper in use, Whisper large-v3 checks the language (Auto-detect): the engines
# give a language without probabilities, and three can't detect at all. Whisper small, the first
# checker, called 17 of 43 Spanish VoxPopuli pieces Galician; large-v3 got every Spanish, French,
# German and Portuguese piece right (owner's decision, 2026-12-06). It downloads on first need. At
# about 3.9 GB it never shares the card with the engine worker: the worker ends before it loads, and
# it is unloaded before the worker starts. A track in a language the model in use doesn't cover is
# written by Whisper large-v3 too, on the checker already loaded (owner's decisions 1 and 2, 2026-12-05).
FALLBACK_MODEL = "large-v3"
DETECT_MODEL = FALLBACK_MODEL


def speech_plan(in_use: str, language: Optional[str], portugal: str = "large-v3") -> dict:
    """The language rules for one track, as a pure function. `in_use` is the model in use
    ("whisper:<name>" or "speech:<key>"); `language` the track's language, or None before Auto-detect;
    `portugal` the Whisper model that writes European Portuguese (modelstore.portugal_model: large-v3,
    or the CAMOES model on disk).

    language None: {"language": "en"} when the model in use is English only (Auto-detect assumes
    English and checks nothing), else {"detect": <the Whisper model that checks the language>}: the
    model in use itself for Whisper, Whisper large-v3 for a model beside Whisper.

    A language: {"model": <id of the model that writes the text>, "note": <what the track's progress
    line adds, or None>}. European Portuguese ("pt-PT") always goes to `portugal`. A Whisper model in use
    writes every other language (an English-only one refuses another language later, as before). A
    model beside Whisper writes the languages it lists ("pt" and "pt-BR" count as "pt"); any other
    goes to Whisper large-v3, and the note says so."""
    kind, _, name = in_use.partition(":")
    engine = modelstore.ENGINE_MODELS.get(name) if kind == "speech" else None
    if language is None:
        if engine["english_only"] if engine else modelstore.english_only(name):
            return {"language": "en"}
        return {"detect": DETECT_MODEL if engine else name}
    if language == "pt-PT":
        label = modelstore.WHISPER_MODELS.get(portugal, {}).get("label", f"Whisper {portugal}").split(" (")[0]
        return {"model": f"whisper:{portugal}",
                "note": f"using {label} for European Portuguese" if engine else None}
    if engine is None:
        return {"model": in_use, "note": None}
    base = modelstore.LANGUAGE_VARIANTS.get(language, language)
    if base in engine["languages"]:
        return {"model": in_use, "note": engine["label"]}
    return {"model": f"whisper:{FALLBACK_MODEL}",
            "note": f"{engine['label']} doesn't cover {modelstore.LANG_NAMES.get(base, base)}: "
                    f"using Whisper {FALLBACK_MODEL}"}


# A Whisper model too big for the card itself, however free it is. The limits, by the model's file size: a
# card under 7 GB for the models of about 3 GB (large-v3 took 2.9 and 3.8 times as long on 6 GB, without and
# with word timing, and 1.3 to 1.45 times on 8 GB, 2026-12-25), under 5 GB for those of about 1.5 GB
# (calculated: with word timing they need about 4.5 GB where a 4 GB card has 3.2 left; without it they only just fit,
# or just don't). CAMOES compressed (1.6 GB) is one of the second group. A model beside Whisper that doesn't fit is refused when it loads.
CARD_LIMITS = ((2500, 7), (1200, 5))             # (file size in MB from, card size in GB under)
SMALL_CARD_GB = 5


def card_note(name: str, language: Optional[str] = None) -> Optional[str]:
    """The hint for Whisper model `name` when it is too big for this graphics card (CARD_LIMITS), with what
    fits it instead; None when it isn't, or the card's size can't be read. `language`: a run's, else for
    any the model writes. Nothing is refused, and other programs on the card don't count."""
    model = modelstore.WHISPER_MODELS.get(name, {})    # not modelstore.whisper_entry: that imports PyTorch (_card_total_gb)
    label = model.get("label", f"Whisper {name}")
    limit = next((gb for mb, gb in CARD_LIMITS if model.get("size_mb", 0) >= mb), 0)
    total = _card_total_gb() if limit else None
    if total is None or total >= limit:
        return None
    card = f"this {round(total * 1e9 / 2**30)} GB graphics card"
    language = language or model.get("for_language")
    if total < SMALL_CARD_GB:
        slow, fits = f"{label} is too big for {card} and is likely to run slowly on it.", "Whisper small fits"
    else:
        slow = (f"{label} is too big for {card} and runs slowly on it: in a test with 6 GB, large-v3 took "
                "3 to 4 times as long.")
        ultra = modelstore.ENGINE_MODELS["parakeet-ultra"]
        covered = language and modelstore.LANGUAGE_VARIANTS.get(language, language) in ultra["languages"]
        fits = "Whisper medium fits" if language and not covered else f"{ultra['label']} fits"
        if not language:
            fits += ", or Whisper medium for a language it doesn't cover"
    if language == "pt-PT":                      # chosen, it always runs on the Portugal model (speech_plan)
        if modelstore.pt_default() == "pt-PT":   # and so does Auto-detect's
            fits = "European Portuguese always runs on the Portugal model, whatever model is in use"
        else:
            fits += ", with Language on Auto-detect"
    return f"{slow} {fits}."


def card_notes() -> dict[str, str]:
    """card_note of every Whisper model that has one. A card that can't be read is asked only once."""
    if _card_total_gb() is None:
        return {}
    return {name: note for name in modelstore.WHISPER_MODELS if (note := card_note(name))}


def run_card_note(language: Optional[str] = None) -> Optional[str]:
    """card_note for a run in `language` (None: Auto-detect) with the model in use now: for the Whisper
    model that writes its text, as far as that is known before the run starts, or for large-v3 where it
    adds the punctuation to CAMOES compressed: the bigger of the two."""
    in_use = modelstore.active_speech()
    model = speech_plan(in_use, language, modelstore.portugal_model())["model"] if language else in_use
    kind, _, name = model.partition(":")
    if name == "camoes-int8" and modelstore.punctuation_pass():
        name = "large-v3"
    return card_note(name, language) if kind == "whisper" else None


def _align_reserve_gb(word_timing: bool = True) -> float:
    """Room to keep for one word-timing model, less one already on the card (as _fit_batch); none
    for a run without word timing."""
    if not word_timing:
        return 0.0
    try:
        import torch
        return max(0.0, ALIGN_MODEL_GB - torch.cuda.memory_allocated() / 1e9)
    except Exception:
        return ALIGN_MODEL_GB


def _engine_text(key: str, audio, language: str, device: str, word_timing: bool = True) -> dict:
    """The track's text from model `key` beside Whisper, in WhisperX's shape. Any Whisper model,
    the language checker included, is unloaded before the worker starts, so the two never share
    the card. The batch keeps room for the word-timing model only when `word_timing` is on (a
    worker fitted without it starts again when that room would change its batch, see
    engines.load_model). The track is cut into pieces before the worker is fitted: voice detection
    loads on the first cut and keeps its working memory (about 0.39 GB in all on a 12 GB card,
    2026-12-09), so the fit's reading of the free memory leaves that out, on the first track too."""
    from . import engines
    _drop_whisper()
    modelstore.ensure(modelstore.speech_entry(key))   # downloads visibly if missing
    run = _run_card()
    if run is not None:
        run.watch()                                 # from the speech detection on, which runs on the card
    pieces = _cut_pieces(audio, device)
    kept = engines.loaded()                         # loaded before this run: checked against the card now
    if kept is not None and kept.key == key and _first_use_this_run(kept) and kept.card_moved():
        engines.unload()
    with _cancel_ends_worker():
        try:
            model = engines.load_model(key, reserve_gb=_align_reserve_gb(word_timing))
        except engines.EngineMemoryError as exc:
            if run is not None:
                run.tell(exc.card_warning)          # no room: the run says when that is other programs' doing
            raise
        if model is not kept:
            _mark_used(model)
        if run is not None and model.on_gpu:        # one on the processor says nothing about the card
            run.use(model, key, model.card_warning, model.busy_now)
        with _off_card(not model.on_gpu):
            result = model.transcribe(pieces, language, progress=getattr(_chunk, "fn", None))
    if result.get("engine_errors"):
        serverlog.log("engine", f"{key}: {len(result['engine_errors'])} piece(s) cut short, their text kept as far "
                                "as it got", "warning", console="out")
    return result


# A run parks for a pause outside its GPU turn, so the run that was waiting may already have the
# turn and be transcribing on the cached models. Unloading then left them working but forgotten:
# their VRAM was never freed and the next load made a second copy (~4 GB more on a 12 GB card,
# 2026-11-27). So the models are freed only by whoever holds the turn: at once if it is free,
# otherwise by that run when its turn ends. _unload_lock makes "ask" and "end of turn" one step.
_unload_lock = threading.Lock()
_unload_after_turn = False


def unload_models() -> None:
    """Drop the cached ASR + alignment models and hand their VRAM back to CUDA. Called when a run
    is paused so a paused job stops occupying the GPU; the models reload lazily on the next
    transcribe. While another run has its GPU turn, they are freed when that turn ends."""
    global _unload_after_turn
    if getattr(_chunk, "waiting", False):  # paused while waiting for its turn: nothing on the GPU is
        return                             # this run's, the models there belong to the run using them
    if holding_gpu_turn():
        return _free_models()
    with _unload_lock:
        mine = GPU_TURN.acquire(blocking=False)
        if not mine:
            _unload_after_turn = True
    if mine:
        try:
            _free_models()
        finally:
            with _unload_lock:
                _unload_after_turn = False            # anyone asking meanwhile: done just now
                GPU_TURN.release()


def _free_models() -> None:
    global _whisper_name
    from . import engines
    engines.unload()                   # a model beside Whisper: its worker ends, all its memory freed
    _release_loaded()
    _load_model.cache_clear()
    _whisper_name = None
    _load_align.cache_clear()
    _load_vad.cache_clear()
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _drop_whisper() -> None:
    """Unload the Whisper model loaded now, if any; the word-timing model stays."""
    global _whisper_name
    if _whisper_name is None:
        return
    _release_loaded()
    _load_model.cache_clear()
    _whisper_name = None
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def models_on_gpu() -> dict:
    """Whether a speech model (a Whisper model, or a model beside Whisper in its worker) and a
    word-timing model are loaded right now."""
    from . import engines
    return {"speech": _load_model.cache_info().currsize > 0 or engines.loaded() is not None,
            "word_timing": _load_align.cache_info().currsize > 0}


# Another program wants the GPU (release-gpu): free the models now, under the GPU turn as
# unload_models does, but never later: a run that has the turn keeps its models. A run asking for
# its turn meanwhile waits for the unload to end, then loads them again.
_release_lock = threading.Lock()


def release_models() -> Optional[dict]:
    """Unload the models at once if no run has its GPU turn. Returns what was loaded before (see
    models_on_gpu), or None when a run has the turn (nothing is freed then)."""
    global _unload_after_turn
    with _release_lock:                               # a second release waits, then finds nothing loaded
        with _unload_lock:
            if not GPU_TURN.acquire(blocking=False):
                return None
        try:
            loaded = models_on_gpu()
            _free_models()
        finally:
            with _unload_lock:
                _unload_after_turn = False            # anyone asking meanwhile: done just now
                GPU_TURN.release()
        return loaded


class _PdhValue(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("pad", ctypes.c_ulong), ("value", ctypes.c_longlong)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("value", _PdhValue)]


def gpu_memory_mb(exact: bool = False) -> Optional[int]:
    """GPU memory this server holds, in MB: everything this process has in the card's own memory
    (models, PyTorch's working memory, the CUDA context), as Task Manager shows it, plus the engine
    worker's while a model beside Whisper is loaded (app.engines). Read from Windows' "GPU Process
    Memory" counter, since nvidia-smi can't tell per process on a Windows display card (WDDM) and
    PyTorch doesn't see the speech model's memory (CTranslate2). None where it can't be read; with
    `exact`, also None when the worker's part can't be read (otherwise it counts as 0). About 0.3 s
    the first time (Windows loads its counters), about 1 ms after."""
    own = _own_gpu_mb()
    from . import engines
    worker = engines.loaded()
    if own is None or worker is None or not worker.pid:
        return own
    from .engine_worker import process_gpu_mib
    mib = process_gpu_mib(worker.pid).get("dedicated_mib")
    return None if exact and mib is None else own + (mib or 0)


def _own_gpu_mb() -> Optional[int]:
    """This process's own part of gpu_memory_mb."""
    if os.name != "nt":
        return None
    try:
        pdh = ctypes.WinDLL("pdh")
        query, counter = ctypes.c_void_p(), ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
            return None
        try:
            path = f"\\GPU Process Memory(pid_{os.getpid()}_*)\\Dedicated Usage"
            if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)):
                return None
            r = pdh.PdhCollectQueryData(query) & 0xFFFFFFFF
            if r == 0x800007D5:                       # PDH_NO_DATA: no instance, the process never used the GPU
                return 0
            size, n = ctypes.c_ulong(0), ctypes.c_ulong(0)
            if r or pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n),
                                                     None) & 0xFFFFFFFF != 0x800007D2:   # PDH_MORE_DATA
                return None
            buf = (ctypes.c_byte * size.value)()
            if pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n), buf):
                return None
            items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
            return round(sum(items[i].value.value for i in range(n.value)) / 2**20)
        finally:
            pdh.PdhCloseQuery(query)
    except Exception:
        return None


# Portugal runs on CAMOES with Portugal punctuation (#23) use two models per track, CAMOES for the
# words and large-v3 for the capitals and punctuation, and the card holds one at a time. Track after
# track, both loaded again for every track: 39 short parliament pieces took 347 s in one batch,
# against 51 s for CAMOES alone (2026-12-08). So the pipeline runs a "first pass" over a group of
# tracks before the usual one (pipeline._first_pass): transcribe_track inside first_pass()
# does only the large-v3 part (the language check too, for Auto-detect) and keeps the result in this
# thread's stash (first_pass_results); the usual pass then loads CAMOES once and takes large-v3's
# text from the stash. The words are the same as track by track: the same models write the same
# audio, only in another order.
@contextmanager
def first_pass_results():
    """Keep this thread's first-pass results (see above) while inside, and drop them at the end."""
    prev = getattr(_chunk, "stash", None)
    _chunk.stash = {}
    try:
        yield
    finally:
        _chunk.stash = prev


@contextmanager
def first_pass():
    """transcribe_track inside does only the first pass (see above) and returns None."""
    prev = getattr(_chunk, "first", False)
    _chunk.first = True
    try:
        yield
    finally:
        _chunk.first = prev


def in_first_pass() -> bool:
    return getattr(_chunk, "first", False)


def _stashed(key: tuple):
    """A first-pass result for this thread, taken out of the stash; None when there is none."""
    stash = getattr(_chunk, "stash", None)
    return stash.pop(key, None) if stash is not None else None


def _detect(name: str, audio, compute_type: str, device: str, digest: Optional[str],
            word_timing: bool = True, report: bool = True) -> dict[str, float]:
    """Each language's probability for `audio` by Whisper `name` (language_probs), or the first
    pass's answer for the same audio and model. `report`: see _load_whisper."""
    probs = _stashed(("detect", digest, name)) if digest else None
    if probs is not None:
        return probs
    with _gpu_turn():
        from . import engines
        engines.unload()                 # the worker never shares the card with a Whisper model
        modelstore.ensure(modelstore.whisper_entry(name))   # downloads visibly if missing
        return language_probs(_load_whisper(name, compute_type, device, word_timing, report), audio)


def _punctuation_text(audio, compute_type: str, device: str, batch_size: int, lo: float, hi: float,
                      word_timing: bool = True) -> str:
    """large-v3's text for a Portugal track (#23), its progress reported into [lo, hi]. Called inside
    the GPU turn."""
    if _whisper_name != "large-v3":      # the first pass's next track finds it loaded already
        unload_models()                  # one model in VRAM at a time (12 GB cards)
    with _off_card():
        modelstore.ensure(modelstore.whisper_entry("large-v3"))
    v3 = _transcribe_counted(_load_whisper("large-v3", compute_type, device, word_timing), audio, lo, hi,
                             batch_size=batch_size, language="pt")
    return " ".join(s["text"] for s in v3["segments"])


def _first_pass_track(audio_path, in_use: str, language: Optional[str], pt_default: Optional[str],
                      mine: list[str], digest: Optional[str], compute_type: str, device: str,
                      batch_size: int, word_timing: bool = True) -> None:
    """transcribe_track's first pass for a track that may be European Portuguese with Portugal
    punctuation (see first_pass_results): the language check for Auto-detect, then, for Portuguese
    treated as Portugal's, large-v3's text. Both go to the stash; nothing is cached."""
    import whisperx
    if digest is None:                           # no stash to keep it in
        return None
    audio = whisperx.load_audio(str(audio_path))
    if language is None:
        check = speech_plan(in_use, None)
        if "detect" not in check:                # an English-only model: never Portuguese
            return None
        probs = _detect(check["detect"], audio, compute_type, device, None, word_timing,
                        report=in_use.startswith("whisper:"))
        _chunk.stash[("detect", digest, check["detect"])] = probs
        used = set(mine) | ({"pt"} if pt_default else set())
        if choose_language(probs, sorted(used) if mine else []) != "pt" or pt_default != "pt-PT":
            return None
    with _gpu_turn():
        _chunk.stash[("punct", digest)] = _punctuation_text(audio, compute_type, device, batch_size, 0.0, 1.0,
                                                            word_timing)
    return None


def transcribe_track(
    audio_path: str | Path,
    *,
    model_name: Optional[str] = None,
    compute_type: str = COMPUTE_TYPE,
    device: str = DEVICE,
    batch_size: int = BATCH_SIZE,
    cache: Optional[Cache] = None,
    language: Optional[str] = LANGUAGE,
    word_timing: bool = True,
) -> Optional[dict]:
    """Transcribe + align one mono/16k WAV. Returns the WhisperX output dict (cache-aware).
    `language` (e.g. "en") forces both transcription and alignment to that code; None
    auto-detects from speech across the file (the output then also has "language_probability").
    A chosen language fetches its align model on first use; an auto-detected one asks first when
    that download is big and the language isn't one the user listed (see asking()). `model_name`
    None = the speech model chosen in the Models tab.
    `word_timing` False skips alignment: no word-timing model is loaded, downloaded or asked
    about, lines keep Whisper's own timings without words (one line per stretch of speech, up to
    30 s, not per sentence), and the output has "word_timing": False (#39; alignment takes about
    as long as the transcription itself, or longer).
    A chosen language is checked against what a multilingual Whisper model hears before it writes the
    text (_listen); where they clearly disagree, the output has "heard" and "heard_confidence".
    With a model beside Whisper in use, speech_plan decides which model writes the text (and which
    checks the language); the output's "model" is the id of the model that wrote it.
    Inside first_pass() it does only the first pass and returns None (see first_pass_results)."""
    import whisperx

    in_use = f"whisper:{model_name}" if model_name else modelstore.active_speech()
    kind, _, model_name = in_use.partition(":")
    if kind == "speech":                         # a re-pinned file never reuses an old result
        model_name = f"{in_use}@{modelstore.ENGINE_MODELS[model_name]['revision']}"
    auto = language is None
    # Auto-detect: what steers the guess is part of the key, since it decides the language and model.
    pt_default = modelstore.pt_default() if auto else None
    mine = modelstore.my_languages() if auto else []

    # A forced language with no alignment model caches under its own tag, so adding a model for
    # it later re-aligns instead of reusing the unaligned result.
    # ponytail: auto-detect can't know the language up front, so an unaligned auto-detect result
    # stays cached under the normal tag; Clear cache re-runs it if a model is added later.
    base_lang = modelstore.LANGUAGE_VARIANTS.get(language, language)
    tag = ALIGN_TAG if (base_lang is None or has_align_model(base_lang)) else "none"
    if not word_timing:
        # Its own tag, not "none": a run without word timing and one with it never get each
        # other's result, whatever the language and whether it has a model.
        tag = NO_WORDS_TAG
    punct = modelstore.punctuation_pass() and "pt-PT" in (language, pt_default)
    if punct:                                    # a merged result isn't a CAMOES-only one
        tag += "+punct"
    steer = "+".join(x for x in (pt_default, ",".join(mine)) if x)
    key_lang = language or (f"auto:{steer}" if steer else None)
    if language == "pt-PT":                      # European Portuguese runs on the Portugal model, whatever is chosen
        model_name = modelstore.portugal_model()
    key = cache_key(audio_path, model_name, tag, key_lang) if cache else None
    # Auto-detect treating Portuguese as Portugal's, with large-v3 or the compressed CAMOES as the
    # Portugal model: a track that turns out European Portuguese is saved under a key of its own, so a
    # result of the full CAMOES saved under the usual key (before the Portugal model setting, or with
    # CAMOES chosen) isn't taken for it, and is still there when the full CAMOES writes again. Every
    # other language keeps the usual key, and its saved results.
    portugal = modelstore.portugal_model() if auto else None
    pt_key = (cache_key(audio_path, model_name, tag, f"{key_lang}|pt-PT={portugal}")
              if cache and pt_default == "pt-PT" and portugal != "camoes" else None)
    first = in_first_pass()
    if first and not punct:                      # nothing to do ahead for this track
        return None
    hit = cache.get(key) if cache else None
    # The compressed CAMOES used to save under the usual key too: its text is only for itself, not for
    # the full one downloaded since. (A result that names no model, from before 2026-12-05, counts as the
    # full one's.)
    compressed = (hit is not None and hit.get("language") == "pt-PT"
                  and hit.get("model") == "whisper:camoes-int8")
    if compressed and portugal == "camoes":
        hit = None
    if pt_key and (hit is None or hit.get("language") == "pt-PT") and not (compressed and portugal == "camoes-int8"):
        hit = cache.get(pt_key)
    # Going without word timing, chosen at a run's question, used to be saved under the key for a result with it.
    if word_timing and hit is not None and hit.get("word_timing") is False:
        hit = None
    if hit is not None:
        if first:
            return None
        _chunk.hits = cache_tally()[0] + 1
        serverlog.log("cache", f"{audio_path}: saved result reused, not transcribed again")
        _report_heard(hit)
        return hit
    if run := _run_card():
        run.next_track()
    digest = file_sha256(audio_path) if punct and getattr(_chunk, "stash", None) is not None else None
    if first:
        return _first_pass_track(audio_path, in_use, language, pt_default, mine, digest,
                                 compute_type, device, batch_size, word_timing)
    _chunk.fresh = cache_tally()[1] + 1

    audio = model = align_model = metadata = None
    ran_engine = False
    try:
        audio = whisperx.load_audio(str(audio_path))
        confidence = None
        check = speech_plan(in_use, None) if auto else {}
        if "language" in check:                  # an English-only model
            language = check["language"]
        elif auto:
            # A model beside Whisper reports for itself once it loads: the checker's bigger batch, squeezed
            # or not, says nothing about it.
            probs = _detect(check["detect"], audio, compute_type, device, digest, word_timing,
                            report=kind == "whisper")
            used = set(mine) | ({"pt"} if pt_default else set())      # a Portuguese default counts as using it
            language = choose_language(probs, sorted(used) if mine else [])
            confidence = probs[language]
            _note_detected(language, confidence)
            entry = modelstore.align_entry(language) if has_align_model(language) else None
            choice = None
            if (word_timing and entry and language not in used and entry.size_mb > ASK_OVER_MB
                    and not modelstore.is_installed(entry)):
                choice, other = _ask_download(language, confidence, entry, probs)   # no turn held: others run meanwhile
            if choice == "skip":
                word_timing = False
                if cache:                        # from here on it is a run asked to go without: its key, its saved result
                    key = cache_key(audio_path, model_name, NO_WORDS_TAG + ("+punct" if punct else ""), key_lang)
                    hit = cache.get(key)
                    if hit is not None:
                        _chunk.hits, _chunk.fresh = cache_tally()[0] + 1, cache_tally()[1] - 1
                        serverlog.log("cache", f"{audio_path}: saved result reused, not transcribed again")
                        return hit
            elif choice == "language":           # the user's pick: as if chosen in a Language dropdown, saved so too
                audio = None
                _chunk.fresh = cache_tally()[1] - 1          # counted again below
                return transcribe_track(audio_path, model_name=in_use.partition(":")[2] if kind == "whisper" else None,
                                        compute_type=compute_type, device=device, batch_size=batch_size, cache=cache,
                                        language=other, word_timing=word_timing)
            elif language == "pt" and pt_default:
                language = pt_default

        # One run at a time on the shared models; while another run has the GPU, say so.
        with _gpu_turn():
            began = time.perf_counter()
            plan = speech_plan(in_use, language,
                               modelstore.portugal_model() if language == "pt-PT" else "large-v3")
            text_model = plan["model"]
            if plan["note"]:
                _note(plan["note"])
            whisper_lang = modelstore.LANGUAGE_VARIANTS.get(language, language)
            two_pass = False
            v3_text = None
            heard = {}
            if text_model.startswith("speech:"):
                ran_engine = True
                result = _engine_text(text_model.partition(":")[2], audio, whisper_lang, device, word_timing)
            else:
                model_name = text_model.partition(":")[2]
                if whisper_lang != "en" and modelstore.english_only(model_name):
                    raise ValueError(f"Whisper {model_name} only transcribes English. Choose another speech model "
                                     f"in the Models tab, or set Language to English or Auto-detect.")
                two_pass = punct and language == "pt-PT"
                if two_pass and digest:
                    v3_text = _stashed(("punct", digest))
                from . import engines
                engines.unload()                         # the worker never shares the card with this model
                modelstore.ensure(modelstore.whisper_entry(model_name))   # downloads visibly if missing
                model = _load_whisper(model_name, compute_type, device, word_timing)
                # A model that knows one language, or was made for one, can't tell which it hears.
                if (not auto and not modelstore.english_only(model_name)
                        and "for_language" not in modelstore.WHISPER_MODELS.get(model_name, {})):
                    heard = _listen(model, audio, language)
                    _report_heard({"language": language, **heard})
                result = _transcribe_counted(model, audio, 0.0, 0.5 if two_pass and v3_text is None else 1.0,
                                             batch_size=batch_size, language=whisper_lang)  # VAD on by default
            if two_pass:                                 # #23: large-v3's capitals and punctuation on CAMOES's words
                model = None
                if v3_text is None:
                    v3_text = _punctuation_text(audio, compute_type, device, batch_size, 0.5, 1.0, word_timing)
                texts = merge_punctuation([s["text"] for s in result["segments"]], v3_text)
                for s, t in zip(result["segments"], texts):
                    s["text"] = t

            detected = result.get("language", "en")
            serverlog.log("transcribe", f"{audio_path}: {len(result['segments'])} piece(s) written by {text_model} "
                                        f"({detected}) in {time.perf_counter() - began:.1f} s")
            entry = modelstore.align_entry(detected) if word_timing and has_align_model(detected) else None
            if entry:
                began = time.perf_counter()
                if fn := getattr(_chunk, "fn", None):    # word timing has no progress of its own: say it started
                    fn(1.0, aligning=True)
                with _off_card():
                    modelstore.ensure(entry)
                align_model, metadata = _load_align(detected, device)
                from whisperx import alignment
                alignment.print = _print_without_text
                segments = whisperx.align(
                    result["segments"], align_model, metadata, audio, device,
                    return_char_alignments=False,
                )["segments"]
                align_model = metadata = None
                # A word-timing model bigger than the room the batch size leaves for one (the two
                # Norwegian ones are 3.9 GB) goes straight back: left in, the next file's batch
                # spilled into system memory, 63 s instead of 16 s for 8 min on a 12 GB card (#38).
                if entry.size_mb > ALIGN_MODEL_GB * 1000:
                    _drop_align()
                # Word timing leaves 1.1-1.7 GB of PyTorch's spare working memory on the GPU, on top of
                # its model. The next track's batch then spilled into system memory: 41-57 s instead of
                # 6.7 s for a 7 min track on a 12 GB card, 2026-11-09. Hand it back.
                import torch
                torch.cuda.empty_cache()
                serverlog.log("align", f"{audio_path}: word timing ({detected}) in {time.perf_counter() - began:.1f} s")
            else:
                # No word-timing model for this language (or the user chose to go without): keep
                # Whisper's line timings rather than fail the run. Lines have no words, so SRT splits
                # inside a long line are estimated.
                serverlog.log("align", f"no word-timing model {'for' if word_timing else 'used for'} language "
                                       f"'{detected}'; keeping line timings only", "warning" if word_timing else "info",
                              console="out")
                segments = [{"start": s["start"], "end": s["end"], "text": s["text"], "words": []}
                            for s in result["segments"]]

            # Label results with the variant ("pt-PT" / "pt-BR") when one was chosen or defaulted to.
            output = {"language": language if language in modelstore.LANGUAGE_VARIANTS else detected,
                      "segments": segments, "model": text_model, **heard}
            if confidence is not None:                   # Auto-detect chose it: how sure it was
                output["language_probability"] = round(confidence, 3)
            if not word_timing:                          # skipped by choice: the option, or the "skip" answer
                output["word_timing"] = False
            if cache:
                cache.put(pt_key if pt_key and output["language"] == "pt-PT" else key, output)
            return output
    except BaseException:
        # A track that stops part-way after using the worker (Cancel, during the text or the word
        # timing after it, or an error) ends it, which frees all of its memory. A run canceled while
        # it waited for its turn never used it: the worker then belongs to the run that has the turn.
        if ran_engine:
            from . import engines
            engines.unload()
        raise
    finally:
        # This call's frame can outlive it: a library that failed an optional import keeps that
        # error, and with it the whole stack that first imported the library, which is whichever
        # run came first when nothing else had (a CLI / MCP run on a fresh server). Its locals then
        # held that run's audio and word-timing model, the model on the GPU, until the server
        # restarted, whatever the caches dropped (#38). So let go of them here.
        audio = model = align_model = metadata = None
