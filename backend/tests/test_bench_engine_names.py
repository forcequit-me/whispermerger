"""The Benchmark table's rows for the speech models beside Whisper (app.js, run in Node): their names
from the Models list, and "processor" in the GPU memory column for a model on the processor."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")


def _run(body: str):
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const benchName"):src.index("const BENCH_SORT")]
    script = ("const modelNames = {}; const fmtSize = (mb) => `${mb} MB`;\n"
              "const models = [{ id: 'whisper:large-v3', kind: 'whisper', name: 'Whisper large-v3' },"
              " { id: 'speech:parakeet-ultra', kind: 'speech', name: 'Parakeet Ultra' },"
              " { id: 'align:de', kind: 'align', name: 'German word timing' }];\n"
              + src[src.index("data.models.forEach((m) => { downloadNames"):].split("\n", 1)[0]
              .replace("data.models", "models").replace("downloadNames[m.id] = m.name; ", "")
              + "\n" + code + "\n" + body)
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def test_names_come_from_the_models_list():
    got = _run("process.stdout.write(JSON.stringify([benchName({ model: 'large-v3' }),"
               " benchName({ model: 'speech:parakeet-ultra' }), benchName({ model: 'speech:phonon-2.5' }),"
               " benchName({ model: 'tiny' })]));")
    # Phonon isn't in this Models list: its key stands in, never "Whisper speech:…"
    assert got == ["Whisper large-v3", "Parakeet Ultra", "phonon-2.5", "Whisper tiny"]


def test_the_memory_cell_says_processor_for_a_model_on_the_processor():
    got = _run("const cols = Object.fromEntries(BENCH_COLS);"
               "process.stdout.write(JSON.stringify(["
               " gpuCell({ device: 'processor', gpu_mb: null }), gpuCell({ device: 'gpu', gpu_mb: 1600 }),"
               " gpuCell({ gpu_mb: null }).textContent,"
               " cols['GPU memory']({ device: 'processor', gpu_mb: null }), cols['GPU memory']({ gpu_mb: null })]));")
    cpu, gpu, old, cpu_sort, old_sort = got
    assert cpu == {"textContent": "processor", "title": "This model runs on the processor and uses no graphics memory."}
    assert gpu["textContent"] == "1600 MB" and "Graphics memory the model used" in gpu["title"]
    assert old == "–" and cpu_sort == 0 and old_sort is None    # null: Infinity, which JSON writes as null
