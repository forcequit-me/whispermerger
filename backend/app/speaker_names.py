"""Ticked tracks of one file with the same speaker name, such as a raw and a processed recording of one
microphone (#43). After the merge every line keeps only its speaker's name, so each of those tracks gets
its track number on its name, counted from 1 as the app shows it: "Host (track 2)", "Host (track 3)".
Names are compared with the spaces around them left out, upper and lower case alike; unticked tracks don't
count. The same name in different files joined into one transcript is one person across files and gets no
number for that. The server names the tracks of every run (routes.api._prepare_sources); the page (app.js,
trackNames) only shows what the names will be. `dropped_label` takes the number off again once the other
tracks' lines are removed (edit_lines; app.js, droppedLabel). Standard library only: actions imports it."""

from __future__ import annotations

import re
from typing import Iterable, Optional


def name_key(name: str) -> str:
    """What two names are compared by."""
    return name.strip().lower()


def other_speaker(speakers: Iterable[str], old: str, new: str) -> Optional[str]:
    """The speaker besides `old` who has the name `new` already, as it is written in `speakers`, or None: a
    rename of `old` to `new` would join the two (edit_lines; app.js, otherSpeaker). Names are compared by
    name_key; one written exactly as `new` comes first."""
    same = [s for s in speakers if s != old and name_key(s) == name_key(new)]
    return new if new in same else same[0] if same else None


def track_names(tracks: Iterable[tuple[int, str, bool]]) -> list[str]:
    """The name each track's lines get. `tracks`: one file's (track number from 1, name as typed, ticked).
    A name no other ticked track has stays as typed. A label another ticked track has as its typed name
    gets the number once more ("Host (track 2) (track 2)"), so the two stay apart."""
    tracks = list(tracks)
    typed = [name_key(name) for _, name, ticked in tracks if ticked]
    out = []
    for number, name, ticked in tracks:
        if ticked and typed.count(name_key(name)) > 1:
            name = name.strip()
            while name_key(name) in typed:
                name = f"{name} (track {number})".strip()
        out.append(name)
    return out


# A name with its track number on it, also more than once (see track_names): the name, and the number.
_LABEL = re.compile(r"(.+?)( \(track ([0-9]+)\))\2*", re.S)


def _plain_names(name: str, sources: list[dict]) -> list[str]:
    """The names a label can have been made from, longest first, or [] when `name` isn't one: in a
    transcript that records its files, the number must be that of a ticked track with this name. A label
    with its number more than once has more than one: "Host (track 2) (track 2)" was made from "Host (track
    2)" when two tracks are typed that way, or from "Host" when another track is typed "Host (track 2)"."""
    m = _LABEL.fullmatch(name)
    if not m or (sources and not any(t.get("speaker") == name and t.get("track_index") == int(m[3]) - 1
                                     for src in sources for t in _ticked(src))):
        return []
    out, tail = [], m[2]
    while name.endswith(tail) and len(name) > len(tail):
        name = name[:-len(tail)]
        out.append(name)
    return out


def _ticked(source: dict) -> list[dict]:
    return [t for t in source.get("tracks") or [] if t.get("selected") is not False]


def dropped_label(merged: dict, removed: str) -> Optional[tuple[str, str]]:
    """Once the lines of speaker `removed` are gone from `merged`: the one label left of those that shared
    its name, and that name, which it can have again. None when `removed` had no label, when two or more
    labels of that name are left or none is, or when another track has the name by now (one of the same
    file; in a transcript that records no files, any line)."""
    sources = merged.get("sources") or []
    names = {s["speaker"] for s in merged["segments"]}
    # Each name `removed` can have been made from; the one label left with that name too. Two or more
    # left, or a match for more than one of the names: no answer.
    left = {(n, plain) for want in _plain_names(removed, sources) for n in names
            for plain in _plain_names(n, sources) if name_key(plain) == name_key(want)}
    if len(left) != 1:
        return None
    label, plain = left.pop()
    others = ([t.get("speaker") or "" for src in sources if any(t.get("speaker") == label for t in _ticked(src))
               for t in _ticked(src)] if sources else names)
    return None if name_key(plain) in map(name_key, others) else (label, plain)


def only_speaking(merged: dict) -> dict:
    """`merged` as a JSON file has it: a name is in it only when a line has it, exactly as written there. The
    track and the recorded language of any other speaker (left out of the export, removed, or silent) stay in
    their lists with an empty name, so tracks keep their numbers and the two lists still pair up. Entries that
    aren't objects (another program's JSON) stay as they are. `merged` itself stays complete."""
    speaking = {s["speaker"] for s in merged["segments"]}
    blank = ""
    while blank in speaking:      # a speaker whose name box was left empty talks: spaces tell the others apart
        blank += " "
    ticked = []                   # the ticked tracks' names

    def named(entry, name):
        return {**entry, "speaker": name if name in speaking else blank}

    def track(t):
        if not isinstance(t, dict):
            return t
        if t.get("selected") is not False:
            ticked.append(t.get("speaker"))
        return named(t, t.get("speaker"))

    out = {**merged}
    out.pop("language_warning", None)    # in a saved get_transcript answer: a sentence with names, worked out again when read
    if isinstance(merged.get("sources"), list):
        out["sources"] = [{**src, "tracks": [track(t) for t in src["tracks"]]}
                          if isinstance(src, dict) and isinstance(src.get("tracks"), list) else src for src in merged["sources"]]
    if isinstance(langs := merged.get("languages"), list):
        # One per ticked track, in order (as fillers._tracks pairs them), so an entry goes by its track's name: its
        # own may be from before a rename, in older transcripts. By its own where the two don't pair up.
        pair = len(ticked) == len(langs)
        out["languages"] = [named(x, ticked[k] if pair else x.get("speaker")) if isinstance(x, dict) else x
                            for k, x in enumerate(langs)]
    return out
