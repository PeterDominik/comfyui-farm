// The dashboard's Usage tab (README, Usage; decision 0050).
//
// Jobs, GPU hours and failures over the last 7, 30 or 90 days, per day, show, definition or
// machine, for every show and definition or for one of each. From job_metrics, so the
// numbers outlive the jobs. A job here is a run: a job, or one batch of a texture set.
// Clicking a show or a definition shows it per day. Read-only.
//
// From GET /api/v1/usage: when the tab opens, when a choice changes, then every 60 s while
// it is open.
//
// Cost (decision 0371): where the manager's config gives a rate per GPU hour for GPU types, a
// Cost column says what each row's GPU hours cost at the rate of the GPU type each job ran on,
// and a line above the table says the rates. With no rate there is neither.
//
// Loaded after the dashboard's own script, whose helpers it uses ($, esc, api, store). Its
// entry point: usageShown() when the tab opens. usageLabel(), usageHours(), usageHoursTip(),
// usageFailed(), usageWait(), usageBar(), usageTotal(), usageQuery(), usageMoney(),
// usageCostTip(), usageUnpriced(), usageRates() and usageSum() touch no page, so a test runs
// them alone (tests/test_dashboard_usage.py).
"use strict";

const USAGE_SECONDS = 60;                           // between reads while the tab is open
const USAGE_COLUMN = { day: "Day", show: "Show", workflow: "Definition", machine: "Machine" };
const USAGE_WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const USAGE_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const USAGE_OUTSIDE = "Outside providers: what they charged is on Spend";
const USAGE_COST = "Each job's GPU hours at the rate of the GPU type it ran on, whatever its outcome: a failed " +
  "run held the GPU too. What outside providers charged is on Spend.";
let usageAt = 0, usageData = null, usageError = "", usageLoading = false;
const usageChoice = { days: 30, by: "day", show: null, workflow: null };

// A row's first cell: Sun 22 Nov for a day, its label otherwise.
function usageLabel(row, by) {
  if (by !== "day") return row.label;
  const [y, m, d] = row.key.split("-").map(Number);
  return `${USAGE_WEEKDAYS[new Date(y, m - 1, d).getDay()]} ${d} ${USAGE_MONTHS[m - 1]}`;
}

// GPU hours as people read them: 0, <0.1, 12.5, 1,204.
function usageHours(seconds) {
  const h = (seconds || 0) / 3600;
  if (!h) return "0";
  if (h < 0.1) return "<0.1";
  return h < 100 ? h.toFixed(1) : Math.round(h).toLocaleString("en-US");
}

// The GPU hours cell's tooltip: how many of them went on runs that didn't finish done.
function usageHoursTip(row) {
  const all = `${usageHours(row.gpu_seconds)} GPU hours, from each run's start on the GPU until it finished`;
  return row.lost_seconds ? `${all}; ${usageHours(row.lost_seconds)} of them on runs that failed or were cancelled`
                          : all;
}

// Failed runs, with their share of the runs.
function usageFailed(row) {
  return row.failed ? `${row.failed} (${Math.round(100 * row.failed / row.jobs)}%)` : "0";
}

// The average wait to be given to a machine: 45s, 4 min, 1.5 h; — when none was.
function usageWait(seconds) {
  if (seconds == null) return "—";
  if (seconds < 60) return Math.round(seconds) + "s";
  return seconds < 5940 ? Math.round(seconds / 60) + " min" : (seconds / 3600).toFixed(1) + " h";
}

// The bar's length, 0 to 100, against the row with the most GPU hours.
function usageBar(row, rows) {
  const top = Math.max(0, ...rows.map(r => r.gpu_seconds || 0));
  return top ? Math.round(1000 * (row.gpu_seconds || 0) / top) / 10 : 0;
}

// The line above the table: what it covers, and its totals.
function usageTotal(u) {
  const t = u.total, label = u.workflows.find(w => w.name === u.workflow)?.label || u.workflow;
  const scope = [u.show == null ? "" : `show ${u.show || "(none)"}`, u.workflow == null ? "" : label]
    .filter(Boolean).join(", ");
  const frames = t.frames.toLocaleString("en-US");
  const cost = u.cost && t.cost != null ? ` (${usageMoney(t.cost, u.cost.currency)})` : "";
  return `${scope ? scope + ": " : ""}${t.jobs} job${t.jobs === 1 ? "" : "s"}, ` +
         `${usageHours(t.gpu_seconds)} GPU hours${cost}, ` +
         `${usageFailed(t)} failed, ${t.cancelled} cancelled, ${frames} frames done, ` +
         `since ${usageLabel({ key: u.since }, "day")}`;
}

// The request for the choices: days, per what, and the show and definition if one is picked.
function usageQuery(c) {
  let q = `/api/v1/usage?days=${c.days}&by=${c.by}`;
  if (c.show != null) q += `&show=${encodeURIComponent(c.show)}`;
  if (c.workflow != null) q += `&workflow=${encodeURIComponent(c.workflow)}`;
  return q;
}

// An amount as people read it: $246.17, $1,204.00, <$0.01; — where there is none.
function usageMoney(amount, currency) {
  if (amount == null) return "—";
  if (amount > 0 && amount < 0.01) return `<${currency}0.01`;
  return currency + amount.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// The Cost cell's tooltip: what it is, and the GPU hours it leaves out: those on a GPU type
// with no rate, and those at outside providers, whose charge is on Spend.
function usageCostTip(row) {
  if (row.outside) return USAGE_OUTSIDE;
  const left = [];
  if (row.unpriced_seconds) left.push(`${usageHours(row.unpriced_seconds)} GPU hours on a GPU type with no rate`);
  if (row.outside_seconds) left.push(`${usageHours(row.outside_seconds)} at outside providers (on Spend)`);
  if (row.cost == null) return left.length ? `No cost: ${left.join(", and ")}` : "No GPU hours";
  const without = left.length ? `, without ${left.join(" and ")}` : "";
  return `GPU hours at the rate of the GPU type each job ran on${without}`;
}

// What the line above the table warns of: the GPU hours of these days that are in no cost,
// and the GPU types they ran on. "" when every hour has a rate.
function usageUnpriced(u) {
  const seconds = u.total.unpriced_seconds, hours = `${usageHours(seconds)} GPU hours`;
  if (!seconds) return "";
  return u.cost.unpriced.length ? `No rate for ${u.cost.unpriced.join(", ")}: ${hours} are in no cost.`
                                : `${hours} ran on a GPU whose type wasn't recorded: they are in no cost.`;
}

// The line above the table: each rate, and the hours that have none.
function usageRates(u, esc) {
  const c = u.cost, per = r => `${esc(r.gpu)} · ${esc(usageMoney(r.rate, c.currency))}`;
  const bare = usageUnpriced(u);
  return `<span class="lbl" title="${esc(USAGE_COST)}">Rate per GPU hour</span>` +
         c.rates.map(r => `<span class="chip">${per(r)}</span>`).join("") +
         (bare ? `<span class="warn">${esc(bare)}</span>` : "");
}

// The table's last row, every row added up: its cells after the first, as the rows have them.
function usageSum(u) {
  const t = u.total, cost = u.cost ? [usageMoney(t.cost, u.cost.currency)] : [];
  return [String(t.jobs), String(t.done), usageFailed(t), String(t.cancelled), usageHours(t.gpu_seconds), "", ...cost,
          t.frames.toLocaleString("en-US"), usageWait(t.wait_seconds)];
}

// ------------------------------------------------------------- the page
function renderUsage() {
  if (!$("#tab-usage")) return;
  const u = usageData, c = usageChoice;
  const seg = (id, v) => $(id).querySelectorAll("button")
    .forEach(b => b.classList.toggle("on", b.dataset.v === String(v)));
  seg("#usageDays", c.days);
  seg("#usageBy", c.by);
  const pick = (id, items, current, every) => {
    const list = [...items];
    if (current != null && !list.some(i => i.value === current)) {     // picked, though nothing of it is in the span
      list.push({ value: current, text: current || "no show" });
    }
    $(id).innerHTML = `<option value="-1">${every}</option>` + list.map((i, n) =>
      `<option value="${n}"${i.value === current ? " selected" : ""}>${esc(i.text)}</option>`).join("");
    $(id).dataset.values = JSON.stringify(list.map(i => i.value));
  };
  pick("#usageShow", (u?.shows || []).map(s => ({ value: s, text: s || "no show" })), c.show, "every show");
  pick("#usageWorkflow", (u?.workflows || []).map(w => ({ value: w.name, text: w.label })), c.workflow,
       "every definition");
  $("#usageNote").textContent = usageError || (u ? usageTotal(u) : "");
  $("#usageNote").className = "envhelp" + (usageError ? " err" : "");
  $("#usageCsv").href = u ? `/api/v1/job-metrics?format=csv&since=${u.since}` : "/api/v1/job-metrics?format=csv";
  $("#usageHead").textContent = USAGE_COLUMN[u?.by || c.by];
  const priced = !!u?.cost, money = priced ? u.cost.currency : "";     // the Cost column, where the farm has rates
  $("#usageCostHead").hidden = !priced;
  $("#usageCostHead").title = USAGE_COST;
  $("#usageRates").hidden = !priced;
  $("#usageRates").innerHTML = priced ? usageRates(u, esc) : "";
  const rows = u?.rows || [], by = u?.by || c.by, opens = by === "show" || by === "workflow";
  const empty = u ? "No jobs finished in these days." : usageError ? "" : "Loading…";
  // With a cost the table ends in a row that adds it up: the line above says the rest already.
  const sum = priced ? `<tr class="sum"><td>${u.days} days</td>` +
                       `${usageSum(u).map(x => `<td class="num">${esc(x)}</td>`).join("")}</tr>` : "";
  $("#usageRows").innerHTML = rows.length ? rows.map((r, n) => {
    const name = esc(usageLabel(r, by)), tip = esc(usageHoursTip(r));
    const key = by === "workflow" && r.label !== r.key ? ` <span class="muted mono">${esc(r.key)}</span>` : "";
    const cls = `${opens ? "row" : ""}${r.jobs ? "" : " muted"}`, title = opens ? ` title="${name} per day"` : "";
    const outside = priced && r.outside ? `<span class="sub">${esc(USAGE_OUTSIDE)}</span>` : "";
    const cost = priced ? `<td class="num${r.cost == null ? " muted" : ""}" title="${esc(usageCostTip(r))}">` +
                          `${esc(usageMoney(r.cost, money))}</td>` : "";
    return `<tr class="${cls}" data-n="${n}"${title}>
      <td>${name}${key}${outside}</td><td class="num">${r.jobs}</td><td class="num">${r.done}</td>
      <td class="num${r.failed ? " err" : ""}">${usageFailed(r)}</td><td class="num">${r.cancelled}</td>
      <td class="num" title="${tip}">${usageHours(r.gpu_seconds)}</td>
      <td title="${tip}"><div class="ubar"><i style="width:${usageBar(r, rows)}%"></i></div></td>${cost}
      <td class="num">${r.frames.toLocaleString("en-US")}</td><td class="num">${usageWait(r.wait_seconds)}</td></tr>`;
  }).join("") + sum : `<tr><td colspan="${priced ? 10 : 9}" class="empty">${empty}</td></tr>`;
}

async function loadUsage() {
  if (usageLoading) return;
  usageLoading = true;
  $("#usageTable")?.classList.add("loading");
  try {
    usageData = await api(usageQuery(usageChoice));
    usageError = "";
  } catch (err) {
    usageError = `Can't read the usage: ${err.message}`;
  }
  usageAt = Date.now() / 1000;
  usageLoading = false;
  $("#usageTable")?.classList.remove("loading");
  renderUsage();
}

function usageShown() { loadUsage(); }

if (typeof document !== "undefined" && document.getElementById("tab-usage")) {
  try {                                             // the span and the grouping are kept, not the show or definition
    const kept = JSON.parse(store.get("comfyfarm.usage") || "{}");
    if ([7, 30, 90].includes(kept.days)) usageChoice.days = kept.days;
    if (USAGE_COLUMN[kept.by]) usageChoice.by = kept.by;
  } catch { /* none kept */ }
  const changed = () => {
    store.set("comfyfarm.usage", JSON.stringify({ days: usageChoice.days, by: usageChoice.by }));
    renderUsage();
    loadUsage();
  };
  const seg = (id, key, cast) => $(id).addEventListener("click", e => {
    const b = e.target.closest("button");
    if (b) { usageChoice[key] = cast(b.dataset.v); changed(); }
  });
  seg("#usageDays", "days", Number);
  seg("#usageBy", "by", String);
  for (const [id, key] of [["#usageShow", "show"], ["#usageWorkflow", "workflow"]]) {
    $(id).addEventListener("change", e => {
      const n = Number(e.target.value);
      usageChoice[key] = n < 0 ? null : JSON.parse(e.target.dataset.values || "[]")[n] ?? null;
      changed();
    });
  }
  $("#usageRows").addEventListener("click", e => {      // a show or a definition, per day
    const tr = e.target.closest("tr.row"), r = tr && usageData?.rows[Number(tr.dataset.n)];
    if (!r) return;
    usageChoice[usageData.by === "show" ? "show" : "workflow"] = r.key;
    usageChoice.by = "day";
    changed();
  });
  setInterval(() => {
    const tab = document.getElementById("tab-usage");
    if (!tab || tab.hidden || document.hidden) return;
    if (Date.now() / 1000 - usageAt >= USAGE_SECONDS - 0.5) loadUsage();
  }, 1000);
}
