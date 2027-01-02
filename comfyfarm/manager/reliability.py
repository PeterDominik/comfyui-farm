"""Each machine's last 30 days (decision 0370): how much of the time its agent was checking in,
and how many of the jobs that ended on it it didn't fail itself. Shown on the Machines tab, and
nothing acts on either.

Uptime. Every few seconds the desk says which machines are checking in. The seconds since its
last look go to each machine's day as watched, and as up where its agent was checking in. Left
out: a machine while it is drained (it is out on purpose, and may be switched off for the work
it was drained for), and any time the manager itself wasn't looking (it was stopped, or its
loop stood still for over a minute), which it can't know anything about. A machine that was up
in the last 30 days is watched whether or not it has checked in since the manager started, so
one that died before a restart of the manager goes on counting as down.

Job success. A run that ends done or failed on a machine is counted on its day, and a failed
one as the machine's own when its agent said the failure was the machine's doing (decision
0365: its GPU out of memory, a CUDA error, a stalled run, a failed health check), whether or
not the job then ran elsewhere. A run that was cancelled, stopped for another job or lost with
its machine is not counted: the first two are nobody's failure, and the third is what uptime
shows.

The seconds are kept in memory and written once a minute; a manager that is killed loses at
most that minute, from both sides of the share."""

from __future__ import annotations

import logging

from ..protocol import now

log = logging.getLogger("comfyfarm.reliability")

DAYS = 30               # the days the figures are about: today and the 29 before it (UTC days)
KEEP_DAYS = 366         # a machine's days are kept this long: a row a day is small
FLUSH_SECONDS = 60.0    # the seconds counted are written this often
GAP_SECONDS = 60.0      # a longer pause between two looks isn't counted: the manager wasn't looking
DAY = 86400.0


def day_of(t: float) -> int:
    return int(t // DAY)


class Reliability:
    def __init__(self, store):
        self.store = store
        self._last: float | None = None                         # when the desk last looked
        self._pending: dict[tuple[str, int], list[float]] = {}  # (machine, day) -> [watched, up], not written yet
        self._flushed: float | None = None
        self._totals: dict[str, dict] | None = None             # each machine's 30 days, as last read
        self._day: int | None = None                            # the day the totals were read on
        self._tidied: int | None = None                         # the day old days were last dropped
        # Machines that were up in the last 30 days: watched even before they check in again.
        self._known = {m for m, r in store.machine_days(day_of(now()) - DAYS + 1).items() if r["up"]}

    # ---------------------------------------------------------------- what the desk tells it
    def tick(self, t: float, alive: dict[str, bool], drained=()) -> None:
        """The desk's look at `t`: `alive` is every machine it knows and whether its agent is
        checking in; those in `drained` aren't counted."""
        last, self._last = self._last, t
        if self._flushed is None:
            self._flushed = t
        if last is not None and 0 < t - last <= GAP_SECONDS:
            dt, day = t - last, day_of(t)
            self._known.update(m for m, up in alive.items() if up)
            for m in self._known | set(alive):
                if m in drained:
                    continue
                row = self._pending.setdefault((m, day), [0.0, 0.0])
                row[0] += dt
                row[1] += dt if alive.get(m) else 0.0
        if t - self._flushed >= FLUSH_SECONDS or t < self._flushed:
            self.flush(t)

    def ended(self, machine: str, failed: bool, own: bool = False, t: float | None = None) -> None:
        """A run ended on the machine: done, or failed, by its own doing or not."""
        self.store.add_machine_run(machine, day_of(now() if t is None else t), failed, own)
        self._totals = None

    def flush(self, t: float | None = None) -> None:
        """Write the seconds counted since the last time, and drop days nobody will read."""
        t = now() if t is None else t
        rows, self._pending, self._flushed = self._pending, {}, t
        self.store.add_machine_time([(m, day, w, up) for (m, day), (w, up) in rows.items()])
        if self._tidied != day_of(t):                   # once a day, and as the manager starts
            self._tidied = day_of(t)
            self.store.prune_machine_days(day_of(t) - KEEP_DAYS)
            # One that hasn't been up for 30 days is no longer waited for: it left the farm.
            self._known &= {m for m, r in self.store.machine_days(day_of(t) - DAYS + 1).items() if r["up"]}
        self._totals = None

    # ---------------------------------------------------------------- what the dashboard is told
    def view(self, machine: str, t: float | None = None) -> dict | None:
        """The machine's last 30 days, or None while nothing is recorded of it: `uptime` and
        `success` are shares (None with nothing to divide by), `down` the seconds its agent
        wasn't checking in, `jobs` the runs that ended done or failed, `own` those it failed itself."""
        day = day_of(now() if t is None else t)
        totals = self._totals           # read once: the desk's loop may drop it while a thread asks
        if totals is None or self._day != day:
            totals = self.store.machine_days(day - DAYS + 1)
            self._totals, self._day = totals, day
        r = totals.get(machine)
        if r is None:
            return None
        watched, up, jobs = r["watched"] or 0.0, r["up"] or 0.0, (r["done"] or 0) + (r["failed"] or 0)
        own = r["own"] or 0
        return {"days": DAYS, "watched": round(watched), "down": round(max(0.0, watched - up)),
                "uptime": min(1.0, up / watched) if watched > 0 else None,
                "jobs": jobs, "own": own, "success": (jobs - own) / jobs if jobs else None}


__all__ = ["Reliability", "DAYS", "KEEP_DAYS", "FLUSH_SECONDS", "GAP_SECONDS", "day_of"]
