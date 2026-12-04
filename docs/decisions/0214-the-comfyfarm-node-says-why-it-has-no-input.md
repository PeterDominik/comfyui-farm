# 0214. The ComfyFarm node says why it has no input

Date: 2026-12-04. Status: accepted.

## Context

Houdini's ComfyFarm node (decision 0092) works out its input when Tractor submits it, with a
Python expression on its `input` row. When the expression failed, the node submitted anyway:
Tractor's submit read the row as empty and passed `--input` with no value. In Peter's first
test from Houdini, runGraph then refused the whole command line ("Invalid parameters list"),
and nothing in the log said why the input was empty.

## Decision

The row's expression never fails. It imports the client, or gives `error:` and "the client is
not loaded in this Houdini". The client's `input_row` gives the input, or `error:` and the
reason: the artist's message for a known case (an empty path, no render above it), or the
node and the exception for anything else. The reason is kept to plain ASCII without the
characters the graph refuses.

The graph's script refuses an input that starts with `error:`, with a ValueError that carries
the reason. So the job fails as before, but its Tractor log says why.

The node can't stop the submit itself: tractorSubmit runs a dispatch node's own checks only
for its other node types.

## Consequences

- A node with no input still makes a Tractor job, which fails at once with the reason.
- Nodes made before this keep the old expression until they are made again.
