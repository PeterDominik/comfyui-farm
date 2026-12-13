# 0313. A publish depends on the publishes the job was made from

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 is the design of the farm's own publish graph; 0311 published a job's pictures and 0312 its geometry.
So far a publish by the graph says what it was made from only in its metadata, the job's record, which ShotGrid
keeps as text. 0310 already says what the dependencies are: the workfile; each input given as a placeholder, by the
type, name and version the job read; each input typed as a path inside `.published`, when the pipeline finds a
publish at that path. This is that step, the third.

What shaped it:

- The pipeline's dependencies are a dict of any keys, each to one published file; all of them go to ShotGrid's
  upstream published files, and the first key ending in `workfile` also fills the *Work File*
  (`docs/rodeo-publish-pipeline.md`).
- A job's record already holds what a placeholder resolved to (`published_inputs`, decision 0235): the type, the
  name, the version it read. Where that publish is, is in the placeholder's own words when the manager looked it up
  (`reference`, decision 0295) and in `where` ("show sequence shot", "show asset") when a client did (the Houdini
  graph).
- The farm's placeholder lookup already asks the pipeline for a publish by its context, type and name, then for a
  version by its number (`comfyfarm/publish/resolver.py`, proven on Rodeo's network). `PublishedFile.fromPath` finds
  a publish from any file under its version folder; it ran on an Alembic there and was not tried on a frame of a
  sequence.
- A publish that fails part of the way leaves a void entry in ShotGrid and uses up a version number.

## Decision

**Every output's publish depends on every input of the job that is itself a publish.** The frames, each USD: all of
them, under the key `input_<the input's name>`, beside the frames' `workfile`. The workfile's own publish gets none:
it is the recipe, and its Reads already name the inputs.

**The manager says which, the graph finds them.** `comfyfarm/publish/work.py` (`dependencies`) reads the job's record
and puts in the work the graph asks for:

- for an input given as a placeholder, `{key, param, context, type, name, version}`: the context from the
  placeholder's words, else from `where` (three words a shot, one the show; two an asset, unless ShotGrid knows the
  name as neither a shot nor an asset, which makes it a sequence), and the version the job read, never the rule
  (`latest` may be another version by now);
- for an input typed as a path that holds `/.published/`, `{key, param, path}`: the first frame's file of a
  sequence, and the Alembic when the farm made a USD of it for the job (decisions 0307 and 0309: the Alembic is the
  publish, the USD the farm's own file beside it);
- nothing for an input typed anywhere else, or left empty.

The graph's script looks each up before it prepares anything: a placeholder's with `manager.find(context, name=,
publishType=)` and the publish's `version(number)`, the calls the placeholder lookup makes; a path's with
`manager.PublishedFile.fromPath(path)`. The manager doesn't look them up itself: it has no pipeline, and the
placeholder lookup it can run (`publish.lookup`) is a process a lookup, to answer with files, not with the objects a
publish takes.

**A dependency that can't be found is a note, never a failed publish.** The record doesn't place the publish (an
older job without `where`), the pipeline finds no such publish or version, the path is no publish's, the lookup
raises: the publish says which input isn't linked and why, and is made without that link. When some are found it
says which: "Dependencies, the publishes the job was made from: garment (mod.prpCoat.defPart.defVariant.hi_v3)". A
dry run looks them up too and gives them to the pipeline's validation, so what a real publish would link is seen
first.

**A key never ends in `workfile`.** An input that is called so gets `_in` after its key, so ShotGrid's *Work File*
stays the Nuke script.

**`publish.graph.link_inputs`** (true): false asks the graph for none. It is the way out if the pipeline's
validation or its publish refuses a dependency in another context, which was not tried.

**Versions.** `VERSION` is 3 in `work.py` and in the script (the work gained `dependencies`, the script two calls of
the pipeline's and `rdo_context.Project`): a graph copied before this step says to copy it again.

## Consequences

- Deploy: copy the whole `graphs/comfyfarm_publish` folder to the bank again; `git pull` on the manager and restart
  it. Agents are unchanged.
- Not proven until a dry run and a publish on the `rnd` show: that the pipeline takes a published file of another
  entity (an asset's geometry under a shot's cache) as a dependency, at validation and at publish; `fromPath` on a
  frame of a published sequence; how ShotGrid shows the upstream files.
- An input typed as a path costs one `fromPath` call, and one that is no publish's a note on every publish of that
  job. If those notes turn out to be noise (a plate read from `.published` that the pipeline can't name), the path
  lookup is what to narrow.
- A job submitted before the manager kept `reference`, or by a client that sends neither it nor `where`, is
  published without its placeholders' links, and says so.
- The Nuke workfile's Reads still point at the files the job read. Pointing them at the publishes, and the
  presentation's template at the published outputs, belongs to step 6.
