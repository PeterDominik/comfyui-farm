# 0276. NeDO as a process on rnd, in a runner environment for Linux only

Date: 2026-12-07. Status: accepted.

## Context

NeDO, the Neural Deformable Optimizer (DUT and NVIDIA; github.com/zhojyu/nedo, first released on 6 December
2026), is a learned cloth solver: a garment mesh and an animated body in, the garment's points over the body's
frames out. Peter asked for it on the farm once the farm could take geometry in and give it back (plan, *Files
that are not images*, step 7). It can now: an input is read into arrays for a process (0273), a run's arrays are
written as USD (0269), and Houdini's panel exports a SOP as the USD a job reads (0275).

What NeDO is, as its repository has it at the commit used here (`d8584335`):

- Its code is Apache-2.0. Its one released checkpoint (`checkpoints/2026-12-05.pt`, 462 KB) was trained on
  HOOD, ContourCraft and VTO-Dataset data, which rest on SMPL bodies and AMASS motion: research use only.
- It is not a ComfyUI node and has no command of its own to install: a Python package (`nedo`, the solver) and,
  beside it in the repository, an entry point (`infer.py`) with its default settings (`config.yaml`) and a module
  of example scenes it imports. It needs torch and NVIDIA Warp, and its README says Linux with CUDA 12 only.
- It reads a scene from a folder (`garment.npz`, `body.npz`), in metres, Y up, and writes `rollout.npz`, a line
  of measures every so many steps (`metrics.jsonl`) and `result.json`.

Every runner environment so far is locked for Linux and Windows, takes its packages from PyPI and torch from
PyTorch's index (CLAUDE.md, *Package index*: PyPI's torch for Windows has no CUDA), and a rollout takes a release
to every GPU machine in turn (0031).

## Decision

- **A process, `nedo_cloth`, in an environment of its own, `nedo`.** Not in `gpu-test` or `geo`: NeDO pins its
  own torch, Warp, numpy and scipy, and a solver's pins shouldn't move the farm's adapters. The definition's
  inputs say `adapt: {to: arrays}` and its output `adapt: {from: arrays}`, so the process itself reads and
  writes no geometry file: the farm's adapters do, in `geo`, and the unit and up axis stay theirs.
- **NeDO's own entry point is run unchanged.** `workflows/nedo_cloth/upstream/` holds `infer.py`,
  `examples/scenes.py` and `config.yaml` copied from the commit, with its `LICENSE` and a note of where they are
  from; the `nedo` environment installs the solver's package from the same commit, by git. `run.py` writes the
  farm's arrays as NeDO's scene files and a plan of the job's settings over NeDO's `config.yaml`, runs
  `infer.py` as a child with the environment's Python, and reads the rollout. So the solver loop is NeDO's, and
  moving to a newer NeDO is a commit to change, not code to port. `tests/test_nedo.py` holds the copied files'
  hashes and checks the commit named in the environment, `run.py` and the note against one another.
- **One state a frame.** A step is 1 / (frames a second x steps a frame) seconds and a state is saved every
  *steps a frame* steps, so the saved states fall on the body's frames. The garment starts as it was given, at
  rest, on the body's first frame. The body's frames must follow one another with the same points on each.
- **The cache keeps the garment's faces and point order.** NeDO is given triangles and only the points a face
  uses; what comes back is put into the garment's own points, with its own faces (quads stay quads), so the cache
  can be laid over the garment it came from, point for point. A point no face uses stays where it was, and the
  job says how many.
- **The checkpoint is a file the artist names**, an input that takes a `.pt`. It is not in the repository, not
  in the environment's release and not fetched by the farm: which weights a studio may use is the studio's to
  decide, and a studio that trains its own gives its own. The job's report says the file's SHA-256 and whether
  it is NeDO's release of 5 December 2026. NeDO loads it with `torch.load(weights_only=True)`.
- **rnd only, by the licence rule.** The definition lists the checkpoint under `models:` with the licence
  `apache-2.0-noncommercial-training-data`, the tag ViTMatte's weights carry for the same reason (0070,
  docs/licences.md): `production-cleared-licences` doesn't take it, so a production show is refused and its
  menus don't list it (0267), and rnd runs it (0270). Whether weights trained on research-only data carry that
  restriction is legal's to say. It is not hidden: on rnd it is in the panels, which is where *From selected*
  fills its inputs.
- **A new task, Simulation**, in `workflows/tasks.yaml`, under Python Local: none of the nine tasks is what a
  solver does, and more solvers would go there.
- **An environment can be for one system.** `environments/nedo/pyproject.toml` has uv lock it for Linux alone
  (`[tool.uv] environments`), and the farm reads that (`Spec.platforms`):
  - `env install` on another system refuses it, saying which system it is for; `env list` says the same, and
    the process runner reports the definition as one this machine can't run for that reason.
  - `env want` and `env rollout` with no machine named go to the machines that run it (a machine's system is one
    of its tags); a machine named that runs another is refused, since its install would fail and a rollout would
    stop there with the machines after it never reached. The systems a release is for are read off the release
    in the bank.
  - The definition asks for `requires: {tags: [linux]}`, so its jobs wait for a Linux machine.
- **A dependency from git at one commit** is a source the farm now compares with its lock like an index
  (`[tool.uv.sources] nedo = {git, rev}`): a commit changed without locking again is *LOCK OUT OF DATE*.
- **An environment for Linux alone may take torch from PyPI.** PyPI's torch wheel for Linux is a CUDA build
  (2.14.1: CUDA 13.0, the CUDA the farm's ComfyUI runs, 2.13.0+cu130), so the reason for the PyTorch index
  doesn't hold there. `tests/test_envs.py` allows it only for an environment locked for Linux alone and checks
  that the locked torch brings cuDNN, which a CPU build doesn't. Warp is PyPI's 1.18.0, its CUDA 13 build.
  This departs from NeDO's own pins (torch 2.14.1+cu126 and Warp's CUDA 12 wheel from its GitHub release): the
  same versions, built for the CUDA the pilot's drivers already serve.

## Consequences

- **NeDO has not run on the farm.** Nothing here was run on a GPU, and NeDO's code was read, not executed. The
  environment was locked and built once on Linux without a GPU (36 packages, NeDO built from git: 5.8 GB), so its
  check, which needs a GPU, has not passed anywhere yet. The tests run `run.py` against a stand-in for
  `infer.py` that reads the scene and the plan as NeDO's loader does (the same keys, the plan checked against
  NeDO's own `config.yaml`) and writes a rollout in NeDO's layout. The gate is Peter's: `env install nedo` on a
  Linux machine, then a garment and a body from Houdini through the panel on rnd, and the cache laid over the
  body.
- NeDO with CUDA 13 builds of torch and Warp is unproven: its authors tested CUDA 12. If it fails there, the
  environment goes to NeDO's own pins (PyTorch's cu126 index and Warp's CUDA 12 wheel by URL), locked on a
  machine that reaches download.pytorch.org.
- Warp's CUDA 13 build needs an NVIDIA driver of the R580 series or newer; the environment's check says so when
  Warp finds no GPU. The first run on a machine compiles Warp's kernels, which takes minutes; the job says so.
- No pins and no sewing: a garment that isn't held up by the body's shape slides off, and panels aren't sewn.
  NeDO's scene files take both (attachments, stitches); the form doesn't ask for them yet. No tetrahedral bodies.
- A job needs one Linux machine with the environment; the Windows machine never takes one.
- The body's motion from its first frame is a jump for a garment at rest: an artist adds run-up frames to the
  body, as for any cloth solver.
- No eval yet: an eval needs the checkpoint, which the repository doesn't hold.
- The farm's fingerprint of the definition covers the copied files, so a change to any of them is a new version
  of the workflow.
- Later: geometry fields on Houdini's dispatch node, so a simulation can follow a render or an animation
  publish; Publish when done, once the Houdini publish template exists (step 6).
