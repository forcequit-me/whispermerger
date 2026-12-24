"""Benchmark runner, score and history — voice and model loads stubbed (no GPU)."""

import json
import random
import time
import wave

import numpy as np
import pytest
import whisperx

from app import benchmark, modelstore


class _Model:
    def __init__(self, name, heard):
        self.name, self.heard = name, heard

    def __call__(self, chunks, *a, **k):          # the pipeline's own step, wrapped to count chunks
        return iter(())

    def transcribe(self, audio, batch_size, language):
        text = self.heard.get((self.name, language), self.heard.get(self.name, ""))
        return {"segments": [{"text": " " + text}]}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """No voice, no audio decoding, no GPU: each model "hears" what `fake.heard` says, by model name
    or by (name, Whisper language). `fake.spoken` and `fake.loaded` record what was read aloud and
    which audio files were loaded. `fake.built`: the models this "server" has built (as in
    transcribe._kept), added by the stub load. No built-in recording unless a test puts one in fake.dir.
    `fake.card`: the server process's graphics memory in MB, as the sampler reads it (a test may change it)."""
    class F:
        heard, spoken, loaded, built = {}, [], [], set()
        dir = tmp_path / "benchmark_recording"
        card = [3000.0]
    monkeypatch.setattr(benchmark, "_process_used_mb", lambda: F.card[0])
    monkeypatch.setattr(benchmark, "synthesize", lambda dest, text=benchmark.SENTENCE: F.spoken.append(text) or dest)
    monkeypatch.setattr(benchmark, "synthesize_onecore", lambda dest, text, lang: None)
    monkeypatch.setattr(whisperx, "load_audio", lambda p: F.loaded.append(str(p)) or np.zeros(16000 * 10, dtype=np.float32))
    monkeypatch.setattr(benchmark, "unload_models", lambda: None)
    monkeypatch.setattr(benchmark, "_load_model", lambda name, *a: F.built.add(name) or _Model(name, F.heard))
    monkeypatch.setattr(benchmark, "model_built", lambda name, *a: name in F.built)
    monkeypatch.setattr(benchmark, "RECORDING_DIR", F.dir)
    return F


def _silent_wav(path, seconds=1.0):
    """A stand-in recording: silence, never played."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return path


# --- the score ---------------------------------------------------------------------------------

def test_word_error_rate_on_known_pairs():
    s = benchmark.SENTENCE                                     # 32 words once tidied
    n = len(benchmark.tidy(s, "en"))
    assert benchmark.word_error_rate(s, s) == 0.0
    assert benchmark.word_error_rate(s.upper().replace(",", "").replace(".", "!"), s) == 0.0   # capitals, punctuation
    invented = s + " and then some words nobody said at all here today"
    assert benchmark.word_error_rate(invented, s) == pytest.approx(10 / n)                    # ten added words
    assert benchmark.word_error_rate(s.replace("quarterly ", ""), s) == pytest.approx(1 / n)  # one left out
    assert benchmark.word_error_rate(s.replace("Thursday", "Tuesday"), s) == pytest.approx(1 / n)   # one substituted
    assert benchmark.word_error_rate("We have twenty-five people and 3 dogs.", "we have 25 people and three dogs") == 0.0
    assert benchmark.word_error_rate("I won't go, Mr. Smith, um", "I will not go mister Smith") == 0.0
    assert benchmark.word_error_rate("I won\u2019t go", "I won't go") == 0.0                   # a typographic apostrophe
    assert benchmark.word_error_rate("the colour", "the color") == 0.5                        # spelling counts
    assert benchmark.word_error_rate("a b c d e", "x") == 5.0                                 # above 1: many added words
    assert benchmark.word_error_rate("anything", "") == 1.0


def test_other_languages_keep_accents_and_only_drop_capitals_and_punctuation():
    said = "O António vai apresentar os factos."
    assert benchmark.word_error_rate("o antónio VAI apresentar, os factos!", said, "pt") == 0.0
    assert benchmark.word_error_rate("O Antônio vai apresentar os fatos.", said, "pt") == pytest.approx(2 / 6)
    assert benchmark.word_error_rate("tem 25 anos", "tem vinte e cinco anos", "pt") == pytest.approx(3 / 5)   # numbers count
    assert benchmark.tidy("L'équipe «arrive» ’demain’", "fr") == ["l'équipe", "arrive", "demain"]


def test_the_fast_edit_count_agrees_with_the_plain_one():
    def plain(r, h):
        prev = list(range(len(h) + 1))
        for i, x in enumerate(r, 1):
            cur = [i]
            for j, y in enumerate(h, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
            prev = cur
        return prev[-1]
    rnd = random.Random(7)
    for _ in range(500):
        r = [rnd.choice("abcde") for _ in range(rnd.randint(0, 80))]
        h = [rnd.choice("abcdef") for _ in range(rnd.randint(0, 80))]
        assert benchmark._edits(r, h) == plain(r, h)


def test_best_first_sorts_a_copy_and_keeps_the_tests_in_their_order():
    """A run still going keeps filling its own list: the answer is a sorted copy of it."""
    from app.routes.api import best_first
    rows = [{"test": "English", "model": "a", "wer": 0.1, "speed_x": 50.0},
            {"test": "European Portuguese", "model": "b", "wer": 0.0, "speed_x": 5.0},
            {"test": "English", "model": "c", "wer": 0.1, "speed_x": 60.0},
            {"test": "English", "model": "d", "wer": 0.0, "speed_x": 1.0}]
    before = list(rows)
    assert [r["model"] for r in best_first(rows)] == ["d", "c", "a", "b"]
    assert rows == before and best_first([]) == []


# --- the built-in test -------------------------------------------------------------------------

def test_without_the_built_in_recording_the_windows_voice_reads_the_sentence(fake):
    fake.heard.update(small=benchmark.SENTENCE, medium="lets move the quarterly review")
    steps, info = [], {}
    out = benchmark.run(lambda f, m, *_: steps.append(m), names=["small", "medium"], info=info)
    assert fake.spoken == [benchmark.SENTENCE]
    assert [r["model"] for r in out] == ["small", "medium"] and all(r["test"] == "English" for r in out)
    assert out[0]["wer"] == 0.0 and out[1]["wer"] > 0.8 and "match" not in out[0]
    assert all(r["audio_s"] == 10.0 and r["load_s"] >= 0 and r["speed_x"] > 0 for r in out)
    assert list(dict.fromkeys(s for s in steps if s.startswith("Benchmarking"))) == [   # a set-up repeats its line
        "Benchmarking Whisper small (1/2)", "Benchmarking Whisper medium (2/2)"]
    assert info["tests"] == [{"test": "English", "source": "voice", "said": benchmark.SENTENCE,
                              "language": "en", "language_name": "English"}]


def test_the_smallest_model_warms_the_gpu_up_untimed_before_the_first_is_timed(fake, monkeypatch):
    """The first model a server loads and runs pays the GPU's one-time start-up (on a real card it
    loaded twice as slowly and ran half as fast); the smallest model takes that first, untimed, so
    the first model timed compares with the rest."""
    loads, steps = [], []
    monkeypatch.setattr(benchmark, "_load_model",
                        lambda name, *a: loads.append(name) or fake.built.add(name) or _Model(name, fake.heard))
    out = benchmark.run(lambda f, m, *_: steps.append(m), names=["large-v3", "small", "tiny"])
    assert loads == ["tiny", "large-v3", "large-v3", "small", "small", "tiny"]   # tiny: built by the warm-up
    assert [r["model"] for r in out] == ["large-v3", "small", "tiny"]
    assert steps.index("Warming up the GPU") < steps.index("Benchmarking Whisper large-v3 (1/3)")


def test_each_model_is_set_up_once_untimed_so_its_load_is_only_its_weights(fake, monkeypatch):
    """A model's first load since the server started also builds its object (transcribe._kept), and
    later loads only read its weights back. So a model not built yet is built once, untimed, before
    its load is timed: load_s is the same measure in every run and for every model."""
    loads = []

    def load(name, *a):
        loads.append(name)
        if name not in fake.built:                     # the build: slow, and never in load_s
            time.sleep(0.3)
            fake.built.add(name)
        return _Model(name, fake.heard)
    monkeypatch.setattr(benchmark, "_load_model", load)
    first = benchmark.run(lambda f, m, *_: None, names=["large-v3", "small", "tiny"])
    assert loads == ["tiny", "large-v3", "large-v3", "small", "small", "tiny"]
    loads.clear()
    second = benchmark.run(lambda f, m, *_: None, names=["large-v3", "small", "tiny"])
    assert loads == ["tiny", "large-v3", "small", "tiny"]                       # nothing built again
    assert all(r["load_s"] < 0.2 for r in first + second)


def test_a_cancel_after_a_models_set_up_lands_before_its_timed_load(fake, monkeypatch):
    """The untimed set-up reports to the job's checkpoint, so a Cancel asked meanwhile waits for no
    more than that one load."""
    loads, seen = [], []
    monkeypatch.setattr(benchmark, "_load_model",
                        lambda name, *a: loads.append(name) or fake.built.add(name) or _Model(name, fake.heard))

    def progress(f, m, *_):
        seen.append(m)
        if seen.count("Benchmarking Whisper large-v3 (1/2)") == 2:
            raise RuntimeError("canceled")             # what the job's checkpoint raises on Cancel
    with pytest.raises(RuntimeError, match="canceled"):
        benchmark.run(progress, names=["large-v3", "small"])
    assert loads == ["small", "large-v3"]              # the warm-up, then large-v3's set-up only


def test_each_row_says_how_much_graphics_memory_the_model_took(fake, monkeypatch):
    """gpu_mb: the most the server process's graphics memory rose above where it was just before the timed load,
    while the model loaded and transcribed. A rise that lasts 0.15 s during the transcription is caught."""
    class Spiky(_Model):
        def transcribe(self, audio, batch_size, language):
            fake.card[0] = 3000.0 + self.weights + 700
            time.sleep(0.15)
            fake.card[0] = 3000.0 + self.weights
            return super().transcribe(audio, batch_size, language)
    sizes = {"small": 400, "tiny": 50}

    def load(name, *a):
        fake.built.add(name)
        fake.card[0] = 3000.0 + sizes[name]
        m = Spiky(name, fake.heard)
        m.weights = sizes[name]
        return m
    monkeypatch.setattr(benchmark, "_load_model", load)
    monkeypatch.setattr(benchmark, "unload_models", lambda: fake.card.__setitem__(0, 3000.0))
    out = benchmark.run(lambda f, m, *_: None, names=["small", "tiny"])
    assert {r["model"]: r["gpu_mb"] for r in out} == {"small": 1100, "tiny": 750}
    assert all(isinstance(r["gpu_mb"], int) for r in out)


def test_a_model_with_two_tests_has_one_figure_the_most_it_used(fake, monkeypatch, two_stream_file):
    """Memory the engine keeps after the first test stays in use for the second, so a model's rows
    share one figure: the most the card rose across its load and all its tests."""
    fake.heard.update({"small": "we sold 25 tickets"})
    class Holding(_Model):
        calls = 0                                           # per loaded model (the warm-up has its own)
        def transcribe(self, audio, batch_size, language):
            self.calls += 1
            if self.calls == 1:                             # the first test peaks, then keeps 300
                fake.card[0] = 3400.0 + 700
                time.sleep(0.15)
            fake.card[0] = 3400.0 + 300
            return super().transcribe(audio, batch_size, language)

    def load(name, *a):
        fake.built.add(name)
        fake.card[0] = 3400.0
        return Holding(name, fake.heard)
    monkeypatch.setattr(benchmark, "_load_model", load)
    monkeypatch.setattr(benchmark, "unload_models", lambda: fake.card.__setitem__(0, 3000.0))
    rec = {"path": str(two_stream_file), "track": 1, "language": "en", "text": "We sold twenty-five tickets."}
    out = benchmark.run(lambda f, m, *_: None, names=["small"], recording=rec)
    assert len(out) == 2 and [r["gpu_mb"] for r in out] == [1100, 1100]


def test_without_a_graphics_card_reading_gpu_mb_is_null(fake, monkeypatch):
    monkeypatch.setattr(benchmark, "_process_used_mb", lambda: None)
    out = benchmark.run(lambda f, m, *_: None, names=["small"])
    assert out[0]["gpu_mb"] is None and out[0]["load_s"] >= 0


def test_the_reading_is_the_process_counter_in_mb_not_the_whole_card(monkeypatch):
    """The process's own counter (MiB) converted to MB of 1,000,000 bytes; torch's whole-card reading,
    which counts other programs once the card is nearly full, is never asked."""
    import torch
    monkeypatch.setattr(benchmark, "_has_cuda", lambda: True)
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda *a: pytest.fail("whole-card reading used"))
    counter = [1000]
    monkeypatch.setattr(benchmark, "gpu_memory_mb", lambda: counter[0])
    assert benchmark._process_used_mb() == pytest.approx(1048.576)
    peak = benchmark._PeakMemory()
    counter[0] = 1000 + 4336                           # large-v3's rise; another program's 4 GB isn't in it
    peak.stop()
    assert peak.rise() == 4547
    monkeypatch.setattr(benchmark, "gpu_memory_mb", lambda: None)
    assert benchmark._process_used_mb() is None


def test_without_cuda_the_reading_is_none(monkeypatch):
    monkeypatch.setattr(benchmark, "_has_cuda", lambda: False)
    monkeypatch.setattr(benchmark, "gpu_memory_mb", lambda: 0)
    assert benchmark._process_used_mb() is None


def test_the_sampler_reads_the_card_ten_or_more_times_a_second(monkeypatch):
    reads = []
    monkeypatch.setattr(benchmark, "_process_used_mb", lambda: reads.append(time.perf_counter()) or 100.0)
    peak = benchmark._PeakMemory()
    time.sleep(0.5)
    peak.stop()
    assert len(reads) >= 6                             # 0.5 s at 10 a second or more, plus the first read
    assert peak.rise() == 0


def test_the_built_in_recording_is_used_once_both_files_are_there(fake):
    said = "Peter Piper picked a peck of pickled peppers."
    fake.heard.update(small=said, medium="Peter Piper picked a pack of pickled peppers")
    fake.dir.mkdir()
    (fake.dir / "english.txt").write_text(said + "\n", "utf-8")
    assert benchmark.builtin_recording() is None                   # the text alone: still the voice
    info = {}
    benchmark.run(lambda f, m, *_: None, names=["small"], info=info)
    assert fake.spoken and info["tests"][0]["source"] == "voice"

    fake.spoken.clear()
    audio = _silent_wav(fake.dir / "english.flac")                 # any of RECORDING_FORMATS
    assert benchmark.builtin_recording() == (audio, said)
    out = benchmark.run(lambda f, m, *_: None, names=["small", "medium"], info=info)
    assert fake.spoken == [] and str(audio) in fake.loaded
    assert info["tests"][0] == {"test": "English", "source": "recording", "said": said,
                                "language": "en", "language_name": "English"}
    assert [(r["model"], r["wer"]) for r in out] == [("small", 0.0), ("medium", round(1 / 8, 4))]


# --- a recording of the person's own ---------------------------------------------------------

def test_a_text_file_that_is_not_utf8_text_leaves_the_windows_voice(fake):
    _silent_wav(fake.dir / "english.wav")
    (fake.dir / "english.txt").write_bytes(bytes([0x63, 0x61, 0x66, 0xE9]))   # "caf" plus a Latin-1 e-acute: not UTF-8
    assert benchmark.builtin_recording() is None


def test_an_own_english_recording_is_a_second_test_named_after_the_file(fake, two_stream_file):
    said = "We sold twenty-five tickets."
    fake.heard.update({"small": "we sold 25 tickets", "small.en": "We sold tickets."})
    rec = {"path": str(two_stream_file), "track": 1, "language": "en", "text": said}
    info, steps = {}, []
    out = benchmark.run(lambda f, m, *_: steps.append(m), names=["small", "small.en"], recording=rec, info=info)
    own = [r for r in out if r["test"] == two_stream_file.name]
    assert [(r["model"], r["wer"]) for r in own] == [("small", 0.0), ("small.en", 0.25)]   # English-only kept
    assert info["tests"][1] == {"test": two_stream_file.name, "source": "own", "said": said, "language": "en",
                                "language_name": "English", "left_out": [], "file": two_stream_file.name,
                                "path": str(two_stream_file), "track": 2}
    assert f"Reading {two_stream_file.name}" in steps


def test_another_language_leaves_the_english_only_models_out(fake, two_stream_file):
    fake.heard.update({"small": "", ("small", "pt"): "bom dia", "camoes": "bom dia a todos"})
    rec = {"path": str(two_stream_file), "track": 0, "language": "pt-PT", "text": "Bom dia a todos."}
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["small", "small.en", "camoes"], recording=rec, info=info)
    own = {r["model"]: r["wer"] for r in out if r["test"] == two_stream_file.name}
    assert own == {"small": 0.5, "camoes": 0.0}
    assert info["tests"][1]["left_out"] == ["small.en"] and info["tests"][1]["language_name"] == "Portuguese (Portugal)"
    assert {r["model"] for r in out if r["test"] == "English"} == {"small", "small.en"}   # CAMÕES isn't English


def test_auto_detect_listens_once_with_a_model_that_can_and_says_what_it_chose(fake, two_stream_file, monkeypatch):
    calls = []
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: calls.append(model.name) or {"es": 0.9, "en": 0.1})
    fake.heard.update({("medium", "es"): "hola a todos", ("small", "es"): "hola"})
    rec = {"path": str(two_stream_file), "track": 0, "language": None, "text": "Hola a todos"}
    info, steps = {}, []
    out = benchmark.run(lambda f, m, *_: steps.append(m), names=["small.en", "medium", "small"], recording=rec, info=info)
    assert calls == ["medium"]                                     # the first model that can tell, once
    assert [s for s in steps if s.startswith("Benchmarking")][0] == "Benchmarking Whisper medium (1/3)"
    assert f"Detecting the language of {two_stream_file.name}" in steps
    t = info["tests"][1]
    assert (t["language"], t["language_name"], t["detected"], t["left_out"]) == ("es", "Spanish", 0.9, ["small.en"])
    assert {r["model"]: r["wer"] for r in out if r["test"] == two_stream_file.name} == {"medium": 0.0, "small": round(2 / 3, 4)}


def _no_room_for(monkeypatch, *full):
    real = benchmark._load_model

    def load(name, *a):
        if name in full:
            raise RuntimeError("CUDA failed with error out of memory")
        return real(name, *a)
    monkeypatch.setattr(benchmark, "_load_model", load)


def test_a_detecting_model_the_card_has_no_room_for_leaves_it_to_the_next_that_can(fake, two_stream_file, monkeypatch):
    calls = []
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: calls.append(model.name) or {"es": 0.9})
    _no_room_for(monkeypatch, "large-v3")
    rec = {"path": str(two_stream_file), "track": 0, "language": None, "text": "Hola a todos"}
    info, asked = {}, ["large-v3", "small.en", "medium", "small"]
    out = benchmark.run(lambda f, m, *_: None, names=asked, recording=rec, info=info)
    assert calls == ["medium"] and asked == ["large-v3", "small.en", "medium", "small"]
    assert [s["model"] for s in info["skipped"]] == ["large-v3"] and info["tests"][1]["language"] == "es"
    assert [(r["test"], r["model"]) for r in out] == [
        ("English", "medium"), (two_stream_file.name, "medium"), ("English", "small.en"),
        ("English", "small"), (two_stream_file.name, "small")]


def test_with_no_room_for_any_detecting_model_the_others_still_run_the_built_in_test(fake, two_stream_file, monkeypatch):
    _no_room_for(monkeypatch, "large-v3", "medium")
    rec = {"path": str(two_stream_file), "track": 0, "language": None, "text": "Hola a todos"}
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["large-v3", "small.en", "medium"], recording=rec, info=info)
    assert [(r["test"], r["model"]) for r in out] == [("English", "small.en")]
    assert [t["test"] for t in info["tests"]] == ["English"]
    assert info["notes"][-1].startswith(f"{two_stream_file.name} wasn't tested: no model that can detect a language")


def test_detected_portuguese_follows_the_auto_portuguese_setting(fake, two_stream_file, monkeypatch):
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: {"pt": 0.8})
    modelstore.set_pt_default("pt-PT")
    rec = {"path": str(two_stream_file), "track": 0, "language": None, "text": "bom dia"}
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["small", "camoes"], recording=rec, info=info)
    assert info["tests"][1]["language"] == "pt-PT"
    assert {r["model"] for r in out if r["test"] == two_stream_file.name} == {"small", "camoes"}


def test_with_only_english_only_models_auto_detect_takes_english(fake, two_stream_file, monkeypatch):
    monkeypatch.setattr(benchmark, "language_probs", lambda model, audio: pytest.fail("nothing can detect"))
    fake.heard["small.en"] = "hello there"
    rec = {"path": str(two_stream_file), "track": 0, "language": None, "text": "Hello there."}
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["small.en", "base.en"], recording=rec, info=info)
    assert info["tests"][1]["language"] == "en" and info["tests"][1]["assumed"] is True
    assert [r["model"] for r in out if r["test"] == two_stream_file.name] == ["small.en", "base.en"]


def test_a_recording_that_has_vanished_is_said_and_the_built_in_test_still_runs(fake, tmp_path):
    gone = tmp_path / "gone" / "talk.wav"
    info = {}
    out = benchmark.run(lambda f, m, *_: None, names=["small"], info=info,
                        recording={"path": str(gone), "track": 0, "language": "en", "text": "hi"})
    assert [r["test"] for r in out] == ["English"] and [t["test"] for t in info["tests"]] == ["English"]
    assert info["notes"] == [f"talk.wav wasn't tested: it is no longer at {gone.parent}."]


def test_a_long_recording_reports_progress_while_it_transcribes(fake, two_stream_file, monkeypatch):
    """Each chunk is a checkpoint (Cancel stops it there), and the bar moves within the model's share."""
    seen = []

    def chunked(pipe, audio, lo=0.0, hi=1.0, **kw):
        from app.transcribe import _chunk
        for i in range(1, 5):
            _chunk.fn(lo + (hi - lo) * i / 4)
        return pipe.transcribe(audio, **kw)
    monkeypatch.setattr(benchmark, "_transcribe_counted", chunked)
    rec = {"path": str(two_stream_file), "track": 0, "language": "en", "text": "x"}
    benchmark.run(lambda f, m, *_: seen.append(round(f, 3)), names=["small", "medium"], recording=rec)
    assert seen == sorted(seen) and 0.25 < max(f for f in seen if f < 0.5) <= 0.5 and max(seen) == 1.0


def test_each_model_says_where_its_share_ends(fake, two_stream_file, monkeypatch):
    """step_end (#44): the preparation and warm-up start the first model's share; each model's ends
    at the next one's start."""
    seen = []
    benchmark.run(lambda f, m, end: seen.append((m, round(f, 3), round(end, 3))), names=["small", "medium"])
    assert all(end >= f for _, f, end in seen)
    assert ("Warming up the GPU", 0.0, 0.5) in seen
    first = {}                                     # each model's first report: where its share starts
    for m, f, end in seen:
        first.setdefault(m, (f, end))
    assert [v for m, v in first.items() if m.startswith("Benchmarking")] == [(0.0, 0.5), (0.5, 1.0)]


# --- the history ---------------------------------------------------------------------------------

def _run(run_id, date, **kw):
    return {"id": run_id, "date": date, "status": "done", "elapsed_s": 12.0, "error": None, "notes": [],
            "tests": [{"test": "English", "source": "voice", "said": "x", "language": "en"}],
            "expected": {"English": "x"},
            "results": [{"test": "English", "model": "small", "wer": 0.2, "speed_x": 10.0},
                        {"test": "English", "model": "medium", "wer": 0.1, "speed_x": 5.0}], **kw}


def test_the_history_says_how_many_models_tie_with_the_best(tmp_path):
    """Several models at the fewest word errors: best is the fastest of them, and tied says how many."""
    rows = [{"test": "English", "model": m, "wer": w, "speed_x": x}
            for m, w, x in (("large-v3", 0.0, 4.0), ("tiny.en", 0.0, 40.0), ("small", 0.0, 12.0), ("base", 0.1, 30.0))]
    out = benchmark.summary(_run("d" * 32, "2026-12-03T09:00:00+00:00", results=rows))
    assert out["best"] == {"test": "English", "model": "tiny.en", "wer": 0.0} and out["tied"] == 3
    assert benchmark.summary(_run("e" * 32, "", results=[]))["best"] is None


def test_the_history_keeps_lists_reads_and_removes_runs():
    a, b = "a" * 32, "b" * 32
    benchmark.keep(_run(a, "2026-12-01T10:00:00+00:00"))
    own = {"test": "talk.wav", "source": "own", "said": "y", "language": "pt", "file": "talk.wav", "path": "D:\\talk.wav"}
    benchmark.keep(_run(b, "2026-12-02T09:00:00+00:00", tests=[_run(b, "")["tests"][0], own],
                        results=_run(b, "")["results"] + [{"test": "talk.wav", "model": "small", "wer": 0.3, "speed_x": 9.0}]))
    runs, unreadable = benchmark.history()
    assert [r["id"] for r in runs] == [b, a] and unreadable == []               # newest first
    assert runs[0]["recording"] == {"file": "talk.wav", "path": "D:\\talk.wav"} and runs[0]["models"] == 2
    assert runs[0]["best"] == {"test": "talk.wav", "model": "small", "wer": 0.3}  # on the person's recording
    assert runs[1]["best"] == {"test": "English", "model": "medium", "wer": 0.1} and runs[1]["recording"] is None
    assert runs[0]["tied"] == runs[1]["tied"] == 1                              # no other model at its rate
    assert benchmark.kept(a)["results"][0]["model"] == "small" and benchmark.kept("c" * 32) is None
    assert benchmark.kept("../settings") is None and not benchmark.forget("../settings")
    assert benchmark.forget(a) and not benchmark.forget(a)
    assert [r["id"] for r in benchmark.history()[0]] == [b]
    assert benchmark.history_dir() == modelstore.SETTINGS_FILE.parent / "benchmark_history"


def test_a_run_kept_before_gpu_mb_existed_reads_with_it_null():
    """Runs kept before 2026-12-05 have no gpu_mb: they still read, the field null (never 0)."""
    old, new = "a" * 32, "b" * 32
    benchmark.keep(_run(old, "2026-12-01T10:00:00+00:00"))
    benchmark.keep(_run(new, "2026-12-05T10:00:00+00:00", results=[
        {"test": "English", "model": "small", "wer": 0.2, "speed_x": 10.0, "gpu_mb": 1062}]))
    assert [r["gpu_mb"] for r in benchmark.kept(old)["results"]] == [None, None]
    assert benchmark.kept(new)["results"][0]["gpu_mb"] == 1062
    assert [r["id"] for r in benchmark.history()[0]] == [new, old]


def test_a_damaged_or_newer_history_file_is_left_out_and_said():
    good, bad, newer = "a" * 32, "b" * 32, "c" * 32
    benchmark.keep(_run(good, "2026-12-01T10:00:00+00:00"))
    (benchmark.history_dir() / f"{bad}.json").write_text('{"version": 1, "id": "bb', "utf-8")
    (benchmark.history_dir() / f"{newer}.json").write_text(json.dumps({**_run(newer, "x"), "version": 2}), "utf-8")
    runs, unreadable = benchmark.history()
    assert [r["id"] for r in runs] == [good] and unreadable == [bad, newer]
    for run_id in (bad, newer):
        with pytest.raises(ValueError, match="can't be read: it is damaged, or from a newer version"):
            benchmark.kept(run_id)
    assert benchmark.forget(bad) and benchmark.history()[1] == [newer]


def test_the_server_starts_with_a_damaged_history():
    from fastapi.testclient import TestClient
    from app.main import create_app
    benchmark.history_dir().mkdir(parents=True)
    (benchmark.history_dir() / f"{'d' * 32}.json").write_bytes(b"\xff\xfe not json")
    r = TestClient(create_app()).get("/api/benchmarks")
    assert r.status_code == 200 and r.json() == {"runs": [], "unreadable": ["d" * 32]}
