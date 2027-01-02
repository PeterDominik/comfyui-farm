"""SQLite job store. The manager's database is the source of truth for job state;
ComfyUI's own queue and history are in memory and vanish when it restarts.

Job kinds: "job" (one ComfyUI run), and for texture sets too large for one run, a "set"
(what the artist submitted; one output folder; its status is worked out from its
batches) and its "batch" jobs (parent_id = the set), each an ordinary run."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from ..protocol import ACTIVE, FINISHED, HELD, ON_WORKER, now
from . import ledger as L
from .eta import fold, units

log = logging.getLogger("comfyfarm")

__all__ = ["JobStore", "ACTIVE", "ON_WORKER", "HELD", "FINISHED", "PREEMPTED", "now"]

JSON_FIELDS = ("params", "info", "warnings", "outputs", "prompt", "request")

# Stages worth a line in a job's timeline: the steps before and after the GPU run. While it
# runs, the stage is the node ComfyUI is on, which changes too often to keep.
STAGE_EVENTS = ("preparing", "postprocessing")
# A preempted batch job's stage while it waits to resume (decision 0063): its timeline says
# "preempted", and why.
PREEMPTED = "preempted: resumes on the next free GPU"
_COUNTER = re.compile(r"\s+\d+/\d+$")      # "converting EXR to PNG 12/240" is one step, not 240


def stage_label(stage: str | None) -> str:
    return _COUNTER.sub("", stage or "")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    workflow TEXT NOT NULL,
    user TEXT NOT NULL,
    name TEXT,
    status TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    params TEXT,
    info TEXT,
    prompt TEXT,                -- what its last run handed its backend, as the agent reported it (for ComfyUI
                                -- the API JSON); in rows from before agents built graphs, the graph to run
    request TEXT,               -- what the machine that runs it builds that from (workflows.request)
    worker TEXT,
    prompt_id TEXT,
    progress REAL NOT NULL DEFAULT 0,
    stage TEXT,
    error TEXT,
    warnings TEXT,
    outputs TEXT,
    output_dir TEXT,
    output_key TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    dispatched_at REAL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user);
CREATE INDEX IF NOT EXISTS jobs_output_dir ON jobs(output_dir);
CREATE TABLE IF NOT EXISTS drained (
    worker TEXT PRIMARY KEY,
    by TEXT,
    since REAL,
    until REAL,                               -- takes jobs again by itself then (NNNN)
    why TEXT
);
CREATE TABLE IF NOT EXISTS drain_plans (      -- a drain that starts at a time, one a machine (NNNN)
    worker TEXT PRIMARY KEY,
    by TEXT,
    start REAL NOT NULL,
    until REAL,
    why TEXT,
    made REAL
);
CREATE TABLE IF NOT EXISTS machine_days (     -- a machine's day: the time it was watched and up, its runs (NNNN)
    worker TEXT NOT NULL,
    day INTEGER NOT NULL,                     -- days since 1970, UTC
    watched REAL NOT NULL DEFAULT 0,          -- seconds the manager looked at it, its drains left out
    up REAL NOT NULL DEFAULT 0,               -- of those, the seconds its agent was checking in
    done INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    own INTEGER NOT NULL DEFAULT 0,           -- of the failed, those that were the machine's doing (0365)
    PRIMARY KEY (worker, day)
);
CREATE TABLE IF NOT EXISTS rollouts (         -- a release going to the machines one at a time (0031)
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,                       -- the environment
    release TEXT NOT NULL,
    machines TEXT NOT NULL,                   -- JSON: in order, the canary first
    before TEXT NOT NULL,                     -- JSON: machine -> what it had (fingerprint or null)
    step INTEGER NOT NULL DEFAULT 0,          -- the machine it is at
    state TEXT NOT NULL,                      -- running, paused, failed, done, rolled_back, cancelled
    error TEXT,
    by TEXT,
    started_at REAL,
    step_started REAL,
    updated_at REAL,
    gate TEXT                                 -- JSON: its evals, their jobs, what it drained (0053)
);
CREATE TABLE IF NOT EXISTS syncs (            -- a runner's environment synced on the machines in turn (0033)
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,                      -- running, failed, done, cancelled
    started_at REAL,
    updated_at REAL,
    data TEXT NOT NULL                        -- JSON: the rest (manager/syncs.py)
);
CREATE TABLE IF NOT EXISTS trials (           -- each machine's latest trial (0367)
    machine TEXT PRIMARY KEY,
    state TEXT NOT NULL,                      -- waiting, evaluating, failed, passed
    updated_at REAL,
    data TEXT NOT NULL                        -- JSON: the rest (manager/trials.py)
);
CREATE TABLE IF NOT EXISTS env_wanted (       -- the runner environments each machine should have (0030)
    worker TEXT NOT NULL,
    name TEXT NOT NULL,
    release TEXT,                             -- its fingerprint; NULL: removed
    by TEXT,
    since REAL,
    PRIMARY KEY (worker, name)
);
CREATE TABLE IF NOT EXISTS run_stats (
    workflow TEXT NOT NULL,
    gpu TEXT NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    w REAL, wx REAL, wy REAL, wxx REAL, wxy REAL,
    PRIMARY KEY (workflow, gpu)
);
CREATE TABLE IF NOT EXISTS publishes (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    user TEXT,
    state TEXT NOT NULL,        -- staging, dry_run, dispatched, failed
    show TEXT, shot TEXT, step TEXT, template TEXT, description TEXT, frames TEXT,
    kind TEXT,                  -- what the shot field names: shot, asset or sequence; NULL: ShotGrid is asked
    workfile TEXT,              -- the staged .nk
    command TEXT,
    output TEXT,                -- dispatchGraph's
    tractor_id TEXT, title TEXT, error TEXT, notes TEXT,
    finished_at REAL,
    road TEXT,                  -- "graph": the farm's own publish graph (0311); NULL: the Nuke template
    work TEXT,                  -- what the graph is asked to publish, as JSON (0311)
    published TEXT,             -- what each output became, as the graph said it, as JSON (0311)
    dispatched_at REAL,
    daily TEXT,                 -- the raw daily asked of it and how its dispatch went, as JSON (0314)
    dispatch_template TEXT      -- the published template dispatched after it, as asked, and its dispatch (0317)
);
CREATE INDEX IF NOT EXISTS publishes_job ON publishes(job_id, created_at);
CREATE TABLE IF NOT EXISTS preps (            -- a job's inputs converted on Tractor before a GPU takes it (0304)
    job_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,        -- waiting (for its graph to be dispatched), dispatching, dispatched, done, failed,
                                -- cancelled, skipped (the cache kept enough), overtaken (a GPU took its job first)
    race INTEGER,               -- 1: its job isn't held for it, it races the GPU (0306)
    files TEXT,                 -- JSON: the inputs whose Alembic it makes one USD of, [param] (0307)
    frames INTEGER,             -- to convert, as planned at submit
    inputs TEXT,                -- JSON: {param: frames to convert}
    command TEXT,
    output TEXT,                -- dispatchGraph's
    tractor_id TEXT, title TEXT, error TEXT,
    kept INTEGER,               -- frames the graph said it kept
    lanes TEXT,                 -- JSON: what each of the graph's lanes said, {lane: {ok, kept, why}}
    created_at REAL NOT NULL, dispatched_at REAL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS job_events (      -- a job's timeline: what happened to it, and when
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    at REAL NOT NULL,
    event TEXT NOT NULL,        -- submitted, a status, requeued, retried, cancel_requested, stage
    status TEXT,                -- the job's status after it
    worker TEXT,
    attempt TEXT,               -- the run's attempt id (jobs.prompt_id)
    detail TEXT                 -- JSON: stage, error, reason
);
CREATE INDEX IF NOT EXISTS job_events_job ON job_events(job_id, id);
CREATE TABLE IF NOT EXISTS workflow_stats (
    workflow TEXT PRIMARY KEY,
    runs INTEGER NOT NULL DEFAULT 0,
    avg_seconds REAL,
    node_count INTEGER
);
CREATE TABLE IF NOT EXISTS job_metrics (      -- one small row per finished job, kept when the job is deleted (0040)
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,                       -- job, set (what was submitted) or batch (one run of a set)
    parent_id TEXT,                           -- a batch's set
    workflow TEXT NOT NULL,                   -- the definition
    fingerprint TEXT,                         -- its fingerprint, pinned at submit
    user TEXT NOT NULL,
    show TEXT,
    worker TEXT,                              -- the machine that ran it last
    gpu TEXT,                                 -- that machine's GPU type
    outcome TEXT NOT NULL,                    -- done, failed or cancelled
    attempts INTEGER NOT NULL DEFAULT 0,
    units INTEGER,                            -- its frames or tiles
    created_at REAL NOT NULL,                 -- submitted
    assigned_at REAL,                         -- given to the machine (its last attempt)
    dispatched_at REAL,                       -- handed to the runner, its inputs ready
    started_at REAL,                          -- running on the GPU
    finished_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS job_metrics_finished ON job_metrics(finished_at);
CREATE TABLE IF NOT EXISTS gpu_samples (       -- each machine's GPUs over time, for the dashboard (0049)
    machine TEXT NOT NULL,
    gpu INTEGER NOT NULL,                     -- its index on the machine
    at REAL NOT NULL,
    util REAL,                                -- 0 to 100, from gpu_probe (nvidia-smi); none from ComfyUI
    used REAL,                                -- memory in use, bytes
    total REAL,                               -- memory, bytes
    jobs INTEGER                              -- jobs the machine held then
);
CREATE INDEX IF NOT EXISTS gpu_samples_machine ON gpu_samples(machine, at);
CREATE TABLE IF NOT EXISTS alerts (            -- what the manager alerted about, raised and cleared (0052)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,                        -- what it is about (machine_silent:wrk59467w-5090): one open at a time
    kind TEXT NOT NULL,                       -- its rule
    subject TEXT,                             -- the machine, rollout or sync, if any
    message TEXT NOT NULL,                    -- what is wrong and what to do, as it last read
    raised_at REAL NOT NULL,
    cleared_at REAL                           -- none while it holds
);
CREATE INDEX IF NOT EXISTS alerts_cleared ON alerts(cleared_at);
CREATE TABLE IF NOT EXISTS spend (             -- what jobs at outside providers cost, by show; never swept (0060)
    job_id TEXT PRIMARY KEY,
    show TEXT NOT NULL,                       -- lower case: the cap is the show's (policy.yaml, budgets)
    user TEXT NOT NULL,
    provider TEXT NOT NULL,                   -- providers/<name>.yaml
    account TEXT,                             -- the provider account it was sent on (gateway.yaml), once known
    workflow TEXT NOT NULL,
    fingerprint TEXT,                         -- its definition's, pinned at submit
    endpoint TEXT,
    quantity REAL, unit TEXT, unit_price REAL,
    currency TEXT NOT NULL,                   -- USD, the only one
    estimate REAL NOT NULL,                   -- US dollars, when it was planned (decision 0059)
    amount REAL NOT NULL,                     -- what counts against the cap now: 0 once released
    actual REAL,                              -- what the provider billed, once its bill is read
    state TEXT NOT NULL,                      -- held, then charged, unsure or released (ledger.py)
    request_id TEXT,                          -- the provider's, once it had it
    reached TEXT,                             -- what its gateway said when it ended: yes, maybe, no
    created_at REAL NOT NULL,
    settled_at REAL,                          -- when its job ended
    billed_at REAL
);
CREATE INDEX IF NOT EXISTS spend_show ON spend(show);
CREATE INDEX IF NOT EXISTS spend_request ON spend(request_id);
CREATE TABLE IF NOT EXISTS bill_events (       -- each provider's bill, as its gateway read it; never swept (0061)
    provider TEXT NOT NULL,
    account TEXT,                             -- whose bill it was read from (gateway.yaml's gateway.account)
    request_id TEXT NOT NULL,
    endpoint TEXT,
    at REAL NOT NULL,                         -- when the provider charged it
    quantity REAL, unit TEXT, unit_price REAL,
    cost REAL NOT NULL,                       -- US dollars, after discounts
    job_id TEXT,                              -- the job it is for, once matched; none: not the farm's
    read_at REAL NOT NULL,
    PRIMARY KEY (provider, request_id, at)
);
CREATE INDEX IF NOT EXISTS bill_events_job ON bill_events(job_id);
CREATE TABLE IF NOT EXISTS bill_reads (        -- each time a gateway read a provider's bill (0061)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    account TEXT,
    gateway TEXT,
    since REAL NOT NULL,
    until REAL NOT NULL,
    at REAL NOT NULL,
    stand_in INTEGER NOT NULL DEFAULT 0,      -- the stand-in's bill (tools/mock_fal.py), which takes no money
    error TEXT,                               -- why it couldn't be read; none: it was, every page
    events INTEGER, matched INTEGER, zeroed INTEGER, released INTEGER,
    balance REAL, currency TEXT               -- the account's credit balance then, if the provider says
);
CREATE TABLE IF NOT EXISTS topups (            -- money put on a provider account, as an admin recorded it (0061)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    account TEXT NOT NULL,
    amount REAL NOT NULL,                     -- US dollars
    note TEXT,
    by TEXT,
    at REAL NOT NULL
);
"""

# What a metrics row keeps of a job: who, what, where and how long, and never its params,
# prompts, paths or errors (decisions 0006, 0040).
METRICS_COLUMNS = ("job_id", "kind", "parent_id", "workflow", "fingerprint", "user", "show", "worker", "gpu",
                   "outcome", "attempts", "units", "created_at", "assigned_at", "dispatched_at", "started_at",
                   "finished_at")


class JobStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            # Columns added after the first release (CREATE TABLE IF NOT EXISTS won't add them).
            have = {r[1] for r in self._db.execute("PRAGMA table_info(jobs)")}
            if "output_key" not in have:
                self._db.execute("ALTER TABLE jobs ADD COLUMN output_key TEXT")
            if "kind" not in have:
                self._db.execute("ALTER TABLE jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'job'")
            if "parent_id" not in have:
                self._db.execute("ALTER TABLE jobs ADD COLUMN parent_id TEXT")
            if "request" not in have:
                self._db.execute("ALTER TABLE jobs ADD COLUMN request TEXT")
            if "lease_until" not in have:   # an agent holds the job until then (protocol.py)
                self._db.execute("ALTER TABLE jobs ADD COLUMN lease_until REAL")
            if "gpu" not in have:           # the GPU type of the machine it was given to, for its metrics
                self._db.execute("ALTER TABLE jobs ADD COLUMN gpu TEXT")
            if "waits_for" not in have:     # queued, but no machine takes it yet: "prep", its graph (0304)
                self._db.execute("ALTER TABLE jobs ADD COLUMN waits_for TEXT")
            preps = {r[1] for r in self._db.execute("PRAGMA table_info(preps)")}
            if "race" not in preps:         # 0306
                self._db.execute("ALTER TABLE preps ADD COLUMN race INTEGER")
            if "files" not in preps:        # 0307
                self._db.execute("ALTER TABLE preps ADD COLUMN files TEXT")
            if "kind" not in {r[1] for r in self._db.execute("PRAGMA table_info(publishes)")}:   # 0242
                self._db.execute("ALTER TABLE publishes ADD COLUMN kind TEXT")
            publishes = {r[1] for r in self._db.execute("PRAGMA table_info(publishes)")}
            for column, kind in (("road", "TEXT"), ("work", "TEXT"), ("published", "TEXT"),
                                 ("dispatched_at", "REAL")):                               # 0311
                if column not in publishes:
                    self._db.execute(f"ALTER TABLE publishes ADD COLUMN {column} {kind}")
            if "daily" not in publishes:                                                    # 0314
                self._db.execute("ALTER TABLE publishes ADD COLUMN daily TEXT")
            if "dispatch_template" not in publishes:                                        # 0317
                self._db.execute("ALTER TABLE publishes ADD COLUMN dispatch_template TEXT")
            drained = {r[1] for r in self._db.execute("PRAGMA table_info(drained)")}
            for column, kind in (("until", "REAL"), ("why", "TEXT")):                      # NNNN
                if column not in drained:
                    self._db.execute(f"ALTER TABLE drained ADD COLUMN {column} {kind}")
            if "gate" not in {r[1] for r in self._db.execute("PRAGMA table_info(rollouts)")}:   # evals (0053)
                self._db.execute("ALTER TABLE rollouts ADD COLUMN gate TEXT")
            self._db.execute("CREATE INDEX IF NOT EXISTS jobs_output_key ON jobs(output_key)")
            self._db.execute("CREATE INDEX IF NOT EXISTS jobs_parent ON jobs(parent_id)")
            # Jobs that finished before there were metrics rows get theirs, before anything
            # deletes them.
            marks = ",".join("?" * len(FINISHED))
            for (jid,) in self._db.execute(f"SELECT id FROM jobs WHERE status IN ({marks}) AND id NOT IN "
                                           f"(SELECT job_id FROM job_metrics)", FINISHED).fetchall():
                self._record_metrics(jid)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _row(row: sqlite3.Row | None, with_prompt: bool = False) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        if not with_prompt:   # before parsing: a set's batches are listed often, prompts are big
            d.pop("prompt", None)
            d.pop("request", None)
        for k in JSON_FIELDS:
            if k in d and d[k] is not None:
                d[k] = json.loads(d[k])
        d["warnings"] = d.get("warnings") or []
        d["short_id"] = d["id"][:8]
        return d

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ---------------------------------------------------------------- jobs
    @staticmethod
    def _encoded(job: dict) -> dict:
        job = dict(job)
        for k in JSON_FIELDS:
            if k in job and job[k] is not None:
                job[k] = json.dumps(job[k])
        return job

    def insert(self, job: dict, spend: dict | None = None, check=None) -> dict:
        """Queue a job. `spend`: its row in the ledger, for a job that costs money (decision
        0060), and `check(spent)`, called with what its show has spent or holds already, which
        raises to refuse it: the check, the job and the row are one transaction, so two
        submits can't both take the last of a cap."""
        job = self._encoded(job)
        cols = ",".join(job)
        with self._lock:
            if spend is None:
                self._db.execute(f"INSERT INTO jobs ({cols}) VALUES ({','.join('?' * len(job))})",
                                 tuple(job.values()))
                self._submitted(job)
                return self.get(job["id"])
            self._db.execute("BEGIN IMMEDIATE")
            try:
                if check is not None:
                    check(self._spent(spend["show"]))
                self._db.execute(f"INSERT INTO jobs ({cols}) VALUES ({','.join('?' * len(job))})",
                                 tuple(job.values()))
                self._submitted(job)
                self._db.execute(f"INSERT INTO spend ({','.join(spend)}) VALUES ({','.join('?' * len(spend))})",
                                 tuple(spend.values()))
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
        return self.get(job["id"])

    def insert_many(self, jobs: list[dict]) -> None:
        """Several jobs in one transaction (a set's batches): one disk sync, not hundreds."""
        with self._lock:
            self._db.execute("BEGIN")
            try:
                for job in map(self._encoded, jobs):
                    self._db.execute(f"INSERT INTO jobs ({','.join(job)}) VALUES ({','.join('?' * len(job))})",
                                     tuple(job.values()))
                    self._submitted(job)
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def update(self, job_id: str, **fields: Any) -> dict | None:
        if fields:
            plain = dict(fields)
            for k in JSON_FIELDS:
                if k in fields and fields[k] is not None:
                    fields[k] = json.dumps(fields[k])
            sets = ",".join(f"{k}=?" for k in fields)
            with self._lock:
                before = self._before(job_id)
                self._db.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))
                self._changed(before, plain)
        return self.get(job_id)

    def transition(self, job_id: str, from_statuses: tuple, *, only_prompt: str | None = None,
                   **fields: Any) -> dict | None:
        """Update only if the job is still in one of from_statuses (guards races
        between websocket events, reconciliation and cancels), and with only_prompt, only
        while that is still its ComfyUI prompt (the same run, not a later attempt). None
        if it wasn't."""
        plain = dict(fields)
        for k in JSON_FIELDS:
            if k in fields and fields[k] is not None:
                fields[k] = json.dumps(fields[k])
        sets = ",".join(f"{k}=?" for k in fields)
        marks = ",".join("?" * len(from_statuses))
        where, args = f"id=? AND status IN ({marks})", [job_id, *from_statuses]
        if only_prompt is not None:
            where += " AND prompt_id=?"
            args.append(only_prompt)
        with self._lock:
            before = self._before(job_id)
            cur = self._db.execute(f"UPDATE jobs SET {sets} WHERE {where}", (*fields.values(), *args))
            if cur.rowcount == 0:
                return None
            self._changed(before, plain)
        return self.get(job_id)

    # ---------------------------------------------------------------- timeline
    # Written here, where every change to a job passes, so no caller can forget one. Always
    # called with the lock held, in the same breath as the change itself.
    def _event(self, job_id: str, event: str, status: str | None, worker: str | None = None,
               attempt: str | None = None, **detail: Any) -> None:
        detail = {k: v for k, v in detail.items() if v}
        self._db.execute("INSERT INTO job_events (job_id, at, event, status, worker, attempt, detail) "
                         "VALUES (?,?,?,?,?,?,?)",
                         (job_id, now(), event, status, worker, attempt, json.dumps(detail) if detail else None))

    def _submitted(self, job: dict) -> None:
        kind = job.get("kind")
        self._event(job["id"], "submitted", job.get("status"), kind=kind if kind != "job" else None)

    def _before(self, job_id: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT id, status, stage, worker, prompt_id, cancel_requested FROM jobs WHERE id=?",
                                (job_id,)).fetchone()

    def _changed(self, before: sqlite3.Row | None, fields: dict) -> None:
        """The timeline line for one change, if it is worth one: a new status, a cancel
        asked for, or a new step while preparing or collecting outputs."""
        if before is None:
            return
        status = fields.get("status", before["status"])
        worker = fields.get("worker") or before["worker"]          # a requeue clears it: keep where it was
        attempt = fields.get("prompt_id") or before["prompt_id"]
        if status != before["status"]:
            event, detail = status, {"error": fields.get("error")}
            if status == "queued" and before["status"] in HELD and fields.get("stage") == PREEMPTED:
                event = "preempted"             # a batch job, stopped to resume elsewhere (decision 0063)
                detail["reason"] = (((fields.get("info") or {}).get("preempted") or [{}])[-1]).get("why")
            elif status == "queued" and before["status"] in HELD:
                event = "requeued"
                detail["reason"] = (fields.get("warnings") or [None])[-1]
            elif status == "queued" and before["status"] in FINISHED:
                event = "retried"
            if status in STAGE_EVENTS or fields.get("stage") not in (None, status, "queued", "requeued", PREEMPTED):
                detail["stage"] = stage_label(fields.get("stage"))
            self._event(before["id"], event, status, worker, attempt, **detail)
            if status in FINISHED:
                self._record_metrics(before["id"])
                self._settle(before["id"], before["status"], status)
        elif fields.get("cancel_requested") and not before["cancel_requested"]:
            self._event(before["id"], "cancel_requested", status, worker, attempt)
        elif status in STAGE_EVENTS and fields.get("stage") is not None:
            label = stage_label(fields["stage"])
            if label != stage_label(before["stage"]):
                self._event(before["id"], "stage", status, worker, attempt, stage=label)

    # ---------------------------------------------------------------- metrics
    # Also written here, for the same reason: every way a job finishes passes through
    # _changed. A job finishing again (retried) replaces its row.
    def _record_metrics(self, job_id: str) -> None:
        """The finished job's metrics row (decision 0040). Never a reason for the change to the
        job to fail: a row that can't be written is logged."""
        try:
            row = self._db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["status"] not in FINISHED:
                return
            info = json.loads(row["info"] or "null") or {}
            request = json.loads(row["request"] or "null") or {}
            assigned = self._db.execute("SELECT at FROM job_events WHERE job_id=? AND event='preparing' "
                                        "ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
            rec = {"job_id": row["id"], "kind": row["kind"] or "job", "parent_id": row["parent_id"],
                   "workflow": row["workflow"], "fingerprint": request.get("definition"), "user": row["user"],
                   "show": info.get("show"), "worker": row["worker"], "gpu": row["gpu"], "outcome": row["status"],
                   "attempts": row["attempts"] or 0, "units": units({"info": info}),
                   "created_at": row["created_at"], "assigned_at": assigned["at"] if assigned else None,
                   "dispatched_at": row["dispatched_at"], "started_at": row["started_at"],
                   "finished_at": row["finished_at"] or now()}
            self._db.execute(f"INSERT OR REPLACE INTO job_metrics ({','.join(METRICS_COLUMNS)}) "
                             f"VALUES ({','.join('?' * len(METRICS_COLUMNS))})", tuple(rec[c] for c in METRICS_COLUMNS))
        except Exception as e:  # noqa: BLE001
            log.warning("metrics row for job %s: %s", job_id[:8], e)

    def job_metrics(self, since: float | None = None, until: float | None = None, limit: int = 10000) -> list[dict]:
        """Metrics rows of the jobs that finished between since and until, oldest first."""
        where, args = [], []
        if since is not None:
            where.append("finished_at >= ?")
            args.append(since)
        if until is not None:
            where.append("finished_at < ?")
            args.append(until)
        sql = "SELECT * FROM job_metrics" + (f" WHERE {' AND '.join(where)}" if where else "")
        return [dict(r) for r in self._q(sql + " ORDER BY finished_at, job_id LIMIT ?", (*args, limit))]

    # ---------------------------------------------------------------- the ledger (0060)
    # A job's row is settled here too, as it ends, in the same breath as the change.
    def _settle(self, job_id: str, before: str, status: str) -> None:
        row = self._db.execute("SELECT * FROM spend WHERE job_id=?", (job_id,)).fetchone()
        if row is None or row["state"] != "held":
            return
        state = L.settled(dict(row), before, status)
        self._db.execute("UPDATE spend SET state=?, amount=?, settled_at=? WHERE job_id=?",
                         (state, 0.0 if state == "released" else row["amount"], now(), job_id))

    def _spent(self, show: str) -> float:
        r = self._db.execute("SELECT SUM(amount) FROM spend WHERE show=?", (show.lower(),)).fetchone()
        return round(r[0] or 0.0, 6)

    def spent(self, show: str) -> float:
        """What `show`'s jobs have spent or hold at outside providers, in US dollars."""
        with self._lock:
            return self._spent(show)

    def spend_of(self, job_id: str) -> dict | None:
        r = self._q("SELECT * FROM spend WHERE job_id=?", (job_id,))
        return dict(r[0]) if r else None

    def spend_for(self, job_ids: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        ids = list(job_ids)
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            for r in self._q(f"SELECT * FROM spend WHERE job_id IN ({','.join('?' * len(part))})", tuple(part)):
                out[r["job_id"]] = dict(r)
        return out

    def spend_seen(self, job_id: str, **fields: Any) -> None:
        """What its gateway said of a held row's request: request_id, account, reached."""
        fields = {k: v for k, v in fields.items() if v is not None}
        if fields:
            with self._lock:
                self._db.execute(f"UPDATE spend SET {','.join(f'{k}=?' for k in fields)} WHERE job_id=? AND "
                                 f"state='held'", (*fields.values(), job_id))

    def spend_by_show(self) -> list[dict]:
        """Each show's spending: {show, amount, held, charged, unsure, billed, jobs}, the most first."""
        return [dict(r) for r in self._q(
            "SELECT show, ROUND(SUM(amount), 6) AS amount, "
            "ROUND(SUM(CASE WHEN state='held' THEN amount ELSE 0 END), 6) AS held, "
            "ROUND(SUM(CASE WHEN state='charged' THEN amount ELSE 0 END), 6) AS charged, "
            "ROUND(SUM(CASE WHEN state='unsure' THEN amount ELSE 0 END), 6) AS unsure, "
            "ROUND(SUM(CASE WHEN state='billed' THEN amount ELSE 0 END), 6) AS billed, "
            "SUM(CASE WHEN state='released' THEN 0 ELSE 1 END) AS jobs "
            "FROM spend GROUP BY show ORDER BY amount DESC, show")]

    def spend_rows(self, show: str | None = None, since: float | None = None, until: float | None = None,
                   limit: int = 100000) -> list[dict]:
        """The ledger's rows, newest first: a show's, queued between since and until."""
        where, args = [], []
        for cond, v in (("spend.show=?", show.lower() if show else None), ("spend.created_at>=?", since),
                        ("spend.created_at<?", until)):
            if v is not None:
                where.append(cond)
                args.append(v)
        sql = ("SELECT spend.*, jobs.name AS job_name FROM spend LEFT JOIN jobs ON jobs.id=spend.job_id"
               + (f" WHERE {' AND '.join(where)}" if where else ""))
        return [dict(r) for r in self._q(sql + " ORDER BY spend.created_at DESC LIMIT ?", (*args, limit))]

    # ---------------------------------------------------------------- the bill (0061)
    def oldest_unbilled(self, provider: str) -> float | None:
        """When the oldest row the provider's bill hasn't settled yet was queued."""
        r = self._q("SELECT MIN(created_at) FROM spend WHERE provider=? AND state IN ('held', 'charged', "
                    "'unsure')", (provider,))
        return r[0][0] if r else None

    def bill_reads(self, provider: str | None = None, limit: int = 20) -> list[dict]:
        where, args = ("WHERE provider=? ", (provider,)) if provider else ("", ())
        return [dict(r) for r in self._q(f"SELECT * FROM bill_reads {where}ORDER BY id DESC LIMIT ?", (*args, limit))]

    def record_bill_error(self, provider: str, account: str | None, gateway: str, since: float, until: float,
                          error: str, stand_in: bool) -> dict:
        with self._lock:
            cur = self._db.execute("INSERT INTO bill_reads (provider, account, gateway, since, until, at, stand_in, "
                                   "error) VALUES (?,?,?,?,?,?,?,?)",
                                   (provider, account, gateway, since, until, now(), int(stand_in), error))
            return dict(self._db.execute("SELECT * FROM bill_reads WHERE id=?", (cur.lastrowid,)).fetchone())

    def apply_bill(self, provider: str, account: str | None, gateway: str, since: float, until: float,
                   events: list[dict], balance: dict | None, stand_in: bool, grace: float) -> dict:
        """One provider's bill for [since, until), read whole by its gateway, applied to the
        ledger in one transaction (ledger.py, decision 0061):

        1. its charges are kept (a charge read again is the same row);
        2. a row whose request the bill charges is billed: its amount becomes what was charged;
        3. an unsure row (its request's id never known) takes the first charge the farm can't
           place for the same endpoint between its job's queueing and an hour after its end;
        4. a row the bill should show by now (its job ended `grace` seconds before `until`, and
           was queued inside the bill's time) and doesn't: a charged one is billed $0, an unsure
           one released. Only rows of this account, or of none known.

        The read is recorded, with its counts and the balance."""
        t = now()
        mine = "provider=? AND (account=? OR account IS NULL)"
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for e in events:
                    self._db.execute("INSERT OR IGNORE INTO bill_events (provider, account, request_id, endpoint, at, "
                                     "quantity, unit, unit_price, cost, read_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                     (provider, account, e["request_id"], e.get("endpoint"), e["at"], e.get("quantity"),
                                      e.get("unit"), e.get("unit_price"), e["cost"], t))
                # 2. By the request's id.
                self._db.execute("UPDATE bill_events SET job_id=(SELECT job_id FROM spend WHERE spend.provider="
                                 "bill_events.provider AND spend.request_id=bill_events.request_id) WHERE "
                                 "job_id IS NULL AND provider=?", (provider,))
                # 3. Unsure rows, by endpoint and time.
                taken = 0
                for row in self._db.execute(f"SELECT * FROM spend WHERE {mine} AND state='unsure' AND request_id IS "
                                            f"NULL ORDER BY created_at", (provider, account)).fetchall():
                    e = self._db.execute("SELECT * FROM bill_events WHERE provider=? AND job_id IS NULL AND endpoint=? "
                                         "AND at>=? AND at<=? ORDER BY at LIMIT 1",
                                         (provider, row["endpoint"], row["created_at"] - 60,
                                          (row["settled_at"] or t) + 3600)).fetchone()
                    if e is None:
                        continue
                    self._db.execute("UPDATE bill_events SET job_id=? WHERE provider=? AND request_id=?",
                                     (row["job_id"], provider, e["request_id"]))
                    self._db.execute("UPDATE spend SET request_id=? WHERE job_id=?", (e["request_id"], row["job_id"]))
                    taken += 1
                # Each ended row a charge is placed for: billed, at what was charged.
                matched = 0
                for row in self._db.execute(
                        "SELECT spend.job_id, ROUND(SUM(bill_events.cost), 9) AS cost, spend.state, spend.actual "
                        "FROM spend JOIN bill_events ON bill_events.job_id=spend.job_id WHERE spend.provider=? AND "
                        "spend.state IN ('charged', 'unsure', 'billed') GROUP BY spend.job_id",
                        (provider,)).fetchall():
                    if row["state"] == "billed" and row["actual"] == row["cost"]:
                        continue
                    self._db.execute("UPDATE spend SET state='billed', actual=?, amount=?, billed_at=? WHERE job_id=?",
                                     (row["cost"], round(row["cost"], 6), t, row["job_id"]))
                    matched += 1
                # 4. What the bill should show by now and doesn't.
                due = (f"{mine} AND created_at>=? AND settled_at IS NOT NULL AND settled_at<=? AND job_id NOT IN "
                       f"(SELECT job_id FROM bill_events WHERE job_id IS NOT NULL)")
                args = (provider, account, since + 60, until - grace)
                zeroed = self._db.execute(f"UPDATE spend SET state='billed', actual=0, amount=0, billed_at=? WHERE "
                                          f"{due} AND state='charged'", (t, *args)).rowcount
                released = self._db.execute(f"UPDATE spend SET state='released', amount=0, billed_at=? WHERE {due} "
                                            f"AND state='unsure'", (t, *args)).rowcount
                cur = self._db.execute(
                    "INSERT INTO bill_reads (provider, account, gateway, since, until, at, stand_in, events, matched, "
                    "zeroed, released, balance, currency) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (provider, account, gateway, since, until, t, int(stand_in), len(events), matched, zeroed,
                     released, (balance or {}).get("amount"), (balance or {}).get("currency")))
                rec = dict(self._db.execute("SELECT * FROM bill_reads WHERE id=?", (cur.lastrowid,)).fetchone())
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
        return {**rec, "placed_unsure": taken}

    def bill_totals(self, provider: str, account: str | None, since: float | None = None,
                    until: float | None = None) -> dict:
        """What the provider's bill charged the account, the farm's jobs and the rest (charges no
        job of the farm's is for), between since and until."""
        where, args = ["provider=?", "(account=? OR ? IS NULL)"], [provider, account, account]
        if since is not None:
            where.append("at>=?")
            args.append(since)
        if until is not None:
            where.append("at<?")
            args.append(until)
        r = self._q("SELECT ROUND(SUM(cost), 6), ROUND(SUM(CASE WHEN job_id IS NULL THEN 0 ELSE cost END), 6), "
                    "ROUND(SUM(CASE WHEN job_id IS NULL THEN cost ELSE 0 END), 6), "
                    "SUM(CASE WHEN job_id IS NULL THEN 1 ELSE 0 END) FROM bill_events WHERE " + " AND ".join(where),
                    tuple(args))[0]
        return {"billed": r[0] or 0.0, "farm": r[1] or 0.0, "other": r[2] or 0.0, "other_charges": r[3] or 0}

    def add_topup(self, provider: str, account: str, amount: float, note: str | None, by: str | None) -> dict:
        with self._lock:
            cur = self._db.execute("INSERT INTO topups (provider, account, amount, note, by, at) VALUES (?,?,?,?,?,?)",
                                   (provider, account, amount, note, by, now()))
            return dict(self._db.execute("SELECT * FROM topups WHERE id=?", (cur.lastrowid,)).fetchone())

    def topups(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM topups ORDER BY at DESC LIMIT ?", (limit,))]

    def accounts(self) -> list[dict]:
        """Each provider account the ledger knows, from its rows, bills and top-ups: {provider,
        account, topped_up, spent}, spent being what its rows count now."""
        rows = self._q(
            "SELECT provider, account, SUM(topped) AS topped_up, SUM(spent) AS spent FROM ("
            " SELECT provider, account, 0 AS topped, amount AS spent FROM spend WHERE account IS NOT NULL"
            " UNION ALL SELECT provider, account, amount, 0 FROM topups"
            " UNION ALL SELECT provider, account, 0, 0 FROM bill_reads WHERE account IS NOT NULL"
            ") GROUP BY provider, account ORDER BY provider, account")
        return [{"provider": r["provider"], "account": r["account"], "topped_up": round(r["topped_up"] or 0, 6),
                 "spent": round(r["spent"] or 0, 6)} for r in rows]

    # ---------------------------------------------------------------- GPU history (0049)
    def add_gpu_samples(self, rows: list[tuple]) -> None:
        """(machine, gpu, at, util, used, total, jobs) each."""
        if rows:
            with self._lock:
                self._db.executemany("INSERT INTO gpu_samples (machine, gpu, at, util, used, total, jobs) "
                                     "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def gpu_samples(self, machine: str, since: float, step: float) -> list[dict]:
        """A machine's samples since `since`, one per GPU every `step` seconds: use averaged,
        memory and jobs at their highest, oldest first."""
        return [dict(r) for r in self._q(
            "SELECT gpu, MIN(at) AS at, AVG(util) AS util, MAX(used) AS used, MAX(total) AS total, "
            "MAX(jobs) AS jobs FROM gpu_samples WHERE machine=? AND at>=? "
            "GROUP BY gpu, CAST(at / ? AS INTEGER) ORDER BY at, gpu", (machine, since, step))]

    def prune_gpu_samples(self, before: float) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM gpu_samples WHERE at < ?", (before,)).rowcount

    def machines_sampled(self) -> dict[str, float]:
        """Each machine in the GPU history, with its latest sample: when it last checked in, for
        the machines that haven't since the manager started (alerts, decision 0052)."""
        rows = self._q("SELECT machine, MAX(at) AS at FROM gpu_samples GROUP BY machine")
        return {r["machine"]: r["at"] for r in rows}

    # ---------------------------------------------------------------- alerts (0052)
    def open_alerts(self) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM alerts WHERE cleared_at IS NULL ORDER BY raised_at, id")]

    def cleared_alerts(self, limit: int = 50) -> list[dict]:
        """The latest cleared, newest first."""
        return [dict(r) for r in self._q("SELECT * FROM alerts WHERE cleared_at IS NOT NULL "
                                         "ORDER BY cleared_at DESC, id DESC LIMIT ?", (limit,))]

    def raise_alert(self, key: str, kind: str, subject: str | None, message: str, t: float) -> dict:
        with self._lock:
            cur = self._db.execute("INSERT INTO alerts (key, kind, subject, message, raised_at) VALUES (?, ?, ?, ?, ?)",
                                   (key, kind, subject, message, t))
        return {"id": cur.lastrowid, "key": key, "kind": kind, "subject": subject, "message": message,
                "raised_at": t, "cleared_at": None}

    def alert_message(self, alert_id: int, message: str) -> None:
        with self._lock:
            self._db.execute("UPDATE alerts SET message=? WHERE id=?", (message, alert_id))

    def clear_alert(self, alert_id: int, t: float) -> None:
        with self._lock:
            self._db.execute("UPDATE alerts SET cleared_at=? WHERE id=? AND cleared_at IS NULL", (t, alert_id))

    def prune_alerts(self, before: float) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM alerts WHERE cleared_at < ?", (before,)).rowcount

    def last_outcomes(self, n: int) -> dict[str, list[dict]]:
        """Each machine's last `n` runs that finished done or failed (cancelled ones say nothing
        of the machine), newest first, from job_metrics: failures in a row (alerts)."""
        out: dict[str, list[dict]] = {}
        for r in self._q("SELECT worker, job_id, workflow, outcome, finished_at FROM ("
                         "SELECT *, ROW_NUMBER() OVER (PARTITION BY worker ORDER BY finished_at DESC, job_id DESC) "
                         "AS n FROM job_metrics "
                         "WHERE kind != 'set' AND worker IS NOT NULL AND outcome IN ('done', 'failed')) "
                         "WHERE n <= ? ORDER BY worker, finished_at DESC, job_id DESC", (n,)):
            out.setdefault(r["worker"], []).append(dict(r))
        return out

    def metrics_totals(self) -> list[dict]:
        """job_metrics summed per definition, outcome and GPU type, runs only (a set's batches,
        not the set): how many, and for those done that ran, their seconds and frames; for
        those given to a machine, their wait (GET /metrics, decision 0048)."""
        ran = "outcome='done' AND started_at IS NOT NULL"
        return [dict(r) for r in self._q(
            f"SELECT workflow, outcome, COALESCE(gpu, '') AS gpu, COUNT(*) AS n, "
            f"SUM(CASE WHEN {ran} THEN finished_at - started_at END) AS run, "
            f"SUM(CASE WHEN {ran} THEN 1 ELSE 0 END) AS runs, "
            f"SUM(CASE WHEN {ran} THEN COALESCE(units, 0) END) AS frames, "
            f"SUM(CASE WHEN assigned_at IS NOT NULL THEN assigned_at - created_at END) AS wait, "
            f"SUM(CASE WHEN assigned_at IS NOT NULL THEN 1 ELSE 0 END) AS waits "
            f"FROM job_metrics WHERE kind != 'set' GROUP BY workflow, outcome, COALESCE(gpu, '') "
            f"ORDER BY workflow, outcome, gpu", ())]

    # The Usage tab's groups (decision 0050): a day in the manager's local time, or a column.
    USAGE_KEYS = {"day": "date(finished_at, 'unixepoch', 'localtime')", "show": "COALESCE(show, '')",
                  "workflow": "workflow", "machine": "COALESCE(worker, '')", "all": "''"}

    def usage(self, since: float, by: str, show: str | None = None, workflow: str | None = None) -> list[dict]:
        """Runs (jobs and a set's batches, not the set) that finished since `since`, summed per
        `by` (USAGE_KEYS): how many and how they ended, their seconds on a GPU (any outcome:
        a failed run held the GPU too) and those of runs that didn't finish done, the frames
        of those done, and their average wait to be given to a machine."""
        on_gpu = "started_at IS NOT NULL AND finished_at > started_at"
        where, args = ["kind != 'set'", "finished_at >= ?"], [since]
        if show is not None:
            where.append("COALESCE(show, '') = ?")
            args.append(show)
        if workflow is not None:
            where.append("workflow = ?")
            args.append(workflow)
        return [dict(r) for r in self._q(
            f"SELECT {self.USAGE_KEYS[by]} AS key, COUNT(*) AS jobs, "
            f"SUM(outcome = 'done') AS done, SUM(outcome = 'failed') AS failed, "
            f"SUM(outcome = 'cancelled') AS cancelled, "
            f"SUM(CASE WHEN {on_gpu} THEN finished_at - started_at ELSE 0 END) AS gpu_seconds, "
            f"SUM(CASE WHEN {on_gpu} AND outcome != 'done' THEN finished_at - started_at ELSE 0 END) "
            f"AS lost_seconds, "
            f"SUM(CASE WHEN outcome = 'done' THEN COALESCE(units, 0) ELSE 0 END) AS frames, "
            f"AVG(CASE WHEN assigned_at >= created_at THEN assigned_at - created_at END) AS wait_seconds "
            f"FROM job_metrics WHERE {' AND '.join(where)} GROUP BY key ORDER BY key", tuple(args))]

    def usage_values(self, since: float) -> dict:
        """The shows, definitions and machines of runs that finished since `since`: what the
        Usage tab's filters offer."""
        def distinct(col):
            return [r["v"] for r in self._q(f"SELECT DISTINCT {col} AS v FROM job_metrics "
                                             f"WHERE kind != 'set' AND finished_at >= ? ORDER BY v", (since,))]
        return {"shows": distinct("COALESCE(show, '')"), "workflows": distinct("workflow")}

    def events(self, job_id: str) -> list[dict]:
        """A job's timeline, oldest first."""
        out = []
        for r in self._q("SELECT at, event, status, worker, attempt, detail FROM job_events "
                         "WHERE job_id=? ORDER BY id", (job_id,)):
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else {}
            out.append(d)
        return out

    def get(self, job_id: str, with_prompt: bool = False) -> dict | None:
        rows = self._q("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not rows and len(job_id) >= 6:
            rows = self._q("SELECT * FROM jobs WHERE id LIKE ? LIMIT 2", (job_id + "%",))
            if len(rows) != 1:
                return None
        return self._row(rows[0] if rows else None, with_prompt)

    def by_prompt_id(self, prompt_id: str) -> dict | None:
        rows = self._q("SELECT * FROM jobs WHERE prompt_id=?", (prompt_id,))
        return self._row(rows[0] if rows else None)

    def list(self, user: str | None = None, statuses: tuple | None = None, limit: int = 200,
             parent: str | None = None, top_level: bool = True, work_only: bool = False) -> list[dict]:
        """Newest first. By default what artists submitted: jobs and sets, not a set's
        batches. `parent`: that set's batches, in order. `top_level=False` includes
        batches; `work_only` leaves out sets (the farm's own loops: only real runs)."""
        sql, args = "SELECT * FROM jobs WHERE 1=1", []
        if user:
            sql += " AND user=?"
            args.append(user)
        if statuses:
            sql += f" AND status IN ({','.join('?' * len(statuses))})"
            args += list(statuses)
        if parent:
            sql += " AND parent_id=?"
            args.append(parent)
        elif top_level:
            sql += " AND parent_id IS NULL"
        if work_only:
            sql += " AND kind != 'set'"
        sql += " ORDER BY created_at ASC, rowid ASC LIMIT ?" if parent else " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(limit)
        return [self._row(r) for r in self._q(sql, tuple(args))]

    def on_worker(self, worker: str, statuses: tuple = ON_WORKER) -> list[dict]:
        marks = ",".join("?" * len(statuses))
        return [self._row(r, with_prompt=True) for r in self._q(
            f"SELECT * FROM jobs WHERE worker=? AND status IN ({marks})", (worker, *statuses))]

    def count_on_worker(self, worker: str) -> int:
        marks = ",".join("?" * len(ON_WORKER))
        return self._q(f"SELECT COUNT(*) FROM jobs WHERE worker=? AND status IN ({marks})",
                       (worker, *ON_WORKER))[0][0]

    def queued(self, with_prompt: bool = False) -> list[dict]:
        """Queued runs in dispatch order: artists' jobs before batch jobs (decision 0063),
        then priority, then the user with the fewest runs already on the farm (so one person
        can't hog the GPU), then the set (or job) with the fewest (so a big set lets other
        jobs in between its batches, the same artist's too), then age."""
        rows = self._q("SELECT *, json_extract(info, '$.class') = 'batch' AS is_batch FROM jobs "
                       "WHERE status='queued' AND kind != 'set' AND waits_for IS NULL "
                       "ORDER BY created_at ASC, rowid ASC")
        busy = self._q("SELECT user, COALESCE(parent_id, id) AS grp FROM jobs "
                       "WHERE status IN ('preparing','dispatched','running') AND kind != 'set'")
        users, groups = Counter(r["user"] for r in busy), Counter(r["grp"] for r in busy)
        rows = sorted(rows, key=lambda r: (bool(r["is_batch"]), -r["priority"], users[r["user"]],
                                           groups[r["parent_id"] or r["id"]]))
        out = [self._row(r, with_prompt=with_prompt) for r in rows]
        for d in out:
            d.pop("is_batch", None)     # the order's, not the job's
        return out

    def batch_states(self, set_id: str) -> list[dict]:
        """What a set's status is worked out from: each batch's state, without its prompt
        or full info."""
        rows = self._q("""
            SELECT id, status, progress, error, cancel_requested, dispatched_at, started_at, finished_at,
                   json_extract(info, '$.batch.tiles') AS tiles, json_extract(info, '$.batch.label') AS label,
                   json_extract(info, '$.textures.items') AS items, json_extract(outputs, '$.files') AS files
            FROM jobs WHERE parent_id=? ORDER BY created_at ASC, rowid ASC""", (set_id,))
        return [dict(r) for r in rows]

    def held_by(self, worker: str, with_prompt: bool = False) -> list[dict]:
        """The jobs leased to this agent (preparing, in its ComfyUI, or collecting outputs)."""
        return self.on_worker(worker, HELD) if with_prompt else [
            self._row(r) for r in self._q(f"SELECT * FROM jobs WHERE worker=? AND status IN ({','.join('?' * len(HELD))})",
                                          (worker, *HELD))]

    def lease_expired(self, t: float) -> list[dict]:
        """Held jobs whose agent hasn't renewed the lease by t."""
        marks = ",".join("?" * len(HELD))
        return [self._row(r) for r in self._q(
            f"SELECT * FROM jobs WHERE status IN ({marks}) AND (lease_until IS NULL OR lease_until < ?)", (*HELD, t))]

    def extend_leases(self, until: float) -> int:
        """Every held job's lease runs until at least `until` (the manager starting: its
        agents get a full lease to check in again)."""
        marks = ",".join("?" * len(HELD))
        with self._lock:
            return self._db.execute(f"UPDATE jobs SET lease_until=? WHERE status IN ({marks}) AND "
                                    f"(lease_until IS NULL OR lease_until < ?)", (until, *HELD, until)).rowcount

    def queued_batches(self) -> Counter:
        """Converted batches waiting for the GPU, per set."""
        return Counter(r[0] for r in self._q(
            "SELECT parent_id FROM jobs WHERE status='queued' AND parent_id IS NOT NULL"))

    def output_reserved(self, key: str) -> bool:
        """This output (folder + file pattern) is promised to a job that hasn't finished,
        so it may not have written anything yet."""
        marks = ",".join("?" * len(ACTIVE))
        return bool(self._q(f"SELECT 1 FROM jobs WHERE output_key=? COLLATE NOCASE AND status IN ({marks}) LIMIT 1",
                            (key, *ACTIVE)))

    def delete_finished_before(self, ts: float) -> int:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM jobs WHERE status IN ('done','failed','cancelled') AND finished_at < ?", (ts,))
            self._db.execute("DELETE FROM job_events WHERE job_id NOT IN (SELECT id FROM jobs)")
            return cur.rowcount

    # ---------------------------------------------------------------- drained machines
    def drained(self) -> dict[str, dict]:
        """Machines taking no new jobs (drained from the dashboard): name -> {by, since}, and the
        `until` and `why` of one drained for a time (decision NNNN)."""
        return {r["worker"]: {"by": r["by"], "since": r["since"],
                              **{k: r[k] for k in ("until", "why") if r[k] is not None}}
                for r in self._q("SELECT * FROM drained")}

    def set_drained(self, worker: str, by: str | None, on: bool, until: float | None = None,
                    why: str | None = None) -> None:
        with self._lock:
            if on:
                self._db.execute("INSERT OR REPLACE INTO drained (worker, by, since, until, why) VALUES (?,?,?,?,?)",
                                 (worker, by, now(), until, why))
            else:
                self._db.execute("DELETE FROM drained WHERE worker=?", (worker,))

    def drain_plans(self) -> dict[str, dict]:
        """The drains planned and not started yet (decision NNNN): name -> {by, start, until, why, made}."""
        return {r["worker"]: {k: r[k] for k in ("by", "start", "until", "why", "made")}
                for r in self._q("SELECT * FROM drain_plans")}

    def plan_drain(self, worker: str, plan: dict | None) -> None:
        """A machine's planned drain, in place of the one it had; None: it has none."""
        with self._lock:
            self._db.execute("DELETE FROM drain_plans WHERE worker=?", (worker,))
            if plan is not None:
                self._db.execute("INSERT INTO drain_plans (worker, by, start, until, why, made) VALUES (?,?,?,?,?,?)",
                                 (worker, plan.get("by"), plan["start"], plan.get("until"), plan.get("why"),
                                  plan.get("made")))

    # ---------------------------------------------------------------- machines' days (decision NNNN)
    def add_machine_time(self, rows: list[tuple]) -> None:
        """(machine, day, seconds watched, seconds up) each, added to that machine's day."""
        if rows:
            with self._lock:
                self._db.executemany(
                    "INSERT INTO machine_days (worker, day, watched, up) VALUES (?,?,?,?) "
                    "ON CONFLICT(worker, day) DO UPDATE SET watched = watched + excluded.watched, "
                    "up = up + excluded.up", rows)

    def add_machine_run(self, worker: str, day: int, failed: bool, own: bool) -> None:
        """One run that ended on the machine that day: done, failed, or failed by the machine's doing."""
        with self._lock:
            self._db.execute(
                "INSERT INTO machine_days (worker, day, done, failed, own) VALUES (?,?,?,?,?) "
                "ON CONFLICT(worker, day) DO UPDATE SET done = done + excluded.done, "
                "failed = failed + excluded.failed, own = own + excluded.own",
                (worker, day, 0 if failed else 1, 1 if failed else 0, 1 if failed and own else 0))

    def machine_days(self, since_day: int) -> dict[str, dict]:
        """Each machine's days from `since_day` on, added up: name -> {watched, up, done, failed, own}."""
        return {r["worker"]: {k: r[k] for k in ("watched", "up", "done", "failed", "own")} for r in self._q(
            "SELECT worker, SUM(watched) AS watched, SUM(up) AS up, SUM(done) AS done, SUM(failed) AS failed, "
            "SUM(own) AS own FROM machine_days WHERE day>=? GROUP BY worker", (since_day,))}

    def prune_machine_days(self, before_day: int) -> int:
        with self._lock:
            return self._db.execute("DELETE FROM machine_days WHERE day < ?", (before_day,)).rowcount

    # ---------------------------------------------------------------- environments wanted
    def env_wanted(self, worker: str | None = None) -> dict[str, dict[str, str | None]]:
        """worker -> {environment: release fingerprint, or None to remove it} (decision 0030)."""
        rows = self._q("SELECT * FROM env_wanted" + (" WHERE worker=?" if worker else ""), (worker,) if worker else ())
        out: dict[str, dict] = {}
        for r in rows:
            out.setdefault(r["worker"], {})[r["name"]] = r["release"]
        return out

    def set_env_wanted(self, worker: str, name: str, release: str | None, by: str | None) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO env_wanted (worker, name, release, by, since) VALUES (?,?,?,?,?)",
                             (worker, name, release, by, now()))

    def forget_env_wanted(self, worker: str, name: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM env_wanted WHERE worker=? AND name=?", (worker, name))

    # ---------------------------------------------------------------- rollouts
    @staticmethod
    def _rollout_row(row) -> dict:
        d = dict(row)
        d["machines"], d["before"] = json.loads(d["machines"]), json.loads(d["before"])
        gate = json.loads(d.pop("gate", None) or "{}")
        d.update({"evals": gate.get("evals") or [], "eval_jobs": gate.get("eval_jobs") or {},
                  "eval_started": gate.get("eval_started"), "drained_before": gate.get("drained_before") or {}})
        return d

    def rollouts(self, name: str | None = None, limit: int = 50) -> list[dict]:
        """Newest first."""
        rows = self._q("SELECT * FROM rollouts" + (" WHERE name=?" if name else "") +
                       " ORDER BY started_at DESC LIMIT ?", ((name, limit) if name else (limit,)))
        return [self._rollout_row(r) for r in rows]

    def save_rollout(self, r: dict) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO rollouts (id, name, release, machines, before, step, state, error, by, "
                "started_at, step_started, updated_at, gate) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r["id"], r["name"], r["release"], json.dumps(r["machines"]), json.dumps(r["before"]), r["step"],
                 r["state"], r.get("error"), r.get("by"), r.get("started_at"), r.get("step_started"), now(),
                 json.dumps({k: r.get(k) for k in ("evals", "eval_jobs", "eval_started", "drained_before")})))

    # ---------------------------------------------------------------- syncs
    def syncs(self, limit: int = 50) -> list[dict]:
        """Newest first."""
        rows = self._q("SELECT * FROM syncs ORDER BY started_at DESC LIMIT ?", (limit,))
        return [{**json.loads(r["data"]), "id": r["id"], "state": r["state"], "started_at": r["started_at"],
                 "updated_at": r["updated_at"]} for r in rows]

    def save_sync(self, r: dict) -> None:
        rest = {k: v for k, v in r.items() if k not in ("id", "state", "started_at", "updated_at")}
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO syncs (id, state, started_at, updated_at, data) VALUES (?,?,?,?,?)",
                             (r["id"], r["state"], r.get("started_at"), now(), json.dumps(rest)))

    # ---------------------------------------------------------------- trials
    def trials(self) -> dict[str, dict]:
        """Each machine's latest trial (decision 0367): machine -> the trial."""
        return {r["machine"]: {**json.loads(r["data"]), "machine": r["machine"], "state": r["state"]}
                for r in self._q("SELECT * FROM trials")}

    def save_trial(self, r: dict) -> None:
        rest = {k: v for k, v in r.items() if k not in ("machine", "state")}
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO trials (machine, state, updated_at, data) VALUES (?,?,?,?)",
                             (r["machine"], r["state"], now(), json.dumps(rest)))

    def ever_done(self, worker: str) -> bool:
        """Whether a job ever finished done on this machine (job_metrics outlives the jobs): one that
        has is not new to the farm."""
        return bool(self._q("SELECT 1 FROM job_metrics WHERE worker=? AND outcome='done' LIMIT 1", (worker,)))

    # ---------------------------------------------------------------- publishes
    # kept as JSON, None when not said (0311 to 0317)
    _PUBLISH_JSON = ("work", "published", "daily", "dispatch_template")
    # Columns a manager of an earlier version added to its database and nothing reads now: `presentation`, the
    # farm's own presentation of a publish (decision 0315), removed for Dispatch template (decision 0320). A
    # database that has one keeps it, and its rows are given without it.
    _PUBLISH_GONE = ("presentation",)

    @classmethod
    def _publish_row(cls, row) -> dict:
        d = {k: v for k, v in dict(row).items() if k not in cls._PUBLISH_GONE}
        d["notes"] = json.loads(d["notes"]) if d.get("notes") else []
        for key in cls._PUBLISH_JSON:
            d[key] = json.loads(d[key]) if d.get(key) else None
        return d

    @classmethod
    def _publish_fields(cls, fields: dict) -> dict:
        fields = dict(fields)
        if "notes" in fields:
            fields["notes"] = json.dumps(fields["notes"] or [])
        for key in cls._PUBLISH_JSON:
            if key in fields:
                fields[key] = json.dumps(fields[key]) if fields[key] is not None else None
        return fields

    def insert_publish(self, rec: dict) -> dict:
        rec = self._publish_fields(dict(rec, notes=rec.get("notes") or []))
        with self._lock:
            self._db.execute(f"INSERT INTO publishes ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})",
                             tuple(rec.values()))
        return self.publish(rec["id"])

    def update_publish(self, pid: str, only_from: tuple[str, ...] | None = None, **fields) -> dict | None:
        """The publish with these fields changed. `only_from`: only while it is in one of these states, else None
        and nothing changes (the graph's word against a publish that timed out meanwhile, decision 0311)."""
        fields = self._publish_fields(fields)
        where, args = "id=?", [*fields.values(), pid]
        if only_from:
            where += f" AND state IN ({','.join('?' * len(only_from))})"
            args += list(only_from)
        with self._lock:
            done = self._db.execute(f"UPDATE publishes SET {', '.join(f'{k}=?' for k in fields)} WHERE {where}",
                                    tuple(args))
            if only_from and not done.rowcount:
                return None
        return self.publish(pid)

    def publishes_open(self) -> list[dict]:
        """The publishes of the farm's own publish graph that aren't over (0311): queued, being dispatched, sent
        and not answered yet, or being published. The oldest first."""
        return [self._publish_row(r) for r in
                self._q("SELECT * FROM publishes WHERE road='graph' AND state IN ('queued','dispatching',"
                        "'dispatched','publishing') ORDER BY created_at")]

    def publishes_with_daily(self, since: float) -> list[dict]:
        """The publishes made since then that a raw daily was asked of (0314), for the manager's start to close the
        ones its stop left in the middle of their dispatch."""
        return [self._publish_row(r) for r in
                self._q("SELECT * FROM publishes WHERE daily IS NOT NULL AND created_at >= ?", (since,))]

    def publishes_with_dispatch_template(self, since: float) -> list[dict]:
        """The publishes made since then that a template's dispatch was asked of (0317), for the same."""
        return [self._publish_row(r) for r in
                self._q("SELECT * FROM publishes WHERE dispatch_template IS NOT NULL AND created_at >= ?", (since,))]

    def publish(self, pid: str) -> dict | None:
        rows = self._q("SELECT * FROM publishes WHERE id=?", (pid,))
        return self._publish_row(rows[0]) if rows else None

    def publishes(self, job_id: str) -> list[dict]:
        """A job's publishes, the latest first."""
        return [self._publish_row(r) for r in
                self._q("SELECT * FROM publishes WHERE job_id=? ORDER BY created_at DESC", (job_id,))]

    def latest_publishes(self, job_ids: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for i in range(0, len(job_ids), 500):
            chunk = job_ids[i:i + 500]
            rows = self._q(f"SELECT * FROM publishes WHERE job_id IN ({','.join('?' * len(chunk))}) "
                           f"ORDER BY created_at", tuple(chunk))
            for r in rows:
                out[r["job_id"]] = self._publish_row(r)      # the latest wins
        return out

    def publish_requests(self) -> list[dict]:
        """Done jobs asked at submit to be published that haven't been yet."""
        rows = self._q("SELECT * FROM jobs WHERE status='done' AND json_extract(info, '$.publish_request') IS NOT NULL "
                       "AND NOT EXISTS (SELECT 1 FROM publishes p WHERE p.job_id = jobs.id) ORDER BY finished_at")
        return [self._row(r) for r in rows]

    # ---------------------------------------------------------------- preps (decision 0304)
    def insert_prep(self, rec: dict) -> dict:
        rec = dict(rec, inputs=json.dumps(rec.get("inputs") or {}), files=json.dumps(rec.get("files") or []))
        with self._lock:
            self._db.execute(f"INSERT OR REPLACE INTO preps ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})",
                             tuple(rec.values()))
        return self.prep(rec["job_id"])

    def update_prep(self, job_id: str, only_from: tuple | None = None, **fields) -> dict | None:
        """`only_from`: only while its state is one of these (the graph may answer before its dispatch is noted)."""
        if "inputs" in fields:
            fields["inputs"] = json.dumps(fields["inputs"] or {})
        if "files" in fields:
            fields["files"] = json.dumps(fields["files"] or [])
        where, args = "job_id=?", [job_id]
        if only_from:
            where += f" AND state IN ({','.join('?' * len(only_from))})"
            args += list(only_from)
        with self._lock:
            self._db.execute(f"UPDATE preps SET {', '.join(f'{k}=?' for k in fields)} WHERE {where}",
                             (*fields.values(), *args))
        return self.prep(job_id)

    @staticmethod
    def _prep_row(r) -> dict:
        d = dict(r)
        d["inputs"] = json.loads(d.get("inputs") or "{}")
        d["lanes"] = json.loads(d.get("lanes") or "{}")
        d["files"] = json.loads(d.get("files") or "[]")
        return d

    def prep_lane(self, job_id: str, lane: int, said: dict) -> dict | None:
        """What one of the graph's lanes said, added to the others' (two lanes may say it at once)."""
        with self._lock:
            row = self._db.execute("SELECT lanes FROM preps WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                return None
            lanes = json.loads(row["lanes"] or "{}")
            lanes[str(lane)] = said
            self._db.execute("UPDATE preps SET lanes=? WHERE job_id=?", (json.dumps(lanes), job_id))
        return self.prep(job_id)

    def prep(self, job_id: str) -> dict | None:
        rows = self._q("SELECT * FROM preps WHERE job_id=?", (job_id,))
        return self._prep_row(rows[0]) if rows else None

    def preps_for(self, job_ids: list[str]) -> dict[str, dict]:
        """Each job's prep, for job lists."""
        out = {}
        for i in range(0, len(job_ids), 500):
            part = job_ids[i:i + 500]
            for r in self._q(f"SELECT * FROM preps WHERE job_id IN ({','.join('?' * len(part))})", tuple(part)):
                out[r["job_id"]] = self._prep_row(r)
        return out

    def preps_open(self) -> list[dict]:
        """Preps not over yet: waiting, dispatching or dispatched."""
        return [self._prep_row(r) for r in self._q("SELECT * FROM preps WHERE state IN "
                                                   "('waiting', 'dispatching', 'dispatched')")]

    def held_for_prep(self) -> list[dict]:
        """Queued jobs that wait for their prep graph, oldest first, each with its prep (None: none recorded)."""
        rows = self._q("SELECT * FROM jobs WHERE status='queued' AND waits_for='prep' ORDER BY created_at")
        jobs = [self._row(r) for r in rows]
        preps = self.preps_for([j["id"] for j in jobs])
        return [dict(j, prep=preps.get(j["id"])) for j in jobs]

    def hold(self, job_id: str, stage: str) -> dict | None:
        """A queued job's step while it waits for its prep graph: its stage, and a line in its timeline."""
        with self._lock:
            n = self._db.execute("UPDATE jobs SET stage=? WHERE id=? AND status='queued' AND waits_for IS NOT NULL",
                                 (stage, job_id)).rowcount
            if n:
                self._event(job_id, "stage", "queued", stage=stage_label(stage))
        return self.get(job_id)

    def prep_note(self, job_id: str, text: str, error: bool = False) -> None:
        """A line in a queued job's timeline about the prep graph that races its GPU (decision 0306): its stage
        doesn't change, as the job isn't held. Nothing once a machine has taken it, so a run's time stays whole."""
        with self._lock:
            row = self._db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is not None and row["status"] == "queued":
                self._event(job_id, "prep", "queued", **({"error": text} if error else {"stage": text}))

    def release(self, job_id: str, warning: str | None = None) -> dict | None:
        """A job held for its prep graph joins the queue, with why when its graph didn't do its part. None if it
        wasn't held (any more): cancelled, or released already."""
        with self._lock:
            row = self._db.execute("SELECT warnings FROM jobs WHERE id=? AND status='queued' AND waits_for IS NOT NULL",
                                   (job_id,)).fetchone()
            if row is None:
                return None
            warnings = json.loads(row["warnings"] or "[]") + ([warning] if warning else [])
            self._db.execute("UPDATE jobs SET waits_for=NULL, stage='queued', warnings=? WHERE id=?",
                             (json.dumps(warnings), job_id))
            self._event(job_id, "stage", "queued", stage="queued", reason=warning)
        return self.get(job_id)

    # ---------------------------------------------------------------- stats
    def run_stats(self) -> dict[tuple[str, str], dict]:
        """Run times per (workflow, GPU type), as manager.eta fits them."""
        return {(r["workflow"], r["gpu"]): dict(r) for r in self._q("SELECT * FROM run_stats")}

    def record_gpu_run(self, workflow: str, gpu: str, size: float, seconds: float) -> None:
        with self._lock:
            rows = self._q("SELECT * FROM run_stats WHERE workflow=? AND gpu=?", (workflow, gpu))
            r = fold(dict(rows[0]) if rows else None, size, seconds)
            self._db.execute(
                "INSERT OR REPLACE INTO run_stats (workflow, gpu, runs, w, wx, wy, wxx, wxy) VALUES (?,?,?,?,?,?,?,?)",
                (workflow, gpu, r["runs"], r["w"], r["wx"], r["wy"], r["wxx"], r["wxy"]))

    def stats(self, workflow: str) -> dict:
        rows = self._q("SELECT * FROM workflow_stats WHERE workflow=?", (workflow,))
        return dict(rows[0]) if rows else {"workflow": workflow, "runs": 0, "avg_seconds": None, "node_count": None}

    def record_run(self, workflow: str, seconds: float, node_count: int | None) -> None:
        s = self.stats(workflow)
        runs = s["runs"] + 1
        # Moving average weighted toward recent runs.
        avg = seconds if not s["avg_seconds"] else s["avg_seconds"] * 0.7 + seconds * 0.3
        with self._lock:
            self._db.execute(
                "INSERT INTO workflow_stats (workflow, runs, avg_seconds, node_count) VALUES (?,?,?,?) "
                "ON CONFLICT(workflow) DO UPDATE SET runs=excluded.runs, avg_seconds=excluded.avg_seconds, "
                "node_count=COALESCE(excluded.node_count, node_count)",
                (workflow, runs, avg, node_count))
