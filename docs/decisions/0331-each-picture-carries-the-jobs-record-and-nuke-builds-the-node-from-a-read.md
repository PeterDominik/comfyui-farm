# 0331. Each picture carries the job's record, and Nuke builds the node from a Read

Date: 2026-12-14. Status: accepted.

## Context

Decision 0316 lets an artist get a published job's AI Farm node back: the workfile the farm's publish graph
publishes carries the job's record on a plain node, and opening it in a Nuke that has the client builds the node.
While testing it Peter asked for the same from the picture itself (14 December): "add the same function to pictures
via metadata, so that instead of selecting a no op node and hitting rebuild we can select the output picture and
hit rebuilt and it will rebuild same way as the noop does now". An artist has the picture in the comp already; the
workfile is one more thing to find and open.

Decision 0039 put two attributes in a texture map's EXR header, and stopped there: "Only EXRs the farm writes
itself... Frames, movies and other files are written by the runner, and the farm would have to rewrite them to stamp
them". Two things are different now. The farm's own save node writes the frames of 169 of the 170 ComfyUI
definitions, and it encodes 16-bit PNGs and float EXRs itself, so it can write a header as it likes. And the
pipeline's publish copies each file as it is (`shutil.copy2`, `docs/rodeo-publish-pipeline.md`), so what a frame
carries, its published copy carries.

## Decision

**The record is the workfile's, as text.** `publish/workfile.py`'s `record_of`, as base64 of its JSON
(`record_text`): what the node's knob `cf_record` holds. One format and one reader: the client's `read_record`
takes either. In a picture it is named `comfyfarm:record`: a PNG's `tEXt` chunk, an EXR's string attribute, beside
decision 0039's `comfyfarm:job`. Base64 keeps it ASCII whatever a prompt holds, which is all a `tEXt` chunk takes.

**Off until `provenance.pictures`.** On its own switch, not `provenance.enabled`: no provenance file is needed.
The manager makes the record as it gives the job to a machine (`Farm.picture_record`, sent as `record` in the
job's payload), so a job queued before the switch is covered and nothing is frozen into the job. It is text on the
way, so no path in it is rewritten for the machine's system. A record longer than 64,000 characters stays out:
every frame would hold it.

**Made before the run.** It names no finish time and no provenance file, which the workfile's record has. The
client reads neither to build a node.

**The farm's save node writes it as it encodes the file.** `ComfyFarmSaveImage` takes an optional input,
`comfyfarm_record`, and writes it into each 8-bit PNG (Pillow's text), 16-bit PNG and EXR (its own encoders). No
frame is written twice. The agent's ComfyUI runner fills the input at submit, on each node of the prompt whose
class that ComfyUI says takes it (`with_record`, read from `/object_info`): so a ComfyUI still running the nodes
from before the pull is handed nothing it would refuse, and no other node is touched. The job's API JSON, which the
dashboard hands out, shows it, as it shows everything else that was queued.

ComfyUI's own road for this, `extra_pnginfo`, is not used: it is where a workflow's UI graph travels, and custom
nodes read `extra_pnginfo["workflow"]` from it without checking it is there. Sending one without it could break a
workflow that works today, and nothing here can try every node pack.

**A PNG another writer made gets it once the frames are collected.** `ltx25_alpha_gen` saves with WAS Image Save,
and an outside provider's picture is downloaded as it is. After the frames are renamed, the frames handler writes
the record into each PNG that doesn't carry it (`fileio/stamp.py`): a `tEXt` chunk after the header, every other
byte where it was, the file written beside itself and swapped in with its own permissions. A frame the farm's node
wrote is only looked at (its first chunks). A frame that can't take it is a warning on the job, never a failure.
Only PNGs: an EXR's header is followed by a table of offsets into the file, so adding to it means rewriting the
table, and the EXRs the farm's jobs write are the save node's.

**A texture set's maps carry it with nothing done.** oiiotool copies a PNG's text into the EXR it writes, so a map
carries what the save node put in its PNG. A test holds that with the real oiiotool.

**Nuke reads the file, not its metadata.** Nuke shows an EXR's attributes and nothing of a PNG's text, so
`client/comfyfarm_picture.py` reads the file's own bytes, by what the file is and not what it is called: a PNG's
chunks up to its image, an EXR's first header. Standard library only, and the same wherever the client runs. Of a
sequence it reads the frame on screen where the Read has it, else its first, else its last: every frame of a job
carries the same.

**The same menu entry, by selection.** *AI Farm > Build the node of a published job*: with Read nodes selected, the
node of each one's job from its picture; with none, the script's record nodes as before. Opening a script still
looks at record nodes only. The node is `create_node`'s, as from a workfile: the workflow as the farm has it now,
every setting as submitted, `cf_from_job` so a job gets one node a script. It sits above the Read: it is what made
the picture. An input is wired to the node of the script that reads the same file, as the panel's *Create node*
does, and its path stays typed where no node does; the selected Read is never taken for an input. The files are
read and the farm asked off Nuke's main thread, and what was built or why not is one dialog.

## Consequences

- Any PNG or EXR an AI Farm job wrote after the switch, in the farm's folder or published, says how it was made:
  select its Read and the node is back with every setting.
- Anyone handed such a picture can read the job's settings in it: its prompt, its inputs' paths, the artist's
  login. The same is in the published workfile. A picture comped and written out again by Nuke does not carry it,
  so this concerns the farm's files passed on as they are.
- Not carried: JPEGs (two definitions, an outside provider's), movies, an EXR that isn't the farm's save node's,
  anything written before the switch, and a picture another program has written again. The client says so.
- The agents need the pull as well as the manager: the save node and the agent's code. An agent's ComfyUI restarts
  once for the new node, as after any change to the farm's nodes. Until then its frames carry no record and nothing
  fails.
- Four places name `comfyfarm:record` and never import each other: `fileio/stamp.py`, the save node, the client's
  `comfyfarm_picture.py`, and through it the Nuke node. `tests/test_picture_record.py` holds them together and
  reads with the client what the farm writes.
- Not tried in a real Nuke, on a GPU, or on Rodeo's network.
- Follow-ups if wanted: the same from Houdini; Reads of the job's inputs made beside the node, as the workfile has
  them; JPEGs.
