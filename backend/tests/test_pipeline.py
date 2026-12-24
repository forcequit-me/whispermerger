"""Pipeline tests — real ffmpeg extraction + a synthetic transcribe stub (no GPU)."""

from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline


def _stub_transcribe(_audio_path: str) -> dict:
    # Canned WhisperX-shaped output; same for every track (path ignored).
    return {"segments": [{"start": 0.0, "end": 1.0, "text": "hello",
                          "words": [{"word": "hello", "start": 0.0, "end": 1.0}]}]}


def test_pipeline_mixed_track_counts_in_one_project(two_stream_file):
    # One project, files with differing track counts: a 2-track source then a 1-track source.
    two_track = InputSource(filename="multi.mkv", duration=4.0, sequence=0,
                            tracks=[Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")])
    one_track = InputSource(filename="solo.wav", duration=3.0, sequence=1,
                            tracks=[Track(track_index=0, speaker="C")])
    out = run_merge_pipeline(
        [PreparedSource(str(two_stream_file), two_track),
         PreparedSource(str(two_stream_file), one_track)],
        _stub_transcribe,
    )
    # 3 transcriptions (2 + 1); the 1-track file is offset by the first file's 4s duration
    assert sorted((s.speaker, s.start) for s in out.segments) == [("A", 0.0), ("B", 0.0), ("C", 4.0)]


def test_pipeline_extracts_transcribes_merges(two_stream_file):
    src = InputSource(
        filename=two_stream_file.name,
        duration=2.0,
        tracks=[Track(track_index=0, speaker="Speaker 1"), Track(track_index=1, speaker="Speaker 2")],
    )
    out = run_merge_pipeline([PreparedSource(str(two_stream_file), src)], _stub_transcribe)
    assert {s.speaker for s in out.segments} == {"Speaker 1", "Speaker 2"}
    assert len(out.sources) == 1


def test_pipeline_skips_unselected_tracks(two_stream_file):
    src = InputSource(
        filename=two_stream_file.name,
        duration=2.0,
        tracks=[Track(track_index=0, speaker="Speaker 1"),
                Track(track_index=1, speaker="Speaker 2", selected=False)],
    )
    out = run_merge_pipeline([PreparedSource(str(two_stream_file), src)], _stub_transcribe)
    assert {s.speaker for s in out.segments} == {"Speaker 1"}


def test_pipeline_cleans_temp_dirs(two_stream_file, monkeypatch):
    # Prefetch uses a per-run tmpdir with per-file subdirs — it must leave nothing behind.
    # The folders this run makes are recorded as it makes them: the system temp folder is shared
    # with every other run on the machine, so its contents say nothing about this one.
    import os
    from app import pipeline
    made, real_make_dir = [], pipeline.make_dir

    def recording_make_dir(prefix):
        made.append(real_make_dir(prefix))      # this run's tmpdir (its subdirs sit inside it)
        return made[-1]

    monkeypatch.setattr(pipeline, "make_dir", recording_make_dir)
    src = InputSource(filename="x.mkv", duration=2.0,
                      tracks=[Track(track_index=0, speaker="A"), Track(track_index=1, speaker="B")])
    run_merge_pipeline([PreparedSource(str(two_stream_file), src)], _stub_transcribe)
    assert [os.path.basename(p)[:8] for p in made] == ["wm_pipe_"]
    assert not any(os.path.exists(p) for p in made)   # no run tmpdir left behind


def test_pipeline_sequential_offsets(two_stream_file):
    # Two files, one selected track each, sequence 0 then 1 -> second offset by first's duration.
    a = InputSource(filename="a.mkv", duration=4.0, sequence=0,
                    tracks=[Track(track_index=0, speaker="A")])
    b = InputSource(filename="b.mkv", duration=3.0, sequence=1,
                    tracks=[Track(track_index=0, speaker="B")])
    out = run_merge_pipeline(
        [PreparedSource(str(two_stream_file), b),   # deliberately out of order
         PreparedSource(str(two_stream_file), a)],
        _stub_transcribe,
    )
    by_speaker = {s.speaker: s.start for s in out.segments}
    assert by_speaker["A"] == 0.0
    assert by_speaker["B"] == 4.0  # offset by A's duration


def test_pipeline_marks_louder_mic_preferred_on_bleed(tmp_path):
    import subprocess
    # track 1 is the speaker's own mic; track 2 hears the same audio at 10% (bleed)
    f = tmp_path / "bleed.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2,volume=0.1",
                    "-map", "0:a", "-map", "1:a", "-c:a", "pcm_s16le", str(f)], check=True)
    src = InputSource(filename="bleed.mkv", duration=2.0,
                      tracks=[Track(track_index=0, speaker="Alice"), Track(track_index=1, speaker="Bob")])
    out = run_merge_pipeline([PreparedSource(str(f), src)], _stub_transcribe)   # same text on both
    flags = {s.speaker: s.flags for s in out.segments}
    assert flags == {"Alice": ["bleed_suspected", "preferred"], "Bob": ["bleed_suspected"]}


def test_chunk_progress_reports_each_chunk_and_restores_the_model():
    """#33: a wrapper on the WhisperX pipeline instance reports chunk progress, then goes away."""
    from app.transcribe import _transcribe_counted, chunk_progress

    class FakePipe:                                   # mimics WhisperX: transcribe() calls self.__call__
        def __call__(self, inputs, batch_size=None):
            assert not isinstance(inputs, list)       # must stay lazy, or progress lands all at once
            for x in inputs:
                yield {"text": x}

        def transcribe(self, audio, batch_size=None, language=None):
            return {"segments": [o["text"] for o in self.__call__(iter(audio), batch_size=batch_size)]}

    pipe, seen = FakePipe(), []
    with chunk_progress(seen.append):
        out = _transcribe_counted(pipe, ["a", "b", "c", "d"], 0.5, 1.0, batch_size=2)
    assert out == {"segments": ["a", "b", "c", "d"]}
    assert seen == [0.625, 0.75, 0.875, 1.0]
    assert "__call__" not in vars(pipe)               # instance wrapper removed
    assert _transcribe_counted(pipe, ["x"]) == {"segments": ["x"]}   # no callback: plain call


def test_pipeline_progress_moves_during_a_track(tmp_path):
    """The bar moves inside a track (weighted like whole tracks), and the message shows its percent."""
    from app.transcribe import _chunk
    seen = []

    def stub(path):
        _chunk.fn(0.5)                                # what transcribe_track reports mid-track
        return {"segments": []}

    import numpy as np, soundfile as sf
    from app.models import InputSource, Track
    from app.pipeline import PreparedSource, run_merge_pipeline
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    src = InputSource(filename="a.wav", duration=1.0, tracks=[Track(track_index=0, speaker="S1")])
    run_merge_pipeline([PreparedSource(input=src, path=str(wav))], stub,
                       progress_cb=lambda f, m, *_: seen.append((round(f, 2), m)))
    assert (0.45, "Transcribing track 1/1 · S1 · 50%") in seen   # 90% of the track is transcription


def test_per_file_pipeline_reports_chunks_per_track(tmp_path):
    """Batch file rows move within a track too: on_chunk(file, track, tracks, share done)."""
    import numpy as np, soundfile as sf
    from app.models import InputSource, Track
    from app.pipeline import PreparedSource, run_per_file_pipeline
    from app.transcribe import _chunk

    def stub(path):
        _chunk.fn(0.5)
        return {"segments": []}

    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    src = InputSource(filename="a.wav", duration=1.0,
                      tracks=[Track(track_index=0, speaker="S1"), Track(track_index=0, speaker="S2")])
    chunks, noop = [], (lambda *a: None)
    run_per_file_pipeline([PreparedSource(input=src, path=str(wav))], stub, [0],
                          on_start=noop, on_track=noop, on_done=noop, on_error=noop, on_skip=noop,
                          is_file_cancelled=lambda i: False, on_chunk=lambda *a: chunks.append(a))
    # last three: waiting for the GPU, what Auto-detect chose, word timing started
    assert chunks == [(0, 0, 2, 0.5, False, None, False), (0, 1, 2, 0.5, False, None, False)]


def test_models_unload_for_real_unless_another_thread_is_transcribing():
    """CTranslate2 keeps VRAM until unload_model(); without it the next model ran ~10x slower. But
    jobs share no GPU lock, so never unload under another thread's transcription."""
    import threading
    from app import transcribe as t

    class Pipe:                                        # whisperx pipeline -> .model (faster-whisper) -> .model (ct2)
        def __init__(self):
            self.unloaded = False
            self.model = type("FW", (), {})()
            self.model.model = self

        def unload_model(self):
            self.unloaded = True

    a = Pipe()
    t._loaded[:] = [a]
    t.unload_models()
    assert a.unloaded and not t._loaded

    b, busy, done = Pipe(), threading.Event(), threading.Event()

    def other_job():
        with t.gpu_user():
            busy.set()
            done.wait(5)

    th = threading.Thread(target=other_job)
    th.start()
    busy.wait(5)
    t._loaded[:] = [b]
    t.unload_models()                                  # another thread is mid-transcription
    assert not b.unloaded and not t._loaded            # references dropped, model left working
    done.set()
    th.join()


def test_a_model_loaded_again_reuses_its_object(monkeypatch):
    """Each CTranslate2 model object that has run leaves ~18 MB on the GPU when deleted, so a model
    loaded again (after a Pause, release-gpu, another model, the next Benchmark run) reads its
    weights back into the object it had: one object per model, never a new one per load."""
    import pytest
    import torch
    import whisperx
    from app import transcribe as t

    built = []

    class CT2:                                         # ctranslate2.models.Whisper
        model_is_loaded = True
        n_mels = 80
        def unload_model(self): self.model_is_loaded = False
        def load_model(self): self.model_is_loaded = True

    class FW:                                          # faster-whisper's model
        def __init__(self, name):
            self.name, self.model, self.feat_kwargs = name, CT2(), {"feature_size": 80}
            built.append(self)

    def fake_load(name, device, compute_type=None, model=None, local_files_only=False):
        return type("Pipe", (), {"model": model or FW(name)})()

    monkeypatch.setattr(whisperx, "load_model", fake_load)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(t, "_fit_batch", lambda cap, word_timing=True: cap)
    monkeypatch.setattr(t, "_kept", {}, raising=False)
    monkeypatch.setattr(t, "_loaded", [])
    t._load_model.cache_clear()
    try:
        assert not t.model_built("tiny", "float16", "cuda")
        first = t._load_model("tiny", "float16", "cuda").model
        t.unload_models()                              # Pause / release-gpu
        assert t.model_built("tiny", "float16", "cuda") and not t.model_built("base", "float16", "cuda")
        assert not first.model.model_is_loaded
        assert t._load_model("tiny", "float16", "cuda").model is first and first.model.model_is_loaded
        other = t._load_model("base", "float16", "cuda").model   # another model replaces it in the cache
        assert other is not first and not first.model.model_is_loaded
        assert t._load_model("tiny", "float16", "cuda").model is first and first.model.model_is_loaded
        assert not other.model.model_is_loaded and [m.name for m in built] == ["tiny", "base"]
        # Its files gone from where it read them (removed, downloaded again at a newer revision):
        # the kept object can't read them back, so a new one is built.
        t.unload_models()
        first.model.load_model = lambda: (_ for _ in ()).throw(OSError("model.bin is gone"))
        assert t._load_model("tiny", "float16", "cuda").model is not first
        assert [m.name for m in built] == ["tiny", "base", "tiny"]
        # The rest of the pipeline fails after the weights were read back: they are unloaded again,
        # since nothing else would (the object is in no list that Pause or release-gpu unloads).
        again = t._load_model("tiny", "float16", "cuda").model
        t.unload_models()
        monkeypatch.setattr(whisperx, "load_model", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("CUDA out of memory")))
        with pytest.raises(RuntimeError):
            t._load_model("tiny", "float16", "cuda")
        assert not again.model.model_is_loaded
    finally:
        t._load_model.cache_clear()


def test_a_model_that_fails_to_load_is_not_followed_by_the_unloaded_one_before(monkeypatch):
    """Loading a model unloads the one before. When the new one failed (no memory left, damaged files),
    the one before was still handed out, unloaded, and every run on it failed until the app restarted."""
    import pytest
    from app import transcribe as t

    class CT2:
        loaded = True
        def unload_model(self): self.loaded = False

    def build(name, compute_type, device):
        t._release_loaded()                            # as _build_model starts
        if name == "large-v2":
            raise RuntimeError("CUDA out of memory")
        pipe = type("Pipe", (), {})()
        pipe.model = type("FW", (), {"model": CT2()})()
        t._loaded.append(pipe)
        return pipe

    monkeypatch.setattr(t, "_build_model", build)
    monkeypatch.setattr(t, "_loaded", [])
    monkeypatch.setattr(t, "_whisper_name", None)
    t._load_model.cache_clear()
    try:
        assert t._load_model("tiny", "float16", "cuda").model.model.loaded
        with pytest.raises(RuntimeError):
            t._load_model("large-v2", "float16", "cuda")
        assert t._whisper_name is None and not t.models_on_gpu()["speech"]
        assert t._load_model("tiny", "float16", "cuda").model.model.loaded
    finally:
        t._load_model.cache_clear()


def test_batch_size_fits_free_vram(monkeypatch):
    """#37: the batch shrinks to what fits the whole card's free VRAM after the model loads, never
    above the cap. Figures measured with large-v3 loaded on a 12 GB card, 2026-12-05."""
    import torch
    from app import transcribe as t
    card = lambda free: monkeypatch.setattr(t, "_card_free_gb", lambda: free)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda *a: (7.6e9, 12.9e9))   # blind to other programs
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 0)   # no word-timing model loaded yet
    card(7.32); assert t._fit_batch(16) == 14       # free card (16 spilled)
    card(7.32); assert t._fit_batch(24) == 14       # 24 would spill: capped by memory
    card(4.1); assert t._fit_batch(16) == 5         # another program holds 3 GB, which PyTorch doesn't see
    card(0.3); assert t._fit_batch(16) == 1         # never below 1
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 1.3e9)   # word-timing model already in
    card(6.0); assert t._fit_batch(16) == 14        # its memory is already out of "free"

    class Pipe:                                     # the cap is applied to every transcribe call
        fit_batch = 4
        def transcribe(self, audio, batch_size=None, language=None):
            return {"batch_size": batch_size}
    assert t._transcribe_counted(Pipe(), [], batch_size=16) == {"batch_size": 4}


def test_batch_size_without_nvidia_smi(monkeypatch):
    """Where the whole card can't be read, PyTorch's free VRAM stands in, less the 0.3 GB it reads
    above nvidia-smi on a free card, so a free card still gets 14; without CUDA the cap is used."""
    import torch
    from app import transcribe as t
    monkeypatch.setattr(t, "_card_free_gb", lambda: None)
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda *a: 0)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda *a: (7.6e9, 12.9e9))
    assert t._fit_batch(16) == 14
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda *a: (4.0e9, 12.9e9))
    assert t._fit_batch(16) == 4

    def no_cuda(*a):
        raise RuntimeError("no CUDA")
    monkeypatch.setattr(torch.cuda, "mem_get_info", no_cuda)
    assert t._fit_batch(16) == 16


def test_card_free_reading(monkeypatch):
    """The whole-card reading asks nvidia-smi about the card this process uses (used and total MiB)
    and gives None when nvidia-smi is missing, fails or answers something else."""
    import subprocess
    import torch
    from app import transcribe as t

    class Props:
        uuid = "f192d0e1-4599-2c72-9d0e-ef396c75fb21"
    monkeypatch.setattr(torch.cuda, "current_device", lambda: 0)
    monkeypatch.setattr(torch.cuda, "get_device_properties", lambda i: Props())
    asked = []

    def smi(answer):
        def run(cmd, **kw):
            asked.append(cmd)
            if isinstance(answer, Exception):
                raise answer
            return subprocess.CompletedProcess(cmd, 0, stdout=answer)
        monkeypatch.setattr(t.subprocess, "run", run)

    smi("5311, 12288\n")
    assert abs(t._card_free_gb() - (12288 - 5311) * 2**20 / 1e9) < 1e-9     # 7.32 GB
    assert "--id=GPU-f192d0e1-4599-2c72-9d0e-ef396c75fb21" in asked[-1]
    smi(FileNotFoundError("nvidia-smi"))
    assert t._card_free_gb() is None
    smi(subprocess.TimeoutExpired("nvidia-smi", 10))
    assert t._card_free_gb() is None
    smi("[N/A], [N/A]\n")
    assert t._card_free_gb() is None


def test_model_loads_never_overlap_and_a_meta_load_is_retried(monkeypatch):
    """transformers builds models empty by patching torch for the whole process, so two builds at
    once can leave one with empty (meta) layers. Loads take one lock; a meta failure reloads once."""
    import threading, time
    import whisperx
    from app import transcribe as t

    busy, overlaps, calls = [0], [], []

    def fake_load(language_code, device, model_name=None):
        busy[0] += 1
        overlaps.append(busy[0] > 1)
        time.sleep(0.05)
        busy[0] -= 1
        calls.append(language_code)
        if language_code == "ko" and calls.count("ko") == 1:
            raise RuntimeError("Cannot copy out of meta tensor; no data!")
        return ("model", language_code)

    monkeypatch.setattr(whisperx, "load_align_model", fake_load)
    t._load_align.cache_clear()
    ths = [threading.Thread(target=t._load_align, args=(lang, "cpu")) for lang in ("pt", "vi", "sv")]
    [x.start() for x in ths]
    [x.join() for x in ths]
    assert overlaps and not any(overlaps)
    assert t._load_align("ko", "cpu") == ("model", "ko") and calls.count("ko") == 2   # retried once
    t._load_align.cache_clear()


def test_detected_language_stays_on_the_track_line(tmp_path):
    """Auto-detect's choice is reported through the chunk hook and stays on that track's line."""
    from app.transcribe import _chunk
    seen = []

    def stub(path):
        _chunk.fn(0.0, detected="English 97%")
        _chunk.fn(0.5)
        return {"language": "en", "language_probability": 0.97, "segments": []}

    import numpy as np, soundfile as sf
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    src = InputSource(filename="a.wav", duration=1.0, tracks=[Track(track_index=0, speaker="S1")])
    out = run_merge_pipeline([PreparedSource(input=src, path=str(wav))], stub,
                             progress_cb=lambda f, m, *_: seen.append(m))
    assert "Transcribing track 1/1 · S1 · English 97% · 50%" in seen
    assert out.languages[0].model_dump() == {"speaker": "S1", "language": "en", "confidence": 0.97,
                                             "word_timing": True}
    assert out.language_note() == "English 97%"        # the done line and the result carry it

    # a run without word timing (#39) says so in the same place, with or without Auto-detect
    def run(output):
        sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)        # the pipeline deletes it after use
        return run_merge_pipeline([PreparedSource(input=src, path=str(wav))], lambda path: output)

    out = run({"language": "en", "language_probability": 0.97, "word_timing": False, "segments": []})
    assert out.languages[0].word_timing is False and out.language_note() == "English 97% (no word timing)"
    assert run({"language": "en", "word_timing": False, "segments": []}).language_note() == "English (no word timing)"
    assert run({"language": "en", "segments": []}).language_note() == ""


def test_bleed_from_maps_each_files_tracks_to_merge_outputs():
    """Per selected track, in transcription order, the outputs of the same file it picks up as bleed;
    a track left out has no output, so naming it does nothing."""
    from app.models import InputSource, Track
    from app.pipeline import _bleed_from
    a = InputSource(filename="a", duration=1, tracks=[
        Track(track_index=0, speaker="Desk"), Track(track_index=1, speaker="Call", selected=False),
        Track(track_index=2, speaker="Mic", bleed_from=[0, 1])])
    b = InputSource(filename="b", duration=1, tracks=[
        Track(track_index=0, speaker="Desk", bleed_from=[1]), Track(track_index=1, speaker="Mic")])
    assert _bleed_from([a, b]) == [[], [0], [3], []]
    assert _bleed_from([a]) == [[], [0]]


def test_word_timing_is_on_the_track_line(tmp_path):
    """Once a track is transcribed, its line says word timing has started, where the share was, and
    the bar stays where transcription left it."""
    from app.transcribe import _chunk
    seen = []

    def stub(path):
        _chunk.fn(0.0, detected="English 100%")
        _chunk.fn(1.0)
        _chunk.fn(1.0, aligning=True)
        return {"language": "en", "language_probability": 1.0, "segments": []}

    import numpy as np, soundfile as sf
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    src = InputSource(filename="a.wav", duration=1.0, tracks=[Track(track_index=0, speaker="S1")])
    run_merge_pipeline([PreparedSource(input=src, path=str(wav))], stub,
                       progress_cb=lambda f, m, *_: seen.append((round(f, 2), m)))
    assert seen[-3:-1] == [(0.9, "Transcribing track 1/1 · S1 · English 100% · 100%"),
                           (0.9, "Transcribing track 1/1 · S1 · English 100% · word timing")]
