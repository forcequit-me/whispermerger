"""FastAPI app — local server that drives the pipeline and serves the frontend (§10.2).

Run: `uvicorn app.main:app --port 8756` from the backend/ directory.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

from .batch import BatchRegistry
from .cache import Cache
from . import extract, leftovers, modelstore, serverlog
from .jobs import JobRegistry
from .routes.api import router as api_router

# Repo paths
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
FRONTEND_DIR = REPO_DIR / "frontend"
OLD_UPLOAD_DIR = BACKEND_DIR / "tmp" / "uploads"     # where it was before the working folder
CACHE_DIR = BACKEND_DIR / "tmp" / "cache"


def upload_dir() -> Path:
    """The page's working files (UPLOADS in the working folder in use; WM_UPLOAD_DIR, for tests,
    replaces it), made if it isn't there. A saved working folder that can't be used (a drive that
    isn't there now) gives way to the default one (leftovers.working_dir_in_use), and the log says so.
    leftovers.NoWorkingFolder when that can't be used either."""
    if os.environ.get("WM_UPLOAD_DIR"):
        path = Path(os.environ["WM_UPLOAD_DIR"])
        path.mkdir(parents=True, exist_ok=True)
        return path
    folder, problem = leftovers.working_dir_in_use()
    if problem:
        serverlog.log("startup", problem, "warning", console="err")
    return leftovers.uploads_dir(folder)


def _clear_working_dir(path: Path) -> None:
    """Wipe regenerable working artifacts (extracted tracks, combined wavs, preview clips,
    audition samples) at startup so they don't accumulate. The WhisperX output cache lives
    in a separate dir and is preserved (it's the valuable re-run cache)."""
    if not path.exists():
        return
    for item in path.iterdir():
        try:
            shutil.rmtree(item) if item.is_dir() else item.unlink()
        except OSError:
            pass


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    serverlog.watch_for_crash()
    yield
    # Ending without Shutdown (Ctrl+C, Ctrl+Break): a running extraction would keep the process
    # waiting for its ffmpeg, so end it. However else the process ends, ffmpeg ends with it (leftovers.tie).
    extract.close()
    serverlog.ended()


_THIS_MACHINE = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(:\d+)?", re.I)


class OwnPageOnly:
    """Refuses what another website open in the browser asks of this server. A browser says which site a
    request comes from (Origin): only the page this server gave it may ask. And the address asked for
    (Host) must be this machine's own, since a website can point a name of its own at 127.0.0.1.
    Programs on this machine (the CLI, MCP, curl) send no Origin."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            host, origin = headers.get("host", ""), headers.get("origin")
            if not _THIS_MACHINE.fullmatch(host) or (origin and origin.lower() != f"http://{host}".lower()):
                refusal = JSONResponse({"detail": "only WhisperMerger's own page and programs on this machine "
                                                  "can use this server"}, status_code=403)
                return await refusal(scope, receive, send)
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(title="WhisperMerger", lifespan=_lifespan)
    app.add_middleware(OwnPageOnly)

    serverlog.start()                 # the log files first, so what follows is in them
    try:
        uploads = upload_dir()
    except leftovers.NoWorkingFolder as e:     # it starts all the same; what needs the folder says why (below)
        serverlog.log("startup", str(e), "warning", console="err")
        uploads = None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if uploads:
        _clear_working_dir(uploads)   # drop last session's temp audio; keep the cache
    if not (os.environ.get("WM_UPLOAD_DIR") or os.environ.get("WM_WORK_DIR")):   # never in a test run
        shutil.rmtree(OLD_UPLOAD_DIR, ignore_errors=True)
    leftovers.clear_left_over_soon()  # and the working folders of servers no longer running

    # Shared state, reached in routes via request.app.state.
    app.state.jobs = JobRegistry()
    app.state.batches = BatchRegistry()
    app.state.cache = Cache(CACHE_DIR)
    app.state.uploads = {}          # file_id -> {"path": str, "source": InputSource}
    app.state.combined = {}         # combo key -> combined file_id (Label Track sequencing)
    app.state.benchmarks = {}       # job_id -> the Benchmark's results and tests so far (kept on cancel or error); None once removed from the history
    app.state.upload_dir = uploads  # None: no folder for them; asked again when one is needed (api._uploads)
    app.state.export_folders = {}   # id -> a folder this server wrote an export into (Open folder)
    app.state.stopping = False      # set by Shutdown; from then on every API request is refused

    @app.exception_handler(leftovers.NoWorkingFolder)
    def no_working_folder(request: Request, exc: leftovers.NoWorkingFolder) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=503)

    app.include_router(api_router, prefix="/api")

    if FRONTEND_DIR.exists():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

    return app


app = create_app()
