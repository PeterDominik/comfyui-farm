// The Queue tab's table, drawn again only where it changed (decision 0091).
//
// The table used to be rebuilt whole on every live update and every second while a job ran,
// on whatever tab was open: with a few hundred jobs that is most of what the page spends its
// time on, and it loses the hover and a selection in the rows. Now each job's rows (its row,
// and its details while they're open) are kept as the HTML they were drawn from, and only the
// jobs whose HTML changed are drawn again; the whole table only when the list itself changed
// (a job in or out, or the order). The page draws it only while the Queue tab is open.
//
// queueChanges() decides, and touches no page, so node runs it alone; queueDraw() applies it.
"use strict";

// What to draw again: {all: true} when the jobs or their order differ from those drawn
// before, else {all: false, ids: [the jobs whose HTML changed]}. `drawn`: {ids, html} as
// queueDraw() keeps it (html: Map or object, id -> HTML); `rows`: [[id, html], …] in order.
function queueChanges(drawn, rows) {
  const ids = rows.map(r => r[0]);
  const before = drawn?.ids || null;
  if (!before || before.length !== ids.length || before.some((id, i) => id !== ids[i])) return { all: true, ids };
  const html = drawn.html instanceof Map ? drawn.html : new Map(Object.entries(drawn.html || {}));
  return { all: false, ids: rows.filter(([id, h]) => html.get(id) !== h).map(r => r[0]) };
}

// Draws `rows` into the table body `body`, keeping what didn't change. `empty`: the HTML
// shown when there are no rows. Each job's HTML is its <tr class="row" data-id> and,
// while open, the <tr class="detail"> right after it.
const queueDrawn = { ids: null, html: new Map() };
function queueDraw(body, rows, empty) {
  const change = queueChanges(queueDrawn, rows);
  if (change.all) {
    body.innerHTML = rows.length ? rows.map(r => r[1]).join("") : empty;
  } else {
    const html = new Map(rows);
    for (const id of change.ids) {
      const row = body.querySelector(`tr.row[data-id="${CSS.escape(id)}"]`);
      if (!row) { body.innerHTML = rows.map(r => r[1]).join(""); break; }
      const next = row.nextElementSibling;
      if (next && next.classList.contains("detail")) next.remove();
      const t = document.createElement("template");
      t.innerHTML = html.get(id);
      row.replaceWith(t.content);
    }
  }
  queueDrawn.ids = rows.map(r => r[0]);
  queueDrawn.html = new Map(rows);
}

// The table is drawn from scratch next time (the page's filters or columns changed).
function queueForget() { queueDrawn.ids = null; queueDrawn.html = new Map(); }
