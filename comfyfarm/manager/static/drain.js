// A machine's drain on the Machines tab, now or for a time (decision 0370): what its row says while
// a drain is planned and while it is drained, its button, and the form Drain opens where the farm
// has planned drains switched on. From a worker as GET /api/v1/workers gives it (`drained`,
// `drain_planned`, `drain_plans`); index.html draws it and sends what drainRequest makes. No page
// is touched here. Times are seconds since 1970, shown in the browser's own time zone.

const DRAIN_WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DRAIN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DRAIN_TIP = "Finish what it holds, then take no new jobs (e.g. before working on that machine)";

function drainPad(n) { return String(n).padStart(2, "0"); }

// Whole days from `now` to the time, by the calendar: 0 today, 1 tomorrow.
function drainDaysOff(seconds, now) {
  const midnight = s => {
    const d = new Date(s * 1000);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  };
  return Math.round((midnight(seconds) - midnight(now)) / 86400000);
}

// The time of day: "08:00".
function drainHour(seconds) {
  const d = new Date(seconds * 1000);
  return `${drainPad(d.getHours())}:${drainPad(d.getMinutes())}`;
}

// A time as people say it beside now: "08:00" today, "08:00 tomorrow", "Mon 4 Jan 08:00" further off.
function drainClock(seconds, now) {
  const off = drainDaysOff(seconds, now), d = new Date(seconds * 1000);
  if (off === 0) return drainHour(seconds);
  if (off === 1) return `${drainHour(seconds)} tomorrow`;
  return `${DRAIN_WEEKDAYS[d.getDay()]} ${d.getDate()} ${DRAIN_MONTHS[d.getMonth()]} ${drainHour(seconds)}`;
}

// Under a machine's state while a drain is planned: "drains 08:00 to 12:00 tomorrow". "" with none.
function drainPlanText(w, now) {
  const p = w && w.drain_planned;
  if (!p) return "";
  if (!p.until) return `drains from ${drainClock(p.start, now)}`;
  const sameDay = drainDaysOff(p.until, p.start) === 0;
  return `drains ${sameDay ? drainHour(p.start) : drainClock(p.start, now)} to ${drainClock(p.until, now)}`;
}

// Pointing at it: who planned it, why, and what the machine does until then.
function drainPlanTip(w, now) {
  const p = w && w.drain_planned;
  if (!p) return "";
  return `Planned by ${p.by || "?"}${p.why ? `: ${p.why}` : ""}. Until ${drainClock(p.start, now)} it takes only ` +
         `jobs the farm expects to be done by then. ` +
         (p.until ? `At ${drainClock(p.until, now)} it takes jobs again by itself.`
                  : `Then it stays drained until someone resumes it.`);
}

// A drained machine's state cell: [text, class].
function drainState(w, now) {
  const until = w.drained && w.drained.until ? drainClock(w.drained.until, now) : "";
  const left = `${w.held} job${w.held > 1 ? "s" : ""} left`;
  if (w.held) return [`draining (${left})${until ? `, until ${until}` : ""}`, "warn"];
  return [until ? `drained until ${until}: no new jobs` : "drained: no new jobs", "warn"];
}

// The line under a drained machine. `since`: how long ago, as the page says it ("5 min ago").
function drainLine(w, now, since) {
  const d = w.drained;
  return `Drained by ${d.by || "?"} ${since}${d.why ? ` (${d.why})` : ""}: it finishes what it holds and takes no ` +
         `new jobs ` + (d.until ? `until ${drainClock(d.until, now)}, when it takes jobs again by itself.`
                                : `until resumed.`);
}

// The row's button: Resume while drained, Cancel drain while one is planned, else Drain, which opens the form
// where the farm plans drains and drains at once where it doesn't.
function drainButton(w, esc) {
  const name = esc(w.name), button = '<button class="small" type="button"';
  if (w.drained) return `${button} data-resume="${name}" title="Take jobs again">Resume</button>`;
  if (w.drain_planned) {
    const tip = "Forget the planned drain: it goes on taking jobs";
    return `${button} data-resume="${name}" title="${tip}">Cancel drain</button>`;
  }
  return `${button} ${w.drain_plans ? "data-drain-form" : "data-drain"}="${name}" title="${DRAIN_TIP}">Drain</button>`;
}

// A time for a datetime-local field, in the browser's time zone: "2027-01-02T08:00".
function drainInput(seconds) {
  const d = new Date(seconds * 1000);
  return `${d.getFullYear()}-${drainPad(d.getMonth() + 1)}-${drainPad(d.getDate())}T${drainHour(seconds)}`;
}

// A datetime-local field's value as seconds, or null when it holds no time.
function drainSeconds(value) {
  const ms = value ? new Date(value).getTime() : NaN;
  return Number.isFinite(ms) ? Math.round(ms / 1000) : null;
}

// The form as it opens: now and until someone resumes it, which is what Drain always did. The times
// offered are the next full hour and four hours on.
function drainDefaults(now) {
  const next = (Math.floor(now / 3600) + 1) * 3600;
  return { when: "now", start: drainInput(next), again: false, until: drainInput(next + 4 * 3600), why: "" };
}

// What the form's fields would do, said under them.
function drainHelp(f, now) {
  const start = f.when === "from" ? drainSeconds(f.start) : null, until = f.again ? drainSeconds(f.until) : null;
  const ends = until ? `At ${drainClock(until, now)} it takes jobs again by itself.`
                     : "With no time to take jobs again, it stays drained until someone resumes it.";
  if (f.when === "from") {
    return `Until ${start ? drainClock(start, now) : "then"} it takes only jobs the farm expects to be done by then, ` +
           `so nothing is cut short. ${ends}`;
  }
  return `It finishes what it holds and takes no new jobs. ${ends}`;
}

// What to send for the form's fields: {body} for POST /api/v1/workers/<name>/drain, or {error} to show.
function drainRequest(f, now) {
  const body = { drain: true };
  if (f.when === "from") {
    const start = drainSeconds(f.start);
    if (start == null) return { error: "Pick the date and time the drain starts, or Now." };
    if (start <= now) return { error: "That time has passed: pick one still to come, or Now." };
    body.start = start;
  }
  if (f.again) {
    const until = drainSeconds(f.until);
    if (until == null) return { error: "Pick the date and time it takes jobs again, or untick it." };
    if (until <= (body.start || now)) return { error: "It can take jobs again only after the drain has started." };
    body.until = until;
  }
  const why = (f.why || "").trim();
  if (why) body.why = why;
  return { body };
}

// The form Drain opens, for the fields as they are, in the page's own form classes. index.html puts it in its
// dialog, reads the fields back and says under them what they would do (drainHelp).
function drainForm(f, now, esc) {
  const from = f.when === "from", on = yes => (yes ? "checked" : ""), off = yes => (yes ? "disabled" : "");
  const time = 'input type="datetime-local"', why = 'placeholder="e.g. new RAM going in"';
  return `<form id="drainForm" autocomplete="off">
      <label class="check flat wide"><input type="radio" name="drainWhen" value="now" ${on(!from)}> Now</label>
      <label class="check flat"><input type="radio" name="drainWhen" value="from" ${on(from)}> From</label>
      <${time} id="drainStart" value="${esc(f.start)}" aria-label="Drained from" ${off(!from)}>
      <span></span>
      <label class="check flat"><input type="checkbox" id="drainAgain" ${on(f.again)}> Take jobs again at</label>
      <${time} id="drainUntil" value="${esc(f.until)}" aria-label="Takes jobs again at" ${off(!f.again)}>
      <span></span>
      <label class="wide">Why, for the others
        <input type="text" id="drainWhy" maxlength="200" value="${esc(f.why)}" ${why}></label>
      <div class="help" id="drainHelp" role="status" style="grid-column:1/-1">${esc(drainHelp(f, now))}</div>
      <div class="actions">
        <button class="primary" type="submit" id="drainGo">${from ? "Plan the drain" : "Drain now"}</button>
        <button type="button" data-close>Cancel</button>
        <span class="msg err" id="drainMsg" role="alert"></span></div></form>`;
}
