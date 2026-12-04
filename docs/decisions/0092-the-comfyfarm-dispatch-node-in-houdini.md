# 0092. Houdini's ComfyFarm node is a dispatch_graph_rdo running the farm's graph

Date: 2026-12-03. Status: accepted.

## Context

Peter's ROP networks submit through Rodeo's `tractorSubmit`: Fetch ROPs, a merge, a
`dispatch_nuke_rdo` (the slapcomp, Daiquiri's `QcRenderDaiquiri`) and a `tractor_rdo`. He wants
a node between the slapcomp and Tractor that sends an AI job through the graph Daiquiri Automates
already use (`comfyfarm_trigger`), in one of two orders: renders, then the slapcomp, then the AI
job; or renders, then the slapcomp and the AI job side by side.

Reading `tractorSubmit` (Peter's `python.zip`, 3 December):

- It submits only nodes of its own types, matched by name (`SUBMITTER_NODE_TYPES`): a node of a
  new type would be skipped.
- Plain render ROPs above the dispatch nodes go first, as one render job. Each dispatch node then
  runs `dispatchGraph <graph> --afterjids [ids] <options>` (a list, no shell) and becomes its own
  Tractor job, waiting for the jobs of the submitters above it.
- `dispatch_graph_rdo` dispatches any graph, with its Graph Options rows passed as
  `--name value`, each value evaluated when it submits.

## Decision

- **The node is a `dispatch_graph_rdo`** named `comfyfarm_<workflow>`, its graph the farm's
  (`shotgrid.automate.graph`), with a ComfyFarm folder of spare parameters. Being Rodeo's own type,
  `tractorSubmit` submits it and chains it like any dispatch node, with no change on its side.
- **Where it is wired decides the order.** Selected slapcomp: the node goes between it and
  Tractor (the AI job waits for the whole slapcomp job). Selected merge, Fetch or ROP below the
  renders: the node is fed from it and joined with the slapcomp into Tractor by a merge (both
  wait only for the render job). Feeding it from a different merge than the slapcomp's would make
  Tractor submit the renders twice, so the panel wires it from the selection, not from scratch.
- **The farm writes its options** (`POST /api/v1/automates/dispatch`, with Automates on): the
  same rules and the same writer as an Automate's (`graph_options`), as rows
  (`dispatch_pairs`); a flag gets an empty value, which `dispatchGraph` ignores for a flag. The
  Houdini side never writes an option itself, and can't import the farm's package.
- **The input is a row of its own, evaluated when Tractor submits** (a Python expression,
  `comfyfarm_rop.input_value`): after a slapcomp, `latest:` and the path its Previous Renders
  shows (`image_filename`), with the frame range; below the renders, the first render ROP's frames
  (a Fetch followed); or a ROP or path picked in the ComfyFarm folder. It refuses what the farm's
  Daiquiri options refuse, and a value starting with `-`.
- "Create node" in the Houdini panel makes it, from the form's values.

## Consequences

- **The graph needs a change, on Rodeo's network** (studio-only): `versionId` optional, and an
  `input` parameter (str, default empty) given to the farm as the job's input instead of the
  Version. `latest:<path>` means: take the newest `vN` folder beside the one in the path, at the
  time the graph job runs (after the slapcomp's job), and the same `vN` in the file name. With
  neither, it fails with a message. With `--publish` and an `input`, show and shot come from the
  node's ROP context (dispatchGraph adds project and entity; Peter, 4 December), or
  `publishParams` when given. Until then the node
  is created but its dispatch fails `dispatchGraph`'s dry run (`versionId` is required).
- A slapcomp never rendered has no Previous Renders path: the node says so when it is submitted;
  the artist renders it once or picks the render's frames.
- **No version is reserved** (Peter, 4 December): the slapcomp's path can only be assumed before it
  renders, since each Daiquiri graph is independent. A slapcomp someone runs while the Houdini
  renders are going makes its own vN, and the one submitted from Houdini lands on top of it. So
  `latest:` is resolved when the graph job runs, after the slapcomp's job, rather than the path
  being fixed at submit. What it can't tell apart: another slapcomp of the same shot finishing
  between the slapcomp's job and the graph job (seconds to minutes) would be taken instead.
- The input expression needs this client installed where the scene is submitted from; opened
  without it, the submit fails on that row.
- Off where Automates are off (`shotgrid.automate.enabled`): the endpoint answers 404.
