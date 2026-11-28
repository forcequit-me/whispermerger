"""Measure how often region, line and word edges sit inside sound instead of silence (#40).

    python edge_clip_measure.py run OUT MEDIA [--tracks 0 1] [--language en]
    python edge_clip_measure.py sim-truth SIMDIR
    python edge_clip_measure.py table RUN [RUN ...] [--json FILE] [--by-track]
    python edge_clip_measure.py table --transcript T.json --audio WAVS [--regions R.json] [--truth DIR]

`run` does what the app does for each selected track of MEDIA (a media file, or a folder of
mono/16 kHz `track_N.wav` files as `extract_tracks` writes them): transcribe_track with the speech
model chosen in the Models tab, no cache, then merge(), as a Transcribe & Merge run does; and
detect_speech per track, as Label Track does. It writes OUT/transcript.json, OUT/regions.json and
OUT/run.json (where the audio is). `sim-truth` renders each voice of bleed_sim.py's recordings
alone (no bleed, no noise) into SIMDIR/runs/<case>/truth/track_N.wav, the true answer for a `run`
made into SIMDIR/runs/<case>. `table` measures every region, line and word edge against its own
track's loudness and prints the tables; with truth tracks it also measures against them and says
how often the two agree. Silent: audio is only read and written to files, never played.

How an edge is judged. Each track is cut into 10 ms frames and their level taken in dBFS. A frame
is quiet when it is below the track's noise floor (10th percentile of the frames that are not
digital silence) plus 6 dB, or more than 40 dB under the track's loud speech (95th percentile),
whichever is higher. Silence is a run of quiet frames at least 50 ms long. A start's cut is the
sound between the nearest silence before it and the start; an end's cut is the sound between the
end and the nearest silence after it. An edge sits inside sound when its cut is at least 20 ms.
Moving the edge out by its cut is what a "move to the nearest silence" fix would do, so the table
also says how many cuts fit within a limit and how many of those would cross the same speaker's
previous (or next) line, region or word, or land inside another speaker's one.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))  # make `app` importable

SR = 16000
HOP = 0.01             # frame length, seconds
FLOOR_PCT = 10         # noise floor: this percentile of the frames that aren't digital silence
FLOOR_MARGIN_DB = 6.0  # quiet: under the floor plus this...
RANGE_DB = 40.0        # ...or more than this under the track's loud speech (95th percentile)
DIGITAL_SILENCE_DB = -100.0
MIN_SILENCE = 0.05     # a silence is at least this long
INSIDE_MS = 20         # an edge with at least this much sound outside it sits inside sound
SEARCH = 2.0           # look this far for silence
LIMITS = (0.1, 0.2, 0.3, 0.5)
QUIET_DB = -10.0       # an edge is "quiet" when the 200 ms inside it is this far under the track's speech


# --- loudness and silence (pure) ------------------------------------------------------

def frame_db(x: np.ndarray, sr: int = SR, hop: float = HOP) -> np.ndarray:
    """Level of each `hop`-second frame of mono samples, in dBFS (digital silence reads -120)."""
    n = int(round(sr * hop))
    m = len(x) // n
    f = np.asarray(x[: m * n], dtype=np.float64).reshape(m, n)
    return 10 * np.log10(np.maximum((f ** 2).mean(axis=1), 1e-12))


def wav_db(path, hop: float = HOP) -> np.ndarray:
    """frame_db of a mono wav, read in blocks so an hour-long track never lands whole in memory."""
    import soundfile as sf
    parts = []
    with sf.SoundFile(str(path)) as f:
        n = int(round(f.samplerate * hop))
        for block in f.blocks(blocksize=n * 6000, dtype="float32", always_2d=False):
            if block.ndim > 1:
                block = block.mean(axis=1)
            parts.append(frame_db(block[: len(block) // n * n], f.samplerate, hop))
    return np.concatenate(parts) if parts else np.zeros(0)


def quiet_threshold(db: np.ndarray) -> tuple[float, float, float]:
    """(threshold, noise floor, loud speech) in dBFS for one track's frame levels."""
    live = db[db > DIGITAL_SILENCE_DB]
    if len(live) == 0:
        return DIGITAL_SILENCE_DB, DIGITAL_SILENCE_DB, DIGITAL_SILENCE_DB
    floor = float(np.percentile(live, FLOOR_PCT))
    loud = float(np.percentile(live, 95))
    return max(floor + FLOOR_MARGIN_DB, loud - RANGE_DB), floor, loud


def silence_mask(quiet: np.ndarray, min_frames: int) -> np.ndarray:
    """True for frames inside a run of at least `min_frames` quiet frames."""
    q = np.asarray(quiet, dtype=bool)
    out = np.zeros(len(q), dtype=bool)
    edges = np.diff(np.concatenate([[0], q.astype(np.int8), [0]]))
    for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        if b - a >= min_frames:
            out[a:b] = True
    return out


def nearest_silence(sil: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each frame: index of the last silent frame at or before it (-1: none) and of the first
    silent frame at or after it (len: none)."""
    n = len(sil)
    idx = np.arange(n)
    prev = np.maximum.accumulate(np.where(sil, idx, -1)) if n else np.zeros(0, int)
    nxt = (np.minimum.accumulate(np.where(sil, idx, n)[::-1])[::-1]) if n else np.zeros(0, int)
    return prev, nxt


class Track:
    """One track's silence, ready for edge lookups."""

    def __init__(self, db: np.ndarray, sil: np.ndarray, speech_db: float, hop: float = HOP):
        self.db, self.sil, self.hop, self.speech_db = db, sil, hop, speech_db
        self.prev, self.next = nearest_silence(sil)
        self.prev_sound, self.next_sound = nearest_silence(~sil)

    @classmethod
    def from_db(cls, db: np.ndarray, threshold: float | None = None, hop: float = HOP) -> "Track":
        thr = quiet_threshold(db)[0] if threshold is None else threshold
        sil = silence_mask(db < thr, int(round(MIN_SILENCE / hop)))
        sound = db[~sil]
        return cls(db, sil, float(np.median(sound)) if len(sound) else thr, hop)

    def cut(self, t: float, side: str) -> float | None:
        """Seconds of sound between edge `t` and the nearest silence outward (before a start, after
        an end); 0 when the edge is in silence; None when there's no silence within SEARCH."""
        n = len(self.sil)
        i = int(round(t / self.hop))               # frames < i lie before t
        if side == "start":
            k = i - 1
            if k < 0:
                return 0.0                         # the very start of the track
            k = min(k, n - 1)
            j = self.prev[k]
            d = (k - j) * self.hop
        else:
            k = max(0, i)
            if k >= n:
                return 0.0                         # the very end of the track
            j = self.next[k]
            if j >= n:
                return None
            d = (j - k) * self.hop
        return None if j < 0 or d > SEARCH else round(d, 4)

    def slack(self, t: float, side: str) -> float:
        """Seconds of silence between edge `t` and the first sound inward (0 when it's in sound)."""
        n = len(self.sil)
        i = int(round(t / self.hop))
        if side == "start":
            k = min(max(0, i), n - 1)
            return round((self.next_sound[k] - k) * self.hop, 4) if self.sil[k] else 0.0
        k = min(max(0, i - 1), n - 1)
        return round((k - self.prev_sound[k]) * self.hop, 4) if self.sil[k] else 0.0

    def level_inside(self, t: float, side: str, length: float) -> float:
        """Mean level (dB, power average) of up to 200 ms inside the edge, against the track's speech."""
        span = max(self.hop, min(0.2, length))
        a, b = (t, t + span) if side == "start" else (t - span, t)
        i, j = max(0, int(a / self.hop)), min(len(self.db), max(int(a / self.hop) + 1, int(np.ceil(b / self.hop))))
        if j <= i:
            return 0.0
        p = np.mean(10 ** (self.db[i:j] / 10))
        return float(10 * np.log10(max(p, 1e-12)) - self.speech_db)


# --- the edges ------------------------------------------------------------------------

_FRIC = ("th", "sh", "ch", "s", "f", "h", "z", "v", "c", "x", "j")


def sound_class(word: str, side: str) -> str:
    """A rough class of the sound at a word's start or end, from its spelling."""
    w = re.sub(r"[^a-z']", "", word.lower()).strip("'")
    if not w:
        return "other"
    if side == "start":
        if w.startswith(_FRIC):
            return "fricative/h"
        if w[0] in "aeiou":
            return "vowel"
        if w[0] in "pbtdkgq":
            return "stop"
        return "other"
    if w.endswith(("s", "f", "sh", "th", "ch", "x", "z", "ce", "se", "ge")):
        return "fricative"
    if w.endswith(("a", "o", "u", "y", "ee", "ie", "ow", "ay", "ey", "oo", "aw", "ew")) or w in ("the", "he", "she", "we", "me", "be"):
        return "vowel"
    if w[-1] in "pbtdkg" or (w.endswith("e") and len(w) > 2 and w[-2] in "pbtdkg"):
        return "stop"
    return "other"


def items_from(transcript: dict | None, regions: dict | None, speaker_track: dict[str, int]) -> list[dict]:
    """Every line, word and region as {kind, track, speaker, start, end, text, pos}."""
    out = []
    for seg in (transcript or {}).get("segments", []):
        tr = speaker_track[seg["speaker"]]
        # A line merge() flagged as one of a bleed pair isn't another speaker's line to steer clear of.
        bleed = "bleed_suspected" in seg.get("flags", [])
        out.append({"kind": "line", "track": tr, "speaker": seg["speaker"], "start": seg["start"],
                    "end": seg["end"], "text": seg.get("text", ""), "words": seg.get("words", []),
                    "bleed": bleed})
        words = [w for w in seg.get("words", []) if w.get("start") is not None and w.get("end") is not None]
        for k, w in enumerate(words):
            pos = ("only" if len(words) == 1 else "first" if k == 0 else
                   "last" if k == len(words) - 1 else "inner")
            out.append({"kind": "word", "track": tr, "speaker": seg["speaker"], "start": w["start"],
                        "end": w["end"], "text": w.get("word", ""), "pos": pos, "bleed": bleed})
    for tr, regs in (regions or {}).items():
        for r in regs:
            s, e = (r["start"], r["end"]) if isinstance(r, dict) else r
            out.append({"kind": "region", "track": int(tr), "speaker": f"track {tr}", "start": s, "end": e})
    return out


def _neighbours(items: list[dict]) -> None:
    """Give each item the same speaker's previous and next item of its kind (end, start, middle)."""
    by = {}
    for it in items:
        by.setdefault((it["kind"], it["track"]), []).append(it)
    for lst in by.values():
        lst.sort(key=lambda x: (x["start"], x["end"]))
        for a, b in zip(lst, lst[1:]):
            b["prev_end"], b["prev_mid"] = a["end"], (a["start"] + a["end"]) / 2
            a["next_start"], a["next_mid"] = b["start"], (b["start"] + b["end"]) / 2


def _inside_other(t: float, spans: list[tuple[float, float]]) -> bool:
    return any(s < t < e for s, e in spans)


def measure(items: list[dict], tracks: dict[int, "Track"]) -> list[dict]:
    """One row per edge: what it is, its cut, its slack, its loudness, and what moving it out by
    its cut would run into. `connected`: there's no silence between the edge and the middle of the
    same speaker's neighbouring item of its kind (words in connected speech), or none within SEARCH."""
    _neighbours(items)
    spans = {}
    for it in items:
        if not it.get("bleed"):
            spans.setdefault((it["kind"], it["track"]), []).append((it["start"], it["end"]))
    rows = []
    for it in items:
        tr = tracks[it["track"]]
        others = [sp for (k, t), lst in spans.items() if k == it["kind"] and t != it["track"] for sp in lst]
        for side in ("start", "end"):
            t = it[side]
            c = tr.cut(t, side)
            row = {"kind": it["kind"], "side": side, "track": it["track"], "t": round(t, 3),
                   "cut": None if c is None else float(c), "slack": float(tr.slack(t, side)),
                   "level": round(tr.level_inside(t, side, it["end"] - it["start"]), 1),
                   "pos": it.get("pos"), "connected": c is None, "crosses_own": False, "into_other": False}
            if it["kind"] == "word":
                row["sound"] = sound_class(it["text"], side)
            elif it["kind"] == "line" and it.get("words"):
                w = it["words"][0 if side == "start" else -1]
                row["sound"] = sound_class(w.get("word", ""), side)
            if c:
                start = side == "start"
                target = t - c if start else t + c
                nb = it.get("prev_end" if start else "next_start")
                mid = it.get("prev_mid" if start else "next_mid")
                row["connected"] = bool(mid is not None and (target <= mid if start else target >= mid))
                row["crosses_own"] = bool(nb is not None and (target < nb - 1e-3 if start else target > nb + 1e-3))
                row["into_other"] = _inside_other(target, others)
            rows.append(row)
    return rows


# --- summaries (pure) -----------------------------------------------------------------

def _pct(a, q):
    return float(np.percentile(a, q)) if len(a) else float("nan")


def bucket(r: dict) -> str:
    """silence: the edge is in silence (less than INSIDE_MS of sound outside it); inside: there is
    sound outside it before a silence; connected: no silence before the neighbour (or within SEARCH)."""
    if r["connected"]:
        return "connected"
    return "inside" if r["cut"] * 1000 >= INSIDE_MS - 1e-6 else "silence"


def summarise(rows: list[dict]) -> dict:
    """Shares and sizes for a group of edge rows (times in ms; shares in % of the group's edges,
    except the limits and crossings, which are in % of the edges inside sound)."""
    n = len(rows)
    share = lambda k: 100 * k / n if n else float("nan")
    inside = [r for r in rows if bucket(r) == "inside"]
    cuts = np.array([r["cut"] * 1000 for r in inside])
    slack = np.array([r["slack"] * 1000 for r in rows if bucket(r) == "silence"])
    out = {"edges": n, "inside": len(inside), "inside_pct": share(len(inside)),
           "over50_pct": share(sum(1 for r in inside if r["cut"] >= 0.05 - 1e-9)),
           "connected_pct": share(sum(1 for r in rows if bucket(r) == "connected")),
           "cut_median": _pct(cuts, 50), "cut_p90": _pct(cuts, 90),
           "cut_max": float(cuts.max()) if len(cuts) else float("nan"), "slack_median": _pct(slack, 50)}
    of = lambda k: 100 * k / len(inside) if inside else float("nan")
    for lim in LIMITS:
        fit = [r for r in inside if r["cut"] <= lim + 1e-9]
        out[f"fit{lim}"] = of(len(fit))
        out[f"clean{lim}"] = of(sum(1 for r in fit if not r["crosses_own"] and not r["into_other"]))
    out["crosses_own_pct"] = of(sum(r["crosses_own"] for r in inside))
    out["into_other_pct"] = of(sum(r["into_other"] for r in inside))
    return out


def groups(rows: list[dict], by_track: bool = False) -> list[tuple[str, list[dict]]]:
    """The breakdowns the tables print."""
    g = []
    sel = lambda f: [r for r in rows if f(r)]
    for kind in ("region", "line", "word"):
        for side in ("start", "end"):
            g.append((f"{kind} {side}", sel(lambda r: r["kind"] == kind and r["side"] == side)))
    for pos in ("first", "inner", "last"):
        for side in ("start", "end"):
            g.append((f"word {side}, {pos} word of line",
                      sel(lambda r: r["kind"] == "word" and r["side"] == side and r["pos"] == pos)))
    for kind in ("region", "line"):
        for side in ("start", "end"):
            g.append((f"{kind} {side}, quiet (200 ms inside {-QUIET_DB:.0f}+ dB under speech)",
                      sel(lambda r: r["kind"] == kind and r["side"] == side and r["level"] < QUIET_DB)))
    for kind in ("line", "word"):
        for side in ("start", "end"):
            for snd in ("fricative/h" if side == "start" else "fricative", "vowel", "stop", "other"):
                g.append((f"{kind} {side}, {snd}",
                          sel(lambda r: r["kind"] == kind and r["side"] == side and r.get("sound") == snd)))
    if by_track:
        for tr in sorted({r["track"] for r in rows}):
            for kind in ("region", "line", "word"):
                for side in ("start", "end"):
                    g.append((f"track {tr}: {kind} {side}",
                              sel(lambda r: r["track"] == tr and r["kind"] == kind and r["side"] == side)))
    return [(name, rs) for name, rs in g if rs]


def _f(x, d=0):
    return "-" if x != x else f"{x:.{d}f}"


def print_tables(rows: list[dict], title: str, by_track: bool = False) -> None:
    print(f"\n### {title}\n")
    print("| edges | n | inside sound | 50 ms+ | cut median / 90% / max (ms) | no silence before neighbour "
          "| slack median (ms) |")
    print("|---|---|---|---|---|---|---|")
    gs = groups(rows, by_track)
    for name, rs in gs:
        s = summarise(rs)
        print(f"| {name} | {s['edges']} | {_f(s['inside_pct'], 1)}% | {_f(s['over50_pct'], 1)}% | "
              f"{_f(s['cut_median'])} / {_f(s['cut_p90'])} / {_f(s['cut_max'])} | {_f(s['connected_pct'], 1)}% | "
              f"{_f(s['slack_median'])} |")
    print("\nMoving each edge inside sound out to its silence: share of those edges whose silence is within "
          "the limit, and (after the slash) within it without crossing the same speaker's neighbour or "
          "landing inside another speaker's one.\n")
    print("| edges | inside sound | " + " | ".join(f"within {l:g} s" for l in LIMITS) +
          " | crosses own neighbour | lands in other speaker |")
    print("|---|---|" + "---|" * len(LIMITS) + "---|---|")
    for name, rs in gs:
        if "," in name and not name.startswith("track"):
            continue
        s = summarise(rs)
        if not s["inside"]:
            continue
        print(f"| {name} | {s['inside']} | " + " | ".join(f"{_f(s[f'fit{l}'])}% / {_f(s[f'clean{l}'])}%" for l in LIMITS) +
              f" | {_f(s['crosses_own_pct'])}% | {_f(s['into_other_pct'])}% |")


def agreement(a: list[dict], b: list[dict]) -> dict:
    """How often the measured rows `a` and the truth rows `b` (same edges, same order) agree."""
    pairs = list(zip(a, b))
    diffs = np.array([abs(x["cut"] - y["cut"]) * 1000 for x, y in pairs
                      if bucket(x) == "inside" and bucket(y) == "inside"])
    n = len(pairs)
    return {"edges": n, "agree_pct": 100 * sum(bucket(x) == bucket(y) for x, y in pairs) / n if n else float("nan"),
            "both": sum(bucket(x) == "inside" and bucket(y) == "inside" for x, y in pairs),
            "measured_only": sum(bucket(x) == "inside" and bucket(y) != "inside" for x, y in pairs),
            "truth_only": sum(bucket(y) == "inside" and bucket(x) != "inside" for x, y in pairs),
            "cut_diff_median": _pct(diffs, 50), "cut_diff_p90": _pct(diffs, 90)}


# --- loading a run --------------------------------------------------------------------

def _speaker_tracks(transcript: dict) -> dict[str, int]:
    m = {}
    for src in transcript.get("sources", []):
        for t in src.get("tracks", []):
            m[t["speaker"]] = t["track_index"]
    return m


def _wavs_in(d: Path) -> dict[int, Path]:
    return {int(re.search(r"(\d+)$", p.stem).group(1)): p for p in sorted(Path(d).glob("track_*.wav"))}


def load_run(transcript_path, regions_path, audio_dir, truth_dir=None):
    transcript = json.loads(Path(transcript_path).read_text("utf-8")) if transcript_path else None
    regions = json.loads(Path(regions_path).read_text("utf-8")) if regions_path else None
    items = items_from(transcript, regions, _speaker_tracks(transcript) if transcript else {})
    wavs = _wavs_in(audio_dir)
    dbs = {k: wav_db(p) for k, p in wavs.items() if any(it["track"] == k for it in items)}
    thr = {k: quiet_threshold(db) for k, db in dbs.items()}
    tracks = {k: Track.from_db(db, thr[k][0]) for k, db in dbs.items()}
    truth_rows = ttracks = None
    if truth_dir and Path(truth_dir).is_dir():
        # The truth: the voice alone, judged with the same threshold as its recorded track. A line,
        # word or region is the track's own voice when the voice alone sounds through at least half
        # of it; the rest is bleed of the other voice, which the truth can't judge (and which isn't
        # another speaker's item to steer clear of).
        twavs = _wavs_in(truth_dir)
        ttracks = {k: Track.from_db(wav_db(twavs[k]), thr[k][0]) for k in tracks}
        for it in items:
            tt = ttracks[it["track"]]
            i, j = int(it["start"] / HOP), max(int(it["start"] / HOP) + 1, int(np.ceil(it["end"] / HOP)))
            it["own"] = bool((~tt.sil[i:j]).mean() >= 0.5) if i < len(tt.sil) else False
            it["bleed"] = not it["own"]
    rows = measure(items, tracks)
    if ttracks:
        truth_rows = measure([dict(it) for it in items], ttracks)
        for k, it in enumerate(items):
            for r in (rows[2 * k], rows[2 * k + 1], truth_rows[2 * k], truth_rows[2 * k + 1]):
                r["own"] = it["own"]
    for k, it in enumerate(items):
        rows[2 * k]["bleed"] = rows[2 * k + 1]["bleed"] = bool(it.get("bleed"))
    info = {k: {"threshold_db": round(v[0], 1), "floor_db": round(v[1], 1), "loud_db": round(v[2], 1),
                "silent_pct": round(100 * float(tracks[k].sil.mean()), 1)} for k, v in thr.items()}
    return rows, truth_rows, info


# --- steps ----------------------------------------------------------------------------

def run(out: Path, media: Path, tracks: list[int] | None, language: str | None) -> None:
    """Transcribe and merge as a run does, and detect speech per track as Label Track does."""
    import soundfile as sf
    from app import modelstore
    from app.diarize import detect_speech
    from app.extract import extract_tracks, loudness_profile
    from app.merge import merge
    from app.models import InputSource, Track as TrackModel
    from app.pipeline import _rms_from
    from app.transcribe import transcribe_track

    out.mkdir(parents=True, exist_ok=True)
    if media.is_dir():
        wavs = _wavs_in(media)
        audio_dir = media
    else:
        audio_dir = out / "wav"
        n = len(json.loads(__import__("subprocess").run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "json", str(media)], capture_output=True, text=True, check=True).stdout)["streams"])
        wavs = extract_tracks(media, tracks if tracks is not None else list(range(n)), audio_dir)
    if tracks is not None:
        wavs = {k: v for k, v in wavs.items() if k in tracks}
    model = modelstore.active_whisper()
    print(f"speech model {model}, language {language or 'auto-detect'}, word timing on, no cache", flush=True)
    outputs, labels, profiles, regions = [], [], [], {}
    duration = 0.0
    for k, wav in sorted(wavs.items()):
        duration = max(duration, sf.info(str(wav)).duration)
        outputs.append(transcribe_track(wav, language=language, cache=None))
        profiles.append(loudness_profile(wav))
        labels.append(f"Track {k + 1}")
        regions[str(k)] = [[round(s, 3), round(e, 3)] for s, e in detect_speech(wav)]
        print(f"track {k}: {len(outputs[-1]['segments'])} lines, {len(regions[str(k)])} regions", flush=True)
    src = InputSource(filename=media.name, duration=duration,
                      tracks=[TrackModel(track_index=k, speaker=l) for k, l in zip(sorted(wavs), labels)])
    merged = merge(outputs, labels, [0.0] * len(outputs), sources=[src], rms_fn=_rms_from(profiles))
    (out / "transcript.json").write_text(merged.model_dump_json(indent=1), "utf-8")
    (out / "regions.json").write_text(json.dumps(regions), "utf-8")
    (out / "run.json").write_text(json.dumps({"audio": str(audio_dir), "model": model,
                                              "language": language}), "utf-8")


def sim_truth(d: Path) -> None:
    """Each voice of bleed_sim.py's recordings alone on its track: the true answer."""
    import soundfile as sf
    import bleed_sim
    man = json.loads((d / "manifest.json").read_text("utf-8"))
    with tempfile.TemporaryDirectory(prefix="wm_edgetruth_") as td:
        clips, voices, _ = bleed_sim._speak_all(Path(td))
    for c in man["cases"]:
        n = int((max(l["end"] for l in c["lines"]) + 1.0) * SR)
        direct = [np.zeros(n), np.zeros(n)]
        for l, clip in zip(c["lines"], clips):
            s = int(l["start"] * SR)
            direct[l["speaker"]][s:s + len(clip)] += clip
        dest = d / "runs" / c["name"] / "truth"
        dest.mkdir(parents=True, exist_ok=True)
        for k, x in enumerate(direct):
            sf.write(str(dest / f"track_{k}.wav"), x.astype(np.float32), SR, subtype="FLOAT")
    print(f"truth for {len(man['cases'])} cases in {d / 'runs'}")


def table(runs: list[Path], transcript, regions, audio, truth, json_out, by_track) -> None:
    all_rows, all_truth, have_truth = [], [], True
    sets = []
    for r in runs:
        meta = json.loads((r / "run.json").read_text("utf-8")) if (r / "run.json").exists() else {}
        sets.append((r.name, r / "transcript.json", r / "regions.json",
                     Path(meta.get("audio") or r / "wav"), r / "truth"))
    if transcript or regions:
        sets.append(("given", transcript, regions, Path(audio), Path(truth) if truth else None))
    for name, t, g, a, tr in sets:
        rows, trows, info = load_run(t if t and Path(t).exists() else None,
                                     g if g and Path(g).exists() else None, a, tr)
        print(f"{name}: " + "; ".join(f"track {k}: quiet under {v['threshold_db']} dBFS (floor {v['floor_db']}, "
                                      f"loud speech {v['loud_db']}), {v['silent_pct']}% silence"
                                      for k, v in info.items()))
        for x in rows:
            x["run"] = name
        all_rows += rows
        if trows is None:
            have_truth = False
        else:
            for x in trows:
                x["run"] = name
            all_truth += trows
    print_tables(all_rows, "Measured on the recorded tracks", by_track)
    if have_truth and all_truth:
        own = [x for x in all_rows if x["own"]]
        own_truth = [x for x in all_truth if x["own"]]
        print(f"\n{len(all_rows) - len(own)} of {len(all_rows)} edges belong to bleed of the other voice; "
              "the rest are each track's own voice.")
        print_tables(own, "Measured on the recorded tracks, own voice only", by_track)
        print_tables(own_truth, "Against the truth (each voice alone), own voice only", by_track)
        print("\nMeasured against the truth, own voice only:\n")
        print("| edges | n | agree | inside by both | measured only | truth only | cut difference median / 90% (ms) |")
        print("|---|---|---|---|---|---|---|")
        for kind in ("region", "line", "word"):
            for side in ("start", "end"):
                a = [x for x in own if x["kind"] == kind and x["side"] == side]
                b = [x for x in own_truth if x["kind"] == kind and x["side"] == side]
                if a:
                    s = agreement(a, b)
                    print(f"| {kind} {side} | {s['edges']} | {_f(s['agree_pct'], 1)}% | {s['both']} | "
                          f"{s['measured_only']} | {s['truth_only']} | {_f(s['cut_diff_median'])} / {_f(s['cut_diff_p90'])} |")
    if json_out:
        Path(json_out).write_text(json.dumps({"measured": all_rows, "truth": all_truth or None}), "utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="step", required=True)
    p = sub.add_parser("run")
    p.add_argument("out")
    p.add_argument("media")
    p.add_argument("--tracks", type=int, nargs="+")
    p.add_argument("--language", default=None, help="e.g. en; default: auto-detect, as the app")
    p = sub.add_parser("sim-truth")
    p.add_argument("dir")
    p = sub.add_parser("table")
    p.add_argument("runs", nargs="*")
    p.add_argument("--transcript")
    p.add_argument("--regions")
    p.add_argument("--audio", help="folder of track_N.wav (mono/16 kHz)")
    p.add_argument("--truth", help="folder of track_N.wav with each voice alone")
    p.add_argument("--json")
    p.add_argument("--by-track", action="store_true")
    a = ap.parse_args()
    if a.step == "run":
        run(Path(a.out), Path(a.media), a.tracks, a.language)
    elif a.step == "sim-truth":
        sim_truth(Path(a.dir))
    else:
        if (a.transcript or a.regions) and not a.audio:
            ap.error("--transcript/--regions need --audio")
        table([Path(r) for r in a.runs], a.transcript, a.regions, a.audio, a.truth, a.json, a.by_track)


if __name__ == "__main__":
    main()
