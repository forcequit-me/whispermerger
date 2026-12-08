"""A downloaded model loads from its files with no request to Hugging Face; one not downloaded still
downloads. The libraries' own file look-up runs for real against a made-up model folder, with the
network replaced by a stub that records every request (no GPU, no network)."""

import pytest
import requests

from app import transcribe as t

HASH = "a" * 40


class Blocked(Exception):
    """Raised for every request, so a test that wants none fails at once (no retries, no waiting)."""


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """An empty Hugging Face model folder, Hugging Face online, and the requests made, in a list."""
    import huggingface_hub.constants as hc
    import transformers.utils.hub as th
    monkeypatch.setattr(hc, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(hc, "HF_HUB_OFFLINE", False)
    monkeypatch.setattr(th, "_is_offline_mode", False)
    tried = []

    def send(self, req, **kw):
        tried.append(f"{req.method} {req.url}")
        raise Blocked(req.url)

    monkeypatch.setattr(requests.Session, "send", send)
    return tmp_path, tried


def _downloaded(cache, repo: str, files: list[str]) -> None:
    """Lay a model out as a finished download leaves it."""
    root = cache / f"models--{repo.replace('/', '--')}"
    (root / "refs").mkdir(parents=True)
    (root / "refs" / "main").write_text(HASH)
    snap = root / "snapshots" / HASH
    snap.mkdir(parents=True)
    for f in files:
        (snap / f).write_text("{}")


def test_a_downloaded_speech_model_loads_without_asking_hugging_face(hub, monkeypatch):
    """With Hugging Face online, faster-whisper asked it for each model's current revision before
    reading the files (one request, 0.15 to 0.95 s per model): the first Benchmark after a start
    took ~10 s longer with 17 models than offline. A model not downloaded still downloads."""
    import torch
    import whisperx
    from faster_whisper.utils import download_model
    cache, tried = hub
    _downloaded(cache, "Systran/faster-whisper-tiny", ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"])
    read_from = []

    class CT2:
        model_is_loaded, n_mels = True, 80
        def unload_model(self): self.model_is_loaded = False

    def fake_load(name, device, compute_type=None, model=None, local_files_only=False, **kw):
        # what WhisperModel() does first: find the model's files (the real code, online)
        read_from.append(download_model(name, local_files_only=local_files_only))
        fw = type("FW", (), {"model": CT2(), "feat_kwargs": {"feature_size": 80}})()
        return type("Pipe", (), {"model": fw})()

    monkeypatch.setattr(whisperx, "load_model", fake_load)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(t, "_fit_batch", lambda cap, word_timing=True: cap)
    monkeypatch.setattr(t, "_kept", {})
    monkeypatch.setattr(t, "_loaded", [])
    t._load_model.cache_clear()
    try:
        t._load_model("tiny", "float16", "cuda")
        assert tried == []
        assert read_from == [str(cache / "models--Systran--faster-whisper-tiny" / "snapshots" / HASH)]
        with pytest.raises(Blocked):                   # not downloaded: it goes to Hugging Face, as before
            t._load_model("base", "float16", "cuda")
        assert tried and "Systran/faster-whisper-base" in tried[0]
    finally:
        t.unload_models()
        t._load_model.cache_clear()


def test_a_downloaded_word_timing_model_loads_without_asking_hugging_face(hub, monkeypatch):
    """By its repo name, transformers sent 18 to 21 requests online for the Portuguese word-timing
    model's small files alone (2.6 to 4.6 s), and retried each one for ~23 s with no connection.
    From its folder it sends none. English (a torchaudio file) and a model not downloaded: as before."""
    import whisperx
    from transformers.utils.hub import cached_file
    from whisperx.alignment import DEFAULT_ALIGN_MODELS_HF
    cache, tried = hub
    repo = DEFAULT_ALIGN_MODELS_HF["pt"]
    _downloaded(cache, repo, ["config.json", "vocab.json", "preprocessor_config.json", "model.safetensors"])
    asked = []

    def fake_load(language_code, device, model_name=None):
        asked.append(model_name)
        if language_code in DEFAULT_ALIGN_MODELS_HF:   # what from_pretrained does first (the real code)
            cached_file(model_name or DEFAULT_ALIGN_MODELS_HF[language_code], "config.json")
        return ("model", language_code)

    monkeypatch.setattr(whisperx, "load_align_model", fake_load)
    t._load_align.cache_clear()
    try:
        assert t._load_align("pt", "cpu") == ("model", "pt")
        assert tried == []
        assert asked == [str(cache / f"models--{repo.replace('/', '--')}" / "snapshots" / HASH)]
        t._load_align("en", "cpu")                     # torchaudio's file: no folder handed over
        assert asked[-1] is None and tried == []
        with pytest.raises(Exception):                 # Dutch, not downloaded: by its repo name, online
            t._load_align("nl", "cpu")
        assert asked[-1] is None and tried and DEFAULT_ALIGN_MODELS_HF["nl"] in tried[0]
    finally:
        t._load_align.cache_clear()
