"""Export — MergedOutput -> TXT / SRT / CSV / JSON (FR-EX-*).

Server-side and single-sourced from MergedOutput, so SRT line splitting uses the actual
word timestamps (FR-WD-3 / FR-EX-2) rather than estimating from segment boundaries. The
frontend just requests a format and downloads.
"""

from __future__ import annotations

import csv
import difflib
import io
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import fillers, modelstore
from .merge import _UNSPACED
from .models import InputSource, MergedOutput, Segment, TrackLanguage, Word
from .speaker_names import only_speaking


@dataclass
class ExportOptions:
    apply_limits: bool = True     # off -> one SRT cue per segment, no line splitting
    chars_per_line: int = 42      # FR-UI-4 CPL
    max_lines: int = 2            # FR-UI-4 max lines per subtitle
    min_duration: float = 1.0     # FR-UI-4 minimum cue duration (s)
    show_speakers: bool = True    # FR-UI-5 Show Speakers
    pad_seconds: float = 0.0      # breathing room: extend each segment start/end (video editing)
    # SRT for a line whose text no longer matches its word timings (edited, or "(yeah)"-style):
    #   "align" keep timing for unchanged words, estimate changed ones (falls back to "even" on a rewrite)
    #   "even"  spread the text evenly over the line's start/end
    #   "whole" one subtitle for the whole line, exact start/end (may exceed max_lines)
    edited_timing: str = "align"
    # SRT: name the speaker only on the first subtitle after a speaker change, as subtitlers do,
    # instead of on every subtitle (TXT/CSV always name every line). The change is from the subtitle
    # before it in the file, so a speaker who goes on after an interruption is named again.
    label_on_change: bool = False
    # TXT: start each line with "[start --> end]". Off, with show_speakers off too, leaves the text alone.
    txt_timestamps: bool = True
    # Write each line's safe cut start and end (moved out to the nearest silence, #40) in place of its
    # own times, in every format. A line without them (edited times, added, an older transcript) keeps
    # its own. Padding is added on top; the SRT minimum duration still applies.
    safe_cut: bool = False


def without_fillers(merged: MergedOutput, raw: bool = False) -> MergedOutput:
    """What exports write: with "Remove filler words" on (and not `raw`), the transcript without them,
    and without the lines that held nothing else (app.fillers). Off, merged itself."""
    if raw or not modelstore.remove_fillers():
        return merged
    d = merged.model_dump(mode="json")
    out = fillers.apply(d, True, fillers.lists(modelstore.filler_words()), modelstore.my_languages(), drop_empty=True)
    return merged if out is d else MergedOutput.model_validate(out)


def safe_cut_times(merged: MergedOutput) -> MergedOutput:
    """Return a copy of `merged` whose lines start and end at their safe cut times, where they have
    them (render-time only, like pad_segments; words keep their real timing)."""
    segs = [seg.model_copy(update={"start": seg.safe_start if seg.safe_start is not None else seg.start,
                                   "end": seg.safe_end if seg.safe_end is not None else seg.end})
            for seg in merged.segments]
    return merged.model_copy(update={"segments": segs})


def export_times(merged: MergedOutput, opts: "ExportOptions") -> MergedOutput:
    """The line times every format writes: each retimed line's words fitted to its own times, the safe
    cut times when chosen, then the padding, with the lines in the order of those times (start, then
    end), as the merge sorts them. Every file and preview is made from this, once it has all its lines and
    before a preview takes some of them, so the names a JSON must not have go here too (names_with_lines)."""
    timed = words_in_line_times(merged)
    return names_with_lines(in_start_order(pad_segments(safe_cut_times(timed) if opts.safe_cut else timed,
                                                        opts.pad_seconds)))


def names_with_lines(merged: MergedOutput) -> MergedOutput:
    """Return a copy of `merged` whose tracks and recorded languages name only speakers who have lines
    (speaker_names.only_speaking)."""
    d = only_speaking(merged.model_dump(include={"sources": True, "languages": True, "segments": {"__all__": {"speaker"}}}))
    return merged.model_copy(update={"sources": [InputSource(**x) for x in d["sources"]],
                                     "languages": [TrackLanguage(**x) for x in d["languages"]]})


def words_in_line_times(merged: MergedOutput) -> MergedOutput:
    """Return a copy of `merged` where a line whose start or end was changed (by hand, or moved to make
    room for an added line) has its words fitted to its own times, so SRT, which times its subtitles by
    the words, writes it where the line now is. A transcribed line starts where its words start and
    ends where they end (the merge and Label Track both make it so); one that no longer does was
    retimed. Its words keep their real times wherever they still fit; only what a moved edge forces
    changes. Made longer at an end, the first word's start (or the last word's end) moves out to the
    line's edge. Made shorter, what lies beyond the new edge is brought to it: a word cut by the edge
    ends (or starts) there. So the first subtitle starts at the line's start and the last ends at its
    end. Words left wholly outside the new times (a run at the start, at the end, or both) are drawn
    in at that edge, not dropped, since their text is still the line's: they and the nearest word
    that still fits share the time from that word's start to the line's end (or from the line's start
    to that word's end), in their order and in proportion to their lengths; every other word keeps its
    real times. Only when no word has any time left in the line (it was moved somewhere else
    entirely) is its run of words stretched or squeezed evenly onto its times. Every other line is
    left exactly as it is."""
    segs = []
    for seg in merged.segments:
        w = seg.words
        a, b = (min(x.start for x in w), max(x.end for x in w)) if w else (seg.start, seg.end)
        if (a, b) == (seg.start, seg.end):
            segs.append(seg)
            continue
        lo, hi = seg.start, seg.end
        ins = [x.end > lo and x.start < hi for x in w]     # the words that still have some time in the line
        f = ins.index(True) if any(ins) else -1
        l = len(w) - 1 - ins[::-1].index(True) if any(ins) else -1
        if f >= 0 and all(ins[f:l + 1]):                    # they are one run: clip them, draw strays in
            clip = lambda t: min(max(t, lo), hi)
            fit = [Word(word=x.word, start=clip(x.start), end=clip(x.end)) for x in w]
            fit[0].start, fit[-1].end = lo, hi              # the moved edges, exactly
            if f == l and 0 < f < len(w) - 1:               # one word fits, strays on both sides: all share the line
                fit = _share(w, lo, hi)
            else:
                if f > 0:                                   # strays before the start, with the first word that fits
                    fit[:f + 1] = _share(w[:f + 1], lo, fit[f].end)
                if l < len(w) - 1:                          # strays after the end, with the last word that fits
                    fit[l:] = _share(w[l:], fit[l].start, hi)
        elif b <= a:   # words of no length at all: each takes the whole line
            fit = [Word(word=x.word, start=lo, end=hi) for x in w]
        else:          # even stretch; exact at both ends (no rounding in between), never outside the line
            scale = (hi - lo) / (b - a)
            at = lambda t: hi if t == b else min(max(lo + (t - a) * scale, lo), hi)
            fit = [Word(word=x.word, start=at(x.start), end=at(x.end)) for x in w]
        segs.append(seg.model_copy(update={"words": fit}))
    return merged.model_copy(update={"segments": segs})


def _share(words: list[Word], start: float, end: float) -> list[Word]:
    """`words` laid one after another over start..end, in their order, each taking a part in proportion
    to its own length (counted as at least 1 ms, so a word of no length still gets some); exact at
    both ends."""
    lens = [max(x.end - x.start, 0.001) for x in words]
    total, acc, t, out = sum(lens), 0.0, start, []
    for k, x in enumerate(words):
        acc += lens[k]
        u = end if k == len(words) - 1 else min(start + (end - start) * acc / total, end)
        out.append(Word(word=x.word, start=t, end=u))
        t = u
    return out


def in_start_order(merged: MergedOutput) -> MergedOutput:
    """Return a copy of `merged` with its lines by start, ties by end. The editor's list can be out of
    order (an added line goes straight after the line it follows; a start changed by hand stays put),
    and is left so while editing; what is written never is. A line with no timing keeps its place
    after the line before it, rather than going to the top at 0."""
    key, keys = (float("-inf"), float("-inf")), []
    for seg in merged.segments:
        if "no_timing" not in seg.flags:
            key = (seg.start, seg.end)
        keys.append(key)
    order = sorted(range(len(keys)), key=keys.__getitem__)   # stable: equal times keep the list's order
    return merged.model_copy(update={"segments": [merged.segments[k] for k in order]})


def pad_segments(merged: MergedOutput, pad: float) -> MergedOutput:
    """Return a copy of `merged` with every segment start pulled `pad`s earlier and end pushed
    `pad`s later (start clamped >= 0). Render-time only — words are left untouched, so the
    source transcript stays clean and SRT word-splitting still uses real word timings."""
    if not pad:
        return merged
    segs = [seg.model_copy(update={"start": max(0.0, seg.start - pad), "end": seg.end + pad})
            for seg in merged.segments]
    return merged.model_copy(update={"segments": segs})


# --- JSON / TXT / CSV ------------------------------------------------------------------

def to_json(merged: MergedOutput) -> str:
    return merged.model_dump_json(indent=2)


def to_txt(merged: MergedOutput, opts: ExportOptions | None = None) -> str:
    opts = opts or ExportOptions()
    lines = []
    for seg in merged.segments:
        body = f"{seg.speaker}: {seg.text}" if opts.show_speakers else seg.text
        # start + end timing in the transcript
        lines.append(f"[{_timecode(seg.start)} --> {_timecode(seg.end)}] {body}" if opts.txt_timestamps else body)
    return "\n".join(lines)


def to_csv(merged: MergedOutput) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["start", "end", "speaker", "text", "flags"])
    for seg in merged.segments:
        w.writerow([seg.start, seg.end, seg.speaker, seg.text, "|".join(seg.flags)])
    return buf.getvalue()


# --- preview: a short stretch of the file as it is written ------------------------------

PREVIEW_LINES = 6         # transcript lines in a preview
PREVIEW_JSON_LINES = 60   # a JSON preview stops after this many lines of text (word timings run long)


def preview_stretch(segments: list[Segment], n: int = PREVIEW_LINES) -> tuple[int, int]:
    """The lines a preview shows, as (first, end) indices into `segments` (the lines as written).
    With two or more speakers: the first `n` lines in a row, starting on the line before a speaker
    change, where the speaker changes at least twice, else the first such where it changes once;
    otherwise the first `n` lines."""
    n = min(n, len(segments))
    spk = [s.speaker for s in segments]
    starts = [min(c - 1, len(spk) - n) for c in range(1, len(spk)) if spk[c] != spk[c - 1]]
    for need in (2, 1):
        for i in starts:
            if sum(a != b for a, b in zip(spk[i:i + n], spk[i + 1:i + n])) >= need:
                return i, i + n
    return 0, n


def _line_at(text: str, part: str, fmt: str) -> int:
    """Where the lines after `part` begin in `text`: `part` is the same file written from only the
    transcript's first lines, so the two agree up to where it stops. The separator there is skipped:
    a newline, and in JSON the comma before it."""
    k = len(os.path.commonprefix([text, part]))
    if fmt == "json" and text.startswith(",", k):
        k += 1
    return k + 1 if k and text.startswith("\n", k) else k


def excerpt(text: str, before: str, through: str, fmt: str) -> tuple[str, bool]:
    """The part of the written file `text` that holds a stretch of lines, cut from `text` itself:
    `before` is the file written from only the lines before the stretch, `through` from those up to
    its end. JSON stops after PREVIEW_JSON_LINES lines. Returns the part and whether it was cut short.
    TXT, CSV and JSON, which write line after line; for SRT, srt_excerpt."""
    part = text[_line_at(text, before, fmt):_line_at(text, through, fmt)].rstrip("\r\n")
    if fmt == "json":
        part = part.removesuffix(",")
        lines = part.split("\n")
        if len(lines) > PREVIEW_JSON_LINES:
            return "\n".join(lines[:PREVIEW_JSON_LINES]), True
    return part, False


def srt_excerpt(merged: MergedOutput, opts: "ExportOptions", first: int, end: int) -> tuple[str, int, int]:
    """The part of the SRT file that holds the lines first..end-1: from the first of their subtitles to the
    last, with any subtitle of another line that comes between them. Returns the part and the numbers of
    its first and last subtitle."""
    subs = srt_subtitles(merged, opts)
    at = [n for n, (i, _) in enumerate(subs) if first <= i < end]
    return "\n".join(text for _, text in subs[at[0]:at[-1] + 1]).rstrip("\n"), at[0] + 1, at[-1] + 1


def export_all(merged: MergedOutput, out_dir: Path, basename: str,
               opts: ExportOptions | None = None,
               formats: list[str] | None = None) -> list[Path]:
    """Write the chosen formats as <basename>.{ext} into out_dir (batch export).

    `formats` selects which of srt/txt/csv/json to write; None (default) writes all four.
    """
    opts = opts or ExportOptions()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    renderers = {
        "srt": lambda: to_srt(merged, opts),
        "txt": lambda: to_txt(merged, opts),
        "csv": lambda: to_csv(merged),
        "json": lambda: to_json(merged),
    }
    chosen = [f for f in (formats or renderers) if f in renderers]
    written = []
    for ext in chosen:
        path = out_dir / f"{basename}.{ext}"
        # CSV comes with its own \r\n line ends: translated again, each row would be followed by an empty one
        path.write_text(renderers[ext](), encoding="utf-8", newline="" if ext == "csv" else None)
        written.append(path)
    return written


# --- SRT with word-level line splitting ------------------------------------------------

NO_ROOM, FIRST, EVERY = 0, 1, 2   # which of a line's subtitles are split to leave room for the speaker name


def to_srt(merged: MergedOutput, opts: ExportOptions | None = None) -> str:
    return "\n".join(text for _, text in srt_subtitles(merged, opts or ExportOptions()))


def srt_subtitles(merged: MergedOutput, opts: ExportOptions) -> list[tuple[int, str]]:
    """The file's subtitles in the order they are written, each as (index of the line it is from, its text
    with number and times). Order: by start time (see _by_start), so a line another speaker talks into has
    the other's subtitles between its own.

    With label_on_change a subtitle is named when the one before it in the file is another speaker's. The
    name takes room, which changes how the line splits, which can change the order and so who is named. So
    the lines are split without a name first, and a line where a name doesn't fit is split again: with room
    on its first subtitle (FIRST), or, when a later one needs it, on every one, exactly as with a name on
    each (EVERY). That repeats until every name fits or has its room already (one longer than the line never
    fits); a line never gets room taken back, so it ends."""
    segs = merged.segments
    names = [f"{seg.speaker}: " if opts.show_speakers else "" for seg in segs]
    room = [NO_ROOM if opts.label_on_change else EVERY] * len(segs)
    cuts = [list(_segment_cues(seg, opts, r)) for seg, r in zip(segs, room)]
    while True:
        order, named, more = _by_start(segs, cuts), [], {}
        for n, (i, k) in enumerate(order):
            named.append(not opts.label_on_change or n == 0 or segs[order[n - 1][0]].speaker != segs[i].speaker)
            need = EVERY if k else FIRST
            if named[-1] and room[i] < need and len(names[i] + cuts[i][k][2].split("\n", 1)[0]) > opts.chars_per_line:
                more[i] = need
        if not more:
            break
        for i, need in more.items():
            room[i], cuts[i] = need, list(_segment_cues(segs[i], opts, need))
    out = []
    for n, (i, k) in enumerate(order):
        start, end, text = cuts[i][k]
        out.append((i, f"{n + 1}\n{_timecode(start)} --> {_timecode(end)}\n{names[i] if named[n] else ''}{text}\n"))
    return out


def _by_start(segs: list[Segment], cuts: list[list[tuple]]) -> list[tuple[int, int]]:
    """Every subtitle, as (line, number within the line), by start time in the milliseconds written. On equal
    starts the line that comes first in `segs` goes first. A line's own subtitles keep their order, and a
    line with no timing stays right after the last subtitle of the line before it (as in in_start_order)."""
    keys, last = [], float("-inf")
    for i, seg in enumerate(segs):
        at = last if "no_timing" in seg.flags else float("-inf")
        for k, (start, _, _) in enumerate(cuts[i]):
            if "no_timing" not in seg.flags:
                at = max(at, _ms(start))
            keys.append((at, i, k))
        last = at
    return [(i, k) for _, i, k in sorted(keys)]


def _segment_cues(seg: Segment, opts: ExportOptions, room: int):
    """Yield (start, end, text without the speaker name) cues for a segment, splitting on real word timing.

    With word data, words are packed into lines (<= CPL) and grouped into cues of <=
    max_lines lines; each cue's timing comes from its first/last word. Without word data,
    the text is wrapped and time is interpolated across the segment span. `room`: which cues'
    first lines are kept short enough for the name to go before them (NO_ROOM, FIRST, EVERY).
    """
    lead = len(f"{seg.speaker}: ") if opts.show_speakers and room else 0
    # How often a line gets the name's width taken off (huge = only line 0).
    span = opts.max_lines if room == EVERY else 10**9

    # Limits off: one cue per segment, whole text, segment timing — no splitting. Its line breaks stay, but
    # not a blank line, which would end the subtitle there.
    if not opts.apply_limits:
        yield seg.start, seg.end, "\n".join(ln for ln in re.split(r"\r\n?|\n", seg.text) if ln.strip())
        return

    words, unspaced = seg.words, _UNSPACED.search(seg.text)
    said, text = " ".join(w.word.strip() for w in words), seg.text.strip()
    if unspaced:                       # its words are timed one by one, but written without spaces
        said, text = "".join(said.split()), "".join(text.split())
    if words and said != text:
        # The text was edited (or decorated) after transcription, so the words no longer match it.
        if opts.edited_timing == "whole":
            lines = _wrap_text(seg.text, opts.chars_per_line, lead, span)
            yield seg.start, _enforce_min(seg.start, seg.end, opts.min_duration), "\n".join(lines)
            return
        words = (_timed_pieces if unspaced else _retime)(words, seg.text) if opts.edited_timing == "align" else None
    elif words and unspaced:
        words = _timed_pieces(words, seg.text)

    if words:
        if not unspaced:
            words = [w.model_copy(update={"word": f" {w.word.strip()}"}) for w in words]
        line_groups = _pack_words(words, opts.chars_per_line, lead, span)
        cues = _group_lines(line_groups, opts.max_lines)
        for k, words_per_cue in enumerate(cues):
            flat = [w for line in words_per_cue for w in line]
            start, end = flat[0].start, flat[-1].end
            # Words keep their real timing (pad_segments leaves them alone), so apply the safe cut
            # times and the padding here: only the segment's outer edges move; split points inside
            # stay on word timing.
            if k == 0:
                if opts.safe_cut and seg.safe_start is not None:
                    start = seg.safe_start
                start = max(0.0, start - opts.pad_seconds)
            if k == len(cues) - 1:
                if opts.safe_cut and seg.safe_end is not None:
                    end = seg.safe_end
                end += opts.pad_seconds
            text = "\n".join("".join(w.word for w in line).removeprefix(" ") for line in words_per_cue)
            yield start, _enforce_min(start, end, opts.min_duration), text
        return

    # Fallback: no word timings — wrap text, interpolate time evenly.
    text_lines = _wrap_text(seg.text, opts.chars_per_line, lead, span)
    cues = _chunk(text_lines, opts.max_lines)
    span = (seg.end - seg.start) / max(len(cues), 1)
    for i, cue_lines in enumerate(cues):
        start = seg.start + i * span
        end = _enforce_min(start, start + span, opts.min_duration)
        yield start, end, "\n".join(cue_lines)


def _norm(token: str) -> str:
    return re.sub(r"[^\w']+", "", token.lower())


def _retime(words: list[Word], text: str, min_match: float = 0.5) -> list[Word] | None:
    """Words for edited `text`, timed from the original `words`: a word that still matches keeps its
    exact timing; a changed or added one gets an even share of the time around it. Matching ignores
    case and punctuation, but the edited spelling and punctuation are what's written. None when the
    text was rewritten so heavily (under `min_match` of words in common) that the old timing says
    little; the caller then spreads the text evenly instead."""
    new = text.split()
    if not new:
        return None
    sm = difflib.SequenceMatcher(None, [_norm(w.word) for w in words], [_norm(t) for t in new], autojunk=False)
    if sm.ratio() < min_match:
        return None
    out: list[Word] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "delete":
            continue
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):   # same words, or a 1:1 fix
            out += [Word(word=new[j1 + k], start=words[i1 + k].start, end=words[i1 + k].end)
                    for k in range(j2 - j1)]
            continue
        if tag == "replace":                 # the new words take the time the old ones did
            t0, t1 = words[i1].start, words[i2 - 1].end
        else:                                # insert: the gap between the neighbouring words
            t0 = words[i1 - 1].end if i1 > 0 else words[0].start
            t1 = words[i1].start if i1 < len(words) else words[-1].end
        step = max(t1 - t0, 0.0) / (j2 - j1)
        out += [Word(word=new[j1 + k], start=t0 + k * step, end=t0 + (k + 1) * step) for k in range(j2 - j1)]
    return out


# Where a script written without spaces doesn't break: before closing punctuation, a small kana, a mark that
# repeats or lengthens what comes before it, or a Thai or Lao vowel written after its letter...
_NO_START = ("。、，．！？：；・…‥）」』】〉》〕］｝〟〜～｡､｣･ｰ,.!?:;)]}%»”’\u200b" "ーぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ々ゝゞヽヾ"
             "\u0e2f\u0e30\u0e32\u0e33\u0e45\u0e46\u0eaf\u0eb0\u0eb2\u0eb3\u0ec6")
# ...and after opening punctuation, a Thai or Lao vowel written before its letter, or the sign that stacks the
# next letter under this one (Burmese, Khmer).
_NO_END = "（「『【〈《〔［｛〝｢([{«“‘" "\u0e40\u0e41\u0e42\u0e43\u0e44\u0ec0\u0ec1\u0ec2\u0ec3\u0ec4\u1039\u17d2"
_WIDE = re.compile("[\u3001-\u303f\u30fb\uff01-\uff65]")      # full-width punctuation: a line may break beside it


def _pieces(text: str) -> list[str]:
    """`text` cut where a line may break, each piece with the space before it (" word"). A word in a script
    written without spaces is cut between its characters too: those pieces have no space before them."""
    out: list[str] = []
    for word in text.split():
        out.append(f" {word[0]}")
        if not _UNSPACED.search(word):
            out[-1] = f" {word}"
            continue
        last = word[0]                       # the last character that isn't a mark on the one before it
        for c in word[1:]:
            mark = unicodedata.category(c).startswith("M")
            alone = any(_UNSPACED.match(x) or _WIDE.match(x) for x in (last, c))     # not inside "GPT" or "100"
            if mark or not alone or c in _NO_START or out[-1][-1] in _NO_END:
                out[-1] += c
            else:
                out.append(c)
            if not mark:
                last = c
    return out


def _timed_pieces(words: list[Word], text: str) -> list[Word] | None:
    """The _pieces of `text`, timed from `words` character by character (word timing gives Japanese and
    Chinese one "word" per character; a longer word's time is shared evenly by its characters). An edited
    text is matched as in _retime, and gives None as there."""
    chars = []
    for w in words:
        token = "".join(w.word.split())
        step = (w.end - w.start) / max(len(token), 1)
        chars += [Word(word=c, start=w.start + k * step, end=w.end if k == len(token) - 1 else w.start + (k + 1) * step)
                  for k, c in enumerate(token)]
    timed = _retime(chars, " ".join("".join(text.split())))
    if not timed:
        return None
    out, i = [], 0
    for piece in _pieces(text):
        n = len(piece.removeprefix(" "))
        out.append(Word(word=piece, start=timed[i].start, end=timed[i + n - 1].end))
        i += n
    return out


def _width(cpl: int, lead: int, max_lines: int, line_index: int) -> int:
    """Room on a line: each cue's first line (every `max_lines`-th) also carries the `lead`-char
    speaker label, so it gets that much less."""
    return cpl - lead if line_index % max(max_lines, 1) == 0 else cpl


def _pack_words(words: list[Word], cpl: int, lead: int = 0, max_lines: int = 1) -> list[list[Word]]:
    """Greedily pack words into lines no wider than `cpl` characters, label included. Each word comes with
    the space before it, which doesn't count at the start of a line."""
    lines: list[list[Word]] = []
    cur: list[Word] = []
    cur_len = 0
    for w in words:
        if cur and cur_len + len(w.word) > _width(cpl, lead, max_lines, len(lines)):
            lines.append(cur)
            cur, cur_len = [], 0
        cur_len += len(w.word if cur else w.word.removeprefix(" "))
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def _group_lines(lines: list, max_lines: int) -> list[list]:
    return _chunk(lines, max_lines)


def _chunk(items: list, size: int) -> list[list]:
    if not items:
        return [[]]
    size = max(size, 1)          # 0 (an emptied box) counts as 1
    return [items[i:i + size] for i in range(0, len(items), size)]


def _wrap_text(text: str, cpl: int, lead: int = 0, max_lines: int = 1) -> list[str]:
    lines: list[str] = []
    cur = ""
    for piece in _pieces(text):
        candidate = f"{cur}{piece}".strip()
        if cur and len(candidate) > _width(cpl, lead, max_lines, len(lines)):
            lines.append(cur)
            cur = piece.strip()
        else:
            cur = candidate
    if cur:
        lines.append(cur)
    return lines or [""]


def _enforce_min(start: float, end: float, min_duration: float) -> float:
    return end if (end - start) >= min_duration else start + min_duration


def _ms(seconds: float) -> int:
    return round(max(seconds, 0.0) * 1000)


def _timecode(seconds: float) -> str:
    ms = _ms(seconds)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
