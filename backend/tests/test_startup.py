"""Startup.bat starts the server through `whispermerger start` (cli.py) with no console of its own:
ensure_server() starts it hidden, the page opens once it answers, and a failed start says why."""

import sys
from pathlib import Path

import pytest

import actions
import cli

ROOT = Path(__file__).resolve().parents[2]


class _Clock:
    """Stands in for actions.time, so a 60 s wait takes no time."""
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s


class _Proc:
    def __init__(self, code):
        self.code = code

    def poll(self):
        return self.code


@pytest.fixture
def start(monkeypatch, tmp_path):
    """ensure_server() with the server start recorded, not made; returns the recorded starts."""
    started = _Starts()
    monkeypatch.setattr(actions, "BACKEND", tmp_path)
    monkeypatch.setattr(actions, "time", _Clock())
    monkeypatch.setattr(actions.subprocess, "Popen",
                        lambda args, **kw: started.append(args) or _Proc(started.proc_code))
    return started


class _Starts(list):
    proc_code = None          # what the started server's poll() gives: None while it runs


def test_a_running_server_is_used_not_started_again(start, monkeypatch):
    monkeypatch.setattr(actions, "_up", lambda: True)
    actions.ensure_server()
    assert start == []


def test_started_from_pythonw_the_server_runs_under_python_exe(start, monkeypatch, tmp_path):
    # pythonw.exe gets no console, hidden or not, and each ffmpeg it started would open a window.
    ups = iter([False, True])
    monkeypatch.setattr(actions, "_up", lambda: next(ups))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Scripts" / "pythonw.exe"))
    actions.ensure_server()
    assert Path(start[0][0]).name == "python.exe" and start[0][1:3] == ["-m", "uvicorn"]


def test_port_taken_by_another_program_is_named(start, monkeypatch):
    start.proc_code = 1                                   # uvicorn couldn't bind and stopped
    monkeypatch.setattr(actions, "_up", lambda: False)
    monkeypatch.setattr(actions, "_listening", lambda: True)
    with pytest.raises(actions.ActionError, match="port .* is taken by another program; see .*server.log"):
        actions.ensure_server()
    assert actions.time.now < 15                          # not the full 60 s


def test_a_server_that_stops_while_starting_is_reported_at_once(start, monkeypatch):
    start.proc_code = 1
    monkeypatch.setattr(actions, "_up", lambda: False)
    monkeypatch.setattr(actions, "_listening", lambda: False)
    with pytest.raises(actions.ActionError, match="stopped while starting; see .*server.log"):
        actions.ensure_server()
    assert actions.time.now < 1


def test_a_server_that_never_answers_times_out_after_60_s(start, monkeypatch):
    monkeypatch.setattr(actions, "_up", lambda: False)
    with pytest.raises(actions.ActionError, match="didn't start within 60 s"):
        actions.ensure_server()


def test_a_log_over_10_mb_is_set_aside_at_the_next_start(start, monkeypatch, tmp_path):
    ups = iter([False, True])
    monkeypatch.setattr(actions, "_up", lambda: next(ups))
    log = tmp_path / "tmp" / "server.log"
    log.parent.mkdir()
    log.write_bytes(b"x" * 10_000_001)
    actions.ensure_server()
    assert (tmp_path / "tmp" / "server.old.log").stat().st_size == 10_000_001
    assert log.stat().st_size == 0                        # opened afresh by the new server


def test_start_opens_the_page_on_localhost_once_the_server_answers(monkeypatch, capsys):
    order = []
    monkeypatch.setattr(actions, "ensure_server", lambda: order.append("server"))
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: order.append(url))
    assert cli.main(["start"]) == 0
    # localhost as before, not 127.0.0.1: the page's saved state is kept per address
    assert order == ["server", f"http://localhost:{actions.PORT}"]
    assert "start" not in {fn.__name__ for fn in actions.ACTIONS}     # a CLI command, not an MCP tool


def test_start_without_a_console_shows_the_failure_and_opens_nothing(monkeypatch):
    def fail():
        raise actions.ActionError("port 1 is taken by another program; see x\\server.log")
    shown, opened = [], []
    monkeypatch.setattr(actions, "ensure_server", fail)
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    monkeypatch.setattr(sys, "stderr", None)              # as under pythonw.exe
    monkeypatch.setattr(sys, "stdout", None)
    if sys.platform == "win32":
        import ctypes
        monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW", lambda *a: shown.append(a[1]) or 1)
    assert cli.main(["start"]) == 1
    assert not opened
    if sys.platform == "win32":
        assert shown == ["WhisperMerger didn't start: port 1 is taken by another program; see x\\server.log."]


def test_startup_bat_hands_off_to_a_hidden_start_with_its_settings():
    bat = (ROOT / "Startup.bat").read_text(encoding="utf-8")
    for line in ("set PORT=8756", "set WHISPERMERGER_PORT=%PORT%", "set WHISPERMERGER_BATCH_SIZE=16",
                 "set HF_HUB_DISABLE_XET=1", 'start "" "..\\.venv\\Scripts\\pythonw.exe" cli.py start'):
        assert line in bat
    assert "uvicorn" not in bat              # the server is started by ensure_server(), not in this window
