"use strict";

const ui = Object.fromEntries(
  ["notice", "demo-label", "run-count", "run-list", "refresh", "empty", "empty-title",
    "empty-copy", "detail", "recorded-at", "device", "pipeline", "delete", "match",
    "transcript", "match-note", "trace-error", "clips"].map((id) => [id, document.getElementById(id)]),
);

let runs = [];
let selectedId = null;
let canDelete = false;
let demoMode = false;
let busy = false;

const listDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const detailDate = new Intl.DateTimeFormat(undefined, { dateStyle: "long", timeStyle: "medium" });

function formatDate(value, formatter) {
  const date = value ? new Date(value) : null;
  return date && Number.isFinite(date.getTime()) ? formatter.format(date) : "Unknown time";
}

function element(tag, className, label) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (label) node.textContent = label;
  return node;
}

function setNotice(message = "", isError = false) {
  ui.notice.textContent = message;
  ui.notice.dataset.error = String(isError);
  ui.notice.hidden = !message;
}

function runDevice(run) {
  return run.device || (run.device_id ? "Unnamed satellite" : "No satellite recorded");
}

function renderList() {
  const fragment = document.createDocumentFragment();
  for (const run of runs) {
    const item = element("li");
    const button = element("button", "run-button");
    button.type = "button";
    button.dataset.runId = run.id;
    if (run.id === selectedId) button.setAttribute("aria-current", "true");

    const top = element("span", "run-top");
    top.append(element("strong", "run-device", runDevice(run)));
    top.append(element("span", "run-time", formatDate(run.recorded_at, listDate)));
    const preview = run.transcript || (run.error ? "Assist reported an error" : "No transcript");
    button.append(top, element("span", "run-preview", preview));
    button.addEventListener("click", () => {
      selectedId = run.id;
      ui["run-list"].querySelector("[aria-current]")?.removeAttribute("aria-current");
      button.setAttribute("aria-current", "true");
      renderDetail(run);
    });
    item.append(button);
    fragment.append(item);
  }
  ui["run-list"].replaceChildren(fragment);
  ui["run-count"].textContent = `${runs.length} ${runs.length === 1 ? "run" : "runs"} shown`;
}

function audioFor(clip) {
  const section = element("div", "clip");
  const clipTitle = clip.stage === "wake" ? "Wake-word input" : "Speech-to-text input";
  section.append(element("h4", "", clipTitle));
  if (clip.label) section.append(element("p", "muted", clip.label));
  const audio = element("audio");
  audio.controls = true;
  audio.preload = "none";
  audio.setAttribute("aria-label", clipTitle);
  const message = element("p", "trace-error", "This recording is no longer available.");
  message.hidden = true;
  audio.addEventListener("error", () => { message.hidden = false; });
  audio.addEventListener("play", () => {
    for (const other of ui.clips.querySelectorAll("audio")) {
      if (other !== audio) other.pause();
    }
  });
  audio.src = `api/audio/${encodeURIComponent(clip.id)}`;
  section.append(audio, message);
  return section;
}

function renderDetail(run) {
  ui.empty.hidden = Boolean(run);
  ui.detail.hidden = !run;
  if (!run) {
    ui.clips.replaceChildren();
    ui["empty-title"].textContent = "No recordings yet";
    ui["empty-copy"].textContent = "Enable Assist debug recording, then make a voice request and refresh.";
    return;
  }

  const inferred = run.match === "inferred";
  const matched = inferred || run.match === "verified";
  ui["recorded-at"].textContent = formatDate(run.recorded_at, detailDate);
  ui.device.textContent = runDevice(run);
  ui.pipeline.textContent = [run.pipeline, run.device_id && !run.device ? run.device_id : ""].filter(Boolean).join(" · ");
  ui.match.textContent = inferred ? "Likely trace match" : matched ? "Example trace" : "Audio only";
  ui.match.dataset.state = run.match;
  ui.transcript.textContent = run.transcript || (matched ? "Assist did not return a transcript." : "No matching Assist trace is available for this recording.");
  ui.transcript.dataset.present = String(Boolean(run.transcript));
  ui["match-note"].textContent = demoMode ? "Demo audio is a generated tone." : "This trace is from a nearby Assist run. Check the audio to confirm.";
  ui["match-note"].hidden = !inferred && !demoMode;
  ui["trace-error"].textContent = run.error || "";
  ui["trace-error"].hidden = !run.error;
  ui.delete.hidden = !canDelete;
  const clips = run.clips.map(audioFor);
  ui.clips.replaceChildren(...(clips.length ? clips : [element("p", "muted", "No audio recorded.")]));
}

function setBusy(value) {
  busy = value;
  ui.refresh.disabled = value;
  ui.delete.disabled = value;
}

async function refresh(successMessage = "") {
  setBusy(true);
  try {
    const response = await fetch("api/runs", { cache: "no-store" });
    if (!response.ok) throw new Error("Run list unavailable");
    const data = await response.json();
    runs = data.runs;
    demoMode = data.demo === true;
    canDelete = data.can_delete === true && !demoMode;
    ui["demo-label"].hidden = !demoMode;
    const selected = runs.find((run) => run.id === selectedId) || runs[0];
    selectedId = selected?.id ?? null;
    renderList();
    renderDetail(selected);
    const status = !data.metadata_available && runs.length
      ? "Assist trace metadata is unavailable. You can still play the recordings."
      : "";
    setNotice([successMessage, status].filter(Boolean).join(" "));
  } catch {
    if (!runs.length) {
      ui["run-count"].textContent = "Unavailable";
      ui["empty-title"].textContent = "Couldn’t load recordings";
      ui["empty-copy"].textContent = "Try refreshing. If the error continues, check the app logs.";
    }
    setNotice("Couldn’t refresh recordings.", true);
  } finally {
    setBusy(false);
  }
}

async function removeSelected() {
  if (busy || !canDelete || !selectedId || !window.confirm("Delete the audio for this recording?")) return;
  setBusy(true);
  try {
    const response = await fetch(`api/runs/${encodeURIComponent(selectedId)}`, {
      method: "DELETE",
      headers: { "X-Voice-Debugger": "1" },
    });
    if (!response.ok) throw new Error("Delete failed");
  } catch {
    setNotice("Couldn’t delete the recording.", true);
    setBusy(false);
    return;
  }
  await refresh("Recording deleted.");
}

ui.refresh.addEventListener("click", () => { void refresh(); });
ui.delete.addEventListener("click", () => { void removeSelected(); });
void refresh();
