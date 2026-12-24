"""The Portugal model setting and the first pass (2026-12-08). European Portuguese runs on Whisper
large-v3 by default, CAMÕES when chosen; Portugal punctuation adds large-v3's marks to CAMÕES only.
With CAMÕES and punctuation, a run of many tracks used to load CAMÕES and large-v3 for every track
(39 short pieces: 347 s against 51 s); the first pass now runs large-v3 on the tracks first, so each
model loads once, and the words come out the same. Stand-in models, no GPU."""

import threading
import time
from functools import partial
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import whisperx

from app import modelstore as ms
from app import transcribe
from app.batch import BatchRegistry, ProjectInput, Status, run_batch
from app.models import InputSource, Track
from app.pipeline import PreparedSource, run_merge_pipeline, run_per_file_pipeline


class _Model:
    """A stand-in Whisper model: its text names the audio (its first sample) and the model, so a
    text from the wrong audio or model shows. CAMÕES writes lowercase without punctuation."""
    def __init__(self, name, hook=None):
        self.name, self.hook = name, hook

    def __call__(self, inputs, *a, **k):         # _transcribe_counted wraps it
        return iter(())

    def transcribe(self, audio, batch_size, language):
        if self.hook:
            self.hook(self.name)
        k = int(round(float(audio[0]) * 100))
        text = f" bom dia número {k}" if self.name.startswith("camoes") else f" Bom dia, número {k}."
        return {"language": language, "segments": [{"start": 0.0, "end": 1.0, "text": text}]}


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """Model builds counted (the real _load_model keeps one model, as on the card), audio read with
    soundfile, no word timing, no downloads. rig.files: four one-track WAVs, each its own audio."""
    class Rig:
        builds: list = []
        hook = None
    r = Rig()
    r.builds = []
    monkeypatch.setattr(transcribe, "_build_model", lambda name, *a: r.builds.append(name) or _Model(name, r.hook))
    monkeypatch.setattr(whisperx, "load_audio", lambda p: sf.read(p, dtype="float32")[0])
    monkeypatch.setattr(transcribe, "has_align_model", lambda lang: False)
    monkeypatch.setattr(ms, "ensure", lambda e: None)
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id in ("whisper:large-v3", "whisper:camoes"))
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: {"pt": 0.9, "es": 0.1})
    transcribe._load_model.cache_clear()
    r.files = []
    for k in range(4):
        wav = tmp_path / f"piece{k}.wav"
        sf.write(wav, np.full(16000, (k + 1) / 100, dtype=np.float32), 16000)
        r.files.append(wav)
    yield r
    transcribe._load_model.cache_clear()


def _prepared(files):
    return [PreparedSource(path=str(f), input=InputSource(filename=f.name, duration=1.0, sequence=k,
                                                          tracks=[Track(track_index=0, speaker="S1")]))
            for k, f in enumerate(files)]


def _per_file(files, fn):
    """Each file's transcript through the per-file pipeline (as a Batch project, one per file)."""
    done, noop = {}, (lambda *a: None)
    run_per_file_pipeline(_prepared(files), fn, list(range(len(files))),
                          on_start=noop, on_track=noop, on_error=lambda i, p, e: done.update({i: e}),
                          on_skip=noop, is_file_cancelled=lambda i: False,
                          on_done=lambda i, p, merged: done.update({i: [s.text for s in merged.segments]}))
    return [done[i] for i in range(len(files))]


def _track_by_track(files, **kw):
    """The same files one at a time, outside a pipeline: no first pass (the order before the fix)."""
    return [[s["text"].strip() for s in transcribe.transcribe_track(f, **kw)["segments"]] for f in files]


def test_european_portuguese_uses_large_v3_by_default_even_with_punctuation_on(rig):
    ms.set_pt_punctuation(True)                    # an existing user's setting: kept, does nothing now
    assert ms.pt_model() == "large-v3" and not ms.punctuation_pass()
    out = transcribe.transcribe_track(rig.files[0], language="pt-PT")
    assert out["model"] == "whisper:large-v3" and out["segments"][0]["text"] == " Bom dia, número 1."
    assert _per_file(rig.files, partial(transcribe.transcribe_track, language="pt-PT")) \
        == [[f"Bom dia, número {k}."] for k in range(1, 5)]
    assert rig.builds == ["large-v3"]              # one model, no second pass


def test_camoes_with_punctuation_loads_each_model_once_with_the_same_words(rig):
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    before = _track_by_track(rig.files, language="pt-PT")
    assert before == [[f"Bom dia, número {k}."] for k in range(1, 5)]   # CAMÕES's words, large-v3's marks
    assert len(rig.builds) == 8                    # the old order: both models for every track

    rig.builds.clear()
    transcribe._load_model.cache_clear()
    assert _per_file(rig.files, partial(transcribe.transcribe_track, language="pt-PT")) == before
    assert rig.builds == ["large-v3", "camoes"]

    rig.builds.clear()                             # Transcribe & Merge: the files joined, the same
    transcribe._load_model.cache_clear()
    seen = []
    out = run_merge_pipeline(_prepared(rig.files), partial(transcribe.transcribe_track, language="pt-PT"),
                             progress_cb=lambda f, m, *_: seen.append((f, m)))
    assert [s.text for s in out.segments] == [t[0] for t in before]
    assert rig.builds == ["large-v3", "camoes"]
    fractions = [f for f, _ in seen]
    assert fractions == sorted(fractions)          # the bar never goes back
    assert any(m.startswith("Punctuation (large-v3) · track 4/4") for _, m in seen)
    assert any(m.startswith("Transcribing track 1/4") and f >= 0.5 for f, m in seen)   # second half


def test_auto_detect_treating_portuguese_as_portugal_follows_the_setting(rig):
    ms.set_pt_default("pt-PT")
    out = transcribe.transcribe_track(rig.files[0])
    assert (out["language"], out["model"], out["language_probability"]) == ("pt-PT", "whisper:large-v3", 0.9)

    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    rig.builds.clear()
    transcribe._load_model.cache_clear()
    before = _track_by_track(rig.files)
    rig.builds.clear()
    transcribe._load_model.cache_clear()
    assert _per_file(rig.files, transcribe.transcribe_track) == before
    assert rig.builds == ["large-v3", "camoes"]    # the language check runs on large-v3 in the first pass


def test_the_cache_keeps_camoes_and_large_v3_results_apart(rig, tmp_path):
    from app.cache import Cache
    cache = Cache(tmp_path / "cache")
    ms.set_pt_default("pt-PT")
    for kw in ({"language": "pt-PT"}, {}):         # chosen, and Auto-detect treating it as Portugal's
        ms.set_pt_model("large-v3")
        assert transcribe.transcribe_track(rig.files[0], cache=cache, **kw)["model"] == "whisper:large-v3"
        ms.set_pt_model("camoes")
        assert transcribe.transcribe_track(rig.files[0], cache=cache, **kw)["model"] == "whisper:camoes"
        ms.set_pt_model("large-v3")                # and back: its own saved result
        assert transcribe.transcribe_track(rig.files[0], cache=cache, **kw)["model"] == "whisper:large-v3"


def test_the_compressed_camoes_text_is_not_kept_once_the_full_one_is_there(rig, tmp_path, monkeypatch):
    """Auto-detect treating Portuguese as Portugal's saved both CAMÕES models' text under one key."""
    from app.cache import Cache, cache_key
    cache = Cache(tmp_path / "cache")
    ms.set_pt_default("pt-PT")
    ms.set_pt_model("camoes")
    on_disk = {"camoes-int8"}
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id.partition(":")[2] in on_disk | {"large-v3"})
    wav = rig.files[0]
    usual = cache_key(wav, "large-v3", transcribe.ALIGN_TAG, "auto:pt-PT")

    def run():
        tally = transcribe.cache_tally()
        return transcribe.transcribe_track(wav, cache=cache)["model"], transcribe.reused_since(tally)

    assert run() == ("whisper:camoes-int8", False) and run() == ("whisper:camoes-int8", True)
    assert cache.get(usual) is None
    on_disk.add("camoes")                                             # the full model is downloaded
    assert run() == ("whisper:camoes", False) and run() == ("whisper:camoes", True)
    full = cache.get(usual)
    assert full["model"] == "whisper:camoes"                          # under the key it always had
    on_disk.remove("camoes")
    assert run() == ("whisper:camoes-int8", True)                     # each has its own

    # Saved by an earlier version, all under the usual key.
    for p in cache.dir.glob("*.json"):
        p.unlink()
    cache.put(usual, {**full, "model": "whisper:camoes-int8"})
    assert run() == ("whisper:camoes-int8", True)                     # the compressed one's: still good for itself
    on_disk.add("camoes")
    assert run() == ("whisper:camoes", False)                         # not for the full one
    cache.put(usual, {k: v for k, v in full.items() if k != "model"})
    assert transcribe.transcribe_track(wav, cache=cache).get("model") is None   # one that names no model: kept


def test_other_languages_keep_their_saved_auto_detect_results(rig, tmp_path, monkeypatch):
    """With "treat as Portugal", only a track that turns out European Portuguese gets a key of its
    own for large-v3: results saved for other languages (before the Portugal model setting, when the
    key had no model in it) are still reused, and so is a saved CAMÕES result when CAMÕES is chosen."""
    from app.cache import Cache
    cache = Cache(tmp_path / "cache")
    ms.set_pt_default("pt-PT")
    ms.set_pt_model("camoes")                      # as every run was before the setting
    english, portuguese = rig.files[0], rig.files[1]
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: {"en": 0.9, "pt": 0.1})
    assert transcribe.transcribe_track(english, cache=cache)["language"] == "en"
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: {"pt": 0.9, "es": 0.1})
    assert transcribe.transcribe_track(portuguese, cache=cache)["model"] == "whisper:camoes"

    ms.set_pt_model("large-v3")                    # the new default
    rig.builds.clear()
    transcribe._load_model.cache_clear()
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: {"en": 0.9, "pt": 0.1})
    assert transcribe.transcribe_track(english, cache=cache)["language"] == "en"
    assert rig.builds == []                        # reused
    monkeypatch.setattr(transcribe, "language_probs", lambda pipe, audio: {"pt": 0.9, "es": 0.1})
    assert transcribe.transcribe_track(portuguese, cache=cache)["model"] == "whisper:large-v3"
    assert rig.builds == ["large-v3"]              # CAMÕES's result isn't taken for large-v3's

    rig.builds.clear()
    ms.set_pt_model("camoes")
    assert transcribe.transcribe_track(portuguese, cache=cache)["model"] == "whisper:camoes"
    ms.set_pt_model("large-v3")
    assert transcribe.transcribe_track(portuguese, cache=cache)["model"] == "whisper:large-v3"
    assert rig.builds == []                        # both saved results are still there


def test_a_failed_first_pass_leaves_the_track_to_the_usual_pass(rig, capsys):
    """Transcribe & Merge and Batch alike: large-v3 failing on one track in the first pass doesn't
    end the run; that track runs the usual way (CAMÕES, then large-v3) with the same words."""
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    expected = _track_by_track(rig.files, language="pt-PT")
    fn = partial(transcribe.transcribe_track, language="pt-PT")
    for run in ("joined", "per file"):
        calls = []

        def fail_once(name):
            calls.append(name)
            if calls == ["large-v3"]:              # the first file's first pass
                raise RuntimeError("out of memory")
        rig.hook = fail_once
        transcribe._load_model.cache_clear()
        if run == "joined":
            out = run_merge_pipeline(_prepared(rig.files), fn)
            assert [s.text for s in out.segments] == [t[0] for t in expected]
        else:
            assert _per_file(rig.files, fn) == expected
        assert "[first pass] piece0.wav: out of memory; its usual pass runs that track instead" in capsys.readouterr().out
        assert calls.count("large-v3") == 5        # 4 in the first pass, the failed one again in the usual pass


def test_a_cached_track_skips_the_first_pass(rig, tmp_path):
    from app.cache import Cache
    cache = Cache(tmp_path / "cache")
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    fn = partial(transcribe.transcribe_track, language="pt-PT", cache=cache)
    first = _per_file(rig.files, fn)
    rig.builds.clear()
    transcribe._load_model.cache_clear()
    assert _per_file(rig.files, fn) == first and rig.builds == []


def _batch(rig, tmp_path, hook):
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    reg = BatchRegistry()
    project = ProjectInput("pieces", _prepared(rig.files), per_file=True)
    batch = reg.create([project])
    batch.on_pause = transcribe.unload_models
    rig.hook = partial(hook, reg, batch)
    return reg, batch, project


def test_cancel_during_the_first_pass_ends_the_batch_canceled(rig, tmp_path):
    def hook(reg, batch, name):
        rig.calls.append(name)
        if len(rig.calls) == 2:                    # during the second file's first pass
            reg.cancel(batch.id)
    rig.calls = []
    reg, batch, project = _batch(rig, tmp_path, hook)
    run_batch(batch, [project], partial(transcribe.transcribe_track, language="pt-PT"),
              output_mode="folder", output_folder=str(tmp_path / "out"))
    assert batch.projects[0].status is Status.CANCELED
    assert all(f.status is Status.CANCELED for f in batch.projects[0].files)
    assert rig.builds == ["large-v3"]              # CAMÕES never loaded
    assert not list((tmp_path / "out").rglob("*.srt"))


def test_pause_during_the_first_pass_frees_the_card_and_resumes_with_the_same_words(rig, tmp_path):
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    expected = _track_by_track(rig.files, language="pt-PT")
    rig.builds.clear()
    transcribe._load_model.cache_clear()
    seen = {}

    def resume_when_parked(reg, batch):
        deadline = time.time() + 10
        while not batch.gpu_freed and time.time() < deadline:
            time.sleep(0.01)
        seen["parked"] = batch.gpu_freed
        seen["loaded"] = transcribe._load_model.cache_info().currsize
        seen["rows"] = [(f.status, round(f.progress, 2)) for f in batch.projects[0].files]
        reg.resume(batch.id)

    def hook(reg, batch, name):
        rig.calls.append(name)
        if rig.calls == ["large-v3", "large-v3"]:  # the second file's first pass
            reg.pause(batch.id)
            threading.Thread(target=resume_when_parked, args=(reg, batch)).start()
    rig.calls = []
    reg, batch, project = _batch(rig, tmp_path, hook)
    run_batch(batch, [project], partial(transcribe.transcribe_track, language="pt-PT"),
              output_mode="folder", output_folder=str(tmp_path / "out"))
    assert seen["parked"] and seen["loaded"] == 0  # parked between tracks, models unloaded
    # the first two files' first pass done (half of each row); the third, its audio read, is next
    assert seen["rows"] == [(Status.QUEUED, 0.5), (Status.QUEUED, 0.5), (Status.RUNNING, 0.0), (Status.QUEUED, 0.0)]
    rows = batch.projects[0].files
    assert all(f.status is Status.DONE and f.progress == 1.0 for f in rows)
    assert [[s.text for s in f.result.segments] for f in rows] == expected
    assert rig.builds == ["large-v3", "large-v3", "camoes"]   # loaded again after the pause, then CAMÕES once
    assert all(f.transcribed == 1 for f in rows)   # the first pass isn't counted as a finished track
