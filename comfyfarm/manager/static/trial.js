// A machine's trial on the Machines tab (decision 0367): a machine that is new, whose health
// check failed and passes again, or that was at fault runs its evals before it takes artists'
// jobs again. What to show for it, from a worker as GET /api/v1/workers gives it (its `trial`);
// index.html draws it. No page is touched here.

// On trial, or failed it: it takes no new job but its evals.
function trialOut(w) {
  return !!(w && w.trial && ["waiting", "evaluating", "failed"].includes(w.trial.state));
}

// Its state cell while it is out: [text, class].
function trialState(w) {
  const s = w.trial.state;
  if (s === "failed") return ["failed its trial: no jobs", "err"];
  return [s === "evaluating" ? "on trial: its evals run" : "on trial: waiting to start", "warn"];
}

// The line under a machine that is out: why it stands trial, how that goes, and what to do.
function trialLine(w) {
  const r = w.trial, why = r.why || "no reason kept";
  if (r.state === "failed") {
    return `Failed its trial (${why}): ${r.error || "no reason given"}. It takes no jobs. Once that is fixed, ` +
           `Try again runs its evals anew.`;
  }
  if (r.state === "evaluating") {
    const evals = (r.definitions || []).join(", ") || "none named";
    return `On trial (${why}). Its evals run: ${evals}. It takes artists' jobs once they all pass.`;
  }
  return `On trial (${why}). Its evals start once its runner is up and its health check passes.`;
}
