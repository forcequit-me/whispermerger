"""Scratch folders for the dev scripts: in .test-tmp at the top of the checkout (ignored by git),
never in the system temp folder."""

import contextlib
import tempfile
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".test-tmp"


@contextlib.contextmanager
def scratch_dir(prefix: str) -> Iterator[Path]:
    """A new folder in .test-tmp, deleted on the way out, also after an error. .test-tmp itself goes
    too once it is empty."""
    ROOT.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix=prefix, dir=ROOT, ignore_cleanup_errors=True) as td:
            yield Path(td)
    finally:
        with contextlib.suppress(OSError):   # not empty: something else is using it
            ROOT.rmdir()
