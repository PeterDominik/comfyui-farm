# 0290. Every input on the Houdini node is a placeholder or a path

Date: 2026-12-10. Status: accepted.

## Context

Houdini's AI Farm node (decision 0231) has one Input that can be A placeholder or A path (decisions 0233, 0237). A
workflow's other inputs were plain path fields (decision 0277): a reference image, a mask, NeDO's body cache. Peter
(8 December) asked for every input to get A placeholder / A path, geometry too, with A placeholder as Houdini's
default, and for the pipeline's Context folder to sit above the inputs, since placeholders are looked up in it.
He then asked (9 December) for each input, and the publish, to have a context of its own: Current (what the DCC
set, for Houdini the node's Context folder) or Custom (a show and an asset, a sequence or a shot), as Rodeo's
PlaceholderRdo in Nuke has it.

The graph (`graphs/comfyfarm_houdini`, decision 0230) already looks up a reference in any `--params` value, and the
farm takes one as any input's value: only the node lacked the fields. A file input's reference is read as the
input takes it (decision 0289).

## Decision

- **Each other input has its own section**, after the Input: a menu (A placeholder or A path) named after the input,
  its path (the workflow's field, `cf_p_<name>`, as before), and the Input's placeholder rows under
  `cf_x_<name>_`: Context, then Type, Publish, Version, Number, Frame (one image only), Only files named, Reads.
  Its menus and callbacks name their input, so a lookup reads the right fields.
- **Houdini's default is A placeholder**: an input the panel gave no path starts as one, with nothing picked. One
  given a path is A path. An Input that is a file (NeDO's garment) starts with nothing picked rather than the
  slapcomp's precomp, which no geometry workflow reads.
- **Each placeholder has a Context, Current or Custom.** Current is the node's Context folder, as before. Custom
  shows Show (empty: the node's), Entity (Asset, Sequence, Shot) and Name, with the farm's ShotGrid lists as menus;
  a shot's sequence comes from the same list, since the graph's reference needs both. The Input has it too
  (`cf_in_ctx`): a node made before reads as Current.
- **Another input's placeholder goes into `--params`** as its reference, written by the farm with the rest of the
  form. From the job above works there too: the submit's check (tractorSubmitValidate) notes where each input's
  publish starts and writes the rows after it, so the reference carries `after=` and, when a job above published
  the workfile, `job=`. Check writes it without `job=`; the submit adds it.
- **The submit check covers every input**: a required one that names nothing, a placeholder it can't work out, a
  path the graph refuses. Each problem names its input; the farm's own word on that field is left out.
- **The pipeline's Context folder comes first, then the AI Farm form** (Peter, 9 December: "try it and judge").
- **A node made before keeps its other inputs as plain paths**: its saved form doesn't mark them as inputs. Remade,
  it gets the sections.

## Consequences

- No farm or graph change: the manager takes a reference as any input's value, and the graph looks it up.
- Nuke's panel, the dashboard and Automate get the same rows in steps A5 to A7, after their canvas boards (A3).
- The Publish stays one field with the pipeline's menu, as the Input's was. One menu per name token of the type's
  flow, as PlaceholderRdo has them, comes with the manager's menus (A4), which the panels need too.
- The publish destination's own Current/Custom (Publish to the node's Context, decision 0246) stays as it is.
- Not run in Houdini yet: the test on Rodeo's network is a NeDO node with the garment and the body both as
  placeholders, Plan only, then a real run.
