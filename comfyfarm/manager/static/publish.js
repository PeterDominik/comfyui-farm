// What follows a job, on the Submit form and on a finished job in the Queue (the plan's B4, step 5; the board
// Peter agreed to on 13 December; decision 0321): two options, each off until an artist ticks it.
//
// Publish when done, where the farm's own publish graph publishes (decisions 0311, 0312): each output of the job
// its own publish, so the form lists them, each with a tick, the type it is published as and its name, and under it
// the name's tokens, each a field to type in or a menu to pick from (decision 0335). Where a Nuke template
// publishes (a show the graph isn't switched on for), the form is the one it always was.
//
// A raw daily (decisions 0314, 0330), a third tick, with the outputs: the pipeline's create_daily on the frames once
// they are published, the pictures as they are with no template. Shown only where the farm has it switched on
// (publish.graph.daily.enabled) and the publish has frames; off until an artist ticks it.
//
// Dispatch template (decisions 0317, 0318): after the publish, a template the pipeline has published for the shot
// or asset is dispatched on Tractor, as a row of Batchquiri is. Its fields are that row's: the graph (Nuke or
// Houdini), the template's step and its variant, the template's own options, a frame range and a description;
// behind More…, the latest workfile, the Nuke graph's no daily and chunk size, the Houdini graph's render node. The
// menus come from the farm's lookup (GET /api/v1/publish/dispatch-templates): the templates the entity can reach,
// each marked with where it lives as Batchquiri marks it. Greyed until Publish is ticked, or the job is published.
//
// The first part touches no page and returns plain values, so node runs it alone
// (tests/test_dashboard_publish_form.py). The second part, the fields, runs on the page and uses index.html's
// helpers ($, esc, api, store, destValues).
"use strict";

const PG_APP = { nuke: "Nuke", houdini: "Houdini" };
// Where a template lives, as Batchquiri marks it in its variant menu, and as a sentence says it.
const PG_MARK = { shot: "S", sequence: "(SQ)", asset: "(A)", project: "(P)", facility: "(F)" };
const PG_WHERE = { shot: "the shot", sequence: "its sequence", asset: "the asset", project: "the project",
                   facility: "the facility" };
const PG_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;          // a token of a publish's name; a step; a variant
const PG_NUMBERS = /^(\d{1,7})(?:-(\d{1,7})(?:x(\d{1,4}))?)?$/;   // 1001, 1001-1010, 1001-1010x3
const PG_NODE = /^\/?[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}$/;    // a Houdini render node: its name or its path
const PG_LAST = "comfyfarm.dispatch.last";                    // the template last dispatched from this browser
// What a publish is, in the line beside Publish when done: by the farm's own graph, or by a Nuke template.
const PG_ROAD = {
  graph: "each output its own publish, registered in ShotGrid, by the farm's publish graph on Tractor",
  template: "a Nuke template rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review" };

// ------------------------------------------------------------------------------------------------ no page
// Whether the farm's own graph publishes this workflow to that show: the shows publish.graph names, every show when
// it names none. A workflow no Nuke template publishes (geometry) has no other road, and the farm says so of a
// show that isn't one of them.
function pgByGraph(o, show) {
  const g = o && o.graph;
  if (!g) return false;
  const shows = (g.shows || []).map(s => String(s).trim().toLowerCase()).filter(Boolean);
  return !!g.only || !shows.length || shows.includes(String(show || "").trim().toLowerCase());
}

// An output's name as the pipeline joins it: its tokens in the flow's order, with dots. The step is the publish's.
function pgName(tokens, step, own = {}) {
  return Object.keys(tokens || {}).map(k =>
    (k === "step" ? step || tokens[k] : String(own[k] ?? "").trim() || tokens[k]) || "?").join(".");
}

// The outputs a finished job wrote, by the names the graph knows them under: its frames, each file of its geometry.
function pgWrote(job) {
  const out = (job && job.outputs) || {};
  return [...(out.frame_pattern_posix || out.frame_pattern ? ["frames"] : []),
          ...(((out.geometry || {}).outputs) || []).map(x => x.name).filter(Boolean)];
}

// The outputs table's rows, from a workflow's publish options: what the graph publishes, each ticked, then what it
// can't publish, with why. `wrote`: of a finished job, only what it wrote.
function pgOutputs(o, wrote = null) {
  const g = (o && o.graph) || {};
  const what = n => n === "frames" ? "The frames" : `The ${n}`;
  const rows = (g.outputs || []).map(x => ({ output: x.output, what: what(x.output), type: x.type,
                                             tokens: { ...(x.tokens || {}) }, own: {}, on: true, why: "" }));
  for (const x of g.left || [])
    rows.push({ output: x.output, what: what(x.output), type: "", tokens: {}, own: {}, on: false, why: x.why });
  return wrote ? rows.filter(r => wrote.includes(r.output)) : rows;
}

// What is wrong with the table as it stands, for the artist to read, or "".
function pgOutputsProblem(rows) {
  const can = rows.filter(r => !r.why);
  if (!can.some(r => r.on))
    return can.length ? "No output is ticked: nothing would be published. Tick one, or untick Publish when done."
                      : "The farm's publish graph can publish nothing of this job.";
  for (const r of can.filter(r => r.on))
    for (const [k, v] of Object.entries(r.own || {}))
      if (String(v).trim() && !PG_NAME.test(String(v).trim()))
        return `${r.what}: the name's ${k} is ${JSON.stringify(String(v).trim())}. Letters, digits, '_' and '-' `
             + "only, as it is part of the publish's name.";
  const names = new Map();
  for (const r of can.filter(r => r.on)) {
    const key = `${r.type} ${pgName(r.tokens, "", r.own)}`;
    if (names.has(key))
      return `${names.get(key)} and ${r.what.toLowerCase()} would both be published as ${key}, one a version of `
           + "the other: give one of them another name.";
    names.set(key, r.what);
  }
  return "";
}

// A token's menu under an output (decision 0335), as on the pipeline's Write nodes: the farm's own value first, then
// what is typed in the field now, then what this artist named that type's token before, newest first. `kept`:
// {"<type>|<token>": [values]}, as pgTokensKept leaves it.
function pgTokenMenu(row, token, kept) {
  const own = String((row.own || {})[token] ?? "").trim();
  return [...new Set([row.tokens[token], own, ...((kept || {})[`${row.type}|${token}`] || [])]
    .map(v => String(v ?? "").trim()).filter(v => v && PG_NAME.test(v)))];
}
// What is kept of the names an artist typed: each token of a ticked output that isn't the farm's own, newest first,
// eight a type's token at most. Steps are never kept: the step is the publish's.
const PG_TOKENS_KEPT = 8;
function pgTokensKept(kept, rows) {
  const out = { ...(kept || {}) };
  for (const r of rows.filter(r => r.on && !r.why))
    for (const [k, v] of Object.entries(r.own || {})) {
      const said = String(v ?? "").trim();
      if (k === "step" || !said || said === r.tokens[k] || !PG_NAME.test(said)) continue;
      const key = `${r.type}|${k}`;
      out[key] = [said, ...(out[key] || []).filter(x => x !== said)].slice(0, PG_TOKENS_KEPT);
    }
  return out;
}

// What the request says of the outputs: {name: false} leaves one out, {name: {tokens}} names one. null when every
// output is published under the farm's own name, which is what a request without `outputs` means.
function pgOutputsAsk(rows) {
  const out = {};
  for (const r of rows.filter(r => !r.why)) {
    const own = {};
    for (const [k, v] of Object.entries(r.own || {}))
      if (k !== "step" && String(v).trim() && String(v).trim() !== r.tokens[k]) own[k] = String(v).trim();
    if (!r.on) out[r.output] = false;
    else if (Object.keys(own).length) out[r.output] = { tokens: own };
  }
  return Object.keys(out).length ? out : null;
}

// The table as a request left it: `ask` is what pgOutputsAsk gave before (a job's earlier publish, a batch kept in
// the browser). An output it doesn't name is as the farm has it; one the graph can't publish stays unpublished.
function pgOutputsSet(rows, ask) {
  for (const r of rows) {
    const a = ask ? ask[r.output] : undefined;
    if (r.why || a === undefined || a === null) continue;
    if (a === false) r.on = false;
    else if (a && typeof a.tokens === "object" && a.tokens) {
      r.own = {};
      for (const [k, v] of Object.entries(a.tokens)) if (k in r.tokens && k !== "step") r.own[k] = String(v);
    }
  }
  return rows;
}

// The raw daily's tick (decision 0330): the pipeline's create_daily on the frames, once they are published. Offered
// only where the farm has it switched on and the workflow writes pictures (the options' graph.daily) and the frames
// are among the rows; `why` it can't be set as the table stands, "" when it can.
function pgDaily(o, rows) {
  const frames = (rows || []).find(r => r.output === "frames" && !r.why);
  if (!o || !o.graph || !o.graph.daily || !frames) return { offered: false, why: "" };
  return { offered: true,
           why: frames.on ? "" : "Tick the frames above: a raw daily is made of the published frames." };
}

// The templates a form offers: all the lookup found, or only the ones published on some levels. A batch whose rows
// go to different shots offers the project's and the facility's, which every one of them can reach.
function pgLevels(templates, levels = null) {
  return levels ? (templates || []).filter(t => levels.includes(t.level)) : templates || [];
}

// The table in one line, for a form that shows it only behind Choose… (a batch).
function pgOutputsSaidLine(rows) {
  const can = rows.filter(r => !r.why), on = can.filter(r => r.on);
  const named = on.filter(r => Object.entries(r.own || {}).some(([k, v]) =>
    k !== "step" && String(v).trim() && String(v).trim() !== r.tokens[k])).length;
  if (!can.length) return "";
  return (on.length === can.length ? "Every output is published" : `${on.length} of ${can.length} published`)
    + (named ? `, ${named === on.length && named > 1 ? "each" : named} under a name of your own.`
             : on.length ? ", under the farm's own names." : ".");
}

// The steps that have a template of a graph, and a step's variants with where each lives, from the lookup's list.
function pgSteps(templates, graph) {
  return [...new Set((templates || []).filter(t => t.graph === graph).map(t => t.step))];
}
function pgVariants(templates, graph, step) {
  return (templates || []).filter(t => t.graph === graph && t.step === step)
    .map(t => ({ variant: t.variant, level: t.level || "", mark: PG_MARK[t.level] || "",
                 name: t.name || `${step}.${graph}.${t.variant}` }));
}

// Where the picked template lives, as a sentence under the Variant menu.
function pgVariantSaid(templates, picked) {
  const v = pgVariants(templates, picked.graph, picked.step).find(x => x.variant === picked.variant);
  return v ? `The template published as ${v.name}${PG_WHERE[v.level] ? `, on ${PG_WHERE[v.level]}` : ""}.` : "";
}

// The template a form starts on: what was asked (a job's earlier dispatch), else the one this artist dispatched
// last, else the first graph that has a template, its first step and that step's `main`, or its first variant.
// `last`: {graph, nuke: {step, variant}, houdini: {step, variant}}.
function pgPick(templates, graphs, want = {}, last = {}) {
  const has = g => (templates || []).some(t => t.graph === g);
  const offered = graphs || [];
  const graph = [want.graph, last.graph].find(g => g && offered.includes(g) && has(g)) || offered.find(has)
    || [want.graph, last.graph].find(g => g && offered.includes(g)) || offered[0] || "";
  const mine = last[graph] || {}, steps = pgSteps(templates, graph);
  const step = [want.graph === graph ? want.step : "", mine.step].find(s => s && steps.includes(s)) || steps[0] || "";
  const variants = pgVariants(templates, graph, step).map(v => v.variant);
  const variant = [want.graph === graph && want.step === step ? want.variant : "",
                   mine.step === step ? mine.variant : ""].find(v => v && variants.includes(v))
    || variants.find(v => v.toLowerCase() === "main") || variants[0] || "";
  return { graph, step, variant };
}

// The graph and the step a form starts on before the pipeline is asked anything (decision 0333): what was asked (a
// job's earlier dispatch), else what this artist dispatched last, else the step the form publishes under when it is
// one of the farm's, else the first. `steps`: the farm's own (publish.steps); `own`: the form's Step field.
function pgStart(steps, graphs, want = {}, last = {}, own = "") {
  const offered = graphs || [], list = steps || [];
  const graph = [want.graph, last.graph].find(g => g && offered.includes(g)) || offered[0] || "";
  const mine = last[graph] || {};
  const step = (want.graph === graph && want.step) || mine.step || (list.includes(own) ? own : "") || list[0] || "";
  return { graph, step };
}

// The Step menu, there before the pipeline has said anything: the farm's steps, and in front of them a step that
// was asked, dispatched before, or found by the pipeline, when it isn't one of them.
function pgStepList(steps, ...also) {
  const list = (steps || []).map(String);
  const more = also.map(s => String(s ?? "").trim()).filter(s => s && !list.includes(s));
  return [...new Set([...more, ...list])];
}

// The variant a form has in mind for a step, if any: the one asked, else the one dispatched last from that step.
// The lookup of the step's templates is told, and reads that template's options with them.
function pgWanted(graph, step, want = {}, last = {}) {
  const mine = last[graph] || {};
  return (want.graph === graph && want.step === step && want.variant)
    || (mine.step === step && mine.variant) || "";
}

// What a form says of a step the pipeline has no template for. `steps`: the steps of that graph that do have one,
// which the lookup lists when it has read every template; null when it hasn't said.
function pgNoTemplate(graph, step, shot, steps = null) {
  const app = PG_APP[graph] || graph, have = (steps || []).filter(s => s !== step);
  if (steps && !have.length)
    return `The pipeline has no ${app} template published that ${shot} can reach. Publish one from ${app}, as for `
      + "Batchquiri.";
  const some = have.length > 12 ? `${have.slice(0, 12).join(", ")} and ${have.length - 12} more`
    : have.length > 1 ? `${have.slice(0, -1).join(", ")} and ${have[have.length - 1]}` : have[0];
  return `The pipeline has no ${app} template published for step ${step} that ${shot} can reach. `
    + (have.length ? `It has some for ${some}.` : "Pick another step.");
}

// A tick's published value: the pipeline's options files hold 1.0 and 0.0.
function pgTicked(value) {
  if (typeof value === "string") return ["1", "1.0", "true", "on", "yes"].includes(value.trim().toLowerCase());
  return !!value;
}

// A template's own options as the form shows them, at their published values: a tick, a menu or a line of text.
// One the template's author hid isn't shown; a heading is a label between the others.
function pgOptions(options) {
  const rows = [];
  for (const p of options || []) {
    if (!p || !p.name || p.hidden) continue;
    const label = p.label || p.name;
    if (p.type === "heading") { rows.push({ kind: "heading", name: p.name, label }); continue; }
    const items = (p.menu_items || []).filter(i => Array.isArray(i) && i.length >= 2).map(i => [String(i[0]), i[1]]);
    if (p.type === "checkbox") rows.push({ kind: "check", name: p.name, label, value: pgTicked(p.value) });
    else if (items.length) rows.push({ kind: "menu", name: p.name, label, value: p.value, items });
    else rows.push({ kind: "text", name: p.name, label, value: p.value == null ? "" : String(p.value) });
  }
  return rows;
}

// Whether the form's value of an option is another than the one it was published with.
function pgChanged(row, value) {
  if (value === undefined || row.kind === "heading") return false;
  return row.kind === "check" ? !!value !== row.value : String(value).trim() !== String(row.value ?? "").trim();
}

// What is sent of the options: only the ones changed, as Batchquiri sends them. A tick as true or false, a menu's
// item by its own value, a text as it is typed.
function pgOptionsAsk(rows, values = {}) {
  const out = {};
  for (const r of rows) {
    if (!pgChanged(r, values[r.name])) continue;
    const v = values[r.name];
    out[r.name] = r.kind === "check" ? !!v
      : r.kind === "menu" ? (r.items.find(i => String(i[1]) === String(v)) || [null, v])[1] : String(v).trim();
  }
  return out;
}

// The Frame range menu: the job's own frames first, which is what the farm sends when nothing is said, then the
// template's own (the flag left out) and Batchquiri's presets. `start` and `step-N` are written as numbers from
// the entity's own range, which only the lookup knows: `off` says why one can't be picked. `frames`: a finished
// job's, "1001-1084"; `without`: why the lookup gave no range ("which is switched off"), "" when it did; `range`:
// the entity's {start, end}.
function pgRanges(frames, without, range) {
  const whole = range && range.start != null ? ` (${range.start}-${range.end})` : "";
  const needs = without ? `needs the entity's own range, from the farm's lookup of the published templates, ${without}`
                        : "";
  return [
    { value: "", label: frames ? `The job's frames, ${frames}` : "The job's frames",
      help: "The frames this job writes: what the farm sends. A job with none, one mesh, leaves the range to the "
          + "template." },
    { value: "none", label: "None", help: "The flag is left out: the template's own range." },
    { value: "full", label: "full", help: `The entity's full range${whole}, as the graph reads it.` },
    { value: "fml", label: "fml", help: "The first, the middle and the last frame." },
    { value: "start", label: "start", help: "The first frame only.", off: needs },
    ...[3, 5, 10].map(n => ({ value: `step-${n}`, label: `step-${n}`, off: needs,
                              help: `Every ${n === 3 ? "third" : n === 5 ? "fifth" : "tenth"} frame of the full range.` })),
    { value: "numbers", label: "Numbers…", help: "Frames as Tractor takes them: 1001, 1001-1010 or 1001-1010x3." }];
}

// The request's `dispatch_template` from the form's values, {ask}, or {why} for the artist to read. Only what is
// set is sent: a flag left out is the graph's own default. `v`: {graph, step, variant, options (the changed ones),
// range, numbers, description, latest_workfile, disable_daily, chunk_size, render_node}.
function pgDispatchAsk(v) {
  const text = x => String(x ?? "").trim();
  const graph = text(v.graph), step = text(v.step), variant = text(v.variant);
  if (!PG_APP[graph]) return { why: "Dispatch template: pick the graph, Nuke or Houdini." };
  if (!step) return { why: "Dispatch template: pick the step of the template." };
  if (!PG_NAME.test(step)) return { why: `Dispatch template: ${JSON.stringify(step)} isn't a step's name.` };
  if (variant && !PG_NAME.test(variant))
    return { why: `Dispatch template: ${JSON.stringify(variant)} isn't a variant's name.` };
  const ask = { graph, step };
  if (variant) ask.variant = variant;
  for (const [name, value] of Object.entries(v.options || {}))
    if (typeof value === "string" && /[:"\\]/.test(value))
      return { why: `Dispatch template: option ${name} can't hold a colon, a double quote or a backslash, which `
                  + "the graph's list of options can't carry." };
  if (Object.keys(v.options || {}).length) ask.options = { ...v.options };
  if (v.range === "numbers") {
    const m = PG_NUMBERS.exec(text(v.numbers));
    if (!m) return { why: "Dispatch template: the frame range is numbers, 1001, 1001-1010 or 1001-1010x3." };
    if (m[2] != null && +m[2] < +m[1]) return { why: `Dispatch template: the frame range ${m[0]} ends before it starts.` };
    if (m[3] != null && +m[3] < 1) return { why: `Dispatch template: the frame range ${m[0]} steps by nothing.` };
    ask.frame_range = m[0];
  } else if (text(v.range)) ask.frame_range = text(v.range);
  const description = text(v.description).replace(/\s+/g, " ");
  if (description.length > 500)
    return { why: "Dispatch template: the description is too long (500 characters at most)." };
  if (description) ask.description = description;
  if (v.latest_workfile) ask.latest_workfile = true;
  if (graph === "nuke") {
    if (v.disable_daily) ask.disable_daily = true;
    if (text(v.chunk_size)) {
      const n = Number(text(v.chunk_size));
      if (!Number.isInteger(n) || n < 1 || n > 1000)
        return { why: "Dispatch template: the chunk size is a number of frames, 1 to 1000." };
      ask.chunk_size = n;
    }
  }
  if (graph === "houdini" && text(v.render_node)) {
    if (!PG_NODE.test(text(v.render_node)))
      return { why: `Dispatch template: ${JSON.stringify(text(v.render_node))} isn't a render node's name or path.` };
    ask.render_node = text(v.render_node);
  }
  return { ask };
}

// One line naming what is dispatched, for the form's summary: "Nuke · comp · aiReview (F) · the job's frames".
function pgDispatchSaid(ask, mark = "", changed = 0) {
  if (!ask) return "";
  const range = ask.frame_range === "none" ? "the template's own range" : ask.frame_range || "the job's frames";
  return [PG_APP[ask.graph] || ask.graph, ask.step, `${ask.variant || "main"}${mark ? ` ${mark}` : ""}`, range,
          changed ? `${changed} option${changed === 1 ? "" : "s"} changed` : ""].filter(Boolean).join(" · ");
}

// What is kept of a dispatch for the next form: the graph, and that graph's step and variant.
function pgRemember(last, ask) {
  return { ...(last || {}), graph: ask.graph, [ask.graph]: { step: ask.step, variant: ask.variant || "main" } };
}

// ------------------------------------------------------------------------------------------------ the page
// Each form by its ids' prefix (sp_: Submit, dp_: the Publish dialog, dt_: the Dispatch template dialog).
const pgForms = {};
const pgLast = () => { try { return JSON.parse(store.get(PG_LAST) || "{}") || {}; } catch { return {}; } };

// The outputs table's place among a publish's fields, and the Dispatch template block's after them.
// The raw daily's tick goes with the outputs: it is made of one of them.
function pgOutputsSlot(px) {
  return `<div class="pgouts" id="${px}outs" hidden></div><div class="pgdaily" id="${px}daily" hidden></div>`;
}
function pgDispatchSlot(px) { return `<div class="pgdsp" id="${px}dsp" hidden></div>`; }

// The show and the entity a form publishes to: its fields, else what the input path names.
function pgEntity(px) {
  const f = pgForms[px], v = destValues(px), h = f.hint() || {};
  const shot = v.shot || h.shot || h.asset || "";
  return { show: v.show || h.show || "", shot, kind: v.shot ? v.kind : shot ? (h.shot ? "shot" : "asset") : null };
}

// The entity a form's templates are asked for: the one it was wired with (a published publish's own, or a function
// that says it now: a batch's), else the form's fields.
function pgWhere(px) {
  const f = pgForms[px];
  return typeof f.entity === "function" ? f.entity() : (f.entity ? f.entity : pgEntity(px));
}
// The levels a form offers templates of: null for all of them.
function pgOffers(f) { return (typeof f.levels === "function" ? f.levels() : f.levels) || null; }
// What the lookup found for the picked step, of the levels the form offers.
function pgTemplates(px) {
  const f = pgForms[px], found = f.dsp.found;
  return pgLevels((found && found.ok && found.templates) || [], pgOffers(f));
}
// A field's box, filled once per kind of field: the same field isn't made again while the form is drawn over, so it
// keeps the focus and what is being typed in it. True when the field is a new one, to be listened to.
const pgDrawn = new WeakMap();
function pgBox(box, html) {
  if (pgDrawn.get(box) === html && box.firstChild) return false;
  pgDrawn.set(box, html);
  box.innerHTML = html;
  return true;
}
// A turning ring beside a line that says what the farm is waiting on.
const PG_SPIN = '<span class="spin" aria-hidden="true"></span>';
// A note of the lookup's that is about one template's options: said with the options, not over the menus.
const PG_OPTNOTE = /^The options of /;

// Wire a form's publish fields: `o` the workflow's publish options, `hint` what the input path names (or a
// function that says it now: Submit's changes as the path is typed), `job` a
// finished job (the outputs it wrote, its frames), `want` a dispatch asked before and `outputs` what was asked of
// the outputs before, `on` the Dispatch template tick set from the start, `enabled()` whether Publish is ticked
// (Submit), `only` "dispatch" for the dialog of a publish that is published already, `entity` that publish's own
// and `frames` the frames it published. For a batch: `entity` and `levels` as functions (pgWhere, pgTemplates),
// `compact` the outputs as one line with Choose…, `tick` the line beside the Dispatch template tick, `unreached`
// the line for levels that leave no template, and `changed()` called when what the form asks may have changed.
// `daily`: the raw daily's tick as a form kept it (a batch).
function pgWire(px, o, more = {}) {
  const hint = typeof more.hint === "function" ? more.hint : () => more.hint || {};
  const f = pgForms[px] = { o, hint, job: more.job || null, want: { ...(more.want || {}) }, only: more.only,
                            enabled: more.enabled || (() => true), entity: more.entity || null,
                            frames: more.frames || "", levels: more.levels || null, compact: !!more.compact,
                            tick: more.tick || "", changed: more.changed || null, open: false,
                            unreached: more.unreached || "",
                            rows: pgOutputsSet(pgOutputs(o, more.job ? pgWrote(more.job) : null), more.outputs),
                            edit: null, daily: !!more.daily,
                            dsp: { on: !!more.only || !!more.on, values: {}, found: null, options: {}, seq: 0,
                                   more: false, picked: null, range: "", numbers: "", byStep: {}, known: null } };
  // A field of the page that outlives its form (the Automate tab's step) is listened to once.
  const once = (id, events, fn) => {
    const el = $("#" + px + id);
    if (!el || el.dataset.pgWired) return;
    el.dataset.pgWired = "1";
    for (const e of events) el.addEventListener(e, fn);
  };
  for (const id of ["show", "shot"]) once(id, ["input", "change"], () => pgRoad(px));
  once("step", ["change"], () => pgDrawOutputs(px));
  // Wired again over the fields another workflow left (a batch keeps its block while the workflow changes): the
  // two ticks are drawn afresh, so each shows and sets this form's own.
  for (const id of ["daily", "dsp"]) { const el = $("#" + px + id); if (el) el.innerHTML = ""; }
  pgRoad(px, true);
  return f;
}

// Which road the form shows: the graph's (the outputs, Dispatch template) or the Nuke template's.
function pgRoad(px, first = false) {
  const f = pgForms[px];
  if (!f) return;
  const where = pgWhere(px), graph = f.only ? true : pgByGraph(f.o, where.show);
  const key = `${graph}|${where.show}|${where.shot}|${where.kind}`;
  if (!first && key === f.key) return;
  const moved = f.key && key.split("|").slice(1).join("|") !== f.key.split("|").slice(1).join("|");
  f.key = key; f.graph = graph;
  const tpl = $("#" + px + "tplRow"), outs = $("#" + px + "outs"), note = $("#" + px + "road");
  const lead = $("#" + px + "tplLead");
  if (lead) lead.hidden = graph;
  if (tpl) tpl.hidden = graph;
  if (outs) outs.hidden = !graph;
  if (note) note.innerHTML = pgRoadNote(f.o, graph, where.show);
  const tick = $("#" + px + "tickHelp");           // Submit's tick says in a line what the publish is
  if (tick) tick.textContent = graph ? PG_ROAD.graph : PG_ROAD.template;
  const dry = $("#" + px + "dry"), dryHelp = $("#" + px + "dryHelp");
  if (dry) {
    const forced = f.o.dry_run || (graph && f.o.graph.dry_run);
    if (forced) dry.checked = true;
    else if (dry.disabled) dry.checked = false;
    dry.disabled = !!forced;
    if (dryHelp) dryHelp.textContent = f.o.dry_run ? "publish.dry_run is on in the manager's config"
      : graph ? (f.o.graph.dry_run ? "publish.graph.dry_run is on in the manager's config: " : "")
              + "the pipeline checks every file and name on a blade; nothing is published and no template is dispatched"
      : "Daiquiri checks it, nothing goes to Tractor";
  }
  if (graph) pgDrawOutputs(px);
  pgDrawDaily(px);
  pgDrawDispatch(px, moved);
}

// One line on the road, above the fields.
function pgRoadNote(o, graph, show) {
  const g = o.graph;
  if (!g) return "";
  const shows = (g.shows || []).join(", ");
  if (graph)
    return "The farm's own publish graph publishes each output as it is, a publish of its own registered in ShotGrid"
      + (g.only && shows ? `, in ${esc(shows)}.` : ".")
      + (g.dry_run ? " For now every such publish is a dry run: the pipeline checks it on a blade and nothing is "
                   + "published (publish.graph.dry_run)." : "");
  const not = `${show ? `${esc(show)} isn't a show` : "No show is named yet, so this isn't one"} the farm's own publish `
    + `graph publishes to (${esc(shows)})`;
  // The other road needs a Nuke template of the workflow's: without one nothing can publish there.
  if (o.no_template) return `${not}, and the other road needs a Nuke template. ${esc(o.no_template)}`;
  return `${not}: a Nuke template is rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review.`;
}

// ---- the outputs
function pgDrawOutputs(px) {
  const f = pgForms[px], box = $("#" + px + "outs");
  if (!f || !box || !f.graph) return;
  const g = f.o.graph || {}, step = $("#" + px + "step")?.value || "";
  if (f.compact && !f.open) {                     // a batch: one line, the table behind Choose…
    const can = f.rows.filter(r => !r.why), on = can.filter(r => r.on);
    box.innerHTML = `<span class="lbl">Outputs · each its own publish</span>
      <div class="pgline">${can.map(r => `<span class="pgchip${r.on ? "" : " off"}">${esc(r.what.toLowerCase())} <span class="mono">${esc(r.type)}</span></span>`).join("")
        || '<span class="help">Nothing of this workflow is one the graph publishes.</span>'}
        ${can.length ? `<button type="button" class="small" data-choose aria-expanded="false">Choose…</button>` : ""}</div>
      <span class="help">${esc(pgOutputsSaidLine(f.rows))}</span>
      <span class="help warn" id="${px}outsWhy" role="status"></span>`;
    box.onchange = box.oninput = null;
    box.onclick = e => { if (e.target.closest("[data-choose]")) { f.open = true; pgDrawOutputs(px); box.querySelector("input")?.focus(); } };
    pgOutputsSaid(px);
    return;
  }
  const rows = f.rows.map(r => {
    if (r.why)
      return `<div class="pgrow off" role="row"><span role="cell">${esc(r.what)}</span>
        <span role="cell" class="help">not published</span><span role="cell" class="help">${esc(r.why)}</span><span role="cell"></span></div>`;
    const toks = Object.keys(r.tokens).filter(k => k !== "step");
    return `<div class="pgrow${r.on ? "" : " off"}" role="row">
        <label class="check flat" role="cell"><input type="checkbox" data-out="${esc(r.output)}"${r.on ? " checked" : ""}> ${esc(r.what)}</label>
        <span role="cell" class="mono">${esc(r.type)}</span>
        <span role="cell" class="mono pgname" data-nameof="${esc(r.output)}" title="${esc(`${r.type} is named ${Object.keys(r.tokens).map(k => `{${k}}`).join(".")}: the step is the Step field above`)}">${esc(pgName(r.tokens, step, r.own))}</span>
        <span role="cell"></span>
      </div>` + (toks.length ? `<div class="pgedit pgnames${r.on ? "" : " off"}" data-names="${esc(r.output)}">
        <div class="pgtoks">${toks.map(k => `<label class="mono">${esc(k)}${inComboHtml(`${px}tok_${r.output}_${k}`,
          `data-tok="${esc(r.output)}|${esc(k)}" maxlength="64"`, r.own[k] ?? r.tokens[k], r.tokens[k], `${r.what}: ${k}`)}</label>`).join("")}</div>
      </div>` : "");
  }).join("");
  const frames = f.rows.find(r => r.output === "frames" && !r.why);
  box.innerHTML = `<span class="lbl">Outputs · each its own publish</span>
    <div class="pgtable" role="table" aria-label="Outputs">
      <div class="pgrow pghead" role="row"><span role="columnheader">Output</span><span role="columnheader">Publish type</span><span role="columnheader">Publish name</span><span role="columnheader"></span></div>
      ${rows || '<div class="pgrow off" role="row"><span role="cell" class="help">Nothing of this workflow is one the graph publishes.</span></div>'}
    </div>
    ${frames && g.workfile ? `<span class="help" id="${px}wfNote"${frames.on ? "" : " hidden"}>With the frames goes a Nuke script that recreates this job (its inputs, prompt and every setting), published as their workfile.</span>` : ""}
    ${g.link_inputs ? '<span class="help">Each publish is linked in ShotGrid to the publishes among the job\'s inputs.</span>' : ""}
    ${f.compact ? '<div><button type="button" class="small" data-choose aria-expanded="true">Done</button></div>' : ""}
    <span class="help warn" id="${px}outsWhy" role="status"></span>`;
  // Each token an editable menu (decision 0335): typed, or picked from the farm's value and the artist's earlier ones.
  for (const input of box.querySelectorAll("[data-tok]")) {
    const [name, tok] = input.dataset.tok.split("|");
    const row = f.rows.find(r => r.output === name);
    inCombo(input, input.parentElement.querySelector(".pop"), () => pgTokenMenu(row, tok, pgTokensLast()),
            () => "Not one of these: it is kept as typed.");
  }
  box.onchange = e => {
    if (e.target.dataset.tok) { pgTokensKeep(f.rows); return; }
    const name = e.target.dataset.out;
    if (name == null) return;
    f.rows.find(r => r.output === name).on = e.target.checked;
    e.target.closest(".pgrow").classList.toggle("off", !e.target.checked);
    box.querySelector(`[data-names="${CSS.escape(name)}"]`)?.classList.toggle("off", !e.target.checked);
    if (name === "frames" && $("#" + px + "wfNote")) $("#" + px + "wfNote").hidden = !e.target.checked;
    pgOutputsSaid(px);
    pgDispatchCan(px);
  };
  box.oninput = e => {
    const [name, tok] = (e.target.dataset.tok || "").split("|");
    if (!tok) return;
    const row = f.rows.find(r => r.output === name);
    row.own[tok] = e.target.value;
    box.querySelector(`[data-nameof="${CSS.escape(name)}"]`).textContent = pgName(row.tokens, $("#" + px + "step")?.value || "", row.own);
    pgOutputsSaid(px);
  };
  box.onclick = e => { if (e.target.closest("[data-choose]")) { f.open = false; pgDrawOutputs(px); } };
  pgOutputsSaid(px);
}
// The names an artist typed, kept in the browser for the tokens' menus (decision 0335).
const PG_TOKENS = "comfyfarm.publish.tokens";
const pgTokensLast = () => { try { return JSON.parse(store.get(PG_TOKENS) || "{}") || {}; } catch { return {}; } };
function pgTokensKeep(rows) { store.set(PG_TOKENS, JSON.stringify(pgTokensKept(pgTokensLast(), rows))); }
function pgOutputsSaid(px) {
  const f = pgForms[px], why = $("#" + px + "outsWhy");
  if (why) why.textContent = pgOutputsProblem(f.rows);
  pgDrawDaily(px);                  // made of the frames: greyed while they are left out
  pgTold(px);
}

// ---- the raw daily
const PG_DAILY = "the frames as they are, sent to dailies once they are published: the pipeline's create_daily on "
  + "Tractor, with no template";
function pgDrawDaily(px) {
  const f = pgForms[px], slot = $("#" + px + "daily");
  if (!f || !slot) return;
  const d = pgDaily(f.o, f.rows);
  slot.hidden = !f.graph || !d.offered;
  if (slot.hidden) return;
  if (!$("#" + px + "dailyOn")) {
    slot.innerHTML = `<label class="check flat"><input type="checkbox" id="${px}dailyOn"${f.daily ? " checked" : ""}> <span class="pgtick">Raw daily</span>
      <span class="help" id="${px}dailyHelp"></span></label>`;
    $("#" + px + "dailyOn").onchange = e => { f.daily = e.target.checked; pgTold(px); };
  }
  const tick = $("#" + px + "dailyOn");
  tick.disabled = !!d.why;
  tick.closest("label").classList.toggle("off", !!d.why);
  $("#" + px + "dailyHelp").textContent = d.why || PG_DAILY;
}
// Whether the form asks for one now: ticked, and the frames it is made of are published.
function pgDailyOn(px) {
  const f = pgForms[px];
  if (!f || !f.graph || !f.daily || !$("#" + px + "dailyOn")) return false;
  const d = pgDaily(f.o, f.rows);
  return d.offered && !d.why;
}
// What the form asks may have changed: a form that keeps it (a batch, for its rows) is told.
function pgTold(px) { const f = pgForms[px]; if (f && f.changed) f.changed(); }

// ---- Dispatch template
// Whether the tick can be set now, and why not.
function pgDispatchWhy(px) {
  const f = pgForms[px], g = f.o.graph;
  if (f.only) return "";
  if (!g || !f.graph) return "Follows a publish by the farm's own publish graph, which doesn't publish to this show.";
  if (!f.enabled()) return "Needs Publish when done: the template reads what is published.";
  if (!f.rows.some(r => r.on && !r.why)) return "Tick an output above: the template reads what is published.";
  return "";
}
function pgDispatchCan(px) {
  const f = pgForms[px], tick = $("#" + px + "dspOn"), box = $("#" + px + "dspBox"), help = $("#" + px + "dspHelp");
  if (!f || !tick) return;
  const why = pgDispatchWhy(px);
  tick.disabled = !!why;
  tick.closest("label").classList.toggle("off", !!why);
  help.textContent = why || f.tick || "after the publish, as Batchquiri does: a template published for Nuke or "
    + "Houdini, on Tractor, which reads what was just published and sends its own daily";
  const open = !why && !!(f.only || tick.checked);
  if (box.hidden === open) {
    box.hidden = !open;
    if (open) pgLoadTemplates(px);
  }
}

function pgDrawDispatch(px, moved = false) {
  const f = pgForms[px], slot = $("#" + px + "dsp");
  if (!f || !slot) return;
  const g = f.o.graph, offered = (g && g.dispatch_template) || [];
  // Not on a Nuke template's road, and not while the farm has it switched off: a form offers what can be asked.
  slot.hidden = !f.only && (!g || !f.graph || !offered.length);
  if (slot.hidden) return;
  if (!$("#" + px + "dspOn")) {
    slot.innerHTML = `<label class="check flat"${f.only ? " hidden" : ""}><input type="checkbox" id="${px}dspOn"${f.dsp.on ? " checked" : ""}> <span class="pgtick">Dispatch template</span>
        <span class="help" id="${px}dspHelp"></span></label>
      <div class="pubbox" id="${px}dspBox" hidden>
        <div class="pgf"><span class="lbl" id="${px}dGraphLbl">Graph</span>
          <div class="kinds" id="${px}dGraph" role="group" aria-labelledby="${px}dGraphLbl">${offered.map(k =>
            `<button type="button" data-graph="${esc(k)}" aria-pressed="false">${esc(PG_APP[k] || k)}</button>`).join("")}</div></div>
        <label>Step of the template<span id="${px}dStepBox"></span></label>
        <label>Variant<span class="inrow"><span id="${px}dVariantBox" class="pggrow"></span><button type="button" class="small" id="${px}dReload" title="Ask the pipeline again (a template was just published)" aria-label="Ask the pipeline for this step's templates again">↻</button></span><span class="help" id="${px}dVarHelp" role="status"></span></label>
        <div class="help wide" id="${px}dNote" role="status"></div>
        <div class="pgopts wide" id="${px}dOpts"></div>
        <label>Frame range<select id="${px}dRange"></select><span class="help" id="${px}dRangeHelp"></span></label>
        <label id="${px}dNumbersRow" hidden>Frames<input class="mono" id="${px}dNumbers" placeholder="1001-1010x3" autocomplete="off" spellcheck="false"></label>
        <label class="wide">Description of the dispatch<input id="${px}dDesc" maxlength="500" placeholder="the publish's own description"></label>
        <div class="wide pgmorehead"><button type="button" class="small" id="${px}dMore" aria-expanded="false" aria-controls="${px}dMoreBox">More…</button>
          <span class="help">Batchquiri's other columns, at its defaults unless opened</span></div>
        <div class="pgmore wide" id="${px}dMoreBox" hidden>
          <label class="check flat"><input type="checkbox" id="${px}dLatest"> Latest workfile
            <span class="help">render the entity's latest published workfile of this step in place of the template</span></label>
          <label class="check flat" data-only="nuke"><input type="checkbox" id="${px}dNoDaily"> No daily
            <span class="help">skip the Version the Nuke graph sends on its own</span></label>
          <label data-only="nuke">Chunk size<input type="number" id="${px}dChunk" min="1" max="1000" placeholder="3"><span class="help">frames a Tractor task; the graph's own when left empty</span></label>
          <label data-only="houdini">Render node<input class="mono" id="${px}dNode" placeholder="the template's own" autocomplete="off" spellcheck="false"><span class="help">a ROP to render in place of the template's</span></label>
        </div>
        <div class="help wide" id="${px}dSaid"></div>
      </div>`;
    const w = f.want || {};
    if (w.description) $("#" + px + "dDesc").value = w.description;
    if (w.latest_workfile) $("#" + px + "dLatest").checked = true;
    if (w.disable_daily) $("#" + px + "dNoDaily").checked = true;
    if (w.chunk_size) $("#" + px + "dChunk").value = w.chunk_size;
    if (w.render_node) $("#" + px + "dNode").value = w.render_node;
    if (w.frame_range) {
      const preset = ["none", "full", "fml", "start"].includes(w.frame_range) || /^step-(3|5|10)$/.test(w.frame_range);
      f.dsp.range = w.frame_range === "job" ? "" : preset ? w.frame_range : "numbers";
      if (f.dsp.range === "numbers") f.dsp.numbers = w.frame_range;
    }
    if (w.latest_workfile || w.disable_daily || w.chunk_size || w.render_node) f.dsp.more = true;
    $("#" + px + "dspOn").onchange = e => { f.dsp.on = e.target.checked; pgDispatchCan(px); pgTold(px); };
    $("#" + px + "dGraph").onclick = e => {
      const k = e.target.closest("button")?.dataset.graph;
      if (k) pgPicked(px, { graph: k });
    };
    $("#" + px + "dReload").onclick = () => pgLoadTemplates(px, true);
    $("#" + px + "dRange").onchange = e => { f.dsp.range = e.target.value; pgDrawRange(px); pgSaid(px); };
    $("#" + px + "dNumbers").oninput = e => { f.dsp.numbers = e.target.value; pgSaid(px); };
    $("#" + px + "dMore").onclick = () => { f.dsp.more = !f.dsp.more; pgDrawMore(px); };
    $("#" + px + "dOpts").addEventListener("input", e => pgOptionSet(px, e.target));
    $("#" + px + "dOpts").addEventListener("change", e => pgOptionSet(px, e.target));
  } else if (moved) {
    f.dsp.found = null;                 // another show or entity: its own templates
    f.dsp.seq++;                        // and what was being asked of the last one is no answer any more
    clearTimeout(f.dsp.timer);
    if (!$("#" + px + "dspBox").hidden) {
      if (f.dsp.picked) pgDrawTemplates(px);            // the fields wait, and say so, while the name is typed
      f.dsp.timer = setTimeout(() => pgLoadTemplates(px), 700);
    }
    pgTold(px);                         // until they are here the form can't be sent
  }
  pgDispatchCan(px);
}

// The lookup (decision 0333). The Step menu is the farm's own list, there at once; the pipeline is asked for the
// picked step's templates alone, a smaller question than every template of the entity, and with them come the
// entity's frame range and the options of the template the form starts on. What a step answered is kept while the
// form is open, so going back to it asks nothing.
async function pgLoadTemplates(px, refresh = false) {
  const f = pgForms[px];
  if (!f || !$("#" + px + "dspBox") || $("#" + px + "dspBox").hidden) return;
  const d = f.dsp, where = pgWhere(px), seq = ++d.seq;
  const offered = (f.o.graph && f.o.graph.dispatch_template) || [];
  if (!d.picked)
    d.picked = { ...pgStart(f.o.steps, offered, f.want, pgLast(), $("#" + px + "step")?.value || ""), variant: "" };
  const p = d.picked, entity = `${where.show}|${where.shot}|${where.kind}`, key = `${entity}|${p.graph}/${p.step}`;
  if (d.foundFor !== entity) { d.foundFor = entity; d.byStep = {}; d.known = null; }
  if (!where.show || !where.shot || !p.step) {
    d.found = { ok: false, find: true, typed: true,
                why: where.show && where.shot
                  ? "Pick the template's step, and type or pick its variant as Batchquiri lists it."
                  : "Fill in Show and Publish to: the templates offered are the ones that shot or asset can reach." };
    pgDrawTemplates(px);
    return;
  }
  if (refresh) for (const k of Object.keys(d.options)) if (k.startsWith(key + "/")) delete d.options[k];
  if (d.byStep[key] && !refresh) { d.found = d.byStep[key]; pgDrawTemplates(px); return; }
  d.found = null;
  pgDrawTemplates(px);                  // the menus as they stand, waiting, with why
  let found;
  try {
    const q = new URLSearchParams({ show: where.show, shot: where.shot, graph: p.graph, step: p.step,
                                    of_step: "true" });
    const wanted = pgWanted(p.graph, p.step, f.want, pgLast());
    if (where.kind) q.set("kind", where.kind);
    if (wanted && PG_NAME.test(wanted)) q.set("variant", wanted);
    if (refresh) q.set("refresh", "true");
    found = await api("/api/v1/publish/dispatch-templates?" + q);
  } catch (err) { found = { ok: false, find: true, why: err.message }; }
  if (pgForms[px] !== f || !$("#" + px + "dspBox")) return;
  if (found.ok && d.foundFor === entity) {              // kept even when another step was picked meanwhile
    d.byStep[key] = found;
    // the entity's own range, and which steps have a template where the lookup read them all
    d.known = { range: found.range, steps: { ...(d.known && d.known.steps) } };
    if (found.steps) d.known.steps[p.graph] = found.steps;
  }
  if (seq !== d.seq) return;                            // another step or entity was asked since
  d.found = found;
  pgDrawTemplates(px);
}

// The Graph, Step and Variant fields as the lookup stands: waiting for it, its templates to pick from, or typed
// fields where it gave nothing to pick from.
function pgDrawTemplates(px) {
  const f = pgForms[px], d = f.dsp, found = d.found, note = $("#" + px + "dNote"), p = d.picked;
  const where = pgWhere(px), reload = $("#" + px + "dReload");
  reload.disabled = !found;
  if (!found) {                                         // asked, not answered yet: the Step menu is there already
    d.typed = d.loose = false;
    note.className = "help wide"; note.textContent = "";
    pgDrawPick(px);
    return;
  }
  const templates = pgTemplates(px), last = pgLast();
  const wanted = p.variant || pgWanted(p.graph, p.step, f.want, last);
  d.typed = !found.ok;                                  // the step and the variant typed: nothing to pick from
  // A form whose rows go to several entities offers the levels they all reach. A step with no template there may
  // have one on each row's own shot, which this lookup didn't ask about: its variant is typed.
  d.loose = !!found.ok && !templates.length && !!pgOffers(f);
  d.picked = { graph: p.graph, step: p.step,
               variant: templates.length ? pgPick(templates, [p.graph], { ...p, variant: wanted }, last).variant
                 : d.typed || d.loose ? wanted : "" };
  // A lookup that failed is a warning; one switched off, or with no entity to ask about yet, is how things are.
  note.className = "help wide" + (found.ok || found.typed || found.find === false ? "" : " warn");
  note.textContent = found.ok
    ? (templates.length ? (found.notes || []).filter(n => !PG_OPTNOTE.test(n)).join(" ")
       : d.loose ? f.unreached || "No template of this step is published on the project or the facility, which every "
                                + "row can reach. Type the variant of one that each row's own shot or asset has."
       : pgNoTemplate(p.graph, p.step, where.shot, found.steps || null))
    : found.find === false
      ? "The farm isn't asking the pipeline which templates are published (publish.graph.dispatch_template.find): "
        + "pick the template's step, and type or pick its variant as Batchquiri lists it."
      : found.typed ? found.why
      : `${found.why || "The pipeline couldn't be asked for the templates."} Pick the template's step, and type or pick its variant as Batchquiri lists it: the farm dispatches it as typed.`;
  reload.hidden = found.find === false;                 // nothing to ask again where the lookup is off
  pgDrawPick(px);
}

// The pick as it stands: the pressed graph, the Step menu, the step's variants, then that template's options.
function pgDrawPick(px) {
  const f = pgForms[px], d = f.dsp, found = d.found, p = d.picked;
  const templates = pgTemplates(px), where = pgWhere(px);
  for (const b of $("#" + px + "dGraph").querySelectorAll("button"))
    b.setAttribute("aria-pressed", String(b.dataset.graph === p.graph));
  const stepBox = $("#" + px + "dStepBox"), varBox = $("#" + px + "dVariantBox"), help = $("#" + px + "dVarHelp");
  // What is being typed in a field is the artist's: only a field they aren't in is set.
  const set = (id, value) => { const el = $("#" + px + id); if (document.activeElement !== el) el.value = value; };
  // The Step is always a menu of the farm's own steps (Peter, 14 December): with the steps the pipeline named, and
  // a step asked before that isn't one of them, where there is something to pick from.
  const known = !d.typed && d.known && d.known.steps && d.known.steps[p.graph] || [];
  const steps = pgStepList(f.o.steps, p.step, ...known);
  if (pgBox(stepBox, `<select id="${px}dStep" aria-label="Step of the template">${steps.map(s => `<option>${esc(s)}</option>`).join("")}</select>`))
    $("#" + px + "dStep").onchange = e => pgPicked(px, { step: e.target.value });
  $("#" + px + "dStep").value = p.step;
  if (d.typed || d.loose) {
    // Nothing the pipeline listed to pick from: a field to type in, with a menu of the variants the farm knows of
    // for this step (Peter, 14 December).
    if (pgBox(varBox, inComboHtml(`${px}dVariantPop`, `id="${px}dVariant" maxlength="64"`, p.variant, "main",
                                  "Variant"))) {
      const input = $("#" + px + "dVariant");
      inCombo(input, input.parentElement.querySelector(".pop"), () => pgVariantMenu(px),
              () => "Not one the farm knows of: it is dispatched as typed.");
      input.oninput = e => { d.picked = { ...d.picked, variant: e.target.value.trim() }; pgSaid(px); };
    }
    set("dVariant", p.variant);
  } else if (!found) {
    pgBox(varBox, `<select id="${px}dVariant" disabled aria-busy="true"><option>Fetching…</option></select>`);
  } else if (!templates.length) {
    pgBox(varBox, `<select id="${px}dVariant" disabled><option value="">none published</option></select>`);
  } else {
    if (pgBox(varBox, `<select id="${px}dVariant">${pgVariants(templates, p.graph, p.step).map(v =>
          `<option value="${esc(v.variant)}" title="${esc(PG_WHERE[v.level] ? `published on ${PG_WHERE[v.level]}` : "")}">${esc(v.variant)}${v.mark ? `  ${esc(v.mark)}` : ""}</option>`).join("")}</select>`))
      $("#" + px + "dVariant").onchange = e => pgPicked(px, { variant: e.target.value });
    $("#" + px + "dVariant").value = p.variant;
  }
  if (!found)
    help.innerHTML = `${PG_SPIN}Asking the pipeline for the ${esc(PG_APP[p.graph] || p.graph)} templates of step `
      + `${esc(p.step)}${where.shot ? ` that ${esc(where.shot)} can reach` : ""}. This takes a few seconds.`;
  else help.textContent = d.typed || d.loose ? "" : pgVariantSaid(templates, p);
  pgDrawRange(px);
  pgDrawMore(px);
  pgLoadOptions(px);
  pgSaid(px);
}

// The variants the Variant menu offers where it is typed: the one picked, the one a job or this artist dispatched
// last under the step, main, and the step's variants any answer of this form listed.
function pgVariantMenu(px) {
  const f = pgForms[px], d = f.dsp, p = d.picked, seen = [];
  for (const [k, found] of Object.entries(d.byStep || {}))
    if (k.endsWith(`|${p.graph}/${p.step}`) && found.ok)
      seen.push(...pgVariants(found.templates || [], p.graph, p.step).map(v => v.variant));
  return [...new Set([p.variant, pgWanted(p.graph, p.step, f.want, pgLast()), "main", ...seen]
    .map(v => String(v || "").trim()).filter(v => v && PG_NAME.test(v)))];
}

// A graph, a step or a variant was picked: what hangs under it follows. Another graph or step has its own
// templates, asked of the pipeline unless that step was asked before.
function pgPicked(px, change) {
  const f = pgForms[px], d = f.dsp;
  if (change.variant != null) d.picked = { ...d.picked, variant: change.variant };
  else if (d.typed) {
    const last = pgLast()[change.graph] || {};
    d.picked = change.graph ? { graph: change.graph, step: last.step || d.picked.step, variant: last.variant || "" }
                            : { ...d.picked, ...change };
  } else {
    d.picked = { graph: change.graph || d.picked.graph, step: change.step || d.picked.step, variant: "" };
    pgLoadTemplates(px);
    return;
  }
  pgDrawPick(px);
}

function pgDrawRange(px) {
  const f = pgForms[px], d = f.dsp, sel = $("#" + px + "dRange"), found = d.found || {};
  const out = (f.job && f.job.outputs) || {};
  const frames = out.first != null ? `${out.first}-${out.last ?? out.first}` : f.frames || "";
  // The range is the entity's, whichever step was asked about: what one answer said holds while another is awaited.
  const known = found.ok ? found : d.found ? null : d.known;
  const without = known ? "" : !d.found ? "which is still being asked" : found.find === false ? "which is switched off"
    : found.typed ? "which has no shot or asset to ask about yet" : "which gave no answer";
  const ranges = pgRanges(frames, without, known && known.range);
  if (d.found && ranges.find(r => r.value === d.range)?.off) d.range = "";      // an answer is in, and it has none
  sel.innerHTML = ranges.map(r => `<option value="${esc(r.value)}"${r.value === d.range ? " selected" : ""}${r.off ? ` disabled title="${esc(r.off)}"` : ""}>${esc(r.label)}</option>`).join("");
  $("#" + px + "dRangeHelp").textContent = ranges.find(r => r.value === d.range)?.help || "";
  $("#" + px + "dNumbersRow").hidden = d.range !== "numbers";
  if (d.range === "numbers" && $("#" + px + "dNumbers").value !== d.numbers) $("#" + px + "dNumbers").value = d.numbers;
}

function pgDrawMore(px) {
  const f = pgForms[px], d = f.dsp, box = $("#" + px + "dMoreBox"), b = $("#" + px + "dMore");
  box.hidden = !d.more;
  b.setAttribute("aria-expanded", String(d.more));
  b.textContent = d.more ? "Less" : "More…";
  for (const el of box.querySelectorAll("[data-only]")) el.hidden = el.dataset.only !== d.picked?.graph;
}

// The picked template's own options. Those of the template a form starts on come with the step's templates; another
// variant's are asked of the pipeline once and kept while the form is open.
async function pgLoadOptions(px) {
  const f = pgForms[px], d = f.dsp, p = d.picked, box = $("#" + px + "dOpts");
  const where = pgWhere(px), found = d.found;
  const key = `${d.foundFor}|${p.graph}/${p.step}/${p.variant}`;
  const head = '<span class="lbl">Options of this template</span>';
  d.optKey = key;
  if (!found) { box.innerHTML = `${head}<span class="help">Listed with the step's templates.</span>`; return; }
  if (d.typed || d.loose || !found.ok || !p.step || !p.variant) { box.innerHTML = ""; return; }
  const got = (answer, why) => {
    d.options[key] = { rows: answer.ok ? pgOptions(answer.options) : [], listed: !!(answer.ok && answer.options),
                       why };
    const w = f.want;
    if (!w.used && w.options && `${w.graph}/${w.step}/${w.variant}` === `${p.graph}/${p.step}/${p.variant}`) {
      d.values[key] = { ...w.options };              // a job's earlier dispatch: its changed options, once
      w.used = true;
    }
  };
  const of = found.options_of;
  if (!d.options[key] && of && of.graph === p.graph && of.step === p.step && of.variant === p.variant)
    got(found, (found.notes || []).filter(n => PG_OPTNOTE.test(n)).join(" "));
  if (!d.options[key]) {
    box.innerHTML = `${head}<span class="help" role="status">${PG_SPIN}Asking the pipeline for this template's options…</span>`;
    let answer;
    try {
      const q = new URLSearchParams({ show: where.show, shot: where.shot, graph: p.graph, step: p.step,
                                      variant: p.variant });
      if (where.kind) q.set("kind", where.kind);
      answer = await api("/api/v1/publish/dispatch-templates?" + q);
    } catch (err) { answer = { ok: false, why: err.message }; }
    if (pgForms[px] !== f || !$("#" + px + "dOpts")) return;
    // What this answer says that the templates' own didn't: why a template's options couldn't be read.
    got(answer, answer.ok ? (answer.notes || []).filter(n => !(found.notes || []).includes(n)).join(" ")
                          : answer.why || "The pipeline couldn't be asked for this template's options.");
    if (d.optKey !== key) return;                   // another template was picked meanwhile
  }
  pgDrawOptions(px);
}

function pgDrawOptions(px) {
  const f = pgForms[px], d = f.dsp, box = $("#" + px + "dOpts"), got = d.options[d.optKey];
  if (!got) return;
  const values = d.values[d.optKey] || {};
  const changed = got.rows.filter(r => pgChanged(r, values[r.name])).length;
  const fields = got.rows.filter(r => r.kind !== "heading").length;
  const cell = r => {
    const v = values[r.name], ch = pgChanged(r, v), id = `${px}opt_${r.name}`;
    if (r.kind === "heading") return `<span class="lbl pgopthead">${esc(r.label)}</span>`;
    const head = `<span class="pgoptname"><span class="mono">${esc(r.name)}</span>${r.label !== r.name ? ` <span class="help">${esc(r.label)}</span>` : ""}<span class="pgchg"${ch ? "" : " hidden"}>changed</span></span>`;
    if (r.kind === "check")
      return `<div class="pgopt${ch ? " ch" : ""}" data-optbox="${esc(r.name)}">${head}<label class="check flat"><input type="checkbox" id="${esc(id)}" data-opt="${esc(r.name)}"${(v === undefined ? r.value : !!v) ? " checked" : ""}> <span data-onoff>${(v === undefined ? r.value : !!v) ? "on" : "off"}</span></label></div>`;
    if (r.kind === "menu")
      return `<div class="pgopt${ch ? " ch" : ""}" data-optbox="${esc(r.name)}">${head}<select id="${esc(id)}" data-opt="${esc(r.name)}" aria-label="${esc(r.label)}">${r.items.map(i =>
        `<option value="${esc(i[1])}"${String(i[1]) === String(v === undefined ? r.value : v) ? " selected" : ""}>${esc(i[0])}</option>`).join("")}</select></div>`;
    return `<div class="pgopt${ch ? " ch" : ""}" data-optbox="${esc(r.name)}">${head}<input id="${esc(id)}" data-opt="${esc(r.name)}" aria-label="${esc(r.label)}" value="${esc(v === undefined ? r.value : v)}" maxlength="200" autocomplete="off" spellcheck="false"></div>`;
  };
  box.innerHTML = `<span class="lbl" id="${px}dOptCount">Options of this template · ${fields ? `${fields}${changed ? `, ${changed} changed` : ", as published"}` : "none"}</span>`
    + (fields ? `<div class="pgoptgrid">${got.rows.map(cell).join("")}</div>
        <span class="help">The fields the template's author published with it, at their published values. Only the ones changed here are sent.</span>`
      : `<span class="help">${esc(got.why || (d.picked.graph === "nuke" && !got.listed
          ? "This template was published without options: a Nuke template keeps its exposed parameters in its script."
          : "This template was published without options."))}</span>`);
}

function pgOptionSet(px, el) {
  const f = pgForms[px], d = f.dsp, name = el.dataset.opt, got = d.options[d.optKey];
  if (name == null || !got) return;
  const row = got.rows.find(r => r.name === name), values = d.values[d.optKey] = d.values[d.optKey] || {};
  values[name] = row.kind === "check" ? el.checked : el.value;
  const ch = pgChanged(row, values[name]), cell = el.closest("[data-optbox]");
  cell.classList.toggle("ch", ch);
  cell.querySelector(".pgchg").hidden = !ch;
  if (row.kind === "check") cell.querySelector("[data-onoff]").textContent = el.checked ? "on" : "off";
  const changed = got.rows.filter(r => pgChanged(r, values[r.name])).length;
  const fields = got.rows.filter(r => r.kind !== "heading").length;
  $("#" + px + "dOptCount").textContent = `Options of this template · ${fields}${changed ? `, ${changed} changed` : ", as published"}`;
  pgSaid(px);
}

// The form's dispatch as it stands: {ask} or {why}; null when the tick is off or can't be set.
function pgDispatchValues(px) {
  const f = pgForms[px];
  if (!f || !$("#" + px + "dspOn")) return null;
  if (!f.only && (!f.dsp.on || pgDispatchWhy(px))) return null;
  const d = f.dsp, p = d.picked || {}, got = d.options[d.optKey];
  if (!d.found)
    return { why: "Dispatch template: the pipeline is still being asked for the templates. Try again in a moment." };
  const where = pgWhere(px);
  if (d.found.ok && !d.loose && !p.variant)
    return { why: `Dispatch template: ${pgNoTemplate(p.graph, p.step, where.shot, d.found.steps || null)}` };
  const v = id => $("#" + px + id)?.value ?? "";
  return pgDispatchAsk({ graph: p.graph, step: p.step, variant: p.variant,
                         options: got ? pgOptionsAsk(got.rows, d.values[d.optKey]) : {},
                         range: d.range, numbers: d.numbers, description: v("dDesc"),
                         latest_workfile: $("#" + px + "dLatest")?.checked,
                         disable_daily: $("#" + px + "dNoDaily")?.checked,
                         chunk_size: v("dChunk"), render_node: v("dNode") });
}

// One line under the block: what Tractor is asked once the publish is done.
function pgSaid(px) {
  const f = pgForms[px], said = $("#" + px + "dSaid");
  if (!f || !said) return;
  const got = pgDispatchValues(px), d = f.dsp, p = d.picked || {};
  const variants = pgVariants(pgTemplates(px), p.graph, p.step);
  const mark = variants.find(x => x.variant === p.variant)?.mark || "";
  pgTold(px);
  if (!got || !got.ask) { said.textContent = ""; return; }
  said.textContent = `${f.only ? "Dispatched now" : "Once the publish is done"}: `
    + pgDispatchSaid(got.ask, mark, Object.keys(got.ask.options || {}).length)
    + (d.found && d.found.dry_run ? ". A dry run for now: dispatchGraph reads the command and nothing reaches Tractor "
                                  + "(publish.graph.dispatch_template.dry_run)." : ", on Tractor.");
}

// What a form adds to a publish's request on the graph's road: {outputs?, daily?, dispatch_template?}, or {why}.
function pgValues(px) {
  const f = pgForms[px];
  if (!f || !f.graph) return {};
  const why = pgOutputsProblem(f.rows);
  if (why) return { why };
  const out = {}, outputs = pgOutputsAsk(f.rows), dsp = pgDispatchValues(px);
  if (outputs) out.outputs = outputs;
  if (pgDailyOn(px)) out.daily = true;
  if (dsp && dsp.why) return { why: dsp.why };
  if (dsp) out.dispatch_template = dsp.ask;
  return out;
}

// A dispatch was sent: the next form starts on its template.
function pgSent(ask) { if (ask) store.set(PG_LAST, JSON.stringify(pgRemember(pgLast(), ask))); }
