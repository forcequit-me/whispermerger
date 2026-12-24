"""The wrong-language warning: a chosen Language that isn't what is spoken (app/language_check.py). The
rule, the check inside transcribe_track (no model, no voice detection), and the warning through a job, a
batch, Label Track, the CLI and the MCP tools."""

import json
import threading

import numpy as np
import pytest
import torch
import whisperx

import actions
import cli
from app import diarize, language_check, modelstore, routes, transcribe
from app.cache import Cache
from app.merge import merge
from app.models import MergedOutput
from tests.test_actions import _mcp, _until, api  # noqa: F401  (api: a fixture)

SR = 16000
ONE = "This sounds like English, but Language is set to Portuguese."


# --- the rule ----------------------------------------------------------------------------------

@pytest.mark.parametrize("chosen, spots, found", [
    ("pt", [({"en": 0.97, "pt": 0.01}, 30)] * 4, ("en", 0.97)),
    ("pt-PT", [({"en": 0.9, "pt": 0.05}, 12)], ("en", 0.9)),                       # a short file: one spot
    ("pt", [({"en": 0.9}, 30), ({"en": 0.7}, 30)], ("en", 0.8)),                   # the average counts
    ("pt", [({"en": 0.9}, 30), ({"en": 0.6}, 30)], None),                          # not sure enough
    ("pt", [({"en": 0.99}, 9)], None),                                             # too little speech
    ("pt", [({"en": 0.99}, 5), ({"en": 0.99}, 5)], ("en", 0.99)),                  # enough in all
    ("pt", [], None),                                                              # none at all
    ("pt", [({"en": 0.99}, 30), ({"pt": 0.6, "en": 0.4}, 30)], None),              # one spot in the chosen language
    ("pt", [({"en": 0.99}, 30), ({"gl": 0.3, "es": 0.3, "en": 0.4}, 30)], None),   # or in its relatives together
    ("pt-BR", [({"gl": 0.95}, 30)], None),
    ("no", [({"nn": 0.95}, 30)], None), ("hr", [({"sr": 0.95}, 30)], None), ("id", [({"ms": 0.95}, 30)], None),
    ("cs", [({"sk": 0.95}, 30)], None), ("hi", [({"ur": 0.95}, 30)], None), ("yue", [({"zh": 0.95}, 30)], None),
    ("no", [({"en": 0.95}, 30)], ("en", 0.95)),
])
def test_when_a_track_clearly_sounds_like_another_language(chosen, spots, found):
    got = language_check.disagreement(chosen, iter(spots))
    assert got == (found and (found[0], pytest.approx(found[1])))


def test_the_first_spot_that_fits_ends_the_check():
    def spots():
        yield {"pt": 0.8}, 30
        pytest.fail("one spot was enough")
    assert language_check.disagreement("pt-PT", spots()) is None


def _t(speaker, heard="en", language="pt"):
    return {"speaker": speaker, "language": language, "heard": heard}


@pytest.mark.parametrize("tracks, said", [
    ([], None),
    ([_t("Ann", None), _t("Bob", None)], None),
    ([_t(None)], ONE),
    ([_t(None), _t(None)], ONE),                                                   # joined files, one speaker
    ([_t(None), _t(None, "fr")], "This sounds like English and French, but Language is set to Portuguese."),
    ([_t("Ann"), _t("Bob", None)], "Ann sounds like English, but Language is set to Portuguese."),
    ([_t("Ann"), _t("Bob"), _t("Ann")], "Ann and Bob sound like English, but Language is set to Portuguese."),
    ([_t(n) for n in "ABC"], "A, B and C sound like English, but Language is set to Portuguese."),
    ([_t(n) for n in "ABCDE"], "A, B and 3 others sound like English, but Language is set to Portuguese."),
    ([_t("Ann"), _t("Bob", "fr")], "Ann sounds like English, Bob like French, but Language is set to Portuguese."),
    ([_t(None, "cy", "pt-PT")], "This sounds like Welsh, but Language is set to Portuguese (Portugal)."),
])
def test_the_sentence(tracks, said):
    assert language_check.sentence(tracks) == said


def test_every_language_whisper_can_hear_has_a_name():
    from faster_whisper.tokenizer import _LANGUAGE_CODES
    assert [c for c in _LANGUAGE_CODES if modelstore.language_name(c) == c] == []


# --- the check in transcribe_track ---------------------------------------------------------------

@pytest.fixture
def track(monkeypatch, tmp_path):
    """transcribe_track(language=...) on a stand-in recording of 200 s, all speech. `track.probs`: what each
    spot sounds like; `track.log`: what happened, in order; `track.told`: what the run was told."""
    class T:
        probs, log, told = [{"en": 0.95, "pt": 0.02}], [], []
        audio = np.ones(200 * SR, dtype=np.float32)
        cache = None

        def __call__(self, **kw):
            with transcribe.hearing(lambda heard: (self.told.append(heard), self.log.append("told"))):
                return transcribe.transcribe_track(wav, cache=self.cache, **kw)
    t = T()
    wav = tmp_path / "x.wav"
    wav.write_bytes(b"stand-in")

    class Model:
        def transcribe(self, audio, batch_size, language):
            t.log.append("text")
            return {"language": language, "segments": [{"start": 0.0, "end": 1.0, "text": " olá"}]}

    def listen(pipe, window):
        assert isinstance(pipe, Model)                          # the model that writes the text: no second one
        t.log.append("listen")
        return t.probs[(t.log.count("listen") - 1) % len(t.probs)]

    monkeypatch.setattr(modelstore, "ensure", lambda e: None)
    monkeypatch.setattr(whisperx, "load_audio", lambda p: t.audio)
    monkeypatch.setattr(transcribe, "has_align_model", lambda code: False)
    monkeypatch.setattr(transcribe, "_load_model", lambda name, *a: t.log.append(f"load {name}") or Model())
    monkeypatch.setattr(transcribe, "_window_probs", listen)
    monkeypatch.setattr(diarize, "speech_spans", lambda chunk: [(0.0, len(chunk) / SR)] if chunk.any() else [])
    return t


def test_a_clear_disagreement_is_recorded_and_told_before_the_text_is_written(track):
    out = track(language="pt")
    assert (out["heard"], out["heard_confidence"]) == ("en", 0.95)
    assert out["language"] == "pt" and [s["text"] for s in out["segments"]] == [" olá"]      # the run is as before
    assert track.log == ["load large-v3", *["listen"] * 4, "told", "text"]
    assert track.told == [{"speaker": None, "language": "pt", "heard": "en"}]


def test_the_right_language_costs_one_spot_and_leaves_the_result_as_it_was(track):
    track.probs = [{"pt": 0.9}]
    assert set(track(language="pt-PT")) == {"language", "segments", "model"}
    assert track.log == ["load large-v3", "listen", "text"] and not track.told


@pytest.mark.parametrize("audio", [np.ones(8 * SR, dtype=np.float32), np.zeros(200 * SR, dtype=np.float32)],
                         ids=["short", "silent"])
def test_a_short_or_silent_track_gives_no_warning(track, audio):
    track.audio = audio
    assert "heard" not in track(language="pt") and not track.told


@pytest.mark.parametrize("model, language", [("small.en", "en"), ("camoes", "pt-PT")])
def test_a_model_that_cant_tell_languages_apart_doesnt_listen(track, monkeypatch, model, language):
    if model == "camoes":
        monkeypatch.setattr(modelstore, "portugal_model", lambda: "camoes")
    assert "heard" not in track(language=language, model_name=model)
    assert track.log == [f"load {model}", "text"]


def test_auto_detect_is_not_checked_a_second_time(track):
    out = track()
    assert out["language"] == "en" and "heard" not in out and not track.told
    assert track.log == ["load large-v3", *["listen"] * 4, "load large-v3", "text"] or \
        track.log == ["load large-v3", *["listen"] * 4, "text"]


def test_a_check_that_fails_never_fails_the_run(track, monkeypatch, capsys):
    monkeypatch.setattr(transcribe, "_window_probs", lambda *a: (_ for _ in ()).throw(RuntimeError("CUDA out of memory")))
    out = track(language="pt")
    assert "heard" not in out and out["segments"] and track.log[-1] == "text"
    from app import serverlog
    entry = next(e for e in serverlog.read(limit=50)["entries"] if "couldn't check the chosen language" in str(e))
    assert "CUDA out of memory" in str(entry)


def test_a_cancel_still_cancels_after_the_check(track, monkeypatch):
    class Stop(Exception):
        pass

    def progress(f, **kw):
        raise Stop
    monkeypatch.setattr(transcribe, "_transcribe_counted", lambda *a, **kw: progress(0.5))
    with transcribe.chunk_progress(progress), pytest.raises(Stop):
        track(language="pt")
    assert "told" in track.log


def test_the_voice_detection_stays_on_one_thread_after_the_check(track, monkeypatch):
    """Its load sets that once; on many threads the next run's voice detection takes minutes on a busy PC."""
    before = torch.get_num_threads()
    monkeypatch.setattr(diarize, "speech_spans", lambda chunk: torch.set_num_threads(1) or [])
    torch.set_num_threads(3)
    try:
        track(language="pt")
        assert torch.get_num_threads() == 1
    finally:
        torch.set_num_threads(before)


def test_a_reused_result_warns_again_and_an_older_one_stays_usable(track, tmp_path):
    track.cache = Cache(tmp_path / "cache")
    first = track(language="pt")
    track.log.clear(), track.told.clear()
    assert track(language="pt") == first and track.log == ["told"]                 # nothing loaded or listened to
    assert track.told == [{"speaker": None, "language": "pt", "heard": "en"}]
    for f in (tmp_path / "cache").rglob("*.json"):                                 # as saved before the check existed
        f.write_text(json.dumps({k: v for k, v in first.items() if not k.startswith("heard")}), "utf-8")
    track.log.clear()
    assert "heard" not in track(language="pt") and track.log == []


# --- in the transcript ---------------------------------------------------------------------------

def _out(text="hello", heard="en", language="pt", **kw):
    return {"language": language, "segments": [{"start": 0.0, "end": 1.0, "text": text}],
            **({"heard": heard, "heard_confidence": 0.95} if heard else {}), **kw}


def test_the_transcript_keeps_it_and_leaves_it_out_when_there_is_none():
    d = merge([_out(), _out(heard=None)], ["Ann", "Bob"]).model_dump(mode="json")
    assert d["languages"][0]["heard"] == "en" and d["languages"][0]["heard_confidence"] == 0.95
    assert not any(k.startswith("heard") for k in d["languages"][1])
    again = MergedOutput(**d)                                      # as the page sends an edited transcript back
    assert again.language_warning() == "Ann sounds like English, but Language is set to Portuguese."
    assert merge([_out(heard=None)], ["Ann"]).language_warning() is None


# --- through a run: page, CLI and MCP ----------------------------------------------------------------

@pytest.fixture
def heard(api, monkeypatch):  # noqa: F811
    """Each track sounds like English; with `heard.gate` cleared, a track waits there once that is known."""
    class H:
        gate = threading.Event()
        client = api
        outputs = None                                             # one per track, in order; None: all alike

    h = H()
    h.gate.set()

    def stub(wav, **kw):
        out = h.outputs.pop(0) if h.outputs else _out()
        transcribe._report_heard(out)
        h.gate.wait(10)
        return out
    monkeypatch.setattr(routes.api, "transcribe_track", stub)
    yield h
    h.gate.set()


def _done(job):
    _until(lambda: actions.get_progress(job)["status"] == "done", 30)
    return actions.get_progress(job)


def test_a_job_says_it_while_it_runs_and_afterwards(heard, two_stream_file):
    heard.gate.clear()
    job = actions.transcribe([str(two_stream_file)], names=["Ann", "Bob"], language="pt")["job_id"]
    _until(lambda: actions.get_progress(job).get("language_warning"), 30)
    first = actions.get_progress(job)
    assert first["status"] == "running"
    assert first["language_warning"] == "Ann sounds like English, but Language is set to Portuguese."
    heard.gate.set()
    both = "Ann and Bob sound like English, but Language is set to Portuguese."
    assert _done(job)["language_warning"] == both
    assert heard.client.get(f"/api/progress/{job}").json()["language_warning"] == both
    assert actions.get_transcript(job)["language_warning"] == both == actions.get_transcript(job, full=True)["language_warning"]

    actions.edit_lines(job, rename_from="Ann", rename_to="Cem")
    assert actions.get_progress(job)["language_warning"].startswith("Cem and Bob sound")
    actions.edit_lines(job, remove_speaker="Bob")                 # one speaker left: no name needed
    assert actions.get_transcript(job)["language_warning"] == ONE == actions.get_progress(job)["language_warning"]


def test_a_run_without_one_answers_as_before(heard, two_stream_file):
    heard.outputs = [_out(heard=None)] * 2
    job = actions.transcribe([str(two_stream_file)], language="pt", wait=True)
    assert "language_warning" not in job and "language_warning" not in actions.get_progress(job["job_id"])
    assert "language_warning" not in actions.get_transcript(job["job_id"])
    assert heard.client.get(f"/api/progress/{job['job_id']}").json()["language_warning"] is None


def test_the_cli_the_mcp_tools_and_a_json_file_say_it(heard, two_stream_file, tmp_path, capsys):
    assert cli.main(["transcribe", str(two_stream_file), "--tracks", "1", "--language", "pt",
                     "--out", str(tmp_path), "--formats", "json"]) == 0
    said = capsys.readouterr()
    assert said.err.count(f"warning: {ONE}") == 1 and f"language_warning: {ONE}" in said.out
    saved = str(next(tmp_path.glob("*.json")))
    assert actions.get_transcript(saved)["language_warning"] == ONE
    assert cli.main(["get-transcript", saved]) == 0
    said = capsys.readouterr()
    assert f"warning: {ONE}" in said.err and ONE not in said.out and "hello" in said.out
    assert ONE in _mcp("get_transcript", {"source": saved}).content[0].text


def test_each_batch_row_says_its_own(heard, two_stream_file, tmp_path, capsys):
    heard.outputs = [_out(), _out(heard=None), _out(heard=None), _out(heard="fr")]
    b = actions.run_batch([], projects=[
        {"paths": [str(two_stream_file)], "names": ["Ann", "Bob"], "per_file": False},
        {"paths": [str(two_stream_file)], "names": ["Ann", "Bob"], "per_file": True}],
        out=str(tmp_path), language="pt", wait=True)
    joined, single = "Ann sounds like English, but Language is set to Portuguese.", \
        "Bob sounds like French, but Language is set to Portuguese."
    assert [i["language_warning"] for i in b["items"]] == [joined, single] and "language_warning" not in b
    rows = heard.client.get(f"/api/batch/{b['batch_id']}").json()["projects"]
    assert rows[0]["language_warning"] == joined
    assert rows[1]["language_warning"] is None and rows[1]["files"][0]["language_warning"] == single
    assert single in _mcp("get_batch", {"batch_id": b["batch_id"]}).content[0].text
    assert actions.get_transcript(b["batch_id"], project=2, file=1)["language_warning"] == single

    heard.outputs = [_out(heard=None)] * 4                         # run again in the right language: gone
    actions.retry_batch(b["batch_id"], projects=[1, 2])
    _until(lambda: actions.get_batch(b["batch_id"])["status"] == "done", 30)
    assert not any("language_warning" in i for i in actions.get_batch(b["batch_id"])["items"])


def test_a_batch_row_says_it_while_it_runs(heard, two_stream_file, tmp_path, capsys):
    heard.gate.clear()
    b = actions.run_batch([str(two_stream_file)], tracks=[1], out=str(tmp_path), language="pt")["batch_id"]
    _until(lambda: actions.get_batch(b)["items"][0].get("language_warning"), 30)
    assert actions.get_batch(b)["items"][0]["status"] == "running"
    assert actions.get_batch(b)["items"][0]["language_warning"] == ONE
    heard.gate.set()
    _until(lambda: actions.get_batch(b)["status"] == "done", 30)
    capsys.readouterr()
    assert cli.main(["run-batch", str(two_stream_file), "--tracks", "1", "--out", str(tmp_path),
                     "--language", "pt", "--wait"]) == 0
    assert capsys.readouterr().err.count(f"warning: two_stream.mkv: {ONE}") == 1


def test_label_track_names_the_speaker(tmp_path):
    import soundfile as sf
    wav = tmp_path / "t.wav"
    sf.write(str(wav), np.zeros(4 * SR, dtype=np.float32), SR)
    told, outs = [], [_out(), _out(heard=None)]

    def stub(path):
        out = outs.pop(0)
        transcribe._report_heard(out)
        return out
    with transcribe.hearing(told.append):
        merged = diarize.transcribe_regions(wav, {"Ann": [(0.0, 2.0)], "Bob": [(2.0, 4.0)]}, stub)
    assert [t["speaker"] for t in told] == ["Ann"]
    assert merged.language_warning() == "Ann sounds like English, but Language is set to Portuguese."
