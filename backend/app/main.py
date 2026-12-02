"""FastAPI app — local server that drives the pipeline and serves the frontend (§10.2).

Run: `uvicorn app.main:app --port 8756` from the backend/ directory.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .batch import BatchRegistry
from .cache import Cache
from . import extract, leftovers
from .jobs import JobRegistry
from .routes.api import router as api_router

# Repo paths
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
FRONTEND_DIR = REPO_DIR / "frontend"
UPLOAD_DIR = Path(os.environ.get("WM_UPLOAD_DIR") or BACKEND_DIR / "tmp" / "uploads")   # tests override
CACHE_DIR = BACKEND_DIR / "tmp" / "cache"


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
    yield
    # Ending without Shutdown (Ctrl+C, Ctrl+Break): a running extraction would keep the process
    # waiting for its ffmpeg, so end it. However else the process ends, ffmpeg ends with it (leftovers.tie).
    extract.close()


def create_app() -> FastAPI:
    app = FastAPI(title="WhisperMerger", lifespan=_lifespan)

    # Local single-user app; allow the browser frontend on localhost.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
    )

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _clear_working_dir(UPLOAD_DIR)   # drop last session's temp audio; keep the cache
    leftovers.clear_left_over_soon()  # and the temp folders of servers no longer running

    # Shared state, reached in routes via request.app.state.
    app.state.jobs = JobRegistry()
    app.state.batches = BatchRegistry()
    app.state.cache = Cache(CACHE_DIR)
    app.state.uploads = {}          # file_id -> {"path": str, "source": InputSource}
    app.state.combined = {}         # combo key -> combined file_id (Label Track sequencing)
    app.state.benchmarks = {}       # job_id -> the Benchmark's results and tests so far (kept on cancel or error); None once removed from the history
    app.state.upload_dir = UPLOAD_DIR
    app.state.export_folders = {}   # id -> a folder this server wrote an export into (Open folder)
    app.state.stopping = False      # set by Shutdown; from then on every API request is refused

    app.include_router(api_router, prefix="/api")

    if FRONTEND_DIR.exists():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")

    return app


app = create_app()
