"""A transcription with a speech model beside Whisper in use: the language rules (speech_plan, a pure
function), the engine branch of transcribe_track, the fallback to Whisper large-v3, CAMÕES for European
Portuguese, the order in which models leave and enter the card, the cache, the per-track "model" field
through merge and Label Track, and every unload path ending the worker. The worker runs the stand-in
engine (tests/standin_engine.py); Whisper, voice detection and word timing are stubbed: no card."""

import collections

import numpy as np
import pytest
import whisperx

from app import diarize, engines, modelstore as ms, transcribe
from app.cache import Cache
from app.merge import merge
from app.models import MergedOutput
from tests.test_engines import STANDIN, _gone

REV = ms.ENGINE_MODELS["parakeet-ultra"]["revision"]


# --- the language rules ------------------------------------------------------------------------------

@pytest.mark.parametrize("in_use, language, plan", [
    # Whisper in use: exactly as before
    ("whisper:large-v3", None, {"detect": "large-v3"}),
    ("whisper:medium", None, {"detect": "medium"}),
    ("whisper:distil-large-v3.5", None, {"language": "en"}),                  # English only: assumed
    ("whisper:large-v3", "sv", {"model": "whisper:large-v3", "note": None}),
    ("whisper:large-v3", "pt-BR", {"model": "whisper:large-v3", "note": None}),
    ("whisper:large-v3", "pt-PT", {"model": "whisper:large-v3", "note": None}),
    ("whisper:medium", "pt-PT", {"model": "whisper:large-v3", "note": None}),   # the Portugal model, large-v3 by default
    ("whisper:small.en", "de", {"model": "whisper:small.en", "note": None}),  # refused later, as before
    # a model beside Whisper: Whisper large-v3 checks the language
    ("speech:parakeet-ultra", None, {"detect": "large-v3"}),
    ("speech:phonon-2.5", None, {"detect": "large-v3"}),
    ("speech:canary-qwen-2.5b", None, {"language": "en"}),                    # English only: assumed
    ("speech:parakeet-unified-en-0.6b", None, {"language": "en"}),
    # a language it lists: it writes the text, and the line names it
    ("speech:parakeet-ultra", "es", {"model": "speech:parakeet-ultra", "note": "Parakeet Ultra"}),
    ("speech:cohere-transcribe", "pt", {"model": "speech:cohere-transcribe", "note": "Cohere Transcribe"}),
    ("speech:cohere-transcribe", "pt-BR", {"model": "speech:cohere-transcribe", "note": "Cohere Transcribe"}),
    ("speech:canary-qwen-2.5b", "en", {"model": "speech:canary-qwen-2.5b", "note": "Canary-Qwen 2.5B"}),
    # a language it doesn't list: Whisper large-v3, and the line says so
    ("speech:cohere-transcribe", "sv", {"model": "whisper:large-v3",
                                        "note": "Cohere Transcribe doesn't cover Swedish: using Whisper large-v3"}),
    ("speech:granite-4.1-2b", "pt", {"model": "whisper:large-v3",                  # Granite: no Portuguese
                                     "note": "Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3"}),
    ("speech:granite-4.1-2b", "pt-BR", {"model": "whisper:large-v3",
                                        "note": "Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3"}),
    ("speech:canary-180m-flash", "it", {"model": "whisper:large-v3",
                                        "note": "Canary 180M Flash doesn't cover Italian: using Whisper large-v3"}),
    ("speech:canary-qwen-2.5b", "de", {"model": "whisper:large-v3",
                                       "note": "Canary-Qwen 2.5B doesn't cover German: using Whisper large-v3"}),
    # European Portuguese: the Portugal model (large-v3 by default), whatever is in use
    ("speech:parakeet-ultra", "pt-PT", {"model": "whisper:large-v3", "note": "using Whisper large-v3 for European Portuguese"}),
    ("speech:granite-4.1-2b", "pt-PT", {"model": "whisper:large-v3", "note": "using Whisper large-v3 for European Portuguese"}),
    ("speech:canary-qwen-2.5b", "pt-PT", {"model": "whisper:large-v3", "note": "using Whisper large-v3 for European Portuguese"}),
])
def test_speech_plan(in_use, language, plan):
    assert transcribe.speech_plan(in_use, language) == plan


def test_speech_plan_uses_the_camoes_on_disk():
    assert transcribe.speech_plan("speech:parakeet-ultra", "pt-PT", "camoes") == {
        "model": "whisper:camoes", "note": "using CAMÕES for European Portuguese"}
    assert transcribe.speech_plan("speech:parakeet-ultra", "pt-PT", "camoes-int8") == {
        "model": "whisper:camoes-int8", "note": "using CAMÕES compressed for European Portuguese"}
    assert transcribe.speech_plan("whisper:large-v3", "pt-PT", "camoes-int8") == {
        "model": "whisper:camoes-int8", "note": None}


# --- transcribe_track with a model beside Whisper in use ----------------------------------------------

class _Whisper:
    def __init__(self, name):
        self.name = name

    def transcribe(self, audio, batch_size, language):
        return {"language": language, "segments": [{"start": 0.0, "end": 1.0, "text": f" whisper {self.name}"}]}

    def __call__(self, inputs, *a, **k):              # _transcribe_counted hooks the progress here
        return iter(())


class _Loader:
    """Stands in for transcribe._load_model: one Whisper model at a time, each load and drop logged."""

    def __init__(self, events):
        self.events, self.size, self.calls = events, 0, []

    def __call__(self, name, *a):
        self.calls.append((name, *a))
        if transcribe._whisper_name != name:
            self.events.append(f"load {name}")
        transcribe._whisper_name, self.size = name, 1
        return _Whisper(name)

    def cache_clear(self):
        if self.size:
            self.events.append(f"drop {transcribe._whisper_name}")
        self.size = 0

    def cache_info(self):
        return collections.namedtuple("Info", "currsize")(self.size)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """transcribe_track with Parakeet Ultra in use, run by the real worker on the stand-in engine."""
    model_file = tmp_path / "standin-a.gguf"
    model_file.write_bytes(b"x")
    events, probs = [], {"en": 0.9}
    ms.set_active_speech("speech:parakeet-ultra")
    monkeypatch.setattr(ms, "ensure", lambda e: events.append(f"ensure {e.id}"))
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id != "whisper:camoes-int8")
    monkeypatch.setattr(whisperx, "load_audio", lambda p: np.full(32000, 0.1, dtype=np.float32))
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: dict(probs))
    monkeypatch.setattr(transcribe, "has_align_model", lambda lang: False)              # line timings only
    monkeypatch.setattr(transcribe, "_cut_pieces", lambda audio, device: [
        {"start": 0.0, "end": 1.0, "audio": audio[:16000]}, {"start": 1.5, "end": 2.0, "audio": audio[:8000]}])
    loader = _Loader(events)
    monkeypatch.setattr(transcribe, "_load_model", loader)
    monkeypatch.setattr(transcribe, "_release_loaded", lambda: None)
    monkeypatch.setattr(transcribe, "_whisper_name", None)
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 12.0)
    import torch
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)    # nothing to hand back to CUDA
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda: 0)
    real_load, real_unload = engines.load_model, engines.unload

    def load(key, file=None, engine=None, reserve_gb=engines.ALIGN_RESERVE_GB):
        if engines.loaded() is None:
            events.append(f"start worker {key}")
        return real_load(key, str(model_file), engine=STANDIN, reserve_gb=reserve_gb)

    def unload():
        was = real_unload()
        if was:
            events.append("end worker")
        return was

    monkeypatch.setattr(engines, "load_model", load)
    monkeypatch.setattr(engines, "unload", unload)
    yield type("Rig", (), {"events": events, "probs": probs, "loader": loader})
    real_unload()


def _track(tmp_path, notes=None, **kw):
    """transcribe_track on one track, with the notes its progress line got."""
    def fn(f, waiting=False, detected=None, aligning=False):
        if detected is not None and notes is not None:
            notes.append(detected)
    with transcribe.chunk_progress(fn):
        return transcribe.transcribe_track(tmp_path / "x.wav", **kw)


def test_engine_model_writes_the_text_and_large_v3_checks_the_language(rig, tmp_path):
    notes = []
    out = _track(tmp_path, notes)
    assert out["model"] == "speech:parakeet-ultra" and out["language"] == "en"
    assert out["language_probability"] == 0.9 and "word_timing" not in out
    # the stand-in writes "<file> <samples> <language>": the worker got WhisperX's pieces and English
    assert [(s["start"], s["end"], s["text"]) for s in out["segments"]] == [
        (0.0, 1.0, "standin-a.gguf 16000 en"), (1.5, 2.0, "standin-a.gguf 8000 en")]
    assert notes == ["English 90%", "Parakeet Ultra"]
    # the checker is downloaded if missing, and off the card before the worker starts
    assert rig.events == ["ensure whisper:large-v3", "load large-v3", "drop large-v3",
                          "ensure speech:parakeet-ultra", "start worker parakeet-ultra"]
    assert transcribe.models_on_gpu()["speech"] and engines.loaded() is not None

    rig.events.clear()                                     # a language set: no check, the worker stays
    _track(tmp_path, language="es")
    assert rig.events == ["ensure speech:parakeet-ultra"]
    rig.events.clear()                                     # Auto-detect again: the worker ends first
    _track(tmp_path)
    assert rig.events == ["end worker", "ensure whisper:large-v3", "load large-v3", "drop large-v3",
                          "ensure speech:parakeet-ultra", "start worker parakeet-ultra"]


def test_english_only_engine_model_assumes_english(rig, tmp_path):
    ms.set_active_speech("speech:canary-qwen-2.5b")
    out = _track(tmp_path)
    assert out["language"] == "en" and "language_probability" not in out
    assert out["model"] == "speech:canary-qwen-2.5b"
    assert not any(e.startswith("load ") for e in rig.events)   # no Whisper model at all


def test_a_language_the_model_doesnt_cover_uses_large_v3(rig, tmp_path):
    ms.set_active_speech("speech:granite-4.1-2b")
    notes = []
    out = _track(tmp_path, notes, language="pt")
    assert out["model"] == "whisper:large-v3" and out["segments"][0]["text"] == " whisper large-v3"
    assert notes == ["Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3"]
    assert rig.events == ["ensure whisper:large-v3", "load large-v3"]   # downloaded if missing; no worker


def test_european_portuguese_uses_the_portugal_model_whatever_is_in_use(rig, tmp_path):
    notes = []
    out = _track(tmp_path, notes, language="pt-PT")          # large-v3 by default
    assert out["model"] == "whisper:large-v3" and out["language"] == "pt-PT"
    assert notes == ["using Whisper large-v3 for European Portuguese"]
    ms.set_pt_model("camoes")
    notes = []
    out = _track(tmp_path, notes, language="pt-PT")
    assert out["model"] == "whisper:camoes" and out["language"] == "pt-PT"
    assert notes == ["using CAMÕES for European Portuguese"]
    rig.probs.clear()
    rig.probs["pt"] = 0.95
    ms.set_pt_default("pt-PT")                               # Auto-detect with the Portugal default
    assert _track(tmp_path)["model"] == "whisper:camoes"
    ms.set_pt_model("large-v3")
    assert _track(tmp_path)["model"] == "whisper:large-v3"
    ms.set_pt_default("pt-BR")                               # Brazilian: the model in use lists Portuguese
    out = _track(tmp_path)
    assert out["model"] == "speech:parakeet-ultra" and out["language"] == "pt-BR"


def test_the_worker_and_other_whisper_models_never_share_the_card(rig, tmp_path):
    """English, then pt-PT, then a language the model doesn't cover, then English: the worker ends
    before CAMÕES or large-v3 loads, and they are unloaded before the worker starts again. The
    language checker, large-v3, is no exception."""
    ms.set_pt_model("camoes")
    seen = lambda: [e for e in rig.events if not e.startswith("ensure")]
    _track(tmp_path)                                         # English, Auto-detect
    assert seen() == ["load large-v3", "drop large-v3", "start worker parakeet-ultra"]
    rig.events.clear()
    _track(tmp_path, language="pt-PT")
    assert seen() == ["end worker", "load camoes"]
    rig.events.clear()
    _track(tmp_path, language="ja")                          # not one of Parakeet Ultra's languages
    assert seen() == ["load large-v3"]
    rig.events.clear()
    out = _track(tmp_path, language="en")
    assert seen() == ["drop large-v3", "start worker parakeet-ultra"]
    assert out["model"] == "speech:parakeet-ultra"
    rig.events.clear()
    _track(tmp_path)                                         # Auto-detect: the checker never sits beside the worker
    assert seen() == ["end worker", "load large-v3", "drop large-v3", "start worker parakeet-ultra"]


def test_a_fallback_track_reuses_the_loaded_checker(rig, tmp_path):
    """Auto-detect finds a language the model in use doesn't cover: large-v3, loaded for the check,
    writes the text without loading again (the same _load_model arguments, so the same cached model)."""
    ms.set_active_speech("speech:granite-4.1-2b")
    rig.probs.clear()
    rig.probs["pt"] = 0.97
    notes = []
    out = _track(tmp_path, notes)
    assert out["model"] == "whisper:large-v3" and out["language"] == "pt"
    assert notes == ["Portuguese 97%", "Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3"]
    assert [e for e in rig.events if not e.startswith("ensure")] == ["load large-v3"]
    assert len(rig.loader.calls) == 2 and rig.loader.calls[0] == rig.loader.calls[1]


def test_whisper_in_use_ends_a_worker_left_running(rig, tmp_path):
    _track(tmp_path, language="en")
    ms.set_active_whisper("medium")
    rig.events.clear()
    out = _track(tmp_path, language="en")
    assert out["model"] == "whisper:medium" and engines.loaded() is None
    assert [e for e in rig.events if not e.startswith("ensure")] == ["end worker", "load medium"]


def test_cache_key_is_the_model_in_use_and_the_result_keeps_the_model_that_wrote_it(rig, tmp_path, monkeypatch):
    keys = []
    real_key = transcribe.cache_key
    monkeypatch.setattr(transcribe, "cache_key", lambda *a: keys.append(a[1:]) or real_key(*a))
    (tmp_path / "x.wav").write_bytes(b"audio")
    cache = Cache(tmp_path / "cache")
    ms.set_active_speech("speech:granite-4.1-2b")
    granite = f"speech:granite-4.1-2b@{ms.ENGINE_MODELS['granite-4.1-2b']['revision']}"
    first = _track(tmp_path, language="pt", cache=cache)
    assert keys[-1] == (granite, "none", "pt")               # the model in use, not the fallback
    rig.events.clear()
    again = _track(tmp_path, language="pt", cache=cache)      # reused: still says large-v3 wrote it
    assert again == first and again["model"] == "whisper:large-v3" and rig.events == []
    _track(tmp_path, cache=cache)                             # Auto-detect: its steer, as before
    assert keys[-1] == (granite, "wav2vec2", None)
    ms.set_my_languages(["en", "pt"])
    _track(tmp_path, cache=cache)
    assert keys[-1] == (granite, "wav2vec2", "auto:en,pt")
    ms.set_active_speech("speech:parakeet-ultra")
    _track(tmp_path, language="en", word_timing=False, cache=cache)
    assert keys[-1] == (f"speech:parakeet-ultra@{REV}", "no-words", "en")


def test_a_cancel_mid_run_ends_the_worker(rig, tmp_path):
    class Stop(Exception):
        pass

    def fn(f, waiting=False, detected=None, aligning=False):
        if f > 0 and not detected:
            raise Stop()                                      # what a job's checkpoint does on Cancel
    with transcribe.chunk_progress(fn), pytest.raises(Stop):
        transcribe.transcribe_track(tmp_path / "x.wav", language="en")
    assert engines.loaded() is None and "end worker" in rig.events


# --- unload paths --------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["free", "unload_models", "release_models"])
def test_every_unload_path_ends_the_worker(rig, tmp_path, path, monkeypatch):
    _track(tmp_path, language="en")
    pid = engines.loaded().pid
    assert transcribe.models_on_gpu() == {"speech": True, "word_timing": False}
    if path == "free":
        transcribe._free_models()
    elif path == "unload_models":                             # Pause, use_model
        transcribe.unload_models()
    else:                                                     # release-gpu
        assert transcribe.release_models() == {"speech": True, "word_timing": False}
    assert engines.loaded() is None and _gone(pid)
    assert transcribe.models_on_gpu() == {"speech": False, "word_timing": False}


def test_release_gpu_route_ends_the_worker(rig, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    _track(tmp_path, language="en")
    pid = engines.loaded().pid
    monkeypatch.setattr(transcribe, "_own_gpu_mb", lambda: 400)
    monkeypatch.setattr("app.engine_worker.process_gpu_mib", lambda p: {"dedicated_mib": 900 if p == pid else 0})
    client = TestClient(create_app())
    assert client.get("/api/gpu").json()["gpu_memory_mb"] == 1300            # server plus its worker
    r = client.post("/api/gpu/release").json()
    assert (r["released"], r["unloaded"], r["gpu_memory_mb_before"], r["gpu_memory_mb_after"]) == (
        True, ["speech"], 1300, 400)
    assert _gone(pid)


def test_gpu_memory_is_the_servers_alone_without_a_worker(monkeypatch):
    monkeypatch.setattr(transcribe, "_own_gpu_mb", lambda: 400)
    assert engines.loaded() is None and transcribe.gpu_memory_mb() == 400
    monkeypatch.setattr(transcribe, "_own_gpu_mb", lambda: None)
    assert transcribe.gpu_memory_mb() is None


def test_pause_frees_the_worker_and_resume_starts_it_again(rig, tmp_path):
    from app.jobs import JobRegistry, JobStatus
    import threading
    import time
    gate, pids = threading.Event(), []

    def work(progress):
        for k in range(2):
            with transcribe.chunk_progress(lambda f, **kw: None):
                transcribe.transcribe_track(tmp_path / "x.wav", language="en")
            pids.append(engines.loaded().pid)
            if k == 0:
                gate.wait(5)
            progress(0.5 * (k + 1), "next")                   # the checkpoint where a pause parks
        return MergedOutput()

    reg = JobRegistry()
    job = reg.create()
    reg.run(job, work, on_pause=transcribe.unload_models)
    deadline = time.time() + 10
    while not pids and time.time() < deadline:
        time.sleep(0.02)
    job.pause()
    gate.set()
    while not job.gpu_freed and time.time() < deadline:
        time.sleep(0.02)
    assert job.gpu_freed and engines.loaded() is None and _gone(pids[0])   # paused: no worker
    job.resume()
    while job.status is not JobStatus.DONE and time.time() < deadline:
        time.sleep(0.02)
    assert job.status is JobStatus.DONE and pids[1] != pids[0]             # a new worker after Resume


# --- the "model" field through merge and Label Track ------------------------------------------------------

def test_model_field_goes_through_merge():
    outs = [{"language": "en", "model": "speech:parakeet-ultra", "segments": [{"start": 0, "end": 1, "text": "hi"}]},
            {"language": "pt", "model": "whisper:large-v3", "segments": [{"start": 2, "end": 3, "text": "olá"}]},
            {"language": "en", "segments": [{"start": 4, "end": 5, "text": "old"}]}]          # an older cached result
    m = merge(outs, ["A", "B", "C"], [0, 0, 0])
    assert [t.model for t in m.languages] == ["speech:parakeet-ultra", "whisper:large-v3", None]
    dumped = m.model_dump()["languages"]
    assert dumped[0]["model"] == "speech:parakeet-ultra" and "model" not in dumped[2]   # unknown: left out
    assert MergedOutput.model_validate(m.model_dump()).languages[1].model == "whisper:large-v3"


def test_model_field_goes_through_label_track(tmp_path):
    import soundfile as sf
    wav = tmp_path / "t.wav"
    sf.write(str(wav), np.zeros(16000 * 4, dtype=np.float32), 16000)
    lines = []

    def fn(path):
        transcribe._chunk.fn(0.0, detected="English 90%")
        transcribe._chunk.fn(0.0, detected="Parakeet Ultra")
        return {"language": "en", "language_probability": 0.9, "model": "speech:parakeet-ultra",
                "segments": [{"start": 0.1, "end": 0.5, "text": "hi", "words": []}]}

    m = diarize.transcribe_regions(wav, {"A": [(0.0, 1.0)]}, fn, progress=lambda f, msg, *_: lines.append(msg))
    assert m.languages[0].model == "speech:parakeet-ultra" and m.languages[0].confidence == 0.9
    assert lines[-1] == "transcribing A (1/1) · English 90% · Parakeet Ultra"   # both notes stay on the line


def test_get_transcript_lists_each_tracks_model(tmp_path):
    import json
    import actions
    m = merge([{"language": "en", "model": "speech:parakeet-ultra", "segments": [{"start": 0, "end": 1, "text": "hi"}]},
               {"language": "pt-PT", "model": "whisper:camoes", "segments": [{"start": 2, "end": 3, "text": "olá"}]}],
              ["Host", "Guest"], [0, 0])
    f = tmp_path / "t.json"
    f.write_text(json.dumps(m.model_dump()), "utf-8")
    t = actions.get_transcript(str(f))
    assert t["tracks"] == [{"speaker": "Host", "language": "en", "model": "speech:parakeet-ultra"},
                           {"speaker": "Guest", "language": "pt-PT", "model": "whisper:camoes"}]
    assert [x["text"] for x in t["lines"]] == ["hi", "olá"]
    old = merge([{"language": "en", "segments": [{"start": 0, "end": 1, "text": "hi"}]}], ["Host"], [0])
    f.write_text(json.dumps(old.model_dump()), "utf-8")
    assert "tracks" not in actions.get_transcript(str(f))          # an older transcript: as before


def test_a_lazy_module_that_cant_import_doesnt_break_a_model_load(monkeypatch):
    """inspect reads __file__ on every module in sys.modules when Lightning loads a checkpoint; a
    speechbrain lazy module whose package is missing (k2) failed that read on Windows. The guard stays on
    after the test, as in the app: importing speechbrain here leaves its lazy modules for the tests that follow."""
    import inspect
    import sys
    from speechbrain.utils.importutils import LazyModule
    monkeypatch.setitem(sys.modules, "wm_test_lazy", LazyModule("wm_test_lazy", "wm_no_such_package", None))
    transcribe._guard_lazy_modules()
    assert not hasattr(sys.modules["wm_test_lazy"], "__file__")
    assert inspect.getmodule(test_speech_plan) is sys.modules[__name__]    # the full scan runs through
    with pytest.raises(ImportError):                                       # anything else still imports
        sys.modules["wm_test_lazy"].something


def test_a_cancel_during_word_timing_ends_the_worker(rig, tmp_path, monkeypatch):
    """Cancel while the word-timing model downloads, after the engine wrote the text: the worker ends."""
    class Stop(Exception):
        pass

    def ensure(e):
        if e.kind == "align":
            raise Stop()                                      # the download's checkpoint on Cancel
    monkeypatch.setattr(ms, "ensure", ensure)
    monkeypatch.setattr(transcribe, "has_align_model", lambda lang: True)
    monkeypatch.setattr(ms, "align_entry", lambda lang: ms.ModelEntry(f"align:{lang}", "align", "x", 378))
    with pytest.raises(Stop):
        _track(tmp_path, language="de")
    assert engines.loaded() is None and "end worker" in rig.events


def test_a_cancel_while_waiting_for_the_turn_leaves_the_other_runs_worker(rig, tmp_path):
    _track(tmp_path, language="en")                           # the worker another run is using
    pid = engines.loaded().pid

    class Stop(Exception):
        pass

    def fn(f, waiting=False, detected=None, aligning=False):
        if waiting:
            raise Stop()                                      # Cancel while waiting for the GPU
    transcribe.GPU_TURN.acquire()
    try:
        with transcribe.chunk_progress(fn), pytest.raises(Stop):
            transcribe.transcribe_track(tmp_path / "x.wav", language="en")
    finally:
        transcribe.GPU_TURN.release()
    assert engines.loaded() is not None and engines.loaded().pid == pid


def test_status_counts_the_worker_while_the_model_loads(rig, tmp_path, monkeypatch):
    seen = []
    real_load = engines.EngineModel.load

    def load(self, reserve_gb=engines.ALIGN_RESERVE_GB, started=None):
        out = real_load(self, reserve_gb, started)
        seen.append((engines.loaded() is self, transcribe.models_on_gpu()["speech"]))
        return out
    monkeypatch.setattr(engines.EngineModel, "load", load)
    _track(tmp_path, language="en")
    assert seen == [(True, True)]                             # before load_model returned


def test_a_worker_that_fails_to_load_is_not_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 0.5)          # nothing fits
    with pytest.raises(engines.EngineMemoryError):
        engines.load_model("parakeet-ultra", str(tmp_path / "x.gguf"), engine=STANDIN)
    assert engines._current is None and engines.loaded() is None
