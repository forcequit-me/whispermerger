# WhisperMerger

Local desktop app that turns raw recordings into accurate, speaker-labeled transcripts with
**word-level** timestamps, via WhisperX on a local GPU. A FastAPI backend drives WhisperX
(large-v3 by default, or another Whisper model + wav2vec2 forced alignment) and a pure-Python merge engine; a vanilla HTML/JS
frontend handles input, labeling, editing, and export. Runs fully offline.

- **Setup:** [`Docs/SETUP.md`](Docs/SETUP.md)
- **Graphics card:** an NVIDIA card; see [Which model for which card](#which-model-for-which-card)
- **Product spec:** [`Docs/whispermerger-prd.md`](Docs/whispermerger-prd.md)
- **Build plan:** [`Docs/whispermerger-build-plan.md`](Docs/whispermerger-build-plan.md)

## Features

- **Word-level timestamps** — WhisperX + wav2vec2 alignment, accurate enough to navigate
  multi-hour footage (segments stay the editing unit; words ride underneath and export).
- **Reads files in place** — a native file picker selects recordings; nothing is uploaded or
  copied, so 100–200 GB OBS files work (ffmpeg pulls only the audio streams it needs).
- **Any file type / any track count** — `.mkv/.mov/.mp4/.wav/.mp3/.flac`, with 1, 2, or N
  audio streams per file, mixable in one project. Tracks default to Speaker 1, 2, … (editable). A track that
  starts later than its file, or has a gap in its recording, keeps its times, except in these files, where its lines come out too early:
  an `.avi`, for any gap or late start; a `.ts`, `.m2ts`, `.mpg`, `.ogg` or `.opus`, for a gap over 10 seconds; and a `.ts`, `.m2ts` or
  `.mpg` that starts late (an `.ogg` from about 10 seconds late), when no track that starts on time is read with it, as on Label Track or
  in a run with only that track ticked.
  A file that doesn't store its length is read to its end when you add it, so a big one takes longer to add.
- **One person on two microphones** — to compare two recordings of the same voice, such as a raw and a
  processed one, give both tracks the same name. Where two or more ticked tracks of one file have the
  same name (spaces around it and upper or lower case don't count), each gets its track number on it in
  the transcript: `Host (track 2)`, `Host (track 3)`. This is the same on Transcribe & Merge, in Batch,
  and through the CLI, MCP and the API; on the page, a note under the file's tracks shows these names
  before the run. The merge treats the tracks as one voice: it doesn't mark backchannels, overlaps or
  bleed between them, *Picks up bleed from* between them does nothing, and each of them is compared with
  the other tracks as usual. **Remove speaker** then takes out the one you don't want. When that leaves
  only one of them, its name becomes plain `Host` again, unless another ticked track of the file has that
  name by then. A typed name that already ends in a track number works the same way: two tracks typed
  `Host (track 2)` become `Host (track 2) (track 2)` and `Host (track 2) (track 3)`, and the one left gets
  `Host (track 2)` back. Where the number stays (the other track had no lines to remove, for example), *Rename
  globally* takes it off. On Transcribe & Merge, changing a track's name box after a run renames that
  track in the transcript and leaves the other tracks of the file alone; if one of them already has the
  new name there, the renamed track gets its track number on it. A name typed while a run is going goes into
  the transcript when the run ends: the new one, or the earlier one that comes back when the run is canceled or fails. If a speaker of another joined file, or
  one given only to single lines, has the new name, the page asks first (see **Renaming a speaker**). The same name in different files joined
  into one transcript is one person and gets no number for that, but a file that has the name on two
  ticked tracks still gets its numbers.
- **Renaming a speaker** — *Rename globally* in any editor renames a speaker on every line. When another
  speaker in the transcript already has the new name (spaces around it and upper or lower case don't
  count), the rename would join the two for good, so the page asks first, with both names and how many
  lines each has. **Join speakers** puts all these lines under the name as the other speaker's lines
  spell it; **Cancel** changes nothing. A track's name box on Transcribe & Merge asks the same after a
  run (for a name typed during a run, when the run ends), and Cancel puts the box back to the name it had. Changing the speaker of a single line never asks,
  and neither does **Remove speaker** when it gives the last of several same-named tracks its plain name back.
- **Merge engine** — interleaves speakers by time and flags conflicts: backchannel
  ("yeah"/"uh-huh"), genuine overlap, and mic bleed. Conflict detection is toggleable.
- **Batch "studio"** — queue multiple projects at once and run them unattended. Set **global
  output defaults** (and override per project): **merge a project's files into one transcript** or
  emit **one transcript per file**, and tick **which formats** to write (SRT/TXT/CSV/JSON). Each
  project exports to its own subfolder — or, with *one transcript per file* + *next to source*,
  each transcript lands **beside its own source file** (nested folders preserved). Add files
  individually **or point at a folder** to pull in every audio/video file underneath (subfolders
  included). When files are joined into one transcript, here or on Transcribe & Merge, one with no ticked
  track is left out: none of its audio is read, and its length still counts, so the files after it keep their
  times. Once done, the project's line in Batch says, for example, "1 file left out (no track chosen)", and the
  length of the recordings under the bar doesn't include it; Transcribe & Merge shows no such note. With no
  track ticked in any file, the project or run fails and says so. With one transcript per file, a file with no
  ticked track fails and the others go on. **Extraction is prefetched** — the next file's audio is pulled while the GPU transcribes
  the current one, so the card never idles between files. A per-project card shows live status +
  progress + elapsed; one-transcript-per-file projects expand to **a row per file** with its own
  status, **live track N/M progress** (for multi-track files), per-file elapsed plus a **read-vs-GPU
  split** — the real ffmpeg read time beside the GPU transcription time, so a cache-hit re-run
  (instant on the GPU) still shows the real read work — and Cancel/Restart. The file list **keeps its scroll position** as it refreshes, so a long queue
  doesn't snap back to the top every second. No babysitting.
- **Language** — transcription **auto-detects per file** by default, from speech taken at several
  spots across the file (not its first 30 s, so music or silence at the start doesn't decide it).
  The progress line and the finished line show what it chose and how sure it was (`English 97%`),
  and the JSON export keeps it per track (`languages`). A **Language** dropdown (in
  Batch, Transcribe & Merge and Label Track) can force a specific language, which skips detection.
  When a track then clearly sounds like another language, the app warns, for example "This sounds
  like English, but Language is set to Portuguese." (with several speakers it names them: "Guest
  sounds like English, …"). Whisper would otherwise write a rough translation into the chosen
  language without saying so. It only warns: the run goes on and its text is the same; to fix it,
  cancel and run again with the right language or Auto-detect. The warning shows under the run's
  progress (Transcribe & Merge, Label Track, a Batch row) and above the finished transcript, and the
  JSON export keeps it per track in `languages`, as `heard` (the language heard) and
  `heard_confidence` (how sure, 0 to 1). Limits: only a multilingual Whisper model that writes the
  track's text listens, so text from a model beside Whisper, an English-only model or CAMÕES gets no
  warning; it needs at least 10 seconds of speech; languages easily taken for each other, such as
  Portuguese, Spanish and Galician, or Danish, Norwegian and Swedish, never warn about each other; a
  recording the model is less sure about can be missed, most often with a small model; and a result
  saved in the cache by an earlier version has no warning.
  **Languages I use** (Models tab, empty by default) is the list of languages your recordings are
  in: a guess among them is accepted, and a guess outside them has to be at least 60% sure,
  otherwise the closest of yours is used. Auto-detect never starts a big download on its own: when
  it lands on a language outside that list whose word-timing model is over 1.5 GB and not on disk
  (most are about 1.3 GB and download without asking; the Norwegian ones are 3.9 GB),
  the run **stops and asks** — download it and continue, continue without word timing for that
  file, or use a different language instead. The answer holds for that run or Batch row only:
  restarting or retrying it asks again, and so does a later run. If you continue without word timing
  again, that run reuses the result saved without word timing, the same one a run with **Word timing**
  unticked uses. A different language you choose there works as if chosen in the **Language** dropdown;
  one chosen there in an earlier version is still reused by Auto-detect until **Clear cache**. The clock stops while it waits, as with
  Pause, and Cancel still works. A language picked in a dropdown, or one in your list, downloads its model as
  a visible step without asking. Swedish uses KBLab's wav2vec2
  model. A language with no alignment model still transcribes, keeping Whisper's line timings
  without word-level timing (SRT splits inside a long line are then estimated).
  Word timing can also be **turned off for a run**, with the **Word timing** tick box (Transcribe &
  Merge, and Batch: for the whole batch, or per project under "Override output settings") or from
  the command line and MCP (`--no-word-timing`, see below): about half the time per file and no
  word-timing model needed, for the same words with longer lines and no word-level times.
  Word timing has no percentage of its own: once a track is transcribed, its progress line says
  `word timing` (in place of the share transcribed on Transcribe & Merge and on a project joined
  into one transcript; in Batch, "Track 1 of 2 · Speaker 1 · word timing"; Label Track is
  unchanged). `get-progress` and `get-batch` add ` · word timing` to `message` (for example
  `track 1/2 · Speaker 1 · word timing`); a run with `--no-word-timing` never says it.
  **Portuguese** comes in two, *Portugal* (`pt-PT`) and *Brazil* (`pt-BR`), and results are
  labeled with the variant. Whisper can't tell the two apart by ear, so the Models tab sets what
  Auto-detect treats detected Portuguese as. *Brazil* runs on the chosen speech model. *Portugal*
  runs on the **Portugal model**, set in the Models tab, whatever speech model is in use:
  - **Whisper large-v3**, the default. On three European Portuguese talks it made fewer word errors
    than CAMÕES (6.8% against 9.7%, with numbers written the same way) and it writes its own capitals
    and punctuation. It writes some words the Brazilian way ("caminhonete" for "camioneta"), and on 3
    of 39 short parliament clips it wrote only a few words for a longer stretch of speech (on a
    55-minute casual recording it left out no stretch). If large-v3 isn't downloaded, the first
    Portugal run downloads it (about 3 GB).
  - **CAMÕES**, INESC-ID's large-v3 fine-tune on 425 h of European Portuguese. It writes Portugal's
    spelling and words where large-v3 writes Brazil's, but in lowercase with almost no punctuation
    (the model itself does this, not our copy of it). **Portugal: add punctuation from large-v3**,
    off by default, also transcribes with large-v3 and copies its capitals and punctuation onto
    CAMÕES's matching words; where the two disagree, CAMÕES's word stays, bare. It needs both models
    on disk; a run downloads whichever is missing.
    Portugal runs are up to 2× slower, less on long recordings. In a run of several tracks or files
    (Transcribe & Merge, or one Batch project), large-v3 transcribes them first and CAMÕES after, in
    groups, so each model loads once per group instead of once per track. A group ends with the file
    that brings it to 2 hours of track audio (duration × tracks), so it can be longer, and a file that
    long is a group of its own. Its extracted audio waits in the working folder meanwhile: at least
    about 230 MB for 2 hours, and gigabytes for a very long multi-track file. large-v3's text is kept
    in memory only, for that run: Pause keeps it, Cancel or a crash throws it away. A Batch with several
    projects loads both models once per project; Label Track still loads both for every track.
    During large-v3's part, the progress line says "Punctuation (large-v3) · track 3/39", and a Batch
    file's line says "track 1/1 · punctuation (large-v3)" while its bar fills the first half.

  Updating moves every installation to large-v3, including those that used CAMÕES before: choose
  CAMÕES again as the Portugal model to keep it. With large-v3 as the Portugal model, the
  punctuation box is greyed out with "only with CAMÕES" beside it and does nothing; it keeps its
  setting for when CAMÕES is chosen. The measurements are in
  `Docs/STATUS.md` (2026-12-08). To compare on your own audio, from `backend/`:
  `..\.venv\Scripts\python.exe compare_pt.py recording.wav [reference.txt]` prints CAMÕES alone,
  large-v3 alone and the merge, with punctuation counts and word errors counting and ignoring
  accents.
- **12 more speech models** — Parakeet, Canary, Cohere Transcribe, Voxtral, Qwen3-ASR, Granite
  Speech and Phonon-2.5 (which runs on the processor) beside Whisper, downloaded and put in use from
  the Models page. WhisperX's voice detection and word timing stay. See
  [Speech models beside Whisper](#speech-models-beside-whisper).
- **Cancel & restart, per item** — cancel the **whole batch**, a **single project** (the queue
  continues to the next), or a **single file** inside a one-transcript-per-file project (the other
  files keep going). Single Transcribe/Label jobs are cancelable too. How soon a cancel takes
  effect depends on the step under way:
  - **At once:** a file's audio extraction, also one running ahead of time for the next file (the
    part already extracted is deleted); speech detection, which looks for a cancel after every 16
    seconds or so of the recording; and a model beside Whisper, while it loads or writes, whose
    worker process is ended (the next run starts a new one).
  - **When the step ends:** loading a Whisper model, Auto-detect's language check, the stretch of
    speech Whisper is writing (a few seconds on a free card; Label Track also stops there, no longer
    at the end of the speaker), and word timing.

  Every step takes longer while another program keeps the card busy (see **Another program holding
  the card** under Quickstart). Nothing of the canceled item
  is written, and its finished tracks stay cached.
  **Restart** any finished project or file: while the batch is still running it re-queues to run when
  the GPU frees up; once the batch is done it starts immediately. Caching makes unchanged files
  instant.
- **Pause & resume** — pause the **whole batch**, a **single Transcribe & Merge job** or a
  **Benchmark** (Pause beside Cancel on its tab) mid-run. The
  track currently transcribing finishes (its transcription and word timing; a Benchmark: the model being timed), then the model is
  **unloaded from the GPU** (VRAM returns to ~0, so the card is free for other work, and other runs
  take their turn, while you're paused) and the queue halts. A run still waiting for the GPU pauses
  at once; Cancel doesn't wait for the track. **Resume** reloads
  the model and continues exactly where it left off. **The clocks freeze while paused** — elapsed,
  per-file "done in Xs", and the read-vs-GPU split all exclude paused time, so the timings stay
  honest no matter how long you step away. The status line spells out which stage you're in
  ("Pausing… (finishing the current track)", for a Benchmark "Pausing… (finishing the current
  model)" → "Paused · GPU released"). The trade for freeing the card is
  a one-time model reload (a few seconds up to ~30 s) on resume.
- **Single-track labeling (v2)** — for one mixed track with multiple speakers (interview,
  podcast, collab): silero-VAD auto-detects speech on a WaveSurfer waveform (each region padded by
  100 ms so the quiet start and tail of a word stay inside it; regions closer than that meet in the
  middle of the gap, never overlap), you assign regions
  to speakers (click / shift-click a run / ctrl-click; number keys; bulk-assign; duplicate a
  region onto another speaker for talk-over), then transcribe per speaker. Add several files to
  sequence them into one combined waveform. Single-track and split-lane (one row per speaker)
  views. **Horizontal zoom** (out = whole track in view) + **vertical/amplitude zoom** (for quiet
  audio) + optional **region padding** (widen detected speech a touch so words aren't clipped;
  applies straight away until you start labeling). Speech is detected when a recording loads;
  **Detect again** starts over (it asks first once regions are labeled). When regions or labels changed while
  a detection ran, the page asks before it puts the detected regions in their place. On a multi-track file,
  **All tracks** shows the other tracks under the waveform, zoomed and scrolled with it, to see
  who's talking when. Overlapping speech is supported and flagged. A speaker's line is split where
  their regions have unlabelled time between them, except, with **Keep a sentence together across a
  pause shorter than 1 s** (beside Language, on by default and remembered), a gap under 1 s with no
  other region in it (another speaker's, or one left unassigned): the sentence stays one line.
- **Editor** — inline edit speaker/text/timing (text cells **wrap and auto-grow** so long lines
  stay fully visible instead of running off the edge), global speaker rename, **per-speaker
  show/hide toggle** (hides a speaker's lines from the table _and_ from every export, non-
  destructively — toggle them back anytime) alongside the destructive **remove a speaker and all
  their lines**, add/remove lines (a row's **+** adds a line after it, starting where it ends and
  2 seconds long, or shorter to end where the next line starts; *+ Add line* adds one after the
  last line; where the next line starts less than 0.25 seconds later, **When there's no room** either
  refuses, the default, or makes room by moving that line's end and the next line's start apart,
  half each, to open 1 second, neither left under 1 second), keyboard shortcuts, conflict highlighting (review tags in an
  auto-hiding **Notes** column — present only when a line is flagged), a **Show** switch above the
  table (*All lines*, *Flagged lines* — overlap, possible bleed, backchannel — or *Can't cut in
  silence*, each with its count; a view only: edits, added and deleted lines work as usual, lines
  you touch or add stay in view, and Export always writes every line), per-line audio
  preview with a **▶/⏸ toggle** (play a line, click again to pause/resume — one clip at a time)
  or drag a jump bar; instant input-seek clips, works on huge files.
  **Spacebar** toggles play/pause on whatever you last played (unless you're typing in a field; on
  a button or a folding heading, Space keeps its normal meaning).
  A line's Start and End take hours:minutes:seconds, minutes:seconds or plain seconds (`1:05:30`,
  `5:30.5`, `65,5`), with a point or a comma before the decimals. Anything else is refused in red
  under the row, and the box gets its old time back.
- **Waveform + scrubbing in every editor** — drawn from server-computed peaks (`/api/peaks`),
  so the browser never downloads full audio (scales to 100+ GB files). It is drawn like an audio
  editor's: one column per screen pixel, only for the stretch in view, and as detailed as the zoom
  needs (down to about 5 ms a value, kept by the server after the first look, so zooming and
  scrolling stay instant). Click to play from any point; **horizontal zoom** goes from the whole
  file in view to 200 px a second (a 0.2 s gap is 40 px wide), each step multiplying the zoom and
  keeping the moment in the middle of the view in place; **vertical/amplitude zoom** reads quiet
  audio. In *Edit Transcript*, *Attach audio* to a loaded transcript to enable the waveform + ▶ for
  verification.
- **Edit Transcript loads any of our formats** — drop/choose/paste a WhisperMerger **JSON, SRT,
  TXT, or CSV** (format auto-detected); JSON round-trips word-level timing, the others import as
  plain segments. In a CSV, a quote mark that doesn't close is read as text, so the rows after it
  still load. Standard SRT from other tools loads too (the parser is generic). An SRT exported
  with **Name only on speaker change** gets every line's speaker back: when its first subtitle has a
  name, a subtitle without one belongs to the speaker of the subtitle before it. A TXT without
  timestamps (or any plain text, one line per row) loads too: each line starts at 0 and is marked
  *no timing* in the Notes column until you type its Start and End.
- **DaVinci Resolve transcripts open too** — its plain-text `.txt` export, told apart by
  content. Its times end in frames (`HH:MM:SS:FF`), so such a file gets a **Frame rate** setting
  (23.976, 24, 25, 29.97, 30, 50, 59.94, 60 or any custom number above 0; default 30) and a
  **Timeline starts at** box: the timecode the times count from, guessed as the start of the hour
  the first line is in (`01:00:00:00` for a timeline that starts at one hour) and changeable to any
  timecode not later than the first line. Changing either re-reads every time from its frames. A
  line without a speaker (a sound label such as `(Phone Ringing)`) gets the speaker *CC*. Exports
  are in WhisperMerger's own formats.
- **Export** — SRT / TXT / CSV / JSON, all carrying start+end timing (untick **Timestamps in TXT**
  for TXT without them; with *Show speakers* off too, it's the text alone). **Folder** says where the
  files go: the server writes them straight into it, one file per ticked format, and the page then
  says *Saved to <folder> as <name>.srt and .json* with an **Open folder** button. It starts as the
  recording's folder on Transcribe & Merge and Label Track (that of the transcript's first file, with several), as the
  batch's output folder for a transcript opened from Batch, and as the attached recording's folder
  in Edit Transcript; otherwise as the folder last exported into (remembered with the page's settings,
  after a reload or restart too), or empty. A folder typed, chosen or cleared for a transcript stays
  for it; a browser download leaves the remembered folder as it was; a remembered folder deleted since
  is still shown, and Export says it doesn't exist.
  **Choose folder…** picks one (as in Batch), or type a full path. The folder must already exist
  and take new files, else Export says why in red and writes nothing; a file of the same name
  already there is kept and the new one gets `_2`, `_3` (as a Batch project does). With Folder empty, the browser downloads the files instead (one
  format as a plain file, several as one zip) into its own download folder, which the page can't
  see, and says so. Either way the files are the same, byte for byte.
  The **Export** pop-up shows before writing. It lists the formats, where the files go, the subtitle
  limits, line times, padding, edited-line timing, speaker names, hidden speakers and filler words,
  and each of them can be changed there. They are the page's own settings, so a change in the pop-up
  is the same change made on the page: hidden speakers are the editor's *Include* choice, and filler
  words are the app's **Remove filler words** setting. It also counts the lines that will be written
  and the lines edited, added or retimed. Beside the settings, a **preview** shows a few lines of each
  ticked format, one tab per format. The server writes the whole file with the current settings and
  cuts the preview out of it, so the preview matches the file. It shows six transcript lines in a
  row. With two or more speakers, they start on the line before a speaker change: the first such six
  in which the speaker changes twice, or once if no six has two changes. With a single speaker, they
  start at the top. Above the sample it says where the lines are from, such as *From 1:10 (lines 8-13)*, with the lines numbered as the
  file writes them; on the SRT tab it gives the subtitle numbers, such as *From 1:10 (subtitles 14-22)*,
  since a long line splits into several subtitles. The SRT sample runs from the first subtitle of those six lines to the last,
  with any subtitle of another line that comes between them. A JSON sample stops after 60 lines of text. The preview updates a moment after a
  setting changes. *Don't show again* skips the pop-up, and Export then writes at once;
  **Show the Export pop-up again**, beside the Export button of every editor, brings it back. **Back** closes the
  pop-up without exporting but keeps any setting changed in it, and the filler-word box changes
  **Remove filler words** for every editor and for Batch. The count of lines
  edited, added or retimed covers changed text, a
  typed Start or End, added lines and lines *Make room* moved, each line once; after a transcript is
  saved and opened again, only changed text still marked *edited* is counted. The pop-up warns when
  lines marked *no timing* are about to be written into a format that carries times, and then shows
  even after *Don't show again*. SRT splits lines on real
  word timestamps (toggleable subtitle limits; a limit of 0 counts as 1). Text written without
  spaces (Japanese, Chinese, Thai and others) is split between characters, never before closing
  punctuation such as 。; Thai can be split inside a word. Opening such an SRT again joins those line breaks
  without a space; one beside a Latin letter or a digit becomes a space. With the limits off, each line
  is one subtitle, and a blank line inside its text is left out, since it would end the subtitle there.
  **Pad (s)** extends each segment's start/end by N
  seconds (render-time only — source stays clean) so cut points aren't abrupt in a video editor.
  Export refuses a padding below 0.
  **Safe cut times** writes each line's *safe cut* start and end in place of its own, in every format:
  the start moved back and the end moved forward to the nearest silence in that speaker's own track
  (at most 0.2 s, never past the middle of the gap to the same speaker's neighbouring line, never into
  another speaker's line, where lines marked as possible bleed and tracks with the same name don't count), so a cut made from the transcript lands in silence, not inside a sound.
  Off (the default) writes the tight word-timing times, which subtitles want; a line that starts or
  ends on a number ("$4,000", "10%") is the exception, since word timing can't place digits: that
  edge reaches out to the silence around the number (at most 1.5 s, never past the same speaker's
  neighbouring line), in every format and with either choice. Pad and the minimum
  duration come on top of it; SRT splits inside a line stay on word timing. A line whose start or
  end you changed (or that *Make room* moved) is written at its new times in SRT too: the word at
  that edge reaches out to it or is cut back to it, and the other words keep their real times (a
  word left wholly outside the new times is drawn in at that edge, sharing the time of the nearest
  word that still fits; only a line moved off all its words fits them evenly). Every transcribed line
  carries both pairs (`start`/`end` and `safe_start`/`safe_end` in the JSON); where no silence lies
  within reach (sentences run together, people talking at once) the safe cut time is the line's own.
  A line whose start, end or speaker you change, an added line, and older or imported transcripts
  have no safe cut times and export at their own times (the Export pop-up says how many). The editor shows
  a line's safe cut times in the hover text of its Start and End. Where even the safe cut time still
  sits inside sound (no silence within 0.2 s, or a neighbouring line in the way), the line carries the
  flag `unsafe_cut_start` or `unsafe_cut_end` (in the JSON and CSV, `get-transcript` and MCP), and
  the editor puts a small grey dot in the corner of that Start or End box, with a hover text that
  says a cut there lands inside sound. A line changed by hand loses these flags with its safe cut times.
  With *Show speakers* on, the `Name: ` label counts toward *Chars/line* on each subtitle's first
  line. Known limit: a label (or a single word, in text written with spaces) longer than
  *Chars/line* still runs past it, since every subtitle line holds at least one word. Export and Batch warn before writing when a
  name takes more than half a line (Batch asks for a second click, *Run anyway*); shorten it with
  *Rename globally* or the track's speaker name, as subtitlers do. **Name only on speaker change**
  puts the name on the first subtitle after a speaker change instead of every subtitle. The comparison
  is with the subtitle before it in the file, so a speaker who goes on after someone else's subtitle is named again.
  Where the name doesn't fit in *Chars/line* on a line's first subtitle, the line is split again with room for it there;
  where it doesn't fit on a later one, the line is split as it is with a name on every subtitle.
  **Edited lines** sets how SRT times a line whose text you changed: *keep word timing* (unchanged
  words keep their exact times, changed ones are estimated from their neighbours; a heavy rewrite
  falls back to even spacing), *spread evenly*, or *one subtitle per line* (exact start/end, may
  exceed Max lines). Backchannels keep their parentheses in SRT.
  Speakers toggled off in the editor are dropped from whichever format you export. A JSON names
  only speakers who have a line in it, so one you toggled off or removed with **Remove speaker** isn't
  named there, however the file is written (the page's Export, Batch, `transcribe --out`, `export`,
  the copy `edit-lines` writes). The track of anyone without a line there, also one who never had a
  line, stays in its file's list (`sources`) without a name, so the other tracks keep their numbers;
  its entry in `languages` stays too, without the name. File names stay as they are, also one with a
  person's name in it (`Guest.wav`). The transcript keeps every name, and so
  does what `get-transcript` returns, also a file saved from `get-transcript --full --json`. Every format
  writes the lines in start order (ties by end), whatever their order in the editor. SRT puts every
  subtitle in the order of its own start time: when someone talks during another speaker's long line,
  their subtitle comes between that line's subtitles. On equal starts the line that comes first goes first.
  Subtitles that overlap in time still do. A line with no timing follows the last subtitle of the line before it. Files are named
  **`<name> Transcript (M-D-YYYY h-mm AMPM)`** so they're self-describing (batch auto-exports use it;
  the interactive Export filename is pre-filled with it and editable). A file name typed for a
  transcript stays for it, and a box left empty goes back to this name.
- **Caching** — WhisperX output is cached by file hash + model + alignment + language, so re-runs
  skip transcription (changing the language re-runs instead of returning a stale result). A **Clear
  cache** button in the header wipes it on demand, so you can force a cold-GPU run for benchmarking.
- **Progress that means something** — every processing tab shows a progress bar with the current
  stage (Transcribe & Merge has an Extract → Transcribe → Merge stepper; Batch shows an overall bar
  plus a card per project, whose own bar is left out when there is only one; Label shows job progress) and total elapsed wall time. Progress is
  **weighted by audio length × track count**, not a naive file/track count — so a long recording
  moves the bar more than a short clip and it no longer lurches. The batch's overall line spells out
  what the % means — **done / total track audio**, each track counted — beside the recordings' own
  length, each counted once (e.g. `2h 44m 10s / 7h 24m 05s of track audio · recordings 2h 28m 02s`),
  so the bar has a concrete denominator. Between the server's updates, every bar (Transcribe &
  Merge, Batch's overall bar and each row, Label Track, Benchmark) keeps moving, and its percentage
  with it. Within a step that sends updates often (a track's transcription), it moves at the rate it
  measured from the last few. Where a step sends no updates of its own (word timing, the merge, a
  Label Track speaker, a Benchmark model), the bar creeps toward the end of the step: it starts at
  the speed of the step before and slows as it gets closer. In a run's first step (the audio
  extraction and the model loading) there is no step before, so it creeps slowly. A bar never passes
  the end of the step it is in, and never moves back while the run is going. When a run is canceled
  or fails, its bar shows the server's figure, which can be a little behind where it had moved to; a
  canceled or failed Batch row drops to the work it finished, as before. The percentage reads 99%
  until the run is done, even when the bar has filled. A bar holds while the run is paused or
  waiting for your answer; during "Pausing…" (the current track finishing) it still moves. With the
  system's reduced-motion setting on, a bar shows only the server's figures. Polling is hang-proofed: if the server goes briefly unresponsive (e.g.
  loading ~3 GB of models on the first run) the UI keeps waiting and recovers instead of freezing.
- **Storage-clean** — extracted audio is deleted right after use, and the page's previews are
  deleted when the app next starts; only the small transcription cache persists. The working files
  go in one **Working folder** (see Using it), not the system temp folder; the transcription cache
  stays in `backend/tmp/cache`, and model files stay where they download to. Nothing piles up.
- **One-click start/stop** — `Startup.bat` starts the server in the background (no window stays
  open; its output goes to `backend\tmp\server.log`) and opens the UI once it answers; `Shutdown.bat`
  (or the **Shutdown** button at the top-right of the header) stops it. The button asks first, and names what would
  be stopped or lost: runs, downloads in progress, and the tabs whose transcript has changes you haven't exported.
- **DAW-style UI** — dark "workbench" theme, full-width waveforms, monospace timecodes, inline-SVG
  icons (no emoji), big drop/choose entry zones per tab, and a keyboard-accessible (WCAG AA focus
  rings, reduced-motion, colourblind-safe lanes) layout. Design system captured in
  [`PRODUCT.md`](PRODUCT.md) + [`DESIGN.md`](DESIGN.md).

## Requirements

Native Windows + an NVIDIA GPU (see [Which model for which card](#which-model-for-which-card)),
Python 3.12, and ffmpeg/ffprobe on PATH. See [`Docs/SETUP.md`](Docs/SETUP.md) for the exact venv +
pinned dependencies (torch 2.6.0+cu124, whisperx 3.4.2, and the torch-2.6 compatibility pins).

## Which model for which card

WhisperMerger needs an NVIDIA graphics card: Whisper, speech detection and word timing run on it
through CUDA. It was built and tested on an RTX 3080 Ti with 12 GB of graphics memory; no other card
was tested. The table shows how each speech model does on a card with less memory. *Runs well* means
at most 1.5 times as long as on the 12 GB card.

**Bold** cells were measured; *italic* cells are calculated and were never run.

| Model | 4 GB | 6 GB | 8 GB | 12 GB |
|---|---|---|---|---|
| Whisper tiny, base, small | *fits* | *runs well* | *runs well* | **runs well** (base: *calculated*) |
| Whisper medium, large-v3-turbo | *slow: just too big* | **runs well** | **runs well** | **runs well** |
| Whisper large-v3 | *doesn't fit* | **slow: 3 to 4 times as long** | **runs well** | **runs well** |
| Parakeet Ultra | *only without word timing* | *runs well* | **runs well** | **runs well** |
| Parakeet Unified English 0.6B, Canary 180M Flash | *only without word timing* | *runs well* | *runs well* | *runs well* |
| Canary 1B v2 | *only without word timing* | *runs well* | **runs well** | **runs well** |
| Qwen3-ASR 0.6B, Granite Speech 4.1 2B | *refused* | *only without word timing* | *runs well* | *runs well* |
| Cohere Transcribe | *refused* | *refused* | **runs well** | **runs well** |
| Qwen3-ASR 1.7B | *refused* | *refused* | *runs well* | *runs well* |
| Voxtral Mini 3B, Canary-Qwen 2.5B | *refused* | *refused* | *only without word timing* | *runs well* |
| Voxtral Realtime 4B | *refused* | *refused* | *refused* | *runs well* |

- **Measured and calculated:** 8 and 6 GB were imitated on the 12 GB card, with another program
  holding the rest of its memory. The test was stopped before every model had run, so the 4 GB column
  and the other cells in italics are calculated from the memory each model needs. A real small card
  also computes more slowly than the 12 GB one, so it can be slower than the table says, also where
  the table says *runs well*. The measured cells come from one run each of a 2:45 clip, which fills a
  batch of 8 at most.
- **Refused:** the app says how much graphics memory the model needs and doesn't start ("needs about
  X GB free on the graphics card, Y GB is free"). *Only without word timing*: with **Word timing**
  ticked, the model is refused, since word timing needs about 1.3 GB of its own.
  Label Track always times words, so there these models are refused.
- **Doesn't fit** and **just too big** are about Whisper models, which are never refused: they start
  anyway and are slow or stop with an out-of-memory error. With word timing, medium and
  large-v3-turbo need about 4.5 GB at one piece at a time, where a 4 GB card has about 3.2 left; without
  it they only just fit, or just don't. With word timing on 4 GB, the small Whisper models work one
  piece at a time, so they are slower too; how much wasn't measured.
- **Models not in the table:** large-v2 and CAMÕES are about as big as large-v3, and CAMÕES
  compressed, medium.en and the two distil-large models about as big as medium. tiny.en, base.en, small.en and
  distil-small.en are as big as their multilingual twins, and distil-medium.en (0.8 GB) lies between
  small and medium. None of them were measured.

**On a small card**, by the word errors measured in English (average of three public sets; lower is
better): Whisper large-v3 9.6%, Parakeet Ultra 6.3%. Whisper medium and small weren't measured on
these sets.

- **6 GB:** Parakeet Ultra for its 25 languages, else Whisper medium.
- **4 GB:** Whisper small. Parakeet Ultra works when you don't need word timing and choose the
  language: with a model beside Whisper, Auto-detect loads Whisper large-v3 to check the language,
  and large-v3 doesn't fit on 4 GB.
- **Little graphics memory to spare:** Phonon-2.5 writes the text on the processor, so its model
  takes no graphics memory. The speech detection before it and the word timing after it still run
  on the card.

**The app's hint.** When a Whisper model is too big for the card itself, the app says so and names
one that fits: under the model on the **Models** page, and under a run's progress while the run goes
on (Transcribe & Merge, Batch, Label Track), in the muted colour. On a 6 GB card, for example:
"Whisper large-v3 is too big for this 6 GB graphics card and runs slowly on it: in a test with 6 GB,
large-v3 took 3 to 4 times as long. Parakeet Ultra fits, or Whisper medium for a language it doesn't
cover." Below 5 GB it says the model "is likely to run slowly" and names Whisper small. It goes by the
card's whole memory and the model's file size alone, so other programs on the card never bring it
up:

- under 7 GB for large-v3, large-v2 and CAMÕES;
- under 5 GB for medium, medium.en, large-v3-turbo, the two distil-large models and CAMÕES
  compressed.

The hint refuses nothing: the run goes on. A run's hint is about the model that writes its text, as
far as that is known when the run starts. With Auto-detect that is the model in use, so with a model
beside Whisper there is no hint, although large-v3 still loads to check the language. For European Portuguese, which always
runs on the Portugal model, the hint adds "with Language on Auto-detect", or, when Auto-detect treats
Portuguese as Portugal's too, says only that it always runs on that model. With CAMÕES compressed and
Portugal punctuation, the hint is large-v3's, which loads as well. On a PC with several NVIDIA cards there is
no hint until the server has loaded its libraries. The CLI and MCP give the hint
as `card_note` (see the CLI section).

## Quickstart

```powershell
# one-time: create venv + install (see Docs/SETUP.md for details)
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install torch==2.6.0 torchaudio==2.6.0 --index-url https://download.pytorch.org/whl/cu124
pip install -r backend/requirements.txt -c backend/constraints.txt

# run the app (or just double-click Startup.bat, which starts it in the background + opens the browser)
cd backend
python -m uvicorn app.main:app --port 8756
```

Then open **http://localhost:8756** (Startup.bat opens it for you, once the server answers; if it is
already running, it just opens the page). Started from `Startup.bat`, the server has no window: its
output goes to `backend\tmp\server.log`, and a start that fails (the port taken by another program,
for example) says why in a message box. Stop with `Shutdown.bat` or
the **Shutdown** button at the top-right of the header. First transcription downloads the models
(~3 GB) and loads them into VRAM (~30–60 s) before running — the progress bar keeps waiting through
this one-time load rather than looking frozen.

**Performance (real-world):** a 56 GB / 1h51m OBS recording with **4 audio tracks** transcribed
end-to-end (extract → transcribe+align → merge) in **~10 minutes** on an RTX 3080 Ti — ~7.4 h of
track-audio, ~11,860 words. Comfortably beats the 12–20 min / 5 h target. In a batch the next file's
audio is **prefetched** while the GPU works, so it doesn't idle between files; GPU throughput is
tunable via **`WHISPERMERGER_BATCH_SIZE`** (default 16, which `Startup.bat` also ships — on a 12 GB
card, 24 spilled ~1–2 GB into shared system memory, which runs at PCIe speed and *slowed* the run;
keep 16 unless Task Manager shows 0 "Shared GPU memory" in use). It's a maximum: once a model
loads, WhisperMerger lowers it to what fits the free GPU memory, so another app holding VRAM (a
local LLM, a game) costs some speed instead of a spill into system memory that runs several times
slower. The server log says when it does. The fitting keeps room for the word-timing model (about
1.3 GB) only when the run has word timing on (the Benchmark always keeps it). A Whisper model loaded
for a run without word timing is loaded again, with that room, before a track with word timing on
uses it, when the room would change its batch. Whisper models are never refused for lack of graphics
memory: they drop to a smaller batch, down to 1, and load even when that doesn't fit, so a card that
is too full shows as a slow run or an out-of-memory error. The models beside Whisper are refused instead, with "needs about X GB
free" (see **Graphics memory** under Speech models beside Whisper).

Batch size isn't part of the cache key. The text is nearly the same at every batch size, but not
always: on a 9-minute test piece, batch 1 left out 2 of 1,593 words and split one sentence in two,
while two runs at batch 15 matched exactly. A track transcribed at a small batch, because another
program held the card, comes back as that text from the cache until **Clear cache**.

**Another program holding the card.** A run warns when another program slows it down a lot, in
one of two ways: it holds the card's memory, or it takes nearly all of the card's computing time.
The warning shows under the progress of **Transcribe & Merge**, **Batch** and **Label Track**, in
the warning colour, and in `get-progress`, `get-batch`, `transcribe --wait`, `run-batch --wait` and
`status` (see the CLI section). With both, the memory warning comes first, then "; also, " and the
computing warning. Neither changes how the run works: the batch size stays as it is.

| | Memory warning | Computing warning |
|---|---|---|
| Comes when | other programs hold so much of the card's memory that the run gets half its batch size or less, or would get that if its model were loaded now | other programs take 90% or more of the card's computing time |
| Says | "another program is using so much of the graphics card that this run and that program can both be much slower while that program is working (other programs hold 7.7 of 12.9 GB)" | "another program keeps the graphics card so busy that this run hardly moves until that program stops" |
| Appears | when a track's model is fitted (not when you press Start), or 5 to 10 seconds after another program filled the card | about 10 seconds after the other program began |
| Goes | not before the track ends, even when the other program closes: the next track that uses a model on the card reads the card again and keeps or clears the warning; with only saved results or tracks written by Phonon-2.5 after it, it stays to the end of the run | about 10 seconds after the other program stops, and when the track is done with the card |
| Once the run has ended | stays, and WhisperMerger hands the card back (below) | if it came up at all: "another program kept the graphics card so busy that this run hardly moved for part of the time" |
| Watches | the Whisper models, the models beside Whisper and the word timing after either; not a Whisper model that only checks the language, and not a track written by Phonon-2.5 | from the moment a Whisper model starts loading (also one that only checks the language), or from the speech detection before a model beside Whisper, to the end of word timing; not while a model downloads, or while Phonon-2.5 writes its text on the processor |

Both are read every 5 seconds while a track uses the card, and two looks in a row must agree, so
something that lasts only a moment gives no warning. A figure that can't be read gives none either.

*Memory:* other programs' memory is the card's used memory less WhisperMerger's own, and the first
1 GB of it counts as the desktop's and never warns. A model beside Whisper that is refused when it
loads, with "needs about X GB free", because other programs hold the memory it lacks, gives the
warning before the run fails. A track from the cache loads nothing, so a run that comes all from the
cache neither warns nor frees the card. Measured with LM Studio holding a model on a 12 GB card, the
run dropped to batch 1 and both programs were several times slower while it ran. With the model
loaded but idle, two short English clips ran no slower than on a free card.

*Computing time:* the other programs' share comes from the counters Task Manager shows for the card
WhisperMerger runs on, without WhisperMerger itself and without the parts of the card that play
or record video, or only copy data. NVIDIA's own figure for the whole card is the second opinion, and the lower of
the two counts. Two looks below 90% clear the warning. Beside a 3D scene that took 25 ms of the card
for each frame, a run wrote no text in 48 seconds. A program that makes a run 1.2 to 1.65 times
slower gives no warning: the same load cost Whisper large-v3 1.65 times and Parakeet Ultra 1.22
times, and no limit was found that warns at 1.5 times slower and stays quiet below that.

Only the memory warning hands the card back. When a run that still has it ends (done, canceled or
failed), WhisperMerger unloads its models as `release-gpu` does, so the other program gets the card
back: with LM Studio's default context, LM Studio otherwise stayed at about a third of its speed
until the card was freed. The page then adds "WhisperMerger unloaded its models when the run ended,
to give the card back." The next run loads the models again by itself. A batch hands the card back
once at its end, never between its files. It doesn't happen when another run is in progress, after a
Benchmark (which doesn't warn, and unloads its models anyway), or when the run ends without the
memory warning, where the models stay loaded for the next run as before. A program that only
computes lacks time on the card, not memory, so the computing warning unloads nothing.

A model that stays loaded between runs checks the card again the first time each run uses it (a batch
is one run, and so is each retry of it). It takes the free memory its batch was fitted to, adjusts it
by what other programs have taken or let go of since (WhisperMerger's own memory doesn't count), and
fits the batch again on the result. A Whisper model loads again when its batch would come out two or
more smaller, or when the memory warning would appear or clear. A batch one smaller keeps the
model, because the fit already counts more memory per batch item than a run takes. A model beside
Whisper loads again when its batch would come out smaller at all, because its next size down is half.
A batch that would only come out larger keeps the model, unless the memory warning would clear: then the
model loads again at the larger batch that now fits. A model beside Whisper that no longer fits at all
stops the run with "needs about X GB free", as a fresh load would. When the card or
WhisperMerger's own memory on it can't be read, the model stays loaded, and that look
neither gives the memory warning nor clears it.

**Where the time actually goes:** prefetch only hides extraction when reading the source is *faster*
than transcribing it. Pulling audio out of an 80–100 GB video means ffmpeg streams ~the whole file,
so if your source files live on a slow medium — an external HDD, a network share / NAS — reading them
can **dominate** and the GPU idles waiting for the next file (a batch can be **read-bound**, not
GPU-bound; on a fast local SSD it's usually the GPU). The Batch UI shows the split so you don't have
to guess: each file row reads `read 5m 48s · gpu 2m 34s`, and the overall stats tally it live
(`1h 12m reading/extracting · 38m on GPU so far`) — the bigger number is the bottleneck. The same
split also goes to the server log as a record (`[timing] <file>: read + extracted in … (pre-GPU) · transcribed … on GPU`).

## Using it

A reload opens the tab you were on (only the tab: recordings, transcripts and runs aren't kept).

To begin with something new, press **Start over** at the top of Batch, Transcribe & Merge or Label Track. It
empties that tab back to its start screen: files, names, regions, progress and transcript. Files on disk stay, as do
the settings, such as the language and Batch's output folder; a Batch project's own settings go with it. Removing the last file, or Batch's last project, does the same. It
asks first when it would remove work you haven't saved: on Transcribe & Merge and Label Track, a transcript you haven't
exported (or have changed since); on Label Track, speaker labels you haven't transcribed; on Batch, projects with files that
you haven't run, have changed since, or whose batch had failed or canceled files. Exporting with some speakers switched off
still counts as exporting the whole transcript. It doesn't ask about files you only added or named on Transcribe & Merge.
During a run it is refused, and so is removing the last file or project: cancel the run or let it finish first
(on Batch the button is folded away meanwhile). In Edit Transcript the button is **Load another…**, and
it asks first when the transcript has changes you haven't exported.

Two other buttons ask first when they would replace a transcript that has changes you haven't exported: the run button on Transcribe &
Merge and Label Track, and **Open in editor** on a Batch row. Once a new run has started, the
transcript of the run before is hidden. When that run is canceled or fails, the old transcript comes back with its changes, under a
line that says it is from an earlier run.

Closing or reloading the page also asks first, with the browser's own question, when a transcript on any tab has changes you haven't exported (not one hidden by a run in progress).

- **Batch** (default tab) — *New project* → name it → *Add files / folder* (native picker — pick
  files, or a whole folder scanned recursively for audio/video; the files in it that can't be read are named and
  left out, and videos with no sound are left out without being named) → order
  with ↑/↓ → optionally name speakers → repeat for more projects → choose a single output
  folder or "next to source files" → set the **output defaults** (merge vs one-transcript-per-file,
  and which formats; override per project as needed) → **Run batch**. Each project writes to
  `<output>/<project>/` — either `<project>.{formats}` (merge) or one `<recording>.{formats}` per
  file. When a transcript of the same name was already written there in the same minute, or by another file of the
  same project and run, the new one gets `_2`, `_3` and so on. A project name that a Windows folder
  can't have is changed for its folder, and so is a transcript's file name: a device name such as
  `AUX` gets `_` after it, dots and spaces at the end are cut, and a name that is too long is
  shortened. A single output folder is tried when the batch starts: one that can't be made or written
  in is refused before anything is transcribed. A project whose own folder can't be made fails when its
  turn comes, before any of its files is transcribed; the other projects still run. A failed project is skipped, not fatal. **Open folder** on a project that wrote transcripts
  shows that folder in the file explorer.
- **Transcribe & Merge** — one-off: pick files, label tracks, run, edit, export. The five conflict
  thresholds (backchannel max words, overlap minimum, bleed window, similarity and loudness ratio)
  sit in a closed **Merge settings** section under *Detect conflicts*, as Batch keeps them in its
  *Merge & subtitle settings*; they are remembered and used whether it is open or closed. For
  *Backchannel max words*, text written without spaces (Japanese, Chinese, Thai and others) counts one
  word per character. Both
  places, and each tab's Export panel, remember only values you changed, so the rest follow the
  app's defaults (for bleed: window 2 s, similarity 0.7, loudness ratio 1.5, in the CLI and MCP
  too). With the app open in two browser tabs, neither undoes the settings changed in the other (any
  remembered setting, not only these): each shows the other's changes after a reload, and when both change
  the same setting, the last change counts.
  On a file with two or more tracks, each track row ends in a folded **Picks up bleed from**
  (*none* by default): tick the other tracks, by the names you gave them, whose voices this track's
  microphone also hears (a person near it, or speakers playing the desktop or call audio); several
  can be ticked. Where such a pair is flagged as a possible bleed, the source track's line is then
  marked *preferred* whatever the loudness, instead of the louder one (a mic with its gain set high
  can make the bleed copy the louder line). Flag only: both lines stay. Two tracks that tick each
  other, or nothing ticked, are left to the *Bleed loudness ratio* as before. Batch has the same
  control on each file's track rows, since files in a batch can have different track layouts. The
  transcript's JSON records it on the track, as `"bleed_from": [0]` (the other track's
  `track_index`), and leaves it out when nothing was ticked.
- **Label Track** — single-track files: add one (or several to sequence), auto-detected speech
  appears on a waveform, label regions per speaker, then transcribe into one transcript.
- **Edit Transcript** — load a WhisperMerger transcript in any export format (`.json` / `.srt` /
  `.txt` / `.csv`, or paste it) to tweak and re-export (e.g. a batch result). A TXT without
  timestamps loads as lines with no timing, which you can type back in. A DaVinci Resolve `.txt`
  transcript opens too, with a frame rate and a timeline start setting.
- **Filler words** — **Remove filler words** (Models tab, under the speech models; off by default)
  leaves sounds such as "um" and "uh" out of the editors and every export, Batch files included.
  Each language has its own list, which you can change. The defaults hold only sounds that are never words: English um, umm,
  uh, uhh, uhm, er, erm, hm, hmm; Spanish em, ehm; Portuguese ãh, ahn, hum; French euh, heu, euhm,
  hum; German äh, ähm, öh, öhm, hmm. A word on a list is removed wherever it appears as a whole
  word, in any case, even where it is real content; a word in capitals (ER) stays. The text around
  it is tidied: "Um, we went" becomes "We went", "we, uh, went" becomes "we went". In exports the
  removed words leave the word timings too, and a line that started or ended with one starts or ends
  at its first or last remaining word. With **Safe cut times**, that side's cut moves to the middle
  of the gap between the remaining word and the removed one, at most 0.2 s from the word. Lines
  without word timings (an SRT, TXT or CSV opened in Edit Transcript, or a run with word timing off)
  and lines whose Start or End was changed by hand keep their times. A line that held only filler
  words is left out. The editor shows such a line empty and keeps its Start and End as they are.
  The saved transcript keeps every word: turning the setting off, or taking a word off its list,
  brings them back. Files already exported or written by a batch, JSON included, don't contain the
  removed words, so turning the setting off doesn't bring them back there. A line edited with the
  setting on keeps its hidden filler words where they were. Each line uses the list of the language
  its own track was transcribed in (Auto-detect's choice for that track; with files joined, its
  speaker's track in the file the line falls in), so changing a line's speaker moves it to that
  speaker's list. A speaker renamed everywhere (**Rename globally**, a track's name on Transcribe &
  Merge, or `edit-lines` with a rename) keeps its list, also in a Label Track result, which records
  no files. Where that can't be told (a speaker name no track has, including a name a track had
  before a rename; two tracks with one name in one file in different languages; or a transcript file
  from elsewhere), only words on the lists of
  all its languages are removed, or of all of **Languages I use** when it records none; with
  neither, nothing is removed. An open page picks up a change made from the command line or MCP
  when its window is next focused.
- **Working folder** (Models tab, under the speech models) — where the app keeps its working files:
  the audio it extracts for a run (one mono 16 kHz WAV per track, so a multi-track recording needs
  about the sum of its tracks), Label Track's and the Benchmark's clips, a download's log, and the
  page's previews and joined files (in `wm_uploads_o<process>-<start>_files`, one folder for each
  running app). The default is `.app-tmp` in the app's folder
  (ignored by git). To use another folder, for example on a drive with more space, type its full path
  and click **Save** (or press Enter); **Back to the default**, or saving an empty box, returns to
  `.app-tmp`. Use a folder of its own: a crash leaves large `wm_*` folders in it until the next start.
  A path can start with `~` for your user folder (`~\work`); `~` followed by a name (`~name\work`) is
  refused. A folder named `~` further along the path is an ordinary folder.
  The app makes the folder if it isn't there and refuses a relative path, one it can't write in, and
  any folder named `.test-tmp` or inside one, because every test run empties that folder. The folder
  can't change while a run (Transcribe, Label Track, Batch, Benchmark, queued or paused included) or
  a model download is in progress; the refusal names what is running. A new folder is used at once
  for new runs and new previews. Nothing moves from the folder used before: the files already in it
  stay until the next start, which deletes the app's left-over `wm_*` folders there and
  leaves the folder itself and everything else in it alone. When the saved folder can't be used at
  all (a drive that isn't there now), the app uses `.app-tmp` instead and keeps the setting; a line
  in red under the box, and `working_folder_problem` in `models`, say so and why; when its drive isn't
  there, they say to plug the drive in or choose another folder. Saving a folder on a drive that isn't
  there is refused with the same advice. A drive unplugged while the app runs is noticed at the next
  file the app writes or the next `models`, and the default takes over for new runs and the page's
  files alike. Once the drive is back, the saved folder is used again within 30 seconds, with no
  restart. When the default is needed and the app can't make it or write in it, the app still starts
  and the same two places say why. Runs, the page's previews and waveforms, Label Track and model
  downloads then fail with that reason, and work again, with no restart, once the folder can be used.
  **Back to the default**, or saving an empty box, is refused, with the reason, while the default
  can't be used; the setting stays as it was.
  A folder that stops taking new folders or files after it was checked ends a run that needs a new folder in it ("can't make
  a new folder in …") or a download ("can't make a new file in …") at once, with the reason, and the next one looks at the
  folder again. When only the page's `wm_uploads_…` folder can't be made, or takes no new files, only previews, waveforms and Label Track fail,
  with a reason of their own ("can't make …" or "can't write in …").

  Cleanup: each run's folder is deleted when the run ends, also when it is canceled or fails, and
  the page's previews at the first start after their app has ended. A starting app also deletes run folders left by
  an app that stopped without cleaning up (a crash, or a closed window), in the working folder, in
  working folders used before and in the system temp folder, where versions before this setting kept
  them. A run folder whose app has ended is deleted at the next start, whatever its age; one from an
  older version, which names no owner, only after nothing in it has changed for 72 hours. The same
  goes for an older version's plain `wm_uploads`. The first
  start after updating also deletes the old `backend/tmp/uploads`. The app deletes only its own
  items: folders whose names start with `wm_pipe_`, `wm_perfile_`, `wm_diar_`, `wm_bench_` or
  `wm_uploads_`, and `wm_uploads`; nothing else in the folder is touched.
- **Models** — every speech and word-timing model, whether it's on disk, its size, Download /
  Remove, on tabs of their own: **Speech models** (one line each, grouped Multilingual / English only /
  One language, then the models run by other engines: Other engines · several languages / Other engines ·
  English only, each with how many languages it covers, their names on hover, and its maker, licence
  and changes on a second line) and **Word-timing models** (a compact grid by language, with its code). A third tab,
  **Benchmark**, is described below. Downloads show progress, can be canceled, and resume where they stopped (also after a
  dropped connection). A Whisper download that stopped before its last file doesn't count as downloaded. Each of the two tabs says how many of its models are downloaded ("7 of 40
  downloaded"), on the line of its Download all. **Download all** per section (with total size and free disk space first) and
  **Cancel all**; two download at a time, the rest wait as *queued*, with overall progress and time
  left (the speed and time left are averages over the last 20 seconds, so they hold steady on a slow line). Each shows whether it's connecting, downloading or retrying (and why); errors no retry can fix
  (a missing file, a server or proxy that refuses, a server whose certificate can't be checked, a gated model on Hugging Face, a full disk, a folder the app can't write in,
  Hugging Face switched off with `HF_HUB_OFFLINE`)
  fail at once with the reason. A dropped connection or a busy server is retried, also at the first request, which asks for the
  model's size and files: the download waits 2 s, then 2 s longer each time up to 10 s, and gives up after 4 attempts in a
  row that bring nothing new. With no network when it starts, it gives up after about 12 s. A download that
  writes nothing to disk for 90 s is restarted in the same way. Files are written 1 MB at a time, so a line slower than about 12 KB/s
  can't finish a model, and a break loses at most the last 1 MB. Hugging Face sends a download on to its storage, at an
  address that expires: when the storage refuses it, the download asks for a new address, and fails if that is refused too. In a download's error and retrying text, a web
  address stops at its `?`, with "…" for the rest, so the page, the command line and MCP don't show the
  access key the address may hold. A run that needs a missing model
  downloads it as a visible step, ahead of the queue; Pause and Cancel work during it. Language dropdowns note which languages still need a download.
  **Languages I use** (under the speech models) tells Auto-detect which languages to expect, and
  which ones may download a big word-timing model without asking first (see Language above).
  **Use** picks the speech model every run uses (large-v3 by default; also large-v2, turbo,
  medium, small, base, tiny, and English-only distil-large-v3.5 / distil-large-v3 / medium.en /
  distil-medium.en / small.en / distil-small.en / base.en / tiny.en, or one of the models run by
  other engines), saved across restarts.
  CAMÕES (full or compressed) isn't chosen app-wide. It writes Portuguese (Portugal) when it is the
  **Portugal model**, whatever model is in use; its row then says "used for Portuguese (Portugal)", and
  "not in use: see Portugal model" otherwise. With both downloaded, the full one is used. A model run by another engine changes how a run works: see
  [Speech models beside Whisper](#speech-models-beside-whisper) below. **Benchmark**, on its own tab, times each downloaded model on this machine, Whisper
  models and the models beside Whisper (load and
  transcription speed) and scores its **Word errors**: the words it got wrong, left out or added, as
  a share of the words said (word error rate; lower is better). Whisper models run first, then the
  models beside Whisper in the Models page's order; when your own recording has no language set, the
  Whisper model that detects it goes first. **Load** is the time to read the model's weights onto
  the GPU (into the processor's memory for Phonon-2.5) and set up its voice detection. A model the server hasn't loaded since it started is first set up
  untimed, so the first Benchmark after a start takes longer in all, but its Load figures compare
  with every later run. Runs in the History from before 2026-12-03 may show longer Load figures,
  because those included the set-up. A model beside Whisper runs in a worker process of its own:
  the worker's start (about half a second) is left out, so its Load is the model loaded into the
  running worker plus its voice detection set up. Before it is timed, it transcribes the first 30 s
  of its first test once, untimed, because the graphics engine those models use prepares its
  programs on a model's first call; Phonon-2.5, on the processor, gets the same untimed call. Its **Transcribe** time includes the voice detection, as a
  Whisper model's does. **GPU memory** is the graphics memory the model used: the
  most the graphics memory of the process that runs the model (the server for a Whisper model, the
  worker for a model beside Whisper) rose above its level just before the model loaded, while the model loaded and ran all its tests (one figure per model, the
  same on each of its rows). It comes from Windows' "GPU Process Memory" counter for that process, so
  other programs' graphics memory never counts. It is read 50 times a second, and a rise shorter than
  20 ms can be missed. Runs kept before this change on 2026-12-05 read the whole card's used memory
  instead, which counted other programs once the card was nearly full (large-v3 read 9,388 MB
  instead of about 4,500 with another program holding 4 GB), so their figures are not directly
  comparable with later runs. It covers the speech model and its
  voice detection only (a full transcription also loads word timing and speaker models), and a model
  reads lower when the app lowers its batch size because graphics memory is short. Runs in the History
  from before 2026-12-05 show a dash there. `get-benchmark` gives it per test and model as `gpu_mb`,
  in MB (1,000,000 bytes) beside `load_s`; it is null for those older runs, and when the memory
  can't be read (no CUDA card for a Whisper model, or Windows' counter can't be read). Phonon-2.5 runs on the
  processor: its GPU memory cell says "processor" (its tooltip: "This model runs on the processor
  and uses no graphics memory."), and `get-benchmark` gives `device: "processor"`
  and `gpu_mb` null (`device` is `"gpu"` for every other model). The built-in English test is the
  recording in `backend/app/benchmark_recording/` when one is there, else a sentence read by a
  Windows voice; European Portuguese runs too when CAMÕES is downloaded and a pt-PT voice is
  installed. **Also test on your own recording** adds a recording of yours and the exact text of
  what is said in it: every downloaded model that suits its language is timed and scored on it too, as a second group in
  the table. English-only models are left out for a recording in another language, a model beside
  Whisper runs only on a test in a language it lists (Granite Speech never on Portuguese), CAMÕES
  runs only for a European Portuguese one, and Auto-detect listens once per run, with a Whisper
  model that is neither English-only nor made for one language (CAMÕES). When that model doesn't
  fit on the graphics card, the next such model listens instead; when none fits, your recording is
  left out, with a note above the table. Without such a model, the recording counts as English. The recording, its track, language and text are remembered across
  restarts until **Remove**. Capitals and punctuation never count as errors. In English, numbers
  as words or digits, short forms ("won't", "will not"), titles, accents, "um", "uh" and "hmm" and
  text in brackets don't count either, but British and American spellings do. Every run that timed
  a model goes in the **History** (`backend/tmp/benchmark_history/`, which Clear cache leaves
  alone), where it can be shown again or removed. Each run there names the model with the fewest
  word errors; when several have that rate, it says how many and names the fastest of them ("17
  models at 0.0% · fastest: Whisper tiny.en"). A model the graphics card has no room for (a model
  beside Whisper refused with "needs about X GB free on the graphics card", or a Whisper model out
  of memory) isn't timed: the run says so in a note above the table, `get-benchmark` lists it under
  `skipped` with the message, and the run goes on with the next model. Any other error stops the
  run. A canceled (or failed) Benchmark still shows,
  and keeps, each model's result on every test it finished before it stopped. **Pause**, beside Cancel, stops a Benchmark once the model being timed is done
  ("Pausing…" until then) and frees the GPU; **Resume** goes on with the next model. A pause or
  resume from the command line shows on the tab too, and the tab picks up a Benchmark that is
  already running when the page opens. The column the table is sorted by is remembered.
  While a Benchmark runs, its tab shows the percentage done, so it can be followed from the other
  tabs. Starting one clears the table on the page, whether of an earlier run or opened from the History, where both stay.
  Switching tabs doesn't stop a Benchmark or a download. While a Benchmark waits, runs or is paused,
  **Remove** is refused for every speech model, since the Benchmark tests each downloaded one. The Models page reopens on the tab that was open.
- **Log** — the server's log, for working out why a run failed, stalled or was slow, and for a bug
  report. Each entry has its time, its level (debug, info, warning or error), the part of the server
  that wrote it and, when it belongs to a run, the run's id. The log holds errors with their full
  traceback, each run's steps and timings (audio extraction, each track's transcription and word
  timing, the merge, model loads and reloads, busy-card warnings, a speech model ended for spilling
  into system memory, saved results reused), model downloads that failed, with the reason the Models page shows, the files in an added folder that couldn't be read, the
  commands that came in from the command line and MCP (the command, its arguments and its result),
  warnings and errors of the libraries the app runs, and crashes outside Python.
  It never holds transcript text (no words, lines or speaker text from a transcript) or speaker
  names: a command's `--text`, `--names`, `--rename-from`, `--rename-to`, `--remove-speaker`,
  `--speaker` and `--leave-out-speakers` show as "(left out)", and so do the names inside `--projects`. A refusal that would name a speaker
  leaves the name out too. File paths are in it. The tab says this above the entries. An error
  goes in without the values its message quotes (file paths stay), so an error about a damaged
  transcript says which line and what is wrong, never its words.
  The tab shows the newest 500 entries and adds new ones as they are written, keeping the newest
  3,000; **Pause** stops that while you read. **Level** shows that level and above (Info and up at first), **Search** finds text
  in an entry's message, traceback, source, run id or details (such as a command's arguments and
  file paths), and **Run** shows one run's entries. Clicking a run's id in the log does
  the same, and so do **Log of this run** under a Transcribe & Merge run and **Log of this batch**
  beside a batch's buttons. **Show older entries** goes back 500 at a time and pauses the view; the
  page holds up to 5,000 entries. **Copy** and **Download shown** take the entries shown, as text;
  **Download all** saves every log file as one text file.
  The log is written to files in `backend\tmp\logs` (one JSON object per line), so it can still be
  read after a crash or a restart. Each server start begins a new file, and a file that reaches 10 MB
  makes way for a new one. The app keeps the last 7 days, or 50 MB in all, whichever is less: when
  the server starts, and each time a new file starts, it deletes the files older than 7 days, then
  the oldest until the rest hold 50 MB or less.
  Messages of libraries other than the web server (source `http`) have the source `library`. Warnings and
  errors that a library gives to Python's logging go in as warnings and errors; Python warnings (nearly all about old or coming versions) go in as
  info. A message goes in without the values it quotes and what follows the `?` of a web address, cut at 1,000
  characters, and only from libraries whose messages never hold a transcript's words, such as PyTorch,
  pyannote, transformers and huggingface_hub. From any other,
  WhisperX and faster-whisper among them, the log has only who wrote it, the file and line, and an
  error's type and traceback. The same place in a library's code gets 5 entries after a server start,
  then only its 10th, 100th, 1000th and so on.
  A crash outside Python (a native library ending the process) has the source `crash`. The server
  leaves what each thread was running (files, line numbers and function names) in `crash-<process id>.txt`
  beside the log files (empty while nothing is wrong, and removed at a normal shutdown). The next server
  start makes one error entry of it and deletes the file. That entry has the time of this start, gives the
  time of the crash in its message and belongs to no run, so **Run** and `--job` leave it out. A crash that
  ends the process without giving it time to write leaves no entry, and neither does ending the server from
  outside (Task Manager, a power cut), unless a library's native error came before it.
  The speech engines beside Whisper run in a process of their own: when one crashes, the run fails with
  "the speech engine stopped unexpectedly", and that is in the log. Model downloads have their own process
  too; their messages don't reach the log, except the reason a download failed, often the last line it wrote. That is
  in an entry of its own (source `download`) and, when a run fails because of it, in the run's error too.
  What a library prints in the server's process instead of logging, and what native code writes there
  itself, goes only to the server's console, which `backend\tmp\server.log` keeps. That file never gets a transcript's
  words either. When WhisperX can't time a line, its message there has the reason without the line's text.
  A library message or Python warning that could hold transcript text is printed with only who wrote it and
  where. The other libraries' messages are printed without the values they quote, and so are errors (one about a
  file or a connection keeps them), both as in the log.
  Each request has a line with its method, address and status. In `server.log` and in the log, a web address
  stops at its `?`, with "…" for the rest, so neither has what you type in the Log tab's **Search** or the
  access key of a model download. This doesn't cover what a library prints itself: PyTorch can print
  the address of a model it downloads. A server started by hand prints the same in its window. `server.log` is not part of the 7-day / 50 MB rule: each start from
  `Startup.bat`, the command line or MCP adds to it, and one that finds it over 10 MB first renames it
  `server.old.log`, replacing the one before. Both files can still hold transcript lines written before
  2026-12-15, and searches and download addresses written before 2026-12-16, when each was fixed; to remove
  them, delete the two files while the server is stopped. Log files written before 2026-12-16 can also hold
  download addresses; they go by the 7-day / 50 MB rule.

## Speech models beside Whisper

Besides the Whisper models, the Models page offers 12 speech models from other makers, run by other
engines. Each can be downloaded, removed and put in use like a Whisper model: on the page (**Models**,
**Speech models** tab, the groups "Other engines · several languages" and "Other engines · English
only"), from the CLI (`download-model speech:<key>`, `use-model speech:<key>`, `remove-model
speech:<key>`; `use-model whisper:large-v3` goes back) or through MCP (`download_model`, `use_model`,
`remove_model`). `list-models` (MCP `list_models`) gives each one's `engine`, `languages`,
`english_only`, `needs_language` and `credit`. For every model, word timing included
(`--kind word-timing` or `--kind all`; MCP: `kind`), it also gives
`download` (the progress of a download queued or running, else null) and `download_error` (why the
model's last download failed, else null). `download_error` goes when a new download of the model
starts, when the model is installed or removed, and when the server restarts. The model in use is saved across restarts. All 12
together take about 23.5 GB; **Download all** on the Speech models tab covers them with the Whisper
models ("N of 29 downloaded") and gives the total size and the free disk space first. Each download
is one file at a pinned revision, the one the app was tested with. Phonon-2.5 comes through its own
package, which checks the file against its own pinned checksum and unpacks it; it needs the install
step in [`Docs/SETUP.md`](Docs/SETUP.md).

On the page, each row shows accuracy · speed and, outside the English-only group, how many languages
(their names on hover), and a second, smaller line with the credit (maker · licence · change; the licence links to its text, see
[Model credits](#model-credits)). Phonon-2.5's row adds "runs on the processor".

| Model | Key | Download | Accuracy · speed | Languages |
|---|---|---:|---|---|
| Parakeet Ultra | `parakeet-ultra` | 740 MB | very good · very fast | 25 European |
| Cohere Transcribe | `cohere-transcribe` | 2,411 MB | best · fast | 14: Arabic, Chinese, Dutch, English, French, German, Greek, Italian, Japanese, Korean, Polish, Portuguese, Spanish, Vietnamese |
| Canary 1B v2 | `canary-1b-v2` | 1,144 MB | very good · very fast | 25 European |
| Canary 180M Flash | `canary-180m-flash` | 218 MB | good (see below) · fastest | 4: English, French, German, Spanish |
| Voxtral Mini 3B | `voxtral-mini-3b` | 5,000 MB | good · medium | 8: Dutch, English, French, German, Hindi, Italian, Portuguese, Spanish |
| Voxtral Realtime 4B | `voxtral-realtime-4b` | 4,732 MB | good · slow | 13: Arabic, Chinese, Dutch, English, French, German, Hindi, Italian, Japanese, Korean, Portuguese, Russian, Spanish |
| Qwen3-ASR 1.7B | `qwen3-asr-1.7b` | 2,185 MB | very good · very fast | 29 (Qwen3 list) |
| Qwen3-ASR 0.6B | `qwen3-asr-0.6b` | 850 MB | good · very fast | 29 (Qwen3 list) |
| Granite Speech 4.1 2B | `granite-4.1-2b` | 2,560 MB | very good · fast | 5: English, French, German, Japanese, Spanish (not Portuguese) |
| Phonon-2.5 | `phonon-2.5` | 156 MB | very good · medium, on the processor | 25 European |
| Canary-Qwen 2.5B | `canary-qwen-2.5b` | 2,798 MB | very good · fast | English only |
| Parakeet Unified English 0.6B | `parakeet-unified-en-0.6b` | 731 MB | very good · fastest | English only |

- **25 European:** Bulgarian, Croatian, Czech, Danish, Dutch, English, Estonian, Finnish, French,
  German, Greek, Hungarian, Italian, Latvian, Lithuanian, Maltese, Polish, Portuguese, Romanian,
  Russian, Slovak, Slovenian, Spanish, Swedish, Ukrainian.
- **Qwen3 list:** Arabic, Cantonese, Chinese, Czech, Danish, Dutch, English, Finnish, French, German,
  Greek, Hindi, Hungarian, Indonesian, Italian, Japanese, Korean, Macedonian, Malay, Persian, Polish,
  Portuguese, Romanian, Russian, Spanish, Swedish, Thai, Turkish, Vietnamese.
- Granite Speech's list leaves out Portuguese: it made too many errors on Portuguese in testing.
- Canary 180M Flash is offered for English, German, Spanish and French only. Its row notes that it
  can drop stretches of busy, overlapping meeting speech: on one public meeting recording it returned
  16 pieces empty and lost 176 words; on another meeting it lost none.

### How a run uses them

Transcribe & Merge, Batch, Label Track and the CLI and MCP all use the model in use. WhisperX's voice
detection still cuts each track into pieces of 30 s or less, and wav2vec2 still times the words;
only the text comes from that model. Each track's progress line names the model writing it ("Transcribing
track 1/2 · A · French 98% · Cohere Transcribe"), and each track's result records it as `model`
(see `get-transcript` below). Language rules:

- **Auto-detect** checks the language with Whisper large-v3, whatever model is in use. If large-v3
  isn't on disk, the first Auto-detect downloads it (about 3 GB), so that run waits for it, with the
  download on its progress line. Each Auto-detect track loads large-v3 for the check (about 14 s) and
  unloads it before that model starts: large-v3 holds about 3.9 GB, too much to keep beside that
  model on the graphics card. A track with a language set skips the check. An English-only model
  assumes English and checks nothing, as English-only Whisper models do.
- **Languages I use** works as with Whisper (see Language under Features): a guess among them is
  accepted, and a guess outside them has to be at least 60% sure, otherwise the closest of yours is
  used.
- **A language the model in use doesn't cover** is written by Whisper large-v3, and the track's
  progress line says so ("Cohere Transcribe doesn't cover Swedish: using Whisper large-v3"). With an
  English-only model, that is every track set to another language. If large-v3 isn't on disk, the
  first such track downloads it first (about 3 GB); when Auto-detect picked that language, the
  large-v3 already loaded for the check writes the text without loading again. With Granite Speech
  in use, Portuguese tracks are written by large-v3.
- **European Portuguese** (`pt-PT`) always uses the Portugal model, whatever model is in use:
  Whisper large-v3 by default, or CAMÕES. With a model beside Whisper in use, the track's progress line
  says so ("using Whisper large-v3 for European Portuguese", or "using
  CAMÕES for European Portuguese"). Plain Portuguese and Brazilian Portuguese (`pt-BR`) go to the model in use
  when it lists Portuguese.
- **The language is passed on:** the app gives the run's language, set or detected, to every model
  that takes one. Cohere Transcribe, Canary 1B v2 and Canary 180M Flash must be told it, or they
  write another language. In testing it helped Voxtral Mini 3B and both Qwen3-ASR models, and changed
  nothing for Parakeet Ultra, Voxtral Realtime 4B and Granite Speech. English-only models and
  Phonon-2.5 take none.
- **Notes where you choose languages:** with such a model in use, a language it doesn't cover shows in
  the warning colour in the language dropdowns, with "· uses Whisper large-v3" after its name; when large-v3 or that
  language's word-timing model isn't downloaded, "· X download" follows with their size together. Under **Languages I use**, such a language's button shows
  in the warning colour, with a line under the list: "Cohere Transcribe doesn't cover Swedish;
  Swedish recordings use Whisper large-v3." European Portuguese never gets the note, and neither does
  Portuguese in Languages I use when Auto-detect treats Portuguese as Portugal's.

### Graphics memory

Eleven of the models run on the graphics card through `transcribe-cpp` (Vulkan), in a worker process
of their own; Phonon-2.5 runs in the same kind of worker on the processor and needs none of what
follows.

- **Batch size:** before the worker starts, the app picks the largest batch (8, 4 or 1 pieces at a
  time) whose need fits the card's free memory, keeping room for the word-timing model (about
  1.3 GB) only when the run has word timing on (the Benchmark always keeps it); when the free memory
  can't be read, it uses 8. Each track is cut into pieces by voice detection before that, so the free
  memory the app reads already leaves out what voice detection holds (about 0.39 GB on a 12 GB card),
  on the first track too. The Benchmark still loads voice detection after the worker starts. When even one piece at
  a time doesn't fit, nothing starts and the run stops with "<model> needs about X GB free on the
  graphics card, Y GB is free; close other programs using it". X includes the word-timing room only
  for a run with word timing on. Both numbers have two decimals, X rounded up and Y rounded down, so
  a refusal never reads the same number twice (for example "needs about 2.83 GB …, 2.81 GB is free").
  When the worker's batch is half or less of what the card would give without other programs, the
  run warns (see **Another program holding the card** above). A worker started for a run without word timing starts again, with
  that room, before a track with word timing on uses it, when the room would change its batch, or stops
  the run with that message when the room doesn't fit. The engine gives no error when it runs
  out of graphics memory, only a much slower run, so while the worker runs, the app watches its
  "shared" memory; past 500 MiB it ends the worker and stops the run with the same message. There X is
  what the worker reached on the card and in system memory together, plus the same margin and room,
  and Y is the free memory 1 s after the worker has ended. Both leave the worker out, so Y never
  reads more than X.
- **Cooperative matrix 2 off:** the worker turns off the engine's use of NVIDIA's cooperative matrix 2
  (`GGML_VK_DISABLE_COOPMAT2=1`). With it on, a worker took 0.2 to about 5 GB more graphics memory after a
  few calls and kept it until it ended, for seven of the 11 models past what the app checks is free
  at some batch sizes; with it off, every model stayed within that. On a card other programs had
  nearly filled, Canary 1B v2 ran out of graphics memory and was stopped in every run with the feature on,
  and finished every run with it off. Turning it off cost about 1% of a
  whole transcription at batch 8, added up over the 11 models (one card). Cohere Transcribe lost the most,
  about 13% on 9 minutes of audio without word timing and 6% on 40 minutes with it, then Canary-Qwen 2.5B,
  about 5% on 10 and on 40 minutes.
  Cards and drivers without the
  feature (AMD, Intel) aren't affected. To turn it back on, set `GGML_VK_DISABLE_COOPMAT2=0` in the
  environment the server starts from (a Windows user environment variable, which reaches programs
  opened after it is set, or `set GGML_VK_DISABLE_COOPMAT2=0` in a Command Prompt before `Startup.bat`
  or a `whispermerger` command in that window), with the server stopped first (`Shutdown.bat`). The
  CLI and the MCP tools also start the server when it isn't running, with their own environment. The
  batch sizes the app picks then don't always allow for the extra memory.
- **Never beside a Whisper model:** the worker never shares the card with any Whisper model (CAMÕES,
  or large-v3 for the check or the text). The worker is ended before one loads, and the Whisper model
  is unloaded before the worker starts again.
- **After a run** the worker stays loaded, as a Whisper model in use does (`status` shows
  `models_on_gpu.speech` true while idle, and `gpu_memory_mb` includes the worker), until Pause, **Use** on another model,
  releasing the GPU, the server stopping, a track written by CAMÕES or large-v3, or an Auto-detect
  track's check. Cancel ends the worker only when the track being canceled was using it; a run
  canceled while it waits for its turn or between tracks leaves it loaded.
- **Cache:** a result is cached under the model in use and its pinned revision. A track set to
  European Portuguese is cached under the Portugal model (Whisper large-v3 or CAMÕES), not the model
  in use. When Auto-detect treats Portuguese as Portugal's and the Portugal model is large-v3, or CAMÕES
  while only its compressed version is on disk, a track that turns out European Portuguese is saved under
  a key of its own: a result of the full CAMÕES saved earlier is never reused for it, and is reused again
  once the full CAMÕES is downloaded and in use. The full CAMÕES never reuses the compressed one's text. A reused result still records
  the model that wrote its text, so a track written by large-v3 still says so.

### Benchmark

The Benchmark times these models too, after the Whisper models, in the Models page's order (see
**Benchmark** under Using it). Each runs in its own worker, whose start and first, untimed warm-up
call are left out of its figures. A model runs only on tests in languages it lists: Granite Speech
never on Portuguese, Canary 180M Flash only on English, German, Spanish and French. Phonon-2.5's
GPU memory cell says "processor". A model the card has no room for is noted above the table and
skipped, and the run goes on.

### Model credits

The app doesn't include any of these models: each is downloaded from Hugging Face when you choose it,
and its own licence applies to the downloaded files. The 11 GGUF files are 8-bit (Q8_0) conversions
for `transcribe-cpp` published by handy-computer; each of those repositories keeps the original's
licence and a `NOTICE` file that records how the files were made.

| Model | Made by | Licence | Original | What the app downloads (change) |
|---|---|---|---|---|
| Parakeet Ultra | Moondream, from NVIDIA Parakeet (parakeet-tdt-0.6b-v3) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [moondream/parakeet-ultra](https://huggingface.co/moondream/parakeet-ultra) | [handy-computer/parakeet-ultra-gguf](https://huggingface.co/handy-computer/parakeet-ultra-gguf): 8-bit conversion by handy-computer |
| Cohere Transcribe | Cohere Labs | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [CohereLabs/cohere-transcribe-03-2026](https://huggingface.co/CohereLabs/cohere-transcribe-03-2026) | [handy-computer/cohere-transcribe-03-2026-gguf](https://huggingface.co/handy-computer/cohere-transcribe-03-2026-gguf): 8-bit conversion by handy-computer |
| Canary 1B v2 | NVIDIA | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [nvidia/canary-1b-v2](https://huggingface.co/nvidia/canary-1b-v2) | [handy-computer/canary-1b-v2-gguf](https://huggingface.co/handy-computer/canary-1b-v2-gguf): 8-bit conversion by handy-computer |
| Canary 180M Flash | NVIDIA | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [nvidia/canary-180m-flash](https://huggingface.co/nvidia/canary-180m-flash) | [handy-computer/canary-180m-flash-gguf](https://huggingface.co/handy-computer/canary-180m-flash-gguf): 8-bit conversion by handy-computer |
| Voxtral Mini 3B | Mistral AI | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [mistralai/Voxtral-Mini-3B-2507](https://huggingface.co/mistralai/Voxtral-Mini-3B-2507) | [handy-computer/Voxtral-Mini-3B-2507-gguf](https://huggingface.co/handy-computer/Voxtral-Mini-3B-2507-gguf): 8-bit conversion by handy-computer |
| Voxtral Realtime 4B | Mistral AI | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [mistralai/Voxtral-Mini-4B-Realtime-2602](https://huggingface.co/mistralai/Voxtral-Mini-4B-Realtime-2602) | [handy-computer/Voxtral-Mini-4B-Realtime-2602-gguf](https://huggingface.co/handy-computer/Voxtral-Mini-4B-Realtime-2602-gguf): 8-bit conversion by handy-computer |
| Qwen3-ASR 1.7B | Qwen | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [Qwen/Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | [handy-computer/Qwen3-ASR-1.7B-gguf](https://huggingface.co/handy-computer/Qwen3-ASR-1.7B-gguf): 8-bit conversion by handy-computer |
| Qwen3-ASR 0.6B | Qwen | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [Qwen/Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) | [handy-computer/Qwen3-ASR-0.6B-gguf](https://huggingface.co/handy-computer/Qwen3-ASR-0.6B-gguf): 8-bit conversion by handy-computer |
| Granite Speech 4.1 2B | IBM | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [ibm-granite/granite-speech-4.1-2b](https://huggingface.co/ibm-granite/granite-speech-4.1-2b) | [handy-computer/granite-speech-4.1-2b-gguf](https://huggingface.co/handy-computer/granite-speech-4.1-2b-gguf): 8-bit conversion by handy-computer |
| Phonon-2.5 | Fermion Research, from NVIDIA Parakeet (parakeet-tdt-0.6b-v3) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [nvidia/parakeet-tdt-0.6b-v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) | [FermionResearch/Phonon-2.5](https://huggingface.co/FermionResearch/Phonon-2.5): re-trained for 25 languages and compressed by Fermion Research |
| Canary-Qwen 2.5B | NVIDIA | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [nvidia/canary-qwen-2.5b](https://huggingface.co/nvidia/canary-qwen-2.5b) | [handy-computer/canary-qwen-2.5b-gguf](https://huggingface.co/handy-computer/canary-qwen-2.5b-gguf): 8-bit conversion by handy-computer |
| Parakeet Unified English 0.6B | NVIDIA | [NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) | [nvidia/parakeet-unified-en-0.6b](https://huggingface.co/nvidia/parakeet-unified-en-0.6b) | [handy-computer/parakeet-unified-en-0.6b-gguf](https://huggingface.co/handy-computer/parakeet-unified-en-0.6b-gguf): 8-bit conversion by handy-computer |

Parakeet Unified English 0.6B: Licensed by NVIDIA Corporation under the NVIDIA Open Model License.

## From a terminal or an AI (CLI + MCP)

Everything the app does except Label Track and listening (playing audio, the waveforms) is also a
command (`whispermerger.bat`) and an MCP tool, built from one
list of actions (`backend/actions.py`) so the two always match. Both start the server if it
isn't running and leave it running, so the speech model stays loaded. Files are read in place.

```bat
whispermerger transcribe "D:\rec\ep1.mov" --names "Host,Guest" --language en --out D:\subs --formats srt,json
whispermerger transcript <job id>                       :: numbered lines with speakers and times
whispermerger edit-lines <job id> --rename-from Guest --rename-to Ana   :: or --line 12 --text "..." / --delete
whispermerger edit-lines <job id> --rename-from Guest --rename-to Host --join-speakers   :: Host is already a speaker: joins the two, for good
whispermerger edit-lines <job id> --remove-speaker "Host (track 3)"   :: every line of that speaker, for good
whispermerger edit-lines talk.srt --line 3 --text "..." --out talk-edited.json   :: a file: the edited copy is a .json
whispermerger edit-lines <job id> --add-after 12 --text "..." --speaker Ana   :: a new line 13; --add-after -1 adds before the first
whispermerger export <job id or transcript.json> --format srt --max-chars 42
whispermerger export <job id or transcript.json> --format txt --no-txt-timestamps --no-show-speakers   :: the text alone
whispermerger export <job id or transcript.json> --min-duration 1.5 --edited-timing whole   :: edited lines: align | even | whole
whispermerger export <job id or transcript.json> --formats srt,csv --safe-cut   :: cut points in silence, for video editing
whispermerger export <job id or transcript.json> --formats srt,txt --preview   :: writes nothing: a few lines of each, as written
whispermerger export <job id or transcript.json> --formats srt,json --leave-out-speakers "Host,Guest"   :: the transcript keeps them
whispermerger transcript talk.srt                       :: an .srt, .txt or .csv opens too; so does export talk.srt --formats csv
whispermerger transcript cut.txt --frame-rate 23.976 --timeline-start 00:58:30:00   :: a DaVinci Resolve .txt
whispermerger transcribe ep1.mov --no-word-timing       :: about twice as fast, same words, no word-level times; run-batch takes it too
whispermerger transcribe ep1.mov --no-detect-conflicts   :: merge options: also --backchannel-render skip, --overlap-min-seconds 3, --bleed-...
whispermerger transcribe ep1.mov --names "Desk,Mic" --bleed-from 2:1   :: track 2's mic also hears track 1: on a bleed, track 1's line is preferred
whispermerger run-batch D:\rec --out D:\subs --formats srt,txt --wait
whispermerger run-batch D:\rec\ep1 --name "Episode 1" --names "Host,Ana" --tracks 1,2 --max-chars 37 --out D:\subs
whispermerger run-batch --projects batch.json --out D:\subs   :: several projects in one run, see below
whispermerger get-batch <batch id>                      :: every item with its project and file number
whispermerger pause <job or batch id>                   :: frees the GPU; resume <id> carries on
whispermerger cancel <job or batch id>                  :: or one part of a batch: --project 2, --file 3
whispermerger retry-batch <batch id>                    :: everything failed or canceled; or --projects 1,3, or --file 3
whispermerger transcript <batch id> --file 3            :: a batch result; edit-lines and export take --project / --file too
whispermerger answer <job or batch id> skip             :: when a run stops to ask: download | skip | language --language en
whispermerger models                                    :: with free disk space and the settings; also download-model, use-model
whispermerger cancel-download align:nl                  :: stop a download (it resumes later); remove-model align:nl deletes it from disk
whispermerger download-model speech:canary-1b-v2        :: a speech model beside Whisper; models lists all 12
whispermerger use-model speech:canary-1b-v2             :: every run then uses it (use-model whisper:large-v3 goes back)
whispermerger run-benchmark --wait                      :: time every downloaded speech model; without --wait: get-progress, get-benchmark
whispermerger run-benchmark --recording talk.wav --text-file talk.txt --wait   :: also on a recording of yours, this run only
whispermerger set-benchmark-recording talk.wav --text-file talk.txt --language en   :: remember it for every run; get-/clear-benchmark-recording
whispermerger list-benchmarks                           :: the Benchmark history; get-benchmark <id>, remove-benchmark <id>
whispermerger set-my-languages --languages en,pt        :: "Languages I use" (models shows it); no --languages empties it
whispermerger set-auto-portuguese --variant pt-PT       :: what Auto-detect treats Portuguese as: pt-PT | pt-BR; no --variant = neither
whispermerger set-pt-model --model camoes              :: the Portugal model, what writes pt-PT: large-v3 | camoes; no --model = large-v3
whispermerger set-pt-punctuation --on                   :: Portugal punctuation (with CAMÕES, also run large-v3); without --on it turns off
whispermerger set-remove-fillers --on                   :: leave filler words out of what is shown and exported; without --on it turns off
whispermerger get-filler-words                          :: the setting and every language's list
whispermerger set-filler-words en --add ah --remove hmm   :: change one language's list; --reset puts back its default
whispermerger set-working-folder --path D:\wm-work      :: where the app keeps its working files (a full path; models shows it); no --path = .app-tmp
whispermerger transcript <job id> --raw                 :: the stored text, filler words included; edit-lines and export take --raw too
whispermerger status                                    :: is the server up, and is its GPU in use (never starts it)
whispermerger get-log --level warning --since 2026-12-14   :: the server log as text (--json: its entries); works while the server is down
whispermerger get-log --job <job or batch id> --search "word timing" --limit 50
whispermerger release-gpu                               :: an idle server unloads its models for another program; they load again at the next run (a run that found the card's memory taken does this itself when it ends)
whispermerger --help                                    :: every command; --json (before or after it) for machine-readable output
```

`--bleed-from` (MCP: `bleed_from`, a list of strings) says which track's microphone picks up another
track's voice, as `TRACK:SOURCE` with tracks numbered from 1 as in `--tracks`: `2:1` means track 2
also hears track 1; `3:1,3:2` gives track 3 two sources. On a pair flagged as bleed, the source's
line is marked preferred and the loudness ratio isn't used for that pair; both lines stay. Refused,
in one sentence: a track the file doesn't have (`bleed_from 3:1 names track 3, but ep1.mov has 2
tracks`), a track naming itself, and anything not shaped `TRACK:SOURCE`.

Paths go after the command; lists are comma-separated (`--names "Host,Guest"`). An empty place in
`--names` keeps that track's default name: `--names ",Guest"` names only track 2. Progress prints to
stderr. With no `--language`, a run can stop to ask before a big word-timing download (see
Language above): `get-progress` / `get-batch` then say "waiting for your answer" and carry the
question and its choices, a `--wait` returns with them instead of hanging, and `answer` lets the
run carry on.

Ctrl+C while a command waits (`transcribe --wait` or `--out`, `run-batch --wait`, `run-benchmark
--wait`) stops only the waiting: the run carries on on the server. The CLI says so on stderr with
the run's id and the commands to follow it (`get-progress` / `get-batch`), cancel it (`cancel`) and
read or write its result once it is done (`get-transcript`; after `--out`, whose files are then not
written, the `export` command that writes them). Stdout stays empty and the exit code is 130.
A command that waits never starts the server again: when the server is stopped before the run
ends, the command ends with
`error: the WhisperMerger server was stopped before this command had its result` on stderr and exit code 1. `run-batch --wait` also exits with 1 when the batch ended with no file
done and at least one failed.

`transcribe --out` makes the folder if it isn't there. Its files are named
`<recording> Transcript` (after the first recording, when several are joined) and write over files of
the same name there, an earlier transcript of the same recording too. An unknown format, or none, or an `--out` folder that can't be made or written in, is refused before anything is
transcribed; `run-batch` does the same.

`--no-word-timing` (`word_timing: false` for MCP and the API; `transcribe`, `run-batch` and each
project of a batch) skips the step that times every word. That step takes about as long as the
transcription itself, so a file is done in roughly half the time, and no per-language word-timing
model is loaded, downloaded or asked about. The words are the same. What you give up: there are
no word-level times, lines are one per stretch of speech (up to about 30 seconds) instead of one
per sentence, so their start and end times are coarser, and SRT splits inside a line are
estimated. The finished line and the result say so (`English 97% (no word timing)`, and
`word_timing: false` per track in the JSON export). Results with and without it are cached
separately. In the app it is the **Word timing** tick box in Transcribe & Merge and Batch; Label
Track always times words.

`get-transcript` and `export` take a job id or a transcript file: a WhisperMerger `.json`, or an
`.srt`, `.txt` or `.csv`, read the way Edit Transcript opens them (no word timings; a TXT line
without a timestamp gets the `no_timing` flag). A `.txt` may also be a DaVinci Resolve
transcript; `get-transcript`, `export` and `edit-lines` take `--frame-rate` (`frame_rate` for MCP:
any number above 0, default 30) for the frames at the end of its times, and `--timeline-start`
(`timeline_start`: a timecode such as `01:00:00:00`, not later than the first line; default the
start of the hour the first line is in) for where its times count from. `get-transcript` names
the start it used in `timeline_start`. Other files ignore both. A file that isn't there, a folder, or
a file that isn't a transcript is refused with a sentence that says which. For a job, a batch result or a
`.json` made since 2026-12-06, `get-transcript` also lists `tracks`: each track's `speaker`,
`language` and `model`, the speech model that wrote its text (`speech:parakeet-ultra`, or
`whisper:large-v3` for a language the model in use doesn't cover). A track reused from a result
cached before that version has `model` null; when no track has one, `tracks` is left out. A track whose result has no language is not listed, and neither is one that a JSON file keeps without a name (see Export). `export` never writes over the file it is reading;
give another `--out` folder or `--filename`. Its files are written by the server, as the page's
Export into a folder is, so they are the same bytes; unlike the page, `export` makes a missing
`--out` folder and writes over a file of the same name. With no `--out` it writes beside the
transcript file, or into the current folder for a job or batch id (the page starts beside the
recording instead).

`export --preview` (`preview` for MCP) writes nothing. For each format it returns the preview the
Export pop-up shows, with the same settings: `sample`, a few lines of the file as it would be
written, and `from`, where they are from (such as `From 1:10 (lines 8-13)`, or `From 1:10 (subtitles 14-22)` for SRT), plus `first_line`,
`last_line`, `lines` (the lines the file would hold), `start` (the first line's start in seconds as written, with padding and safe cut times applied;
empty when there are no lines) and
`cut_short` (a JSON sample stopped after 60 lines of text). The lines are chosen as in the pop-up.
With `--safe-cut`, when some lines have no safe cut times, the answer also has the `note` that writing the files
gives: how many lines of how many, written at their own times.

`export --leave-out-speakers "Host,Guest"` (`leave_out_speakers`, a list, for MCP) writes the same
files as the page's Export with those speakers switched off, in every format and in `--preview`. The
transcript keeps them; `edit-lines --remove-speaker` removes a speaker for good. Write each name as
`get-transcript` shows it. A name no line has is refused with the names there are, and so is leaving
out every speaker, before anything is written. A comma separates two names and spaces at a name's
ends are trimmed, so a name with a comma in it, or with spaces at its ends, can only be left out
over MCP.

`edit-lines` edits a job's or a batch's transcript in place. Given a transcript file, it never
writes over it: the edited copy goes to the `.json` file you name with `--out` (`out` for MCP),
always a WhisperMerger `.json`, so flags and word timings are kept; `export` turns it into SRT,
TXT or CSV. No `--out`, `--out` set to the file itself, or an `--out` that isn't `.json`: it
says so and writes nothing; an existing file at `--out` is overwritten, as `export` does. A
`.json` that `edit-lines` wrote carries `"edit_lines_copy": true`, and that one is edited in
place, so edits in a row go `--out talk-edited.json` once, then `edit-lines talk-edited.json ...`.
As in every JSON (see Export), a speaker who loses their last line isn't named in the copy, so
giving them a line back later doesn't put their name back on their track and language; the
original file still has them. A save that fails leaves that file as it was. A `--start` or `--end`
that would make a line end before it starts is refused; a line marked `no_timing` loses the flag once it ends after it starts. Edits an MCP client sends at the same time are made one after the other, in any
order, so send those that add or delete lines one at a time: the lines after them get new numbers. Two programs
editing one transcript at the same moment can still lose an edit.

`--rename-from` and `--rename-to` rename a speaker on every line. When another speaker already has the
new name (spaces around it and upper or lower case don't count), the rename is refused and nothing
changes, since the two would become one speaker for good; the refusal names both and says how many lines
each has. `--join-speakers` (`join_speakers` for MCP) goes ahead: both speakers' lines get the name as the
other speaker's lines spell it. A rename that only changes how the speaker's own name is written, and
`--line N --speaker NAME`, are never refused for this.

`--remove-speaker NAME` (`remove_speaker` for MCP) removes every line of one speaker, as **Remove
speaker** does in the editor. The name must be written as `get-transcript` shows it: a name no line has
is refused, and the refusal lists the speakers. It goes alone, with no other change in the same command.
The result's `changed_lines` is how many lines were removed. When that leaves one of several same-named
tracks (`Host (track 2)`), that one is renamed to the plain name, and the result's `renamed` gives
`from` and `to`.

`--add-after N` (`add_after` for MCP) adds a line after line N, placed as Edit Transcript places
it: it starts where line N ends and lasts 2 seconds, or less to end where the next line starts
(the first line of any speaker starting at or after that point; a line already under way doesn't
count). Where that line starts less than 0.25 seconds later there is no room: by default nothing is
added and the answer says so; `--no-room make-room` (`no_room` for MCP) moves line N's end and the
next line's start apart, half each, to open 1 second (neither left under 1 second), and the
result's `moved_lines` gives their numbers and new times. After a line with no timing, the new line has none either. `--text` and `--speaker` (default: line N's
speaker) fill it in; `--start` and `--end` set its times instead (a `--start` alone is placed by
the same rule from there). `--add-after -1` adds it before the first line, starting at 0. The
result's `added_line` is the new line's number; every later line moves down one. `--add-after`
with `--line` or `--delete` is refused: one command adds a line or changes one, not both.

**Batches.** `run-batch` makes one project from the paths you give, with `--names`, `--tracks`,
`--per-file` (on by default; `--no-per-file` joins the files into one transcript), the export
options of `export` and the merge options of `transcribe`, `--bleed-from` included (it applies to
every file of the project, and a file without one of the tracks it names is refused, so files with
another track layout go in a project of their own). `--projects` adds more projects to the
same run: a list of objects, each with `"paths"` and whatever differs from the command's own
settings (`"name"`, `"names"`, `"tracks"`, `"bleed_from"`, `"per_file"`, `"formats"`, any export or merge option).
Give it as JSON text or, easier on a command line, the path of a `.json` file:

```json
[ { "name": "Episode 1", "paths": ["D:\\rec\\ep1"], "names": ["Host", "Ana"] },
  { "name": "Episode 2", "paths": ["D:\\rec\\ep2a.mov", "D:\\rec\\ep2b.mov"], "names": ["Host", "Bo"],
    "per_file": false, "max_chars": 37, "backchannel_render": "skip" } ]
```

With `--projects` the paths after the command are optional. `get-batch` numbers every item:
`project` and, in a one-transcript-per-file project, `file`, both from 1. Those numbers are what
`cancel`, `retry-batch`, `get-transcript`, `edit-lines` and `export` take (`--file` alone means
project 1; a number below 1 is refused); given a batch id without them, they say so and list the batch's projects and files.
Edits to a batch result are used by later reads and exports; the files the batch already wrote
stay as they are. `cancel`, `pause` and `resume` take a job id or a batch id. A plain
`retry-batch` runs again every failed or canceled project, and every failed or canceled file in
the projects that finished, leaving their done files alone (the app's Retry button does the same).
A project that is still running or queued can't be retried (in the app too): wait for it, or
cancel it first. Right after a batch is canceled, until the track in progress has stopped, a retry
or a restart of a file is refused with "the batch is still stopping; try again in a moment"; right after a project is
canceled, a restart of one of its files is refused with "the project is still
stopping; try again in a moment". A finished batch reads "canceled" when it was canceled or every project in it
was, and a one-transcript-per-file project when all its files were. Such a project reads "error"
when none of its files is done and at least one failed (nothing of it was written; the app shows
it as Failed, with "No file was transcribed: 3 failed"), and a mix with a done file reads "done"
(the app shows it as, for example, "1 of 3 done", in red when a file failed and grey when files
were only canceled). The batch itself still reads "done" when projects in it failed. `files`, `done`, `failed` and `canceled` in `get-batch` count source files, as
`run-batch` does: a project joined into one transcript is one item that counts as every file in it,
except those left out. A joined file is left out when `--tracks` chooses none of its tracks (`--tracks 2`
with a file that has one track): `transcribe` and `run-batch` then list it under `left_out`, and the
message of the finished job or item ends with, for example, "1 file left out (no track chosen)". Its
length still counts in the joined timeline. When no track is chosen in any file, the job or project fails
with "no track is chosen in any of the 3 files" (one file: "no track is chosen in" and its name); all its
files then count as failed, and there is no `left_out`. With one transcript per file (the default of
`run-batch`), each file with no chosen track fails with that message.
Files under a given folder that can't be read are left out of the run and listed under `unreadable`; `add-files` lists
them with no tracks and a `warning`. When none of the files given can be read (for `run-batch`, none in a project), `transcribe` and `run-batch` refuse instead.
`failed` plus `canceled` is what a plain `retry-batch` runs again, and what the app's Retry button
counts ("Retry 2 files"). A file that is canceled while it is
being transcribed is not written, whichever track it was on: that track stops as **Cancel &
restart** under Features describes and is not cached, while its finished tracks are, so
`retry-batch` reuses them. Its message says how far it got, e.g.
`canceled · 1 of 2 tracks transcribed, kept for a retry` (a job canceled part-way says the same;
a Label Track run counts speakers: `canceled · 1 of 3 speakers transcribed, kept for a retry`).
A run that is waiting for another run to finish with the GPU pauses or cancels at once. Otherwise a pause waits for the end of the track
being transcribed (Label Track: the speaker, Benchmark: the model; `get-progress` / `get-batch`
say "pausing" until then, "GPU released" after, and the batch item that was in progress says
"paused"). A run that has ended shows no pause. While a batch is paused (or pausing), canceling the
project or file in progress takes effect at once; the rest of the batch stays paused until resume.

For another program that wants the GPU: `status` never starts the server, and tells a stopped
server within about half a second (it waits that long for the connection only, so a busy server
still reads as running). While the server runs it also gives `busy` (true while anything is in
progress that `shutdown` would cut off: a run, as in `gpu_busy`, or a model download),
`downloading` (each download queued or running: `model` id, `state` and `progress`, e.g.
`40% of 78 MB`; a failed one is not listed: `list-models` gives its reason, with `--kind all` for a word-timing model too; a download uses no GPU, so it never counts in `gpu_busy`), `gpu_busy` (true while
any transcription, Label Track run, batch or Benchmark is running, queued, pausing, paused or
waiting for an answer; `busy_with` lists each one's kind, id and state, the kind being
`transcription`, `label_track`, `batch` or `benchmark`),
`models_on_gpu` (`speech`, `word_timing`: loaded or not; `speech` is also true while a model run by
another engine is loaded) and `gpu_memory_mb`, the GPU memory the server process itself holds
(models, working memory and its CUDA context), plus what that engine's worker process holds while it
runs (not the whole card; `null` when Windows can't tell). `gpu_warning` is the warning of a run in
progress, memory, computing or both (see **Another program holding the card**), else `null`. A server that doesn't answer that within 2 seconds gives
`running` and `url` alone. `release-gpu` unloads the models of an idle server and hands their
memory back (and ends the worker process of a model run by another engine); the server stays up and the next run loads them again by itself, about 4 seconds
more on a 12 GB card with large-v3 and English word timing. About 0.3 GB stays with the server
until it stops (`shutdown` frees everything). It is refused while anything is in progress, with
what is in the way (`a batch is paused; nothing was released: cancel it or let it finish first`),
says so when no model was loaded, and with the server down says there is nothing to release.
A model download doesn't stand in its way and carries on.
`get-progress` and `get-batch` add three fields only when they have something to say, so a run
without them answers as before: `gpu_warning` (the text of the memory warning, the computing
warning, or both joined by "; also, "; once the run has ended, the computing warning reads "another
program kept the graphics card so busy that this run hardly moved for part of the time"),
`gpu_released_at_end: true` (the run unloaded its models when it ended, as `release-gpu` does; only
after the memory warning) and `language_warning` (the
wrong-language warning, see Language above; in `get-batch` on each item). `transcribe --wait` (or `--out`)
returns them too when the run is done, as `run-batch --wait` does, and `transcribe --wait` and `run-batch --wait` print each
warning text once on the terminal as `warning: …`, so a text that changes (the second warning joins,
or the run ends) prints again. `get-transcript` gives `language_warning` too, with
the speakers' names as they are now, and prints it on the terminal the same way. None of the other fields changes.
`card_note` is the hint that a Whisper model is too big for this graphics card (see [Which model for
which card](#which-model-for-which-card)). `list-models` gives it on each such Whisper model.
`transcribe` and `run-batch` return it when the model that writes the run's text is one (with
Auto-detect, the model in use), and with `--wait` (`transcribe --out` too) print it first as
`note: …`. It refuses nothing, and it is left out when there is no hint.
While a run is in progress, `get-progress` also gives `step_end_percent`: where the step under way
ends (a track's first pass or transcription, its word timing, or the merge; for Label Track a
speaker, for Benchmark a model). It equals `percent` while the run waits
for another run or for a model download. `percent` can reach it before the next step starts, but
never passes it. `get-batch` gives it for the batch and for each running item. In the HTTP API,
`/api/progress/{id}` and `/api/batch/{id}` (the batch, each project and each file) give it as
`step_end`, a fraction like `progress`, in every state: 0 while queued and 1 once done. After a
cancel or failure, a Batch row's `step_end` equals its `progress` (the work it finished), and a
single run's keeps the end of the step it stopped in.
`shutdown` (like the page's Shutdown button) stops the server taking requests at once: from its
answer on, `status` says it isn't running and anything else sent to it is refused with
`503: the server is shutting down`, so nothing is accepted and then lost. The next command starts
a fresh server as usual. The process itself exits about 0.3 s later (up to about 5 s more while an audio extraction is being
ended), and its GPU memory is free within about half a second after that.
A model download in progress stops with it; what it fetched stays on disk, `list_models` shows the
model as partial, and downloading it again carries on from there.

**Remove filler words** from the command line and MCP: `get-filler-words` gives `remove_fillers`
(on or off), `words` (each language's list, by code: `en`, `es`, `pt`, `fr`, `de`; pt-PT and pt-BR
use `pt`) and `defaults`. With the setting off, no command's answer changes. With it on,
`get-transcript` gives each line's `text` without its filler words. A line that started or ended
with one has the `start` or `end` of its first or last remaining word. A line that held only filler
words stays, with empty text, so line numbers still match `edit-lines`. `--full` leaves those words
out of `words` too. `export` writes every format without them and leaves out the lines that held
only filler words; so do `transcribe --out` and `run-batch`, which have no `--raw` (export the job
or batch result with `--raw` for every word). `edit-lines --text` takes the line as `get-transcript`
shows it, matched against the line's list from before a rename in the same call, and keeps the
hidden filler words where they were. `get-transcript` then shows the text tidied like any line: a
filler word you type is hidden too, a comma typed just before a hidden filler word may be hidden
with it, and a word after a hidden filler word that began a sentence gets its capital. `--raw` on
`get-transcript`, `edit-lines` and `export` uses the stored text, filler words included.
`list-models`, `status` and the other commands answer as before.

**Server log** from the command line and MCP: `get-log` (MCP: `get_log`) reads the log with the
Log tab's filters: `--level` (that level and above), `--search` (text in the message, traceback,
source, run id or details, any case), `--job` (a job or batch
id, or its start), `--since` (an ISO time such as `2026-12-14T09:30`, local time) and `--limit` (the
newest entries, 200 by default, at most 5,000). It reads the files itself, so it works while the
server isn't running, after a crash too, and it never starts the server. The answer has `folder`
(where the files are), `files` (each file's name and size in bytes), `entries` (oldest first) and
`more` (older entries also match). Each entry has `id`, `time`, `level`, `source`, `job` (null
outside a run), `message`, and `traceback` and `details` when it has them. Without `--json` the CLI
prints each entry on one line, as the Log tab's Copy does. Every command and MCP tool call goes in
the log with its arguments (those that differ from the defaults; `text` shows as "(left out)"), its
result (ok, refused, error or interrupted; an error's message goes in without the values it quotes),
how long it took and the run it started or named. `status`, `get-progress` and `get-batch` go in at
the debug level when they succeed, since a caller that waits asks them over and over; refused or
failed ones go in as warnings or errors, as other commands do. `get-log` itself is never logged. A
command never starts the server only to log itself: when the command found the server down, its
entry is left out and adds no wait; otherwise logging adds at most 0.3 s. The page reads the log
through `GET /api/log` (the same filters, plus `before` and `after`, an entry's id, to go back and to
follow new entries; the answer also has `scanned_to`, the id of the newest entry it looked at,
matching or not, and the page follows new entries from there), `GET /api/log/runs` (the latest 100
runs that started) and `GET /api/log/download`.

**MCP server** (`backend/mcp_server.py`, stdio), for Claude Code, Claude Desktop or any MCP client.
Tools: `get_log`, `add_files`, `transcribe`, `get_progress`, `answer`, `cancel`, `pause`, `resume`,
`get_transcript`, `edit_lines`, `export`, `run_batch`, `get_batch`, `retry_batch`, `list_models`, `download_model`, `cancel_download`, `use_model`,
`run_benchmark`, `get_benchmark`, `list_benchmarks`, `set_benchmark_recording`, `get_benchmark_recording`,
`clear_benchmark_recording`, `set_my_languages`, `set_auto_portuguese`, `set_pt_model`, `set_pt_punctuation`,
`set_working_folder`, `get_filler_words`, `set_remove_fillers`, `set_filler_words`, `cache_stats`, `status`, `release_gpu`, and `remove_model`, `remove_benchmark`, `clear_cache` and
`shutdown` (all four marked destructive).

- Claude Code:
  ```bat
  claude mcp add whispermerger -- C:\path\to\whispermerger\.venv\Scripts\python.exe C:\path\to\whispermerger\backend\mcp_server.py
  ```
- Claude Desktop (`claude_desktop_config.json`):
  ```json
  { "mcpServers": { "whispermerger": {
      "command": "C:\\path\\to\\whispermerger\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\whispermerger\\backend\\mcp_server.py"] } } }
  ```

The server only listens on this machine (127.0.0.1), and answers only as `localhost` or `127.0.0.1`, not under another
host name (through a proxy, for example). Other web pages open in the browser, including one from another port of this machine,
can't read its answers or start anything. A transcription returns a job id at once;
`get_progress` follows it (or pass `wait`).

## Architecture

```
backend/app/
  models.py     # pydantic contract: Word/Segment/Track/InputSource/MergedOutput
  probe.py      # ffprobe: enumerate audio streams + duration (measured when the file stores none)
  extract.py    # ffmpeg: stream -> mono/16k/pcm_s16le on the file's clock, silence in the gaps (+ audition samples)
  transcribe.py # WhisperX (chosen model) + wav2vec2 align (GPU), cache-aware
  language_check.py # the wrong-language warning: when a chosen language clearly isn't the one heard
  modelstore.py # model catalog, downloads (resumable, cancelable), chosen speech model
  benchmark.py  # times and scores (word error rate) each downloaded speech model; its history
  merge.py      # pure-python merge + conflict hierarchy
  cache.py      # SHA-256-keyed WhisperX-JSON cache
  export.py     # MergedOutput -> SRT/TXT/CSV/JSON (+ export_all for batch)
  pipeline.py   # extract -> transcribe -> merge, prefetched (merge + per-file drivers)
  jobs.py       # single-run job registry + progress
  batch.py      # sequential queue over projects (the studio); per-project + per-file status/cancel/restart
  diarize.py    # v2: silero-VAD + per-speaker region transcription + timeline remap
  leftovers.py  # the working folder; clears what stopped servers left; ffmpeg ends with its server
  outfolder.py  # tries an output folder before a run: can it be made and written in
  main.py       # FastAPI app + static frontend mount
  routes/api.py # HTTP API
backend/actions.py    # the action list the CLI and MCP server are built from (HTTP client + autostart)
backend/cli.py        # whispermerger.bat: one command per action
backend/mcp_server.py # the same actions as MCP tools (stdio)
frontend/       # vanilla HTML/JS/CSS: Batch, Transcribe & Merge, Label Track, Edit Transcript
  labeltrack.js #   v2 waveform labeling (ESM); vendor/ holds WaveSurfer
backend/tests/  # pytest suite (GPU-independent: stubbed transcribe + real ffmpeg)
```

## Tests

```powershell
cd backend; python -m pytest -q
```

The suite is GPU-independent — it stubs transcription and exercises the merge conflict
hierarchy, probe/extract, cache, export (incl. word-level SRT), pipeline, batch, and the API.
The GPU path is verified separately with `python backend/smoke_test.py`.

With the default settings, a test run writes nothing to the system temp folder. Everything it writes
goes in `.test-tmp` at the top of the checkout (ignored by git): pytest's `tmp_path` folders, the
app's upload folder and working folder, and the temp folder (`TEMP`, `TMP`, `TMPDIR`) of the tests and of every program
they start. The run deletes `.test-tmp` when it ends, whether tests passed or failed. A run that was
stopped hard (closed window, killed process) leaves it behind, and the next run deletes it first. If
a file in it is still open, the run retries for a few seconds; on Windows it then ends the programs
it started that are still running and tries once more. Whatever is still left is reported as a
warning, and the test results are unchanged. New tests should write only to `tmp_path` or the temp
folder (`tempfile`), never to a fixed path elsewhere; a test that starts a program with an `env` of
its own must set `TEMP`, `TMP` and `TMPDIR` in it too.

Two runs in the same checkout at the same time get in each other's way, because each deletes
`.test-tmp` when it starts and ends. To run a second one, point `WM_TEST_TMP` at a separate folder
used only for that run (it is deleted the same way), or use another checkout. An explicit
`--basetemp`, `WM_UPLOAD_DIR` or `WM_WORK_DIR` is respected, and those files then go where you pointed
them (the page's files in a folder inside `WM_UPLOAD_DIR`). `WM_WORK_DIR` sets the app's working folder whatever the **Working folder** setting says, so a
test run never uses or clears the app's own working folder.

The dev scripts `smoke_test.py`, `bleed_sim.py`, `bleed_study.py` and `edge_clip_measure.py` (its
`sim-truth` step) keep their scratch files in `.test-tmp` too, always the one at the top of the
checkout (`WM_TEST_TMP` doesn't apply to them), and delete them when they finish, also after an
error. Each run gets a folder of its own, so two scripts can run at once, but don't start a test run
while one of them is running: the test run deletes `.test-tmp`. A script that was force-closed
leaves its folder behind, and the next test run deletes it.

To test the bleed settings on simulated recordings, from `backend/`:
`..\.venv\Scripts\python.exe bleed_sim.py --out DIR` writes two-track files (two Windows voices,
each mic also picking up the other voice at 3–50%, plus a no-bleed and a talking-at-once control)
to files only, nothing is played; then `..\.venv\Scripts\python.exe bleed_study.py transcribe DIR`
(GPU, once) and `..\.venv\Scripts\python.exe bleed_study.py table DIR` re-run only the merge at
several *Bleed loudness ratio* values and print what was flagged and preferred.

To measure how often region, line and word edges cut into sound (#40), from `backend/`:
`..\.venv\Scripts\python.exe edge_clip_measure.py run OUT MEDIA` (GPU) transcribes and merges
each track as a run does and detects speech regions as Label Track does, then
`..\.venv\Scripts\python.exe edge_clip_measure.py table OUT` prints the tables. For `bleed_sim.py`'s
files, `edge_clip_measure.py sim-truth DIR` first renders each voice alone as the true answer, and
a run into `DIR\runs\<case>` is then also measured against it. Files only, nothing is played.
