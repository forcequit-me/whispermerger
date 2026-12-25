// v2 single-track labeling (Phase B + multi-file sequencing). ESM module.
// Multiple files are concatenated server-side into one combined waveform whose timeline is
// already the sequenced one, so labeling/transcription reuse the single-file flow.
// Calls window.renderEditor (app.js) to show the transcript.
import WaveSurfer from "./vendor/wavesurfer.esm.js";
import RegionsPlugin from "./vendor/regions.esm.js";

const $ = (s) => document.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  for (const k of kids) n.append(k);
  return n;
};
// The busy line above the waveform: busy("Detecting speech") slides; busy("Loading", 40) shows 40%;
// busy(null) hides it.
function busy(msg, pct) {
  const b = $("#label-busy");
  if (msg == null) { b.style.display = "none"; return; }
  b.style.display = "";
  b.querySelector("span").textContent = pct == null ? `${msg}…` : `${msg} · ${Math.round(pct)}%`;
  const fill = b.querySelector(".bar > div");
  fill.classList.toggle("indeterminate", pct == null);
  fill.style.width = pct == null ? "" : `${pct}%`;
}

// Swap the Label play/pause button glyph (uses app.js's shared SVG icon set).
function setPlayIcon(name) {
  const b = $("#label-play");
  if (b && window.uiIcon) b.replaceChildren(window.uiIcon(name));
}

// Speaker colours: blue, then muted hues kept away from the done-green, overlap-amber and error-red
// (DESIGN.md, "The Speaker Hues exception").
const PALETTE = ["#5b9dff", "#f0bed2", "#38c6ea", "#aa78b4", "#2a98b8", "#aaa0fa", "#aad2fa", "#f0aafa"];
const UNASSIGNED = "rgba(150,160,175,0.25)";
const BOUNDARY = "rgba(230,233,239,0.9)";
const alpha = (hex) => hex + "66";

const files = [];            // [{file_id, track_index, filename, duration, tracks, folder, path}]
const speakers = [];         // [{name, color}]
const assign = new Map();    // region.id -> speaker name
const boundaryIds = new Set();
let ws = null, regions = null, anchorId = null, splitView = false;
let decoded = null;          // { data: Float32Array, sr } — for drawing split-lane mini-waveforms
const selection = new Set();   // region ids currently selected (bulk-assignable)
let activeFileId = null, activeTrack = 0, activeDuration = 0, boundaries = [0];
// The recording on the waveform, as app.js's renewFile and withFiles take it: after a server restart
// its files are registered again and, when there are several, joined again (the same timeline).
const active = { get file_id() { return activeFileId; }, renew: renewActive };
let buildToken = 0;
let lastSpans = null;        // the last speech detection, so a Region pad change can re-pad it
let stackView = false;       // show the file's other tracks under the waveform
const stackPeaks = new Map(); // "file_id:track" -> peaks

$("#label-choose").onclick = addFiles;
$("#label-choose-more").onclick = addFiles;
$("#label-over").onclick = startOver;
// The first files are still being joined: there is no waveform, and so no regions, yet.
const JOINING = "the files are still being joined";
// Detection runs by itself when a recording loads; the button is the fallback to start over.
$("#label-vad").onclick = async () => {
  if (!regions) { setStatus(window.failText("detect speech", JOINING), true); return; }
  if (assign.size && !(await window.confirmBox("Detect speech again? This replaces the current regions and their speaker labels.", "Detect again", true))) return;
  runVad();
};
// Region pad applies straight away while nothing is labeled yet (no need to detect again).
$("#label-pad").onchange = () => { if (lastSpans && !assign.size) applySpans(lastSpans); };
$("#label-stack-btn").onclick = () => {
  stackView = !stackView;
  $("#label-stack-btn").setAttribute("aria-pressed", stackView);   // the name stays; it lights up when on
  renderStack();
};
$("#label-play").onclick = () => ws && ws.playPause();
$("#label-run").onclick = runTranscribe;
$("#label-view").onclick = () => {
  splitView = !splitView;
  $("#label-view").setAttribute("aria-pressed", splitView);
  renderLanes();
};
$("#label-dup").onclick = duplicateSelection;
// zoom is relative to "fit the whole file in view": slider=1 → entire waveform visible
// start-to-finish; higher → that many times zoomed in.
function fitPxPerSec() {
  const w = $("#waveform").clientWidth || 600;
  return w / (activeDuration || 1);
}
function applyZoom() {
  if (ws) try { ws.zoom(fitPxPerSec() * (+$("#label-zoom").value || 1)); } catch (_) {}
  renderLanes();   // lanes scale with the same zoom factor
  renderStack();
}
$("#label-zoom").oninput = applyZoom;
$("#label-vzoom").oninput = () => {
  if (ws) try { ws.setOptions({ barHeight: +$("#label-vzoom").value }); } catch (_) {}
  renderLanes();   // mini-waveforms use the same amplitude gain
  renderStack();
};

// Duplicate the selected region(s) as new unassigned regions on the same span — for talk-over,
// assign the copy to the other speaker so two speakers overlap on that range (PRD §11.4 / OQ-7).
function duplicateSelection() {
  if (!regions) return;
  const dups = [];
  for (const r of regions.getRegions()) {
    if (!selection.has(r.id) || boundaryIds.has(r.id)) continue;
    dups.push(regions.addRegion({ start: r.start, end: r.end, color: UNASSIGNED, drag: true, resize: true }));
  }
  if (!dups.length) { window.showError($("#label-dup"), window.failText("duplicate", "no region is selected")); return; }
  selection.clear();
  dups.forEach((d) => selection.add(d.id));
  anchorId = dups[dups.length - 1].id;
  highlight();   // re-renders lanes too
  setStatus("duplicated — now pick the other speaker");
}

document.addEventListener("keydown", (e) => {
  if (!$("#tab-label").classList.contains("active")) return;
  if (e.target.closest?.('textarea, select, input:not([type="range"], [type="checkbox"])')) return;   // a digit typed there is text
  if (/^[1-9]$/.test(e.key) && selection.size) {
    const sp = speakers[+e.key - 1];
    if (sp) assignSelectedTo(sp);
  }
});

// --- file list -------------------------------------------------------------------------

// Changing the files rebuilds the waveform, which loses the regions' speaker labels: ask first.
async function mayRebuild(action) {
  return !assign.size || window.confirmBox(`${action} rebuilds the waveform, which replaces the current regions and their speaker labels.`, "Rebuild", true);
}

// The labeled regions as the last finished run had them: while they are still the same, Start over
// doesn't ask about them.
let transcribed = "";
const untranscribed = () => assign.size && JSON.stringify(collectSpeakerRegions()) !== transcribed;

// Back to the empty start screen (see "start over" in app.js).
async function startOver() {
  const box = $("#editor-label");
  if (window.refusedByRun($("#label-input-panel .panel-head"), "#label-run", "#label-cancel")) return;
  if (!(await window.mayDrop("Start over?", "Start over",
    untranscribed() && "speaker labels that aren't transcribed yet", window.unexported(box)))) return;
  files.forEach((f) => release(f.file_id));
  files.length = speakers.length = 0;
  onWave = [];
  assign.clear(); boundaryIds.clear(); selection.clear();
  lastSpans = anchorId = decoded = null;
  transcribed = "";
  rebuild();                                           // no files: takes the waveform away
  regions = null;
  renderFiles(); renderSpeakers(); renderLanes();
  window.emptyEditor(box);
  setStatus("");
  $("#label-progress").classList.remove("show", "finished");
  $("#label-err").textContent = $("#label-files-err").textContent = "";
  $("#label-choose").focus();
}

async function addFiles() {
  // The start screen is hidden once a file is in, so a later picker's message goes in the Files panel.
  const err = files.length ? $("#label-files-err") : $("#label-err");
  $("#label-err").textContent = $("#label-files-err").textContent = "";
  if (!(await mayRebuild("Adding a file"))) return;
  let res;
  try { res = await fetch("/api/browse", { method: "POST" }); }
  catch { err.textContent = window.failText("open the file picker", "the server didn't answer"); return; }
  if (!res.ok) { err.textContent = window.failText("open the file picker", await window.errorText(res)); return; }
  const { items, refused } = window.withAudio(await res.json());
  err.textContent = refused;
  if (!items.length) return;
  for (const it of items) {
    files.push({ file_id: it.file_id, track_index: 0, filename: it.source.filename,
                 duration: it.source.duration, tracks: it.source.tracks, folder: it.folder, path: it.path });
  }
  renderFiles();
  rebuild();
}

function renderFiles() {
  const has = files.length > 0;                      // empty → entry hero; loaded → files panel + waveform
  $("#label-entry").style.display = has ? "none" : "";
  $("#label-input-panel").style.display = has ? "" : "none";
  const root = $("#label-files");
  root.innerHTML = "";
  files.forEach((f, i) => {
    const swap = async (a, b) => {
      if (!(await mayRebuild("Moving a file"))) return;
      [files[a], files[b]] = [files[b], files[a]]; renderFiles(); rebuild();
    };
    const up = el("button", { className: "ghost icon-only", title: "Move earlier" }, window.uiIcon("up"));
    up.onclick = () => { if (i > 0) swap(i, i - 1); };
    const down = el("button", { className: "ghost icon-only", title: "Move later" }, window.uiIcon("down"));
    down.onclick = () => { if (i < files.length - 1) swap(i, i + 1); };
    const rm = el("button", { className: "ghost icon-only danger", title: "Remove" }, window.uiIcon("close"));
    rm.onclick = async () => {
      if (files.length === 1) { startOver(); return; }
      if (!(await mayRebuild("Removing a file"))) return;
      release(f.file_id); files.splice(i, 1); renderFiles(); rebuild();
    };

    const row = el("div", { className: "track-row" },
      el("span", { className: "ti", textContent: `${i + 1}.` }),
      el("span", { textContent: f.filename, style: "flex:1" }),
      el("span", { className: "dur muted", textContent: window.fmtElapsed(f.duration) }));
    if (f.tracks.length > 1) {
      const sel = el("select");
      f.tracks.forEach((t) => sel.append(el("option", { value: t.track_index, textContent: `track ${t.track_index + 1}` })));
      sel.value = f.track_index;
      sel.onchange = async () => {
        if (!(await mayRebuild("Choosing another track"))) { sel.value = f.track_index; return; }
        f.track_index = +sel.value; rebuild();
      };
      row.append(sel);
    }
    row.append(up, down, rm);
    root.append(row);
  });
  $("#label-work").style.display = files.length ? "" : "none";
  renderStack();
}

// --- build / load the (combined) waveform ----------------------------------------------

// Disk cleanup follows the file list: a file's full-track audio is deleted when it's removed,
// and a combined recording when a different one (or a single file) replaces it on screen.
// ponytail: a combine superseded mid-flight is left for the restart wipe; rare and harmless.
const release = (id) => fetch(`/api/release/${id}`, { method: "POST" }).catch(() => {});
let shownCombined = null;   // file_id of the combined recording on screen, if any
// The files on the waveform and their tracks: a refused join puts the list back to these, so the
// list never shows a file the waveform doesn't have.
let onWave = [];

function showCombined(id) {
  if (shownCombined && shownCombined !== id) release(shownCombined);
  shownCombined = id;
}

// Joins the files into one recording on the server: its { file_id, duration, boundaries }. A file the
// server no longer knows (it restarted) is registered again first. Throws the reason it can't.
async function combine(list) {
  let res;
  try {
    res = await window.withFiles(list.map((w) => w.f), () => fetch("/api/combine", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ files: list.map((w) => ({ file_id: w.f.file_id, track_index: w.track_index })) }),
    }));
  } catch (e) { throw new window.Refusal(window.failReason(e)); }
  if (!res.ok) throw new window.Refusal(await window.errorText(res));
  return res.json();
}

// After a server restart: the waveform's files registered again by their paths, and joined again
// when there are several, so detection and runs carry on with the regions and labels as they are.
async function renewActive() {
  const wave = onWave;
  if (wave.length === 1) {
    await window.renewFile(wave[0].f);
    if (wave === onWave) activeFileId = wave[0].f.file_id;
    return;
  }
  const r = await combine(wave);
  if (wave !== onWave) return;                     // the waveform was rebuilt meanwhile
  activeFileId = r.file_id;
  showCombined(r.file_id);
}

// The recording on the waveform now, as a run and its transcript keep it: the waveform may show another
// one later. After a server restart, or once the joined files were released, its own files are registered
// and joined again.
function recording() {
  const wave = onWave, track = activeTrack;
  const rec = { file_id: activeFileId, duration: activeDuration, folder: wave[0].f.folder || "",
    // Every speaker here was labeled on the one track, so per-line playback plays that stream (not a
    // downmix). Proxy answers any name, so a global rename can't break the lookup.
    trackOf: new Proxy({}, { get: () => track }),
    renew: async () => {
      if (wave === onWave) await window.renewFile(active);
      if (wave === onWave) rec.file_id = activeFileId;
      else if (wave.length > 1) rec.file_id = (await combine(wave)).file_id;
      else { await window.renewFile(wave[0].f); rec.file_id = wave[0].f.file_id; }
    } };
  return rec;
}

async function rebuild() {
  const token = ++buildToken;
  if (!files.length) { showCombined(null); busy(null); if (ws) { ws.destroy(); ws = null; } return; }

  let fid, track, dur, bounds;
  if (files.length === 1) {
    ({ file_id: fid, track_index: track, duration: dur } = files[0]);
    bounds = [0];
  } else {
    busy("Combining files");                           // the status line stays: a refused join changes nothing
    let r, why = "";
    try { r = await combine(files.map((f) => ({ f, track_index: f.track_index }))); } catch (e) { why = e.message; }
    if (why) {
      if (token !== buildToken) return;                // a newer change is being built
      busy(null);
      const added = files.filter((f) => !onWave.some((w) => w.f === f));
      added.forEach((f) => release(f.file_id));
      files.splice(0, files.length, ...onWave.map((w) => Object.assign(w.f, { track_index: w.track_index })));
      renderFiles();
      const what = added.length ? `add ${added.map((f) => f.filename).join(", ")}` : "join the files";
      (files.length ? $("#label-files-err") : $("#label-err")).textContent = window.failText(what, why);
      return;
    }
    if (token !== buildToken) return;  // a newer change superseded this build
    fid = r.file_id; track = 0; dur = r.duration; bounds = r.boundaries;
    setStatus("");
  }
  if (token !== buildToken) return;
  if (ws) { ws.destroy(); ws = null; }   // stop streaming the old audio before it's released
  showCombined(files.length > 1 ? fid : null);
  onWave = files.map((f) => ({ f, track_index: f.track_index }));
  $("#label-files-err").textContent = "";
  activeFileId = fid; activeTrack = track; activeDuration = dur; boundaries = bounds;
  initWave(fid, track);
}

function initWave(fid, track) {
  if (ws) { ws.destroy(); ws = null; }
  lastSpans = null;
  assign.clear();
  boundaryIds.clear();
  selection.clear();
  anchorId = null;
  decoded = null;
  // A new waveform: an earlier run's line (done, canceled, a failure) no longer belongs to it.
  if (!$("#label-run").disabled) $("#label-progress").classList.remove("show", "finished");
  setPlayIcon("play");                 // fresh waveform starts paused
  ws = WaveSurfer.create({
    container: "#waveform", height: 180,
    waveColor: "#566", progressColor: "#5b9dff", cursorColor: "#e6e9ef",
    barHeight: +$("#label-vzoom").value || 1,
    url: `/api/track-audio/${fid}/${track}`,
  });
  regions = ws.registerPlugin(RegionsPlugin.create());
  ws.on("decode", () => { regions.enableDragSelection({ color: UNASSIGNED }); captureDecoded(); });
  // The server extracts the whole track before the first byte arrives (slow on big files), then
  // the browser downloads and decodes it.
  busy("Reading the track's audio");
  ws.on("loading", (pct) => busy("Loading the waveform", pct));
  ws.on("decode", () => busy("Drawing the waveform"));
  // The audio can't load. Once: the server may have restarted and forgotten the file, so register
  // it again and load once more.
  let retried = false;
  const shown = ws;
  ws.on("error", async (e) => {
    if (shown !== ws) return;                          // taken away while it was loading: its download was stopped
    let why = e && e.message || e;
    if (!retried) {
      retried = true;
      try {
        await window.renewFile(active);
        if (shown === ws) ws.load(`/api/track-audio/${activeFileId}/${track}`);
        return;
      } catch (er) { why = window.failReason(er); }
    } else why = await window.audioRefusal(`/api/track-audio/${activeFileId}/${track}`) || why;
    if (shown !== ws) return;                        // another waveform meanwhile
    busy(null); $("#label-files-err").textContent = window.failText("load the audio", why);
  });
  ws.on("ready", () => { captureDecoded(); applyZoom(); runVad(); });   // fit whole file, then auto-detect speech
  ws.on("scroll", (_s, _e, left) => { $("#label-stack").scrollLeft = left; drawStack(); });   // stacked tracks follow
  ws.on("scroll", syncView);                // the ruler and the lanes follow too
  ws.on("zoom", syncView);
  ws.on("redrawcomplete", syncView);
  // Spacebar transport + button glyph both reflect the real play state.
  ws.on("play", () => {
    setPlayIcon("pause");
    window.wmTransport && window.wmTransport.set({ toggle: () => ws && ws.playPause() });
  });
  ws.on("pause", () => setPlayIcon("play"));
  ws.on("finish", () => setPlayIcon("play"));
  regions.on("region-created", (r) => { if (!assign.has(r.id) && !boundaryIds.has(r.id)) { r.setOptions({ color: UNASSIGNED }); renderLanes(); } });
  regions.on("region-updated", () => renderLanes());
  regions.on("region-clicked", (r, e) => {
    if (boundaryIds.has(r.id)) return;   // ignore file-join markers
    e.stopPropagation();
    if (e.shiftKey && anchorId) {
      selectRange(anchorId, r.id);       // shift-click: select the whole run
    } else if (e.ctrlKey || e.metaKey) {
      selection.has(r.id) ? selection.delete(r.id) : selection.add(r.id);  // toggle one
      anchorId = r.id;
    } else {
      selection.clear(); selection.add(r.id); anchorId = r.id; r.play();   // single
    }
    highlight();
  });
}

function speechRegions() {
  return regions.getRegions().filter((r) => !boundaryIds.has(r.id)).sort((a, b) => a.start - b.start);
}

function selectRange(aId, bId) {
  const list = speechRegions();
  const ia = list.findIndex((r) => r.id === aId);
  const ib = list.findIndex((r) => r.id === bId);
  if (ia < 0 || ib < 0) return;
  for (let i = Math.min(ia, ib); i <= Math.max(ia, ib); i++) selection.add(list[i].id);
}

function drawBoundaries() {
  boundaries.slice(1).forEach((b, i) => {
    const m = regions.addRegion({ start: b, end: b, color: BOUNDARY, drag: false, resize: false,   // one line: a marker has no width
                                  content: el("div", { textContent: `file ${i + 2}`, style: "padding:0.2em; white-space:nowrap" }) });
    boundaryIds.add(m.id);
  });
}

function highlight() {
  window.showError($("#label-dup"), "");
  for (const x of regions.getRegions()) {
    if (x.element) x.element.style.outline = selection.has(x.id) ? "2px solid #e6e9ef" : "none";
  }
  renderLanes();
}

function captureDecoded() {
  try {
    const b = ws && ws.getDecodedData();
    if (b) { decoded = { data: b.getChannelData(0), sr: b.sampleRate }; renderLanes(); }
  } catch (_) { /* not decoded yet */ }
}

// The main waveform's time axis on screen: the page x of time 0 and pixels per second, read from
// the waveform itself (regions sit at a share of its full scroll width), so anything drawn with
// it lines up with the waveform at any zoom, scroll position, padding or screen scaling.
function waveAxis() {
  const r = ws.getWrapper().getBoundingClientRect(), dur = ws.getDuration() || activeDuration || 1;
  return { x0: r.left, pps: r.width / dur, dur };
}

// Redraw what follows the waveform's view (the ruler, the lane blocks), once per frame at most.
let viewRaf = 0;
function syncView() {
  if (viewRaf) return;
  viewRaf = requestAnimationFrame(() => {
    viewRaf = 0;
    if (!ws) return;
    drawWaveRuler($("#label-ruler"));
    if (splitView && laneRows.length) {
      drawWaveRuler($("#label-lanes .lane-ruler-canvas"));
      positionLanes();
    }
  });
}

// A time ruler canvas showing the stretch of time that sits above or below it on the waveform.
function drawWaveRuler(canvas) {
  if (!canvas || !ws) return;
  const { x0, pps, dur } = waveAxis(), c = canvas.getBoundingClientRect();
  window.drawTimeRuler(canvas, (c.left - x0) / pps, (c.right - x0) / pps, dur);
}

// Draw one region's visible slice (from..to seconds) of the decoded audio into its lane canvas
// (max-abs envelope, same amplitude gain as the vertical-zoom slider). Falls back to a flat tint
// until audio is decoded.
function drawRegionWave({ canvas, from, to, un, color }) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (!w || !h) return;
  canvas.width = w; canvas.height = h;
  if (!decoded) return;
  const ctx = canvas.getContext("2d");
  const { data, sr } = decoded;
  const i0 = Math.max(0, Math.floor(from * sr)), i1 = Math.min(data.length, Math.ceil(to * sr));
  if (i1 <= i0) return;
  const gain = +($("#label-vzoom").value) || 1;
  ctx.fillStyle = un ? "rgba(230,233,239,0.6)" : color;
  const per = (i1 - i0) / w;
  const stride = Math.max(1, Math.floor(per / 64));   // long views: sample each column, keep scrolling smooth
  for (let x = 0; x < w; x++) {
    let mx = 0;
    const s = i0 + Math.floor(x * per), e = Math.max(s + 1, i0 + Math.floor((x + 1) * per));
    for (let j = s; j < e; j += stride) { const a = Math.abs(data[j]); if (a > mx) mx = a; }
    const ph = Math.min(h, Math.max(1, mx * h * gain));
    ctx.fillRect(x, (h - ph) / 2, 1, ph);
  }
}

// Split-lane view: one row per speaker (+ unassigned) under the waveform. Each lane spans the
// waveform's own width and shows the same stretch of time, so a region sits at the same place in
// its lane as on the waveform and moves with it on zoom and scroll; the lane's name sits above its
// left end, so it covers no region.
let laneRows = [];   // [{ track, regs, un, color }]
function renderLanes() {
  const root = $("#label-lanes");
  if (!root) return;
  laneRows = [];
  if (!splitView || !regions) { root.style.display = "none"; return; }
  root.style.display = "";
  root.innerHTML = "";
  root.append(el("canvas", { className: "lane-ruler-canvas", style: "display:block; width:100%; height:18px; margin-bottom:4px" }));
  const byName = new Map();
  const unassigned = [];
  for (const r of regions.getRegions()) {
    if (boundaryIds.has(r.id)) continue;
    const name = assign.get(r.id);
    if (name) { if (!byName.has(name)) byName.set(name, []); byName.get(name).push(r); }
    else unassigned.push(r);
  }
  const rows = speakers.map((s) => ({ name: s.name, color: s.color, regs: byName.get(s.name) || [] }));
  rows.push({ name: "(unassigned)", color: "#8a93a3", regs: unassigned, un: true });
  for (const row of rows) {
    // no side borders: the lane's inside is exactly as wide as the waveform's view
    const track = el("div", { className: "lane-track", style: "align-self:stretch; border-left:0; border-right:0; border-radius:0" });
    const label = el("div", { className: "lane-label" + (row.un ? " un" : ""),
      style: "height:18px; max-width:220px; border-radius:4px 4px 0 0" },
      el("span", { className: "lane-swatch", style: `background:${row.un ? UNASSIGNED : row.color}` }),
      el("span", { className: "lane-name", textContent: row.name, style: `color:${row.un ? "var(--muted)" : row.color}` }),
      el("span", { className: "lane-count", textContent: row.regs.length ? `${row.regs.length} region${row.regs.length === 1 ? "" : "s"}` : "" }));
    root.append(el("div", { className: "lane-row" }, label, track));
    laneRows.push({ track, regs: row.regs, un: row.un, color: row.color });
  }
  syncView();   // place and draw the blocks after layout
}

// Place each lane's blocks for the part of the file the waveform shows: a block covers its
// region's visible stretch, at the waveform's x for those times, and is cut at the view's edges.
function positionLanes() {
  const { x0, pps } = waveAxis();
  for (const row of laneRows) {
    const { track } = row;
    track.querySelectorAll(".lane-block").forEach((n) => n.remove());
    const left = track.getBoundingClientRect().left + track.clientLeft, w = track.clientWidth;
    for (const r of row.regs) {
      const a = x0 + r.start * pps - left, b = x0 + r.end * pps - left;
      if (b < 0 || a > w) continue;                        // off screen
      const L = Math.max(0, a), R = Math.min(w, b);
      const blk = el("canvas", { className: "lane-block", title: `${r.start.toFixed(2)}–${r.end.toFixed(2)}s` });
      blk.style.left = L + "px";
      blk.style.width = (R - L) + "px";
      blk.style.height = "calc(100% - 6px)";              // a canvas would otherwise keep its own 2:1 shape
      blk.style.background = row.un ? UNASSIGNED : alpha(row.color);
      blk.style.outline = selection.has(r.id) ? "2px solid #e6e9ef" : "none";
      blk.onclick = () => { selection.clear(); selection.add(r.id); anchorId = r.id; highlight(); r.play(); };
      track.append(blk);
      drawRegionWave({ canvas: blk, from: (L + left - x0) / pps, to: (R + left - x0) / pps,
                       un: row.un, color: row.un ? "#aab" : row.color });
    }
  }
}

// "All tracks": the file's other tracks as read-only waveforms under the main one, same width
// (fit width x zoom) and scroll, so you can see who's talking when. One multi-track file only;
// several files are combined into one track. Each row's canvas is only as wide as the view and
// redrawn as it scrolls: from whole-track peaks straight away, then from a sharper window around
// what's on screen once zoomed in past what those can show.
let stackToken = 0, stackW = 1, stackRows = [], stackFetching = false;
async function renderStack() {
  const root = $("#label-stack");
  const f = files.length === 1 && files[0].tracks.length > 1 ? files[0] : null;
  $("#label-stack-btn").style.display = f ? "" : "none";
  const token = ++stackToken;
  root.innerHTML = "";
  stackRows = [];
  if (!stackView || !f || !ws) { root.style.display = "none"; return; }
  root.style.display = "";
  stackW = Math.round(($("#waveform").clientWidth || 600) * (+$("#label-zoom").value || 1));
  const vw = root.clientWidth || 600;
  const inner = el("div", { style: `width:${stackW}px` });
  root.append(inner);
  for (const t of f.tracks) {
    if (t.track_index === activeTrack) continue;           // that one is the main waveform
    const canvas = el("canvas", { width: vw, height: 44, style: `display:block; width:${vw}px; height:44px` });
    // Until the row is drawn, its middle says why, as the editor's waveform does.
    const msg = el("div", { className: "muted stack-msg" });
    inner.append(el("div", { className: "stack-row" },
      el("span", { className: "stack-label", textContent: `track ${t.track_index + 1} · ${t.speaker}` }),
      el("div", { style: `position:sticky; left:0; flex:none; width:${vw}px` }, canvas, msg)));
    // The file's id is read at each request: it's a new one once registered again after a server restart.
    stackRows.push({ canvas, msg, key: `${f.file_id}:${t.track_index}`, f, refusals: 0,
                     url: () => `/api/peaks/${f.file_id}?track=${t.track_index}`, detail: null });
  }
  root.scrollLeft = ws.getScroll();
  for (const r of stackRows) if (!stackPeaks.has(r.key)) rowSays(r, "loading waveform…");
  for (const r of stackRows) {
    await loadRow(r, token);
    if (token !== stackToken) return;                        // re-rendered meanwhile
  }
  drawStack();
}

function rowSays(r, text, err = false) {
  r.msg.textContent = text; r.msg.classList.toggle("err", err); r.msg.style.display = text ? "" : "none";
}

// A row's whole-track peaks. While they can't be had, the row says why and asks again by itself:
// soon for a stopped or slow server, less and less often for one that refuses. It stops asking
// once the row has left the page (the stack was drawn again, closed, or another file loaded).
async function loadRow(r, token) {
  if (token !== stackToken || !r.canvas.isConnected) return;
  if (stackPeaks.has(r.key)) { rowSays(r, ""); return; }
  let peaks, why;
  try {
    const res = await window.withFiles([r.f], () => fetch(`${r.url()}&buckets=4000`));
    if (!res.ok) throw new window.Refusal(await window.errorText(res));
    peaks = (await res.json()).peaks;
  } catch (e) { why = e; }
  if (peaks) stackPeaks.set(r.key, peaks);
  if (token !== stackToken || !r.canvas.isConnected) return;
  if (peaks) { rowSays(r, ""); return; }
  const refused = why instanceof window.Refusal;
  rowSays(r, refused ? window.failText("draw the waveform", why.message) : window.waitingText(why, 0),
          refused || window.serverGone(why));
  setTimeout(async () => { await loadRow(r, token); if (stackPeaks.has(r.key)) drawStack(); },
             refused ? Math.min(30000, 2000 * 2 ** r.refusals++) : 1500);
}

// Redraw the stacked rows for the part of the file on screen.
function drawStack() {
  const root = $("#label-stack");
  if (!stackRows.length || !activeDuration) return;
  const vw = root.clientWidth, dur = activeDuration, gain = +$("#label-vzoom").value || 1;
  const from = root.scrollLeft / stackW * dur, to = (root.scrollLeft + vw) / stackW * dur;
  for (const r of stackRows) {
    const d = r.detail, all = stackPeaks.get(r.key);
    if (d && d.from <= from && d.to >= Math.min(to, dur)) drawPeaks(r.canvas, d.peaks, d.from, d.to, from, to, gain);
    else if (all) {
      drawPeaks(r.canvas, all, 0, dur, from, to, gain);
      if (all.length * (to - from) / dur < vw) fetchDetail(r, from, Math.min(to, dur), vw);   // too coarse here
    }
  }
}

// One sharper window (the view plus one view-width either side) at a time across all rows; when
// it lands, redraw, which fetches the next one if the view has moved or another row still needs it.
async function fetchDetail(r, from, to, vw) {
  if (stackFetching) return;
  stackFetching = true;
  const span = to - from, a = Math.max(0, from - span), b = Math.min(activeDuration, to + span);
  let ok = false;
  try {
    const n = Math.max(1, Math.round(vw * (b - a) / span));
    r.detail = { from: a, to: b, peaks: (await (await window.withFiles([r.f], () => fetch(`${r.url()}&buckets=${n}&start=${a}&end=${b}`))).json()).peaks };
    ok = true;
  } catch { /* keep the coarse drawing */ }
  stackFetching = false;
  if (ok) drawStack();
}

// --- speakers + assignment -------------------------------------------------------------

function renderSpeakers() {
  const root = $("#label-speakers");
  root.innerHTML = "";
  speakers.forEach((sp, i) => {
    const b = el("button", { className: "ghost icon-btn", title: `assign selected region (key ${i + 1})` },
      el("span", { className: "lane-swatch", style: `background:${sp.color}` }),
      el("span", { textContent: `${i + 1} ${sp.name}` }));
    b.onclick = () => assignSelectedTo(sp);
    root.append(b);
  });
  // "+ Add speaker" opens a name box in its place: Enter or Add adds the name, Escape or Cancel closes.
  const add = el("button", { className: "ghost", textContent: "+ Add speaker" });
  add.onclick = () => {
    const name = el("input", { placeholder: "speaker name", size: 14, title: "New speaker's name" });
    const ok = el("button", { className: "ghost", textContent: "Add" });
    const no = el("button", { className: "ghost", textContent: "Cancel" });
    const close = (keep) => {
      const n = name.value.trim();
      if (keep && n) speakers.push({ name: n, color: PALETTE[speakers.length % PALETTE.length] });
      renderSpeakers();
      if (keep && n) renderLanes();
      root.lastElementChild.focus();                   // back on "+ Add speaker"
    };
    name.onkeydown = (e) => {
      e.stopPropagation();                             // digits are typed here, not speaker keys
      // preventDefault: the key would otherwise press "+ Add speaker", focused by close(), again.
      if (e.key === "Enter") { e.preventDefault(); close(true); }
      else if (e.key === "Escape") { e.preventDefault(); close(false); }
    };
    ok.onclick = () => close(true);
    no.onclick = () => close(false);
    add.replaceWith(name, ok, no);
    name.focus();
  };
  root.append(add);
}
renderSpeakers();

function assignSelectedTo(sp) {
  if (!regions) return;                                // no waveform yet, so nothing is selected
  for (const r of regions.getRegions()) {
    if (!selection.has(r.id) || boundaryIds.has(r.id)) continue;
    assign.set(r.id, sp.name);
    r.setOptions({ color: alpha(sp.color) });
  }
  renderLanes();
  const list = speechRegions();
  setStatus(`${list.filter((r) => assign.has(r.id)).length} of ${list.length} regions assigned`);
}

// --- VAD + transcribe ------------------------------------------------------------------

// The status line beside Transcribe labeled regions; failed shows it in the error red.
function setStatus(msg, failed = false) {
  $("#label-status").textContent = msg;
  $("#label-status").classList.toggle("err", failed);
}

// failed: the run failed or was refused, so the sentence shows in the error red.
// frac null leaves the bar as it is. stepEnd: where the run's step ends while it runs, so the bar
// glides between figures (app.js glideBar); null holds it where it is. ended: the run was canceled,
// failed or lost: the bar shows the server's figure (with frac null it stops where it is).
function setLabelBar(frac, msg, failed = false, stepEnd = null, ended = false) {
  if (frac != null) {
    window.glideBar("label", frac, stepEnd, ended ? "end" : stepEnd == null ? "hold" : "run",
      (f, done) => window.drawBar($("#label-bar"), $("#label-pct"), f, done));
  } else if (ended) window.glideStop("label");
  $("#label-progress-msg").textContent = msg || "";
  $("#label-progress-msg").classList.toggle("err", failed);
}

// The regions as they were when the detection started, or was last applied.
let regionsWere = "";
const regionsNow = () => JSON.stringify([collectSpeakerRegions(), unassignedRegions()]);

async function runVad() {
  regionsWere = regionsNow();
  setStatus("");
  busy("Detecting speech");
  const wave = onWave, track = activeTrack;
  let res;
  try { res = await window.withFiles([active], () => fetch(`/api/vad/${activeFileId}/${track}`, { method: "POST" })); }
  catch (e) { busy(null); setStatus(window.failText("detect speech", window.failReason(e)) + " Press Detect again to retry.", true); return; }
  if (wave !== onWave || track !== activeTrack) return;   // user moved to another track meanwhile
  busy(null);
  if (!res.ok) {
    setStatus(window.failText("detect speech", await window.errorText(res)) + " Press Detect again to retry.", true);
    return;
  }
  const spans = await res.json();
  if (regionsNow() !== regionsWere) {
    const answer = window.mayDrop("Use the detected speech regions on Label Track?", "Use detected regions",
      "the current regions and their speaker labels, which changed while speech was being detected");
    // This box opens by itself, maybe under a key meant for the regions (Space plays): it starts on Cancel.
    [...document.querySelectorAll(".confirm-box [value=cancel]")].at(-1).focus();
    if (!(await answer) || wave !== onWave || track !== activeTrack) return;
  }
  lastSpans = spans;
  applySpans(spans);
}

// Speech regions from a detection, padded by Region pad, replacing what's on the waveform.
function applySpans(spans) {
  regions.clearRegions();
  assign.clear();
  boundaryIds.clear();
  selection.clear();
  anchorId = null;
  const pad = Math.max(0, +($("#label-pad").value) || 0);
  spans.forEach((s) => regions.addRegion({
    start: Math.max(0, s.start - pad), end: Math.min(activeDuration || s.end, s.end + pad),
    color: UNASSIGNED, drag: true, resize: true }));
  drawBoundaries();
  regionsWere = regionsNow();
  renderLanes();
  setStatus(`${spans.length} speech regions — assign each to a speaker`);
}

function collectSpeakerRegions() {
  const map = {};
  for (const r of regions.getRegions()) {
    if (boundaryIds.has(r.id)) continue;
    const name = assign.get(r.id);
    if (!name) continue;
    (map[name] ||= []).push([r.start, r.end]);
  }
  return map;
}

// Regions left without a speaker: a short pause with one of them in it still starts a new line.
const unassignedRegions = () => regions.getRegions()
  .filter((r) => !boundaryIds.has(r.id) && !assign.get(r.id)).map((r) => [r.start, r.end]);

async function runTranscribe() {
  if (!regions) { setStatus(window.failText("start the run", JOINING), true); return; }
  const map = collectSpeakerRegions(), wave = onWave;
  if (!Object.keys(map).length) { setStatus(window.failText("start the run", "no region is assigned to a speaker yet"), true); return; }
  if (!(await window.mayDrop("Transcribe again?", "Transcribe again", window.unexported($("#editor-label"), true)))) return;
  if (wave !== onWave) return;                         // other files joined meanwhile: these labels are gone
  const btn = $("#label-run");
  btn.disabled = true;
  setStatus("");                                       // the run's own line says how it goes
  $("#label-progress").classList.add("show");
  $("#label-progress").classList.remove("finished");
  setLabelBar(0, "starting…");
  const rec = recording();
  const body = { track_index: activeTrack, speakers: map, options: { detect_conflicts: true },
                 language: $("#label-language").value || null,
                 bridge_pauses: $("#label-bridge").checked, unassigned: unassignedRegions() };
  let res;
  try {
    // A recording the server no longer knows (it restarted) is registered again by its path first.
    res = await window.withFiles([rec], () => window.fetchTO("/api/diarize", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_id: rec.file_id, ...body }),
    }, 30000));
  } catch (e) { setLabelBar(0, window.failText("start the run", window.failReason(e)), true); btn.disabled = false; return; }
  if (!res.ok) { setLabelBar(0, window.failText("start the run", await window.errorText(res)), true); btn.disabled = false; return; }
  const { job_id, card_note } = await res.json();
  poll(job_id, btn, Object.keys(map).length, JSON.stringify(map), rec, card_note);
}

// speakerCount: how many speakers the run transcribes, for the finished line. ran: its regions (see
// `transcribed`). rec: its recording, which plays the transcript's lines. cardNote: see app.js showGpuNote.
function poll(jobId, btn, speakerCount, ran, rec, cardNote) {
  let fails = 0;
  const putBack = window.setAside($("#editor-label"));
  window.showGpuNote($("#label-gpu"), {});            // a new run: nothing found on the card yet
  // Pause/Cancel mirror the Transcribe tab (app.js pollJob); a pause acts at the next speaker boundary.
  const cancelBtn = $("#label-cancel"), pauseBtn = $("#label-pause");
  let paused = false;                                  // last-known server pause state
  cancelBtn.style.display = pauseBtn.style.display = "";
  cancelBtn.disabled = pauseBtn.disabled = false;
  cancelBtn.textContent = "Cancel"; pauseBtn.textContent = "Pause";
  // A refused Pause, Resume or Cancel: on a line under the bar and its buttons (no room beside them).
  const controlErr = (msg) => window.showError($("#label-progress .progress-line"), msg, "div");
  controlErr("");
  let canceling = false;                               // a cancel is under way: Pause is off too
  cancelBtn.onclick = async () => {
    canceling = pauseBtn.disabled = true;
    cancelBtn.disabled = true; cancelBtn.textContent = "Canceling…";
    if (!await window.sendControl(`/api/cancel/${jobId}`, "cancel", controlErr)) {
      canceling = pauseBtn.disabled = false;
      cancelBtn.disabled = false; cancelBtn.textContent = "Cancel";
    }
  };
  pauseBtn.onclick = async () => {
    pauseBtn.disabled = true;
    const action = paused ? "resume" : "pause";
    pauseBtn.textContent = paused ? "Resuming…" : "Pausing…";
    if (!await window.sendControl(`/api/${action}/${jobId}`, action, controlErr)) {
      pauseBtn.disabled = canceling; pauseBtn.textContent = paused ? "Resume" : "Pause";
    }
  };
  const finish = () => {
    btn.disabled = false;
    window.showError($("#label-input-panel .panel-head"), "", "div");   // Start over was refused for this run
    cancelBtn.style.display = pauseBtn.style.display = "none";
    putBack();
  };
  const tick = async () => {
    let p;
    try {
      const r = await window.fetchTO(`/api/progress/${jobId}`);
      if (r.status >= 400 && r.status < 500) {         // refused for good (the run is gone after a server restart)
        setLabelBar(null, "The server no longer knows this run, probably because it restarted. Press Transcribe labeled regions to run it again.", true, null, true);
        finish(); return;
      }
      if (!r.ok) throw new Error(await window.errorText(r));
      p = await r.json();
      fails = 0;
    } catch (e) {
      // No answer: the server is busy (the first run loads models) or not running. Keep asking, never freeze.
      $("#label-progress-msg").textContent = window.waitingText(e, ++fails);
      $("#label-progress-msg").classList.toggle("err", e?.name === "TypeError");   // not running (see app.js serverGone)
      setTimeout(tick, 1200); return;
    }
    paused = !!p.paused;
    pauseBtn.disabled = canceling;
    pauseBtn.textContent = paused ? "Resume" : "Pause";
    const msg = (p.paused && !p.gpu_freed) ? "Pausing… (finishing the current speaker)" : window.labelPercents(window.capFirst(p.message || p.status));
    setLabelBar(p.progress, msg + (p.elapsed && p.status !== "done" ? " · " + window.fmtElapsed(p.elapsed) : ""), false,
      p.status === "running" && !(p.paused && p.gpu_freed) && !p.question ? p.step_end : null);
    window.showQuestion($("#label-progress-msg"), p.question, `/api/answer/${jobId}`);
    window.showGpuNote($("#label-gpu"), p, cardNote);
    if (p.status === "done") {
      try {
        const rr = await window.fetchTO(`/api/result/${jobId}`);
        if (!rr.ok) {                                  // e.g. the server restarted and lost the job: say so, keep the panel closed
          setLabelBar(1, "The run is done, but the server no longer has its transcript, probably because it restarted. Press Transcribe labeled regions to run it again.", true);
          finish(); return;
        }
        const merged = await rr.json();
        $("#label-result-panel").style.display = "";
        window.exportFolder.set(merged, rec.folder);   // Export starts beside the (first) recording
        window.renderEditor($("#editor-label"), merged, rec);
        transcribed = ran;
        // One line, as on Transcribe & Merge: "Done in 8s · 2 speakers · English 97% sure" (what Auto-detect chose).
        setLabelBar(1, `${p.reused ? "Reused saved result" : `Done in ${window.fmtElapsed(p.elapsed)}`} · ${speakerCount} speaker${speakerCount === 1 ? "" : "s"}${p.language ? " · " + window.sayCertainty(p.language) : ""}`);
        $("#label-progress").classList.add("finished");
      } catch (e) { $("#label-result-panel").style.display = "none"; setLabelBar(1, window.failText("show the result", e.message), true); }
      finish();
      return;
    }
    if (p.status === "canceled") { setLabelBar(p.progress, window.capFirst(p.message || "canceled"), false, null, true); finish(); return; }
    if (p.status === "error") { setLabelBar(p.progress, window.failText("finish the run", p.error), true, null, true); finish(); return; }
    setTimeout(tick, 600);
  };
  tick();
}
