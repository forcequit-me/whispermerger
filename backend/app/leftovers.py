"""The app's working folder, and what a server that stopped leaves behind: its folders there, and
the ffmpeg it started.

Working folder. The app keeps its working files (audio extracted for a run, Label Track's speaker
clips, the Benchmark's tests, a download's log, the page's previews in UPLOADS) in one folder:
.app-tmp in the app's folder, or the "Working folder" setting (modelstore.working_folder). A run's
folder is deleted when the run ends, UPLOADS by the first server that starts after this one ended.

Left-over folders. Each folder the app makes there names its owner: the process id and the moment
that process started (`owned`). Windows reuses process ids, but not an id together with its start
time, so a folder whose owner is no longer running is nobody's, and a starting server removes it
(`clear_left_over`). Several servers and test runs can share the folder: one still running keeps its
folders, whatever their age. A folder made before folders named their owner has no owner in its
name: it is removed only once nothing in it has changed for UNOWNED_HOURS. A starting server also
looks in the system temp folder, where copies of the app from before the working folder made them,
and in working folders used before the setting changed (`clear_all_left_over`).

ffmpeg. An extraction's ffmpeg is a program of its own and would run on to the end of its file
after a server that crashed, was ended from Task Manager or by Ctrl+C. `tie` puts it in a Windows
job object that only this server holds open and that ends everything in it when it closes; Windows
closes it when the server process ends, however it ends. The server itself is not in that job, so
it still outlives the program that started it.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import BinaryIO, Optional

from . import serverlog

PAGE = "wm_uploads"         # the page's working files (UPLOADS), whichever server's
PREFIXES = ("wm_pipe_", "wm_perfile_", "wm_bench_", "wm_diar_", f"{PAGE}_")   # the app's folders in the working folder
TEST_TMP = ".test-tmp"      # the test runs' scratch folder, emptied by every run: never the working folder
UNOWNED_HOURS = 72          # a folder that names no owner is removed once unchanged this long

if os.name == "nt":
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    class _BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

_QUERY_LIMITED = 0x1000         # PROCESS_QUERY_LIMITED_INFORMATION
_NO_SUCH_PROCESS = 87           # ERROR_INVALID_PARAMETER, from OpenProcess on an id nothing has
_STILL_ACTIVE = 259
_KILL_ON_JOB_CLOSE = 0x2000     # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
_EXTENDED_LIMITS = 9            # JobObjectExtendedLimitInformation


def _started(handle) -> Optional[int]:
    """When the process behind `handle` started (Windows' 100 ns ticks), None if Windows won't say."""
    times = [wintypes.FILETIME() for _ in range(4)]
    if not _k32.GetProcessTimes(handle, *map(ctypes.byref, times)):
        return None
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def _running(pid: int, started: int) -> bool:
    """Whether the process that started at `started` with id `pid` still runs. When it can't be told
    (no rights to ask, Windows doesn't answer), it counts as running: its folder is kept."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True
    handle = _k32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not handle:
        return ctypes.get_last_error() != _NO_SUCH_PROCESS
    try:
        began = _started(handle)
        if began is None:
            return True
        if began != started:                 # the id is another process's now
            return False
        code = wintypes.DWORD()
        return not _k32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == _STILL_ACTIVE
    finally:
        _k32.CloseHandle(handle)


_OWNER = f"o{os.getpid()}-{(_started(_k32.GetCurrentProcess()) if os.name == 'nt' else 0) or 0}"
# PAGE alone: the page's folder before it named its owner.
_NAME = re.compile(r"^(?:(?:%s)(?:o(\d+)-(\d+)_)?[a-z0-9_]+|%s)$" % ("|".join(map(re.escape, PREFIXES)), PAGE))


def owned(prefix: str) -> str:
    """`prefix` (one of PREFIXES) with this process named as the owner."""
    return f"{prefix}{_OWNER}_"


UPLOADS = owned(f"{PAGE}_") + "files"     # this server's: the page's working files, in the working folder (main.upload_dir)

CHECK_SECONDS = 30          # how long whether the saved working folder can be used is remembered
_checked: dict[Path, tuple[float, Optional[str]]] = {}


class NoWorkingFolder(OSError):
    """No working folder can be used, or something can't be made in it; its text says why, as a sentence for the user."""


NO_DRIVE = "its drive isn't there. Plug the drive in or choose another folder"


def _no_drive(path: Path) -> bool:
    """Whether `path`'s drive (or network share) isn't there: unplugged, or not connected."""
    return bool(path.anchor) and not os.path.exists(path.anchor)


def _write_problem(path: Path) -> Optional[str]:
    """Why the app can't make `path`, or folders and files in it, None when it can (it is made if it isn't
    there). Tried once, not with tempfile: on Windows that retries a refusal without end."""
    probe = path / f"wm_write_check_{uuid.uuid4().hex}"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe.mkdir()
        probe.rmdir()
        os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        probe.unlink()
    except OSError as e:
        return e.strerror or str(e)
    return None


def working_dir_in_use() -> tuple[Path, Optional[str]]:
    """The working folder in use, and why the saved one isn't (None when it is). A saved folder the
    app can't make or write in (a drive that isn't there now) gives way to the default one; the setting
    is kept, and the saved folder is used again once it can be. Checked at most every CHECK_SECONDS,
    and at once when a folder that could be used is gone (its drive unplugged while the app runs) or has
    refused a new folder or file (_refused).
    The default is checked each time it is needed; NoWorkingFolder when it can't be used either."""
    from . import modelstore
    saved, default = modelstore.working_folder(), modelstore.default_working_folder()
    if saved != default:
        at, why = _checked.get(saved, (None, None))
        if at is None or time.monotonic() - at > CHECK_SECONDS or (why is None and not saved.is_dir()):
            why = _write_problem(saved)
            _checked[saved] = (time.monotonic(), why)
        if why is None:
            return saved, None
        no = _write_problem(default)
        if no:
            first = NO_DRIVE if _no_drive(saved) else why
            raise NoWorkingFolder(f"can't use {saved} ({first}), nor the default {default} ({no}); "
                                  "runs and model downloads need one of them")
        if _no_drive(saved):
            return default, (f"can't use {saved}: {NO_DRIVE}; until then the default {default} is in use")
        return default, f"can't use {saved} ({why}): the default {default} is in use until it can be"
    no = _write_problem(default)
    if no:
        raise NoWorkingFolder(f"can't use the default {default} ({no}); runs and model downloads need it")
    return default, None


def working_folder_problem() -> Optional[str]:
    """Why the saved working folder isn't in use, None when it is. For what only shows the settings: it also
    answers when the default is needed and can't be used, where working_dir_in_use raises."""
    try:
        return working_dir_in_use()[1]
    except NoWorkingFolder as e:
        return str(e)


def working_dir() -> Path:
    """The working folder in use (see working_dir_in_use), made if it isn't there."""
    return working_dir_in_use()[0]


def uploads_dir(folder: Path, sub: Optional[str] = None) -> Path:
    """The page's working files (UPLOADS) in the working folder `folder`, or the folder `sub` in it for new
    files, made if it isn't there. NoWorkingFolder when it can't be made, or `sub` takes no new files."""
    path = folder / UPLOADS
    need = "the page's previews and Label Track need it"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise NoWorkingFolder(f"can't make {path} ({e.strerror or e}); {need}") from e
    if sub is None:
        return path
    probe = path / sub / f"wm_write_check_{uuid.uuid4().hex}"
    try:
        probe.parent.mkdir(exist_ok=True)
        _new_file(probe).close()
        probe.unlink(missing_ok=True)
    except OSError as e:
        raise NoWorkingFolder(f"can't write in {path} ({e.strerror or e}); {need}") from e
    return path / sub


# New folders and files for runs and downloads. Not with tempfile: on Windows it takes a refusal for a name
# already in use and tries the next one, two billion times, so a run in a folder that stopped taking new
# files after its check (working_dir_in_use) never ended.

def _refused(what: str, folder: Path, e: OSError) -> NoWorkingFolder:
    """The sentence for `folder` refusing a new `what`. Whether the working folder can be used is looked at
    again the next time it is needed."""
    _checked.clear()
    return NoWorkingFolder(f"can't make a new {what} in {folder} ({e.strerror or e}); runs and model downloads need it")


def new_dir(folder: Path, prefix: str) -> Path:
    """A new folder in `folder`, named `prefix` and a part of its own; NoWorkingFolder when it is refused."""
    path = folder / f"{prefix}{uuid.uuid4().hex[:12]}"
    try:
        path.mkdir()
    except OSError as e:
        raise _refused("folder", folder, e) from e
    return path


def make_dir(prefix: str) -> Path:
    """A new folder in the working folder for one run, named `prefix` (one of PREFIXES) and its owner.
    The caller deletes it when the run ends."""
    return new_dir(working_dir(), owned(prefix))


def _new_file(path: Path, flags: int = 0) -> BinaryIO:
    return open(path, "x+b", opener=lambda name, mode: os.open(name, mode | flags))


def new_file(prefix: str) -> BinaryIO:
    """A new file in the working folder, open for writing and reading; Windows deletes it when it is closed,
    also when the server process ends."""
    folder = working_dir()
    try:
        return _new_file(folder / f"{prefix}{uuid.uuid4().hex[:12]}", getattr(os, "O_TEMPORARY", 0))
    except OSError as e:
        raise _refused("file", folder, e) from e


def check_working_folder(path: str) -> Path:
    """`path` as a working folder: a full path (~ is the user's folder), not in a test scratch folder
    (.test-tmp, which every test run empties), made if it isn't there, and one the app can write in.
    ValueError says why not."""
    if re.match(r"~[^\\/]", path.strip()):  # ~name: another user's folder, never meant here
        raise ValueError(f"give a full path, such as D:\\WhisperMerger work, not {path.strip()} "
                         "(only ~ on its own, as in ~\\work, stands for your user folder)")
    p = Path(path.strip()).expanduser()
    if not p.is_absolute():
        raise ValueError(f"give a full path, such as D:\\WhisperMerger work, not {path.strip()}")
    p = p.resolve()
    if any(part.lower() == TEST_TMP for part in p.parts):
        raise ValueError(f"{p} is in a {TEST_TMP} folder, which every test run empties: choose another folder")
    if p.exists() and not p.is_dir():
        raise ValueError(f"{p} is a file, not a folder")
    why = _write_problem(p)
    if why:
        raise ValueError(f"can't use {p}: {NO_DRIVE}" if _no_drive(p) else f"the app can't make or write in {p}: {why}")
    _checked[p] = (time.monotonic(), None)
    return p


def check_default_folder() -> None:
    """ValueError, with the reason, when the default working folder can't be used: what going back to it
    asks before anything is saved."""
    from . import modelstore
    default = modelstore.default_working_folder()
    why = _write_problem(default)
    if why:
        raise ValueError(f"can't use the default {default} ({why}), so the setting stays as it was")


def _newest_and_size(path: str) -> tuple[float, int]:
    """The latest change to the folder or anything in it, and the bytes of its files."""
    newest, size = os.stat(path).st_mtime, 0
    for here, _, files in os.walk(path):
        newest = max(newest, os.stat(here).st_mtime)
        for name in files:
            st = os.stat(os.path.join(here, name))
            newest, size = max(newest, st.st_mtime), size + st.st_size
    return newest, size


def clear_left_over(root: Optional[str | Path] = None, now: Optional[float] = None) -> list[str]:
    """Remove the app's folders in `root` (default: the system temp folder) that are nobody's: their owner no
    longer runs, or they name no owner and haven't changed for UNOWNED_HOURS. What it removed (but not
    the page's files, which every server leaves), and what it couldn't (a file in it still open), goes to
    the server log. Returns the removed names."""
    root = Path(root or tempfile.gettempdir())
    now = time.time() if now is None else now
    removed, stuck, freed = [], [], 0
    try:
        entries = [e for e in os.scandir(root) if _NAME.match(e.name) and e.is_dir(follow_symlinks=False)]
    except OSError:
        return []
    for entry in entries:
        owner = _NAME.match(entry.name)
        if owner.group(1) and _running(int(owner.group(1)), int(owner.group(2))):
            continue
        try:
            newest, size = _newest_and_size(entry.path)
        except OSError:                      # changing as it's read: someone is using it
            continue
        if not owner.group(1) and now - newest < UNOWNED_HOURS * 3600:
            continue
        shutil.rmtree(entry.path, ignore_errors=True)
        if os.path.exists(entry.path):
            stuck.append(entry.name)
        else:
            removed.append(entry.name)
            freed += 0 if entry.name.startswith(PAGE) else size
    runs = [name for name in removed if not name.startswith(PAGE)]
    if runs:
        serverlog.log("startup", f"removed {len(runs)} temp folder(s) left by servers no longer running "
                                 f"({freed / 1e9:.2f} GB) from {root}: {', '.join(runs)}", console="err")
    if stuck:
        serverlog.log("startup", f"couldn't remove all of {len(stuck)} left-over temp folder(s) in {root} "
                                 f"(a file in it is still open): {', '.join(stuck)}", "warning", console="err")
    return removed


def _to_clear() -> tuple[Path, list[str]]:
    """The working folder in use (the default when none can be used), and the ones used before (none when
    WM_WORK_DIR sets it: a test run or a dev run leaves the app's own folders alone)."""
    from . import modelstore
    try:
        current = working_dir()
    except NoWorkingFolder:
        current = modelstore.default_working_folder()
    return current, [] if os.environ.get("WM_WORK_DIR") else modelstore.working_folders_before()


def clear_all_left_over(current: Optional[Path] = None, before: Optional[list[str]] = None) -> None:
    """clear_left_over in the working folder (`current`), the system temp folder (copies of the app
    from before the working folder made their folders there), the working folders used before the
    setting changed (`before`), and the default folder while another is in use (it was used while the
    saved one couldn't be); the ones before are forgotten once nothing of the app's is left in them.
    Both default to _to_clear()."""
    from . import modelstore
    if current is None:
        current, before = _to_clear()
    clear_left_over(tempfile.gettempdir())
    if current.is_dir():
        clear_left_over(current)
    default = modelstore.default_working_folder()
    for old in dict.fromkeys([*(before or []), *([str(default)] if default != current else [])]):
        p = Path(old)
        if p == current:
            continue
        if p.is_dir():
            clear_left_over(p)
        if old not in (before or []):        # the default, while a saved folder is in use: never forgotten
            continue
        try:
            left = any(_NAME.match(e.name) for e in os.scandir(p))
        except OSError:                      # gone; kept while its drive isn't there (unplugged)
            left = not os.path.exists(p.anchor)
        if not left:
            modelstore.forget_working_folder_before(old)


def clear_left_over_soon() -> None:
    """clear_all_left_over on a thread of its own, so the server's start doesn't wait for it. Which
    folders is read now, from the settings in force as the server starts."""
    threading.Thread(target=clear_all_left_over, args=_to_clear(), name="clear-left-over", daemon=True).start()


_job = None                 # the job object ffmpeg is tied to (0 when it couldn't be made)
_job_lock = threading.Lock()
_told = False               # a failure to tie is logged once


def _say_once(msg: str) -> None:
    global _told
    if not _told:
        _told = True
        serverlog.log("ffmpeg", f"{msg}: an ffmpeg running when the server is ended could run on after it",
                      "warning", console="err")


def _new_job():
    job = _k32.CreateJobObjectW(None, None)          # its handle isn't inherited, so only we hold it
    if not job:
        _say_once(f"couldn't make a job object (error {ctypes.get_last_error()})")
        return 0
    limits = _ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    if not _k32.SetInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
        _say_once(f"couldn't set up the job object (error {ctypes.get_last_error()})")
        _k32.CloseHandle(job)
        return 0
    return job


def tie(proc) -> None:
    """End `proc` (a subprocess.Popen) when this server process ends, however it ends. Windows only;
    when it can't be done, the server log says so once and the program runs as before."""
    global _job
    if os.name != "nt":
        return
    with _job_lock:
        if _job is None:
            _job = _new_job()
        job = _job
    if job and not _k32.AssignProcessToJobObject(job, int(proc._handle)) and proc.poll() is None:
        _say_once(f"couldn't tie ffmpeg to the server (error {ctypes.get_last_error()})")
