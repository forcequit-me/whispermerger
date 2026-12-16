"""Download one model's files, run as a subprocess by modelstore.DownloadManager.

A separate process so a cancel or a stalled connection can be ended at once (kill), with no
thread left blocked on a socket. Both kinds resume: Hugging Face keeps `.incomplete` blobs in its
cache, and URL downloads keep a `.part` file and continue with an HTTP Range request.

Usage: python -m app.fetch '<json spec>'
  {"kind": "hf", "repo": "...", "files": ["config.json", ...], "revision": "<commit>"}   (revision optional)
  {"kind": "url", "url": "...", "dest": "C:/.../file.pt", "size": 377664473}   (size optional)
  {"kind": "phonon", "cache": "C:/.../fermion", "profile": "five-value-25"}

It ends with 0 when the files are in, else with what `why` says of the error (NO_RETRY, NEW_ADDRESS,
or 1 when a retry may help), the reason the last line on stderr.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import shutil
import ssl
import sys
import threading
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

RETRY = 1                # the connection dropped, the server is busy, or an error we know nothing of
NO_RETRY = 40            # refused, missing, certificate, disk full, folder blocked: a retry gets the same answer
NEW_ADDRESS = 41         # refused at a signed address, which may have expired: a retry gets a new one
_PROXY_REFUSED = re.compile(r"Tunnel connection failed: 40[1347]\b")   # a proxy's answer is only in the text


def _small_blocks() -> None:
    """huggingface_hub writes a file to disk 10 MB at a time, and loses a block that isn't full when the
    connection goes or the app restarts the download (no data on disk for modelstore.STALL_SECONDS): a line
    slower than 10 MB in that time never got anywhere. 1 MB, as fetch_url."""
    from huggingface_hub import constants
    constants.DOWNLOAD_CHUNK_SIZE = 1 << 20


def fetch_hf(repo: str, files: list[str], revision: str | None = None) -> None:
    from huggingface_hub import hf_hub_download
    _small_blocks()
    for name in files:
        hf_hub_download(repo, name, revision=revision)


class _Kept(io.StringIO):
    """Keeps what is written to it, and passes it on to `out`."""

    def __init__(self, out):
        super().__init__()
        self.out = out

    def write(self, text: str) -> int:
        self.out.write(text)
        return super().write(text)


def fetch_phonon(cache: str, profile: str) -> None:
    """Phonon through its own package (fermion-research): download, check against the package's
    pinned SHA-256, unpack into `cache`/speech. Then the download itself goes: the unpacked folder
    is what loads. A stopped download stays in `cache` and the next one resumes it."""
    os.environ["FERMION_CACHE_DIR"] = cache
    # The package first checks that this machine can read and play audio; a download plays nothing.
    os.environ["FERMION_SPEECH_FETCH_ANYWAY"] = "1"
    from fermion._catalog import SPEECH_PROFILES
    from fermion._speech import fetch
    _small_blocks()
    pin = SPEECH_PROFILES[profile]
    said = _Kept(sys.stderr)
    try:
        with contextlib.redirect_stderr(said):
            fetch.ensure(pin["repo"], profile, pin, quiet=True)
    except SystemExit as exc:
        # Too little room to download and unpack: the package prints the figures over several lines (fermion.cli
        # _preflight_space) and ends the process. It asks for 64 MiB more than the figure it prints.
        short = re.search(r"ERROR: not enough disk space.*?space needed\s*: (.+?)\n.*?space free\s*: (.+?)\n",
                          said.getvalue(), re.S)
        if short:
            raise OSError(errno.ENOSPC, f"needs {short[1]} and some to spare, {short[2]} free") from exc
        raise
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


def _behind(exc: BaseException) -> Optional[BaseException]:
    """The error behind `exc`, None when there is none."""
    return exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)


def bad_certificate(exc: BaseException) -> Optional[str]:
    """The reason, when `exc` or an error behind it is a server's certificate that couldn't be checked, else None."""
    e = exc
    while e is not None:
        if isinstance(e, ssl.SSLCertVerificationError):
            return f"the download server's certificate couldn't be checked: {_one_line(e)}"
        e = _behind(e)
    return None


def why(exc: BaseException) -> tuple[int, str]:
    """Whether a retry can help after `exc` (RETRY, NO_RETRY or NEW_ADDRESS), and the reason on one line.
    Looks at the error and the ones behind it: huggingface_hub raises LocalEntryNotFoundError ("check
    your connection") for a refusal too, and the fermion package ends the process on a full disk."""
    certificate = bad_certificate(exc)
    if certificate:
        return NO_RETRY, certificate
    e = exc
    while e is not None:
        status = (e.code if isinstance(e, urllib.error.HTTPError)
                  else getattr(getattr(e, "response", None), "status_code", None))     # requests, huggingface_hub
        if status and 400 <= status < 500 and status not in (408, 425, 429):           # these three: try later
            said = ("the download server doesn't have this file" if status == 404
                    else "the download server refused access" if status in (401, 403)
                    else "the download server refused the request")
            return NEW_ADDRESS if _signed_address(e) else NO_RETRY, f"{said}: {' '.join(str(e).split())}"
        if status:
            return RETRY, _one_line(e)
        if getattr(e, "errno", None) == errno.ENOSPC:
            said = re.sub(r"^\[.*?\] ", "", " ".join(str(e).split()))                    # without "[Errno 28]"
            return NO_RETRY, f"not enough disk space: {said}"
        if (isinstance(e, PermissionError) and e.filename is not None          # none: a firewall's, on a socket
                or type(e).__name__ == "OfflineModeIsEnabled"                          # HF_HUB_OFFLINE is set
                or _PROXY_REFUSED.search(str(e))):
            return NO_RETRY, _one_line(e)
        e = _behind(e)
    if type(exc).__name__ == "LocalEntryNotFoundError" and exc.__cause__:
        exc = exc.__cause__
    lost = isinstance(exc, (ConnectionError, TimeoutError, urllib.error.URLError)) or any(
        c.__module__ == "requests.exceptions" and c.__name__ in ("ConnectionError", "Timeout", "ChunkedEncodingError")
        for c in type(exc).__mro__)
    return RETRY, ("lost the connection to the download server: " if lost else "") + _one_line(exc)


def _one_line(exc: BaseException) -> str:
    return " ".join("".join(traceback.format_exception_only(exc)).split())


def _signed_address(exc: BaseException) -> bool:
    """Whether a Hugging Face download was refused by the storage the Hub sends it to: an address on
    another host is a signed one, good for a limited time (huggingface_hub tells them apart the same way)."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    from huggingface_hub import constants
    return urlsplit(exc.response.url).netloc != urlsplit(constants.ENDPOINT).netloc


def _exit_with_parent() -> None:
    """The server holds our stdin open. If it dies (Shutdown, closed window, crash), stdin hits EOF
    and we stop too: otherwise a restarted server's download and this one write the same file."""
    sys.stdin.read()
    os._exit(1)


if __name__ == "__main__":
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    spec = json.loads(sys.argv[1])
    try:
        if spec["kind"] == "hf":
            fetch_hf(spec["repo"], spec["files"], spec.get("revision"))
        elif spec["kind"] == "phonon":
            fetch_phonon(spec["cache"], spec["profile"])
        else:
            fetch_url(spec["url"], spec["dest"], spec.get("size", 0))
    except BaseException as exc:
        code, reason = why(exc)
        if code != RETRY or not isinstance(exc, SystemExit):      # a package that ends the process has said why
            sys.stderr.reconfigure(encoding="utf-8")
            print(reason, file=sys.stderr)
        sys.exit(code)
