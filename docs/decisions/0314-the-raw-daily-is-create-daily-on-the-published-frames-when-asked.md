# 0314. The raw daily is create_daily on the published frames, when asked

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 is the design of the farm's own publish graph; 0311 to 0313 publish a job's pictures and geometry and
link them to what the job was made from. This is the fourth step: the raw daily, the job's pictures as they are,
shown in dailies without a precomp.

Peter (13 December): the raw daily is an option and off by default, "artist usually like to make their own
presentations"; its Version type is left empty, as most Versions are; and, of the publish and what follows it, the
artist enables each "on last generation", or selects "the finished job in queue" and sets it up once happy with the
output. Geometry has no picture, so a daily of it waits for the presentation (step 6).

What shaped it (`docs/rodeo-publish-pipeline.md`):

- The pipeline's `create_daily` graph takes `input_media`, a `Media` path (a sequence with its range, or one
  file), and a `description`, both required; it makes the ShotGrid Version and dispatches the daily's QuickTime. In
  the pipeline's own `ingest_unreal` it is given the published sequence.
- It writes into the folder it is given: a missing or empty frame is replaced by a hard link to its neighbour.
  Given published frames, that folder is inside `.published`, where the farm writes and deletes nothing.
- A PNG passes through with no colour transform; an EXR is read as Rodeo's `rdo`. Nothing sets another colourspace
  from outside.
- A publish may list a sequence's files one by one or in the pipeline's notation (`name.1001-1084#.png`).

## Decision

**A raw daily is asked for, never assumed.** A publish request may say `daily: true`; left out, there is none. It is
refused, saying why, until `publish.graph.daily.enabled`; where a Nuke template publishes (its render is the daily
there); for a publish with no pictures (geometry alone, or the frames left out); and for a publish to a sequence
while `publish.sequence_flag` isn't set. A dry run dispatches none and says so.

**It is made of the published frames, after the publish.** The graph's script tells the farm, of each frames output
it published, where the frames are (`media`, their pattern, read from the publish's own listing in either form),
their `first` and `last`, and which are `missing`: it looks at each published file once. When the graph says the
publish is done, the manager dispatches `create_daily` (`publish.graph.daily.command`, in the graph's clean login
shell) with `--input_media "<pattern> <first>-<last>"` (one picture: its file), the publish's description, its step,
what it was published to and the artist as owner. An asset gets `publish.asset_flag` and a sequence
`publish.sequence_flag` in place of `--entities`, as a publish through a Nuke template does. No Version type is
given.

The manager dispatches it, not the graph: it is one more `dispatchGraph` of a stock graph, which the manager
already does for every publish, and the presentation (step 6) is the same move after the same word from the graph.
A `DispatchGraph` node inside the farm's graph would need a second, conditional branch in a graph that is one task
on purpose.

**A hole in the published frames and there is no daily.** If a published frame is missing or empty the publish
says so, and no `create_daily` is dispatched: it would write links inside the published folder. The same when the
graph didn't say where the frames are (an older copy in the bank).

**Only inside the show's published folder.** Where the frames are is what the graph told the farm, over an API that
trusts its callers during the pilot, and `create_daily` writes into the folder it is given. So the manager
dispatches one only for a path under `publish.graph.daily.published_root` (`/rdo/shows/{show}/.published`; empty:
any path that holds `/.published/`), and says so otherwise. The path goes to the command shell-quoted, as every
value does.

**The publish and its daily are two things.** The publish stays `published` whatever becomes of its daily, which
has its own record on the publish's row (`daily`: `asked`, `queued`, `dispatching`, `dispatched` with its Tractor
job, or `failed` with why) and its own lines in the queue's details and the Publish log, with the command and
`dispatchGraph`'s output. The farm doesn't follow the daily's Tractor job, as it doesn't a template publish's.

**It can be asked for afterwards.** `POST /api/v1/publishes/{id}/daily` asks for the raw daily of a publish that is
published: the artist looked first. One daily a publish: a dispatched one is not dispatched again (publish the job
again for another), a failed one may be asked again. This is the "finished job in the queue" half of Peter's rule;
the forms' tick and button are step 5.

**A restart.** A daily the manager's stop caught queued or in the middle of its dispatch is failed at start, saying
whether it may have reached Tractor.

**Versions.** `VERSION` is 4 in `work.py` and in the script (its answer gained the frames' `media`, `first`, `last`
and `missing`): a graph copied before this step says to copy it again.

## Consequences

- Deploy: copy the whole `graphs/comfyfarm_publish` folder to the bank again; `git pull` on the manager and restart
  it (its database gains a column by itself); `publish.graph.daily.enabled: true` to offer it. Agents are unchanged.
- Until step 5 the forms don't offer it: a raw daily is asked for through the API, with the publish or after it.
- Not proven until tried on the `rnd` show: `dispatchGraph create_daily` with these arguments (`--input_media` with
  a range in one argument, `--step ai`, `--entities` and `--owner`); which form the pipeline lists a `render.ai`
  publish's frames in, and that its paths start with `/rdo/shows/<show>/.published` (else
  `published_root` is set to what they start with); that a PNG's daily looks right with no colour transform, and
  an EXR's read as `rdo`.
- The daily of an EXR output is colour-managed as Rodeo's renders are, which an AI model's EXR may not be: the
  publish type's own note is "not color managed". If it looks wrong, the presentation template is where it is
  graded, and the raw daily stays off for that workflow.
- A raw daily of geometry doesn't exist; a publish to a sequence needs the sequence flag proven first (0242).
