"""Model downloads — cancel, resume, and run integration against a slow local server (no internet)."""

import json
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
import torch.hub
from huggingface_hub.utils import hf_raise_for_status

from app import fetch, modelstore as ms
from app.jobs import JobRegistry, JobStatus

PAYLOAD = bytes(range(256)) * 8192          # 2 MB


class _SlowRanged(BaseHTTPRequestHandler):
    """Serves PAYLOAD in 64 KB steps (~0.65 MB/s), honoring `Range: bytes=N-` like the real servers."""

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()

    def do_GET(self):
        start = int(self.headers["Range"].split("=")[1].rstrip("-")) if self.headers.get("Range") else 0
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(PAYLOAD) - start))
        self.end_headers()
        try:
            for i in range(start, len(PAYLOAD), 65536):
                self.wfile.write(PAYLOAD[i:i + 65536])
                time.sleep(0.1)    # ~3 s per download: well over the 1 s progress tick, so tests can act mid-download
        except (ConnectionError, OSError):
            pass

    def log_message(self, *a):
        pass


@pytest.fixture
def entry(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowRanged)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))      # where URL models land
    yield ms.ModelEntry("align:test", "align", "Test word timing", 2,
                        url=f"http://127.0.0.1:{server.server_port}/model.pt")
    server.shutdown()


def _wait(pred, timeout=20):
    end = time.time() + timeout
    while not pred() and time.time() < end:
        time.sleep(0.05)
    assert pred()


def test_torchaudio_files_match_the_bundles():
    import torchaudio
    from whisperx.alignment import DEFAULT_ALIGN_MODELS_TORCH
    for lang, bundle in DEFAULT_ALIGN_MODELS_TORCH.items():
        assert ms._TORCHAUDIO_FILES[lang] == getattr(torchaudio.pipelines, bundle)._path


def test_cancel_keeps_partial_and_restart_resumes(entry):
    mgr = ms.DownloadManager()
    d = mgr.start(entry)
    _wait(lambda: d.done > 300_000)
    assert mgr.cancel(entry.id)
    _wait(lambda: d.status == "canceled")
    part = entry.dest.with_name(entry.dest.name + ".part")
    kept = part.stat().st_size
    assert 0 < kept < len(PAYLOAD) and not ms.is_installed(entry)
    assert ms.has_partial(entry)                          # what the Models tab offers Resume / Remove on

    d2 = mgr.start(entry)
    _wait(lambda: d2.done > 0)
    assert d2.done >= kept                                # picked up the partial, didn't restart
    _wait(lambda: d2.status == "done")
    assert entry.dest.read_bytes() == PAYLOAD and not part.exists()
    assert not ms.has_partial(entry)


def test_ensure_reports_progress_and_cancel_stops_the_download(entry, monkeypatch):
    mgr = ms.DownloadManager()
    monkeypatch.setattr(ms, "downloads", mgr)
    seen = []

    def report(msg):                                      # a run's progress line; cancel on the 3rd call
        seen.append(msg)
        if len(seen) == 3:
            raise KeyboardInterrupt("run canceled")

    with ms.reporting(report), pytest.raises(KeyboardInterrupt):
        ms.ensure(entry)
    assert seen[0].startswith("Downloading Test word timing")
    _wait(lambda: mgr.downloads[entry.id].status == "canceled")

    after = []
    with ms.reporting(after.append):                      # next run: resumes and completes
        ms.ensure(entry)
    assert ms.is_installed(entry) and entry.dest.read_bytes() == PAYLOAD
    assert after[-1] == "Downloaded Test word timing · loading it"   # not stuck at the last 99% tick


class _HangsOnce(_SlowRanged):
    """First request sends 512 KB then goes silent (a dropped connection that never closes)."""
    hung = False

    def do_GET(self):
        if type(self).hung:
            return super().do_GET()
        type(self).hung = True
        self.send_response(200)
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD[:524288])
        self.wfile.flush()
        time.sleep(30)


def test_stalled_connection_is_restarted_and_resumed(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HangsOnce)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    _HangsOnce.hung = False
    default = ms.STALL_SECONDS
    # A short stall window only while the connection hangs: the window counts from each fetch
    # process's start, and on a busy machine starting one takes longer than 2 s by itself.
    e = ms.ModelEntry("align:stall", "align", "Stall test", 2, url=f"http://127.0.0.1:{server.server_port}/m.pt")
    d = ms.DownloadManager().start(e)
    _wait(lambda: _HangsOnce.hung)                        # the fetch is connected, the server gone silent
    monkeypatch.setattr(ms, "STALL_SECONDS", 2)
    _wait(lambda: d.status == "retrying" and d.note.startswith("no data for 2 s"), timeout=15)
    monkeypatch.setattr(ms, "STALL_SECONDS", default)     # the resumed fetch may start slowly
    _wait(lambda: d.status == "done", timeout=30)
    assert e.dest.read_bytes() == PAYLOAD
    server.shutdown()


def test_downloads_queue_and_a_run_skips_the_queue(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SlowRanged)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    monkeypatch.setattr(ms, "MAX_PARALLEL", 1)
    url = f"http://127.0.0.1:{server.server_port}/"
    a, b, c = (ms.ModelEntry(f"align:{n}", "align", n, 2, url=url + f"{n}.pt") for n in "abc")
    mgr = ms.DownloadManager()
    da, db = mgr.start(a), mgr.start(b)
    _wait(lambda: da.status == "downloading")
    assert db.status == "queued" and db.active and db.describe() == "queued"
    dc = mgr.start(c, skip_queue=True)                    # a run needs this one now: starts beside a
    _wait(lambda: dc.status != "queued", timeout=2)
    assert da.status == "downloading" and db.status == "queued"
    _wait(lambda: all(d.status == "done" for d in (da, db, dc)), timeout=30)
    server.shutdown()


class _NotFound(_SlowRanged):
    def do_GET(self):
        self.send_error(404)


def test_permanent_error_fails_at_once_with_the_real_reason(tmp_path, monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NotFound)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    e = ms.ModelEntry("align:gone", "align", "Gone", 2, url=f"http://127.0.0.1:{server.server_port}/m.pt")
    d = ms.DownloadManager().start(e)
    _wait(lambda: d.status == "error", timeout=15)        # no minutes of "retrying"
    assert "404" in d.error
    server.shutdown()


def test_not_enough_disk_space_fails_before_downloading(entry, monkeypatch):
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 1000)
    d = ms.DownloadManager().start(entry)
    _wait(lambda: d.status == "error")
    assert d.error.startswith("not enough disk space") and d.done == 0


def test_already_on_disk_is_not_downloaded_again(entry):
    entry.dest.parent.mkdir(parents=True, exist_ok=True)
    entry.dest.write_bytes(b"x")
    d = ms.DownloadManager().start(entry)
    _wait(lambda: d.status == "done")
    assert entry.dest.read_bytes() == b"x"


def test_fetch_quits_when_the_server_goes_away(tmp_path):
    """A fetch left running after the server stops would fight a restarted server's download."""
    import json, subprocess, sys
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HangsOnce)   # never finishes on its own
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _HangsOnce.hung = False
    spec = {"kind": "url", "url": f"http://127.0.0.1:{server.server_port}/m.pt", "dest": str(tmp_path / "m.pt")}
    proc = subprocess.Popen([sys.executable, "-m", "app.fetch", json.dumps(spec)], cwd=str(ms.BACKEND_DIR),
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    assert proc.poll() is None                     # still downloading while the server is there
    proc.stdin.close()                             # the server process ends
    assert proc.wait(timeout=10) == 1
    server.shutdown()


class _CutsShort(_SlowRanged):
    """The first `cuts` GETs state the full remaining length, send 512 KB of it and close the
    connection (what download.pytorch.org did at 229 of 378 MB); later GETs serve the rest."""
    cuts = 0
    seen: list = []

    def do_GET(self):
        start = int(self.headers["Range"].split("=")[1].rstrip("-")) if self.headers.get("Range") else 0
        type(self).seen.append(start)
        if len(type(self).seen) > type(self).cuts:
            return super().do_GET()
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(PAYLOAD) - start))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}")
        self.end_headers()
        self.wfile.write(PAYLOAD[start:start + 524288])
        self.wfile.flush()
        self.close_connection = True


def _serve(handler, cuts):
    handler.cuts, handler.seen = cuts, []
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_fetch_cut_short_keeps_the_part_and_resumes(tmp_path):
    """A response that ends before its stated length is not a finished file: the .part stays
    (not renamed to the model's name), and the next fetch asks for the rest and completes."""
    from app import fetch
    server = _serve(_CutsShort, cuts=2)                   # the first download and its first resume
    url, dest = f"http://127.0.0.1:{server.server_port}/m.pt", tmp_path / "m.pt"
    part = tmp_path / "m.pt.part"
    with pytest.raises(ConnectionError):
        fetch.fetch_url(url, str(dest))                   # 200, cut at 512 KB
    assert not dest.exists() and part.stat().st_size == 524288
    with pytest.raises(ConnectionError):
        fetch.fetch_url(url, str(dest))                   # 206 resume, cut again
    assert not dest.exists() and part.stat().st_size == 2 * 524288
    fetch.fetch_url(url, str(dest))
    assert _CutsShort.seen == [0, 524288, 2 * 524288]
    assert dest.read_bytes() == PAYLOAD and not part.exists()
    server.shutdown()


def test_fetch_without_a_stated_size_keeps_todays_behaviour(tmp_path):
    """No Content-Length and no size from HEAD: nothing to compare with, so whatever came is kept."""
    from app import fetch

    class _NoLength(_SlowRanged):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(PAYLOAD[:1000])
            self.close_connection = True

    server = _serve(_NoLength, cuts=0)
    dest = tmp_path / "m.pt"
    fetch.fetch_url(f"http://127.0.0.1:{server.server_port}/m.pt", str(dest))
    assert dest.read_bytes() == PAYLOAD[:1000]
    server.shutdown()


def test_fetch_checks_the_head_size_when_the_response_has_none(tmp_path):
    from app import fetch

    class _NoLength(_SlowRanged):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(PAYLOAD[:1000])
            self.close_connection = True

    server = _serve(_NoLength, cuts=0)
    dest = tmp_path / "m.pt"
    with pytest.raises(ConnectionError):
        fetch.fetch_url(f"http://127.0.0.1:{server.server_port}/m.pt", str(dest), size=len(PAYLOAD))
    assert not dest.exists()
    server.shutdown()


def test_download_cut_short_is_retried_and_resumed_not_marked_done(tmp_path, monkeypatch):
    """The Models page went from 60% to "(downloaded)" on a cut-short file. Now it says retrying,
    resumes from the kept part, and is done only with the whole file."""
    server = _serve(_CutsShort, cuts=1)
    monkeypatch.setattr(torch.hub, "get_dir", lambda: str(tmp_path))
    e = ms.ModelEntry("align:short", "align", "Short test", 2, url=f"http://127.0.0.1:{server.server_port}/m.pt")
    d = ms.DownloadManager().start(e)
    notes = []
    end = time.time() + 30
    while d.active and time.time() < end:
        if d.status == "retrying" and d.note not in notes:
            notes.append(d.note)
        time.sleep(0.02)
    assert d.status == "done", d.error
    assert notes and notes[0].startswith("error: lost the connection to the download server: ConnectionError") and notes[0].endswith("retrying (attempt 2)")
    assert _CutsShort.seen == [0, 524288]                 # resumed from the kept part, not from 0
    assert e.dest.read_bytes() == PAYLOAD
    server.shutdown()


# --- a failed download's texts: no address with its access key ------------------------------

KEY = "SECRET-KEY-123"


def test_an_unreachable_download_server_is_named_without_the_access_key(monkeypatch):
    def no_server(e):
        raise _answer(_requests, 403, "Forbidden", f"https://cdn.example/model.bin?sig={KEY}")

    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_plan", no_server)
    d = ms.DownloadManager().start(ms.get("whisper:tiny"))
    _wait(lambda: d.status == "error")
    assert d.to_dict()["error"] == ("couldn't reach the download server: "
                                    "403 Client Error: Forbidden for url: https://cdn.example/model.bin?…")


def test_a_failing_download_and_the_run_waiting_on_it_name_its_address_without_the_access_key(monkeypatch):
    # a long key: cut to 120 characters before the key goes, the reason would lose "(timed out)"
    said = f"OSError: no answer from https://cdn.example/model.bin?sig={KEY * 10} (timed out)"
    cut = "OSError: no answer from https://cdn.example/model.bin?… (timed out)"
    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: 0, 1))
    monkeypatch.setattr(ms, "MAX_STALLS", 2)                   # one retry, then it gives up
    start = subprocess.Popen                                   # as the app starts it, but failing with `said`
    monkeypatch.setattr(ms.subprocess, "Popen", lambda args, **k: start(
        [sys.executable, "-c", f"raise SystemExit({said!r})"], **k))
    mgr = ms.DownloadManager()
    monkeypatch.setattr(ms, "downloads", mgr)
    e = ms.get("whisper:tiny")
    jobs = JobRegistry()
    job = jobs.create()
    jobs.run(job, lambda progress: ms.ensure(e))               # a run that needs the model

    _wait(lambda: e.id in mgr.downloads and mgr.downloads[e.id].status == "retrying")
    d = mgr.downloads[e.id]
    retrying = f"0% of 0 MB · error: {cut}, retrying (attempt 2)"
    assert d.to_dict()["text"] == retrying
    _wait(lambda: job.message == f"Downloading {e.name} · {retrying}")
    _wait(lambda: job.status is JobStatus.ERROR)
    assert d.to_dict()["error"] == cut
    assert job.error == f"Download of {e.name} error: {cut}"


# --- which errors no retry can fix, and what a reader sees while a download fails -----------


def _failing(monkeypatch, exc):
    """A download whose fetch process `exc` ends at once: no process is started, nothing fetched."""
    code, reason = fetch.why(exc)

    class _Fails:
        returncode = code

        def __init__(self, args, stderr, **k):
            stderr.write(reason.encode("utf-8"))

        def poll(self):
            return code

    monkeypatch.setattr(ms, "is_installed", lambda e: False)
    monkeypatch.setattr(ms, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: 0, 1))
    monkeypatch.setattr(ms.subprocess, "Popen", _Fails)


def _after_one_failure(monkeypatch, exc) -> str:
    _failing(monkeypatch, exc)
    mgr = ms.DownloadManager()
    d = mgr.start(ms.get("whisper:tiny"))
    _wait(lambda: d.status in ("retrying", "error"))
    status = d.status
    mgr.cancel(d.id)
    return status


def _answer(check, status, reason, url="https://huggingface.co/acme/tiny/resolve/main/model.bin", **headers):
    """The error `check` (requests' own or huggingface_hub's) raises for a server's answer."""
    r = requests.Response()
    r.status_code, r.reason, r.url, r._content = status, reason, url, b""
    r.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    r.request = requests.Request("GET", url).prepare()
    with pytest.raises(requests.HTTPError) as e:
        check(r)
    return e.value


_requests = requests.Response.raise_for_status


def _urllib(status, reason):
    return urllib.error.HTTPError("https://cdn.example/m.pt", status, reason, {}, None)


@pytest.mark.parametrize("make", [
    lambda: _urllib(404, "Not Found"),
    lambda: _urllib(404, "File missing"),
    lambda: _urllib(403, "Forbidden"),
    lambda: _urllib(401, "Unauthorized"),
    lambda: urllib.error.URLError(OSError("Tunnel connection failed: 403 Blocked")),       # a proxy's answer
    lambda: _answer(_requests, 401, "Unauthorized"),
    lambda: _answer(_requests, 403, "Forbidden"),
    lambda: _answer(_requests, 404, ""),
    lambda: _answer(hf_raise_for_status, 404, ""),
    lambda: _answer(hf_raise_for_status, 404, "Not Found", X_Error_Code="EntryNotFound"),
    lambda: _answer(hf_raise_for_status, 404, "Not Found", X_Error_Code="RevisionNotFound"),
    lambda: OSError(28, "No space left on device"),
    lambda: PermissionError(13, "Permission denied", "model.bin"),
    lambda: OSError(None, "Access is denied", "model.bin", 5),                               # as Windows gives it
])
def test_an_error_no_retry_can_fix_fails_at_once(monkeypatch, make):
    assert _after_one_failure(monkeypatch, make()) == "error"


@pytest.mark.parametrize("make", [
    # in an address: its port, folder, file name or key, with and without its host; a request id
    lambda: _answer(_requests, 503, "Service Unavailable", "https://cdn.example:4040/404/model-401.bin?sig=a403b"),
    lambda: _answer(hf_raise_for_status, 500, "Internal Server Error",
                    "https://cdn.example/EntryNotFound/GatedRepo.bin", x_request_id="1-404-403"),
    lambda: requests.ConnectionError(
        "HTTPSConnectionPool(host='cdn.example', port=404): Max retries exceeded with url: "
        "/RepositoryNotFound/model.bin?sig=PermissionError401 (Caused by NewConnectionError("
        "'Failed to establish a new connection: [WinError 10060]'))"),
    # in a size or a file name
    lambda: requests.exceptions.ChunkedEncodingError("IncompleteRead(14040404 bytes read, 403 more expected)"),
    lambda: OSError("Consistency check failed: file should be of size 4040 but has size 401 (model-404.bin)."),
])
def test_the_same_digits_or_words_elsewhere_are_retried(monkeypatch, make):
    assert _after_one_failure(monkeypatch, make()) == "retrying"


def _every_state(monkeypatch) -> list:
    """What readers can get at any moment: the download as it stands after each single write to it."""
    seen = []

    class _Watched(ms.Download):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if hasattr(self, "_cancel"):                   # its last field: it is complete
                seen.append(self.to_dict())

    monkeypatch.setattr(ms, "Download", _Watched)
    return seen


@pytest.mark.parametrize("cause", ["server", "disk", "fetch"])
def test_a_download_never_reads_error_without_its_reason(monkeypatch, cause):
    _failing(monkeypatch, _urllib(404, "Not Found"))
    if cause == "server":
        monkeypatch.setattr(ms, "MAX_STALLS", 1)                   # no retries
        def no_server(e):
            raise OSError("timed out")
        monkeypatch.setattr(ms, "_plan", no_server)
    if cause == "disk":
        monkeypatch.setattr(ms, "_free_bytes", lambda p: 0)
    seen = _every_state(monkeypatch)
    d = ms.DownloadManager().start(ms.get("whisper:tiny"))
    _wait(lambda: d.status == "error" and d.error)
    failed = [s["error"] for s in seen if s["status"] == "error"]
    assert failed and all(failed)


def test_a_download_never_reads_retrying_without_why(monkeypatch):
    """Also at the moment data comes in again, when the old reason stops applying."""
    _failing(monkeypatch, OSError("timed out"))
    got, starts = [0], []
    monkeypatch.setattr(ms, "_plan", lambda e: ({}, lambda: got[0], 100))

    class _SecondGoesOn(ms.subprocess.Popen):
        def __init__(self, args, **k):
            super().__init__(args, **k)
            starts.append(1)

        def poll(self):
            if len(starts) < 2:
                return 1
            got[0] += 10
            return None

        def kill(self):
            pass

        wait = kill

    monkeypatch.setattr(ms.subprocess, "Popen", _SecondGoesOn)
    seen = _every_state(monkeypatch)
    mgr = ms.DownloadManager()
    d = mgr.start(ms.get("whisper:tiny"))
    _wait(lambda: d.status == "downloading")
    mgr.cancel(d.id)
    _wait(lambda: d.status == "canceled")
    retrying = [s["text"] for s in seen if s["status"] == "retrying"]
    assert retrying and all(t.endswith("error: OSError: timed out, retrying (attempt 2)") for t in retrying)


def test_settings_saved_at_the_same_moment_are_all_kept():
    """Each save read the settings, changed its own and wrote them all back: of two at once, one was lost.
    What reads them meanwhile finds the settings before or after a save, never an empty file."""
    ms.set_pt_default("pt-PT")
    saves = [lambda k: ms.set_my_languages(["en", f"x{k}"]), lambda k: ms.set_filler_words("en", [f"um{k}"]),
             lambda k: ms.set_filler_words("de", [f"äh{k}"]), lambda k: ms.set_bench_recording({"path": f"{k}.wav", "track": 0}),
             lambda k: ms.forget_working_folder_before(f"D:/{k}")]
    seen, ended = [], threading.Event()

    def read():
        while not ended.is_set():
            seen.append(ms.pt_default())

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for k in range(20):
            together = threading.Barrier(len(saves))
            threads = [threading.Thread(target=lambda s=s: (together.wait(), s(k))) for s in saves]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            assert ms.my_languages() == ["en", f"x{k}"] and ms.bench_recording()["path"] == f"{k}.wav"
            assert ms.filler_words() == {"en": [f"um{k}"], "de": [f"äh{k}"]}
    finally:
        ended.set()
        reader.join()
    assert set(seen) == {"pt-PT"}


def test_a_settings_file_that_cant_be_opened_is_not_replaced_by_empty_settings(monkeypatch):
    ms.set_my_languages(["en"])
    monkeypatch.setattr(ms, "read_whole", lambda path: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    with pytest.raises(PermissionError):
        ms.set_remove_fillers(True)
    assert json.loads(ms.SETTINGS_FILE.read_text("utf-8")) == {"my_languages": ["en"]}
