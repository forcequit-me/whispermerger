"""Make two-track test recordings with simulated bleed (FR-MG-4), for tuning the bleed settings.

    python bleed_sim.py [--out DIR]

Two installed Windows voices take turns on a dialogue, one voice per track. Each track also gets
the other voice as bleed: delayed a few milliseconds, low-passed (some with a little room echo)
and turned down to a set share of the direct voice's amplitude. Plus two controls: no bleed at
all, and the two voices really talking at the same time with different words (no bleed).

Writes one two-track .mkv per case and `manifest.json` (what was said, by whom, when) into DIR
(default: a folder in the system temp dir). Speech is rendered straight to wav files; nothing is
ever played. Needs ffmpeg and the venv's numpy, scipy and soundfile. `bleed_study.py` runs the
files through transcription and the merge.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

SR = 16000          # what extraction hands transcription anyway
LEVELS = [0.03, 0.06, 0.12, 0.25, 0.35, 0.50]      # bleed amplitude as a share of the direct voice
DELAYS_MS = [1, 4, 8, 15]
# name -> (low-pass cutoff Hz, room echo decay time s or None)
FILTERS = {"lp6k": (6000, None), "lp3k": (3000, None),
           "lp3k_room": (3000, 0.3), "lp1500_room": (1500, 0.5)}
VOICE_RMS = 0.08    # every sentence is set to this loudness, so both voices are equally loud
NOISE_RMS = 0.0003  # a quiet noise floor on each mic (about -70 dBFS)

# A: first voice (track 1), B: second voice (track 2), taking turns.
DIALOGUE = [
    "Good morning, thanks for coming in early to talk about the garden project.",
    "No problem at all, I brought the drawings from the planning meeting last week.",
    "Great, let's start with the budget, because the council wants numbers by Friday.",
    "The biggest cost is the fence, which comes to about four thousand dollars.",
    "That seems high, did anyone ask the hardware store for a second quote?",
    "Maria called them on Tuesday and they promised to send one this afternoon.",
    "Good, and what about water, is there a tap near the north corner?",
    "There is an old pipe, but the plumber says it needs a new valve first.",
    "Then we should put the vegetable beds closer to the school building.",
    "I agree, the children can reach them easily during their lunch break.",
    "How many volunteers signed up for the first weekend of digging?",
    "Eleven people so far, and the scouts said they might bring a whole troop.",
    "Wonderful, we will need gloves, shovels and plenty of cold drinks.",
    "My brother owns a truck, so he can carry the soil from the depot.",
    "Please thank him for me, that saves us the delivery charge entirely.",
    "Should we plant fruit trees this year or wait until next spring?",
    "Let's wait, the ground needs a full season to settle after the work.",
    "Fair enough, maybe sunflowers along the fence would look cheerful instead.",
    "Yes, and the bees will love them, which helps the tomatoes later on.",
    "Speaking of tomatoes, the library is giving away free seedlings in May.",
    "Perfect timing, could you collect a box of them on your way home?",
    "Sure, I pass the library every Thursday after my piano lesson anyway.",
    "Who is going to write the article for the neighborhood newsletter?",
    "I can draft something tonight and send it to you before breakfast.",
    "Thank you, keep it short and mention the opening day in large letters.",
    "Will do, I think we should also include a small map of the plots.",
    "Excellent idea, I will ask the art teacher to sketch one for us.",
    "Then I think we are done, shall we meet again in two weeks?",
]
# For the overlap control: B's next line starts this many seconds after A's line starts (None:
# normal turn), so both talk at once with different words. Short leads fall inside the bleed window.
OVERLAP_LEAD = {1: 0.3, 5: 0.6, 9: 0.9, 13: 1.6, 17: 0.4, 21: 2.5, 25: 0.7}

_SPEAK = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Name })
if ($voices.Count -lt 1) { exit 3 }
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,
  [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$jobs = Get-Content -Raw -Encoding UTF8 $env:WM_SIM_JOBS | ConvertFrom-Json
foreach ($j in $jobs) {
  $s.SelectVoice($voices[[Math]::Min([int]$j.voice, $voices.Count - 1)])
  $s.Rate = [int]$j.rate
  $s.SetOutputToWaveFile($j.wav, $f)
  $s.Speak($j.text)
  $s.SetOutputToNull()
}
$s.Dispose()
($voices -join "`n")
"""


def _speak_all(tmp: Path) -> tuple[list[np.ndarray], list[str], bool]:
    """Render every dialogue line with its speaker's voice; returns trimmed clips, the voices
    used, and whether a second voice had to be faked from the first (only one installed)."""
    jobs = [{"voice": i % 2, "rate": 0, "text": t, "wav": str(tmp / f"line{i:02d}.wav")}
            for i, t in enumerate(DIALOGUE)]
    (tmp / "jobs.json").write_text(json.dumps(jobs), "utf-8")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", _SPEAK], capture_output=True, text=True,
                       timeout=600, env={**os.environ, "WM_SIM_JOBS": str(tmp / "jobs.json")})
    if r.returncode != 0:
        raise SystemExit(f"Windows speech failed ({r.returncode}): {r.stderr.strip()}")
    voices = [v for v in r.stdout.splitlines() if v.strip()]
    one_voice = len(voices) < 2
    clips = []
    for i, j in enumerate(jobs):
        x, sr = sf.read(j["wav"], dtype="float64")
        assert sr == SR
        if one_voice and i % 2:          # fake a second speaker: higher pitch and a little faster
            x = signal.resample(x, int(len(x) / 1.12))
        clips.append(_trim(x))
    return clips, voices[:2], one_voice


def _trim(x: np.ndarray, thresh: float = 0.01) -> np.ndarray:
    idx = np.flatnonzero(np.abs(x) > thresh * np.abs(x).max())
    x = x[idx[0]:idx[-1] + 1]
    return x * (VOICE_RMS / np.sqrt(np.mean(x ** 2)))


def _layout(clips: list[np.ndarray], overlap: bool, rng: np.random.Generator) -> list[dict]:
    """Start/end of every line: turns with 0.5-1.0 s gaps, or with the overlap control's early starts."""
    t, lines, prev_start = 0.8, [], 0.0
    for i, c in enumerate(clips):
        dur = len(c) / SR
        if overlap and (i - 1) in OVERLAP_LEAD:
            start = prev_start + OVERLAP_LEAD[i - 1]
        else:
            start = t
        lines.append({"speaker": i % 2, "text": DIALOGUE[i], "start": round(start, 3),
                      "end": round(start + dur, 3)})
        prev_start = start
        t = max(t, start + dur) + rng.uniform(0.5, 1.0)
    return lines


def _room(decay: float, rng: np.random.Generator) -> np.ndarray:
    """A small room: the direct path (kept at 1), two early reflections, a decaying noise tail."""
    n = int(decay * SR)
    ir = np.zeros(n)
    ir[0] = 1.0
    ir[int(0.007 * SR)] += 0.4
    ir[int(0.013 * SR)] += 0.25
    tail = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n) * 0.03
    tail[: int(0.015 * SR)] = 0
    return ir + tail


def _bleed(direct: np.ndarray, level: float, filt: str, delay_ms: int, rng) -> np.ndarray:
    cutoff, decay = FILTERS[filt]
    y = signal.sosfilt(signal.butter(4, cutoff, fs=SR, output="sos"), direct)
    if decay:
        y = signal.fftconvolve(y, _room(decay, rng))[: len(direct)]
    d = int(delay_ms * SR / 1000)
    return level * np.concatenate([np.zeros(d), y[: len(y) - d]])


def _write_case(out: Path, name: str, tracks: list[np.ndarray], tmp: Path) -> str:
    wavs = []
    for k, x in enumerate(tracks):
        p = tmp / f"{name}_t{k}.wav"
        sf.write(p, np.clip(x, -1, 1), SR, subtype="PCM_16")
        wavs.append(p)
    dest = out / f"{name}.mkv"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wavs[0]), "-i", str(wavs[1]),
                    "-map", "0:a", "-map", "1:a", "-c:a", "flac", str(dest)], check=True)
    for p in wavs:
        p.unlink()
    return dest.name


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "whispermerger_bleed_sim"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)

    with tempfile.TemporaryDirectory(prefix="wm_bleedsim_") as td:
        tmp = Path(td)
        clips, voices, one_voice = _speak_all(tmp)

        def render(lines):
            n = int((max(l["end"] for l in lines) + 1.0) * SR)
            direct = [np.zeros(n), np.zeros(n)]
            for l, c in zip(lines, clips):
                s = int(l["start"] * SR)
                direct[l["speaker"]][s:s + len(c)] += c
            return direct

        def noisy(x):
            return x + rng.standard_normal(len(x)) * NOISE_RMS

        turns = _layout(clips, False, rng)
        overlap = _layout(clips, True, rng)
        cases = []

        def add(name, kind, lines, level=0.0, filt=None, delay=0):
            a, b = render(lines)
            if level:
                ta, tb = a + _bleed(b, level, filt, delay, rng), b + _bleed(a, level, filt, delay, rng)
            else:
                ta, tb = a, b
            f = _write_case(out, name, [noisy(ta), noisy(tb)], tmp)
            cases.append({"name": name, "file": f, "kind": kind, "level": level, "filter": filt,
                          "delay_ms": delay, "lines": lines})
            print(f"wrote {f}", flush=True)

        add("control_clean", "control", turns)
        add("control_overlap", "control", overlap)
        for fi, filt in enumerate(FILTERS):
            for li, level in enumerate(LEVELS):
                delay = DELAYS_MS[(fi + li) % len(DELAYS_MS)]
                add(f"bleed_{filt}_{round(level * 100):02d}pct", "bleed", turns, level, filt, delay)
        for level in (0.12, 0.25):       # bleed under the other person's own speech
            add(f"overlap_bleed_lp3k_room_{round(level * 100):02d}pct", "overlap_bleed", overlap,
                level, "lp3k_room", 8)

    (out / "manifest.json").write_text(json.dumps(
        {"voices": voices, "second_voice_faked": one_voice, "sample_rate": SR, "cases": cases},
        indent=1), "utf-8")
    print(f"{len(cases)} files in {out} (voices: {', '.join(voices)}"
          f"{'; second voice faked from the first' if one_voice else ''})")


if __name__ == "__main__":
    main()
