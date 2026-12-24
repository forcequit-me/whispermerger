"""Model downloads that fail: which failures are retried, which end at once, and that each one ends.
The Hugging Face cases run the installed huggingface_hub, in the app and in the real fetch process,
against a stand-in Hub on this machine: its error classes and wording are what matters here."""

import json
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
from huggingface_hub import constants, file_download
from huggingface_hub.utils import reset_sessions

from app import fetch, modelstore as ms, serverlog

MB = 1 << 20
BLOB = bytes(range(256)) * 4096 * 21        # 21 MB, the stand-in model's model.bin
FILES = {"config.json": b"{}", "model.bin": BLOB, "vocabulary.txt": b"a\n"}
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
        self.stalls = False                 # the first blob request sends 3 MB and goes silent, and its address expires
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
                            {"rfilename": "vocabulary.txt", "size": 2, "blobId": "vocabulary.txt-etag"},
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
                    self.wfile.write(BLOB[:3 * MB])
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
                 "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1", "HF_HUB_DOWNLOAD_TIMEOUT": "1", "HF_HUB_OFFLINE": "0"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(constants, "ENDPOINT", at)
    monkeypatch.setattr(file_download, "HUGGINGFACE_CO_URL_TEMPLATE", at + "/{repo_id}/resolve/{revision}/{filename}")
    monkeypatch.setattr(constants, "HF_HUB_CACHE", cache)
    monkeypatch.setattr(constants, "HF_HUB_DISABLE_IMPLICIT_TOKEN", True)
    yield hub
    hub.server.shutdown()
    hub.storage.shutdown()


TINY = ms.ModelEntry("whisper:standin", "whisper", "Stand-in", 1, repo="acme/tiny")
ONE_FILE = ms.ModelEntry("speech:standin", "speech", "Stand-in", 21, repo="acme/tiny", file="model.bin",
                         info={"engine": "standin"})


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


def test_a_whisper_download_counts_as_installed_only_once_its_last_file_is_there(hub):
    files = ms._plan(TINY)[0]["files"]
    assert sorted(files) == sorted(FILES)
    for name in files:
        assert not ms.is_installed(TINY), f"counted as installed without {name}"
        fetch.fetch_hf("acme/tiny", [name])
    assert ms.is_installed(TINY)


def test_a_whisper_model_left_without_its_vocabulary_can_be_downloaded_to_its_end(hub):
    """As a download that fetched model.bin before the smaller files left it."""
    fetch.fetch_hf("acme/tiny", ["config.json", "model.bin"])
    assert not ms.is_installed(TINY) and ms.has_partial(TINY)
    d, _ = _run()
    assert d.status == "done" and ms.is_installed(TINY) and hub.seen.count("blob") == 1


# --- a dropped connection, or a busy server, while a file is looked up ---------------------

def test_a_busy_server_while_a_file_is_looked_up_is_retried(hub):
    hub.answers["look"] = [429]
    d, notes = _run()
    assert d.status == "done", d.error
    assert len(notes) == 1 and "429 Client Error: Too Many Requests" in notes[0]
    assert ms.is_installed(TINY)


@pytest.mark.parametrize("answer, said", [("drop", "Connection aborted"), (503, "503 Server Error")])
def test_a_lost_connection_while_a_file_is_looked_up_can_be_retried(hub, monkeypatch, answer, said):
    """huggingface_hub's own error for both names a missing file; the reason is the one behind it."""
    from huggingface_hub.utils import _http
    monkeypatch.setattr(_http, "time", types.SimpleNamespace(sleep=lambda s: None))   # its own retries take 23 s
    hub.answers["look"] = answer
    with pytest.raises(Exception) as e:
        fetch.fetch_hf("acme/tiny", ["config.json"])
    assert type(e.value).__name__ == "LocalEntryNotFoundError"
    code, reason = fetch.why(e.value)
    assert code == fetch.RETRY and said in reason and "check your connection" not in reason


def test_a_file_that_isnt_there_ends_the_download_at_once(hub):
    hub.answers["look"] = (404, {"X-Error-Code": "EntryNotFound", "X-Repo-Commit": COMMIT})
    d, notes = _run()
    assert d.status == "error" and "404 Client Error" in d.error and "Entry Not Found" in d.error
    assert not notes and hub.seen.count("look") == 1


# --- the first request: the model's size and file list -------------------------------------

@pytest.mark.parametrize("answer, said", [
    (429, "429 Client Error"), (503, "503 Server Error"), ("drop", "Connection aborted")])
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


def test_the_first_request_gives_up_after_the_same_tries_as_the_download(monkeypatch):
    asked = []

    def offline(e):
        asked.append(1)
        raise urllib.error.URLError(OSError(11001, "getaddrinfo failed"))

    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", offline)
    waits = []
    mgr, d = ms.DownloadManager(), ms.Download("x")
    monkeypatch.setattr(d._cancel, "wait", lambda s: bool(waits.append(s)))
    mgr._run(TINY, d)
    assert (d.status, d.error) == ("error", "couldn't reach the download server: "
                                            "<urlopen error [Errno 11001] getaddrinfo failed>")
    assert len(asked) == ms.MAX_STALLS == 4 and waits == [2, 4, 6]


def test_a_run_shows_why_the_first_request_is_retried_and_cancel_ends_the_wait(monkeypatch):
    def busy(e):
        raise requests.ConnectionError("no answer from https://hub.example/api?sig=KEY (timed out)")

    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", busy)
    mgr = ms.DownloadManager()
    monkeypatch.setattr(ms, "downloads", mgr)

    class Canceled(Exception):
        pass

    def progress(msg):
        if "retrying" in msg:
            assert msg == ("Downloading Stand-in · connecting… · couldn't reach the download server: no answer from "
                           "https://hub.example/api?… (timed out), retrying (attempt 2)")
            raise Canceled

    start = time.time()
    with ms.reporting(progress), pytest.raises(Canceled):
        ms.ensure(TINY)
    d = mgr.downloads[TINY.id]
    while d.active and time.time() < start + 5:
        time.sleep(0.02)
    assert d.status == "canceled" and time.time() - start < 2           # the wait alone is 2 s


def test_a_cancel_during_the_first_request_isnt_shown_as_its_failure(monkeypatch):
    def refused(e):
        mgr.cancel(TINY.id)
        raise urllib.error.HTTPError("https://cdn.example/m.pt", 404, "Not Found", {}, None)

    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", refused)
    mgr = ms.DownloadManager()
    d = mgr.start(TINY)
    end = time.time() + 5
    while d.active and time.time() < end:
        time.sleep(0.02)
    assert (d.status, d.error) == ("canceled", "")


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


@pytest.mark.parametrize("e", [TINY, ONE_FILE], ids=lambda e: e.kind)
def test_a_file_its_storage_refuses_ends_after_one_more_try_at_a_new_address(hub, e):
    hub.answers["blob"] = 403
    d, notes = _run(e)
    assert hub.signed == 2
    assert d.status == "error" and len(notes) == 1
    assert d.error.startswith("the download server refused access: 403 Forbidden")
    assert "/blob?…" in d.error and "KEY" not in d.error + notes[0]


def test_an_address_that_expired_part_way_doesnt_end_the_download(hub):
    hub.stalls = True
    d, notes = _run(ONE_FILE)
    assert d.status == "done", d.error
    assert len(notes) == 1 and "refused access" in notes[0]
    # A new address, from the kept part on: all that came. huggingface_hub's own blocks of 10 MB kept nothing of
    # less than that, so a line too slow for 10 MB before the app's 90 s without data never got further.
    assert hub.signed == 2 and hub.resumed_from == 3 * MB


@pytest.fixture
def refusing_proxy():
    class Handler(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            self.send_error(403, "Blocked")

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"https": f"http://127.0.0.1:{server.server_port}"}
    server.shutdown()


def _raised(do) -> BaseException:
    with pytest.raises(BaseException) as e:
        do()
    return e.value


def test_a_proxy_that_refuses_is_not_asked_again(refusing_proxy):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(refusing_proxy))
    for ask in (lambda: opener.open("https://hub.invalid/m.pt", timeout=5),
                lambda: requests.get("https://hub.invalid/m.pt", proxies=refusing_proxy, timeout=5)):
        code, reason = fetch.why(_raised(ask))
        assert code == fetch.NO_RETRY and "Tunnel connection failed: 403" in reason


def test_a_blocked_folder_ends_the_download_but_a_blocked_connection_is_retried(tmp_path):
    code, reason = fetch.why(_raised(lambda: open(tmp_path, "wb")))
    assert code == fetch.NO_RETRY and reason.startswith("PermissionError: ")
    blocked = PermissionError(13, "An attempt was made to access a socket in a way forbidden", None, 10013)
    assert fetch.why(urllib.error.URLError(blocked))[0] == fetch.RETRY


@pytest.mark.parametrize("exc", [
    requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead(5 bytes read, 9 more expected)"),
    requests.exceptions.ProxyError("Max retries exceeded"), requests.exceptions.ReadTimeout("Read timed out."),
    urllib.error.URLError(OSError(11001, "getaddrinfo failed")), TimeoutError("timed out"), ConnectionResetError(10054, "reset")])
def test_a_lost_connection_says_so_first(exc):
    code, reason = fetch.why(exc)
    assert code == fetch.RETRY and reason.startswith("lost the connection to the download server: ")
    assert type(exc).__name__ in reason


@pytest.fixture
def untrusted(tmp_path):
    """A server whose certificate nobody vouches for; its address is in `at`."""
    import datetime
    import ipaddress
    import ssl
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "stand-in")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False).sign(key, hashes.SHA256()))
    pem = tmp_path / "server.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)

    class Server(ThreadingHTTPServer):
        def get_request(self):
            sock, at = super().get_request()
            return context.wrap_socket(sock, server_side=True), at

        def handle_error(self, *a):
            pass
    server = Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.at = f"https://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()


CERTIFICATE = "the download server's certificate couldn't be checked: "


def test_a_certificate_that_cant_be_checked_is_not_retried(untrusted, monkeypatch):
    from huggingface_hub import HfApi, hf_hub_download
    monkeypatch.setattr(time, "sleep", lambda s: None)      # huggingface_hub looks a file up again 5 times, waiting in between
    asked = [lambda: urllib.request.urlopen(untrusted.at + "/a.pt?Signature=KEY", timeout=10),
             lambda: requests.get(untrusted.at + "/a.pt?Signature=KEY", timeout=10),
             lambda: HfApi(endpoint=untrusted.at).model_info("acme/tiny"),
             lambda: hf_hub_download("acme/tiny", "config.json", endpoint=untrusted.at)]
    for ask in asked:
        code, reason = fetch.why(_raised(ask))
        assert code == fetch.NO_RETRY and reason.startswith(CERTIFICATE) and "lost the connection" not in reason
        assert "CERTIFICATE_VERIFY_FAILED" in reason and "self-signed certificate" in reason and "KEY" not in reason


@pytest.mark.parametrize("step", ["the first request", "the files"])
def test_a_download_ends_at_once_at_a_certificate_that_cant_be_checked(untrusted, tmp_path, monkeypatch, step):
    monkeypatch.setattr("torch.hub.get_dir", lambda: str(tmp_path))
    e = ms.ModelEntry("align:standin", "align", "Stand-in", 1, url=untrusted.at + "/a.pt")
    if step == "the files":
        spec = {"kind": "url", "url": e.url, "dest": str(e.dest), "size": 1}
        monkeypatch.setattr(ms, "_plan", lambda e: (spec, lambda: 0, 1))
    d, notes = _run(e)
    assert d.status == "error" and notes == [] and d.error.startswith(CERTIFICATE) and "self-signed" in d.error


def test_other_ssl_faults_are_still_a_lost_connection():
    import ssl
    for exc in (urllib.error.URLError(ssl.SSLEOFError(8, "EOF occurred in violation of protocol")),
                requests.exceptions.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number")):
        code, reason = fetch.why(exc)
        assert code == fetch.RETRY and reason.startswith("lost the connection to the download server: ")


def test_a_full_disk_in_phonons_own_download_ends_it_with_the_reason(monkeypatch, capsys):
    """Its package prints several lines and ends the process: the disk is only in the error behind that."""
    cli = pytest.importorskip("fermion.cli")
    import huggingface_hub

    def full(**k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", full)
    ended = _raised(lambda: cli._snapshot("downloading the model", repo_id="acme/tiny"))
    assert isinstance(ended, SystemExit)
    assert fetch.why(ended) == (fetch.NO_RETRY, "not enough disk space: No space left on device")


PHONON = ms.get("speech:phonon-2.5")


def test_too_little_room_for_phonon_is_not_retried_and_says_how_much(tmp_path, monkeypatch):
    """The real package in the real fetch process, with stand-ins for the metadata and the free space:
    it prints its message over several lines, the last a hint about a setting, and ends the process."""
    pytest.importorskip("fermion.cli")
    code = ("import collections, pathlib, runpy, shutil, sys; import fermion.cli as cli\n"
            f"cli._snapshot = lambda during, **k: pathlib.Path({str(tmp_path)!r})\n"
            "shutil.disk_usage = lambda p: collections.namedtuple('U', 'total used free')(0, 0, 200_000_000)\n"
            "sys.argv = ['fetch', sys.argv[1]]; runpy.run_module('app.fetch', run_name='__main__')")
    spec = {"kind": "phonon", "cache": str(tmp_path), "profile": PHONON.info["profile"]}
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)           # the disk filled up after the app looked
    monkeypatch.setattr(ms, "_plan", lambda e: (spec, lambda: 0, 1))
    start = subprocess.Popen
    monkeypatch.setattr(ms.subprocess, "Popen",
                        lambda args, **k: start([sys.executable, "-c", code, args[-1]], **k))
    d, notes = _run(PHONON)
    assert (d.status, notes) == ("error", [])
    assert d.error == ("not enough disk space: needs ~0.33 GB (0.16 GB download + 0.18 GB unpacked model) "
                       "and some to spare, 0.20 GB free")


def test_a_disk_that_fills_while_phonon_unpacks_is_not_retried(tmp_path, monkeypatch):
    ff = pytest.importorskip("fermion._speech.fetch")
    from fermion._speech import _fsq

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_fsq, "unpack", full)
    ended = _raised(lambda: ff.unpack_any(tmp_path / "phonon-2.5.fsq", tmp_path / "out"))
    assert fetch.why(ended) == (fetch.NO_RETRY, "not enough disk space: No space left on device")


def test_phonon_isnt_started_without_room_for_its_unpacking(monkeypatch):
    """The package asks for the whole download, the unpacked model and some to spare, also when part is there."""
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: 156_000_000, 156_181_652))
    monkeypatch.setattr(ms.subprocess, "Popen", lambda *a, **k: pytest.fail("the download was started"))
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 300_000_000)
    d, notes = _run(PHONON)
    assert (d.status, d.error, notes) == ("error", "not enough disk space: needs 401 MB (the download, the unpacked "
                                          "model and some to spare), 300 MB free", [])


def test_hugging_face_switched_off_is_not_retried(hub, monkeypatch):
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    reset_sessions()                                                   # it reads the switch when it starts one
    try:
        code, reason = fetch.why(_raised(lambda: ms._plan(TINY)))
    finally:
        reset_sessions()
    assert code == fetch.NO_RETRY and "HF_HUB_OFFLINE" in reason and not hub.seen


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
        monkeypatch.setattr(ms, "new_file", gone)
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


# --- what a failed download leaves in the server log ----------------------------------------

@pytest.fixture
def logged(tmp_path):
    """The downloads' entries in the log files, as they are on disk."""
    serverlog.start(tmp_path / "logs")
    yield lambda: [(e["level"], e["message"]) for e in serverlog.read(folder=tmp_path / "logs")["entries"]
                   if e["source"] == "download"]
    serverlog.stop()


def test_a_failed_download_is_one_error_in_the_log_with_the_pages_reason(hub, logged, monkeypatch):
    def failed(d):
        assert d.status == "error" and d.error and "KEY" not in d.error
        return "error", f"{TINY.id} failed: {d.error}"
    hub.answers["info"] = 404                                         # at the first request
    want = [failed(_run()[0])]
    assert logged() == want
    hub.answers = {"blob": 403}                                       # by the storage, at a signed address
    want.append(failed(_run()[0]))
    assert "blob?…" in want[-1][1]
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 1)               # no room
    want.append(failed(_run()[0]))
    assert "not enough disk space" in want[-1][1] and logged() == want
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)
    hub.answers = {}
    d, _ = _run()                                                     # one that goes well adds nothing
    assert d.status == "done" and logged() == want


def test_an_error_of_the_apps_own_is_in_the_log_once(logged, monkeypatch):
    def gone(*a, **k):
        raise FileNotFoundError(3, "The system cannot find the path specified", r"X:\work")
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: 0, 1))
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "new_file", gone)
    d, _ = _run()
    assert d.status == "error" and [level for level, _ in logged()] == ["error"]


@pytest.mark.parametrize("when", ["while it waits to retry", "as it fails for good"])
def test_a_canceled_download_is_not_a_failure_in_the_log(logged, monkeypatch, when):
    """Also one canceled while the request whose failure would end it is still out."""
    mgr = ms.DownloadManager()
    for_good = when == "as it fails for good"

    def ask(e):
        if for_good:
            mgr.cancel(e.id)
        raise urllib.error.HTTPError("http://x/a.bin?sig=KEY", 404 if for_good else 503, "no", {}, None)
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", ask)
    d, end = mgr.start(TINY), time.time() + 10
    while d.active and time.time() < end:
        if d.status == "retrying":
            mgr.cancel(TINY.id)
        time.sleep(0.02)
    assert (d.status, d.error, logged()) == ("canceled", "", [])


def _helper(monkeypatch, code, measure=lambda: 0):
    """A download whose helper process runs `code`."""
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, measure, 1))
    start = subprocess.Popen
    monkeypatch.setattr(ms.subprocess, "Popen", lambda args, **k: start([sys.executable, "-c", code], **k))


def test_a_helper_that_dies_without_a_word_is_retried(monkeypatch):
    monkeypatch.setattr(ms, "MAX_STALLS", 2)
    _helper(monkeypatch, "import os; os._exit(3)")
    d, notes = _run()
    assert (d.status, d.error) == ("error", "the download stopped making progress")
    assert notes == ["no data for 90 s, retrying (attempt 2)"]


def test_a_file_renamed_while_its_size_is_looked_at_doesnt_end_the_download(monkeypatch):
    """The helper renames the finished file (or deletes Phonon's archive) while the app measures once a second."""
    def measure(calls=[]):
        calls.append(1)
        if len(calls) == 3:
            raise FileNotFoundError(2, "gone")
        return 0

    _helper(monkeypatch, "import time; time.sleep(2.5)", measure)
    monkeypatch.setattr(ms, "is_installed", lambda e, calls=[]: bool(calls) or calls.append(1))   # not at first
    d, _ = _run(timeout=15)
    assert (d.status, d.error) == ("done", "")


def test_an_error_while_the_helper_runs_ends_both(monkeypatch):
    """Left running, it would write the same file as the next download."""
    def measure(calls=[]):
        calls.append(1)
        if len(calls) > 2:
            raise RuntimeError("gone")
        return 0

    _helper(monkeypatch, "import time; time.sleep(60)", measure)
    d, _ = _run(timeout=15)
    assert (d.status, d.error) == ("error", "the download stopped on an error: RuntimeError: gone")
    assert d._proc.poll() is not None


def test_a_download_canceled_as_the_app_has_an_error_is_canceled(monkeypatch, logged):
    """Cancel pressed at the moment the app itself has an error: canceled, not failed, and nothing in the log."""
    got = []

    def measure(calls=[]):
        calls.append(1)
        if len(calls) > 2:
            got[0].cancel(TINY.id)
            raise RuntimeError("gone")
        return 0

    _helper(monkeypatch, "import time; time.sleep(60)", measure)
    got.append(ms.DownloadManager())
    d = got[0].start(TINY)
    end = time.time() + 15
    while d.active and time.time() < end:
        time.sleep(0.02)
    assert (d.status, d.error) == ("canceled", "")
    assert d._proc.poll() is not None
    assert logged() == []


def test_the_speed_on_a_slow_line_is_steady(monkeypatch):
    """A slow line brings a whole block now and then: the speed is the average over SPEED_SECONDS, not the
    last second's, so it doesn't jump between nothing and the block's size."""
    monkeypatch.setattr(ms, "SPEED_SECONDS", 2)
    got, speeds = [], []

    def measure(calls=[]):
        calls.append(1)
        if got and len(calls) > 4:
            speeds.append(got[0].speed)
        return len(calls) // 2 * MB                     # one block every second look, about 0.5 MB/s

    _helper(monkeypatch, "import time; time.sleep(60)", measure)
    m = ms.DownloadManager()
    got.append(d := m.start(TINY))
    end = time.time() + 15
    while len(speeds) < 4 and time.time() < end:
        time.sleep(0.05)
    m.cancel(TINY.id)
    while d.active:
        time.sleep(0.02)
    assert len(speeds) >= 4 and all(0.3 * MB < s < 0.7 * MB for s in speeds), [s / MB for s in speeds]
