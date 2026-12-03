# 0079. The dashboard's workflow pickers: one for Submit and Batch, a search, pictures

Date: 2026-12-03. Status: accepted.

## Context

The dashboard's Submit tab picks a workflow through three menus, Provider > Task > Workflow
(decision 0054); Batch Submit still had one long list of every workflow. With more than thirty
definitions, artists asked for the same menus on Batch Submit, a way to find a workflow by
typing, and a picture of what each one does, as ComfyUI's own template browser has. The
dashboard's Nuke Publish Templates tab, meanwhile, duplicated what Nuke's ComfyFarm menu does
(templates are made and opened in Nuke) and was asked to go.

## Decision

- **One picker, two tabs.** `catalog.js`'s `catalogPicker()` draws three menus, a search and,
  on Submit, a card per workflow of the picked task. Batch Submit uses it with only the
  workflows a batch can run (`catalogOnly()`). Without the catalogue each tab keeps its plain
  list, as before.
- **The search** matches every word typed against a workflow's name, label, description, task
  and provider, any case and order; a label starting with what was typed comes first. It runs
  in the browser on the catalogue already loaded: no new endpoint.
- **A workflow's picture is a file in its folder,** `thumbnail.webp` (or `.png`, `.jpg`),
  served by `GET /api/v1/workflows/<name>/thumbnail` (`?key=` as for a job's preview, since an
  `<img>` sends no headers). The catalogue and `/api/v1/workflows` say whether one exists
  (`thumbnail: true`). It is called a thumbnail, not a preview, because a job's preview is
  already its movie.
- **Not part of what runs.** The picture is left out of a process definition's fingerprint
  (`folder_digest`), so adding or changing one never stops a machine from running the workflow.
- **The first pictures come from Comfy-Org/workflow_templates** (MIT): the template previews
  for the same models, scaled to 256 px, listed with the licence in `workflows/THUMBNAILS.md`.
  A workflow with no match there has none yet; its card is blank.
- **The Nuke Publish Templates tab is gone from the dashboard.** The API stays
  (`/api/v1/publish/templates…`: list, history, download, save, restore), as Nuke and the
  Python client use it; the README says how to restore a version through it.

## Consequences

- An unfolded traceback in the Queue now stays open while the table redraws (it is drawn
  again every second while a job runs), as the Machines tab's details already did.
- Pictures are in git: about 1.7 MB for 22 definitions. A new definition's picture should stay
  near 256 px and a few hundred KB at most.
