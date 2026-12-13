# 0326. The panel's publish fields are the dashboard's: the outputs and Dispatch template

Date: 2026-12-13. Status: accepted.

## Context

Decisions 0321 to 0323 put the farm's own publish graph into the dashboard: Submit, the Queue, Batch Submit and
the Automate tab list each output of a publish with its tick and its name, and offer Dispatch template after it.
The panel, which is the dashboard's Submit and Queue inside Nuke and Houdini (`client/comfyfarm_panel.py`, one
file for both), still asked for a publish as it did before the graph: a show, where to, a step, a Nuke template, a
description and a dry run. In a show the graph publishes to, its Nuke template menu named a template nothing
used, every output was published under the farm's names, and no template could follow.

The board Peter agreed to on 13 December draws the panel's form: under *Publish when done*, Show, Publish to,
Step, Description and the outputs (tick, type, name, *Name…*), then Dispatch template with Graph, Step, Variant,
the template's option rows and Frame range, then Dry run; and "the panel's job list: a finished job gets Publish…,
a published one Dispatch template…, as in the dashboard's Queue."

The dashboard's rules are `comfyfarm/manager/static/publish.js`: which road a show takes, how an output's name is
joined, what the request says of the outputs, which template a form starts on, which of a template's options are
sent, the Frame range menu, what a form may not send and the sentence that says why. The panel is Python and Qt.
It can't run that file, and it never imports the farm's package.

## Decision

**The rules are written a second time, in Python, and a test holds the two together.**
`client/comfyfarm_publish.py` has each function of `publish.js`'s first part (the part that touches no page) under
its own name. `tests/test_panel_publish.py` runs both on the same cases, `publish.js` in node, and compares what
each returns; a function added to `publish.js` without its twin fails it. Change the two together.

**The Dispatch template block's state is plain Python too**: `comfyfarm_publish.Dispatch` holds what the pipeline
said of the entity's templates, the pick (from the menus, or typed where there are none), the template's own
options and what the artist changed of them, the frame range, and it says the block's lines and what the request
asks. It is what the browser keeps for a form, so the panel says what the dashboard says, and it is tested where
there is no Qt. The Qt classes only draw it: `OutputsTable` and `DispatchFields`, used by `PublishFields`.

**The form follows the show**, as the dashboard's does. Where the graph publishes: no Nuke template; the outputs,
each with a tick, the type it is published as and its name, which follows Step, and *Name…* for the name's other
tokens; what the graph can't publish, with why. In any other show the form is the one it was. A line above the
fields says which road it is.

**Dispatch template is a second tick, off, greyed until *Publish when done* is ticked.** On Submit it stays in
sight under the folded publish fields, with why it can't be set yet, so an artist sees there is one. Ticked, it
asks the farm for the templates the shot or asset can reach (`GET /api/v1/publish/dispatch-templates`), in the
background; the answer is kept for the session and ↻ asks again. Step and Variant are menus of it, each variant
marked as Batchquiri marks it; where the farm isn't asking the pipeline, the lookup fails or there is no entity
yet, they are typed. A template's options are asked once it is picked. On the Queue's *Publish…* the block
starts on what the job was asked to dispatch when it was submitted, unticked: the artist has seen the result now,
and decides again.

**A job the graph has published gets *Dispatch template…*** in the Queue's menu (*Dispatch another template…*
once one was sent): the same block alone, for the publish's own shot or asset, sent with
`POST /api/v1/publishes/{id}/dispatch-template`.

**The template dispatched last is where the next form starts**, kept in the panel's own settings as the browser
keeps it in its storage. The two don't share it.

**One *Dry run* tick after both blocks**, with what it means on this road in a line under it.

The client has what the panel calls: `publish(…, outputs=, dispatch_template=)`, `dispatch_templates(show, shot,
…)` and `dispatch_template(publish_id, ask)`.

Where the panel's fields differ from the page's: Graph is a menu, not two buttons; an option changed from its
published value has its name in another colour, and the heading counts them; a form that can't be sent says why
in the panel's message line.

## Consequences

- An artist in Nuke or Houdini leaves an output out, names one, and has a template follow the publish, at submit
  or once the job is seen, without the dashboard.
- There are two copies of the rules. Where node is installed, as on GitHub's runners, a change to one alone fails
  the tests; where it isn't, that test is skipped.
- CI has no PySide: the fields are tested in an offscreen PySide6 where one is installed, and skipped in CI. The
  block's state and what the panel asks the farm are tested everywhere.
- Not yet tried inside Nuke or Houdini, with PySide2 (Nuke 13 to 15) or on Rodeo's network against the real
  lookup.
- The AI Farm node in Nuke (its Publish knobs) and the Houdini node still publish every output under the farm's
  names and offer no template, until their own pull requests.
