# 0316. Opening a published workfile builds the job's AI Farm node

Date: 2026-12-13. Status: accepted.

## Context

Decision 0310 says which workfile a publish of pictures links: "a staged Nuke file" that recreates the output,
written by the farm as text, with "an AI Farm node filled by the client on open" (Peter's second answer, 13
December). Decision 0311 built the farm's half: `comfyfarm/publish/workfile.py` writes a small script with a Read
for each picture the job read, a Read of the result, and one plain node, `AIFarm_job_<id>`, whose knob `cf_record`
carries the job's record (the workflow, every parameter as submitted, the inputs' publishes) as base64 of its JSON.
A plain node, so the script opens in a Nuke that has no client. The client's half was left to follow. This is it.

## Decision

**The client builds the node when the script is opened, and on a command.** `client/nuke/menu.py` adds
`comfyfarm_node.on_script_load` to Nuke's script-load callbacks, and *AI Farm > Build the node of a published job*
does the same by hand. `menu.py` is read only where Nuke has its windows, so a render or a terminal session builds
nothing. For each record's node in the script, the client makes the job's AI Farm node under it.

**It is the node the client always makes.** `create_node`, the one maker of an AI Farm node (the panel's *Create
node*, the Tab menu), with the workflow as the farm has it now and the record's parameters as its values. So the
node is never a second kind of node, and a workflow that changed since the job is handled as a saved setting is: a
parameter it lost is left out, one it gained takes the farm's default, and a value that no longer fits falls back
to the default.

**Each input is on the workfile's Read of it, and the path the job read stays typed.** The input arrow goes to
`AIFarm_input_<input>`, so the artist sees the picture; the path knob keeps the record's own value (the path and
its frame range), which is what a Submit sends, so a new version reads exactly what the job read.

**One node a job.** The node built carries the job's id in a hidden knob, `cf_from_job`. A script saved with its
node and opened again gets no second one; the command says which node is the job's already.

**Opening a script submits nothing and publishes nothing.** *Publish when done* is off on the node built, whatever
the job had: the record is of something published already. Submit makes a new version, a new job, as on any node.

**The record is data.** It is read as text (`getText`, never a knob's evaluated value), decoded as strict base64
and JSON, and its values are set on knobs as values. A record that doesn't decode, names no job or workflow, or
says a format newer than the client's (`RECORD_FORMAT`, the farm's `FORMAT`) is not guessed at: the client says the
node carries no record it reads, and to update the client.

**Nothing here may stop a script from opening.** The callback itself only queues a look for Nuke's main thread:
Nuke runs it with the Root's own callback, which may be before the script's other nodes are there, and the queue
is reached once the script has loaded. On opening, what was built and what couldn't be is a line in the script
editor, never a dialog; a script with no record is left alone without a word and without asking the farm;
the farm is asked in the background, and only for a workflow this session doesn't know yet; a farm that can't be
reached, a workflow it no longer has and any fault in one record are each said, and the next record still gets its
node. By hand, the same is said in a dialog.

**The client stays its own.** It never imports the farm's package: the record's names (the node's prefix, the
knob, the format, the inputs' Reads) are its own constants, and `tests/test_nuke_node.py` builds its records with
the farm's `workfile.py` and checks the names are the same.

## Consequences

- A published `render.ai` is recreated from ShotGrid in two clicks: its *Work File*, opened in Nuke, has the node
  with every setting, wired to what it read.
- The record's format is now read by a client: a change to what `workfile.py` writes that a client of today can't
  read takes a new `FORMAT`, and the client's `RECORD_FORMAT` follows in the same pull request.
- Artists get it with the client the manager copies to the bank folder at its start, after they restart Nuke. A
  Nuke without the update opens the workfile as before: Reads and a plain node.
- The node's *Result* isn't pointed at the published frames or the job's own: the job's versions belong to the
  node that submitted it. The workfile's `AIFarm_result` Read shows the result.
- Not built: the same for Houdini (geometry is published without a workfile, decision 0312).
- Not run in a real Nuke: the test stand-in plays Nuke. To prove on Rodeo's network: that the queued look runs
  once the script's nodes exist, that a node may be made from it, and `getText()` on the record's knob.
