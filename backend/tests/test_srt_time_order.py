"""SRT subtitles are written in the order of their own start times, also when one speaker talks into
another's long line, which splits into several subtitles. Checked: no start before the one above it, no
times or words changed by the order, who is named with "Name only on speaker change" and that the name
fits, every way to an SRT, and the Export pop-up's preview of interleaved speakers."""

import asyncio
import json
import random
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.export import ExportOptions, export_all, export_times, to_srt
from app.main import create_app
from app.models import MergedOutput

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import actions  # noqa: E402
import cli  # noqa: E402


def _line(speaker, start, text, step=0.4, words=True, **kw):
    ws = [{"word": w, "start": start + i * step, "end": start + i * step + step * 0.9} for i, w in enumerate(text.split())]
    return {"speaker": speaker, "start": start, "end": ws[-1]["end"], "text": text, "words": ws if words else [],
            "flags": [], **kw}


def _srt(segments, **opts) -> str:
    o = ExportOptions(**opts)
    return to_srt(export_times(MergedOutput.model_validate({"segments": segments}), o), o)


def _subs(body: str) -> list[tuple[str, str, str]]:
    """(start, end, text) of each subtitle, after checking the numbers run from 1."""
    blocks = [b.split("\n", 2) for b in body.rstrip("\n").split("\n\n")] if body else []
    assert [int(b[0]) for b in blocks] == list(range(1, len(blocks) + 1))
    return [(*b[1].split(" --> "), b[2]) for b in blocks]


def _ms(t: str) -> int:
    h, m, s, ms = map(int, re.split("[:,]", t))
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def _in_order(body: str) -> bool:
    starts = [_ms(s) for s, _, _ in _subs(body)]
    return starts == sorted(starts)


# Ana's line splits into two subtitles, 153.7 and 162.5; Bo's "(Okay.)" is between them.
INTERRUPTED = [
    {"speaker": "Ana", "start": 153.7, "end": 164.6, "text": "first words of it then the rest", "flags": [], "words": [
        {"word": w, "start": a, "end": b} for w, a, b in [
            ("first", 153.7, 155.0), ("words", 155.5, 157.0), ("of", 157.5, 158.0), ("it", 159.0, 160.2),
            ("then", 162.5, 163.0), ("the", 163.2, 163.6), ("rest", 163.8, 164.6)]]},
    {"speaker": "Bo", "start": 155.9, "end": 156.9, "text": "(Okay.)", "words": [], "flags": []}]
ONE = dict(chars_per_line=23, max_lines=1)      # "Ana: first words of it" is 22


def test_an_interruption_is_written_where_it_starts():
    body = _srt(INTERRUPTED, **ONE)
    assert _subs(body) == [("00:02:33,700", "00:02:40,200", "Ana: first words of it"),
                           ("00:02:35,900", "00:02:36,900", "Bo: (Okay.)"),
                           ("00:02:42,500", "00:02:44,600", "Ana: then the rest")]


def test_the_name_comes_back_after_an_interruption():
    named = lambda segs: [t for _, _, t in _subs(_srt(segs, label_on_change=True, **ONE))]
    assert named(INTERRUPTED) == ["Ana: first words of it", "Bo: (Okay.)", "Ana: then the rest"]
    assert named(INTERRUPTED[:1]) == ["Ana: first words of it", "then the rest"]
    same = [INTERRUPTED[0], {**INTERRUPTED[1], "speaker": "Ana"}]       # the same speaker's: no change, no name
    assert named(same) == ["Ana: first words of it", "(Okay.)", "then the rest"]


def test_a_name_that_does_not_fit_splits_the_line_as_with_a_name_on_every_subtitle():
    long = _line("Ana", 0.0, "aaaa bbbb cccc dddd eeee ffff gggg hhhh iiii jjjj kkkk llll")
    bo = _line("Bo", 1.0, "yes")
    opts = dict(chars_per_line=18, max_lines=1, min_duration=0.0)
    alone = [t for _, _, t in _subs(_srt([long], label_on_change=True, **opts))]
    assert alone == ["Ana: aaaa bbbb", "cccc dddd eeee", "ffff gggg hhhh", "iiii jjjj kkkk", "llll"]
    both = _subs(_srt([long, bo], label_on_change=True, **opts))
    assert [t for _, _, t in both] == ["Ana: aaaa bbbb", "cccc dddd", "Bo: yes", "Ana: eeee ffff", "gggg hhhh",
                                       "iiii jjjj", "kkkk llll"]
    times = lambda subs: [(s, e) for s, e, _ in subs]
    assert times(both) == times(_subs(_srt([long, bo], **opts)))


@pytest.mark.parametrize("opts", [{}, {"label_on_change": True}])
def test_equal_starts_go_in_line_order_and_a_line_keeps_its_own(opts):
    """Ana's second subtitle and Bo's line both start at 1.6 s: Ana's line comes first, so hers does."""
    ana, bo = _line("Ana", 0.0, "aaaa bbbb cccc dddd eeee ffff gggg hhhh"), _line("Bo", 1.6, "yes")
    got = _subs(_srt([ana, bo], chars_per_line=24, max_lines=1, **opts))
    if opts:                                                           # without the name, the second starts at 1.6 too
        assert [t for _, _, t in got] == ["Ana: aaaa bbbb cccc dddd", "eeee ffff gggg hhhh", "Bo: yes"]
    else:
        assert [t for _, _, t in got] == ["Ana: aaaa bbbb cccc dddd", "Ana: eeee ffff gggg hhhh", "Bo: yes"]
    assert got[1][0] == got[2][0] == "00:00:01,600"
    # words whose times run backwards: the subtitles stay in the order of the words
    back = _line("Ana", 5.0, "one two three")
    back["words"][2].update(start=4.0, end=4.5)
    assert [t for _, _, t in _subs(_srt([back], chars_per_line=10, max_lines=1, show_speakers=False, **opts))] == [
        "one two", "three"]


def test_lines_without_timing_stay_after_the_line_before_them():
    untimed = {"speaker": "Bo", "start": 0.0, "end": 0.0, "text": "no time", "words": [], "flags": ["no_timing"]}
    segs = [_line("Ana", 10.0, "aaaa bbbb cccc dddd eeee ffff"), untimed, {**untimed, "text": "nor this"},
            _line("Cy", 11.0, "well"), _line("Ana", 20.0, "end")]
    assert [t for _, _, t in _subs(_srt(segs, chars_per_line=14, max_lines=1))] == [
        "Ana: aaaa bbbb", "Ana: cccc dddd", "Cy: well", "Ana: eeee ffff", "Bo: no time", "Bo: nor this", "Ana: end"]
    assert [t for _, _, t in _subs(_srt([untimed, segs[0]], chars_per_line=40))] == [
        "Bo: no time", "Ana: aaaa bbbb cccc dddd eeee ffff"]


def _crowd(seed: int) -> list[dict]:
    """60 lines of three speakers talking over one another: long and short ones, some without word times,
    some edited, some with safe cut times."""
    r, t, segs = random.Random(seed), 0.0, []
    for i in range(60):
        t += r.random() * 3
        text = " ".join(f"{i}x{k}" + "o" * r.randint(0, 6) for k in range(r.choice([1, 2, 5, 20, 45])))
        ln = _line(r.choice(["Ana", "Bo", "Maximilian"]), round(t, 3), text, step=round(r.uniform(0.2, 0.7), 3),
                   words=r.random() > 0.2)
        if r.random() < 0.2:
            ln.update(text=ln["text"].replace("x1", "y1"), flags=["edited"])
        if r.random() < 0.5:
            ln.update(safe_start=max(0.0, ln["start"] - 0.15), safe_end=ln["end"] + 0.2)
        segs.append(ln)
    return segs


OPTION_SETS = [{}, {"pad_seconds": 0.5, "safe_cut": True}, {"chars_per_line": 24, "max_lines": 1, "min_duration": 2.5},
               {"edited_timing": "even"}, {"edited_timing": "whole"}, {"apply_limits": False}, {"show_speakers": False}]


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("opts", OPTION_SETS)
def test_speakers_over_one_another_are_in_start_order_and_unchanged(opts, seed):
    segs = _crowd(seed)
    body = _srt(segs, **opts)
    assert _in_order(body)
    # the same subtitles, start, end and words, as each line gives on its own
    assert sorted(_subs(body)) == sorted(x for s in segs for x in _subs(_srt([s], **opts)))


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("opts", OPTION_SETS)
def test_name_only_on_change_names_every_change_and_keeps_the_limits(opts, seed):
    segs = _crowd(seed)
    body = _srt(segs, label_on_change=True, **opts)
    assert _in_order(body)
    subs, shown, prev, said = _subs(body), opts.get("show_speakers", True), None, {}
    for _, _, text in subs:
        name, _, rest = text.partition(": ") if re.match(r"(Ana|Bo|Maximilian): ", text) else ("", "", text)
        line = int(re.match(r"\d+", rest)[0])                         # every word starts with its line's number
        speaker = segs[line]["speaker"]
        assert name == (speaker if shown and speaker != prev else "")
        prev = speaker
        said.setdefault(line, []).extend(rest.split())
        if opts.get("apply_limits", True):
            assert all(len(ln) <= opts.get("chars_per_line", 42) for ln in text.split("\n"))
            assert opts.get("edited_timing") == "whole" or text.count("\n") < opts.get("max_lines", 2)
    assert said == {i: s["text"].split() for i, s in enumerate(segs)}   # every word, each line's in its order


def test_the_other_formats_still_write_line_after_line():
    client = TestClient(create_app())
    for fmt in ("txt", "csv", "json"):
        body = client.post(f"/api/export?format={fmt}", json={"merged": {"segments": INTERRUPTED}, "filename": "t"}).text
        assert body.index("the rest") < body.index("(Okay.)"), fmt


@pytest.fixture
def api(monkeypatch):
    client = TestClient(create_app())

    def request(method, path, body=None, timeout=120, raw=False):
        r = client.request(method, path, json=body)
        assert r.status_code < 400, r.text
        return r.content if raw else r.json()

    monkeypatch.setattr(actions, "_request", request)
    monkeypatch.setattr(actions, "ensure_server", lambda: None)
    return client


def test_every_way_to_an_srt_gives_the_same_file(api, tmp_path):
    import io
    import zipfile
    import mcp_server
    segs = _crowd(7)
    src = tmp_path / "t.json"
    src.write_text(json.dumps({"segments": segs}), "utf-8")
    want = _srt(segs, label_on_change=True)
    assert _in_order(want)
    body = {"merged": {"segments": segs}, "options": {"label_on_change": True}, "filename": "t"}
    got = {"page": api.post("/api/export?format=srt", json=body).content.decode("utf-8")}
    with zipfile.ZipFile(io.BytesIO(api.post("/api/export?format=srt,txt", json=body).content)) as z:
        got["zip"] = z.read("t.srt").decode("utf-8")
    for where in ("folder", "batch", "cli", "mcp"):
        (tmp_path / where).mkdir()
    api.post("/api/export-to-folder", json={**body, "folder": str(tmp_path / "folder"), "formats": ["srt"]})
    ex = ExportOptions(label_on_change=True)
    export_all(export_times(MergedOutput.model_validate({"segments": segs}), ex), tmp_path / "batch", "t", ex, ["srt"])
    assert cli.main(["export", str(src), "--out", str(tmp_path / "cli"), "--name-on-change"]) == 0
    asyncio.run(mcp_server.server.call_tool("export", {"source": str(src), "out": str(tmp_path / "mcp"),
                                                       "name_on_change": True}))
    for where in ("folder", "batch", "cli", "mcp"):
        got[where] = (tmp_path / where / "t.srt").read_text("utf-8")
    assert {k: v == want for k, v in got.items()} == dict.fromkeys(got, True)


@pytest.mark.parametrize("opts", [{}, {"label_on_change": True}, {"chars_per_line": 24, "max_lines": 1}])
@pytest.mark.parametrize("seed", range(4))
def test_the_preview_of_speakers_over_one_another_is_a_part_of_the_file(api, opts, seed):
    """From the first subtitle of the preview's lines to the last, as the file has them, and numbered so."""
    segs = _crowd(seed)
    whole = _srt(segs, **opts)
    p = api.post("/api/export-preview", json={"merged": {"segments": segs}, "options": opts,
                                              "formats": ["srt"]}).json()["previews"][0]
    blocks = whole.rstrip("\n").split("\n\n")
    line = lambda b: int(re.search(r"^(?:\w+: )?(\d+)[xy]", b.split("\n", 2)[2])[1])
    of_them = [n for n, b in enumerate(blocks) if p["first_line"] <= line(b) + 1 <= p["last_line"]]
    a, b = of_them[0], of_them[-1]
    assert p["sample"] == "\n\n".join(blocks[a:b + 1]) and p["sample"] in whole
    assert p["from"].endswith(f"(subtitles {a + 1}-{b + 1})")
