"""Download one model's files, run as a subprocess by modelstore.DownloadManager.

A separate process so a cancel or a stalled connection can be ended at once (kill), with no
thread left blocked on a socket. Both kinds resume: Hugging Face keeps `.incomplete` blobs in its
cache, and URL downloads keep a `.part` file and continue with an HTTP Range request.

Usage: python -m app.fetch '<json spec>'
  {"kind": "hf", "repo": "...", "files": ["config.json", ...], "revision": "<commit>"}   (revision optional)
  {"kind": "url", "url": "...", "dest": "C:/.../file.pt", "size": 377664473}   (size optional)
  {"kind": "phonon", "cache": "C:/.../fermion", "profile": "five-value-25"}
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import urllib.request
from pathlib import Path


def fetch_hf(repo: str, files: list[str], revision: str | None = None) -> None:
    from huggingface_hub import hf_hub_download
    for name in files:
        hf_hub_download(repo, name, revision=revision)


def fetch_phonon(cache: str, profile: str) -> None:
    """Phonon through its own package (fermion-research): download, check against the package's
    pinned SHA-256, unpack into `cache`/speech. Then the download itself goes: the unpacked folder
    is what loads. A stopped download stays in `cache` and the next one resumes it."""
    os.environ["FERMION_CACHE_DIR"] = cache
    # The package first checks that this machine can read and play audio; a download plays nothing.
    os.environ["FERMION_SPEECH_FETCH_ANYWAY"] = "1"
    from fermion._catalog import SPEECH_PROFILES
    from fermion._speech import fetch
    pin = SPEECH_PROFILES[profile]
    fetch.ensure(pin["repo"], profile, pin, quiet=True)
    shutil.rmtree(Path(cache) / f"models--{pin['repo'].replace('/', '--')}", ignore_errors=True)


def fetch_url(url: str, dest: str, size: int = 0) -> None:
    """`size`: the file's full size from the HEAD request (0 = unknown), used when the response
    doesn't state its own length."""
    dest_p = Path(dest)
    part = dest_p.with_name(dest_p.name + ".part")
    dest_p.parent.mkdir(parents=True, exist_ok=True)
    have = part.stat().st_size if part.exists() else 0
    req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
    with urllib.request.urlopen(req, timeout=60) as resp:
        mode = "ab" if have and resp.status == 206 else "wb"   # server ignored Range -> restart
        length = resp.headers.get("Content-Length")
        expected = ((have if mode == "ab" else 0) + int(length)) if length else size
        with open(part, mode) as out:
            while chunk := resp.read(1 << 20):
                out.write(chunk)
    # urllib raises nothing when a response ends before its stated length: check it here, or a
    # cut-short file gets the model's name. The .part stays, and the retry resumes from it.
    if part.stat().st_size < expected:
        raise ConnectionError("the server closed the connection before the end of the file")
    part.replace(dest_p)


def _exit_with_parent() -> None:
    """The server holds our stdin open. If it dies (Shutdown, closed window, crash), stdin hits EOF
    and we stop too: otherwise a restarted server's download and this one write the same file."""
    sys.stdin.read()
    os._exit(1)


if __name__ == "__main__":
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    spec = json.loads(sys.argv[1])
    if spec["kind"] == "hf":
        fetch_hf(spec["repo"], spec["files"], spec.get("revision"))
    elif spec["kind"] == "phonon":
        fetch_phonon(spec["cache"], spec["profile"])
    else:
        fetch_url(spec["url"], spec["dest"], spec.get("size", 0))
