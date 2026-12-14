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


def _bar(events: list, fps: float, until: float) -> list:
    """The page's own glideBar and its animation frame loop, in Node with a fake clock. events:
    [time, real, step_end, look], each handed to glideBar as a poll; frames at `fps` up to `until`.
    Returns [time, drawn figure] for every frame."""
    src = APP_JS.read_text("utf-8")
    code = src[src.index("const GLIDE = {"):src.index("// Draw a bar's fill")]
    script = ("(() => {\n"
              "let T = 0, pending = null;\n"
              "const performance = { now: () => T * 1000 };\n"
              "const requestAnimationFrame = (fn) => { pending = fn; return 1; };\n"
              "const window = {};\n" + code + "\n" +
              f"const [EVENTS, FPS, UNTIL] = {json.dumps([events, fps, until])};\n"
              "let drawn = null, ei = 0; const out = [];\n"
              "const draw = (f) => { drawn = f; };\n"
              "for (let i = 0; (T = i / FPS) <= UNTIL + 1e-9; i++) {\n"
              "  while (ei < EVENTS.length && EVENTS[ei][0] <= T + 1e-9) {\n"
              "    const [, real, end, look] = EVENTS[ei++]; glideBar('bar', real, end, look, draw); }\n"
              "  if (pending) { const fn = pending; pending = null; fn(); }\n"
              "  out.push([T, drawn]); }\n"
              "process.stdout.write(JSON.stringify(out));\n"
              "})();\n")
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(run.stdout)


def _at(frames: list, t: float) -> float:
    return min(frames, key=lambda f: abs(f[0] - t))[1]


def _least_step(frames: list) -> float:
    figs = [f for _, f in frames if f is not None]
    return min(b - a for a, b in zip(figs, figs[1:]))


# Track 1's transcription: from 0% to 45%, its figure rising 1% a second from 20 s (after the model
# loaded), one poll a second; at 55 s it reaches 45% and word timing (45% to 50%) begins.
TRANSCRIPTION = [[0, 0.0, 0.45, "run"]] + [[20 + k, 0.10 + 0.01 * k, 0.45, "run"] for k in range(35)]
WORD_TIMING = [[55, 0.45, 0.5, "run"]]


@pytest.mark.parametrize("fps", [60, 144])
def test_the_slow_creep_adds_up_frame_by_frame_with_a_small_gap(fps):
    # The first step (no earlier speed), 5% and 10% short of its end: the creep keeps moving at any
    # frame rate, about 1/240 of the gap each second.
    for gap in (0.05, 0.10):
        frames = _bar([[0, 0.45, 0.45 + gap, "run"]], fps, 10)
        moved = frames[-1][1] - 0.45
        assert gap * 0.035 < moved < gap * 0.045
        assert _least_step(frames) >= 0


def test_the_first_step_creeps_slowly_while_the_model_loads():
    frames = _bar([[0, 0.0, 0.45, "run"]] + [[k, 0.0, 0.45, "run"] for k in range(1, 20)], 60, 19.5)
    # 19.5 s with no figure: about 8% of the way to the step's end, so it stays near the real figure
    assert 0.025 < frames[-1][1] < 0.04


def test_word_timing_creeps_at_the_speed_of_the_transcription_before_it():
    frames = _bar(TRANSCRIPTION + WORD_TIMING, 60, 58)
    assert abs(_at(frames, 55) - 0.45) < 0.003     # the last bit of the catch-up to 45%
    # the transcription went 1% a second; word timing starts at about that speed, then slows
    first = _at(frames, 56.5) - _at(frames, 55.5)
    assert 0.007 < first < 0.0105
    assert _at(frames, 58) - _at(frames, 57) < first


def test_the_carried_creep_never_reaches_the_step_end_and_never_moves_back():
    frames = _bar(TRANSCRIPTION + WORD_TIMING, 60, 55 + 120)
    assert frames[-1][1] < 0.5
    assert frames[-1][1] > 0.49
    assert _least_step(frames) >= 0


def test_a_step_end_that_differs_only_in_its_last_digits_keeps_the_measured_speed():
    # a Batch's overall bar: the step end is recomputed from weighted figures on every poll
    wobble = [0.5, 0.5 + 3e-16, 0.5 - 2e-7, 0.5 + 1e-16]
    events = [[0, 0.0, 0.5, "run"]] + [[20 + k, 0.10 + 0.01 * k, wobble[k % 4], "run"] for k in range(6)]
    frames = _bar(events, 60, 25.9)
    # real 15% at 25 s, 1% a second: by 25.9 s the bar has glided on toward 15.9%
    assert frames[-1][1] > 0.155


def test_a_canceled_bar_shows_the_server_figure():
    frames = _bar(TRANSCRIPTION[:8] + [[27.9, 0.16, 0.45, "end"]], 60, 28.5)
    assert _at(frames, 27.8) > 0.165                 # glided ahead of the last real figure (16%)
    assert frames[-1][1] == 0.16
