# WhisperMerger — Setup (native Windows)

WhisperMerger runs **natively on Windows** (both the multi-track and v2 single-track paths).
The PRD chose WSL2+conda only to dodge native-Windows WhisperX dependency hell, but CUDA torch
already runs natively on this machine, so that pain is already solved. WSL2 is kept as a
fallback only (bottom of this doc).

## Verified machine target

| Item | Value |
|---|---|
| GPU | RTX 3080 Ti, 12 GB |
| Python | 3.12.7 |
| torch | 2.6.0+cu124 (`torch.cuda.is_available() == True`) |
| ffmpeg / ffprobe | 5.1, on PATH |

For a card with less graphics memory, the README's
[Which model for which card](../README.md#which-model-for-which-card) says which models run well on 4, 6 and 8 GB.

## Why these pins

- **whisperx==3.4.2** — requires `torch>=2.5.1` (no upper cap), so it keeps the working
  `torch 2.6.0+cu124`. The latest whisperx (3.8.x) pins `torch~=2.8.0` and would replace it.
- **torch / torchaudio 2.6.0+cu124** installed from the cu124 index, then `constraints.txt`
  blocks any transitive dep from bumping them.

## Install

```powershell
cd path\to\whispermerger
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip

# 1. torch + torchaudio matched to CUDA 12.4
pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124

# 2. app deps; -c keeps torch pinned (includes transcribe-cpp and transcribe-cpp-native)
pip install -r backend/requirements.txt -c backend/constraints.txt

# 3. Phonon-2.5 (the speech model that runs on the processor), without its dependencies
pip install --no-deps -r backend/requirements-phonon.txt
```

Step 3 installs `fermion-research` 0.2.15 and `zstandard` (which unpacks Phonon's download). Without
`--no-deps`, pip follows the package's request for transformers 5 or later, which needs a
newer torch than 2.6. The app keeps transformers 4.x (from `requirements.txt`), and Phonon works with
it. Keep transformers installed: Phonon refuses to load without it. Without step 3, every other model
works, and Phonon-2.5 can't be downloaded or used. `test_speech_models.py` checks that Phonon's package and
transformers both import and that transformers is still 4.x.

## Start and stop

Double-click `Startup.bat`. Its window closes at once; the server runs in the background with no
window (it is `whispermerger start`: the same hidden start the CLI and the MCP server use), writes
its output to `backend\tmp\server.log`, and the page opens in the browser once the server answers.
If a server is already running, it only opens the page. If the start fails (the `.venv` missing,
the port taken by another program, no answer within a minute), a message stays up and says why.
Stop it with `Shutdown.bat` or the **Shutdown** button in the page's header.

## Dependencies of note

- `ctranslate2 4.4.x` (whisperx caps `<4.5.0`) ships its own CUDA libs.
- `pyannote-audio` is used by **whisperx's built-in VAD** (the transcription-stage silence
  strip), not for diarization — model-based diarization stays out (NG1).
- **v2** adds `silero-vad` (the labeling VAD; its model is bundled in the wheel, no download)
  and **WaveSurfer.js** for the waveform, vendored under `frontend/vendor/` — both offline,
  no extra install step beyond `requirements.txt`.
- `transcribe-cpp` 0.5.2 (with `transcribe-cpp-native` 0.5.2, about 54 MB of DLLs) runs 11 of the
  12 speech models beside Whisper on the graphics card through Vulkan, which comes with the graphics
  driver. Both are in `requirements.txt` and need no other install step.
- `fermion-research` 0.2.15 runs Phonon-2.5 on the processor. It is in `requirements-phonon.txt`,
  installed with `--no-deps` (step 3 above).

## First-run model downloads (into `~/.cache`)

- `large-v3` (faster-whisper / CTranslate2) — ~3 GB
- wav2vec2 forced-alignment model — ~360 MB
- whisperx's pyannote VAD checkpoint — small

## torch 2.6 + Windows gotchas (already handled)

whisperx 3.4.2 on torch 2.6.0+cu124 needs four fixes, all pinned/coded so a clean rebuild
just works:

1. **`setuptools<81`** — ctranslate2 4.4.0 imports `pkg_resources`, removed in setuptools 81.
2. **`transformers<5`** — transformers 5.x references `torch.float8_e8m0fnu` (torch 2.7+).
3. **`weights_only=False`** — torch 2.6 made `torch.load` default `weights_only=True`, which
   rejects the omegaconf globals in whisperx's pyannote VAD checkpoint. `transcribe._allow_full_torch_load`
   forces it off (checkpoints are from trusted HF repos).
4. **cuDNN 8 on PATH** — ctranslate2 4.4.0 needs cuDNN 8, but torch bundles cuDNN 9. We pin
   `nvidia-cudnn-cu12==8.9.7.29`; `transcribe._ensure_cuda_dlls` adds its bin dir (plus cuBLAS/
   nvRTC) to the DLL search path **and** PATH at import.

## GPU smoke test (the §11.3 gate)

```powershell
python backend\smoke_test.py            # optionally pass a short speech clip:
python backend\smoke_test.py path\to\clip.wav
```

Pass = whisperx imports, large-v3 loads on `cuda`/`float16` without OOM, and the alignment
pass prints per-word `{word, start, end}` timestamps.

## Fallback: WSL2 + conda

Only if installing whisperx ever fights the native torch: Ubuntu 24.04 under WSL2, conda
env with PyTorch+CUDA, then `pip install whisperx`. Documented here so the environment can
be rebuilt cleanly if the native path breaks (NFR-4).
