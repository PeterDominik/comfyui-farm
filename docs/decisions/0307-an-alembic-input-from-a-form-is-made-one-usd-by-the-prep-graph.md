# 0307. An Alembic input from a form is made one USD by the prep graph

Date: 2026-12-12. Status: accepted.

## Context

The farm's USD has no Alembic plugin. The animation department's caches are a `payload.usd` over an `.abc`, and a
pipeline cache can be an Alembic outright (decision 0289). A job from Houdini's AI Farm node or an Automate makes one
USD of it on Tractor, with the pipeline's `usdcat --flatten`, into `ai_preprocess/` beside the version's files, and
later jobs read that USD.

A placeholder from the Nuke panel or the dashboard is looked up by the manager at submit (decision 0295), which makes
no USD: minutes of usdcat don't belong in a request. Such an input was refused unless a job from Houdini had made
its USD already. Decision 0295 left it to the prep graph (track B, step B3), which runs on Tractor's blades, where
usdcat is (decisions 0304, 0305).

## Decision

- **`convert.prep.alembic`** (off by default; with `convert.prep.enabled`): such an input isn't refused. Off, it is
  refused with the same words as before.
- **The resolver says where the USD goes instead of refusing.** With `--no-flatten` (the manager's lookup), an input
  that is an Alembic, or a USD over one, whose USD isn't there yet comes back with its frames naming that USD,
  `ai_preprocess/<name>.usdc`, and `source.flatten` = {from, to, show, label, why}: what to make, from what, in which
  show's context, and the words a refusal uses. The resolver decides nothing more: the manager refuses or holds. The
  graphs' copies of the resolver are rebuilt; their behaviour doesn't change (they flatten).
- **The job reads the USD that will be made, and is held.** The plan takes the USD's path as the input (a check
  that the file is there accepts it), and keeps `info.flatten` {input: {from, to, show, label}}. The job is queued
  held for the prep graph whatever `convert.prep.hold` says (decision 0306): no GPU machine can make the USD, so
  racing it gains nothing.
- **The graph's first lane makes it.** `GET /api/v1/jobs/{id}/prep` lists `flatten`, at the studio paths the
  pipeline's lookup named. The graph's script, in lane one, loads `resources/comfyfarm_resolver.py` (a copy written
  by `graphs/comfyfarm_prep/build.py`, as the Houdini graph's) and calls its `flatten`: the same code, the same
  command, the same folder as from Houdini. The other lanes convert frames, if the job has any, and run no lane
  process when it has none.
- **A job whose USD isn't there when the graph is over fails, saying why.** The graph failed (the lane's words, such
  as usdcat's output, are in the job's error), couldn't be dispatched, said nothing in `wait_minutes`, or said it was
  done and the file isn't there. Unlike frames (decision 0304), no GPU machine can do the graph's part, so letting the
  job go would only fail it later with less to say.
- **A USD made meanwhile is read as it is.** Before dispatching, the manager looks for the USD again: another job
  may have made it since the lookup. Then nothing is sent, and the job joins the queue (or waits only for frames).
- **Run again** hands the job's `info.flatten` back to the submit, so the new job is held the same way while the USD
  still isn't there.

## Consequences

- An Alembic cache can be a placeholder from the Nuke panel and the dashboard, as from Houdini, once
  `convert.prep.alembic` is on and the graph folder (with its new `comfyfarm_resolver.py`) is copied to the bank.
- The job waits for Tractor's start (minutes, decision 0306) the first time a version is used; the next job on that
  version reads the USD at once.
- Only the first lane makes USDs, one after another: a job with several Alembic inputs makes them in turn. The other
  seven lanes still start on Tractor, as the graph has eight; for an Alembic alone that is seven short tasks.
- Movies are still not sent to the graph.
