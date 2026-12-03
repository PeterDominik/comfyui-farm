// The dashboard's Automate tab (README: Automate; decision 0084): a Daiquiri Automate that runs
// a farm workflow when a Version changes status. The artist picks the show and when it fires
// (statuses, steps, publish type, the whole show or some sequences), the workflow and its
// settings, and whether the result is published. The farm writes the Automate as the form
// changes (POST /api/v1/automates/build), its options for Daiquiri too, which nobody types:
// Daiquiri runs them in a shell. Try checks it against a Version and does the farm's dry run of
// the job (POST /api/v1/automates/try). Nothing is written to ShotGrid yet.
//
// Loaded after the dashboard's own script and catalog.js, whose helpers it uses ($, esc, api,
// store, catalogTree, catalogOnly, catalogPicker). Its entry points: automateInit() once the
// workflows are in, automateShown() when the tab opens. automateChain(), automateFieldRows(),
// automateMatch(), automateNotes(), automateSteps(), automateVerdict() and automateMark() touch
// no page, so a test runs them alone (tests/test_dashboard_automate.py).
"use strict";

const AUTO_KEY = "comfyfarm.automate";             // the form, kept in this browser
const AUTO_STEPS_SHOWN = 30;                        // steps listed for a search; the picked ones always are
const AUTO_BLANK = {
  show: "", statuses: null, steps: [], publish_type: "", scope: "sequences", sequences: [], context_type: "",
  tokens: "", workflow: "", params: {}, publish: false, publish_step: "", template: "", publish_description: "",
  dry_run: false, name: "", description: "" };
const auto = { opts: null, spec: null, built: null, tried: null, picker: null, timer: 0, asked: 0, stepFind: "",
               wired: false };

// ------------------------------------------------------------- what the page says
// A check's mark: ✓ it passes, ✕ it doesn't, – the farm can't tell.
function automateMark(ok) {
  if (ok === true) return { mark: "✓", cls: "yes" };
  return ok === false ? { mark: "✕", cls: "no" } : { mark: "–", cls: "maybe" };
}

// How it will run, from ShotGrid to the result: [{who, what}].
function automateChain(spec, built, wf) {
  const f = built?.fields || {};
  const steps = (f.sg_trigger_steps || []).map(s => s.name);
  const statuses = (f.sg_trigger_status || "").split(",").filter(Boolean);
  const show = f.project || spec.show || "the show";
  const seqs = spec.sequences || [];
  const where = spec.scope === "show" ? `any shot of ${show}`
    : seqs.length ? `sequence ${seqs.join(" or ")}` : "(no sequence picked)";
  const label = wf?.label || "(no workflow picked)";
  const text = Object.values(built?.params || {}).find(v => typeof v === "string" && v.trim());
  const run = `${label}${text ? ` "${text}"` : ""}`;
  return [
    { who: "ShotGrid", what: `A ${f.sg_publish_type || spec.publish_type || "(no publish type)"} Version in ` +
        `${steps.join(", ") || "(no step picked)"} on ${where} flips to ` +
        `${statuses.join(" or ") || "(no status picked)"}.` },
    { who: "Daiquiri", what: "Matches this automate, leaves a note on the Version, and sends a small job to Tractor." },
    { who: "Tractor", what: "The farm's graph asks the farm to queue the job, in seconds, on any blade." },
    { who: "AI Farm", what: spec.dry_run
        ? `Checks ${run} on the Version's frames, as a dry run: nothing is queued.`
        : `${run} on the Version's frames. The job shows in Queue as daiquiri <version> ${wf?.name || ""}.`.trim() },
    spec.publish
      ? { who: "Artist Review", what: `A daily in ${built?.publish_step || "the workflow's step"}, rendered from the ` +
          `${spec.template || "default"} Nuke template.` }
      : { who: "Show storage",
          what: "The result is written next to the shot's other farm outputs. Nothing is published." },
  ];
}

// The Automate's fields as ShotGrid will hold them: [{k, v, cls}].
function automateFieldRows(built) {
  const f = built?.fields;
  if (!f) return [];
  const rows = [["Name", f.code, ""]];
  if (f.description) rows.push(["Description", f.description, ""]);
  rows.push(["Status", "Approved, once published", ""],
            ["Trigger status", f.sg_trigger_status || "—", "mono"],
            ["Trigger steps", (f.sg_trigger_steps || []).map(s => s.name).join(", ") || "—", ""],
            ["Publish type", f.sg_publish_type || "—", "mono"],
            ["Trigger context", f.sg_trigger_context || "—", "mono"]);
  if (f.sg_context_type) rows.push(["Context type", f.sg_context_type, ""]);
  if (f.sg_publishflow_tokens) rows.push(["Publish-flow tokens", f.sg_publishflow_tokens, "mono"]);
  rows.push(["Process", f.sg_process, "mono"],
            ["Options", f.sg_options || "(not written yet: see what to fix)", "mono opt"],
            ["Job owner", f.sg_job_owner, ""]);
  return rows.map(([k, v, cls]) => ({ k, v: String(v ?? ""), cls }));
}

// Which shots the context matches, under the sequences.
function automateMatch(spec, opts, built) {
  const show = built?.fields?.project || opts?.show || spec.show || "the show";
  if (spec.scope === "show") {
    return opts?.shots != null ? `Matches all ${opts.shots} shots of ${show}, and every shot added later.`
      : `Matches every shot of ${show}.`;
  }
  if (!(spec.sequences || []).length) return "";        // what to do is said under the field
  const n = built?.shots;
  return (n != null ? `Matches ${n} shot${n === 1 ? "" : "s"} now, and new shots of these sequences as they are added.`
    : "Matches these sequences' shots, and new ones as they are added.")
    + " The farm writes Daiquiri's context for you.";
}

// What to fix and what to look at, for the side: the problems no field of the form shows (those
// a field shows are said under it), then the warnings, then what is fine. [{cls, mark, text}]
function automateNotes(built, shownFields) {
  const shown = new Set(shownFields || []);
  return [
    ...(built?.problems || []).filter(p => !shown.has(p.field)).map(p => ({ cls: "bad", mark: "!", text: p.text })),
    ...(built?.warnings || []).map(w => ({ cls: "warn", mark: "!", text: w.text })),
    ...(built?.notes || []).map(t => ({ cls: "ok", mark: "✓", text: t })),
  ];
}

// The steps to list: those picked, then those a search finds (by name or short name), at most
// `limit` in all; with no search, the picked ones only. [{id, label, on}]
function automateSteps(steps, picked, find, limit) {
  const on = new Set(picked || []);
  const label = s => s.short_name && s.short_name.toLowerCase() !== s.code.toLowerCase() ? `${s.code} (${s.short_name})`
    : s.code;
  const words = String(find || "").toLowerCase().split(/\s+/).filter(Boolean);
  const hit = s => words.length && words.every(w => `${s.code} ${s.short_name}`.toLowerCase().includes(w));
  const out = (steps || []).filter(s => on.has(s.id)).map(s => ({ id: s.id, label: label(s), on: true }));
  for (const s of steps || []) {
    if (out.length >= Math.max(limit, on.size)) break;
    if (!on.has(s.id) && hit(s)) out.push({ id: s.id, label: label(s), on: false });
  }
  return out;
}

// What a try comes to.
function automateVerdict(tried) {
  if (!tried) return "";
  const no = (tried.checks || []).filter(c => c.ok === false).map(c => c.what.toLowerCase());
  return no.length ? `It wouldn't fire for this Version, or the farm would refuse its job: see the ${no.join(", ")}.`
    : "As far as the farm can tell, it would fire for this Version when it flips, and the farm would take the job. "
      + "Daiquiri still checks the publish type.";
}

// ------------------------------------------------------------- the form, kept in this browser
function automateRestore() {
  let kept = {};
  try { kept = JSON.parse(store.get(AUTO_KEY) || "{}") || {}; } catch { kept = {}; }
  return { ...AUTO_BLANK, ...kept, params: { ...(kept.params || {}) } };
}
function automateKeep() { store.set(AUTO_KEY, JSON.stringify(auto.spec)); }

// ------------------------------------------------------------- loading
async function automateInit() {
  try {
    auto.opts = await api("/api/v1/automates/options");
  } catch (err) {
    auto.opts = { enabled: false, why: `Can't read the Automate options: ${err.message}` };
  }
  $("#automateTab").hidden = !auto.opts.enabled;
  if (!auto.opts.enabled) { automateOff(auto.opts.why); return; }
  auto.spec = automateRestore();
  if (!auto.spec.show) auto.spec.show = (auto.opts.shows || [])[0] || "";
  automateWire();
  await automateLoad(auto.spec.show);
}

function automateOff(why) {
  $("#autoBanner").hidden = false;
  $("#autoBanner").textContent = why || "Automates are off on this farm.";
  $("#autoGrid").hidden = true;
}

async function automateLoad(show, refresh) {
  try {
    const q = `show=${encodeURIComponent(show || "")}${refresh ? "&refresh=true" : ""}`;
    auto.opts = await api(`/api/v1/automates/options?${q}`);
  } catch (err) {
    automateOff(`Can't read the Automate options: ${err.message}`);
    return;
  }
  const o = auto.opts, s = auto.spec;
  if (s.statuses == null) {
    s.statuses = (o.default_statuses || []).filter(v => !o.statuses || o.statuses.some(x => x.value === v));
  }
  const eligible = (o.workflows || []).filter(w => !w.why);
  if (!eligible.some(w => w.name === s.workflow)) { s.workflow = eligible[0]?.name || ""; s.params = {}; }
  $("#autoBanner").hidden = !o.why;
  $("#autoBanner").textContent = o.why ? `The farm can't read everything it needs from ShotGrid now: ${o.why}` : "";
  $("#autoGrid").hidden = false;
  automatePickers(eligible, o.workflows || []);
  automateDraw();
  automateBuild();
}

function automateShown() {
  if (auto.opts?.enabled && auto.spec) automateLoad(auto.spec.show);
}

// ------------------------------------------------------------- drawing the form
const autoWf = () => (auto.opts?.workflows || []).find(w => w.name === auto.spec.workflow && !w.why) || null;
const autoChip = (value, label, on) =>
  `<button type="button" class="pick${on ? " on" : ""}" data-v="${esc(value)}" aria-pressed="${on}">${label}</button>`;

function automatePickers(eligible, all) {
  const tree = typeof catalogTree !== "undefined" && catalogTree
    ? catalogOnly(catalogTree, eligible.map(w => w.name)) : null;
  $("#autoPickers").classList.toggle("plain", !tree?.length);
  if (tree?.length) {
    auto.picker = catalogPicker(tree, { provider: "#aProv", task: "#aTask", workflow: "#aWf", search: "#aSearch",
                                        results: "#aResults", picked: "#aPicked" }, name => automateWorkflow(name));
    if (auto.spec.workflow) auto.picker.show(auto.spec.workflow);
  } else {
    auto.picker = null;
    $("#aWf").innerHTML = eligible.map(w => `<option value="${esc(w.name)}">${esc(w.label)}</option>`).join("");
    $("#aWf").value = auto.spec.workflow;
    $("#aWf").onchange = () => automateWorkflow($("#aWf").value);
  }
  const out = all.filter(w => w.why);
  $("#aNotHere").hidden = !out.length;
  $("#aNotHere > summary").textContent =
    `${out.length} workflow${out.length === 1 ? " doesn't" : "s don't"} run from a status flip`;
  $("#aNotList").innerHTML = out.map(w => `<li><b>${esc(w.label)}</b>: ${esc(w.why)}</li>`).join("");
  if (!eligible.length) {
    $("#aPicked").innerHTML = '<span class="help">No workflow on this farm can run from a status flip.</span>';
  }
}

function automateWorkflow(name) {
  if (name === auto.spec.workflow) return;
  auto.spec.workflow = name;
  auto.spec.params = {};
  auto.spec.publish_step = "";
  auto.spec.template = "";
  automateDraw();
  automateChanged();
}

function automateDraw() {
  const o = auto.opts, s = auto.spec;
  const shows = [...new Set([...(s.show ? [s.show] : []), ...(o.shows || [])])].sort();
  $("#aShow").innerHTML = shows.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  $("#aShow").value = s.show;
  const types = [...new Set([...(o.publish_types || [])])];
  $("#aTypes").innerHTML = types.map(t => autoChip(t, esc(t), s.publish_type === t)).join("");
  $("#aType").value = types.includes(s.publish_type) ? "" : s.publish_type;
  const named = x => x.label && x.label !== x.value ? ` <span class="help">${esc(x.label)}</span>` : "";
  $("#aStatuses").innerHTML = (o.statuses || []).map(x => autoChip(x.value,
    `<span class="mono">${esc(x.value)}</span>${named(x)}`, (s.statuses || []).includes(x.value))).join("")
    || '<span class="help">ShotGrid can\'t say which statuses there are now.</span>';
  automateDrawSteps();
  $("#aScope").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === s.scope));
  $("#aSeqs").hidden = s.scope === "show";
  $("#aSeqs").innerHTML = (o.sequences || []).map(q => autoChip(q.code,
    `<span class="mono">${esc(q.code)}</span> <span class="help">${q.shots} shot${q.shots === 1 ? "" : "s"}</span>`,
    (s.sequences || []).includes(q.code))).join("");
  $("#aCtx").value = s.context_type || "";
  $("#aTokens").value = s.tokens || "";
  automateDrawParams();
  $("#aDry").checked = !!s.dry_run;
  $("#aName").value = s.name || "";
  $("#aDesc").value = s.description || "";
}

function automateDrawSteps() {
  const steps = auto.opts?.steps;
  const list = automateSteps(steps, auto.spec.steps, auto.stepFind, AUTO_STEPS_SHOWN);
  $("#aSteps").innerHTML = list.map(x => autoChip(x.id, esc(x.label), x.on)).join("");
  const n = (steps || []).length;
  $("#aStepNote").textContent = steps == null ? "ShotGrid can't say which steps there are now."
    : auto.stepFind.trim() && list.every(x => x.on) ? `No step matches “${auto.stepFind.trim()}”.`
    : !auto.spec.steps.length ? `Find a step to add it: ShotGrid has ${n}.` : "";
}

function automateDrawParams() {
  const wf = autoWf(), s = auto.spec;
  const params = wf?.params || [];
  $("#aParams").innerHTML = params.map(p => {
    const v = s.params[p.name] ?? p.default ?? "";
    const help = p.help ? `<span class="help">${esc(p.help)}</span>` : "";
    const star = p.required ? ' <span class="faint" title="required">*</span>' : "";
    const attr = `data-param="${esc(p.name)}" data-field="params.${esc(p.name)}"`;
    if (p.type === "bool") {
      const on = v === true || v === "true" ? " checked" : "";
      return `<label class="check" ${attr}><input type="checkbox" data-param="${esc(p.name)}"${on}> ` +
             `${esc(p.label)}${help}</label>`;
    }
    if (p.type === "choice") {
      const choices = (p.choices || []).map(c =>
        `<option value="${esc(c)}"${String(c) === String(v) ? " selected" : ""}>${esc(c)}</option>`).join("");
      return `<label class="field" ${attr}><span>${esc(p.label)}${star}</span>` +
             `<select data-param="${esc(p.name)}">${choices}</select>${help}</label>`;
    }
    const num = p.type === "int" || p.type === "float";
    const extra = num ? ` type="number" step="${p.multiple_of || (p.type === "int" ? 1 : "any")}"` +
      (p.min != null ? ` min="${p.min}"` : "") + (p.max != null ? ` max="${p.max}"` : "") : ' autocomplete="off"';
    return `<label class="field" ${attr}><span>${esc(p.label)}${star}</span><input data-param="${esc(p.name)}"${extra}
      value="${esc(v)}">${help}</label>`;
  }).join("");
  const pub = wf?.publish;
  const can = !!pub && !pub.why;
  if (!can) s.publish = false;
  $("#aPublish").checked = !!s.publish;
  $("#aPublish").disabled = !can;
  $("#aPubWhy").textContent = wf && !can ? (pub?.why || "Publishing isn't on for this workflow.") : "";
  for (const box of ["#aPStepBox", "#aTplBox", "#aPDescBox"]) $(box).hidden = !s.publish;
  if (can) {
    $("#aPStep").innerHTML = (pub.steps || []).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    $("#aPStep").value = s.publish_step || pub.step || "";
    $("#aTpl").innerHTML = (pub.templates || []).map(x =>
      `<option value="${esc(x)}">${esc((pub.labels || {})[x] || x)}</option>`).join("");
    $("#aTpl").value = s.template || pub.template || "";
    $("#aPDesc").value = s.publish_description || "";
  }
}

// ------------------------------------------------------------- the side: how it will run
function automateDrawSide() {
  const b = auto.built, s = auto.spec, wf = autoWf();
  $("#aChain").innerHTML = automateChain(s, b, wf).map(c =>
    `<li><span class="cdot" aria-hidden="true"></span><div><span class="who">${esc(c.who)}</span>` +
    `<span class="what">${esc(c.what)}</span></div></li>`).join("");
  $("#aMatch").textContent = automateMatch(s, auto.opts, b);
  // The problems a field shows are said under it; the rest go to the side.
  document.querySelectorAll("#tab-automate .why").forEach(e => e.remove());
  document.querySelectorAll("#tab-automate .bad-field").forEach(e => e.classList.remove("bad-field"));
  const shown = [];
  for (const p of b?.problems || []) {
    const at = document.querySelector(`#tab-automate .automain [data-field="${CSS.escape(p.field)}"]`);
    if (!at || at.closest("[hidden]") || at.closest("details:not([open])")) continue;
    shown.push(p.field);
    at.classList.add("bad-field");
    at.insertAdjacentHTML("beforeend", `<span class="why">${esc(p.text)}</span>`);
  }
  $("#aNotes").innerHTML = automateNotes(b, shown).map(n =>
    `<div class="note ${n.cls}"><b aria-hidden="true">${esc(n.mark)}</b><span>${esc(n.text)}</span></div>`).join("");
  $("#aFields").innerHTML = automateFieldRows(b).map(r =>
    `<div>${esc(r.k)}</div><div class="${esc(r.cls)}">${esc(r.v)}</div>`).join("");
  const opts = b?.options || "";
  const opt = t => `<span class="opt">${esc(t)}</span>`;
  $("#aCmd").innerHTML = b ? [`dispatchGraph ${esc(b.fields.sg_process)} \\`,
    `  --step ${opt("<the daily's step>")} --description "[Daiquiri Notice] …" \\`,
    `  --versionId ${opt("<the Version>")} --sgEventId ${opt("<the event>")} \\`,
    `  ${opt(opts || "(the options, once the form is right)")}`].join("\n") : "";
  $("#aCopy").disabled = !opts;
  if (!s.name && b?.name) $("#aName").placeholder = b.name;
}

// ------------------------------------------------------------- building, as the form changes
function automateChanged() {
  automateKeep();
  auto.tried = null;
  $("#aTried").innerHTML = "";
  clearTimeout(auto.timer);
  auto.timer = setTimeout(automateBuild, 250);
}

async function automateBuild() {
  const asked = ++auto.asked;
  try {
    const b = await api("/api/v1/automates/build", { method: "POST", body: JSON.stringify(auto.spec) });
    if (asked !== auto.asked) return;                     // the form changed since: a newer one is coming
    auto.built = b;
  } catch (err) {
    if (asked !== auto.asked) return;
    auto.built = { problems: [{ field: "build", text: `The farm couldn't check it: ${err.message}` }], warnings: [],
                   notes: [] };
  }
  automateDrawSide();
}

async function automateTry() {
  const link = $("#aTry").value.trim();
  if (!link) { $("#aTried").innerHTML = '<span class="msg err">Paste a Version link first.</span>'; return; }
  $("#aTryGo").disabled = true;
  $("#aTried").innerHTML = '<span class="help">Asking ShotGrid and the farm…</span>';
  try {
    const body = JSON.stringify({ ...auto.spec, version: link });
    auto.tried = await api("/api/v1/automates/try", { method: "POST", body });
    const t = auto.tried, v = t.version;
    const frames = v.first != null && v.last != null ? `${v.last - v.first + 1} frames, ${v.first}-${v.last}` : "";
    const about = [v.show, v.shot, v.status, frames].filter(Boolean).join(" · ");
    const checks = t.checks.map(c => {
      const m = automateMark(c.ok);
      return `<div class="check"><span class="mk ${m.cls}" aria-label="${m.cls}">${m.mark}</span>` +
             `<span class="help">${esc(c.what)}</span><span>${esc(c.says)}</span></div>`;
    }).join("");
    $("#aTried").innerHTML = `<div class="tried"><div class="trhead"><a class="mono" href="${esc(v.url)}" ` +
      `target="_blank" rel="noopener">${esc(v.code)}</a><span class="help">${esc(about)}</span></div>${checks}` +
      `<div>${esc(automateVerdict(t))}</div></div>`;
  } catch (err) {
    $("#aTried").innerHTML = `<span class="msg err">${esc(err.message)}</span>`;
  }
  $("#aTryGo").disabled = false;
}

// ------------------------------------------------------------- wiring, once
function automateWire() {
  if (auto.wired) return;
  auto.wired = true;
  const s = () => auto.spec;
  const toggle = (list, v) => list.includes(v) ? list.filter(x => x !== v) : [...list, v];
  const chips = (sel, fn) => $(sel).addEventListener("click", e => {
    const b = e.target.closest("button[data-v]");
    if (b) { fn(b.dataset.v); automateDraw(); automateChanged(); }
  });
  $("#aShow").onchange = () => {
    s().show = $("#aShow").value; s().sequences = []; automateKeep(); automateLoad(s().show);
  };
  chips("#aTypes", v => { s().publish_type = v; });
  $("#aType").oninput = () => { s().publish_type = $("#aType").value.trim(); automateChanged();
    $("#aTypes").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === s().publish_type)); };
  chips("#aStatuses", v => { s().statuses = toggle(s().statuses || [], v); });
  chips("#aSteps", v => { s().steps = toggle(s().steps || [], Number(v)); });
  chips("#aSeqs", v => { s().sequences = toggle(s().sequences || [], v); });
  chips("#aScope", v => { s().scope = v; });
  $("#aStepFind").oninput = () => { auto.stepFind = $("#aStepFind").value; automateDrawSteps(); };
  $("#aCtx").onchange = () => { s().context_type = $("#aCtx").value; automateChanged(); };
  $("#aTokens").oninput = () => { s().tokens = $("#aTokens").value; automateChanged(); };
  const param = e => {
    const el = e.target.closest("[data-param]");
    if (!el || el.tagName === "LABEL") return;
    s().params[el.dataset.param] = el.type === "checkbox" ? el.checked : el.value;
    automateChanged();
  };
  $("#aParams").addEventListener("input", param);
  $("#aParams").addEventListener("change", param);
  $("#aPublish").onchange = () => { s().publish = $("#aPublish").checked; automateDrawParams(); automateChanged(); };
  $("#aPStep").onchange = () => { s().publish_step = $("#aPStep").value; automateChanged(); };
  $("#aTpl").onchange = () => { s().template = $("#aTpl").value; automateChanged(); };
  $("#aPDesc").oninput = () => { s().publish_description = $("#aPDesc").value; automateChanged(); };
  $("#aDry").onchange = () => { s().dry_run = $("#aDry").checked; automateChanged(); };
  $("#aName").oninput = () => { s().name = $("#aName").value; automateChanged(); };
  $("#aDesc").oninput = () => { s().description = $("#aDesc").value; automateChanged(); };
  $("#aTryGo").onclick = automateTry;
  $("#aTry").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); automateTry(); } };
  $("#aCopy").onclick = async () => {
    try {
      await navigator.clipboard.writeText(auto.built?.options || "");
      $("#aMsg").className = "msg ok"; $("#aMsg").textContent = "Copied: paste them into the Automate's Options.";
    } catch {
      $("#aMsg").className = "msg err"; $("#aMsg").textContent = "This browser didn't let the page copy them.";
    }
  };
}

if (typeof window !== "undefined") {
  window.automateInit = automateInit;
  window.automateShown = automateShown;
}
