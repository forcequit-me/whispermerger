"""Two ticked tracks of one file with the same speaker name are refused before a run (#43): after the
merge every line keeps only its speaker's name, so their lines couldn't be told apart (Remove speaker,
Include, renaming, a line's own-track play, safe cut times). Names are compared with the spaces around
them left out, upper and lower case alike; unticked tracks don't count. The same name in different
files joined into one transcript is one person across files, and stays allowed. The page (app.js,
nameClash) and the CLI and MCP (actions) give the same message. Standard library only: actions
imports it."""

from __future__ import annotations

import re
from typing import Iterable, Optional


def same_name_refusal(filename: str, tracks: Iterable[tuple[str, bool]],
                      project: Optional[str] = None) -> Optional[str]:
    """The refusal for two ticked tracks of `filename` with the same name, or None. `tracks`: each
    track's (speaker name, ticked). `project`: the Batch project the file is in, named first."""
    seen: dict[str, str] = {}
    for name, ticked in tracks:
        if not ticked:
            continue
        key = name.strip().lower()
        if key in seen:
            where = f'In project "{project}", two' if project is not None else "Two"
            return (f'{where} ticked tracks in "{filename}" are both named "{seen[key]}": '
                    "give each track its own speaker name.")
        seen[key] = name.strip()
    return None


_NAMED = re.compile(r'(are both named )".*?"(?=: give each track its own speaker name)', re.S)


def without_name(message: str) -> str:
    """`message` (a same_name_refusal) with the speaker name left out, as the server log keeps it."""
    return _NAMED.sub(r'\1(left out)', message)
