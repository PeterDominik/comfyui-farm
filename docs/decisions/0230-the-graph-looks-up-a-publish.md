# 0230. The Houdini graph looks up an input that names a publish

Date: 2026-12-05. Status: accepted.

## Context

Houdini's ComfyFarm node gave the graph a path. Below a slapcomp that was `latest:` and the path
its Previous Renders shows (decision 0198), and Peter's test of 4 December read the wrong
precomp: the path was of another template's render. A first plan, to find the slapcomp's daily
in ShotGrid, was dropped the next day: the daily is made by a separate job after the slapcomp,
its *PublishedFiles to Approve* is empty, a template with several Write nodes makes several
dailies, and polling ShotGrid for one does not scale.

Peter proposed that an input be a placeholder like the pipeline's PlaceholderRdo: a publish and
a version rule, resolved against published files. He chose the pipeline's own lookup over a
resolver of ours on ShotGrid (5 December). This record is the graph's half; the node's rows are
a later pull request.

## Decision

- **`--input` can be a reference to a publish**, in plain words, beside a path and `latest:`:
  `publish: project=bri3 asset=envSchool type=precomp name=env.primary.main.defPart version=latest`.
  `project`, then `asset`, or `sequence` and `shot` (a sequence or the show alone work too);
  `type` and `name` as ShotGrid has them; `version` is `latest`, `approved` or a number; `frame`
  (`first`, `middle`, `last`, a number) takes one frame for a workflow of one image; `file` picks
  among several file sequences by part of a name. Words of `key=value` keep the row free of the
  characters the graph's options refuse.
- **The type and the name, not a flow and its tokens.** The node and ShotGrid both know a publish
  by type and name, and `rdo_publish_pipeline.manager.find(context, name=, publishType=)` takes
  them as they are. It is the call Houdini's own publish menus make.
- **One lookup, when the graph job starts.** `find` returns the publish with its versions, and
  `publish.version(rule)` picks one. Nothing waits for a version and nothing polls: when the rule
  finds none, the job fails and says which versions there are.
- **Latest is the pipeline's `latestValid`**: versions in progress, omitted and deleted are left
  out. A version is registered in ShotGrid before its files are written, so this is what keeps a
  job from reading half a render. Approved is `latestApproved`. A number takes that version, and
  is refused when it is in progress or omitted.
- **The path and the range come from the published file's list of files**, grouped here into a
  sequence (`x.%04d.exr 1001-1007`), whether the pipeline lists every file or writes
  `x.1001-1007#.exr`. Sidecars (`.json`) are left out. With several things to read, the only
  image sequence wins, else the only picture or movie; otherwise the job names them and asks for
  `file=`.
- **A `--params` value that starts with `publish: project=`** is looked up the same way, for a
  workflow's other inputs. Any other text, a prompt included, is left alone.
- **Every call to the pipeline is in one class** of the script, `Pipeline`, imported only when an
  input is a publish. A job given paths imports nothing of the pipeline, on any show.

## Consequences

- The graph job comes to depend on `rdo_context` and `rdo_publish_pipeline`. Whether its
  environment has them as it is, is not known from outside Rodeo's network: when it does not, the
  job says so and names `rezPackages` in `build.py`. The first `--dryRun` on the network shows it.
  **It has them:** on 5 December the graph job looked a publish up on Rodeo's network (Tractor job
  6809492), in the environment the launcher gives a graph.
- The script still has no import beyond the standard library at load, and keeps to syntax Python
  2.7 parses; a test now checks the syntax.
- The pipeline in the tests is a stand-in written from Rodeo's sources. A change in the pipeline's
  API is a change in `Pipeline` and in that stand-in.
- A version rule that means "the version this submission makes" (below a slapcomp) is not here
  yet. It needs the node's submit check and comes with it.
