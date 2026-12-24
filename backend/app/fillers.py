"""Filler words ("um", "uh"): an optional setting that leaves them out of what is shown and exported.

Non-destructive: the stored transcript (text and word timings) keeps every word. `apply` gives the
view with the filler words taken out; turning the setting off, or taking a word off its list, brings
them back. The page has the same rules (fillerTokens, cleanText and restoreText in frontend/app.js),
run against the same cases in tests/test_fillers.py.

A filler word is a whole word whose letters (punctuation around it aside) match a word on the list,
ignoring case, except a word written in capitals ("ER"). Taking one out tidies the text around it: "Um, we went" -> "We went", "we, uh, went"
-> "we went", "We went home, um." -> "We went home.".

Stdlib only: actions.py (the CLI and MCP) imports this too.
"""

from __future__ import annotations

import unicodedata
from typing import Optional

# Only sounds that are never content. Words that are also real words ("like", "so", "well", Spanish
# "este", "pues", Portuguese "tipo") are left out, as are sounds that can carry meaning ("ah", "oh",
# "eh", "mm-hmm"). Keyed by Whisper's language code (pt-PT and pt-BR use "pt").
DEFAULTS: dict[str, list[str]] = {
    "en": ["er", "erm", "hm", "hmm", "uh", "uhh", "uhm", "um", "umm"],
    "es": ["ehm", "em"],
    "pt": ["ahn", "hum", "ãh"],
    "fr": ["euh", "euhm", "heu", "hum"],
    "de": ["hmm", "äh", "ähm", "öh", "öhm"],
}

_OPENERS = "\"“‘'([«¿¡"
_CLOSERS = "\"”’')]»"
_ENDS = ".?!"
_PAUSES = ",;:-–—"


def _wordy(ch: str) -> bool:
    """A letter, digit or combining mark (as [\\p{L}\\p{N}\\p{M}] in the page)."""
    return unicodedata.category(ch)[0] in "LNM"


def split(token: str) -> tuple[str, str, str]:
    """A token as (leading punctuation, the word, trailing punctuation)."""
    a = 0
    while a < len(token) and not _wordy(token[a]):
        a += 1
    b = len(token)
    while b > a and not _wordy(token[b - 1]):
        b -= 1
    return token[:a], token[a:b], token[b:]


def is_filler(core: str, words: set[str]) -> bool:
    """Whether a token's word (split's middle part) is on the list. A word in capitals ("ER") is an
    abbreviation, not a sound, and stays."""
    return bool(core) and core.lower() in words and not (len(core) > 1 and core.isupper())


def normalize(word: str) -> str:
    """A list entry as it is kept: the word alone, lower case ("Um," -> "um"); "" when it has no letters."""
    return split(word.strip())[1].lower()


def lists(stored) -> dict[str, list[str]]:
    """Every language's list: the defaults, with the languages the user changed (`stored`) in their place."""
    out = {k: list(v) for k, v in DEFAULTS.items()}
    if isinstance(stored, dict):
        for k, v in stored.items():
            if isinstance(k, str) and isinstance(v, list):
                out[k] = sorted({w for w in v if isinstance(w, str) and w})
    return out


def _first_letter(s: str) -> int:
    return next((k for k, ch in enumerate(s) if unicodedata.category(ch)[0] == "L"), -1)


def _capital(s: str) -> bool:
    k = _first_letter(s)
    return k >= 0 and s[k] != s[k].lower() and s[k] == s[k].upper()


def _capitalize(s: str) -> str:
    k = _first_letter(s)
    if k < 0 or s[k] != s[k].lower() or s[k] == s[k].upper():
        return s
    return s[:k] + s[k].upper() + s[k + 1:]


def _ends_sentence(s: str) -> bool:
    s = s.rstrip(_CLOSERS)
    return bool(s) and (s[-1] in _ENDS or s[-1] == "…")


def _sentence_mark(trail: str) -> str:
    """The sentence end a filler's trailing punctuation carries ("." "?" "!"), or "" (an ellipsis is a pause)."""
    t = trail.rstrip(_CLOSERS).replace(",", "")
    if t in ("...", "…") or not any(c in _ENDS for c in t):
        return ""
    return "".join(c for c in t if c in _ENDS)


def tokens(surfaces: list[str], words: set[str]) -> list[list]:
    """The tokens of a line (`surfaces`, in order) that stay, as [index, surface], tidied where a
    filler word next to them was taken out:
    - a filler that ends a sentence ("um.") hands its full stop to the word before it, which loses
      a trailing comma ("home, um." -> "home.");
    - a capitalized filler at the start of a sentence hands its capital to the next word
      ("Um, we" -> "We");
    - commas on both sides of a filler go with it ("we, uh, went" -> "we went");
    - a filler at the end of the line takes the comma before it ("home, uh" -> "home");
    - an opening quote or bracket before a filler moves to the next word, unless the filler closes it."""
    out: list[list] = []
    cap = False
    carry = ""
    removed_last = False
    for i, tok in enumerate(surfaces):
        lead, core, trail = split(tok)
        if is_filler(core, words):
            prev = out[-1] if out else None
            mark = _sentence_mark(trail)
            if mark:
                if prev and not _ends_sentence(prev[1]):
                    prev[1] = prev[1].rstrip(_PAUSES) + mark
            else:
                if (prev is None or _ends_sentence(prev[1])) and _capital(core):
                    cap = True
                if prev and trail and prev[1].endswith(","):
                    prev[1] = prev[1][:-1]
            opens = "".join(c for c in lead if c in _OPENERS)
            if opens and not any(c in _CLOSERS for c in trail):
                carry += opens
            removed_last = True
            continue
        s = carry + tok
        carry = ""
        if cap:
            s = _capitalize(s)
            cap = False
        out.append([i, s])
        removed_last = False
    if removed_last and out and out[-1][1].endswith(","):
        out[-1][1] = out[-1][1][:-1]
    return out


def _spaced(text: str) -> tuple[str, list[str], list[str], str]:
    """text as (leading space, its tokens, the space before each token after the first, trailing space)."""
    toks, seps, k, n = [], [], 0, len(text)
    while k < n and text[k].isspace():
        k += 1
    lead = text[:k]
    while k < n:
        a = k
        while k < n and not text[k].isspace():
            k += 1
        toks.append(text[a:k])
        b = k
        while k < n and text[k].isspace():
            k += 1
        seps.append(text[b:k])
    tail = seps.pop() if seps else ""
    return lead, toks, seps, tail


def _has(toks: list[str], words: set[str]) -> bool:
    return any(is_filler(split(t)[1], words) for t in toks)


def clean_text(text: str, words: set[str]) -> str:
    """text without its filler words, tidied (see tokens). Text with none is returned as it is; a line
    that held only filler words becomes ""."""
    lead, toks, seps, tail = _spaced(text)
    if not words or not _has(toks, words):
        return text
    kept = tokens(toks, words)
    if not kept:
        return ""
    out = lead + kept[0][1]
    for (a, _), (b, s) in zip(kept, kept[1:]):
        between = seps[a:b]                       # the spaces between the two, fillers taken out
        out += next((x for x in between if "\n" in x), between[0]) + s
    return out + tail


def _lcs_steps(a: list[str], b: list[str]) -> list[tuple[str, int, int]]:
    """A shortest edit from a to b: ("=", i, j), ("-", i, j) or ("+", i, j) steps, as lcsSteps in the page."""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == b[j] else max(dp[i + 1][j], dp[i][j + 1])
    steps, i, j = [], 0, 0
    while i < n or j < m:
        if i < n and j < m and a[i] == b[j]:
            steps.append(("=", i, j)); i += 1; j += 1
        elif j >= m or (i < n and dp[i + 1][j] >= dp[i][j + 1]):
            steps.append(("-", i, j)); i += 1
        else:
            steps.append(("+", i, j)); j += 1
    return steps


def restore(stored: str, shown: str, words: set[str]) -> str:
    """The text to store when a line shown without its filler words is edited to `shown`: what was
    typed, with the line's filler words kept where they were, so turning the setting off brings them
    back. A word that was not changed keeps its stored form (the capital or comma tidying gave it is
    the view's). Filler words of a changed or deleted stretch stay just before what replaced it, and
    those of a line that held nothing else lead it. A line with no filler words stores `shown` as typed."""
    _, stoks, _, _ = _spaced(stored)
    if not words or not _has(stoks, words):
        return shown
    if shown == clean_text(stored, words):        # nothing changed: the stored text, spaces and all
        return stored
    kept = tokens(stoks, words)
    before: list[list[str]] = []                  # the fillers just before each kept token
    at = 0
    for idx, _ in kept:
        before.append(stoks[at:idx])
        at = idx + 1
    after = stoks[at:]                            # the fillers after the last kept token (all, when none is kept)
    lead, ntoks, nseps, tail = _spaced(shown)
    sep = lambda j: lead if j == 0 else nseps[j - 1]
    out: list[list[str]] = []                     # [space before, token]
    run_fill: list[str] = []
    run_new: list[int] = []

    def emit(fill: list[str], j: Optional[int], token: Optional[str]) -> None:
        """fill, then token (a token of shown at j), the fill taking the token's space before it."""
        first = sep(j) if j is not None else " "
        for k, f in enumerate(fill):
            out.append([first if k == 0 else " ", f])
        if token is not None:
            out.append([" " if fill else sep(j), token])

    def flush() -> None:
        if run_new:
            emit(run_fill, run_new[0], ntoks[run_new[0]])
            for j in run_new[1:]:
                out.append([sep(j), ntoks[j]])
        else:
            emit(run_fill, None, None)
        run_fill.clear(); run_new.clear()

    lead_fill = after if not kept else []
    if lead_fill:
        run_fill += lead_fill
    for op, i, j in _lcs_steps([s for _, s in kept], ntoks):
        if op == "=":
            flush()
            emit(before[i], j, stoks[kept[i][0]])
        elif op == "-":
            run_fill += before[i]
        else:
            run_new.append(j)
    flush()
    if kept and after:
        emit(after, None, None)
    if not out:
        return shown
    out[0][0] = lead
    return "".join(s + t for s, t in out) + tail


# --- which list a line uses ------------------------------------------------------------------

def _base(code) -> Optional[str]:
    return code.split("-")[0].lower() if isinstance(code, str) and code else None


def _tracks(merged: dict) -> list[tuple]:
    """The transcript's tracks in the order they were transcribed, as (speaker, the time its file
    starts at in the transcript, language code): the files' selected tracks (`sources`, whose speaker
    names follow a rename), each file starting where the one before it ends, paired in order with
    `languages` (one per track). In a JSON file the track of a speaker without lines has no name and no
    language (speaker_names.only_speaking): then the others pair up. [] when the two don't pair up one to one."""
    out, base = [], 0.0
    for src in merged.get("sources") or []:
        if not isinstance(src, dict):
            return []
        out += [(t.get("speaker"), base) for t in src.get("tracks") or []
                if isinstance(t, dict) and t.get("selected") is not False]
        base += src.get("duration") or 0.0
    langs = merged.get("languages") or []
    if len(langs) != len(out):
        out = [x for x in out if x[0]]
    if not out or len(langs) != len(out):
        return []
    return [(spk, at, _base(x.get("language")) if isinstance(x, dict) else None)
            for (spk, at), x in zip(out, langs)]


def _own_language(merged: dict, seg: dict) -> Optional[str]:
    """The language of the track a line comes from, or None when that can't be told. Its track is
    the one of its speaker in the file its start falls in (files joined one after another: each has
    its own tracks). A transcript with no files recorded (a Label Track result, an older transcript)
    uses the speaker's recorded language instead, when it has only one. A name no track has gets None,
    even if a language was once recorded under it: a rename updates the tracks, and older files may
    not have renamed the recorded languages."""
    spk = seg.get("speaker")
    tracks = _tracks(merged)
    if tracks:
        mine = [(at, lang) for s, at, lang in tracks if s == spk]
        if not mine:
            return None
        t = seg.get("start") or 0.0
        at = max((a for a, _ in mine if a <= t), default=min(a for a, _ in mine))
        found = {lang for a, lang in mine if a == at}
    else:
        found = {_base(x.get("language")) for x in merged.get("languages") or []
                 if isinstance(x, dict) and x.get("speaker") == spk}
    return found.pop() if len(found) == 1 else None


def _nameless_track(merged: dict) -> bool:
    return any(isinstance(t, dict) and t.get("selected") is not False and not t.get("speaker")
               for src in merged.get("sources") or [] if isinstance(src, dict) for t in src.get("tracks") or [])


def line_words(merged: dict, seg: dict, all_lists: dict[str, list[str]], my_languages: list[str]) -> set[str]:
    """The filler words for one line: the list of the language its own track was transcribed in (as
    the transcript records it; Auto-detect's choice for that track), see _own_language. Where that
    can't be told (a speaker the transcript's tracks don't name, two tracks of one name in one file
    with different languages, or a transcript file from elsewhere), the candidates are the languages
    the transcript records, or "Languages I use" when it records none, and only words on every
    candidate's list are removed. No candidates: nothing is removed. Where a ticked track has no name, its
    language isn't recorded any more and may be this line's: "Languages I use" then stand in for it, too."""
    own = _own_language(merged, seg)
    if own:
        cands = {own}
    else:
        cands = {c for c in (_base(x.get("language")) for x in merged.get("languages") or []
                             if isinstance(x, dict)) if c}
        if not cands or _nameless_track(merged):
            mine = {c for c in map(_base, my_languages or []) if c}
            cands = cands | mine if mine else set()
    if not cands:
        return set()
    sets = [set(all_lists.get(c, [])) for c in cands]
    return set.intersection(*sets)


def clean_segment(seg: dict, words: set[str]) -> dict:
    """A line without its filler words: its text and its word timings. A line whose start and end
    were its words' (not retimed by hand) starts and ends at its remaining words, and its safe cut
    times follow (_safe_cuts). A line without word timings, or retimed by hand, keeps its times.
    Returns seg itself when nothing changes."""
    text = seg.get("text") or ""
    new_text = clean_text(text, words)
    ws = seg.get("words") or []
    kept = tokens([str(w.get("word", "")).strip() for w in ws], words) if words and ws else None
    if new_text == text and (kept is None or len(kept) == len(ws) and
                             all(s == str(ws[i].get("word", "")).strip() for i, s in kept)):
        return seg
    out = {**seg, "text": new_text}
    if kept is not None:
        new_ws = [ws[i] if s == str(ws[i].get("word", "")).strip() else {**ws[i], "word": s} for i, s in kept]
        out["words"] = new_ws
        tight = (min(w["start"] for w in ws), max(w["end"] for w in ws)) == (seg.get("start"), seg.get("end"))
        if tight and new_ws:
            out["start"] = min(w["start"] for w in new_ws)
            out["end"] = max(w["end"] for w in new_ws)
            _safe_cuts(seg, out, ws[:kept[0][0]], ws[kept[-1][0] + 1:])
    return out


SAFE_REACH = 0.2    # as silence.SAFE_REACH: the farthest a safe cut time lies from the line's own time


def _safe_cuts(seg: dict, out: dict, gone_before: list[dict], gone_after: list[dict]) -> None:
    """The safe cut times of a line whose start or end moved in to its first or last remaining word
    (`out`, from `seg`; `gone_before` / `gone_after`: the filler words taken off that edge). The old
    one lay before (after) the filler word, so a Safe cut export would still include it. It moves to
    the middle of the gap between the filler word and the remaining word, at most SAFE_REACH from
    that word: never into the filler word by the word timings, and inside the stretch the line
    covered already, so no other speaker's sound is newly cut into. Its unsafe_cut flag, about the old
    time, goes; a line without safe cut times gets none."""
    flags = list(seg.get("flags") or [])
    if gone_before and out["start"] != seg.get("start"):
        if seg.get("safe_start") is not None:
            gap = max(w["end"] for w in gone_before)
            out["safe_start"] = round(min(out["start"], max((gap + out["start"]) / 2, out["start"] - SAFE_REACH)), 3)
        flags = [f for f in flags if f != "unsafe_cut_start"]
    if gone_after and out["end"] != seg.get("end"):
        if seg.get("safe_end") is not None:
            gap = min(w["start"] for w in gone_after)
            out["safe_end"] = round(max(out["end"], min((out["end"] + gap) / 2, out["end"] + SAFE_REACH)), 3)
        flags = [f for f in flags if f != "unsafe_cut_end"]
    if flags != list(seg.get("flags") or []):
        out["flags"] = flags


def apply(merged: dict, on: bool, all_lists: dict[str, list[str]], my_languages: list[str],
          drop_empty: bool = False) -> dict:
    """merged with filler words taken out of every line, when `on`; merged itself otherwise or when
    nothing changes. drop_empty (exports): a line that held only filler words is left out; without
    it the line stays, with no text, so line numbers stay the same."""
    if not on:
        return merged
    segs, changed = [], False
    for seg in merged.get("segments") or []:
        new = clean_segment(seg, line_words(merged, seg, all_lists, my_languages))
        if new is not seg:
            changed = True
            if drop_empty and not new["text"].strip() and (seg.get("text") or "").strip():
                continue
        segs.append(new)
    return {**merged, "segments": segs} if changed else merged
