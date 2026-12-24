---
name: WhisperMerger
description: Local DAW-style instrument that turns multi-track recordings into word-level transcripts.
colors:
  accent-signal-blue: "#5b9dff"
  conflict-amber: "#d9a441"
  conflict-red: "#e0625e"
  status-green: "#57b894"
  speaker-2-rose: "#f0bed2"
  speaker-3-sky: "#38c6ea"
  speaker-4-plum: "#aa78b4"
  speaker-5-deep-cyan: "#2a98b8"
  speaker-6-lavender: "#aaa0fa"
  speaker-7-ice: "#aad2fa"
  speaker-8-orchid: "#f0aafa"
  surface-base: "#0e1014"
  surface-panel: "#1c1f26"
  surface-raised: "#232732"
  hairline: "#2e3340"
  text-primary: "#e6e9ef"
  text-muted: "#9aa3b2"
typography:
  headline:
    fontFamily: "system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "17px"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "0.2px"
  body:
    fontFamily: "system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    letterSpacing: "0.6px"
  mono:
    fontFamily: "ui-monospace, JetBrains Mono, Cascadia Code, Menlo, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
rounded:
  sm: "6px"
  md: "8px"
  lg: "10px"
spacing:
  xs: "6px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "22px"
components:
  button-primary:
    backgroundColor: "{colors.accent-signal-blue}"
    textColor: "#0b1220"
    rounded: "{rounded.sm}"
    padding: "6px 9px"
  button-ghost:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.sm}"
    padding: "6px 9px"
  button-danger:
    backgroundColor: "rgba(224, 98, 94, .05)"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.sm}"
    padding: "6px 9px"
  panel:
    backgroundColor: "{colors.surface-panel}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.lg}"
    padding: "{spacing.lg}"
  input:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.text-primary}"
    rounded: "{rounded.sm}"
    padding: "6px 9px"
---

# Design System: WhisperMerger

## 1. Overview

**Creative North Star: "The Workbench"**

WhisperMerger is a maker's workbench for audio, not a dashboard: tools where the hand expects them,
nothing decorative, everything within reach. A dark, tinted charcoal surface lets waveforms, lanes
and conflict colors read like the real material on the bench, while the chrome stays quiet. It is
an instrument the user works *at* for hours, not a page they look *at*. What it must never look
like is listed under Don'ts.

**Key Characteristics:**
- Dark tinted-charcoal workbench; three tonal surfaces carry all depth (flat, no shadows).
- Width belongs to the waveform: timeline surfaces run wide, not capped like a marketing page.
- Monospace numerics everywhere a number is a readout.
- One accent (signal blue) plus a fixed conflict palette (amber / red / green); nothing else colored,
  except the Label Track speaker hues (see The Speaker Hues Exception).
- Crisp inline-SVG icons, never emoji.

## 2. Colors

### Primary
- **Signal Blue** (#5b9dff): the single interactive accent. Primary buttons, focus, progress fill,
  the active stage dot, waveform progress, and the default speaker color. Means "this is live /
  this is the action." Used sparingly so it stays loud.

### Secondary
The fixed **conflict palette**, semantic and mapped 1:1 to merge flags:
- **Conflict Amber** (#d9a441): genuine speaker overlap, and "needs your attention": the question
  box a run shows before a large download nobody chose, and the warning line shown before an action
  goes ahead (a long speaker name before Run batch or Export, lines with no timing in the Export
  pop-up). It also marks the wrong-language warning, under a run's progress and above a finished
  transcript.
- **Conflict Red** (#e0625e): suspected mic bleed, and all error/destructive states.
- **Status Green** (#57b894): edited / preferred / done. On the Models tab a downloaded model's name
  is green in place of a "Downloaded" word; its hover text and a hidden "(downloaded)" for screen
  readers say the same, so the colour is never the only signal.

### Neutral
- **Surface Base** (#0e1014): the app background, the workbench top, and the Label Track lane wells.
- **Surface Panel** (#1c1f26): panels, header, sticky lane labels.
- **Surface Raised** (#232732): inputs, buttons, source rows, lane-track wells.
- **Hairline** (#2e3340): 1px borders and dividers, the only separator the system uses.
- **Text Primary** (#e6e9ef): body and headings.
- **Text Muted** (#9aa3b2): labels, helper text, secondary metadata, and states that carry no
  verdict: the CANCELED chip and the "no timing" chip are muted grey, not amber (canceled is a
  choice, not a conflict; no timing is a missing value, not an overlap).

### Speaker hues (Label Track only)
Speaker 1 is Signal Blue; speakers 2 to 8 take muted hues kept clearly apart from the done-green,
overlap-amber, error-red and the grey of unassigned regions, each readable on the base surface
(contrast 5.5:1 or more). Speaker 9 starts the list again.

| Speaker | Name | Hex |
|---|---|---|
| 1 | Signal Blue | #5b9dff |
| 2 | Rose | #f0bed2 |
| 3 | Sky | #38c6ea |
| 4 | Plum | #aa78b4 |
| 5 | Deep Cyan | #2a98b8 |
| 6 | Lavender | #aaa0fa |
| 7 | Ice | #aad2fa |
| 8 | Orchid | #f0aafa |

### Named Rules
**The Meaning-Only Color Rule.** Hue is reserved for the accent and the three conflict states.
Amber always means overlap or "needs your attention", red always means bleed/error/delete, green
always means done/preferred. Never introduce a color that doesn't carry one of those meanings. A
neutral that needs to stand out gets a tonal step (base → panel → raised), not a tint.

**The Speaker Hues Exception.** The one allowed exception to the rule above: the Label Track speaker
hues, which tell speakers apart and mean nothing else. They are never green, amber or red, and they
are used only for speakers (swatch, lane name, regions). Each swatch still carries the speaker's
name and region count, so identity never depends on color alone.

**The No-Pure-Black Rule.** #000 and #fff are prohibited. Every neutral is tinted toward the blue
hue (the base is `#0e1014`, not `#101010`). Pure black reads as a hole, not a surface.

## 3. Typography

**Display/Body Font:** system-ui (with -apple-system, Segoe UI, sans-serif fallback)
**Label/Mono Font:** ui-monospace (with JetBrains Mono, Cascadia Code, Menlo, Consolas)

**Character:** native and unfussy. The system font keeps the tool local and instant (no font load
on an offline app); all personality comes from the monospace numerics: "OS-native chrome,
instrument-grade readouts."

### Hierarchy
- **Headline** (600, 17px, 1.5 line-height, 0.2px tracking): the app title only.
- **Body** (400, 14px, 1.5): all editable content, transcript text, controls.
- **Label** (600, 13px, uppercase, 0.6px tracking, muted): panel section headers ("PROGRESS",
  "MERGE OPTIONS") and the Export pop-up's "EXPORT" heading. A 12px muted variant for field captions.
- **Help line** (400, 11px, muted, one line): short help under a field's box, used only for the
  merge thresholds (Transcribe & Merge and Batch) and the Export limits (Chars/line, Max lines,
  Min dur, Pad). The field keeps its hover text.
- **Mono** (400, 12px): every numeric readout: timecodes (HH:MM:SS.ss), durations, percentages,
  region counts, ruler ticks. Tabular figures, column-aligned.

### Named Rules
**The Readout Rule.** Any value that is a measurement — time, duration, percent, count — is set in
mono with tabular numerics so digits align in a column. Words stay in the system sans; numbers
become readouts. Never set a measurement in the proportional body face.

**The Quiet Title Rule.** No oversized H1. The app title is 17px, and nothing else is larger except
exactly two things: the start-screen titles (20px, 600) and the progress percent readout (26px, 700,
mono). Control hierarchy with weight, color, and tonal surface, never with a giant hero heading.

## 4. Elevation

Depth comes from **tonal layering**: base #0e1014 → panel #1c1f26 → raised #232732, each one step
lighter, plus 1px hairline borders (#2e3340). There is no shadow vocabulary. The only "glow" is a
3px soft ring on the **active** progress stage dot (`rgba(91,157,255,.2)`), a state signal that
disappears when the stage completes.

### Named Rules
**The Flat-Bench Rule.** Surfaces are flat. If something needs to stand out, raise it one tonal step
or give it a hairline border — do not add a shadow. If a panel looks like it's floating, the design
is wrong.

## 5. Components

### Buttons
- **Shape:** 6px radius, compact 6px/9px padding.
- **Primary:** signal-blue fill (#5b9dff), near-black text (#0b1220), weight 600. Once per panel
  (Run, Export, Transcribe). Disabled drops to 50% opacity with `not-allowed`.
- **Ghost:** raised-surface fill (#232732), hairline border, primary text: every secondary action.
  Icon-only ghost buttons (play, close, reorder) center a 15px SVG with 6px padding.
- **Danger:** a ghost button for actions that delete something (Clear cache, Remove speaker, Remove
  line, Remove project, Remove file, Remove model). At rest a faint red tint (fill ~5% and border
  ~25% of conflict red, primary text); on hover the border and text turn conflict red and the fill
  rises to ~16%. Never competes with the blue primary.
- **Hover/Focus:** subtle. The shutdown button and danger buttons shift to conflict red on hover.

- **Start over:** a ghost button at the right end of the first panel's heading on Batch, Transcribe &
  Merge and Label Track (`.panel-head`). It empties the tab back to its start screen.

### Chips
- **Style:** 10px text, pill (10px radius), background ~20% of the hue with the hue as text. One
  chip per flag; read-only meaning markers, not filters.
- **Flags:** overlap → amber, backchannel → blue, bleed_suspected → red, edited/preferred → green,
  no timing → muted grey.
- **Not a chip:** `unsafe_cut_start` / `unsafe_cut_end` (a cut at that end lands inside sound) are on
  a quarter to a third of a real recording's lines, so they get no chip and no row tint: a 5px muted
  grey dot in the corner of that line's Start or End box, explained by the box's hover text.
- **Log rows** (the Log tab): a warning's whole row has a faint amber tint (10%), an error's a faint red
  one (14%), and the level's word (WARNING, ERROR) is bold in that hue, so color is never the only sign.
  Both deepen on hover (18%, 22%). Other rows have no tint of their own. No left border.
- **Line edges** (the editor's waveform, "Show line edges", off by default): 1px muted lines at a
  line's start and end, each with a 3px arm pointing into the line; a dashed muted line at its safe
  cut time where that lies 2px or more away (the arm reaches out to it); the same 5px muted dot, just
  inside the edge, for an end that can't be cut in silence; a 3px muted bar along the foot where the
  line runs. The line being edited or played is drawn on top in signal blue. No speaker hues and no
  amber. Zoomed out, where edges would average under 8px apart, only the bars show.
- **Status chips** (Batch): running → blue, done → green, failed → red, queued and canceled → muted
  grey. A project that finished with failed or canceled files says how many are done ("1 of 3
  done"): red when one failed, grey when they were only canceled. From a row's cancel until it has
  really stopped, its chip reads "Canceling…", grey, and its own X is off. After Pause, a running
  row's chip reads "Pausing…" until the current track has finished, then "Paused", both grey; the
  row keeps its percentage.

### Cards / Containers
- **Panel** is the only container: 10px corners, panel surface (#1c1f26), 1px hairline, 16px
  padding, no shadow. It groups one logical step (Input, Merge options, Progress, Transcript).
- **Nesting is prohibited.** Source rows and lane wells inside a panel use the raised surface
  (#232732) and a hairline, never another bordered card.

### Inputs / Fields
- **Style:** raised surface (#232732), 1px hairline, 6px radius, 6px/9px padding. The caption sits
  *above* the input (12px muted label, 4px gap); a help line, where there is one, sits under the box,
  and a row with help lines aligns its boxes by the caption.
- **Numeric inputs** (timecodes, durations) use the mono stack.
- **Focus:** accent focus ring on every control.

### Navigation
- **Tabs** in the header: ghost pill buttons, muted at rest, raised surface + hairline + primary
  text when active. Six tabs (Batch, Transcribe & Merge, Label Track, Edit Transcript, Models, Log).
  No underline, no accent bar. A reload opens the tab that was open last (Batch at first).
- **Sub-tabs** (the Models tab's Speech / Word-timing / Benchmark), the one exception to "no accent
  bar": the panel's top row, in place of its heading. Plain muted text, the open one in primary text
  with a 2px signal-blue line under it, a hairline under the whole row. Speech and Word-timing show
  their counts after the name in muted text ("· 3 of 17 downloaded"); Benchmark shows its percentage
  the same way while it runs ("· 40%"). At 760px wide or narrower the two counts are hidden so each
  label stays on one line (they stay in the hover text and the screen-reader label); the Benchmark's
  percentage shows at every width. A reload opens the sub-tab that was open last (Speech at first).

### Confirm Box
- **Use:** every "are you sure?" question (Clear cache, Shutdown, Remove speaker, Detect again,
  Download all, a Label Track file change that would drop speaker labels, Start over, Load another,
  Transcribe again and Open in editor when something unsaved would go, speech detection that ends after the regions were changed,
  a rename that would join two speakers). Never the browser's own
  `alert`, `confirm` or `prompt`, which look foreign in a packaged window.
- **Style:** a modal on the panel surface (#1c1f26), 1px hairline, 10px corners, 18px/20px padding,
  about 420px wide, over a dimmed page. One sentence saying what will happen, then Cancel (ghost) and
  the action, right-aligned: the blue primary, or **Danger** when it deletes or throws work away.
- **Keyboard:** opens with the action focused, so Enter confirms (the speech detection question, and the join question for a
  name typed during a run, open by themselves, so they start on Cancel); Escape cancels; focus returns to
  the button that opened it.
- **Asking for a name** (Label Track's "+ Add speaker") is not a box: the button turns into an input
  with Add / Cancel buttons. Enter adds, Escape closes.

### Export Pop-up
- **Layout:** the confirm box's style, up to 1120px wide and one fixed height that fits a 1366x768
  window. Settings on the left in a label / control grid (labels muted), each row's note in 12px
  muted text; the preview takes the rest of the width. Each side scrolls on its own.
- **Preview:** one small tab per ticked format (muted text, the open one on the raised surface with a
  hairline, as the header tabs), a muted 12px "From 1:10 (lines 8-13)" line, then the sample in mono
  12px on the base surface, in a hairline box with 8px corners. While a new sample loads the old one
  stays, dimmed, so it never flickers.
- **Keyboard:** opens with Export focused; Escape is Back.

### Error Sentences
- **The rule:** every refusal or failure is one full sentence, "Couldn't <do what>: <reason>.", with
  a capital and a full stop, in conflict red at 12px, beside the control that was pressed: after the
  button in its row, or on a line under a list row that has no room beside its buttons. It stays
  until the next try or a tab switch; it never fades on a timer and never goes in a pop-up.
- **One exception, Clear cache:** the header has no room for the sentence, so the size under the
  button reads "couldn't clear" in conflict red and the sentence is the button's hover text.
- **Run endings and server states:**
  - A run the server lost: "The server no longer knows this run, probably because it restarted.
    Press … to run it again."
  - Progress that can't be fetched because the server isn't running: "The server isn't running:
    start it again. This page keeps waiting for it." in conflict red. A server that is only slow
    keeps the grey "working… waiting for the server".
  - Done: "Done in 8s · 2 tracks · English 97% sure" (green); canceled: "Canceled · …" (grey), on
    every tab.
  - Percentages say what they are: "English 97% sure" wherever Auto-detect's choice is shown (running
    lines, file rows, Done lines; a language chosen by hand shows no certainty), "45% transcribed"
    for a track's share done where a running line follows it (Transcribe & Merge, Label Track,
    Batch), and "45% done" leading a running Batch row's line.
  - The editor's waveform, while its overview can't be fetched, says so in the middle of its empty
    box in the same words (the red server line, or "Couldn't draw the waveform: <reason>." when the
    server refuses) and asks again by itself and whenever it is zoomed or scrolled. Label Track's
    stacked track rows say the same in the middle of each row, in 11px, and ask again by themselves.
- **Not errors:** progress notes ("Scanning folder…", "Pausing… (finishing the current track)")
  stay muted grey.

### Signature Component — Split-Lane / Waveform (Label Track)
A WaveSurfer waveform (180px) over a stacked **split-lane** view: one row per speaker, each lane a
dark well (#0e1014) with a center gridline, regions drawn as mini-waveform canvases tinted with the
speaker color. Above the lanes, a **time ruler** with snapped m:ss ticks. Each lane label is sticky
and carries a color **swatch + name + region count**. It runs full-bleed wide.

## 6. Do's and Don'ts

### Do:
- **Do** keep color meaningful: signal blue for action/live, amber=overlap or needs your attention,
  red=bleed/error/delete, green=done, grey=canceled or no verdict. The Label Track speaker hues are
  the one exception. If a color doesn't carry one of those meanings, remove it.
- **Do** set every measurement (time, duration, percent, count) in the mono stack with tabular
  numerics, column-aligned.
- **Do** convey depth with tonal steps (base → panel → raised) and 1px hairlines.
- **Do** give width to waveforms, lanes, and the transcript table, not a marketing-page max-width.
- **Do** keep one signal-blue primary button per panel; everything else is a ghost button.
- **Do** carry a text label + region count alongside every speaker color swatch (colorblind-safe).
- **Do** put an accent focus ring on every interactive control, and honor `prefers-reduced-motion`.

### Don't:
- **Don't** ship the **generic AI/SaaS dashboard** look: no purple/blue gradients as decoration (the
  progress fill is flat signal blue and the header ends on the plain hairline), no hero-metric
  cards, no identical icon+heading card grids, no decorative glassmorphism.
- **Don't** look like a **bloated GUI toolkit** (Gradio / Streamlit / Electron / PyQt). Stay lean.
- **Don't** go **consumer-cute**: no mascots, no emoji (icons are inline SVG), no oversized friendly
  onboarding.
- **Don't** build **cluttered enterprise** panels: no boxes inside boxes, no nested cards, no gray
  Bootstrap soup.
- **Don't** use `#000` or `#fff`; every neutral is tinted toward the blue hue.
- **Don't** add drop shadows to convey elevation; raise a tonal step or add a hairline instead.
- **Don't** use a colored side-stripe (`box-shadow: inset 3px 0 0`, `border-left > 1px`) as a row
  accent.
- **Don't** introduce a web/display font: it breaks the offline-instant feel for zero gain.
