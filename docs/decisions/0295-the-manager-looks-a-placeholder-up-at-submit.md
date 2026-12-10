# 0295. The manager looks a placeholder up at submit

Date: 2026-12-10. Status: accepted.

## Context

Every input of every workflow can be A placeholder, in the Nuke panel and on the dashboard too (Peter, 8 and 9
December; the A3 boards, approved 10 December). Houdini's node is looked up by its graph job when its Tractor task
starts (decision 0230), and an Automate will be by the trigger graph. A job from the Nuke panel or the dashboard has
no graph job: Peter chose (9 December) that these are looked up at submit, by the manager, "through the pipeline
shell it already uses for dispatchGraph", and that the form shows what was found before Submit is pressed.

The lookup needs the pipeline's own packages (`rdo_context`, `rdo_publish_pipeline`), which live in the studio's rez
environment, not in the farm's Python. The manager already runs pipeline tools that way: dispatchGraph to publish,
`tools/sg_ami.py` for ShotGrid's menu, `tools/sg_daiquiri.py` for Automates, each in a clean login shell with the
show's context. The resolver is one file the graphs copy (decision 0292).

Flattening a USD over an Alembic takes usdcat minutes on big caches (decision 0289): not something to do while a
request waits. Peter's plan puts it in a prep graph on Tractor (B3); until then the design says such an input is
refused from Nuke and the dashboard.

## Decision

- **An input whose value starts with `publish:` is a placeholder**, in the words the Houdini node writes. Only an
  input (a param that takes images or a file) is read so: a prompt that starts with the same word is text. The
  manager looks it up as it plans the job, for a submit and for `POST /api/v1/plan`, and the job's param becomes the
  files it names. A retry reads the same version.
- **The job keeps what was read** in `published_inputs` (decision 0235), with the placeholder's words, and the plan's
  summary says it (`placeholders`). For an input the farm looked up, its own word wins over a client's.
- **The lookup is the resolver run as a command** in the pipeline's rez environment, in a clean login shell
  (`publish.lookup.shell`, `.command`): `rez env rdo_publish_pipeline -- python comfyfarm/publish/resolver.py
  --reference .. --kind .. --on .. --no-flatten`, with the show's context. It answers on its last line,
  `COMFYFARM_RESOLVED {json}`: the files and the version, or why not. Every value is shell-quoted, and the manager
  refuses before any shell starts a reference it can't read, a value that isn't a plain name, number or range, and
  `version=job` (the Houdini node's).
- **`--on` names where the artist changes it** ("Change Version on the input's placeholder"), and drops "wire the
  node after that job", which only a graph job can do. The Houdini graph's messages stay as they were.
- **`--no-flatten`: the manager makes no USD of an Alembic.** Such a publish is refused, saying a job from Houdini or
  an Automate makes it; one already made, `ai_preprocess/<name>.usdc` beside the version's files, is read. The prep
  graph (B3) will lift this.
- **`POST /api/v1/placeholders/lookup`** answers for one input without submitting, for the form's Reads line. What a
  lookup found is used again for `cache_seconds` (30 s): the Reads line and the submit that follows ask once, and the
  job reads what the form showed. A lookup that broke is never kept. At most `workers` (4) run at once.
- **Off until `publish.lookup.enabled`**: with it off, a placeholder is refused at submit, saying so.

## Consequences

- The Nuke panel (A5) and the dashboard (A6) send the placeholder's words as the input's value, as the Houdini node
  writes them, and show the endpoint's answer as the Reads line; the menus come from decision 0293.
- A submit with placeholders waits a few seconds per input the first time (rez resolving the environment).
- The manager's account must be able to run the pipeline's rez environment, as it does for dispatchGraph.
- An Alembic-backed cache works from Nuke and the dashboard once a Houdini job or an Automate has read it, and always
  after B3.
