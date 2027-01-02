// The end of a machine's log on the Machines tab (decision 0369): its agent's text log, or its
// ComfyUI's output, read by its agent when someone presses Log and kept nowhere. What to show
// for it, from a worker as GET /api/v1/workers gives it and a log as GET
// /api/v1/workers/<name>/log answers; index.html draws it and asks. No page is touched here.

const LOG_TIP = "The last lines of this machine's log, read from the machine now: " +
                "its agent's, or its ComfyUI's output.";

// A machine's Log button is offered: the farm lets logs be read (machine_logs.enabled) and its
// agent checks in, since the agent is who reads the file.
function logOffered(w) {
  return !!(w && w.logs && (w.alive ?? w.online));
}

// The logs its panel switches between: [which, label]. The gateway has no ComfyUI.
function logChoices(w) {
  const gateway = !!Object.keys((w && w.lanes) || {}).length;
  return gateway ? [["agent", "Agent"]] : [["agent", "Agent"], ["runner", "ComfyUI"]];
}

// How a line is drawn: "err", "warn" or "". The agent's lines carry their level after the
// time; ComfyUI's output carries none, so what it prints when something breaks is looked for.
function logLevel(line) {
  const m = /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} ([A-Z]+)/.exec(line);
  if (m) return m[1] === "ERROR" || m[1] === "CRITICAL" ? "err" : m[1] === "WARNING" ? "warn" : "";
  const broke = /Traceback \(most recent call last\)|\b\w*(Error|Exception): |CUDA out of memory|!!! Exception/;
  if (broke.test(line)) return "err";
  return /\bWARNING\b|\b\w*Warning: /.test(line) ? "warn" : "";
}

// What the panel says beside the switch: which lines these are and when they were read.
// `clock`: a time as the page shows it (seconds since 1970 to text).
function logSummary(log, clock) {
  if (!log || log.loading) return "Reading it from the machine…";
  if (log.error) return "";
  const n = (log.lines || []).length;
  const what = !n ? `${log.file || "The file"} is empty`
             : log.more ? `The last ${n} lines of ${log.file}` : `All ${n} line${n > 1 ? "s" : ""} of ${log.file}`;
  return `${what}, read from the machine at ${clock(log.at)}`;
}

function logEsc(s) {
  const as = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
  return String(s ?? "").replace(/[&<>"']/g, c => as[c]);
}

// The panel under a machine's row. `log`: {name, which, loading, error, file, lines, more, at},
// what the page keeps of the one log that is open.
function logPanel(w, log, clock) {
  const which = log.which || "agent";
  const seg = logChoices(w).map(([key, label]) =>
    `<button type="button" class="small${key === which ? " on" : ""}" data-log-which="${key}" ` +
    `aria-pressed="${key === which}">${label}</button>`).join("");
  const label = (logChoices(w).find(([key]) => key === which) || ["", which])[1];
  const rows = (log.lines || []).map(line => {
    const level = logLevel(line);
    return level ? `<span class="${level}">${logEsc(line)}</span>` : logEsc(line);
  }).join("\n");
  const named = logEsc(`${label} log of ${w.name}`);
  const body = log.error ? `<div class="logerr" role="alert">${logEsc(log.error)}</div>`
    : rows ? `<div class="logbox" role="log" tabindex="0" aria-label="${named}">${rows}</div>` : "";
  return `<div class="logpanel">
    <div class="loghead"><b class="mono">${logEsc(w.name)}</b>
      <span class="seg" role="group" aria-label="Which log">${seg}</span>
      <span class="muted logsum" role="status">${logEsc(logSummary(log, clock))}</span>
      <button type="button" class="small" data-log-refresh${log.loading ? " disabled" : ""}>Refresh</button>
      <button type="button" class="small" data-log-close>Close</button></div>
    ${body}
    <div class="muted loghelp">Read from the machine when asked, and kept nowhere else. The newest line is last.</div>
  </div>`;
}
