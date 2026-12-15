"""A transcript's words never reach the server's console, which backend/tmp/server.log keeps: not through
what WhisperX prints about a line it can't time, a library's messages and Python warnings, or an error."""

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
WORDS = ["zebracornflake", "quixotic", "marmalade"]

START = """
import functools, logging, sys, threading, types, warnings
from pathlib import Path
import numpy as np, torch, whisperx
from app import modelstore, serverlog, transcribe
serverlog.start()
modelstore.SETTINGS_FILE = Path(sys.argv[1]) / "settings.json"
WORDS = sys.argv[2].split(",")
"""


def _console(tmp_path, code: str) -> str:
    """What a process writes to its console file, as ensure_server gives the server one, running `code`."""
    out = tmp_path / "server.log"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    with open(out, "ab") as f:
        ended = subprocess.run([sys.executable, "-c", START + code, str(tmp_path), ",".join(WORDS)], cwd=BACKEND,
                              stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, timeout=120,
                              env={**env, "WM_LOG_DIR": str(tmp_path / "logs"), "CUDA_VISIBLE_DEVICES": ""}).returncode
    text = out.read_bytes().decode("utf-8", "replace")
    assert ended == 0, text
    logs = b"".join(f.read_bytes() for f in (tmp_path / "logs").glob("*.jsonl")).decode("utf-8")
    for word in WORDS:
        assert word not in text.lower() and word not in logs.lower(), text
    return text


def test_a_line_whisperx_cannot_time_is_told_without_its_text(tmp_path):
    """A track through transcribe_track and WhisperX's own align on the processor, only the models stand-ins:
    each of its three reasons. The text also holds what ends WhisperX's quote, a line break, and letters a
    Windows console file can't hold (printing those ended the run)."""
    out = _console(tmp_path, """
from whisperx import alignment
text = f' {WORDS[0]} "): {WORDS[1]}\\n{WORDS[2]} \\u65e5\\u672c'
class Words:
    def __call__(self, inputs, *a, **k): return iter(())
    def transcribe(self, audio, batch_size, language):
        return {"language": "en", "segments": [{"start": 0.0, "end": 0.5, "text": "  "},
                {"start": 0.2, "end": 0.9, "text": text}, {"start": 50.0, "end": 51.0, "text": text}]}
whisperx.load_audio = lambda p: np.zeros(16000, dtype=np.float32)
transcribe._load_model = functools.lru_cache(maxsize=1)(lambda *a: Words())
modelstore.ensure = lambda e: None
letters = {c: n for n, c in enumerate("_|abcdefghijklmnopqrstuvwxyz")}
model = lambda wave, lengths=None: (torch.zeros(1, 60, len(letters)), None)
transcribe._load_align = lambda lang, device: (model, {"language": "en", "dictionary": letters, "type": "torchaudio"})
alignment.backtrack_beam = lambda *a, **k: None
out = transcribe.transcribe_track("a.wav", language="en", device="cpu")
assert [s["text"] for s in out["segments"]] == ["  ", text, text]
""")
    said = [line for line in out.splitlines() if line.startswith("Failed to align segment")]
    assert said == [
        "Failed to align segment: no characters in this segment found in model dictionary, resorting to original...",
        "Failed to align segment: backtrack failed, resorting to original...",
        "Failed to align segment: original start time longer than audio duration, skipping..."]


def test_other_prints_of_whisperx_stay_and_a_closed_console_never_fails_the_run(tmp_path, monkeypatch, capsys):
    from app.transcribe import _print_without_text
    _print_without_text("Progress: 50.00%...")
    _print_without_text(f'Failed to align segment [{WORDS[0]}]')          # worded another way: no text either
    assert capsys.readouterr().out == "Progress: 50.00%...\nFailed to align segment\n"
    closed = open(tmp_path / "closed", "w")
    closed.close()
    monkeypatch.setattr(sys, "stdout", closed)
    _print_without_text("Failed to align segment")


def test_messages_and_errors_that_could_hold_the_text_are_told_without_it(tmp_path):
    out = _console(tmp_path, """
def said_in(library, code):
    exec(compile(code, f"C:/venv/Lib/site-packages/{library}", "exec"), globals())
said_in("whisperx/alignment.py", "logging.getLogger('whisperx').warning('no time for %s', WORDS[0])")
said_in("faster_whisper/transcribe.py", "try: raise ValueError(WORDS[1])\\nexcept ValueError:\\n"
        "  logging.getLogger('faster_whisper').exception(f'{WORDS[0]} failed')")
said_in("pydantic/main.py", "warnings.warn(f'input_value={WORDS[2]}')")
said_in("torch/hub.py", "logging.getLogger('torch').warning('a torch message')")
said_in("torch/nn.py", "warnings.warn('a torch warning')")
t = threading.Thread(target=lambda: float(WORDS[0])); t.start(); t.join()
import uvicorn
uvicorn.Config("app.main:app")                       # sets up uvicorn's own console output
try: float(WORDS[1])
except ValueError: logging.getLogger("uvicorn.error").error("Exception in ASGI application\\n", exc_info=True)
""")
    left_out = "its text is left out, since it could hold a transcript's words"
    assert f"whisperx (whisperx/alignment.py:1): {left_out}" in out
    assert f"ValueError: {left_out}" in out and f"UserWarning: {left_out}" in out
    assert "a torch message" in out and "a torch warning" in out         # nothing to hide: as before
    assert "[server] a thread stopped on an error: ValueError: could not convert string to float: " in out
    assert "Exception in ASGI application" in out and out.count("Traceback (most recent call last)") == 3
