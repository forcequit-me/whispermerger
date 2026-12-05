"""A stand-in engine for test_engines.py: the engine worker runs it in place of transcribe.cpp, so the
tests need no graphics card or native library. A piece's first sample picks what it does:
  0.25  the worker dies (exit code 3)        0.5   it takes 30 s (to cancel or to watch)
  0.75  the engine stops it short, keeping "partial words" (like OutputRepetition)
anything else: the text "<model file name> <samples> <language>"."""

import os
import time
from pathlib import Path


class StandIn:
    def __init__(self):
        self.file = None

    def load(self, file, cache=None):
        if not Path(file).exists():
            raise FileNotFoundError(f"no model at {file}")
        self.file = Path(file).name

    def run(self, pcms, language):
        out = []
        for p in pcms:
            code = round(float(p[0]), 2) if len(p) else 0.0
            if code == 0.25:
                os._exit(3)
            if code == 0.5:
                time.sleep(30)
            if code == 0.75:
                out.append({"text": "partial words", "language": language,
                            "error": "OutputRepetition: the model repeated itself"})
                continue
            out.append({"text": f" {self.file} {len(p)} {language} ", "language": language or "xx"})
        return out

    def close(self):
        self.file = None
