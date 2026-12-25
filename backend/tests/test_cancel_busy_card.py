"""A cancel while another program blocks the card: it is noticed between the small groups speech detection
works in, and it ends the worker of a model beside Whisper at once. In Transcribe & Merge, Batch and Label
Track; finished tracks are kept, and the run after it works. Speech detection must give the same pieces as
WhisperX's own call: compared on made-up scores, and with the real detector on the processor. No card."""

import threading
import time
from functools import lru_cache

import faster_whisper  # noqa: F401  (these two are slow the first time: not inside a test that waits for a run)
import numpy as np
import pytest
import torch
import whisperx.alignment  # noqa: F401
from whisperx.vads import Pyannote

from app import engines, modelstore as ms, transcribe as t
from app.cache import Cache
from tests.test_actions import _until
from tests.test_api import _add, client  # noqa: F401  (client is a fixture)
from tests.test_engine_pipeline import rig  # noqa: F401  (rig is a fixture)

SR = 16000
REAL_CUT = t._cut_pieces


# --- the same pieces --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def vad():
    """The real detector (it comes with WhisperX), on the processor."""
    return t._load_vad.__wrapped__("cpu")


def _speechlike(seconds=70):
    """Bursts of a buzzing, changing tone between silences: enough for the detector to score up and down."""
    rng, at = np.random.default_rng(3), np.arange(seconds * SR) / SR
    voice = sum(np.sin(2 * np.pi * f * k * at + np.sin(at * 9)) / k for f in (118, 171) for k in range(1, 12))
    return (voice * ((at % 7) < 4.5) * (0.06 + 0.04 * np.sin(at * 23)) + rng.normal(0, 2e-3, len(at))).astype(np.float32)


def test_the_pieces_and_scores_are_the_ones_without_the_check(vad, monkeypatch):
    audio, asked = _speechlike(), []
    file = lambda: {"waveform": Pyannote.preprocess_audio(audio), "sample_rate": SR}
    plain = vad(file())                                            # as WhisperX calls it
    with t.cancel_asked(lambda: asked.append(1)), t.chunk_progress(lambda f, **kw: None):
        with t._cancel_during_speech_detection(vad):
            checked = vad(file())
        monkeypatch.setattr(t, "_load_vad", lambda device: vad)
        pieces = t._cut_pieces(audio, "cpu")
    assert plain.data.shape == checked.data.shape and np.array_equal(plain.data, checked.data)
    expected = Pyannote.merge_chunks(plain, 30, onset=0.5, offset=0.363)
    assert [(p["start"], p["end"]) for p in pieces] == [(s["start"], s["end"]) for s in expected]
    assert len(asked) >= 10 and len(asked) % 2 == 0                # before the first group and after each, both times
    assert "slide" not in vars(vad.vad_pipeline._segmentation)     # nothing is left on the detector


def test_the_detector_is_left_as_it_was_after_a_cancel(vad):
    class Stop(Exception):
        pass

    def progress(f, **kw):
        raise Stop

    with t.cancel_asked(lambda: True), t.chunk_progress(progress), pytest.raises(Stop):
        with t._cancel_during_speech_detection(vad):
            vad({"waveform": torch.zeros(1, 20 * SR), "sample_rate": SR})
    assert "slide" not in vars(vad.vad_pipeline._segmentation)


# --- a cancel during a run -----------------------------------------------------------------------------------

class _Detector:
    """The library's detector over a blocked card: `slow` groups that go on until a cancel stops them."""

    def __init__(self):
        self.groups, self.slow = 0, set()       # the calls (from 1) that are held up
        self.calls = 0

    def slide(self, waveform, sample_rate, hook=None):
        self.calls += 1
        if hook:
            hook(completed=0, total=9)
        ends = time.time() + 5
        while self.calls in self.slow and time.time() < ends:
            self.groups += 1
            time.sleep(0.01)                    # one group
            if hook:
                hook(completed=self.groups, total=9)


class _Vad:
    """WhisperX's Pyannote: it passes no hook on."""

    def __init__(self):
        self.vad_pipeline = type("Pipeline", (), {})()
        self.vad_pipeline._segmentation = _Detector()

    def __call__(self, file):
        self.vad_pipeline._segmentation.slide(file["waveform"], file["sample_rate"], hook=None)
        return "scores"


class _Pipe:
    """WhisperX's pipeline: speech detection, then the text, piece by piece."""

    def __init__(self, vad, piece=lambda: None):
        self.vad_model, self.piece = vad, piece

    def __call__(self, inputs, *a, **k):
        for x in inputs:
            self.piece()
            yield {"text": x}

    def transcribe(self, audio, batch_size, language):
        self.vad_model({"waveform": None, "sample_rate": SR})
        return {"language": language, "segments": [{"start": float(i), "end": i + 1.0, "text": o["text"]}
                                                   for i, o in enumerate(self.__call__(["a", "b", "c"]))]}


@pytest.fixture
def run(client, two_stream_file, tmp_path, rig, monkeypatch, audio_extracted_up_front):  # noqa: F811
    """`run(where)` starts a run over two tracks (Label Track: two speakers), `run.cancel()` cancels it, and
    `run.ended()` waits for its end: (status, message, error)."""
    from whisperx import vads
    vad, client.app.state.cache = _Vad(), Cache(tmp_path / "cache")
    monkeypatch.setattr(t, "_load_vad", lru_cache(maxsize=1)(lambda device: vad))
    monkeypatch.setattr(vads.Pyannote, "merge_chunks", staticmethod(lambda scores, *a, **k: [{"start": 0.0, "end": 1.0}]))
    monkeypatch.setattr(t, "_cut_pieces", REAL_CUT)       # `rig` stands in for it
    file = _add(client, two_stream_file)[0]
    tracks = [{**tr, "speaker": f"S{i}"} for i, tr in enumerate(file["source"]["tracks"])]

    def start(where):
        source = {"file_id": file["file_id"], "tracks": tracks}
        if where == "transcribe":
            r = client.post("/api/transcribe", json={"sources": [source], "language": "en"}).json()
            start.at, start.stop = f"/api/progress/{r['job_id']}", f"/api/cancel/{r['job_id']}"
        elif where == "label track":
            r = client.post("/api/diarize", json={"file_id": file["file_id"], "language": "en",
                                                  "speakers": {"A": [[0.0, 0.9]], "B": [[1.0, 1.9]]}}).json()
            start.at, start.stop = f"/api/progress/{r['job_id']}", f"/api/cancel/{r['job_id']}"
        else:
            per_file = where != "joined batch"
            r = client.post("/api/batch", json={"projects": [{"name": "P", "sources": [source], "per_file": per_file,
                            "formats": ["txt"]}], "language": "en", "output_mode": "folder",
                            "output_folder": str(tmp_path / "out")}).json()
            start.at = f"/api/batch/{r['batch_id']}"
            start.stop = start.at + {"batch": "", "joined batch": "/project/0", "batch file": "/project/0/file/0"}[where] + "/cancel"
        start.where = where

    def ended():
        _until(lambda: client.get(start.at).json()["status"] in ("done", "canceled", "error"))
        p = client.get(start.at).json()
        if "projects" in p:
            p = (p["projects"][0].get("files") or p["projects"])[0]
        return p["status"], p["message"], p["error"]

    start.cancel = lambda: client.post(start.stop).raise_for_status()
    start.ended, start.vad, start.detector = ended, vad, vad.vad_pipeline._segmentation
    return start


PLACES = ["transcribe", "label track", "batch", "joined batch", "batch file"]
KEPT = {p: f"canceled · 1 of 2 {'speakers' if p == 'label track' else 'tracks'} transcribed, kept for a retry" for p in PLACES}


@pytest.mark.parametrize("where", PLACES)
@pytest.mark.parametrize("model", ["whisper", "beside whisper"])
def test_a_cancel_during_speech_detection(run, rig, monkeypatch, where, model):
    if model == "whisper":
        ms.set_active_whisper("large-v3")
        monkeypatch.setattr(t, "_load_model", lambda *a: _Pipe(run.vad))
        monkeypatch.setattr(t, "_listen", lambda *a: {})
    run.detector.slow = {2}                                        # the second track's
    run(where)
    _until(lambda: run.detector.groups > 2)
    began, at = time.monotonic(), run.detector.groups
    run.cancel()
    assert run.ended() == ("canceled", KEPT[where], None)
    assert time.monotonic() - began < 2 and run.detector.groups - at < 60
    run.detector.slow = set()                                      # again: the first track from the cache, the other afresh
    before = run.detector.calls
    run(where)
    assert run.ended()[0] == "done" and run.detector.calls == before + 1


@pytest.mark.parametrize("where", PLACES)
def test_a_cancel_ends_the_worker_that_writes(run, rig, monkeypatch, where):
    """The stand-in engine takes 30 s for a piece that starts with 0.5."""
    writing, workers, slow = [], [], [2]
    real = engines.EngineModel.transcribe

    def text(self, pieces, *a, **kw):
        writing.append(1)
        workers.append(self.proc)
        if len(writing) in slow:
            pieces = [{**p, "audio": np.full(SR, 0.5, dtype=np.float32)} for p in pieces]
        return real(self, pieces, *a, **kw)

    monkeypatch.setattr(engines.EngineModel, "transcribe", text)
    run(where)
    _until(lambda: len(writing) == 2)
    began = time.monotonic()
    run.cancel()
    assert run.ended() == ("canceled", KEPT[where], None) and time.monotonic() - began < 3
    assert workers[0].poll() is not None and engines.loaded() is None
    run(where)                                                     # the next run loads it again
    assert run.ended()[0] == "done"
    assert workers[2] is not workers[1] and engines.loaded() is not None
    assert not any(th.name == "cancel-watch" for th in threading.enumerate())


def test_a_cancel_while_the_worker_loads(run, rig, monkeypatch):
    ask = engines.EngineModel._ask
    loading, slow = threading.Event(), [True]

    def asked(self, msg, raw=b""):
        if msg["cmd"] == "load" and slow and slow.pop():
            loading.set()                                          # a load the card holds up: no answer comes
            return self._read()
        return ask(self, msg, raw)

    monkeypatch.setattr(engines.EngineModel, "_ask", asked)
    run("transcribe")
    assert loading.wait(5)
    run.cancel()
    assert run.ended() == ("canceled", "canceled", None)
    run("transcribe")
    assert run.ended()[0] == "done"


def test_a_worker_that_fails_by_itself_still_fails_the_run(run, rig, monkeypatch):
    real = engines.EngineModel.transcribe
    dies = [{"start": 0.0, "end": 1.0, "audio": np.full(SR, 0.25, dtype=np.float32)}]      # exit code 3
    monkeypatch.setattr(engines.EngineModel, "transcribe", lambda self, pieces, *a, **kw: real(self, dies, *a, **kw))
    run("transcribe")
    status, _, error = run.ended()
    assert status == "error" and "stopped unexpectedly (exit code 3)" in error


def test_label_track_with_whisper_stops_at_the_next_stretch_of_text(run, rig, monkeypatch):
    ms.set_active_whisper("large-v3")
    pieces, go = [], threading.Event()
    monkeypatch.setattr(t, "_load_model", lambda *a: _Pipe(run.vad, lambda: pieces.append(1) or len(pieces) < 5 or go.wait(5)))
    monkeypatch.setattr(t, "_listen", lambda *a: {})
    run("label track")
    _until(lambda: len(pieces) == 5)                               # the second speaker's second of three
    run.cancel()
    go.set()
    assert run.ended() == ("canceled", KEPT["label track"], None) and len(pieces) == 5


def test_canceling_a_run_that_waits_leaves_the_worker_to_the_run_that_uses_it(run, rig, client, two_stream_file, monkeypatch):
    real, go, writing = engines.EngineModel.transcribe, threading.Event(), threading.Event()
    monkeypatch.setattr(engines.EngineModel, "transcribe",
                        lambda self, *a, **kw: writing.set() or go.wait(8) and real(self, *a, **kw))
    run("transcribe")
    assert writing.wait(5)
    first, worker = run.at, engines.loaded()
    f = _add(client, two_stream_file)[0]
    other = client.post("/api/transcribe", json={"language": "es", "sources": [
        {"file_id": f["file_id"], "tracks": f["source"]["tracks"]}]}).json()["job_id"]
    _until(lambda: "waiting" in client.get(f"/api/progress/{other}").json()["message"])
    client.post(f"/api/cancel/{other}")
    _until(lambda: client.get(f"/api/progress/{other}").json()["status"] == "canceled")
    time.sleep(engines.WATCH_EVERY_S * 2)
    assert engines.loaded() is worker
    go.set()
    _until(lambda: client.get(first).json()["status"] == "done")


def test_a_pause_still_waits_for_the_end_of_the_track(run, rig, client, monkeypatch):
    run.detector.slow = {1}
    run("transcribe")
    _until(lambda: run.detector.groups > 2)
    client.post(run.stop.replace("cancel", "pause"))
    at = run.detector.groups
    _until(lambda: run.detector.groups > at + 10)                  # speech detection goes on
    assert not client.get(run.at).json()["gpu_freed"]
    run.detector.slow = set()
    _until(lambda: client.get(run.at).json()["gpu_freed"])
    client.post(run.stop.replace("cancel", "resume"))
    assert run.ended()[0] == "done"
