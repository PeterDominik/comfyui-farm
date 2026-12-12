# 0304. A long EXR input is converted on Tractor before a GPU takes the job

Date: 2026-12-11. Status: accepted.

## Context

An EXR input is converted to PNG on the GPU machine that runs the job (decision 0301 keeps the frames beside the
EXRs, so the next job copies them). The farm has a few GPU machines. A shot of 200 frames is minutes of oiiotool on
one of them, while Tractor has many blades doing nothing of the sort. Peter decided on 9 December: work that needs
the pipeline or is long goes to a prep graph on Tractor, everything else straight to the GPUs; long is a conversion
over 50 frames. The design doc (track B, step B3) has the job exist from submit, show that it waits for Tractor,
and join the GPU queue when its frames are ready. Cancelling a job does not stop its Tractor job in the pilot (Peter,
9 December: on the master plan for later).

This record is B3's first half, the manager's. The graph itself (`graphs/comfyfarm_prep`) is decision 0305.

## Decision

- **A job is queued held when one of its EXR inputs has more than `convert.prep.over` frames** (50) and
  `convert.prep.enabled` and `convert.cache.enabled` are on (both off by default). Held means status `queued` with
  `jobs.waits_for = "prep"`: no machine takes it, and everything that shows a queued job (the Queue, the panels,
  Cancel) shows it, with its stage saying what it waits for. A new status would have meant a change in every place
  that lists statuses, for a job that is, to the artist, queued.
- **The manager asks the cache first, off the submit.** A submit doesn't wait for show storage. A loop
  (`manager/preps.py`) reads which of the input's frames `ai_preprocess/` keeps, as an agent would
  (`Cache.missing`). When an input has `over` frames or fewer left to convert, the job joins the queue at once: the
  second job on a plate never waits for Tractor.
- **Else it dispatches the prep graph** with `convert.prep.command` in `convert.prep.shell`, a clean login shell, as
  publishing's dispatchGraph is (`{graph} {show} {job} {user} {frames} {description}`, each quoted; `--owner` makes
  the Tractor job the artist's). The command carries the job's id only: the graph asks
  `GET /api/v1/jobs/{id}/prep` for the job's conversions, in the portable form an agent gets (show storage as
  studio paths), so it converts the same way into the same folder, and nothing long goes on a command line.
- **The graph says when it is done**: `POST /api/v1/jobs/{id}/prep` with `{ok: true, kept}`, or `{ok: false, why}`.
  Either way the job joins the queue; the GPU machine copies what is kept and converts the rest. The endpoint runs
  nothing and moves no files: the worst a wrong call does is let a job go to a GPU early (CLAUDE.md, Identity).
- **The graph converts in lanes**, each a task of its own on a blade of its own, each saying for its share
  (`lane` of `lanes` in the same call). The farm counts them: the job waits for every lane, or the first that
  fails. No lane waits for another, so the graph needs no task that gathers the others' results.
- **How a lane runs is the manager's to say**, in the answer to `GET`: the rez packages that give it Python 3 and
  oiiotool, how many oiiotool at once, and `convert.prep.repo`, where blades find the repo's `ocio/` folder (copied
  to the bank as the graphs are). Each input carries the digest of the OCIO config the cache key was made with, so a
  lane whose copy differs says so rather than keep frames no GPU job would look for. Rodeo's own names (packages,
  paths) change in `config.yaml`, not in the graph.
- **Nothing holds a job for ever.** A graph that can't be dispatched (dispatchGraph fails, or its output names no
  Tractor job), that says it failed, or that says nothing in `convert.prep.wait_minutes` (120) lets the job go, with
  a warning saying why. A dispatch the manager was stopped in the middle of lets the job go too when it starts again,
  rather than dispatch twice. The job always runs as it would have without a prep graph.
- **Each job's prep is a row** in a `preps` table: waiting, dispatching, dispatched, done, failed, skipped (the cache
  had enough) or cancelled, with the frames, the Tractor job, dispatchGraph's command and output. Job lists carry it
  as `prep`. A job cancelled while held stays cancelled; its Tractor job runs on, and what it converts is kept for
  the next job.

## Consequences

- With the graph (next pull request) a long plate is converted on blades, and the GPU machine only copies frames.
- A job held waits at least for dispatchGraph and Tractor to start the graph: a minute or so, worth it for a long
  input only, which is what `over` is for. (The first real runs measured over five minutes: decision 0306 lets the
  job race the graph instead, with `convert.prep.hold: false`.)
- Until the graph exists in the bank, turning this on dispatches nothing that works: every job goes to a GPU with a
  warning. It stays off until the graph is copied there.
- Movies, scaled stills and an Alembic-backed USD (decision 0295 refuses it from the manager) are not sent to the
  graph yet: an Alembic is the step after the graph's EXRs.
