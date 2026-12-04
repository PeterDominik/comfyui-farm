// Batch Submit (README, Batch Submit): many jobs from one table, one workflow per table.
//
// A source fills the rows, each ShotGrid Version a row with its link as the input: a
// Playlist, Versions picked in ShotGrid (its right-click on a selection, Version links
// pasted or dropped), or a ShotGrid query (a show's Versions by sequence, shot, name,
// status, step…: the manager builds ShotGrid's filters from the values it offered); or
// Variations (decision 0097): one input, the same for every row, and a row for each
// combination of the values picked for some of the workflow's fields (wedges), each job
// named after its variation ("hm151_1290 · seed 1 · prompt 2"). The columns are the workflow's own form
// fields, then (for a workflow that publishes) the publish ones, each with a fill cell
// under its header (sets the column for the ticked rows); any cell is editable per row
// (changed ones are outlined). The manager checks every row as the Submit form's "Will
// write" line does, its publish included (POST /api/v1/plan), a few at a time.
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
// state, showTab, upsert, render, pubOptions, pubMark, tplLabel). Its entry points:
// batchInit() once the workflows are loaded, batchShown() when the tab opens,
// batchDeepLink() for /#batch?playlist=…&workflow=… or ?versions=<id>,<id>…, batchJobs()
// when jobs change. The Variations' arithmetic (bVaryable, bVarParse, bVarRange, bVarCombos,
// bVarCount, bVarFormula, bVarName) touches no page, so a test runs it alone
// (tests/test_batch_variations.py).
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
  v: null,                                 // Variations: {input, vary: [fields, in the order picked], values: {field: [...]}}
  vcard: null, vdraft: {}, vwhy: {},       // the input's Version {link, loading, version, why}; typed to add; why not
};
const Q_EMPTY = () => ({ show: "", sequences: [], shots: [], name: "", filters: {}, since: "", latest: true });
const V_EMPTY = () => ({ input: "", vary: [], values: {} });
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

// The publish columns, for a workflow that publishes: each row to its own Version's shot.
function bPubCols(wf) {
  const o = batch.pub[wf.name];
  if (!wf.publish || !o || o.why) return [];
  return [
    { name: "$publish", type: "bool", label: "Publish", default: false,
      help: "Publish it when it's done: a Nuke template rendered with the frames on Tractor (Daiquiri), to the row's own show and shot" },
    { name: "$step", type: "choice", label: "Step", choices: o.steps, default: o.step },
    { name: "$template", type: "choice", label: "Nuke template", choices: o.templates, default: o.template,
      labels: Object.fromEntries(o.templates.map(k => [k, (o.labels || {})[k] || tplLabel(k, wf.name)])) },
    { name: "$description", type: "string", label: "Description", default: "", placeholder: o.description },
    { name: "$dry", type: "bool", label: "Dry run", default: !!o.dry_run, locked: !!o.dry_run,
      help: o.dry_run ? "publish.dry_run is on in the manager's config" : "Daiquiri checks it, nothing goes to Tractor" },
  ];
}
const bCols = wf => [...wf.params, ...bPubCols(wf)];
function bPublish(row) {                        // the row's publish request, or null
  const v = row.values;
  if (!v.$publish) return null;
  return { step: v.$step || null, template: v.$template || null, description: String(v.$description || "").trim() || null,
           dry_run: !!v.$dry };
}
function bLoadPub(wf) {
  if (!wf?.publish || batch.pub[wf.name] !== undefined) return;
  batch.pub[wf.name] = null;                    // asking
  pubOptions(wf.name).then(o => { batch.pub[wf.name] = o; }).catch(err => { batch.pub[wf.name] = { why: err.message }; })
    .finally(() => {
      if (bWf() !== wf) return;
      const moved = bFreshFill(bPubCols(wf));   // the step, template… the manager gives now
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
    src: batch.src, q: batch.q, v: batch.v,
    rows: batch.rows.map(r => ({ key: r.key, version: r.version, values: r.values, ticked: r.ticked, touched: r.touched,
                                 job: r.job || null, label: r.label, vals: r.vals })),
  }));
}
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
  batch.rows = (saved.rows || []).map(r => ({ ...r, firstCheck: false, plan: null, error: null, checking: false, gen: 0 }));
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
// ShotGrid (its right-click, the ComfyFarm button, a link dropped on the page) or a message.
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
  batch.fill = Object.fromEntries(bCols(wf).map(p => [p.name, bDefault(p)]));
  batch.fillSet = {};
  for (const r of batch.rows) {                 // another workflow: its defaults, the same inputs
    const input = oldP ? r.values[oldP.name] : r.version?.url;
    r.values = { ...batch.fill, [newP.name]: input ?? "" };
    r.plan = null; r.error = null;
  }
  if (bVaried(batch.link)) batch.rows = bVarRows(wf, new Map());   // made again with this workflow's fields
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
    const keep = new Map(batch.link === link ? batch.rows.map(x => [x.key, x]) : []);   // reloaded: keep the edits
    const p = bPrimary(wf);
    if (!Object.keys(batch.fill).length) batch.fill = Object.fromEntries(bCols(wf).map(x => [x.name, bDefault(x)]));
    batch.link = link; batch.playlist = r.playlist || { ...r.source, url: null };
    batch.rows = r.rows.map(row => {
      const key = String(row.version.id), was = keep.get(key);
      return was ? { ...was, version: row.version, firstCheck: false }
        : { key, version: row.version, values: { ...batch.fill, [p.name]: row.input }, ticked: true, touched: false,
            firstCheck: true, plan: null, error: null, checking: false, gen: 0, job: null };
    });
    batch.checkedOnce = true;
    batchSave();
    batch.rows.forEach(bCheck);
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

function bSetSrc(src, save = true) {
  batch.src = BATCH_SRCS.includes(src) ? src : "playlist";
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
// One input, the same for every row (a Version link or a path, as on Submit), and some of the
// workflow's fields varied: a row, and a job, for each combination of their values, in the order
// the fields were picked (the first changes slowest), BATCH_VARY_MAX at most. A field varied with
// no values yet takes the fill row's. Each row is named after its variation, a number by its
// value and a text by its place in the list ("seed 3 · prompt 2"), and its job after the shot and
// that ("hm151_1290 · seed 3 · prompt 2"). Nothing here reaches the farm but the rows' checks and
// the input's Version card (GET /api/v1/shotgrid/versions).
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
function bVarKind(p) {                          // under the field's name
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
function bVarNumWhy(p, x) {
  const name = p.label || p.name;
  if (!Number.isFinite(x)) return `${name} takes numbers: one, several (1, 2, 5) or a range (1 to 8, 1 to 8 step 2).`;
  if (p.type === "int" && !Number.isInteger(x)) return `${name} takes whole numbers: ${x} won't do.`;
  if ((p.min != null && x < p.min) || (p.max != null && x > p.max)) return `${name} is ${bVarSpan(p)}: ${x} won't do.`;
  if (p.multiple_of && bVarRound(x / p.multiple_of) % 1) return `${name} takes multiples of ${p.multiple_of}: not ${x}.`;
  return "";
}
// What was typed (or picked) to add to a field's values: {values: the new ones, why}. Numbers take a
// value, several with commas, or a range ("1 to 8", "0.5 to 2 step 0.5"); a text is one value, commas
// and all; a choice or on/off is the one picked.
function bVarParse(p, text, have = []) {
  const t = String(text ?? "").trim();
  if (!t) return { values: [], why: "Type a value first, then Add." };
  let vals = [];
  if (p.type === "int" || p.type === "float") {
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
function bNiceStep(x) {                         // 1, 2, 2.5 or 5 times a power of ten, at most x
  if (!(x > 0)) return 0.1;
  const mag = 10 ** Math.floor(Math.log10(x));
  return [5, 2.5, 2, 1].map(k => k * mag).find(s => s <= x * (1 + 1e-9)) || mag;
}
// A number's range, offered with one click: seeds 1 to 8 (eight takes); any other number two steps
// either side of the fill row's value (or the default), within the field's bounds. {values, label}
// or null for a field that isn't a number, or with no room for two values.
function bVarRange(p, fill) {
  if (p.type !== "int" && p.type !== "float") return null;
  const lo = p.min ?? -Infinity, hi = p.max ?? Infinity, f = fill === "" || fill == null ? NaN : Number(fill);
  let step, vals;
  if (p.type === "int" && /seed/i.test(`${p.name} ${p.label || ""}`)) {
    step = p.multiple_of || 1;
    const from = Math.max(lo, step);
    vals = Array.from({ length: 8 }, (_, i) => from + i * step);
  } else {
    const d = Number(p.default ?? NaN), c = Number.isFinite(f) ? f : Number.isFinite(d) ? d : Number.isFinite(lo) ? lo : 0;
    step = p.multiple_of || (p.type === "int" ? Math.max(1, Math.round(Math.abs(c) / 10)) : bNiceStep(Math.abs(c) / 2));
    vals = [-2, -1, 0, 1, 2].map(k => bVarRound(c + k * step));
  }
  vals = vals.filter(x => x >= lo && x <= hi);
  if (vals.length < 2) return null;
  return { values: vals.map(String), label: `${vals[0]} to ${vals[vals.length - 1]}, step ${bVarRound(step)}` };
}
const bVarList = (p, v, fill) => v.values[p.name]?.length ? v.values[p.name] : [fill?.[p.name] ?? bDefault(p)];
function bVarCount(wf, v) {                     // how many rows the fields varied make: 0 when none is
  const fields = bVarFields(wf, v);
  return fields.length ? fields.reduce((n, p) => n * ((v.values[p.name] || []).length || 1), 1) : 0;
}
function bVarFormula(wf, v) {                   // "4 seeds × 2 prompts"
  const fields = bVarFields(wf, v);
  if (!fields.length) return "pick a field to vary";
  return fields.map(p => bVarNoun(p, (v.values[p.name] || []).length || 1)).join(" × ");
}
function bVarLabel(p, x, list) {                // "seed 3", "prompt 2", "flip on"
  const text = p.type === "text" || p.type === "string";
  return `${bVarWord(p)} ${text ? list.findIndex(y => bSame(y, x)) + 1 : bVarShow(p, x)}`;
}
function bHash(s) {                             // a short key for a combination of values (a prompt can be long)
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = ((h * 33) ^ s.charCodeAt(i)) >>> 0;
  return h.toString(36);
}
// Every combination: [{key, vals: {field: value}, label}], none when there are more than BATCH_VARY_MAX.
function bVarCombos(wf, v, fill = {}) {
  const fields = bVarFields(wf, v), n = bVarCount(wf, v);
  if (!fields.length || n > BATCH_VARY_MAX) return [];
  let combos = [[]];
  for (const p of fields) {
    const list = bVarList(p, v, fill);
    combos = combos.flatMap(c => list.map(x => [...c, [p, x, list]]));
  }
  return combos.map(c => ({
    key: "v" + bHash(JSON.stringify(c.map(([p, x]) => [p.name, x]))),
    vals: Object.fromEntries(c.map(([p, x]) => [p.name, x])),
    label: c.map(([p, x, list]) => bVarLabel(p, x, list)).join(" · "),
  }));
}
function bVarName(row) {                        // a variation's row and job: "hm151_1290 · seed 3 · prompt 2"
  return [row.version?.shot || row.plan?.shot, row.label].filter(Boolean).join(" · ");
}
function bVarWhyNot(wf) {                       // why Make can't, or ""
  const n = bVarCount(wf, batch.v);
  return !wf ? "Pick a workflow first." : !batch.v.input.trim() ? "Give the input first: a Version link or a path."
    : !n ? "Pick a field to vary first."
    : n > BATCH_VARY_MAX ? `That's ${n} variations: ${BATCH_VARY_MAX} at most. Take some values out.` : "";
}
const bVarVersion = () => (batch.vcard?.link === batch.v.input.trim() && batch.vcard.version) || null;
// The rows, one per combination; a row made before with the same values keeps its edits and its job.
function bVarRows(wf, had) {
  const p = bPrimary(wf), input = batch.v.input.trim(), version = bVarVersion();
  return bVarCombos(wf, batch.v, batch.fill).map(c => {
    const was = had.get(c.key);
    if (was?.job) return was;
    if (was) return { ...was, label: c.label, version, values: { ...was.values, [p.name]: input } };
    return { key: c.key, version, label: c.label, vals: c.vals, values: { ...batch.fill, [p.name]: input, ...c.vals }, ticked: true,
             touched: false, firstCheck: true, plan: null, error: null, checking: false, gen: 0, job: null };
  });
}
function bVarMake() {
  const wf = bWf();
  if (!wf || bVarWhyNot(wf)) return;
  if (!Object.keys(batch.fill).length) batch.fill = Object.fromEntries(bCols(wf).map(x => [x.name, bDefault(x)]));
  batch.rows = bVarRows(wf, bVaried(batch.link) ? new Map(batch.rows.map(r => [r.key, r])) : new Map());
  batch.link = "variations:"; batch.playlist = null; batch.why = ""; batch.checkedOnce = true;
  batchSave(); batchRender();
  batch.rows.forEach(bCheck);
}
function bVarInput() {                          // the input changed: the rows not sent yet take it
  const wf = bWf(), p = wf && bPrimary(wf), input = batch.v.input.trim();
  if (!p || !bVaried(batch.link)) return;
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
function bVarHint(p) {
  const seed = p.type === "int" && /seed/i.test(`${p.name} ${p.label || ""}`);
  if (seed) return "Another seed, e.g. 42, or 1, 2, 5, or 1 to 8";
  if (p.type === "int" || p.type === "float") return "A value, e.g. 1, 2, 5, or 1 to 8 step 2";
  return `Another ${bVarWord(p)}, then Add`;
}
function bVaryRow(p, vals, fill) {
  const n = esc(p.name), label = esc(p.label || p.name), text = p.type === "text" || p.type === "string";
  const pick = p.type === "choice" || p.type === "bool", range = bVarRange(p, fill);
  const chips = vals.map((x, i) => {
    const said = esc(bVarShow(p, x));
    return `<span class="vval" title="${said}">${text ? `<span class="vnum">${i + 1}</span>` : ""}<span class="vtext">${said}</span>`
      + `<button type="button" data-vdrop="${n}" data-i="${i}" aria-label="Take out ${said}">×</button></span>`;
  }).join("");
  const left = pick ? bVarChoices(p).filter(c => !vals.some(x => bSame(x, c))) : [];
  const options = left.map(c => `<option value="${esc(String(c))}">${esc(bVarShow(p, c))}</option>`).join("");
  const addButton = `<button type="button" class="small" data-vadd="${n}">Add</button>`;
  const add = pick
    ? (left.length ? `<select data-vdraft="${n}" aria-label="A value for ${label}">${options}</select>${addButton}`
                   : '<span class="help">Every value is in.</span>')
    : `<input data-vdraft="${n}" value="${esc(batch.vdraft[p.name] || "")}"
         placeholder="${esc(bVarHint(p))}" aria-label="Add a value for ${label}" autocomplete="off">${addButton}`
      + (range ? `<span class="vrange"><span class="help">or a range:</span><button type="button" class="small" data-vrange="${n}"
                    title="Add ${esc(range.values.join(", "))}">${esc(range.label)}</button></span>` : "");
  const why = batch.vwhy[p.name], none = '<span class="help">No values yet: every row takes the fill row\'s.</span>';
  return `<div class="vrow" data-vfield="${n}">
    <div class="vname"><b>${label}</b><span class="help">${esc(bVarKind(p))}</span></div>
    <div class="vvals"><div class="vchips">${chips || none}</div>
      <div class="vadd">${add}</div>${why ? `<span class="err">${esc(why)}</span>` : ""}</div>
    <button type="button" class="small" data-vstop="${n}" aria-label="Stop varying ${label}">Stop varying</button>
  </div>`;
}
function bRenderVary(focus = "") {
  const el = $("#vRows"), wf = bWf(), v = batch.v;
  if (!el) return;
  if (document.activeElement !== $("#vInput")) $("#vInput").value = v.input;
  const fields = bVarFields(wf, v), others = bVaryable(wf).filter(p => !fields.includes(p));
  el.innerHTML = fields.map(p => bVaryRow(p, v.values[p.name] || [], batch.fill[p.name])).join("")
    || `<p class="help vnone">${wf ? "Pick a field to vary below: seed and prompt are the usual ones."
                                    : "Pick a workflow first."}</p>`;
  $("#vMore").innerHTML = `<option value="">+ Vary another field</option>`
    + others.map(p => `<option value="${esc(p.name)}">${esc(p.label || p.name)}</option>`).join("");
  $("#vMore").disabled = !others.length;
  bRenderVaryCount();
  if (focus) el.querySelector(`[data-vdraft="${CSS.escape(focus)}"]`)?.focus();
}
function bRenderVaryCount() {
  const wf = bWf(), n = bVarCount(wf, batch.v), why = bVarWhyNot(wf);
  $("#vCount").innerHTML = n ? `<b class="${n > BATCH_VARY_MAX ? "err" : ""}">${n} variation${n === 1 ? "" : "s"}</b>`
    + ` · ${esc(bVarFormula(wf, batch.v))} · up to ${BATCH_VARY_MAX}` : esc(bVarFormula(wf, batch.v));
  const b = $("#vMake");
  b.textContent = n && n <= BATCH_VARY_MAX ? `Make ${n} row${n === 1 ? "" : "s"}` : "Make rows";
  b.disabled = !!why;
  b.title = why || "A row for each combination, checked as Submit checks a job "
    + "(rows made before with the same values keep their edits)";
}
function bVarSet(change, focus = "") {          // the Vary panel changed: kept, drawn again
  change(batch.v);
  batchSave(); bRenderVary(focus);
}
function bVarAdd(name, values) {
  const p = bVaryable(bWf()).find(x => x.name === name);
  if (!p) return;
  const have = batch.v.values[name] || [], box = $(`#vRows [data-vdraft="${CSS.escape(name)}"]`);
  const r = values ? { values: values.filter(x => !have.some(h => bSame(h, x))), why: "" }
    : bVarParse(p, box?.value, have);
  if (r.why) batch.vwhy[name] = r.why; else delete batch.vwhy[name];
  if (r.values.length && box?.tagName === "INPUT" && !values) batch.vdraft[name] = "";
  bVarSet(v => { v.values[name] = [...have, ...r.values]; }, box?.tagName === "INPUT" ? name : "");
}
function bindVary() {
  const panel = $("#srcVary");
  if (!panel || panel.dataset.bound) return;
  panel.dataset.bound = "1";
  let timer = 0;
  $("#vInput").addEventListener("input", e => {
    batch.v.input = e.target.value; batchSave(); bRenderVaryCount();
    clearTimeout(timer);
    timer = setTimeout(() => { bVarCard(); bVarInput(); }, 500);
  });
  $("#vMore").onchange = e => {
    const name = e.target.value, p = bVaryable(bWf()).find(x => x.name === name);
    if (!p) return;
    bVarSet(v => {
      v.vary = [...v.vary.filter(x => x !== name), name];
      if (p.type === "bool" && !(v.values[name] || []).length) v.values[name] = [true, false];   // on and off, both
    }, name);
  };
  $("#vMake").onclick = bVarMake;
  $("#vClear").onclick = () => $("#plClear").click();
  panel.addEventListener("input", e => {
    const name = e.target.dataset?.vdraft;
    if (name && e.target.tagName === "INPUT") batch.vdraft[name] = e.target.value;
  });
  panel.addEventListener("keydown", e => {
    const name = e.target.dataset?.vdraft;
    if (name && e.key === "Enter") { e.preventDefault(); bVarAdd(name); }
  });
  panel.addEventListener("click", e => {
    const b = e.target.closest("[data-vdrop], [data-vadd], [data-vrange], [data-vstop]");
    if (!b) return;
    const d = b.dataset, p = bVaryable(bWf()).find(x => x.name === (d.vdrop || d.vadd || d.vrange || d.vstop));
    if (!p) return;
    if (d.vadd) return bVarAdd(p.name);
    if (d.vrange) return bVarAdd(p.name, bVarRange(p, batch.fill[p.name])?.values || []);
    delete batch.vwhy[p.name];
    if (d.vdrop) bVarSet(v => { v.values[p.name] = (v.values[p.name] || []).filter((_, i) => i !== Number(d.i)); });
    else bVarSet(v => { v.vary = v.vary.filter(x => x !== p.name); });   // its values stay, for when it's varied again
  });
}

// ------------------------------------------------------------- checking the rows
function bParams(wf, row) {                     // as the Submit form sends them
  const params = {};
  for (const p of wf.params) {
    let v = row.values[p.name];
    if (p.type === "bool") v = !!v;
    else if ((p.type === "int" || p.type === "float") && v !== "" && v != null) v = Number(v);
    if (v !== "" && v != null) params[p.name] = v;
  }
  return params;
}
const bProblem = row => row.error || (row.plan?.publish?.why ? `Publish: ${row.plan.publish.why}` : "");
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
    const body = { workflow: wf.name, params: bParams(wf, row), publish: bPublish(row) };
    api("/api/v1/plan", { method: "POST", body: JSON.stringify(body) })
      .then(plan => { if (gen === row.gen) { row.plan = plan; row.error = null; } })
      .catch(err => { if (gen === row.gen) { row.plan = null; row.error = err.message; } })
      .finally(() => {
        batch.running -= 1;
        if (gen === row.gen) {
          row.checking = false;
          if (row.firstCheck && !row.touched) row.ticked = !bProblem(row);   // a row that can't run starts unticked
          row.firstCheck = false;
          batchSave();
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
        + (pr ? `, publishes when done (${[pr.step, tplLabel(pr.template || "", wf.name)].filter(Boolean).join(" · ")}${pr.dry_run ? ", dry run" : ""})` : ""),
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
  const problem = bProblem(row);
  let s = "";
  if (row.checking && !row.plan && !row.error) s = '<span class="muted">checking…</span>';
  else if (problem) s = `<span class="err">${esc(problem)}</span>`;
  else if (row.plan) {
    const notes = row.plan.notes || [], pr = row.plan.publish?.request;
    s = `<span class="ok">ready</span>${row.checking ? ' <span class="muted">…</span>' : ""}`
      + (pr ? ` <span class="muted" title="Publishes when done">→ ${esc([pr.show, pr.shot, pr.step].join(" · "))}${pr.dry_run ? " (dry run)" : ""}</span>` : "")
      + (notes.length ? ` <span class="warn" title="${esc(notes.join("\n"))}">⚠ ${esc(notes[0])}</span>` : "");
  }
  if (bReady(row) && !batch.sending)
    s += ` <button class="small" type="button" data-send="${esc(row.key)}" title="Submit this row now">${row.job ? "Submit again" : "Submit"}</button>`;
  return s + bJob(row);
}
function bRowHtml(wf, row, i, groups, varied = null) {
  const v = row.version || {}, primary = bPrimary(wf);
  const frames = v.frames ? (v.first != null ? `${v.first}-${v.last}` : "all") : v.movie ? "movie" : "—";
  const cells = bCols(wf).map(p => {
    const val = row.values[p.name] ?? "";
    if (varied && p.name === primary.name)            // Variations: the input above, the same for every row
      return `<td><span class="muted mono b-same" title="${esc(val)}">${row.version ? "same Version" : "same input"}</span></td>`;
    const changed = p.name !== primary.name && !bSame(val, bBase(row, p.name));
    const cls = [changed && "b-changed", p.name.startsWith("$") && "b-pub", varied?.has(p.name) && "b-vary"].filter(Boolean).join(" ");
    return `<td class="${cls}">${bCell(p, val, `data-row="${esc(row.key)}" data-p="${esc(p.name)}"`)}</td>`;
  }).join("");
  const name = varied ? bVarName(row) : v.shot || v.entity || "";
  return `<tr data-key="${esc(row.key)}" class="${row.ticked || row.job ? "" : "b-off"}">
    <td class="b-stick"><label class="b-shot"><input type="checkbox" data-tick="${esc(row.key)}" ${row.ticked ? "checked" : ""}>
      <span class="muted b-num">${i + 1}</span><b ${varied ? `class="b-vname" title="${esc(name)}"` : ""}>${esc(name)}</b></label></td>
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
function batchRender() {
  const wf = bWf(), pl = batch.playlist, sg = batch.sg;
  const sgWhy = sg && sg.set_up === false ? sg.why : "";
  const picked = bPicked(batch.link), queried = bQueried(batch.link), missing = pl?.missing || [];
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
      ? `Give the input, pick the fields to vary and their values, then Make rows: each combination becomes a row of ${what},
         named after its variation and checked as the Submit form checks one job.`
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
  const primary = bPrimary(wf), all = batch.rows.every(r => r.ticked), cols = bCols(wf);
  const varied = bVaried(batch.link) ? new Set(batch.rows.flatMap(r => Object.keys(r.vals || {}))) : null;
  const cls = p => [p.name.startsWith("$") && "b-pub", varied?.has(p.name) && "b-vary"].filter(Boolean).join(" ");
  const head = cols.map(p => `<th class="${cls(p)}" title="${esc(p.help || "")}">${esc(p.label || p.name)}${p.required ? " *" : ""}</th>`).join("");
  const fills = cols.map(p => p.name === primary.name
    ? `<td class="muted b-fillnote">${varied ? "the input above" : "each row's Version"}</td>`
    : varied?.has(p.name) ? '<td class="muted b-fillnote b-vary">varies</td>'
    : `<td class="${cls(p)}">${bCell(p, batch.fill[p.name] ?? "", `data-fill="${esc(p.name)}"`, "Fill: sets this for every ticked row")}</td>`).join("");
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
  batch.rows.forEach(r => {
    const tr = body.querySelector(`tr[data-key="${CSS.escape(r.key)}"]`);
    if (!tr) return;
    tr.className = r.ticked || r.job ? "" : "b-off";
    tr.children[tr.children.length - 2].innerHTML = bWrites(r, groups);
    if (!tr.lastElementChild.contains(active)) tr.lastElementChild.innerHTML = bState(r);
    if (!tr.contains(active)) tr.querySelector("[data-tick]").checked = r.ticked;
    const name = tr.querySelector(".b-vname");          // a variation's name takes its shot once the check knows it
    if (name && name.textContent !== bVarName(r)) { name.textContent = bVarName(r); name.title = bVarName(r); }
  });
  const all = $("#bAll");
  if (all) all.checked = batch.rows.every(r => r.ticked);
  bRenderFoot();
}
function bRenderFoot() {
  const rows = batch.rows, ticked = rows.filter(r => r.ticked), wf = bWf();
  const ready = ticked.filter(bReady), bad = ticked.filter(r => bProblem(r)).length;
  const checking = rows.filter(r => r.checking).length, sent = rows.filter(r => r.job).length;
  const o = wf && batch.pub[wf.name], s = batch.sending;
  if (!rows.length) { $("#batchFoot").innerHTML = ""; return; }
  $("#batchFoot").innerHTML = s
    ? `<span>Sending ${s.done + 1 > s.of ? s.of : s.done + 1} of ${s.of}…</span><span class="spacer"></span>
       <button type="button" id="bStop" title="Send no more rows (the ones sent stay queued)">Stop</button>`
    : `<span>${ready.length} of ${ticked.length} ticked row${ticked.length === 1 ? "" : "s"} ready`
      + (bad ? ` · <span class="err">${bad} can't run</span>` : "") + (checking ? ` · <span class="muted">checking ${checking}…</span>` : "")
      + (sent ? ` · <span class="muted">${sent} sent</span>` : "")
      + (ready.length && bVaried(batch.link) ? ` · <span class="muted">each a job named after its variation, e.g. “${esc(bVarName(ready[0]))}”</span>` : "")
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

function bindTable() {
  const t = $("#batchTable");
  if (t.dataset.bound) return;
  t.dataset.bound = "1";
  const val = el => el.type === "checkbox" ? el.checked : el.value;
  const changed = (el, row) => el.closest("td").classList.toggle("b-changed", !bSame(row.values[el.dataset.p], bBase(row, el.dataset.p)));
  t.addEventListener("input", e => {
    const el = e.target;
    if (el.dataset.row && el.type !== "checkbox") {        // a cell: this row only
      const row = bRow(el.dataset.row);
      row.values[el.dataset.p] = val(el);
      el.title = el.value;
      changed(el, row);
      batchSave(); bCheckSoon(row);
    }
  });
  t.addEventListener("change", e => {
    const el = e.target, wf = bWf();
    if (el.id === "bAll") {
      batch.rows.forEach(r => { r.ticked = el.checked; r.touched = true; });
      batchSave(); batchRender(); return;
    }
    if (el.dataset.tick) {
      const row = bRow(el.dataset.tick);
      row.ticked = el.checked; row.touched = true;
      batchSave(); bRenderRows(); return;
    }
    if (el.dataset.row && (el.type === "checkbox" || el.tagName === "SELECT")) {
      const row = bRow(el.dataset.row);
      row.values[el.dataset.p] = val(el);
      changed(el, row);
      batchSave(); bCheck(row); return;
    }
    if (el.dataset.fill && wf) {                            // the column, for every ticked row
      const name = el.dataset.fill, v = val(el);
      batch.fill[name] = v; batch.fillSet[name] = true;
      const hit = batch.rows.filter(r => r.ticked && !(r.vals && name in r.vals));
      hit.forEach(r => { r.values[name] = v; });
      batchSave(); batchRender(); hit.forEach(bCheck);
    }
  });
  const clicks = e => {
    const a = e.target.closest("[data-showjob], [data-send]");
    if (!a) return;
    e.preventDefault();
    if (a.dataset.send) { const row = bRow(a.dataset.send); if (row) bSend([row]); return; }
    state.open.add(a.dataset.showjob); showTab("queue"); render();
  };
  t.addEventListener("click", clicks);
  $("#batchLog").addEventListener("click", clicks);
}
