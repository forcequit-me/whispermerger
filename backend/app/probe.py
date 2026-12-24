"""ffprobe wrapper — enumerate audio streams + duration (FR-IN-4).

Builds an `InputSource` (§9.1) from any audio or video file. `Track.track_index` is the
0-based index *among audio streams*, i.e. the N in ffmpeg's `-map 0:a:N` used by extract.py.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import NO_WINDOW
from .leftovers import tie
from .models import InputSource, Track

def _default_speaker(track_index: int) -> str:
    # Generic "Speaker N" defaults; labels stay editable in the UI.
    return f"Speaker {track_index + 1}"


def probe(path: str | Path) -> InputSource:
    """Run ffprobe on `path` and return its InputSource with one Track per audio stream."""
    path = Path(path)
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        check=True, capture_output=True, encoding="utf-8", errors="replace",   # its JSON is UTF-8 everywhere
        creationflags=NO_WINDOW,
    )
    data = json.loads(result.stdout)
    if "format" not in data:             # ffprobe can also end well on a file it can't read
        raise ValueError(f"ffprobe can't read {path.name}")

    audio_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    num_audio = len(audio_streams)

    duration = _read_duration(data, audio_streams)
    if not duration and audio_streams:
        duration = _measure_duration(path)

    tracks = [
        Track(track_index=i, speaker=_default_speaker(i))
        for i in range(num_audio)
    ]
    return InputSource(filename=path.name, duration=duration, tracks=tracks)


def _read_duration(data: dict, audio_streams: list[dict]) -> float:
    """Prefer the container duration; fall back to the longest audio stream."""
    fmt = data.get("format", {})
    if fmt.get("duration") is not None:
        return float(fmt["duration"])
    stream_durations = [
        float(s["duration"]) for s in audio_streams if s.get("duration") is not None
    ]
    return max(stream_durations) if stream_durations else 0.0


def _measure_duration(path: Path) -> float:
    """The length of a file that stores none (written to a pipe, or its recording was cut off), from
    its last packet: it reads the whole file, without decoding it. 0.0 when that gives no length."""
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v?", "-map", "0:a",
         "-c", "copy", "-f", "null", "-progress", "-", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW)
    tie(proc)                            # a long file takes a while: it ends with the server
    ends = re.findall(r"^out_time_us=(\d+)", proc.communicate()[0], re.M)
    return int(ends[-1]) / 1e6 if ends else 0.0
