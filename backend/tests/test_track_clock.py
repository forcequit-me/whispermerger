"""Extracted audio is on the file's own clock: a track that starts late, or has a hole in its timestamps,
keeps its times, in a run's tracks, Label Track's, the samples and the clips alike. An ordinary file's
audio stays the same byte for byte: its saved result is kept under the audio's hash."""

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.extract import extract_clip, extract_sample, extract_track, extract_tracks

SINE = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration={}"]
VIDEO = ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=30:duration={}", "-c:v", "mpeg4"]
HOLE = ["-af", "aselect='not(between(t,2,4))'"]      # 8 s of sound without its seconds 2 to 4


def _of(args, seconds):
    return [a.format(seconds) for a in args]


def _make(dest: Path, *args) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(dest)], check=True, capture_output=True)
    return dest


def _sound(wav) -> list[tuple[float, float]]:
    """The stretches of the wav with sound in them, in seconds (to 0.02 s)."""
    x, sr = sf.read(str(wav), dtype="int16")
    assert sr == 16000 and x.ndim == 1
    loud = np.abs(x[:len(x) // 320 * 320].astype(int)).reshape(-1, 320).max(axis=1) > 50
    edges = np.flatnonzero(np.diff(np.r_[False, loud, False].astype(int))) * 0.02
    return [(float(a), float(b)) for a, b in edges.reshape(-1, 2)]


def _is(wav, *stretches):
    got = _sound(wav)
    assert len(got) == len(stretches) and np.allclose(got, stretches, atol=0.06), got


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("clock")
    late = [*_of(SINE, 8), "-itsoffset", "5", *_of(SINE, 3), "-map", "0", "-map", "1"]
    late_video = [*_of(VIDEO, 8)[:4], "-itsoffset", "5", *_of(SINE, 3), "-map", "0", "-map", "1", "-c:v", "mpeg4", "-c:a", "aac"]
    return {"late track": _make(d / "late.mkv", *late, "-c:a", "pcm_s16le"),
            "late.mp4": _make(d / "late_video.mp4", *late_video), "late.mkv": _make(d / "late_video.mkv", *late_video),
            "late, clock from 100": _make(d / "late100.mkv", *late_video, "-output_ts_offset", "100"),
            "hole.mkv": _make(d / "hole.mkv", *_of(SINE, 8), *HOLE, "-c:a", "pcm_s16le"),
            "hole.mp4": _make(d / "hole.mp4", *_of(SINE, 8), *HOLE, "-c:a", "aac")}


@pytest.mark.parametrize("name, track, sound", [
    ("late track", 1, [(5, 8)]), ("late track", 0, [(0, 8)]), ("late.mp4", 0, [(5, 8)]), ("late.mkv", 0, [(5, 8)]),
    ("late, clock from 100", 0, [(5, 8)]), ("hole.mkv", 0, [(0, 2), (4, 8)]), ("hole.mp4", 0, [(0, 2), (4, 8)])])
def test_a_time_in_the_audio_is_the_time_in_the_file(media, tmp_path, name, track, sound):
    _is(extract_tracks(media[name], [track], tmp_path)[track], *sound)                 # a run
    _is(extract_track(media[name], track, tmp_path / "one.wav"), *sound)               # Label Track, Benchmark
    _is(extract_sample(media[name], track, tmp_path / "sample.wav"), *sound)           # its first 8 seconds


def test_a_clip_plays_what_the_file_has_at_that_time(media, tmp_path):
    clip = lambda name, start, dur, n, track=None: extract_clip(media[name], tmp_path / "clip.wav", start, dur, n, track)
    _is(clip("late track", 4, 3, 2, 1), (1, 3))
    _is(clip("late track", 6, 1, 2, 1), (0, 1))
    _is(clip("late.mp4", 4, 3, 1), (1, 3))
    _is(clip("late, clock from 100", 4, 3, 1), (1, 3))
    _is(clip("hole.mkv", 1, 5, 1), (0, 1), (3, 5))
    _is(clip("hole.mp4", 3, 3, 1), (1, 3))


def test_the_mix_of_all_tracks_has_each_at_its_own_time(tmp_path):
    src = _make(tmp_path / "two.mkv", *_of(SINE, 2), "-itsoffset", "5", *_of(SINE, 3), "-map", "0", "-map", "1", "-c:a", "pcm_s16le")
    _is(extract_clip(src, tmp_path / "mix.wav", 0, 8, 2), (0, 2), (5, 8))


# As recorders and editors write them. Opus in .webm and WMA start a little after the file does (7 and 86 ms).
ORDINARY = {
    "a.wav": ["-c:a", "pcm_s16le"], "b.wav": ["-ar", "16000"], "a.mp3": ["-ar", "44100", "-c:a", "libmp3lame"],
    "a.m4a": ["-ar", "44100", "-c:a", "aac"], "a.mkv": ["-c:a", "aac"], "a.flac": ["-c:a", "flac"],
    "a.ogg": ["-c:a", "libvorbis"], "a.opus": ["-c:a", "libopus"], "a.webm": ["-c:a", "libopus"],
    "a.wma": ["-c:a", "wmav2"], "a.ts": ["-c:a", "aac"], "a.aac": ["-c:a", "aac"], "a.aiff": [],
}


@pytest.mark.parametrize("name", [*ORDINARY, "v.mp4", "v.mov", "v.mkv", "v.avi", "v.mpg", "v.wmv", "v.flv", "v100.mkv", "v100.ts"])
def test_an_ordinary_files_audio_is_the_same_as_before(tmp_path, name):
    if name in ORDINARY:
        src = _make(tmp_path / name, *_of(SINE, 6), *ORDINARY[name])
    else:                                    # v100: the file's own clock starts at 100 s
        rate = ["-ar", "44100"] if name.endswith("flv") else []
        src = _make(tmp_path / name, *_of(VIDEO, 6)[:4], *_of(SINE, 6), *rate, *(["-output_ts_offset", "100"] if "100" in name else []))
    before = _make(tmp_path / "before.wav", "-i", str(src), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le")
    assert extract_tracks(src, [0], tmp_path / "run")[0].read_bytes() == before.read_bytes()
    assert extract_track(src, 0, tmp_path / "one.wav").read_bytes() == before.read_bytes()
