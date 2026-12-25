"""WhisperMerger actions for scripts and AI: the one list the CLI (cli.py) and the MCP server
(mcp_server.py) are both built from, so the two can't drift apart (#36).

Each action is a plain function over the local server's HTTP API (backend/app/routes/api.py). Its
signature and docstring ARE the interface: cli.py turns them into commands and flags, mcp_server.py
into tools. The server is started on first use if it isn't running, and keeps running afterwards
so the speech model stays loaded between calls. Files are read in place; nothing is uploaded.
"""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

BACKEND = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))
from app import fillers, language_check, modelstore, serverlog  # noqa: E402  (settings, the filler word rules, the log; stdlib only)
from app.outfolder import check_folder  # noqa: E402  (stdlib only)
from app.speaker_names import dropped_label, only_speaking, other_speaker  # noqa: E402  (stdlib only)

PORT = int(os.environ.get("WHISPERMERGER_PORT", "8756"))
BASE = f"http://127.0.0.1:{PORT}"
FORMATS = ("srt", "txt", "csv", "json")
EDITED_TIMING = ("align", "even", "whole")
BACKCHANNEL_RENDER = ("parenthetical", "separate", "skip")

# Where long-running actions report progress (the CLI prints it to stderr; MCP leaves it off,
# since stdout carries the protocol).
progress_out: Optional[Callable[[str], None]] = None
# The run the last transcribe / run_batch / run_benchmark started, so a CLI interrupted while it
# waits can say what is still running: None before the request is sent, "sent" until the server
# answers it (the run may then exist), then the run's id.
started: Optional[str] = None


class ActionError(Exception):
    """A request the server refused, with its reason. `logged`: the reason as the server log gets it,
    when that differs (a 422 repeats what was sent: a transcript's lines too)."""
    logged: Optional[str] = None


# Whether the command being run found the server: True once it answered, False once its port took no
# connection, None while the command hasn't tried. The command's log entry skips a server found down.
_server_seen: Optional[bool] = None
LOG_TIMEOUT_S = 0.3        # the most a command's log entry may add to it


# --- talking to the server ---------------------------------------------------------------

def _request(method: str, path: str, body=None, timeout: float = 120, raw: bool = False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    global _server_seen
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as e:
        _server_seen = True
        raise _refused(e.code, e.read().decode("utf-8", "replace")) from None
    except urllib.error.URLError as e:
        if not isinstance(e.reason, TimeoutError):
            _server_seen = False
        raise
    _server_seen = True
    return payload if raw else json.loads(payload or b"null")


def _refused(code: int, text: str) -> ActionError:
    """The ActionError for the server's answer `text` with status `code`. A 422 (a request that
    didn't fit the server's form) lists each problem with the value that was sent; the log's copy of
    the error keeps where each problem is and what it is, without the value."""
    detail = text
    try:
        detail = json.loads(detail).get("detail", detail)
    except ValueError:
        pass
    err = ActionError(f"{code}: {detail}")
    if isinstance(detail, list):
        err.logged = f"{code}: {serverlog.without_input(detail)}"
    return err


def _listening(timeout: float = 0.5) -> bool:
    """Whether the port takes a connection within `timeout` seconds. Only making the connection is
    timed here: a running server takes one at once however busy it is (the system accepts it for
    the server), while Windows takes 2 s to report a refused local connection."""
    global _server_seen
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=timeout).close()
        _server_seen = True
    except OSError:
        _server_seen = False
    return _server_seen


def _up() -> bool:
    if not _listening():
        return False
    try:
        _request("GET", "/api/cache/stats", timeout=2)
        return True
    except (OSError, ActionError):
        return False


def ensure_server() -> None:
    """Start the WhisperMerger server in the background if it isn't running (log: backend/tmp/server.log)."""
    if _up():
        return
    _say(f"starting the WhisperMerger server on port {PORT}...")
    log = BACKEND / "tmp" / "server.log"
    log.parent.mkdir(exist_ok=True)
    try:                                                   # every run's output: keep it to two logs
        if log.stat().st_size > 10_000_000:
            log.replace(log.with_name("server.old.log"))
    except OSError:                                        # none yet, or still open in a server
        pass
    env = {**os.environ, "HF_HUB_DISABLE_XET": "1"}       # same as Startup.bat
    flags = 0
    if os.name == "nt":                                    # outlive this process, no console window
        # A console of its own that is never shown, not DETACHED_PROCESS (no console at all): the
        # venv's python.exe starts the real interpreter, and ffmpeg and the rest start under that,
        # and a console program started with no console to share opens a new visible one.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    # python.exe even when called from pythonw.exe (Startup.bat): pythonw gets no console, hidden or not.
    exe = Path(sys.executable)
    exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    proc = subprocess.Popen([str(exe), "-m", "uvicorn", "app.main:app", "--port", str(PORT)],
                            cwd=str(BACKEND), env=env, stdin=subprocess.DEVNULL,
                            stdout=open(log, "ab"), stderr=subprocess.STDOUT, creationflags=flags)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if _up():
            return
        if proc.poll() is not None:                        # it stopped: it failed, or the port is taken
            if not _listening():
                raise ActionError(f"the server stopped while starting; see {log}")
            deadline = min(deadline, time.monotonic() + 10)   # a busy WhisperMerger there may yet answer
        time.sleep(0.5)
    if proc.poll() is not None:
        raise ActionError(f"port {PORT} is taken by another program; see {log}")
    raise ActionError(f"the server didn't start within 60 s; see {log}")


def _say(msg: str) -> None:
    if progress_out:
        progress_out(msg)


def _api(method: str, path: str, body=None, **kw):
    if not getattr(_waiting, "on", False):
        ensure_server()
    return _request(method, path, body, **kw)


_waiting = threading.local()       # on: this thread's command is waiting for its run (_following)


@contextlib.contextmanager
def _following():
    """While a command waits for the run it started and fetches what came of it, no request starts the
    server: one that was stopped has lost the run (also when it has been started again since), and the
    command ends saying so."""
    _waiting.on = True
    try:
        yield
    except (urllib.error.URLError, ConnectionError) as e:
        if isinstance(getattr(e, "reason", None), TimeoutError):      # there, but slow
            raise
        raise ActionError(STOPPED) from None
    except ActionError as e:
        if str(e).startswith(("503: the server is shutting down", "404: unknown")):
            raise ActionError(STOPPED) from None
        raise
    finally:
        _waiting.on = False


STOPPED = "the WhisperMerger server was stopped before this command had its result"


def _start(path: str, body: Optional[dict], **kw) -> dict:
    """POST that starts a run (a job, a batch, a benchmark), keeping track of it in `started`."""
    global started
    ensure_server()                    # a server still starting hasn't been sent the run yet
    started = "sent"
    r = _api("POST", path, body, **kw)
    started = r.get("job_id") or r.get("batch_id")
    return r


def _no_audio(name: str) -> str:
    """Said of a file with no audio in it (as withAudio in the page): beside its entry in add_files,
    and as the refusal of transcribe and run_batch."""
    return f"no audio could be read from {name}"


def _register(paths: list[str]) -> list[dict]:
    """Register files (and every media file under folders) with the server, in place. A folder's
    files that couldn't be read come with no tracks, and are marked "in_folder"."""
    items = []
    for p in paths:
        p = str(Path(p).expanduser().resolve())
        if Path(p).is_dir():
            found = _api("POST", "/api/add-folder", {"path": p, "unreadable": True}, timeout=600)
            items += [it if it["source"]["tracks"] else {**it, "in_folder": True} for it in found]
        else:                          # a file that stores no length is read to its end to measure it
            items += _api("POST", "/api/add-path", {"paths": [p]}, timeout=600)
    if not items:
        raise ActionError("no audio or video files found in those paths")
    return items


def _with_audio(items: list[dict], unreadable: list[str]) -> list[dict]:
    """The registered files, refused when one has no audio in it (a folder scan already leaves
    such files out): what transcribe and run_batch run on. A folder's files that couldn't be read
    are left out, and their names added to `unreadable`."""
    left = [it["source"]["filename"] for it in items if it.get("in_folder")]
    items = [it for it in items if not it.get("in_folder")]
    for it in items:
        if not it["source"]["tracks"]:
            raise ActionError(_no_audio(it["source"]["filename"]))
    if not items:
        raise ActionError(_no_audio(", ".join(left)))
    unreadable += left
    return items


def _bleed_pairs(bleed_from: Optional[list[str]]) -> dict[int, list[int]]:
    """bleed_from ("2:1": track 2 picks up bleed from track 1, numbered from 1) as {track: [sources]}."""
    pairs: dict[int, list[int]] = {}
    for entry in bleed_from or []:
        m = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", str(entry))
        if not m:
            raise ActionError(f"bleed_from {entry!r} isn't TRACK:SOURCE, such as 2:1 for track 2 picking up bleed from track 1")
        if int(m[1]) == int(m[2]):
            raise ActionError(f"bleed_from {m[1]}:{m[2]} names one track twice: a track can't pick up bleed from itself")
        pairs.setdefault(int(m[1]), []).append(int(m[2]))
    return pairs


def _selection(item: dict, names: Optional[list[str]], tracks: Optional[list[int]], seq: int,
               bleed: Optional[dict[int, list[int]]] = None) -> dict:
    """The file's tracks as the run gets them."""
    have = [t["track_index"] + 1 for t in item["source"]["tracks"]]
    for t, srcs in (bleed or {}).items():
        for s in srcs:
            if (n := s if t in have else t) not in have:
                raise ActionError(f"bleed_from {t}:{s} names track {n}, but {item['source']['filename']} "
                                  f"has {len(have)} track{'' if len(have) == 1 else 's'}")
    sel = []
    for k, t in enumerate(item["source"]["tracks"]):
        sel.append({"track_index": t["track_index"],
                    "speaker": names[k] if names and k < len(names) and names[k] else t["speaker"],
                    "selected": tracks is None or (t["track_index"] + 1) in tracks,
                    "bleed_from": [s - 1 for s in (bleed or {}).get(t["track_index"] + 1, [])]})
    return {"file_id": item["file_id"], "sequence": seq, "tracks": sel}


def _left_out(items: list[dict], sources: list[dict]) -> list[str]:
    """The joined files the run leaves out because `tracks` chose none of theirs; [] when it chose
    none in any file (the run then fails and says so)."""
    out = [it["source"]["filename"] for it, s in zip(items, sources) if not any(t["selected"] for t in s["tracks"])]
    return out if len(out) < len(items) else []


def _asked(run_id: str, question: dict) -> dict:
    """What a run that stopped to ask returns: the question, its choices and how to answer."""
    return {"status": "waiting for your answer", "question": question,
            "next": f"answer it (answer {run_id} download | skip | language, the last with --language en); "
                    "the run then carries on, follow it with get_progress or get_batch"}


def _run_post(run_id: str, verb: str, body=None) -> dict:
    """POST to a job's route, or to the batch's of the same name when the id isn't a job's."""
    try:
        return _api("POST", f"/api/{verb}/{run_id}", body)
    except ActionError as e:
        if not str(e).startswith("404"):
            raise
    return _api("POST", f"/api/batch/{run_id}/{verb}", body)


def _numbered_from_1(what: str, *numbers: Optional[int]) -> None:
    for n in numbers:
        if n is not None and n < 1:
            raise ActionError(f"no {what} {n}: a batch's projects and files are numbered from 1, as get_batch shows them")


def _batch_path(batch_id: str, project: Optional[int], file: Optional[int]) -> str:
    """The route of one project, or one of its files, in a batch (both numbered from 1, as get_batch shows).
    A number below 1 is refused: read as "none given", it would mean another project, or every file."""
    _numbered_from_1("project", project)
    _numbered_from_1("file", file)
    return f"/api/batch/{batch_id}/project/{(project or 1) - 1}" + (f"/file/{file - 1}" if file else "")


def _paused(p: dict, step: str) -> str:
    return "GPU released" if p["gpu_freed"] else f"pausing: {step} finishes first"


def _card(p: dict) -> dict:
    """A run's warnings (busy card, wrong language), as get_progress and get_batch give them: only when
    there is something to say, so a run without them answers as before."""
    out = {"gpu_warning": p["gpu_warning"]} if p.get("gpu_warning") else {}
    if p.get("gpu_released_at_end"):
        out["gpu_released_at_end"] = True
    if p.get("language_warning"):
        out["language_warning"] = p["language_warning"]
    return out


def _card_note(d: dict) -> dict:
    """The "card_note" of a started run or a listed model, only when there is one."""
    return {"card_note": d["card_note"]} if d.get("card_note") else {}


def _say_warning(p: dict, said: list) -> None:
    """Say the run's warnings (busy card, wrong language) on the terminal once, when they first appear."""
    for text in (p.get("gpu_warning"), p.get("language_warning"),
                 *(f"{x['name']}: {x['language_warning']}" for x in p.get("items", []) if x.get("language_warning"))):
        if text and text not in said:
            said.append(text)
            _say(f"warning: {text}")


def _wait_job(job_id: str) -> dict:
    """Follow a job until it's done, or until it stops to ask something (then p["question"] is set)."""
    last, said = None, []
    while True:
        p = _request("GET", f"/api/progress/{job_id}")
        _say_warning(p, said)
        msg = f"{round(p['progress'] * 100)}% · {p['message']}"
        if msg != last and p["message"]:
            _say(msg)
            last = msg
        if p["status"] == "done" or p.get("question"):
            return p
        if p["status"] in ("error", "canceled"):
            raise ActionError(f"job {p['status']}: {p.get('error') or p['message']}")
        time.sleep(1)


def _result(run_id: str, project: Optional[int] = None, file: Optional[int] = None) -> tuple[dict, str]:
    """A finished transcript on the server and its route: a job's, or with a project / file number
    one of a batch's."""
    if project is None and file is None:
        path = f"/api/result/{run_id}"
        try:
            return _api("GET", path), path
        except ActionError as e:
            if not str(e).startswith("404"):
                raise
            try:                                 # a batch id without its project / file number?
                b = _api("GET", f"/api/batch/{run_id}")
            except ActionError:
                raise e from None
        parts = [f'project {n} "{p["name"]}"' + (" (files: " + ", ".join(
                     f"{m} {f['name']}" for m, f in enumerate(p["files"], 1)) + ")" if p.get("files") else "")
                 for n, p in enumerate(b["projects"], 1)]
        raise ActionError(f"{run_id} is a batch id: add project, and file for a project with one transcript "
                          f"per file (numbers as get_batch shows them). Its projects: {'; '.join(parts)}")
    path = _batch_path(run_id, project, file) + "/result"
    return _api("GET", path)["merged"], path


# Reading .srt / .txt / .csv transcripts: the same rules as the Edit Transcript tab (parseSrt /
# parseTxt / parseCsv in frontend/app.js), which mirror what backend/app/export.py writes. These
# formats carry no word timings.

def _srt_time(v: str) -> float:
    """"HH:MM:SS,mmm" (or with ".") -> seconds; 0 when it isn't a time."""
    m = re.search(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})", v)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float("0." + m[4]) if m else 0.0


def _speaker_lines(rows: list[tuple], on_change: bool = False) -> list[dict]:
    """The transcript lines of rows (start, end, body, flags); a body's leading "Name: " (as exports
    with speakers write it) is the speaker. A line with no text is written "Name: ", read here as
    just "Name:"; a line's whole text can be "Listen:" too, so that is a speaker only when another
    line of the file has that name. on_change (SRT): a file whose first line has a name may name the
    speaker only when it changes, so there a line without one is the speaker's of the line before it."""
    named = [re.fullmatch(r"([^:]{1,40}):\s(.*)", body) for _, _, body, _ in rows]
    names = {m[1].strip() for m in named if m}
    lines = []
    for (start, end, body, flags), m in zip(rows, named):
        alone = re.fullmatch(r"([^:]{1,40}):", body)
        speaker, text = ((m[1].strip(), m[2]) if m else
                         (alone[1].strip(), "") if alone and alone[1].strip() in names else (None, body))
        if speaker is None:
            on_change = on_change and bool(lines)        # the first line has no name: none is carried on
            speaker = lines[-1]["speaker"] if on_change else "Speaker"
        lines.append({"speaker": speaker, "start": start, "end": end, "text": text, "words": [], "flags": list(flags)})
    return lines


# A subtitle's line break between two characters of scripts written without spaces (Thai to Khmer, Chinese and
# Japanese with their punctuation) stands for no space: export splits such text there. Any other is a space.
_NO_SPACE = "\u0e01-\u0eff\u1000-\u109f\u1780-\u17ff\u3001-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff9f\U00020000-\U0003ffff"
_JOINED = re.compile(f"(?<=[{_NO_SPACE}])\n(?=[{_NO_SPACE}])")


def _parse_srt(text: str) -> list[dict]:
    rows = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        i = 1 if lines and re.fullmatch(r"\d+", lines[0].strip()) else 0     # optional cue number
        tc = re.search(r"(.+?)\s*-->\s*(.+)", lines[i]) if i < len(lines) else None
        if tc:
            body = _JOINED.sub("", "\n".join(lines[i + 1:])).replace("\n", " ").strip()
            rows.append((_srt_time(tc[1]), _srt_time(tc[2]), body, ()))
    return _speaker_lines(rows, on_change=True)


def _parse_txt(text: str) -> list[dict]:
    """A line without "[start --> end]" (TXT exported with timestamps off) loads at 0, flagged no_timing."""
    rows = []
    for line in filter(None, map(str.strip, text.split("\n"))):
        m = re.fullmatch(r"\[(.+?)\s*-->\s*(.+?)\]\s*(.*)", line)
        rows.append((_srt_time(m[1]), _srt_time(m[2]), m[3], ()) if m else (0.0, 0.0, line, ("no_timing",)))
    return _speaker_lines(rows)


_CSV_QUOTED = re.compile(r'"([^"]*(?:""[^"]*)*)"(?!")')
_CSV_PLAIN = re.compile(r"[^,\n]*")


def _csv_rows(text: str) -> list[list[str]]:
    """The rows of a CSV, read as csv.reader does, but a stray quote is text, so it can't take the rows after
    it into its field: one that opens a field and isn't closed on its line, nor at the end of a field on a
    later one. Mirrors parseCsvRows in frontend/app.js."""
    s = re.sub(r"\r\n?", "\n", text)
    rows, row, i = [], [], 0
    while i < len(s):                              # one field a time; i ends after the "," or line break behind it
        field, q = "", _CSV_QUOTED.match(s, i)
        if q and ("\n" not in q[1] or s[q.end():q.end() + 1] in ("", ",", "\n")):
            field, i = q[1].replace('""', '"'), q.end()
        rest = _CSV_PLAIN.match(s, i)
        row.append(field + rest[0])
        i = rest.end() + 1
        if s[i - 1:i] == ",":
            if i == len(s):
                row.append("")
        else:
            rows.append(row)
            row = []
    return rows + [row] if row else rows


def _parse_csv(text: str) -> list[dict]:
    """Columns start, end, speaker, text, flags: by name when the first row names them, else in that order."""
    rows = [r for r in _csv_rows(text) if any(r)]
    cols = ["start", "end", "speaker", "text", "flags"]
    head = [h.strip().lower() for h in rows[0]] if rows else []
    if head[:2] == cols[:2]:
        at, rows = {c: head.index(c) if c in head else -1 for c in cols}, rows[1:]
    else:
        at = {c: i for i, c in enumerate(cols)}

    def cell(r, c):
        return r[at[c]] if 0 <= at[c] < len(r) else ""

    def num(v):
        try:
            return float(v)
        except ValueError:
            return 0.0

    return [{"speaker": (cell(r, "speaker") or "Speaker").strip(), "start": num(cell(r, "start")),
             "end": num(cell(r, "end")), "text": cell(r, "text"), "words": [],
             "flags": [f.strip() for f in cell(r, "flags").split("|") if f.strip()]} for r in rows]


_PARSERS = {".srt": _parse_srt, ".txt": _parse_txt, ".csv": _parse_csv}


# Reading .txt transcripts from DaVinci Resolve (FR-UI-6): the same rules as txtLayout / parseLayout
# in frontend/app.js, so both give the same lines and times. The layout is told apart by content:
# the first line that looks like a time decides.
FRAME_RATE = 30.0       # frames per second for Resolve times when none is given
_LAYOUTS = {            # checked in this order; "own" is WhisperMerger's own TXT ("[start --> end] ...")
    "own": re.compile(r"\[.+?-->.+?\].*"),
    "resolve": re.compile(r"\[(\d+):(\d\d):(\d\d)([:;])(\d+)\s*-\s*(\d+):(\d\d):(\d\d)([:;])(\d+)\]?"),   # "]" may be missing (hand edits)
}
_TIMECODE = re.compile(r"(\d+):([0-5]\d):([0-5]\d)([:;])(\d+)")   # a timeline start, HH:MM:SS:FF (or ";" before the frames)
FRAME_RATE_REFUSED = "frame_rate must be a number above 0, such as 24, 25 or 29.97"
TIMELINE_START_REFUSED = "timeline_start must be a timecode such as 01:00:00:00 (hours:minutes:seconds:frames)"
SOUND_LABEL_SPEAKER = "CC"   # the speaker of a Resolve entry without one, such as "(Phone Ringing)": closed caption


def _txt_layout(text: str) -> Optional[str]:
    """"resolve" for a .txt in DaVinci Resolve's layout, else None (WhisperMerger's own, or any other text)."""
    for line in text.replace("\r", "").split("\n"):
        hit = next((k for k, rx in _LAYOUTS.items() if rx.fullmatch(line.strip())), None)
        if hit:
            return None if hit == "own" else hit
    return None


def _ms(x: float) -> float:
    """Seconds rounded to the millisecond, half up (as Math.round in the page)."""
    return math.floor(x * 1000 + 0.5) / 1000


def _tc_frames(tc: tuple, nominal: int) -> int:
    """(h, m, s, f, drop) -> frames from 00:00:00:00. Drop-frame (";" before the frames) skips frame
    numbers 0 and 1 (0-3 at 60) every minute except each tenth, so its labels keep to the clock."""
    h, m, s, f, drop = tc
    mins = h * 60 + m
    n = (mins * 60 + s) * nominal + f
    if drop and nominal in (30, 60):
        n -= nominal // 15 * (mins - mins // 10)
    return n


def _frame_seconds(tc: tuple, rate: float, start: tuple) -> float:
    """A frame timecode in seconds at `rate` frames a second, counted from the timeline start
    (h, m, s, f), which is counted the way the timecode is (drop-frame or not)."""
    nominal = math.floor(rate + 0.5)          # 23.976 counts 24 frames a labelled second, 29.97 counts 30
    return _ms((_tc_frames(tc, nominal) - _tc_frames((*start, tc[4]), nominal)) / rate)


def _parse_layout(text: str, frame_rate: float = FRAME_RATE,
                  timeline_start: Optional[str] = None) -> tuple[list[dict], str]:
    """Lines of a Resolve .txt, and the timeline start they are counted from as a timecode. Each entry
    is a time line, then the speaker, then the text; a block with one line (a sound label, or
    speaker detection off) has no speaker and gets SOUND_LABEL_SPEAKER, as has one whose first line
    starts with a space (Resolve indents text). timeline_start (a timecode) is where the times count
    from; by default the start of the hour the first entry is in (a Resolve timeline usually starts
    at 01:00:00:00). A start later than the first line is refused."""
    rx, entries = _LAYOUTS["resolve"], []
    for raw in text.replace("\r", "").split("\n"):
        m = rx.fullmatch(raw.strip())
        if m:
            entries.append({"m": m, "body": []})
        elif entries and raw.strip():
            entries[-1]["body"].append(raw)
    if timeline_start is None:
        g = entries[0]["m"] if entries else None
        timeline_start = f"{int(g[1]) if g else 0:02d}:00:00{g[4] if g else ':'}00"
    t = _TIMECODE.fullmatch(timeline_start)
    start = (int(t[1]), int(t[2]), int(t[3]), int(t[5]))
    segs, first = [], None
    for e in entries:
        body, g = e["body"], e["m"]
        named = len(body) >= 2 and not body[0][:1].isspace()
        words = " ".join(b.strip() for b in body[1 if named else 0:] if b.strip())
        if not words:
            continue
        a = (int(g[1]), int(g[2]), int(g[3]), int(g[5]), g[4] == ";")
        b = (int(g[6]), int(g[7]), int(g[8]), int(g[10]), g[9] == ";")
        if first is None or a[:4] < first[0]:
            first = (a[:4], f"{g[1]}:{g[2]}:{g[3]}{g[4]}{g[5]}")
        segs.append({"speaker": body[0].strip() if named else SOUND_LABEL_SPEAKER,
                     "start": _frame_seconds(a, frame_rate, start), "end": _frame_seconds(b, frame_rate, start),
                     "text": words, "words": [], "flags": []})
    if first and start > first[0]:
        raise ActionError(f"timeline_start {timeline_start} is later than the first line, which starts at {first[1]}")
    return segs, timeline_start


def _transcript_file(source: str) -> Optional[Path]:
    """The transcript file `source` names, or None for a job or batch id (32 hex digits, or anything
    that could be a mistyped one: the server then says it has none). Refused when it is no such file:
    missing, a folder, or a kind that isn't read here."""
    path = Path(source).expanduser()
    if re.fullmatch(r"[0-9a-f]{32}", source) or re.fullmatch(r"[A-Za-z0-9_-]+", source) and not path.exists():
        return None
    if path.is_dir():
        raise ActionError(f"{source} is a folder: give one transcript file, or a job or batch id")
    if not path.is_file():
        raise ActionError(f"there is no file {source}")
    if path.suffix.lower() not in (".json", *_PARSERS):
        raise ActionError(f"{path.name} isn't a transcript file: use a WhisperMerger .json, or an .srt, .txt or .csv")
    return path


def _read_json(path: Path) -> dict:
    """A WhisperMerger .json transcript; refused when the file is something else."""
    try:
        merged = json.loads(path.read_text("utf-8-sig"))
    except ValueError:                           # not JSON, or not UTF-8
        raise ActionError(f"{path.name} can't be read as JSON") from None
    segs = merged.get("segments") if isinstance(merged, dict) else None
    if not isinstance(segs, list) or not all(isinstance(s, dict) and {"speaker", "start", "end", "text"} <= s.keys()
                                             for s in segs):
        raise ActionError(f"{path.name} isn't a WhisperMerger transcript: it needs a \"segments\" list whose lines "
                          "each have a speaker, start, end and text")
    return merged


def _merged(source: str, project: Optional[int] = None, file: Optional[int] = None,
            frame_rate: float = FRAME_RATE, timeline_start: Optional[str] = None) -> tuple[dict, str]:
    """A transcript from a job id, a batch id with a project / file number, or a transcript file (a
    WhisperMerger .json, or an .srt, .txt or .csv; a .txt may be a DaVinci Resolve transcript, whose
    frame times are read at frame_rate from timeline_start, kept in the result's "timeline_start"),
    plus a default export name."""
    path = _transcript_file(source)
    ext = path.suffix.lower() if path else None
    if ext == ".json":
        return _read_json(path), path.stem
    if path:
        if not (math.isfinite(frame_rate) and frame_rate > 0):
            raise ActionError(FRAME_RATE_REFUSED)
        if timeline_start is not None:
            timeline_start = timeline_start.strip()
            if not _TIMECODE.fullmatch(timeline_start):
                raise ActionError(TIMELINE_START_REFUSED)
        text = path.read_text("utf-8-sig", errors="replace")
        layout = _txt_layout(text) if ext == ".txt" else None
        if layout:
            segs, used = _parse_layout(text, frame_rate, timeline_start)
        else:
            segs = _PARSERS[ext](text)
        if not segs:
            raise ActionError(f"no transcript lines found in {path.name}")
        return {"segments": segs, **({"timeline_start": used} if layout else {})}, path.stem
    merged, _ = _result(source, project, file)
    name = Path(merged["sources"][0]["filename"]).stem if merged.get("sources") else "transcript"
    return merged, f"{name} Transcript"


def _known_formats(formats: list[str]) -> None:
    """Refuse a format there is no such thing as, or none at all."""
    bad = [f for f in formats if f not in FORMATS]
    if bad:
        raise ActionError(f"unknown format {', '.join(map(str, bad))} (use {', '.join(FORMATS)})")
    if not formats:
        raise ActionError(f"choose at least one format (of {', '.join(FORMATS)})")


def _out_folder(out: str) -> Path:
    """The folder to write to; refused when it can't be made or written in."""
    folder = Path(out).expanduser().resolve()
    try:
        check_folder(folder)
    except RuntimeError as e:
        raise ActionError(str(e)) from None
    return folder


def _write(merged: dict, out: str, filename: str, formats: list[str], options: dict, raw: bool = False) -> list[str]:
    _known_formats(formats)
    folder = _out_folder(out)
    folder.mkdir(parents=True, exist_ok=True)
    # The server writes them, as it does for the editor's Export into a folder; files of the same
    # name are written over here, as export always has.
    return _api("POST", "/api/export-to-folder", {"merged": merged, "options": options, "filename": filename,
                                                  "folder": str(folder), "formats": formats, "replace": True,
                                                  **({"raw": True} if raw else {})})["files"]


def _export_options(max_chars: int, max_lines: int, pad: float, subtitle_limits: bool,
                    show_speakers: bool, name_on_change: bool, txt_timestamps: bool,
                    min_duration: float = 1.0, edited_timing: str = "align", safe_cut: bool = False) -> dict:
    if edited_timing not in EDITED_TIMING:
        raise ActionError(f"edited_timing is one of {', '.join(EDITED_TIMING)}")
    return {"apply_limits": subtitle_limits, "chars_per_line": max_chars, "max_lines": max_lines,
            "pad_seconds": pad, "show_speakers": show_speakers, "label_on_change": name_on_change,
            "txt_timestamps": txt_timestamps, "min_duration": min_duration, "edited_timing": edited_timing,
            "safe_cut": safe_cut}


_EXPORT_KEYS = tuple(inspect.signature(_export_options).parameters)
# How the tracks are merged: the server's own names (MergeOptionsIn), so they pass straight through.
_MERGE_KEYS = ("detect_conflicts", "backchannel_render", "backchannel_max_words", "overlap_min_seconds",
               "bleed_window_seconds", "bleed_similarity", "bleed_prefer_ratio")


def _merge_options(values: dict) -> dict:
    """The merge options among `values`, checked here so a wrong value gets a plain answer, not the server's 422."""
    if values["backchannel_render"] not in BACKCHANNEL_RENDER:
        raise ActionError(f"backchannel_render is one of {', '.join(BACKCHANNEL_RENDER)}")
    return {k: values[k] for k in _MERGE_KEYS}


def _shown(merged: dict, drop_empty: bool = False) -> dict:
    """merged as get_transcript shows it: without filler words when "Remove filler words" is on (read
    from the settings file the server keeps, so a transcript file needs no server). drop_empty: as
    export writes it, without the lines that held only filler words."""
    return fillers.apply(merged, modelstore.remove_fillers(), fillers.lists(modelstore.filler_words()),
                         modelstore.my_languages(), drop_empty)


def _fmt_time(s: float) -> str:
    return f"{int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{s % 60:05.2f}"


# --- the log of the commands that came in -------------------------------------------------

# Arguments the log never gets: transcript text (edit_lines; the Benchmark's words) and speaker names
# (people's names: transcribe's and run_batch's names, also inside run_batch's projects; edit_lines' rename,
# remove_speaker and speaker; export's leave_out_speakers).
LEFT_OUT = {"text", "names", "rename_from", "rename_to", "remove_speaker", "speaker", "leave_out_speakers"}


def _logged(key: str, value):
    """An argument as the log gets it: "(left out)" for one in LEFT_OUT, also inside run_batch's projects."""
    if key in LEFT_OUT:
        return "(left out)"
    if key == "projects" and isinstance(value, list):
        return [{k: _logged(k, v) for k, v in p.items()} if isinstance(p, dict) else p for p in value]
    return value


def call(fn: Callable, kwargs: dict, client: str = "script"):
    """Run action `fn` with `kwargs`, then add it to the server log as a request from `client` (cli.py
    says "cli", mcp_server.py "mcp"): the action, the arguments
    given (those that differ from the defaults, transcript text and speaker names left out: LEFT_OUT),
    its result (ok, refused, error, interrupted; an error's message without the data it was given or
    a speaker name), how long it took and the
    run it started or named. The log never starts the server, never fails the action and adds at most
    LOG_TIMEOUT_S to it: when the action found the server down, the entry is left out at once.
    get_log is never logged (reading the log doesn't write to it); status, get_progress and get_batch
    are logged as debug, since a caller that waits asks them over and over."""
    global _server_seen
    _server_seen = None
    began = time.monotonic()
    outcome, error, result = "ok", None, None
    try:
        result = fn(**kwargs)
        return result
    except ActionError as e:
        outcome, error = "refused", e.logged or str(e)
        raise
    except KeyboardInterrupt:
        outcome = "interrupted"
        raise
    except Exception as e:
        outcome, error = "error", f"{type(e).__name__}: {serverlog.error_text(e)}"
        raise
    finally:
        if fn is not get_log:
            _log_call(fn, kwargs, client, outcome, error, time.monotonic() - began, result)


def _log_call(fn: Callable, kwargs: dict, client: str, outcome: str, error: Optional[str], seconds: float,
              result) -> None:
    params = inspect.signature(fn).parameters
    args = {k: _logged(k, v) for k, v in kwargs.items()
            if k in params and v != params[k].default}
    job = result.get("job_id") or result.get("batch_id") if isinstance(result, dict) else None
    for k in ("run_id", "job_id", "batch_id"):
        job = job or kwargs.get(k)
    body = {"client": client, "action": fn.__name__, "args": args, "outcome": outcome, "error": error,
            "seconds": round(seconds, 2), "job": job if isinstance(job, str) else None,
            "debug": fn in (status, get_progress, get_batch)}
    try:
        # a server found down is not asked again (on Windows a refused connection takes 2 s to report)
        if _server_seen is not False and (_server_seen or _listening(LOG_TIMEOUT_S)):
            # A server that takes the request writes the entry, even if its answer comes too late
            _request("POST", "/api/log/client", json.loads(json.dumps(body, default=str)), timeout=LOG_TIMEOUT_S)
    except (Exception, KeyboardInterrupt):  # the log is never why a command fails, or waits after Ctrl+C
        pass


# --- the actions ---------------------------------------------------------------------------

def add_files(paths: list[str]) -> list[dict]:
    """Look at audio/video files (or every one under a folder) without transcribing: each file's
    id, duration and audio tracks (one per microphone in a multi-track recording). A file with no
    audio in it (a silent video, or a file that can't be read) has no tracks and a "warning" saying
    so; transcribe and run_batch refuse it. Under a folder, silent videos are left out, and a file
    that can't be read is listed the same way; transcribe and run_batch leave it out of the run."""
    return [{"file_id": it["file_id"], "filename": it["source"]["filename"],
             "duration": it["source"]["duration"],
             "tracks": [{"track": t["track_index"] + 1, "speaker": t["speaker"]} for t in it["source"]["tracks"]],
             **({} if it["source"]["tracks"] else {"warning": _no_audio(it["source"]["filename"])})}
            for it in _register(paths)]


def transcribe(paths: list[str], names: Optional[list[str]] = None, tracks: Optional[list[int]] = None,
               language: Optional[str] = None, out: Optional[str] = None,
               formats: list[str] = ["srt", "json"], wait: bool = False,
               bleed_from: Optional[list[str]] = None,
               detect_conflicts: bool = True, backchannel_render: str = "parenthetical",
               backchannel_max_words: int = 4, overlap_min_seconds: float = 2.0,
               bleed_window_seconds: float = 2.0, bleed_similarity: float = 0.7,
               bleed_prefer_ratio: float = 1.5, word_timing: bool = True) -> dict:
    """Transcribe audio/video files into one merged, speaker-labeled transcript.

    paths: files to transcribe; several are joined in that order on one timeline.
    names: speaker name for each audio track, in track order (default "Speaker 1", "Speaker 2", ...; an empty name keeps the default: ",Guest" on the command line names only track 2). Where two or more used tracks of one file have the same name (spaces around it and upper or lower case don't count), such as a raw and a processed recording of one microphone, each gets its track number on it in the transcript: "Host (track 2)", "Host (track 3)". They count as one voice, so they are not compared with each other for backchannels, overlaps and bleed, and a bleed_from between them does nothing. To keep only one of them, see edit_lines remove_speaker. The same name in different files is the same person across files and gets no number for that.
    tracks: which tracks to use, numbered from 1 (default: all). A file with none of them is left out of the joined transcript and listed in "left_out"; its length still counts in the timeline. With none in any file, the job fails and there is no "left_out".
    bleed_from: which track's microphone also picks up another track's voice (bleed), each as TRACK:SOURCE with tracks numbered as in tracks, e.g. 2:1 when track 2 also hears track 1 (a person near that mic, or speakers playing that track's audio); several for several sources (3:1,3:2). Where the two give the same words at about the same time, the source track's line is then marked preferred whatever the loudness (bleed_prefer_ratio isn't used for that pair); both lines stay in the transcript, flagged as bleed. Two tracks that name each other, or none named (the default), are left to the loudness rule.
    language: language code such as "en", "pt-PT" or "pt-BR" (default: detect it).
    out: folder to write the transcript files to, made if it isn't there; implies waiting for the result. The files are named after the recording, and files of the same name in the folder are written over, an earlier transcript of the same recording too. A folder that can't be made or written in, or an unknown format, is refused before anything is transcribed. With "Remove filler words" on, the files leave out the filler words, as export does; export the job with raw for every word.
    formats: what to write to `out`: srt, txt, csv, json.
    wait: wait until it's done (long files take minutes) and return {job_id, status, elapsed}. Waiting never starts another server: if this one is stopped meanwhile, it ends with an error that says so.
    detect_conflicts: flag backchannels, overlaps and microphone bleed between speakers; off only orders the lines by time.
    backchannel_render: a short reaction ("mm-hm") inside someone else's line is written "parenthetical" (its own line, in brackets), "separate" (its own line, as said) or "skip" (left out).
    backchannel_max_words: a reaction counts as a backchannel when it has fewer words than this. Japanese, Chinese, Thai and other text written without spaces counts one word per character.
    overlap_min_seconds: two speakers talking at once for at least this long are flagged as an overlap.
    bleed_window_seconds: bleed is one voice picked up by two microphones; lines that start within this many seconds of each other are compared for it.
    bleed_similarity: how alike two such lines must read to count as bleed, from 0 to 1.
    bleed_prefer_ratio: the louder microphone's line is marked preferred only when it is at least this many times louder.
    word_timing: time every word (the default). Off takes roughly half the time per file and needs no per-language word-timing model, so none is downloaded or asked about. The words are the same, but there are no word-level times and the lines are longer: one per stretch of speech (up to about 30 seconds) instead of one per sentence, so line start and end times are coarser and SRT splits inside a line are estimated. The result's "language" then says "(no word timing)".
    Returns {job_id} at once otherwise (plus "files" when `out` is given); follow it with
    get_progress, then read it with get_transcript. "unreadable" lists the files of a folder that
    couldn't be read and were left out, when there are any. A file transcribed before with the same model
    and language comes from the cache and is done immediately.
    With no language given, a run can stop to ask before a big word-timing download for a language
    it detected: waiting then ends early with the question (see answer), and nothing is written
    to `out` yet (export it once the job is done).
    With a model beside Whisper in use (use_model), Auto-detect checks each track's language with
    Whisper large-v3: it loads for the check (about 14 s) and is unloaded before that model starts;
    a track with a language given skips the check. A track in a language that model doesn't cover
    (with an English-only model, any language but English) is written by large-v3. A missing
    large-v3 is downloaded first (about 3 GB): the run waits for the download, shown in get_progress. A European Portuguese (pt-PT) track is
    written by the Portugal model (set_pt_model: large-v3 by default, or CAMÕES) and cached under it, whatever model is in use.
    "card_note" is a hint, when the Whisper model that writes the text is too big for this graphics card (see
    list_models): the run is slower than it need be, and goes on all the same. With Auto-detect it is about
    the model in use.
    Waiting also returns "gpu_warning", "gpu_released_at_end" and "language_warning" when there are, as
    get_progress does."""
    options = _merge_options(locals())
    if out:
        _known_formats(formats)                  # now, not once it is all transcribed
    unreadable: list[str] = []
    items = _with_audio(_register(paths), unreadable)
    bleed = _bleed_pairs(bleed_from)
    sources = [_selection(it, names, tracks, k, bleed) for k, it in enumerate(items)]
    if out:
        _out_folder(out)
    started = _start("/api/transcribe",
                     {"sources": sources, "language": language, "options": options,
                      "word_timing": word_timing})
    job_id = started["job_id"]
    result = {"job_id": job_id, **_card_note(started)}
    if left_out := _left_out(items, sources):
        result["left_out"] = left_out
    if unreadable:
        result["unreadable"] = unreadable
    if out or wait:
        if result.get("card_note"):
            _say(f"note: {result['card_note']}")
        with _following():
            p = _wait_job(job_id)
            if p.get("question"):
                return {**result, **_asked(job_id, p["question"])}
            result.update(status="done", elapsed=round(p["elapsed"], 1))
            if p.get("language"):
                result["language"] = p["language"]
            result.update(_card(p))
            if out:
                merged, name = _merged(job_id)
                result["files"] = _write(merged, out, name, formats, {})
    return result


def _step_end(p: dict) -> dict:
    """A running run's or row's "step_end_percent" (see get_progress); nothing once it has ended."""
    if p["status"] != "running":
        return {}
    return {"step_end_percent": round(max(p.get("step_end", 0.0), p["progress"]) * 100)}


def get_progress(job_id: str) -> dict:
    """Progress of a transcription job: status (queued, running, done, error, canceled), percent and
    stage. Poll every few seconds until status is done, then call get_transcript. One transcription
    runs on the GPU at a time: while another is running (in the app, a batch or another job), the
    stage says "waiting for another run to finish" and the percent stays put; that's not stuck.
    When the result has "question", the job has stopped to ask (its message says "waiting for your
    answer") and stays put until you call answer. Once done, "language" is what Auto-detect chose
    and how sure it was, e.g. "English 97%", with "(no word timing)" when the run went without it.
    With a model beside Whisper in use, a track's stage names the model writing it, or the model
    used in its place, e.g. "Cohere Transcribe doesn't cover Swedish: using Whisper large-v3".
    A canceled job that had finished some of its tracks says how many, e.g. "canceled · 1 of 2
    tracks transcribed, kept for a retry": nothing is written, but running it again reuses them.
    When another program holds so much of the graphics card that the run gets half its batch size or
    less, or would get it if its model were fitted now, "gpu_warning" says so: both can be much slower while the other program is working. It is
    there from the model's loading on, or some 5 to 10 seconds after another program filled the card during a track (the batch size
    stays as it is), and it stays when the other program closes, until a later track uses a model on the card: that one takes
    the card as it is then (with only saved results or tracks written by Phonon-2.5 left, the warning stays to the end of the run). A run that still had it when it ended (done, canceled
    or failed) with no other run in progress unloads its models, as release_gpu does, and then has
    "gpu_released_at_end": true (not when a pause had unloaded them already). Neither appears on a
    card with room. "gpu_warning" also says when another program's computing nearly stops the run, however little memory that program
    holds: "another program keeps the graphics card so busy that this run hardly moves until that program
    stops". That comes some 10 seconds after it began and goes some 10 seconds after it ended; once the run
    has ended, the warning says that it was so for part of the time. It unloads no models. With both, the
    memory warning comes first and "; also, " joins them. While it runs, "step_end_percent" is where the step under way ends (a track's
    first pass or transcription, its word timing, or the merge; for Label Track a speaker, for
    Benchmark a model; the same as "percent" while it waits for another run or a download): the
    percent can reach it before the next step starts, never pass it.
    "language_warning" is there when a language was chosen but a track clearly sounds like another one,
    e.g. "This sounds like English, but Language is set to Portuguese.": Whisper then writes a rough
    translation into the chosen language. The run goes on all the same; cancel it, and run it with the
    right language or none. Only a multilingual Whisper model that writes a track's text listens for
    this (not a model beside Whisper, an English-only one or CAMÕES), and it needs at least 10 s of
    speech; languages easily taken for each other, such as Portuguese and Galician, don't count."""
    p = _api("GET", f"/api/progress/{job_id}")
    out = {"status": p["status"], "percent": round(p["progress"] * 100), "message": p["message"],
           "elapsed": round(p["elapsed"], 1), "error": p["error"], **_step_end(p)}
    if p.get("language"):
        out["language"] = p["language"]
    out.update(_card(p))
    if p["paused"]:
        out["paused"] = _paused(p, "the track being transcribed (Label Track: the speaker, Benchmark: the model)")
    if p.get("question"):
        out.update(_asked(job_id, p["question"]), status=p["status"])
    return out


def answer(run_id: str, choice: str, language: Optional[str] = None) -> dict:
    """Answer the question a job or batch stopped to ask (get_progress / get_batch show it under
    "question"). Auto-detect asks before a big word-timing download for a language that isn't in
    "Languages I use" (Models tab, or set_my_languages).

    run_id: the job id or batch id that is waiting.
    choice: "download" (get the model and continue), "skip" (continue without word timing for this file: line timings only) or "language" (use a different language instead).
    language: for choice "language": the code to use, such as "en" or "pt-PT"."""
    return _run_post(run_id, "answer", {"choice": choice, "language": language})


def cancel(run_id: str, project: Optional[int] = None, file: Optional[int] = None) -> dict:
    """Cancel a job or a whole batch, or only one project or one file of a batch (the rest of the
    batch carries on). A file's audio extraction (before its tracks are transcribed) stops at once.
    A track being transcribed (Label Track: a speaker) stops at its next stretch of audio, within a few
    seconds, also during the speech detection before its text; a model beside Whisper stops at once, since
    its worker process is ended (the next run starts it again; not in the Benchmark). Loading a Whisper model,
    Auto-detect's language check and word timing (at the end of each track) have no such steps, so a cancel during one lands when it ends. Every step takes longer
    while another program keeps the card busy. Nothing of a
    canceled job or file is written; its finished tracks stay cached, the interrupted one is not.
    While a batch is paused (or pausing), a project or file that is in progress is canceled at once,
    and the rest of the batch stays paused until resume.
    What was canceled in a batch can be run again with retry_batch.

    run_id: the job id or batch id.
    project: batch only: cancel just this project, by its number in get_batch.
    file: batch only: cancel just this file of the project, by its number in get_batch (project defaults to 1).
    Both are numbered from 1; a lower number is refused, and nothing is canceled."""
    if project is None and file is None:
        return _run_post(run_id, "cancel")
    return _api("POST", _batch_path(run_id, project, file) + "/cancel")


def pause(run_id: str) -> dict:
    """Pause a job or a batch. The track being transcribed finishes first (its transcription and
    word timing; Label Track: the speaker, Benchmark: the model), then the models leave the GPU, the
    clock stops and other runs can use the GPU until resume. get_progress / get_batch show "paused":
    "pausing" until that track ends, then "GPU released", and then the batch item that was in
    progress says "paused" until resume. A run that is still waiting for another run to finish
    pauses at once. Cancel doesn't wait for the track.

    run_id: the job id or batch id."""
    return _run_post(run_id, "pause")


def resume(run_id: str) -> dict:
    """Resume a paused job or batch: the model loads again and the run continues where it stopped.

    run_id: the job id or batch id."""
    return _run_post(run_id, "resume")


def retry_batch(batch_id: str, projects: Optional[list[int]] = None, file: Optional[int] = None) -> dict:
    """Run parts of a batch again, in the same batch: by default every failed or canceled project,
    and every failed or canceled file in the projects that finished (their done files are left
    alone). While the batch is still running they queue up behind it. Right after a cancel, until the
    track in progress has stopped, it is refused ("the batch is still stopping", or for one file of a canceled project
    "the project is still stopping"): try again in a moment. Files transcribed before come from the cache. Returns the batch's progress, as get_batch.

    projects: project numbers from get_batch to run again, finished ones included (default: everything failed or canceled).
    file: run only this finished file again, by its number in get_batch; give its one project in projects (default 1)."""
    if file is not None:
        if projects and len(projects) > 1:
            raise ActionError("file goes with one project: give a single number in projects")
        _api("POST", _batch_path(batch_id, projects[0] if projects else 1, file) + "/restart")
    else:
        _numbered_from_1("project", *projects or [])
        _api("POST", f"/api/batch/{batch_id}/retry", {"projects": [p - 1 for p in projects or []]})
    return get_batch(batch_id)


def get_transcript(source: str, full: bool = False, project: Optional[int] = None,
                   file: Optional[int] = None, frame_rate: float = FRAME_RATE,
                   timeline_start: Optional[str] = None, raw: bool = False) -> dict:
    """A finished transcript, from a job id, a batch id (with project or file) or a transcript file
    (a WhisperMerger .json, or an .srt, .txt or .csv; a .txt may also be a DaVinci Resolve
    transcript): lines numbered from 0 (the numbers edit_lines takes), with start and
    end (seconds), speaker, text and flags (overlap, backchannel, bleed_suspected, preferred, edited,
    no_timing, unsafe_cut_start, unsafe_cut_end). Only a job, a batch
    result or a .json has word-level timings; a TXT line without a timestamp starts at 0 with the
    flag no_timing. A line transcribed by this version also has safe_start and safe_end: its "safe
    cut" times, the start moved back and the end moved forward to the nearest silence in that
    speaker's own track (by at most 0.2 s, never past the middle of the gap to the same speaker's
    next or previous line, never into another speaker's line; lines flagged bleed_suspected and
    another track with the same name, such as "Host (track 2)" for "Host (track 3)", don't count), for cutting video without chopping a
    sound; equal to start and end where there's no such silence. start and end stay the tight word
    timing, for subtitles. A job, a batch result or a .json made by this version also has tracks:
    each track's speaker, language and model (the speech model that wrote its text, e.g.
    "speech:parakeet-ultra", or "whisper:large-v3" for a language the model in use doesn't cover); a
    track reused from a result cached before that version has model null, tracks is left out when no
    track has a model, and a track whose result has no language, or that a
    .json keeps without a name (see export), is not listed.
    Where a safe cut time still sits inside sound (no silence within reach,
    or a neighbouring line in the way), the line has the flag unsafe_cut_start or unsafe_cut_end:
    a cut at that end chops a sound. Lines edited by hand, added lines and older or imported
    transcripts have neither safe cut times nor these flags.
    language_warning is there when the language was chosen but a speaker clearly sounded like another
    one (see get_progress).

    full: the complete transcript including word-level timings.
    project: with a batch id: the project's number in get_batch.
    file: with a batch id: the file's number in get_batch, when the project wrote one transcript per file (project defaults to 1).
    frame_rate: frames per second of a DaVinci Resolve transcript's times (HH:MM:SS:FF), e.g. 23.976, 24, 25, 29.97, 30; other files ignore it.
    timeline_start: the timecode a DaVinci Resolve transcript's times count from, e.g. 01:00:00:00 (default: the start of the hour its first line is in); not later than the first line; other files ignore it. The result's timeline_start says which start was used.
    A Resolve entry without a speaker (a sound label such as "(Phone Ringing)") has the speaker CC.
    With "Remove filler words" on (set_remove_fillers), the lines come without the filler words of
    their language (see get_filler_words), the text tidied around them ("Um, we went" reads "We
    went"), and with full also without those words' timings; a line that started or ended with one
    starts or ends at its first or last remaining word, and its safe cut time on that side moves to
    the middle of the gap between that word and the removed one (at most 0.2 s from the word).
    Lines without word timings, and lines whose times were changed by hand, keep their times. A
    line that held only filler words stays, with empty text, so line numbers don't change. The
    stored transcript keeps every word.
    raw: the stored text, filler words included, whatever the setting."""
    merged, _ = _merged(source, project, file, frame_rate, timeline_start)
    if not raw:
        merged = _shown(merged)
    warning = {"language_warning": w} if (w := language_check.of_transcript(merged)) else {}
    if full:
        return {**merged, **warning}
    return {**warning, "speakers": sorted({s["speaker"] for s in merged["segments"]}),
            "lines": [{"line": i, "start": round(s["start"], 2), "end": round(s["end"], 2),
                       **{k: round(s[k], 2) for k in _SAFE_CUT if s.get(k) is not None},
                       "speaker": s["speaker"], "text": s["text"], "flags": s.get("flags", [])}
                      for i, s in enumerate(merged["segments"])],
            **({"tracks": tracks} if (tracks := _tracks(merged)) else {}),
            **({"timeline_start": merged["timeline_start"]} if "timeline_start" in merged else {})}


def _tracks(merged: dict) -> list[dict]:
    """Each track's speaker, language and the model that wrote its text, for get_transcript; [] for a
    transcript that records no model (older, or imported). An entry without a name is a speaker without
    lines (only_speaking), and isn't listed."""
    speaking = {s["speaker"] for s in merged["segments"]}
    langs = [x for x in merged.get("languages") or [] if isinstance(x, dict)
             and (str(x.get("speaker") or "").strip() or x.get("speaker") in speaking)]
    if not any(x.get("model") for x in langs):
        return []
    return [{"speaker": x.get("speaker"), "language": x.get("language"), "model": x.get("model")} for x in langs]


# A line's safe cut times (#40). A line whose start, end or speaker is changed by hand loses them and its
# unsafe cut flags (as in the page): they were measured against the old times and the old speaker's track.
_SAFE_CUT = ("safe_start", "safe_end")
_UNSAFE_CUT = ("unsafe_cut_start", "unsafe_cut_end")

# Top-level key edit_lines puts in the .json files it writes: such a file may be edited in place.
_EDITED_COPY = "edit_lines_copy"
NEW_LINE_SECONDS = 2.0  # how long an added line is, at most (as NEW_LINE_SECONDS in the page)
# The smallest gap that counts as room for an added line, which then fills it (as MIN_ROOM_SECONDS in
# the page). A shorter gap is no room.
MIN_ROOM_SECONDS = 0.25
# How long a line no_room "make-room" opens is, and the least it leaves a line it shortens: the
# default shortest subtitle (as MIN_LINE_SECONDS in the page).
MIN_LINE_SECONDS = 1.0
NO_ROOM = ("refuse", "make-room")


def _next_line(segs: list[dict], start: float) -> Optional[int]:
    """The number of the first line of any speaker to start at or after start (the first in the list
    on a tie), or None (as nextLine in the page). A line already under way at start doesn't count, as
    speakers overlap."""
    nxt = None
    for k, s in enumerate(segs):
        if s["start"] >= start and (nxt is None or s["start"] < segs[nxt]["start"]):
            nxt = k
    return nxt


def _recording_end(merged: dict) -> Optional[float]:
    """How long the recording is, when the transcript knows it (as recordingEnd in the page): the
    length of the files it was made from, which a job's or batch's transcript and a WhisperMerger
    .json carry. None for a transcript without them (an .srt, .txt or .csv)."""
    srcs = merged.get("sources") or []
    if srcs and all((s.get("duration") or 0) > 0 for s in srcs):
        return sum(s["duration"] for s in srcs)
    return None


def _limit(segs: list[dict], start: float, rec_end: Optional[float]) -> Optional[tuple[float, Optional[int]]]:
    """What a line added at start must end by (as addLimit in the page): the next line's start, or
    the recording's end (rec_end, None when unknown) where that comes first. The time, and the next
    line's number when it is the limit (None at the recording's end); None when there is neither."""
    k = _next_line(segs, start)
    if rec_end is not None and (k is None or rec_end <= segs[k]["start"]):
        return rec_end, None
    return None if k is None else (segs[k]["start"], k)


def _new_line_end(segs: list[dict], start: float, rec_end: Optional[float] = None) -> Optional[float]:
    """Where a line added at start ends (as newLineEnd in the page): NEW_LINE_SECONDS later, or
    sooner to end where the next line begins or the recording ends. None when there's no room: that
    comes less than MIN_ROOM_SECONDS after start."""
    lim = _limit(segs, start, rec_end)
    if lim is None or lim[0] - start >= NEW_LINE_SECONDS:
        return start + NEW_LINE_SECONDS
    return lim[0] if lim[0] - start >= MIN_ROOM_SECONDS else None


def _make_room(segs: list[dict], prev: Optional[dict], start: float,
               rec_end: Optional[float] = None) -> Optional[tuple[float, float, Optional[int]]]:
    """no_room "make-room" where there's no room after start (as makeRoom in the page): the line
    before (prev, the one the new line follows, or None) gives the end of its time and the next line
    the start of its, half each, so the new line gets MIN_LINE_SECONDS. Neither is left shorter than
    MIN_LINE_SECONDS; where one can't give its half, the other gives more. The recording's end gives
    nothing, so before it the line before gives it all. Returns the new line's start and end and the
    next line's number (None at the recording's end), or None when the two together can't give enough."""
    at, k = _limit(segs, start, rec_end)
    nxt = segs[k] if k is not None else None
    need = MIN_LINE_SECONDS - (at - start)
    half = need / 2
    spare = lambda s: max(0, s["end"] - s["start"] - MIN_LINE_SECONDS) if s else 0
    a, b = min(half, spare(prev)), min(half, spare(nxt))
    if a < half:
        b = min(need - a, spare(nxt))
    elif b < half:
        a = min(need - b, spare(prev))
    if a + b < need - 1e-9:
        return None
    return start - a, at + b, k


def _known_speaker(segs: list[dict], name: str) -> None:
    """Refuse a speaker name no line has."""
    names = sorted({s["speaker"] for s in segs})
    if name not in names:
        err = ActionError(f"no speaker {name!r} (speakers: {', '.join(names)})")
        err.logged = "no speaker by that name (names left out)"
        raise err


def _rename(merged: dict, old: str, new: str) -> int:
    """Rename a speaker on every line, and in the tracks and recorded languages, so each line keeps its
    filler word list (as renameSpeaker in the page). How many lines it changed."""
    mine = [s for s in merged["segments"] if s["speaker"] == old]
    for s in mine:
        s["speaker"] = new
    for src in merged.get("sources", []):
        for t in src.get("tracks", []):
            if t["speaker"] == old:
                t["speaker"] = new
    for x in merged.get("languages") or []:
        if isinstance(x, dict) and x.get("speaker") == old:
            x["speaker"] = new
    return len(mine)


def _joined_name(segs: list[dict], old: str, new: str, join: bool) -> str:
    """The name a rename of `old` to `new` gives. Where another speaker has that name already, the two
    become one for good: refused unless `join`, and then the name as that speaker's lines have it."""
    other = other_speaker(dict.fromkeys(s["speaker"] for s in segs), old, new)
    if other is None:
        return new
    if not join:
        a, b = (sum(s["speaker"] == who for s in segs) for who in (old, other))
        lines = lambda n: f"{n} line{'' if n == 1 else 's'}"
        err = ActionError(f"another speaker is already called {other!r}: renaming {old!r} to it would join the two for "
                          f"good, with no way to tell their lines apart again ({old!r} has {lines(a)}, {other!r} has "
                          f"{lines(b)}). Nothing was changed; to join them, add join_speakers (--join-speakers)")
        err.logged = (f"the rename would join two speakers ({lines(a)} and {lines(b)}; names left out) and "
                      "join_speakers wasn't given")
        raise err
    return other


_editing = threading.Lock()   # an edit reads the whole transcript and writes it back: one at a time


def _one_at_a_time(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        with _editing:
            return fn(*a, **k)
    return run


@_one_at_a_time
def edit_lines(source: str, rename_from: Optional[str] = None, rename_to: Optional[str] = None,
               join_speakers: bool = False, remove_speaker: Optional[str] = None,
               line: Optional[int] = None, text: Optional[str] = None, speaker: Optional[str] = None,
               start: Optional[float] = None, end: Optional[float] = None,
               delete: bool = False, add_after: Optional[int] = None, no_room: str = "refuse",
               out: Optional[str] = None, project: Optional[int] = None, file: Optional[int] = None,
               frame_rate: float = FRAME_RATE, timeline_start: Optional[str] = None, raw: bool = False) -> dict:
    """Edit a finished transcript of a job, of a batch (with project or file), or a transcript file
    (a WhisperMerger .json, or an .srt, .txt or .csv; a .txt may also be a DaVinci Resolve
    transcript). A job's or batch's transcript is edited in
    place: later reads and exports of it use the edits, the files a batch already wrote don't
    change. A transcript file is never written over: the edited copy goes to out, always a
    WhisperMerger .json (export turns it into SRT, TXT or CSV). A .json that edit_lines wrote can
    be edited again in place, with out left out. Give a rename, or a line with at least one
    change, or add_after, or a rename with one of the last two, or remove_speaker alone.
    Edits one MCP client sends at the same time are made one after the other, in any order: send those that
    add or delete lines (add_after, delete, remove_speaker) one at a time, since the lines after them get
    new numbers. Two programs (two commands, for example) editing one transcript at the same moment can
    still lose an edit.

    source: the job id, a batch id, or a transcript file.
    out: with a transcript file: the .json file to write the edited copy to (an existing file there is overwritten, as export does).
    Like every WhisperMerger .json, the copy names only speakers who have a line in it (see export). A speaker who
    loses their last line isn't named in it any more, so giving them a line again later doesn't bring back
    their track and language; the original file still has them.
    project: with a batch id: the project's number in get_batch.
    file: with a batch id: the file's number in get_batch (project defaults to 1).
    rename_from: a speaker name to rename on every line, to rename_to (also in the transcript's tracks
    and recorded languages, so the speaker keeps its filler word list).
    rename_to: the new name for rename_from. Refused when another speaker of the transcript already has that name (spaces around it and upper or lower case don't count), since the two would become one speaker for good; the refusal says how many lines each has. See join_speakers.
    join_speakers: go ahead with such a rename: both speakers' lines get the name as the other speaker's lines already have it, and can't be told apart again.
    remove_speaker: a speaker name whose lines are all removed, for good. The result's changed_lines is how many. When the speaker shared its name with other tracks of the file ("Host (track 2)" and "Host (track 3)", see transcribe) and only one of them is left, that one gets the plain name back ("Host") on its lines, tracks and recorded languages, and the result's renamed says so: {"from", "to"}. It keeps the number when another used track of that file has the plain name, or, in a transcript that records no files (an .srt, .txt or .csv), when any line has it.
    line: line number from get_transcript (counted from 0) to change with text / speaker / start / end, or delete.
    add_after: line number to add a new line after (-1: before the first line); the lines after it move down one.
    The new line starts where that line ends and lasts 2 seconds, less if the next line starts sooner
    or the recording ends sooner (at least 0.25 seconds: see no_room; the recording's length is known
    for a job's or batch's transcript and a WhisperMerger .json, not for an .srt, .txt or .csv); text, speaker (default: that line's speaker), start and end set
    it instead. Added after a line with no timing, it has none either. The result's added_line is its number.
    no_room: with add_after, when the next line starts less than 0.25 seconds after the new line would: "refuse" (the default) adds nothing and says so; "make-room" moves the end of the line before and the start of the next line apart (half each, neither left under 1 second) to open 1 second for the new line, and the result's moved_lines gives their numbers and new times.
    frame_rate: frames per second of a DaVinci Resolve transcript's times (as get_transcript).
    timeline_start: the timecode a DaVinci Resolve transcript's times count from (as get_transcript).
    A start and end that would put a line's end before its start are refused. A line with no timing loses
    the flag no_timing once its end comes after its start. Such a line starts at 0, so give its start as well as its end.
    A changed text is marked edited, so subtitle timing treats it like an edit made in the app.
    With "Remove filler words" on, text is the line as get_transcript shows it, without its filler
    words. The hidden ones stay stored where they were, next to the words you kept, so turning the
    setting off brings them back. get_transcript then shows your text tidied as every line is: a
    filler word you type is stored but hidden, a comma you type just before a hidden filler word may
    be hidden with it, and a word after a hidden filler word that began a sentence gets its capital.
    The text is matched against the list the line used before a rename in the same call.
    raw: text is the stored text, filler words included, saved exactly as given.
    A line whose speaker, start or end changes loses its safe_start and safe_end and its flags
    unsafe_cut_start and unsafe_cut_end, and an added line has none: export with safe_cut then
    writes that line at its own times. A line that make-room moves is treated the same way."""
    if no_room not in NO_ROOM:
        raise ActionError(f"no_room is one of {', '.join(NO_ROOM)}")
    src = _transcript_file(source)
    dest = where = None
    if src:
        merged, _ = _merged(source, frame_rate=frame_rate, timeline_start=timeline_start)
        merged.pop("timeline_start", None)   # the times in the copy are already counted from it
        mine = merged.get(_EDITED_COPY) is True
        if out is None and not mine:
            raise ActionError(f"{src.name} is a transcript file: add out, the .json file to write the edited copy to")
        dest = Path(out).expanduser() if out is not None else src
        if dest.suffix.lower() != ".json":
            raise ActionError("out must end in .json: the edited copy is a WhisperMerger .json, "
                              "and export turns it into SRT, TXT or CSV")
        if not mine and dest.exists() and dest.samefile(src):
            raise ActionError(f"that would write over {src.name}, the original; give out another file name")
    else:
        if out is not None:
            raise ActionError("out is only for a transcript file; a job's or batch's transcript is edited in place")
        merged, where = _result(source, project, file)
    segs = merged["segments"]
    changed = 0
    moved = []
    # The filler words hidden in the text the caller edited: the line's list as get_transcript showed
    # it, so before a rename in the same call moves the line to another speaker's list.
    shown_words = None
    if text is not None and not raw and line is not None and 0 <= line < len(segs) and modelstore.remove_fillers():
        shown_words = fillers.line_words(merged, segs[line], fillers.lists(modelstore.filler_words()),
                                         modelstore.my_languages())
    if rename_from is not None or rename_to is not None:
        if not (rename_from and rename_to):
            raise ActionError("a rename needs both rename_from and rename_to")
        _known_speaker(segs, rename_from)
        changed += _rename(merged, rename_from, _joined_name(segs, rename_from, rename_to, join_speakers))
    renamed = None
    if remove_speaker is not None:
        if delete or any(v is not None for v in (rename_from, line, text, speaker, start, end, add_after)):
            raise ActionError("remove_speaker goes alone: give the other changes in a call of their own")
        _known_speaker(segs, remove_speaker)
        changed = sum(s["speaker"] == remove_speaker for s in segs)
        segs[:] = [s for s in segs if s["speaker"] != remove_speaker]
        renamed = dropped_label(merged, remove_speaker)
        if renamed:
            _rename(merged, *renamed)
    if add_after is not None:
        if line is not None or delete:
            raise ActionError("give line (to change or delete a line) or add_after (to add one), not both")
        if not -1 <= add_after < len(segs):
            raise ActionError(f"no line {add_after}: add_after is a line number from 0 to {len(segs) - 1}, "
                              "or -1 to add before the first line")
        ref = segs[add_after] if add_after >= 0 else (segs[0] if segs else None)
        if start is None and end is None and "no_timing" in (ref or {}).get("flags", []):
            new = {"start": 0.0, "end": 0.0, "flags": ["no_timing"]}
        else:
            t0 = start if start is not None else (segs[add_after]["end"] if add_after >= 0 else 0.0)
            rec_end = _recording_end(merged)
            new = {"start": t0, "end": end if end is not None else _new_line_end(segs, t0, rec_end), "flags": []}
            if new["end"] is None:
                k = _limit(segs, t0, rec_end)[1]
                place = f"after line {add_after}" if add_after >= 0 else "before the first line"
                if no_room != "make-room":
                    what = (f"line {k} starts less than 0.25 seconds after it would start" if k is not None
                            else "the recording ends less than 0.25 seconds after it would start")
                    raise ActionError(f"no room for a new line {place}: {what} ({t0:g} s); to add one anyway, set "
                                      "no_room to make-room (--no-room make-room) and the lines around it are moved apart")
                prev = segs[add_after] if add_after >= 0 and start is None else None
                room = _make_room(segs, prev, t0, rec_end)
                if room is None:
                    raise ActionError(f"no room for a new line {place}, even with no_room make-room: " + (
                        "the lines around it are too short to open 1 second between them (each keeps at least 1 second)"
                        if k is not None else "the line before it is too short to open 1 second before the end of "
                        "the recording (it keeps at least 1 second)"))
                new["start"], new["end"], k = room
                for n, s, side, t in ((add_after, prev, "end", new["start"]),
                                      (k, segs[k] if k is not None else None, "start", new["end"])):
                    if s is not None and s[side] != t:
                        s[side] = t
                        for key in _SAFE_CUT:   # as a time changed by hand (line below)
                            s.pop(key, None)
                        s["flags"] = [f for f in s.get("flags", []) if f not in _UNSAFE_CUT]
                        moved.append((n, s))
            if new["end"] <= new["start"]:
                raise ActionError(f"the new line's end ({new['end']}) must come after its start ({new['start']})")
        speaker = speaker if speaker is not None else (ref["speaker"] if ref else "Speaker")
        segs.insert(add_after + 1, {"speaker": speaker, "start": new["start"], "end": new["end"],
                                    "text": text or "", "words": [], "flags": new["flags"]})
        changed += 1
    if line is not None:
        if not 0 <= line < len(segs):
            raise ActionError(f"no line {line}: lines are numbered 0 to {len(segs) - 1}")
        if not delete and all(v is None for v in (text, speaker, start, end)):
            raise ActionError(f"line {line}: say what to change (text, speaker, start, end) or delete")
        if delete:
            segs.pop(line)
        else:
            s = segs[line]
            if shown_words is not None:
                text = fillers.restore(s["text"], text, shown_words)
            if text is not None and text != s["text"]:
                s["text"] = text
                if "edited" not in s.setdefault("flags", []):
                    s["flags"].append("edited")
            was = (s["speaker"], s["start"], s["end"])
            if speaker is not None:
                s["speaker"] = speaker
            if start is not None:
                s["start"] = start
            if end is not None:
                s["end"] = end
            if (s["start"], s["end"]) != was[1:] and s["end"] < s["start"]:
                raise ActionError(f"line {line} would end ({s['end']:g} s) before it starts ({s['start']:g} s): "
                                  "give a start and an end that fit together")
            if (start is not None or end is not None) and s["end"] > s["start"]:   # timed now (as timed in the page)
                s["flags"] = [f for f in s.get("flags", []) if f != "no_timing"]
            if (s["speaker"], s["start"], s["end"]) != was:
                for k in _SAFE_CUT:
                    s.pop(k, None)
                s["flags"] = [f for f in s.get("flags", []) if f not in _UNSAFE_CUT]
        changed += 1
    if not changed:
        raise ActionError("nothing to change: give rename_from + rename_to, or line with text/speaker/start/end/delete, "
                          "or add_after, or remove_speaker")
    result = {"changed_lines": changed, "lines": len(segs)}
    if renamed:
        result["renamed"] = {"from": renamed[0], "to": renamed[1]}
    if add_after is not None:
        result["added_line"] = add_after + 1
    if moved:   # numbered as get_transcript now numbers them: those after the new line moved down one
        result["moved_lines"] = [{"line": n + (n > add_after), "start": round(s["start"], 3), "end": round(s["end"], 3)}
                                 for n, s in moved]
    if dest is None:
        _api("PUT", where, merged)
        return result
    merged[_EDITED_COPY] = True
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest = dest.resolve()
    part = dest.with_name(f"{dest.name}.{os.getpid()}.part")     # a save that fails leaves dest as it was
    try:
        part.write_text(json.dumps(only_speaking(merged), ensure_ascii=False, indent=2), "utf-8")
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return {**result, "file": str(dest)}


def _safe_cut_note(merged: dict, safe_cut: bool, raw: bool) -> dict:
    """{"note": how many of the lines export writes have no safe cut times}, or {} when all have them or
    safe_cut is off."""
    if not safe_cut:
        return {}
    written = merged["segments"] if raw else _shown(merged, drop_empty=True)["segments"]
    without = sum(1 for s in written if any(s.get(k) is None for k in _SAFE_CUT))
    return {"note": (f"{without} of {len(written)} lines have no safe cut times (changed by hand, added, or from a "
                     "transcript made without them) and are written at their own times")} if without else {}


def export(source: str, out: Optional[str] = None, formats: list[str] = ["srt"], filename: Optional[str] = None,
           max_chars: int = 42, max_lines: int = 2, pad: float = 0.0, subtitle_limits: bool = True,
           show_speakers: bool = True, name_on_change: bool = False, txt_timestamps: bool = True,
           min_duration: float = 1.0, edited_timing: str = "align", safe_cut: bool = False,
           project: Optional[int] = None, file: Optional[int] = None, frame_rate: float = FRAME_RATE,
           timeline_start: Optional[str] = None, raw: bool = False, preview: bool = False,
           leave_out_speakers: Optional[list[str]] = None) -> dict:
    """Write a transcript (a job id, a batch id with project or file, or a transcript file: a
    WhisperMerger .json, or an .srt, .txt or .csv; a .txt may also be a DaVinci Resolve
    transcript) to files in WhisperMerger's formats. Other files of the same name in the folder are
    written over; the file it is reading never is.

    out: folder to write to (default: the transcript file's folder, or the current folder for a job or batch).
    project: with a batch id: the project's number in get_batch.
    file: with a batch id: the file's number in get_batch (project defaults to 1).
    frame_rate: frames per second of a DaVinci Resolve transcript's times (as get_transcript).
    timeline_start: the timecode a DaVinci Resolve transcript's times count from (as get_transcript).

    formats: srt, txt, csv, json. max_chars / max_lines: SRT subtitle limits (subtitle_limits turns
    them on or off; 0 counts as 1). pad: seconds added to each line's start and end, 0 or more. name_on_change: in SRT, name
    the speaker only when it changes from the subtitle before. SRT subtitles are in the order of their own
    start times, so another speaker's can come between two subtitles of one long line.
    txt_timestamps: start each TXT line with its start and end time (off, and show_speakers off: text alone).
    A TXT without timestamps opens in Edit Transcript as lines with no timing; keep a JSON to edit later.
    min_duration: shortest time an SRT subtitle stays on screen, in seconds (part of the subtitle limits).
    edited_timing: SRT timing for a line whose text was edited: "align" (keep word timing for unchanged words), "even" (spread the text evenly over the line) or "whole" (one subtitle per line).
    safe_cut: write each line's safe cut times (safe_start and safe_end, see get_transcript) in place of its start and end, in every format, for cutting video; off (the default) writes the tight times, for subtitles. pad is added on top, and the SRT min_duration still applies. Lines without safe cut times keep their own; the result's "note" then says how many.
    With "Remove filler words" on, every format is written without the filler words (as get_transcript
    shows the lines), JSON's word timings included, and a line that held only filler words is left out.
    raw: write the stored text, filler words included, whatever the setting.
    preview: write nothing; return, for each format, a few lines of the file as it would be written with these settings ("sample") and where they are from ("from": time and line numbers in the file; for SRT subtitle numbers, and the sample has every subtitle from the first to the last of those lines). With two or more speakers, the lines are the first stretch where the speaker changes, twice if any stretch has that. A JSON sample stops after 60 lines of text. With safe_cut, the same "note" as when writing.
    leave_out_speakers: names of speakers whose lines are left out of this export, in every format and in preview; the transcript keeps them (edit_lines remove_speaker removes them for good). Write each name as get_transcript shows it. A name no line has is refused, and so is leaving out every speaker.
    A JSON names only speakers who have a line in it: the track of any other (left out here, removed, or
    silent) stays in "sources", and its language in "languages", with an empty name
    (only spaces when a speaker without a name has lines). File names in "sources" stay as they are."""
    merged, name = _merged(source, project, file, frame_rate, timeline_start)
    if leave_out_speakers:      # only their lines go, as in the page (exportState)
        for who in leave_out_speakers:
            _known_speaker(merged["segments"], who)
        merged = {**merged, "segments": [s for s in merged["segments"] if s["speaker"] not in leave_out_speakers]}
        if not merged["segments"]:
            raise ActionError("every speaker is left out, so there is nothing to export")
    opts = _export_options(max_chars, max_lines, pad, subtitle_limits, show_speakers, name_on_change,
                           txt_timestamps, min_duration, edited_timing, safe_cut)
    if preview:
        _known_formats(formats)
        shown = _api("POST", "/api/export-preview", {"merged": merged, "options": opts, "formats": formats,
                                                     **({"raw": True} if raw else {})})
        return {**shown, **_safe_cut_note(merged, safe_cut, raw)}
    # The name and folder as the file is written: Windows drops a space or dot at the end of the folder, and
    # the server the spaces around the name ("talk " is talk.srt).
    src, name = Path(source).expanduser(), (filename or name).strip()
    if out is None:
        out = str(src.parent) if src.is_file() else os.getcwd()
    for dest in (Path(out).expanduser().resolve() / f"{name}.{f}" for f in formats):
        if src.is_file() and dest.exists() and dest.samefile(src):
            raise ActionError(f"that would write over {src.name}, the transcript being read; "
                              "give another out folder or filename")
    return {"files": _write(merged, out, name, formats, opts, raw), **_safe_cut_note(merged, safe_cut, raw)}


def run_batch(paths: list[str], out: Optional[str] = None, per_file: bool = True,
              formats: list[str] = ["srt", "txt", "csv", "json"], language: Optional[str] = None,
              name: str = "Batch", wait: bool = False, names: Optional[list[str]] = None,
              tracks: Optional[list[int]] = None, projects: Optional[list[dict]] = None,
              bleed_from: Optional[list[str]] = None,
              max_chars: int = 42, max_lines: int = 2, pad: float = 0.0, subtitle_limits: bool = True,
              show_speakers: bool = True, name_on_change: bool = False, txt_timestamps: bool = True,
              min_duration: float = 1.0, edited_timing: str = "align", safe_cut: bool = False,
              detect_conflicts: bool = True, backchannel_render: str = "parenthetical",
              backchannel_max_words: int = 4, overlap_min_seconds: float = 2.0,
              bleed_window_seconds: float = 2.0, bleed_similarity: float = 0.7,
              bleed_prefer_ratio: float = 1.5, word_timing: bool = True) -> dict:
    """Transcribe many files (or whole folders) in the background, writing transcripts as each finishes.

    paths: files or folders, which make one project called `name`; none when `projects` lists everything.
    out: folder for the transcripts, made if it isn't there (default: next to each source file). One that can't be made or written in is refused before anything starts. With "Remove filler words" on, they leave out the filler words, as export does; export a result with raw for every word.
    per_file: one transcript per file; off joins everything into one transcript.
    names: speaker name for each audio track, in track order, used for every file (an empty name keeps the default). As in transcribe, two or more used tracks of one file with the same name get their track number on it in the transcript ("Host (track 2)").
    tracks: which tracks to use, numbered from 1 (default: all). A file with none of them fails; with per_file off it is left out of the joined transcript, as in transcribe.
    bleed_from: which track picks up another track's voice (bleed), as TRACK:SOURCE (e.g. 2:1), for every file, as in transcribe; a file without one of those tracks is refused, so put files with another layout in a project of their own.
    projects: more projects for the same run. Each is an object with "paths" and, where it differs from what is given here, "name" (default "Project 2", ...), "names", "tracks", "bleed_from", "per_file", "formats" or any of the options below. On the command line: JSON text, or the path of a .json file holding the list.
    max_chars, max_lines, pad, subtitle_limits, show_speakers, name_on_change, txt_timestamps,
    min_duration, edited_timing, safe_cut: how the files are written, as in export.
    detect_conflicts, backchannel_render, backchannel_max_words, overlap_min_seconds,
    bleed_window_seconds, bleed_similarity, bleed_prefer_ratio: how the tracks are merged, as in transcribe.
    word_timing: time every word (the default). Off takes roughly half the time per file and needs no per-language word-timing model; the words are the same, but there are no word-level times and the lines are longer, so line times are coarser and SRT splits inside a line are estimated (see transcribe). A file's message then ends with "(no word timing)".
    Returns the batch id (and "card_note", as in transcribe, "left_out", the files left out of joined transcripts, and "unreadable",
    the files of a folder that couldn't be read and were left out, when there are any);
    use get_batch to follow it. With no language given, the batch can stop to
    ask before a big word-timing download (see answer); waiting then ends early with the question.
    Waiting never starts another server: if this one is stopped meanwhile, it ends with an error that says so."""
    given = dict(locals())                     # every setting by name; a project's own values go over these
    own = set(given) - {"out", "language", "wait", "projects"}
    batch, files, left_out, unreadable = [], 0, [], []
    for n, spec in enumerate(([{"paths": paths, "name": name}] if paths else []) + (projects or []), 1):
        if not isinstance(spec, dict) or not spec.get("paths") or set(spec) - own:
            raise ActionError(f'project {n}: give an object with "paths" and any of {", ".join(sorted(own - {"paths"}))}')
        p = {**given, "name": f"Project {n}", **spec}
        if p["formats"] is not None:             # null in a project: every format
            _known_formats(p["formats"])
        items = _with_audio(_register(p["paths"]), unreadable)
        sources = [_selection(it, p["names"], p["tracks"], k, _bleed_pairs(p["bleed_from"])) for k, it in enumerate(items)]
        skipped = [] if p["per_file"] else _left_out(items, sources)
        left_out += skipped
        files += len(items) - len(skipped)
        batch.append({"name": p["name"], "per_file": p["per_file"], "formats": p["formats"],
                      "sources": sources,
                      "export": _export_options(**{k: p[k] for k in _EXPORT_KEYS}),
                      "options": _merge_options(p), "word_timing": p["word_timing"]})
    if not batch:
        raise ActionError("nothing to run: give paths, or projects")
    body = {"projects": batch, "language": language,
            "output_mode": "folder" if out else "source",
            "output_folder": str(Path(out).expanduser().resolve()) if out else None}
    started = _start("/api/batch", body, timeout=120)
    batch_id = started["batch_id"]
    skipped = {**_card_note(started), **({"left_out": left_out} if left_out else {}), **({"unreadable": unreadable} if unreadable else {})}
    if not wait:
        return {"batch_id": batch_id, "files": files, **skipped}
    if skipped.get("card_note"):
        _say(f"note: {skipped['card_note']}")
    last, said = None, []
    with _following():
        while True:
            b = {**get_batch(batch_id), **skipped}
            _say_warning(b, said)
            msg = f"{b['percent']}% · {b['done']}/{b['files']} files"
            if msg != last:
                _say(msg)
                last = msg
            if b["status"] in ("done", "canceled") or b.get("question"):
                return b
            time.sleep(2)


def get_batch(batch_id: str) -> dict:
    """Progress of a batch: overall percent, and each file's status, message and where its transcript
    went. Each item carries its project number and, in a one-transcript-per-file project, its file
    number: the numbers cancel, retry_batch, get_transcript, edit_lines and export take. "files",
    "done", "failed" and "canceled" count source files, as run_batch does: a project joined into one
    transcript is one item that counts as every file in it, except those left out because none of their
    tracks was chosen (its message says how many once it is done). "failed" plus "canceled" is what a plain
    retry_batch runs again. A canceled item that had finished some of its tracks says how
    many, e.g. "canceled · 1 of 2 tracks transcribed, kept for a retry": nothing of it is written,
    but retry_batch reuses them. A one-transcript-per-file project is "canceled" when all its files
    were, "error" when none is done and at least one failed (nothing of it was written), and "done"
    otherwise, with its failed and canceled files counted in "failed" and "canceled". A finished
    batch is "canceled" when it was canceled or every project in it was, otherwise "done", even when
    projects failed: count those in "failed". When the result has "question", the batch has stopped
    to ask about the file named in it and stays put until you call answer. An item with "canceling"
    was canceled and hasn't stopped yet: the track in progress stops at its next chunk, or at the end
    of its word timing, and an audio extraction at once (an item not started yet reads "canceled" at once).
    "gpu_warning" and "gpu_released_at_end" are the batch's, as in get_progress; the models are unloaded
    when the whole batch ends, never between its files. While the batch or an item runs, its
    "step_end_percent" is where the step under way ends, as in get_progress. An item has
    "language_warning" when it clearly sounds like another language than the one chosen, as in
    get_progress."""
    b = _api("GET", f"/api/batch/{batch_id}")
    files, total, done, failed, canceled = [], 0, 0, 0, 0
    for n, p in enumerate(b["projects"], 1):
        rows = [{"project": n, "file": m, **f} for m, f in enumerate(p.get("files") or [], 1)] or [{"project": n, **p}]
        files += [{**{k: f[k] for k in ("project", "file") if k in f},
                   "name": f["name"], "status": f["status"], "percent": round(f["progress"] * 100),
                   **_step_end(f), "message": f["message"], "output_dir": f.get("output_dir"), "error": f.get("error"),
                   **({"canceling": True} if f.get("canceling") else {}),
                   **({"language_warning": f["language_warning"]} if f.get("language_warning") else {})}
                  for f in rows]
        each = 1 if p.get("files") else p["sources"]      # source files behind each of its rows
        total += each * len(rows)
        done += each * sum(f["status"] == "done" for f in rows)
        failed += each * sum(f["status"] == "error" for f in rows)
        canceled += each * sum(f["status"] == "canceled" for f in rows)
    out = {"batch_id": batch_id, "status": b["status"], "percent": round(b["progress"] * 100),
           **_step_end(b), "files": total,
           "done": done, "failed": failed, "canceled": canceled, "items": files, **_card(b)}
    if b["paused"]:
        out["paused"] = _paused(b, "the track being transcribed")
    if b.get("question"):
        out.update(_asked(batch_id, b["question"]), status=b["status"])
    return out


def list_models(kind: str = "speech", installed_only: bool = False) -> dict:
    """Models: which are downloaded, which speech model runs (active), and download progress.
    Also the settings: "my_languages" ("Languages I use", see set_my_languages; empty = not set),
    "auto_portuguese" (see set_auto_portuguese), "pt_model" (see set_pt_model), "pt_punctuation" (see set_pt_punctuation) and
    "working_folder" (see set_working_folder) and "working_folder_problem": null, or why the saved
    working folder can't be used (a drive that isn't there now) and that the default is in use until it can,
    or why the default, when it is needed, can't be made or written in: runs, the page's previews and
    model downloads then fail with that reason, until it can be.
    "disk_free_mb" is the free space on the drive models download to. A model with "partial" has
    a stopped download on disk: download_model resumes it, remove_model deletes it.
    A model's "download" is the progress of a download queued or running, else null. "download_error" is
    why its last download failed, else null; it goes when a new download of the model starts or the
    model is installed or removed, and when the server restarts.
    A Whisper model too big for this graphics card has a "card_note", a hint that names what fits instead; the
    model still runs, but slowly. It goes by the card's whole memory and the model's file size: under 7 GB for
    the models of about 3 GB, under 5 GB for those of about 1.5 GB. No model has one on a bigger card, or
    when the card's size can't be read.
    Speech models are the Whisper models ("whisper:large-v3") and the models beside Whisper, run
    by another engine ("speech:parakeet-ultra"). Each speech model also has "engine"
    ("faster-whisper", "transcribe.cpp" or "phonon"), "languages" (the language codes it is offered
    for; null for a Whisper model: every language Whisper knows, or English only), "english_only",
    "needs_language" (it must be told the language) and "credit" (maker, licence and changes; null
    for Whisper). Any downloaded speech model can be put in use with use_model, except the two CAMÕES
    models, which only write European Portuguese (pt-PT), when set_pt_model chooses CAMÕES.

    kind: "speech" (speech-to-text, default), "word-timing" (one per language, for word-level
    timing; about 40, mostly not downloaded) or "all".
    installed_only: only models already on disk."""
    want = {"speech": ("whisper", "speech"), "word-timing": ("align",), "all": None}
    if kind not in want:
        raise ActionError('kind is "speech", "word-timing" or "all"')
    d = _api("GET", "/api/models", timeout=120)
    group = [m for m in d["models"] if want[kind] is None or m["kind"] in want[kind]]
    models = [m for m in group if m["installed"] or not installed_only]
    return {"active": d["active"], "my_languages": d["my_languages"],
            "auto_portuguese": d["auto_portuguese"], "pt_model": d["pt_model"], "pt_punctuation": d["pt_punctuation"],
            "working_folder": d["working_folder"], "working_folder_problem": d["working_folder_problem"],
            "disk_free_mb": round(d["disk_free"] / 1e6),
            "downloaded": f"{sum(m['installed'] for m in group)} of {len(group)}",
            "models": [{"id": m["id"], "name": m["name"], "size_mb": m["size_mb"], "installed": m["installed"],
                        "partial": m["partial"], **_card_note(m),
                        "download": (m["download"] or {}).get("text") if (m["download"] or {}).get("active") else None,
                        "download_error": _download_error(m),
                        **_speech_fields(m)}
                       for m in models]}


def _download_error(m: dict) -> Optional[str]:
    """Why a model's last download failed, while the Models page shows it; on one line, as each model is in the CLI."""
    d = m["download"] or {}
    return " ".join(d["error"].split()) if d.get("status") == "error" and not m["installed"] else None


def _speech_fields(m: dict) -> dict:
    """What list_models adds for a speech model (none for a word-timing model)."""
    info = m["info"]
    if m["kind"] == "speech":
        return {"engine": info["engine"], "languages": info["languages"], "english_only": info["english_only"],
                "needs_language": info["needs_language"], "credit": info["credit"]}
    if m["kind"] == "whisper":
        return {"engine": "faster-whisper", "languages": None, "english_only": info["languages"] == "English only",
                "needs_language": False, "credit": None}
    return {}


def download_model(model_id: str) -> dict:
    """Start downloading a model by id (from list_models, e.g. "whisper:medium", "speech:canary-1b-v2"
    or "align:nl"). Several queue up. This answers at once: list_models shows the progress ("download"),
    and why it failed if it did ("download_error"); for an align: model, with kind "word-timing" or "all"."""
    return _api("POST", f"/api/models/{urllib.parse.quote(model_id, safe='')}/download")


def use_model(model_id: str) -> dict:
    """Make a downloaded speech model the one every run uses: a Whisper model (e.g. "whisper:large-v3")
    or a model beside Whisper (e.g. "speech:parakeet-ultra"). With a model beside Whisper in use,
    Auto-detect checks each track's language with Whisper large-v3 (downloaded on first need, about
    3 GB): it loads for the check (about 14 s) and is unloaded before that model starts; a track
    with a language given skips the check. A track in a language that model doesn't cover is
    written by large-v3; European Portuguese (pt-PT) always uses the Portugal model (set_pt_model). get_progress names the model writing each track, and get_transcript lists
    each track's model. A model beside Whisper runs in a worker process that stays loaded after a
    run, as a Whisper model does (status shows models_on_gpu.speech true while idle), until
    release_gpu, pause, use_model, a track written by a Whisper model (large-v3, CAMÕES) or an
    Auto-detect track's check ends it.
    The two CAMÕES models can't be put in use: set_pt_model chooses CAMÕES for pt-PT."""
    return _api("POST", f"/api/models/{urllib.parse.quote(model_id, safe='')}/use")


def cancel_download(model_id: str) -> dict:
    """Stop a model download that is queued or running (e.g. "speech:phonon-2.5"). What was
    downloaded stays on disk, so download_model carries on from there; remove_model deletes it."""
    return _api("POST", f"/api/models/{urllib.parse.quote(model_id, safe='')}/cancel")


def remove_model(model_id: str) -> dict:
    """DESTRUCTIVE: delete a model's files from disk, a partial download included (e.g.
    "whisper:medium" or "speech:qwen3-asr-0.6b"). Refused for the speech model in use (choose
    another with use_model first), for a model that is downloading (cancel_download first) and for
    any speech model while a Benchmark waits, runs or is paused (cancel it or let it finish)."""
    return _api("DELETE", f"/api/models/{urllib.parse.quote(model_id, safe='')}")


def _bench_recording(path: str, text: Optional[str], text_file: Optional[str], language: Optional[str],
                     track: int) -> dict:
    """A recording for the Benchmark as the server takes it (track numbered from 0 there)."""
    if text is not None and text_file is not None:
        raise ActionError("give text or text_file, not both")
    if text_file is not None:
        try:
            text = Path(text_file).expanduser().read_text("utf-8-sig")
        except (OSError, UnicodeDecodeError) as e:
            raise ActionError(f"couldn't read text_file {text_file}: {e}") from None
    if track < 1:
        raise ActionError("track is numbered from 1")
    return {"path": str(Path(path).expanduser().resolve()), "track": track - 1, "language": language,
            "text": text or ""}


def _numbered(answer: dict) -> dict:
    """The server's answer about the remembered recording, its track numbered from 1 as everywhere here."""
    if answer.get("recording"):
        answer["recording"]["track"] += 1
    return answer


def run_benchmark(wait: bool = False, recording: Optional[str] = None, text: Optional[str] = None,
                  text_file: Optional[str] = None, language: Optional[str] = None, track: int = 1) -> dict:
    """Time every downloaded speech model on this machine, Whisper models and the models beside
    Whisper: each loads from unloaded and transcribes the built-in English test (the recording that ships with the app, or else a sentence spoken by a
    Windows voice; a European Portuguese sentence too, when a model and a voice for it are
    installed) and, when there is one, a recording of your own. It uses the GPU, so it waits for a
    running transcription first. Whisper models run first, then the models beside Whisper in the
    Models list's order; when the recording has no language, the Whisper model that detects it goes
    first. A model the graphics card has no room for is not timed (get_benchmark's "skipped" and
    "notes" say so) and the run goes on; any other error stops it. Every run that timed a model is
    kept in the history (list_benchmarks).

    wait: wait until it's done and return the results (get_benchmark's answer: per test and model,
    device, load_s, gpu_mb, transcribe_s, speed_x, wer and heard). A run that is canceled or fails meanwhile
    is an error (exit code 1 on the command line) that gives its job id: get_benchmark then has
    the models timed before it stopped. Waiting never starts another server: if this one is stopped meanwhile, it ends with an error that says so.
    recording: the path of a recording of your own to test as well, this run only (set_benchmark_recording remembers one for every run). Without it, the remembered one is tested, if any; one that is no longer there is left out and the results' notes say so.
    text: exactly what is said in the recording.
    text_file: a UTF-8 text file holding exactly what is said in it, instead of text.
    language: the recording's language code, such as en or pt-PT (default: detect it, once per run, with a Whisper model that is neither English-only nor made for one language, such as CAMÕES; when that model doesn't fit on the graphics card, the next such model does it, and when none fits, the recording is left out and `notes` says so; without such a model downloaded, it counts as English). English-only models, and models beside Whisper that don't list the language, are left out for another language.
    track: which of the recording's audio tracks to use, numbered from 1.
    Returns {job_id} at once otherwise; follow it with get_progress, then read get_benchmark."""
    if recording is None and (text is not None or text_file is not None or language is not None or track != 1):
        raise ActionError("text, text_file, language and track go with recording")
    body = {"recording": _bench_recording(recording, text, text_file, language, track)} if recording else None
    job_id = _start("/api/benchmark", body)["job_id"]
    if not wait:
        return {"job_id": job_id}
    with _following():
        try:
            _wait_job(job_id)
        except ActionError as e:
            if not str(e).startswith(("job canceled", "job error")):
                raise
            raise ActionError(f"{e}; the models timed before that: get_benchmark {job_id}") from None
        return get_benchmark(job_id)


def get_benchmark(job_id: str) -> dict:
    """Results of a Benchmark run: one started with run_benchmark, or one in the history by its id
    (list_benchmarks), also after a restart. Complete once "status" is done; when it is "canceled"
    or "error" (failed), the models timed before the run stopped. For each test and model: model
    (a Whisper model's short name, such as large-v3, or a model beside Whisper as speech:<key>, such
    as speech:parakeet-ultra), device ("gpu", or "processor" for a model that runs on the processor,
    Phonon-2.5; rows kept before 2026-12-06 have none and ran on the GPU), load_s
    (seconds to read the model's weights onto the GPU, or into the processor's memory for Phonon-2.5, and set up its voice detection; a model the server hasn't loaded since it
    started is first set up untimed, so runs in the history from before 2026-12-03 may show longer
    loads, which included that set-up; a model beside Whisper runs in a worker process of its own,
    whose start, about half a second, is left out: its load_s is the model loaded into the running
    worker plus the voice detection set up, and it then gets an untimed warm-up on the first 30 s of
    its first test, because the graphics engine it uses prepares its programs on a model's first
    call; Phonon-2.5, on the processor, gets the same untimed call), gpu_mb (graphics memory the model used, in MB of 1,000,000
    bytes: how far the graphics memory of the process that runs the model (the server for a Whisper
    model, the worker process for a model beside Whisper) rose above its level just before the model loaded, at its peak while it loaded and ran all its tests, so a
    model's rows share one figure; read from Windows' "GPU Process Memory" counter, so other programs'
    memory never counts; runs kept before this change, on 2026-12-05, read the whole card's used memory
    instead, which counted other programs once the card was nearly full, so their figures are not
    directly comparable; null for runs kept before 2026-12-05, for a model on the processor, and when the memory can't be
    read: no CUDA card for a Whisper model, or Windows' counter can't be read), transcribe_s (the voice detection included), speed_x (times faster than real time), wer (word
    error rate: the words substituted, left out or added, divided by the words said; 0 is perfect,
    and it can go above 1) and heard (the text it wrote). Capitals and punctuation never count as
    errors; in English, numbers written as words or digits, contractions ("won't", "will not"),
    titles ("Mr", "mister"), accents and the fillers "um", "uh" and "hmm" don't either, but British
    and American spellings do. "tests" says what each test was (its text, language, and source:
    "recording" or "voice" for the built-in test, "own" for your recording, with its file, path and
    track, whether the language was detected and how sure, and the models left out). "expected" is
    what was said in each, "notes" anything to know (a recording that was left out, a model not timed), "skipped" the
    models the graphics card had no room for, which the run went on without (each {model, error},
    the error being the message, such as "needs about X GB free on the graphics card, Y GB is free";
    runs kept before 2026-12-06 list none), "date" when the
    run started and "elapsed_s" how long it took. Within each test the fewest word errors come
    first, and among equal ones the fastest."""
    return _api("GET", f"/api/benchmark/{job_id}")


def list_benchmarks() -> dict:
    """The Benchmark history, newest first: every run that timed at least one model, kept across
    restarts. For each: id (for get_benchmark and remove_benchmark), date, status (done, canceled
    or error), elapsed_s, tests (their names), recording (file and path of your own recording, or
    null), models (how many were timed), best (the model with the fewest word errors, on your
    recording when there was one; the fastest of them when several tie) and tied (how many models
    have best's word error rate on that test, 1 when no other model does). "unreadable" lists the ids of history files that can't be read
    (damaged, or from a newer version of the app); remove_benchmark removes them too."""
    return _api("GET", "/api/benchmarks")


def remove_benchmark(run_id: str) -> dict:
    """DESTRUCTIVE: remove a run from the Benchmark history (by its id from list_benchmarks).
    Refused while the run is still going."""
    return _api("DELETE", f"/api/benchmark/{urllib.parse.quote(run_id, safe='')}")


def set_benchmark_recording(path: str, text: Optional[str] = None, text_file: Optional[str] = None,
                            language: Optional[str] = None, track: int = 1) -> dict:
    """Remember a recording of your own for the Benchmark, across restarts: every run then also
    times and scores each downloaded model on it. This replaces the one remembered before. Use a
    recording of clear speech whose exact words you have.

    path: the recording (any audio or video file; it is read in place).
    text: exactly what is said in it.
    text_file: a UTF-8 text file holding exactly what is said in it, instead of text.
    language: its language code, such as en or pt-PT (default: detect it, once per run).
    track: which of its audio tracks to use, numbered from 1.
    Returns the remembered recording, as get_benchmark_recording does."""
    if text is None and text_file is None:
        raise ActionError("give the text of what is said in it: text or text_file")
    return _numbered(_api("PUT", "/api/benchmark/recording", _bench_recording(path, text, text_file, language, track)))


def get_benchmark_recording() -> dict:
    """The recording the Benchmark remembers (set_benchmark_recording), or {"recording": null}: its
    path, file, track (numbered from 1), language (null: detect it), text, found (false when the
    file is no longer there), duration (seconds) and tracks (how many audio tracks it has)."""
    return _numbered(_api("GET", "/api/benchmark/recording"))


def clear_benchmark_recording() -> dict:
    """Forget the Benchmark's remembered recording and its text: runs go back to the built-in test only."""
    return _api("DELETE", "/api/benchmark/recording")


def set_my_languages(languages: list[str] = []) -> dict:
    """Set "Languages I use": the languages your recordings are in (list_models shows the current
    list). Auto-detect accepts a guess among them; a guess outside them must be at least 60% sure,
    and a word-timing download over 1.5 GB for a language outside them makes the run stop and ask.

    languages: language codes such as en,pt; this replaces the whole list, and leaving it out empties it (no restriction)."""
    return _api("POST", "/api/settings/my-languages", {"value": languages})


def set_auto_portuguese(variant: Optional[str] = None) -> dict:
    """Set what Auto-detect treats detected Portuguese as (list_models shows the current choice).

    variant: "pt-PT" (Portugal) or "pt-BR" (Brazil); leaving it out goes back to plain Portuguese with no variant."""
    if variant not in (None, "pt-PT", "pt-BR"):
        raise ActionError('variant is "pt-PT" or "pt-BR" (leave it out for none)')
    return _api("POST", "/api/settings/auto-portuguese", {"value": variant})


def set_pt_model(model: str = "large-v3") -> dict:
    """Choose the Portugal model, the model that writes European Portuguese (pt-PT), whatever model
    is in use (list_models shows it as pt_model). It applies to pt-PT chosen as the language and to
    Portuguese that Auto-detect treats as Portugal's (set_auto_portuguese).

    model: "large-v3" (the default): Whisper large-v3, which made fewer word errors in tests on
    European Portuguese talks and writes its own capitals and punctuation. "camoes": CAMÕES, which
    writes Portugal's spelling and words where large-v3 writes Brazil's, but lowercase with almost no
    punctuation (set_pt_punctuation adds large-v3's)."""
    if model not in ("large-v3", "camoes"):
        raise ActionError('model is "large-v3" or "camoes"')
    return _api("POST", "/api/settings/pt-model", {"value": model})


def set_pt_punctuation(on: bool = False) -> dict:
    """Turn the Portugal punctuation option on or off (list_models shows it): pt-PT runs on CAMÕES
    then also run large-v3 and take its capitals and punctuation.
    Up to 2x slower; less on long recordings. It applies only while the Portugal model is CAMÕES
    (set_pt_model): large-v3 writes its own, so the setting is kept but does nothing then.

    on: turn it on; leaving it out turns it off."""
    return _api("POST", "/api/settings/pt-punctuation", {"value": on})


def set_working_folder(path: Optional[str] = None) -> dict:
    """Set the working folder: where the app keeps its working files (list_models shows the current
    one). A run extracts each selected track there as a mono 16 kHz WAV, so a multi-track recording
    needs about the sum of its tracks; that is deleted when the run ends, canceled or failed included.
    The page's previews there are deleted when the server next starts. The default is .app-tmp in the
    app's folder. Nothing moves from the folder used before: what is left in it goes at the next start.
    Refused, with the reason, while a run (queued or paused included) or a model download is in
    progress, for a relative path or one starting with ~ and a name (~name), for a folder inside a
    .test-tmp folder, for a folder on a drive that isn't there, and for a folder the app can't make
    or write in (the default too, when going back to it). A saved folder whose drive is unplugged later gives way to the default until the
    drive is back (list_models' working_folder_problem says so).

    path: the folder, as a full path (~ alone stands for the user's folder, as in ~\\work; made if it isn't there); leaving it out goes back to the default.
    """
    return _api("POST", "/api/settings/working-folder", {"value": path or None})


def get_filler_words() -> dict:
    """"Remove filler words": whether it is on ("remove_fillers") and each language's list ("words",
    by language code such as en; pt-PT and pt-BR use pt). Lists the user changed differ from
    "defaults". With it on, get_transcript and export leave these words out (raw keeps them), and so
    do the files transcribe and run_batch write; the stored transcripts keep every word. A line uses
    the list of the language its own track was transcribed in (Auto-detect's choice for that track;
    with files joined, its speaker's track in the file its start falls in), so a line given another
    speaker uses that speaker's list. A rename (edit_lines rename_from / rename_to) keeps the
    speaker's list. Where that can't be told (a speaker no track has, including a name a track had
    before a rename; two tracks of one name in one file in different languages; or a transcript file
    from elsewhere), only words on
    the list of every language it records, or of every language in "Languages I use" when it records
    none, and none when neither is known."""
    d = _api("GET", "/api/settings/fillers")
    return {"remove_fillers": d["on"], "words": d["words"], "defaults": d["defaults"]}


def set_remove_fillers(on: bool = False) -> dict:
    """Turn "Remove filler words" on or off (get_filler_words shows it and the lists). On, the filler
    words of each line's language are left out of what the app shows and exports, and of what
    get_transcript and export give; the stored transcripts keep them, so turning it off brings them back.

    on: turn it on; leaving it out turns it off."""
    return _api("POST", "/api/settings/remove-fillers", {"value": on})


def set_filler_words(language: str, add: Optional[list[str]] = None, remove: Optional[list[str]] = None,
                     reset: bool = False) -> dict:
    """Change one language's filler word list (get_filler_words shows them). A word on it is removed
    everywhere it appears as a whole word, ignoring case, even where it is real content; a word in
    capitals ("ER") stays. Returns the language's list.

    language: the language code, such as en, es, pt, fr or de.
    add: words to add, one word each.
    remove: words to take off.
    reset: put back the language's default list first (none for a language without one)."""
    if reset and not add and not remove:
        return _api("POST", "/api/settings/filler-words", {"language": language, "words": None})
    d = _api("GET", "/api/settings/fillers")
    lang = modelstore.LANGUAGE_VARIANTS.get(language, language)
    gone = {fillers.normalize(w) for w in remove or []}
    words = [w for w in (d["defaults"] if reset else d["words"]).get(lang, []) if w not in gone]
    return _api("POST", "/api/settings/filler-words", {"language": language, "words": words + list(add or [])})


def cache_stats() -> dict:
    """How many transcriptions are cached (re-running a cached file is instant) and their size."""
    return _api("GET", "/api/cache/stats")


def clear_cache() -> dict:
    """DESTRUCTIVE: delete every cached transcription, so files are transcribed again from scratch."""
    return _api("POST", "/api/cache/clear")


def status() -> dict:
    """Whether the WhisperMerger server is running (it starts on first use), and its address.

    Never starts the server. While it runs, also busy: true while anything is in progress that
    shutdown would cut off, a run (as in gpu_busy) or a model download; downloading lists the
    downloads queued or running (model id, state, progress such as "40% of 78 MB"). And whether
    its GPU is free for another program (a download uses no GPU): gpu_busy is true while any
    transcription, Label Track run, batch or Benchmark is running, queued, pausing, paused or
    waiting for an answer, and busy_with lists them (kind, id, state; kind is "transcription",
    "label_track", "batch" or "benchmark"); models_on_gpu says whether the speech and word-timing
    models are loaded (speech is also true while a model beside Whisper is loaded in its worker
    process, which stays loaded while idle after a run, as a Whisper model does; see use_model);
    gpu_memory_mb is the GPU memory the server holds (its models, working memory and CUDA context,
    plus that worker's while it is loaded; not the whole card), or null when it can't be read.
    gpu_warning is the warning of a run in progress that found another program holding so much of the
    card that the run is squeezed, when its model loaded or since, or keeping it so busy that the run hardly
    moves now (see get_progress), else null. A server that doesn't answer that
    within 2 seconds gives running and url alone."""
    out = {"running": _up(), "url": BASE}
    if out["running"]:
        try:
            out.update(_request("GET", "/api/gpu", timeout=2))
        except (OSError, ActionError, ValueError):      # slow, failing or an older server
            pass
    return out


def release_gpu() -> dict:
    """Unload the speech and word-timing models from the GPU and hand their memory back, for
    another program that wants the GPU (a model beside Whisper: its worker process is ended). The server stays up, and the models load again by
    themselves at the next run, which then takes a few seconds longer to start. Refused while a
    transcription, Label Track run, batch or Benchmark is running, queued, pausing, paused or
    waiting for an answer; a model download uses no GPU, so it doesn't stand in the way and carries
    on.
    Never starts the server: when it isn't running, there is nothing to release.
    Returns released, unloaded (the models it unloaded), gpu_memory_mb_before and
    gpu_memory_mb_after (held by the server process, null when unknown) and message."""
    if not _up():
        return {"running": False, "released": False,
                "message": "the server isn't running; there is nothing to release"}
    return _request("POST", "/api/gpu/release", timeout=60)


def get_log(level: Optional[str] = None, search: Optional[str] = None, job: Optional[str] = None,
            since: Optional[str] = None, limit: int = 200) -> dict:
    """Read the server log: what the server did, for working out why a run failed, stalled or was
    slow. Errors with their full traceback, each run's steps and timings (audio extraction, each
    track's transcription and word timing, the merge, model loads, busy-card warnings, saved results
    reused), model downloads that failed (source "download"), the commands that came in from the CLI and MCP, warnings and errors of the libraries in use
    (source "library"; one that could hold transcript text has only who wrote it and where, and an error's
    type and traceback; Python warnings have the level info) and crashes of the server outside Python
    (source "crash", with what each thread was running; written at the next server start, so search for it
    without a job). Never transcript text: no words,
    lines or speaker text from a transcript. Never speaker names: a command's names, rename and
    speaker arguments show as "(left out)". File paths are in it. Reads the log files directly, so
    it works while the server isn't running, after a crash too, and never starts it. The files keep
    the last 7 days, or 50 MB in all, whichever is less.

    level: the lowest level to include: debug, info, warning or error (default: all).
    search: only entries with this text in their message, source, traceback, run id or details (any case).
    job: only the entries of this run (a job id or a batch id, or the start of one).
    since: only entries from this time on (ISO 8601 such as 2026-12-14 or 2026-12-14T09:30, local time).
    limit: the most entries to return, the newest (up to 5000).

    Returns folder (where the log files are), files (each file's name and size in bytes), entries
    (oldest first; each has id, time, level, source, job, message, and traceback and details when
    it has them) and more (true when older entries also match)."""
    folder = serverlog.log_dir()
    try:
        out = serverlog.read(level=level, search=search, job=job, since=since, limit=limit, folder=folder)
    except ValueError as e:
        raise ActionError(str(e)) from None
    out["files"] = [{"name": f.name, "bytes": f.stat().st_size} for f in serverlog.files(folder)]
    return out


def shutdown() -> dict:
    """Stop the WhisperMerger server (unloads the models from the GPU). Running jobs are lost and
    model downloads stop (status says busy while either is in progress).
    From its answer on, the server takes no more requests and status reads it as not running."""
    if not _up():
        return {"running": False}
    _request("POST", "/api/shutdown")
    return {"stopped": True}


# The one list. Destructive ones are marked for MCP clients.
ACTIONS = [get_log, add_files, transcribe, get_progress, answer, cancel, pause, resume, get_transcript, edit_lines,
           export, run_batch, get_batch, retry_batch, list_models, download_model, cancel_download,
           remove_model, use_model, run_benchmark, get_benchmark, list_benchmarks, remove_benchmark,
           set_benchmark_recording, get_benchmark_recording, clear_benchmark_recording, set_my_languages,
           set_auto_portuguese, set_pt_model, set_pt_punctuation, set_working_folder, get_filler_words, set_remove_fillers, set_filler_words,
           cache_stats, clear_cache, status, release_gpu, shutdown]
DESTRUCTIVE = {remove_model, remove_benchmark, clear_cache, shutdown}
