// The workflow pickers on the Submit and Batch Submit tabs: Provider > Task > Workflow
// (decision 0054), a search over every workflow, and their pictures (decision 0079).
//
// The same menus every client draws, from GET /api/v1/catalog?hidden=true. The dashboard
// lists the farm's hidden workflows too (its GPU test), marked. No show is picked here: it
// comes from the input path, so a workflow the policy refuses a show is said when the job is
// planned, as before.
//
// The Submit form is still built from GET /api/v1/workflows, and #wfSelect stays its
// workflow picker: what reads it is unchanged. Batch Submit's is #batchWf, and it lists only
// the workflows a batch can run (batch.js gives their names). When the catalogue can't be
// read, each keeps the plain list it had, and the other pickers, the search and the pictures
// stay hidden.
//
// Loaded before the dashboard's own script, whose helpers it uses when called ($, esc, api,
// state, switchWorkflow). Its entry points: catalogInit() once the workflows are loaded,
// catalogShow(name) to pick a workflow on Submit (a deep link), and catalogPicker() for
// another tab's pickers (batch.js). catalogPick(), catalogWhere(), catalogOnly(),
// catalogSearch(), catalogPages() and the label functions touch no page, so a test runs them
// alone (tests/test_dashboard_catalog.py).
"use strict";

let catalogTree = null;            // the catalogue's providers, or null: the plain list
let catalogSubmit = null;          // Submit's pickers (catalogPicker)

// A provider's name in its picker.
function catalogProviderLabel(p) {
  return p.label + (p.offsite ? " (off-site)" : "");
}

// A workflow's name in its picker, with what an artist's menu wouldn't show.
function catalogWorkflowLabel(w) {
  const notes = [];
  if (w.hidden) notes.push("hidden from artists");
  if (w.enabled === false) notes.push("turned off");
  return w.label + (notes.length ? ` (${notes.join(", ")})` : "");
}

// A task's workflows, the ones artists see first and those hidden from them after, each kept in
// the catalogue's order (decision 0213): with a hundred hidden ports in Image, the artists' few
// would be lost among them.
function catalogArtistsFirst(ws) {
  return [...(ws || []).filter(w => !w.hidden), ...(ws || []).filter(w => w.hidden)];
}

// A workflow's name on its card: its picture says when it is hidden from artists.
function catalogCardLabel(w) {
  return w.label + (w.enabled === false ? " (turned off)" : "");
}

// Which of a task's cards show (decision 0213): `per` a page, page `page` (from 0) of them, kept
// in range. {page, pages, from, to: the slice, buttons: the page numbers to offer, null for a gap},
// the first, the last, and the pages either side of this one.
function catalogPages(count, per, page) {
  const pages = Math.max(1, Math.ceil(count / Math.max(1, per)));
  const at = Math.min(Math.max(0, page || 0), pages - 1);
  const shown = [...new Set([0, at - 1, at, at + 1, pages - 1])].filter(x => x >= 0 && x < pages).sort((a, b) => a - b);
  const buttons = [];
  shown.forEach((x, i) => { if (i && x - shown[i - 1] > 1) buttons.push(null); buttons.push(x); });
  return { page: at, pages, from: at * per, to: Math.min(count, (at + 1) * per), buttons };
}

// Where a workflow is in the menus: {provider, task} as the pickers' values ("" for no
// task), or null.
function catalogWhere(providers, name) {
  for (const p of providers || []) {
    for (const t of p.tasks || []) {
      if ((t.workflows || []).some(w => w.name === name)) return { provider: p.name, task: t.name ?? "" };
    }
  }
  return null;
}

// The menus with only the named workflows in them (Batch Submit's: the ones a batch can run).
// A task or a provider left with nothing is left out, as the catalogue leaves out empty ones.
function catalogOnly(providers, names) {
  const keep = new Set(names || []);
  return (providers || []).map(p => ({
    ...p, tasks: (p.tasks || []).map(t => ({ ...t, workflows: (t.workflows || []).filter(w => keep.has(w.name)) }))
                                .filter(t => t.workflows.length),
  })).filter(p => p.tasks.length);
}

// What the three pickers show for a choice: each one's options and what it has picked. A
// choice that isn't there (none yet, or gone) is the first. Values are names; a task with
// no name ("Other") is "".
function catalogPick(providers, provider, task, workflow) {
  const ps = providers || [];
  const p = ps.find(x => x.name === provider) || ps[0];
  const ts = p ? p.tasks || [] : [];
  const t = (task != null && ts.find(x => (x.name ?? "") === task)) || ts[0];
  const ws = catalogArtistsFirst(t ? t.workflows : []);
  const w = ws.find(x => x.name === workflow) || ws[0];
  return {
    providers: ps.map(x => ({ value: x.name, label: catalogProviderLabel(x) })),
    tasks: ts.map(x => ({ value: x.name ?? "", label: x.label })),
    workflows: ws.map(x => ({ value: x.name, label: catalogWorkflowLabel(x), title: x.description || "" })),
    provider: p ? p.name : null, task: t ? t.name ?? "" : null, workflow: w ? w.name : null,
  };
}

// The workflows a search finds, best first: each word typed is in its name, its label, its
// description, its task or its provider (any case, in any order). One whose label starts with
// what was typed comes first, then the ones with more of the words in their label, each in
// menu order.
// Each: {name, label, path ("ComfyUI Local › Masking"), description, thumbnail, offsite}.
function catalogSearch(providers, query, limit = 12) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return [];
  const words = q.split(/\s+/);
  const found = [];
  for (const p of providers || []) {
    for (const t of p.tasks || []) {
      for (const w of t.workflows || []) {
        const label = catalogWorkflowLabel(w);
        const text = [w.name, label, w.description, t.label, p.label].join(" ").toLowerCase();
        if (!words.every(x => text.includes(x))) continue;
        const l = label.toLowerCase();
        found.push({ rank: l.startsWith(q) ? 0 : 1 + words.filter(x => !l.includes(x)).length, order: found.length,
                     name: w.name, label, path: `${catalogProviderLabel(p)} › ${t.label}`,
                     description: w.description || "", thumbnail: !!w.thumbnail, offsite: !!p.offsite });
      }
    }
  }
  return found.sort((a, b) => a.rank - b.rank || a.order - b.order).slice(0, limit)
              .map(({ rank, order, ...f }) => f);
}

// A workflow's picture (GET /api/v1/workflows/<name>/thumbnail), with the API key when there
// is one: an <img> can't send it as a header.
function catalogThumb(name) {
  const key = $("#key")?.value.trim();
  return `/api/v1/workflows/${encodeURIComponent(name)}/thumbnail` + (key ? "?key=" + encodeURIComponent(key) : "");
}

// Where a workflow is in the menus, as Submit's form heads it: "ComfyUI Local › Masking", or "".
function catalogPath(name) {
  for (const p of catalogTree || []) {
    for (const t of p.tasks || []) {
      if ((t.workflows || []).some(w => w.name === name)) return `${catalogProviderLabel(p)} › ${t.label}`;
    }
  }
  return "";
}

// The pickers of one tab, drawn from `tree`: three menus (ids.provider, ids.task, ids.workflow),
// a search field and its list (ids.search, ids.results) and, where the tab has one, the cards
// of the picked task's workflows with their pictures (ids.cards, headed by ids.cardsHead), two
// rows a page with their page buttons (ids.pager, decision 0213), or the picked workflow alone
// with its picture and description (ids.picked: Batch, decision 0082).
// onPick(name) runs after a workflow is picked by any of them; show(name) picks one without it.
function catalogPicker(tree, ids, onPick) {
  const el = id => (id ? $(id) : null);
  const search = el(ids.search), list = el(ids.results), cards = el(ids.cards), head = el(ids.cardsHead);
  const picked = el(ids.picked);
  const pager = el(ids.pager);
  let hits = [], at = 0;
  let shown = null, page = 0, per = 0;          // the cards' pick, their page, and how many a page

  function fill(choice) {
    const pick = catalogPick(tree, choice.provider, choice.task, choice.workflow);
    const put = (sel, options, value) => {
      $(sel).innerHTML = options.map(o => `<option value="${esc(o.value)}"${o.title ? ` title="${esc(o.title)}"` : ""}>` +
                                          `${esc(o.label)}</option>`).join("");
      $(sel).value = value ?? "";
    };
    put(ids.provider, pick.providers, pick.provider);
    put(ids.task, pick.tasks, pick.task);
    put(ids.workflow, pick.workflows, pick.workflow);
    drawCards(pick);
    return pick;
  }
  // Two rows of cards a page, as many a row as the grid's width takes; six when it isn't drawn yet.
  function perPage() {
    const cols = getComputedStyle(cards).gridTemplateColumns.split(" ").filter(x => /px$/.test(x)).length;
    return 2 * (cols || 6);
  }
  // The picked task's cards: the page that holds the picked workflow, or page `keep` when one of
  // the page buttons was pressed. With no page buttons to press, all of them.
  function drawCards(pick, keep = null) {
    if (picked) drawPicked(pick);
    if (!cards) return;
    shown = pick;
    const p = tree.find(x => x.name === pick.provider);
    const t = p && (p.tasks || []).find(x => (x.name ?? "") === pick.task);
    const ws = catalogArtistsFirst(t ? t.workflows : []);
    per = pager ? perPage() : Math.max(1, ws.length);
    const mine = Math.max(0, ws.findIndex(w => w.name === pick.workflow));
    const pg = catalogPages(ws.length, per, keep ?? Math.floor(mine / per));
    page = pg.page;
    const hid = ws.filter(w => w.hidden).length;
    const many = `${ws.length} workflow${ws.length === 1 ? "" : "s"}`
      + (pg.pages > 1 ? ` · ${pg.from + 1}–${pg.to}` : "");
    const help = hid && hid < ws.length
      ? `For artists first (${ws.length - hid}), then the ${hid} hidden from artists, marked on their picture`
      : "Pictures from each workflow folder's thumbnail.webp";
    if (head) head.innerHTML = t ? `<span class="lbl">${esc(t.label)} <span class="faint">· ${many}</span></span>`
      + `<span class="help">${help}</span>` : "";
    if (pager) pager.innerHTML = pg.pages < 2 ? "" : drawPager(pg, t.label);
    cards.innerHTML = ws.slice(pg.from, pg.to).map(w => {
      const on = w.name === pick.workflow;
      return `<button type="button" class="wfcard${on ? " on" : ""}"
        data-wf="${esc(w.name)}" title="${esc(w.description || "")}" aria-pressed="${on}">
        <span class="wfthumb">${w.thumbnail ? `<img src="${esc(catalogThumb(w.name))}" alt="" loading="lazy">`
          : `<span class="nopic">no preview yet</span>`}
          <span class="tags">${p?.offsite ? '<span class="lbl offsite">Off-site</span>' : ""}${w.hidden
            ? '<span class="lbl hidtag">Hidden from artists</span>' : ""}</span></span>
        <span class="wftext"><span class="wfname">${esc(catalogCardLabel(w))}</span>
        <span class="wfdesc">${esc(w.description || "")}</span></span></button>`;
    }).join("");
  }
  // ‹ 1 … 4 5 6 … 9 ›: the page buttons under the cards.
  function drawPager(pg, task) {
    const go = (n, label, text, on = false) => `<button type="button" data-page="${n}" aria-label="${label}"`
      + `${on ? ' class="on" aria-current="page"' : ""}${n < 0 || n >= pg.pages ? " disabled" : ""}>${text}</button>`;
    return `<div class="seg" role="group" aria-label="Pages of ${esc(task)}'s workflows">`
      + go(pg.page - 1, "Previous page", "‹")
      + pg.buttons.map(n => n === null ? '<span class="gap" aria-hidden="true">…</span>'
        : go(n, `Page ${n + 1} of ${pg.pages}`, n + 1, n === pg.page)).join("")
      + go(pg.page + 1, "Next page", "›") + "</div>";
  }
  function drawPicked(pick) {
    const p = tree.find(x => x.name === pick.provider);
    const t = p && (p.tasks || []).find(x => (x.name ?? "") === pick.task);
    const w = t && (t.workflows || []).find(x => x.name === pick.workflow);
    picked.innerHTML = w ? `<span class="wfthumb">${w.thumbnail ? `<img src="${esc(catalogThumb(w.name))}" alt="">`
        : `<span class="nopic">no preview yet</span>`}${p.offsite ? '<span class="lbl offsite">Off-site</span>' : ""}</span>
      <span class="wftext"><span class="lbl">${esc(`${catalogProviderLabel(p)} › ${t.label}`)}</span>
      <span class="wfname">${esc(catalogWorkflowLabel(w))}</span><span class="wfdesc">${esc(w.description || "")}</span></span>`
      : "";
  }
  function show(name) {
    const where = catalogWhere(tree, name);
    if (where) fill({ ...where, workflow: name });
    else $(ids.workflow).value = name;
  }
  function pick(name) {
    show(name);
    closeList();
    onPick(name);
  }

  // The search's list: ↑ ↓ move, Enter picks, Escape closes; a click picks.
  function drawList() {
    if (!list) return;
    list.hidden = !search.value.trim();
    list.innerHTML = hits.length ? hits.map((h, n) => `<div class="wfhit${n === at ? " on" : ""}" role="option"
        id="${esc(list.id)}-${n}" aria-selected="${n === at}" data-wf="${esc(h.name)}">
        <span class="wfthumb">${h.thumbnail ? `<img src="${esc(catalogThumb(h.name))}" alt="" loading="lazy">` : ""}</span>
        <span class="wfhittext"><b>${esc(h.label)}</b><span>${esc(h.path)}</span></span></div>`).join("")
      : `<div class="wfnone">No workflow matches “${esc(search.value.trim())}”.</div>`;
    search.setAttribute("aria-expanded", String(!list.hidden));
    search.setAttribute("aria-activedescendant", hits.length && !list.hidden ? `${list.id}-${at}` : "");
  }
  function closeList() {
    if (!list) return;
    list.hidden = true;
    search.setAttribute("aria-expanded", "false");
  }

  $(ids.provider).onchange = () => { fill({ provider: $(ids.provider).value }); onPick($(ids.workflow).value); };
  $(ids.task).onchange = () => { fill({ provider: $(ids.provider).value, task: $(ids.task).value }); onPick($(ids.workflow).value); };
  $(ids.workflow).onchange = () => { drawCards(catalogPick(tree, $(ids.provider).value, $(ids.task).value, $(ids.workflow).value));
                                     onPick($(ids.workflow).value); };
  if (cards) cards.onclick = e => { const b = e.target.closest("[data-wf]"); if (b) pick(b.dataset.wf); };
  if (pager) pager.onclick = e => {
    const b = e.target.closest("button[data-page]");
    if (b && !b.disabled && shown) drawCards(shown, Number(b.dataset.page));
  };
  // A wider or narrower page takes more or fewer cards a row: the same two rows, the page that
  // holds the first card shown. Also when the tab first shows, its grid drawn at last.
  if (cards && pager && window.ResizeObserver) new ResizeObserver(() => {
    if (shown && perPage() !== per) drawCards(shown, Math.floor(page * per / perPage()));
  }).observe(cards);
  if (search && list) {
    search.oninput = () => { hits = catalogSearch(tree, search.value); at = 0; drawList(); };
    search.onfocus = () => { if (search.value.trim()) drawList(); };
    search.onkeydown = e => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!hits.length) return;
        at = (at + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length;
        drawList();
        list.querySelector(".wfhit.on")?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (hits[at]) { pick(hits[at].name); search.value = ""; search.blur(); }
      } else if (e.key === "Escape") {
        closeList();
      }
    };
    // pointerdown, not click: picking before the field's blur closes the list.
    list.onpointerdown = e => {
      const h = e.target.closest("[data-wf]");
      if (h) { e.preventDefault(); pick(h.dataset.wf); search.value = ""; search.blur(); }
    };
    search.onblur = () => setTimeout(closeList, 0);
  }
  return { fill, show, tree };
}

// Once GET /api/v1/workflows is in: read the catalogue and draw Submit's pickers. A workflow
// the catalogue doesn't place (it can't be read, or it is older than the workflow list) keeps
// the plain list, so no workflow is ever out of reach.
async function catalogInit() {
  try {
    catalogTree = (await api("/api/v1/catalog?hidden=true")).providers || null;
  } catch {
    catalogTree = null;
  }
  if (catalogTree && (!catalogTree.length || state.workflows.some(w => !catalogWhere(catalogTree, w.name)))) {
    catalogTree = null;
  }
  $("#catalogPickers").classList.toggle("plain", !catalogTree);
  if (!catalogTree) return;
  catalogSubmit = catalogPicker(catalogTree, { provider: "#provSelect", task: "#taskSelect", workflow: "#wfSelect",
                                               search: "#wfSearch", results: "#wfResults", cards: "#wfCards",
                                               cardsHead: "#wfCardsHead", pager: "#wfPager" },
                                () => switchWorkflow());
  catalogSubmit.fill({});
}

// Pick a workflow on Submit by name; its provider and task follow.
function catalogShow(name) {
  if (catalogSubmit) catalogSubmit.show(name);
  else $("#wfSelect").value = name;
}
