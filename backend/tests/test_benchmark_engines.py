"""The Benchmark with the speech models beside Whisper ("speech:<key>"): which tests each runs, the
untimed worker start and warm-up, the worker's one memory figure, the `device` field, the server
accepting a setup with no Whisper model, and a model re-downloaded at a newer revision. No card: the
engine is a stand-in (a fake model, or the real worker on tests/standin_engine.py)."""

import time

import numpy as np
import pytest
import whisperx

from app import benchmark, engines, modelstore, transcribe
from tests.test_actions import api  # noqa: F401  (api: a fixture)
from tests.test_benchmark import fake  # noqa: F401  (fake: a fixture)

PARAKEET, PHONON, GRANITE = "speech:parakeet-ultra", "speech:phonon-2.5", "speech:granite-4.1-2b"
FLASH, CANARY_QWEN = "speech:canary-180m-flash", "speech:canary-qwen-2.5b"


class _Worker:
    """A fake engine worker with a model loaded. Its first call (the warm-up) is slow, like Vulkan
    building its programs; while it runs, the worker's memory rises 700 MB for 0.15 s."""

    def __init__(self, key, rig):
        self.key, self.rig, self.calls = key, rig, 0
        self.pid = {"parakeet-ultra": 4242}.get(key, 9999)

    def transcribe(self, pieces, language, batch=None, progress=None):
        self.calls += 1
        self.rig.calls.append((self.key, sum(len(p["audio"]) for p in pieces), language))
        if self.calls == 1:
            time.sleep(0.3)                           # the warm-up: never in transcribe_s
        base = self.rig.worker[0]
        self.rig.worker[0] = base + 700
        time.sleep(0.15)
        self.rig.worker[0] = base
        if progress:
            progress(1.0)
        text = self.rig.heard.get((self.key, language), self.rig.heard.get(self.key, ""))
        return {"segments": [{"text": " " + text, "start": 0.0, "end": 1.0}], "language": language}


@pytest.fixture
def rig(monkeypatch, fake):  # noqa: F811
    """`fake` (no voice, no Whisper, no card) plus models beside Whisper: engines.load_model starts a
    fake worker (0.3 s, untimed), then "loads" the model (its weights: `rig.weights` MB). `rig.worker`
    is the worker's graphics memory as the Benchmark reads it; `rig.events` what happened, in order;
    `rig.calls` each call to the engine: (key, samples, language)."""
    class R:
        events, calls, heard = [], [], fake.heard
        worker = [0.0]
        weights = {"parakeet-ultra": 900, "granite-4.1-2b": 3400, "canary-180m-flash": 600,
                   "canary-qwen-2.5b": 4700, "phonon-2.5": 0}
        current = None
    reads = []

    def load_model(key, file=None, engine=None, reserve_gb=engines.ALIGN_RESERVE_GB, started=None):
        R.events.append(f"start {key}")
        time.sleep(0.3)                               # the worker's start: never in load_s
        w = R.current = _Worker(key, R)
        if started:
            started(w)
        R.worker[0] = R.weights[key]
        R.events.append(f"loaded {key}")
        return w

    def unload():
        if R.current:
            R.events.append(f"end {R.current.key}")
        R.current = None
        R.worker[0] = 0.0
    monkeypatch.setattr(engines, "load_model", load_model)
    monkeypatch.setattr(engines, "loaded", lambda: R.current)
    monkeypatch.setattr(benchmark, "unload_models", unload)
    monkeypatch.setattr(benchmark, "_load_vad", lambda device: R.events.append("vad"))
    monkeypatch.setattr(benchmark, "_cut_pieces", lambda audio, device: [{"start": 0.0, "end": len(audio) / 16000,
                                                                          "audio": audio}])
    monkeypatch.setattr(benchmark, "_worker_used_mb", lambda pid: reads.append(pid) or R.worker[0])
    R.reads = reads
    return R


# --- which tests each model runs ---------------------------------------------------------------

def test_each_model_beside_whisper_runs_the_tests_in_the_languages_it_lists():
    names = ["large-v3", "small.en", "camoes", PARAKEET, GRANITE, FLASH, CANARY_QWEN, PHONON]
    assert benchmark._models_for("en", names) == ["large-v3", "small.en", PARAKEET, GRANITE, FLASH, CANARY_QWEN, PHONON]
    assert benchmark._models_for("pt-PT", names) == ["large-v3", "camoes", PARAKEET, PHONON]   # never Granite
    assert benchmark._models_for("pt", names) == ["large-v3", PARAKEET, PHONON]
    assert benchmark._models_for("de", names) == ["large-v3", PARAKEET, GRANITE, FLASH, PHONON]
    assert benchmark._models_for("it", names) == ["large-v3", PARAKEET, PHONON]              # Flash: en, de, es, fr only
    assert benchmark._models_for("ja", names) == ["large-v3", GRANITE]


def test_the_portuguese_test_leaves_granite_out(rig, monkeypatch, tmp_path):
    monkeypatch.setattr(benchmark, "synthesize_onecore", lambda dest, text, lang: dest)
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["camoes", PARAKEET, GRANITE], info=info)
    assert [t["test"] for t in info["tests"]] == ["English", "European Portuguese"]
    assert {r["model"] for r in out if r["test"] == "European Portuguese"} == {"camoes", PARAKEET}
    assert {r["model"] for r in out if r["test"] == "English"} == {PARAKEET, GRANITE}
    assert ("parakeet-ultra", 160000, "pt") in rig.calls       # Whisper's code for the engine: pt


def test_only_a_whisper_model_detects_the_language_of_your_recording(rig, monkeypatch, two_stream_file):
    calls = []
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: calls.append(model.name) or {"de": 0.9})
    rec = {"path": str(two_stream_file), "track": 1, "language": None, "text": "Guten Morgen"}
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=[PARAKEET, CANARY_QWEN, "small"], recording=rec, info=info)
    assert calls == ["small"]                                  # Whisper listens, and goes first
    assert out[0]["model"] == "small"
    own = info["tests"][1]
    assert own["language"] == "de" and own["left_out"] == [CANARY_QWEN]
    assert not benchmark._can_detect(PARAKEET) and benchmark._can_detect("small")


def test_with_only_models_beside_whisper_your_recording_is_taken_as_english(rig, monkeypatch, two_stream_file):
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: pytest.fail("no Whisper model to detect"))
    rec = {"path": str(two_stream_file), "track": 1, "language": None, "text": "Good morning"}
    info = {}
    benchmark.run(lambda f, m, *_: None, names=[PARAKEET], recording=rec, info=info)
    assert info["tests"][1]["language"] == "en" and info["tests"][1]["assumed"] is True


# --- timing --------------------------------------------------------------------------------------

def test_the_worker_start_and_the_warm_up_are_untimed(rig, monkeypatch):
    """load_s starts once the worker is up and covers the model and the voice detection; the first
    call, on the test's first 30 s, is a warm-up before anything is timed."""
    monkeypatch.setattr(whisperx, "load_audio", lambda p: np.zeros(16000 * 40, dtype=np.float32))
    steps = []
    out = benchmark.run(lambda f, m, *_: steps.append(m), names=[PARAKEET])
    assert rig.events == ["start parakeet-ultra", "loaded parakeet-ultra", "vad", "end parakeet-ultra"]
    assert [n for _, n, _ in rig.calls] == [16000 * 30, 16000 * 40]   # warm-up on 30 s, then the whole test
    row = out[0]
    assert row["load_s"] < 0.25                                # not the 0.3 s worker start
    assert 0.15 <= row["transcribe_s"] < 0.28                  # not the 0.3 s warm-up
    assert row["audio_s"] == 40.0
    assert "Benchmarking Parakeet Ultra (1/1)" in steps


def test_with_no_whisper_model_the_gpu_warm_up_runs_the_voice_detection(rig, monkeypatch):
    monkeypatch.setattr(benchmark, "_load_model", lambda *a: pytest.fail("no Whisper model to load"))
    cut = []
    monkeypatch.setattr(benchmark, "_cut_pieces", lambda audio, device: cut.append(len(audio)) or [
        {"start": 0.0, "end": 1.0, "audio": audio}])
    benchmark.run(lambda f, m, *_: None, names=[PARAKEET])
    assert cut[0] == 16000 * 10                                # the warm-up: the 10 s test, up to 30 s


def test_a_whisper_model_still_warms_the_gpu_up_beside_engine_models(rig, monkeypatch, fake):  # noqa: F811
    loads = []
    real = benchmark._load_model
    monkeypatch.setattr(benchmark, "_load_model", lambda name, *a: loads.append(name) or real(name, *a))
    benchmark.run(lambda f, m, *_: None, names=[PARAKEET, "large-v3", "tiny"])
    assert loads[0] == "tiny"                                  # the smallest Whisper model, not an engine model


# --- device and memory ---------------------------------------------------------------------------

def test_each_row_says_where_the_model_ran_and_the_worker_has_one_memory_figure(rig, monkeypatch, two_stream_file):
    """gpu_mb for a model beside Whisper: the most the worker's own memory rose above its level once
    started, before the model loaded, across the load and all its tests (one figure on each row; the
    server's memory never counts). Phonon runs on the processor: no figure, never read."""
    fake_server = []
    monkeypatch.setattr(benchmark, "_process_used_mb", lambda: fake_server.append(1) or 5000.0)
    rec = {"path": str(two_stream_file), "track": 1, "language": "en", "text": "Good morning"}
    out = benchmark.run(lambda f, m, *_: None, names=["small", PARAKEET, PHONON], recording=rec)
    by = {}
    for r in out:
        by.setdefault(r["model"], []).append(r)
    assert {m: [r["device"] for r in rows] for m, rows in by.items()} == {
        "small": ["gpu", "gpu"], PARAKEET: ["gpu", "gpu"], PHONON: ["processor", "processor"]}
    assert [r["gpu_mb"] for r in by[PARAKEET]] == [1600, 1600]  # 900 loaded + 700 at its peak, above 0
    assert [r["gpu_mb"] for r in by[PHONON]] == [None, None]
    assert set(rig.reads) == {4242}                            # Parakeet's worker's own counter; Phonon's never
    assert rig.events.count("start phonon-2.5") == 1


def test_the_worker_reading_is_its_own_counter_in_mb(monkeypatch):
    from app import engine_worker
    paths = []
    monkeypatch.setattr(engine_worker, "_pdh_sum", lambda path: paths.append(path) or 1_048_576 * 100)
    if benchmark.os.name != "nt":
        assert benchmark._worker_used_mb(7) is None
        return
    assert benchmark._worker_used_mb(7) == pytest.approx(104.8576)
    assert paths == ["\\GPU Process Memory(pid_7_*)\\Dedicated Usage"]


def test_the_real_worker_reports_its_start_before_the_model_loads(fake, monkeypatch, tmp_path):  # noqa: F811
    """The real engine worker on the stand-in engine: `started` gets the running worker (its own
    pid) before the load command, and the row's text is what the engine wrote."""
    model_file = tmp_path / "standin-a.gguf"
    model_file.write_bytes(b"x")
    real = engines.load_model
    seen = []

    def load(key, file=None, engine=None, reserve_gb=engines.ALIGN_RESERVE_GB, started=None):
        def hook(w):
            seen.append((w.pid, w.alive, w.load_s))
            started(w)
        return real(key, str(model_file), engine="tests.standin_engine:StandIn", reserve_gb=reserve_gb, started=hook)
    monkeypatch.setattr(engines, "load_model", load)
    monkeypatch.setattr(engines, "_card_free_gb", lambda: 12.0)
    monkeypatch.setattr(benchmark, "_load_vad", lambda device: None)
    monkeypatch.setattr(benchmark, "_cut_pieces", lambda audio, device: [{"start": 0.0, "end": 1.0,
                                                                          "audio": np.full(16000, 0.1, np.float32)}])
    monkeypatch.setattr(benchmark, "unload_models", engines.unload)
    try:
        out = benchmark.run(lambda f, m, *_: None, names=[PARAKEET])
    finally:
        engines.unload()
    (pid, alive, load_s), = seen
    assert pid and alive and load_s is None                    # up, model not loaded yet
    assert out[0]["heard"] == "standin-a.gguf 16000 en" and out[0]["device"] == "gpu"
    assert engines.loaded() is None                            # the worker ended after its model


# --- the server --------------------------------------------------------------------------------

def test_the_server_runs_a_benchmark_with_only_models_beside_whisper(api, rig, monkeypatch):  # noqa: F811
    import actions
    monkeypatch.setattr(modelstore, "is_installed", lambda e: False)
    with pytest.raises(actions.ActionError, match="409: download a speech model first"):
        actions.run_benchmark()
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id == PARAKEET)
    rig.heard["parakeet-ultra"] = benchmark.SENTENCE
    done = actions.run_benchmark(wait=True)
    assert done["status"] == "done"
    assert [(r["model"], r["device"], r["wer"]) for r in done["results"]] == [(PARAKEET, "gpu", 0.0)]


def test_downloaded_lists_both_kinds_whisper_first(monkeypatch):
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id in {"speech:phonon-2.5", "whisper:small",
                                                                         "speech:parakeet-ultra"})
    assert benchmark.downloaded() == ["small", PARAKEET, PHONON]
    assert benchmark.label(PARAKEET) == "Parakeet Ultra" and benchmark.label("large-v3") == "Whisper large-v3"


# --- a model downloaded again at a newer revision ------------------------------------------------

def test_a_whisper_model_downloaded_again_at_a_newer_revision_counts_as_not_built(monkeypatch):
    """Its kept object reads its weights from the old revision's folder, which Remove deleted, so it
    can't load them back; model_built says so, and the Benchmark builds it again untimed."""
    folder = ["snapshots/aaa"]
    monkeypatch.setattr(transcribe, "_source_dir", lambda name: folder[0])
    key = transcribe._kept_key("small", "float16", "cuda")
    monkeypatch.setitem(transcribe._kept, key, object())
    monkeypatch.setitem(transcribe._kept_from, key, "snapshots/aaa")
    assert transcribe.model_built("small", "float16", "cuda")
    folder[0] = "snapshots/bbb"                                # removed, then downloaded at a newer revision
    assert not transcribe.model_built("small", "float16", "cuda")


# --- a model the card has no room for ------------------------------------------------------------

def test_a_model_refused_for_memory_is_said_and_the_run_goes_on(rig, monkeypatch):
    real = engines.load_model

    def load(key, *a, **k):
        if key == "cohere-transcribe":
            raise engines.EngineMemoryError(engines.memory_message(key, 1.0))
        return real(key, *a, **k)
    monkeypatch.setattr(engines, "load_model", load)
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["speech:cohere-transcribe", PARAKEET], info=info)
    assert [r["model"] for r in out] == [PARAKEET]
    msg = engines.memory_message("cohere-transcribe", 1.0)
    assert info["notes"] == [f"Cohere Transcribe wasn't timed: {msg}"]
    assert info["skipped"] == [{"model": "speech:cohere-transcribe", "error": msg}]
    assert "needs about" in msg and "1.00 GB is free" in msg


def test_a_whisper_model_out_of_memory_is_said_the_same_way(rig, monkeypatch, fake):  # noqa: F811
    real = benchmark._load_model

    def load(name, *a):
        if name == "large-v3" and name in fake.built:          # the timed load, after the warm-up's build
            raise RuntimeError("CUDA failed with error out of memory")
        return real(name, *a)
    monkeypatch.setattr(benchmark, "_load_model", load)
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["large-v3", PARAKEET], info=info)
    assert [r["model"] for r in out] == [PARAKEET]
    assert info["skipped"] == [{"model": "large-v3", "error": "CUDA failed with error out of memory"}]
    assert info["notes"] == ["Whisper large-v3 wasn't timed: CUDA failed with error out of memory"]


def test_any_other_failure_still_stops_the_run(rig, monkeypatch):
    def load(key, *a, **k):
        raise engines.EngineError("the speech engine stopped unexpectedly (exit code 3)")
    monkeypatch.setattr(engines, "load_model", load)
    with pytest.raises(engines.EngineError, match="exit code 3"):
        benchmark.run(lambda f, m, *_: None, names=[PARAKEET, "speech:cohere-transcribe"])


def test_the_server_answer_lists_the_models_not_timed(api, rig, monkeypatch):  # noqa: F811
    import actions
    monkeypatch.setattr(modelstore, "is_installed", lambda e: e.id in (PARAKEET, "speech:cohere-transcribe"))
    real = engines.load_model
    monkeypatch.setattr(engines, "load_model", lambda key, *a, **k: (_ for _ in ()).throw(
        engines.EngineMemoryError("Cohere Transcribe needs about 5.4 GB free")) if key == "cohere-transcribe"
        else real(key, *a, **k))
    done = actions.run_benchmark(wait=True)
    assert done["status"] == "done" and [r["model"] for r in done["results"]] == [PARAKEET]
    assert done["skipped"] == [{"model": "speech:cohere-transcribe", "error": "Cohere Transcribe needs about 5.4 GB free"}]
    assert done["notes"] == ["Cohere Transcribe wasn't timed: Cohere Transcribe needs about 5.4 GB free"]
    assert actions.get_benchmark(actions.list_benchmarks()["runs"][0]["id"])["skipped"] == done["skipped"]
