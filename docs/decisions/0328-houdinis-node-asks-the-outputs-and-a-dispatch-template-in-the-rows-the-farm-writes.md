# 0328. Houdini's node asks the outputs and a Dispatch template in the rows the farm writes

Date: 2026-12-13. Status: accepted.

## Context

Houdini's AI Farm node (decision 0092) queues no job itself. It is a dispatch node in a ROP network: Tractor runs
the farm's graph `comfyfarm_houdini` after the renders, and that graph's job asks the farm for the job, with the
publish its `--publishParams` describe. The node is a form (decision 0231), and the farm writes the graph's
option rows from it (`POST /api/v1/automates/dispatch`), with the rules and the writer of a Daiquiri Automate.

After decisions 0321 to 0327 every other form asks what a publish by the farm's own graph can be asked: an
output left out or named, and Dispatch template after it. The Houdini node still sent a Nuke template, which the
farm ignores in a show the graph publishes to, published every output under the farm's names, and could have no
template follow. Three places refused the two asks: the node had no fields for them, the manager's dispatch
options took the publish's own keys only, and so did the graph's script.

The board Peter agreed to on 13 December gives the node the form's fields under *When it's done*. For Nuke's
node he chose, the same day, the two ticks on the node and the rows and menus in the panel's own fields, one
click away (decision 0327): a template's options differ from one template to the next and are known only once
the pipeline has answered.

## Decision

**The Houdini node is built as Nuke's.** Where the farm's graph publishes the node's destination, its Publish
section is: *Publish when done*; a line saying the road; where it publishes, Step and Description as before,
without the Nuke template; **Outputs**, the table in a line; the tick **Dispatch template**, in sight and greyed
until *Publish when done* is ticked; **Template**, the one picked; **Outputs and template…**; Dry run. The button
opens `comfyfarm_panel.publish_more_dialog`, the panel's own table and block, for the shot or asset the node
publishes to (Publish to's, else its Context) and its Step. OK keeps what the request will say in the node's
user data, which is saved with the scene: `outputs` and `dispatch`.

**The road is the destination's show**: Publish to's when it names something, else the show of the node's Context,
else the session's. Two hidden toggles hold what the rows' conditions read, since a parm's condition can read only
parms: `cf_pub_graph`, the graph publishes there, and `cf_dsp_offered`, the farm dispatches templates. The node
sets them (`pub_road`) when it is made, when the farm answers, and when one of the fields that decide the road
changes.

**The farm says what its graph offers with every answer.** `POST /api/v1/automates/dispatch` now returns
`publish_options`, the workflow's `graph`, `no_template` and `dry_run` as they are now, and `publish_road`, graph
or template. The node keeps the first in its user data. When it differs from what the node last heard (a show
added to `publish.graph.shows`, Dispatch template switched off), the node asks once more, so the rows it writes
are for the graph as it is. A Houdini node has no Rebuild; this is what keeps it in step.

**The two asks travel as an Automate's do** (decision 0323). The node sends them in `publish_params`; the manager
checks them without an entity (`Publisher.asked_of_graph`), then against the destination when the node has one
(`Publisher.check`, as before), and writes them into `--publishParams` as two dicts, with the same writer and the
same refusals for what a shell can't carry. On that road the node's Nuke template isn't written. In a show a Nuke
template publishes to, the two asks are refused with a sentence, as an Automate's are. The graph's script passes
both dicts to the farm as they are; each must be a dict.

**A tick with no template picked, and a table with nothing ticked, are said by the node's own check**, before the
farm is asked: Tractor's submit stops on them, and *Check* says them.

There is no *Dispatch template…* on the node. It holds no job: a job it queued is in the panel's Queue and the
dashboard's, where a published one has it.

## Consequences

- An artist submitting from a ROP network leaves an output out, names one, and has a published template follow
  the publish, without the panel.
- **Deploy**: the manager, the client, and the graph's folder copied to the bank
  (`graphs/comfyfarm_houdini`). A bank copy from before this refuses a job whose node asks for either:
  "publishParams has outputs". A node that asks for neither runs with the old copy.
- A node made before this keeps its fields. In a show the graph publishes to, its Nuke template is no longer
  written into its rows, where the farm ignored it already. To get the new rows, make the node again.
- The node's template is picked for the entity it publishes to when the dialog is opened; the farm checks that
  the entity has it when the job is published, as for every form.
- The dialog needs Houdini's window. hython says so; the ticks and what the node holds work without.
- Tested with the stand-in Houdini of `tests/test_houdini_rop.py`, the manager's own tests and the graph's. Not
  yet tried inside Houdini, where the hidden toggles' conditions and a Message label are Houdini's to draw, or
  on Rodeo's network.
