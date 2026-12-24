"""WhisperX-output cache (PRD §8.8, FR-CA-*).

Keyed by SHA-256 of the audio file (OQ-4 lean: file hash, re-encode busts it — acceptable
v1) plus model version plus alignment model, so a cached entry is only reused when the audio
*and* the models match. Skips 30+ minutes of recompute when merge logic is tweaked and the
same session is reprocessed (SM-4).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

_CHUNK = 1 << 20  # 1 MiB


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def cache_key(audio_path: str | Path, model: str, align_model: str,
              language: str | None = None) -> str:
    """Stable key for one transcription: audio content + model + alignment model + the
    requested language ("auto" when unset, so an auto-detect run can't collide with a
    forced-language one)."""
    digest = file_sha256(audio_path)
    lang = language or "auto"
    return hashlib.sha256(f"{digest}|{model}|{align_model}|{lang}".encode()).hexdigest()


def _once_free(fn: Callable):
    """fn(), tried again for up to 2 s while Windows refuses it: a file being swapped in can't be opened
    for a moment, and one that is open (another thread, another program) can't be replaced."""
    until = time.monotonic() + 2
    while True:
        try:
            return fn()
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.005)


def read_whole(path: Path) -> str:
    """The text of a file that write_whole writes."""
    return _once_free(lambda: path.read_text(encoding="utf-8"))


def write_whole(path: Path, text: str) -> None:
    """Write `text` to `path` in one step: into a file beside it, swapped in once it is complete. Whoever
    reads `path` meanwhile gets the text before or the new one, and a write that stops half-way (the
    server ended, the disk full) leaves the one before."""
    part = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.part")
    try:
        with open(part, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _once_free(lambda: os.replace(part, path))
    finally:
        part.unlink(missing_ok=True)


class Cache:
    """Filesystem JSON cache of WhisperX outputs."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def get(self, key: str) -> dict | None:
        """The saved result, or None when there is none. One that can't be read (half-written, damaged)
        counts as none: the track is transcribed again and saved over it."""
        p = self._path(key)
        if not p.exists():
            return None
        try:
            return json.loads(read_whole(p))
        except (OSError, ValueError):
            return None

    def put(self, key: str, whisperx_output: dict) -> None:
        write_whole(self._path(key), json.dumps(whisperx_output, ensure_ascii=False))

    def stats(self) -> dict:
        """How many entries the cache holds and their total size in bytes (the Clear cache button)."""
        sizes = [p.stat().st_size for p in self.dir.glob("*.json")]
        return {"entries": len(sizes), "bytes": sum(sizes)}

    def clear(self) -> int:
        """Delete every cached entry; returns how many were removed. Used to force a cold
        (re)transcription, e.g. when benchmarking real GPU time."""
        removed = 0
        for p in self.dir.glob("*.json"):
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        return removed
