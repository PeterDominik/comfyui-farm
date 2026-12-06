# 0255. The Houdini node's submit checks where Publish when done goes

Date: 2026-12-06. Status: accepted.

## Context

With Publish when done ticked, the farm checks the publish (the step, the template, the show's folder on
disk and its entity in ShotGrid) when the graph's job asks for the job, `POST /api/v1/jobs`. That job runs
after the renders and the slapcomp. On 5 December a publish to a name ShotGrid didn't have was refused only
there, after the slapcomp had rendered, and Tractor ran the refused task once more on another blade.

The node's own check runs as Tractor submits (decision 0231): the farm reads the form and writes the
node's options, and what it refuses stops the submit. It never saw the destination: with Publish to the
node's Context ticked (decision 0246), the options name no show and no entity, and the graph takes them
from dispatchGraph's context when it runs.

## Decision

- The node sends its Context with the form, `context: {show, shot}` on `POST /api/v1/automates/dispatch`:
  the project and the entity (its shot, asset or sequence) as the pipeline reads the node's Context rows,
  which is what dispatchGraph hands the graph. Sent only with Publish when done ticked, and only when the
  pipeline can read it.
- The farm works out the destination as the graph's `_publish_request` does: the Context, with the
  publish fields over it, a show and a kind only with a name. It checks that with the same
  `Publisher.check` that `POST /api/v1/jobs` runs. What it refuses is a problem of the node's
  (`publish.destination`), which stops the submit with the node's message, before anything renders.
- ShotGrid away refuses nothing (decision 0239), as at the job. Without a destination (no pipeline, a
  Context with no entity) nothing more is checked than before: the graph's job says what's missing.
- The options the farm writes don't change: the Context still goes to the graph through dispatchGraph.

## Consequences

- A wrong destination stops the submit with "Publish when done goes to X of show (the node's Context),
  and the farm would refuse it: ..." in the Tractor node's Errors, and on the node's Check button.
- Each submit and Check asks ShotGrid about the entity, as a publish asks; a shot is found in the show's
  cached list, an asset takes a query.
- The graph's job still checks it. ShotGrid can change between the submit and the job.
- A node checked before this, with the farm away at its next submit, is refused once as "changed since
  the farm last wrote its options", since what it asks now includes its Context.
