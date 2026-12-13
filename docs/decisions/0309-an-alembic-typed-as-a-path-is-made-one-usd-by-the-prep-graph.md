# 0309. An Alembic typed as a path is made one USD by the prep graph

Date: 2026-12-13. Status: accepted.

## Context

Decision 0307 lets a placeholder whose publish is an Alembic, or a USD over one, be read from a form: the prep
graph's first lane makes it one USD with the pipeline's `usdcat --flatten`, into `ai_preprocess/` beside it, while
the job is held. Peter proved it on Rodeo's network on 13 December (bri3 prpLanterns, hi.B v3 cloth and structure).

A path typed straight to an `.abc` was still refused at submit (decision 0263: the farm reads neither Alembic nor
.bgeo), so an artist with the file's path in hand had to find it again as a placeholder. Peter (13 December): typed
`.abc` files go through the same step when the workflow needs USD.

A typed path differs from a placeholder in one way that matters here: it may be a file still being worked on,
exported again over the same name. A published version's files never change, so a USD made once is right for good;
a typed file's USD may be out of date.

## Decision

- **Under the same switch.** With `convert.prep.alembic` (and `convert.prep.enabled`) on, an input that reads USD
  and not Alembic, typed as a path to one `.abc` file, is no longer refused. Off, or an Alembic a frame
  (`body.%04d.abc`), it is refused with the same words as before.
- **It is made as a placeholder's is.** The plan replaces the input with `ai_preprocess/<name>.usdc` beside the
  `.abc` (the frames typed after the path stay after it), and keeps `info.flatten` {input: {from, to, show, label,
  stamped}} at the paths Linux machines see. The job is held, and the graph's first lane makes it with the
  resolver's `flatten`, as for decision 0307; what happens when it can't, and Run again, are the same.
- **The show is the one the file is in.** usdcat runs in the show's context (`set_context.sh <show>`), taken from
  the path by `paths.context_patterns`, else the job's show. A file in no show's folder, or one Tractor's Linux
  machines can't see, is refused at submit, saying to give a USD path or an Alembic in a show's folder.
- **The USD carries the Alembic's time.** The resolver's `flatten(..., stamped=True)` gives the USD the `.abc`'s
  modification time once it is whole, and reuses a USD only while the two times match (within a millisecond, as the
  conversion cache does, decision 0301). An Alembic written again since is made again, over the old USD, under the
  same name: the next job reads the new one. Placeholders keep 0307's rule (there and not empty), since a version's
  files never change. The manager asks the same question at submit, before dispatching and when the graph is done
  (`preps.unmade`), so a USD made by hand or from an older export isn't taken for it.
- **The form says so.** Before submitting, the plan's notes say "Geometry is Alembic: Tractor makes it one USD before
  the job runs, a few minutes (<path>)", or that the job reads the USD made of it before. They are not kept as the
  job's warnings.

## Consequences

- Nuke, Houdini (A path) and the dashboard all submit through the manager's plan, so a typed `.abc` works from each
  once the manager runs this, the graph folder (its resolver copy changed) is copied to the bank again, and
  `convert.prep.alembic` is on.
- The prep graph writes `ai_preprocess/` beside any typed Alembic, published or not, as the artist the Tractor job
  runs as; it never deletes there, and replaces only a USD it made itself, by renaming a whole new one over it.
- A typed `.usd` that references an Alembic is still read as it is, and opens empty on the farm: the manager doesn't
  open USD files to find out. Typing the `.abc`, or a placeholder, works.
