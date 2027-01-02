# ComfyFarm: notes for Claude and for reviewers

Claude writes and maintains this repo; Rodeo's pipeline team reviews every pull request.
Claude keeps no memory between sessions, so what a session needs to know lives here, in
`docs/plan.md` and in `docs/decisions/`. Keep all three true when a change makes them wrong.

## What this is

A farm for AI jobs in a VFX studio. Artists submit from a DCC (Nuke today), one manager
queues the job and gives it to an agent on a GPU machine, and the result lands on show
storage and can be published through the studio pipeline. Today every job is a ComfyUI
workflow. `docs/plan.md` is the plan to make the manager blind to the backend, add other
runners, and manage runner environments remotely.

## Commands

```bash
pip install -i https://pypi.org/simple -r requirements-dev.txt   # name the index: studio machines default to an internal mirror
python -m unittest discover -s tests -t . -v                     # everything, 2-3 minutes
python -m unittest tests.test_sets tests.test_layout -v          # one or two modules
python tools/mock_comfyui.py --port 8188 --output mock_output    # a ComfyUI stand-in, no GPU
python tools/mock_fal.py --gateway gateway.yaml                  # fal.ai's stand-in, where the gateway sends jobs
python -m comfyfarm fal draft <endpoint>                         # a fal.ai definition to review, read as the gateway does
python -m comfyfarm standalone                                   # manager and agents in one process
```

- Tests are `unittest` classes. Do not add pytest-only features.
- With only pydantic and pyyaml installed most tests still run; `test_agent` needs httpx
  and websockets, and the end-to-end suites need all of `requirements.txt`.
- CI (`.github/workflows/tests.yml`) runs the full suite on every pull request.

## Layout and layering

| Package | Role |
|---|---|
| `comfyfarm/manager/` | `app.py` REST and dashboard, `farm.py` plan and submit, `desk.py` agents, leases, placement and drains, now or planned for a time (decision 0370), `rollouts.py` environment rollouts, `trials.py` a machine's trial, its evals passing on it before it takes artists' jobs (decision 0367), `reliability.py` each machine's last 30 days, the time its agent was checking in and the runs it didn't fail itself (decision 0370), `syncs.py` ComfyUI syncs one machine at a time, `preps.py` the prep graph that converts jobs' inputs on Tractor, holding them or racing their GPU, `prices.py`, `ledger.py` and `bills.py` what paid jobs cost, the caps and the providers' bills, `db.py` SQLite |
| `comfyfarm/agent/` | one per GPU machine, and the gateway's (`gateway.yaml`): takes jobs, prepares inputs, collects outputs, reports to the manager; `envman.py` keeps its runner environments as the manager says; `health.py` checks the machine itself, which takes no new job while a check fails (decision 0363) |
| `comfyfarm/runners/` | what runs a job on the GPU, behind `base.py`: `comfyui.py` (its client, websocket, health, environment, a run's time limit and stall, decision 0364, and which failures are the machine's, decision 0365), `comfyui_workflow.py` (a workflow's graph: its wiring checked, the graph built), `process.py` (the process runner and a process definition's half), `process_run.py` (each run's supervisor) and `api/` (the gateway's API runner, `runner.py`, an adapter per outside provider, `fal.py`, and `fal_draft.py`, a fal.ai definition drafted from fal.ai's schema) |
| `comfyfarm/definitions.py` | a definition's head: reading `process.yaml` / `manifest.yaml`, params, validation, the fingerprint |
| `comfyfarm/catalog.py`, `providers/` | the menus, Provider > Task > Workflow: one file per provider, the tasks in `workflows/tasks.yaml`; each definition's place is checked against them |
| `comfyfarm/protocol.py` | the only messages manager and agent exchange |
| `comfyfarm/fileio/` | path mapping, EXR and movie conversion, the conversion cache (`cache.py`, `ai_preprocess/`), versioned outputs, the job's record in a PNG (`stamp.py`, decision 0331) |
| `comfyfarm/artifacts/` | each kind of output, one handler file named by its `writes:` key: where it goes (manager), prepare and collect (agent); `base.Generic` is the route a new kind takes |
| `comfyfarm/adapters/` | the farm's own converters between what a job leaves and the files a studio reads, run in the `geo` runner environment: `__init__.py` is the farm's half (is the environment built here, run a script in it), each other file a script of that environment (`geometry_out.py`: arrays to USD, PLY, OBJ and a camera's Nuke script; `geometry_in.py`: USD, OBJ, PLY and GLB to arrays, for a process) |
| `comfyfarm/comfyenv/` | the farm's ComfyUI environment: spec, compare, sync |
| `comfyfarm/envs/`, `environments/` | runner environments: uv projects in the repo, locked; published to the bank as releases; built and checked on each machine (`comfyfarm env`) |
| `comfyfarm/publish/`, `comfyfarm/shotgrid/` | publishing through Daiquiri and Tractor; ShotGrid; `publish/resolver.py`, a placeholder's lookup, which the graphs run a copy of; `publish/work.py` and `workfile.py`, what the farm's own publish graph is asked to publish, a job's pictures and geometry, each linked to the publishes among the job's inputs, and the Nuke script that recreates a job (decisions 0311 to 0313); `publish/publisher.py` dispatches it, and the raw daily of what it published when one was asked for (decision 0314); `publish/dispatch_template.py`, Dispatch template: what may be asked of a template the pipeline has published, dispatched after the publish as Batchquiri dispatches a row (decision 0317); `publish/template_finder.py` and `template_lookup.py`, which templates and options an entity has, asked of the pipeline in its own shell (decision 0318) |
| `client/` | the shared client and the panel; `nuke/`, `houdini/`, `maya/` and `mari/` adapt it to each DCC; `comfyfarm_maps.py`, a texture job's maps as Houdini and Mari read them |
| `graphs/` | the farm's own rdo_graph_core graphs, copied to the bank folder: `comfyfarm_houdini` (Houdini's dispatch node), `comfyfarm_trigger` (Daiquiri's), `comfyfarm_prep` (the manager's, decision 0305) and `comfyfarm_publish` (the manager's, decision 0311: a job's outputs published through the pipeline's publish manager), each with a `build.py` that writes its json. The repo is the source: the graphs that run are always copies of these folders in the bank folder, never edited there. What graphs are, how to use and build them: `docs/rodeo-graphs-llm-guide.md` |
| `workflows/` | one folder per definition: `process.yaml` (or the older `manifest.yaml`) and the ComfyUI graph, or a process's code; `tasks.yaml`, the menus' tasks |
| `deploy/` | per-machine install, start-up and update scripts |

`tests/test_layout.py` enforces these rules. A change that needs to break one needs a
decision record first.

- `fileio` imports the standard library only, so the farm's ComfyUI nodes can use it.
- The manager's `farm` and `desk` import neither the agent nor the web stack.
- The agent imports neither the manager nor its web server.
- `agent/agent.py` imports no backend: ComfyUI's client, websocket and environment live in
  `runners/comfyui.py`. Runners import neither the manager nor its web server, and the
  process runner nothing of ComfyUI.
- `runners/process_run.py` imports the standard library only: it runs with `python -I`.
- The API runner (`runners/api/`) imports nothing of ComfyUI: the gateway has no ComfyUI.
- The manager imports no runner and nothing ComfyUI-specific: it reads definitions through
  `definitions.py`. A workflow's ComfyUI half (wiring, building the graph) is
  `runners/comfyui_workflow.py`, used by agents and `comfyfarm check`.
- Artifact handlers import neither the manager, the agent, a runner nor the web stack: both
  sides call them with a context.
- `comfyfarm/adapters/__init__.py` imports neither side of the farm either: a handler and
  the process runner call it. The scripts beside it run with `python -I` in the `geo`
  environment: the standard library, numpy, usd-core and trimesh only, and nothing of the farm.
- `comfyfarm/publish/resolver.py` imports the standard library only and parses as Python 2.7: each graph that
  looks a publish up runs a copy, `resources/comfyfarm_resolver.py`, which its `build.py` writes (decision 0292).
  Edit the original and run `build.py`, never the copy.
- `graphs/comfyfarm_prep` runs the farm's own `fileio` on Tractor's blades from a copy, `resources/comfyfarm_fileio/`,
  which its `build.py` writes (decision 0305), and the resolver from its copy, `resources/comfyfarm_resolver.py`
  (decision 0307). A change to a module of `fileio` that the copy holds, or to the resolver, needs
  `python graphs/comfyfarm_prep/build.py` in the same pull request (and the resolver the other graphs' `build.py`).
- `graphs/comfyfarm_publish/resources/comfyfarm_publish.py` is standard library only and parses as Python 2.7, with no
  copy of the farm's code beside it: the manager works out what to publish (`comfyfarm/publish/work.py`) and the script
  asks for it. Every call to the pipeline is in its class `Pipeline`. Its `VERSION` is `work.py`'s: change both
  together (decision 0311).
- `comfyfarm/publish/template_finder.py` is standard library only and parses as Python 2.7 too: the manager runs it
  in the pipeline's rez environment (`publish.graph.dispatch_template.find.command`), where an older show's Python
  is 2.7 and nothing of the farm is on the path. Every call to the pipeline is in its class `Pipeline`, made as
  Batchquiri makes it (decision 0318; `tests/test_template_lookup.py` checks all three).
- The Nuke client reads the record `comfyfarm/publish/workfile.py` writes into a published workfile and builds the
  job's AI Farm node from it (decision 0316). The client never imports the farm's package, so the record's names
  and its `FORMAT` are repeated in `client/nuke/comfyfarm_node.py` (`RECORD_*`): change both together
  (`tests/test_nuke_node.py` checks they agree).
- The same record goes into each picture a job writes (decision 0331): the farm's save node writes it
  (`comfyui_nodes/comfyfarm_nodes/save_image.py`, `RECORD`), the agent into a PNG another writer made
  (`comfyfarm/fileio/stamp.py`, `RECORD`), and the client reads it from the file (`client/comfyfarm_picture.py`,
  `RECORD`). None imports another: change the name in all three together (`tests/test_picture_record.py` checks
  they agree, and reads with the client what the farm writes).
- The panel's fields for a publish by the farm's own graph follow the dashboard's rules, which are JavaScript
  (`comfyfarm/manager/static/publish.js`, its first part). `client/comfyfarm_publish.py` repeats them in Python,
  function for function (decision 0326): change both together (`tests/test_panel_publish.py` runs the two on the
  same cases, where node is installed, and fails on a function of the page's that has no twin).
- `catalog.py` imports neither the manager, the agent, a runner nor the web stack:
  `definitions.py` checks every definition's place in the menus against it.
- `comfyfarm --help` works without the web stack.

## How a change is made

1. One step of `docs/plan.md` is one pull request. Never push to `main`.
2. A pull request either moves code or changes behaviour, not both.
3. Every change comes with tests. Seams (runner, artifact handler, environment manager,
   agent protocol) get contract tests.
4. New behaviour is off by default and switched on in config after review.
5. A design choice that is not already in `docs/decisions/` gets a new record in the same
   pull request. The record takes that pull request's number (`0207-...md` in PR 207), so
   open the pull request first (a draft will do). Never take the next free number, and never
   add a suffix such as `.1`: other sessions work in parallel and would take it too.

Done means: the full suite passes in CI, the layering tests pass, the README and example
configs match the behaviour, and the pull request says how it was tested and what was not.

## House style

- Commit subjects name the area, then say what changed: `Agent: start ComfyUI with ...`.
- Lines up to 120 characters. Comments explain why, in plain sentences.
- Errors an artist can read: say what is wrong and what to do about it.
- `config.yaml`, `agent.yaml`, `data/`, `logs/` and `run/` are per machine and never committed.

## Things that bite

- **Package index.** Studio machines default to an internal pip mirror. Every install
  names `https://pypi.org/simple`, and torch comes from the PyTorch index: PyPI's torch for
  Windows has no CUDA. A runner environment locked for Linux alone may take PyPI's, whose
  Linux wheel is a CUDA build (decision 0276; `tests/test_envs.py` checks the lock).
- **Pipeline environment.** The farm's Python must not see the pipeline's `PYTHONPATH`
  and rez settings. Start-up scripts and `comfyenv/sync.py` strip them; new code that
  starts a Python must do the same.
- **Identity.** With no `auth.api_keys` the manager trusts the user name a client sends.
  That stays for the pilot, so no endpoint may run code or commands it is handed.
- **Shared folder.** Agents and clients find the manager through `manager.json` in the
  bank folder (`share.dir`). Whoever can write there is trusted.
- **Two operating systems.** Agents run on Linux and on Windows. Agent code must work on
  both, and paths go through `fileio/paths.py`. A runner environment can be for one of them
  (`environments/nedo`, Linux): its definitions ask for that system's tag, and a machine of
  the other says it isn't for it.
- **Provider keys.** Only on the gateway's machine, in the files `gateway.yaml` names; never
  in git, the bank folder, `job.json`, events or logs (`tests/test_api_runner.py` checks).
  Nothing goes to fal.ai itself unless `gateway.yaml` says `live: true` for it (decision
  0062): tests and CI talk to `tools/mock_fal.py` only, and never set it against fal.ai.
- **Paid jobs.** A job at an outside provider is held against its show's cap as it is queued,
  and settled as it ends (`comfyfarm/manager/ledger.py`, decision 0060). The ledger never
  guesses down: money is released only when the job certainly never reached the provider, or
  the provider's bill shows it didn't (`bills.py`, decision 0061). A paid job is never queued
  again. Billing keys stay on the gateway: the manager asks it to read the bills.
- **Studio-only steps.** The Daiquiri graph, Tractor and ShotGrid cannot be reached from
  outside Rodeo's network. Those steps are done there and merged back by pull request.
  Rodeo's publish flows (each publish type's naming template and tokens, as the pipeline's
  `rdo_flow` lists them) are in `docs/rodeo-publish-flows.md`: a placeholder's menus and a
  publish's name follow them. How the pipeline's publish itself behaves (what it copies, names, links and
  returns; `create_daily`), as read on a workstation, is in `docs/rodeo-publish-pipeline.md`: the farm's publish
  graph (decision 0310) follows it.
