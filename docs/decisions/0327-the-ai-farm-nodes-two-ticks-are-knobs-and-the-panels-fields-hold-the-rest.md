# 0327. The AI Farm node's two ticks are knobs, and the panel's fields hold the rest

Date: 2026-12-13. Status: accepted.

## Context

Decision 0326 gave the panel in Nuke and Houdini the fields of a publish by the farm's own graph: the outputs,
each with its tick and its name, and Dispatch template after it. The AI Farm node in Nuke (decision 0051) still
had the knobs of a Nuke template's publish: Show, Publish to, Step, Nuke template, Description and Dry run. In a
show the graph publishes to, its Nuke template knob named a template nothing used, every output was published
under the farm's names, and no template could follow.

The board Peter agreed to on 13 December gives the node's Publish section what the panel has: *Publish when
done*, Show, Publish to, Step, Description, the outputs (tick, type, name, *Name…*), then Dispatch template with
Graph, Step, Variant, the template's option rows and Frame range, then Dry run. Its rule for every form: two
ticks, each off, the second greyed until the first is set.

A node's knobs are made when the node is built and saved with the script. The outputs' table has a row per output
and a name of several tokens, which differ by publish type. A template's options are the template's own: they
differ from one template to the next, and are known only once the pipeline has been asked, in the background,
about twelve seconds the first time. Knobs could follow that only by adding and removing knobs of an open node
each time a template is picked, in a script that is then saved with whichever template's knobs it had. The panel
has these fields already, in Qt, by the dashboard's rules, with tests.

## Decision

**The two ticks are knobs, and what they hold is set in the panel's own fields.** Where the farm's graph
publishes the node's show, the Publish section is: *Publish when done*; a line saying the road; Show, Publish to,
Step and Description as before, without the Nuke template; **Outputs**, the table in a line (how many are
published, under which names); the tick **Dispatch template**, with the picked template named beside it;
**Outputs and template…**; Dry run. The button opens the panel's `OutputsTable` and `DispatchFields` in a dialog
(`comfyfarm_panel.publish_more_dialog`) for the shot or asset and the Step the node has. OK keeps on the node
what the request will say, in two hidden knobs saved with the script: `cf_pub_outs`, the outputs' part, and
`cf_dsp_ask`, the template with its options and frame range.

**The node follows its show, as every form does.** Which road it is comes from what the farm said of its graph
when the knobs were built, kept in a hidden knob (`cf_pub_options`); `comfyfarm_publish.by_graph` reads it, so
changing Show changes the road at once and asks nobody. *Rebuild* asks the farm again. A workflow the graph
publishes nothing of has the knobs it always had.

**Dispatch template stays in sight, greyed until *Publish when done* is ticked.** Ticked with no template picked,
the line beside it says to pick one, and Submit and *Publish version* refuse, with why in the node's note: a tick
that would dispatch nothing is not sent. Unticked, the template stays picked, so the tick brings it back. The
dialog has the block's own tick, which is the node's: OK writes it to the knob. Where the node has no *Publish
when done*, the dialog's tick is greyed too and the node's is left as it is.

**The templates offered are the ones of the shot or asset the node names when the dialog is opened.** With none
named (the input path's), the step and the variant are typed, as on a form the farm can't ask the pipeline for.
The farm checks the template against the shot when the job is published, as for every form, so a template picked
for one shot and sent to another fails that publish's dispatch with why, and the publish itself stands.

**A version the graph has published gets *Dispatch template…***, a button beside *Publish version*: the Queue's
dialog (`comfyfarm_panel.dispatch_dialog`) for the picked version's publish. For that, a version's record now
keeps its publish's id, road, kind and frames, what it published and what became of its template. The node
follows such a publish to *published* and its template to Tractor, and its status says both.

**`comfyfarm_panel.Host`** is what the fields need of a panel where there is none: the model, and the farm's
answers delivered in the UI thread. The node makes one for the session.

Where this differs from the board: the board draws the outputs' rows and the template's menus on the node's tab.
Here the tab has the two ticks and a line for each, and the rows and menus are one click away, in the fields the
panel has. The request the node sends is the same.

## Consequences

- An artist who works from a node leaves an output out, names one and has a template follow the publish, at
  Submit or once the version is seen, without the panel's Submit tab or the dashboard.
- What a node asks travels with its script: another artist who opens it and presses Submit asks the same.
- The two dialogs need Nuke's Qt. A session without it (terminal Nuke) says so; the ticks and what the node
  holds work without.
- The road is the farm's as it was when the node was built. After a change of `publish.graph.shows`, *Rebuild*.
- The node's Outputs line lists the workflow's outputs, not what a finished version wrote: asked to publish one
  that version didn't write, the farm says so in the publish's notes and publishes the rest.
- Tested with the stand-in Nuke of `tests/test_nuke_node.py`, and the dialog in an offscreen PySide6 where one is
  installed. Not yet tried inside Nuke, where a greyed tick and the lines' colours are Nuke's to draw, or on
  Rodeo's network.
- The Houdini node still publishes every output under the farm's names and offers no template, until its own
  pull request.
