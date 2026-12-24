"""Whether transcripts can be written into a folder, found out before a run rather than after it. Stdlib
only: the CLI and MCP actions (actions.py) ask it too."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path


def check_folder(folder: Path, name: str = "") -> None:
    """Try to make `folder`, if it isn't there, and a file in it with a name as long as `name` (the file
    that is to come), so a path too long is found too. A RuntimeError says why it can't be used. What
    this made is taken away again: writing the transcript makes the folder, and a run that is canceled
    leaves none."""
    probe = folder / f".whispermerger-{uuid.uuid4().hex}".ljust(len(name), "-")
    made = []
    try:
        made = [p for p in (folder, *folder.parents) if not p.exists()]
        folder.mkdir(parents=True, exist_ok=True)
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        probe.unlink()
    except OSError as exc:
        raise RuntimeError(f"the folder {folder} can't be made or written in ({exc.strerror or exc})") from None
    finally:
        for p in made:                           # the deepest first
            _remove(p)


def _remove(folder: Path) -> None:
    """Windows keeps a deleted file for a moment while another program (a virus scanner) looks at it."""
    for _ in range(10):
        try:
            return folder.rmdir()
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.05)
