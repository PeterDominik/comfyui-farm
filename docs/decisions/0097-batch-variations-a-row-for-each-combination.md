# 0097. Batch's Variations: one input, a row for each combination

Date: 2026-12-04. Status: accepted.

## Context

Batch Submit had two sources, a Playlist and a ShotGrid query, each making a ShotGrid Version a
row; a third, *Variations*, was shown but off ("coming soon"). In round 4 of his feedback Peter
asked for it: variations on a workflow's parameters, the wedges an artist runs on one shot (four
seeds by two prompts, say). He approved it drawn on the canvas (board Variations).

## Decision

- **One input for every row:** a Version link or a path, as on Submit, in the workflow's main
  input. A Version link shows its card (name, show, shot, frames, status) from
  `GET /api/v1/shotgrid/versions`. Changing it changes the rows not sent yet. A workflow's other
  inputs, if it has any, come from the fill row as in the other sources.
- **The fields that can vary** are the workflow's numbers, texts, choices and on/offs: not its
  inputs, not its output folder, not the publish columns (those stay the fill's, or a row's own).
- **Values:** a number takes one, several with commas, or a range (`1 to 8`, `0.5 to 2 step 0.5`),
  checked in the page against the field's type and bounds (the farm checks every row anyway);
  a range button adds one in a click, seeds 1 to 8 and any other number two steps either side of
  the fill row's value. A text takes one at a time, commas and all, since a prompt has commas. A
  choice takes the ones picked; on/off takes both at once. A field varied with no values takes
  the fill row's.
- **Rows:** every combination, the first field picked changing slowest, 64 at most: more is
  likelier a slip than a wedge, and sending over 20 asks first anyway. Making the rows again
  keeps the ones whose values didn't change as they were (their key is a hash of the fields and
  values), so a seed added after an edit or a send loses neither.
- **Names:** each row, and its job, is named `<shot> · <variation>`: a number by its value, a
  text by its number in its list (a prompt is long), a choice by its label, on or off
  (`hm151_1290 · seed 3 · prompt 2`). It's the job's `name`, which the other sources leave empty,
  so the queue's *Shot / name* column tells the jobs apart.
- **The table:** the variation in the first column, sticky, where the shot is otherwise, so it
  stays in view as the table scrolls; the input once, as *same Version* (or *same input*), no
  Version and Frames columns; the varied columns in gold, their fill cell saying *varies*; a
  varied cell outlined when it differs from its own variation's value, not the fill's. Another
  workflow makes the rows again with its fields; the fields it doesn't have are left out, not
  forgotten.
- **Kept in the browser** with the table and the log, as the other sources are. The page's
  kicker reads "One input, many settings" while Variations is shown.
- **Not as drawn:** the Version card has no picture, since the farm has none for a Version; the
  output folder is the workflow's own column, as in the other sources.

## Consequences

Nothing changes on the manager: the rows are ordinary jobs, checked with `POST /api/v1/plan` and
sent with `POST /api/v1/jobs` as the other sources' are. A workflow with no input (text to image)
still can't be batched, Variations included: Batch lists only workflows with an input to put in
the rows. `tests/test_batch_variations.py` holds this.
