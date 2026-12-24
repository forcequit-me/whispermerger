"""The room kept on the graphics card for the word-timing model when a batch size is fitted: kept only for
a run with word timing on, for Whisper models and for the models beside Whisper alike. A model fitted
without that room is fitted again (Whisper: loaded again; beside Whisper: a new worker) before a track
with word timing on uses it, when the room would change its batch. No card: Whisper is a stand-in
object, and the worker runs the stand-in engine."""

import pytest
import torch
import whisperx

from app import engines, modelstore as ms, transcribe as t
from app.engines import EngineMemoryError
from tests.test_engine_pipeline import _track, rig  # noqa: F401  (rig is a fixture)
from tests.test_engines import STANDIN, _gone


# --- Whisper ------------------------------------------------------------------------------------------

def test_whisper_batch_keeps_word_timing_room_only_when_on(monkeypatch):
    """Figures measured with large-v3 loaded on a 12 GB card (see test_batch_size_fits_free_vram)."""
    card = lambda free: monkeypatch.setattr(t, "_card_free_gb", lambda: free)
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 0)    # no word-timing model on the card
    card(7.32)
    assert t._fit_batch(16) == 14                       # room kept for the word-timing model
    assert t._fit_batch(16, word_timing=False) == 16    # none kept: the cap
    card(4.1)                                           # another program holds 3 GB
    assert t._fit_batch(16) == 5
    assert t._fit_batch(16, word_timing=False) == 9
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 1.3e9)   # one already on the card
    card(6.0)
    assert t._fit_batch(16) == t._fit_batch(16, word_timing=False) == 14


@pytest.fixture
def whisper(monkeypatch):
    """_load_model with WhisperX's loader stood in; the card reads `free` GB free. Each load is logged."""
    loads = []

    class CT2:                                          # ctranslate2.models.Whisper
        model_is_loaded = True
        n_mels = 80
        def unload_model(self): self.model_is_loaded = False
        def load_model(self): self.model_is_loaded = True

    class FW:                                           # faster-whisper's model
        def __init__(self, name):
            self.name, self.model, self.feat_kwargs = name, CT2(), {"feature_size": 80}

    def fake_load(name, device, compute_type=None, model=None, local_files_only=False):
        loads.append(name)
        return type("Pipe", (), {"model": model or FW(name)})()

    card = {"free": 7.32}
    monkeypatch.setattr(whisperx, "load_model", fake_load)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 0)
    monkeypatch.setattr(t, "_card_free_gb", lambda: card["free"])
    monkeypatch.setattr(t, "_kept", {}, raising=False)
    monkeypatch.setattr(t, "_kept_from", {}, raising=False)
    monkeypatch.setattr(t, "_loaded", [])
    monkeypatch.setattr(t, "_whisper_name", None)
    t._load_model.cache_clear()
    yield type("Rig", (), {"loads": loads, "card": card})
    t._load_model.cache_clear()


def test_whisper_loaded_without_word_timing_loads_again_when_it_comes_on(whisper):
    """A model kept loaded after a run without word timing (Ingest's), then a run with it (a Transcribe
    job, Label Track, a batch's next project): loaded again with the room kept, so the word-timing
    model never lands on a card the bigger batch has already filled."""
    plain = t._load_whisper("tiny", "float16", "cuda", word_timing=False)
    assert plain.fit_batch == 16
    assert t._load_whisper("tiny", "float16", "cuda", word_timing=False) is plain   # the next such run
    words = t._load_whisper("tiny", "float16", "cuda", word_timing=True)
    assert words is not plain and words.fit_batch == 14
    assert words.model is plain.model                   # the same model object, its weights read back
    assert whisper.loads == ["tiny", "tiny"]
    # Word timing off again: the model stays, and so does the room (the word-timing model is on the card now)
    assert t._load_whisper("tiny", "float16", "cuda", word_timing=False) is words and words.fit_batch == 14
    assert whisper.loads == ["tiny", "tiny"]


def test_whisper_not_loaded_again_when_the_room_changes_nothing(whisper):
    whisper.card["free"] = 12.0                         # 16 fits either way
    plain = t._load_whisper("tiny", "float16", "cuda", word_timing=False)
    assert t._load_whisper("tiny", "float16", "cuda", word_timing=True) is plain
    assert plain.fit_batch == 16 and whisper.loads == ["tiny"]


def test_whisper_loaded_for_word_timing_keeps_the_room(whisper):
    pipe = t._load_whisper("tiny", "float16", "cuda", word_timing=True)
    assert pipe.fit_batch == 14
    assert t._load_whisper("tiny", "float16", "cuda", word_timing=False) is pipe and pipe.fit_batch == 14


def test_benchmark_whisper_loads_keep_the_room(whisper):
    """The Benchmark (and anything else calling _load_model directly) fits as before: room kept."""
    assert t._load_model("tiny", "float16", "cuda").fit_batch == 14


# --- models beside Whisper ----------------------------------------------------------------------------

@pytest.fixture
def model_file(tmp_path):
    f = tmp_path / "standin-a.gguf"
    f.write_bytes(b"x")
    return f


def test_engine_fit_without_word_timing_room():
    # Parakeet Ultra needs 1.53 GB at batch 1, 1.95 at 4, 2.53 at 8
    assert engines.fit_batch("parakeet-ultra", 3.0, reserve_gb=0) == 8
    assert engines.fit_batch("parakeet-ultra", 3.0) == 1
    with pytest.raises(EngineMemoryError, match=r"needs about 2\.83 GB free on the graphics card, 2\.00 GB is free"):
        engines.fit_batch("parakeet-ultra", 2.0)
    assert engines.fit_batch("parakeet-ultra", 2.0, reserve_gb=0) == 4
    with pytest.raises(EngineMemoryError, match=r"needs about 1\.53 GB free on the graphics card, 1\.00 GB is free"):
        engines.fit_batch("parakeet-ultra", 1.0, reserve_gb=0)


def test_engine_worker_fitted_without_the_room_starts_again_when_word_timing_comes_on(model_file, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 3.0)
    said, log = [], engines.serverlog.log
    monkeypatch.setattr(engines.serverlog, "log", lambda source, message, *a, **k: (
        said.append(message) if "loading again" in message else None, log(source, message, *a, **k)))
    try:
        plain = engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=0)
        assert plain.batch == 8
        assert engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=0) is plain
        words = engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=1.3)
        assert words is not plain and words.batch == 1 and words.alive
        assert _gone(plain.pid)
        assert said == ["parakeet-ultra: loading again with room for word timing (batch size 8 was fitted without it)"]
        # off again: the worker stays as it is
        assert engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=0) is words
        assert len(said) == 1
    finally:
        engines.unload()


def test_engine_worker_kept_when_the_room_changes_nothing(model_file, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 12.0)
    try:
        plain = engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=0)
        assert engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=1.3) is plain
        assert plain.batch == 8
    finally:
        engines.unload()


def test_engine_worker_refused_when_word_timing_comes_on_and_the_room_isnt_there(model_file, monkeypatch):
    frees = iter([2.0, 2.0])                            # at the first start, then at the second
    monkeypatch.setattr(engines, "_card_free_gb", lambda: next(frees))
    try:
        plain = engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=0)
        assert plain.batch == 4
        with pytest.raises(EngineMemoryError, match=r"^Parakeet Ultra needs about 2\.83 GB free on the graphics "
                                                    r"card, 2\.00 GB is free; close other programs using it$"):
            engines.load_model("parakeet-ultra", str(model_file), engine=STANDIN, reserve_gb=1.3)
        assert _gone(plain.pid) and engines.loaded() is None
    finally:
        engines.unload()


# --- transcribe_track: the run's word timing reaches the fitting --------------------------------------

def test_track_without_word_timing_keeps_no_room_beside_the_engine_model(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 3.0)
    _track(tmp_path, language="en", word_timing=False)
    plain = engines.loaded()
    assert plain.batch == 8
    _track(tmp_path, language="en", word_timing=False)
    assert engines.loaded() is plain                    # the next run without it: same worker
    _track(tmp_path, language="en")                     # word timing on: a new worker, room kept
    words = engines.loaded()
    assert words is not plain and words.batch == 1 and _gone(plain.pid)
    _track(tmp_path, language="en", word_timing=False)
    assert engines.loaded() is words


def test_refusal_names_the_memory_that_run_needs(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 1.0)
    with pytest.raises(EngineMemoryError, match=r"needs about 1\.53 GB free on the graphics card, 1\.00 GB is free"):
        _track(tmp_path, language="en", word_timing=False)
    with pytest.raises(EngineMemoryError, match=r"needs about 2\.83 GB free on the graphics card, 1\.00 GB is free"):
        _track(tmp_path, language="en")
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 2.0)
    assert _track(tmp_path, language="en", word_timing=False)["word_timing"] is False   # fits without the room


def test_track_word_timing_reaches_every_whisper_load(rig, tmp_path, monkeypatch):
    """The language check, the text from large-v3 beside a model that doesn't cover the language, and
    large-v3's punctuation for a Portugal track: each load is fitted for the run's word timing."""
    seen = []
    real = t._load_whisper
    monkeypatch.setattr(t, "_load_whisper", lambda name, ct, dev, word_timing, report=True: seen.append((name, word_timing))
                        or real(name, ct, dev, word_timing))
    ms.set_active_speech("speech:granite-4.1-2b")
    rig.probs.clear()
    rig.probs["pt"] = 0.97
    _track(tmp_path, word_timing=False)                 # Auto-detect, then large-v3 writes Portuguese
    assert seen == [("large-v3", False), ("large-v3", False)]
    seen.clear()
    _track(tmp_path)
    assert seen == [("large-v3", True), ("large-v3", True)]
    seen.clear()
    ms.set_pt_punctuation(True)
    ms.set_pt_model("camoes")
    _track(tmp_path, language="pt-PT", word_timing=False)   # CAMÕES's words, large-v3's punctuation
    assert seen == [("camoes", False), ("large-v3", False)]
