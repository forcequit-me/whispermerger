"""Run bleed_sim.py's recordings through transcription and the merge, and tabulate the bleed calls.

    python bleed_study.py transcribe DIR      # once per file: extract, transcribe, measure loudness
    python bleed_study.py table DIR [--ratios 1.2 1.5 2 2.5 3 4] [--window 1.0] [--similarity 0.7]

`transcribe` does what a run does for each track (extract_tracks, transcribe_track with the
speech model chosen in the Models tab, English, no cache; loudness_profile) and saves the results
in DIR/results. `table` re-runs only merge() over the saved results, once per Bleed loudness
ratio, and checks each line against what bleed_sim.py really put where: was the bleed copy
transcribed, flagged `bleed_suspected`, and was the direct mic's line marked `preferred`.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import statistics
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # make `app` importable
from app.extract import extract_tracks, loudness_profile, span_rms
from app.merge import MergeOptions, merge

LABELS = ["A", "B"]


def transcribe_all(d: Path) -> None:
    import numpy as np
    from app import modelstore
    from app.transcribe import transcribe_track
    man = json.loads((d / "manifest.json").read_text("utf-8"))
    res = d / "results"
    res.mkdir(exist_ok=True)
    print(f"model: {modelstore.active_whisper()}", flush=True)
    for c in man["cases"]:
        dest = res / f"{c['name']}.json"
        if dest.exists():
            continue
        tmp = Path(tempfile.mkdtemp(prefix="wm_bleedstudy_"))
        try:
            wavs = extract_tracks(d / c["file"], [0, 1], tmp)
            outs, profs = [], []
            for ti in (0, 1):
                outs.append(transcribe_track(wavs[ti], language="en", cache=None))
                profs.append(np.asarray(loudness_profile(wavs[ti])).tolist())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        dest.write_text(json.dumps({"outputs": outs, "profiles": profs}), "utf-8")
        print(f"{c['name']}: {[len(o['segments']) for o in outs]} lines", flush=True)


def _ov(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def analyse(case: dict, saved: dict, ratio: float, **opts) -> dict:
    import numpy as np
    profs = [np.asarray(p) for p in saved["profiles"]]
    rms = lambda i, s, e: span_rms(profs[i], s, e)
    m = merge(saved["outputs"], LABELS, options=MergeOptions(bleed_prefer_ratio=ratio, **opts), rms_fn=rms)
    segs = [(LABELS.index(s.speaker), s) for s in m.segments]
    lines = case["lines"]
    words = lambda t: re.findall(r"[a-z0-9']+", t.lower().replace("$4,000", "four thousand dollars")
                                 .replace("$4000", "four thousand dollars").replace("11 people", "eleven people"))
    line_words = [words(l["text"]) for l in lines]

    def says(seg) -> list[int]:              # the script lines this segment holds at least half of
        w = words(seg.text)
        out = []
        for k, lw in enumerate(line_words):
            got = sum(b.size for b in difflib.SequenceMatcher(None, lw, w, autojunk=False).get_matching_blocks())
            if got >= 0.5 * len(lw):
                out.append(k)
        return out

    holds = {id(s): says(s) for _, s in segs}
    per_line, mixed = [], 0
    for ti, s in segs:
        spk = {lines[k]["speaker"] for k in holds[id(s)]}
        if spk == {0, 1}:
            mixed += 1                       # own words and the other voice's words in one line
    for k, l in enumerate(lines):
        own, other = l["speaker"], 1 - l["speaker"]
        direct = [s for ti, s in segs if ti == own and k in holds[id(s)]]
        on_other = [s for ti, s in segs if ti == other and k in holds[id(s)]]
        bleed = [s for s in on_other if all(lines[j]["speaker"] == own for j in holds[id(s)])]
        mixed_in = [s for s in on_other if s not in bleed]
        row = {"heard": bool(on_other), "flagged": False, "pref": "neither", "ratio": None,
               "start_diff": None, "sim": None, "in_other_line": bool(mixed_in) and not bleed}
        best = None
        for b in bleed:
            for a in direct:
                o = _ov(a.start, a.end, b.start, b.end)
                if o > 0 and (best is None or o > best[0]):
                    best = (o, a, b)
        if best:
            _, a, b = best
            s, e = max(a.start, b.start), min(a.end, b.end)
            rb = rms(other, s, e)
            row["ratio"] = rms(own, s, e) / rb if rb > 0 else float("inf")
            row["start_diff"] = abs(a.start - b.start)
            row["sim"] = _sim(a.text, b.text)
            row["flagged"] = "bleed_suspected" in b.flags and "bleed_suspected" in a.flags
            if "preferred" in b.flags:
                row["pref"] = "wrong"
            elif row["flagged"] and "preferred" in a.flags:
                row["pref"] = "right"
        per_line.append(row)
    flagged_segs = [s for _, s in segs if "bleed_suspected" in s.flags]
    return {"lines": per_line, "mixed": mixed, "flagged_segs": len(flagged_segs),
            "preferred_segs": sum("preferred" in s.flags for _, s in segs),
            "flagged_texts": [f"{s.speaker} {s.start:.1f}: {s.text}" for s in flagged_segs]}


def table(d: Path, ratios: list[float], **opts) -> None:
    man = json.loads((d / "manifest.json").read_text("utf-8"))
    out_rows = []
    hdr = (["case", "lvl", "filter", "ms", "heard", "flag", "ratio med [min-max]", "in other"] +
           [f"r{r:g} R/W" for r in ratios])
    print("| " + " | ".join(hdr) + " |\n|" + "---|" * len(hdr))
    for c in man["cases"]:
        saved = json.loads((d / "results" / f"{c['name']}.json").read_text("utf-8"))
        runs = {r: analyse(c, saved, r, **opts) for r in ratios}
        base = runs[ratios[0]]
        L = base["lines"]
        heard = sum(x["heard"] for x in L)
        flag = sum(x["flagged"] for x in L)
        rs = [x["ratio"] for x in L if x["ratio"] is not None]
        rtxt = (f"{statistics.median(rs):.1f} [{min(rs):.1f}-{max(rs):.1f}]" if rs else "-")
        cells = [f"{sum(x['pref'] == 'right' for x in runs[r]['lines'])}/"
                 f"{sum(x['pref'] == 'wrong' for x in runs[r]['lines'])}" for r in ratios]
        if c["kind"] == "control":
            cells = [f"{runs[r]['flagged_segs']} flagged, {runs[r]['preferred_segs']} pref" for r in ratios]
        heard_t, flag_t = f"{heard}/{len(L)}", f"{flag}/{heard}"
        print("| " + " | ".join([c["name"], f"{c['level']:.0%}" if c["level"] else "-", c["filter"] or "-",
                                  str(c["delay_ms"] or "-"), heard_t, flag_t, rtxt,
                                  str(sum(x["in_other_line"] for x in L))] + cells) + " |")
        missed = [(x["start_diff"], x["sim"]) for x in L
                  if x["heard"] and not x["flagged"] and x["start_diff"] is not None]
        out_rows.append({"case": c["name"], "level": c["level"], "filter": c["filter"],
                         "delay_ms": c["delay_ms"], "heard": heard, "flagged": flag, "ratios": rs,
                         "missed_pairs": missed, "mixed_segments": base["mixed"],
                         "flagged_texts": base["flagged_texts"] if c["kind"] == "control" else [],
                         "by_ratio": {str(r): [x["pref"] for x in runs[r]["lines"]] for r in ratios}})
    (d / "study.json").write_text(json.dumps(out_rows, indent=1), "utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=["transcribe", "table"])
    ap.add_argument("dir")
    ap.add_argument("--ratios", type=float, nargs="+", default=[1.2, 1.5, 2.0, 2.5, 3.0, 4.0])
    ap.add_argument("--window", type=float, default=MergeOptions.bleed_window_seconds)
    ap.add_argument("--similarity", type=float, default=MergeOptions.bleed_similarity)
    a = ap.parse_args()
    if a.step == "transcribe":
        transcribe_all(Path(a.dir))
    else:
        table(Path(a.dir), a.ratios, bleed_window_seconds=a.window, bleed_similarity=a.similarity)


if __name__ == "__main__":
    main()
