"""The engine worker: runs one speech model beside Whisper (transcribe.cpp on Vulkan, or Phonon on the
processor) in a process of its own, started by app.engines.

A process of its own because ending it is the only way to give the card back all of its memory: the
engine's close() kept about 2 GB after a model change in the 2026-12-05 spike, while ending the process
freed everything within 1 s. So app.engines ends the worker on every model change and every unload.

Usage: python -m app.engine_worker <engine>      engine: "transcribe.cpp" or "phonon"
       (or "<module>:<class>" for a stand-in engine with the same methods; the tests use one)

Protocol: one JSON line per command on stdin, one JSON line per answer on stdout.
  started            -> {"ok": true, "ready": true, "pid": <this process>, "dedicated_mib", "shared_mib"}
  {"cmd": "load", "file": "<model file or folder>", "cache": "<Phonon's cache folder>"}
                     -> {"ok": true, "load_s": 0.7}
  {"cmd": "run", "language": "en" | null, "pieces": [<samples>, ...]}, followed at once by the pieces'
                     16 kHz mono float32 samples, raw, one after another (4 bytes per sample)
                     -> {"ok": true, "run_s": 0.4, "results": [{"text", "language", "error"?}, ...]}
  {"cmd": "memory"}  -> {"ok": true, "pid", "dedicated_mib", "shared_mib"}
  {"cmd": "close"}   -> {"ok": true}, then the worker exits
A failed command answers {"ok": false, "error": "..."}. The worker exits at once when stdin closes,
even in the middle of a run, so it never outlives the server.

`pid` is this process's own id: on Windows the id app.engines gets from Popen belongs to the venv's
launcher, whose memory counter reads 0.
"""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import queue
import sys
import threading
import time


# --- memory, from Windows' "GPU Process Memory" counters ------------------------------------------

class _PdhValue(ctypes.Structure):
    _fields_ = [("status", ctypes.c_ulong), ("pad", ctypes.c_ulong), ("value", ctypes.c_longlong)]


class _PdhItem(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("value", _PdhValue)]


def _pdh_sum(path: str):
    """The sum of one counter over its instances, in bytes; 0 when the process has none (it never used
    the card); None where it can't be read."""
    pdh = ctypes.WinDLL("pdh")
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return None
    try:
        if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)):
            return None
        r = pdh.PdhCollectQueryData(query) & 0xFFFFFFFF
        if r == 0x800007D5:                           # PDH_NO_DATA: no instance
            return 0
        size, n = ctypes.c_ulong(0), ctypes.c_ulong(0)
        if r or pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n),
                                                 None) & 0xFFFFFFFF != 0x800007D2:   # PDH_MORE_DATA
            return None
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(n), buf):
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        return sum(items[i].value.value for i in range(n.value))
    finally:
        pdh.PdhCloseQuery(query)


def process_gpu_mib(pid: int) -> dict:
    """{"dedicated_mib", "shared_mib"}: the graphics memory process `pid` holds on the card itself, and
    the graphics memory Windows keeps for it in system memory, where an overflow ("spill") shows up.
    In MiB, as Task Manager counts them; None where they can't be read (not Windows)."""
    out = {"dedicated_mib": None, "shared_mib": None}
    if os.name != "nt":
        return out
    for key, name in (("dedicated_mib", "Dedicated Usage"), ("shared_mib", "Shared Usage")):
        try:
            v = _pdh_sum(f"\\GPU Process Memory(pid_{pid}_*)\\{name}")
        except Exception:
            v = None
        out[key] = None if v is None else round(v / 2**20)
    return out


# --- engines ----------------------------------------------------------------------------------------
# Each has load(file, cache), run(pcms, language) -> [{"text", "language", "error"?}], close().

class TranscribeCpp:
    """transcribe.cpp on the graphics card through Vulkan."""

    def __init__(self):
        # With NVIDIA's cooperative matrix 2 in use, the worker took 0.2 to 4.6 GB more graphics memory
        # after a few calls and kept it, past the catalogue figures (2026-12-09). Off unless set outside.
        # ggml turns it off for any value, 0 too, so a 0 set outside is removed: that turns it back on.
        if os.environ.setdefault("GGML_VK_DISABLE_COOPMAT2", "1") == "0":
            del os.environ["GGML_VK_DISABLE_COOPMAT2"]
        import transcribe_cpp as tc      # finds the Vulkan device: the worker's start level (~220 MiB)
        self.tc = tc
        gpus = [d for d in tc.backends() if d.kind == "vulkan" and d.device_type == "gpu"]
        if not gpus:
            raise RuntimeError("no graphics card found through Vulkan")
        self.device = gpus[0]
        self.model = self.session = None

    def load(self, file: str, cache: str = None) -> None:
        self.model = self.tc.Model(file, device=self.device)
        self.session = self.model.session()

    def run(self, pcms: list, language) -> list:
        tc = self.tc
        if len(pcms) > 1:
            outs = self.session.run_batch(pcms, language=language, timestamps="none", return_exceptions=True)
        else:
            try:
                outs = [self.session.run(pcms[0], language=language, timestamps="none")]
            except tc.TranscribeError as exc:
                outs = [exc]
        results = []
        for o in outs:
            if not isinstance(o, Exception):
                results.append({"text": o.text, "language": o.language or language})
            elif isinstance(o, (tc.OutputTruncated, tc.InputTooShort)):
                # A repetition or length stop keeps the text written so far; a piece too short for
                # the model has none. Neither fails the run.
                partial = getattr(o, "partial_result", None)
                results.append({"text": partial.text if partial else "", "language": language,
                                "error": f"{type(o).__name__}: {o}"[:300]})
            else:
                raise o
        return results

    def close(self) -> None:
        if self.session is not None:
            self.session.close()
        if self.model is not None:
            self.model.close()


class Phonon:
    """Phonon-2.5 through its own package (fermion-research), on the processor. It takes no language."""

    def __init__(self):
        self.speech = None

    def load(self, file: str, cache: str = None) -> None:
        if cache:
            os.environ["FERMION_CACHE_DIR"] = cache    # where the package keeps its own small files
        os.environ["FERMION_DEVICE"] = "cpu"
        os.environ["HF_HUB_OFFLINE"] = "1"             # load from the folder only; never fetch
        import fermion
        self.speech = fermion.load_speech(file, quiet=True)   # `file`: the unpacked model folder

    def run(self, pcms: list, language) -> list:
        return [{"text": self.speech.transcribe_array(p)[0], "language": language} for p in pcms]

    def close(self) -> None:
        self.speech = None


ENGINES = {"transcribe.cpp": TranscribeCpp, "phonon": Phonon}


def _engine_class(name: str):
    if name in ENGINES:
        return ENGINES[name]
    module, _, attr = name.partition(":")
    return getattr(importlib.import_module(module), attr)


# --- the command loop ---------------------------------------------------------------------------------

def _read_exact(stream, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return bytes(buf)


def _reader(stream, commands: queue.Queue) -> None:
    """Reads commands (and a run's samples) into `commands`; ends the process the moment stdin closes,
    even while a run is busy in native code."""
    try:
        for line in iter(stream.readline, b""):
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg.get("cmd") == "run":
                msg["_raw"] = _read_exact(stream, 4 * sum(msg["pieces"]))
            commands.put(msg)
    except EOFError:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
    os._exit(0)


def main(engine_name: str) -> None:
    # Answers go to a copy of the real stdout; anything a library prints (Python or native) lands in
    # stderr instead, where it can't break a line of the protocol.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def say(obj: dict) -> None:
        out.write(json.dumps(obj) + "\n")
        out.flush()

    # Commands come in on a private copy of stdin, and stdin itself becomes the null device: on
    # Windows, while one thread waits on a pipe, other calls on that pipe wait too, and importing
    # numpy hung for good with the reader thread waiting on the real stdin.
    inp = os.fdopen(os.dup(0), "rb")
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    sys.stdin = open(os.devnull)
    commands: queue.Queue = queue.Queue()
    threading.Thread(target=_reader, args=(inp, commands), daemon=True).start()
    try:
        engine = _engine_class(engine_name)()
    except Exception as exc:
        say({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:1000]})
        return
    say({"ok": True, "ready": True, "pid": os.getpid(), **process_gpu_mib(os.getpid())})
    import numpy as np
    while True:
        msg = commands.get()
        cmd = msg.get("cmd")
        try:
            if cmd == "load":
                t = time.perf_counter()
                engine.load(msg["file"], msg.get("cache"))
                say({"ok": True, "load_s": round(time.perf_counter() - t, 3)})
            elif cmd == "run":
                samples = np.frombuffer(msg["_raw"], dtype=np.float32)
                pcms, at = [], 0
                for n in msg["pieces"]:
                    pcms.append(np.ascontiguousarray(samples[at:at + n]))
                    at += n
                t = time.perf_counter()
                results = engine.run(pcms, msg.get("language"))
                say({"ok": True, "run_s": round(time.perf_counter() - t, 3), "results": results})
            elif cmd == "memory":
                say({"ok": True, "pid": os.getpid(), **process_gpu_mib(os.getpid())})
            elif cmd == "close":
                engine.close()
                say({"ok": True})
                os._exit(0)
            else:
                say({"ok": False, "error": f"unknown command {cmd!r}"})
        except Exception as exc:
            say({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:1000]})


if __name__ == "__main__":
    main(sys.argv[1])
