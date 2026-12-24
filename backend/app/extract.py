"""ffmpeg extraction — audio stream -> mono / 16 kHz / pcm_s16le WAV (FR-IN-5/6, Appendix A).

WhisperX expects mono 16 kHz PCM. Each extracted file lands in a temp dir and is deleted
after transcription (NFR-3). Use `extract_track` for one stream, or `extracted_audio` as a
context manager that cleans up automatically.
"""

from __future__ import annotations

import contextlib
import contextvars
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Iterator, Optional

from . import NO_WINDOW, serverlog
from .leftovers import new_dir, tie, working_dir


def unreadable(name: str) -> str:
    """What a run says about a file ffmpeg can't take any audio from (the reason, as a job's or batch
    row's error; the page puts it after "Couldn't ...:")."""
    return f"couldn't read any audio from {name}"


def no_track(names: list[str]) -> str:
    """What a run says when none of its files (`names`) has a ticked track, so there is nothing to transcribe."""
    return f"no track is chosen in {names[0] if len(names) == 1 else f'any of the {len(names)} files'}"


class ExtractionStopped(Exception):
    """An extraction was stopped part-way by a cancel (or Shutdown): its ffmpeg has ended and the
    part of the audio it had written is deleted, so nothing of it is used or kept."""


STOP_CHECK_SECONDS = 0.1     # how often a running extraction looks at its stop check
_running: dict = {}          # ffmpeg process -> the files it writes, while it runs (see stop_all)
_stopped: set = set()        # the processes stop_all ended
_running_lock = threading.Lock()
_closing = False             # the server is ending (close): no extraction starts from then on


def _end(proc: subprocess.Popen, outputs: list[Path]) -> None:
    """End an extraction's ffmpeg and delete what it had written. ffmpeg starts no processes of its
    own, so ending it leaves nothing running, and once it has exited its files can be deleted."""
    proc.kill()
    proc.wait()
    for out in outputs:
        Path(out).unlink(missing_ok=True)


def stop_all() -> None:
    """End every extraction that is running and delete what each had written (Shutdown: the server
    exits next, and an ffmpeg started by it would otherwise run on to the end of its file)."""
    with _running_lock:
        running = list(_running.items())
        _stopped.update(proc for proc, _ in running)
    for proc, outputs in running:
        _end(proc, outputs)


def close() -> None:
    """The server is ending without Shutdown (Ctrl+C, Ctrl+Break): end every running
    extraction and start no new one, so nothing waits for an ffmpeg before the process can exit."""
    global _closing
    with _running_lock:
        _closing = True
    stop_all()


def _ffmpeg(args: list[str], src: str | Path, outputs: list[Path],
            stop: Optional[Callable[[], bool]] = None) -> None:
    """Run ffmpeg, writing `outputs`. When it fails, its command line and its own output go to the
    server log, and the run gets the plain sentence (unreadable) naming the file. While it runs,
    `stop()` is asked every STOP_CHECK_SECONDS: once it is true ffmpeg is ended, its partial outputs
    are deleted and ExtractionStopped is raised."""
    if _closing:
        raise ExtractionStopped()
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    tie(proc)                    # it ends with the server, however the server ends
    with _running_lock:
        closing = _closing       # close() may have come between the check above and here
        if not closing:
            _running[proc] = outputs
    if closing:
        _end(proc, outputs)
        raise ExtractionStopped()
    try:
        while True:
            try:
                _, err = proc.communicate(timeout=STOP_CHECK_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop():
                    _end(proc, outputs)
                    raise ExtractionStopped() from None
    finally:
        with _running_lock:
            _running.pop(proc, None)
            ended = proc in _stopped
            _stopped.discard(proc)
    if ended:
        raise ExtractionStopped()
    if proc.returncode:
        out = err.decode("utf-8", "replace") if isinstance(err, bytes) else (err or "")
        serverlog.log("ffmpeg", f"failed on {src} (exit {proc.returncode}): {subprocess.list2cmdline(map(str, args))}\n"
                                f"{out.strip()}", "error", console="err")
        raise RuntimeError(unreadable(Path(src).name))


# Keeps the audio on the file's own clock: silence where a track starts later than the file or has a hole in
# its timestamps, so a time in the wav is the time in the file. A difference under 0.1 s is left as it is (at
# the start by asetpts, later by aresample itself): encoders leave a few ms, and filling them would change
# the audio of ordinary files, and so the hash their saved results are kept under.
_ON_CLOCK = "asetpts='if(lt(STARTPTS*TB,0.1),PTS-STARTPTS,PTS)',aresample=async=1:first_pts=0"


def extract_track(src: str | Path, track_index: int, dest: str | Path,
                  stop: Optional[Callable[[], bool]] = None) -> Path:
    """Extract audio stream `track_index` (0-based among audio streams) to `dest` as
    mono/16k/pcm_s16le. Mirrors Appendix A: `-map 0:a:N -ac 1 -ar 16000 -c:a pcm_s16le`, on the
    file's clock (_ON_CLOCK). `stop()` true ends it at once: ExtractionStopped (see _ffmpeg)."""
    dest = Path(dest)
    _ffmpeg(["ffmpeg", "-y", "-i", str(src),
             "-map", f"0:a:{track_index}", "-af", _ON_CLOCK,
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav",
             str(dest)], src, [dest], stop)
    return dest


def extract_sample(src: str | Path, track_index: int, dest: str | Path,
                   start: float = 0.0, duration: float = 8.0) -> Path:
    """Extract a short audition clip (FR-TK-3) so the user can confirm a track's label.
    Input-side seek (`-ss` before `-i`) keeps it fast even on multi-hour files."""
    dest = Path(dest)
    subprocess.run(
        ["ffmpeg", "-y", "-ss", str(start), "-t", str(duration), "-i", str(src),
         "-map", f"0:a:{track_index}", "-af", _ON_CLOCK,
         "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav",
         str(dest)],
        check=True, capture_output=True, creationflags=NO_WINDOW,
    )
    return dest


def extract_tracks(src: str | Path, track_indices: list[int], dest_dir: str | Path,
                   stop: Optional[Callable[[], bool]] = None) -> dict[int, Path]:
    """Extract several audio tracks in ONE ffmpeg pass (reads the source file once) to
    mono/16k/pcm_s16le. Returns {track_index: wav_path}. Much faster than one read per track
    on large multi-track files. `stop()` true (a cancel) ends it at once: ExtractionStopped, and
    none of the tracks is left on disk (see _ffmpeg)."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    args = ["ffmpeg", "-y", "-i", str(src)]
    outs: dict[int, Path] = {}
    for ti in track_indices:
        dest = dest_dir / f"track_{ti}.wav"
        args += ["-map", f"0:a:{ti}", "-af", _ON_CLOCK, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(dest)]
        outs[ti] = dest
    _ffmpeg(args, src, list(outs.values()), stop)
    serverlog.log("extract", f"{src}: {len(outs)} track(s) extracted in {time.perf_counter() - started:.2f} s")
    return outs


def extract_ahead(items: list, extract_one: Callable, *,
                  is_cancelled: Optional[Callable[[], bool]] = None,
                  on_wait: Optional[Callable[[object], None]] = None) -> Iterator[tuple]:
    """Yield ``(item, extract_one(item))`` in order, running the NEXT item's extraction in a
    background thread (prefetch depth 1) while the consumer handles the current one. A single
    worker means at most one item is extracted ahead, so the GPU stays fed without piling up
    disk usage. Stops prefetching once ``is_cancelled()`` is true; an extraction error surfaces
    when its item is reached (per-item isolation — it is not swallowed in the worker thread).

    ``on_wait(item)`` fires the instant an item becomes the consumer's active work — right before
    we block on its extraction. Anything still extracting at that point was not hidden behind the
    previous item, so a per-item timer started here counts the un-prefetched extraction wait plus
    the work that follows, without double-counting the overlap (FR timer accuracy)."""
    if not items:
        return
    is_cancelled = is_cancelled or (lambda: False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        start = lambda item: pool.submit(contextvars.copy_context().run, extract_one, item)
        fut = start(items[0])
        for i, item in enumerate(items):
            if on_wait:
                on_wait(item)
            # Not started ahead because of a cancel, and asked for before the consumer noticed the cancel: the
            # extraction's own stop check, or the consumer's next one, ends the run.
            result = (fut or start(item)).result()      # block until this item is extracted
            fut = start(items[i + 1]) if i + 1 < len(items) and not is_cancelled() else None
            yield item, result


def concat_wavs(wav_paths: list[str | Path], dest: str | Path) -> tuple[float, list[float]]:
    """Concatenate mono/16k wavs (in order) into one combined wav. Returns
    (total_duration, boundaries) where boundaries[i] is the start time of file i."""
    import numpy as np
    import soundfile as sf

    parts, boundaries, total, sr = [], [], 0.0, 16000
    for p in wav_paths:
        data, sr = sf.read(str(p), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        boundaries.append(total)
        total += len(data) / sr
        parts.append(data)
    combined = np.concatenate(parts) if parts else np.zeros(0, dtype="float32")
    sf.write(str(dest), combined, sr, subtype="PCM_16", format="WAV")
    return total, boundaries


def extract_clip(src: str | Path, dest: str | Path, start: float, duration: float,
                 num_streams: int, track: int | None = None) -> Path:
    """Extract a short preview clip starting at `start`. By default a downmix of all audio
    streams (hear the whole moment); pass `track` to isolate one stream (`-map 0:a:track`) so a
    per-line preview plays only that speaker's mic. Input-side seek (`-ss` before `-i`) is
    instant even on a 50+ GB / multi-hour file — it never reads the whole container."""
    dest = Path(dest)
    if track is not None:
        amap = ["-map", f"0:a:{track}", "-af", _ON_CLOCK]
    elif num_streams <= 1:
        amap = ["-map", "0:a:0", "-af", _ON_CLOCK]
    else:                                # each stream on the clock first: amix mixes from their first samples
        timed = "".join(f"[0:a:{i}]{_ON_CLOCK}[a{i}];" for i in range(num_streams))
        inputs = "".join(f"[a{i}]" for i in range(num_streams))
        amap = ["-filter_complex", f"{timed}{inputs}amix=inputs={num_streams}:duration=longest[a]",
                "-map", "[a]"]
    subprocess.run(
        ["ffmpeg", "-y", "-ss", str(start), "-t", str(duration), "-i", str(src),
         *amap, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(dest)],
        check=True, capture_output=True, creationflags=NO_WINDOW,
    )
    return dest


def compute_peaks(wav_path: str | Path, buckets: int = 2000, start: float | None = None,
                  end: float | None = None, normalize: bool = True) -> list[float]:
    """Downsample a mono/16k wav into `buckets` per-bucket max-abs amplitudes, normalized to
    [0, 1]. Read bucket-by-bucket so a multi-hour track never lands fully in memory. Feeds the
    frontend waveform — the browser draws this instead of downloading the audio.
    `start`/`end` (seconds) limit it to a window; `normalize=False` returns raw amplitudes."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(str(wav_path)) as f:
        total = len(f)
        lo = max(0, min(total, int((start or 0) * f.samplerate)))
        hi = total if end is None else max(lo, min(total, int(end * f.samplerate)))
        if hi <= lo:
            return []
        buckets = max(1, min(buckets, hi - lo))
        step = (hi - lo) / buckets
        peaks: list[float] = []
        for i in range(buckets):
            s = lo + int(i * step)
            e = hi if i == buckets - 1 else lo + int((i + 1) * step)
            f.seek(s)
            block = f.read(max(1, e - s), dtype="float32", always_2d=False)
            if getattr(block, "ndim", 1) > 1:
                block = block.mean(axis=1)
            peaks.append(float(np.abs(block).max()) if len(block) else 0.0)
    if not normalize:
        return peaks
    scale = max(peaks) or 1.0
    return [round(p / scale, 4) for p in peaks]


def fine_peaks(wav_path: str | Path, max_values: int = 1_000_000, max_hop: int = 80):
    """Loudest sample (absolute, 16-bit) per `hop` samples of a mono 16-bit wav, read in blocks so
    a multi-hour file never lands fully in memory. hop is 80 samples (5 ms at 16 kHz), finer for a
    file under about 83 minutes so it still gets about `max_values` values (down to one sample a
    value), and a short file can be zoomed in without steps. 2 bytes a value: 2 MB up to 83
    minutes, about 4 MB for 3 hours. Returns the uint16
    array and the seconds per value; peaks_window answers any stretch of it."""
    import numpy as np
    import soundfile as sf

    parts = []
    with sf.SoundFile(str(wav_path)) as f:
        hop = max(1, min(max_hop, len(f) // max_values))
        for block in f.blocks(blocksize=hop * 20000, dtype="int16", always_2d=False):
            a = np.abs(block.astype(np.int32))
            if a.ndim > 1:
                a = a.max(axis=1)
            parts.append(np.maximum.reduceat(a, np.arange(0, len(a), hop)).astype(np.uint16))
        grain = hop / f.samplerate
    return (np.concatenate(parts) if parts else np.zeros(0, np.uint16)), grain


def peaks_window(fine, grain: float, start: float | None, end: float | None, buckets: int):
    """`buckets` loudest values (0..1, scaled by the whole file's loudest) for start..end seconds
    of a fine_peaks array; fewer when the stretch holds fewer values. Returns them with the
    stretch they really cover, which snaps to the values' grain."""
    import math
    import numpy as np

    n = len(fine)
    i0 = max(0, min(n, int((start or 0) / grain)))
    i1 = n if end is None else max(i0, min(n, math.ceil(end / grain)))
    if i1 <= i0:
        return [], i0 * grain, i0 * grain
    k = max(1, min(buckets, i1 - i0))
    vals = np.maximum.reduceat(fine[i0:i1], np.arange(k) * (i1 - i0) // k)
    scale = float(fine.max()) or 1.0
    return np.round(vals / scale, 4).tolist(), i0 * grain, i1 * grain


LOUDNESS_HOP = 0.05   # seconds per loudness frame


def loudness_profile(wav_path: str | Path, hop: float = LOUDNESS_HOP):
    """Mean-square amplitude per `hop` seconds of a mono/16k wav, read in ~10 s blocks so a
    multi-hour track never lands fully in memory. 20 numbers per second (~0.6 MB per hour), so
    it's kept after the temp wav is deleted and used to compare mics on a suspected bleed."""
    import numpy as np
    import soundfile as sf

    parts = []
    with sf.SoundFile(str(wav_path)) as f:
        n = max(1, int(f.samplerate * hop))
        for block in f.blocks(blocksize=n * 200, dtype="float32", always_2d=False):
            if block.ndim > 1:
                block = block.mean(axis=1)
            starts = np.arange(0, len(block), n)
            sizes = np.diff(np.append(starts, len(block)))
            parts.append(np.add.reduceat(block.astype(np.float64) ** 2, starts) / sizes)
    return np.concatenate(parts) if parts else np.zeros(0)


def span_rms(profile, start: float, end: float, hop: float = LOUDNESS_HOP) -> float:
    """RMS loudness of a loudness_profile between `start` and `end` seconds (0 outside the audio)."""
    import math
    i = max(0, int(start / hop))
    j = max(i + 1, math.ceil(end / hop))
    frames = profile[i:j]
    return float(math.sqrt(frames.mean())) if len(frames) else 0.0


@contextlib.contextmanager
def extracted_audio(src: str | Path, track_indices: list[int]) -> Iterator[list[Path]]:
    """Extract the given tracks into a folder in the working folder, yield their paths, delete the dir on exit.

    Honors FR-IN-6 / NFR-3: temp audio is removed once the caller (transcription) is done.
    """
    src = Path(src)
    tmpdir = new_dir(working_dir(), "whispermerger_")
    try:
        paths = [
            extract_track(src, ti, tmpdir / f"{src.stem}_track{ti}.wav")
            for ti in track_indices
        ]
        yield paths
    finally:
        for p in tmpdir.glob("*"):
            p.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            tmpdir.rmdir()
