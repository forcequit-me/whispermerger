"""SRT of scripts written without spaces between words (Japanese, Chinese, Thai): the subtitle limits hold, the
splits use the word timing, and no line begins with closing punctuation. Text in other scripts comes out byte
for byte as it did before these were split."""

import re

import pytest

import actions
from app.export import ExportOptions, _pieces, to_srt
from app.models import MergedOutput

JA = "今日は会議の内容を説明します。明日までに資料を送ってください、よろしくお願いします。"       # 42 characters
ZH = "我们明天再讨论这个问题，今天先把资料整理好。"
MIXED = "今日はWhisperMergerのversion 2を使って、100円で「Zoom会議」をします。"
TH = "พรุ่งนี้เราจะประชุมกันที่สำนักงานใหญ่และคุยเรื่องแผนงาน ขอบคุณครับ"


def _chars(text, at=1.0, each=0.2):
    """Word timing of Japanese and Chinese: one "word" per character, the spaces left out."""
    return [{"word": c, "start": round(at + k * each, 3), "end": round(at + (k + 1) * each, 3)}
            for k, c in enumerate("".join(text.split()))]


def _seg(text, words=(), start=1.0, end=None, speaker="A"):
    return {"speaker": speaker, "start": start, "end": end or (words[-1]["end"] if words else start + 9), "text": text, "words": list(words)}


def _cues(seg, **opts):
    """[(start in ms, end in ms, [lines])] of one line's subtitles."""
    srt = to_srt(MergedOutput.model_validate({"segments": [seg]}), ExportOptions(**{"show_speakers": False, "min_duration": 0, **opts}))
    ms = lambda t: sum(int(x) * f for x, f in zip(re.split("[:,]", t), (3_600_000, 60_000, 1000, 1)))
    blocks = [b.split("\n") for b in srt.rstrip("\n").split("\n\n")]
    return [(*map(ms, b[1].split(" --> ")), b[2:]) for b in blocks]


@pytest.mark.parametrize("text", [JA, ZH, MIXED, TH], ids=["ja", "zh", "mixed", "th"])
@pytest.mark.parametrize("words", [True, False])
@pytest.mark.parametrize("chars, lines", [(14, 2), (20, 1), (42, 2)])
def test_the_limits_hold_and_no_text_is_lost(text, words, chars, lines):
    cues = _cues(_seg(text, _chars(text) if words else ()), chars_per_line=chars, max_lines=lines)
    assert all(len(ln) <= chars for _, _, body in cues for ln in body) and all(len(body) <= lines for _, _, body in cues)
    written = [ln for _, _, body in cues for ln in body]
    assert "".join("".join(written).split()) == "".join(text.split())
    assert not any(ln[0] in "。、，」" or ln[-1] == "「" for ln in written)
    assert all(a[1] <= b[0] + 1 for a, b in zip(cues, cues[1:]))


def test_word_timed_japanese_is_split_on_its_real_times():
    words = _chars(JA)
    for w in words[17:]:                       # a pause of 3 s in the line, which even shares wouldn't know of
        w["start"], w["end"] = w["start"] + 3, w["end"] + 3
    cues = _cues(_seg(JA, words), chars_per_line=16, max_lines=1)
    assert len(cues) == 3 and all(len(line) <= 16 for _, _, [line] in cues)
    at = 0
    for start, end, [line] in cues:
        assert (start, end) == (round(words[at]["start"] * 1000), round(words[at + len(line) - 1]["end"] * 1000))
        at += len(line)
    assert at == len(words)


@pytest.mark.parametrize("text", [JA, ZH, TH.split()[0]], ids=["ja", "zh", "th"])
def test_a_split_line_reads_back_without_added_spaces(text):
    """The page reads it the same way (test_empty_line_in_files)."""
    merged = MergedOutput.model_validate({"segments": [_seg(text, _chars(text))]})
    read = lambda srt: "".join(ln["text"] for ln in actions._parse_srt(srt))
    assert read(to_srt(merged, ExportOptions(chars_per_line=8, max_lines=3))) == text
    assert actions._parse_srt("1\n00:00:01,000 --> 00:00:02,000\n你好\nHello\nthere\n")[0]["text"] == "你好 Hello there"


def test_an_edited_japanese_line_keeps_the_real_times_of_what_was_not_changed():
    """Edited timing "align", "even" and "whole", as for a line with spaces; an unchanged line is no edited one."""
    text = JA.replace("会議", "打ち合わせ")
    words = _chars(JA)
    ends = {how: _cues(_seg(text, words), chars_per_line=16, max_lines=1, edited_timing=how) for how in ("align", "even", "whole")}
    # the five new characters take the 0.4 s of the two they replace, so what follows is where it was said
    assert ends["align"][:2] == [(1000, 3600, [text[:16]]), (3600, 6800, [text[16:32]])]
    assert text[16:32] == JA[13:29] and words[13]["start"] == 3.6
    assert [c[:2] for c in ends["even"]] != [c[:2] for c in ends["align"]] and len(ends["even"]) == 3
    assert [(a, b, len(body)) for a, b, body in ends["whole"]] == [(1000, 9400, 3)]
    unchanged = [_cues(_seg(JA, words), chars_per_line=16, max_lines=1, edited_timing=how) for how in ("align", "even", "whole")]
    assert unchanged[0] == unchanged[1] == unchanged[2] and len(unchanged[0]) == 3


def test_a_line_in_two_scripts_keeps_its_words_whole():
    assert [p for p in _pieces(MIXED) if p.isascii()] == ["WhisperMerger", "version", " 2", "100"]
    assert _cues(_seg(MIXED, _chars(MIXED)), chars_per_line=16, max_lines=2) == [
        (1000, 7000, ["今日はWhisperMerger", "のversion 2を使って、"]), (7000, 10600, ["100円で「Zoom会議」をしま", "す。"])]


def test_thai_letters_keep_their_marks_and_vowels():
    lines = [ln for n in range(5, 20) for _, _, body in _cues(_seg(TH), chars_per_line=n) for ln in body]
    assert not any(re.match("[\u0e30-\u0e3a\u0e45-\u0e4e]", ln) or re.search("[\u0e40-\u0e44]$", ln) for ln in lines)
    # timed as whole words (between spaces), as some models give it: a word's time is shared by its characters
    long, last = TH.split()
    words = [{"word": long, "start": 0.0, "end": float(len(long)) / 10}, {"word": last, "start": 9.0, "end": 10.0}]
    cues = _cues(_seg(TH, words, start=0.0), chars_per_line=16, max_lines=1)
    assert cues[0][:2] == (0, 100 * len(cues[0][2][0])) and cues[-1][1] == 10000


# --- other scripts, as written before ---------------------------------------------------------------------

def _timed(text, at):
    return [{"word": w, "start": round(at + k * 0.4, 3), "end": round(at + k * 0.4 + 0.35, 3)} for k, w in enumerate(text.split())]


OTHERS = [
    _seg("Well, the café opens at 8:30 — but nobody told us that it would cost $4,000 a month, right?",
         _timed("Well, the café opens at 8:30 — but nobody told us that it would cost $4,000 a month, right?", 1), speaker="Ana"),
    _seg("Привет, как у тебя дела сегодня? Мы давно не виделись, правда.",
         _timed("Привет, как у тебя дела вчера? Мы давно не виделись, правда.", 10), 10, speaker="Bo"),
    _seg("안녕하세요 여러분 오늘 회의는 세 시에 시작합니다 늦지 마세요", _timed("안녕하세요 여러분 오늘 회의는 세 시에 시작합니다 늦지 마세요", 20), 20, speaker="Bo"),
    _seg("مرحبا بكم جميعا في هذا الاجتماع الطويل جدا اليوم", (), 30, speaker="Ana"),
    _seg("नमस्ते दोस्तों  आज हम\nएक लंबी बात करेंगे Donaudampfschifffahrtsgesellschaftskapitänsmütze", (), 40, speaker="Bo"),
    _seg("(yeah)", _timed("yeah", 50), 50, speaker="Ana")]
OPTIONS = [{}, {"chars_per_line": 20, "edited_timing": "even"}, {"chars_per_line": 24, "max_lines": 1, "label_on_change": True, "edited_timing": "whole"}]


@pytest.mark.parametrize("k", range(len(OPTIONS)))
def test_text_in_other_scripts_is_written_as_before(k):
    """AS_BEFORE was written by the version before scripts without spaces were split."""
    assert to_srt(MergedOutput.model_validate({"segments": OTHERS}), ExportOptions(**OPTIONS[k])) == AS_BEFORE[k]


AS_BEFORE = [
    """1
00:00:01,000 --> 00:00:07,750
Ana: Well, the café opens at 8:30 — but
nobody told us that it would cost $4,000 a

2
00:00:07,800 --> 00:00:08,800
Ana: month, right?

3
00:00:10,000 --> 00:00:14,350
Bo: Привет, как у тебя дела сегодня? Мы
давно не виделись, правда.

4
00:00:20,000 --> 00:00:23,550
Bo: 안녕하세요 여러분 오늘 회의는 세 시에 시작합니다 늦지 마세요

5
00:00:30,000 --> 00:00:39,000
Ana: مرحبا بكم جميعا في هذا الاجتماع
الطويل جدا اليوم

6
00:00:40,000 --> 00:00:44,500
Bo: नमस्ते दोस्तों आज हम एक लंबी बात
करेंगे

7
00:00:44,500 --> 00:00:49,000
Bo: Donaudampfschifffahrtsgesellschaftskapitänsmütze

8
00:00:50,000 --> 00:00:51,000
Ana: (yeah)
""",
    """1
00:00:01,000 --> 00:00:04,150
Ana: Well, the café
opens at 8:30 — but

2
00:00:04,200 --> 00:00:06,950
Ana: nobody told us
that it would cost

3
00:00:07,000 --> 00:00:08,550
Ana: $4,000 a month,
right?

4
00:00:10,000 --> 00:00:12,175
Bo: Привет, как у
тебя дела сегодня?

5
00:00:12,175 --> 00:00:14,350
Bo: Мы давно не
виделись, правда.

6
00:00:20,000 --> 00:00:23,550
Bo: 안녕하세요 여러분 오늘 회의는
세 시에 시작합니다 늦지 마세요

7
00:00:30,000 --> 00:00:34,500
Ana: مرحبا بكم جميعا
في هذا الاجتماع

8
00:00:34,500 --> 00:00:39,000
Ana: الطويل جدا
اليوم

9
00:00:40,000 --> 00:00:44,500
Bo: नमस्ते दोस्तों
आज हम एक लंबी बात

10
00:00:44,500 --> 00:00:49,000
Bo: करेंगे
Donaudampfschifffahrtsgesellschaftskapitänsmütze

11
00:00:50,000 --> 00:00:51,000
Ana: (yeah)
""",
    """1
00:00:01,000 --> 00:00:02,150
Ana: Well, the café

2
00:00:02,200 --> 00:00:04,150
opens at 8:30 — but

3
00:00:04,200 --> 00:00:06,150
nobody told us that it

4
00:00:06,200 --> 00:00:07,750
would cost $4,000 a

5
00:00:07,800 --> 00:00:08,800
month, right?

6
00:00:10,000 --> 00:00:14,350
Bo: Привет, как у тебя
дела сегодня? Мы давно
не виделись, правда.

7
00:00:20,000 --> 00:00:22,350
안녕하세요 여러분 오늘 회의는 세 시에

8
00:00:22,400 --> 00:00:23,550
시작합니다 늦지 마세요

9
00:00:30,000 --> 00:00:33,000
Ana: مرحبا بكم جميعا في

10
00:00:33,000 --> 00:00:36,000
هذا الاجتماع الطويل جدا

11
00:00:36,000 --> 00:00:39,000
اليوم

12
00:00:40,000 --> 00:00:43,000
Bo: नमस्ते दोस्तों आज हम

13
00:00:43,000 --> 00:00:46,000
एक लंबी बात करेंगे

14
00:00:46,000 --> 00:00:49,000
Donaudampfschifffahrtsgesellschaftskapitänsmütze

15
00:00:50,000 --> 00:00:51,000
Ana: (yeah)
""",
]
