# 0091. The panel in Houdini, through a host adapter

Date: 2026-12-03. Status: accepted.

## Context

Peter wants a Houdini client like Nuke's: first the panel, then a ROP node that sends an AI job
from a ROP network (3 December). He asked for the panel to be Nuke's, with Houdini-specific
adapters. The panel's logic (`PanelModel`) never needed Nuke; its Qt widget called Nuke in a few
places: "From selected", the file browsers, the Read node for a finished job, Nuke's console and
"Create node". PR #187 moved the panel to `client/`, beside the shared client.

## Decision

- **One panel, one adapter per DCC.** `comfyfarm_panel.load_host()` picks the adapter module of
  the DCC it runs in: `client/nuke/comfyfarm_nuke.py`, else `client/houdini/comfyfarm_houdini.py`,
  else none (a plain window, Browse… only). The adapter gives the panel its words (what loading a
  result is called), `selected_sequences`, `selection_hint`, `browse_sequence`, `browse_folder`,
  `load_result`, `log` and `create_node` (None where the DCC has no farm node yet). Nuke behaves as
  before.
- **"From selected" in Houdini** reads a render ROP's image (Mantra, Karma, USD Render, RenderMan,
  Composite, then a File COP's file), following Fetch ROPs to their source, with the ROP's frame
  range (its current frame when it renders only that; the playbar's for a COP). The frame pattern
  comes from evaluating the image parameter at two frames and finding the number that changed, so
  `$F4`, `${F4}`, `padzero()` and any other expression come out the same: `%04d`.
- **A finished job becomes a File COP** in `/img/comfyfarm` (one per map for texture jobs; the one
  already reading the frames is selected instead), and the job's menu has **Open in RV**, the way
  `dispatch_nuke_rdo` shows its previous renders: the pipeline's `FileCop2(...).openFileInRV()`
  when it can be imported, else `rv` on the PATH.
- **Installing:** `client/houdini/install_for_me.py` writes a Houdini package, `comfyfarm.json`,
  into each of the artist's Houdini preference folders. It puts `client/houdini` on HOUDINI_PATH
  (the ComfyFarm main menu, `MainMenuCommon.xml`, and the Python Panel, `python_panels/`) and the
  shared client on PYTHONPATH. Like Nuke's, it points at the bank's copy of `client/`, which the
  manager refreshes at every start.

## Consequences

- A new DCC is an adapter module and an install, not a second panel. Its tests use a stand-in
  module, like Nuke's (`tests/test_houdini.py`); the panel's Qt widget itself is only run in a DCC.
- Not decided here: the ROP node. The studio's `dispatch_graph_rdo` already dispatches a graph with name/value
options, so the plan is a ComfyFarm-configured one running `comfyfarm_trigger` with the options
from `comfyfarm/shotgrid/automate.py`; it waits on reading the `tractorSubmit` package, which
decides how a dispatch node's job waits on the ones above it.
