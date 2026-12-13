# Rodeo FX graphs (rdo_graph_core): what they are, how to use them, how to build them

A reference for an LLM (or a person) who has to run, change or write a graph in Rodeo FX's pipeline. It is written
from the pipeline's own code and from graphs built and run for this repo, and it says how each claim is known.
Last checked on 6 December 2026, from a workstation inside Rodeo's network.

**How each statement is known.** Every fact here is one of:

- **[run]** I ran it and saw it (date in the text where it matters).
- **[src]** Read in the source of the named package and version; not run.
- **[?]** Not verified. Treat as a question to ask, not as a fact.

Facts about the studio change under you (a show's stack was Python 3.9 in November and 3.11 in December). When a
statement decides what you do next, re-check it with the commands in "Commands you can run".

## 0. Where to start

| You want to | Read |
|---|---|
| Understand what a graph is | 1, 2, 3 |
| Run or dry-run an existing graph | 5, 6, 12 |
| Have ShotGrid or Houdini start one | 7 |
| Write a new graph | 8, 9, 10, then 13 (pitfalls) |
| Change `comfyfarm_trigger`, `comfyfarm_houdini`, `comfyfarm_prep` or `comfyfarm_publish` | 11 |
| Find a node for a job | Appendix A |

## 1. Rules before you touch anything

1. **Ask before an action with an outside effect.** A real `dispatchGraph` (it spools a Tractor job as the user), a
   job a graph queues, a publish, a ShotGrid write, and copying files into the bank folder (the next Daiquiri
   trigger runs them) all need the person's go. A question like "can we...?" is not a go. `--dry-run`, `runGraphPy`
   against a stand-in service, and reading files need none.
2. **Find the show first.** A graph job runs in the rez build the show of the event pins, and the shows differ (2.2).
   Test in that show's environment and in the newest one.
3. **Never hand-edit a graph's JSON.** It is a web of numbered cross-references. Change the builder and rebuild.
4. **Never print or copy credentials.** Studio packages embed some; if one appears in output, do not repeat it.
5. **Report verified and unverified apart.** "Works in the show's environment against a stand-in" is not "works on
   the farm". Say which one you have.
6. Daiquiri pastes `sg_process` and `sg_options` into a shell command unquoted (7.1). Do not use that as a feature
   and do not write entities that depend on it. It is a bug for the ShotGrid team.

## 2. What a graph is

### 2.1 The idea

A graph is a saved recipe: small steps (**nodes**) and the data that flows between them (**wires**), kept as one
JSON file. A graph does nothing by itself; the **engine** (`rdo_graph_core`) loads it and runs the nodes in
dependency order, in parallel where nodes are independent, either on the machine you are on or as a **Tractor job**
on a blade. Anything that can run a command can start a graph: a ShotGrid status change (through Daiquiri), a
Houdini node, a person at a terminal, or another graph.

Graphs are used to put a few steps behind a name (`create_daily`, `update_and_render_nuke`, ...) so that a trigger
only has to say *which graph* and *with which parameters*.

### 2.2 The environment is per show

[run 2026-12-05] The `graph` application's rez environment is resolved per show:

| Show | Python | rdo_graph_core | rdo_graphs |
|---|---|---|---|
| `raa` | 2.7.16 | 9.2.0 | 2.2.0 |
| `bri3` | 3.11.9 | 12.0.0 | 3.3.0 |

Other shows: ask the environment (command in 12). A farm graph job for a `raa` Version was seen to run exactly the
`raa` row. Consequences that bite: a node script has to run on Python 2.7 *and* 3 (8.2), and a graph built in a new
version loads and runs in an old one [run: built in 12.0.0, ran in 9.2.0 on 6 December].

### 2.3 What is on disk

A graph is a folder named after the graph:

```
<name>/
  <name>.json          the graph
  resources/           what its nodes read (scripts, ...): paths in the graph are relative to the json
  README.md, <name>.png   (the studio's own graphs: inputs, outputs, a picture of the nodes)
```

The studio's own graphs are in `rdo_graphs` (`/software/rez/packages/rdo_graphs/<version>/graphs/<step>/<name>/`).
This repo's are in `graphs/` and are copied to `/rdo/bank/comfy_farm/graphs/` (11).

### 2.4 The JSON

Top-level keys: `_id`, `_type` (`rodeofx.com:rdo_graph_core/Graph`), `description`, `name`, `parameters`,
`topLevelNodes`.

- `topLevelNodes`: the nodes. A node has `classDefinition` (its class: `Data`, `Merge`, `PythonProcess`, ...),
  `name`, `label`, `parameters` (its settings) and `inputParameters` (its wires: input name -> the node that feeds
  it, by `_id`). A node defined elsewhere in the file appears as a bare `{"_id": ..., "_type": ...}` reference.
- `parameters`: the graph's **public parameters**: name -> a list of `(node, node parameter)` pairs. Setting the
  graph parameter sets those node parameters (4).

Do not rely on the layout above beyond reading: write graphs with the editor API or a builder (9).

## 3. How the engine works

[src rdo_graph_core 12.0.0, `core/_task.py`, `core/_engine/baseEngine.py`]

- **Nodes are `taskflow` tasks.** `rdo_graph_core` is built on OpenStack's `taskflow`: every node class subclasses
  `taskflow.task.Task` (`AbstractTask`), and a graph becomes a taskflow *flow* (`graph.exportAsFlow()`). A bad wire
  raises when the flow is exported.
- **A node's signature is its interface.** The **inputs** of a node (the things you wire) are the arguments of its
  `execute` method *without* defaults; its **parameters** (static settings) are the arguments *with* defaults
  (`AbstractTask.inputs`, `.parameters`, `.defaults`). `PythonProcess.execute(processInput, processScript,
  processArguments=None, rezPackages=None, ...)` has two inputs and the rest are parameters. `Task.help` prints them.
- **Execution is parallel.** The engine is taskflow's `parallel` engine with a worker pool: a node runs once everything
  wired into it has finished; branches that do not depend on each other run together.
- **Results go to storage.** Each node's return value is stored under its output name and handed to the nodes wired
  to it. Locally the storage is in memory; a dispatched job uses a storage on shared disk.
- **Execution modes** (`ExecutionMode`): `LOCAL`, `DISPATCH`, `DISPATCH_EXPANDED`, `DISPATCH_PRE_EXPANDED` (the
  default of `dispatchGraph`). Pre-expanded means the graph is expanded first and its pieces run as separate,
  targeted tasks of the job. `LOCAL` belongs to `runGraph`/`runGraphPy`, not to `dispatchGraph` [run: `dispatchGraph
  --dispatch LOCAL` is refused].
- **A garbage collector runs after a whole-graph run** (it cleans temporary files).

## 4. Parameters: the graph's public interface

### 4.1 Exposing

A graph exposes a node parameter under a name. In `comfyfarm_trigger`, the graph parameter `versionId` is this:

```
graph parameter "versionId" --exposes--> Data node 'versionId', its `value` (default "REQUIRED")
```

So `dispatchGraph ... --versionId 4898930` sets that Data node's value, which flows on through the wires.

### 4.2 The default decides the type and the behaviour

[src dispatchGraph.py 12.0.0, `prepareParameters`, lines ~95-144; the same in 9.2.0 at ~112; confirmed by running]

| The node parameter's default | What `dispatchGraph` does with `--name value` |
|---|---|
| `"REQUIRED"` | The dispatch **fails** if it is not given: `RuntimeError: Missing parameter, <name>, is required for graph <graph>...` [run] |
| `False` / `True` (a bool) | A **flag**. `--name` alone turns it on; a value after it is ignored |
| `{}` (a dict) | A dict literal: `--name "{'k': 'v'}"` stays a dict |
| `""` / `0` | Cast to str / int |
| `None` | Optional, cast to str when given |
| `"DEPRECATED"` | Given: dropped with a warning |

Rules that follow:

- `--name value` pairs are read by `parseParameters`: the dashes are stripped, the value goes through
  `ast.literal_eval`, then int, then str. **A value that starts with `-` looks like a flag.**
- `project`, `sequence`, `entity`, `srcEntity`, `ccid` are forced to str.
- The context parameters (`project`, `entity`, `sequence`, `step`) and `jobTitle` are added by `dispatchGraph`
  [run: the dry run printed `project: bri3`, `step: global`, `jobTitle: [Graph Render] bri3 - ... - hello_graph`].
- A parameter the graph does not declare is dropped with an `Ignore provided parameter 'x' (not defined in graph)`
  line. That is normal: Daiquiri sends `--description`, `--versionId` and `--sgEventId` to every graph.
- `REQUIRED` is enforced **only by `dispatchGraph`**. `runGraphPy` passes the placeholder string through to the
  node, so **a node script must check for `"REQUIRED"` itself** [run: a store without `message` reached the script as
  `"REQUIRED"` and the script's own check raised].

### 4.3 How a dispatched job receives them

A farm job gets the final parameters in a YAML **store** file (`--inject_store`), so types survive (a bool stays a
bool, a dict a dict, text keeps its newlines). Shell quoting and `literal_eval` only matter on the command line.
For tests, use a store (12).

## 5. Running a graph

### 5.1 The commands

All run through the launcher, in a show's `graph` environment (12 shows how):

| Command | Does |
|---|---|
| `dispatchGraph <graph> [--dry-run] [--step S] [--description D] --<param> <value> ...` | Resolve the graph, parse and cast the parameters, then spool a Tractor job (prints `Dispatched engine, #ID: N.`). With `--dry-run` it only resolves and parses [run] |
| `dispatchGraph options --help` | Lists every graph visible in the show [run in November] |
| `runGraphPy <graph.json> [--inject_store F] [--param value ...]` | Run the graph here, now, as a job would (`-p` lists its parameters) |
| `publishGraph <graphPath> <name> <step> [project [entity]] [--minor] [-d text]` | Publish a graph (10.3) |

### 5.2 How `dispatchGraph` finds the graph

[src dispatchGraph.py and `fetchRdoGraphs`, read in 11.0.0; the dry-run on an absolute path was run in 12.0.0 and 9.2.0]

1. A **published** graph: a `workfile` publish with application `graph`, the name of the graph and the step
   (`global`, or the given step), looked up at the shot, then the sequence, then the project. **Never the facility.**
2. The graph in `rdo_graphs`: `$REZ_RDO_GRAPHS_ROOT/graphs/<step>/<name>/<name>.json`.
3. An absolute path works too, written without `.json`: the code joins `root, name, name`, and an absolute `name`
   makes the result the path itself. It is not a documented feature and may break in a new `rdo_graph_core`; it is
   used for the farm's graphs (10.2).

### 5.3 What the farm runs

[src `core/_engine/dispatch.py`; the bootstrap line seen in a real Tractor log]

`dispatchGraph` spools a Tractor job **owned by the person who ran it**. The job runs
`rez-env <the show's graph stack> -- _runTaskPy <graph.json> cluster2 --engine ... --storage <shared graph DB>
--inject_store <staging>/store.yml`, starting through `rdo_rez_launcher.bash -a graph`. Remember:

- The job **re-reads the same graph file path**: the graph and its `resources/` must stay on shared storage where
  they were when it was dispatched. Never use `/tmp` or a home folder.
- The job's log in Tractor is the only place a node's output and errors show. Its first line names the rez stack.

## 6. Reading a job's log

- `Ignore provided parameter ...`: normal (4.2).
- `Resolving environment with packages None and pythonRequires None.`: a `PythonProcess` with no rez packages: the
  script runs in the job's own process.
- Your script's `print` lines appear as written. Give them a prefix (`[my_graph] ...`).
- A `SyntaxError` inside a module imported by a node script, in `_pythonProcess.py`'s traceback: that module is
  Python 3 only and the show's job is Python 2.7 (13).
- `PythonProcessError: Error with <script>: <exception>`: the script raised; the exception is the useful part.

## 7. Who starts a graph

### 7.1 Daiquiri (ShotGrid status change)

[src `rdo_sg_plugin_single_daiquiri` 1.4.2, read in November 2026]

Daiquiri is an event-daemon plugin on a Version's `sg_status_list` change. A **Daiquiri entity** (ShotGrid
`CustomEntity23`) says what to do. For one match it spools a Tractor job (`runDaiquiriDispatcher`) that runs this
in the event's rez context (application `graph`):

```
dispatchGraph {sg_process} --step {step} --description "{description}" --versionId {versionId} --sgEventId {eventId} {sg_options}
```

So the two things an entity can set are **`sg_process`** (which graph: a name, or the absolute path without `.json`)
and **`sg_options`** (flags for the graph, after Daiquiri's shortcuts `$FROM_DAIQUIRI`, `$PUBLISH_TOKEN`, ...). The
description is Daiquiri's note (markdown, newlines, about 400 characters).

It only dispatches when **all** of these hold, and says nothing when one does not:

- the entity's status is `apr`;
- its trigger status, trigger steps and context match the event, and the Version has a linked published file matching
  `sg_publish_type`;
- the user who flipped the status is a ShotGrid HumanUser.

"Nothing happened" is therefore usually a gating question, not a graph question. Daiquiri counts a dispatch as
successful if the output has `Dispatched engine, #ID: N.`; otherwise the dispatcher job fails and the entity's owner
and watchers are emailed. **A failure inside the graph's own job is not reported to Daiquiri**: look in Tractor (the
Version gets a note with the link). To see what Daiquiri would run without running it:
`runDaiquiriDispatcher --event <EventLogEntry id> --daiquiris <name> --dry-run` [src].

### 7.2 Houdini's dispatch node

The `dispatch_graph_rdo` node (`aifarm_<workflow>`) runs a farm graph after a ROP network's Tractor jobs.
`comfyfarm_houdini` is its graph (11.2).

### 7.3 A person

`dispatchGraph <graph> ...` in a terminal with the Rodeo environment, or `runGraphPy` for a local run.

### 7.4 Another graph

A `DispatchGraph` node starts a graph with containers of parameters (`create_daily` starts the Daily QuickTime and
offline QuickTime graphs this way); `SubGraph` / `ExternalGraph` nodes embed one.

## 8. Nodes

### 8.1 The families

The class list depends on the show's stack (6 task libraries registered in `bri3` on 6 December: `rdo_graph_core`,
`rdo_usd_core`, `rdo_io_core`, `rdo_render_core`, `rdo_animreview_tasks`, `rdo_qcrender_tasks`; 87 classes). Appendix
A lists them with inputs and parameters. The families:

| Family | For | Examples |
|---|---|---|
| Plumbing | carry, join, pick values | `Data` (a named value), `Merge` (two containers into one), `Filter` (pick, drop, or unwrap a key), `MakeContainer` |
| Run code | do arbitrary work | `PythonProcess` (your script), `CustomProcess` (a command in a rez context) |
| Applications | run a DCC headless | `Nuke*`, `Maya*`, `Houdini*`, `Katana*`, `Encoder`, `FFmpegRender`, `OiioRender` |
| Files | reference and move files | `ResourceFile`, `Media`, `Copy`, `Symlink`, `Sync`, `Rename`, `Chop` |
| Pipeline | talk to Rodeo systems | `Context`, `Fetch`, `Find`, `Publish`, `Prepare`, `Shotgun*` |
| Composition | graphs inside graphs | `DispatchGraph`, `SubGraph`, `ExternalGraph`, groups |

### 8.2 The two nodes you will use most

**`Data`** `(; name="", value=None)` returns a container `{name: value}`. A Data node is how a graph parameter gets
into the graph (4.1). **`Merge`** `(data1, data2; name1="", name2="")` merges two containers. Chain Merges to join
many Data nodes into one container.

**`PythonProcess`** `(processInput, processScript; processArguments=None, rezPackages=None, pythonRequires=None,
clusterable=False)` runs your script [src `tasks/basics/_pythonProcess.py`, 12.0.0]:

- With **no** `rezPackages` and no `pythonRequires` (the default), the script is imported **in the job's own
  process** (`imp.load_source`) and `module.execute(processInput, processArguments=processArguments)` is called.
  So it runs in the show's Python, with the graph environment's packages. (`imp` is removed in Python 3.12, so a
  future stack on 3.12 needs a newer `rdo_graph_core`. That is an inference [?].)
- With `rezPackages` / `pythonRequires`, it runs in its own rez context: input and output go through JSON files.
- The script contract: a module-level **`execute(processInput, processArguments=None)`**. `processInput` is a
  `GenericContainer` (a dict subclass): use `dict(processInput)`. Return a small, JSON-friendly value. An exception
  fails the task; the message ends up in the job log.

**Write the script for Python 2.7 and 3, standard library only.** That means: no f-strings, no annotations, no
`nonlocal`, no `str | None`; `from __future__ import print_function`; test text with `isinstance(x, basestring)`
(a `STRING_TYPES` tuple), not `str`, because 2.7 gives `unicode`; and **do not import code that is Python 3 only**
(the comfy-farm client is: it cannot be imported on `raa`). A template is in Appendix B.

**`CustomProcess`** `(context, command; applicationName, parameters, kwargs, ...)` runs a command in a rez context for
one of the applications (`graph, houdini, katana, maya, nuke, photoshop, shell, 3de, blender`). Its values must come
from other nodes; there is no string-format node.

**`ResourceFile`** `(; filePath, exists=False)`: the path is relative to the graph file, or absolute. **Use
`exists=True`**: with `False`, an unreadable path makes the node try to create the file.

### 8.3 Find a node's inputs and parameters

Appendix B has the one-screen script that lists every node class with its inputs and parameters in a show. In code:
`SomeNode.inputs`, `SomeNode.defaults`, `SomeNode.help`.

## 9. Building a graph

There are three ways to make one.

1. **The editor API** (`rdo_graph_core.editor`): code that creates nodes, wires them and writes the JSON. Needs a
   studio environment to run. This is the way the first `comfyfarm_trigger` was built.
2. **A builder script that writes the JSON itself** (this repo's `graphs/*/build.py`): the same shape without
   needing the studio environment, so it can run in CI, with a `--check` flag and a test that the committed JSON is
   exactly what the builder writes. Use this for a graph that will live in a repo.
3. **The graph editor GUI** (`rdo_graph_ui` is installed, version 4.0.0 on the studio's packages; the studio's own
   graphs come with a picture of their layout). [?] I have not launched it.

### 9.1 The editor API

[run 6 December in `bri3` (12.0.0); the resulting graph then ran in `raa` (9.2.0)]

```python
from rdo_graph_core import editor

graph = editor.Graph("hello_graph", description="Say hello. --message <text> [--dryRun]")

# One Data node per graph parameter. The default is the cast type and the REQUIRED switch (4.2).
msg = graph.createNode("Data", label="message", parameters={"name": "message", "value": "REQUIRED"})
dry = graph.createNode("Data", label="dryRun", parameters={"name": "dryRun", "value": False})
graph.exposeParameter((msg, "value"), "message")       # graph parameter "message" sets msg.value
graph.exposeParameter((dry, "value"), "dryRun")

# Join them into the one container the script receives.
merged = graph.createNode("Merge", label="message + dryRun")
msg.connect(merged, "data1")                           # origin.connect(target, "input name")
dry.connect(merged, "data2")

# The script, and the node that runs it.
script = graph.createNode("ResourceFile", label="Script",
                          parameters={"filePath": "resources/hello_graph.py", "exists": True})
run = graph.createNode("PythonProcess", label="Say hello")
merged.connect(run, "processInput")
script.connect(run, "processScript")

editor.exportGraph(graph, "/shared/path/hello_graph/hello_graph.json")   # a .json path writes JSON
back = editor.importGraph("/shared/path/hello_graph/hello_graph.json")   # what dispatchGraph does
back.exportAsFlow()                                    # builds the engine flow; raises on bad wiring
print(sorted(back.parameters))                         # ['dryRun', 'message']
```

Facts about the API:

- `Node.inputs`, `Node.parameters` are **lists of names** [src]; `node._connectedInputs()` gives
  `{input name: origin node}` [run]. Connecting into a parameter name works too.
- `exposeParameter` accepts only a node's static parameters (not its inputs). One graph parameter can expose several
  `(node, parameter)` pairs (pass a list).
- Group nodes (`graph.groupNodes`) tidy a big graph; the studio's large graphs use them (`GroupInput`, `GroupOutput`).

### 9.2 The shape this repo uses (`build.py`)

`graphs/comfyfarm_trigger/` and `graphs/comfyfarm_houdini/` use a fixed pattern: one `Data` node per parameter, a
chain of `Merge` nodes, one `ResourceFile` and one `PythonProcess`. Their `build.py` writes the JSON in the shape
`rdo_graph_core` itself writes (indent 2 or 1, sorted keys), with:

```bash
python graphs/<name>/build.py          # rewrite the json beside it
python graphs/<name>/build.py --check  # exit 1 if the committed json is not what the builder writes
```

A test (`tests/test_trigger_graph.py`, `tests/test_houdini_graph.py`) fails when they differ. For
`comfyfarm_trigger`, the builder's output was compared with the graph the studio ran and was identical byte for
byte [run 6 December]. Copy a `build.py` and change `NAME`, `DESCRIPTION`, `PARAMETERS` for a new graph of the same
shape.

### 9.3 A recipe, in order

1. **Design the contract.** List the graph's parameters and give each the default that behaves as you want (4.2).
   Daiquiri gives you `versionId`, `sgEventId`, `description`, `step` and the context for free; everything else comes
   from `sg_options`: keep it to flags and short values, with plain straight quotes and no shell metacharacters.
2. **Give every graph a dry-run flag** that makes the node do everything except the side effect (for example, ask the
   service to *plan*). It is what makes real testing safe.
3. **Write the node script** (8.2, Appendix B): Python 2.7 and 3, standard library only; check `"REQUIRED"` yourself;
   print a prefixed line for what you are about to do and what happened; raise to fail; return a small dict.
   Keep it **idempotent** where you can: Tractor can retry a task.
4. **Build the graph** (9.1 or 9.2).
5. **Test, cheapest rung first, and stop at the first failure** (section 12).
6. **Deploy** (10).
7. **Wire the trigger** (7.1: set `sg_process` and `sg_options`; start with the dry-run flag).

## 10. Deploying

### 10.1 Where graphs live

A graph and its `resources/` go on shared storage that blades can read, in a folder that stays where it is
(5.3). This repo's graphs go to `/rdo/bank/comfy_farm/graphs/<name>/`. **The repo is the source; the folder in the bank
is always a copy of it and is not edited there.**

### 10.2 Copying a graph into the bank

This changes what the next trigger runs: do it only with the person's go (rule 1).

1. Run the tests and `build.py --check` in the repo.
2. Keep the folder that is there: copy it somewhere outside `graphs/` first.
3. Copy the new files **under a temporary name next to the old, then `mv -f` over them** (the script first, then the
   graph, when the new script copes with the old graph). Give them world-readable permissions (`644`): a job runs as
   the user who triggered it.
4. Delete a stale `.pyc` next to the script (a Python 2 job that imports a script writes one).
5. Check: `cmp` each file with the repo's, then `dispatchGraph <path without .json> --dry-run ...` in `raa` and
   `bri3` (12).

Do not leave `__pycache__` or `.pyc` files in the shared folder.

### 10.3 Publishing a graph (the supported way)

`publishGraph <graphPath> <name> <step> [project [entity]] [--minor] [-d "text"]` (package `rdo_graph_publish`
1.0.0) publishes a graph as a `workfile`. [src, not run: it asks `(y/n)` before it publishes]

- **No context given means Facility, and `dispatchGraph` never looks at the facility** (5.2): publish at a project
  (or shot) level, or the graph will not be found by name.
- [?] Whether it copies the graph's `resources/` folder; who may publish into a show; how a show's own version of a
  graph is chosen. Ask the pipeline team before relying on it.

## 11. The graphs in this repo

### 11.1 `comfyfarm_trigger` (Daiquiri -> comfy-farm)

`graphs/comfyfarm_trigger/`: `comfyfarm_trigger.json`, `resources/comfyfarm_trigger.py` (its one node's script),
`build.py`. In use by Daiquiri since 8 November 2026. A Daiquiri entity uses:

```
sg_process = /rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger          (no .json)
sg_options = --workflow <name> [--publish] [--publishParams "{'step': 'comp', 'dry_run': True}"]
             [--params "{'prompt': '..'}"] [--dryRun]
```

| Parameter | Default | Meaning |
|---|---|---|
| `versionId` | `"REQUIRED"` | the ShotGrid Version; Daiquiri passes it |
| `workflow` | `"REQUIRED"` | the comfy-farm workflow to run |
| `params` | `{}` | more workflow params, merged over `{'input': <the Version's link>}` |
| `dryRun` | `False` | have the farm plan the job and check the publish; queue nothing |
| `publish` | `False` | publish the result when the job is done (the manager then dispatches `update_and_render_nuke`) |
| `publishParams` | `{}` | changes to that publish: `show, shot, step, template, description, dry_run`; unknown keys refused |
| `description` | `""` | Daiquiri's note, used as the daily's description (cut to 500 characters) |

How its script works: it asks the farm's manager for the Version's link (`GET /api/v1/shotgrid/versions?ids=N`),
then `POST /api/v1/plan` (dry run) or `POST /api/v1/jobs`. It speaks the manager's REST API itself, with `urllib`,
and does not import the farm's client, because the client needs Python 3.7+ and the job may run on Python 2.7. The
manager's address comes from `COMFYFARM_URL`, else the `url` in `manager.json` in the bank folder. The graph's job
runs as whoever Daiquiri runs it as. Failure shows in Tractor only.

A graph job of this kind has no deduplication: flipping the status twice queues two jobs.

### 11.2 `comfyfarm_houdini` (Houdini -> comfy-farm)

`graphs/comfyfarm_houdini/`: the same shape and the same script style (decision 0198), with `workflow` and `input`
required (frames, or `latest:<frames>`, or a pipeline publish) and `project` and `entity` filled by `dispatchGraph`
from the node's context. The two scripts share their REST code by copy: each folder must stand alone in the bank, so
a change to one's farm calls should be looked at in the other. The publish lookup is shared the same way, but by a
copy `build.py` makes: `resources/comfyfarm_resolver.py` is `comfyfarm/publish/resolver.py`, loaded by its path
(decision 0292). Edit the original and run `build.py`; `build.py --check` and the tests refuse a stale copy.

### 11.3 `comfyfarm_prep` (the farm's manager -> Tractor's blades)

`graphs/comfyfarm_prep/` (decision 0305) has another shape: one parameter, `job` (the farm's job id, required), and
eight lanes. Each lane is a `Data` node `lane` with the value `{"index": i, "of": 8}`, merged with the job into the
input of its own `PythonProcess`. The lanes hang on the job alone, so the pre-expanded dispatch makes each a task of
its own, which Tractor can give to a blade of its own. The farm's manager dispatches it for a job it holds
(decision 0304, `convert.prep`):

```
dispatchGraph /rdo/bank/comfy_farm/graphs/comfyfarm_prep/comfyfarm_prep --job <id> --description .. --owner <artist>
```

Each lane runs `resources/comfyfarm_prep.py` in the job's own process (Python 2.7 or 3, the standard library only).
It asks the farm for the job's conversions (`GET /api/v1/jobs/<id>/prep`), then runs
`resources/comfyfarm_prep_lane.py` in the farm's Python (3.10 or newer, from the rez packages that answer names) as
a process of its own. The lane converts its share of the frames the conversion cache doesn't keep, with the farm's
own code, and keeps them in `ai_preprocess/`. The script then tells the farm (`POST` to the same address). That
code is `resources/comfyfarm_fileio/`, a copy of `comfyfarm/fileio` that `build.py` makes: the modules the lane
imports, and theirs. Edit the originals and run `build.py`, as for the resolver's copy. A lane that fails fails its
task, after the farm was told.

The first lane also makes the job's Alembic inputs one USD when the answer lists them under `flatten` (decision
0307): it loads `resources/comfyfarm_resolver.py`, the resolver's copy that `build.py` writes as the Houdini graph's
does, and calls its `flatten`, which runs the pipeline's `usdcat --flatten` in a clean login shell into
`ai_preprocess/` beside the Alembic. An item with `stamped` (an `.abc` typed as a path, decision 0309) gives the
USD the Alembic's time and makes it again once they differ. A lane with no frames to convert runs no lane process.

### 11.4 `comfyfarm_publish` (the farm's manager -> the pipeline's publish)

`graphs/comfyfarm_publish/` (decisions 0310 to 0315) is the smallest: one parameter, `publish` (the farm's id
of a publish, required), wired straight into one `PythonProcess`. One task on purpose: a job's outputs are published
in an order, and the farm lets one task publish, once. The farm's manager dispatches it when an artist asks for a
job to be published in a show `publish.graph` names:

```
dispatchGraph /rdo/bank/comfy_farm/graphs/comfyfarm_publish/comfyfarm_publish --publish <id> --description .. --owner <artist>
```

`resources/comfyfarm_publish.py` runs in the job's own process (Python 2.7 or 3, the standard library only, no copy
of the farm's code). It asks the farm what to publish (`GET /api/v1/publishes/<id>/work`): a job's frames, and each
USD file of its geometry, one publish each. It checks that every file is there, builds the pipeline's context itself
(`rdo_context.Shot`, `Asset` or `Sequence`: the graph is given no `--entities`), looks up the publishes the job was
made from (`manager.find` and the publish's `version(number)`, as the placeholder lookup does, or
`PublishedFile.fromPath` for an input typed as a path) to give them to each output as dependencies, prepares and
validates the workfile and each output with the pipeline's publish manager, tells the farm it is about to publish
(`POST {"stage": "publishing"}`, refused for a second task), publishes, and tells the farm what each output became
(`POST` to the same address): its type, name, version and folder, and of published frames their pattern, range and
any that is missing, which is what the manager gives `create_daily` when the artist asked for a raw daily, and
points a Nuke template's output Read at when the artist asked for a presentation, before it dispatches
`update_and_render_nuke` with the staged script (the graph itself dispatches nothing). A dry run stops after the
validation.

After the graph's word the manager may also dispatch a template the pipeline has published, as Batchquiri
dispatches a row (Dispatch template, decision 0317): `update_and_render_nuke` or `update_and_render_houdini` with
`--step`, `--variant`, `--description`, `--jobApp` and no `--workfile`, so the graph itself finds the
`workfileTemplate` publish of that step, application and variant on the entity or its parents and builds the
scene from it, and the template's placeholders find the entity's latest publishes. The template's options go as
`--exposeParameters name:"value",name:"value"`, and only the ones that were changed; a tick of the graph that is
off is never named, because dispatchGraph switches a boolean on by its name whatever follows it; and a dispatch
that names no job (a dry run's `jobTitle:`, a real one's `#ID:`) found no entity, whatever its exit code. How the
two graphs read their parameters is in `docs/rodeo-publish-pipeline.md`, "The update_and_render graphs"; what may
be asked is in `comfyfarm/publish/dispatch_template.py`.

Every call to the pipeline is in the script's class `Pipeline`, as `docs/rodeo-publish-pipeline.md` describes that
API: a change in it is a change there, and `tests/test_publish_graph.py` holds the stand-in the script is tested
against. `VERSION` in the script and in `comfyfarm/publish/work.py` are the same number: change both when the
shape of `work` changes, and copy the folder to the bank with the manager's update.

### 11.5 The studio's graphs, to learn from

Read the README of `create_daily` and `update_and_render_nuke` under
`/software/rez/packages/rdo_graphs/<version>/graphs/global/`. `create_daily` has about 50 nodes: eight small
`PythonProcess` scripts (one job each), the `ShotgunVersionCreate` and `ShotgunCreateNote` nodes, two `DispatchGraph`
nodes that start other graphs, and a script that decides whether to dispatch the offline QuickTime. It is a good
model of how a real graph is shaped: many small scripts, studio nodes for the real work, graphs starting graphs.

## 12. Commands you can run

From **Claude Code's Bash tool** the Rodeo environment is not loaded and the aliases do not work. Run everything in
a clean login shell through the launcher. One helper (call it `run_in_show_env.sh`):

```bash
#!/bin/bash
# usage: env -i HOME=$HOME USER=$USER LOGNAME=$USER SHOW=<show> /bin/bash -l run_in_show_env.sh <command> <args...>
source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh "${SHOW:-bri3}" >/dev/null 2>&1
export PYTHONDONTWRITEBYTECODE=1        # a Python 2 job must not leave a .pyc in a shared folder
exec /rdo/rodeo/setup/rdo_rez_launcher/current/rdo_rez_launcher.bash -a graph -c "$@"
```

Each call resolves rez and takes 10 to 30 seconds. Batch work, and run the two shows in parallel. The workstation's
system `python3` is 3.6: fine for drivers, too old for modern code; use the launcher's Python for anything else.

```bash
E="env -i HOME=$HOME USER=$USER LOGNAME=$USER"; R=./run_in_show_env.sh
$E SHOW=raa  /bin/bash -l $R python -c "import sys; print(sys.version)"      # which Python does a raa job run?
$E SHOW=bri3 /bin/bash -l $R python build_script.py <graph.json>              # build in the newest environment
$E SHOW=raa  /bin/bash -l $R dispatchGraph <path-without-.json> --dry-run --step global --description x \
                                           --message hi --dryRun               # resolves and casts; dispatches nothing
$E SHOW=raa  /bin/bash -l $R runGraphPy <graph.json> -p                        # lists the graph's parameters
$E SHOW=raa  /bin/bash -l $R runGraphPy <graph.json> --inject_store store.json # run it as a job would (JSON is YAML)
```

### The test ladder, cheapest first

Stop at the first failure. [run on 6 December with a toy `hello_graph`, in `raa` and `bri3`: rungs 2 and 3 behaved
as described below, including the deliberate failures; rungs 1, 4 and 5 were not run for the toy (rung 5 on purpose:
nothing was dispatched)]

1. **The script alone**: `python3 resources/<name>.py '{"message": "x"}'` (the template supports it), then in the
   show's Python.
2. **The graph resolves and the parameters cast**: `dispatchGraph <graph> --dry-run ...` prints `Dispatched Graph:
   <path>.json` and each cast parameter, and fails with `Missing parameter, message, is required for graph
   hello_graph...` when a REQUIRED one is left out.
3. **Run as a farm job would**: `runGraphPy <graph.json> --inject_store <file>`. The script printed
   `[hello_graph] message 'hello from a store', dry run True (python 2.7.16)` in `raa` and `(python 3.11.9)` in
   `bri3`. Nothing is dispatched and the default storage is in memory, *but whatever the nodes do (HTTP calls, file
   writes) really happens*: point services at a stand-in (an environment variable) or use the dry-run flag.
4. **The real service, plan-only**: the dry-run flag against the real service.
5. **A real dispatch or a real trigger**: only with the person's go; first with the dry-run flag, then for real. It
   spools a Tractor job and may queue real work or publish. A stand-in on the workstation does not prove that
   **blades can reach the service**; only a real trigger does.

For a graph with several modes, write a driver that runs each case against a stand-in service and asserts what it
received (`tests/test_trigger_graph.py` is a model). It catches the silent failures: a flag that does nothing, a
default that wins when it should not, a typo that falls back to a default.

## 13. Pitfalls and error signatures

| You see | It means |
|---|---|
| Works in `bri3`, `SyntaxError` on a `raa` job in a module you imported | that module is Python 3 only; `raa` jobs run Python 2.7 |
| `Missing parameter, x, is required for graph g...` | a REQUIRED parameter was not given to `dispatchGraph` (good: it fails early) |
| `Failed to find any graphs for context ...`, then `Failed to dispatch all daiquiri automates for event N` | the graph name or path did not resolve; a published graph at facility level is never found |
| `Ignore provided parameter 'x' (not defined in graph)` | normal |
| `Invalid executionMode <ExecutionMode.LOCAL: 1>` | `--dispatch LOCAL` was given to `dispatchGraph`; use `runGraphPy` |
| `PythonProcessError: Error with <script>: ...` | the script raised |
| `Invalid file path: ... does not exist` | a `ResourceFile` with `exists=True` cannot find the script relative to the graph file |
| `AttributeError: 'list' object has no attribute 'items'` in a builder | `Node.inputs` is a list: use `_connectedInputs()` |
| The literal text `REQUIRED` reaches a script | the graph was run with `runGraphPy`, which does not check it: check in the script |
| Nothing happens after a status change | Daiquiri's gating (7.1), not the graph |
| A value starting with `-` is swallowed | it is read as a flag; quote differently or pass it in a store |
| Dict options break | curly quotes pasted into ShotGrid; use plain straight quotes |
| A tested graph works only on the workstation | the service may live on the workstation; blades may not reach it |

Other things that cost time:

- Testing in one show's environment only (2.2).
- A stale `.pyc` in `resources/`.
- Believing a node's output means the work finished on the farm: a graph job that queues something ends when it has
  queued it.
- Python 2.7's `unicode`: format with `"%s"`, test with a `STRING_TYPES` tuple.

## 14. What is not known

- [?] Whether `publishGraph` copies `resources/`, and who may publish into a show.
- [?] How the graph GUI (`rdo_graph_ui`) is started and used.
- [?] How `dispatchGraph` passes `project` and `entity` from a node's context (a name, a path, an entity dict).
- [?] Whether blades can reach every service a script calls (a workstation test does not tell).
- [?] Whether a show on Python 3.12 will work with `imp.load_source` (3.12 has no `imp`).
- The `dispatchGraph` and Daiquiri facts above were read in version 11.0.0 and 1.4.2 in November; the dispatch of
  `REQUIRED` was re-run on 12.0.0 and 9.2.0 on 6 December and held.

## Appendix A: the nodes in `bri3` (rdo_graph_core 12.0.0), 6 December 2026

Inputs (wired) ; parameters (settings). From the code of each class. `?` marks a group node that builds its inputs
at run time. Regenerate with the script in Appendix B.

**Plumbing and control** (`rdo_graph_core.tasks.basics`)

| Node | Inputs | Parameters |
|---|---|---|
| `Data` | | `name=''`, `value=None` |
| `Merge` | `data1`, `data2` | `name1=''`, `name2=''` |
| `Filter` | `data` | `keyOrIndex=None`, `mode=include`, `extractSingleValue=False` |
| `MakeContainer` | `data` | `name=''` |
| `Context` | | `project`, `entity`, `step`, `isStepMandatory=False` |
| `Assert` | `genericInput` | `expression`, `message` |
| `NoOp`, `Error`, `DebugPrintInput` | `genericInput` | |
| `Notification` | `genericInput` | `subject`, `messageHtml`, `messageTxt`, `recipients`, `cc` |
| `PythonProcess` | `processInput`, `processScript` | `processArguments`, `rezPackages`, `pythonRequires`, `clusterable=False` |
| `PythonProcessContext` | `context`, `processInput`, `processScript` | `application`, `processArguments`, `pythonRequires`, `clusterable=False` |
| `DispatchGraph` | `context`, `containers` | `graph`, `dispatch_io_graph=False`, `engine`, `cleanup=True`, `disable=False`, `executionMode=DISPATCH_PRE_EXPANDED` |
| `SubGraph` | `graphPath`, `store` | |
| `GroupInput`, `GroupOutput`, `GenericGroup`, `MultiData`, `MultiMerge`, `SubGraphPublished` | `?` | |

**Files** (`tasks.files`)

| Node | Inputs | Parameters |
|---|---|---|
| `ResourceFile` | | `filePath`, `exists=False` |
| `Media` | | `filePath`, `exists=False`, `sanitizeName=False` |
| `Copy`, `Symlink` | `inputPath` | `destinationPath`, `createDirectory=False` |
| `Sync` | `context`, `filePath` | `destinations`, `sourceLocation=mtl` |
| `Rename` | `media` | `newName`, `frameOffset`, `frameStart`, `padding` |
| `Chop` | `media` | `frameIn`, `frameOut`, `frameOffsetIn`, `frameOffsetOut` |
| `FrameHold` | `media` | `frame=first` |
| `AppendClip` | `referenceMedia`, `appendMedia` | `symlink=True`, `proxy=True`, `mode=after`, `frameOffset=0` |
| `MissingFrame` | `media` | `placeholderPath` |

**Applications** (`tasks.processes`)

| Node | Inputs | Main parameters |
|---|---|---|
| `CustomProcess` | `context`, `command` | `applicationName=graph`, `parameters`, `kwargs`, `pattern`, `pythonScript`, `expand=False`, `addedPackages`, `excludedPackages` |
| `ExternalGraph` | `inputData`, `graphFile` | `graphEngine`, `dispatch=False` |
| `Nuke` | `context`, `nukeScript`, `writeNodes` | `pythonScript`, `frameRange`, `chunkSize`, `kwargs` |
| `NukeRender` | `context`, `media`, `nukeScript` | `pythonScript`, `outputFileName`, `outputExtension`, `chunkSize`, `kwargs`, `frameRange` |
| `NukeExecuteWriteRdo` | `context`, `nukeScript` | `addedPackages`, `addedEnvironment`, `frameRange`, `fml=False`, `kwargs` |
| `NukeScript` | `context`, `parameters`, `pythonScript` | `kwargs`, `addedPackages` |
| `MayaBatch` | `context`, `mayaScene`, `pythonScript` | `parameters`, `addedPackages` |
| `MayaScript`, `HoudiniScript`, `KatanaScript` | `context`, `parameters`, `pythonScript` | `kwargs`, `addedPackages` |
| `MayaRender` | `context`, `mayaScene`, `renderer`, `camera`, `startFrame`, `endFrame`, `outputFolder` | `renderSettings`, `supportGpu=False`, `chunkSize` |
| `HoudiniRender` | `context`, `houdiniScene` | `frames`, `renderNode`, `chunkSize` |
| `KatanaRender` | `context`, `katanaScene` | `frames`, `renderNode`, `chunkSize` |
| `FFmpegRender` | `media` | `outputFileName`, `outputExtension`, `preKwargs`, `kwargs`, `context` |
| `OiioRender` | `media` | `outputFileName`, `outputExtension`, `kwargs` |
| `Encoder` | `media` | `outputFileName`, `audio`, `audioOffset`, `codec`, `codecExtraParameters`, `timecode`, `kwargs`, `context` |

**Publishing and ShotGrid**

| Node | Inputs | Main parameters |
|---|---|---|
| `Fetch`, `Find` | `context`, `flowTokens` | `flowName=HDA`, `version=latest` (`Find`: `mode`, `status`) |
| `Prepare`, `Publish` | `context`, `releaseItems`, `flowTokens`, `dependencies`, `metadata` | `description`, `flowName=HDA` (`Publish`: `omitOnReverse`) |
| `PublishedFilePath` | `publishedFile` | `mimeType`, `pattern`, `index` |
| `PublishedFileFromString` | `publishedFileStr` | |
| `FrameRangeInfo` | `context` | `start`, `end`, `preroll`, `postroll`, `substep`, ... |
| `ShotgunVersionCreate` | `sourceMedia`, `movieMedia` | `code`, `category`, `description`, `layer`, `project`, `entity`, `department`, `status`, `step`, ... |
| `ShotgunVersionUpdate` | `sourceMedia`, `movieMedia` | `destination`, `versionId`, `proxyMedia`, `layer`, `department`, `status` |
| `ShotgunCreateNote` | `sgVersion`, `context` | `subject`, `content`, `noteType='Internal'` |
| `ShotgunElement`, `ShotgunPath`, `ShotgunPlatePath`, `ShotgunNextVersionNumber`, `ShotgunThumbnailUpload`, `ShotgunCopy` | | see the class |

Also registered, by their libraries: Maya caching (`MayaCacheFromVersion`, `MayaCacheFromWorkfile`), plate and offline
(`PlatePublish`, `Offline`, `DailySourceCopy`, `Timeline`), slate and burn-ins (`NukeSlate`, `NukeBurnins`,
`NukeOCIOColorspace`, `NukeCutCreation`), QC render (`BuildHoudiniSceneForQc`, `BuildKatanaSceneForQc`), render
prepare and publish (`HoudiniRenderPrepare`, `KatanaRenderPrepare`, `KatanaRenderCompound`, `KatanaMultipartRender`,
`NukeEmbedded`, `PostRenderPublish`).

## Appendix B: a node script, and the script that lists the nodes

### B.1 A node script (Python 2.7 and 3, standard library only)

This is the script of the `hello_graph` used for the tests above [run in `raa` and `bri3`]:

```python
"""Say hello: the smallest useful node script (Python 2.7 and 3, standard library only)."""
from __future__ import print_function

import sys

PLACEHOLDER = "REQUIRED"      # the graph's default for what dispatchGraph requires; runGraphPy does not check it


def execute(processInput, processArguments=None):
    data = dict(processInput)
    message = ("%s" % (data.get("message"),)).strip()
    if not message or message == PLACEHOLDER:
        raise ValueError("No message: pass --message <text>.")
    dry_run = bool(data.get("dryRun"))
    print("[hello_graph] message %r, dry run %s (python %s)" % (message, dry_run, sys.version.split()[0]))
    sys.stdout.flush()
    if dry_run:
        return {"dry_run": True, "message": message}
    # ... the real work: an HTTP call with urllib, a file write, ...
    return {"dry_run": False, "message": message}
```

`graphs/comfyfarm_trigger/resources/comfyfarm_trigger.py` is a complete real one: dict options that accept a literal
or JSON, a dry run, errors that say what to do, no imports beyond the standard library.

### B.2 List the nodes of a show (run it through the launcher, 12)

```python
from __future__ import print_function
from rdo_graph_core import editor

for c in sorted(editor.__availableTasks__, key=lambda c: (c.__module__, c.__name__)):
    defaults = c.defaults or {}
    print("%s | in=%s | par=%s" % (c.__name__, ",".join(c.inputs),
                                   ",".join("%s=%r" % kv for kv in defaults.items())))
```
