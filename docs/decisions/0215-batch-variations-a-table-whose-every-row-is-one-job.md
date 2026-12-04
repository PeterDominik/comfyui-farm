# 0215. Batch's Variations: a table whose every row is one job, and When each job is done

Date: 2026-12-04. Status: accepted.

## Context

Decision 0203 made Batch's Variations from lists of values, a row for every combination of them.
In round 5 of his feedback Peter said that with two fields varied he had no way to choose which
values run together, and asked for a table where the combinations are set row by row. He also
asked for *Publish when done* in Variations, which had left the publish columns to the fill row.
He approved both drawn on the canvas (board Variations5).

## Decision

- **One row is one job.** The table is the list of jobs to send, each with exactly the values it
  shows. *Vary* picks the fields that change from row to row; they come first in the table, in
  gold, and name each row. The input stays one, above the table, the same for every row.
- **Writing rows.** Each row's varied cells are typed in the table. *⧉* copies a row under
  itself, *×* drops it, *+ Add a row* copies the last, *Clear* starts again from one row. 64 rows
  at most, as before: more is likelier a slip than a wedge.
- **Quicker ways, all asked for.** A range or a list typed in a number cell (`1 to 8`,
  `0.5 to 2 step 0.5`, `1, 2, 3`) makes a row for each value, the rest of the row copied. Lines
  pasted into a cell, a column from a spreadsheet, make a row each, in any field. A field written
  to these ways is varied if it wasn't. *1, 2, 3 ↓* in a whole number's fill cell numbers the
  rows down the table. *Every combination* replaces the rows with every mix of the values already
  in the varied columns, the first field changing slowest: what decision 0203 did on every
  change, now done only when asked.
- **The same job twice** is shown, *same values as row N*, and not refused: running a row again
  may be meant.
- **Rows written here stay ticked** when they can't run yet (a prompt not typed), saying why: the
  artist is still writing them. The other sources still untick a row that can't run.
- **Names.** Each row and its job is named `<shot> · <variation>` from the row's own values, as
  in decision 0203; a text by its number among the different texts in the table.
- **A number cell keeps what isn't a number** rather than dropping it, so the farm's check says
  why the row can't run.
- **When each job is done**, under the workflow on every source, not only Variations: *Publish it
  to its shot*, then the step, the Nuke template, the description and *Dry run*. The step,
  template and dry run are every row's, so the table loses those columns; Publish and Description
  stay in it, so a row can differ. When the workflow can't publish, the block says why. A
  variation published with no description of its own is described by its variation
  (`seed 8 · prompt 2`), so the Versions it makes tell apart.
- **Another workflow** keeps the varied values it also has, as before.
- **Not as drawn:** *1, 2, 3 ↓* is offered for whole numbers only; picking the Variations tab
  doesn't replace another source's table until the input is given, a row is added, or a field is
  varied with an input.

## Consequences

Nothing changes on the manager: rows are checked with `POST /api/v1/plan` and sent with
`POST /api/v1/jobs` as before, and a publish request is the one the other sources send. A table
saved in the browser by decision 0203's page loses its value lists and keeps its rows.
`tests/test_batch_variations.py` holds this; the functions that write rows (`bVarSpread`,
`bVarLines`, `bVarEvery`, `bVarLabels`, `bVarSame`, `bVarCountUp`) touch no page.
