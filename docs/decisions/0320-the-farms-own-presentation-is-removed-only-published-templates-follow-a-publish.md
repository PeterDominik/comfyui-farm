# 0320. The farm's own presentation is removed: only published templates follow a publish

Date: 2026-12-13. Status: accepted.

## Context

Decision 0315 built the first form of what may follow a publish by the farm's graph: a presentation, one of the
workflow's own Nuke templates from the farm's store, staged with its output Read on the published frames and
dispatched with `publish.command`. It was built before Peter had seen the options board, off by default and
reached through the API alone.

His answers on 13 December changed what follows a publish:

- It works as Batchquiri does, and artists know it as Dispatch template (decision 0317): a template the pipeline
  has published for the shot or asset, dispatched with the pipeline's own graph and no workfile.
- To the redrawn board's point "Only published templates. The Variant menu lists workfileTemplate publishes, as
  Batchquiri does. The farm's own Nuke templates are not offered after a publish." he answered that this is
  correct.
- Templates are prepared by artists and belong to the pipeline, apart from the farm, which passes no parameter
  into them. A template finds the farm's output through its own placeholder (type `render`, step `ai`,
  decision 0319).

That left two roads to the same end: Dispatch template, which the forms will offer, and the presentation, which no
form will. The presentation was never switched on, and never ran on Rodeo's network.

## Decision

**The presentation is removed**: the config key `publish.graph.presentation`, a publish request's `presentation`,
`POST /api/v1/publishes/{id}/presentation`, the publisher's staging and dispatch of it, its lines in the
dashboard's Queue details and Publish log, and the `presentation` column of the publishes table.

**What follows a publish is Dispatch template alone** (decisions 0317 and 0318). The raw daily (decision 0314)
stays in the code, off by default, and is offered in no form: Peter called it "more of a noise rather than
feature".

**What is left behind is passed over, not refused.** `publish.graph.presentation` in a `config.yaml` and
`presentation` in a request are read as any key the farm doesn't know: ignored. No form ever sent one, so there
is nobody to tell.

**A database that has the column keeps it.** A manager that ran decision 0315's code added the column to its
database. Nothing drops it: the farm opens the database as it is and gives a publish's row without it. A new
database never gets it.

**The Nuke template road is untouched.** Where a show isn't on the farm's graph, a publish still goes through one
of the workflow's Nuke templates, staged and dispatched as before. Removing that road is the plan's step 7, once
the graph's road is proven.

## Consequences

- One thing may follow a publish in the forms, beside the publish itself: two ticks, Publish when done and
  Dispatch template (the plan's step 5).
- A workflow's own Nuke templates in the farm's store serve the template road only. An artist who wants a precomp
  of the farm's output publishes a template through the pipeline, as for Batchquiri, with a placeholder that
  reads the farm's publish.
- A publish's options no longer say `presentation` under `graph`, and a publish's record and summary no longer
  carry it.
- The check that the published frames are whole and inside the show's published folder is the raw daily's alone
  again, worded for it.
- Decision 0315 is replaced by this record. In the README's checks of the farm's publish graph the presentation's
  step is gone: Dispatch template is step 8 and the templates' lookup step 9.
- Nothing to migrate and nothing to deploy beyond the manager's update: the dashboard is the manager's own page.
