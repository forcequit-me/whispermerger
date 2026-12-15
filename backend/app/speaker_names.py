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


def _without_number(name: str, sources: list[dict]) -> Optional[str]:
    """The name a label was made from, or None when `name` isn't one: in a transcript that records its
    files, the number must be that of a ticked track with this name."""
    m = _LABEL.fullmatch(name)
    if not m or (sources and not any(t.get("speaker") == name and t.get("track_index") == int(m[3]) - 1
                                     for src in sources for t in _ticked(src))):
        return None
    return m[1]


def _ticked(source: dict) -> list[dict]:
    return [t for t in source.get("tracks") or [] if t.get("selected") is not False]


def dropped_label(merged: dict, removed: str) -> Optional[tuple[str, str]]:
    """Once the lines of speaker `removed` are gone from `merged`: the one label left of those that shared
    its name, and that name, which it can have again. None when `removed` had no label, when two or more
    labels of that name are left or none is, or when another track has the name by now (one of the same
    file; in a transcript that records no files, any line)."""
    sources = merged.get("sources") or []
    name = _without_number(removed, sources)
    if name is None:
        return None
    names = {s["speaker"] for s in merged["segments"]}
    left = [(n, plain) for n in names if (plain := _without_number(n, sources)) is not None
            and name_key(plain) == name_key(name)]
    if len(left) != 1:
        return None
    label, plain = left[0]
    others = ([t.get("speaker") or "" for src in sources if any(t.get("speaker") == label for t in _ticked(src))
               for t in _ticked(src)] if sources else names)
    return None if name_key(plain) in map(name_key, others) else (label, plain)
