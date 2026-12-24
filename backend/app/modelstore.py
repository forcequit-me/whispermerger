"""Model catalog + downloads (Models tab, FR model management).

Three kinds of model:
  whisper:<name>  the speech-to-text model (faster-whisper, from Hugging Face)
  speech:<key>    a speech-to-text model beside Whisper, run by another engine (transcribe.cpp, or
                  the fermion-research package for Phonon); ENGINE_MODELS
  align:<lang>    the per-language word-timing model (wav2vec2, from Hugging Face or, for five
                  languages, torchaudio's server)

Files land in the same places the libraries already look (the Hugging Face cache, torch hub's
checkpoints folder), so models downloaded before this existed count as installed and loading code
is unchanged. Each download runs as a subprocess (app.fetch) that this module can kill at once for
Cancel, restarts when it stalls, and resumes from the partial file either way.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import NO_WINDOW, fetch, serverlog
from .cache import read_whole, write_whole
from .leftovers import NoWorkingFolder, new_file

BACKEND_DIR = Path(__file__).resolve().parent.parent
STALL_SECONDS = 90         # no new bytes for this long = dropped connection; restart and resume
MAX_STALLS = 4             # give up after this many attempts in a row that gained nothing
SPEED_SECONDS = 20         # the speed shown is the average over this long: a slow line brings 1 MB at a time
MAX_PARALLEL = 2           # downloads at once; the rest wait as "queued" so each gets real bandwidth
_ASK_SECONDS = 10          # for an answer to the first request (huggingface_hub sets no limit on it), per server address

# Word-timing models for languages WhisperX has no default for (wav2vec2 CTC, character vocab).
EXTRA_ALIGN_MODELS = {
    "sv": "KBLab/wav2vec2-large-voxrex-swedish",   # National Library of Sweden, CC0
}

# The speech models offered in the Models tab. Sizes are the download in MB (measured 2026-11);
# speed/accuracy are rough tiers, the Benchmark gives real numbers on this machine.
WHISPER_MODELS = {
    # multilingual
    "large-v3":          dict(size_mb=3091, accuracy="best", speed="slowest", languages="99 languages"),
    "large-v2":          dict(size_mb=3090, accuracy="best (previous)", speed="slowest", languages="99 languages"),
    "large-v3-turbo":    dict(size_mb=1622, accuracy="near large-v3", speed="fast", languages="99 languages"),
    "medium":            dict(size_mb=1531, accuracy="good", speed="medium", languages="99 languages"),
    "small":             dict(size_mb=486, accuracy="fair", speed="fast", languages="99 languages"),
    "base":              dict(size_mb=148, accuracy="rough", speed="very fast", languages="99 languages"),
    "tiny":              dict(size_mb=78, accuracy="roughest", speed="fastest", languages="99 languages"),
    # English only
    "distil-large-v3.5": dict(size_mb=1516, accuracy="near large-v3", speed="fastest", languages="English only"),
    "distil-large-v3":   dict(size_mb=1516, accuracy="near large-v3", speed="fastest", languages="English only"),
    "medium.en":         dict(size_mb=1530, accuracy="good", speed="medium", languages="English only"),
    "distil-medium.en":  dict(size_mb=792, accuracy="fair", speed="very fast", languages="English only"),
    "small.en":          dict(size_mb=486, accuracy="fair", speed="fast", languages="English only"),
    "distil-small.en":   dict(size_mb=336, accuracy="rough", speed="very fast", languages="English only"),
    "base.en":           dict(size_mb=148, accuracy="rough", speed="very fast", languages="English only"),
    "tiny.en":           dict(size_mb=78, accuracy="roughest", speed="fastest", languages="English only"),
    # one language: used for that language when chosen as the Portugal model (pt_model), never app-wide. CAMOES is INESC-ID's
    # large-v3 fine-tune on 425 h of European Portuguese (arXiv 2508.19721: 12.5% vs 19.2% WER);
    # these are community CTranslate2 conversions of it. License unstated by the authors. It writes
    # lowercase with almost no punctuation (so do the official weights; tested 2026-11). On three
    # European Portuguese talks it made more word errors than large-v3, but wrote Portugal's spelling
    # and words where large-v3 wrote Brazil's (2026-12-08).
    "camoes":            dict(size_mb=3092, accuracy="Portugal spelling and words, no punctuation", speed="slowest",
                              languages="Portuguese (Portugal)", for_language="pt-PT",
                              label="CAMÕES (European Portuguese)", repo="tigopt/CAMOES-whisper-asr-CT2"),
    "camoes-int8":       dict(size_mb=1564, accuracy="near CAMÕES, no punctuation", speed="slow",
                              languages="Portuguese (Portugal)", for_language="pt-PT",
                              label="CAMÕES compressed (European Portuguese)", compute_type="int8_float16",
                              repo="marquesafonso/camoes-faster-whisper-asr-int8"),
}
DEFAULT_WHISPER = "large-v3"

# Speech models beside Whisper, run by another engine. Each is one pinned file: a GGUF file is tied
# to the engine version, so the revision is the commit the try-out and the spike tested
# (wm-tryout/models/<model>/verified.json). Phonon-2.5 comes through its own package, which checks
# the download against its own pinned SHA-256; its revision is the one the try-out tested.
# Sizes are the file's size on Hugging Face (bytes / 1e6). `languages` is the engine's own list cut
# to the codes the app knows; Granite leaves out Portuguese (94% word errors on the try-out's
# Portuguese interviews) and Canary 180M Flash lists only English, German, Spanish and French.
# `needs_language`: the model must be told the language, or it writes another one.
_CC_BY = ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")
_APACHE = ("Apache 2.0", "https://www.apache.org/licenses/LICENSE-2.0")
_NVIDIA_OML = ("NVIDIA Open Model License",
               "https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/")
_EU25 = ["bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hr", "hu", "it", "lt", "lv", "mt",
         "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "uk"]
_QWEN3 = ["ar", "cs", "da", "de", "el", "en", "es", "fa", "fi", "fr", "hi", "hu", "id", "it", "ja", "ko",
          "mk", "ms", "nl", "pl", "pt", "ro", "ru", "sv", "th", "tr", "vi", "yue", "zh"]   # less "fil" (not a Whisper code)


def _gguf(label, repo, file, revision, size_mb, languages, needs_language, accuracy, speed, maker, licence):
    return dict(label=label, engine="transcribe.cpp", repo=f"handy-computer/{repo}", file=file,
                revision=revision, size_mb=size_mb, languages=languages, needs_language=needs_language,
                accuracy=accuracy, speed=speed, maker=maker, licence=licence[0], licence_url=licence[1],
                credit=f"{maker} · {licence[0]} · 8-bit conversion by handy-computer")


ENGINE_MODELS = {
    # several languages
    "parakeet-ultra": _gguf("Parakeet Ultra", "parakeet-ultra-gguf", "parakeet-ultra-Q8_0.gguf",
                            "a1539be1b849ea7463b88343e5277b373d0c4ea9", 740, _EU25, False,
                            "very good", "very fast", "Moondream, from NVIDIA Parakeet", _CC_BY),
    "cohere-transcribe": _gguf("Cohere Transcribe", "cohere-transcribe-03-2026-gguf",
                               "cohere-transcribe-03-2026-Q8_0.gguf", "7353b6040bdc1be9e5a3823d99d5fe12afe88264",
                               2411, ["ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt",
                                      "vi", "zh"], True, "best", "fast", "Cohere Labs", _APACHE),
    "canary-1b-v2": _gguf("Canary 1B v2", "canary-1b-v2-gguf", "canary-1b-v2-Q8_0.gguf",
                          "692af661b140183b60e44f55ad03c59e1e77d078", 1144, _EU25, True,
                          "very good", "very fast", "NVIDIA", _CC_BY),
    "canary-180m-flash": _gguf("Canary 180M Flash", "canary-180m-flash-gguf", "canary-180m-flash-Q8_0.gguf",
                               "8b01fc77ac169a0a05c5c0332bbfe54acf65c26f", 218, ["de", "en", "es", "fr"], True,
                               "good, but can drop stretches of busy, overlapping meeting speech", "fastest",
                               "NVIDIA", _CC_BY),
    "voxtral-mini-3b": _gguf("Voxtral Mini 3B", "Voxtral-Mini-3B-2507-gguf", "Voxtral-Mini-3B-2507-Q8_0.gguf",
                             "3d4e8e74a2ada47b400b2957575b2a9c058efe80", 5000,
                             ["de", "en", "es", "fr", "hi", "it", "nl", "pt"], False, "good", "medium",
                             "Mistral AI", _APACHE),
    "voxtral-realtime-4b": _gguf("Voxtral Realtime 4B", "Voxtral-Mini-4B-Realtime-2602-gguf",
                                 "Voxtral-Mini-4B-Realtime-2602-Q8_0.gguf", "7fd3d424fc558edca2c53808578b0541ef52a81a",
                                 4732, ["ar", "de", "en", "es", "fr", "hi", "it", "ja", "ko", "nl", "pt", "ru",
                                        "zh"], False, "good", "slow", "Mistral AI", _APACHE),
    "qwen3-asr-1.7b": _gguf("Qwen3-ASR 1.7B", "Qwen3-ASR-1.7B-gguf", "Qwen3-ASR-1.7B-Q8_0.gguf",
                            "0e0a596e3959c3f3f2ab7d443a5b6f0f4a4bba6f", 2185, _QWEN3, False,
                            "very good", "very fast", "Qwen", _APACHE),
    "qwen3-asr-0.6b": _gguf("Qwen3-ASR 0.6B", "Qwen3-ASR-0.6B-gguf", "Qwen3-ASR-0.6B-Q8_0.gguf",
                            "7e7c69a577fa2725dfedbe34b5e999336e30a19b", 850, _QWEN3, False,
                            "good", "very fast", "Qwen", _APACHE),
    "granite-4.1-2b": _gguf("Granite Speech 4.1 2B", "granite-speech-4.1-2b-gguf",
                            "granite-speech-4.1-2b-Q8_0.gguf", "6c6a92dfc36d2b9eda767ef2fb2320237672c4b6", 2560,
                            ["de", "en", "es", "fr", "ja"], False, "very good", "fast", "IBM", _APACHE),
    "phonon-2.5": dict(label="Phonon-2.5", engine="phonon", repo="FermionResearch/Phonon-2.5",
                       file="phonon-2.5.fsq", revision="2af4bb8ccceb66a8ce06c4081bb968f1802c1e58", size_mb=156,
                       languages=_EU25, needs_language=False, accuracy="very good", speed="medium",
                       maker="Fermion Research, from NVIDIA Parakeet", licence=_CC_BY[0], licence_url=_CC_BY[1],
                       credit=(f"Fermion Research, from NVIDIA Parakeet · {_CC_BY[0]} · "
                               "re-trained for 25 languages and compressed by Fermion Research"),
                       device="processor",
                       # the package's own names for it: profile key, and the folder it unpacks to
                       profile="five-value-25", unpack_dir="model_phonon25_f25x1_48k_int6",
                       # the room it asks for beside the download: the unpacked model, and 64 MiB to spare
                       unpack_bytes=177_871_642 + (64 << 20)),
    # English only
    "canary-qwen-2.5b": _gguf("Canary-Qwen 2.5B", "canary-qwen-2.5b-gguf", "canary-qwen-2.5b-Q8_0.gguf",
                              "a4480da236b7d99d7a12186868de021ef4ff5ced", 2798, ["en"], False,
                              "very good", "fast", "NVIDIA", _CC_BY),
    "parakeet-unified-en-0.6b": _gguf("Parakeet Unified English 0.6B", "parakeet-unified-en-0.6b-gguf",
                                      "parakeet-unified-en-0.6b-Q8_0.gguf", "843b1b175ace04f5a89d379c79e2518c0d065b25",
                                      731, ["en"], False, "very good", "fastest", "NVIDIA", _NVIDIA_OML),
}
# Graphics memory each model's worker process reached at batch 1, 4 and 8 (MiB, its own counter, its
# Vulkan start-up included), on 30 s pieces, the longest the app sends: the 2026-12-05 spike (S4).
# A smaller batch doesn't always need less: Cohere and both Qwen3 models need the most
# at 1. app.engines fits the batch from these. Phonon runs on the processor and has none.
# Canary-Qwen's batch-8 figure was measured in the app (2026-12-08): groups of 5 to 8 real pieces of
# 21 to 28 s reached 5,583 to 6,502 MiB, against 4,726 in the spike, more than MARGIN_GB above it.
_GPU_PEAK_MIB = {
    "parakeet-ultra": (882, 1287, 1845), "cohere-transcribe": (4410, 3988, 4171),
    "canary-1b-v2": (1716, 1818, 2024), "canary-180m-flash": (762, 827, 915),
    "voxtral-mini-3b": (5683, 6138, 7088), "voxtral-realtime-4b": (6263, 7068, 6923),
    "qwen3-asr-1.7b": (3936, 3183, 3668), "qwen3-asr-0.6b": (2826, 1893, 2368),
    "granite-4.1-2b": (3379, 3623, 3965), "canary-qwen-2.5b": (5588, 5500, 6502),
    "parakeet-unified-en-0.6b": (862, 1231, 1742),
}
for _key, _m in ENGINE_MODELS.items():
    _m["english_only"] = _m["languages"] == ["en"]
    _m.setdefault("device", "gpu")
    if _key in _GPU_PEAK_MIB:
        _m["gpu_peak_mib"] = dict(zip((1, 4, 8), _GPU_PEAK_MIB[_key]))

# App-wide settings that survive restarts (tmp/uploads is wiped at startup; this file isn't).
SETTINGS_FILE = BACKEND_DIR / "tmp" / "settings.json"


_saving = threading.Lock()


def _settings() -> dict:
    try:
        return json.loads(read_whole(SETTINGS_FILE))
    except (OSError, ValueError):
        return {}


@contextmanager
def _changing():
    """The settings, to change inside the block; saved when it ends. One change at a time, from reading
    them to saving them: two saved at the same moment would lose one of the two. A file that is there but
    can't be opened is an error here, not empty settings that would then replace it."""
    with _saving:
        try:
            settings = json.loads(read_whole(SETTINGS_FILE))
        except (FileNotFoundError, ValueError):
            settings = {}
        yield settings
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_whole(SETTINGS_FILE, json.dumps(settings, indent=2, ensure_ascii=False))


def active_whisper() -> str:
    """The speech model every run uses (chosen in the Models tab)."""
    name = _settings().get("whisper_model")
    return name if name in WHISPER_MODELS and "for_language" not in WHISPER_MODELS[name] else DEFAULT_WHISPER


def set_active_whisper(name: str) -> None:
    """Choose a Whisper model; this also clears a chosen model beside Whisper (speech_model)."""
    if name not in WHISPER_MODELS or "for_language" in WHISPER_MODELS[name]:
        raise ValueError(f"{name} can't be the app-wide speech model")
    with _changing() as settings:
        settings.update(whisper_model=name, speech_model=None)


def active_speech() -> str:
    """The id of the speech model every run uses: "speech:<key>" when a model beside Whisper is
    chosen (setting speech_model), else "whisper:<name>" (setting whisper_model)."""
    model_id = _settings().get("speech_model")
    if isinstance(model_id, str) and model_id.startswith("speech:") and model_id[7:] in ENGINE_MODELS:
        return model_id
    return f"whisper:{active_whisper()}"


def set_active_speech(model_id: str) -> None:
    """Choose a model beside Whisper ("speech:<key>"); whisper_model stays as it was."""
    kind, _, key = model_id.partition(":")
    if kind != "speech" or key not in ENGINE_MODELS:
        raise ValueError(f"{model_id} isn't a speech model beside Whisper")
    with _changing() as settings:
        settings["speech_model"] = model_id


# Dropdown language codes that Whisper itself doesn't have: variant -> Whisper's code. Results are
# labeled with the variant; European Portuguese is transcribed with the "Portugal model" (pt_model).
LANGUAGE_VARIANTS = {"pt-PT": "pt", "pt-BR": "pt"}

# The "Portugal model" setting: what writes European Portuguese. Whisper large-v3 by default: on three
# European Portuguese talks it made fewer word errors than CAMOES (6.8% against 9.7%, numbers written
# the same way) and punctuated as well as CAMOES with Portugal punctuation, in less time; CAMOES writes
# Portugal-only spelling and words better (owner's decision, 2026-12-08).
PT_MODELS = ("large-v3", "camoes")


def pt_model() -> str:
    """The "Portugal model" setting: "large-v3" (the default) or "camoes"."""
    v = _settings().get("pt_model")
    return v if v in PT_MODELS else PT_MODELS[0]


def set_pt_model(value: str) -> None:
    if value not in PT_MODELS:
        raise ValueError(f"the Portugal model is {' or '.join(PT_MODELS)}, not {value}")
    with _changing() as settings:
        settings["pt_model"] = value


def camoes_model() -> str:
    """The CAMOES model to use: the full one if it's on disk, else the compressed one if that is,
    else the full one (downloaded on first use)."""
    for name in ("camoes", "camoes-int8"):
        if is_installed(whisper_entry(name)):
            return name
    return "camoes"


def portugal_model() -> str:
    """The Whisper model that writes European Portuguese, as the Portugal model setting says:
    large-v3, or CAMOES (camoes_model)."""
    return camoes_model() if pt_model() == "camoes" else "large-v3"


def pt_default() -> Optional[str]:
    """What Auto-detect treats detected Portuguese as: "pt-PT", "pt-BR", or None (plain "pt")."""
    v = _settings().get("auto_portuguese")
    return v if v in LANGUAGE_VARIANTS else None


def set_pt_default(value: Optional[str]) -> None:
    if value is not None and value not in LANGUAGE_VARIANTS:
        raise ValueError(f"unknown Portuguese variant {value}")
    with _changing() as settings:
        settings["auto_portuguese"] = value


def my_languages() -> list[str]:
    """The languages this user's recordings are in, as Whisper codes ("en", "pt"); [] = not set.
    Auto-detect accepts a guess among them, wants one outside them to be sure, and asks before a
    big word-timing download for one outside them."""
    v = _settings().get("my_languages")
    return [c for c in v if isinstance(c, str)] if isinstance(v, list) else []


def set_my_languages(codes: list[str]) -> None:
    with _changing() as settings:
        settings["my_languages"] = sorted(set(codes))


def pt_punctuation() -> bool:
    """The stored "Portugal punctuation" setting: Portugal runs on CAMOES also transcribe with
    large-v3 and copy its capitalization and punctuation onto CAMOES's words (about 2x GPU time).
    Off = CAMOES alone. It does nothing while the Portugal model is large-v3: see punctuation_pass."""
    return bool(_settings().get("pt_punctuation", False))


def punctuation_pass() -> bool:
    """Whether a Portugal run adds large-v3's punctuation: the setting is on and CAMOES writes the
    words (large-v3 punctuates its own)."""
    return pt_punctuation() and pt_model() == "camoes"


def set_pt_punctuation(on: bool) -> None:
    with _changing() as settings:
        settings["pt_punctuation"] = bool(on)


def default_working_folder() -> Path:
    """.app-tmp in the app's folder; WM_WORK_DIR (tests, dev runs) replaces it and the setting."""
    return Path(os.environ.get("WM_WORK_DIR") or BACKEND_DIR.parent / ".app-tmp")


def working_folder() -> Path:
    """Where the app keeps its working files (app.leftovers.working_dir): the "Working folder"
    setting, or default_working_folder()."""
    v = _settings().get("working_folder")
    if os.environ.get("WM_WORK_DIR") or not (isinstance(v, str) and v):
        return default_working_folder()
    return Path(v)


def working_folders_before() -> list[str]:
    """Working folders used before the current one, whose left-overs a starting server still removes."""
    v = _settings().get("working_folders_before")
    return [p for p in v if isinstance(p, str)] if isinstance(v, list) else []


def set_working_folder(path: Optional[Path]) -> None:
    """Use `path` as the working folder (None: the default). The one used until now is remembered
    in working_folders_before."""
    with _changing() as settings:
        old, new = str(working_folder()), str(path or default_working_folder())
        before = [p for p in working_folders_before() if p != new] + ([old] if old != new else [])
        settings["working_folders_before"] = sorted(set(before))
        if path is None:
            settings.pop("working_folder", None)
        else:
            settings["working_folder"] = str(path)


def forget_working_folder_before(path: str) -> None:
    with _changing() as settings:
        settings["working_folders_before"] = [p for p in working_folders_before() if p != path]


def remove_fillers() -> bool:
    """Leave filler words ("um", "uh") out of what is shown and exported (app.fillers). Off by default;
    the stored transcripts keep every word either way."""
    return bool(_settings().get("remove_fillers", False))


def set_remove_fillers(on: bool) -> None:
    with _changing() as settings:
        settings["remove_fillers"] = bool(on)


def filler_words() -> dict:
    """The filler word lists the user changed, by language code; the others are app.fillers.DEFAULTS."""
    v = _settings().get("filler_words")
    return v if isinstance(v, dict) else {}


def set_filler_words(language: str, words: Optional[list[str]]) -> None:
    """Replace one language's filler word list; None puts back its default list."""
    with _changing() as settings:
        stored = {k: v for k, v in filler_words().items() if k != language}
        if words is not None:
            stored[language] = sorted(set(words))
        settings["filler_words"] = stored


def bench_recording() -> Optional[dict]:
    """The recording of their own a person benchmarks every model on, beside the built-in test:
    {"path", "track" (0-based among its audio tracks), "language" (None: detect it), "text" (what is
    said in it)}; None when none is set."""
    v = _settings().get("benchmark_recording")
    if not (isinstance(v, dict) and isinstance(v.get("path"), str) and isinstance(v.get("track", 0), int)):
        return None
    lang = v.get("language")
    return {"path": v["path"], "track": v.get("track", 0), "language": lang if isinstance(lang, str) else None,
            "text": v["text"] if isinstance(v.get("text"), str) else ""}


def set_bench_recording(value: Optional[dict]) -> None:
    """Remember the Benchmark's own recording (see bench_recording), or forget it with None."""
    with _changing() as settings:
        if value is None:
            settings.pop("benchmark_recording", None)
        else:
            settings["benchmark_recording"] = {k: value.get(k) for k in ("path", "track", "language", "text")}


def english_only(name: str) -> bool:
    return WHISPER_MODELS.get(name, {}).get("languages") == "English only"


# faster-whisper's own download filter, so we fetch exactly what it would.
_WHISPER_FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]
_ALIGN_FILES = ["config.json", "preprocessor_config.json", "vocab.json", "tokenizer_config.json",
                "special_tokens_map.json", "added_tokens.json"]

# torchaudio's five default alignment models: checkpoint file on download.pytorch.org.
_TORCHAUDIO_FILES = {
    "en": "wav2vec2_fairseq_base_ls960_asr_ls960.pth",
    "fr": "wav2vec2_voxpopuli_base_10k_asr_fr.pt",
    "de": "wav2vec2_voxpopuli_base_10k_asr_de.pt",
    "es": "wav2vec2_voxpopuli_base_10k_asr_es.pt",
    "it": "wav2vec2_voxpopuli_base_10k_asr_it.pt",
}
_TORCHAUDIO_URL = "https://download.pytorch.org/torchaudio/models/"

_ALIGN_SIZES_MB = {"vi": 380, "no": 3850, "nn": 3850, "ko": 1267, "zh": 1276, "ja": 1272}  # rest ~1262

LANG_NAMES = {
    "ar": "Arabic", "ca": "Catalan", "cs": "Czech", "da": "Danish", "de": "German", "el": "Greek",
    "en": "English", "es": "Spanish", "eu": "Basque", "fa": "Persian", "fi": "Finnish", "fr": "French",
    "gl": "Galician", "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian",
    "it": "Italian", "ja": "Japanese", "ka": "Georgian", "ko": "Korean", "lv": "Latvian",
    "ml": "Malayalam", "nl": "Dutch", "nn": "Norwegian Nynorsk", "no": "Norwegian", "pl": "Polish",
    "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sk": "Slovak", "sl": "Slovenian",
    "sv": "Swedish", "te": "Telugu", "tl": "Tagalog", "tr": "Turkish", "uk": "Ukrainian",
    "ur": "Urdu", "vi": "Vietnamese", "zh": "Chinese",
    # Whisper's other languages: not offered, but it can hear them.
    "af": "Afrikaans", "am": "Amharic", "as": "Assamese", "az": "Azerbaijani", "ba": "Bashkir",
    "be": "Belarusian", "bg": "Bulgarian", "bn": "Bengali", "bo": "Tibetan", "br": "Breton",
    "bs": "Bosnian", "cy": "Welsh", "et": "Estonian", "fo": "Faroese", "gu": "Gujarati", "ha": "Hausa",
    "haw": "Hawaiian", "ht": "Haitian Creole", "hy": "Armenian", "id": "Indonesian", "is": "Icelandic",
    "jw": "Javanese", "kk": "Kazakh", "km": "Khmer", "kn": "Kannada", "la": "Latin",
    "lb": "Luxembourgish", "ln": "Lingala", "lo": "Lao", "lt": "Lithuanian", "mg": "Malagasy",
    "mi": "Maori", "mk": "Macedonian", "mn": "Mongolian", "mr": "Marathi", "ms": "Malay",
    "mt": "Maltese", "my": "Burmese", "ne": "Nepali", "oc": "Occitan", "pa": "Punjabi", "ps": "Pashto",
    "sa": "Sanskrit", "sd": "Sindhi", "si": "Sinhala", "sn": "Shona", "so": "Somali", "sq": "Albanian",
    "sr": "Serbian", "su": "Sundanese", "sw": "Swahili", "ta": "Tamil", "tg": "Tajik", "th": "Thai",
    "tk": "Turkmen", "tt": "Tatar", "uz": "Uzbek", "yi": "Yiddish", "yo": "Yoruba", "yue": "Cantonese",
}
_VARIANT_NAMES = {"pt-PT": "Portuguese (Portugal)", "pt-BR": "Portuguese (Brazil)"}


def language_name(code: Optional[str]) -> Optional[str]:
    return _VARIANT_NAMES.get(code) or LANG_NAMES.get(code, code) if code else None


@dataclass
class ModelEntry:
    id: str                      # "whisper:large-v3" / "speech:parakeet-ultra" / "align:nl"
    kind: str                    # "whisper" | "speech" | "align"
    name: str                    # shown in the UI
    size_mb: int
    repo: str = ""               # Hugging Face repo, or "" for a URL download
    url: str = ""
    info: dict = field(default_factory=dict)   # accuracy / speed / languages for the UI
    file: str = ""               # speech: the one file to download
    revision: str = ""           # speech: the pinned commit (empty: the repo's current one)

    @property
    def dest(self) -> Path:      # URL downloads: where torchaudio looks for the checkpoint
        import torch.hub
        return Path(torch.hub.get_dir()) / "checkpoints" / self.url.rsplit("/", 1)[1]


def _whisper_repo(name: str) -> str:
    from faster_whisper.utils import _MODELS
    return _MODELS.get(name, name)


def whisper_entry(name: str) -> ModelEntry:
    meta = WHISPER_MODELS.get(name, dict(size_mb=0, accuracy="?", speed="?", languages="?"))
    return ModelEntry(f"whisper:{name}", "whisper", meta.get("label", f"Whisper {name}"), meta["size_mb"],
                      repo=meta.get("repo") or _whisper_repo(name), info=meta)


def model_path(name: str) -> str:
    """What to hand faster-whisper: its own short name, or our repo for a model it doesn't know."""
    return WHISPER_MODELS.get(name, {}).get("repo") or name


def align_entry(lang: str) -> Optional[ModelEntry]:
    """The word-timing model for a language code, or None if there isn't one."""
    from whisperx.alignment import DEFAULT_ALIGN_MODELS_HF
    name = f"{LANG_NAMES.get(lang, lang)} word timing"
    if lang in _TORCHAUDIO_FILES:
        return ModelEntry(f"align:{lang}", "align", name, 378, url=_TORCHAUDIO_URL + _TORCHAUDIO_FILES[lang],
                          info={"language": lang})
    repo = EXTRA_ALIGN_MODELS.get(lang) or DEFAULT_ALIGN_MODELS_HF.get(lang)
    if not repo:
        return None
    return ModelEntry(f"align:{lang}", "align", name, _ALIGN_SIZES_MB.get(lang, 1262), repo=repo,
                      info={"language": lang})


def speech_entry(key: str) -> ModelEntry:
    """A speech model beside Whisper (ENGINE_MODELS), id "speech:<key>"."""
    meta = ENGINE_MODELS[key]
    return ModelEntry(f"speech:{key}", "speech", meta["label"], meta["size_mb"], repo=meta["repo"],
                      info=meta, file=meta["file"], revision=meta["revision"])


def entries() -> list[ModelEntry]:
    from whisperx.alignment import DEFAULT_ALIGN_MODELS_HF
    langs = sorted(set(_TORCHAUDIO_FILES) | set(DEFAULT_ALIGN_MODELS_HF) | set(EXTRA_ALIGN_MODELS),
                   key=lambda c: LANG_NAMES.get(c, c))
    return ([whisper_entry(n) for n in WHISPER_MODELS] + [speech_entry(k) for k in ENGINE_MODELS]
            + [align_entry(c) for c in langs])


def get(model_id: str) -> Optional[ModelEntry]:
    kind, _, key = model_id.partition(":")
    if kind == "whisper":       # only the catalog: an id names files to download or delete
        return whisper_entry(key) if key in WHISPER_MODELS else None
    if kind == "speech":
        return speech_entry(key) if key in ENGINE_MODELS else None
    if kind == "align":
        return align_entry(key)
    return None


# --- on disk ---------------------------------------------------------------------------

def _cached(repo: str, filename: str, revision: Optional[str] = None) -> bool:
    from huggingface_hub import try_to_load_from_cache
    return isinstance(try_to_load_from_cache(repo, filename, revision=revision or None), str)


def fermion_dir() -> Path:
    """Where Phonon downloads and unpacks (the package's FERMION_CACHE_DIR): a "fermion" folder
    beside the Hugging Face cache, so on the drive disk_free measures."""
    from huggingface_hub.constants import HF_HUB_CACHE
    return Path(HF_HUB_CACHE).parent / "fermion"


def _phonon_dir(e: ModelEntry) -> Path:
    """The unpacked model folder, as the package names it (fermion._speech.fetch.profile_dir)."""
    return fermion_dir() / "speech" / e.repo.replace("/", "__") / e.info["unpack_dir"]


def _download_dir(e: ModelEntry) -> Path:
    """The Hugging Face style folder a model's download lands in (blobs, snapshots)."""
    if e.info.get("engine") == "phonon":
        return fermion_dir() / f"models--{e.repo.replace('/', '--')}"
    return _repo_dir(e.repo)


def is_installed(e: ModelEntry) -> bool:
    if e.url:
        return e.dest.exists()
    if e.kind == "speech":
        if e.info["engine"] == "phonon":     # the package's own test: both files of a complete unpack
            d = _phonon_dir(e)
            return (d / "config.json").is_file() and (d / "packed_manifest.json").is_file()
        return _cached(e.repo, e.file, e.revision)
    if e.kind == "whisper":
        # Every conversion has one of the two vocabulary files, and none loads without it.
        return (_cached(e.repo, "config.json") and _cached(e.repo, "model.bin")
                and (_cached(e.repo, "vocabulary.txt") or _cached(e.repo, "vocabulary.json")))
    return (_cached(e.repo, "config.json") and _cached(e.repo, "vocab.json")
            and (_cached(e.repo, "model.safetensors") or _cached(e.repo, "pytorch_model.bin")))


def local_dir(e: ModelEntry) -> Optional[str]:
    """The folder holding a downloaded Hugging Face model's files, or None if it isn't downloaded.
    Loading from it reads only local files: by its repo name, the libraries first ask Hugging Face
    online which revision is current (one request per load, 0.15 to 0.95 s, 2026-12-05)."""
    if e.url or not is_installed(e):
        return None
    from huggingface_hub import try_to_load_from_cache
    return str(Path(try_to_load_from_cache(e.repo, "config.json")).parent)


def _repo_dir(repo: str) -> Path:
    from huggingface_hub.constants import HF_HUB_CACHE
    return Path(HF_HUB_CACHE) / f"models--{repo.replace('/', '--')}"


def has_partial(e: ModelEntry) -> bool:
    """Whether a download of `e` left files on disk (a canceled one keeps them, to resume).
    Only meaningful for a model that isn't installed."""
    if e.url:
        return e.dest.with_name(e.dest.name + ".part").exists()
    blobs = _download_dir(e) / "blobs"
    return blobs.is_dir() and any(blobs.iterdir())


def remove(e: ModelEntry) -> None:
    """Delete a model's files, including any partial download."""
    if e.url:
        for p in (e.dest, e.dest.with_name(e.dest.name + ".part")):
            p.unlink(missing_ok=True)
        return
    shutil.rmtree(_download_dir(e), ignore_errors=True)
    if e.info.get("engine") == "phonon":     # and the unpacked model, with the package's lock file
        shutil.rmtree(_phonon_dir(e).parent, ignore_errors=True)


# --- downloads -------------------------------------------------------------------------

def _fmt_mb(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


@dataclass
class Download:
    id: str
    # queued | connecting | downloading | retrying | done | error | canceled
    # Read while its thread changes it: "error" and "retrying" are set after their reason (error, note).
    status: str = "queued"
    done: int = 0                # bytes on disk so far
    total: int = 0
    speed: float = 0.0           # bytes/s
    note: str = ""               # why it's retrying (or last did), e.g. "no data for 90 s, retrying (attempt 2)"
    error: str = ""
    skip_queue: bool = False     # a run is waiting on this model: don't wait for a free slot
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _proc: Optional[subprocess.Popen] = field(default=None, repr=False)     # the last fetch process

    @property
    def active(self) -> bool:
        return self.status in ("queued", "connecting", "downloading", "retrying")

    def describe(self) -> str:
        if self.status == "queued":
            return "queued"
        if not self.total:
            return (self.status if not self.active else
                    f"connecting… · {self.note}" if self.status == "retrying" else "connecting…")
        pct = int(100 * self.done / self.total)
        head = f"{pct}% of {_fmt_mb(self.total)}"
        if self.status == "connecting":
            return f"{head} · connecting…"
        if self.status == "retrying":
            return f"{head} · {self.note}"
        return head + (f" · {_fmt_mb(self.speed)}/s" if self.speed > 0 else "")

    def to_dict(self) -> dict:
        return {"status": self.status, "active": self.active, "done": self.done, "total": self.total,
                "speed": self.speed, "text": self.describe(), "error": self.error}


def _free_bytes(path: Path) -> int:
    """Free space on the drive `path` is (or will be) on."""
    while not path.exists() and path.parent != path:
        path = path.parent
    return shutil.disk_usage(path).free


def _target_dir(e: ModelEntry) -> Path:
    return e.dest.parent if e.url else _download_dir(e)


def disk_free() -> int:
    """Free space where Hugging Face models land (the Models tab warns before Download all)."""
    from huggingface_hub.constants import HF_HUB_CACHE
    return _free_bytes(Path(HF_HUB_CACHE))


def _plan(e: ModelEntry) -> tuple[dict, Callable[[], int], int]:
    """What the fetch subprocess should get, how to measure bytes on disk, and the total size."""
    if e.url:
        import urllib.request
        with urllib.request.urlopen(urllib.request.Request(e.url, method="HEAD"), timeout=_ASK_SECONDS) as r:
            total = int(r.headers.get("Content-Length") or 0)
        part = e.dest.with_name(e.dest.name + ".part")
        measure = lambda: (e.dest.stat().st_size if e.dest.exists()
                           else part.stat().st_size if part.exists() else 0)
        return {"kind": "url", "url": e.url, "dest": str(e.dest), "size": total}, measure, total

    import fnmatch
    from huggingface_hub import HfApi
    repo = HfApi().model_info(e.repo, revision=e.revision or None, files_metadata=True, timeout=_ASK_SECONDS)
    sib = repo.siblings
    names = {s.rfilename for s in sib}
    if e.kind == "speech":
        want = {e.file}
    elif e.kind == "whisper":
        want = {n for n in names if any(fnmatch.fnmatch(n, p) for p in _WHISPER_FILES)}
    else:
        want = {n for n in names if n in _ALIGN_FILES}
        want.add("model.safetensors" if "model.safetensors" in names else "pytorch_model.bin")
    files = [s for s in sib if s.rfilename in want]
    # A finished file stays in blobs, with a link to it in snapshots. Where Windows doesn't allow links,
    # huggingface_hub moves it to snapshots instead: it is looked for there too, and counted once.
    blobs, snapshots = _download_dir(e) / "blobs", _download_dir(e) / "snapshots"
    if e.info.get("engine") == "phonon":
        # The package fetches a few small files and the model file (or, where its .fsq decoder
        # doesn't load, a slightly larger archive) into its own cache: count every file there.
        total = sum(s.size or 0 for s in files)

        def measure_phonon() -> int:
            return min(total, sum(p.stat().st_size for p in (*blobs.glob("*"), *snapshots.rglob("*"))
                                  if p.is_file() and not p.is_symlink()))

        return ({"kind": "phonon", "cache": str(fermion_dir()), "profile": e.info["profile"]},
                measure_phonon, total)

    def blob_name(s) -> str:
        lfs = s.lfs
        sha = (lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)) if lfs else None
        return sha or s.blob_id

    sized = [(blob_name(s), snapshots / (repo.sha or "") / s.rfilename, s.size or 0) for s in files]

    def measure() -> int:
        got = 0
        for name, moved, size in sized:
            for p in (blobs / name, moved, blobs / f"{name}.incomplete"):
                if p.exists():
                    got += min(size, p.stat().st_size)
                    break
        return got

    # model.bin last: a download that stops early must not leave what looks like a whole model.
    spec = {"kind": "hf", "repo": e.repo, "files": sorted(want, key=lambda n: (n == "model.bin", n))}
    if e.revision:
        spec["revision"] = e.revision
    return spec, measure, sum(size for _, _, size in sized)


class DownloadManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slots = threading.Semaphore(MAX_PARALLEL)
        self.downloads: dict[str, Download] = {}

    def start(self, e: ModelEntry, skip_queue: bool = False) -> Download:
        """Queue a download of `e` (or return the one already queued or running for it).
        `skip_queue`: a run needs this model now, so it starts without waiting for a slot."""
        with self._lock:
            d = self.downloads.get(e.id)
            if d and d.active:
                d.skip_queue = d.skip_queue or skip_queue
                return d
            d = self.downloads[e.id] = Download(e.id, skip_queue=skip_queue)
        threading.Thread(target=self._queued, args=(e, d), daemon=True).start()
        return d

    def cancel(self, model_id: str) -> bool:
        d = self.downloads.get(model_id)
        if not d or not d.active:
            return False
        d._cancel.set()
        return True

    def _queued(self, e: ModelEntry, d: Download) -> None:
        """Wait for a free slot (or for a run to need this model), then download."""
        got = False
        while not d.skip_queue and not (got := self._slots.acquire(timeout=0.5)):
            if d._cancel.is_set():
                d.status = "canceled"
                return
        try:
            self._run(e, d)
        except Exception as exc:         # e.g. no working folder for the log: it ends, with its reason
            if d._proc and d._proc.poll() is None:
                d._proc.kill()
                d._proc.wait()
            if d._cancel.is_set():       # canceled meanwhile: that is what it is, as in _fail
                d.status = "canceled"
                return
            serverlog.log("download", f"{e.id} stopped on an error: {serverlog.error_text(exc)}", "error",
                          exc=exc, console="err")
            reason = str(exc) if isinstance(exc, NoWorkingFolder) else fetch.why(exc)[1]
            d.error = serverlog.without_query(f"the download stopped on an error: {reason}")
            d.status = "error"
        finally:
            if got:
                self._slots.release()

    def _fail(self, e: ModelEntry, d: Download, reason: str) -> None:
        """End a download that failed: `reason` is what the Models page shows, and goes to the server log.
        One canceled in the meantime is canceled."""
        if d._cancel.is_set():
            d.status = "canceled"
            return
        d.error = serverlog.without_query(reason)
        serverlog.log("download", f"{e.id} failed: {d.error}", "error")
        d.status = "error"

    def _wait_to_retry(self, d: Download, why: str, attempt: int) -> bool:
        """Show why attempt number `attempt` failed and wait for the next one. False: canceled."""
        d.note = f"{why}, retrying (attempt {attempt + 1})"
        d.status, d.speed = "retrying", 0.0
        if d._cancel.wait(min(2 * attempt, 10)):
            d.status = "canceled"
            return False
        return True

    def _run(self, e: ModelEntry, d: Download) -> None:
        if is_installed(e):              # e.g. a run fetched it while this one sat in the queue
            d.status = "done"
            return
        d.status = "connecting"
        attempt = 1
        while True:
            try:
                spec, measure, d.total = _plan(e)
                break
            except Exception as exc:
                reason = serverlog.without_query(fetch.bad_certificate(exc) or f"couldn't reach the download server: {exc}")
                if fetch.why(exc)[0] != fetch.RETRY or attempt >= MAX_STALLS:
                    self._fail(e, d, reason)
                    return
            if not self._wait_to_retry(d, " ".join(reason.split())[:120], attempt):
                return
            attempt += 1
        d.status = "connecting"
        need, free, what = d.total - measure(), _free_bytes(_target_dir(e)), ""
        if "unpack_bytes" in e.info:     # Phonon's package asks for the whole download, also when part of it is there
            need, what = d.total + e.info["unpack_bytes"], " (the download, the unpacked model and some to spare)"
        if need > free:
            self._fail(e, d, f"not enough disk space: needs {_fmt_mb(need)}{what}, {_fmt_mb(free)} free")
            return
        # Classic HTTP download, not Xet: it grows a .incomplete file we can measure and resume,
        # where Xet assembles the file elsewhere and only drops it in place at the end.
        env = {**os.environ, "HF_HUB_DISABLE_PROGRESS_BARS": "1", "HF_HUB_DISABLE_XET": "1"}
        stalls, attempt, address_refused = 0, 0, False
        while True:
            attempt += 1
            before = measure()
            log = new_file("wm_download_log_")   # deleted when closed
            proc = subprocess.Popen([sys.executable, "-m", "app.fetch", json.dumps(spec)],
                                    cwd=str(BACKEND_DIR), env=env, stdout=subprocess.DEVNULL, stderr=log,
                                    stdin=subprocess.PIPE, creationflags=NO_WINDOW)   # closes when the server dies: fetch quits
            d._proc = proc
            last_bytes, last_t = before, time.time()
            seen = deque([(before, last_t)])     # (bytes, time) of the last SPEED_SECONDS, for the speed
            stalled = False
            while proc.poll() is None:
                if d._cancel.wait(1.0):
                    proc.kill()
                    proc.wait()
                    d.status = "canceled"
                    return
                try:
                    now_b = measure()
                except OSError:          # a file was renamed or deleted between two steps of it: the next look has it
                    now_b = last_bytes
                now_t = time.time()
                d.done = now_b
                seen.append((now_b, now_t))
                while len(seen) > 2 and now_t - seen[1][1] >= SPEED_SECONDS:
                    seen.popleft()
                d.speed = max(0.0, (now_b - seen[0][0]) / max(now_t - seen[0][1], 1e-6))
                if now_b > last_bytes:
                    last_bytes, last_t, d.status = now_b, now_t, "downloading"
                elif now_t - last_t > STALL_SECONDS:      # dropped connection: restart, resume
                    proc.kill()
                    proc.wait()
                    stalled = True
                    break
            if proc.returncode == 0 and is_installed(e):
                d.done, d.speed, d.status = d.total, 0.0, "done"
                return
            gained = measure() > before
            stalls = 0 if gained else stalls + 1
            log.seek(0)
            err = log.read().decode("utf-8", "replace").strip().splitlines()
            reason = err[-1].strip() if err else ""
            # A refused storage address may have expired (a long download, a computer that slept): the next
            # attempt gets a new one, and if that is refused too, with nothing gained, the file is refused.
            refused_before, address_refused = address_refused, proc.returncode == fetch.NEW_ADDRESS
            permanent = proc.returncode == fetch.NO_RETRY or address_refused and refused_before and not gained
            reason = serverlog.without_query(reason)     # an address's access key is never shown (before any cut)
            if permanent or stalls >= MAX_STALLS:
                self._fail(e, d, reason or "the download stopped making progress")
                return
            why = f"no data for {STALL_SECONDS} s" if stalled or not reason else f"error: {reason[:120]}"
            if not self._wait_to_retry(d, why, attempt):
                return


downloads = DownloadManager()


# --- making sure a run has what it needs -----------------------------------------------

_reporter = threading.local()


@contextmanager
def reporting(fn: Callable[[str], None]):
    """Route download progress for this thread to `fn(message)` (a job's progress line). `fn` is
    also the run's pause/cancel checkpoint: if it raises, the download it was waiting on stops."""
    prev = getattr(_reporter, "fn", None)
    _reporter.fn = fn
    try:
        yield
    finally:
        _reporter.fn = prev


def report(msg: str) -> None:
    """Put `msg` on this thread's progress line, if it has one (also its pause/cancel checkpoint)."""
    fn = getattr(_reporter, "fn", None)
    if fn:
        fn(msg)


def ensure(e: ModelEntry) -> None:
    """Download `e` if it isn't on disk yet, reporting progress to this thread's reporter."""
    if is_installed(e):
        return
    d = downloads.start(e, skip_queue=True)
    fn = getattr(_reporter, "fn", None)
    try:
        while d.active:
            if fn:
                fn(f"Downloading {e.name} · {d.describe()}")
            time.sleep(0.5)
    except BaseException:                 # the run was canceled: stop what it was waiting on
        downloads.cancel(e.id)
        raise
    if d.status == "done" and fn:         # the last tick may have shown 99%: say it finished
        fn(f"Downloaded {e.name} · loading it")
    if d.status != "done":
        raise RuntimeError(f"Download of {e.name} {d.status}" + (f": {d.error}" if d.error else ""))
