# Plan

The agreed design and build order, as of 15 November 2026, with phase 11 revised on
23 November. The reasons are in `docs/decisions/`. Update this file in the pull request that
finishes or changes a phase.

## Where we are going

- **One manager, blind to the backend.** It stores a request (process, typed inputs,
  parameters), never a ComfyUI graph.
- **Runners behind one contract.** The agent starts a runner as its own process and talks
  to it through files: `job.json` in, `events.jsonl` and `result.json` out, a `cancel` file.
  Two runners: ComfyUI (resident, models stay warm) and process (any command in its own
  environment).
- **Process definitions** live in this repo, are reviewed, and are pinned by hash per job.
- **GPUs are scheduled, not machines.** A job claims one GPU, and VRAM is released before
  another runner uses the card.
- **Two places to run a job.** The dedicated AI pool by default; Tractor later, through a
  Daiquiri graph that starts a one-shot agent. Routing is set per process.
- **Typed artifacts** with one handler per type, kept 3 days, then deleted from disk and
  database. A small metrics row per job is kept.
- **Runner environments managed remotely.** The manager publishes reviewed releases and
  each agent installs, updates and removes them; one machine goes first.
- **Menus by provider, then task.** Every client reads Provider > Task > Workflow (ComfyUI
  Local > Masking > SAM3). Outside providers (fal.ai first) run through a gateway agent on
  the manager's machine, charged to a show and capped per show.
- **Out of scope:** LLM serving. It belongs to a separate service.

## Pilot

Three dedicated machines: Linux with an RTX 3090 (also runs the manager), Windows with an
RTX 5090 (also used for development), Linux with an A6000. Stages 1 to 3 are the pilot.
The pipeline team then reviews it; if accepted, the repo moves to Rodeo's GitHub.

## Phases

Every phase keeps Nuke to ComfyUI to publish working and ends at a gate.

| Phase | What | Done when |
|---|---|---|
| **Stage 1: open the seams** | | |
| 0 Foundations | `CLAUDE.md`, decision records, CI; `job_events` table and job timeline; JSON logs; cold and warm baseline timings | CI is green on main; a real job shows its full timeline |
| 1 Runner seam | ComfyUI code moved out of `agent/agent.py` behind a runner interface; no new behaviour | All tests pass; `agent.py` no longer imports the ComfyUI client |
| 2 Backend-blind manager | `process.yaml` (reads today's manifests too); graph built on the agent; agents report what they can run; hash pinned per job | The manager imports nothing ComfyUI-specific; the five workflows run unchanged |
| **Stage 2: a second runner, managed remotely** | | |
| 3 Process runner | GPU probe and claim; VRAM release; process runner with time limits; builder test (uv against the installers' method); environment spec and local `comfyfarm env install`; a test Python process | ComfyUI, test process, ComfyUI on one card with no out-of-memory, on Linux and Windows |
| 4 Remote environments | Releases in the bank folder; desired state in the check-in reply; environment manager in the agent; rollouts with canary, pause and rollback; today's ComfyUI sync started by the manager | An environment is installed, updated and removed on all three machines from the manager's host; a broken release stops at the canary |
| 5 Typed artifacts | Handler interface; sequence and texture set ported; movie, model and file added | A new output type needs one handler file and no core edit |
| **Stage 3: operate the pilot** | | |
| 6 Retention and provenance | `job_metrics`; `provenance.json` and EXR stamp; sweeper, dry-run first | A week of dry runs lists only farm-made folders |
| 7 Policy gates | `policy.yaml` read from the bank folder; show, licence and quota checks at `plan` | A barred show is refused with the rule named; a broken file leaves the last valid one in force |
| 8 Observability and evals | `/metrics`; GPU history; dashboard pages; alerts; a reference job per process | A changed node pack fails its eval and stops its rollout |
| **Pilot review by the pipeline team** | | |
| **Stage 4: new runners first, then scale out** | | |
| 11 New runners and providers | Eleven steps (below): the catalogue and menus; the gateway and lanes; off-site rules; the ledger and caps; the fal.ai pilot on rnd; the batch class with preemption and resume; LoRA training; Griptape; more fal.ai models; Higgsfield; ComfyUI Cloud | A fal.ai job runs from Nuke on rnd within its cap; training is preempted and resumes; Griptape needs no core change |
| 15 Machine health and cold starts | Thirteen steps (below), from the comparison with RunPod: health checks that hold a bad machine out; a time limit for ComfyUI runs; a machine-caused failure retried elsewhere; a trial before a machine takes artists' jobs; cold starts measured and placed by; model cache, VRAM and packing; logs, reliability and cost per machine | A machine that can't run jobs takes none, and a job it broke runs elsewhere, with no person involved |
| 9 Agent self-update | Agent code as a release; launcher with current and previous build | A bad agent build is replaced with no visit to the machine |
| 10 Workstation windows | Timed availability; window-fit placement; grace, then requeue; busy guard | A workstation serves overnight and holds no VRAM by 06:00 plus grace |
| **Stage 5: join the studio** | | |
| 12 Tractor target | Router; one-shot agent; Daiquiri graph with the pipeline team | Same artifacts and job record on pool and Tractor |
| 13 Identity and alerts | API keys or Rodeo login; alerts to Google Chat or Gmail | A user cannot cancel another user's job |
| 14 Lend GPUs to Tractor | Optional | A pool GPU serves Tractor overnight and returns warm |

Clients, in parallel: A1 shared client core with Nuke as one host; A1b Houdini (the panel,
decision 0091; the ComfyFarm dispatch node, 0092); A2 Maya (the panel, Import outputs, a motion as a HumanIK character, decision 0354); A3 Mari; A4 launchers (xStudio, Daiquiri Automate).
Nuke farm node (0051): a workflow as a node in the script, from the panel or the Tab menu.

## Phase 11: new runners and providers

Agreed with Peter on 23 November. Phase 11 comes next, before 9 and 10, while the pipeline
team reviews the pilot: nothing in it needs self-update or workstation windows, which pay off
when more machines or workstations join. It holds the providers plan ("AI Farm: Providers,
Catalogue and Spending Plan", P1 to P8) and the original batch class, LoRA training and
Griptape. It runs on the three pilot machines and the `rnd` project.

1. **Catalogue and menus (P1).** `providers/`, `workflows/tasks.yaml`, a definition's
   `task`, `provider`, `family` and `hidden`; `GET /api/v1/catalog?show=`; the dashboard's
   and Nuke's menus read Provider > Task > Workflow, on at once with no switch (Peter).
   Gate: the six workflows show by provider and task; nothing else changes.
2. **Gateway agent and lanes (P2).** A `gateway` target; lanes in the desk; the API runner;
   a mock fal.ai. Gate: a mock fal.ai job runs from Nuke end to end, in CI and on the
   manager's machine.
3. **Off-site policy (P3).** A `providers:` section in policy.yaml, off-site denied until a
   rule allows it; off-site jobs need a known show. Gate: a mock off-site job is refused on
   every show but the allowed one, with the rule named.
4. **Ledger and caps (P4).** Estimate at plan, reserve at submit, settle at the end; a cap
   per show for the life of the show. Gate: a job over its cap is refused before submit,
   and racing submits never overspend.
5. **fal.ai pilot (P5).** Nano Banana 2 edit on `rnd` with a $50 cap, on Peter's personal
   fal.ai account; no real request before step 4. Gate: it runs from Nuke on `rnd`, and the
   ledger matches fal.ai's billing for a week. That week overlaps steps 6 to 8.
6. **Batch class, preemption and resume.** `class: batch` sorts after interactive jobs. An
   artist's job that can't find a free GPU preempts one: its agent writes a `preempt`
   file, and the runner saves a checkpoint within 2 minutes and exits. The job is
   requeued, not counted as a failed attempt, and resumes from a resume folder beside its
   outputs. Draining a machine preempts its batch jobs too. Process jobs only; off by
   default. Gate: an artist's job preempts a batch test job, which resumes on another
   machine and finishes.
7. **LoRA training.** Python Local > Training, with [ai-toolkit](https://github.com/ostris/ai-toolkit)
   (Peter), first for Wan 2.2 A14B text-to-video. Datasets are on show storage
   (`/rdo/shows/<show>/...`), a caption `.txt` beside each image. The LoRA is a `model`
   output, copied into `/rdo/bank/comfy_farm/comfyui/models/loras` when training finishes
   so it outlives retention. Gate: an artist's job preempts training, which resumes and
   finishes.
8. **Griptape.** A spike first: one workflow run headless on a pool machine, to learn
   whether it needs Griptape Cloud or the internet. Offline, it is a process under Python
   Local; otherwise it is off-site and runs on the gateway under step 3's rules. Gate:
   Griptape is added with no change to core code. The spike (3 December, LTX alpha
   generation) found it is a Griptape Cloud call, so it is off-site: Griptape Cloud is a
   gateway provider with an adapter that speaks its proxy directly, no engine on the farm
   (decision 0086). Built in pull requests: 1, the provider, adapter and stand-in; 2, the
   clip made as good as the provider takes (decision 0087); 3, the LTX alpha definition with its price,
   licence line and policy rule, tried on a real clip (decision 0088; the first live run, 3 December, passed).
9. **More fal.ai models (P6).** `comfyfarm fal draft <endpoint>` drafts a process.yaml from
   fal.ai's schema, and each one is reviewed. Gate: a new model is one reviewed process.yaml
   in one pull request.
10. **Higgsfield and price comparison (P7).** Gate: one node switches between fal.ai and
    Higgsfield, with both estimates shown.
11. **ComfyUI Cloud (P8).** Gate: an existing graph runs on ComfyUI Cloud unchanged, charged
    to its show.

On 24 November Peter moved step 9 ahead of steps 7 and 8. On 26 November he agreed the order
for the rest:
1. step 9's last image models: GPT Image 2 and its edit, and Nano Banana 2.1;
2. a licence pass: every local definition lists its models' licences, and the policy keeps
   any model not cleared for production on `rnd`;
3. ComfyUI Local > Masking with licence-cleared models: SAM 3.1, BiRefNet-HR-matting and
   MultiMatte, CorridorKey after legal's sign-off (the project's masking licence check,
   26 November);
4. step 9's video generation;
5. ComfyUI Local > Utility with Depth Anything 3's depth (Peter, 1 December), below;
6. step 9's video editing and upscaling;
7. Depth Anything 3's 3D half, below;
8. then steps 7, 8, 10 and 11.

Depth Anything 3 ([ByteDance Seed](https://github.com/bytedance-seed/depth-anything-3), Peter,
1 December). Its nodes are in the farm's pinned ComfyUI (`comfy_extras/nodes_depth_anything_3.py`:
Load Depth Anything 3, Run, Render, to Mesh, to Point Cloud), so it needs no node pack. Only
its Apache-2.0 weights are used, the four Comfy-Org ships in `models/geometry_estimation`:
DA3-Small, DA3-Base, DA3Mono-Large and DA3Metric-Large. DA3-Large, DA3-Giant and
DA3Nested-Giant-Large (and their 1.1 versions) are CC BY-NC 4.0, non-commercial: never on the
farm, like LTX.
- Item 5, ComfyUI Local > Utility, a new task (Peter, 1 December: passes with nothing to set but
  the input, as ComfyUI's own Utility nodes). Two workflows from Peter's exports, both on
  Mono-Large, frame by frame (mono mode), `work_resolution: 1920`: the normalised depth as 16-bit
  PNGs (each frame scaled on its own, so it can shift across a shot), and the raw depth as
  float EXRs for comp to scale and grade (ZDefocus, depth fog), which ComfyFarm Save Image
  learns to write (decision 0076). #173.
- Depth in metres (Metric-Large) moves to item 7: Metric-Large's output needs the shot's focal
  length to be metres, and the 3D half solves the camera from the plate (Peter, 1 December).
- Item 7, its 3D half: multi-view mode (Small and Base only) takes a whole shot at once, for
  depth that holds across frames and a camera solved from the plate, and with it depth in
  metres; and a point cloud or mesh of a frame. These are new kinds of output (a camera Nuke can read, `.ply` or `.glb`)
  and need a look at how far a shot's frames fit on a 24 GB card. A spike first, on `rnd`.

On 6 December, with item 7's spike run on both cards (#176 to #179), Peter set what comes before
"then steps 7, 8, 10 and 11": first how the farm handles files that are not images, below; then
Depth Anything 3 finished on it, keeping all four outputs (camera, point cloud, mesh, depth in
metres); then NVIDIA's NeDO cloth solver ([zhojyu/nedo](https://github.com/zhojyu/nedo)), the
first job that takes geometry in. Steps 7, 10 and 11 follow.

Files that are not images (Peter, 6 December; decision 0263). Geometry, caches and cameras go in
and out of a job in three layers, each of use without the next: files passed through with a type
the farm checks; adapters in a runner environment that turn a file into arrays and back, with USD
as the farm's interchange format; and publishing through a Houdini graph, as images go through
Nuke's. One pull request a step:
1. **The decision.** The record, and these steps. Gate: reviewed.
2. **Inputs.** An input that `takes: geometry`, `cache`, `camera` or `file`, with the extensions
   it `accepts:`; checked when the job is planned (it is there, its extension, its size, a
   cache's frames), shown in the submit summary, and given to a process in job.json's `files`.
   Process definitions only. Gate: a process job reads a geometry file from job.json, and a
   wrong one is refused before it is queued. Built (decision 0264), with the gate in its tests;
   on the pilot it is tried with step 3's `geo_test`.
3. **The geometry kind of output.** `writes.geometry` with named outputs, each with a role
   (camera, points, mesh, cache) and an extension, one file or one a frame; named after the job,
   checked by their first bytes, with a record of what each holds (units, frames, counts) on the
   job's card. Gate: `geo_test`, a test process, takes an OBJ on the pilot and writes a point
   cloud and a mesh the dashboard lists. Built (decision 0265), with `geo_test` and its eval;
   left: its gate on a Linux and a Windows pilot machine (README, The geometry test).
4. **The `geo` environment and the output adapters.** `environments/geo` (usd-core, numpy,
   trimesh) as a release; the agent runs an adapter in it after the run, which writes USD or PLY
   in the studio's units from the arrays a process left. Gate: Houdini opens the USD at the
   right size, and the builder's test finds usd-core's wheels for the farm's Python. Built
   (decision 0269): `adapt: {from: arrays}` on an output, `comfyfarm/adapters`, and
   `geo_adapt_test` with its eval; the lock names usd-core's wheels for Python 3.12 on Linux
   and Windows. Left: its gate on a Linux and a Windows pilot machine (README, The geometry
   adapter test).
5. **Depth Anything 3's 3D half, finished.** The camera as USD beside its .nk, the point cloud
   as PLY, a frame's mesh as USD, and depth in metres: DA3-Base's shot scaled once by
   DA3Metric-Large's depth of sampled frames. Gate: Peter loads the four in Houdini and Nuke
   and they line up. Built (decision 0271): a ComfyUI graph writes the geometry kind (its node
   is given the job's folder and the studio's scene unit), three farm nodes scale the shot and
   leave the arrays, and `da3_shot_camera` writes the four in the studio's unit, with a warning
   when the scale is a guess. Tested on a made-up shot. On the pilot (7 December) it ran on a
   GPU end to end and the four load; in Nuke the depth needs DepthToPoints' *invert depth*
   (README, Parameters for `da3_shot_camera`). Left of its gate: the scale. A full-CG aerial
   shot came out about 163 times off its CG scene's size; a plate with a lidar scan is next,
   which also says whether Metric-Large's metres rule (focal length over 300) holds for
   ComfyUI's copy of the model.
   Several plates at once (Peter, 10 December; decision 0294): `da3_multi_plate`, on rnd,
   joins two to four plates of one place into the one multi-view run and gives a camera a
   plate in one world, one cloud, plate A's mesh and depth. Gate: two plates of one set come
   back with cameras where they were and one cloud. MapAnything (Meta, its Apache-2.0
   weights) stays the option for when known cameras or lidar should go in too.
6. **Publishing through a Houdini graph.** The farm's files loaded into a .hip template by
   `update_and_render_houdini`, or a graph of the farm's, which writes the publish in the
   pipeline's format (a camera and a cache as Alembic). A dry run on Rodeo's network first;
   Peter builds the templates, as he built Nuke's. Gate: a job's camera published to a shot.
   Waits for his template (7 December): steps 7 and 8 go first.
7. **Input adapters, geometry from Houdini, and NeDO.** Houdini's client exports USD; an
   adapter gives a process arrays; NeDO as a process on `rnd` (its weights are not cleared
   for production). Gate: a garment and a body cache from Houdini come back simulated. In
   pull requests of their own:
   - **Input adapters.** An input that says `adapt: {to: arrays}` is read by the farm before
     the run, in `geo`: a USD, OBJ, PLY or GLB becomes the farm's arrays, in metres and Y up
     whatever the file's unit and up axis, and job.json names them beside the file. A studio
     may have every USD read in its own unit instead (decision 0279): Houdini's USD ROP says
     1 m a unit of Rodeo's decimetre scenes, and Peter's first mesh came back ten times too
     large (7 December). Gate:
     `geo_read_test`, a test process, gives back on a Linux and a Windows pilot machine what
     it was given. Built (decision 0273), with `geo_read_test` and its eval. Left: its gate
     on the pilot (README, The geometry read test), which also says what unit Rodeo's own
     USDs state.
   - **Geometry from Houdini.** Houdini's client writes the USD for an input that takes
     geometry, a cache or a camera. Built for the panel (decision 0275): *From selected* on
     such an input exports the selected SOP, geo object, camera or LOP beside the scene, with
     Houdini's own `pxr`, and fills in the path; tested against a stand-in for `hou`, each
     file read back by the farm's reader. Left: its gate, a garment and a body cache exported
     in Houdini and sent through `geo_read_test`; and the dispatch node, which is built around
     one image input and can't carry a geometry workflow yet (its graph, the farm's rules for
     it and its form change together, in a pull request of their own).
   - **NeDO**, as a process on `rnd`. Built (decision 0276): `nedo_cloth`, under a new task,
     Simulation, takes a garment and an animated body, which the farm reads into arrays, runs
     NeDO's own entry point on them unchanged (copied into the definition; the solver pinned
     to the same commit by its environment) and gives back the garment over the body's frames
     as one USD cache with the garment's own faces and point order. Its environment, `nedo`,
     is the first for Linux alone: a Windows machine says so, and a rollout leaves it out. The
     checkpoint is a file the artist names; its licence keeps the workflow to `rnd`. Tested
     against a stand-in for NeDO's entry point: NeDO itself has not run on the farm. Left:
     the gate, on a Linux pilot machine (README, Parameters for `nedo_cloth`), which also
     says whether NeDO runs on the CUDA 13 builds of torch and Warp the environment takes
     where its authors tested CUDA 12; sewing, which the form doesn't ask for yet (pins: below).
     First run on the pilot, 8 December: Peter's cloth dropped on a sphere from Houdini's
     panel draped as it should, on a Linux 3090 with the CUDA 13 builds.
   - **The garment's hierarchy.** A garment of several meshes is simulated as one cloth and
     comes back to its own prims, in the garment file's space, so the cache layers over it in
     the stack (Peter, 8 December; decision 0282): the reader says which prim each point came
     from, NeDO is given the points alone, and the writer puts them back with the file's faces
     and `name` and `path`. Built, tested against usd-core here. Left: its gate, a layered
     garment from a Rodeo publish (`chrWednesday.hi.defVariant.cloth`) simulated and stacked
     over the model in Houdini. Passed on 8 December (Peter: the hierarchy comes back and
     layers over the original cache).
   - **NeDO's checkpoint off the form** (Peter, 8 December; decision 0283): a process's
     `models:` entry says where its weights are in the farm's weights folder,
     `<share.dir>/weights/<model>/<version>/`, the manager finds them there and the run gets
     their path.
   - **Pins** (Peter, 8 December; decision 0284): a garment point whose `pintoanimation` is 1,
     as Vellum names it, is held to the spot of the body nearest it at the first frame, through
     NeDO's own attachments, with a pin stiffness on the form. The reader carries the primvar,
     the writer puts it back with `name` and `path`, and Houdini's From selected exports it.
     Built, tested against usd-core and the stand-in for NeDO. Left: its gate, a garment
     with a pinned waistband or straps from Houdini, simulated on the pilot, the pins riding
     the body. Passed on 8 December (Peter: the pins are working).
   - **NeDO kept loaded between jobs** (Peter, 8 December: iterating on settings, each job
     starts NeDO again). The checkpoint is 462 KB; what a new job pays is Python, torch and
     Warp starting and the GPU waking up. First, measured: `launch.py` marks each part, the
     report says where the time went and the job's stages follow (`timings`). Then, if the
     start is worth it, a process kept loaded: up to a few idle minutes, freed when another
     job needs the GPU, the next job of the same definition placed on its machine.
   - **Out of GPU memory on 300 frames** (Peter, 8 December). NeDO puts the body's whole
     animation on the card (frames × points); the result goes to the machine's memory. First
     the numbers: launch.py watches the card's memory, the report keeps it, and an
     out-of-memory error keeps torch's numbers. Then, if the body's frames are what fills it,
     they stay in the machine's memory and the card gets two at a time. Next for NeDO after
     that: sewing panels together.
8. **Loading a job's outputs back.** One button in the Nuke and Houdini panels, *Import
   outputs* (Peter, 7 December), that makes the node each of a job's files needs: a Read for
   frames, a camera, a point cloud and a mesh as geometry. Built for both panels (decision
   0274; README, Nuke panel, has the table of what becomes what), against stand-ins for
   `nuke` and `hou`. Left: its gate, *Import outputs* on a `da3_shot_camera` job and on
   `geo_adapt_test` in Nuke and in Houdini, each node reading its file and the camera, the
   mesh and the depth lining up. Nuke before 17 reads no PLY, so the point cloud comes in
   there only from 17 on.

Placeholders on every input, and work moved off the GPUs (Peter, 8 and 9 December). Every input of
every workflow becomes A path or A placeholder, in Houdini, the Nuke panel, the dashboard and Automate;
a placeholder has its own context (Current, as the DCC set it, or Custom), a type and one menu per name
token of the type's flow (`docs/rodeo-publish-flows.md`). Work that needs the pipeline (lookups, Alembic
to USD) or is long (a conversion over 50 frames) moves to a prep graph on Tractor; everything else goes
straight to the GPUs, as now. Two tracks, a pull request a step:
- **A, placeholders.** A1 the Houdini graph picks a publish's files by what the input takes and flattens
  a USD that references an Alembic (decision 0289, the first to write in `ai_preprocess/`); A2 the Houdini node, every input a placeholder or a path, each with its own context (decision 0290); A3 canvas
  boards for the dashboard, the Nuke panel and Automate (approved by Peter, 10 December); A4 one resolver
  file the graphs copy (decision 0292), the menus (ShotGrid's TankPublishedFile) and the manager's lookup at submit;
  A5 the panels; A6 the dashboard; A7 Automate and its graph. A4 is built: the menus (decision 0293) and the
  lookup at submit through the pipeline shell (decision 0295); an Alembic-backed input is refused there until B3.
- **B, off the GPUs.** B1 a run frees the card before its outputs are collected (decision 0288); B2 the
  conversion cache, `ai_preprocess/` beside the files it was made from, cleared by the pipeline's purger
  (built for EXR inputs, decision 0301, `convert.cache`, off by default);
  B3 the prep graph (its manager half: a job with an EXR input over 50 frames is held while the graph converts it
  into the cache, decision 0304, `convert.prep`, off by default; the graph, `graphs/comfyfarm_prep`, eight lanes that
  run the farm's own conversion on blades, decision 0305; the first real runs showed Tractor's start takes minutes, so
  the job may race the graph instead of being held, decision 0306, `convert.prep.hold: false`; an Alembic input
  from Nuke or the dashboard is made one USD by the graph's first lane, decision 0307, `convert.prep.alembic`, and so
  is an `.abc` typed as a path, made again when it changes, decision 0309;
  movies are not sent to it yet); B4 a publish graph of the farm's for every output, in the shape of the pipeline
  team's `ingest_unreal` (the design and its steps are below; there is no post graph: a workflow writes a format
  that publishes as it is). Later: cancelling a job stops its Tractor job too.
- A5 is three pull requests: the farm reads a path's frame named first, middle or last (decision 0296); every
  input on the panel is A path or A placeholder, in Nuke and Houdini (decision 0297); Houdini's node gets a menu
  per token and a path's Frame, and the panel's Create node fills its rows (decision 0298). After Peter's test (11
  December) the panel and Nuke's node are in sections as Houdini's node: each input, Settings, Publish (decision 0302).
- A6: every input on the dashboard's Submit form is A path or A placeholder, as the A3 board draws it (decision
  0299). Batch keeps paths.
- A7: an Automate's inputs (decision 0300): each The Version that fired (inputs that take images), A placeholder
  on the Current context (the shot of the Version that fired) or a Custom one, or A path; the trigger graph reads
  them with its own copy of the resolver, and the outputs go to the shot of the Version that fired (`outputs_at`).
  Peter's test on Rodeo's network (14 December): The Version that fired runs end to end, the job submitted,
  published by the farm's graph and its template dispatched. A placeholder on a sequence couldn't be saved, since
  its menus list one shot's publishes: on the Automate tab the Type and each token are now typed or picked
  (decision 0332). A placeholder input is not yet run there.
- B4, the farm's publish graph (decision 0310; Peter confirmed the design on 13 December, after a read of the
  pipeline on his workstation, `docs/rodeo-publish-pipeline.md`): every output its own pipeline publish, of the type
  its definition names, through one graph, `graphs/comfyfarm_publish`, whose one script calls the pipeline's publish
  manager; publishing, and what follows it, each only when the artist asks, at submit or on a finished
  job. A pull request a step, each proven on the `rnd` show: 1 the graph and the manager's half for images and
  sequences (the Nuke workfile written as text, the farm told what was published), a dry run first; 2 geometry
  (NeDO's cache, DA3's camera and mesh, the point cloud written as USD); 3 dependencies on the inputs' publishes;
  4 the raw daily; 5 the forms, boards on the canvas first; 6 what follows the publish (first a presentation
  with the farm's own Nuke templates, then Dispatch template in its place); 7 the Nuke staging removed as a
  way to publish. Should the pipeline team rather the farm not call their publish manager from a script: a graph per
  publish type, as the record lays out. Step 1 is built (decision 0311, `publish.graph`, off by default and a dry
  run until said): `comfyfarm/publish/work.py` and `workfile.py`, the publisher's graph road, the two
  `/api/v1/publishes/{id}/work` endpoints and `graphs/comfyfarm_publish`, tested against a stand-in for the
  pipeline's publish manager. Not yet run on Rodeo's network: the dry run, then a real `render.ai` publish.
  Step 2 is built (decision 0312): each USD of a job's geometry its own publish of the type its role names, no
  workfile, `publish.graph.geometry` for the names, `publish: {template: false}` in the six geometry definitions,
  and a request's `outputs` to leave one out or name it. Not yet run on Rodeo's network either; a PLY point cloud
  is not published until its workflow writes USD.
  Step 3 is built (decision 0313): every publish depends on the job's inputs that are themselves publishes, a
  placeholder's by what the job read and a typed path's inside `.published` by the path, looked up by the graph;
  one it can't find is a note, `publish.graph.link_inputs: false` links none. Not yet run on Rodeo's network: a
  dependency in another entity, and `fromPath` on a frame of a sequence.
  Step 4 is built (decision 0314): a raw daily when a publish asks for one (`daily: true`,
  `publish.graph.daily.enabled`), the pipeline's `create_daily` on the published frames, dispatched by the manager
  once the graph says where they are; none for geometry, in a dry run, or over a missing published frame; asked
  afterwards with `POST /api/v1/publishes/{id}/daily`. Through the API until the forms (step 5) offer it. Not yet
  run on Rodeo's network: `dispatchGraph create_daily` with these arguments.
  Step 5's board is on the canvas for Peter (13 December): three options, each off, in every form and on a finished
  job, with a tick, a type and a name for each output. No form code before he agrees.
  Step 6 was first built as a presentation (decision 0315): one of the workflow's own Nuke templates staged with
  its output Read on the published frames. It is removed (decision 0320): Peter chose Dispatch template for what
  follows a publish, and only templates the pipeline has published are offered there.
  The workfile's other half is built too (decision 0316): the Nuke client reads the record a published workfile
  carries and builds the job's AI Farm node when the script is opened, or from *AI Farm > Build the node of a
  published job*. Not yet run in a real Nuke.
  Peter's answers to the step 5 board (13 December) changed steps 5 and 6. The raw daily leaves every form (its
  code stays, off). What follows a publish is **Dispatch template**, to work as Batchquiri does, the artists' own
  tool: a template the pipeline has published (a `workfileTemplate` publish, by step, application and variant) is
  dispatched with `update_and_render_nuke` or `update_and_render_houdini` and no workfile, and its placeholders find
  the entity's latest publishes on Tractor. The board is redrawn with two ticks, Publish when done and Dispatch
  template, and a row of Batchquiri's fields; no form code before he agrees to it.
  The dispatch is built (decision 0317, `publish.graph.dispatch_template`, off by default and a dispatchGraph
  `--dry-run` until said): `dispatch_template` in a publish's request, or `POST
  /api/v1/publishes/{id}/dispatch-template` on a published one, and again; only the flags the artist set are sent.
  Through the API until the forms offer it.
  The templates' lookup is built (decision 0318, `publish.graph.dispatch_template.find`, off by default): the farm's
  finder, `comfyfarm/publish/template_finder.py`, run in the pipeline's shell as a placeholder's lookup is, lists
  an entity's published templates with the level each comes from, a template's options and the entity's frame
  range, as Batchquiri reads them. A template the entity doesn't have is refused before a publish is made, options
  are checked against the template's own where it has published them (Houdini templates do; a Nuke template's are
  in its script, and go as asked), and `start` and `step-N` are written as numbers. `GET
  /api/v1/publish/dispatch-templates` is what the forms' menus read. The calls it makes were run on a workstation
  one by one; the finder itself has not run on Rodeo's network yet.
  A workstation's read of the two graphs, every dispatch a dry run (13 December,
  `docs/rodeo-publish-pipeline.md`), confirmed the command for a shot and an asset and changed three things: the
  options go as `--exposeParameters` (the Nuke graph has no `--contextOption`), each value between quotes; a tick
  that is off is never named (dispatchGraph switches one on by its name); and a dispatch that names no job, dry or
  real, is failed, because an entity that isn't found is no error to dispatchGraph. Peter agreed to the redrawn
  board the same day: two ticks, the Batchquiri row, only published templates (decision 0315's presentation with
  the farm's own Nuke templates is removed, decision 0320), the job's frames as the range for geometry too, and no
  parameter passed into a template. Pictures are to be published as `render` with step `ai`, which a Nuke
  placeholder loads; no loader lists `render.ai`. Not yet done on Rodeo's network: a real dispatch, and a job on
  Tractor whose template loads what the farm published.
  Pictures as `render` is built (decision 0319): `publish.graph.flow` is `render` by default, `ai.main.<name>.main`
  with the workfile that flow demands; `render.ai` stays a value of the key for a show whose stack and loaders
  have it.
  Step 5 is built for the dashboard (decision 0321): on the Submit form and on a finished job in the Queue, where
  the graph publishes, *Publish when done* lists each output with a tick, its type and its name (*Name…* opens the
  tokens), and a second tick, *Dispatch template*, greyed until the first is set, holds a row of Batchquiri whose
  Step and Variant menus and options come from the lookup; a job that is published has *Dispatch template…* of
  its own. In a show the graph doesn't publish to the form is the Nuke template's, as it was. Not yet tried on
  Rodeo's network: the forms against the real lookup.
  Batch Submit has them too (decision 0322), set once for every job of a batch under *When each job is done*: the
  outputs on one line with *Choose…*, and one Dispatch template, offered from the project's and the facility's
  templates when the rows go to different shots.
  The Automate tab has them too (decision 0323), for every job an Automate queues: the form's *Publish the
  result* holds the outputs and Dispatch template where the graph publishes to the show, the manager checks both
  as a job's, and they go into the Automate's options as two dicts of `--publishParams`, which Daiquiri's graph
  `comfyfarm_trigger` passes to the farm as they are (copy the graph's folder to the bank).
  The panel in Nuke and Houdini has them too (decision 0326): the same fields under *Publish when done* and in the
  Queue's *Publish…*, and *Dispatch template…* on a job that is published, by the dashboard's rules written again
  in Python (`client/comfyfarm_publish.py`), which a test holds to `publish.js`. Not yet tried inside Nuke or
  Houdini.
  The AI Farm node in Nuke has them too (decision 0327): the two ticks are knobs, and *Outputs and template…*
  opens the panel's own fields for what they hold, kept on the node; a version the graph has published gets
  *Dispatch template…*. Not yet tried inside Nuke.
  Houdini's node has them too (decision 0328), built as Nuke's: the manager's dispatch options check both asks
  and write them into the graph's `--publishParams`, and `comfyfarm_houdini` passes them on (copy the graph's
  folder to the bank). Not yet tried inside Houdini. Every form of step 5 is in.
  The raw daily is back in the forms as a tick (Peter, 14 December; decision 0330): **Raw daily**, under the
  outputs, shown only while `publish.graph.daily.enabled` is on, in the dashboard's Submit, *Publish…* and Batch
  Submit, the panel and Nuke's AI Farm node. Still to do: the Automate tab and Houdini's node, whose asks travel
  through a graph in the bank, and an Automate's loop check, which counts on a publish that sends no daily.
  The job's node from a picture (Peter, 14 December; decision 0331): with `provenance.pictures` on, each PNG and
  EXR a job writes carries the record the workfile's node carries, written by the farm's save node as it saves (by
  the agent into a PNG another node wrote), and its published copy with it. In Nuke, *AI Farm > Build the node of
  a published job* with the picture's Read selected builds the job's node. Not yet tried in a real Nuke or on a
  GPU. Not built: the same in Houdini, Reads of the job's inputs beside the node, JPEGs.
  Dispatch template's wait (Peter, 14 December; decision 0333): the Step menu is the farm's own list, there at
  once; the pipeline is asked for one step's templates, which bring the range and the first template's options,
  and the forms say they are fetching. An AI Farm node whose Publish to (Nuke) or Context (Houdini) names no shot
  opens *Outputs and template…* for the shot its input names. The panel's publish fields are chunks, their
  descriptions tooltips. Not yet proven on Rodeo's network: that the pipeline's `find` takes a step and a graph
  beside the publish type (the manager's log says, and every template is read when it doesn't). Not built: one
  pipeline session kept open on the manager, which would take rez's start out of every lookup.

Licences (Peter, 26 November). Rodeo uses no model that needs a licence it doesn't hold, even
through a provider's API: LTX-2.x is dropped, the farm's local LTX workflows and fal.ai's
alike. A model whose licence comes with using it through a provider's API may go to
production. CHORD runs on `rnd` only, never on a production show.

After phase 13 (Rodeo login): paid jobs for other shows, and Rodeo's fal.ai account in
place of Peter's (a key swap on the gateway). Until then a cap rests on a show name the
client types. Decision records follow the steps from 0054.

Still open (step 8): Rodeo's real rate for LTX alpha generation at Griptape Cloud (the definition carries a $0.20 a second placeholder), Griptape's limit on jobs at once (the gateway has 2 lanes), and whether the proxy itself holds the 15 MB inline limit or only Griptape's nodes do.

## Phase 15: machine health and cold starts

From the project's document "RunPod compared with the AI Farm" (25 December), which read how
RunPod manages its GPUs against this repo and listed what is worth building here. On
1 January Peter asked to start building them. They are taken in the document's order, one
pull request each, each off by default.

A machine that fails is kept from failing more jobs:

1. **Health checks.** Each agent checks its machine (scratch folder, storage, GPU) when it
   starts, after a failed job and every few minutes; while a check fails the manager gives it
   nothing new, and it checks again with a growing wait. Gate: a machine that loses its
   storage takes no job, and takes jobs again by itself once it is back.
2. **A time limit and stall detection for ComfyUI runs.** The process runner has
   `limits.max_minutes`; a ComfyUI run has none. Gate: a ComfyUI run that hangs is stopped
   and fails with the reason, and its GPU is free again.
3. **A machine-caused failure runs once more, elsewhere.** A failure that is the machine's
   (ComfyUI crashed, out of memory on a card that should fit it, a failed health check) is
   queued again for another machine, and ComfyUI restarted. Gate: such a job finishes on
   another machine with no resubmit; an artist's own error is not retried.
4. **A trial before a machine takes artists' jobs.** A new machine, or one back from a
   failure, passes its health check and its evals first. Gate: a machine whose eval fails
   never gets an artist's job. Built (decision 0367): `trial.enabled` in the manager's
   `config.yaml`.

Cold starts are measured, then placed by:

5. **Cold and warm runs timed apart,** and wait percentiles in `/metrics`. Gate: the Run
   times tab shows both for each workflow and GPU type.
6. **Placement counts load time and recent failures:** a warm machine ahead of
   `agents.order`. Gate: the ETA of a job on a cold machine includes its load.
7. **A local model cache the manager knows of,** only if step 5 shows the bank is slow.
8. **Models load while inputs convert.** To test first: whether it gains time on the pilot.

GPUs are used fuller:

9. **Peak VRAM measured per workflow,** beside the manifest's `requires.vram_gb`.
10. **MIG slices or VRAM packing** on the coming RTX 6000 cards, once their model is known.

The farm is easier to run:

11. **A machine's log tail on the Machines tab.**
12. **Reliability per machine over 30 days,** and a drain with an end time. Built (decision
    0370): the Machines tab's *Uptime* and *Job success* columns, from a row per machine and
    day, and with `planned_drain.enabled` a drain from a time, until which the machine takes
    only jobs expected to be done by then, and optionally to a time. Left: switch it on for
    the pilot; the ETAs don't know of a planned drain.
13. **Cost per GPU hour on the Usage tab.**

Apart from these: RunPod as an outside provider for overflow on `rnd`, against step 11 of
phase 11 (ComfyUI Cloud). Not planned until Peter asks for it.

## Progress

- Phase 0: `CLAUDE.md`, decision records and CI are in, and the suite passes on Linux and
  Windows. The `job_events` table and the job timeline (API, client, dashboard) are in.
  JSON logs are in, off by default (`log_json`). `tools/baseline.py` reports cold and warm
  timings per workflow and GPU from the farm's own jobs. Left: take the baseline on the
  three pilot machines and commit it to `docs/baseline/` (see its README).
- Phase 1: done. ComfyUI is behind the runner interface (`runners/base.py`,
  `runners/comfyui.py`, decision 0012) and `tests/test_layout.py` holds the gate. Left for
  later: `agent/launch.py` still lives in the agent package.
- Phase 2: done. The manager is blind to the backend and `tests/test_layout.py` holds the
  gate: it imports nothing ComfyUI-specific, and the five workflows run with their
  fingerprints unchanged. The graph is built where the job runs, from a stored request with
  the definition's fingerprint pinned per job (0013, 0016); agents say what they can run
  (0014) and compare their own environment (0017); jobs name no node (0018); a definition
  is a `process.yaml` whose head says what it takes and writes and whose runner block says
  which node does it (0015, 0019), and the five are written that way; the manager checks
  the head and agents check the wiring (0020); `definitions.py` holds the head and
  `runners/comfyui_workflow.py` the ComfyUI half (0021).
- Phase 3: done. The builder test is in (`tools/builder_test.py`, `docs/builder/`):
  it builds the same environment with uv and with the installers' method, cold and warm,
  and checks it. It ran on the three pilot machines and uv passed on all of them
  (`docs/builder/`). Agents read their GPUs with nvidia-smi, off by default (`gpu_probe`,
  0022). A resident runner frees its VRAM on request, and only when idle; the Machines tab's
  Free VRAM asks for it (0023). Runner environments are uv projects in `environments/`,
  locked in the repo and built on each machine with `comfyfarm env install` (0024): uv is
  the builder. The process runner runs a reviewed command in a runner environment with a
  time limit, kept by a supervisor per run that outlives the agent; the agent gives each
  job to the runner that knows its definition (0025). Off by default. One runner's runs at a
  time hold the card, first come first served, and ComfyUI frees its models before a
  process runs (the GPU claim, 0026). The test process, `workflows/gpu_test`, runs torch in
  `gpu-test` and holds as much of the card as it is asked (0027). The gate passed on
  21 November on all three machines: an LTX job, then the test holding most of the card
  (28 of 31.8 GB on the 5090, 44 of 47.4 on the A6000, 20 of 23.6 on the 3090, with 93 to
  97% of it free at the start), then LTX again, with no out-of-memory.
- Phase 4: done. Steps: releases in the bank; agents report their environments;
  desired state in the check-in reply, and the environment manager in the agent installing,
  updating and removing; rollouts with a canary (the A6000), pause and rollback; the
  Machines tab; today's ComfyUI sync started by the manager. Releases are in: `env publish`
  on the manager's host copies an environment, as committed, to the bank with its hashes,
  and `env install --release` builds from a checked copy (0028). Agents report what they
  have built with their status, and `GET /api/v1/environments` lists it beside the bank's
  releases (0029). The manager keeps what each machine should have of each environment
  (`env want` on its host), says it in the check-in reply, and the agent's environment
  manager installs, updates (switching back is a rollback) and removes, off by default
  (`envs.managed`, 0030). Rollouts take a release to the machines one at a time, the canary
  first (`rollouts.order`), each once the one before has it checked; a machine that fails
  or takes too long stops it there, with pause, resume, rollback and cancel (`env rollout`
  on the manager's host, 0031). `environments/canary-test` is broken on purpose to try it.
  The Machines tab shows each machine's environments, what the manager wants it to have,
  what its environment manager is doing and the rollouts, read-only: changes stay on the
  manager's host until API keys (0032). The gate passed on 21 November on all three
  machines, from the manager's host: `gpu-test` updated from 30cee042 to c817ab55 by a
  rollout (A6000, then 5090, then 3090); `canary-test`'s rollout stopped at the A6000 on its
  failed check, the 5090 and 3090 never told, then rolled back; `gpu-test` removed from all
  three (`env want gpu-test none`) and installed again by a rollout, the three in 26 s from
  uv's cache. Today's ComfyUI sync is started by the manager: `comfyui sync --all` on its
  host takes the machines one at a time, the canary first, each drained, synced by its
  agent to the manager's version of the environment file, checked and resumed (0033). On
  21 November it synced the A6000 after its `extra_model_paths.yaml` was moved aside:
  ComfyUI stopped, the farm's file written, ComfyUI started again, the machine checked and
  resumed.
- Phase 5: done. Steps: the handler interface, with frames and texture sets ported
  (code moved, nothing new); the core leaves each kind to its handler (code moved); the
  generic route for a new kind, with `file` the first and each job's outputs listed by
  kind; movie and model added, each one handler file (the gate). The interface is in:
  each kind of output is a handler in `comfyfarm/artifacts/`, one file named by its key
  under `writes:`, found by listing the package, with the manager's half (where it goes)
  and the agent's (prepare, collect), and frames and texture sets are ported unchanged
  (0034). The core leaves them to their handlers: what the job keeps, what the runner is
  told and the dashboard's summary come from the handler; texture sets (batches across
  jobs) stay the core's (0035). The generic route is in, with `file` the first kind: a
  definition says `writes.<kind>` (for ComfyUI, the node that writes it), the files go
  beside the frames or into a version of their own, named after the job, a job may write
  several kinds, and each job's outputs are listed by kind (`artifacts`). The GPU test
  writes its report as a file (0036). Movie and model are in, each one file
  (`artifacts/movie.py`, `artifacts/model.py`), with no other source file changed: the
  gate. A test also adds a kind none of the farm knows as one module and runs a job of it
  through the manager and an agent (0037).
- Phase 6: started. Steps:
  1. A provenance file beside each job's outputs.
  2. The EXR stamp: each EXR the farm writes (texture maps) carries its job id and its
     provenance file's name.
  3. `job_metrics`: one small row per finished job that outlives it (0006).
  4. The sweeper's dry run: daily, it lists expired jobs and the exact files it would
     delete (only those their provenance lists; a publish restarts the clock), and
     deletes nothing.
  5. After a week of dry runs that list only farm-made files (the gate), deletion is
     switched on in config.

  The provenance file is in, off by default (`provenance.enabled`). The agent that ran a
  job writes it beside the outputs, named like them, before it reports the job done. It
  says what ran, where, on what, for whom and from what, in studio paths, and lists every
  file the job wrote, as each kind says (0038). Peter updated the pilot machines and tested it.

  The EXR stamp is in, with the same setting: each texture map's EXR carries
  `comfyfarm:job` and `comfyfarm:provenance` in its header, and `comfyfarm check` writes
  its test map with them (0039). Peter read it in Nuke on a CHORD job's maps.

  `job_metrics` is in: one row per finished job, kept when the job is deleted, with no
  params, prompts, paths or errors; read as JSON or CSV (`/api/v1/job-metrics`). Jobs that
  finished before it get their rows when the manager starts (0040).

  The sweeper's dry run is in, off by default (`retention.enabled`): once a day it writes
  each expired job and the exact files it would delete to `data/sweeps/<date>.json`, only
  what the job's own provenance file lists in its own folder, and deletes nothing (0041).
  The gate starts when it is switched on: a week of these reports listing only files the
  farm wrote. Peter's first report (217 expired jobs, all from before provenance) listed no
  files. It showed jobs written into artists' comp folders, so the sweeper now leaves any
  folder the artist picked and sweeps only the farm's renders folders (0042). The first
  jobs with provenance files expire on 2026-11-25. Step 5 waits for that week.
- Phase 7: started. Steps:
  1. The policy file and show rules: `policy.yaml` in the bank folder, validated, re-read
     when it changes, the last valid one kept in force (across a restart too); show rules
     checked at plan, a refusal naming its rule; `GET /api/v1/policy`;
     `comfyfarm policy check`.
  2. Licences: each definition's models carry their licence (`models:` in `process.yaml`);
     the policy says which licences each show may use, checked at plan.
  3. Quotas: limits per show (and per user, trusted until API keys) on what is queued at
     once, checked at plan, the limit named.
  4. Checked again at dispatch: a queued job a newer rule refuses fails with the rule
     named instead of running.
  5. The dashboard shows the policy in force and the file's error.

  Step 1 is in, off by default (`policy.enabled`). Both halves of the gate are in it: a
  barred show is refused with its rule named, and a broken file leaves the last valid one
  in force (0043). Peter tested it on the pilot manager.

  Step 2 is in: licence rules (`licences:` in policy.yaml) against the `models:` each
  definition lists, `unlisted_models` for those that list none, and `except:` on every
  rule (0044). CHORD lists its weights (Ubisoft's research-only licence) and the GPU test
  lists none. The LTX, SAM 3 and Wan definitions don't list theirs yet: their licences
  are Rodeo's call. Peter tested it on the pilot manager.

  Step 3 is in: quotas (`quotas:` in policy.yaml), the most jobs and/or frames queued or
  running at once per show, per user over a rule's shows, or for shows together, checked
  at plan under the submit lock and on a set's Retry failed (0045). Peter tested it on the
  pilot manager.

  Step 4 is in: the show and licence rules are checked again when a machine would take a
  queued job, and a job a newer rule refuses fails with the rule named. Quotas aren't
  asked again. While the policy can't be read, queued jobs wait (0046). Peter tested it on
  the pilot manager.

  Step 5 is in: a read-only Policy tab, shown when policy is on, with where the rules came
  from, the file's error, every rule, what is queued against each quota, and each
  definition's models and licences (0047). With it, phase 7's steps are all in; its gate
  (a barred show refused with the rule named, a broken file leaving the last valid one in
  force) was met in step 1. Peter tested it on the pilot manager.
- Phase 8: started. Steps:
  1. `/metrics` in Prometheus' text format: the queue, finished jobs (`job_metrics`), the
     machines and their GPUs, the policy and the sweeper.
  2. GPU history: the manager keeps each machine's GPU use and memory, sampled every
     minute, for some days; `GET /api/v1/workers/<name>/gpu-history`.
  3. Dashboard pages: GPU history on the Machines tab; a page of jobs, GPU hours and
     failures per day, show and definition, from `job_metrics`.
  4. Alerts: rules in config (a machine silent too long, a job waiting too long, failures
     in a row on a machine, a sweep or rollout with problems), shown on the dashboard and
     in the log, optionally posted to a Google Chat webhook.
  5. Evals: `eval:` in a definition (a reference input, its params, and checks on what it
     writes); `comfyfarm eval` runs one on a machine; rollouts and ComfyUI syncs run the
     evals of the definitions they touch on each machine before going on, and a failed
     eval stops them (the gate).

  Step 1 is in: `GET /metrics`, every family a gauge, from what the manager holds (0048).
  Peter tested it on the pilot manager.

  Step 2 is in: GPU history in the manager's database (`gpu_samples`), sampled every
  `gpu_history.sample_seconds` from what each agent last reported, kept
  `gpu_history.days`, and read per machine, averaged into steps over long spans (0049).
  Peter tested it on the pilot manager.

  Step 3 is in: a GPU history panel on the Machines tab (a graph per GPU, use and memory
  on one scale, farm jobs shaded, gaps where a machine was silent), and a Usage tab with
  jobs, GPU hours and failures per day, show, definition or machine from `job_metrics`
  (`GET /api/v1/usage`). Both read-only, drawn without a chart library (0050). Peter
  tested it on the pilot manager.

  Step 4 is in, off until `alerts.enabled`: five rules with thresholds (a machine silent, jobs
  waiting, failures in a row on a machine, sweep problems, a rollout or sync stopped),
  each raised once and cleared by itself. They go to the log, a header chip and an Alerts
  tab on the dashboard, and with `alerts.google_chat`, a Google Chat space;
  `comfyfarm alerts test` checks the webhook (0052). Peter tested it on the pilot manager.

  Step 5 is in, the gate off until `evals.gate`: `eval:` in a definition (inputs from its
  own folder, params, and checks: files, size, like a reference image), run as a farm job
  pinned to one machine, which takes it even while drained, its outputs in that machine's
  scratch folder and checked by its agent. `comfyfarm eval` runs one from the manager's
  host. With the gate, a rollout drains each machine for its turn and runs the evals of its
  environment's definitions, and a ComfyUI sync those of the ComfyUI definitions; a failed
  eval stops it there, the machine drained (0053). gpu_test and chord_pbr have evals.
  Phase 8's gate (a changed node pack fails its eval and stops its rollout or sync) is
  still to be tested on the pilot. It needs `like` references for CHORD's eval, from a
  machine Peter trusts.
- Pilot review: next, once what is left above is in. Its checks, as agreed on 15 November:
  1. The five workflows run from Nuke as before: to check at the review.
  2. The test process runs on Linux and Windows beside ComfyUI on the same card: phase 3's
     gate, passed on 21 November.
  3. An environment update reaches all three machines from the manager's host, and a broken
     one stops at the canary: phase 4's gate, passed on 21 November.
  4. A week of retention dry runs lists only folders the farm made: phase 6's gate, from
     25 November.
  5. A job's timeline and provenance show what ran, where, and why it waited: in (phases 0
     and 6).
  6. A pipeline team member follows the runbook through an agent failure with no Claude
     session open: the runbook is `docs/runbook.md`.

  Left before it: phase 0's baseline timings, phase 6's week of dry runs and deletion, and
  phase 8's gate.
- Phase 11: started on 23 November, during the pilot review. Step 1 is four pull requests:
  the registry and the definitions' new fields; `GET /api/v1/catalog`; the dashboard's
  Submit tab; Nuke's Tab menu, panel and node.

  The registry is in: `providers/` (ComfyUI Local, Python Local), `workflows/tasks.yaml`
  (Masking, Video, Image, Textures, Tests), and a definition's `task`, `provider`,
  `family` and `hidden`, checked when it loads against the checkout's catalogue
  (`comfyfarm/catalog.py`). An unknown task or provider turns a definition off with the
  reason. Each of the six has its task and `gpu_test` is hidden. These fields are left out
  of the fingerprint, so the six keep the ones they had. `comfyfarm check` says where each
  workflow shows in the menus (0054).

  `GET /api/v1/catalog?show=` is in: the tree every client will draw, with a workflow the
  show's policy refuses kept and marked with the reason, and hidden ones only on request.
  The shared client has `catalog()` and a `catalog` command (0054).

  The dashboard's Submit tab picks Provider › Task › Workflow from it (`static/catalog.js`),
  the hidden GPU test listed and marked; the plain list stays if the catalogue can't be read.

  Nuke reads the same menus for the session's show:
  - the Tab menu is ComfyFarm › provider › task › workflow, with Reload workflows at the top;
  - the panel has Provider, Task and Workflow pickers and a card under them;
  - the node's label names its provider;
  - a workflow the show may not use is listed "(not on this show)" and says why;
  - hidden ones aren't listed.

  That is step 1's last pull request; its gate is the pilot's six workflows showing by
  provider and task.

  Step 2 (the gateway) is three pull requests: the definitions, providers and desk; the
  gateway agent with its API runner, fal.ai adapter and `tools/mock_fal.py`; running it on
  the manager's machine with an end-to-end test.

  The first is in (0055):
  - the `api` runner type and `gateway` target;
  - `providers/fal.yaml`, off until `providers.enabled` in config.yaml lists it;
  - the desk's lanes: an API job goes only to a gateway's free lane of its provider, and
    a gateway takes nothing else.

  The second is in (0056):
  - the gateway, an agent with `gateway.enabled` and the API runner alone
    (`gateway.example.yaml`), left out of rollouts and syncs;
  - the fal.ai adapter: keys from files on the gateway only, and a job never sent twice;
  - `tools/mock_fal.py`, fal.ai's stand-in. Nothing reaches fal.ai itself before step 5;
  - `workflows/nano_banana2_edit_fal`.

  The third is in (0057):
  - `farmctl.sh` runs the gateway and the stand-in on the manager's machine;
  - key files are read as editors save them, after Peter's first run on the manager's
    machine, whose key file began with a byte-order mark;
  - the Machines tab shows the gateway's lanes;
  - the gate's CI half: a stand-in job submitted by the Nuke node's code, end to end over
    HTTP. The other half is a stand-in job from Nuke on the manager's machine.

  Step 2 is done: Peter updated and tested it on the pilot on 24 November.

  Step 3 (the off-site policy) is one pull request (0058):
  - a `providers:` section in `policy.yaml`. An outside provider is refused on every show
    until a rule allows it, for a known show, and refused with policy off;
  - `deny` rules for any provider;
  - checked at plan, in the menus and at dispatch;
  - `policy.example.yaml` has the pilot's rule, fal on `rnd`.
  Peter updated and tested it on the pilot on 24 November.

  Step 4 (ledger and caps) is three pull requests:
  1. prices and estimates;
  2. the ledger and caps, which carry the gate;
  3. billing events, reconciliation and reports.

  The first is in (0059):
  - a reviewed `cost` block in each API definition;
  - the gateway reads fal.ai's prices from its pricing API, daily;
  - each job is estimated when it is planned, shown in the preview and kept with the job;
  - a move of more than 10% is noted, and another unit or currency refused.
  Peter updated and tested it on the pilot on 24 November.

  The second carries the gate (0060):
  - `budgets:` in `policy.yaml`: a cap per show for its life, `other_shows`, `confirm_above`
    and `warn_at`. Without it no show may spend;
  - the `spend` table, never swept. A paid job's estimate is checked against its show's cap
    at plan and again as it is queued, in the job's own transaction;
  - when the job ends its money is charged, released or unsure, from what the gateway says
    reached fal.ai. The ledger never guesses down;
  - a paid job is never queued again, and a cancel while it is prepared goes to the gateway;
  - a yes at `confirm_above`, asked by the dashboard, the Nuke panel and node, and the client;
  - each job's money on the Queue tab, the budgets on the Policy tab, and a `budgets` alert.
  Peter updated and tested it on the pilot on 24 November.

  The third reads the providers' bills (0061):
  - the manager asks, each night with `ledger.nightly` or with `comfyfarm spend reconcile` on
    its host; the gateway reads each provider's bill and balance with its billing key;
  - each job the bill charges is billed at what it charged. An unsure one takes a charge it
    can be placed with. One the bill doesn't show 48 hours after it ended is billed $0, or
    released;
  - top-ups recorded on the manager's host (`comfyfarm spend topup fal 50`), and alerts for a
    bill not read and a low balance;
  - the Spend tab, the CSV of a show's jobs for any dates, and `comfyfarm spend`;
  - the stand-in's bill charges $0 (it takes no money), or fal.ai's prices with `--bill`.
  Peter updated and tested it on the pilot on 24 November. Step 4 is done.

  Step 5 (the fal.ai pilot) is two pull requests:
  1. fal.ai live;
  2. the week's match, if the first week shows it is needed: each day's charges in the farm
     beside fal.ai's, for the gate.

  The first is in (0062):
  - `live: true` for fal in `gateway.yaml` sends jobs to fal.ai itself, off by default; it
    replaces the `REAL_SERVICE` constant;
  - each job with `X-Fal-Store-IO: 0` (unless `keep_payloads`) and fal.ai's fallbacks off;
    Nano Banana 2 edit with `sync_mode`, so its result is never a file on fal.ai's CDN;
  - with `live`, the key only to fal.ai's own hosts and results only from its CDN;
  - `farmctl.sh check gateway` tries the keys on two questions fal.ai answers for free.

  Peter's first job on fal.ai ran on 24 November, from the dashboard, once fal.ai's
  plural unit (`images`) was taken as the definition's `image`.

  Step 6 (batch class, preemption and resume) is two pull requests:
  1. the batch class, the resume folder, and a drained machine's batch jobs preempted;
  2. an artist's job preempting a batch job, which carries the gate.

  The first is in (0063):
  - `class: batch` for process definitions only, frozen in the job; batch jobs queue after
    artists' jobs, take only a free GPU, and nothing is prepared ahead behind one;
  - each batch job's resume folder beside its outputs, named like them, made by the agent
    and removed by the manager when the job ends;
  - the `preempt` file: the command saves and exits within `preempt_seconds`, or is stopped.
    The job is queued again, its attempt given back, and its next run goes on from its folder;
  - with `batch.preempt`, off by default, a drained machine's batch jobs are preempted;
  - `workflows/batch_test`, the farm's test of it.
  With a fix: a definition that writes only files may have an output folder, and
  `batch_test` has one. Peter updated and tested it on the pilot on 24 November.

  The second carries the gate (0064). With `batch.preempt`, an artist's job that finds no
  free GPU stops one batch job:
  - on a machine that may run the artist's job and has nothing else on its GPU, the fastest
    for it;
  - one batch job for each artist's job, and the artist's job waits for that GPU;
  - never for a batch job, an eval or an API job;
  - one that hasn't stopped after 10 minutes is left to run.
  Peter updated and tested it on the pilot on 24 November: the gate passed. Step 6 is done.

  Step 9 comes next, before steps 7 and 8: Peter asked on 24 November for fal.ai's models
  before LoRA training. He chose the draft tool and a reviewed first set of the most-used
  models in image generation and editing, video generation, and video editing and upscaling,
  in a few pull requests, more later one each. The pull requests:
  1. `comfyfarm fal draft`, and Nano Banana Pro edit;
  2. image generation: jobs with no input image, prices fal.ai gives in tokens or megapixels,
     and the image models, in two: first the jobs with no input and the models priced by the
     image or the compute second (Nano Banana 2 and Pro from a prompt, BiRefNet); then, from
     live drafts, those priced in megapixels or tokens (FLUX 2 Pro, GPT Image 2, Nano Banana
     2.1);
  3. video generation: video results, and the video models;
  4. video editing and upscaling: video inputs, and those models.

  The first is in (0065):
  - `comfyfarm fal draft <endpoint>` drafts a process.yaml from fal.ai's model API (its
    OpenAPI schema) and its price, read as the gateway reads fal.ai, with TODO lines for the
    review; `--write` puts it in `workflows/`;
  - the stand-in describes its models;
  - `nano_banana_pro_edit_fal`, drafted and reviewed;
  - the tests take every fal.ai definition alike, so a new one is one file.
  Peter drafted Nano Banana Pro edit and BiRefNet against fal.ai itself on 25 November. A fix
  followed for what those drafts showed: the prompt first, the endpoint in the label, units
  in words (BiRefNet's `compute seconds`), long lines wrapped.

  Before step 9's next pull request, Peter asked on 25 November to turn off the LTX and SAM3
  workflows and keep them in the repo (0066): `disabled_workflows` in the manager's
  config.yaml takes a definition out of every menu and list and refuses it at submit, while
  `comfyfarm check` still lists it.
  On the pilot, the sync took the three off ShotGrid's menu. Peter had first taken every show
  out of `menu.yaml`, which the sync refused for want of a show for the pipeline's context. He
  asked that no shows remove every item (0067): the context is then the last good sync's show.

  Step 9's second pull request (0068): a job with no input image takes its show, sequence and
  shot from its Output folder, which such a definition requires, and is named after the shot
  or the show, from frame 1001. Nano Banana 2 and Nano Banana Pro from a prompt, and BiRefNet
  background removal by the compute second, reviewed.
  Its second half began with FLUX 2 Pro (0069), drafted live by Peter: billed by the processed
  megapixel, at six sizes that `runner.values` sends as fal.ai's width and height. GPT Image 2
  and Nano Banana 2.1 couldn't be drafted: fal.ai describes partner endpoints (`openai/`,
  `google/`) in a form the draft tool doesn't read yet.
  The descriptions Peter saved showed why: fal.ai files a model it runs for its maker under
  its own owner in the schema (`POST /fal-ai/gpt-image-2` for `openai/gpt-image-2`). The draft
  tool now finds it there, follows fal.ai's own field order, and takes the image field fal.ai
  requires as the input (GPT Image 2 edit's `image_urls`, not its `mask_url`). Their prices
  come from Peter's next drafts.

  The licence pass (0070): every definition lists its models' licences (Wan 2.2's, and the LTX
  workflows', SAM 3's and ViTMatte's, added), and `policy.example.yaml` holds Rodeo's rules:
  production shows only cleared licences, the rest on `rnd` only, LTX-2.x on no show, and a
  definition without its models refused. `tests/test_licences.py` keeps every licence decided.

  Step 9's image models finished (0071): Peter's drafts showed fal.ai's pricing API gives "$1
  a unit" for the token-billed ones, so `cost.provider_price: false` holds a job at its
  reviewed price. GPT Image 2, its edit and Nano Banana 2.1, reviewed. Next: the ComfyUI Local
  masking menu (item 3 of 26 November's order).

  The masking menu, from Peter's exports on the 3090 (29 November to 1 December), each licence-
  cleared and tested by Peter on the pilot:
  - SAM3 mask (tracked through the shot from a prompt) and SAM 3.1 mask (every match, each
    frame on its own, ComfyUI's own SAM3 nodes);
  - BiRefNet background removal (ComfyUI's own BiRefNet, the general model at 1024) and
    BiRefNet matte (the ComfyUI_BiRefNet_ll pack, the model and its working size to pick);
  - MultiMatte (a soft matte from a prompt, the ComfyUI-RMBG pack; its CPU foreground
    refinement off, which stalled it);
  - all write black-and-white mattes; the BiRefNets and MultiMatte take a shot 4 frames at a
    time (Rebatch Images), SAM3 and SAM 3.1 the whole shot;
  - plates are scaled to 1920 on their longer side by the farm, movies included (0072);
  - a job its agent loses before it reaches ComfyUI now counts as an attempt, so it fails
    instead of going between queued and preparing for ever.
  Also from Peter's exports: Flux 2 Klein 4B edit (ComfyUI Local > Image). CorridorKey waits
  for legal's sign-off. Splitting a shot across GPUs as CHORD splits a texture set isn't
  possible for frames yet.

  Step 9's third pull request, video generation (0073): an API definition writes frames or a
  movie, fal.ai's video comes back as the job's MP4, a video's seconds price it, the draft tool
  drafts video endpoints (no soundtrack), and Kling 3.0 Pro from a start frame, reviewed from
  fal.ai's page. Next: Peter's live drafts of Seedance 2.0 and Wan 3.0 (and text to video),
  reviewed; then video editing and upscaling (video inputs).

  After Peter's first Kling job (1 December): a video model's result comes back as its frames,
  PNGs numbered for the shot with a preview movie, for Nuke (0074); Kling 3.0 Pro from a prompt
  too; the draft tool finds Seedance's and Wan's endpoints, which fal.ai files under renamed apps.

  The masking packs' requirements (0075): ComfyUI-RMBG and ComfyUI_BiRefNet_ll live in the farm
  library, and sync never installed a shared pack's requirements. `comfyui snapshot` now pins
  every package the farm's packs name in `requirements.txt`, at the reference's versions, and
  sync installs them on each machine. Next: snapshot on the 5090 with them installed, commit the
  environment file, sync the farm.
  Then Seedance 2.0 and Wan 3.0, from a start frame and from a prompt, reviewed from Peter's live
  drafts: Wan by resolution, Seedance at a reviewed price (fal.ai bills it by the token and its
  pricing API answers 404 for it). Next: ComfyUI Local > Utility with Depth Anything 3's depth,
  added to the order by Peter on 1 December, then video editing and upscaling (video inputs).

  ComfyUI Local > Utility with Depth Anything 3's depth (0076), tested by Peter on the pilot on 2
  December: the normalised map as 16-bit PNGs and the raw depth as float EXRs, which ComfyFarm
  Save Image now writes.

  Step 9's fourth pull request, video editing and upscaling, began with video inputs (0077): an
  API definition's primary input can take a clip, which the gateway sends as one MP4 made from
  the frames the agent prepared, held by its seconds; Kling O3 Pro's video edit, reviewed from
  fal.ai's page. Next: the upscalers and other edits Peter picks, from his live drafts.
  Peter tested it on the pilot on 2 December, and updated the farm's ComfyUI to 0.46.4 (#175).
  On 16 December the farm's ComfyUI went to 0.49.2, snapshot from the 3090 (#341), for Comfy Tatami's seamless tiling.

  Depth Anything 3's 3D half (item 7), its spike on rnd (0078): `da3_shot_camera` runs DA3-Base
  in multi-view mode on a whole shot, writing its steady raw depth as float EXRs and its camera
  as a Nuke Camera2 (ComfyFarm Save Camera), with the peak GPU memory in the .nk's header. Peter
  ran it on the 5090 and, with the depth head in chunks (#179), on the 3090, and kept all four:
  camera, point cloud, mesh and depth in metres. They are finished in step 5 of "Files that are
  not images" above (0271); the spike's Save Camera node is gone, its camera now the geometry
  kind's.

  The dashboard in Rodeo FX's look (0080 to 0083), after two rounds of Peter's feedback: the
  artist's tabs, then Admin holding the farm's pages behind one switch. Then the Automate tab
  (0084), off by default: an artist builds a Daiquiri Automate that runs a farm workflow when a
  Version changes status, and tries it on a Version (the farm's dry run); the farm writes the
  graph's options itself, refusing anything a shell would read. Then publishing it (0085), off
  until `shotgrid.automate.publish`: Approved at once, written by `tools/sg_daiquiri.py` with the
  pipeline's client as the menu's sync does; *Published* lists the farm's Automates on every
  show, to edit, copy to another show, hold or delete. Next: Peter tries it on raa with a dry
  run Automate, and checks Hold's status code on Rodeo's site.

  Round 4 of Peter's feedback (4 December): first the page made faster without changing how it
  looks (0093): the queue drawn only where a job changed and only while its tab is open, the
  Automate tab's ShotGrid reads when it opens, the jobs refreshed in parallel and not in a
  background tab, the text gzipped. Then the header (logo left, tabs centred, the rest right)
  with pages the window's full width and the Batch table fixed; a Provider column in the queue;
  Automates on chosen shots, with their steps set apart; and Batch's Variations.

  Round 5 of Peter's feedback (4 December), drawn on the canvas first: Submit and Automate centred
  again, Batch, the Queue and Admin the window's full width, and the queue's Provider before its
  Workflow; Select all and Invert among an Automate's picked shots; Submit's workflow cards two rows
  a page; and Batch's Variations as a table whose every row is one job, with Publish when done.

  Depth Anything 3's 3D half ran on both cards (the 3090 after #179, its depth head 8 frames at a
  time), and Peter keeps all four outputs. Before it is finished, files that are not images get
  their design (above; decision 0263), agreed with Peter on 6 December from the questions the
  design asked him: what Rodeo publishes for geometry, the unit, and which client comes first.
- Phase 15: started on 1 January. Step 1 is in (decision 0363), off by default
  (`health.enabled` in the manager's `config.yaml`): an agent checks its machine's scratch
  folder, storage roots and GPU when it starts, after a failed job, every five minutes and
  when *Check now* is pressed; a machine that fails takes nothing new and checks again after
  30 seconds, then less often, until a check passes. The Machines tab, an alert,
  `comfyfarm_machine_health_ok` and the failed job's error say so. Left for later steps: a
  check that the GPU computes, and handing back a job prepared ahead on a machine that then
  fails. Not yet switched on for the pilot's machines.

  Step 2 is in (decision 0364), off until set: a ComfyUI run is stopped once it is over its
  workflow's `limits.max_minutes` (or the machine's `comfyui_limits.default_minutes` in
  `agent.yaml`), or when ComfyUI has said nothing about it for `comfyui_limits.stall_minutes`,
  and fails saying which. Its gate holds for a run ComfyUI stops when asked. A ComfyUI that
  doesn't stop it within a minute is shown as stuck: the job fails anyway, the runs behind it
  in ComfyUI's queue go back to the farm's, and the machine takes nothing new until ComfyUI is
  restarted, which the Machines tab's *Restart ComfyUI* now does with the stuck run still there.
  Left for step 3: restarting a stuck ComfyUI without a person, and running the stopped job
  again elsewhere. No workflow has a `limits.max_minutes` yet, and no machine has the settings.

  Step 3 is in (decision 0365), both halves off by default. An agent says when a failure was the
  machine's doing: its GPU out of memory, a CUDA error, a run ComfyUI went silent on, a health
  check failing right after. With `farm.retry_elsewhere` the manager queues such a job once
  more and keeps it off that machine while another can run it; an eval, a paid job and a job's
  own error are never run again. With `comfyui_launch.restart_on_fault` an agent restarts its
  ComfyUI after a CUDA error or a run it didn't stop, once the farm has no run in it. A
  machine's own failures in a row are counted and raise *Failures in a row*. Not done: a
  ComfyUI that crashed mid-run is still queued again for any machine (`farm.max_attempts`), a
  job prepared ahead on a machine that starts failing its health check still runs there, and
  nothing holds a machine that keeps failing for its own reasons (step 4's trial will).

  Step 4 is in (decision 0367), off by default (`trial.enabled`, `trial.machines` for one
  machine first). A machine that is new to the farm, whose health check failed and passes
  again, whose agent restarted ComfyUI after a fault, or with `trial.after_faults` failures of
  its own in a row takes no new job until the evals it can run have passed on it. One whose
  trial fails stays out for a person: *Try again* or *Take jobs anyway* under it on the
  Machines tab, and the alert *Trial failed*. Its gate holds in the tests, with machines that
  check in by hand. Not done: a failed trial tried again by itself, a trial for a machine that
  was only offline, and more evals than `gpu_test`'s and `chord_pbr`'s, which are all a trial
  proves. No trial has run on a real machine.
