"""The engine worker and app.engines, with a stand-in engine (tests/standin_engine.py): no graphics card,
no native library."""

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from app import engines, modelstore, serverlog
from app.engines import EngineCanceled, EngineError, EngineMemoryError, EngineModel

BACKEND = Path(__file__).resolve().parent.parent
STANDIN = "tests.standin_engine:StandIn"


def _running(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.WinDLL("kernel32")
    h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        return code.value == 259                       # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _gone(pid: int, within: float = 5.0) -> bool:
    end = time.time() + within
    while time.time() < end:
        if not _running(pid):
            return True
        time.sleep(0.05)
    return False


def _piece(start: float, seconds: float, code: float = 0.1) -> dict:
    audio = np.zeros(int(16000 * seconds), dtype=np.float32)
    audio[0] = code
    return {"start": start, "end": start + seconds, "audio": audio}


@pytest.fixture
def model_file(tmp_path):
    f = tmp_path / "standin-a.gguf"
    f.write_bytes(b"x")
    return f


@pytest.fixture(autouse=True)
def _no_card(monkeypatch):
    """Free memory reads 12 GB unless a test says otherwise; nothing is ever read from the card."""
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 12.0)
    monkeypatch.setattr(engines, "SETTLE_S", 0.0)
    yield
    engines.unload()
    while _opened:
        _opened.pop().cancel()


_opened = []


def _open(key="parakeet-ultra", file=None, **kw):
    m = EngineModel(key, str(file), engine=STANDIN)
    _opened.append(m)
    return m.load(**kw)


# --- the worker's protocol, spoken directly ------------------------------------------------------------

def test_protocol(model_file):
    p = subprocess.Popen([sys.executable, "-m", "app.engine_worker", STANDIN], cwd=BACKEND,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        def ask(msg, raw=b""):
            p.stdin.write(json.dumps(msg).encode() + b"\n" + raw)
            p.stdin.flush()
            return json.loads(p.stdout.readline())

        ready = json.loads(p.stdout.readline())
        assert ready["ok"] and ready["ready"] and isinstance(ready["pid"], int)
        assert "dedicated_mib" in ready and "shared_mib" in ready
        assert ask({"cmd": "load", "file": str(model_file)})["ok"]
        # three pieces of different lengths in one run: each gets its own samples back
        pcms = [np.full(n, 0.1, dtype=np.float32) for n in (16000, 480000, 3)]
        ans = ask({"cmd": "run", "language": "de", "pieces": [len(x) for x in pcms]},
                  b"".join(x.tobytes() for x in pcms))
        assert ans["ok"] and [r["text"].split()[1] for r in ans["results"]] == ["16000", "480000", "3"]
        assert all(r["language"] == "de" for r in ans["results"])
        mem = ask({"cmd": "memory"})
        assert mem["ok"] and mem["pid"] == ready["pid"]
        bad = ask({"cmd": "load", "file": str(model_file.with_name("missing.gguf"))})
        assert not bad["ok"] and "missing.gguf" in bad["error"]
        assert ask({"cmd": "close"}) == {"ok": True}
        assert p.wait(timeout=5) == 0
    finally:
        p.kill()


def test_worker_exits_when_stdin_closes_even_mid_run(model_file):
    m = _open(file=model_file)
    pid = m.pid
    # a 30 s piece is running when the server's end of the pipe goes away
    m.proc.stdin.write(json.dumps({"cmd": "run", "language": None, "pieces": [4]}).encode() + b"\n"
                       + np.array([0.5, 0, 0, 0], dtype=np.float32).tobytes())
    m.proc.stdin.flush()
    time.sleep(0.3)
    t = time.time()
    m.proc.stdin.close()
    assert _gone(pid, within=3)
    assert time.time() - t < 3


# --- EngineModel ------------------------------------------------------------------------------------

def test_transcribe_gives_whisperx_shape(model_file):
    m = _open(file=model_file)
    seen = []
    out = m.transcribe([_piece(0.0, 2.0), _piece(5.5, 1.0), _piece(9.25, 0.5)], language="fr", batch=2,
                       progress=seen.append)
    assert out == {"language": "fr", "segments": [
        {"text": "standin-a.gguf 32000 fr", "start": 0.0, "end": 2.0},
        {"text": "standin-a.gguf 16000 fr", "start": 5.5, "end": 6.5},
        {"text": "standin-a.gguf 8000 fr", "start": 9.25, "end": 9.75}]}
    assert seen == [2 / 3, 1.0]                          # one report per group of 2
    assert m.memory()["pid"] == m.pid


def test_language_left_out_for_english_only_models(model_file):
    m = _open("canary-qwen-2.5b", model_file)
    out = m.transcribe([_piece(0, 1)], language="en")
    assert out["segments"][0]["text"].endswith("None")   # the model was given no language
    assert out["language"] == "en"
    # no language given: the engine's own report
    assert _open("parakeet-ultra", model_file).transcribe([_piece(0, 1)])["language"] == "xx"


def test_partial_text_kept_when_the_engine_stops_a_piece_short(model_file):
    m = _open(file=model_file)
    out = m.transcribe([_piece(0, 1), _piece(1, 1, code=0.75), _piece(2, 1)], language="en", batch=8)
    assert [s["text"] for s in out["segments"]][1] == "partial words"
    assert out["engine_errors"] == [{"piece": 1, "error": "OutputRepetition: the model repeated itself"}]
    assert len(out["segments"]) == 3


def test_cancel_ends_the_worker_at_once(model_file):
    m = _open(file=model_file)
    pid, result = m.pid, {}

    def run():
        try:
            m.transcribe([_piece(0, 1, code=0.5)], language="en")
        except Exception as exc:
            result["exc"] = exc

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.5)
    began = time.time()
    m.cancel()
    t.join(5)
    assert isinstance(result.get("exc"), EngineCanceled)
    assert time.time() - began < 2
    assert _gone(pid, within=1)


def test_worker_death_mid_run_is_a_clear_error(model_file):
    m = _open(file=model_file)
    with pytest.raises(EngineError, match=r"stopped unexpectedly \(exit code 3\)") as exc:
        m.transcribe([_piece(0, 1), _piece(1, 1, code=0.25)], language="en", batch=1)
    assert not isinstance(exc.value, (EngineCanceled, EngineMemoryError))
    assert not m.alive
    with pytest.raises(EngineError, match="stopped unexpectedly"):   # and stays one afterwards
        m.transcribe([_piece(0, 1)])


def test_load_failure_says_why_and_leaves_no_worker(tmp_path):
    m = EngineModel("parakeet-ultra", str(tmp_path / "nothing.gguf"), engine=STANDIN)
    with pytest.raises(EngineError, match="couldn't load Parakeet Ultra: .*nothing.gguf"):
        m.load()
    assert m.pid and _gone(m.pid)


def test_not_downloaded_model_is_refused(monkeypatch):
    monkeypatch.setattr(modelstore, "is_installed", lambda e: False)
    with pytest.raises(EngineError, match="Voxtral Mini 3B isn't downloaded"):
        EngineModel("voxtral-mini-3b", engine=STANDIN).load()


def test_a_model_change_ends_the_worker_before(model_file, tmp_path, monkeypatch):
    """Two different models in a row: the first one's process is gone (all its memory with it) and
    the second starts from the same level the first one started from."""
    other = tmp_path / "standin-b.gguf"
    other.write_bytes(b"x")
    a = engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN)
    a.transcribe([_piece(0, 1)], language="en")
    assert engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN) is a   # same model: kept
    b = engines.load_model("canary-1b-v2", str(other), engine=STANDIN)
    assert b is not a and not a.alive and _gone(a.pid)
    assert b.start_mib == a.start_mib
    assert b.transcribe([_piece(0, 1)], language="en")["segments"][0]["text"].startswith("standin-b.gguf")
    assert engines.loaded() is b
    assert engines.unload() is True
    assert _gone(b.pid) and engines.loaded() is None
    assert engines.unload() is False


def test_spill_watch_ends_the_run_with_the_memory_message(model_file, monkeypatch):
    """A stand-in filler: the worker's "shared" graphics memory climbs past the limit mid-run, as when
    another program took the card's memory; the run stops with the same message as a batch that
    doesn't fit, its need what the worker reached (900 + 1300 MiB, + 0.6 margin + 1.3 room)."""
    filler = {"on": False}

    def counter(pid):
        return {"dedicated_mib": 900, "shared_mib": 1300 if filler["on"] else 40}

    monkeypatch.setattr(engines, "process_gpu_mib", counter)
    monkeypatch.setattr(engines, "WATCH_EVERY_S", 0.05)
    monkeypatch.setattr(engines, "SETTLE_S", 0.3)       # the run's message waits for the reading after it
    frees = iter([12.0, 0.8])                            # at load, then after the worker ended
    monkeypatch.setattr(engines, "_card_free_gb", lambda: next(frees))
    logged = []
    monkeypatch.setattr(serverlog, "log", lambda source, message, level="info", **k: logged.append((message, k.get("job"))))
    with serverlog.run("job-spill"):                     # the run loads it and runs on it
        m = _open(file=model_file)
    time.sleep(0.2)
    assert m.alive                                       # 40 MiB shared: normal
    filler["on"] = True
    t = time.time()
    with pytest.raises(EngineMemoryError,
                       match=r"^Parakeet Ultra needs about 4\.21 GB free on the graphics card, 0\.80 GB is free; "
                             r"close other programs using it$"), serverlog.run("job-spill"):
        m.transcribe([_piece(0, 1, code=0.5)], language="en")
    assert time.time() - t < 5
    assert _gone(m.pid) and m.peak == {"dedicated_mib": 900, "shared_mib": 1300}
    # the watch is a thread of its own: its warning still names the run ("Log of this run" shows it)
    assert ("parakeet-ultra spilled 1300 MiB into system memory; ending it", "job-spill") in logged


def test_spill_watch_leaves_normal_shared_memory_alone(model_file, monkeypatch):
    monkeypatch.setattr(engines, "process_gpu_mib", lambda pid: {"dedicated_mib": 900, "shared_mib": 110})
    monkeypatch.setattr(engines, "WATCH_EVERY_S", 0.05)
    m = _open(file=model_file)
    time.sleep(0.3)
    with serverlog.run("job-b"):                         # a later run on the loaded model: the watch names that one
        assert m.transcribe([_piece(0, 1)], language="en")["segments"]
    assert m.alive and m.run_id == "job-b"


def test_phonon_runs_on_the_processor_without_fitting_or_watch(model_file, monkeypatch):
    def no_card():
        raise AssertionError("Phonon must not read the card")

    monkeypatch.setattr(engines, "_card_free_gb", no_card)
    monkeypatch.setattr(engines, "process_gpu_mib", lambda pid: no_card())
    m = _open("phonon-2.5", model_file)
    assert m.batch == 1
    out = m.transcribe([_piece(0, 1), _piece(1, 1)], language="de")
    assert all(s["text"].endswith("None") for s in out["segments"])   # Phonon takes no language
    assert out["language"] == "de"


# --- batch fitting -------------------------------------------------------------------------------------

def test_every_gguf_model_has_measured_peaks():
    for key, m in modelstore.ENGINE_MODELS.items():
        if m["device"] == "gpu":
            assert sorted(m["gpu_peak_mib"]) == [1, 4, 8], key
        else:
            assert "gpu_peak_mib" not in m, key
    # spot checks against the spike's S4 table
    assert modelstore.ENGINE_MODELS["voxtral-mini-3b"]["gpu_peak_mib"] == {1: 5683, 4: 6138, 8: 7088}
    assert modelstore.ENGINE_MODELS["cohere-transcribe"]["gpu_peak_mib"] == {1: 4410, 4: 3988, 8: 4171}


def test_need_counts_smaller_batches_too():
    # Cohere needs the most at batch 1, and a track's last group can be a single piece
    assert engines.need_gb("cohere-transcribe", 8) == engines.need_gb("cohere-transcribe", 1)
    assert engines.need_gb("voxtral-mini-3b", 8) == pytest.approx(7088 * 2**20 / 1e9 + engines.MARGIN_GB)
    assert engines.need_gb("voxtral-mini-3b", 4) == pytest.approx(6138 * 2**20 / 1e9 + engines.MARGIN_GB)
    assert engines.need_gb("phonon-2.5", 8) == 0.0


@pytest.mark.parametrize("key, free, batch", [
    ("parakeet-ultra", 10.0, 8),
    ("voxtral-mini-3b", 9.4, 8),     # 7.43 + 0.6 + 1.3 = 9.33
    ("voxtral-mini-3b", 9.0, 4),     # 6.44 + 0.6 + 1.3 = 8.34
    ("voxtral-mini-3b", 8.0, 1),     # 5.96 + 0.6 + 1.3 = 7.86
    ("cohere-transcribe", 6.6, 8),   # batch 1's peak is the highest: if 1 fits, 8 does too
    ("canary-qwen-2.5b", 8.8, 8),    # 6.82 + 0.6 + 1.3 = 8.72
    ("canary-qwen-2.5b", 7.8, 4),    # 5.86 + 0.6 + 1.3 = 7.76
    ("parakeet-ultra", None, 8),     # free memory unknown: the largest, the spill watch guards it
    ("phonon-2.5", 0.1, 1),          # the processor: always one piece at a time
])
def test_fit_batch(key, free, batch):
    assert engines.fit_batch(key, free) == batch


def test_canary_qwen_batch_8_covers_its_peak_in_the_app():
    # 2026-12-08, on the card: a group of 8 real 21-28 s pieces reached 6,502 MiB; with the spike's
    # figures (4,726 at 8, 5,588 at most) the need at batch 8 was 0.36 GB below that peak
    assert engines.need_gb("canary-qwen-2.5b", 8) >= 6502 * 2**20 / 1e9 + engines.MARGIN_GB


def test_fit_batch_message_when_nothing_fits():
    with pytest.raises(EngineMemoryError) as exc:
        engines.fit_batch("voxtral-mini-3b", 5.5)
    assert str(exc.value) == ("Voxtral Mini 3B needs about 7.86 GB free on the graphics card, 5.50 GB is free; "
                              "close other programs using it")
    assert engines.fit_batch("voxtral-mini-3b", 6.6, reserve_gb=0) == 1   # word timing already on the card


def test_load_refuses_before_starting_a_worker_when_nothing_fits(model_file, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 2.0)
    started = []
    monkeypatch.setattr(engines.subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(EngineMemoryError, match="Granite Speech 4.1 2B needs about 5.45 GB free"):
        EngineModel("granite-4.1-2b", str(model_file), engine=STANDIN).load()
    assert not started
