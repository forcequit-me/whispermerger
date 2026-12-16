"""What follows the "?" of a web address never reaches the server's console, which backend/tmp/server.log
keeps, or the log files: what is typed in the Log tab's Search (in the address of the page's request) and a
model download's access key. A request's line keeps its method, path and status."""

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app import modelstore, serverlog
from tests.test_console_text import _console

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
SEARCH, KEY = "zebracornflake", "marmaladekey"


def _logs(folder: Path) -> str:
    return b"".join(f.read_bytes() for f in folder.glob("*.jsonl")).decode("utf-8")


@pytest.fixture
def server(tmp_path):
    """A real server (uvicorn, its own port, settings, log and working folder) whose console goes to a file as
    ensure_server has it. Gives its address and that file."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env |= {"WM_LOG_DIR": str(tmp_path / "logs"), "WM_UPLOAD_DIR": str(tmp_path / "up"), "WM_WORK_DIR": str(tmp_path / "work")}
    out = tmp_path / "server.log"
    start = ("import sys\nfrom pathlib import Path\nfrom app import modelstore\n"
             "modelstore.SETTINGS_FILE = Path(sys.argv[1])\nimport uvicorn\n"
             "uvicorn.run('app.main:app', port=int(sys.argv[2]))")
    with open(out, "ab") as f:
        proc = subprocess.Popen([sys.executable, "-c", start, str(tmp_path / "settings.json"), str(port)], cwd=BACKEND,
                                env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 60
        while True:
            try:
                urllib.request.urlopen(f"{url}/api/log/runs", timeout=2).read()
                break
            except OSError:
                assert proc.poll() is None and time.time() < deadline, out.read_text("utf-8", "replace")
                time.sleep(0.2)
        yield url, out, tmp_path / "logs"
    finally:
        proc.kill()
        proc.wait()


def test_what_is_searched_for_is_on_no_request_line(server):
    url, out, logs = server
    for path in (f"/api/log?search={SEARCH}&limit=200", f"/api/log?limit=x&search={SEARCH}", f"/nowhere?speaker={SEARCH}"):
        try:
            urllib.request.urlopen(url + path, timeout=10).read()
        except urllib.error.HTTPError:
            pass
    time.sleep(0.5)
    text = out.read_bytes().decode("utf-8", "replace")
    assert SEARCH not in text and SEARCH not in _logs(logs), text
    lines = [line for line in text.splitlines() if "/api/log?" in line or "/nowhere" in line]
    assert len([x for x in lines if '"GET /api/log?' in x and 'HTTP/1.1" 200 OK' in x]) == 1, text
    assert len([x for x in lines if '"GET /api/log?' in x and 'HTTP/1.1" 422' in x]) == 1, text
    assert len([x for x in lines if '"GET /nowhere?' in x and 'HTTP/1.1" 404' in x]) == 1, text
    assert '"GET /api/log/runs HTTP/1.1" 200 OK' in text                   # no query: as it was


def test_get_log_of_the_cli_and_mcp_leaves_its_search_nowhere(tmp_path, monkeypatch):
    monkeypatch.setenv("WM_LOG_DIR", str(tmp_path))
    sent = []
    monkeypatch.setattr(actions, "_request", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(actions, "_listening", lambda *a: True)
    for client in ("cli", "mcp"):
        actions.call(actions.get_log, {"search": SEARCH}, client)
    assert sent == []                                  # it reads the files itself and tells the server nothing


def test_a_librarys_message_has_a_download_address_without_its_access_key(tmp_path):
    out = _console(tmp_path, f"""
def said_in(library, code):
    exec(compile(code, f"C:/venv/Lib/site-packages/{{library}}", "exec"), globals())
url = "https://cdn.example/models/a.bin?X-Signature={KEY}&Expires=9"
path = "/models/b.bin?X-Signature={KEY}&Expires=9"                # urllib3 names the address without its host
said_in("huggingface_hub/file_download.py", "logging.getLogger('huggingface_hub').warning('Error while downloading from %s: %s', url, 'timed out')")
said_in("urllib3/connectionpool.py", "logging.getLogger('urllib3').warning('Retrying (%r) after connection broken by %r: %s', 2, 'reset', path)")
said_in("requests/models.py", "try: raise OSError(f'403 Client Error: Forbidden for url: {{url}}')\\nexcept OSError:\\n"
        "  logging.getLogger('requests').exception('the request failed')")
said_in("torch/hub.py", "warnings.warn(f'slow download of {{url}}')")
logging.getLogger("httpx").setLevel(logging.INFO)
logging.getLogger("httpx").addHandler(logging.StreamHandler())
said_in("httpx/_client.py", "logging.getLogger('httpx').info('HTTP Request: GET %s', url)")
# the app's own lines: a run, or a thread, that failed on such an error
for failed in (OSError(f"403 Client Error for url: {{url}}"), RuntimeError(f"Download of X error: Max retries exceeded with url: {{path}} (Caused by X)")):
    try: raise failed
    except Exception as e: serverlog.log("run", f"it failed: {{serverlog.error_text(e)}}", "error", exc=e, console="err")
def fail(): raise OSError(f"no answer from {{url}}")
t = threading.Thread(target=fail); t.start(); t.join()
serverlog.log("cli", f"download_model: refused in 1.00 s: 502: {{url}}", "warning")      # as a command's refusal comes in
""")
    logs = _logs(tmp_path / "logs")
    assert KEY not in out and KEY not in logs, out
    for text in (out, logs):
        assert "Error while downloading from https://cdn.example/models/a.bin?" in text and "timed out" in text
        assert "/models/b.bin?" in text and "403 Client Error: Forbidden for url: https://cdn.example/models/a.bin?" in text
        assert "slow download of https://cdn.example/models/a.bin?" in text
        assert "Max retries exceeded with url: /models/b.bin?" in text and "(Caused by X)" in text


def test_a_failed_download_reaches_the_log_without_its_access_key(tmp_path, monkeypatch, capfd):
    """A download runs in a process of its own; its last line becomes the download's error, and so the run's:
    one entry each."""
    folder = tmp_path / "logs"
    monkeypatch.setattr(serverlog, "_file", None)
    monkeypatch.setattr(serverlog, "_dir", folder)
    said = f"requests.exceptions.HTTPError: 403 Client Error: Forbidden for url: https://cdn.example/b.bin?sig={KEY}"
    monkeypatch.setattr(modelstore, "is_installed", lambda e: False)
    monkeypatch.setattr(modelstore, "MAX_STALLS", 1)
    monkeypatch.setattr(modelstore, "_free_bytes", lambda p: 10**12)
    monkeypatch.setattr(modelstore, "_plan", lambda e: ({}, lambda: 0, 1))
    start = subprocess.Popen                           # the process as the app starts it, but failing with that line
    monkeypatch.setattr(modelstore.subprocess, "Popen", lambda args, **k: start(
        [sys.executable, "-c", f"print({said!r}); raise SystemExit({said!r})"], **k))
    with pytest.raises(RuntimeError, match="403 Client Error") as failed:
        modelstore.ensure(modelstore.get("whisper:tiny"))
    console = capfd.readouterr()
    assert console.out == console.err == ""            # nothing of its own on the server's console
    serverlog.log("run", f"it failed: {serverlog.error_text(failed.value)}", "error", exc=failed.value, console="err")
    download, entry = [json.loads(line) for line in _logs(folder).splitlines()]
    assert download["message"].startswith("whisper:tiny failed: ") and entry["message"].startswith("it failed: ")
    for text in (download["message"], entry["message"], entry["traceback"], capfd.readouterr().err):
        assert "403 Client Error: Forbidden for url: https://cdn.example/b.bin?" in text and KEY not in text


def test_an_address_given_to_a_command_as_a_path_is_logged_without_its_key(tmp_path, monkeypatch):
    """The command's arguments, and its refusal, where Windows has made a path of the address."""
    monkeypatch.setattr(serverlog, "_file", None)
    monkeypatch.setattr(serverlog, "_dir", tmp_path)
    url = f"https://cdn.example/a.bin?sig={KEY}&e=2"
    serverlog.log("cli", rf"add_files: refused in 0.10 s: 404: not a file: C:\rec\https:\cdn.example\a.bin?sig={KEY}&e=2", "warning",
                  details={"action": "add_files", "args": {"paths": [url], "projects": [{"paths": [url]}], "line": 3, "wait": True}})
    serverlog.log("extract", r"\\?\C:\rec\a.mkv: 2 track(s)")              # a long Windows path is no address
    asked, path = [json.loads(line) for line in _logs(tmp_path).splitlines()]
    assert asked["message"].endswith(r"not a file: C:\rec\https:\cdn.example\a.bin?…")
    cut = "https://cdn.example/a.bin?…"
    assert asked["details"]["args"] == {"paths": [cut], "projects": [{"paths": [cut]}], "line": 3, "wait": True}
    assert path["message"] == r"\\?\C:\rec\a.mkv: 2 track(s)"


def test_an_address_whisperx_prints_goes_without_its_key(capsys):
    from app.transcribe import _print_without_text
    _print_without_text(OSError(f"403 Client Error for url: https://cdn.example/a.bin?sig={KEY}"))
    assert capsys.readouterr().out == "403 Client Error for url: https://cdn.example/a.bin?…\n"
