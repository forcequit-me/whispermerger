# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary: a solo content creator who records multi-track sessions in OBS (an MKV with a separate
audio track per microphone, plus desktop audio). They want a speaker-labeled transcript with
word-level timestamps to search, to cut video from, and to hand to an AI assistant for analysis.
They have an NVIDIA graphics card, run the app as a local server opened in the browser, and are
comfortable with audio and video tools (OBS, DaVinci Resolve). They often work with multi-hour
files, where a few seconds of timestamp drift makes a moment unfindable.

Secondary, in three groups:
- People with one ordinary audio or video file (a downloaded video, a voice memo, a podcast
  episode) who want its transcript without choosing any settings for it.
- Video editors who want subtitles as an SRT file to import into their editor, without depending
  on the editor's own subtitle feature.
- People who work with an AI assistant on the same PC (Claude Code, Claude Desktop or another MCP
  client) and want it to run transcriptions and read the results for them.

People who used the older Transcript Merger web tool belong here too: WhisperMerger does the whole
sequence that tool was one step of.

## Product Purpose

WhisperMerger transcribes audio and video files on the user's own NVIDIA graphics card, with
word-level timestamps. It uses Whisper large-v3 (through WhisperX) by default, or another of the
29 speech models on the Models page; one of them, Phonon-2.5, runs on the processor. It has three
main uses:

1. **Multi-track recordings**, the most important use. Each audio track of an OBS recording is
   transcribed on its own under its speaker's name, and the tracks are merged by time into one
   transcript. Conflicts between tracks (backchannel, overlap, mic bleed) are flagged in the
   editor for the user to judge. The result can be edited, exported (to search in any text tool)
   or read by an AI assistant. This replaces a longer sequence: split the tracks in Resolve, export each one,
   transcribe each one, merge the results in Transcript Merger. In WhisperMerger it is three
   actions: choose the file, name the tracks, run.
2. **Any single file**, such as a downloaded video or a voice memo: choose it and run. The
   language is detected from speech at several points in the file, and the track is named
   Speaker 1. The app doesn't tell voices on one track apart by itself: on a mixed track with
   several people, **Label Track** finds the stretches of speech and the user assigns each one to a
   speaker.
3. **Subtitles.** Export an SRT and import it into the video editor. Subtitles are split on word
   times, within limits for characters per line and lines per subtitle. For cutting video from
   the transcript, **Safe cut times** moves each line's start and end into the nearest silence
   (at most 0.2 s), and **Pad (s)** widens every line. Where no silence lies that close, the line
   keeps its own time and the editor marks that edge with a small grey dot.

Success = few manual actions from a recording to an exported transcript; conflicts between tracks
show in the editor instead of silently corrupting the merge; and a multi-hour multi-track file
finishes in minutes (see Evidence).

## Command Line and MCP

Everything the app does except Label Track and listening (playing audio, the waveforms) is also a
command (`whispermerger.bat`) and an MCP tool. Both are built from one list of actions, so the two
always match. For the primary user they are a main part of the workflow: make a recording, then ask an AI assistant to find it, run it through
WhisperMerger and read the transcript. The assistant does the steps in between: choosing the
file, naming the tracks, waiting for the run, exporting, reading the result.

- **Finding the recording is the assistant's job.** WhisperMerger has no search. It takes local
  file paths, or a folder, from which it takes every audio and video file underneath.
- **A run, step by step:** `add_files` lists a file's tracks and length. `transcribe` starts a run
  and returns a job id. `get_progress` follows it. `get_transcript` returns numbered lines with
  speakers and times. `edit_lines` renames or removes speakers and fixes lines. `export` writes
  SRT, TXT, CSV or JSON; it can't leave a speaker out without that speaker's lines being removed
  first, as the speaker toggles on the page can. `run_batch` runs many files, or several projects, in one go.
- **The rest of the app** is reachable the same way: settings, model downloads, the Benchmark, the
  server log (`get_log`), and freeing the graphics card for another program (`release_gpu`).
- **Questions during a run.** A run on Auto-detect can stop before a large word-timing download
  and ask. The progress answer then carries the question and its choices, and `answer` lets the
  run go on.
- **Where it runs.** Both start the WhisperMerger server if it isn't running and leave it running,
  so the speech model stays loaded between runs. The MCP server is a local process (stdio) on the
  same PC, and the WhisperMerger server answers only on that PC (127.0.0.1). Files are read where
  they are; nothing is uploaded.

## Positioning

A one-stop transcription app for many purposes, above all AI workflows and video editing
workflows. Once its models are downloaded, it runs offline on the user's own graphics card and
reads recordings in place: nothing is uploaded or copied, so 100–200 GB OBS files work. Each
microphone track is transcribed on its own and merged by time with word-level timing, and
conflicts between tracks are flagged for the user rather than resolved silently. The same app
takes a single one-track file, a folder of files or a batch of projects. Except for Label Track
and listening to audio, an AI assistant can do through MCP what the page does, and a script through
the command line.

## Evidence

Measured figures. Every figure was measured on an NVIDIA RTX 3080 Ti with 12 GB, with Whisper large-v3 and word timing, unless it says otherwise.

Speed:
- A 1 h 51 min OBS recording of 56 GB with 4 audio tracks (about 7.4 hours of track audio, 11,860
  words): about 10 minutes from file to merged transcript, including loading the model once. It was
  measured on an early version that read the file four times to extract the tracks; the app now
  reads it once. No date is recorded.
- A meeting recording of 1 h 21 min with 3 audio tracks: 5 minutes in Batch, with nothing saved
  from earlier runs (2026-11-29).
- A 3-minute English clip on Auto-detect: 8.4 s with the model already loaded, and 46.9 s as the
  first run after a reboot, about 35 s of which went into loading the speech libraries and the
  model (2026-12-08).

Accuracy:
- European Portuguese: three TEDx talks, 39.7 minutes in all, compared with subtitles written by
  people. Whisper large-v3, with Portuguese chosen, got 6.8% of words wrong, missing or extra;
  CAMÕES, a European Portuguese model also offered in the app, got 9.7%. Words were compared
  ignoring case, punctuation and accents, with numbers written the same way in both texts
  (2026-12-08).
- English: three public sets with known transcripts, about 9.5 minutes each: European Parliament
  speeches (VoxPopuli), read sentences (FLEURS) and a four-person meeting (AMI). Averaged over the
  three, Whisper large-v3 got 9.6% of words wrong, missing or extra, Parakeet Ultra 6.3% and Cohere
  Transcribe 5.7%. A number written as a digit where the transcript has a word counts as an error.
  Text only, without word timing (2026-12-05).

## Operating Context

Often long, focused sessions at a desktop in a dark room, with a multi-hour file in flight, or a
single file that needs a transcript now. The user is mid-workflow (record, transcribe, edit, cut,
or record and hand the transcript to an AI assistant), not browsing. Every screen is a
step in getting raw audio to a clean transcript or subtitle file with as few manual actions as
possible, and some sessions never open the page because an assistant drives the app. Tools around
it: OBS (recording), DaVinci Resolve and other video editors (editing; Resolve's transcript `.txt`
opens in Edit Transcript), an AI assistant through MCP, and the older Transcript Merger web tool.

## Capabilities and Constraints

- Surfaces: **Batch** (queue projects, auto-export), **Transcribe & Merge** (one-off pipeline),
  **Label Track** (single-track manual diarization on a waveform), **Edit Transcript** (tweak any
  WhisperMerger transcript), **Models** (speech and word-timing models, settings, the Benchmark)
  and **Log** (the server log). All but Label Track and listening is also reachable from a command
  line and from MCP (see Command Line and MCP).
- Input: any audio or video file that ffmpeg can read, with any number of audio tracks, chosen in
  a Windows file dialog that the server opens, or given as a path from the command line or MCP. A
  browser can't give the app a file's real location, so recordings can't be dragged into the page;
  transcripts can, on Edit Transcript. A folder (on Batch, or from the command line or MCP) adds
  every file under it with one
  of 23 audio and video extensions (`.mkv`, `.mov`, `.mp4`, `.webm`, `.avi`, `.wav`, `.mp3`,
  `.flac`, `.m4a`, `.ogg`, `.opus` and others). The app doesn't download from links: a video from
  the web has to be saved first.
- Exports SRT, TXT, CSV and JSON. SRT subtitles are split on word times. TXT comes with or without
  timestamps and speaker names. JSON keeps the time of every word and opens again in Edit
  Transcript with them. Edit Transcript also opens SRT, TXT and CSV (without word times), SRT
  from other tools, and DaVinci Resolve's transcript `.txt`.
- Needs: native Windows, an NVIDIA graphics card, Python 3.12 and ffmpeg/ffprobe, installed by
  hand (`Docs/SETUP.md`). The app runs as a server on the same PC and is used in the browser. The
  first transcription downloads about 3.4 GB of models for English. Most other languages add a
  word-timing model of about 1.3 GB the first time they are used.
- Stack: a FastAPI backend driving WhisperX and a pure-Python merge engine; a lean vanilla
  HTML/JS frontend served locally.
- Terminology: *track* (one audio stream, usually one microphone), *speaker*, *project* (Batch),
  *conflict* (backchannel, overlap, bleed), *word timing*.

## Brand Commitments

A **precise DAW tool**: technical, exact, audio-engineer feel. Reads like a focused instrument,
not an app trying to be friendly. Voice is direct, first-person-adjacent, no marketing tone, no
filler. Numbers are first-class (timecodes, durations, percentages, counts) and should read like
instrument readouts. The interface earns trust by being legible and honest about state (what stage,
what percent, how long) rather than by decoration. Three-word feel: **precise, local, unfussy.**

## Anti-references

- **Generic AI/SaaS dashboard** — purple/blue gradients, hero-metric cards, identical
  icon+heading card grids, decorative glassmorphism. The default "AI made this" look.
- **Bloated GUI toolkit** — Gradio / Streamlit / Electron / PyQt aesthetics. The PRD explicitly
  rejects these as "bloated, ugly, or both." The whole point is a lean vanilla HTML/JS frontend.
- **Consumer-cute** — rounded mascots, playful emoji, oversized friendly onboarding. Wrong tone
  for a power-user instrument. (Emoji-as-icons already removed in favor of SVG.)
- **Cluttered enterprise** — gray Bootstrap-era admin panels, boxes inside boxes, no hierarchy.

## Product Principles

1. **Instrument, not app.** Every control maps to a real audio/transcript operation. Numbers read
   like readouts (monospace, aligned). Nothing decorative competes with the waveform or the data.
2. **Honest state.** Long GPU jobs must never look stuck: always show stage, percent, and elapsed.
   Errors surface inline and specific, never swallowed.
3. **Width belongs to the waveform.** This is timeline work. Give horizontal space to waveforms,
   lanes, and the transcript table; don't cap the working area like a marketing page.
4. **Borrow from Transcript Merger, don't reinvent.** Reuse its editor/export patterns and visual
   tidiness wherever they already work; new surface area is a cost.
5. **Surface conflicts, don't auto-resolve.** Overlap/backchannel/bleed are flagged for the user
   to decide. The tool proposes; the user judges.

## Accessibility & Inclusion

- **Target WCAG 2.1 AA**: contrast ratios for text and UI on the dark theme, visible focus states
  on every interactive control.
- **Keyboard-first**: the editor and labeling already lean on shortcuts (Enter, Ctrl+Enter, Escape,
  arrows, number keys for speaker assignment); keep all primary actions reachable without a mouse.
- **Reduced motion**: honor `prefers-reduced-motion` for progress, stage-stepper, and lane
  animations.
- **Colorblind-safe**: speaker color is never the only signal. Lanes and assignments always carry
  a text label and region count alongside the color swatch, so identity survives without hue.
