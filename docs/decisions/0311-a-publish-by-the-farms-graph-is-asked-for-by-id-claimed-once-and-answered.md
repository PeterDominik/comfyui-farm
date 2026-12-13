# 0311. A publish by the farm's graph is asked for by id, claimed once, and answered

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 is the design: the farm publishes each output of a job itself, through one graph on Tractor, and
learns what each became. This record is how its first step is built: a job's pictures (an image or a sequence),
published as `render.ai` with a Nuke workfile, in the shows that `publish.graph` names.

What shaped it, from `docs/rodeo-publish-pipeline.md`:

- A publish that fails part of the way leaves a `void` entry in ShotGrid and uses up a version number. Nothing of the
  pipeline's publish was run before this step, and `validate()` was only read.
- Tractor can run a task a second time. A publish must never be made twice.
- `dispatchGraph` casts a parameter by its Data node's default; a job's record does not fit a command line, and the
  manager already keeps everything about the job.
- Until API keys exist the manager trusts whoever calls it (CLAUDE.md, Identity), so no endpoint may run what it is
  handed.

## Decision

**Which publishes.** `publish.graph` in the manager's `config.yaml`: `enabled` (off), `shows` and `workflows` (empty:
all). A publish to a show and of a workflow named there takes the graph's road, at submit (*Publish when done*) and
on a finished job alike; every other publish is staged with its Nuke template as before, and nothing of that road
changes. On the graph's road no template is needed or used, whatever the request names.

**A dry run first.** `publish.graph.dry_run` is true by default: the graph runs on a blade, checks every file, builds
the pipeline's context, prepares and validates each publish under its real name, and registers nothing. A show's
first publishes are dry runs until an admin sets it false. `publish.dry_run` and a request's `dry_run` mean the same
on this road. It is not `dispatchGraph --dry-run`, which never reaches a blade and so checks nothing of a publish.

**The manager works out everything, once, when the publish is asked for** (`comfyfarm/publish/work.py`), and keeps it
on the publish's row as `work`: where it goes (the project, and a shot with its sequence, an asset or a sequence),
the description, each output (its flow, the tokens of its name, its filename template, its frames at studio paths),
the job's record as metadata, and the workfile's text. What the graph publishes is what the artist saw when asking.

- The name: `{step}.{variant}.{name}`, the publish's step, `publish.graph.variant` (`main`) and `publish.graph.name`
  (`{tag}`, the workflow's tag). A request may give `tokens` (`variant`, `name`) over them; each is checked to be
  letters, digits, `_` and `-`, as a dot would split the name. `render.ai` is not in `docs/rodeo-publish-flows.md`
  (flow configs 11.7.0), so its tokens are in `work.py` beside `render`'s.
- A shot's sequence: the job's own when the publish goes to the job's shot, else ShotGrid's, else the name before the
  last `_`, with a note. The context is built in the graph's script (`rdo_context.Shot(project, sequence, shot)`, as
  the placeholder's resolver builds one, which is proven on Rodeo's network), not by `dispatchGraph --entities`:
  one command then serves a shot, an asset and a sequence.
- The workfile (`comfyfarm/publish/workfile.py`) is a Nuke script written as text by the manager: a Read per picture
  the job read, a Read of the result, and one plain node that carries the job's record (workflow, every parameter,
  each input, the provenance file) as base64 of its JSON. Base64 because a `.nk` is Tcl, where a prompt's brackets
  and dollars would run. A plain node, not the farm's own, so the script opens in a Nuke without the client;
  the client building the real AI Farm node from the record when the script is opened is a later step.

**The graph is dispatched with the publish's id alone** (`graphs/comfyfarm_publish`, one parameter `--publish`, one
task). Its script asks the farm for `work` (`GET /api/v1/publishes/{id}/work`) and answers on the same path.

**The script checks, then claims, then publishes.**

1. Every frame is there and not empty, before the pipeline is asked anything.
2. The workfile and each output are prepared with the pipeline's publish manager (`manager.prepare`,
   `FileToPublish.addFile(path, template, tokens={frame, ext})` so the published names follow the flow's template,
   metadata, the workfile as the dependency `workfile`, a description), and each is validated.
3. A dry run stops there and says what it would publish.
4. Else it tells the farm it is about to publish (`POST {"stage": "publishing"}`). The farm moves the row from
   `dispatched` to `publishing` in one guarded update and says yes once: a task Tractor runs again, or a second
   task, is told no and registers nothing.
5. It publishes the workfile, then each output with the published workfile as its dependency. Under `render.ai`,
   which needs none, a workfile that can't be published is a note and the output is published without it; under a
   flow that needs one (`render`) it is a failure.
6. It says how it went: `POST {ok, published: [{output, type, name, version, path, files}], why, notes}`. What was
   published before a failure is said too.

The frames are published through symbolic links in a temporary folder of the task's own, as the pipeline's
`ingest_unreal` does: the pipeline copies what a link points at, and whatever cleans up after a failed graph finds
links. That folder is the only thing the script removes.

**A publish's states on this road:** `queued`, `dispatching`, `dispatched` (its Tractor job), `publishing`, then
`published` (each output's type, name, version and path, on the row as `published`), `dry_run` or `failed`. A graph
that says nothing in `publish.graph.wait_minutes` (120) is failed, saying whether it had started publishing. A
manager that restarts fails what it left `queued` or `dispatching`. An answer for a publish that is over changes
nothing. The retention sweeper keeps a job's files while one of its publishes is `publishing`.

**The two endpoints record and run nothing.** The answer is kept as text and numbers, cut to size; anything else in
it is dropped. Without API keys anyone who knows a publish's id could say it was published: that changes what the
farm shows, never what the pipeline registered, as with the prep graph's answer (decision 0304).

**Every call to the pipeline is in one class** of the script (`Pipeline`), and the script is standard library only,
Python 2.7 as well as 3, with no copy of the farm's code beside it. The format of `work` has a version both sides
check: a graph folder in the bank older than the manager says to copy it again.

## Consequences

- The forms are unchanged in this step: they still offer a Nuke template where the graph publishes. The
  dashboard's forms say in a line that it isn't used there and what the frames are published as; the Nuke and
  Houdini panels' forms don't say it yet. The dashboard's job details, the panels' Queue and the client's CLI show
  the new states and what was published. The forms' own Publish and Presentation options are step 5 of the plan,
  after boards.
- A workflow with no Nuke template can be published where the graph publishes. Where it doesn't, it is refused with
  the same message as before, now at the check and not in the options.
- Deploying: copy the whole `graphs/comfyfarm_publish` folder to the bank, update and restart the manager, then
  `publish.graph.enabled: true` with `shows: [rnd]`. First a dry run; then `dry_run: false` and one real publish.
  The links stay until a real publish has failed on a test show and the farm's own frames were seen to be still
  there.
- Not proven until those runs: `validate()`, a real `manager.publish` of a `render.ai` and a `workfile`, the size of
  metadata ShotGrid takes (the record is cut to 16,000 characters, its parameters left to the provenance file past
  that), and the Tractor task's Python being able to import the pipeline as `dispatchGraph` starts it.
- Not in this step: geometry, cameras and caches (step 2), the inputs' publishes as dependencies (3), the raw daily
  (4), the forms (5), the presentation (6), and removing the Nuke staging as the way to publish (7).
- If the pipeline team would rather not have a script call the publish manager, decision 0310's fallback stands: a
  graph per publish type built from the pipeline's own Prepare and Publish nodes. The manager's half (`work`, the
  claim, the answer, the states) stays as it is.
