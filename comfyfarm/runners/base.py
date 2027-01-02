"""The seam between the agent and a runner.

A runner is resident: it lives as long as the agent and follows its backend (is it up, what
can it run, what is each run doing). The agent calls the runner to start, cancel and look
up runs; the runner calls the agent back (`Host`) when a run moves on. Both share the run
record the agent keeps (agent.Held): the runner sets its `pid` and `rt`, the agent the rest.

Protocols, for the reader and the tests: nothing here is imported at run time by a backend.
"""

from __future__ import annotations

from typing import Any, Protocol


class RunRejected(Exception):
    """The backend refused the job. The message is for the artist."""


class RunState(Protocol):
    """A run's live progress, kept by the runner on Held.rt."""
    last_push: float

    def progress(self) -> float: ...        # 0..1

    def nodes(self) -> int | None: ...      # steps the run went through, for the manager's ETAs


class Host(Protocol):
    """What a runner may ask of the agent that holds it."""
    name: str
    registered: bool                        # the manager knows this agent
    view: Any                               # how this machine sees studio paths (fileio.wire.View)
    tags: list                              # what definitions can ask of it (requires.tags): its labels and OS

    def runs(self) -> list: ...             # the runs the agent holds
    def holds(self, run) -> bool: ...       # still this agent's (not dropped or replaced meanwhile)
    def by_pid(self, pid: str): ...
    def spawn(self, coro) -> None: ...      # a background task that ends with the agent

    async def send_status(self) -> None: ...
    async def send_nodes(self) -> None: ...
    async def send_environment(self) -> None: ...

    async def run_started(self, run) -> None: ...
    async def run_progress(self, run, stage: str | None = None, force: bool = False) -> None: ...
    async def run_succeeded(self, run, result: Any = None) -> None: ...
    async def run_failed(self, run, message: str, traceback: str | None = None) -> None: ...
    async def run_interrupted(self, run) -> None: ...
    async def run_lost(self, run, reason: str) -> None: ...
    async def run_preempted(self, run) -> None: ...     # stopped as asked, to resume elsewhere (Preemptible)


class Runner(Protocol):
    """What the agent asks of a runner. A runner judges only its own runs (Held.runner): the
    agent's other runs never reached its backend, so it can't find them there, or lose them."""
    label: str                              # the backend's name in messages ("ComfyUI")
    ready: bool                             # up and checked: runs can be started
    max_runs: int | None                    # its runs on the card at once (None: max_inflight; decision 0026)

    def attach(self, host: Host) -> None: ...
    def start(self) -> list: ...            # its background tasks
    async def close(self) -> None: ...
    def status(self) -> dict: ...           # for the manager: online, connected, stats, ...
    def processes(self) -> dict: ...        # what it can run: {name: {digest, problems, expected_nodes}}
    def knows(self, process: str) -> bool: ...  # the definition is this runner's: its jobs go to it
    # Free the GPU memory it keeps while idle (a resident runner's models and caches), before
    # another runner uses the card (decision 0023): {ok, before, after, error}, bytes it held.
    async def release(self) -> dict: ...

    async def submit(self, run) -> None: ...            # sets run.pid and run.rt; RunRejected if refused
    def submitted(self, run) -> dict | None: ...        # what it handed its backend, for a person to look at
    async def cancel(self, run) -> bool: ...            # True: gone without having run
    async def abandon(self, pid: str) -> None: ...      # stop it, no report wanted
    def give_up(self, pid: str) -> None: ...            # cancel it if it is ever seen again
    async def locate(self, run) -> tuple[str, Any]: ...  # running | pending | finished | absent, its result
    def follow(self, run) -> None: ...                  # a run found again: track its progress
    async def settle(self, run, result) -> None: ...    # a run that ended unseen: report how
    async def result(self, run) -> Any: ...             # a finished run's result
    def warnings(self, run, result) -> list: ...        # what the run said about its job, for its warnings
    def preview(self, run, result) -> list: ...         # the preview video the run made itself, if any
    def about(self, run) -> dict: ...                   # what ran it, for its provenance (decision 0038)
    # What the run wrote of a kind on the generic route (decision 0036), in order; `spec` is the
    # job's writes.<kind>: the folder it was told and what its files start with.
    def files(self, run, result, kind: str, spec: dict) -> list: ...
    async def fetch(self, entry, dest) -> None: ...     # one of them (or the preview video) to dest
    async def forget(self, pid: str | None) -> None: ...  # drop the backend's record of the run


class Preemptible(Protocol):
    """A runner whose runs can be stopped for another job and resumed (decision 0063): a batch
    job saves what it resumes from in its resume folder and stops. Optional: only batch jobs
    are preempted, and only process definitions may be batch, so the process runner alone has
    it. `preempt` asks; True: gone without having started. False: the run ends as preempted,
    reported with Host.run_preempted."""

    async def preempt(self, run) -> bool: ...


class Syncable(Protocol):
    """A machine's resident runner that brings its own environment to the farm's file when
    the manager says (decision 0033). Optional: the agent tells the manager that a runner
    without it can't be synced. `order` is {id, runner, file, force}: `file` names the
    version of the environment file its checkout must have. `say` is called with how it
    goes after each change ({id, state, step, steps, differs, manual, note, error}); the
    return is how it ended (state done or failed)."""

    async def sync(self, order: dict, say) -> dict: ...


class Restartable(Protocol):
    """A machine's resident runner that restarts its backend when the manager says (the Machines
    tab's Restart ComfyUI, decision 0338). Optional: the agent tells the manager that a runner
    without it can't be restarted. The agent calls it only when the farm has no run in it;
    the runner refuses what else it knows of (a prompt run by hand, a sync, a backend it didn't
    start): {ok, error}."""

    async def restart(self) -> dict: ...


class Logged(Protocol):
    """A runner whose backend writes its output to a file on its machine: ComfyUI's, when its
    agent starts it. The Machines tab can read the end of it (decision NNNN). Optional: the
    agent tells the manager that a runner without it has no such file. `{path}`, or `{error}`:
    why this machine has none, in words for the person who asked."""

    def backend_log(self) -> dict: ...
