"""A running Batch row's line (batchNow in app.js, run in Node), from messages a real batch sent. A
project that makes one transcript per file starts its line with the name of the file it is on; that
name stays as it is written, whatever the server says after it."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

# (the server's message, the names of the project's files, what the row's line reads)
CASES = [
    ("batch_p1.mkv · extracting audio", ["batch_p1.mkv", "batch_p2.mkv"], "batch_p1.mkv · Extracting audio"),
    ("batch_p2.mkv · paused", ["batch_p1.mkv", "batch_p2.mkv"], "batch_p2.mkv · Paused"),
    ("batch_p1.mkv · track 1/2 · Speaker 1 · English 100%", ["batch_p1.mkv"],
     "batch_p1.mkv · Track 1 of 2 · Speaker 1 · English 100% sure"),
    ("ep04 · track 2/2 · Speaker 2", ["ep04"], "ep04 · Track 2 of 2 · Speaker 2"),
    ("Transcribing track 1/4 · Speaker 1 · English 100% · 14%", [],
     "Track 1 of 4 · Speaker 1 · 14% transcribed · English 100% sure"),
    ("extracting audio · batch_j1.mkv", [], "Extracting audio · batch_j1.mkv"),
    ("track 1/2 · Speaker 1 · waiting for another run to finish", [],
     "Track 1 of 2 · Speaker 1 · waiting for another run to finish"),
    ("extracting audio", [], "Extracting audio"),
    # word timing, once a track is transcribed: a file, a per-file project's line, a joined project
    ("track 1/2 · Speaker 1 · word timing", [], "Track 1 of 2 · Speaker 1 · word timing"),
    ("track 1/2 · Speaker 1 · English 100% · word timing", [],
     "Track 1 of 2 · Speaker 1 · word timing · English 100% sure"),
    ("ep04 · track 2/2 · Speaker 2 · English 97% · word timing", ["ep04"],
     "ep04 · Track 2 of 2 · Speaker 2 · word timing · English 97% sure"),
    ("Transcribing track 1/2 · Speaker 1 · word timing", [], "Track 1 of 2 · Speaker 1 · word timing"),
    ("Transcribing track 1/2 · Speaker 1 · English 100% · word timing", [],
     "Track 1 of 2 · Speaker 1 · word timing · English 100% sure"),
    ("Transcribing track 2/2 · Speaker 2 · English 100% · waiting for another run to finish", [],
     "Track 2 of 2 · Speaker 2 · English 100% sure · waiting for another run to finish"),
    # the model writing the text, with a model beside Whisper in use, after what was detected
    ("Transcribing track 1/2 · Speaker 1 · English 97% · Parakeet Ultra · 45%", [],
     "Track 1 of 2 · Speaker 1 · 45% transcribed · English 97% sure · Parakeet Ultra"),
    ("ep04 · track 1/2 · Speaker 1 · Portuguese 95% · Granite Speech 4.1 2B doesn't cover Portuguese: "
     "using Whisper large-v3", ["ep04"], "ep04 · Track 1 of 2 · Speaker 1 · Portuguese 95% sure · "
     "Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3"),
]

# The same messages where the page shows them with labelPercents: a Batch row being canceled
# ("<pct>% done · " goes before it) and the Transcribe & Merge page's progress line.
PLAIN = [
    ("track 1/2 · Speaker 1 · English 100% · word timing", "track 1/2 · Speaker 1 · English 100% sure · word timing"),
    ("ep04 · track 1/2 · Speaker 1 · word timing", "ep04 · track 1/2 · Speaker 1 · word timing"),
    ("Transcribing track 1/2 · Speaker 1 · English 100% · word timing",
     "Transcribing track 1/2 · Speaker 1 · English 100% sure · word timing"),
    ("Transcribing track 1/2 · Speaker 1 · word timing", "Transcribing track 1/2 · Speaker 1 · word timing"),
    ("Transcribing track 1/2 · Speaker 1 · English 100% · 45%",
     "Transcribing track 1/2 · Speaker 1 · English 100% sure · 45% transcribed"),
    ("Transcribing track 1/2 · Speaker 1 · English 97% · Parakeet Ultra · 45%",
     "Transcribing track 1/2 · Speaker 1 · English 97% sure · Parakeet Ultra · 45% transcribed"),
    ("Transcribing track 1/2 · Speaker 1 · Parakeet Ultra · 45%",
     "Transcribing track 1/2 · Speaker 1 · Parakeet Ultra · 45% transcribed"),
    # Label Track (the page capitalizes the server's line first): what was detected, then the model
    ("Transcribing Speaker 1 (1/2) · English 97%", "Transcribing Speaker 1 (1/2) · English 97% sure"),
    ("Transcribing Speaker 1 (1/2) · English 97% · Parakeet Ultra",
     "Transcribing Speaker 1 (1/2) · English 97% sure · Parakeet Ultra"),
]


def _page(cases, call="batchNow(msg, names)"):
    src = APP_JS.read_text("utf-8")
    start = src.index("const capFirst")
    helpers = src[start:src.index("\n", src.index("window.capFirst", start))]
    code = src[src.index("const sayCertainty"):src.index("window.batchNow = batchNow;")]
    script = ("const window = {};\n" + helpers + "\n" + code + "\n" +
              f"const CASES = {json.dumps(cases)};\n"
              f"process.stdout.write(JSON.stringify(CASES.map(([msg, names]) => {call})));\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_a_running_rows_line_keeps_the_file_name_as_written():
    assert _page(CASES) == [want for _, _, want in CASES]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")
def test_word_timing_reads_the_same_while_canceling_and_on_the_transcribe_page():
    assert _page([[msg, []] for msg, _ in PLAIN], "labelPercents(msg)") == [want for _, want in PLAIN]
