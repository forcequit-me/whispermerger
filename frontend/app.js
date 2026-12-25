"use strict";

// --- surface any uncaught JS error on the page (so it can be screenshotted, no DevTools) ---
function showFatal(msg) {
  let bar = document.getElementById("js-error-bar");
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "js-error-bar";
    bar.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:99999;background:#e0625e;" +
      "color:#0b1220;font:12px/1.4 ui-monospace,monospace;padding:10px 14px;white-space:pre-wrap;" +
      "max-height:45vh;overflow:auto;border-top:2px solid #0b1220";
    (document.body || document.documentElement).appendChild(bar);
  }
  bar.textContent = "⚠ JS error (please screenshot this):\n" + msg;
}
window.addEventListener("error", (e) => {
  const where = e.error && e.error.stack ? e.error.stack : `${e.filename}:${e.lineno}:${e.colno}`;
  showFatal((e.message || e.error) + "\n" + where);
});
window.addEventListener("unhandledrejection", (e) => {
  const r = e.reason || {};
  if (r.name === "AbortError") return;   // play() cut short by pause()/new clip: harmless
  showFatal("unhandled promise rejection: " + (r.message || r) + "\n" + (r.stack || ""));
});

// --- tiny helpers ----------------------------------------------------------------------
const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  for (const k of kids) n.append(k);
  return n;
};

// Each tab's settings survive a reload or restart (FR-UI-9), in this browser only: the fields below,
// Batch's merge + subtitle settings, each tab's Export panel, the folder last exported into and the
// tab that was open (and the Models page's sub-tab). Not files, names or zoom.
const storedSettings = () => { try { return JSON.parse(localStorage.getItem("wm-settings")) || {}; } catch { return {}; } };
const SAVED = storedSettings();
// Another browser tab of the app stores its settings in the same place, so a save changes there only what was
// changed in this one since its last save (savedWas). What the other tab changed shows here after a reload:
// a language or a limit must not change under a run being set up.
let savedWas = structuredClone(SAVED);
function saveSettings() {
  const isObject = (v) => !!v && typeof v === "object" && !Array.isArray(v);
  const carry = (was, now, stored) => {
    for (const k of new Set([...Object.keys(was), ...Object.keys(now)])) {
      if (isObject(now[k])) carry(isObject(was[k]) ? was[k] : {}, now[k], isObject(stored[k]) ? stored[k] : (stored[k] = {}));
      else if (JSON.stringify(was[k]) !== JSON.stringify(now[k])) stored[k] = now[k];   // undefined isn't written: removed
    }
    return stored;
  };
  try { localStorage.setItem("wm-settings", JSON.stringify(carry(savedWas, SAVED, storedSettings()))); } catch { return; }
  savedWas = structuredClone(SAVED);
}
for (const id of ["batch-language", "batch-perfile", "batch-word-timing", "opt-detect", "opt-word-timing", "opt-language",
                  "opt-backchannel", "opt-bc-words", "opt-overlap", "opt-bleed-win", "opt-bleed-sim", "opt-bleed-ratio",
                  "label-pad", "label-language", "label-bridge"]) {
  const n = $(`#${id}`), k = n.type === "checkbox" ? "checked" : "value";
  // The default is what index.html gives the field, read from its markup so that a value the browser might
  // put back by itself isn't taken for it. Only a value that differs from it is remembered.
  const def = n.options ? ([...n.options].find((o) => o.defaultSelected) || n.options[0]).value
    : k === "checked" ? n.defaultChecked : n.defaultValue;
  const isDefault = (v) => (n.type === "number" ? v !== "" && +v === +def : v === def);   // "2.0" is 2
  if (isDefault(SAVED[id])) { delete SAVED[id]; saveSettings(); }       // saved before: stop storing it
  if (SAVED[id] !== undefined) n[k] = SAVED[id];
  n.addEventListener("change", () => { if (isDefault(n[k])) delete SAVED[id]; else SAVED[id] = n[k]; saveSettings(); });
}

// Inline SVG icons — no emoji (Phosphor/Radix-style). currentColor inherits the button's color.
const ICONS = {
  play:  { fill: true, d: "M8 5v14l11-7z" },
  pause: { fill: true, d: "M7 5h3v14H7zM14 5h3v14h-3z" },
  close: { d: "M6 6l12 12M18 6 6 18" },
  up:    { d: "M6 14l6-6 6 6" },
  down:  { d: "M6 10l6 6 6-6" },
  warn:  { d: "M12 4l9 16H3zM12 10v4M12 17h.01" },
  plus:  { d: "M12 5v14M5 12h14" },
  trash: { d: "M4 7h16M9 7V5h6v2M6 7l1 13h10l1-13" },
};
function icon(name, size = 15) {
  const ns = "http://www.w3.org/2000/svg";
  const spec = ICONS[name];
  const s = document.createElementNS(ns, "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("width", size); s.setAttribute("height", size);
  s.setAttribute("aria-hidden", "true");
  if (spec.fill) s.setAttribute("fill", "currentColor");
  else Object.entries({ fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round" }).forEach(([k, v]) => s.setAttribute(k, v));
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", spec.d);
  s.append(p);
  return s;
}
function setIcon(node, name, size) { node.replaceChildren(icon(name, size)); }
window.uiIcon = icon;   // labeltrack.js (module) reuses these

// --- spacebar transport ----------------------------------------------------------------
// Tracks the single "currently active" player (an <Audio> or the WaveSurfer instance). The
// most recently played thing wins. Spacebar toggles it — unless focus is in a text field or
// on a button or a foldable heading, where space must keep its normal meaning.
const wmTransport = {
  active: null,
  set(player) { this.active = player; },
  toggle() { if (this.active) { this.active.toggle(); return true; } return false; },
};
window.wmTransport = wmTransport;                                  // labeltrack.js registers ws here
const htmlPlayer = (el) => ({ toggle: () => { el.paused ? el.play() : el.pause(); } });

document.addEventListener("keydown", (e) => {
  if (e.key !== " " && e.code !== "Space") return;
  const t = e.target, tag = (t.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || t.isContentEditable) return;
  if (tag === "button" || tag === "summary" || (t.getAttribute && t.getAttribute("role") === "button")) return;
  if (wmTransport.toggle()) e.preventDefault();                   // we handled it — don't scroll the page
});
const fmtTime = (s) => {
  s = Math.max(0, s || 0);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = (s % 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${sec.toFixed(2).padStart(5, "0")}`;
};
// The one way a duration reads on the page, shared with the label-track module via window:
// "42s" under a minute, "8m 12s" under an hour, "1h 05m 12s" from an hour (whole seconds).
function fmtElapsed(s) {
  s = Math.round(s || 0);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  if (h) return `${h}h ${String(m).padStart(2, "0")}m ${sec}s`;
  return m ? `${m}m ${sec}s` : `${s}s`;
}
window.fmtElapsed = fmtElapsed;

// fetch with an abort-timeout, so a wedged/slow request can never freeze a polling loop
// forever (the server goes briefly unresponsive while it loads models on the first run).
async function fetchTO(url, opts = {}, ms = 15000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms);
  try { return await fetch(url, { ...opts, signal: ctrl.signal }); }
  finally { clearTimeout(timer); }
}
window.fetchTO = fetchTO;   // labeltrack.js (module) reuses it

// The sentence a refused request gives (the server's {"detail": "..."}), else its raw text.
// A badly formed request (422) has a list in detail instead: each field and what is wrong with it.
async function errorText(r) {
  const text = await r.text();
  try {
    const d = JSON.parse(text).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d) && d.length) return "the request was not understood: " + d.map(({ loc, msg }) => {
      const field = loc.slice(["body", "query", "path"].includes(loc[0]) ? 1 : 0).join(".");
      return field ? `"${field}": ${msg}` : msg;
    }).join("; ");
  } catch {}
  return text || r.statusText;
}
window.errorText = errorText;   // labeltrack.js (module) reuses it

// Every refusal and failure reads as one sentence, "Couldn't <do what>: <reason>.", in the error
// red beside the control that was pressed, never in a browser pop-up.
function failText(what, reason) {
  reason = String(reason || "").trim().replace(/[.\s]+$/, "");
  return reason ? `Couldn't ${what}: ${reason}.` : `Couldn't ${what}.`;
}
window.failText = failText;
// Puts that sentence in the error line right after `node` (made the first time; a "div" goes on a
// line of its own), or empties it with "".
function showError(node, msg, tag = "span") {
  let n = node.nextElementSibling;
  if (!n || !n.classList.contains("err-beside")) {
    if (!msg) return;
    n = el(tag, { className: "err err-beside" });
    node.after(n);
  }
  n.textContent = msg;
}
window.showError = showError;
// Picked files with no audio in them (not a recording, or one ffprobe can't read) are refused, not
// added, as add_files refuses them. Returns the ones with audio, and the sentence naming the others
// ("" when there are none), for the error line beside the button that was pressed.
function withAudio(items) {
  const none = items.filter((it) => !it.source.tracks.length).map((it) => it.source.filename);
  const what = none.length === 1 ? "the file" : `${none.length} files`;
  return { items: items.filter((it) => it.source.tracks.length),
           refused: none.length ? failText(`add ${what}`, `no audio could be read from ${none.join(", ")}`) : "" };
}
window.withAudio = withAudio;
// Sends a run's Pause, Resume or Cancel. One the server refuses, or doesn't answer, says so
// ("Couldn't pause: unknown job.") through `show`; one that goes through empties that line.
// True when it went through.
async function sendControl(url, what, show) {
  let msg;
  try {
    const r = await fetchTO(url, { method: "POST" });
    msg = r.ok ? "" : failText(what, r.status === 404 ? LOST_RUN : await errorText(r));
  } catch (e) { msg = failText(what, noAnswer(e)); }
  show(msg);
  return !msg;
}
window.sendControl = sendControl;
// Why a run's own requests are refused once the server has started again (it keeps runs in memory).
const LOST_RUN = "the server no longer knows this run, probably because it restarted";

// A request that got no answer: the server is there but slow (fetchTO gave up waiting: an
// AbortError), or it isn't there at all (the connection is refused, and fetch fails with a TypeError).
const serverGone = (e) => e?.name === "TypeError";
window.serverGone = serverGone;
const noAnswer = (e) => (serverGone(e) ? "the server isn't running; start it again" : "the server didn't answer");
window.noAnswer = noAnswer;
// The progress line of a run while its progress doesn't come. The page keeps asking either way, so
// it goes on by itself once the server answers again. fails: how many requests in a row got nothing.
function waitingText(e, fails) {
  if (serverGone(e)) return "The server isn't running: start it again. This page keeps waiting for it.";
  return fails > 5 ? "still working… first-run model load can take a few minutes (server log: backend\\tmp\\server.log)"
    : "working… waiting for the server";
}
window.waitingText = waitingText;

// Files after a server restart. The server keeps the files it was given in memory only, so after a
// restart it refuses an id from before with a 404 that names it in this header. Everything on the
// page that holds an id (a holder: an object with file_id and the file's path, or its own renew()
// for a file made from others) registers the file again and asks once more, so the choices made for
// it (ticked tracks, speaker names, bleed) stay. A Refusal is a reason the user reads.
const UNKNOWN_FILE = "X-Unknown-File";
class Refusal extends Error {}
window.Refusal = Refusal;
const fileName = (h) => h.name || h.filename || h.source?.filename || "this file";
const failReason = (e) => (e instanceof Refusal ? e.message : noAnswer(e));
window.failReason = failReason;
// Why the server refuses the audio at `url`, "" when it doesn't: a player only says that it can't load.
async function audioRefusal(url) {
  try {
    const r = await fetch(url);
    if (!r.ok) return await errorText(r);
    r.body?.cancel();
    return "";
  } catch (e) { return noAnswer(e); }
}
window.audioRefusal = audioRefusal;
// The new id of the file at holder.path, registered again.
async function registerAgain(holder) {
  if (!holder.path) throw new Refusal(`the server no longer has ${fileName(holder)} open, probably because it restarted; add it again`);
  let r;
  try {
    r = await fetchTO("/api/add-path", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths: [holder.path] }) }, 60000);
  } catch (e) { throw new Refusal(noAnswer(e)); }
  if (r.status === 404) throw new Refusal(`${fileName(holder)} is no longer at ${holder.path}`);
  if (!r.ok) throw new Refusal(await errorText(r));
  return (await r.json())[0].file_id;
}
// Registers the holder's file again (once, however many ask at the same time); its file_id is then the new one.
function renewFile(holder) {
  return holder._renewing ||= (holder.renew ? holder.renew() : registerAgain(holder).then((id) => { holder.file_id = id; }))
    .finally(() => { holder._renewing = null; });
}
window.renewFile = renewFile;
// send(): a request built from the holders' current ids. Refused over a file the server no longer
// knows, that file is registered again and the request sent once more. Resolves to the last answer;
// throws a Refusal when a file can't be registered again, or what fetch throws.
async function withFiles(holders, send) {
  for (let tries = 0; ; tries++) {
    const r = await send();
    const id = r.status === 404 && r.headers.get(UNKNOWN_FILE);
    const h = id && holders.find((x) => x && x.file_id === id);
    if (!h || tries > 2 * holders.length) return r;
    await renewFile(h);
  }
}
window.withFiles = withFiles;
// A server message as a sentence start ("canceled · …" reads "Canceled · …"), the same on every tab.
const capFirst = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
window.capFirst = capFirst;

// The in-page confirm box, in the Export summary's style. Resolves true on `ok`, false on Cancel or
// Escape. Enter confirms (the box opens with `ok` focused) and focus goes back where it was.
// danger: the action deletes or throws work away, so `ok` has the delete buttons' look, not blue.
function confirmBox(text, ok, danger = false) {
  const back = document.activeElement;
  const dlg = el("dialog", { className: "export-summary confirm-box" },
    el("p", { className: "confirm-text", textContent: text }),
    el("form", { method: "dialog", className: "row" }, el("div", { className: "spacer" }),
      el("button", { className: "ghost", value: "cancel", textContent: "Cancel" }),
      el("button", { className: danger ? "ghost danger" : "primary", value: "ok", textContent: ok, autofocus: true })));
  document.body.append(dlg);
  return new Promise((resolve) => {
    dlg.onclose = () => {
      dlg.remove();
      if (back && back.isConnected) back.focus();
      resolve(dlg.returnValue === "ok");
    };
    dlg.showModal();
  });
}
window.confirmBox = confirmBox;

// --- start over ------------------------------------------------------------------------
// "Start over" on Batch, Transcribe & Merge and Label Track empties that tab back to its start screen, and
// so does taking its last project or file off. Nothing on disk is touched, and the settings stay. Edit
// Transcript has "Load another…" for it.
// While the tab's run is going it is refused, on a line under `head`: the run's Cancel is on the page.
function refusedByRun(head, runBtn, cancelBtn) {
  const going = $(runBtn).disabled || $(cancelBtn).style.display !== "none";
  showError(head, going ? failText("start over", "a run is in progress; cancel it or let it finish first") : "", "div");
  return going;
}
window.refusedByRun = refusedByRun;
// Asks first when that would lose work. lost: what would go, each "" when there is nothing to lose.
async function mayDrop(what, ok, ...lost) {
  lost = lost.filter(Boolean);
  return !lost.length || confirmBox(`${what} This removes ${lost.join(" and ")}.`, ok, true);
}
window.mayDrop = mayDrop;
// What an editor on the page holds that no file has, "" when nothing. box._saved: the transcript as it was
// when it was last exported, or opened from a file. changedOnly: a transcript that is still as it arrived
// (box._arrived) counts as nothing too.
function unexported(box, changedOnly = false) {
  if (!box._merged || box.closest(".panel").style.display === "none") return "";
  const now = JSON.stringify(box._merged);
  if (now === box._saved || (changedOnly && now === box._arrived)) return "";
  return box._saved || changedOnly ? "changes to the transcript that aren't exported yet" : "a transcript that isn't exported yet";
}
window.unexported = unexported;
// Takes an editor's transcript off the page, and stops what is playing.
function emptyEditor(box) {
  [previewAudio, currentAudio].forEach((a) => a?.pause());
  wmTransport.active = null;
  box.innerHTML = "";
  box._merged = box._preview = box._exported = box._exportCtl = box._saved = box._arrived = box._ran = box._drawEdges = null;
  box.closest(".panel").style.display = "none";
}
window.emptyEditor = emptyEditor;
// The server has accepted a run: the transcript of the one before goes out of sight, as it isn't this run's
// result. Returns what to call when the run ends: with no new transcript (canceled, failed, lost), the old
// one is back as it was, changes and all, under a line saying that it isn't this run's.
function setAside(box) {
  const panel = box.closest(".panel"), old = panel.style.display === "none" ? null : box._merged;
  const note = panel.querySelector(".earlier-run");
  panel.style.display = "none";
  note.hidden = true;
  return () => {
    if (!old || box._merged !== old) return;
    panel.style.display = "";
    note.hidden = false;
    growWaiting(panel);
  };
}
window.setAside = setAside;

// A run stopped to ask before a big word-timing download (Auto-detect chose a language outside
// "Languages I use"): show the question after `anchor`, with its three answers posted to `url`.
// `q` null takes it away. Built once per question, so a poll never swaps a button out mid-click.
function showQuestion(anchor, q, url) {
  let box = anchor.nextElementSibling;
  if (!box || !box.classList.contains("question")) {
    if (!q) return;
    box = el("div", { className: "question" });
    anchor.after(box);
  }
  const key = q ? JSON.stringify(q) : "";
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.innerHTML = "";
  box.style.display = q ? "" : "none";
  if (!q) return;
  const send = async (choice, language = null) => {
    box.querySelectorAll("button, select").forEach((n) => { n.disabled = true; });
    try {
      await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ choice, language }) });
    } catch {}
  };
  const pick = el("select", { title: "the language to use instead" },
    ...[...$("#opt-language").options].filter((o) => o.value)
      .map((o) => el("option", { value: o.value, textContent: o.textContent })));
  // start on the next most likely language the list offers, else English
  const next = (q.others || []).map((o) => o.language).find((c) => [...pick.options].some((o) => o.value === c));
  pick.value = next || "en";
  const btn = (textContent, title, onclick) => Object.assign(el("button", { className: "ghost", textContent, title }), { onclick });
  box.append(
    el("div", { className: "question-text", textContent: (q.item ? `${q.item}: ` : "") + q.text }),
    btn(`Download it (${fmtSize(q.size_mb)}) and continue`, "", () => send("download")),
    btn("Continue without word timing", "This file keeps line timings only; subtitle splits inside a long line are estimated", () => send("skip")),
    el("span", { className: "question-lang" },
      btn("Use this language instead:", "", () => send("language", pick.value)), pick));
}
window.showQuestion = showQuestion;   // labeltrack.js (module) reuses it

// --- shutdown --------------------------------------------------------------------------
// What stopping the server would cut off, as the lines the confirm box shows above its question; ""
// when nothing is in progress. Also "" when the server can't say within a second: Shutdown is never
// held up. Runs live only in the server's memory; each transcribed track is cached, a batch writes
// each transcript as it finishes, and a download keeps its partial file. A Label Track run gets no
// "kept for a retry": its regions and speaker labels are only on the page, and a finished speaker is
// reused only when exactly the same regions are marked again.
async function cutOffByShutdown() {
  try {
    const r = await fetch("/api/gpu", { signal: AbortSignal.timeout(1000) });
    if (!r.ok) return "";
    const { busy_with: runs, downloading } = await r.json();
    const of = (kind) => runs.filter((x) => x.kind === kind).length;
    const parts = [[of("transcription"), "transcription"], [of("label_track"), "Label Track run"],
      [of("batch"), "batch", "batches"], [of("benchmark"), "Benchmark"], [downloading.length, "download"]]
      .filter(([n]) => n).map(([n, one, many = `${one}s`]) => `${n} ${n === 1 ? one : many}`);
    if (!parts.length) return "";
    const one = downloading.length === 1;
    // A lone download is named as the Models tab names it (not by the server's id; left out while
    // the model list isn't in yet), with how far it got (not its speed or why it is retrying).
    if (one) parts[parts.length - 1] += ` (${[downloadNames[downloading[0].model],
      downloading[0].progress.split(" · ")[0]].filter(Boolean).join(", ")})`;
    const last = parts.pop();
    const lines = [`Not finished yet: ${parts.length ? `${parts.join(", ")} and ${last}` : last}.`];
    if (runs.length) lines.push(`The run${runs.length === 1 ? "" : "s"} will be lost and can't be resumed.`
      + (of("transcription") || of("batch") ? " Tracks already transcribed are kept for a retry." : "")
      + (of("batch") ? " Transcripts a batch has already written stay." : ""));
    if (downloading.length) lines.push(one
      ? "The download will stop, but what it has fetched is kept: downloading it again carries on from there."
      : "The downloads will stop, but what they have fetched is kept: downloading them again carries on from there.");
    return `${lines.join("\n")}\n\n`;
  } catch { return ""; }
}
// The changed transcripts that only the page has, as the line the confirm box shows for them; "" when none.
function changedTranscripts() {
  const tabs = [["#editor-transcribe", "Transcribe & Merge"], ["#editor-label", "Label Track"], ["#editor-edit", "Edit Transcript"]]
    .filter(([id]) => unexported($(id), true)).map(([, tab]) => tab);
  if (!tabs.length) return "";
  const last = tabs.pop();
  return (tabs.length ? `The transcripts in ${tabs.join(", ")} and ${last} have` : `The transcript in ${last} has`)
    + " changes that aren't exported yet. They will be lost.\n\n";
}
// Closing or reloading the page asks first when that would lose changes; the question is the browser's own.
// A Start or End time counts only once its box is left (retimed), so one still being typed is left here.
window.onbeforeunload = () => {
  if (document.activeElement?.matches(".tc input")) document.activeElement.blur();
  return changedTranscripts() || undefined;
};
let askingBeforeShutdown = false;   // a second click while the server is asked opens no second box
$("#shutdown-btn").onclick = async () => {
  if (askingBeforeShutdown) return;
  askingBeforeShutdown = true;
  const cutOff = await cutOffByShutdown();
  askingBeforeShutdown = false;
  if (!(await confirmBox(`${cutOff}${changedTranscripts()}Stop the WhisperMerger server?`, "Stop the server", true))) return;
  window.onbeforeunload = null;       // the box above has asked, and the editors go below
  try { await fetch("/api/shutdown", { method: "POST" }); } catch (_) { /* server is going down */ }
  document.body.innerHTML =
    '<div style="display:flex;height:100vh;align-items:center;justify-content:center;color:#8a93a3;font:15px sans-serif">' +
    "Server stopped — you can close this tab.</div>";
};

// --- clear cache -----------------------------------------------------------------------
// Wipes the WhisperX-output cache so the next run transcribes cold (e.g. to benchmark real
// GPU time). Confirm first — afterwards re-runs of the same files are no longer instant.
// The button shows the cache's size ("1.2 GB", "340 MB") and greys out when there's nothing to clear.
// A refused clear takes the size's place in red ("couldn't clear", the whole sentence on hover)
// until the next try or a tab switch, so the header never grows for it.
let cacheRefusal = "";
const cacheHint = $("#clear-cache-btn").title;   // the page's own hover text, for when there is no size
async function refreshCacheStats() {
  const btn = $("#clear-cache-btn"), stat = $("#cache-stat");
  try {
    const r = await fetch("/api/cache/stats");
    if (!r.ok) throw new Error();   // refused (e.g. shutting down): not a size, so don't say "empty"
    const s = await r.json();
    const size = s.bytes >= 1e9 ? `${(s.bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(s.bytes / 1e6))} MB`;
    stat.textContent = s.entries ? size : "empty";
    btn.disabled = !s.entries;
    btn.title = s.entries ? `Cached transcriptions: ${size}. `
      + "Delete them so the next run transcribes cold (for benchmarking)." : "Nothing cached";
  } catch { stat.textContent = ""; btn.disabled = false; btn.title = cacheHint; }
  stat.classList.toggle("refused", !!cacheRefusal);
  if (cacheRefusal) { stat.textContent = "couldn't clear"; btn.title = cacheRefusal; }
}
refreshCacheStats();

$("#clear-cache-btn").onclick = async (e) => {
  const btn = e.currentTarget;
  cacheRefusal = "";
  if (!(await confirmBox("Delete all cached transcriptions? The next run will transcribe from scratch.", "Clear cache", true))) return refreshCacheStats();
  const stat = $("#cache-stat");
  btn.disabled = true; stat.textContent = "clearing…"; stat.classList.remove("refused");
  let reason = "";
  try {
    const r = await fetch("/api/cache/clear", { method: "POST" });
    if (!r.ok) reason = await errorText(r);
  } catch (_) { reason = "the server didn't answer"; }
  cacheRefusal = reason ? failText("clear the cache", reason) : "";
  refreshCacheStats();
};
document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => { cacheRefusal = ""; }));

// --- tab switching ---------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  growWaiting($(`#tab-${name}`));
}
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.onclick = () => {
    const name = btn.dataset.tab;
    showTab(name);
    if (name === "batch") delete SAVED.tab; else SAVED.tab = name;   // Batch, the default, isn't stored
    saveSettings();
  };
});
// A reload opens the tab that was open last. Only the tab: files, transcripts and runs aren't kept.
if (document.getElementById(`tab-${SAVED.tab}`)) showTab(SAVED.tab);

// =======================================================================================
// Shared segment editor + export panel. Operates on `merged` (a {version,sources,segments})
// in place. Words ride underneath untouched; editing text flags the segment "edited".
// =======================================================================================
// Preview audio: jump-to-position via instant input-seek clips (works on huge files).
let previewAudio = null;
let previewBtn = null;   // the per-line ▶/⏸ button whose clip is currently loaded
// file: the editor's preview (a holder, see renewFile). say(msg): where a reason it can't play goes.
function playClip(file, start, dur, track, say) {
  if (previewAudio) previewAudio.pause();
  const url = () => `/api/clip/${file.file_id}?start=${start}&dur=${Math.max(2, Math.min(dur, 30))}`
    + (track != null ? `&track=${track}` : "");   // isolate one speaker's stream; omit → downmix
  const audio = previewAudio = new Audio(url());
  say?.("");
  // A clip that can't load: the server may have restarted and forgotten the file. Register it
  // again and play once more.
  audio.play().catch(async (e) => {
    if (e.name !== "NotSupportedError") return;
    const fail = (why) => { if (audio === previewAudio) { audio.pause(); say?.(failText("play", why)); } };   // paused: the next press tries again
    try { await renewFile(file); } catch (er) { fail(failReason(er)); return; }
    if (audio !== previewAudio) return;            // another clip was asked for meanwhile
    audio.src = url();
    audio.play().catch(async (e) => {
      if (e.name === "NotSupportedError") fail(await audioRefusal(url()));
    });
  });
  wmTransport.set(htmlPlayer(audio));
}

// Per-line preview button: ▶ plays this line's clip and flips to ⏸ while it's playing; click
// again to pause/resume. Only one clip plays at a time, so starting another line reverts the
// previous button to ▶. Icons follow the audio's real state, so spacebar stays in sync.
function toggleClip(btn, file, start, dur, track, say) {
  if (btn === previewBtn && previewAudio && !previewAudio.paused) { previewAudio.pause(); return; }
  playClip(file, start, dur, track, say);
  const audio = previewAudio;
  if (previewBtn && previewBtn !== btn) { setIcon(previewBtn, "play"); previewBtn.title = "Play from here"; }
  previewBtn = btn;
  const showPlay = () => { setIcon(btn, "play"); btn.title = "Play from here"; };
  const showPause = () => { setIcon(btn, "pause"); btn.title = "Pause"; };
  showPause();
  audio.onplay = () => { showPause(); wmTransport.set(htmlPlayer(audio)); };
  audio.onpause = showPlay;
  audio.onended = showPlay;
}
function fmtClock(s) {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

// Line -> audio-stream index, stamped once when a result loads. Playback follows the line, not
// the speaker name, so Rename globally or a per-line speaker edit keeps playing the right mic.
const segTrack = new WeakMap();
// Speaker -> audio-stream index, from the transcript's own record of its (one) file, so a line plays its
// own microphone.
const trackOf = (merged) => Object.fromEntries((((merged.sources || [])[0] || {}).tracks || [])
  .filter((t) => t.selected !== false).map((t) => [t.speaker, t.track_index]));

// The run's language_warning again, for a finished transcript, from its recorded languages and in the same words
// (of_transcript in language_check.py): `heard` is what a track sounded like where that isn't the language
// chosen for it. "" when there is none.
function heardWarning(merged) {
  const speaking = new Set(merged.segments.map((s) => s.speaker)), who = new Map();   // heard language -> its speakers
  let chosen = null;
  for (const t of merged.languages || []) {
    if (!t?.heard || !t.language || !speaking.has(t.speaker)) continue;
    chosen = chosen || t.language;
    const name = langName(t.heard);
    who.set(name, (who.get(name) || new Set()).add(t.speaker));
  }
  if (!chosen) return "";
  const list = (names) => {
    if (names.length > 3) names = [...names.slice(0, 2), `${names.length - 2} others`];
    return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
  };
  const sounds = speaking.size === 1 ? `This sounds like ${list([...who.keys()])}`
    : [...who].map(([name, set], k) => `${list([...set])}${k ? "" : set.size === 1 ? " sounds" : " sound"} like ${name}`).join(", ");
  return `${sounds}, but Language is set to ${{ "pt-PT": "Portuguese (Portugal)", "pt-BR": "Portuguese (Brazil)" }[chosen] || langName(chosen)}.`;
}

function renderEditor(container, merged, preview) {
  if (preview !== undefined) container._preview = preview;  // persist across re-renders
  preview = container._preview || null;
  if (preview?.trackOf) merged.segments.forEach((s) => {
    if (!segTrack.has(s)) segTrack.set(s, preview.trackOf[s.speaker]);
  });
  // Per-speaker export toggles, keyed to the loaded transcript: a new `merged` resets them,
  // in-place re-renders (same object) keep them.
  if (container._merged !== merged) { container._merged = merged; container._arrived = JSON.stringify(merged); container._saved = null; container._disabled = new Set(); setShow(container, ""); }
  container.innerHTML = "";
  const heard = heardWarning(merged);
  if (heard) container.append(el("div", { className: "warn heard-warning", textContent: heard }));
  container.append(buildToolbar(container, merged), buildSpeakerBar(container, merged),
    buildExportPanel(container, merged));
  if (preview) { container.append(buildPreviewBar(container, preview)); container.append(buildWaveform(container, preview)); }
  else container._drawEdges = null;
  const table = buildTable(container, merged, preview);
  container.append(table);
  requestAnimationFrame(() => autoGrow(...table.querySelectorAll("textarea")));   // size to initial content once in the DOM
  if (container._drawEdges) container._waveShown();
}

// Per-line ▶ on a multi-track file: false = that speaker's track only, true = all tracks mixed.
// Kept for the browser session.
let _lineAll = null;
function lineAllTracks() {
  if (_lineAll === null) {
    try { _lineAll = sessionStorage.getItem("wm-line-all") === "all"; } catch { _lineAll = false; }
  }
  return _lineAll;
}

// Time ruler: tick marks and time labels for the stretch from..to seconds that the canvas spans,
// spaced for the zoom: hundredths of a second zoomed far in, up to whole hours zoomed out. Each
// step has a number of quieter minor ticks between labels. dur picks h:mm:ss for files of an hour
// or more. Also used by Label Track (window.drawTimeRuler).
const RULER_STEPS = [[0.01, 5], [0.02, 4], [0.05, 5], [0.1, 5], [0.2, 4], [0.5, 5], [1, 5], [2, 4], [5, 5],
  [10, 5], [15, 3], [30, 3], [60, 4], [120, 4], [300, 5], [600, 5], [900, 3], [1800, 3], [3600, 4]];
function drawTimeRuler(canvas, from, to, dur) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h || !(to > from)) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 32000 / w);   // stay under the browser's canvas size limit
  canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const css = getComputedStyle(canvas), pps = w / (to - from);
  const [step, div] = RULER_STEPS.find(([s]) => s * pps >= 64) || [3600 * Math.ceil(64 / pps / 3600), 4];
  const dec = step < 0.1 ? 2 : step < 1 ? 1 : 0, hours = (dur || to) >= 3600;
  const label = (t) => {
    const whole = Math.floor(t + 1e-6), hh = Math.floor(whole / 3600), mm = Math.floor(whole % 3600 / 60);
    const ss = Math.max(0, t - hh * 3600 - mm * 60).toFixed(dec).padStart(dec ? 3 + dec : 2, "0");
    return hours ? `${hh}:${String(mm).padStart(2, "0")}:${ss}` : `${mm}:${ss}`;
  };
  ctx.font = `10px ${css.getPropertyValue("--mono") || "monospace"}`;
  ctx.textBaseline = "bottom";
  const end = Math.min(to, dur || to), minor = step / div;
  const x = (t) => Math.round((t - from) * pps) + 0.5;
  if (minor * pps >= 6) {
    ctx.fillStyle = css.getPropertyValue("--line") || "#2e3340";
    for (let k = Math.max(0, Math.ceil(from / minor)); k * minor <= end + 1e-9; k++) ctx.fillRect(x(k * minor) - 0.5, h - 3, 1, 3);
  }
  ctx.fillStyle = css.getPropertyValue("--muted") || "#9aa3b2";
  for (let k = Math.max(0, Math.floor(from / step)); k * step <= end + 1e-9; k++) {
    const t = k * step, tx = x(t);
    ctx.globalAlpha = 0.6; ctx.fillRect(tx - 0.5, h - 7, 1, 7);
    const text = label(t);
    ctx.globalAlpha = 1;
    if (tx + 3 >= 0 && tx + 3 + ctx.measureText(text).width <= w) ctx.fillText(text, tx + 3, h - 6);   // whole labels only
  }
}
window.drawTimeRuler = drawTimeRuler;

// "Show line edges" on the editor's waveform: off by default, kept for the browser session.
let _lineEdges = null;
function lineEdgesOn() {
  if (_lineEdges === null) {
    try { _lineEdges = sessionStorage.getItem("wm-line-edges") === "on"; } catch { _lineEdges = false; }
  }
  return _lineEdges;
}
// Line edges are drawn while the view gives them EDGE_ROOM px each on average; zoomed out further, the
// lines show only as bars along the foot. Even then, an edge closer than EDGE_GAP px to the last one
// drawn is left out.
const EDGE_ROOM = 8, EDGE_GAP = 4;

// Draw peaks covering pFrom..pTo seconds into the canvas for from..to seconds, one column per
// canvas pixel, mirrored around the middle. Also used by Label Track (window.drawPeaks).
function drawPeaks(canvas, peaks, pFrom, pTo, from, to, gain) {
  const ctx = canvas.getContext("2d"), w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#566";
  const per = peaks.length / ((pTo - pFrom) || 1);         // peaks per second
  const idx = (x) => Math.floor((from + (to - from) * x / w - pFrom) * per);
  for (let x = 0; x < w; x++) {
    const i0 = idx(x), i1 = Math.max(i0 + 1, idx(x + 1));
    if (i0 >= peaks.length || i1 <= 0) continue;           // past the end of the audio
    let p = 0;
    for (let i = Math.max(0, i0); i < Math.min(peaks.length, i1); i++) if (peaks[i] > p) p = peaks[i];
    const ph = Math.min(h, Math.max(1, p * h * 0.9 * gain));
    ctx.fillRect(x, (h - ph) / 2, 1, ph);
  }
}
window.drawPeaks = drawPeaks;

// Fully zoomed in, the editor's waveform shows this many px a second (a 0.2 s gap is 40 px).
const WAVE_MAX_PPS = 200;

// Lightweight canvas waveform fed by server-side peaks (/api/peaks). No full-audio download.
// Only the stretch in view is drawn, one column per screen pixel: from whole-file peaks at once,
// then from a sharper window around the view (down to about 5 ms a value) once zoomed in past
// what those show. A spacer as wide as the zoomed file carries the scrollbar. The zoom slider's
// steps multiply, from the whole file in view to WAVE_MAX_PPS, and keep the moment in the
// middle of the view where it was. Click to play from that point (input-seek clip).
// Its zoom, amp, scroll and peaks stay while the editor is drawn again for the same file.
function buildWaveform(container, preview) {
  // The same recording keeps its view, also once registered again after a server restart (see renewFile).
  if (container._wave?.of !== preview && container._wave?.file_id !== preview.file_id)
    container._wave = { zoom: 1, amp: 1, scroll: 0, over: null, detail: null, duration: 0 };
  const kept = Object.assign(container._wave, { of: preview, file_id: preview.file_id });
  const scroller = el("div", { style: "overflow-x:auto; background:var(--panel-2); border:1px solid var(--line); border-radius:8px" });
  const canvas = el("canvas", { style: "display:block; width:100%; height:120px; cursor:pointer" });
  const ruler = el("canvas", { style: "display:block; width:100%; height:18px" });
  // Line edges go on their own canvas, so the playhead's frames never redraw them.
  const overlay = el("canvas", { height: 120, style: "position:absolute; top:18px; left:0; height:120px; pointer-events:none; display:none" });
  // Until the waveform is drawn, the empty box says why in its middle: loading, a stopped server, a refusal.
  const boxMsg = el("div", { className: "muted wave-msg" });
  // The view stays over the stretch scrolled to (sticky) and is drawn for it.
  const view = el("div", { style: "position:sticky; left:0" }, ruler, canvas, overlay, boxMsg);
  const spacer = el("div", {}, view);
  scroller.append(spacer);
  const zoom = el("input", { type: "range", min: 0, max: 1000, step: 1, title: `horizontal zoom: the whole file, up to ${WAVE_MAX_PPS} px a second` });
  const vzoom = el("input", { type: "range", min: 1, max: 20, value: kept.amp, step: 0.5, title: "vertical (amplitude) zoom — for quiet audio" });
  const status = el("span", { className: "muted" });   // the hint once drawn, or why a play failed
  let duration = kept.duration || preview.duration || 1, playhead = 0, raf = 0;
  let vw = 600, pps = 1, zmax = 1, fetching = false, fetchTimer = 0;

  // Sizes for the view's width and the zoom (a multiple of the whole file fitting the view).
  const layout = () => {
    vw = scroller.clientWidth || 600;
    zmax = Math.max(20, WAVE_MAX_PPS * duration / vw);
    kept.zoom = Math.min(Math.max(kept.zoom, 1), zmax);
    pps = vw / duration * kept.zoom;
    spacer.style.width = Math.round(duration * pps) + "px";
    view.style.width = vw + "px";
    zoom.value = Math.round(1000 * Math.log(kept.zoom) / Math.log(zmax));
  };
  const drawWave = () => {
    const over = kept.over;
    if (!over) return;
    const dpr = window.devicePixelRatio || 1, w = Math.round(vw * dpr), h = Math.round(120 * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const t0 = scroller.scrollLeft / pps, t1 = t0 + vw / pps, d = kept.detail;
    const density = (s) => s.peaks.length / ((s.to - s.from) || 1);
    const src = d && d.from <= t0 && d.to >= Math.min(t1, over.to) && density(d) > density(over) ? d : over;
    if (density(src) < 0.99 * Math.min(pps * dpr, 1 / src.grain)) wantDetail();   // coarser than the screen
    drawPeaks(canvas, src.peaks, src.from, src.to, t0, t1, +vzoom.value);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#5b9dff";
    ctx.fillRect((playhead - t0) * pps * dpr, 0, 2 * dpr, h);
  };
  const draw = () => {
    if (!kept.over) return;
    const t0 = scroller.scrollLeft / pps;
    drawWave(); drawTimeRuler(ruler, t0, t0 + vw / pps, duration); drawEdges();
  };
  // A sharper window (the view and one view-width either side), one request at a time and at
  // most every 150 ms. When it lands the view is drawn again, which asks for the next one if the
  // view has moved on. If it fails, the coarser drawing stays until the view moves.
  const wantDetail = () => { if (!fetchTimer) fetchTimer = setTimeout(fetchDetail, 150); };
  const fetchDetail = () => {
    fetchTimer = 0;
    if (fetching || !scroller.isConnected) return;
    const span = vw / pps, t0 = scroller.scrollLeft / pps;
    const a = Math.max(0, t0 - span), b = Math.min(duration, t0 + 2 * span);
    const n = Math.ceil((b - a) * pps * (window.devicePixelRatio || 1));
    fetching = true;
    withFiles([preview], () => fetch(`/api/peaks/${preview.file_id}?buckets=${n}&start=${a}&end=${b}`))
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((p) => { kept.detail = { from: p.start, to: p.end, peaks: p.peaks, grain: p.grain }; fetching = false; drawWave(); })
      .catch(() => { fetching = false; });
  };

  // Line edges (#40), for the lines the table shows: a solid line at a line's own start and end
  // (with a short arm pointing into the line, so a start and an end read apart), a dashed line at
  // its safe cut time where that lies 2 px or more away (the arm reaches out to it), a muted dot
  // where that end can't be cut in silence, and a bar along the foot where the line runs. The line
  // you are on (its row has the typing cursor, or its play button was pressed) is drawn on top in
  // signal blue. Zoomed out, the edges give way to the bars (EDGE_ROOM, EDGE_GAP); the line you are
  // on keeps its marks.
  const edges = el("input", { type: "checkbox", checked: lineEdgesOn() });
  const legend = el("div", { className: "muted", style: "font-size:12px; margin-top:4px; display:none",
    textContent: "Solid: a line's start and end · dashed: its safe cut time, where that differs · dot: that end " +
      "can't be cut in silence · blue: the line you are on · bar at the foot: where each line runs. " +
      "Zoomed out, where the edges would crowd, only the bars show." });
  const drawEdges = () => {
    const on = edges.checked && !!kept.over;
    overlay.style.display = legend.style.display = on ? "" : "none";
    if (!on) return;
    const h = overlay.height, left = scroller.scrollLeft;
    overlay.width = vw; overlay.style.width = vw + "px";
    const x = (t) => t * pps - left, t0 = left / pps, t1 = (left + vw) / pps;
    const css = getComputedStyle(document.documentElement);
    const muted = css.getPropertyValue("--muted").trim() || "#9aa3b2", accent = css.getPropertyValue("--accent").trim() || "#5b9dff";
    const ctx = overlay.getContext("2d");
    ctx.clearRect(0, 0, vw, h);
    const lines = (container._shownSegs || []).filter((s) => s.end > s.start && !(s.flags || []).includes("no_timing")
      && (s.safe_end ?? s.end) >= t0 && (s.safe_start ?? s.start) <= t1);
    const bar = (s, color, alpha) => {
      ctx.globalAlpha = alpha; ctx.fillStyle = color;
      const a = x(s.start), b = x(s.end);
      ctx.fillRect(a, h - 3, Math.max(1, b - a), 3);
      const sa = x(s.safe_start ?? s.start), sb = x(s.safe_end ?? s.end);   // the safe stretch, thinner
      if (a - sa >= 1) ctx.fillRect(sa, h - 2, a - sa, 1);
      if (sb - b >= 1) ctx.fillRect(b, h - 2, sb - b, 1);
    };
    const mark = (s, side, color) => {
      const dir = side === "start" ? 1 : -1, tx = Math.round(x(s[side])) + 0.5;
      const safe = side === "start" ? s.safe_start : s.safe_end, sx = safe == null ? tx : Math.round(x(safe)) + 0.5;
      ctx.globalAlpha = 0.9; ctx.strokeStyle = ctx.fillStyle = color; ctx.lineWidth = 1;
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(tx, 0); ctx.lineTo(tx, h);
      const far = Math.abs(sx - tx) >= 2 ? sx : tx;   // the arm runs from the safe cut into the line
      ctx.moveTo(far, 0.5); ctx.lineTo(tx + 3 * dir, 0.5);
      ctx.moveTo(tx, h - 4.5); ctx.lineTo(tx + 3 * dir, h - 4.5);
      ctx.stroke();
      if (far !== tx) {
        ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(sx, 0); ctx.lineTo(sx, h - 4); ctx.stroke();
        ctx.setLineDash([]);
      }
      if ((s.flags || []).includes(`unsafe_cut_${side}`)) {
        ctx.beginPath(); ctx.arc(tx + 4 * dir, 8, 2.5, 0, 2 * Math.PI); ctx.fill();
      }
    };
    const active = lines.includes(container._activeSeg) ? container._activeSeg : null;
    lines.forEach((s) => { if (s !== active) bar(s, muted, 0.5); });
    const all = [];
    if (lines.length * 2 * EDGE_ROOM <= vw)
      lines.forEach((s) => { if (s !== active) all.push([x(s.start), s, "start"], [x(s.end), s, "end"]); });
    all.sort((a, b) => a[0] - b[0]);
    let last = -Infinity;
    for (const [ex, s, side] of all) if (ex - last >= EDGE_GAP) { mark(s, side, muted); last = ex; }
    if (active) { bar(active, accent, 0.9); mark(active, "start", accent); mark(active, "end", accent); }
    ctx.globalAlpha = 1;
  };
  edges.onchange = () => {
    _lineEdges = edges.checked;
    try { sessionStorage.setItem("wm-line-edges", edges.checked ? "on" : ""); } catch {}
    drawEdges();
  };
  let scrollRaf = 0;
  scroller.onscroll = () => {
    kept.scroll = scroller.scrollLeft;
    loadOverview();
    if (!scrollRaf) scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; draw(); });
  };
  new ResizeObserver(() => { layout(); draw(); }).observe(scroller);
  container._drawEdges = drawEdges;
  // Once the editor is in the page: the kept scroll back, and the waveform drawn at once when its
  // peaks are already here.
  container._waveShown = () => {
    if (!kept.over) return;
    layout(); scroller.scrollLeft = kept.scroll; draw();
  };

  const HINT = "click to play · zoom for precision";
  const note = (text, err = false) => { status.textContent = text; status.classList.toggle("err", err); };
  const inBox = (text, err = false) => {
    boxMsg.textContent = text; boxMsg.classList.toggle("err", err); boxMsg.style.display = text ? "" : "none";
  };
  // The whole-file overview gives the length and the first drawing. While it is missing (the server
  // is stopped or slow, or refuses), the box says why and it is asked for again: by itself, for as
  // long as this waveform is on the page, and at once when the waveform is zoomed or scrolled.
  let asking = false, retry = 0, refusals = 0, why = ["loading waveform…"];
  const showOverview = () => { inBox(""); note(HINT); layout(); draw(); };
  const loadOverview = () => {
    if (asking || kept.over) return;
    asking = true;
    clearTimeout(retry);
    withFiles([preview], () => fetch(`/api/peaks/${preview.file_id}?buckets=4000`))
      .then(async (r) => { if (!r.ok) throw new Refusal(await errorText(r)); return r.json(); })
      .then((d) => {
        duration = kept.duration = d.duration || duration;
        kept.over = { from: 0, to: d.end ?? duration, peaks: d.peaks || [], grain: d.grain || duration };
        showOverview();
      }, (e) => {
        if (kept.over) return showOverview();   // got meanwhile, by the waveform drawn before this one
        const refused = e instanceof Refusal;
        why = refused ? [failText("draw the waveform", e.message), true] : [waitingText(e, 0), serverGone(e)];
        inBox(...why);
        // A stopped or busy server is asked again soon; one that refuses, less and less often.
        retry = setTimeout(() => { if (scroller.isConnected) loadOverview(); },
          refused ? Math.min(30000, 2000 * 2 ** refusals++) : 1500);
      })
      .finally(() => { asking = false; });
  };
  // A line or a moment that can't play says why beside "Waveform"; the next try puts back the hint.
  container._say = (msg) => {
    if (msg) note(msg, true);
    else note(kept.over ? HINT : "");
  };
  if (kept.over) { inBox(""); note(HINT); }
  else { inBox(...why); loadOverview(); }
  scroller.addEventListener("wheel", loadOverview, { passive: true });   // too narrow to scroll until it has a length

  canvas.onclick = (e) => {
    const t0 = (scroller.scrollLeft + e.clientX - canvas.getBoundingClientRect().left) / pps;
    playClip(preview, t0, 5, null, container._say);
    playhead = t0; drawWave();
    cancelAnimationFrame(raf);
    const tick = () => {
      if (previewAudio && !previewAudio.paused) {
        playhead = t0 + previewAudio.currentTime; drawWave();
        raf = requestAnimationFrame(tick);
      }
    };
    raf = requestAnimationFrame(tick);
  };
  zoom.oninput = () => {                                   // keep the moment in the middle in place
    const mid = (scroller.scrollLeft + vw / 2) / pps;
    kept.zoom = zmax ** (+zoom.value / 1000);
    layout(); scroller.scrollLeft = mid * pps - vw / 2; draw();
    loadOverview();
  };
  vzoom.oninput = () => { kept.amp = +vzoom.value; drawWave(); loadOverview(); };

  // Multi-track source: a line's ▶ can play just that speaker's mic, or every track mixed.
  const tracks = new Set(Object.values(preview.trackOf || {}).filter((t) => t != null));
  let lineMode = "";
  if (tracks.size > 1) {
    lineMode = el("select", { title: "What a line's play button plays" },
      el("option", { value: "", textContent: "Line play: this speaker" }),
      el("option", { value: "all", textContent: "Line play: all tracks" }));
    lineMode.value = lineAllTracks() ? "all" : "";
    lineMode.onchange = () => {
      try { sessionStorage.setItem("wm-line-all", lineMode.value); } catch {}
      _lineAll = lineMode.value === "all";
    };
  }

  return el("div", {},
    el("div", { className: "row", style: "margin:10px 0 6px" },
      el("span", { className: "muted", textContent: "Waveform" }), status,
      el("div", { className: "spacer" }),
      el("label", { className: "opt", title: "Mark each shown line's start and end, and its safe cut times, on the waveform" },
        edges, "Show line edges"),
      lineMode,
      el("span", { className: "muted", textContent: "zoom" }), zoom,
      el("span", { className: "muted", textContent: "amp" }), vzoom),
    scroller, legend);
}

function buildPreviewBar(container, preview) {
  const slider = el("input", { type: "range", min: 0, max: Math.floor(preview.duration), value: 0, step: 1, style: "flex:1" });
  const label = el("span", { className: "muted", textContent: "00:00:00", style: "width:70px; text-align:right" });
  slider.oninput = () => { label.textContent = fmtClock(+slider.value); };
  slider.onchange = () => playClip(preview, +slider.value, 5, null, container._say);
  return el("div", { className: "row", style: "margin:10px 0" },
    el("span", { className: "muted", textContent: "Preview" }), slider, label,
    el("span", { className: "muted", textContent: "drag to jump · or play a line" }));
}

function distinctSpeakers(merged) {
  return [...new Set(merged.segments.map((s) => s.speaker))];
}

function buildToolbar(container, merged) {
  const from = el("select");
  const refreshFrom = () => {
    from.innerHTML = "";
    distinctSpeakers(merged).forEach((s) => from.append(el("option", { value: s, textContent: s })));
  };
  refreshFrom();
  const to = el("input", { placeholder: "new name", size: 12 });
  const renameBtn = el("button", { className: "ghost", textContent: "Rename globally" });
  renameBtn.onclick = async () => {
    if (!to.value.trim()) return;
    if (!(await askToRename(container, from.value, to.value.trim()))) return;
    to.value = "";
    renderEditor(container, merged);
  };

  const removeBtn = el("button", { className: "ghost danger", textContent: "Remove speaker" });
  removeBtn.onclick = async () => {
    const spk = from.value;
    const count = merged.segments.filter((s) => s.speaker === spk).length;
    if (!count) return;
    if (!(await confirmBox(`Remove speaker "${spk}" and all ${count} of their line(s)? This can't be undone.`, "Remove speaker", true))) return;
    merged.segments = merged.segments.filter((s) => s.speaker !== spk);
    const label = droppedLabel(merged, spk);   // the last of two same-named tracks: its name without the number
    if (label) renameInEditor(container, ...label);
    renderEditor(container, merged);
  };

  // Like a row's "+": the new line takes the speaker of the line it follows, here the last one.
  const addBtn = el("button", { className: "ghost", textContent: "+ Add line at end",
    title: "Add an empty line after the last one, with the last line's speaker" });
  addBtn.onclick = () => {
    const last = merged.segments[merged.segments.length - 1];
    const seg = addLineAfter(merged, merged.segments.length - 1, last ? last.speaker : "Speaker",
      recordingEnd(container, merged));
    if (typeof seg === "string") { refuseAdd(container, addBtn, seg); return; }
    container._keep.add(seg);
    renderEditor(container, merged);
    focusLine(container, seg);
  };

  // What an added line does where the next line starts too soon (both the row "+" and this button).
  const noRoom = el("select", { title: "When the next line starts less than 0.25 seconds after a new line would start. " +
      "Refuse adds nothing; Make room moves the end of the line before and the start of the next line apart." },
    el("option", { value: "refuse", textContent: "Refuse" }),
    el("option", { value: "make-room", textContent: "Make room" }));
  noRoom.value = noRoomMode();
  noRoom.onchange = () => {            // only a choice that differs from the default is remembered
    if (noRoom.value === "refuse") delete SAVED[NO_ROOM_KEY]; else SAVED[NO_ROOM_KEY] = noRoom.value;
    saveSettings(); refuseAdd(container, null, "");
  };

  return el("div", { className: "row", style: "margin-bottom:12px" },
    el("span", { className: "muted", textContent: "Speaker:" }), from, to, renameBtn, removeBtn,
    el("div", { className: "spacer" }), buildShowSwitch(container, merged),
    el("div", { className: "row" }, el("span", { className: "muted", textContent: "When there's no room:" }), noRoom),
    addBtn);
}

// The two unsafe cut flags (#40): that end's safe cut time still sits inside sound. Shown as a small
// mark in the line's Start or End box, not as a Notes chip or a row tint.
const CUT_FLAGS = ["unsafe_cut_start", "unsafe_cut_end"];
// "Flagged" lines are the ones the table tints: overlap, possible bleed, backchannel.
const TINT_FLAGS = ["overlap", "bleed_suspected", "backchannel"];
const SHOW = {
  flagged: (s) => (s.flags || []).some((f) => TINT_FLAGS.includes(f)),
  cut: (s) => (s.flags || []).some((f) => CUT_FLAGS.includes(f)),
};

// Which lines the table shows. `_keep` holds lines that stay in view while a choice is on, even once
// they no longer match it: every line already shown, and lines added since, so nothing vanishes
// under the hand. A new choice starts it again.
function setShow(container, show) { container._show = show; container._keep = new WeakSet(); }

// Show: all lines, only the flagged ones, or only those that can't be cut in silence. A view only:
// edits work on the full list, and what is shown doesn't change what Export writes.
function buildShowSwitch(container, merged) {
  const included = merged.segments.filter((s) => !container._disabled.has(s.speaker));
  const n = (f) => included.filter(f).length.toLocaleString();
  const pick = el("select", { title: "Show only some of the lines. Editing works the same, and what is shown doesn't change what Export writes." },
    el("option", { value: "", textContent: `All lines (${included.length.toLocaleString()})` }),
    el("option", { value: "flagged", textContent: `Flagged lines (${n(SHOW.flagged)})`,
      title: "Lines flagged as an overlap, a possible bleed or a backchannel" }),
    el("option", { value: "cut", textContent: `Can't cut in silence (${n(SHOW.cut)})`,
      title: "Lines whose start or end has no silence beside it: a cut there lands inside sound" }));
  pick.value = container._show || "";
  pick.onchange = () => { setShow(container, pick.value); renderEditor(container, merged); };
  const out = el("div", { className: "row" }, el("span", { className: "muted", textContent: "Show:" }), pick);   // wraps as one
  if (container._show) {
    const shown = included.filter((s) => SHOW[container._show](s) || container._keep.has(s)).length;
    out.append(el("span", { className: "muted",
      textContent: `${shown.toLocaleString()} of ${included.length.toLocaleString()} lines shown · Export doesn't depend on this` }));
  }
  return out;
}

const NEW_LINE_SECONDS = 2;  // how long an added line is, at most (as NEW_LINE_SECONDS in actions.py)
// The smallest gap that counts as room for an added line, which then fills it (as MIN_ROOM_SECONDS in
// actions.py). A shorter gap is no room.
const MIN_ROOM_SECONDS = 0.25;
// How long a line "Make room" opens is, and the least it leaves a line it shortens: the default
// shortest subtitle (as MIN_LINE_SECONDS in actions.py).
const MIN_LINE_SECONDS = 1;
const NO_ROOM_KEY = "edit-no-room";   // the "When there's no room" setting, in SAVED once changed
const noRoomMode = () => SAVED[NO_ROOM_KEY] || "refuse";

// The first line of any speaker to start at or after `start`, or null (as _next_line in actions.py).
// A line already under way at start doesn't count, as speakers overlap.
function nextLine(segments, start) {
  let next = null;
  for (const s of segments) if (s.start >= start && (next === null || s.start < next.start)) next = s;
  return next;
}

// What an added line at `start` must end by (as _limit in actions.py): the next line's start, or the
// recording's end (`recEnd`, null when its length isn't known) where that comes first. `next` is the
// next line when it is the limit, or null when the recording's end is.
function addLimit(segments, start, recEnd) {
  const next = nextLine(segments, start);
  if (recEnd != null && (next === null || recEnd <= next.start)) return { at: recEnd, next: null };
  return next === null ? null : { at: next.start, next };
}

// Where a line added at `start` ends (as _new_line_end in actions.py): NEW_LINE_SECONDS later, or
// sooner to end where the next line begins or the recording ends. null when there's no room: that
// comes less than MIN_ROOM_SECONDS after start.
function newLineEnd(segments, start, recEnd = null) {
  const lim = addLimit(segments, start, recEnd);
  if (lim === null || lim.at - start >= NEW_LINE_SECONDS) return start + NEW_LINE_SECONDS;
  return lim.at - start >= MIN_ROOM_SECONDS ? lim.at : null;
}

// "Make room" where there's no room after `start` (as _make_room in actions.py): the line before
// (`prev`, the one the new line follows, or null) gives the end of its time and the next line the
// start of its, half each, so the new line gets MIN_LINE_SECONDS. Neither is left shorter than
// MIN_LINE_SECONDS; where one can't give its half, the other gives more. The recording's end gives
// nothing, so before it the line before gives it all. Returns the new line's { start, end } and the
// next line (null at the recording's end), or null when the two together can't give enough.
function makeRoom(segments, prev, start, recEnd = null) {
  const { at, next } = addLimit(segments, start, recEnd);
  const need = MIN_LINE_SECONDS - (at - start), half = need / 2;
  const spare = (s) => s ? Math.max(0, s.end - s.start - MIN_LINE_SECONDS) : 0;
  let a = Math.min(half, spare(prev)), b = Math.min(half, spare(next));
  if (a < half) b = Math.min(need - a, spare(next));
  else if (b < half) a = Math.min(need - b, spare(prev));
  if (a + b < need - 1e-9) return null;
  return { start: start - a, end: at + b, next };
}

// How long the recording is, when that is known (as _recording_end in actions.py): the audio this
// editor plays, or else the length of the files the transcript was made from. null when neither is.
function recordingEnd(container, merged) {
  const d = container._preview && container._preview.duration;
  if (d > 0) return d;
  const srcs = merged.sources || [];
  return srcs.length && srcs.every((x) => x.duration > 0) ? srcs.reduce((n, x) => n + x.duration, 0) : null;
}

// --- Filler words ("Remove filler words", Models tab): left out of the editor's text, and of exports
// (the server's). Non-destructive: a line's stored text keeps them. The same rules as
// backend/app/fillers.py (split, is_filler, tokens, clean_text, restore, line_words), run against the
// same cases in tests/test_fillers.py.
const FILLER_OPENERS = "\"“‘'([«¿¡", FILLER_CLOSERS = "\"”’')]»";
let FILLERS = { on: false, words: {}, mine: [] };   // the setting, every language's list, "Languages I use"
const fillerWordy = (ch) => /[\p{L}\p{N}\p{M}]/u.test(ch);
const fillerStripClosers = (s) => s.replace(/["”’')\]»]+$/u, "");
function fillerSplit(tok) {
  const c = Array.from(tok);
  let a = 0, b = c.length;
  while (a < b && !fillerWordy(c[a])) a++;
  while (b > a && !fillerWordy(c[b - 1])) b--;
  return [c.slice(0, a).join(""), c.slice(a, b).join(""), c.slice(b).join("")];
}
// A word in capitals ("ER") is an abbreviation, not a sound, and stays.
const isFiller = (core, words) => !!core && words.has(core.toLowerCase()) &&
  !(Array.from(core).length > 1 && core === core.toUpperCase() && core !== core.toLowerCase());
const fillerLetter = (s) => Array.from(s).findIndex((ch) => /\p{L}/u.test(ch));
function fillerCapital(s) {
  const ch = Array.from(s)[fillerLetter(s)];
  return !!ch && ch !== ch.toLowerCase() && ch === ch.toUpperCase();
}
function fillerCapitalize(s) {
  const c = Array.from(s), k = fillerLetter(s);
  if (k < 0 || c[k] !== c[k].toLowerCase() || c[k] === c[k].toUpperCase()) return s;
  c[k] = c[k].toUpperCase();
  return c.join("");
}
const fillerEndsSentence = (s) => /[.?!…]$/u.test(fillerStripClosers(s));
function fillerMark(trail) {
  const t = fillerStripClosers(trail).replaceAll(",", "");
  if (t === "..." || t === "…" || !/[.?!]/.test(t)) return "";
  return Array.from(t).filter((c) => ".?!".includes(c)).join("");
}
// The tokens of a line that stay, as [index, surface], tidied where a filler next to them went.
function fillerTokens(surfaces, words) {
  const out = [];
  let cap = false, carry = "", removedLast = false;
  surfaces.forEach((tok, i) => {
    const [lead, core, trail] = fillerSplit(tok);
    if (isFiller(core, words)) {
      const prev = out[out.length - 1], mark = fillerMark(trail);
      if (mark) {
        if (prev && !fillerEndsSentence(prev[1])) prev[1] = prev[1].replace(/[,;:\-–—]+$/u, "") + mark;
      } else {
        if ((!prev || fillerEndsSentence(prev[1])) && fillerCapital(core)) cap = true;
        if (prev && trail && prev[1].endsWith(",")) prev[1] = prev[1].slice(0, -1);
      }
      const opens = Array.from(lead).filter((c) => FILLER_OPENERS.includes(c)).join("");
      if (opens && !Array.from(trail).some((c) => FILLER_CLOSERS.includes(c))) carry += opens;
      removedLast = true;
      return;
    }
    let s = carry + tok;
    carry = "";
    if (cap) { s = fillerCapitalize(s); cap = false; }
    out.push([i, s]);
    removedLast = false;
  });
  const last = out[out.length - 1];
  if (removedLast && last && last[1].endsWith(",")) last[1] = last[1].slice(0, -1);
  return out;
}
// text as [leading space, its tokens, the space before each token after the first, trailing space].
function fillerSpaced(text) {
  const lead = text.match(/^\s*/)[0], rest = text.slice(lead.length);
  if (!rest) return [lead, [], [], ""];
  const parts = rest.split(/(\s+)/), toks = [], seps = [];
  for (let k = 0; k < parts.length; k += 2) {
    if (parts[k]) toks.push(parts[k]);
    if (k + 1 < parts.length) seps.push(parts[k + 1]);
  }
  const tail = seps.length === toks.length ? seps.pop() : "";
  return [lead, toks, seps, tail];
}
const fillerHas = (toks, words) => toks.some((t) => isFiller(fillerSplit(t)[1], words));
function cleanText(text, words) {
  const [lead, toks, seps, tail] = fillerSpaced(text);
  if (!words.size || !fillerHas(toks, words)) return text;
  const kept = fillerTokens(toks, words);
  if (!kept.length) return "";
  let out = lead + kept[0][1];
  for (let k = 1; k < kept.length; k++) {
    const between = seps.slice(kept[k - 1][0], kept[k][0]);
    out += (between.find((x) => x.includes("\n")) ?? between[0]) + kept[k][1];
  }
  return out + tail;
}
function lcsSteps(a, b) {
  const n = a.length, m = b.length;
  const dp = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const steps = [];
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { steps.push(["=", i, j]); i++; j++; }
    else if (j >= m || (i < n && dp[i + 1][j] >= dp[i][j + 1])) { steps.push(["-", i, j]); i++; }
    else { steps.push(["+", i, j]); j++; }
  }
  return steps;
}
// The text to store when a line shown without its filler words is edited to `shown`: what was typed,
// the line's filler words kept where they were.
function restoreText(stored, shown, words) {
  const stoks = fillerSpaced(stored)[1];
  if (!words.size || !fillerHas(stoks, words)) return shown;
  if (shown === cleanText(stored, words)) return stored;
  const kept = fillerTokens(stoks, words), before = [];
  let at = 0;
  for (const [idx] of kept) { before.push(stoks.slice(at, idx)); at = idx + 1; }
  const after = stoks.slice(at);
  const [lead, ntoks, nseps, tail] = fillerSpaced(shown);
  const sep = (j) => (j === 0 ? lead : nseps[j - 1]);
  const out = [];
  let runFill = [], runNew = [];
  const emit = (fill, j, token) => {
    const first = j !== null ? sep(j) : " ";
    fill.forEach((f, k) => out.push([k === 0 ? first : " ", f]));
    if (token !== null) out.push([fill.length ? " " : sep(j), token]);
  };
  const flush = () => {
    if (runNew.length) {
      emit(runFill, runNew[0], ntoks[runNew[0]]);
      for (const j of runNew.slice(1)) out.push([sep(j), ntoks[j]]);
    } else emit(runFill, null, null);
    runFill = []; runNew = [];
  };
  if (!kept.length) runFill.push(...after);
  for (const [op, i, j] of lcsSteps(kept.map(([, s]) => s), ntoks)) {
    if (op === "=") { flush(); emit(before[i], j, stoks[kept[i][0]]); }
    else if (op === "-") runFill.push(...before[i]);
    else runNew.push(j);
  }
  flush();
  if (kept.length && after.length) emit(after, null, null);
  if (!out.length) return shown;
  out[0][0] = lead;
  return out.map(([s, t]) => s + t).join("") + tail;
}
// The filler words of one line: the list of its own track's language (its speaker's track in the file
// its start falls in); where that can't be told, only words on the list of every language the
// transcript records (or of "Languages I use" when it records none). As _tracks, _own_language and
// line_words in fillers.py.
const fillerBase = (c) => (typeof c === "string" && c ? c.split("-")[0].toLowerCase() : null);
function fillerTracks(merged) {
  const out = [];
  let base = 0;
  for (const src of merged.sources || []) {
    if (!src || typeof src !== "object") return [];
    for (const t of src.tracks || []) if (t && typeof t === "object" && t.selected !== false) out.push([t.speaker, base]);
    base += src.duration || 0;
  }
  const langs = merged.languages || [];
  if (!out.length || langs.length !== out.length) return [];
  return out.map(([s, at], k) => [s, at, langs[k] && typeof langs[k] === "object" ? fillerBase(langs[k].language) : null]);
}
function fillerOwnLanguage(merged, seg) {
  const tracks = fillerTracks(merged), mine = tracks.filter(([s]) => s === seg.speaker);
  let found;
  if (tracks.length) {
    if (!mine.length) return null;
    const t = seg.start || 0, starts = mine.map(([, a]) => a), before = starts.filter((a) => a <= t);
    const at = before.length ? Math.max(...before) : Math.min(...starts);
    found = new Set(mine.filter(([, a]) => a === at).map(([, , l]) => l));
  } else {
    found = new Set((merged.languages || []).filter((x) => x && typeof x === "object" && x.speaker === seg.speaker)
      .map((x) => fillerBase(x.language)));
  }
  return found.size === 1 ? [...found][0] : null;
}
function lineFillerWords(merged, seg, lists, mine) {
  const own = fillerOwnLanguage(merged, seg);
  let cands = own ? [own] : [...new Set((merged.languages || []).filter((x) => x && typeof x === "object")
    .map((x) => fillerBase(x.language)).filter(Boolean))];
  if (!cands.length) cands = [...new Set((mine || []).map(fillerBase).filter(Boolean))];
  if (!cands.length) return new Set();
  const sets = cands.map((c) => new Set(lists[c] || []));
  return new Set([...sets[0]].filter((w) => sets.every((s) => s.has(w))));
}
// --- end of filler words

// Lines changed by hand on this page, for Export's summary: text typed, a Start or End typed, a line
// added, or one "Make room" moved. Kept in the page only, so nothing is added to what Export writes;
// the "edited" mark (changed text of a transcribed line) is the one that a saved file carries.
const changedByHand = new WeakSet();

// A line whose start or end "Make room" moves is treated as changed by hand: it loses its safe cut
// times and unsafe cut marks (as handEdited in buildRow, and edit_lines); its words stay as they are.
function timedByHand(seg) {
  changedByHand.add(seg);
  delete seg.safe_start; delete seg.safe_end;
  seg.flags = (seg.flags || []).filter((f) => !CUT_FLAGS.includes(f));
}

// Add an empty line after line i (as edit_lines with add_after): it starts where line i ends,
// or has no timing when line i has none, and it ends by the recording's end (`recEnd`) when that
// is known. Returns the new line, or the sentence saying why there is none (no room, under "When
// there's no room": Refuse, or Make room that can't).
function addLineAfter(merged, i, speaker, recEnd = null) {
  const after = merged.segments[i];
  const untimed = (after?.flags || []).includes("no_timing");
  let start = untimed || !after ? 0 : after.end;
  let end = untimed ? 0 : newLineEnd(merged.segments, start, recEnd);
  if (end === null) {
    const atEnd = addLimit(merged.segments, start, recEnd).next === null;
    if (noRoomMode() !== "make-room")
      return (atEnd ? "No room for a new line here: this line ends less than 0.25 seconds before the end of the recording. "
                    : "No room for a new line here: the next line starts less than 0.25 seconds after this one ends. ") +
        "To add one anyway, set \"When there's no room\" to \"Make room\", and the lines around it will be moved apart.";
    const room = makeRoom(merged.segments, after || null, start, recEnd);
    if (!room)
      return atEnd
        ? "No room for a new line here, even with \"Make room\": this line is too short to open 1 second before " +
          "the end of the recording (it keeps at least 1 second)."
        : "No room for a new line here, even with \"Make room\": the lines around it are too short to open " +
          "1 second between them (each keeps at least 1 second).";
    if (after && room.start < after.end) { after.end = room.start; timedByHand(after); }
    if (room.next && room.end > room.next.start) { room.next.start = room.end; timedByHand(room.next); }
    ({ start, end } = room);
  }
  const seg = { speaker, start, end, text: "", words: [], flags: untimed ? ["no_timing"] : [] };
  changedByHand.add(seg);
  merged.segments.splice(i + 1, 0, seg);
  return seg;
}

// A refused add says why, in red: under the row whose "+" was pressed (a `tr`), or beside the toolbar's
// button; so does a refused start or end time, under its row. Any earlier refusal in this editor goes; ""
// just clears them.
function refuseAdd(container, where, msg) {
  container.querySelectorAll("tr.add-refused").forEach((r) => r.remove());
  container.querySelectorAll(".add-btn-err").forEach((n) => { n.textContent = ""; });
  if (!msg) return;
  if (where.tagName === "TR")
    where.after(el("tr", { className: "add-refused" }, el("td", { colSpan: 6, className: "err", textContent: msg })));
  else { showError(where, msg); where.nextElementSibling.classList.add("add-btn-err"); }
}

// The typing cursor into a line's text box, once the table is drawn again; the line is scrolled into
// view after the text boxes have grown to their text (autoGrow, a frame later).
function focusLine(container, seg) {
  const tr = [...container.querySelectorAll("table.editor tbody tr")].find((r) => r._seg === seg);
  if (!tr) return;
  tr._textInput.focus({ preventScroll: true });
  requestAnimationFrame(() => tr.scrollIntoView({ block: "nearest" }));
}

// Per-speaker include/exclude toggle. A disabled speaker is dropped from every export (all
// formats) and dimmed in the table — non-destructive, unlike "Remove speaker" above.
function buildSpeakerBar(container, merged) {
  const disabled = container._disabled;
  const counts = {};
  merged.segments.forEach((s) => { counts[s.speaker] = (counts[s.speaker] || 0) + 1; });
  const chips = distinctSpeakers(merged).map((spk) => {
    const off = disabled.has(spk);
    const chip = el("button", { className: "spk-toggle" + (off ? " off" : ""),
      title: off ? "Excluded from export — click to include" : "Click to exclude from export" },
      el("span", { className: "spk-dot" }),
      el("span", { textContent: spk }),
      el("span", { className: "spk-count", textContent: `${counts[spk]} line${counts[spk] === 1 ? "" : "s"}` }));
    chip.onclick = () => { off ? disabled.delete(spk) : disabled.add(spk); renderEditor(container, merged); };
    return chip;
  });
  return el("div", { className: "row spk-bar", style: "margin-bottom:12px" },
    el("span", { className: "muted", textContent: "Include:" }), ...chips);
}

function buildTable(container, merged, preview) {
  const tbody = el("tbody");
  // "Notes" column only shows once a visible line carries a flag (conflict / edited).
  const hasNotes = merged.segments.some((s) => !container._disabled.has(s.speaker) &&
    (s.flags || []).some((f) => !CUT_FLAGS.includes(f)));
  // Speaker column fits the longest name (CSS caps it; longer names show in full on hover).
  const longest = merged.segments.reduce((n, s) => Math.max(n, (s.speaker || "").length), 0);
  const table = el("table", { className: "editor" + (hasNotes ? " has-notes" : ""), style: `--spk-ch:${longest}` },
    el("thead", {}, el("tr", {},
      el("th", { textContent: "Speaker" }), el("th", { textContent: "Start" }),
      el("th", { textContent: "End" }), el("th", { textContent: "Text" }),
      el("th", { className: "notes-col", textContent: "Notes" }),
      el("th", { className: "act-col", textContent: "" }))),
    tbody);

  const show = container._show && SHOW[container._show];
  container._shownSegs = [];   // the waveform's line edges mark these
  merged.segments.forEach((seg, i) => {
    if (container._disabled.has(seg.speaker)) return;  // hidden — toggle the speaker back on to show
    if (show && !show(seg) && !container._keep.has(seg)) return;   // Show: only some lines
    if (show) container._keep.add(seg);
    container._shownSegs.push(seg);
    tbody.append(buildRow(container, merged, seg, i, preview));
  });
  return table;
}

function buildRow(container, merged, seg, i, preview) {
  const tr = el("tr");
  for (const f of seg.flags || []) tr.classList.add(`flag-${f}`);
  let snapshot, wasChanged;               // what Escape in the text goes back to

  const spk = el("input", { value: seg.speaker, title: seg.speaker });
  spk.oninput = () => { seg.speaker = spk.title = spk.value; handEdited(); container._drawEdges?.(); refill(); };

  const start = el("input", { value: fmtTimeShort(seg.start), title: safeCutTitle(seg, "start") });
  const end = el("input", { value: fmtTimeShort(seg.end), title: safeCutTitle(seg, "end") });
  const startCell = el("td", { className: "tc" + (seg.flags.includes("unsafe_cut_start") ? " cut-in-sound" : "") }, start);
  const endCell = el("td", { className: "tc" + (seg.flags.includes("unsafe_cut_end") ? " cut-in-sound" : "") }, end);
  // A line whose speaker, start or end is changed by hand loses its safe cut times and its unsafe cut
  // marks (as edit_lines does): they were found for its old times on its old speaker's track. Export
  // then uses its own times.
  const handEdited = () => {
    if (seg.safe_start == null && seg.safe_end == null && !seg.flags.some((f) => CUT_FLAGS.includes(f))) return;
    delete seg.safe_start; delete seg.safe_end;
    seg.flags = seg.flags.filter((f) => !CUT_FLAGS.includes(f));
    start.title = end.title = "";
    startCell.classList.remove("cut-in-sound"); endCell.classList.remove("cut-in-sound");
  };
  // A line loaded without timing loses its "no timing" mark once it has a start and a later end.
  const timed = () => {
    if (seg.end <= seg.start || !seg.flags.includes("no_timing")) return;
    seg.flags = seg.flags.filter((f) => f !== "no_timing");
    renderFlags(flagsCell, seg);
    tr.classList.remove("flag-no_timing");
  };
  const retimed = (side, input) => {
    const t = parseTime(input.value);
    refuseAdd(container, tr, t == null ? failText(`change the ${side} time`,
      "it must be a time such as 1:05:30, 1:05.5 or 65.5 (hours:minutes:seconds, minutes:seconds or seconds)") : "");
    if (t == null) { input.value = fmtTimeShort(seg[side]); return; }   // the time it had
    if (t !== seg[side]) changedByHand.add(seg);
    seg[side] = t; timed(); handEdited(); container._drawEdges?.();
  };
  start.onchange = () => retimed("start", start);
  end.onchange = () => retimed("end", end);
  // The line you are on stands out on the waveform's line edges.
  tr.addEventListener("focusin", () => {
    if (container._activeSeg === seg) return;
    container._activeSeg = seg;
    container._drawEdges?.();
  });

  // With "Remove filler words" on, the box shows the line without them, and what is typed is stored
  // with them kept where they were (restoreText), so turning it off brings them back.
  // A new speaker can mean another list (refill): the box shows the line with that one, as Export does.
  const wordsNow = () => (FILLERS.on ? lineFillerWords(merged, seg, FILLERS.words, FILLERS.mine) : null);
  let fillers = wordsNow(), stored = seg.text;
  const txt = el("textarea", { value: fillers ? cleanText(seg.text, fillers) : seg.text, rows: 1 });
  const refill = () => {
    const now = wordsNow();
    if (JSON.stringify(now && [...now].sort()) === JSON.stringify(fillers && [...fillers].sort())) return;
    fillers = now; stored = seg.text;
    txt.value = fillers ? cleanText(seg.text, fillers) : seg.text;
    autoGrow(txt);
  };
  txt.oninput = () => {
    seg.text = fillers ? restoreText(stored, txt.value, fillers) : txt.value;
    changedByHand.add(seg);               // a line without words gets no "edited" mark, but counts too
    autoGrow(txt);                        // height tracks wrapped/multi-line content
    if (seg.words && seg.words.length && !seg.flags.includes("edited")) {
      seg.flags.push("edited");           // text changed -> word timings may be stale
      renderFlags(flagsCell, seg);
      tr.classList.add("flag-edited");
      tr.closest("table.editor")?.classList.add("has-notes");   // reveal the Notes column now
    }
  };
  // The line as it is when the cursor comes into its text. Coming back from another window or browser tab
  // isn't that: the box stayed the active one.
  let left = true;
  txt.onfocus = () => { if (left) { snapshot = JSON.stringify(seg); wasChanged = changedByHand.has(seg); } };
  txt.onblur = () => { left = document.activeElement !== txt; };
  // Enter inserts a line break (natural textarea behavior). Escape goes back to that; Ctrl+Enter goes to the
  // next line; Ctrl+↑/↓ moves rows. Plain ↑/↓ move the caret, and from the very start/end of the
  // text move to the row above/below (on the first/last line the browser takes the caret there first).
  txt.onkeydown = (e) => {
    const dir = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    const edge = dir > 0 ? txt.value.length : 0;
    if (e.key === "Escape") {
      Object.assign(seg, JSON.parse(snapshot));
      if (!wasChanged) changedByHand.delete(seg);
      renderEditor(container, merged);
    }
    else if (e.key === "Enter" && e.ctrlKey) { e.preventDefault(); focusSibling(tr, 1); }
    else if (dir && e.ctrlKey) { e.preventDefault(); focusSibling(tr, dir); }
    else if (dir && !e.shiftKey && !e.altKey && !e.metaKey &&
             txt.selectionStart === edge && txt.selectionEnd === edge) {
      e.preventDefault(); focusSibling(tr, dir);
    }
  };

  const flagsCell = el("td", { className: "notes-col" });
  renderFlags(flagsCell, seg);

  const del = el("button", { className: "ghost icon-only danger", title: "Remove line" }, icon("trash"));
  del.onclick = () => { merged.segments.splice(i, 1); renderEditor(container, merged); };

  const rowActions = el("div", { className: "row-actions" });
  if (preview) {
    const jump = el("button", { className: "ghost icon-only", title: "Play from here" }, icon("play"));
    // play only this line's stream when we know the mapping (multi-track source); else downmix
    const track = segTrack.get(seg);
    jump.onclick = () => toggleClip(jump, preview, seg.start, seg.end - seg.start,
      lineAllTracks() ? null : track, container._say);
    rowActions.append(jump);
  }
  const add = el("button", { className: "ghost icon-only", title: "Add a line after this one" }, icon("plus"));
  add.onclick = () => {
    const added = addLineAfter(merged, i, seg.speaker, recordingEnd(container, merged));
    if (typeof added === "string") { refuseAdd(container, tr, added); return; }
    container._keep.add(added);
    renderEditor(container, merged); focusLine(container, added);
  };
  rowActions.append(add, del);
  const actions = el("td", { className: "act-col" }, rowActions);

  tr.append(
    el("td", { className: "spk" }, spk),
    startCell,
    endCell,
    el("td", { className: "txt" }, txt),
    flagsCell,
    actions);
  tr.dataset.rowText = "";
  tr._textInput = txt;
  tr._seg = seg;
  return tr;
}

// Hover text of a line's Start / End: its safe cut time (#40), the nearest silence in the speaker's own
// track, which Export's "Safe cut times" writes in place of the line's own. Nothing when it has none.
function safeCutTitle(seg, side) {
  const t = side === "start" ? seg.safe_start : seg.safe_end;
  if ((seg.flags || []).includes(`unsafe_cut_${side}`))
    return `The ${side} of this line has no silence ${side === "start" ? "before" : "after"} it: a cut here lands ` +
      "inside sound (no silence within 0.2 s, or another line in the way).";
  if (t == null) return "";
  const own = side === "start" ? seg.start : seg.end;
  const d = Math.abs(own - t);
  return `Safe cut ${side}: ${fmtTime(t)}` + (d >= 0.005
    ? ` (${d.toFixed(2)} s ${side === "start" ? "earlier" : "later"}, in silence)`
    : " (the same: in silence already, or no silence within 0.2 s)");
}

function renderFlags(cell, seg) {
  cell.innerHTML = "";
  for (const f of (seg.flags || []).filter((f) => !CUT_FLAGS.includes(f)))
    cell.append(el("span", { className: `chip ${f}`, textContent: f === "no_timing" ? "no timing" : f === "bleed_suspected" ? "possible bleed" : f }));
}

// Move focus to the adjacent rendered row's text (skips hidden/filtered rows automatically), caret
// at its start going down and its end going up, so ↑/↓ walk through every line of text.
function focusSibling(tr, dir) {
  const step = (r) => (dir > 0 ? r.nextElementSibling : r.previousElementSibling);
  let next = step(tr);
  while (next && !next._textInput) next = step(next);   // a refusal's own row
  const t = next && next._textInput;
  if (!t) return;
  t.focus();
  const at = dir > 0 ? 0 : t.value.length;
  t.setSelectionRange(at, at);
}

// Grow text cells' textareas to fit their content (top stays put, bottom extends). All are measured
// before any is sized: the browser lays the page out again for a measure that follows a change, so one
// after the other a long transcript takes many seconds.
function autoGrow(...tas) {
  // Not laid out (a hidden tab): keep the CSS min-height, and size it when its tab is shown (growWaiting).
  const laidOut = tas.map((ta) => ta.scrollHeight > 0);
  tas.forEach((ta, i) => { if (laidOut[i]) delete ta.dataset.grow; else ta.dataset.grow = "1"; });
  tas = tas.filter((ta, i) => laidOut[i]);
  const fit = () => {
    const heights = tas.map((ta) => ta.scrollHeight);
    tas.forEach((ta, i) => { ta.style.height = heights[i] + "px"; });
  };
  tas.forEach((ta) => { ta.style.height = "auto"; });
  const width = tas[0]?.clientWidth;
  fit();
  if (tas[0]?.clientWidth !== width) fit();   // the page got its scrollbar only now: narrower boxes, so some wrap once more
}
// The ones under `root` that were hidden when they were to be sized.
function growWaiting(root) { autoGrow(...root.querySelectorAll("textarea[data-grow]")); }

// timecode helpers for the editor inputs (HH:MM:SS.ss <-> seconds)
function fmtTimeShort(s) { return fmtTime(s); }
// Minutes:seconds and plain seconds count too, with a point or a comma before the decimals; null when it isn't a time.
function parseTime(v) {
  v = v.trim().replace(",", ".");
  if (!/^(\d+:){0,2}(\d+\.?\d*|\.\d+)$/.test(v)) return null;
  return v.split(":").reduce((sum, n) => sum * 60 + +n, 0);
}

// --- export panel ----------------------------------------------------------------------
// Default export name: "<base> Transcript (M-D-YYYY h-mm AMPM)" — mirrors the backend batch
// naming so an interactively-exported file looks like a batch-exported one. Dash (not colon) in
// the time keeps it a legal filename.
function transcriptName(base) {
  const d = new Date();
  let h = d.getHours() % 12; if (h === 0) h = 12;
  const ap = d.getHours() < 12 ? "AM" : "PM";
  const mm = String(d.getMinutes()).padStart(2, "0");
  const stamp = `${d.getMonth() + 1}-${d.getDate()}-${d.getFullYear()} ${h}-${mm} ${ap}`;
  return `${base || "transcript"} Transcript (${stamp})`;
}

// Base name from the loaded transcript's first source (stem), else the opened file's own name
// (a Resolve file, or an SRT, TXT or CSV), stripping any prior
// " Transcript (…)" so re-exporting an exported file doesn't compound the label.
function exportBase(merged) {
  const src = (merged.sources && merged.sources[0] && merged.sources[0].filename) || openedName.get(merged);
  let base = src ? src.replace(/\.[^.]+$/, "") : "transcript";       // drop extension
  base = base.replace(/\s*Transcript \([^)]*\)\s*$/, "").trim();
  return base || "transcript";
}

// Speaker names that eat more than half a subtitle line ("Name: " counts toward Chars/line).
// Subtitlers shorten these by hand (Rename globally / the track's speaker name), so we flag them.
function longSpeakerNames(names, x) {
  if (!x.show_speakers || !x.apply_limits) return [];
  return [...new Set(names)].filter((n) => n && n.length + 2 > x.chars_per_line / 2);
}

const EDITED_TIMING = [["align", "keep word timing"], ["even", "spread evenly"], ["whole", "one subtitle per line"]];
// One line of help under the merge thresholds and the Export limits (Batch, Export panels; the
// Transcribe & Merge options carry the same words in index.html).
const HELP = {
  bcWords: "Replies under this many words", overlap: "Talking at once this long",
  bleedWin: "Max time apart for bleed", bleedSim: "How alike, 0 to 1",
  bleedRatio: "Times louder to mark preferred",
  cpl: "Longest subtitle line, in characters", maxLines: "Most lines per subtitle",
  minDur: "Shorter subtitles stay up this long", pad: "Added to each line's start and end",
};
// Hover text of the "Safe cut times" export choice (Export panels and Batch).
const SAFE_CUT_TITLE = "Write each line's safe cut times in place of its own: its start moved back and its end " +
  "moved forward to the nearest silence in that speaker's track (up to 0.2 s, never into another speaker's line, except one " +
  "marked possible bleed or on a track with the same name), for cutting video without chopping a sound. Off: the tight times, for subtitles. Pad is added on top. " +
  "Lines without them (times changed by hand, added lines, older or imported transcripts) keep their own.";

// Export's folder, per transcript: the source recording's folder when the page knows it (set where the
// transcript is loaded), then what is typed, chosen or cleared. A transcript with none starts from the
// folder last exported into, remembered with the settings (one gone since is shown, and Export's
// refusal says so). Empty: the browser downloads the files, and the remembered folder stays.
const exportFolder = new WeakMap(), exportName = new WeakMap();   // transcript -> the folder, and the file name typed
window.exportFolder = exportFolder;   // labeltrack.js (module) sets its transcript's

// The server's folder picker (Export's "Choose folder…"): the chosen path, or "" when none was chosen.
async function pickFolder(btn) {
  showError(btn, "");
  let res;
  try { res = await fetch("/api/browse-folder", { method: "POST" }); }
  catch { showError(btn, failText("open the folder picker", "the server didn't answer")); return ""; }
  if (!res.ok) { showError(btn, failText("open the folder picker", await errorText(res))); return ""; }
  return (await res.json()).path || "";
}

// The Export panel's defaults. As in Batch, only what differs from them is remembered, per tab, so a
// value nobody changed follows a later default. A copy saved before that holds every value: cut down on load.
const EXPORT_DEFAULTS = { formats: ["srt"], apply_limits: true, chars_per_line: 42, max_lines: 2, min_duration: 1,
  pad_seconds: 0, show_speakers: true, edited_timing: "align", label_on_change: false, txt_timestamps: true,
  safe_cut: false };
const changedExport = (values) => Object.fromEntries(          // as text, so the formats list compares too
  Object.entries(values).filter(([name, v]) => String(v) !== String(EXPORT_DEFAULTS[name])));
for (const tab in SAVED.export) SAVED.export[tab] = changedExport(SAVED.export[tab]);
if (SAVED.export) saveSettings();

function buildExportPanel(container, merged) {
  // This tab's last export choices (FR-UI-9), else the defaults.
  const tabId = container.closest("section.tab")?.id || "tab";
  const was = { ...EXPORT_DEFAULTS, ...(SAVED.export || {})[tabId] };
  // Into a folder: one file per format. Downloaded: one format as that file, several as one zip.
  const fmtBoxes = ["srt", "txt", "csv", "json"].map((f) => el("input", { type: "checkbox", value: f,
    checked: was.formats.includes(f) }));
  const formats = () => fmtBoxes.filter((c) => c.checked).map((c) => c.value);
  const name = transcriptName(exportBase(merged));
  // Wide enough to read the whole name (the 120px field width cut it off).
  const filename = el("input", { value: exportName.get(merged) || name, size: Math.max(36, name.length), style: "width:auto" });
  filename.oninput = () => exportName.set(merged, filename.value.trim());   // kept when the editor redraws
  filename.onchange = () => { if (!filename.value.trim()) filename.value = name; };   // emptied: the default again
  const start = exportFolder.has(merged) ? exportFolder.get(merged) : (SAVED.export_folder || "");
  // Wide enough for most paths; a narrow window shrinks it (styles.css).
  const folder = el("input", { value: start, size: Math.max(36, Math.min(72, start.length + 1)), style: "width:auto",
    placeholder: "empty: the browser's download folder",
    title: "The folder Export writes into. Empty: the browser downloads the files instead." });
  folder.oninput = () => exportFolder.set(merged, folder.value);   // kept when the editor redraws
  const choose = el("button", { className: "ghost", textContent: "Choose folder…" });
  choose.onclick = async () => {
    const path = await pickFolder(choose);
    if (path) { folder.value = path; exportFolder.set(merged, path); }
  };
  const applyLimits = el("input", { type: "checkbox", checked: was.apply_limits });
  const cpl = el("input", { type: "number", value: was.chars_per_line });
  const maxLines = el("input", { type: "number", value: was.max_lines });
  const minDur = el("input", { type: "number", value: was.min_duration, step: 0.5 });
  const pad = el("input", { type: "number", value: was.pad_seconds, step: 0.1, min: 0, title: "extend each segment start/end by N seconds (video-edit breathing room)" });
  const showSpk = el("input", { type: "checkbox", checked: was.show_speakers });
  const onChange = el("input", { type: "checkbox", checked: was.label_on_change,
    title: "SRT: name the speaker only on a subtitle that follows another speaker's" });
  const txtTimes = el("input", { type: "checkbox", checked: was.txt_timestamps,
    title: "TXT: start each line with its start and end time. Off, with Show speakers off too, gives the text alone." });
  const safeCut = el("input", { type: "checkbox", checked: was.safe_cut });
  const warn = el("div", { className: "warn", style: "flex-basis:100%" });
  const checkNames = () => {
    const names = merged.segments.filter((s) => !container._disabled.has(s.speaker)).map((s) => s.speaker);
    const long = longSpeakerNames(names, { show_speakers: showSpk.checked, apply_limits: applyLimits.checked, chars_per_line: +cpl.value });
    warn.textContent = long.length ? `Long speaker name${long.length > 1 ? "s" : ""} for ${cpl.value} characters per line: ${long.map((n) => `"${n}" (${n.length + 2})`).join(", ")}. Consider Rename globally to shorten.` : "";
  };
  // How SRT times a line whose text you changed (its word timings no longer match the words).
  const editedTiming = el("select", { title: "SRT timing for lines whose text you edited", style: "min-width:180px" });
  EDITED_TIMING.forEach(([v, t]) => editedTiming.append(el("option", { value: v, textContent: t })));
  editedTiming.value = was.edited_timing;

  // Subtitle limits only apply to SRT; toggling off disables (and ignores) the limit fields.
  const syncLimits = () => [cpl, maxLines, minDur].forEach((n) => { n.disabled = !applyLimits.checked; });
  applyLimits.onchange = () => { syncLimits(); checkNames(); };
  syncLimits();
  cpl.oninput = showSpk.onchange = checkNames;
  checkNames();

  const exportOptions = () => ({
    apply_limits: applyLimits.checked,
    chars_per_line: +cpl.value, max_lines: +maxLines.value,
    min_duration: +minDur.value, show_speakers: showSpk.checked,
    pad_seconds: +pad.value, edited_timing: editedTiming.value, label_on_change: onChange.checked,
    txt_timestamps: txtTimes.checked, safe_cut: safeCut.checked,
  });
  const btn = el("button", { className: "primary", textContent: "Export" });
  // Export's refusals, on a line under the row, at the button's end of it.
  const fail = el("div", { className: "err", style: "flex-basis:100%; text-align:right" });
  // Where the last export went, on the line under that; kept for this transcript when the editor redraws.
  const done = el("div", { className: "export-done" });
  const showDone = (r) => {
    container._exported = { merged, ...r };
    if (!r.files) {
      done.replaceChildren(el("span", { className: "muted", textContent: "Downloaded by the browser, into its download " +
        "folder (the page can't tell which one). Fill in Folder to save straight into a folder." }));
      return;
    }
    // "Name.srt", or "Name.srt, .txt and .json"
    const names = r.files.map((f) => f.split(/[\\/]/).pop());
    const rest = names.slice(1).map((n) => n.slice(n.lastIndexOf(".")));
    const as = rest.length ? `${[names[0], ...rest.slice(0, -1)].join(", ")} and ${rest.at(-1)}` : names[0];
    const open = el("button", { className: "ghost", textContent: "Open folder", title: "Open this folder in the file explorer" });
    open.onclick = async () => {
      open.disabled = true;
      showError(open, "");
      try {
        const res = await fetchTO(`/api/export-folder/${r.folder_id}/open`, { method: "POST" }, 15000);
        if (!res.ok) showError(open, failText("open the folder", await errorText(res)));
      } catch { showError(open, failText("open the folder", "the server didn't answer")); }
      open.disabled = false;
    };
    done.replaceChildren(el("span", { className: "ok", textContent: `Saved to ${r.folder} as ${as}` }), open);
  };
  if (container._exported?.merged === merged) showDone(container._exported);
  // "Show the Export pop-up again", while "Don't show again" is in force.
  const again = el("button", { className: "ghost popup-again", textContent: "Show the Export pop-up again",
    title: "Export then shows its pop-up, with the preview and these settings, again", hidden: !exportPopupSkipped() });
  again.onclick = () => { try { localStorage.removeItem(SKIP_EXPORT_POPUP); } catch {} syncPopupAgain(); };
  // Writes the files with the settings in this panel (the pop-up changes them here).
  const write = async () => {
    fail.textContent = "";
    const options = exportOptions();
    const fmts = formats();
    if (!fmts.length) { fail.textContent = failText("export", "no format is ticked"); return; }
    // Drop toggled-off speakers (all formats) — the backend just renders what we send.
    const { segs } = exportState(container, merged);
    if (!segs.length) { fail.textContent = failText("export", "every speaker is toggled off, so there is nothing to export"); return; }
    done.replaceChildren();
    container._exported = null;
    const dir = folder.value.trim();
    const out = { ...merged, segments: segs }, base = filename.value || "transcript";
    const state = JSON.stringify(merged);
    try {
      if (!dir) { await downloadExport(out, fmts.join(","), base, options); container._saved = state; showDone({}); return; }
      const r = await saveExport(out, fmts, base, options, dir);
      container._saved = state;
      SAVED.export_folder = r.folder; saveSettings();
      showDone(r);
    } catch (e) { fail.textContent = failText("export", e.message); }
  };
  // The pop-up reads and changes these same fields, through the panel drawn last: including a speaker
  // again or the filler-word switch draws the editor, and so this panel, again while it is open.
  const fields = { apply_limits: applyLimits, chars_per_line: cpl, max_lines: maxLines, min_duration: minDur,
    pad_seconds: pad, show_speakers: showSpk, label_on_change: onChange, txt_timestamps: txtTimes,
    safe_cut: safeCut, edited_timing: editedTiming, folder };
  container._exportCtl = {
    get: () => ({ formats: formats(), options: exportOptions(), folder: folder.value.trim() }),
    // Set a field as if it were changed here: the panel's own handlers run, and it is saved as here.
    set: (name, value) => {
      const n = name === "formats" ? fmtBoxes[0] : fields[name];
      if (name === "formats") fmtBoxes.forEach((c) => { c.checked = value.includes(c.value); });
      else n[n.type === "checkbox" ? "checked" : "value"] = value;
      n.dispatchEvent(new Event("input", { bubbles: true }));
      n.dispatchEvent(new Event("change", { bubbles: true }));
    },
    write: () => write(),
  };
  btn.onclick = async () => {
    fail.textContent = "";
    if (!formats().length) { fail.textContent = failText("export", "no format is ticked"); return; }
    if (!exportState(container, merged).segs.length) { fail.textContent = failText("export", "every speaker is toggled off, so there is nothing to export"); return; }
    if (await confirmExport(container, merged)) container._exportCtl.write();
  };

  const field = (label, node, help) => el("label", { className: "field" }, el("span", { textContent: label }), node,
    help ? el("small", { className: "field-help", textContent: help }) : "");
  const panel = el("div", { className: "row", style: "margin:14px 0; padding-top:14px; border-top:1px solid var(--line)" },
    // A div, not field()'s <label>: a label around four boxes takes the first (SRT) as its own, so
    // SRT lit up when another format was hovered or pressed, and a click between them toggled it.
    el("div", { className: "field" }, el("span", { textContent: "Formats" }), el("div", { className: "row fmt-set" },
      ...fmtBoxes.map((c) => el("label", { className: "opt" }, c, c.value.toUpperCase())))),
    field("Filename", filename),
    el("div", { className: "field" }, el("span", { textContent: "Folder" }), el("div", { className: "row folder-set" }, folder, choose)),
    el("label", { className: "opt" }, applyLimits, "Subtitle limits"),
    field("Chars/line", cpl, HELP.cpl), field("Max lines", maxLines, HELP.maxLines), field("Min dur (s)", minDur, HELP.minDur),
    field("Pad (s)", pad, HELP.pad), field("Edited lines", editedTiming),
    el("label", { className: "opt" }, showSpk, "Show speakers"),
    el("label", { className: "opt" }, onChange, "Name only on speaker change"),
    el("label", { className: "opt" }, txtTimes, "Timestamps in TXT"),
    el("label", { className: "opt", title: SAFE_CUT_TITLE }, safeCut, "Safe cut times"),
    el("div", { className: "spacer" }), again, btn, fail, done, warn);
  panel.addEventListener("change", () => {
    (SAVED.export ||= {})[tabId] = changedExport({ formats: formats(), ...exportOptions() });
    saveSettings();
  });
  return panel;
}

// "Don't show again" in the Export pop-up, remembered in this browser only; each Export panel then
// offers "Show the Export pop-up again" (syncPopupAgain: all of them, so each follows a change made in another).
const SKIP_EXPORT_POPUP = "wm-skip-export-summary";
const exportPopupSkipped = () => { try { return localStorage.getItem(SKIP_EXPORT_POPUP) === "1"; } catch { return false; } };
const syncPopupAgain = () => document.querySelectorAll(".popup-again").forEach((b) => { b.hidden = !exportPopupSkipped(); });

// What Export writes from this editor now: the included lines (`segs`), and what the pop-up says about them.
function exportState(container, merged) {
  const segs = merged.segments.filter((s) => !container._disabled.has(s.speaker));
  const hidden = distinctSpeakers(merged).filter((s) => container._disabled.has(s));
  // With "Remove filler words" on, the server leaves out a line that held only filler words: the
  // pop-up counts the lines that are written.
  const fillerOnly = (s) => FILLERS.on && !!(s.text || "").trim() &&
    !cleanText(s.text, lineFillerWords(merged, s, FILLERS.words, FILLERS.mine)).trim();
  const written = segs.filter((s) => !fillerOnly(s));
  return { segs, hidden, lines: written.length, fillerOnly: segs.length - written.length,
    changed: written.filter((s) => changedByHand.has(s) || (s.flags || []).includes("edited")).length,
    untimed: written.filter((s) => (s.flags || []).includes("no_timing")).length,
    safe: written.filter((s) => s.safe_start != null && s.safe_end != null).length };
}

// New buttons in place of `box`'s old ones; the one in the focused one's place gets the keyboard focus.
function replaceButtons(box, buttons) {
  const at = [...box.children].indexOf(document.activeElement);
  box.replaceChildren(...buttons);
  if (at >= 0) box.children[at]?.focus();
}

// The Export pop-up: what will shape the export, each setting changeable here (they are the Export
// panel's own, so a change here is a change there), and a preview of the files as the server writes
// them. Resolves true to export. With "Don't show again", Export writes at once, unless lines have
// no timing.
function confirmExport(container, merged) {
  const ctl = () => container._exportCtl;
  const state = () => ({ ...ctl().get(), ...exportState(container, merged) });
  // Lines loaded without timing would be written at 00:00:00 in any format that carries times.
  const noTimingText = ({ formats, options: o, untimed }) => {
    const timed = formats.filter((f) => f !== "txt" || o.txt_timestamps).map((f) => f.toUpperCase());
    return untimed && timed.length
      ? `${untimed.toLocaleString()} line${untimed > 1 ? "s have" : " has"} no timing and will be written at 00:00:00 in ${timed.join(", ")}. ` +
        "Set Start and End on those lines first, or export TXT with Timestamps in TXT off."
      : "";
  };
  // "Don't show again" doesn't hide that warning.
  if (!noTimingText(state()) && exportPopupSkipped()) return Promise.resolve(true);

  let s = state();
  const set = (name, value) => { ctl().set(name, value); refresh(); };
  const box = (name, label, title) => {
    const c = el("input", { type: "checkbox", checked: s.options[name] });
    c.onchange = () => set(name, c.checked);
    return el("label", { className: "opt", title: title || "" }, c, label);
  };
  const num = (name, label, step, help) => {
    const n = el("input", { type: "number", value: s.options[name], step, min: 0, className: "num", title: help });
    n.oninput = () => set(name, n.value);
    return el("label", { className: "opt", title: help }, label, n);
  };
  const muted = () => el("span", { className: "muted" });

  const fmtBoxes = ["srt", "txt", "csv", "json"].map((f) => {
    const c = el("input", { type: "checkbox", value: f, checked: s.formats.includes(f) });
    c.onchange = () => set("formats", fmtBoxes.filter((b) => b.checked).map((b) => b.value));
    return c;
  });
  const fmtNote = muted();
  const folder = el("input", { value: s.folder, placeholder: "empty: the browser's download folder",
    title: "The folder Export writes into. Empty: the browser downloads the files instead." });
  folder.oninput = () => set("folder", folder.value);
  const choose = el("button", { className: "ghost", type: "button", textContent: "Choose folder…" });
  choose.onclick = async () => {
    const path = await pickFolder(choose);
    if (path) { folder.value = path; set("folder", path); }
  };
  const limits = box("apply_limits", "On");
  const limitNums = [num("chars_per_line", "Chars/line", 1, HELP.cpl), num("max_lines", "Max lines", 1, HELP.maxLines),
    num("min_duration", "Min (s)", 0.5, HELP.minDur)];
  const limitsNote = muted();
  const safeNote = muted();
  const edited = el("select", { title: "SRT timing for lines whose text you edited" });
  EDITED_TIMING.forEach(([v, t]) => edited.append(el("option", { value: v, textContent: t })));
  edited.value = s.options.edited_timing;
  edited.onchange = () => set("edited_timing", edited.value);
  const editedNote = muted();
  const txtNote = muted();
  const speakers = el("div", { className: "row spk-bar" });
  const drawSpeakers = () => replaceButtons(speakers, distinctSpeakers(merged).map((spk) => {
    const off = container._disabled.has(spk);
    const chip = el("button", { className: "spk-toggle" + (off ? " off" : ""), type: "button",
      title: off ? "Left out of the export: click to include" : "Click to leave out of the export" },
      el("span", { className: "spk-dot" }), el("span", { textContent: spk }));
    // As the editor's Include bar: it is the same choice, so the editor is drawn again.
    chip.onclick = () => { off ? container._disabled.delete(spk) : container._disabled.add(spk); renderEditor(container, merged); refresh(); };
    return chip;
  }));
  const fillerBox = el("input", { type: "checkbox", checked: !!FILLERS.on,
    title: "The app's \"Remove filler words\" setting (Settings), for every editor and export" });
  const fillerErr = el("span", { className: "err" });
  // While a change is saved, another click does nothing. Not `disabled`: that takes the keyboard focus away.
  let fillerSaving = false;
  fillerBox.onclick = (e) => { if (fillerSaving) e.preventDefault(); };
  fillerBox.onchange = async () => {
    fillerSaving = true;
    await setRemoveFillers(fillerBox.checked, fillerErr);
    fillerBox.checked = !!FILLERS.on;
    fillerSaving = false;
    refresh();
  };
  const fillerNote = muted();
  const linesVal = el("span", { className: "num-readout" }), changedVal = el("span", { className: "num-readout" });
  const warn = el("div", { className: "warn" });

  const rows = [
    ["Formats", el("div", { className: "row" }, ...fmtBoxes.map((c) => el("label", { className: "opt" }, c, c.value.toUpperCase())), fmtNote)],
    ["Save to", el("div", { className: "row folder-set" }, folder, choose)],
    ["Lines", linesVal],
    ["Subtitle limits", el("div", { className: "row" }, limits, ...limitNums, limitsNote)],
    ["Line times", el("div", { className: "row" }, box("safe_cut", "Safe cut times", SAFE_CUT_TITLE), safeNote)],
    ["Padding", el("div", { className: "row" }, num("pad_seconds", "Seconds", 0.1, HELP.pad))],
    ["Edited lines (SRT)", el("div", { className: "row" }, edited, editedNote)],
    ["Speaker names", el("div", { className: "row" }, box("show_speakers", "Show"),
      box("label_on_change", "In SRT only when the speaker changes"))],
    ["Timestamps in TXT", el("div", { className: "row" }, box("txt_timestamps", "On"), txtNote)],
    ["Hidden speakers", el("div", { className: "row" }, speakers, el("span", { className: "muted", textContent: "click a name to leave it out" }))],
    ["Filler words", el("div", { className: "row" }, el("label", { className: "opt" }, fillerBox, "Leave out"), fillerNote, fillerErr)],
    ["Lines edited, added or retimed", changedVal],
  ];

  // The preview: a tab per ticked format, in the boxes' order; what the server would write.
  const tabs = el("div", { className: "sample-tabs", role: "tablist" });
  const from = el("div", { className: "sample-from" });
  const sample = el("pre", { className: "export-sample", tabIndex: 0 });
  const pane = el("div", { className: "export-preview" }, tabs, from, sample);
  let previews = {}, shown = null, seq = 0, timer = 0;
  const drawSample = () => {
    const p = previews[shown];
    if (!p) return;
    from.textContent = p.from;
    sample.textContent = p.sample;
    sample.scrollTop = 0;
  };
  const drawTabs = () => {
    if (!s.formats.includes(shown)) shown = s.formats[0] || null;
    replaceButtons(tabs, s.formats.map((f) => {
      const t = el("button", { className: "ghost", type: "button", role: "tab", textContent: f.toUpperCase() });
      t.setAttribute("aria-selected", String(f === shown));
      t.onclick = () => { shown = f; drawTabs(); drawSample(); };
      return t;
    }));
  };
  // Asked at once on opening, then a moment after the last change; a reply to an older request is
  // dropped. The sample shown stays until the new one comes (dimmed meanwhile), so it doesn't flicker.
  const ask = () => {
    clearTimeout(timer);
    const mine = ++seq;
    if (!s.formats.length || !s.segs.length) {
      previews = {}; from.textContent = ""; pane.classList.remove("waiting");
      sample.textContent = !s.formats.length ? "Tick a format to see its preview." : "Every speaker is left out, so there is nothing to export.";
      return;
    }
    pane.classList.add("waiting");
    timer = setTimeout(async () => {
      let text;
      try {
        const res = await fetch("/api/export-preview", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ merged: { ...merged, segments: s.segs }, options: s.options, formats: s.formats }) });
        if (mine !== seq) return;
        if (res.ok) {
          const got = (await res.json()).previews;
          if (mine !== seq) return;
          previews = Object.fromEntries(got.map((p) => [p.format, p]));
        }
        else text = failText("show the preview", await errorText(res));
      } catch { text = failText("show the preview", "the server didn't answer"); }
      if (mine !== seq) return;
      pane.classList.remove("waiting");
      if (text) { from.textContent = ""; sample.textContent = ""; sample.append(el("span", { className: "err", textContent: text })); }
      else drawSample();
    }, seq === 1 ? 0 : 250);
  };

  const exportBtn = el("button", { className: "primary", value: "export", textContent: "Export" });
  function refresh() {
    s = state();
    const o = s.options, srt = s.formats.includes("srt");
    fmtNote.textContent = s.formats.length > 1 && !s.folder ? "(one zip)" : "";
    limitNums.forEach((l) => { l.querySelector("input").disabled = !o.apply_limits; });
    limitsNote.textContent = srt ? "" : "SRT only (not ticked)";
    safeNote.textContent = !o.safe_cut || s.safe === s.lines ? ""
      : `on ${s.safe.toLocaleString()} of ${s.lines.toLocaleString()} lines; the rest have none and keep their own`;
    editedNote.textContent = srt ? "" : "SRT only (not ticked)";
    txtNote.textContent = s.formats.includes("txt") ? "" : "TXT only (not ticked)";
    fillerNote.textContent = FILLERS.on && s.fillerOnly
      ? `with ${s.fillerOnly.toLocaleString()} line${s.fillerOnly > 1 ? "s" : ""} that held nothing else` : "";
    linesVal.textContent = s.lines.toLocaleString();
    changedVal.textContent = s.changed.toLocaleString();
    drawSpeakers();
    const noTiming = noTimingText(s);
    warn.textContent = noTiming;
    warn.hidden = !noTiming;
    exportBtn.disabled = !s.formats.length || !s.segs.length;
    drawTabs();
    ask();
  }

  const skip = el("input", { type: "checkbox" });
  const dlg = el("dialog", { className: "export-summary" },
    el("h2", { textContent: "Export" }),
    el("div", { className: "export-body" },
      el("dl", {}, ...rows.flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", {}, v)])), pane),
    warn,
    el("form", { method: "dialog", className: "row" },
      el("label", { className: "opt" }, skip, "Don't show again"), el("div", { className: "spacer" }),
      el("button", { className: "ghost", value: "back", textContent: "Back" }), exportBtn));
  document.body.append(dlg);
  refresh();
  return new Promise((resolve) => {
    dlg.onclose = () => {
      clearTimeout(timer);
      seq++;
      const go = dlg.returnValue === "export";
      if (go && skip.checked) { try { localStorage.setItem(SKIP_EXPORT_POPUP, "1"); } catch {} syncPopupAgain(); }
      dlg.remove();
      resolve(go);
    };
    dlg.showModal();
    exportBtn.focus();
  });
}

// Writes the files into `folder` through the server (the same bytes as the download); resolves to
// { folder, folder_id, files }. Throws the reason when the server refuses or doesn't answer.
async function saveExport(merged, formats, filename, options, folder) {
  let res;
  try {
    res = await fetch("/api/export-to-folder", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ merged, options, filename, folder, formats }),
    });
  } catch { throw new Error("the server didn't answer"); }
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

// `format` is one format or several, comma-separated (the server zips several). Throws the reason
// when the server refuses or doesn't answer.
async function downloadExport(merged, format, filename, options) {
  let res;
  try {
    res = await fetch(`/api/export?format=${format}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ merged, options, filename }),
    });
  } catch { throw new Error("the server didn't answer"); }
  if (!res.ok) throw new Error(await errorText(res));
  const blob = await res.blob();
  const a = el("a", { href: URL.createObjectURL(blob), download: `${filename}.${format.includes(",") ? "zip" : format}` });
  document.body.append(a); a.click(); a.remove();
}

// =======================================================================================
// Transcribe & Merge tab
// =======================================================================================
const uploaded = [];  // [{file_id, source, folder, path}]

// Declared before initTranscribeTab() runs — it calls syncDetect() immediately at load.
const MERGE_THRESHOLD_IDS = ["opt-backchannel", "opt-bc-words", "opt-overlap", "opt-bleed-win", "opt-bleed-sim", "opt-bleed-ratio"];

(function initTranscribeTab() {
  $("#choose-btn").onclick = () => browseFiles($("#choose-btn"));
  $("#choose-more").onclick = () => browseFiles($("#choose-more"));
  $("#transcribe-over").onclick = startOver;
  $("#run-btn").onclick = runPipeline;
  const detect = $("#opt-detect");
  const syncDetect = () => MERGE_THRESHOLD_IDS.forEach((id) => { $(`#${id}`).disabled = !detect.checked; });
  detect.onchange = syncDetect;
  syncDetect();
})();

// A failed run's red line is about the files as they were: once the list changes, it goes.
function dropRunError() {
  if (!$("#run-btn").disabled && $("#progress-msg").classList.contains("err")) $("#progress-wrap").classList.remove("show");
}

async function startOver() {
  const box = $("#editor-transcribe");
  if (refusedByRun($("#input-panel .panel-head"), "#run-btn", "#cancel-job")) return;
  if (!(await mayDrop("Start over?", "Start over", unexported(box)))) return;
  uploaded.length = 0;
  renderSources();
  emptyEditor(box);
  $("#progress-wrap").classList.remove("show", "finished");
  $("#path-err").textContent = $("#input-err").textContent = "";
  $("#input-panel").style.display = $("#options-panel").style.display = "none";
  $("#transcribe-entry").style.display = "";
  $("#choose-btn").focus();
}

function registerItems(items) {
  items.forEach((it) => uploaded.push(it));
  dropRunError();
  renderSources();
  $("#transcribe-entry").style.display = "none";
  $("#input-panel").style.display = "";
  $("#options-panel").style.display = "";
}

async function browseFiles(btn) {
  btn = btn || $("#choose-btn");
  // The start screen is hidden once a file is in, so a later picker's message goes in the Input panel.
  const err = btn.id === "choose-more" ? $("#input-err") : $("#path-err");
  $("#path-err").textContent = $("#input-err").textContent = "";
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = "Opening file picker…";
  try {
    const res = await fetch("/api/browse", { method: "POST" });
    if (!res.ok) { err.textContent = failText("open the file picker", await errorText(res)); return; }
    const { items, refused } = withAudio(await res.json());
    err.textContent = refused;
    if (items.length) registerItems(items);
  } catch { err.textContent = failText("open the file picker", "the server didn't answer"); }
  finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

// FR-TK-3: per-track audition. One clip plays at a time. item: the file's entry in `uploaded`.
let currentAudio = null;
function auditionBtn(item, trackIndex) {
  const btn = el("button", { className: "ghost icon-only", title: "Audition track" });
  setIcon(btn, "play");
  const url = () => `/api/audition/${item.file_id}/${trackIndex}`;
  const audio = new Audio(url());
  // Icon follows the audio's real state, so spacebar pause/resume keeps it in sync.
  audio.onplay = () => { setIcon(btn, "pause"); wmTransport.set(htmlPlayer(audio)); };
  audio.onpause = () => setIcon(btn, "play");
  audio.onended = () => setIcon(btn, "play");
  // A sample that can't load: the server may have restarted and forgotten the file. Register it
  // again and play once more.
  const play = () => audio.play().catch(async (e) => {
    if (e.name !== "NotSupportedError") return;
    const fail = (why) => { audio.pause(); showError(btn, failText("play the track", why)); };   // paused: the next press tries again
    try { await renewFile(item); } catch (er) { fail(failReason(er)); return; }
    audio.src = url();
    if (currentAudio === audio) audio.play().catch(async (e) => {
      if (e.name === "NotSupportedError") fail(await audioRefusal(url()));
    });
  });
  btn.onclick = () => {
    showError(btn, "");
    if (currentAudio && currentAudio !== audio) { currentAudio.pause(); currentAudio.currentTime = 0; }
    audio.paused ? (currentAudio = audio, play()) : audio.pause();
  };
  return btn;
}

// A track's speaker name box. Before a run it just sets the name; after a run, changing it also
// renames that track's speaker in the transcript below (like Rename globally). A rename called off puts
// the name it had back in the box. item: the track's file.
function speakerInput(item, t) {
  const spk = el("input", { value: t.speaker });
  spk._t = t;
  spk.oninput = () => { t.speaker = spk.value; };
  spk.onfocus = () => { spk._was = t.speaker; };
  spk.onchange = async () => {
    const was = spk._was;
    spk._was = t.speaker;                                      // Enter keeps the focus
    if (await renameTrackInResult(item, t, was)) return;
    spk.value = spk._was = was;
    spk.dispatchEvent(new Event("input", { bubbles: true }));   // sets t.speaker, and the notes that show names
  };
  return spk;
}

// "Picks up bleed from" on a track row of a file with two or more tracks (Transcribe & Merge and Batch):
// the other tracks of the file whose voices this track's microphone also hears, kept in t.bleed_from
// (their track_index). Where such a pair reads as a possible bleed, the merge marks the source track's
// line preferred instead of the louder one. Folded: a short summary that opens a small list of the other
// tracks by name; `refresh()` on it re-reads the names after one is typed.
function bleedFromControl(tracks, t) {
  const name = (o) => o.speaker.trim() || `track ${o.track_index + 1}`;
  const sum = el("summary", { title: "Say so when this track's microphone also hears another track: a person "
    + "sitting near it, or speakers playing the desktop or call audio. Where the two give the same words at "
    + "once, the line on the track chosen here is marked preferred, however loud each one is. Nothing is removed." });
  const list = el("div", { className: "bleed-list" });
  const box = el("details", { className: "bleed-from" }, sum, list);
  box.refresh = () => {
    const from = tracks.filter((o) => o !== t && (t.bleed_from || []).includes(o.track_index));
    sum.textContent = from.length ? `Picks up bleed from ${from.map(name).join(", ")}` : "Picks up bleed from: none";
    sum.classList.toggle("muted", !from.length);
  };
  box.ontoggle = () => {
    if (!box.open) return;
    list.replaceChildren(...tracks.filter((o) => o !== t).map((o) => {
      const cb = el("input", { type: "checkbox", checked: (t.bleed_from || []).includes(o.track_index) });
      cb.onchange = () => {
        const rest = (t.bleed_from || []).filter((k) => k !== o.track_index);
        t.bleed_from = cb.checked ? [...rest, o.track_index] : rest;
        box.refresh();
      };
      return el("label", { className: "opt" }, cb, name(o),
        el("span", { className: "muted", textContent: `track ${o.track_index + 1}` }));
    }));
  };
  box.refresh();
  return box;
}
// A click outside an open "Picks up bleed from" list, or Escape, folds it again.
document.addEventListener("click", (e) => document.querySelectorAll("details.bleed-from[open]")
  .forEach((d) => { if (!d.contains(e.target)) d.open = false; }));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.querySelectorAll("details.bleed-from[open]").forEach((d) => { d.open = false; });
});
const refreshBleedNames = (box) => box.addEventListener("input",
  () => box.querySelectorAll("details.bleed-from").forEach((d) => d.refresh()));

// Ticked tracks of one file with the same speaker name (#43), such as a raw and a processed recording of
// one microphone: the server puts the track number on each one's name ("Host (track 2)"), so their lines
// can be told apart. As track_names in backend/app/speaker_names.py: the page only shows what the names
// will be. Names compare without the spaces around them, upper and lower case alike; unticked tracks
// don't count. The name each of the file's tracks gets, in order.
const nameKey = (name) => name.trim().toLowerCase();
function trackNames(tracks) {
  const typed = tracks.filter((t) => t.selected !== false).map((t) => nameKey(t.speaker));
  return tracks.map((t) => {
    let name = t.speaker;
    if (t.selected === false || typed.filter((k) => k === nameKey(name)).length < 2) return name;
    name = name.trim();
    while (typed.includes(nameKey(name))) name = `${name} (track ${t.track_index + 1})`.trim();
    return name;
  });
}
// Says under a file's tracks, in `box`, what same-named tracks will be called, while names are typed and
// tracks ticked.
function noteSameNames(box, source) {
  const note = el("div", { className: "muted same-names" });
  box.append(note);
  const check = () => {
    const names = trackNames(source.tracks).filter((name, i) => name !== source.tracks[i].speaker);
    note.textContent = names.length ? `Tracks with the same name get their track number in the transcript: ${names.join(", ")}.` : "";
    note.hidden = !names.length;
  };
  box.addEventListener("input", check);
  box.addEventListener("change", check);
  check();
}

// The names a label can have been made from, longest first, or [] when `name` isn't one (as _plain_names
// in speaker_names.py): in a transcript that records its files, the number must be that of a ticked track
// with this name. "Host (track 2) (track 2)" can have been made from "Host (track 2)" or from "Host".
const tickedTracks = (src) => (src.tracks || []).filter((t) => t.selected !== false);
function plainNames(name, sources) {
  const m = /^(.+?)( \(track ([0-9]+)\))\2*$/s.exec(name);
  if (!m || (sources.length && !sources.some((src) => tickedTracks(src)
    .some((t) => t.speaker === name && t.track_index === +m[3] - 1)))) return [];
  const out = [], tail = m[2];
  while (name.endsWith(tail) && name.length > tail.length) out.push(name = name.slice(0, -tail.length));
  return out;
}
// Once the lines of speaker `removed` are gone: [the one label left of those that shared its name, that
// name, which it can have again], or null (as dropped_label in speaker_names.py): `removed` had no label,
// two or more are left or none is, or another track has the name by now.
function droppedLabel(merged, removed) {
  const sources = merged.sources || [], names = distinctSpeakers(merged);
  // Each name `removed` can have been made from; the one label left with that name too.
  const left = new Map();
  for (const want of plainNames(removed, sources))
    for (const n of names)
      for (const plain of plainNames(n, sources))
        if (nameKey(plain) === nameKey(want)) left.set(`${n}\n${plain}`, [n, plain]);
  if (left.size !== 1) return null;
  const [label, plain] = [...left.values()][0];
  const others = sources.length ? sources.map(tickedTracks).filter((ts) => ts.some((t) => t.speaker === label))
    .flat().map((t) => t.speaker || "") : names;
  return others.some((n) => nameKey(n) === nameKey(plain)) ? null : [label, plain];
}

// A speaker renamed on every line, and in the tracks and recorded languages too (as edit-lines' rename),
// so each line keeps its filler word list. Whether any line had that name.
function renameSpeaker(merged, oldName, newName) {
  let hit = false;
  merged.segments.forEach((s) => { if (s.speaker === oldName) { s.speaker = newName; hit = true; } });
  (merged.sources || []).forEach((src) => (src.tracks || []).forEach((t) => {
    if (t.speaker === oldName) t.speaker = newName;
  }));
  (merged.languages || []).forEach((x) => { if (x && x.speaker === oldName) x.speaker = newName; });
  return hit;
}

// Rename a speaker in an editor's transcript (renameSpeaker), and with it the Include toggles and the
// speaker -> track map that per-line playback stamps new lines from. Lines already stamped keep their
// track (segTrack). A name another speaker has already keeps that speaker's toggle and track. Whether any
// line had the old name; the caller draws the editor again.
function renameInEditor(box, oldName, newName) {
  if (oldName === newName) return false;
  const joins = distinctSpeakers(box._merged).includes(newName);
  if (!renameSpeaker(box._merged, oldName, newName)) return false;
  if (box._disabled.delete(oldName) && !joins) box._disabled.add(newName);
  const map = box._preview && box._preview.trackOf;
  if (map && oldName in map) {
    if (!joins || !(newName in map)) map[newName] = map[oldName];
    delete map[oldName];
  }
  return true;
}

// The speaker besides `oldName` who has the name `newName` already, as the lines have it, or null (as
// other_speaker in speaker_names.py): renaming `oldName` to it would join the two.
function otherSpeaker(merged, oldName, newName) {
  const same = distinctSpeakers(merged).filter((s) => s !== oldName && nameKey(s) === nameKey(newName));
  return same.includes(newName) ? newName : same[0] ?? null;
}
// renameInEditor, asking first when it would join two speakers for good; their lines then all get the name
// as the other speaker has it. False when that was called off, and nothing changed.
// shown: the name the question gives `oldName`, when it isn't its own; that question opens by itself, maybe
// under a key meant for something else, so it starts on Cancel.
async function askToRename(box, oldName, newName, shown) {
  const merged = box._merged, other = otherSpeaker(merged, oldName, newName);
  if (other !== null) {
    const lines = (who) => { const n = merged.segments.filter((s) => s.speaker === who).length; return `${n.toLocaleString()} line${n === 1 ? "" : "s"}`; };
    const answer = confirmBox(`Join "${shown || oldName}" (${lines(oldName)}) with "${other}" (${lines(other)})? This transcript already has a ` +
      `speaker "${other}". All these lines get that name and can't be separated again.`, "Join speakers", true);
    if (shown) [...document.querySelectorAll(".confirm-box [value=cancel]")].at(-1).focus();
    if (!(await answer)) return false;
    if (box._merged !== merged) return false;         // a run that ended meanwhile put another transcript here
  }
  renameInEditor(box, oldName, other ?? newName);
  return true;
}

// A track's name box changed after a run, from `was`: rename that track's speaker in the Transcribe & Merge
// result, also where its name has the track number on it there ("Host (track 2)" for a track named Host):
// the transcript's own record of the track has the name. As in Rename globally, the same name in other
// joined files is renamed with it. Where another track of the file has the new name there, this one gets
// its track number on it, as in a run, so the two stay apart. Nothing changes for a track with no lines
// (removed, or silent), or one that was renamed some other way since (Rename globally, the same name's box
// on another joined file), so that name isn't written over. A speaker of another joined file (or one only
// given to single lines) may have the new name: askToRename then asks. False when that was called off.
// While a run is going, nothing changes yet: renameTypedMeanwhile, which gives `box` and `shown`, does it then.
async function renameTrackInResult(item, t, was, box = $("#editor-transcribe"), shown) {
  if (box._sent && !shown) return true;
  const merged = box._merged, name = t.speaker.trim();
  const src = merged && (merged.sources || [])[(box._ran || []).indexOf(item)];
  const track = src && tickedTracks(src).find((o) => o.track_index === t.track_index);
  const speaking = merged ? distinctSpeakers(merged) : [];
  if (!track || !name || !speaking.includes(track.speaker)) return true;
  if (![track.speaker, ...plainNames(track.speaker, merged.sources || [])].some((n) => nameKey(n) === nameKey(was))) return true;
  const taken = tickedTracks(src).filter((o) => o !== track && speaking.includes(o.speaker))
    .flatMap((o) => [o.speaker, ...plainNames(o.speaker, merged.sources || [])]).map(nameKey);
  let newName = name;
  while (taken.includes(nameKey(newName))) newName += ` (track ${t.track_index + 1})`;
  if (newName === track.speaker) return true;
  if (!(await askToRename(box, track.speaker, newName, shown))) return false;
  if (!shown) renderEditor(box, merged);
  return true;
}

// The names typed in the tracks' boxes while a run was going, put in `box`'s transcript when it ends, by the
// rules of a name typed after a run. box._sent: track -> the name the run got. All the old names are given up
// before the first new one is given, so two tracks that swapped names don't clash. The caller draws the
// editor. Whether anything changed.
async function renameTypedMeanwhile(box) {
  const merged = box._merged, sent = box._sent;
  let any = false;
  // Again until nothing is new: a question takes the cursor out of a box, which finishes the name in it.
  for (;;) {
    const changed = [], typing = document.activeElement;
    (merged ? box._ran || [] : []).forEach((item, i) => item.source.tracks.forEach((t) => {
      const was = sent.get(t), name = typing?._t === t ? typing._was : t.speaker;   // still typing: the name before that
      if (was == null || name.trim() === was.trim()) return;
      sent.set(t, name);
      const o = tickedTracks((merged.sources || [])[i] || {}).find((x) => x.track_index === t.track_index);
      if (!o || !name.trim() || !distinctSpeakers(merged).includes(o.speaker) || changed.some((c) => c.old === o.speaker)) return;
      if ([o.speaker, ...plainNames(o.speaker, merged.sources)].some((n) => nameKey(n) === nameKey(was)))
        changed.push({ item, t, was, name, old: o.speaker });
    }));
    if (!changed.length) return any;
    any = true;
    changed.forEach((c, i) => renameInEditor(box, c.old, c.given = `\u0000${i}`));
    for (const { item, t, was, name, old, given } of changed) {
      if (await renameTrackInResult(item, { track_index: t.track_index, speaker: name }, given, box, old)) continue;
      // Called off: the name it had, in the transcript (with its number, if another track has that by now) and in its box.
      let back = old;
      while (otherSpeaker(merged, given, back) !== null) back += ` (track ${t.track_index + 1})`;
      renameInEditor(box, given, back);
      sent.set(t, was);
      t.speaker = was;
      const input = [...document.querySelectorAll("#sources input")].find((n) => n._t === t);
      if (input) { input.value = input._was = was; input.dispatchEvent(new Event("input", { bubbles: true })); }
    }
  }
}

function renderSources() {
  const root = $("#sources");
  root.innerHTML = "";
  uploaded.forEach((it, idx) => {
    const box = el("div", { className: "source" });
    const rm = el("button", { className: "ghost icon-only danger", title: "Remove file", style: "margin-left:auto" }, icon("close"));
    rm.onclick = () => {
      if (uploaded.length === 1) { startOver(); return; }   // the last one: back to the empty start screen
      uploaded.splice(idx, 1);
      dropRunError();
      renderSources();
    };
    box.append(el("div", { className: "name" },
      el("span", { textContent: it.source.filename }),
      el("span", { className: "dur", textContent: fmtElapsed(it.source.duration) }), rm));

    // FR-TK-4: track selector only when more than one stream.
    if (it.source.tracks.length > 1) {
      it.source.tracks.forEach((t) => {
        const sel = el("input", { type: "checkbox", checked: t.selected });
        sel.onchange = () => { t.selected = sel.checked; };
        const spk = speakerInput(it, t);
        box.append(el("div", { className: "track-row" },
          sel, el("span", { className: "ti", textContent: `track ${t.track_index + 1}` }),
          spk, auditionBtn(it, t.track_index), bleedFromControl(it.source.tracks, t)));
      });
      refreshBleedNames(box);
      noteSameNames(box, it.source);
    } else {
      const t = it.source.tracks[0];
      box.append(el("div", { className: "track-row" },
        el("span", { className: "ti", textContent: "speaker" }),
        speakerInput(it, t), auditionBtn(it, t.track_index)));
    }

    // sequence order (UC2) — only shown with multiple files
    if (uploaded.length > 1) {
      if (!it.orderSet) it.source.sequence = idx;   // auto-number until the user types an order
      const seq = el("input", { type: "number", value: it.source.sequence, style: "width:60px" });
      seq.onchange = () => { it.source.sequence = +seq.value; it.orderSet = true; };
      box.append(el("div", { className: "track-row" },
        el("span", { className: "ti", textContent: "order" }), seq));
    }
    root.append(box);
  });
}

function gatherOptions() {
  return {
    detect_conflicts: $("#opt-detect").checked,
    backchannel_render: $("#opt-backchannel").value,
    backchannel_max_words: +$("#opt-bc-words").value,
    overlap_min_seconds: +$("#opt-overlap").value,
    bleed_window_seconds: +$("#opt-bleed-win").value,
    bleed_similarity: +$("#opt-bleed-sim").value,
    bleed_prefer_ratio: +$("#opt-bleed-ratio").value,
  };
}

async function runPipeline() {
  if (!(await mayDrop("Transcribe again?", "Transcribe again", unexported($("#editor-transcribe"), true)))) return;
  const files = [...uploaded];                        // the run's files, as they are now
  const sent = new Map();                             // track -> the name the run gets (see renameTypedMeanwhile)
  // In the order the transcript records them (merged.sources), so a track's name box finds its track.
  const ran = [...files].sort((a, b) => (a.source.sequence || 0) - (b.source.sequence || 0));
  const sources = () => files.map((it) => ({
    file_id: it.file_id,
    sequence: it.source.sequence || 0,
    tracks: it.source.tracks.map((t) => sent.set(t, t.speaker) && ({
      track_index: t.track_index, speaker: t.speaker, selected: t.selected !== false,
      bleed_from: t.bleed_from || [],
    })),
  }));
  const runBtn = $("#run-btn");
  runBtn.disabled = true;
  $("#progress-wrap").classList.add("show");
  $("#progress-wrap").classList.remove("finished");
  stageReached = -1;
  setProgress(0, "starting…");

  const body = { options: gatherOptions(), language: $("#opt-language").value || null,
                 word_timing: $("#opt-word-timing").checked };
  let res;
  try {
    // A file the server no longer knows (it restarted) is registered again by its path first.
    res = await withFiles(files, () => fetchTO("/api/transcribe", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sources: sources(), ...body }),
    }, 30000));
  } catch (e) {
    setProgress(0, failText("start the run", failReason(e)), true, "ended");
    runBtn.disabled = false; return;
  }
  if (!res.ok) { setProgress(0, failText("start the run", await errorText(res)), true, "ended"); runBtn.disabled = false; return; }
  const { job_id, card_note } = await res.json();
  $("#editor-transcribe")._sent = sent;
  pollJob(job_id, runBtn, ran, card_note);
}

// The run's gpu_warning (another program holds so much of the graphics card that the run is squeezed)
// and gpu_released_at_end (the run unloaded its models when it ended), under the run's progress, with its
// language_warning (the language chosen in the Language menu isn't the one spoken) on a line of its own.
// cardNote: the hint a run starts with when its model is too big for the card, shown while it runs.
const CARD_FREED = "WhisperMerger unloaded its models when the run ended, to give the card back.";
function showGpuNote(box, p, cardNote) {
  box.replaceChildren();
  if (p.gpu_warning) box.append(el("span", { textContent: `${capFirst(p.gpu_warning)}.` }));
  if (p.gpu_released_at_end) box.append(el("span", { className: "freed", textContent: (p.gpu_warning ? " " : "") + CARD_FREED }));
  if (p.language_warning) box.append(el("div", { textContent: p.language_warning }));
  if (cardNote && (p.status === "pending" || p.status === "queued" || p.status === "running"))
    box.append(el("div", { className: "hint", textContent: cardNote }));
  box.hidden = !box.childNodes.length;
}
window.showGpuNote = showGpuNote;

// ran: the run's files, in the transcript's order. The page's list may be another one by the time it ends.
function pollJob(jobId, runBtn, ran, cardNote) {
  let fails = 0;
  const box = $("#editor-transcribe"), putBack = setAside(box);
  const logBtn = $("#job-log");                        // this run's entries in the server log
  logBtn.hidden = false; logBtn.onclick = () => logShowRun(jobId);
  showGpuNote($("#progress-gpu"), {});                 // a new run: nothing found on the card yet
  const cancelBtn = $("#cancel-job");
  // A refused Pause, Resume or Cancel: on a line under the bar and its buttons (no room beside them).
  const controlErr = (msg) => showError($("#progress-wrap .progress-line"), msg, "div");
  controlErr("");
  let canceling = false;                               // a cancel is under way: Pause is off too
  cancelBtn.style.display = ""; cancelBtn.disabled = false; cancelBtn.textContent = "Cancel";
  cancelBtn.onclick = async () => {
    canceling = pauseBtn.disabled = true;
    cancelBtn.disabled = true; cancelBtn.textContent = "Canceling…";
    if (!await sendControl(`/api/cancel/${jobId}`, "cancel", controlErr)) {
      canceling = pauseBtn.disabled = false;
      cancelBtn.disabled = false; cancelBtn.textContent = "Cancel";
    }
  };
  const pauseBtn = $("#pause-job");
  let paused = false;                                  // last-known server pause state
  pauseBtn.style.display = ""; pauseBtn.disabled = false; pauseBtn.textContent = "Pause";
  pauseBtn.onclick = async () => {
    pauseBtn.disabled = true;
    const action = paused ? "resume" : "pause";        // toggle against the known state
    pauseBtn.textContent = paused ? "Resuming…" : "Pausing…";
    if (!await sendControl(`/api/${action}/${jobId}`, action, controlErr)) {
      pauseBtn.disabled = canceling; pauseBtn.textContent = paused ? "Resume" : "Pause";
    }
  };
  const finish = () => {
    runBtn.disabled = false;
    showError($("#input-panel .panel-head"), "", "div");   // Start over was refused for this run
    cancelBtn.style.display = "none"; cancelBtn.textContent = "Cancel";
    pauseBtn.style.display = "none"; pauseBtn.textContent = "Pause"; pauseBtn.disabled = false;
    putBack();
    // With no new transcript, the names typed during the run are for the one that is back.
    if (box._sent) renameTypedMeanwhile(box).then((any) => { box._sent = null; if (any) renderEditor(box, box._merged); });
  };
  const tick = async () => {
    let p;
    try {
      const r = await fetchTO(`/api/progress/${jobId}`);
      if (r.status >= 400 && r.status < 500) {         // refused for good (the run is gone after a server restart)
        setProgress(null, "The server no longer knows this run, probably because it restarted. Press Transcribe & Merge to run it again.", true, "ended");
        finish(); return;
      }
      if (!r.ok) throw new Error(await errorText(r));
      p = await r.json();
      fails = 0;
    } catch (e) {
      // No answer: the server is busy (the first run loads models) or not running. Keep asking, never freeze.
      $("#progress-msg").textContent = waitingText(e, ++fails);
      $("#progress-msg").classList.toggle("err", serverGone(e));
      setTimeout(tick, 1200);
      return;
    }
    paused = !!p.paused;                               // sync the toggle to the server
    pauseBtn.disabled = canceling;
    pauseBtn.textContent = p.paused ? "Resume" : "Pause";
    // Two-stage feedback: pause is requested but the current stage hasn't finished (GPU still busy)
    // vs fully parked (GPU released). The backend sends "paused · GPU released" once freed.
    const msg = (p.paused && !p.gpu_freed) ? "Pausing… (finishing the current track)"
      : labelPercents(capFirst(p.message || p.status));
    const ended = p.status === "done" || p.status === "canceled" || p.status === "error";
    // A run waiting for the user's answer holds its bar. "Done in 1m 04s" has its time in it already.
    setProgress(p.progress, `${msg}${p.elapsed && !ended ? " · " + fmtElapsed(p.elapsed) : ""}`, false,
      ended ? "ended" : p.paused && p.gpu_freed ? "paused" : "run", p.question ? p.progress : p.step_end);
    showQuestion($("#progress-msg"), p.question, `/api/answer/${jobId}`);
    showGpuNote($("#progress-gpu"), p, cardNote);
    if (p.status === "done") {
      refreshCacheStats();
      try {
        const rr = await fetchTO(`/api/result/${jobId}`);
        if (!rr.ok) {                                  // e.g. the server restarted and lost the job: say so, keep the panel closed
          setProgress(1, "The run is done, but the server no longer has its transcript, probably because it restarted. Press Transcribe & Merge to run it again.", true, "done");
          finish(); return;
        }
        const merged = await rr.json();
        if (box._sent) await renameTypedMeanwhile({ _merged: merged, _ran: ran, _sent: box._sent, _disabled: new Set() });
        $("#result-panel").style.display = "";
        // preview audio only when one source (merged timeline == that file's timeline).
        // trackOf maps speaker → audio-stream index so a per-line preview plays just that mic.
        // It follows the file's entry, so both use the same id once it's registered again after a restart.
        const it = ran[0];
        const preview = ran.length === 1
          ? { get file_id() { return it.file_id; }, renew: () => renewFile(it), duration: it.source.duration,
              trackOf: trackOf(merged) }
          : null;
        box._ran = ran;
        exportFolder.set(merged, it.folder || "");   // beside the (first) recording
        renderEditor(box, merged, preview);
        // Collapse to one line: "Done in 4m 12s · 2 tracks".
        const tracks = merged.sources.reduce((n, src) => n + tickedTracks(src).length, 0);
        // Every track came from the cache: say so, where "Done in 0s" would read as if nothing ran.
        // p.language: what Auto-detect chose and how sure it was, e.g. "English 97%".
        setProgress(1, `${p.reused ? "Reused saved result" : `Done in ${fmtElapsed(p.elapsed)}`} · ${tracks} track${tracks === 1 ? "" : "s"}${p.language ? " · " + sayCertainty(p.language) : ""}`, false, "done");
        $("#progress-wrap").classList.add("finished");
      } catch (e) { $("#result-panel").style.display = "none"; setProgress(1, failText("show the result", e.message), true, "done"); }
      finish();
      return;
    }
    if (p.status === "canceled") { setProgress(p.progress, capFirst(p.message || "canceled"), false, "ended"); finish(); return; }
    if (p.status === "error") { setProgress(p.progress, failText("finish the run", p.error), true, "ended"); finish(); return; }
    setTimeout(tick, 500);
  };
  tick();
}

// The server's running line can end in two bare percentages ("… · Speaker 1 · English 97% · 45%"):
// how sure Auto-detect is of the language, and how much of that track is transcribed. The page says
// which is which. A language chosen by hand comes with no certainty.
const sayCertainty = (note) => note.replace(/\d+%/g, "$& sure");
window.sayCertainty = sayCertainty;
// Only the places where the server puts the certainty are touched, so a percent in a speaker's or a
// file's name, a download's progress or a question's own "97% sure" stays as it is.
function labelPercents(msg) {
  const parts = msg.split(" · ");
  // A finished Batch row: "done in 8s", then what was detected.
  if (/^(done in |reused saved result$)/i.test(parts[0])) return [parts[0], ...parts.slice(1).map(sayCertainty)].join(" · ");
  // "Transcribing track 1/2", the speaker, [what was detected], [the model writing the text], the share done.
  if (/^Transcribing track \d+\/\d+$/.test(parts[0])) {
    for (let k = 2; k < parts.length - 1; k++) parts[k] = sayCertainty(parts[k]);
    if (parts.length > 2) parts[parts.length - 1] = parts.at(-1).replace(/^\d+%$/, "$& transcribed");
    return parts.join(" · ");
  }
  // A Batch file, [its name], "track 1/2", the speaker, [what was detected], […]
  const at = parts.findIndex((p) => /^track \d+\/\d+$/.test(p)) + 2;
  if (at > 1 && at < parts.length) parts[at] = sayCertainty(parts[at]);
  // Label Track: "Transcribing Speaker 1 (1/2)", [what was detected], [the model writing the text].
  return parts.join(" · ").replace(/^(Transcribing .*\(\d+\/\d+\) · [^·]+ \d+%)( · |$)/, "$1 sure$2");
}
window.labelPercents = labelPercents;
// A running Batch row's line says what is happening now; the row's own percentage is in its heading.
// The server's line has the track ("track 1/2" on a file, "Transcribing track 1/2" on a project joined
// into one transcript), the speaker, what Auto-detect chose, and on a joined project the share of the
// track done, or "word timing" once the track is transcribed; a project's line starts with the name of
// the file it is on. Here it reads "Track 1 of 2 · Speaker 1 · 45% transcribed · English 97% sure"
// ("· word timing" in place of the share), anything else (waiting for another run) after it.
// A line with no track in it (extracting audio, paused, a question, a download) reads as before.
// `names`: the project's files; the one its line starts with stays as it is written.
function batchNow(msg, names = []) {
  const name = names.find((n) => (msg || "").startsWith(`${n} · `));
  if (name) return `${name} · ${batchNow(msg.slice(name.length + 3))}`;
  const parts = (msg || "").split(" · ");
  const at = parts.findIndex((p) => /^(Transcribing )?track \d+\/\d+$/i.test(p));
  if (at < 0 || at + 1 >= parts.length) return labelPercents(capFirst(msg || ""));
  const [, n, of] = parts[at].match(/(\d+)\/(\d+)$/);
  const rest = parts.slice(at + 2);
  const isStep = (p) => /^\d+%$/.test(p) || p === "word timing";
  const share = rest.filter(isStep);
  const other = rest.filter((p) => !isStep(p));
  const lang = other.length && !/^waiting /.test(other[0]) ? [sayCertainty(other.shift())] : [];
  return [...parts.slice(0, at), `Track ${n} of ${of}`, parts[at + 1],
    ...share.map((p) => p.endsWith("%") ? `${p} transcribed` : p), ...lang, ...other].join(" · ");
}
window.batchNow = batchNow;
// A running row's own progress, the figure its bar shows, beside its name and chip; "" otherwise. A
// row being canceled keeps its old line, which already holds it.
const rowPct = (r, pct) => (r.status === "running" && !r.canceling ? `${pct}%` : "");

// Map a progress message to its pipeline stage so the stepper can light up.
function stageOf(msg) {
  const m = (msg || "").toLowerCase();
  if (m.includes("merg")) return "merge";
  if (m.includes("transcrib")) return "transcribe";
  if (m.includes("extract")) return "extract";
  return "";
}
const STAGE_ORDER = ["extract", "transcribe", "merge"];

// The stage the run has reached (an index in STAGE_ORDER), kept while a message names no stage.
let stageReached = -1;

// Gliding progress bars (#44). The server sends a real figure about every half second, and with it
// `step_end`: where the step it is in ends (a track's transcription, its word timing, the merge).
// Between real figures the bar moves on at the rate it measured from the last few rises in this
// step. With no rate yet (the step has just begun, or it has no progress of its own) it creeps
// toward the step's end: it starts at the speed of the step before and slows as it gets closer, so
// it never gets there on its own. In the run's first step (the extraction and model loading) there
// is no earlier speed, and it creeps slowly. It never moves back and never passes the step's end; a
// real figure ahead of it is caught up within about a second, and one behind it is waited for.
const GLIDE = {
  catchUp: 0.25,     // seconds: how quickly the bar reaches a real figure (or the predicted one) ahead of it
  creep: 240,        // seconds: with no earlier speed, the gap to the step's end shrinks by 1/240 of itself each second
  creepMin: 2,       // seconds: the fastest creep, after a very quick step
  rises: 5,          // the rate comes from the last this-many rises of the step
};
// The rate (figure a second) from a step's last rises, leaving out its first rise; 0 with fewer than two.
function riseRate(seen) {
  const rises = seen.slice(1).slice(-GLIDE.rises);
  if (rises.length < 2 || !(rises.at(-1)[0] > rises[0][0])) return 0;
  return (rises.at(-1)[1] - rises[0][1]) / (rises.at(-1)[0] - rises[0][0]);
}
// How fast a step that has just ended went, for the creep of the next one: its measured rate, or
// with fewer than two rises its average over the whole step (figure gained / time taken). `real`:
// the server's figure as the next step begins.
function stepSpeed(seen, now, real) {
  const rate = riseRate(seen);
  if (rate > 0) return rate;
  const [t0, f0] = seen[0];
  return now > t0 ? Math.max(0, real - f0) / (now - t0) : 0;
}
// The figure a gliding bar shows at `now` (seconds), from the figure `shown` it showed at `then`.
// `seen`: the step's real figures, [time, figure], the first where the step began and each later one
// where the figure rose. The first rise is left out of the rate: the time before it holds the model
// loading, so it is much slower than the rest. `stepEnd`: where the step ends (null: not known, so
// the bar goes no further than the real figure). `carry`: the speed of the step before (0: none);
// `stepStart`: the figure this step began at. With a carried speed the creep starts at that speed.
function glideFigure(now, then, shown, seen, stepEnd, carry = 0, stepStart = 0) {
  const real = seen.length ? seen[seen.length - 1][1] : shown;
  const end = Math.max(stepEnd ?? real, real);
  const ease = (from, to, tau) => from + (to - from) * (1 - Math.exp(-Math.max(0, now - then) / tau));
  const catchUp = (from, to) => (to - from < 1e-4 ? to : ease(from, to, GLIDE.catchUp));
  const rate = riseRate(seen);
  let next;
  if (rate > 0) {
    const [t1, f1] = seen.at(-1);
    const goal = Math.max(real, Math.min(end, f1 + rate * (now - t1)));
    next = shown < goal ? catchUp(shown, goal) : shown;
  } else {
    // catching up to a real figure ahead, or creeping on, whichever is faster
    const creep = ease(shown, end, carry > 0 ? Math.max(GLIDE.creepMin, (end - stepStart) / carry) : GLIDE.creep);
    next = shown < real ? Math.max(catchUp(shown, real), creep) : creep;
  }
  return Math.max(shown, Math.min(next, end));
}
window.glideFigure = glideFigure;

// The percentage a bar shows: never 100% before the run is done.
const glidePct = (frac, done) => Math.min(Math.round((frac || 0) * 100), done ? 100 : 99);

// Each gliding bar, by name: what it shows, the step it is in, and how to draw it (a bar rebuilt on
// every poll hands over a new `draw` each time). One animation frame loop moves all of them.
const glides = new Map();
let glideFrame = 0;
const reducedMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

// A real figure for bar `key`; returns the figure to show now. look: "run" glides; "hold" (paused,
// waiting for an answer) stays where it is, moving only up to a higher real figure; "end" (canceled,
// failed) shows the real figure and stops following the bar; "done" (or a real figure of 100%) shows
// 100% at once. draw(frac, done) draws the bar and its percentage. With reduced motion on, the bar
// shows the real figures only, as before.
function glideBar(key, real, stepEnd, look, draw) {
  real = Math.max(0, Math.min(1, real || 0));
  const now = performance.now() / 1000;
  let g = glides.get(key);
  if (look === "done" || look === "end" || real >= 1 || reducedMotion.matches) {
    glides.delete(key);
    const done = look === "done" || real >= 1;
    const f = done ? 1 : real;
    draw(f, done);
    return f;
  }
  if (!g || real < g.seen.at(-1)[1] - 1e-6) {               // new, or the server's figure went back (a restart)
    g = { shown: real, at: now, seen: [[now, real]], stepEnd, stepStart: real, carry: 0 };
    glides.set(key, g);
  } else {
    if (g.moving) g.shown = glideFigure(now, g.at, g.shown, g.seen, g.stepEnd, g.carry, g.stepStart);   // where the bar is now
    g.at = now;
    // The same step: a step end recomputed from weighted figures can differ in its last digits.
    const sameStep = stepEnd == null || g.stepEnd == null ? stepEnd == g.stepEnd : Math.abs(stepEnd - g.stepEnd) < 1e-6;
    // A new step, or the end of a hold (a pause): the rate is measured afresh. A step that ran into
    // the next hands its speed on, so the next one's creep starts at that speed.
    if (!sameStep || look !== "run" || !g.moving) {
      if (!sameStep && look === "run" && g.moving) g.carry = stepSpeed(g.seen, now, real) || g.carry;
      g.seen = [[now, real]];
      g.stepStart = real;
    } else if (real > g.seen.at(-1)[1]) g.seen.push([now, real]);
    g.stepEnd = stepEnd;
    if (look !== "run") g.shown = Math.max(g.shown, real);
  }
  g.draw = draw;
  g.moving = look === "run";
  g.idle = false;
  g.drawn = g.shown;
  draw(g.shown, false);
  if (g.moving && !glideFrame) glideFrame = requestAnimationFrame(glideTick);
  return g.shown;
}
window.glideBar = glideBar;
// The page no longer follows bar `key` (the server lost its run): it stays where it is and stops moving.
// With `all`, every bar whose name starts with `key` too.
function glideStop(key, all = false) {
  for (const k of [...glides.keys()]) if (k === key || (all && k.startsWith(key))) glides.delete(k);
}
window.glideStop = glideStop;

function glideTick() {
  glideFrame = 0;
  const now = performance.now() / 1000;
  let any = false;
  for (const g of glides.values()) {
    if (!g.moving || g.idle) continue;
    any = true;
    // Every frame's move is kept, however small (at a slow creep it is a tiny share of the gap), and
    // the bar is redrawn once they add up to something visible.
    g.shown = glideFigure(now, g.at, g.shown, g.seen, g.stepEnd, g.carry, g.stepStart);
    g.at = now;
    if (g.shown - g.drawn > 1e-5) { g.drawn = g.shown; g.draw(g.shown, false); }
    // at the step's end (or, with no step end, at the real figure): nothing to do until the next figure
    g.idle = g.shown >= Math.max(g.stepEnd ?? 0, g.seen.at(-1)[1]) - 1e-9;
  }
  if (any) glideFrame = requestAnimationFrame(glideTick);
}

// Draw a bar's fill and percentage text (either may be missing).
function drawBar(fill, pctEl, frac, done = false) {
  if (fill) fill.style.width = `${(frac * 100).toFixed(2)}%`;
  if (pctEl) pctEl.textContent = `${glidePct(frac, done)}%`;
}
window.drawBar = drawBar;

// failed: the run failed or was refused, so the sentence shows in the error red. frac null leaves
// the bar as it is. look: "run" lights the stage the message names; "paused" keeps the stage
// reached lit with a hollow dot; "ended" (canceled, failed, lost) only marks the stage reached and
// lights none, and the bar shows the server's figure (with frac null it stops where it is); "done"
// marks every stage done. stepEnd: where the run's step ends (the server's step_end); with it, a
// running bar glides between figures (see glideBar).
function setProgress(frac, msg, failed = false, look = "run", stepEnd = null) {
  if (frac != null) {
    glideBar("run", frac, stepEnd, look === "run" ? "run" : look === "done" ? "done" : look === "ended" ? "end" : "hold",
      (f, done) => drawBar($("#progress-bar"), $("#progress-pct"), f, done));
  } else if (look === "ended") glideStop("run");
  $("#progress-msg").textContent = msg || "";
  $("#progress-msg").classList.toggle("err", failed);

  if (look === "run") {
    const named = STAGE_ORDER.indexOf(stageOf(msg));
    if (named >= 0) stageReached = named;
  }
  const at = look === "done" ? STAGE_ORDER.length : stageReached;
  $("#stage-steps").querySelectorAll("li").forEach((li, i) => {
    li.classList.toggle("active", (look === "run" || look === "paused") && i === at);
    li.classList.toggle("paused", look === "paused" && i === at);
    li.classList.toggle("reached", look === "ended" && i === at);
    li.classList.toggle("done", i < at);
  });
}

// =======================================================================================
// Edit Transcript tab
// =======================================================================================
let editMerged = null, editPreview = null;
const openedName = new WeakMap();   // transcript -> the name of the file it was opened from
// Frame rate for a Resolve file's times (see parseLayout) until one is picked, and the menu's rates.
const FRAME_RATE = 30;
let editFrameRate = FRAME_RATE;   // the rate the loaded file's times are read at now
let editTimeline = null;          // a loaded Resolve file's { start, tc, first, firstText } (see parseLayout), else null
const FRAME_RATES = [23.976, 24, 25, 29.97, 30, 50, 59.94, 60];
(function initEditTab() {
  const dz = $("#dropzone-edit"), input = $("#file-input-edit");
  dz.onclick = () => input.click();
  dz.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } };
  input.onchange = () => {
    const file = input.files[0];
    input.value = "";                                  // so choosing the same file again counts as a change
    if (file) readTranscriptFile(file);
  };
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("over"); };
  dz.ondragleave = () => dz.classList.remove("over");
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove("over"); e.dataTransfer.files[0] && readTranscriptFile(e.dataTransfer.files[0]); };
  $("#json-load").onclick = () => loadEdit($("#json-in").value);
  $("#edit-attach").onclick = attachEditAudio;
  $("#edit-load-another").onclick = resetEdit;
  const fps = $("#edit-fps"), custom = $("#edit-fps-custom");
  fps.append(...FRAME_RATES.map((r) => el("option", { value: r, textContent: r })),
    el("option", { value: "custom", textContent: "Custom…" }));
  fps.onchange = () => {
    custom.style.display = fps.value === "custom" ? "" : "none";
    if (fps.value === "custom") custom.focus();
    else setEditFrameRate(+fps.value);
  };
  custom.onchange = () => setEditFrameRate(+custom.value);
  $("#edit-start").onchange = () => setEditTimelineStart($("#edit-start").value);
})();

// Collapse the editor back to the loader so another transcript can be dropped in.
async function resetEdit() {
  const box = $("#editor-edit");
  if (!(await mayDrop("Load another transcript?", "Load another", unexported(box)))) return;
  editMerged = null; editPreview = null;
  emptyEditor(box);
  $("#json-err").textContent = $("#edit-file-err").textContent = "";
  $("#dropzone-edit").style.display = "";
  $("#paste-details").style.display = "";
}

async function attachEditAudio() {
  const merged = editMerged;
  if (!merged) return;
  const btn = $("#edit-attach");
  showError(btn, "");
  let res;
  try { res = await fetch("/api/browse", { method: "POST" }); }
  catch { showError(btn, failText("open the file picker", "the server didn't answer")); return; }
  if (!res.ok) { showError(btn, failText("open the file picker", await errorText(res))); return; }
  const { items, refused } = withAudio(await res.json());
  if (editMerged !== merged) return;                   // Load another, or another transcript, meanwhile
  showError(btn, refused);
  if (!items.length) return;
  const it = items[0];
  editPreview = { file_id: it.file_id, path: it.path, name: it.source.filename, duration: it.source.duration };
  // Export starts beside the attached recording, unless this transcript already has a folder.
  if (!exportFolder.has(editMerged)) exportFolder.set(editMerged, it.folder);
  $("#edit-attach-name").textContent = it.source.filename;
  renderEditor($("#editor-edit"), editMerged, editPreview);
}

function readTranscriptFile(file) {
  const r = new FileReader();
  r.onload = () => loadEdit(r.result, file.name);
  r.onerror = () => { $("#edit-file-err").textContent = failText("open this file", "the browser couldn't read it"); };
  r.readAsText(file);
}

// name is the file's name for a dropped or chosen file, and missing for pasted text. A file's
// refusal goes right under the drop area; pasted text's stays in the paste section. folder: where
// Export starts (a Batch transcript's output folder).
function loadEdit(text, name, folder) {
  const errSpan = $("#json-err"), fileErr = $("#edit-file-err");
  errSpan.textContent = fileErr.textContent = "";
  let merged;
  try { merged = parseTranscript(text, name); }
  catch (e) {
    const why = e.message || "it isn't a transcript WhisperMerger can read";
    const reason = why[0].toLowerCase() + why.slice(1);
    if (name == null) errSpan.textContent = failText("load the pasted transcript", reason);
    else fileErr.textContent = failText("open this transcript", reason);
    return;
  }
  merged.version = merged.version || "1.0";
  merged.sources = merged.sources || [];
  merged.segments.forEach((s) => { s.words = s.words || []; s.flags = s.flags || []; });
  if (name) openedName.set(merged, name);
  if (folder) exportFolder.set(merged, folder);
  editMerged = merged; editPreview = null;
  $("#edit-attach-name").textContent = "attach the source file to scrub the waveform & play lines";
  showError($("#edit-attach"), "");
  // The frame rate and timeline start settings, for a Resolve file; each file starts at FRAME_RATE and the guessed start.
  editTimeline = resolveTimeline.get(merged) || null;
  $("#edit-fps-wrap").style.display = editTimeline ? "" : "none";
  editFrameRate = FRAME_RATE;
  $("#edit-fps").value = FRAME_RATE; $("#edit-fps-custom").style.display = "none"; $("#edit-fps-err").textContent = "";
  $("#edit-start").value = editTimeline ? editTimeline.start : ""; $("#edit-start-err").textContent = "";
  $("#dropzone-edit").style.display = "none";
  $("#paste-details").style.display = "none";
  $("#edit-panel").style.display = "";
  renderEditor($("#editor-edit"), merged, null);  // no source yet — Attach audio to enable preview
  $("#editor-edit")._saved = JSON.stringify(merged);   // as in its file: nothing to lose until it is changed
}

// --- transcript import: parse any format we export back into a {segments:[...]} object ---
// JSON keeps word-level timings; SRT/TXT/CSV are lossy (words:[]), mirroring backend/app/export.py.
function parseTranscript(text, name) {
  const ext = (name || "").toLowerCase().split(".").pop();
  const fmt = ["json", "srt", "csv", "txt"].includes(ext) ? ext : sniffFormat(text);
  let merged;
  if (fmt === "json") merged = parseJsonTranscript(text);
  else if (fmt === "csv") merged = { segments: parseCsv(text) };
  else if (fmt === "srt") merged = { segments: parseSrt(text) };
  else if (txtLayout(text)) {
    const r = parseLayout(text);
    merged = { segments: r.segments };
    resolveTimeline.set(merged, r);
  }
  else merged = { segments: parseTxt(text) };
  if (!merged || !Array.isArray(merged.segments) || !merged.segments.length)
    throw new Error("No transcript lines found in this file");
  return merged;
}

function sniffFormat(text) {
  const t = (text || "").trim();
  if (t.startsWith("{") || t.startsWith("[{")) return "json";
  if (/^\s*start\s*,\s*end\s*,\s*speaker/i.test(t)) return "csv";
  if (/^\s*\[\d\d?:\d\d:\d\d/m.test(t)) return "txt";   // [hh:mm:ss,mmm --> ...] text, on any line
  if (/-->/.test(t)) return "srt";
  return "txt";                                        // plain text: one line per row, no timing
}

function parseJsonTranscript(text) {
  let merged;
  try { merged = JSON.parse(text); } catch (e) { throw new Error("The JSON is cut off or not valid"); }
  if (!merged || !Array.isArray(merged.segments)) throw new Error("The JSON has no list of transcript lines");
  return merged;
}

// "HH:MM:SS,mmm" -> seconds (tolerates "." as the millisecond separator)
function parseSrtTime(v) {
  const m = String(v).trim().match(/(\d+):(\d\d):(\d\d)[,.](\d{1,3})/);
  if (!m) return 0;
  return +m[1] * 3600 + +m[2] * 60 + +m[3] + +(`0.${m[4]}`);
}

// The transcript lines of rows [start, end, body, flags], each body's leading "Name: " speaker
// label (as written by show_speakers exports) pulled off. A line with no text is written "Name: ",
// read here as just "Name:"; a line's whole text can be "Listen:" too, so that is a speaker only
// when another line of the file has that name. srt: "Name only on speaker change" names a subtitle only
// where the speaker changes, so in a file whose first subtitle has a name, one without gets the name before it.
function speakerLines(rows, srt = false) {
  const named = rows.map(([, , body]) => body.match(/^([^:]{1,40}):\s(.*)$/));
  const names = new Set(named.filter(Boolean).map((m) => m[1].trim()));
  let before = null;
  return rows.map(([start, end, body, flags = []], i) => {
    const alone = body.match(/^([^:]{1,40}):$/);
    const own = named[i] ? [named[i][1].trim(), named[i][2]]
      : alone && names.has(alone[1].trim()) ? [alone[1].trim(), ""] : null;
    const [speaker, text] = own || [before ?? "Speaker", body];
    if (srt && own && (i === 0 || before !== null)) before = speaker;
    return { speaker, start, end, text, words: [], flags };
  });
}

// A subtitle's line break between two characters of scripts written without spaces (Thai to Khmer, Chinese and
// Japanese with their punctuation) stands for no space: export splits such text there. Any other is a space.
// Mirrored by _JOINED in backend/actions.py.
const JOINED = /(?<=[\u0e01-\u0eff\u1000-\u109f\u1780-\u17ff\u3001-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff9f\u{20000}-\u{3ffff}])\n(?=[\u0e01-\u0eff\u1000-\u109f\u1780-\u17ff\u3001-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff9f\u{20000}-\u{3ffff}])/gu;
function parseSrt(text) {
  const rows = [];
  for (const block of text.replace(/\r/g, "").split(/\n\s*\n/)) {
    const lines = block.split("\n").filter((l) => l.trim() !== "");
    if (!lines.length) continue;
    let i = /^\d+$/.test(lines[0].trim()) ? 1 : 0;   // optional cue-index line
    const tc = lines[i] && lines[i].match(/(.+?)\s*-->\s*(.+)/);
    if (!tc) continue;
    const body = lines.slice(i + 1).join("\n").replace(JOINED, "").replace(/\n/g, " ").trim();
    rows.push([parseSrtTime(tc[1]), parseSrtTime(tc[2]), body]);
  }
  return speakerLines(rows, true);
}

// A line without "[start --> end]" (TXT exported with timestamps off) loads at 0 with the
// "no_timing" flag, so it can be edited and timed by hand.
function parseTxt(text) {
  const rows = [];
  for (const raw of text.replace(/\r/g, "").split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const m = line.match(/^\[(.+?)\s*-->\s*(.+?)\]\s*(.*)$/);
    rows.push(m ? [parseSrtTime(m[1]), parseSrtTime(m[2]), m[3]] : [0, 0, line, ["no_timing"]]);
  }
  return speakerLines(rows);
}

// Minimal RFC-4180 reader (handles quoted fields with commas/newlines/"" escapes). A stray quote is text, so
// it can't take the rows after it into its field: one inside a field, or one that opens a field and isn't
// closed on its line, nor at the end of a field on a later one. Mirrored by _csv_rows in backend/actions.py.
function parseCsvRows(text) {
  const rows = [], s = text.replace(/\r\n?/g, "\n");
  const quoted = /"([^"]*(?:""[^"]*)*)"(?!")/y, plain = /[^,\n]*/y;
  let row = [];
  for (let i = 0; i < s.length; i++) {                 // one field a time; i ends on the "," or line break after it
    let field = "";
    quoted.lastIndex = i;
    const q = quoted.exec(s), after = q && s[quoted.lastIndex];
    if (q && (!q[1].includes("\n") || after === undefined || after === "," || after === "\n")) {
      field = q[1].replace(/""/g, '"');
      i = quoted.lastIndex;
    }
    plain.lastIndex = i;
    field += plain.exec(s)[0];
    i = plain.lastIndex;
    row.push(field);
    if (s[i] === ",") { if (i === s.length - 1) row.push(""); }
    else { rows.push(row); row = []; }
  }
  if (row.length) rows.push(row);
  return rows;
}

function parseCsv(text) {
  const rows = parseCsvRows(text).filter((r) => r.some((c) => c !== ""));
  if (!rows.length) return [];
  const head = rows[0].map((h) => h.trim().toLowerCase());
  const hasHeader = head[0] === "start" && head[1] === "end";
  const at = hasHeader
    ? { start: head.indexOf("start"), end: head.indexOf("end"), speaker: head.indexOf("speaker"),
        text: head.indexOf("text"), flags: head.indexOf("flags") }
    : { start: 0, end: 1, speaker: 2, text: 3, flags: 4 };
  return (hasHeader ? rows.slice(1) : rows).map((r) => ({
    speaker: (r[at.speaker] || "Speaker").trim(),
    start: parseFloat(r[at.start]) || 0,
    end: parseFloat(r[at.end]) || 0,
    text: r[at.text] || "",
    words: [],
    flags: (at.flags >= 0 ? (r[at.flags] || "") : "").split("|").map((f) => f.trim()).filter(Boolean),
  }));
}

// --- .txt transcripts from DaVinci Resolve (FR-UI-6) ---
// Mirrored by _txt_layout / _parse_layout in backend/actions.py, so both give the same lines and
// times. The layout is told apart by content: the first line that looks like a time decides.
const LAYOUTS = {                      // checked in this order; "own" is WhisperMerger's own TXT
  own: /^\[.+?-->.+?\].*$/,
  resolve: /^\[(\d+):(\d\d):(\d\d)([:;])(\d+)\s*-\s*(\d+):(\d\d):(\d\d)([:;])(\d+)\]?$/,   // "]" may be missing (hand edits)
};
const TIMECODE = /^(\d+):([0-5]\d):([0-5]\d)([:;])(\d+)$/;   // a timeline start, HH:MM:SS:FF (or ";" before the frames)
const SOUND_LABEL_SPEAKER = "CC";      // the speaker of a Resolve entry without one, such as "(Phone Ringing)": closed caption
// Line -> its frame timecodes as read, so a new frame rate or timeline start re-reads them, not rounded seconds.
const segTimecode = new WeakMap();
// Transcript -> parseLayout's result for a Resolve file (its timeline start and first line).
const resolveTimeline = new WeakMap();

// "resolve" for a .txt in DaVinci Resolve's layout, else null (WhisperMerger's own, or any other text).
function txtLayout(text) {
  for (const raw of text.replace(/\r/g, "").split("\n")) {
    const line = raw.trim();
    const hit = Object.keys(LAYOUTS).find((k) => LAYOUTS[k].test(line));
    if (hit) return hit === "own" ? null : hit;
  }
  return null;
}

// Seconds rounded to the millisecond, half up.
const toMs = (x) => Math.floor(x * 1000 + 0.5) / 1000;

// [h, m, s, f, drop] -> frames from 00:00:00:00. Drop-frame (";" before the frames) skips frame
// numbers 0 and 1 (0-3 at 60) every minute except each tenth, so its labels keep to the clock.
function tcFrames([h, m, s, f, drop], nominal) {
  const mins = h * 60 + m;
  let n = (mins * 60 + s) * nominal + f;
  if (drop && (nominal === 30 || nominal === 60)) n -= Math.floor(nominal / 15) * (mins - Math.floor(mins / 10));
  return n;
}

// A frame timecode in seconds at `rate` frames a second, counted from the timeline start
// [h, m, s, f], which is counted the way the timecode is (drop-frame or not).
function frameSeconds(tc, rate, start) {
  const nominal = Math.floor(rate + 0.5);   // 23.976 counts 24 frames a labelled second, 29.97 counts 30
  return toMs((tcFrames(tc, nominal) - tcFrames([...start, tc[4]], nominal)) / rate);
}

// [h, m, s, f] a before b, element by element.
const tcBefore = (a, b) => { const i = a.findIndex((v, k) => v !== b[k]); return i >= 0 && a[i] < b[i]; };

// Lines of a Resolve .txt, with the timeline start they are counted from. Each entry is a time
// line, then the speaker, then the text; a block with one line (a sound label, or speaker
// detection off) has no speaker and gets SOUND_LABEL_SPEAKER, as has one whose first line starts
// with a space (Resolve indents text). The start is the start of the hour the first entry is in (a
// Resolve timeline usually starts at 01:00:00:00); setEditTimelineStart changes it.
// -> { segments, start (as a timecode), tc ([h, m, s, f]), first ([h, m, s, f] of the earliest line), firstText }.
function parseLayout(text, rate = FRAME_RATE) {
  const rx = LAYOUTS.resolve, entries = [];
  for (const raw of text.replace(/\r/g, "").split("\n")) {
    const m = raw.trim().match(rx);
    if (m) entries.push({ m, body: [] });
    else if (entries.length && raw.trim()) entries[entries.length - 1].body.push(raw);
  }
  const g0 = entries.length ? entries[0].m : null;
  const start = `${String(g0 ? +g0[1] : 0).padStart(2, "0")}:00:00${g0 ? g0[4] : ":"}00`;
  const tc = [g0 ? +g0[1] : 0, 0, 0, 0];
  const join = (lines) => lines.map((b) => b.trim()).filter(Boolean).join(" ");
  const segs = [];
  let first = null, firstText = "";
  for (const { m: g, body } of entries) {
    const named = body.length >= 2 && !/^\s/.test(body[0]);
    const words = join(body.slice(named ? 1 : 0));
    if (!words) continue;
    const a = [+g[1], +g[2], +g[3], +g[5], g[4] === ";"], b = [+g[6], +g[7], +g[8], +g[10], g[9] === ";"];
    if (!first || tcBefore(a.slice(0, 4), first)) { first = a.slice(0, 4); firstText = `${g[1]}:${g[2]}:${g[3]}${g[4]}${g[5]}`; }
    const seg = { speaker: named ? body[0].trim() : SOUND_LABEL_SPEAKER, start: frameSeconds(a, rate, tc),
      end: frameSeconds(b, rate, tc), text: words, words: [], flags: [] };
    segTimecode.set(seg, { a, b, start: seg.start, end: seg.end });
    segs.push(seg);
  }
  return { segments: segs, start, tc, first, firstText };
}

// Every line's times of the loaded Resolve file read again from its frame counts, at the frame
// rate and from the timeline start in use. A time changed by hand since is kept.
function rereadFrameTimes() {
  for (const s of editMerged.segments) {
    const tc = segTimecode.get(s);
    if (!tc) continue;
    if (s.start === tc.start) s.start = tc.start = frameSeconds(tc.a, editFrameRate, editTimeline.tc);
    if (s.end === tc.end) s.end = tc.end = frameSeconds(tc.b, editFrameRate, editTimeline.tc);
  }
  renderEditor($("#editor-edit"), editMerged);
}

// A new frame rate for the loaded Resolve file. The timeline start stays the same timecode, so
// its length in seconds follows the rate. A refused rate says which rate is still in use.
function setEditFrameRate(rate) {
  const ok = rate > 0 && isFinite(rate);
  $("#edit-fps-err").textContent = ok ? "" : failText("change the frame rate",
    "it must be a number above 0, such as 24, 25 or 29.97") + ` The times are still read at ${editFrameRate} fps.`;
  if (!ok || !editMerged || !editTimeline) return;
  editFrameRate = rate;
  rereadFrameTimes();
}

// A new timeline start (a timecode) for the loaded Resolve file: the times count from it. A value
// that isn't a timecode, or is later than the first line, is refused and the times stay as they are.
function setEditTimelineStart(value) {
  if (!editMerged || !editTimeline) return;
  const v = String(value).trim(), m = v.match(TIMECODE), tc = m && [+m[1], +m[2], +m[3], +m[5]];
  const why = !tc ? "it must be a timecode such as 01:00:00:00 (hours:minutes:seconds:frames)"
    : editTimeline.first && tcBefore(editTimeline.first, tc) ? `it is later than the first line, which starts at ${editTimeline.firstText}` : "";
  $("#edit-start-err").textContent = why ? failText("change the timeline start", why) : "";
  if (why) return;
  editTimeline.start = v; editTimeline.tc = tc;
  rereadFrameTimes();
}

// =======================================================================================
// Batch / Studio tab
// =======================================================================================
const projects = [];           // [{ name, files: [{file_id, source, folder, path}], settings?: custom merge/subtitle settings }]
let outputFolder = null;
let projectCounter = 0;
// The projects as they were when the last batch was started, and those of the last one that finished with
// no file failed or canceled: while they are still the same, Start over has nothing to ask about. Without
// the files' ids: a server restart changes them (renewFile).
let batchStarted = "", batchFinished = "";
const batchSetup = () => JSON.stringify(projects, (k, v) => (k[0] === "_" || k === "file_id" ? undefined : v));

// Merge + subtitle settings, same fields and defaults as Transcribe & Merge and its Export panel.
// Batch-wide in batchSettings; a project can carry its own copy (proj.settings) that overrides it.
const DEFAULT_BATCH_SETTINGS = {
  options: { detect_conflicts: true, backchannel_render: "parenthetical", backchannel_max_words: 4,
             overlap_min_seconds: 2, bleed_window_seconds: 2, bleed_similarity: 0.7, bleed_prefer_ratio: 1.5 },
  export: { apply_limits: true, chars_per_line: 42, max_lines: 2, min_duration: 1, pad_seconds: 0,
            show_speakers: true, edited_timing: "align", label_on_change: false, txt_timestamps: true,
            safe_cut: false },
};
const batchSettings = structuredClone(DEFAULT_BATCH_SETTINGS);
// Only what differs from the defaults is remembered, so a value nobody changed follows a later default.
function saveBatchSettings() {
  SAVED.batch = {};
  for (const k of ["options", "export"]) SAVED.batch[k] = Object.fromEntries(
    Object.entries(batchSettings[k]).filter(([name, v]) => v !== DEFAULT_BATCH_SETTINGS[k][name]));
  saveSettings();
}
// A copy saved before that holds every value, so the old bleed defaults in it (window 1 s, ratio 2) are
// most likely nobody's choice: drop each once, so a 1 or a 2 chosen afterwards is kept.
const oldBleed = SAVED.batch?.options || {};
if (!SAVED.bleed_window_2s && oldBleed.bleed_window_seconds === 1) delete oldBleed.bleed_window_seconds;
if (!SAVED.bleed_ratio_1_5 && oldBleed.bleed_prefer_ratio === 2) delete oldBleed.bleed_prefer_ratio;
if (SAVED.batch) for (const k of ["options", "export"]) Object.assign(batchSettings[k], SAVED.batch[k]);
if (!SAVED.bleed_ratio_1_5) {            // once: mark both done, and cut an old full copy down
  SAVED.bleed_window_2s = SAVED.bleed_ratio_1_5 = true;
  if (SAVED.batch) saveBatchSettings(); else saveSettings();
}
// Fields write into batchSettings on change before this (bubbling) listener runs.
$("#tab-batch").addEventListener("change", saveBatchSettings);

// Editable fields bound to a settings object `s` (writes go straight into it, so re-renders keep them).
function buildSettingsBlock(s) {
  const field = (label, node, title, help) => el("label", { className: "field", title: title || "" }, el("span", { textContent: label }), node,
    help ? el("small", { className: "field-help", textContent: help }) : "");
  const num = (obj, key, attrs = {}) => {
    const i = el("input", { type: "number", value: obj[key], style: "width:80px", ...attrs });
    i.onchange = () => { obj[key] = +i.value; };
    return i;
  };
  const check = (obj, key, label) => {
    const c = el("input", { type: "checkbox", checked: obj[key] });
    c.onchange = () => { obj[key] = c.checked; sync(); };
    return el("label", { className: "opt" }, c, label);
  };
  const o = s.options, x = s.export;
  const bc = el("select", {});
  ["parenthetical", "separate", "skip"].forEach((v) => bc.append(el("option", { value: v, textContent: v === "separate" ? "separate line" : v })));
  bc.value = o.backchannel_render;
  bc.onchange = () => { o.backchannel_render = bc.value; };
  const thresholds = [bc, num(o, "backchannel_max_words"), num(o, "overlap_min_seconds", { step: 0.5 }),
    num(o, "bleed_window_seconds", { step: 0.5 }), num(o, "bleed_similarity", { step: 0.05, min: 0, max: 1 }),
    num(o, "bleed_prefer_ratio", { step: 0.5, min: 1 })];
  const limits = [num(x, "chars_per_line"), num(x, "max_lines"), num(x, "min_duration", { step: 0.5 })];
  // Same choice as the editor's Export panel; in batch output it applies to "(yeah)"-style backchannels.
  const edited = el("select", { style: "min-width:180px", title: "SRT timing for lines whose text no longer matches its word timings" });
  [["align", "keep word timing"], ["even", "spread evenly"], ["whole", "one subtitle per line"]]
    .forEach(([v, t]) => edited.append(el("option", { value: v, textContent: t })));
  edited.value = x.edited_timing;
  edited.onchange = () => { x.edited_timing = edited.value; };
  function sync() {                       // thresholds only matter with detection on; limits only with limits on
    thresholds.forEach((n) => { n.disabled = !o.detect_conflicts; });
    limits.forEach((n) => { n.disabled = !x.apply_limits; });
  }
  sync();
  return el("div", {},
    el("div", { className: "row" }, check(o, "detect_conflicts", "Detect conflicts (backchannel / overlap / bleed)")),
    // Wider apart than other rows: here a caption can be as wide as its 80px box ("Bleed similarity"),
    // and the usual 12px let it read as one with the next.
    el("div", { className: "row", style: "margin-top:4px; column-gap:22px" },
      field("Backchannel", thresholds[0]), field("Backchannel max words", thresholds[1], "", HELP.bcWords),
      field("Overlap min (s)", thresholds[2], "", HELP.overlap), field("Bleed window (s)", thresholds[3], "", HELP.bleedWin),
      field("Bleed similarity", thresholds[4], "", HELP.bleedSim),
      field("Bleed loudness ratio", thresholds[5], "On a suspected bleed, mark the louder mic's line 'preferred' only if it is at least this many times louder. Where a track says which track it picks up bleed from, that decides instead.", HELP.bleedRatio)),
    el("div", { className: "row", style: "margin-top:8px" },
      check(x, "apply_limits", "Subtitle limits"), field("Chars/line", limits[0], "", HELP.cpl), field("Max lines", limits[1], "", HELP.maxLines),
      field("Min dur (s)", limits[2], "", HELP.minDur),
      field("Pad (s)", num(x, "pad_seconds", { step: 0.1, min: 0 }), "extend each segment start/end by N seconds (video-edit breathing room)", HELP.pad),
      field("Edited lines", edited), check(x, "show_speakers", "Show speakers"),
      check(x, "label_on_change", "Name only on speaker change"),
      check(x, "txt_timestamps", "Timestamps in TXT"),
      Object.assign(check(x, "safe_cut", "Safe cut times"), { title: SAFE_CUT_TITLE })));
}

function addProject() {
  projectCounter += 1;
  projects.push({ name: `Project ${projectCounter}`, files: [] });
  renderProjects();
}

async function startOverBatch() {
  if (refusedByRun($("#batch-projects-panel .panel-head"), "#run-batch", "#cancel-batch")) return;
  const undone = projects.some((p) => p.files.length) && batchSetup() !== batchFinished;
  if (!(await mayDrop("Start over?", "Start over", undone && "projects that aren't fully transcribed yet"))) return;
  projects.length = projectCounter = 0;
  $("#batch-status-panel").style.display = "none";
  $("#batch-err").textContent = $("#batch-warn").textContent = "";
  $("#run-batch").textContent = "Run batch";
  runBatch.acknowledged = null;
  renderProjects();
  $("#add-project-entry").focus();
}

(function initBatchTab() {
  $("#batch-settings").append(el("details", {},
    el("summary", { className: "muted", textContent: "Merge & subtitle settings — apply to every project unless a project uses its own" }),
    buildSettingsBlock(batchSettings)));
  $("#add-project").onclick = addProject;
  $("#add-project-entry").onclick = addProject;
  $("#batch-over").onclick = startOverBatch;
  $("#choose-folder").onclick = chooseFolder;
  $("#run-batch").onclick = runBatch;
  $("#batch-unfold").onclick = () => foldBatchSetup(false);
})();

// While a batch runs, the Projects and Output panels fold into one line ("2 projects · D:\Out ·
// Edit"); Edit opens them again, and so does the batch's end.
let batchFolded = false, batchFoldText = "";
function foldBatchSetup(fold) {
  batchFolded = fold;
  $("#batch-folded-text").textContent = batchFoldText;
  $("#batch-folded").style.display = fold ? "" : "none";
  renderProjects();
}

function renderProjects() {
  const has = projects.length > 0;                       // empty → show the entry hero, hide work panels
  $("#batch-entry").style.display = has ? "none" : "";
  $("#batch-projects-panel").style.display = has && !batchFolded ? "" : "none";
  $("#batch-output-panel").style.display = has && !batchFolded ? "" : "none";
  const root = $("#projects");
  root.innerHTML = "";
  projects.forEach((proj, pi) => root.append(buildProjectCard(proj, pi)));
}

// Global batch output defaults (read live from the Output panel checkboxes).
function globalFormats() { return [...document.querySelectorAll(".batch-fmt:checked")].map((c) => c.value); }
function globalPerFile() { return $("#batch-perfile").checked; }

// Per-project output settings: inherit the global defaults, or override for this project alone.
function buildProjectOutput(proj) {
  const ov = el("input", { type: "checkbox", checked: !!proj.override });
  ov.onchange = () => {
    proj.override = ov.checked;
    if (proj.override && !proj.formats) {
      proj.formats = globalFormats(); proj.perFile = globalPerFile(); proj.wordTiming = $("#batch-word-timing").checked;
    }
    renderProjects();
  };
  const row = el("div", { className: "row", style: "margin-top:6px" },
    el("label", { className: "opt" }, ov, "Override output settings"));
  if (!proj.override) {
    row.append(el("span", { className: "muted", textContent: "using global defaults" }));
    return row;
  }
  const pf = el("input", { type: "checkbox", checked: !!proj.perFile });
  pf.onchange = () => { proj.perFile = pf.checked; };
  const fmtChecks = ["srt", "txt", "csv", "json"].map((f) =>
    el("input", { type: "checkbox", value: f, checked: (proj.formats || []).includes(f) }));
  fmtChecks.forEach((cb) => { cb.onchange = () => { proj.formats = fmtChecks.filter((c) => c.checked).map((c) => c.value); }; });
  const wt = el("input", { type: "checkbox", checked: proj.wordTiming });
  wt.onchange = () => { proj.wordTiming = wt.checked; };
  row.append(
    el("label", { className: "opt" }, pf, "One transcript per file"),
    el("span", { className: "muted", textContent: "Formats:" }),
    ...fmtChecks.map((cb) => el("label", { className: "opt" }, cb, cb.value.toUpperCase())),
    el("label", { className: "opt", title: "Off: about twice as fast, but longer lines and no word times (see Word timing under Output)" }, wt, "Word timing"));
  return row;
}

// Per-project merge/subtitle settings: the batch's, or this project's own copy (starts as the batch's).
function buildProjectSettings(proj) {
  const own = el("input", { type: "checkbox", checked: !!proj.settings });
  own.onchange = () => { proj.settings = own.checked ? structuredClone(batchSettings) : null; renderProjects(); };
  const row = el("div", { className: "row", style: "margin-top:6px" },
    el("label", { className: "opt" }, own, "Own merge & subtitle settings"));
  if (!proj.settings) {
    row.append(el("span", { className: "muted", textContent: "using global defaults" }));
    return row;
  }
  return el("div", {}, row, el("div", { style: "margin:6px 0 0 22px" }, buildSettingsBlock(proj.settings)));
}

function buildProjectCard(proj, pi) {
  const box = el("div", { className: "source" });
  const name = el("input", { value: proj.name, style: "font-weight:600; width:240px" });
  name.oninput = () => { proj.name = name.value; };
  const addFiles = el("button", { className: "ghost", textContent: "Add files / folder" });
  addFiles.onclick = () => addToProject(proj, addFiles);
  proj._addBtn = addFiles;                             // where pickFiles says a file was refused
  const removeProj = el("button", { className: "ghost icon-btn danger", title: "Remove project" },
    icon("close"), "Remove project");
  removeProj.onclick = () => {
    if (projects.length === 1) { startOverBatch(); return; }   // the last one: back to the empty start screen
    projects.splice(pi, 1); renderProjects();
  };
  box.append(el("div", { className: "name" },
    name, el("div", { className: "spacer" }), addFiles, removeProj));
  box.append(buildProjectOutput(proj), buildProjectSettings(proj));

  proj.files.forEach((_, fi) => box.append(buildFileRow(proj, fi)));
  if (!proj.files.length) box.append(el("div", { className: "muted", textContent: "no files yet — click Add files / folder" }));
  return box;
}

function buildFileRow(proj, fi) {
  const f = proj.files[fi];
  const wrap = el("div", { style: "border-top:1px solid var(--line); padding:6px 0; margin-top:6px" });
  const swap = (a, b) => { [proj.files[a], proj.files[b]] = [proj.files[b], proj.files[a]]; renderProjects(); };
  const up = el("button", { className: "ghost icon-only", title: "Move earlier" }, icon("up"));
  up.onclick = () => { if (fi > 0) swap(fi, fi - 1); };
  const down = el("button", { className: "ghost icon-only", title: "Move later" }, icon("down"));
  down.onclick = () => { if (fi < proj.files.length - 1) swap(fi, fi + 1); };
  const rm = el("button", { className: "ghost icon-only danger", title: "Remove file" }, icon("close"));
  rm.onclick = () => { proj.files.splice(fi, 1); renderProjects(); };

  const speakerBox = (t) => {
    const spk = el("input", { value: t.speaker, size: 12 });
    spk.oninput = () => { t.speaker = spk.value; };
    return spk;
  };
  // One track: its speaker box sits on the file's own row (it wraps under the name when narrow).
  const one = f.source.tracks.length === 1;
  wrap.append(el("div", { className: "track-row" + (one ? " one-track" : "") },
    el("span", { className: "ti", textContent: `${fi + 1}.` }),
    el("span", { className: "fname", textContent: f.source.filename }),
    one ? el("span", { className: "one-spk" }, el("span", { className: "ti", textContent: "speaker" }), speakerBox(f.source.tracks[0])) : "",
    el("span", { className: "fctl" }, el("span", { className: "dur muted", textContent: fmtElapsed(f.source.duration) }),
      up, down, rm)));

  if (!one) f.source.tracks.forEach((t) => {
    const sel = el("input", { type: "checkbox", checked: t.selected !== false });
    sel.onchange = () => { t.selected = sel.checked; };
    const spk = speakerBox(t);
    wrap.append(el("div", { className: "track-row" },
      sel, el("span", { className: "ti", textContent: `track ${t.track_index + 1}` }), spk,
      bleedFromControl(f.source.tracks, t)));
  });
  if (!one) { refreshBleedNames(wrap); noteSameNames(wrap, f.source); }
  return wrap;
}

// The project add button offers Files or Folder — one native dialog each, since Windows
// can't pick both in one window. "Folder" pulls in every audio/video file underneath,
// recursively; per-file output then lands next to each source (nested tree preserved).
function addToProject(proj, btn) {
  const open = btn.parentElement.querySelector(".addmenu");
  if (open) { open.remove(); return; }                 // click again to dismiss
  const filesBtn = el("button", { className: "ghost", textContent: "Files…" });
  const folderBtn = el("button", { className: "ghost", textContent: "Folder…" });
  const menu = el("span", { className: "addmenu", style: "display:inline-flex; gap:6px; margin-left:6px" },
    filesBtn, folderBtn);
  showError(btn, "");
  filesBtn.onclick = () => { menu.remove(); pickFiles(proj, btn); };
  folderBtn.onclick = () => { menu.remove(); addFolder(proj, btn); };
  btn.insertAdjacentElement("afterend", menu);
}

// btn: the project's "Add files / folder" button, where a refusal is said.
async function pickFiles(proj, btn) {
  let res;
  try { res = await fetch("/api/browse", { method: "POST" }); }
  catch { showError(btn, failText("open the file picker", "the server didn't answer")); return; }
  if (!res.ok) { showError(btn, failText("open the file picker", await errorText(res))); return; }
  const { items, refused } = withAudio(await res.json());
  if (items.length) {
    proj.files.push(...items);
    renderProjects();                                  // a new card, so a new button to say it beside
  }
  showError(proj._addBtn || btn, refused);
}

async function addFolder(proj, btn) {
  // The scan can take a while: the button says so meanwhile, as a picker button does.
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = "Scanning folder for audio/video…";
  let res;
  try {
    res = await fetchTO("/api/add-folder", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ unreadable: true }) }, 600000);   // the files it couldn't read too, to name them
  } catch (e) { res = null; }
  btn.disabled = false; btn.textContent = label;
  if (!res) { showError(btn, failText("add the folder", "the scan didn't finish within 10 minutes")); return; }
  if (!res.ok) { showError(btn, failText("add the folder", await errorText(res))); return; }
  const found = await res.json();
  if (!found.length) { showError(btn, failText("add the folder", "it has no audio or video files")); return; }
  const { items, refused } = withAudio(found);
  if (items.length) {
    proj.files.push(...items);
    renderProjects();
  }
  showError(proj._addBtn || btn, refused);
}

async function chooseFolder() {
  const btn = $("#choose-folder");
  showError(btn, "");
  let res;
  try { res = await fetch("/api/browse-folder", { method: "POST" }); }
  catch { showError(btn, failText("open the folder picker", "the server didn't answer")); return; }
  if (!res.ok) { showError(btn, failText("open the folder picker", await errorText(res))); return; }
  const { path } = await res.json();
  if (path) { outputFolder = path; $("#out-folder-path").textContent = path; }
}

function runBatch() {
  const err = $("#batch-err");
  err.textContent = "";
  const usable = projects.filter((p) => p.files.length);
  if (!usable.length) { err.textContent = failText("start the batch", "no project has files yet"); return; }
  const mode = document.querySelector("input[name=outmode]:checked").value;
  if (mode === "folder" && !outputFolder) { err.textContent = failText("start the batch", "choose an output folder first"); return; }

  // Resolve each project's output: its own settings if overriding, else the global defaults.
  const gFormats = globalFormats(), gPerFile = globalPerFile();
  const resolved = usable.map((p) => ({
    p,
    perFile: p.override ? !!p.perFile : gPerFile,
    formats: p.override ? (p.formats || []) : gFormats,
  }));
  if (resolved.some((r) => !r.formats.length)) { err.textContent = failText("start the batch", "pick at least one output format"); return; }

  // Long speaker names: warn once, and run only on a second click ("Run anyway"), so it isn't missed.
  const long = resolved.flatMap(({ p }) => longSpeakerNames(
    p.files.flatMap((f) => trackNames(f.source.tracks).filter((_, k) => f.source.tracks[k].selected !== false)),
    (p.settings || batchSettings).export).map((n) => `"${n}" (${p.name})`));
  const warning = long.length ? `Long speaker name${long.length > 1 ? "s" : ""} for the subtitle line limit: ${long.join(", ")}. Shorten in the project, or click Run anyway.` : "";
  if (warning && runBatch.acknowledged !== warning) {
    $("#batch-warn").textContent = warning;
    $("#run-batch").textContent = "Run anyway";
    runBatch.acknowledged = warning;
    return;
  }
  $("#batch-warn").textContent = "";
  $("#run-batch").textContent = "Run batch";
  runBatch.acknowledged = null;

  // Built again for each try: a file the server no longer knows gets a new id (see startBatch).
  const body = () => ({
    output_mode: mode,
    output_folder: outputFolder,
    options: batchSettings.options,
    export: batchSettings.export,
    language: $("#batch-language").value || null,
    word_timing: $("#batch-word-timing").checked,
    projects: resolved.map(({ p, perFile, formats }) => ({
      name: p.name,
      per_file: perFile,
      formats,
      ...(p.override ? { word_timing: p.wordTiming } : {}),   // left out: the batch's setting
      ...(p.settings ? { options: p.settings.options, export: p.settings.export } : {}),
      sources: p.files.map((f, i) => ({
        file_id: f.file_id,
        sequence: i,
        tracks: f.source.tracks.map((t) => ({
          track_index: t.track_index, speaker: t.speaker, selected: t.selected !== false,
          bleed_from: t.bleed_from || [],
        })),
      })),
    })),
  });
  batchFoldText = `${usable.length} project${usable.length === 1 ? "" : "s"} · `
    + (mode === "folder" ? outputFolder : "next to each project's source files");
  startBatch(body, resolved.flatMap(({ p }) => p.files));
}

let batchCardNote = null;   // the hint the batch started with (see showGpuNote)
// body(): the request, from the files' current ids. files: every file in it.
async function startBatch(body, files) {
  const btn = $("#run-batch");
  btn.disabled = true;
  let res;
  try {
    // A file the server no longer knows (it restarted) is registered again by its path first.
    res = await withFiles(files, () => fetchTO("/api/batch", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body()),
    }, 30000));
  } catch (e) {
    $("#batch-err").textContent = failText("start the batch", failReason(e)); btn.disabled = false; return;
  }
  if (!res.ok) { $("#batch-err").textContent = failText("start the batch", await errorText(res)); btn.disabled = false; return; }
  const { batch_id, card_note } = await res.json();
  batchCardNote = card_note;
  batchStarted = batchSetup();
  $("#batch-status-panel").style.display = "";
  pollBatch(batch_id, btn, true);
}

// reveal: scroll to the folded setup line and the Progress panel under it once it has content.
function pollBatch(id, btn, reveal = false) {
  const cancelBtn = $("#cancel-batch"), retryBtn = $("#retry-batch"), pauseBtn = $("#pause-batch");
  const runErr = $("#batch-run-err");                  // refusals of these buttons, and a lost batch
  const logBtn = $("#batch-log");                      // this batch's entries in the server log
  logBtn.hidden = false; logBtn.onclick = () => logShowRun(id);
  runErr.textContent = "";
  $("#batch-status-panel").classList.remove("stale");
  glideStop("batch:", true);                           // an earlier batch's bars
  foldBatchSetup(true);
  btn.disabled = true;                                 // after a Retry or Restart too: one batch at a time on this page
  cancelBtn.style.display = ""; cancelBtn.disabled = false; cancelBtn.textContent = "Cancel batch";
  retryBtn.style.display = "none";
  const controlErr = (msg) => { runErr.textContent = msg; };
  let canceling = false;                               // a cancel is under way: Pause is off too
  cancelBtn.onclick = async () => {
    canceling = pauseBtn.disabled = true;
    cancelBtn.disabled = true; cancelBtn.textContent = "Canceling…";
    if (!await sendControl(`/api/batch/${id}/cancel`, "cancel the batch", controlErr)) {
      canceling = pauseBtn.disabled = false;
      cancelBtn.disabled = false; cancelBtn.textContent = "Cancel batch";
    }
  };
  let paused = false;                                  // last-known server pause state
  pauseBtn.style.display = ""; pauseBtn.disabled = false; pauseBtn.textContent = "Pause";
  pauseBtn.onclick = async () => {
    pauseBtn.disabled = true;
    const action = paused ? "resume" : "pause";        // toggle against the known state
    pauseBtn.textContent = paused ? "Resuming…" : "Pausing…";
    if (!await sendControl(`/api/batch/${id}/${action}`, `${action} the batch`, controlErr)) {
      pauseBtn.disabled = canceling; pauseBtn.textContent = paused ? "Resume" : "Pause";
    }
  };
  const finish = () => {
    btn.disabled = false;
    showError($("#batch-projects-panel .panel-head"), "", "div");   // Start over was refused for this batch
    cancelBtn.style.display = "none";
    pauseBtn.style.display = "none"; pauseBtn.textContent = "Pause"; pauseBtn.disabled = false;
    foldBatchSetup(false);
  };
  const tick = async () => {
    let b;
    try {
      const r = await fetchTO(`/api/batch/${id}`);
      if (r.status >= 400 && r.status < 500) {         // refused for good (e.g. "unknown batch" after a server restart)
        runErr.textContent = "The server no longer knows this batch, probably because it restarted. Press Run batch to run it again.";
        $("#batch-status-panel").classList.add("stale");   // its last progress, greyed: nothing there is live now
        glideStop("batch:", true);                     // and its bars stop where they are
        finish(); return;
      }
      if (!r.ok) throw new Error(await errorText(r));
      b = await r.json();
    } catch (e) { setTimeout(tick, 1500); return; }   // transient — keep waiting, don't die
    renderBatchStatus(b, id, btn);
    if (reveal) { reveal = false; $("#batch-folded").scrollIntoView({ block: "nearest" }); }
    showQuestion(pauseBtn.parentElement, b.question, `/api/batch/${id}/answer`);
    paused = !!b.paused;                                // sync the toggle to the server
    pauseBtn.disabled = canceling;
    pauseBtn.textContent = b.paused ? "Resume" : "Pause";
    if (b.status === "done" || b.status === "canceled") {
      refreshCacheStats();
      finish();
      // A project that finished with a failed/canceled file counts too: the retry re-runs just those
      // files. The button counts the source files it runs again (all of a project that has none).
      const bad = (s) => s === "error" || s === "canceled";
      const failed = b.projects.filter((p) => bad(p.status) || (p.files || []).some((f) => bad(f.status)))
        .reduce((n, p) => n + ((p.files_failed + p.files_canceled) || p.sources), 0);
      batchFinished = failed ? "" : batchStarted;
      if (failed) {
        retryBtn.style.display = "";
        retryBtn.disabled = false;
        retryBtn.textContent = `Retry ${failed} file${failed === 1 ? "" : "s"}`;
        retryBtn.onclick = async () => {
          retryBtn.disabled = true;
          runErr.textContent = "";
          try {
            const r = await fetchTO(`/api/batch/${id}/retry`,
              { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }, 30000);
            if (!r.ok) { runErr.textContent = failText("retry", await errorText(r)); retryBtn.disabled = false; return; }
            retryBtn.style.display = "none";
            pollBatch(id, btn);                        // resume polling the same batch
          } catch (e) { runErr.textContent = failText("retry", "the server didn't answer"); retryBtn.disabled = false; }
        };
      }
      return;
    }
    setTimeout(tick, 800);
  };
  tick();
}

// status word -> { display label, css class } for the per-item chip.
const BATCH_STATE = {
  queued:   { label: "Queued",   cls: "queued" },
  running:  { label: "Running",  cls: "running" },
  done:     { label: "Done",     cls: "done" },
  error:    { label: "Failed",   cls: "error" },
  canceled: { label: "Canceled", cls: "canceled" },
};
// While a paused batch has released the GPU, what was running reads "Paused" (in the neutral chip);
// from Pause until then (the current track finishing), "Pausing…". Either way it keeps its percentage.
let batchParked = false, batchPausing = false;
// No Batch bar glides while the batch is paused, waiting for an answer, or has ended.
let batchHolding = false;
// A Batch row's (or the whole batch's) bar: it glides while the row runs (see glideBar). A row that
// has ended (done, canceled, failed) shows the server's figure.
const rowGlide = (key, r, draw) => {
  const live = r.status === "running" && !r.canceling && !batchHolding;
  const look = live ? "run" : r.status === "running" || r.status === "queued" ? "hold" : "end";
  return glideBar(key, r.progress, live ? r.step_end : null, look, draw);
};
// With one project, its own bar and the counts line only repeat the overall bar and its chip.
let batchSingle = false;
const batchMeta = (status) => (batchParked || batchPausing) && status === "running"
  ? { label: batchParked ? "Paused" : "Pausing…", cls: "queued" }
  : BATCH_STATE[status] || { label: status, cls: "queued" };
// A project that finished with failed or canceled files says how many of its files are done, in red
// when one failed, grey when they were only canceled; not the clean green Done.
const partlyDone = (p) => p.status === "done" && (p.files_failed || p.files_canceled);
// From the cancel until the row has really stopped (the server's `canceling`), it says so, in the grey
// of canceled, as the single run's Cancel button does: the track in progress stops at its next chunk.
const CANCELING = { label: "Canceling…", cls: "canceled" };
const projectMeta = (p) => p.canceling ? CANCELING : partlyDone(p)
  ? { label: `${p.files_done} of ${p.sources} done`, cls: p.files_failed ? "error" : "canceled" }
  : batchMeta(p.status);
const fileMeta = (f) => f.canceling ? CANCELING : batchMeta(f.status);

function renderBatchStatus(b, id, btn) {
  showGpuNote($("#batch-gpu"), b, batchCardNote);

  const ended = b.status === "done" || b.status === "canceled";
  batchParked = !!(b.paused && b.gpu_freed && !ended);
  batchPausing = !!(b.paused && !b.gpu_freed && !ended);
  batchHolding = ended || batchParked || !!b.question;
  // Rows the batch no longer has (removed ones) leave the glide list.
  const rows = new Set([`batch:${b.id}`]);
  b.projects.forEach((p, i) => {
    rows.add(`batch:${id}:${i}`);
    (p.files || []).forEach((_, j) => rows.add(`batch:${id}:${i}:${j}`));
  });
  for (const k of [...glides.keys()]) if (k.startsWith("batch:") && !rows.has(k)) glides.delete(k);
  const counts ={ queued: 0, running: 0, paused: 0, done: 0, partly: 0, error: 0, canceled: 0 };
  b.projects.forEach((p) => {
    const k = batchParked && p.status === "running" ? "paused" : partlyDone(p) ? "partly" : p.status;
    counts[k] = (counts[k] || 0) + 1;
  });
  const total = b.projects.length;
  batchSingle = total === 1;

  // Audio totals make the % concrete: it's measured by audio length × tracks, so show how much of
  // that total has been transcribed vs the whole, said to be per track, and the recordings' own
  // length, each counted once (e.g. "2h 44m / 7h 24m of track audio · recordings 2h 28m").
  const totalWeight = b.projects.reduce((a, p) => a + (p.weight || 0), 0);
  const doneWeight = b.projects.reduce((a, p) => a + (p.weight || 0) * (p.progress || 0), 0);
  const length = b.projects.reduce((a, p) => a + (p.duration || 0), 0);
  const recordings = b.projects.reduce((a, p) => a + (p.sources || 0), 0) === 1 ? "recording" : "recordings";
  const audio = totalWeight > 0 ? [`${fmtElapsed(doneWeight)} / ${fmtElapsed(totalWeight)} of track audio`] : [];
  if (length > 0) audio.push(`${recordings} ${fmtElapsed(length)}`);
  // Non-breaking spaces: in a narrow window the two figures move to the next line together, whole.
  const audioText = audio.length ? ` · ${audio.join(" · ").replaceAll(" ", "\u00a0")}` : "";

  const pauseText = (b.paused && !ended)
    ? (b.gpu_freed ? "  ·  Paused · GPU released" : "  ·  Pausing… (finishing the current track)")
    : "";
  const summaryText = `${counts.done} of ${total} projects complete${pauseText}`;
  // Overall bar: weighted by each project's audio length × tracks, so a long project moves it more.
  // It glides between polls, and its figure in the summary line with it.
  const overallOf = (pct) => ` · overall ${pct}%${audioText} · ${fmtElapsed(b.elapsed)} elapsed`;
  const shown = rowGlide(`batch:${b.id}`, b, (f, done) => {
    drawBar($("#batch-bar"), $("#batch-pct"), f, done);
    const line = $("#batch-status .batch-summary > .muted");
    if (line) line.textContent = overallOf(glidePct(f, done));
  });
  const overallText = overallOf(glidePct(shown, shown >= 1));
  const parts = [];
  for (const [k, label] of [["running", "running"], ["paused", "paused"], ["queued", "queued"], ["done", "done"],
                            ["partly", "partly done"], ["error", "failed"], ["canceled", "canceled"]]) {
    if (counts[k]) parts.push(`${counts[k]} ${label}`);
  }
  const countsText = parts.join("  ·  ");

  // Per-file extract-vs-transcribe tally: real read + ffmpeg time (which overlaps the prior file's
  // GPU run) vs actual GPU transcription — the read-bound vs GPU-bound answer, live.
  let tRead = 0, tGpu = 0;
  b.projects.forEach((p) => (p.files || []).forEach((f) => {
    if (f.extract_seconds > 0 || f.status === "done" || f.status === "running") {
      tRead += f.extract_seconds || 0;
      tGpu += f.elapsed || 0;            // elapsed is the GPU clock; extraction is tracked separately
    }
  }));
  const timingText = (tRead + tGpu) > 0
    ? `${fmtElapsed(tRead)} reading/extracting · ${fmtElapsed(tGpu)} on GPU so far`
    : "";

  // Structure signature — only a change here (a different batch, a changed project/file count, or
  // the batch ending) triggers a full rebuild. Status / % / message changes are applied in place,
  // so the scrollable file list is never torn out from under an active scroll (rebuilding it every
  // poll killed trackpad momentum and dropped wheel events — that was the "freeze").
  const root = $("#batch-status");
  const sig = `${b.id}|${ended ? 1 : 0}|` +
    b.projects.map((p) => (p.files ? p.files.length : 0)).join(",");

  if (root.dataset.sig === sig) {                          // steady state — surgical in-place update
    root.querySelector(".batch-summary > :first-child").textContent = summaryText;
    root.querySelector(".batch-summary > .muted").textContent = overallText;
    root.querySelector(".batch-counts").textContent = countsText;
    root.querySelector(".batch-counts").style.display = batchSingle ? "none" : "";
    root.querySelector(".batch-timing").textContent = timingText;
    b.projects.forEach((p, i) =>
      updateBatchItem(root.querySelector(`.batch-item[data-pidx="${i}"]`), p, i, id, btn, ended));
    return;
  }

  // Structure changed (or first render) — full rebuild, preserving any file-list scroll positions.
  const scrolls = {};
  root.querySelectorAll(".batch-files").forEach((f) => {
    if (f.dataset.pidx != null) scrolls[f.dataset.pidx] = f.scrollTop;
  });
  root.dataset.sig = sig;
  root.innerHTML = "";
  root.append(el("div", { className: "batch-summary" },
    el("span", { textContent: summaryText }),
    el("span", { className: "muted", textContent: overallText })));
  root.append(el("div", { className: "batch-counts muted", textContent: countsText,
    style: batchSingle ? "display:none" : "" }));
  root.append(el("div", { className: "batch-timing muted", textContent: timingText }));
  b.projects.forEach((p, i) => root.append(buildBatchItem(p, i, id, btn, ended)));
  root.querySelectorAll(".batch-files").forEach((f) => {
    if (f.dataset.pidx != null && scrolls[f.dataset.pidx] != null)
      f.scrollTop = scrolls[f.dataset.pidx];
  });
}

// A row's X is off for as long as the row is canceling, also when its project or the whole batch
// was canceled. It is changed only when the server's answer changes, so an X just pressed stays off
// while an answer from before the press still comes in.
function syncCancel(x, row, title) {
  const on = String(!!row.canceling);
  if (x.dataset.canceling === on) return;
  x.dataset.canceling = on;
  x.disabled = !!row.canceling;
  x.title = row.canceling ? "Canceling…" : title;
}

// Project action control: Cancel while active (queued/running) — the queue continues; Restart once
// finished (re-runs mid-batch by queuing until the GPU frees, or immediately if the batch ended).
// data-kind lets the in-place updater swap it only when the active↔finished state actually flips.
function projectActionBtn(p, i, id, btn, ended) {
  if (p.status === "running" || p.status === "queued") {
    const cancel = el("button", { className: "ghost icon-only bi-act" }, icon("close"));
    cancel.dataset.kind = "cancel";
    syncCancel(cancel, p, "Cancel this item");
    cancel.onclick = async () => {
      cancel.disabled = true; cancel.title = "Canceling…";
      try {
        const r = await fetch(`/api/batch/${id}/project/${i}/cancel`, { method: "POST" });
        if (!r.ok) {
          rowError(cancel, failText("cancel", await errorText(r)));
          cancel.disabled = false; cancel.title = "Cancel this item";
        }
      } catch {}
    };
    return cancel;
  }
  const restart = el("button", { className: "ghost bi-act", textContent: "Restart",
    title: ended ? "Run this item again" : "Run this item again (queues until the batch frees up)" });
  restart.dataset.kind = "restart";
  restart.onclick = async () => {
    restart.disabled = true; restart.textContent = "Restarting…";
    try {
      const r = await fetchTO(`/api/batch/${id}/retry`,
        { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ projects: [i] }) }, 30000);
      if (!r.ok) {
        rowError(restart, failText("restart", await errorText(r)));
        restart.disabled = false; restart.textContent = "Restart"; return;
      }
      if (ended) pollBatch(id, btn);                      // polling had stopped — resume it
    } catch (e) {
      rowError(restart, failText("restart", "the server didn't answer"));
      restart.disabled = false; restart.textContent = "Restart";
    }
  };
  return restart;
}

// A row button's refusal goes on a line of its own under the row's head (a batch row has no room
// beside its buttons), and stays there while the row updates in place ("" empties it).
function rowError(button, msg) {
  const head = button.closest(".batch-item-head, .bf-head");
  let n = head.parentElement.querySelector(":scope > .err-beside");
  if (!n) {
    if (!msg) return;
    n = el("div", { className: "err err-beside" });
    head.after(n);
  }
  n.textContent = msg;
}

function projectHead(p, i, id, btn, ended, meta) {
  return el("div", { className: "batch-item-head" },
    el("span", { className: "bi-name", textContent: p.name }),
    el("span", { className: `chip-status ${meta.cls}`, textContent: meta.label }),
    el("span", { className: "bi-pct", textContent: rowPct(p, Math.round((p.progress || 0) * 100)) }),
    el("div", { className: "spacer" }),
    el("span", { className: "muted bi-elapsed", textContent: fmtElapsed(p.elapsed) }),
    wroteFiles(p) ? openFolderBtn(id, i) : "",
    p.status === "done" && !(p.files && p.files.length)
      ? openResultBtn(`/api/batch/${id}/project/${i}/result`) : "",
    projectActionBtn(p, i, id, btn, ended));
}

// "Open folder" on a project that wrote transcripts: the server opens that folder in the file
// explorer. It takes the folder from its own record of the batch, so only a batch and project number go.
const wroteFiles = (p) => (p.status === "done" && !(p.files && p.files.length)) || (p.files || []).some((f) => f.status === "done");
function openFolderBtn(id, i) {
  const b = el("button", { className: "ghost bi-folder", textContent: "Open folder",
    title: "Open this project's output folder in the file explorer" });
  b.onclick = async () => {
    b.disabled = true;
    rowError(b, "");
    try {
      const r = await fetchTO(`/api/batch/${id}/project/${i}/open-folder`, { method: "POST" }, 15000);
      if (!r.ok) rowError(b, failText("open the folder", await errorText(r)));
    } catch { rowError(b, failText("open the folder", "the server didn't answer")); }
    b.disabled = false;
  };
  return b;
}

// "Open in editor" on a finished batch row: loads its transcript into Edit Transcript with the
// source attached (waveform + per-line playback), and switches there. The batch keeps running.
function openResultBtn(url) {
  const b = el("button", { className: "ghost bi-open", textContent: "Open in editor",
    title: "Review this transcript in Edit Transcript" });
  b.onclick = () => openBatchResult(url, b);
  return b;
}

let batchOpening = 0;   // counts the transcripts opened from Batch: only the last one asked for goes in the editor
async function openBatchResult(url, b) {
  const mine = ++batchOpening;
  b.disabled = true;
  rowError(b, "");
  try {
    const r = await fetchTO(url, {}, 30000);
    if (!r.ok) throw new Error((await errorText(r)) || r.statusText);
    const { merged, source_path, output_dir } = await r.json();
    if (mine !== batchOpening) { b.disabled = false; return; }
    if (!(await mayDrop("Replace the transcript in Edit Transcript?", "Replace", unexported($("#editor-edit"))))) {
      b.disabled = false;
      b.focus();
      return;
    }
    const before = editMerged;
    loadEdit(JSON.stringify(merged), "result.json", output_dir);
    const opened = editMerged;                         // still `before` when the transcript couldn't be read
    if (source_path && opened !== before) {
      const a = await fetchTO("/api/add-path", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: [source_path] }) }, 60000);
      const items = a.ok ? await a.json() : [];
      if (editMerged !== opened) { b.disabled = false; return; }   // another transcript is in the editor by now
      if (items.length) {
        const it = items[0];
        editPreview = { file_id: it.file_id, path: it.path, name: it.source.filename, duration: it.source.duration,
          trackOf: trackOf(merged) };
        $("#edit-attach-name").textContent = it.source.filename;
        renderEditor($("#editor-edit"), editMerged, editPreview);
      }
    }
    document.querySelector('.tab-btn[data-tab="edit"]').click();
  } catch (e) {
    rowError(b, failText("open this transcript", e.name === "AbortError" || e.message === "Failed to fetch" ? "the server didn't answer" : e.message));
  }
  b.disabled = false;
}

function projectDetail(p, meta, pct) {
  if (p.error) return el("div", { className: "bi-msg bi-err" }, icon("warn", 13), " " + p.error);
  if (p.status === "done") {
    return el("div", { className: "bi-msg muted",
      textContent: `${labelPercents(capFirst(p.message || "done"))}${p.output_dir ? " · " + p.output_dir : ""}` });
  }
  if (p.status === "running") {
    return el("div", { className: "bi-msg muted",
      textContent: p.canceling ? `${pct}% done · ${labelPercents(p.message || "")}`
        : batchNow(p.message, (p.files || []).map((f) => f.name)) });
  }
  return el("div", { className: "bi-msg muted", textContent: capFirst(p.message || meta.label) });
}

// A project's language_warning on a line of its own: none ([]) when it has none, or when its files' rows say it.
const projectWarning = (p) => (p.language_warning && !(p.files || []).some((f) => f.language_warning)
  ? [el("div", { className: "bi-msg warn", textContent: p.language_warning })] : []);

// One project row: name + status chip + (cancel | restart), its own progress bar + detail.
// A project row's bar and the figure in its heading, gliding (see glideBar); the figure to show.
const glideItem = (card, p, id, i) => rowGlide(`batch:${id}:${i}`, p, (f, done) => {
  drawBar(card.querySelector(":scope > .bi-bar > div"), null, f, done);
  const fig = card.querySelector(".bi-pct");
  if (fig) fig.textContent = rowPct(p, glidePct(f, done));
});

function buildBatchItem(p, i, id, btn, ended) {
  const meta = projectMeta(p);
  const pct = Math.round((p.progress || 0) * 100);
  const card = el("div", { className: `batch-item state-${meta.cls}` });
  card.dataset.pidx = String(i);
  card.append(projectHead(p, i, id, btn, ended, meta));
  // Per-item bar — only once there's something to show (skip idle queued rows).
  if (!batchSingle && (p.status === "running" || (pct > 0 && pct < 100))) {
    card.append(el("div", { className: "bar bi-bar" }, el("div", {})));
  }
  glideItem(card, p, id, i);
  card.append(projectDetail(p, meta, pct), ...projectWarning(p));
  // Per-file projects: a row per source file, each with its own status + cancel/restart.
  if (p.files && p.files.length) {
    const files = el("div", { className: "batch-files" });
    files.dataset.pidx = String(i);          // lets renderBatchStatus preserve its scroll across rebuilds
    p.files.forEach((f, fi) => files.append(buildBatchFile(f, i, fi, id, btn, ended)));
    card.append(files);
  }
  return card;
}

// Update a project card in place: the head's fields are changed, and its buttons kept (a button
// replaced every poll lost clicks that landed between press and release); the bar and detail line
// are rebuilt. The scrollable file list stays alive and its rows update in place too.
function updateBatchItem(card, p, i, id, btn, ended) {
  if (!card) return;
  const meta = projectMeta(p);
  const pct = Math.round((p.progress || 0) * 100);
  card.className = `batch-item state-${meta.cls}`;

  const head = card.querySelector(".batch-item-head");
  const chip = head.querySelector(".chip-status");
  chip.className = `chip-status ${meta.cls}`;
  chip.textContent = meta.label;
  head.querySelector(".bi-elapsed").textContent = fmtElapsed(p.elapsed);
  const folder = head.querySelector(".bi-folder");
  if (wroteFiles(p) && !folder) head.insertBefore(openFolderBtn(id, i), head.querySelector(".bi-open, .bi-act"));
  else if (!wroteFiles(p) && folder) folder.remove();
  const wantOpen = p.status === "done" && !(p.files && p.files.length);
  const open = head.querySelector(".bi-open");
  if (wantOpen && !open) head.insertBefore(openResultBtn(`/api/batch/${id}/project/${i}/result`), head.querySelector(".bi-act"));
  else if (!wantOpen && open) open.remove();
  const act = head.querySelector(".bi-act");
  const wantKind = (p.status === "running" || p.status === "queued") ? "cancel" : "restart";
  if (!act || act.dataset.kind !== wantKind) {             // only swap when active↔finished flips
    const fresh = projectActionBtn(p, i, id, btn, ended);
    if (act) act.replaceWith(fresh); else head.append(fresh);
  } else if (wantKind === "cancel") syncCancel(act, p, "Cancel this item");

  const files = card.querySelector(".batch-files");        // the scroll container — must survive
  card.querySelectorAll(":scope > .bi-bar, :scope > .bi-msg").forEach((c) => c.remove());
  const frag = document.createDocumentFragment();
  if (!batchSingle && (p.status === "running" || (pct > 0 && pct < 100))) {
    frag.append(el("div", { className: "bar bi-bar" }, el("div", {})));
  }
  frag.append(projectDetail(p, meta, pct), ...projectWarning(p));
  head.after(frag);
  glideItem(card, p, id, i);

  if (files && p.files) {
    p.files.forEach((f, fi) =>
      updateBatchFile(files.querySelector(`.batch-file[data-fidx="${fi}"]`), f, i, fi, id, btn, ended));
  }
}

// File action control (Cancel while active / Restart once finished), data-kind tagged for in-place swap.
function fileActionBtn(f, pidx, fidx, id, btn, ended) {
  if (f.status === "running" || f.status === "queued") {
    const cancel = el("button", { className: "ghost icon-only bi-act" }, icon("close"));
    cancel.dataset.kind = "cancel";
    syncCancel(cancel, f, "Cancel this file");
    cancel.onclick = async () => {
      cancel.disabled = true; cancel.title = "Canceling…";
      try {
        const r = await fetch(`/api/batch/${id}/project/${pidx}/file/${fidx}/cancel`, { method: "POST" });
        if (!r.ok) {
          rowError(cancel, failText("cancel", await errorText(r)));
          cancel.disabled = false; cancel.title = "Cancel this file";
        }
      } catch {}
    };
    return cancel;
  }
  const restart = el("button", { className: "ghost bi-act", textContent: "Restart",
    title: ended ? "Run this file again" : "Run this file again (queues until the card frees up)" });
  restart.dataset.kind = "restart";
  restart.onclick = async () => {
    restart.disabled = true; restart.textContent = "…";
    try {
      const r = await fetchTO(`/api/batch/${id}/project/${pidx}/file/${fidx}/restart`, { method: "POST" }, 30000);
      if (!r.ok) {
        rowError(restart, failText("restart", await errorText(r)));
        restart.disabled = false; restart.textContent = "Restart"; return;
      }
      if (ended) pollBatch(id, btn);                      // polling had stopped — resume it
    } catch (e) {
      rowError(restart, failText("restart", "the server didn't answer"));
      restart.disabled = false; restart.textContent = "Restart";
    }
  };
  return restart;
}

function fileDetailText(f, meta, pct) {
  return f.error ? f.error
    : (f.status === "done" ? labelPercents(capFirst(f.message || "done"))
       : (f.status === "running" ? (f.canceling ? `${pct}% done · ${labelPercents(f.message || "")}` : batchNow(f.message))
          : capFirst(f.message || meta.label)));
}

// Per-file read-vs-GPU split, shown once extraction has been measured (running or done): the real
// time spent reading + extracting the source (ffmpeg) vs the actual GPU transcription.
function fileTiming(f) {
  if (!(f.extract_seconds > 0) || (f.status !== "done" && f.status !== "running")) return null;
  const gpu = f.elapsed || 0;            // elapsed is the GPU clock; extraction is tracked separately
  return `read ${fmtElapsed(f.extract_seconds)} · gpu ${fmtElapsed(gpu)}`;
}

// One file row inside a per-file project: name + status chip + cancel/restart + its own bar.
function buildBatchFile(f, pidx, fidx, id, btn, ended) {
  const meta = fileMeta(f);
  const pct = Math.round((f.progress || 0) * 100);
  const row = el("div", { className: `batch-file state-${meta.cls}` });
  row.dataset.fidx = String(fidx);

  const detail = fileDetailText(f, meta, pct);
  const msg = el("span", { className: "muted bf-msg", textContent: detail, title: detail });
  if (f.error) msg.style.color = "var(--bleed)";

  const head = el("div", { className: "bf-head" },
    el("span", { className: "bf-name", textContent: f.name, title: f.name }),
    el("span", { className: `chip-status ${meta.cls}`, textContent: meta.label }),
    el("span", { className: "bf-pct", textContent: rowPct(f, pct) }));
  head.append(el("div", { className: "spacer" }), msg);
  if (f.status === "done") head.append(openResultBtn(`/api/batch/${id}/project/${pidx}/file/${fidx}/result`));
  head.append(fileActionBtn(f, pidx, fidx, id, btn, ended));
  row.append(head);
  const tl = fileTiming(f);
  if (tl) row.append(el("div", { className: "bf-timing muted", textContent: tl }));
  row.append(el("div", { className: "bf-warn warn", textContent: f.language_warning || "" }));
  if (f.status === "running" || (pct > 0 && pct < 100)) {
    row.append(el("div", { className: "bar bf-bar" }, el("div", {})));
  }
  glideFile(row, f, id, pidx, fidx);
  return row;
}

// A file row's bar and the figure in its heading, gliding (see glideBar).
const glideFile = (row, f, id, pidx, fidx) => rowGlide(`batch:${id}:${pidx}:${fidx}`, f, (frac, done) => {
  drawBar(row.querySelector(".bf-bar > div"), null, frac, done);
  const fig = row.querySelector(".bf-pct");
  if (fig) fig.textContent = rowPct(f, glidePct(frac, done));
});

// Update a file row in place — mutate fields only, never replace the row node, so the list's scroll
// position and momentum survive every poll.
function updateBatchFile(row, f, pidx, fidx, id, btn, ended) {
  if (!row) return;
  const meta = fileMeta(f);
  const pct = Math.round((f.progress || 0) * 100);
  row.className = `batch-file state-${meta.cls}`;
  const head = row.querySelector(".bf-head");

  const chip = head.querySelector(".chip-status");
  chip.className = `chip-status ${meta.cls}`;
  chip.textContent = meta.label;

  const detail = fileDetailText(f, meta, pct);
  const msg = head.querySelector(".bf-msg");
  msg.textContent = detail; msg.title = detail;
  msg.style.color = f.error ? "var(--bleed)" : "";

  let open = head.querySelector(".bi-open");             // only while done; kept across polls
  if (f.status === "done" && !open) {
    open = openResultBtn(`/api/batch/${id}/project/${pidx}/file/${fidx}/result`);
    head.insertBefore(open, head.querySelector(".bi-act"));
  } else if (f.status !== "done" && open) {
    open.remove();
  }

  const act = head.querySelector(".bi-act");
  const wantKind = (f.status === "running" || f.status === "queued") ? "cancel" : "restart";
  if (!act || act.dataset.kind !== wantKind) {             // only swap when active↔finished flips
    const fresh = fileActionBtn(f, pidx, fidx, id, btn, ended);
    if (act) act.replaceWith(fresh); else head.append(fresh);
  } else if (wantKind === "cancel") syncCancel(act, f, "Cancel this file");

  let tl = row.querySelector(".bf-timing");
  const tlText = fileTiming(f);
  row.querySelector(".bf-warn").textContent = f.language_warning || "";
  if (tlText) {
    if (!tl) { tl = el("div", { className: "bf-timing muted" }); head.after(tl); }
    tl.textContent = tlText;
  } else if (tl) {
    tl.remove();
  }

  let bar = row.querySelector(".bf-bar");
  if (f.status === "running" || (pct > 0 && pct < 100)) {
    if (!bar) { bar = el("div", { className: "bar bf-bar" }, el("div", {})); row.append(bar); }
  } else if (bar) {
    bar.remove();
  }
  glideFile(row, f, id, pidx, fidx);
}

// =======================================================================================
// Models tab — what's on disk, downloads (progress + Cancel, resumable), removal
// =======================================================================================
const LANG_SELECTS = ["#opt-language", "#batch-language", "#label-language"];
// modelsAsked counts the requests for the list; modelsDrawn is the list on screen, as text.
let modelsPoll = null, modelsAsked = 0, modelsDrawn = "";
let ptModelId = "whisper:large-v3";   // the model that writes European Portuguese (the Portugal model setting)

const fmtSize = (mb) => (mb >= 1000 ? `${(mb / 1000).toFixed(1)} GB` : `${mb} MB`);
const isDownloading = (m) => !!(m.download && m.download.active);   // queued, connecting, downloading or retrying

// When the list is asked again: each second while something downloads, for live progress. Otherwise
// every few seconds while the Models page is the one shown, so a download that a run starts (here, or
// from the CLI or MCP) appears on it.
const MODELS_IDLE_MS = 3000;
function pollModels(downloading) {
  const shown = () => $("#tab-models").classList.contains("active");
  clearTimeout(modelsPoll);
  if (downloading) modelsPoll = setTimeout(refreshModels, 1000);
  else if (shown()) modelsPoll = setTimeout(() => { if (shown()) refreshModels(true); }, MODELS_IDLE_MS);
}

// `idle` (true only from the timer above): a check that redraws nothing when nothing changed, so it
// doesn't take a click, a tooltip or an open dropdown with it.
async function refreshModels(idle) {
  let data;
  const load = $("#models-load");
  const at = ++modelsAsked;
  // Until the list has loaded once, say so: the first call takes about 10 s.
  if (idle !== true && !$("#models-whisper").rows.length) { load.className = "muted"; load.replaceChildren("Loading models…"); load.style.display = ""; }
  // first call loads the speech library on the server (~10 s), hence the long timeout
  let why = "";
  try {
    const r = await fetchTO("/api/models", {}, 60000);
    if (r.ok) data = await r.json(); else why = await errorText(r);
  } catch { why = "the server didn't answer"; }
  if (idle === true && at !== modelsAsked) return;     // asked again since: this answer may be older
  if (!data) {
    const text = `Couldn't load the model list: ${why}. `;
    // Built once: a check that fails the same way leaves "Try again", and the focus on it, alone.
    if (load.style.display === "none" || load.firstChild?.textContent !== text) {
      const again = el("button", { className: "ghost", textContent: "Try again" });
      again.onclick = refreshModels;
      load.className = "err"; load.replaceChildren(text, again);
      load.style.display = "";
    }
    pollModels(false);
    return;
  }
  const shownError = load.style.display !== "none";
  load.style.display = "none";
  // Free disk space moves all the time and isn't drawn: not a change.
  const list = JSON.stringify({ ...data, disk_free: 0 });
  if (idle === true && !shownError && list === modelsDrawn) return pollModels(false);
  modelsDrawn = list;
  ptModelId = data.pt_model !== "camoes" ? "whisper:large-v3"
    : data.models.some((m) => m.id === "whisper:camoes" && m.installed) || !data.models.some((m) => m.id === "whisper:camoes-int8" && m.installed)
      ? "whisper:camoes" : "whisper:camoes-int8";
  renderModels(data);
  renderGroup("whisper", data.models, data.disk_free);
  renderGroup("align", data.models, data.disk_free);
  annotateLanguages(data.models, data.variants, data.active);
  renderMyLanguages(data);
  fillersFromModels(data);
  $("#auto-portuguese").value = data.auto_portuguese || "";
  $("#pt-model").value = data.pt_model || "large-v3";
  $("#pt-punctuation").checked = !!data.pt_punctuation;
  $("#pt-punctuation").disabled = data.pt_model !== "camoes";   // large-v3 punctuates its own words
  $("#pt-punctuation ~ .why").hidden = false;   // disabled and reason-less until the settings are known
  renderWorkingFolder(data);
  pollModels(data.models.some(isDownloading));
}

// A refused model button's sentence, by model id. The lists are rebuilt on every refresh, so the
// row shows it from here until that model's next action or a tab switch.
const modelErr = {};
async function modelRequest(m, path, method, what) {
  delete modelErr[m.id];
  try {
    const r = await fetch(`/api/models/${encodeURIComponent(m.id)}${path}`, { method });
    if (!r.ok) modelErr[m.id] = failText(what, await errorText(r));
  } catch { modelErr[m.id] = failText(what, "the server didn't answer"); }
}

function modelAction(m, active) {
  const call = async (path, method, what) => { await modelRequest(m, path, method, what); refreshModels(); };
  const refused = modelErr[m.id] ? el("span", { className: "err", textContent: modelErr[m.id] }) : "";
  const d = m.download;
  if (isDownloading(m)) {
    const pct = d.total ? (100 * d.done) / d.total : 0;
    const cancel = el("button", { className: "ghost", textContent: "Cancel" });
    cancel.onclick = () => call("/cancel", "POST", "cancel the download");
    return el("span", { className: "dl dl-live" }, el("div", { className: "bar" }, el("div", { style: `width:${pct}%` })),
      el("span", { className: "meta", textContent: d.text }), refused, cancel);
  }
  if (m.installed) {
    const inUse = m.id === active;
    const rm = el("button", { className: "ghost danger", textContent: "Remove", disabled: inUse,
      title: inUse ? "in use — choose another speech model first" : "delete from disk" });
    rm.onclick = () => call("", "DELETE", "remove this model");
    // A one-language model (CAMÕES) is chosen as the Portugal model, never app-wide.
    const use = m.info.for_language ? el("span", { className: "meta",
      textContent: m.id === ptModelId ? `used for ${m.info.languages}` : "not in use: see Portugal model" })
      : m.kind !== "align" && !inUse ? el("button", { className: "ghost", textContent: "Use", title: "make this the speech model every run uses" }) : "";
    if (use.tagName === "BUTTON") use.onclick = () => call("/use", "POST", "use this model");
    // The name is green for downloaded (see renderModels); "In use" stands where Use would be.
    const first = use.tagName === "BUTTON" ? use : inUse ? el("span", { className: "ok", textContent: "In use" }) : "";
    return slots(refused, use.tagName === "BUTTON" ? "" : use, first, rm);
  }
  // A download that stopped part-way leaves its files on disk: Resume continues it, Remove deletes them.
  const get = el("button", { className: "ghost", textContent: m.partial ? "Resume" : "Download",
    title: m.partial ? "continue the download where it stopped" : "" });
  get.onclick = () => call("/download", "POST", m.partial ? "resume the download" : "download this model");
  const rm = m.partial ? el("button", { className: "ghost danger", textContent: "Remove", title: "delete the partial download from disk" }) : "";
  if (rm) rm.onclick = () => call("", "DELETE", "remove the partial download");
  const note = d && d.status === "error" ? el("span", { className: "err", textContent: d.error }) : "";
  const canceled = d && d.status === "canceled" ? el("span", { className: "meta st", textContent: "canceled" }) : "";
  return rm ? slots(refused || note, canceled, get, rm) : slots(refused || note, canceled, "", get);
}

// A row's actions in fixed places, so each kind lines up down the list: notes, then two places of
// one width (Use, Resume or "In use"; Download, Remove or Cancel). An empty place keeps its width.
function slots(note, note2, first, last) {
  const place = (x) => (x ? (x.classList.add("slot"), x) : el("span", { className: "slot" }));
  return el("span", { className: "dl" }, note, note2, place(first), place(last));
}

// One row per section: how many are downloaded, Download all (what isn't on disk), Cancel all, and
// progress across the queue.
// The buttons are built once and their labels updated in place: the 1 s refresh would otherwise
// swap a button out between mouse-down and mouse-up and the click would be lost.
function renderGroup(kind, models, free) {
  const box = $(`#models-${kind}-all`);
  // The Speech tab lists the Whisper models and the models beside Whisper ("speech") together.
  const group = models.filter((m) => m.kind === kind || (kind === "whisper" && m.kind === "speech"));
  const missing = group.filter((m) => !m.installed && !isDownloading(m));
  const active = group.filter(isDownloading);
  const post = (ms, path, what) => Promise.all(ms.map((m) => modelRequest(m, path, "POST", what))).then(refreshModels);
  if (!box.firstChild) {
    box.all = el("button", { className: "ghost" });
    box.count = el("span", { className: "meta" });
    box.cancel = el("button", { className: "ghost", textContent: "Cancel all" });
    box.meta = el("span", { className: "meta" });
    box.all.onclick = async () => {
      const { missing, free } = box.state, mb = missing.reduce((s, m) => s + m.size_mb, 0);
      const freeTxt = fmtSize(Math.round(free / 1e6));
      showError(box.all, "");
      if (mb * 1e6 > free) {
        showError(box.all, failText("download them all", `they need ${fmtSize(mb)} and ${freeTxt} is free on disk`));
        return;
      }
      if (await confirmBox(`Download ${missing.length} models, ${fmtSize(mb)} in total?\n${freeTxt} free on disk. They download two at a time; the rest wait in a queue.`, "Download all"))
        post(missing, "/download", "download this model");
    };
    box.cancel.onclick = () => post(box.state.active, "/cancel", "cancel the download");
    box.append(box.count, box.all, box.cancel, box.meta);
  }
  box.state = { missing, active, free };
  box.count.textContent = `${group.filter((m) => m.installed).length} of ${group.length} downloaded`;
  const mb = missing.reduce((s, m) => s + m.size_mb, 0);
  box.all.textContent = `Download all (${missing.length} model${missing.length === 1 ? "" : "s"} · ${fmtSize(mb)})`;
  const had = document.activeElement;
  box.all.style.display = missing.length ? "" : "none";
  box.cancel.style.display = box.meta.style.display = active.length ? "" : "none";
  // Download all hidden once everything is downloading (or Cancel all once nothing is): the focus
  // goes to the other one, if it shows.
  const other = had === box.all ? box.cancel : had === box.cancel ? box.all : null;
  if (other && had.style.display === "none" && other.style.display !== "none") other.focus({ preventScroll: true });
  if (active.length) {
    const total = active.reduce((s, m) => s + (m.download.total || m.size_mb * 1e6), 0);
    const done = active.reduce((s, m) => s + m.download.done, 0);
    const speed = active.reduce((s, m) => s + m.download.speed, 0);
    const queued = active.filter((m) => m.download.status === "queued").length;
    const parts = [`${active.length - queued} downloading` + (queued ? `, ${queued} queued` : ""),
      `${fmtSize(Math.round(done / 1e6))} of ${fmtSize(Math.round(total / 1e6))}`];
    // Not until it reads at least 0.1 MB/s: just started or stalled, "0.0 MB/s · about 9h left" says nothing.
    if (speed >= 5e4) parts.push(`${(speed / 1e6).toFixed(1)} MB/s`, `about ${fmtElapsed((total - done) / speed)} left`);
    box.meta.textContent = parts.join(" · ");
  }
  box.style.display = "";
}

const modelNames = {};   // the Benchmark's model name ("large-v3", "speech:parakeet-ultra") -> display name
let benchNamesKnown = false;   // modelNames filled from the Models list
const downloadNames = {};   // model id ("align:de") -> display name, for the Shutdown box

// Speech models grouped by what they cover; the catalog is already in this order.
const speechGroup = (m) => m.kind === "speech"
  ? (m.info.english_only ? "Other engines · English only" : "Other engines · several languages")
  : m.info.for_language ? "One language"
  : m.info.languages === "English only" ? "English only" : `Multilingual · ${m.info.languages}`;

// Language code -> name, from the word-timing models (filled by renderModels); the browser names
// the rest. "pt-PT" and "pt-BR" are named by their dropdown option.
const langNames = {};
const displayNames = (() => { try { return new Intl.DisplayNames(["en"], { type: "language" }); } catch { return null; } })();
function langName(code) {
  if (langNames[code]) return langNames[code];
  try { return displayNames?.of(code) || code; } catch { return code; }
}

// The language codes in `codes` that the speech model in use (`model`, from the list) doesn't
// cover; a run in one of them uses Whisper large-v3 for that track. None with a Whisper model in
// use. European Portuguese ("pt-PT") always runs on CAMÕES, so it is never one of them.
function notCovered(model, codes) {
  if (!model || model.kind !== "speech") return [];
  return codes.filter((c) => c && c !== "pt-PT" && !model.info.languages.includes(c.split("-")[0]));
}

// The line under "Languages I use" for those languages (`names`), or "" for none:
// "Cohere Transcribe doesn't cover Swedish; Swedish recordings use Whisper large-v3."
function fallbackNote(model, names) {
  if (!names.length) return "";
  const list = names.length < 2 ? names[0] : `${names.slice(0, -1).join(", ")} or ${names.at(-1)}`;
  return `${model} doesn't cover ${list}; ${names.length < 2 ? `${names[0]} recordings use` : "recordings in those languages use"} Whisper large-v3.`;
}
window.fallbackNote = fallbackNote;

// A downloaded model's name is green; this says so to a screen reader, which doesn't see colour.
const downloadedText = () => el("span", { className: "sr-only", textContent: " (downloaded)" });

// A model's buttons in both lists, each marked with its model's id by modelActionOf.
const modelButtons = (id) => [...document.querySelectorAll("#models-whisper button, #models-align button")]
  .filter((b) => b.dataset.model === id);
function modelActionOf(m, active) {
  const act = modelAction(m, active);
  act.querySelectorAll("button").forEach((b) => (b.dataset.model = m.id));
  return act;
}
// Which of a model's buttons (`texts`: their labels, in the row's order) takes the focus after a
// rebuild: the one with the same label, else the one in the same place counted from the row's end.
// Never Remove in place of another button: a key pressed as a download ends would delete the model
// just downloaded. Then the row's other button (Use, Resume), or none (-1).
function focusAfter(texts, keep) {
  const same = texts.indexOf(keep.text);
  if (same >= 0) return same;
  const at = Math.max(0, texts.length - 1 - keep.fromEnd);
  return texts[at] !== "Remove" ? at : texts.findIndex((t) => t !== "Remove");
}
window.focusAfter = focusAfter;

function renderModels(data) {
  data.models.forEach((m) => { downloadNames[m.id] = m.name; if (m.kind === "whisper") modelNames[m.id.slice(8)] = m.name; if (m.kind === "speech") modelNames[m.id] = m.name; });
  // The Benchmark's History and table may have been drawn before these names were known: draw them again, once.
  if (!benchNamesKnown) {
    benchNamesKnown = true;
    refreshBenchHistory();
    if (benchShown) renderBench(benchShown);
  }
  data.models.forEach((m) => { if (m.kind === "align") langNames[m.info.language] = m.name.replace(/ word timing$/, ""); });
  const w = $("#models-whisper"), a = $("#models-align");
  // The lists are rebuilt on every refresh (each second during a download). A model button that has
  // the focus keeps it: the same button, or else the one now in its place for that model (Download
  // becomes Cancel), counted from the row's end. Focus anywhere else stays where it is.
  const had = document.activeElement, id = had?.dataset?.model;
  const keep = id && (w.contains(had) || a.contains(had))
    ? { id, text: had.textContent, fromEnd: modelButtons(id).reverse().indexOf(had) } : null;
  w.innerHTML = a.innerHTML = "";
  let group = null;
  for (const m of data.models) {
    if (m.kind === "whisper" || m.kind === "speech") {
      if (speechGroup(m) !== group) {
        group = speechGroup(m);
        w.append(el("tr", { className: "grp" }, el("td", { colSpan: 3, textContent: group })));
      }
      // One line: name, then accuracy · speed (and the language, for a one-language model).
      // "accuracy" follows a rating ("good accuracy"), not a phrase with a comma ("near CAMÕES, no punctuation").
      const acc = m.info.accuracy.includes(",") ? m.info.accuracy : `${m.info.accuracy} accuracy`;
      // A model beside Whisper: how many languages (their names on hover), and where it runs if not
      // on the graphics card; its credit goes on a second small line.
      const other = m.kind === "speech";
      const langs = other && !m.info.english_only ? m.info.languages : [];
      const meta = `${acc} · ${m.info.speed}` + (m.info.for_language ? ` · ${m.info.languages}` : "")
        + (langs.length ? ` · ${langs.length} languages` : "") + (other && m.info.device === "processor" ? " · runs on the processor" : "");
      // A download's bar, text and Cancel, and a red sentence, go on a line under the row, and
      // "canceled" goes beside the name: in the row's last cell they would widen that column for
      // every row, and every size would move. The row keeps its two (empty) button places.
      let act = modelActionOf(m, data.active);
      const under = act.classList.contains("dl-live") ? [act] : [...act.querySelectorAll(":scope > .err")];
      const st = act.querySelector(":scope > .st");
      if (under[0] === act) act = slots("", "", "", "");
      w.append(el("tr", { className: under.length ? "has-line" : "" }, el("td", {}, el("span", { className: "mname" + (m.installed ? " got" : ""), textContent: m.name,
        title: m.installed ? "Downloaded" : "" }, m.installed ? downloadedText() : ""),
        el("span", { className: "meta", textContent: meta, title: langs.map(langName).sort().join(", ") }), st || "",
        other ? credit(m.info) : "", m.card_note ? el("div", { className: "meta", textContent: m.card_note }) : ""),
        el("td", { className: "size", textContent: fmtSize(m.size_mb) }),
        el("td", { className: "act" }, act)));
      if (under.length) w.append(el("tr", { className: "dl-line" }, el("td", { colSpan: 3 }, el("div", { className: "dl-under" }, ...under))));
    } else {
      const lang = m.name.replace(/ word timing$/, "");
      a.append(el("div", { className: "mg-item" },
        el("span", { className: "mg-name" + (m.installed ? " got" : ""), title: `Word timing for ${lang}` + (m.installed ? " · downloaded" : "") },
          lang, m.installed ? downloadedText() : "", " ", el("span", { className: "meta", textContent: m.info.language })),
        el("span", { className: "size", textContent: fmtSize(m.size_mb) }),
        modelActionOf(m, data.active)));
    }
  }
  if (keep) {
    const now = modelButtons(keep.id).filter((b) => !b.disabled);
    now[focusAfter(now.map((b) => b.textContent), keep)]?.focus({ preventScroll: true });
  }
}

// A model beside Whisper's credit line ("NVIDIA · CC BY 4.0 · 8-bit conversion by handy-computer"),
// its licence's name a link to the licence.
function credit(info) {
  const parts = info.credit.split(" · ").map((p) => p === info.licence
    ? el("a", { href: info.licence_url, target: "_blank", rel: "noopener", textContent: p }) : p);
  return el("div", { className: "meta credit" }, ...parts.flatMap((p, i) => (i ? [" · ", p] : [p])));
}

// Speech / Word-timing / Benchmark sub-tabs. Only visibility changes, so downloads and a Benchmark
// keep their live progress. The open one is remembered like the main tab (Speech, the default, isn't stored).
const MODELS_SUBS = { speech: "#models-speech", align: "#models-alignp", bench: "#models-benchp" };
function showModelsSub(sub) {
  document.querySelectorAll("#models-subtabs .subtab").forEach((x) => x.classList.toggle("active", x.dataset.sub === sub));
  for (const [k, id] of Object.entries(MODELS_SUBS)) $(id).style.display = k === sub ? "" : "none";
}
document.querySelectorAll("#models-subtabs .subtab").forEach((b) => {
  b.onclick = () => {
    showModelsSub(b.dataset.sub);
    if (b.dataset.sub === "speech") delete SAVED.modelsTab; else SAVED.modelsTab = b.dataset.sub;
    saveSettings();
  };
});
if (MODELS_SUBS[SAVED.modelsTab]) showModelsSub(SAVED.modelsTab);

// Language dropdowns say up front when picking a language means a download (and how big), and,
// with a model beside Whisper in use, which languages it doesn't cover: those use Whisper large-v3
// (the option in the warning colour, the note after its name).
function annotateLanguages(models, variants = {}, active = "") {
  const byId = Object.fromEntries(models.map((m) => [m.id, m]));
  for (const sel of LANG_SELECTS) {
    for (const o of $(sel)?.options || []) {
      if (!o.value) continue;
      o.dataset.base ||= o.textContent;
      const fallback = notCovered(byId[active], [o.value]).length > 0;
      // a plain language needs its word-timing model; a variant (pt-PT) may also need its speech model
      const need = [...(variants[o.value] || [`align:${o.value}`]), ...(fallback ? ["whisper:large-v3"] : [])]
        .map((id) => byId[id]).filter((m) => m && !m.installed && !isDownloading(m));
      const mb = need.reduce((n, m) => n + m.size_mb, 0);
      o.textContent = o.dataset.base + (fallback ? " · uses Whisper large-v3" : "") + (mb ? ` · ${fmtSize(mb)} download` : "");
      o.classList.toggle("lang-fallback", fallback);
    }
  }
}

// "Languages I use": a button per language (click to remove) and a dropdown to add one, from
// every language that has a word-timing model. Rebuilt only when the list changes, so the 1 s
// refresh during downloads doesn't close the dropdown.
// With a model beside Whisper in use, a language it doesn't cover shows in the warning colour, and
// a line under the list says those recordings use Whisper large-v3.
function renderMyLanguages(data) {
  const mine = data.my_languages || [], box = $("#my-languages"), add = $("#my-languages-add");
  const model = data.models.find((m) => m.id === data.active);
  // Portuguese, when Auto-detect treats it as Portugal's, runs on the Portugal model whatever is in use.
  const off = notCovered(model, mine.map((c) => (c === "pt" && data.auto_portuguese === "pt-PT" ? "pt-PT" : c)));
  const sig = [mine.join(","), data.active, data.auto_portuguese].join("|");
  if (box.dataset.sig === sig && add.options.length) return;
  box.dataset.sig = sig;
  const names = Object.fromEntries(data.models.filter((m) => m.kind === "align")
    .map((m) => [m.info.language, m.name.replace(/ word timing$/, "")]));
  const save = async (value) => {
    await saveSetting("/api/settings/my-languages", value, $("#my-languages-err"));
    add.value = "";   // back to "Add a language…" whether or not the list changes
    refreshModels();
  };
  box.innerHTML = add.innerHTML = "";
  box.append(...mine.map((c) => Object.assign(
    el("button", { className: "ghost" + (off.includes(c) ? " lang-fallback" : ""), textContent: `${names[c] || c} ×`,
      title: "remove from the languages I use" + (off.includes(c) ? ` · ${model.name} doesn't cover it` : "") }),
    { onclick: () => save(mine.filter((x) => x !== c)) })));
  if (!mine.length) box.append(el("span", { className: "muted", textContent: "none chosen: Auto-detect accepts any language" }));
  $("#my-languages-note").textContent = fallbackNote(model?.name, off.map((c) => names[c] || langName(c)));
  add.append(el("option", { value: "", textContent: "Add a language…" }),
    ...Object.entries(names).filter(([c]) => !mine.includes(c))
      .map(([c, n]) => el("option", { value: c, textContent: n })));
  add.onchange = () => { if (add.value) save([...mine, add.value]); };
}

// Saves one setting; a refusal is said beside its control (the refresh after it shows the value in force).
async function saveSetting(url, value, err) {
  err.textContent = "";
  try {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ value }) });
    if (!r.ok) err.textContent = failText("save this setting", await errorText(r));
    return r.ok;
  } catch { err.textContent = failText("save this setting", "the server didn't answer"); }
  return false;
}

// "Remove filler words": the switch, and one language's list at a time (a button per word, click to
// take it off; a box to add one). The editors are drawn again when the setting or a list changes.
let fillerLangNames = {};   // language code -> name, from the word-timing models (as "Languages I use")
async function refreshFillers() {
  try {
    const r = await fetch("/api/settings/fillers");
    if (!r.ok) return;
    const d = await r.json();
    const was = JSON.stringify(FILLERS);
    FILLERS = { on: d.on, words: d.words, mine: d.my_languages, defaults: d.defaults };
    // Only when something changed: a rebuilt word button can lose the click it was getting.
    if (JSON.stringify(FILLERS) !== was) { renderFillers(); redrawEditors(); }
  } catch { /* the server isn't up yet: the Models tab's own refresh says so */ }
}
// From the model list: the languages' names for the list's dropdown, and "Languages I use" (a line
// of unknown language uses their lists).
function fillersFromModels(data) {
  const names = Object.fromEntries(data.models.filter((m) => m.kind === "align")
    .map((m) => [m.info.language, m.name.replace(/ word timing$/, "")]));
  if (JSON.stringify(names) !== JSON.stringify(fillerLangNames)) { fillerLangNames = names; renderFillers(); }
  if (JSON.stringify(data.my_languages || []) !== JSON.stringify(FILLERS.mine || [])) refreshFillers();
}
// Every editor that shows a transcript, drawn again (its Include and Show choices stay).
function redrawEditors() {
  for (const id of ["#editor-transcribe", "#editor-label", "#editor-edit"]) {
    const box = $(id);
    if (box?._merged && box.querySelector("table.editor")) renderEditor(box, box._merged);
  }
}
function renderFillers() {
  $("#remove-fillers").checked = !!FILLERS.on;
  const sel = $("#fillers-lang"), box = $("#fillers-words");
  const lang = sel.value || fillerBase((FILLERS.mine || [])[0]) || "en";
  const names = { ...Object.fromEntries(Object.keys(FILLERS.words).map((c) => [c, c])), ...fillerLangNames };
  sel.replaceChildren(...Object.entries(names).sort((a, b) => a[1].localeCompare(b[1]))
    .map(([c, n]) => el("option", { value: c, textContent: n })));
  sel.value = names[lang] ? lang : "en";
  const words = FILLERS.words[sel.value] || [];
  box.replaceChildren(...words.map((w) => Object.assign(
    el("button", { className: "ghost", textContent: `${w} ×`, title: "take off the list" }),
    { onclick: () => saveFillerWords(sel.value, words.filter((x) => x !== w)) })));
  if (!words.length) box.append(el("span", { className: "muted", textContent: "none: nothing is removed in this language" }));
  const def = (FILLERS.defaults || {})[sel.value] || [];
  $("#fillers-reset").style.display = JSON.stringify(def) === JSON.stringify(words) ? "none" : "";
}
// words null puts back the language's default list.
async function saveFillerWords(language, words) {
  const err = $("#fillers-err");
  err.textContent = "";
  try {
    const r = await fetch("/api/settings/filler-words", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language, words }) });
    if (!r.ok) err.textContent = failText("save this list", await errorText(r));
  } catch { err.textContent = failText("save this list", "the server didn't answer"); }
  await refreshFillers();
}
function fillerWarn() {
  const w = $("#fillers-add").value.trim();
  $("#fillers-warn").textContent = w ? `"${w}" will be removed everywhere it appears, even where it is real content.` : "";
}
async function addFiller() {
  const input = $("#fillers-add"), w = input.value.trim(), lang = $("#fillers-lang").value;
  if (!w) return;
  await saveFillerWords(lang, [...(FILLERS.words[lang] || []), w]);
  if (!$("#fillers-err").textContent) { input.value = ""; fillerWarn(); }
}
$("#fillers-add").oninput = fillerWarn;
$("#fillers-add").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); addFiller(); } };
$("#fillers-add-btn").onclick = addFiller;
$("#fillers-reset").onclick = () => saveFillerWords($("#fillers-lang").value, null);
$("#fillers-lang").onchange = () => { $("#fillers-err").textContent = ""; renderFillers(); };
// A change made from the command line or MCP shows when the window is next focused.
window.addEventListener("focus", refreshFillers);
// "Remove filler words" on or off (this switch, and the Export pop-up's): saved, then the editors drawn again.
async function setRemoveFillers(on, err) {
  await saveSetting("/api/settings/remove-fillers", on, err);
  await refreshFillers();
  $("#remove-fillers").checked = !!FILLERS.on;   // a refused save: the switch shows the setting in force
}
$("#remove-fillers").onchange = (e) => setRemoveFillers(e.target.checked, $("#fillers-on-err"));
refreshFillers();

$("#auto-portuguese").onchange = async (e) => {
  await saveSetting("/api/settings/auto-portuguese", e.target.value || null, $("#pt-settings-err"));
  refreshModels();   // shows the choice in force, if the save was refused
};

// "Working folder": the folder in force in the box (unless it is being edited), Save once the box
// differs from it, and "Back to the default" while another folder is in use. Empty saves the default.
let workingFolder = { path: "", fallback: "" };
function renderWorkingFolder(data) {
  workingFolder = { path: data.working_folder || "", fallback: data.working_folder_default || "" };
  const box = $("#working-folder");
  box.placeholder = workingFolder.fallback;
  if (document.activeElement !== box) box.value = workingFolder.path;
  $("#working-folder-reset").style.display = workingFolder.path === workingFolder.fallback ? "none" : "";
  const problem = data.working_folder_problem || "", line = $("#working-folder-problem");
  line.textContent = problem && problem[0].toUpperCase() + problem.slice(1) + ".";   // the saved folder can't be used
  line.style.display = problem ? "" : "none";
  workingFolderEdited();
}
function workingFolderEdited() {
  $("#working-folder-save").disabled = $("#working-folder").value.trim() === workingFolder.path;
}
async function saveWorkingFolder(value) {
  if (await saveSetting("/api/settings/working-folder", value || null, $("#working-folder-err"))) {
    $("#working-folder").blur();
    refreshModels();   // the box shows the folder in force
  }
}
$("#working-folder").oninput = workingFolderEdited;
$("#working-folder").onkeydown = (e) => {
  if (e.key === "Enter") { e.preventDefault(); saveWorkingFolder(e.target.value.trim()); }
  else if (e.key === "Escape") { e.target.value = workingFolder.path; workingFolderEdited(); }
};
$("#working-folder-save").onclick = () => saveWorkingFolder($("#working-folder").value.trim());
$("#working-folder-reset").onclick = () => saveWorkingFolder(null);

$("#pt-model").onchange = async (e) => {
  await saveSetting("/api/settings/pt-model", e.target.value, $("#pt-settings-err"));
  refreshModels();   // the punctuation box, the pt-PT download size and the CAMÕES rows follow it
};

$("#pt-punctuation").onchange = async (e) => {
  await saveSetting("/api/settings/pt-punctuation", e.target.checked, $("#pt-settings-err"));
  refreshModels();   // pt-PT download size now includes large-v3
};

document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => {
  for (const id in modelErr) delete modelErr[id];   // a refusal is said until the user moves on
}));
document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", refreshModels));
document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", refreshCacheStats));
refreshModels();

// Benchmark: every downloaded speech model, load + transcription of the built-in English test
// and, when one is set, the person's own recording; each run that timed a model goes in the History.

// The own recording, as the server remembers it ({path, file, track (0-based), language, text, found,
// duration, tracks}), or null. Its text is saved as it is typed.
let benchRec = null;
const benchText = $("#bench-own-text"), benchLang = $("#bench-own-lang"), benchTrack = $("#bench-own-track");
benchLang.append(...[...$("#opt-language").options].map((o) => el("option", { value: o.value, textContent: o.textContent })));
const LONG_RECORDING_S = 600;

function showBenchRec() {
  const r = benchRec, note = $("#bench-own-note");
  $("#bench-own-sum").textContent = r ? `· ${r.file}` : "";
  $("#bench-own-pick").textContent = r ? "Choose another…" : "Choose recording…";
  $("#bench-own-file").textContent = !r ? "" : r.found ? `${r.file} · ${fmtElapsed(r.duration)}` : r.file;
  $("#bench-own-file").title = r ? r.path : "";
  $("#bench-own-remove").style.display = r ? "" : "none";
  $("#bench-own-track-field").style.display = r && r.tracks > 1 ? "" : "none";
  if (r && r.tracks > 1) {
    benchTrack.replaceChildren(...Array.from({ length: r.tracks }, (_, i) => el("option", { value: i, textContent: `Track ${i + 1}` })));
    benchTrack.value = r.track;
  }
  if (r) benchLang.value = r.language || "";
  if (r && document.activeElement !== benchText) benchText.value = r.text;
  const gone = r && !r.found, long = r && r.found && r.duration > LONG_RECORDING_S;
  note.className = gone ? "err bench-note" : "muted bench-note";
  note.textContent = gone ? failText(`find ${r.file}`, `it is no longer at ${r.path}. Choose it again, or remove it. The built-in test runs either way`)
    : long ? `This recording is ${Math.round(r.duration / 60)} minutes long, so the Benchmark will take a while: every model that suits its language transcribes all of it.` : "";
  note.style.display = gone || long ? "" : "none";
}

// Saves the recording with `changes` ({path, track, language, text}); the error line goes after `at`.
let benchSaving = Promise.resolve();
function saveBenchRec(changes, at = $("#bench-own-pick")) {
  const body = { path: benchRec?.path, track: benchRec?.track ?? 0, language: benchLang.value || null,
                 text: benchText.value, ...changes };
  benchSaving = benchSaving.then(async () => {
    let msg = "";
    try {
      const r = await fetchTO("/api/benchmark/recording", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body) });
      if (r.ok) { benchRec = (await r.json()).recording; showBenchRec(); }
      else msg = failText("save the recording", await errorText(r));
    } catch (e) { msg = failText("save the recording", noAnswer(e)); }
    showError(at, msg);
  });
  return benchSaving;
}

async function loadBenchRec() {
  try {
    const r = await fetchTO("/api/benchmark/recording");
    if (!r.ok) return;
    benchRec = (await r.json()).recording;
  } catch { return; }
  if (benchRec) $("#bench-own").open = true;
  showBenchRec();
}

$("#bench-own-pick").onclick = async () => {
  const btn = $("#bench-own-pick");
  showError(btn, "");
  let res;
  try { res = await fetch("/api/browse", { method: "POST" }); }
  catch { showError(btn, failText("open the file picker", "the server didn't answer")); return; }
  if (!res.ok) { showError(btn, failText("open the file picker", await errorText(res))); return; }
  const { items, refused } = withAudio(await res.json());
  showError(btn, refused);
  // The first one chosen. Another file than the one set starts with no text: the old text is about the old file.
  if (items.length) await saveBenchRec({ path: items[0].path, track: 0, ...(benchRec && benchRec.path !== items[0].path ? { text: "" } : {}) });
};
benchTrack.onchange = () => saveBenchRec({ track: +benchTrack.value }, $("#bench-own-remove"));
benchLang.onchange = () => { if (benchRec) saveBenchRec({}, $("#bench-own-remove")); };
let benchTyping = null;
benchText.oninput = () => {
  clearTimeout(benchTyping);
  if (benchRec) benchTyping = setTimeout(() => saveBenchRec({}, benchText), 600);
};
// What is typed before the run starts is saved first, so the run compares with it.
async function benchTextSaved() {
  if (benchRec && benchText.value !== benchRec.text) { clearTimeout(benchTyping); await saveBenchRec({}, benchText); }
  await benchSaving;
}
$("#bench-own-remove").onclick = async () => {
  const btn = $("#bench-own-remove");
  if (!(await confirmBox(`Forget ${benchRec.file} and its text? Runs then use the built-in test only.`, "Remove", true))) return;
  let msg = "";
  try {
    const r = await fetchTO("/api/benchmark/recording", { method: "DELETE" });
    if (r.ok) { benchRec = null; benchText.value = ""; benchLang.value = ""; showBenchRec(); }
    else msg = failText("remove the recording", await errorText(r));
  } catch (e) { msg = failText("remove the recording", noAnswer(e)); }
  showError(btn, msg);
};

$("#bench-run").onclick = async () => {
  const status = $("#bench-status"), run = $("#bench-run");
  // Off from the click: the first run after a server start waits about 10 s for the speech library
  // to load before the server answers, and a second click meanwhile started a second Benchmark.
  run.disabled = true;
  status.classList.remove("err", "done");
  status.textContent = "Starting…";   // until followBench or a failure says more
  $("#bench-progress").classList.remove("show");
  await benchTextSaved();
  let r;
  try { r = await fetch("/api/benchmark", { method: "POST" }); }
  catch { run.disabled = false; benchFail(failText("start the Benchmark", "the server didn't answer")); return; }
  if (!r.ok) { run.disabled = false; benchFail(failText("start the Benchmark", await errorText(r))); return; }
  clearBenchRun();                    // an earlier run's table, or one opened from the History (it stays there)
  followBench((await r.json()).job_id);
};
// A failed or refused run's sentence shows in the error red; anything else in the usual grey.
function benchFail(msg) { $("#bench-status").textContent = msg; $("#bench-status").classList.add("err"); }

// A running Benchmark: its bar, status line, Pause and Cancel, then its results. Also a run already
// going when the page loads (started before a reload, or from the CLI or MCP).
async function followBench(job_id) {
  const run = $("#bench-run"), cancel = $("#bench-cancel"), pause = $("#bench-pause"), status = $("#bench-status");
  const line = $("#bench-progress"), fail = benchFail;
  // The bar and percent under the buttons, as on Transcribe & Merge; the clock is in the status line.
  // stepEnd: where the run's step ends while it runs, so the bar glides (see glideBar); null holds it.
  // end: the run was canceled or failed, so the bar shows the server's figure.
  const setBar = (frac, stepEnd = null, end = false) => glideBar("bench", frac, stepEnd, end ? "end" : stepEnd == null ? "hold" : "run", (f, done) => {
    drawBar($("#bench-bar"), $("#bench-pct"), f, done);
    $("#models-bench-state").textContent = `· ${glidePct(f, done)}%`;   // seen on the tab from the other sub-tabs too
  });
  run.disabled = true; cancel.style.display = ""; cancel.disabled = false;
  setBar(0); line.classList.add("show");
  showError(cancel, "");
  // Pause and Resume, as on the Batch page. The pause lands when the model being timed is done:
  // until then "Pausing…", not clickable. A pause or resume from elsewhere shows at the next poll.
  // `asked` counts Pause and Resume clicks, so a poll sent before one doesn't undo its label.
  let canceling = false, asking = false, asked = 0;
  const syncPause = (p) => {
    if (asking) return;
    pause.textContent = !p.paused ? "Pause" : p.gpu_freed ? "Resume" : "Pausing…";
    pause.disabled = canceling || (p.paused && !p.gpu_freed);
  };
  pause.style.display = ""; pause.disabled = false; pause.textContent = "Pause";
  showError(pause, "");
  pause.onclick = async () => {
    const resume = pause.textContent === "Resume", was = pause.textContent;
    asking = true; asked++;
    pause.disabled = true; pause.textContent = resume ? "Resuming…" : "Pausing…";
    const what = resume ? "resume the Benchmark" : "pause the Benchmark";
    if (!await sendControl(`/api/${resume ? "resume" : "pause"}/${job_id}`, what, (msg) => showError(pause, msg))) {
      pause.disabled = canceling; pause.textContent = was;
    }
    asking = false; asked++;
  };
  cancel.onclick = async () => {
    cancel.disabled = canceling = pause.disabled = true;
    if (!await sendControl(`/api/cancel/${job_id}`, "cancel the Benchmark", (msg) => showError(cancel, msg))) {
      cancel.disabled = canceling = false;
      pause.disabled = pause.textContent === "Pausing…";
    }
  };
  let fails = 0;
  // Asks until the server answers. null: refused for good (e.g. "unknown job" after a server restart).
  const ask = async (url) => {
    for (;;) {
      try {
        const r = await fetchTO(url);
        if (r.status >= 400 && r.status < 500) {
          fail("The server no longer knows this Benchmark, probably because it restarted. Press Benchmark downloaded models to run it again.");
          return null;
        }
        if (!r.ok) throw new Error(await errorText(r));
        const data = await r.json();
        fails = 0;
        status.classList.remove("err");                // a "server isn't running" line before this
        return data;
      } catch (e) {
        // No answer: the server is busy (the first run loads models) or not running. Keep asking, never freeze.
        status.textContent = waitingText(e, ++fails);
        status.classList.toggle("err", serverGone(e));
        await new Promise((res) => setTimeout(res, 1200));
      }
    }
  };
  try {
    let p, first = true;
    do {
      if (!first) await new Promise((res) => setTimeout(res, 700));   // the first at once: a run found paused shows Resume
      first = false;
      const at = asked;
      p = await ask(`/api/progress/${job_id}`);
      if (!p) return;
      setBar(p.progress, p.status === "running" && !(p.paused && p.gpu_freed) && !p.question ? p.step_end : null);
      if (at === asked) syncPause(p);
      const now = p.paused && !p.gpu_freed ? "Pausing… (finishing the current model)" : capFirst(p.message || p.status);
      status.textContent = now + (p.elapsed ? " · " + fmtElapsed(p.elapsed) : "");
    } while (p.status === "queued" || p.status === "running");
    if (p.status !== "done") setBar(p.progress, null, true);
    cancel.style.display = pause.style.display = "none";
    // A canceled or failed run still shows the models it timed before it stopped.
    const out = await ask(`/api/benchmark/${job_id}`);
    if (!out) return;
    const stopped = p.status === "error" ? failText("finish the Benchmark", p.error)
      : p.status === "canceled" ? capFirst(p.message || "canceled") : "";
    if (stopped && !out.results.length) { p.status === "error" ? fail(stopped) : (status.textContent = stopped); return; }
    const timed = new Set(out.results.map((x) => x.model)).size;
    // Done: one line, as on the other tabs ("Done in 1m 35s · 17 models timed"), and the bar goes.
    if (!stopped) line.classList.remove("show");
    status.textContent = stopped ? stopped + (p.status === "error" ? " The models timed before that:" : " · the models timed before that:")
      : `Done in ${fmtElapsed(p.elapsed)} · ${timed} model${timed === 1 ? "" : "s"} timed`;
    status.classList.toggle("done", !stopped);
    if (p.status === "error") status.classList.add("err");
    showBenchRun(out, false);
  } finally {
    run.disabled = false; cancel.style.display = pause.style.display = "none";
    glideStop("bench");                                // e.g. the server lost the run: the bar stops, the tab's figure stays cleared
    $("#models-bench-state").textContent = "";
    loadBenchRec();                                    // a recording that vanished meanwhile says so
    refreshBenchHistory();
  }
}
// A Benchmark already running when the page loads is followed here like one started on it.
(async () => {
  try {
    const r = await fetchTO("/api/gpu");
    const going = r.ok && (await r.json()).busy_with.find((x) => x.kind === "benchmark");
    if (going && !$("#bench-run").disabled) followBench(going.id);
  } catch { /* no server yet: nothing to follow */ }
})();

// The results table, sorted by a heading: a click sorts each test's rows by that column, a second
// click reverses it. By default the fewest word errors first and, among equal ones, the fastest.
// The chosen sort is remembered with the page's settings, only when it isn't the default.
// A model beside Whisper is "speech:<key>"; until the Models list has loaded, its key stands in for its name.
const benchName = (x) => modelNames[x.model] || (x.model.startsWith("speech:") ? x.model.slice(7) : `Whisper ${x.model}`);
const pctWer = (wer) => `${(wer * 100).toFixed(1)}%`;
const WER_HELP = "Word error rate: the words a model got wrong, left out or added, as a share of the words said. Lower is better.";
const GPU_HELP = "Graphics memory the model used: the most the graphics memory of the app's process that runs the model rose while the model loaded and ran its tests. "
  + "Other programs never count. Runs kept before the 5 Dec 2026 update used a different measure that could read higher, so they don't compare directly.";
// Runs kept before 2026-12-05 have no figure (null): a dash, sorted as the largest.
const fmtGpu = (mb) => (mb == null ? "–" : fmtSize(mb));
// A model on the processor (Phonon) uses no graphics memory: the cell says so, and sorts as the least.
const onCpu = (x) => x.device === "processor";
const CPU_HELP = "This model runs on the processor and uses no graphics memory.";
const gpuCell = (x) => (onCpu(x) ? { textContent: "processor", title: CPU_HELP }
  : { textContent: fmtGpu(x.gpu_mb), title: x.gpu_mb == null ? "Not measured for this run." : GPU_HELP });
const BENCH_COLS = [   // heading, sort value, first click's direction (1: lowest first)
  ["Model", (x) => benchName(x).toLowerCase(), 1], ["Load", (x) => x.load_s, 1],
  ["GPU memory", (x) => (onCpu(x) ? 0 : x.gpu_mb ?? Infinity), 1], ["Transcribe", (x) => x.transcribe_s, 1],
  ["Speed", (x) => x.speed_x, -1], ["Word errors", (x) => x.wer, 1]];
const BENCH_SORT = { col: "Word errors", dir: 1 };
let benchSort = BENCH_COLS.some(([h]) => h === SAVED.benchSort?.col) && [1, -1].includes(SAVED.benchSort?.dir)
  ? SAVED.benchSort : BENCH_SORT;
const bestFirst = (a, b) => a.wer - b.wer || b.speed_x - a.speed_x;
const fmtDate = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

// A run's table: one just finished, or one opened from the History (`old`), with a line saying which.
let benchShown = null;
function showBenchRun(data, old) {
  benchShown = data;
  const shown = $("#bench-shown");
  const how = { done: `done in ${fmtElapsed(data.elapsed_s)}`, canceled: "canceled", error: "failed" }[data.status] || data.status;
  const lines = [...(old ? [`Run of ${fmtDate(data.date)} · ${how}`] : []), ...data.notes];
  shown.replaceChildren(...lines.map((t) => el("div", { textContent: t })));
  shown.style.display = lines.length ? "" : "none";
  renderBench(data);
}

function clearBenchRun() {
  benchShown = null;
  $("#bench-results").style.display = $("#bench-shown").style.display = "none";
}

function renderBench(data) {
  const t = $("#bench-results");
  t.style.display = "";
  t.innerHTML = "";
  const [, value] = BENCH_COLS.find(([h]) => h === benchSort.col);
  const order = (a, b) => { const va = value(a), vb = value(b);
    return (va < vb ? -1 : va > vb ? 1 : 0) * benchSort.dir || bestFirst(a, b); };
  const heading = ([h, , first]) => {
    const on = benchSort.col === h;
    const b = el("button", { className: "sort" + (on ? " on" : ""), textContent: h + (on ? (benchSort.dir < 0 ? " ↓" : " ↑") : ""),
      title: (h === "Word errors" ? WER_HELP + " " : h === "GPU memory" ? GPU_HELP + " " : "") + `Click to sort by ${h === "GPU memory" ? h : h.toLowerCase()}` + (on ? ", again to reverse." : ".") });
    b.onclick = () => {
      const i = [...t.querySelectorAll("button.sort")].indexOf(b);
      benchSort = on ? { col: h, dir: -benchSort.dir } : { col: h, dir: first };
      if (benchSort.col === BENCH_SORT.col && benchSort.dir === BENCH_SORT.dir) delete SAVED.benchSort;
      else SAVED.benchSort = benchSort;
      saveSettings();
      renderBench(data);
      t.querySelectorAll("button.sort")[i]?.focus();   // keep the keyboard on the heading after the table is redrawn
    };
    return el("td", { className: "meta" }, b);
  };
  // One group per test: the built-in English test, European Portuguese when a CAMÕES model is
  // downloaded, and the person's own recording.
  for (const about of data.tests.filter((a) => data.results.some((r) => r.test === a.test))) {
    const own = about.source === "own";
    const lang = !own ? "" : about.language_name + (about.detected != null ? ` (detected, ${Math.round(about.detected * 100)}% sure)`
      : about.assumed ? " (taken as English: no downloaded model can detect a language)" : "");
    const left = about.left_out?.length || 0;
    const said = own ? el("details", { className: "meta" }, el("summary", { textContent: "What is said" }),
      el("div", { className: "bench-said", textContent: about.said }))
      : el("div", { className: "meta", textContent: `Said: "${about.said}"` });
    t.append(el("tr", {}, el("td", { colSpan: 7 }, el("strong", { textContent: about.test, title: about.path || "" }),
      ...(own ? [el("div", { className: "meta", textContent: `Your recording${about.track > 1 ? ` · track ${about.track}` : ""} · ${lang}`
        + (left ? ` · ${left} model${left === 1 ? "" : "s"} left out (not for this language)` : "") })] : []), said)));
    t.append(el("tr", {}, ...BENCH_COLS.map(heading), el("td", { className: "meta", textContent: "What it heard" })));
    for (const x of data.results.filter((r) => r.test === about.test).sort(order)) {
      t.append(el("tr", {},
        el("td", { className: "bench-model", textContent: benchName(x) }),
        el("td", { className: "size", textContent: `${x.load_s}s` }),
        el("td", { className: "size", ...gpuCell(x) }),
        el("td", { className: "size", textContent: `${x.transcribe_s}s` }),
        el("td", { className: "size", textContent: `${x.speed_x}× realtime`, title: `${x.audio_s}s of audio` }),
        el("td", { className: "size", textContent: pctWer(x.wer), title: WER_HELP }),
        el("td", { className: "meta" }, el("div", { className: "bench-heard", textContent: x.heard }))));
    }
  }
}

// The History: every run that timed a model, newest first. Show opens its table; Remove asks first.
async function refreshBenchHistory() {
  let data;
  try {
    const r = await fetchTO("/api/benchmarks");
    if (!r.ok) return;
    data = await r.json();
  } catch { return; }
  const list = $("#bench-history-list"), note = $("#bench-history-note");
  const n = data.runs.length;
  $("#bench-history-count").textContent = n ? `· ${n} run${n === 1 ? "" : "s"}` : "· none yet";
  const bad = data.unreadable.length;
  note.textContent = bad ? `${bad} kept run${bad === 1 ? " can't" : "s can't"} be read (damaged, or from a newer version of the app), so ${bad === 1 ? "it isn't" : "they aren't"} listed.` : "";
  note.style.display = bad ? "" : "none";
  list.replaceChildren(...data.runs.map((run) => {
    const show = el("button", { className: "ghost", textContent: "Show" });
    const remove = el("button", { className: "ghost danger", textContent: "Remove" });
    const act = el("td", { className: "act" }, show, remove);
    show.onclick = async () => {
      let msg = "";
      try {
        const r = await fetchTO(`/api/benchmark/${run.id}`);
        if (r.ok) showBenchRun(await r.json(), true); else msg = failText("open the run", await errorText(r));
      } catch (e) { msg = failText("open the run", noAnswer(e)); }
      showError(remove, msg);
    };
    remove.onclick = async () => {
      if (!(await confirmBox(`Remove the run of ${fmtDate(run.date)} from the history?`, "Remove", true))) return;
      let msg = "";
      try {
        const r = await fetchTO(`/api/benchmark/${run.id}`, { method: "DELETE" });
        if (!r.ok) msg = failText("remove the run", await errorText(r));
      } catch (e) { msg = failText("remove the run", noAnswer(e)); }
      if (msg) { showError(remove, msg); return; }
      if (benchShown?.id === run.id) clearBenchRun();
      refreshBenchHistory();
    };
    const ended = { canceled: " (canceled)", error: " (failed)" }[run.status] || "";
    // Several models at the fewest word errors: the first is only the fastest of them.
    const best = !run.best ? "" : run.tied > 1 ? `${run.tied} models at ${pctWer(run.best.wer)} · fastest: ${benchName(run.best)}`
      : `best: ${benchName(run.best)} · ${pctWer(run.best.wer)}`;
    return el("tr", {},
      el("td", { className: "size", textContent: fmtDate(run.date) }),
      el("td", { textContent: run.tests.join(", ") + ended, title: run.recording ? run.recording.path : "" }),
      el("td", { className: "size", textContent: `${run.models} model${run.models === 1 ? "" : "s"}` }),
      el("td", { className: "meta", textContent: best, title: run.best ? `on ${run.best.test}` : "" }),
      act);
  }));
}
loadBenchRec();
refreshBenchHistory();

// =======================================================================================
// Server log (#41): the newest entries for the filters, then the ones written since, every two
// seconds while the tab is open (Pause stops that). Long logs stay fast: at most LOG_SHOWN entries
// are on the page; "Show older entries" pages back (and pauses), Download all saves every file.
// No transcript text is ever in the log, so nothing here needs hiding.
// =======================================================================================
const LOG_PAGE = 500;                 // entries asked for at a time
const LOG_SHOWN = 3000;               // the most on the page while following new entries
const LOG_KEPT = 5000;                // the most on the page after paging back
// scannedTo: the newest entry the server has looked at for these filters; polls go on from there
const logView = { entries: [], more: false, paused: false, timer: null, seq: 0, scannedTo: null };
const logOpen = () => $("#tab-log").classList.contains("active");

// An entry as text, as the server writes it for Download all and the CLI prints it.
function logText(e) {
  const job = e.job ? ` job ${e.job}` : "";
  let t = `${(e.time || "").replace("T", " ").slice(0, 23)}  ${(e.level || "").toUpperCase().padEnd(7)} [${e.source}]${job}  ${e.message}`;
  if (e.details) t += "  " + JSON.stringify(e.details);
  if (e.traceback) t += "\n" + e.traceback.split("\n").map((ln) => "    " + ln).join("\n");
  return t;
}

function logRow(e) {
  const t = e.time || "";
  const msg = el("span", { className: "log-msg" });
  if (e.job) {
    const b = el("button", { className: "log-job", textContent: e.job.slice(0, 8), title: `Show only run ${e.job}` });
    b.onclick = () => logShowRun(e.job);
    msg.append(b);
  }
  msg.append(e.message);
  if (e.details) msg.append(el("span", { className: "log-details", textContent: JSON.stringify(e.details) }));
  const row = el("div", { className: `log-entry ${e.level}` },
    el("span", { className: "log-time", textContent: t.slice(5, 23).replace("T", " "), title: t }),
    el("span", { className: "log-level", textContent: (e.level || "").toUpperCase() }),
    el("span", { className: "log-source", textContent: e.source }),
    msg);
  if (e.traceback) row.append(el("details", { className: "log-tb" },
    el("summary", { textContent: "Traceback" }), el("pre", { textContent: e.traceback })));
  return row;
}

function logParams(extra = {}) {
  const p = new URLSearchParams();
  if ($("#log-level").value !== "debug") p.set("level", $("#log-level").value);
  const q = $("#log-search").value.trim();
  if (q) p.set("search", q);
  if ($("#log-run").value) p.set("job", $("#log-run").value);
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  return p;
}

async function logFetch(extra) {
  const r = await fetch(`/api/log?${logParams(extra)}`);
  if (!r.ok) throw new Error(await errorText(r));
  return r.json();
}

function logStatus() {
  const n = logView.entries.length;
  $("#log-status").textContent = !n ? "" :
    `${n.toLocaleString()} entr${n === 1 ? "y" : "ies"} shown, newest last · ` +
    (logView.paused ? "paused: new entries are added when you resume" : "new entries appear as they come");
  $("#log-older").hidden = !logView.more || n >= LOG_KEPT;
  $("#log-pause").textContent = logView.paused ? "Resume" : "Pause";
  $("#log-pause").setAttribute("aria-pressed", String(logView.paused));
}

function logRender() {
  const list = $("#log-list");
  const frag = document.createDocumentFragment();
  for (const e of logView.entries) frag.append(logRow(e));
  if (!logView.entries.length) frag.append(el("div", { className: "log-empty", textContent: "No entries match." }));
  list.replaceChildren(frag);
  list.scrollTop = list.scrollHeight;
  logStatus();
}

function logAppend(items) {
  const list = $("#log-list");
  const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 24;
  if (!logView.entries.length) list.replaceChildren();
  const frag = document.createDocumentFragment();
  for (const e of items) frag.append(logRow(e));
  list.append(frag);
  logView.entries.push(...items);
  const over = logView.entries.length - LOG_SHOWN;
  if (over > 0) {                                     // the oldest go: the page stays light
    const before = list.scrollHeight;
    logView.entries.splice(0, over);
    for (let i = 0; i < over; i++) list.firstElementChild.remove();
    if (!atEnd) list.scrollTop -= before - list.scrollHeight;   // what is being read stays put
    logView.more = true;
  }
  if (atEnd) list.scrollTop = list.scrollHeight;
  logStatus();
}

function logSchedule() {
  clearTimeout(logView.timer);
  logView.timer = logOpen() && !logView.paused ? setTimeout(logPoll, 2000) : null;
}

// The newest entries for the filters, from scratch (the tab opened, a filter changed, Resume after a long pause).
async function logLoad() {
  const seq = ++logView.seq;
  clearTimeout(logView.timer);
  let r;
  try {
    r = await logFetch({ limit: LOG_PAGE });
  } catch (err) {
    if (seq === logView.seq) { $("#log-err").textContent = failText("read the log", err.message); logSchedule(); }
    return;
  }
  if (seq !== logView.seq) return;                  // a filter changed meanwhile
  $("#log-err").textContent = "";
  $("#log-folder").textContent = r.folder;
  logView.entries = r.entries;
  logView.more = r.more;
  logView.scannedTo = r.scanned_to;
  logRender();
  logSchedule();
}

async function logPoll() {
  if (!logOpen() || logView.paused) return;
  if (document.hidden) return logSchedule();
  // from what the server looked at last, not the last entry shown: with "Errors only" that may be
  // hours back, and every poll would read all that came since
  const last = () => logView.scannedTo || logView.entries[logView.entries.length - 1]?.id;
  const from = last();
  if (!from) return logLoad();
  const seq = logView.seq;
  try {
    const r = await logFetch({ after: from, limit: LOG_PAGE });
    // Paused meanwhile, or (Pause and Resume during a slow answer) another poll or load already went on from
    // here: these entries come, or came, with that one.
    if (seq !== logView.seq || logView.paused || last() !== from) return;
    if (r.more) return logLoad();                   // more came than one page: start from the newest
    logView.scannedTo = r.scanned_to || from;
    if (r.entries.length) logAppend(r.entries);
    $("#log-err").textContent = "";
  } catch (err) {
    if (seq === logView.seq) $("#log-err").textContent = failText("read the new entries", err.message);
  }
  if (seq === logView.seq) logSchedule();
}

async function refreshLogRuns() {
  const sel = $("#log-run"), keep = sel.value;
  let runs = [];
  try {
    const r = await fetch("/api/log/runs");
    if (r.ok) runs = await r.json();
  } catch (_) { /* the list stays as it was; the log itself says why */ return; }
  sel.replaceChildren(el("option", { value: "", textContent: "All runs" }), ...runs.map((x) => {
    const what = x.message.replace(/ started$/, "");
    return el("option", { value: x.job, title: `${x.job}\n${what}`,
      textContent: `${x.time.slice(5, 16).replace("T", " ")} · ${what.length > 60 ? what.slice(0, 59) + "…" : what}` });
  }));
  logPickRun(keep);
}

// Choose run `job` in the Run list, adding it when the list doesn't have it (a run older than its 100).
function logPickRun(job) {
  const sel = $("#log-run");
  if (job && ![...sel.options].some((o) => o.value === job)) {
    sel.append(el("option", { value: job, textContent: `run ${job.slice(0, 8)}`, title: job }));
  }
  sel.value = job || "";
}

// Show only run `job`'s entries (an id in the log, or "Log of this run" in a run's own view).
function logShowRun(job) {
  logPickRun(job);
  if (logOpen()) logLoad();
  else $('.tab-btn[data-tab="log"]').click();
}

document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.tab === "log") { refreshLogRuns(); logLoad(); }
  else { clearTimeout(logView.timer); logView.timer = null; }
}));
$("#log-level").onchange = $("#log-run").onchange = () => logLoad();
let logSearchWait = null;
$("#log-search").oninput = () => { clearTimeout(logSearchWait); logSearchWait = setTimeout(logLoad, 300); };
$("#log-pause").onclick = () => {
  logView.paused = !logView.paused;
  logStatus();
  if (!logView.paused) logPoll();
};
$("#log-older").onclick = async () => {
  const first = logView.entries[0];
  if (!first) return;
  const seq = logView.seq, btn = $("#log-older");
  btn.disabled = true;
  try {
    const r = await logFetch({ before: first.id, limit: Math.min(LOG_PAGE, LOG_KEPT - logView.entries.length) });
    if (seq !== logView.seq) return;
    logView.paused = true;                          // reading back: the page holds still until Resume
    const list = $("#log-list"), before = list.scrollHeight;
    const frag = document.createDocumentFragment();
    for (const e of r.entries) frag.append(logRow(e));
    list.prepend(frag);
    list.scrollTop += list.scrollHeight - before;
    logView.entries.unshift(...r.entries);
    logView.more = r.more;
    $("#log-err").textContent = "";
    logStatus();
  } catch (err) {
    $("#log-err").textContent = failText("read older entries", err.message);
  } finally {
    btn.disabled = false;
  }
};
$("#log-copy").onclick = async () => {
  const btn = $("#log-copy");
  try {
    await navigator.clipboard.writeText(logView.entries.map(logText).join("\n") + "\n");
    $("#log-err").textContent = "";
    btn.textContent = "Copied";
    setTimeout(() => { btn.textContent = "Copy"; }, 1500);
  } catch (err) {
    $("#log-err").textContent = failText("copy the entries", err.message);
  }
};
function logSave(href, name) {
  const a = el("a", { href, download: name });
  document.body.append(a);
  a.click();
  a.remove();
}
const logStamp = () => new Date().toISOString().slice(0, 16).replace("T", "_").replace(":", "-");
$("#log-download").onclick = () => {
  const url = URL.createObjectURL(new Blob([logView.entries.map(logText).join("\n") + "\n"], { type: "text/plain" }));
  logSave(url, `whispermerger-log-shown-${logStamp()}.txt`);
  setTimeout(() => URL.revokeObjectURL(url), 10000);
};
$("#log-download-all").onclick = () => logSave("/api/log/download", `whispermerger-log-${logStamp()}.txt`);
if (logOpen()) { refreshLogRuns(); logLoad(); }   // a reload with the Log tab open
