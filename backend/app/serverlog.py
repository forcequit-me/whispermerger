"""The server log (#41): what the server did, in files on disk, so it can still be read after a crash
or a restart. The Log view in the page, GET /api/log and the get_log action read it.

One JSON object per line, in files named by the time they were started, in UTC (server-<date>_<time>Z.jsonl,
in backend/tmp/logs; WM_LOG_DIR moves them, for tests). Each server start begins a new file, and so
does a file that reached FILE_BYTES. When the server starts, and each time a full file makes way for
a new one, files older than KEEP_DAYS go, then the oldest until all of them hold at most KEEP_BYTES.

An entry: "time" (ISO 8601, local time with its offset), "level" (debug, info, warning, error),
"source" (which part of the server wrote it: run, extract, gpu, merge, cli, mcp, http...), "job"
(the id of the run it belongs to, or null), "message", and when there is one "traceback" (an error's
full traceback) and "details" (an object, e.g. a command's arguments).

NEVER transcript text: no words, lines or speaker text from a transcript. NEVER speaker names:
people's names (actions.LEFT_OUT leaves them out of a command's arguments and refusals). File
paths are fine. An error's message goes in as error_text makes it, never with the data it was
given. A library's message goes in only when that library's messages never hold a transcript's words
(_NO_WORDS); of any other, who wrote it and where (source "library"). A crash outside Python becomes an entry at the next
server start (source "crash", watch_for_crash). An entry written with `console` is also printed ("[source] message"), and a library's
message still reaches the console its own way; ensure_server keeps the console in backend/tmp/server.log.
The console never gets transcript text either: there too a message or error that could hold it goes
without it (_watch_libraries), and WhisperX's own prints are handled in transcribe._print_without_text.
NEVER, in the files or on the console, what follows the "?" of a web address: a request's holds what is
typed in the Log view's Search, a download's its access key (without_query).
Files are only written once start() has run (the server does that), so a script that imports the app's
modules only prints.
"""

from __future__ import annotations

import contextlib
import contextvars
import faulthandler
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

LEVELS = ("debug", "info", "warning", "error")
KEEP_DAYS = 7
KEEP_BYTES = 50_000_000
FILE_BYTES = 10_000_000
MAX_ENTRIES = 5000                      # the most one read returns

_run: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("wm_run", default=None)
_lock = threading.Lock()
_dir: Optional[Path] = None             # set by start(); None: console only
_file: Optional[Path] = None            # the file entries are added to (opened for each, so it is never held open)
_file_size = 0


def log_dir() -> Path:
    """Where the log files are: WM_LOG_DIR (tests), else backend/tmp/logs."""
    if os.environ.get("WM_LOG_DIR"):
        return Path(os.environ["WM_LOG_DIR"])
    return Path(__file__).resolve().parents[1] / "tmp" / "logs"


def files(folder: Optional[Path] = None) -> list[Path]:
    """The log files, oldest first (their names sort by the time they were started)."""
    folder = folder or _dir or log_dir()
    return sorted(folder.glob("server-*.jsonl")) if folder.is_dir() else []


# --- writing ---------------------------------------------------------------------------

@contextlib.contextmanager
def run(job_id: Optional[str]):
    """Entries written inside (on this thread, or one started with its context) belong to run `job_id`."""
    token = _run.set(job_id)
    try:
        yield
    finally:
        _run.reset(token)


def current_run() -> Optional[str]:
    return _run.get()


# --- web addresses without what follows their "?" -------------------------------------------

# also one without its host, as a request's line and some libraries name it ("/models/a.bin?sig=..."), or one
# Windows made a path of; not the "\\\\?\\" a long Windows path starts with
_QUERY = re.compile(r"([/\\][^\s?]*)\?(?!\\)\S+")


def without_query(text: str) -> str:
    """`text` with "…" for what follows the "?" of each web address in it. That part can hold anything a page
    or a download sends (what is searched for, an access key), so all of it goes, whatever its names."""
    return _QUERY.sub(r"\1?…", text)


def _details_without_query(value):
    """without_query for every text in an entry's details (a command's arguments)."""
    if isinstance(value, dict):
        return {k: _details_without_query(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_details_without_query(v) for v in value]
    return without_query(value) if isinstance(value, str) else value


# --- error messages without the data they were given --------------------------------------

# a quoted value: its quote not part of a word (the "'" in "couldn't" opens none)
_QUOTED = re.compile(r"""(?<!\w)(?:'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")(?!\w)""")
_PATH = re.compile(r"""^.(?:[A-Za-z]:[\\/]|[\\/])""")


def without_input(errors: list) -> str:
    """Validation errors (FastAPI's 422 detail, pydantic's errors()) as "where: what" for each one,
    never the value they were given: their "input" holds the posted data, a transcript's words too."""
    out = []
    for e in errors:
        if isinstance(e, dict):
            where = ".".join(str(x) for x in e.get("loc") or () if x != "body")
            out.append(f"{where}: {e.get('msg')}" if where else str(e.get("msg")))
        else:
            out.append("(an error)")
    return "; ".join(out)


def error_text(exc: BaseException) -> str:
    """An error's message as the log keeps it, without the data the failing code was given: a
    validation error keeps where each problem is and what it is (without_input); an OSError keeps
    its own message (a file path is fine); any other message has its quoted values replaced by '…',
    file paths and operators such as '<' excepted (a message such as "could not convert string to
    float: '...'" quotes what it was given). Web addresses go without their query (without_query)."""
    errors = getattr(exc, "errors", None)
    if callable(errors) and type(exc).__name__ in ("ValidationError", "RequestValidationError"):
        try:
            return f"{len(exc.errors())} validation error(s): {without_input(exc.errors())}"
        except Exception:
            pass
    if isinstance(exc, OSError):
        return without_query(str(exc))
    return _without_data(str(exc))


def _without_quoted(text: str) -> str:
    return _QUOTED.sub(lambda m: m[0] if _PATH.match(m[0]) or not re.search(r"\w", m[0]) else "'…'", text)


def _without_data(text: str) -> str:
    """`text` without the values it quotes and the query of each web address."""
    return without_query(_without_quoted(text))


def _traceback(exc: BaseException, say: Callable[[BaseException], str] = error_text) -> str:
    """The traceback Python would print for `exc` (its causes first), each error's own line made by
    `say`."""
    chain: list[BaseException] = []
    while exc is not None and all(exc is not c for c in chain):
        chain.append(exc)
        exc = exc.__cause__ if exc.__cause__ is not None else None if exc.__suppress_context__ else exc.__context__
    out = []
    for e in reversed(chain):
        if out:                                   # how it follows the one above
            out.append("\nThe above exception was the direct cause of the following exception:\n\n"
                       if e.__cause__ is not None else
                       "\nDuring handling of the above exception, another exception occurred:\n\n")
        if e.__traceback__ is not None:
            out.append("Traceback (most recent call last):\n" + "".join(traceback.format_tb(e.__traceback__)))
        kind = type(e)
        name = kind.__qualname__ if kind.__module__ in ("builtins", "__main__") else f"{kind.__module__}.{kind.__qualname__}"
        text = say(e)
        out.append(f"{name}: {text}\n" if text else f"{name}\n")
    return "".join(out).rstrip()


def log(source: str, message: str, level: str = "info", *, job: Optional[str] = None,
        exc: "BaseException | bool | None" = None, details: Optional[dict] = None,
        console: Optional[str] = None, trace: Optional[str] = None) -> None:
    """Add an entry. `job` None: the run this code runs for, if any (run()). `exc`: an error whose
    traceback goes with it (True: the one being handled). `console` "out" or "err": also print it
    there as "[source] message" (the server console had these lines before the log files), with the
    traceback on stderr. `trace`: a traceback that is text already, in place of `exc`."""
    if exc is True:
        exc = sys.exc_info()[1]
    message = without_query(message)
    tb = _traceback(exc) if isinstance(exc, BaseException) else trace
    entry = {"time": datetime.now().astimezone().isoformat(timespec="milliseconds"), "level": level,
             "source": source, "job": job or _run.get(), "message": message}
    if tb:
        entry["traceback"] = tb
    if details:
        entry["details"] = _details_without_query(details)
    if console:
        try:
            print(f"[{source}] {message}", file=sys.stderr if console == "err" else sys.stdout, flush=True)
            if tb:
                print(tb, file=sys.stderr, flush=True)
        except (OSError, ValueError, AttributeError):       # no console (pythonw), or it was closed
            pass
    _write(entry)


def _write(entry: dict) -> None:
    global _file, _file_size
    if _dir is None:
        return
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    removed = []
    with _lock:
        try:
            if _file is None or _file_size + len(line) > FILE_BYTES:
                if _file is not None:     # one full: the old ones go now too, not only at the next start
                    removed = cleanup(_dir)
                _dir.mkdir(parents=True, exist_ok=True)
                # UTC, so the names sort in the order the files were started even across a clock change
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S-%f")[:-3]
                _file, _file_size = _dir / f"server-{stamp}Z.jsonl", 0
            with open(_file, "ab") as f:  # on disk at once: the log is for when the server dies
                f.write(line)
            _file_size += len(line)
        except OSError:                   # a full or missing drive never stops the server
            pass
    if removed:
        log("log", f"removed {len(removed)} old log file(s), to keep {KEEP_DAYS} days or {KEEP_BYTES // 1_000_000} MB")


def cleanup(folder: Path, now: Optional[float] = None) -> list[str]:
    """Remove log files older than KEEP_DAYS, then the oldest until the rest hold at most KEEP_BYTES.
    Returns the names removed."""
    now = now or time.time()
    gone, kept = [], []
    for f in files(folder):
        try:
            st = f.stat()
        except OSError:
            continue
        if now - st.st_mtime > KEEP_DAYS * 86400:
            gone.append(f)
        else:
            kept.append((f, st.st_size))
    total = sum(size for _, size in kept)
    while kept and total > KEEP_BYTES:
        f, size = kept.pop(0)
        gone.append(f)
        total -= size
    removed = []
    for f in gone:
        try:
            f.unlink()
            removed.append(f.name)
        except OSError:
            pass
    return removed


class _Handler(logging.Handler):
    """Python logging records (uvicorn's: its start, its errors with their traceback) as entries."""

    def emit(self, record):
        try:
            level = ("debug" if record.levelno < logging.INFO else "info" if record.levelno < logging.WARNING
                     else "warning" if record.levelno < logging.ERROR else "error")
            exc = record.exc_info[1] if record.exc_info else None
            log("http", record.getMessage(), level, exc=exc)
        except Exception:
            pass


# --- messages of libraries, Python warnings, native crashes ----------------------------------

# The libraries the server runs whose messages never hold a transcript's words (they are about audio, models,
# files and web addresses): what they say goes in. Any other may hold words (whisperx, faster_whisper, pydantic, which quotes the data
# it was given...), and a formatted message doesn't show which part of it was a value, so of those only who
# spoke and where goes in, and an error's type and traceback without its message.
_NO_WORDS = {"torch", "torchaudio", "ctranslate2", "pyannote", "lightning", "lightning_fabric", "lightning_utilities",
             "pytorch_lightning", "speechbrain", "silero_vad", "onnxruntime", "transformers", "huggingface_hub",
             "urllib3", "requests", "httpx", "httpcore"}
LIBRARY_REPEATS = 5                     # of one place in the code; after these, its 10th, 100th, 1000th... message
LIBRARY_CHARS = 1000                    # of one message
_LEFT_OUT = "its text is left out, since it could hold a transcript's words"
_library_seen: dict[tuple[str, int], int] = {}


def _library_place(path: str, line: int) -> tuple[str, bool]:
    """Where a message was written, as "package/file.py:line", and whether its library is one of _NO_WORDS."""
    inside = re.split(r"[\\/]site-packages[\\/]", path)
    place = f"{inside[-1] if len(inside) > 1 else os.path.basename(path)}:{line}".replace("\\", "/")
    return place, len(inside) > 1 and re.split(r"[\\/.]", inside[-1])[0] in _NO_WORDS


def _from_library(path: str, line: int, what: str, text: Callable[[], str], level: str, exc=None) -> None:
    """Add a library's message, written at `path`:`line`. `what`: who and what kind. `text` gives the message;
    it goes in, without the values it quotes and what follows the "?" of a web address (_without_data), for a
    library of _NO_WORDS only."""
    n = _library_seen[path, line] = _library_seen.get((path, line), 0) + 1
    if n > LIBRARY_REPEATS and str(n).strip("0") != "1":
        return
    place, no_words = _library_place(path, line)
    if no_words:
        said = _without_data(text().strip())
        said = f"{said[:LIBRARY_CHARS]}…" if len(said) > LIBRARY_CHARS else said
        trace = _traceback(exc) if exc else None
    else:
        said, trace = _LEFT_OUT, _traceback(exc, lambda e: _LEFT_OUT) if exc else None
    often = (f" [the {n}th from here since the server started]" if n > LIBRARY_REPEATS else
             " [from here on only the 10th, 100th, 1000th... message of this place goes in the log]" if n == LIBRARY_REPEATS else "")
    log("library", f"{what} ({place}): {said}{often}", level, trace=trace)


def _watch_libraries() -> None:
    """Take every warning or error a library gives to Python's logging, and every Python warning shown.
    Both still go to the console, with the same left out there as in the log: one of a library that isn't in
    _NO_WORDS has no text, any other none of the values it quotes or of a web address's query, and neither have
    uvicorn's errors. uvicorn's line for each request has the address without its query. The records are
    taken where they are made, not by a handler on the root logger: that one misses the libraries that keep their messages to themselves (transformers, lightning),
    and its being there would stop Python printing the others."""
    make, show = logging.getLogRecordFactory(), warnings.showwarning

    def made(*a, **k):
        record = make(*a, **k)
        exc = record.exc_info[1] if record.exc_info else None
        if record.name.split(".")[0] == "uvicorn":    # the log has it from _Handler
            if isinstance(record.args, tuple):        # a request's line: the address is one of these
                record.args = tuple(without_query(a) if isinstance(a, str) else a for a in record.args)
            if exc:
                with contextlib.suppress(Exception):
                    record.exc_text = _traceback(exc)     # what a console handler prints for exc_info
            return record
        left_out = False
        if record.levelno >= logging.WARNING:
            with contextlib.suppress(Exception):      # never why the library's own call fails
                _from_library(record.pathname, record.lineno, record.name, record.getMessage,
                              "warning" if record.levelno < logging.ERROR else "error", exc)
            place, no_words = _library_place(record.pathname, record.lineno)
            left_out = not no_words
        with contextlib.suppress(Exception):
            said = f"{record.name} ({place}): {_LEFT_OUT}" if left_out else _without_data(record.getMessage())
            if said != record.getMessage():
                record.msg, record.args = said, ()
            if exc:
                record.exc_text = _traceback(exc, lambda e: _LEFT_OUT) if left_out else _traceback(exc)
        return record

    def shown(message, category, filename, lineno, file=None, line=None):
        with contextlib.suppress(Exception):
            # info: nearly all are about old or coming versions, each time the server starts
            _from_library(filename, lineno, f"Python warning {category.__name__}", lambda: str(message), "info")
        message = _without_data(str(message)) if _library_place(filename, lineno)[1] else _LEFT_OUT
        show(message, category, filename, lineno, file, line)
    logging.setLogRecordFactory(made)
    warnings.showwarning = shown


_crash_file = None


def watch_for_crash() -> None:
    """From now on a crash outside Python (a native library's) leaves what each thread was running (files,
    lines and function names, never values) in crash-<process id>.txt in the log folder. One an earlier server
    left becomes an entry here. ended() removes this server's: without a crash there is nothing to tell."""
    global _crash_file
    if _dir is None:
        return
    for f in sorted(_dir.glob("crash-*.txt")):
        try:
            text, when = f.read_text("utf-8", "replace").strip(), datetime.fromtimestamp(f.stat().st_mtime)
            f.unlink()                    # refused by Windows while the server that writes it runs
        except OSError:
            continue
        if not text:                      # ended from outside (Task Manager, a power cut), or with nothing left behind
            continue
        # a library may have dealt with an earlier one itself: the last is the one nothing came after
        last = [m.start() for m in re.finditer(r"^(?:Windows fatal exception|Fatal Python error)", text, re.M)]
        text = text[last[-1] if last else 0:].split("\nExtension modules:")[0]
        log("crash", f"an earlier server (process {f.stem[6:]}) had an error outside Python at {when:%Y-%m-%d %H:%M:%S} "
            f"and didn't shut down normally after it: {text.splitlines()[0]}", "error", trace=text[:20_000])
    try:
        _crash_file = open(_dir / f"crash-{os.getpid()}.txt", "w", encoding="utf-8")
        faulthandler.enable(_crash_file)
    except OSError:
        pass


def ended() -> None:
    """The server is shutting down as it should (watch_for_crash)."""
    global _crash_file
    if _crash_file is not None:
        faulthandler.disable()
        _crash_file.close()
        with contextlib.suppress(OSError):
            os.unlink(_crash_file.name)
        _crash_file = None


_handler = None


def start(folder: Optional[Path] = None) -> None:
    """Write entries to files in `folder` (log_dir() by default) from now on, after removing old
    files (cleanup). Also takes uvicorn's log, errors no code catches (a thread that failed), and the
    messages of other libraries (_watch_libraries)."""
    global _dir, _file, _handler
    folder = folder or log_dir()
    with _lock:
        _file, _dir = None, folder
    removed = cleanup(folder)
    if _handler is None:
        _handler = _Handler()
        logging.getLogger("uvicorn").addHandler(_handler)   # uvicorn.access stays out: every poll would be in it

        def thread_failed(args):
            log("server", f"a thread stopped on an error: {args.exc_type.__name__}: {error_text(args.exc_value)}",
                "error", exc=args.exc_value, console="err")
        threading.excepthook = thread_failed
        _watch_libraries()
    log("startup", f"server log in {folder}" + (f"; removed {len(removed)} old log file(s)" if removed else ""))


def stop() -> None:
    """Stop writing files (tests): entries go to the console only."""
    global _dir, _file
    with _lock:
        _file, _dir = None, None


# --- reading ---------------------------------------------------------------------------

def _since(text: str) -> float:
    """An ISO 8601 time (a date alone, or a date and time; local time when no offset is given) as a timestamp."""
    try:
        when = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"since {text!r} isn't a time such as 2026-12-14 or 2026-12-14T09:30") from None
    return (when if when.tzinfo else when.astimezone()).timestamp()


def _match(e: dict, rank: int, search: Optional[str], job: Optional[str], since: Optional[float]) -> bool:
    lv = e.get("level")
    if (LEVELS.index(lv) if lv in LEVELS else 1) < rank:
        return False
    if job and not (e.get("job") or "").startswith(job):
        return False
    if since is not None and datetime.fromisoformat(e["time"]).timestamp() < since:
        return False
    if search:
        hay = " ".join(str(e.get(k) or "") for k in ("source", "message", "traceback", "job"))
        if e.get("details"):
            hay += " " + json.dumps(e["details"], ensure_ascii=False)
        if search not in hay.lower():
            return False
    return True


def _lines(path: Path, start: int = 0) -> Iterator[tuple[int, bytes]]:
    """(offset, line) for each whole line of the file from byte `start` (a line still being written,
    with no end yet, is left for the next read)."""
    try:
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read()
    except OSError:                       # removed meanwhile (the oldest go when a new file starts)
        return
    pos = 0
    while True:
        end = data.find(b"\n", pos)
        if end < 0:
            return
        yield start + pos, data[pos:end]
        pos = end + 1


def _parse_id(cursor: str) -> tuple[str, int]:
    name, _, off = cursor.rpartition(":")
    if not name or not off.isdigit():
        raise ValueError(f"{cursor!r} isn't an entry id (a file name, a colon and a number)")
    return name, int(off)


def read(*, level: Optional[str] = None, search: Optional[str] = None, job: Optional[str] = None,
         since: Optional[str] = None, limit: int = 200, before: Optional[str] = None,
         after: Optional[str] = None, folder: Optional[Path] = None) -> dict:
    """Entries that pass every filter given, oldest first: the newest `limit` of them (before the
    entry with id `before`, when given), or with `after` the first `limit` after that entry (what
    a live view asks for). `level`: that level and above. `search`: text in the message, source,
    traceback, job or details, any case. `job`: the run's id (or its start). `since`: an ISO time.
    Answer: {"entries": [...], "more": whether more entries pass the filters beyond these (older
    ones, or with `after` newer ones), "folder": where the files are, "scanned_to": the id of the
    newest entry looked at, matching or not (null with `before`, or when none was looked at)}. Each entry
    has an "id" (its file and place in it) for `before` and `after`; a live view asks for
    after=scanned_to, so it never reads again what it already looked at, even when its filters
    matched nothing for a long time."""
    if level is not None and level not in LEVELS:
        raise ValueError(f"level {level!r} isn't one of {', '.join(LEVELS)}")
    rank = LEVELS.index(level) if level else 0
    limit = max(1, min(int(limit), MAX_ENTRIES))
    needle = search.lower() if search else None
    raw = needle.encode("utf-8") if needle and not any(c in needle for c in '"\\') and needle.isascii() else None
    since_ts = _since(since) if since else None
    folder = folder or _dir or log_dir()
    all_files = files(folder)
    out, more = [], False
    scanned = after

    def take(name: str, off: int, line: bytes) -> bool:
        """Add the entry if it passes; True once `limit` are taken and one more passed (more = True)."""
        nonlocal more
        if raw is not None and raw not in line.lower():       # cheap test before reading the JSON
            return False
        if job and job.encode() not in line:
            return False
        try:
            e = json.loads(line)
        except ValueError:
            return False
        if not isinstance(e, dict) or not _match(e, rank, needle, job, since_ts):
            return False
        if len(out) >= limit:
            more = True
            return True
        out.append({"id": f"{name}:{off}", **e})
        return False

    def answer() -> dict:
        return {"entries": out, "more": more, "folder": str(folder), "scanned_to": scanned}

    if after:
        name, off = _parse_id(after)
        for f in all_files:
            if f.name < name:
                continue
            start = off if f.name == name else 0
            for o, line in _lines(f, start):
                if f.name == name and o <= off:
                    continue
                if take(f.name, o, line):     # one past the limit: the next read starts after the last taken
                    scanned = out[-1]["id"]
                    return answer()
                scanned = f"{f.name}:{o}"
        return answer()

    stop_name, stop_off = _parse_id(before) if before else (None, None)
    for f in reversed(all_files):
        if stop_name and f.name > stop_name:
            continue
        if since_ts is not None:
            try:
                if f.stat().st_mtime < since_ts:          # its last entry is older than `since`
                    break
            except OSError:
                continue
        rows = list(_lines(f))
        if not before and scanned is None and rows:   # where a live view goes on from: the newest entry now
            scanned = f"{f.name}:{rows[-1][0]}"
        for o, line in reversed(rows):
            if stop_name and f.name == stop_name and o >= stop_off:
                continue
            if take(f.name, o, line):
                break
        if more:
            break
    out.reverse()
    return answer()


def runs(limit: int = 100, folder: Optional[Path] = None) -> list[dict]:
    """The latest runs that started, newest first: {"job", "time", "message"} of each start entry."""
    out, seen = [], set()
    for e in reversed(read(search=" started", limit=MAX_ENTRIES, folder=folder)["entries"]):
        if e["source"] == "run" and e.get("job") and e["message"].endswith(" started") and e["job"] not in seen:
            seen.add(e["job"])
            out.append({"job": e["job"], "time": e["time"], "message": e["message"]})
    return out[:limit]


def as_text(e: dict) -> str:
    """An entry as a line of text (Copy, Download): time, level, [source], the run, message; its
    traceback below it."""
    t = e.get("time", "").replace("T", " ")[:23]
    job = f" job {e['job']}" if e.get("job") else ""
    text = f"{t}  {e.get('level', '').upper():<7} [{e.get('source', '')}]{job}  {e.get('message', '')}"
    if e.get("details"):
        text += "  " + json.dumps(e["details"], ensure_ascii=False)
    if e.get("traceback"):
        text += "\n" + "\n".join("    " + ln for ln in e["traceback"].splitlines())
    return text


def all_as_text(folder: Optional[Path] = None) -> Iterator[str]:
    """Every entry of every file, oldest first, as text lines (the full download)."""
    for f in files(folder):
        try:
            for _, line in _lines(f):
                try:
                    yield as_text(json.loads(line)) + "\n"
                except ValueError:
                    continue
        except OSError:
            continue
