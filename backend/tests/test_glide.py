"""The gliding progress bar (#44): glideFigure in app.js, run in Node frame by frame. Between the
server's figures the bar moves on at the rate measured in the current step, creeps toward the
step's end when there is no rate, never moves back and never passes the step's end."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[2] / "frontend" / "app.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's code")


def _run(calls: list) -> list:
    """Each call: [seen, step_end, shown, from, to] -> the figure shown at `to` after drawing every
    frame (60 a second) from `from`, and the lowest step from one frame to the next."""
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const GLIDE = {"):src.index("const glides = new Map();")]
    script = ("const window = {};\n" + code + "\n" +
              f"const CALLS = {json.dumps(calls)};\n"
              "const out = CALLS.map(([seen, end, shown, from, to]) => {\n"
              "  let t = from, least = Infinity;\n"
              "  while (t < to - 1e-9) { const n = Math.min(to, t + 1 / 60);\n"
              "    const f = glideFigure(n, t, shown, seen, end); least = Math.min(least, f - shown); shown = f; t = n; }\n"
              "  return [shown, least]; });\n"
              "process.stdout.write(JSON.stringify(out));\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def _pct(calls: list) -> list:
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const glidePct"):src.index("const glides = new Map();")]
    script = code + f"\nprocess.stdout.write(JSON.stringify({json.dumps(calls)}.map(([f, d]) => glidePct(f, d))));\n"
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


# A step that began at 0 s; its figure rose at 20 s (after the model loaded), 22 s and 24 s: 1% a second.
STEADY = [[0, 0.0], [20, 0.10], [22, 0.12], [24, 0.14]]


def test_glides_on_at_the_measured_rate_between_figures():
    (shown, least), = _run([[STEADY, 0.5, 0.14, 24, 26]])
    # 2 s on at 1% a second is 0.16; the bar follows a fraction of a second behind
    assert 0.155 < shown <= 0.16
    assert least >= 0


def test_the_first_rise_of_a_step_is_left_out_of_the_rate():
    # 20 s for the first 10% (the model loading), then 1% a second: the rate is 1% a second, not 0.6%
    (shown, _), = _run([[[[0, 0.0], [20, 0.10], [22, 0.12]], 0.5, 0.12, 22, 24]])
    assert shown > 0.135


def test_never_passes_the_end_of_the_step():
    (shown, _), = _run([[STEADY, 0.15, 0.14, 24, 60]])
    assert shown <= 0.15
    assert shown > 0.149


def test_never_moves_back_when_ahead_of_the_real_figure():
    # the bar is at 30%, the server says 14% at 1% a second: it waits for the real figure to pass it
    (shown, least), = _run([[STEADY, 0.5, 0.30, 24, 30]])
    assert shown == 0.30
    assert least >= 0


def test_without_a_rate_it_creeps_toward_the_step_end_and_never_gets_there():
    # word timing: no progress of its own, from 45% to 50%
    (one_min, least), (one_hour, _) = _run([[[[0, 0.45]], 0.5, 0.45, 0, 60],
                                            [[[0, 0.45]], 0.5, 0.45, 0, 3600]])
    assert 0.45 < one_min < 0.465                 # moving, slowly: about a fifth of the gap in a minute
    assert least >= 0
    assert one_hour < 0.5


def test_a_real_figure_ahead_is_caught_up_smoothly_and_quickly():
    # the bar shows 10%, the real figure jumped to 30% (one rise: no rate yet)
    (soon, _), (later, _) = _run([[[[0, 0.10], [5, 0.30]], 0.5, 0.10, 5, 5.1],
                                  [[[0, 0.10], [5, 0.30]], 0.5, 0.10, 5, 6.5]])
    assert 0.10 < soon < 0.25                     # not in one jump
    assert later >= 0.299                         # there within about a second


def test_with_no_step_end_it_goes_no_further_than_the_real_figure():
    (shown, _), = _run([[STEADY, None, 0.14, 24, 30]])
    assert shown == 0.14


def test_the_percentage_never_reads_100_before_the_run_is_done():
    assert _pct([[0.996, False], [1.0, False], [1.0, True], [0.456, False], [0, False]]) == [99, 99, 100, 46, 0]
