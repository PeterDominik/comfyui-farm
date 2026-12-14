// The dashboard's Automate tab (README: Automates; decisions 0084, 0085): a Daiquiri Automate
// that runs a farm workflow when a Version changes status. The artist picks the show and when it
// fires (statuses, steps, publish type, the whole show or some sequences), the workflow and its
// settings, each of its inputs (The Version that fired, A placeholder or A path, decision 0300,
// with inputs.js's rows), and whether the result is published. The farm writes the Automate as the form
// changes (POST /api/v1/automates/build), its options for Daiquiri too, which nobody types:
// Daiquiri runs them in a shell. Try checks it against a Version and does the farm's dry run of
// the job (POST /api/v1/automates/try). Publish writes it to ShotGrid as Approved (POST
// /api/v1/automates/publish), while shotgrid.automate.publish is on. Published lists the farm's
// Automates on every show (GET /api/v1/automates): edit one, copy it to another show, hold,
// approve or delete it.
//
// Loaded after the dashboard's own script, catalog.js and inputs.js, whose helpers it uses ($, esc,
// api, store, catalogTree, catalogOnly, catalogPicker; inputSlot, rowsOf, canBeFired,
// canBePlaceholder). Its entry points: automateInit() once the workflows are in, automateShown()
// when the tab opens. automateChain(), automateFieldRows(), automateMatch(), automateNotes(),
// automateSteps(), automateVerdict(), automateMark(), automateRow(), automateCopy(),
// automateEdit(), automatePubNote(), automateSample() and automateInputStart() (with inputs.js)
// touch no page, so a test runs them alone (tests/test_dashboard_automate.py).
"use strict";

const AUTO_KEY = "comfyfarm.automate";             // the form, kept in this browser
const AUTO_PAGE_KEY = "comfyfarm.automate.page";    // New or Published, the one last open
const AUTO_STEPS_SHOWN = 30;                        // steps listed for a search; the picked ones always are
const AUTO_BLANK = {
  show: "", statuses: null, steps: [], publish_type: "", scope: "sequences", sequences: [], shots: [], context_type: "",
  tokens: "", workflow: "", params: {}, inputs: {},
  publish: false, publish_step: "", template: "", publish_description: "",
  outputs: null, dispatch_template: null,           // of a publish by the farm's own graph (decision 0323)
  dry_run: false, name: "", description: "", id: null };
const auto = { opts: null, spec: null, built: null, tried: null, picker: null, timer: 0, asked: 0, stepFind: "",
               wired: false, page: "new", list: null, listShow: "", publishing: false, drawn: false,
               picking: new Set(), shotFind: {},     // the sequences whose shots are picked, and their searches
               slots: {}, slotsFor: "", opened: 0, sampleKey: "",     // the inputs' rows (decision 0300)
               pg: null, pgKey: undefined, pgWhy: "", pgOn: undefined };   // publish.js's fields (decision 0323)
const AUTO_IN_KEY = (wf, name) => `comfyfarm.automate.input.${wf}.${name}`;   // an input's rows, kept here

// ------------------------------------------------------------- what the page says
// A check's mark: ✓ it passes, ✕ it doesn't, – the farm can't tell.
function automateMark(ok) {
  if (ok === true) return { mark: "✓", cls: "yes" };
  return ok === false ? { mark: "✕", cls: "no" } : { mark: "–", cls: "maybe" };
}

// A shot's sequence, from its code (<sequence>_<number>), as the manager reads it.
const automateSeqOf = shot => String(shot).slice(0, Math.max(0, String(shot).lastIndexOf("_")));

// The picked shots of each picked sequence (decision 0202): Map sequence -> [shots], none for one
// taken whole.
function automatePicked(spec) {
  const seqs = spec.sequences || [], out = new Map(seqs.map(q => [q, []]));
  for (const shot of spec.shots || []) out.get(automateSeqOf(shot))?.push(shot);
  return out;
}

// How it will run, from ShotGrid to the result: [{who, what}].
function automateChain(spec, built, wf) {
  const f = built?.fields || {};
  const steps = (f.sg_trigger_steps || []).map(s => s.name);
  const statuses = (f.sg_trigger_status || "").split(",").filter(Boolean);
  const show = f.project || spec.show || "the show";
  const seqs = spec.sequences || [], picked = automatePicked(spec);
  const whole = seqs.filter(q => !picked.get(q).length), shots = seqs.flatMap(q => picked.get(q));
  const where = spec.scope === "show" ? `any shot of ${show}`
    : !seqs.length ? "(no sequence picked)"
    : !shots.length ? `sequence ${seqs.join(" or ")}`
    : [`shot ${shots.join(" or ")}`, ...(whole.length ? [`sequence ${whole.join(" or ")}`] : [])].join(", or ");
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
    ...automateAfter(spec, built),
  ];
}

// What becomes of the result, by the road its show's publishes take (decision 0323): [{who, what}]. A Nuke
// template's daily, or each output a publish of its own by the farm's graph and, when one is asked, a published
// template dispatched after it.
const autoApp = graph => (graph === "houdini" ? "Houdini" : "Nuke");
function automateAfter(spec, built) {
  if (!spec.publish)
    return [{ who: "Show storage",
              what: "The result is written next to the shot's other farm outputs. Nothing is published." }];
  const step = built?.publish_step || "the workflow's step";
  if (built?.publish_road !== "graph")
    return [{ who: "Artist Review", what: `A daily in ${step}, rendered from the ` +
                                          `${spec.template || "default"} Nuke template.` }];
  const pp = built.publish_params || {}, t = pp.dispatch_template;
  const left = Object.values(pp.outputs || {}).filter(v => v === false).length;
  const rows = [{ who: "ShotGrid", what: `Each output a publish of its own in ${step}, by the farm's publish graph` +
                                         `${left ? `; ${left} left out` : ""}. No daily.` }];
  if (t) rows.push({ who: "Tractor", what: `Then the ${autoApp(t.graph)} template ${t.step}/${t.variant} is ` +
                                           "dispatched on the Version's shot, as Batchquiri does." });
  return rows;
}

// What each of the first two steps comes to so far, beside its title: [step 1's, step 2's].
function automateSums(spec, built, wf) {
  const f = built?.fields || {};
  const statuses = (f.sg_trigger_status || "").split(",").filter(Boolean).join(" or ");
  const steps = (f.sg_trigger_steps || []).map(x => x.name).join(", ");
  const n = built?.shots;
  const where = spec.scope === "show" ? "the whole show" : !(spec.sequences || []).length ? "no shots picked"
    : n != null ? `${n} shot${n === 1 ? "" : "s"}` : spec.sequences.join(", ");
  return [[statuses || "no status", steps || "no step", f.sg_publish_type || spec.publish_type || "no publish type",
           where].join(" · "),
          [wf?.label || "no workflow picked", automatePublishSum(spec, built),
           ...(spec.dry_run ? ["dry run"] : [])].join(" · ")];
}
function automatePublishSum(spec, built) {
  if (!spec.publish) return "no publish";
  const step = built?.publish_step || "its step", t = built?.publish_params?.dispatch_template;
  if (built?.publish_road !== "graph") return `a daily in ${step}`;
  return `published in ${step}` + (t ? `, then ${autoApp(t.graph)} ${t.step}/${t.variant}` : "");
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
  const n = built?.shots, picked = automatePicked(spec);
  if (![...picked.values()].some(x => x.length)) {
    return (n != null
      ? `Matches ${n} shot${n === 1 ? "" : "s"} now, and new shots of these sequences as they are added.`
      : "Matches these sequences' shots, and new ones as they are added.")
      + " The farm writes Daiquiri's context for you.";
  }
  // Some shots picked (decision 0202): each sequence says which of its shots, and only one taken
  // whole gets its new shots.
  const total = new Map((opts?.sequences || []).map(q => [q.code, q.shots]));
  const parts = [...picked].map(([q, shots]) => shots.length ? `${shots.length} of ${q}'s ${total.get(q) ?? "?"} shots`
    : total.has(q) ? `all ${total.get(q)} of ${q}` : `all of ${q}`);
  const whole = [...picked].filter(([, shots]) => !shots.length).map(([q]) => q);
  return `Fires on ${parts.join(" and ")}${n != null ? `: ${n} shot${n === 1 ? "" : "s"} now` : ""}.`
    + (whole.length ? ` New shots of ${whole.join(" and ")} are included as they are added; not of the others.`
      : " New shots aren't included.")
    + " The farm writes Daiquiri's context for you.";
}

// A picked sequence's box (decision 0202): [{code, total, shots: [{code, on}], picked, open, says}].
function automateSeqBoxes(spec, opts, picking) {
  const known = new Map((opts?.sequences || []).map(q => [q.code, q]));
  return [...automatePicked(spec)].map(([code, picked]) => {
    const q = known.get(code), total = q?.shots ?? null;
    const open = picked.length > 0 || !!picking?.has(code);
    const says = picked.length ? `${picked.length} of ${total ?? "?"} shots: only these, not new ones`
      : open ? `Click shots to pick them. None picked yet, so all ${total ?? ""} shots for now`.replace("  ", " ")
      : `All ${total != null ? total + " " : ""}shots, and new ones as they are added`;
    return { code, total, picked, open, says,
             shots: (q?.names || picked).map(n => ({ code: n, on: picked.includes(n) })) };
  });
}

// Select all and Invert in a sequence's box (decision 0212): on the shots its search finds, every shot without a
// search; a picked shot the search leaves out stays picked. The picked list, in the sequence's order.
function automatePickShots(all, picked, find, how) {
  const t = String(find || "").trim().toLowerCase();
  const on = new Set(picked || []);
  for (const shot of all.filter(x => !t || x.toLowerCase().includes(t))) {
    if (how === "invert" && on.has(shot)) on.delete(shot);
    else on.add(shot);
  }
  return [...all.filter(x => on.has(x)), ...[...on].filter(x => !all.includes(x))];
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

// What step 4 says: whether publishing writes a new Automate, changes one, or is off.
function automatePubNote(opts, spec) {
  if (!opts?.can_publish) {
    return "Publishing to ShotGrid is off on this farm (shotgrid.automate.publish in the manager's config.yaml). "
      + "Meanwhile copy the options into a Daiquiri Automate by hand: the fields on the right are what to write.";
  }
  if (spec?.id) {
    return `Saves your changes to ${spec.name || "this Automate"} in ShotGrid. It stays Approved, so Daiquiri uses `
      + "them from the next flip; its job owner stays who it was.";
  }
  return "The manager creates the Daiquiri Automate as Approved, with you as its job owner: it is live at once. "
    + "Hold it or delete it from Published.";
}

// A shot it fires on, whose publishes an input's menus list on the Current context (decision 0300): {show, kind,
// entity}, or null before it fires anywhere. The first shot picked, else the first shot of the first sequence
// picked, or of the show's first sequence when it fires on the whole show.
function automateSample(spec, opts) {
  if (!spec?.show) return null;
  const seqs = opts?.sequences || [], first = q => (q?.names || [])[0];
  const shot = spec.scope === "show" ? first(seqs.find(q => (q.names || []).length))
    : (spec.shots || [])[0] || first((spec.sequences || []).map(c => seqs.find(q => q.code === c))
                                       .find(q => (q?.names || []).length));
  return shot ? { show: spec.show, kind: "shot", entity: shot } : null;
}

// What an input's rows start as (decision 0300), from what the Automate says for it (its options read back, or the
// form kept here): null for nothing said, so the rows last used here for it. With nothing given at all, its main
// input that takes images is The Version that fired, as every Automate was before; another input the farm can look
// up is A placeholder on the Current context, so one Automate fits every shot; the rest A path. Uses inputs.js.
function automateInputStart(p, main, given) {
  if (given === "") return null;
  if (given != null) return rowsOf(given);
  if (canBeFired(p) && p.name === main) return { mode: "fired" };
  if (canBePlaceholder(p)) return { mode: "publish", ctx: "current" };
  return { mode: "path", path: "" };
}

// A row of Published: {status: {text, cls}, fires, runs, acts}. `acts`: what the viewer can do
// with it (edit, copy, hold or approve, delete).
function automateRow(a, canPublish) {
  const status = a.on ? { text: "Approved", cls: "s-done" } : a.held ? { text: "On hold", cls: "s-held" }
    : { text: a.status || "no status", cls: "s-other" };
  const fires = [(a.statuses || []).join(", "), (a.steps || []).join(", "), a.publish_type].filter(Boolean)
    .join(" · ");
  const runs = [a.label || a.workflow || "(options not the farm's)", a.publish ? "publishes a daily" : "",
                a.dry_run ? "dry run" : ""].filter(Boolean).join(" · ");
  const acts = [];
  if (a.spec && a.mine) acts.push("edit");
  if (a.spec) acts.push("copy");
  if (canPublish && a.mine) acts.push(a.on ? "hold" : "approve", "delete");
  return { status, fires, runs, acts };
}

// The form for a copy of a farm Automate on `show`: a new Automate (no id). Its sequences only
// on its own show; on that show, its name marked as a copy (a show's names are unique).
function automateCopy(spec, show) {
  const same = show === spec.show;
  return { ...AUTO_BLANK, ...spec, params: { ...(spec.params || {}) }, inputs: { ...(spec.inputs || {}) }, id: null,
           show, sequences: same ? [...(spec.sequences || [])] : [], shots: same ? [...(spec.shots || [])] : [],
           scope: spec.scope === "show" ? "show" : "sequences",
           name: same && spec.name ? `${spec.name} (copy)` : spec.name || "" };
}

// The form to change a farm Automate: publishing it saves the changes to it.
function automateEdit(row) {
  return { ...AUTO_BLANK, ...row.spec, params: { ...(row.spec?.params || {}) },
           inputs: { ...(row.spec?.inputs || {}) }, id: row.id };
}

// ------------------------------------------------------------- the form, kept in this browser
function automateRestore() {
  let kept = {};
  try { kept = JSON.parse(store.get(AUTO_KEY) || "{}") || {}; } catch { kept = {}; }
  return { ...AUTO_BLANK, ...kept, params: { ...(kept.params || {}) }, inputs: { ...(kept.inputs || {}) } };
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
  // The show's options (from ShotGrid) and the list are read when the tab opens, not with the page
  // (decision 0093): most visits to the dashboard never open it.
  automatePage(store.get(AUTO_PAGE_KEY) === "published" ? "published" : "new", false);
  if (!$("#tab-automate").hidden) automateShown();
}

// New (the form) or Published (the farm's Automates on every show).
function automatePage(page, load = true) {
  auto.page = page === "published" ? "published" : "new";
  store.set(AUTO_PAGE_KEY, auto.page);
  $("#autoPages").querySelectorAll("button").forEach(b => {
    const on = b.dataset.page === auto.page;
    b.classList.toggle("on", on);
    b.toggleAttribute("aria-current", on);
  });
  $("#autoGrid").hidden = auto.page !== "new" || !auto.opts?.enabled;
  $("#autoList").hidden = auto.page !== "published";
  $("#autoIntro").textContent = auto.page === "new"
    ? "Builds a Daiquiri Automate in ShotGrid. When a Version that matches flips status, Daiquiri sends it to the "
      + "farm, which runs the workflow on its frames and can publish the result as a daily."
    : "Every Daiquiri Automate that runs the farm's graph, on every show. Edit one, copy it to another show, hold "
      + "it (Daiquiri skips it) or delete it. Others stay as they are, in ShotGrid.";
  if (load && auto.page === "published") automateList();
  else if (load && !auto.drawn && auto.opts?.enabled && auto.spec) automateLoad(auto.spec.show);   // New, first time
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
  auto.drawn = true;
  if (s.statuses == null) {
    s.statuses = (o.default_statuses || []).filter(v => !o.statuses || o.statuses.some(x => x.value === v));
  }
  const eligible = (o.workflows || []).filter(w => !w.why);
  if (!eligible.some(w => w.name === s.workflow)) {
    s.workflow = eligible[0]?.name || ""; s.params = {}; s.inputs = {};
  }
  $("#autoBanner").hidden = !o.why;
  $("#autoBanner").textContent = o.why ? `The farm can't read everything it needs from ShotGrid now: ${o.why}` : "";
  $("#autoGrid").hidden = auto.page !== "new";
  automatePickers(eligible, o.workflows || []);
  automateDraw();
  automateBuild();
}

function automateShown() {
  if (!(auto.opts?.enabled && auto.spec)) return;
  if (auto.page === "published") automateList();
  else automateLoad(auto.spec.show);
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
  auto.spec.inputs = {};
  auto.spec.publish_step = "";
  auto.spec.template = "";
  auto.spec.outputs = null;                 // another workflow's outputs, and its own template
  auto.spec.dispatch_template = null;
  auto.pgOn = undefined;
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
  automateDrawSeqBoxes();
  $("#aCtx").value = s.context_type || "";
  $("#aTokens").value = s.tokens || "";
  automateDrawInputs();
  automateSampleCheck();
  automateDrawParams();
  $("#aDry").checked = !!s.dry_run;
  $("#aName").value = s.name || "";
  $("#aDesc").value = s.description || "";
}

// Each picked sequence's box: all its shots, or the ones picked (decision 0202).
function automateDrawSeqBoxes() {
  const s = auto.spec, boxes = automateSeqBoxes(s, auto.opts, auto.picking);
  $("#aSeqBoxes").hidden = s.scope === "show" || !boxes.length;
  $("#aSeqBoxes").innerHTML = boxes.map(b => `<div class="seqbox" data-seq="${esc(b.code)}">
    <div class="seqhead"><b class="mono">${esc(b.code)}</b><span class="help">${esc(b.says)}</span>
      <div class="seg" role="group" aria-label="${esc(b.code)}: all shots or some"><button type="button"
        data-seqmode="all"${b.open ? "" : ' class="on"'}>All shots</button><button type="button"
        data-seqmode="pick"${b.open ? ' class="on"' : ""}>Pick shots</button></div></div>
    ${b.open ? `<div class="seqshots">
      <div class="pickrow"><input type="search" class="shotfind" placeholder="Find a shot" autocomplete="off"
        aria-label="Find a shot of ${esc(b.code)}" value="${esc(auto.shotFind[b.code] || "")}">
        <button type="button" data-seqpick="all" title="${esc(`Pick every shot of ${b.code}, or every one the `
          + "search finds, then click the few to leave out")}">Select all</button>
        <button type="button" data-seqpick="invert" title="${esc("Pick the shots not picked and leave out the ones "
          + "picked: those the search finds, while there is a search")}">Invert</button>
        <button type="button" data-seqclear>Clear</button>
        <span class="help">Click shots to add or take them out. New shots of ${esc(b.code)} won't be
        included.</span></div>
      <div class="picks shots" role="group" aria-label="Shots of ${esc(b.code)}">${b.shots.map(t =>
        `<button type="button" class="pick shot${t.on ? " on" : ""}" data-shot="${esc(t.code)}" aria-pressed="${t.on}">`
        + `${esc(t.code)}</button>`).join("")}</div></div>` : ""}</div>`).join("");
  $("#aSeqBoxes").querySelectorAll(".seqbox")
    .forEach(box => automateFindShots(box, auto.shotFind[box.dataset.seq] || ""));
}

// A sequence's shots that a search finds; the picked ones always show.
function automateFindShots(box, find) {
  const t = find.trim().toLowerCase();
  box.querySelectorAll("button[data-shot]").forEach(b => {
    b.hidden = !!t && !b.dataset.shot.toLowerCase().includes(t) && !b.classList.contains("on");
  });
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
  // The show's road (decision 0323): the farm's own graph publishes each output as it is, with no daily and no
  // Nuke template; elsewhere a Nuke template's render is the daily, as before.
  const graph = can && pgByGraph(pub, s.show);
  $("#aPublish").checked = !!s.publish;
  $("#aPublish").disabled = !can;
  $("#aPubLbl").textContent = graph ? "Publish the result" : "Publish the result as a daily";
  $("#aPubWhy").textContent = wf && !can ? (pub?.why || "Publishing isn't on for this workflow.")
    : graph ? PG_ROAD.graph : "";
  $("#aPDescLbl").textContent = graph ? "The publish's description" : "The daily's description";
  for (const box of ["#aPStepBox", "#aPDescBox"]) $(box).hidden = !s.publish;
  $("#aTplBox").hidden = !s.publish || graph;
  if (can) {
    $("#au_step").innerHTML = (pub.steps || []).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
    $("#au_step").value = s.publish_step || pub.step || "";
    $("#aTpl").innerHTML = (pub.templates || []).map(x =>
      `<option value="${esc(x)}">${esc((pub.labels || {})[x] || x)}</option>`).join("");
    $("#aTpl").value = s.template || pub.template || "";
    $("#aPDesc").value = s.publish_description || "";
  }
  automateDrawGraph(can ? pub : null);
}

// ------------------------------------------------------------- the graph's publish (decision 0323)
// The outputs and Dispatch template are publish.js's own fields, as Submit and Batch Submit have them, in their
// places in the page. They are wired once for a workflow's options and an Automate opened: the rest of the form
// redraws on every click, and the fields keep what was set. The templates are asked for a shot it fires on
// (automateSample), and only the project's and the facility's are offered, which every shot it fires on can reach.
const AUTO_LEVELS = ["project", "facility"];
function automateEntity() {
  const x = automateSample(auto.spec, auto.opts);
  return { show: auto.spec.show || "", shot: x?.entity || "", kind: "shot" };
}
function automateDrawGraph(pub) {
  const s = auto.spec;
  $("#aPgBox").hidden = !s.publish || !pub?.graph;
  if (!pub?.graph) {
    // No show's publish of it is the graph's: what a copied Automate asked of one has no field here to take it out.
    if (pub) { s.outputs = null; s.dispatch_template = null; }
    auto.pg = null; auto.pgWhy = ""; delete pgForms.au_;
    return;
  }
  if (auto.pg === pub) { pgRoad("au_"); pgDispatchCan("au_"); return; }
  auto.pg = pub;
  auto.pgKey = undefined;
  $("#au_outs").innerHTML = "";               // another workflow's fields: drawn afresh
  $("#au_dsp").innerHTML = "";
  pgWire("au_", pub, {
    entity: automateEntity, levels: () => AUTO_LEVELS, enabled: () => !!auto.spec.publish, compact: true,
    outputs: s.outputs || null, want: s.dispatch_template || {}, on: auto.pgOn ?? !!s.dispatch_template,
    changed: automatePgChanged,
    tick: "after the publish of each job it queues, as Batchquiri does: a template published on the project or the "
        + "facility, which every shot it fires on can reach",
    unreached: "No template of this step is published on the project or the facility, which every shot it fires "
             + "on can reach. Type the variant of one that each of those shots has." });
}

// What the fields ask may have changed. The form takes it when it can be sent as it stands; a field that can't
// (a frame range that ends before it starts, the templates still being asked for) keeps Publish greyed, with why.
function automatePgChanged() {
  const f = pgForms.au_, s = auto.spec;
  if (!f) return;
  auto.pgOn = !!f.dsp.on;
  const more = s.publish ? pgValues("au_") : {};
  const key = JSON.stringify([!!s.publish, more]);
  if (key === auto.pgKey) return;
  const first = auto.pgKey === undefined;
  auto.pgKey = key;
  auto.pgWhy = more.why || "";
  if (s.publish && !more.why) {
    s.outputs = more.outputs || null;
    s.dispatch_template = more.dispatch_template || null;
  }
  if (first) { automateKeep(); return; }      // while the form is drawn: its own build follows
  automateChanged();
}

// ------------------------------------------------------------- the inputs (decision 0300)
// Each input's rows are inputs.js's, as on Submit, with The Version that fired on one that takes images and a
// Current context: the shot of the Version that fired. They are drawn again only for another workflow or another
// Automate opened, since the rest of the form redraws on every click and the rows keep their menus.
function automateDrawInputs() {
  const wf = autoWf(), s = auto.spec, at = wf ? `${wf.name}#${auto.opened}` : "";
  if (at === auto.slotsFor) return;
  auto.slotsFor = at;
  auto.slots = {};
  s.inputs = s.inputs || {};
  auto.sampleKey = JSON.stringify(automateSample(s, auto.opts));
  const parts = [];
  for (const p of wf?.inputs || []) {
    if (!canBePlaceholder(p)) {               // a file the farm can't look up: a path, the same on every shot
      const star = p.required ? ' <span class="faint" title="required">*</span>' : "";
      parts.push(`<label class="field wide" data-field="inputs.${esc(p.name)}"><span>${esc(p.label || p.name)}`
        + `${star}</span><input class="mono" data-input="${esc(p.name)}" autocomplete="off" `
        + `value="${esc(s.inputs[p.name] || "")}"><span class="help">A path: the same file on every shot it fires `
        + "on.</span></label>");
      continue;
    }
    const changed = () => {
      const v = slot.value();
      if (auto.spec.inputs[p.name] === v) { automateDrawPublish(); return; }
      auto.spec.inputs[p.name] = v;
      automateChanged();
    };
    const slot = inputSlot(wf, p, changed, {
      prefix: "ax_", pathId: "ap_" + p.name, key: AUTO_IN_KEY, fired: canBeFired(p), current: true,
      typed: true,       // a sequence's or a show's shots publish what the one shot listed doesn't (decision 0332)
      sample: () => automateSample(auto.spec, auto.opts), start: automateInputStart(p, wf.main, s.inputs[p.name]) });
    auto.slots[p.name] = slot;
    parts.push(slot.html());
  }
  $("#aInputs").innerHTML = parts.join("");
  for (const slot of Object.values(auto.slots)) slot.wire();
}

// The shot a Current context lists may have changed (other sequences, shots or show): its menus are asked again.
function automateSampleCheck() {
  const sample = JSON.stringify(automateSample(auto.spec, auto.opts));
  if (sample === auto.sampleKey) return;
  auto.sampleKey = sample;
  for (const slot of Object.values(auto.slots)) slot.sampleChanged();
  if (pgForms.au_) pgRoad("au_");              // another shot to ask the pipeline's templates for
}

// What an input's rows say is wrong before the farm can check it (a placeholder half picked), or "".
const automateInputError = () => Object.values(auto.slots).map(x => x.error()).find(Boolean) || "";

// ------------------------------------------------------------- the side: how it will run
function automateDrawSide() {
  const b = auto.built, s = auto.spec, wf = autoWf();
  $("#aChain").innerHTML = automateChain(s, b, wf).map(c =>
    `<li><span class="cdot" aria-hidden="true"></span><div><span class="who">${esc(c.who)}</span>` +
    `<span class="what">${esc(c.what)}</span></div></li>`).join("");
  $("#aMatch").textContent = automateMatch(s, auto.opts, b);
  [$("#aSum1").textContent, $("#aSum2").textContent] = automateSums(s, b, wf);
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
  automateDrawPublish();
}

function automateDrawPublish() {
  const s = auto.spec, canPublish = !!auto.opts?.can_publish;
  $("#aPubNote").textContent = automatePubNote(auto.opts, s);
  $("#aPublishGo").textContent = s.id ? "Save changes" : "Publish";
  const inputs = automateInputError() || (s.publish ? auto.pgWhy : "");
  $("#aPublishGo").disabled = !canPublish || !auto.built?.ok || !!inputs || auto.publishing;
  $("#aPublishGo").title = !canPublish ? "Publishing to ShotGrid is off on this farm"
    : !auto.built?.ok ? "Fix what the form says first" : inputs;
  $("#aNewInstead").hidden = !s.id;
}

// ------------------------------------------------------------- building, as the form changes
function automateChanged() {
  automateKeep();
  auto.tried = null;
  $("#aTried").innerHTML = "";
  automateSampleCheck();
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

async function automatePublish() {
  if (auto.publishing || !auto.built?.ok || automateInputError() || (auto.spec.publish && auto.pgWhy)) return;
  auto.publishing = true;
  automateDrawPublish();
  $("#aMsg").className = "msg";
  $("#aMsg").textContent = auto.spec.id ? "Saving the changes in ShotGrid…" : "Publishing to ShotGrid…";
  try {
    const r = await api("/api/v1/automates/publish", { method: "POST", body: JSON.stringify(auto.spec) });
    const changed = !!auto.spec.id;
    auto.spec.id = r.id || auto.spec.id;
    automateKeep();
    $("#aMsg").className = "msg ok";
    $("#aMsg").innerHTML = `${changed ? "Saved" : "Published"} <b>${esc(r.name)}</b> on ${esc(r.show)}`
      + `${changed ? "" : " as Approved"}: Daiquiri runs it from the next flip. `
      + (r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">Open it in ShotGrid</a>` : "");
    auto.list = null;                                     // Published reads them again
  } catch (err) {
    $("#aMsg").className = "msg err";
    $("#aMsg").textContent = err.message;
  }
  auto.publishing = false;
  automateDrawPublish();
}

// ------------------------------------------------------------- Published
async function automateList(refresh) {
  if (!auto.list || refresh) {
    $("#aListNote").textContent = "Reading them from ShotGrid…";
    try {
      auto.list = await api("/api/v1/automates");
    } catch (err) {
      auto.list = { automates: [], why: `Can't read the farm's Automates: ${err.message}` };
    }
  }
  automateListDraw();
}

function automateListDraw() {
  const l = auto.list || { automates: [] }, all = l.automates || [];
  const shows = [...new Set(all.map(a => a.show))].sort();
  if (auto.listShow && !shows.includes(auto.listShow)) auto.listShow = "";
  $("#aListShow").innerHTML = `<option value="">Every show</option>` +
    shows.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  $("#aListShow").value = auto.listShow;
  const rows = all.filter(a => !auto.listShow || a.show === auto.listShow);
  const on = all.filter(a => a.on).length;
  $("#aListNote").textContent = l.why ? "" : `${all.length} farm Automate${all.length === 1 ? "" : "s"} on `
    + `${shows.length} show${shows.length === 1 ? "" : "s"}, ${on} approved.`
    + (l.can_publish ? "" : " Publishing is off on this farm: they can be copied, not changed, from here.");
  $("#aListMsg").className = l.why ? "msg err" : "msg";
  $("#aListMsg").textContent = l.why || "";
  const targets = [...new Set([...(auto.opts?.shows || []), ...shows])].sort();
  $("#aListBody").innerHTML = rows.map(a => {
    const r = automateRow(a, l.can_publish);
    const acts = r.acts.map(k => k === "copy"
      ? `<select data-act="copy" data-id="${a.id}" aria-label="Copy ${esc(a.name)} to a show">`
        + `<option value="">Copy to…</option>${targets.map(c => `<option value="${esc(c)}">${esc(c)}</option>`)
          .join("")}</select>`
      : `<button type="button" data-act="${k}" data-id="${a.id}">${{ edit: "Edit", hold: "Hold", approve: "Approve",
          delete: "Delete" }[k]}</button>`).join("");
    return `<tr><td class="mono">${esc(a.show)}</td>` +
      `<td><a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.name)}</a>` +
      (a.description ? `<span class="sub">${esc(a.description)}</span>` : "") +
      `<span class="sub mono">${esc(a.context)}</span></td>` +
      `<td>${esc(r.runs)}${a.why ? `<span class="sub">${esc(a.why)}</span>` : ""}</td>` +
      `<td>${esc(r.fires)}</td><td>${esc(a.owner || "—")}</td>` +
      `<td><span class="badge ${r.status.cls}">${esc(r.status.text)}</span></td>` +
      `<td><div class="acts">${acts}</div></td></tr>`;
  }).join("") || `<tr><td colspan="7" class="help">${l.why ? "" : auto.listShow
    ? `No farm Automate on ${esc(auto.listShow)} yet.` : "No farm Automate yet: make one in New."}</td></tr>`;
}

// Opens a farm Automate's form in New: to change it (Edit) or as a copy on a show.
function automateOpen(spec) {
  auto.spec = spec;
  auto.opened++;                                          // its own inputs' rows
  auto.pg = null;                                         // and its own outputs and template
  auto.pgOn = undefined;
  auto.built = null;
  auto.tried = null;
  $("#aTried").innerHTML = "";
  $("#aMsg").textContent = "";
  automateKeep();
  automatePage("new", false);
  automateLoad(spec.show);
}

async function automateAct(id, act, button) {
  const a = (auto.list?.automates || []).find(x => x.id === id);
  if (!a) return;
  if (act === "edit") { automateOpen(automateEdit(a)); return; }
  if (act === "delete" && !button.classList.contains("sure")) {
    button.classList.add("sure");
    button.textContent = "Sure? Delete";
    setTimeout(() => { button.classList.remove("sure"); button.textContent = "Delete"; }, 4000);
    return;
  }
  button.disabled = true;
  $("#aListMsg").className = "msg";
  $("#aListMsg").textContent = `${{ hold: "Putting", approve: "Approving", delete: "Deleting" }[act]} ${a.name}`
    + `${act === "hold" ? " on hold" : ""}…`;
  try {
    await api(`/api/v1/automates/${id}${act === "delete" ? "" : `/${act}`}`,
              { method: act === "delete" ? "DELETE" : "POST" });
    await automateList(true);
    $("#aListMsg").className = "msg ok";
    $("#aListMsg").textContent = `${a.name}: ${{ hold: "on hold, Daiquiri skips it until it is approved again",
      approve: "approved, Daiquiri runs it again", delete: "deleted (ShotGrid keeps it in its trash)" }[act]}.`;
  } catch (err) {
    button.disabled = false;
    $("#aListMsg").className = "msg err";
    $("#aListMsg").textContent = err.message;
  }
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
    // What each input reads on this Version (decision 0300): its frames, the publish found, or the path.
    const reads = (t.inputs || []).map(r => `<div class="check"><span class="mk maybe" aria-hidden="true">→</span>`
      + `<span class="help">${esc(r.what)}</span><span>${esc(r.says)}</span></div>`).join("");
    $("#aTried").innerHTML = `<div class="tried"><div class="trhead"><a class="mono" href="${esc(v.url)}" ` +
      `target="_blank" rel="noopener">${esc(v.code)}</a><span class="help">${esc(about)}</span></div>${checks}` +
      `${reads}<div>${esc(automateVerdict(t))}</div></div>`;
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
    // Another show makes it another Automate: an Automate stays on its show.
    s().show = $("#aShow").value; s().sequences = []; s().shots = []; s().id = null; auto.picking.clear();
    automateKeep(); automateLoad(s().show);
  };
  chips("#aTypes", v => { s().publish_type = v; });
  $("#aType").oninput = () => { s().publish_type = $("#aType").value.trim(); automateChanged();
    $("#aTypes").querySelectorAll("button").forEach(b => b.classList.toggle("on", b.dataset.v === s().publish_type)); };
  chips("#aStatuses", v => { s().statuses = toggle(s().statuses || [], v); });
  chips("#aSteps", v => { s().steps = toggle(s().steps || [], Number(v)); });
  const leave = seq => { s().shots = (s().shots || []).filter(x => automateSeqOf(x) !== seq); };
  chips("#aSeqs", v => {
    s().sequences = toggle(s().sequences || [], v);
    if (!s().sequences.includes(v)) { leave(v); auto.picking.delete(v); }     // its shots go with it
  });
  $("#aSeqBoxes").addEventListener("click", e => {
    const seq = e.target.closest(".seqbox")?.dataset.seq;
    const mode = e.target.closest("button[data-seqmode]"), shot = e.target.closest("button[data-shot]");
    const many = e.target.closest("button[data-seqpick]");
    if (!seq) return;
    if (mode?.dataset.seqmode === "all") { leave(seq); auto.picking.delete(seq); }
    else if (mode) auto.picking.add(seq);
    else if (shot) { s().shots = toggle(s().shots || [], shot.dataset.shot); auto.picking.add(seq); }
    else if (many) {
      const box = automateSeqBoxes(s(), auto.opts, auto.picking).find(b => b.code === seq);
      const mine = (s().shots || []).filter(x => automateSeqOf(x) === seq);
      const all = (box?.shots || []).map(t => t.code);
      const next = automatePickShots(all, mine, auto.shotFind[seq] || "", many.dataset.seqpick);
      leave(seq);
      s().shots = [...(s().shots || []), ...next];
      auto.picking.add(seq);
    }
    else if (e.target.closest("button[data-seqclear]")) { leave(seq); auto.picking.add(seq); }
    else return;
    automateDrawSeqBoxes();
    automateChanged();
  });
  $("#aSeqBoxes").addEventListener("input", e => {
    const find = e.target.closest("input.shotfind"), box = find?.closest(".seqbox");
    if (!box) return;
    auto.shotFind[box.dataset.seq] = find.value;
    automateFindShots(box, find.value);
  });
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
  $("#aInputs").addEventListener("input", e => {          // an input that is a path alone; the rows say their own
    const el = e.target.closest("input[data-input]");
    if (!el) return;
    s().inputs[el.dataset.input] = el.value.trim();
    automateChanged();
  });
  $("#aParams").addEventListener("input", param);
  $("#aParams").addEventListener("change", param);
  $("#aPublish").onchange = () => {
    s().publish = $("#aPublish").checked; automateDrawParams(); automatePgChanged(); automateChanged();
  };
  $("#au_step").onchange = () => { s().publish_step = $("#au_step").value; automateChanged(); };
  $("#aTpl").onchange = () => { s().template = $("#aTpl").value; automateChanged(); };
  $("#aPDesc").oninput = () => { s().publish_description = $("#aPDesc").value; automateChanged(); };
  $("#aDry").onchange = () => { s().dry_run = $("#aDry").checked; automateChanged(); };
  $("#aName").oninput = () => { s().name = $("#aName").value; automateChanged(); };
  $("#aDesc").oninput = () => { s().description = $("#aDesc").value; automateChanged(); };
  $("#aTryGo").onclick = automateTry;
  $("#aPublishGo").onclick = automatePublish;
  $("#aNewInstead").onclick = () => { s().id = null; automateKeep(); automateDrawPublish(); };
  $("#autoPages").addEventListener("click", e => {
    const b = e.target.closest("button[data-page]");
    if (b) automatePage(b.dataset.page);
  });
  $("#aListShow").onchange = () => { auto.listShow = $("#aListShow").value; automateListDraw(); };
  $("#aListReload").onclick = () => automateList(true);
  $("#aListBody").addEventListener("click", e => {
    const b = e.target.closest("button[data-act]");
    if (b) automateAct(Number(b.dataset.id), b.dataset.act, b);
  });
  $("#aListBody").addEventListener("change", e => {
    const sel = e.target.closest("select[data-act=copy]");
    const a = sel && (auto.list?.automates || []).find(x => x.id === Number(sel.dataset.id));
    if (a?.spec && sel.value) automateOpen(automateCopy(a.spec, sel.value));
  });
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
