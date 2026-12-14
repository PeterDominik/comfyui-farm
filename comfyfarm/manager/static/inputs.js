// Every input on the Submit form is A path or A placeholder (decision 0299), as on the Nuke and Houdini panels
// (decision 0297) and Houdini's node (decision 0290): an image input, or one that takes geometry, a cache or a
// camera.
//
// A path is what the form always had. An input of one image given a sequence or a movie gets a Frame row (First,
// Middle, Last or a number), sent after the path (`… middle`, decision 0296).
//
// A placeholder names a publish, as Rodeo's PlaceholderRdo does: its context (the dashboard has no scene, so no
// Current: a show and an asset, a sequence or a shot, starting from the last one used here), its Type, one menu per
// token of the type's naming template (the farm's menus, decision 0293), its Version, the Frame of an input of one
// image or the Frames of the others, and Only files named. Reads says what the farm's lookup finds now (decision
// 0295). The form sends the reference the manager looks up at plan and submit:
//
//   publish: project=drb3 sequence=306025 shot=306025_0430 type=plate name=mp01.acescg.undistorted.main version=latest
//
// On the Automate tab (decision 0300) an input that takes images can also be The Version that fired (`fired`, or
// `fired middle` on an input of one image), and a placeholder's context can be Current: the shot of the Version that
// fired, so its reference names no project (`publish: type=.. name=.. version=approved`) and the trigger graph puts
// the Version's in front when it fires. Its version is then a rule: a number would be the same on every shot.
// There the Type and each token are fields that take what is typed, and their menus only suggest (`typed`,
// decision 0332): an Automate set up on a sequence or a show lists what one of its shots publishes, and the others
// publish other things.
//
// The first part touches no page and returns plain values, so node runs it alone (tests/test_dashboard_inputs.py);
// it says what client/comfyfarm_inputs.py says on the panels, the two kept alike by hand. The second part, the
// rows, runs on the page and uses index.html's helpers ($, esc, api, store, destFields, wireShotGrid).
"use strict";

const IN_PREFIX = "publish:";
const IN_FILE_KINDS = ["geometry", "cache", "camera"];
const IN_RULES = ["latest", "approved"];
const IN_FRAMES = ["first", "middle", "last", "number"];
const IN_FRAME_LABELS = { first: "First", middle: "Middle", last: "Last" };
// ShotGrid's statuses as an artist reads them in Reads and the Version menu; others are shown as they are.
const IN_STATUS = { apr: "approved", psh: "pushed", fin: "final", ip: "in progress", rev: "pending review",
                    wtg: "waiting", omt: "omitted", del: "deleted", void: "void" };
const IN_PLAIN = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;      // a word the reference can carry
const IN_TOKEN = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;      // a token typed: the template's dots sit between the tokens
const IN_NUMBERED = /%0?\d*d|#+|\$F\d*|@+/;          // a frame pattern in a file name
const IN_MOVIES = [".mov", ".mp4", ".m4v", ".mxf", ".webm", ".mkv"];
const IN_RANGE = /^(.*?\S)\s+(-?\d+)\s*-\s*(-?\d+)\s*$/;
const IN_ONE = /^(.*?\S)\s+(-?\d+)\s*$/;
const IN_WORD = /^(.*?\S)\s+(first|middle|last)\s*$/i;
const IN_SPAN = /^\s*(-?\d+)\s*-\s*(-?\d+)\s*$/;
const IN_FIRED = /^fired(?:\s+(first|middle|last|-?\d+))?$/;     // the Version that fired an Automate, its frame

// ------------------------------------------------------------ which inputs
function canBePlaceholder(p) {
  return p.type === "sequence" || (p.type === "file" && IN_FILE_KINDS.includes(p.file_takes));
}
function oneImage(p) { return p.type === "sequence" && p.takes === "image"; }
function inputIsCache(p) { return p.file_takes === "cache"; }
// An Automate's input the Version that fired can feed (decision 0300): one that takes images, since a daily is one
// image sequence. Not geometry or a cache: one animation daily holds several instances (Peter, 10 December).
function canBeFired(p) { return p.type === "sequence"; }
// The Version that fired, as the trigger graph reads it: `fired`, or on an input of one image its frame after it.
function firedValue(p, frame, number) {
  if (!oneImage(p)) return "fired";
  if (frame === "number") return `fired ${parseInt(number, 10) || 0}`;
  return `fired ${IN_FRAMES.includes(frame) ? frame : "first"}`;
}

// ------------------------------------------------------------ A path
// The Frame row under A path: an input of one image given a sequence, a movie or a folder, with no frame after it
// (a range is fine: the frame is taken from it).
function wantsFrame(p, text) {
  if (!oneImage(p)) return false;
  text = String(text || "").trim();
  if (!text || text.startsWith(IN_PREFIX)) return false;
  const range = IN_RANGE.exec(text);
  if (range) text = range[1];
  else if (IN_ONE.test(text) || IN_WORD.test(text)) return false;
  const name = text.replace(/\\/g, "/").replace(/\/+$/, "").split("/").pop();
  const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
  return IN_NUMBERED.test(name) || IN_MOVIES.some(m => name.toLowerCase().endsWith(m)) || !ext;
}
// The path as the farm takes it: with the Frame row's word, or its number, after it (decision 0296).
function pathValue(text, frame, number) {
  text = String(text || "").trim();
  if (!text || !IN_FRAMES.includes(frame)) return text;
  if (frame === "number") {
    const range = IN_RANGE.exec(text);
    return `${range ? range[1] : text} ${parseInt(number, 10) || 0}`;
  }
  return `${text} ${frame}`;
}

// ------------------------------------------------------------ A placeholder
// A context as the reference names it: a show and an asset, a sequence or a shot (with the shot's sequence, the
// start of its name, <sequence>_<number>, as the pipeline names shots).
function contextWords(show, kind, entity) {
  show = String(show || "").trim(); entity = String(entity || "").trim();
  if (kind === "asset") return { project: show, asset: entity };
  if (kind === "sequence") return { project: show, sequence: entity };
  const cut = entity.lastIndexOf("_");
  return { project: show, sequence: cut > 0 ? entity.slice(0, cut) : "", shot: entity };
}
// What PlaceholderRdo puts in a token left empty, as Python's capitalize(): `part` -> `defPart`.
function defaultToken(token) {
  token = String(token || "");
  return "def" + token.charAt(0).toUpperCase() + token.slice(1).toLowerCase();
}
function tokensOf(template) {
  return [...new Set([...String(template || "").matchAll(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g)].map(m => m[1]))];
}
// A publish's name from its tokens, as the pipeline names one: a token left empty is its default.
function joinName(template, values) {
  return String(template || "").replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g,
    (_, t) => String((values || {})[t] || "").trim() || defaultToken(t));
}
// The Frames row: {frames: "1001-1100"}, {frames: ""} left empty (all of the publish's frames), or {why}.
function framesWords(text, label) {
  text = String(text || "").trim();
  if (!text) return { frames: "" };
  const m = IN_SPAN.exec(text);
  if (!m || +m[1] > +m[2])
    return { why: `${label}: Frames is ${text}: it is the first and the last frame, 1001-1100. Empty: all of them.` };
  return { frames: `${+m[1]}-${+m[2]}` };
}

// The input's placeholder as the farm reads one: {reference} or {why}, what it lacks as the artist reads it.
// `v`: the rows' {show, kind, entity, type, template, mandatory, tokens, name, version ('latest', 'approved' or a
// number), frame, number, frames, file, current}. A token left empty is its default, but for the flow's mandatory
// ones. An optional input left with no Type sends nothing: {reference: ""}. `current`: an Automate's Current context,
// the shot of the Version that fired (decision 0300): no project, and a rule for its version. `typed`: its tokens
// are typed or picked (decision 0332), so what it lacks says so, and a token holding a dot is refused: the name
// would read back as other tokens.
function inputReference(v, label, p) {
  p = p || {};
  const kind = v.kind || "shot", type = String(v.type || "").trim(), current = !!v.current;
  if (!type && !p.required && (current || !String(v.entity || "").trim())) return { reference: "" };
  if (!current && !String(v.show || "").trim())
    return { why: `${label} is A placeholder, and its context names no show. Pick the Show.` };
  if (!current && !String(v.entity || "").trim())
    return { why: `${label} is A placeholder, and its context names no asset, sequence or shot. Pick one from the `
                  + "list." };
  if (!type) {
    if (!p.required) return { reference: "" };
    return { why: `${label} is A placeholder, and its Type is empty. Pick one.` };
  }
  let name;
  if (v.template) {
    const tokens = v.tokens || {};
    const missing = (v.mandatory || []).filter(t => !String(tokens[t] || "").trim());
    if (missing.length) {
      const one = missing.length === 1, them = one ? "it" : "them";
      return { why: `${label} is A placeholder, and its ${missing.join(" and ")} ${one ? "is" : "are"} empty: `
                    + `the ${type} `
                    + `flow names every publish with ${them}. `
                    + (v.typed ? `Type ${them}, or pick from the ${one ? "list" : "lists"}.`
                       : "Pick from the menus.") };
    }
    const odd = !v.typed ? null : tokensOf(v.template).find(t => {
      const said = String(tokens[t] || "").trim();
      return said && !IN_TOKEN.test(said);
    });
    if (odd)
      return { why: `${label}: its ${odd} is ${String(tokens[odd]).trim()}: a token is one word of letters, digits, `
                    + `_ and -. The ${type} flow puts the dots between its tokens.` };
    name = joinName(v.template, tokens);
  } else {
    name = String(v.name || "").trim();
    if (!name)
      return { why: `${label} is A placeholder, and its Publish is empty. `
                    + (v.typed ? "Type its name, or pick it from the list." : "Pick one from its menu.") };
  }
  const words = current ? { type, name } : { ...contextWords(v.show, kind, v.entity), type, name };
  if (!words.sequence) delete words.sequence;
  let rule = v.version == null || v.version === "" ? "latest" : v.version;
  if (!IN_RULES.includes(rule)) {
    const n = parseInt(String(rule).replace(/^v/, ""), 10);
    if (Number.isNaN(n)) return { why: `${label}: Version is ${rule}: Latest, Latest approved or a version's number.` };
    if (n < 1) return { why: `${label}: Version is ${rule}: give the version's number, or pick Latest.` };
    if (current)
      return { why: `${label}: v${n} would be the same version on every shot it fires on. On the Current context, `
                    + "pick Latest or Latest approved, or give it a Custom context." };
    rule = n;
  }
  words.version = rule;
  if (oneImage(p)) {
    const frame = v.frame || "first";
    words.frame = frame === "number" ? (parseInt(v.number, 10) || 0) : frame;
  } else {
    const f = framesWords(v.frames, label);
    if (f.why) return { why: f.why };
    if (f.frames) words.frames = f.frames;
  }
  const part = String(v.file || "").trim();
  if (part) words.file = part;
  const FIELD = { project: "Show", sequence: "Sequence", shot: "Shot", asset: "Asset", type: "Type", name: "Publish",
                  file: "Only files named" };
  for (const [k, value] of Object.entries(words))
    if (!IN_PLAIN.test(String(value).replace(/^-/, "")))
      return { why: `${label}: its ${FIELD[k] || k} is ${value}: one word of letters, digits, . _ and -, as `
                    + "ShotGrid has it." };
  const order = ["project", "sequence", "shot", "asset", "type", "name", "version", "frame", "frames", "file"];
  return { reference: IN_PREFIX + " " + order.filter(k => k in words).map(k => `${k}=${words[k]}`).join(" ") };
}

// A typed token's list (decision 0332): the values that fit the tokens before it, then the rest of what the
// context's publishes use for it, so a token typed that no publish has doesn't leave the next lists empty.
function tokenMenu(fits, all) { return [...new Set([...(fits || []), ...(all || [])])]; }
// What a typed field's list shows for its text: every value while the field is empty or holds one of them whole (so
// the list opens complete on a value already picked), else the values that start with the text, then those that
// hold it further in. When none holds it the list is whole again, under a line saying so (`none`): what is typed
// stays, and the values are still there to pick. {rows, more, none}: `more`, how many it leaves out past `max`.
function comboRows(items, text, max = 60) {
  const q = String(text || "").trim().toLowerCase(), list = items || [], low = x => String(x).toLowerCase();
  const whole = !q || list.some(x => low(x) === q);
  const held = whole ? list : [...list.filter(x => low(x).startsWith(q)),
                               ...list.filter(x => !low(x).startsWith(q) && low(x).includes(q))];
  const none = !held.length, match = none ? list : held;
  return { rows: match.slice(0, max), more: Math.max(0, match.length - max), none };
}
// The type typed, as the pipeline spells it where it has a flow of that name whatever the case (`Precomp` is
// precomp); as typed where it has none.
function typeTyped(text, flows) {
  const said = String(text || "").trim();
  return (flows || []).find(f => f.toLowerCase() === said.toLowerCase()) || said;
}

const inVersionText = n => "v" + String(parseInt(n, 10) || 0).padStart(3, "0");
// The Version menu, [text, value]: Latest and Latest approved with the version each takes now, then the publish's
// versions, newest first, with their status and who published them.
function versionItems(publish) {
  const pub = publish || {};
  const items = [[pub.latest ? `Latest (${inVersionText(pub.latest)})` : "Latest", "latest"],
                 [pub.approved ? `Latest approved (${inVersionText(pub.approved)})`
                   : publish ? "Latest approved (none yet)" : "Latest approved", "approved"]];
  for (const v of pub.versions || [])
    items.push([`${inVersionText(v.version)} · ${IN_STATUS[v.status] || v.status || ""}${v.by ? " · " + v.by : ""}`,
                parseInt(v.version, 10)]);
  return items;
}
function framesSaid(frames) {
  let m = IN_RANGE.exec(frames || "");
  if (m) return `${+m[2]}-${+m[3]} (${+m[3] - +m[2] + 1} frames)`;
  m = IN_ONE.exec(frames || "");
  return m ? `frame ${m[2]}` : "one file";
}
// Reads, from the farm's lookup (decision 0295): {text, ok}.
function readsText(answer) {
  if (!answer) return { text: "", ok: true };
  if (!answer.ok) return { text: answer.why || "The farm couldn't look it up.", ok: false };
  const s = answer.source || {}, status = IN_STATUS[s.status] || s.status || "";
  return { text: `✓ ${s.type} ${s.name} ${inVersionText(s.version)}${status ? ` (${status})` : ""}`
                 + ` · ${framesSaid(s.frames)}`
                 // its USD made on Tractor before the job runs (decision 0307), or made before
                 + (s.flatten ? " · an Alembic, made one USD on Tractor before the job runs"
                    : s.converted ? " · an Alembic, read as the USD made of it" : ""), ok: true };
}
// The aside's line for an input, "At submit, the farm looks up": what the input gives the farm.
function inputSummary(mode, value, why, p) {
  if (mode === "fired") {
    const at = (IN_FIRED.exec(value || "") || [])[1];
    return !at ? "The Version that fired, its frames" : /^-?\d+$/.test(at) ? `The Version that fired, frame ${at}`
      : `The Version that fired, its ${at} frame`;
  }
  if (mode !== "publish") {
    if (!value) return "nothing";
    const word = IN_WORD.exec(value), one = oneImage(p || {}) && !IN_RANGE.test(value) ? IN_ONE.exec(value) : null;
    return word ? `A path, its ${word[2].toLowerCase()} frame` : one ? `A path, frame ${one[2]}` : "A path, as typed";
  }
  if (why) return "nothing yet: see its Reads line";
  if (!value) return "nothing";
  const w = Object.fromEntries(value.slice(IN_PREFIX.length).trim().split(/\s+/).map(x => x.split("=")));
  const rule = w.version === "latest" ? "Latest" : w.version === "approved" ? "Latest approved"
    : inVersionText(w.version);
  return `${w.type} ${w.name}, ${rule} of ${w.shot || w.asset || w.sequence || "the shot of the Version that fired"}`
    + (w.frame ? `, frame ${w.frame}` : w.frames ? `, ${w.frames}` : "") + (w.file ? `, files named ${w.file}` : "");
}
// What an input's rows start as: its own from last time, else the context last used on this dashboard.
function startRows(saved, last) {
  const s = saved && typeof saved === "object" ? saved : {}, l = last && typeof last === "object" ? last : {};
  const own = !!String(s.show || "").trim() || s.ctx === "current";
  return { mode: ["publish", "fired"].includes(s.mode) ? s.mode : "path",
           ctx: s.ctx === "custom" ? "custom" : "current",
           fframe: s.fframe || "first", fnumber: s.fnumber ?? "", path: s.path || "",
           show: own ? s.show : l.show || "", entity: own ? s.entity || "" : l.entity || "",
           kind: own ? s.kind || "" : l.kind || "",
           type: own ? s.type || "" : "", tokens: own && s.tokens && typeof s.tokens === "object" ? s.tokens : {},
           name: own ? s.name || "" : "", version: s.version ?? "latest", frame: s.frame || "first",
           number: s.number ?? "", frames: s.frames || "", file: s.file || "", pframe: s.pframe || "first",
           pnumber: s.pnumber ?? "" };
}
// An Automate's input read back from what its options say (decision 0300), to edit it: the rows that write it, or
// null for nothing. A placeholder's tokens come back from the menus, asked with its name.
function rowsOf(value) {
  value = String(value || "").trim();
  if (!value) return null;
  const f = IN_FIRED.exec(value);
  if (f) {
    const at = f[1] || "first", num = /^-?\d+$/.test(at);
    return { mode: "fired", fframe: num ? "number" : at, fnumber: num ? at : "" };
  }
  if (value.startsWith(IN_PREFIX)) {
    const w = Object.fromEntries(value.slice(IN_PREFIX.length).trim().split(/\s+/).filter(x => x.includes("="))
      .map(x => [x.slice(0, x.indexOf("=")), x.slice(x.indexOf("=") + 1)]));
    const num = /^-?\d+$/.test(w.frame || ""), version = IN_RULES.includes(w.version) ? w.version
      : w.version ? parseInt(String(w.version).replace(/^v/, ""), 10) || "latest" : "latest";
    return { mode: "publish", ctx: w.project ? "custom" : "current", show: w.project || "",
             kind: w.asset ? "asset" : w.shot ? "shot" : w.sequence ? "sequence" : "",
             entity: w.shot || w.asset || w.sequence || "", type: w.type || "", name: w.name || "", tokens: {},
             version, frame: num ? "number" : w.frame || "first", number: num ? w.frame : "", frames: w.frames || "",
             file: w.file || "" };
  }
  const word = IN_WORD.exec(value);
  return { mode: "path", path: word ? word[1] : value, pframe: word ? word[2].toLowerCase() : "first", pnumber: "" };
}

// ------------------------------------------------------------ the rows (on the page)
const IN_KEY = (wf, name) => `comfyfarm.input.${wf}.${name}`;
const IN_LAST = "comfyfarm.input.context";
const inMenus = new Map();                 // the farm's menus, for the page's session: one ShotGrid query each

async function inPublished(q, refresh) {
  const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v != null && v !== ""));
  const key = qs.toString();
  if (!refresh && inMenus.has(key)) return inMenus.get(key);
  if (refresh) { qs.set("refresh", "true"); inMenus.clear(); }      // what the page kept is older than this
  let r;
  try { r = await api("/api/v1/shotgrid/published?" + qs.toString()); }
  catch (err) { r = { why: err.message, types: [] }; }
  if (!r.why) inMenus.set(key, r);
  return r;
}

// A field that takes what is typed and lists values to pick from (decision 0332), built as the Publish to field
// is: the list opens on the field and narrows as the artist types (comboRows). `items()`: its values now;
// `none(text)`: the line over them when no value holds the text ("" for none). A pick, and Enter, tell the field's
// listeners `change`, as leaving it after typing does. -> {refresh()}: its values changed, for a list that is open.
function inCombo(input, pop, items, none) {
  let hi = -1, shown = [];
  const close = () => {
    pop.hidden = true; hi = -1;
    input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant");
  };
  const fill = () => {
    const r = comboRows(items(), input.value), line = r.none ? none(input.value.trim()) : "";
    shown = r.rows;
    pop.innerHTML = (line ? `<div class="more">${esc(line)}</div>` : "")
      + shown.map((x, i) => `<button type="button" class="opt${i === hi ? " on" : ""}" role="option" `
      + `id="${pop.id}_${i}" aria-selected="${i === hi}" data-i="${i}" tabindex="-1"><span class="mono">${esc(x)}`
      + "</span></button>").join("")
      + (r.more ? `<div class="more">${r.more} more: keep typing to narrow the list</div>` : "");
    if (hi >= 0) input.setAttribute("aria-activedescendant", `${pop.id}_${hi}`);
    else input.removeAttribute("aria-activedescendant");
  };
  const open = () => { fill(); pop.hidden = false; input.setAttribute("aria-expanded", "true"); };
  const said = () => input.dispatchEvent(new Event("change", { bubbles: true }));
  const pick = x => {
    input.value = x; close();
    input.dispatchEvent(new Event("input", { bubbles: true }));
    said();
  };
  input.addEventListener("input", e => { if (e.isTrusted) { hi = -1; open(); } });
  input.addEventListener("focus", open);
  // A click on the field it already is in opens the list again, after a pick or Escape closed it.
  input.addEventListener("mousedown", () => { if (pop.hidden && document.activeElement === input) open(); });
  input.addEventListener("blur", () => setTimeout(() => { if (!pop.contains(document.activeElement)) close(); }, 150));
  input.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (pop.hidden) open();
      if (!shown.length) return;
      e.preventDefault();
      hi = e.key === "ArrowDown" ? Math.min(shown.length - 1, hi + 1) : Math.max(0, hi - 1);
      fill(); document.getElementById(`${pop.id}_${hi}`)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();                                   // never the form's own Enter
      if (!pop.hidden && hi >= 0 && shown[hi]) pick(shown[hi]); else { close(); said(); }
    } else if (e.key === "Escape" && !pop.hidden) {
      e.preventDefault(); close();
    }
  });
  pop.addEventListener("mousedown", e => e.preventDefault());     // keeps the field's focus
  pop.addEventListener("click", e => {
    const b = e.target.closest("button[data-i]");
    if (b) pick(shown[+b.dataset.i]);
  });
  return { refresh() { if (!pop.hidden) fill(); } };
}
// Such a field's markup: `attrs` say what it is (data-token="step", an id), `id` names its list.
function inComboHtml(id, attrs, value, placeholder, label) {
  return `<div class="combo tokc"><input class="mono" ${attrs} role="combobox" aria-autocomplete="list" `
    + `aria-expanded="false" aria-controls="${esc(id)}" aria-label="${esc(label)}" autocomplete="off" `
    + `spellcheck="false" value="${esc(value)}" placeholder="${esc(placeholder)}">`
    + `<div class="pop" id="${esc(id)}" role="listbox" aria-label="${esc(label)}: values to pick" hidden></div></div>`;
}

// One input's rows. `changed` is called on every change, for the form's preview. `o`, the Automate tab's (decision
// 0300): {prefix, pathId, key, fired, current, sample, start, typed}: its ids' start, its path field's id and where
// its rows are kept, so they are its own beside Submit's; whether it offers The Version that fired and the Current
// context; sample(), the shot ({show, kind, entity}) whose menus a Current context lists; start, the rows it starts
// from (an Automate opened to edit); typed, its Type and tokens are typed or picked (decision 0332). With no field
// given, the rows make their own path field.
function inputSlot(wf, p, changed, o = {}) {
  const px = `${o.prefix || "ix_"}${p.name}_`, pathId = o.pathId || "p_" + p.name;
  const label = p.label || p.name, one = oneImage(p), cache = inputIsCache(p), key = o.key || IN_KEY;
  const read = k => { try { return JSON.parse(store.get(k) || "null"); } catch { return null; } };
  const s = { ...startRows(read(key(wf.name, p.name)), read(IN_LAST)), ...(o.start || {}) };
  if (s.mode === "fired" && !o.fired) s.mode = "path";
  let types = null, why = "", flow = null, n = 0, readsN = 0, readsTimer, lastRef = null, near = null;
  // Typed fields (decision 0332): every flow's type, the picked type's lists with no token picked, the fields'
  // lists, and whether the next answer may fill the tokens left empty (only after a Type is picked, or the rows
  // start: never over a field the artist emptied).
  let allFlows = [], base = null, combos = {}, typeCombo = null, fillEmpty = true;
  const el = id => $("#" + px + id);
  const current = () => !!o.current && s.ctx === "current";
  const save = () => {
    const { mode, ctx, show, entity, kind, type, tokens, name, version, frame, number, frames, file, pframe, pnumber,
            fframe, fnumber, path } = s;
    store.set(key(wf.name, p.name), JSON.stringify({ mode, ctx, show, entity, kind, type, tokens, name, version, frame,
                                                     number, frames, file, pframe, pnumber, fframe, fnumber, path }));
    if (s.show && s.entity && !current())
      store.set(IN_LAST, JSON.stringify({ show: s.show, entity: s.entity, kind: s.kind }));
  };
  const values = () => ({
    ...s, current: current(), typed: !!o.typed, template: flow?.template || null, mandatory: flow?.mandatory || [],
  });
  const result = () => s.mode === "publish" ? inputReference(values(), label, p) : { reference: null };
  // Where the menus come from: the context picked, or on Current a shot it fires on (sample()).
  const where = () => current() ? o.sample?.() || null
    : s.show && s.entity ? { show: s.show, kind: s.kind || "shot", entity: s.entity } : null;
  const frameButtons = (k, cur) => Object.entries(IN_FRAME_LABELS).map(([f, t]) =>
    `<button type="button" class="pick${cur === f ? " on" : ""}" data-${k}="${f}" aria-pressed="${cur === f}">`
    + `${t}</button>`).join("");
  const aria = what => `aria-label="${esc(label)}${what}"`;
  const row = (title, body, attrs = "", cls = "") => `<div class="phrow"${attrs}><span class="k">${title}</span>`
    + `<div${cls ? ` class="${cls}"` : ""}>${body}</div></div>`;
  const help = text => `<span class="help">${text}</span>`;
  // A Frame row: First, Middle, Last, or a number typed.
  const frameRow = (k, num) => `<div class="picks" role="group" ${aria(", frame")}>`
    + `${frameButtons(k, s[k] === "number" ? "" : s[k])}</div>`
    + `<input id="${px}${num}" type="number" ${aria(", frame number")} placeholder="or a number" `
    + `value="${esc(s[k] === "number" ? s[num] : "")}">`;
  const FRAMES_HELP = cache ? "Empty: the cache's own keyed frames. A static cache needs them, such as 1001-1100."
    : o.current ? "Optional. Empty: all of the publish's frames (on Current, each shot's own range)."
    : "Optional. Empty: all of the publish's frames. Give first-last to take part of them.";

  function html(field) {
    const req = p.required ? " *" : "";
    field = field ?? `<input id="${pathId}" class="mono" ${aria(" path")} autocomplete="off" value="${esc(s.path)}" `
      + `placeholder="${one ? "/rdo/shows/…/look.jpg, or a sequence or movie" : "/rdo/shows/…"}">`;
    const pframe = !one ? "" : `<div class="inframe" id="${px}pframeRow" hidden><span class="k">Frame</span>`
      + frameRow("pframe", "pnumber")
      + help("The path is a sequence or a movie, and the input takes one image: this frame of it.") + "</div>";
    const fired = !o.fired ? "" : `<div id="${px}firedBox" hidden>` + (one
      ? `<div class="inframe"><span class="k">Frame</span>${frameRow("fframe", "fnumber")}`
        + help("The Version's daily is a sequence or a movie, and the input takes one image: this frame of it.")
        + "</div>"
      : help("Its own frames, as an Automate always read them.")) + "</div>";
    const context = destFields(px, { show: s.show, shot: s.entity, kind: s.kind }, {}, "Asset, sequence or shot");
    const ctxPick = !o.current ? "" : row("Context",
      `<div class="seg" role="group" ${aria(" context: Current or Custom")}>`
      + `<button type="button" data-ctx="current">Current</button><button type="button" data-ctx="custom">Custom`
      + `</button></div><span id="${px}curText">The shot of the Version that fired</span>`
      + `<span class="help" id="${px}ctxHelp"></span>`, "", "inrow");
    const again = `<button type="button" class="small" id="${px}again" title="Ask ShotGrid again (a version was just `
      + `published)" aria-label="Ask ShotGrid again">↻</button>`;
    const modes = (o.fired ? [["fired", "The Version that fired"]] : []).concat([["path", "A path"],
                                                                                ["publish", "A placeholder"]]);
    return `<div class="inslot" id="${px}slot" data-field="inputs.${esc(p.name)}">`
      + `<div class="inhead"><span class="inlabel">${esc(label)}${req}</span>`
      + `<div class="seg" role="group" ${aria(o.fired ? ": the Version that fired, A path or A placeholder"
                                                       : ": A path or A placeholder")}>`
      + modes.map(([m, t]) => `<button type="button" data-mode="${m}">${t}</button>`).join("") + `</div></div>`
      + fired
      + `<div id="${px}pathBox">${field}${pframe}</div>`
      + `<div class="inph" id="${px}ph" hidden>`
      + ctxPick
      + row(o.current ? "" : "Context", context, ` id="${px}cusRow"`, "pubbox inctx")
      + row("Type", `<div class="picks" id="${px}types" role="group" ${aria(", publish type")}></div>`
                    + (o.typed ? inComboHtml(`${px}otypeList`, `id="${px}otype"`, "", "Another type: type it or pick",
                                             `${label}, another publish type`) : "")
                    + `<span class="help" id="${px}typeHelp"></span>`)
      + row("Publish", `<div class="toks" id="${px}toks"></div><span class="help" id="${px}pubHelp"></span>`,
            ` id="${px}pubRow"`)
      + row("Version", `<select id="${px}version" ${aria(", version")}></select>${again}`
                       + `<span class="help" id="${px}verHelp"></span>`, "", "inrow")
      + (one ? row("Frame", frameRow("frame", "number") + help("The input takes one image: this frame of the publish."),
                   "", "inrow")
             : row("Frames", `<input id="${px}frames" class="mono" ${aria(", frames")} placeholder="`
                             + `${cache ? "its keys" : "all"}" value="${esc(s.frames)}">` + help(FRAMES_HELP),
                   "", "inrow"))
      + row("Only files named", `<input id="${px}file" class="mono" ${aria(", only files named")} placeholder="`
                                + `${one || p.type === "sequence" ? "rgba" : "body"}" value="${esc(s.file)}">`
                                + help("Optional: part of a file's name, for a publish that holds several files or "
                                       + "sequences."), "", "inrow")
      + row("Reads", `<div class="reads" id="${px}reads" aria-live="polite"></div>`)
      + "</div></div>";
  }

  // The Frame row under A path, shown when the path wants one.
  function showPathFrame() {
    const row = el("pframeRow");
    if (row) row.hidden = !wantsFrame(p, $("#" + pathId)?.value);
  }
  function pressed(box, attr, value) {
    box?.querySelectorAll(`button[data-${attr}]`).forEach(b => {
      b.classList.toggle("on", b.dataset[attr] === value);
      b.setAttribute("aria-pressed", b.dataset[attr] === value ? "true" : "false");
    });
  }
  function setMode(mode) {
    s.mode = mode === "publish" ? "publish" : mode === "fired" && o.fired ? "fired" : "path";
    pressed(el("slot").querySelector(".inhead"), "mode", s.mode);
    el("pathBox").hidden = s.mode !== "path";
    if (el("firedBox")) el("firedBox").hidden = s.mode !== "fired";
    el("ph").hidden = s.mode !== "publish";
    if (s.mode === "publish" && types === null) loadTypes();
    save(); update();
  }
  // Current or Custom (an Automate's): Current lists a shot it fires on, and its version is a rule.
  function setCtx(ctx) {
    s.ctx = ctx === "custom" ? "custom" : "current";
    if (current() && !IN_RULES.includes(s.version)) s.version = "approved";
    pressed(el("slot"), "ctx", s.ctx);
    if (el("curText")) el("curText").hidden = !current();
    el("cusRow").hidden = current();
    types = null; flow = null; save();
    if (s.mode === "publish") loadTypes(); else update();
  }
  function update() { scheduleReads(); changed(); }

  // The context's types, then the picked type's menus.
  async function loadTypes(refresh) {
    const mine = ++n, at = where();
    near = at;
    if (el("ctxHelp")) el("ctxHelp").textContent = !current() ? ""
      : at ? `So one Automate works on every shot it fires on. The menus list what ${at.entity} publishes`
             + (o.typed ? "; what another shot publishes can be typed." : ".")
      : "So one Automate works on every shot it fires on.";
    if (!at) {
      types = [];
      why = current() ? "Pick the sequences or shots it fires on first: the menus list what one of them publishes."
        : s.show ? "Pick an asset, a sequence or a shot of the show."
        : "Pick the show, then an asset, a sequence or a shot.";
      flow = null; drawTypes(); drawFlow(); update(); return;
    }
    el("typeHelp").textContent = "Asking ShotGrid…";
    const r = await inPublished(at, refresh);
    if (mine !== n || !document.body.contains(el("slot"))) return;
    types = r.types || []; why = r.why || "";
    if (r.flows) allFlows = r.flows;
    if (s.type && !r.why && !types.some(t => t.type === s.type) && !current() && !o.typed) {
      s.type = ""; s.tokens = {}; s.name = "";
    }
    drawTypes();
    if (s.type) await loadFlow(refresh); else { flow = null; drawFlow(); update(); }
  }
  async function loadFlow(refresh) {
    const at = where();
    if (!at) return;
    const mine = ++n, picked = Object.fromEntries(Object.entries(s.tokens).filter(([, v]) => v));
    const q = { ...at, type: s.type };
    let r = await inPublished(Object.keys(picked).length ? { ...q, tokens: JSON.stringify(picked) }
                              : s.name ? { ...q, name: s.name } : q, refresh);
    // A token that no longer fits the ones before it (another was picked) is let go, as PlaceholderRdo does. A
    // typed one stays: it names what another shot publishes.
    const stale = o.typed ? [] : (r.tokens || []).filter(t => picked[t] && (r.menus?.[t] || []).length
                                                              && !r.menus[t].includes(picked[t]));
    if (stale.length) {
      for (const t of stale) delete s.tokens[t];
      const kept = Object.fromEntries(Object.entries(s.tokens).filter(([, v]) => v));
      r = await inPublished(Object.keys(kept).length ? { ...q, tokens: JSON.stringify(kept) } : q, refresh);
    }
    // A typed field's list also holds the values no token narrows: the same answer when none is picked.
    // (Never asked afresh: the answer above just was.)
    const whole = !o.typed || r.why ? null : Object.keys(picked).length || s.name ? await inPublished(q, false) : r;
    if (mine !== n || !document.body.contains(el("slot"))) return;
    flow = r; base = whole;
    if (!o.typed || fillEmpty)
      for (const [t, v] of Object.entries(r.picked || {})) if (!s.tokens[t]) s.tokens[t] = v;   // only one fits
    if (!r.why) fillEmpty = false;
    keepName();
    drawFlow(); save(); update();
  }
  // Typed tokens keep the whole name in step with them, for an answer that later can't be had (ShotGrid away).
  function keepName() {
    if (o.typed && flow?.template && Object.values(s.tokens).some(Boolean)) s.name = joinName(flow.template, s.tokens);
  }
  // Another type picked: its tokens start empty, and those only one value fits are filled.
  function pickType(type) {
    s.type = type; s.tokens = {}; s.name = ""; flow = null; base = null; fillEmpty = true;
    drawTypes(); drawFlow(); save(); loadFlow(false);
  }

  function drawTypes() {
    const shown = [...(types || [])];
    if (s.type && (current() || o.typed) && !shown.some(t => t.type === s.type))
      shown.push({ type: s.type, publishes: 0 });
    el("types").innerHTML = shown.map(t =>
      `<button type="button" class="pick${t.type === s.type ? " on" : ""}" data-type="${esc(t.type)}" `
      + `aria-pressed="${t.type === s.type}">`
      + `<span class="mono">${esc(t.type)}</span><span class="n">${t.publishes}</span></button>`).join("");
    el("typeHelp").className = "help" + (why ? " warn" : "");
    const who = near?.entity || s.entity;
    el("typeHelp").textContent = why || ((types?.length
      ? (current() ? `The types ${who} has published, a shot it fires on; each Version's own shot is looked up when `
                     + "it fires." : `The types ${who} has published, with how many publishes of each.`)
      : types ? `${who} has published nothing yet.` : "")
      + (o.typed && types ? " A type it hasn't published: name it in Another type." : ""));
    typeCombo?.refresh();
  }
  // A typed field's list, and the line it shows when nothing in it holds what is typed (decision 0332).
  const typedList = t => t !== "*" ? tokenMenu(flow?.menus?.[t], base?.menus?.[t])
    : [...new Set([...(flow?.others || []), ...(flow?.publishes || []).map(x => x.name)])];
  const typedNone = (t, text) => {
    const who = near?.entity || "this context";
    return !text ? `${who}'s publishes give nothing to pick here. Type it.`
      : `${who} has no publish with ${text}. It is taken as typed` + (current() ? ", for the shots that have one."
                                                                      : ": Reads says whether the farm finds it.");
  };
  function typedHelp() {
    const help = el("pubHelp"), who = near?.entity || "this context";
    help.className = "help";
    if (flow.template) {
      help.innerHTML = `One field per token of the ${esc(s.type)} flow (<span class="mono">${esc(flow.template)}`
        + `</span>). Each lists what ${esc(who)}'s publishes use, and takes what you type for the other shots. `
        + `Publish name: <b class="mono">${esc(joinName(flow.template, s.tokens))}</b>`;
    } else {
      help.textContent = `No flow names ${s.type}'s publishes, so its name is typed or picked whole.`;
    }
  }
  // The fields are drawn once for a type and its flow, then only told their values: an answer that comes late
  // never takes the field the artist is typing in.
  function drawTyped() {
    const toks = el("toks");
    const fields = flow.template ? flow.tokens : ["*"], mandatory = flow.mandatory || [];
    const shape = JSON.stringify([s.type, flow.template || "", fields]);
    if (toks.dataset.shape !== shape) {
      toks.dataset.shape = shape;
      combos = {};
      toks.innerHTML = fields.map((t, i) => {
        const whole = t === "*", title = whole ? "Publish" : t;
        return `<div class="tok"><span class="tokname${whole ? "" : " mono"}">${esc(title)}</span>`
          + inComboHtml(`${px}tok${i}`, whole ? 'data-name="1"' : `data-token="${esc(t)}"`, "",
                        whole || mandatory.includes(t) ? "Type it or pick" : `${defaultToken(t)} (empty)`,
                        `${label}, ${whole ? "publish" : t}`) + "</div>";
      }).join("");
      toks.querySelectorAll("input").forEach(inp => {
        const t = inp.dataset.token || "*";
        combos[t] = inCombo(inp, inp.nextElementSibling, () => typedList(t), text => typedNone(t, text));
      });
    }
    for (const inp of toks.querySelectorAll("input")) {
      const said = inp.dataset.token ? s.tokens[inp.dataset.token] || "" : s.name || "";
      if (document.activeElement !== inp && inp.value !== said) inp.value = said;
    }
    for (const c of Object.values(combos)) c.refresh();
    typedHelp();
    drawVersions(flow.publish);
  }
  function drawFlow() {
    const row = el("pubRow"), toks = el("toks"), help = el("pubHelp");
    row.hidden = !s.type;
    if (!flow || !s.type || flow.why) {
      toks.innerHTML = ""; delete toks.dataset.shape;
      // With no answer, typed fields say why none is drawn: no shot to list yet, or ShotGrid's own reason.
      help.className = "help" + (flow?.why || (o.typed && s.type && why) ? " warn" : "");
      help.textContent = flow?.why || (o.typed && s.type && !flow ? why : "");
      drawVersions(null);
      return;
    }
    if (o.typed) { drawTyped(); return; }
    help.className = "help";
    if (flow.template) {
      const mandatory = flow.mandatory || [];
      toks.innerHTML = flow.tokens.map(t => {
        const cur = s.tokens[t] || "", menu = [...new Set([...(flow.menus?.[t] || []), ...(cur ? [cur] : [])])];
        const empty = mandatory.includes(t) ? "Pick one" : `${defaultToken(t)} (empty)`;
        return `<label class="tok"><span class="tokname mono">${esc(t)}</span>`
          + `<select data-token="${esc(t)}" aria-label="${esc(label)}, ${esc(t)}">`
          + `<option value="">${esc(empty)}</option>`
          + menu.map(v => `<option${v === cur ? " selected" : ""}>${esc(v)}</option>`).join("") + "</select></label>";
      }).join("");
      help.innerHTML = `One menu per token of the ${esc(s.type)} flow (<span class="mono">${esc(flow.template)}`
        + `</span>), listing what this context's publishes use. Publish name: `
        + `<b class="mono">${esc(joinName(flow.template, s.tokens))}</b>`;
    } else {
      const names = [...new Set([...(flow.others || []), ...(s.name ? [s.name] : [])])];
      toks.innerHTML = `<label class="tok"><span class="tokname">Publish</span>`
        + `<select data-name="1" aria-label="${esc(label)}, publish"><option value="">Pick one</option>`
        + names.map(v => `<option${v === s.name ? " selected" : ""}>${esc(v)}</option>`).join("")
        + "</select></label>";
      help.textContent = `No flow names ${s.type}'s publishes, so its names are listed whole.`;
    }
    drawVersions(flow.publish);
  }
  function drawVersions(publish) {
    // On Current, a rule alone: a number would be the same version on every shot (decision 0300).
    const items = versionItems(current() ? publish && { latest: publish.latest, approved: publish.approved } : publish);
    const sel = el("version");
    if (!items.some(([, v]) => String(v) === String(s.version)) && s.version !== "" && s.version != null)
      items.push([inVersionText(s.version), parseInt(s.version, 10)]);
    sel.innerHTML = items.map(([t, v]) =>
      `<option value="${esc(v)}"${String(v) === String(s.version) ? " selected" : ""}>${esc(t)}</option>`).join("");
    el("verHelp").textContent = current()
      ? "Looked up again each time it fires, on that shot, so a newer approval counts. A number would be the same "
        + "version on every shot, so Current offers none."
      : "Latest skips versions in progress or omitted. Latest approved is the newest apr, psh or fin.";
  }

  // Reads: what the farm's lookup finds for the placeholder now. On Current there is no shot yet: Try shows it.
  function scheduleReads() {
    clearTimeout(readsTimer);
    const box = el("reads");
    if (!box || s.mode !== "publish") return;
    const r = result();
    if (r.why || !r.reference) {
      ++readsN; lastRef = null;
      box.className = "reads" + (r.why ? " bad" : "");
      box.textContent = r.why || "Nothing: an optional input left empty.";
      return;
    }
    if (current()) {
      ++readsN; lastRef = null;
      box.className = "reads info";
      box.textContent = "Looked up each time it fires, on the shot of the Version that fired. Try it on a Version "
        + "(step 3) to see what it reads there. A shot with no such publish stops that run; the Automate stays "
        + "live for the others.";
      return;
    }
    if (r.reference === lastRef) return;
    box.className = "reads"; box.textContent = "Looking it up…";
    readsTimer = setTimeout(async () => {
      const mine = ++readsN;
      let answer;
      try {
        answer = await api("/api/v1/placeholders/lookup", { method: "POST", body: JSON.stringify(
          { workflow: wf.name, param: p.name, reference: r.reference }) });
      } catch (err) { answer = { ok: false, why: err.message }; }
      if (mine !== readsN || !document.body.contains(box)) return;
      lastRef = r.reference;
      const said = readsText(answer);
      box.className = "reads " + (said.ok ? "ok" : "bad");
      box.textContent = said.text;
    }, 700);
  }

  function wire() {
    const slot = el("slot");
    slot.querySelectorAll(".inhead button[data-mode]").forEach(b => { b.onclick = () => setMode(b.dataset.mode); });
    slot.querySelectorAll("button[data-ctx]").forEach(b => { b.onclick = () => setCtx(b.dataset.ctx); });
    const path = $("#" + pathId);
    path?.addEventListener("input", () => { s.path = path.value; save(); showPathFrame(); changed(); });
    const FRAMES = { pframe: "pnumber", frame: "number", fframe: "fnumber" };
    slot.addEventListener("click", e => {
      const b = e.target.closest("button");
      if (!b) return;
      const k = Object.keys(FRAMES).find(x => b.dataset[x]);
      if (k) {
        s[k] = b.dataset[k];
        pressed(b.parentElement, k, s[k]);
        const num = el(FRAMES[k]);
        if (num) num.value = "";
        save(); update();
      } else if (b.dataset.type) {
        pickType(b.dataset.type);
      }
    });
    for (const [k, num] of Object.entries(FRAMES)) {
      el(num)?.addEventListener("input", e => {
        const v = e.target.value.trim();
        s[k] = v ? "number" : "first"; s[num] = v;
        pressed(e.target.closest(".inframe, .inrow"), k, v ? "" : "first");
        save(); update();
      });
    }
    for (const k of ["frames", "file"])
      el(k)?.addEventListener("input", e => { s[k] = e.target.value.trim(); save(); update(); });
    const said = field => {
      if (field.dataset.token) s.tokens[field.dataset.token] = field.value.trim(); else s.name = field.value.trim();
      keepName();
    };
    el("toks").addEventListener("change", e => {
      const sel = e.target.closest("select, input");
      if (!sel) return;
      said(sel); save(); loadFlow(false);
    });
    // A typed field (decision 0332) says its value as it is typed; its lists are asked again once it is left.
    el("toks").addEventListener("input", e => {
      const field = e.target.closest("input");
      if (!field) return;
      said(field); save();
      if (flow && !flow.why) typedHelp();
      update();
    });
    if (el("otype")) {
      typeCombo = inCombo(el("otype"), el("otypeList"),
                          () => allFlows.filter(f => !(types || []).some(t => t.type === f) && f !== s.type),
                          text => text ? `No flow is named ${text}. Taken as typed, its publish's name is typed whole.`
                            : "Type the publish type, as ShotGrid has it.");
      el("otype").addEventListener("change", e => {
        const type = typeTyped(e.target.value, allFlows);
        e.target.value = "";
        if (type && type !== s.type) pickType(type);
      });
    }
    el("version").onchange = e => {
      const v = e.target.value;
      s.version = IN_RULES.includes(v) ? v : parseInt(v, 10);
      save(); update();
    };
    el("again").onclick = async e => {
      e.target.disabled = true;
      try { await loadTypes(true); } finally { e.target.disabled = false; }
    };
    // The context: the Publish to field's, its own per input (decision 0242).
    wireShotGrid(px, "Not in ShotGrid's lists: pick one from the list, as the lookup asks ShotGrid by that name");
    let wait;
    const ctx = () => {
      const d = destValues(px);
      if (d.show === (s.show || null) && d.shot === (s.entity || null) && (d.kind || "") === (s.kind || "")) return;
      s.show = d.show || ""; s.entity = d.shot || ""; s.kind = d.kind || "";
      types = null; flow = null; save();
      clearTimeout(wait); wait = setTimeout(() => loadTypes(false), 500);
    };
    for (const id of ["show", "shot"]) for (const ev of ["input", "change"]) el(id).addEventListener(ev, ctx);
    el("shot").addEventListener("kindchange", ctx);
    showPathFrame();
    if (o.current) {
      pressed(slot, "ctx", s.ctx);
      el("curText").hidden = !current();
      el("cusRow").hidden = current();
    }
    setMode(s.mode);
  }

  return {
    html, wire, setMode,
    get mode() { return s.mode; },
    // What the form sends for it: the path (with its Frame), the Version that fired or the reference; "" with nothing.
    value() {
      if (s.mode === "publish") return result().reference || "";
      if (s.mode === "fired") return firedValue(p, s.fframe, s.fnumber);
      const path = $("#" + pathId)?.value || "";
      return wantsFrame(p, path) ? pathValue(path, s.pframe, s.pnumber) : path.trim();
    },
    error() { return s.mode === "publish" ? result().why || "" : ""; },
    summary() { const r = result(); return inputSummary(s.mode, this.value(), r.why, p); },
    // The shot a Current context lists changed (an Automate's sequences): its menus are asked again.
    sampleChanged() { if (current() && s.mode === "publish") { types = null; flow = null; loadTypes(); } },
  };
}
