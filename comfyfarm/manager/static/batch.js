// Batch Submit (README, Batch Submit): many jobs from one table, one workflow per table.
//
// A source fills the rows, each ShotGrid Version a row with its link as the input: a
// Playlist, Versions picked in ShotGrid (its right-click on a selection, Version links
// pasted or dropped), or a ShotGrid query (a show's Versions by sequence, shot, name,
// status, step…: the manager builds ShotGrid's filters from the values it offered); or
// Variations (decisions 0203, 0215): one input, the same for every row, and the rows written
// as a table, each one job with the values it shows (wedges), each job named after its
// variation ("hm151_1290 · seed 1 · prompt 2"). The columns are the workflow's own form
// fields, then (for a workflow that publishes) Publish and its Description, each with a fill
// cell under its header (sets the column for the ticked rows); any cell is editable per row
// (changed ones are outlined). "When each job is done", under the workflow, sets Publish for
// the ticked rows and the step, template and dry run for all of them; where the farm's own publish
// graph publishes, also which outputs are published and under which names, and one template to
// dispatch after every row's publish (publish.js's fields, decision 0322). The manager checks every
// row as the Submit form's "Will write" line does, its publish included (POST /api/v1/plan), a
// few at a time.
//
// Submit sends the ticked ready rows as ordinary jobs, one request each, in the table's
// order (so rows going into the same folder take the next versions in that order), asking
// first when there are more than 20; a refused row doesn't stop the others. A sent row shows its job live,
// and the log keeps what was sent.
//
// The table and the log live in this browser only (localStorage): they survive a reload,
// nobody else sees them.
//
// Loaded after the dashboard's own script, whose helpers it uses ($, esc, api, store,
// state, showTab, upsert, render, pubOptions, pubMark, tplLabel) and publish.js's (pgWire, pgRoad,
// pgValues, pgByGraph). Its entry points:
// batchInit() once the workflows are loaded, batchShown() when the tab opens,
// batchDeepLink() for /#batch?playlist=…&workflow=… or ?versions=<id>,<id>…, batchJobs()
// when jobs change. The Variations' arithmetic (bVaryable, bVarParse, bVarSpread, bVarLines,
// bVarLabels, bVarEvery, bVarSame, bVarCountUp, bVarName) touches no page, so a test runs it
// alone (tests/test_batch_variations.py).
"use strict";

const BATCH_KEY = "comfyfarm.batch";
const BATCH_CHECKS = 3;                    // rows checked at once
const BATCH_LOG = 200;                     // log lines kept
const BATCH_ASK_OVER = 20;                 // more jobs than this at once: asks first
const BATCH_VARY_MAX = 64;                 // Variations: rows made at once, at most
const BATCH_SRCS = ["playlist", "query", "variations"];
const batch = {
  workflow: "", link: "", playlist: null,  // the workflow's name; the source ("versions:<ids>" for picked
                                           // Versions, else the playlist's link) and {code, url, show, missing}
  rows: [],                                // {key, version, values, ticked, touched, firstCheck, plan, error, checking, gen, job}
                                           // and, made by Variations, {label, vals}: its variation, the values varied
  fill: {},                                // column -> the value it fills in
  pub: {},                                 // workflow -> its publish options ({why} when it can't publish)
  log: [],                                 // {t, shot, text, cls, job}, newest first
  loading: false, why: "", sg: null,       // sg: the manager's ShotGrid status
  queue: [], running: 0, timers: new Map(), checkedOnce: false,
  sending: null, footMsg: "",              // sending: {done, of, stop}
  fillSet: {},                             // the fill values set by hand (kept); the others follow the defaults
  src: "playlist",                         // the source shown: playlist | query | variations
  q: null,                                 // the query being made: {show, sequences, shots, name, filters, since, latest}
  qopts: null, shows: null, showsWhy: "",  // what the manager offers for q.show; the shows
  v: null,                                 // Variations: {input, vary: [the fields varied, in the order picked]}
  vcard: null,                             // the input's Version {link, loading, version, why}
  tabs: {},                                // each source's own table while another is shown (decision 0253):
                                           // src -> {link, playlist, rows, why}
};
const Q_EMPTY = () => ({ show: "", sequences: [], shots: [], name: "", filters: {}, since: "", latest: true });
const V_EMPTY = () => ({ input: "", vary: [] });
batch.q = Q_EMPTY();
batch.v = V_EMPTY();
const bAll = (s, el = document) => [...el.querySelectorAll(s)];

const bWf = () => state.workflows.find(w => w.name === batch.workflow);
const bInputs = wf => wf.params.filter(p => p.type === "sequence");
const bPrimary = wf => { const i = bInputs(wf); return i.find(p => p.primary) || i[0]; };
const bDefault = p => p.type === "bool" ? !!p.default : (p.default ?? "");
const bRow = key => batch.rows.find(r => r.key === key);
const bVer = n => n ? "v" + String(n).padStart(3, "0") : "";
const bTail = dir => (dir || "").split("/").filter(Boolean).pop() || dir || "";

// The publish settings, for a workflow that publishes: each row to its own Version's shot. Publish
// and its Description are the table's columns, a row's own (`table`); the step, the template and
// the dry run are set under the workflow, "When each job is done", for every row (decision 0215).
function bPubAll(wf) {
  const o = batch.pub[wf.name];
  if (!wf.publish || !o || o.why) return [];
  return [
    { name: "$publish", type: "bool", label: "Publish", default: false, table: true,
      help: "Publish it when it's done, through the pipeline on Tractor, to the row's own asset or shot, or the one picked under the workflow" },
    { name: "$step", type: "choice", label: "Step", choices: o.steps, default: o.step },
    { name: "$template", type: "choice", label: "Nuke template", choices: o.templates, default: o.template,
      labels: Object.fromEntries(o.templates.map(k => [k, (o.labels || {})[k] || tplLabel(k, wf.name)])) },
    { name: "$description", type: "text", label: "Description", default: "", placeholder: o.description, table: true },
    { name: "$dry", type: "bool", label: "Dry run", default: !!o.dry_run, locked: !!o.dry_run,
      help: o.dry_run ? "publish.dry_run is on in the manager's config" : "Daiquiri checks it, nothing goes to Tractor" },
  ];
}
const bPubCols = wf => bPubAll(wf).filter(c => c.table);
const bCols = wf => [...wf.params, ...bPubCols(wf)];           // the table's columns
const bAllCols = wf => [...wf.params, ...bPubAll(wf)];         // what the fill holds
// The row's publish request, or null. A variation's is described by its variation unless it has
// a description of its own (or the fill's). Where the farm's own graph publishes the row's show, no
// Nuke template is named, and what "When each job is done" asks of the outputs and the template to
// dispatch afterwards goes with it: the same for every such row.
function bPublish(row) {
  const v = row.values, f = batch.fill;
  if (!v.$publish) return null;
  const own = String(v.$description || "").trim(), graph = bByGraph(row);
  return { ...bDest(row), step: f.$step || null, template: graph ? null : f.$template || null,
           description: own || (row.vals && row.label) || null, dry_run: !!f.$dry, ...(graph ? bGraphAsk() : {}) };
}
// The show and the entity a row's publish goes to, as far as the page knows them: the one picked for
// all, else its Version's, else what the manager's check read from the input path.
function bRowDest(row) {
  const d = bDest(row), v = row.version || {}, pr = row.plan?.publish?.request || {}, plan = row.plan || {};
  return { show: d.show || v.show || pr.show || plan.show || batch.playlist?.show || "",
           shot: d.shot || pr.shot || plan.shot || plan.asset || "", kind: d.kind || pr.kind || null };
}
// Whether anything of the batch is to be published: ticked under the workflow, or on a row of its own.
const bAnyPublish = () => !!batch.fill.$publish || batch.rows.some(r => r.values.$publish);
// Whether the farm's own publish graph publishes a row: by its show (publish.js's pgByGraph).
const bByGraph = row => pgByGraph(batch.pub[batch.workflow], bRowDest(row).show);
// What the fields under the workflow ask of a graph's publish, {outputs?, daily?, dispatch_template?}, and why
// they can't be sent as they stand. Before the fields are drawn (a table kept in this browser,
// checked as the page loads), what they asked last.
function bGraphAsk() {
  if (!pgForms.bq_) {
    const f = batch.fill;
    return { ...(f.$outputs ? { outputs: f.$outputs } : {}), ...(f.$daily ? { daily: true } : {}),
             ...(f.$dispatch ? { dispatch_template: f.$dispatch } : {}) };
  }
  const more = pgValues("bq_");
  return more.why ? {} : more;
}
const bGraphWhy = () => (pgForms.bq_ && pgValues("bq_").why) || "";
// The entity the templates are asked for: the one every row goes to, else the first row the graph
// publishes that names one. And the levels offered: rows that go to different entities can all
// reach the project's and the facility's templates, so those; one entity, all of its own.
function bPgEntity() {
  const o = batch.pub[batch.workflow], dests = batch.rows.map(bRowDest);
  return dests.find(d => d.shot && pgByGraph(o, d.show)) || dests.find(d => pgByGraph(o, d.show)) || dests[0]
    || { show: batch.playlist?.show || "", shot: "", kind: null };
}
function bPgLevels() {
  const to = new Set(batch.rows.map(r => { const d = bRowDest(r); return `${d.show}|${d.shot}`.toLowerCase(); }));
  return to.size <= 1 ? null : ["project", "facility"];
}
// The fields changed: kept with the table, and every row that publishes is checked again with what they ask
// now. While they can't be sent as they stand (the templates still being asked for, a frame range that ends
// before it starts) each such row says so, and nothing is checked until they can.
function bPgChanged() {
  const f = pgForms.bq_;
  if (!f) return;
  const more = pgValues("bq_"), on = !!f.dsp.on, key = JSON.stringify([more, on]);
  if (key === batch.pgKey) return;
  const first = batch.pgKey === undefined;
  batch.pgKey = key;
  batch.fill.$dispatchOn = on;
  if (more.why) { batchSave(); if (!first) bRenderRows(); return; }
  const ask = JSON.stringify([more.outputs || null, more.dispatch_template || null, !!more.daily]);
  const same = ask === batch.pgAsk;
  batch.pgAsk = ask;                            // what the rows were last checked with
  Object.assign(batch.fill, { $outputs: more.outputs || null, $dispatch: more.dispatch_template || null,
                              $daily: !!more.daily });
  batchSave();
  if (first) return;                            // as it was drawn: nothing was changed yet
  if (!same) batch.rows.filter(r => r.values.$publish).forEach(bCheckSoon);
  bRenderRows();
}
// Where a row publishes to (decision 0242): its own Version's asset, sequence or shot, else the
// input path's; or, with "Publish all of them to one", the one picked under the workflow.
function bDest(row) {
  const f = batch.fill;
  if (f.$where === "one") return f.$to ? { show: f.$toShow || null, shot: f.$to, kind: f.$toKind || null } : {};
  const v = row.version || {};
  if (v.asset) return { shot: v.asset, kind: "asset" };
  if (v.shot) return { shot: v.shot, kind: "shot" };
  if (v.entity_type === "Sequence" && v.sequence) return { shot: v.sequence, kind: "sequence" };
  return {};
}
// Whether the workflow can publish, asked of every workflow: "When each job is done" says why not.
function bLoadPub(wf) {
  if (!wf || batch.pub[wf.name] !== undefined) return;
  batch.pub[wf.name] = null;                    // asking
  pubOptions(wf.name).then(o => { batch.pub[wf.name] = o; }).catch(err => { batch.pub[wf.name] = { why: err.message }; })
    .finally(() => {
      if (bWf() !== wf) return;
      const moved = bFreshFill(bPubAll(wf));    // the step, template… the manager gives now
      batchSave(); batchRender();
      moved.forEach(bCheck);
      bApplyWanted();
    });
}
// The fill row is kept in this browser with the table, but only what was set in it by hand
// stays: the other columns take the defaults the farm gives now, and so do the rows still
// following the fill (not edited on their own). So a default changed on the farm
// (publish.default_step lay -> ai, a manifest's) isn't held back by a table saved before.
// The rows that changed, to check again.
function bFreshFill(cols) {
  const moved = new Set(), wf = bWf(), primary = wf && bPrimary(wf);
  for (const c of cols) {
    if (batch.fillSet[c.name] || c.name === primary?.name) continue;
    const d = bDefault(c), had = c.name in batch.fill, old = batch.fill[c.name];
    if (had && bSame(old, d)) continue;
    batch.fill[c.name] = d;
    for (const r of batch.rows) {
      if (r.vals && c.name in r.vals) continue;                         // a field the row varies isn't the fill's
      if (!(c.name in r.values) || (had && !r.job && bSame(r.values[c.name], old))) { r.values[c.name] = d; moved.add(r); }
    }
  }
  return [...moved];
}

// ------------------------------------------------------------- kept in this browser
let bSaveTimer = null;
function bWrite() {
  bSaveTimer = null;
  store.set(BATCH_KEY, JSON.stringify({
    workflow: batch.workflow, link: batch.link, playlist: batch.playlist, fill: batch.fill, fillSet: batch.fillSet, log: batch.log,
    src: batch.src, q: batch.q, v: batch.v, rows: bRowsSaved(batch.rows),
    tabs: Object.fromEntries(Object.entries(batch.tabs).map(([src, t]) => [src, { link: t.link, playlist: t.playlist,
                                                                                  rows: bRowsSaved(t.rows) }])),
  }));
}
function bRowsSaved(rows) {
  return rows.map(r => ({ key: r.key, version: r.version, values: r.values, ticked: r.ticked, touched: r.touched,
                          job: r.job || null, label: r.label, vals: r.vals }));
}
const bRowsRead = rows => (rows || []).map(r => ({ ...r, firstCheck: false, plan: null, error: null, checking: false, gen: 0 }));
function batchSave() {                          // soon (typing saves once it pauses), and when the page goes
  clearTimeout(bSaveTimer);
  bSaveTimer = setTimeout(bWrite, 300);
}
window.addEventListener("pagehide", () => { if (bSaveTimer) { clearTimeout(bSaveTimer); bWrite(); } });
function batchRestore() {
  let saved = null;
  try { saved = JSON.parse(store.get(BATCH_KEY) || "null"); } catch { saved = null; }
  if (!saved) return;
  batch.workflow = saved.workflow || ""; batch.link = saved.link || ""; batch.playlist = saved.playlist || null;
  batch.fill = saved.fill || {}; batch.log = saved.log || [];
  // Saved before the fill kept what was set by hand: all of it counts as set, but the publish
  // step, whose farm default went from lay to ai (PR #63) and was held back by these tables.
  batch.fillSet = saved.fillSet || Object.fromEntries(Object.keys(batch.fill).filter(k => k !== "$step").map(k => [k, true]));
  batch.src = BATCH_SRCS.includes(saved.src) ? saved.src : "playlist";
  batch.q = { ...Q_EMPTY(), ...(saved.q || {}) };
  batch.v = { ...V_EMPTY(), ...(saved.v || {}) };
  delete batch.v.values;                        // the value lists Variations had before its table (decision 0215)
  batch.rows = bRowsRead(saved.rows);
  batch.tabs = Object.fromEntries(Object.entries(saved.tabs || {}).filter(([src]) => BATCH_SRCS.includes(src))
    .map(([src, t]) => [src, { link: t.link || "", playlist: t.playlist || null, rows: bRowsRead(t.rows), why: "" }]));
}

// ------------------------------------------------------------- set up
function batchInit() {
  const sel = $("#batchWf");
  const usable = state.workflows.filter(w => w.enabled && bPrimary(w));
  if (!batch.restored) { batchRestore(); batch.restored = true; }
  if (!usable.some(w => w.name === batch.workflow)) batch.workflow = (usable.find(w => w.publish) || usable[0] || {}).name || "";
  // The same menus and search as Submit's (catalog.js), with only the workflows a batch can
  // run; without the catalogue, the plain list.
  const tree = typeof catalogTree !== "undefined" && catalogTree ? catalogOnly(catalogTree, usable.map(w => w.name)) : null;
  $("#batchPickers").classList.toggle("plain", !tree?.length);
  if (tree?.length) {
    batch.picker = catalogPicker(tree, { provider: "#bProv", task: "#bTask", workflow: "#batchWf",
                                         search: "#bSearch", results: "#bResults", picked: "#bPicked" },
                                 name => batchSetWorkflow(name));
    batch.picker.show(batch.workflow);
  } else {
    batch.picker = null;
    sel.innerHTML = usable.map(w => `<option value="${esc(w.name)}">${esc(w.label)}</option>`).join("");
    sel.value = batch.workflow;
    sel.onchange = () => batchSetWorkflow(sel.value);
  }
  $("#plLink").value = bPicked(batch.link) || bQueried(batch.link) || bVaried(batch.link) ? "" : batch.link;
  $("#plLoad").onclick = () => batchLoadPlaylist(bSource($("#plLink").value));
  $("#plLink").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); $("#plLoad").click(); } };
  $("#plClear").onclick = () => { batch.rows = []; batch.playlist = null; batch.why = ""; batchSave(); batchRender(); };
  bindTable();
  bindQuery();
  bindVary();
  bSetSrc(batch.src, false);
  if (bWf()) bFreshFill(bWf().params);          // a manifest's defaults as they are now (rows are checked when shown)
  bVarRelabel();                                // a table kept from before: its variations named as they are now
  bLoadPub(bWf());
  batchRender();
  bRenderLog();
  api("/api/v1/shotgrid").then(s => { batch.sg = s; batchRender(); }).catch(() => {});
  batchDeepLink();
  if (!$("#tab-batch").hidden) batchShown();
}
function batchShown() {
  for (const r of batch.rows)                   // sent from here before: their jobs, if the dashboard doesn't have them
    if (r.job && !state.jobs.has(r.job.id))
      api(`/api/v1/jobs/${encodeURIComponent(r.job.id)}`).then(j => { upsert(j); bRenderRows(); }).catch(() => {});
  if (batch.checkedOnce || !batch.rows.length || !bWf()) { bRenderRows(); return; }
  batch.checkedOnce = true;                     // a table kept from before: check it again
  batch.rows.forEach(bCheck);
}
function batchJobs() {                          // jobs changed (live events): the sent rows' state
  if (!$("#tab-batch").hidden && batch.rows.some(r => r.job)) bRenderRows();
}
// /#batch?playlist=<link or id>&workflow=<name>, or ?versions=<id>,<id>,…: opened from
// ShotGrid (its right-click, the AI Farm button, a link dropped on the page) or a message.
// publish=1 ticks Publish on every row; send=1 (ShotGrid's Submit on several Versions)
// asks to send the ready rows as soon as they're checked.
function batchDeepLink() {
  const q = typeof pendingBatch !== "undefined" ? pendingBatch : null;
  if (!q || !state.workflows.length) return;
  pendingBatch = null;
  batch.wantPublish = q.get("publish") === "1";
  batch.autoSend = q.get("send") === "1";
  batch.footMsg = "";
  if (q.get("workflow") && state.workflows.some(w => w.name === q.get("workflow"))) batchSetWorkflow(q.get("workflow"), false);
  if (q.get("playlist") || q.get("versions")) bSetSrc("playlist", false);
  bApplyWanted();
  if (q.get("playlist")) { $("#plLink").value = q.get("playlist"); batchLoadPlaylist(q.get("playlist")); }
  else if (q.get("versions")) { $("#plLink").value = ""; batchLoadPlaylist("versions:" + q.get("versions")); }
}
// Publish asked for by the deep link (ShotGrid's Open ticks it, Submit + Publish too): ticked
// on every row once the publish columns are there. A workflow that can't publish: left as it
// is, except that Submit + Publish then says so and sends nothing.
function bApplyWanted() {
  const wf = bWf();
  if (!batch.wantPublish || !wf) return bMaybeSend();
  const o = batch.pub[wf.name];
  if (wf.publish && (o === undefined || o === null)) return;          // still asking
  batch.wantPublish = false;
  if (!wf.publish || o.why) {
    if (batch.autoSend) {
      batch.autoSend = false;
      batch.footMsg = `Not sent: ${wf.label} can't be published (${(o && o.why) || "publishing is off"}).`;
      bRenderFoot();
    }
    return;
  }
  batch.fill.$publish = true; batch.fillSet.$publish = true;      // as if ticked by hand: it stays
  for (const r of batch.rows) if (!r.job) { r.values.$publish = true; }
  batchSave(); batchRender();
  batch.rows.forEach(bCheck);
}
// Send asked for by the deep link (ShotGrid's Submit on several Versions): once every row
// is loaded and checked, the usual confirm for the ready ones.
function bMaybeSend() {
  const wf = bWf();
  if (!batch.autoSend || !wf || batch.loading || batch.wantPublish || !batch.rows.length) return;
  if (batch.rows.some(r => r.checking) || batch.queue.length || batch.running) return;
  batch.autoSend = false;
  const ready = batch.rows.filter(r => r.ticked && bReady(r));
  if (!ready.length) { batch.footMsg = "Not sent: none of the rows can run (each says why)."; bRenderFoot(); return; }
  setTimeout(() => bSend(ready), 50);                                  // after the table's drawn
}

// What the source field holds: a Playlist (link or id) as it is; Version links (one or
// more, pasted or dropped there) as the picked Versions they are.
const bPicked = link => /^versions:/.test(link || "");
function bSource(text) {
  text = String(text || "").trim();
  if (/^\d+$/.test(text) || /(?:\/detail\/Playlist\/|#Playlist_)\d+/i.test(text)) return text;
  const ids = [...text.matchAll(/(?:\/detail\/Version\/|#Version_)(\d+)/gi)].map(m => m[1]);
  return ids.length ? "versions:" + [...new Set(ids)].join(",") : text;
}

function batchSetWorkflow(name, recheck = true) {
  const old = bWf(), wf = state.workflows.find(w => w.name === name);
  if (!wf || (old === wf && Object.keys(batch.fill).length)) return;
  const oldP = old && bPrimary(old), newP = bPrimary(wf);
  batch.workflow = name;
  if (batch.picker) batch.picker.show(name); else $("#batchWf").value = name;
  batch.fill = Object.fromEntries(bAllCols(wf).map(p => [p.name, bDefault(p)]));
  batch.fillSet = {};
  // Another workflow: its defaults, the same inputs; a variation keeps the values it varies that
  // this workflow has too. The other sources' tables too: checked again when shown.
  for (const t of [batch, ...Object.values(batch.tabs)]) {
    const keep = bVaried(t.link) ? bVarFields(wf, batch.v).map(p => p.name) : [];
    for (const r of t.rows) {
      const input = oldP ? r.values[oldP.name] : r.version?.url;
      const varied = Object.fromEntries(keep.map(n => [n, r.values[n] ?? batch.fill[n]]));
      r.values = { ...batch.fill, [newP.name]: input ?? "", ...varied };
      r.plan = null; r.error = null;
    }
  }
  bVarRelabel(wf);
  bRenderVary();
  bLoadPub(wf);
  batchSave(); batchRender();
  if (recheck) batch.rows.forEach(bCheck);
}

// ------------------------------------------------------------- the playlist
async function batchLoadPlaylist(link) {
  if (!link) { batch.why = "Paste a ShotGrid Playlist link first."; batchRender(); return; }
  const wf = bWf();
  if (!wf) return;
  batch.loading = true; batch.why = ""; batchRender();
  try {
    const r = bPicked(link) ? await api("/api/v1/shotgrid/versions?ids=" + encodeURIComponent(link.slice(9)))
      : bQueried(link) ? await api("/api/v1/shotgrid/query", { method: "POST", body: link.slice(6) })
      : await api("/api/v1/shotgrid/playlist?link=" + encodeURIComponent(link));
    // The source asked: its table, even when another source is shown by now.
    const src = bSrcOf(link), shown = src === (bSrcOf(batch.link) || batch.src);
    const had = shown ? batch : (batch.tabs[src] || { link: "", rows: [] });
    const keep = new Map(had.link === link ? had.rows.map(x => [x.key, x]) : []);   // reloaded: keep the edits
    const p = bPrimary(wf);
    if (!Object.keys(batch.fill).length) batch.fill = Object.fromEntries(bAllCols(wf).map(x => [x.name, bDefault(x)]));
    const rows = r.rows.map(row => {
      const key = String(row.version.id), was = keep.get(key);
      return was ? { ...was, version: row.version, firstCheck: false }
        : { key, version: row.version, values: { ...batch.fill, [p.name]: row.input }, ticked: true, touched: false,
            firstCheck: true, plan: null, error: null, checking: false, gen: 0, job: null };
    });
    const playlist = r.playlist || { ...r.source, url: null };
    if (shown) { batch.link = link; batch.playlist = playlist; batch.rows = rows; }
    else batch.tabs[src] = { link, playlist, rows, why: "" };
    batch.checkedOnce = true;
    batchSave();
    rows.forEach(bCheck);
  } catch (err) {
    batch.why = err.message;
  } finally {
    batch.loading = false; batchRender();
    if (batch.src === "query") bRenderQuery();
  }
}

// ------------------------------------------------------------- the ShotGrid query
// A show's Versions by named filters (README, Batch Submit). The manager offers the show's
// sequences, shots and each filter's values, with how many of its Versions have them
// (GET /api/v1/shotgrid/query/options), and builds ShotGrid's filters from what's picked
// here (POST /api/v1/shotgrid/query): nothing else reaches ShotGrid.
const bQueried = link => /^query:/.test(link || "");
const Q_PLACES = { sequences: "Sequences", shots: "Shots" };

// Which source a table came from, by its link: a query's, Variations', or a Playlist's (picked
// Versions too). An empty table belongs to the source shown.
const bSrcOf = link => bQueried(link) ? "query" : bVaried(link) ? "variations" : link ? "playlist" : null;
// Each source keeps its own table (decision 0253): switching puts the shown one away, under the
// source it came from, and brings the new source's back, or an empty one. A table put away is
// still the same rows: a check or a send under way goes on, and they are kept in this browser.
function bSwapTable(src) {
  const from = bSrcOf(batch.link) || batch.src;
  if (from === src) return;
  batch.tabs[from] = { link: batch.link, playlist: batch.playlist, rows: batch.rows, why: batch.why };
  const t = batch.tabs[src] || { link: "", playlist: null, rows: [], why: "" };
  delete batch.tabs[src];
  batch.link = t.link; batch.playlist = t.playlist; batch.rows = t.rows; batch.why = t.why || "";
  batch.footMsg = "";
  if (src === "playlist") $("#plLink").value = bPicked(batch.link) ? "" : batch.link;
  bVarRelabel();
  if (bWf()) batch.rows.filter(r => !r.plan && !r.error && !r.checking && !r.job).forEach(bCheck);
}
function bSetSrc(src, save = true) {
  src = BATCH_SRCS.includes(src) ? src : "playlist";
  bSwapTable(src);
  batch.src = src;
  bAll("#batchSrc [data-src]").forEach(b => b.classList.toggle("on", b.dataset.src === batch.src));
  $("#srcPlaylist").hidden = batch.src !== "playlist";
  $("#srcQuery").hidden = batch.src !== "query";
  $("#srcVary").hidden = batch.src !== "variations";
  $("#batchKicker").textContent = batch.src === "variations" ? "One input, many settings" : "One workflow, many shots";
  if (batch.src === "query") bQueryShown();
  if (batch.src === "variations") { bRenderVary(); bVarCard(); }
  if (save) { batchSave(); batchRender(); }
}
function bQueryShown() {                        // the first time: the shows, then the show's filters
  if (batch.shows) return bRenderQuery();
  batch.shows = [];
  bRenderShows();
  api("/api/v1/shotgrid/projects").then(r => {
    batch.shows = r.projects || []; batch.showsWhy = r.why || "";
    if (!batch.q.show && batch.playlist?.show && batch.shows.some(p => p.code === batch.playlist.show)) batch.q.show = batch.playlist.show;
    bRenderShows();
    if (batch.q.show) bQOptions();
  }).catch(err => { batch.shows = null; batch.showsWhy = err.message; bRenderShows(); });
}
function bRenderShows() {
  const sel = $("#qShow"), list = batch.shows || [], show = batch.q.show;
  sel.innerHTML = `<option value="">${list.length ? "pick a show" : batch.showsWhy ? "no shows" : "loading…"}</option>`
    + (show && !list.some(p => p.code === show) ? `<option value="${esc(show)}">${esc(show)}</option>` : "")
    + list.map(p => `<option value="${esc(p.code)}" title="${esc(p.name)}">${esc(p.code)}</option>`).join("");
  sel.value = show;
  sel.title = batch.showsWhy;
  bRenderQuery();
}
async function bQOptions(refresh = false) {
  const show = batch.q.show;
  batch.qopts = show ? { show, loading: true } : null;
  bRenderQuery();
  if (!show) return;
  try {
    const o = await api(`/api/v1/shotgrid/query/options?show=${encodeURIComponent(show)}${refresh ? "&refresh=true" : ""}`);
    if (batch.q.show !== show) return;
    batch.qopts = o.why ? { show, why: o.why } : o;
    bPruneQuery();
  } catch (err) {
    if (batch.q.show !== show) return;
    batch.qopts = { show, why: err.message };
  }
  bRenderQuery();
}
function bPruneQuery() {                        // picked, but no longer offered (reloaded): let go
  const o = batch.qopts, q = batch.q;
  if (!o || o.why || o.loading) return;
  const seqs = new Set(o.sequences.map(x => x.code)), shots = new Set(o.shots.map(x => x.code));
  q.sequences = q.sequences.filter(c => seqs.has(c));
  q.shots = q.shots.filter(c => shots.has(c) && bShotInSeqs(c));
  const keep = {};
  for (const f of o.filters) {
    const v = q.filters[f.key];
    if (f.kind === "text") { if (typeof v === "string" && v.trim()) keep[f.key] = v; continue; }
    const ok = new Set((f.values || []).map(x => x.value)), vv = Array.isArray(v) ? v.filter(x => ok.has(x)) : [];
    if (vv.length) keep[f.key] = vv;
  }
  q.filters = keep;
  batchSave();
}
function bShotInSeqs(code) {
  const q = batch.q, s = (batch.qopts?.shots || []).find(x => x.code === code);
  return !q.sequences.length || (!!s && q.sequences.includes(s.sequence));
}
function bQItems(key) {                         // a dropdown's values: [{value, label, count}]
  const o = batch.qopts, q = batch.q;
  if (key === "sequences") return o.sequences.map(s => ({ value: s.code, label: s.code, count: s.shots }));
  if (key === "shots") return o.shots.filter(s => !q.sequences.length || q.sequences.includes(s.sequence)).map(s => ({ value: s.code, label: s.code }));
  return o.filters.find(f => f.key === key)?.values || [];
}
const bQPicked = key => key in Q_PLACES ? batch.q[key] : Array.isArray(batch.q.filters[key]) ? batch.q.filters[key] : [];
function bQSummary(key, items) {
  const picked = bQPicked(key);
  if (!picked.length) return `<b class="any">${key in Q_PLACES ? "all" : "any"}</b>`;
  const label = v => items.find(i => i.value === v)?.label ?? v;
  return `<b>${esc(picked.length <= 2 ? picked.map(label).join(", ") : `${picked.length} picked`)}</b>`;
}
function bQPicker(key, label, help = "") {
  const items = bQItems(key), set = new Set(bQPicked(key)), many = items.length > 8;
  return `<details class="qpick" data-q="${esc(key)}"><summary title="${esc(help)}">${esc(label)}${bQSummary(key, items)}</summary>
    <div class="qpop">${many ? '<input class="qfind" placeholder="Filter…" autocomplete="off">' : ""}
      <div class="qlist">${items.map(i => `<label data-find="${esc(String(i.label ?? i.value).toLowerCase())}"><input type="checkbox" value="${esc(i.value)}" ${set.has(i.value) ? "checked" : ""}><span>${esc(i.label ?? i.value)}</span>${i.count != null ? `<span class="n">${esc(i.count)}</span>` : ""}</label>`).join("")
        || `<span class="muted">${key === "shots" ? "No shots in the sequences picked." : "Nothing to pick."}</span>`}</div>
      ${items.length > 1 ? `<div class="qacts"><button type="button" class="small" data-qall>Tick ${many ? "shown" : "all"}</button><button type="button" class="small" data-qnone>Clear</button></div>` : ""}
    </div></details>`;
}
const bShotsPicker = () => bQPicker("shots", "Shots", "The shots of the sequences picked (all of them when none is): type to filter, then Tick shown");
function bRenderQuery() {
  const o = batch.qopts, q = batch.q;
  $("#qName").value = q.name; $("#qSince").value = q.since; $("#qLatest").checked = q.latest;
  $("#qSearch").disabled = !q.show || !o || !!o.loading || !!o.why || batch.loading;
  $("#qSearch").title = !q.show ? "Pick a show first" : "Find the show's Versions with these filters: each becomes a row";
  if (!o || o.loading || o.why) {
    $("#qPlaces").innerHTML = "";
    $("#qFacets").innerHTML = !q.show ? (batch.shows && !batch.shows.length && batch.showsWhy ? `<span class="warn">${esc(batch.showsWhy)}</span>` : "")
      : o?.why ? `<span class="err">${esc(o.why)}</span> <button type="button" class="small" id="qRefresh" title="Ask ShotGrid again">↻</button>`
      : '<span class="qnote">Asking ShotGrid what the show has…</span>';
    return;
  }
  $("#qPlaces").innerHTML = bQPicker("sequences", "Sequences", "The show's sequences, with how many shots") + bShotsPicker();
  const facets = o.filters.map(f => f.kind === "text"
    ? `<label title="${esc((f.note ? f.note + "\n" : "") + f.field)}">${esc(f.label)}<input data-qtext="${esc(f.key)}" class="mono" value="${esc(typeof q.filters[f.key] === "string" ? q.filters[f.key] : "")}" placeholder="contains…" autocomplete="off"></label>`
    : bQPicker(f.key, f.label, `${f.field}: the values the show's Versions have, with how many`)).join("");
  const left = o.left_out?.length
    ? `<span class="qnote" title="${esc(o.left_out.map(x => `${x.label}: ${x.why}`).join("\n"))}">${o.left_out.length} not offered ⓘ</span>` : "";
  $("#qFacets").innerHTML = facets + left
    + `<button type="button" class="small" id="qRefresh" title="Ask ShotGrid again for the show's sequences, shots and values">↻</button>`;
}
function bQPick(d) {                            // a dropdown's boxes changed
  const key = d.dataset.q, vals = bAll(".qlist input:checked", d).map(b => b.value);
  if (key in Q_PLACES) batch.q[key] = vals;
  else if (vals.length) batch.q.filters[key] = vals;
  else delete batch.q.filters[key];
  if (key === "sequences") {                    // the shots offered are those of the sequences picked
    batch.q.shots = batch.q.shots.filter(bShotInSeqs);
    const s = $('.qpick[data-q="shots"]');
    if (s) s.outerHTML = bShotsPicker();
  }
  d.querySelector("summary b").outerHTML = bQSummary(key, bQItems(key));
  batchSave();
}
function bQSpec() {
  const q = batch.q;
  return { show: q.show, sequences: q.sequences, shots: q.shots, name: q.name.trim(), filters: q.filters,
           since_days: q.since ? Number(q.since) : null, latest: !!q.latest };
}
function bQSearch() {
  if (!batch.q.show || batch.loading) return;
  bAll(".qpick[open]").forEach(d => { d.open = false; });
  $("#qSearch").disabled = true;
  batchLoadPlaylist("query:" + JSON.stringify(bQSpec()));
}
function bQDescribe(q) {                        // a query in words, for the info line's tooltip
  const label = (k, v) => (batch.qopts?.filters?.find(f => f.key === k)?.values || []).find(x => x.value === v)?.label ?? v;
  const filters = Object.entries(q.filters || {}).map(([k, v]) =>
    `${batch.qopts?.filters?.find(f => f.key === k)?.label || k}: ${Array.isArray(v) ? v.map(x => label(k, x)).join(", ") : `contains ${v}`}`);
  return [`show ${q.show}`, q.sequences?.length && `sequences ${q.sequences.join(", ")}`, q.shots?.length && `shots ${q.shots.join(", ")}`,
          (Array.isArray(q.name) ? q.name.length : q.name) && `name contains ${[].concat(q.name).join(" or ")}`, ...filters,
          q.since_days && `created in the last ${q.since_days} day${q.since_days === 1 ? "" : "s"}`,
          q.latest ? "the latest of each shot and name" : "every version"].filter(Boolean).join("\n");
}
function bindQuery() {
  const panel = $("#srcQuery");
  if (panel.dataset.bound) return;
  panel.dataset.bound = "1";
  bAll("#batchSrc [data-src]").forEach(b => { b.onclick = () => bSetSrc(b.dataset.src); });
  $("#qShow").onchange = e => {                 // another show: its own sequences, shots and values
    batch.q = { ...Q_EMPTY(), name: batch.q.name, since: batch.q.since, latest: batch.q.latest, show: e.target.value };
    batchSave(); bQOptions();
  };
  $("#qName").oninput = e => { batch.q.name = e.target.value; batchSave(); };
  $("#qSince").onchange = e => { batch.q.since = e.target.value; batchSave(); };
  $("#qLatest").onchange = e => { batch.q.latest = e.target.checked; batchSave(); };
  $("#qSearch").onclick = bQSearch;
  $("#qClear").onclick = () => $("#plClear").click();
  panel.addEventListener("keydown", e => {
    if (e.key === "Enter" && (e.target.id === "qName" || e.target.dataset.qtext)) { e.preventDefault(); bQSearch(); }
  });
  panel.addEventListener("change", e => {
    const box = e.target.closest(".qlist input[type=checkbox]");
    if (box) bQPick(box.closest(".qpick"));
  });
  panel.addEventListener("input", e => {
    const el = e.target;
    if (el.classList.contains("qfind")) {
      const t = el.value.trim().toLowerCase();
      bAll(".qlist label", el.closest(".qpick")).forEach(l => { l.hidden = !!t && !l.dataset.find.includes(t); });
    } else if (el.dataset.qtext) {
      if (el.value.trim()) batch.q.filters[el.dataset.qtext] = el.value; else delete batch.q.filters[el.dataset.qtext];
      batchSave();
    }
  });
  panel.addEventListener("click", e => {
    if (e.target.id === "qRefresh") return bQOptions(true);
    const b = e.target.closest("[data-qall], [data-qnone]");
    if (!b) return;
    const d = b.closest(".qpick"), tick = "qall" in b.dataset;
    bAll(".qlist label", d).forEach(l => { const box = l.querySelector("input"); if (!tick) box.checked = false; else if (!l.hidden) box.checked = true; });
    bQPick(d);
  });
  panel.addEventListener("toggle", e => {       // one dropdown open at a time, its filter ready to type in
    if (!e.target.matches?.(".qpick") || !e.target.open) return;
    bAll(".qpick[open]").forEach(d => { if (d !== e.target) d.open = false; });
    e.target.querySelector(".qfind")?.focus();
  }, true);
  document.addEventListener("click", e => { bAll(".qpick[open]").forEach(d => { if (!d.contains(e.target)) d.open = false; }); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") bAll(".qpick[open]").forEach(d => { d.open = false; }); });
}

// ------------------------------------------------------------- Variations
// One input, the same for every row (a Version link or a path, as on Submit), and a table whose
// every row is one job with exactly the values it shows (decision 0215): rows are added, copied and
// taken out one by one, so which values run together is written down, not worked out. The fields
// varied come first, in gold, and name each row, a number by its value and a text by its place
// down the table ("seed 3 · prompt 2"); its job is named after the shot and that ("hm151_1290 ·
// seed 3 · prompt 2"). A range typed in a number cell (1 to 8) or lines pasted into a cell make a
// row for each; Every combination makes a row for each mix of the varied columns' values;
// BATCH_VARY_MAX rows at most. Nothing here reaches the farm but the rows' checks and the input's
// Version card (GET /api/v1/shotgrid/versions).
const bVaried = link => /^variations:/.test(link || "");
const V_TYPES = ["int", "float", "string", "text", "choice", "bool"];
function bVaryable(wf) {                        // the fields that can be varied: not the inputs, not the output folder
  return (wf?.params || []).filter(p => V_TYPES.includes(p.type));
}
function bVarFields(wf, v) {                    // the fields varied that this workflow has, in the order picked
  const by = new Map(bVaryable(wf).map(p => [p.name, p]));
  return v.vary.map(n => by.get(n)).filter(Boolean);
}
const bVarWord = p => String(p.label || p.name).toLowerCase();
function bVarNoun(p, n) {                       // "1 seed", "4 seeds", "2 megapixels"
  const w = bVarWord(p);
  return `${n} ${n === 1 || w.endsWith("s") ? w : w + "s"}`;
}
function bVarSpan(p) {
  return p.min != null && p.max != null ? `${p.min} to ${p.max}` : p.min != null ? `${p.min} or more`
    : p.max != null ? `${p.max} or less` : "";
}
function bVarKind(p) {                          // on a varied field's chip
  const span = bVarSpan(p) ? ", " + bVarSpan(p) : "";
  return p.type === "int" ? "whole number" + span : p.type === "float" ? "number" + span
    : p.type === "choice" ? `one of ${(p.choices || []).length}` : p.type === "bool" ? "on or off" : "text";
}
function bVarShow(p, x) {                       // a value in words
  return p.type === "bool" ? (x === true || x === "true" ? "on" : "off")
    : p.type === "choice" ? String(p.labels?.[x] ?? x) : String(x ?? "");
}
const bVarChoices = p => p.type === "bool" ? [true, false] : p.choices || [];
const bVarRound = x => Number(x.toFixed(10));   // 0.1 + 0.2 is 0.3 here
const bVarNumber = p => p.type === "int" || p.type === "float";
function bVarNumWhy(p, x) {
  const name = p.label || p.name;
  if (!Number.isFinite(x)) return `${name} takes numbers: one, several (1, 2, 5) or a range (1 to 8, 1 to 8 step 2).`;
  if (p.type === "int" && !Number.isInteger(x)) return `${name} takes whole numbers: ${x} won't do.`;
  if ((p.min != null && x < p.min) || (p.max != null && x > p.max)) return `${name} is ${bVarSpan(p)}: ${x} won't do.`;
  if (p.multiple_of && bVarRound(x / p.multiple_of) % 1) return `${name} takes multiples of ${p.multiple_of}: not ${x}.`;
  return "";
}
// Values as typed: {values, why}. Numbers take a value, several with commas, or a range ("1 to 8",
// "0.5 to 2 step 0.5"); a text is one value, commas and all; a choice or on/off is the one named.
function bVarParse(p, text, have = []) {
  const t = String(text ?? "").trim();
  if (!t) return { values: [], why: "Type a value first." };
  let vals = [];
  if (bVarNumber(p)) {
    for (const part of t.split(",").map(x => x.trim()).filter(Boolean)) {
      const m = part.match(/^(-?\d*\.?\d+)\s*(?:to|\.\.)\s*(-?\d*\.?\d+)(?:\s*(?:step|by)\s*(\d*\.?\d+))?$/i);
      if (!m) { vals.push(Number(part)); continue; }
      let [a, b] = [Number(m[1]), Number(m[2])];
      if (a > b) [a, b] = [b, a];
      const step = m[3] != null ? Number(m[3]) : p.multiple_of || 1;
      if (!(step > 0)) return { values: [], why: "A range's step is more than 0." };
      const n = Math.floor(bVarRound((b - a) / step)) + 1;
      if (n > BATCH_VARY_MAX) return { values: [], why: `${part} is ${n} values: ${BATCH_VARY_MAX} at most.` };
      for (let i = 0; i < n; i++) vals.push(bVarRound(a + i * step));
    }
    for (const x of vals) { const why = bVarNumWhy(p, x); if (why) return { values: [], why }; }
    vals = vals.map(String);
  } else if (p.type === "choice" || p.type === "bool") {
    const c = bVarChoices(p).find(x => String(x) === t);
    if (c === undefined) return { values: [], why: `${p.label || p.name} has no ${t}.` };
    vals = [c];
  } else {
    vals = [t];
  }
  const fresh = vals.filter((x, i) => !have.some(h => bSame(h, x)) && vals.findIndex(y => bSame(y, x)) === i);
  return { values: fresh, why: fresh.length ? "" : "Already there." };
}
// What a number cell's text makes when it's more than one value, a range (1 to 8) or a list
// (1, 2, 5): {values: a row's each, why}; null for anything else, which the cell keeps as it is.
function bVarSpread(p, text) {
  if (!bVarNumber(p) || !/,|\.\.|\bto\b|\bstep\b|\bby\b/i.test(String(text ?? ""))) return null;
  return bVarParse(p, text);
}
// Lines pasted into a cell, a column from a spreadsheet: the first cell of each line, or null for
// one line, which the cell takes as it is.
function bVarLines(text) {
  const lines = String(text ?? "").replace(/\r/g, "").split("\n").map(x => x.split("\t")[0])
    .filter(x => x.trim() !== "");
  return lines.length > 1 ? lines : null;
}
function bVarDistinct(p, rows) {                // a field's values down the table, each once, in the order they come
  const out = [];
  for (const r of rows) { const x = r.values?.[p.name]; if (!out.some(y => bSame(y, x))) out.push(x); }
  return out;
}
function bVarLabel(p, x, list) {                // "seed 3", "prompt 2", "flip on"
  if (bVarNumber(p) && (x === "" || x == null)) return `${bVarWord(p)} –`;
  const text = p.type === "text" || p.type === "string";
  return `${bVarWord(p)} ${text ? list.findIndex(y => bSame(y, x)) + 1 : bVarShow(p, x)}`;
}
function bVarLabels(wf, v, rows) {              // each row's variation; "row 4" when no field is varied
  const fields = bVarFields(wf, v), lists = fields.map(p => bVarDistinct(p, rows));
  return rows.map((r, i) => fields.length ? fields.map((p, j) => bVarLabel(p, r.values?.[p.name], lists[j])).join(" · ")
                                          : `row ${i + 1}`);
}
// Every combination of the values down the varied columns, the first field changing slowest:
// {n, formula: "2 seeds × 2 prompts", done: the rows are those already, combos: [{vals, from}]},
// `from` the first row with those values (kept as it is, its other cells and its job), else null;
// no combos when there are more than BATCH_VARY_MAX.
function bVarEvery(wf, v, rows) {
  const fields = bVarFields(wf, v), lists = fields.map(p => bVarDistinct(p, rows));
  const n = fields.length && rows.length ? lists.reduce((k, l) => k * l.length, 1) : 0;
  const formula = fields.map((p, j) => bVarNoun(p, lists[j].length)).join(" × ");
  if (!n || n > BATCH_VARY_MAX) return { n, formula, done: false, combos: [] };
  let combos = [[]];
  for (const l of lists) combos = combos.flatMap(c => l.map(x => [...c, x]));
  const key = vals => JSON.stringify(vals.map(x => String(x ?? "")));
  const have = rows.map(r => key(fields.map(p => r.values?.[p.name])));
  const out = combos.map(c => {
    const at = have.indexOf(key(c));
    return { vals: Object.fromEntries(fields.map((p, j) => [p.name, c[j]])), from: at < 0 ? null : at };
  });
  return { n, formula, done: n === rows.length && new Set(have).size === n, combos: out };
}
// Each row: the earlier row that would run the same job (every field the same), or -1.
function bVarSame(wf, rows) {
  const seen = new Map();
  return rows.map((r, i) => {
    const k = JSON.stringify(bParams(wf, r));
    if (seen.has(k)) return seen.get(k);
    seen.set(k, i);
    return -1;
  });
}
// A whole-number column numbered down the table: from the first row's value (or the field's least,
// or 1), a step (its multiple, or 1) a row.
function bVarCountUp(p, rows) {
  const first = rows[0]?.values?.[p.name], step = p.multiple_of || 1;
  const given = first !== "" && first != null && Number.isFinite(Number(first));
  const from = given ? Number(first) : Math.max(p.min ?? 1, 1);
  return rows.map((_, i) => String(bVarRound(from + i * step)));
}
function bVarName(row) {                        // a variation's row and job: "hm151_1290 · seed 3 · prompt 2"
  return [row.version?.shot || row.plan?.shot, row.label].filter(Boolean).join(" · ");
}
const bVarVersion = () => (batch.vcard?.link === batch.v.input.trim() && batch.vcard.version) || null;

// The rows themselves.
let bVarSeq = 0;
function bVarKey() {                            // a new row's key, unlike any other's
  let k;
  do k = "v" + Date.now().toString(36) + (bVarSeq++).toString(36); while (bRow(k));
  return k;
}
// A row written here stays ticked when it can't run yet (a prompt still to write): it says why.
function bVarNewRow(values) {
  return { key: bVarKey(), version: bVarVersion(), label: "", vals: {}, values: { ...values }, ticked: true,
           touched: false, firstCheck: false, plan: null, error: null, checking: false, gen: 0, job: null };
}
function bVarFirstRow(wf) {                     // the fill row's values, and the input
  if (!Object.keys(batch.fill).length) batch.fill = Object.fromEntries(bAllCols(wf).map(x => [x.name, bDefault(x)]));
  return bVarNewRow({ ...batch.fill, [bPrimary(wf).name]: batch.v.input.trim() });
}
function bVarRelabel(wf = bWf()) {              // each row's variation and the values it varies, after any change
  if (!wf || !bVaried(batch.link)) return;
  const fields = bVarFields(wf, batch.v), labels = bVarLabels(wf, batch.v, batch.rows);
  batch.rows.forEach((r, i) => {
    r.label = labels[i];
    r.vals = Object.fromEntries(fields.map(p => [p.name, r.values[p.name]]));
  });
}
// The rows changed: BATCH_VARY_MAX at most, named again, kept and drawn; `check` checked again.
function bVarSetRows(rows, check = []) {
  const over = rows.length - BATCH_VARY_MAX;
  batch.rows = rows.slice(0, BATCH_VARY_MAX);
  batch.link = "variations:"; batch.playlist = null; batch.why = ""; batch.checkedOnce = true;
  batch.footMsg = over > 0 ? `${BATCH_VARY_MAX} rows at most: the last ${over} were left out.` : "";
  bVarRelabel();
  batchSave(); bRenderVary(); batchRender();
  check.filter(r => batch.rows.includes(r)).forEach(bCheck);
}
function bVarStart() {                          // the table as Variations' own: one row, from the fill
  const wf = bWf();
  if (!wf || bVaried(batch.link)) return;
  const row = bVarFirstRow(wf);
  bVarSetRows([row], [row]);
}
function bVarVary(name) {                       // a field varied (its column moves to the front), the rows as they are
  if (batch.v.vary.includes(name) || !bVaryable(bWf()).some(p => p.name === name)) return;
  batch.v.vary = [...batch.v.vary, name];
}
function bVarStop(name) {                       // no longer varied: every row not sent back to the fill row's value
  batch.v.vary = batch.v.vary.filter(x => x !== name);
  const moved = batch.rows.filter(r => !r.job && !bSame(r.values[name], batch.fill[name]));
  moved.forEach(r => { r.values[name] = batch.fill[name]; });
  bVarSetRows(batch.rows, moved);
}
function bVarCopyRow(row) {                     // a copy, below it, not sent
  const copy = bVarNewRow(row.values), rows = [...batch.rows];
  rows.splice(rows.indexOf(row) + 1, 0, copy);
  bVarSetRows(rows, [copy]);
}
function bVarAddRow() {                         // a copy of the last row, or the first from the fill
  const wf = bWf();
  if (!wf) return;
  if (!bVaried(batch.link)) return bVarStart();
  const last = batch.rows[batch.rows.length - 1], row = last ? bVarNewRow(last.values) : bVarFirstRow(wf);
  bVarSetRows([...batch.rows, row], [row]);
}
function bVarAll() {                            // Every combination
  const wf = bWf(), e = wf && bVarEvery(wf, batch.v, batch.rows);
  if (!e?.combos.length || e.done) return;
  const made = [];
  const rows = e.combos.map(c => {
    if (c.from !== null) return batch.rows[c.from];
    const r = bVarNewRow({ ...batch.rows[0].values, ...c.vals });
    made.push(r);
    return r;
  });
  bVarSetRows(rows, made);
}
function bVarCountDown(name) {                  // 1, 2, 3 ↓
  const p = bVaryable(bWf()).find(x => x.name === name);
  if (!p) return;
  const vals = bVarCountUp(p, batch.rows), moved = batch.rows.filter((r, i) => !bSame(r.values[name], vals[i]));
  batch.rows.forEach((r, i) => { r.values[name] = vals[i]; });
  bVarSetRows(batch.rows, moved);
}
// A cell given several values, typed (a range) or pasted (lines): varied from now on, and a row
// for each. A range takes the row's place, each copy of it; pasted lines go down the table from it,
// with new rows copying the last.
function bVarSpreadAt(row, name, values) {
  bVarVary(name);
  const made = values.map((x, j) => { const r = j ? bVarNewRow(row.values) : row; r.values[name] = x; return r; });
  const rows = [...batch.rows];
  rows.splice(rows.indexOf(row), 1, ...made);
  bVarSetRows(rows, made);
}
function bVarPasteAt(row, name, lines) {
  bVarVary(name);
  const rows = [...batch.rows], at = rows.indexOf(row), moved = [];
  lines.forEach((x, j) => {
    let r = rows[at + j];
    if (!r) { r = bVarNewRow(rows[rows.length - 1].values); rows.push(r); }
    r.values[name] = x;
    moved.push(r);
  });
  bVarSetRows(rows, moved);
}
// A number cell done with (Enter, or leaving it): a range or a list becomes a row each. Drawing the
// rows takes the cell away, which can fire its change while this runs: that one is let go, as is a
// cell that no longer holds what its row does.
let bVarBusy = false;
function bVarCommit(el) {
  const row = bRow(el.dataset.row), p = bVaryable(bWf()).find(x => x.name === el.dataset.p);
  const s = row && p && bSame(row.values[p.name], el.value) && bVarSpread(p, el.value);
  if (!s || bVarBusy) return !!s;
  bVarBusy = true;
  try {
    if (s.why) { batch.footMsg = s.why; bRenderFoot(); }
    else if (s.values.length === 1) { row.values[p.name] = s.values[0]; bVarSetRows(batch.rows, [row]); }
    else bVarSpreadAt(row, p.name, s.values);
  } finally {
    bVarBusy = false;
  }
  return true;
}
function bVarInput() {                          // the input changed: the rows not sent yet take it
  const wf = bWf(), p = wf && bPrimary(wf), input = batch.v.input.trim();
  if (!p || !input) return;
  if (!bVaried(batch.link)) return bVarStart();
  const moved = batch.rows.filter(r => !r.job && !bSame(r.values[p.name], input));
  moved.forEach(r => { r.values[p.name] = input; r.version = bVarVersion(); });
  if (!moved.length) return;
  batchSave(); batchRender(); moved.forEach(bCheck);
}
// The input's Version, when it's a Version link: its code, shot, frames and status from ShotGrid.
function bVersionId(text) {
  const ids = [...String(text || "").matchAll(/(?:\/detail\/Version\/|#Version_)(\d+)/gi)].map(m => m[1]);
  return new Set(ids).size === 1 ? ids[0] : null;
}
function bVarCard() {
  const link = batch.v.input.trim(), id = bVersionId(link);
  if (batch.vcard?.link === link) return bRenderVCard();
  batch.vcard = id ? { link, loading: true } : null;
  bRenderVCard();
  if (!id) return;
  api("/api/v1/shotgrid/versions?ids=" + encodeURIComponent(id)).then(r => {
    if (batch.vcard?.link !== link) return;
    const version = r.rows?.[0]?.version || null;
    batch.vcard = { link, version, why: version ? "" : `There's no Version ${id} in ShotGrid.` };
    if (bVaried(batch.link)) batch.rows.forEach(row => { if (!row.job) row.version = bVarVersion(); });
    bRenderVCard(); bRenderRows();
  }).catch(err => {
    if (batch.vcard?.link !== link) return;
    batch.vcard = { link, why: err.message };
    bRenderVCard();
  });
}
function bRenderVCard() {
  const el = $("#vCard"), c = batch.vcard, v = c?.version;
  if (!el) return;
  el.hidden = !c;
  el.innerHTML = !c ? "" : c.loading ? '<span class="muted">Looking it up in ShotGrid…</span>'
    : !v ? `<span class="err">${esc(c.why)}</span>`
    : `<a href="${esc(v.url)}" target="_blank" rel="noopener"><b>${esc(v.code)}</b></a>
       <span class="help">${esc([v.show, v.shot || v.entity, bVarFrames(v), v.status].filter(Boolean).join(" · "))}</span>`;
}
function bVarFrames(v) {
  return v.frames ? (v.first != null ? `frames ${v.first}-${v.last}` : "frames") : v.movie ? "movie" : "";
}
function bRenderVary() {                        // the fields varied, each with its ×, and the ones that could be
  const el = $("#vChips"), wf = bWf();
  if (!el) return;
  if (document.activeElement !== $("#vInput")) $("#vInput").value = batch.v.input;
  const fields = bVarFields(wf, batch.v), others = bVaryable(wf).filter(p => !fields.includes(p));
  el.innerHTML = fields.map(p => {
    const label = esc(p.label || p.name);
    return `<span class="vval" title="${esc(bVarKind(p))}"><span class="vtext">${label}</span>`
      + `<button type="button" data-vstop="${esc(p.name)}" aria-label="Stop varying ${label}"`
      + ` title="Stop varying ${label}">×</button></span>`;
  }).join("") + `<select id="vMore" aria-label="Vary another field" ${others.length ? "" : "disabled"}>
      <option value="">${wf ? "+ Vary another field" : "Pick a workflow first"}</option>`
    + others.map(p => `<option value="${esc(p.name)}">${esc(p.label || p.name)}</option>`).join("") + "</select>";
}
function bRenderVTools() {                      // under the table: add a row, every combination, clear
  const el = $("#vTools"), wf = bWf();
  if (!el) return;
  el.hidden = batch.src !== "variations" || !wf;
  if (el.hidden) return;
  const own = bVaried(batch.link), e = own ? bVarEvery(wf, batch.v, batch.rows) : { n: 0, formula: "", combos: [] };
  const full = own && batch.rows.length >= BATCH_VARY_MAX, noInput = !own && !batch.v.input.trim();
  const every = !batch.v.vary.length || !e.formula ? "vary a field first"
    : `${e.formula} = ${e.n} row${e.n === 1 ? "" : "s"}`;
  const everyWhy = !own ? "Give the input first"
    : e.n > BATCH_VARY_MAX ? `That would be ${e.n} rows: ${BATCH_VARY_MAX} at most`
    : e.done ? "The rows are every combination already"
    : "A row for each mix of the values in the gold columns; the rows there already keep their other cells";
  const addWhy = full ? `${BATCH_VARY_MAX} rows at most` : noInput ? "Give the input first"
    : own ? "A copy of the last row" : "One row: the input above, the fill row's values (the table there now goes)";
  el.innerHTML = `<button type="button" class="small" id="vAdd" ${full || noInput ? "disabled" : ""}
      title="${esc(addWhy)}">+ Add a row</button>
    <button type="button" class="small" id="vEvery" ${own && e.combos.length && !e.done ? "" : "disabled"}
      title="${esc(everyWhy)}">Every combination · ${esc(every)}</button>
    <span class="help">Type a range in a number cell (<span class="mono">1 to 8</span> or
      <span class="mono">0.5 to 2 step 0.5</span>) or paste a column of lines from a spreadsheet into a cell: a row for
      each, the rest of the row copied. Every combination makes a row for each mix of the values already in the gold
      columns. Up to ${BATCH_VARY_MAX} rows.</span>
    <button type="button" class="small" id="vClear"
      title="Start again from one row: the input above, the fill row's values">Clear</button>`;
}
function bindVary() {
  const panel = $("#srcVary");
  if (!panel || panel.dataset.bound) return;
  panel.dataset.bound = "1";
  let timer = 0;
  $("#vInput").addEventListener("input", e => {
    batch.v.input = e.target.value; batchSave();
    clearTimeout(timer);
    timer = setTimeout(() => { bVarCard(); bVarInput(); }, 500);
  });
  panel.addEventListener("change", e => {
    if (e.target.id !== "vMore" || !e.target.value) return;
    const name = e.target.value;
    bVarVary(name);
    if (!bVaried(batch.link) && batch.v.input.trim()) bVarStart();
    batchSave(); bRenderVary(); bVarRelabel(); batchRender();
  });
  panel.addEventListener("click", e => {
    const b = e.target.closest("[data-vstop]");
    if (!b) return;
    if (bVaried(batch.link)) bVarStop(b.dataset.vstop);
    else batch.v.vary = batch.v.vary.filter(x => x !== b.dataset.vstop);
    batchSave(); bRenderVary(); batchRender();
  });
  $("#vTools").addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b || b.disabled) return;
    if (b.id === "vAdd") bVarAddRow();
    else if (b.id === "vEvery") bVarAll();
    else if (b.id === "vClear") {               // one row from the fill again, or none until there's an input
      const wf = bWf();
      if (!wf) return;
      if (!batch.v.input.trim()) { batch.rows = []; batch.link = ""; batchSave(); batchRender(); return; }
      const row = bVarFirstRow(wf);
      bVarSetRows([row], [row]);
    }
  });
}

// ------------------------------------------------------------- checking the rows
function bParams(wf, row) {                     // as the Submit form sends them
  const params = {};
  for (const p of wf.params) {
    let v = row.values[p.name];
    if (p.type === "bool") v = !!v;
    // A number as text (Variations' cells take ranges) stays text when it isn't one: the farm says why.
    else if (bVarNumber(p) && v !== "" && v != null && Number.isFinite(Number(v))) v = Number(v);
    if (v !== "" && v != null) params[p.name] = v;
  }
  return params;
}
const bProblem = row => row.error || (row.plan?.publish?.why ? `Publish: ${row.plan.publish.why}` : "")
  || (row.values.$publish && bByGraph(row) && bGraphWhy() ? `Publish: ${bGraphWhy()}` : "");
const bReady = row => !!row.plan && !bProblem(row) && !row.checking;
function bCheck(row) {
  row.gen += 1; row.checking = true;
  if (!batch.queue.includes(row)) batch.queue.push(row);
  bPump();
}
function bCheckSoon(row) {                      // after typing: once it stops for a moment
  clearTimeout(batch.timers.get(row.key));
  batch.timers.set(row.key, setTimeout(() => bCheck(row), 600));
}
function bPump() {
  while (batch.running < BATCH_CHECKS && batch.queue.length) {
    const row = batch.queue.shift(), gen = row.gen, wf = bWf();
    if (!wf || !batch.rows.includes(row)) continue;
    batch.running += 1;
    const body = { workflow: wf.name, params: bParams(wf, row), publish: bPublish(row) }, road = bByGraph(row);
    let again = false;
    api("/api/v1/plan", { method: "POST", body: JSON.stringify(body) })
      .then(plan => {
        if (gen !== row.gen) return;
        row.plan = plan; row.error = null;
        // The plan said which show a typed path is in, and so who publishes it: the publish it was checked with
        // was the other road's. Checked once more, with the outputs and the template the graph's road asks.
        again = !!row.values.$publish && bByGraph(row) !== road;
      })
      .catch(err => { if (gen === row.gen) { row.plan = null; row.error = err.message; } })
      .finally(() => {
        batch.running -= 1;
        if (gen === row.gen) {
          row.checking = false;
          if (row.firstCheck && !row.touched) row.ticked = !bProblem(row);   // a row that can't run starts unticked
          row.firstCheck = false;
          batchSave();
          if (again) { bRenderPub(); bCheck(row); }
        }
        bRenderRows(); bPump(); bMaybeSend();
      });
  }
  bRenderFoot();
}

// ------------------------------------------------------------- sending
async function bSend(rows) {
  const wf = bWf();
  if (!wf || !rows.length || batch.sending) return;
  if (!state.auth && !$("#user").value.trim()) {
    batch.footMsg = "Enter your user name (top right) first."; bRenderFoot(); return;
  }
  const pubN = rows.filter(r => bPublish(r)).length;
  if (rows.length > BATCH_ASK_OVER && !confirm(`Submit ${rows.length} jobs of ${wf.label} to the farm?`
      + (pubN ? `\n${pubN === rows.length ? "All publish" : pubN + " publish"} when done.` : "")))
    return;
  batch.footMsg = "";
  batch.sending = { done: 0, of: rows.length, stop: false };
  bRenderRows(); bRenderFoot();
  for (const row of rows) {                     // one at a time, in the table's order
    if (batch.sending.stop) { bLog("", `Stopped: ${rows.length - batch.sending.done} not sent.`, "warn"); break; }
    const shot = row.vals ? bVarName(row) : row.version?.shot || row.plan?.shot || "";
    try {
      const body = { workflow: wf.name, params: bParams(wf, row), name: row.vals ? bVarName(row) : null };
      const pub = bPublish(row);
      if (pub) body.publish = pub;
      const job = await api("/api/v1/jobs", { method: "POST", body: JSON.stringify(body) });
      upsert(job);
      row.job = { id: job.id, short_id: job.short_id, version: job.info?.version || null, at: Date.now() / 1000 };
      row.ticked = false; row.touched = true; row.error = null;
      bCheck(row);                              // its Writes: the version after the one just taken
      const pr = job.info?.publish_request;
      bLog(shot, `job ${job.short_id} queued → ${bTail(job.info?.output_dir_posix || job.info?.output_dir)}/ ${bVer(job.info?.version)}`
        + (pr ? `, publishes when done (${[pr.step, pr.road === "graph" ? "the farm's publish graph" : tplLabel(pr.template || "", wf.name),
                                          pr.dispatch_template ? `then ${dispatchName(pr.dispatch_template)}` : ""].filter(Boolean).join(" · ")}${pr.dry_run ? ", dry run" : ""})` : ""),
        "ok", job.id);
    } catch (err) {
      row.error = err.message;                  // stays ticked, says why
      bLog(shot, `refused: ${err.message}`, "err");
    }
    batch.sending.done += 1;
    batchSave(); bRenderRows(); bRenderFoot();
  }
  batch.sending = null;
  bRenderRows(); bRenderFoot();
  scheduleRender();
}
function bLog(shot, text, cls = "", job = null) {
  batch.log.unshift({ t: Date.now() / 1000, shot, text, cls, job });
  batch.log.length = Math.min(batch.log.length, BATCH_LOG);
  batchSave(); bRenderLog();
}

// ------------------------------------------------------------- the table
function bCell(p, value, attrs, title = "") {
  if (p.type === "bool") return `<input type="checkbox" ${value ? "checked" : ""} ${p.locked ? "disabled" : ""} ${attrs}>`;
  if (p.type === "choice")
    return `<select ${attrs}>${(p.choices || []).map(c => `<option value="${esc(c)}" ${String(c) === String(value) ? "selected" : ""}>${esc(p.labels?.[c] ?? c)}</option>`).join("")}</select>`;
  if (p.type === "int" || p.type === "float")
    return `<input type="number" value="${esc(value)}" step="${p.multiple_of || (p.type === "int" ? 1 : "any")}" ${p.min != null ? `min="${p.min}"` : ""} ${p.max != null ? `max="${p.max}"` : ""} ${attrs}>`;
  const kind = p.type === "sequence" || p.type === "output_folder" ? "path" : p.type === "text" ? "text" : "word";
  return `<input class="mono b-${kind}" value="${esc(value)}" title="${esc(title || value)}" ${p.placeholder ? `placeholder="${esc(p.placeholder)}"` : ""} ${attrs}>`;
}
const bSame = (a, b) => String(a ?? "") === String(b ?? "");
// What a cell is compared with to outline it as changed: the row's own value for a field it varies, else the fill's.
const bBase = (row, name) => row.vals && name in row.vals ? row.vals[name] : batch.fill[name];

function bWrites(row, groups) {
  const r = row.plan;
  if (!r) return "";
  const dir = r.output_dir_posix || r.output_dir || "";
  const v = bVer(r.version), n = groups.get(`${dir}|${r.version}`) || 1;
  const files = r.last_file && r.last_file !== r.first_file ? `${r.first_file} … ${r.last_file}` : r.first_file || "";
  const title = `${dir}/\n${files}` + (n > 1 ? `\n${n} rows go into this folder: they take ${v} and the next versions, in the order they're sent.` : "");
  return `<span class="mono" title="${esc(title)}">${esc(bTail(dir))}/ ${esc(v)}${n > 1 ? "+" : ""}</span>`;
}
function bJob(row) {                            // a sent row: its job, live
  if (!row.job) return "";
  const j = state.jobs.get(row.job.id), status = j?.status || "queued";
  const pct = j && ["running", "postprocessing"].includes(status) ? ` ${Math.round((j.progress || 0) * 100)}%` : "";
  return `<div class="b-job">sent <span class="badge s-${esc(status)}">${esc(status)}</span>${pct}
    <a href="#" data-showjob="${esc(row.job.id)}" title="Open it in the queue">${esc(row.job.short_id)}</a>${row.job.version ? ` <span class="muted">${bVer(row.job.version)}</span>` : ""}${j ? pubMark(j) : ""}
    ${status === "failed" && j?.error ? `<span class="err">${esc(j.error)}</span>` : ""}</div>`;
}
function bState(row) {
  const problem = bProblem(row), same = batch.same?.[batch.rows.indexOf(row)] ?? -1;
  let s = "";
  if (row.checking && !row.plan && !row.error) s = '<span class="muted">checking…</span>';
  else if (problem) s = `<span class="err">${esc(problem)}</span>`;
  else if (row.plan) {
    const notes = row.plan.notes || [], pr = row.plan.publish?.request;
    s = `<span class="ok">ready</span>${row.checking ? ' <span class="muted">…</span>' : ""}`
      + (pr ? ` <span class="muted" title="Publishes when done">→ ${esc([pr.show, pr.shot, pr.step].join(" · "))}${pr.dry_run ? " (dry run)" : ""}</span>` : "")
      + (notes.length ? ` <span class="warn" title="${esc(notes.join("\n"))}">⚠ ${esc(notes[0])}</span>` : "");
  }
  if (same >= 0) s += ` <span class="warn" title="Both would run the same job">· same values as row ${same + 1}</span>`;
  if (bReady(row) && !batch.sending)
    s += ` <button class="small" type="button" data-send="${esc(row.key)}" title="Submit this row now">${row.job ? "Submit again" : "Submit"}</button>`;
  // In a box of its own width (decision 0256): a long message (a Version's whole code) wraps
  // instead of widening the column.
  return `<div class="b-statebox">${s}${bJob(row)}</div>`;
}
// The table's columns in the order shown: Variations' varied ones first.
function bShownCols(wf, varied) {
  const cols = bCols(wf);
  if (!varied) return cols;
  const first = bVarFields(wf, batch.v);
  return [...first, ...cols.filter(p => !first.includes(p))];
}
function bRowHtml(wf, row, i, groups, varied = null) {
  const v = row.version || {}, primary = bPrimary(wf);
  const frames = v.frames ? (v.first != null ? `${v.first}-${v.last}` : "all") : v.movie ? "movie" : "—";
  const cells = bShownCols(wf, varied).map(p => {
    const val = row.values[p.name] ?? "";
    if (varied && p.name === primary.name)            // Variations: the input above, the same for every row
      return `<td><span class="muted mono b-same" title="${esc(val)}">${row.version ? "same Version" : "same input"}</span></td>`;
    const changed = p.name !== primary.name && !bSame(val, bBase(row, p.name));
    const cls = [changed && "b-changed", p.name.startsWith("$") && "b-pub", varied?.has(p.name) && "b-vary"].filter(Boolean).join(" ");
    // Variations: a number cell takes a range or a list as text; a publish is described by its variation.
    const shown = !varied ? p : bVarNumber(p) ? { ...p, type: "string" }
      : p.name === "$description" ? { ...p, placeholder: row.label || p.placeholder } : p;
    const more = varied && bVarNumber(p) ? ' inputmode="decimal" autocomplete="off"' : "";
    return `<td class="${cls}">${bCell(shown, val, `data-row="${esc(row.key)}" data-p="${esc(p.name)}"${more}`)}</td>`;
  }).join("");
  const name = varied ? bVarName(row) : v.shot || v.entity || "";
  const k = esc(row.key);
  const acts = !varied ? "" : `<button class="b-rowact" type="button" data-vcopy="${k}" title="Copy this row below it"
      aria-label="Copy row ${i + 1}">⧉</button><button class="b-rowact" type="button" data-vdrop="${k}"
      title="Take this row out" aria-label="Take out row ${i + 1}">×</button>`;
  const named = varied ? `class="b-vname" title="${esc(name)}"` : "";
  return `<tr data-key="${k}" class="${row.ticked || row.job ? "" : "b-off"}">
    <td class="b-stick"><div class="b-shotcell"><label class="b-shot">
      <input type="checkbox" data-tick="${k}" ${row.ticked ? "checked" : ""}>
      <span class="muted b-num">${i + 1}</span><b ${named}>${esc(name)}</b></label>${acts}</div></td>
    ${varied ? "" : `<td class="b-ver">${v.url ? `<a href="${esc(v.url)}" target="_blank" rel="noopener" title="${esc((v.status ? "status " + v.status + "\n" : "") + (v.frames || v.movie || ""))}">${esc(v.code || "")}</a>` : ""}</td>
    <td class="mono">${esc(frames)}</td>`}
    ${cells}
    <td>${bWrites(row, groups)}</td>
    <td class="b-state b-end">${bState(row)}</td></tr>`;
}
function bGroups() {                            // ticked rows going into the same folder at the same version
  const g = new Map();
  for (const r of batch.rows) if (r.ticked && r.plan) {
    const k = `${r.plan.output_dir_posix || r.plan.output_dir}|${r.plan.version}`;
    g.set(k, (g.get(k) || 0) + 1);
  }
  return g;
}
// "When each job is done", under the workflow on every source: Publish for the ticked rows, as the
// fill row sets it, and the step, template and dry run of every row's publish; or why the
// workflow can't publish (decision 0215). Where the farm's own publish graph publishes (decision
// 0322), publish.js's fields are between them: the outputs on one line (Choose… opens their ticks
// and names) and Dispatch template, one for every job of the batch. They are drawn once and kept
// while the rest is redrawn around them.
function bRenderPub() {
  const el = $("#bPub"), wf = bWf();
  if (!el || el.contains(document.activeElement)) return;
  const o = wf && batch.pub[wf.name], f = batch.fill;
  const head = '<span class="lbl">When each job is done</span>';
  const plain = html => { el.innerHTML = html; delete pgForms.bq_; batch.pgFor = null; };
  el.hidden = !wf;
  if (!wf) { plain(""); return; }
  if (!o) {
    plain(`${head}<span class="help">Asking the farm whether ${esc(wf.label)} can be published…</span>`);
    return;
  }
  if (o.why || !wf.publish) {
    const why = o.why || `${wf.label} isn't published by the farm.`;
    plain(`${head}<span class="help">Not published: ${esc(why)}</span>`);
    return;
  }
  const on = !!f.$publish, varied = bVaried(batch.link) && batch.src === "variations";
  const opt = (list, cur, label = x => x) => list.map(x =>
    `<option value="${esc(x)}" ${x === cur ? "selected" : ""}>${esc(label(x))}</option>`).join("");
  const tpl = k => (o.labels || {})[k] || tplLabel(k, wf.name);
  const desc = varied ? `Empty = the row's variation, e.g. ${batch.rows[0]?.label || "seed 2 · prompt 1"}`
    : o.description || "";
  // Which road the rows take: the graph's by a row's show, a Nuke template's for the others.
  const rows = batch.rows, byGraph = rows.filter(bByGraph).length, block = pgByGraph(o, bPgEntity().show);
  const other = rows.length - byGraph;
  const dry = o.dry_run ? "publish.dry_run is on in the manager's config"
    : block ? "The pipeline checks every file and name on a blade: nothing is published and no template is dispatched"
    : "Daiquiri checks it, nothing goes to Tractor";
  const one = f.$where === "one";
  if (!$("#bPubTop"))                // the parts redrawn each time, around publish.js's, which keep what was set
    el.innerHTML = `<div class="bpubpart" id="bPubTop"></div><div class="help bpubwide" id="bq_road"></div>
      ${pgOutputsSlot("bq_")}${pgDispatchSlot("bq_")}<div class="bpubpart" id="bPubEnd"></div>`;
  $("#bPubTop").innerHTML = `<div class="bpubon">${head}<label class="check flat">
      <input type="checkbox" data-pub="$publish" ${on ? "checked" : ""}> Publish when done</label></div>`
    + (!on ? "" : `<div class="bpubwhere" role="radiogroup" aria-label="Publish to">
        <label class="check flat"><input type="radio" name="bWhere" data-pub="$where" value="own" ${one ? "" : "checked"}>
          Publish each to its Version's own asset or shot</label>
        <label class="check flat"><input type="radio" name="bWhere" data-pub="$where" value="one" ${one ? "checked" : ""}>
          Publish all of them to one</label></div>`
      + (one ? `<div class="bpubto">${destFields("bp_", { show: f.$toShow || "", shot: f.$to || "", kind: f.$toKind || "" })}</div>` : "")
      + `<label class="field">Step<select id="bq_step" data-pub="$step">${opt(o.steps, f.$step)}</select></label>
      <label class="field" id="bq_tplRow">Nuke template<select data-pub="$template">${opt(o.templates, f.$template, tpl)}</select>
      </label>
      <label class="field bpubdesc">Description<input data-pub="$description" value="${esc(f.$description || "")}"
        placeholder="${esc(desc)}" maxlength="500" autocomplete="off"></label>`);
  $("#bPubEnd").innerHTML = (!on ? "" : `<label class="check flat" title="${esc(dry)}">
        <input type="checkbox" data-pub="$dry" ${f.$dry ? "checked" : ""} ${o.dry_run ? "disabled" : ""}>
        Dry run</label>`)
    + `<span class="help">${on ? (block ? "Published to " : "A Nuke template rendered with the frames on Tractor (Daiquiri), to ")
                                 + (one ? "the one picked above. " : "each row's own asset or shot (its Version's, else its input path's). ")
                                 + (block && other ? `${other} row${other === 1 ? " is" : "s are"} in a show the farm's graph doesn't publish to: `
                                   + `a Nuke template publishes ${other === 1 ? "it" : "those"}, and no template is dispatched after ${other === 1 ? "it" : "them"}. ` : "")
                               : "Publishing can also be ticked row by row in the table. "}
      Publish and Description are set here for the ticked rows, as the fill row sets them; a row can still differ in
      the table.</span>`;
  if (on && one) {                 // the one they all go to: kept in the fill, every publishing row checked again
    wireShotGrid("bp_");
    const keep = () => {
      const d = destValues("bp_");
      if (d.show === (f.$toShow || null) && d.shot === (f.$to || null) && d.kind === (f.$toKind || null)) return;
      Object.assign(batch.fill, { $toShow: d.show || "", $to: d.shot || "", $toKind: d.kind || "" });
      batch.fillSet.$to = true;
      batchSave();
      batch.rows.filter(r => r.values.$publish).forEach(bCheckSoon);
      pgRoad("bq_");               // another entity: its own templates
    };
    for (const id of ["bp_show", "bp_shot"]) { $("#" + id).addEventListener("change", keep); $("#" + id).addEventListener("blur", keep); }
  }
  // publish.js's fields, wired once for the workflow's options, then shown as the rows' road says.
  if (batch.pgFor !== o) {
    batch.pgFor = o; batch.pgKey = undefined;
    batch.pgAsk = JSON.stringify([f.$outputs || null, (f.$dispatchOn && f.$dispatch) || null, !!f.$daily]);
    pgWire("bq_", o, { entity: bPgEntity, levels: bPgLevels, enabled: bAnyPublish, compact: true,
                       outputs: f.$outputs || null, want: f.$dispatch || {}, on: !!f.$dispatchOn && !!f.$dispatch,
                       daily: !!f.$daily,
                       changed: bPgChanged,
                       tick: "after each publish, as Batchquiri does: one graph, step, variant and set of options "
                           + "for every job of the batch" });
  } else pgRoad("bq_", true);
  const any = bAnyPublish();       // ticked here, or row by row in the table
  $("#bq_road").hidden = !any || !o.graph;
  if (!any) $("#bq_outs").hidden = $("#bq_daily").hidden = $("#bq_dsp").hidden = true;
  const row = $("#bq_tplRow");     // rows in a show the graph doesn't publish to still need their Nuke template
  if (row && rows.length && other) row.hidden = false;
}
function batchRender() {
  const wf = bWf(), pl = batch.playlist, sg = batch.sg;
  const sgWhy = sg && sg.set_up === false ? sg.why : "";
  const picked = bPicked(batch.link), queried = bQueried(batch.link), missing = pl?.missing || [];
  bRenderPub();
  bRenderVTools();
  $("#plInfo").innerHTML = batch.loading ? `<span class="muted">${queried ? "Searching ShotGrid…" : `Loading ${picked ? "the Versions" : "the playlist"} from ShotGrid…`}</span>`
    : batch.why ? `<span class="err">${esc(batch.why)}</span>`
    : sgWhy ? `<span class="warn">${esc(sgWhy)}</span>`
    : pl ? (pl.url ? `<a href="${esc(pl.url)}" target="_blank" rel="noopener">${esc(pl.code)}</a> · ${batch.rows.length} Version${batch.rows.length === 1 ? "" : "s"}`
                   : `<b ${pl.query ? `title="${esc(bQDescribe(pl.query))}"` : ""}>${esc(pl.code)}</b>`)
      + (pl.show && !queried ? ` · show <code>${esc(pl.show)}</code>` : "")
      + (missing.length ? ` · <span class="warn" title="${esc(missing.join(", "))}">${missing.length} not in ShotGrid</span>` : "")
      + (pl.notes?.length ? ` · <span class="warn">${esc(pl.notes.join(" "))}</span>` : "")
      + ` <button class="small" type="button" id="plReload" title="${queried ? "Search ShotGrid again" : `Load ${picked ? "these Versions" : "the playlist"} from ShotGrid again`} (keeps your edits)">↻</button>`
    : "";
  if ($("#plReload")) $("#plReload").onclick = () => batchLoadPlaylist(batch.link);
  const t = $("#batchTable");
  if (!wf || !batch.rows.length) {
    const what = wf ? `<b>${esc(wf.label)}</b>` : "the workflow";
    t.innerHTML = `<tbody><tr><td class="empty">${batch.src === "variations"
      ? `Give the input above: a table of ${what} starts with one row, the fill row's values. Pick the fields to vary,
         then write each row's values, or let a range, pasted lines or Every combination make the rows: one row is one
         job, checked as the Submit form checks one.`
      : batch.src === "query"
      ? `Pick a show, narrow it down (sequences, shots, name, status, step…), then Search: each Version found becomes a row of ${what},
         its link the input, checked as the Submit form checks one job.`
      : `Paste a ShotGrid Playlist link and Load: each of its Versions becomes a row of ${what}, its link the input,
         checked as the Submit form checks one job.`}
      Change any cell, or a whole column with the fill cell under its header, then Submit the ticked rows.
      ${batch.src !== "playlist" ? "" : '<span class="muted">Versions picked in ShotGrid come here too: its right-click on several, or Version links pasted above.</span>'}</td></tr></tbody>`;
    bRenderFoot();
    return;
  }
  const primary = bPrimary(wf), all = batch.rows.every(r => r.ticked);
  const varied = bVaried(batch.link) ? new Set(bVarFields(wf, batch.v).map(p => p.name)) : null;
  const cols = bShownCols(wf, varied);
  batch.same = varied ? bVarSame(wf, batch.rows) : null;
  const cls = p => [p.name.startsWith("$") && "b-pub", varied?.has(p.name) && "b-vary"].filter(Boolean).join(" ");
  const head = cols.map(p => `<th class="${cls(p)}" title="${esc(p.help || "")}">${esc(p.label || p.name)}${p.required ? " *" : ""}</th>`).join("");
  const fills = cols.map(p => p.name === primary.name
    ? `<td class="muted b-fillnote">${varied ? "the input above" : "each row's Version"}</td>`
    : varied?.has(p.name) ? (p.type === "int"
      ? `<td class="b-vary"><button class="small" type="button" data-vcount="${esc(p.name)}"
           title="${esc(`Number the rows down from the first: ${bVarWord(p)} ${batch.rows[0]?.values[p.name] || 1}`)},
           then the next…">1, 2, 3 ↓</button></td>`
      : '<td class="muted b-fillnote b-vary">each row its own</td>')
    : `<td class="${cls(p)}">${bCell(varied && p.name === "$description"
        ? { ...p, placeholder: "each row's variation" } : p,
        batch.fill[p.name] ?? "", `data-fill="${esc(p.name)}"`, "Fill: sets this for every ticked row")}</td>`)
    .join("");
  const groups = bGroups();
  t.innerHTML = `<thead><tr><th class="b-stick"><label class="b-shot"><input type="checkbox" id="bAll" ${all ? "checked" : ""} title="Tick or untick every row"> ${varied ? "Variation" : "Shot"}</label></th>
      ${varied ? "" : "<th>Version</th><th>Frames</th>"}${head}<th>Writes</th><th class="b-end">State</th></tr>
    <tr class="b-fill"><td class="b-stick muted">fill ↓</td>${varied ? "" : "<td></td><td></td>"}${fills}<td></td><td class="b-end"></td></tr></thead>
    <tbody>${batch.rows.map((r, i) => bRowHtml(wf, r, i, groups, varied)).join("")}</tbody>`;
  // The inputs' links all start alike (https://<site>/detail/Version/…): show their ends.
  t.querySelectorAll(`input[data-p="${CSS.escape(primary.name)}"]`).forEach(el => { el.scrollLeft = el.scrollWidth; });
  bRenderFoot();
}
function bRenderRows() {                        // the rows' state only (checks, jobs), keeping focus and typing
  const wf = bWf(), body = $("#batchTable tbody");
  if (!wf || !body || !batch.rows.length || !body.querySelector("tr[data-key]")) return batchRender();
  const groups = bGroups(), active = document.activeElement;
  batch.same = bVaried(batch.link) ? bVarSame(wf, batch.rows) : null;
  batch.rows.forEach(r => {
    const tr = body.querySelector(`tr[data-key="${CSS.escape(r.key)}"]`);
    if (!tr) return;
    tr.className = r.ticked || r.job ? "" : "b-off";
    tr.children[tr.children.length - 2].innerHTML = bWrites(r, groups);
    if (!tr.lastElementChild.contains(active)) tr.lastElementChild.innerHTML = bState(r);
    if (!tr.contains(active)) tr.querySelector("[data-tick]").checked = r.ticked;
    // A variation's name: its shot once the check knows it, its values as they're typed.
    const name = tr.querySelector(".b-vname");
    if (name && name.textContent !== bVarName(r)) { name.textContent = bVarName(r); name.title = bVarName(r); }
    const desc = tr.querySelector('input[data-p="$description"]');
    if (desc && r.vals && r.label) desc.placeholder = r.label;
  });
  const all = $("#bAll");
  if (all) all.checked = batch.rows.every(r => r.ticked);
  bRenderVTools();
  bRenderFoot();
}
function bRenderFoot() {
  const rows = batch.rows, ticked = rows.filter(r => r.ticked), wf = bWf();
  const ready = ticked.filter(bReady), bad = ticked.filter(r => bProblem(r)).length;
  const checking = rows.filter(r => r.checking).length, sent = rows.filter(r => r.job).length;
  const o = wf && batch.pub[wf.name], s = batch.sending, pub = ready.filter(r => bPublish(r)).length;
  if (!rows.length) {
    $("#batchFoot").innerHTML = batch.footMsg ? `<span class="err">${esc(batch.footMsg)}</span>` : "";
    return;
  }
  $("#batchFoot").innerHTML = s
    ? `<span>Sending ${s.done + 1 > s.of ? s.of : s.done + 1} of ${s.of}…</span><span class="spacer"></span>
       <button type="button" id="bStop" title="Send no more rows (the ones sent stay queued)">Stop</button>`
    : `<span>${ready.length} of ${ticked.length} ticked row${ticked.length === 1 ? "" : "s"} ready`
      + (bad ? ` · <span class="err">${bad} can't run</span>` : "") + (checking ? ` · <span class="muted">checking ${checking}…</span>` : "")
      + (sent ? ` · <span class="muted">${sent} sent</span>` : "")
      + (ready.length && bVaried(batch.link) ? ` · <span class="muted">each a job named after its variation, e.g. “${esc(bVarName(ready[0]))}”</span>` : "")
      + (pub ? ` · <span class="muted">${pub === ready.length ? "all" : pub} publish when done`
               + `${batch.fill.$dry ? " (dry run)" : ""}</span>` : "")
      + `</span>`
      + (o?.why && wf.publish ? ` <span class="muted" title="${esc(o.why)}">· no publishing: ${esc(o.why)}</span>` : "")
      + `<span class="spacer"></span>${batch.footMsg ? `<span class="err">${esc(batch.footMsg)}</span>` : ""}`
      + `<button class="primary" type="button" id="bSendAll" ${ready.length && !checking ? "" : "disabled"}
          title="${checking ? "Wait for the checks to finish" : "Submit the ticked ready rows, one job each, in this order"}">Submit ${ready.length} job${ready.length === 1 ? "" : "s"}</button>`;
  if ($("#bStop")) $("#bStop").onclick = () => { if (batch.sending) batch.sending.stop = true; };
  if ($("#bSendAll")) $("#bSendAll").onclick = () => bSend(batch.rows.filter(r => r.ticked && bReady(r)));
}
function bRenderLog() {
  const el = $("#batchLog");
  if (!el) return;
  const time = t => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  el.innerHTML = !batch.log.length ? "" : `<div class="b-loghead"><b>Log</b><span class="spacer"></span>
      <button class="small" type="button" id="bLogClear" title="Empty the log (the jobs stay)">Clear</button></div>`
    + batch.log.map(l => `<div class="b-logline"><span class="muted mono">${esc(time(l.t))}</span> <b>${esc(l.shot || "")}</b>
        <span class="${esc(l.cls || "")}">${esc(l.text)}</span>${l.job ? ` <a href="#" data-showjob="${esc(l.job)}">open</a>` : ""}</div>`).join("");
  if ($("#bLogClear")) $("#bLogClear").onclick = () => { batch.log = []; batchSave(); bRenderLog(); };
}

// A fill value set, by the fill row or "When each job is done": the column for every ticked row
// (not a field a variation varies); the step, template and dry run, read from the fill by every
// row's publish, check every row that publishes again.
function bFillSet(name, v) {
  batch.fill[name] = v; batch.fillSet[name] = true;
  const own = bPubCols(bWf()).some(c => c.name === name) || !name.startsWith("$");
  const hit = own ? batch.rows.filter(r => r.ticked && !(r.vals && name in r.vals))
    : batch.rows.filter(r => r.values.$publish);
  if (own) hit.forEach(r => { r.values[name] = v; });
  batchSave(); batchRender(); hit.forEach(bCheck);
}
function bindPub() {
  const el = $("#bPub");
  if (!el || el.dataset.bound) return;
  el.dataset.bound = "1";
  el.addEventListener("change", e => {
    const name = e.target.dataset?.pub;
    if (!name || !bWf()) return;
    bFillSet(name, e.target.type === "checkbox" ? e.target.checked : e.target.value);
    if (e.target.type === "checkbox" || e.target.type === "radio") { e.target.blur(); bRenderPub(); }
    if (name === "$step") pgDrawOutputs("bq_");          // the outputs' names follow the step
  });
}
function bindTable() {
  const t = $("#batchTable");
  if (t.dataset.bound) return;
  t.dataset.bound = "1";
  bindPub();
  const val = el => el.type === "checkbox" ? el.checked : el.value;
  const changed = (el, row) => el.closest("td").classList.toggle("b-changed", !bSame(row.values[el.dataset.p], bBase(row, el.dataset.p)));
  const typed = el => bVaried(batch.link) && el.dataset.row && el.tagName === "INPUT" && el.type !== "checkbox";
  t.addEventListener("input", e => {
    const el = e.target;
    if (el.dataset.row && el.type !== "checkbox") {        // a cell: this row only
      const row = bRow(el.dataset.row);
      row.values[el.dataset.p] = val(el);
      el.title = el.value;
      if (row.vals) { bVarRelabel(); bRenderRows(); }      // its variation's name as it's typed
      changed(el, row);
      batchSave(); bCheckSoon(row);
    }
  });
  t.addEventListener("keydown", e => {                      // Variations: a range typed, Enter makes its rows
    if (e.key === "Enter" && typed(e.target) && bVarCommit(e.target)) e.preventDefault();
  });
  t.addEventListener("paste", e => {                        // Variations: lines pasted, a row each
    const el = e.target, lines = typed(el) && bVarLines(e.clipboardData?.getData("text"));
    if (!lines) return;
    e.preventDefault();
    bVarPasteAt(bRow(el.dataset.row), el.dataset.p, lines);
  });
  t.addEventListener("change", e => {
    const el = e.target;
    if (el.id === "bAll") {
      batch.rows.forEach(r => { r.ticked = el.checked; r.touched = true; });
      batchSave(); batchRender(); return;
    }
    if (el.dataset.tick) {
      const row = bRow(el.dataset.tick);
      row.ticked = el.checked; row.touched = true;
      batchSave(); bRenderRows(); return;
    }
    if (typed(el) && bVarCommit(el)) return;
    if (el.dataset.row && (el.type === "checkbox" || el.tagName === "SELECT")) {
      const row = bRow(el.dataset.row);
      row.values[el.dataset.p] = val(el);
      if (row.vals) bVarRelabel();
      changed(el, row);
      batchSave(); bCheck(row); bRenderRows(); return;
    }
    if (el.dataset.fill && bWf()) bFillSet(el.dataset.fill, val(el));   // the column, for every ticked row
  });
  const clicks = e => {
    const a = e.target.closest("[data-showjob], [data-send], [data-vcopy], [data-vdrop], [data-vcount]");
    if (!a) return;
    e.preventDefault();
    if (a.dataset.send) { const row = bRow(a.dataset.send); if (row) bSend([row]); return; }
    if (a.dataset.vcopy) { const row = bRow(a.dataset.vcopy); if (row) bVarCopyRow(row); return; }
    if (a.dataset.vdrop) { bVarSetRows(batch.rows.filter(r => r.key !== a.dataset.vdrop)); return; }
    if (a.dataset.vcount) { bVarCountDown(a.dataset.vcount); return; }
    state.open.add(a.dataset.showjob); showTab("queue"); render();
  };
  t.addEventListener("click", clicks);
  $("#batchLog").addEventListener("click", clicks);
}
