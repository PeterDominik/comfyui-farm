// A machine's health check on the Machines tab (decision 0363): its agent checks the machine
// itself (scratch folder, storage, GPU) and says how it went; while a check fails the manager
// gives the machine no new job. What to show for it, from a worker as GET /api/v1/workers gives
// it (its `health`); index.html draws it. No page is touched here.

// Its last check failed: it finishes what it holds and takes nothing new.
function healthFailed(w) {
  return !!(w && w.health && w.health.ok === false);
}

// A span of seconds as people say it: 45 s, 5 min, 2 h.
function healthSpan(s) {
  if (s < 90) return `${Math.max(1, Math.round(s))} s`;
  return s < 5400 ? `${Math.round(s / 60)} min` : `${Math.round(s / 3600)} h`;
}

// Its state cell while its check fails: [text, class].
function healthState(w) {
  const n = (w && w.held) || 0;
  return [n ? `health check failed (${n} job${n > 1 ? "s" : ""} left)` : "health check failed: no new jobs", "err"];
}

// The line under a machine whose check fails: what is wrong, for how long, and when it checks
// again. `t`: now, in seconds.
function healthLine(w, t) {
  const h = w.health || {};
  const problems = (h.problems || []).join("; ") || "its agent gave no reason";
  const since = h.since && t - h.since >= 60 ? ` for ${healthSpan(t - h.since)}` : "";
  const next = h.next == null ? "" : h.next - t < 1 ? " It is checking again now."
             : ` It checks again in ${healthSpan(h.next - t)}.`;
  return `Health check failing${since}: ${problems}. It finishes what it holds and takes no new jobs until a ` +
         `check passes.${next}`;
}

// What its state cell says when pointed at, for a machine whose check passes ("" for one that runs none).
function healthTip(w, t) {
  const h = w && w.health;
  if (!h || h.ok === false || !h.at) return "";
  const when = t - h.at < 60 ? "just now" : `${healthSpan(t - h.at)} ago`;
  return `Health check passed ${when} (scratch folder, storage, GPU)`;
}
