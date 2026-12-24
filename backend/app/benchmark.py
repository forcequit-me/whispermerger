"""Speech-model benchmark (Models tab): time each downloaded model on this machine.

The built-in English test is the recording that ships in RECORDING_DIR when it is there, else a
fixed sentence spoken by the Windows voice; a European Portuguese sentence is spoken too when a
model and a voice for it are present. A person can add their own recording and the text of what is
said in it. Each model is timed loading (reading the model into VRAM) and transcribing, scored
by its word error rate against what was said, and its graphics memory is measured (see _PeakMemory). Every run that timed a model is kept in the history.

Both kinds of speech model are timed: Whisper models (by their short name, "large-v3") in the server,
and the models beside Whisper (modelstore.ENGINE_MODELS, named "speech:<key>") in the engine worker
(app.engines).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

from . import NO_WINDOW, engines, modelstore
from .leftovers import make_dir
from .transcribe import (BATCH_SIZE, COMPUTE_TYPE, DEVICE, _cut_pieces, _gpu_turn, _load_model, _load_vad,
                         _transcribe_counted, choose_language, chunk_progress, gpu_memory_mb, language_probs,
                         model_built, unload_models)

SPEECH = "speech:"          # a model beside Whisper is named by its id, "speech:<key>"
WARM_UP_S = 30              # an engine model's untimed first call: the test's first 30 s

SENTENCE = ("Let's move the quarterly review to Thursday afternoon, and make sure the budget numbers "
            "are final before then. If anything changes, send me a message and I'll update the calendar.")

_SPEAK = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
    "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
    "$s.SetOutputToWaveFile($env:WM_BENCH_WAV, $f); $s.Speak($env:WM_BENCH_TEXT); $s.Dispose()"
)


# European Portuguese, with words Portugal and Brazil spell differently (económico/econômico,
# factos/fatos, contactos/contatos, António/Antônio), so the match shows which spelling a model writes.
PT_SENTENCE = ("Bom dia a todos. A reunião do conselho foi adiada para quinta-feira à tarde, por causa do "
               "relatório económico. O António vai apresentar os factos, e a equipa deve enviar os "
               "contactos até amanhã.")

# Windows' newer (OneCore) voices, e.g. "Microsoft Helia" for pt-PT, only exist through WinRT.
_SPEAK_ONECORE = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $k = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $k.Wait(-1) | Out-Null; $k.Result }
$voice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object { $_.Language -eq $env:WM_BENCH_LANG } | Select-Object -First 1
if (-not $voice) { exit 3 }
$s = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer; $s.Voice = $voice
$st = Await ($s.SynthesizeTextToStreamAsync($env:WM_BENCH_TEXT)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$r = New-Object Windows.Storage.Streams.DataReader($st.GetInputStreamAt(0)); $n = [uint32]$st.Size
$null = Await ($r.LoadAsync($n)) ([uint32]); $b = New-Object byte[] $n; $r.ReadBytes($b)
[IO.File]::WriteAllBytes($env:WM_BENCH_WAV, $b)
"""


def synthesize(dest: Path, text: str = SENTENCE) -> Path:
    """Speak `text` with the default Windows voice into a 16 kHz mono wav."""
    import os
    subprocess.run(["powershell", "-NoProfile", "-Command", _SPEAK], check=True, capture_output=True,
                   timeout=60, creationflags=NO_WINDOW, env={**os.environ, "WM_BENCH_WAV": str(dest), "WM_BENCH_TEXT": text})
    return dest


def synthesize_onecore(dest: Path, text: str, lang: str) -> Optional[Path]:
    """Speak `text` with an installed Windows voice for `lang` (e.g. "pt-PT"); None if there isn't one."""
    import os
    r = subprocess.run(["powershell", "-NoProfile", "-Command", _SPEAK_ONECORE], capture_output=True, timeout=60, creationflags=NO_WINDOW,
                       env={**os.environ, "WM_BENCH_WAV": str(dest), "WM_BENCH_TEXT": text, "WM_BENCH_LANG": lang})
    return dest if r.returncode == 0 and dest.exists() else None


# --- the score: word error rate ----------------------------------------------------------------

@lru_cache(maxsize=1)
def _english():
    """Whisper's own English text normaliser, as it ships in transformers. Its British/American
    spelling list comes from a file that isn't installed, so it is given none: spelling counts."""
    from transformers.models.whisper.english_normalizer import EnglishTextNormalizer
    return EnglishTextNormalizer({})


def tidy(text: str, language: Optional[str]) -> list[str]:
    """`text` as the words that are compared, the same way for what was said and what was heard.
    Capitals and punctuation never count. English (Whisper's normaliser) also writes numbers as
    digits ("twenty-five" and "25" are one word), expands contractions ("won't" is "will not"),
    titles ("Mr" is "mister"), drops accents, fillers ("um", "uh", "hmm") and anything in brackets
    or parentheses. Other languages: lower-case words with their accents."""
    text = unicodedata.normalize("NFC", text).replace("’", "'").replace("‘", "'")
    if (language or "").split("-")[0] == "en":
        return _english()(text).split()
    return [w for w in (m.strip("'") for m in re.findall(r"[\w']+", text.lower())) if w]


def _edits(said: list[str], heard: list[str]) -> int:
    """The fewest words substituted, left out or added that turn `said` into `heard` (word-level
    edit distance), bit-parallel (Myers / Hyyro), so an hour of speech is scored in a moment."""
    if not said:
        return len(heard)
    m = len(said)
    full, top = (1 << m) - 1, 1 << (m - 1)
    peq: dict[str, int] = {}
    for i, w in enumerate(said):
        peq[w] = peq.get(w, 0) | (1 << i)
    pv, mv, score = full, 0, m
    for w in heard:
        eq = peq.get(w, 0)
        xv = eq | mv
        xh = (((eq & pv) + pv) ^ pv) | eq
        ph = mv | (~(xh | pv) & full)
        mh = pv & xh
        score += 1 if ph & top else -1 if mh & top else 0
        ph = ((ph << 1) | 1) & full
        mh = (mh << 1) & full
        pv = mh | (~(xv | ph) & full)
        mv = ph & xv
    return score


def word_error_rate(heard: str, said: str, language: Optional[str] = "en") -> float:
    """(words substituted + left out + added) / words said, after both are tidied (see tidy).
    0 is perfect; it can go above 1 when a model adds many words."""
    ref = tidy(said, language)
    return _edits(ref, tidy(heard, language)) / max(len(ref), 1)


def rank(row: dict) -> tuple:
    """The default order of a test's rows: the fewest word errors first, then the fastest."""
    return row["wer"], -row["speed_x"]


# --- the tests ---------------------------------------------------------------------------------

# The built-in English recording ships here: english.txt (exactly what is said, UTF-8) and the audio
# as english.wav, .flac, .mp3, .m4a, .ogg or .opus. Until both are there, the Windows voice reads SENTENCE.
RECORDING_DIR = Path(__file__).resolve().parent / "benchmark_recording"
RECORDING_FORMATS = (".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus")
_VARIANT_NAMES = {"pt-PT": "Portuguese (Portugal)", "pt-BR": "Portuguese (Brazil)"}


def builtin_recording() -> Optional[tuple[Path, str]]:
    """(audio, what is said) of the English recording in RECORDING_DIR; None while either is missing
    or the text is empty."""
    try:
        said = (RECORDING_DIR / "english.txt").read_text("utf-8-sig").strip()
    except (OSError, ValueError):          # missing, unreadable, or not UTF-8 text
        return None
    audio = next((p for p in (RECORDING_DIR / f"english{x}" for x in RECORDING_FORMATS) if p.is_file()), None)
    return (audio, said) if audio and said else None


def language_name(code: Optional[str]) -> Optional[str]:
    return _VARIANT_NAMES.get(code) or modelstore.LANG_NAMES.get(code, code) if code else None


def _engine(name: str) -> Optional[dict]:
    """A model beside Whisper's catalogue entry; None for a Whisper model."""
    return modelstore.ENGINE_MODELS.get(name[len(SPEECH):]) if name.startswith(SPEECH) else None


def label(name: str) -> str:
    """A model's name as the Models page shows it: "Whisper large-v3", "Parakeet Ultra"."""
    e = _engine(name)
    return e["label"] if e else modelstore.whisper_entry(name).name


def downloaded() -> list[str]:
    """Every downloaded speech model, Whisper's first, in the catalogue's order."""
    return ([n for n in modelstore.WHISPER_MODELS if modelstore.is_installed(modelstore.whisper_entry(n))]
            + [SPEECH + k for k in modelstore.ENGINE_MODELS if modelstore.is_installed(modelstore.speech_entry(k))])


def _models_for(code: str, names: list[str]) -> list[str]:
    """The models a test in language `code` runs on. Whisper: for English, every one except those
    made for one other language; for another language, those not English-only (a one-language model
    only for its own language). A model beside Whisper: the languages its catalogue entry lists (so
    Granite never runs the Portuguese test, and Canary 180M Flash only English, German, Spanish and
    French)."""
    W = modelstore.WHISPER_MODELS
    base = code.split("-")[0]

    def fits(n: str) -> bool:
        e = _engine(n)
        if e:
            return base in e["languages"]
        if base == "en":
            return "for_language" not in W.get(n, {})
        return not modelstore.english_only(n) and W.get(n, {}).get("for_language") in (None, code)
    return [n for n in names if fits(n)]


def _test(label: str, source: str, said: str, audio, code: Optional[str], models: Optional[list[str]]) -> dict:
    """One test: "about" is what the answer and the history say of it ("source": "recording" or
    "voice" for the built-in ones, "own" for the person's recording)."""
    t = {"about": {"test": label, "source": source, "said": said}, "audio": audio}
    _set_language(t, code, models)
    return t


def _set_language(t: dict, code: Optional[str], models: Optional[list[str]], names: list[str] = (), **note) -> None:
    whisper = modelstore.LANGUAGE_VARIANTS.get(code, code)
    t.update(lang=whisper, models=models, ref=tidy(t["about"]["said"], whisper) if code else None)
    t["about"].update(language=code, language_name=language_name(code), **note)
    if models is not None and names:
        t["about"]["left_out"] = [n for n in names if n not in models]


def _tests(tmp: Path, names: list[str]) -> list[dict]:
    """The built-in tests. English: the recording in RECORDING_DIR, else SENTENCE read by the Windows
    voice. European Portuguese runs only when a European Portuguese model is downloaded and a pt-PT
    voice exists."""
    import whisperx
    W = modelstore.WHISPER_MODELS
    english = _models_for("en", names)
    builtin = builtin_recording()
    if builtin:
        tests = [_test("English", "recording", builtin[1], whisperx.load_audio(str(builtin[0])), "en", english)]
    else:
        tests = [_test("English", "voice", SENTENCE, whisperx.load_audio(str(synthesize(tmp / "en.wav"))), "en", english)]
    if any(W.get(n, {}).get("for_language") == "pt-PT" for n in names):
        wav = synthesize_onecore(tmp / "pt.wav", PT_SENTENCE, "pt-PT")
        if wav:
            tests.append(_test("European Portuguese", "voice", PT_SENTENCE, whisperx.load_audio(str(wav)), "pt-PT",
                               _models_for("pt-PT", names)))
    return tests


def _own_test(tmp: Path, rec: dict, names: list[str]) -> dict:
    """The person's recording (see modelstore.bench_recording), its track read into memory."""
    import whisperx
    from .extract import extract_track
    path = Path(rec["path"])
    audio = whisperx.load_audio(str(extract_track(path, rec.get("track", 0), tmp / "own.wav")))
    t = _test(path.name, "own", rec["text"], audio, None, None)
    t["about"].update(file=path.name, path=str(path), track=rec.get("track", 0) + 1)
    if rec.get("language"):
        _set_language(t, rec["language"], _models_for(rec["language"], names), names)
    return t


def warm_up(names: list[str], test: dict) -> None:
    """Load the smallest Whisper model of `names` and transcribe `test` with it (its first 30 s),
    untimed. The first model a server loads and runs pays the GPU's one-time start-up: on a 3080 Ti
    (2026-12-03), large-v3 went first after a start and took 7.6 s to load, at 8x real time; on the
    next run 3.1 s, at 17x. The first model timed then compares with the rest. With no Whisper model
    in `names`, the voice detection the models beside Whisper use runs on it instead, which pays that
    start-up in the server (each of those models also gets its own warm-up, see run)."""
    whisper = [n for n in names if not _engine(n)]
    try:
        if whisper:
            smallest = min(whisper, key=lambda n: modelstore.WHISPER_MODELS.get(n, {}).get("size_mb", 0))
            _transcribe_counted(_load_model(smallest, COMPUTE_TYPE, DEVICE), test["audio"][:16000 * WARM_UP_S],
                                batch_size=BATCH_SIZE, language=test["lang"])
        else:
            _cut_pieces(test["audio"][:16000 * WARM_UP_S], DEVICE)
    finally:
        unload_models()


def _can_detect(name: str) -> bool:
    """Whether a model can tell the language: a Whisper model, not English-only, not made for one
    language. Detection for the person's recording stays with Whisper, as in a transcription."""
    return (not _engine(name) and not modelstore.english_only(name)
            and "for_language" not in modelstore.WHISPER_MODELS.get(name, {}))


# --- graphics memory ---------------------------------------------------------------------------

SAMPLE_S = 0.02     # 50 reads a second: a rise that lasts 0.1 s is read about five times


def _process_used_mb() -> Optional[float]:
    """The graphics memory this process (the server, which runs the model) holds, in MB (1,000,000
    bytes, like the Models page's sizes): Windows' "GPU Process Memory" counter, read by
    transcribe.gpu_memory_mb() in MiB and converted (1 MiB = 1.048576 MB). It counts only this
    process, so other programs on the card don't change it, whether the card has room or is nearly
    full. Until 2026-12-05 the Benchmark read the card's used memory with torch.cuda.mem_get_info()
    instead, which counted other programs too once the card was nearly full (large-v3 read 9,388 MB
    instead of 4,547 with another program holding 4 GB). None without a CUDA card or where the
    counter can't be read."""
    if not _has_cuda():
        return None
    mib = gpu_memory_mb()
    return None if mib is None else mib * 1.048576


def _worker_used_mb(pid: int) -> Optional[float]:
    """The graphics memory the engine worker `pid` holds on the card, in MB (1,000,000 bytes): the
    same Windows counter as _process_used_mb, for that process. None where it can't be read."""
    from .engine_worker import _pdh_sum
    if os.name != "nt":
        return None
    try:
        b = _pdh_sum(f"\\GPU Process Memory(pid_{pid}_*)\\Dedicated Usage")
    except Exception:
        return None
    return None if b is None else b / 1e6


@lru_cache(maxsize=1)
def _has_cuda() -> bool:
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


class _PeakMemory:
    """How far the graphics memory of the process that runs the model rises above where it is when
    this starts: the server's (see _process_used_mb) for a Whisper model, or `read` (the engine
    worker's, see _worker_used_mb). A small thread reads it every SAMPLE_S (one counter read takes
    about 0.07 ms with a model loaded, under 0.2 ms at most (2026-12-05), so the timings it runs
    beside stay as they were). Other programs' memory doesn't count, and a rise shorter than SAMPLE_S
    can be missed."""

    def __init__(self, read: Optional[Callable[[], Optional[float]]] = None):
        self._get = read or _process_used_mb
        self.base = self._get()
        self.peak = self.base
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        if self.base is not None:
            self._thread = threading.Thread(target=self._run, name="bench-gpu-memory", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(SAMPLE_S):
            self._read()

    def _read(self) -> None:
        used = self._get()
        if used is not None:
            with self._lock:
                self.peak = max(self.peak, used)

    def rise(self) -> Optional[int]:
        """The highest reading so far above the first one, in whole MB; None without a card."""
        if self.base is None:
            return None
        self._read()
        with self._lock:
            return max(round(self.peak - self.base), 0)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()


# --- the run -----------------------------------------------------------------------------------

@contextlib.contextmanager
def _own_folder():
    """A folder in the working folder for one Benchmark, deleted when it ends."""
    tmp = make_dir("wm_bench_")
    try:
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(progress: Callable[[float, str], None], names: Optional[list[str]] = None,
        results: Optional[list] = None, recording: Optional[dict] = None, info: Optional[dict] = None) -> list[dict]:
    """Benchmark each downloaded speech model (or `names`) on each test it can handle.
    `progress` is the job's checkpoint, so Pause/Cancel take effect between models (Cancel also
    during a transcription), and at once while it waits for another run to finish with the GPU.
    `results`: a list to fill as each model is timed, so a run that is canceled or fails part-way
    still has what it measured. `recording`: the person's own recording to test as well (see
    modelstore.bench_recording). `info`: a dict filled with "tests" (what each test is: its text,
    language, source) and "notes" (sentences for the person), kept like `results`."""
    names = names or downloaded()
    info = {} if info is None else info
    notes = info.setdefault("notes", [])
    own = None
    with _own_folder() as tmp:
        # Steps: the preparation and the warm-up have no share of the bar, so they start the first
        # model's step; each model is a step (a wait for another run holds the bar).
        first_end = 1 / max(len(names), 1)
        progress(0.0, "Preparing the tests", first_end)
        tests = _tests(Path(tmp), names)
        if recording:
            name = Path(recording["path"]).name
            if not Path(recording["path"]).is_file():
                notes.append(f"{name} wasn't tested: it is no longer at {Path(recording['path']).parent}.")
            else:
                progress(0.0, f"Reading {name}", first_end)
                try:
                    own = _own_test(Path(tmp), recording, names)
                except Exception as e:             # changed or damaged since it was chosen
                    notes.append(f"{name} wasn't tested: its audio couldn't be read ({e}).")
                if own:
                    tests.append(own)
    info["tests"] = [t["about"] for t in tests]
    # Auto-detect listens once per run, with the first model that can tell languages apart, which
    # then goes first; when the card has no room for that one, the next that can takes over. With none
    # downloaded (only English-only models), the recording counts as English.
    detector = None
    if own and own["models"] is None:
        detector = next((n for n in names if _can_detect(n)), None)
        if detector:
            names = [detector] + [n for n in names if n != detector]
        else:
            _set_language(own, "en", _models_for("en", names), names, assumed=True)
    results = [] if results is None else results
    warming = "Warming up the GPU"
    progress(0.0, warming, 1 / max(len(names), 1))
    with chunk_progress(lambda f, waiting=False, detected=None: progress(
            0.0, "Waiting for the current transcription to finish" if waiting else warming,
            0.0 if waiting else 1 / max(len(names), 1))), _gpu_turn():
        warm_up(names, tests[0])
    for i, name in enumerate(names):
        step = f"Benchmarking {label(name)} ({i + 1}/{len(names)})"
        progress(i / len(names), step, (i + 1) / len(names))   # outside the GPU turn: a pause lands here, between models
        # One run at a time on the shared models (and fair timings), taken per model: a pause between
        # models then parks without the turn. While another run has it, say so; that report is a
        # checkpoint too, so Pause and Cancel take effect at once. Each chunk transcribed reports too,
        # so the bar moves during a long recording and Cancel stops it there.
        report = (lambda f, waiting=False, detected=None, i=i, step=step: progress(
            (i + f) / len(names), "Waiting for the current transcription to finish" if waiting else step,
            (i + f) / len(names) if waiting else (i + 1) / len(names)))
        memory = None
        with chunk_progress(report), _gpu_turn():
            if _engine(name):
                try:
                    unload_models()               # every model starts unloaded, a worker left by a run too
                    _run_engine(name, tests, report, results)
                except engines.EngineMemoryError as e:   # refused for memory: the next model still runs
                    _not_timed(info, name, e)
                finally:
                    unload_models()               # ends the worker: all its memory freed
                continue
            try:
                # Every model starts unloaded, and its load time is its weights read onto the GPU
                # (and the rest of the pipeline, its voice detection, built as on every load).
                # The first load of a model since the server started also builds its object (kept
                # in transcribe._kept, with its tokenizer, read from its files on disk),
                # so a model not built yet is built here first, untimed, and unloaded again.
                if not model_built(name, COMPUTE_TYPE, DEVICE):
                    _load_model(name, COMPUTE_TYPE, DEVICE)
                    report(0.0)                   # a checkpoint: a Cancel lands before the timed load
                unload_models()
                # Its graphics memory: the most the server's use rises above this point while it loads
                # and runs all its tests, one figure per model on each of its rows. Memory the speech
                # engine keeps after one test stays in use for the next, so a per-test figure would
                # not be that test's own.
                memory = _PeakMemory()
                t0 = time.perf_counter()
                model = _load_model(name, COMPUTE_TYPE, DEVICE)
                load_s = time.perf_counter() - t0
                if name == detector:
                    progress(i / len(names), f"Detecting the language of {own['about']['test']}", (i + 1) / len(names))
                    probs = language_probs(model, own["audio"])
                    code = choose_language(probs, modelstore.my_languages())
                    sure = round(probs[code], 3)
                    if code == "pt" and modelstore.pt_default():
                        code = modelstore.pt_default()
                    _set_language(own, code, _models_for(code, names), names, detected=sure)
                mine = [t for t in tests if name in t["models"]]
                rows = []
                for k, t in enumerate(mine):
                    t1 = time.perf_counter()
                    out = _transcribe_counted(model, t["audio"], k / len(mine), (k + 1) / len(mine),
                                              batch_size=BATCH_SIZE, language=t["lang"])
                    t2 = time.perf_counter()
                    heard = " ".join(s["text"].strip() for s in out["segments"])
                    audio_s = len(t["audio"]) / 16000
                    rows.append({"test": t["about"]["test"], "model": name, "device": "gpu", "load_s": round(load_s, 2),
                                    "transcribe_s": round(t2 - t1, 2), "audio_s": round(audio_s, 1),
                                    "speed_x": round(audio_s / max(t2 - t1, 1e-6), 1), "gpu_mb": memory.rise(),
                                    "wer": round(_edits(t["ref"], tidy(heard, t["lang"])) / max(len(t["ref"]), 1), 4),
                                    "heard": heard})
                    results.append(rows[-1])
                peak = memory.rise()
                for r in rows:                    # the model's figure so far on each row as it is added
                    r["gpu_mb"] = peak
            except RuntimeError as e:                 # CUDA out of memory: the next model still runs
                if "out of memory" not in str(e).lower():
                    raise
                _not_timed(info, name, e)
                if name == detector and own["models"] is None:
                    # It never got to listen: the next model that can tell a language goes next and does.
                    detector = next((n for n in names[i + 1:] if _can_detect(n)), None)
                    if detector:
                        names.remove(detector)
                        names.insert(i + 1, detector)
                    else:
                        tests = [t for t in tests if t is not own]
                        info["tests"] = [t["about"] for t in tests]
                        notes.append(f"{own['about']['test']} wasn't tested: no model that can detect a language fitted "
                                     "on the graphics card. Choose the recording's language to test it.")
            finally:
                if memory:
                    memory.stop()
                model = None
                unload_models()                   # leave VRAM free; the chosen model loads on the next run
    return results


def _not_timed(info: dict, name: str, error: Exception) -> None:
    """A model the card had no room for: said in the notes and listed in "skipped" ({"model",
    "error"}), and the run goes on with the next model. Any other error still stops the run."""
    info.setdefault("notes", []).append(f"{label(name)} wasn't timed: {error}")
    info.setdefault("skipped", []).append({"model": name, "error": str(error)})


def _run_engine(name: str, tests: list[dict], report: Callable, results: list) -> None:
    """Time model `name` beside Whisper on its tests, in a new engine worker (nothing else is loaded).
    The worker's start (Python, the engine, the graphics device; about 0.5 s) is left out, like a
    Whisper model's untimed first build: load_s is the model loaded into the running worker, and the
    voice detection set up, as a Whisper model's load sets up its own. Then an untimed warm-up on the
    first 30 s of its first test, because Vulkan builds its programs on a model's first call. Each
    test's transcribe_s covers the voice detection and the text, as a Whisper model's does.
    gpu_mb: how far the worker's own graphics memory rises above its level once started, before the
    model loads (0 MiB on a 3080 Ti, 2026-12-05), at its peak while it loads and runs; one figure per
    model, like Whisper's. A model on the processor (Phonon) has none: its rows say device
    "processor" and gpu_mb null."""
    meta = _engine(name)
    on_gpu = meta["device"] == "gpu"
    mine = [t for t in tests if name in t["models"]]
    box: dict = {}

    def started(worker) -> None:                  # the worker is up; its model loads next
        if on_gpu:
            box["memory"] = _PeakMemory(lambda: _worker_used_mb(worker.pid))
        box["t0"] = time.perf_counter()
    try:
        engines.load_model(name[len(SPEECH):], started=started)
        _load_vad(DEVICE)
        load_s = time.perf_counter() - box["t0"]
        model = engines.loaded()
        report(0.0)                               # a checkpoint: a Cancel lands before the warm-up
        if mine:
            t = mine[0]
            model.transcribe(_cut_pieces(t["audio"][:16000 * WARM_UP_S], DEVICE), t["lang"])
        rows = []
        for k, t in enumerate(mine):
            t1 = time.perf_counter()
            out = model.transcribe(_cut_pieces(t["audio"], DEVICE), t["lang"],
                                   progress=lambda f, k=k: report((k + f) / len(mine)))
            t2 = time.perf_counter()
            heard = " ".join(s["text"].strip() for s in out["segments"])
            audio_s = len(t["audio"]) / 16000
            memory = box.get("memory")
            rows.append({"test": t["about"]["test"], "model": name, "device": meta["device"],
                         "load_s": round(load_s, 2), "transcribe_s": round(t2 - t1, 2), "audio_s": round(audio_s, 1),
                         "speed_x": round(audio_s / max(t2 - t1, 1e-6), 1),
                         "gpu_mb": memory.rise() if memory else None,
                         "wer": round(_edits(t["ref"], tidy(heard, t["lang"])) / max(len(t["ref"]), 1), 4),
                         "heard": heard})
            results.append(rows[-1])
        if box.get("memory"):
            peak = box["memory"].rise()
            for r in rows:
                r["gpu_mb"] = peak
    finally:
        if box.get("memory"):
            box["memory"].stop()


# --- the history: every run that timed a model, kept on disk -----------------------------------

HISTORY_VERSION = 1
_RUN_ID = re.compile(r"[0-9a-f]{32}")


def history_dir() -> Path:
    """Beside the app's settings: not in the upload folder (cleared at every start) or the cache
    (Clear cache), so nothing but Remove takes a run away."""
    return modelstore.SETTINGS_FILE.parent / "benchmark_history"


def _readable(run) -> bool:
    return (isinstance(run, dict) and run.get("version") == HISTORY_VERSION and isinstance(run.get("id"), str)
            and isinstance(run.get("tests"), list) and isinstance(run.get("results"), list))


def keep(run: dict) -> None:
    """Write a finished run ({"id", "date", "status", ...}) to the history, one file per run."""
    folder = history_dir()
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{run['id']}.json.part"
    part.write_text(json.dumps({"version": HISTORY_VERSION, **run}, ensure_ascii=False), "utf-8")
    os.replace(part, folder / f"{run['id']}.json")


def kept(run_id: str) -> Optional[dict]:
    """A run in the history by its id; None when there is none. A file that can't be read (damaged,
    or written by a newer version of the app) is a ValueError that says so."""
    path = history_dir() / f"{run_id}.json"
    if not _RUN_ID.fullmatch(run_id) or not path.is_file():
        return None
    try:
        run = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        run = None
    if not _readable(run):
        raise ValueError(f"the history's file for {run_id} can't be read: it is damaged, or from a newer "
                         "version of the app")
    run.setdefault("skipped", [])            # kept before 2026-12-06: none listed
    for row in run["results"]:               # kept before 2026-12-05: no graphics memory measured
        if isinstance(row, dict):
            row.setdefault("gpu_mb", None)
    return run


def summary(run: dict) -> dict:
    """What the history list shows of a run: when, what was tested, how many models, the best one
    (on the person's recording when there was one, else on the first test that timed a model) and
    how many models share its word error rate on that test ("tied", 1 when no other model does: the
    best is then only the fastest of them)."""
    tests = run["tests"]
    own = next((t for t in tests if t.get("source") == "own"), None)
    best = tied = None
    for t in sorted(tests, key=lambda t: t.get("source") != "own"):
        rows = sorted((r for r in run["results"] if r.get("test") == t.get("test")), key=rank)
        if rows:
            best = {"test": t["test"], "model": rows[0]["model"], "wer": rows[0]["wer"]}
            tied = sum(r["wer"] == best["wer"] for r in rows)
            break
    return {"id": run["id"], "date": run.get("date"), "status": run.get("status"), "elapsed_s": run.get("elapsed_s"),
            "tests": [t.get("test") for t in tests],
            "recording": {"file": own.get("file"), "path": own.get("path")} if own else None,
            "models": len({r.get("model") for r in run["results"]}), "best": best, "tied": tied}


def history() -> tuple[list[dict], list[str]]:
    """(summaries of the kept runs, newest first; the ids of files that can't be read and are left out)."""
    runs, unreadable = [], []
    folder = history_dir()
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            run = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            run = None
        if _readable(run):
            try:
                runs.append(summary(run))
                continue
            except (KeyError, TypeError, AttributeError):   # rows missing a field
                pass
        unreadable.append(path.stem)
    runs.sort(key=lambda r: str(r["date"]), reverse=True)
    return runs, unreadable


def forget(run_id: str) -> bool:
    """Remove a run from the history (a file that can't be read too). False when there is none."""
    path = history_dir() / f"{run_id}.json"
    if not _RUN_ID.fullmatch(run_id) or not path.is_file():
        return False
    path.unlink()
    return True


def now_iso(ts: Optional[float] = None) -> str:
    """A moment as the history keeps it: local time with its offset, to the second."""
    return datetime.fromtimestamp(ts or time.time()).astimezone().isoformat(timespec="seconds")
