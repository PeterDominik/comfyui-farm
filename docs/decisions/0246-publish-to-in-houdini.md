# 0246. Publish to in Houdini: the node's Context, or an asset, sequence or shot

Date: 2026-12-06. Status: accepted.

## Context

Decision 0242 has every form say whether a publish goes to a shot, an asset or a sequence; 0245 does it
for Nuke and for the panel Houdini shares. The Houdini ComfyFarm node (an `rdo::dispatch_graph_rdo`) had
its own Show and Shot in the Publish folder, and Rodeo's Context folder at the bottom of every dispatch
node. Peter asked why the node has two contexts and whether they should be one.

They are not the same thing. The Context folder is Rodeo's: it decides the entity the job runs in, the
Input's placeholder, the Tractor job's context and dispatchGraph's `project` and `entity`. Show and
Shot only overrode where the result is published. Two faults came of that: the panel prefilled Show
from the Houdini session while an empty Shot followed the node's Context, so another project picked at
the bottom gave a show and an entity that don't belong together; and nothing on the node said the
two were related.

## Decision

- **One context by default.** A tick box, **Publish to the node's Context**, ticked on a new node: the
  result goes to the asset or shot of the Context folder, and the Show, Type and Name fields are hidden.
  The graph takes show and entity from dispatchGraph's context, as before, and the farm asks ShotGrid
  what the entity is (0241).
- **Unticked**, the node has Rodeo's Type menu (Asset, Sequence, Shot, in that order) and a Name with a
  menu of the show's entities of that type (the farm's `shotgrid/projects/{show}/entities`, kept a
  minute in the session), and Show. The name goes with its `kind`, so the farm doesn't have to ask.
- **A show and a kind go only with a name**, in the node, in the farm's check of the node's options, and
  in the graph. An empty name is the node's Context whatever else is typed. This fixes the mixed show
  above for nodes made before the tick box too, which have no such parm and otherwise keep their fields.
- **A new node starts unticked only when the panel named a destination of its own**: a name that isn't
  the session's shot or asset, or another show.
- `kind` joins the graph's publish keys (`PUBLISH_KEYS`), sent only when set. Daiquiri's
  `comfyfarm_trigger` (bank only, production) shares the farm's list of keys for Automates, and the
  Automate tab sends no kind, so it never gets one.

## Consequences

- The graph script changed: copy `graphs/comfyfarm_houdini/` to the bank. An older graph in the bank
  refuses a node that sends a kind ("publishParams has kind"); a ticked node sends none.
- A sequence still needs `publish.sequence_flag` in the manager; the node's check says so.
- The Name menu depends on the farm reaching ShotGrid; without it the field takes what is typed.
