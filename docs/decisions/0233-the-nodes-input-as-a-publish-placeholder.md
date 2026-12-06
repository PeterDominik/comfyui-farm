# 0233. The ComfyFarm node's input as a publish placeholder

Date: 2026-12-05. Status: accepted.

## Context

Decision 0230 taught the Houdini graph to look up an input that names a publish. This is the
node's half: how an artist says which publish, and what the node checks before Tractor submits.

The design is Peter's (5 December): an input is a placeholder like the pipeline's PlaceholderRdo
in Nuke, a publish and a version rule, and not a path worked out from the nodes above. Two
questions from the same day shaped it: what happens with no wire at all, and what happens when a
render is wired into the node and into the slapcomp above it.

## Decision

- **Input: A publish** is one more choice of the node's Input. Auto stays the default: nothing
  changes for a node until it is picked.
- **The placeholder is the input, and a wire only says which jobs run first.** The graph job
  looks the version up when it starts, after the jobs the node is wired below. With no wire it
  starts at once and reads what is published. Nothing is versioned for it at submit.
- **Type and Publish are text fields with menus**, filled by the calls Houdini's own publish
  menus make (`_store.getAllPublishTypes`, `_store.getAllPublishes`) for the node's Context. Text
  fields, so a publish that doesn't exist yet (a slapcomp's first render) can be typed.
- **The entity is the node's own Context**, read as tractorSubmit reads it
  (`DispatchGraph(node).getContext()`). One context for a node: a publish of another asset or
  shot needs another node, or a path. Enough for a first version.
- **Version: Latest, Latest Approved, Manual.** The statuses each takes are the pipeline's, the
  same on the node (what Reads says) and in the graph (what the job takes).
- **Reads is the node's to write**: what the rule takes now, and that a newer version is in
  progress. It is a line for the artist; the job looks again.
- **The submit check asks ShotGrid afresh** and stops the submit only for what nothing in the
  submit could mend: a publish or a version that isn't there, with no dispatch node above that
  could make it. ShotGrid away stops nothing.
- **A render wired into the node and into a dispatch node above it is refused.** tractorSubmit
  reserves a version for each submitter that reaches a render, with no check across submitters,
  so such a render gets two versions in one submit, and with several renders merged above it can
  be rendered twice. The wire adds nothing, since the node runs after that dispatch node anyway.
  Renders beside a slapcomp (below the same merge, not above one another) are left as they are.
- **Every call to the pipeline is in one class**, `Pipeline`, loaded when a node first needs it.

## Consequences

- A node below a slapcomp reads the slapcomp's publish by name. Latest there is the version the
  slapcomp just made, unless someone publishes a newer one of the same name before the AI job
  starts. A rule that pins the version this submit makes is the next step.
- The menus ask ShotGrid once per context and type in a session (the pipeline keeps the answer).
- The node's side now depends on `rdo_context`, `rdo_houdini.nodeParmFactory._store` and
  `tractorSubmit.hda`, only when Input is A publish. None of it ran from here: the tests give the
  node a stand-in pipeline, and `Pipeline` stand-ins of those modules written from their sources.
- The double versioning is read from `tractorSubmit` and `autoPublish.batchPublish`, not seen.
  The refusal is seen: on 6 December a submit on Rodeo's network with a render wired into the node
  and into the slapcomp above it stopped with the node's message, and nothing went to Tractor.
