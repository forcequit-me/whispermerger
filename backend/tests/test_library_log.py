"""What libraries say, Python warnings and crashes outside Python in the server log: they reach the log
files, never with a transcript's words, never in a flood, and the console still gets them."""

import json
import logging
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from app import serverlog
from tests.test_server_log import _all, folder  # noqa: F401  (folder is a fixture)

BACKEND = Path(__file__).resolve().parents[1]
WORDS = ["zebracornflake", "quixotic", "marmalade"]


@pytest.fixture(autouse=True)
def _watching(folder, monkeypatch):  # noqa: F811
    """Watching as the server does (pytest takes warnings itself, so the hook is put in again here), with
    the counts of this test only."""
    monkeypatch.setattr(serverlog, "_library_seen", {})
    make, show = logging.getLogRecordFactory(), warnings.showwarning
    logging.setLogRecordFactory(logging.LogRecord)
    monkeypatch.setattr(warnings, "showwarning", lambda *a, **k: None)
    serverlog._watch_libraries()
    yield
    logging.setLogRecordFactory(make)
    warnings.showwarning = show


def _in(library: str, code: str, **names) -> None:
    """Run `code` as a line of `library`'s own file in site-packages."""
    exec(compile(code, f"C:\\venv\\Lib\\site-packages\\{library.replace('/', chr(92))}", "exec"),
         {"logging": logging, "warnings": warnings, **names})


def _said(d) -> list:
    return [e for e in _all(d) if e["source"] == "library"]


def test_library_messages_from_warning_up_reach_the_log(folder):  # noqa: F811
    log = "logging.getLogger('huggingface_hub.file_download')"
    logging.getLogger("huggingface_hub.file_download").propagate = False     # as transformers and lightning have it
    with serverlog.run("job1"):
        _in("huggingface_hub/file_download.py", f"{log}.warning('Error while downloading from %s: %s', "
            "'https://cdn.example/model.bin?X-Signature=abc123', 'timed out')")
    _in("huggingface_hub/file_download.py", f"{log}.info('a detail')")
    _in("transformers/modeling_utils.py", "try:\n  1 / 0\nexcept ZeroDivisionError:\n"
        "  logging.getLogger('transformers.x').error('it failed', exc_info=True)")
    first, second = _said(folder)
    assert (first["level"], first["job"]) == ("warning", "job1")
    assert first["message"] == ("huggingface_hub.file_download (huggingface_hub/file_download.py:1): Error while "
                                "downloading from https://cdn.example/model.bin?… timed out")
    assert second["level"] == "error" and "ZeroDivisionError: division by zero" in second["traceback"]


def test_python_warnings_reach_the_log_as_info(folder):  # noqa: F811
    shown = []
    warnings.showwarning, ours = (lambda *a, **k: shown.append(a)), warnings.showwarning
    logging.setLogRecordFactory(logging.LogRecord)
    serverlog._watch_libraries()
    warnings.showwarning(UserWarning("pkg_resources is deprecated"), UserWarning,
                         "C:\\venv\\Lib\\site-packages\\ctranslate2\\__init__.py", 8)
    warnings.showwarning = ours
    e, = _said(folder)
    assert e["level"] == "info"
    assert e["message"] == "Python warning UserWarning (ctranslate2/__init__.py:8): pkg_resources is deprecated"
    assert len(shown) == 1                                     # and on the console, as before


def test_a_library_message_never_brings_a_transcripts_words(folder):  # noqa: F811
    """A library that gets the words may put them anywhere in what it says; one that doesn't is still cut
    where it quotes. Where the message came from is there either way."""
    a, b, c = WORDS
    _in("whisperx/alignment.py", "logging.getLogger('whisperx.alignment').warning(f'Failed to align segment {t}')", t=f"{a} {b}")
    _in("faster_whisper/transcribe.py", "logging.getLogger('faster_whisper').warning('text %s', t)", t=a)
    _in("pydantic/main.py", "warnings.showwarning(UserWarning(t), UserWarning, __file__, 464)",
        t=f"input_value={{'text': '{a} {b}...{c}', 'words': []}}", __file__="C:/venv/Lib/site-packages/pydantic/main.py")
    _in("whisperx/asr.py", "try:\n  raise ValueError(f'no token for {t} here')\nexcept ValueError:\n"
        "  logging.getLogger('whisperx').exception(f'{t} failed')", t=c)
    _in("torch/hub.py", "logging.getLogger('torch').warning(f'bad value {t!r} given')", t=b)
    logging.getLogger("asyncio").error(f"Task exception was never retrieved: {a}")    # Python's own
    said = _said(folder)
    assert len(said) == 6
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8").lower()
    for word in WORDS:
        assert word not in raw
    assert said[0]["message"].startswith("whisperx.alignment (whisperx/alignment.py:1): its text is left out")
    assert "Traceback" in said[3]["traceback"] and "ValueError: its text is left out" in said[3]["traceback"]
    assert said[4]["message"].endswith("bad value '…' given")


def test_a_thread_that_failed_never_brings_the_data_it_was_given(folder):  # noqa: F811
    import threading
    t = threading.Thread(target=lambda: float(WORDS[0]))
    t.start()
    t.join()
    raw = b"".join(f.read_bytes() for f in serverlog.files(folder)).decode("utf-8")
    assert "a thread stopped on an error: ValueError: could not convert string to float: '…'" in raw
    assert WORDS[0] not in raw


def test_a_message_repeated_over_and_over_is_no_flood(folder):  # noqa: F811
    _in("torch/nn.py", "for k in range(1234): logging.getLogger('torch.nn').warning('again %d', k)")
    said = [e["message"] for e in _said(folder)]
    assert len(said) == 5 + 3                                  # the first five, the 10th, 100th and 1000th
    assert "only the 10th, 100th, 1000th" in said[4] and said[-1].endswith("again 999 [the 1000th from here since the server started]")
    _in("torch/nn.py", "logging.getLogger('torch.nn').warning('x' * 5000)")
    _in("torch/other.py", "logging.getLogger('torch.nn').warning('x' * 5000)")
    last = _said(folder)
    assert len(last) == 9 and len(last[-1]["message"]) < 1100


def test_a_library_call_never_fails_over_the_log(folder, monkeypatch):  # noqa: F811
    def broken(*a, **k):
        raise RuntimeError("the log is broken")
    monkeypatch.setattr(serverlog, "log", broken)
    _in("torch/nn.py", "logging.getLogger('torch.nn').warning('fine')")
    warnings.showwarning(UserWarning("fine"), UserWarning, "C:/x/site-packages/torch/nn.py", 1)


# --- a crash outside Python --------------------------------------------------------------------

def _server(folder, code: str) -> int:  # noqa: F811
    """A process that keeps the log as the server does, then runs `code`; its exit code."""
    return subprocess.run([sys.executable, "-c", "import os, faulthandler, ctypes\nfrom app import serverlog\n"
                           "serverlog.start()\nserverlog.watch_for_crash()\n" + code], cwd=BACKEND, capture_output=True,
                          env={**os.environ, "WM_LOG_DIR": str(folder)}, timeout=60).returncode


def _crashes(d) -> list:
    return [e for e in _all(d) if e["source"] == "crash"]


@pytest.mark.skipif(os.name != "nt", reason="the app's own system")
def test_a_native_crash_becomes_one_entry_at_the_next_start(folder):  # noqa: F811
    assert _server(folder, f"def in_the_library(text):\n  faulthandler._read_null()\nin_the_library('{WORDS[0]}')") != 0
    assert len(list(folder.glob("crash-*.txt"))) == 1 and _crashes(folder) == []
    assert _server(folder, "serverlog.ended()") == 0
    e, = _crashes(folder)
    assert e["level"] == "error" and "had an error outside Python at" in e["message"]
    assert e["message"].endswith("didn't shut down normally after it: Windows fatal exception: access violation")
    assert "in in_the_library" in e["traceback"] and WORDS[0] not in json.dumps(e)
    assert list(folder.glob("crash-*.txt")) == []              # this server ended well, so it left none
    assert _server(folder, "serverlog.ended()") == 0
    assert len(_crashes(folder)) == 1                          # told once


@pytest.mark.skipif(os.name != "nt", reason="the app's own system")
def test_an_error_a_library_survives_or_a_server_ended_from_outside_is_no_crash(folder):  # noqa: F811
    survive = "try:\n  ctypes.string_at(0)\nexcept OSError: pass\n"     # Python turns this one into an OSError
    assert _server(folder, survive + "serverlog.ended()") == 0
    assert _server(folder, "os._exit(1)") == 1                             # as the Task Manager ends it
    assert _server(folder, "serverlog.ended()") == 0
    assert _crashes(folder) == [] and list(folder.glob("crash-*.txt")) == []


@pytest.mark.skipif(os.name != "nt", reason="the app's own system")
def test_a_running_servers_trace_is_left_alone(folder):  # noqa: F811
    running = subprocess.Popen([sys.executable, "-c", "from app import serverlog\nserverlog.start()\nserverlog.watch_for_crash()\n"
                                "print('up', flush=True)\ninput()\nserverlog.ended()"], cwd=BACKEND, text=True,
                               env={**os.environ, "WM_LOG_DIR": str(folder)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert running.stdout.readline() == "up\n"
        mine = list(folder.glob("crash-*.txt"))
        assert len(mine) == 1 and _server(folder, "serverlog.ended()") == 0
        assert list(folder.glob("crash-*.txt")) == mine
    finally:
        running.communicate("\n", timeout=30)
    assert list(folder.glob("crash-*.txt")) == []
