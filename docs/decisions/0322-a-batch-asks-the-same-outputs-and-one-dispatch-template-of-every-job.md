# 0322. A batch asks the same outputs and one Dispatch template of every job

Date: 2026-12-13. Status: accepted.

## Context

Decision 0321 put the farm's own publish graph into the dashboard's Submit form and the Queue: each output with
its tick and its name, and Dispatch template after the publish. Batch Submit still asked for a publish as it did
before the graph: *When each job is done*, under the workflow, has a Publish tick, where the rows publish to, a
step, a Nuke template, a description and a dry run (decision 0215). A row sent from it in a show of the graph's was
published with every output under the farm's names, and no template could follow it.

The board Peter agreed to on 13 December draws the batch's block: the same two ticks, set once for the whole batch.
The outputs are one line with *Choose…*. Dispatch template is "one graph, step, variant and set of options for
every job of the batch", and "the variants offered are the ones every shot of the batch can reach, so project and
facility templates; a shot that has its own template of that name uses its own".

A batch differs from one job in two ways. Its rows may go to different shots, even different shows, so there is no
one entity whose templates to list, and no one road. And its block is redrawn whenever the table changes, where
Submit's form is drawn once.

## Decision

**The block holds the fields of decision 0321, once for the batch.** They are `publish.js`'s own, not a second
copy: the outputs, and Dispatch template with its row of Batchquiri. Every row the graph publishes sends what they
ask: `outputs` and `dispatch_template`, the same for each.

**The outputs are one line**, each output with its type, one left out struck through, and a line saying how many
are published and how many under a name of the artist's own. *Choose…* opens the table of decision 0321, with its
ticks and *Name…*, and *Done* closes it.

**A row's road is its show's.** The page knows a row's show from its ShotGrid Version, else from what the
manager's check read in a typed path, else from the playlist. A row in a show the graph publishes to names no Nuke
template and carries the fields; a row in any other show is published with the Nuke template picked in the block,
as before, and carries neither. The block shows the graph's fields when a row takes the graph's road, keeps the
Nuke template's menu while a row takes the other, and says how many rows those are and that no template is
dispatched after them.

**A typed path's row is checked twice when it needs it.** Until the manager's check has read the path the page
doesn't know its show. If the answer puts the row on the other road than the one it was checked with, it is
checked once more, with that road's request.

**The templates are asked for one entity**: the first row the graph publishes that names a shot or an asset. When
the rows go to more than one entity, only templates published on the project or the facility are offered, which
every row can reach; a shot that has a template of that name of its own gets its own, since the nearest of a name
wins (decision 0318). When every row goes to one entity, as a table of Variations does and as *Publish all of them
to one* makes them, all of that entity's templates are offered. Where none is on the project or the facility, the
step and variant are typed. Whether a row's own shot has that template is asked of the pipeline when its job is
done and about to be published (decision 0318): a job whose shot doesn't have it is not published, and its
publish says why in the Queue.

**What the fields ask is kept with the table**, in the browser, as the rest of the block is: after a reload the
outputs left out, the names and the template are as they were, and the tick is still set.

**A change to the fields checks every publishing row again**, as a change to the step does. A field that can't be
sent as it stands (a frame range that ends before it starts) is each such row's problem, in its State cell, and
the row isn't sent.

**The fields are drawn once and the rest of the block around them.** The block's own parts are redrawn in two
containers that lay their fields out as the block's own row; `publish.js`'s fields sit between them and keep what
was set. They are wired again only for another workflow's options.

For this `publish.js` takes, when a form is wired: the entity and the levels as functions, the outputs as one
line, what was asked of the outputs before, the tick set from the start, and a function to call when what the form
asks may have changed.

## Consequences

- A batch in a show of the graph's publishes what the artist ticked, under the names given, and one template
  follows every job, without the API.
- One set of options for the whole batch: they are the project's or the facility's template's. A shot whose own
  template of that name has other options is refused when its job is published, not on its row: the publish
  fails with why, and nothing of that job is published.
- `start` and `step-N` are written as numbers from each row's own entity by the manager (decision 0318), so one
  setting gives each shot its own frames.
- A batch of several shots can't pick a template that only one of its shots has, except by typing it.
- The Automate tab, the Nuke panel and the Houdini node still publish every output under the default names and
  offer no template, until their own pull requests.
- Not yet tried on Rodeo's network: a playlist's rows against the real lookup.
