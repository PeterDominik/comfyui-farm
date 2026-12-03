# 0084. Daiquiri Automates built and tried on the dashboard, their options written by the farm

Date: 2026-12-03. Status: accepted.

## Context

Daiquiri, Rodeo's event daemon, runs a graph when a Version changes status, as a Daiquiri
Automate in ShotGrid (CustomEntity23) says: which statuses, steps, publish type and shots it
fires for, the graph (`sg_process`) and the graph's options (`sg_options`). Peter wants artists
to make Automates that run a farm workflow on the Version (a mask of every new roto precomp, say),
from the dashboard, without typing either field: the form picks the show and when it fires,
then the workflow and its settings, the farm shows the command and lets it be tried on a
Version, and then publishes it to ShotGrid, the way the right-click menu's items are made
(decision 0067).

Daiquiri pastes `sg_options` into a shell on a pipeline blade as it is, after
`dispatchGraph <graph> --step … --description "<notice>" --versionId … --sgEventId …`, and the
Automate's name ends up in that notice. A prompt with a quote or a `;` in it would end the
command and start another one. The farm's graph reads `--params` with Python 2.7's
`ast.literal_eval` on some shows.

## Decision

- **A fifth tab, Automate,** between Batch and Queue, shown while `shotgrid.automate.enabled`
  is on in the manager's `config.yaml`; off by default. Its four steps: the show and when it
  fires (statuses, the Version's steps, publish type, whole show or some sequences, and the
  context type and publish-flow tokens under *More*), the workflow and its settings and
  whether to publish the result, *Try it on a Version*, and the name, description and publish.
  Beside them, how it will run (ShotGrid, Daiquiri, Tractor, the farm, the result), its
  ShotGrid fields as they will be written, and the command Daiquiri will run.
- **The farm writes the options, nobody types them.** `comfyfarm/shotgrid/automate.py`
  (standard library only, so a DCC's node can use it) is the one writer: `graph_options()`
  gives `--workflow <name> [--params "<dict>"] [--publish [--publishParams "<dict>"]]
  [--dryRun]`, with single-quoted Python literals inside double quotes. Any text with
  `` " ' $ ` \ ; | & < > { } ``, a line break or a tab, or anything but printable ASCII, is
  refused with what to change; the options are then split as a shell would, and refused unless
  they read back as written.
- **Only workflows a status flip can run** are offered: those with one image input named
  `input` that takes frames, nothing else required, run on the farm's own GPUs. A flip never
  spends money, so the outside providers' workflows are listed as not available, with why, as
  are texture workflows, those with `shotgrid: false`, and those the policy refuses for the show.
- **The context is written from sequences,** picked from the show's shots in ShotGrid
  (`301011_ 302065_`), or the show's name for the whole show, which the page warns about. No
  regular expression is typed. An Automate that publishes to one of the steps it fires on
  would fire on its own result: that is refused.
- **Try** reads the Version (a link or an id), says what the farm can check of Daiquiri's
  conditions (its step and its shot; the status is the flip, and the publish type is
  Daiquiri's to check), and runs the farm's dry run of the job the graph would ask for: the
  Version as `input`, the Automate's settings over it, and the publish it would ask for.
  Nothing is queued and nothing is written.
- **This pull request writes nothing to ShotGrid.** Publishing, the list of every show's farm
  Automates and copying one to another show come next, as Approved straight away (Peter,
  3 December): a new record says how.

## Consequences

The manager reads ShotGrid's steps (cached like the shows) and the Version's
`sg_pipeline_step` (`shotgrid.automate.step_field`). The farm's graph, `comfyfarm_trigger`
(in use since 8 November), already takes these options; changing them means changing it too,
at the studio. A DCC tool that writes the
same options (the Houdini node) imports `graph_options()` rather than writing its own.
`tests/test_automate.py` and `tests/test_dashboard_automate.py` hold this.
