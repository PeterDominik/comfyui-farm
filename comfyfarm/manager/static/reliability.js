// A machine's last 30 days on the Machines tab (decision NNNN): Uptime, the share of the time its
// agent was checking in, and Job success, the share of the jobs that ended on it that it did not
// fail itself. What to show for each, from a worker as GET /api/v1/workers gives it (its
// `reliability`); index.html draws it. No page is touched here, and nothing acts on either figure.

// Under this share a figure is drawn in the warning colour, for the eye only.
const RELIABILITY_LOW = 0.98;

const UPTIME_TIP = "Of the last 30 days, the share of the time the machine's agent was checking in, and the " +
  "hours it was not. The time it was drained is left out, and so is any time the manager itself was stopped.";
const SUCCESS_TIP = "Of the jobs that ended done or failed on the machine in the last 30 days, the share it did " +
  "not fail itself: its GPU out of memory, a CUDA error, a stalled run, a failed health check. A job's own " +
  "error does not count against the machine.";

// A share as a percentage that never rounds up: 0.9996 reads 99.9%, and only a whole reads 100%.
function sharePercent(share) {
  if (share >= 1) return "100%";
  return (Math.floor(Math.max(0, share) * 1000) / 10).toFixed(1) + "%";
}

// The time it wasn't checking in: "never down", "12 min down", "2.9 h down".
function downText(seconds) {
  if (!(seconds > 0)) return "never down";
  if (seconds < 360) return `${Math.max(1, Math.round(seconds / 60))} min down`;
  return `${(seconds / 3600).toFixed(1)} h down`;
}

// How long it was watched, for the tooltip: "2 hours", "29.8 days".
function watchedText(seconds) {
  if (seconds < 2 * 86400) return `${Math.max(1, Math.round(seconds / 3600))} hour${seconds < 5400 ? "" : "s"}`;
  return `${(seconds / 86400).toFixed(1)} days`;
}

// Uptime's cell: [figure, the line under it, class, tooltip]. "—" while nothing is recorded.
function uptimeCell(w) {
  const r = w && w.reliability;
  if (!r || r.uptime == null) return ["—", "", "muted", "Nothing is recorded of this machine yet."];
  return [sharePercent(r.uptime), downText(r.down), r.uptime < RELIABILITY_LOW ? "warn" : "",
          `Watched for ${watchedText(r.watched)} of the last ${r.days} days, its drains left out.`];
}

// Job success's cell, the same way.
function successCell(w) {
  const r = w && w.reliability;
  if (!r || r.success == null) {
    return ["—", r ? "no jobs yet" : "", "muted", "No job has ended done or failed on this machine in 30 days."];
  }
  const jobs = `${r.jobs} job${r.jobs === 1 ? "" : "s"}`;
  return [sharePercent(r.success), `of ${jobs}`, r.success < RELIABILITY_LOW ? "warn" : "",
          r.own ? `${r.own} of ${jobs} failed for a reason that was the machine's.`
                : `None of ${jobs} failed for a reason that was the machine's.`];
}

// Both cells of a machine's row.
function reliabilityCells(w, esc) {
  return [uptimeCell(w), successCell(w)].map(([figure, note, cls, tip]) =>
    `<td class="days" title="${esc(tip)}"><b class="${cls}">${esc(figure)}</b>` +
    (note ? `<span class="sub">${esc(note)}</span>` : "") + `</td>`).join("");
}
