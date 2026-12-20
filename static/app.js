"use strict";
// Kuberis v2 page. Talks only to /api/v2.
// Every string from the server reaches the page through textContent (via el()),
// never through innerHTML. tests/test_static.py checks this.

const $ = (id) => document.getElementById(id);
const stages = { upload: $("stage-upload"), confirm: $("stage-confirm"), ask: $("stage-dashboard") };
const uploadStatus = $("upload-status");
const chatLog = $("chat-log");
const questionInput = $("question-input");
const askSubmit = $("ask-submit");
const sampleRows = $("sample-rows");

const SESSION_KEY = "kuberis.session";
const SAMPLE_ROWS_KEY = "kuberis.sampleRows";
const GRADE_CLASS = { "Exact": "grade-exact", "With assumptions": "grade-assumptions", "Partial": "grade-partial", "Refused": "grade-refused" };

let session = null;      // {id, name, kind: "file" | "sample", confirmedLayer}
let draftLayer = null;   // the layer shown on the confirm screen
let columnTypes = {};    // column name -> type
let charts = [];

// ---------- small helpers ----------
function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "text") node.textContent = String(v);
    else if (k === "on") for (const [ev, fn] of Object.entries(v)) node.addEventListener(ev, fn);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function fmt(v) {
  if (typeof v === "number") return v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return v === null || v === undefined ? "—" : String(v);
}

function show(name) {
  for (const [k, node] of Object.entries(stages)) node.hidden = k !== name;
  window.scrollTo(0, 0);
}

function showStatus(msg, isError) {
  uploadStatus.hidden = !msg;
  uploadStatus.textContent = msg || "";
  uploadStatus.classList.toggle("error", !!isError);
}

class ApiError extends Error {
  constructor(status, message, code) { super(message); this.status = status; this.code = code; }
}

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body instanceof FormData) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (_) { /* plain-text error */ }
  if (!res.ok) {
    let msg = (data && data.detail) || text.trim().slice(0, 200) || `Request failed (HTTP ${res.status})`;
    if (typeof msg !== "string") msg = JSON.stringify(msg);
    throw new ApiError(res.status, msg, data && data.code);
  }
  return data;
}

const isExpired = (err) => err instanceof ApiError && err.status === 409 && err.code === "session_expired";

// ---------- browser copy of the file (IndexedDB) ----------
let memoryFile = null; // used when IndexedDB isn't available
function idb() {
  return new Promise((resolve, reject) => {
    if (!window.indexedDB) return reject(new Error("no IndexedDB"));
    const req = indexedDB.open("kuberis", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("files");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}
// Stored as raw bytes, not as a Blob: every IndexedDB keeps an ArrayBuffer intact.
function readBytes(file) {
  if (file.arrayBuffer) return file.arrayBuffer();
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(r.error);
    r.readAsArrayBuffer(file);
  });
}
async function keepFile(file) {
  memoryFile = file;
  try {
    const bytes = await readBytes(file);
    const db = await idb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction("files", "readwrite");
      tx.objectStore("files").put({ name: file.name, type: file.type, bytes }, "current");
      tx.oncomplete = resolve; tx.onerror = () => reject(tx.error);
    });
  } catch (_) { /* memory copy still works until the tab closes */ }
}
async function keptFile() {
  try {
    const db = await idb();
    const rec = await new Promise((resolve, reject) => {
      const req = db.transaction("files").objectStore("files").get("current");
      req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error);
    });
    if (rec && rec.bytes) return new File([rec.bytes], rec.name, { type: rec.type || "" });
  } catch (_) { /* fall back to memory */ }
  return memoryFile;
}

function saveSession() {
  if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  else localStorage.removeItem(SESSION_KEY);
}

// ---------- creating and restoring sessions ----------
async function createFromFile(file) {
  const fd = new FormData();
  fd.append("file", file, file.name);
  return api("POST", "/api/v2/sessions", fd);
}

async function startSession(data, kind) {
  session = { id: data.session_id, name: data.filename, kind, confirmedLayer: null };
  saveSession();
  columnTypes = Object.fromEntries(data.columns.map((c) => [c.name, c.type]));
  renderConfirm(data.metrics, data.load_report, data.row_count);
  show("confirm");
}

// The server lost the session (24 hours unused, or Render wiped its disk): send
// the browser's copy of the file again, put back the confirmed layer, carry on.
async function resend() {
  let data;
  if (session.kind === "sample") data = await api("POST", "/api/v2/sessions/sample");
  else {
    const file = await keptFile();
    if (!file) throw new Error("The server no longer has this file and this browser has no copy. Please upload it again.");
    data = await createFromFile(file);
  }
  session.id = data.session_id;
  columnTypes = Object.fromEntries(data.columns.map((c) => [c.name, c.type]));
  if (session.confirmedLayer) await api("PUT", `/api/v2/sessions/${session.id}/metrics`, session.confirmedLayer);
  saveSession();
  return data;
}

async function withResend(fn) {
  try { return await fn(); } catch (err) {
    if (!isExpired(err)) throw err;
    await resend();
    return fn();
  }
}

// ---------- confirm screen ----------
function renderConfirm(layer, report, rowCount) {
  draftLayer = layer;
  $("confirm-name").textContent = session.name || "Dataset";
  const notes = $("load-notes");
  notes.replaceChildren();
  if (report) {
    notes.append(el("div", { className: "quality-note", text: `${fmt(rowCount)} rows, ${report.columns.length} columns.` }));
    for (const c of report.columns) {
      const bits = [];
      if (c.conversion) bits.push(`read as ${c.conversion.replace(":", " ")}`);
      if (c.failed_cells) bits.push(`${c.failed_cells} cells couldn't be read and are left empty`);
      for (const n of c.notes || []) bits.push(n);
      if (bits.length) notes.append(el("div", { className: "quality-note", text: `${c.name}: ${bits.join("; ")}` }));
    }
  }

  const mList = $("measure-list");
  mList.replaceChildren();
  layer.measures.forEach((m, i) => {
    mList.append(el("div", { className: "layer-row" },
      el("label", { className: "layer-keep" },
        el("input", { type: "checkbox", checked: true, "data-measure": i }),
        el("span", { className: "layer-name", text: m.name.replaceAll("_", " ") })),
      el("span", { className: "layer-how", text: `${m.agg.replace("_", " ")} of ${m.column || "rows"} (${m.unit})` }),
      el("input", { type: "text", className: "layer-syn", "data-syn": i, value: (m.synonyms || []).join(", "),
                    placeholder: "other words, comma-separated", "aria-label": `Other words for ${m.name}` })));
  });

  const dList = $("dimension-list");
  dList.replaceChildren();
  layer.dimensions.forEach((d, i) => {
    dList.append(el("div", { className: "layer-row" },
      el("label", { className: "layer-keep" },
        el("input", { type: "checkbox", checked: true, "data-dim": i }),
        el("span", { className: "layer-name", text: d.column })),
      el("span", { className: "layer-how", text: d.kind })));
  });

  const sel = $("time-column");
  sel.replaceChildren(el("option", { value: "", text: "None" }));
  const dateCols = Object.entries(columnTypes).filter(([, t]) => t === "DATE" || t === "TIMESTAMP").map(([n]) => n);
  for (const n of dateCols) sel.append(el("option", { value: n, text: n, selected: n === layer.time_column }));
  $("grain-line").textContent = `Each row is ${layer.grain}.`;

  const aList = $("assumption-list");
  aList.replaceChildren();
  if (!layer.assumptions.length) aList.append(el("div", { className: "quality-note", text: "None." }));
  for (const a of layer.assumptions) aList.append(el("div", { className: "quality-note", text: a }));
  $("confirm-error").hidden = true;
}

function layerFromForm() {
  const keepM = [...document.querySelectorAll("[data-measure]")].filter((x) => x.checked).map((x) => +x.dataset.measure);
  const keepD = [...document.querySelectorAll("[data-dim]")].filter((x) => x.checked).map((x) => +x.dataset.dim);
  const syn = (i) => document.querySelector(`[data-syn="${i}"]`).value.split(",").map((s) => s.trim()).filter(Boolean);
  return {
    ...draftLayer,
    time_column: $("time-column").value || null,
    measures: keepM.map((i) => ({ ...draftLayer.measures[i], synonyms: syn(i) })),
    dimensions: keepD.map((i) => draftLayer.dimensions[i]),
  };
}

async function confirmLayer() {
  const btn = $("btn-confirm");
  btn.disabled = true;
  $("confirm-error").hidden = true;
  try {
    const layer = layerFromForm();
    const saved = await withResend(() => api("PUT", `/api/v2/sessions/${session.id}/metrics`, layer));
    session.confirmedLayer = saved;
    saveSession();
    enterAsk(saved);
  } catch (err) {
    $("confirm-error").textContent = err.message;
    $("confirm-error").hidden = false;
  } finally {
    btn.disabled = false;
  }
}

// ---------- ask screen ----------
function exampleQuestions(layer) {
  const m = (layer.measures.find((x) => x.agg === "sum") || layer.measures[0]).name.replaceAll("_", " ");
  const cat = layer.dimensions.find((d) => d.kind === "category");
  const out = [`What is the total ${m}?`];
  if (cat) out.push(`Which ${cat.column} has the highest ${m}?`);
  if (layer.time_column) out.push(`Show ${m} by month`);
  return out;
}

function enterAsk(layer) {
  $("dataset-name").textContent = session.name || "Dataset";
  $("stats-line").textContent = `${layer.measures.length} measures, ${layer.dimensions.length} groupings. Columns confirmed.`;
  const sug = $("suggestions");
  sug.replaceChildren(...exampleQuestions(layer).map((q) =>
    el("button", { type: "button", className: "suggestion-chip", text: q, on: { click: () => ask(q) } })));
  show("ask");
  questionInput.focus();
}

function resultTable(table) {
  const head = el("tr", {}, table.columns.map((c) => el("th", { text: c === "value" ? "value" : c })));
  const rows = table.rows.slice(0, 20).map((r) => el("tr", {}, r.map((v) => el("td", { text: fmt(v) }))));
  const wrap = el("div", { className: "table-wrap" }, el("table", { className: "result-table" }, el("thead", {}, head), el("tbody", {}, rows)));
  if (table.rows.length > 20) wrap.append(el("p", { className: "stats-line", text: `First 20 of ${table.rows.length} rows.` }));
  return wrap;
}

function drawChart(canvas, spec, table) {
  if (!window.Chart) return;
  const xi = table.columns.indexOf(spec.x), yi = table.columns.indexOf(spec.y);
  if (xi < 0 || yi < 0) return;
  const rows = table.rows.slice(0, 50);
  charts.push(new window.Chart(canvas, {
    type: spec.type === "line" ? "line" : "bar",
    data: { labels: rows.map((r) => fmt(r[xi])),
            datasets: [{ label: spec.label, data: rows.map((r) => r[yi]), backgroundColor: "#1F3D5C", borderColor: "#1F3D5C" }] },
    options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } },
               animation: false },
  }));
}

function renderAnswer(entry, a) {
  const badge = el("span", { className: `grade ${GRADE_CLASS[a.grade] || ""}`, text: a.grade });
  const parts = [el("p", { className: "chat-question" }, badge, " ", a.question)];
  parts.push(el("p", { className: "chat-answer", text: a.answer.answer }));
  if (a.answer.explanation) parts.push(el("p", { className: "chat-explanation", text: a.answer.explanation }));
  if (a.answer.recommendation) parts.push(el("p", { className: "chat-recommendation", text: a.answer.recommendation }));
  if (a.grade === "Partial" && a.nulls_skipped) parts.push(el("p", { className: "chat-note", text: `${fmt(a.nulls_skipped)} rows had an empty value and were left out.` }));
  if (a.assumptions && a.assumptions.length) parts.push(el("ul", { className: "assumptions" }, a.assumptions.map((x) => el("li", { text: x }))));
  if (a.grade === "Refused" && a.examples && a.examples.length) {
    parts.push(el("div", { className: "suggestions" }, a.examples.map((q) =>
      el("button", { type: "button", className: "suggestion-chip", text: q, on: { click: () => ask(q) } }))));
  }
  if (a.chart && a.table) {
    const canvas = el("canvas", { "aria-label": `Chart of ${a.chart.label}`, role: "img" });
    parts.push(el("div", { className: "chart-box" }, canvas));
    requestAnimationFrame(() => drawChart(canvas, a.chart, a.table));
  }
  const how = el("details", { className: "how" }, el("summary", { text: "How I got this" }),
    el("p", { text: a.plan_words }));
  if (a.sql) how.append(el("pre", { className: "sql", text: a.sql }));
  const facts = [];
  if (a.rows_used !== null && a.rows_used !== undefined) facts.push(`${fmt(a.rows_used)} rows used`);
  facts.push(a.planner === "model" ? "planned by the AI model" : "planned by rules (no AI key)");
  if (a.sample_rows_sent) facts.push("5 sample rows were sent to the AI");
  if (a.tokens && (a.tokens.in || a.tokens.out)) facts.push(`${fmt(a.tokens.in + a.tokens.out)} tokens`);
  facts.push(`${fmt(Math.round(a.latency_ms))} ms`);
  how.append(el("p", { className: "stats-line", text: facts.join(" · ") }));
  if (a.refused_reason) how.append(el("p", { className: "stats-line", text: `Why refused: ${a.refused_reason}` }));
  if (a.table && a.table.rows.length) how.append(resultTable(a.table));
  parts.push(how);
  entry.replaceChildren(...parts);
}

async function ask(question) {
  question = (question || "").trim();
  if (!question || !session) return;
  questionInput.value = "";
  askSubmit.disabled = true;
  const entry = el("div", { className: "chat-entry" },
    el("p", { className: "chat-question", text: question }),
    el("p", { className: "chat-loading", text: "Working through the numbers…" }));
  chatLog.prepend(entry);
  try {
    const a = await withResend(() => api("POST", `/api/v2/sessions/${session.id}/ask`,
      { question, send_sample_rows: sampleRows.checked }));
    renderAnswer(entry, a);
  } catch (err) {
    entry.replaceChildren(el("p", { className: "chat-question", text: question }),
      el("p", { className: "chat-error", text: err.message }));
  } finally {
    askSubmit.disabled = false;
  }
}

// ---------- start over and resume ----------
function reset() {
  session = null;
  saveSession();
  charts.forEach((c) => c.destroy());
  charts = [];
  chatLog.replaceChildren();
  showStatus("");
  show("upload");
}

async function resume() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem(SESSION_KEY) || "null"); } catch (_) { saved = null; }
  if (!saved || !saved.id) return;
  session = saved;
  try {
    let info;
    try { info = await api("GET", `/api/v2/sessions/${session.id}`); } catch (err) {
      if (!isExpired(err)) throw err;
      info = await resend();
    }
    columnTypes = Object.fromEntries(info.columns.map((c) => [c.name, c.type]));
    if (session.confirmedLayer) enterAsk(session.confirmedLayer);
    else {
      const layer = await api("GET", `/api/v2/sessions/${session.id}/metrics`);
      renderConfirm(layer, info.load_report, info.row_count);
      show("confirm");
    }
  } catch (_) {
    reset();
  }
}

// ---------- wiring ----------
async function handleUpload(file) {
  showStatus(`Reading ${file.name}…`);
  try {
    const data = await createFromFile(file);
    await keepFile(file);
    await startSession(data, "file");
    showStatus("");
  } catch (err) {
    showStatus(err.message, true);
  }
}

const dropzone = $("dropzone");
dropzone.addEventListener("dragover", (e) => { e.preventDefault(); dropzone.classList.add("dragover"); });
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files[0]) handleUpload(e.dataTransfer.files[0]);
});
$("file-input").addEventListener("change", (e) => { if (e.target.files[0]) handleUpload(e.target.files[0]); });
$("btn-sample").addEventListener("click", async () => {
  showStatus("Loading the sample…");
  try { await startSession(await api("POST", "/api/v2/sessions/sample"), "sample"); showStatus(""); }
  catch (err) { showStatus(err.message, true); }
});
$("btn-confirm").addEventListener("click", confirmLayer);
$("btn-reset").addEventListener("click", reset);
$("btn-reset-confirm").addEventListener("click", reset);
$("btn-edit-metrics").addEventListener("click", async () => {
  try {
    const layer = await withResend(() => api("GET", `/api/v2/sessions/${session.id}/metrics`));
    renderConfirm(layer, null, null);
    show("confirm");
  } catch (err) {
    chatLog.prepend(el("div", { className: "chat-entry" }, el("p", { className: "chat-error", text: err.message })));
  }
});
$("ask-form").addEventListener("submit", (e) => { e.preventDefault(); ask(questionInput.value); });
sampleRows.checked = localStorage.getItem(SAMPLE_ROWS_KEY) === "true";
sampleRows.addEventListener("change", () => localStorage.setItem(SAMPLE_ROWS_KEY, String(sampleRows.checked)));

resume();
