"""Model downloads that fail: which failures are retried, which end at once, and that each one ends.
The Hugging Face cases run the installed huggingface_hub, in the app and in the real fetch process,
against a stand-in Hub on this machine: its error classes and wording are what matters here."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from huggingface_hub import constants

from app import modelstore as ms

BLOB = bytes(range(256)) * 4096             # 1 MB, the stand-in model's model.bin
FILES = {"config.json": b"{}", "model.bin": BLOB}
COMMIT = "c" * 40
GATED = {"X-Error-Code": "GatedRepo", "X-Error-Message": "Access to model acme/tiny is restricted. "
         "You must have access to it and be authenticated to access it. Please log in."}


class Hub:
    """A stand-in for Hugging Face and the storage its files come from (an address of its own, signed).
    `answers[request]` is what the next requests of that kind get before all goes well: a status, a
    (status, headers) pair or "drop" (the connection is closed without an answer); a list is used up
    one by one, anything else is for every request. Requests: "info", "look" (a file is looked up),
    "file" (from the Hub itself) and "blob" (from the storage)."""

    def __init__(self):
        self.answers, self.seen, self.signed = {}, [], 0
        self.stalls = False                 # the first blob request sends half and goes silent, and its address expires
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body=b"", headers=None):
                self.send_response(status)
                for k, v in {"Content-Length": str(len(body)), **(headers or {})}.items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            def _scripted(self, kind) -> bool:
                hub.seen.append(kind)
                a = hub.answers.get(kind)
                if isinstance(a, list):
                    a = a.pop(0) if a else None
                if a == "drop":
                    self.close_connection = True
                elif a:
                    status, headers = a if isinstance(a, tuple) else (a, {})
                    self._send(status, headers=headers)
                return bool(a)

            def do_HEAD(self):
                if self._scripted("look"):
                    return
                name = self.path.rsplit("/", 1)[1]
                headers = {"X-Repo-Commit": COMMIT, "ETag": f'"{name}-etag"', "Content-Length": str(len(FILES[name]))}
                if name == "model.bin":
                    hub.signed += 1
                    headers.update({"X-Linked-Size": str(len(BLOB)), "X-Linked-Etag": '"blobsha"', "Content-Length": "0",
                                    "Location": f"http://127.0.0.1:{hub.storage.server_port}/blob?Signature=KEY{hub.signed}"})
                self._send(302 if name == "model.bin" else 200, headers=headers)

            def do_GET(self):
                if self.path.startswith("/api/"):
                    if not self._scripted("info"):
                        self._send(200, json.dumps({"id": "acme/tiny", "sha": COMMIT, "siblings": [
                            {"rfilename": "config.json", "size": 2, "blobId": "config.json-etag"},
                            {"rfilename": "model.bin", "size": len(BLOB), "blobId": "x",
                             "lfs": {"sha256": "blobsha", "size": len(BLOB), "pointerSize": 1}}]}).encode())
                elif not self.path.startswith("/blob"):
                    if not self._scripted("file"):
                        self._send(200, FILES[self.path.rsplit("/", 1)[1]])
                elif hub.stalls and self.path.endswith("KEY1"):
                    hub.seen.append("blob")
                    if hub.seen.count("blob") > 1:
                        return self._send(403)                       # the address has expired
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(BLOB)))
                    self.end_headers()
                    self.wfile.write(BLOB[:len(BLOB) // 2])
                    self.wfile.flush()
                    time.sleep(4)
                    self.close_connection = True
                elif not self._scripted("blob"):
                    start = int((self.headers.get("Range") or "bytes=0-").split("=")[1].rstrip("-"))
                    hub.resumed_from = start
                    self._send(206 if start else 200, BLOB[start:])

            def log_message(self, *a):
                pass

        self.server, self.storage = (ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2))
        for s in (self.server, self.storage):
            threading.Thread(target=s.serve_forever, daemon=True).start()


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """The stand-in Hub, for this process and the fetch processes it starts, with a cache of its own."""
    hub = Hub()
    at, cache = f"http://127.0.0.1:{hub.server.server_port}", str(tmp_path / "hub")
    for k, v in {"HF_ENDPOINT": at, "HF_HUB_CACHE": cache, "HF_HOME": str(tmp_path), "HF_TOKEN": "",
                 "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "HF_HUB_DOWNLOAD_TIMEOUT": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(constants, "ENDPOINT", at)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", cache)
    monkeypatch.setattr(constants, "HF_HUB_DISABLE_IMPLICIT_TOKEN", True)
    yield hub
    hub.server.shutdown()
    hub.storage.shutdown()


TINY = ms.ModelEntry("whisper:standin", "whisper", "Stand-in", 1, repo="acme/tiny")


def _run(e=TINY, timeout=60):
    """Download `e` to its end: the download, and each reason it gave for a retry."""
    d, notes = ms.DownloadManager().start(e), []
    end = time.time() + timeout
    while d.active and time.time() < end:
        if d.status == "retrying" and d.note not in notes:
            notes.append(d.note)
        time.sleep(0.02)
    assert not d.active, f"still {d.status} after {timeout} s"
    return d, notes


# --- a dropped connection, or a busy server, while a file is looked up ---------------------

def test_a_busy_server_while_a_file_is_looked_up_is_retried(hub):
    hub.answers["look"] = [429]
    d, notes = _run()
    assert d.status == "done", d.error
    assert len(notes) == 1 and "429 Client Error: Too Many Requests" in notes[0]
    assert ms.is_installed(TINY)


def test_a_file_that_isnt_there_ends_the_download_at_once(hub):
    hub.answers["look"] = (404, {"X-Error-Code": "EntryNotFound", "X-Repo-Commit": COMMIT})
    d, notes = _run()
    assert d.status == "error" and "404 Client Error" in d.error and "Entry Not Found" in d.error
    assert not notes and hub.seen.count("look") == 1


# --- the first request: the model's size and file list -------------------------------------

@pytest.mark.parametrize("answer, said", [
    (429, "429 Client Error"), (503, "503 Server Error"), ("drop", "ConnectionError")])
def test_a_passing_failure_of_the_first_request_is_retried(hub, answer, said):
    hub.answers["info"] = [answer]
    d, notes = _run()
    assert d.status == "done", d.error
    assert len(notes) == 1 and said in notes[0] and notes[0].endswith("retrying (attempt 2)")


@pytest.mark.parametrize("answer", [
    (404, {"X-Error-Code": "RepoNotFound"}), (401, GATED), (403, GATED), (404, {"X-Error-Code": "RevisionNotFound"})])
def test_a_refused_or_missing_model_ends_at_the_first_request(hub, answer):
    hub.answers["info"] = answer
    d, notes = _run()
    assert d.status == "error" and d.error.startswith(f"couldn't reach the download server: {answer[0]} Client Error.")
    assert not notes and hub.seen == ["info"]


# --- refusals ------------------------------------------------------------------------------

@pytest.mark.parametrize("request_, status", [("look", 401), ("look", 403), ("file", 403)])
def test_a_gated_file_ends_the_download_at_once_and_says_so(hub, request_, status):
    hub.answers[request_] = (status, GATED)
    d, notes = _run()
    assert d.status == "error" and not notes
    assert d.error.startswith("the download server refused access: ") and "\n" not in d.error
    assert "Access to model acme/tiny is restricted" in d.error and "Please log in." in d.error
    assert hub.seen.count(request_) == 1


def test_a_plain_refusal_while_a_file_is_looked_up_ends_at_once(hub):
    """huggingface_hub hides this one behind "check your connection" (LocalEntryNotFoundError)."""
    hub.answers["look"] = 403
    d, notes = _run()
    assert d.status == "error" and not notes
    assert d.error.startswith("the download server refused access: 403 Forbidden")


def test_a_storage_address_refused_before_any_byte_ends_the_download(hub):
    """Each attempt gets a new address, so one refused from the start hasn't expired. config.json came in
    this attempt, so there is one more; model.bin alone is refused then, and the key isn't shown."""
    hub.answers["blob"] = 403
    d, notes = _run()
    assert d.status == "error" and len(notes) == 1
    assert d.error.startswith("the download server refused access: 403 Forbidden")
    assert "/blob?…" in d.error and "KEY" not in d.error + notes[0]


def test_an_address_that_expired_part_way_doesnt_end_the_download(hub):
    hub.stalls = True
    d, notes = _run()
    assert d.status == "done", d.error
    assert len(notes) == 1 and "refused access" in notes[0]
    assert hub.signed == 2 and hub.resumed_from == len(BLOB) // 2      # a new address, the kept half


# --- a download whose thread meets an error of its own -------------------------------------

@pytest.mark.parametrize("what", ["folder", "process"])
def test_a_helper_that_cant_start_ends_the_download(monkeypatch, what):
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: 0, 1))
    monkeypatch.setattr(ms, "MAX_PARALLEL", 1)

    def gone(*a, **k):
        raise FileNotFoundError(3, "The system cannot find the path specified", r"X:\work")

    if what == "folder":
        monkeypatch.setattr(ms, "working_dir", gone)
    else:
        monkeypatch.setattr(ms.subprocess, "Popen", gone)
    mgr = ms.DownloadManager()
    monkeypatch.setattr(ms, "downloads", mgr)
    ended = []

    def run():                                                         # a run that needs the model
        try:
            ms.ensure(TINY)
        except RuntimeError as exc:
            ended.append(str(exc))

    waiting = threading.Thread(target=run, daemon=True)
    waiting.start()
    waiting.join(5)
    assert not waiting.is_alive(), f"the run still waits; the download says {mgr.downloads[TINY.id].status}"
    d = mgr.downloads[TINY.id]
    assert d.status == "error" and r"X:\\work" in d.error and "cannot find the path" in d.error
    assert ended == [f"Download of Stand-in error: {d.error}"]
    assert mgr._slots.acquire(timeout=0)                               # the next one can start
