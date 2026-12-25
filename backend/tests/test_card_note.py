"""The hint for a Whisper model too big for the graphics card itself (transcribe.card_note): which models on
which cards, what it names instead, and where it shows. The card's size is set by each test: no card."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import actions
from app import modelstore as ms, routes, transcribe as t
from app.main import create_app
from tests.test_actions import _until, api  # noqa: F401  (api is a fixture)
from tests.test_page_keeps_work import _fn
from tests.test_page_typed_values import DOM, _js
from tests.test_same_speaker_name import needs_node

REAL_TOTAL = t._card_total_gb             # conftest stands in for it in every test
BACKEND = Path(__file__).resolve().parents[1]
BIG = {"large-v3", "large-v2", "camoes"}
MIDDLE = {"large-v3-turbo", "medium", "medium.en", "distil-large-v3", "distil-large-v3.5", "camoes-int8"}


def _card(monkeypatch, gb):
    """A card of `gb` GB as nvidia-smi gives it (1024 MiB each)."""
    monkeypatch.setattr(t, "_card_total_gb", lambda: gb and gb * 2**30 / 1e9)


@pytest.mark.parametrize("gb, noted", [(4, BIG | MIDDLE), (4.9, BIG), (5, BIG), (6, BIG), (6.4, BIG), (7.99, set()), (8, set()),
                                       (12, set()), (24, set()), (None, set())])
def test_which_models_have_one_on_which_card(monkeypatch, gb, noted):
    _card(monkeypatch, gb)
    assert {n for n in ms.WHISPER_MODELS if t.card_note(n)} == noted


def test_a_model_that_is_never_too_big_doesnt_ask_for_the_card(monkeypatch):
    monkeypatch.setattr(t, "_card_total_gb", lambda: 1 / 0)
    assert t.card_note("small") is None and t.card_note("not in the catalogue") is None


SLOW_6 = "is too big for this 6 GB graphics card and runs slowly on it: in a test with 6 GB, large-v3 took 3 to 4 times as long."


@pytest.mark.parametrize("gb, name, language, said", [
    (6, "large-v3", None, f"Whisper large-v3 {SLOW_6} Parakeet Ultra fits, or Whisper medium for a language it doesn't cover."),
    (6, "large-v3", "de", f"Whisper large-v3 {SLOW_6} Parakeet Ultra fits."),
    (6, "large-v3", "pt-BR", f"Whisper large-v3 {SLOW_6} Parakeet Ultra fits."),
    (6, "large-v3", "ja", f"Whisper large-v3 {SLOW_6} Whisper medium fits."),
    (6, "camoes", None, f"CAMÕES (European Portuguese) {SLOW_6} Parakeet Ultra fits, with Language on Auto-detect."),
    (4, "medium", None, "Whisper medium is too big for this 4 GB graphics card and is likely to run slowly on it. "
                        "Whisper small fits."),
    (4, "large-v3", "pt-PT", "Whisper large-v3 is too big for this 4 GB graphics card and is likely to run slowly on it. "
                             "Whisper small fits, with Language on Auto-detect."),
])
def test_what_it_says(monkeypatch, gb, name, language, said):
    _card(monkeypatch, gb)
    assert t.card_note(name, language) == said


def test_european_portuguese_gets_no_advice_that_changes_nothing(monkeypatch):
    """With "When Auto-detect hears Portuguese" on Portugal, Auto-detect leads to the Portugal model as well."""
    _card(monkeypatch, 6)
    always = "European Portuguese always runs on the Portugal model, whatever model is in use."
    for auto, ends in ((None, "Parakeet Ultra fits, with Language on Auto-detect."), ("pt-BR", "Auto-detect."), ("pt-PT", always)):
        ms.set_pt_default(auto)
        assert t.card_note("large-v3", "pt-PT").endswith(ends) and t.card_note("camoes").endswith(ends)
    assert "Portugal model" not in t.card_note("large-v3", "de") + t.card_note("large-v3")


def test_the_punctuation_of_camoes_compressed_loads_large_v3(monkeypatch):
    ms.set_pt_model("camoes")
    ms.set_pt_punctuation(True)
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id == "whisper:camoes-int8")
    for gb, noted in ((4, True), (6, True), (8, False)):
        _card(monkeypatch, gb)
        assert (t.run_card_note("pt-PT") or "").startswith("Whisper large-v3 is too big") == noted
    _card(monkeypatch, 6)
    ms.set_active_whisper("medium")
    assert t.run_card_note("de") is None                                   # only where the punctuation is added


# --- the card's size ------------------------------------------------------------------------------------------

@pytest.fixture
def smi(monkeypatch):
    """nvidia-smi's answers to the real _card_total_gb: a text, or None for no answer."""
    monkeypatch.setattr(t, "_card_total_gb", REAL_TOTAL)
    monkeypatch.setattr(t, "_total_gb", None)
    says = {"text": None, "asked": 0}

    def run(cmd, **kw):
        assert cmd[0] == "nvidia-smi"
        says["asked"] += 1
        if says["text"] is None:
            raise OSError("no nvidia-smi")
        return type("Out", (), {"stdout": says["text"]})()

    monkeypatch.setattr(t.subprocess, "run", run)
    return says


def test_one_card_is_the_card_and_a_failed_reading_is_read_again(smi):
    assert t._card_total_gb() is None and t.card_notes() == {} and smi["asked"] == 2     # once for all models
    smi["text"] = "GPU-a, [N/A]\n"
    assert t._card_total_gb() is None
    smi["text"] = "GPU-a, 12288\n"
    assert t._card_total_gb() == 12288 * 2**20 / 1e9                       # what the other rules always got
    asked = smi["asked"]
    assert t._card_total_gb() and t.card_notes() == {} and smi["asked"] == asked         # then never again


def test_with_several_cards_pytorch_says_which_once_it_is_loaded(smi, monkeypatch):
    smi["text"] = "GPU-a, 6144\nGPU-b, 12288\n"
    monkeypatch.setitem(sys.modules, "torch", None)
    assert t._card_total_gb() is None                                      # not loaded: no hint, no import
    loaded = lambda busy: SimpleNamespace(__spec__=SimpleNamespace(_initializing=busy), cuda=SimpleNamespace(
        current_device=lambda: 0, get_device_properties=lambda d: SimpleNamespace(uuid="b")))
    monkeypatch.setitem(sys.modules, "torch", loaded(True))
    assert t._card_total_gb() is None                                      # another thread is importing it
    monkeypatch.setitem(sys.modules, "torch", loaded(False))
    assert t._card_total_gb() == 12288 * 2**20 / 1e9


FRESH = """
import subprocess, sys, threading, time
from types import SimpleNamespace
from pathlib import Path
real_run = subprocess.run
subprocess.run = lambda cmd, *a, **kw: SimpleNamespace(stdout="GPU-a, 6144\\n") if cmd[0] == "nvidia-smi" else real_run(cmd, *a, **kw)
from starlette.testclient import TestClient
from app import batch, jobs, modelstore, transcribe as t
from app.cache import Cache
from app.main import create_app
heavy = lambda: [m for m in ("torch", "transformers", "whisperx") if m in sys.modules]
assert not heavy()
modelstore.SETTINGS_FILE = Path(sys.argv[2]) / "settings.json"
app = create_app()
app.state.cache = Cache(Path(sys.argv[2]) / "cache")
c = TestClient(app, base_url="http://localhost")
f = c.post("/api/add-path", json={"paths": [sys.argv[1]]}).json()[0]
source = {"file_id": f["file_id"], "tracks": f["source"]["tracks"]}
bodies = {"/api/transcribe": {"sources": [source], "language": "en"},
          "/api/diarize": {"file_id": f["file_id"], "speakers": {"A": [[0.0, 1.0]]}, "language": "en"},
          "/api/batch": {"projects": [{"name": "P", "sources": [source]}], "language": "en", "output_mode": "source"}}

# 1. By the time a run would start, its hint is worked out, and no heavy library was imported for it.
order, note, runs = [], t.run_card_note, (jobs.JobRegistry.run, batch.BatchRegistry.run)
from app.routes import api
api.run_card_note = lambda language: order.append("hint") or note(language)
jobs.JobRegistry.run = batch.BatchRegistry.run = lambda self, *a, **kw: order.append("run")
for path, body in bodies.items():
    order.clear()
    said = c.post(path, json=body).json()["card_note"]
    assert order == ["hint", "run"], (path, order)
    assert said.startswith("Whisper large-v3 is too big for this 6 GB"), said
    assert not heavy(), (path, heavy())
jobs.JobRegistry.run, batch.BatchRegistry.run = runs

# 2. The first run of the process, on a stand-in model, does all the importing itself and ends done.
class Pipe:
    def transcribe(self, audio, batch_size, language):
        return {"language": language, "segments": [{"start": 0.0, "end": 1.0, "text": "hello"}]}
    def __call__(self, inputs): return iter(())
t._load_model, t._listen = (lambda *a: Pipe()), (lambda *a: {})
modelstore.ensure = lambda entry: None
modelstore.align_entry = lambda lang: None
job = c.post("/api/transcribe", json=bodies["/api/transcribe"]).json()["job_id"]
while (p := c.get("/api/progress/" + job).json())["status"] in ("pending", "running"):
    time.sleep(0.05)
assert p["status"] == "done", p["error"]
assert heavy(), "the run imported nothing: this checks nothing"
print("fresh run done")
"""


def test_the_first_run_of_a_fresh_server(two_stream_file, tmp_path):
    """The hint was worked out after the run had started, and imported PyTorch beside the run doing the same: the
    run failed ("cannot import name 'Wav2Vec2ForCTC' from 'transformers'"), and the answer took 5 s."""
    out = subprocess.run([sys.executable, "-W", "ignore", "-c", FRESH, str(two_stream_file), str(tmp_path)], cwd=BACKEND,
                         env={**os.environ, "CUDA_VISIBLE_DEVICES": "-1"}, capture_output=True, text=True, timeout=100)
    assert "fresh run done" in out.stdout, out.stderr[-1500:]


def test_a_run_is_told_about_the_model_that_writes_its_text(monkeypatch):
    _card(monkeypatch, 6)
    assert t.run_card_note().startswith("Whisper large-v3 is too big")     # in use by default
    ms.set_active_whisper("medium")
    assert t.run_card_note() is None and t.run_card_note("de") is None
    assert t.run_card_note("pt-PT").startswith("Whisper large-v3 is")      # the Portugal model, whatever is in use
    ms.set_pt_model("camoes")
    monkeypatch.setattr(ms, "is_installed", lambda e: e.id == "whisper:camoes-int8")
    assert t.run_card_note("pt-PT") is None                                # compressed: small enough for 6 GB
    ms.set_active_speech("speech:parakeet-ultra")
    assert t.run_card_note() is None and t.run_card_note("de") is None
    assert t.run_card_note("ja").endswith("Whisper medium fits.")          # not covered: large-v3 writes it


def test_the_page_the_cli_and_mcp_have_it(api, monkeypatch, two_stream_file, tmp_path):
    said = []
    monkeypatch.setattr(actions, "progress_out", said.append)
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **kw: {"language": "en", "segments": []})
    run = lambda **kw: actions.transcribe([str(two_stream_file)], **kw)
    batch = lambda **kw: actions.run_batch([str(two_stream_file)], out=str(tmp_path), formats=["txt"], **kw)
    for gb, has in ((8, False), (6, True)):
        _card(monkeypatch, gb)
        listed = {m["id"]: m for m in actions.list_models("all")["models"]}
        assert {i for i, m in listed.items() if "card_note" in m} == ({f"whisper:{n}" for n in BIG} if has else set())
        note = listed["whisper:large-v3"].get("card_note")
        assert [x.get("card_note") for x in (run(), run(wait=True), batch(), batch(wait=True))] == [note] * 4
        assert [m for m in said if m.startswith("note: ")] == [f"note: {note}"] * (2 * has)     # once per run waited for
    assert run(language="ja")["card_note"].endswith("Whisper medium fits.")
    _until(lambda: not actions.status()["gpu_busy"])                      # no run outlives the test


def test_label_track_starts_with_it(monkeypatch, two_stream_file):
    _card(monkeypatch, 6)
    monkeypatch.setattr(routes.api, "transcribe_track", lambda wav, **kw: {"language": "en", "segments": []})
    client = TestClient(create_app())
    f = client.post("/api/add-path", json={"paths": [str(two_stream_file)]}).json()[0]["file_id"]
    out = client.post("/api/diarize", json={"file_id": f, "speakers": {"A": [[0.0, 1.0]]}, "language": "en"}).json()
    assert out["card_note"].endswith("Parakeet Ultra fits.")
    _until(lambda: client.get(f"/api/progress/{out['job_id']}").json()["status"] == "done")


@needs_node
def test_the_page_shows_it_while_the_run_goes_on_and_not_after():
    out = _js("""
const box = node("div");
for (const status of ["pending", "queued", "running", "done", "canceled", "error"]) {
  showGpuNote(box, { status }, "too big"); out.push(box.hidden ? null : box.children.map((c) => [c.className, c.textContent])); }
showGpuNote(box, { status: "running" }, null); out.push(box.hidden);""",
              DOM, "const capFirst = (s) => s, CARD_FREED = '';", _fn("showGpuNote"))
    assert out == [[["hint", "too big"]]] * 3 + [None] * 3 + [True]
