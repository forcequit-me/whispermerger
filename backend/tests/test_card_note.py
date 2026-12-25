"""The hint for a Whisper model too big for the graphics card itself (transcribe.card_note): which models on
which cards, what it names instead, and where it shows. The card's size is set by each test: no card."""

import pytest
from fastapi.testclient import TestClient

import actions
from app import modelstore as ms, routes, transcribe as t
from app.main import create_app
from tests.test_actions import _until, api  # noqa: F401  (api is a fixture)
from tests.test_page_keeps_work import _fn
from tests.test_page_typed_values import DOM, _js
from tests.test_same_speaker_name import needs_node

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
