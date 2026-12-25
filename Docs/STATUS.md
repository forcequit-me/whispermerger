# WhisperMerger — Build Status

Snapshot of what's built vs. outstanding, mapped against `whispermerger-prd.md` (FR-\* IDs)
and `whispermerger-build-plan.md` (steps 1–10). Last updated 2026-06-20.

## Summary

Both v1 (multi-track stems + batch studio) and v2 (single-track manual diarization) are
**built and running** on native Windows + RTX 3080 Ti (the build plan's env was validated;
WSL2 not needed). Full pipeline works end-to-end: pick files → transcribe on GPU (WhisperX
large-v3 + wav2vec2) → merge with conflict flags → edit → export. **Validated on a real 56 GB /
1h51m / 4-track recording** — full transcription in ~10 min (beats NFR-1). **103 GPU-independent
tests pass**; the GPU path passes the §11.3 smoke gate. The Edit tab now imports all of our
export formats (JSON/SRT/TXT/CSV); remaining work is optional polish (some `FR-UI-*` toggles)
and the other proprietary formats (the DaVinci Resolve plain-text transcript opens since 2026-11-28; Descript and Premiere Pro were dropped on 2026-11-30).

## Built ✅

**Build-plan steps 1–10:** all done (env + smoke gate, data model, merge engine, probe/extract,
cache, WhisperX wrapper, FastAPI, export, fresh frontend, polish).

**Input (§8.1):** FR-IN-1/2/3 audio + multi-track video + mixed in one batch · FR-IN-4 ffprobe
streams+duration · FR-IN-5 ffmpeg mono/16k/pcm_s16le extraction · FR-IN-6 temp deleted after use.

**Track ID (§8.2):** FR-TK-1 single InputSource model · FR-TK-3 per-track audition · FR-TK-4
selector only when >1 stream. _(FR-TK-2: track labels default to **Speaker 1/2/…** (1-based),
editable — changed from the originally-specced OBS convention.)_

**Transcription (§8.3):** FR-TR-1 large-v3 + wav2vec2 align · FR-TR-2 float16 · FR-TR-3 VAD ·
FR-TR-4 progress · FR-TR-5 auto-merge on completion.

**Merge (§8.4):** FR-MG-1 interleave by time · FR-MG-2 backchannel (flag + parenthetical/
separate/skip) · FR-MG-3 genuine-overlap flag · FR-MG-5 conflicts surfaced in editor. Conflict
detection is toggleable.

**Word data (§8.5):** FR-WD-1 words stored under segments · FR-WD-2 preserved in JSON ·
FR-WD-3 SRT line splits use real word timestamps.

**Export (§8.7):** FR-EX-1 SRT/TXT/CSV/JSON · FR-EX-2 word-level SRT splits. All four formats
carry start+end timing; subtitle limits (CPL / max-lines / min-duration) toggleable.

**Caching (§8.8):** FR-CA-1/2/3 SHA-256(file)+model+align+language key; re-runs skip transcription.

**Modes (§8.9):** FR-MD-1 Transcribe & Merge · FR-MD-2 Edit Transcript · FR-MD-3 sequence-only
retired (folded into the pipeline).

**Editor (§8.6, partial):** FR-UI-1 inline edit speaker/text/timing · FR-UI-2 global rename ·
FR-UI-8 custom export filename · FR-UI-10 conflict-flag highlighting. Plus **remove a speaker +
all their lines** (destructive) and a non-destructive **per-speaker show/hide toggle** (hides a
speaker's lines from the table and from every export) (new requests).

## Built beyond the PRD (this chat)

- **Batch "transcription studio"** — Method 1 (a project's session files auto-merge sequentially
  with cumulative offsets) + Method 2 (queue many projects, each exports to its own subfolder).
  Output is now selectable (see 2026-06-18 note): merge vs one-transcript-per-file and which
  formats. Per-project error isolation; cache-resumable. New `batch.py` + `/api/batch`.
- **In-place file reads via a native picker** (`/api/browse`, `/api/browse-folder`) — no upload/
  copy, so 100–200 GB files work. Replaced the byte-upload flow.
- Toggleable conflict detection and subtitle limits; timestamps added to TXT export.
- **Per-line audio preview** — ▶ a line or drag a jump bar; instant input-seek clips, works on
  100+ GB files (`/api/clip`).
- **Stage-aware progress + total time** — jobs/batches report the current stage (Extracting ·
  Transcribing · Merging, per track) and elapsed wall time across _all_ stages, not just
  transcription, so the UI never looks stalled.
- **Storage hygiene** — each extracted track wav is deleted immediately after use; the working
  dir (extracted tracks, combined wavs, preview clips, audition samples) is wiped on server
  startup. Only the small WhisperX output cache is kept.
- Documented torch-2.6/Windows dependency fixes (setuptools<81, transformers<5, weights_only,
  cuDNN 8 on PATH) — see `SETUP.md`.

## Editing & workflow polish (2026-06-10)

- **Waveform + scrubbing in every editor** — new `/api/peaks/{file_id}` serves downsampled
  max-abs peaks (`extract.compute_peaks`, downmix of all streams, cached); the editor draws a
  lightweight `<canvas>` waveform (`buildWaveform` in `app.js`) with click-to-play (input-seek
  clip), an animated playhead, **horizontal zoom** (min = whole file in view), and **vertical /
  amplitude zoom** (gain for quiet audio). No full-audio download — scales to 100+ GB.
- **Export padding** — `ExportOptions.pad_seconds` + `export.pad_segments`; `_render` pads once so
  all four formats carry the padded timecodes. One `Pad (s)` field in the export panel. Render-time
  only (source transcript untouched; words/SRT word-splitting unaffected). Covers FR-style
  "breathing room for video editing".
- **Label Track: zoom + region pad** — WaveSurfer horizontal zoom (relative to a fit-whole-file
  baseline, so slider min shows the entire track start-to-finish) + vertical/amplitude zoom
  (`barHeight`), and a `Region pad (s)` input that widens VAD-seeded regions (clamped to
  `[0, duration]`) so words at region edges aren't clipped before per-speaker transcription.
  Split-lane blocks now render the **actual region waveform** (drawn from WaveSurfer's decoded
  audio via `getDecodedData`), not flat boxes, and the lane strip honors the same horizontal +
  amplitude zoom (scrolls horizontally when zoomed, with pinned speaker labels).
- **Edit tab: attach audio** — a loaded-from-JSON transcript can now bind a source file
  (`/api/browse`) to enable the waveform + per-line ▶ for verification (previously preview-less).
- **One-click start/stop** — `Startup.bat` / `Shutdown.bat` at the repo root, plus a `⏻ Shutdown`
  header button → `POST /api/shutdown` (hard `os._exit` on a background thread after the response
  flushes; safe since temp is wiped on next startup).
- Tests: `test_export.py` (padding shift/clamp + padded export timecodes) and `test_extract.py`
  (`compute_peaks` shape/range). **70 GPU-independent tests pass.**

## UI redesign + reliability (2026-06-11)

- **Design system docs (new, repo root):** `PRODUCT.md` (register=product, users, brand
  personality, anti-references, design principles, a11y targets) and `DESIGN.md` + `DESIGN.json`
  (tokens + components, North Star **"The Workbench"**). Generated via the impeccable skill so
  future UI work stays on-brand.
- **Visual overhaul:** `favicon.svg` + header brand mark; **all emoji-as-icons replaced with
  inline SVG** (play/pause/close/up/down/warn + speaker swatch); **monospace numerics** for every
  readout (timecodes/durations/counts/%); darker tinted base (`--bg #0e1014`) for clearer panel
  separation; header reworked — tabs then a quiet right-aligned **Shutdown** (muted, red on hover)
  + a thin accent rule; working width widened (`main` 1400, Label tab uncapped for the waveform).
- **Entry states:** each tab now opens with a **full-bleed "loader" entry zone** (waveform mark,
  headline, primary action, `1 · 2 · 3` step hint) that swaps to the working panels the moment
  files load; the Edit drop zone collapses on load with a **"Load another…"** reset. Fixes the
  bare "button in an empty box" empty states.
- **Progress everywhere:** Transcribe keeps the **stage stepper** (Extract → Transcribe → Merge)
  + big %; **progress bars added to Batch (overall) and Label**, so every processing tab shows
  one (previously Transcribe only).
- **Split-lane:** DAW **time ruler** (m:ss ticks), taller lanes with a centre gridline, sticky
  **swatch + name + region-count** headers (identity survives without colour — colourblind-safe).
- **Spacebar transport:** play/pause the most-recently-played audio (track preview, per-line clip,
  or the Label waveform) unless focus is in a text field; play/pause glyphs reflect real state.
- **Accessibility (WCAG AA pass):** accent `:focus-visible` ring on every control; Edit drop zone
  made keyboard-reachable + `aria-label`'d; `prefers-reduced-motion` honoured; radio/range accent
  colours.
- **Reliability:** every job-start POST and **polling loop** (`pollJob` / `pollBatch` / label
  `poll`) now uses an **abort-timeout fetch** (`fetchTO`) and **survives transient server
  unresponsiveness** (first-run model load ties the server up) instead of silently freezing at
  "starting…"; clearer "still working… first-run model load" messaging. Cache-busting `?v=` on
  css/js so stale assets don't linger during iteration.

## Editor toggles + multi-format import + wrapping rows (2026-06-18)

All front-end, in the shared editor (`renderEditor` in `app.js`) so they land in **all three**
tabs (Transcribe & Merge, Label Track, Edit Transcript) at once. No backend changes.

- **Per-speaker show/hide toggle** — new `buildSpeakerBar` renders an "Include:" chip per distinct
  speaker (with line count); clicking toggles a `container._disabled` set. Disabled speakers are
  **omitted from the table entirely** (`buildTable` skips their segments, preserving true indices
  for delete/edit) **and filtered out of every export** (`buildExportPanel` posts only the kept
  segments to `/api/export`). Non-destructive — distinct from the existing "Remove speaker". An
  all-off export is blocked with a "nothing to export" alert. (Started as a dim/strike treatment;
  switched to full hide for a cleaner view — `row-muted` styling removed.)
- **Edit tab imports all export formats** — file picker/drop/paste now accept `.json/.srt/.txt/
  .csv`; `parseTranscript(text, name)` dispatches by extension (sniff fallback) to JSON / SRT /
  TXT / CSV parsers that mirror `export.py` (incl. a small RFC-4180 CSV reader and `Speaker:`
  prefix stripping). JSON keeps `words`; the rest import with `words:[]`.
- **Auto-growing, wrapping text cells** — the per-row text `<input>` became an auto-sizing
  `<textarea>` (`autoGrow` sets height from `scrollHeight`); long lines now wrap and the row grows
  **downward** (cells are `vertical-align: top`) instead of overflowing horizontally. **Enter now
  inserts a line break** (line breaks persist in `seg.text` and ride through JSON/CSV cleanly,
  fold into SRT wrapping); row navigation moved to sibling-based `focusSibling` for Ctrl+↑/↓ so it
  skips hidden rows.
- **Per-line preview ▶/⏸ toggle** — the editor's per-line play button (`toggleClip` in `app.js`)
  now flips to a pause glyph while its clip plays and reverts on pause/end; click again to
  pause/resume, and starting another line reverts the previous button. Matches the existing
  track-audition (`auditionBtn`) and Label-waveform buttons; icons follow the audio's real state
  so spacebar stays in sync.
- **Wider Start/End fields** — `table.editor td.tc input` widened 78px → 116px so the full
  `HH:MM:SS.ss` monospace timecode shows without clipping.
- **Editor column layout** — Text column now absorbs the slack (`td.txt { width:100% }`) so
  Speaker/Start/End group tightly on the left and the transcript is the widest column; tighter
  `td.spk`/`td.tc` padding; per-line play and delete buttons separated by a `.row-actions` flex gap.
- **"Flags" column → "Notes", auto-hidden when empty** — the column is hidden via
  `table.editor:not(.has-notes) .notes-col` until a visible line carries a flag (conflict or
  `edited`); editing a word-timed line reveals it live (`tr.closest("table.editor").add("has-notes")`)
  without losing focus.
- Asset cache-bust bumped to `?v=13` (css + js).

## Batch output settings — global + per-project (2026-06-18)

Lets a big library export the way the user wants (e.g. ~200h → one TXT per recording to feed an AI).

- **Format selection** — `export.export_all(..., formats=None)` filters which of srt/txt/csv/json
  to write (`None` = all four, unchanged default). Plumbed through `batch.run_batch` per project.
- **Per-file vs merge, per project** — `batch.ProjectInput` gains `per_file` + `formats`;
  `run_batch` either merges a project's files (default) or runs the pipeline per source file and
  writes one transcript each (basename = source file stem, de-duped) into the project folder.
  Per-file progress aggregates as "file X/N". `routes/api.py` `BatchProjectIn` carries `per_file`
  + `formats` (validated non-empty).
- **UI: global defaults + override** — Batch output panel has global "one transcript per file" +
  format checkboxes; each project card has an "Override output settings" toggle revealing its own
  per-file + format picks. The frontend resolves global-vs-override into concrete per-project
  values before POSTing, so the backend has no global/override logic. Timing UI unchanged
  (per-project + total elapsed already tracked).
- Tests: `test_export.py` (formats filter) + `test_batch.py` (per-file → one transcript per source;
  formats filter limits a merge project).

## Language selection + download reliability (2026-06-19)

- **Forceable transcription language** — a **Language** dropdown (Batch output panel +
  Transcribe & Merge options), default **Auto-detect**. `routes/api.py` `TranscribeRequest` /
  `BatchRequest` carry `language`; it threads to `transcribe.transcribe_track(..., language=)`,
  which passes it to `model.transcribe` and forces the matching wav2vec2 align model. Choosing a
  language skips Whisper's per-file detection and the first-use download of that language's align
  model.
- **Cache key includes language** — `cache.cache_key(..., language)` adds the requested language
  ("auto" when unset) so an auto-detect run and a forced-language run can't return each other's
  cached results. New `test_cache.py::test_key_depends_on_language`.
- **HF Xet downloader disabled** (`HF_HUB_DISABLE_XET=1` in `Startup.bat`) — the Xet transfer
  backend hung indefinitely mid-download on the model CDN (CloudFront), wedging a batch with the
  GPU idle; plain HTTPS is reliable. Related Windows gotcha worth knowing: **QuickEdit Mode** —
  clicking in the server console pauses the next stdout write and freezes uvicorn's event loop
  until a key is pressed.
- Tests: **74 GPU-independent tests pass.**

## Batch folder ingest + per-file nested output (2026-06-19)

- **"Add files / folder" per project** — the project add button now opens a tiny Files/Folder
  chooser (Windows can't pick both in one native dialog). **Files** → `/api/browse` (unchanged);
  **Folder** → new `/api/add-folder` opens the native folder picker and registers **every
  audio/video file underneath, recursively** (`_MEDIA_EXTS` filter), display name = path relative
  to the chosen folder so nested files stay distinguishable; unreadable / audio-less files are
  skipped, not fatal.
- **Per-file output preserves the tree** — `batch.run_batch`, in `per_file` + `output_mode="source"`,
  now writes each transcript **next to its own source file** (`Path(src.path).parent`) instead of
  collapsing them into the first file's folder; dedupe is per-destination. So a folder of nested
  recordings yields transcripts beside each original.
- Tests: `test_api.py` (recursive `/add-folder` + cancel) and `test_batch.py`
  (`test_per_file_source_writes_beside_each_source`). **77 GPU-independent tests pass.** Assets `?v=15`.

## Job & batch cancel + retry (2026-06-19)

- **Cancel is cooperative** (a thread can't safely be killed mid-WhisperX), so it lands at the next
  stage/file boundary — the in-flight file finishes. `jobs.Job.cancel()` sets a `threading.Event`
  the progress callback checks (raises `JobCancelled` → status `cancelled`); `batch` mirrors it with
  a `cancelled` flag checked between projects/files (raises `Cancelled` → `canceled`), remaining
  projects marked canceled. Endpoints: `POST /api/cancel/{job_id}`, `POST /api/batch/{id}/cancel`.
- **Retry failed/canceled projects** — `BatchRegistry` persists a `_RunSpec` (projects + transcribe
  fn + output settings) per batch; `POST /api/batch/{id}/retry` re-runs the errored/canceled projects
  (or an explicit index list) in the same BatchStatus. Cache makes already-done files instant. The
  per-project loop was extracted into `_process_project` / `_run_projects` so run and retry share it.
- **UI** — **Cancel** on the Transcribe progress panel; **Cancel batch** + **Retry N failed/canceled**
  on the batch panel.
- Tests: `test_jobs.py` (cooperative cancel) + `test_batch.py` (cancel-before-run, mid-batch cancel
  stops the queue, retry re-runs a repaired project). **81 GPU-independent tests pass.** Assets `?v=16`.

## GPU uptime, dated transcript names, per-item + per-file batch controls (2026-06-19)

- **Prefetch (depth 1)** — `extract.extract_ahead` (a generic prefetch iterator) overlaps the next
  file's ffmpeg extraction with the current file's GPU transcription, removing the per-file GPU idle
  (~¼ of wall time on the 56 GB / 4-track file). Drives both `pipeline.run_merge_pipeline` (single
  job + multi-file merge) and the rewritten `run_per_file_pipeline` (per-file batches). Each file
  extracts into its own temp subdir (so prefetched WAVs don't collide); cleanup via `shutil.rmtree`;
  cancel stops prefetch promptly via a threaded `is_cancelled`.
- **Tunable batch size** — `transcribe.BATCH_SIZE = int(os.environ.get("WHISPERMERGER_BATCH_SIZE", "16"))`,
  used as `transcribe_track`'s default. `Startup.bat` ships **24** (headroom on a 12 GB 3080 Ti whose
  desktop + OBS already hold ~1.5 GB). Not part of the cache key — output is identical.
- **Self-describing exports** — `batch.transcript_basename` names every exported transcript
  `<base> Transcript (M-D-YYYY h-mm AMPM)` (e.g. `Project 1 Transcript (6-19-2026 2-02 AM)`; dash not
  colon, so it's a legal Windows name), for batch auto-exports and as the pre-filled default in the
  Transcribe/Edit Export boxes (`transcriptName`/`exportBase` in `app.js`). All formats of one
  file/project share a single timestamp.
- **Duration-weighted progress** — every bar is weighted by **audio length × track count** instead of
  counting tracks/files, so a long recording moves it more than a short clip. `BatchStatus.progress`
  weights projects by `ProjectStatus.weight`; per-file projects weight files by `FileStatus.weight`
  (`_recalc_project`); `run_merge_pipeline` reports by track-seconds. Track message clarified to
  "track N/total". Captions under the Transcribe + Label bars explain what the % counts.
- **Per-project cancel/restart** — `cancel_project` cancels one project while the queue continues
  (vs whole-batch cancel). The batch worker drains a lock-guarded `rerun_pending` queue, so a Restart
  requested mid-batch re-runs the project when the GPU frees up (single worker, single GPU). New
  `POST /api/batch/{id}/project/{idx}/cancel`; per-project Restart reuses `/retry {projects:[idx]}`.
- **Per-file checklist** — a per-file project tracks each source file as its own row
  (`ProjectStatus.files: list[FileStatus]`, populated at `create`): status chip, own progress bar,
  "track 2/4 · Speaker" message, output dir, elapsed. `cancel_file` skips one file (the rest
  continue); `restart_file` re-queues one **finished** file to run when free (single-pass driver +
  the batch re-run queue avoid double-runs/races). Per-file error isolation — a bad file fails its
  own row, the project keeps going. New `POST /api/batch/{id}/project/{pidx}/file/{fidx}/cancel` and
  `.../restart`; `_batch_out` exposes `files[]`.
- **UI** — Batch panel redesigned: a plain-language summary + status-count breakdown, a card per
  project (status chip, own bar, file counter, elapsed), per-item Cancel/Restart, and for per-file
  projects a scrollable **row per file** each with its own status + Cancel/Restart.
- Tests: `test_extract.py` (extract_ahead order / prefetch-overlap / error-surfacing / cancel),
  `test_pipeline.py` (temp-dir cleanup), `test_batch.py` (per-project + per-file cancel/restart,
  restart-while-running queues, duration-weighted progress, transcript naming), `test_api.py`
  (per-project cancel endpoint + per-file in the flow). **98 GPU-independent tests pass.** Assets
  `?v=19` (js) / `?v=16` (css).

## Per-file timer accuracy, scroll retention, track badge (2026-06-19)

- **Per-file timer now counts extraction** — `extract.extract_ahead` gained an `on_wait(item)`
  callback fired the instant an item becomes the consumer's active work (right before we block on
  its extraction). `run_per_file_pipeline` forwards it; `batch._process_project.on_wait` stamps
  `FileStatus.started_at` (status→RUNNING, "extracting audio") there. Result: per-file elapsed /
  "done in Xs" includes the ffmpeg extraction, not just transcription. It's prefetch-aware — only
  extraction **not** hidden behind the previous file's transcription is counted, so per-file times
  stay non-overlapping and sum to wall clock. Fixes the cache-hit re-run case where every file read
  "done in 0s" while the project clock kept climbing (the extraction wasn't attributed anywhere).
- **Per-file track N/M badge** — `FileStatus` gained `track`/`tracks` (set in `on_track`, primed in
  `on_wait`/`on_start` from the selected-track count), exposed via `FileStatusOut` + `_batch_out`.
  The frontend renders a small "track 2/5" pill on a running multi-track file row, so track progress
  is legible before the bar moves (single-track files show nothing — there's nothing to show).
- **File list scroll — in-place updates (no more snap, no more freeze)** — `renderBatchStatus`
  used to wipe and rebuild the whole panel every poll (~1 s). The first pass added a
  snapshot/restore of `.batch-files` `scrollTop` to stop the **snap-to-top**, but rebuilding the
  scroll container each tick still **froze** trackpad momentum and dropped wheel events mid-scroll.
  Now it reconciles in place: a structure signature (`batchId | ended | per-project file counts`)
  gates a full rebuild; while that's stable (the normal case during a run) it updates the existing
  nodes in place — `updateBatchItem` refreshes a card's non-scrolling head/bar/detail but keeps the
  `.batch-files` node alive, and `updateBatchFile` mutates each row's chip/badge/message/bar/elapsed
  by `data-fidx` without replacing the row. The scroll container is never torn out, so momentum and
  wheel input are untouched. Build/update share extracted helpers (`projectHead`/`projectDetail`/
  `projectActionBtn`, `fileActionBtn`/`fileDetailText`); action buttons carry `data-kind` so they're
  swapped only when a row crosses active↔finished.
- **Clear-cache button** — a header **Clear cache** button (next to Shutdown) wipes the WhisperX
  output cache so the next run transcribes cold, for benchmarking real GPU time. `Cache.clear()`
  deletes every `*.json` entry and returns the count; `POST /api/cache/clear` exposes it; the button
  confirms first and shows "Cleared N".
- Tests: the touched modules (`test_extract`, `test_pipeline`, `test_batch`) stay green; new
  `on_wait` is optional so existing callers/tests are unaffected; `test_cache` covers `clear()`.
  Assets `?v=21` (js) / `?v=17` (css).

## Performance instrumentation + read-bound vs GPU-bound diagnosis (2026-06-20)

Context: a full batch ran *slower* after the prefetch/batch-size changes (~900 vs ~700 min). In this
case the source files were large (80–100 GB) on a slow medium, so the working theory is the batch is
**read-bound** (ffmpeg streams ~the whole file to pull the audio; the GPU then idles waiting). The
instrumentation is medium-agnostic — it measures the read/extract wait vs GPU time regardless of where
files live (local SSD, external HDD, network share). Rather than keep guessing, added measurement.
Language in code/docs kept general ("read-bound", "reading the source") rather than NAS-specific.

- **Batch size default reverted to 16** — `Startup.bat` shipped `WHISPERMERGER_BATCH_SIZE=24`, which
  spilled ~1–2 GB into Windows "shared GPU memory" (system RAM over PCIe, ~36× slower than VRAM) on
  the 12 GB 3080 Ti. Back to 16; comment warns to keep it there unless Task Manager shows 0 shared-
  memory use. (Likely a contributor, not the whole regression — see read-bound note.)
- **Per-file extract-vs-transcribe timing — in the UI and the console** — `FileStatus.extract_seconds`
  (set in `on_start` = `on_start − on_wait`, the extraction wait while the GPU is idle) is exposed via
  `FileStatusOut`. The Batch UI renders, per file row, `read 5m 48s · gpu 2m 34s` (`fileTiming`), and
  the overall stats tally it live: `1h 12m reading/extracting · 38m on GPU so far` — the bigger number
  is the bottleneck, no verbal tag needed. `batch.py on_done` still prints the same split (with a
  grep-able READ-/GPU-bound tag) to the console as a scrollback
  record (`_fmt_dur`). A run dominated by the read side means the source/read path is the wall; one
  dominated by GPU means the GPU (and batch size) actually matter.
- **Stats show what the % means** — `ProjectStatusOut` now exposes each project's `weight`
  (audio-seconds × tracks); the frontend sums it to render **done / total audio** next to the overall
  percentage (`fmtAudio`, hours-aware), so the bar has a concrete denominator instead of a bare %.
- **Prefetch confirmed correct (no code change)** — `extract_ahead` submits the next file's
  extraction *before* it yields the current file to the GPU, i.e. the instant the current extraction
  finishes — so a single read path runs back-to-back and is already saturated. Depth-1 is right for
  one read path: deeper prefetch would only split the shared bandwidth and pile up temp WAVs. GPU
  idle on huge source files is the read path being the bottleneck, not a scheduling gap. Assets
  `?v=23` (js) / `?v=18` (css).

## Pause & resume with GPU release + pause-aware timers (2026-06-20)

Lets a long batch (or a multi-file Transcribe & Merge job) be parked mid-run and the GPU handed back,
without corrupting the timing readouts.

- **Pause is cooperative, like cancel** — it lands at the next file/track boundary (the in-flight file
  finishes), then the worker parks. Same checkpoints that drive cancel now also gate pause: the
  `is_cancelled` callback became a `_gate` that, while paused, frees the GPU and blocks on a
  `threading.Event` until resume or cancel. No pipeline code changed — only what the gate does.
- **GPU is released on pause** — new `transcribe.unload_models()` clears the `lru_cache`'d ASR +
  align models, `gc.collect()`s, and `torch.cuda.empty_cache()`s, run **on the worker thread** that
  owns the GPU (so ctranslate2/torch free cleanly). The models reload lazily on the next transcribe
  after resume (the chosen trade: VRAM back to ~0 while paused, at the cost of a one-time reload).
  Wired as an injected `on_pause` hook (`batch.BatchStatus.on_pause`, `jobs.run(..., on_pause=)`), so
  `batch.py`/`jobs.py` stay GPU-free and the tests need no card.
- **Pause-aware timers** — every timed row (`BatchStatus`/`ProjectStatus`/`FileStatus`/`Job`) gained
  `paused_total` + `pause_started`; a shared `_live_elapsed` subtracts paused time so `elapsed`,
  "done in Xs", and the read-vs-GPU split all exclude time spent parked (the clocks visibly **freeze**
  while paused and resume on continue). `extract_seconds` subtracts `paused_total` too, so a pause
  mid-extraction doesn't inflate the read figure. The model-reload on resume counts as real time
  (it's active work, not idle).
- **Two-stage status** — `gpu_freed` (worker actually parked) is reported alongside `paused`, so the
  UI distinguishes "Pausing… (current file finishes)" from "Paused · GPU released" honestly.
- **Endpoints** — `POST /api/batch/{id}/pause` · `/resume`, and `POST /api/pause/{job_id}` ·
  `/resume/{job_id}`. `BatchStatusOut`/`ProgressResponse` expose `paused` + `gpu_freed`. Cancelling a
  paused run wakes the parked worker so it unwinds (every gate call short-circuits on `cancelled`).
- **UI** — a **Pause/Resume** toggle by **Cancel batch** and by the Transcribe **Cancel** button; it
  reflects the server's `paused` each poll (survives a refresh), and the batch header shows the
  paused stage line.
- Tests: `test_jobs.py` + `test_batch.py` each gain pause→resume (clock frozen, run completes, pause
  banked out of `elapsed`) and cancel-while-paused (wakes + unwinds). **103 GPU-independent tests
  pass.** Assets `?v=25` (js) / `?v=18` (css).

## Extraction timing → real pre-GPU time, not idle wait (2026-06-20)

Follow-up to the read-vs-GPU split above. The per-file "extraction time" was the GPU **idle wait**
(`on_start − on_wait`): when prefetch hid a file's audio behind the previous file's GPU run, that
wait was ~0, so a fully pipelined file showed **0s extraction** even on a cold (cache-cleared) run.
Correct by the old definition but misleading — it read like extraction was free or the cache clear
had failed (it hadn't; the cache only covers transcription, ffmpeg always runs, and a *cold* run is
exactly what hides the next extraction).

- **`extract_seconds` now measures the real read + ffmpeg pass**, timed with `time.perf_counter()`
  around the extraction itself in `run_per_file_pipeline.extract_one`, so it holds even when the work
  ran prefetched in the background. Passed through to `on_start(i, src, extract_s)`; `extract_ahead`
  stays a generic, untimed prefetch iterator (no signature change).
- **Per-file `elapsed` is now the GPU clock** — `on_start` (not `on_wait`) stamps `started_at`, so a
  row's `elapsed` / "done in Xs" is pure transcription and the real read figure sits beside it. UI +
  console use the two directly (`gpu = elapsed`), dropping the old `elapsed − extract_seconds`
  derivation. Console: `read + extracted in X (pre-GPU) · transcribed Y on GPU · READ/GPU-bound`.
- **Pause-immune** — timed around the ffmpeg call (which runs uninterrupted), so the read figure no
  longer subtracts `paused_total`; a pause can only land between work units, never inside a measured
  extraction.
- Tests: `test_batch.py` gains a prefetch case — a hidden file must still record real extraction, not
  ~0. **104 GPU-independent tests pass.** Assets `?v=26` (js).

## Second-pass easy wins (2026-11-09, #27–#35)

- **#27 Speaker column** sizes to the longest name (96–260 px, `--spk-ch` on the table); longer
  names show in full on hover.
- **#28 Per-line playback** on multi-track files: a switch by the waveform plays this speaker's
  track or all tracks mixed (`/api/clip` without `track`). Kept for the browser session.
- **#29 Clear cache** shows "N · size" from `GET /api/cache/stats` (`Cache.stats()`); greyed out
  when empty; refreshed on load, after clearing, on run/batch finish and tab switch.
- **#30 Transcribe & Merge progress** is one compact line under the run button; collapses to
  "Done in 4m 12s · 2 tracks". Canceled/failed runs stay expanded.
- **#31 Input list rename after a run** renames the speaker in the transcript like Rename
  globally, plus `merged.sources`, the Include toggle and the speaker→track map.
- **#32 Export** takes several formats at once (comma list → one zip, standard `zipfile`) and shows
  a summary dialog first (formats, limits, padding, edited-line timing, hidden speakers, edited
  count) with "Don't show again".
- **#33 Per-chunk progress:** `transcribe._transcribe_counted` wraps the WhisperX pipeline
  instance's `__call__` for one call and reports chunks done through `chunk_progress` (per
  thread). The bar moves within a track (transcription 90% of its weight, word timing the rest);
  updates arrive per batch of up to 16 chunks. Per-file batch rows move the same way
  (`run_per_file_pipeline(on_chunk=...)`).
- **#34 Batch → editor:** finished files/projects keep their transcript and source path
  (`FileStatus.result`, `ProjectStatus.result`; in memory until restart). "Open in editor" loads it
  into Edit Transcript with playback per track. Routes `/api/batch/{id}/project/{p}[/file/{f}]/result`.
  Follow-up: a project row's buttons (Cancel / Restart / Open in editor) were rebuilt on every
  0.8 s poll, so a click whose press and release straddled a poll was lost. The project head now
  updates in place like file rows do; a button is swapped only when its job changes.
- **#35 Models tab:** Speech / Word-timing sub-tabs with counts, grouped one-line speech rows, a
  word-timing grid by language. 3308 px of scrolling → about 1100 px per tab.

## CLI + MCP server (2026-11-09, #36)

- **One action list** (`backend/actions.py`): plain functions over the HTTP API (stdlib
  `urllib`), whose signatures and docstrings define both interfaces. They start the server if it
  isn't running (detached, log in `backend/tmp/server.log`) and leave it up so models stay loaded.
- **CLI** (`backend/cli.py`, `whispermerger.bat`): one argparse command per action, built from the
  signature (paths positional, lists comma-separated, `--no-x` for on-by-default flags); progress to
  stderr, `--json` for machine-readable output, UTF-8 output even through a pipe.
- **MCP server** (`backend/mcp_server.py`, stdio, `mcp==2.3.0`, where FastMCP is now `MCPServer`):
  the same actions as tools, read-only/destructive annotations, and refusals passed to the model as
  `ToolError` (the SDK hides any other exception's message).
- **Server additions:** `PUT /api/result/{job_id}` stores an edited transcript (`edit_lines`);
  `/api/add-folder` takes an optional `path` (the UI still opens the picker).
- Tested end to end: CLI autostart → transcribe two tracks with names → rename / edit a line →
  export SRT/TXT; folder batch with a subfolder; the same flow over a real MCP stdio client.
  `tests/test_actions.py` runs the actions and CLI against the app in-process.

## Second model in a process ran ~10x slower: fixed (2026-11-09)

Found while timing #23 on a free GPU: whichever speech model loaded *second* in a process ran about
10x slower (large-v3: 7 s first, 60-67 s second, same 7 min clip). CTranslate2 keeps a model's VRAM
after Python drops it, until `unload_model()`; `unload_models()` only cleared the Python caches.
This hit the Portugal punctuation merge (its large-v3 pass), resume after Pause, auto-detect
switching to CAMOES, and every Benchmark model after the first (so Benchmark times were wrong).

`transcribe._release_loaded()` now calls `unload_model()` on the pipelines `_load_model` built, when
the cache replaces its model and in `unload_models()`. Jobs share no GPU lock, so it only does so
when no other thread is mid-transcription (`gpu_user()` marks `transcribe_track` and Benchmark);
otherwise it drops the references as before. Portugal merge on that clip: 79.3 s → 28.5 s.

## Batch size fits the free GPU memory (2026-11-09, #37)

`WHISPERMERGER_BATCH_SIZE` (16) is now a maximum. Right after a speech model loads,
`transcribe._fit_batch` reads free VRAM once and caps the batch at `(free - 0.5 GB) / 0.4 GB`
(`pipe.fit_batch`, applied in `_transcribe_counted`). Measured on the 3080 Ti: on top of the loaded
model a batch needs at most ~0.4 GB per item. With 6.5 GB held by another
process (like LM Studio), 35.7 min of speech: auto batch 6 = 46.9 s vs fixed 16 = 81.2 s (spilling).
**Margin raised 0.3 → 0.9 GB (2026-11-09):** the speech model takes ~0.6 GB more on its first run,
after free VRAM is read. At 0.3 a free 12 GB card picked 16, and with the word-timing model in,
16 spilled 0.4–0.7 GB and ran ~2× slower (CAMÕES and large-v3 alike); a free 12 GB card now picks 14.
Two 7 min pt-PT tracks: 30.7 / 30.6 s (was 32.3 / 38.8), no spill, steady run to run.
Read once per load because CTranslate2 keeps memory it has used, so later readings would shrink.

**Clean sweep (2026-11-09):** large-v3, 20 min English clip, each size in a fresh process after a
warm-up, nothing else on the GPU but Windows + NVIDIA Broadcast (0.8 GB idle). Spill = Windows
shared GPU memory above idle.

| Batch | Time | Speed | Peak VRAM | Spill |
|---|---|---|---|---|
| 4 | 26.3 s | 46× | 6.7 GB | — |
| 8 | 18.1 s | 66× | 7.5 GB | — |
| 12 | 15.9 s | 76× | 8.8 GB | — |
| **16** | **15.1 s** | **80×** | 10.5 GB | — |
| 20 | 20.3 s | 59× | 11.5 GB | 0.3 GB |
| 24 | 39.2 s | 31× | 11.8 GB | 1.4 GB |

16 is the fastest size on a 12 GB card; 12→16 gains only 5%, while any spill costs far more (20 is
25% slower, 24 is 2.6× slower). Transcripts are the same at every size (3066–3073 words). So the cap
of 16 plus fitting to free memory is right, and a batch-size Benchmark isn't worth building: the
only risk is spilling, which the fit already prevents. ~0.32 GB per batch item measured here, under
the 0.37 GB the fit assumes (a little headroom).

## "Cannot copy out of meta tensor" on a first run in a new language (2026-11-09)

Reported: a CLI run in Korean failed right after the word-timing model downloaded; the same command
again worked. Not reproducible on demand (a fresh Korean download then load worked first time), so
the fix covers the confirmed hazard plus a safety net:

- **Cause class, confirmed:** transformers 4.57 always builds models empty on the meta device by
  patching `torch.nn.Module.register_parameter` for the whole process. While a word-timing model
  loaded, 75 modules built on another thread came out empty; two overlapping patches can also
  restore each other out of order. The server builds models on several threads.
- **Fix:** `transcribe.MODEL_LOAD_LOCK` serializes every model build (`_load_model`, `_load_align`).
- **Safety net:** `_load_align` reloads once on a "meta tensor" error (a second load worked when it
  happened) and logs it with the traceback, as `[models] ...`.
- Failed jobs and batch projects now print their traceback to the server console (they only kept
  the message before, so this one couldn't be traced).
- A finished model download reports "Downloaded <model> · loading it"; it used to stop at the last
  99% tick, which looked like the load started before the download finished. It didn't.

Repro note: move the model's folder out of `~/.cache/huggingface/hub` (Korean:
`models--kresnik--wav2vec2-large-xlsr-korean`), then `whispermerger transcribe <uncached Korean clip> --wait`.

## Two transcriptions at once crashed one of them: fixed (2026-11-09)

Found while testing batch buttons: a batch and a second run (another batch, Transcribe & Merge, or the
CLI/MCP) on the shared speech model at the same time failed with `'NoneType' object has no attribute
'sot_sequence'` then `'FasterWhisperPipeline' object has no attribute '__call__'`. WhisperX sets the
model's tokenizer for each run's language and clears it when the run ends, and the per-chunk progress
hook (#33) is put on the model per run, so one run pulled them from under the other.

- **Fix:** `transcribe.GPU_TURN`, one uncached transcription at a time process-wide; the second waits
  (its bar sits at 0% until then). Cache hits don't wait. The Benchmark takes the same turn and says
  "Waiting for the current transcription to finish" when it has to wait.
- Waiting runs don't count as GPU users, so the Portugal two-pass can still fully unload a model.
- Verified: a 2-project batch and a CLI job started together, twice; all finished, no errors.

## Language detection across the file, ask before a big download, word-timing model left the GPU full (2026-11-25, #38)

Reported: an English 2-hour stream that opens with music was guessed as Nynorsk (`nn`, 0.36) from
its first 30 s. That downloaded the 3.9 GB Nynorsk word-timing model mid-job, the GPU then sat at
11.7 of 12 GB, and every later file crawled until the server was restarted.

**Why the GPU stayed full (two causes, both measured).**

- *A leftover stack frame held the model.* `nltk` (imported by WhisperX's alignment module) keeps
  the error of an optional import that failed, and with it the whole call stack that first imported
  it. On a server started by the CLI / MCP with no browser open, that first import happens inside
  the first `transcribe_track` call, so that call's frame lived on with its locals: the run's audio
  and its word-timing model. `_load_align.cache_clear()` dropped the cache's reference, the frame
  kept its own, and the model stayed on the GPU until restart. (With the app open, the Models list
  imports it first, which is why this showed up through the CLI / MCP.) Fix: `transcribe_track`
  clears those locals in a `finally`.
- *A big model sat through the next file's batch.* The batch size leaves 1.3 GB for a word-timing
  model (`ALIGN_MODEL_GB`); the Norwegian ones are 3.9 GB, and the model stays loaded until the
  next file's alignment replaces it, which is after that file's transcription. Fix: a model
  bigger than that room is unloaded right after use (`_drop_align`).

Measured on the 3080 Ti (12 GB), 8 min English clip, large-v3, batch 14, nothing else on the card
(0.5 GB idle). The Nynorsk model was stood in for by the same architecture built from its config
with random weights (963 M parameters, same size on the GPU, no 3.9 GB download). First run in a
fresh process is the "Nynorsk" one, then the same English clip three times:

| | GPU used after the Nynorsk file | Next English files | Spill into system memory | GPU used after them |
|---|---|---|---|---|
| Before | 9.5 GB (4.0 GB of it the model) | 50.0 / 57.2 / 60.7 s | 1.5–1.9 GB each | 9.9 GB, never drops |
| After | 5.5 GB (model gone) | 15.3 / 14.3 / 14.3 s | none | 5.9 GB |

Not covered: with another app holding several GB, the speech model plus a 3.9 GB word-timing
model may not fit together, and that one file's alignment would spill (the files after it don't).

**Detection.** `transcribe.language_probs`: up to 4 spots spread over the file (the middle of each
quarter), 45 s searched at each with the silero VAD (`diarize.speech_spans`), up to 30 s of the
speech found goes to Whisper's language head, probabilities averaged. A spot with under 5 s of
speech doesn't vote; with no speech anywhere it falls back to the first 30 s. Cost is the same
whatever the length: about 2 s of VAD per file plus 4 encoder passes (0.5 s). On a clip
that opens with 45 s of tones and noise: first-30-s guess `en` at 0.29 (a coin toss), new `en` at 1.00.

**Languages I use** (`modelstore.my_languages`, Models tab, saved in `settings.json`, empty by
default; part of the cache key). `transcribe.choose_language`: a guess in the list is accepted; a
guess outside it needs 0.5 (`OUTSIDE_LIST_MIN`), else the best-scoring language of the list is
used. A Portuguese default (`auto_portuguese`) counts as using Portuguese. Empty list: the top
guess stands, as before. CLI / MCP: `list_models` shows the list, `set_my_languages` replaces it
(no languages = empty); unknown codes are refused by the same route the app uses.

**Ask before a big download.** Auto-detect, language not in the list, word-timing model over 1.5 GB
(`ASK_OVER_MB`) and not on disk: `transcribe_track` asks through a per-thread hook
(`transcribe.asking`) instead of downloading. The limit started at 1 GB and was raised the same
day: the usual word-timing models are about 1.26 GB, so nearly every language asked on first use;
now only the unusually big ones ask (the Norwegian ones, 3.9 GB). Answers: download it, continue without word timing
for this file, or use a different language. A language picked in a dropdown, or one in the list,
downloads as before. No hook (a script calling `transcribe_track` directly): no download, line
timings only.

- The wait reuses the pause machinery: `Job._park` / `batch._park` (the body of the old pause
  block), so the GPU is freed and the timers freeze; Cancel ends it (batch, project or the one
  file). The GPU turn isn't held while waiting, so other runs go ahead.
- One answer covers the rest of that file (a job, a batch file or a merged project); the next
  file asks again.
- App: a box under the progress line in Transcribe & Merge, Batch and Label Track (`showQuestion`).
  API: `question` in `/api/progress/{id}` and `/api/batch/{id}`, `POST /api/answer/{job}` and
  `/api/batch/{id}/answer`. CLI / MCP: new `answer` action; `get_progress` / `get_batch` carry the
  question and its choices and say "waiting for your answer"; a `--wait` returns with the question
  instead of hanging.

**Shown.** The progress line gets the choice once detection has run (`track 1/1 · Speaker 1 ·
English 97%`), the finished line too (`done in 18s · English 97%`), and results carry it per track
(`MergedOutput.languages`, in the JSON export).

Verified on the real GPU and a real server (its own port): the numbers above; detection on the
music-first clip and a 2 h 11 min file; and, with the detection result faked to `nn` 0.36 for
marked clips, the whole question flow from the CLI and in the app (a job and a batch): asked, GPU
released and clock stopped while waiting, a wrong language code refused, each answer except
"download" carried out, cancel while waiting. Not run for real: the 3.9 GB download itself (the
"download" answer goes through the same `ensure()` every other model download uses), and Label
Track's question box (same function as the other two tabs). (Both since run for real: see "CLI + MCP against a real server" below.)

## CLI + MCP parity with the app (2026-11-25)

Things the app could do that the CLI and MCP server could not. All are actions in
`backend/actions.py`, so each is a command and a tool.

- **Settings.** `set_auto_portuguese` (pt-PT / pt-BR / leave out for neither) and
  `set_pt_punctuation` (`--on`; without it, off). `list_models` shows both next to `my_languages`.
- **Export options.** `export` takes `min_duration` (shortest SRT subtitle, default 1.0 s) and
  `edited_timing` (`align` / `even` / `whole`, default `align`), the route's own names and values.
  `_export_options` takes them last with those defaults.
- **Transcript files.** `get_transcript` and `export` take an `.srt`, `.txt` or `.csv` as well as a
  job id or `.json`. The parsers (`_parse_srt`, `_parse_txt`, `_parse_csv` in `actions.py`,
  standard library only) follow `parseSrt` / `parseTxt` / `parseCsv` in `frontend/app.js`: the same
  `Name: ` speaker rule, `no_timing` for a TXT line without a timestamp, CSV columns by header name
  or in export order. Tested by round trip (what `export.py` writes reads back as the same lines)
  and compared against the JS parsers on the same awkward inputs. `export` refuses to write over
  the file it is reading (`export talk.srt` would otherwise replace it with a re-wrapped copy).
  `edit_lines` takes a job or a batch result, not a file.
- **Models.** `cancel_download`, `remove_model` (marked destructive), `run_benchmark` (`--wait`, or
  follow the job with `get_progress`) and `get_benchmark`; `list_models` adds `disk_free_mb` and
  each model's `partial` (a stopped download left on disk).
- **Run control.** `cancel`, `pause` and `resume` take a job id or a batch id (a job's route is
  tried first, the batch's on a 404, as `answer` already did; shared in `_run_post`). `cancel` also
  takes `project` / `file` for one part of a batch. `retry_batch` re-runs every failed or canceled
  project, chosen `projects`, or one finished `file`. `get_batch` now gives the `batch_id`, each
  item's `project` and `file` number (from 1; these are what every other action takes) and
  `paused`; `get_progress` shows `paused` too.
- **Batch.** `run_batch` takes `names`, `tracks`, every export option of `export` and `projects`:
  more projects for the same run, each an object with `paths` and whatever differs from the
  call's own settings. Objects were chosen because a project has a dozen settings of its own and
  no flat list holds that; MCP clients pass them as they are, the CLI reads JSON text or a `.json`
  file (the one new argument shape in `cli.py`; a required list such as `paths` may now be empty,
  so `run-batch --projects batch.json` works). Each project is sent with its own export and merge
  options, built from the action's parameters by name, so an option added to `_export_options` and
  to the signature reaches batches without more code.
- **Batch results.** `get_transcript`, `edit_lines` and `export` take `project` / `file` with a
  batch id. New on the server: `PUT /api/batch/{id}/project/{p}/result` and
  `.../file/{f}/result` store an edited batch transcript in memory, like `PUT /api/result/{job}`;
  the files the batch wrote are not rewritten.
- **Merge options.** `transcribe` and `run_batch` (and a batch project) take `detect_conflicts`,
  `backchannel_render`, `backchannel_max_words`, `overlap_min_seconds`, `bleed_window_seconds`,
  `bleed_similarity` and `bleed_prefer_ratio`: `MergeOptionsIn`'s own names, passed through.
- **Server.** `GET /api/benchmark/{job}` also returns the job's `status`. A model id outside the
  catalog is now unknown (404) for download, cancel, remove and use: `whisper:<anything>` used to
  resolve to a model-cache folder of that name, which `DELETE /api/models/...` would then delete,
  whoever it belonged to.
- **Fixed on the way.** `whispermerger --help` crashed on the `%` in a command's description
  (argparse reads it as a format); the CLI now escapes it, and a test prints every command's help.

Not run for real: the Benchmark, a model download and a removal (tests stub them; the actions call
the same routes the Models tab does). Run control, several projects, batch results and merge
options are tested in-process only (the app through its test client, transcription stubbed), not
against a running server. (All since run against a real server: see "CLI + MCP against a real server" below.)

## Option to skip word timing (2026-11-25, #39)

Word timing (alignment) takes as long as the transcription or longer, and a caller that only
needs the text and rough line times had no way to turn it off. Now `word_timing` (default on, so
nothing changes unless asked): `transcribe_track(..., word_timing=False)`, `word_timing` on
`POST /api/transcribe` and `POST /api/batch` (the batch's, and each project's own over it), and
`transcribe` / `run_batch` in `actions.py`, so `--no-word-timing` on the CLI and `word_timing:
false` over MCP, also inside a `run_batch` project. The app got its tick box afterwards (see "In
the app" below).

- **Off:** the existing "keep line timings only" branch. No word-timing model is ensured, loaded
  or downloaded, and the #38 question about a big download is not asked.
- **Cache:** its own tag, `no-words`, in place of `wav2vec2`. The existing `none` tag means "this
  chosen language has no word-timing model"; reusing it would have mixed the two kinds of run for
  such a language. With a separate tag a run with word timing and one without never get each
  other's saved result.
- **Shown:** the track's output has `"word_timing": False`, kept per track in
  `MergedOutput.languages` (new field, default true, so it is in the JSON export), and
  `language_note()` adds it to the finished line and the `language` of a job or batch file:
  `English 97% (no word timing)`, or `English (no word timing)` when the language was chosen. The
  "skip" answer from #38 is marked the same way. A language that simply has no word-timing model
  is not marked (unchanged).
- **Batch:** `ProjectInput.transcribe_fn` (None = the batch's) carries a project's own setting.

Measured on the real GPU (3080 Ti, large-v3, batch 14, 0.9 GB in use by other apps, none of them
computing), own server, a 10 min 9 s file of synthesized English speech, models already loaded,
language auto-detected: **10.1 s without word timing, 20.9 s with it**. Same 1,665 words in the
same order. Lines differ: 28 lines averaging 21.8 s without (one per stretch of speech, as Whisper
returns them) against 95 averaging 5.8 s with (alignment also splits into sentences), so a caller
that wants short paragraphs gets coarser stamps. The server console showed "no word-timing model
used ... keeping line timings only" for the runs without it; GPU memory in use was not a clear
signal either way (5.3 to 5.6 GB in both cases). Running each again returned its own saved result.

**In the app:** a **Word timing** tick box, on by default, with a one-line note of what off costs.
Transcribe & Merge has it under Merge options, above Language (`#opt-word-timing`); Batch has it
under Output with the other per-project defaults (`#batch-word-timing`), and each project's
"Override output settings" row has its own, which starts as the batch's and is sent as that
project's `word_timing` (a project that does not override sends none, so it gets the batch's).
Both boxes are remembered per tab in `wm-settings`, like the Language choice. No new result UI:
the finished line and a batch file's message already carry "(no word timing)". Checked in a
browser on an own server with a 25 s clip of synthesized English: both boxes survive a reload,
unticked they send `word_timing: false`, the Transcribe & Merge run ended "Done in 9s · 1 track ·
English 100% (no word timing)" with the whole clip as one line, and in a two-project batch the
project on the batch's setting ended "English 100% (no word timing)" while the one overriding it
back on ended "English 100%".

Not covered: Label Track (`/api/diarize`) has no such option, on purpose. It transcribes each
speaker's labeled regions joined into one clip and puts every line back on the timeline from its
word times. Without them a line is a stretch of up to about 30 s of that joined clip, so it can
start in one region and end several regions later, across the other speakers' turns: lines come
out in the wrong order and get flagged as overlaps. Passing the option through is a few lines;
making the result usable needs lines cut at region ends, which is not. (Read from the code, not
run.)

## CLI + MCP against a real server, and rough edges (2026-11-26)

Everything from the two sections above, run for real: an own server on its own port, driven by
the CLI and by an MCP client over stdio (the `mcp` package's stdio client starting
`mcp_server.py`). Test audio: two-speaker dialogues spoken by the Windows voices into a
two-track `.mkv` (one voice per track), 1 min 51 s and 14 min 45 s. GPU: large-v3, with other
apps holding about 1.1 GB; no timings are claimed here.

**Ran, both from the CLI and over MCP, and passed:** `transcribe --wait` on the two-track file,
then `get-transcript`, `edit-lines` (rename, line text, delete, a wrong line refused) and `export`
(all four formats, and reading an exported `.txt` back); `pause` (GPU released, clock stopped),
`resume` and `cancel` on a running job and on a running batch, `cancel --project`; `run-batch`
with three projects (one with word timing off, ending "(no word timing)", one per-file, one
merged), `get-batch`, `retry-batch` (all canceled, one file, chosen projects), batch results by
`--project` / `--file`; `run-benchmark` / `get-benchmark` (17 models); `list-models`,
`download-model`, `cancel-download` (leaves a partial), resuming it, `remove-model` (full and
partial), `use-model` and back; `set-my-languages`, `set-auto-portuguese`, `set-pt-punctuation`
(wrong values refused), `cache-stats`, `clear-cache` (on that server's own cache folder), `status`.

**#38 for real:** with only the language guess faked to Norwegian Nynorsk / Norwegian at 36% (no
Norwegian voice to speak a clip), a job asked before the 3.9 GB word-timing download and `answer
... download` from the CLI downloaded it and finished; a batch asked the same over MCP and the
`answer` tool did the same with the other Norwegian model. In a browser, Label Track showed the
same question box under its progress line; "Use this language instead" carried on in English and
the box went away. (The file was added by answering the page's file-picker request with the
add-path route; a page can't drive the server's own file dialog.) Both big models were removed
afterwards.

**Fixed:**

- A batch id given to `get-transcript`, `export` or `edit-lines` without `project` / `file`
  answered "404: unknown job". It now says it is a batch id and lists the batch's projects and
  their files by number (`_result` in `actions.py`); nothing is picked for you.
- A wrong `backchannel_render` came back as the server's raw 422. `transcribe` and `run-batch`
  (a batch project too) now answer "backchannel_render is one of parenthetical, separate, skip"
  before anything starts (`_merge_options`).
- Retrying a project that is still running (or queued) was accepted, and reset it under the run.
  `POST /api/batch/{id}/retry` refuses it with 409 and the project's number and name, so the app
  gets the same answer as the CLI and MCP.
- After a whole-batch cancel, the files of a per-file project that hadn't started stayed
  "queued" in a canceled batch (the project itself said canceled). They now end canceled too
  (`_mark_canceled` in `batch.py`, also used when a project is canceled before it runs).
- The Word timing note (Transcribe & Merge, Batch) wrapped below about 1280 px. At note size
  (12 px) it now sits beside the box down to about 1100 px and on one line of its own under it
  down to about 985 px.

**Seen, left as they are** (the first four are fixed since, see "Four oddities from the live
test" below)**:** a project canceled during its last track still writes that file, so
it ends "canceled" with its one file "done", and `get-batch` (which lists file rows) shows done;
`run-batch` counts source files where `get-batch` counts rows (a merged project of two files is 1
there); pausing a job that is waiting for the GPU takes effect once it gets it, so its clock runs
until then; `add-files` prints each file's tracks as a raw list. `edit-lines` still takes only a
job or batch result, not a transcript file: where the edited copy would go is a decision of its
own (an `--out` file, a copy next to the source, or a result held on the server).

## edit-lines on a transcript file (2026-11-26)

`edit_lines` (`edit-lines`) takes a transcript file as well as a job or batch id: a WhisperMerger
`.json`, or an `.srt`, `.txt` or `.csv`, read by the same `_merged` as `get_transcript` and
`export`, then edited by the same code as a job (rename, a line's text / speaker / start / end,
delete, the `edited` flag on a changed text). Its first parameter is now `source`, like theirs
(it was `job_id`). The edited copy goes to `out`, a `.json` file the caller names, written
straight from the transcript with `json.dumps`, so nothing is lost: flags, word timings and
anything else in a `.json`. It needs no server. Refused with a plain message, before any edit:
a file without `out`, `out` that is the source (`samefile`, as `export` checks, so a path that
differs only in case counts on Windows), `out` not ending in `.json`, and `out` with a job or
batch id. An existing file at `out` is overwritten, as `export` does.

The files it writes carry a top-level `"edit_lines_copy": true`, and such a file may be edited in
place (`out` left out or the same file), so edits in a row are one call each. The mark is safe
everywhere else: `_merged` reads `.json` with `json.loads` and keeps every key, and the server's
`MergedOutput` ignores keys it doesn't know, so `export` of a marked file writes the same bytes
as of the same file without the mark, and its own `.json` export comes out without it.
`get_transcript --full` shows the file as it is, mark included.

## Four oddities from the live test (2026-11-26)

- **Canceled during the last track.** A file of a one-transcript-per-file project whose cancel
  (of the file, its project or the whole batch) arrived while its last track was being
  transcribed was still merged and written, so it showed "done" in a project that said
  "canceled". It now ends "canceled" with nothing written, as a cancel between tracks always did,
  and as a joined project already behaved. The track that was running still finishes and is
  cached, so a retry is immediate. `on_done` in `batch.py` asks `cancel_pending`, the cancel
  question without the pause stop (`is_cancelled` parks on a pause, and a pause during the last
  track must still write the file first).
- **File counts.** `get_batch` counted its items, `run_batch` source files, so two files joined
  into one transcript were 2 in one and 1 in the other. Both count source files now: a joined
  project is one item that counts as every file in it, in `files` and in `done`. The server
  reports each project's `sources` (`ProjectStatus`, `ProjectStatusOut`); the app doesn't use it.
- **Pause while waiting for the GPU.** A run blocked on `GPU_TURN` had no checkpoint, so a pause
  (or a cancel) landed only once it got the GPU: a job's clock ran until then and it then parked
  holding the turn; a batch file transcribed its whole track first. `_gpu_turn` now waits in
  half-second steps and reports "waiting" on each one, and that report is the checkpoint: a job
  parks or stops in `_set_progress`, a joined batch project in its guard, and a per-file batch
  project in `on_chunk` (new check). Nothing is held while it waits. `unload_models` does nothing
  for a thread in that wait (`_chunk.waiting`): the models on the GPU are the running run's, and
  dropping them under it is what made the next load slow. So "paused · GPU released" there means
  the run has let go, not that the GPU is empty.
- **`add-files` on the command line.** `_human` in `cli.py` printed a list inside a list item as
  Python text (`tracks=[{'track': 1, ...}]`). An item's plain values now go on its line and any
  list or object in it below, indented: one line per track. `--json` and MCP are unchanged.

Tests: 209 pass, 4 new (each fails on the old code). `add-files` was run through the real CLI on
a server of its own; the other three were not run on the real GPU (about 8.9 of 12 GB was in use
by other apps at the time).

## One spelling for "canceled" (2026-11-27)

A single transcription job reported `cancelled` (two l) as its status and message, while
batches, model downloads and all the app's wording said `canceled`. A caller checking for a
canceled run had to know both. Everything a user or caller sees now says `canceled`: the job
status (`JobStatus.CANCELED`, renamed to match `Status.CANCELED` in `batch.py`) and message, the
`get_progress` help text (CLI and MCP), the check in `_wait_job` and the app's checks in `app.js`
and `labeltrack.js`. Internal names (`is_cancelled`, `batch.cancelled`, `Cancelled`,
`JobCancelled`) are unchanged. There is no fallback for the old spelling.

Tests: 210 pass, 1 new: `transcribe --wait` still exits with code 1 when its job is canceled.

## A pause waits for the end of the track (2026-11-27)

A single Transcribe job, a batch project joined into one transcript, and the Benchmark checked for
a pause while they held `GPU_TURN`, the one-run-at-a-time lock. A pause asked for mid-track then
parked inside the lock, so every other run said "waiting for another run to finish" for the whole
pause. Parking also unloaded the model under the track: when audio was left in that track, the job
failed after resume with "The model for this translator was unloaded".

Now a pause waits for the end of the track it is on (its transcription and word timing), as a
batch with one transcript per file and Label Track already did. Until then the run shows
"pausing" (`paused` true, `gpu_freed` false); then it parks outside the lock, the GPU is released,
the clock stops and other runs can take their turn. Cancel is unchanged: it still stops a track
part-way, at the next chunk, also while the run is pausing.

- `_gpu_turn` (`transcribe.py`) marks the thread while it holds the turn, and `holding_gpu_turn()`
  says so. `Job._set_progress` and `_gate` in `batch.py` don't park while it is true. That covers
  every check inside the turn: the per-chunk progress, a joined project's guard, and the progress
  of a model download mid-run (a pause there lands after the track; Cancel still stops the download).
- The Benchmark takes the turn once per model, through `_gpu_turn`, so its check between models is
  outside the lock. Another run can now take its turn between two models; each model still
  starts cold, so the timings compare.
- Waiting for the GPU is now a checkpoint for Label Track and the Benchmark too: they report
  "waiting" every half second like the other runs, so a pause or a cancel there takes effect at
  once instead of after they get the GPU. Label Track's line also shows what Auto-detect chose
  ("transcribing A (1/2) · English 97%").
- With Auto-detect, a pause asked for while the language is being detected lands before that
  track's transcription starts (a job, a joined project, Label Track): detection and
  transcription are two turns, and the report of the chosen language between them is outside the
  lock. Nothing of the track is lost; its model loads again on resume.
- Wording: `pause` and the "paused" line in `get_progress` / `get_batch` (CLI and MCP), the pause
  routes, the app's "Pausing… (current track finishes)" and the README now say the track finishes
  first, not the file.

Tests: 225 pass, 8 new, and the 4 that were expected to fail now pass with their marks removed.
Five tests written for "another run takes its turn the moment the job is paused mid-track" (a job,
a joined batch project, the Benchmark, and the last-batch and second-batch cases) now check the
chosen rule instead: the whole track runs before the pause lands, the lock is free while parked,
and the result is complete after resume. New: cancel still stops a job and a joined project
mid-track while pausing; a pause during a download mid-run lands after the track (job and batch);
cancel stops that download; Label Track and the Benchmark pause and cancel at once while waiting
for the GPU; "pausing" is seen during the track's second batch, then "paused · GPU released". Not
yet run on the real GPU.

## A canceled row says how far it got (2026-11-27)

A canceled file in a batch said only "canceled", even when some of its tracks had already been
transcribed. Nothing of it is written either way, but those tracks are in the cache (a server
run always passes it, and a track's result is saved as soon as that track finishes), so a retry
reuses them. The status stays "canceled"; the message now says how far it got, for example
`canceled · 1 of 2 tracks transcribed, kept for a retry`. A row canceled before any of its tracks
finished (before it started, or while waiting for the GPU on its first track) still says
`canceled`.

- Batch: `FileStatus.transcribed` and `ProjectStatus.transcribed` count the tracks whose
  transcription returned in this run (a wrapper around the project's transcribe function in
  `_process_project`); `ProjectStatus.tracks` is a joined project's track count. `_canceled` gives
  the message, used by `on_skip` (a file canceled between tracks, during its last track, or while
  waiting) and `_mark_canceled` (a project or whole-batch cancel). A file row and a joined project
  say it; a one-transcript-per-file project's own row still says "canceled". A retry resets the count.
- A single Transcribe & Merge job says the same: the `/api/transcribe` route counts its finished
  tracks and the cancel carries the message (`canceled_message` in `jobs.py`, shared with the
  batch). The app shows a canceled job's message instead of a fixed "canceled". Label Track and
  the Benchmark are unchanged.
- `get_progress` and `get_batch` pass the message through, so the CLI and MCP show it; their help
  text and the README give the example.

Tests: 231 pass, 6 new: a file canceled (by itself, its project or the whole batch) during its
first track or its last one; a joined project likewise; rows canceled before they started; rows
canceled while waiting for the GPU; a retried row counts again; and the job and a batch file
through `get_progress` / `get_batch`.

## Retry, all-canceled batches and paused rows (2026-11-27)

Three rough edges from a live test on the real GPU.

- **A plain retry picks up canceled or failed files.** In a one-transcript-per-file project, a
  canceled (or failed) file doesn't stop the project finishing "done", so a plain `retry-batch`
  found no failed or canceled project and was refused ("no failed or canceled projects to
  retry"), while `--projects 1` worked. The retry route (`/api/batch/{id}/retry` with no projects)
  now also takes every finished project that has a failed or canceled file; `_reset_ps` already
  re-queues only those files, so the done ones are left alone. It is refused only when nothing
  anywhere failed or was canceled ("nothing failed or canceled to retry"). The app's Retry button
  uses the same route and now counts those projects too.

- **Everything canceled reads "canceled".** A batch whose only project was canceled with
  `cancel --project` ended "done", while a whole-batch cancel ended "canceled". Now a finished
  batch is "canceled" when it was canceled or every project in it ended canceled
  (`_ended_canceled`, used where `BatchRegistry.run` finishes the batch). One level down, a
  one-transcript-per-file project whose files all ended canceled, each on its own, is "canceled"
  (its message is still the tally, e.g. "2 canceled"). A mix stays "done". Retry and restart
  work after it as before (they start the worker whenever the batch isn't running), the `--wait`
  loop already stopped on "canceled", and the app treats a canceled batch as ended, as it did.
- **Restart a file of a canceled project.** Found while checking the above, and older than it:
  restarting one file of a project canceled as a whole did nothing, because the project's cancel
  stayed set and canceled the file again at once. `restart_file` now clears it when the project
  is canceled.

- **The row in progress says "paused".** A batch paused while its file waited for the GPU said
  "GPU released", but the file's row kept saying "waiting for another run to finish". Now, while
  the batch is parked for a pause (`_gate` in `batch.py`), the row mid-run says "paused": the
  running file of a one-transcript-per-file project (and so that project's line, "a.mkv ·
  paused"), or a joined project. On resume it gets its previous line back, as `_asker` does for
  a question. This holds for every pause of a batch, between tracks as well as while waiting.
  `get_batch` passes it through (CLI and MCP), and the app already shows a row's message.

Tests: 238 pass, 7 new: a canceled file, then a failed one, each run again by a plain
`retry_batch` while the done file isn't; batches whose projects were all canceled, some
canceled, then retried; a per-file project with all its files canceled, then one restarted, and
a mix; a file of a project canceled as a whole restarted; a batch paused between tracks shows
"paused" on the file row and on a joined project, and a batch paused while waiting for the GPU on
the file row, each back to its line on resume; and the same through `get_batch`. Two older tests now expect "canceled"
for a batch whose only project, or only file, was canceled.

## A pause with another run waiting left a model on the GPU (2026-11-27)

Found in a live test on the real GPU (large-v3, 12 GB card). An idle server normally holds one
speech model plus the word-timing model (about 4.6 GB). After a run was paused mid-track while
another waited for the GPU, the idle server held about 8.2 GB until shutdown, and the next model
load had so little room that its batch size dropped from 14 to 2.

Cause: a run now parks outside its GPU turn, so the waiting run takes the turn the moment the
paused run's track ends and becomes a GPU user before the paused run unloads. `unload_models` then
took its fallback for "another thread is transcribing": it dropped the speech model from `_loaded`
and the model cache without `unload_model()`. CTranslate2 keeps a model's GPU memory until
`unload_model()`, so that model stayed on the GPU, unused and forgotten, and the next load made a
second copy.

- `unload_models` (`transcribe.py`) now frees the models only while it holds the turn: at once
  when the turn is free (or is its own: the pt-PT second pass, the Benchmark), otherwise it leaves
  everything loaded for the run on the GPU and `_gpu_turn` frees them when that run's turn ends.
  Asking for it and ending a turn are one step (`_unload_lock`), so the request can't be missed.
- So after the other run's track nobody uses them and they come off the GPU, and "paused · GPU
  released" holds. If that run has another track, it loads the model again for it (one load, a
  few seconds); what it loads stays cached after it ends, as after any run, and the paused run
  reuses it on resume.
- A pause while waiting for the GPU still leaves the running run's models alone (`_chunk.waiting`).
  Choosing another speech model (`use-model`) while a run is mid-track also goes through this, so
  it no longer leaves the old model behind either.

Live check on the real GPU, same sequence (a two-track job paused mid-track while a two-track job
waits, the second finishes, the first resumes and finishes), used memory with about 1.8 GB used by
other apps: before, 6.7 GB after one plain transcription and 10.3 GB idle after the sequence; now,
6.5 GB and 6.5 GB, batch size 14 for every load. A pause with no other run still drops to 2.1 GB.

Tests: 239 pass, 1 new: the paused run parks while the other run is already transcribing on the
same model; the other run finishes, nothing is left loaded while the first stays paused, and after
resume there is one copy, the cached one. The test for a run paused while waiting now also checks
that it asked for nothing to be unloaded.

## An ended run no longer says "pausing" (2026-11-27)

A run paused and then canceled before the pause landed (seen with a Benchmark) ended "canceled"
but `get-progress` still showed `paused: "pausing: ..."`, and the app's Transcribe and Label Track
lines would have shown "pausing…" instead of the canceled message. The pause request stays set on
the run; the routes now report `paused` only while the run is queued or running
(`/api/progress/{id}` for a job, `/api/batch/{id}` for a batch), so `get_progress`, `get_batch`
(CLI and MCP) and the app all stop showing it once the run is done, failed or canceled.

Wording: a job's "pausing" line said "the track being transcribed finishes first", which is wrong
for Label Track (the speaker finishes) and the Benchmark (the model it is timing finishes). It now
reads "pausing: the track being transcribed (Label Track: the speaker, Benchmark: the model)
finishes first"; a batch only runs tracks, so its line is unchanged. The app's lines were already
right (Transcribe: the track, Label Track: the speaker; the Benchmark has no Pause button there),
and the README says it as `pause` does.

Tests: 240 pass, 1 new: a job and a batch paused then canceled show no pause in `get_progress` /
`get_batch` or the routes, and the "pausing" wording of each.

## A canceled file stops part-way through its track (2026-11-27)

A single job and a joined batch project stopped at the next chunk of audio after a cancel, but a
project with one transcript per file only checked while the file waited for the GPU: otherwise
the cancel landed between tracks or after the last one, and the row went on saying "running ·
track 2/2" (about 22 s in a live test). Now a cancel of the file, its project or the whole batch
stops the track being transcribed at its next chunk there too, as for a job.

- `on_chunk` in `_process_project` (`batch.py`) checks on every chunk. Mid-track it asks
  `cancel_pending`, which never parks, so a pause still waits for the end of the track; while
  waiting for the GPU it still asks `is_cancelled`, which pauses or cancels at once, as before.
- The file ends "canceled" with nothing written. The interrupted track isn't counted or cached;
  the finished ones are, and the message says so (`canceled · 1 of 2 tracks transcribed, kept for
  a retry`). A file cancel lets the other files go on; a project or batch cancel stops as before.
- A file canceled while the batch is pausing now reads "canceled" at once: in
  `run_per_file_pipeline` (`pipeline.py`) a file cancel is looked at before the project / batch
  check, which parks on a pause. The batch then parks before the next file.
- Word timing has no per-chunk report, so a cancel during it still lands when the track ends (the
  check in `on_done` covers the last track), as for a job. Wording: `cancel` (CLI and MCP), the
  cancel routes and `BatchRegistry` docstrings, the README, and the app's batch Cancel button,
  which said "current file finishes" and now says "Canceling…", like the job's.

Tests: 245 pass, 5 new, in `test_pause_gpu_turn.py` with a fake model that reports every chunk: a
file, a project and a batch canceled in the second track's second chunk stop at that chunk (the
first three fail on the old code), a pause mid-track still waits for the end of the track, and a
file canceled while the batch is pausing. One older test in `test_actions.py` expected the running
track to finish and count ("2 of 2"); it now expects "1 of 2". Live on the real GPU (large-v3, a
14 min and a 2 min two-track file, own server and cache): `cancel --file 1` four seconds into
track 2 ended the file 2.5 s later, the polling included; the other file was written; the
interrupted track wasn't cached (the next batch transcribed it again); a whole-batch cancel took
the same 2.5 s.

## A canceled Benchmark keeps what it timed (2026-11-27)

A Benchmark canceled part-way returned no results, though some models had been timed: the list
was only handed over when the run finished. Now `benchmark.run` fills a list the route keeps
(`app.state.benchmarks`, by job id), so `/api/benchmark/{job_id}` (`get_benchmark`, CLI and MCP)
returns the models timed so far, with the run's status, "canceled". The same list keeps them when
the Benchmark fails part-way (status "error"), and it also shows the rows so far while it runs.

- The app's Benchmark screen shows that partial table under "canceled · the models timed before
  that:" (or "error: ..."); with nothing timed it says "canceled" or the error, as before.
- `run_benchmark` with `wait`: a run canceled or failed meanwhile is still an error (exit code 1,
  like `transcribe --wait`), and its message now gives the job id for `get_benchmark`. The
  docstrings (CLI help, MCP descriptions) and the README say so.
- A cancel still lands between models: the model being timed finishes and is kept.

Tests: 246 pass, 1 new (fails on the old code): the real `benchmark.run` with a fake model,
canceled after its first model, then failing on its second, then canceled during `run-benchmark
--wait`. One older test's stand-in for `benchmark.run` takes the new argument. Live on the real
GPU (own server and cache): canceled once two of the 17 models were timed, `get-benchmark` gave
`canceled` and both models (English and European Portuguese rows); `run-benchmark --wait`
canceled from outside exited 1 with the job id. The app's screen was not opened.

## A batch paused, then canceled, runs when retried (2026-11-27)

A batch paused and then canceled kept its pause request (`BatchStatus.paused`), which is only
reported while a run is going. A `retry-batch`, or a restart of one file, started a new run that
parked at its first checkpoint: "paused · GPU released", with nothing running until Resume was
pressed, although nothing showed a pause before the retry. `retry` and `restart_file` in
`BatchRegistry` now clear the pause along with the cancel when they start a new run, so it runs
to the end. A retry queued while the batch is still running keeps that run's pause, as before.

A single job paused and then canceled needs no change: it ends "canceled" with its thread gone,
the GPU turn free, nothing loaded and its clock stopped; there is nothing to retry.

Tests: 248 pass, 2 new: a batch paused, parked, then canceled, run again by `retry` and (another
one) by `restart_file`, each ends done (each half fails on the old code); a job paused, parked,
then canceled leaves nothing behind (passes on the old code too). Not run on the real GPU.

## A retry while a canceled batch is still stopping (2026-11-27)

A batch canceled mid-track needs a moment to stop: the track stops at its next chunk, or at the end
of its word timing, which can take much longer. A `retry-batch` or a restart of one file sent in
that moment saw the batch still running and was queued, but the canceled run then dropped its
queue. What the retry had reset was swept up as canceled (a failed project lost its error and
said "canceled") or, for a restarted file of a finished project, stayed "queued" for good.

- Now it is refused while the batch is stopping (canceled and still running, `stopping` in
  `batch.py`): `retry` and `restart_file` in `BatchRegistry` return False, and both routes answer
  409 "the batch is still stopping; try again in a moment" before any other check. So the CLI,
  the MCP tool and the app's per-row Restart buttons give that message; the app's batch Retry
  button only appears once the batch has ended. A retry once it has stopped runs as before, also
  after a pause then a cancel.
- Refusing was chosen over keeping the retry for later: while the batch stops, the rows being
  canceled still read "running", so a plain retry couldn't pick them yet and a retry of them is
  refused as still running; keeping it the same as a retry a moment later would mean postponing
  those choices until the run stops.
- Found while checking: a re-run queued while the batch ran, then a batch cancel, could leave rows
  "queued" too (a restarted file of a finished project, or a project waiting behind a re-run). The
  canceled run now marks what it drops canceled (`_cancel_queued`).

Tests: 252 pass, 4 new (each fails on the old code): a retry and a restart while the batch is
stopping are refused and run once it has stopped, with and without a pause first; a restart queued
before a batch cancel ends canceled; and the same refusal through the CLI, MCP and the routes. Not
run on the real GPU.

## Canceling one project or file while the batch is paused (2026-11-27)

A cancel of one project or one file of a batch that was paused, or still pausing, was answered but
did nothing until Resume: the row kept saying "Canceling…", and a canceled file could even start
its next track before it stopped. A whole-batch cancel already worked at once. The batch's
checkpoint (`_gate` in `batch.py`) parked for the pause before the project's or file's own cancel
was looked at, and the park only ended on Resume or a whole-batch cancel.

- `_gate` no longer parks while the project or file in progress is canceled, and a park ends when
  it is: the item stops at once ("canceled" with how many tracks were transcribed, nothing written,
  no further track), then the batch parks again before anything else starts.
- A file's own cancel is now checked after the checkpoint instead of before it (between tracks in
  `run_per_file_pipeline`, and while waiting for the GPU in `on_chunk`), so a park ended by that
  cancel is seen.
- With nothing left to do, the batch ends instead of parking: the end of a one-transcript-per-file
  project and the end of the queue check for a cancel without parking. So a pause asked for
  during the last track of such a project now lets the batch end "done"; a pause before the next
  project, or before a joined project's merge step, still parks.
- A project or file that has not started yet and is canceled while the batch is paused still
  shows "canceled" when the queue reaches it (after Resume). Marking it at once would let a
  Restart or Retry re-queue it while the current pass still holds it, so it could run twice.
- Wording: `cancel` (CLI and MCP), the README and the `BatchRegistry` docstrings say so.

Tests: 256 pass, 4 new in `test_pause_gpu_turn.py` (each fails on the old code): a file and a
project canceled while the batch is parked (the file: the batch stays paused and the next file runs
after Resume; the project: the batch ends), the last file canceled while the batch is pausing ends
the batch, and a joined project canceled while pausing after its first track stops at once.
Live on the real GPU (large-v3, own server and cache), through the CLI: `cancel --file 1` while
parked landed 0.7 s later (polling included), the batch stayed paused and the next file started
only after `resume`; `cancel --project 1` of a joined project while parked ended the project and
the batch 0.6 s later; a joined project of the 14 min file canceled while pausing, during word
timing, ended "canceled" when that track ended (9 s) without parking. In the app (Edge, headless,
muted), a file's cancel while "Paused · GPU released" read "canceled · 1 of 2 tracks transcribed"
0.2 s after the click, the batch clock stayed frozen and the next file waited for Resume. While
parked before it, that next file's row reads "running · paused", as with any pause between files.

## The batch clock on a re-run (2026-11-27)

After a Retry, or a Restart of one file, the batch's clock read 0 s while the re-run went, and
after a batch that had been paused it could stay at 0 s at the end too ("0s elapsed" beside a
file "done in 7s"). A re-run set a new start time but kept the earlier run's end time (so the
clock read the end before the start, shown as 0) and that run's paused time (taken off again).
`BatchRegistry.run` now starts each run's clock afresh: start now, no end, no paused time. So a
re-run's clock counts up live from its start, leaves out only its own pauses and ends on its own
working time, as `elapsed` in `get_batch` (CLI and MCP) and the app's "elapsed" show. It is the
re-run's time, not the total over all runs, as the per-project and per-file clocks already were.

Tests: 257 pass, 1 new in `test_batch.py` (fails on the old code): a batch paused for a while, canceled,
then run again by a retry and (another one) by a restart, counts while the re-run goes and ends
on the re-run's time. Live (own server): a batch paused 5 s, canceled, then retried read 0.0, 0.5,
1.0 ... 6.5 s during the retry, beside the project's "done in 7s".

## A canceled run left the last run's transcript on screen (2026-11-27)

On Transcribe & Merge, after a run was canceled (or failed), the transcript of the run before it
and its Export button were still showing below the progress line, easy to take for the canceled
run's result. The result panel was shown when a run finished but never hidden. Now a new run hides
it as it starts (`runPipeline` in `app.js`), and it is shown again only when that run is done, with
its own transcript. Label Track had the same thing and gets the same line (`runTranscribe` in
`labeltrack.js`). Nothing else on the page changes. Checked in the app (Edge, headless, muted):
a finished run's transcript, then a second run canceled, leaves only "canceled" on screen. Label
Track was not run in the browser (it needs regions marked on a waveform).

## A refused batch button says why in plain words (2026-11-27)

The batch screen's Retry and per-row Restart buttons showed a refusal as the server's raw answer,
for example `Restart failed: {"detail":"the batch is still stopping; try again in a moment"}`. A
small helper in `app.js`, `errorText`, takes the sentence from `detail` (or the raw text when there
is none), and those buttons use it. The per-row Cancel buttons (a project, a file) ignored a refusal
and stayed on "Canceling…"; they now show "Cancel failed: ..." the same way and can be pressed
again. A refusal there only happens for an unknown batch, for example after the server restarted.
Checked in the app against a real server restarted mid-batch: "Restart failed: cannot restart that
file" and "Cancel failed: unknown batch / project / file". The batch Retry button was not pressed
into a refusal (it uses the same helper).

Still raw where a request fails elsewhere: starting a batch, a run on Transcribe & Merge or Label
Track, the folder picker and scan, and Export.

## Every refusal in plain words, and a longer wait in one test file (2026-11-27)

The remaining thirteen places that read a refused request's raw answer now use `errorText` too, with
the same words in front as before. On screen these are Export, the file pickers (Transcribe & Merge,
Batch, Label Track), the folder scan, starting a run or a batch, and on Label Track combining files
and speech detection (`labeltrack.js` gets the helper as `window.errorText`). Three of the thirteen
are the progress checks on Transcribe & Merge, Batch and Label Track: their message is never shown.
The first and last show their own waiting line and Batch changes nothing, and all three try again.
A request the server rejects as badly formed has no single sentence in `detail`, so it still shows
raw.

In `test_pause_gpu_turn.py`, `_until` now waits up to 10 seconds by default (was 3), after one test
failed once on a cold start. No call there waits for something that should not happen, and calls
with their own limit keep it, except the 3-second one in
`test_a_joined_project_canceled_while_the_batch_is_pausing_stops_at_once`, which is 10 seconds too.

Tests: 257 pass in about 73 seconds, in two of three full runs after the change. In the other,
`test_an_ended_run_shows_no_pause_and_the_wording_fits_every_run` (`test_actions.py`) failed; it
did not fail again in 23 further runs of that file. It had a race in the test: it paused before the
run had reached the held transcription, so the run could park at once and report "GPU released"
where the test expects "pausing". This was confirmed by forcing it, and fixed in 31a6479. Which
check failed in that one run was not recorded, so the link is very likely but not proven. Both
scripts pass `node --check`; the pages were not opened in a browser.

## A run the server no longer knows ends the wait (2026-11-27)

When the server was restarted during a run, the page kept asking for that run's progress, got
"unknown job" (404) every time and treated it like a busy server: Transcribe & Merge and Label
Track showed "working… waiting for the server" for ever and Batch changed nothing, with the Run
button disabled. Now a refused progress check (any 4xx answer) ends the wait the way an ended run
does: Run is usable again and Pause and Cancel are hidden. The page says, for example, "the server
no longer knows this run (unknown job), probably because it restarted · press Transcribe & Merge
to run it again", and on Batch "The server no longer knows this batch (unknown batch), probably
because it restarted. Press Run batch to run it again." No answer, a timeout or a 5xx answer still
means a busy server and keeps the waiting lines. The Benchmark did not hang on a refusal but showed
nothing and stopped on a script error; it now says the same thing. In `app.js` the batch loop's
ending is now one `finish` used for both endings. Checked in the app (Edge, headless, muted, own
server on its own port and cache): with the server stopped, Transcribe & Merge kept "working…
waiting for the server" and Batch kept its buttons; after the restart both showed the sentence with
Run usable again. Label Track and the Benchmark were not run in the browser. Tests: 257 pass.

## The Benchmark waits for the server, and a badly formed request in plain words (2026-11-28)

When the server gave no answer during a Benchmark (not reachable, no reply within 15 seconds, a 5xx
or an unreadable answer), the page stopped on a script error: "Benchmark downloaded models" stayed
disabled and Cancel stayed on screen until the page was reloaded. The same went for the request for
the results at the end. Now both keep asking, with the waiting lines Transcribe & Merge uses
("working… waiting for the server", later "still working… first-run model load can take a few
minutes (watch the server window)"). A 4xx answer still ends the wait with "the server no longer
knows this benchmark (...)", now for the results request too. However the run ends, a script error
included, the Run button is usable again and Cancel is hidden; Cancel is also hidden once the run is
over and only the results are still to come. A start that cannot reach the server says "couldn't
reach the server to start — is it still running?".

A request the server rejects as badly formed (HTTP 422) showed as raw JSON. `errorText` in `app.js`
now turns it into one sentence naming each field, for example `the request was not understood:
"paths": Field required`, so every place that uses the helper shows that, the Benchmark's start
included.

Checked in the app (Edge, headless, muted, own server on its own port and cache, with the benchmark
itself faked, so no model was loaded): no connection, a 500, a non-JSON answer and a request that
never answers, each followed by recovery; the same for the results request; a 404 on either; an
answer that makes the script fail; Cancel; the three failed starts; the server stopped and started
again mid-run; and four real 422 answers. Label Track was not run in the browser (it gets the
sentence through the same helper). Tests: 257 pass; both scripts pass `node --check`.

Two places still read a refusal's `detail` their own way, so a 422 there showed `[object Object]`:
"Open in editor" on a batch result, and the Download, Resume, Cancel, Use and Remove buttons in the
Models tab. Both now use `errorText`, so a refusal that is not JSON shows its own text there too,
and the old fallback wording appears only when there is nothing to show.

## Descript, Premiere Pro and DaVinci Resolve transcripts (2026-11-28)

Edit Transcript, `get-transcript`, `export` and `edit-lines` open the plain-text transcripts
these three editors write, all `.txt`. The layout is told by content, not extension: the first
line that looks like a time decides, and WhisperMerger's own `[start --> end]` TXT is checked
first, so its own `.txt`, `.srt`, `.csv` and `.json` load exactly as before.

- **Descript:** `[00:00:03] Name: text`, one start per line in whole seconds. Lines before the
  first time (a title and its `===`) are skipped; a line without a time joins the line before.
- **Premiere Pro:** `00:00:01:06 - 00:00:03:08`, then the speaker, then the text.
- **DaVinci Resolve:** `[01:00:00:23 - 01:00:02:10]`, then the speaker, then the text, indented by
  a space. A closing `]` lost in a hand edit is tolerated.
- For both frame layouts a block with one line, or whose first line starts with a space, has no
  speaker; text over several lines is joined with spaces. A `;` before the frames is read as
  drop-frame.

**Frame rate, per file.** Premiere and Resolve times end in frames, so a file in those layouts
shows **Frame rate** next to *Attach audio*: 23.976, 24, 25, 29.97, 30, 50, 59.94, 60 or
*Custom…*, which takes any number above 0. Zero, a negative or an empty value is refused with
"The frame rate must be a number above 0, such as 24, 25 or 29.97." A WhisperMerger file or a
Descript file shows no such setting. Changing the rate reads every time again from its frame
counts, kept per line when the file loads, not from the rounded seconds; a time changed by hand
since is kept. The default is 30, one constant per side (`FRAME_RATE` in `frontend/app.js` and
in `backend/actions.py`). The CLI and MCP take it as `--frame-rate` / `frame_rate` (any number
above 0, default 30) on `get-transcript`, `export` and `edit-lines`; other files ignore it.
Times are kept to the millisecond, rounded half up on both sides.

**How a frame time becomes seconds.** The frames are counted at the whole-number rate the
labels use (24 for 23.976, 30 for 29.97, 60 for 59.94) and divided by the real rate. So at 29.97
an hour of labels is 3603.6 s of audio: this is how a non-drop-frame 29.97 timeline runs, and
reading it as 30 instead puts the end of an hour about 3.6 s early. Drop-frame (`;`) skips frame
numbers 0 and 1 (0 to 3 at 59.94) every minute except each tenth, so its labels keep to the
clock (01:00:00;00 is 3600.0 s). The rate is used exactly as given (29.97, not 30000/1001); the
difference is 3.6 ms per hour, under a frame.

**Decisions** (each easy to change):
- **Descript end times:** a line ends where the next one starts. The last line lasts 0.4 s per
  word, at least 1 s (`LAST_LINE_PER_WORD` / `_LAST_LINE_PER_WORD`).
- **Resolve's one-hour start:** removed automatically, by the whole hours the first line starts
  in (01:00:05:00 becomes 5 s, not 0). Applies to Premiere too. A file starting below one hour
  keeps its times. The older Transcript Merger subtracted the first line's start instead, which
  moves every line when the first sound is not at the timeline's start.
- **Sound labels:** a Resolve entry without a speaker, such as `(Phone Ringing)`, stays its own
  line with its text as written and the speaker `Speaker`, the name every format here gives a
  line without one. Lines with a speaker keep it (`Speaker 1`, `Unknown`).
- **Drop-frame:** read from the `;` on each time, for 29.97 and 59.94 only (other rates have no
  drop-frame). A `:` at 29.97 is read as non-drop-frame.
- **Round trip:** WhisperMerger exports only its own formats. A Premiere file exported as TXT
  comes out as WhisperMerger's TXT, which opens again with the same lines and times; nothing is
  written back in the Descript, Premiere or Resolve layouts.

Page and backend share the same rules, in functions side by side: `txtLayout` / `parseLayout` /
`tcFrames` / `frameSeconds` in `app.js` and `_txt_layout` / `_parse_layout` / `_tc_frames` /
`_frame_seconds` in `actions.py`. Checked: tests for telling the layouts apart, their lines and
times, frame times at 23.976, 24, 25, 29.97, 30, 59.94, drop-frame, and `frame_rate` through the
actions, the CLI and MCP (refusals included); 261 tests pass. The page's parser, run in Node on
18 sample transcripts in these layouts (and 7 other text files, read as none of them) at seven
rates, gave the same lines, speakers and times as the backend's, every one. A Resolve sample read at 30 gave the same 34 start times as the older
Transcript Merger. In the app (Edge, headless, muted, own server on its own port): one file of
each layout opened, a Premiere file's times changed from 1.2 to 1.25 s at 24 and to 1.251 s at
23.976, a custom 0 was refused with the sentence, and a WhisperMerger TXT opened with no frame
rate setting.

## An added line lands in the gap after its line (2026-11-28)

Before, Edit Transcript had one *+ Add line* button in the toolbar. It always added at the very
end of the list, starting where the last line in the list ended, 1 second long, with the speaker
picked in the toolbar's *Speaker* menu, no text and no flags, whatever lay around it. Now each row
has a **+** that adds a line after that row, and *+ Add line* adds one after the last line, both
placed by one rule:

- It starts where the line it follows ends and lasts 2 seconds (`NEW_LINE_SECONDS`, one constant
  per side, in `frontend/app.js` and `backend/actions.py`).
- When the next line starts within those 2 seconds, it ends where that line starts: a 0.5 s gap
  gives a 0.5 s line. A longer gap still gives 2 seconds, never the whole gap. After the last line
  it is 2 seconds.
- **The next line** is the first line, of any speaker, that starts at or after the new line's
  start. A line already under way at that point (another speaker talking over the end of the line
  before) doesn't count, since speakers overlap in a multi-speaker transcript. So after Ana's
  0 to 5 s, with Bo's 4 to 9 s under way and the next line at 10 s, the new line is 5 to 7 s.
- After a line with no timing (a TXT opened without timestamps), the new line has none either:
  start and end 0 and the *no timing* mark, until its times are typed in. Before, it got 0 to 1 s
  with no mark.
- The new line is empty. A row's **+** gives it that row's speaker; *+ Add line* keeps the
  toolbar's *Speaker* menu, as before.

`edit-lines` adds a line too: `--add-after N` (`add_after` for MCP) adds it after line N, placed
by the same rule, with `--text`, `--speaker` (default: line N's speaker), and `--start` / `--end`
to set its times instead (a `--start` alone is placed by the rule from there). `--add-after -1`
adds it before the first line, starting at 0. The result carries `added_line`, the new line's
number; every later line moves down one. Refused, each in one sentence: `--add-after` with
`--line` or `--delete` ("give line (to change or delete a line) or add_after (to add one), not
both"), a number out of range ("no line 99: add_after is a line number from 0 to 11, or -1 to
add before the first line"), and an end at or before the start. The rule lives in `newLineEnd`
in `app.js` and `_new_line_end` in `actions.py`, side by side.

**Decision** (easy to change, one line on each side): when a line starts exactly where the new
one would start, so there is no gap at all, the new line still gets the full 2 seconds and
overlaps that line. The alternatives were a line of no length (start equals end, which exports
badly and is hard to see), or refusing to add one. With the next line defined as above, this case
only arises when two lines touch; a line that started earlier never blocks the new one. Very
small gaps give very short lines (a 0.05 s gap gives a 0.05 s line), as the 2-second cap asks.

The new line goes into the list straight after the line it follows, so where another speaker's
line started earlier but ends later, the list is briefly not in start order; nothing re-sorts it,
as before. Checked: tests for a large gap, a small gap, the last line, no room, a line of another
speaker under way, a TXT without timing, explicit start and end, before the first line, the
refusals, and the add through the CLI and MCP; 262 tests pass; `app.js` passes `node --check`. In
the page (Edge, headless, muted, the page served on its own port with no app server, as Edit
Transcript reads files in the page): after 0 to 5 s with a line under way, 5 to 7 s; in a 0.5 s
gap, 12 to 12.5 s; where the next line starts at once, 12.5 to 14.5 s; after the last line, 15 to
17 s; in a TXT without timing, 0 to 0 with *no timing*.

## Bleed loudness ratio on simulated bleed (2026-11-28)

A measuring job, nothing changed in the app: the defaults (`bleed_window_seconds` 1.0,
`bleed_similarity` 0.7, `bleed_prefer_ratio` 2.0) and the merge rules are as they were. Two dev
scripts were added in `backend/`: `bleed_sim.py` writes the test recordings and `bleed_study.py`
transcribes each file once and re-runs only `merge()` over the saved results for each ratio.

**How loudness is compared today.** While a run still has a track's temp wav (mono, 16 kHz), it
keeps the mean square of the samples per 50 ms (`loudness_profile`). For two lines flagged
`bleed_suspected` (different tracks, starts within 1 s, `difflib` text ratio at least 0.7), each
track's RMS is taken over the stretch where the two lines overlap in time (`span_rms`), and the
louder line gets `preferred` only when it is at least `bleed_prefer_ratio` times the quieter one.
It is plain sample level: no allowance for one microphone's gain being set higher than the other's.

**Method.** A 28-line dialogue (14 lines per voice), spoken by the two installed Windows voices
straight into wav files, one voice per track, 2 min 11 s per file (1 min 45 s with the overlaps),
turns 0.5 to 1.0 s apart, both
voices set to the same loudness, a −70 dBFS noise floor on each track. Each track also gets the
other voice as bleed. Grid: 4 filters (4th-order low-pass at 6 kHz; at 3 kHz; at 3 kHz with a small
room, two early reflections and a 0.3 s tail; at 1.5 kHz with a 0.5 s room) × 6 levels (3, 6, 12, 25,
35 and 50% of the direct voice's amplitude, the direct path of the room kept at that level) = 24
files, the delay cycling through 1, 4, 8 and 15 ms. Controls: no bleed; the same lines with seven
true overlaps (the next voice starting 0.3 to 2.5 s after the other starts, different words); and
that overlap file with 12% and 25% bleed (3 kHz with room, 8 ms). Transcription as a run does it
(`extract_tracks`, `transcribe_track`, `loudness_profile`), large-v3, English, word timing on, no
cache. Each transcribed line was matched to the script by its words. One file (3 kHz with room,
35%) was also run through the CLI on its own server, port and cache: 27 lines preferred at 2.0 and
11 at 2.5, the same as the study script.

**Bleed flagged, and the measured ratio.** Each cell: pairs flagged / bleed copies transcribed (of
28 lines) · median measured ratio, direct line over bleed copy.

| filter | 3% | 6% | 12% | 25% | 35% | 50% |
|---|---|---|---|---|---|---|
| 6 kHz | 20/28 · 33 | 28/28 · 16.7 | 28/28 · 8.3 | 28/28 · 4.0 | 28/28 · 2.9 | 23/28 · 2.0 |
| 3 kHz | 22/26 · 33.5 | 26/28 · 16.9 | 28/28 · 8.4 | 27/28 · 4.0 | 23/28 · 2.9 | 21/28 · 2.0 |
| 3 kHz + room | 24/27 · 27.7 | 19/27 · 13.9 | 26/28 · 7.1 | 26/28 · 3.5 | 27/28 · 2.5 | 27/28 · 1.7 (1.6–1.9) |
| 1.5 kHz + room | 3/23 · 27.8 | 18/25 · 13.5 | 24/28 · 6.9 | 26/28 · 3.3 | 23/28 · 2.4 | 25/28 · 1.6 (1.4–1.8) |

**Direct line marked preferred**, of the flagged pairs, all four filters together:

| ratio | 3% | 6% | 12% | 25% | 35% | 50% |
|---|---|---|---|---|---|---|
| 1.2 | 69/69 | 91/91 | 106/106 | 107/107 | 101/101 | 96/96 |
| 1.5 | 69/69 | 91/91 | 106/106 | 107/107 | 101/101 | 84/96 |
| 2.0 | 69/69 | 91/91 | 106/106 | 107/107 | 101/101 | 43/96 |
| 2.5 | 69/69 | 91/91 | 106/106 | 107/107 | 65/101 | 0/96 |
| 3.0 | 69/69 | 91/91 | 106/106 | 107/107 | 0/101 | 0/96 |
| 4.0 | 69/69 | 91/91 | 106/106 | 47/107 | 0/101 | 0/96 |

The bleed copy was never marked preferred, at any ratio. Controls: nothing flagged as bleed in the
no-bleed file or in the true-overlap file (their line pairs read 0.23 to 0.38 alike, far under
0.7). In the overlap files with bleed, the bleed under the other person's own speech was not
transcribed at all (14 of 28 lines), so it caused no duplicate and no wrong pick; the other lines
behaved like the 3 kHz-with-room files.

**What the numbers say.** The measured ratio is close to 1 divided by the bleed level (25% gives
4.0, 50% gives 2.0); room echo lowers it by about a fifth (up to 30%), and the low-pass and the
delay change it very little. So the ratio is in effect a cap on bleed level: at 2.0 a pick is made
up to about 50% bleed without echo and about 40% with it, at 1.5 up to about 65% and 55%. Here 1.5 picks 84 of the 96 loudest-bleed pairs where 2.0
picks 43, with no wrong pick at either. What a lower value risks is not seen here, because both
microphones had the same gain: a microphone set louder raises the bleed it picks up by the same
factor, and the bleed copy is marked preferred whenever it comes out at least the ratio times
louder than the original, so a lower ratio needs less gain mismatch for that.

**Other things found.**

- Even 3% bleed is usually transcribed as a full, correct line. Only the muffled 3% file (1.5 kHz
  with room) lost a few (23 of 28 transcribed).
- The 1-second window misses most of the unflagged pairs: of 84 bleed copies transcribed but not
  flagged, 65 failed only on the window (same words, line starts 1.0 to 4.4 s apart, because the
  faint copy is timed differently), 14 failed on both window and similarity, 5 on similarity only.
  The muffled 3% file had 3 of 23 flagged. Re-running the merge with a wider window on the same
  results: 591 of 688 transcribed bleed copies flagged at 1 s, 632 at 2 s, 646 at 3 s, 656 at 5 s,
  still nothing flagged in either control and no wrong pick.
- Whisper sometimes wrote 20 to 25 seconds of one track as a single unpunctuated line, the no-bleed
  control included (there it joined one speaker's lines across the other's turn). In 5 bleed files
  (6 kHz at 3% and 50%, 3 kHz at 35% and 50%, 3 kHz with room at 6%) that line also holds the other
  voice's bleed words, which are then not flagged.

**Caveats.** A simulation is not a room: two synthetic voices at equal loudness, equal mic gains,
a simple filter and room, no background noise beyond a floor, one dialogue, one model. Real bleed
also changes as people move and turn. Any new value should be confirmed on a real two-microphone
recording with bleed before it becomes the default. Not tested: two people saying the same words
at the same time (that would read as bleed), unequal mic gains, other speech models, Auto-detect.
To repeat: see "Tests" in the README.

## UI review, first batch: messages that were hidden, grey or fleeting (2026-11-28)

Seventeen small fixes from the 28 November UI review ("Batch 1: safe quick wins"), all in the page
(`frontend/`), no server change. Refusals use the existing `errorText` and the existing red `.err`
style; the shared rule for every sentence comes in a later batch.

- **Edit Transcript:** a dropped or chosen file it cannot read now says so in red right under the
  drop area, in plain words ("This file isn't a transcript WhisperMerger can read: the JSON is cut
  off or not valid."). Before, the sentence went into the folded paste section and nothing seemed
  to happen. Pasted text still reports in the paste section. The start screen reads "Open a
  transcript" and names WhisperMerger, Descript, Premiere Pro and DaVinci Resolve. The
  `bleed_suspected` chip reads "possible bleed", and chips no longer wrap.
- **Transcribe & Merge and Label Track:** a refused file picker after the first file now shows in
  the Input or Files panel (it went to the hidden start screen). A finished run whose transcript the
  server no longer has says "The run is done, but the server no longer has its transcript (unknown
  job). Press … to run it again." and keeps the Transcript panel closed, instead of a script error.
  A failed or refused run's sentence is red, as is "the server no longer knows this run"; Label
  Track shows the reason under the bar too, not just "error". A good result looks as before.
- **Label Track:** assigning regions updates the status to "2 of 5 regions assigned"; the "file 2"
  marker on a joined waveform stays on one line; on a wide window the tab now uses the full width
  (the cap sat on the page container, not the tab).
- **Batch:** Run batch scrolls to the Progress panel once it has content. The pause line and the
  editor's line-play menu use words instead of ▶ and ⏸ ("Paused · GPU released", "Line play: this
  speaker"). An empty project says "click Add files / folder", as the button is named.
- **Models:** "Loading models…" while the list loads, and "Couldn't load the model list: … Try
  again" (with a button) when it cannot. The three settings saves check the answer: a refusal says
  "Couldn't save this setting: …" beside the control and the controls show the value in force.
  Benchmark refusals and failures are red. A downloading word-timing row puts its bar on a line of
  its own, so the language name stays whole (the rows beside it in the grid grow with it).
  CAMÕES rows no longer read "no punctuation accuracy".
- **Clear cache:** a refusal leaves "failed" in red on the button until the next refresh, with the
  reason on its hover text; before, a grey "failed" vanished after 2 seconds.

Checked: 262 tests pass; `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless and
muted, against a server on its own port and folders, with every refusal, run, result and download
faked in the browser: each state above, plus the good result, the paste section and the loaded
model list next to them. Not checked: real runs and downloads, the speakers, narrow windows.

## Is the GPU free, and an idle server lets go of it (2026-11-28)

For another program that wants the GPU and drives WhisperMerger through the CLI or MCP. Before,
`status` only said whether the server was up, and an idle server kept its models on the card
(about 4.6 GB with large-v3 and English word timing).

- **`status`** keeps `running` and `url` as they were, and with the server down answers exactly as
  before (it never starts it). While it runs it also reads `GET /api/gpu` with a 2 s timeout;
  slow, failing, garbled or an older server: the two fields alone. New fields: `gpu_busy`,
  `busy_with` (a list of `{kind, id, state}`, kind `transcription` / `batch` / `benchmark`, and
  since 2026-11-30 `label_track`, see the section on Label Track runs),
  `models_on_gpu` (`{speech, word_timing}`) and `gpu_memory_mb`. The endpoint answered in 2 ms.
- **Busy** means a run that uses the GPU or holds a place for it: a job (Transcribe, Label Track,
  Benchmark) that is `pending` or `running`, or a batch that is `queued` or `running`. Its `state`
  reads `queued`, `running`, `pausing` (asked, the track still finishing), `paused` (GPU released)
  or `waiting for your answer`. A run waiting for another run's GPU turn is `running`. Idle: every
  job and batch `done`, `error` or `canceled`. A model download on its own doesn't count: it uses
  no GPU and holds no place in the run queue (one inside a run counts as that run).
- **`gpu_memory_mb`** is what Windows' "GPU Process Memory" counter gives for the server process
  (as Task Manager shows it): the speech model, PyTorch's models and working memory, and the CUDA
  context, not the whole card. nvidia-smi says N/A per process on a Windows display card (WDDM),
  and PyTorch can't see the speech model (CTranslate2), so neither would do. `null` if unreadable.
- **`release-gpu`** (`release_gpu` for MCP; not marked destructive, nothing is lost): refused while
  anything is busy, naming each run (`a transcription is running, a benchmark is queued and a batch
  is paused; nothing was released: cancel them or let them finish first`). Otherwise it frees the
  models the way a pause does (`_free_models`, under `GPU_TURN`), but at once or not at all: when a
  run took its turn since the check, `a run has just started on the GPU; nothing was released`, and
  that run keeps its models (no unload is left for the end of its turn). Result: `released`,
  `unloaded`, `gpu_memory_mb_before` / `_after`, `message`; no model loaded is a success that says
  so; the server down gives `the server isn't running; there is nothing to release`.
- **The races.** A run arriving during the unload waits for the GPU turn (its line says "waiting
  for another run to finish" for the fraction of a second), then loads fresh models; it can't pick
  up a half-freed one, since models are only loaded inside the turn. A release asked for as a run
  starts is either refused as busy, or finds the turn taken and leaves everything alone.

**Measured** on the 3080 Ti (12 GB), own server on port 8791 with its own cache and upload folders,
large-v3 (the default), English, word timing on, a 2 min 2 s two-track recording from the earlier
live checks, cache cleared before each run. Other programs held 1.6 to 2.0 GB; at least 10 GB was
free before every run.

| | `gpu_memory_mb` | card used (nvidia-smi) |
|---|---|---|
| idle, before any job | 0 | 1,745 MB |
| after a job (models loaded) | 4,624 | 6,328 MB (+4,583) |
| right after `release-gpu`, and 2 s later | 342 | 2,043 / 2,029 MB (+298 / +284) |

The counter and the card agree within about 45 MB (the other programs move a little too). About
0.3 GB stays with the server after a release, its CUDA context and libraries, until it stops; the
card was back at 1,631 MB once the server was stopped. That remainder grows with each load and
unload: 342 MB after the first release, 538 MB after the 13th (about 15 MB per cycle), and the
loaded figure 4,624 to 4,852 MB. Pause/Resume and the Benchmark free and reload the models the
same way, so they likely do the same (not measured).

The next run after a release: 9.3, 10.0, 9.4 and 9.2 s (job time); with the models already loaded:
5.2, 5.4, 5.9 and 5.3 s. So a release costs the next run about 4 s (3.3 to 4.8 s). The first run
of a fresh server took 15.7 s (imports and first load).

Live races, a release and a job sent from one process at five offsets: three times the release
went first (0.2 s), the job registered during or just after it and finished in 9 s with the models
loaded again; twice the job registered first, the release was refused as `a transcription is
running`, and the job finished in 5 s on the loaded models. All five transcripts were complete (27
lines). Also through the real CLI with `--json`: `status` down, idle with and without models,
running and paused; `release-gpu` down, idle with and without models, refused running and paused.

Checked: 305 tests pass (43 new in `test_release_gpu.py`: status down, idle, busy in each state
for each kind, ended runs, a slow or failing answer; release idle, busy in each state, down, no
model, two at once, the CLI and MCP; the two races on the fake speech model). Not checked: the
"just started" refusal live (the window is a few milliseconds; covered by a test), a word-timing
model other than English, a batch or Benchmark live, other cards and drivers.

## UI review, the look: colours, type, help lines and delete buttons (2026-11-28)

The owner's answers to the 28 November UI review's questions on the look (B3, C4, and the parts
of the older Transcript Merger worth bringing over), all in the page (`frontend/`) and `DESIGN.md`,
no server change. Code and `DESIGN.md` now agree on each point.

- **Label Track speaker colours:** speaker 1 stays blue; speakers 2 to 8 are rose, sky, plum, deep
  cyan, lavender, ice and orchid, chosen to stay clear of the done-green, overlap-amber and
  error-red and of the unassigned grey (the closest two speakers are further apart than the closest
  two of the old list). `DESIGN.md` records them as the one exception to the meaning-only colour
  rule.
- **Grey, not amber:** the CANCELED chip in Batch and the "no timing" chip in the editors are muted
  grey. Transcribe & Merge and Label Track already wrote "canceled" in grey. Amber stays for overlap
  and, recorded in `DESIGN.md` as "needs your attention", for the question box before a large
  download and the warning lines before Run batch or Export.
- **Type:** the 20 px start-screen titles and the 26 px progress percent stay, and `DESIGN.md`
  allows exactly those two. The Export summary's heading is now the small grey capitals of every
  other heading. Field captions went from 11 to 12 px, still grey.
- **Help lines:** one short grey line under each merge threshold (Transcribe & Merge and Batch) and
  each Export limit (Chars/line, Max lines, Min dur, Pad), for example "Shorter subtitles stay up
  this long". Hover text is unchanged. Rows with help lines line their boxes, buttons and checkboxes
  up by the caption.
- **Delete buttons:** Clear cache, Remove speaker, Remove line, Remove project, Remove file (Batch,
  Transcribe & Merge, Label Track) and Remove model share one look: a faint red tint at rest,
  red border and text on hover.
- **Background and gradients:** `DESIGN.md` now gives the real background, #0e1014. The progress
  bars are flat blue and the header ends on the plain hairline, as `DESIGN.md` bans decorative
  gradients.

Checked: 305 tests pass; `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless and
muted, against servers on their own ports and folders (the page before and after), at 1440 and
800 px: Label Track with eight speakers on a recording made with a Windows voice (speech detection
ran for real), and faked canceled, question, Export summary and Batch states, the help lines, and
each delete button at rest and on hover. Screenshots are in `ui-review\2026-11-28\after-look\`. Not
checked: real runs, light or high-contrast Windows themes, colour-blind simulation.

## UI review, second batch: one way to report state (2026-11-28)

The 28 November UI review's "Batch 2" (B1, B7, A2, A7, A10, A13, B2, C9), all in the page
(`frontend/`), no server change.

- **One sentence for every refusal and failure (B1).** `failText` in `app.js` builds "Couldn't <do
  what>: <reason>." (a capital, a full stop), shown in the red `.err` style beside the control that
  was pressed; `showError` puts it in a line right after a control. About 50 places use it: the
  pickers and the folder scan, starting a run or a batch, a failed run, Export, Retry and each batch
  row's Restart, Cancel and Open in editor, the Models buttons and Download all, the Benchmark, Clear
  cache, the settings saves, Attach audio, Choose folder, speech detection, Duplicate, and a
  transcript that can't be read. Places that said nothing (Attach audio, Choose folder, a picker the
  server doesn't answer, Export when the server doesn't answer) now say so. "The server no longer
  knows this run (…), probably because it restarted. Press … to run it again." reads the same on
  every tab. Progress notes stay grey: Batch's "Scanning folder for audio/video…" is now the Add
  files / folder button's label while it scans.
- **No browser pop-ups (B7).** `confirmBox` is an in-page box in the Export summary's style, used by
  Clear cache, Shutdown, Remove speaker, Detect again, Download all and, on Label Track, any change
  to the files that rebuilds the waveform. It opens with the confirm button focused, so Enter
  confirms and Escape cancels, and focus goes back to the pressed button. "+ Add speaker" opens a
  name box in its place (Enter or Add adds, Escape or Cancel closes; digits typed there are not
  speaker keys). Export's three problems are sentences under its row. No `alert`, `confirm` or
  `prompt` is left in `frontend/`.
- **Batch while it runs (A6, A7).** The Projects and Output panels fold into one line, for example
  "2 projects · D:\Transcripts" with an Edit button, which opens them again, as does the batch's
  end. Retry's refusal and the "no longer knows this batch" sentence sit in the Progress panel's
  button row; a row's Restart, Cancel or Open in editor refusal goes on a line under that row and
  stays while the row updates. The Run batch line keeps the setup refusals and a refused start.
- **Nothing looks live after a run (A10).** Transcribe & Merge's stage dots: canceled, failed or lost
  marks the stage reached (grey dot) and lights none; while paused that stage stays lit with a
  hollow dot (pausing keeps it lit); done marks all three done, as before. Batch: once a paused
  batch has released the GPU, what was running reads "Paused" (neutral chip) and the counts say
  "1 paused"; a batch the server lost greys its last progress and its rows can't be pressed.
- **The same progress line everywhere (B2).** Label Track has Transcribe & Merge's compact line (bar,
  percent, Pause, Cancel, the message under it; what the percent counts is on the bar's hover text),
  without the PROGRESS heading, the 26 px percent or the copy beside the button. The Benchmark gets a
  bar and percent under its buttons and the elapsed time in its line. Done reads "Done in 8s ·
  2 tracks · English 97%", "Done in 8s · 2 speakers · English 97%" and "Done in 1m 35s · 17 models
  timed", each in green; canceled shows the server's message with a capital ("Canceled · 1 of 2
  tracks transcribed, kept for a retry"), and Batch rows' messages start with a capital too.
- **Label Track files (A2, A13).** A refused join puts the file list back to the files on the
  waveform and says which file couldn't be added, in the Files panel. Adding, moving or removing a
  file, or choosing another track, asks first when regions have speaker labels. A new waveform hides
  an earlier run's line (done, canceled or a red failure) unless a run is still going.
- **Pause wording (C9).** "Pausing… (finishing the current track)" on Transcribe & Merge and Batch
  (Batch's button now reads just "Pausing…", like the others), "Pausing… (finishing the current
  speaker)" on Label Track, and "Paused · GPU released" on all three.

Checked: 305 tests pass; `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless and
muted, against a server on its own port and folders, with every run, refusal, download, Benchmark
and join faked in the browser (Label Track's waveform from a generated tone): each state above, the
confirm box at each place with the mouse, Escape and Enter, the name box, pause, resume, cancel,
retry, the download question on Transcribe & Merge and Batch, and the good runs next to them. Not
checked: real runs, windows narrower than 1440 px, a screen reader. Label Track's server message
for a canceled run is "canceled" alone: the page shows how far it got when the server says so,
which needs a server change.

Merged with the look changes and the Label Track lanes and ruler: a confirm box whose action deletes
or throws work away (Clear cache, Shutdown, Remove speaker, Detect again, a Label Track rebuild) has
the red-tinted danger button as its action instead of the blue one, and `DESIGN.md` now describes
the confirm box and the error sentence rule as components.

## Failed files in a finished batch, Label Track's cancel count, refused Pause or Cancel (2026-11-28)

The 28 November UI review's A5, and two gaps left by the second batch.

- **A batch project with failed or canceled files (A5).** A one-transcript-per-file project that
  finished with a failed or canceled file showed the green DONE chip, and the summary counted it as
  complete. Its chip now says how many of its files are done ("1 of 3 done"), red when a file failed
  and grey when files were only canceled; the summary counts it as not complete ("1 of 3 projects
  complete · 1 done · 2 partly done"). The Retry button counts the files it runs again ("Retry 3
  files"), not projects. Server: each project in `/api/batch` gains `files_done`, `files_failed` and
  `files_canceled` (`source_counts` in `batch.py`; a project joined into one transcript counts as
  every file in it). Its `status` is unchanged, so such a project is still "done" there.
- **CLI and MCP:** `get-batch` / `get_batch` gain `failed` and `canceled` beside `files` and `done`,
  counted in source files the same way; `failed` plus `canceled` is what a plain `retry-batch` /
  `retry_batch` runs again. Nothing was renamed or removed. What `retry-batch` runs is unchanged:
  a test checks that a project with a failed, a canceled and a done file runs only the first two.
- **Label Track's cancel says how many speakers were done.** A canceled run read "Canceled" alone;
  it now reads "Canceled · 1 of 3 speakers transcribed, kept for a retry" (grey), as Transcribe &
  Merge does for tracks. The finished speakers are cached, so running it again reuses them.
- **A refused Pause, Resume or Cancel says so.** Before, a refusal or no answer left the page silent
  (and Cancel stuck on "Canceling…"). Now one red sentence: "Couldn't pause: unknown job." under the
  bar and its buttons on Transcribe & Merge and Label Track, "Couldn't pause the batch: …" beside
  Batch's buttons, "Couldn't cancel the Benchmark: …" beside its Cancel; "the server didn't answer"
  when it doesn't. The button is usable again, and the line empties on the next one that goes
  through (`sendControl` in `app.js`).

Checked: 307 tests pass; `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless and
muted, against a server on its own port and folders, with runs, batches and the Benchmark faked in
the browser and Pause and Cancel sent to the real server (which refuses the made-up runs), or left
unanswered, or answered: each state above. Not checked: real runs, a narrow window.

## UI review, Edit Transcript rows, narrow windows and Label Track lane names (2026-11-28)

The 28 November UI review's B5, B6 and C1, a Label Track lane fix and a clean-up, all in the page
(`frontend/`) and `DESIGN.json`, no server change.

- **Frame rate (B5).** For a Premiere or Resolve file the Frame rate menu is a field of its own on
  the line under Load another and Attach audio, with the caption "Frame rate (fps)" above the box
  like every other field; the Custom box sits beside the menu and a refusal beside them.
- **Export name (B5).** A transcript opened from a file with no source recording in it (a Descript,
  Premiere or Resolve file, or an SRT, TXT or CSV) exports as "<opened file's name> Transcript
  (…)", for example "Interview cut 3 Transcript (…)", instead of "transcript Transcript (…)". An
  earlier " Transcript (…)" in the name is dropped, as for WhisperMerger's own files.
- **Row buttons (B6).** Each row's delete button shows a bin instead of an "×", so it no longer
  looks like the "+" turned 45 degrees, and it stands after a wider gap (20 px) than the one
  between play and "+" (6 px). It keeps its faint red tint.
- **Typing after adding (B6).** After a row's "+" or the toolbar's button the typing cursor is in
  the new line's text box, and the new line is scrolled into view.
- **The toolbar's add button (B6).** It reads "+ Add line at end" and, like a row's "+", gives the
  new line the speaker of the line it follows (the last line), no longer the Speaker menu's choice,
  which belongs to Rename globally and Remove speaker. Its hover text says so.
- **Narrow windows (C1).** Tab names stay on one line. Below 1240 px the subtitle "word-level
  transcripts, local GPU" is left out; below 1060 px the tabs move to a second header row. The page
  no longer scrolls sideways at 900 or 700 px (it measured 912 px before). Batch's project buttons
  (Add files / folder, Remove project) stay on one line, its name box giving way. Below 900 px the
  editor's time boxes are 100 px with 12 px figures, so the Text column keeps more room.
- **Label Track lane names.** In Split lanes a lane's name tab (swatch, name, count) sits on a
  line of its own above its well instead of over the well's left end, so a region that starts near
  0:00 can be seen and clicked from its very start. Each lane is 18 px taller.
- **Clean-up.** The unused `.lane-ruler` and `.lane-axis` style rules are gone (the lanes' ruler is
  a canvas). `DESIGN.json` now gives the real background, #0e1014, 12 px field captions, the
  speaker hues exception, amber's "needs your attention" and the two type sizes allowed above
  17 px, as `DESIGN.md` does.

Checked: 305 tests pass; `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless and
muted, against a server on its own port and folders, at 1440, 1100, 900 and 700 px: every tab
empty, Transcribe & Merge and Batch with a file added, Edit Transcript with made-up Premiere,
Resolve and Descript files (the export names, the "+" and "+ Add line at end" cursor, a refused
custom frame rate), and Label Track with Split lanes on a generated two-voice recording, speech
regions faked so one starts at 0.02 s. Not checked: windows narrower than 700 px or lower than
900 px, zoomed lanes, a screen reader, real runs.

Merged with the failed-files and refused-control changes above. A refused custom frame rate now
reads "Couldn't change the frame rate: it must be a number above 0, such as 24, 25 or 29.97. The
times are still read at 25 fps.", naming the rate in use; the refused number stays in the box to
be corrected, and the line empties once a rate is taken. Checked together in Edge, headless and
muted, at 1440, 1100, 900 and 700 px: the refusal lines under the progress bar (Transcribe & Merge,
Label Track with Split lanes) and beside the buttons (Batch, the Benchmark), Batch with a "1 of 3
done" project and "Retry 2 files", Label Track's canceled line, and Edit Transcript; none pushes a
control off the side or overlaps another, and no tab scrolls sideways. 307 tests pass.

## Region and line edges inside sound: measured (2026-11-28, #40 part 1)

A measuring job, nothing changed in the app. New dev script `backend/edge_clip_measure.py` (with
`tests/test_edge_clip_measure.py`, 20 GPU-free tests): `run` transcribes and merges each track as
Transcribe & Merge does and detects speech per track as Label Track does; `sim-truth` renders each
voice of `bleed_sim.py`'s files alone, as the true answer; `table` prints the tables below. Run it
again after part 2 for the before and after.

**Where each edge comes from today.**

- **Label Track regions:** silero-VAD (`detect_speech` in `diarize.py`), used as it comes, with the
  library's defaults (the app passes none): speech above 0.5 probability (off below 0.35), 30 ms
  padding added to each side (`speech_pad_ms`), gaps under 100 ms bridged (`min_silence_duration_ms`),
  regions under 250 ms dropped (`min_speech_duration_ms`), 32 ms steps.
- **Line times:** WhisperX's word timing (`whisperx.align` in `transcribe_track`; English uses the
  wav2vec2 base model, 20 ms steps). A line is one sentence: its start is the start of its first
  aligned letter, its end the end of its last aligned letter. Digits and symbols have no letters to
  align, so a line ending in "$4,000" ends where the word before it ends (550 ms early in the test
  file). WhisperX's own speech detection (pyannote, onset 0.5, offset 0.363, 30 s chunks) only
  chooses what audio Whisper hears, not the times. `merge()` keeps the times as they are.
- **Word times:** the same alignment, first and last letter of each word.
- **Padding:** `pad_segments` (`pad_seconds`, default 0) widens every line by a fixed amount at
  export only (all formats, and SRT word cues); the minimum cue duration (1.0 s) lengthens short SRT
  cues at the end. Neither looks at the audio, and nothing touches regions or saved word times.
- **`loudness_profile`** (`extract.py`): mean square per 50 ms per track, kept only for the bleed
  pick; nothing uses it for edges.

**Method.** Each track's own audio (mono, 16 kHz, as the app extracts it) is cut into 10 ms frames.
A frame is quiet when it is under the track's noise floor (10th percentile of the frames that are not
digital silence) plus 6 dB, or more than 40 dB under the track's loud speech (95th percentile),
whichever is higher. Silence is at least 50 ms of quiet frames. For a start, the *cut* is the sound
between the nearest silence before it and the start; for an end, between the end and the nearest
silence after it. An edge sits *inside sound* when its cut is at least 20 ms. When the nearest
silence lies past the middle of the same speaker's neighbouring line, region or word, the edge is
counted as *no silence before the neighbour* instead (words in connected speech, sentences run
together), not as a cut. *Slack* is the silence between an edge in silence and its sound.

**Recordings.** Generated: seven `bleed_sim.py` files, two voices, 2 min 11 s each (1 min 45 s with
overlaps): the clean control, the talking-at-once control, bleed at 12% (6 kHz), 25% and 50% (3 kHz
with room), 35% (1.5 kHz with room), and talking at once with 25% bleed. Real: a real multi-track
meeting recording, 1 h 20 min 57 s, three audio tracks (stereo, 44.1 kHz, 24-bit), all of it
measured. Track 0 is a microphone of its own (it sounds at the same time as the others in under 10%
of its sound); tracks 1 and 2 carry the same room at nearly the same level (median 2 to 3 dB apart,
92% of track 1's sound coincides with track 2's; 480 lines flagged `bleed_suspected`). All three are
gated: digital silence 74%, 62% and 20% of the time. Transcription as the app does it by default:
large-v3, Auto-detect (English, 1.00 on every track), word timing on, no cache, on the 3080 Ti
(7 min 13 s for the three tracks).

**Is the definition right? Checked on the generated files**, against each voice alone, for the lines,
words and regions of each track's own voice: the two agree on 100% of region edges, 97.0% of line
starts, 95.5% of line ends and 99.3% of word edges, and where both say inside sound the cut differs
by 0 ms (median and 90th percentile). Changing the rule moves the answer little: line starts read
80% inside sound at 30, 40 or 50 dB under loud speech and with 30, 50 or 100 ms silences; line ends
35% to 47%. Limits: the generated voices are synthetic (no breaths, even loudness, a quiet steady
floor). On a real track, loudness can't tell the speaker from the other person's bleed, room noise
or music: on tracks 1 and 2 here, "sound" is largely both people. Track 0 is the one to trust.

**Generated files, own voice, against the truth** (7 files):

| edges | n | inside sound | 50 ms+ | cut median / 90% / max (ms) | no silence before neighbour |
|---|---|---|---|---|---|
| region start | 369 | 18.4% | 3.0% | 20 / 50 / 70 | 0% |
| region end | 369 | 0% | 0% | - | 0% |
| line start | 198 | 80.3% | 60.6% | 70 / 120 / 140 | 0% |
| line end | 198 | 47.5% | 26.8% | 50 / 110 / 980 | 0% |
| word start, inside a line | 2,062 | 10.5% | 7.8% | 60 / 124 / 280 | 89.1% |
| word end, inside a line | 2,062 | 6.4% | 4.8% | 60 / 150 / 550 | 91.8% |

Per file, measured on the recorded tracks (share inside sound, cut median / max in ms):

| file | region start | region end | line start | line end |
|---|---|---|---|---|
| clean | 26% (30/70) | 0% | 64% (80/130) | 44% (60/550) |
| talking at once | 17% (40/60) | 0% | 71% (60/130) | 54% (40/550) |
| 12% bleed, 6 kHz | 15% (20/40) | 0% | 79% (60/130) | 54% (50/550) |
| 25% bleed, 3 kHz + room | 20% (20/50) | 0% | 93% (70/120) | 50% (45/960) |
| 50% bleed, 3 kHz + room | 20% (20/50) | 0% | 96% (70/120) | 43% (50/980) |
| 35% bleed, 1.5 kHz + room | 20% (20/50) | 0% | 77% (70/140) | 53% (60/960) |
| talking at once + 25% bleed | 9% (25/40) | 0% | 81% (70/670) | 58% (55/1470) |

Line ends by the last word's final sound (spelling, all generated lines): ending in s, f, sh or th
78% inside sound, a vowel 28%, a stop 49%. Starts differ less (vowel 66%, s/f/h 79%, stop 73%).

**Real recording, whole file:**

| edges | track 0 (own mic) | tracks 1 and 2 (shared room) |
|---|---|---|
| region start | 611 · 40.3% · 40 / 100 / 720 | 1,623 · 40.1% · 40 / 140 / 1,750 |
| region end | 611 · 9.8% · 50 / 240 / 820 | 1,623 · 22.7% · 70 / 274 / 860 |
| line start | 381 · 60.1% · 130 / 702 / 1,990 | 810 · 54.4% · 110 / 780 / 1,980 |
| line end | 381 · 46.7% · 115 / 700 / 1,870 | 810 · 59.5% · 120 / 509 / 2,000 |
| word start | 3,080 · 23.0% · 100 / 414 / 1,330 | 8,091 · 17.2% · 120 / 430 / 1,740 |
| word end | 3,080 · 15.6% · 110 / 360 / 1,390 | 8,091 · 17.2% · 140 / 370 / 1,280 |

Each cell: edges · inside sound · cut median / 90% / max (ms). Of track 0's clipped line starts, 146
of 229 are cut by under 200 ms; of the 37 cut by more than 0.5 s, 28 would cross the end of the same
speaker's previous line if moved: two sentences spoken without a pause, split into two lines.
71% to 80% of word edges (84% of those inside a line) have no silence before the neighbouring word. Quiet edges (the
200 ms inside 10 dB or more under the track's speech) were not worse: 25% of quiet line ends inside
sound, against 55% of all.

**What moving each edge out to its silence would do.** Share of the edges inside sound whose silence
lies within the limit, and after the slash, within it without crossing the same speaker's neighbour
or landing inside another speaker's line or region (a line's own bleed copy doesn't count):

| edges | inside sound | 0.1 s | 0.2 s | 0.3 s | 0.5 s | crosses own neighbour | into another speaker |
|---|---|---|---|---|---|---|---|
| generated, line start | 159 | 81 / 62% | 100 / 77% | 100 / 77% | 100 / 77% | 14% | 10% |
| generated, line end | 94 | 84 / 77% | 91 / 83% | 91 / 83% | 93 / 83% | 6% | 9% |
| track 0, line start | 229 | 44 / 33% | 65 / 49% | 71 / 54% | 84 / 61% | 23% | 16% |
| track 0, line end | 178 | 47 / 38% | 66 / 50% | 75 / 54% | 85 / 58% | 30% | 14% |
| track 0, region start | 246 | 92 / 71% | 97 / 74% | 98 / 75% | 99 / 75% | 1% | 24% |

The same shares are what a blind pad of that size would cover, except that a pad also moves every
edge already in silence, towards its neighbours.

**The speech detector's own padding** (tried on copies of the regions; the app is unchanged):

| track | setting | regions | total length | starts inside sound | ends inside sound |
|---|---|---|---|---|---|
| real, track 0 | default (30 ms pad) | 611 | 1,138 s | 40% | 10% |
| real, track 0 | 100 ms pad | 611 | 1,224 s | 7% | 5% |
| real, track 0 | 200 ms pad | 611 | 1,328 s | 4% | 4% |
| real, track 0 | threshold 0.35 | 603 | 1,161 s | 35% | 8% |
| real, track 0 | gaps under 300 ms bridged | 502 | 1,165 s | 41% | 9% |
| generated, 4 tracks | default | 163 | 308 s | 10% to 36% | 0% |
| generated, 4 tracks | 100 ms pad | 163 | 331 s | 0% | 0% |

**What the numbers say.** Starts are worse than ends in every set. Regions clip a little and only at
the start (typically 20 to 40 ms, the detector's 30 ms pad being too short), and a 100 ms pad all but
ends it. Lines clip much more often and by more: the word-timing step puts a line's start about
70 ms into the first sound (generated: 80% of starts, at most 140 ms), and its end before a final
s, f or th; on real speech the typical cut is 115 to 130 ms. A move to the nearest silence within
0.2 s reaches silence for about two thirds of clipped real line edges and 90% or more of generated
ones; without touching a neighbour, about half of the real ones and about 80% of the generated ones.
The rest are sentences run together or overlapping speakers, where no silence exists and the edge
can only be marked. A limit beyond 0.3 s gains little and runs into neighbours more often.

**Caveats.** One real recording, gated, with two of its three tracks sharing a room; two synthetic
voices; English only; large-v3 only. The spelling-based sound classes are rough. Breaths could not
be told apart. Not measured: other word-timing languages and models, a recording with music,
Label Track's transcription of hand-labelled regions.

## Safe cut times, and wider Label Track regions (2026-11-28, #40 part 2)

Built from part 1's numbers. The owner cuts video from these transcripts (often an AI picks the start
and end times from it), and a cut must not land inside a sound. Subtitles still want the tight times,
so both pairs are kept.

**Label Track regions.** `detect_speech` (`diarize.py`) now passes `speech_pad_ms=100` to silero-VAD
(`SPEECH_PAD_MS`), up from the library's 30 ms. Nothing else in the detector changed (its regions are
still rounded to 0.1 s). Two regions can't overlap: where the gap between two speech stretches is
under twice the padding, the library gives each side half of it, so they meet. On the real recording
64 pairs of neighbouring regions on track 0 (of 611 regions) now touch, 72 and 83 on tracks 1 and 2; none
overlap.
Touching regions behave as before in Label Track: same speaker, their audio is joined; different
speakers, no overlap is flagged. The page's own **Region pad** still widens them further when set, and
then neighbours closer than twice it overlap, as they did before.

**Safe cut times.** Every transcribed line gets `safe_start` and `safe_end` beside `start` and `end`
(`Segment` in `models.py`). The rules:
- *Silence* is part 1's definition, now in the app (`app/silence.py`, `TrackSilence`): 10 ms frames of
  the speaker's own track, quiet under the higher of the noise floor plus 6 dB and loud speech minus
  40 dB, at least 50 ms of them; the track's own start and end count as silence. `edge_clip_measure.py`
  imports it from there, so the two can't drift apart. The 50 ms `loudness_profile` is untouched.
- A start moves back, and an end forward, to the edge of the nearest silence (the start of the first
  sound frame, the end of the last), when that lies within 0.2 s. An edge already in silence stays.
- *Same speaker:* an edge never passes the middle of the gap to the same speaker's previous or next
  line (part 1's limit). The same rule at both ends means two lines of one speaker can meet in the
  middle but never overlap.
- *Other speakers:* the stretch a move adds may not overlap another speaker's line. A cut there would
  land in that speaker's sound in the mixed recording, and pull a sliver of their words into the
  clip. A line flagged `bleed_suspected` is the same voice on another microphone, so it doesn't count.
- When a move breaks a rule, or no silence lies within reach (sentences run together, people talking
  at once), that edge's safe cut time is the line's own time. Nothing marks those lines yet;
  `TrackSilence.safe_time` returning None is where "no silence found" can be picked up later.
- *Where:* Transcribe & Merge and Batch (both pipelines, `pipeline.py`: each track's silence is read
  from its wav before the wav is deleted, as small runs of frames, and handed to `merge()` through a
  new `silence_fn` hook, like `rms_fn`); Label Track's transcription (`transcribe_regions`: all its
  speakers sit on the one track, so its silence serves them all). They come from the audio on every
  run, not from the transcription cache, so a cached re-run gives the same times. Cost: about 0.4 s
  per 81-minute track to read its silence; the rules take milliseconds.
- *Edited lines:* a line whose start, end or speaker is changed by hand (Edit Transcript or
  `edit-lines`), and an added line, loses its safe cut times (they were found for the old times on the
  old speaker's track). Text edits, renaming a speaker everywhere, and deleting lines keep them.
- *Older and imported transcripts* (JSON from before, SRT/TXT/CSV, Descript, Premiere, Resolve) have
  none; they open and export exactly as before. The fields are left out of the JSON when unknown, not
  written as null, so an older file's JSON export is unchanged.

**Where they show up.**
- In the transcript: `safe_start` / `safe_end` per line in the JSON export and in `get-transcript`
  (rounded to 0.01 s, as `start` / `end`; only on lines that have them), and in `transcribe`'s
  `full` result. Nothing renamed or removed.
- **Safe cut times** export choice (Export panels on every tab, Batch settings; `export --safe-cut` /
  `run-batch --safe-cut`, MCP `safe_cut`), off by default: every format (SRT, TXT, CSV, JSON) writes
  each line's safe cut times in place of its own, as Pad does (the JSON keeps both pairs). Lines without
  them keep their own times; the export summary says on how many lines it applies, and `export`'s
  result carries a `note` with the count. Pad is added on top of the safe cut times; the SRT minimum
  duration still lengthens short subtitles afterwards; SRT splits inside a line stay on word timing.
- In the editor: the hover text of a line's Start and End gives its safe cut time ("Safe cut start:
  00:01:02.35 (0.12 s earlier, in silence)"). No new column.

**Before and after.** `edge_clip_measure.py after RUN OUT` gives a part 1 run the safe cut times and
the new regions without transcribing again, so the lines are the same ones; `table` now measures
`safe cut start / end` beside the tight edges and prints how far they moved and why an edge stayed.

Real recording, track 0 (the one clean microphone), 381 lines, 611 regions. Share of edges inside
sound, cut median / 90% / max in ms:

| edges | before | after |
|---|---|---|
| region start | 40.3% · 40 / 100 / 720 | 7.4% · 70 / 474 / 750 |
| region end | 9.8% · 50 / 240 / 820 | 5.1% · 70 / 380 / 830 |
| line start (tight, unchanged) | 60.1% · 130 / 702 / 1,990 | safe cut start 32.3% · 330 / 1,014 / 1,990 |
| line end (tight, unchanged) | 46.7% · 115 / 700 / 1,870 | safe cut end 24.1% · 285 / 877 / 1,870 |

Region length on track 0: 1,138 s before, 1,224 s after (8% more). Tracks 1 and 2 (one shared room,
where "sound" is often the other person; 810 lines, 1,623 regions): line starts 54.4% to 35.6%, ends
59.5% to 41.9%; region starts 40.1% to 11.3%, ends 22.7% to 13.7%.

Generated files (7 `bleed_sim.py` files), own voice, against the truth:

| edges | before | after |
|---|---|---|
| region start | 18.4% · 20 / 50 / 70 | 0% |
| region end | 0% | 0% |
| line start | 80.3% · 70 / 120 / 140 | safe cut start 22.7% · 60 / 116 / 120 |
| line end | 47.5% · 50 / 110 / 980 | safe cut end 10.6% · 80 / 960 / 980 |

The measurement still agrees with the truth on 97% and 95.5% of the safe cut starts and ends.

**What the safe cut times did** (track 0; "with sound outside" also counts edges with no silence
within 2 s, which the table above leaves out as "no silence before neighbour"):

| side | moved | widening median / 90% / max | with sound outside | put in silence | left: no silence within 0.2 s | left: own neighbour | left: another speaker's line |
|---|---|---|---|---|---|---|---|
| start | 119 lines | 64 / 150 / 195 ms | 262 | 106 | 115 | 19 | 22 |
| end | 93 lines | 64 / 141 / 187 ms | 212 | 86 | 93 | 19 | 14 |

All three tracks: 277 starts and 246 ends moved, at most 200 ms. No two lines of one speaker have
touching or overlapping safe cut times, and no move overlaps another speaker's line (all files, real
and generated). Edges still inside sound are mostly lines with no silence within 0.2 s: sentences run
together and split into two lines, or a word that runs on; the rest would have crossed the middle of
the gap to the same speaker's next line, or run into someone else talking. Those are the cases a mark
would be for (not built). On the generated files the moves are smaller (median 60 ms at starts, 49 ms
at ends), and of the own-voice edges in sound they put 72% of the starts and 78% of the ends in silence.

**Live run.** A real server of its own (own port, cache and settings), driven through the CLI, on the
whole real recording: `transcribe` (large-v3, Auto-detect, word timing on; 4 min 46 s for the three
tracks), `get-transcript` (1,191 lines, every one with `safe_start` / `safe_end`; 277 starts and 246
ends moved, the same as `after` gave from part 1's run), then `export` of SRT, TXT, CSV and JSON with
and without `--safe-cut`, and the same SRT export from the page (Edit Transcript, the JSON opened,
the choice off and on) in a headless, muted browser. The page's two SRT files are identical to the
CLI's. Between the tight and the safe SRT the text and the cue count (1,539) are the same; 277 cues
start earlier and 244 end later, each by at most 0.2 s, and only on a line's first or last cue.
Where the SRT minimum duration lengthened a short subtitle, its end follows its now earlier start, so
73 of those subtitles end up to 0.2 s sooner than in the tight SRT (still never before the line's
own end). In the page, changing a line's End cleared its hover text and that line went back to its
own start in the safe SRT; nothing else changed.

**Not done here:** word times, a mark for lines without silence, lines that end early before a number
such as "$4,000", any other speech detector setting. Caveats as part 1: one real recording, English,
large-v3; on tracks 1 and 2 loudness can't tell the speaker from the other person.

## UI review: units on numbers, one duration form, one-project Batch, Open folder (2026-11-29)

Four findings from the 10 November UI review (8, 10, 11 and 12), checked against today's page first.

- **Numbers with their unit (finding 8, still true).** The editor's Include chips read "Ana 14 lines"
  (was "Ana 14"), Download all reads "Download all (33 models · 44.2 GB)", and the Clear cache button
  reads "235 transcripts · 28 MB". The header still fits at 1440, 1100 and 700 px. One more of the
  kind was found: Label Track's Split lanes name tab now reads "35 regions" (was "35"); the tab may
  be 220 px wide instead of 160 px, so a name keeps the room it had. Left as they are: Label Track's
  speaker buttons ("1 Ana", the 1 is the key that assigns, said on hover) and the Benchmark table's
  seconds (they carry a unit).
- **One duration form (finding 10, still true).** The file lists on Batch, Transcribe & Merge and
  Label Track printed "300.0s"; the page had two helpers ("8m 12s", and "1h 05m" for audio
  totals). Now one, `fmtElapsed`: "42s" under a minute, "8m 12s" under an hour, "1h 05m 12s" from
  an hour, in whole seconds, for the file lists, elapsed times, audio totals, the read-vs-GPU line
  and a download's time left. The server's "done in …" messages (a batch file or project, a job)
  use the same form through `fmt_duration` in `jobs.py`, so a long Batch row no longer reads "done
  in 492s"; the CLI and MCP messages change the same way. Not done, and still true today: a
  single-track file still takes two rows in Batch's list (its name, then its speaker box), and
  Language still sits in Batch's Output panel.
- **One project in Batch (finding 11, still true).** With exactly one project its own bar and the
  counts line ("1 running", "1 partly done") are left out: they repeated the overall bar and the
  project's chip. Kept: the summary line with the overall percent, audio and elapsed time, the
  reading/extracting vs GPU line, the per-file bars, paused and failed states, the "1 of 3 done"
  chip and Retry. With two or more projects nothing changes.
- **Open folder (finding 12, still true).** A Batch project that wrote transcripts (done, partly
  done, or canceled after some of its files finished) has an Open folder button that shows its
  folder in the file explorer. New route `POST /api/batch/{id}/project/{n}/open-folder`: it takes
  no path from the page; the folder comes from the batch's own record (the project's folder when a
  transcript was written there, otherwise the folder of its first finished file). Refused: an
  unknown batch or project, a project that wrote nothing yet, and a folder that no longer exists
  ("Couldn't open the folder: the folder … no longer exists.", red, under the project's row).
  Transcribe & Merge and Edit Transcript export through the browser's download, so the server
  never knows the folder and there is no button there. No CLI or MCP command: `get-batch` /
  `get_batch` already give each item's `output_dir`.

Checked: 374 tests pass (19 new in `test_open_folder.py`, with the opening replaced so no window
opens, and the duration form); `app.js` and `labeltrack.js` pass `node --check`. In Edge, headless
and muted, against a server on its own port and folders, at 1440 and 700 px, before and after:
Batch's file list, one project running and partly done, two projects running and done, a refused
Open folder, Transcribe & Merge's and Label Track's file lists, the editor chips, Download all and
the header (also at 1100 px); batches were faked in the browser. The real opening was tried once,
on a temporary folder: one file explorer window opened on it. Not checked: a real batch run with
the button, the Split lanes tab on real regions (measured on its own), Mac and Linux opening.

## Lines that can't be cut in silence are marked, and a Show switch in the editor (2026-11-29, #40 option 4)

Part 2 gave every line safe cut times, but where no silence lay within reach the safe time stayed on the
line's own time, inside sound, and nothing said which lines those were. The owner cuts video from these
transcripts, often by handing them to an AI that picks the times, so the unsafe edges are now marked.

**The marks.** Two new values in a line's existing `flags` list: `unsafe_cut_start` and
`unsafe_cut_end`, one per end, so a program knows which end is unsafe. Nothing was renamed or
removed, and every other flag means what it did. Flags rather than new fields, because `flags` is
already the list of per-line markers that the editor and other programs filter on, and it already
travels in the JSON, the CSV, `get-transcript` and the MCP tools.
- *The rule:* an end is marked when its safe cut time stayed on the line's own time and a cut there
  lands inside sound: no silence within 0.2 s, or the move to it was stopped by the same speaker's
  neighbouring line or by another speaker's line. An end already in silence, or moved into silence,
  is not marked. "Inside sound" is part 1's tolerance, now in the app: at least 20 ms of sound
  outside the edge before the nearest silence (`silence.INSIDE`, `TrackSilence.in_sound`); one 10 ms
  frame counts as silence, the frames' own resolution. The mark is judged at the safe cut time as
  stored (rounded to 1 ms), so it agrees with what a program reads.
- *Where:* in `merge.add_safe_cuts`, beside the safe cut times, through a new `sound_fn` hook next
  to `silence_fn` (Transcribe & Merge, both Batch modes, Label Track's transcription, and
  `edge_clip_measure.py`'s `run` and `after`). They come from the audio on every run, as the safe
  cut times do, so a cached re-run gives the same marks. The safe cut times, the tight times, the
  silence definition and the 0.2 s reach are unchanged.
- *Hand edits:* a line whose start, end or speaker is changed by hand (Edit Transcript or
  `edit-lines`) loses its marks with its safe cut times; an added line has none. Text edits, renaming
  a speaker everywhere and deleting lines keep them.
- *Older and imported transcripts* have neither and open and export as before. A WhisperMerger CSV
  carries its flags, marks included, and keeps them when opened again (a marked end's safe cut time
  equals its own time, so the mark stays true for either export).
- *Not marked:* word times, Label Track regions.

**In the editor.** The marks are not chips and do not tint the row: on a real recording they sit on
more than half the lines. A 5 px muted grey dot sits in the corner of the line's Start or End box;
the box's hover text says "The start of this line has no silence before it: a cut here lands inside
sound (no silence within 0.2 s, or another line in the way)." The Notes column ignores them.

**The Show switch.** One box at the right of the editor's toolbar, on every tab that shows the editor
(Transcribe & Merge, Edit Transcript, a transcript opened from Batch, Label Track): *All lines (N)*
(the default), *Flagged lines (N)* (the tinted ones: overlap, possible bleed, backchannel) and
*Can't cut in silence (N)* (a line with either mark). The counts are of the included speakers' lines.
With a choice on, a line beside it says "14 of 28 lines shown · Export writes every line". Nothing
like it existed before (checked against today's page). It is a view only: the table is still drawn
from the full list, so a row's **+**, its delete, Rename globally and Remove speaker work on the right
lines; a line that is shown, or added, stays in view until the choice changes, even once it no longer
matches (a Start edited by hand drops its mark but not its row). Export always writes every line.
No CLI or MCP side: those return the flags, and a caller filters for itself.

**Measured.** `edge_clip_measure.py table` now also prints, per side, how many ends are marked and
checks them against its own measurement of the safe cut times: marked and inside sound, inside sound
but not marked, marked but in silence.

| set | lines | starts marked | ends marked | lines with a mark | inside, not marked | marked, in silence |
|---|---|---|---|---|---|---|
| real recording, track 0 (own microphone) | 381 | 156 (41%) | 126 (33%) | 224 (59%) | 0 | 0 |
| real recording, all three tracks | 1,191 | 551 | 538 | 828 | 0 | 0 |
| generated files (7) | 335 | 66 | 62 | 112 | 0 | 0 |
| Label Track, track 0, one speaker | 291 | 123 | 102 | 179 | 0 | 0 |
| Label Track, track 0, two speakers taking turns | 293 | 208 | 164 | 252 | 0 | 0 |

Track 0's shares are part 2's safe cut start and end still inside sound (32.3% and 24.1%) plus the
ends with no silence even before the neighbouring line (8.7% and 8.9%), which part 2's table counted
separately.

**Part 2 checked in Batch and Label Track on the real recording** (a real multi-track meeting
recording, 1 h 21 min, three tracks; own server, own port, cache and settings; large-v3, Auto-detect,
word timing on).
- *Batch, one transcript per file,* with an empty cache: 5 min; then *Batch, one
  joined transcript* and *Transcribe & Merge*, both from the cache. With one file the two Batch modes
  are the same transcript. All three: 1,191 lines, every one with safe cut times; the same lines,
  safe cut times and flags as each other, and the same lines and safe cut times as part 2's live
  Transcribe & Merge run (whose flags lack only the marks). No two lines of one speaker overlap, at
  their tight or their safe times.
- *Exports, tight against safe:* CSV, 434 rows differ in their times, exactly the 434 lines whose
  safe cut time moved, and every other column is the same; SRT, the same 1,539 cues and text, 277
  cues start earlier (each at its line's safe start); every changed end is a line's safe end, or a
  short subtitle stretched to the one-second minimum from its now earlier start (73 end up to 0.2 s
  sooner, as part 2 noted). 828 CSV rows carry a mark; the JSON carries all 1,089.
- *Label Track, track 0,* through the page's routes: Detect speech gave 611 regions, 1,224 s (as part
  2), then every region transcribed as one speaker (42 s), and the regions shared alternately between
  two speakers, as on a single track with two people taking turns (45 s). Every line has safe cut
  times, the marks agree with the measurement, and the safe cut times add no overlap. The lines are
  not Transcribe & Merge's (Whisper hears only the joined regions: 291 lines against 381), but the
  shares are alike: 42% of starts and 35% of ends marked, against 41% and 33%. With two speakers the
  other-speaker rule stops many moves (86 starts, 64 ends), so 71% of starts are marked.
- *Found and fixed:* one end in the two-speaker run was marked although its stored safe cut time lay
  in silence: its own time, 4833.174999…, fell one frame earlier than the stored 4833.175. The mark is
  now judged at the stored time; nothing else changed.
- *Found, not fixed (Label Track's transcription, older than part 2):* its tight times overlap for
  17 pairs of one speaker's lines, 14 of them by 20 ms and three by 2 to 19 s (one line runs 87 s
  across the next). Transcribe & Merge has none. The safe cut times keep such edges tight, as the
  rules say.

Tests: `tests/test_unsafe_cut.py` (19, GPU-free: each case of the rule, the 20 ms tolerance, the
rounding, both pipelines, the cache, Label Track, JSON, CSV, older and Descript files,
`get-transcript`, `edit-lines`, the CLI and the MCP tools) and one more in
`test_edge_clip_measure.py`; 375 in all. Screenshots of the editor with the mark and the switch were
taken in a headless, muted browser at 1440 and 860 px.

**Combined with the units and durations review above:** both changes were merged together (page tags
`styles.css?v=41`, `app.js?v=62`, `labeltrack.js?v=21`; 394 tests pass) and the editor was checked in
a headless, muted browser at 1440, 1100, 900 and 700 px, on Edit Transcript and on a faked Transcribe &
Merge result, with a hand-written 28-line transcript carrying both cut flags and some overlaps. The
toolbar wraps onto more rows as the window narrows (Show and its note together, "+ Add line at end"
last) with nothing overlapping or running off the side and no sideways scroll; the grey dots sit
inside the Start and End boxes at both box widths; the done line reads "Done in 8m 12s". The chips
count all of a speaker's lines, not only the shown ones ("Track 1 14 lines" beside "12 of 28 lines
shown"): they say what each speaker adds to the export, which writes every line, so this was kept.
Nothing needed fixing.

## Merge settings folded on Transcribe & Merge, and an all-failed batch project reads "error" (2026-11-29)

- **Transcribe & Merge's thresholds fold away (UI review of 10 November, finding 9, still true).**
  Its Merge options panel showed five number boxes (Backchannel max words, Overlap min, Bleed
  window, Bleed similarity, Bleed loudness ratio) at the weight of Language, while Batch keeps the
  same options in a closed "Merge & subtitle settings" section. They now sit in a closed section
  named "Merge settings" (Batch's kind of `<details>`, in `index.html` only), right under the Detect
  conflicts and Word timing boxes; Language, Backchannel and the run button stay where they were.
  The name drops "& subtitle": on this tab the subtitle settings are in the editor's Export panel,
  not here. The boxes keep their ids, so they are still remembered between restarts, still sent with
  every run when the section is closed, and still greyed out when Detect conflicts is unticked.
  Batch's closed section gives no sign when a value inside differs from its default, so this one
  gives none either. Label Track shows none of these boxes, so nothing changed there. No script or
  style change, so the page tags stay `styles.css?v=41`, `app.js?v=62`, `labeltrack.js?v=21`.
- **A one-transcript-per-file project with no done file and a failed one is "error".** Before, such
  a project read "done" whenever not every file was canceled, including when all of them failed
  (the page showed a red "0 of 3 done"). Now, when none of its files is done and at least one
  failed, its status is "error" (no new status word): nothing of it was written and something
  failed, as a joined project that fails reads "error". All canceled stays "canceled"; any mix with
  a done file stays "done". Its message is the file tally ("3 failed", "1 failed · 1 canceled") and
  its `error` is "No file was transcribed: 3 failed". It keeps the progress its files reached, as a
  failed or canceled project does, instead of being set to 100%. A joined project that fails is
  unchanged. In `_process_project` in `batch.py`.
- **What follows from it.** The batch itself still ends "done" (or "canceled" when it was canceled
  or every project was), as it does today when joined projects fail; a batch canceled after such a
  project finished reads "canceled" and the project stays "error". Retry, the page's "Retry N
  files" and Restart already treat "error" as retryable and run exactly the failed and canceled
  files once each. On the page the project shows the red Failed chip with "No file was transcribed:
  3 failed" under its name, and the counts line says "1 failed" instead of "1 partly done"; Failed
  was kept over "0 of 3 done" because it says plainly that nothing came out. Open folder and Open in
  editor were already left off (no file done). No page code changed.
- **CLI and MCP.** `get-batch` / `get_batch` list files, not projects, so their output is the same
  before and after for such a project: the batch's `status` stays "done", each item is "error" with
  its own reason, and `failed` counts the files. Only the explanation of the statuses in
  `actions.py` (shared by the CLI and MCP) changed, to say when a project reads "error" and that the
  batch still reads "done" when projects in it failed.

Checked: 398 tests pass (4 new in `test_actions.py`: all failed, failed plus canceled with none
done, all canceled, and a canceled batch holding an all-failed project, each followed by a retry
that runs each file once; the first also compares `get_batch` with the MCP tool and `get-batch
--json`; the mixed case is the existing test of 2026-11-28). `app.js` and `labeltrack.js` pass
`node --check`. In Edge, headless and muted, against a server on its own port, cache and settings,
at 1440 and 700 px, before and after: Transcribe & Merge's panel closed and open (also with Detect
conflicts off), Batch's section closed and open, and a faked batch with an all-failed project beside
a partly done one. In the page: closed by default, a changed value kept after a reload and sent
with a run while closed, the five boxes greyed with Detect conflicts off. Not checked: a real batch
of files that fail.

## Lines that start or end on a number, and Label Track's overlapping lines (2026-11-29)

Two faults in line times, both found during #40. The owner cuts video from these transcripts, so a
line's start and end must cover what was said.

### A line that ends on a number ended before the number was said

**The cause.** The word-timing step (`whisperx.align`, WhisperX 3.4.2) knows only letters. It does
not leave a number untimed, as part 1 thought: every character outside its alphabet becomes a
wildcard, so "$4,000." still gets a start and an end, but squeezed into the few frames right after
the word before it. A line's end is its last word's end, so a line ending on a number ended up to a
second before the speaker finished saying it, and the 0.2 s safe cut reach could not rescue it.
Checked on every run below: no word anywhere lacked a time (a word only goes without one when a
whole stretch fails to align, and then the line has no words at all). The cache keeps the aligned
lines and words as they came; Whisper's own times from before word timing are not kept, and they
would not help: with WhisperX's batched transcription they are the edges of 30 s speech chunks,
not of sentences.

**Starts.** A line that starts on a number is not late in the same way: a wildcard at the start
lands on the first sound, so such a start sits as far inside its sound as any other line's start
(70 and 90 ms on the generated files, against a typical 70 ms). It gets the same rule anyway, since
the cause is the same.

**The rule** (`merge.extend_number_edges`, through a new `sound_end_fn` hook of `merge()` next to
`silence_fn`). A line whose last word ends, or whose first word starts, on a digit or a symbol
("$4,000.", "10%", "COVID-19"; punctuation around a word doesn't count, and "2K" or "4th" end on a
letter) has that edge moved out to the edge of the nearest silence in its own track (the safe cut
times' silence), when that lies within 1.5 s (`silence.NUMBER_REACH`, set from the measured
shortfalls of 0.18 to 1.07 s). It never passes the same speaker's neighbouring line (the number is
said before that line's first word), never moves inward, and stays put where no silence lies within
reach. The number's own word moves with the edge, so word times stay inside their line and the
SRT's last cue, which ends on the last word, covers the number too. A number inside a line keeps its
squeezed time (out of scope; the next word's start bounds it). It runs before conflicts, safe cut
times and marks are worked out, so all of them follow the new times. It reads the audio on every
run, like the safe cut times, so a re-run from the cache gets it without clearing anything.
Everywhere: Transcribe & Merge, both Batch modes, Label Track (where the edge also stays inside the
line's region), and `edge_clip_measure.py`'s `run` and `after`. The CLI and MCP return the same
transcript. A run without word timing has no words, so nothing changes there. No new field, flag
or setting.

**Before and after** (the same transcription, from one cache; large-v3, Auto-detect, word timing
on). Sound left outside the edge, against each voice alone on the generated files:

| set | number edges | inside sound before | after | moved (max) | marked before / after |
|---|---|---|---|---|---|
| generated files (7), own voice, ends | 7 | 7 (550 to 980 ms) | 4 | 7 (0.55 s) | 7 / 4 |
| generated files, own voice, starts | 2 | 2 (70, 90 ms) | 0 | 2 | 0 / 0 |
| real recording, all three tracks, ends | 16 | 13 | 8 | 11 (0.92 s) | 12 / 8 |
| real recording, track 0 (own microphone), ends | 6 | 4 (180 to 1,370 ms) | 2 | 4 | 3 / 2 |
| real recording, all tracks, starts | 7 | 7 | 7 | 2 (20 ms) | 7 / 7 |

The three clean generated files (clean, talking at once, 12% bleed) now end where the number does
(550 ms later). In the four "room" files the word timing started the speaker's next line right
after the squeezed number, inside it, so the end stops there (40 to 60 ms later) and stays marked:
that next line starts about 1.5 s early, which is the same fault seen from the other side, not
fixed here (it would mean moving a start inward). On the real recording the edges still in sound
are sentences run together (the next line starts 20 ms later) or long stretches with no silence;
every line starting on a number there follows the previous line by 20 ms. Nothing else moved: no
edge of any line without a number at it changed, the line count is the same, and the overall
`edge_clip_measure.py` tables only improved (real, all tracks: line ends inside sound 55.4% to
55.1%, safe cut ends 36.2% to 35.9%, end marks 538 to 534; generated: line ends 53.4% to 51.9%,
safe cut ends 15.8% to 14.3%, end marks 62 to 57). The marks still agree with the measurement (0
inside sound unmarked, 0 marked in silence). No two lines of one speaker overlap; 8 pairs on the
real recording and 5 on the generated files now meet (a number's end reaching the next line).
*Live:* a server of its own (own port, cache and settings) driven through the CLI's actions and the
MCP tools, on the clean generated file: `transcribe --tracks 2 --wait` gives the line ending on
"$4,000" the end 20.96 s (it was 20.41 s; its safe cut end is the same, unmarked), the CLI and MCP
`get-transcript` lines are identical, with the same fields as before; `--no-word-timing` gives lines
without words, which this rule never touches.

### Label Track left one speaker's lines overlapping

**The cause** (reproduced on the real recording's track 0, every region as one speaker and the
regions shared alternately between two speakers, with the raw word timing kept). Label Track joins a
speaker's regions into one audio with no pauses at the seams, transcribes it, and maps the times
back. Two faults showed there, one inside the other:
- *The 20 ms overlaps* are already in the joined audio: all 17 pairs (one speaker) and 18 (two)
  overlap by exactly 20 ms before any mapping. The word timing can end a stretch's last letter one
  frame (20 ms at its 50 frames a second) after the end of the audio Whisper heard for it, and in
  the joined audio, with speech running on, those stretches meet back to back, so the next line
  starts right there. A normal track has pauses between stretches, so it doesn't show (0 of 1,191
  lines in Transcribe & Merge on the same recording); the same overrun could appear there in speech
  that runs over 30 s without a pause.
- *The long overlaps* (2 to 19 s) are the same 20 ms with a seam inside them: the line's end
  crossed the seam and was mapped into the next region, up to minutes later, while the next line
  still started before the seam. Behind it is a second fault: any word timed across a seam was
  mapped across the whole stretch between the two regions (132 words in the one-speaker run, 109 in
  the two-speaker run, spanning up to 3 minutes), so 157 and 136 lines spanned a stretch where
  their speaker wasn't labelled (the longest line: 174 s and 365 s).

**The fix** (`_remap_output` and `_concat_regions` in `diarize.py`; Label Track only). In the
joined audio a line never ends after the next one starts; each word goes to the region that holds
most of it and stays inside it; and a line whose words lie in regions with a stretch between them
is split there, one line per stretch of touching regions, its text cut between the words (so none
is lost or doubled). A line without word times can't be split and keeps its own times. A speaker's
overlapping regions (Region pad can make them) are joined before transcribing, so their shared
audio is no longer transcribed twice. Transcribe & Merge and Batch don't use this code.

**Before and after** (the same transcription, from the cache):

| run | lines | words | same-speaker overlapping pairs | lines outside one stretch of their regions | longest line |
|---|---|---|---|---|---|
| one speaker, before | 291 | 3,123 | 17 (14 of 20 ms; 2.2, 10.0, 19.1 s) | 157 | 174 s |
| one speaker, after | 570 | 3,123 | 0 | 0 | 12.5 s |
| two speakers, before | 293 | 3,225 | 18 (16 of 20 ms; 3.4, 13.7 s) | 136 | 365 s |
| two speakers, after | 612 | 3,225 | 0 | 0 | 8.1 s |

Every speaker's words and text come out in the same order as before, none lost or doubled. The
lines nearly double because sentences the joined audio ran together are now cut where their
speaker's regions have time between them: with two speakers that time is the other speaker's turn
(median 5.6 s); with one, it is a pause the speech detector left unlabelled (median 1.3 s, 97 of 273
under 1 s). Safe cut times inside sound: one speaker 34.4% to 19.5% of starts and 25.1% to 16.8% of
ends; two speakers 45.4% to 18.8% and 39.9% to 13.4%. Marks agree with the measurement in all four
runs.

**Tests.** `tests/test_number_edges.py` (12) and `tests/test_label_track_lines.py` (10), GPU-free:
which words count, an end, a start, both, a number inside a line, the neighbour limit, no silence in
reach, SRT, both pipelines, the cache, word timing off, Label Track's region limit; the 20 ms
overrun, a seam inside it, a word across a seam, a line split across regions, touching regions,
two speakers, overlapping regions, a long run of seams with every property and all the text, the
text cut. Both files fail on the code before the fix.

## Export into a folder from the editor, and Open folder there too (2026-11-29)

Batch wrote into a chosen folder, said where and had Open folder; the editor's Export everywhere else
handed the files to the browser as downloads, so the app never knew where they landed. The places that
export through the page are all one panel (`buildExportPanel`): the Transcribe & Merge result, Label
Track's result, and Edit Transcript (a file opened by the picker or dropped, pasted text, and a
transcript opened from Batch with Open in editor). All of them change the same way.

**What the page does now.** The Export panel has a **Folder** box beside Filename, with Batch's
**Choose folder…** button (the same server folder picker and its "Couldn't open the folder picker"
sentences); a path can also be typed. With a folder, Export sends the transcript to the server, which
writes one file per ticked format into it, and a line under the Export row reads, in green, "Saved to
<folder> as <name>.srt, .txt and .json", with an **Open folder** button. The line stays when the
editor redraws, until the next Export. The summary box shows a new row, **Save to** (the folder, or
"the browser's download folder"), and says "(one zip)" only for a download. With Folder empty, the
browser downloads the files as before (one format as a file, several as one zip) and the line reads,
in grey, "Downloaded by the browser, into its download folder (the page can't tell which one). Fill
in Folder to save straight into a folder."

**Where Folder starts.**
- *Transcribe & Merge:* the folder of the first file in the run (files are added by path).
- *Label Track:* the folder of the first file in the list.
- *A transcript opened from Batch:* the batch's output folder for it (the project's folder, or that
  file's folder in a one-transcript-per-file project). The result route now gives `output_dir`.
- *Edit Transcript, a file opened by the picker, dropped, or pasted:* the browser gives no path, and a
  transcript's `sources` hold only file names, so nothing tells where it came from. It starts as the
  folder last exported into while the page is open, else empty (the browser download). Attaching the
  recording with Attach audio then sets it to the recording's folder, unless a folder was already
  typed, chosen or cleared for this transcript.
- To give the page the folder, every added file (`/api/add-path`, `/api/browse`, `/api/add-folder`)
  now carries `folder`. The CLI's and MCP's `add_files` output is unchanged.

**The rules, following Batch.**
- *Remembered:* no. Like Batch's output folder, it lasts while the page is open (per transcript, and
  the last folder used); a reload or restart starts again from the recording's folder.
- *A file of the same name already there:* kept; the new files get `_2`, `_3` on the name, as a merged
  Batch project does (only the ticked formats are checked). The line says the name used.
- *A folder that doesn't exist:* refused, not made: "Couldn't export: the folder … doesn't exist."
  Batch's own folder always exists (it comes from the picker); it only makes the project's subfolder
  inside it. Also refused: a path that isn't a full path, a file in place of a folder, a folder that
  takes no new files ("… can't be written to (Permission denied)."), and a filename with
  `\ / : * ? " < > |`. All in red under the Export button; nothing is written and nothing is
  downloaded.
- *The files:* the same bytes the browser download gives for the same transcript and settings (the
  server renders them with the same code and writes them as sent, UTF-8 with no line ends changed).

**Open folder.** New route `POST /api/export-folder/{id}/open`. The server opens only a folder it has
itself written an export into since it started: `POST /api/export-to-folder` returns an id for the
folder (one per folder), and the page sends that id, never a path. An id it didn't give (or one from
before a restart) is refused with "this server hasn't exported into that folder since it started"; a
folder deleted since gives "Couldn't open the folder: the folder … no longer exists." beside the
button. Batch's Open folder route is unchanged; both share the opening and the missing-folder check.

**Found and fixed on the way:** the first version checked the folder with Python's `tempfile`, which on
Windows retries a refused file for ever, so a folder that refused new files left the request spinning.
The check is now one exclusive file create, refused at once.

**CLI and MCP.** `export` now goes through the same route (`/api/export-to-folder`), so the page and
the CLI share one code path for writing as well as rendering; before, the CLI fetched each format from
`/api/export` and wrote the file itself. What it does is unchanged: it still makes a missing `--out`
folder and still writes over a file of the same name (the route's `replace`), and the transcript it is
reading is still never written over. Its default folder differs from the page's, and was left as it
is: `export` with no `--out` writes beside the transcript file, or into the current folder for a job
or batch id; the page starts beside the recording. No new command: they return the paths written.

Checked: 18 new tests in `tests/test_export_to_folder.py` (each format alone, under nine sets of
options, on a transcript edited as the page edits it, byte for byte against the download; four formats
against the downloaded zip; `_2` and `_3`; every refusal, with a real folder denied new files; Open
folder on an exported folder, an unknown id, a restarted server and a deleted folder, with the opening
replaced; `folder` on an added file; `output_dir` on a Batch result; the CLI's export through the route,
making its folder and writing over its own name). 412 tests pass, and 438 once merged with the two
sections above. `app.js` and `labeltrack.js` pass
`node --check`; page tags `styles.css?v=42`, `app.js?v=63`, `labeltrack.js?v=22`. In Edge, headless and
muted, against a server on its own port and folders, at 1440 and 700 px: a faked Transcribe & Merge run
on a real two-track file (the Folder started at the file's folder), Edit Transcript with a file opened
by the picker (empty in a fresh page, the last folder after an export), a transcript opened from Batch
(its output folder), the fallback download, each refusal and a deleted folder. With edits made in the
page (a text, a speaker name, a start time, a speaker left out, Pad, Safe cut times, Chars/line, Name
only on speaker change), all 16 files saved into a folder matched the browser's downloads byte for
byte. No sideways scroll at either width. The real opening was tried once, on a temporary folder: one
file explorer window opened on it. Not checked: Label Track's result in the browser (same panel, its
start folder is one line), a network folder, Mac and Linux opening.

## Line edges on the editor's waveform, one-row single-track files and Batch's Language (2026-11-29)

Three page-only changes: the last unbuilt idea of #40, and the rest of finding 10 of the 10 November
UI review, checked against today's page first (both parts were still true).

**Show line edges (#40).** The owner cuts video from the transcript times and wanted to see where a
cut lands against the sound. Before, the editor's waveform showed only the audio and the playhead.
- *The switch:* a "Show line edges" tick box with the waveform's own controls (beside Line play, zoom
  and amp), off by default and kept for the browser session, like Line play. Off, the waveform is
  drawn exactly as before, and the legend line under it is hidden.
- *The marks,* for each line the table shows: a solid muted line at its own start and end, with a 3 px
  arm pointing into the line (so a start and an end read apart where two lines meet); a dashed muted
  line at its safe cut time where that lies 2 px or more away, the arm reaching out to it; the same
  5 px muted dot as the time boxes, just inside an end that can't be cut in silence; a thin muted bar
  along the foot where the line runs (thinner over the safe stretch). The line you are on (the typing
  cursor is in its row, or its play button was pressed) is drawn on top in signal blue. No speaker
  hues (Label Track only) and no amber. A line without safe cut times (older or imported transcripts,
  lines changed by hand, added lines) shows its own edges only; a line without timing shows nothing.
  A one-line legend under the waveform says what each mark means while the switch is on.
- *Crowding:* the edges are drawn while the view gives each one at least 8 px on average; zoomed out
  further, only the bars show (the line you are on keeps its marks). Even when drawn, an edge closer
  than 4 px to the last one drawn is left out. On a 37-line, 1 min 44 s file every edge shows from
  zoom 1; on a generated 3,700-line, 2 h 54 min file only the bars show at every zoom (8½ minutes in
  view at zoom 20); on a 1 h 21 min recording of about 1,200 lines the edges would just appear at
  zoom 20.
- *Speed:* the marks go on a second canvas the width of the view, over the visible stretch only, so
  they follow zoom and scroll and the playhead's frames never redraw them. Redrawing them for the
  3,700-line file took about 0.1 to 0.3 ms.
- *Follows the editor:* a Start, End or speaker changed by hand (the line loses its safe cut times
  and marks, as before), a line added or deleted, an Include chip switched off (that speaker's lines
  go), and the Show choice (only the lines the table shows are marked, the same rule as the table:
  with "Can't cut in silence" on, only those lines and any line already shown or added).
- *Also changed:* the waveform's zoom, amp and scroll position, and its peaks, now stay while the
  editor is drawn again for the same file (an Include chip, a Show choice, an added or deleted line).
  Before, every such redraw put zoom back to 1 and fetched the peaks again, so the marks would have
  jumped away from the place being checked.
- *Where:* every editor with a waveform: a Transcribe & Merge result (one source file), Edit
  Transcript with audio attached, a transcript opened from Batch (that opens in Edit Transcript with
  its source), and Label Track's result editor. Label Track's own waveform and lanes are unchanged.
  No CLI or MCP side: they return the times and flags.
- *Not done:* the editor's waveform is 2,000 peaks for the whole file and its zoom stops at 20, both
  as before. On a long recording a peak covers more than 0.2 s (2.4 s on 81 minutes), so the sound
  under a mark is coarse, and long recordings can't be zoomed far enough for the edges to show.

**One row for a single-track file (Batch).** A file with one audio track now has its speaker box
on its own row, between the name and the duration; the duration and the move and remove buttons
stay together at the right. Below 800 px the speaker box goes on its own line under the name, as
before. Files with two or more tracks are unchanged. A long name wraps inside its space. The long
speaker name warning before Run batch still reads the same names.

**Language moves to the Projects panel (Batch).** It sat in the Output panel between the merge
settings and the output defaults. Now it is the first row of the Projects panel, above the projects,
with its note ("Auto-detect picks per file…"). Transcribe & Merge keeps it with the settings about
reading the recording (Merge options, beside Word timing); Batch has no such panel, the setting
applies to every file of every project, and the Projects panel is where those files are, so that
is the nearest match without a new panel for one field. Same element and id, so the remembered value,
what a run sends (`language`), the model-availability notes on its choices and the folded line while a
batch runs (the Projects and Output panels fold together, Language with them) work as before.

**Checked.** `node --check app.js`; 394 tests pass. In Edge, headless and muted (every media play
stubbed out), against a server on its own port and folders with no GPU: test audio made by
`bleed_sim.py` (the overlap control, and the same file looped 100 times), with transcripts whose
times are the generator's true speech times made tight, every third sentence split in two at a word
(no silence there), and safe cut times and marks computed by `merge.add_safe_cuts` over
`silence.TrackSilence` read from each track (37 lines, 32 with a moved edge, 27 with a mark; 3,700
lines). Before and after: the waveform off and on at zoom 1, 8 and 20, a selected line, an unsafe end,
a hand-edited End, Show "Can't cut in silence", a speaker switched off, the long file zoomed out and
in; a faked Transcribe & Merge result; Label Track's result editor has the switch; Batch's list with
two single-track files (one with a 99-character name and a long speaker name), one two-track file and
a second project, at 1440, 1100, 900 and 700 px with no sideways scroll; Language's value kept over
a reload and sent with a run (the run request was answered in the browser, so nothing ran); the folded
line. Not checked: a real recording's transcript on the waveform, a real batch run, and Mac or Linux.

## Label Track keeps a sentence together across a short pause, and Export remembers its last folder (2026-11-29)

Two small changes the owner asked for after the two sections above.

### A sentence with a breath in it is one line again (Label Track)

**Why.** The fix for Label Track's overlapping lines (above) splits a line wherever its speaker's
regions have unlabelled time between them. Between two speakers that is right: the gap is the other
person's turn. But the speech detector leaves short pauses out of its regions, so one sentence with a
breath in the middle became two lines: on a real multi-track meeting recording labelled as one
speaker the lines went from 291 to 570 (the unlabelled gaps there have a median of 1.3 s; 97 of 273
are under 1 s).

**The rule** (`_bridged_pauses` and `_remap_output` in `diarize.py`, `PAUSE_BRIDGE = 1.0`). With the
setting on, a gap between two of a speaker's regions no longer splits their line when it is shorter
than 1 s and no other region lies anywhere in it. Still split: a gap of 1 s or more; a gap with
another speaker's region in it, even partly (their turn, or talk-over); and a gap with a region left
unassigned in it. The last is a choice: someone made a sound there that the user did not label, so
it is not a plain breath; assigning that region to the speaker joins it to their regions (one stretch,
never split), and assigning it to someone else makes it their turn, so the user decides either way. A
region that only touches the gap at its edge is not in it. The 1 s is fixed; there is no number box.

**What still holds.** Only a line's span is relaxed: it may now run over an unlabelled pause shorter
than 1 s. No two lines of one speaker overlap (a line still never ends after the next one starts);
every word lies in the region that holds most of it; the text is cut between words only where a line
is still split, so none is lost or doubled; a line's start and end are its first and last words'
edges. The safe cut times and the `unsafe_cut_start` / `unsafe_cut_end` marks of a joined line are
worked out at its own two ends, as for any line; the pause inside it is not an end, so nothing is
measured or marked there (a test checks that the joined line's safe start and end, and their marks,
equal those of the first and last of the two lines it replaces).

**The setting.** A tick box beside Language, by Transcribe labeled regions: "Keep a sentence together
across a pause shorter than 1 s", on by default, remembered like Region pad and Language (the page's
settings in this browser). The run sends `bridge_pauses` and, so the rule can see them, the regions
left without a speaker (`unassigned`) to `POST /api/diarize`; the server's defaults are off and none,
which is exactly the behaviour before. Transcribe & Merge and Batch don't use this code; Label Track
has no CLI or MCP side.

**Before and after** on the same recording's track 0, with the regions the speech detector gave
(large-v3, Auto-detect, word timing on; one transcription for off and on):

| run | lines | words | same-speaker overlapping pairs | lines spanning unlabelled time | pauses spanned (longest) | spanning 1 s or another region | longest line | marked starts / ends |
|---|---|---|---|---|---|---|---|---|
| one speaker, off | 570 | 3,123 | 0 | 0 | 0 | 0 | 12.5 s | 150 / 128 |
| one speaker, on | 415 | 3,123 | 0 | 101 | 156 (0.9 s) | 0 | 23.8 s | 122 / 91 |
| two speakers, off | 612 | 3,225 | 0 | 0 | 0 | 0 | 8.1 s | 156 / 124 |
| two speakers, on | 612 | 3,225 | 0 | 0 | 0 | 0 | 8.1 s | 156 / 124 |

Off, the result is the one in the section above (570 and 612 lines). On, the words and each speaker's
text are the same, in the same order, as off. With two speakers (the regions shared alternately)
every gap between one speaker's regions holds the other speaker's region, so nothing changes there,
as intended. The one-speaker run has 155 fewer lines; it is still above the 291 from before the
overlap fix because most of the remaining cuts are at gaps of 1 s or more. Fewer line edges also means
fewer marked edges.

**Tests.** `tests/test_label_track_pauses.py` (11), GPU-free with a stubbed transcription: a gap under
1 s with nobody in it (one line), the setting off (two lines, as before), another speaker wholly and
partly in the gap (split), a region only touching the gap (not split), an unassigned region in the gap
(split) and elsewhere (not), gaps of exactly 1 s and 1.5 s (split) and of 0.99 s (one line), several
short pauses in a row then a long one, the safe cut times and marks of a joined line, and a long run
with every guarantee (no same-speaker overlap, no line over a 1 s gap or another region, every word in
a region, the text neither lost nor doubled, edges at word edges). One more in `tests/test_api.py`:
the route passes both new fields, and leaving them out means off.

### Export starts from the last folder used, after a restart too

**Why.** Where the page doesn't know the recording's folder (Edit Transcript with a file opened by
the picker, dropped or pasted) the Folder box started from the last folder exported into while the
page was open, so after a reload or restart it was empty and Export fell back to the browser
download.

**Now.** The folder last exported into is kept with the page's other remembered settings (the same
store as each tab's Export choices and Region pad, in this browser), so it survives a reload and a
restart. Where the box starts, in order: a folder typed, chosen or cleared for this transcript; the
recording's folder where the page knows it (Transcribe & Merge, Label Track, a transcript opened from
Batch, or a recording attached in Edit Transcript); the remembered folder; empty.
- *Clearing the box by hand* is kept for that transcript, also when the editor redraws: an empty box
  is how the user asks for a browser download.
- *A browser download* leaves the remembered folder as it was; only an export into a folder sets it.
- *A remembered folder deleted since* is still shown, not dropped: starting empty would quietly turn
  Export into a browser download, which is what this change is meant to avoid. Export then refuses
  with the existing red sentence, "Couldn't export: the folder … doesn't exist.", which names the
  folder, and the summary before it shows the folder too.
- Unchanged: an existing file is kept and the new one gets `_2`; a typed folder that doesn't exist is
  refused, not made; an empty box means the browser download. CLI and MCP `export` are untouched.

**Checked** in a headless, muted browser with a profile of its own, against a server on its own port,
cache and settings: Edit Transcript with a file opened by the picker started empty in a fresh profile;
after an export into a folder, with the browser closed and the server restarted, another file opened
by the picker started with that folder; clearing the box gave a browser download, the box stayed empty
when the editor redrew, and the remembered folder was unchanged (after a reload the next file started
with it again); a faked Transcribe & Merge run on a real file started at that file's folder, not the
remembered one; attaching a recording in Edit Transcript moved the box to the recording's folder,
unless a folder had been typed first; with the remembered folder deleted on disk, the box showed it
and Export refused with the sentence above. The Label Track tick box: ticked in a fresh profile, kept
unticked over a reload, no sideways scroll at 700 px.

`app.js` and `labeltrack.js` pass `node --check`; page tags `styles.css?v=43` (unchanged),
`app.js?v=65`, `labeltrack.js?v=23`. 450 tests pass (438 before, 12 new). Not checked: a real Label Track run from the page with
the tick box (the run request was checked through the route's test, the transcription directly), a
dropped or pasted file (same code path as the picker), and Mac or Linux.

## Shutdown: the moment before the server exits, and status after it (2026-11-29)

An earlier live test saw `status` still answer "running" for about 2 seconds after `shutdown`.
Investigated on a server of its own (own port, cache and settings), four tries each:

- **What happens.** `shutdown` (CLI, MCP, the page's button and `Shutdown.bat` all send the same
  `POST /api/shutdown`) is answered in 4 to 22 ms. The server then waits 0.3 s, so the answer
  reaches the caller, and exits hard; the process was gone 0.31 to 0.34 s after the call. In that
  0.3 s the server was really up and answering everything: `status` asks the server itself
  (nothing is cached on the asking side), so a `status` sent then said "running", truthfully.
- **Where "about 2 seconds" comes from.** Once the process is gone, every connection attempt on
  Windows takes 2.0 s to be refused (Windows retries a refused local connection before giving
  up; measured with a plain socket too, not only through the app). So each `status` against a
  stopped server takes 2 s to say "not running", every time, and so does the first command that
  has to start the server. `status` never said "running" after the process had exited.
- **Not new.** The 0.3 s delayed exit is in the first commit of the server (2026-06-10); `status`
  and `shutdown` for scripts and AI came with the CLI and MCP server (2026-11-09) and have read
  "running" from the same check since; the GPU fields added to `status` on 2026-11-28 did not
  change it.
- **The harm.** A `transcribe` sent within that 0.3 s was accepted with a job id and then lost
  with the process; `get-progress` on it then quietly started a fresh server and answered
  `404: unknown job` (2 of 2 tries). Any other command in the window reached the dying server the
  same way. Not seen: a second server failing to take the port (one started 30 ms after
  `shutdown` came up normally, since starting takes over a second), or the GPU held on: after
  `shutdown` the card's memory went back to what it was before the server started within about
  half a second (checked with the server holding its CUDA context but no model, so not with a
  loaded model).

**Fixed:** from the moment it accepts `shutdown`, the server refuses every request with
`503: the server is shutting down`. So a `status` right after `shutdown` says "not running"
within a millisecond (measured), a job can't be accepted and lost, and a command sent at once
starts a fresh server as it would a second later (measured: `transcribe` then ran on the new
server). The CLI and the MCP server get it from the same change; a second `shutdown` finds the
server stopped. The page needs nothing: after Shutdown it already shows "Server stopped". The
2 s `status` takes against a stopped server is Windows behaviour and unchanged.

**GPU while idle after a release:** a speech model (large-v3, no word timing) loaded by a short
run, then `release-gpu`: the server process kept about 0.3 GB (its CUDA context), and over 15 s of
`nvidia-smi -l 1` with the server idle the card read 0 to 2 % busy, as it did before the server
started, with browsers, a chat app and other desktop programs open. The server's process is
listed among the card's users, as every process with a CUDA context is on Windows.

453 tests pass after merging the bleed-window change (452 before, 1 new: `tests/test_shutdown.py`).

## Bleed window default is now 2 seconds (2026-11-29)

**What changed.** The merge setting `bleed_window_seconds` (how far apart two lines from different
tracks may start and still be compared as one voice picked up by two microphones) now defaults to
2.0 instead of 1.0: in the merge engine, the server's API, the CLI (`--bleed-window-seconds`), the
MCP tools `transcribe` and `run_batch`, and the page's *Bleed window (s)* fields on Transcribe &
Merge and in Batch. Only lines that overlap in time are compared, as before; `bleed_similarity`
(0.7) and `bleed_prefer_ratio` (2.0) are unchanged.

**Why.** In the simulated-bleed measurement above (2026-11-28), a faint bleed copy is often timed a
little differently from the original, so its line starts more than 1 s away. At 2 s, 632 of 688
transcribed bleed copies were flagged against 591 at 1 s, with nothing flagged in either control.

**Saved page settings.** Transcribe & Merge remembers a field only once someone changes it, so a
remembered bleed window there was chosen and is kept. Batch remembers all its merge settings
together, so a remembered 1 there cannot be told from the old default: the page drops a remembered
1 once, on the first load after the update, and Batch then shows 2. Any other remembered value is
kept, and a 1 chosen after that first load is kept too.

Tests: the default is 2.0 in the merge engine, the API, both actions and the CLI; two alike lines
that overlap with starts 1.5 s apart are flagged by default and not with the window at 1. Page tag
`app.js?v=66`. 452 tests pass (450 before, 2 new).

## A stopped server is noticed in half a second; a lone download counts as busy (2026-11-30)

**A stopped server is noticed quickly.** The CLI and MCP actions now first make a plain connection
to the server's port with a 0.5 s limit, and only then ask the server (with the 2 s limit as
before). The 0.5 s limit is on the connection only: a running server takes a connection at once
however busy it is (the system accepts it for the server), so a server that is up but slow to
answer still reads as running and no second one is started against it (a test checks a server
that takes 1 s to answer). `Shutdown.bat` gets the same limit (`curl --connect-timeout 0.5`). The
page has no such check of its own. Measured on a server of its own, before and after:

| | before | after |
|---|---|---|
| `status`, server stopped (5 tries) | 2.0 s each | 0.5 s each |
| first command, has to start the server (3 tries) | 3.5 s | 2.5 s |
| `status` during a Benchmark (about 135 calls over 50 s) | running every time, at most 354 ms | running every time, at most 336 ms |
| `Shutdown.bat`, nothing running | 2.3 s (its `curl`) | 0.7 s |

A plain connection to the server during the Benchmark took at most 11 ms. `status` against a
stopped server still answers `running: false` with exit code 0.

**A model download on its own counts as busy.** `status` (and the `/api/gpu` answer behind it)
gains two fields; nothing it had changes:
- `busy`: true while anything is in progress that `shutdown` would cut off, a run (as in
  `gpu_busy`) or a model download, queued or running.
- `downloading`: each download queued or running, as `model` (id, e.g. `whisper:tiny`), `state`
  (`queued`, `connecting`, `downloading`, `retrying`) and `progress` (e.g. `40% of 78 MB`).

`gpu_busy` and `busy_with` still mean "the GPU is not free for another program", and a download
uses no GPU, so it isn't in them: a program that releases the GPU when `gpu_busy` is false does so
during a download, `release-gpu` goes ahead, and the download carries on (tested). The page's
Models tab already shows each download's progress; nothing was added there.

**A download cut off by `shutdown`** (live, the smallest speech model, 78 MB, into a model folder of
its own): before, `status` said `busy: false`; during, `busy: true`, `gpu_busy: false`,
`downloading: [whisper:tiny, downloading]`. `shutdown` stopped it with 10 MB fetched. Afterwards no
server and no download process was left running, the partial file stayed on disk and stopped
growing, the next server listed the model as partial (not installed, no download running), and
downloading it again carried on from the partial file (its first reading was 26%, not 0%) and
finished, with the model installed and nothing partial left. The test files were deleted.

**The page's Shutdown button** (Edge, headless and muted, own server, three tabs): the confirm box
says "Stop the WhisperMerger server?"; afterwards the tab shows "Server stopped — you can close
this tab." A second tab that confirmed Clear cache inside the 0.3 s showed "Couldn't clear the
cache: the server is shutting down." beside the button, and the cache was not cleared; a third tab
reloaded in that moment loaded normally. No script error and no browser pop-up in any tab. Fixed:
the cache counter beside Clear cache read "empty" after a refused answer, though the cache was not
empty; it now stays blank, as when the server doesn't answer. Page tag `app.js?v=68`.

461 tests pass after merging the bleed-ratio change (455 before, 6 new: `tests/test_server_up.py`, `tests/test_status_downloads.py`).
Not checked: Mac or Linux (the connection limit is the same there, the 2 s refusal is Windows
behaviour), a server so busy that the system stops accepting connections for it, and the Shutdown
confirm box saying what is in progress (it doesn't today, for runs or downloads).

## Bleed loudness ratio defaults to 1.5, and Batch remembers only what was changed (2026-11-30)

**New default.** The merge setting `bleed_prefer_ratio` (on a suspected bleed, how many times
louder one microphone must be for its line to be marked `preferred`) now defaults to 1.5 instead of
2.0: in the merge engine, the server's API, the CLI (`--bleed-prefer-ratio`), the MCP tools
`transcribe` and `run_batch`, and the page's *Bleed loudness ratio* fields on Transcribe & Merge
and in Batch. `bleed_window_seconds` (2.0) and `bleed_similarity` (0.7) are unchanged.

**Why.** In the simulated-bleed measurement above (2026-11-28), at the heaviest bleed tested 1.5
marked the right line in 84 of 96 flagged pairs against 43 at 2.0, with no wrong pick at any ratio.
That test gave both microphones the same gain; a microphone set louder than the other needs less of
a gain difference to mislead the pick at 1.5 than at 2.0.

**How Batch remembers settings now.** On a change in Batch the page saves only the merge and
subtitle values that differ from the defaults (before, it saved all of them), so a value nobody
changed follows a later default, as on Transcribe & Merge. One difference: a value set equal to the
current default is not stored, so it would follow a later change of that default. Per-project
settings work as before.

**Settings saved before.** On the first load after the update, once, the page drops a remembered
Batch ratio of 2 (the old default), drops a remembered window of 1 if the 2026-11-29 step had not
already run, and stops storing every value that equals today's default. Other values are kept, and a
2 or a 1 chosen afterwards is kept. A Transcribe & Merge field saved before is kept as it was.

Tests: the ratio is 1.5 in the merge engine, the API, both actions and both CLI commands; a
suspected bleed with one side 1.7 times louder is marked by default and not at 2.0. Page tag
`app.js?v=67`.

**Export panels too (added 2026-11-30).** Each tab's Export panel saved all its values on any
change. It now saves, per tab, only what differs from the panel's defaults (`EXPORT_DEFAULTS` in
`app.js`), the ticked formats included: they are stored as one list, only when it is not SRT alone.
A copy saved before is cut down the same way when the page loads; no export default changed, so
every field shows what it did and no one-time mark is needed. The same one difference applies as in
Batch. The folder last exported into is stored as before. Page tag `app.js?v=72`.

**The single fields too (added 2026-11-30).** The 15 fields saved one by one (Batch's language,
one-transcript-per-file and word timing; Transcribe & Merge's language, tick boxes and merge fields;
Label Track's region pad, language and sentence tick box) kept a value that was set back to its
default. Such a value is no longer stored, and one saved before is dropped when the page loads. The
default is what `index.html` gives the field; all 15, the language menus included, have it there. A
number field compares as a number, so "2.0" is the default 2. Saved values that differ are shown as
before. Page tag `app.js?v=75`.

## No room for an added line, and exports always in start order (2026-11-30)

**No room for an added line.** Before, a line added where the next line starts at once still got
2 seconds and overlapped it (the decision in "An added line lands in the gap after its line",
2026-11-28). That is no longer the default. Edit Transcript's toolbar has a setting beside
*+ Add line at end*, **When there's no room**, used by every row's **+** and by *+ Add line at end*
on every tab with the editor, and remembered with the page's other settings once changed:

- **Refuse** (the default): nothing is added, and a red line says why and how to switch, under the
  row whose **+** was pressed or beside the toolbar's button: "No room for a new line here: the
  next line starts less than 0.25 seconds after this one ends. To add one anyway, set "When there's no
  room" to "Make room", and the lines around it will be moved apart."
- **Make room**: the end of the line it follows and the start of the next line are moved apart,
  half each, to open 1 second for the new line. Neither is left shorter than 1 second; where one
  can't give its half, the other gives more. After 0 to 5 s with the next line at 5 to 9 s:
  0 to 4.5, the new line 4.5 to 5.5, the next 5.5 to 9. When the two together can't open 1 second
  (both are short), nothing is added, and a red line says so.

Settled:

- **No room means a gap under 0.25 seconds** (`MIN_ROOM_SECONDS`, in `frontend/app.js` and
  `backend/actions.py`), not just a gap of zero. It was 1 second at first, lowered the same day (see
  below). A gap of 0.25 to 2 seconds gives a line that fills it, and a longer one 2 seconds.
- **The made-room line is 1 second long, and a moved line keeps at least 1 second**
  (`MIN_LINE_SECONDS`): Export's default *Min dur* is 1 second, so a shorter line's subtitle would be
  stretched over the next line anyway.
- **The next line** is chosen as before: the first line of any speaker starting at or after the new
  line's start, wherever it sits in the list. Only that one line moves; a line already under way is
  left alone, as is a second line starting at exactly the same moment.
- **A moved line is treated as a time changed by hand**: it loses its safe cut times (`safe_start`,
  `safe_end`) and its unsafe cut marks, so Export with safe cut times writes it at its own times.
  Its words and other flags stay as they are, as with a hand edit.
- **Undo**: the editor has no undo, so there is nothing to undo as one step. Escape in a row's text
  still puts back only that row.

`edit-lines --add-after N` (`add_after` for MCP) follows the same rule with `--no-room refuse|make-room`
(`no_room`, default `refuse`). **This changes its default**: where it used to add an overlapping
2-second line, it now refuses, in one sentence that names the option: "no room for a new line after
line 5: line 6 starts less than 0.25 seconds after it would start (14 s); to add one anyway, set
no_room to make-room (--no-room make-room) and the lines around it are moved apart". With
`make-room`, the result's `moved_lines` gives each moved line's number (as `get-transcript` now
numbers it) and its new start and end. A `--start` given is kept: only the next line moves. A
`--start` and `--end` given are used as given, room or not. The rule sits side by side in
`newLineEnd` / `makeRoom` (page) and `_new_line_end` / `_make_room` (`actions.py`), in the same
order of arithmetic, so they give the same times; a test runs the page's own code in Node against
`edit_lines` for each case.

Found: SRT wrote a line with word timings at its words' times, not its line times, so a line end
moved by hand or by *Make room* still ended at its last word in an SRT (TXT, CSV and JSON used the
line times). Fixed the same day (see below).

**Exports always in start order.** Before, every export wrote the lines in list order, and the
editor can leave the list out of order: an added line goes straight after the line it follows even
where another speaker's line started earlier, and a start changed by hand doesn't move its row.
Confirmed with a list out of order: the page's download (each format, and the zip of several),
Export into a folder, the CLI and MCP `export`, and a Batch project's files all came out in list
order, in SRT, TXT, CSV and JSON alike. Label Track uses the same editor and export.

Now `export_times` in `backend/app/export.py`, which every one of those paths already goes
through, also puts the lines in start order, ties by end, as the merge does. It sorts what is
written, not the editor's list: rows don't jump while editing, and the line numbers `edit-lines`
takes (`--line N`, `--add-after N`) still count the list as `get-transcript` shows it. The order is
by the times written, so with safe cut times chosen, by those. A line with no timing stays after the
line before it instead of going to the top at 0. The JSON export is sorted too, so a JSON opened
again later has the same order as the SRT made with it; the `.json` that `edit-lines` writes is the
edited list, not an export, and keeps the list's order. SRT numbering counts up in the written
order, and *Name only on speaker change* now compares each subtitle with the one before it in time:
with a list out of order it used to compare with the row above, which was wrong. Padding, safe cut
times and *Min dur* look at one line at a time, so no other export step depended on the order.

Checked: 482 tests pass (29 new: refuse, make room with both lines giving, one that can't, the next
line that can't, too short to give, a tiny gap, a 1-second gap, the last line, a line under way,
the next line earlier in the list, before the first line, a given start, flags and safe cut times
of moved lines, the page and `edit_lines` agreeing, the CLI and MCP option and refusal; exports in
start order through every path and format). `app.js` passes `node --check`. In the page (Edge,
headless, muted, own server on its own port): the refusal under the row and beside the toolbar
button, the setting kept after a reload, a made-room add (0 to 4.5, 4.5 to 5.5, 5.5 to 9), and an
Export into a folder after it, in SRT, TXT, CSV and JSON, in start order although the list was not.
Page tag `app.js?v=68`.

**Later the same day (2026-11-30): room from 0.25 seconds, and SRT at a line's own times.**

*No room is now a gap under 0.25 seconds.* A new line should fit the space there is, so a gap of
0.25 s or more is room and the new line fills it (up to 2 seconds, as before); only a shorter gap is
no room. The one constant became two, on both sides: `MIN_ROOM_SECONDS` (0.25, the smallest gap
that counts as room) and `MIN_LINE_SECONDS` (1, how long a line *Make room* opens is and the least
it leaves a line it shortens, for the reason above). The refusal, the setting's hover text, the
`edit-lines` help and its refusal now say "less than 0.25 seconds"; *Make room*'s own sentences
keep their 1 second. A 0.25 s gap gives a 0.25 s line, a 0.2 s gap is refused by default, and with
*Make room* a 0.2 s gap is opened to 1 second (0.4 s from each side).

*SRT writes a retimed line at its own start and end.* Found above: SRT times a line by its words,
so a start or end changed by hand, or moved by *Make room*, didn't show in the SRT. Now
`words_in_line_times` in `backend/app/export.py`, the first step of `export_times`, fits such a
line's words to its times before anything else (the safe cut times, the padding and *Min dur* then
work on top as before, unchanged). Every way out shares it: the page's download and Export into a
folder, the CLI and MCP `export`, Batch files and Label Track; the page has no SRT code of its own.

- **Which lines.** A transcribed line starts where its words start and ends where they end: true of
  every one of the 59,773 lines with words in a set of cached transcription results, and the merge
  and Label Track keep it so. A line that no longer does was retimed; every other line, and a line
  without words, is passed through untouched.
- **The rule.** Only the word at a moved edge moves; see the refinement below, which replaced
  the even stretch first built here. The first subtitle starts at the line's start and the last
  ends at its end, and a line's subtitles never overlap each other or come out of order.
- **Also in the JSON export.** The words a JSON export writes for a retimed line are the adjusted
  ones, so the file agrees with itself when opened again. TXT and CSV write no words and are unchanged.

*Nothing else changed.* Checked by rendering SRT with the code before and after this change over 479 cached transcription results (23.9 million lines rendered in all, with text edited on some lines and safe cut times on half of them) and all 384 combinations of padding, safe cut times, *Min dur*, characters per line, lines per subtitle, *Edited lines* (keep word timing, spread evenly, one subtitle per line), *Name only on speaker change* and subtitle limits: 183,936 SRT files, every one byte for byte the same. A test keeps a smaller proof: a fixture of untouched lines (safe cut
times, a long line that splits, edited and rewritten text, text beyond ASCII, a line with no words)
gives the same SRT as before over the same 384 combinations, checked by a hash of the output made
with the code before this change.

Checked: 502 tests pass (7 new, for an end pulled in and pushed out, a start moved each way, a split
line staying inside its times in order, padding and edited text on top, only a retimed line
changing, a *Make room* add with no overlapping subtitles, and the unchanged-output hash; the
no-room tests were moved to the 0.25 s rule). In the page (Edge, headless, muted, own server on its
own port): a 0.3 s gap got a 0.3 s line, a 0.1 s gap was refused with the new sentence, and after a
*Make room* add and an End changed by hand the exported SRT had the moved times (4.200, 8.550,
9.550). Page tag `app.js?v=74`.

**Refined the same day (2026-11-30): a moved edge moves only the word at that edge.** The even
stretch above moved every word of a retimed line, though a hand edit says nothing new about when
the inner words were said, and people cut video on those times. Now `words_in_line_times` keeps each
word's real time wherever it still fits in the line, and changes only what a moved edge forces:

- **Made longer at an end**: only the first word's start (or the last word's end) moves out to the
  line's edge. Every other word time stays as transcribed.
- **Made shorter at an end**: what lies beyond the new edge is brought to it, so a word cut by the
  edge now ends (or starts) there; the words inside keep their real times.
- **The fallback**: only when a word lies wholly outside the line's new times (an end pulled in past
  a whole word or several, a start moved past a whole word), and so would be left with no time at
  all, is that line's run of words stretched or squeezed evenly onto its times, as before. Its text
  is still the line's, so the word is drawn in, not dropped.

Still so: the first subtitle starts exactly at the line's start and the last ends exactly at its end
(before *Min dur*, which may lengthen a short last subtitle as it always has), a line's subtitles
never overlap or come out of order, and the test for "retimed" is unchanged, so a line nobody
retimed is passed through untouched. Rerun on the final code against the code from before any of this: the same 479 cached transcription results and 384 option combinations, 183,936 SRT files, every one byte for byte the same; the fingerprint test passes with its stored value
unchanged. The JSON export now carries a retimed line's real word times, with only the edge words
adjusted (or, in the fallback, the evenly fitted ones).

*A JSON exported earlier with padding or safe cut times on*, opened again and exported, reads as
retimed on every line: its line times were moved out while its words kept their real times. With
the new rule that is harmless. For a long line exported with 0.25 s padding and then to SRT without
padding: before today the SRT lost the padding (2.000 to 9.900, the word times); with the even
stretch it had the padded edges but every split point inside shifted (3.500 became 3.345, 9.200
became 9.406); now it has the padded edges (1.750 to 10.150) and every split point on word timing,
the same subtitles as exporting the original with that padding.

Checked: 517 tests pass (4 new: an end pushed out and pulled into the last word, a
start moved each way, the inner words unchanged to the millisecond, the fallback for an end pulled
in past one word and past several and a start moved past the first word, a split line where only
the last subtitle's end moves, and the reopened padded or safe-cut JSON). No page file changed.

## Descript and Premiere Pro dropped; Resolve gets "CC" and a timeline start (2026-11-30)

The owner decided that Descript and Premiere Pro transcripts are no longer supported, and that
the DaVinci Resolve one stays, with two improvements. The section of 2026-11-28 above is the
history of all three.

**Removed.** On the page and in the backend alike: telling the Descript and Premiere layouts apart,
their parsers, the Descript last-line length (`LAST_LINE_PER_WORD` / `_LAST_LINE_PER_WORD`), their
tests, and their mentions in the README, the start screen, `--help` and the MCP tool
descriptions. The frame-time code, the Frame rate setting and drop-frame reading stay, for Resolve.

**A Descript or Premiere file now** opens the way it did before 2026-11-28, and the way any other
`.txt` without WhisperMerger's `[start --> end]` times does: every non-empty line becomes a line at
0 with the flag `no_timing` (*no timing* in the page), its text as written (a Premiere time line
such as `00:00:01:06 - 00:00:03:08` is a line of its own). No error and no Frame rate setting; the
times can be typed in by hand. `get-transcript` gives the same lines.

**Sound labels get the speaker `CC`** (closed caption): a Resolve entry without a speaker line,
such as `(Phone Ringing)`, was given `Speaker` (`SOUND_LABEL_SPEAKER` on both sides). Which entries
count is unchanged. The Resolve sample checked carries no placeholder entries such as `(Silence)`
or `(Blank Audio)`; if a file has one, it is a line like any sound label (speaker `CC`, its text as
written). An entry with no text at all is skipped, as before.

**Timeline start.** A Resolve timeline usually starts at 01:00:00:00, so its times are an hour
ahead of the audio file. Before, the whole hours of the first entry were removed silently. Now
that guess is shown and can be changed:
- **Page:** a **Timeline starts at** box beside Frame rate, shown only for a Resolve file,
  pre-filled with the guess as a timecode (`01:00:00:00`, or `00:00:00:00` when the first entry is
  under an hour; written with `;` when the file's times are drop-frame). Any timecode
  `HH:MM:SS:FF` (or `;` before the frames) is taken; the times are then read again from the frame
  counts kept per line, as a new Frame rate does, and a time changed by hand since is kept. A
  value that is not a timecode is refused with "Couldn't change the timeline start: it must be a
  timecode such as 01:00:00:00 (hours:minutes:seconds:frames)."; one later than the earliest line
  with "Couldn't change the timeline start: it is later than the first line, which starts at
  01:00:00:23." The times then stay as they were.
- **Frame rate and start together:** the start is kept as a timecode, so its length in seconds
  follows the rate. A new rate re-reads every line from the same start timecode; a new start
  re-reads every line at the same rate.
- **CLI and MCP:** `get-transcript`, `export` and `edit-lines` take `--timeline-start` /
  `timeline_start` (a string), with the same guess as the default and the refusals
  "timeline_start must be a timecode such as 01:00:00:00 (hours:minutes:seconds:frames)" and
  "timeline_start 02:00:00:00 is later than the first line, which starts at 01:00:01:06". Other
  files ignore it, but a value that isn't a timecode is refused for any SRT, TXT or CSV, as a bad
  `frame_rate` is.
- **`get-transcript` result:** for a Resolve file, one more key after `lines`:
  `"timeline_start": "01:00:00:00"`, the start used (also with `full`). Other files don't have it.
  The `.json` copy `edit-lines` writes doesn't keep it, as its times are already counted from it.

The rule, on both sides: a line's time is (its frame count minus the start's frame count) divided
by the rate, the start counted the way the line is (drop-frame or not); "later than the first
line" compares hours, minutes, seconds and frames in that order, so it doesn't depend on the rate.
`_frame_seconds` / `frameSeconds` now take the start as (h, m, s, f) in place of an hour.

Checked: tests for the `CC` speaker, the default start, changed starts at 23.976, 29.97 and 30, each
refusal through the actions, the CLI and MCP, export and edit-lines with a start, and a Descript and
a Premiere snippet opening as untimed text. The page's parser, run in Node, against the backend's
on four Resolve files (one sample, and copies moved to start at 00:59 and 00:00 and made
drop-frame) at eight rates and five starts: 160 comparisons, the same lines, speakers, times to the
millisecond and refusals. With the start left at its guess, both give every Resolve file exactly
the times they gave before. 455 tests pass before merging `main` (453 before: the Descript and
Premiere assertions went from two tests, which now cover Resolve only, and two tests are new).
Page tag `app.js?v=70`. In the page (Edge, headless, muted): a Resolve file, a changed start, both
refusals, a WhisperMerger TXT and a Descript and a Premiere file, each as described here.

## Saying which track picks up bleed, and from which (2026-11-30)

**What it does.** Each track can now say which other tracks of the same recording its microphone
also hears ("Picks up bleed from", none by default). For a pair of lines the merge flags as
`bleed_suspected` where one line's track names the other line's track (and not the other way
round), the source track's line gets `preferred`, whatever the loudness; `bleed_prefer_ratio` isn't
consulted for that pair. Two tracks that name each other, or nothing named, fall back to the
loudness rule unchanged. Which pairs are flagged doesn't change (window, similarity and overlap are
as before), and nothing is removed: the bleed copy stays, flagged as before. With nothing declared
the result is the same as before, line for line. Label Track is not affected.

**Why.** Loudness is plain sample level, so a microphone with its gain set high makes the bleed copy
the louder line and the wrong one is preferred. The user often knows the answer ("the mic picks up
the desktop audio").

**Choices.**
- **Several sources per track.** A mic can hear both the desktop audio and the call audio, so a track
  takes a list. Three microphones in one room that all hear each other name each other, which
  leaves them to loudness, as intended.
- **Tracks, not speakers.** It is stored per track (`track_index`), since two tracks may share a name.
- **Page.** Transcribe & Merge: on a file with two or more tracks, each track row ends in a folded,
  muted "Picks up bleed from: none". It opens a small list of the file's other tracks by the names
  given to them (with their track number), to tick; the summary then reads, for example, "Picks up
  bleed from Desktop audio, Call" in normal text. A click elsewhere or Escape folds it. A one-track
  file has no control. Batch has the same control on each file's track rows: Batch already names
  speakers per file, and files in a batch can have different track layouts, so a per-file statement
  is the honest one there; nothing batch-wide was added to the page.
- **CLI and MCP.** `transcribe` and `run-batch` (MCP `transcribe`, `run_batch` and its per-project
  form) take `bleed_from`: a list of `TRACK:SOURCE`, tracks numbered from 1 as in `--tracks`
  (`--bleed-from 2:1`, several as `3:1,3:2`). In `run-batch` it applies to every file of the project,
  like `--names` and `--tracks`; a project's own `"bleed_from"` goes over it. A file without a named
  track is refused rather than skipped, so files with another layout go in their own project.
  Refusals, one sentence each: `bleed_from 3:1 names track 3, but ep1.mov has 2 tracks`,
  `bleed_from 2:2 names one track twice: a track can't pick up bleed from itself`, and
  `bleed_from '2-1' isn't TRACK:SOURCE, such as 2:1 for track 2 picking up bleed from track 1`. The
  server refuses the same two cases from the page (`track 2 can't pick up bleed from itself`;
  `track 2 can't pick up bleed from track 5: ep1.mov has no track 5`). A named track that is left
  out of the run (unticked, or not in `--tracks`) has no lines, so naming it does nothing.
- **The transcript.** The declaration is recorded where the tracks already are: the JSON's
  `sources[].tracks[]` entry of the track that picks up bleed gets `"bleed_from": [0]` (the other
  tracks' `track_index`, from 0 as everywhere in the JSON). It is left out when empty, so a
  transcript made with nothing declared is unchanged.
- **The cache.** Only each track's transcription is cached, never a merged result, and the merge runs
  again on every run, so a changed statement is never served stale. The cache key didn't need it.
  A batch retry or a file restart reuses the project's tracks as they were sent, statement
  included.
- **Wording.** The *Bleed loudness ratio* hover text (Transcribe & Merge and Batch) now ends "Where a
  track says which track it picks up bleed from, that decides instead." In the editor a line
  preferred by declaration shows the same "possible bleed" and "preferred" chips as before; no
  editor text says "louder".

**Live check.** One simulated two-track recording from `bleed_sim.py`'s voices and filters (2 min
11 s, 28 lines): track 1 "Desk" carries only the first voice, at a quarter of the usual level;
track 2 "Mic" carries the second voice plus the first as bleed at 50% (3 kHz low-pass, 8 ms), with
the mic's gain raised 1.5 times, so the bleed copy is about 3 times louder than its source. Through
the real CLI on its own server, port and cache, large-v3, English: 43 lines, 15 bleed copies
transcribed, 13 pairs flagged in both runs. With nothing declared, 0 of the 13 were preferred
rightly and 13 wrongly (the bleed copy on the mic each time). With `--bleed-from 2:1`, 13 rightly and
0 wrongly; that second run took both tracks from the cache. The runs used a loudness ratio of 2.0, the default
then; at 1.5 the plain run picks the same way, since the copy is about 3 times louder.

**Checked.** New tests: in the merge engine, a declared source preferred while its bleed copy is 4
times louder (and the loudness hook not called), without a loudness hook, declared both ways,
nothing declared (identical result, with bleed, overlap and backchannel flags present), three
tracks with one mic hearing two sources (and with only one of them named), pairs that are not
bleed untouched, and same-named tracks; the pipeline's mapping with a track left out and two files
joined; through the API (page path, batch, refusals, the written JSON), the actions, the CLI and
MCP (refusals, a batch with a project's own statement, a retry), and two runs from cached
transcriptions with different statements. 504 tests pass (11 new). In Edge, headless and muted, on its own
server and port: the control on a two-track and a three-track file and its absence on a one-track
file, ticking two sources, a rename updating the summary, a click outside and Escape folding it,
what the page sends, the same in Batch, the window at 700 px wide with the list open (nothing
scrolls sideways), and the editor showing the declared run. Page tags `app.js?v=71`,
`styles.css?v=44`.

**Not checked.** A real recording with a real microphone (only the simulation above), the MCP
server from a real MCP client (the tests call its tools in process), and screen readers on the
folded control.

## The Shutdown confirm box says what stopping would cut off (2026-11-30)

The owner decided that the page's Shutdown box should say what is in progress. Page only; the CLI
and MCP `shutdown` have no confirm step, and `status` already reports it.

**The box.** On the click the page asks `GET /api/gpu`. With nothing in progress the box reads as
before: "Stop the WhisperMerger server?". Otherwise these lines come above the question:
- "Not finished yet: " and the counts, e.g. "1 transcription and 2 downloads." (kinds:
  transcription, batch, Benchmark, download). A lone download is named with how far it got, e.g.
  "1 download (whisper:tiny, 40% of 78 MB)".
- For runs: "The run will be lost and can't be resumed." ("The runs" for several), then, with a
  transcription or a batch, "Tracks already transcribed are kept for a retry.", and with a batch,
  "Transcripts a batch has already written stay."
- For downloads: "The download will stop, but what it has fetched is kept: downloading it again
  carries on from there." ("The downloads", "they have", "them" for several).

Queued, running, pausing, paused and waiting-for-an-answer runs all count and read the same: every
run is held only in the server's memory, so none survives. A finished track is in the cache, which
stays on disk (for Label Track it is a finished speaker, reused only if the same regions are marked
again). A batch writes each transcript as it finishes. A Benchmark's timings are lost. A download
keeps its partial file (tried live, see the section on a lone download counting as busy) and does
not start again by itself.

**Never in the way.** If `/api/gpu` fails, answers with something else, or takes more than 1 s, the
box is the plain one. A second click while the page is asking opens no second box. Buttons, their
style, Enter, Escape and what happens after *Stop the server* are unchanged.

Checked in Edge (headless, muted) against an own server on its own port. The "in progress" states
were made by a test-only launcher that put idle run and download records into the server's
registries, so the real `/api/gpu` reported them; no run or download took place. The fallbacks:
the endpoint answering 500 or after 3 s, intercepted answers (dropped, 503, 404, not JSON, without
`downloading`), and a second tab after the server had stopped (the plain box after about 1.3 s). At
700 px and 360 px the box stays inside the window and its text wraps. `app.js` passes
`node --check`. Page tag `app.js?v=73`. 506 tests pass after merging `main` (none new: the change
is page only).

## A Label Track run counts as its own kind (2026-11-30)

The Shutdown box called a Label Track run a "transcription" and added "Tracks already transcribed
are kept for a retry.", which rarely helps with such a run.

- `GET /api/gpu`, and so `status` in the CLI and MCP, gives a Label Track run the kind
  `label_track` in `busy_with` (before: `transcription`). Its `id` and `state` are as before, and so
  are `busy` and `gpu_busy`. `release-gpu` is refused as before, and its sentence now names the run:
  "a Label Track run is running" (before: "a transcription is running").
- The box counts it on its own ("1 Label Track run", "2 Label Track runs"). "Tracks already
  transcribed are kept for a retry." appears only with a transcription or a batch.
- Nothing is promised for a Label Track run alone. Its finished speakers are in the cache, but the
  regions and speaker labels are only on the page, and a speaker is reused only when exactly the
  same regions are marked again.

## Partial / outstanding (v1 polish)

- **FR-MG-4 bleed (P1):** detection flags `bleed_suspected`; the louder mic's line is marked
  `preferred` from per-track loudness measured before each temp wav is deleted, only when it is at
  least *Bleed loudness ratio* (default 1.5×) louder. Verified on a synthetic 15% cross-bleed
  recording; the default is still untuned on real bleed footage (OQ-3). Measured on simulated
  bleed at 3 to 50% (2026-11-28, "Bleed loudness ratio on simulated bleed" above): no wrong pick at
  any ratio from 1.2 to 4; the 1-second window misses more pairs than the ratio does.
- **Portuguese (Portugal) + large-v3 punctuation merge (#23), experimental:** built and off by
  default. Verified only on one 14 s synthetic European Portuguese clip (Windows Helia voice):
  CAMÕES 0% word errors / 1 punctuation mark, large-v3 2.9% (Brazilian *econômico*) / 5, merge
  0% / 5. Needs thorough testing on real recordings before it's trusted or turned on by default;
  the checklist is on issue #23. Tool: `backend/compare_pt.py`.
  First real test (2026-11-09): RTPSpeech, two RTP newsreaders, ~7 min each, clips joined so
  alignment runs across many 30 s windows. Word errors (ignoring accents) CAMÕES 18.5% / 25.0%,
  large-v3 12.8% / 16.7%, merge = CAMÕES. CAMÕES drops whole phrases more often and writes
  numbers as words; on this clean broadcast speech it does not hear better than large-v3. The
  merge works as designed (sentence ends found 89–94% vs CAMÕES's 47–55%) but can't restore missed
  words. Stays off by default. Caveats: two speakers, clean studio speech, transcripts slightly out of
  step with the audio. Timing not measured cleanly (another app held 6.5 GB of VRAM).
  **Clean timing (2026-11-09):** the app's real path (`transcribe_track`, pt-PT, no cache), two RTP
  tracks of ~7 min in a row after a warm-up, each setting in a fresh process, run twice; GPU had only
  Windows + NVIDIA Broadcast (1 GB). After both spill fixes (below, and the #37 margin): setting off
  30.7 / 30.6 s, on 65.1 / 65.7 s, so the merge costs about **2×** (roughly +17 s per 7 min track): each track also
  swaps models (unload CAMÕES, load large-v3, reload CAMÕES for the next). Before that fix it looked
  like 1.6× (off 47.0 / 61.9, on 78.1 / 93.9) only because "off" was slowed by the spill too. Words
  are identical either way; punctuation marks 61 → 133 and 73 → 120. Keeping both models loaded is
  much slower on 12 GB (165.6 / 248.6 s): only batch 5 fits and it still spills 1.3–1.4 GB.
  `compare_pt.py` times transcription only (no swaps, no warm-up), so use the app path for timing.
  Any GPU timing in this project needs a clean GPU, or it measures the other app.
- **Word timing left GPU memory behind (fixed 2026-11-09).** After `whisperx.align`, PyTorch kept
  1.1–1.7 GB of spare working memory on the card on top of the 1.2 GB word-timing model, so every
  track after the first in a run spilled its batch into system memory: 41–57 s instead of 6.7 s for a
  7 min track's transcription (A/B, twice each). `transcribe_track` now calls
  `torch.cuda.empty_cache()` after aligning. Any language, any multi-track file or batch.
  The small spill left after this (0.1–0.7 GB at batch 16) was the batch-size margin, now 0.9 GB
  (see #37 above).
- **FR-UI-5 output toggles:** only _Show Speakers_ is implemented. _Show Transcription_, _Show
  CC_ and _Strip Silence_ are **not applicable** (decided 2026-11-09): they came from Transcript
  Merger, which worked on DaVinci Resolve transcripts. There, "transcription" is dialogue, "CC" is
  closed-caption sound labels (a door slam), and long gaps are written as "silence" entries.
  Whisper's output has neither sound labels nor silence entries (its voice detection drops silence
  first), and Resolve compatibility is no longer a goal. Add them back only if Resolve transcripts
  are imported again.
- **FR-UI-3:** done (2026-11-28). An added line starts where the line before it ends and lasts
  2 seconds, or less to end where the next line starts; the same rule for `edit-lines
  --add-after` / `add_after`. Where no gap is left it still gets 2 seconds (a decision, below).
- **FR-UI-7 keyboard:** done (2026-11-09). In a text cell: Enter inserts a line break; Ctrl+Enter
  goes to the next line; Escape reverts the line; Ctrl+↑/↓ jump rows; plain ↑/↓ move the caret
  through the text and, from its very start/end, on to the row above/below (landing at the end of
  the text going up, the start going down, so every line of a multi-line cell is visited).
- **FR-UI-6:** done (2026-11-28). Premiere Pro and DaVinci Resolve transcripts get a frame rate
  setting per file in Edit Transcript (and `--frame-rate` / `frame_rate` for the CLI and MCP);
  see the section of that date.
- **FR-UI-9:** done (2026-11-09). Switching tabs never lost anything (tabs are hidden, not rebuilt);
  now each tab's settings also survive a reload or restart, in this browser (`localStorage`
  `wm-settings`): Batch language, one-transcript-per-file and its merge + subtitle settings;
  Transcribe & Merge language, conflict detection and thresholds; Label Track region pad and
  language; and each tab's Export panel (formats, limits, pad, speaker options). Not remembered:
  files, filenames, zoom, per-project overrides. Models-tab settings are saved by the server.
- **FR-MD-2 import:** Edit tab now loads **all of our export formats** — JSON / SRT / TXT / CSV
  (auto-detected by extension, with a content sniff fallback; parsers in `app.js` mirror
  `export.py`). JSON round-trips word-level timing; SRT/TXT/CSV import as plain segments
  (`words:[]`). Generic third-party SRT loads too (the parser isn't WhisperMerger-specific);
  the plain-text transcript of DaVinci Resolve opens too (2026-11-28, with a timeline start since
  2026-11-30); its XML is still unsupported. Descript and Premiere Pro transcripts are not
  supported (dropped 2026-11-30): they open as untimed text like any other.

- **TXT without timestamps opens in Edit Transcript as lines with no timing (2026-11-25):** Export
  has a *Timestamps in TXT* option (on by default). With it off, TXT lines have no
  `[start --> end]`; with *Show speakers* off too, TXT is the text alone. Edit Transcript now loads
  such a file (`parseTxt` in `frontend/app.js`): every non-empty line becomes one transcript line,
  a leading `Name: ` is read as the speaker (same rule as timed TXT, otherwise "Speaker"), Start and
  End are 0, and the line carries the `no_timing` flag, shown as *no timing* in the Notes column.
  A file that mixes timed and untimed lines loads both, and pasted plain text loads the same way.
  Typing a Start and a later End on a line removes its mark. The flag is an ordinary entry in
  `flags`, so it survives a JSON or CSV export and reload with no model change. The export summary
  warns, with a count, when lines with no timing are about to go into a format that carries times
  (SRT, CSV, JSON, or TXT with timestamps on); they would be written at 00:00:00. It shows even
  with *Don't show again* ticked, and doesn't block the export. The CLI and MCP `export` have the
  switch too (`--no-txt-timestamps` / `txt_timestamps: false`); `run_batch` takes no export
  options, so it has none. Still true: timing isn't recovered, only typed back in by hand, so keep a
  JSON (or a timestamped TXT) for anything that may need editing later. A line break inside one
  line's text comes back as separate lines (the extra ones marked *no timing*). The text stays one
  line per transcript line (no flowing-paragraph mode).

## Validation — real-world stress test ✅

- **SM-1 / SM-2 / NFR-1 — validated** on a real 56 GB / 1h51m / 4-track OBS recording (cold):
  full file transcribed end-to-end in **~10 min** (≈7.4 h of track-audio across 4 tracks),
  **11,860 words**, full 6639s coverage, coherent text + per-word timestamps, deterministic on
  re-run. Beats NFR-1's 12–20 min / 5 h budget. Stage breakdown: ~2.6 min extraction (four
  full-file demuxes), ~7.5 min transcription+align (incl. one-time model load), merge negligible.
- **Extraction overlap — resolved:** extraction is single-pass (`extract_tracks` reads the source
  once for all tracks) and now **prefetched** — `extract.extract_ahead` extracts the next file while
  the GPU transcribes the current one, so the GPU no longer idles between files. GPU throughput is
  tunable via `WHISPERMERGER_BATCH_SIZE` (default 16, and `Startup.bat` ships 16: on a 12 GB card 24 and 32 spill into system memory and
  run slower, measured 2026-11-08, see #24). See the
  2026-06-19 "GPU uptime" entry below.
- **Bleed (FR-MG-4):** the near-duplicate-text flag works, but real "duplicate lines across
  speakers" on this footage turned out to be **clean-vs-processed captures of the same mic**, not
  bleed — solved by deselecting the redundant track, no algorithm needed. Model-based RMS
  resolution remains unbuilt/untuned (deferred).

## v2 — single-track manual diarization (PRD §11.4) — built

For recordings with no stems (one mixed track, multiple speakers). All phases done:

- **Phase A (engine) — DONE.** `diarize.py`: silero-VAD speech detection + per-speaker region
  transcription with timeline remapping → merge (`/api/vad`, `/api/diarize`). Validated on real
  footage (22 speech regions found in a 60s vlog slice; remapping unit-tested).
- **Phase B (labeling UI) — DONE.** "Label Track" tab: WaveSurfer.js waveform (vendored,
  offline), `/api/track-audio` feed, VAD-seeded regions, speaker buttons + colors, click/
  number-key assignment, drag-to-create + drag-to-resize regions (free via WaveSurfer),
  per-region playback → `/api/diarize` → result in the editor.
- **Multi-file sequencing — DONE.** Add several single-track files in the Label tab → they
  concatenate into one combined waveform (`/api/combine`, cached) whose timeline is the
  sequenced one, with file-join markers; reorder/track-change auto-rebuilds. Reuses the whole
  single-file flow (VAD/label/diarize/preview) unchanged.
- **Phase C (refinement) — DONE.** Boundary drag + free-span (WaveSurfer), **bulk-assign**
  (shift-click a run / ctrl-click multi-pick → one speaker), and the **single-track ↔
  split-lane view toggle** (one row per speaker + an unassigned row, blocks on a shared
  timescale, click to select).
- **Overlapping speech — supported.** Two overlapping regions assigned to different speakers
  represent talk-over ("Duplicate region" copies a span onto another speaker); each is
  transcribed and the merge flags `overlap`, and split-lane shows it cleanly. Per PRD §11.4,
  truly simultaneous speech still yields one (garbled) line per speaker — a known limit.
- **Silent server crash fixed (2026-11-08, #25).** Switching tracks fires a new `/api/vad` while the
  last one still runs, and the server handles each request on its own thread. silero-VAD keeps state
  between chunks, so two threads sharing it corrupted memory (Windows logged heap corruption,
  `0xc0000374`) and the server quit with no traceback. `detect_speech` now runs one at a time
  (`_vad_lock`), and the UI drops a detection result if you've moved to another track meanwhile.

## Model downloader: queue, honest status, Download all (2026-11-08, #26)

- **Queue** — `DownloadManager` runs `MAX_PARALLEL` = 2 at once (a semaphore); the rest show *queued*.
  A run's `ensure()` passes `skip_queue` so it never waits behind a Download all. A queued model that
  got installed meanwhile is marked done without fetching again.
- **Honest status** — `queued | connecting | downloading | retrying | done | error | canceled`.
  A stall reads "no data for 90 s, retrying (attempt N)"; any other fetch failure shows its real
  error while retrying, and errors no retry fixes (`_PERMANENT`: 404/401/403, not found, gated, disk
  full, access denied) fail at once.
- **Disk check** — before each download, `need > free` on the target drive fails with both sizes.
  `/api/models` returns `disk_free` for the Download all confirm.
- **Download all / Cancel all** per section (speech, word-timing) with done / total, speed and time
  left. The row updates in place, since rebuilding it every second swallowed clicks.
- **No orphan downloads** — `app.fetch` exits when its stdin (held by the server) closes, so
  Shutdown or a crash no longer leaves a download running to fight a restarted server's.

- **Feedback from #25 (2026-11-09).** *All tracks* toggle (multi-track file only): the other tracks
  as read-only waveforms under the main one, same width (fit width × zoom) and scroll (WaveSurfer's
  `scroll` event), amplitude from the Amp slider; peaks from `/api/peaks/{id}?track=N`, which reuses
  the full-track wav Label Track extracts (freed by `/release`). Speech detection already ran on
  load; the button is now *Detect again* at the end of the row, asks before replacing labeled
  regions, and Region pad re-pads the last detection straight away while nothing is labeled.
- **All tracks stays sharp when zoomed in (2026-11-09).** It was blurry past ~zoom 10: 4000
  whole-file peaks stretched over one canvas (capped at 16384 px). Now each row's canvas is only
  as wide as the view and redraws as it scrolls, from the whole-file peaks at first, then from a
  window around what's on screen (`/api/peaks/{id}?track=N&start=&end=`, one column per pixel,
  the view plus one view-width either side). Windows are scaled by the whole track's loudest point
  so they match. One window request at a time; when it lands, the next one follows the view.
- **Language dropdowns fit their longest name (2026-11-09).** They were 120 px like every field and
  cut "Portuguese (Brazil)" to "Portuguese (I"; the three Language selects now size to their options.

## Label Track lanes line up with the waveform, and a time ruler (2026-11-28)

From the 28 November UI review: A8 with the 10 November findings 5 (split lanes don't line up) and
6 (no time ruler). Page only (`frontend/`), no server change.

- **Why the lanes didn't line up.** The lanes were a separate strip with their own scroll position,
  which never followed the waveform, and their own scale: (panel width minus a 122 px name column)
  times the zoom, where the waveform uses its full width times the zoom. Zoomed in, each block was
  also a canvas placed with only a top and a bottom, so the browser gave it a canvas's built-in 2:1
  shape: wide blocks grew taller than the lane and spilled into the one below.
- **Now** each lane spans exactly the waveform's view and shows the same stretch of time. Block
  positions are read from the waveform itself (the page position and width of its scrolling
  content, and its decoded duration), so they hold at any zoom, scroll position, padding or screen
  scaling, with one file or joined files. Blocks follow every scroll and zoom (once per frame), are
  cut at the view's edges, and keep the lane's height. The lane's name, swatch and count sit on its
  left end instead of in a column of their own, as in "All tracks". The mini waveforms are drawn at
  the screen's pixel density and only for their visible part.
- **Time ruler** (`drawTimeRuler` in `app.js`, shared): ticks and labels in the mono stack, a
  labelled tick at least 64 px apart, from 0.01 s up to an hour, with quieter minor ticks between;
  `m:ss`, `m:ss.d` or `m:ss.dd` zoomed in, `h:mm:ss` for files of an hour or more. Colours come
  from `--line` and `--muted`. It sits above the Label Track waveform, above the lanes (replacing
  their old ruler), and above the transcript waveform in Transcribe & Merge, Label Track's result
  and Edit Transcript, where it scrolls with that waveform.

**Measured** in Edge, headless and muted, own server on port 8791, a 2 min 11 s two-track test
recording from `bleed_sim.py`, alone and joined to a second one (4 min 22 s): the page position of
every region edge visible on the waveform against the same edge in its lane, at zoom 1, 4, 20 and
100, scrolled to the start, middle and end, with 2 and with 5 speakers (40 views; zoom 1 has no scrolling).

| | largest difference | blocks outside their lane |
|---|---|---|
| before | 52 to 118,671 px (126 px at zoom 1) | up to 5 per view |
| after | 0.5 px (0.03 px or less in 37 of 40 views) | none |

Every block was in its own speaker's lane in both. Also 0.03 px at 150% screen scaling and at a
912 px window. Screenshots in `ui-review/2026-11-28/after-lanes/` (not in git). The old lane ruler
styles (`.lane-ruler`, `.lane-axis`) are no longer used.

Checked: 305 tests pass; `app.js` and `labeltrack.js` pass `node --check`. Not checked: dragging
or resizing a region while zoomed (the lanes redraw on each change as before), very long files
(over an hour), touch scrolling, a real transcript in Transcribe & Merge (checked in Edit
Transcript with a pasted transcript and its source attached, the same component).


## No console window when the server runs in the background (2026-11-30)

**Seen:** when another program drives WhisperMerger through the CLI or the MCP server and no server
is running yet, a black console window appeared on the desktop and stayed open for as long as the
server ran. Started from `Startup.bat` (or any console), no window appeared.

**Cause:** `ensure_server()` in `actions.py` started the server with `DETACHED_PROCESS`, which
leaves it with no console at all (Windows ignores `CREATE_NO_WINDOW` next to it). The venv's
`python.exe` is a small launcher that starts the real interpreter as a child, and a console program
started by a process with no console gets a new, visible console of its own. So the window was the
server's own interpreter, and ffmpeg and ffprobe then ran inside that visible console. Had the
server been started without the launcher, each ffmpeg and ffprobe run would have opened its own
window instead.

**Fix:** `ensure_server()` now starts the server with `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`:
a console of its own that is never shown, which everything it starts shares. It still outlives the
CLI, is not reached by Ctrl+C in the caller's console, and writes `backend/tmp/server.log`. Every
program the server starts also passes `creationflags=NO_WINDOW` (`app/__init__.py`;
`CREATE_NO_WINDOW` on Windows, 0 elsewhere): ffmpeg (`extract.py`), ffprobe (`probe.py`), the model
download process (`modelstore.py`), the file and folder pickers (`routes/api.py`, whose dialogs
still show) and the benchmark's speech synthesis (`benchmark.py`). "Open folder" still opens
Explorer. `tests/test_no_console_window.py` fails if a new process start in `app/` or `actions.py`
leaves out `creationflags`, or if `ensure_server()` uses `DETACHED_PROCESS` again.

**Measured** with a counter that logged every new visible top-level window and its process, own
server on its own port, a 10 s two-track test file: `add-files` through a hidden CLI (ffprobe), a
track sample, a preview clip and a track's waveform (ffmpeg), then shutdown.

| | console windows from WhisperMerger |
|---|---|
| before, server started by the CLI | 1, the server's interpreter, open until shutdown |
| before, server started from a console | 0 |
| after, server started by the CLI (also the folder picker and a short transcription) | 0 |
| after, server started from a console | 0 |

The folder picker's dialog still appeared. The MCP server starts the server through the same
`ensure_server()`.

**Still able to open a window:** WhisperX's own `load_audio` runs ffmpeg without the flag (each
transcription, and the benchmark). It shares the server's hidden console, so it shows nothing, but
it would open a window if the server were ever started with no console at all again.

Checked: 455 tests pass. Not checked: the benchmark run itself, a model download, the file picker
(same code path as the folder picker), and Ctrl+C in the caller's console (by construction: the
server has its own console and process group).


## A detailed editor waveform that stays detailed when zoomed in (2026-11-30)

**What changed.** The editor's waveform (Transcribe & Merge, and Edit Transcript with the source
file attached) used to be 2,000 bars for the whole file, stretched across a canvas the view's width
times the zoom (1 to 20). On an 80-minute file one bar covered 2.4 seconds, so a 0.2 s gap between
lines could not be seen at any zoom, and zooming only made the bars wider. Now:
- **Drawing.** One column per screen pixel (device pixels, so it is sharp on high-density screens),
  loudness mirrored around the middle, drawn only for the stretch in view on a canvas the view's
  width that stays in place (`position: sticky`) inside a spacer as wide as the zoomed file, which
  carries the scrollbar. Silence shows as a thin centre line, so the shape is continuous. Colours
  are the existing waveform grey (`#566`, the same as Label Track's) and signal blue for the
  playhead. Mirrored loudness rather than separate upper and lower extremes: speech is close to
  symmetric at this grain, the editor is for finding where words start and stop rather than
  reading the wave's shape, it matches Label Track, and it halves what is kept.
- **Zoom.** The slider runs from the whole file in view to 200 px a second (at least 20 times the
  whole file, for short files), and each step multiplies the zoom by the same amount, so the
  range is covered evenly. Zooming keeps the moment in the middle of the view in place. The
  vertical zoom is unchanged. The zoom, vertical zoom and scroll position are kept while the editor
  is drawn again for the same file, as before.
- **Detail.** The page first asks for 4,000 values for the whole file (enough for one per pixel
  zoomed out on most screens). Once zoomed in past what those show, it asks for a sharper window
  (the view plus one view either side, one value per device pixel) at most every 150 ms, one
  request at a time; scrolling inside that window needs no request. Until it lands, or if it fails,
  the coarser shape stays on screen.
- **Server.** The first `/api/peaks/{id}` call still makes one full-length downmix wav and deletes
  it, but in the same pass now keeps the loudest sample of every 80 samples (5 ms at 16 kHz; finer
  for files under about 83 minutes, which keep about a million values, so that short files can be
  zoomed past 5 ms without steps), as 2-byte numbers with the file's entry (`fine_peaks` in `extract.py`). Every call after that,
  the whole file or a `start`/`end` window, is answered from those numbers without reading the
  audio again (`peaks_window`); the reply now also says the `start` and `end` it really covers and
  the `grain` (seconds a value). A lock makes two calls for the same file share one downmix. The
  `track=` path Label Track uses is unchanged. Label Track's per-pixel drawing function
  (`drawPeaks`) moved into `app.js` so both waveforms share it; its behaviour is the same.

**Measured** on an 81-minute two-track test file (AAC in MKV) and a 3-hour one, own server, no GPU
work.

| | before | after |
|---|---|---|
| first waveform, server call (81 min) | 3.8 s, 3.9 s | 3.9 s, 4.0 s |
| first waveform on screen in the browser, from attaching the file (81 min) | 5.9 s, 7.2 s | 5.5 s, 5.3 s |
| zoomed-in window (81 min) | none: zooming stretched the same 2,000 values | 2 to 13 ms |
| first waveform, server call (3 h) | not measured | 9.4 s |
| zoomed-in window (3 h) | none | 12 to 13 ms |
| kept per file | 2,000 numbers | 1.0 million values, 2.0 MB (81 min); 2.2 million, 4.3 MB (3 h; the server grew 4.6 MB) |
| fully zoomed in | 5.4 px a second; a 0.2 s gap 1.1 px | 200 px a second; a 0.2 s gap 40 px |

Scrolling fully zoomed in ran at about 140 frames a second in headless Edge on both files.

**Checked in headless, muted Edge** on both files: zoomed out, middle and fully zoomed in on the
same moment with Show line edges on; a 700 px wide window; the 3-hour file fully zoomed in near its
end; the line edges, foot bars and the highlighted line in line with the waveform; click-to-play
starting at the clicked time (within 2 ms) and the playhead moving with the muted clip; zoom and
scroll kept across a redraw of the editor; sharper windows refused by the test, with the coarse
shape staying and no script error; and Label Track's All tracks row still drawn.

**Not covered.** The Transcribe & Merge editor was not opened (that needs a transcription); it uses
the same function as Edit Transcript. A high-density screen was tried only in headless Edge at
twice the pixel density (the waveform is sharp there), not in a real window. The fine values stay
with the file's entry until the server restarts, like the other per-file data (a combined Label
Track recording frees them on release). The line-edge marks are still drawn at CSS pixel size, as
before, so on a high-density screen they are a little softer than the waveform.


## Startup.bat leaves no window open (2026-11-30)

**Seen:** started from `Startup.bat` (or a shortcut to it), the server ran in the .bat's own console
window, which stayed open on the desktop for as long as the server ran. The page also opened at
once, sometimes before the server answered.

**Cause:** the .bat ran `python -m uvicorn` in the foreground, so its window was the server's
console. Windows gives a console window to every .bat started from Explorer; the only way to close
it is for the .bat to finish.

**Fix:**
- `Startup.bat` sets what it set before (`PORT`, `WHISPERMERGER_BATCH_SIZE=16`,
  `HF_HUB_DISABLE_XET=1`), now also `WHISPERMERGER_PORT`, then starts
  `.venv\Scripts\pythonw.exe cli.py start` with `start ""` and finishes. pythonw has no console,
  so nothing waits in a window. A missing `.venv` is checked first: the window stays with one
  sentence and "Press any key".
- `whispermerger start` (`cli.py`, a CLI command only, not an MCP tool): `ensure_server()`, then
  the page at `http://localhost:<port>` (localhost as before, not 127.0.0.1: the page's saved state
  is kept per address). A running server is used, never a second one. A failed start, when there is
  no console to print to, shows a message box: "WhisperMerger didn't start: <reason>; see <path of
  server.log>."
- `ensure_server()` (the one hidden start the CLI and MCP already used):
  - starts the server with `python.exe` when it was itself called from `pythonw.exe`: a pythonw
    server would have no console, hidden or not, and every console program it starts (ffmpeg in
    WhisperX's `load_audio`) would open a visible window (see the section above);
  - notices a server that stops while starting. Port free: "the server stopped while starting; see
    <log>" at once. Port held by something that doesn't answer as WhisperMerger: another 10 s, for a
    busy WhisperMerger already there to answer, then "port <n> is taken by another program; see
    <log>". It used to wait the full 60 s and say "didn't start within 60 s" either way;
  - moves a `server.log` over 10 MB to `server.old.log` before starting, so the two logs together
    stay under about 20 MB (skipped when the log is still open in a running server).
- The page's "still working… first-run model load can take a few minutes" hint (three places)
  now points to `backend\tmp\server.log` instead of "the server window". README and SETUP describe
  the new start.

**For CLI and MCP callers** (`ensure_server()`): unchanged when a server answers. When the start
fails, the error comes sooner and names the reason (above); a busy server that doesn't answer the
2 s check still gets about 10 s more after the second server gives up on the port, where it used to
get up to 60 s.

**Measured** with the counter from the section above (every new visible top-level window and its
process, polled every 10 ms), own server on port 8761 from copies of the .bat files with only the
port changed and the browser open recorded instead of made, started by ShellExecute as a
double-click is; then `add-files` on a 10 s two-track file (ffprobe), one waveform peaks request
(ffmpeg) and `Shutdown.bat`:

| | windows from WhisperMerger |
|---|---|
| before | the .bat's console, open 3.6 s, from the start until shutdown; `Shutdown.bat`'s own, 0.4 s |
| after | the .bat's console for 0.09 s; `Shutdown.bat`'s own, 0.5 s; nothing else |

The server first answered 2.8 s after the double-click; the page open came 0.7 s after that.
- Two starts 0.3 s apart: both opened the page; the second's server found the port taken and
  quit, one server ran. A third start while it ran only opened the page.
- Port taken by another program (a plain web server on the port): after 12.5 s a message box,
  "WhisperMerger didn't start: port 8761 is taken by another program; see …\backend\tmp\server.log.",
  and no page.
- The settings reached the start process (port 8761, batch size 16, Xet off), which hands its
  environment to the server. `Shutdown.bat` and the header's Shutdown request both stopped a
  server started this way (both processes gone, port free).

**server.log growth:** idle, nothing; while a run is open in the page, one line of about 90 bytes
per progress check (every 0.5 s for a transcription, 0.6 s for Label Track, 0.8 s for a batch), so
about 0.4 to 0.65 MB an hour of running, plus a few KB of library warnings each time the models
load. Three weeks of CLI-started servers had made 3.3 MB.

**Still a flash:** the .bat's own console shows for about a tenth of a second. Avoiding it would
mean a shortcut to `pythonw.exe` itself or a script host, not a .bat; setting the shortcut's "Run"
to "Minimized" leaves only a brief taskbar button (not tried).

**Not checked:** a real browser opening the page (Python's `webbrowser`, which on Windows is the
same call as the old `start "" <url>`); the "no answer within 60 s" case live (unit test only);
first-run model downloads; two servers starting at the same moment can each lose a few log lines,
since both append to one file.


## Clear cache shows the cache's size only (2026-11-30)

The readout under Clear cache in the page header now shows only how much space the cache takes
("1.2 GB", "340 MB"), and "empty" when nothing is cached; it no longer counts the transcriptions
(was "42 transcripts · 1.2 GB"). The button's hover text reads "Cached transcriptions: 1.2 GB.
Delete them so the next run transcribes cold (for benchmarking).", or "Nothing cached". The button
is still greyed out when nothing is cached. The server's `/api/cache/stats`, the CLI's
`cache-stats` and the MCP tool `cache_stats` are unchanged: they still give both the count
(`entries`) and the size in bytes (`bytes`).

**Checked in headless, muted Edge** at 1400 px with an empty cache, one in MB and one in GB (the
numbers answered inside the browser): the header keeps one line and the tabs don't wrap.


## The MCP server from a real client, and Ctrl+C in the caller's console (2026-11-30)

A checking pass, no new features. Own server on its own port (8763), its own cache and settings (the
server keeps both under `backend/tmp` of the checkout it runs from, so a separate checkout has its
own; uploads too), the smallest model on disk (`tiny`, set with `use_model` and put back to
`large-v3` afterwards), and two-track test files of 18 to 29 s made with `bleed_sim.py`'s voices
(written to files, never played). Nothing was downloaded or removed.

### Check 1: `mcp_server.py` driven by the official `mcp` client (2.3.0, already in the venv)

The MCP server was started as a client starts it, `.venv\Scripts\python.exe backend\mcp_server.py`,
with the port in its environment, and spoken to over stdio by `ClientSession` / `stdio_client`.
Initialize took 1.5 s; 28 tools listed, each with its docstring as description and annotations
(read-only for the 8 readers, destructive for `remove_model`, `clear_cache`, `shutdown`).

**Schemas.** Every parameter has a type (lists with their item type, `projects` as a list of
objects) and the right default; required means required. No parameter carries a `description` of
its own: their explanations are in the tool description, from the docstring's `name: text` lines
(the CLI's help reads the same lines). Left unexplained there are only the self-evident ones (an id,
`paths`, `source` in a few tools) and `run_batch`'s `formats` and `wait`, `export`'s `filename`.

**Per tool** (time is the tool call as the client saw it; everything ran against the same server
as the CLI comparison):

| tool | calls | result | time |
|---|---|---|---|
| status | down, idle, paused job, before/after shutdown | right fields; `running: false` when down | 0.0 to 0.5 s |
| list_models | speech, word-timing, installed only, settings before/after, wrong `kind` | as CLI; wrong kind refused in words | 12.4 s when it started the server, then 0.1 s |
| use_model | `whisper:tiny` (on disk), back, unknown id | switched; unknown refused (404 unknown model) | 0.2 s |
| add_files | one file, a missing file | tracks listed; missing: "404: not a file: ..." | 0.3 s |
| transcribe | plain, `wait`, `out`, auto-detect, missing file, wrong types, no paths | job id at once; waiting ones "done" with elapsed, files, "English 100%" | 0.1 s; waiting 1 to 12 s |
| get_progress | polled to done, paused, canceled, unknown id | right states; "paused · GPU released" | under 0.2 s |
| get_transcript | job, job full, batch file, .json file, .srt file, edited copy, canceled job, batch id alone, unknown | right lines; refusals in words | under 0.1 s |
| edit_lines | job: rename, change line 1, add after 0, delete last, line 999; file: no out, rename to out, three edits in place on the copy, .srt to out, out = source | all as documented; refusals in words | under 0.05 s |
| export | job to SRT/TXT/CSV/JSON, edited copy to SRT/TXT/CSV, onto its own source, format doc | files byte-identical to the CLI's; refusals in words | under 0.05 s |
| cache_stats, clear_cache | before/after runs, own cache only | counts right | under 0.05 s (2.6 s when it started the server) |
| run_batch, get_batch | two files; three files; `wait` with `out` | done, counts and rows right | 0.2 s; waiting 4.2 s |
| pause, resume, cancel | a job and a batch while running; unknown id | paused (GPU released), resumed, canceled | under 0.1 s |
| retry_batch | nothing failed; right after a cancel; after it settled | "nothing failed or canceled to retry"; "still stopping; try again"; reran and finished | under 0.1 s |
| release_gpu | idle twice, job running, job paused, batch pausing, server down | released then nothing to release; refused in words 3 times; "nothing to release" when down | under 0.2 s |
| set_my_languages, set_auto_portuguese, set_pt_punctuation | set, read back, wrong value, put back | read back right; `fr` refused; all three back to empty / none / off | under 0.05 s |
| get_benchmark | unknown id; a transcription job's id | unknown refused; the job id was taken for a benchmark (fixed, below) | under 0.05 s |
| answer | a job that asks nothing | "409: that job isn't waiting for an answer" | 0.02 s |
| shutdown | running, again when down | `stopped: true`, then `running: false` | 0.03 s |

Wrong calls all came back as a tool error with one readable reason, never a hang or a stack trace:
unknown job / batch ids, a missing file, `line` 999, out = source, export onto its source, format
`doc`, `kind` foo, variant `fr`, an unknown tool name. Badly typed or missing parameters (`paths` as
a string, `tracks: ["one"]`, `line: "abc"`, no `paths`) are refused by the SDK before the tool runs,
with Pydantic's text: one line naming the field and the problem, then a line with the error type
and a link to pydantic.dev. Readable, but not WhisperMerger's own wording.

**MCP against the CLI** (`cli.py --json <command>`, same server, same moment): 36 requests
compared. The answers are the same JSON in every case: status, list-models, cache-stats, add-files
(file ids aside), get-progress, get-transcript (job, full, after edits, .json and .srt files, edited
copy, batch file), release-gpu, get-batch (done, paused, after retry), the settings, and all
exported files byte for byte. The differences:

- MCP returns that JSON as text. Only `add_files` also has structured content (`{"result": [...]}`,
  with an output schema); the 27 others return a plain `dict`, for which the SDK makes no structured
  content, so a client reads the text as JSON.
- A refusal is a tool error reading "Error executing tool <name>: <reason>"; the CLI prints
  "error: <reason>" on stderr, nothing on stdout, exit code 1. The reason is the same text.
- Badly typed values: Pydantic's text over MCP, argparse's over the CLI ("argument --line: invalid
  int value: 'abc'"; for a list option "invalid <lambda> value: 'one'", since its type is a lambda);
  exit code 2. `transcribe` with no file is "Field required" over MCP and "no audio or video files
  found in those paths" from the CLI.
- The CLI prints progress lines on stderr while it waits; over MCP a waiting call says nothing
  until it ends (no progress notifications).
- `--json` goes before the command: `cli.py --json status`. After it (`cli.py status --json`) the
  CLI stops with "unrecognized arguments: --json" and exit code 2.

**Nothing else reaches the protocol stream.** Over every session above, the client's parser saw
no line that wasn't a protocol message. The SDK moves the process's standard output to standard
error while it serves; tried on purpose inside a tool call, a warning and a child process's output
went to the error log, and a `print()` stayed in its buffer until the process ended, after the last
message. The MCP path itself prints nothing (`progress_out` is left off), and the server it starts
writes to `backend/tmp/server.log`.

### A client that goes away

- **Official Python client: the server it started dies with it.** That client puts the MCP server
  in a Windows job object that kills every member when the client closes, and the WhisperMerger
  server that `mcp_server.py` starts (`ensure_server()`) is born inside that job. Seen: the server's
  process and its own children were members of the client's job; when the session closed, port 8763
  stopped answering and the server log ended without a shutdown. A run in progress is lost with it
  (a `transcribe` that waited, cut off: server gone). A server that was already running, started by
  the CLI or the app, is not in the job and stays up. Started the way Node-based clients start a
  server (`child_process.spawn`, whose job lets grandchildren leave it), the server outlived the
  client. Not fixed: `CREATE_BREAKAWAY_FROM_JOB` in `ensure_server()` doesn't help, since this job
  doesn't allow leaving it; the way out would be starting the server through something outside
  the job, a change of its own.
- **A client that just closes the pipe** (server already running): the run carries on, and the MCP
  server process stays until the call it was serving ends (20 s and more with the job paused), then
  exits within a second. Nothing is canceled.

### Check 2: Ctrl+C and closing the console

Each case ran in a real console of its own (`CREATE_NEW_CONSOLE`, window hidden, closed afterwards).
The event was delivered by a helper that attaches to that console: `GenerateConsoleCtrlEvent(CTRL_C_EVENT, 0)`,
which every process in the console receives, as when Ctrl+C is typed; for the close, `WM_CLOSE` to
the console window, as its X button (Windows then sends the close event and ends the console's
processes). The console's first process turns Ctrl+C handling on, as a console the user opens has
it, and logged each Ctrl+C it got, so delivery is seen, not assumed. Survival: the server's process
id on the port before and after, and an answered `status`. The run was four test files joined into
one job (about 88 s of audio, 8 tracks), the event sent while it said "Transcribing track 1/8".

| case | event | caller afterwards | server process id before / after | `status` | the job |
|---|---|---|---|---|---|
| a: `cache-stats` started the server and ended | Ctrl+C in that console (received there) | had ended, exit 0 | 30384 / 30384 | running | none |
| b: `transcribe ... --wait` waiting | Ctrl+C | CLI ended at once, exit code 130, printed nothing more | 35868 / 35868 | running, the job listed | kept running, done in 19 s |
| c: `transcribe ... --wait` waiting | console window closed | CLI and the console's processes ended | 32532 / 32532 | running, the job listed | kept running, done in 20 s |
| d: the MCP server in that console, its `transcribe` (wait) running | Ctrl+C (the MCP server got it: `KeyboardInterrupt` on its stderr) | MCP server stopped answering, neither the waiting call nor a new `status`; it exited only when its input pipe was used or closed, code 0xC000013A, with a traceback on stderr | 8820 / 8820 | running | kept running, done in 19 s; its answer never reached the client |

In case b the CLI prints no job id (`--json` prints only at the end) and no word about the run
carrying on, so the person who pressed Ctrl+C has a job still using the GPU that only `status`
shows; with `--out`, the files are never written (the CLI writes them after the wait).

### Fixed

- `get_benchmark` (`GET /api/benchmark/{id}`) took any job id: a transcription's id came back as a
  benchmark with that job's status and its transcript as the "results". It now answers
  "404: <id> isn't a Benchmark run" for a job that isn't one. The page reads only its own benchmark
  ids. Test: `test_get_benchmark_refuses_the_id_of_a_transcription`. 526 tests pass.

### Not checked

`download_model`, `cancel_download` and `remove_model` (they download or delete); `run_benchmark`
(it times all 17 speech models on disk from cold, well over a few minutes); `answer` to a real
question (it needs a language whose word-timing model is a big download). Whether the MCP clients
in actual use put their servers in such a job, and in which console they start them; Ctrl+C in a visible
console window rather than a hidden one (the same console and the same event).


## A refused Clear cache shows under the button (2026-11-30)

A refused clear no longer puts a red sentence in a box under the header. The size under Clear cache
turns red and reads "couldn't clear", and the whole sentence ("Couldn't clear the cache: the server
is shutting down.") is the button's hover text. A tab switch or the next press brings the size back,
also when that press is canceled in the confirm box. When the size can't be read either, as during a
real shutdown, the readout goes empty and the hover text returns to the page's own. DESIGN.md
records this as the one exception to its error-sentence rule.

**Checked in headless, muted Edge** at 1400, 1000 and 700 px, the refusal answered inside the
browser: the header keeps its height, the tab names stay on one line, the red readout and the hover
text are as above, and after a tab switch the size is back; at 1400 px also Cancel, an accepted
second try, the size request refused too, and no answer at all. While "couldn't clear" shows, the
button is 6 px wider (it is longer than "Clear cache"), so the tabs sit that much further left.

**Not checked:** the hover bubble itself (headless Edge draws none; the pointer over the readout does
land on the button that carries the sentence); a real server shutting down mid-clear; other browsers.


## `--json` is accepted after the command name too (2026-11-30)

`cli.py status --json` now works like `cli.py --json status`, for every command and alias and for
`start`; before, it stopped with "unrecognized arguments: --json" and exit code 2. Both at once is
fine. `--json` before the name is unchanged. Each command's `--help` now lists the option. The MCP
server doesn't use the CLI's parser, and no command has a parameter called `json`.

**Checked, without the GPU:** `test_cli_json.py` (every command parsed with it before, after, both
and neither; same output and same refusal text and exit code from each place; one help line per
parser); 576 tests pass. The old and the new `cli.py` against a test server on its own port: the same
exit code, output and error text with `--json` before the name (old) and in either place (new) for
status, list-models, add-files (file ids aside), the two settings, release-gpu with nothing loaded,
get-transcript of a file, refusals, and status, shutdown and release-gpu with the server stopped (a
running server was shut down once, with `--json` after). The parsed request is also the same for
transcribe, answer, get-progress and get-transcript of a job.

**Not checked:** a real `transcribe`, and a real job's progress, question and transcript (they need
the GPU).


## Ctrl+C while the CLI waits says the run carries on (2026-11-30)

**Seen** (case b of the Ctrl+C check above): Ctrl+C during `transcribe --wait` ended the CLI with
exit code 130 and not a word, while the job kept running on the server and the GPU; after `--out`
the files were never written. The run still keeps running (nothing cancels it); the CLI now says so.

**Fix.** `transcribe`, `run_batch` and `run_benchmark` start their run through one helper that keeps
the run's id in `actions.started` (empty before the start request is sent, "sent" while it is out,
then the id). `cli.py`'s one Ctrl+C handler reads it and, only for a command that waits, prints on
stderr (stdout stays empty, with or without `--json`; exit code still 130):

- `transcribe --wait`: "Stopped waiting, but job ID is still running on the server." / "Follow it
  with: whispermerger get-progress ID    Cancel it with: whispermerger cancel ID" / "Once it is
  done, read it with: whispermerger get-transcript ID".
- `transcribe --out`: the first line ends "; its transcript files were not written.", the last is
  "Once it is done, write them with: whispermerger export ID --out FOLDER --formats srt,json"
  (the formats given; the folder quoted when it has a space).
- `run-batch --wait`: "Stopped waiting, but batch ID is still running on the server; it writes each
  transcript as its file finishes." / "Follow it with: whispermerger get-batch ID    Cancel it with:
  whispermerger cancel ID".
- `run-benchmark --wait`: as `transcribe --wait`, "benchmark ID", last line "Once it is done, read
  the results with: whispermerger get-benchmark ID".
- Before the start request was sent (files being registered, or the server starting): "Stopped
  before anything was started on the server." While it was out with no answer yet: "Stopped while
  the server was being asked to start the run, so it may be running: whispermerger status lists
  what is."

No other command waits for a run (`retry-batch` and `download-model` return at once); Ctrl+C on any
of them is unchanged: exit code 130 and nothing printed. The MCP tools return the same as before.

**Checked.** `test_cli_ctrl_c.py`: each waiting command interrupted in its wait, with `--json`
before, after and not at all (message, id, empty stdout, 130), the job or batch still running and
the printed `get-transcript`, `export` and `cancel` working; Ctrl+C before and during the start
request; five commands that don't wait print nothing. 597 tests pass. Live, on an own server on its
own port (the one first planned was held by another program and left alone), `large-v3`, a real
CTRL_C_EVENT to a hidden console of its own as in the check above, the CLI printing into that
console, its screen read back afterwards:

- `transcribe long_d.mkv --language en --out <folder> --wait` (29 s, two tracks), Ctrl+C at
  "Transcribing track 1/2": exit code 130, the screen ended with the three lines above, the
  server kept its process id, the job ran on and was done in 13 s, nothing was in the folder; the
  printed `get-progress` (running, then done), `export` (wrote the .srt and .json) and
  `get-transcript` worked as typed.
- `transcribe` of four fresh files joined (8 tracks) `--wait --json`, stdout to a file, Ctrl+C at
  track 1/8: exit code 130, stdout empty, the three lines on screen; the printed `cancel` answered
  "canceling: True" and the job ended "canceled · 2 of 8 tracks transcribed, kept for a retry".

**Not checked:** `run-batch --wait` and `run-benchmark --wait` live (tests only); Ctrl+C typed in a
visible console window; a second Ctrl+C while the message is being printed.


## A retimed line's stray words, and a memory limit on waveform values (2026-11-30)

### A word wholly outside a retimed line no longer re-times the whole line

**Was.** `words_in_line_times` (in `backend/app/export.py`) kept every word's real times on a
retimed line only while every word still had some time inside the line. One word left wholly
outside (an end pulled in past a whole word, a start moved past one) made it stretch or squeeze
the line's whole run of words evenly, so shortening a 20-word line past its last word moved all
20 words and every SRT split inside the line.

**Now.** Only what the moved edge forces changes. Words that still have time in the line keep
their real times, clipped at its edges, as before. The rule for the strays: at each end with
words wholly outside, those words and the nearest word that still fits share the time from that
word's start to the line's end (at the start: from the line's start to that word's end), one after
another in their order, each in proportion to its own length (counted as at least 1 ms, so a word
of no length still gets some). When only one word still fits and there are strays on both sides,
all the words share the whole line that way. When no word has any time in the line (it was moved
somewhere else entirely) the even stretch is kept, as is the "words of no length" case; a line
nobody retimed is still passed through untouched.

Example, a line "we should probably head out before it gets dark" (words 10.0 to 14.4 s) with its
end pulled in to 13.9 s, past the whole of "dark", exported as SRT at 20 characters, one line:
before, every subtitle moved (10.000 to 10.798, 10.886 to 11.684, 11.773 to 13.014, 13.102 to
13.900); now the first three keep the words' real times (10.000 to 10.900, 11.000 to 11.900,
12.000 to 13.400) and only the last changes (13.500 to 13.900, "gets" and "dark" sharing it).

There is one copy of this fitting: the page's download and Export into a folder, the command line,
the MCP tools and the batch all write through `export_times` on the server. The page has none.

**Checked.** `test_srt_line_times.py`: a stray run at the end (one word, several), at the start, at
both ends (the words between keep their real times exactly), one word fitting with strays on both
sides, all words outside, a line of one word, and 4,000 random lines with random new times
checking order kept, never backwards, never outside the line, every word some time when the line
has length, exact first start and last end, untouched words exact, and an untouched line the same
object. The fingerprint test of untouched lines passes with its stored value unchanged.

### The editor's detailed waveform values have a memory limit

**Was.** The first time the editor asks for a file's waveform (`/peaks/{file_id}`), the server
makes a downmix and keeps the file's fine values (about 5 ms each: about 2 MB a file up to 83
minutes, 4.3 MB for 3 hours) with that file until the server restarts. Nothing ever dropped them,
so a long session over many files only grew.

**Now.** The most recently used files' values are kept up to 256 MB in all (`_FINE_PEAKS_KEEP` in
`backend/app/routes/api.py`, a constant, not a setting); beyond that the least recently used are
dropped, and a dropped file's values are made again the next time its waveform is asked for. 256
MB keeps over a hundred typical files (or about 60 three-hour ones) instant, so in normal use
nothing is remade, while capping the memory at a small part of a working machine's. The file being
asked for is never the one dropped, even when it alone is over the limit. One file is still
computed once however many ask at once (its own lock, as before); the bookkeeping has one short
lock of its own that is never held while waiting for a file, so dropping one file can't deadlock
with computing another, and an answer being worked out keeps its own reference to the values, so
dropping them meanwhile can't affect it. What `/peaks` returns is unchanged.

**Checked.** `test_api.py`: with the limit lowered to two files, the least recently used is dropped,
a file used again survives, the dropped one asked for again gives the same values; a file alone
over the limit is kept; 16 requests at once for one file make one downmix; 12 requests at once over
three files with room for one all get the right values and finish.


## Tests that failed on a busy machine: the causes, removed (2026-11-30)

Each was made to fail first, then fixed where it went wrong; all were faults in the tests, none
in the app. Load: a busy-loop on every core (or bursts of it), with the test run many times.
Each fixed test was also run once with the behaviour it guards broken on purpose, and failed.

- **`test_a_file_canceled_mid_track_while_the_batch_is_pausing_reads_canceled_at_once`.** Its
  fixed waits (20 s, then 10 s) also timed two things that are not what it checks: the first
  speech run in a process loads the word-timing library (seconds when cold), and a pause between
  files parks only once the next file's audio is extracted, an ffmpeg process that took 14 s on a
  loaded machine. The rig now loads the library before a test starts, and the test's run copies
  audio extracted up front (fixture `audio_extracted_up_front` in `backend/conftest.py`). Before:
  50 of 50 cold runs and 33 of 50 warm runs failed under full load; after, with the same
  change written inside the test (before it moved into the shared fixture): 0 of 50 cold and
  0 of 50 warm. Not re-run 50 times on the final code with the shared fixture; that code passed
  its break check and a single run.
- **`test_per_file_extract_seconds_is_real_ffmpeg_even_when_prefetched`.** It required the second
  file's extraction time to be at least 30 % of the first's. Both are real, but a burst of load
  during the first ~40 ms extraction alone made it 3 to 12 times longer. The test now times each
  extraction itself and checks the second file reports at least its own extraction (the old
  idle-wait figure is always less). Before: 10 of 200 failed under bursty load; after: 0 of 200.
- **`test_pipeline_cleans_temp_dirs`.** It compared the shared system temp folder before and after
  the run, so another run's folder in flight looked left behind. It now records the folders this
  run makes and checks they are gone. Before: 5 of 100 failed with two runs side by side; after:
  0 of 400 side by side, and 0 of 200 side by side under bursty load.
- **Ctrl+C tests in `test_cli_ctrl_c.py`** (`test_transcribe_wait_…`, `test_transcribe_out_…`,
  `test_run_batch_wait_…`). Their 5 s wait for the run to end after the test let it go also timed
  the run's ffmpeg extraction. They use `audio_extracted_up_front` too. Before, under full load:
  28 of 35 failed (each file run five times); after: 0 of 350 (50 or more of each), and both whole files five times, 150 of 150.
- **`test_stalled_connection_is_restarted_and_resumed`.** It set the stall window to 2 s for the
  whole download, and the window counts from each fetch process's start: on a loaded machine the
  process took longer than that to start, so every attempt looked stalled and the download gave up
  after four. The short window now applies only while the test server hangs; the test also resets
  the server's "hangs once" flag, so it hangs again when run a second time. Before: 5 of 5 failed
  under full load; after: 0 of 50.

**Partial / outstanding.** Other tests in `test_pause_gpu_turn.py` and `test_actions.py` wait a
fixed time on runs that still extract with ffmpeg; they did not fail here, but a busy enough
machine can slow them the same way. The batch Ctrl+C test would not notice if Ctrl+C canceled the
batch (a cancel lands a moment after its check). Not changed: neither was on the list.


## Files and runs across a server restart (2026-12-01)

The server keeps the files it was given in memory only, so a restart forgot them: a page that still
held a file refused every run with "unknown file_id <letters>" until the file was removed and added
again, a lost run said "(unknown job)", and a stopped server was described as a slow first model
load.

**What changed.**
- **Each registered file now says its full path** (`path` beside `folder` in what `/api/add-path`,
  `/api/browse` and `/api/add-folder` return). The page had the folder and the name, not the path as
  such, and a Label Track joined recording has none of its own.
- **The server's refusal for a forgotten file is one plain sentence** ("the server no longer has this
  file open, probably because it restarted; add the file again") and names the file id in an
  `X-Unknown-File` header, on every request that takes a file id (run, Batch, audition, clip,
  waveform values, track audio, speech detection, Label Track run and join).
- **The page registers such a file again by its path and sends the request once more**, keeping
  everything chosen for it: Transcribe & Merge's run, track audition and its result's waveform and
  line play; the files of Batch projects; Label Track's file or joined files (joined again, the same
  timeline, so regions and labels stay), its detection, run, stacked tracks, waveform audio and its
  result; Edit Transcript's attached audio. A file that is gone reads "Couldn't start the run:
  <name> is no longer at <path>." (the same reason on the other tabs).
- **A lost run's line leaves the server's words out**: "The server no longer knows this run, probably
  because it restarted. Press … to run it again." (Transcribe & Merge, Batch, Label Track, the
  Benchmark, and a Pause, Resume or Cancel the server refuses with a 404).
- **A stopped server is not called a slow one.** In the browser, a request to a server that isn't
  there fails with a refused connection (a TypeError, after about 2 s on Windows), and one to a
  server that is there but slow is given up by the page's own timeout (an AbortError). The run's
  progress line then reads "The server isn't running: start it again. This page keeps waiting for
  it." (red) or keeps the grey "working… waiting for the server" and, after six tries, the
  first-run model load note. The page keeps asking either way.
- **Transcribe & Merge's red run line goes once the file list changes** (a file added or removed).
- DESIGN.md's error-sentence endings say the above. Page tags `app.js?v=82`, `labeltrack.js?v=26`.

**CLI and MCP.** No command takes a file id: `transcribe`, `run-batch` and the rest register their
paths themselves each time, and `add-files` output is built from its own fields (no `path` added),
so no output, parameter or behaviour changed. Only a server restart in the moment between a
command registering its files and starting the run could send a forgotten id; the refusal is then
"404: the server no longer has this file open, probably because it restarted; add the file again".
The `unknown job` and `unknown batch` texts the CLI shows are unchanged.

**Checked.** `test_restart_files.py`: each registered file's path (also under a scanned folder);
after a restart every request above refuses the old id with the sentence and the header, and never
says "file_id" or the id; the file registered again by its path works for all of them; a file that
is gone is refused by name; a lost run is still a 404 with the old text. Headless, muted Edge
against an own server on port 8772 with short generated two-track recordings, stopping and starting
only that server: on Transcribe & Merge a run going, the server stopped (the line said the server
isn't running, at 4, 14 and 26 s, never the model load note), started again (the lost-run line
without "(unknown job)"), Transcribe & Merge pressed (the run started and finished with the speaker
names and the "Picks up bleed from" choice kept); after another restart a result line's play
button, the waveform zoom and a track audition all played with no error; a file deleted while the
server was down gave the "no longer at" sentence, and the red line went when the file was removed
and another added. A request held without an answer gave the slow wording; a stopped server the
"isn't running" wording, after 2.0 s. Label Track with two joined files: Detect again after a
restart, then Transcribe labeled regions after another (done, labels kept), then a result line's
play after a third. Batch: a project's two files, a renamed speaker and an unticked track, the
server restarted, Run batch started with new ids and the choices kept.

**Not checked.** Edit Transcript's attached audio after a restart (it goes through the same waveform
and line play as Transcribe & Merge's result, checked there); a Batch project's "Open in editor"
waveform after a restart; a recording replaced by a different one at the same path (the page keeps
its track choices, and the server refuses a track that no longer exists); a second restart while a
file is being registered again; other browsers.


## Seven small faults from a hands-on test (2026-12-01)

- **Export's "Choose folder…" threw a script error and opened no picker** (Transcribe & Merge and
  Edit Transcript). `app.js` declared `pickFolder` twice, and Batch's "add a folder to this project"
  replaced the Export panel's picker. Batch's is now `addFolder`. A scan of both page scripts with a
  JavaScript parser (every scope, and repeated object keys) found no other name declared twice;
  `$` and `el` exist in both files on purpose (the Label Track module has its own).
- **Export summary:** line counts have the thousands separator ("1,193"): Lines, Lines marked
  edited, Line times, and the no-timing warning.
- **Transcribe & Merge's progress line** read "English 100% · 100%". It now reads "English 100%
  sure · 100% transcribed", and ends "Done in 8s · 2 tracks · English 100% sure". Page only; the
  server's messages are unchanged. A language chosen by hand gets no certainty from the server, so
  none is shown. Label Track and Batch still read "English 97%".
- **Batch's output folder showed forward slashes.** The folder picker now returns the system's own
  form; "none chosen" is still empty. It serves Choose folder (Batch and Export) and Add folder
  (whose file paths were already normalised).
- **Batch merge settings:** "Bleed similarity" and "Bleed loudness ratio" read as one. That row's
  fields are now 22 px apart instead of 12.
- **"Max lines" hint:** now "Most lines per subtitle", narrow enough to fit under the 120 px box
  (the old one was a few pixels wider than the box). The cut-off was not reproduced here.
- **Pause stayed pressable while "Canceling…"** on Transcribe & Merge. It is now off until the run
  ends, or the cancel is refused. Label Track's Pause behaves as before and has the same fault.

Checked: `node --check` on both page scripts; 606 tests pass (two new, GPU-free, for the picker's
path form). In Edge, headless and muted, own server on its own port with both native pickers stubbed,
and picker and run requests answered in the browser with made-up data: Choose folder fills the Folder
box on both editors with no error (the previous script fails the same step); the running, canceled
and done lines; Cancel refused and accepted, including while paused; the summary counts; Batch's Add
folder and Choose folder. Both settings rows and the Export panel at 1440, 1100 and 700 px, and a
sweep from 480 to 1700 px at 100, 125 and 150 % scaling found no cut-off or covered caption or help
line. Not checked: a real transcription, and the real Windows folder window.


## A file that isn't a recording, a Batch file being canceled, a line added after the last (2026-12-01)

**A file with no audio is refused where it is added.** Before, a text file renamed `.mp4` was added
with no warning (its row read "0s" with no tracks), and a Batch run then failed it with a raw ffmpeg
command line as the reason. Now each picker (Batch "Files…", Transcribe & Merge, Label Track, Edit
Transcript's "Attach audio…") refuses it beside the button that was pressed: "Couldn't add the
file: no audio was found in fake.mp4." (with several: "Couldn't add 2 files: … in a.mp4, b.mp4.");
the files with audio in the same pick are added. Transcribe & Merge used to add such a file with an
in-row warning; it now refuses it like the others, and that warning is gone. `/api/browse` no longer
skips a file ffprobe can't read: it hands it back with no tracks (and doesn't keep it), so the page
can say so; `/api/add-path` answers such a file the same way (and keeps it registered, as before).
The CLI's `add-files` and the MCP `add_files` answer it as before, exit code 0 and an entry with an
empty `tracks` list, plus a new field beside it: `"warning": "no audio was found in fake.mp4"`
(another program records an entry with no tracks as "(no audio)" and takes a non-zero exit as a
failure, so that answer must stay). `transcribe` and `run-batch` (CLI and MCP) refuse such a file at
the start: "no audio was found in fake.mp4", exit code 1. A folder scan still skips such files.
**A file that turns out unreadable during a run** (ffmpeg fails extracting it) now reads "couldn't
read any audio from broken.mkv" on its row, in `get-batch` and in `get-progress`; ffmpeg's command
line and its own output go to the server log only.

**A Batch row being canceled says so.** From the X until the file or project has really stopped
(the track in progress stops at its next chunk, or at the end of its word timing), its chip reads
"Canceling…" in the grey of canceled and the X stays greyed. The server reports it: each file and
project in `/api/batch/{id}` has `canceling`, and `get-batch` (CLI and MCP) adds `"canceling": true`
to such an item; a cancel of the whole batch counts for every row not ended yet. A queued file or
project canceled reads "canceled" as soon as the server has the cancel, also while the batch is
paused. Restarting such a file, or retrying such a project, before the queue reaches it runs it once
(the queue's own pass does it; it is not run again afterwards).
**An ended batch counts only what was transcribed.** A row that failed or was canceled now counts as
far as its finished tracks go (as its "canceled · 1 of 2 tracks transcribed" message says), and a
one-transcript-per-file project that ended "done" with failed or canceled files is no longer set to
100 %. So the overall %, the bar and "… / … audio" of an ended batch show the share transcribed: a
batch with one of four equal files done ends at 25 % and "43m 37s / 2h 54m 26s audio". The bar is
left at that share rather than filled.

**A line added after the last one stops at the end of the recording** when its length is known: on
the page, the audio attached (Edit Transcript, a Batch result opened in the editor, a one-file
transcript just made on Transcribe & Merge), or else the length of the files the transcript was made
from (its `sources`, which a WhisperMerger `.json` also carries). 2 seconds as before where there is
room; shorter where the recording ends sooner. With less than 0.25 seconds before the end, "When
there's no room" applies: Refuse says "No room for a new line here: this line ends less than 0.25
seconds before the end of the recording. …"; Make room shortens the line before so the new line gets
1 second up to the end (the recording's end gives nothing). `edit-lines --add-after` and MCP
`add_after` do the same for a job's or batch's transcript and a WhisperMerger `.json` (from its
`sources`); an `.srt`, `.txt` or `.csv` has no length and behaves as before. Page tags: `app.js?v=83`,
`labeltrack.js?v=27`.

**Checked.** 619 tests pass at the first merge, 629 after the second (`main` had 612). New:
`test_no_audio.py` (add-path and browse answers; `add-files` on a no-audio file exits 0 with
`tracks == []` and the warning, pinned for the program that depends on it; a recording gets no
warning; `transcribe` and `run_batch` refusals from the actions, CLI and MCP; the
page's sentence in Node, the run-time sentence on a batch row, in `get-batch` and `get-progress`,
and ffmpeg's text in the log), `test_batch_canceling.py` (a running file and project read
canceling until they stop, and in `get-batch`; a queued file canceled while paused reads canceled at
once and never runs; a queued project canceled then retried runs once; an ended batch's %),
`test_add_line_recording_end.py` (the page's code in Node and `edit_lines` give the same lines; the
refusals; attached audio wins over sources; a job's transcript). **Live, in headless, muted Edge**
against a test server on its own port, the file pickers answered inside the browser: the fake file
refused on the Batch tab beside "Add files / folder" with the recording beside it added (the page
then got the 422 from `/api/add-path`, which now answers with no tracks: the page's `withAudio`
refusal is the same either way and was not run in the browser again); a real
Batch run (four generated two-track recordings of about 22 minutes, one turned into text after it
was added, no word timing): the running file read "Canceling…" for the 12.9 s it took to stop, then
"Canceled"; once paused with the GPU released, the queued last file read "Canceled" at once; the
broken file read "couldn't read any audio from broken.mkv"; the ended summary read 25 % and
"43m 37s / 2h 54m 26s audio". The CLI against that server: `add-files` on the fake file (the first
version's refusal; the new answer is checked by the tests only), `get-batch`
with `canceling` mid-cancel, and `edit-lines --add-after` on the last line of a finished file (it
ended at the recording's 1308.273 s). Edit Transcript with that recording attached: a line after a
last line that ends past the end refused under Refuse, and 21:47.27 to 21:48.27 under Make room.

**Not checked:** a transcript just made on Transcribe & Merge and a Batch result opened in the
editor (the same `recordingEnd`, checked in Node); Label Track's and Transcribe & Merge's refusal in
the browser (the same `withAudio` as Batch); other browsers.


## Percentages named on Label Track and Batch; Pause off during a cancel (2026-12-01)

Page only; the server's messages, the CLI and MCP are unchanged. Both fixes bring the two tabs in
line with Transcribe & Merge.

- **Auto-detect's certainty reads "English 97% sure"** on Label Track (running line, Done line) and
  Batch (a project's running and done lines, file rows and their hover text). A Batch project merged
  into one transcript also shows the share of the track done, which now reads "45% transcribed". A
  language chosen by hand shows no certainty. The row's own leading percentage ("45% · track 1/2 ·
  …", how far that row is) stays as it was. `labelPercents` changes only the places where the server
  puts the certainty, so a percent in a speaker's or file's name, a download's progress and the
  download question are left alone.
- **Pause is off from the press of Cancel (Label Track) or "Cancel batch"** until the run has ended
  or the cancel is refused, also while paused ("Resume") and when a Pause pressed just before is
  refused meanwhile. A Batch file or project canceled with its own X leaves Pause on, as before.
- Page tags `app.js?v=84`, `labeltrack.js?v=28`.

**Checked.** `node --check` on both page scripts; 629 tests pass. The page's helpers run in Node over messages the
server's own Batch, merge and Label Track code built (stub in place of transcription; Auto-detect,
with and without word timing, and a chosen language; speaker and file names holding a percent).
Headless, muted Edge against an own server on port 8774, with the file picker, audio, speech
detection, runs and batch answers made up in the browser and any other request blocked (none was
made): 30 checks on the wording and the buttons pass, with no script error; with the previous two
page scripts 18 of them fail. Batch's rows were also measured at 700 px: no line was cut off.

**Not checked:** a real transcription, other browsers, and long file names beside the longer wording
in a narrow window.

**Three more page jobs, same day.**

- **A reload opens the tab that was open last** (any of the five), kept with the page's other
  remembered settings (`SAVED.tab`, in this browser; Batch, the default, isn't stored). Only the
  tab: files, transcripts and runs are not restored.
- **Batch's summary line shows both audio figures:** "43m 37s / 2h 54m 26s of track audio ·
  recordings 58m 09s" ("recording" for one file). The first counts every ticked track, as before;
  the second counts each file's length once (a file listed twice in a batch counts twice). The batch
  status has one new field per project for it, `duration` (seconds); nothing else the server sends
  changed, and `get-batch` is as before. A status without it leaves the second figure out. The two
  figures don't break across lines. At 700 px the summary takes two lines, "elapsed" last (before,
  it took one while running).
- **Export's summary row is "Lines edited, added or retimed"** (was "Lines marked edited"): changed
  text (also on lines without words: added or imported ones), a Start or End typed, an added line,
  and both lines "Make room" moved, each line once; hidden speakers' lines are left out, as before.
  A change of speaker alone isn't counted. Escape on a line's text takes the line back, count too.
  The page keeps this for as long as the transcript is loaded and adds nothing to the line, so what
  Export writes is unchanged; after saving and reopening, only lines marked *edited* count, and the
  same for lines changed by the CLI's or MCP's `edit_lines`.

**Checked.** `node --check` on both page scripts; 630 tests pass (one new,
`test_batch_duration.py`). Headless, muted Edge, own server on port 8774, 54 checks: a reload on
each tab, then that tab used (New project, adding a file, a waveform with its regions, a transcript
loaded, the model list); the summary line for one recording with two tracks and for two recordings,
running and paused, at 1440 and 700 px; the Export count after each kind of change; and the
transcript Export sends has no new key or mark. The 30 checks above pass again.

**Not checked:** a real batch run's new figure, other browsers, and the count in the browser on
Transcribe & Merge's and Label Track's result editors (the same editor as Edit Transcript's).


## Cancel stops a file's audio extraction at once (2026-12-01)

Canceling a file while its audio was still being extracted waited for ffmpeg to finish reading the
whole recording (about 70 s on a 15 GB file in a hands-on test). Now the extraction stops at once.

- **What changed.** ffmpeg runs as a process the server can end (`_ffmpeg` in `extract.py`): every
  0.1 s it asks the run whether a cancel was asked, and if so it ends ffmpeg, deletes the tracks it
  had half written and raises `ExtractionStopped`; the run then ends canceled at its next
  checkpoint, as it does for any cancel. This covers a single run on Transcribe & Merge, a Batch
  file's or project's own X and "Cancel batch", and also the next file's audio extracted ahead of
  time while another file transcribes: its own cancel, its project's or the batch's stops it, and
  the file on the GPU carries on. The check never waits for a pause, so a pause still waits for the
  extraction to finish, as before. When a run ends early for any reason, an extraction still
  running for it is stopped before its temp folder is deleted, so no ffmpeg outlives the run.
- **Partial audio.** It is deleted at once (checked: the file is gone right after ffmpeg ends; no
  lock is left). Nothing of it is transcribed or cached. Tracks transcribed before the cancel stay
  cached, and "canceled · N of M tracks transcribed, kept for a retry" still counts only those.
- **Label Track and the Benchmark** don't meet this: Label Track extracts a track while its page
  asks for the waveform, before any run exists to cancel, and the Benchmark extracts nothing.
- **Shutdown.** Before, an ffmpeg running when the server was told to shut down ran on after it to
  the end of the file and left its extracted tracks in the system temp folder (the next start only
  clears the app's own upload folder). Now Shutdown ends every running extraction and deletes what
  it wrote, then exits; only the run's empty temp folders are left.
- **CLI and MCP.** `cancel` goes through the same routes, so it gains this with no change of its own.
  No call or field changed; only the descriptions of `cancel` and `get_batch` say it.

**Timings**, own server, a generated 3-hour 4-track recording (4.2 GB; extraction about 13 s),
cancel about 2 s into the extraction, seconds from the cancel to the canceled state:

| Cancel | Before | After |
| --- | --- | --- |
| Single run (route) | 10.6 | 0.07 |
| Single run (CLI `cancel`, includes starting the CLI) | 10.7 | 0.36 |
| A Batch file's own cancel | 10.4 | 0.08 |
| Cancel batch | 11.0 | 0.11 |
| A later file's ahead-of-time extraction, its own cancel (ffmpeg gone) | not measured | 0.43 |

After each, the process list showed no ffmpeg of the run and its temp folder was empty. In the last
row the file transcribing at the time (a short tone, on the graphics card) finished "done".

**Checked.** 640 tests pass (10 new, `test_cancel_extraction.py`): a stop ends the extraction and
deletes its files; Shutdown's stop and the shutdown route; a run canceled during extraction (through
the CLI / MCP `cancel`) ends "canceled", with its temp folder gone and nothing transcribed; a cancel
while the next file is extracted ahead stops that extraction before the transcribing track is let
go, and says "1 of 4 tracks transcribed"; a pause during extraction lets it finish, then parks; a
later Batch file's own cancel stops its extraction while the file in progress carries on; a file's
and a batch's cancel during extraction; and a joined project's cancel, after which the queue goes on.
The slow extraction in these tests is a stand-in process the test releases or ends, never a fixed
wait.

**Not checked:** a real recording with video, a cancel at the very moment an extraction finishes on
its own, and a server stopped another way than Shutdown (closing its window, Ctrl+C): this change
doesn't end an ffmpeg running then.


## Seven small faults from a second hands-on test (2026-12-01)

Each was reproduced first, in the browser or in the readers, then fixed. Page tags `app.js?v=85`,
`styles.css?v=46`.

- **The editor's waveform comes back after a failed first load.** Before, one failed request for
  the whole-file overview (a server restarting at that moment) left "waveform unavailable" for good:
  nothing asked again, and without a length zooming had nothing to load. Now the page asks again by
  itself while the overview is missing (every 1.5 s for a server that isn't there or is slow, less and
  less often for one that refuses, up to every 30 s), and at once when the waveform is zoomed (the
  zoom or amp slider), scrolled, or the mouse wheel is turned over it. Meanwhile the line beside
  "Waveform" says why, in the page's existing words: "The server isn't running: start it again. This
  page keeps waiting for it." (red), "working… waiting for the server" (grey), or "Couldn't draw the
  waveform: <reason>." (red) when the server answers with a refusal. Once it loads, the line says "click to play ·
  zoom for precision" again and everything works as after a first load. A line's play error still
  replaces the line for a moment, and the reason comes back after it. Only the waveform on the
  page asks: one the editor has drawn over, or a transcript that was closed, stops asking.
- **A line with no text survives an SRT or TXT.** It is written "Name: " (trailing space) and read
  back as just "Name:", which the readers took for the speaker "Speaker" saying "Name:". Now "Name:"
  with nothing after it reads as that speaker with empty text, but only where another line of the
  same file has that name (a subtitle whose whole text is "Listen:" stays text). The page
  (`parseSrt`, `parseTxt`) and the server's readers (`_parse_srt`, `_parse_txt` in `actions.py`,
  which the CLI and MCP read transcript files through) do the same. A name that only ever stands
  alone in a file ("Guest:" on two empty lines and no line with text) isn't known as a speaker and
  stays text; the default "Speaker" is known only if some line is written with it. TXT written with
  no speakers and no timestamps has no way to show an empty line (it is a blank line, skipped as always).
  CSV and JSON already carried an empty line through unchanged (checked, tests added).
- **The Shutdown box names a download as the Models tab does** ("German word timing", "Whisper
  large-v3"), not "align:de" / "whisper:large-v3". The names come from the model list the page already
  has; before it has loaded (the first call takes about 10 s) the name is left out and the box reads
  "1 download (12% of 378 MB)". The server's `status` answer, the CLI's and MCP's, is unchanged.
- **A download's Cancel stays put on the Models tab.** In the word-timing grid the text beside it
  decides its width: the button now sits at the row's right edge and the text wraps in what is left,
  the line held by its top, so a longer text (a retry reason) neither moves it sideways nor down, nor
  past the row. In the speech table the text now has a width of its own (240 px; 160 px under 800 px),
  where a long retry reason before widened the table past the page at 700 and 1100 px.
- **Batch file rows at 700 px keep their whole message.** It wraps (up to 45% of the row, to the
  right) instead of ending in "…", and the buttons ("Open in editor", "Restart") keep their width.
- **A Batch row that reads "Canceling…" has its X off** for as long as the server says `canceling`
  (a cancel of its project or of the whole batch included). The page changed it only when the row
  was first drawn, so a cancel that came later left the X pressable. A press just made still keeps it off
  until the server says something different.
- **A running Batch row's own progress is named:** "45% done · track 1/2 · Speaker 1 · English 97%
  sure" (file rows and project rows), so it reads apart from "45% transcribed" at the end of a joined
  project's line. The bar shows the same figure; the word is the smallest change that keeps the number.

**CLI and MCP.** No command, option, answer or exit code changed, except one that follows from the
second item: `get-transcript` (CLI) and `get_transcript` (MCP) of a transcript FILE (.srt or .txt)
with an empty line now give that line's speaker and `"text": ""`; before, `"speaker": "Speaker"` and
`"text": "Host:"`. The line count, numbers and times are the same, and `speakers` lists the name in
place of "Speaker". `edit-lines` and `export` on such a file read it the same way, so the empty line
is written back as an empty line. A job's or batch's transcript, a .json and a .csv are as before.

**Checked.** `node --check` on both page scripts; 649 tests pass after merging main (640 there; the new
`test_empty_line_in_files.py` has 9 tests: each format's round trip of an empty line, the rule for a
name alone, the numbered view, and the page's readers run in Node against the server's on 9 files).
Headless, muted Edge against an own server on port 8775 (own upload, model and settings folders,
offline; every API call allow-listed, so no picker, run, download or shutdown could be reached;
generated two-track recording, nothing played), the old and the new page side by side: the waveform's
first request failed once (before: "waveform unavailable", one request, nothing after; now: the red
"isn't running" line, then the waveform by itself 1.5 s later); every request failing until the zoom
slider was moved, and again until the mouse wheel was turned (the waveform appeared at once, in the
same second); the server answering a refusal (the "Couldn't draw the waveform" sentence, retried at
2 s and 4 s, and only by the waveform on the page after four redraws of the editor; the sentence
also at 700 px); the server really stopped when the waveform was first asked for, then started
again (the red line at 4 s; the waveform by itself within 12 s of the server being back, then a
zoom to the end worked). The Shutdown box over a lone word-timing download, a speech download, a CAMÕES download,
two downloads and no model list. Models: a download's Cancel measured at nine text lengths from
"queued" to a 145-character retry reason, in the grid and the table, at 1440, 1100 and 700 px,
with a refused Cancel and a neighbour with long text in the same grid row: the same position every
time (before it moved 416 px sideways in the grid and fell off the page in the table). Batch with
answers made up in the browser at 1440, 1100 and 700 px: no message cut off in any file row (before,
three were cut at 700 px and one at 1100), the X off and on again as `canceling` came and went for a project, a
file, and the whole batch, a press leaving it off, and the running wordings (extracting audio,
paused, waiting for another run, a question). An empty line through the page's own export and
reading, in SRT, TXT (with and without timestamps), CSV and JSON.

**Not checked:** a real transcription or batch (none was started), a real server restart in the
middle of a real run, Label Track's stacked rows (their peaks have the same "ask once" and were not
changed), other browsers, and a download text longer than the 240 px column holds, beyond the
145-character case.


## Nothing left behind when the server stops another way than Shutdown (2026-12-02)

A server ended hard (a crash, Task Manager's End task, `taskkill /F`) or by Ctrl+C left two things
behind: an ffmpeg that ran on to the end of the file it was extracting, and that file's extracted
audio in the system temp folder (one machine had 29 such folders). Now ffmpeg ends with the server,
however the server ends, and a starting server removes the folders no running server owns.

- **ffmpeg ends with the server.** Each extraction's ffmpeg is put in a Windows job object, made
  the first time it is needed and set to end everything in it when it closes (`tie` in
  `leftovers.py`, called by `_ffmpeg` in `extract.py`). Only the server holds that job, and Windows
  closes it when the server process ends, for whatever reason, so nothing has to run at the end.
  The server itself is not put in it: it still outlives the CLI or MCP client that started it, as
  before. A server that already sits in a job of its own (a terminal, an IDE or a test runner may
  put it in one) works the same: Windows nests the jobs. If the job can't be made or ffmpeg can't
  be put in it, the server log says so once and the extraction runs as before.
- **Ctrl+C or Ctrl+Break** in the server's console now ends a running extraction and lets the
  server exit at once (`close` in `extract.py`, from the server's stop step in `main.py`). Before,
  the server waited until ffmpeg had read the whole file, and an extraction asked for in that
  moment started anyway.
- **Other helper programs.** The audio load before transcribing (WhisperX's own ffmpeg) writes to
  the server and ends by itself when the server is gone; the short clips, the track list (ffprobe)
  and the Benchmark's speech (PowerShell) take a few seconds at most and end by themselves; a model
  download already stops when the server goes away (`fetch.py`). None of them was tied. The file
  and folder pickers and Open folder are not tied either: they belong to the user, not to a run.
- **Left-over temp folders.** The app's folders in the system temp folder (`wm_pipe_`,
  `wm_perfile_`, `wm_bench_`, `wm_diar_`) now name their owner: its process id and the moment that
  process started. A process id alone is no proof, since Windows reuses ids, but not one together
  with its start time. When the server starts, a side thread (the start doesn't wait for it)
  removes each such folder whose owner no longer runs, whatever its age; a folder of a server or
  test that still runs is never touched, and neither is one whose owner can't be asked. A folder
  from before this change names no owner: it is removed only once nothing in it has changed for 72
  hours (`UNOWNED_HOURS`). A folder with a file still open is left; the server log names what was
  removed (count, size, names) and what couldn't be. The app's upload folder is cleared at start as
  before.
- **Tests** now use a temp folder of their own (`wm_test_temp` in the system temp folder, set in
  `conftest.py`), so a test run never removes another server's folders.
- **CLI and MCP.** No call, answer or exit code changed: Shutdown, `cancel` and `pause` behave as
  before (Pause still lets an extraction finish; Cancel still ends it at once).

**Live check**, own server on port 8772 started through the CLI (which exited, the server stayed),
with its own temp, model and upload folders, no GPU visible and downloads off; a generated silent
1.5-hour 4-track recording (2.1 GB, extraction about 6 s); `transcribe`, then `taskkill /F` on the
server 2 s into the extraction:

| | Before | After |
| --- | --- | --- |
| ffmpeg after the server was killed | ran on 4.35 s, to the end of the file | gone 0.19 s after the kill |
| Left in the temp folder | 4 complete tracks, 692 MB | 4 partial tracks, 256 MB |
| At the next start | left there | removed before the server answered (start 2.89 s, as before) |

The server log said `[startup] removed 1 temp folder(s) left by servers no longer running (0.26 GB)`
with its name. Removing 29 left-over folders took 0.13 s, and reading a system temp folder of 8,311
entries 0.38 s, both on the side thread.

**Checked.** 665 tests pass (16 new, `test_left_over.py`; 7 of them fail with the fixes switched
off): a folder whose owner ended is removed, one of a running process is kept even when 10 days
old, a reused process id doesn't keep a folder, a folder naming no owner goes only after a day
unchanged, other folders are never touched, a folder with an open file is left and logged, the
app's start removes left-overs; ffmpeg ends at once when its server is ended hard, on its own and
inside a job of its own; the real server (uvicorn, through the venv's python.exe) ended hard, and
its launcher ended hard; Ctrl+C in the server's own console ends ffmpeg, deletes what it wrote and
the server exits; the real server's start removes only the folders that are nobody's; once the
server is ending no extraction starts.

**Not checked:** a real crash (only a hard kill stands in for one), closing a visible console
window by its X (it ends the server, so the job ends ffmpeg, but it wasn't tried), a server run by
an older copy of the app with a run paused for more than 72 hours (its folder names no owner and
would be removed), and Windows 7 or older, where jobs can't be nested (a server already in a job
would then log once that it couldn't tie ffmpeg, and ffmpeg would run on as before).


## Models page layout, Label Track's start area, Benchmark sorting (2026-12-02)

Points 1, 2, 3, 5 and 6 of issue #42. Page tags `app.js?v=86`, `styles.css?v=47`.

- **Model buttons have one width.** Every action button in both model lists ("Use", "Download",
  "Resume", "Remove", "Cancel") is 72 px wide and never squeezed. Each row's actions now sit in fixed
  places (`slots()` in `app.js`): the status word ("In use", "Downloaded", "canceled") in a 68 px
  place, then two button places, an empty one keeping its width. So Use and Resume form one column,
  and Download, Remove and Cancel the one at the right edge. "Benchmark downloaded models", its
  Cancel and "Download all" keep their own widths (they look right beside the others).
- **Word-timing sizes form a column.** The status word and buttons take a fixed-width area at the
  row's right, so the size is right-aligned at the same place in every row of a grid column, a
  downloading row's included. A refused action's sentence goes on a line under the row. To keep
  every language name whole beside the wider area, a grid column is now at least 400 px wide (was
  320): three columns at full width, two at 1100 px (was three), one at 700 px; the gaps inside a row
  are 6 px (were 10). In the speech table the "used for Portuguese (Portugal)" note wraps (up to
  150 px) so it doesn't take the names' room on a narrow window; under 800 px a download's text there
  is 145 px wide (was 160), which keeps the names as roomy as before with the wider Cancel.
- **Label Track's empty start area** is as wide as on the other tabs (capped at 1400 px). The tab
  goes full width only while its waveform area (`#label-work`) is shown, i.e. once a file is loaded.
- **The Models sub-tabs are the panel's top row.** One panel now holds the two tabs, in place of the
  "SPEECH MODELS" / "WORD-TIMING MODELS" heading, with their counts; the open one is underlined in the
  accent and a hairline runs under the row (the exception is written into `DESIGN.md`, Navigation).
  The panel starts at the same height as the first panel on Batch (93 px from the top; 138 px at
  700 px, where the header takes two lines), and switching tabs moves neither the panel nor the tab
  row. Switching still only changes what is shown, so a running download keeps its live progress.
  The "Loading models…" line moved inside the panel, under the tabs, so it doesn't push the panel down.
  The tabs are buttons, as before (the page uses no tab roles elsewhere, so none were added).
- **Benchmark results can be sorted.** The headings Model, Load, Transcribe, Speed and Match are
  buttons: a click sorts each test's rows by that column, a second click reverses it, and the heading
  in use shows an arrow (↓ highest first, ↑ lowest first). A first click on Speed or Match puts the
  highest first; on Model (A to Z), Load or Transcribe, the lowest. Equal values fall back to the
  default order: the best Match first, and among equal Matches the fastest (highest Speed), which is
  also how the table opens. "What it heard" doesn't sort. The choice holds until the page is reloaded.

- **Follow-up: green names, no "Downloaded" word.** In both lists a downloaded model's name is green
  (`--ok`) and the word "Downloaded" is gone; a model that isn't downloaded, or only partly ("Resume"),
  keeps the normal colour. In the word-timing list only the language name turns green; its code
  ("en") stays muted, like the speech list's accuracy and speed after the name. The name's hover text
  says "Downloaded" (speech) or "Word timing for German · downloaded", and a hidden "(downloaded)"
  is read out by screen readers; the tabs keep their "N of M downloaded" counts. "In use" stays as
  words, in the place where Use would be (it stands for that button), and "canceled" is a note:
  beside the buttons in the speech table, between the name and the size in the word-timing grid. So
  a row's fixed area is now just the two button places (in the word-timing grid 156 px with its gaps, was 230 px). The
  word-timing grid's columns are at least 410 px (was 400): a canceled "Norwegian Nynorsk" row needs
  that to stay whole. Column counts are unchanged: three at full width, two at 1100 px, one at 700 px.
  Three columns at 1100 px don't fit: each would be 327 px, leaving the name 118 px of the 140 px it
  needs (65 px with "canceled"). `DESIGN.md` (Status Green) records the green name.
  Page tags `app.js?v=87`, `styles.css?v=48`. Checked the same way as above (screenshots of both
  lists at 1920, 1100 and 700 px with the same staged states; buttons and sizes each at one position;
  a download's Cancel at one position across six text lengths and a refusal at 1440, 1100 and 700 px;
  the page never wider than the window), and the worst case, a canceled "Norwegian Nynorsk", at every
  window width from 640 to 1920 px in 20 px steps: the name never cut off.

**CLI and MCP.** `get-benchmark` (CLI), `get_benchmark` (MCP) and `run-benchmark --wait` /
`run_benchmark(wait=True)` now return the results in that default order: tests in the order they
were run, within each the best match first, then the fastest. The rows and their fields are
unchanged; only their order is. The server sorts a copy (`best_first` in
`backend/app/routes/api.py`), so a run still going, or one canceled or failed part-way, keeps
working and returns what it timed, sorted. The MCP tool's description says so. Nothing else changed.

**Checked.** `node --check` on both page scripts; 667 tests pass after merging main (651 on this branch before; two new: the order through the API,
`get_benchmark` and `get-benchmark --json`; and that the sort leaves the run's own list alone).
Headless, muted Edge against an own server on port 8771 (own upload and model folders, offline, no
GPU), with the model list and the Benchmark's answers made up in the browser and every model action
refused there, so nothing downloaded or ran: at 1920, 1100 and 700 px, both lists with a download
running, a canceled download, a partial one (Resume and Remove), a refused action's sentence, the
"In use" row and the CAMÕES "used for" row. Measured: each kind of button at one position down each
list; one size position per grid column; the panel and tab row at the same height on both sub-tabs
and level with Batch's first panel; no language name cut off; the page never wider than the window.
A download's Cancel measured at six text lengths from "queued" to a 146-character retry reason,
with a refused Cancel, in the grid and the table at 1440, 1100 and 700 px: the same position every
time. Label Track's empty area 1356 px wide at 1920 (was 1876), and the page full width with the
waveform area shown. Benchmark sorting by mouse and by keyboard (Enter on a focused heading; the
focus stays on it after the table is redrawn), both directions, both test groups.

**Not checked:** a real download or Benchmark run (none was started), Label Track with a real file
loaded (the waveform area was shown by hand in the browser), and other browsers. Before and after
screenshots are kept outside the repository.


## Batch rows: the percentage beside the name; the waveform's messages in its box (2026-12-02)

- **A running Batch row's own progress is in its heading**, beside the name and the chip: "Project 3
  RUNNING 20%", "ep04.mkv RUNNING 45%", in the name's weight. It is the figure the row's bar shows,
  and it is shown while the row runs or is paused.
- **The line under it says what is happening now:** "Track 1 of 2 · Speaker 1 · 45% transcribed ·
  English 97% sure" (the track, the speaker, the share of that track transcribed, the language).
  The share is shown only on a project joined into one transcript, where the server sends it; a
  file row has no such figure and leaves it out. A project row still starts with the name of the
  file it is on ("ep04.mkv · Track 1 of 2 · …"). "waiting for another run to finish" comes after
  the language. A line with no track in it (extracting audio, paused, a question, a download) reads
  as before, without "N% done". The page rewrites the server's line (`batchNow` in `app.js`).
- **A file row's small "track 1/2" badge is gone**, so the track is said once, in the line.
- **Unchanged:** queued, done, canceled and failed rows. A row that reads "Canceling…" keeps its
  old line ("45% done · track 1/2 · …") and its X off, and shows no percentage in its heading.
- **The editor's waveform** (Edit Transcript and Transcribe & Merge): "loading waveform…", "The server
  isn't running: start it again. This page keeps waiting for it." and "Couldn't draw the waveform:
  <reason>." are now in the middle of the empty box, in the grey or red they had before. The line beside
  "Waveform" is empty until the waveform is drawn, then reads "click to play · zoom for precision".
  A play error still shows there for a moment. Asking again after a failure, waiting for a
  stopped server, and a later waveform replacing the message work as before.
- **A recording moved, renamed or deleted since it was added:** `/api/peaks` answered a bare 500 and
  the page read "Couldn't draw the waveform: Internal Server Error." It now answers 404 with "the
  recording is no longer where it was", so the page reads "Couldn't draw the waveform: the recording
  is no longer where it was." The page keeps asking, so the waveform appears if the file comes back.
- Label Track's waveforms are unchanged. Its stacked track rows ask for their peaks once and stay
  blank, with no message, when that fails.
- Page tags `app.js?v=88`, `styles.css?v=49`.

**CLI and MCP.** No command, option, answer or exit code changed. The server's `message` texts
(`get-progress`, `get-batch`) are unchanged; only the page shows them differently. `/api/peaks` is
not used by the CLI or MCP.

**Checked.** `node --check` on both page scripts; 668 tests pass (one new in `test_api.py`: the
answer for a moved recording). Headless, muted Edge against an own server on port 8773 (own upload
and model folders, offline, no graphics card; every API call other than adding a file and the
waveform answered or refused in the browser; nothing transcribed, nothing played): 26 checks pass,
with no script error. Batch with answers made up in the browser: a per-file project with done,
running and queued files, a joined project (with Auto-detect, a chosen language, and before the
share is known), waiting for another run, extracting audio, paused, canceling (old line, X off),
and a finished batch ("Done in 1m 10s · English 97% sure"); at 700 px nothing is cut and the page
doesn't scroll sideways. The waveform with a generated 20-second two-track recording: the first
request held back for 6 s ("loading waveform…" in the middle of the box, the header line empty),
then drawn (box empty, hint in the header); one request refused as by a stopped server (the red
sentence in the box, then the waveform by itself); a recording deleted after it was added (the
real server's answer in the box, also at 700 px), then put back (the waveform by itself at the
next try). After-pictures `after_A1` to `after_A5` and `after_B1` to `after_B3`.

**Not checked:** a real transcription or batch (none was started), other browsers, and very long
file or speaker names beside the percentage.


## Benchmark: word error rate, a real recording, your own recording, history (2026-12-02)

Points 7 and 8 of issue #42, as the owner decided them. Page tags `app.js?v=89`, `styles.css?v=50`.

- **The score is word error rate.** The Match column is gone; **Word errors** takes its place: the
  words a model substituted, left out or added, divided by the words said (0% is perfect; above
  100% is possible when a model adds many words), shown with one decimal. Ten invented words after
  the 32-word sentence now score 31.3% (Match gave them 86%). Both texts are tidied the same way
  first (`tidy` in `backend/app/benchmark.py`): capitals and punctuation never count. English goes
  through Whisper's own English normaliser as it ships in the installed `transformers` (4.57), so
  numbers as words or digits ("twenty-five", "25"), contractions ("won't", "will not"), titles
  ("Mr", "mister"), accents, the fillers "um", "uh", "hmm", "mm", and text in brackets or
  parentheses don't count either. Its British/American spelling list is a file that isn't
  installed (it would have to be downloaded), so spelling counts ("colour" and "color" differ). One
  side effect of that normaliser: a run of single number words is joined ("one two three" becomes
  "123", while "1 2 3" stays three words). Other languages: lower-case words, accents kept, so a
  number written another way counts. The edit count is bit-parallel, so 9,000 words take 0.04 s.
  No dependency was added.
- **Default order** everywhere (page, `get-benchmark`, `get_benchmark`): the fewest word errors
  first, then the fastest.
- **The built-in English test is a real recording once it is there.** It goes in
  `backend/app/benchmark_recording/`: `english.txt` (exactly what is said, UTF-8) and the audio as
  `english.wav`, `.flac`, `.mp3`, `.m4a`, `.ogg` or `.opus` (one audio track; the first in that order
  when several are there). Until both are there, or while the text is empty, the Windows voice reads
  the old sentence. The folder ships with a short README; no recording is committed. The European
  Portuguese voice test is unchanged.
- **Your own recording.** "Also test on your own recording" (folded, under the Benchmark button)
  takes a recording from the app's file picker, read in place, a track (when it has several), a
  language (Auto-detect, or the Transcribe & Merge list) and the exact text, with a short note on
  how the text is compared. No length limit; over 10 minutes it says before the run that it will
  take a while. All four are remembered by the server across restarts (`benchmark_recording` in
  `backend/tmp/settings.json`), the text saved as it is typed, so a re-run is one click; Remove (with
  the confirm box) forgets them. Choosing another file starts with an empty text box. A remembered
  recording that has gone is said in red under it, and a run then tests the built-in test only
  and says so. A run tests the built-in test, then the recording, as its own group named after the
  file, with its language and the models left out. English-only models are left out for another
  language, and a one-language model (CAMÕES) runs only for its own language. With Auto-detect,
  the language is detected once per run with the app's own detection (`language_probs` and
  `choose_language`, so "Languages I use" and "When Auto-detect hears Portuguese" apply) by the
  first downloaded model that can tell languages apart, which is then timed first; the table says
  which language and how sure. **Choice made:** when only English-only models are downloaded, the
  recording is taken as English and the table says so. Each transcription now reports every chunk,
  so the bar moves within a model and Cancel stops a long recording part-way.
- **History.** Every run that timed at least one model is written when it ends (done, canceled or
  failed), one JSON file per run in `backend/tmp/benchmark_history/` (beside the settings; not the
  upload folder or the cache, so Clear cache leaves it), with the date and time, the tests (the
  person's recording's file name, path and track), languages, how it ended, how long it took and
  every row. The page's "History" (folded, under the table) lists the newest first: date and time,
  what was tested, how many models, the best model (on the person's recording when there was one).
  Show opens a run's table, sortable as a fresh one; Remove asks first. A history file that is
  damaged or from a newer version is left out of the list and counted in one line; the server reads
  the history only when asked, so such a file can't stop it starting. A run cut off by Shutdown or a
  crash isn't kept (it is written at its end).
- **The chosen sort is remembered** in the page's saved settings (`benchSort` in `wm-settings`),
  only when it isn't the default (Word errors, lowest first).

**CLI and MCP.** `run-benchmark` / `run_benchmark` take `--recording`, `--text` or `--text-file`,
`--language` and `--track` (from 1) for a recording this run only; without them the remembered one
is used. New: `set-benchmark-recording PATH (--text | --text-file) [--language] [--track]`,
`get-benchmark-recording` and `clear-benchmark-recording` (MCP `set_benchmark_recording`,
`get_benchmark_recording`, `clear_benchmark_recording`); `list-benchmarks` / `list_benchmarks`
(`runs`, `unreadable`) and `remove-benchmark ID` / `remove_benchmark` (marked destructive).
`get-benchmark` / `get_benchmark` also reads a kept run by its id after a restart. Its rows have
`wer` in place of `match`; the answer adds `id`, `date`, `elapsed_s`, `error`, `tests` (each test's
text, language, source and, for a recording, file, path, track, detection and models left out)
and `notes`. Server routes: `GET/PUT/DELETE /api/benchmark/recording`, `GET /api/benchmarks`,
`DELETE /api/benchmark/{id}`, and `POST /api/benchmark` takes an optional `recording`. Nothing Ingest
calls changed (`status`, `shutdown`, `release-gpu`, `add-files`, `list-models`, `set-my-languages`,
`set-auto-portuguese`, `transcribe`, `answer`, `get-progress`, `get-transcript`); `status` still names
a running Benchmark in `busy_with` and `release-gpu` still refuses while it runs.

**Checked.** `node --check` on the page scripts; 691 tests pass after merging main (673 on main;
new: `test_benchmark.py` 16, `test_benchmark_actions.py` 5, plus checks in `test_actions.py`).
They cover the word error rate on known pairs (invented, missing and substituted words, numbers as
words and digits, capitals, punctuation, contractions, accents, the fast count against a plain one
on 500 random pairs), the built-in recording there and absent (a generated silent stand-in), an own
recording in English and in Spanish and Portuguese (detected and chosen), only English-only models,
a vanished recording, per-chunk progress, the remembered recording set, kept across a restart,
refused, vanished and removed, the history written (done, canceled, failed; not when nothing was
timed), listed, read after a restart, removed and damaged, and each through the CLI and MCP. Tests
now keep the app's settings in a folder of their own (`conftest.py`), so a test run never reads or
changes the remembered recording or history on this machine. Headless, muted Edge against an own
server on port 8774 (own upload, model, temp and settings folders, GPU hidden, downloads off), the
file picker, the run and the model list staged in the browser, the recording settings and the
history on the real server: 38 checks at 1920, 1100 and 700 px (no sideways scroll at any), from
the empty area through a recording chosen with its track and text, kept after a reload, a run with
two groups in the default order, the sort kept after a reload, the over-10-minutes sentence (and
another file starting with an empty text box), the
history with a damaged file, an old run opened and sorted, an entry removed, a vanished recording
and Remove.

**Not checked:** a real Benchmark run on the GPU (none was started; the GPU was in use for other
tests), so neither the real detection nor real timings on a long recording; the owner's recording
(it doesn't exist yet); the Windows voice; and other browsers.

## Benchmark tab; a paused Batch row; Label Track's stacked rows; a real download (2026-12-02)

Page tags `app.js?v=90`, `styles.css?v=51`, `labeltrack.js?v=29`.

- **The Benchmark has a tab of its own** on the Models page, beside "Speech models" and
  "Word-timing models": its button, "Also test on your own recording", the results table and
  "History" moved there unchanged. The Speech models tab keeps the model list, "When Auto-detect
  hears Portuguese" and "Languages I use". Switching tabs still only changes what is shown, so a
  running Benchmark or download carries on. While a Benchmark runs, its tab reads "Benchmark · 40%"
  (the percentage in muted text, as the other tabs show their counts); it goes back to "Benchmark"
  when the run ends. **Choice made:** the open Models tab is remembered across a reload, like the
  main tab (`modelsTab` in the page's saved settings, stored only when it isn't Speech).
- **A paused Batch row.** Before: once the pause had landed (the GPU released), a running project or
  file row already read "PAUSED 45%" in the grey chip; a file row's line read "Paused", a per-file
  project's line "Ep04.mkv · paused", a joined project's "Paused". But from Pause until the current
  track finished ("Pausing… (finishing the current track)" in the summary), the rows read "RUNNING
  45%" with their track line. Now they read "PAUSING… 45%" in the same grey chip during that time,
  then "PAUSED 45%". The lines are unchanged, and so is what the server sends.
- **Label Track's stacked track rows** say why they are empty, in the middle of the row (11px):
  "loading waveform…", or in red "The server isn't running: start it again. This page keeps
  waiting for it." or "Couldn't draw the waveform: <reason>.". They ask again by themselves with the
  editor's waveform's rules: after 1.5 s for a stopped or slow server; after 2, 4, 8… up to 30 s for
  a refusal. A row stops asking once it has left the page (the stack closed or drawn again, or
  another file loaded). **Not changed:** Label Track's main waveform. It loads the whole track's
  audio through WaveSurfer rather than an overview, and it already registers the file again and
  loads once more after a failure; bringing it to the same rules would mean rebuilding its loading.
- **"Download all" line:** the speed and time left show only from 0.1 MB/s. A real download that
  had just started or stalled read "0.0 MB/s · about 9h 41m 50s left".

**CLI and MCP.** Nothing changed: no command, option, answer or tool. The Benchmark's behaviour and
its `run-benchmark`, `get-benchmark`, `list-benchmarks` (and MCP) are as before.

**Checked.** `node --check` on the page scripts; 692 tests pass. Headless, muted Edge against an own
server on port 8775 (own upload, model, temp and settings folders, GPU hidden), with the Benchmark,
Batch and Label Track's waveform answers staged in the browser; nothing transcribed and no
Benchmark run. The three Models tabs at 1920, 1100 and 700 px: the panel and tab row at the same
height on all three, the page never wider than the window, the Benchmark tab empty, with a staged
run and history, and a staged run followed from the Speech tab ("Benchmark · 40%", then "· 73%")
and back on the Benchmark tab with its bar, status and Cancel; the tab label cleared at the end; a
reload reopened the Benchmark tab, and Speech again once chosen. Batch at 1100 and 700 px:
per-file and joined projects, pausing, paused and running, before and after. Label Track with a
generated three-track recording at 1400 and 700 px: the two stacked rows loading, refused (asked
again after 2, 4 and 8 s), server stopped (every 1.5 s), no request in 5 s once the stack was closed,
then drawn. **A real download** in each list, on the own server, models stored in a folder of its
own (the Hugging Face and torch caches pointed there): "Whisper tiny" (78 MB)
and the English word-timing model (378 MB, the smallest with the other torchaudio ones), each
pictured at 1920, 1100 and 700 px before, downloading, canceled, resuming, done and removed. What
the staged checks claimed held: each kind of button at one position down each list, in every state;
Cancel at the same position while its text went from "connecting…" through "no data for 90 s,
retrying (attempt 2)" to "13% of 78 MB"; in the word-timing grid the sizes at one position per grid
column in every state; a done model's name green, back to normal after Remove; the page never
wider than the window. Both downloads stalled at first ("connecting…", then one retry after 90 s)
and finished by themselves. **Seen in the real thing, left as it is:** in the speech table a
download (bar, text and Cancel) or a canceled row ("canceled", Resume, Remove) widens the actions
column for the whole table, so every row's size moves left while it lasts (at 1920 px by 221 px
while downloading and 63 px while canceled), then back. The sizes stay one column all the while.
This is how the table was built, and the staged states show it too.

**Not checked:** other browsers; a real batch paused part-way (the pause states were staged);
a Label Track recording the server really can't read.

## Models page: a speech download on a line of its own; tabs without counts in a narrow window (2026-12-03)

Page tags `app.js?v=91`, `styles.css?v=52`.

- **Speech list: a download no longer moves the sizes.** Before, a download's bar, text and Cancel
  sat in the row's last cell, which widened that column for the whole table, so every size moved
  left while a download ran (at 1920 px by 203 px), while one read "canceled" (58 px), and further
  while a refused action's red sentence showed (293 px; 425 px during a download). Now, as in the
  word-timing list, a download's bar, text and Cancel go on a line of their own under the model's
  row, and the row keeps its two button places, empty. A red sentence (a refused action, or the reason
  a download failed) goes on a line under the row too, right-aligned, and "canceled" sits beside the
  name at the right of its cell, just left of the size. The size and button columns now take only the
  width they need and the names' column takes the rest. As a result, the sizes sit closer to the
  buttons than before, also with nothing downloading (at 1920 px, 112 to 118 px further right). Cancel on the download's line
  is at the same place as Download and Remove in the other rows. The "used for Portuguese (Portugal)"
  note keeps its look: up to 150 px wide in a wide window; in a window 800 px wide or narrower it may
  narrow further, as before.
- **Models tabs: no counts in a narrow window.** In a window 760 px wide or narrower, the two
  "N of M downloaded" counts are hidden, so each tab label stays on one line. With the widest labels
  ("17 of 17", "40 of 40" and a running Benchmark's "· 99%") the labels start to wrap at 756 px; with
  today's usual counts, at 704 px. The counts stay in each tab's hover text and in the label a screen
  reader reads ("Speech models · 3 of 17 downloaded"). The Benchmark's "· 40%" shows at every width.

**CLI and MCP.** Nothing changed: only the page's layout.

**Checked.** `node --check` on the page scripts; 692 tests pass. Headless, muted Edge against an own
server on port 8777 (own upload, model, cache and temp folders, offline, GPU hidden), with the model
list staged in the browser and every model action answered there, so nothing downloaded. The page
before the change was served in the same browser from the last commit for the before measurements.
States staged in each list at 1920, 1100 and 700 px: nothing downloading, one download with each of
"connecting…", "13% of 78 MB · 1.2 MB/s · about 1m left", "no data for 90 s, retrying (attempt 2)"
and a 152-character retry reason, a download with a refused Cancel, two downloads at once, a canceled
download, a refused Download, a failed download, and the "In use" row; once with CAMÕES downloaded
(its "used for" note shown) and once without. In the speech list, measured left edges, identical in
every state: sizes at 1239 / 679 / 370 px (CAMÕES downloaded) and 1397 / 837 / 437 px (not), at
1920 / 1100 / 700 px; Use, Resume and "In use" at 1461 / 901 / 501 px; Download, Remove and every
Cancel at 1541 / 981 / 581 px. The word-timing list measured the same before and after. No name cut
off, the page never wider than the window. The tabs at 1920, 1100, 900, 800 and 700 px, with and
without a running Benchmark, and at every width from 600 to 1200 px in 4 px steps with the widest
labels: always one line.

**Seen, left as it is:** the lists are rebuilt on every refresh while a download runs (about once a
second), and the keyboard focus on a model button is lost each time. The same happened before this
change; the new line doesn't cause it.

**Not checked:** a real download (none was started), and other browsers. Before and after
screenshots are kept outside the repository.
## The Benchmark and Batch rows in a real run on the GPU (2026-12-03)

What 2026-12-02 checked only with answers staged in the browser, run for real on a 3080 Ti: about
22 minutes of GPU time in all. Page tag `app.js?v=92`.

**How.** An own server on port 8776 with its own upload, temp, settings, cache and history folders,
reading the 17 downloaded speech models where they are, with Hugging Face set to offline; headless,
muted Edge, with every request that downloads, cancels a download of or removes a model blocked in
the browser (one deliberate test request was blocked; no model file changed during the work). Test
audio only: two English texts the Windows voice wrote to files, and from them with ffmpeg a
two-track file, a 20m 37s recording and four 45-minute two-track files (two speakers taking turns).

**Benchmark, checked and working.** A full run (17 models, the built-in English sentence and the
European Portuguese one) takes 43 s. The bar moves, the tab reads "Benchmark · 41%" from the Speech
models tab and goes back to "Benchmark" at the end, "Done in 43s · 17 models timed" appears, the
table is sorted fewest word errors first, then fastest, every run lands in History and Show opens
it ("Run of Dec 3, 2026, 12:41 AM · done in 43s"). Word errors match what the models heard: every
model 0% on the English sentence; on the Portuguese one 0% for both CAMÕES models, 2.9% for the
multilingual large, medium, small and turbo models (one word in 35: "econômico" for "económico"),
14.3% for base and 17.1% for tiny. On a 100-word recording of our own: 1% to 5% (every model wrote
"60 km" for "sixty kilometres"; others "Northridge" or "afternoon" for "after noon"). With English
chosen, and with Auto-detect on Track 2 of the two-track file ("track 2 · English (detected, 100%
sure) · 2 models left out (not for this language)"), the second group is right, with the same word
errors as the same audio in a file of its own. The recording, track, language and text are kept
across a server restart, and so is the History. The 20-minute recording: the over-10-minutes
sentence shows; the bar moves within a model (2%, 4%, 5%, 6% while large-v3 transcribes); Pause
lands when the model in progress finishes (14.7 s after it was asked), the line reads "Paused ·
GPU released", the clock stops and the GPU memory goes back to idle; Resume goes on with the next
model; Cancel lands part-way through a model (0.5 s from the page, 2.7 s from `cancel`), and the
canceled run is kept in History with the models it timed. A recording with no text is refused in
red; a remembered recording that was deleted is said in red, the built-in test still runs and the
result says "gone.wav wasn't tested". From the CLI: `run-benchmark --wait` with a real Ctrl+C
stops at once (exit 130), says the run goes on and how to follow, cancel and read it, and the run
carries on; `get-benchmark <id>` (also after a restart), `list-benchmarks`, `remove-benchmark`
(a second time: 404, exit 1), `set-`, `get-` and `clear-benchmark-recording`; while a run goes,
`status` names it in `busy_with` and `release-gpu` refuses. A Benchmark started while a batch runs
takes turns with it and its timings are unaffected. Batch size on a freshly started server:
large-v3 and large-v2 14, CAMÕES 13, every other model 16.

**Fixed: the first model timed after a server start looked twice as slow.** The first model a
server loads and runs pays the GPU's one-time start-up. Large-v3, first in the list, showed 7.6 s
to load at 7.9x real time on the first run after a start, and 3.1 s at 16.6x on the next run (the
other models repeated within about 10%). With Auto-detect the model that detects goes first and
paid it instead. Now each run first loads the smallest model and transcribes the first test with
it, untimed (`warm_up` in `benchmark.py`; the line reads "Warming up the GPU"); right after a
restart large-v3 now shows 2.9 s at 18.4x. It adds about 5 s to a run, most of it the start-up
that was counted against the first model before. New test in `test_benchmark.py`; two tests that
count model loads skip the warm-up.

**Fixed: a project's line changed the case of its file's name.** A project that makes one
transcript per file starts its line with the file it is on. Without a track in the line the whole
line went through capFirst, so "batch_p1.mkv · extracting audio" read "Batch_p1.mkv · extracting
audio" (and "Batch_p2.mkv · paused"), while the same line read "batch_p1.mkv · Track 1 of 2 · …"
once the track started. `batchNow` now keeps the name as written: "batch_p1.mkv · Extracting audio",
"batch_p2.mkv · Paused". New test `test_batch_row_lines.py` (the page's code in Node, on messages
the real server sent); seen in the real run after the fix for extracting audio.

**Batch rows, checked and working.** Three real batches from the page: a per-file project and a
joined project with Auto-detect; the same with English chosen and a Benchmark started just before;
a per-file project with one file canceled and then the batch. Every server message and what the
row showed once the page caught up (one poll, under a second, behind):

- file `extracting audio`: "Extracting audio"; project `<file> · extracting audio`: "<file> ·
  Extracting audio" (after the fix).
- file `track 1/2 · Speaker 1 · English 100%`: "RUNNING 45%", "Track 1 of 2 · Speaker 1 · English
  100% sure"; project `<file> · track 1/2 · …`: the same after the file name. With a language
  chosen there is no language at the end.
- joined `Transcribing track 1/4 · Speaker 1 · English 100% · 59%`: "Track 1 of 4 · Speaker 1 · 59%
  transcribed · English 100% sure"; chosen language `Transcribing track 1/4 · Speaker 1 · 0%`:
  "Track 1 of 4 · Speaker 1 · 0% transcribed".
- `… · waiting for another run to finish` (file, per-file project and joined project): the line
  above with "waiting for another run to finish" at the end.
- done: "Done in 1m 24s · English 100% sure", "Reused saved result · English 100% sure", project
  "2 done · <folder>", joined "Done in 2m 46s · English 100% sure · <folder>".
- Pause on the page at the start of a track: the rows read "PAUSING… 75%" / "PAUSING… 50%" and the
  summary "Pausing… (finishing the current track)" until that track ended, then "Paused · GPU
  released" (30.1 s after the click). A pause that lands at the start of the next file reads
  "PAUSED 0%" and "Paused" on that file. Resume goes on with the next project.
- Cancel of one file: "CANCELING… 12% done · track 1/2 · Speaker 1" with its X off, landed in 2.2 s,
  then "CANCELED Canceled" and the next file started. Cancel batch landed in 2.4 s ("Canceled" on
  each row); Cancel of a paused batch from the CLI at once.
- At 700 px the page never scrolls sideways (685 or 700 px wide) and nothing is cut.

**Seen, not changed:**
- **GPU memory left behind by each Benchmark run.** The server keeps about 300 to 400 MB more after
  every Benchmark run (the card's used memory went 1.7, 2.1, 2.4 GB over three runs; the server
  held 646 MB with no model loaded), so the batch size of the large models shrinks run after run
  (large-v3 14, 13, 12; CAMÕES 13, 12, 11) until the server restarts, and later transcriptions get
  smaller batches too. Likely the speech library keeps a memory cache for each worker thread, and
  each run is a new thread; it has no call to empty it. Needs a look of its own.
- **Word timing says nothing.** After a 45-minute track is transcribed, word timing takes 25 to 30 s
  in which the row stands still ("RUNNING 45%" on a file, "100% transcribed" on a joined project):
  the server sends no message for it.
- The Benchmark tab has no Pause button; a pause from the CLI or MCP shows on the page only in the
  status line. A row being canceled keeps the server's own wording ("0% done · Transcribing track
  1/4 · Speaker 1 · 0% transcribed"), as designed. When every model has 0% word errors, History's
  "best" is the fastest (tiny.en on the built-in sentence).

**CLI and MCP.** No command, option, answer or exit code changed. While a Benchmark warms up,
`get-progress` reads "Warming up the GPU". Nothing Ingest calls changed.

**Checked.** `node --check` on `app.js`; 694 tests pass after merging main (two new). The merged
page (`app.js?v=92`) loads on the own server with no script error.

**Not checked:** a question from Auto-detect and a download in the middle of a batch (both would
need a word-timing model that isn't downloaded, and the run must not download or change models);
the paused per-file project line after the fix in a real run (the test covers that message); a
page reloaded while a Benchmark runs; the MCP tools (only the CLI, which shares their code); other
browsers.

## Models tabs centred, the counts beside Download all; focus kept; ties in History; word timing on the row; Pause for the Benchmark (2026-12-03)

Page tags `app.js?v=93`, `styles.css?v=53`, `labeltrack.js?v=29`.

- **Models tabs.** The three tabs sit in the middle of the panel; the line under them keeps its full
  width. Their labels are "Speech models", "Word-timing models" and "Benchmark" (with "· 41%" while
  a Benchmark runs). The counts left the tab labels: "17 of 17 downloaded" and "7 of 40 downloaded"
  now show in grey at the start of each tab's Download all line. That line now shows also when nothing is left
  to download, with only the count. The rule that hid the counts at 760 px and narrower, and the
  tabs' hover text and screen-reader label that repeated them, are gone.
- **Keyboard focus on the Models page.** The lists are rebuilt about once a second while a download
  runs, and a model button with the focus lost it each time. Now it keeps it: the same button, or,
  when that button is gone, the button now in its place in that model's row, counted from the row's
  end (Download becomes Cancel; after Remove, Download). The focus never moves onto Remove from
  another button, so that Enter pressed as a download ends can't delete the model just downloaded:
  when a download ends or is canceled, the focus on its Cancel goes to Use or Resume, and in a row
  that then has only Remove (a word-timing model) it is let go. Download all keeps it
  too; when it hides because everything is downloading, the focus goes to Cancel all, and back.
  Focus anywhere else is left alone.
- **History: ties.** A run's line in History read "best: Whisper tiny.en · 0.0%" when all 17 models
  had 0% word errors, though tiny.en was only the fastest of them. With a tie it now reads "17
  models at 0.0% · fastest: Whisper tiny.en"; with none, "best: <model> · <rate>" as before.
- **Word timing on the row.** Once a track is transcribed, the server now says word timing has
  started, in place of the share transcribed: "track 1/2 · Speaker 1 · word timing" on a Batch file,
  "<file> · track 1/2 · …" on a project that makes one transcript per file, and "Transcribing track
  1/2 · Speaker 1 · word timing" on a joined project or a Transcribe & Merge job. Batch rows read
  "Track 1 of 2 · Speaker 1 · word timing · English 97% sure"; a row being canceled and the Transcribe
  & Merge progress line read "… · English 97% sure · word timing". The percentage is unchanged:
  it stays where transcription left it (90% of the track's share). Label Track is unchanged. A run
  without word timing (`--no-word-timing`, as Ingest runs) never sends it.
- **Pause on the Benchmark tab**, before Cancel, as on the Batch page: "Pause"; after the click
  "Pausing…" and not clickable until the model being timed is done, the status line "Pausing…
  (finishing the current model)"; then "Resume", with "Paused · GPU released" as before. Resume
  goes on with the next model. Cancel works in every state. A pause or resume from the CLI or MCP
  shows at the next poll. **New:** the tab now picks up a Benchmark already running when the page
  loads (after a reload, or one started from the CLI or MCP), with its bar, status, Pause and Cancel.
  It asks `/api/gpu` once, when the page loads. A refused Pause or Resume shows its reason in red
  beside the button, as Cancel does.

**CLI and MCP.** `list-benchmarks` (and the MCP tool) has a new field per run, `tied`: how many models
have `best`'s word error rate on that test (1 when no other model does). `best` keeps its shape and
meaning; the plain-text output prints `tied=` with the run's other values, and the tool's description
says the same. `get-progress` and `get-batch` give "word timing" in `message` as above; no `status`
value and no other field changed. Pause and resume for a Benchmark were already there: no new
command. Nothing Ingest calls changed.

**Checked.** `node --check` on the page scripts; 700 tests pass (six new). The rule that the focus
never moves onto Remove was added in review, after the browser check below, and is covered by a test
of its own in Node (`test_models_focus.py`), not seen in a browser. New tests: the hook says word timing started
(and not without word timing), the merged and per-file lines, the Batch rows of a per-file and a
joined project, the row text from those messages in Node (also as a row being canceled and on
Transcribe & Merge), History's `tied`, and `tied` in the CLI and MCP answers. Headless, muted Edge
against an own server on port 8778 (own folders, offline, GPU hidden), with the model list, the
Benchmark and its history answered in the browser, so nothing downloaded or ran: the tabs at 1920,
1100, 760, 700 and 600 px, with and without "· 41%", with some, all and one downloading, centred
(equal space each side), one line each, no sideways scroll, counts right; focus kept on Download,
moved to Cancel, kept on Cancel and Remove, moved to Download after Remove, left on a dropdown, kept
on Download all, moved to Cancel all and back; History with and without a tie; Pause, the click in
flight, pausing, paused, Resume, a pause and resume from elsewhere, a refused pause, Cancel while
paused, the end of the run, and a reload while paused and while pausing.

**Not checked:** a real run on the GPU (word timing on a real track, and a real Benchmark paused and
resumed); other browsers.

## GPU memory left behind by each model load: fixed (2026-12-03)

The fault seen in "The Benchmark and Batch rows in a real run on the GPU" above: the server kept about 300 to 400 MB more GPU memory after every
Benchmark run, so the batch size of the large models shrank run after run until a restart.

**Cause.** Each CTranslate2 model object (the speech library under faster-whisper) runs on its own
worker thread, and once it has run, deleting it leaves about 18 MB on the GPU (which part of
CTranslate2 holds them wasn't found, see Not checked). The amount is the same for tiny and large-v3, for encoding and for decoding, and with both of
CTranslate2's allocators (`cub_caching` and the default here, `cuda_malloc_async`). A model object
that was loaded but never ran leaves nothing, and the same object unloaded and loaded again leaves
nothing. `_build_model` made a new object for every load, so every load cost 18 MB until the server
stopped. A Benchmark with all 17 catalog models downloaded loads 18 models (the 17 and the
warm-up): 18 × 18 MB ≈ 320 MB.

The guess written above (a memory cache for each of the app's worker threads) was wrong. Running
the app's work on new threads with the model kept loaded added nothing (six runs, each on a new
thread: +0 MB); loading again on one long-lived thread grew as much as on new threads (+16 to
20 MB per load). CTranslate2's source (v4.4.0) agrees on the allocator: its cache is one per
worker thread, and `unload_model` empties it.

**Ordinary work leaked too, wherever a model loads again.** Single transcriptions and a batch that
use one model load it once, so they don't grow: three single files and a two-file batch, then
release-gpu, left 360 MB against 342 MB before (one load). Every reload added 18 MB: after a
Pause, after release-gpu, after a change of model. Portugal runs with the punctuation option load
CAMÕES and large-v3 for every track, so they added 36 MB per track (a two-track file: 72 MB).

**Fix.** `transcribe.py` keeps each speech model's faster-whisper object (`_kept`, one per model,
precision and device). Unloading still frees its weights (`unload_model`, as before). The next load
of that model reads them back into the same object (CTranslate2's `load_model`) and hands it to
WhisperX (`load_model(..., model=...)`), which builds the rest of the pipeline as before. The server
then holds about 18 MB more for each speech model it has used since it started, and no more: about
300 MB on top of its base after a Benchmark of 17 models (626 MB in all in the table), the same as
one run cost before, and nothing more after later runs. If a kept object can't read its weights
back (the model was removed and downloaded again at a newer revision, so its files are elsewhere),
a new object is built for it. If the rest of the pipeline fails after the weights were read back,
they are unloaded again, since no Pause or release-gpu would reach them. New test in
`test_pipeline.py` (fails on the old code).

**Changed with it: the Benchmark's Load column.** A model's load time is now a first build the
first time the server loads it (the object, its tokenizer, and faster-whisper's look at Hugging Face
for a newer revision when online) and from then on only its weights read back. So in the first
Benchmark after a server start the smallest model, which the warm-up built, shows a reload while
the others show a first build, and from the second Benchmark on every model shows a reload. How much
the two differ wasn't measured. A kept model also isn't checked for a newer revision again until the
server restarts.

**Measured** on a 3080 Ti (12 GB), own server, with no model loaded unless the row says so. Other
programs held about 0.5 GB of the card during the after runs, and 1.5 to 2.5 GB more during most of
the before runs; the batch size depends on what is free.

| | Before | After |
|---|---|---|
| Server's GPU memory, fresh start | 0 MB | 0 MB |
| After Benchmark run 1, 2, 3 | 646, 964, 1,288 MB | 626, 626, 626 MB |
| Batch size, large-v3, runs 1, 2, 3 | 14, 13, 12 | 14, 13, 13 |
| Batch size, CAMÕES, runs 1, 2, 3 | 13, 12, 11 | 13, 13, 13 |
| Batch size of the next transcription (large-v3) | 11 | 13 |
| After 3 Benchmarks, 2 transcriptions, release-gpu | 1,310 MB | 628 MB |
| Portugal with punctuation, two-track file, release-gpu | +72 MB | +0 MB |
| 10-minute test file, fresh server (1st, 2nd run) | 47.1 s, 29.1 s | 46.8 s, 24.7 s |
| 10-minute test file after 3 Benchmarks (1st, 2nd run) | 31.2 s, 27.0 s | 24.9 s, 20.3 s |

Large-v3's batch size still drops from 14 to 13 once, after the first Benchmark: the 17 kept
objects (about 300 MB) are then on the card when large-v3 is loaded. It stays at 13 after that.
The test file's times (word timing included) varied more from run to run than any batch-size effect,
so a slowdown from batch 11 could not be measured on it; 2026-11-09 measured +22% at batch 8.

**Pause, Resume, Cancel, release-gpu.** Checked on the fixed server: a two-file job paused at 46%
("paused · GPU released", server back to 628 MB), resumed and finished (85 lines); a Cancel landed
in about 4 s; release-gpu unloaded the speech and word-timing models (4,942 to 628 MB).

**CLI and MCP.** No command, option, answer or exit code changed. `release-gpu`'s
`gpu_memory_mb_after` is now the same after every release instead of growing. Nothing Ingest
calls changed.

**Checked.** 701 tests pass after merging main. The fallback to a new object and the unload after
a failed pipeline were added in review and are covered by the test only, not run on the GPU. Standalone experiments, each in a process of its own: load, run and
unload the tiny model six times on one thread, on new threads, and without running; CTranslate2
alone with each allocator, with encoding only and decoding only, with large-v3, and with one object
reloaded.

**Not checked:** which CUDA resource inside CTranslate2's worker thread holds the 18 MB (its
source destroys its cuBLAS and cuDNN handles and its stream when the thread ends); other cards and
drivers; a Benchmark with Auto-detect on an own recording after the fix (the same loading code).

## The Benchmark's Load column measures the same thing in every run (2026-12-03)

Follows "GPU memory left behind by each model load: fixed" above, where a model's Load figure was
a first build the first time the server loaded that model and only its weights read back after
that.

**What changed.** Before it times a model's load, the Benchmark checks whether the server has built
that model's object yet (`model_built` in `transcribe.py`, which works out the `_kept` key in the
same place as `_build_model`). If not, it builds the model once, untimed, and unloads it again.
A model built earlier (by the warm-up, an earlier Benchmark or a transcription) needs no extra
step. So **Load** (`load_s`) is the time to read the model's weights onto the GPU and set up its
voice detection (WhisperX builds that on every load, as before), for every model and in every run.
One rare exception: a model removed and downloaded again at a newer revision while the server runs
still counts as built, its weights can't be read back into the old object, and a new one is built
inside the timed load, so that model's Load includes a build in that one run. The first Benchmark after a server start takes longer in all: 65.6 s
instead of 45.6 s with 17 models (each set-up reads the weights once more). Its elapsed time
("Done in …") includes the set-up; `load_s` and the speed figures don't.

The set-up runs in the same GPU turn as the timed load, and reports to the job's checkpoint when it
ends, so a Cancel lands before the timed load. A Pause waits for the end of the model in progress,
as before, which is now one load longer for a model being set up. The progress line and bar are
unchanged: during the set-up the line already reads "Benchmarking <model> (n/17)".

Runs in the History from before this change may show longer Load figures, because those included
the set-up.

**CLI and MCP.** No command, option, field or exit code changed. `load_s` keeps its name and place
in `get-benchmark`, `run-benchmark --wait` and the history; the descriptions of `run_benchmark` and
`get_benchmark` (MCP and the CLI's help) and the README's Benchmark part say what it measures now.
Nothing Ingest calls changed.

**Measured** on a 3080 Ti (12 GB), own server started fresh, two Benchmarks in a row with the
built-in English and European Portuguese tests, Load in seconds.

| Model | Before, run 1 | Before, run 2 | After, run 1 | After, run 2 |
|---|---|---|---|---|
| tiny.en | 0.20 | 0.12 | 0.12 | 0.12 |
| tiny | 0.15 | 0.13 | 0.12 | 0.12 |
| base.en | 0.28 | 0.19 | 0.18 | 0.17 |
| base | 0.31 | 0.20 | 0.18 | 0.18 |
| distil-small.en | 0.43 | 0.35 | 0.37 | 0.33 |
| small.en | 0.55 | 0.48 | 0.50 | 0.46 |
| small | 0.54 | 0.48 | 0.46 | 0.50 |
| distil-medium.en | 0.83 | 0.70 | 0.83 | 0.72 |
| medium.en | 1.55 | 1.33 | 1.34 | 1.41 |
| medium | 1.41 | 1.44 | 1.40 | 1.46 |
| distil-large-v3 | 1.55 | 1.35 | 1.49 | 1.43 |
| distil-large-v3.5 | 1.54 | 1.35 | 1.37 | 1.49 |
| large-v3-turbo | 1.42 | 1.55 | 1.38 | 1.43 |
| large-v2 | 2.72 | 3.02 | 2.87 | 2.66 |
| large-v3 | 2.96 | 2.62 | 3.12 | 2.73 |
| camoes | 2.93 | 2.86 | 2.81 | 2.68 |
| camoes-int8 | 1.47 | 1.54 | 1.47 | 1.40 |
| Run's elapsed time | 45.6 s | 36.2 s | 65.6 s | 36.0 s |
| Server's GPU memory after the run | 626 MB | 626 MB | 626 MB | 626 MB |

Before, the small models' first build showed: tiny.en, base.en and base loaded 0.1 s slower in
run 1 than in run 2 (half to two thirds more), while tiny, built by the warm-up, didn't. For the
large models the build was within the run-to-run spread (up to about 0.4 s). After, both runs agree
within that spread for every model.

**Checked.** 703 tests pass (two new in `test_benchmark.py`: on a server that has built nothing,
each model is built once untimed and then loaded for timing, a second run builds nothing, and
`load_s` leaves out the set-up; a Cancel after a set-up lands before the timed load). The test that
counts the warm-up's loads now counts the set-ups too; `test_pipeline.py` checks `model_built`.

**Not checked:** a Cancel or Pause during a set-up on the GPU (tests only); a Benchmark with an own
recording and Auto-detect (the detecting model is set up the same way); how long the set-up takes
with Hugging Face online (faster-whisper looks for a newer revision then; these runs were offline).

## The new features of 2 and 3 December in a real run on the GPU, driver 621.47 (2026-12-03)

Nine things built in the last two days and so far checked only with tests or with answers staged
in a browser, run for real on a 3080 Ti (12 GB) with NVIDIA driver 621.47 (the earlier runs were
on 621.40). About 12 minutes of GPU time in all. Nothing else used the card: it held 0.6 to 0.7 GB
with the test server stopped. Page tag `app.js?v=94` after the fix below.

**How.** An own server with its own upload, temp, settings, cache and history folders, in two
set-ups one after the other. (A) Reading the 17 downloaded speech models where they are, with
Hugging Face set to offline, and every request that downloads, cancels a download of or removes a
model blocked in the browser (none was sent). (B) Its own empty model folder, online, so that real
downloads and removals touched only its own files; a copy of the `small` speech model was put in it.
Downloaded in all: Whisper tiny (78 MB) twice, the English word-timing model (378 MB) twice
(once canceled part-way and finished by a batch, once again after a Remove), and a 5 MB Norwegian
video under CC BY 3.0 from Wikimedia Commons (no installed Windows voice speaks Norwegian), of which
2 minutes of audio were kept. The Norwegian word-timing model (3.9 GB) was never downloaded. Test
audio: two English texts the Windows voices wrote to files, and from them with ffmpeg a 1.5-minute
two-track file and 20-minute two-track files (two speakers taking turns). Browser: headless,
muted Chrome; the checks marked (Edge) below were seen in headless, muted Edge before the switch to
Chrome. Nothing was played aloud.

**1. A question and a model download in the middle of a real batch: works.**
- (a) Batch, Auto-detect, Whisper tiny, the English word-timing model canceled at 41% on the Models
  page beforehand (Edge). After track 1 was transcribed the row read "Downloading English word
  timing · 0% of 378 MB · connecting…", then from 43% up to 98% (the part already on disk was kept),
  then "Downloaded English word timing · loading it", then "Track 2 of 2 · Speaker 2", then "Done in
  33s · English 100% sure". All 16 lines of the transcript have word times.
- (b) Norwegian, with "Languages I use" set to English. From the CLI (offline set-up): `transcribe
  --wait` returned `"status": "waiting for your answer"` and `question.text` "This sounds like
  Norwegian (89% sure). Its word-timing model is a 3.9 GB download that isn't on this computer yet."
  with the three choices; `answer <job_id> skip` finished it in 9 s as "Norwegian 89% (no word
  timing)", lines without word times. In a Batch row (Whisper small): "norsk3.mkv · Waiting for your
  answer: This sounds like Norwegian (92% sure). …" with "Download it (3.9 GB) and continue",
  "Continue without word timing" and "Use this language instead:"; Continue without word timing
  finished it: "Done in 4s · Norwegian 92% sure (no word timing)". Whisper tiny heard the same clip
  as Norwegian 65%, Swedish 29%, which is why the Batch row used small.

**2. Reloading the page while a Benchmark runs: works** (Edge, then again in Chrome). Reloaded during
model 2 of 17: the tab showed "Benchmarking Whisper large-v2 (2/17)", the bar at 6%, "· 6%" on the
tab, Pause and Cancel. Reloaded while paused: "Paused · GPU released", Resume and Cancel, and Resume
went on with the next model.

**3. The Benchmark's MCP tools: work.** `mcp_server.py` started as a client starts it, pointed at
the test server, and spoken to over stdio with the official `mcp` client: 33 tools listed.
`set_benchmark_recording` (a 91 s English recording, its text from a file, English) and
`get_benchmark_recording` gave it back; `run_benchmark` returned a job id; `pause` during model 2
gave `{"pausing": true}`, `get_progress` gave `paused` "pausing: the track being transcribed (Label
Track: the speaker, Benchmark: the model) finishes first" and then "GPU released" 6.9 s later
(`message` "paused · GPU released");
`status` named the run in `busy_with` as `paused`; `resume` and then `cancel` (landed in 1.9 s);
`get_benchmark` of the canceled run gave its timed models; `clear_benchmark_recording` and
`get_benchmark_recording` gave `"recording": null`; `run_benchmark` with `wait` returned the done
run after 37.6 s; `list_benchmarks` listed both with `tied`; `remove_benchmark` gave `{"removed":
true}` and a second time the error "404: unknown job: no Benchmark run has that id in the history".

**4. A real download on the Models page: works.** Speech, Whisper tiny (Edge): the bar, "13% of 78
MB · 10 MB/s" and Cancel on a line of their own under the "Whisper tiny" row; Cancel at 13% left
"canceled" beside the name with Resume and Remove; Resume went on from 13%. The count read "1 of 17
downloaded" during the download and "2 of 17 downloaded" after it, and "1 of 17" after a Remove
(Chrome). Word timing, English (Edge, then Chrome): the bar, text and Cancel in its place in the
list, Cancel at about 4%, Resume, Cancel again at 41%; after a Remove, a download to the end; the count
went "1 of 40", "0 of 40", "1 of 40".

**5. "word timing" on a real track: works.** Whisper tiny, Auto-detect, 20-minute two-track files;
the line stood about 10 s per track (9.1 to 11.3 s).
- Batch, a project that makes one transcript per file: the file row read "Track 1 of 2 · Speaker 1 ·
  word timing · English 100% sure" (11.3 s, then 9.1 s on track 2) and the project line "long1.mkv
  · Track 1 of 2 · Speaker 1 · word timing · English 100% sure".
- Batch, a project joined into one transcript: "Track 1 of 2 · Speaker 1 · word timing · English
  100% sure" (9.6 s, then 9.8 s).
- Transcribe & Merge: "Transcribing track 1/2 · Speaker 1 · English 100% sure · word timing" (10.1 s,
  then 9.8 s); `get-progress` on the same job at the same time: "Transcribing track 1/2 · Speaker 1 ·
  English 100% · word timing", percent 45 (95 on track 2).
- Cancel on Transcribe & Merge 2 s into word timing: the button read "Canceling…", the line stayed
  as it was and the cancel landed when the track's word timing ended, 8.1 s later: "Canceled · 1 of
  2 tracks transcribed, kept for a retry". As designed (word timing has no steps to stop at).

**6. Pause on the Benchmark tab, and the focus on the Models page: work.**
- Pause while a model is being timed (Edge, then Chrome): "Pausing…" and not clickable at once, the
  status line "Pausing… (finishing the current model)", then "Resume" with "Paused · GPU released"
  1.7 to 5 s later; the clock stopped; the server held no model (626 MB on a server that had built
  all 17 model objects, 412 MB on a fresh one).
  Resume went on with the next model. A pause from `pause <job_id>` on the CLI showed as "Pausing…"
  and then "Resume" on the page; Cancel while paused ended the run at once ("Canceled · the models
  timed before that:").
- First Benchmark after a server start (Edge): Pause clicked as large-v3's untimed set-up began
  landed 7.8 s later, after its set-up, timed load and test (large-v3 loaded twice: the server log
  has two batch-size lines for it). Resume, then Cancel clicked as large-v2's set-up began: landed
  2.8 s later, after one load of large-v2 (the set-up) and before the timed one; large-v2 is not in
  the results.
- Focus (keys only, Enter on the focused button): Download, then Cancel, then after Cancel part-way
  Resume, then Cancel again (Edge). When the download of a speech model ended, the focus went from
  Cancel to Use, not Remove (Chrome). Enter on Remove moved it to Download (Chrome). When the
  English word-timing download ended, the row had only Remove and the focus was let go (Chrome).

**7. A speech model used, removed, downloaded again and used again: works.** No server restart
between: Whisper tiny transcribed the 1.5-minute file (4.2 s); `release-gpu` (898 to 364 MB);
another model chosen, then Remove on tiny: its folder was gone from the model folder at once; Download
again, Use, and tiny transcribed another file (5.1 s, English 100%). No error in the server log.

**8 and 9. Memory and the Load column on the new driver: unchanged.** A fresh server (offline
set-up), three Benchmarks in a row with the built-in English and European Portuguese tests, 17
models. The card held 645 MiB before run 1 (the test server not yet using it), then 1,293, 1,277 and
1,267 MiB after runs 1, 2 and 3.

| | 621.40 | 621.47 |
|---|---|---|
| Server's GPU memory after runs 1, 2, 3 | 626, 626, 626 MB | 626, 626, 626 MB |
| Batch size, large-v3, runs 1, 2, 3 | 14, 13, 13 | 14, 13, 13 |
| Batch size, CAMÕES, runs 1, 2, 3 | 13, 13, 13 | 13, 13, 13 |
| Run's elapsed time, runs 1, 2, 3 | 65.6 s, 36.0 s, not measured | 65.4 s, 39.1 s, 38.4 s |

Load in seconds (621.40: "After" in the section above):

| Model | 621.40 run 1 | 621.40 run 2 | 621.47 run 1 | 621.47 run 2 | 621.47 run 3 |
|---|---|---|---|---|---|
| tiny.en | 0.12 | 0.12 | 0.12 | 0.12 | 0.12 |
| tiny | 0.12 | 0.12 | 0.16 | 0.14 | 0.12 |
| base.en | 0.18 | 0.17 | 0.21 | 0.18 | 0.19 |
| base | 0.18 | 0.18 | 0.18 | 0.21 | 0.21 |
| distil-small.en | 0.37 | 0.33 | 0.39 | 0.36 | 0.35 |
| small.en | 0.50 | 0.46 | 0.60 | 0.49 | 0.47 |
| small | 0.46 | 0.50 | 0.50 | 0.46 | 0.51 |
| distil-medium.en | 0.83 | 0.72 | 0.82 | 0.71 | 0.76 |
| medium.en | 1.34 | 1.41 | 1.43 | 1.37 | 1.43 |
| medium | 1.40 | 1.46 | 1.61 | 1.41 | 1.34 |
| distil-large-v3 | 1.49 | 1.43 | 1.38 | 1.32 | 1.62 |
| distil-large-v3.5 | 1.37 | 1.49 | 1.43 | 1.39 | 1.51 |
| large-v3-turbo | 1.38 | 1.43 | 1.59 | 1.59 | 1.42 |
| large-v2 | 2.87 | 2.66 | 2.77 | 3.18 | 2.79 |
| large-v3 | 3.12 | 2.73 | 2.53 | 2.92 | 2.78 |
| camoes | 2.81 | 2.68 | 3.09 | 2.87 | 2.70 |
| camoes-int8 | 1.47 | 1.40 | 1.62 | 1.75 | 1.39 |

Runs 1 and 2 differ by about as much as runs 2 and 3: up to 0.41 s on the large and medium models (runs 2 and
3: up to 0.39 s), and up to 0.11 s on the small ones (small.en, distil-medium.en; distil-medium.en
differed by 0.11 s on 621.40 too). Run 1 is slower than both later runs for 7 models and faster
for 3, each time within that spread.

**Fixed: a second click on "Benchmark downloaded models" started a second Benchmark.** On the first
Benchmark after a server start the server takes about 9.5 s to answer (it loads the speech library
first). Until then the button stayed clickable and the tab unchanged; two clicks 1 s apart started
two runs, the page followed both, and after both were canceled the tab still read "Benchmark · 0%".
The button is now off from the click, as Run batch and Transcribe & Merge already were, and on again
if the start is refused or gets no answer. New test `test_bench_run_button.py` (the click handler in
Node: off while the start is asked; on again after a refusal and after no answer). Seen in the real
run in Chrome: the button off at once, one request, one run, and after its Cancel the tab label
cleared.

**Seen, not changed:**
- **A download started by a run doesn't show on an open Models page.** The list reloads when the
  page loads, on a click on a main tab and after a model button, and keeps refreshing each second
  only while it already knows of a download. A download that a batch starts while the Models page
  is open (check 1a) shows there only after a click on a main tab; switching between Speech models
  and Word-timing models doesn't reload it. Options: (1) leave it; (2) also reload the list while
  the Models page is open whenever `/api/gpu`, which other parts of the page already ask, lists a
  download (one more request a second, only while something downloads; the list request itself
  takes about 10 s the first time after a server start); (3) reload it on a sub-tab click as well
  (cheap, but nothing shows while you watch without clicking).
- During the wait of the first Benchmark after a server start, the status line keeps its idle
  sentence; only the button is off. A "Starting…" line would say why; not added.
- Batch and Transcribe & Merge share the result cache across set-ups: a file transcribed earlier
  with the same model gives "Reused saved result" and no question, as designed.

**CLI and MCP.** No command, option, answer or exit code changed. Nothing Ingest calls changed; the
answers it reads (`status`, `release-gpu`, `transcribe --wait` with `question` and its `text`,
`answer`, `get-progress`) were seen with the fields it expects.

**Checked.** `node --check` on the page scripts; 704 tests pass (one new).

**Not checked:** a pause and a cancel during a model's set-up in Chrome (seen in Edge only), and the
Speech list's Cancel part-way and Resume in Chrome (Edge only; the download to the end and Remove
were seen in Chrome); Opera and other browsers; the Benchmark's set-up time with Hugging Face
online (set-up A was offline); a word-timing download over 1.5 GB answered with "download" (not
allowed in this run).

## An open Models page shows a download a run starts; "Starting…" on the Benchmark (2026-12-05)

Two of the points under "Seen, not changed" above.

**The Models page keeps checking while it is shown.** Before, the list was asked again on its own
only while it already knew of a download, so a download that a transcription, a batch or a Benchmark
started stayed unseen until a click on a main tab. Now (`pollModels` in `app.js`):
- While the Models page is the one shown (any of its three sub-tabs), the list is asked every 3 s.
  While something downloads it is asked every 1 s, on any page, as before. On another page with
  nothing downloading, these checks stop. As before, a check that fails during a download drops back
  to these rules: every 3 s on the Models page, none on another page, even if the download goes on.
  The checks run whenever the Models tab is selected, also when the browser window is minimised or
  behind another one.
- A 3 s check redraws the lists only when something other than the free disk space changed, or when
  the error line was showing, so it doesn't take a click, a tooltip or an open dropdown with it. The keyboard focus rule for model
  buttons is unchanged (never onto Remove from another button).
- A check that gets no answer shows the "Couldn't load the model list" line and the page keeps
  checking, so the line goes away by itself once the server answers. An automatic retry that fails
  the same way leaves the "Try again" button, and the focus on it, in place; so does a click on it,
  once the list has loaded at least once. After a server restart, an open Models page asks the new
  server for the list by itself, so the speech library loads there without a click.
- A 3 s check whose answer arrives after the list was asked again (after a button click, say) is
  dropped, so an older answer doesn't undo what the click showed.

**"Starting…" on the Benchmark.** From the click on "Benchmark downloaded models" until the run's
first progress, or the sentence saying why it didn't start, the status line reads "Starting…" in the
usual grey. Before, it kept its idle sentence through the wait of the first Benchmark after a server
start. A Benchmark already running when the page loads is picked up as before.

**CLI and MCP.** No change: `run_benchmark` waits for the same answer. Nothing Ingest calls changed.

**Seen, not changed:**
- With the keyboard focus on a model's Download or Resume button, a run that starts downloading that
  model moves the focus to Cancel (the button now in its place), so Enter would cancel the run's download.
  This already happened while another download was keeping the list refreshed; now it can happen
  with no other download.
- The open Models page now adds one request line to `backend/tmp/server.log` every 3 s. The log is
  only rotated when the server starts and is over 10 MB, so these lines build up while it runs.

**Checked.** `node --check` on `app.js`; 705 tests pass (new `test_models_poll.py` runs the checking
rules in Node; `test_bench_run_button.py` now also reads the status line). Page tag `app.js?v=95`.
Headless, muted Chrome 158 against an own server on port 8782 (own upload, model, temp and settings
folders; only `tiny.en` downloaded; RTX 3080 Ti idle before the run):
- Models page open, then a transcription started through the API: the download showed on the page
  2.8 s after the server started it, with no click, and its progress moved to the end. The focus
  stayed on another model's Download button.
- Idle: 4 list requests in 10 s with the list not redrawn, none in 10 s on the Batch page, 3 in
  10 s back on Models. `GET /api/models` took 0.016 to 0.063 s.
- Server restarted, then Benchmark: "Starting…" at the click, the button off, for 5.2 s (the page
  was loading its model list at the same time), then "Preparing the tests", "Warming up the GPU",
  "Benchmarking Whisper tiny.en (1/1)" and "Done in 9s". A run started through the API and picked up
  by a page load showed its progress to "Done".
- Server stopped with the Models page open: the error line, the focus still on "Try again" 10 s
  later, and the line gone 8.8 s after the server was started again. No page errors.

**Not checked:** a download started by a batch or a Benchmark, and a word-timing download (the page
draws all of them from the same list; only the transcription's speech model download was run);
Opera and other browsers.

## The Edge-only checks of 3 December, repeated in Opera (2026-12-05)

Three checks from the section "The new features of 2 and 3 December in a real run on the GPU"
that had only been seen in Edge, run again in Opera 141.0.6089.33 (Chromium 158), headless and
muted, through Playwright. No app code changed. Same machine and card (RTX 3080 Ti, idle before each
run apart from 1.6 to 2.2 GB held by other programs). An own server on its own port, with its own
upload, temp, settings, cache, history and output folders, in the two set-ups of 3 December: (A) the
downloaded speech models read where they are, Hugging Face offline, and every download, cancel or
remove request blocked in the browser (none was sent); (B) its own empty model folder, online. Test
audio: two English texts written to files by a Windows voice, and from them with ffmpeg a 52 s
two-track file (two speakers taking turns). Nothing was played aloud.

**1. Pause and Cancel during a model's set-up, first Benchmark after a server start (set-up A): works,
as in Edge.**
- "Starting…" showed from the click for 8.9 s, the button off, then "Warming up the GPU".
- Pause clicked the moment the line read "Benchmarking Whisper large-v3 (1/17)": the button read
  "Pausing…" and was off at once, the line "Pausing… (finishing the current model)", and "Paused · GPU
  released" with Resume 7.8 s after the click (Edge: 7.8 s). The server log has two batch-size lines
  for large-v3: its untimed set-up and its timed load, then the test.
- Resume, then Cancel clicked the moment the line read "Benchmarking Whisper large-v2 (2/17)":
  "Canceled · the models timed before that:" 2.8 s later (Edge: 2.8 s). One batch-size line for
  large-v2 (the set-up only); the results list only large-v3 (English and European Portuguese).

**2. Download, Cancel part-way, Resume, on the Speech list, keys only (set-up B): works.** Whisper
tiny, worked with Tab and Enter only (12 Tabs from the top of the page to its Download).
- Enter on Download: the focus moved to Cancel. Enter on Cancel at 26%: the row read "canceled"
  beside the name with Resume and Remove, and the focus was on Resume. Enter on Resume: the focus on
  Cancel, and the download went on from 26%. Enter on Cancel at 53%, the focus on Resume again;
  Enter on Resume: on from 53% to the end. When it ended the focus went from Cancel to Use, never to
  Remove. The count went from "0 of 17 downloaded" to "1 of 17 downloaded".

**3. A batch that downloads the rest of the English word-timing model in the middle of the run
(set-up B): works.** One step was not done the usual way, see below.
- Whisper tiny in use, Batch with Auto-detect and word timing on, the English word-timing model
  canceled on the Models page beforehand. After track 1 the row read "Downloading English word
  timing · queued", then "0% of 378 MB · connecting…", then from 84% up to 99% (the part on disk was
  kept), then "Downloaded English word timing · loading it", then "Track 2 of 2 · Speaker 2 · word
  timing · English 100% sure", then "Done in 41s · English 100% sure". All 10 lines of the transcript
  have word times.
- The Models page, open on Word-timing models in another tab with no click, showed the download
  0.5 s after the batch row did ("84% of 378 MB · connecting…", then the same percentages as the
  row) and "English (downloaded)" with Remove when it ended.
- Not the usual way: the downloads ran at about 0.4 MB/s on this day, so after a real Remove,
  Download and Cancel on the page (Cancel at 2 MB), the partial file was made 85% long from the first
  bytes of an intact copy of the same file, so that the batch only had to fetch the last 15%. The
  app sees the same thing it would after a cancel at 85%.

**Seen, not changed:**
- **A download that the server cuts short counts as downloaded.** The first English word-timing
  download (online, nothing canceled) stopped at 229,269,755 of 377,664,473 bytes after about
  14 minutes. The page went from "60% of 378 MB" to "English (downloaded)" with Remove and "1 of 40
  downloaded"; the server log has no error. The file isn't readable (Python's zip reader: "File is
  not a zip file"), so a run would fail when it loads the word-timing model. The cause: a URL download
  (`fetch_url` in `backend/app/fetch.py`, used for the five torchaudio word-timing models) reads until
  the connection ends and then renames the `.part` file, and Python's `urllib` doesn't raise an error
  when a response ends before its stated length. Hugging Face downloads check their own sizes. A
  possible fix: compare the bytes received with the size the server stated (the `HEAD` request in
  `_plan` already asks for it) and treat a shorter file as a dropped connection, which is resumed.
- While Whisper tiny downloaded, the percentage moved in steps of 13% (about 10 MB) every 25 s or so,
  and the second after each step said "10 MB/s", while the average was about 0.4 MB/s.
- After a Resume, the row read "0% of 78 MB · connecting…" for about a second before it showed the
  kept part (26%, 53%); the batch row and the Models page did the same for the word-timing model
  (0%, then 84%). Seen in Edge too.
- The count read "1 of 17 downloaded" 4 s before the Whisper tiny row stopped showing its download
  (at 96%); the word-timing row showed "English (downloaded)" beside its Cancel for one refresh.

**Not checked:** Firefox and other browsers. The proof took about 22 minutes instead of 15: the slow
downloads and a first try of check 3 whose script read the word-timing row wrongly (it waited while
the download above ran to its cut-short end). GPU time was about 1.5 minutes.

## A word-timing download cut short by the server is resumed, not counted as downloaded (2026-12-05)

**The fault** (seen earlier today, see "Seen, not changed" in the section above): the server stopped
sending the English word-timing model at 229 of 378 MB, and the Models page went from "60% of
378 MB" to "English (downloaded)". The file can't be read, so a run that needs it would fail.

**The cause, confirmed:** the five word-timing models from torchaudio's server (English, French,
German, Spanish, Italian) are fetched by `fetch_url` in `backend/app/fetch.py`. It reads until the
connection ends and then gives the `.part` file the model's name. Python's `urllib` raises no error
when a response ends before the length the server stated: its read code has a comment saying it
ideally would, but doesn't, to stay compatible. So the fetch ended without an error, and the app
found the file in place and called it downloaded. Hugging Face downloads were never affected; they
check their own sizes.

**The fix:** `fetch_url` now compares the size of the `.part` file with the size the server stated:
the response's own length (added to the kept part when the server resumes it), or, if the response
states none, the size from the `HEAD` request the app already makes before each download. A shorter
file keeps its `.part` name and the fetch ends with an error, which the existing retry treats like
any dropped connection: the row reads "error: ConnectionError: the server closed the connection
before the end of the file, retrying (attempt 2)" and the next attempt asks the server for the rest.
A server that keeps cutting the file without sending any new bytes ends in an error after 4 tries,
as before. When no size is known at all, the file is kept as it is today.

**What was checked:** four new tests in `backend/tests/test_modelstore.py`, each with a local test
server that states the full length, sends 512 KB and closes the connection. Before the fix the
cut-short file got the model's name and the download ended "done" without a retry; now the `.part`
stays, a resumed request cut short again is caught too, the next request resumes from the kept part
and the finished file matches byte for byte, and the download row says "retrying" before "done". A
response with no stated size is still kept as it is, and the size from `HEAD` is used when the
response states none. Full test suite without the GPU: 709 passed. No real download was made.

**Not changed:** a file cut short before this fix still counts as downloaded; Remove and Download
on the Models page replaces it. The app only checks that the file exists. A cheap check would be
that the file opens as a zip file (the format these model files are saved in; it reads only the end
of the file, under 1 ms): three of the five complete files (English, French, Spanish) were checked
and are zip files, German and Italian were not on hand. It isn't built because it ties "downloaded"
to the file format and the download tests' fake model files would need to become zip files.

## A downloaded model is set up from its files, with no request to Hugging Face (2026-12-05)

The first Benchmark after a server start took 75.4 s on a server with Hugging Face online (17
speech models, the built-in English and European Portuguese tests), and 65.4 s on 3 December on a
test server with Hugging Face set to offline (same models, same driver).

**Cause.** The first time a server sets up a speech model, faster-whisper finds the model's files
by its name, and with Hugging Face online it first asks Hugging Face which revision is current: one
request per model (`GET /api/models/<repo>/revision/main`). Offline it reads the local copy at once.
The app never asked for this: it is the library's default, and the app downloads models only
through the Models page and the runs' own downloads. If a model had a newer revision on Hugging
Face, that request would also have downloaded it, inside the load, with no progress line or Cancel.
Word-timing models from Hugging Face (all languages except English, French, German, Spanish and
Italian, which are torchaudio files) did the same through transformers on every load, with more
requests. The voice detection model is a file inside WhisperX and needs no network.

**Measured** with copies of four downloaded models (tiny, base, small, distil-small.en, 1.0 GB) in
an own model folder, an own server on a 3080 Ti, two first Benchmarks per set-up, each after a fresh
start. The copies' revisions were checked to be Hugging Face's current ones first, so nothing
downloaded.
- Each model's request took 0.15 to 0.46 s (0.44 to 0.46 s for the first, which also opens the
  connection), and 0.16 to 0.95 s in a separate check of the same four. Offline: no request.
- Each model's first set-up, in seconds, runs a and b:

| Model | Before, online | Before, offline | After, online | After, offline |
|---|---|---|---|---|
| small | 0.83, 0.77 | 0.62, 0.60 | 0.67, 0.63 | 0.69, 0.75 |
| base | 0.41, 0.42 | 0.25, 0.30 | 0.30, 0.29 | 0.28, 0.26 |
| distil-small.en | 0.62, 0.59 | 0.47, 0.49 | 0.51, 0.45 | 0.57, 0.44 |
| tiny (first; includes the library's start) | 8.52, 8.46 | 8.54, 7.56 | 7.84, 9.03 | 8.17, 8.93 |
| Run's elapsed time | 15.7, 15.4 s | 15.3, 14.3 s | 14.7, 15.9 s | 15.5, 15.8 s |
| Requests to Hugging Face | 4, 4 | 0, 0 | 0, 0 | 0, 0 |

Later runs took 4.0 to 4.5 s in every set-up. With four models the request adds about 0.9 s to a
run, which is within the run-to-run spread (the two offline runs before the fix differed by 1 s).
With 17 models, 0.15 to 0.95 s each comes to 2.6 to 16 s, which covers the 10 s measured; the 17
models weren't run online here, since a server online must not use the main model folder.

The Portuguese word-timing model (CPU, only its small files copied, so that nothing could
download): loading its processor and settings by name sent 18 to 21 requests and took 3.9 to 5.8 s;
from its folder, none, in 1.3 s. With Hugging Face unreachable but not set to offline, the first of
those requests was retried 5 times over about 23 s.

**Fix.** A downloaded speech model is now set up from its files alone (`local_files_only` in
`transcribe._build_model`). A downloaded Hugging Face word-timing model is loaded from its folder
(`modelstore.local_dir`, used by `transcribe._load_align`). Every load goes through these two:
Transcribe & Merge, Batch, Auto-detect's language check, the Benchmark and its warm-up. A model
that isn't downloaded is found by name and downloaded as before (the runs download it first, with
their progress line). After the fix, online first Benchmarks sent no request (table above), and
the Portuguese word-timing model loaded from its folder with every request blocked (46 letters in
its vocabulary); English still loads its torchaudio file.

**Changed with it.** A model updated on Hugging Face after it was downloaded is no longer fetched
when it loads; Remove and Download on the Models page get the current revision. If updates are
wanted, a cheaper way than a request on every load is a "Check for updates" on the Models page that
asks once per downloaded model and offers a download for each one that changed.

**CLI and MCP.** No command, option, answer or exit code changed. Nothing Ingest calls changed.

**Checked.** 707 tests pass. Two are new in `test_local_model_load.py`: the libraries' own file
look-up runs against a made-up model folder with every request recorded and refused; a downloaded
speech model and a downloaded Portuguese word-timing model load with no request, English needs
none, and a speech model and a Dutch word-timing model that aren't downloaded still go to Hugging
Face. Both failed before the fix (the request for tiny's revision; a `HEAD` for the Portuguese
model's `config.json`).

**Not checked:** a first Benchmark online with all 17 models (see above); Portuguese word timing in
a real transcription on the GPU (the model was loaded on the CPU only); a Benchmark with Hugging
Face unreachable but not set to offline.

## The Benchmark records each model's graphics memory (2026-12-05)

**What it shows.** The Benchmark table (and a past run opened from its History) has a **GPU memory**
column next to Load, in MB or GB like the Models page's sizes. Its heading sorts like the others,
and its tooltip says how it is measured. Runs kept before this change have no figure and show a
dash (they sort as the largest). On a window 800 px wide or narrower the column headings wrap onto
two lines, so the extra column doesn't make the page wider than the window at 760 px.

**How it measures.** For each model, just before its timed load (after the previous model was
unloaded), `benchmark._PeakMemory` reads the card's used memory with `torch.cuda.mem_get_info()`
and starts a small thread that reads it again every 20 ms (50 times a second). The figure is the
highest reading above that first one while the model loads and runs all its tests, in whole MB of
1,000,000 bytes, like the Models page's sizes. A model that runs two tests gets one figure, the same
on each of its rows. Limits: the reading is the server process's own memory (corrected later the same
day: this said it covered the whole card). Another program taking or freeing graphics memory during a
model's turn doesn't change it while the card has room, but once the card is nearly full it does, and
the figure reads too high (see "The batch size sees other programs' graphics memory" below). Windows
has a per-program counter, `\GPU Process Memory(*)\Dedicated Usage`, which this doesn't use. A rise
shorter than 20 ms can be missed.
It covers the speech model and its voice detection only: the Benchmark loads no word-timing or
speaker model, so a full transcription can need more. When free graphics memory is short the app
lowers the batch size (16 by default), and the same model then reads lower.

**Changed in review, after the numbers below were taken.** (1) The worker's version gave each test
its own figure, starting again from the load's rise; but memory the speech engine keeps after the
English test stays in use, so it counted in the Portuguese figure (150 to 280 MB higher, below).
Now one figure per model, the most across its load and all its tests. (2) The figures were in MiB
while the page shows them like the Models page's decimal sizes ("4.4 GB" for 4,352 MiB); now MB of
1,000,000 bytes, so the same use reads about 5% higher than the MiB figures below.

**CLI and MCP.** `get_benchmark` (and `run_benchmark` with wait) gives `gpu_mb` in each result,
between `speed_x` and `wer` in the stored row; it is null for runs kept before this change (filled
in when a history file is read, nothing rewritten on disk) and without a CUDA card. Every other
field and answer is unchanged. Both tool descriptions and the README say what it is.

**Numbers.** Own server on its own port with its own folders, the 17 downloaded models read where
they are, Hugging Face offline, no download, cancel or remove request sent (set-up A). The built-in
test was the sentence read by the Windows voice (about 12 s; no recording ships in the checkout).
Card idle apart from 4.5 to 5.4 GB held by other programs. Figures from the first run (MB), the
reference measured by hand with nvidia-smi at about 4 samples a second in brackets:

| Model | gpu_mb | Reference |  | Model | gpu_mb | Reference |
|---|---|---|---|---|---|---|
| large-v3 | 4,352 | 4,911 |  | distil-large-v3.5 | 2,272 | 1,881 |
| large-v2 | 4,356 | 4,766 |  | small | 928 | 1,062 |
| CAMÕES (Portuguese test) | 4,388 | 4,370 |  | distil-medium.en | 1,376 | 958 |
| CAMÕES compressed (Portuguese test) | 2,434 | 2,603 |  | small.en | 930 | 812 |
| medium | 2,338 | 2,568 |  | base | 486 | 614 |
| large-v3-turbo | 2,400 | 2,470 |  | tiny | 336 | 498 |
| distil-large-v3 | 2,274 | 2,332 |  | distil-small.en | 736 | 454 |
| medium.en | 2,308 | 2,294 |  | base.en | 484 | 401 |
|  |  |  |  | tiny.en | 322 | 97 (under-read) |

large-v3-turbo, distil-large-v3, medium.en and both CAMÕES models are within 7% of the
reference; large-v3, large-v2 and medium read 9 to 11% lower, and small, base and tiny 13 to 33%
lower; distil-large-v3.5, distil-medium.en, distil-small.en, small.en and base.en read higher (by
15 to 62%), and tiny.en, which the reference under-read, too. A second run gave the same figures
within 85 MB for the nine models compared (tiny, tiny.en, base, base.en, small, small.en,
distil-small.en, medium, large-v3). Not explained: the reference figure's baseline isn't known exactly, and
the speech library keeps some freed memory in its own cache between models. The Portuguese test's
figures are 150 to 280 MB above the same model's English ones.

**Sampling: no difference beyond the run-to-run spread.** Two runs of all 17 models with sampling on and two with the
thread made to read only at the start, after the load and after each test (the interval set to an
hour for the check, then put back). English test, summed over the 17 models:

| | Load, s | Transcribe, s |
|---|---|---|
| Sampling on, run 1 / run 2 | 17.52 / 17.20 | 5.01 / 4.90 |
| Sampling off, run 1 / run 2 | 17.15 / 15.92 | 4.66 / 5.01 |

Per small model the two settings agree within the run-to-run spread (tiny 0.12 to 0.13 s load and
0.12 to 0.16 s transcription either way; small 0.50 to 0.55 s and 0.31 to 0.39 s). Large-v3 loaded
in 2.80 s in the last run against 3.13 to 3.22 s, part of its lower total, while another
program freed about 1.9 GB of graphics memory during the sampling-off runs. With sampling off the
figures read up to 240 MB lower (medium 110 to 150 MB, large-v3 210 to 240 MB, tiny the same):
the rise the thread catches between the start and end readings.

**Checked.** 715 tests pass (711 before). New in `test_benchmark.py`: each row's `gpu_mb` is the
peak above the reading before the load, including a 0.15 s rise during the transcription; null
without a card; the thread reads 10 or more times a second; a history file without the field reads
with it null (never 0). `test_actions.py` checks the field through `run-benchmark --wait --json`.
Over MCP (`mcp_server.py` against the test server, official client): 33 tools, `gpu_mb` in the
`get_benchmark` and `run_benchmark` descriptions, the new run with figures and an old-format run
with null in every row. In headless, muted Opera: the column with "322 MB", "1.4 GB" and so on for
the new run and a dash for the old one, the sort by it, its tooltip, and the page width at 1280,
760 and 700 px.

After the review changes: new test `test_a_model_with_two_tests_has_one_figure_the_most_it_used` (fails on the
per-test version, passes now); 716 tests pass. The page and the figures in MB were not run again on
the card after the change.

**Not checked:** a recording of the person's own in the Benchmark on the card (the test above covers
it without one). A run with another program taking memory mid-run was checked later the same day
(see below): the figure leaves it out while the card has room.
At 700 px and narrower the table was already wider than the window before this change (695 px);
with the column it is 716 px.

## Remove filler words, optional, with a list per language (2026-12-05)

**What was built:** a **Remove filler words** setting (Models tab, under the speech models, off by
default) that leaves filler words out of the three editors and every export (the page's Export,
Export into a folder, Batch files, and the CLI / MCP `export`), for every speech model. It is
non-destructive: the stored transcript (text and word timings) keeps every word, so turning the
setting off, or taking a word off its list, brings them back. Each language has an editable list
(buttons to take a word off, a box to add one, **Back to the default list**); an amber line under
the box, shown while a word is typed, says it will be removed everywhere it appears, even where it
is real content. The rules are in `backend/app/fillers.py`, with a copy in `frontend/app.js` that
the tests run in Node on the same cases. CLI / MCP: `get-filler-words`, `set-remove-fillers`,
`set-filler-words`, and `--raw` on `get-transcript`, `edit-lines` and `export`.

**Default lists, and why:** only hesitation sounds that are never a word, matched as whole words
in any case.
- English: um, umm, uh, uhh, uhm, er, erm, hm, hmm (the five asked for, plus the spellings Whisper
  and verbatim models also write). "ah" is left out (a reaction: "Ah, I see"), as are "eh"
  (Canadian "eh?"), "oh", "mm" and "mm-hmm" (agreement).
- Spanish: em, ehm. "eh" is left out (a tag question, "¿vale, eh?"), and so are "este", "pues", "o sea".
- Portuguese (pt-PT and pt-BR share it): ãh, ahn, hum. "hã" is left out (it means "what?"), and so
  are "tipo" and "né".
- French: euh, heu, euhm, hum. "ben", "bah" and "bon" are left out (words, or attitude).
- German: äh, ähm, öh, öhm, hmm. "hm" is left out (also "hm?" for "what?"), and so are "also" and "na".
- "hum" (Portuguese, French) and "hmm" (English, German) are the thinking sound; they are the
  closest to carrying meaning and are on the lists because "hmm" was asked for in English.
- A word written in capitals stays: "er" would otherwise remove "ER" (emergency room). This is
  the one exception to "case-insensitive".

**How the text is tidied:** "Um, we went" becomes "We went" (a capitalized filler at the start of a
sentence hands its capital on); "we, uh, went" becomes "we went" (commas on both sides go with it);
"We went home, um." becomes "We went home." (a filler ending a sentence hands its full stop to the
word before); "We went home, uh" becomes "We went home"; an opening quote before a filler moves to
the next word. Spacing is kept, with no double spaces where a word went; a line break is kept.
Words inside other words ("uh-huh", "umbrella") are never touched. Known limit: the comma rule
can't tell a list from a pause, so "apples, um, oranges" becomes "apples oranges".

**Choices:**
- *Editing with the setting on (page and `edit_lines`):* the text box shows the line without its
  filler words, and what you type is stored with the hidden words kept where they were, next to the
  words you kept ("We went home" edited to "We went home early" stores "Um, we went home early").
  So an edit never loses a hidden word, and never brings one back into view. A word you change or
  delete takes its neighbouring hidden filler words to just before what replaced it; those of a line
  that held nothing else go first. A filler word you type is stored, and shows only with the
  setting off. One edge: a comma you type right before a hidden filler is hidden with it by the
  comma rule (it stays stored). `edit_lines --raw` stores the text exactly as given.
- *A line that held only filler words:* left out of exports (an empty subtitle or "Name: " line is
  noise). In the editor and in `get_transcript` it stays, with empty text, so line numbers still
  match `edit_lines`. A line that was empty already (one added with "+") is exported as before.
- *Line times:* in exports and `get_transcript`, a line that started or ended with a filler starts
  or ends at its first or last remaining word, so the word timings stay consistent (a line whose
  times were changed by hand keeps them). The editor's Start and End boxes keep showing the stored
  times, so they can differ from the export by the length of that word.
- *Which list a line uses:* the language its own track was transcribed in, as the transcript
  records it (with Auto-detect, the language it chose for that track; pt-PT and pt-BR use the
  Portuguese list). With files joined, that is its speaker's track in the file its start falls in
  (see "Changed after review"). A track that mixes languages uses its one recorded language's list.
  Where that can't be told (a speaker name no track has, or an SRT / TXT / CSV from elsewhere), only
  words on the lists of all the transcript's languages are used, or of all of "Languages I use" when it
  records none; with neither, nothing is removed. Never a union of lists: Spanish "em" is the
  Portuguese word "in", and English "er" is the German "he".
- *CLI / MCP shapes:* nothing new is added to `list_models`, `status` or any other answer. With the
  setting off nothing changes at all (the existing tests pass; the one test file changed,
  `test_models_poll.py`, only gets a stand-in for `fillersFromModels`, which the Models refresh now
  calls). With it on, a caller of
  `get-transcript` sees the same keys, each line's `text` without the filler words, `start` / `end`
  moved to the first / last remaining word where a filler began or ended the line, and an empty
  `text` for a line that held only filler words; `--raw` gives the stored text.

**What was checked:** `backend/tests/test_fillers.py` (14 tests): the tidy rules on 20 lines; the
edit round trip on 11 cases (what is stored, and that it shows as typed); a line's words, times and
safe cut times; which list a line uses (own language, variant, renamed speaker, mixed languages,
"Languages I use", nothing known, Spanish "em" kept from Portuguese); the page's copy in Node giving
the same text, stored text and lists; `get_transcript`, `edit_lines` and `export` off (as before)
and on, and with `--raw`; the page's export route; a Batch run writing its files without them; the
new commands through the CLI with `--json`; `list_models` keeping its keys. Full suite without the
GPU, after merging main: 728 passed. In the browser (Opera, own server on port 8786, a test transcript in Edit
Transcript): turning it on hid "Um," and "uh," in the text boxes and left the "Uh."-only line empty;
typing on the end of a line stored the hidden "Um," with the edit; the export through the server
left out the filler-only line and started the first line at its first remaining word; adding "so"
showed the amber line and the reset button; "you know" was refused in red beside the list; at 760 px
the controls wrap cleanly; turning it off showed every word again, the edit included.

**Changed after review:**
- *Which list a line uses (fixed):* two tracks with one speaker name used the first track's list for
  every line, so with files joined and Auto-detect choosing English and then German, German lines
  lost "er" ("he"). A line now finds its own track from the transcript's files (`sources`: each file
  starts where the one before ends, its selected tracks paired in order with `languages`) by its
  speaker and its start time. Renames by `edit-lines` already updated the tracks' names, and the
  page's **Rename globally** now does too, so a renamed speaker keeps its list (in a transcript with
  no files recorded, see the second review below). Changing one line's
  speaker moves it to that speaker's list. The fallback rule is now used only where the track can't
  be told: a speaker name no track has, two tracks of one name in one file in different languages,
  or no files recorded.
- *Safe cut times (fixed):* where a filler word started or ended a line, `start` / `end` moved but
  `safe_start` / `safe_end` didn't, so a Safe cut export still began before the "um". That side's
  safe cut time now moves to the middle of the gap between the removed word and the remaining word,
  at most 0.2 s from the word (the merge's own safe cut reach). By the word timings that is never
  inside the filler word, and it lies inside the stretch the line already covered, so it cuts into
  no other speaker's line that the old time didn't. Its `unsafe_cut_start` / `unsafe_cut_end` flag,
  which was about the old time, goes. A line without safe cut times gets none. Lines without word
  timings (SRT / TXT / CSV imports, word timing off) and lines retimed by hand keep all their times.
  A line widened to cover a number is not an exception: the number's word moves with the edge, so
  only a filler word at the other edge moves that edge.
- *`edit-lines` with a rename and a text edit in one call (fixed):* the rename came first, so the
  text was matched against the renamed line's list (none, in a transcript of two languages) and
  replaced the stored text, losing the hidden filler words. The list is now taken before the rename:
  the one `get-transcript` showed. The page has no such order problem: a text box keeps the list it
  was drawn with until the table is drawn again or the line's speaker changes (second review below).
- *Wording:* `edit-lines` help says what get_transcript shows after an edit (a typed filler word is
  hidden, a comma just before a hidden filler word may be hidden, a capital comes back) instead of
  "saved as you wrote it". `transcribe --out` and `run-batch` help and the README say their files
  leave out filler words too and that they have no `--raw` (export the result with `--raw`): adding
  `--raw` to `run-batch` would mean carrying it through the batch's stored run settings. The Models
  tab's note no longer says the commas around a filler word always go ("a, um b" shows "a, b"). The
  Show control says what is shown doesn't change what Export writes, instead of "Export writes every
  line". The Export summary's **Lines** counts only the lines written, and a new **Filler words** row
  says "kept", "left out", or how many filler-only lines are left out. The README example adds
  "ah" (not on the default list) instead of "erm".
- *Also in the README and on the Models tab:* exported and Batch files, JSON included, don't contain
  the removed words, so turning the setting off can't bring them back there. An open page now
  picks up a change to the setting or the lists made from the CLI or MCP when its window is next
  focused (one small request on each focus).
- *Checked:* 4 new tests and 2 changed ones in `test_fillers.py`, all failing on the code before
  the fix: a German line of a joined transcript keeps "Er" (also renamed, and the fallback cases);
  the page's copy gives the same lists in Node; the safe cut times of a moved edge (gap, 0.2 s
  reach, touching words, none made up); a Safe cut TXT export starting at 1.35 s rather than 0.9 s;
  rename plus text in one `edit-lines` call keeping "Um,". In the browser (Opera, own server on
  port 8788, a joined English and German transcript in Edit Transcript): "Er kommt, äh, morgen"
  shows "Er kommt morgen", also after Rename globally; "a, um b" shows "a, b"; the Export summary
  says Lines 3 (not 4) and "left out, with 1 line that held nothing else"; the Show control's new
  text; the server's Safe cut TXT starts the first line at 1.35 s; turning the setting off from
  outside and focusing the window showed every word again. Full suite without the GPU, after
  merging main: 737 passed.

**Changed after the second review:**
- *A name no track has (fixed):* a line looked its speaker up in the recorded languages
  (`languages`) when no track had that name. A rename doesn't change those in older files, so after
  renaming Alice to Carol, a line given the name "Alice" again still got Alice's list. Now the
  recorded languages are used only when the transcript records no files (a Label Track result, an
  older transcript). Otherwise a name no track has gets the fallback rule, as the README and
  `get_filler_words` say.
- *Renaming in a transcript with no files (fixed):* a Label Track result records no files, so a
  rename had no track to change and the renamed speaker fell back to the words every language
  shares. **Rename globally**, a track's name changed on Transcribe & Merge, and `edit-lines` with a
  rename now rename the speaker's recorded language too, so the speaker keeps its list. The page's
  two renames share one function (`renameSpeaker`).
- *Text boxes after turning the setting on or off (fixed):* the switch is on the Models tab, so the
  editors were drawn again while hidden, and a long line's box stayed one line tall when you went
  back. A box drawn while hidden is now sized when its tab is shown.
- *A window focus (fixed):* each focus drew the list's word buttons and language dropdown again,
  even with nothing changed, which could swallow a first click on a word's × button. They are now
  drawn again only when the setting or a list changed. A refused save of the switch still puts it
  back to the setting in force.
- *Safe cut note (fixed):* `export --safe-cut` said "N of M lines have no safe cut times" counting
  lines that held only filler words, which are not written. It now counts only the lines written.
  The page's Export summary already did.
- *Changing one line's speaker (fixed):* its text box kept the old speaker's list until the table
  was drawn again, while Export used the new one. The box now shows the line with the new
  speaker's list as soon as the speaker changes.
- *CLI / MCP:* `edit-lines` with a rename also renames the speaker in the transcript's `languages`,
  and the `export --safe-cut` note can give a smaller count (or none) with the setting on. No keys
  were added or removed. Nothing Ingest calls changed.
- *Checked:* 6 new tests in `test_fillers.py`, all failing on the code before the fix: a name a
  track had before a rename gets the fallback (in Python and in the page's copy in Node); a rename
  in a transcript with no files keeps the list (`edit-lines`, and the page's `renameSpeaker` in
  Node); the safe cut note with the setting off, on and `--raw`; a window focus with the same answer
  draws nothing. In the browser (Opera, headless and muted, own server on port 8788, a transcript
  with no files and English and German speakers in Edit Transcript), each run first on the code
  before the fix, then after:
  - The switch turned on and off from the Models tab: a long line's box was 34 px tall with 71 px
    of text before the fix, and 71 px after, both ways.
  - A window focus with nothing changed: the word buttons and dropdown options were new elements
    before the fix, and the same elements after.
  - The German line "Er kommt, äh, morgen" given the speaker "Ana" (English): the box still showed
    "Er kommt morgen" before the fix, and "Kommt, äh, morgen" (the English list) after. Back to "Bo",
    "Er kommt morgen". **Rename globally** Bo to Host kept "Er kommt morgen" (run after the fix only).
    No page errors.
  Full suite without the GPU: 743 passed. Page tag `app.js?v=98`.

**Not checked / seen:** no real transcription was run (the rules work on text and word lists, which
the tests cover). On a just-started server, the long browser script three times got a 500 from the
Models list's first request: the speech library's import of `Wav2Vec2ForCTC` failed, and the next
request worked. It didn't happen with the same requests sent from the command line, nor in three
shorter browser runs (two on `main`, one on this branch), and the code it fails in isn't touched
here, so the cause is unknown. The Models tab's next refresh loaded the list.

## The batch size sees other programs' graphics memory; the Benchmark's figure described as it is (2026-12-05)

**The finding.** A spike the same day (section S3 of the engine spike's notes) found that on this
machine (3080 Ti 12 GB, Windows, driver 621.47) PyTorch's free-memory reading,
`torch.cuda.mem_get_info()`, counts only the calling process until the card is nearly full. It also
found that running out of graphics memory raises no error: Windows moves the overflow into system
memory and the run slows down. The app picks its batch size from that reading (`transcribe._fit_batch`,
once per speech-model load), so it couldn't see LM Studio or another program holding memory, while
`Startup.bat` and the README said the app uses less when other apps hold GPU memory.

**Reproduced.** A stand-in Python process took 2 to 6 GB of graphics memory with PyTorch and touched
all of it 5 times a second, as a working program would. Own server on port 8789 with its own upload,
temp, settings, cache and history folders; large-v3 read from the downloaded models with Hugging Face
offline; a 10-minute English track (mono, 16 kHz) transcribed with word timing, three times per
server start, the cache cleared before each. Times are the job's `elapsed`; run 1 includes the
model's load. Shared memory is the highest `\GPU Adapter Memory(*)\Shared Usage` (Windows' counter,
read once a second) above its first reading: it rose 9 MiB in a minute with no run, and about 100 MiB
in a run that didn't spill.

| Code | Other program holds | Batch | Run 1 | Run 2 | Run 3 | Shared memory | Card peak |
|---|---|---|---|---|---|---|---|
| Before | nothing | 14 | 31.0 s | 13.6 s | not run | not read | not read |
| Before | 3 GB, in use | 14 | 248.3 s | 28.0 s | 41.3 s | +937 MiB (spilled) | 12,009 MiB |
| After | nothing | 15 | 26.8 s | 14.0 s | 13.3 s | +125 MiB | 10,049 MiB |
| After | 3 GB, in use | 6 | 28.5 s | 15.5 s | 15.4 s | +86 MiB | 10,969 MiB |

- Before the fix with 3 GB held, the run was 2 to 3 times slower (run 1, with the load, 248 s against 31 s) and Windows moved
  0.9 GB into system memory. After it, the batch drops to 6 and the run is 14% slower than on a free
  card, with no spill.
- On a free card the fix picked 15 where the old code picked 14: at that start the desktop and
  other programs held 1.0 GB against 1.2 GB at the earlier one, and the whole-card reading follows
  that, where PyTorch's doesn't. 15 ran as fast as 14 and didn't spill (peak 10.0 of 12 GB). At the
  1.2 GB the first reading saw, the new code gives 14, the same as before.
- A stand-in that held memory without touching it didn't slow the old code: Windows moves an idle
  program's memory out instead (2 GB: batch 14, 26.9 and 17.9 s; 3 GB: batch 14, 30.8 and 13.6 s).
  A program at work, like LM Studio answering, keeps its memory on the card.
- The two readings side by side, large-v3 loaded in a script (GB free, PyTorch against nvidia-smi):
  nothing held 7.60 against 7.32; 2 GB held 7.60 against 4.93; 4 GB held 2.91 against 2.55; 6 GB held
  3.18 against 0.73. So PyTorch starts to count other programs somewhere between 7.6 and 9.9 GB of the
  card in use, and at 4 and 6 GB held the old code already picked a small batch (1 and 2).

**What changed.** `_fit_batch` takes the whole card's free memory from one call,
`nvidia-smi --id=GPU-<uuid> --query-gpu=memory.used,memory.total` (`transcribe._card_free_gb`, the
card picked by PyTorch's device UUID), 41 to 45 ms once per model load. NVML from Python (`pynvml`)
isn't installed in the app's `.venv`, so this adds no dependency. The margin went from 0.9 to 0.6 GB:
the 0.3 GB it kept for the desktop and other programs is now inside the reading (on the free card
nvidia-smi read 0.28 GB less free than PyTorch), and the other 0.6 GB is the speech model's growth on
its first run, as before. Where nvidia-smi can't be read (missing, an error, no answer within 10 s, or
an answer that isn't two numbers), PyTorch's reading less 0.3 GB stands in, which gives the old batch
sizes. `mem_get_info` stays in the Benchmark, and `torch.cuda.memory_allocated` for the word-timing
model's reserve, where the server's own use is what counts. Like before, the batch size is read once
per model load, so a program that takes memory mid-run is seen at the next load.

**The Benchmark's GPU memory figure.** The section above (and the README, the `get_benchmark`
description and the column's tooltip) said it covered the whole card, other programs included.
Measured through `benchmark.run` itself, with a stand-in that took memory right after the model's
first reading and held it through the model's turn (the built-in English test):

| Model | Nothing held | 2 GB | 3 GB | 4 GB | 6 GB |
|---|---|---|---|---|---|
| small | 956, 956 MB | 956, 956 MB | | | |
| large-v3 | 4,547 MB | 4,513 MB | 4,547 MB | 9,388 MB | 10,144 MB |

With 2 or 3 GB held (the card at up to about 9 of 12 GB) the figure is the server's own; with 4 GB
(about 9.7 GB in use) it counts the other program and reads twice as high. With 6 GB held, large-v3's
test also took 10.5 s instead of 0.8 s (spilled). The method stays; the texts now say what it measures:
the docstrings of `_card_used_mb` and `_PeakMemory` and a comment in `benchmark.py`, the `get_benchmark`
description in `actions.py` (also the MCP tool's and `get-benchmark --help`), the README's GPU memory
paragraph, the column's tooltip (`GPU_HELP`, page tag `app.js?v=99`) and the section above (its Limits
and Not checked). The batch-size sentences in `Startup.bat` and the README were left as they are: they
are true now.

**CLI and MCP.** No answer changes shape or meaning. `get_benchmark`'s description text changed;
`gpu_mb` is measured as before. `release-gpu`'s `gpu_memory_mb_before` and `gpu_memory_mb_after` and
`status`'s `gpu_memory_mb` are untouched (they read the per-process Windows counter). With another
program holding memory, `transcribe`, `run_batch` and `run_benchmark` now run at a smaller batch
size, so they are a little slower than on a free card instead of several times slower.

**Checked.** New tests in `test_pipeline.py` (they fail on the old code): the batch comes from the
whole-card reading (14 on a free card, 5 with 3 GB held that PyTorch doesn't see, never above the
cap or below 1, a loaded word-timing model already counted); without it, PyTorch's reading less
0.3 GB (14 for 7.6 GB free), and the cap without CUDA; the reading asks nvidia-smi about this card
and gives none when nvidia-smi is missing, times out or answers `[N/A]`. Whole GPU-free suite: 745 pass (743
before), exit code 0. In headless Opera (no Chrome on this machine)
the page loads `app.js?v=99` and its tooltip text is the new one; this server's history had no
Benchmark run, so the hover over a table wasn't shown.

**Not checked:** LM Studio itself (the stand-in is a PyTorch process, LM Studio uses its own engine);
another card, driver or Linux, where PyTorch's reading may already see the whole card (the fix reads
the whole card either way); a machine with two NVIDIA cards (the UUID picks the one the app uses, not
tried); how much a desktop that grows by more than the margin mid-run costs.

## Speech models beside Whisper: catalogue and downloads (2026-12-05)

This is the first piece of the build that adds 12 speech models run by other engines. Each can now be
listed, downloaded (with Cancel and resume), and removed from the CLI and the MCP server. None can be
put in use yet, and the Models page doesn't show them yet: running them and their page rows are later
pieces.

**The catalogue.** `modelstore.ENGINE_MODELS` holds the 12 models under ids `speech:<key>` (kind
`speech`): Parakeet Ultra, Cohere Transcribe, Canary 1B v2, Canary 180M Flash, Voxtral Mini 3B,
Voxtral Realtime 4B, Qwen3-ASR 1.7B and 0.6B, Granite Speech 4.1 2B and Phonon-2.5 (several
languages), and Canary-Qwen 2.5B and Parakeet Unified English 0.6B (English only). Each entry has its
label, engine (`transcribe.cpp`, or `phonon` for Phonon-2.5), Hugging Face repo, file, pinned revision,
size, language codes, whether it must be told the language, accuracy and speed words, maker, licence,
licence link and a credit line. The revisions are the commits the try-out tested. The language lists
are the engine's own lists cut to the codes the app knows (Qwen3's Filipino is not one). Granite's
list leaves out Portuguese, and Canary 180M Flash lists only English, German, Spanish and French. Its
accuracy text says it can drop stretches of busy, overlapping meeting speech. The accuracy and speed
words are rough tiers from the try-out's language round, like Whisper's.

**Downloads.** The 11 GGUF models use the existing machinery with one change: the download asks for
the pinned revision (`revision` in the download spec), and a model counts as downloaded only when
the file is in the Hugging Face cache at that revision. Phonon-2.5 downloads through its own package
(`fermion-research`), run inside the same download process as a new kind of download, so Cancel, the
progress line, stall restarts and resuming work as for the others. The package checks the file
against its own pinned SHA-256 and unpacks it. It downloads into a `fermion` folder beside the Hugging
Face cache, on the same drive as the free space the page shows. The downloaded archive is deleted
once unpacked: the unpacked folder (178 MB) is what loads. Remove deletes both folders. The package
checks the sound devices before a download; the app skips that check for the download only.

**Setting and Use.** Settings gain `speech_model` beside `whisper_model`: the chosen model's id when
it isn't Whisper, cleared when a Whisper model is chosen. Nothing can set it yet: Use on a `speech:`
model is refused with "… can't be put in use yet: running speech models beside Whisper is not
available yet", so no transcription, Ingest's included, can use one by mistake. The model in use
can't be removed, as before.

**Packages.** New `backend/requirements-phonon.txt`: `fermion-research==0.2.15` and `zstandard`,
installed with `pip install --no-deps -r backend/requirements-phonon.txt`. The package asks for
transformers 5, but the app keeps transformers 4.57.6, which Phonon works with. transformers must stay
installed, since Phonon refuses to load without it. A test imports both.

**CLI and MCP.** `list-models` / `list_models` lists the 12 with the Whisper models (`speech`, the
default kind), and its count ("N of M downloaded") includes them. Each speech model gains `engine`,
`languages`, `english_only`, `needs_language` and `credit` (for a Whisper model: `faster-whisper`,
null, its English-only flag, false and null). The top-level fields, Ingest's `my_languages` and
`auto_portuguese` among them, are unchanged; word-timing models are unchanged. `download-model`,
`cancel-download`, `remove-model` and `use-model` take `speech:<key>` ids; their descriptions give an
example. The page leaves the new entries out of its lists (`app.js?v=101`; piece A, merged the same day, took `v=100`).

**Checked.** New `test_speech_models.py` (17 tests): ids and catalogue, the pinned revisions and sizes
against the try-out's records, Phonon's names against its package, the install check (another
revision doesn't count; Phonon needs a complete unpack), the download plan (one file, the pinned
revision; Phonon in the `fermion` folder), the download process passing the revision and running the
package, Remove, the setting, the Use refusal, the remove guard, and the list's shape.

Real downloads through `DownloadManager`, into a test cache of their own (`HF_HUB_CACHE` pointed into
the worktree, deleted afterwards):

| Model | Canceled at | Kept after Cancel | Resume started from | Result |
|---|---|---|---|---|
| Canary 180M Flash (218.4 MB) | 57% | 125.8 MB | 125.8 MB | done, counts as downloaded at its pinned revision |
| Phonon-2.5 (156.2 MB) | 26% | 42.0 MB | 42.0 MB | done; unpacked (170 MiB), download folder deleted |

An earlier attempt at Canary was stopped mid-download (its process ended); the next run picked up its
115.3 MB. Remove then deleted both models, and neither counted as downloaded or partial afterwards.
Hugging Face answered at 0.09 to 10 MB/s during the runs, so the times say nothing about the app.

**Hugging Face unreachable, the app not in offline mode** (a proxy that refuses every connection,
for the test process only): the install check answered in at most 0.35 s, with both downloaded
models counted as downloaded; the model list answered in 0.01 s (the first call in a process takes
9 to 31 s to load WhisperX, with or without a network); a download failed after 2.0 s with "couldn't
reach the download server: …" and nothing written.

## The Models page lists the speech models beside Whisper (2026-12-05)

The Speech models tab now shows the 12 models run by other engines, in two groups below the Whisper
groups: "Other engines · several languages" and "Other engines · English only". Each row works like
a Whisper row: the name is green once downloaded, then the size and Download, Cancel, Resume, Remove
and Use. The line beside the name reads accuracy · speed · N languages (the languages' names on
hover; none for the English-only group), and Phonon-2.5's adds "runs on the processor". A second,
smaller line gives the credit ("NVIDIA · CC BY 4.0 · 8-bit conversion by handy-computer"), with the
licence's name a link to the licence. Use on these rows gets the server's answer for now ("… can't be
put in use yet …"), shown in red under the row like any other refused button.

The tab's count and Download all cover all 29 speech models ("N of 29 downloaded"); the confirm box
gives the total size and the free space, as before.

Two language notes appear once a model beside Whisper is in use (not possible until runs can use
them): in the language dropdowns, a language it doesn't cover shows in the warning colour with "· uses
Whisper large-v3" after its name (and large-v3's size, if it isn't downloaded); under **Languages I
use**, such a language's button shows in the warning colour, with a line under the list: "Cohere
Transcribe doesn't cover Swedish; Swedish recordings use Whisper large-v3." European Portuguese never
gets the note (it always runs on CAMÕES), and neither does Portuguese in Languages I use when
Auto-detect treats Portuguese as Portugal's. Page tags `app.js?v=102`, `styles.css?v=55`.

**Checked.** New `test_models_engine_rows.py` (8 tests, in Node): the two groups and their order,
which languages four models don't cover (pt-PT and Auto-detect never), nothing with a Whisper model in
use, and the line's wording for one, two and three languages. Headless, muted Opera at 1280, 760 and
700 px on this worktree's own server, the model list given stand-in downloads (no real download ran):
a download running in a Whisper group and in each new group (one queued), a part-downloaded row with
Resume, downloaded rows with Use; no page wider than the window, the credit link to the licence, the
language names on hover. Use on Canary 180M Flash showed the server's refusal under its row. Download
all read "Download all (7 models · 18.8 GB)" and its confirm box "Download 7 models, 18.8 GB in
total? 56.2 GB free on disk …" (canceled). With Cohere Transcribe given as the model in use and
English, Swedish, Finnish and Portuguese as the languages used: Swedish and Finnish in the warning
colour with the line under them; Norwegian, Swedish and Danish marked in the dropdowns. The fresh
server's first model list answered without an error.

## 2026-12-05: Benchmark GPU memory reads the server process's own counter

**What changed.** The Benchmark's **GPU memory** figure (`gpu_mb`) no longer reads the whole card's used
memory with `torch.cuda.mem_get_info()`. That reading counted only the server until the card was nearly
full, then counted other programs too (large-v3: 4,547 MB normally, 9,388 MB with another program
holding 4 GB). It now reads Windows' "GPU Process Memory" counter for the server process, which runs
the model (`transcribe.gpu_memory_mb()`, in MiB, converted to MB of 1,000,000 bytes). One definition
for every row: how far that process's memory rises above its level just before the model loads, at
its peak during load and transcription. `benchmark._card_used_mb` became `_process_used_mb`; the
sampling thread (`_PeakMemory`, 50 reads a second) stays. Without CUDA the figure is still null.

**Older runs.** Runs kept before this change keep their numbers, but they used the whole-card reading
and are not directly comparable. The `get_benchmark` description in `actions.py` (also the MCP tool
and `get-benchmark --help`), the README's GPU memory paragraph and the column's tooltip (`GPU_HELP`,
page tag `app.js?v=100`) say so.

**CLI and MCP.** `gpu_mb` keeps its name and shape; only its description changed.

**Checked.** One counter read costs about 0.06 to 0.07 ms (median of 200, 0.18 ms at most) in a
process holding about 4.5 GB on the card, against a 20 ms sampling interval; the first read takes
about 0.6 s and happens before the timed load starts. New tests in `test_benchmark.py`: the
reading is the process counter converted to MB and never asks `mem_get_info`; null without CUDA.
On the card (RTX 3080 Ti, Whisper large-v3 only, built-in English test, run in its own process
through `benchmark.run`, so nothing went into the History): 4,547 MB on a quiet card (1.6 GB held by
desktop programs), and 4,547 MB again while a separate PyTorch process held 4 GB (5.4 GB in use
before the model loaded). The old reading gave 9,388 MB in that second case. Timings were about the
same (load 3.4 s and 3.3 s, transcribe 0.77 s and 0.76 s) but are rough: other test runs were
loading the processor. Whole suite: 747 pass, exit code 0.

**Not checked:** engine models (a separate worker process, piece B of the plan); a run through the
page or the server's `run_benchmark`, which use the same `benchmark.run`; LM Studio itself as the
other program (the stand-in was a PyTorch process).

## Engine worker for the speech models beside Whisper (2026-12-05)

The 12 speech models beside Whisper can now run, in a worker process of their own. Nothing in a
transcription uses them yet: the pipeline, Use and Benchmark are later pieces, and Use on a
`speech:` model is still refused.

**The worker.** `backend/app/engine_worker.py` runs one model: a GGUF file through `transcribe-cpp`
on the graphics card (Vulkan), or Phonon-2.5 through its package on the processor. It takes one JSON
line per command on stdin and answers with one JSON line on stdout: `load`, `run` (the pieces'
16 kHz float32 samples follow the command, raw), `memory` and `close`. It reports its own process id
and graphics memory, because on Windows the id `Popen` gives belongs to the venv's launcher. It
exits as soon as stdin closes, even mid-run, so it never outlives the server. Stdin is read through a
private copy, because importing numpy hung while another thread waited on the real stdin pipe.

**`backend/app/engines.py`.** `EngineModel(key)` starts the worker, loads the model from the app's
download (the GGUF at its pinned revision, or Phonon's unpacked folder), and
`transcribe(pieces, language, batch)` returns WhisperX's shape: `{"segments": [{"text", "start",
"end"}], "language"}`. When the engine stops a piece short (a repetition or length stop), the piece
keeps the text written so far, and the result lists it under `engine_errors`. English-only models and
Phonon get no language. One worker runs one model: `engines.load_model` ends the worker before
starting one for another model, and `engines.unload` ends it. The engine's own `close()` kept about
2 GB on the card after a model change in the spike, while ending the process frees it all.
`cancel()` ends the worker at once from any thread, and the run in progress stops as canceled. A
worker that dies mid-run gives "the speech engine stopped unexpectedly (exit code N)" with its last
error line.

**Graphics memory.** The catalogue now holds each model's measured peak at batch 1, 4 and 8
(`gpu_peak_mib`, from the spike's S4 table). Before the worker starts, the largest batch (8, 4 or
1) is picked whose need fits the whole card's free memory (`transcribe._card_free_gb`, from
nvidia-smi). The need at a batch size is the highest peak at that size or smaller, plus 0.6 GB, plus
1.3 GB kept for word timing. When even batch 1 doesn't fit, nothing starts and the error is "<model>
needs about X GB free on the graphics card, Y GB is free; close other programs using it". Running out
of memory gives no error on this engine, only a much slower run. So while the worker lives, a watch
reads its "shared" graphics memory every 0.25 s, and past 500 MiB it ends the worker and stops the
run with the same message. Phonon runs on the processor and needs neither.

**Packages.** `requirements.txt` gains `transcribe-cpp==0.5.2` and `transcribe-cpp-native==0.5.2`
(about 54 MB of DLLs); `Docs/SETUP.md` says so.

**Checked.** New `test_engines.py` (25 tests, with a stand-in engine and no card): the protocol,
the WhisperX shape, language rules, partial text, cancel (worker gone within a second), a worker
dying mid-run, a load failure, exit when stdin closes mid-run, a model change ending the worker
before, the spill watch ending a run (and leaving 110 MiB alone), Phonon without fitting or watch,
and batch fitting with its message.

On the card (RTX 3080 Ti, about 1.5 GB held by desktop programs, LM Studio closed), each model loaded
from the try-out's files, 2 public pieces per listed language (VoxPopuli for en, es, fr and de;
parliament speech for pt), compared with the language round's text:

| Model | Languages | Same text | Load (s) | After load (MiB) | Peak (MiB) | Shared peak (MiB) |
|---|---|---|---:|---:|---:|---:|
| Parakeet Ultra | en, es, fr, de, pt | 9 of 10 | 0.8 | 715 | 885 | 22 |
| Canary-Qwen 2.5B | en | 2 of 2 | 2.7 | 3,280 | 3,773 | 37 |
| Cohere Transcribe | en, es, fr, de, pt | 10 of 10 | 2.1 | 2,309 | 2,628 | 44 |
| Voxtral Realtime 4B | en, es, fr, de, pt | 10 of 10 | 4.4 | 4,723 | 5,539 | 66 |
| Canary 1B v2 | en, es, fr, de, pt | 10 of 10 | 1.1 | 1,100 | 1,517 | 36 |
| Parakeet Unified English 0.6B | en | 2 of 2 | 0.9 | 707 | 707 | 17 |
| Voxtral Mini 3B | en, es, fr, de, pt | 8 of 10 | 4.6 | 5,302 | 5,981 | 75 |
| Qwen3-ASR 1.7B | en, es, fr, de, pt | 9 of 10 | 2.1 | 2,312 | 4,328 | 44 |
| Qwen3-ASR 0.6B | en, es, fr, de, pt | 10 of 10 | 1.0 | 1,039 | 1,655 | 35 |
| Granite Speech 4.1 2B | en, es, fr, de | 6 of 8 | 2.4 | 2,448 | 3,327 | 62 |
| Canary 180M Flash | en, es, fr, de | 8 of 8 | 0.4 | 218 | 591 | 23 |
| Phonon-2.5 (processor) | en, es, fr, de, pt | 10 of 10 | 4.1 | 0 | 0 | 0 |

- 94 of 100 pieces are word for word the same. The 6 others are each set's first piece, which ran
  in a batch of 2 here and of 8 in the language round. Five differ only in punctuation or a word or
  two (Parakeet Ultra "y" for "hoy"; Qwen3-ASR 1.7B "ese" for "este", twice). Granite's French piece ends differently ("en mettant en péril
  l'union européenne" against "à savoir en les introduisant dans le cadre de la libre circulation
  des personnes"). No piece was cut short.
- Memory: the worker reads 0 MiB until a model loads (the spike's 220 MiB was measured in a process
  that also ran CUDA). After each worker ended, its counter read 0 and the card was back to
  1,480 to 1,519 MiB.
- Qwen3-ASR 1.7B peaked at 4,328 MiB at batch 2, a size the spike didn't measure: 392 MiB above its
  highest measured peak, and 11 MiB above its need before the word-timing room with the margin
  then at 0.4 GB. The margin is now 0.6 GB, because a track's last group can be any size from 1 to 7.
  The figures below were measured with 0.4 GB; with 0.6 GB, Parakeet Ultra's message says 2.8 GB.
- Two models in a row (`engines.load_model`, 8 English pieces each): Parakeet Ultra took 715 MiB
  after load and peaked at 1,318 MiB; Voxtral Mini 3B 5,302 and 6,867; Parakeet Ultra again 715 and
  1,318, the same as the first time. (In one process, the spike saw Parakeet Ultra peak at 3,655 MiB
  after Voxtral.) The card read 1,480 MiB before and 1,476 MiB after the unload.
- Spill watch, with a PyTorch process filling the card: with 0.6 GB free, Parakeet Ultra was refused
  before starting ("needs about 2.6 GB free on the graphics card, 0.6 GB is free"). With fitting
  skipped (batch 8), the worker's shared memory reached 813 MiB, and the run stopped after 3.0 s
  with "Parakeet Ultra needs about 2.6 GB free on the graphics card, 0.8 GB is free; close other
  programs using it". In an earlier run, the watch ended the worker while the model was still
  loading (525 MiB shared). With 1.1 GB free, the shared memory reached only 309 MiB and the run
  finished. The card went back to its starting level each time (1,049 MiB at the end, against
  1,130 before). The first card runs found one bug: the run's message could be built before the
  watch had read the free memory, and said "an unknown amount is free". The run now waits for the
  watch, and the test checks it.

Whole suite after merging main: 797 pass, exit code 0.

**Not checked:** a true cold start (empty file and shader caches); batch fitting with LM Studio
itself holding memory (a PyTorch process stood in); group sizes 2, 3, 5, 6 and 7 for the models
not run here (a track's last group can be any of them).

## Speech models beside Whisper in transcriptions (2026-12-06)

Any downloaded speech model beside Whisper can now be put in use, from the page, the CLI
(`use-model speech:<key>`) or the MCP server (`use_model`), and every run then uses it: Transcribe &
Merge, Batch, Label Track and Ingest's CLI calls. Piece B's refusal is gone.

**What a track does.** WhisperX's voice detection still cuts the track into pieces of 30 s or less
(the same `Pyannote` object and options WhisperX builds, cached like the word-timing model), the
engine worker writes the text of each piece, and wav2vec2 word timing, the cache, the GPU turn and
the labels stay as they were. `transcribe.speech_plan(model in use, language)` holds the language rules
in one pure function:

- Auto-detect with a model beside Whisper in use runs on Whisper small, downloaded on first need with
  the usual progress line. `_load_model` holds one Whisper model, so a CAMÕES or large-v3 track in the
  run replaces it and the next Auto-detect track loads it again; after the run it stays loaded until
  Pause, `use_model`, `release-gpu` or another Whisper model loads. An English-only model assumes
  English, as English-only Whisper models do, and a track set to another language goes to large-v3.
- A language the model in use doesn't list goes to Whisper large-v3, and the track's progress line
  says so: "Granite Speech 4.1 2B doesn't cover Portuguese: using Whisper large-v3". Otherwise the
  line names the model writing the text ("Transcribing track 1/2 · A · French 98% · Cohere Transcribe").
- European Portuguese (`pt-PT`) uses CAMÕES whatever model is in use ("using CAMÕES for European
  Portuguese"). Plain `pt` and `pt-BR` go to the model in use when it lists Portuguese; Granite doesn't.
- A Whisper model in use behaves as before, its progress line included.

**Memory.** The worker is ended before CAMÕES or large-v3 loads in the same run, and any Whisper model
other than the small language checker is unloaded before the worker starts. `_free_models` (Pause,
`use_model`), `release_models` (`release-gpu`), a track written by a Whisper model, and a track stopped
part-way after using the worker (a cancel during the text or during the word timing after it, or an
error) end the worker. Otherwise it stays loaded after a run, as a Whisper model does. A cancel that
lands while the run waits for its turn or between tracks leaves it loaded.
`models_on_gpu()["speech"]` is true while a worker is loaded, from the moment it starts, and
`gpu_memory_mb()` adds the worker's own figure to the server's.

**Cache.** The key stays the model in use (`speech:<key>@<pinned revision>` for a model beside
Whisper), the given language or Auto-detect's steer, and the word-timing tag. The saved result records
the model that wrote the text, so a reused result still says large-v3 wrote a fallback track. A
European Portuguese track is keyed under CAMÕES, as before, whatever model is in use.

**The `model` field.** Each track's result has `model`, the id of the model that wrote its text
(`speech:parakeet-ultra`, `whisper:large-v3`, or `whisper:camoes` / `whisper:camoes-int8`, whichever
CAMÕES `portugal_model()` finds on disk). It rides through `merge.py` and Label
Track (`diarize.py`) into the transcript's `languages` entries; older transcripts leave it out.
`get_transcript` (CLI `get-transcript`) lists `tracks`: each track's `speaker`, `language` and `model`,
when the transcript records them: a track reused from a result cached before this version has `model`
null, `tracks` is left out when no track has one, and a track whose result has no language is not
listed. Label Track's progress line now keeps both notes, the language and
the model, instead of the last one only. Page tag `app.js?v=103` (its line formatting reads the model
note).

**Three fixes after the first card runs.** (1) Lightning loads a checkpoint through `inspect.stack()`, which
reads `__file__` on every module; speechbrain's lazy modules import on that read, and one needs `k2`,
which isn't installed. speechbrain means them to look absent to `inspect`, but its check expects
`/inspect.py` and Windows paths use `\`. The second voice-detection model changed the order in which
files reach `inspect`, and the first Whisper small load after an engine run failed with "Lazy import
of LazyModule(... speechbrain.integrations.k2_fsa ...) failed". A lazy module not imported yet now
has no `__file__` (`transcribe._guard_lazy_modules`, applied before the first model load). (2) A
cancel during word timing after the engine wrote the text left the worker running; it now ends. (3)
`engines.load_model` recorded the worker only once its model had loaded, so `status` read
`speech: false` and the server's memory alone for the seconds the load takes; it now records it as
soon as the worker starts.

**Checked.** New `test_engine_pipeline.py` (46 tests): every language rule, the engine branch with the
real worker on the stand-in engine, fallback, CAMÕES, the order models leave and enter the card in a
mixed run, cache keys and the cached `model`, cancel during the text, during word timing and while
waiting for the turn, every unload path, `status` during a load, the `release-gpu` route, Pause and
Resume through a job, `model` through merge, Label Track and `get_transcript`, and the lazy-module
guard. `test_batch_row_lines.py` checks the page's lines with the model note.

On the card (RTX 3080 Ti, desktop programs holding about 1.0 to 1.3 GB, LM Studio and DaVinci Resolve
closed), public VoxPopuli, CAMÕES SI and parliament pieces, a test server with its own model cache:

| Run | Model in use | Language | Model that wrote it | Words timed | Time |
|---|---|---|---|---|---:|
| Two tracks, Transcribe & Merge | Parakeet Ultra | es (given) | Parakeet Ultra | 241 of 241 | 17 s |
| Two tracks | Cohere Transcribe | Auto-detect: French 98%, 99% | Cohere Transcribe | 277 of 277 | 24 s |
| Two tracks | Phonon-2.5 | Auto-detect: German 100%, 100% | Phonon-2.5 | 100 of 100 | 9 s |
| One track | Granite Speech 4.1 2B | pt (given) | Whisper large-v3 | 164 of 164 | 8 s |
| One track | Parakeet Ultra | pt (given) | Parakeet Ultra | 196 of 196 | 6 s |

- Word timing on engine text worked in all four languages checked (es, fr, de, pt): every word timed.
- Mixed run, Granite in use, one track each, memory after each (server's and worker's own counters,
  whole card from nvidia-smi): English (Granite) server 696 MiB, worker 3,305, card 5,260; European
  Portuguese (CAMÕES) 5,448, 0, 6,745; Portuguese (large-v3) 5,496, 0, 6,763; English (Granite) 736,
  2,785, 4,586. The worker and the other Whisper models never held memory at the same time.
- Pause, Resume, Cancel and `release-gpu` mid-run (Cohere, two German tracks of 4 minutes, no word
  timing): during track 1 the worker held 2,308 MiB and `release-gpu` was refused ("a transcription is
  running"); paused, the worker was gone and the card was back at 1,617 MiB; after Resume a new worker
  held 2,213 MiB on track 2; canceled ("1 of 2 tracks transcribed, kept for a retry"), the worker was
  gone and the card read 2,008 MiB; `release-gpu` then took the server from 748 to 358 MiB and the card
  to 1,418. `use-model` to another model ended the worker each time (card 2,521 to 1,375 MiB).
- `status` polled during a run read `speech: true` and 2,308 to 4,856 MB (server plus worker) once the
  worker started; before the fix above it read the server alone while the model loaded.
- Whisper small, the language checker, was wrong once: the first Spanish track (VoxPopuli, track 1 of
  the two-track file) came out Galician 66%, twice. Parakeet Ultra doesn't list Galician, so large-v3
  wrote that track, in Galician. The second track came out Spanish 89%; French (98%, 99%) and German
  (100%) were right.
- The first Whisper small download took about 29 minutes (486 MB at about 0.3 MB/s) and the German
  word-timing download (378 MB, download.pytorch.org) stalled at about 1 MB/s; it was finished with a
  resumable download. Neither used the card.
- Ingest's calls, with Cohere Transcribe in use: `status` (0.29 s), `list-models`,
  `set-my-languages`, `set-auto-portuguese`, `add-files` (an unreadable file and a video without
  sound: `tracks: []`, exit 0), `transcribe <file> --tracks 1 --no-word-timing --language es --wait`
  and the same with Auto-detect, `get-progress`, `get-transcript`, `answer` (to a job not asking: exit
  1, "that job isn't waiting for an answer", as before), `release-gpu` twice and `shutdown`: the same
  fields and exit codes as before. `get-transcript` has `tracks` in addition, and `status`'s
  `gpu_memory_mb` now includes the worker.
- LM Studio was closed, so batch fitting beside it was not seen.

Whole suite after merging main: 843 pass, exit code 0.

**Not checked:** Whisper small's language check on more than the three files above (it called the first
Spanish file Galician); batch fitting with LM Studio holding memory (it was closed); Phonon-2.5,
Canary-Qwen and the other models not named above inside a full transcription.

## Auto-detect checks the language with Whisper large-v3 beside a speech model (2026-12-06)

With a model beside Whisper in use, Auto-detect now checks each track's language with Whisper
large-v3 instead of Whisper small (owner's decision, 2026-12-06). A tryout on public audio (163
pieces; `wm-tryout/results-detect/RESULTS.md`) found Whisper small called 17 of 43 Spanish
VoxPopuli pieces Galician and 1 Catalan, and 11 of 40 four-piece Spanish tracks Galician, including
pieces 000 to 003, very likely the track behind the Galician result in the section above. large-v3
got every Spanish, French, German and Portuguese piece right.

**What changed.** `transcribe.DETECT_MODEL` is now `FALLBACK_MODEL` (`large-v3`). A missing large-v3
downloads on first need with the usual progress line (about 3 GB), with no question first, as any
missing Whisper model in use does. The 50% rule for a guess outside "Languages I use"
(`OUTSIDE_LIST_MIN`) is unchanged.

**Memory.** large-v3 holds about 3.9 GB, too much to keep beside the engine worker, so the two never
share the card: the worker is ended before the checker loads, and `_engine_text` unloads every
Whisper model, the checker included, before the worker starts (`_drop_whisper_except` became
`_drop_whisper`). Each Auto-detect track with such a model in use therefore loads large-v3 for the
check (about 14 s) and frees it before the model starts; the next Auto-detect track ends the worker
and loads large-v3 again. A track with a language set skips the check and keeps the worker. When the
check finds a language the model in use doesn't cover, large-v3 writes the text on the model already
loaded for the check: `_load_model` gets the same arguments and returns its cached model. After a
run, the worker stays loaded as before, unless the last track was written by a Whisper model.

**Checked.** `test_engine_pipeline.py` (47 tests): the checker is large-v3, downloaded if missing and
unloaded before the worker starts; a worker left by the previous track ends before the check; a
track with a language set keeps the worker; a fallback track after Auto-detect loads large-v3 once.

On the card (RTX 3080 Ti, desktop programs holding about 1.26 GB; LM Studio open with no model
loaded, and its memory did not rise during the run), a test server with its own model cache, Parakeet
Ultra in use, Auto-detect, no "Languages I use": a two-track file built from public es-voxpopuli
pieces (track 1: pieces 000 to 003, the ones Whisper small called Galician; track 2: 004 to 007;
each joined with 2 s of silence). Both tracks came out Spanish (55% and 93%) and were written by
Parakeet Ultra, in 27 s. Memory read every 0.3 s (server's and worker's own counters, whole card
from nvidia-smi):

| Moment | Server | Worker | Card |
|---|---:|---:|---:|
| Before the run | 0 | 0 | 1,260 |
| Track 1, large-v3 loaded for the check | 4,068 | 0 | 5,298 |
| Track 1, large-v3 unloaded, before the worker starts | 312 | 0 | 1,511 |
| Track 1, worker writing the text | 712 | 1,122 | 3,017 |
| Track 2, worker ended before the check | 720 | 0 | 1,904 |
| Track 2, large-v3 loaded for the check (word-timing model still loaded) | 4,522 | 0 | 5,712 |
| Track 2, large-v3 unloaded, before the worker starts | 720 | 0 | 1,910 |
| After the run (worker and word-timing model stay loaded) | 720 | 780 | 2,689 |

large-v3 and the worker never held memory at the same time. Track 1 at 55% is less sure than
large-v3's usual guesses; it is above the 50% rule for a guess outside "Languages I use".

## The Benchmark times the speech models beside Whisper (2026-12-06)

The Benchmark now times every downloaded speech model: Whisper models and the models beside
Whisper. `POST /api/benchmark` (and `run-benchmark`, `run_benchmark`) accepts a setup with only models
beside Whisper downloaded; it still refuses with "download a speech model first" when none is.

**Which tests.** `benchmark._models_for` uses each model's `languages` from the catalogue: Granite
Speech never runs the European Portuguese test or a Portuguese recording, and Canary 180M Flash runs
only English, German, Spanish and French. Detecting the language of your own recording stays with a
Whisper model that is neither English-only nor made for one language (CAMÕES); `_can_detect` is
false for every other model. With none downloaded, the recording counts as English, as before. The
tests themselves are unchanged (owner's decision 6). Whisper models run first, then the models
beside Whisper in the catalogue's order (`benchmark.downloaded`); when your recording has no
language set, the Whisper model that detects it goes first.

**Timing.** A model beside Whisper runs in a new engine worker, after everything else is unloaded.
The worker's start is left out, as a Whisper model's first build is: `engines.load_model` now takes
`started`, called once the worker is up and just before the model loads, and the Benchmark starts
the clock and the memory reading there. `load_s` is the model loaded into the running worker plus
the voice detection set up (a Whisper model's load sets up its own). Then the model transcribes the
first 30 s of its first test once, untimed, because Vulkan builds its programs on a model's first
call; Phonon-2.5, on the processor, gets the same untimed call. Its `load_s` reads the model into the processor's memory. `transcribe_s`, `speed_x` and `wer` are as for Whisper, the voice detection included. With no
Whisper model in the run, the run's first warm-up runs the voice detection on the test instead of
loading Whisper, so the server's CUDA start-up stays out of the first model's figures.

**`device` and `gpu_mb`.** Each row has `device`: `"gpu"`, or `"processor"` for Phonon-2.5. For
a model beside Whisper, `gpu_mb` is how far the worker's own memory rises above its level just before
the model loads (0 MiB, piece C), at its peak during the load, the warm-up and its tests: the same
definition and unit (MB of 1,000,000 bytes) as Whisper rows, read from the same Windows counter for
the worker's process 50 times a second (`benchmark._worker_used_mb`). Phonon's rows have `gpu_mb`
null and the page shows "processor" in the GPU memory column (sorted as the lowest), with the
tooltip "This model runs on the processor and uses no graphics memory." `gpu_mb` is also null when
the memory can't be read: no CUDA card for a Whisper model, or Windows' counter can't be read. Rows
kept before this change have no `device`.

**A model the card has no room for.** It no longer stops the run. A model beside Whisper refused
with `EngineMemoryError` ("<model> needs about X GB free on the graphics card, Y GB is free; close
other programs using it"), or a Whisper model whose load or transcription raises a CUDA "out of
memory" error, is not timed: the run adds a note ("Cohere Transcribe wasn't timed: …"), shown above
the table, lists it in the answer's new `skipped` (`[{"model", "error"}]`, kept in the History;
older runs read with it empty), and goes on with the next model. Before, a Whisper model that failed
to load stopped the run (status "error", the models timed so far kept); any other error still does.

**Page.** The Benchmark table names models beside Whisper by their catalogue label ("Parakeet
Ultra"), from the Models list; before that list loads, the key stands in ("parakeet-ultra"), never
"Whisper speech:…". The GPU memory tooltip now says "the app's process that runs the model". Page tag
`app.js?v=105`.

**CLI and MCP.** `get_benchmark` and `run_benchmark` (`actions.py`, so also `get-benchmark --help` and
the MCP tools) describe the `model` names, `device`, the worker's untimed start and warm-up, and
`gpu_mb` for both kinds.

**A model downloaded again at a newer revision (open check).** Before this change, its build
counted in its Load for one run. A Whisper model's built object stays in `transcribe._kept` after
Remove, so `model_built` still said it was built and the Benchmark skipped the untimed set-up; the
timed load then found the old revision's folder gone (`load_model()` failed), built a new object
and counted it. `model_built` now also checks that the object was built from the folder on disk now
(`transcribe._kept_from`, compared with `modelstore.local_dir`), so the new revision is built
untimed first. Models beside Whisper have no such object: each run starts a new worker, and their
revisions are pinned.

**Checked.** New `test_benchmark_engines.py` (17 tests): the model list per test and language, the
Portuguese test without Granite, detection only by Whisper, English taken with only models beside
Whisper, worker start and warm-up untimed (warm-up on the first 30 s), the server's warm-up without
Whisper, `device` on every row, one worker memory figure per model and none read for Phonon, the
worker counter in MB, the real worker on the stand-in engine calling `started` before its model
loads, the server running a Benchmark with only Parakeet Ultra downloaded, and the re-download
check, a model refused for memory (an engine model, and Whisper out of memory) noted and skipped
while the run goes on, any other error still stopping the run, and `skipped` in the server's answer
and the History. New `test_bench_engine_names.py` (Node): names and the memory cell.

On the card (RTX 3080 Ti, desktop programs holding 1,109 MiB, LM Studio open with no model loaded),
a test server on port 8796 with a test cache of hard links (nothing downloaded, offline), one
Benchmark through `run-benchmark --wait`: the built-in English test (the Windows voice's sentence,
written to a file, never played), done in 31 s:

| Model | Device | Load (s) | GPU memory (MB) | Transcribe (s) | Speed | Word errors |
|---|---|---:|---:|---:|---:|---:|
| Parakeet Ultra | gpu | 0.98 | 817 | 0.15 | 78.9x | 0.0% |
| Cohere Transcribe | gpu | 2.55 | 2,659 | 0.23 | 51.0x | 0.0% |
| Phonon-2.5 | processor | 4.78 | none | 0.26 | 44.8x | 0.0% |
| Whisper small | gpu | 0.67 | 956 | 0.28 | 41.6x | 0.0% |
| Whisper large-v3 | gpu | 3.03 | 4,563 | 0.91 | 13.0x | 0.0% |

- The memory figures match piece C's: Parakeet Ultra 817 MB is 779 MiB (C: 715 after load, 885
  at its peak with more audio); Cohere Transcribe 2,659 MB is 2,536 MiB (C: 2,309 and 2,628); large-v3
  4,563 MB, as on 5 December (4,547).
- Load figures match piece C's loads into a running worker (Parakeet Ultra 0.8 s, Cohere 2.1 s,
  Phonon 4.1 s) plus the voice detection set-up.
- Processor and card, read every 2 s during the run: the processor stayed at 14% to 37%, apart from
  50% for one reading as the engine models started and 71% for one reading during Phonon (which runs
  on the processor); the card went back to 1,105 MiB after the run. No outside program was seen to
  load the card; another tool's tests may have loaded the processor, so the timings are rough.
- The page, in headless muted Opera at 1280 px, showed "Parakeet Ultra", "Cohere Transcribe",
  "Phonon-2.5" with "processor" in its GPU memory cell, and the Whisper rows as before. It found one
  bug: the History line said "fastest: parakeet-ultra", because the History is drawn before the Models
  list loads and was never drawn again (a Whisper model's stand-in name is its real name, which hid
  this). The History and a shown table are now drawn again once the names are known (`app.js?v=105`),
  and the line then read "fastest: Parakeet Ultra".

Whole suite after merging main: 863 pass, exit code 0.

**Not checked:** a model the card has no room for, on the card (skipped with a note; tests only); the European Portuguese test with models beside
Whisper (no CAMÕES in the test cache); the other nine models beside Whisper on the card; a model
actually downloaded again at a newer revision (checked with a test only).

## A guess outside "Languages I use" needs 60% (2026-12-06)

`transcribe.OUTSIDE_LIST_MIN` is now 0.6 instead of 0.5 (owner's decision). With Whisper large-v3 on
164 FLEURS items in languages outside the list (`wm-tryout/results-detect/RESULTS.md`, follow-up), 60%
kept 162 in their own language, as 50% did, and fixed an English meeting line called Norwegian at
52%; from 70% up, real Galician, Norwegian and Catalan speakers start being switched to a listed
language. README and the `set_my_languages` description (CLI help, MCP) say 60%. Test: 0.59 is
switched to the best listed language, 0.60 is kept.

## The 12 speech models beside Whisper: build closed (2026-12-06)

The plan's pieces A to G are on main. What is in:

- **Catalogue and downloads (A, B):** 12 models in `modelstore.ENGINE_MODELS`, each one file at a
  pinned revision (11 GGUF files from handy-computer, Phonon-2.5 through `fermion-research`), about
  23.5 GB together. Download, Cancel, Resume, Remove and Download all work as for Whisper, from the
  page, the CLI and MCP.
- **Engine worker (C):** one process per model, ended on every model change and unload; batch
  fitting from measured peaks and the card's free memory, the memory refusal message, and the spill
  watch.
- **Runs (D):** Use on any of them; voice detection and word timing stay with WhisperX; Auto-detect
  checks with Whisper large-v3; a language the model doesn't cover goes to large-v3; `pt-PT` always
  to CAMÕES; Granite without Portuguese; Canary 180M Flash for en, de, es, fr only; each track's
  `model` in its result and in `get_transcript`.
- **Models page (E):** two "Other engines" groups with languages and credits, and the warning-colour
  notes in the language dropdowns and under Languages I use.
- **Benchmark (F):** every downloaded speech model timed, `device`, the worker's own `gpu_mb`, a model
  the card has no room for noted and skipped.
- **The 60% bar** for a guess outside Languages I use (separate change, above).
- **Documents (G):** README section "Speech models beside Whisper" with the model table, the language
  rules, graphics memory, Benchmark coverage and a "Model credits" table; the scattered paragraph
  under Models in "Using it" moved into it. `Docs/SETUP.md` gains the install step
  `pip install --no-deps -r backend/requirements-phonon.txt` and why transformers stays at 4.x.

**Licences checked** against each model's own Hugging Face page (and the NVIDIA Open Model License
text, version of 24 October 2025): all 12 match the catalogue's `licence` and `licence_url`. Phonon-2.5's
own `NOTICE` says its weights were "re-trained for speech in 25 languages and compressed by Fermion
Research", so its credit line now reads "re-trained for 25 languages and compressed by Fermion
Research" (was "compressed by Fermion Research"); `test_speech_models.py` checks it. The app
downloads the models and doesn't redistribute them, so the NVIDIA licence's notice duty (a copy of
the agreement and "Licensed by NVIDIA Corporation under the NVIDIA Open Model License") applies to
the publisher of the files; the README carries that line anyway.

Whole suite after merging main: 864 pass, exit code 0.

**Still not checked:**
- A true cold start after a reboot (empty file and shader caches).
- Batch fitting with LM Studio itself holding graphics memory (a PyTorch process stood in; LM Studio
  was closed or had no model loaded in every run).
- Batch sizes 2 to 7 for most models (a track's last group can be any of them; only Qwen3-ASR 1.7B
  at 2 was seen).
- The European Portuguese Benchmark test with models beside Whisper (no CAMÕES in the test cache).
- Ingest's question and answer path (a run that stops to ask about a big word-timing download) with
  a model beside Whisper in use.
- The 60% bar and the large-v3 language check on long real recordings (checked on public test
  pieces only).
- On the card, eight of the 12 models inside a full transcription (all 12 ran in the worker on their
  own, piece C) and nine in a Benchmark.

## Measurements: cold start, the 60% bar, Portugal punctuation, Benchmark of 29 models (2026-12-07)

**Timings replaced** by "Measurements again on a card at full link width" (2026-12-08): the
graphics card ran at half its PCIe link width (x8) for these runs. The word and punctuation counts
and the 60% bar results still stand.

Measurement only; no code changed. The runs used a separate checkout of `main` (545d42e) on its own
port, with an empty cache and a copy of the owner's settings: Whisper large-v3 in use, Portugal
punctuation on, Languages I use not set, no Portuguese preference. The card was an RTX 3080 Ti
(12 GB), with about 1 GB held by other programs (except during the Benchmark, see below).

**Cold start.** This was the first start after a reboot. No WhisperMerger server or Ingest run had
started since the reboot; only the idle MCP servers were running, and they don't load the speech
libraries. Windows doesn't record file reads, so it can't be proved that the model files were unread.
- The server answered after 2.3 s. The speech libraries load at the first run, not at start.
- First transcription, a 3-minute English clip on Auto-detect: 47.0 s in all. Loading the speech
  libraries and building and loading large-v3 took about 35 s. Voice detection and the language
  check took 4.3 s, transcription 3.4 s, and word timing 3.8 s (including loading the English
  word-timing model).
- The same clip again with the model still loaded: 7.8 s. After Release GPU (model files still in
  Windows' memory): 12.0 s.
- A server restart answered after 1.2 s. Loading the libraries and the model before its first run
  then took about 16 s, against about 35 s cold. A cold start therefore costs about 19 s once.

**The 60% bar on real recordings.** The bar never came close on either recording.
- A 10-minute English screen recording on Auto-detect, with the owner's settings: English 100%,
  39.4 s for the whole file. Spot by spot (large-v3, four spots of 30 s of speech each), English
  scored 1.000 every time and no other language reached 0.001. `choose_language` keeps English with
  Languages I use not set, `en`, `en,pt`, `pt,es` and `de,fr,nl`. A run in the app with `pt,es`
  (English left out) also gave English 100%.
- A 55-minute public European Portuguese YouTube video (casual speech, some music and Spanish):
  Portuguese scored 0.994, 0.971, 0.993 and 0.997 by spot, with the first spot holding only 7.6 s of
  speech after a music opening. The next best was English at 0.020 at most, and the average was
  Portuguese at 0.989. Every list keeps Portuguese, including lists without it.
- Not covered: a recording whose best guess falls near 0.6 (mixed languages, mostly music), which
  is the case the bar is for.

**Portugal punctuation (#23)** on the same 55-minute video. The video's subtitles are YouTube's
automatic ones, with no punctuation and no manual version, so no transcript here is the truth.

| Run | Time | Words | Sentence ends | Commas | Lines after word timing |
|---|---|---|---|---|---|
| CAMÕES alone (setting off) | 105.3 s | 7,644 | 243 | 141 | 244 |
| CAMÕES + large-v3 punctuation (setting on) | 147.7 s | 7,644 | 908 | 549 | 857 |
| Whisper large-v3 alone (Portuguese) | 105.6 s | 8,042 | 1,172 | 654 | 1,094 |
| YouTube automatic subtitles | | 7,811 | 4 | 1 | |

- Words, with `compare_pt.word_errors` (ignoring accents; counting them adds at most 0.2 points):
  CAMÕES against YouTube 27.0%, large-v3 against YouTube 24.0%, CAMÕES against large-v3 21.8%. The
  three disagree on a fifth to a quarter of the words: the speech is fast and overlapping, with
  music under it. YouTube's text is a little closer to large-v3's. Large-v3 writes about 5% more
  words, and in a sample these were short interjections (toasts, "Parabéns") that CAMÕES left out.
- The merge keeps CAMÕES's words exactly (0.0% difference) and takes large-v3's marks:
  `punct_placement` against large-v3 gives 100% for sentence ends and commas on the words they share.
  CAMÕES alone writes a fifth as many sentence ends as large-v3, with long stretches of no
  punctuation, though 85% of the ones it writes fall where large-v3 also ends a sentence.
- Reading: the merge does what it is for. It turns CAMÕES's text into sentences (3.7 times as many
  sentence ends, and 3.5 times as many lines, so subtitles are cut at sentences) for 40% more time.
  Whether those marks are right, and whether CAMÕES or large-v3 has the words more right, can't be
  measured without a hand-punctuated transcript.

**Benchmark of all 29 models.** This was the first Benchmark after a server start, with the default
tests: the built-in English and European Portuguese sentences, both read by a Windows voice, and no
recording of the owner's. All 29 models were timed with none skipped and no notes, in **122.4 s**
(the 2026-12-05 baseline was 75.4 s for the 17 Whisper models, same tests). There were 27 English
rows (the two CAMÕES models run only for Portugal) and 17 European Portuguese rows (English-only
models, Granite Speech and Canary 180M Flash left out).
- English: all 27 had no word errors. Transcription took from 0.10 s (Parakeet Unified English,
  120 times real time) to 0.78 s (Voxtral Realtime 4B, 15 times); large-v3 took 0.67 s. Loads ran from
  0.17 s (tiny) to 4.8 s (Phonon-2.5, on the processor). The timed loads add up to 44.6 s and the
  transcriptions to 15.7 s. The rest of the 122.4 s is untimed set-up: worker starts, warm-ups,
  first builds and the two voices.
- European Portuguese: seven had no errors (Parakeet Ultra, Phonon-2.5, Qwen3-ASR 1.7B, Voxtral Mini
  3B, Voxtral Realtime 4B, CAMÕES, CAMÕES int8). Six were at 2.9%, one word: Cohere Transcribe,
  large-v3-turbo, small, medium, large-v2 and large-v3 all wrote Brazilian "econômico" for
  "económico". Canary 1B v2 was at 5.7% (also "Antônio"), Qwen3-ASR 0.6B at 11.4%, base at 14.3%
  and tiny at 17.1%.
- Graphics memory: Voxtral Mini 3B used the most (5,726 MB); large-v3 used 4,721 MB.
- At the start of the run, other programs held about 3.5 GB of the card: an app window had taken
  2.5 GB after a restart minutes before. That was noticed only after the run. No model was refused
  for room. The tests are 12-second sentences, so fitting the batch size to free memory hardly comes
  into it, but the times may be slightly slower than on a quiet card.

**Models page at 700 px wide** (Opera):
- The Phonon-2.5 credit line wraps onto two lines between words, with no overflow and no sideways
  scrolling.
- With Canary 180M Flash in use and Languages I use set to English, Portuguese and Swedish, the
  Portuguese and Swedish chips are in the warning colour and the note reads "Canary 180M Flash
  doesn't cover Portuguese or Swedish; recordings in those languages use Whisper large-v3."
- With "When Auto-detect hears Portuguese" set to "treat as Portugal", the Portuguese chip goes back
  to normal and the note reads "Canary 180M Flash doesn't cover Swedish; Swedish recordings use
  Whisper large-v3." Both notes match the run rules.
- Found, not changed: that dropdown option reads "treat as Portugal (CAMÕES, no punctuation)" even
  with "Portugal: add punctuation from large-v3" ticked, when Portugal runs do get punctuation.

**Still not checked:**
- The 60% bar on a real recording whose best guess falls near 0.6.
- Whether the merged punctuation is right (needs a hand-punctuated reference).
- The Benchmark on a quiet card.

## A Benchmark test that hung where the speech models are downloaded; Portugal option wording (2026-12-08)

**The test.** `test_a_benchmark_canceled_or_failed_part_way_keeps_what_it_timed` failed every time
on a machine with the 12 speech models beside Whisper downloaded. Its "the second model fails" part
used an "out of memory" error, which since 2026-12-06 makes the Benchmark note the model and go on
with the next one instead of ending the run. With every model marked downloaded, the run skipped
each Whisper model and reached Parakeet Ultra, whose real engine then started and loaded its model
onto the graphics card; the test gave up after 5 s. Where the models weren't downloaded, the worker
found no model file and the run ended with an error, so the test passed by luck. The app behaves as
intended. The test now marks only Whisper's models downloaded and fails the second model with a
damaged-file error, which still ends the run.
- New guard for every test (backend/conftest.py): loading a real Whisper or word-timing model, or
  starting a real speech engine worker, is refused before the card is touched and fails the test,
  naming the model. Tests use their own stand-ins, as before.
- The whole suite also passed with the model cache pointed at an empty folder, so no test depends
  on which models are downloaded.

**Portugal option.** "When Auto-detect hears Portuguese" read "treat as Portugal (CAMÕES, no
punctuation)" even with "Portugal: add punctuation from large-v3" ticked. It now reads "treat as
Portugal (CAMÕES)"; the box beside it says whether punctuation is added. Checked at 700 px wide with
the box off and on: the option reads the same, nothing overflows. README, CLI and MCP help made no
such claim.

**Portugal punctuation cost.** The box, its tooltip, the README and the `set-pt-punctuation` help now say "up to 2× slower" (less on long recordings) instead of "about 2×": the 55-minute video above took 40% longer.

## Tests no longer write to the system temp folder (2026-12-08)

Test runs had left about 230 MB in the system temp folder: a `wm_test_temp` folder that pytest's
own temp folders filled and never emptied, a `pytest-of-<user>` folder from earlier runs, and a new
`wm_test_uploads_*` folder from every run. A full temp folder slows Windows at startup.

- All test scratch now goes in `.test-tmp` at the top of the checkout (ignored by git): pytest's
  `tmp_path` folders (`--basetemp`), the app's upload folder, and `TEMP`/`TMP`/`TMPDIR` for the
  tests and every program they start. Set in `backend/conftest.py`; works from the checkout's top
  folder and from `backend/`.
- The run deletes `.test-tmp` when it ends, passed or failed. Windows can hold a file for a moment,
  so it retries for a few seconds; if something is still open, it ends the programs this run started
  that still run and tries again. What is left after that is reported as a warning and never changes
  the result. A run stopped hard leaves the folder; the next run deletes it when it starts.
- `TMPDIR` is now set too: Python reads it before `TEMP`, and Git Bash sets it to the system temp
  folder, so programs started by tests from Git Bash used to write there. The left-over-folders test
  that starts its own server now sets it as well.
- New test (`backend/tests/test_no_system_temp.py`): runs a small test session of its own with a
  stand-in system temp folder and a left-over scratch folder, once passing and once failing, and
  checks that the stand-in stays empty, the left-over is gone when the session starts, and the
  scratch folder is gone at the end, also when a program the test started still holds a file in it.
- The dev scripts in `backend/` changed too: `smoke_test.py`, `bleed_sim.py`, `bleed_study.py` and `edge_clip_measure.py` keep their scratch in `.test-tmp` (`backend/dev_scratch.py`) and delete it, and `bleed_sim.py` now requires `--out` for the recordings it keeps. The app's own temp folders are unchanged.

## The app's working files leave the system temp folder: Working folder setting (2026-12-08)

The app no longer writes to the system temp folder. Its working files go in one folder, `.app-tmp`
in the app's folder by default (ignored by git), which the new **Working folder** setting changes.

- What goes there: each run's extracted audio (`wm_pipe_*`, `wm_perfile_*`), Label Track's speaker
  clips (`wm_diar_*`), the Benchmark's tests (`wm_bench_*`), a model download's log (deleted when
  closed), and the page's previews and joined files (`wm_uploads`, before this in `backend/tmp/uploads`,
  which a starting app now deletes). Uploads moved too, so one setting moves every large file; its
  name `wm_uploads` is the app's own, so emptying it at start never touches a user's folder of that
  name. `extract.extracted_audio` (used only by a test) also uses the working folder.
- The setting: Models tab, under the speech models (text box, **Save**, **Back to the default**);
  `set-working-folder --path` (CLI) and `set_working_folder` (MCP); `list_models` / `models` shows
  `working_folder`. It refuses a relative path, any folder named `.test-tmp` or inside one, a file, a
  folder it can't make or write in, and any change while a run (Transcribe, Label Track, Batch,
  Benchmark, queued or paused included) or a model download is in progress. A saved folder is used
  at once for new runs and the page's new files.
- Cleanup: run folders are still deleted when the run ends (cancel and error included). A starting
  server applies the existing owner rules (owner gone, or no owner and unchanged for 72 h) in the
  working folder, in the system temp folder (left-overs from earlier versions) and in working folders
  used before a change, which the settings remember until nothing of the app's is left in them; those
  old folders also lose their `wm_uploads`. A working folder that can't be made at start (a drive not
  there) falls back to the default for the page's files, so the server still starts.
- Tests: `WM_WORK_DIR` (set by `backend/conftest.py` to `.test-tmp/app-tmp`) replaces the working
  folder whatever the setting says, and with it set a starting server leaves earlier working folders
  alone. New `backend/tests/test_working_folder.py` (19 tests): default location, round trip through
  actions, CLI and MCP, every refusal, pipeline / Label Track / Benchmark folders made there and
  removed (also on a failure), and the start-up cleanup. `test_no_system_temp.py` also checks a run
  folder lands in the test scratch folder.
- After review: the CLI and MCP no longer turn a relative path into a full one; like the page, they
  refuse it. A saved folder that can't be used at all (a drive not there) now gives way to the
  default for everything (runs, Benchmark, download logs, the page's files), not only the page's
  files; the setting is kept, the page shows why in red under the box, and `list_models` has
  `working_folder_problem` (null when all is well). Whether the saved folder can be used is checked
  at most every 30 s, so it is used again soon after the drive returns (the page's own files only
  after a restart). While a saved folder is in use, a start also clears the default folder's
  left-overs. README: extracted audio is one mono 16 kHz WAV per track, the cache and models don't
  move, queued and paused runs block a change, what happens to the previous folder, the old
  `backend/tmp/uploads` deletion, which items the app deletes, the 72-hour rule, and two copies
  sharing a folder.

## Measurements again on a card at full link width: cold start, two Benchmarks, Portugal punctuation against human subtitles (2026-12-08)

Measurement only; no code changed. The 2026-12-07 timings are replaced: that day the graphics card
(RTX 3080 Ti, 12 GB) ran at half its PCIe link width (x8). It was reseated and now runs at x16
(PCIe 4), read every half second during every run here, under full load too. As before, the runs
used a separate checkout of `main` (92c9c1e) on its own port, an empty cache, the app's working
folder in the checkout's scratch folder, and a copy of the owner's settings (Whisper large-v3 in
use, Portugal punctuation on). The settings copy ended as it began.

**Cold start.** The first start after a reboot; no WhisperMerger server or Ingest run had started
since. Other programs held 3,110 MiB of the card, about 2 GB more than on 2026-12-07, so the app ran
large-v3 at batch size 9 instead of 16 ("to fit the free GPU memory").

| Step | 2026-12-08 (x16) | 2026-12-07 (x8) |
|---|---|---|
| Server answers | 2.6 s | 2.3 s |
| First transcription, 3-minute English clip, Auto-detect | 46.9 s | 47.0 s |
| … speech libraries, building and loading large-v3 | 35.0 s | about 35 s |
| … voice detection and language check | 4.6 s | 4.3 s |
| … transcription | 3.3 s | 3.4 s |
| … word timing (including loading the English word-timing model) | 3.9 s | 3.8 s |
| Same clip, model still loaded | 8.4 s | 7.8 s |
| Same clip after Release GPU | 12.6 s | 12.0 s |
| Server restart answers | 2.6 s | 1.2 s |
| After the restart: loading before voice detection starts / whole run | 17.4 s / 28.0 s | about 16 s / not given |

A cold start costs about 18 s, once (35.0 s against 17.4 s after a restart). The link width makes
no difference here: the time goes into reading files and loading libraries, not into the card.
Each repeat cleared the cache first, since the cache knows a file by its content.

**Benchmark of all 29 models, twice.** Each run came after a fresh server start, with the default
tests: the built-in English and European Portuguese sentences, read by a Windows voice. All 29
models were timed both times, with none skipped and no notes.

| | First run | Second run |
|---|---|---|
| Held by other programs at the start | 3,077 MiB | 564 MiB |
| Whole run | 119.2 s | 116.7 s |
| Model loads (each model counted once) | 47.9 s | 46.4 s |
| Transcriptions (all 44 rows) | 15.3 s | 15.1 s |
| Batch size cut to fit free memory | large-v3 and large-v2 9; large-v3-turbo, medium, medium.en, distil-large-v3 and distil-large-v3.5 14; CAMÕES 8, CAMÕES int8 13 | CAMÕES 15 only |

- Against the earlier runs: 122.4 s on 2026-12-07 (x8, 3.5 GB held by others), and 75.4 s on
  2026-12-05 for the 17 Whisper models alone; here those 17 had finished about 70 s into the run.
- The two runs differ by 2.5 s in all. The tests are 12-second sentences, so the batch size hardly
  matters: the largest change in one model's transcription was 0.07 s (Voxtral Realtime 4B,
  0.78 s and 0.85 s), in both directions.
- Second run, English: all 27 models had no word errors. Transcription took from 0.09 s (Parakeet
  Unified English, 130 times real time) to 0.85 s (Voxtral Realtime 4B, 14 times); large-v3 took
  0.60 s (0.63 s in the first run). Loads ran from 0.17 s (tiny.en) to 4.7 s (Voxtral Realtime 4B);
  Phonon-2.5 loads in 4.3 s, on the processor.
- European Portuguese, both runs the same as on 2026-12-07: seven models had no errors (Parakeet
  Ultra, Phonon-2.5, Qwen3-ASR 1.7B, Voxtral Mini 3B, Voxtral Realtime 4B, CAMÕES, CAMÕES int8);
  Cohere Transcribe, large-v3-turbo, small, medium, large-v2 and large-v3 were at 2.9% (Brazilian
  "econômico"); Canary 1B v2 5.7%, Qwen3-ASR 0.6B 11.4%, base 14.3%, tiny 17.1%.
- Graphics memory: Voxtral Mini 3B used the most (5,726 MB both times), large-v3 4,721 MB.
  Canary-Qwen 2.5B read 4,243 MB in the first run and 3,718 MB in the second.

**Portugal punctuation (#23) against human-made subtitles.** Two European Portuguese TEDx talks
(11 and 12 minutes, one speaker each) with subtitles written and reviewed by people, punctuated
and capitalised. The reference text leaves out the credit line and the applause marks. Three runs
per talk: CAMÕES with the Portugal punctuation setting off, with it on, and Whisper large-v3
alone with Portuguese chosen. The GPU was released before each run, so each time includes loading
its models; word timing, with loading the Portuguese word-timing model, took 14 to 19 s of each.

How the scoring works: words are compared ignoring case, punctuation and accents, as
`compare_pt.word_errors` does. For punctuation, filler sounds (eh, ah, hum and the like) are taken
out of both texts, the words are aligned, and full stops, commas and question marks are counted
separately: right (both texts have that mark after the same word), extra (only the transcript),
missing (only the reference). A mark one word off because of an extra or missing word still
counts as right. Marks inside a stretch of 3 or more words that only one text has are not scored.
P (precision) is the share of the transcript's marks that are right; R (recall) is the share of
the reference's marks found. Exclamation marks and "..." count as full stops.

| Talk and run | Time | Word errors | Full stops P / R | Commas P / R | Question marks P / R | All sentence ends P / R |
|---|---|---|---|---|---|---|
| 11 min, CAMÕES, setting off | 34.5 s | 13.4% | 51% / 29% | 73% / 37% | 33% / 17% | 57% / 32% |
| 11 min, CAMÕES, setting on | 41.6 s | 13.3% | 70% / 56% | 65% / 67% | 100% / 83% | 74% / 59% |
| 11 min, large-v3 alone | 27.4 s | 8.4% | 73% / 62% | 67% / 73% | 100% / 83% | 74% / 64% |
| 12 min, CAMÕES, setting off | 30.2 s | 7.5% | 68% / 29% | 65% / 23% | 100% / 26% | 80% / 31% |
| 12 min, CAMÕES, setting on | 39.8 s | 7.5% | 78% / 79% | 78% / 77% | 86% / 81% | 84% / 83% |
| 12 min, large-v3 alone | 28.9 s | 3.8% | 78% / 81% | 79% / 80% | 87% / 84% | 84% / 86% |

The reference has 90 full stops, 174 commas and 6 question marks in the 11-minute talk, and 89,
152 and 31 in the 12-minute one.

- The setting does what it is for. Its marks are about as often right as CAMÕES's own (more often for
  full stops; commas on the 11-minute talk less often, 65% against 73%), and it finds two to three times as many of the human's marks. On the 12-minute talk
  about four marks in five are right and four in five are found.
- It is not closer to the human text than large-v3 alone. Large-v3 alone matches or slightly beats
  it on punctuation on both talks, has fewer word errors (8.4% against 13.4%, 3.8% against 7.5%),
  and was the fastest run. Part of CAMÕES's extra word errors are numbers written as words
  ("quatorze") where the human wrote figures ("14"); large-v3 writes figures.
- Filler words don't explain the word errors: taking them out changes no figure, since all three
  runs leave them out already. Counting accents adds at most 0.2 points.
- The setting costs 21% more time on the 11-minute talk and 32% on the 12-minute one.
- Not like for like: other programs' memory fell from about 3 GB to about 0.8 GB during these runs,
  so CAMÕES ran at batch size 8 to 10 in the first three runs and the last three ran at 15.
- On the 11-minute talk the "setting on" run's words differ from the "setting off" run's in 7 places;
  on the 12-minute talk they are the same. The likely cause is CAMÕES's batch size (8 against 10),
  not the merge, which keeps CAMÕES's words; not proved.

**Still not checked:**
- The 60% bar on a real recording whose best guess falls near 0.6.
- Whether CAMÕES or large-v3 hears Portuguese better once numbers are written the same way
  (measured in the next entry).

## European Portuguese: CAMÕES against Whisper large-v3 alone, with numbers written the same way (2026-12-08)

Measurement only; no code changed. The question: once numbers are written the same way in the
transcript and the reference, does Whisper large-v3 alone (Portuguese chosen) do better than
CAMÕES on European Portuguese, for words and for punctuation? Set up as in the entry above: a
separate checkout of `main` on its own port, the cache emptied and the GPU released before every
run, the working folder in the checkout's scratch folder, and a copy of the owner's settings
(large-v3 in use, Portugal punctuation on), which ended as it began. The card ran at x16; other
programs held 525 to 924 MiB at the start of each run (this includes about 350 MiB the server
keeps after releasing its models).

**Material.**
- Three European Portuguese TEDx talks with human-made subtitles, 39.7 minutes in all: the two
  from the entry above (11 and 12 min) and a third of 16 min. The third has one speaker, an
  economist at a Lisbon university. Its manual subtitle track is labelled pt-PT, and both the
  human text and the machine-made captions show pt-PT grammar and spelling ("estava a fazer",
  "facto", "ecrã", "autocontrolo").
- 37 short parliament pieces (11 to 20 s each, 9.0 min) from Portugal's parliament, with the
  official record as the reference. Two of the 39 were dropped before any run: 16 to 18 s of
  audio, but a reference of only a 4-word name. In many pieces the audio starts or ends a few
  words beyond the record's text, and all three runs hear the same extra words. So each piece is
  scored only from the first to the last word that its transcript and its reference share, the same
  way for every run; a transcript that shares no word with its reference counts in full. After
  that, no piece needed dropping for a text that doesn't match.

**Scoring.** As in the entry above, plus:
- Numbers: before comparing, figures in both texts are written out as European Portuguese words,
  so "14", "catorze" and "quatorze" are the same word. This covers thousands ("105 000",
  "1500 milhões"), decimals and percentages ("2,1%"), euros, years and ordinals ("1.º", "2.ª"),
  and "duas"/"duzentas" against "2"/"200". Not handled: "um" against "uma" for the figure 1,
  "duas vezes e meia" against "2,5 vezes", Roman numerals and clock times.
- "Sr.", "Sr.ª" and "Dr." are written out, so their dots never count as full stops, and
  sentences glued together in the parliament record ("melhorar.Ora") are split. In the
  parliament pieces the mark after the last shared word isn't judged, since the piece was cut there.
- Word errors are also split into three kinds: a wrong word, a reference word missing, and an extra word.
- Each reference scored against itself gives 0% word errors and 100% punctuation, and its marks
  count the same as in the entry above (90 full stops, 174 commas and 6 question marks in the
  11-minute talk). The 16-minute talk has 135, 158 and 26.

**Word errors.** The CAMÕES runs with the setting on and off had the same words on every
recording this time, so one CAMÕES column serves both. Taking out filler words changed no figure
by more than 0.1 point; counting accents added at most 0.2.

| Recording | CAMÕES, as written | CAMÕES, numbers the same | large-v3 alone, as written | large-v3 alone, numbers the same |
|---|---|---|---|---|
| 11-min talk | 13.3% | 12.4% | 8.4% | 8.1% |
| 12-min talk | 7.5% | 5.7% | 3.8% | 3.7% |
| 16-min talk | 12.3% | 11.1% | 9.1% | 8.6% |
| Three talks together | 11.0% | 9.7% | 7.1% | 6.8% |
| 37 parliament pieces | 7.6% | 5.2% | 6.2% | 5.9% |
| Everything together | 10.5% | 9.0% | 7.0% | 6.7% |

- Writing numbers the same way closes about a third of the gap on the talks (3.9 points becomes
  2.9) but large-v3 alone still has fewer errors on each talk, and fewer of every kind: over the
  three talks, wrong words 2.6% against 3.7%, missing words 1.5% against 2.9%, extra words 2.7%
  against 3.1%. So CAMÕES's extra errors are not from writing the speech more word for word than
  the human did.
- On the parliament pieces CAMÕES comes out ahead only because of one piece: there large-v3
  wrote "Muito bem." for 14 s of speech that CAMÕES wrote out with 1 word wrong.
  Without that piece it is 5.2% for CAMÕES and 4.1% for large-v3. The two pieces dropped before
  the runs show the same thing: large-v3 wrote 3 and 4 words where CAMÕES wrote 30 or more words of
  coherent parliament speech. Large-v3 alone sometimes leaves out most of a short clip. Nothing
  like it happened on the talks: large-v3 left out no stretch of 5 or more words there; CAMÕES left out one of 7.
- Where the two differ and one of them matches the reference, large-v3 is the right one 239
  times and CAMÕES 107 times.

Where CAMÕES gets it right and large-v3 doesn't, it is often European vocabulary or spelling:
"camioneta" (large-v3: the Brazilian "caminhonete"), "Gronelândia" (Brazilian "Groenlândia",
twice), "câmara fotográfica" ("câmera"), "esparguete" ("aspargueta"), "negoceiem" ("negociem"),
"excecional" (the pre-1990 "excepcional"), "alentejanos" ("santos").

Where large-v3 gets it right and CAMÕES doesn't: CAMÕES leaves out short words ("eu" 12 times,
"e" 10, "que" 9), writes words that don't exist ("dovidei", "recentmente", "promissional",
"contextiros", "inquarência" for "incoerência"), turns an infinitive into a past tense
("arranquei" for "arrancar", "andei" for "andar", "deixei" for "deixar"), and isn't always
European either: "vocês estão olhando para mim" where the speaker said "estão a olhar" (as
large-v3 wrote it), and once "dezenove" for "dezanove".

**Punctuation**, precision / recall. Over the three talks and the parliament pieces together:

| Run | Full stops | Commas | Question marks | All sentence ends |
|---|---|---|---|---|
| CAMÕES, setting off | 66% / 30% | 70% / 31% | 88% / 24% | 74% / 31% |
| CAMÕES, setting on | 82% / 76% | 75% / 69% | 90% / 84% | 85% / 79% |
| large-v3 alone | 83% / 79% | 76% / 73% | 89% / 87% | 85% / 82% |

- The two talks from the entry above came out within 2 points of its figures, except the
  setting-off run on the 11-minute talk, 3 to 4 points lower on full stops (47% / 27% against 51% / 29%). On the new
  16-minute talk, all sentence ends: setting off 87% / 33%, setting on 95% / 87%, large-v3 alone 93% / 89%.
- The parliament pieces have few sentence ends (11 in the scored stretches); there large-v3 alone
  found 11 and the setting 10, and commas came out at 91% / 60% against 90% / 56%.
- The setting is as precise as large-v3 alone and finds 2 to 4 points fewer of the reference's
  marks. It can't do better: it copies large-v3's marks only where the two models' words line up.

**Times** (GPU released before each run, so each includes loading its models):

| Recording | CAMÕES, setting off | CAMÕES, setting on | large-v3 alone |
|---|---|---|---|
| 11-min talk | 49.0 s (first run: includes loading the speech libraries) | 37.3 s | 27.5 s |
| 12-min talk | 28.7 s | 40.0 s | 28.4 s |
| 16-min talk | 34.5 s | 48.6 s | 34.6 s |
| 39 parliament pieces, one batch | 51 s | 347 s | 48 s |

**Found: Portugal punctuation makes a batch of short files about 7 times slower.** With the
setting on, each file unloads CAMÕES, loads large-v3, and the next file loads CAMÕES again
(`transcribe.py`, the two-pass step keeps one model on the card at a time). Each 12-to-20-second
piece then took 8 to 9 s on the card instead of about 1 s. On one long file the two loads
cost about 40% instead. Not fixed here.

**Reading.** With numbers written the same way, Whisper large-v3 alone still makes fewer word
errors than CAMÕES on all three talks (6.8% against 9.7% over the three), and matches or slightly
beats CAMÕES with the Portugal punctuation setting on punctuation, in less time. CAMÕES's
advantages are European words and spellings that large-v3 writes the Brazilian way, and that it
didn't leave out any short clip, which large-v3 did in 3 of 39 parliament pieces.

**Still not checked:**
- Listening to the three parliament clips large-v3 nearly left out, to confirm what was said there
  (no sound in these runs); the CAMÕES text there reads as plausible parliament speech.
- Whether large-v3 leaves out stretches of longer real recordings (none in 40 minutes of talks).
- CAMÕES int8, and other speakers and settings: 40 minutes of three talks and 9 minutes of parliament is a small sample.

## European Portuguese runs on Whisper large-v3 by default; CAMÕES is an option; a batch with Portugal punctuation loads each model once (2026-12-08)

Owner's decision after the two entries above: European Portuguese (`pt-PT`) is written by Whisper
large-v3 by default, and CAMÕES becomes an option.

**Portugal model setting.** Models tab, beside "When Auto-detect hears Portuguese": **Portugal
model**, Whisper large-v3 (the default) or CAMÕES. Stored as `pt_model` in the settings file; a
settings file without it reads as large-v3, so every existing user now gets large-v3, including
those with Portugal punctuation on (that value is kept). It applies to `pt-PT` chosen as the
language and to Portuguese that Auto-detect treats as Portugal's, in Transcribe & Merge, Batch and
Label Track, whatever speech model is in use (with a model beside Whisper in use the progress line
says "using Whisper large-v3 for European Portuguese"). The option "treat as Portugal (CAMÕES)"
is now "treat as Portugal". Each track's result still names the model that wrote it.
- **Portugal punctuation** applies only with CAMÕES. With large-v3 the box is greyed out with
  "only with CAMÕES" beside it, and no run does the extra pass.
- **Cache:** an explicit `pt-PT` run is keyed by the model that writes it, as before. An Auto-detect
  run treating Portuguese as Portugal's keeps its usual key for every language, so results saved
  before the setting are still reused; only a track that turns out European Portuguese with
  large-v3 as the Portugal model is saved under a key of its own, so a saved CAMÕES result is never
  taken for large-v3's, and is still there when CAMÕES is chosen again.
- **Models tab:** a CAMÕES row says "used for Portuguese (Portugal)" only while it is the one in use
  (the full model when both are downloaded), else "not in use: see Portugal model". CAMÕES's catalog
  line now reads "Portugal spelling and words, no punctuation" (it read "best for European
  Portuguese"). The download size shown beside Portuguese (Portugal) in the language dropdowns
  counts large-v3 by default, and CAMÕES (plus large-v3 with punctuation on) when CAMÕES is chosen.
- **CLI and MCP:** `set-pt-model --model large-v3|camoes` (MCP `set_pt_model`; no `--model` means
  large-v3), and `pt_model` in `list-models` / `list_models` beside `auto_portuguese` and
  `pt_punctuation`. Help texts for `transcribe`, `use-model`, `list-models` and
  `set-pt-punctuation` say so.

**Batch slowdown fixed.** With CAMÕES and Portugal punctuation, every track unloaded CAMÕES, loaded
large-v3, and the next track loaded CAMÕES again (39 short pieces: 347 s against 51 s). Now a
pipeline run (Transcribe & Merge, or one Batch project, joined or one transcript per file) does a
first pass: the files are extracted as before, large-v3 transcribes each track (Auto-detect's
language check too) and its text is kept in memory; then the usual pass loads CAMÕES once, and
merges large-v3's capitals and punctuation into CAMÕES's words exactly as before. The extracted audio
waits on disk between the two. A group ends with the file that brings it to 2 hours of track audio
(duration × tracks), so it can be longer and a very long file is a group of its own (its extracted
audio then takes gigabytes in the working folder); then that group's usual pass runs. large-v3's
text is kept in memory for the run only: a pause keeps it, a cancel or a crash throws it away. The words are the same as track by track: the same models transcribe the same
audio, only in another order.
- **Progress:** each track's first pass is the first half of its share of the bar. Transcribe &
  Merge says "Punctuation (large-v3) · track 3/39 · Speaker 1 · 40%". In Batch, a file's row says
  "track 1/1 · punctuation (large-v3)" and fills to half, goes back to queued ("punctuation
  (large-v3) done") until its usual pass, which fills the second half. Its time includes both parts.
- **Pause and cancel:** a pause lands between tracks of the first pass as anywhere else (the GPU is
  freed, large-v3 loads again on resume); a cancel of the batch, the project or one file stops it the
  same way. A track whose first pass fails is run the usual way in the second pass, which reports
  any real error (Transcribe & Merge and Batch alike).
- A track already in the cache is skipped by the first pass. Not covered: Auto-detect with CAMÕES and
  punctuation while a Whisper model other than large-v3 is in use still alternates that model (the
  language check) and large-v3 within the first pass; in a batch of several projects each project
  loads both models once; Label Track, which runs track by track outside the pipeline, still loads
  both for every track.

**Tests** (no graphics card, stand-in models): large-v3 by default for `pt-PT` chosen and through
Auto-detect; CAMÕES when chosen; punctuation only with CAMÕES; the cache keeps the two apart; a
four-file run with CAMÕES and punctuation loads large-v3 once and CAMÕES once (8 loads before) with
the same text as track by track, per file and joined; a cached run loads nothing; a cancel during the
first pass ends the batch canceled with CAMÕES never loaded; a pause during it frees the models and
the run resumes with the same text; a failed first pass leaves the track to the usual pass, joined
and per file; with "treat as Portugal", Auto-detect results saved for other languages are still
reused; the setting round trip through the actions, the CLI and MCP. The punctuation box starts
disabled, without its reason, until the page has the settings.

**On the card** (RTX 3080 Ti, 12 GB, x16; other programs held about 500 MiB; a separate server on its
own port with an empty cache, the working folder in the checkout's scratch folder, and a copy of the
owner's settings: large-v3 in use, Portugal punctuation on, no Portugal model saved, so large-v3; it
ended as it began). The server now prints `[gpu] loaded <model>` for every Whisper model load.

*A 55-minute casual European Portuguese recording* (some music and Spanish), Portuguese (Portugal)
chosen, the GPU released before each run: large-v3 123.4 s and 8,042 words; CAMÕES with
punctuation 151.6 s and 7,650 words (3 loads in all: large-v3, large-v3, CAMÕES). In 30-second
windows by word times, one window has one model under 30% of the other's words with the other at 10
or more: 47:00 to 47:30, where large-v3 wrote 60 words of dialogue ("Estás a ver muito bem, pá. Já
sabias há mais de um ano…") and CAMÕES 8 ("coisa. Fui parar às urgências com muitas dores"). At a
50% bar one more appears, 6:30 to 7:00, likely sung: large-v3 "E aí E aí E aí", CAMÕES "Você me
fez futebol, você me fez amor. Não perca esse jogo, porque." Per 5 minutes large-v3 wrote as many
words as CAMÕES or more in every stretch. So large-v3 did not leave out speech on this long real
recording; it is CAMÕES that dropped one stretch. Nobody listened to check (no sound in these runs).

*The 37 parliament pieces* (000 and 016 left out), CAMÕES with punctuation, Portuguese (Portugal)
chosen, one batch, one transcript per file, GPU released first: 78.5 s and 2 model loads (large-v3,
CAMÕES). On 2026-12-08 the 39 pieces took 347 s. The same 37 pieces track by track in the order
before the fix (`transcribe_track` outside a pipeline, in its own process, GPU released first): 336.1 s
after loading the libraries, 74 loads. Each piece's output, text and every word's time, was
identical to what the batch saved, for all 37, although CAMÕES ran at batch size 14 in the batch and
15 track by track.

## Working folder on a removable drive that is unplugged, and paths with ~ (2026-12-08)

Checked on a real removable drive, with a separate server on its own port (its own copy of the
settings, the graphics card hidden from it, so no model could load), and the Working folder set to a
new folder on that drive. Only steps that need no model: adding a two-track file, audition samples,
preview clips, the editor's waveform, Label Track's track copies and its joined file, and the folder
a run makes (made by the server's own function in a separate process, since a real run transcribes).

**Drive plugged in:** every one of those wrote into the drive's folder (`wm_uploads\samples`,
`clips`, `diar`, `combined`; the waveform's temporary downmix was made and deleted; a run folder
`wm_pipe_*`).

**Drive unplugged, server restarted:** the server started, the default `.app-tmp` took over for
everything, and the page (red line under the box), `models` (CLI) and `list_models` (MCP) gave the
same reason. The reason said only "The system cannot find the path specified", without saying what
to do.

**Drive unplugged while the server runs** (repeated with a `subst` drive letter removed while an
in-process app ran, because the first server had stopped before the drive was pulled). Two faults:
- The page's own files kept the folder chosen when the server started. With the drive gone, audition,
  preview clips, waveforms and Label Track's tracks all failed with a bare 500 Internal Server Error,
  until a restart. Likewise a server started with the drive out kept the page's files in the default
  folder after the drive came back, until a restart.
- For up to 30 s after the last check, a new run failed with a raw "path not found" while `models`
  still reported no problem.

**Changes.**
- `routes/api.py`: the page's routes ask for the folder in use on every request (`_uploads`), so they
  follow the drive going and coming back with no restart. `app.state.upload_dir` still holds the last
  one (the tests read it).
- `leftovers.working_dir_in_use`: a folder that could be used and is now gone is checked again at
  once, not after 30 s. When the drive itself isn't there the reason is now "can't use <folder>: its
  drive isn't there. Plug the drive in or choose another folder; until then the default <folder> is
  in use", and saving a folder on such a drive is refused with "can't use <folder>: its drive isn't
  there. Plug the drive in or choose another folder". Page, CLI and MCP all show the server's text.
- After the fix, with the real drive: the server restarted with the drive out gave the new message in
  the page, the CLI and MCP. When the drive was plugged back in, that server, still running, went back
  to the drive's folder by itself (the page's new files landed there, the red line went,
  `working_folder_problem` null). The `subst` check passed in full: drive in, out while running, back,
  with no restart.

**Paths with ~** (through the page's route, the CLI and MCP, with the home folder pointed at a
scratch folder, and on the real server with a `~` path leading into the checkout). `~\work`, `~/work`,
`~` alone and a path with spaces around it become the user's folder, and the page, `models` and MCP
show the full path. A folder named `~` further along a path is an ordinary folder. A path leading
into `.test-tmp` through `~\..` is refused as before. One fault: `~name\work` (another user's folder)
either crashed the save with a 500, or, as on a real account, became `C:\Users\name\work` and was
only refused because Windows denied making it. Now it is refused before anything is made: "give a
full path, such as D:\WhisperMerger work, not ~name\work (only ~ on its own, as in ~\work, stands for
your user folder)". README and the `set_working_folder` help say what ~ does.

**Tests:** four new in `tests/test_working_folder.py` (a drive unplugged and plugged in while the app
runs, the two drive-missing messages through actions, CLI and MCP, and the ~ paths); each failed on
the code before the change. Whole GPU-free suite (graphics card hidden from the run): 905 passed, exit code 0.

**Still not checked.**
- A real transcription, Label Track run or Benchmark writing on the drive and the drive pulled out
  mid-run (needs the graphics card). From the code, a run already writing there most likely fails
  with the drive's error rather than moving to the default; only new runs move.
- A model download's log on the drive (needs a download).
- A Label Track joined file kept on the drive when it is pulled out: the page still knows it by its old
  path, so from the code Label Track on that joined file most likely fails until it is joined again.
- The unplug-while-running case on the real drive itself (done with `subst`, which removes the drive
  letter the same way).

## Card checks left open: engine models at every group size, the Portuguese Benchmark, Ingest's question, music, LM Studio (2026-12-08)

Checking pass on the card; one data fix (Canary-Qwen's memory figure, below). A separate checkout of
`main` (441b7a1) ran its own server on its own port, with its own settings (a copy of the owner's:
large-v3 in use, Portugal punctuation on, no Languages I use), its own empty cache, the working folder
and the temp folder in the checkout's scratch folder, and Hugging Face offline so nothing could
download. The card was the RTX 3080 Ti (12 GB, x16); other programs held about 1.2 to 3.1 GB. The PC
wasn't quiet, so times are rough.

**1. Models beside Whisper at group sizes 2 to 8.** Test files of real English speech (VoxPopuli
pieces joined into blocks of 21 to 28.5 s, the blocks far enough apart that WhisperX's 30 s merge
can't join two), so each file cuts into exactly N pieces, N = 2 to 8. Each of the 11 card models
ran each file through `transcribe.transcribe_track` (the path every run takes), English set, word
timing on, in a fresh worker each time, with the group sizes sent to the worker recorded. 77 runs, all
finished.
- Covered: 9 models ran at batch 8 and got single groups of 2, 3, 4, 5, 6, 7 and 8. Voxtral Mini 3B
  was fitted to batch 4 with about 8.9 GB free, so it got groups of 2, 3, 4 and last groups of 1, 2,
  3 after a full 4; its last group can't be larger than 4 there. Voxtral Realtime 4B was fitted to
  batch 1 (batch 4 needs 9.3 GB with word-timing room), so it never sends groups of 2 to 7 on a card
  with less than that free. Phonon-2.5 always runs one piece at a time.
- Text complete: every piece came back with text, no engine stopped a piece short, and the word
  errors per block against VoxPopuli's record had a median of 3.6 to 5.5% per model. One exception, the
  same at group sizes 6 and 8: Canary 1B v2 wrote the first of the three sentences in one 27 s
  piece and left out the other two (53% for that block). This comes from the model, not the group size.
- Word times sane: every word of every run (24,479) had a start and an end, none ended before it
  started, none fell outside the file or outside its piece, and none went back in time.
- Graphics memory: the worker's highest reading against the catalogue figures (`gpu_peak_mib`, the
  2026-12-05 spike). All stayed within the catalogue's highest figure plus the 0.6 GB margin, except
  **Canary-Qwen 2.5B**: 6,262, 6,404 and 6,502 MiB at 6, 7 and 8 pieces, against 4,726 for batch 8
  and 5,588 at most. Its need at batch 8 (the highest figure plus the margin, 6.46 GB) was 0.36 GB
  below the real peak, so on a card with just enough free memory by the old figures it could spill
  once word timing loaded. Fixed: its batch 8 figure is now 6,502 MiB (`modelstore._GPU_PEAK_MIB`),
  so it needs about 8.7 GB free for batch 8 and runs at batch 4 from 7.8 GB (before: batch 8 from 7.8 GB). Test: `test_canary_qwen_batch_8_covers_its_peak_in_the_app`,
  and the batch fitting test now checks both sizes. Cohere Transcribe reached 4,657 MiB at 7 pieces,
  247 MiB above its catalogue figure, inside the margin.

**2. The European Portuguese Benchmark with models beside Whisper**, through the server's
`run-benchmark --wait` (the same path as the page and `run_benchmark`): the built-in tests plus a
3-minute recording of 12 European Portuguese parliament pieces with the official record as its
text, language pt-PT. Done in about 2.5 minutes, 61 rows, no notes, nothing skipped.
- The European Portuguese sentence and the recording each ran on 17 models: the 7 Whisper models
  that aren't English-only, CAMÕES and CAMÕES int8, and the 8 models beside Whisper that list
  Portuguese. The Benchmark's answer lists the 12 models left out: the English-only Whisper models, Canary 180M Flash,
  Granite Speech, Canary-Qwen and Parakeet Unified English.
- European Portuguese sentence, the same as on 2026-12-07 and 2026-12-08: no errors for Parakeet
  Ultra, Qwen3-ASR 1.7B, Phonon-2.5, Voxtral Mini 3B, Voxtral Realtime 4B, CAMÕES and CAMÕES int8;
  2.9% (Brazilian "econômico") for Cohere Transcribe and the large Whisper models.
- The recording: 14.6% for large-v3, then Phonon 16.0%, Voxtral Realtime 16.5%, Cohere and Voxtral
  Mini 17.3%; CAMÕES 23.6%. The official record is edited and the Benchmark's score writes no numbers
  out, so these figures are high for all models.
- The skipped-with-a-note path was seen in check 5, with LM Studio holding memory.

**3. Ingest's question and answer, with Parakeet Ultra in use**, through the CLI with `--json` as
Ingest calls it, on two Norwegian clips (FLEURS, 37 and 51 s). Norwegian's word-timing model is a
3.85 GB download, not on disk; no engine model covers Norwegian.
- Ingest's own calls in order: `add-files` (one track), `list-models` (`my_languages` [],
  `auto_portuguese` null), `set-my-languages --languages en,pt`, `set-auto-portuguese --variant
  pt-PT`, then `transcribe <file> --tracks 1 --no-word-timing --wait`: done in about 5 s,
  "Norwegian 100% (no word timing)", written by large-v3. **No question**: the question is only
  about the word-timing download, and Ingest always passes `--no-word-timing`, so Ingest's own
  question handling can't be reached today. Norwegian stays Norwegian: at 100% it is above the 60%
  bar for a language outside the list.
- The same clip with word timing on: the run stopped with "This sounds like Norwegian (100% sure).
  Its word-timing model is a 3.9 GB download that isn't on this computer yet.", `question` with
  `text`, `language` "no", `confidence`, `size_mb` 3850 and the three choices. `status` meanwhile
  read `busy` and `gpu_busy` true, with the job "waiting for your answer". `answer <job>
  language --language en` (Ingest's answer) gave `answered: true` and the job finished; the track
  says `en` and Parakeet Ultra, with line timings from English word timing. Parakeet Ultra wrote the
  Norwegian speech as Swedish-like text, which follows from the "language" answer when no engine
  model covers the language.
- The other clip answered `skip`: done, "Norwegian 99% (no word timing)", written by large-v3.
  Answering the finished job again: exit 1, "409: that job isn't waiting for an answer". Nothing was
  downloaded.

**4. Auto-detect on a long recording with music and sound effects**: the 55-minute public European
Portuguese video of the 2026-12-07 entry (casual speech, music, applause, some English and Brazilian
Portuguese), with the owner's settings (large-v3, no Languages I use).
- Spot by spot (large-v3, the four spots Auto-detect uses): Portuguese 0.994, 0.971, 0.993, 0.999,
  average 0.989, as on 2026-12-07. The run in the app: "Portuguese 99%", no question. The owner's
  settings have no language list, so the 60% bar can't apply; with any list tried (en; en,pt; es,pt;
  de,fr,nl; en,es) Portuguese is kept, since 0.989 is above 60%.
- Made-up text: YouTube's automatic captions mark 21 stretches of 5 s or more without words (245 s:
  "[Música]", "[Aplausos]" or no caption). Large-v3 wrote 35 lines inside them. Read against the
  captions around them, none is invented. They are English speech the captions missed, which
  large-v3 wrote in Portuguese since the file is Portuguese ("Alexa, cala a boca"), short replies,
  and a chant the captions write "fifa" (large-v3 "Pifa!", 8 times). The sung stretch at 6:51 gave
  "E aí E aí E aí", as before. No stock phrases ("legendas", "inscreva-se", "obrigado por assistir").
- The same file with Parakeet Ultra in use (large-v3 checks the language, Parakeet writes):
  Portuguese 99%, 1,007 lines. Parakeet writes the English speech in English, and in the sung
  stretch English lines that look like lyrics; nobody listened, so whether they were sung is open.
- Found, not changed: a few lines start several seconds before their speech, across music. The first
  line runs 0.0 to 10.8 s for words said from about 8 s, and "Oi, o que está acontecendo?" 518 to
  544 s for five words. The same lines start early with large-v3 and Parakeet Ultra, so it comes from
  the shared voice detection and word timing, not from either text model.

**5. Batch fitting with LM Studio holding memory.** LM Studio (running, nothing loaded) loaded
qwen/qwen3.5-9b with its default settings: it took about 9.7 GB, not the 6.5 GB of its file, and
left 1.4 GB free.
- At 1.4 GB free every model beside Whisper on the graphics card is refused before starting (Phonon-2.5
  runs on the processor; calculated with
  `engines.fit_batch`; Parakeet Ultra "needs about 2.8 GB free on the graphics card, 1.4 GB is free").
- large-v3, English, 2-minute file: it loaded anyway at **batch size 1** ("[gpu] large-v3: batch size
  1 (not 16) to fit the free GPU memory; close other GPU apps for full speed") and finished in about
  12 s. A Whisper model is never refused: it runs at batch 1 at least. After it, the card read about
  5.8 GB free with LM Studio's model still listed as loaded: Windows had moved part of LM Studio's
  memory out of the card. How that slows LM Studio was not checked.
- Then Parakeet Ultra and Canary 1B v2 finished (3-piece file). Cohere Transcribe and Voxtral Mini 3B
  were refused cleanly, nothing started: "Cohere Transcribe needs about 6.5 GB free on the graphics
  card, 5.8 GB is free; close other programs using it" (exit 1 from `transcribe --wait`).
- A Benchmark with the built-in tests in this state: done, 35 rows; five models beside Whisper were
  skipped, each with a note ("Qwen3-ASR 1.7B wasn't timed: … needs about 6.0 GB free …, 5.8 GB is
  free …") and in `skipped`; every Whisper model ran at a smaller batch (large-v3 and large-v2 at 1,
  turbo 4, medium 5); every timed English row had no word errors.
- `lms unload qwen/qwen3.5-9b`: the card went back to 1,167 MiB used (1,256 before the load).

**README fix.** The **Cache** bullet under "Graphics memory" said a European Portuguese track is
cached under CAMÕES. It now says the Portugal model (large-v3 or CAMÕES), and that Auto-detect with
large-v3 as the Portugal model saves a European Portuguese track under a key of its own, as
`transcribe_track` does since the Portugal model setting. No other README sentence still said CAMÕES
writes European Portuguese by default.

Whole suite after the change: 903 pass, exit code 0.

**Still not checked:**
- Voxtral Realtime 4B at batch 4 or 8, and Voxtral Mini 3B at batch 8 (groups of 5 to 7): both need
  more free memory than this card had with the desktop programs of the day.
- Whether the early line starts across music (check 4) need fixing, and how often they happen.
- Listening to the sung stretch and the caption-less stretches of the 55-minute video (no sound in
  these runs).
- How LM Studio behaves after Windows moves its memory out for a Whisper model; and whether a Whisper
  model should be refused, like the models beside Whisper, when the card has less free memory than it needs.
- A run that answers "download" to the question (a 3.85 GB download, not done on purpose).

## LM Studio and a Whisper model on the same card: how much each slows down (2026-12-08)

A measurement only; no code changed. It follows check 5 of the entry above: with an LM Studio model
loaded, a Whisper model is never refused. It runs at a smaller batch size, and Windows moves part of
LM Studio's memory off the card. This measures how much that slows LM Studio during the run and
after it, whether LM Studio's speed comes back without reloading the model, and how much slower the
transcription is.

**Setup.** A separate checkout of `main` (415070e) ran its own server on its own port. It had its
own settings (large-v3, Portugal punctuation off, no Languages I use) and its own cache, emptied
before every run. The working folder and the temp folder were in the checkout's ignored scratch
folder, and Hugging Face was offline. Every run had the language set to pt-PT, so no language
check ran, and the Portugal model was large-v3. The audio was an 8-minute piece of a public European
Portuguese talk (16 kHz mono). The card was an RTX 3080 Ti (12 GB, x16, driver 621.47), on a quiet
PC; other programs held about 0.6 GB.

LM Studio loaded qwen/qwen3.5-9b with its default settings (context 100,096, 4 parallel, as
`lms ps` lists them): 9.7 GB on the card. LM Studio's speed came from one streamed request through
its OpenAI-compatible chat API: the same 300-token prompt with a different first line each time, so
no request could reuse the last one's work, temperature 0, and 128 tokens out (every request gave
all 128). Tokens per second here means the tokens after the first, divided by the time after the
first. The card's memory (`nvidia-smi`) and each process's memory on the card and in shared memory
(Windows' GPU Process Memory counters) were recorded every 2 s. The card was in use for 11 minutes.

Phases, in order:
- (A) LM Studio alone.
- (B) A transcription while LM Studio answered requests back to back, with word timing on and
  then off. The second B ran after the first C.
- (C) After each B: `release-gpu`, then a request every 25 s (every 20 s after the second B).
- Two transcriptions with the model loaded but idle in LM Studio, then 3 requests.
- (D) The model unloaded and loaded again in LM Studio, then 5 requests.

**LM Studio:**

| When | Requests | Tokens/s: median (range) | First token: median (worst) |
|---|---|---|---|
| A: alone | 5 | 116.7 (115.6 to 116.8) | 0.14 s (0.23 s) |
| B: transcription with word timing | 28 | 41.9 (23.7 to 46.1) | 0.23 s (3.1 s) |
| Just after it, WhisperMerger idle with its models still loaded | 1 | 43.9 | 0.20 s |
| C: after `release-gpu`, at 0, 25, 50, 75, 100 and 125 s | 6 | 97.5, 109.5, 114.2, 115.5, 116.4, 116.1 | 0.49 s on the first, then 0.13 to 0.15 s |
| B: transcription without word timing | 18 | 35.7 (26.8 to 53.8) | 0.23 s (1.85 s) |
| Just after it, models still loaded | 1 | 45.6 | 0.30 s |
| C: after `release-gpu`, at 0, 20 and 40 s | 3 | 97.1, 104.7, 109.1 | 0.41 s on the first, then 0.16 to 0.17 s |
| After the two idle-LM transcriptions, before `release-gpu` | 1 | 100.4 | 2.45 s |
| Right after `release-gpu` | 3 | 108.8 to 110.5 | 0.47 s on the first, then 0.16 to 0.17 s |
| D: after unloading and reloading the model | 5 | 116.5 (116.1 to 116.7) | 0.13 s (0.19 s) |

A whole answer took 1.2 s alone and a median of 4.6 s during a transcription.

**WhisperMerger** (job time; the GPU was released and the cache emptied before each run):

| LM Studio | Word timing | Batch size | Time | Against alone |
|---|---|---|---|---|
| No model loaded | on | 16 | 19.7 s (30.6 s as the server's first run, reading the models from disk) | 1× |
| No model loaded | off | 16 | 9.2 s | 1× |
| Model loaded, idle | on | 1 | 45.1 s | 2.3× |
| Model loaded, idle, after the run above | off | 6 | 12.3 s | 1.3× |
| Model loaded, answering requests | on | 1 | 124.6 s | 6.3× |
| Model loaded, answering requests | off | 1 | 81.8 s | 8.9× |

**Memory on the card:**
- Alone, LM Studio's engine process (`llama-server`) held 9.7 GB on the card.
- During each B the card was full (11.8 to 12.0 of 12.3 GB in use). The engine's share moved
  between 5.7 and 9.5 GB, and WhisperMerger's between 2.1 and 6.0 GB, plus up to 1.4 GB in shared
  memory. Windows moved memory back and forth as the two programs took turns.
- LM Studio's shared-memory counter stayed under 0.5 GB the whole time, so memory moved out of the
  card doesn't show there; it shows as the drop in its dedicated figure.
- During the first idle-LM transcription, the engine went down to 3.9 GB on the card, so the next
  transcription found 7.5 GB free and got batch 6. LM Studio's next request brought it back to
  9.6 GB, with a first token after 2.45 s.

**What the numbers mean:**
- **During a transcription** LM Studio runs at about a third of its speed (median 36 to 42 tokens/s
  against 117), and an answer takes about 4 times as long. Part of this is the two programs sharing
  the card's processing. The rest is memory: with WhisperMerger idle but its models still loaded,
  LM Studio still ran at 44 to 46 tokens/s.
- **After the transcription**, LM Studio stays at that speed as long as WhisperMerger keeps its
  models on the card. An idle server does, until `release-gpu`, **Use** on another model, a Benchmark
  or Shutdown (Pause frees the card only while a run is in progress).
- **Once WhisperMerger unloads its models** (about 0.3 GB stays with the server until it stops), LM Studio's speed comes back by itself, with no reload:
  97 tokens/s on the first request, 109 to 114 within 25 to 50 s, and 116 (as alone) by 75 to 100 s.
  Reloading the model gives the same 116.5 at once.
- **WhisperMerger** is 2.3 times slower with word timing when LM Studio only holds its model (batch
  1). Without word timing it is 1.3 times slower, but only because the run before it had pushed LM
  Studio's memory out. When LM Studio is answering at the same time, WhisperMerger is 6 to 9 times
  slower. The batch size depends on how much of LM Studio's memory Windows has already moved out, so
  the same file can get batch 1 or batch 6.
- Nothing failed or ran out of memory on either side.

**Still not checked:**
- Long answers and long prompts in LM Studio. Here the prompt was 300 tokens, so the first-token
  times mostly show waiting for the card, not prompt reading under memory pressure.
- How long LM Studio stays slow after a long transcription or a batch (here 1.5 to 2 minutes). Each
  recovery was measured once or twice, and LM Studio was never left idle for long before the release.
- Other LM Studio models, context lengths and settings, other cards, other drivers, and the NVIDIA
  setting that lets the card spill into system memory (left at its default).
- Whether the batch-1 transcripts differ in text from the batch-16 ones.
- Whether a Whisper model should be refused while LM Studio holds the card, like the models beside
  Whisper. That is a decision for the owner, not something to measure.

## LM Studio beside WhisperMerger: long prompts, a long run, and the text at batch 1 (2026-12-08)

A measurement only; no code changed. It closes three gaps left by the LM Studio measurement in
the entry above: how a long prompt and a longer answer fare, whether a long
transcription leaves LM Studio slow for longer, and whether a transcript written at batch 1 differs
from one written at full batch.

**Setup.** A separate checkout of `main` (415070e) ran its own server on its own port, with its own
settings file (large-v3, Portugal model large-v3, Portugal punctuation off, Remove filler words off,
no Languages I use) and its own cache, emptied before every run. The working folder and the temp
folder were in an ignored scratch folder inside the checkout, and Hugging Face was offline. Every run
had the language set to pt-PT and word timing on. The audio was a public European Portuguese video
(casual speech, music and applause, 16 kHz mono): its first 30 minutes for the long run, and a
9-minute piece with dense speech (about 1,600 words) for the batch comparison. The card was an RTX
3080 Ti (12 GB, x16, driver 621.47) on a quiet PC; other programs held about 1.0 GB. The card was in
use for about 24.5 minutes.

LM Studio loaded qwen/qwen3.5-9b the way a summarising tool uses it: `lms load qwen/qwen3.5-9b
--context-length 8192 --gpu max` (4 parallel, as `lms ps` lists it). That took 6.7 to 6.8 GB on the
card, against 9.7 GB with the default 100,096 context in the earlier measurement. Each request was
streamed through LM Studio's OpenAI-compatible chat API: about 5,750 to 5,870 prompt tokens (the
video's automatic captions with an instruction to summarise them), 500 tokens out (every request
gave all 500), temperature 0.2, `reasoning_effort: "none"` (no reasoning text came back). Each
prompt started with a different first line and a different stretch of the captions, so no request
could reuse the last one's work. First token is the time until the first answer token, which with a
prompt this long is mostly prompt reading. Tokens per second counts the tokens after the first,
divided by the time after the first. The card's memory (`nvidia-smi`) and each process's memory
(Windows' GPU Process Memory counters) were recorded every 2 s.

**1. Long prompts.** LM Studio alone, then the 9-minute piece transcribed while requests ran back to
back, then two requests with WhisperMerger idle but its models still loaded, then `release-gpu` and a
request every 20 s.

| When | Requests | Tokens/s | First token | Whole answer |
|---|---|---|---|---|
| Alone | 4 | 112.1 to 112.4 | 1.47 to 1.52 s (about 3,900 prompt tokens/s) | 5.9 s |
| During the run, before WhisperMerger had its model loaded (first 12 s) | 2 | 110.9 to 113.3 | 1.49 to 1.50 s | 5.9 to 6.0 s |
| During the run | 1 | **1.0** | 1.70 s | **503 s** |
| During the run's last 20 s, and as it ended | 2 | 43.7, 88.7 | 4.6 s, 5.1 s | 16.0 s, 10.7 s |
| Just after, models still loaded; and 30 s later | 2 | 112.8, 112.1 | 1.67 s, 1.52 s | 6.1 s, 6.0 s |
| After `release-gpu`, at 0, 20, 40 and 60 s | 4 | 111.7 to 113.3 | 1.48 to 1.74 s | 5.9 to 6.2 s |

**2. The long run.** The first 30 minutes, with LM Studio loaded and one request planned every 60 s.
On a free card the same 30 minutes took 57 s at batch 15. Here WhisperMerger got batch 1. The batch
size is fixed when the model loads, so it got batch 1 only because its models were released before
each run while LM Studio was already loaded; LM Studio loading after WhisperMerger's model wasn't
tested. The run would have taken much longer than the time allowed, so it was canceled at 7 minutes, at 89%.
- The first request went out 33 s into the run, with the run at 21%. Its first token came **394 s**
  later, when the run was canceled. It then wrote its 500 tokens at 110 tokens/s. Since requests were
  sent one after another, no other request went out during the run.
- The run went from 21% to 89% in 390 s while that request waited. That is about 3 minutes of audio
  per minute. On its own at batch 1, the 9-minute piece ran at about 9 minutes of audio per minute.
- After the cancel, with WhisperMerger's model still loaded: 109.7 tokens/s at once and 110.1 a
  minute later, with first tokens of 1.7 s. After `release-gpu`: 110.5 to 114.1 at 0, 20, 40 and 60 s.

**WhisperMerger** (job time; cache emptied and the GPU released before each run):

| Audio | LM Studio | Batch size | Time |
|---|---|---|---|
| 9-minute piece | No model loaded | 15 | 32.9 s (first run of the server, reading the models from disk), 23.6 s |
| 9-minute piece | No model loaded, `WHISPERMERGER_BATCH_SIZE=1` | 1 | 57.6 s (first run of a new server) |
| 9-minute piece | Model loaded, requests back to back | 1 | 535.5 s, 9.3 times the batch-1 run |
| First 30 minutes | No model loaded | 15 | 57.2 s |
| First 30 minutes | Model loaded, one request (above) | 1 | canceled at 89% after 427 s |

With no other program loaded, the server fitted batch 15, not 16: other programs held about 1.0 GB
and large-v3 with word-timing room needed the rest.

**Memory on the card:**
- During both runs with LM Studio the card was full (11.84 to 11.99 of 12.29 GB) and 100% busy.
  LM Studio's engine (`llama-server`) held 6.6 to 6.7 GB and WhisperMerger 4.3 to 4.9 GB. Neither
  had more than 0.3 GB in shared memory, and neither was pushed off the card as in the earlier
  measurement.
- With WhisperMerger idle and its models loaded, both fitted: 6.7 + 4.6 to 4.9 GB.

**3. The text at batch 1.** The 9-minute piece at batch 15 twice (card free), at batch 1 from the
environment variable `WHISPERMERGER_BATCH_SIZE=1` (card free), and at batch 1 from LM Studio holding memory (the
run in part 1). Words compared after lower-casing and removing punctuation, and also as written.

| Run | Words | Lines | Words different from the first batch-15 run |
|---|---|---|---|
| Batch 15, second run | 1,593 | 261 | none: the same text, lines and word times |
| Batch 1, setting | 1,591 | 262 | 2 left out; as written, 3 more differ in punctuation or a capital |
| Batch 1, LM Studio holding memory | 1,591 | 262 | the same as the batch-1 run above, line for line and time for time |

The two runs differ in two lines:
- At 1:25.9: batch 15 has "Se não fala, não sabe nada de vinhos, é tudo inventado também." Batch 1
  splits it into "Se não fala, não sabe nada de vinhos." and "É tudo inventado também." The words
  are the same.
- At 2:07.8: batch 15 has "É uma colheita de 2022 e este já tem 13,5% de alcohol." Batch 1 has
  "… e este já tem 13,5%." and leaves out "de alcohol". The speaker says "de álcool" (the next line
  is "Este é mais álcool."), so batch 15 has the words, in a Spanish-English spelling, and batch 1
  drops them.

Every other word has the same start time in both, except one 0.3 s apart. Against the video's
automatic captions (not checked by a person, so only a rough guide), batch 15 differs by 21.23% of
words and batch 1 by 21.17%.

**What the numbers mean:**
- **With an 8,192 context, LM Studio is slowed only while a transcription is actually running.**
  With WhisperMerger idle, models loaded or not, it runs as fast as alone (110 to 113 tokens/s,
  first token 1.5 to 1.7 s for about 5,800 prompt tokens). Both programs fit on the card together, so
  `release-gpu` changes nothing measurable, and there is nothing to recover from. In the earlier
  measurement, with the 100k context, LM Studio stayed at about 44 tokens/s until `release-gpu`.
- **While a transcription runs, a request barely moves.** One request wrote at 1 token per second
  for 8 minutes. Another read no prompt for 6.5 minutes, then finished in 4.5 s once the run stopped.
  In practice a request sent during a run finishes after the run. This is far worse than the
  36 to 42 tokens/s of the earlier measurement. The card was full, with neither program pushed out,
  so Windows probably had to move memory in and out each time it switched between the two. That
  wasn't measured directly.
- **WhisperMerger is slowed too:** 9.3 times slower than batch 1 alone with requests back to back,
  and about 3 times slower with one request waiting. Batch 1 on its own costs less: 57.6 s against
  23.6 s for the 9 minutes.
- **A long run doesn't leave LM Studio slower for longer.** After the 30-minute run (7 minutes on the
  card) and after the 9-minute one, LM Studio was at full speed on the first request. The run's length
  sets how long a request waits, not how long LM Studio stays slow afterwards.
- **Batch 1 changes almost nothing in the text.** Two runs at batch 15 matched exactly. Batch 1
  differed by 2 words of 1,593 (0.13%) and one sentence split, with all word times but one the same.
  The batch-1 text is the same whether batch 1 comes from the setting or from LM Studio holding
  memory. Of the two differences, one dropped real words. That is too few to call batch 1 worse in
  general. The cache ignores batch size, so a file transcribed at batch 1 comes back as that text
  later, even on a free card, until Clear cache.
- Nothing failed or ran out of memory on either side.

**Still not checked:**
- Word timing off, which is how a summarising tool that calls `transcribe --no-word-timing`
  transcribes. Every run here had word timing on.
- A long run to the end with LM Studio answering, and a request every 60 s during it: the first
  request blocked the next ones, and the run was canceled at 89% to stay within the time allowed.
- Why a request stalls almost completely here but ran at a third of its speed with the 100k context.
  Other contexts, other models and LM Studio's parallel setting (left at 4) weren't tried.
- The batch-1 text on other recordings and languages. Here it was one 9-minute European Portuguese
  piece, compared once at each batch size.
- Whether WhisperMerger should wait while LM Studio is answering, or refuse a Whisper model when the
  card has too little free memory. That is a decision for the owner, not something to measure.

## Word-timing room kept only when word timing is on (2026-12-08)

Before a run, the batch fitting kept about 1.3 GB of graphics memory free for the word-timing model,
even for a run with word timing off (`--no-word-timing`, the **Word timing** tick box off). Such runs
got smaller batches than they needed, and the models beside Whisper were refused with "needs about X
GB free" sooner than necessary, for example with LM Studio holding memory. Now the room is kept only
for a run with word timing on, for Whisper models and for the models beside Whisper alike. With word
timing on, nothing changes.

**Word timing coming on later.** Every way a model loaded for a run without word timing can then
serve a track with it goes through `transcribe_track`, which knows each track's word timing: a batch
whose projects differ, Label Track (always on), a joined project, a resumed or retried run, and a
model kept loaded between jobs (Ingest's run, then one in the app). A resume after Pause loads the
models again anyway. The Auto-detect question can only turn word timing off ("continue without word
timing"), never on. The Benchmark never runs word timing and unloads every model before and after.
- Choice: fit again at that point, not keep the room whenever word timing might come on. A model kept
  loaded between jobs can always meet a later run with word timing, so keeping the room in case it
  comes on would mean keeping it always.
- Whisper: a model loaded for a run without word timing is loaded again (a few seconds), with the room
  kept, before a track with word timing on uses it. Lowering the batch alone isn't enough, since
  CTranslate2 keeps the memory of the bigger batch it ran. It isn't loaded again when the room changes
  nothing (the same batch either way: a card with plenty free, or a word-timing model already on it).
  The batch with and without the room are both read right after the load (`_build_model`); the first
  track on that load picks one (`transcribe._load_whisper`).
- Models beside Whisper: a worker started without the room is ended and a new one started, fitted
  with it (`engines.load_model`, `EngineModel.fits_with`), when the room would change its batch by the
  free memory the worker was fitted to. When the room doesn't fit at all, the new start reads the free
  memory again and is refused, with the number for a run with word timing, if it still doesn't fit.
- A model fitted with the room keeps it for a later track without word timing: the word-timing model
  is on the card by then, in the room kept for it.

**The refusal's number.** "<model> needs about X GB free on the graphics card" gives the need at one
piece at a time, plus the room only for a run with word timing on: Parakeet Ultra needs about 1.5 GB
without word timing and 2.8 GB with it. The same goes for the message when the spill watch ends a
worker.

**Command line and MCP.** Nothing they report changes: `status`, `list-models` (with `my_languages`
and `auto_portuguese`), `get-progress`, `answer`, `release-gpu` and `shutdown` give the same fields.
The refusal text keeps its wording; for a run with `--no-word-timing` its X is lower, and fewer runs
are refused. Ingest's `transcribe … --no-word-timing --wait` now gets the larger batch and needs about
1.3 GB less free memory for a model beside Whisper. No page files changed.

**The Benchmark** keeps the room as before (Whisper and models beside Whisper), so its figures stay
comparable with the History, and they show what a transcription with word timing (the default) gets.

README: the batch-size paragraph and **Graphics memory** under Speech models beside Whisper say the
room is kept only when word timing is on, and that Whisper models are never refused for lack of
graphics memory (they drop to a smaller batch, down to 1), while the models beside Whisper are.

Tests (`tests/test_word_timing_room.py`, 12, no card): the Whisper batch with and without the room;
a Whisper model loaded without the room loaded again when word timing comes on, not loaded again when
the room changes nothing, and keeping the room when loaded with it; the Benchmark's loads keeping the
room; the engine batch and its refusal number with and without the room; a worker started without
the room started again for word timing, kept when the room changes nothing, and refused when the room
isn't there; `transcribe_track` with a model beside Whisper, without and then with word timing; the
refusal's number per run; and the run's word timing reaching every Whisper load (the language check,
large-v3's text beside a model that doesn't cover the language, CAMÕES with large-v3's Portugal
punctuation). Two older tests' stand-in for the fitting take the new argument. Whole suite: 919 tests, exit code 0.

**On the card** (RTX 3080 Ti, 12 GB, driver 621.47), after the build: a server of its own on its own
port, with its own settings and cache, Hugging Face offline, one 10-minute English track (19 pieces
of speech) with English set, batch limit 16. A small program holding part of the card's memory stood
in for another program such as LM Studio. The server's and the engine worker's graphics memory were
read 4 times a second from Windows' counters (the spill watch's), the whole card's once a second.
- Free card (about 330 MiB used): large-v3 got batch 16 with and without the room, so nothing was
  loaded again, as designed. Parakeet Ultra without word timing: batch 8.
- **Whisper, 1.5 GB held:** large-v3 without word timing ran at batch 16 (12 with the room), done in
  15 s; the card peaked at 10,626 of 12,288 MiB. Word timing on, the same loaded model: the log said
  "loading again with room for word timing", the load took about 3 s, then batch 12, done in 15 s.
  The server's shared graphics memory stayed at 82 MiB throughout, as on the free card (no spill).
- **Parakeet Ultra, about 3 GB free:** without word timing, batch 8 (the worker peaked at 1,802 MiB,
  its shared memory at 30 MiB, no spill), done in 4 s. Word timing on, the same worker: it was ended
  as designed, and the new start was refused: "Parakeet Ultra needs about 2.8 GB free on the graphics
  card, 2.8 GB is free; close other programs using it" (2.83 needed, a little under that free).
  Between the two runs, the server's voice detection had taken about 0.39 GB (342 to 732 MiB): it
  loads after the worker is fitted, so the first fit doesn't count it, and the second one does.
  Before this change, the run without word timing would have run at batch 1 and the run with it on
  the same worker.

**On the card with the Portuguese word-timing model** (1,262 MB, on disk; nothing downloaded): the
same setup, other programs holding about 1.07 GB, 39 short recordings of European Portuguese
parliament speech joined into one 655-second track with 2-second gaps (the app cut it into 25
pieces of speech).
- **large-v3, European Portuguese, 1.5 GB held:** without word timing, batch 13 (10 with the room),
  done in 20 s; the card peaked at 10,691 MiB. Word timing on, the same loaded model: "loading again
  with room for word timing (batch size 13 was fitted without it)", the load took about 3.3 s, then
  batch 10; the Portuguese word-timing model loaded and the run finished in 25.5 s, the card at
  9,942 MiB at most. The server's shared graphics memory stayed at 82 MiB (no spill).
- **Parakeet Ultra, about 3.8 GB free:** a track set to European Portuguese always goes to the
  Portugal model (large-v3), so these runs used Portuguese ("pt"), which uses the same word-timing
  model. Without word timing, batch 8 (worker peak 1,844 MiB, shared 31 MiB), done in 6.9 s. Word
  timing on: no new worker, since batch 8 still fitted with the room by the free memory it was fitted
  to (3.815 GB needed, about 3.82 free). The Portuguese model loaded beside the batch-8 worker, the
  card peaked at 11,920 of 12,288 MiB, shared memory stayed at 82 MiB (server) and 32 MiB (worker),
  done in 17.9 s.
- **Parakeet Ultra, about 3.7 GB free** (aimed so batch 8 no longer fits with the room, while batch 4
  still does after the 0.39 GB of voice detection): without word timing, batch 8 (peak 1,844 MiB),
  done in 13 s. Word timing on: finished in 25 s, the Portuguese model on the card. But a process
  under the server held up to 4,166 MiB of graphics memory during that run and after it, until the
  GPU was released, and the server's shared graphics memory rose from 80 to 310 MiB (about 230 MiB
  moved out of the card) with the card at 11,933 MiB at most.

**The same pair again, with every process's memory read by PID** (2026-12-09; the server ran from a
copy of the code with extra log lines for each fit, batch, worker start and restart; a process
holding about 8.4 GB; 3.75 GB free at the first fit):
- Without word timing: batch 8, worker peak 1,844 MiB, done in 15 s. The server went from about 340
  to 686 MiB when its voice detection loaded, after the worker was fitted.
- Word timing on: room 1.286 GB (PyTorch held 14 MiB, with 412 MiB kept in its cache). Batch 8 no
  longer fitted with the room by the first reading (3.82 GB needed), so the worker was ended: the old
  process was gone 0.04 s later, its memory counter at 0. The new fit read 3.03 GB free, and the
  reading stayed the same 0.25 and 0.5 s later, until the new worker loaded. So no memory was still
  coming back from the old worker: there is no restart delay to fix. Batch 4 needed 3.24 GB, so the
  new worker got batch 1 (2.81 GB with the room).
- **The new worker at batch 1 is the process that held the extra memory.** It ran at about 760 to
  870 MiB for 2 s, then, about 70% into the track, jumped to 2,742 MiB on the card plus 1,445 MiB in
  system memory (4.2 GB together). The spill watch ended it and the run stopped with "Parakeet Ultra
  needs about 2.8 GB free on the graphics card, 3.3 GB is free" (the free memory read after the
  worker had ended). In the run before, with a little more room, the same worker reached 4,166 MiB on
  the card, and the server lost about 230 MiB to system memory instead (the spill watch reads only the
  worker's shared memory, so that run finished). The catalogue's batch-1
  figure for Parakeet Ultra is 882 MiB (30 s English pieces); at batch 8 the same Portuguese pieces
  never went above 1,844 MiB. Which piece, and why batch 1 needs so much more, isn't known yet, nor
  whether it happens at batch 1 on a card with plenty free. The memory is the worker's own, not the
  word-timing model's: the server stayed at 686 MiB until then.
  Before this change, the first run would have got batch 4 (fitted with the room), not batch 1.

**Parakeet Ultra piece by piece** (2026-12-09; the app's worker driven directly, no server; the
track cut into the app's pieces on the processor: 25 pieces of 13 to 30 s, none silent, none longer
than 30 s; nothing else on the card unless said):
- At batch 1, one worker, the pieces in order: 790 to 880 MiB for the first 15 pieces, then 2,504 MiB
  at the 16th (piece 15) and 4,278 to 4,287 MiB for every piece after, shared memory at most 33 MiB.
  No piece is the cause: pieces 15, 16 and 18 alone in a fresh worker peaked at 869 to 879 MiB, and
  piece 18 alone with another process holding 9.25 GB (about 3 GB free) also at 879 MiB.
- The number of calls is: the same 16-second piece sent 25 times to one worker stayed at 803 MiB for
  15 calls, then 2,517 to 2,553 MiB from the 16th on. Pieces of different lengths add a second step
  (the 17th call above), to about 4.3 GB.
- At batch 4 (21 calls, the track three times): 1,253 to 1,287 MiB, then 3,006 to 3,035 MiB from the
  15th call on. At batch 8 (24 calls, the track six times, a group of one piece every fourth call): at
  most 1,844 MiB throughout, no jump. The worker sends a group of one piece through the engine's
  single-piece call (`session.run`) and a larger group through `session.run_batch`, so the batch-4
  and batch-8 runs used both.
- So a Parakeet Ultra worker at batch 1 or 4 needs about 1.7 GB more after about 15 calls than the
  catalogue says, and with mixed lengths at batch 1 about 3.4 GB more. The worker stays loaded between
  tracks and jobs, so the calls add up across them, until something ends it: a track or Auto-detect
  language check that uses Whisper, another model, Pause, `release-gpu`, Cancel or an error. This is why the restarted worker of the earlier
  pair spilled. It isn't caused by the word-timing room, which only made a batch-1 worker more likely
  in that one run.
- The catalogue figures (`modelstore._GPU_PEAK_MIB`, spike S4) were each measured in a fresh worker:
  one warm-up call, then 8 pieces of 30 s, that is 9 calls at batch 1, 3 at batch 4 and 2 at batch 8,
  for all 11 models on the card. The one exception is Canary-Qwen 2.5B's batch-8 figure, taken from
  runs in the app (2026-12-08). None of the spike's runs reached 15 calls, so this can't show in them.
  The app never sends a piece longer than 30 s (WhisperX's voice detection splits longer speech and
  joins pieces only up to 30 s), so piece length isn't the cause.
- No code changed: why the engine takes more memory after about 15 calls isn't known, and other
  models weren't checked.

**Still not checked:**
- Whether the other 10 models on the card take more memory after many calls too, and at which batch
  sizes; and whether Parakeet Ultra at batch 8 jumps later than 24 calls.
- The spill message can name more free memory than it says is needed ("needs about 2.8 GB …, 3.3 GB is
  free"), since it reads the card after the worker has ended.
- Whether the first fit of a model beside Whisper should count the voice detection the server loads
  after it (about 0.39 GB on this card), a gap from before this change. And the refusal can read
  "needs about 2.8 GB free …, 2.8 GB is free", since both numbers are rounded.

## Warning when another program holds the graphics card; the card freed after such a run (2026-12-09)

This follows the two LM Studio measurements and the word-timing room entry of 2026-12-08. With another
program holding most of the card, a Whisper run still starts, drops to a small batch (down to 1),
and both programs are several times slower while it runs. Afterwards WhisperMerger kept its models on
the card until `release-gpu`, which has no button in the app, and LM Studio with its default context
stayed at about a third of its speed until then. The owner decided five changes.

**1. The warning.** The trigger: other programs' memory (the card's used memory, from nvidia-smi,
less the server's own, from Windows' counter) cuts the batch to half or less of what the card would
give without it. The first 1.0 GB of other programs' memory counts as the desktop's (0.3 to 1.07 GB
on a quiet PC in the 2026-12-08 checks) and never warns.
- Why half, not "smaller than the cap": on a free 12 GB card, large-v3 with word timing already fits
  15, not 16, so "smaller than the cap" would warn with nothing else running. And the warning says
  both programs will be much slower: against batch 16, batch 8 took about 22% longer and batch 4 about
  77% (2026-11-09), and batch 1 took 2.4 times as long as batch 15 (57.6 s against 23.6 s,
  2026-12-08), before the two programs even compete. With large-v3 and word timing on a 12 GB card it
  warns at batch 7 or less (other programs holding about 4 GB or more); a model beside Whisper warns
  at batch 4 or 1 instead of 8. LM Studio holding a model (6.7 to 9.7 GB) gives batch 1 and the warning.
- The check runs when a model is fitted: Whisper on the first track after a load, a model beside
  Whisper when its worker starts (`transcribe.busy_card_warning`). Every track that uses the model
  reports it to its run, so a run keeps the latest answer, and a run whose model was loaded earlier
  still gets it. It is said at the start of each track, not before the run starts: the batch is only
  known once the model is on the card. A run that comes all from the cache loads nothing and says
  nothing. No warning when the card's size, its free memory or the server's memory can't be read.
- Text: "another program is using so much of the graphics card that this run and that program will
  both be much slower (other programs hold 7.7 of 12.9 GB)". "Most" became "so much … that",
  since the trigger can fire with other programs holding a third of the card.
- Where: under the progress line of Transcribe & Merge, Label Track and Batch, in the warning colour
  (`.gpu-note`); the server log (`[gpu]` or `[engine]` with the batch size); and the CLI and MCP.

**2. The card freed when such a run ends.** A transcription, a Label Track run or a batch that has
the warning when it ends unloads its models as `release-gpu` does (`routes.api.release_after_run`),
before it reads done, canceled or failed, so whoever sees it ended also sees what was freed.
- Done, canceled and failed alike: a canceled run is often one stopped for being slow, and the other
  program wants its memory back either way. Paused: a pause frees the card already, and a resume
  loads and fits the models again. A run paused or waiting for an answer that is then canceled has
  nothing loaded, so nothing is said.
- A batch frees it once, when its last project ends (also after a retry run), never between files.
- Not when another run is in progress, queued or paused (as `release-gpu`, which refuses then): that
  run's own end decides. Not for the Benchmark (it unloads every model itself). Not on a card with
  room, where the models stay loaded as before.
- The page adds, in the muted colour: "WhisperMerger unloaded its models when the run ended, to give
  the card back."

**3. Voice detection in the first fit beside Whisper.** The track is now cut into pieces before the
worker is fitted (`transcribe._engine_text`), rather than adding a size for voice detection: the fit
then reads the real free memory, whatever voice detection holds on that card (14 MiB of weights and
about 400 MiB of PyTorch's working memory on the 3080 Ti, kept for the next tracks). The Benchmark
still loads it after the worker starts, since its load times include that and stay comparable with
the History.

**4. The refusal's numbers.** Two decimals, the need rounded up and the free memory rounded down, so
a need above the free memory never reads the same: "needs about 2.83 GB …, 2.81 GB is free" where it
read "2.8 GB, 2.8 GB". After the spill watch ends a worker, the need is what the worker reached on
the card and in system memory together, plus the same 0.6 GB margin and the word-timing room (never
less than the measured need at one piece). The free memory is still read 1 s after the worker has
ended. Both leave the worker out, so the message can no longer name more free memory than needed:
the 2026-12-09 case that read "needs about 2.8 GB …, 3.3 GB is free" would now read about 6.28 GB
needed, 3.30 GB free.

**5. The batch-size comment** in `transcribe.py` no longer says the transcript is identical at every
batch size: it gives the 2 of 1,593 words and the split sentence at batch 1. Batch size stays out
of the cache key; the README says so, and that a track cached at a small batch keeps that text until
Clear cache.

**Command line and MCP.** Ingest's fields keep their meaning and values: `status` (`running`,
`gpu_busy`, `busy`, `busy_with`, `downloading`), `transcribe … --no-word-timing --wait` (`job_id`,
`question`), `get-progress` (`status`, `error`, `message`), `answer`, `release-gpu`, `shutdown`,
`my_languages` and `auto_portuguese`. Added:
- `status`: `gpu_warning`, always there while the server runs: a run in progress's warning text, or
  `null`.
- `get-progress` and `get-batch`: `gpu_warning` (text) and `gpu_released_at_end` (`true`), each only
  when there is something to say. `transcribe --wait` and `--out` return them too when the run is
  done; `transcribe --wait` and `run-batch --wait` print `warning: …` once on stderr.
- The HTTP answers (`/api/progress`, `/api/batch`) always carry both, `null` and `false` on a card
  with room.
- Behaviour Ingest sees: with LM Studio loaded, `transcribe --no-word-timing --wait` now ends with
  WhisperMerger's models unloaded, so LM Studio gets the card back without a `release-gpu` call (one
  still works: it says nothing was loaded). The next run loads them again (a few seconds). The
  refusal for a model beside Whisper reads two decimals. Without word timing the trigger is less
  likely to fire: no word-timing room is kept, so large-v3 at 4.1 GB free gets 9 against 16 and
  doesn't warn, where with word timing it gets 5 against 15 and does.

**Tests** (`tests/test_busy_card.py`, 28, no card): the trigger with the card's size or the server's
memory unknown, the desktop's 1 GB, and the half rule; a Whisper load with LM Studio holding the card
and on a free one, and the warning following the batch the run uses (word timing off then on); a
model beside Whisper at batch 1, 4 and 8; a track reporting its warning, or none; voice detection
cut before the worker starts; a job keeping the latest warning and freeing before it reads ended,
canceled and failed too, and a failing hook never failing the job; a batch freeing once at its end
and a retry starting clean; the free leaving a card with room alone, waiting for another run, and
saying nothing when nothing was loaded; `transcribe --wait`, `get-progress`, `run-batch --wait`,
`get-batch`, Label Track and `status` with the new fields, and nothing added on a card with room;
the Benchmark never freeing through the hook; the refusal's two decimals and the spill message.
Seven older tests expect the two-decimal text or the spill's new need. `conftest.py` now gives every
test an unknown card size, so no test warns because of the machine it runs on. Whole suite: 947
tests, exit code 0.

**The page** was checked in Chrome on a server of its own, with the note filled in by hand (no run,
the card being in use): the warning in the warning colour under the progress line on Transcribe &
Merge and Batch, the freed sentence in grey after it once the run has ended, no errors in the page.

**On the card** (RTX 3080 Ti, 12 GB, driver 621.47; untimed, with the desktop, a browser, a remote
desktop program and NVIDIA Broadcast open: about 1.5 GB in use before). A server of its own on its
own port, with its own settings and cache (emptied before each run), Hugging Face offline. One
3-minute English recording made with a Windows voice, written straight to a file, language set to
English, word timing on, large-v3. The CLI's `transcribe --wait --json`, with `status` read every 2 s.
- **LM Studio holding the card:** `lms load qwen/qwen3.5-9b` with its default settings (context
  100,096, 4 parallel: 6.55 GB), the card at 11,261 of 12,288 MiB. large-v3 got batch 1. The CLI printed
  "warning: another program is using so much of the graphics card that this run and that program will
  both be much slower (other programs hold 8.2 of 12.9 GB)" at the start of the track, and `status`
  gave the same `gpu_warning` from the moment the model loaded to the end of the run. Done in 31 s,
  with `gpu_warning` and `gpu_released_at_end: true` in the answer. The server log said "the run ended
  with the card busy: unloaded the speech and word-timing model(s)". Right after, `status` showed no
  model loaded and 342 MB held by the server, and the card was at 6,769 MiB: LM Studio's model and the
  desktop.
- **The same run after LM Studio unloaded its model** (card at 1,408 MiB): no warning, done in 11 s,
  no new field in the answer, and both models still loaded afterwards (4,656 MB), as before this
  change. `release-gpu` then unloaded them (342 MB left).
- Not on the card: a model beside Whisper, Label Track, a batch, and the page during a real run (all
  covered by the tests and the hand-filled page check above). LM Studio's speed during and after the
  runs wasn't measured here.

## Engine models after many calls: graphics memory per call (2026-12-09)

All 11 models beside Whisper that run on the graphics card take more graphics memory after a few
calls, and keep it until their worker ends. For four models the step passes the app's need
(`engines.need_gb`: the catalogue figure plus 0.6 GB) at every batch size, by 1,133 to 4,032 MiB:
Parakeet Ultra, Parakeet Unified English 0.6B, Canary 180M Flash and Canary 1B v2. Granite Speech 4.1
2B (batch 4 and 8) and both Qwen3-ASR models (batch 8) pass it by 205 to 605 MiB. The other runs stay
within it, because their step is small or the catalogue figure was taken after it. The step comes from
the engine's Vulkan back-end (ggml) using NVIDIA's cooperative matrix 2 extension: with it switched
off (`GGML_VK_DISABLE_COOPMAT2=1` in the worker's environment), none of the four runs tried that way
stepped up. A second card run tried the switch on all 11 models at batch 1, 4 and 8: every model then
stays within the app's need, the same calls take about 5% longer, and 32 of 504 pieces come out with
slightly different text (73 of 13,918 words). The worker now turns the feature off, and a third card
run found word error rates within 0.12 points with and without it (the end of this entry).

**How it was measured.** The app's own worker (`engines.EngineModel`, so `app.engine_worker` as the
app starts it) was driven directly, with no server, on an RTX 3080 Ti (12 GB, driver 621.47) with
nothing else loaded on it (about 1.5 GB in use by Windows and other programs), transcribe.cpp 0.5.2,
Hugging Face offline. The pieces were two 10-minute English tracks of a meeting, cut by the app's own
voice detection (`transcribe._cut_pieces`, on the processor): 36 pieces of 3 to 29 s. Each run is one
fresh worker at one batch size, sent full groups of that many pieces in turn (the pieces cycled),
English passed. The worker's own dedicated and shared graphics memory was read by its PID every 0.1 s
(the spill watch's counters), and the whole card's memory before the run, at its end and after the
worker ended. Phonon-2.5 runs on the processor and was left out.

**What the tables say.** "Catalogue" is the model's `modelstore._GPU_PEAK_MIB` figure at that batch,
in MiB. "Peak before the jump" and "Peak after it" are the worker's highest dedicated memory during a
call, before and after its first step. "Held between calls" is what the worker kept with no call
running, after the first and the last call. "Above the app's need" is how far the highest peak went
past the highest catalogue figure at that batch or a smaller one plus 0.6 GB (572 MiB): the memory the
app makes sure is free before it starts the worker. Parakeet Ultra at batch 4 was measured in the
entry before this one (1,287 MiB, then 3,035 from call 15, 1,176 MiB above the need).

**Parakeet Ultra**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 882 | 876 | 4,283 | 17 | 756 to 4,165 | 2,829 |
| 8 | 40 | 1,845 | 1,802 | 3,550 | 9 | 866 to 2,623 | 1,133 |

**Parakeet Unified English 0.6B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 862 | 857 | 4,264 | 17, 18 | 738 to 4,146 | 2,830 |
| 4 | 20 | 1,231 | 1,213 | 2,961 | 15 | 747 to 2,497 | 1,158 |
| 8 | 20 | 1,742 | 1,704 | 3,453 | 10 | 775 to 2,526 | 1,139 |

**Canary 180M Flash**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 762 | 743 | 3,704 | 20 | 342 to 3,317 | 2,370 |
| 4 | 20 | 827 | 807 | 3,237 | 8 | 410 to 2,845 | 1,838 |
| 8 | 20 | 915 | 894 | 3,869 | 6 | 495 to 3,481 | 2,382 |

**Canary 1B v2**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 1,716 | 1,633 | 5,074 | 11, 12 | 1,265 to 4,684 | 2,786 |
| 4 | 20 | 1,818 | 1,797 | 6,422 | 5 | 1,396 to 6,024 | 4,032 |
| 8 | 20 | 2,024 | 1,970 | 5,976 | 3 | 1,566 to 5,585 | 3,380 |

**Qwen3-ASR 0.6B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 2,826 | 1,431 | 1,600 | 11 | 1,135 to 1,304 | no |
| 4 | 20 | 1,893 | 1,898 | 3,121 | 6 | 1,590 to 2,822 | no |
| 8 | 20 | 2,368 | 2,380 | 3,603 | 5 | 2,064 to 3,298 | 205 |

**Qwen3-ASR 1.7B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 3,936 | 2,704 | 3,038 | 4 | 2,409 to 2,743 | no |
| 4 | 15 | 3,183 | 3,199 | 4,424 | 4 | 2,886 to 4,124 | no |
| 8 | 12 | 3,668 | 3,712 | 4,935 | 3 | 3,387 to 4,629 | 427 |

**Granite Speech 4.1 2B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 3,379 | 2,747 | 3,550 | 3, 4 | 2,549 to 3,337 | no |
| 4 | 15 | 3,623 | 3,076 | 4,781 | 2, 11 | 2,878 to 4,567 | 586 |
| 8 | 12 | 3,965 | 3,961 | 5,142 | 6 | 3,744 to 4,928 | 605 |

**Cohere Transcribe**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 25 | 4,410 | 2,644 | 4,401 | 4 | 2,468 to 4,213 | no |
| 4 | 20 | 3,988 | 2,772 | 4,545 | 2 | 2,596 to 4,349 | no |
| 8 | 20 | 4,171 | 2,945 | 4,625 | 2 | 2,769 to 4,436 | no |

**Canary-Qwen 2.5B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 5,588 | 3,776 | 5,613 | 3 | 3,394 to 5,222 | no |
| 4 | 15 | 5,500 | 4,289 | 6,072 | 2 | 3,924 to 5,682 | no |
| 8 | 12 | 6,502 | 5,987 | no jump | none | 5,585 to 5,597 | no |

**Voxtral Mini 3B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 5,683 | 5,465 | 5,781 | 11 | 5,411 to 5,731 | no |
| 4 | 15 | 6,138 | 6,138 | 6,460 | 6 | 5,948 to 6,280 | no |
| 8 | 12 | 7,088 | 6,876 | 7,088 | 4 | 6,506 to 6,728 | no |

**Voxtral Realtime 4B**

| Batch | Calls | Catalogue | Peak before the jump | Peak after it | Jumped at call | Held between calls, first to last | Above the app's need |
|---|---|---|---|---|---|---|---|
| 1 | 20 | 6,263 | 4,934 | 5,179 | 4 | 4,847 to 5,089 | no |
| 4 | 15 | 7,068 | 5,697 | 6,042 | 3 | 5,365 to 5,690 | no |
| 8 | 12 | 6,923 | 6,613 | 6,935 | 3 | 5,909 to 6,237 | no |

**What it means.**
- The step is real memory: the whole card rose by the same amount as the worker's own counter, and
  all of it came back within a second of the worker ending. The worker's shared memory stayed at
  118 MiB at most, so on a card with enough free memory nothing spilled.
- The call where it comes differs per model and batch size, and comes sooner at a larger batch: call
  2 to 4 for Cohere Transcribe and Canary-Qwen 2.5B, 3 to 12 for Canary 1B v2, 9 to 18 for the two
  Parakeet models at batch 8 and 1. It isn't a fixed time or a fixed amount of audio. It depends on
  the pieces too: Parakeet Ultra at batch 8 stepped at call 9 here, but stayed flat through 24 calls of
  European Portuguese pieces in the entry before (groups of 8, 8, 8 and 1).
- The size of the step, in memory held between calls, depends little on the batch: about 1,750 MiB
  for Parakeet Ultra and Parakeet Unified at batch 4 and 8, and two such steps at batch 1 (to about
  4,150 MiB); 2,430 to 2,940 MiB for Canary 180M Flash; 3,390 to 4,620 MiB for Canary 1B v2; 1,650 to
  1,770 MiB for Cohere Transcribe and Canary-Qwen 2.5B; about 1,220 MiB for both Qwen3-ASR models and
  1,180 to 1,690 MiB for Granite at batch 4 and 8, and 170 to 790 MiB for these three at batch 1; 210
  to 330 MiB for both Voxtral models.
- The spike behind the catalogue made 9 calls at batch 1, 3 at batch 4 and 2 at batch 8. Where it
  reached the step, its figure covers it: Cohere Transcribe steps at call 2 to 4, and its batch-1
  figure (4,410 MiB) is the 4,401 measured here after the step. Canary-Qwen 2.5B's batch-8 figure came
  from runs in the app. In the runs that pass the need, the step (or its second part) came after the
  spike's last call at that batch size: for example Canary 1B v2 at batch 4 stepped at call 5, where
  the spike made 3.
- A worker stays loaded between tracks and jobs, so in the app every model beside Whisper reaches its
  step during a normal run of a few tracks. With other programs holding graphics memory (LM Studio),
  or with the word-timing model loading after the text, the four models above can then spill.

**The cause, as far as it could be found.** The engine is a compiled library (transcribe.cpp on
ggml's Vulkan back-end), so its source couldn't be read here.
- With the back-end's memory log on (`GGML_VK_MEMORY_LOGGER=1`), Canary 1B v2 at batch 8 logged its
  buffers only while loading (1.89 GiB at most), and none during the calls, while the worker went
  from 1,566 to 5,559 MiB at call 3. So the step isn't one of the engine's own buffers: it is memory
  taken below it, most likely by the graphics driver.
- Canary 1B v2 at batch 8, five calls, with one back-end switch at a time: with
  `GGML_VK_DISABLE_COOPMAT2=1` it stayed at 1,821 to 1,902 MiB, with no step. With fusion off it
  stepped higher (6,594 MiB); with submissions serialized it stepped at call 2; with graph optimizing,
  descriptor reuse, async transfers or cooperative matrix 1 off it stepped at call 3 as before.
- With `GGML_VK_DISABLE_COOPMAT2=1` three more runs stayed flat: Parakeet Ultra at batch 1 (25 calls,
  845 MiB at most, against 4,283 with it on), Cohere Transcribe at batch 1 (8 calls, 2,540 against
  4,401) and Canary 1B v2 at batch 4 (8 calls, 1,789 against 6,422).
- Speed with it off: from the second call on, each call took about as long as with it on. The first
  call of a fresh worker was slower: 1.3 s against 0.28 s (Cohere Transcribe, batch 1) and 5.1 s
  against 0.83 s (Canary 1B v2, batch 8), probably the driver building shaders it hadn't built before.
- Why the step comes only after some calls, and not at the first, isn't known.

**The switch on all 11 models** (2026-12-09, a second card run of 13 minutes, after the merge of the
busy-card warning; the card at about 590 MiB with nothing else on it). The pieces and the way of
measuring are the same as above. For each model and batch size: a fresh worker with
`GGML_VK_DISABLE_COOPMAT2=1` (25 calls for the six faster models, 12 to 20 for four slower ones, 8
to 15 for Voxtral Realtime 4B), then a fresh worker without it on the same first groups (2 to 8
calls), for the text and the speed. At batch 8 a second fresh worker with the switch made 2 calls,
to see whether a slow first call comes back. "Peak without" is the first test's peak on the same
pieces in the same order, over the number of calls in brackets. "Same calls" adds up calls 2 onward
of the run without the switch, and the same calls with it.

| Model | Batch | Calls with the switch | Held between calls, first to last | Peak with the switch | Peak without (first test, calls) | First call with / without (s) | Same calls, time with / without (s) | Pieces with other text | Words changed |
|---|---|---|---|---|---|---|---|---|---|
| Parakeet Ultra | 1 | 25 | 725 to 727 | 845 | 4,283 (25) | 0.15 / 0.15 | 0.51 / 0.51 | 0 of 8 | 0 of 152 |
| Parakeet Ultra | 4 | 25 | 746 to 930 | 1,394 | 3,035 (21) | 0.29 / 0.32 | 0.87 / 0.93 | 0 of 16 | 0 of 463 |
| Parakeet Ultra | 8 | 25 | 774 to 965 | 1,892 | 3,550 (40) | 0.53 / 0.48 | 1.38 / 1.23 | 0 of 24 | 0 of 797 |
| Parakeet Unified English 0.6B | 1 | 25 | 717 to 718 | 836 | 4,264 (25) | 0.14 / 0.12 | 0.52 / 0.49 | 0 of 8 | 0 of 148 |
| Parakeet Unified English 0.6B | 4 | 25 | 738 to 740 | 1,205 | 2,961 (20) | 0.65 / 0.24 | 0.64 / 0.68 | 0 of 16 | 0 of 445 |
| Parakeet Unified English 0.6B | 8 | 25 | 766 to 895 | 1,821 | 3,453 (20) | 0.42 / 0.36 | 0.97 / 0.85 | 0 of 24 | 0 of 771 |
| Canary 180M Flash | 1 | 25 | 249 to 450 | 837 | 3,704 (25) | 0.37 / 0.21 | 0.52 / 0.53 | 0 of 8 | 0 of 147 |
| Canary 180M Flash | 4 | 25 | 313 to 492 | 881 | 3,237 (20) | 0.40 / 0.36 | 0.97 / 0.91 | 1 of 16 | 2 of 438 |
| Canary 180M Flash | 8 | 25 | 402 to 730 | 1,119 | 3,869 (20) | 0.52 / 0.52 | 1.00 / 1.09 | 2 of 24 | 4 of 765 |
| Canary 1B v2 | 1 | 25 | 1,155 to 1,475 | 1,864 | 5,074 (25) | 0.26 / 0.27 | 0.78 / 0.75 | 0 of 8 | 0 of 146 |
| Canary 1B v2 | 4 | 25 | 1,283 to 1,605 | 1,995 | 6,422 (20) | 0.52 / 0.53 | 1.47 / 1.46 | 3 of 16 | 3 of 431 |
| Canary 1B v2 | 8 | 25 | 1,457 to 1,797 | 2,187 | 5,976 (20) | 0.85 / 0.83 | 1.81 / 1.98 | 2 of 24 | 2 of 747 |
| Qwen3-ASR 0.6B | 1 | 25 | 1,051 to 1,190 | 1,485 | 1,600 (25) | 0.59 / 0.26 | 0.67 / 0.64 | 2 of 8 | 6 of 147 |
| Qwen3-ASR 0.6B | 4 | 25 | 1,518 to 1,688 | 1,988 | 3,121 (20) | 0.69 / 0.47 | 1.30 / 1.25 | 2 of 16 | 5 of 437 |
| Qwen3-ASR 0.6B | 8 | 25 | 1,994 to 2,177 | 2,482 | 3,603 (20) | 0.75 / 0.69 | 1.59 / 1.34 | 8 of 24 | 21 of 760 |
| Qwen3-ASR 1.7B | 1 | 20 | 2,328 to 2,594 | 2,890 | 3,038 (20) | 0.40 / 0.40 | 0.78 / 0.73 | 0 of 6 | 0 of 117 |
| Qwen3-ASR 1.7B | 4 | 15 | 2,815 to 3,003 | 3,303 | 4,424 (15) | 0.71 / 0.67 | 1.99 / 1.87 | 1 of 16 | 2 of 443 |
| Qwen3-ASR 1.7B | 8 | 12 | 3,316 to 3,508 | 3,814 | 4,935 (12) | 1.10 / 1.01 | 2.39 / 2.16 | 2 of 24 | 3 of 765 |
| Granite Speech 4.1 2B | 1 | 20 | 2,530 to 2,932 | 3,145 | 3,550 (20) | 1.28 / 0.54 | 1.12 / 1.15 | 0 of 6 | 0 of 113 |
| Granite Speech 4.1 2B | 4 | 15 | 2,810 to 3,212 | 3,425 | 4,781 (15) | 1.10 / 1.18 | 2.87 / 2.72 | 1 of 16 | 4 of 407 |
| Granite Speech 4.1 2B | 8 | 12 | 3,221 to 3,697 | 3,910 | 5,142 (12) | 1.88 / 1.73 | 3.74 / 3.50 | 1 of 24 | 4 of 719 |
| Cohere Transcribe | 1 | 25 | 2,363 to 2,699 | 2,888 | 4,401 (25) | 0.29 / 0.29 | 1.06 / 1.00 | 0 of 8 | 0 of 146 |
| Cohere Transcribe | 4 | 25 | 2,491 to 2,829 | 3,018 | 4,545 (20) | 0.70 / 0.63 | 1.96 / 1.80 | 1 of 16 | 3 of 413 |
| Cohere Transcribe | 8 | 25 | 3,014 to 3,021 | 3,210 | 4,625 (20) | 1.24 / 1.06 | 3.05 / 2.17 | 0 of 24 | 0 of 725 |
| Canary-Qwen 2.5B | 1 | 20 | 3,344 to 3,462 | 3,852 | 5,613 (20) | 0.99 / 0.43 | 0.90 / 0.95 | 0 of 6 | 0 of 114 |
| Canary-Qwen 2.5B | 4 | 15 | 3,921 to 4,193 | 4,583 | 6,072 (15) | 0.96 / 0.90 | 2.20 / 2.10 | 2 of 16 | 3 of 439 |
| Canary-Qwen 2.5B | 8 | 12 | 4,689 to 4,694 | 5,084 | 5,987 (12) | 1.41 / 1.34 | 2.72 / 2.44 | 1 of 24 | 4 of 768 |
| Voxtral Mini 3B | 1 | 20 | 5,324 to 5,373 | 5,423 | 5,781 (20) | 0.65 / 0.65 | 1.32 / 1.30 | 0 of 6 | 0 of 112 |
| Voxtral Mini 3B | 4 | 15 | 5,863 to 5,911 | 6,091 | 6,460 (15) | 1.15 / 1.16 | 2.98 / 3.00 | 0 of 16 | 0 of 394 |
| Voxtral Mini 3B | 8 | 12 | 6,421 to 6,586 | 6,945 | 7,088 (12) | 2.02 / 1.97 | 3.97 / 3.98 | 1 of 24 | 2 of 701 |
| Voxtral Realtime 4B | 1 | 15 | 4,743 to 4,915 | 5,008 | 5,179 (20) | 2.12 / 1.56 | 3.49 / 3.22 | 0 of 4 | 0 of 103 |
| Voxtral Realtime 4B | 4 | 10 | 5,207 to 5,259 | 5,611 | 6,042 (15) | 3.00 / 3.26 | 6.18 / 6.04 | 0 of 12 | 0 of 246 |
| Voxtral Realtime 4B | 8 | 8 | 5,743 to 5,920 | 6,617 | 6,935 (12) | 4.83 / 4.74 | 5.42 / 5.24 | 2 of 16 | 5 of 399 |

- **Memory:** with the switch, every model stays within the app's need (catalogue figure plus 0.6 GB)
  at every batch size. The highest peak is 6,945 MiB (Voxtral Mini 3B, batch 8), against a need of
  7,660. The large steps are gone. Memory held between calls still grew a little in most runs, from
  the first call to the last: 400 to 480 MiB for Granite, about 330 MiB for Canary 1B v2 and for Cohere
  Transcribe at batch 1 and 4, 180 to 330 MiB for Canary 180M Flash, about 190 MiB for Parakeet Ultra
  at batch 4 and 8 (at call 24 and 9), and 280 MiB or less for the others, some not at all. Shared
  memory stayed at 116 MiB at most: nothing spilled.
- Several peaks with the switch are well below the catalogue, which for these models includes the
  steps: Cohere Transcribe 2,888 to 3,210 MiB against 3,988 to 4,410, Canary-Qwen 2.5B 3,852 to 5,084
  against 5,500 to 6,502.
- **Speed:** the same calls took 63.1 s with the switch and 60.0 s without, 5% longer. Per model and
  batch it ranged from 9% faster to 19% slower, except Cohere Transcribe at batch 8: 41% slower over
  its two comparable calls (3.05 s against 2.17), and 9% slower when the median of all its later calls
  with the switch (1.19 s) is set against those two (1.08 s). Each case rests on 1 to 7 calls.
- **First call:** in eight cases the first call with the switch was 0.16 to 0.75 s slower, seven of
  them at batch 1 or 4: Canary 180M Flash, Qwen3-ASR 0.6B, Granite, Canary-Qwen 2.5B and Voxtral
  Realtime 4B at batch 1, Parakeet Unified and Qwen3-ASR 0.6B at batch 4, and Cohere Transcribe at
  batch 8 (Granite: 1.28 s against 0.54). The four cases run with the switch in the first test earlier that
  day (Parakeet Ultra and Cohere Transcribe at batch 1, Canary 1B v2 at batch 4 and 8) had no slower
  first call, and the second fresh worker at batch 8 always started within 0.11 s of the first. So the
  extra time comes once per model on a machine, not at every worker start: most likely the driver
  building the shaders and keeping them in its shader cache. It would come again after a driver update
  or a cleared cache.
- **Text:** 32 of 504 pieces came out different, 73 of 13,918 words. Most are punctuation, fillers and
  contractions ("think" or "think,", "gonna" or "going to", "Uh huh." or "Hmm."). A few are other
  words (without the switch, then with it): "shit." and "shirt.", "blood" and "upload", "forget it."
  and "think it's.", "I think it." and "every" (Cohere Transcribe), and one- or two-word pieces such as
  "Uh huh." or "like and a" written by one run and left empty by the other. Qwen3-ASR 0.6B differs most
  (12 of 48 pieces, 32 words). Both Parakeet models gave the same text at every batch size, and both
  Voxtral models at batch 1 and 4.
- The two workers with the switch at batch 8 gave the same text, word for word, for all 11 models (16
  pieces each), so the differences come from the switch (other arithmetic on the card), not from a run
  differing from itself. Whether runs without the switch repeat exactly wasn't checked. Which text is
  closer to what was said isn't known: these tracks have no reference transcript.

**Where a one-line change would set it** (no change made):
- `engine_worker.py`, in `TranscribeCpp.__init__`, before `import transcribe_cpp`:
  `os.environ.setdefault("GGML_VK_DISABLE_COOPMAT2", "1")`. The Vulkan device is set up after that
  line (`tc.backends()`), so the setting is in place in time. Only the transcribe.cpp worker runs this
  class, so Phonon's worker doesn't get it, and `setdefault` keeps a value set outside the app. The
  app's runs and the Benchmark both start their workers through `engines.EngineModel.load`, so both
  get it.
- Or the `env=` of the worker's start in `engines.EngineModel.load` (`engines.py`, line 183). That
  reaches every worker, the Phonon one too, which runs on the processor (`FERMION_DEVICE=cpu`).
- Other graphics cards: the switch turns off only ggml's use of `VK_NV_cooperative_matrix2`, an NVIDIA
  driver extension. On a card or driver without it, nothing changes. Whisper and the word-timing model
  run on CUDA in the server, not in this worker, so they aren't affected either way.

**The change: the card engine's worker turns cooperative matrix 2 off** (2026-12-09).
`engine_worker.TranscribeCpp.__init__` sets `GGML_VK_DISABLE_COOPMAT2=1` with `os.environ.setdefault`
before `import transcribe_cpp`, so it is in place before the Vulkan device is set up. Only the
transcribe.cpp worker runs this; Phonon's worker doesn't get it.
- **Turning it back on:** ggml turns the feature off for any value of the variable, 0 too. On the card,
  Canary 1B v2 at batch 8 with `GGML_VK_DISABLE_COOPMAT2=0` set stayed at about 1,750 MiB, like the
  switch at 1, while the worker as `main` had it went to 3,285 MiB at call 4. So the worker removes a 0
  set outside before the engine starts, which turns the feature back on. On the card, the same run with
  0 set then went to 3,571 MiB at call 4. Any other value set outside is kept. The README says
  how to set it (**Graphics memory** under Speech models beside Whisper).
- Tests (`tests/test_coopmat2_switch.py`, 4, no card; stand-in `transcribe_cpp` and `fermion`
  modules): the variable is 1 when the card engine looks up the device, a 0 set outside is removed, any
  other value is kept, and Phonon's worker leaves it unset. The first fails without the change. Whole
  suite: 951 tests, exit code 0.

**Accuracy with and without the switch** (2026-12-09, a third card run of about 15 minutes, Ingest
off the card, the PC not kept quiet, so no timing claims). Each model ran twice, each time in a fresh
worker at batch 8: once as changed (the switch set), once with the variable removed before the engine
loaded (as `main` had it; its memory peaks, such as 5,796 against 2,205 MiB for Canary 1B v2, confirm
the feature was on). Each model ran only on the languages the app lists for it:
- The public test sets with reference transcripts: English parliament speech, a meeting and read
  sentences (three sets, 258 pieces, about 29 minutes); Spanish, French and German parliament speech
  (177 pieces, about 29 minutes); Italian read sentences (24 pieces, about 5 minutes); and two
  European Portuguese sets, parliament speech and interviews (206 pieces, about 19 minutes). Their
  pieces are 30 s or less and were sent as they are, eight at a time, with the set's language.
- Three European Portuguese talks with human-made subtitles (40 minutes in all), cut into the app's
  pieces by its own voice detection (104 pieces), for Parakeet Ultra, Canary 1B v2, Cohere
  Transcribe and both Qwen3-ASR models. A talk is scored as a whole: all its pieces' text against the
  whole reference.
- Scoring: the language round's normaliser, the same for both runs (lower case, punctuation removed,
  hesitation sounds such as "uh" and "um" removed). It doesn't write numbers out, so the table also
  gives the word error rate over the short pieces where neither the reference nor either run wrote a
  digit, which takes number writing out of the comparison.
- Not run: Voxtral Mini 3B and Voxtral Realtime 4B. The run stops before a model once 760 s of card
  time are used, and the nine models before them took 858 s.

| Model | Sets | Words | Error rate with the switch | Without | No-digit pieces, with | Without | Pieces with other text | Short pieces with fewer / more errors with the switch | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| Parakeet Unified English 0.6B | English | 4,578 | 6.23% | 6.23% | 6.02% | 6.02% | 1 of 258 | 0 / 0 | the same |
| Canary 180M Flash | English, Spanish, French, German | 8,915 | 10.36% | 10.24% | 9.97% | 9.83% | 3 of 435 | 1 / 2 | the same but for one empty piece |
| Parakeet Ultra | all six | 17,647 | 11.19% | 11.17% | 12.34% | 12.34% | 8 of 769 | 1 / 1 | the same |
| Canary-Qwen 2.5B | English | 4,578 | 6.36% | 6.25% | 6.11% | 5.99% | 10 of 258 | 3 / 6 | slightly worse |
| Canary 1B v2 | all six | 17,647 | 12.46% | 12.44% | 13.62% | 13.59% | 14 of 769 | 1 / 4 | the same |
| Qwen3-ASR 0.6B | all six | 17,647 | 16.94% | 16.85% | 16.68% | 16.61% | 72 of 769 | 13 / 18 | slightly worse |
| Qwen3-ASR 1.7B | all six | 17,647 | 13.20% | 13.08% | 13.79% | 13.66% | 51 of 769 | 9 / 16 | slightly worse |
| Cohere Transcribe | all six | 17,647 | 10.29% | 10.29% | 11.15% | 11.14% | 10 of 769 | 2 / 2 | the same |
| Granite Speech 4.1 2B | English, Spanish, French, German | 8,915 | 6.71% | 6.76% | 6.37% | 6.41% | 16 of 435 | 6 / 8 | the same, slightly better in French |

"All six" is English, Spanish, French, German, Italian and Portuguese, the talks included.

**What it means.**
- Per model the switch moves the error rate by 0.12 points at most, either way (Granite 0.05 better,
  Qwen3-ASR 1.7B 0.12 worse), and the no-digit figures move the same way. Over all nine models it adds
  54 errors in 115,221 words (0.05 points).
- Where a short piece's text changes, the switch's text has more errors a little more often: 57
  pieces against 36, most of them from the two Qwen3-ASR models (34 against 22). For any one set the
  largest change is 0.93 points (Granite, French, better with the switch); the others stay within
  0.65 points.
- Most changed words are small (without the switch, then with it): "They are" and "They're",
  "lançámos" and "lançamos", "characterization" and "characterisation", "can" and "could", "Sacks"
  and "Sachs". A few pieces change more, either way:
  - Worse with the switch: Canary 180M Flash left a meeting piece empty ("You know, it's not, it's not
    the end of the world."); Qwen3-ASR 0.6B wrote "polítec" followed by an end-of-text token and an
    English sentence about human rights into a Portuguese parliament piece; Granite wrote "No es una
    pregunta" in place of "La propuesta" in a Spanish piece.
  - Better with the switch: in two French parliament pieces Granite wrote words the speaker didn't
    say either way, and the switch's text had 8 and 4 fewer errors; Qwen3-ASR 1.7B wrote
    "arrendamento" where it had "alugamento".
- So the switch leaves accuracy the same for six of the nine models, and slightly worse for both
  Qwen3-ASR models and Canary-Qwen 2.5B, by about a tenth of a point.
- Not a timed measurement, since the PC wasn't kept quiet: each model's whole run with the switch,
  load and first call included, took 8 to 26% longer than without (458 s against 399 s over the nine
  models, 15%). The second card run, with the PC quiet, measured 5% on the same calls with mixed pieces;
  these runs sent mostly full groups of long pieces.

**Still not checked:**
- Accuracy with the switch for Voxtral Mini 3B and Voxtral Realtime 4B (left out by the card-time
  limit), and at batch 1 and 4 (the accuracy run used batch 8).
- Speed with the switch over a whole run on a quiet PC, with long pieces: the accuracy runs took 8 to
  26% longer with it, the second run's same calls 5%.
- More than 25 calls with the switch: held memory still grew by up to 480 MiB, in one run at call 24.
- Other NVIDIA cards and drivers. AMD and Intel cards don't have cooperative matrix 2, so the switch
  changes nothing there, but no run was made on one.
- A run in the app with the server's voice detection and the word-timing model on the card beside the
  worker.

## Cooperative matrix 2 switch: speed over a whole run in the app (2026-12-09)

A timed measurement only; no code changed. Over a whole transcription in the app, the switch
(`GGML_VK_DISABLE_COOPMAT2=1`, the worker's default since the entry above) costs 1% of the job's
time over the 11 card models, and 3% of the time the model spends on its calls. Per model it ranges
from 13% slower (Cohere Transcribe, the same in all four of its runs) to 7% faster (Voxtral Mini 3B).
For eight models the job time moves by 5% or less either way. The 8 to 26% the accuracy run
suggested didn't come back on a quiet PC, so it most likely came from the busy PC. This answers the
entry above's open item on speed over a whole run on a quiet PC, at batch 8 with word timing off.

**How it was measured.** A separate checkout of `main` (1c674b8) ran its own server on its own port,
with its own settings file (a copy of the owner's: large-v3, Portugal punctuation on) and its own
cache. The working folder and the temp folder were in an ignored scratch folder inside the checkout,
and Hugging Face was offline. The card was the RTX 3080 Ti (12 GB, driver 621.47) on a quiet PC: about
590 MiB in use before the server started, about 890 MiB with the server idle. LM Studio was open with
nothing loaded, and Ingest was off the card. The card was in use for about 7.5 minutes.
- Each run was a full app transcription through the CLI's `transcribe --wait` path, with the model in
  use (`use-model`), word timing off, the cache emptied and the GPU released (`release-gpu`) before
  it. On a free 12 GB card every model gets batch 8 (its need there is at most 8.0 GB, 9.3 GB with
  word timing's room), so batch 8 and the app's own batch were the same run.
- Inputs: the first 9 minutes of a European Portuguese talk for the seven models that list
  Portuguese, sent as `pt` (with `pt-PT` the app hands the track to the Portugal model instead), and
  a 10-minute English meeting track for the four English-only models. The app's voice detection cut
  them into 25 pieces (4 calls of up to 8) and 19 pieces (3 calls).
- "Off" runs had the variable unset, as the app runs by default (the worker then sets it to 1). "On"
  runs had `GGML_VK_DISABLE_COOPMAT2=0` in the server's environment (the worker then removes it). The
  memory peaks confirm it: Canary 1B v2 reached 6,632 MiB with the feature on, 2,197 MiB with the
  switch.
- Order per model: off, on, on, off. The two first runs of seven models were within 3% by the wall
  clock, which skipped their repeat at first. That clock moves in steps of 1 s (the CLI checks
  once a second), too coarse for 3 to 9 s runs, so their repeats were run straight after, and every
  model has all four runs. A 30-second warm-up run came first and isn't counted.
- The times: "Job" is the server's own time for the job (`elapsed`, to 0.1 s), from the start to the
  transcript written. "Calls" adds up the worker's own time for each call (`run_s`), read by a
  launcher in the scratch folder that logged them without changing the app's code. "Per call" is the
  median full call of 8 after the first, averaged over the runs (1 or 2 calls per run). The percentages
  are how much longer the switch took than the feature on: plus is slower with the switch.

| Model | Input | Pieces in calls | Job, switch (s) | Job, feature on (s) | Job | Calls, switch (s) | Calls, feature on (s) | Calls | Per call, switch / on (s) | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|
| Parakeet Ultra | Portuguese | 25 in 4 | 5.8, 4.8 | 5.9, 4.9 | -2% | 3.31, 2.46 | 3.33, 2.52 | -1% | 0.91 / 1.00 | 1,724 / 1,824 |
| Canary 1B v2 | Portuguese | 25 in 4 | 5.5, 5.8 | 5.8, 5.9 | -3% | 2.98, 3.02 | 3.17, 3.24 | -7% | 1.04 / 1.21 | 2,197 / 6,632 |
| Qwen3-ASR 0.6B | Portuguese | 25 in 4 | 5.9, 5.6 | 5.6, 5.1 | +7% | 3.14, 3.17 | 2.90, 2.86 | +10% | 1.07 / 0.92 | 2,473 / 2,382 |
| Cohere Transcribe | Portuguese | 25 in 4 | 8.5, 8.5 | 7.3, 7.7 | +13% | 4.55, 4.53 | 3.73, 3.89 | +19% | 1.43 / 1.19 | 3,215 / 4,714 |
| Qwen3-ASR 1.7B | Portuguese | 25 in 4 | 8.3, 8.0 | 8.4, 7.8 | +1% | 4.72, 4.72 | 4.43, 4.40 | +7% | 1.56 / 1.50 | 3,808 / 4,930 |
| Voxtral Mini 3B | Portuguese | 25 in 4 | 13.1, 13.2 | 14.3, 13.9 | -7% | 7.66, 7.63 | 8.02, 7.90 | -4% | 2.52 / 2.51 | 6,837 / 7,088 |
| Voxtral Realtime 4B | Portuguese | 25 in 4 | 22.2, 22.8 | 22.0, 21.8 | +3% | 16.23, 16.56 | 16.14, 16.15 | +2% | 5.41 / 5.33 | 6,630 / 6,950 |
| Parakeet Unified English 0.6B | English | 19 in 3 | 3.7, 3.3 | 3.5, 3.7 | -3% | 1.06, 0.93 | 0.92, 1.04 | +1% | 0.46 / 0.43 | 1,694 / 1,704 |
| Canary 180M Flash | English | 19 in 3 | 3.2, 3.4 | 3.3, 3.1 | +3% | 1.28, 1.32 | 1.28, 1.26 | +2% | 0.51 / 0.51 | 794 / 894 |
| Granite Speech 4.1 2B | English | 19 in 3 | 8.6, 7.9 | 8.0, 8.4 | +1% | 4.52, 4.50 | 4.19, 4.18 | +8% | 1.85 / 1.74 | 3,910 / 3,989 |
| Canary-Qwen 2.5B | English | 19 in 3 | 7.8, 7.5 | 7.2, 7.4 | +5% | 3.40, 3.42 | 3.16, 3.18 | +7% | 1.35 / 1.28 | 5,208 / 6,531 |
| All 11 | | | 91.7 | 90.5 | +1% | 52.55 | 50.95 | +3% | | |

The job times with the switch are the first and last run of each model, those with the feature on the
second and third. "All 11" adds up the averages.

**What it means.**
- Over a whole run the switch costs little: 1.2 s more in 91 s of jobs over the 11 models, 1.6 s more
  in 52.6 s of calls. Most of a job here is the same work either way (reading the file, voice detection,
  loading the model), so a model's calls make up 28 to 73% of its job.
- The model's calls move more than the job: the switch's calls are 7 to 19% slower for five models
  (Cohere Transcribe, Qwen3-ASR 0.6B and 1.7B, Granite, Canary-Qwen 2.5B) and 4 to 7% faster for two
  (Voxtral Mini 3B, Canary 1B v2); the other four are within 2%. For Cohere Transcribe and Granite the
  two runs of each kind agree within 0.16 s, so their difference is real. Canary 1B v2 is faster with
  the switch, where its memory stays at about 2.2 GB instead of stepping to 6.6 GB.
- The first call was no slower with the switch: within 0.2 s of the feature on, for every model. The
  second card run found a slower first call once per model, most likely while the driver built and
  kept the shaders; they were in its cache by now.
- How this fits the earlier figures: the second card run measured 5% on the same calls, with mixed
  pieces and the PC quiet; here the calls take 3% longer over a whole app run. The accuracy run's 8 to
  26% (whole model runs, load and first call included, the PC not quiet) didn't come back: no model is
  more than 13% slower here in its job, or 19% in its calls.

**Still not checked:**
- Batch 4 and 1: on a free 12 GB card every model gets batch 8, so only batch 8 ran. Smaller
  batches come when other programs hold part of the card.
- Word timing on, and longer recordings. With 3 or 4 calls per run, Canary 1B v2, Cohere Transcribe,
  Qwen3-ASR 1.7B and Canary-Qwen 2.5B reached the memory step that comes with the feature on (their
  peaks rose by 1.1 to 4.4 GB), while both Parakeet models and Canary 180M Flash didn't (within 100 MiB
  of the switch's). In the first test, at batch 8, those three stepped at call 6 to 10; after it, their
  calls could change speed.
- The per-call figures rest on 1 or 2 full calls per run, 2 to 4 per model and kind.
- Other NVIDIA cards and drivers.

## Cooperative matrix 2 switch: accuracy for the Voxtral models and at batch 1 and 4 (2026-12-10)

A measurement only; no code changed. It fills two gaps the accuracy run of 2026-12-09 (in "Engine
models after many calls" above) left open. The switch (`GGML_VK_DISABLE_COOPMAT2=1`, the worker's
default) leaves accuracy the same for Voxtral Mini 3B and Voxtral Realtime 4B at batch 8. At batch 1
and 4, Qwen3-ASR 0.6B, Qwen3-ASR 1.7B and Canary-Qwen 2.5B come out the same or very slightly better
with it, on one English set. Over all eight comparisons the switch's text has 12 fewer errors in 18,326
words.

**How it was measured** (card run of 408 s, Ingest off the card, LM Studio closed, the card at about
1,080 MiB before; not timed, so no speed claims). The method is the same as on 12-09:
- Each run started a fresh engine worker (`app.engine_worker`, the app's own) and sent fixed groups of
  pieces at a fixed batch size. "With" runs had the variable unset, so the worker set it to 1. "Without"
  runs had it at 0, which the worker removes, so the feature was on as `main` had it before 12-09.
- The feature's state was confirmed two ways. ggml's start-up line in each worker's log said
  `matrix cores: NV_coopmat2` in every "without" run and `KHR_coopmat` in every "with" run. The memory
  peaks were higher without the switch in every pair: for example 4,406 against 3,285 MiB for Qwen3-ASR
  1.7B at batch 4.
- Pieces were sent as they are (30 s or less) with their set's language, and a group never mixed sets.
  Both sides of each comparison got the same pieces.
- The Voxtral models (batch 8): the first 24 pieces of each of nine public test sets with reference
  transcripts (216 pieces, 4,681 words). The sets are English parliament speech, a meeting and read
  sentences; Spanish, French and German parliament speech; Italian read sentences; and two European
  Portuguese sets, parliament speech and interviews. Both models list all six languages.
- Batch 1 and 4: the English parliament set, all 66 pieces (1,494 words). It is a language all three
  models list, and the only one Canary-Qwen 2.5B lists.
- Scoring: the language round's normaliser, as on 12-09. The no-digit figures leave out the pieces where
  the reference or either run wrote a digit.

| Model | Batch | Pieces | Words | Error rate with the switch | Without | No-digit pieces, with | Without | Pieces with other text | Pieces with fewer / more errors with the switch | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| Voxtral Mini 3B | 8 | 216 | 4,681 | 10.51% | 10.60% | 10.90% | 11.02% | 14 | 2 / 2 | the same |
| Voxtral Realtime 4B | 8 | 216 | 4,681 | 10.98% | 10.98% | 11.15% | 11.18% | 8 | 2 / 3 | the same |
| Qwen3-ASR 0.6B | 4 | 66 | 1,494 | 5.15% | 5.22% | 5.20% | 5.27% | 2 | 1 / 0 | the same (one error fewer) |
| Qwen3-ASR 0.6B | 1 | 66 | 1,494 | 5.15% | 5.22% | 5.20% | 5.27% | 3 | 1 / 0 | the same (one error fewer) |
| Qwen3-ASR 1.7B | 4 | 66 | 1,494 | 4.89% | 4.95% | 4.99% | 5.07% | 2 | 1 / 0 | the same (one error fewer) |
| Qwen3-ASR 1.7B | 1 | 66 | 1,494 | 4.82% | 4.89% | 4.92% | 4.99% | 1 | 1 / 0 | the same (one error fewer) |
| Canary-Qwen 2.5B | 4 | 66 | 1,494 | 4.75% | 4.75% | 4.42% | 4.42% | 3 | 0 / 0 | the same |
| Canary-Qwen 2.5B | 1 | 66 | 1,494 | 4.62% | 4.89% | 4.28% | 4.56% | 3 | 2 / 0 | slightly better with the switch |

**What it means.**
- Voxtral: the switch changes the text of 14 of 216 pieces for Voxtral Mini 3B and 8 for Voxtral
  Realtime 4B. The changes go both ways, and the totals are 492 against 496 errors and 514 against 514.
  Most changes are commas, capitals or one word. The largest single change was in a meeting piece, where
  Voxtral Mini 3B wrote "Look at all this stuff" with the switch and "Let me do this stuff" without it
  (3 errors fewer with the switch). In two Portuguese parliament pieces, Voxtral Mini 3B wrote the
  opening words in one run and left them out in the other. One piece came out 4 errors worse with the
  switch, the other 6 better. Per set, the largest move is 0.99 points (Voxtral Realtime 4B, Portuguese
  interviews, worse with the switch), then 0.88 points (Voxtral Mini 3B, the meeting, better with it).
- Batch 1 and 4: at most 3 of 66 pieces change. In each case the switch's text has the same number of
  errors or fewer, by 0 to 4 errors per comparison. The changes are a comma, "Do not" against "Don't", a
  name's spelling, or a dropped "in 2008" (without the switch).
- On 12-09 at batch 8 these three models came out about a tenth of a point worse with the switch,
  across all their languages. Here, on this one English set at batch 1 and 4, they don't. This set
  alone can't tell whether that comes from the batch size or from the set: the differences on both
  days are a handful of errors.
- So for all 11 card models the switch either leaves accuracy the same or moves it by about a tenth of
  a point either way. No model, batch size or set showed a larger move.

**Still not checked:**
- Batch 1 and 4 on the other languages and sets: the card budget allowed one set (66 pieces).
- The Voxtral models on the rest of the sets (216 of the 769 pieces the 12-09 run used), at batch 1 and
  4, and on the three Portuguese talks.
- Whether runs without the switch repeat their text exactly (12-09 showed that runs with it do, at
  batch 8).
- Other NVIDIA cards and drivers.

## Busy-card warning: "can", not "will" (2026-12-10)

The warning now reads "another program is using so much of the graphics card that this run and that
program can both be much slower while that program is working" (it said "will both be much slower").
Ingest's check that day, with LM Studio's model loaded but idle (other programs at 7.9 and 7.7 of
12.9 GB), ran two short English clips no slower than on a free card. Both runs still carried
`gpu_warning` and `gpu_released_at_end: true`, and the texts were right. The slowdown measured on
2026-12-08 came with LM Studio working. Changed: `BUSY_CARD_WARNING` in `app/transcribe.py`, the
`get_progress` description in `actions.py` (CLI and MCP) and the README. Tests: 951, exit code 0.

## A loaded model re-checks the card at each run's start (2026-12-14)

A speech model kept loaded between runs used to keep the batch size it was fitted to at load, even when
another program took or freed graphics memory afterwards. Now the first time a run (a job: Transcribe &
Merge, Label Track, the CLI's and MCP's `transcribe`; or a batch run, each retry included) uses a model
loaded before it, the model's fit is checked against the card as it is now
(`transcribe.card_moved`). The fit's free memory is moved by what other programs took or let go of since
(their share is the card's used memory less WhisperMerger's own, the engine worker included), and the
model's own fit is run on it with the word-timing room it kept. The model loads again when that fit
comes out smaller, or when the busy-card warning would now appear or clear. A fit that would only come
out bigger, WhisperMerger's own memory growing, or a card that can't be read keeps the model. A model
beside Whisper that no longer fits at all stops the run with the usual "needs about X GB free".
Whisper models (`_load_whisper`) and models beside Whisper (`_engine_text`) both do it; the Benchmark
loads its models itself and doesn't. The check runs once per run (`card_warnings` now marks the run's
start), never mid-run.

Checked: 13 new tests in `tests/test_card_recheck.py` with the card's readings faked: both directions
and "unchanged, no reload" for Whisper and for a model beside Whisper (stand-in worker), WhisperMerger's
own memory growing, a fit that would grow by one, one check per run, none outside a run, an unreadable
card, a model beside Whisper that no longer fits, and the run boundary through a job and a batch run. 9
of them fail with the check switched off.

Not checked: a real card (this job had none). Card session to run, with LM Studio or another program
that can hold about 7 to 8 GB, watching the server log (`backend\tmp\server.log`). Each run needs a
clip it hasn't transcribed yet, or **Clear cache** first: a track from the cache loads nothing.
1. Room, then squeezed: on a free card run a short clip (`transcribe --wait`): no warning, and the
   model stays loaded. Load a model in LM Studio. Run the clip again: the log says "loading again at
   this run's start", the run warns, and the batch is small.
2. Squeezed, then room: a warned run unloads its models when it ends unless another run is in
   progress, so keep one waiting. With LM Studio's model loaded, start a run on a file of a few
   minutes, then at once a second run on a short clip (it waits for its turn). Unload LM Studio's
   model while the first run works. The second run's log says "loading again", it gives no warning,
   and its batch is back to the full size (14 for large-v3 on a 12 GB card).
3. Unchanged: on a free card run the clip twice: no "loading again" line on the second run.
4. Steps 1 to 3 again with a model beside Whisper in use (for example Parakeet Ultra, `use-model`).
5. On a free card run a clip, load LM Studio's model, then run a Batch of two files: one "loading
   again" line, at the first file only.

Review fixes (same day):
- The check now runs the fit on both readings, the one the model was fitted with and the card now,
  and compares the two. Before, a Whisper model compared its stored batch, which came from a reading
  taken a moment earlier while the model was built: two readings on either side of a step made the
  next run load again with nothing changed.
- A Whisper model now loads again only when its batch would come out two or more smaller, or when the
  warning would appear or clear. One step (0.37 GB) is within the fit's own headroom: it counts 0.37 GB
  a batch item where ~0.32 was measured (0.7 GB over at 14), and 15 ran on a free 12 GB card with 2 GB
  to spare (2026-12-05). A model beside Whisper still loads again at one step down (8 to 4 halves it,
  and its margin covers measured variation, not a spare step).
- When Windows can't report the engine worker's memory, the check counts that as no change
  (`gpu_memory_mb(exact=True)`); before, the worker's memory counted as another program's.
- 4 new tests in `tests/test_card_recheck.py` (two readings across a step, the threshold, the warning
  appearing or clearing within one step, the unreadable worker); the one-step test now expects no load.

## Two ticked tracks of one file with the same speaker name are refused (2026-12-14, #43)

*Replaced on 2026-12-15: such a run now starts, see "Same-named tracks of one file get their track
number" below.*

After the merge every line keeps only its speaker's name, so two tracks of one file with the same name
couldn't be told apart (Remove speaker, Include, renaming, a line's own-track play, safe cut times).
Such a run is now refused before it starts: two or more ticked tracks of one file whose names match
with the spaces around them left out, upper and lower case alike. Unticked tracks don't count, and the
same name in different files joined into one transcript stays allowed (one person across files). The
rule and its message live in `app/speaker_names.py`: `Two ticked tracks in "a.mov" are both named
"Host": give each track its own speaker name.`, with `In project "X", two ...` for Batch.
- Page: Transcribe & Merge and Batch mark the clashing name boxes in the error colour while names are
  typed and tracks ticked, with the message under the file's tracks; **Transcribe & Merge** and **Run
  batch** refuse with it (Batch checks every file of every project first).
- Server: `/api/transcribe` and `/api/batch` refuse with 400 and the same message; a batch with a
  clash in any project starts nothing.
- CLI and MCP: `transcribe` and `run_batch` refuse with the message as it is (no status code), before
  a run is started; the `names` descriptions say so.
- A line's own-track play map (`trackOf` in app.js) is built from ticked tracks only, so an unticked
  track with a ticked track's name no longer takes over its microphone.
- The same name on different track numbers across joined files doesn't break that map: a result of
  several files has no per-line audio at all (Transcribe & Merge previews one file only; a batch
  project gives its source only when it has one file).

Checked: 17 new tests in `tests/test_same_speaker_name.py` (case and space variants, unticked
duplicates, the same name across joined files, the Batch refusal naming the project with nothing
started, the CLI and MCP messages, and the page's copy of the rule run in Node against the server's).
In the browser (Opera, muted, port 8811): both pages mark both boxes and show the message, unticking
clears it, and both run buttons refuse with the message. During that check one Batch start slipped
through before the name was typed (the browser tool missed the box): it loaded Whisper large-v3 on the
card for a few seconds on a 2-second test tone, was canceled, and the models were released at once
(`release-gpu`: back to 312 MB); the rest of the check ran with the batch start blocked in the browser.

A first version of these tests posted the allowed runs without the transcription stand-in, so in one
full suite run their background runs used the real transcription code (it may have loaded a speech
model on the card until the run ended); the tests now use the stand-in and wait for those runs.

Full suite after both changes: 981 passed (951 before, 13 for the card re-check, 17 here), exit code 0.

Label Track is unchanged: its names are one per speaker already, so the rule doesn't apply there.

Test runs and the system temp folder (review fix, same day): pytest's output capture made two empty
`tmp…` files in the system temp folder at the start of every run, before `conftest.py` pointed the temp
folder at `.test-tmp`, and removed them at the end. The scratch setup moved from `conftest.py` to
`backend/wm_test_scratch.py`, a plugin that `backend/pytest.ini` loads first (`-p`), so those files now
go in `.test-tmp` too; the folder is removed when the process ends, after pytest has closed them.
`pythonpath = .` in the same file lets plain `pytest` find the plugin as well as `python -m pytest`.
`tests/test_no_system_temp.py` now lists its stand-in system temp folder from inside its own test
session, where these files showed (it failed on the old setup).
Proof: the system temp folder held no `tmp…` files before a full run, while it ran (the two
capture files were in `.test-tmp\temp`) or after it, and `.test-tmp` was gone at the end.

Full suite after the review fixes and the merge with main (#45): 999 passed, exit code 0.

## Export preview, and the settings changeable in the Export pop-up (2026-12-14, #45)

**What it does now.**
- The Export pop-up (it was a summary) lets you change every setting it lists: formats, folder,
  subtitle limits, safe cut times, padding, edited-line timing, speaker names, timestamps in TXT,
  hidden speakers and filler words. They are the page's own settings: a change there sets the Export
  panel's field and is saved as the panel saves it; hidden speakers are the editor's Include choice
  (the editor is drawn again), and filler words the app's Remove filler words setting. The lines
  count, the lines edited count and the no-timing warning stay as they were.
- Beside the settings, a preview: one tab per ticked format, in the boxes' order, the first ticked
  one open. It comes from `POST /api/export-preview`, which writes the whole file with the same code
  as Export (`_render` in `routes/api.py`, now split into `_body`) and cuts the stretch out of that
  text, so it can't differ from the file. Asked at once on opening, then 250 ms after the last
  change; an older reply is dropped and the old sample stays, dimmed, until the new one comes.
- The stretch (`export.preview_stretch`): six lines in a row of the lines as written (hidden
  speakers left out, filler-only lines dropped, in start order). With two or more speakers, it
  starts on the line before a speaker change: the first such six with two changes, else with one.
  With one speaker, the start. Above the sample: "From 1:10 (lines 8-13)", numbered as the file
  writes them; for SRT the subtitle numbers, "From 1:10 (subtitles 14-22)" (fix after review). A JSON sample stops after 60 lines of text.
- "Don't show again" works as before. There was no way to turn the pop-up back on, so each Export
  panel now shows **Show the Export pop-up again** while it is skipped.
- CLI and MCP: `export --preview` (`preview=true`) writes nothing and returns `previews`, one per
  format, with `sample`, `from`, `first_line`, `last_line`, `lines`, `start` and `cut_short`. The
  CLI prints each sample under "SRT: From ...".

**Checked.**
- 964 tests pass (13 new, exit code 0). `tests/test_export_preview.py`: for 7 sets of export options, each format's preview
  is the part of the file `/api/export-to-folder` writes that holds those lines (TXT lines, CSV rows
  and JSON segments read back from the file; SRT whole subtitles in the file's numbering with the
  stretch's words); the same with Remove filler words on, with a speaker left out, and with `raw`;
  the stretch with one speaker, one change, two changes, and two changes found later than the first
  single change; one line, no lines, JSON cut short, refusals; and `export --preview` through the
  actions, the CLI and MCP, writing nothing.
- In Opera (headless, muted, 1366x768) against a server on a spare port: a 17-line two-speaker
  transcript pasted into Edit Transcript; the pop-up fits the window (also with the no-timing
  warning); ticking TXT and JSON adds tabs; typing a new Chars/line sends one preview request and the
  SRT preview re-splits; Show speakers off, a speaker left out, and Remove filler words on each change
  the preview and the line count; the panel behind and the saved settings follow; Export with a
  folder writes a TXT whose lines 8-13 equal the preview; Don't show again then exports at once;
  Show the Export pop-up again brings it back.

**Not checked.** Transcribe & Merge and Label Track editors in the browser (they use the same panel
code; only Edit Transcript was opened). A very long transcript's preview speed (each update sends
the whole transcript and writes the file three times on the server). No graphics card was used.

## Progress bars glide between the server's figures (#44, 2026-12-14)

Every progress bar that waited for the next figure now moves between them: Transcribe & Merge,
Batch (the overall bar, each project and each file), Label Track and Benchmark. Model download bars
are unchanged (they already move by bytes).
- The server says where the current step ends: `step_end` in `/api/progress/{id}` and in
  `/api/batch/{id}` (the batch, each project, each file), a fraction like `progress`. Steps: the
  extraction and model load (they start the first track's step), each track's first pass (with the
  punctuation pass on) or transcription (to 90% of its share), its word timing (the rest), and for
  Transcribe & Merge and joined Batch projects the merge (99% to 100%; per-file rows and Label Track
  have no merge share); Label Track: each speaker; Benchmark: each model (the preparation and warm-up
  start the first). While a run waits for another run or a model download, `step_end` equals
  `progress`, so the bar holds. It is sent in every state: 0 while queued and 1 once done. After a
  cancel or failure, a Batch row's `step_end` equals its `progress` (the work it finished), and a
  single run's keeps the end of the step it stopped in. `get_progress` and `get_batch` (CLI and MCP)
  give it as `step_end_percent` while the run or item is running; once it has ended, their answers
  are as before.
- The page (`glideFigure` / `glideBar` in `frontend/app.js`) measures the rate from the last 5 rises
  of the step, leaving out the stretch before the first one (the model loading), and glides at that
  rate. With no rate yet, or in a step with no progress of its own, it creeps toward the step's end.
  The creep starts at the speed of the step before (its measured rate, or with fewer than two rises
  its average: figure gained / time taken) and slows as it nears the end: it closes the gap with a
  time constant of (step size / that speed), at least 2 s. In the run's first step there is no speed
  before, so it closes 1/240 of the gap each second, and the model loading does not run far ahead of
  the first real figure. Label Track sends one figure per speaker, so its bar only creeps. A running
  bar never moves back, never passes the step's end, catches up to a real figure ahead of it within
  about a second, and waits for one behind it. Paused bars and bars waiting for an answer hold; a bar
  still glides during "Pausing…". Canceled and failed bars show the server's figure, which can be a
  little behind where the bar had moved to (a canceled or failed Batch row drops to the work it
  finished, as before); done shows 100% at once. The percentage reads 99% until the run is done, even
  when the bar has filled. With reduced motion on, the bars show only the server's figures.

**Checked:** tests 966, 15 of them new (`test_glide.py` runs the glide function in Node; `test_step_end.py`,
and a test each in `test_diarize.py` and `test_benchmark.py`, check the server's step ends and the
CLI/MCP field). In Opera, muted, against the app on its own port with a fake slow transcription (no
card): bar widths sampled every 0.1 s on a two-track Transcribe & Merge run, a Batch with a
per-file and a joined project, and a Benchmark. No bar ever moved back or passed its step end, and
each moved between the server's figures (for example the Benchmark bar in 172 of 264 samples). The
Batch's overall figure in the summary line followed the big figure. With reduced motion emulated, a
bar drew only the real figures.

**Not checked:** the Label Track bar in the browser (its run starts from the waveform page, which the
check could not drive without a file picker; the page loads with no console errors and the code is
the same as the other bars'). A real run on the card. With real timings, the creep during word timing
was slow: on a 60-second two-track test it moved about 0.01% in 2 seconds (fixed by the review fixes
below: the creep now carries the speed of the step before).

**Review fixes (2026-12-14):** The creep froze when the gap to the step's end was under about 14% of
the bar: each frame's move was too small to draw, and it was thrown away; now every frame's move is
kept. Batch's overall bar and project bars lost their measured rate on about 1 poll in 4, because the
step end, recomputed from weighted figures, differed in its last digits; the server now rounds it to
6 places, and the page treats a change under 0.000001 as the same step. Bars kept moving after the
page stopped following the run (the server no longer knew it, a Batch greyed out as stale, and the
Benchmark kept writing its figure on the Models tab after the run had ended); they now stop. The
creep carries the speed of the step before (above). Canceled and failed bars show the server's
figure, and the list of gliding bars drops canceled, failed, removed and earlier-batch rows.

**Checked after the fixes:** tests 988, exit code 0, after merging main (`test_glide.py` now also runs
the page's own `glideBar` and frame loop in Node at 60 and 144 frames a second). In Opera against the
app on its own port with a fake slow transcription and merge (no card), bar widths sampled every
0.1 s. Transcribe & Merge, two tracks: in each word-timing stretch the bar crept 2.1%, 1.3%, 0.8%,
0.5% in its first four seconds (track 1) and stopped at 49.9% of a step ending at 50%. In the merge it
crept 0.42%, 0.25%, 0.15% a second while the percentage stayed at 99%. In the first step (extraction
and model loading) it crept about 0.19% a second. No sample moved back or passed its step end. A
Batch of two projects: the overall bar was ahead of the last server figure in 300 of 414 samples
while running, with only 4 step-end values in 53 polls. After Cancel, the Batch bar showed the
server's 50%; a Transcribe & Merge run canceled during word timing went from 49.9% to the server's 45%.
**Not checked in the browser:** the Label Track bar, and the paths where the server no longer knows a
run (they stop the bar; covered by reading the code only).

## Server log: files on disk, a Log tab, and get-log for the CLI and MCP (#41, 2026-12-14)

The server now keeps a log in files on disk, so it can be read after a crash or a restart.
- **Files** (`backend/app/serverlog.py`): `backend/tmp/logs/server-<date>_<time>Z.jsonl` (named in
  UTC), one JSON object per line, a new file at each server start and every 10 MB. When the server
  starts, and each time a new 10 MB file starts, it deletes files older than 7 days, then the oldest
  until the rest hold 50 MB or less. Each entry is written and flushed on its own, and
  the file is never held open. An entry: `time` (ISO 8601 local time with offset, to the millisecond),
  `level` (debug, info, warning, error), `source` (the part that wrote it: run, extract, transcribe,
  align, merge, gpu, engine, cache, ffmpeg, startup, server, http, cli, mcp...), `job` (the run's job
  or batch id, or null), `message`, and `traceback` / `details` when it has them.
- **What goes in:** each run's start (its kind, files and tracks) and end (done in, canceled, failed
  with the full traceback); each extraction, track transcription and word timing with its time; the
  merge; model loads with their time, reloads, batch-size and busy-card warnings; saved results
  reused; uvicorn's own log and errors (with traceback); a thread that stops on an error; and every
  CLI command and MCP tool call (`actions.call`: action, arguments that differ from the defaults with
  `text` left out, outcome, seconds, the run's id; status, get_progress and get_batch at debug level
  when they succeed; get_log never). The run's id reaches entries from the prefetch thread too. The lines the console had
  before (`[gpu] ...`, `[first pass] ...`) are now entries too, and still go to the console as before.
- **Never transcript text:** no words, lines or speaker text. A test runs a transcription through the
  real routes, pipeline and `transcribe_track` with a stand-in model whose words are distinctive,
  edits a line with the CLI, reads and exports it through the CLI and MCP, and searches the log files:
  none of the words is there.
- **Reading:** `GET /api/log` (`level` = that level and above, `search`, `job` or its start, `since`,
  `limit` up to 5000, `before` / `after` an entry id) answers `{"entries": [...oldest first, each with
  "id"], "more": bool, "folder": str, "scanned_to": id}`; `search` also matches the source, run id
  and details (a command's arguments, file paths); `GET /api/log/runs` lists the latest 100 runs that
  started;
  `GET /api/log/download` is every file as one text file. `get-log` / `get_log` takes the same filters
  (without before/after), reads the files itself (it works with the server down and never starts it)
  and adds `files` (name and size).
- **The page:** a **Log** tab: what the log holds and never holds, where the files are, the newest
  500 entries, then new ones every 2 s (at most 3,000 on the page while following), Pause, Level,
  Search, Run, Show older entries (500 at a time, up to 5,000, pauses the view), Copy, Download shown
  and Download all. Warnings and errors have an amber or red level word and left edge; tracebacks
  open under their entry. **Log of this run** (Transcribe & Merge) and **Log of this batch** open it
  on that run.

**Checked:** tests 1040, exit code 0, run on their own (17 new in `test_server_log.py`: entry format,
files only once the server starts the log, a new file past the size, the 7-day / 50 MB cleanup,
uvicorn errors and failed threads, every filter, paging back and following, a half-written line,
the endpoints, a run's steps and the no-transcript-text search, a failed run's traceback, a refused
command as a warning, polls at debug level, the log never starting the server, and get-log through
the CLI and MCP). In Opera, muted, against the app on port 8811 with stand-in models and the card
hidden from the process (no click could start a real run): a two-track run through the CLI showed
its 9 entries, new entries appeared within 2 s, Pause held them back and Resume added them, Show
older loaded the rest of 635, the Level, Search and Run filters and a click on a run id narrowed the
view, "No entries match." showed for a search with no match, Download shown and Download all saved
the text files, Copy said "Copied", and **Log of this run** opened the log of a run started in the
page (which failed in the stand-in, so its traceback showed). The tab fits at 1366, 1100 and 760 px.

**Not checked:** a real run on the card (the step timings were only seen with stand-in models); the
clipboard's contents after Copy (the browser refused to read the clipboard back; the copied text is
built by the same function as Download shown, whose file was checked); **Log of this batch** in the
browser (the button was checked to show and hide; starting a batch from the page needs the file
picker); a log past 50 MB in real use (the cleanup was tested with small limits). Library log lines
other than uvicorn's, Python warnings, and a crash outside Python (a native library ending the
process) still reach only the console and `backend/tmp/server.log`, not the log files.

**Review fixes (2026-12-14):**
- **Errors without their data:** a 422 repeats the request it refused, so `export` (with or without
  `--preview`) on a damaged `.json` transcript put the damaged line's words in the log. The log's copy
  of an error now keeps where each problem is and what it is (`422: merged.segments.1.end: Field
  required`); other errors and tracebacks keep their messages with quoted values replaced by `'…'`
  (file paths stay). A test runs three damaged transcripts (no `end`, a bad word timing, a text start)
  through CLI and MCP `export`, `export --preview` and `edit_lines` and searches the log files: none
  of the words is there, while the errors shown to the caller still have them.
- **Tests never reach the app:** the early test plugin points `WHISPERMERGER_PORT` at a free port for
  the whole run; a test fails if a command would reach 8756.
- **The spill warning names its run:** the model keeps the run that last loaded it or ran on it.
- **Following the log costs little:** `GET /api/log` also answers `scanned_to` (the newest entry
  looked at, matching or not), and the page polls from there, not from the last entry it shows.
- **Commands don't wait for the log:** none when the command found the server down, at most 0.3 s
  otherwise; Ctrl+C during it ends the wait.
- **File names in UTC**, and **cleanup also at each new 10 MB file**, with an entry saying how many
  files went.
- README, the search box's hint and `get_log`'s description say what search matches, that polls are
  debug entries only when they succeed, and the rest above.

**Checked after the fixes:** tests 1048, exit code 0, run on their own (main had not moved since
b578d09, so the merge changed nothing). Nothing new in the system Temp folder from the suite, watched
every 0.05 s during two full runs: no `cache` folder appeared. An empty `mat-debug-<pid>.log`
appeared there during the second run from a process that had ended by the time it was checked; it
was not seen in the first run, and nothing in the project or its packages names it.
**Not checked:** the Log tab in the browser after the polling change (the endpoint is tested; the
page change is three lines and passes a syntax check).

## Speaker names left out of the server log; design files tidied (2026-12-15)

**Speaker names in the log.** Speaker names are people's names, so the server log now leaves them
out the same way it leaves out transcript text.
- A command's arguments: `names` (transcribe, run_batch), the `names` inside each of run_batch's
  `projects`, and edit_lines' `rename_from`, `rename_to` and `speaker` show as "(left out)"
  (`actions.LEFT_OUT`, `actions._logged`).
- Refusals: the same-name refusal ("…are both named "X"…") goes into the log as "are both named
  (left out)", whether the CLI or MCP refused it or the server did
  (`speaker_names.without_name`, used by `actions._selection` and `actions._refused`). It matches the
  message's exact wording, so a change to that wording needs the same change there (the new test
  fails otherwise). edit_lines'
  unknown-speaker refusal lists the transcript's speakers, so the log gets "no speaker by that name
  (names left out)". The caller still sees the full message.
- Checked and left as they were: `bleed_from` holds track numbers, not names; the server's own
  entries (run starts, Label Track runs, merge, extract, Batch) name files, projects and counts, not
  speakers; an error that isn't a refusal already has its quoted values replaced by `'…'`, and no
  other refusal quotes a speaker name. Project names in Batch
  entries stay: they are names of projects.
- README, the note on the Log tab (`frontend/index.html`, which has no version tag), `get_log`'s
  description (the CLI and MCP help), and the `serverlog.py` and `/api/log/client` docstrings say
  speaker names are left out.

**Design files.** `PRODUCT.md` uses the current product format (schema marker, Platform, Positioning,
Operating Context, Capabilities and Constraints, Brand Commitments, Product Principles), built only
from what PRODUCT.md, DESIGN.md and the README already said. Its old "Register" section is gone
because the new format has no such section. `DESIGN.md` is shorter: repeated wording removed, and
two stale lines fixed (the header has six tabs, not four; the conflict flag rows no longer use a side
stripe). No rule, colour, size or component was removed. `.impeccable/design.json` matches it
(overview, key characteristics, do's and don'ts).

**Checked:** a new test runs transcribe, edit_lines (rename, a line's speaker, an unknown speaker), a
same-name transcribe and a same-name run_batch project through the CLI and searches the log files
for six speaker names: none is there, while the caller's messages still show them. A second test
checks a server-side same-name refusal. With `LEFT_OUT` set back to transcript text only, the new test
fails. Full suite: 1050 passed, exit code 0, run on its own.
**Not checked:** the Log tab's note in the browser (one sentence of text changed, no layout change).
The Log tab's own rows use a 2px coloured left border for warnings and errors, which DESIGN.md's
side-stripe rule forbids; that is app code and was left alone.

## Same-named tracks of one file get their track number (2026-12-15, #43)

Replaces the refusal of 2026-12-14. One person can be on two tracks of a recording, such as a raw and a
processed microphone. To compare them, name both the same, run all tracks, and remove one afterwards.

**The names.** Where two or more ticked tracks of one file have the same name (compared as before: outer
spaces ignored, upper and lower case alike), each one's lines get the name with the track number, counted
from 1: `Host (track 2)`, `Host (track 3)`. A name no other ticked track of the file has stays exactly as
typed. The same name in joined files is one person, and the check is per file.
- One place: `speaker_names.track_names`, called by `_prepare_sources`, which every transcription and
  batch run goes through, so the page, the API, the CLI, MCP and Batch all get it. The page has a copy
  (`trackNames` in app.js) only to show the names before the run.
- A label that another ticked track has as its typed name gets the number once more:
  `Host (track 2) (track 2)`. The typed name stays.
- The transcript's format is unchanged: the label is the speaker's name on the lines, the track and its
  recorded language.
- The page shows a muted note under the file's tracks in place of the red boxes and message, and the run
  buttons no longer refuse. Batch's long-name warning counts the names with their numbers.

**The merge** gets `voices`: which tracks share a typed name. It doesn't compare two such tracks with each
other, so there is no bleed, backchannel or overlap between them, and neither holds back the other's safe
cut times. A "Picks up bleed from" between them does nothing. Every other pair of tracks is compared as
before.

**Removing one.** When Remove speaker leaves one label where there were two or more of the same name, that
one gets the plain name back on its lines, track, recorded language, Include toggle and playback map
(`speaker_names.dropped_label`; `droppedLabel` in the page). In a transcript that records its files, a
name counts as a label only when its number is that of a ticked track with that name, so a typed name with
another track's number isn't shortened. One typed with its own track's number can't be told from a label
and counts as one. The number also stays when another ticked track of that file has the plain name by then
(in a transcript that records no files, when any line has it), when the other track had no lines to remove,
and, in joined files, while a third number of the same name is left in any of them.

**After a run, in the editor.**
- A track's name box finds its track in the transcript's own record (`merged.sources`), so it finds the
  lines with the number on their name too, and leaves the other tracks of the file alone. The same name in
  other joined files is renamed with it, as before. If the new name is another track's name in that file,
  the renamed one gets its track number instead of the two becoming one speaker. The box changes nothing
  for a track with no lines, an unticked track, or a track renamed some other way since (Rename globally,
  or the same name's box on another joined file).
- A line's own-track play on Transcribe & Merge also reads the transcript's record (`trackOf`), as a Batch
  result already did.
- Rename globally now moves the Include toggle and the playback map to the new name too. Before, an
  excluded speaker came back when renamed, and a line added after a rename played all tracks mixed.

**CLI and MCP.** `edit_lines` had no way to remove a speaker. It now has `remove_speaker`
(`--remove-speaker`), with the same rule for the label; the result says `renamed` when a label went. It is
refused together with any other change, and for a name no line has. The server log leaves the name out
(`LEFT_OUT`). `transcribe` and `run_batch` no longer refuse same-named tracks.

Gone with the refusal: `same_name_refusal`, `without_name`, `nameClash`, `watchNameClash` and their tests.

**Checked:** `tests/test_same_speaker_name.py` is rewritten for the new behaviour: the rule (case and
space variants, unticked duplicates, three same-named tracks, two pairs, a label equal to a typed name,
joined files), the merge with a third track, safe cut times and number edges per track, filler words per
track, Batch both ways (one transcript per file, and joined), the CLI and MCP flow through
`remove_speaker`, and the page's names, removal and name boxes run in Node, the first two against the
server's answers. The log test searches for the name given to `--remove-speaker` too. In the browser
(Opera, muted, port 8811, a transcription stand-in) on a file with three tracks, on both pages: the note
shows, the run starts, the result has two numbered speakers, removing one gives the other its plain name,
and a line's play asks for its own microphone's track, also on a line added after the removal. Full
suite: 1079 passed, exit code 0, run on its own.

**Not checked:** a real recording with two microphones of one voice: the checks used a transcription
stand-in, because this work was to stay off the graphics card.

## Rename confirmation, Export pop-up and log fixes (2026-12-15)

**A rename that joins two speakers asks first.** *Rename globally* to a name another speaker in the
transcript already has joined their lines for good without asking. It now asks in the app's confirm box,
with both names and how many lines each has; Cancel changes nothing. A track's name box after a run asks
the same when a speaker of another joined file (or one given only to single lines) has the name, and
Cancel puts the box back. The same check is in `speaker_names.other_speaker` and the page's `otherSpeaker`.
- Two names are the same as for same-named tracks: outer spaces ignored, upper and lower case alike. The
  joined lines get the name as the other speaker's lines spell it; without that, a
  rename to `host` would leave `host` and `Host` as two speakers. A rename that only respells the speaker's own name doesn't ask.
- The rename that Remove speaker does by itself (the plain name back on the last of several same-named
  tracks) doesn't ask, also when another joined file has that name: that is one person by rule.
- `edit_lines` refuses such a rename, with each speaker's line count, unless `join_speakers`
  (`--join-speakers`) is given. The log's copy of the refusal has the counts and no names.

**Export pop-up.** *Show the Export pop-up again* appears and goes in every editor at once. A click or key
press on a format tab or a speaker keeps the keyboard focus there. `export --preview` returns the same
`note` about lines without safe cut times as writing the files does, and the CLI prints it. The *Safe cut
times* tooltip no longer says a cut never goes into a neighbouring line: lines marked possible bleed and
same-named tracks are exceptions.

**Server log.** It now also gets:
- Library messages from warning up, and Python warnings (as info), with the source `library`. They are
  taken where Python makes the record (`logging.setLogRecordFactory`, `warnings.showwarning`), because
  transformers and lightning keep their messages from the root logger; the console still gets them
  (since the fix below, without the text of those that could hold a transcript's words).
  Only libraries whose messages never hold a transcript's words have their text logged (`serverlog._NO_WORDS`), with
  quoted values and what follows the `?` of a web address left out, at most 1,000 characters. Of any other: who, where, and an
  error's type and traceback. Each place in the code gets 5 entries, then its 10th, 100th, 1000th and so on.
  The one-time warnings of transformers all come from one place in its code, so they share that count.
- A crash of the server outside Python, with the source `crash`: Python's `faulthandler` writes each thread's files, lines
  and function names to `crash-<process id>.txt` in the log folder, and the next start turns it into one
  entry. A normal shutdown removes the file. Windows can end a process at once for some errors, and those
  leave nothing.
- The error of a thread that failed is logged without the values it quotes, as other errors were already.

What WhisperX says about lines it can't time is printed, not logged, so it stays out of the log files; it
held the line's text, and `backend\tmp\server.log` kept it, until the fix in "Canceled bars, the Filler
words box, and no transcript text on the console" below.

**Log tab.** Warning and error rows have a tinted background and the level in bold instead of a coloured
left border. The live refresh added the same entries twice when Pause and Resume were pressed while an
answer was slow to come, and added entries after Pause; both are fixed (`logPoll`).

**Checked:** new tests `test_library_log.py` (with real crashed processes), `test_log_refresh.py` and
`test_export_popup.py`, and additions to `test_same_speaker_name.py`, `test_server_log.py` and
`test_export_preview.py`. In Opera, muted, port 8833, the card hidden, a transcription stand-in:
- Both ways into the question on two joined files, with Cancel, Escape and Join speakers; a single line's
  speaker asks nothing. Focus on format tabs and speakers by mouse and keyboard. The *again* button
  in two editors.
- The Log tab: entries one by one, 60 at once and 620 at once, Pause and Resume, level and search filters
  with new entries coming, *Show older entries*: none doubled and none skipped. No requests while paused or
  on another tab.
- The Label Track bar, three speakers, sampled every 0.05 s: it never moved back while running, showed
  100% only when done, and stood still after a cancel.

Full suite after merging main: 1096 passed, exit code 0, run on its own.

**Not checked:** what the libraries write in a real run on the card, because another job had it. A crash of a
real library: the tests crash the process with Python's own test function.

**Found, not changed:** a canceled run's bar goes back to the server's last figure, which is one step
behind its message: Label Track said "2 of 3 speakers transcribed" at 38%, where two speakers were 75%.
In the Export pop-up, the *Filler words* box loses the keyboard focus when it is used.
Both are fixed since, see the section named above.

## Graphics card checks: the busy-card warning, the re-check, Parakeet's restart; numbers inside a line measured (2026-12-15)

A checking job: no app code changed. RTX 3080 Ti (12 GB, driver 621.47), the code at 8cad5c3, a server of
its own with its own settings, cache and log, Hugging Face offline. A small program holding a chosen amount
of the card's memory stood in for another program; it only held the memory, it did no work on the card.
The card's memory and each process's share were recorded about 3 times a second. Clips: public English
recordings (34 s to 15 minutes) and 655 s of European Portuguese parliament speech. Language set, word
timing on unless said. Nothing here was timed for speed.

**The busy-card warning in real runs.** In each run below `gpu_warning` appeared during the run,
`gpu_released_at_end` was true, and the models were off the card afterwards.

| Run | Other programs hold (warning) | Batch size |
|---|---|---|
| Parakeet Ultra, `transcribe --wait` | 8.5 of 12.9 GB | 4 (8 on the free card) |
| Label Track, large-v3 | 5.8 of 12.9 GB | 2 (14 on the free card, a later run) |
| Batch of two files, large-v3 | 5.8 of 12.9 GB | 2 |
| Transcribe & Merge in the page, large-v3 | 5.8 of 12.9 GB | 2 |

- The figure in every warning matched the recorder's (the card's used memory less the server's and its
  worker's) within 0.1 GB.
- The batch unloaded its models once, when it ended, not between its files.
- In the page (Chrome) the warning showed in the warning colour under the progress line during the run, and
  the sentence about the unloaded models in grey after it. No page errors.
- Label Track was run through the server's requests (`/api/vad`, `/api/diarize`), not by clicking in the page.

**A loaded model re-checks the card at each run's start** (the list under "Card session to run", 2026-12-14).
All five steps did what they should:

| Step | Whisper large-v3 | Parakeet Ultra |
|---|---|---|
| 1. Room, then squeezed | loaded again, batch 13 to 2, warned | loaded again, batch 8 to 4, warned |
| 2. Squeezed, then room (a second run waiting) | loaded again, batch 2 to 13, no warning | loaded again, batch 4 to 8, no warning |
| 3. Unchanged card | not loaded again, same text | not loaded again, same text |
| 5. Free card, then a squeezed Batch of two | one "loading again" line, at the first file | not part of the list |

Step 4 is the Parakeet Ultra column. In step 2 the first run kept its warning and unloaded nothing, since the
second was waiting. The free card gave large-v3 batch 13, not the 14 the list expects: the desktop's programs
held about 1.7 GB. At batch 2, large-v3 wrote 4 of 153 words differently from batch 13 (one phrase misheard);
Parakeet Ultra's text was the same at batch 4 and 8.

**Parakeet Ultra restarting beside the Portuguese word-timing model.** It recovers and finishes. Five runs
of the 655 s track with the card squeezed, two of them with a restart, gave exactly the same text as one on the
free card:
- Restarted with the Portuguese model already on the card (8.7 GB held by other programs): batch 8 to 4, done,
  the card at 11,628 of 12,288 MiB at most.
- Started without word timing, then run with it (9.1 GB held): batch 8 to 1, the Portuguese model loaded beside
  the new worker, done, the card at 11,796 MiB at most. This is the case that failed on 2026-12-09, when the
  batch-1 worker grew to 4.2 GB. It now stayed at 1,048 MiB.
- The same with 8.4 GB held: batch 8 still fitted with word timing, so nothing restarted. The card reached
  11,587 MiB.
- The spill watch never acted: no worker had more than 31 MiB in system memory. Windows did move up to about
  190 MiB of the server's own memory there, and about 190 MiB of the stand-in's. The watch reads only the worker's.
- The log: the first case has "loading again at this run's start, other programs now hold 8.7 GB (1.5 GB when
  its batch size 8 was fitted)", the warning and "loaded parakeet-ultra … (batch size 4)". The second has only
  the warning and a second "loaded parakeet-ultra" line with batch size 1. Nothing says it restarted to make
  room for word timing, where Whisper logs "loading again with room for word timing".

**Found along the way: Label Track can lose quiet sentences in a track with very uneven loudness.** The Label
Track clip joins eight sentences about 40 dB apart in loudness. Five of them were missing from the result (105
of 162 words differed from the reference), with the card squeezed and free alike, so the busy card isn't the
cause. Transcribe & Merge on the same clip differed in 6 words.
- Speech detection marked nothing in two of the quiet sentences, 20% of a third and 57% of a fourth.
  With each sentence on its own, it marks 57% to 90% of all four.
- Two of the missing five had been marked for a good part (90% and 57%). Label Track joins a speaker's regions
  without pauses. In one voice Whisper was given the quiet sentence together with the loud ones and left it
  out; in the other, WhisperX's own speech detection dropped it.
- A voice that goes from loud to 40 dB quieter is rare in a real recording, and none was tested for this.

**Numbers in the middle of a line: measured.** One run of `edge_clip_measure.py run` on the real recording
(81 minutes, three tracks, large-v3 at batch 12, Auto-detect): 1,189 lines, 11,171 words, 1,537 subtitles at
the default limits. The run is kept outside the repo. November's run gave 1,191 lines. Its files are lost, so
the two that differ can't be named. A different batch size can change where a sentence splits, and that run's
batch size wasn't written down. Track 0 has 381 lines and 611 regions in both.
- **Inside a line** (not its first or last word): 48 numbers, about 30 of them said once each, since two of the
  tracks share a room.
- **Where a subtitle splits at one:** 2 of the 48. One subtitle ends on a number, 80 ms before the next word
  starts; another starts on one.
- **How squeezed:** a number got 400 ms (median) where ordinary words of the same number of syllables got 520 ms.
  The median number got 81% of the usual time, 13 of 48 under half, 2 under a quarter. No number had less than half the usual time from its start to the next word's start.
- **After the number's end:** 140 ms of sound before the next word (median), 0.2 s or more at 15 of 48.
- **At the edges of lines:** 7 lines start on a number, 5 of them with no silence within 1.5 s; 16 end on one, 2
  of them with none. Another 2 starts and 6 ends have silence in reach but stop short of it, at the
  neighbouring line.

Recommendation: spelling numbers out for word timing isn't worth building on this evidence. In 81 minutes one
subtitle ended early because of a number, by 80 ms. Apart from where subtitles split, only the JSON export
writes the word times inside a line. It could help the 7 line edges without silence in
reach, which is a separate reason and wasn't tested. The syllables are estimated from spelling, so the shares
are approximate. One recording, in English, with few numbers: a recording full of prices or dates could differ.

**Not checked:** a program that is working on the card while it holds the memory; Label Track's warning in the
page itself; the other models beside Whisper; whether the spill watch still ends a worker that overflows
(nothing overflowed); a drive pulled out during a run; speed.

## Canceled bars, the Filler words box, and no transcript text on the console (2026-12-15)

**A canceled bar stands at what was reached.** A cancel takes effect at the run's next progress report, and
that report's figure was thrown away. If a speaker or track had just ended, the bar went back to where that
speaker or track began to count, or to the start of its word timing, while the message already counted it.
- Label Track and Transcribe & Merge: the figure of that last report is kept (`Job._set_progress`),
  the part of a track it was in included, which a Batch row leaves out. Three
  speakers with 38%, 38% and 25% of the labeled speech, canceled during the second: 75%, before 38%.
  Benchmark runs through the same code. `get_progress` gives the same figure.
- Batch: a canceled or failed row drops to its finished tracks, as before. A project joined into one
  transcript counted them by number; it now counts them by length, as its bar does while it runs
  (`_settle` in `batch.py`). With a 90-minute and a 10-minute file, canceled after the long one: 90%, before
  50%. Rows with one transcript per file were right, since a file's tracks are equally long.

**Filler words box in the Export pop-up.** It was disabled while the setting was saved, and a browser takes the
keyboard focus off a disabled box. It now stays enabled, and a click during the save does nothing.

**No transcript text on the server's console**, so none in `backend\tmp\server.log`. A server started by hand is
covered too. What could print it during a run:
- WhisperX, for a line it can't time (three places in `whisperx/alignment.py`). The app gives that module a
  `print` of its own, which keeps the reason and drops the text (`transcribe._print_without_text`). The old
  print also ended the run with an error when the line had letters the file's encoding can't hold
  (Japanese, for example).
- Library messages given to Python's logging, from warning up, and Python warnings. They are printed without their text unless
  they come from a library on the log's list of those that never hold transcript words
  (`serverlog._NO_WORDS`). For the others the console, like the log, has only who wrote it and where,
  and an error's type and traceback.
- Errors reported by the web server (uvicorn) and of a thread that failed: printed as the log has them, without
  the values their message quotes.

WhisperX can also print each piece of text as it transcribes (its `verbose` option); the app never turns that
on. The speech engines beside Whisper run in a process of their own, whose output isn't sent to the console.
When one fails, its error or the last line it wrote (up to 300 characters) goes into the run's error, which is
printed and logged without the values it quotes.

Each start from `Startup.bat`, the command line or MCP adds to `server.log`; one that finds it over 10 MB renames it
`server.old.log`. Lines written before this fix stay in both files until they are replaced or deleted.

**Checked:** `test_cancel_progress.py` (Label Track and Transcribe & Merge through the server's routes, and the
joined Batch project), `test_console_text.py` and an addition to `test_export_popup.py`; each was seen to fail on
the old code. `test_console_text.py` writes a process's console to a file as the app does: a track goes through
`transcribe_track` and WhisperX's real `align` on the processor, with stand-in models, and reaches all three
prints. In Chrome, muted, port 8841, the card hidden, a transcription stand-in:
- Label Track canceled during the second of three speakers: the bar ended at 75% and never moved back.
- Transcribe & Merge canceled in the first track's word timing: 50%, never moved back.
- Batch, two files joined, canceled during the third of three tracks: from 91% to 90%, "36s / 40s of track audio".
- The Filler words box by mouse, by the space bar, and twice quickly: it never lost the focus.

Full suite: 1105 passed, exit code 0, run on its own.

**Not checked:** a real run on the card, because this work was to stay off it. Real WhisperX lines that can't be
timed were produced with stand-in models. A Benchmark canceled in the browser.

## Cooperative matrix 2 switch: speed at batch 4 and 1, and on a long recording (2026-12-16)

A timed measurement only; no code changed. It covers two cases the speed entry of 2026-12-09 left open:
batch 4 and 1, and a long recording with word timing on. Only Cohere Transcribe is clearly slower with the
switch (`GGML_VK_DISABLE_COOPMAT2=1`, the worker's default): 6% on a 40-minute track with word timing, and
13% on 9 minutes at batch 1 (two runs of each kind). At batch 4 its job is 2% slower, inside the spread
between runs. For the other four models every job difference is inside the spread. Added up over the models,
the jobs take 1% longer with the switch on the long track (three models), the same at batch 4 (five), and 3%
longer at batch 1 (five), nearly all of it Cohere Transcribe. Word timing takes the same time either way.
The default can stay.

**How it was measured.** The method is the one of 12-09: a separate checkout of `main` (7cd5872) with its
own server, port, settings file, cache, working folder and temp folder, Hugging Face offline, and the same
card (RTX 3080 Ti, 12 GB, driver 621.47). The jobs went through `actions.transcribe`, the function behind the
CLI's `transcribe --wait`. The card was in use for 24.5 minutes.
- **Long recording:** 40 minutes of one track of an English meeting, word timing on, at the app's own batch
  (8). Voice detection cut it into 68 pieces, 9 calls.
- **Batch 4 and 1:** the first 9 minutes of a European Portuguese talk, sent as `pt`, word timing off: 25
  pieces, 7 calls at batch 4 and 25 at batch 1.
- **How the batch was forced:** a launcher in the scratch folder set `engines.BATCHES` to the one size
  before each load, without changing the app's code. The app then fits only that size. Each run's log of the
  batch and of the pieces in each call confirmed it.
- **The feature's state:** "on" runs had `GGML_VK_DISABLE_COOPMAT2=0` in the server's environment, "switch"
  runs had it unset. The launcher set this in the running server before each load. ggml's start-up line said
  `NV_coopmat2` in every "on" run and `KHR_coopmat` in every "switch" run.
- **Order:** switch, on, on, switch, with the cache emptied and the GPU released before each run. Each
  model had one 30-second warm-up that isn't counted, and its file was read into Windows' file cache
  first.
- **Background load:** the PC was not fully quiet. Before the first run the card held 956 to 990 MiB at 0
  to 3% use, and the processor was at 1 to 19%. During the runs other programs used 1 to 30% of the processor
  (the average of each run; the middle run had 9%), with one peak of 78%. Most of it came from processes whose
  time Windows doesn't show to other programs.
- **Repeats:** that load had fallen unevenly on some runs, so six groups were run again whole, in the
  opposite order (on, switch, switch, on). They have four runs of each kind below, and no run was left out.
  Cohere Transcribe at batch 4 was uneven too, but wasn't run again: other programs used 8 and 14% of the
  processor in its "on" runs and under 2% in its "switch" runs, so its row may show too small a cost.
- "Job", "Calls", "Per call" (the median full call after the first) and the percentages are as on 12-09:
  plus is slower with the switch. "Spread" is the slowest minus the fastest job of each kind. "(inside)"
  means the two kinds overlap, so the difference isn't shown to be real. With two runs of each kind, not
  overlapping can still be chance (one time in three). Peaks are the highest of the runs.

The long recording, batch 8, word timing on:

| Model | Job, switch (s) | Job, feature on (s) | Job | Spread, switch / on (s) | Calls, switch (s) | Calls, feature on (s) | Calls | Per call, switch / on (s) | Word timing, switch / on (s) | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|
| Cohere Transcribe | 41.1, 40.6, 40.5, 42.0 | 39.7, 38.4, 39.0, 37.9 | +6% | 1.5 / 1.8 | 11.28, 10.52, 10.54, 10.70 | 8.65, 8.66, 8.87, 8.63 | +24% | 1.22 / 1.03 | 24.2, 24.2, 24.4, 25.0 / 25.1, 24.3, 24.2, 23.9 | 3,222 / 4,636 |
| Canary 1B v2 | 36.0, 36.5 | 36.6, 35.9 | 0% (inside) | 0.5 / 0.7 | 7.62, 7.58 | 7.32, 7.06 | +6% | 0.85 / 0.86 | 23.8, 24.1 / 24.3, 24.3 | 2,207 / 5,449 |
| Parakeet Ultra | 33.6, 34.3, 34.3, 34.1 | 35.3, 38.0, 34.0, 34.8 | -4% (inside) | 0.7 / 4.0 | 4.83, 4.75, 5.55, 4.75 | 5.36, 7.10, 5.37, 5.32 | -14% (inside) | 0.59 / 0.68 | 24.4, 25.0, 24.1, 25.1 / 25.5, 25.1, 24.3, 24.9 | 1,741 / 3,517 |

Batch 4 and 1, word timing off:

| Batch | Model | Job, switch (s) | Job, feature on (s) | Job | Spread, switch / on (s) | Calls, switch (s) | Calls, feature on (s) | Calls | Per call, switch / on (s) | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|
| 4 | Parakeet Ultra | 4.7, 4.6, 5.3, 5.3 | 5.0, 6.2, 5.0, 4.7 | -5% (inside) | 0.8 / 1.5 | 2.58, 2.42, 3.04, 2.98 | 2.77, 3.54, 2.92, 2.50 | -6% (inside) | 0.43 / 0.46 | 1,222 / 1,277 |
| 4 | Canary 1B v2 | 5.9, 6.0, 6.0, 6.4 | 6.4, 6.3, 6.1, 6.3 | -3% (inside) | 0.4 / 0.3 | 3.52, 3.56, 3.54, 3.68 | 3.66, 3.60, 3.58, 3.72 | -2% (inside) | 0.60 / 0.58 | 2,004 / 6,432 |
| 4 | Qwen3-ASR 0.6B | 6.5, 6.6, 6.2, 6.0 | 6.1, 6.1, 6.3, 6.2 | +3% (inside) | 0.6 / 0.3 | 3.96, 4.08, 3.84, 3.83 | 3.75, 3.76, 3.84, 3.78 | +4% (inside) | 0.59 / 0.57 | 2,097 / 3,124 |
| 4 | Cohere Transcribe | 8.0, 7.9 | 7.7, 7.9 | +2% (inside) | 0.1 / 0.2 | 4.63, 4.61 | 4.38, 4.28 | +7% | 0.72 / 0.67 | 3,023 / 4,538 |
| 4 | Voxtral Mini 3B | 14.1, 14.4 | 14.5, 14.0 | 0% (inside) | 0.3 / 0.5 | 8.70, 8.88 | 9.07, 8.90 | -2% | 1.36 / 1.41 | 6,091 / 6,460 |
| 1 | Parakeet Ultra | 5.2, 5.2, 6.1, 6.0 | 5.4, 6.1, 5.3, 5.3 | +3% (inside) | 0.9 / 0.8 | 3.12, 3.06, 3.90, 3.55 | 3.27, 3.76, 3.17, 3.14 | +2% (inside) | 0.14 / 0.13 | 1,044 / 4,837 |
| 1 | Canary 1B v2 | 8.4, 8.5 | 8.4, 7.9 | +3% (inside) | 0.2 / 0.5 | 5.93, 6.13 | 5.74, 5.52 | +7% | 0.23 / 0.23 | 1,874 / 5,109 |
| 1 | Qwen3-ASR 0.6B | 9.7, 9.5 | 9.8, 9.6 | -1% (inside) | 0.2 / 0.1 | 7.26, 7.28 | 7.52, 7.14 | -1% (inside) | 0.29 / 0.29 | 1,519 / 2,815 |
| 1 | Cohere Transcribe | 11.3, 10.5 | 9.3, 9.9 | +13% | 0.7 / 0.5 | 7.45, 7.18 | 6.03, 6.18 | +20% | 0.28 / 0.25 | 2,914 / 4,407 |
| 1 | Voxtral Mini 3B | 22.7, 22.5 | 22.8, 22.7 | -1% (inside) | 0.2 / 0.1 | 17.20, 17.42 | 17.30, 17.37 | 0% (inside) | 0.74 / 0.74 | 5,539 / 5,683 |

**What it means.**
- **Cohere Transcribe** is the one model whose calls are slower with the switch in every case: 24% on the
  long track, 7% at batch 4 and 20% at batch 1 (19% at batch 8 on 12-09). On the long track that is 2.1 s of a
  41 s job. Word timing takes 24 s of that job and doesn't change, which is why the job's difference is
  smaller than the 13% of 12-09.
- **Canary 1B v2** had calls 6% slower with the switch on the long track and 7% slower at batch 1, but 2%
  faster at batch 4 (inside the spread) and 7% faster on 12-09. So there is no steady difference, and its
  jobs are the same within the spread.
- **Parakeet Ultra, Qwen3-ASR 0.6B and Voxtral Mini 3B** show no difference the runs can prove. Parakeet
  Ultra's calls on the long track were faster with the switch in three of its four runs (4.75 to 4.83 s
  against 5.32 s or more); the fourth took 5.55 s. Its slowest run with the feature on (7.10 s) was the one
  with the 78% processor peak.
- **Word timing** took 23.8 to 25.5 s of the long track's jobs, 60 to 72% of each job on average, loading
  its model included. The two kinds are within 0.4 s of each other for every model.
- **As the run goes on** there is no common drift (these figures compare the median run of each kind). With the switch, Cohere Transcribe's first four calls were
  29% slower and its last five 14%. At batch 1 it was the other way round: 11% for the first 12 calls, 28% for the
  other 13. Canary 1B v2 went from 2% faster to 14% slower on the long track, and from equal to 14% slower at
  batch 1.
- For Cohere Transcribe, part of that comes from slow stretches that only the switch's runs had, at the same
  calls each time: calls 3 and 4 of the long track (1.27 to 1.97 s against 1.00 to 1.08 s) and calls 13 to 18 at
  batch 1 (call 12 too in one run). The cause isn't known.
- **The memory step** came with the feature on at call 2 (three runs) or 6 (one run) for Cohere Transcribe,
  at call 3 for Canary 1B v2, and at call 8 in one of Parakeet Ultra's four long runs. For Cohere
  Transcribe it didn't change the speed of the calls: calls 3 to 5 took the same time in the run that hadn't
  stepped yet as in those that had. For the other two the runs can't show it. No run spilled (at most 118 MiB of shared memory).
- **Memory:** the switch's worker peaked lower in every case, by 55 MiB to 4.4 GB. The largest gap was Canary
  1B v2 at batch 4 (2,004 against 6,432 MiB). Parakeet Ultra at batch 1 reached 4,837 MiB with the feature on,
  against 1,044.

**Still not checked** (the next entry, also of 2026-12-16, measures most of these, some of them
for a few models only):
- The other six card models at batch 4 and 1, and the other eight (Qwen3-ASR 0.6B and Voxtral Mini 3B among
  them) on a long recording.
- Batch 4 and 1 on a card that other programs fill, which is when the app picks them. Here the
  rest of the card was free.
- A long recording at batch 4 or 1, and one with several tracks.
- Why some calls are slower with the switch.
- Other NVIDIA cards and drivers.

## Cooperative matrix 2 switch: speed for the remaining models, on a filled card and on two tracks (2026-12-16)

A timed measurement only; no code changed. It fills most of the gaps the entry above left open. The switch
(`GGML_VK_DISABLE_COOPMAT2=1`, the worker's default) matters most on a card other programs have nearly
filled: there, Canary 1B v2 with the feature on grew past the free memory, and the app's spill watch ended
all eight of its runs. With the switch all eight finished. On a free card the switch costs 1% over the 11
card models on the 40-minute track (464 against 458 s, the entry above included). Cohere Transcribe and
Canary-Qwen 2.5B lose the most, 5 to 9% of a job here, some of it inside the spread between runs. The
default can stay.

**The app never picks some of these batches.** The batch comes from each model's highest measured memory at
that size or a smaller one (`engines.need_gb`), and Cohere Transcribe, Qwen3-ASR 1.7B and Qwen3-ASR 0.6B
need the most at batch 1. So they get batch 8, or the app refuses to run them. Voxtral Realtime 4B never
gets batch 4, and Canary-Qwen 2.5B never gets batch 1. `engines.fit_batch`, tried for every amount of free
memory, gave the same with and without the room for word timing. Those batches were left out here. The entry
above measured some of them by forcing the batch: its 13% for Cohere Transcribe at batch 1 can't happen in
normal use, and neither can its figures for Cohere Transcribe at batch 4 and Qwen3-ASR 0.6B at batch 4 and
1.

**How it was measured.** The method, the card, the labels and the order (switch, on, on, switch) are those
of the entry above, in three sessions of 9, 26 and 18 card minutes. The code was `main` at a59e0ac. A first
try of 2 minutes was stopped and isn't counted, because the PC was in use.
- **Inputs:** the first 9 minutes of the Portuguese talk (25 pieces) and the 10-minute English meeting track
  of 12-09 (19 pieces), word timing off. The 40-minute English track of the entry above (68 pieces, 9 calls)
  and 20 minutes of the same meeting, word timing on: one track (37 pieces) or two tracks in one file (70
  pieces, 10 calls).
- **Batch:** forced only for the batch 4 and 1 runs on a free card. In the others the app picked it.
- **Filled card:** a program held graphics memory without computing, set before each run so that the free
  memory at the app's reading came out where the app picks the batch meant. Word timing was off.
- **Background load:** nobody used the PC during the runs (no keyboard or mouse input). Other programs used
  1 to 24% of the processor (the average of each run; the middle run had 8%), with a peak of 44%. The card
  held 1,239 MiB before the first session, 1,256 before the second and 989 before the third, because other
  programs let go of some. One of them was closed during calls 8 and 9 of the first Granite run with the
  feature on (long track); those calls took about as long as in its twin.
- **Repeats:** groups with uneven load were run again whole in the opposite order, chosen by the load alone:
  the two kinds 4 points or more apart, or a run averaging 16% or more. They have four runs of each kind
  below. No run was left out.

The 40-minute track, batch 8 (the app's pick), word timing on:

| Model | Job, switch (s) | Job, feature on (s) | Job | Spread, switch / on (s) | Calls, switch (s) | Calls, feature on (s) | Calls | Word timing, switch / on (s) | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|
| Qwen3-ASR 1.7B | 39.4, 40.1 | 38.8, 38.2 | +3% | 0.7 / 0.6 | 9.35, 9.38 | 8.41, 8.31 | +12% | 24.6, 24.9 / 24.6, 24.6 | 3,815 / 4,936 |
| Parakeet Unified English 0.6B | 32.3, 32.6 | 32.3, 32.7 | 0% (inside) | 0.3 / 0.5 | 3.36, 3.30 | 3.54, 3.73 | -8% | 24.5, 24.8 / 24.4, 24.4 | 1,733 / 1,743 |
| Canary 180M Flash | 29.0, 30.0 | 29.3, 30.5 | -1% (inside) | 1.0 / 1.2 | 4.45, 4.33 | 4.53, 4.81 | -6% | 20.6, 21.4 / 20.6, 21.2 | 1,144 / 3,398 |
| Granite Speech 4.1 2B | 47.6, 45.9 | 45.8, 44.7 | +3% | 1.7 / 1.1 | 17.06, 15.99 | 15.06, 14.42 | +12% | 24.6, 24.5 / 24.9, 24.4 | 3,919 / 3,981 |
| Canary-Qwen 2.5B | 43.6, 43.4 | 40.7, 42.5 | +5% | 0.2 / 1.9 | 12.81, 12.12 | 10.50, 10.44 | +19% | 24.7, 25.2 / 24.3, 25.4 | 5,055 / 6,564 |
| Qwen3-ASR 0.6B | 35.7, 35.4 | 34.9, 35.5 | +1% (inside) | 0.3 / 0.6 | 6.42, 6.40 | 5.83, 5.89 | +9% | 24.6, 24.7 / 24.7, 24.8 | 2,487 / 3,608 |
| Voxtral Mini 3B | 47.9, 48.3 | 49.1, 48.4 | -1% | 0.4 / 0.8 | 15.92, 16.06 | 16.27, 16.49 | -2% | 24.4, 25.1 / 25.1, 24.8 | 6,945 / 7,185 |
| Voxtral Realtime 4B | 77.6, 76.8 | 76.1, 75.6 | +2% | 0.9 / 0.5 | 45.39, 45.44 | 44.78, 44.72 | +1% | 24.9, 24.0 / 24.3, 23.9 | 6,738 / 6,935 |

Batch 4 and 1 on the short inputs, word timing off:

| Batch | Model | Input | Job, switch (s) | Job, feature on (s) | Job | Spread, switch / on (s) | Calls, switch (s) | Calls, feature on (s) | Calls | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|
| 4 | Parakeet Unified English 0.6B | English | 3.5, 3.1 | 3.3, 3.1 | +2% (inside) | 0.4 / 0.2 | 1.05, 0.98 | 0.99, 0.96 | +4% (inside) | 1,204 / 1,213 |
| 4 | Canary 180M Flash | English | 3.6, 3.3 | 3.5, 3.3 | +2% (inside) | 0.3 / 0.2 | 1.62, 1.54 | 1.53, 1.53 | +3% | 703 / 807 |
| 4 | Granite Speech 4.1 2B | English | 8.5, 8.0 | 7.9, 8.3 | +2% (inside) | 0.4 / 0.4 | 4.73, 4.67 | 4.52, 4.61 | +3% | 3,549 / 3,642 |
| 4 | Canary-Qwen 2.5B | English | 8.0, 7.8, 8.8, 7.7 | 7.8, 7.4, 7.3, 7.3 | +9% (inside) | 1.1 / 0.4 | 3.84, 3.80, 4.68, 3.74 | 3.55, 3.50, 3.50, 3.51 | +14% | 4,707 / 6,087 |
| 1 | Parakeet Unified English 0.6B | English | 4.0, 3.9, 3.9, 3.9 | 3.8, 3.7, 3.9, 3.7 | +3% (inside) | 0.1 / 0.2 | 1.60, 1.66, 1.52, 1.58 | 1.60, 1.54, 1.50, 1.59 | +2% (inside) | 836 / 846 |
| 1 | Canary 180M Flash | English | 4.0, 3.7 | 4.0, 3.7 | +1% (inside) | 0.3 / 0.3 | 2.06, 1.93 | 1.95, 1.90 | +3% (inside) | 639 / 743 |
| 1 | Granite Speech 4.1 2B | English | 9.6, 9.7, 9.6, 9.3 | 9.0, 9.1, 9.1, 9.6 | +4% (inside) | 0.4 / 0.6 | 5.99, 5.90, 5.97, 5.91 | 5.69, 5.76, 5.77, 5.85 | +3% | 3,115 / 3,028 |
| 1 | Voxtral Realtime 4B | Portuguese | 38.9, 38.3 | 38.2, 38.8 | 0% (inside) | 0.6 / 0.6 | 33.36, 33.37 | 33.24, 33.29 | 0% | 5,009 / 5,277 |

20 minutes, word timing on:

| Recording | Batch | Model | Job, switch (s) | Job, feature on (s) | Job | Spread, switch / on (s) | Calls, switch (s) | Calls, feature on (s) | Calls | Word timing, switch / on (s) | Peak, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| One track | 4 | Canary 1B v2 | 23.5, 23.9 | 23.1, 23.4 | +2% | 0.4 / 0.3 | 5.18, 5.38 | 4.96, 4.89 | +7% | 14.7, 15.0 / 14.7, 15.1 | 2,003 / 6,431 |
| One track | 1 | Canary 1B v2 | 26.2, 25.6 | 25.5, 25.3 | +2% | 0.6 / 0.2 | 7.37, 7.06 | 6.58, 6.45 | +11% | 15.5, 15.4 / 15.7, 15.7 | 1,882 / 6,843 |
| Two tracks | 8 | Cohere Transcribe | 42.1, 43.7 | 39.7, 40.2 | +8% | 1.6 / 0.5 | 11.23, 12.52 | 9.01, 9.20 | +30% | 24.8, 25.4 / 24.8, 24.8 | 3,222 / 4,731 |
| Two tracks | 8 | Canary 1B v2 | 37.3, 36.8 | 37.1, 37.9 | -1% (inside) | 0.5 / 0.8 | 7.48, 7.44 | 7.45, 7.42 | 0% (inside) | 24.9, 24.4 / 24.6, 25.4 | 2,207 / 5,918 |

A card filled by another program, 9 minutes of Portuguese, word timing off. "Warning" is the app's busy-card
warning:

| Model | Free at the fit (GB) | Batch the app picked | Warning | Job, switch (s) | Job, feature on (s) | Job | Calls | Peak, switch / on (MiB) | Shared, switch / on (MiB) |
|---|---|---|---|---|---|---|---|---|---|
| Cohere Transcribe | 5.35 to 5.67 | 8 | no | 8.1, 8.1, 7.3, 7.5 | 7.5, 7.3, 7.5, 7.3 | +5% (inside) | +10% | 3,215 / 4,619 | 116 / 108 |
| Canary 1B v2 | 2.59 to 2.62 | 4 | yes | 6.2, 6.1, 6.0, 6.3 | ended by the app, 4 of 4 | - | - | 2,004 / 2,210 | 114 / 1,202 |
| Canary 1B v2 | 2.43 to 2.46 | 1 | yes | 9.2, 9.4, 9.1, 8.6 | ended by the app, 4 of 4 | - | - | 1,872 / 2,115 | 153 / 1,102 |
| Voxtral Mini 3B | 7.24 to 7.28 | 4 | yes | 13.6, 13.7, 13.6, 14.2 | 14.7, 14.0, 14.3, 13.8 | -3% (inside) | -4% | 6,091 / 6,460 | 79 / 111 |
| Voxtral Mini 3B | 6.75 | 1 | yes | 22.7, 22.5 | 22.7, 22.6 | 0% (inside) | 0% (inside) | 5,539 / 5,683 | 79 / 79 |

**What it means.**
- **A nearly full card:** with about 2.6 GB free the app gave Canary 1B v2 batch 4, with about 2.45 GB batch
  1. With the switch its worker stayed at 2,004 MiB or less. With the feature on it reached the memory step
  at call 5 of 7 (batch 4) or call 10 or 11 of 25 (batch 1), 526 to 1,202 MiB went into system memory, and
  the spill watch ended the worker. The job failed with "needs about 3.37 to 4.17 GB free …, 2.65 to 2.82 GB
  is free". Windows also moved up to 239 MiB of the other program's memory off the card.
- Voxtral Mini 3B and Cohere Transcribe fit on the filled card either way. Cohere Transcribe got batch 8
  with 5.35 GB free; with the feature on it filled the card to 11,795 of 12,288 MiB without spilling.
- **The busy-card warning** showed in every run at batch 4 and 1, the ended ones included. It didn't show
  for Cohere Transcribe, which got the same batch 8 as on a free card.
- **Cohere Transcribe** was slower with the switch again. On two tracks its job took 8% longer and its calls
  30% (19% without the slow calls described below). On the filled card its calls took 10% longer, its job
  5%, inside the spread.
- **Canary-Qwen 2.5B** is the second model with a steady cost in its calls: 19% on the long track and 14% at
  batch 4, after 7% on 12-09. One slow call in each raises the first two; without it they are 11% and 8%.
  Its job took 5% longer on the long track (two runs of each kind), as on 12-09, and 9% at batch 4, inside
  the spread.
- **Granite Speech 4.1 2B and Qwen3-ASR 1.7B** had calls 12% slower on the long track, after 8% and 7% on
  12-09, and 3% longer jobs. With two runs of each kind, and Granite's only 0.06 s apart, the job
  differences aren't shown to be real. Qwen3-ASR 0.6B's calls were 9% slower, its job the same within the
  spread.
- **Voxtral Mini 3B** is up to 4% faster with the switch or the same, after up to 7% on 12-09. **Voxtral
  Realtime 4B** is at most 2% slower. **Parakeet Unified English 0.6B and Canary 180M Flash** show no steady
  difference: their calls were 6 to 8% faster with the switch on the long track and 2 to 4% slower on the
  short input, mostly inside the spread.
- **Canary 1B v2** had calls 7 to 11% slower on 20 minutes of one track, nearly all of it from the slow
  calls described below: without them it is 1%. Its job was 2% longer, too little to call real with two runs
  of each kind. On two tracks both were the same within the spread.
- **The memory step** showed on the long track for Canary 180M Flash too, which hadn't reached it in the
  short runs of 12-09: with the feature on its worker went from about 915 MiB to a peak of 2,444 and 3,398
  MiB, from call 6 on, against 1,144 with the switch. Canary 1B v2 had the largest gap, 6,843 against 1,882
  MiB at batch 1 on 20 minutes.
- **Word timing** took the same time either way, within 0.4 s on average for every model.
- **Two tracks:** the worker stayed loaded from one track to the next, and the second track's calls cost no
  more than the first's, apart from the slow calls below.

**The slow calls** (calls 3 and 4 of Cohere Transcribe's long track in the entry above): the cause is still
unknown.
- For Cohere Transcribe they don't always follow the pieces. The second of the two tracks starts with the
  long track's pieces in the same groups of 8, so its calls 6 to 9 are the long track's calls 1 to 4. The
  pieces of the slow call 3 (1.53 to 1.97 s) took 1.19 s in one run here and 1.70 s in the other. Those of
  call 4 (1.27 to 1.49 s) took 1.15 and 1.17 s. So the length of the pieces and the number of words written
  don't explain it alone.
- They don't follow its call number either: in one run calls 6, 7 and 8 were slow, in the other none of
  these.
- Two other models had slow calls at the same place in both runs with the switch: Canary 1B v2 on 20 minutes
  of one track at call 9 of 10 (batch 4: 0.67 and 0.89 s against 0.45 and 0.46 s) and around calls 22 to 27
  of 37 (batch 1), and Canary-Qwen 2.5B on the long track at call 4 (2.39 and 1.85 s against 1.13 and 1.18
  s). These came about 4 to 5 s after the run's first call.
- They come mostly with the switch: 25 of 560 calls, against 7 of 560 with the feature on. A call counts as
  slow when it took over 25% longer than the fastest run of the same call, after allowing for the usual
  difference of its kind. Calls under 0.1 s and the runs the app ended are left out. Another way of counting
  gives other numbers but the same direction. Canary 1B v2 had 15 of the 25, Cohere Transcribe 4.
- The card's clock was no lower than in other calls, where there was a reading. In Granite's slow call 6
  (2.67 s with the switch, 2.11 s with the feature on, 1.57 s at best) the card was idle for about half a
  second.

**Still not checked:**
- Why those calls are slow. That some come at the same place in both runs is the best lead.
- A filled card with word timing on, and for the other eight models. Canary 1B v2 ran there with one amount
  of free memory per batch.
- A long recording at batch 4 and 1 for models other than Canary 1B v2, and several tracks for models other
  than Canary 1B v2 and Cohere Transcribe.
- Other NVIDIA cards and drivers. There is none here.

## Files with no ticked track in a joined run, and private text in server.log (2026-12-16)

**A joined file with no ticked track is left out.** It used to fail the whole project or run with "couldn't read
any audio from <file>": the run asked ffmpeg to extract no tracks from it, which ffmpeg refuses.
- `run_merge_pipeline` (Batch's joined projects and Transcribe & Merge) now passes only files with a ticked
  track to the extraction, the first pass included. Each file's start comes from the lengths of all files before
  it, so later files keep their times. The transcript's `sources` still lists the file, with its tracks
  `selected: false`, because the timeline is worked out from that list.
- The finished message says how many were left out (`MergedOutput.left_out_note`): in the Batch row,
  `get_progress` and `get_batch`. A joined project's file count, audio length and share of the batch's bar don't
  include the file (`batch._used`). `transcribe` and `run_batch`, in the command line and MCP, name it
  in `left_out`. The Transcribe & Merge page has no note: its finished line counts the ticked tracks, as before.
- With no ticked track in any file, the run or project fails with "no track is chosen in any of the 3 files".
  With one transcript per file, that file fails with "no track is chosen in <file>". Both said "couldn't read any
  audio from <file>" before. A ticked file that can't be read still fails with that.

**Search text and download access keys stay out of `backend\tmp\server.log`.** One rule covers the web server's
request lines, library messages, Python warnings, errors, and the message and details of every log entry: a web
address stops at its `?`, with "…" after it (`serverlog.without_query`). It doesn't cover what a library prints itself,
except WhisperX's word timing, whose `print` is the app's own. PyTorch prints the addresses of the models it downloads,
which have no key.
- The request lines keep the method, path and status. The Log tab's Search was the only private text in a request's
  address; transcript text, speaker names and filler words go in the body, which is never printed.
- Messages of the libraries that never hold transcript words, printed whole before, are now printed without the
  values they quote, as in the log.
- Three ways a key could get into the log files as well: an address without its host, as urllib3 writes it
  ("/models/a.bin?..."), an error that names an address (a failed download in a run, or a command's refusal), and
  an address given to a command as a file path, in its arguments. The same rule covers all three.
- A model download runs in a process of its own. Its errors go to a temporary file in the working folder and the rest of
  its output nowhere, so none of it reaches the console. When the download gives up, the last line of that file, if any,
  is its error, which the page and the command line show as it is.
- `get-log` and MCP's `get_log` read the log files themselves and are never logged, so their search goes nowhere.

**Checked:** `test_unticked_files.py` (first, middle, last and two of three files unticked, with and without the first pass;
Batch; the routes the command line and MCP use) and `test_console_addresses.py` (a real server whose console
goes to a file; library messages; a failed download; an address given as a path). Each fault was seen to fail on the old code. In Opera,
headless and muted, port 8812, with a transcription stand-in:
- Batch with the second of three files unticked: "Done in 2s · 1 file left out (no track chosen)", 18 s of track
  audio, the third file's lines at 8.5 s. With nothing ticked: Failed, with the reason.
- Transcribe & Merge with the first file unticked: the lines start at 5.5 s and 8.5 s.
- Text typed in the Log tab's Search: in neither `server.log` nor the log files.
- `transcribe --wait`, `run-batch --wait` and MCP's `run_batch` with `tracks` 2 named the file they left out.

Full suite: 1124 passed, exit code 0, run on its own.

**Not checked:** a run with a real model, because this work was to stay off the graphics card; a real download from
Hugging Face that fails with a signed address.

## A failed download's access key, on the page and in the command line (2026-12-16)

A failed download could show its whole web address, access key included, on the page, in the command line and in MCP.
A download runs in a process of its own, and `DownloadManager._run` (`backend\app\modelstore.py`) copied the last
line of that process's errors into the download's error and retrying text as it was.

- Both texts, and "couldn't reach the download server: …", now stop each web address at its `?`, with "…" for the
  rest, by the server log's rule (`serverlog.without_query`). A run or command that fails because of the download
  repeats the download's error, so it has the cut address too.
- The address is cut before the retrying text shortens the reason to 120 characters.
- Whether an error is one no retry can fix is still decided from the whole line (since the next entry, without its
  web addresses).
- Every model download goes through this code: Whisper, the models beside Whisper (Phonon included) and word timing.

The entry on files with no ticked track and `server.log` says the page and the command line show a download's last
line as it is. They now cut its addresses.

**Checked:** two new tests in `test_modelstore.py` with stand-in downloads whose errors name an address with a key: the
download's status and retrying text, the progress line and error of a run that needed the model, and "couldn't reach
the download server". Both failed on the old code. Full suite: 1126 passed, exit code 0.

**Not checked:** a real download from Hugging Face or PyTorch that fails with a signed address; the page in a browser.

## Model downloads: retries, and the reason of a failed one (2026-12-16)

**A download no longer gives up because of digits in an address.** `DownloadManager._run` (`backend\app\modelstore.py`)
took an error as one no retry can fix when its last line had "401", "403" or "404" anywhere, so a key, port, size or
file name with those digits ended the download at once.
- The codes now count only as an answer: "HTTP Error 404" (urllib), "404 Client Error" (requests, huggingface_hub)
  and "Tunnel connection failed: 403" (a proxy's answer). The other texts of `_PERMANENT` ("Not Found",
  "No space left" and so on) are as before.
- Web addresses are taken out of the line before either is looked for, also an address without its host after "url: ".

**The command line and MCP say why a download failed.** `list-models` and `list_models` have a new field for each
model, `download_error`: the reason its last download failed, on one line, else null. It shows as long as the Models
page shows the reason: until a new download of the model starts, the model is installed or removed, or the server
restarts. `download` is still only the progress of a download queued or running. `download_model` answers as before,
with the new download's state and an empty `error`. `status` lists only downloads queued or running, as before.

**"error" never shows without its reason.** The status was set before the reason, so a run, the page or a command that
read the download in between got "error" with no reason. The reason is now set first, in all three places.
"retrying" had the same fault, and its reason was also emptied just before the status went back to "downloading".
That reason is now set first and no longer emptied.
Each download starts with an empty error, so a new one never shows the old reason.

**Checked:** new tests in `test_modelstore.py` and `test_status_downloads.py`, those for the three faults seen to fail on the
old code. The test of errors no retry can fix passes on both: it guards against the new rule missing one. Most of the
error texts are made by the installed requests and huggingface_hub and by Python itself. The tests of the third fault
look at the download after every single write to it, so they don't depend on timing. On a real server, port 8814, with the download server's address set to a closed
port: `list-models` gave the reason, as text and with `--json`.
Full suite: 1151 passed, exit code 0, run on its own.

**Not checked:** a download from Hugging Face or PyTorch that really fails.

**Found, not changed** (all three fixed since: see "Model downloads: the remaining faults", the next entry)**:**
- A lost connection, a 403, a 429 or a server error while a file is looked up on Hugging Face ends the download at
  once. huggingface_hub then raises `LocalEntryNotFoundError`, and that name contains "EntryNotFound".
- The first request of a download, for the model's size and file list, is never retried: any failure of it ends the
  download with "couldn't reach the download server: …".
- Only the last line of an error is looked at, and huggingface_hub often writes the code in an earlier one. So a gated
  model whose file is refused, and a 403 on the file request itself, are retried until the download gives up.

## Model downloads: the remaining faults (2026-12-16)

This fixes the three faults the entry above lists under "Found, not changed", and a fourth. The fetch process
(`backend\app\fetch.py`) has the real error, so it now says whether a retry can help. The app no longer searches the
error's text, except for a proxy's refusal, which is only there: `_PERMANENT`, `_PERMANENT_STATUS`, `_ADDRESS` and
`_no_retry_helps` are gone from `backend\app\modelstore.py`.

**How it decides.** `fetch.why` looks at the error and at the errors behind it. The process ends with its answer as the
exit code, and the reason is the last line of its error output:
- 40 (`NO_RETRY`), the download fails at once: a server's answer from 400 to 499 except 408, 425 and 429; a proxy's
  refusal (401, 403, 404 or 407); a full disk; a file or folder Windows blocks; `HF_HUB_OFFLINE` set.
- 41 (`NEW_ADDRESS`): in a Hugging Face download, the same server answers when they come from the storage it sends the
  file from (any host but Hugging Face's own).
- 1 (`RETRY`): everything else, as before. A process that dies without a word is retried too.

**A dropped connection while a file is looked up is retried.** huggingface_hub raises `LocalEntryNotFoundError` for a
lost connection, a 429 and a server error, and the app took that name for a missing file. The reason shown is now the
error behind it, where huggingface_hub says "check your connection". A file that isn't there still fails at once.

**The first request is retried.** `_plan` asks for the model's size and file list. A passing failure is retried with the
limit and waits of the rest of the download (`MAX_STALLS` = 4 attempts; 2, 4 and 6 s), counted on its own. It shows as
"retrying", with the reason in the progress text after "connecting…". Cancel ends a wait at once; during the request
itself it takes effect when the request ends. When it gives up, the message is "couldn't reach the download server: …",
as before. A refusal or a missing model still fails at once.
- The request now waits at most 10 s to connect to each address of the server, and at most 10 s for data after that
  (`_ASK_SECONDS`). The limit was 30 s for a torchaudio file, and there was none for Hugging Face, so a server that
  accepted the connection and never answered held a download on "connecting".
- How long a run without a connection takes to fail, before and now: 0.5 s and 12.5 s without a network (the server's
  name isn't found); 2.5 s and 20.5 s when the connection is refused; 21 s and 52 s when the network drops everything
  without an answer, measured with one server address. Each further address adds 21 s before and 40 s now.
- When the connection goes during a Hugging Face download, giving up takes about two minutes or more: huggingface_hub
  tries for about 23 s by itself in each attempt.

**A refusal fails at once, and says so.** A gated file was retried until the download gave up, because the code and the
word "gated" were in earlier lines than the one the app read. The fetch process's reason now begins with "the download
server refused access" (401 or 403), "the download server doesn't have this file" (404) or "the download server refused
the request", followed by the server's whole message on one line.

**An expired address doesn't end a long download.** Hugging Face sends a file's download on to its storage, at a signed
address that is good for a limited time. Each attempt asks Hugging Face for a new one. Within an attempt,
huggingface_hub resumes by itself after a connection that went silent: with the old address for some files, and a 403
once it has expired, and through Hugging Face again for files it also offers by its newer transfer method, Xet (three of
the app's models checked: all do). So a refusal by the storage is retried with a new address, from the kept part of the
file. Only a second refusal in a row, with nothing gained, ends the download.

**A download always ends.** An unexpected error in the download's thread (no working folder for the process's log, a
process that can't be started) left the download on "connecting" for good, and a run that waited for the model waited
for good too. The download now ends as "error" with "the download stopped on an error: …", which frees its place for the
next one, the fetch process is stopped if it runs, and the error goes in the server log (source `download`).
- The app looks at the size of the files once a second. A file renamed or deleted in the middle of that look was such an
  error too; the look is now repeated a second later.
- A cancel during a first request that then fails shows as "canceled", not as the failure.

**Checked:** `test_download_faults.py` is new. Its Hugging Face cases run the installed huggingface_hub, most of them in
the real fetch process, against a stand-in for Hugging Face and its storage on this machine. The tests for the four
faults failed on the old code. On a real server, port 8815, with the stand-in: `list-models` (text), and MCP's
`list_models` and `status`, for a gated file, a missing model, a cancel while it waits, no working folder (its reason
read once the folder could be made again), and passing failures that end in an installed model.
Full suite: 1180 passed, exit code 0, run on its own.

**Not checked:** a real download from Hugging Face or PyTorch that fails or whose address expires; the page in a browser
(its code didn't change, and its texts come from the server).

**Found, not changed** (the first two fixed since: see "Two small faults", the next entry)**:**
- The Models list (and `list-models`) answers with an error 500 while the app's default working folder is needed and
  can't be made.
- Phonon's package prints several lines when the disk has too little room to unpack the model. The app reads the last
  one, a hint about a setting of the package, and retries until it gives up.
- A torchaudio file that was fully fetched but not yet renamed when the server stopped (its `.part` is complete) can't
  be resumed: the next request asks for the part after its end, which a server answers with 416. It now fails at once,
  where it was retried until it gave up. Remove deletes it, and the next download starts over. This is read from the
  code, not tried.

## Two small faults: the Models list without a working folder, Phonon without disk space (2026-12-16)

This fixes the first two faults the entry above lists under "Found, not changed".

**The models are listed while the default working folder can't be made.** The list asks whether the saved folder can be
used, and that check also makes the default folder when it is needed. When Windows refused, the whole answer failed. The
list now gets its line from `leftovers.working_folder_problem`, which puts the refusal in words. The page shows it in red
under the **Working folder** box, and `list-models` and MCP's `list_models` give it as `working_folder_problem`:
- The default is the folder in use: "can't use the default … (why); runs and model downloads need it".
- A saved folder can't be used either: "can't use … (why), nor the default … (why); runs and model downloads need one of
  them".

Nothing is made anywhere else. A run or a download that needs the folder still fails with Windows' reason. The other
read-only answers tried don't use the working folder: `status`, the cache figures, the filler words, the Benchmark's
history and recording, the log. The page's previews and waveforms write files there, so they still fail.

**Phonon without enough disk space fails at once, with the figures.** Its package (fermion-research 0.2.15) checks the
disk before it fetches the model: it wants room for the whole download (156 MB), the unpacked model (178 MB) and 64 MiB
to spare. If there is less, it prints the figures over several lines and ends the process without an error that names
the disk.
- The app's own check, before a download starts, counted only what was left to download. For Phonon it now counts what
  the package asks for, 401 MB (`unpack_bytes` in `ENGINE_MODELS`; a test compares it with the package; where the package's `.fsq` decoder doesn't load, it
  fetches a 163 MB archive instead and asks for 408 MB, which only its own check covers). The download
  isn't started, and the message is "not enough disk space: needs 401 MB (the download, the unpacked model and some to
  spare), … free". The package asks for the whole download even when part of it is already there, so the app does too.
- If the disk fills after that check, `fetch_phonon` reads the figures from the package's message: "not enough disk space:
  needs ~0.33 GB (0.16 GB download + 0.18 GB unpacked model) and some to spare, … free". It isn't retried.
- A disk that fills during the download or the unpacking already ended the download at once. Its reason, for every
  model, now usually reads "not enough disk space: No space left on device" in place of "OSError: [Errno 28] No space left on
  device".

**Checked:** new tests in `test_working_folder.py` and `test_download_faults.py`, which failed on the old code. One runs
the installed package in the real fetch process, with stand-ins for the free space and the model's description. On a
real server, port 8816, with a file where the default folder belongs: `list-models`, `status`, `cache-stats`, the
Models page in Opera, and a run and a download, which failed with the reason.
Full suite: 1186 passed, exit code 0, run on its own.

**Not checked:** a disk that is really full, and a real Phonon download.

**Found, not changed** (all three fixed since: see the next entry)**:**
- The server doesn't start while the default working folder is needed and can't be made: it makes its folder for the
  page's files as it starts.
- **Back to the default** saves the setting and then answers with an error 500 when the default folder can't be made.
- A default folder that is there but that the app can't write in isn't reported in the list; only a run, a download or
  a preview fails.

## The default working folder can't be used, and downloads broken off for real (2026-12-16)

This fixes the three faults the entry above lists under "Found, not changed", and four more.

**The app starts when its default working folder can't be used.** It made its folder for the page's files as it
started, and stopped when Windows refused. It now starts, writes the reason to the server log, and gives it as
`working_folder_problem` as before. What needs the folder fails with that sentence and works again, in the same server,
once the folder can be used:
- A run ends as failed, and a download with "the download stopped on an error: can't use the default …".
- The requests behind previews, waveforms and Label Track answer 503 with the sentence (`leftovers.NoWorkingFolder`,
  handled in `main.create_app`). They answered 500. When only `wm_uploads` can't be made in a folder that is fine
  otherwise, they say "can't make … (why); the page's previews and Label Track need it". `working_folder_problem` doesn't report
  that case.
- The page shows it beside the control that was pressed. The Play button of a track and of a line showed nothing when
  the server refused the audio, whatever the reason, and Label Track showed only the status code: both now ask
  the server why (`audioRefusal` in `frontend/app.js`). After a failure the next press of Play tries again; it took two
  presses before.

**Back to the default is refused while the default can't be used.** Nothing is saved, and the page, `set-working-folder`
and MCP's `set_working_folder` say "can't use the default … (why), so the setting stays as it was".

**A default folder the app can't write in is reported**, in the same words as one it can't make. The default is now
checked each time it is needed: the app makes and removes a folder and a file in it.

**The check of a folder that refuses new files never ended.** It used Python's `tempfile`, which on Windows takes a refusal for
a name already in use and tries the next one, two billion times. Saving such a folder as the working folder, or having it
saved, kept the request busy for good. The check now tries once.

**A slow line never got a Hugging Face model.** huggingface_hub writes a file to disk 10 MB at a time, and the app restarts a
download that brings nothing to disk for 90 s. Below about 115 KB/s no block was ever full in time, so each attempt
started at the same place and the download gave up. `fetch.py` now has it write 1 MB at a time, as the app's own
download of the torchaudio files does. A connection that breaks loses at most 1 MB instead of 10. The line must now
bring 1 MB in 90 s, about 12 KB/s.

**A lost connection says so in words first:** "lost the connection to the download server: …", then the library's own
text, in the retrying text (which keeps the first 120 characters of the reason) and in the final reason. It was only the
library's text. Time-outs and proxy, address lookup and certificate errors begin with the same words (certificate errors: changed
the same day, next section).

**Checked, the working folder:** new tests in `test_working_folder.py`, which failed on the old code; the unwritable folders are real ones, with a
Windows rule that denies new files, new folders or both. On a real server, port 8821, in Opera, with a file where the default
folder belongs: the start, the Models page, `list-models`, a run, a download, Play on a track and on a line, the
waveform and Label Track, and all of them again after the file was removed, without a restart. With the Windows rule on
the default folder: the start, the Models page, `list-models`, and **Back to the default** on the page and in the command line.

**Checked, real downloads:** from Hugging Face (Whisper tiny and base) and PyTorch (English word timing, 378 MB) into an
empty cache, through a small pass-through proxy that was stopped partway, on the page in Opera:
- A break of a few seconds: the row says "retrying (attempt 2)" with the reason, the bar stays where it was, and the
  download goes on from the kept part.
- A break that lasts: the PyTorch download gave up after about 40 s, the Hugging Face one after 2 min 45 s. The row shows the
  reason in red with **Resume** and **Remove**, and `list-models` gives it as `download_error`.
- **Cancel** while it waits to retry: "canceled" within half a second, with **Resume** and **Remove**.
- **Resume** afterwards went on from the kept part each time, and the models were installed. The PyTorch file loads.
- A line of 90 KB/s: "0% · no data for 90 s, retrying", three times, with the old code; steady progress with the new.

**Checked, Cancel during a Benchmark:** on the page in Opera, with the graphics card and the built-in English test, on Whisper
small, base and tiny and Canary 180M Flash, in that order:

| Cancel pressed at | Usable again after | Status line | Bar | Table and History |
|---|---|---|---|---|
| "Warming up the GPU", the server's first model load | 4.3 s | "Canceled" | 0% | nothing timed, nothing kept |
| "Benchmarking Whisper base (2/4)", while it loads | 0.7 s | "Canceled · the models timed before that:" | 25% | Whisper small |
| "Benchmarking Canary 180M Flash (4/4)", as its process starts | 2.1 s | the same | 75% | the three Whisper models |

- **Pause** and **Cancel** go grey at the press. At the end they disappear and **Benchmark downloaded models** can be pressed
  again. Each next Benchmark started normally, and a whole run ended with "Done in 7s · 4 models timed".
- A cancel waits for the load under way. The one at "Warming up the GPU" came before the model was on the card: it
  loaded (710 MB), then went.
- The memory goes back as the Benchmark ends: from a peak of 1,331 MB, the server held 358, 375 and 396 MB after the
  three cancels and 396 MB after the whole run. Canary's process had 228 MB and was gone before the page said "Canceled".
- Those 358 to 396 MB are the idle amount this file gives for a server that has used the card: about 0.3 GB, its CUDA
  context and libraries, growing a little with each load. `release-gpu` then answers "no model was loaded; nothing to
  release" and the amount stays. All of it went when the server stopped.

**Not checked:** a real Phonon download; a Cancel in the middle of a long recording in a Benchmark.

Full suite: 1198 passed, exit code 0, run on its own.

**Found, not changed:**
- A download that fails leaves nothing in the server log, except when the app itself had the error. Its reason is on the Models page and in
  `list-models` until a new download of the model starts, the model is installed or removed, or the server restarts.
  (Fixed the same day: next section.)
- The speed and the time left come from the last second alone. On a line of a few MB/s or less they jump, and
  disappear in a second that brought no full block.
- The table of an earlier Benchmark stays under a new one while it runs, with no word that it is the earlier one's. From the
  code, it also stays under "Canceled" when the new one had timed nothing. (Fixed the same day: next section.)

## Subtitles in time order, the old Benchmark table, failed downloads in the log, and three rare faults (2026-12-16)

**SRT subtitles were in the order of their lines, not of their own times.** A long line splits into several subtitles,
and all of them were written before another speaker's that started in between: A 153.7, A 162.5, B 155.9. `to_srt` now
puts every subtitle of the file in the order of its start time as written (after safe cut times and padding), and numbers them in that order: A 153.7, B 155.9, A 162.5. TXT, CSV and JSON still write line after line.
- With a name on every subtitle (the default), no subtitle's start, end or words change, only the order. Subtitles that overlap in time still do.
- Equal starts, in milliseconds as written: the line that comes first in the file's order of lines goes first. The
  subtitles of one line keep their order, also where its word times run backwards. A line with no timing stays right
  after the last subtitle of the line before it.
- *Name only on speaker change* compares with the subtitle before it in the file, so a speaker who goes on after an
  interruption is named again.
- That name takes room in *Chars/line*, which can change how the line splits, so when its subtitles start, so who is
  named. The rule (`srt_subtitles` in `export.py`): lines are split without a name first. When a name doesn't fit on a
  line's first subtitle, the line is split again with room for it there, as before. When it doesn't fit on a later one,
  the line is split exactly as with a name on every subtitle, though only those after another speaker show it. This
  repeats until every name fits or has its room already (a name can be longer than the line); a line never loses its room again, so it ends. 6,000 generated lines of three speakers
  talking over one another took 4 to 6 rounds, 1 s at most.
- Every way to an SRT uses `to_srt`, so all give the same file.
- The Export pop-up's preview cut the SRT sample by writing the file from its first lines only, which works only while a
  line's subtitles stand together. It now takes the finished file's subtitles from the first to the last of its
  six lines, with any subtitle of another line between them (`srt_excerpt`).

**Starting a Benchmark clears the table on the page**, with its notes, also one opened from the History. It goes once the
server has started the new run; when the start is refused or the server doesn't answer, it stays. The earlier runs stay
in the History, and one can be opened there while a run is going. It then says "Run of …" above it, until the new run's
table takes its place.

**A model download that fails is in the server log:** one entry of level error, source `download`, with the model's id and
the reason the Models page shows. An error of the app's own still has its one entry, with the traceback. A canceled
download has none. A cancel that arrived as the last attempt failed used to end as a failure, and now ends as canceled.

**The three rare faults were all real** and are fixed:
- *A run could hang on a saved working folder that stopped taking new files within 30 s of its check.* Runs, Label
  Track, the Benchmark and downloads made their folders and the download's log with Python's `tempfile`, which on
  Windows tries a refusal again about two billion times. `leftovers.new_dir` and `new_file` try once, and nothing in the
  working folder uses `tempfile` any more. The run fails at once: "can't make a new folder in … (Access is denied); runs and model
  downloads need it" (a download: "can't make a new file in …"). The next one checks the folder again, so it uses the default folder.
- *A server's certificate that can't be checked* was called a lost connection and retried. The download now ends at once
  with "the download server's certificate couldn't be checked: …", then the library's text, also at the first request.
  Other connection faults are as they were.
- *A `wm_uploads` that is there but takes no new files or folders* answered 500. Play, waveforms and Label Track now
  answer 503 with "can't write in … (Access is denied); the page's previews and Label Track need it".

**Checked:** new tests for each, which failed on the old code, among them generated files of three speakers talking over one
another, with seven sets of export settings, where no start is earlier than the one before. The folders that refuse files are real ones, with
a Windows rule; the certificate is one nobody vouches for, on a local server. On a real server, port 8822, in Opera:
- The Export pop-up's preview of a line with an interruption, with the name on every subtitle and only on a change.
- The Benchmark, with a stand-in for the timing: a second run started under a table, canceled with nothing timed, a
  refused start, a run started under a table from the History, one opened there during a run, and a reload during a run.
- A download from the server with the bad certificate: the reason on the Models page, in `list-models`, on the Log tab and in `get-log`, there also
  after a restart.

**Not checked:** a Benchmark on the graphics card (nothing in its timing changed, only how its folder is made and deleted); a
download from a real server with a bad certificate.

Full suite: 1295 passed, exit code 0, run on its own.

**Found, not changed:**
- huggingface_hub itself looks a file up again five times, after waits of 1 to 8 s, before it reports a bad certificate. The app's
  first request doesn't go through that, so a download ends at once there; a certificate that goes bad between that request and
  the files takes the library up to about half a minute more.

## Four small faults: download speed, a cancel during an app error, a typed label, Parakeet's restart (2026-12-18)

**The download speed and time left jumped on a slow line.** They came from the last second alone, and a slow line brings
1 MB at a time, so the speed swung between the block's size and nothing, and disappeared in a second without a block. It is
now the average over the last 20 seconds (`SPEED_SECONDS` in `modelstore.py`), on the Models page, in `list-models` and in a
run's download message alike. A stalled download shows no speed once 20 seconds have brought nothing.

**A download canceled at the moment the app itself had an error** was marked failed and logged as an error. `_queued` now
checks the cancel first, as `_fail` already did: it reads "canceled", with no error and no log entry.

**Two tracks both typed "Host (track 2)", one of them track 2.** Their labels are `Host (track 2) (track 2)` and
`Host (track 2) (track 3)` (unchanged). The first was read back as made from `Host`, so:
- **Remove speaker** of either gave the other no plain name back. Now the one left gets `Host (track 2)`.
- On Transcribe & Merge, track 2's name box, which says `Host (track 2)`, didn't rename its lines after a run. Now it does.
The read-back (`_plain_names` in `speaker_names.py`, `plainNames` in app.js) gives every name a label can have been made
from; Remove speaker takes the one match, and no answer when there are more. The page and `edit_lines` (CLI, MCP)
use it.

**Parakeet's log didn't say why it restarted** when a run with word timing needed room its batch didn't keep. It now logs
"parakeet-ultra: loading again with room for word timing (batch size 8 was fitted without it)", as Whisper does. Any
graphics card model beside Whisper gets the same line.

**Checked:** a new test for each, which failed on the old code (the old speed read 1.0, 0, 1.0, 0 MB/s where the new one
holds at about 0.5). Full suite: 1302 passed, exit code 0, run on its own. `app.js?v=121`.

**Not checked:** a real slow download in the browser, and a real Parakeet run with word timing on a squeezed card (the
restart itself is unchanged; only the log line is new).

## Start over on Batch, Transcribe & Merge and Label Track (2026-12-24)

There was no way to begin with something new except removing every file and reloading the page: on Transcribe & Merge and Label
Track the old transcript stayed after the last file was removed, on Batch the old Progress panel, and on Label
Track the speakers too, which can't be removed one by one.

- **Start over**, at the right of the first panel's heading, empties the tab back to its start screen. Removing the last file, or Batch's last
  project, does the same. Files on disk and the settings stay (language, merge options, Batch's output folder).
- It asks first in these cases only (`mayDrop`, `unexported` in app.js): a transcript not exported, or changed since;
  Label Track regions with a speaker that differ from those of the last finished run; Batch projects with files, unless they are
  as they were when the last finished batch was started, and no file of it failed or was canceled.
- During a run it is refused, with the reason under the heading.
- On Batch, **Run batch** is now also off while a **Retry** or **Restart** runs. It could start a second batch that shared the
  Progress panel, and the end of one made the page forget the other.
- On Label Track, a waveform taken away while it loads no longer reports that its audio couldn't be loaded.
- **Load another…** in Edit Transcript dropped changes without asking. It now asks when there are any that aren't exported.
- Page only: the CLI and MCP keep nothing between commands that would need it.

**Checked:** in Opera, muted, on a server of its own (port 8811), 37 checks over the four tabs, with stand-ins for the runs, the
speech detection and the file picker; the page at 1440 and 800 px wide. New tests in `test_start_over.py`.
Full suite: 1307 passed, exit code 0, run in six parts at once, each with a scratch folder of its own (`WM_TEST_TMP`). `app.js?v=122`, `labeltrack.js?v=34`, `styles.css?v=64`.

**Not checked:** after a real run on the graphics card (nothing in a run changed).

**Found, not changed:**
- When the files are changed during a run (for example one added, then the first removed), the finished transcript takes its
  playback and export folder from the files on the page now, not from the run's: on Transcribe & Merge (`pollJob`, its track count too) and Label Track (`poll`).
- **Open in editor** on a Batch row replaces the transcript in Edit Transcript without asking, also when it has changes.

## Code review, first round: lost work, wrong times, overwritten transcripts (2026-12-24)

A review of the whole app found 60 faults. The 15 most serious are fixed here.

**Recordings and transcripts**
- **A track that starts late, or has a hole in its timestamps**, had its lines placed too early. Every extraction (clips, samples and
  the all-tracks mix too) now fills the gap with silence (`_ON_CLOCK` in `extract.py`). A difference under 0.1 s is left
  alone: ordinary `.webm` and `.wma` files start a few ms late, and filling that would change their audio and lose their saved results.
  A file with such a gap is transcribed again, because its audio changed.
- **Names, folders and tags with letters such as Á, Í, Cyrillic or Japanese** made a file impossible to add, because `ffprobe`'s
  output and the file pickers were read in the Windows code page. They are read as UTF-8 now. **Folder** left such files out without saying so:
  files it can't read are now named on the page and in the server log (`/api/add-folder` with `"unreadable": true`).
- **A file that stores no length** counted as 0 s, so the next file of a joined transcript started on top of it. Its length is now
  measured, by reading the file to its end without decoding it. Such a file takes longer to add.
- **Batch** wrote one transcript over another when two of the same name finished in the same minute (two projects of one name that
  each have an `a.wav`, two batches at once, names that differ only in upper and lower case), and both rows said done. Choosing the name and writing the files is now one
  locked step (`_write_new`), and the second gets `_2`. Restarting a file within the same minute also gives a `_2`.
- **A batch canceled** just before the next file's audio was read could read Failed, with a meaningless error (`extract_ahead`). It now
  reads canceled. Found while testing this round, not by the review.
- **Label Track** could join a recording that was still being read, and kept the short result. An extracted file now gets its
  name only when it is finished, with one lock per file; a second request waits. Removing a file ends its extraction.

**The page**
- The run buttons and **Open in editor** ask before they replace a transcript with changes that aren't exported. The old transcript is
  hidden once the server accepts the run, and comes back when that run is canceled or fails, under the line "This transcript is from
  an earlier run. The last run ended without one." This changes the rule of 2026-11-27, which kept it hidden for good.
- A transcript keeps the recording, folder and track count of the run that made it, whatever happens to the files on the page during or after the run.
- A digit typed in a text box, number box or list on Label Track no longer gives the selected regions to a speaker.
- Regions or labels changed while speech detection runs are no longer replaced without a question.
- **Shutdown** names the tabs whose transcripts have changes that aren't exported. A transcript hidden by a new run isn't named: its
  changes were already given up in the question before that run.
- **Long transcripts open fast.** Each text box was measured and sized on its own, so the time grew with the square of the lines. All
  are measured first and then sized. Opening 1,000 lines went from 5.0-12.8 s to 0.2-0.3 s, removing a line from 3.9-11.3 s to
  0.3-0.4 s; 3,000 lines open in 0.9 s.

**CLI and MCP**
- `edit_lines` calls sent at the same time all answered ok and kept one edit. They now run one after the other within one program.
- A failed save of an edited copy left it empty. It is now written beside the old one and swapped in.
- `add_files` on a folder lists the files that can't be read, with no tracks and a `warning`; `transcribe` and `run_batch` leave them out and list them
  under `unreadable`.

**The server** refuses, with a 403, requests that name another website as their origin (another port of this machine counts as one) and
requests under any host name but `localhost` and `127.0.0.1` (`OwnPageOnly` in `main.py`). It allowed any website before.

**Known gaps:**
- In `.ts`, `.m2ts`, `.mpg`, `.ogg` and `.opus` files, a hole longer than 10 s still gives times that are too early: ffmpeg takes the jump for a clock
  that started again. In `.ts`, `.m2ts` and `.mpg`, so does a late start of about any length when no track that starts on time is read with it
  (Label Track, samples, one-track clips, a run with only that track ticked, a video's only audio track); `.ogg` does this from about 10 s.
  AVI files are wrong for any hole or late start. MKV, MP4, MOV, FLV and WMA are right.
- Two separate programs editing one transcript at the same moment can still lose an edit.
- Narrowing the window after a transcript is drawn can cut off text that then needs another line, as before.

**Checked:** each fix has tests that fail on the old code. Ordinary recordings give byte-identical audio (40 compared), so their saved results stay
valid. The page faults were reproduced and rechecked in Opera, muted, with stand-ins for the runs and the pickers. On a server of its own (port 8811), a request
from another website and one under another host name were refused, and the page's own worked. Full suite: 1408 passed, all parts exit code 0.
`app.js?v=123`, `labeltrack.js?v=35`, `styles.css?v=64`.

**Real run on the graphics card** (large-v3 with word timing, short English clips, not timed): a track starting 8 s late in an `.mkv` gave the same lines at the same
times as the same track with 8 s of silence in front; two Batch projects of one name kept both transcripts; two recordings joined on
Label Track were transcribed at full length; no errors in the log.

**Not checked:** the real file and folder windows.

## Code review, second round (2026-12-24)

More faults from the same review, and one new warning.

**New: the wrong-language warning.** Told that English speech is Portuguese, Whisper writes a rough Portuguese translation and says
nothing. Where a language is chosen and a multilingual Whisper model writes the text, that model now first listens to the track
(`_listen` in `transcribe.py`, the rule in `language_check.py`). When the other language is at least 0.8 sure over at least 10 s of speech,
and isn't one easily taken for the chosen one, the run warns: "This sounds like English, but Language is set to Portuguese." It never
changes the run or its text. The page shows it under the progress and above the transcript (`showGpuNote`, `heardWarning`,
`projectWarning`); the CLI and MCP give `language_warning`, and the JSON keeps `heard` and `heard_confidence` per track.

**The page**
- A name typed in a track's box during a run didn't reach the run's transcript. It now goes into the transcript when the run ends
  (`renameTypedMeanwhile`), and a join question there starts on Cancel.
- The Export file name went back to the default whenever the editor was redrawn. It now stays with its transcript, and an emptied box
  gets the default back.
- A Start or End that wasn't a time became 0. Now minutes:seconds, plain seconds and a comma before the decimals are read, and anything
  else is refused under the row with the old time put back (`parseTime`).
- Escape in a line's text went back to the text as the row was first drawn. It now goes back to the text as it was when the cursor came in.
- Choosing the same file again in Edit Transcript did nothing. It opens it again.
- A second start of the app emptied the running app's Label Track audio and previews. Each app now has its own
  `wm_uploads_o<process>-<start>_files`, deleted at the first start after that app has ended; an old plain `wm_uploads` goes after 72 hours.

**Export and SRT**
- An SRT made with "Name only on speaker change" opened with "Speaker" on every unnamed line. Those lines now get the speaker before them
  (page and CLI).
- With subtitle limits off, a blank line inside a line's text ended the subtitle there. It is left out.
- A subtitle limit of 0 (an emptied box) lost text; 0 counts as 1. A padding below 0 is refused.
- A browser download whose name had a long dash or letters such as Japanese or Cyrillic failed. The name is now also sent encoded (`_attachment`).
- A CSV written by Batch had an empty row after every row. Its line ends are no longer doubled.

**Batch**
- A project name Windows can't use for a folder (`AUX`, dots or spaces at the end, too long) lost its transcripts or failed. The folder name is made
  safe: `AUX_`, the end cut.
- An output folder that couldn't be made failed only after everything was transcribed. It is tried first (`outfolder.py`): the batch
  is refused at the start, or a project whose own folder can't be made fails before its files are transcribed.

**Merging**
- A line without word timing in Japanese, Chinese, Thai or other text without spaces counted as one word, so long lines passed as
  backchannels. Each character counts as a word.
- Bleed between two long lines that said the same was missed: from 200 characters on, the comparison skipped common letters
  (`autojunk=False`).

**Models and Benchmark**
- After a model failed to load, the one before was handed out unloaded, and every run on it failed. It is now loaded again.
- A Whisper download that stopped before its last small file counted as installed and wouldn't load. A vocabulary file is now required,
  and `model.bin` comes last.
- Remove could delete a model a Benchmark was about to test. It is refused for every speech model while a Benchmark waits, runs or is paused.
- When the model that detects your recording's language didn't fit on the card, no other model listened for it. The next
  model that can detect now takes over; with none, the recording is left out with a note.
- A half-written saved result made its track fail on every run, and two settings saved at the same moment lost one. Both are written to a
  file beside them and swapped in; a saved result that can't be read counts as not saved.

**CLI and MCP**
- `transcribe --out` and `run-batch` found an unknown format or an unusable folder only after transcribing. Both are refused first.
- `--names ",Guest"` gave Guest to track 1. An empty place keeps that track's default name.
- `edit-lines` could make a line end before it starts, and a timed line kept `no_timing`. The first is refused; the flag goes once the line is timed.
- A project or file number of 0 or below meant another project or every file. It is refused.
- `get-transcript`, `export` and `edit-lines` gave a confusing answer for a missing file, a folder or a file of another kind. Each is now refused in a sentence that says which.

**Checked:** the wrong-language warning ran on the graphics card with real speech. With Language set to Portuguese, 3 of 4 English
clips warned with large-v3 (sure 0.94 to 1.00) and 1 of 2 with small; on the clips it missed, the model was only 0.69 and 0.56 sure of
English, below the 0.8 the warning needs. English clips with Language English and European Portuguese clips with Language Portuguese
gave no warning. The text was the same with and without the check on all 7 clips compared, and the check took 0.6 to 0.9 s per clip once
the voice detection was loaded. It also ran through a server of its own with `transcribe --wait` and a two-file `run-batch`: only the
English file got the warning. Full suite: 1573 passed, all parts exit code 0. `app.js?v=124`, `labeltrack.js?v=35`, `styles.css?v=65`.

**Not checked:** the warning on a recording of an hour or more, and on the page during a real run.

## Code review, third round (2026-12-24)

Sixteen smaller faults from the same review.

**Saved results and questions**
- Continuing without word timing at a run's question was saved as a result with word timing, so every later run got that text, with
  no word times and without asking. It is now saved as a run without word timing (Label Track keeps that mark too), and such a result
  saved earlier is no longer taken for one with word timing.
- With Auto-detect treating Portuguese as Portugal's, the compressed CAMÕES saved its text under the same key as the full one, which
  then reused it. The compressed one's text now has a saved result of its own.
- A different language chosen at that question was saved as Auto-detect's own result, so every later Auto-detect run of the file got it
  without asking. It is now run and saved as if chosen in the Language dropdown. A result saved the old way is still reused until
  Clear cache: nothing in it tells it apart.
- A restarted file or a retried Batch project reused the answer given in the run before. It asks again.
- A restarted file's project took the earlier run's pause off its time again, and a cancel sent once the project had finished canceled
  the file restarted after it. The project's clock starts fresh, and a cancel left over from a project that has ended is dropped.
- A file restarted while its canceled project was still stopping was accepted and then canceled without running. It is refused until
  the project has stopped.

**The page**
- With the app open in two browser tabs, each tab's save of its settings wrote over the other's. Each tab now writes only what changed
  in it, and the other tab shows those changes after a reload (`saveSettings`).
- Space on a folding heading played or paused the audio. It now opens or closes the heading.
- In Label Track, Detect speech, Transcribe and the speaker buttons ended in an error inside the page while the first files were still
  being joined (no waveform yet). Detect speech and Transcribe now say "the files are still being joined", and a speaker button does
  nothing. A run whose files changed while it asked "Transcribe again?" isn't started.
- In Edit Transcript, a recording chosen with Attach audio went on the transcript loaded meanwhile. It is no longer attached.
- Transcripts opened from Batch one after another: a slow one could replace the one opened after it, or its recording went on the
  next one, and a transcript that couldn't be read had the new recording put on the old one. Only the last one asked for opens, with
  its own recording.

**Export and subtitles**
- Japanese, Chinese, Thai and other text written without spaces had nowhere to split, so a whole line ran past Chars/line, and a
  word-timed line was taken for an edited one. It is now split between characters on its real word times, never before closing
  punctuation such as 。, and a Thai vowel stays with its letter (`_pieces`, `_timed_pieces` in `export.py`). Text with spaces is
  written as before.
- Opening such an SRT again (page and CLI) joins a line break between two such characters without a space; elsewhere it is a space.
- A line that ended on a Hindi vowel sign, on Hindi, Arabic, Urdu, Chinese or Japanese punctuation, or on Whisper's ♪ counted as ending on a number, so that edge reached out to
  the silence. These now count as part of a letter or as punctuation.
- A stray quote mark in a CSV took the rows after it into its field (page and CLI). It is read as text; a proper CSV reads as before.
- `export` wrote over the transcript it was reading when `--filename` ended in a space, or the folder in a space or a dot. The name
  and folder are now compared as they are written.

**CLI and server**
- A command that waits (`transcribe --wait` or `--out`, `run-batch --wait`, `run-benchmark --wait`) started a new server when the
  one running its job was stopped, and then failed on a run that server didn't know. It now never starts one: it ends with "the
  WhisperMerger server was stopped before this command had its result" and exit code 1. `run-batch --wait` also exited with 0 when
  every file failed; it now exits with 1 when the batch ends with no file done and at least one failed.
- Shutdown stopped on an error while ending an audio extraction (a part another program held open), and the server stayed up refusing
  everything. The server now exits whatever comes of that, waiting at most 5 s for the extraction.
- Where Windows allows no links, a model download's progress fell to 0% near the end, because a finished file left the folder that
  was counted. It is now counted where it went.

**Known, not fixed:** canceling an extraction, or stopping the server with Ctrl+C, can still hit the error of a file another program
holds open. In a CSV, a stray quote that opens a text and meets a closing quote at the end of a later field still takes the rows
between them: that is how a proper CSV writes a text of several lines.

**Checked:** the new tests fail on the old code. The page faults were checked in Opera, muted, with stand-ins for the
runs, and a real server was shut down under `transcribe --wait` and `run-batch --wait`. Full suite: 1,665 GPU-free tests pass. `app.js?v=125`,
`labeltrack.js?v=36`, `styles.css?v=65`.

**Not checked:** real Japanese, Chinese or Thai speech (the word times in the tests are made up), and `run-benchmark --wait` against
a real server that stops.

## The busy-card warning during a track (2026-12-24)

The busy-card warning was decided only when a model was loaded or first used in a run. Another program that filled the graphics card
later in the same track was never reported: a 14:37 video took 675 s because a 3D program held the card for most of it, and
`gpu_warning` stayed empty.

- While a track uses a model on the card, a thread of its own looks at the card every 5 s (`transcribe._RunCard`, `CARD_LOOK_S`). It warns when the
  rule of a fresh load (`busy_card_warning`) would warn now, with the free memory moved by what other programs took since the fit, as `card_moved`
  does (`_since_fit`, `busy_now`). WhisperMerger's own memory doesn't count. Two looks in a row must agree, so the warning comes 5 to 10 s after
  the card filled, and a short peak gives none. A model beside Whisper that would no longer fit at all counts as squeezed
  when it would fit without the other programs.
- It covers a Whisper model, a model beside Whisper and the word timing after either, in Transcribe & Merge, Batch and Label Track. Not the
  Benchmark. Not Phonon-2.5 either: it runs on the processor, and only the speech detection before it and the word timing after it use the card.
  The rule compares the batch size a model got with the one it would get without other programs, and Phonon has only one.
- The warning stays when the other program closes, until a later track uses a model on the card. That track reads the card again first: it keeps the warning
  without a gap, or clears it. When only saved results or tracks written by Phonon-2.5 follow, the warning stays to the end of the run (a Phonon
  track used to clear it without looking at the card). That also goes for a warning from the model's loading. Before, that one stayed for the
  whole run, because the model keeps the batch it was fitted to.
- Nothing else changes during a track: no unloading, the same batch. A run that still has the warning at its end hands the card back, as before.
- With a model beside Whisper and Auto-detect, Whisper large-v3 only checks the language and no longer reports for itself. Its warning used to show for the
  seconds until the other model loaded, and would now have stayed for the whole track, also when that model has room. When the other model
  is refused at its load for lack of memory ("needs about X GB free") and other programs hold what it lacks, the run gets the warning before it fails.
- The server log gets one line when it appears: the model, how far into the run, and what other programs hold.
- The thread ends with the track's turn on the card, however it ends, so a pause, a cancel or an error leaves none. A card that can't be read gives no
  warning. A look costs 45 to 80 ms (one `nvidia-smi` call) beside the run, which never waits for it. Only a track after a
  warned one waits for one look at its start.
- The page, the CLI and MCP read the same field as before and needed no change.

A program that uses the card's computing power but little of its memory is still not noticed.

**Checked without the card:** 33 new tests (`test_busy_card_mid_track.py`), 29 of which fail on the old code. Full suite: 1,698 GPU-free tests
pass. In Opera, muted, with a stand-in model and card, the warning came up in the middle of a run on Transcribe & Merge and on Batch and stayed to the end
though the other program had gone; `get_progress` over MCP gave the same text.

**Live check, a fresh Phonon-2.5 download:** through a real server into a folder of its own it took 39 s, with its progress shown, and ended as
installed. It then transcribed a 44 s English clip in 14 s with a few misheard words ("Cintra" for "Sintra"). The card was hidden from that server, so
speech detection and word timing ran on the processor too.

**Checked on a 12.88 GB card**, with public speech recordings and a small program of its own that only holds memory, started during a track:
- Whisper small, 60 minutes, `transcribe --wait`: the warning came about 10 s after the program took its memory (other programs then held 8.5 GB).
  `status` showed it during the run; the answer and `get-progress` had it with `gpu_released_at_end: true`. The card was at 12.06 GB at its fullest.
- Whisper tiny with word timing: the warning came about 10 s after, and stayed to the end of the run, 54 s after the program had ended.
- A batch of two files with Canary-Qwen 2.5B: it came about 7 s after, at 3.4 GB held by others, stayed to the end of the first file though the
  program had ended, and cleared when the second began. The models stayed loaded. The same batch without the program gave no warning.
- One log line per warning, and no watching thread left after a run. A look took 44 to 78 ms.
- WhisperMerger's own memory doesn't pass for another program's. With nothing else on the card, the others' figure was 637 MiB before each load. With
  Canary-Qwen 2.5B and Parakeet Ultra at batch 8 and Whisper large-v3 at batch 16, a 25-minute recording with word timing raised it by 12 MiB at most.
- Canceling a Benchmark on a 60-minute recording took 2.6 s during the text and 3.0 s during speech detection. The card was freed, and the next
  run worked. A canceled Benchmark keeps each model's result on every test it finished; the test it was in has none.
- The logs of a Portuguese run with Whisper large-v3 and an English one with Parakeet Ultra, both with word timing, held no speaker name and no
  three words in a row of a transcript. No library message pointed to a fault.

**Not checked:** Label Track with a real model on the card, the page during a real run, and a program that uses the card's computing power but
little of its memory.

## Leaving a speaker out of an export, over the CLI and MCP (2026-12-24)

On the page a speaker can be switched off for an export without changing the transcript. The `export` action couldn't do that: the only way
was `edit_lines remove_speaker`, which deletes the lines for good.

- New in `export`: `leave_out_speakers`, a list of speaker names (`--leave-out-speakers "Host,Guest"` on the command line). It works for a job, a
  batch's project or file and a transcript file, in every format and in `preview`. The transcript and the saved results stay as they are.
- It does what the page does (`exportState` in `app.js`): it takes out the lines of those speakers and sends the rest to the same server
  routes. Lines and subtitles are numbered without them. The other lines keep their flags, also "overlap" with a line that is left out. A
  JSON doesn't name the speaker anywhere (see the next section).
- Names are matched as in `remove_speaker`: exactly, upper and lower case included. A name no line has is refused with the names there are, and
  leaving out every speaker is refused, as on the page. Both come before anything is written.
- The server log shows the names as "(left out)".
- As with every list on the command line, a comma separates two names, and spaces at the ends of a name are trimmed. A speaker with a
  comma in the name, or a space at either end of it, can only be left out over MCP, which takes names as they are. The command line drops an empty
  name, so `--leave-out-speakers ""` leaves nobody out.

**Checked:** 17 new tests (`test_export_leave_out.py`), and the log test extended; they fail on the old code. They run the page's own `exportState`
in Node and compare each written file, byte for byte, and each preview with what the server gives for it.

**Not checked:** the page's Export in a browser beside the command.

## A JSON file names only speakers who have lines in it (2026-12-24)

A speaker left out of an export, or removed for good, was still named in the JSON's list of tracks (`sources`) and recorded languages
(`languages`). So was someone who was recorded but has no line.

- The speaker's track and their entry in `languages` now stay in their lists with an empty name, so the other tracks keep their numbers and the two
  lists still pair up. The rule is `only_speaking` in `speaker_names.py`. Names count exactly as the lines have them. File names stay as they are.
- `export_times` applies it, which every file and preview goes through: the page's Export, `export`, `transcribe --out` and Batch's own files. It
  can't be in `to_json`: a preview writes the file from only its first lines, and speakers who come later would have lost their names there.
- The copy `edit_lines` writes goes the same way, so a speaker who loses their last line isn't named in it any more, and giving them a line again
  later doesn't bring back their track and language. The original file still has them. A `language_warning` in the copy (from a saved
  `get-transcript --full --json`) is dropped, since that sentence has names; it is worked out again when the copy is read.
- The transcript on the page and in the saved results stays complete, and so does what `get_transcript` returns with `full`. Its `tracks` list
  skips an entry without a name.
- When a speaker whose name box was left empty talks, the others get a name of one space, so they aren't taken for that speaker.
- In a transcript from an older version, `languages` can still have names from before a rename. Each entry gets its track's name when there
  is one entry per ticked track; otherwise it keeps its own, and loses it when no line has that name.
- The page needed no change: filler words, the language warning, Rename and Remove speaker work on such a file as on the complete transcript.

**Checked:** 16 tests (`test_json_names.py`), and the page's own code for filler words, the language warning, renames and removals run in Node. Full suite: 1,731
GPU-free tests pass.

## Closing or reloading the page asks first (2026-12-25)

Changes to a transcript that weren't exported were lost without a word when the page was closed or reloaded.

- The browser now asks first when a transcript on Transcribe & Merge, Label Track or Edit Transcript (also one opened from Batch) has changes that
  aren't exported. The check is the one Shutdown uses (`changedTranscripts` in app.js). The wording is the browser's own.
- It doesn't ask about a transcript that is as it arrived, even one never exported.
- A Start or End time reaches the transcript only when its box is left. One still being typed when the page is left is put in first, so it counts too.
- After the page's Shutdown button it doesn't ask: that box has already named the changes.
- Not counted: a track name, a frame rate or a timeline start still being typed in its box, and a changed transcript hidden by a run in progress.

**Checked:** three tests in `test_page_keeps_work.py`, and in Opera, muted, on a server of its own (port 8814): reload, stay, leave, export, closing the
tab and Shutdown. The transcripts on Transcribe & Merge, Label Track and from Batch were made up, without a run. `app.js?v=126`. Full suite: 1,734 GPU-free tests pass.

## The busy-card warning on the page, how busy other programs keep the card, and small cards (2026-12-25)

A measurement; no app code changed. The proposals at the end of each part are not decided. The card was an RTX 3080 Ti (12,288 MiB, driver 621.47,
hardware-accelerated GPU scheduling on), with public speech recordings and a server of its own. **The second card turn was stopped early** (see part 3):
everything marked "calculated" was never run.

### 1. The warning with a real model on the page: works

Whisper small on 60 minutes of speech with word timing, in headless, muted Opera. A separate program took 6.9 to 7.0 GB of graphics memory in the middle of the track.

| | Transcribe & Merge | Label Track (one speaker, 1,066 regions) |
|---|---|---|
| Warning after the memory was taken | 5.7 s | 9.6 s |
| Stayed after the program was told to end | 57 s, to the end of the run | 42 s, to the end of the run |
| "WhisperMerger unloaded its models…" at the end | yes | yes |
| Card at its fullest | 11,369 MiB | 11,488 MiB |

Seen on the way: for about half a second Label Track's line read "Done in 1m 04s · 1m 04s". `jobs.py` writes the message "done in …" first and then unloads
the models (0.6 s here) while the run still reads "running", and the page adds the time to a running run's message. Transcribe & Merge builds its line the
same way, so it can show the same; it wasn't seen there. **Proposal:** set the message together with the final status, inside `end()` in `jobs.py`: a few lines
in one function, for both pages.

### 2. How busy other programs keep the card

Each load ran beside large-v3 (9.5 minutes, word timing, batch 14 or 15) and Parakeet Ultra (28 minutes, no word timing, batch 8). "Whole run" is against the free card (large-v3 19.5 to 20.1 s, Parakeet Ultra 11.1 to 12.4 s, model loading left out). "Text" is the text step
alone. The two shares are the other programs' share of the card over the run by Windows' "GPU Engine" counters and by NVIDIA's per-process figure.

| Other program | large-v3: whole run / text | Parakeet Ultra: whole run | Windows (large-v3 / Parakeet) | NVIDIA (large-v3 / Parakeet) |
|---|---|---|---|---|
| Computing 25% of the time | 1.19× / 1.4× | 1.21× | 49 / 47% | 39 / 34% |
| Computing 50% | 1.62× / 2.1× | 1.19× | 51 / 78% | 52 / 48% |
| Computing 100% | 1.65× / 2.2× | 1.22× | 65 / 79% | 67 / 81% |
| 3D scene, 10 ms a frame | 1.40× / 1.7× | 1.20× | 47 / 50% | 31 / 62% |
| 3D scene, 25 ms a frame | no text after 52 s, stopped | no text after 48 s, stopped | 92 / 97% | 90 / 98% |
| Muted 1080p video | 1.04× / 1.0× | not comparable (first run of a new server) | 9 / 7% | 10 / 10% |

- **Windows' per-process counters** tell our own load apart (our server and its worker are left out by process id). While both programs compete they are right (25 to 26% for
  the 25% load). With the other program alone they read far too high: 78% for 25%, 72 to 99% for 50%.
- **NVIDIA's whole-card figure** was right for the loads alone (25%, 47 to 50%, 96%), but it includes our own load, about 100% while text is written.
- **NVIDIA's per-process figure** credits a whole time slice to one process. With the 50% load alone, two desktop programs that Windows showed at about 1% got up to
  51% in single readings. Not usable for one reading.
- **Cost:** Windows 0.9 ms (0.5 s once, to open the counters), NVIDIA per process 0.2 ms, whole card 0.01 ms.

**Rules, replayed on the recorded readings.** The other programs' share is the lower of Windows' figure (average over 5 s) and the whole-card figure at that moment; two looks in a row, 5 s
apart, must reach the limit. Each run was replayed from 10 starting moments; the table says in how many the rule would have warned.

| Case | Slower | Limit 90% | Limit 80% | Limit 60% |
|---|---|---|---|---|
| Nothing else, 8 runs (highest share in any look: 1%) | 1× | 0 | 0 | 0 |
| Muted video, both models | 1.0× | 0 | 0 | 0 |
| 25%, both models | 1.2× | 0 | 0 | 0 |
| 3D 10 ms, both models | 1.4 / 1.2× | 0 | 0 | 0 |
| 50%, large-v3 | 1.62× | 0 | 0 | 0 |
| 50%, Parakeet Ultra | 1.19× | 0 | 0 | 2 |
| 100%, large-v3 | 1.65× | 0 | 5 | 10 |
| 100%, Parakeet Ultra | 1.22× | 0 | 2 | 10 |
| 3D 25 ms, both models | nearly stopped | 10 | 10 | 10 |
| Free card, second turn, 111 overlapping looks | 1× | 0 | 0 | 0 |

- **No rule warns at 1.5 times and stays quiet below it.** The same load costs large-v3 1.65 times and Parakeet Ultra 1.22 times, because Parakeet Ultra needs the card for a small part of its run, and
  the 50% load (1.62×) and the lighter 3D scene (1.40×) read the same.
- **One rule is good enough for a run that nearly stops:** 90% in two looks in a row. It would have warned 10 to 14 s into both such runs and in none of the others. Between about 65% and 97%
  nothing was measured. A real game wasn't tried.
- **Progress standing still is the weaker sign.** With the heavy 3D scene it stood still for 48 s and more, but in normal runs word timing reports nothing either: 10 s for 9.5 minutes, 57 s for 60 minutes, longer for longer
  recordings. Label Track doesn't report during a speaker. It would need exceptions for word timing, loading and downloads, comes later, and doesn't say why. The 90% rule needs none of that.
- **Proposal:** add the 90% rule to the look a run already takes every 5 s, with its own sentence ("another program keeps the graphics card so busy that this run hardly moves until that program stops") and without unloading the models at the end, since
  such a program lacks computing time, not memory. The looks must start before speech detection: for a model beside Whisper they start only after its load, and the stopped Parakeet Ultra run never got that far.

**Cancel under that load.** Parakeet Ultra didn't end within 10 s of a cancel, and large-v3 ended only after the 3D scene had. Cancel only sets a mark, which the run reads when it next reports progress. Both runs were
still before their first text, and there `_cut_pieces` (speech detection, in the server itself) reports nothing until it is through; nor do a model's load, a group of pieces, or word timing. It is not the worker: that hadn't started.
**Proposal,** in two steps: (a) check for a cancel between the small groups speech detection works in (the library calls a hook after each; WhisperX's wrapper doesn't pass one on, so `vad_pipeline` has to be called directly); (b) let a cancel end the worker at once
(`engines.cancel()` exists, but nothing in the app calls it) and turn its "canceled" error into a canceled run. What is left are a group of Whisper pieces and word timing, which run in the server: ending those at once needs a process of their own.

### 3. Cards of 4, 6 and 8 GB

**Imitated:** a program held so much memory, writing all of it twice a second, that the desktop (counted as 1 GB, whatever it really held) and WhisperMerger together had 8,192 or 6,144 MiB. A
2:45 clip (8 pieces). Times without model loading, each run once. Cells: without / with word timing.

| Model | Free card | Peak, free card (MiB) | 8 GB: batch | 8 GB: slower | 6 GB: batch | 6 GB: slower |
|---|---|---|---|---|---|---|
| Whisper tiny | 1.3 / 4.1 s | 988 / 1,524 | not run | | not run | |
| Whisper small | 1.5 / 4.7 s | 2,318 / 2,086 | not run | | not run | |
| Whisper medium | 2.4 / 6.7 s | 4,002 / 4,002 | 12 / 9 | 0.9 / 1.0× | 7 / 3 | 1.3 / 1.2× |
| large-v3-turbo | 2.0 / 6.2 s | 4,466 / 4,466 | 12 / 9 | 1.0 / 1.0× | 6 / 3 | 1.1 / 1.0× |
| large-v3 | 2.8 / 8.4 s | 6,724 / 6,724 | 7 / 3 | 1.4 / 1.3× | 1 / 1 | 2.9 / 3.8× |
| Parakeet Ultra | 1.3 / 4.2 s | 2,546 / 2,546 | 8 / 8 | 1.1 / 1.0× | not run | |
| Cohere Transcribe | 3.3 / 4.8 s | 3,681 / 4,118 | 8 / 8 | 0.5 / 0.9× | not run | |
| Canary 1B v2 | 1.7 / 4.4 s | 2,683 / 2,917 | 8 / 8 | 0.9 / 1.0× | not run | |

- On 9.5 minutes, large-v3 at "8 GB" took 28.7 s (batch 2), about 1.45 times the free card. Nothing was refused, and only large-v3 with word timing at "6 GB" used more
  system memory than usual (210 against 82 MiB). Cohere's 0.5× comes from a slow first run on the free card.
- **Stopped:** in that run, with the card full (12,042 of 12,288 MiB) and Windows moving memory between the two programs, Windows logged eight graphics driver errors within 12 s (`nvlddmkm` 13, "Graphics FECS Exception"), the first of their kind in the 14 days before.
  The PC already had unexplained hardware errors at the time, so the turn ended there. Whether the full card or the hardware caused them isn't known. The rest of "6 GB" and all of "4 GB" is calculated.

**The table for users (proposal for the README).** Runs well: at most 1.5 times slower than on a 12 GB card. Without / with word timing where they differ. **m** = measured (8 and 6 GB imitated), c = calculated.

| Model | 4 GB | 6 GB | 8 GB | 12 GB |
|---|---|---|---|---|
| Whisper tiny, base, small | fits (c) | runs well (c) | runs well (c) | runs well (**m**, base c) |
| Whisper medium, large-v3-turbo | just too big, slow (c) | runs well (**m**) | runs well (**m**) | runs well (**m**) |
| Whisper large-v3 | doesn't fit (c) | slow, 3 to 4 times (**m**) | runs well (**m**) | runs well (**m**) |
| Parakeet Ultra | fits / refused (c) | runs well (c) | runs well (**m**) | runs well (**m**) |
| Parakeet Unified English, Canary 180M Flash | fits / refused (c) | runs well (c) | runs well (c) | runs well (c) |
| Canary 1B v2 | fits / refused (c) | runs well (c) | runs well (**m**) | runs well (**m**) |
| Qwen3-ASR 0.6B, Granite Speech 4.1 2B | refused (c) | fits / refused (c) | runs well (c) | runs well (c) |
| Cohere Transcribe | refused (c) | refused (c) | runs well (**m**) | runs well (**m**) |
| Qwen3-ASR 1.7B | refused (c) | refused (c) | runs well (c) | runs well (c) |
| Voxtral Mini 3B, Canary-Qwen 2.5B | refused (c) | refused (c) | fits / refused (c) | runs well (c) |
| Voxtral Realtime 4B | refused (c) | refused (c) | refused (c) | runs well (c) |

- **How it was calculated:** the card less 1.07 GB for the desktop and what the server holds at the fit. Beside Whisper that is 0.74 GB, and `engines.fit_batch` decides on the rest from the table in `modelstore.py`. For Whisper it
  is the loaded model, worked back from the fitted batches: about 2.15 GB for medium, 2.3 for turbo, 4.1 for large-v3; tiny and small are the file plus 0.6 GB. On 4 GB about 3.2 GB is left: medium and turbo at batch 1 need about 3.1 and 3.3 GB, with word timing about 4.5. It gives the batches that were
  measured, but for one (large-v3 with word timing on 8 GB: 4 calculated, 3 measured). On 4 GB with word timing, tiny and small get batch 1, so they are slower; how much wasn't measured.
- **Auto-detect with a model beside Whisper** loads Whisper large-v3 for the check, which doesn't fit on 4 GB (c): choose the language there. At "8 GB" it worked (9.2 s against 10.2 s on the free card).
- **What the imitation can't show:** a real small card also computes more slowly; it may refuse memory that a 12 GB card still gives out; its driver may behave differently when full; and the busy-card warning, which came
  up here because of the stand-in, wouldn't on a real small card. The clip fills a batch of 8 at most.

**Should the app say something before a run? Proposal: yes, when a Whisper model is too big for the card itself.** Rule: the card's whole memory is under 7 GB for the models of about 3 GB (large-v3, large-v2, CAMÕES), or under 5 GB for those of about 1.5 GB (medium, large-v3-turbo, the distil-large
models). Only the card's size and the model's file size count, so other programs never trigger it, and a run that is merely 1.3 to 1.45 times slower (large-v3 on 8 GB) doesn't either. It would show beside the model in the Models tab and at the start of a run, and refuse nothing. The 7 GB limit rests on one
measured size, the 5 GB limit on the calculation; CAMÕES compressed needs its own figure.

What it could name instead, by the word errors measured on public recordings (English, average of three sets; German, one set in short pieces / as one recording in the Benchmark):

| Model | English | German, pieces | German, one recording |
|---|---|---|---|
| Whisper large-v3 | 9.6% | 18.9% | 10.0% |
| large-v3-turbo | 12.1% | 25.5% | 12.9% |
| medium | not measured | not measured | 9.2% |
| small | not measured | not measured | 12.8% |
| Parakeet Ultra | 6.3% | 6.4% | not measured |

- **6 GB:** Parakeet Ultra for its 25 languages, else Whisper medium.
- **4 GB:** Whisper small; Parakeet Ultra when word timing isn't needed and the language is chosen.

**Not checked:** real small cards; AMD, Intel and other drivers; hardware-accelerated GPU scheduling off; a real game or 3D program; "4 GB", and "6 GB" for the models beside Whisper.

## A blocked card, a model too big for the card, and Cancel (2026-12-25)

Four things that follow from the measurements above.

**1. A run says when another program nearly stops it.** The look a run takes every 5 s also asks how much of the card's computing time other programs take
(`transcribe.others_busy`). 90% or more in two looks in a row, and the run says "another program keeps the graphics card so busy that this run hardly moves until that program stops".

- **The figure** is the lower of Windows' "GPU Engine" counters (`app/card_load.py`, the average since the look before) and NVIDIA's whole-card figure, asked only when Windows' reaches 90%. The
  measurement didn't write down how it added the engines up. Here it is Task Manager's way: the programs' use of each engine added up, and the busiest engine counts. The engines
  that play, record or copy are left out, and so is every other card: the one that counts is the one CUDA works on (`cuDeviceGetLuid`). Should that not be known, every card the server is listed on counts, and NVIDIA's figure,
  which is always the right card's, still has to agree.
- **The looks start** when a Whisper model loads (also one that only checks the language), and before the speech detection of a model beside Whisper. They end with the track's turn on the card, so they cover word timing. While a
  word-timing model downloads, or Phonon-2.5 writes on the processor, a busy card isn't what holds the run up, and nothing is said. Not in the Benchmark.
- **Beside the memory warning:** both use the field `gpu_warning`, so nothing that reads it had to change. The memory warning stays to a later track, as before. This one is about now: two looks below 90% clear it, and so does the end of the track's turn.
  Once a run has ended, the same field says "another program kept the graphics card so busy that this run hardly moved for part of the time" if it ever had it. With both, the memory warning comes first, then "; also, " (`transcribe.run_warning`).
- Only the memory warning unloads the models at the end.
- The counters open on the watching thread: 0.57 s once here, 2.4 ms a reading. What can't be read gives no warning.

**2. A hint when a Whisper model is too big for the card itself** (`transcribe.card_note`, field `card_note`): the whole card under 7 GB for a model file of 2.5 GB or more (large-v3, large-v2, CAMÕES), under 5 GB for one of 1.2 GB or more (medium, medium.en,
large-v3-turbo, both distil-large models, and **CAMÕES compressed**: 1,564 MB, so no hint on 6 GB).

- It names what fits: on 5 to 7 GB Parakeet Ultra, or Whisper medium for a language it doesn't cover; below 5 GB Whisper small. European Portuguese always runs on the Portugal model, so there it adds "with Language on Auto-detect". With
  "When Auto-detect hears Portuguese" on Portugal that would change nothing: it then says only "European Portuguese always runs on the Portugal model, whatever model is in use."
- With CAMÕES compressed and Portugal punctuation, large-v3 loads as well, so the run gets large-v3's hint, on a card under 7 GB.
- **It never imports PyTorch, and is worked out before the run starts** (`_card_total_gb`, `run_card_note`). As first built (750a61b), the request worked it out after starting the run, and both imported PyTorch at the same time: the first run
  of a new server failed with "cannot import name 'Wav2Vec2ForCTC' from 'transformers'", and its start was answered after 4 to 5 s. The card's size now comes from nvidia-smi alone. With several cards, PyTorch says which one it is, once it
  is loaded; before that there is no hint.
- It shows under the model on Models and under a run's progress while it runs (Transcribe & Merge, Batch, Label Track), in the muted colour. `list-models`, `transcribe` and `run-batch` return it; with `--wait` the last two also print it at the start as `note: …`.
- A run's hint is about the model that writes the text, as far as that is known at the start. With Auto-detect and a model beside Whisper there is none, though large-v3 then loads to check the language.

**3. Cancel works while the card is blocked.**

- Speech detection asks for a cancel before its first group and after each (32 stretches, some 16 s of the recording), for Whisper and for a model beside it. The hook goes in at the library's detector for the length of the call, since WhisperX drops it on the way.
- A cancel ends the worker of a model beside Whisper within a quarter of a second, also while it loads, and the run ends canceled, not failed. The next run starts a new worker.
- Label Track with Whisper stops at the next stretch of text too; it used to finish the speaker. Finished tracks and speakers are kept, and a pause works as before.
- **Not covered:** loading a Whisper model, the language check, one group of Whisper's text, and word timing. They run in the server itself; ending those at once needs a process of their own.

**4. "Done in 1m 04s · 1m 04s"**: the last message is now set together with the last status, after the models are unloaded (`end()` in `jobs.py`). The page had a part in it too: it added the time to the finished line while it fetched the transcript.

**Checked, without the card but for the slip named below:**

- New tests: `test_card_blocked.py`, `test_card_note.py`, `test_cancel_busy_card.py` and one in `test_jobs.py`. 91 in all; those that check behaviour fail on the old code. One starts the first run of a fresh process, with nothing imported beforehand.
  Full suite: 1,825 GPU-free tests pass; after it, one more test and a guard: the watching thread never imports PyTorch
  either (`_loaded_torch`).
- A freshly started real server, card hidden: `transcribe --language en` twice, a Batch and a Label Track run, each on a new server. The request is answered in 0.05 to 0.1 s (the command is back after 0.5 s, 4.6 s before), and the runs get past the imports
  and stop at "no CUDA-capable device". On 750a61b `transcribe` and Batch failed on the import.
- **`CUDA_VISIBLE_DEVICES=""` hides the card from PyTorch only.** CTranslate2, which runs Whisper, still sees it; `-1` hides it from both. An earlier round of this check therefore loaded large-v3 on the card three times, a few seconds each, on a tone; the runs ended done.
- The 90% rule on made-up readings like the measured ones, from 10 starting moments each: a video, the desktop, our own load, and loads of 25, 50 and 100% never warn; the heavy 3D scene always does.
- **The pieces are the same:** three public recordings (English, German, Portuguese, 456 s) on the processor gave the same 19 pieces, sample for sample, as WhisperX's own call.
- In Opera, muted, with stand-ins for the model, the card's size and the readings: the warning during and after a run, both warnings together, the hint on 4, 6, 8 and 12 GB, and a cancel during speech detection (0.3 to 0.8 s on the three pages).
- `app.js?v=127`, `labeltrack.js?v=37`, `styles.css?v=66`.

**Not checked, needs the card:** the warning beside a real program that blocks it, with this way of adding up the engines; that a real run's own load stays out of it; a cancel under a real load; whether opening Models, which now reads the card's size,
takes any graphics memory.

## Not started / deferred

- **Tauri packaging** (PRD §16): wrap FastAPI + browser into a `.exe`. Future.
- **Recording-to-Video skill** (PRD Appendix C): downstream product, its own PRD, out of scope.
