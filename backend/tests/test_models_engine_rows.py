"""The Models page's rows for the speech models beside Whisper (app.js, run in Node): their two
groups on the Speech tab, which languages the model in use doesn't cover (those tracks use Whisper
large-v3), and the line under "Languages I use" that says so."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app import modelstore

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"
INDEX = Path(__file__).resolve().parents[2] / "frontend" / "index.html"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")


def _run(body: str):
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const speechGroup"):src.index("window.fallbackNote = fallbackNote;")]
    script = "const window = {};\n" + code + "\n" + body
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def _speech(key):
    e = modelstore.speech_entry(key)
    return {"id": e.id, "kind": "speech", "name": e.name, "info": e.info}


def test_models_beside_whisper_get_their_own_two_groups_after_whisper():
    rows = [{"kind": "whisper", "info": {"languages": "99 languages"}},
            {"kind": "whisper", "info": {"languages": "English only"}},
            *[_speech(k) for k in modelstore.ENGINE_MODELS]]
    groups = _run(f"process.stdout.write(JSON.stringify({json.dumps(rows)}.map(speechGroup)));")
    assert groups[:2] == ["Multilingual · 99 languages", "English only"]
    other = groups[2:]
    # several languages first, then English only, each group in one run (the catalogue's order)
    assert other == sorted(other, key=lambda g: g.endswith("English only"))
    assert other.count("Other engines · English only") == 2
    assert set(other) == {"Other engines · several languages", "Other engines · English only"}


@pytest.mark.parametrize("key, codes, off", [
    ("cohere-transcribe", ["en", "sv", "pt-BR", "fi"], ["sv", "fi"]),
    ("granite-4.1-2b", ["pt", "pt-BR", "pt-PT", "de"], ["pt", "pt-BR"]),   # pt-PT always runs on CAMÕES
    ("canary-180m-flash", ["it", "de", "en"], ["it"]),
    ("canary-qwen-2.5b", ["en", "es", ""], ["es"]),                          # "" is Auto-detect
])
def test_languages_the_model_in_use_does_not_cover(key, codes, off):
    assert _run(f"process.stdout.write(JSON.stringify(notCovered({json.dumps(_speech(key))}, {json.dumps(codes)})));") == off


def test_a_whisper_model_in_use_covers_every_language():
    whisper = {"id": "whisper:large-v3", "kind": "whisper", "info": {"languages": "99 languages"}}
    assert _run(f"process.stdout.write(JSON.stringify([notCovered({json.dumps(whisper)}, ['sv', 'xx']),"
                " notCovered(undefined, ['sv'])]));") == [[], []]


def test_the_line_under_languages_i_use():
    notes = _run("process.stdout.write(JSON.stringify(["
                 "fallbackNote('Cohere Transcribe', ['Swedish']),"
                 "fallbackNote('Cohere Transcribe', ['Swedish', 'Finnish']),"
                 "fallbackNote('Canary-Qwen 2.5B', ['Spanish', 'German', 'French']),"
                 "fallbackNote('Cohere Transcribe', [])]));")
    assert notes == ["Cohere Transcribe doesn't cover Swedish; Swedish recordings use Whisper large-v3.",
                     "Cohere Transcribe doesn't cover Swedish or Finnish; recordings in those languages use Whisper large-v3.",
                     "Canary-Qwen 2.5B doesn't cover Spanish, German or French; recordings in those languages use Whisper large-v3.",
                     ""]


def test_the_page_has_a_place_for_that_line():
    assert 'id="my-languages-note"' in INDEX.read_text("utf-8")
