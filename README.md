# ComfyUI farm gateway

A small job queue and REST API in front of ComfyUI, so artists can run studio
workflows on the farm's GPUs from a browser, Nuke, or a script, without touching
ComfyUI itself.

```
Artists (dashboard / Nuke / CLI)
     │  HTTP :8000
Manager (FastAPI + SQLite)        queue · planning · monitoring · versioned outputs
     ▲  agents check in over HTTP; they need no open port
Agent, one per GPU machine        converts inputs · runs the job · writes the outputs
     │  localhost
ComfyUI 127.0.0.1:8188            never exposed
```

One machine can run all of it (`standalone`), or the manager runs on one machine and an
agent on each GPU machine, Linux or Windows (*Deploying* below).

- **Queue owned by the manager** (the gateway). Jobs survive ComfyUI crashes and restarts
  of the manager or an agent. Dispatch order is priority first, then whoever has the
  fewest jobs running, then age. Each ComfyUI only ever holds one running job plus one
  waiting.
- **Live monitoring** over ComfyUI's websocket shows status, the current node, sampler
  steps, progress, and queue position with an ETA learned from past runs on each GPU type. A periodic
  check against ComfyUI's queue and history catches anything the websocket missed.
- **Pipeline-aware inputs.** Paste `/rdo/shows/.../shot.step.%04d.png 1001-1158` and the
  gateway maps it to the farm path. It checks for missing frames and works out exactly
  which files the loader will read. Bad input is refused at submit, not 10 minutes in.
- **PNG/JPG/TIF, EXR and movies, one workflow.** EXR sequences are converted with the
  farm's OCIO config (`ocio/` in this repo), exactly like a Nuke Write set to
  `default (color_picking)`; `.mov`/`.mp4` are numbered from their timecode. See
  *Input formats* below.
- **Outputs that never overwrite.** Frames go to `<output folder>/<shot>/`, named after
  their source and numbered like the plate:
  `.../comfy/test/bpash_1545/bpash_1545.preprocess.mp01_png.v1.alpha_v001.1001.png`.
  Each run takes the next free version (`alpha_v002`, …) in that folder. Left empty,
  the output folder is the show's renders folder. The form shows the exact
  destination before you submit. Nothing is ever written into `.published`.
- **Any shot naming.** Show, sequence and shot are read from their position in the
  path, so `bpash_1545` and `15454_656551` both work. The gateway knows two layouts:
  - publishes, `/shows/<show>/.published/<seq>/<shot>/`;
  - shot movhistory folders, `/shows/<show>/<seq>/<shot number>/movhistory/`. There
    `/rdo/shows/raa/bpash/1545/movhistory/` gives shot `bpash_1545`.

  More layouts can be added in `config.yaml` (`paths.context_patterns`). If a path
  matches none of them, the gateway asks for an output folder instead of guessing.
- **Texture workflows.** `chord_pbr` turns a diffuse texture (or its UDIM tiles) into
  PBR maps with Ubisoft's CHORD, written as linear EXRs named by the TEX naming
  convention: `acescg_map1_noTile_defState_color01.1001.0000.exr`. `tatami_pbr` does the same
  with Comfy Tatami (base colour, normal, height, roughness and AO, no metalness). See *Texture workflows*.
- **One-image workflows.** `wan22_i2i` reworks one image with Wan 2.2 (image to image,
  steered by a prompt). It takes a still, or one frame of a sequence or movie, named after
  the path (`…/plate.%04d.exr 1050`), or by where it is: `first`, `middle` or `last`
  (`…/plate.%04d.exr middle`, of the whole sequence or of a range before it, `… 1001-1100 last`);
  the result is numbered like that frame.
- **Several inputs.** `ltx25_layout_render` renders a layout sequence with LTX 2.5's
  layout-to-render IC-LoRA, taking its look from a reference frame and a prompt.
- **One subject, named by a word.** `sam3_ltx_alpha` mattes the subject an artist names
  (`person`, `car`, `dog`): SAM3 finds and tracks it, LTX 2.5 alpha-gen draws its edges,
  and everything else is painted out first. 16-bit alpha, numbered like the plate.
- **Preflight checks** catch a missing node pack, a node-pack update that renamed an
  input, or a missing model before a job is sent (`python -m comfyfarm check`).
- **Cancel, retry, and the exact API JSON** of any job, for loading back into ComfyUI to debug.

## Repo layout

| Path | What |
|---|---|
| `comfyfarm/manager/` | The manager: API, dashboard, job database, planning, texture sets, the queue, and the desk agents check in with (`desk.py`) |
| `comfyfarm/agent/` | The agent, one per ComfyUI: takes jobs from the manager, converts their inputs, hands them to its runner, writes the outputs |
| `comfyfarm/runners/` | What runs a job on the GPU, behind one interface (`base.py`). `comfyui.py`: ComfyUI's client and websocket, its health, node definitions and environment. `comfyui_workflow.py`: a workflow's ComfyUI half, checking how it wires the graph and building the API JSON. `process.py`: the process runner and a process definition's half; `process_run.py`: the supervisor of each run (standard library only) |
| `comfyfarm/fileio/` | Files in, files out: paths, inputs (sequences, UDIM tiles, movies; `files.py`: geometry, caches, cameras and other files, passed through), EXR/movie conversion, OCIO, output names, writing the outputs. Standard library only |
| `comfyfarm/artifacts/` | Each kind of output the farm writes, one file each, named by its key under `writes:`: where its files go (the manager), and what the agent does before and after the run. `frames.py`: a frame sequence and its preview movie; `textures.py`: a texture set's EXR maps; on the generic route (`base.py`), `file.py` (other files, such as a report), `movie.py` (a video), `model.py` (trained weights) and `geometry.py` (cameras, point clouds, meshes and caches, as named outputs) |
| `comfyfarm/definitions.py` | A definition's head, as the manager uses it: reading `process.yaml` and `manifest.yaml`, parameters and validation, inputs and what it writes, the fingerprint |
| `comfyfarm/catalog.py`, `providers/` | The menus, Provider > Task > Workflow: one file per provider in `providers/`, the tasks in `workflows/tasks.yaml`, and each definition's place checked against them (see *Menus: providers and tasks*) |
| `comfyfarm/protocol.py` | Job states, and the messages between agents and the manager |
| `comfyfarm/shotgrid/` | The manager's read-only ShotGrid lookups: active shows, their sequences and shots, cached, for the publish fields; the publish check; Versions and Playlists as inputs and Batch Submit rows; Batch Submit's ShotGrid query; where ShotGrid's right-click goes |
| `graphs/comfyfarm_publish/` | The farm's own publish graph (decisions 0310 to 0314): its one script publishes a job's frames and geometry as they are through the pipeline's publish manager and tells the farm what each became (see *The farm's own publish graph*) |
| `comfyfarm/publish/` | Publishing finished jobs through the pipeline: Nuke templates and their placeholder Reads, staging them, and dispatching Daiquiri's `update_and_render_nuke` to Tractor (see *Publishing*) |
| `comfyfarm/comfyenv/` | The farm's ComfyUI environment: what each machine runs, how it differs from `deploy/comfyui/environment.yaml`, and `sync` to bring it there |
| `comfyfarm/envs/` | Runner environments: reading `environments/<name>/`, locking it, publishing it to the bank as a release, building this machine's copy with uv and checking it (see *Runner environments*) |
| `environments/<name>/` | A runner environment as a uv project: `pyproject.toml`, `.python-version`, `env.yaml` (its check) and `uv.lock`. `gpu-test`: torch, numpy and pillow, for the test process. `geo`: usd-core, numpy and trimesh, for the farm's geometry adapters. `nedo`: torch, NVIDIA Warp and the NeDO cloth solver at one commit, for `nedo_cloth`; Linux only. `dvd`: torch, DVD's video depth pipeline at one commit and OpenEXR, for `dvd_depth`; Linux only. `kimodo`: torch, transformers and NVIDIA's Kimodo at one commit, for `kimodo_motion`; Linux only, and its build compiles Kimodo's C++ clean-up. `actionmesh`: torch, Meta's ActionMesh V2 and TripoSG at one commit, for `actionmesh_v2`; Linux only. `gnm`: JAX, LiteRT and Google's GNM at one commit, for `gnm_head_fit` and `gnm_shape`; Linux only |
| `comfyfarm/cli.py` | `python -m comfyfarm standalone` (or `serve`), `manager`, `agent`, `check`, `comfyui snapshot\|verify\|sync` and `env list\|lock\|install\|remove` |
| `config.example.yaml`, `agent.example.yaml` | The manager's settings; one GPU machine's agent |
| `workflows/<name>/` | `workflow_api.json` (ComfyUI API export) + `process.yaml` (what's exposed and written, and which nodes do it): `ltx25_alpha_gen`, `chord_pbr`, `wan22_i2i`, `ltx25_layout_render`, `sam3_ltx_alpha`, `sam3_mask`, `sam31_mask`, `birefnet_comfy`, `flux2_klein_edit`, `multimatte`, `birefnet_ll`. `gpu_test`: a process (`process.yaml` + `run.py`), the farm's test of its process runner (see *The GPU test*). `nedo_cloth`: a process too, the NeDO cloth solver, with NeDO's own entry point in `upstream/` (see *Parameters for `nedo_cloth`*). `dvd_depth`: a process, DVD's video depth (see *Parameters for `dvd_depth`*). `kimodo_motion`: a process, NVIDIA's Kimodo text to motion (see *Parameters for `kimodo_motion`*). `actionmesh_v2`: a process, Meta's ActionMesh V2, a mesh animated from a plate (see *Parameters for `actionmesh_v2`*). `gnm_head_fit` and `gnm_shape`: processes, Google's GNM v4, a head fitted to a plate and a head or body from a seed (see their *Parameters for*). `workflows/tasks.yaml`: the menus' tasks |
| `client/comfyfarm_client.py` | Stdlib-only client and CLI (Nuke, Houdini, terminal) |
| `client/comfyfarm_panel.py` | The panel: the dashboard's form and job list inside a DCC (Nuke today) |
| `client/comfyfarm_publish.py` | The panel's rules for a publish by the farm's own graph, the dashboard's own in Python: the outputs and Dispatch template (decision 0326) |
| `client/comfyfarm_picture.py` | The job's record a picture carries, read from the file's own bytes: a PNG's text chunk, an EXR's header (decision 0331) |
| `client/comfyfarm_maps.py` | A texture job's maps as a DCC reads them: each map's role in a material, UDIM tiles or frames, a name for what is made of them (Houdini's material, Mari's channels) |
| `client/nuke/` | Nuke's side of the panel, the farm node and the menus |
| `client/maya/` | Maya's side of the panel, its menu and install: a job's files imported, a motion made a HumanIK character (decision 0354) |
| `client/mari/` | Mari's side of the panel, its menu and install: a texture job's maps as channels and a shader (decision 0350) |
| `client/houdini/` | Houdini's side of the panel, its menu, Python Panel and install; `comfyfarm_export.py`: a SOP, a camera or a LOP written as the USD a job reads |
| `deploy/linux/`, `deploy/windows/` | Setup, running and keeping it running on each kind of machine (see *Deploying*) |
| `deploy/comfyui/` | The farm's ComfyUI: `environment.yaml` (versions, node packs, models) and `extra_model_paths.yaml` (see *The farm's ComfyUI*) |
| `deploy/shotgrid/menu.yaml` | Which shows have the farm in ShotGrid's right-click menu, and the address it posts to (see *ShotGrid right-click*) |
| `tools/mock_comfyui.py` | Fake ComfyUI for testing without a GPU |
| `tools/sg_probe.py`, `tools/sg_ami.py` | What ShotGrid holds for a Version (read only); ShotGrid's AI Farm right-click menu made to match the farm's, with the pipeline's client or an admin script (see *ShotGrid right-click*) |
| `tests/` | Unit tests + end-to-end tests against the mock |

## Deploying

The farm runs on one machine (`standalone`: the manager plus an agent per local ComfyUI),
or as a **manager** on one machine and an **agent** on each GPU machine, Linux or
Windows. Nothing below needs sudo or admin rights, except the optional Windows services.

Every machine runs from its own git checkout of this repo, on local disk, at the same
commit. ComfyUI needs the custom node packs the workflows use (`deploy/comfyui/environment.yaml`
lists them, and `comfyui sync` installs them; see The farm's ComfyUI): WAS Node Suite,
Easy-Use, KJNodes, RES4LYF and ComfyUI-LTXVideo, plus
[ComfyUI-Chord](https://github.com/ubisoft/ComfyUI-Chord) with `chord_v1.safetensors` in
`ComfyUI/models/checkpoints` for `chord_pbr`. CHORD's weights are under Ubisoft's
research-only licence. `tatami_pbr` needs no node pack, only ComfyUI's own nodes, and Comfy Tatami's five LoRAs
(`comfy_tatami_{basecolor,roughness,height,ao,normal}.safetensors`, Apache-2.0, from
[Comfy-Org/Comfy-Tatami](https://huggingface.co/Comfy-Org/Comfy-Tatami)) in `models/loras` of the network model
library, beside the Qwen-Image-Edit-2509 model and Marigold v2 embeddings and VAEs the Marigold v2 workflows
already load. The farm's own nodes (`comfyui_nodes/`: *AI Farm Load Images*,
*AI Farm Load Image*, *AI Farm Save Image*, *AI Farm Pro Alpha*, *AI Farm DA3 Head Chunks*, *AI Farm Sample Frames*, *AI Farm DA3 Metres*, *AI Farm Save DA3 Geometry*) come with this repo; the setup scripts link
them into ComfyUI (`--comfyui` on Linux, `-ComfyUIDir` on Windows). The tools for EXR and movie inputs come with the Python
requirements: `oiiotool` (OpenImageIO, with OpenColorIO) and `ffmpeg` (imageio-ffmpeg).

| Script | What |
|---|---|
| `deploy/linux/install_agent.sh` | A GPU machine from nothing: Miniconda, ComfyUI at the farm's commit with its torch, the agent, `comfyui sync`, cron (run in the folder to install into) |
| `deploy/linux/setup.sh manager\|agent` | Conda env (Python 3.12, your Miniconda), requirements (from pypi.org rather than the pipeline's package mirror; `--index-url` to change), `config.yaml` or `agent.yaml` from its example, the check |
| `deploy/linux/farmctl.sh start\|stop\|restart\|status\|ensure\|log\|check manager\|agent` | Runs it in the background, with the pipeline's Python settings (`PYTHONPATH`, rez) removed |
| `deploy/linux/install_cron.sh manager\|agent` | Your crontab starts it at boot and checks it every minute (`--remove` to undo) |
| `deploy\windows\install_agent.ps1 [-Always]` | A GPU machine from nothing: Python, ComfyUI at the farm's commit with its torch, the agent, `comfyui sync`, started at logon or always (run in the folder to install into) |
| `deploy\windows\setup.ps1 [-Agent]` | `.venv`, requirements, `agent.yaml` (`-Agent`) or `config.yaml`, the check |
| `deploy\windows\install_startup.ps1 [-Always]` | Keeps the agent running, no admin: at logon (Startup folder), or with `-Always` whether or not you're logged in (a scheduled task); `-Stop`, `-Remove`, `-AtLogon` |
| `deploy\windows\install_services.ps1` | `standalone` and ComfyUI as services (NSSM, admin) |
| `deploy\windows\run_gateway.bat`, `update.ps1`, `open_firewall.ps1` | `standalone` in a console; update; open port 8000 (admin) |

### The manager (Linux)

On local disk (here `/mntx/raid/pdominik`), with Miniconda already there:

```bash
git clone https://github.com/PeterDominik/comfyui-farm.git /mntx/raid/pdominik/comfyui-farm
cd /mntx/raid/pdominik/comfyui-farm
deploy/linux/setup.sh manager --conda /mntx/raid/pdominik/miniconda3
```

Then edit `config.yaml`:

- `share.dir: /rdo/bank/comfy_farm`: the shared folder (below);
- `agents.token`: a long random string, e.g. `python3 -c "import secrets; print(secrets.token_hex(16))"`;
- `agents.order` (optional): jobs go to the GPU that ran their workflow fastest; machines whose
  GPU hasn't run it yet follow, the biggest GPU (VRAM) first, or in this order (agent names, best first);
- `paths.mappings: [{posix: /rdo/shows}, {posix: /shows, local: /rdo/shows}]`: this machine sees show
  storage as it is, and `/shows/...` inputs are the same storage (the farm reports them as `/rdo/shows/...`);
- `paths.output_root: /rdo/shows/{show}/_project_ref/_cg/comfyui/renders`;
- `workers: []`: agents check in instead.

```bash
deploy/linux/farmctl.sh check manager     # workflows, tools, OCIO, storage, the shared folder
deploy/linux/farmctl.sh start manager     # then open http://<this machine>:8000
deploy/linux/install_cron.sh manager      # keep it running: at boot, and checked every minute
```

The database (`data/`) and logs (`logs/comfyfarm.log`, console output in
`logs/manager.out`) stay in the checkout. If the workstation's firewall blocks port 8000,
agents and artists can't reach it: that's the one thing that may need IT.

**The shared folder** (`share.dir`) is how everyone finds the manager without a machine
name in any config. At every start the manager writes `manager.json` (its address) there and
copies the repo's `client/` into it, so the client artists run always matches the manager.
If the manager moves to another machine, start it there: artists and agents follow.

```
/rdo/bank/comfy_farm/
  manager.json       {"url": "http://<manager>:8000", "version": ..., ...}
  client/            comfyfarm_client.py, comfyfarm_panel.py, nuke/ and houdini/
```

### An agent on a Linux GPU machine

**From nothing** (no Miniconda, no ComfyUI yet): make a folder on the machine's own disk,
clone the repo into it and run `install_agent.sh` there. It asks for the manager's
`agents.token` once.

```bash
mkdir -p /softwareLocal/comfyfarm && cd /softwareLocal/comfyfarm
git clone https://github.com/PeterDominik/comfyui-farm.git
bash comfyui-farm/deploy/linux/install_agent.sh       # --name, --port, --token-file, --no-start: see its header
```

- **What it puts in that folder:** `miniconda3/` (conda-forge only, with the envs `comfyfarm` and `comfy`), `comfyui/` at the
  environment file's commit with its torch, and `comfyui-farm/` with its `agent.yaml` (readable by you only; a copy goes to
  `~/.config/comfyfarm/agent-<name>.yaml`).
- **Then it:** brings ComfyUI to the farm's (`comfyui sync`), starts the agent and adds the crontab lines.
- **Checks first:** the driver against `driver_min`, local disk with 40 GB free, show storage and the model libraries visible,
  ComfyUI's port free.
- **Re-running** keeps what's there. The agent is named `<host>-<gpu>` (`tor-flame02-a6000`) unless `--name` says otherwise,
  and everything it prints is also in `install_agent.log`.

**With Miniconda and ComfyUI already there:**

```bash
git clone https://github.com/PeterDominik/comfyui-farm.git <local disk>/comfyui-farm
cd <local disk>/comfyui-farm
deploy/linux/setup.sh agent --conda <local disk>/miniconda3 --comfyui <ComfyUI folder>
```

Edit `agent.yaml` (see `agent.example.yaml`):

- `name`;
- `manager: /rdo/bank/comfy_farm/manager.json` (or the manager's URL), and `token`;
- `comfyui` and `max_inflight` (2 on a 32 GB card);
- `paths.mappings`: none needed where `/rdo/shows` is mounted as is;
- `convert.scratch_dir`: on local disk;
- `comfyui_launch` (optional): how to start ComfyUI. The agent then starts ComfyUI when it
  isn't running and starts it again if it dies. Stopping or restarting the agent leaves
  ComfyUI and its jobs running.

Then:

```bash
deploy/linux/farmctl.sh check agent       # manager + token, ComfyUI and its nodes, storage, scratch, tools
deploy/linux/farmctl.sh start agent
deploy/linux/install_cron.sh agent
```

The agent shows up on the dashboard's worker list once it has checked in and its
ComfyUI's nodes are checked. Logs: `logs/agent-<name>.log`; ComfyUI's output, when the
agent starts it, `logs/comfyui-<name>.log`.

### An agent on a Windows GPU machine

**From nothing** (no Python, no ComfyUI yet; needs **Git for Windows**, whose *Only for me* install needs no admin):
make a folder on the machine's own disk, clone the repo into it and run `install_agent.ps1` there. It asks for the
manager's `agents.token` once, and with `-Always` for your Windows password (see *Keeping it running* below).

```powershell
mkdir D:\comfyfarm; cd D:\comfyfarm
git clone https://github.com/PeterDominik/comfyui-farm.git
powershell -ExecutionPolicy Bypass -File comfyui-farm\deploy\windows\install_agent.ps1 -Always
```

- **What it puts in that folder:**
  - `python\`: Python from python.org, for you only, unless the machine already has the pinned version or `-Python`
    names one;
  - `comfyui\` at the environment file's commit, and `comfyui-env\`, its Python with the farm's torch;
  - `comfyui-farm\` with its `.venv` and `agent.yaml` (readable by you only; a copy goes to
    `%USERPROFILE%\.config\comfyfarm\agent-<name>.yaml`).
- **Then it:** brings ComfyUI to the farm's (`comfyui sync`) and starts the agent.
- **Checks first:** the driver against `driver_min`, a local drive with 40 GB free, `\\rodeofx.com\smb\shows`,
  `B:\comfy_farm\manager.json` and the model libraries reachable, ComfyUI's port free.
- **Re-running** keeps what's there. The agent is named `<computer>-<gpu>` (`wrk59467w-5090`) unless `-Name` says
  otherwise. Everything it prints is also in `install_agent.log`. `-NoStart` stops before starting it.

**With Python and ComfyUI already there** (needs **Python 3.10+** from python.org, tick *Add to PATH*):

```powershell
git clone https://github.com/PeterDominik/comfyui-farm.git D:\comfyfarm
cd D:\comfyfarm
powershell -ExecutionPolicy Bypass -File deploy\windows\setup.ps1 -Agent -ComfyUIDir "C:\ComfyUI_windows_portable"
```

Edit `agent.yaml`:

- `name`;
- `manager: B:\comfy_farm\manager.json`: the shared folder's `manager.json` (`/rdo/bank` is
  `B:\` on Windows), so the agent follows the manager if it moves; or `http://<manager>:8000`.
  And `token`;
- `paths.mappings: [{posix: /rdo/shows, windows: //rodeofx.com/smb/shows}]`;
- `convert.scratch_dir`;
- `comfyui_launch`, optionally, e.g.
  `command: [C:/ComfyUI_windows_portable/python_embeded/python.exe, -s, ComfyUI/main.py, --windows-standalone-build, --disable-auto-launch]`
  with `cwd: C:/ComfyUI_windows_portable`.

Then:

```powershell
.venv\Scripts\python.exe -m comfyfarm agent --check
powershell -ExecutionPolicy Bypass -File deploy\windows\install_startup.ps1 -StartNow
```

**Keeping it running.** `install_startup.ps1` runs `run_agent.ps1`, which restarts the agent if it exits (one per
`agent.yaml`, across login sessions). It does this in one of two ways, neither needing admin:

| | at logon (default) | `-Always` |
|---|---|---|
| How | a shortcut in your Startup folder | a scheduled task every 5 minutes, run whether or not you're logged in (a run while the agent runs ends at once) |
| Screen locked | keeps running | keeps running |
| You sign out | stops | keeps running |
| After a reboot | off until you log in | back within 5 minutes |
| Needs | nothing | your Windows password, kept by Windows with the task (run `-Always` again after changing it), and the *Log on as a batch job* right on that machine; without it, Windows refuses the task and nothing changes |

- **No mapped drives:** the task's background session has none. `-Always` records your network drives (`B:` for
  `/rdo/bank`) in `run\drives.txt`, and `run_agent.ps1` maps any that are missing before starting the agent, so
  `agent.yaml` and ComfyUI keep using `B:\...`.
- **Switching:** `-Always` removes the logon shortcut; `-AtLogon` removes the task and puts the shortcut back.
- **Stop, restart, remove:** `-Stop` stops the agent (with `-Always` it also pauses the task until `-StartNow`), and
  `-Stop -StartNow` restarts it in whichever way is set up. `-Remove` stops it and removes both.

```powershell
powershell -ExecutionPolicy Bypass -File deploy\windows\install_startup.ps1 -Always -StartNow   # whether or not you're logged in
powershell -ExecutionPolicy Bypass -File deploy\windows\install_startup.ps1 -StartNow           # at logon
```

### Artists (Nuke)

Each artist runs this once, then restarts Nuke:

```bash
python3 /rdo/bank/comfy_farm/client/nuke/install_for_me.py
```

It adds one line to their `~/.nuke/init.py` (`--remove` takes it out again). The panel
finds the manager through `manager.json` next to the client. A `COMFYFARM_URL` in
someone's environment wins. Later, a Rez package can put `/rdo/bank/comfy_farm/client/nuke` on
`NUKE_PATH` instead.

### Artists (Houdini)

Each artist runs this once, then restarts Houdini:

```bash
python3 /rdo/bank/comfy_farm/client/houdini/install_for_me.py
```

It writes a Houdini package, `comfyfarm.json`, into each of their Houdini preference folders
(`--version 20.0` names one; `--remove` takes it out again). AI Farm is then in the main menu
bar, and the panel is also a Python Panel tab. A Rez package can set the same instead.

### Artists (Mari)

Each artist runs this once, then restarts Mari:

```bash
python3 /rdo/bank/comfy_farm/client/mari/install_for_me.py
```

It writes a start-up script, `comfyfarm_ai_farm.py`, into their Mari Scripts folder (`~/Mari/Scripts`,
`Documents\Mari\Scripts` on Windows; `--remove` takes it out again). AI Farm is then in Mari's menu bar.

Mari reads that folder only when `MARI_SCRIPT_PATH` is not set, and Rodeo's launcher sets it (Extension Pack,
`rdo_mari_tools`). There the installer writes nothing and says what to do instead: append the client's start-up
folder to the variable, in Mari's rez package or the environment Mari starts in (decision 0351):

```bash
MARI_SCRIPT_PATH=$MARI_SCRIPT_PATH:/rdo/bank/comfy_farm/client/mari/startup
```

Until then, `exec(open("/rdo/bank/comfy_farm/client/mari/startup/comfyfarm_ai_farm.py").read())` in Mari's Python
console adds the menu for the session.

### Artists (Maya)

Each artist runs this once, then restarts Maya:

```bash
python3 /rdo/bank/comfy_farm/client/maya/install_for_me.py
```

It writes a Maya module, `comfyfarm.mod`, into their modules folder (`~/maya/modules`, `Documents\maya\modules`
on Windows, or `$MAYA_APP_DIR/modules`; `--remove` takes it out again). The module puts the client's
`scripts/userSetup.py` on Maya's path, and AI Farm is then in the main menu bar.

Where a launcher starts Maya with `MAYA_MODULE_PATH` set, as Rodeo's rez does, that Maya may not read the user's
folder, and the installer says so. Append the farm's own modules folder to the variable instead, in Maya's rez
package or the environment Maya starts in (decision 0355); its `comfyfarm.mod` names the client by a relative path:

```bash
MAYA_MODULE_PATH=$MAYA_MODULE_PATH:/rdo/bank/comfy_farm/client/maya/modules
```

Until then, this in the Script Editor (Python) adds the menu for the session:

```python
import sys; sys.path[:0] = ["/rdo/bank/comfy_farm/client", "/rdo/bank/comfy_farm/client/maya"]
import comfyfarm_maya; comfyfarm_maya.install_menu()
```

### One machine (standalone, Windows)

The whole farm on one Windows machine, as before: the manager plus an agent for each
ComfyUI in `config.yaml`'s `workers:`.

```powershell
git clone https://github.com/PeterDominik/comfyui-farm.git C:\comfyfarm
cd C:\comfyfarm
powershell -ExecutionPolicy Bypass -File deploy\windows\setup.ps1 -ComfyUIDir "C:\ComfyUI_windows_portable"
deploy\windows\run_gateway.bat          # then open http://localhost:8000
```

As services, with admin rights and [NSSM](https://nssm.cc):

```powershell
deploy\windows\install_services.ps1 -User "DOMAIN\svc_account"          # ComfyUI keeps running as you run it now
deploy\windows\install_services.ps1 -ComfyUIDir "C:\ComfyUI_windows_portable" -User "DOMAIN\svc_account"
deploy\windows\open_firewall.ps1        # TCP 8000, domain network only
```

> **Service account.** ComfyUI reads plates from, and writes renders to, the show share.
> Services running as LocalSystem usually can't reach it, so use a domain account with
> access to both (`-User`).

> **Keep ComfyUI on localhost.** Remove `--listen` from its launch line if you added it.
> Only its agent should talk to it.

### Updating

Run the same commit everywhere: the manager logs a warning when an agent runs another
version, and `/api/v1/workers` lists each agent's `agent_version`. On each machine:

```bash
git pull && deploy/linux/setup.sh manager|agent && deploy/linux/farmctl.sh restart manager|agent
```

On the manager's machine, restart the gateway too, if it runs there
(`deploy/linux/farmctl.sh restart gateway`, see *The gateway*).

```powershell
git pull; deploy\windows\setup.ps1 -Agent; deploy\windows\install_startup.ps1 -Stop -StartNow
```

Queued and running jobs carry on across restarts of either. ComfyUI loads the farm's own
nodes only at startup, so after a pull that changed them its agent takes no new jobs and,
once it holds none, restarts ComfyUI itself (when it starts ComfyUI, `comfyui_launch`).
The Machines page shows *new farm nodes: restarting ComfyUI when idle* meanwhile. Without
`comfyui_launch`, restart ComfyUI by hand. (`standalone` with services:
`deploy\windows\update.ps1`.)

### The farm's ComfyUI

Every farm machine should run the same ComfyUI, so a job comes out the same wherever it
runs. `deploy/comfyui/environment.yaml` records it, from a reference machine:

- ComfyUI's version and git commit, and the launch flags that change results
  (`--use-sage-attention`, `--fast`, precision flags).
- Python, and the packages that matter: torch, torchvision and torchaudio with their CUDA
  build (`2.7.1+cu128`), xformers, sageattention, triton, transformers and the like. A
  package that exists on one OS only (`triton-windows`) is pinned per OS. Same versions
  everywhere is safe on mixed cards: the CUDA 12.8 builds the 5090 needs also run on a
  3090. What each machine needs on top is an NVIDIA driver new enough for that build
  (`driver_min`, 570 for CUDA 12.8). Results can still differ slightly between card
  generations (a 3090 has no FP8 hardware), whatever the packages.
- Every package the farm's node packs name in their `requirements.txt`, at the version the
  reference machine has (decision 0075), the shared packs' too: ComfyUI-RMBG's
  `transparent-background`, `nobg`, `segment-anything` and the rest. The pack's entry lists
  them under `requirements:`. One a pack names only for some platforms (a marker such as
  `; sys_platform == "win32"`) is pinned for the reference's OS only. One the reference doesn't
  have isn't pinned, and snapshot warns: install the pack's requirements there and snapshot
  again.
- The node packs the farm's workflows use: git commit or registry version, and a hash of
  their Python files, so a pack edited in place shows too. Other packs on a machine don't
  count, nor do the packs and models of workflows a machine never gets (`requires`: LTX on
  the 3090).
  Packs live on each machine (`ComfyUI/custom_nodes`), except those in the farm library
  (ComfyUI-Chord).
  A pack is found from the workflow's node classes. One that only adds choices to a core
  node shows in none of them: RES4LYF's `res_2s` sampler and `beta57` scheduler in
  `wan22_i2i`'s KSampler. The manifest names such packs (`node_packs: [RES4LYF]`, by their
  `custom_nodes` folder name), and `snapshot` records them like the others. A worker without
  one says which pack should provide the missing choice.
- The models the farm's workflows name: which library each comes from and its size (not
  its contents). Models come from the two shared libraries only, `/rdo/bank/comfyui` and
  `/rdo/bank/comfy_farm/comfyui` (`B:\comfyui`, `B:\comfy_farm\comfyui` on Windows);
  a copy in ComfyUI's own `models/` folder shadows the library's and shows as a difference.

`deploy/comfyui/extra_model_paths.yaml` is the farm's `extra_model_paths.yaml`, the same
for every farm ComfyUI (studio paths; `B:\` on Windows).

```bash
python -m comfyfarm comfyui snapshot    # on the reference machine, with ComfyUI running: writes environment.yaml
python -m comfyfarm comfyui verify      # on any machine: how its ComfyUI differs (exit 1 when it does)
python -m comfyfarm comfyui sync        # what it would take to bring this machine to it
python -m comfyfarm comfyui sync --apply
```

All read `agent.yaml` for ComfyUI's folder and Python (`comfyui_dir`, `comfyui_python`,
else from `comfyui_launch`) and its address; `--comfyui`, `--python` and `--url` override
them. Review the snapshot's diff before committing it. On Linux,
`deploy/linux/farmctl.sh verify|sync agent [--apply]` runs them with the farm's Python and
the pipeline's Python settings kept out.

**sync** fixes what verify lists that it can fix safely, and says how to do the rest:

- ComfyUI (a git checkout) is checked out at the file's commit.
- Node packs: a git pack is checked out at its commit, or cloned (a copy that isn't a git
  checkout is replaced by one); a registry pack is installed at its version from the Comfy
  registry; a local copy shadowing a pack of the farm library, or a second copy, is moved
  aside. Whatever it replaces goes to `<ComfyUI>/custom_nodes.old/`.
- One `pip install` (from pypi.org; `--index-url` to change it) of ComfyUI's and the changed
  packs' requirements and the file's package pins, with torch, torchvision, torchaudio and
  the packages built for the GPU (xformers, sageattention, flash-attn, triton) held at the
  versions this machine has: pip fails rather than replace them. The pins include what the
  node packs' `requirements.txt` name, which is how a shared pack's requirements reach a
  machine: sync never touches the shared packs themselves.
- `extra_model_paths.yaml` becomes the farm's, with the libraries as this OS sees them; the
  old one is kept as `extra_model_paths.yaml.<date>.bak`.
- A node pack's own Python, which comfy-env builds for SAM3 in its workspace (`~/.ce` on Linux,
  `%LOCALAPPDATA%\Programs\comfy-env` on Windows, `$COMFY_ENV_ROOT` if set, for the user that
  runs ComfyUI), gets ComfyUI's version of `comfy-aimdo` and `comfy-kitchen`
  (`pip install --no-deps`). ComfyUI's code runs in it and imports both, and nothing rebuilds it
  when ComfyUI is upgraded: an old one fails with `No module named 'comfy_aimdo.storage'`.
- Never done, only explained (with the command where there is one): torch & co., the NVIDIA
  driver, launch flags (`comfyui_launch` in agent.yaml), Python's version, models (they live
  in the libraries), and the shared packs of the farm library (every machine's).
- A git checkout with local changes is refused; `--force` discards them.

Without `--apply` it only prints the plan. With it, the machine must be drained on the
dashboard and hold no jobs (it asks the manager; `--no-manager` when the manager is down),
and ComfyUI's queue must be empty. It keeps the agent from starting ComfyUI meanwhile (the
Machines page shows *updating ComfyUI (sync)*), stops the ComfyUI the agent started, does the
plan, lets the agent start ComfyUI again and verifies. Then *Resume* the machine.

#### The manager syncs the machines

On the manager's host, the manager can sync the machines instead, one at a time, the canary
first (`rollouts.order`; decision 0033). Commit the new environment file and update every
machine's checkout first: each machine must have the same version of it as the manager's
host, or it refuses.

```bash
python -m comfyfarm comfyui sync --all                        # every machine, one at a time
python -m comfyfarm comfyui sync --machine tor-flame02-a6000  # this one only (again for more)
python -m comfyfarm comfyui syncs                             # how it goes: each machine's steps, what is left
python -m comfyfarm comfyui sync --cancel                     # no next machine
```

Each machine in turn:

1. The manager drains it, unless it was drained already.
2. Once it holds no jobs, however long they take, the manager tells its agent to sync.
3. The agent does what `sync --apply` does by hand. It puts the hold in place, stops the
   ComfyUI it started, does the steps and starts ComfyUI again. Then it waits until
   ComfyUI's node definitions are read and compares again.
4. Once the manager has checked its ComfyUI again, it resumes the machine, unless it was
   drained before. Then the next machine's turn comes.

The sync stops at a machine, and the machines after it are never touched, when:

- a step fails;
- a workflow the machine could run before can't run after the sync;
- the machine hasn't finished within `rollouts.sync_minutes` (60) of being told;
- with `evals.gate` on, an eval fails on it, or its evals aren't over within `evals.minutes`
  (see *Evals*).

That machine stays drained for you to look at. A machine whose agent refused before
touching anything takes jobs again. That happens with another version of the file in its
checkout, a ComfyUI the agent didn't start, or `envs.managed` off in its `agent.yaml`. The
agent syncs only with `envs.managed` on, as for runner environments. What the sync never
does (torch, the driver, launch flags, models) is listed for each machine, and the sync
goes on. The dashboard's Rollouts panel shows the sync with the rollouts.

Each agent also checks its machine when ComfyUI starts and every `environment_seconds`
(15 min), compares it with its own checkout's copy of the file and tells the manager what
differs. So after the file changes, a machine compares with the new one once its code is
updated. The Machines page marks
ComfyUI's version ✓ (matches) or ≠, and lists the differences under the machine. A
machine that differs keeps taking jobs; missing nodes or models still keep a workflow off
it, as before. `agent --check` lists the differences as warnings.

### Runner environments

The process runner (and later runners) run their jobs in environments the farm builds
itself, never in the pipeline's Python. Each is a folder in `environments/` of this repo, a
small uv project (decision 0024):

| File | What |
|---|---|
| `pyproject.toml` | Python and the packages, pinned; PyPI as the index, and PyTorch's index for torch only (an environment for Linux alone may take PyPI's torch, see *An environment for one system*) |
| `.python-version` | The Python version uv installs (its own, whatever the machine has) |
| `env.yaml` | What it is, and the command that checks a build (`python` is the build's own) |
| `uv.lock` | Every package, with its hashes, for Linux and Windows (or the one system the environment is for). Made with `env lock`, committed |

```bash
python -m comfyfarm env list                  # the repo's environments, and what this machine has built
python -m comfyfarm env lock gpu-test         # after changing its pyproject.toml: needs pypi.org; commit uv.lock
python -m comfyfarm env install gpu-test      # build this machine's copy, check it, make it current
python -m comfyfarm env remove gpu-test       # remove this machine's builds of it
```

Run them with the farm's Python, as for `agent --check`: `env -u PYTHONPATH -u PYTHONHOME
"$(cat run/python)" -m comfyfarm env ...` on Linux, `.venv\Scripts\python.exe -m comfyfarm
env ...` on Windows.

`env install` builds into `data/envs/<name>/<fingerprint>/` (`envs.dir` in `agent.yaml`),
with `uv sync --frozen`: exactly the committed lock. It runs the check in the build and only
then makes it `current`. The build before stays as `previous`, older ones are removed, and
a build that fails leaves `current` as it was. Installing an environment that is already
built does nothing (`--force` builds it again). The first run installs uv itself into
`data/envs/.uv-tool` with pip from pypi.org (or set `envs.uv` to a uv the machine has).

A `uv.lock` that no longer matches its `pyproject.toml` is refused: `env install` and
`env list` say what changed (*LOCK OUT OF DATE*), and CI fails. Lock it again and commit
both files together.

A build with torch takes about 4.6 GB on Linux and 2.9 GB on Windows. uv hard-links packages
from its cache (`data/envs/.uv-cache`), so a second build with the same torch costs little;
if a disk can't, uv copies, and `env install` says so.

#### An environment for one system

`pyproject.toml`'s `[tool.uv] environments` says which systems uv locks the environment for:
Linux and Windows for `gpu-test` and `geo`, Linux alone for `nedo`, whose solver runs nowhere
else (decision 0276), and for `dvd`, whose torch comes from PyPI (decision 0337), as `kimodo` and `actionmesh` take theirs, and for `gnm`
(decision 0361). On another system such an environment is not built, and the farm says
so instead of failing on a missing wheel:

- `env install nedo` on Windows: *nedo is for Linux only (its pyproject.toml's environments),
  and this machine runs Windows: it isn't built here*. `env list` says *for Linux only: not for
  this machine*.
- A Windows machine's agent reports the definitions that run in it as ones it can't run, with
  that reason, and never takes their jobs. Such a definition also asks for the system itself
  (`requires: {tags: [linux]}`: every agent carries its system as a tag).
- `env want` and `env rollout` with no `--machine` go to the machines that run it. A machine
  named that runs another system is refused (*nedo is for Linux only, and wrk59467w-5090 runs
  Windows: leave it out*): its install would fail, and a rollout would stop there.

Two more things `nedo` is the first to do. A package can come from a git repository at one
commit (`[tool.uv.sources] nedo = { git = "...", rev = "<commit>" }`): the lock holds the
commit, and a commit changed without locking again is *LOCK OUT OF DATE* like any other
change. `env lock` and `env install` then need github.com as well as pypi.org, and git on the
machine. And an environment for Linux alone may take torch from PyPI instead of PyTorch's
index: PyPI's torch for Linux is a CUDA build (for Windows it has none, which is why the rule
is there), and `tests/test_envs.py` checks that the locked torch is one.

#### Releases

The manager hands environments to its agents as *releases* in the bank (the farm's shared
folder, `share.dir`, where `manager.json` is; decision 0028). A release is an environment's
four files as committed, with their hashes, and is never changed once published:

```bash
python -m comfyfarm env publish gpu-test      # on the manager's host: into <share.dir>/environments/gpu-test/<fingerprint>/
python -m comfyfarm env releases              # what the bank has, newest first
python -m comfyfarm env install gpu-test --release latest     # on a machine: from the bank, not its checkout
```

`env publish` refuses an environment that isn't locked, whose lock is out of date, or with
changes not committed. `env install --release` copies the release to the machine, checks
every file against its hash, and builds from the copy. The build's `farm-env.json` says
which release it came from. An agent finds the bank through the `manager.json` its
`agent.yaml` names; otherwise give `--bank`. The manager rolling releases out to its agents
by itself comes in the next steps of phase 4.

Each agent tells the manager what it has built: for each environment, its current and
previous build, when each was built and from which release (or its checkout). It reads
them again every 30 s, so an `env install` on a machine shows within half a minute.
`GET /api/v1/environments` lists the bank's releases and what each machine has built; the
same is in `/api/v1/workers` as each machine's `environments`.

#### The manager installs them

The manager keeps what each machine should have of an environment, and each agent's
environment manager makes it so (decision 0030). Set it on the manager's host. Its API
takes this from its own host only, until the farm has API keys:

```bash
python -m comfyfarm env want gpu-test latest                     # every machine: install or update to the latest release
python -m comfyfarm env want gpu-test 30cee042f35be171 --machine tor-flame02-a6000   # one machine, one release
python -m comfyfarm env want gpu-test none                       # remove it
python -m comfyfarm env want gpu-test --forget                   # stop managing it: what is built stays
```

Each agent hears it at its next check-in. It installs from the bank's release (checked
against its hashes), builds beside the current build, checks it, and only then makes it
current. The build before stays as previous, so wanting the previous release again is a
rollback that switches back without building. It waits while a job is running in that
environment. It doesn't try a release that failed on it again until it is told something
else. An environment the manager doesn't name is left as it is.

It is off on each machine until `agent.yaml` says `envs: {managed: true}`. Until then the
agent says it is off. `GET /api/v1/environments` shows what each machine should have
(`wanted`) and what its environment manager is doing about it (`work`: installing,
waiting, failed and why, off).

#### Rollouts

`env want` tells the machines it names all at once. A rollout takes a release to them one
at a time instead: the canary first, then each next machine once the one before has it
installed and checked (decision 0031). The order is `rollouts.order` in `config.yaml`; for
the pilot that's the A6000, then the 5090, then the manager's host. On the manager's host:

```bash
python -m comfyfarm env publish gpu-test             # the release, from the repo as committed
python -m comfyfarm env rollout gpu-test latest      # to every machine, the canary first
python -m comfyfarm env rollouts                     # how they go: running at <machine>, done, failed and why
python -m comfyfarm env rollout gpu-test --pause     # before the next machine (--resume goes on)
python -m comfyfarm env rollout gpu-test --rollback  # the machines it reached go back to what they had
python -m comfyfarm env rollout gpu-test --cancel    # stop; the machines keep what they have
```

A machine whose install fails (a hash, the build, its check), or whose agent has
`envs.managed` off, stops the rollout there: the machines after it never hear of the
release. So does a machine that hasn't the release within `rollouts.step_minutes` (30).
A stopped rollout is rolled back or cancelled; a new one of that environment can start
once it is. A rollout outlives a manager restart. With `evals.gate` on, each machine is
drained when its turn starts and runs the evals of the definitions in the environment once
it has the release; a failed eval stops the rollout there (see *Evals*). `environments/canary-test` is broken on
purpose: its check always fails, so a rollout of it shows one stopping at the canary.

The dashboard's Machines page shows all of it below the machines (decision 0032): a table of
machines by environments, each cell what that machine has current (✓ installed and checked)
or what its environment manager is doing, green when it is what the manager wants, red when
its install failed, with the error under the table; and the rollouts, each machine marked
in order. Hover a cell for where its build came from, its previous build and what the
manager wants. The tab only shows: changes are made on the manager's host, with the
commands above, until the farm has API keys.

### Process runner

Off by default (`process_runner.enabled` in `agent.yaml`; decision 0025). It runs *process
definitions*: a command from this repo, in one of the runner environments above, with a
time limit. A process definition is a `process.yaml` like a workflow's, with this runner
block:

```yaml
limits: {max_minutes: 30}            # stopped after this; default process_runner.default_minutes (60)
writes: {frames: {ext: png}}
runner:
  type: process
  environment: gpu-test              # environments/gpu-test: its current build on the machine
  command: [python, "{definition}/run.py"]
```

`python` first is the environment's Python. The farm fills in `{definition}` (the
definition's folder), `{run}` (the run's folder) and `{job}` (its `job.json`). Nothing of
the command comes from the job, and the definition's fingerprint covers every file in its
folder: a machine with another copy refuses the job.

The command runs in its run's folder (`data/runs/<attempt>/`) and reads `job.json` (also
in `$COMFYFARM_JOB`):

| Field | What |
|---|---|
| `params` | the job's parameters, checked against the definition |
| `input`, `inputs` | the image inputs as the farm resolved them, with `files`: the files to read, in order (a converted EXR or movie's PNGs), and their frame `numbers` |
| `files` | the inputs that are not images, by param (see *Inputs that are not images*): each as the farm resolved it (`takes`, `ext`, `first`, `last`, `bytes`), with `files`, the paths to read in frame order, and their frame `numbers` (`null` for one file). An input left empty is `null`. Only in the job of a definition that has such an input. One the farm reads for the run (`adapt: {to: arrays}`, see *Geometry the farm reads into arrays*) also has `arrays`, a NumPy `.npz` in the run's folder, and `read`, what it holds |
| `output_dir`, `frames_prefix` | where its frames go and what they start with: `<frames_prefix>_00001.png`, ... |
| `writes` | what it writes: `frames` (`ext`), and each other kind its definition says (`file`, see below) with its `dir`, `prefix` and `ext`; `geometry` with the file to write for each of its outputs (see *Geometry outputs*) |
| `events`, `result`, `cancel` | the files it writes and watches (below) |
| `seconds` | its time limit |
| `resume_dir`, `preempt` | a batch job's: where it keeps what it resumes from, and its stop sign (see *Batch jobs*) |

It writes progress to `events` as JSON lines (`{"progress": 0.5, "stage": "frame 2/4"}`).
It can write `result`: an error for the artist if it fails (`{"error": "..."}`), and
`"warnings": [...]` for the job. It stops when the `cancel` file appears. At a cancel or the time limit, it gets `process_runner.grace_seconds`
(15) to stop, then it is killed with what it started. The agent then collects the frames as
it does a workflow's: renamed to the job's names, with a preview movie.

**Other files** (decision 0036). A process that writes something besides frames, such as a
report, says so in its definition: `writes: {frames: {ext: png}, file: {ext: json}}`.
`job.json`'s `writes.file` then gives it a `dir` and a `prefix`. It writes its files there,
each named `<prefix><anything>` (with that extension, when the definition says one). The
farm names them after the job, beside the frames and with their version:
`_comfyfarm_1234abcd_file.json` becomes `abc_0010.gputest_v001.json`, and
`..._file_stats.json` becomes `abc_0010.gputest_v001_stats.json`. A run that writes none
fails, since its definition said it would. Without frames, the files choose the output
folder and its version themselves, in the folder the artist picks when the definition has an
`output_folder` param, as for frames. The job lists all it wrote by kind (`outputs.artifacts`:
`frames`, `file`), and the dashboard shows the files under the job.

Two more kinds take the same route (decision 0037). `movie` is a video (`ext`: mp4, mov,
webm, mkv or avi); in a job that writes no frames its MP4 is what the dashboard plays.
`model` is trained weights, such as a LoRA (`ext`: safetensors, ckpt, pt, pth, bin or
gguf), with each file's size in the outputs. It stays in the job's folder: putting it
where ComfyUI reads models is a step of its own, for later. A new kind is one file in
`comfyfarm/artifacts/`, a subclass of `base.Generic` naming its kind. `geometry` is one too,
with outputs of its own by name: see *Geometry outputs*.

A small supervisor runs each command and keeps its time limit, also while the agent
restarts. An agent that comes back finds its runs again by their folders. A run that went
well leaves nothing behind. A failed run keeps its folder (`log.txt` holds what the command
printed) for 7 days.

`python -m comfyfarm agent --check` lists each process and whether this machine can run it:
with the runner on, its environment has to be built here at this checkout's version
(`env install`).

**One runner at a time on the card** (the GPU claim, decision 0026). A process job waits
while ComfyUI runs the farm's jobs, and the other way round, first come first served. Before
a process runs, ComfyUI frees its models (as *Free VRAM* does). If it can't, because it
has prompts queued that aren't the farm's, the job waits, saying why, for
`claim_wait_seconds` (5 minutes). Then it starts anyway, and the job carries a warning that
it shared the card. The process runner runs one job at a time; ComfyUI keeps
`max_inflight`. ComfyUI's next job after a process loads its models again.

#### The GPU test

`gpu_test` (`workflows/gpu_test`, decision 0027) is the farm's own test of all this: torch
reads the input frames onto the GPU, blurs, inverts or grades them there, and writes PNGs
like a workflow. *Hold GPU memory* keeps that much of the card while it runs. It writes a
report beside the frames, named like them (`<source>.gputest_v001.json`, a `file`): the
card, how much was free when it started, and the most it used.

Phase 3's gate, on each machine:

1. In `agent.yaml`, set `process_runner: {enabled: true}`; restart the agent. `agent --check`
   should say *process gpu_test: its environment is built here* (otherwise `env install
   gpu-test`).
2. Drain the other machines on the Machines page, so the jobs go to this one.
3. Run a ComfyUI workflow (`ltx25_alpha_gen`), so ComfyUI holds its models.
4. Run `gpu_test` on a few frames with *Hold GPU memory* at most of the card: 20 on the 3090,
   28 on the 5090, 44 on the A6000. It should finish with no warning. The Machines page's
   memory tooltip shows ComfyUI freeing its models just before, and the report shows the
   card free.
5. Run the ComfyUI workflow again: it loads its models again, and finishes.

To try a cancel or the time limit, give it *Seconds per frame*.

#### The geometry test

`geo_test` (`workflows/geo_test`, decision 0265) is the farm's own test of files that are not
images, in and out (see *Inputs that are not images* and *Geometry outputs*). It reads an OBJ
and writes it back as a point cloud (PLY), a mesh (USD) and, with *Frames* above 0, a cache of
that many OBJs, one a frame. It uses no GPU and no library, and runs in the `gpu-test`
environment, which every pilot machine has. Like the GPU test it is hidden from artists: the
dashboard lists it under *Tests*, marked "hidden from artists", and the command line runs it.

It has an eval (see *Evals*): a cube in, and its cloud, its mesh and two frames of cache out,
counted. `python -m comfyfarm eval geo_test` on the manager's host runs it on every machine
that may, and with `evals.gate` on, a rollout of `gpu-test` runs it beside the GPU test's.

Step 3's gate, on one Linux and one Windows machine:

1. Update the manager and the agents, and restart them (`process_runner: {enabled: true}` in
   `agent.yaml`, as for the GPU test). `agent --check` should say *process geo_test: its
   environment is built here*. `python -m comfyfarm eval geo_test` passes on each.
2. In the manager's `config.yaml`, set `geometry: {scene_unit: 0.1}` (a decimetre).
3. Put an OBJ on show storage (`workflows/geo_test/eval/cube.obj` will do) and submit `geo_test`
   from the dashboard with its path and *Frames* 4. *Will write* names the first file before
   you submit: `cube.geotest_v001.cloud.ply`.
4. The job finishes with no warning, and its details list a point cloud, a mesh and a cache
   with their paths and, under each, what the farm recorded: `8 points · 1 unit = 0.1 m · Y up`.
   The folder holds `cube.geotest_v001.cloud.ply`, `.mesh.usd`, `.cache.1001.obj` to
   `.cache.1004.obj` and the provenance file, and nothing named `_comfyfarm_…`.
5. Open the USD and the PLY in Houdini (File SOP, or a Sublayer in Solaris): the cube is
   there at the size it went in.

#### The geometry adapter test

`geo_adapt_test` (`workflows/geo_adapt_test`, decision 0269) tests the files the farm writes
itself (see *Geometry the farm writes from arrays*). It reads an OBJ and leaves its points and
faces as arrays in metres; the farm writes a mesh (USD), a point cloud (PLY, coloured by
position), a camera (USD, with a Nuke script) and, with *Frames* above 0, a cache (one USD)
of the mesh swaying while the camera circles it once. It uses no GPU and runs in `geo` itself.
Hidden from artists, like the other tests.

Its eval is a cube in and three USDs, a PLY and a Nuke script out: `python -m comfyfarm eval
geo_adapt_test`, and with `evals.gate` on, a rollout of `geo` runs it.

Step 4's gate, on one Linux and one Windows machine:

1. Update the manager and the agents and restart them. On each machine `python -m comfyfarm
   env install geo` (or `env publish geo` on the manager's host, then `env rollout geo
   latest`): uv finds usd-core's wheel for the farm's Python 3.12, and the check prints the
   versions. `agent --check` should say *process geo_adapt_test: its environment is built here*.
2. `python -m comfyfarm eval geo_adapt_test` passes on each machine.
3. With `geometry: {scene_unit: 0.1}` in the manager's `config.yaml`, submit `geo_adapt_test`
   from the dashboard with an OBJ's path and *Frames* 24. The job's details list a mesh, a
   point cloud, a camera and a cache, each with `1 unit = 0.1 m · Y up`, and the folder holds
   `cube.geoadapt_v001.mesh.usd`, `.cloud.ply`, `.camera.usd`, `.camera.nk`, `.cache.usd` and
   the provenance file: no `.npz` and nothing named `_comfyfarm_…`.
4. In Houdini, load the OBJ and `mesh.usd` side by side (a File SOP for each, or a Sublayer in
   Solaris): the two cubes are the same size in the same place. Play `cache.usd`: it sways
   over frames 1001 to 1024. Look through `camera.usd`: the cube is in the middle of the frame
   and the camera goes around it.
5. In Nuke, *Import outputs* on the job (or paste `camera.nk` and read `mesh.usd` and
   `cache.usd` with ReadGeo): through the camera, the cube sits where Houdini shows it.
   `cloud.ply` is for Houdini, and for Nuke 17 and later, whose GeoImport reads a PLY; the
   classic ReadGeo reads none.

#### The geometry read test

`geo_read_test` (`workflows/geo_read_test`, decision 0273) tests the files the farm reads
itself (see *Geometry the farm reads into arrays*). It takes a geometry file (USD, OBJ, PLY or
GLB) and, if wanted, a cache and a camera. The farm reads each into arrays in metres, the
process hands the same arrays back, and the farm writes them as USD in the studio's unit (a
point cloud as PLY): what comes back sits on what went in. It opens no geometry file itself,
uses no GPU and runs in `geo`. Hidden from artists, like the other tests.

Its eval is a square of cloth and a camera from a Z-up scene in centimetres
(`workflows/geo_read_test/eval/`), three frames of each, with a mesh, a cache, a camera and its
Nuke script out: `python -m comfyfarm eval geo_read_test`, and with `evals.gate` on, a rollout
of `geo` runs it.

The gate of step 7's first part, on one Linux and one Windows machine (they have `geo` from
step 4, and nothing new is installed):

1. Update the manager and the agents and restart them. `agent --check` should say *process
   geo_read_test: its environment is built here*.
2. `python -m comfyfarm eval geo_read_test` passes on each machine.
3. Export a mesh from Houdini as USD (a USD ROP, or Solaris) and submit `geo_read_test` from the
   dashboard with its path as *Geometry*. Load the original and
   `<name>.georead_v001.mesh.usd` side by side: the same size, in the same place. The job's
   details say how the file was read (`read from garment.usd: 1 unit = 0.1 m (as the file
   says), Y up`); a warning says so when the file's unit isn't the studio's.
4. The same with an animated mesh as *Cache* (one USD, or `body.####.obj 1001-1024`) and the
   shot's camera as *Camera*: `cache.usd` moves as the original does over the same frames, and
   through `camera.usd` the picture is the one through the original camera.

What step 3 said of Rodeo's own USDs (Peter, 7 December): Houdini's USD ROP says
`metersPerUnit = 1` of a decimetre scene, so the mesh came back ten times too large, with the
warning. With `geometry: {scene_unit: 0.1, usd_unit: studio}` in the manager's `config.yaml`
(decision 0279) it comes back the same size, and the job's details say `1 unit = 0.1 m (the
studio's scene unit, the file says 1 unit = 1 m)`. A Solaris shape LOP (Cone, Sphere, Cube)
writes a shape with no points, which the farm refuses: make polygons in SOPs and bring them in
with a SOP Import.

#### Batch jobs

A process definition that says `class: batch` (decision 0063) is for long jobs such as
training. Only process definitions may: a batch job is stopped and resumed, which a ComfyUI
graph or an API request can't do.

- **It waits behind artists' jobs.** The queue puts every artist's job first, whatever a batch
  job's priority. A batch job takes only a free GPU, and nothing is prepared ahead behind one,
  since it may hold the card for hours.
- **Its resume folder.** Each batch job has one, in its output folder and named like its
  outputs: `abc_0010.batchtest_v001.resume/`. The agent makes it before the run starts, and
  `job.json` names it (`resume_dir`). The command keeps there what it needs to go on: a
  checkpoint, the step it is at. The manager removes the folder when the job ends, however it
  ends; the job's details on the dashboard show it while the job is active.
- **Preempted.** When the farm wants its GPU, the agent writes the `preempt` file `job.json`
  names. The command saves what it resumes from into its resume folder and exits. After
  `process_runner.preempt_seconds` (2 minutes) it is stopped as at a cancel, and goes on from
  what it saved last. Once asked, the run counts as preempted however it ends, unless it is
  cancelled; its time limit stops counting.
- **Queued again, not failed.** A preempted job goes back to the queue and isn't counted as a
  failed attempt. Its next run, often on another machine, finds what it saved and goes on.
  Its timeline says *Preempted* and why; its details say how many times.
- **Its outputs.** Frames a run writes stay in the output folder for the run that finishes.
  Every other kind of output (`writes.file`, `model`, ...) is cleared when a run starts, as
  for any job, so the run that finishes writes it. What a run needs to go on belongs in the
  resume folder.
- **When the farm wants its GPU**, with `batch: {preempt: true}` in the manager's config. Off
  by default: batch jobs finish where they are, and an artist's job waits for a free GPU.
  - **An artist's job that finds no free GPU** stops one batch job (decision 0064). It is on a
    machine that may run the artist's job and has nothing else on its GPU, the fastest for the
    job, as placing jobs ranks them. The artist's job waits for that GPU, its stage saying so,
    rather than being prepared ahead behind another artist's job. One batch job stops for each
    artist's job. A batch job never stops for another batch job, nor for an API job, which
    needs no GPU.
  - **A drained machine** stops its batch jobs, so they go on elsewhere. Rollouts and syncs
    drain machines too.
  - A batch job asked to stop that hasn't after 10 minutes (its agent didn't hear, or can't) is
    left to run, and the artist's job is placed as if it weren't there.

A job whose machine stops checking in is queued again as any job is, and goes on from what it
saved last.

`batch_test` (`workflows/batch_test`) is the farm's test of it. It counts steps, one every
*Seconds per step*, holding *Hold GPU memory* of the card. It saves where it is every *Save
every* steps and when it is preempted. Its report (`<source>.batchtest_v001.json`) lists each
run: the machine, its card, the steps it did and how it ended. To try it, with `batch:
{preempt: true}`:

1. Submit `batch_test` (Python Local › Tests) on any image of `rnd`, with 300 steps.
2. At step 40 or so, drain its machine on the Machines page.
3. Within seconds it stops and is queued again: its stage says *preempted*, and another
   machine takes it and goes on from where it stopped.
4. When it's done, its report lists two runs on two machines, and its resume folder is gone.
5. Resume the drained machine.

And with an artist's job, on two machines (drain the others):

1. Submit `batch_test` with 300 steps. Say machine A takes it.
2. Submit `gpu_test` on a few frames with *Seconds per frame* 5: machine B takes it.
3. Submit `gpu_test` again with *Seconds per frame* 30. No GPU is free: its stage says it waits
   for A, the batch test stops there within seconds, and this job runs on A.
4. The first `gpu_test` ends on B, and the batch test goes on there from where it stopped.

### How the manager and agents work together

- **Agents only ever call the manager** (`/api/v1/agent/...`), so GPU machines need no
  open port and the manager needs no list of them. An agent checks in every few seconds;
  one that stops for `farm.lost_after_seconds` (5 minutes) has its jobs queued again for
  the others.
- **A job goes to the fastest free GPU for it:** machines rank by how fast their GPU type
  ran the job's workflow before, for the job's size (the run times below, the *Run times*
  tab's #), so LTX goes to a free 5090 before a free A6000 though the A6000 has more VRAM.
  Machines whose GPU type hasn't run the workflow yet come after those (they get it when
  the faster ones are busy, which times them too), by VRAM (or by `agents.order` in the
  manager's config, then VRAM); a workflow that has never run goes to the biggest GPU
  first. Each job goes to the best machine that is free and can run its workflow; the next
  job to the next machine. Only when every GPU is busy does a machine get a second job,
  prepared ahead of its current one (the best machine first). The Machines page's # is the
  order for a workflow without run times. Machines whose ComfyUI lacks a workflow's nodes or
  models don't get it, nor do machines its manifest's `requires` keeps it off (too little
  VRAM: the LTX workflows need 32 GB, so the 3090 never gets them; missing tags). A job
  no machine may take now waits in the queue, saying why, and runs once one checks in.
- **Warm models:** between equal cards (two 5090s), the one that last ran the workflow,
  with its models still loaded, gets the job. A faster free card still comes first.
- **Drain:** *Drain* on the dashboard's Machines page lets a machine finish what it holds
  and take no new jobs (before working on it, or restarting it) until *Resume*. It lasts
  across manager restarts. With `planned_drain.enabled` it asks when: now, or from a time,
  until which the machine takes only jobs that should be done by then (see *A drain for a
  time*).
- **Health checks:** with `health.enabled`, each agent checks its own machine (scratch
  folder, storage, GPU), and one that fails takes no new jobs until a check passes (see
  *Health checks*).
- **Trials:** with `trial.enabled`, a machine that is new, that failed its health check and
  passes again, or that was at fault runs its evals before it takes artists' jobs (see *A
  machine's trial*).
- **ETAs:** every finished run is timed per workflow and GPU type (an RTX 5090, whichever
  machine it's in), with its size: the frames it read, or a texture batch's tiles. Its
  time includes converting its inputs. From the recent runs the manager fits an overhead
  plus a time per frame, so a 200-frame job is expected to take longer than a 50-frame
  one, and the 3090 longer than a 5090. It then walks the queue the way jobs are handed
  out (best free GPU, then one prepared ahead, then whichever frees first) to say when
  each job will be done and which machine should take it. A workflow that hasn't run on a
  GPU type yet goes by its runs on the others; one that has never run has no ETA. The
  *Run times* tab lists them.
- **Paths travel as studio paths** (`/rdo/shows/...`) and each machine maps them its own
  way (`paths.mappings` in its config), so Linux and Windows workers mix. Inputs are
  converted on the agent that runs the job, in its own scratch folder.
- **Everything the farm writes is readable by everyone:** on Linux, agents add read
  permission for all to the output files and folders, whatever ComfyUI's umask. On
  Windows, the share's permissions apply.
- **Restarts:** a restarted agent follows its jobs again in its ComfyUI's queue and
  history. While the manager is down, agents finish what they hold and report it when the
  manager is back.

## Using it

**Dashboard:** the address in `manager.json` (e.g. `http://wrk1125l.rodeofx.com:9090`). It is in
Rodeo FX's look, light by default; the sun and moon in the header switch to the dark theme,
remembered in that browser. Its font, Sharp Grotesk, is licensed to Rodeo and not in the repo:
copy every file of the `Web/WOFF2` folder of Rodeo's Sharp Grotesk package
(`SharpGroteskBold-10.woff2`, `SharpGroteskMedium-15.woff2`…, as they are named there) into
`<share.dir>/fonts/`, and the manager serves them. Without them the page uses the machine's fonts
(decisions 0080, 0081). Its tabs are what an artist needs (Submit, Batch, Automate, Queue), then *Admin*, which
holds the farm's own pages behind one switch: Machines and Run times, Usage and Spend, Policy and
Alerts (decision 0083). Admin opens the page last open there; the old links (`/#machines`,
`/#usage`…) still open each page. The header has the logo on the left, the tabs in the middle and
the user, alerts, live and theme on the right. Submit and Automate, which are forms, sit in the
middle at up to 1,440 px; Batch, the Queue and Admin, which are tables, take the window's full width
(decisions 0199, 0211). Under about 1,400 px the tabs get a row of their own.

- **Submit:** pick the provider, the task and the workflow (ComfyUI Local › Masking › SAM3; see
  *Menus: providers and tasks*), fill in the form, check the destination line, submit. The
  farm's hidden workflows (its GPU and geometry tests) are listed too, marked "hidden from artists". An input
  takes a path or a ShotGrid Version link (see *ShotGrid Version links*). A link to
  `/#submit?workflow=<name>&input=<path or Version link>` opens the form filled in, its provider
  and task picked. *Find a workflow…* searches every workflow's name, description, task and
  provider (↑ ↓, Enter). Under the pickers, the picked workflow alone, as on Batch and in the
  Nuke and Houdini panels (decision 0253): its picture on the left (see *Workflow pictures*;
  tagged *Off-site* or *Hidden from artists*), where it is in the menus, its name and what it
  does on the right, and its form under them. In the Workflow menu the ones artists see come
  first, then those hidden from them.
  **Every input is A path or A placeholder** (decision 0299), as on the panels and Houdini's node:
  an image input, or one that takes geometry, a cache or a camera, has the two buttons over it. A
  path is the default. An input of one image given a sequence or a movie gets a Frame row (First,
  Middle, Last or a number), sent after the path. A placeholder names a publish, looked up when the
  job is planned and submitted: its rows are those of the A3 board, from the farm's menus (*A
  placeholder's menus*):

  | Row | What it is |
  |---|---|
  | Context | a show and an asset, a sequence or a shot, picked as in Publish to. The dashboard has no scene, so no Current: an input starts from its own context of last time, else the last one used on this dashboard. Each input has its own |
  | Type | the types the context has published, with how many publishes of each |
  | Publish | one menu per token of the type's naming template (`{element}.{colorspace}.{distortion}.{variant}` for a plate), each listing what the context's publishes use given the tokens before it; a token only one value fits is filled in. Empty is its default (`defVariant`), but the flow's mandatory ones. A type no flow names has one menu of its names |
  | Version | Latest and Latest approved, each with the version it takes now, then every version with its status and who published it. ↻ asks ShotGrid again |
  | Frame, Frames | Frame for an input of one image; Frames for the others, empty for all the publish's frames (a cache: its own keys) |
  | Only files named | part of a file's name, for a publish of several files |
  | Reads | what the farm's lookup finds now (*Placeholders at submit*) |

  *At submit, the farm looks up* beside the form says what each input gives the farm, and the
  destination line what each placeholder read. A placeholder that names no publish yet says why
  there, and Submit refuses with the same words. Each input's mode and rows are kept per workflow
  in the browser; a path never is. Batch keeps paths.
- **Batch** (Batch Submit): many jobs from one table, e.g. one per Version of a ShotGrid playlist, or
  of a ShotGrid query (the latest `mp01` plates of a sequence; see *Batch Submit*), in three
  steps: the workflow, picked as on Submit; where the rows come from; then the table of jobs.
- **Automate** (while `shotgrid.automate.enabled` is on): a Daiquiri Automate that runs a workflow
  when a Version changes status, built in four steps, tried on a Version and published to
  ShotGrid; *Published* lists the farm's on every show (see *Automates*).
- **From ShotGrid:** `/#shotgrid` opens the AI Farm button for the bookmarks bar, and how to
  drag Versions and Playlists here or right-click them in ShotGrid (see *ShotGrid right-click*).
- **Queue:** everyone's jobs, live, with how many machines are online, where each runs and what: its
  provider (ComfyUI Local, Python Local, fal.ai…, as Submit's Provider menu names it; decision
  0201), then its workflow, as on Submit (decision 0211), and the machine it runs on (for a queued
  job, → the machine expected to take it). *Wait* shows its place in the queue and when it should be
  done, or the time left once running. Click a row for input/output paths (copy buttons), the
  preview movie (▶ in the row: it has one; see *Preview movies*), warnings, errors with traceback,
  *Run again* and *API JSON*, and on a finished job *Publish…* and, once the farm's graph has published it,
  *Dispatch template…* (see *Publishing*).
- **Admin › Machines:** each GPU machine, in the order they get jobs of a workflow without run times (#): whether it takes jobs, its GPU and
  free VRAM, its jobs, versions, and any workflow it can't run (a missing node pack or model)
  and why, folded under one line that opens on a click and stays open as the page updates. *Uptime* and *Job success* over the last 30 days (see *A machine's last 30 days*). *Drain* / *Resume* per machine. Below them, *GPU history*: each GPU's use and memory
  over the last hour, 6 hours, day or week (see *GPU history*).
- **Admin › Run times:** how long each workflow takes on each GPU type, what the ETAs come from, and
  the order free GPUs get its jobs in (#: fastest first).
- **Admin › Usage:** jobs, GPU hours and failures over the last 7, 30 or 90 days, per day, show,
  definition or machine (see *Usage*).
- **Admin › Spend** (while an outside provider is on) and **Admin › Policy** (while policy is on):
  what paid jobs cost against each show's cap, and the rules in force (see *Outside providers* and *Policy*).
- **Admin › Alerts** (while alerts are on): what needs a person, and the latest cleared. While any
  alert holds, a red chip in the header says how many, on every tab, and opens this page (see *Alerts*).

**Python / CLI** (`client/comfyfarm_client.py`, or download it from
`http://<farm-machine>:8000/client.py`):

```bash
export COMFYFARM_URL=http://comfyfarm01:8000
python comfyfarm_client.py workflows
python comfyfarm_client.py catalog show=bri3        # the menus, and what bri3 may not use
python comfyfarm_client.py submit ltx25_alpha_gen \
    "input=/rdo/shows/<show>/.../<shot>.preprocess.%04d.png 1001-1158" --wait
python comfyfarm_client.py list --mine
python comfyfarm_client.py cancel 3f2a9c1e
python comfyfarm_client.py publish 3f2a9c1e step=lay --dry-run
```

```python
import comfyfarm_client as farm
job = farm.submit("ltx25_alpha_gen", {"input": ".../plate.%04d.png 1001-1158"})
job = farm.wait(job["id"])                  # call from a thread inside a DCC
farm.output_pattern(job)                    # /rdo/shows/.../<shot>_alpha_v001.%04d.png
farm.outputs_of(job)                        # each thing it wrote: frames, maps, a camera, a mesh, a movie ...
```

**Nuke:** see [Nuke panel](#nuke-panel) below.

### Nuke panel

The AI Farm panel is the dashboard's Submit and Queue inside Nuke, and publishing
(*Publishing* below). The farm's machines, its address and the dashboard itself are on the
dashboard (decision 0253); the panel only says, above its tabs, when it can't reach the farm. The form is built from the farm's workflow list, so it has the same fields as
the web page and picks up manifest changes without a client update. It shows the same live
destination line. Nuke stays usable while jobs run, and each finished job's outputs are
imported next to its source (*Import outputs* below). Jobs are submitted from the form, or
from an AI Farm node (*AI Farm node* below).

**Finding a workflow** works as on the dashboard: type in *Find a workflow* (each word is
looked for in the name, label, description, task and provider) and pick from the list under
it, with ↑ ↓ and Enter or a click; or use *Provider*, *Task* and *Workflow*. Under them, the
picked workflow alone, laid out as on the dashboard (decision 0253): its picture on the left,
where it is in the menus and what it does on the right, its fields under them. The fields are in
sections, as a Houdini node's folders (decision 0302): each input under a heading with its name,
the primary input first; then *Settings*, the other fields and the job's name; then *Publish*, with
*Publish when done* and its fields. Every row's name is in one column, a placeholder's rows too. Pictures
are each workflow folder's `thumbnail.webp` (`GET /api/v1/workflows/<name>/thumbnail`, the
client's `thumbnail(name)`), asked for in the background and kept for the session. A Qt
without the WebP image plugin (Houdini's) asks for them as PNGs (`?format=png`, the client's
`thumbnail(name, fmt="png")`); the manager makes those with OpenImageIO. With a farm too old for the
menus, the panel lists the workflows plainly, as before. Houdini's panel is the same.

**Few lines, the rest on hover** (decision 0359): the card under the menus shows the workflow's first sentence and a
word for what is wrong (*Off-site*, *Not on this show*, *Not ready on* the machines that can't run it yet); the whole
of it, each machine's problem included, is the card's tooltip. *Will write* is one line and the run's time; earlier
versions, conversions, the other inputs and the plan's notes are its tooltip (the ⓘ is amber when a note is among
them). A paid job's cost stays in sight. The dashboard's Submit tab does the same: help lines are their fields'
tooltips, and the preview's details fold under *Details*.

**Every input is A path or A placeholder** (decision 0297), as on Houdini's node: a menu before
each input that takes images, geometry, a cache or a camera. Nuke starts each input as A path,
Houdini's panel as A placeholder; the panel remembers each input's choice and rows per workflow.

- **A path** is a file, a sequence or a movie, typed, browsed or From selected. On an input of one
  image (a Reference image) given a sequence or a movie, a **Frame** row picks First, Middle, Last
  or a number, sent after the path (`…/ref.%04d.exr middle`, decision 0296).
- **A placeholder** names a publish, which the farm looks up when the job is submitted (decision
  0295). Its rows, in the input's section:

  | Row | What it is |
  |---|---|
  | Context | Current: the session's shot or asset (`RDO_CURRENT_*`), greyed, as it is each time the form is checked. Custom: a show, then an asset, a sequence or a shot from ShotGrid's lists, this input's own |
  | Type | the context's publish types, with how many publishes of each |
  | one row per token | the type's naming template, as PlaceholderRdo has it (decision 0293): `{element}.{colorspace}.{distortion}.{variant}` for a plate. Each menu lists what the context has published, given the tokens before it, and a token that only one value fits is filled in. A token left empty is its default (`defVariant`), but the flow's mandatory ones. A type no flow names has one Publish menu instead; before a Type is picked there is neither (also on Houdini's node) |
  | Version | Latest or Latest approved (each with the version it takes now), or a version, with its status and who published it |
  | Frame / Frames | an input of one image: First, Middle, Last or a number. The others: the frames to use, empty for all; a cache's start as the script's (Nuke) or the playbar's (Houdini) |
  | Only files named | part of a file's name, when the publish has several |
  | Reads | what the farm finds for it now: *✓ plate mp01.acescg.undistorted.main v012 (approved) · 1001-1084 (84 frames)*, or why not |

  The menus come from ShotGrid through the farm, in the background, and are kept for the session
  (↻ asks again). The form sends the farm the reference (`publish: project=drb3 sequence=306025
  shot=306025_0430 type=plate name=mp01.acescg.undistorted.main version=approved`), and the job
  keeps the version the farm found then. A placeholder that names no publish yet says why in the
  destination line, and Submit refuses with the same words. The farm needs `shotgrid.placeholders`
  and `publish.lookup` switched on (*A placeholder's menus*, *Placeholders at submit*).

**Create placeholders** (next to *Create node*, also *AI Farm ▸ Create placeholders…*) adds
the Read nodes a publish template is built on, named as publishing expects for the chosen
workflow: `Placeholder_Input_<input>` for each image input (reading what the form has for it,
so the slapcomp can be built on the real plate) and `Placeholder_Output_Comfyui` for the
result (empty until a job fills it). Reads already named so are kept, not duplicated. Build
the slapcomp on them and save it with *Save as Nuke Publish Template…* (*Publish templates*
below): every publish, from the panel or a Daiquiri Automate, points them at the job's files.

**Import outputs** (a finished job's right-click menu, a double-click on it, *AI Farm ▸ Import
a finished job's outputs…*, and by itself when *Import the outputs when my jobs finish* is
ticked) makes the node each of the job's files needs (decision 0274), in a row next to the
node its input came from:

| The job wrote | Nuke | Houdini |
|---|---|---|
| frames, a still | a Read | a File COP in `/img/comfyfarm` |
| texture maps | a Read per map | a File COP per map |
| a movie | a Read | nothing: copy its path from the job's menu |
| a camera (`.usd` with its `.nk`) | the `.nk` pasted: an animated Camera | a Sublayer in `/stage` |
| a mesh, a cache or a point cloud, USD | a ReadGeo | a Sublayer in `/stage` |
| a mesh or a cache, OBJ (a cache is a file a frame) | a ReadGeo | a File SOP in a geo object in `/obj` |
| a point cloud, PLY | a GeoImport in Nuke 17 and later; before that nothing | a File SOP in a geo object in `/obj` |
| a GLB | nothing | a glTF SOP in a geo object in `/obj` |
| anything else (a report, weights) | nothing | nothing |

A node that already reads a file is selected, not made a second time, so the button is safe
to press again. What gets no node is said in the panel's message line with the reason
(*Not imported: the point cloud (this Nuke reads no .ply file; Nuke 17's GeoImport does, and
Houdini)*), and the rest is imported all the same, also when Houdini refuses one node: the
message gives what Houdini said. Geometry comes in as the farm wrote it, in the studio's scene
unit: nothing is scaled. A ReadGeo of a USD has every item of the file loaded, as Nuke's own
load dialog has them; pressing the button again loads one that holds the file and nothing of
it, and leaves one whose items the artist picked. Each node's label (Nuke) or comment (Houdini) names
the job and the output. In Houdini the Sublayers are left unwired, for the artist to place in
the stage. From Python it is `comfyfarm_nuke.import_outputs(job)` or
`comfyfarm_houdini.import_outputs(job)`, which return the nodes, what was imported and what
was left out.

**Install:** each artist runs `python3 /rdo/bank/comfy_farm/client/nuke/install_for_me.py`
once and restarts Nuke (*Deploying → Artists*). The manager keeps that copy of the client
up to date, and the panel finds the manager through the `manager.json` next to it.

The panel works in Nuke 13 to 15 (PySide2) and Nuke 16+ (PySide6), and needs nothing
installed: the client is standard library only.

### Houdini panel

The same panel in Houdini (AI Farm > Open panel, or an AI Farm Python Panel tab), from the
same `client/comfyfarm_panel.py`; only what touches the scene differs (decision 0091):

- **From selected** takes the selected render ROP's image (Mantra, Karma, USD Render,
  RenderMan, Composite), a Fetch's source ROP, or a File COP's file, with the ROP's frame range.
  `$F4` and other frame expressions become the farm's `%04d`.
- **From selected on an input that takes geometry, a cache or a camera** exports the selected node as
  the USD the job reads (decision 0275) and fills in its path:

  | Selected | Geometry | A cache | A camera |
  |---|---|---|---|
  | a SOP, or a geo object (its display SOP) | its polygons at the current frame | the same over the playbar's frames | no |
  | a camera object | no | no | its place and lens over the playbar's frames |
  | a LOP | its stage as it stands | its stage, when it doesn't change over time | its one camera |

  The file is written beside the scene, `<scene folder>/comfyfarm/<scene>/<node>.<date_time>.usd`, so
  save the scene on show storage first; each export is a new file, and none is removed. A SOP is
  written in world space, in the scene's unit, with its point colours and its pins (Vellum's
  `pintoanimation` point attribute, an int or a float, as a primvar a point; decision 0284); a point
  cloud when it has no primitive. The panel's message says what was written (*Exported /obj/coat/OUT to … (12,480 points,
  12,300 faces, 48 frames).*) or why not and what to do: packed primitives, as an Alembic loads, need
  an Unpack SOP first; curves and volumes a Convert SOP; a cache keeps its number of points; a LOP
  that changes over time is written with a USD ROP and picked with **Browse…**, or exported from the
  SOP it comes from. Nothing is cooked through a ROP and no node is made. From Python it is
  `comfyfarm_export.export(node, "geometry")` (or `"cache"`, `"camera"`), which returns the field's
  text and what was written.
- **Import outputs** (*Nuke panel* above has the table) gives a finished job's frames a File COP
  in `/img/comfyfarm` (one per map for texture jobs), each USD it wrote (a camera, a mesh, a
  cache) a Sublayer in `/stage`, and an OBJ or a PLY a File SOP in a geo object in `/obj`. The
  job's menu in the Queue also has **Open in RV**, which plays the frames.
- **Import material ▸ Karma ▸ UV ▸ This network / Solaris Stage** (a texture job's menu in the Queue,
  CHORD or Tatami; or *AI Farm ▸ Import a texture job's material...*) wires the maps into
  a Karma Material Builder (MaterialX Standard Surface; decisions 0340 and 0343): base colour, roughness,
  metalness, and the normal through a Normal Map. UDIM tiles are read with `<UDIM>`. The height map
  drives the builder's Displacement node, wired to its displacement output at that node's scale
  (check it for the asset); the AO is on an image node, not connected. *This network* is where
  the Network Editor is: `/mat`, a Material Network or a Material Library (a LOP network gets a
  Material Library; anything else `/mat`). *Solaris Stage* makes a Material Library in `/stage`,
  after the display node when it ends the chain. Assign the material yourself.
  **Import material ▸ Karma ▸ Triplanar ▸ …** reads each map with a MaterialX Triplanar
  Projection instead, projected in object space through one `texture_scale` node (decision 0344).
  It reads the first UDIM tile, and bumps its normal from the height map, leaving the normal map out.
  **Import material ▸ Arnold ▸ …** makes the same in an Arnold Material Builder (HtoA; decision 0348):
  Arnold Images (`<udim>` tiles), an Arnold Normal Map, the height into the material's displacement
  (set its height on the object, `disp_height`), and for triplanar an Arnold Triplanar a map whose
  Scale follows the first one's.
- **Create node** makes an AI Farm dispatch node in the ROP network, wired from the selected
  node (decision 0092). Select the slapcomp (`dispatch_nuke_rdo`) to run the AI job after it, or
  the renders' merge to run it beside the slapcomp; Tractor submits it with the renders. Needs
  Automates on (`shotgrid.automate.enabled`) and the graph's `input` parameter (below). A path in
  the form's input field, typed or taken with From selected, becomes the node's **A path** as it
  stands; with the field empty the node starts as **A placeholder** (below). An input the form
  has as A placeholder fills the node's placeholder rows: its context, Type, the name's tokens,
  Version, Frame, Frames and Only files named (decision 0298).
- **Right-click in a ROP network ▸ AI Farm ▸ Provider ▸ Task ▸ Workflow** does the same
  without the panel, as Nuke's node graph does (decision 0232). It is Houdini's Tab menu, so
  typing a workflow's name finds it too. Opened on a node's output, the node is wired after that
  node; opened on empty space, after the selected ROP, else left where the menu was opened.
  Nothing is asked: the node is the form, and says what it still needs.
  The menu's entries are shelf tools the client writes from the farm's menus (for the session's
  show) into your Houdini preferences, `toolbar/comfyfarm_workflows.shelf`, so they are there when
  Houdini starts. They are written again when the panel connects, from **AI Farm ▸ Refresh the
  workflows menu**, and from the menu's own **Refresh this menu from the farm**, which is all a
  new install has until it is picked once. A workflow the farm dropped stays listed until Houdini
  restarts, and says so when picked. When the menu Houdini had lacked any of the farm's workflows,
  or still lacks one after loading the file, **Refresh** says which, and what Houdini has instead
  (not loaded, loaded from another file, another label or submenu).
- **Right-click a ROP ▸ AI Farm: add an AI node after this…** shows the same tree in a dialog
  (decision 0210): a node's own right-click menu can't nest entries that change with the farm.

#### The AI Farm dispatch node

A `dispatch_graph_rdo` named `aifarm_<workflow>` running the farm's Houdini graph,
`comfyfarm_houdini` (`shotgrid.automate.houdini_graph`; Daiquiri's `comfyfarm_trigger` is left as
it is, decision 0198). The node is a form (decision 0231): its AI Farm folder comes right after the
pipeline's Context folder, which a placeholder's Current context is (decision 0290), and reads like
the panel's submission form; the pipeline's Graph folder (the graph's path and its option rows) is
hidden, because the farm writes those from the form.

| In the AI Farm folder | What it is |
|---|---|
| Header | the workflow's name as a heading and its description under it, as the panels and the dashboard name a workflow (decision 0260). No picture: Houdini's parameter pane shows text only. A node made before keeps its old Workflow row until it is made again |
| Input | where the frames come from (the table below) |
| Its other inputs | a section for each of the workflow's other inputs, images or files (a reference image, a mask, NeDO's body cache), named after it: A placeholder or A path, as the Input (decision 0290, below) |
| Settings | the workflow's own settings as fields (a prompt, a threshold, the output folder), filled from the panel's form; `*` marks one the workflow needs. The submit stops on any field or input marked `*` left empty, with the farm away too |
| Publish | **Publish when done** and its fields, as in the panel: the result is published through Daiquiri once the AI job is done. **Publish to the node's Context** (ticked on a new node) publishes to the asset or shot of the node's Context folder, the one context the job runs in (decision 0246). Unticked: Show, Type (Asset, Sequence or Shot) and Name, with a menu of the show's assets, sequences or shots; a Name left empty is still the node's Context, and the Show goes only with a Name. Then Step, Nuke template, Description and Dry run. A workflow the farm can't publish says so there. Where the farm's own publish graph publishes that destination (decision 0328) there is no Nuke template: a line says the road, **Outputs** says in a line what is published and under which names, **Dispatch template** is a tick of its own in a folder of its own after Publish (decision 0335), greyed until *Publish when done* is ticked, **Template** names the one picked, and **Outputs and template…** opens the panel's own fields for both, for the shot or asset the node publishes to. What they ask is kept on the node, saved with the scene, and goes into the options the farm writes. Ticked with no template picked, the submit stops and says so |
| Plan only | the graph's `--dryRun` (decision 0236): the graph job looks up its input, asks the farm whether it would take the job and its publish, says what it found in its Tractor log, and queues nothing. The jobs above still run. For the first submit of a new set-up |
| Check | what Tractor's submit would refuse in this node, said now |

The fields can be changed on the node at any time. When Tractor submits, the pipeline runs the
node's check first: the farm reads the form and writes the node's options, and anything it
refuses (a required setting left empty, a character the graph can't take, an input the node
can't work out, a Publish when done that would go to a show, asset or shot ShotGrid doesn't have,
decision 0255) stops the submit and shows in the Tractor node's Errors, with a link to this
node. With the farm away, a form that hasn't changed since the farm last wrote its options is
submitted as it is; a changed one is refused until the farm answers. Nodes made before this
keep their rows in sight and are left alone: make them again to get the form.

The node has two inputs (decision 0237), and reads nothing off the nodes above it: a wire only
says which jobs run first.

The node is made for every workflow the show's policy allows (decision 0277). Its Input feeds the
workflow's main input, whatever its name; a workflow that takes no input (a prompt alone) has no Input
section, and its job takes its show and shot from the node's Context.

| Input | What the farm gets |
|---|---|
| A placeholder | a published file, as a PlaceholderRdo names one in Nuke (below): by name, or whatever the slapcomp above publishes in this submit. The version is found when the job runs |
| A path | as typed, for a file that is not published: `/path/x.%04d.exr 1001-1100`. An input of one image has a Frame row too: As typed (the frame after the path), or the First, Middle or Last frame of the sequence or movie, or a number (decisions 0296 and 0298) |

**What a new node starts as** (decision 0237). A placeholder, Type `precomp`, the Publish left
empty, Version From the job above. After a slapcomp that is all: the job takes whatever precomp
that slapcomp publishes in this submit, and nothing is set by hand. No publish is named on the
node, so nothing has to follow the slapcomp's template: a template that writes another precomp
than the last one is read all the same. With only renders above it (beside the slapcomp), or not
wired yet, the node starts the same and its Check says no slapcomp is above it: pick the Type and
the Publish it reads (the render's, say), with Version Latest or From the job above. A path the
panel's form gave (typed, or From selected) is kept as A path. A workflow of one image takes the
frame at the playbar, as a frame number of the publish.

Three inputs the node had are gone, and a node made before that still says one of them is
refused by the check, which says why and what to set:

| Input | Why it went |
|---|---|
| Auto, The slapcomp's newest render | both read the precomp named in the slapcomp's Previous Renders, the newest version folder of it. That field names what the artist last looked at, not what the template writes: with the template switched, the job read an older precomp of the other template and said nothing |
| The render ROP's frames | it read the image path off the first render node above, which not every render node carries (a Fetch to a USD render ROP gave none). A placeholder reads the same render once it is published |

**A placeholder as the input** (decisions 0233 and 0237). The input stands for a published file, and
a wire only says which jobs run first. The rows:

| Row | What it is |
|---|---|
| Context | where the publish is looked up (decision 0290): **Current**, the node's Context folder, or **Custom**, with Show (empty: the node's), Entity (Asset, Sequence or Shot) and Name, their menus the farm's ShotGrid lists |
| Type | the publish's type as ShotGrid has it (`precomp` for a slapcomp's result). Its menu lists the types its context has |
| one row per token | the type's naming template, as on a PlaceholderRdo (decision 0298): `{step}.{variant}.{name}.{part}` for a precomp. Each menu lists what the context has published of the type, given the tokens picked before it; a value that doesn't exist yet can be typed. A token left empty is its default (`defPart`), but the flow's mandatory ones stop the submit. All left empty with Version From the job above: whatever the slapcomp above publishes of that type in this submit (below) |
| Publish | for a type no flow names (and a node made before, or a Houdini without the pipeline): the publish's whole name. Its menu lists the ones of that type in its context |
| Version | **Latest** (versions still in progress, omitted or deleted are left out), **Latest Approved** (approved, pushed or final), **Manual** and a number, or **From the job above** (the version the job the node is wired after makes in this submit, below) |
| Frame | for a workflow of one image: the first, middle or last frame, or a frame number |
| Frames | for a cache input (NeDO's body): the frames the job uses of it, `1001-1100`, filled from the playbar when the node is made; a static cache has none of its own. Empty: the frames the cache's file says (decision 0291) |
| Only files named | for a publish with several files: part of the name of the one to read. Empty: its only image sequence; for an input that is a file, its file of a kind the input takes (decision 0289) |
| Reads | what the rule takes now, written by the node: `precomp env.primary.main.defPart in bri3 envBriarcliffSchool: Latest is v12 (apr) now.` |

The entity is the node's own Context (its Context rows), or the input's Custom one. The node writes the
graph a reference in words (`publish: project=... type=... name=... version=latest`, decision 0230):
the Input's in its `input` row, another input's in the `--params` the farm writes. The graph job
looks the version up once, when it starts: after the jobs the node is wired below, so Latest is
then what those jobs made. Nothing is versioned or looked up for it at submit beyond the check:

- a publish, or a version the rule takes, that ShotGrid doesn't have stops the submit, unless a
  job above the node could still make it;
- a version in progress is said in Reads and is not read;
- ShotGrid away at submit stops nothing: the job looks when it starts, and says what it found.

The node needs no wire at all: with none, the AI job starts at once and reads what is published.

**Every other input** (decision 0290). Each of the workflow's other inputs has a section named after it,
with a menu (A placeholder or A path), its Path, and the same placeholder rows (one image: its Frame
too), so a reference image, a mask or NeDO's body cache can be a publish looked up when the job starts.
Houdini's default is A placeholder with nothing picked; a path the panel gave stays A path. Its
reference goes into the graph's `--params`, which the graph looks up as it does the Input; From the job
above works there too, its `after=` and `job=` written by the submit's check. An optional input left
empty is left out; a required one stops the submit. An Input that is a file (NeDO's garment) starts
with nothing picked, not the slapcomp's precomp. A node made before keeps plain path fields: make it
again to get the sections.

**From the job above** (decision 0234). Wired after the slapcomp, Latest is usually the version
that slapcomp made, but not always: another artist's submit, or your own next one, can publish a
newer version before the AI job starts, and a slapcomp that made nothing leaves Latest on an
older one. From the job above takes the version this submit made and no other. The node tells
the graph job two things about the submit, and the job tells the version apart by them:

| What the node says | How the job uses it |
|---|---|
| the submit's Houdini workfile (`job=env.houdini.untitled:v4`) | the pipeline publishes the workfile anew for every submit and hands it to the slapcomp's job, which keeps it in the precomp's metadata: the version whose metadata names this workfile is this submit's. Exact |
| the newest finished version there was when the submit was checked (`after=12`), and the artist (`by=`) | when no version names a workfile at all (asset review leaves it out; a render has none): the newest finished version since, the artist's own if several are |

A version that names another submit's workfile is never taken. When the submit made no version
(the job above failed, or it publishes under another name), the AI job fails and says which
versions there are. The rule needs a job above the node: with none, the check refuses it. Reads
says which job that is and what the publish has now. A render wired into the node itself counts:
the node submits it as its own, before its job.

**With the Publish left empty** (decision 0237), From the job above takes whatever publish of the
Type the slapcomp above made in this submit. The node says only the submit's workfile
(`type=precomp version=job job=env.houdini.untitled:v4`), and the graph job asks ShotGrid once for
the entity's publishes of that type and takes the one whose newest versions name that workfile.
It is how a new node after a slapcomp starts. What stops it, and where:

| What | Where it is said |
|---|---|
| no slapcomp above the node | the check, at Check and at submit |
| the slapcomp is in Asset Review Mode: its job is not handed the workfile, so nothing marks its precomp | the check: pick the Publish, and the named rule's other marks apply |
| the slapcomp published two publishes of the type | the AI job fails and names both: pick one as the Publish and submit again |
| nothing of the type names the workfile (the job above failed, or publishes another type) | the AI job fails and says so, with the publishes that name no workfile at all |

The job's log and the job itself (`info.published_inputs`) name the publish it turned out to be.

**The job keeps which publish it read** (decision 0235). The graph job sends the farm frames,
and with them what it read them from: the publish's type and name, the version, its status,
whose it is, and for From the job above how the version was told apart. The farm keeps that with
the job as told (`info.published_inputs` in `GET /api/v1/jobs/{id}`) and writes it into the
job's provenance file (`inputs.published`). Run again keeps it: the same frames are the same
publish. The farm asks ShotGrid nothing for it and plans nothing from it.

**A render wired in twice is refused.** A render wired into the AI Farm node and into a
dispatch node above it (the slapcomp) would get a version for each in one submit. The check says
which wire to take away: the node runs after the slapcomp anyway, and can read that render as a
placeholder (its Type and its Publish), which needs no wire.

A workflow that takes one image (Flux 2 Klein 4B edit) runs too. A placeholder has a Frame row
for it. A path names the frame (`/path/x.%04d.exr 1050`), as the panel's input does: given a
range instead, the farm refuses the job when it plans it and says which frame to name (decision
0208). The panel's Output folder goes to the node too; left empty, the farm picks it as for any
job (decision 0209).

A node submitted without its check (a Houdini without the pipeline's submit hook) still says
why it can't run: its `input` row says `error:` and the reason (an empty path, a placeholder
with nothing to find it by, a form the farm refused, the client not loaded in that Houdini), and
the graph's job fails with that sentence in its Tractor log (decision 0214).

```
renders -> merge -> dispatch_nuke_rdo -> aifarm_<wf> -> tractor_rdo         after the slapcomp
renders -> merge -> dispatch_nuke_rdo --> merge -> tractor_rdo                 beside it
                \-> aifarm_<wf> ---/
```

**The graph** is in the repository, `graphs/comfyfarm_houdini/`: the graph file (written by its
`build.py`) and the script it runs, `resources/comfyfarm_houdini.py` (standard library, Python 2.7
and 3, like `comfyfarm_trigger`'s), with the publish lookup beside it, `resources/comfyfarm_resolver.py`:
a copy of `comfyfarm/publish/resolver.py` that `build.py` writes (decision 0292). It takes `--workflow`,
`--input` (frames, or `latest:` and
frames: the newest `vN` folder beside the one in the path, when it runs), `--inputParam` (the param
`--input` feeds, `input` when left out, `none` for a workflow that takes no input, decision 0277), `--params`,
`--publish`, `--publishParams` and `--dryRun`; a publish's show and shot come from the node's
ROP context (dispatchGraph's `project` and `entity`) unless `publishParams` names a shot, an asset or
a sequence (`shot`, with its `kind`; a `show` or `kind` without `shot` is left out, decision 0246). Of a publish
by the farm's own graph, `publishParams` may also hold `outputs` and `dispatch_template`, two dicts the farm reads
and checks as it is given them (decision 0328); a bank copy from before that refuses them. Installing
it is a step on Rodeo's network: copy the whole folder to `/rdo/bank/comfy_farm/graphs/comfyfarm_houdini/`.

**An input can name a publish** instead of a path (decision 0230), the way a PlaceholderRdo
does in Nuke:

```
--input "publish: project=bri3 asset=envBriarcliffSchool type=precomp name=env.primary.main.defPart version=latest"
```

| Word | What it says |
|---|---|
| `project=`, then `asset=`, or `sequence=` and `shot=` | whose publish it is (a sequence alone, or the show alone, work too) |
| `type=`, `name=` | the publish, as ShotGrid names it. `name=` can be left out with `version=job` and `job=`: whatever publish of the type that submit made (decision 0237) |
| `version=` | `latest` (when left out), `approved`, a number, or `job`: the version the jobs above made in this submit |
| `job=`, `after=`, `by=` | with `version=job`, which submit: its Houdini workfile (`job=env.houdini.untitled:v4`), the newest finished version there was at the submit (`after=12`), and the artist. One of the first two is needed |
| `frame=` | `first`, `middle`, `last` or a number: one frame, for a workflow of one image |
| `file=` | part of a file's name, when the publish holds several file sequences |

The script looks the publish up once, when the graph job starts, with the studio pipeline's own
lookup (`rdo_publish_pipeline`): nothing waits or polls. *Latest* is the pipeline's: versions
still in progress, omitted or deleted are left out, so a job never reads a render that is still
being written. The published file's own list of files gives the path and the frame range. When
nothing fits, the job fails and its Tractor log says which publish, which versions it has, and
what to change on the node. A value in `--params` that starts with `publish: project=` is looked
up the same way, for a workflow's other inputs. A job given paths imports nothing of the
pipeline. `--dryRun` looks the publish up, prints what it found, and queues nothing.

**An input that is a file** (geometry, a cache, a camera: decision 0264) takes the publish's file
of an extension it accepts, as the farm's own list of workflows says (the job asks the farm once):
a USD before an Alembic, and `file=` when there are several. The farm's USD has no Alembic plugin,
so a USD that references Alembic opens empty there, and the animation department's caches are a
`payload.usd` over an `.abc`. When the publish's file is Alembic, or a USD published beside one, or
a USD written as text that names one, the job makes it one USD with the pipeline's own
`usdcat --flatten` (rez package `usd`, in a clean login shell with the show's context, as the
manager runs the pipeline's commands; `COMFYFARM_USDCAT` replaces the command) and the farm reads
that: `ai_preprocess/<name>.usdc` beside the version's files (decision 0289). A dry run makes it
too. A later job reuses it, since a version's files never change; the pipeline's purger removes the
folder with the version, and the farm deletes nothing there. A binary USD whose Alembic is in
another publish is not seen: the farm then refuses it as a file with no mesh.

Install: *Deploying → Artists (Houdini)*.

**Artist workflow:**

1. Prerender the plate to a PNG sequence with a Write node (`…/name.%04d.png`), with the
   colour baked in the way the workflow expects. The farm reads the PNGs exactly as they are.
2. Open the panel (*AI Farm → Open panel*, or *Windows → Custom → AI Farm*). On the
   *Submit* tab, pick the *Provider*, the *Task* and the *Workflow* (ComfyUI Local → Masking →
   SAM3; the farm's menus, see *Menus: providers and tasks*). The card under them says what
   it does, where it runs, whether its inputs leave Rodeo (off-site), and why the session's
   show (`RDO_CURRENT_SHOW`) may not use it, if it may not; such a workflow is listed
   *(not on this show)*. Then fill in the form: paste the input path, *Browse…*, or select the Read (or
   the Write that rendered it) and click *From selected*, which fills in `path first-last`
   from the node. For a workflow that takes one image (`wan22_i2i`), it fills in
   `path <current frame>` instead: go to the frame first. A workflow with several inputs
   (a plate and its matte) has a field and a *From selected* for each.
3. Check the line under the form. It shows the frame count, the exact output folder, the
   first and last file names and about how long the job will take on which machine (and
   when it'll be done, with the queue ahead of it), or the problem (missing frames, no shot
   found in the path, and so on) before anything is queued.
4. Click *Submit*.
5. Follow the job on the *Queue* tab: everyone's jobs, like the dashboard, with the workflow,
   the machine running it (→ the one expected to take it, while queued) and when it should be
   done; tick *Only mine* or *Only active* to narrow it. When a job
   finishes, its outputs are imported next to the source node: a Read for frames, and for a
   job that writes them a camera and a ReadGeo (turn this off on the *Submit* tab).
   Right-click a job for *Import outputs*, to copy the output path, reuse its input, cancel it,
   run it again, or see the error. Double-click a finished job to import its outputs. The
   *Publish* column shows where its publish is (*when done*, *Tractor 6505856*, *dry run
   passed*, *publish failed*: hover for the details).
6. The *Machines* tab shows the farm's GPU machines and what each is running.

**Publishing from Nuke** (workflows that publish, when the farm has publishing on): tick
*Publish when done* under the form, or right-click a finished job, *Publish…*. The fields are
the dashboard's. Show and *Publish to* start as the input path's shot or asset (or the asset of
the ShotGrid Version given as input); when it names none, as the Nuke session's
`RDO_CURRENT_SHOW` and `RDO_CURRENT_SHOT`, else `RDO_CURRENT_ASSET` (an asset session's, as
read, not yet seen in one), and the step as `RDO_CURRENT_STEP` when it's one of the studio's.
Everything can be changed. A field you've typed in stays as it is while the input path names
the same shot; a path naming another show, shot or asset fills them again. *Publish to* has three
filter buttons, asset, sequence and shot, and one field whose list is the show's, each entry with
its icon (decision 0242); **↻** reloads it. The AI Farm node's Publish knobs have the same as a
menu, *Publish to* Asset / Sequence / Shot, with the name beside it picked from the show's list of that
type (typed when ShotGrid's lists can't be had; decision 0251). *Publish log* (right-click)
shows every publish of the job with the command and Daiquiri's output.

In a show the farm's own publish graph publishes to (see *The farm's own publish graph*), the panel's
fields are that road's (decision 0326): no Nuke template, the job's **outputs**, each with a tick, its type
and its name, with the name's tokens under it, each a field to type in or a menu to pick from (the farm's value,
and the names this artist typed before; decision 0335), then *Dry run*, and under a heading of its own a second
tick, **Dispatch template**, off and greyed until *Publish when done* is ticked. The fields are in chunks, each a frame under its name: *Outputs*, and
under the second tick *Template*, *Options of this template* and *Tractor job* (decision 0333). What a field is
for, and which road the show takes (on *Show*), is said when the pointer rests on it; a line is printed only for
what has to be acted on. A job the graph has published has *Dispatch template…* in the same right-click menu. The
same in Houdini's panel.

Movies: a Read of a `movhistory` `.mov` sends the whole movie. The farm numbers its frames
from the timecode and drops the slate, as it does from the dashboard.

### Mari panel

The same panel in Mari (**AI Farm ▸ Open panel**, a palette that docks like any), for texture
artists (decision 0350). *From selected* takes the images selected in Mari's Image Manager.

- **Import outputs** on a texture job (CHORD, Tatami) makes each map a channel of the current
  object, named `<maps' folder>_<role>` (`rock_diffuse.chord_v001` gives
  `rock_diffuse_chord_v001_basecolor`), its UDIM tiles imported onto the object's patches of the same
  number at the map's own size (the smallest Mari size that holds it). The colour map's channel is
  scene linear (ACEScg), the others Raw. A tile the object has no patch for is left out and said; a
  channel already on the object is used as it is. A still or frames open in the Image Manager.
- **Import material ▸ Arnold Standard Surface / USD Preview Surface** (a texture job's menu in the
  Queue, or *AI Farm ▸ Import a texture job's material...*) makes the same channels and a shader of
  that kind reading them, made current: base colour, roughness, metalness, normal, the height as
  displacement (check its scale), and the AO where the shader takes one (USD Preview Surface's
  occlusion). A shader of that name already there is made current, not made again.

### Maya panel

The same panel in Maya (**AI Farm ▸ Open panel**, a window that docks like any), first for animators and
the motion jobs (decision 0354). *From selected* takes the image files of the selected file textures and
image planes.

- **Import outputs** (the panel, a job's menu in the Queue, or *AI Farm ▸ Import a finished job's outputs...*)
  imports each file Maya reads into a namespace of its own, named after the file (`sh0100.kimodo_v001_take2.ma`
  gives `sh0100_kimodo_v001_take2`; two outputs of one name keep their extension, `rock_usd` and `rock_obj`):
  `.ma`, `.mb`, `.obj`, `.fbx`, `.abc` and USD, each importer's plug-in loaded first. A namespace already in the
  scene is skipped and said, so a second import adds nothing. A BVH beside a `.ma` of the same motion is left
  out; pictures, movies and files a frame are said, not imported.
- **A motion** (a `.ma` with a skeleton, as `kimodo_motion` writes): the playback range becomes the motion's,
  and the skeleton is made a HumanIK character, `<namespace>_hik`, defined on its rest frame (the T-pose, the
  frame before the motion) and locked. Pick it as your character's *Source* in Character Controls to retarget.
  A skeleton without HumanIK's minimum joints, or a HumanIK error, is said, and the joints stay imported to
  characterise by hand.

### AI Farm node

A workflow can also be a node in the script: a Group with the workflow's fields as knobs,
its image inputs as input arrows, and its result as its output (decision 0051).

- **Make one:** in the panel, fill in the form and click *Create node* (the node gets the
  form's values and is wired to the Read the input came from), or press Tab in the node
  graph and pick *AI Farm → <provider> → <task> → <workflow>*, e.g. *AI Farm → ComfyUI
  Local → Masking → SAM3* (the farm's defaults, wired to the selected Read/Write nodes).
  *Reload workflows*, at the top of that menu, asks the farm again.
  - The menus are the farm's for the Nuke session's show. A workflow that show may not use
    is listed *(not on this show)*, and picking it says why instead of making the node.
  - Hidden workflows (the GPU test) aren't listed. A farm without the menus lists the
    workflows straight under *AI Farm*.
- **Its label** names its provider, then its workflow, then the picked version: *ComfyUI
  Local / ltx25_layout_render / v003 done*.
- **Its header**, at the top of its AI Farm tab, is the workflow's picture on the left and its
  name and description on the right, as in the panel (decision 0258). Under it, the knobs are in
  the panel's sections (decision 0302): each input's path under the input's name, the primary
  first; *Settings*; *Publish*; then the buttons and *Result*. *Rebuild* puts a node made before
  in this order. The node graph shows no
  picture on the node. Nuke reads pictures as files: each artist's copy is in
  `~/.nuke/comfyfarm_pictures/` (PNGs made from the farm's `thumbnail.webp`, asked for once a
  session). A node made before this loses its node-graph icon on *Refresh*, and gets the new
  header with *Rebuild*.
- **Inputs:** connect a Read or Write to each input arrow (Dots are fine). The farm reads
  files, so a comp branch needs a Write rendered first. A one-image input takes the current
  frame. A path typed into the input's *path* knob is used instead of the connection.
- **Submit** queues a job from the knobs as they are. Every Submit is a new version;
  *Version* picks the one the node shows. Until it's done the primary input passes through;
  then the node outputs its frames (a texture job: one map at a time, *Map*).
- **Refresh** asks the farm about the node's jobs. After reopening a script, press it to
  follow running jobs again. It also says when the workflow changed on the farm: **Rebuild**
  updates the knobs and inputs and keeps the values, connections and versions.
- **Cancel** stops the picked version. **Publish when done** and **Publish version** use
  the same fields as the panel.
- **Where the farm's own publish graph publishes the node's show** (decision 0327) there is no Nuke template.
  A line says the road; **Outputs** says in a line how many outputs are published and under which names;
  **Dispatch template** is a tick of its own, under a divider of its own after *Dry run* (decision 0335), in
  sight and greyed until *Publish when done* is ticked, with the
  picked template named beside it. **Outputs and template…** opens the panel's own fields for both, for the shot
  or asset and the Step the node has: each output's tick and its name's tokens, and the template's Graph, Step, Variant,
  options and Frame range. OK keeps them on the node, saved with the script. With **Publish to** left as the
  input path's, the node names no shot: the window first asks the farm which shot or asset the node's input
  names, as the farm reads it at submit, and opens for that one (decision 0333); where the input names none, it
  says to pick one on the node. Ticked with no template picked, Submit says so and sends nothing. A version the graph has published has **Dispatch template…** beside
  *Publish version*: the Queue's dialog, for that version. Where the farm offers a raw daily, **Raw daily** is a
  tick between *Outputs* and *Dispatch template* (decision 0330), greyed until *Publish when done* is ticked and
  while the frames are left out; *Outputs and template…* has the same tick under its table. The road, and whether
  a raw daily is offered, are the farm's as they were when the node was built: after a change of
  `publish.graph.shows` or `publish.graph.daily.enabled`, *Rebuild*. Both dialogs need Nuke's Qt.
- **From a published job** (decision 0316). The workfile the farm's own publish graph publishes with a job's
  pictures (ShotGrid's *Work File* of the publish) carries the job's record on a plain node, `AIFarm_job_<id>`.
  Open it and the job's AI Farm node is built under that node: the workflow, every setting as the job was
  submitted, each input arrow on the workfile's Read of that input and the path the job read in its *path*
  knob. *AI Farm ▸ Build the node of a published job* does the same by hand. Nothing is submitted by opening a
  script, and *Publish when done* is off: Submit makes a new version. One node a job, so a script saved with
  its node gets no second one. The script editor says what was built, or why not: the farm can't be reached,
  it no longer has the workflow, or the client is older than the record (restart Nuke for the bank's client).
  A workflow that changed since the job takes the farm's defaults for what is new.
- **From a picture** (decision 0331). With `provenance.pictures` on, each PNG and EXR a job writes carries the
  same record, and so does its published copy (see *Provenance*). Select the Read of such a picture, or several,
  and pick *AI Farm ▸ Build the node of a published job*: the job's AI Farm node is built above each Read, the
  workflow and every setting as the job was submitted. An input goes to the node of your script that reads the
  same file, and where none does its path is typed in the *path* knob, so Submit reads what the job read. The
  record is read from the file itself, of the frame on screen where the Read has it, else of its first. One
  dialog says what was built and what wasn't: a picture made before the switch, a JPEG, a movie or a picture
  another program wrote again carries none. With no Read selected the entry works as above, from the script's
  record nodes.
- With the retention sweeper on, the status says when a version's frames are deleted, and
  *Expired* after. Publish what you keep.

Outside Nuke, `python client/comfyfarm_panel.py` opens the same panel as a window,
if PySide6 or PySide2 is installed.

### Parameters for `ltx25_alpha_gen`

| Param | Default | Notes |
|---|---|---|
| `input` | required | Sequence path with `%04d` / `%d` / `####` and optional `first-last` range (png/jpg/tif/webp/exr), or a `.mov`/`.mp4` with an optional range in timecode frame numbers |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.alpha_vNNN.<frame>.png`, each run taking the next free version. Its parent must exist; never inside `.published`. Empty = the show's renders folder. Inputs outside the publish layout (no shot) go straight into it |

That's the whole form. The workflow's other settings are fixed in it: seed 42, working
resolution 1088 on the shorter side, 24 fps, prompt enhancer off. Sending any of them is
refused as an unknown parameter.

Optional job fields: `name`, `priority` (−10…10; above 0 is admin only when keys are on),
and `show` / `shot` overrides for inputs outside the publish layout.

### Parameters for `wan22_i2i`

| Param | Default | Notes |
|---|---|---|
| `input` | required | One image: a file, or a sequence or movie with the frame after it (`…/plate.%04d.exr 1050`, or `first`, `middle`, `last`; a movie's frames are numbered from its timecode). A sequence or movie without its frame is refused, saying which frames it has. Used at its own size |
| `prompt` | empty | What the image should become. Empty runs with the negative prompt only |
| `steps` | 12 | 1–100 |
| `cfg` | 3 | 0–30 |
| `noise` | 0.18 | The sampler's denoise, 0–1: low values keep the result close to the input |
| `output_path` | show default | Root folder: the image goes to `<this>/<shot>/<source>.i2i_vNNN.<frame>.png`. Same rules as above |

The seed and the negative prompt are fixed in the workflow. It needs Wan 2.2's low-noise
14B model (fp8) and Wan 2.1's VAE in `models/…/WAN/`, `umt5_xxl_fp8_e4m3fn_scaled` as its
text encoder, and the node packs KJNodes (`WanVideoNAG`), Easy-Use (`easy float`) and
RES4LYF (the `res_2s` sampler and `beta57` scheduler, named in the manifest's `node_packs`);
the Machines page lists what a machine is missing.

```bash
python comfyfarm_client.py submit wan22_i2i \
    "input=/rdo/shows/<show>/.published/<seq>/<shot>/plate/v1/<shot>.plate.v1.%04d.exr 1050" \
    "prompt=wet street at night" noise=0.25 --wait
```

### Parameters for `ltx25_layout_render`

| Param | Default | Notes |
|---|---|---|
| `input` | required | The layout: a sequence with an optional `first-last` range, or a `.mov`/`.mp4` (timecode frame numbers). Names and numbers the outputs |
| `reference` | required | One image for the look: a file, or a sequence or movie with the frame after it (`…/comp.%04d.exr 1050`) |
| `prompt` | required | What the shot should look like |
| `negative` | empty | The negative prompt |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.render_vNNN.<frame>.png`. Same rules as above |

Fixed in the workflow: 544 on the shorter side then upscaled 2×, 24 fps, seed 42. LTX
keeps lengths of 8×n + 1 frames (97, 121, …): with another length the job may come back
with fewer frames than the layout, and says so in its warnings.

### Parameters for `h3_vanish_anything` (on rnd)

ComfyUI Local › Video › H3 Vanish Anything: removes what one sentence names from a shot, with no mask and no clean
frame: people, animals, objects, ropes, smoke, dust, sparks, snow, bubbles. MiniMax H3's reference model with subash's
LoRA [H3 Vanish Anything](https://huggingface.co/subash/H3-Vanish-Anything) (decision 0362).

| Param | Default | Notes |
|---|---|---|
| `input` | required | The plate: a sequence with an optional `first-last` range, or a `.mov`/`.mp4`. Up to 345 frames; 39 or 73 are best to start with, and short pieces help with thin things |
| `prompt` | required | *What to remove*: one sentence, "Remove the ...". Name everything that should go ("Remove the ropes and the net."), and which one when there are several ("... the man on the left and his shadow.") |
| `strength` | 1.6 | How hard the LoRA pulls, 0.5–2.0. 2.0 for thick smoke, dust or snow, or when something stays; it can then take more than you asked for |
| `megapixels` | 0.59 | The size H3 works at, in the plate's shape: 0.26 is about 672 × 384, 0.59 about 1024 × 576, 1.0 about 1344 × 736. Above 0.59 some clips get a fine dot pattern |
| `fast` | off | 12 steps instead of 25, to try a sentence |
| `seed` | the workflow's | Another number is another take |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.h3vanish_vNNN.<frame>.png` |

- **What it writes:** 16-bit PNGs, numbered like the plate, as many as the plate has, at its size (at most 1920 on the
  longer side, `work_resolution`) and lined up with it. The detail is that of the size H3 worked at.
- **In the comp:** what was behind is made up by the model. Use the result where the thing was, and the plate
  everywhere else. Small text can change.
- **How:** H3 works on 17n + 5 frames, so the last frame is held up to the next such length and the held frames are
  dropped at the end. The plate is stretched to a size in multiples of 32, not cropped, and stretched back.
- **Its files:** `h3_vanish_anything.safetensors` (620 MB, from the LoRA's page) in `models/loras` of the network model
  library. The rest is what the farm's MiniMax H3 workflows already load. It needs ComfyUI 0.49.2, no node pack.
- **On rnd only:** the LoRA is under MiniMax H3's licence, which isn't cleared for production (`docs/licences.md`).
- **Not tried on a farm GPU yet.** Its author ran it on a 96 GB card with the 40 GB bf16 model; the farm uses the 21 GB
  int8 one. If a card runs out of memory, use fewer frames or fewer megapixels.

### Parameters for `sam3_mask`

ComfyUI Local › Masking › SAM3 mask: the first of the licence-cleared masking menu (decision
0070). SAM3 alone, no LTX, so any machine runs it.

| Param | Default | Notes |
|---|---|---|
| `input` | required | The plate: a sequence with an optional `first-last` range, or a `.mov`/`.mp4` (timecode frame numbers) |
| `prompt` | required | What to mask: a word or a short phrase SAM3 knows (`person`, `car`, `red car`). It must be visible on the first frame |
| `threshold` | 0.5 | How sure SAM3 must be: lower finds more, higher less |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.sam3mask_vNNN.<frame>.png` |

The mask comes out as 8-bit black-and-white PNGs, one per input frame, at most 1920 on its
longer side: larger plates are scaled down to 1920 first (`work_resolution`, decision 0072).
Fixed in the workflow: the prompt looked for on the first frame and tracked both ways
through the shot, and the mask of SAM3's object 0. It needs the comfyui-sam3 pack and
SAM3's weights, as `sam3_ltx_alpha` does (below).

### Parameters for `sam31_mask`

ComfyUI Local › Masking › SAM 3.1 mask (every match): the second of the licence-cleared masking
menu. Unlike `sam3_mask` it looks on every frame on its own and keeps every match, so a subject
that enters later or several of them (all the people in a shot) are masked; nothing ties one
frame to the next, so edges can flicker.

| Param | Default | Notes |
|---|---|---|
| `input` | required | The plate: a sequence with an optional `first-last` range, or a `.mov`/`.mp4` (timecode frame numbers) |
| `prompt` | required | What to mask: a word or a short phrase (`person`, `car`, `red car`). Every match on every frame is in the mask |
| `threshold` | 0.5 | How sure SAM 3.1 must be: lower finds more, higher less |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.sam31mask_vNNN.<frame>.png` |

The mask comes out as 8-bit black-and-white PNGs, one per input frame, at most 1920 on its
longer side: larger plates are scaled down to 1920 first (`work_resolution`, decision 0072).
Fixed in the workflow: two refinement passes, every match joined into one mask. It uses only
ComfyUI's own SAM3 nodes (*SAM3 Detect*, in the farm's pinned ComfyUI), no node pack. Each
machine needs `sam3.1_multiplex_fp16.safetensors` in a `checkpoints` folder ComfyUI reads
(Meta's SAM License, gated: download it from Meta's or Comfy-Org's repository, not a mirror).

### Parameters for `birefnet_comfy`

ComfyUI Local › Masking › BiRefNet background removal: the third of the licence-cleared masking
menu. An image, a sequence or a movie in; a matte of its main subject out.

| Param | Default | Notes |
|---|---|---|
| `input` | required | An image, a sequence with an optional `first-last` range, or a `.mov`/`.mp4` (timecode frame numbers). Up to 200 frames a job |
| `batch_size` | 4 | Frames at once on the GPU (1–32): 4 fits any plate on a 24 GB card; lower it if a job runs out of GPU memory |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.bgmatte_vNNN.<frame>.png` |

The matte comes out as 8-bit black-and-white PNGs (subject white) numbered like the input, at
most 1920 on its longer side (`work_resolution`, decision 0072: larger plates are scaled down
first). Until 1 December it wrote RGBA cut-outs (`.cutout_`). Each frame is matted on its own,
so edges can flicker. ComfyUI's *Remove Background* moves its whole batch to the GPU at full
size, so *Rebatch Images* (added to the export) feeds it `batch_size` frames at a time; the
shot is still held in the machine's memory, so a job is held to 200 frames: give a longer shot
as ranges. It has no model to pick because ComfyUI's own BiRefNet nodes have none: one weights
file (`birefnet.safetensors`, the general model, MIT, in `models/background_removal`), always
run at 1024 × 1024, the matte scaled to the image, no edge refinement. ComfyUI Local ›
Masking › BiRefNet matte (`birefnet_ll`) has the other models and the 2048 working size.

### Parameters for `multimatte`

ComfyUI Local › Masking › MultiMatte (soft matte from a prompt): the fourth of the
licence-cleared masking menu. A soft alpha matte, hair and semi-transparent edges kept, of what
a prompt names, or of the main subject.

| Param | Default | Notes |
|---|---|---|
| `input` | required | An image, a sequence with an optional `first-last` range, or a `.mov`/`.mp4`. Up to 200 frames a job |
| `prompt` | the main subject | What to matte, in English: `person`, `woman in red dress`, `flowing hair`, `glass bottle` |
| `batch_size` | 4 | Frames through the model together (1–32); lower it if a job runs out of memory |
| `edge_offset` | 0 | Grows (positive) or shrinks (negative) the matte, in pixels (−64 to 64) |
| `edge_blur` | 0 | Softens its edge, in pixels (0 to 64) |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.mmatte_vNNN.<frame>.png` |

The matte comes out as 8-bit black-and-white PNGs numbered like the input, at most 1920 on its
longer side (`work_resolution`, decision 0072). Each frame is matted on its own, so edges can
flicker. It needs the ComfyUI-RMBG node pack (`comfyui-rmbg` in the environment, v3.4.0), which
downloads `MultiMatte-bf16.safetensors` into `models/RMBG/MultiMatte` the first time it runs.
MultiMatte is Apache-2.0, a LoRA on SAM 3, so Meta's SAM License applies too: cleared. The
pack's other models (RMBG-2.0 and 3.0) aren't cleared, and no farm definition uses them.

### Parameters for `birefnet_ll`

ComfyUI Local › Masking › BiRefNet matte (pick the model): BiRefNet through the
ComfyUI_BiRefNet_ll node pack, with its models to choose from and the size it works at, which
ComfyUI's own BiRefNet (`birefnet_comfy`) doesn't have.

| Param | Default | Notes |
|---|---|---|
| `input` | required | An image, a sequence with an optional `first-last` range, or a `.mov`/`.mp4`. Up to 200 frames a job |
| `model` | General-HR | General, General-HR, General-Lite, General-Lite-2K, General-dynamic, Portrait, Matting, Matting-HR, Matting-Lite, HRSOD, DIS |
| `working_size` | 2048 | The square size the model sees each frame at (512–2048): 2048 for the HR models and Dynamic, 1024 for the others |
| `batch_size` | 4 | Frames through the model together (1–32); lower it if a job runs out of memory |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.brnmatte_vNNN.<frame>.png` |

The matte comes out as 8-bit black-and-white PNGs numbered like the input, at most 1920 on its
longer side (`work_resolution`, decision 0072). Each frame is matted on its own, so edges can
flicker. The pack downloads the model picked from Hugging Face (`ZhengPeng7/<repo>`) into
`models/BiRefNet/<Model>.safetensors` the first time it's used; all are MIT. The export's
*RembgByBiRefNet* was swapped for the pack's *GetMaskByBiRefNet*: the first always works at
1024, so the HR models never got the 2048 they were trained at.

### Parameters for `depth_anything3_normalized` and `depth_anything3_raw`

ComfyUI Local › Utility › Depth Anything 3 depth (normalised) and Depth Anything 3 depth (raw):
a depth map of each frame of a plate, from [Depth Anything 3](https://github.com/bytedance-seed/depth-anything-3)
(DA3-Mono-Large, Apache-2.0). Nothing to set but the input (decision 0076).

| Param | Default | Notes |
|---|---|---|
| `input` | required | An image, a sequence with an optional `first-last` range, or a `.mov`/`.mp4`. Up to 200 frames a job |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.da3depth_vNNN.<frame>.png` (normalised) or `.da3raw_vNNN.<frame>.exr` (raw) |

- **Normalised:** 16-bit grey PNGs, near white, far and sky black, with a preview movie. Each
  frame is scaled to 0-1 on its own (its 1st to 99th percentile), so the brightness can shift
  across a shot.
- **Raw:** 32-bit float EXRs, the model's depth untouched: bigger is farther, in no particular
  unit, steady across a shot. One `Y` channel, which Nuke reads into red, green and blue, so it
  grades like any image and ZDefocus can take its depth from red. No preview movie: the values
  run past 1, so it would be white. Depth in metres (Metric-Large and the shot's focal length)
  comes with the plan's 3D half.

Both work at most at 1920 on the longer side (`work_resolution`, decision 0072), and DA3 runs at
the frame's own size rounded to its patch of 14 (`upper_bound_resize`: 1920 × 1080 runs at
1918 × 1078), one frame at a time on the GPU. Only ComfyUI's own nodes (*Load*, *Run* and *Render
Depth Anything 3*). Each machine needs `depth_anything_3_mono_large.safetensors` in
`models/geometry_estimation` (Comfy-Org's copy). DA3-Large, Giant and Nested are CC BY-NC and
never used.

### Parameters for `da3_shot_camera` (on rnd)

ComfyUI Local › Utility › Depth Anything 3 camera, depth and geometry: a shot's camera, a point
cloud, a mesh and its depth, in the studio's scene unit and lined up with each other (decisions
0078 and 0271; `policy.example.yaml`'s `spikes-on-rnd` keeps it off other shows until Peter has
loaded the four in Houdini and Nuke). DA3-Base takes the whole shot in one pass (multi-view
mode), so its depth holds from frame to frame, and solves the shot's camera, in a scale of its
own; DA3 Metric-Large's depth of a few frames says how many metres that is.

| Param | Default | Notes |
|---|---|---|
| `input` | required | A sequence with an optional `first-last` range, or a `.mov`/`.mp4`. Up to 300 frames a job |
| `resolution` | 504 | The longer side DA3 sees each frame at, 280–1008, a multiple of 14; more takes far more GPU memory |
| `pose_method` | cam_dec | How DA3 works out the camera: `cam_dec` (its camera decoder) or `ray_pose` (from its 3D rays) |
| `mesh_frame` | 0 | The frame the mesh is made of, by its number in the shot; 0 is the middle frame |
| `samples` | 16 | How many frames, spread over the shot, the scale is measured on and the point cloud is made of (2–64) |
| `output_path` | show default | Root folder: `<this>/<shot>/<source>.da3cam_vNNN.<frame>.exr`, with `.camera.usd`, `.camera.nk`, `.cloud.ply` and `.mesh.usd` beside them |

- **Camera:** `<source>.da3cam_vNNN.camera.usd`, a USD `Camera` at `/camera` keyed on the shot's
  frames, and `.camera.nk`, the same as a Nuke `Camera2` (File › Import Script, or paste it):
  `rot_order ZXY`, a 36 mm wide filmback with the focal length from DA3's field of view. DA3's
  OpenCV axes are turned to y up, looking down -z.
- **Point cloud:** `.cloud.ply`, the sampled frames' pixels in the camera's world, with the
  plate's colours: up to 2 million points, without the sky and each frame's least confident
  quarter.
- **Mesh:** `.mesh.usd`, one frame's depth as a surface seen from its camera, with the plate's
  colours and uvs (the plate projects onto it through the camera), up to 1 million points. It
  is open where something stands in front of something else and at the sky: for projection and
  layout, not a closed model of the set.
- **Depth:** 32-bit float EXRs, one `Y` channel, the distance along the lens axis in the
  studio's scene unit (`geometry.scene_unit`; metres when the studio has set none), no preview
  movie. A pixel's depth is how far the mesh's point there is from the camera. The EXRs are the
  size the farm worked at (at most 1920 on the longer side): Reformat them to a larger plate's
  format before they go into it.
- **In Nuke:** the depth is z, the distance itself, where Nuke's own depth is 1/z. On
  DepthToPoints and DepthToPosition tick *invert depth* (Foundry's reference guide: "best used
  when the depth channel is z, as opposed to 1/z"). With it off the points come out with near
  and far swapped, and no multiplier puts them right. Nuke shows the `Y` channel as red: copy
  it into `depth.Z`, and give the node the `.camera.nk`'s camera.
- **The scale:** DA3 Metric-Large runs on the sampled frames one by one. Its output times the
  focal length in pixels over 300 is metres (Depth Anything 3's README); the focal length is the
  one the shot's own camera has. Each frame's ratio to the shot's depth is a median over its
  confident pixels outside the sky, and the shot's factor is the median of the frames'. It
  multiplies the depth, the camera's moves, the cloud and the mesh alike. The camera's note on
  the job says the factor and how far the frames agree. When they disagree by more than a
  quarter the job warns that the scale is a guess, and when none can be read that the four are
  in DA3's own units: measure something whose size you know and rescale all four together.
  A single view can't tell a small set close by from a large one far away, so check the scale
  on a new kind of shot before trusting it. ComfyUI's own notes say Metric-Large's output is
  metres as it is: if a measured object comes out wrong by the same factor on every shot, set
  node 115's `metric_focal` to 0 in the graph and tell the pipeline team.
- **How:** ComfyUI's own DA3 nodes and three of the farm's (`comfyui_nodes/comfyfarm_nodes/
  da3_geometry.py`): *AI Farm Sample Frames*, *AI Farm DA3 Metres*, and *AI Farm Save DA3
  Geometry*, which leaves the camera, the cloud and the mesh as the farm's arrays in the job's
  folder. The farm's adapter writes the files from them in the `geo` environment (see *Geometry
  the farm writes from arrays*), so a machine takes the job only with `geo` built:
  `python -m comfyfarm env install geo`.
- **Memory:** *AI Farm DA3 Head Chunks* makes DA3's depth head turn 8 frames at a time into
  depth (it did the whole shot at once, which ran a 24 GB card out of memory at 153 frames);
  the backbone and the camera still see every frame. DA3 runs at fp32: ComfyUI's DA3 stops on a
  dtype mismatch at 16 bits in multi-view mode.
- **Models:** each machine needs `depth_anything_3_base.safetensors` and
  `depth_anything_3_metric_large.safetensors` (both Apache-2.0, Comfy-Org's copies) in
  `models/geometry_estimation`. The one DA3 model that gives a camera and metres at once
  (Nested) is CC BY-NC and never used.
- **Its gate, on the pilot** (step 5 of *Files that are not images* in `docs/plan.md`): run it
  on `rnd` on a shot with something of a known size in it. Load `.camera.usd`, `.cloud.ply` and
  `.mesh.usd` in Houdini: the camera moves through the cloud, the mesh sits in it, and the known
  thing measures right in decimetres. In Nuke, the `.camera.nk` with the depth EXRs through
  DepthToPoints (*invert depth* ticked, see *In Nuke* above), or the `.mesh.usd` read with
  ReadGeo and seen through the camera, lines up with the plate. *Import outputs* on the job
  brings all of them in, in Nuke and in Houdini. Tell Claude what is off, and by how much.

### Parameters for `da3_multi_plate` (on rnd)

ComfyUI Local › Utility › Depth Anything 3 on several plates: `da3_shot_camera` for two to four
plates of the same place at once (decision 0294). Depth Anything 3 takes any number of views and
solves every view's camera in one world, so plates from other cameras, takes or angles of one
set come back lined up: a camera for each plate, one point cloud of all of them, plate A's mesh
and plate A's depth, in the studio's scene unit. `spikes-on-rnd` keeps it on `rnd` until its gate.

| Param | Default | Notes |
|---|---|---|
| `input` | required | Plate A: it names the outputs, its depth is written and its frame is the mesh. A sequence with an optional `first-last` range, or a `.mov`/`.mp4` |
| `plate_b` | required | Another plate of the same place |
| `plate_c`, `plate_d` | empty | A third and a fourth, if there are any |
| `resolution` | 504 | As `da3_shot_camera`'s |
| `pose_method` | cam_dec | As `da3_shot_camera`'s |
| `mesh_frame` | 0 | Plate A's frame the mesh is made of, by its number; 0 is its middle frame |
| `samples` | 16 | How many frames, shared among the plates by their length (at least two each), the scale is measured on and the cloud is made of |
| `output_path` | show default | Root folder: `<this>/<shot>/<source>.da3plates_vNNN.<frame>.exr`, with `.camera_a.usd` and `.camera_a.nk` (and `_b`, `_c`, `_d`), `.cloud.ply` and `.mesh.usd` beside them |

- **At most 300 frames of all the plates together**, as `da3_shot_camera`'s one plate: every
  frame attends to every other. Start with 50 of each.
- **Plates of another size or shape:** each is scaled to fit plate A's size with its shape
  kept, and centred, with black around it when its shape is not A's; DA3 then sees every plate
  through one lens centre. The depth DA3 makes of the black is cleared before the scale, the
  cloud and the mesh. Each camera has its own plate's shape (its USD's aperture, its `.nk`'s
  format) and focal length. Plates of one camera body fill the canvas and need none of this.
- **Cameras:** one a plate, keyed on that plate's own frame numbers, in the one world.
- **Point cloud:** the sampled frames of every plate, without the sky, each frame's least
  confident quarter and the black around a plate.
- **Mesh and depth:** plate A's only. The others' depth is not written.
- **How:** `da3_shot_camera`'s graph with five farm nodes of their own
  (`comfyui_nodes/comfyfarm_nodes/da3_plates.py`): *AI Farm Join Plates* puts the plates in one
  batch, *AI Farm Sample Plates* picks frames of each, *AI Farm DA3 Plates Metres* clears the
  black and scales to metres, *AI Farm Plate Frames* takes plate A's depth back out and *AI Farm
  Save DA3 Plates* leaves a camera a plate, the cloud and the mesh. Same models and memory notes
  as `da3_shot_camera`.
- **Its gate, on the pilot:** two plates of one set (a main plate and a witness camera, or two
  takes) on `rnd`. In Houdini the two cameras sit where they were on set, relative to each
  other, and the cloud is one set, not two copies of it side by side. Then a plate of another
  shape. Not tried on a GPU yet.

### Parameters for `dvd_depth` (on rnd)

Python Local › Utility › DVD video depth: the depth of every frame of a shot from
[DVD](https://github.com/EnVision-Research/DVD), Deterministic Video Depth (EnVision Research), Wan 2.1 T2V 1.3B made
into a one-pass video depth model (decision 0337). It sees up to 81 frames at once, so the depth holds steady through
the shot, with fine edges. A process, not a ComfyUI workflow: it runs on a Linux machine with the `dvd` runner
environment, and on `rnd` only, since DVD's weights are CC BY-NC 4.0 (see *Its weights* below).

| Param | Default | Notes |
|---|---|---|
| `input` | required | A sequence with an optional `first-last` range, a `.mov`/`.mp4`, or one image. Up to 300 frames a job; a longer shot as ranges, each on a scale of its own |
| `working_size` | 480 | The shorter side DVD works at, 256–1088: 480 is what it was trained at. More is finer and slower, and needs far more GPU memory (720 needs about 16 GB with a window of 81) |
| `window` | 81 | Frames DVD sees at once, 5–161, rounded down to 4n + 1. Fewer needs less GPU memory; more keeps a long shot's scale steadier |
| `overlap` | 21 | Frames each window shares with the one before, 1–80: it is scaled onto it over them and blended across them (DVD's own script uses 21) |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.dvd_vNNN.<frame>.exr` |

- **What it writes:** 32-bit float EXRs at the input's size (at most 1920 on the longer side, `work_resolution`),
  one `Y` channel, which Nuke reads into red, green and blue. The values are DVD's own: relative inverse depth
  (disparity), **bigger is nearer**, about 0 to 1, in no unit, on one scale through the shot. That is the other way
  round from Depth Anything 3's raw depth, where bigger is farther. No preview movie (float EXRs, as DA3's raw).
- **How:** `workflows/dvd_depth/run.py` reads the frames the farm converted, scales them so the shorter side is the
  working size (each side a multiple of 16), and runs DVD window by window. Each window after the first is scaled
  and shifted onto the shot so far over the frames they share (its scale held to 0.7–1.5) and blended across them,
  as DVD's own `test_single_video.py` does; then each frame's depth is scaled back to the input's size. The pipeline
  is built as DVD's `WanTrainingModule` builds it, from the three weights files only: DVD's code would otherwise
  fetch Wan's files and an unused tokenizer from ModelScope and Hugging Face at run time.
- **Why a process and not comfy-dvd** (`spiritform/comfy-dvd`, the ComfyUI node pack; decision 0337): the pack
  puts DVD's pins (peft, accelerate, modelscope, its DiffSynth fork) into the farm's one ComfyUI environment, keeps
  the model on the GPU outside ComfyUI's model management (so *Free VRAM* and the process runner's claim can't free
  it), fetches its weights at run time, and gives only a picture normalised to 0–1 over the clip, not DVD's values.
- **Machines:** a Linux machine with an NVIDIA GPU and `python -m comfyfarm env install dvd` (about 6 GB; it needs
  pypi.org, github.com and git). torch 2.14.1 as PyPI has it for Linux, the CUDA 13 build. DVD's authors used torch
  2.8: if it fails on a machine with this one, tell the pipeline team. DVD in bf16 takes about 4.5 GB of the card;
  with a window of 81, comfy-dvd's author measured about 12 GB in all at 960 × 544 and 16 GB at 1280 × 720.
- **Its weights:** three files in the farm's weights folder (decision 0283), `<share.dir>/weights/dvd/...`
  (`/rdo/bank/comfy_farm/weights/dvd/...` at Rodeo), where the definition's `models:` entries say (`at`):
  `1.1/dvd_1.1.safetensors` ([FayeHongfeiZhang/DVD](https://huggingface.co/FayeHongfeiZhang/DVD), the v1.1 file,
  4.5 GB), and `wan2.1_t2v_1.3b/wan2.1_t2v_1.3b_dit.safetensors` and `wan2.1_t2v_1.3b/Wan2.1_VAE.pth`
  ([Wan-AI/Wan2.1-T2V-1.3B](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B)'s `diffusion_pytorch_model.safetensors`,
  renamed, and its `Wan2.1_VAE.pth`). A job is refused at submit when one isn't there. Wan 2.1's files are
  Apache-2.0; DVD's are CC BY-NC 4.0, which `production-cleared-licences` doesn't take: a production show is
  refused, and its menus don't list the workflow. DVD's code is Apache-2.0.
- **Its gate, on the pilot:** on a Linux machine, `env install dvd` passes its check. On `rnd`, a plate of about 150
  frames: the EXRs come back numbered like it, at its size, and in Nuke the depth is steady from frame to frame with
  no jump where windows meet (frames 61–81 and 121–141 with the defaults). Then a 720 working size, to see the card's
  memory. Not tried on a GPU yet: only with stand-in weights, on a CPU.

### Parameters for `kimodo_motion`

Python Local › Motion › Kimodo text to motion: a human motion from a sentence, with NVIDIA's
[Kimodo](https://github.com/nv-tlabs/kimodo), a kinematic motion diffusion model (decision 0353). One action a line
makes one motion of several actions, which Kimodo joins. A process, not a ComfyUI workflow: it runs on a Linux machine
with the `kimodo` runner environment. Its model, Kimodo-SOMA-RP-v1.2, is under the NVIDIA Open Model License and its
text encoder under Llama 3's, both in `production-cleared-licences` (`docs/licences.md`): production shows may run it
once Rodeo's live `policy.yaml` has the two lines.

| Param | Default | Notes |
|---|---|---|
| `prompt` | required | One action a line, up to 8: "A person walks forward and stops", "They wave with the right hand". The body's motion only: no props, no scenery, flat ground |
| `seconds` | 5 | Each action's length: one number for all, or one a line (`4 3 5`), each 0.5–10 s, the longest Kimodo was trained on |
| `takes` | 1 | 1–4 motions from the same prompt, each its own files (`_take2`...) |
| `seed` | empty | The same seed and prompt give the same motion; takes after the first use the next seeds. Empty: one is picked and the report says it |
| `fps` | 24 | 12–60, whole numbers (a rate Maya has). Kimodo makes 30; the motion is resampled with its own interpolation (quaternions) |
| `start_frame` | 1001 | Where the Maya scene's keys start |
| `steps` | 100 | Diffusion steps, 10–500: Kimodo's default is 100 |
| `clean_feet` | on | Kimodo's own clean-up of foot sliding (its C++ `motion_correction`) |
| `rest_pose` | T-pose | The skeleton's rest pose in the BVH and the Maya scene: T-pose (what HumanIK characterises) or Bones (the motion capture's own) |
| `text_encoder_on_cpu` | off | Llama 3 on the CPU: under 3 GB of GPU memory instead of about 17, a little slower |
| `output_path` | required | Where the files go: it says the show and shot too, as a text-to-image workflow's does |

- **What it writes,** for each take, named as the farm names a job's files (`<shot>.kimodo_vNNN`): a `.bvh`, SOMA's
  77 joints under a `Root` at the origin, centimetres, Y up; a `.ma`, the same as a Maya ASCII scene, joints keyed on
  every frame from `start_frame` (Euler-filtered, so no joint spins between two frames) and the rest pose (the T-pose) on the frame before, at the job's frame rate (`workflows/kimodo_motion/maya_scene.py`: Maya has no BVH
  importer and FBX needs Autodesk's SDK, which PyPI doesn't have); and a `.npz`, Kimodo's own arrays. One `.json`, the
  job's report: the actions, each take's seed and frames, and the timings.
- **In Maya,** the panel's *Import outputs* imports each take's `.ma` and makes its skeleton a HumanIK character
  (see *Maya panel*). By hand: File › Import the `.ma`, go to the frame before the motion (1000), where the
  skeleton is in its T-pose, characterise `Hips` and its children with HumanIK and retarget onto the character.
- **How:** `run.py` loads Kimodo and its text encoder from the farm's weights folder with nothing fetched (Hugging Face
  offline); LLM2Vec's adapter names Meta's gated Llama 3 repository, so the run gives transformers a copy of the
  adapter's folder whose `adapter_config.json` names the farm's own Llama 3 folder. It generates each take, cleans the
  feet, resamples to `fps` and writes the BVH with Kimodo's own writer.
- **Machines:** a Linux machine with an NVIDIA GPU and `python -m comfyfarm env install kimodo`: it needs pypi.org,
  github.com and gitlab.com, git, and a C++ compiler (g++), since the build compiles `motion_correction` (CMake comes
  from PyPI; Kimodo's CMakeLists fetches pybind11 and Eigen). About 17 GB of the card with the text encoder on it:
  a 3090, an A6000 and a 5090 all have room.
- **Its weights:** in the farm's weights folder (decision 0283), `<share.dir>/weights/kimodo/...`, each folder the
  whole Hugging Face repository: `Kimodo-SOMA-RP-v1.2/` ([nvidia/Kimodo-SOMA-RP-v1.2](https://huggingface.co/nvidia/Kimodo-SOMA-RP-v1.2),
  1.1 GB), `text_encoders/meta-llama/Meta-Llama-3-8B-Instruct/` ([meta-llama/Meta-Llama-3-8B-Instruct](https://huggingface.co/meta-llama/Meta-Llama-3-8B-Instruct),
  16 GB, gated: accept Meta's licence first), and `text_encoders/McGill-NLP/LLM2Vec-Meta-Llama-3-8B-Instruct-mntp/` and
  `...-mntp-supervised/` (McGill-NLP's adapters, MIT). A job is refused at submit when a listed file isn't there; the
  supervised adapter, which shares the first's file name, is checked by the run.
- **What it can't do:** one human skeleton; no scene or props; up to 10 seconds an action; a jump between an action
  and the next can show where Kimodo's transition is short. No constraints yet (keyframes, a path to follow), which
  Kimodo takes; no publish type for a motion.
- **Its gate, on the pilot:** `env install kimodo` passes its check on a Linux machine; a two-line prompt on `rnd`
  gives a BVH and a `.ma` that Maya imports, plays at 24 fps from 1001, and HumanIK characterises. Not tried on a GPU
  yet: only with stand-in models, on a CPU.

### Parameters for `actionmesh_v2` (on rnd)

Python Local › Motion › ActionMesh V2 mesh from video: a mesh animated to follow the subject of a shot, with Meta's
[ActionMesh V2](https://github.com/facebookresearch/actionmeshv2) (decision 0360). The plate, the subject's matte and,
if there is one, the mesh posed as in the first frame go in; the mesh comes back over the shot as one USD cache. With
no mesh, one is made from the first frame (TripoSG). A process, not a ComfyUI workflow: it runs on a Linux machine
with the `actionmesh` runner environment, and on `rnd` only, since Meta's licence is for non-commercial research and
covers what the model makes too (see *Its weights* below).

| Param | Default | Notes |
|---|---|---|
| `input` | required | The shot from the frame the mesh is posed as: a sequence with an optional `first-last` range, or a `.mov`/`.mp4`. 16 to 600 frames |
| `matte` | needed, but for PNGs with alpha | The subject in white on black, read at the plate's frames: what `sam3_mask` and the other masking workflows write. A subject on every frame. PNGs whose alpha cuts the subject out need none; the farm converts EXRs and movies without their alpha, so those do |
| `mesh` | empty | The mesh to animate, one frame: USD, OBJ, PLY or GLB, up to 8 GB, Y or Z up as its file says. An animated cache is read at its first frame. Empty: one is made |
| `smoothing` | 0.5 | How much the motion is smoothed over time, 0–10. 0.5 is ActionMesh's own (about a frame either side) |
| `faces` | 100000 | The most triangles of a made mesh, 5000–500000. Nothing when a mesh is given |
| `seed` | 42 | Another one gives another motion, and another made mesh |
| `fps` | 24 | The rate written in the cache; it changes no frame |
| `low_memory` | off | Keeps each model on the card only while it is used: the same result, slower |
| `output_path` | show default | Root folder: `<this>/<shot>/<source>.actionmesh_vNNN.anim.usd`, with a `.json` report beside it |

- **What comes back:** the mesh's points on every frame of the plate, numbered like it, in the mesh's own point order,
  with its own faces, where the mesh was. A mesh from a USD comes back to its own prims, in its file's space, to layer
  over it (as `nedo_cloth`'s garment does, decision 0282), so its UVs and materials are the file's own. A mesh from
  another format, or a made one, is one Mesh at `/geo/mesh`. A made mesh has no UVs or textures, and its size is
  nobody's: its longest side is 1.9 m.
- **What the motion is:** a free deformation, with no skeleton. ActionMesh moves 128 nodes on the mesh and skins it to
  them. It is in the mesh's own space, and there is no camera in it: a camera that moves is taken for the subject
  moving, and nothing lines the mesh up with the plate. What the plate doesn't show (the far side) is the model's guess.
- **Its report** (`.json`): the commit, the settings, how long each stage took and the most of the card's memory torch
  held.
- **How:** `workflows/actionmesh_v2/run.py` cuts the subject out by its matte, in one square for the whole shot, as
  ActionMesh's own script does, gives it the mesh as the farm read it (metres, Y up) and runs ActionMesh's own
  pipeline. Three things of its instructions are left out: RMBG-1.4 (it mattes frames that have no alpha, on flat
  backgrounds only, and is one more non-commercial model); 3D Gaussians (`gsplat`); and `diso`, TripoSG's marching
  cubes on the GPU. The last two compile against a CUDA toolkit, which a farm machine doesn't have, so scikit-image
  does that step on the CPU, for a made mesh only.
- **Machines:** a Linux machine with an NVIDIA GPU and `python -m comfyfarm env install actionmesh` (about 6 GB; it
  needs pypi.org, github.com and git, and no compiler). Meta gives no figure for the card's memory: the models are
  about 11 GB on it with a mesh given and more to make one, so take a 24 GB card first; the report says what it used.
- **Its weights:** in the farm's weights folder (decision 0283), `<share.dir>/weights/actionmesh/...`
  (`/rdo/bank/comfy_farm/weights/actionmesh/...` at Rodeo), 18 GB in three folders, each as its Hugging Face
  repository has it. None is gated:

  ```bash
  cd /rdo/bank/comfy_farm/weights/actionmesh
  hf download facebook/ActionMeshV2 --include "*.json" "LICENSE.txt" "motion_diffusion_model/*" "mesh/decoupler/*" --local-dir ActionMeshV2
  hf download VAST-AI/TripoSG --local-dir TripoSG
  hf download facebook/dinov2-large --include "*.json" "model.safetensors" --local-dir dinov2-large
  ```

  A job is refused at submit when ActionMesh's motion model or TripoSG's encoder isn't there; the run checks the other
  files and names one that is missing. ActionMesh's are under Meta's FAIR Noncommercial Research License, which
  `production-cleared-licences` doesn't take: a production show is refused, and its menus don't list the workflow.
  TripoSG's are MIT and DINOv2's Apache-2.0.
- **Its gate, on the pilot:** `env install actionmesh` passes its check on a Linux machine. On `rnd`, a shot of about
  90 frames with a SAM3 mask, locked camera, first without a mesh, then with a USD posed as its first frame: the cache
  layers over that USD in Houdini and moves as the subject does. Not tried on a GPU or with Meta's weights yet.

### Parameters for `gnm_head_fit`

Python Local › Motion › GNM head from video: a 3D head fitted to the face in a shot, with Google's
[GNM Head Prediction](https://github.com/google/GNM/tree/main/gnm/prediction) (decision 0361). A plate goes in; one
person's head comes back with its expression and pose on every frame, lined up with the plate through the camera that
comes with it. A process, not a ComfyUI workflow: it runs on a Linux machine with the `gnm` runner environment. Its
code and weights are Apache-2.0, so production shows may use it.

| Param | Default | Notes |
|---|---|---|
| `input` | required | The shot: a sequence with an optional `first-last` range, a `.mov`/`.mp4`, or one image. Up to 600 frames, one face, best undistorted |
| `matte` | empty | Only with more than one person in frame: the one to fit, in white on black, on the plate's frames. Only the box around it is used, with a quarter more on each side |
| `focal_length` | 0 | The shot's lens in mm. 0: GNM works it out, which is a guess |
| `filmback` | 0 | The width in mm of the filmback the plate covers. Needed with a focal length |
| `landmarks` | `large` | The model that places the 729 landmarks: `large`, or `small`, much quicker and less exact |
| `steps` | 2000 | How long the head is moved onto the landmarks, 100–5000. 2000 is GNM's own |
| `fps` | 24 | The rate written in the cache and the camera; it changes no frame |
| `output_path` | show default | Root folder: `<this>/<shot>/<source>.gnmfit_vNNN.*` |

- **What comes back:**
  - `head.usd`: a cache of the head on the plate's frames, 17,821 points and 17,662 quads, with eyes, teeth and tongue,
    and UVs in UDIM tiles 1001 to 1007. The points, faces and UVs are the same for everyone, in every job.
  - `neutral.usd`: the same person at rest, for a rig or to sculpt on.
  - `camera.usd` and `camera.nk`: the camera the head was fitted from, still and at the origin.
  - The plate with the fit drawn over it, as PNGs and a preview, to check it by eye.
  - `blendshapes.csv`: a line a frame of 68 OpenXR blendshapes, 0 to 1, by name.
  - `.json`: GNM's own numbers (they make the same head again with GNM), and for each frame whether a face was found,
    how sure the landmark model was, and how far the head's landmarks are from the plate's (`error_px`, the median).
- **Where the head is:** in the camera's space. Where the shot's camera moves, the head's motion is what the camera
  sees: put `head.usd` under the shot's own matchmove camera, and it goes where the actor went.
- **Its size:** one camera can't tell a large head far away from a small one nearer. GNM settles it by what heads are
  like, so the distance can be some centimetres out even with the right lens. Scale it from the camera, which keeps it
  on the plate. With no lens given the distance is a guess, and the job says so.
- **Frames with no face** (turned away, covered) are carried from the frames around them, and named in a warning.
- **How:** `workflows/gnm_head_fit/run.py` runs the steps of GNM's own examples: the face is found and followed, the
  landmarks are placed (GLR), each frame's head is guessed from its picture (GMR), and the fitter moves one identity
  and each frame's expression and pose onto the landmarks, then smooths them over the shot. The small landmark model
  looks for the face over the whole frame, as the large one would take minutes there; the large one does the rest.
- **Machines:** a Linux machine with an NVIDIA GPU (driver 580 or newer, for CUDA 13) and
  `python -m comfyfarm env install gnm` (it needs pypi.org, github.com and git, and no compiler). The fitter runs on
  the GPU. The landmark and guess models run on the CPU, as Google ships them, one frame at a time: the report's
  `timings` say how long each step took.
- **Its weights:** in the farm's weights folder (decision 0283), `<share.dir>/weights/gnm/...`
  (`/rdo/bank/comfy_farm/weights/gnm/...` at Rodeo), about 3.6 GB in four folders, each as its Hugging Face
  repository has it:

  ```bash
  mkdir -p /rdo/bank/comfy_farm/weights/gnm && cd /rdo/bank/comfy_farm/weights/gnm
  hf download google/gnm-v4 --include "v4_0/gnm_head.npz" --include "v4_0/gnm_body.npz" --local-dir gnm-v4
  hf download google/gmr-v4 --include "v4_0/tflite/gmr_head/*" --local-dir gmr-v4
  hf download google/glr-v4 --include "v4_0/tflite/glr_head_large/*" --include "v4_0/tflite/glr_head_small/*" --local-dir glr-v4
  hf download google/gnm-expression-mapper-v4 --include "v4_0/tflite/gnm_head_pca_to_openxr/*" --local-dir gnm-expression-mapper-v4
  ```

  A job is refused at submit when the head or the guess model isn't there; the run checks the others and names one that
  is missing.
- **What it leaves out:** hair, textures and lighting; several people at once (one job each, with a matte); several
  cameras of one moment; the body, which GNM Prediction doesn't fit.
- **Its gate, on the pilot:** `env install gnm` passes its check on a Linux machine. A close-up of about 100 frames with
  its lens: the fit sits on the face in the preview, and `head.usd` seen through `camera.usd` in Houdini or Nuke lies
  on the plate. Not tried on a GPU or with Google's V4 weights yet.

### Parameters for `gnm_shape`

Python Local › Geometry › GNM v4 head or body: a person made from a seed with Google's
[GNM v4](https://github.com/google/GNM/tree/main/gnm/shape) (decision 0361), its parametric model of the human head and
body. Nothing goes in. A process in the same `gnm` runner environment and with the same weights folder as
`gnm_head_fit` (above), Apache-2.0 too. It takes seconds and uses no GPU itself.

| Param | Default | Notes |
|---|---|---|
| `part` | `head` | `head`: 17,821 points. `body`: 37,105, with hands and the same face, in its rest pose. Google calls the body a preview |
| `seed` | 1 | Another seed is another person |
| `gender`, `ethnicity` | `any` | For a head, the groups GNM's own sampler was made with. Nothing for a body |
| `variation` | 1 | How far from the average person, 0–2 |
| `expression` | `neutral` | One of GNM's 20 named expressions, or `any`. It leaves who the person is as it was |
| `strength` | 1 | How strong the expression is, 0–1.5 |
| `output_path` | required | Root folder, which says the show: `<this>/<show>.gnm_vNNN.mesh.usd`, with a `.json` report beside it |

- **What comes back:** a USD mesh of quads with UVs in UDIM tiles, always with the same points and faces, and the numbers
  it was made from. No hair, clothes or textures.
- **The body** can't be posed here, and GNM's preview has no correction of the skin at bent joints yet. Google says it
  was learned mainly from adults in North America and Europe.

### Parameters for `nedo_cloth` (on rnd)

Python Local › Simulation › NeDO cloth simulation: a garment simulated on an animated body by
NeDO, the Neural Deformable Optimizer, a learned cloth solver from DUT and NVIDIA
([zhojyu/nedo](https://github.com/zhojyu/nedo); decision 0276). The garment comes back over
the body's frames as one USD cache with its own faces and point order, in the studio's scene
unit; a garment from a USD comes back to its own prims, to layer over it (decision 0282). It is a process, not a ComfyUI workflow: it runs on a Linux machine with the `nedo`
runner environment, and on `rnd` only, since NeDO's released weights are not cleared for
production (see *Its weights* below).

| Param | Default | Notes |
|---|---|---|
| `garment` | required | The garment as a mesh, one frame: USD, OBJ, PLY or GLB, up to 8 GB. As it sits on the body at the body's first frame, outside it. An animated cache (one USD with its frames, a cloth publish made of an Alembic) is taken too, and only its first frame is read. A USD of several meshes (layers of cloth) is simulated as one cloth and each mesh comes back at its own path |
| `body` | required | What it lies on, animated: one USD with its points keyed on frames and a range (`body.usd 1001-1100`), or a file a frame (`body.%04d.obj 1001-1100`). The same points on every frame, every frame of the range |
| `fabric` | medium | `light` (a thin dress), `medium` (NeDO's default) or `heavy` (a thick sheet): the weight and the stretch and bend stiffness of NeDO's own examples |
| `iterations` | 15 | Solver iterations a step, 3–60. NeDO's own examples use between 5 and 40; more takes longer |
| `substeps` | 12 | Solver steps between two frames, 2–60. 12 at 24 fps is close to NeDO's own step of 1/300 s; more for fast motion |
| `friction` | 0.6 | Of the cloth on the body, 0–2 |
| `contact_mm` | 4 | How far off the body's surface the cloth rests, in millimetres (1–30) |
| `pin_stiffness` | 1000 | How hard a pinned point is held to its spot on the body, 1–100000: 1000 is what NeDO's own examples use. Nothing when the garment has no pins (see *Pins* below) |
| `fps` | 24 | Used when the body's file states none (a file a frame). A USD from Houdini states its own |
| `output_path` | show default | Root folder: `<this>/<shot>/<garment>.nedo_vNNN.cloth.usd`, with `<garment>.nedo_vNNN.json` beside it |

- **From Houdini:** in the AI Farm panel on `rnd`, pick the workflow, select the garment's SOP
  and click **From selected** on *Garment*, then the body's SOP and **From selected** on
  *Body*, which takes the playbar's frames (see *Houdini panel*; an Alembic body needs an
  Unpack SOP first). The exports are in world space, so the two sit as the scene has them.
  When the job is done, **Import outputs** loads the cache.
- **What comes back:** `.cloth.usd`, the garment's points keyed on the body's frames, in its
  own point order, with its faces as they were given (quads stay quads): it lies over the
  garment it came from, point for point. The job's card says its frames, counts and unit.
  - *A garment from a USD* (decision 0282) comes back to its own prims: each mesh at the same
    path, under parents of the same types, with its faces, its points and extent on every
    frame, and its `name`, `path` and `pintoanimation` primvars, as a cfx cache carries them
    (no UVs, normals or other primvars). The points are in each mesh's own space, the garment file's transforms
    undone frame by frame, and the file writes no transform, in the unit and up axis the
    garment was read in: layered over the garment's file in the stack, as a payload over the
    model, it lines up and nothing moves twice. On its own it lines up only where the
    garment's hierarchy has no transform. A mesh inside an instance can't be overridden, so a
    garment with one comes back as below.
  - *A garment from an OBJ, a PLY or a GLB* comes back as one Mesh at `/geo/mesh`, in the
    studio's unit. `.json` is a report: the solver's commit, the checkpoint's
  SHA-256 and whether it is NeDO's release, the settings, how long it took and where the time
  went (`timings`, in seconds: `python`, `imports` and `gpu`, together `start`, what a new
  process costs; `setup`, NeDO laying out the cloth and the body; `simulation`, NeDO's own
  count; `total`), the card's memory (`gpu_memory`, in GiB: its `total`, `in_use_at_start`
  by other programs too, the `peak` in use while NeDO ran, looked at five times a second, and
  `torch_peak`), and the worst of NeDO's own measures over the run (how far an edge
  stretched, how deep the cloth went into the body).
- **Memory:** what NeDO needs on the card grows with the faces of the garment and the body,
  and with the body's frames: it puts the whole animation on the card as it starts (frames ×
  body points × 12 bytes: 300 frames of a 100,000-point body are 0.36 GB). The result is not
  on the card: each saved frame goes to the machine's memory as it runs. A collision body of
  20,000 to 50,000 points is light and enough for cloth. A job that runs out says how much
  NeDO asked for and how much was free, and how much other programs held when it started.
- **Its stages**, as the job's progress and its Timeline show them, each with how long it
  took: *NeDO is starting: Python, torch, Warp and NeDO loading*, *waking the GPU*, *NeDO is
  laying out the cloth and the body on the GPU* (on a machine's first run this compiles Warp's
  kernels, a few minutes; Warp keeps them for the next), then *simulating: frame N*, every 5
  frames.
- **Pins** (decision 0284): a garment point whose `pintoanimation` point attribute is 1, as
  Vellum names it (0.5 or more counts), is held to the body: to the spot of the body nearest
  it at the first frame, at the distance and on the side it started, so a waistband or a strap
  goes where the body takes that spot, turned with it. It is NeDO's own attachment, a spring of
  the job's `pin_stiffness` pulling the point there each step, so a pin can give a little
  under load. In Houdini, a Vellum setup's `pintoanimation` is exported as it is by From
  selected; in a USD it is a `pintoanimation` primvar a point (a value for the whole mesh pins
  all of it; one given a face pins nothing, and the job says so). A mesh that says none pins
  nothing. The job's card says how many points are pinned, its report how far the furthest
  was from the body, and it warns of a pin more than 5 cm from the body, which is held that
  far off. Pins hold to the body only, not to the garment's own animation, as the garment is
  one frame.
- **How it starts:** as the garment was given, at rest, on the body's first frame. A body that
  is already moving there is a jolt for the cloth: give the body a few frames of run-up, as for
  any cloth solver. One state is saved a frame.
- **What it warns of:** more than 1 % of the cloth's edges stretched past four times their
  length at some point (NeDO's own mark of a run gone wrong: more steps a frame or more
  iterations help); the cloth deeper in the body than twice the contact distance; a garment or
  a body smaller than 2 cm or larger than 30 m as the farm read it, which is a file in another
  unit than it says; points of the garment that no face uses, which stay where they were.
- **What it refuses, before NeDO starts:** a garment with no faces, a body with no faces or of
  one frame, frames missing from the body's range, points that are not numbers. A body whose
  point count changes over its frames is refused when the farm reads it.
- **What it doesn't do yet:** sew panels together, which NeDO's scene files can hold. A
  garment the body's shape doesn't hold up, and nothing pins, slides off. Cloth against the
  body and against itself only.
- **How:** the farm reads both inputs into arrays in metres, Y up, in the `geo` environment
  (see *Geometry the farm reads into arrays*). `workflows/nedo_cloth/run.py` writes them as a
  NeDO scene (`garment.npz`, `body.npz`) with a plan of the job's settings over NeDO's own
  `config.yaml`, and runs NeDO's entry point on it as a child: `run_rollout` of
  `upstream/infer.py`, copied unchanged from NeDO's repository under its Apache-2.0 licence,
  with the solver's package installed from the same commit by the environment. `launch.py`
  calls it as `infer.py`'s own `main()` does and marks the time as each part starts. It follows NeDO's `metrics.jsonl` for the
  job's progress, takes the garment's points at each frame out of `rollout.npz`, and leaves
  them as arrays the farm writes as USD in the studio's unit (see *Geometry the farm writes
  from arrays*). A failed run keeps NeDO's log and its plan in the run's folder.
- **Machines:** a Linux machine with an NVIDIA GPU, with both environments built: `python -m
  comfyfarm env install geo` and `env install nedo` (about 6 GB; it needs pypi.org and
  github.com, and git). The environment takes torch 2.14.1 and Warp 1.18.0 as PyPI has them for
  Linux, which are CUDA 13 builds (the CUDA the farm's ComfyUI runs); Warp's needs an NVIDIA
  driver of the R580 series or newer. NeDO's authors tested CUDA 12 builds: if NeDO fails on a
  machine with these, tell the pipeline team (decision 0276 says what changes). The first job
  on a machine compiles Warp's kernels, which takes a few minutes; the job's stage says so.
- **Its weights:** NeDO's repository holds one checkpoint, `checkpoints/2026-12-05.pt` (462
  KB). It isn't on the form (decision 0283): copy it, renamed, to the farm's weights folder in
  the bank folder, `<share.dir>/weights/nedo/2026_12_05/nedo_2026_12_05.pt`
  (`/rdo/bank/comfy_farm/weights/...` at Rodeo), where the definition's `models:` entry says
  it is (`at`). A job is refused at submit when it isn't there, and a machine that can't read
  it says so. It is not in this repository and the farm doesn't fetch it; the report names the
  file and its SHA-256, and says whether it is NeDO's release. NeDO's code is Apache-2.0, and the
  checkpoint was trained on HOOD, ContourCraft and VTO-Dataset data, which rest on SMPL bodies
  and AMASS motion, licensed for research only. So the definition tags it
  `apache-2.0-noncommercial-training-data`, which `production-cleared-licences` doesn't take:
  a production show is refused, and its menus don't list the workflow. Legal says whether such
  weights can be used on a show; a checkpoint Rodeo trains on its own data is another folder
  beside it, a change to the `models:` entry, and a new licence tag to review.
- **Its gate, on the pilot** (step 7 of *Files that are not images* in `docs/plan.md`): on a
  Linux machine, `env install nedo` passes its check. From Houdini on `rnd`, a garment over a
  body with a few seconds of motion: the cache comes back, **Import outputs** loads it, and it
  lies on the body through the range in the scene's unit, with the garment's own points. Tell
  Claude what the job's report and warnings say, and what NeDO's log says if it fails.

### Parameters for `flux2_klein_edit`

ComfyUI Local › Image › Flux 2 Klein 4B edit: one image edited from a prompt, on the farm's own
GPUs (fal.ai's Flux 2 Pro and Nano Banana edits run at fal.ai).

| Param | Default | Notes |
|---|---|---|
| `input` | required | One image: a file, or a sequence or movie with its frame after it |
| `prompt` | required | What to change, and what to keep (position, pose, framing) |
| `negative` | empty | What the image should not have |
| `megapixels` | 1.0 | The output's size (0.25–4), keeping the input's shape: 1 ≈ 1024 × 1024 |
| `seed` | the workflow's | The same seed and prompt give the same image; change it for another take |
| `output_path` | show default | Root folder: the image goes to `<this>/<shot>/<source>.kleinedit_vNNN.<frame>.png` |

The edit comes out as an 8-bit PNG at the size asked for, not the input's. Fixed in the
workflow: 20 steps of euler at CFG 5, the input as the model's reference. Only ComfyUI's own
nodes. Each machine needs `Flux2/flux-2-klein-base-4b-fp8.safetensors` (diffusion_models),
`Qwen/qwen_3_4b.safetensors` (text_encoders) and `full_encoder_small_decoder.safetensors`
(vae), all Apache-2.0.

### Parameters for `sam3_ltx_alpha`

| Param | Default | Notes |
|---|---|---|
| `input` | required | The plate: a sequence with an optional `first-last` range, or a `.mov`/`.mp4` (timecode frame numbers). Up to 960 frames |
| `subject` | required | What to matte: one word or a short phrase SAM3 knows (`person`, `car`, `dog`, `red car`). When SAM3 finds several, the one it scores highest is matted and the others (the nearest 8) are painted out |
| `pick_frame` | first frame | The frame number SAM3 looks for the subject on. Give one where it is clearly visible if it enters later; it is tracked backward as well as forward from there |
| `output_path` | show default | Root folder: frames go to `<this>/<shot>/<source>.matte_vNNN.<frame>.png`. Same rules as above |

The alpha comes out as 16-bit grey PNGs (*AI Farm Save Image* with `bit_depth` 16), one
per input frame, at the input's size. Fixed in the workflow: Best quality (two LTX passes,
the second on a plate with everything but the subject painted out), 24 fps, seed 42,
SAM3 threshold 0.3. Plates bigger than 1920×1088 are matted at that size (LTX alpha-gen's)
and the alpha is scaled up to theirs.

It runs [Comfy Pro Alpha Generator](https://github.com/rik-python/ComfyUI-Comfy-Pro-Alpha-Generator)
(GPL-3.0) without its picker: *AI Farm Pro Alpha* (`comfyui_nodes/comfyfarm_nodes/pro_alpha.py`)
asks SAM3 for the subject on the pick frame, writes the picks the picker would, and adds the
generator to the graph. What each machine needs on top of LTX 2.5:

- The node packs ComfyUI-Comfy-Pro-Alpha-Generator (git, 74e4368) and SAM3 (the Nodes
  Manager's *SAM3* by pznodes, 0.1.21), once for every machine in the farm library's
  `custom_nodes` (`/rdo/bank/comfy_farm/comfyui/custom_nodes`, `B:\comfy_farm\comfyui\custom_nodes`)
  as `ComfyUI-Comfy-Pro-Alpha-Generator` and `comfyui-sam3`: the farm finds a pack by its
  folder name. No machine may have its own copy as well: two SAM3s register the same web
  route and ComfyUI stops at start ("method POST is already registered"); `comfyui sync`
  moves a local copy aside. SAM3 sets up its own Python environment with `comfy-env` (pixi,
  in the user's `~/.ce`) the first time ComfyUI starts with it, which needs the internet once.
- On Linux, enough open files. SAM3 runs in its own process and hands each result to
  ComfyUI in shared memory, one open file per tensor ComfyUI holds: a tracked shot is one
  per frame and object, past the usual limit of 1024 ("[Errno 24] Too many open files").
  The agent raises the limit to the machine's hard limit for the ComfyUI it starts (its
  log's `started by agent` line shows it). A ComfyUI started by hand needs
  `ulimit -n $(ulimit -Hn)` first. Raising the hard limit itself needs root (limits.conf).
- LTX 2.5's conv video VAE, `ltx-2.5-video-vae-conv-bf16.safetensors`, in the library's
  `models/vae`: only it can encode the plate that guides alpha-gen.
- SAM3's and ViTMatte's models in ComfyUI's own models folder, where those packs read them
  (they ignore `extra_model_paths.yaml`): `ComfyUI/models/sam3/sam3.safetensors` and the
  folder `ComfyUI/models/vitmatte/vitmatte-base-composition-1k/`. Copy them from
  `/rdo/bank/comfy_farm/comfyui/models/` (or link the folders). Without them a job stops
  with the paths, instead of the packs downloading 4 GB from Hugging Face mid-job.

The generator also saves its own copy of the alpha in ComfyUI's output folder
(`comfyfarm_pro_alpha/`); the next run clears it, with the generator's temp files. The
author's timings on a 5090: about 25 minutes for 247 frames at 1080p.

### Parameters for `chord_pbr`

| Param | Default | Notes |
|---|---|---|
| `input` | required | A texture file, its UDIM tiles (`.../rock_diffuse.%04d.png`, gaps fine, optional range), or a folder holding one texture. png/jpg/tif/webp, or exr (converted to color_picking first). Larger than 1024 px: scaled to 1024 first |
| `output_path` | show default | Root folder: maps go to `<this>/<shot or asset>/<source>.chord_vNNN/`. Same rules as above |
| `uvset` | `map1` | `map` + 1–2 digits, optionally `-oneWord` (`map10-preview`) |
| `tile` | `noTile` | `tile` / `noTile` / `auto`. auto: UDIM tiles are `noTile`, a single texture is `tile` (UDIM 1001) |
| `state` | `defState` | One camelCase word (`damaged`) |
| `description` | empty | One word after the channel: `color01-sand` |
| `numbering` | `udim` | What the number in the input names is; `frame` for an animated texture |

```bash
python comfyfarm_client.py submit chord_pbr \
    "input=/rdo/shows/<show>/_asset/rockA/cg/textures/src/" state=damaged --wait
```

**Naming and layout** live in `config.yaml` under `paths`: `context_patterns` (where
show/seq/shot sit in a path), `output_root` (default root) + `output_dir` (`{root}/{shot}`),
`frame_name` / `preview_name` (file names; tokens `{source} {folder} {show} {seq} {shot}
{tag} {version} {frame} {ext}`) and `no_write_dirs`. `config.example.yaml` documents each.
Keep `{version}` in `frame_name`: it's what keeps runs in the same shot folder apart.
Changing it only affects jobs submitted afterwards.

### Preview movies

Every job that writes two or more frames gets a preview movie: once the frames are renamed, the
agent that ran it encodes them into an H.264 MP4 next to them, named by `paths.preview_name`,
e.g. `305046_0010.plate.alpha_v002_preview.mp4`. The dashboard plays it in the job's details,
with its path (copy button); in the queue, ▶ marks the jobs that have one.

- **The frames as they are:** PNG is display-referred, so there's no colour conversion (a matte
  shows grey), and no burn-ins. Tagged BT.709.
- **Frame rate:** the input movie's, when the input is a movie; otherwise `preview.fps` (24).
- **Size:** frames wider than `preview.max_width` (1920) are scaled down, aspect kept.
- **Numbering:** the movie's timecode is its first frame's number (1001 is `00:00:41:17` at 24
  fps), so a preview used as an input is numbered like the frames.
- **Which jobs:** not a single image (Wan) or texture maps (CHORD). A workflow's manifest can
  say `preview: false`; one with a video node of its own (`outputs.preview`) keeps that instead.
- **Cost:** made while the outputs are collected, when the GPU is already free for the next
  job: a few seconds for a shot. The agents' ffmpeg (from `imageio-ffmpeg`) needs no setup.
- **When it can't be made:** a warning on the job; the frames are what counts, and the job is
  done.

The settings (`preview:` in the manager's `config.yaml`: `enabled`, `fps`, `max_width`, `crf`)
are frozen into each job at submit, so every agent makes the same movie and a change only
affects jobs submitted afterwards.

### Provenance

With `provenance: {enabled: true}` in the manager's `config.yaml`, the agent that ran a job
writes a JSON file beside its outputs, before it reports the job done (decision 0038). A file
found on disk later says where it came from, and the retention sweeper (to come) will delete
only the files one lists.

- **Its name** follows the outputs': `305046_0010.plate.alpha_v002.provenance.json` beside
  `305046_0010.plate.alpha_v002.1001.png`. Files of other kinds (a report, a movie, a model)
  are named the same way. A texture folder gets `provenance.json`, and a set of batches
  one per batch (`provenance.002.json`).
- **What it says:**
  - the job, the attempt, the user and the name;
  - the definition's name and fingerprint;
  - the machine, its GPU and driver, and the farm's build;
  - what ran it: ComfyUI's version, commit, Python and torch, and how the machine differed
    from the farm's environment file; or a process's environment, its build and the release
    it came from;
  - when it was dispatched, started and finished, and the run's seconds;
  - the inputs with their frame range, the ShotGrid Versions, and the published files a client
    said it read them from (`inputs.published`, decision 0235);
  - the parameters;
  - the output folder, every file the job wrote there, and the warnings.
- **Paths** are studio paths (`/rdo/shows/...`), whichever machine ran the job.
- **When it can't be written:** a warning on the job; the outputs stand and the job is done.
- **Where to see it:** the dashboard's job details give its path (Provenance), and
  `GET /api/v1/jobs/{id}` gives it as `outputs.provenance_posix`.
- **The EXR stamp:** each texture map's EXR carries two string attributes in its header
  (decision 0039), so a map copied away from its folder still says where it came from:
  - `comfyfarm:job`: the job's id (`http://<manager>:9090/#queue?job=<id>` opens it on the dashboard);
  - `comfyfarm:provenance`: the provenance file's name in the map's folder.

  Nuke shows them in a Read's metadata as `exr/comfyfarm:job` and `exr/comfyfarm:provenance`
  (a ViewMetaData node, search `comfyfarm`). From a shell: `oiiotool --info -v <map>.exr`.

The setting is frozen into each job at submit: a change only affects jobs submitted afterwards.

**The job's record in each picture** (decision 0331) is a switch of its own, `provenance: {pictures: true}`,
off by default, and needs no provenance file. Each PNG and EXR a job writes then carries the job's record: the
workflow, every parameter as submitted, the inputs, the artist and the job's id. It is the record a published
workfile's node carries (*The farm's own publish graph*), so the Nuke client builds the job's AI Farm node from a
Read of the picture (*From a picture* under *AI Farm node*).

- **Where it is:** text named `comfyfarm:record`, base64 of the record's JSON: a PNG's `tEXt` chunk, an EXR's
  string attribute (Nuke shows the EXR's as `exr/comfyfarm:record`; it shows nothing of a PNG's text).
  `oiiotool --info -v <file>` shows both.
- **Who writes it:** the farm's own save node, as it writes each file, so no frame is written twice. A PNG
  another node wrote (`ltx25_alpha_gen` saves with WAS Image Save) or an outside provider sent gets it from the
  agent once the frames are collected: one text chunk added, the picture's bytes as they were. A frame that can't
  take it is a warning on the job. A texture set's maps carry it too: oiiotool copies it from the PNG.
- **What doesn't carry it:** JPEGs, movies, an EXR the farm's save node didn't write, anything made before the
  switch, and a picture another program wrote again (a comp rendered by Nuke).
- **Published pictures** are copies, byte for byte, so they carry it.
- **Who can read it:** anyone handed the file. It holds the prompt, the inputs' paths and the artist's login.
  The switch is the whole farm's: leave it off if the farm's pictures leave the studio as they are.
- **Deploying it:** the manager and every agent take the pull (`setup.sh`, restart). Each agent's ComfyUI
  restarts once for the new save node, as after any change to the farm's nodes; a machine not yet updated writes
  pictures without it and nothing fails. The switch is read as each job is given to a machine, so it covers jobs
  queued before it. A record over 64,000 characters stays out of the pictures.

To check it: set `provenance: {pictures: true}`, restart the manager, update and restart an agent, and run a job
of an image workflow. `oiiotool --info -v` on a frame lists `comfyfarm:record`. In Nuke (restarted, for the
bank's client), read the frames, select the Read and pick *AI Farm ▸ Build the node of a published job*: the
job's node appears above it with the job's settings. Publish the job and do the same on a Read of the published
frames. Then `ltx25_alpha_gen`, whose frames get it from the agent: the same.

### Job metrics

Each job leaves one small row in the manager's database when it finishes (done, failed or
cancelled), and the row stays when the job itself is deleted (decision 0040). It is how much
the farm ran, for whom and on what, after the jobs are gone.

- **What a row holds:**
  - the job, its kind (a job, a texture set, or one batch of a set, with its set);
  - the workflow and its fingerprint;
  - the user and the show;
  - the machine and its GPU type;
  - how it ended, its attempts, and its frames or tiles;
  - when it was submitted, given to a machine, handed to the runner, started on the GPU and
    finished.
- **Never in a row:** its parameters, prompts, paths or error messages.
- **A job that finishes again** (retried, or a set's failed batches run again) keeps one row,
  with its last outcome.
- **Jobs that had already finished** when the manager first ran this get their rows when it
  starts. Their GPU type is empty: it is noted when a job is given to a machine, and the job
  record now says it (`gpu`).
- **To read them:** `GET /api/v1/job-metrics` (JSON), or with `?format=csv` for a spreadsheet,
  for example
  `http://wrk1125l.rodeofx.com:9090/api/v1/job-metrics?format=csv&since=2026-11-01`. Each row
  gives local times and how long each part took:
  - `wait_seconds`: submitted until given to a machine;
  - `prepare_seconds`: inputs prepared;
  - `gpu_wait_seconds`: waiting for the GPU;
  - `run_seconds`: on the GPU, outputs collected;
  - `total_seconds`: submitted until finished.

### Policy

Which shows may use the farm, and with which definitions, is the farm's policy (decisions
0007, 0043): `policy.yaml` in the bank folder (`share.dir`), edited by the farm's admins. A
job the policy refuses is never planned: the artist reads which rule refused it, why, and
who to ask.

```yaml
policy:
  enabled: true            # in the manager's config.yaml; off by default
  file: policy.yaml        # a name in share.dir, or a path of its own
```

- **Rodeo's licence rules** (decision 0070) are in `policy.example.yaml`: production shows
  take only models whose licence is cleared for Rodeo (`production-cleared-licences`: Apache-2.0,
  MIT, Meta's SAM License, BSD-3-Clause, the Llama 3.1 and Gemma terms, the OpenRAIL-M licences,
  and models licensed with their use through a provider's API; every local licence and what it
  clears is in `docs/licences.md`); the
  others, CHORD's research-only weights among them, run on `rnd` only; LTX-2.x runs on no show
  (`no-licence-rodeo-lacks`: it needs a paid licence Rodeo doesn't hold); and a definition that
  doesn't list its models is refused (`unlisted_models: deny`). Every definition in the repo
  lists its models, and `tests/test_licences.py` keeps it so: a definition with a licence no
  rule names yet needs a rule first.
- **Start from `policy.example.yaml`.** Each rule names its shows (patterns work: `ret*`;
  `*` is every job, its show known or not), shows to leave out (`except: [rnd*]`), and a
  reason the artist reads.
  - A show rule says `deny: all`, `deny: [definitions]` or `allow: [definitions]` (only
    those).
  - A licence rule (under `licences:`) says `deny: [licences]` or `allow: [licences]`.
    These are the licences of the model weights a definition lists under `models:` in its
    `process.yaml` (decision 0044). Licences are compared without case.
  - `unlisted_models` (allow or deny) is for a definition that doesn't list its models, on a
    show a licence rule is for. `models: []` says it uses no weights.
  - A quota (under `quotas:`) sets `max_jobs` and/or `max_frames` (tiles, for textures):
    the most that may be queued or running at once (decision 0045). The count is per show
    (`per: show`, the default), per user over all the rule's shows (`per: user`), or for the
    shows together (`per: all`). A texture set counts as one job; its frames are its
    unfinished batches' tiles. The refusal says how many are queued and what the most is.
  - A provider rule (under `providers:`) says `allow: [outside providers]` or
    `deny: [providers]` (decision 0058). See *Outside providers* below.
  - A budgets rule (under `budgets:`) gives its shows a cap: what each may spend at outside
    providers over its life (decision 0060). See *Budgets* below.
  - Every rule naming a job's show is checked, and the first that refuses it is named.
  - `other_shows` (allow or deny) is for shows no rule names.
  - `unknown_show` is for a job whose show can't be worked out.
  - `contact` is named in every refusal.
- **Check a file before it goes in the bank:**
  `python -m comfyfarm policy check /path/to/policy.yaml`. It validates the file and every
  definition it names against this checkout's `workflows/`, and lists the rules and the
  models and licences each definition lists. Notes point out:
  - definitions that don't list their models;
  - files `deploy/comfyui/environment.yaml` gives a definition that its `models:` leaves out;
  - licences a rule names that no definition carries, which may be a typo.
- **The manager reads it again when it changes** (within seconds).
- **A file that doesn't validate isn't taken.** The last valid one stays in force, and the
  manager keeps a copy in `data/policy.json` so a restart keeps it too.
  `GET /api/v1/policy` shows the rules in force and what's wrong with the file.
- **The dashboard's Policy page**, shown when policy is on, is read-only (decision 0047):
  - where the rules came from and when, and the file's error if it isn't taken;
  - the show rules, licence rules and quotas;
  - what is queued or running against each quota, a full one marked;
  - the models and licences each definition lists.

  It reads again every 15 seconds while it's open. With policy
  on and no valid file ever read, nothing is planned, so a client's restriction can't
  lapse because of a typo.
- **Checked when a job is planned:** the dashboard's and Nuke's preview, every submit,
  Run again, Batch Submit's rows, and a set's Retry failed. A submit plans under the
  submit lock, so two submits can't both take a quota's last place.
- **Checked again when a machine would take a queued job** (decision 0046), against the
  show and licence rules as they are then. A job a rule written since it was queued refuses
  fails with "Not run: the farm's policy changed after it was queued" and the rule. Quotas
  aren't asked again: they are for new submissions. A job already on a machine runs to the
  end. While the policy can't be read (on, and no valid file ever read), queued jobs wait.
- **Identity is trusted until API keys come.** Show and licence rules are by show and
  definition. Quotas per user count the name the client sends, so they keep honest users
  within a share, not anyone determined to get round them.

#### Outside providers

A workflow that runs at an outside provider (fal.ai; `offsite: true` in its
`providers/<name>.yaml`) sends the show's images and prompts outside Rodeo. The policy is
where that is signed off (decision 0058):

- **No show may use one until a rule allows it.**
- **Its jobs need a known show,** from the input path or given. A menu drawn without a
  show (the dashboard's) lists it if a rule allows it on some show; the job's own show is
  checked when it is planned.
- **With policy off, no show may use one.** `providers.enabled` in config.yaml switches a
  provider on for the farm; the policy says which shows may use it.
- **A `deny` rule refuses a provider on its shows**, the farm's own too
  (`deny: [python-local]`). A deny wins over an allow, so `shows: [rnd*]` with
  `allow: [fal]` and a rule for `rnd2` with `deny: [fal]` leaves rnd2 out. An `allow` names
  outside providers only: the farm's own need no allowing.
- **The pilot's rule** allows fal.ai on `rnd` alone, so no client material reaches the
  pilot's account (`policy.example.yaml`):

  ```yaml
  providers:
    - name: pilot-fal-on-rnd
      shows: [rnd]
      allow: [fal]
      reason: The fal.ai pilot runs on rnd alone, so no client material reaches the pilot's account
  ```
- **Where it is checked:**
  - when a job is planned. A refusal names the rule, or says no rule allows the show
    (`Policy: providers`);
  - in the menus: Nuke's are for the session's show, so another show's fal.ai workflows
    are marked with the reason;
  - again when the gateway would take a queued job, so a rule taken away fails the jobs it
    allowed;
  - for the farm's own reference jobs (evals) too, which have no show: one at an outside
    provider is refused.
- **`comfyfarm policy check`** lists the provider rules and, for each outside provider, the
  shows that may use it.
- **The Policy page** shows them under *Provider rules*.

#### Budgets

A job at an outside provider costs money. The farm keeps a ledger of what each show's jobs
spend, against a cap per show for the life of the show (decision 0060). Without a
`budgets:` section, no show may spend anything.

```yaml
budgets:
  other_shows: 0         # the cap of a show no rule names
  confirm_above: 5       # a job estimated at this or more needs a yes first
  warn_at: 0.8           # an alert once a show has spent this share of its cap
  rules:
    - name: pilot-rnd
      shows: [rnd]       # each show its own cap; the first rule naming a show gives it
      cap: 50            # US dollars, for the life of the show
      reason: Peter's fal.ai pilot, on his own fal.ai account
```

- **Checked when a job is planned.** The preview says what the show has left after the job,
  and a job that doesn't fit is refused with the rule named.
- **Checked again as the job is queued**, in the same transaction as the job itself, so two
  submits can't both take the last of a cap.
- **Held from the moment it is queued.** The job's estimate counts against its show's cap.
  When the job ends, its money is:
  - *charged*: the provider had it (it is done, or its request's id is known);
  - *released*: it never reached the provider (it never left the queue, or the gateway
    says nothing was sent);
  - *unsure*: it may have reached the provider, and the farm can't tell. It is held like a
    charge.

  The ledger never guesses down. Once the provider's bill is read (below), a job it charges
  is *billed* at what it charged.
- **A paid job is never queued again.** A paid job its gateway lost, or whose gateway
  stopped checking in, fails instead, since a second run would be paid for twice. It says
  to look in the provider's request history.
- **A cancel while a paid job is prepared goes to its gateway,** which says whether it was
  sent.
- **A job of `confirm_above` or more waits for a yes.** The farm answers 409 with the
  estimate. The dashboard, the Nuke panel and node ask, then send it again with
  `confirm_cost`, the amount said yes to. The command-line client takes `--yes`. It is a
  courtesy: the cap is what holds.
- **Shown:**
  - each paid job's money in its Queue row and its details;
  - each rule's cap and what its shows have spent or hold on the Policy page, under
    *Budgets*;
  - in `comfyfarm policy check`.
- **An alert** (`alerts.budgets`, on with alerts) fires when a show reaches its `warn_at`
  share of its cap, and again at the cap.
- **The cap rests on the show name the client sends** until the Rodeo login (phase 13).

#### The providers' bills

The billing keys are on the gateway, so the manager asks it to read each provider's bill
and balance, and settles the ledger by it (decision 0061). In the manager's `config.yaml`:

```yaml
ledger:
  nightly: false         # true: the bills are read each night at `at`
  at: "05:00"            # the manager's local time
  grace_hours: 48        # a job its bill doesn't show this long after it ended is taken as not charged
  balance_below: 0       # an alert when a provider account's balance is below this many dollars; 0: off
```

- **Reading.** Each night at `at` (with `nightly`), or when asked on the manager's host, the
  gateway's next check-in is answered with the time to read. It reaches back to the oldest
  job the bill hasn't settled yet, and at least a day before the last read; fal.ai's bill
  reaches 90 days back. The gateway reads every page with its billing key, then the
  balance, and sends them back. A bill that couldn't be read changes nothing, and says why.
- **What the bill settles:**
  - a job the bill charges is *billed* at what it charged, discounts taken off;
  - an *unsure* job (its request's id never known) takes a charge for its endpoint that the
    farm can't place, between its job's queueing and an hour after it ended;
  - a job the bill should show by now and doesn't (it ended `grace_hours` before the end of
    the time read): a charged one is billed $0, an unsure one released. Only jobs of the
    account read.
- **Charges no job of the farm's is for** (other use of the same account) are kept and
  shown, apart from the farm's.
- **Top-ups.** Money put on a provider account is recorded on the manager's host, for the
  Spend page: `python -m comfyfarm spend topup fal 50 --note "IT, PO 1234"` (`--account`
  when the ledger knows more than one).
- **On the manager's host:**

  ```bash
  python -m comfyfarm spend                 # each show and provider account, and the last bills read
  python -m comfyfarm spend reconcile       # read the providers' bills now, and say what they settled
  python -m comfyfarm spend topup fal 50    # money put on fal.ai's account
  ```
- **The Spend page** (Admin › Spend), shown when an outside provider is switched on, is read-only:
  - each show: its cap, what it has spent or holds (billed, at estimates, unsure, running)
    and what is left;
  - each provider account: its balance as the provider last said, what was topped up, what
    the farm's jobs spent, other charges on its bill, and its last bill read;
  - the jobs, for a show and dates, with a CSV of them (`GET /api/v1/spend?format=csv&show=
    &since=&until=`, both days in);
  - the top-ups.
- **Alerts** (`alerts.bills`, on with alerts): a bill the gateway couldn't read when last
  asked, and a balance below `ledger.balance_below`.

### Prometheus metrics

`GET /metrics` gives the farm's numbers in Prometheus' text format, for a Prometheus or a
Grafana Agent to scrape (decision 0048). Every number comes from what the manager already
holds, and nothing needs switching on:

- **the manager:** `comfyfarm_manager_info{build}`, `comfyfarm_manager_start_time_seconds`;
- **the queue:**
  - `comfyfarm_jobs{status,workflow}`, the jobs in each active state (a texture set's
    batches, not the set);
  - `comfyfarm_queue_oldest_seconds`;
- **finished jobs,** from `job_metrics`, so they outlive the jobs:
  - `comfyfarm_jobs_finished{workflow,outcome,gpu}`;
  - `comfyfarm_job_run_seconds_sum`/`_count{workflow,gpu}` and
    `comfyfarm_job_frames_sum{workflow,gpu}`: seconds a frame is the one over the other;
  - `comfyfarm_job_wait_seconds_sum`/`_count{workflow,outcome}`;
- **machines:** `comfyfarm_machine_up`, `_runner_up`, `_drained`, `_jobs` and
  `_info{agent,gpu}`, each by `machine`; `comfyfarm_machine_health_ok`, 1 while the machine's
  last health check passed and 0 while it failed, for machines that run one (see *Health
  checks*); `comfyfarm_machine_on_trial`, 1 while the machine is on trial or failed its trial
  and 0 once it passed, for machines that stood one (see *A machine's trial*);
- **GPUs:** `comfyfarm_gpu_utilization_ratio` and `comfyfarm_gpu_memory_used_bytes`/`_total_bytes`
  `{machine,gpu,name}`. Use and memory come from `gpu_probe` (nvidia-smi); with the probe
  off, memory comes from ComfyUI's report;
- **the policy and the sweeper:** `comfyfarm_policy_enabled`, `_in_force`, `_file_error`; the
  sweeper's latest report as `comfyfarm_sweep_expired`, `_files`, `_bytes`, `_problems` and
  `_last_run_timestamp_seconds`.

Every family is a gauge: a job finishing again replaces its `job_metrics` row, so its
counts can go down. A scrape every 30 to 60 seconds is plenty:

```yaml
scrape_configs:
  - job_name: comfyfarm
    static_configs: [{targets: ["wrk1125l.rodeofx.com:9090"]}]
```

### GPU history

The manager keeps each machine's GPU use and memory over time, for the dashboard (decision
0049), in its own database. Nothing else needs running.

```yaml
gpu_history:
  sample_seconds: 60       # in the manager's config.yaml
  days: 7                  # 0 keeps none
```

- **Sampled from what each agent last reported,** every `sample_seconds`. Each GPU of each
  machine checking in gets one sample: its use and memory, and the jobs the machine held.
  - Use needs `gpu_probe` on in the machine's `agent.yaml` (nvidia-smi).
  - Without it, only memory, from ComfyUI's report.
  - A machine that isn't checking in isn't sampled, so its gap shows.
- **Samples older than `days` go,** once an hour.
- **`GET /api/v1/workers/{name}/gpu-history?hours=24`** gives a machine's samples over the
  last hours, oldest first. Over a long span they're averaged into steps, about 500 per GPU
  at most: use averaged, memory and jobs at their highest.
- **On the dashboard,** the Machines page's *GPU history* panel draws it (decision 0050): a
  graph per GPU over the last hour, 6 hours, 24 hours or 7 days.
  - Use (gold) and memory in use (red) share one scale, 0 to 100% of the card. Shaded: the
    machine held farm jobs.
  - A break in a line is a time the machine wasn't checking in.
  - Above each graph: its average use, its highest memory, and how long it held farm jobs.
  - Point at a graph (or focus it and use the arrow keys) for that time's numbers.
  - It reads again every minute while the tab is open.

### Usage

The dashboard's **Usage** tab gives the farm's jobs, GPU hours and failures over the last 7,
30 or 90 days, from the job metrics (decision 0050), so the numbers outlive the jobs.

- **Per day, per show, per definition or per machine,** for every show and definition, or one
  of each (the two lists). Clicking a show or a definition shows it per day.
- **For each:** jobs, done, failed (with their share), cancelled, GPU hours (with a bar),
  frames done, and the average wait to be given to a machine.
- **What counts:**
  - Jobs that finished in those days, today included. Days are the manager's local days.
  - A texture set counts each of its batches: each runs on its own.
  - GPU hours run from a job's start on the GPU until it finished, outputs collected, whatever
    its outcome: a failed job held the GPU too. The tooltip says how many went on jobs that
    failed or were cancelled.
  - A retried job counts its last attempt only: job metrics keep one row per job.
- **CSV** downloads every job of those days, one row each (`/api/v1/job-metrics`).
- **`GET /api/v1/usage?days=30&by=day`** gives the same numbers as JSON. `by` is `day`,
  `show`, `workflow` or `machine`; `show=` and `workflow=` narrow it to one (`show=` with
  nothing: jobs with no show).

### Alerts

The manager checks every minute for what needs a person (decision 0052). It is off until
switched on, in the manager's `config.yaml`:

```yaml
alerts:
  enabled: true
  machine_silent_minutes: 10   # 0 turns a rule off
  health_minutes: 10
  job_waiting_minutes: 60
  failures_in_a_row: 3
  trial_failed: true
  sweep_problems: true
  rollout_problems: true
  budgets: true
  bills: true
  google_chat: 'https://chat.googleapis.com/v1/spaces/.../messages?key=...&token=...'
```

- **The rules:**
  - **A machine silent:** it hasn't checked in for `machine_silent_minutes`. A drained machine
    is left out: drain a machine before working on it. A machine that hasn't checked in since
    the manager restarted is known from its GPU history (see *GPU history*).
  - **Health check failing:** a machine has failed its health check for `health_minutes`, so
    it has taken no new job since (see *Health checks*). It names what the check found. A
    drained machine is left out, and one that stopped checking in is the rule above's.
  - **Jobs waiting:** jobs queued for `job_waiting_minutes` without a machine. One alert for
    them all, naming the oldest and, when the farm knows, why it waits (no machine that can
    run it is taking jobs, or no valid policy).
  - **Failures in a row:** a machine's last `failures_in_a_row` jobs, done or failed, all
    failed. Cancelled jobs don't count. It names the latest and its error. Also a machine
    whose last that many failures in a row were its own doing, as its agent said (see *A
    failure that was the machine's*): those jobs may have run again elsewhere and be done.
  - **Trial failed:** a machine failed its trial, so it takes no jobs until someone tries
    again or lets it through (see *A machine's trial*). It names why it stood trial and what
    failed. A drained machine is left out.
  - **Sweep problems:** the retention sweeper's latest report lists problems.
  - **A rollout or sync stopped:** a rollout stopped at a machine, or a ComfyUI sync stopped at
    a machine it left drained. Each waits for a person: roll back or cancel, or look and
    resume.
  - **A budget:** a show has spent or holds its budget's `warn_at` share of its cap at
    outside providers, or all of it (policy.yaml's `budgets:`, see *Budgets*). It clears
    when the cap is raised.
  - **Bills:** a provider's bill the gateway couldn't read when last asked, and a provider
    account whose balance is below `ledger.balance_below` (see *The providers' bills*).
- **Raised once, cleared by itself.** An alert is raised when its condition starts and
  cleared when it ends: the machine checks in, the jobs leave the queue, a job on the
  machine finishes done, the rollout is rolled back. While it holds, its message follows
  what it is about (how many jobs wait).
- **Where they go:**
  - The manager's log: a warning when raised, a line when cleared.
  - The dashboard: a red chip in the header on every tab, and the *Alerts* tab with the rules,
    what holds (what is wrong and what to do) and the latest cleared.
  - With `google_chat`, one message to that Google Chat space for each check that raised or
    cleared any, with a link to the Alerts page.
- **Google Chat:**
  - In the space: *Apps & integrations* > *Webhooks* > *Add webhook*. Copy its address into
    `google_chat`.
  - The address lets anyone post to the space, so it stays in `config.yaml`. That file is
    never committed, and no endpoint gives the address.
  - `comfyfarm alerts test` on the manager's host posts a test message, to check the address,
    and that the host reaches `chat.googleapis.com` (`HTTPS_PROXY`, if the studio needs one):
    `env -u PYTHONPATH -u PYTHONHOME "$(cat run/python)" -m comfyfarm alerts test`.
  - A post that fails is logged and shown on the Alerts page. The alert still holds there.
- **`GET /api/v1/alerts`** gives the rules, what holds and the latest cleared, as JSON.
- **Cleared alerts are kept** `keep_days` (30) in the manager's database.

### Health checks

Each agent checks its own machine, and a machine that fails its check takes no new job until
a check passes (decision 0363). It is off until switched on, in the manager's `config.yaml`:

```yaml
health:
  enabled: true
  machines: []             # only these agents check, e.g. one machine first; empty = every machine
  seconds: 300             # a machine that passes checks again this often; 0 = not by the clock
  retry_seconds: 30        # the first wait of a machine that fails, doubled each time...
  retry_max_seconds: 600   # ...up to this
  timeout_seconds: 15      # a check with no answer by then has failed
  scratch_free_gb: 20
  storage: true
  gpu: true
```

- **The checks:**
  - **Scratch:** the agent's scratch folder (`convert.scratch_dir`) can be written to, and its
    disk has `scratch_free_gb` free. The gateway is asked for 5 GB at most: its scratch holds
    no plates. At 0 only writing is checked.
  - **Storage:** each storage root jobs arrive on (the manager's `paths.mappings`), seen
    through the machine's own mappings, is a folder there.
  - **GPU:** `nvidia-smi` reads at least one GPU. It is the agent's `gpu_probe.command`, used
    whether or not `gpu_probe` is on. The gateway has no GPU and is never asked.
  - A check that hasn't answered within `timeout_seconds` has failed: a mount that hangs
    fails the check, and is not asked again while it still hangs.
- **When a machine is checked:**
  - when its agent starts, before it is given its first job;
  - after each job of its that fails, before the manager hears of the failure;
  - every `seconds` while it passes;
  - when someone presses *Check now* under it on the Machines page.
- **A machine that fails:**
  - takes no new job. It finishes what it holds, as a drained machine does, and an eval
    pinned to it still runs there.
  - checks again after `retry_seconds`, then twice as long each time, up to
    `retry_max_seconds`. It takes jobs again by itself as soon as a check passes: nobody has
    to resume it.
  - Jobs that only it can run wait for it. They don't fail.
  - The job that failed just before says so after its own error: "(gpu1 then failed its
    health check: Storage /rdo/shows isn't reachable from this machine...)".
- **Where it shows:**
  - The Machines page: the machine's state reads *health check failed: no new jobs*, and a
    line under it says what is wrong, for how long, and when it checks again, with *Check
    now*. It isn't counted among the machines taking jobs.
  - The alert *Health check failing*, once it has failed for `alerts.health_minutes` (see
    *Alerts*).
  - `comfyfarm_machine_health_ok` in `/metrics`, and each machine's `health` in
    `GET /api/v1/workers`: `ok`, `problems`, when it was checked and why, how many checks in a
    row failed, and when the next is due.
  - The agent's log and the manager's, when a machine starts failing and when it passes again.
- **The settings are the manager's.** An agent is sent them when it checks in, and nothing
  goes into `agent.yaml`. Restart the manager after changing them; the agents follow by
  themselves. `machines` switches it on for one machine first. An agent whose code is older
  than this checks nothing and is never held.
- **What it doesn't check:** that the GPU computes (a driver that answers `nvidia-smi` and
  fails in CUDA), the machine's RAM, and the tools (oiiotool, ffmpeg). `comfyfarm agent
  --check` on the machine still checks the tools by hand. A job already prepared ahead on a
  machine when it starts failing still runs there. With `trial.enabled`, a machine whose
  check passes again runs its evals, `gpu_test`'s among them, before it takes artists' jobs
  (see *A machine's trial*).

### A run's limits in ComfyUI

A ComfyUI run can be given a time limit, and stopped when ComfyUI goes silent about it
(decision 0364). Both are off until set:

```yaml
limits: {max_minutes: 30}      # in a workflow's process.yaml: this workflow's time limit, on every machine
```

```yaml
comfyui_limits:                # in a machine's agent.yaml
  default_minutes: 0           # the time limit of a workflow that sets none; 0 = none
  stall_minutes: 0             # stop a run ComfyUI says nothing about for this long; 0 = never
  stop_seconds: 60             # how long ComfyUI gets to stop a run it was asked to
```

- **The time limit** is the workflow's own `limits.max_minutes` (a reviewed change, the same on
  every machine) or, for a workflow without one, the machine's `default_minutes`. It counts from
  the moment ComfyUI starts the run: converting the inputs and waiting in ComfyUI's queue are
  not in it.
- **A stall** is a run on the GPU that ComfyUI has sent no event about for `stall_minutes`: no
  node started, no step done, nothing written. A node that reports nothing while it works looks
  the same, so leave room for the slowest one (a big model loading from the bank, a long
  decode). It is not judged while the agent has lost ComfyUI's event connection.
- **A run over either** is interrupted, as a cancel interrupts it, and fails saying which:
  "ltx25_alpha_gen was stopped after 30 minutes in ComfyUI, its time limit (…). Give it less
  to do, or raise the limit in a reviewed change." or "… was stopped: ComfyUI on gpu1 said
  nothing about it for 10 minutes, at KSampler (…)". A run that finishes before the interrupt
  lands is done, and a cancel stays a cancel.
- **A ComfyUI that doesn't stop the run** within `stop_seconds` is stuck (a node that never
  yields, or a ComfyUI that hangs):
  - the job fails anyway, and its error says the machine takes no new jobs;
  - the machine shows *ComfyUI stuck on a run: restart it* on the Machines page and is given
    nothing new, because the run still holds the GPU;
  - the farm's other runs waiting in that ComfyUI's queue go back to the farm's queue, for
    another machine (as a run ComfyUI lost does, counted once); a job prepared ahead on the
    machine waits there;
  - *Restart ComfyUI* on the Machines page frees it, when the agent starts its ComfyUI
    (`comfyui_launch`); otherwise restart ComfyUI on the machine. It takes jobs again by itself
    once ComfyUI no longer has the run, also when the run stops after all.
- **With the next section's settings** a stuck ComfyUI is restarted by its agent
  (`comfyui_launch.restart_on_fault`), and a job stopped for a stall runs once more on another
  machine (`farm.retry_elsewhere`). A job over its time limit is not run again.
- **What it doesn't do:** it has no limit for a run still waiting in ComfyUI's queue. An agent
  restarted while its ComfyUI is stuck doesn't know of the stuck run any more: restart ComfyUI
  too.
- `limits.max_minutes` takes effect as soon as a workflow has it, with nothing to switch on:
  no workflow has one today. The machine's settings need the agent restarted.

### A failure that was the machine's

Some failures are the machine's doing and not the job's. The agent says so when it reports
one, and two settings act on it, both off until set (decision 0365):

```yaml
farm:
  retry_elsewhere: true        # the manager's config.yaml
```

```yaml
comfyui_launch:
  restart_on_fault: true       # a machine's agent.yaml, where the agent starts its ComfyUI
```

- **What counts as the machine's:**
  - its GPU ran out of memory (the job was placed there for its size);
  - a CUDA error (`CUDA error: …`, cuDNN, NVML, "GPU is lost");
  - ComfyUI went silent on the run (a stall, see *A run's limits in ComfyUI*);
  - the machine failed its health check right after the job failed (see *Health checks*).
  - Anything else is the job's own: a node's error, a missing input, a run over its time limit.
- **`farm.retry_elsewhere`:** such a job is queued once more instead of failing, and kept off
  the machine it failed on.
  - Only when another machine that takes jobs can run its workflow at that moment. Otherwise
    it fails as before.
  - Once a job. If it fails again it fails, whatever the reason.
  - Never an eval (it is about its machine) nor a job that costs money at an outside provider.
  - It waits for another machine while one can run it. If none is left (drained, offline), the
    first machine may take it after all.
  - The job keeps what happened: a warning ("Failed on gpu1: … That was the machine's doing
    (its GPU ran out of memory), so the job runs once more on another machine."), a *requeued*
    line on its timeline, and `info.retried` in the API.
  - A set's batch that a person retries with *Retry failed* starts afresh.
- **`comfyui_launch.restart_on_fault`:** after a CUDA error, or a run ComfyUI didn't stop, the
  agent restarts its ComfyUI without being asked.
  - It waits until the farm has no run in that ComfyUI, and takes no new job meanwhile. The
    Machines page shows *restarting ComfyUI when idle (after a fault)*.
  - It goes through the same door as *Restart ComfyUI*, so the same refusals hold (a prompt
    queued by hand, a sync). It is tried once; a restart that is refused says why under the
    machine and is left to a person.
  - Out of memory restarts nothing: ComfyUI unloads its models and carries on.
- **A machine's own failures are counted** as they are reported, `faults` in
  `GET /api/v1/workers`, and start again at 0 when it finishes a job. The *Failures in a row*
  alert reads the count too: a job that ran again elsewhere leaves no failed job to count.
- **What it doesn't do:** hold the machine. A machine that keeps failing for its own reasons
  keeps taking jobs until someone drains it, its health check fails or the alert is acted on.
  With `trial.enabled` it is put on trial instead, after `trial.after_faults` such failures in
  a row or a restart of its ComfyUI (see *A machine's trial*).
  Out of memory can also be the job asking for too much: it then fails on the second machine
  too, one run later.

### Evals

A definition's eval is its reference job: an input kept in its own folder, its params, and
checks on what it writes (decision 0053). `comfyfarm eval` runs it on the machines. With
`evals.gate` on, rollouts and ComfyUI syncs run the evals on each machine before they go on,
and a failed eval stops them there. With `trial.enabled`, a machine new to the farm or back
from a failure runs them before it takes artists' jobs (see *A machine's trial*).

```yaml
eval:                                   # in the definition's process.yaml
  inputs: {input: eval/input.png}       # each input: a file (or eval/plate.%04d.png 1-3) in its folder
  params: {operation: invert}           # its other params; the rest take their defaults
  checks:
    files: {png: 1, json: 1}            # how many files it writes, of each extension named
    size: [64, 48]                      # every image it writes
    like:                               # an output against a reference image in its folder
      - {output: '*.png', expected: eval/expected.png, max_error: 0.002}
```

- **`gpu_test` and `chord_pbr` have one.**
  - `gpu_test`'s inverts a 64 × 48 image and compares it with the exact inversion.
  - `chord_pbr`'s runs a brick texture through CHORD and checks its five maps are written. It
    has no `like` check yet: see the last point.
- **An eval is a farm job,** on the Queue tab as "eval on <machine>":
  - It is pinned to its machine, which takes it even while drained, before any artist's job.
  - Its outputs go into that machine's scratch folder, `evals/<definition>`, emptied before
    each eval of it, so the latest stays there to look at.
  - The farm plans it for no show, so the policy doesn't apply.
  - The machine's copy of each eval file must be the manager's (their SHA-256 come with the
    job), or it doesn't run: update its checkout. Line endings don't count: git on Windows
    checks a text file (an OBJ, a JSON) out with CRLF, and it is the same file.
- **The checks run on the machine,** once the farm has collected the outputs.
  - One that doesn't pass fails the job, and its error says which and by how much.
  - `like` measures the mean difference per channel: 0 to 1 for 8- and 16-bit images, EXRs in
    their own values. It uses OpenImageIO, or the standard library for PNGs.
- **`comfyfarm eval`,** on the manager's host:

  ```bash
  python -m comfyfarm eval gpu_test                                  # every machine that may run it
  python -m comfyfarm eval chord_pbr --machine tor-flame02-a6000     # this one (again for more)
  ```

  It prints each machine's checks and what they measured. It exits 1 if any didn't pass.
- **The gate** (`evals.gate: true` in the manager's `config.yaml`, off by default):
  - **A rollout** runs the evals of the definitions run in its environment
    (`runner.environment`). Each machine is drained when its turn starts, installs the
    release, runs its evals, then takes jobs again.
  - **A ComfyUI sync** runs the evals of the ComfyUI definitions each machine could run
    before. It runs them once that machine's ComfyUI is back and checked, while it is still
    drained.
  - **What stops them:** a failed eval, or evals not over within `evals.minutes` (30). The
    rollout or sync stops at that machine, which stays drained. Rolling a rollout back gives
    it its jobs again, with what it had.
- **Adding `like` to an eval:**
  1. Run the eval on a machine you trust.
  2. Take the outputs from its scratch folder (`evals/<definition>`).
  3. Put the ones to compare against in the definition's `eval/` folder, and add a `like`
     check for each, by pull request.
  4. Run `comfyfarm eval` on every machine. Each prints the mean error it measured: set
     `max_error` a little above the largest, since GPUs of different types differ slightly.

### A machine's trial

A machine proves itself with its evals before it takes artists' jobs (decision 0367). It is
off until switched on, in the manager's `config.yaml`:

```yaml
trial:
  enabled: true
  machines: []             # only these machines stand trial, e.g. one first; empty = every machine
  definitions: []          # the evals of a trial, e.g. [gpu_test]; empty = every definition with an eval
  after_faults: 2          # this many machine-caused failures in a row put a machine on trial; 0 = never
```

- **A machine goes on trial when:**
  - it is new: it checks in, no job ever finished on it and it never stood trial;
  - its health check failed and a check passes again (see *Health checks*);
  - its agent restarted ComfyUI after a fault (`comfyui_launch.restart_on_fault`, see *A
    failure that was the machine's*);
  - `after_faults` of its jobs in a row failed for reasons that were the machine's;
  - someone presses *Try again* under it on the Machines page.
- **On trial it takes no new job but its evals.** It finishes what it holds, as a drained
  machine does.
  1. It waits until its runner is up, its definitions are checked and its health check passes.
  2. The manager queues its evals: `definitions`, or every definition with an eval, and of
     those the ones the machine can run. They are on the Queue tab as "eval on <machine>".
  3. When they have all passed it takes jobs, and its count of faults starts again at 0.
- **A machine with no eval it can run passes** as soon as it is ready. The trial proves what
  the evals check: `gpu_test`'s that the GPU computes an exact result, `chord_pbr`'s that
  CHORD loads and writes its maps.
- **A trial fails** when an eval fails or can't start, or they aren't all over within
  `evals.minutes` (30). The machine then stays out until a person acts, under it on the
  Machines page:
  - *Try again* runs its evals anew, once what failed is fixed.
  - *Take jobs anyway* ends the trial by hand. The trial keeps who did.
- **Meanwhile:**
  - Its health check failing during its evals cancels them; the trial waits for a check that
    passes and starts over.
  - While the machine is offline its evals' minutes don't run.
  - A second reason during a trial starts no second trial. After a failed trial it starts a
    new one: a machine whose health check failed and passes again runs its evals anew.
  - Jobs only it can run wait, and say so: "The machines that can run it (…) are on trial".
- **Where it shows:**
  - The Machines page: the machine's state reads *on trial: waiting to start*, *on trial: its
    evals run* or *failed its trial: no jobs*, and a line under it says why it stands trial and
    how it goes. It isn't counted among the machines taking jobs.
  - The alert *Trial failed* (see *Alerts*).
  - `comfyfarm_machine_on_trial` in `/metrics`, and each machine's `trial` in
    `GET /api/v1/workers`: `state`, `why`, `since`, `ended_at`, `error`, `definitions`, `by`.
  - The manager's log, when a trial starts and how it ends.
- **`POST /api/v1/workers/{name}/trial`** is the two buttons: `?action=start` (the default)
  and `?action=pass`. Admins only once API keys exist.
- **Switching it on:** the machines that have finished a job on the farm are taken as known,
  so none of them stops. `machines: [one]` tries it on one machine first. A machine that
  takes jobs has no button, so ask for that one's trial by hand, and watch its row:
  `curl -X POST http://<manager>:9090/api/v1/workers/<machine>/trial`.
- **Switching it off** gives every machine on trial its jobs back. Each machine's latest trial
  stays in the manager's database and holds again if it is switched back on.
- **What it doesn't do:** try a failed trial again by the clock; put a machine on trial that
  was only offline; keep past trials (the latest is kept); survive the manager's restart with
  its count of faults (the trials themselves do).

### A machine's last 30 days

The Machines page has two columns about how a machine has done, not what it does now
(decision 0370). They are shown, and nothing acts on them: no alert, no placement. There is
no setting.

- **Uptime:** of the time the manager watched the machine in the last 30 days, the share its
  agent was checking in, and under it the time it was not ("2.9 h down", "never down").
  - Left out: the time the machine was drained, by a person, a rollout or a sync, and any time
    the manager itself was stopped.
  - A machine that was up in the last 30 days goes on counting as down while it is away, also
    across a restart of the manager. After 30 days away it is no longer waited for.
  - It is the agent's uptime: a machine whose ComfyUI is down while its agent checks in
    counts as up.
- **Job success:** of the jobs that ended done or failed on the machine in those 30 days, the
  share it did not fail itself, and under it how many jobs that is ("of 407 jobs").
  - A failure is the machine's own when its agent says so: its GPU out of memory, a CUDA
    error, a stalled run, a failed health check (see *A failure that was the machine's*). It
    counts against the machine whether or not the job then ran elsewhere.
  - A job's own error doesn't count against the machine. A job that was cancelled, stopped
    for another or lost with its machine isn't counted at all.
- **Under 98%** a figure is drawn in the warning colour. Pointing at a figure says how long
  the machine was watched, or how many of its jobs it failed itself.
- **"—"** while nothing is recorded: the record starts the day the manager is updated, so a
  machine's first month covers less than 30 days.
- **In the API:** each machine's `reliability` in `GET /api/v1/workers`: `days` (30),
  `watched` and `down` (seconds), `uptime` (a share, or null), `jobs`, `own`, `success`.
- **Kept** in the manager's database, a row per machine and day, for a year.

### A drain for a time

With `planned_drain.enabled`, *Drain* on the Machines page opens a form instead of draining
at once (decision 0370):

```yaml
planned_drain:
  enabled: true
  unknown_minutes: 120      # a job with no run times yet is taken to need this long
```

- **The form** asks three things:
  - **Now**, or **From** a date and time. It opens on Now, which is what Drain always did.
  - **Take jobs again at** a date and time, ticked or not. Unticked, the machine stays
    drained until someone presses *Resume*.
  - **Why, for the others** who look at the machine meanwhile.
- **Until a planned drain starts,** its machine takes only jobs the farm expects to be done by
  then, so nothing is cut short:
  - A job's time is what its workflow took on that GPU type for its size (Admin › Run times),
    else on the other GPU types, else `unknown_minutes`.
  - The jobs the machine holds already come first.
  - A job that runs over is not stopped: the drain starts, and the machine finishes what it
    holds, as with any drain.
  - A batch job that stops for a drained machine (`batch.preempt`) is placed as always, and
    an eval goes to its machine whatever the time.
  - A job that only this machine can run, and that doesn't fit, waits and says so: "… drains
    from Sat 2 Jan 08:00 and until then takes only jobs the farm expects to be done by then".
- **On the Machines page:** under the machine's state, *drains 08:00 to 12:00 tomorrow*;
  pointing at it says who planned it and why. Its button reads *Cancel drain*. Once it has
  started the state reads *drained until 12:00: no new jobs*, and the button *Resume*.
- **At the end** the machine takes jobs again by itself. The manager looks every 5 seconds,
  so a drain starts and ends up to 5 seconds late.
- **One plan per machine.** A new plan, a drain now or a resume takes the place of the one it
  had.
- **With rollouts and syncs,** which drain machines too:
  - A plan whose time comes while a rollout or a sync has the machine drained waits, and
    starts the moment that one resumes it. If its whole time passes meanwhile it is dropped.
  - A rollout or a sync that reaches a machine drained until a time takes the end off: the
    machine then stays drained until someone resumes it. The manager's log says so.
- **It lasts across manager restarts,** the plan and the end both.
- **In the API:** `POST /api/v1/workers/{name}/drain` with `{"drain": true, "start": …,
  "until": …, "why": "…"}`, the times in seconds since 1970; each of the three is optional.
  `{"drain": false}` resumes the machine and forgets its plan. Each machine of
  `GET /api/v1/workers` has `drain_planned` (`by`, `start`, `until`, `why`) and, once
  drained, `drained` with its `until` and `why`.
- **Switched off** (the default) the endpoint refuses `start`, `until` and `why`, and Drain
  works as before. A plan made while it was on still starts and ends.
- **What it doesn't do:** repeat; open and close a machine on a schedule (decision 0009's
  windows); change the ETAs on the Queue tab, which don't know of a planned drain.

### Retention

The sweeper is how the farm's outputs will stop filling show storage (decisions 0006, 0041).
For now it is a **dry run**: it writes what it would delete, and deletes nothing. Deleting
comes after a week of dry runs that list only files the farm wrote.

```yaml
retention:
  enabled: true            # in the manager's config.yaml; off by default
  keep_days: 3
  at: "03:00"
```

- **When a job expires:** `keep_days` after it finished, or after it was last sent to Tractor
  to be published. A job with a publish on its way (queued, or asked for at submit and not
  made yet) is kept.
- **What it would delete:** only the files the job's own provenance file lists (README,
  Provenance), in the job's own output folder, and the provenance file itself. And only in
  the farm's own renders folders (`paths.output_root` for the job's show): a job whose
  artist picked its output folder keeps all its files, since a comp may read them
  (decision 0042).
  - A provenance file that belongs to another job, isn't the farm's, can't be read or sits
    in another folder means nothing of that job is deleted.
  - A listed name that leads out of the folder, or isn't a plain file, is left alone.
  - Files nobody listed stay. A job without a provenance file (provenance was off when it
    was submitted, or it didn't finish) keeps all its files; only its record would go.
  - A texture set goes as a whole, with every batch's files.
- **When it runs:** once a day at `at` (the manager's local time). If the manager was down at
  that time, it runs when the manager starts.
- **The reports** are kept in `data/sweeps/<date>.json`, the last `reports` (60) of them:
  - each expired job, its folder, the files it would delete and their size;
  - files already gone, and whether the folder would then be empty;
  - why a job's files all stay, when that is the rule (no provenance file, or a folder
    the farm didn't make);
  - every problem (anything else: those are what to look at), and the totals.

  To read them:
  - `GET /api/v1/sweeps` lists them;
  - `GET /api/v1/sweeps/latest?format=text` is the latest one to read, for example
    `http://wrk1125l.rodeofx.com:9090/api/v1/sweeps/latest?format=text`.

  To run one now, on the manager's machine:
  `curl -X POST http://localhost:9090/api/v1/sweeps`.

### REST API

| Method | Path | |
|---|---|---|
| GET | `/api/v1/health` | Liveness, auth on/off, queue size |
| GET | `/api/v1/workflows` | Workflows and parameter schemas, plus any preflight problems |
| GET | `/api/v1/catalog?show=&hidden=` | The menus, Provider > Task > Workflow, for a show: each workflow with its family's siblings, and `allowed: false` with the policy's `reason` when the show may not use it, and `production` (decision 0267); `hidden=true` adds the farm's hidden ones (see *Menus: providers and tasks*) |
| POST | `/api/v1/jobs` | Submit `{workflow, params, name?, priority?, show?, shot?, publish?, published_inputs?, outputs_at?}` → job (`publish`: publish it when done, the fields below; `published_inputs`: the published files the client read the inputs from, `{input: {type, name, version, status?, where?, how?, reference?}}`, kept in the job's `info` as told, decision 0235; `outputs_at`: `{show, sequence?, shot?}`, where the outputs go whatever the inputs are, the trigger graph's for the Version that fired, decision 0300) |
| POST | `/api/v1/placeholders/lookup` | `{workflow, param, reference, refresh?}`: a placeholder on that input looked up as a submit would (decision 0295) → `{ok, source: {frames, type, name, version, status, where} | why, seconds, cached}`; the form's Reads line |
| POST | `/api/v1/plan` | Same body as submit; returns the destination folder and first/last file names without queuing, and `eta` (`run`: its seconds, `done_in`: behind the queue, `workers`); with `publish`, also whether publishing it when done would be accepted (`publish`: `{request}` or `{why}`) |
| GET | `/api/v1/jobs?user=&status=&active=true&limit=` | List jobs and texture sets, with `provider` (`{name, label}` of the definition's, or null), `queue_position`, `eta_seconds` (until done) and, while queued, `next_worker` |
| GET | `/api/v1/jobs?parent={set id}` | A texture set's batches, in order |
| GET | `/api/v1/jobs/{id}` | One job (full id or 8-char prefix) |
| DELETE | `/api/v1/jobs/{id}` | Cancel (queued, waiting in ComfyUI, or running) |
| POST | `/api/v1/jobs/{id}/retry` | Same params, new version |
| POST | `/api/v1/jobs/{id}/retry-failed` | A texture set: run its failed and cancelled batches again, same folder |
| GET | `/api/v1/jobs/{id}/prompt` | The exact API JSON sent to ComfyUI, as the machine that ran the job reported it (there once the job has started) |
| GET | `/api/v1/jobs/{id}/events` | Its timeline, oldest first: `{at, event, status, worker, attempt, detail, seconds}` per line. `event` is `submitted`, a status, `requeued`, `retried`, `cancel_requested`, `stage` (a new step while preparing or collecting outputs) or `prep` (the prep graph racing a queued job, decision 0306); `seconds` is how long it lasted. The dashboard's *Timeline* button shows it |
| GET | `/api/v1/jobs/{id}/preview` | The job's preview movie (MP4); `?key=` instead of the header, for players |
| GET | `/api/v1/workers` | Online state, GPU, free VRAM, slots, preflight problems |
| GET | `/api/v1/workers/{name}/gpu-history?hours=` | A machine's GPU use and memory over the last hours (GPU history) |
| POST | `/api/v1/workers/{name}/check-health` | Ask a machine's agent to run its health check now (Health checks); admins only once API keys exist |
| POST | `/api/v1/workers/{name}/trial?action=` | `start`: put a machine on trial, its evals run before it takes artists' jobs again; `pass`: end its trial by hand (A machine's trial); admins only once API keys exist |
| GET | `/api/v1/workflows/{name}/publish` | What it can be published with: `templates` (and `unusable` ones, with why), `steps`, the default `step` and `description`; `why` when it can't be; `graph` where the farm's own publish graph publishes it (`shows`, `flow`, the name's `tokens`, `dry_run`), and then no template is needed there |
| POST | `/api/v1/jobs/{id}/publish` | Publish a finished job `{step?, show?, shot?, template?, description?, tokens?, dry_run?, wait?}` → the publish (`state`: `queued`, `dispatching`, `dispatched` with `tractor_id`, `dry_run`, `failed` with `error`; by the farm's publish graph, `road` `graph`, also `publishing` and `published`, with `published` `[{output, type, name, version, path, files}]`). `tokens`: parts of the name of a publish by the graph, `{variant, name}`; `daily: true`: a raw daily of the published frames (decision 0314), the publish's `daily` then `{state, tractor_id, error}`; `dispatch_template: {graph, step, variant?, options?, frame_range?, ...}`: a published template dispatched after it (decision 0317), the publish's `dispatch_template` then `{state, asked, tractor_id, error}` |
| GET | `/api/v1/jobs/{id}/publishes` | Its publishes, the latest first, with the command run and dispatchGraph's output |
| GET | `/api/v1/publishes/{id}/work` | What the farm's publish graph publishes for a publish (decision 0311): `{ok, state, open, work}`, `work` the context, the description, each output's flow, name tokens and frames, the metadata, the inputs' publishes to link (`dependencies`) and the workfile's text; `open`: the publish still waits for the graph |
| POST | `/api/v1/publishes/{id}/daily` | A raw daily of a publish by the farm's graph that is published (decision 0314): `{user?}` → the publish, its `daily` `queued`. One a publish; refused, with why, until `publish.graph.daily.enabled`, for a publish with no pictures, and when a published frame is missing |
| POST | `/api/v1/publishes/{id}/dispatch-template` | Dispatch template for a publish by the farm's graph that is published (decision 0317): `{graph, step, variant?, options?, frame_range?, description?, latest_workfile?, disable_daily?, chunk_size?, render_node?, user?}` → the publish, its `dispatch_template` `queued`, then `dispatched` with `tractor_id`, `dry_run`, or `failed` with `error`. `graph`: `nuke` or `houdini`; `step` and `variant`: the published template's. May be asked again; refused, with why, until `publish.graph.dispatch_template.enabled`, for a value that isn't a name, a number or a line of text the options' list can carry, and for a range of `job` when the job wrote no frames |
| GET | `/api/v1/publish/dispatch-templates?show=&shot=&kind=&graph=&step=&variant=&of_step=&refresh=` | What Dispatch template can offer for a shot, an asset or a sequence (decision 0318), asked of the pipeline: `{ok, templates: [{graph, step, variant, level, name}], range: {start, end}, graphs, entity, notes}`, `level` where each template is published (`shot`, `sequence`, `asset`, `project`, `facility`); with `graph` and `step` (and `variant`, else `main`) also that template's `options` `[{name, value, type, menu_items, hidden}]`. With `of_step=true` (decision 0333), what a form asks: only the templates of that `graph` and `step`, a smaller question to the pipeline, with `narrow` (`narrow`; `checked` or `missed` when that found none and every template was read; `refused: …`), `steps` (the graph's steps that have a template, when every template was read), `options_of` (the template the `options` are of: `variant` when it is published, else `main`, else the first) and `timings` (seconds: `load`, `templates`, `range`, `options`). `{ok: false, why}` while `publish.graph.dispatch_template` or its `find` is off, or when the lookup breaks |
| POST | `/api/v1/publishes/{id}/work` | The publish graph's word: `{stage: "publishing"}` before it registers anything (`ok` once, then refused), or `{ok, published?, why?, notes?}`. The farm records it and runs nothing |
| GET | `/api/v1/publish/templates` | Every scope's templates (`_global`, then each published workflow): usable or `why`, `saved_by`, `saved_at`, `versions` |
| GET | `/api/v1/publish/templates/{scope}/{name}/history` | Every version kept: `version`, `time`, `user`, `action` (save, restore, found), `current` |
| GET | `/api/v1/publish/templates/{scope}/{name}/file?version=` | The `.nk` (the one in place, or a version) |
| POST | `/api/v1/publish/templates/{scope}/{name}` | Publish a template `{text}` (the whole script), checked like publishing checks it |
| POST | `/api/v1/publish/templates/{scope}/{name}/restore` | Put `{version}` back (as the newest version) |
| GET | `/api/v1/shotgrid` | Whether the ShotGrid lookups work (`enabled`, `set_up`), or `why` not |
| GET | `/api/v1/shotgrid/projects?refresh=` | The active shows `[{code, name}]`; `refresh=true` reloads them from ShotGrid |
| GET | `/api/v1/shotgrid/projects/{show}/shots?refresh=` | A show's `shots` `[{code, sequence, status}]` and `sequences` |
| GET | `/api/v1/shotgrid/projects/{show}/entities?refresh=` | What a publish can go to: the shots, `sequences` (ShotGrid's and the shots') and `assets` `[{code, type, status}]` |
| GET | `/api/v1/shotgrid/published?show=&kind=&entity=&type=&tokens=&name=&refresh=` | A placeholder's menus: the entity's publish `types`, and `flows`, every type the pipeline has a flow for (decision 0332); for a `type`, one menu per name token, the `name` and what Latest and Latest approved take (decision 0293) |
| GET | `/api/v1/automates/options?show=&refresh=` | What the Automate tab offers for a show: its statuses, steps, sequences (`[{code, shots, names}]`), publish types, and the workflows a flip can run (then the others, with `why`); `{enabled: false, why}` while Automates are off |
| POST | `/api/v1/automates/dispatch` | Houdini's AI Farm node: the graph's options for a workflow, as `options` and Graph Options rows (`pairs`), with `problems` and `ok`, and `input_param`, the param the node's Input feeds (null: none, decision 0277). `publish_params` may hold `outputs` and `dispatch_template` where the farm's own graph publishes the node's destination; the answer says which road that is (`publish_road`) and what the graph offers for the workflow (`publish_options`, decision 0328). Writes nothing |
| POST | `/api/v1/automates/build` | The Automate the form describes: its ShotGrid `fields`, `options`, `command`, `problems` (each with its `field`), `warnings`, `ok`, and `publish_road` (`graph` where the farm's own publish graph publishes to its show, then the form's `outputs` and `dispatch_template` are checked and written, decision 0323; `template`; null when nothing is published). Writes nothing |
| POST | `/api/v1/automates/try` | The same, with `version` (a link or an id): `checks` (`ok` true, false, or null when the farm can't tell), `fires`, and the dry run's `plan`. Queues nothing |
| GET | `/api/v1/automates?show=` | Every Daiquiri Automate running the farm's graph (or one show's): `automates` `[{id, url, show, name, status, on, held, workflow, owner, mine, spec…}]` (`spec`: the form that wrote it), `can_publish`, `why` |
| POST | `/api/v1/automates/publish` | The form's Automate written to ShotGrid as Approved, or with `id` that farm Automate changed (its owner or an admin): `{id, url, name, show, action, output}`. 403 while `shotgrid.automate.publish` is off |
| POST | `/api/v1/automates/{id}/hold`, `/approve` | Hold it (Daiquiri skips it) or approve it again (its owner or an admin) |
| DELETE | `/api/v1/automates/{id}` | Delete it (its owner or an admin; ShotGrid keeps it in its trash) |
| GET | `/api/v1/shotgrid/playlist?link=` | Batch Submit's rows from a Playlist (link or id): `playlist` and `rows` `[{version, input}]`, in its order |
| GET | `/api/v1/shotgrid/versions?ids=` | Batch Submit's rows from Versions (ids, comma-separated), in that order: `source` (`code`, `show`, `ids`, `missing`) and `rows` |
| GET | `/api/v1/shotgrid/query/options?show=&refresh=` | What Batch Submit's ShotGrid query offers for a show: `sequences` `[{code, shots}]`, `shots`, `filters` `[{key, field, label, kind (choice, text), values [{value, label, count}], note}]`, `left_out` `[{key, label, why}]`, or `why` not |
| POST | `/api/v1/shotgrid/query` | Batch Submit's rows from a query `{show, sequences, shots, name, filters {key: [values] or "text"}, since_days, latest}`: `source` (`code`, `show`, `query`, `matched`, `latest`, `more`, `notes`) and `rows` |
| GET | `/api/v1/shotgrid/menu` | ShotGrid's right-click menu as the farm makes it: `items` (folder, title, entity type, url, shows), `workflows` (where each goes, and why), `problems`, `sync` (the manager's own syncing of it) |
| POST | `/api/v1/shotgrid/menu/sync` | Make ShotGrid's menu match now (`shotgrid.menu_sync` on; with API keys, admins) |
| POST | `/api/v1/shotgrid/ami?action=&workflow=` | ShotGrid's right-click posts here: a redirect to the dashboard's deep link (Open); with the Submit folders on, Submit (+ Publish) on one Version submits it and redirects to the job (see *ShotGrid right-click*) |
| GET | `/api/v1/run-times` | How long each workflow takes per GPU type: runs, usual size and time, overhead, seconds per frame |
| GET | `/api/v1/policy` | The farm's policy: the file, the rules in force, what's wrong with the file if anything, what is queued against each quota, and each definition's models (Policy) |
| GET | `/api/v1/sweeps` | The retention sweeper's reports, newest first, with their totals (Retention) |
| GET | `/api/v1/sweeps/{name}?format=` | One report (`latest`, or its name such as `2026-11-23`): each expired job and the files it would delete; `format=text` to read it |
| POST | `/api/v1/sweeps` | A sweep now, as the daily one (a dry run). From the manager's host only |
| GET | `/metrics` | The farm's numbers in Prometheus' text format (Prometheus metrics) |
| GET | `/api/v1/job-metrics?since=&until=&format=&limit=` | One row per finished job, kept after it (Job metrics): `since` and `until` when it finished (a date, a date and time, or seconds since 1970); `format=csv` for a spreadsheet |
| GET | `/api/v1/usage?days=&by=&show=&workflow=` | Jobs, GPU hours and failures over the last days, per day, show, workflow or machine (Usage) |
| GET | `/api/v1/alerts` | The alert rules, the alerts that hold, the latest cleared, and whether Google Chat is set (Alerts) |
| POST | `/api/v1/evals` | `{definition, machines}`: a definition's eval on each machine, pinned to it, from the manager's host only (Evals) |
| GET | `/api/v1/evals?jobs=` | How those evals went: each one's state and what each check measured (Evals) |
| WS | `/api/v1/events` | Live job and worker updates (snapshot first) |

Interactive docs are at `/docs`. Identify yourself with an `X-User` header, or `X-API-Key`
when `auth.api_keys` is set in `config.yaml`.

Jobs in lists carry `publish`: their latest publish (or null), and `info.publish_request` when
one was asked for at submit.

Job statuses: `preparing` (EXR/movie inputs being converted) → `queued` → `dispatched`
(waiting in ComfyUI) → `running` → `postprocessing` (renaming frames, making the preview
movie, writing texture maps as EXR) → `done`, or `failed` / `cancelled`.

A job's `kind` is `job`, or for a large texture `set` (what was submitted; its status,
progress and outputs come from its batches) and `batch` (one run of a set, with
`parent_id` = the set). Lists show jobs and sets; a set's batches come with `?parent=`.

A finished texture job's `outputs.maps` has one entry per channel: its `pattern` (a
`%04d` over the UDIMs, or the file itself for one tile), `pattern_posix`, `first`/`last`
and `files`. `outputs.frame_pattern` is the base colour's.

## Publishing (Tractor, through Daiquiri)

A finished job of any video or image workflow (`ltx25_alpha_gen`, `ltx25_layout_render`,
`wan22_i2i`; not texture workflows such as CHORD, which go through the texture publisher)
can be published through the pipeline: the manager copies a Nuke
template with the job's frames in it to a staging folder and dispatches Daiquiri's
`update_and_render_nuke` on it. That renders the template's WriteNukleus nodes on Tractor and
makes a daily for each in Artist Review.

Two ways to ask for it:

- **Publish when done**, at submit (the dashboard's form, the Nuke panel; client
  `submit(..., publish={})`, CLI `submit … --publish`). It's checked with the job: a step, template or shot that won't work
  refuses the submit. It runs once the job is done, and again for *Run again*.
- **Publish…** on a finished job, in its details (Nuke panel: right-click it; client `publish(job_id, …)`, CLI
  `publish <job id> [step=…] [shot=…] [kind=…] [show=…] [template=…] [description=…] [--dry-run]`).

| Field | |
|---|---|
| Show, Publish to | Filled in from the input path until you type in them, and again when a new input path names another show, shot or asset (in Nuke, the session's `RDO_CURRENT_*` when the path names none); empty: the ones the input path names. *Publish to* is an asset, a sequence or a shot of the show (decision 0242): its filter buttons choose what its list holds, and the kind of the one picked goes with the publish (`kind`). A shot or an asset is Daiquiri's `--entities` (an asset with `--batch-assets`, 0241); a sequence gets one Version linked to it (`publish.sequence_flag`). Only shows with a folder on disk (`publish.show_folder`, `/rdo/shows/<show>`) are published to |
| Step | One of the studio's steps (`publish.steps`, `ai` among them); the default is the manifest's `publish.step`, else `publish.default_step` (`ai`) |
| Nuke template | The workflow's own templates, then the global ones, each named where it comes from (`LTX 2.5 alpha generation / default`, `global / default`); it starts on the workflow's `default`, else its first, else the global `default`. **↻** reloads the list after a template is published |
| Description | Default `Auto Publish`; ` (AI Farm <job>, <user>)` is added to it |
| Dry run | dispatchGraph `--dry-run`: Daiquiri reads the command and sends nothing to Tractor. A dry run that passed does not say the shot was found: a name dispatchGraph does not find passes it too (decision 0240) |

The frame range is the job's (`--frameRange 1001-1084`). The job's details show its latest
publish: *sent to Tractor* with the Tractor job id and title, *dry run passed*, or *failed* with
dispatchGraph's last line. *Publish log* has every publish of the job with the command run and
dispatchGraph's output. The Queue marks published jobs with **pub**.

A publish is *sent to Tractor* only when dispatchGraph's output names the Tractor job it made.
dispatchGraph ends without an error when it finds nothing to dispatch for (a name it does not
find among the show's shots, an asset among them): such a publish is *failed*, and says that
nothing was sent (decision 0240).

**A publish to an asset** (decision 0241). dispatchGraph processes assets only when it is told to,
with `--batch-assets`. The farm asks ShotGrid whether the publish's name is a shot or an asset of
the show when it dispatches, and for an asset adds `publish.asset_flag` (`--batch-assets`) to the
command; the publish's notes and its command in the Publish log say so. When ShotGrid can't be
asked, the name goes as a shot: an asset then sends nothing, and the failed publish says to publish
it again. `asset_flag: ""` never adds it and never asks.

**Publish to: a shot, an asset or a sequence** (decision 0242). The forms say which the name is
(`kind`: `shot`, `asset` or `sequence`); then ShotGrid is not asked at dispatch, and the check at
submit looks for that kind alone. A client that sends no kind is asked about as above. A sequence
gets one Version, linked to the Sequence in ShotGrid, not one per shot: `--entities` in the command
is replaced by `publish.sequence_flag` (for example `--sequences`). It is empty by default, and a
sequence is refused with why until it is set; it has not been seen working on Rodeo's network yet.

### The farm's own publish graph

Decisions 0310 to 0330. Off until `publish.graph.enabled`, and then only for the shows and workflows it names:
there a publish is not a Nuke template's precomp. The job's frames are published as they are, PNG or EXR, as a
pipeline publish of their own registered in ShotGrid, by the farm's graph `graphs/comfyfarm_publish` on Tractor.
Everywhere else a publish goes through its Nuke template as above. These are steps of the plan's B4: an image or a
sequence, geometry, each publish linked to the publishes the job was made from, the raw daily, and Dispatch
template, a template the pipeline has published dispatched after the publish as Batchquiri does. The dashboard's
Submit form, its Queue and Batch Submit offer all of it (*In the dashboard* below), and so do the panel in Nuke and
Houdini (*In the panel*) and the AI Farm node in Nuke (*AI Farm node* above). The Automate tab and Houdini's node
(*The AI Farm dispatch node* above) offer all of it but the raw daily.

- **What is published.** One publish of type `render` (`publish.graph.flow`, decision 0319) named
  `{step}.{variant}.{name}.{part}`: the publish's step, `publish.graph.variant` (`main`), the workflow's tag
  (`publish.graph.name`, `{tag}`) and `publish.graph.part` (`main`), for example `ai.main.alpha.main`. Its files
  follow the flow's filename template, `ai.main.alpha.main.v3.1001.png`. A request may give `tokens` (`{"variant":
  "alt", "name": "hero"}`) over the defaults; the forms show them under each output, each typed or picked. It is the type a Nuke placeholder
  loads (type `render`, step `ai`), which is how a template dispatched after the publish finds it. The pipeline's
  own flow for AI output, `render.ai` (`{step}.{variant}.{name}`, flow configs 11.8.0), can be set instead; no
  template loader lists it yet, and a show on flow configs 11.7.0 refuses it.
- **Its workfile.** A small Nuke script the manager writes as text: a Read for each picture the job read, a Read of
  the result, and one node, `AIFarm_job_<id>`, that carries the job's record (the workflow, every parameter, each
  input, the provenance file). It is published as a `workfile` (`{step}.nuke.{name}`) and linked to the frames, so
  ShotGrid's *Work File* names it. A `render` publish needs its workfile: if it can't be published, the publish
  fails, and `publish.graph.workfile: false` is refused for pictures. (`render.ai` needs none: there the frames
  are published without it and the publish says so, and `workfile: false` publishes none.) Opened in a Nuke
  that has the farm's client, it gets the job's AI Farm node again (decision 0316, *From a published job* under
  the Nuke node above).
- **Geometry** (decision 0312). Each USD file a job's definition names under `writes.geometry` is a publish of its
  own, of the type its role names: a mesh `geometry.usd`, a cache `deformedGeometry.usd`, a point cloud
  `particles.usd`, a camera `camera.usd`. Its name is `{step}.{instanceName}.{part}.{variant}.{lod}` (a camera's
  has no lod): the publish's step, then `publish.graph.geometry`'s, the workflow's tag, the output's name,
  `defVariant` and `hi`, so NeDO's cache is `ai.nedo.cloth.defVariant.hi`. It has no workfile. An output that is not
  one USD file (a PLY cloud, an OBJ, one file a frame) is not published, and the publish says which and why. A
  workflow whose output is geometry says `publish: {template: false}`: no Nuke template publishes it, so it is
  published only where the graph is on, and the forms offer its publishing only there.
- **What a request may ask of each output**: `outputs: {"cloud": false, "mesh": {"tokens": {"lod": "lo"}}}`
  leaves one out and names another; `tokens` beside it go to every output whose name has them. The dashboard's
  outputs table asks it; from the other forms every publishable output is published under the default names.
- **What it was made from** (decision 0313). Every publish depends on each input of the job that is itself a
  publish, under the key `input_<the input's name>`, so ShotGrid lists them among its upstream files: an input given
  as a placeholder, by the type, name and version the job read; one typed as a path inside `.published`, when the
  pipeline says which publish holds it (the Alembic, when the farm made a USD of it for the job). The graph looks
  them up on the blade. One it can't find is a note on the publish, which is made without that link, and what was
  found is said too: *Dependencies, the publishes the job was made from: garment (...hi_v3)*. An input typed
  anywhere else is no publish. `publish.graph.link_inputs: false` links none.
- **The record goes with the publish** as its metadata (`user/aiFarm`): the job, the workflow, the parameters and
  the inputs' publishes. Past 16,000 characters the parameters are left to the provenance file it names.
- **A raw daily** (decision 0314), only when asked for and only once `publish.graph.daily.enabled`: the pipeline's
  `create_daily` on the published frames, as they are, with the publish's description and no Version type. A
  request says `daily: true`, which is what the forms' **Raw daily** tick sends (decision 0330): under the
  outputs, shown only while the switch is on and the publish has frames, off until an artist ticks it, and greyed
  while the frames are left out. The graph tells the farm where the published frames
  are, and the manager then dispatches `create_daily` (`publish.graph.daily.command`). The publish shows *raw daily
  sent to Tractor* with its Tractor job, or *no raw daily* with why, and stays *published* either way. There is
  none for geometry (it has no picture), in a dry run, or when a published frame is missing or empty:
  `create_daily` would fill the hole with a link inside the published folder. It is dispatched only for frames
  under `publish.graph.daily.published_root` (`/rdo/shows/{show}/.published`). A publish made without one can get
  it afterwards, once: `POST /api/v1/publishes/{id}/daily`.
- **Dispatch template** (decision 0317), only when asked for and only once
  `publish.graph.dispatch_template.enabled`: what one row of Batchquiri dispatches. A template the pipeline has
  published for the shot or asset (a `workfileTemplate` publish, found by its step, application and variant on the
  entity or the nearest of its parents) is dispatched with the pipeline's `update_and_render_nuke` or
  `update_and_render_houdini`, with no workfile: the graph builds the scene from the template on Tractor, where the
  template's placeholders find the entity's latest publishes, the farm's among them. A request says
  `dispatch_template: {graph: "nuke" | "houdini", step, variant}` (the template's own step, `main` when no variant
  is named) and may add `options` (the template's own, `{name: value}`, the ones to change), `frame_range`,
  `description`, `latest_workfile`, and for a Nuke template `disable_daily` and `chunk_size`, for a Houdini one
  `render_node`. Only what is set is sent; a flag left out is the graph's own default. `frame_range` not said is
  the job's own frames, for pictures and for geometry alike (the frames a cache or a camera holds), and left out
  only for a job that has none, one mesh; `job`, `none` (the template's own), `full`, `fml` or numbers (`1001`,
  `1001-1010`, `1001-1010x3`) say it. The options go as `--exposeParameters name:"value",name:"value"`, which both
  graphs read, each value as text and a tick as `1.0` or `0.0`, as Batchquiri writes them; a value is a tick, a
  number or a line of text without `:`, a double quote or a backslash, which that list can't carry. The publish
  shows *template sent to Tractor* with the template and its Tractor job, or *no template dispatched* with why,
  and stays *published* either way. While `publish.graph.dispatch_template.dry_run` is true (the default) each
  dispatch is a `dispatchGraph --dry-run`: Daiquiri reads the command, nothing reaches Tractor, and the Publish log
  has the command and what dispatchGraph said. dispatchGraph ends without an error when it finds no shot or asset
  of that name, so the farm reads what it named: a dry run that names no job, like a dispatch that names no
  Tractor job, is *no template dispatched*, saying so. None is dispatched in a dry run of the publish, or where a
  Nuke template publishes. A publish that is published can get one afterwards, and again:
  `POST /api/v1/publishes/{id}/dispatch-template`. In the dashboard and in the panel it is the second tick under
  *Publish when done*, and *Dispatch template…* on a job that is published.
- **Which templates there are** (decision 0318), once `publish.graph.dispatch_template.find.enabled`: the farm asks
  the pipeline, as Batchquiri does, for the templates published on the shot or asset and on its sequence, project
  and facility (the nearest of a name wins), a template's own options, and the entity's frame range. It runs its
  finder (`comfyfarm/publish/template_finder.py`) in the pipeline's rez environment, in a clean login shell, as a
  placeholder's lookup is run, and keeps the answer for `cache_seconds`. With it on, a publish that asks for a
  template the entity doesn't have is refused before anything is published, naming the ones it has (a variant is
  spelled as it is published: `Main` for `main`, with a note); where the template has published its options, as
  Houdini templates do, an option must be one of them (a menu's by its value or its label, a tick as true or
  false), and one left at the template's own value isn't sent; a Nuke template keeps its exposed parameters in its
  script, so its options are sent as asked, with a note that the farm couldn't check them; and a frame range may
  be `start` or `step-3` (any `step-N`), written as numbers from the entity's own range, as Batchquiri writes
  them, since the graphs don't know those words. A lookup that breaks doesn't stop a publish: the
  template is dispatched as asked and its record says it couldn't be checked. With it off, a step and a variant
  are taken as typed, and one with no template fails on Tractor, in the graph's words. `GET
  /api/v1/publish/dispatch-templates?show=&shot=` lists them.
- **One step at a time** (decision 0333). A form's Step menu is the farm's own list (`publish.steps`), there at
  once, so a form asks the pipeline only for the picked step's templates (`&graph=&step=&of_step=true`): the
  publish manager is asked for them by their two tokens, and the answer brings the entity's frame range and the
  options of the template the form starts on, one wait where there were two. Batchquiri never asks the pipeline
  that way, so when it finds nothing, or the pipeline refuses the question, every template is read as before and
  the answer says so (`narrow`). The manager's log has a line per lookup, with what the wait was made of, as
  `Templates of <show> <sequence> <shot>, nuke comp: 2 in 9.8 s (in the pipeline's Python 2.1 s: load 0.9, templates 0.8,
  range 0.2, options 0.2; asked narrow)`; the rest of the wait is the shell and rez. A warning, *The pipeline
  didn't give …'s templates when asked by step and graph*, means every lookup is the long one, and the question
  needs another form.
- **In the dashboard** (decision 0321), on the Submit form under *Publish when done* and in the Queue under a
  finished job's *Publish…*. The form follows the show: where the graph publishes it lists the **outputs**, each
  with a tick, the type it is published as and its name (it follows *Step*), with the name's other tokens under
  it, each typed or picked from a menu of the farm's value and the names typed before in that browser (decision
  0335), and what can't be published with why; in any other show it is the Nuke template's form, and a line
  above the fields says which it is. Under it is a second tick, **Dispatch template**, off, and greyed until
  *Publish when done* is ticked: Graph (Nuke or Houdini), the template's Step and Variant, the template's own
  options where it has published them (one changed is marked, and only those are sent), Frame range (the job's
  frames unless another is picked: None for the template's own, `full`, `fml`, `start`, `step-3`, `step-5`,
  `step-10`, or numbers) and a description; *More…* has Latest workfile, the Nuke graph's No daily and Chunk size,
  the Houdini graph's Render node. Step is a menu of the farm's steps, there at once, on the step the form
  publishes under (decision 0333). With the lookup on, Variant is a menu of what the shot or asset can reach
  under that step, each variant marked as Batchquiri marks it (S, (SQ), (A), (P), (F)): while the pipeline is
  asked, some seconds, it says *Fetching…* beside a spinner and the form isn't sent; a step's answer is kept
  while the form is open, and ↻ asks again. A step with no template says *none published* and names the steps
  that have one. With the lookup off, or when it fails, or with no shot or asset to ask about, Step is still the
  menu of the farm's steps and the variant is typed, with a menu of the variants the farm knows of (decision 0335), and `start` and `step-N`
  can't be picked. A form starts on the template dispatched last from that browser. A job that is published has
  **Dispatch template…** in its details, which sends one now, and *Dispatch another template…* after that. One
  *Dry run* tick holds for both. The tick isn't shown while `publish.graph.dispatch_template.enabled` is off.
  Between the outputs and *Dispatch template* is **Raw daily** (decision 0330), only while
  `publish.graph.daily.enabled` is on and the frames are among the outputs: off until ticked, greyed with why
  while the frames are unticked. A job's details say *raw daily once it is published*, then what became of it.
  **Batch Submit** has the same under *When each job is done* (decision 0322), set once for every job of the
  batch: see *Batch Submit*, Publishing. The **Automate** tab has it under *Publish the result* (decision 0323),
  for every job the Automate queues, without the raw daily: see *Automates*.
- **In the panel**, in Nuke and in Houdini (decision 0326): the same fields under *Publish when done* on the
  Submit tab and in *Publish…* on a finished job (right-click it in the Queue), by the same rules, which a test
  holds to the dashboard's. *Dispatch template* stays in sight under the folded publish fields, greyed, with why
  it can't be set yet; ticked, its Step menu is there at once and it asks the farm for that step's templates in
  the background (some seconds, with a moving bar and *Fetching…* in the Variant; then kept for the session; ↻
  asks again). Its fields are three chunks, *Template*, *Options of this template* and *Tractor job*, and the
  outputs a fourth; what a field is for is its tooltip, and a line is printed only for what has to be acted on
  (decision 0333). Graph is a menu; an option changed from its published value has its name in another colour,
  and the options' heading counts them. A job the graph has
  published has **Dispatch template…** in the right-click menu, and *Dispatch another template…* once one was
  sent; the *Publish* column's tip and *Publish log* say what became of it. The panel starts on the template
  dispatched last from that panel (its own settings, not the browser's). **Raw daily** is under the outputs, as
  on the dashboard (decision 0330). From the client:
  `publish(job_id, outputs={"mesh": False}, dispatch_template={"graph": "nuke", "step": "comp"}, daily=True)`,
  `dispatch_templates(show, shot)` and `dispatch_template(publish_id, {...})`.
- **A dry run** runs the graph on a blade: every frame is checked to be there, the pipeline's context is built,
  each publish is prepared and validated under its real name, and nothing is registered. It is what every publish
  by the graph is while `publish.graph.dry_run` is true (the default), and what the forms' *Dry run* asks for. It
  is not `dispatchGraph --dry-run`.
- **What the farm shows.** The publish goes *publish queued*, *dispatching*, *sent to Tractor* (the Tractor job),
  *publishing*, then *published* with each output's type, name, version and folder
  (`render ai.main.alpha.main v3 (84 files)`), *dry run passed*, or *failed* with why. *Publish log* has the same,
  with the command and dispatchGraph's output.
- **Never twice.** The graph's task checks everything, then asks the farm before it registers anything, and the
  farm says yes once. A task Tractor runs a second time publishes nothing.
- **A graph that never answers.** After `publish.graph.wait_minutes` (120) the publish is failed, saying whether it
  had started publishing: if it had, look at its Tractor job and at what the shot has published before publishing
  again.
- **The farm's own frames** are not touched: the pipeline copies what it publishes. They expire with the farm's
  retention as before.

To turn it on, on Rodeo's network:

1. Copy the whole `graphs/comfyfarm_publish` folder to `/rdo/bank/comfy_farm/graphs/comfyfarm_publish/`
   (`docs/rodeo-graphs-llm-guide.md`, 10.2), readable by everyone.
2. In the manager's `config.yaml`, then restart the manager:

   ```yaml
   publish:
     graph:
       enabled: true
       shows: [rnd]       # empty: every show
       dry_run: true      # first: checked on a blade, nothing published
   ```

3. Publish a finished job of an image or a video workflow to a shot of that show. It should end *dry run passed*
   and name what it would publish; its Tractor job's log has each step.
4. Set `dry_run: false`, restart, and publish one for real. Look at the publish in ShotGrid: its type, its files'
   names, its *Work File*, and the record in its metadata.
5. Geometry: run *Geometry adapter test* (`geo_adapt_test`, no GPU model) on an OBJ in a shot of that show, and
   publish the finished job. A dry run names a `geometry.usd`, a `camera.usd` and, with Frames above 0, a
   `deformedGeometry.usd`, and says the PLY cloud isn't published. Published for real, compare one with a
   department's publish of the same type: the folder its USD is in (`publish.graph.geometry.layer`) and whether
   Houdini's loaders list it.
6. Dependencies: publish a job whose input was *A placeholder* (and one whose plate was typed as a path inside
   `.published`). The dry run's notes name each as *Dependencies, the publishes the job was made from*, or say why
   one isn't linked; published for real, the publish in ShotGrid lists them among its upstream published files,
   and its *Work File* is still the Nuke script.
7. The raw daily (decisions 0314, 0330): set `publish.graph.daily.enabled: true`, restart and reload the dashboard.
   On a finished job whose frames aren't published yet, *Publish…* now has a **Raw daily** tick under the outputs,
   unticked; so has the Submit form under *Publish when done*, Batch Submit, the panel in Nuke and Houdini, and
   the AI Farm node in Nuke after *Rebuild*. Untick the frames: the tick greys and says why. Tick both and
   publish. The job's details show *raw daily once it is published*, then *raw daily sent to Tractor* and the
   Tractor job; *Publish log* has the command and `dispatchGraph`'s output. Look at the Version it makes: a PNG's
   picture as it is, an EXR's read as `rdo`. With the switch off again, and in a show a Nuke template publishes,
   no form shows the tick. A publish that is published already has no button yet: ask through the API, once:

   ```bash
   curl -X POST http://<manager>:9090/api/v1/publishes/<publish id>/daily -H 'Content-Type: application/json' \
        -d '{"user": "<you>"}'
   ```
8. Dispatch template (decision 0317): set `publish.graph.dispatch_template.enabled: true` and restart, leaving its
   `dry_run: true`. It needs a show that has shots or assets and published templates, which `rnd` hasn't: add
   that show to `publish.graph.shows`. Pick a shot that has a published template (Batchquiri lists them: a step
   and a variant for Nuke or Houdini; write the variant as it is published, `Main` is not `main`). In the
   dashboard: *Publish…* on a finished job in the Queue, tick *Dispatch template* and type the step and the
   variant (they become menus with step 9); or *Dispatch template…* on a job that is published. Or through the
   API, with the publish or of one that is published already:

   ```bash
   curl -X POST http://<manager>:9090/api/v1/jobs/<job id>/publish -H 'Content-Type: application/json' \
        -d '{"shot": "<shot>", "description": "template test", "user": "<you>",
             "dispatch_template": {"graph": "nuke", "step": "<step>", "variant": "<variant>"}}'
   curl -X POST http://<manager>:9090/api/v1/publishes/<publish id>/dispatch-template \
        -H 'Content-Type: application/json' \
        -d '{"graph": "houdini", "step": "<step>", "variant": "<variant>", "frame_range": "fml",
             "options": {"<an option of the template>": "<a value>"}, "user": "<you>"}'
   ```

   The job's details show *template: dry run, nothing sent to Tractor*; *Publish log* has the command and what
   `dispatchGraph --dry-run` said of it, ending with the job's title. Compare the command with the one Batchquiri
   logs for the same row: the farm's has `--entities` and `--owner`, sends the options as `--exposeParameters`
   (Batchquiri's `--contextOption` is dropped by the Nuke graph) and never names a tick that is off (dispatchGraph
   switches a tick on by its name, whatever follows). When it reads well, set `dry_run: false`, restart and ask
   again: *template sent to Tractor* with the Tractor job.
   Then look at what the graph built: the scene from the template, and whether its placeholders found what the
   farm published.
9. The templates' lookup (decision 0318): set `publish.graph.dispatch_template.find.enabled: true` and restart.
   Ask for a shot's templates, then for one template's options, and compare with what Batchquiri shows for the
   same shot (its variant menu with the level marks, the option columns):

   ```bash
   curl 'http://<manager>:9090/api/v1/publish/dispatch-templates?show=<show>&shot=<shot>'
   curl 'http://<manager>:9090/api/v1/publish/dispatch-templates?show=<show>&shot=<shot>&graph=nuke&step=<step>&variant=<variant>'
   ```

   A first answer takes about 12 seconds (`seconds` says how many), the next is `cached`. `{"ok": false, "why"}`
   with a `broken` lookup has the finder's output in the manager's log: that is the place to look if a call to
   the pipeline needs changing. Then one step's templates, as the forms ask (decision 0333):

   ```bash
   curl 'http://<manager>:9090/api/v1/publish/dispatch-templates?show=<show>&shot=<shot>&graph=nuke&step=<step>&of_step=true'
   ```

   `narrow` should say `narrow`, with that step's templates and `timings`. `missed` or `refused: …` means the
   pipeline doesn't take the smaller question: the answer is still right, read the long way, and the manager's
   log has a warning to send us. Then ask for a template that doesn't exist with a publish: it is refused, naming
   the ones the shot has. And `"frame_range": "step-3"` goes to Tractor as numbers.
10. The dashboard's forms (decision 0321), on that show. On Submit, tick *Publish when done*: the outputs are
    listed with their names, and *Dispatch template* can now be ticked. Tick it: Step lists the farm's steps at
    once, Variant says *Fetching…* beside a spinner, and after the lookup's seconds it lists what Batchquiri
    lists for the shot under that step, with the same marks; a Houdini template shows its options. Pick another
    step: it is fetched the same way, and going back to the first asks nothing. Leave one output out, type or pick another name under the frames, change an option, and send it as a dry run:
    the job's details say what will be published and which template follows, and once the job is done *Publish
    log* has the names and the command. Then in the Queue: *Publish…* on a finished job, and *Dispatch template…*
    on one that is published. In a show the graph doesn't publish to, the form is the Nuke template's.
    Then Batch Submit, with a playlist of a few shots: *When each job is done* lists the outputs on one line and,
    under *Dispatch template*, only the templates on the project or the facility; each row's State says where
    it publishes, and a sent row's log line names the template that follows.
11. The panel (decision 0326), in Nuke and in Houdini, on that show: the same as step 10's first half. On the
    Submit tab *Dispatch template* is greyed under *Publish when done* until that is ticked; ticked, Step is
    there at once and Variant fills after the lookup's seconds, a bar moving meanwhile, as Batchquiri lists them
    for the shot. The fields are in chunks, their descriptions on hover; at a UI scale of 150% *More…* shows its
    whole word. *Dispatch template* has a heading of its own after *Dry run*, and each output's variant, name and
    part are menus to type in or pick from, under its row. Send one as a dry run
    with an output left out and a name changed, and read *Publish log* once the job is done. Then right-click a
    finished job, *Publish…*, and one that is published, *Dispatch template…*. With an input path of a show the
    graph doesn't publish to, the fields are the Nuke template's, as before.
12. The AI Farm node in Nuke (decision 0327), on that show. Make one (*Create node*, or the Tab menu) and open
    its Publish section: no Nuke template, a line saying the farm's graph publishes, *Dispatch template* greyed.
    Tick *Publish when done*: Outputs lists the names, and the second tick can be set. Tick it without a
    template and press Submit: the node says to pick one. *Outputs and template…*: leave an output out, change a
    name, pick a template (Step and Variant as Batchquiri lists them for the node's shot), OK; the two lines on
    the node say it. With *Publish to* left as the input path's, the window opens a moment later, for the shot
    the input names. Submit as a dry run and read *Publish log* in the panel once the job is done. Save the
    script, open it again: the node still holds what was set. Then a real publish, and on the published version
    *Dispatch template…*; the node's status says what became of it. Change Show to one the graph doesn't publish
    to: the Nuke template is back.
13. Houdini's AI Farm node (decision 0328), in a scene of that show. Copy `graphs/comfyfarm_houdini` to the bank
    first. Make the node (*Create node*, or the ROP network's Tab menu): its Publish section has no Nuke
    template, a line saying the farm's graph publishes, and *Dispatch template* greyed. Tick *Publish when
    done*, then *Dispatch template*, and press *Check*: it says no template is picked. *Outputs and template…*
    (in a session on the show alone it opens a moment later, for the shot the node's input names):
    leave an output out, pick a template, OK; the Outputs and Template lines say it, and *Check* passes. Tick
    *Plan only* and submit with Tractor: the graph job's log says what the farm would publish and dispatch, and
    queues nothing. Then a real submit, and read *Publish log* in the panel once the job is done. Untick
    *Publish to the node's Context* and name a shot of a show the graph doesn't publish to: the Nuke template
    is back.

### ShotGrid lookups

With them on, the show field suggests ShotGrid's active shows that have a show folder
(`publish.show_folder`), and **Publish to** lists that show's assets, sequences and shots
(without on-hold, omitted, hidden and void ones), each with its icon (decisions 0242, 0243). Its three
filter buttons, Asset, Sequence and Shot, choose what the list holds, and typing narrows it; the
filters stay as last left. Picking one, or typing one of them, sends its kind with the publish;
a name the lists don't hold goes without one, and the farm asks ShotGrid what it is. Batch
Submit publishes each row to its own Version's asset or shot, or all of them to one picked the
same way. **↻** next to the field reloads the lists from ShotGrid, for one created since. A
publish to a name that is neither a shot nor an asset of the show is refused at submit (after
reloading the show's shots once, and asking ShotGrid for that one shot and that one asset). When ShotGrid isn't set up the fields are plain text; when it doesn't answer
they say so and keep the last lists. Publishing never waits on ShotGrid. The same set-up lets
a job's input be a ShotGrid Version link (see *ShotGrid Version links*).

Only the manager talks to ShotGrid, with its own read-only API script; the dashboard (and
the Nuke panel) ask the manager, so the key never leaves wrk1125l. To set it up:

1. The script's name and key in `~/.config/comfyfarm/shotgrid.env`, readable only by the
   manager's account (the manager reads the file itself, so cron needs nothing). Make the
   file first, then put the two lines in with an editor (so the key isn't in the shell's
   history):
   ```bash
   mkdir -p ~/.config/comfyfarm && touch ~/.config/comfyfarm/shotgrid.env && chmod 600 ~/.config/comfyfarm/shotgrid.env
   ```
   ```
   SG_SCRIPT_NAME=<script name>
   SG_SCRIPT_KEY=<script key>
   ```
   (Or set `SG_SCRIPT_NAME` / `SG_SCRIPT_KEY` in the manager's environment.)
2. shotgun_api3 in the manager's Python (only the manager needs it):
   `$(cat run/python) -m pip install git+https://github.com/shotgunsoftware/python-api.git`
3. `shotgrid: {enabled: true}` in `config.yaml` (see `config.example.yaml` for the filters),
   then restart the manager. `GET /api/v1/shotgrid` says whether it's set up, and
   `GET /api/v1/shotgrid/projects` asks ShotGrid (its `why` says what went wrong).

### A placeholder's menus

A placeholder names a publish rather than a path (decision 0230). Its rows, on every input of the
Nuke panel, the dashboard and Automate, are Context, Type, one menu per token of the type's name, and
Version, as Rodeo's PlaceholderRdo has them. The manager fills them (decision 0293):

```
GET /api/v1/shotgrid/published?show=drb3&kind=shot&entity=306025_0430
GET /api/v1/shotgrid/published?show=drb3&kind=shot&entity=306025_0430&type=precomp&tokens={"step":"comp"}
```

The first gives the publish types the shot has (`types`, with how many publishes each). The second gives
the type's tokens in its template's order (`{step}.{variant}.{name}.{part}`) and a menu for each:

- each menu lists the values of the publishes that match the tokens picked before it;
- a token that only one value fits is filled (`picked`);
- `name` is the whole name once every token has a value. A typed value works too, for a publish the job
  above makes.

`publish` is the named publish's versions, newest first, and which ones Latest and Latest approved take
(`latest`, `approved`), as the pipeline decides:

- Latest leaves out versions in progress, omitted, deleted and voided;
- Latest approved is the newest `apr`, `psh` or `fin`;
- `in_progress` says how many newer versions are still being written.

`name=` gives a whole name instead of tokens. A publish whose name doesn't follow its template is under
`others`, offered whole. `kind` is `shot`, `asset` or `sequence`; `refresh=true` asks ShotGrid again.
Without menus, `why` says why: off, ShotGrid away or refusing, or no such shot.

The manager reads the pipeline's published files with its own read-only script: one query on
TankPublishedFile by the entity (Rodeo's site has no PublishedFile), as the pipeline's lookup makes it,
cached per entity for `shotgrid.placeholders.ttl` seconds. The templates are the flows in
`docs/rodeo-publish-flows.md`, read from its summary table. Off until `shotgrid.placeholders.enabled`
(with ShotGrid lookups on). These menus only show what a rule takes now; the job reads what the
lookup finds when it starts.

### Placeholders at submit

An input of a job from the Nuke panel or the dashboard can be a placeholder too: the same words
the Houdini node writes (decision 0230), given as the input's value.

```
publish: project=drb3 sequence=306025 shot=306025_0430 type=precomp name=comp.primary.keyframe.main version=approved frame=middle
```

The manager looks it up as it plans the job (decision 0295), with the farm's own resolver, the file
the Houdini graph runs a copy of (`comfyfarm/publish/resolver.py`, decision 0292). It needs the
pipeline's packages, so it runs as a command in the pipeline's rez environment, in a clean login
shell, as publishing's dispatchGraph does (`publish.lookup.command`):

```
source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh drb3 &&
/rdo/software/rez/.../rez env rdo_publish_pipeline -- python <repo>/comfyfarm/publish/resolver.py
    --reference '<the placeholder>' --kind '{"takes": "image"}' --on "the input's placeholder" --no-flatten
```

What the job keeps:

- the files the placeholder names, as its input. A retry reads the same version.
- what it read, in `published_inputs`, with the placeholder's words.

The files are picked as the Houdini graph picks them: an image input takes the publish's image
sequence; an input that is a file takes a file of an extension it accepts; `file=` narrows it;
`frame=` picks one frame for a workflow of one image; `frames=` sets a cache's frames.

Refused, with why:

- a publish that isn't there, or a rule that finds no version;
- a version in progress;
- `version=job`, which is the Houdini node's;
- a value that isn't a plain name, number or range;
- an Alembic, or a USD over one. The manager makes no USD of it: minutes of usdcat don't belong in a
  request. If a job from Houdini or an Automate made it already (`ai_preprocess/` beside the
  version's files), that USD is read. With `convert.prep.alembic` (decision 0307, off by default) it
  isn't refused: the job is held while the prep graph makes the USD (see *The prep graph*), and the
  Reads line says so.

`POST /api/v1/placeholders/lookup` answers for one input without submitting: the form's Reads line.
What a lookup found is used again for `cache_seconds` (30), so the Reads line and the submit that
follows look up once. Each lookup takes a few seconds, the time rez takes to resolve. Off until
`publish.lookup.enabled`; with it off, a placeholder is refused at submit.

### Publish templates

`<publish.templates>/<workflow>/<name>.nk`, e.g.
`/rdo/bank/comfy_farm/publishTemplates/Nuke/ltx25_alpha_gen/default.nk`, and the **global**
ones, `<publish.templates>/_global/<name>.nk`, shared by every workflow and offered after its own
(so a workflow without a template of its own publishes with the global `default`). An ordinary
Nuke script, built around nodes with set names:

- a Read named **`Placeholder_Output_Comfyui`**: the job's frames go into it (file, frame range,
  file type, and the colorspace by extension: PNG `color_picking`, EXR `rdo`, from
  `publish.read_colorspace`), with a label naming the job;
- optionally, Reads named **`Placeholder_Input_<input>`**, e.g. `Placeholder_Input_input`: that
  input of the job, at its studio path and frames (a movie keeps the template's frame
  numbering; an input left empty keeps the template's file);
- at least one **WriteNukleus** (a Write with the pipeline's rdo knobs): what's rendered and
  published, with its own profile and tokens (step, variant, name, part).

Whatever is in between (a Clamp, a grade, a merge with the plate) stays as it is, and the
script's frame range becomes the job's. A template without the output Read or a Write isn't
offered; the form lists it as not usable, with why. The staged copy is
`<publish.staging>/<job id>/<name>.nk` (readable by everyone, removed after
`publish.keep_days`), so what Tractor rendered can be opened afterwards.

A global template can only count on `Placeholder_Output_Comfyui`: an input Read in it makes
it unusable for workflows without that input (listed so, with why).

**Publishing a template** (anyone can; every version is kept):

- **In Nuke:** start from the panel's *Create placeholders* (the workflow's input and output
  Reads), or build the comp on a real AI Farm output (the panel's Read), save the script,
  then *AI Farm ▸ Save as Nuke Publish Template…*. A selected Read is renamed
  `Placeholder_Output_Comfyui` if the script has none (asked first). Pick the workflow (it
  starts on the one the Read came from) or *global*, and a name (`default` is the one
  publishing starts with). The whole saved script is published.
- *AI Farm ▸ Open Nuke Publish Template…* opens a copy of one to edit (in `~/.nuke/comfyfarm_templates`);
  *Save as Nuke Publish Template…* then offers to save it back to the same one.
- **From the Python client:** `save_template(scope, name, text)` (`client/comfyfarm_client.py`).

The manager checks the script (the output Read, a WriteNukleus, input Reads the workflow
has) and writes it, so artists don't need write access to the bank. Every version put in
place is kept in `<publish.templates>/.history/<scope>/<name>/` with who saved it and when
(a file found changed on disk is kept first). `GET /api/v1/publish/templates` lists every
workflow's templates and the global ones (usable or why not, last saved by, versions);
`GET …/<scope>/<name>/history` each version, `…/file?version=` downloads one, and
`POST …/<scope>/<name>/restore` puts one back as the newest version, so nothing is lost. The
dashboard has no tab for them since decision 0079: templates are made and opened in Nuke.

The global templates were called *generic* at first (`_generic/`): when the manager starts it
moves `_generic/` to `_global/`, and `.history/_generic/` with it, unless `_global/` is already
there (then both are left for you to merge, and the manager's log says so). Publishes asked
for with a `_generic/` template still work.

### Turning it on

Off until it's switched on in the manager's `config.yaml` (see `config.example.yaml`):

```yaml
publish:
  enabled: true
  dry_run: true      # first: every publish is a dispatchGraph --dry-run
```

Restart the manager (`deploy/linux/farmctl.sh restart manager`), publish a finished job (a dry
run), then set `dry_run: false` and publish one for real.

dispatchGraph runs as the manager's user, but `--owner <user>` publishes as the artist who
asked for the publish (the user in the description suffix): without it Daiquiri would give
every daily to the manager's account. A `publish.command` of your own in `config.yaml` needs
`--owner {user}` too. It runs in a clean login shell with the show's context (`publish.shell`,
`publish.command`), because `ctxl` and `dispatchGraph` are aliases a non-interactive shell
doesn't have:

```bash
env -i HOME=$HOME USER=$USER LOGNAME=$USER /bin/bash -lc \
  'source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh <show> &&
   /rdo/rodeo/setup/rdo_rez_launcher/current/rdo_rez_launcher.bash -a graph -c dispatchGraph \
     update_and_render_nuke --description "…" --step lay --entities <shot> \
     --workfile <staging>/<job id>/default.nk --frameRange 1001-1084 --owner <user>'
```

The Tractor job id comes from its output (`Dispatched engine, #ID: …`, `publish.job_id_pattern`).
For an asset, ` --batch-assets` (`publish.asset_flag`) is added at the end, before `--dry-run`. For a
sequence, `--entities` becomes `publish.sequence_flag`.

## Texture workflows

`chord_pbr` runs [ComfyUI-Chord](https://github.com/ubisoft/ComfyUI-Chord): CHORD estimates
base colour, normal, roughness and metalness from a diffuse texture, and the workflow
turns the normal into height. The gateway writes the maps the way the TEX department's
naming convention and the TexturePublisher expect:

```
<colorspace>_<uvset>_<tile>_<state>_<channel>[-<description>].<UDIM>.<frame>.exr
acescg_map1_noTile_defState_color01.1001.0000.exr
```

| CHORD output | Channel | EXR |
|---|---|---|
| base colour | `color01` | half, converted from color_picking to scene_linear (ACEScg) |
| normal | `nrm02` | half, values kept |
| height | `bmp02` | 32-bit float, values kept |
| roughness | `spcr01` | half, values kept |
| metalness | `metal01` | half, values kept |

- **`nrm02` / `bmp02`, not `01`:** bmp01, nrm01, dsp01 and cav01 belong to maps
  published by modeling. The manifest check refuses them.
- **Input:** one texture per job: a file, its UDIM tiles, or a folder holding exactly
  one texture. A folder with several textures (`rock_diffuse`, `rock_normal`, …) is
  refused with their names; submit each one. UDIMs come from the file names
  (`rock_diffuse.1011.png`, or `….1011.0000.exr` in convention names), and gaps are fine.
  All tiles of a job should be the same size.
- **Colour round trip:** EXR inputs (e.g. ACEScg from Mari) go to 8-bit color_picking
  PNGs for CHORD, like any EXR input. CHORD's base colour comes back as a color_picking
  PNG and is converted to scene_linear, like a Nuke Read set to `default (color_picking)`.
  So a Write and a Read with that transform in Nuke reproduce exactly what the farm does.
- **Output folder:** the file names have no version, so each run gets a new folder:
  `renders/<asset>/<source>.chord_v001/`. The asset comes from `/shows/<show>/_asset/<asset>/`
  in the input path (`paths.context_patterns`; add that line to an existing
  `config.yaml`). Nothing is written into `_toBePublished`; copy a version there when
  you're happy with it.
- **Colour:** see *OCIO* below. The `acescg` in the file names is the config's
  `scene_linear`.
- **Greyscale maps.** CHORD saves height, roughness and metalness as one-channel
  PNGs, so the farm copies that grey into R, G and B of the EXR. The same goes for
  greyscale EXR inputs. Asked for `R,G,B` it doesn't have, oiiotool writes 0 and only
  warns. That warning now fails the job, so a map can't silently come out black.
- **Saving the maps.** The workflow saves its maps with *AI Farm Save Image*, from
  `comfyui_nodes/` in this repo.
  - It's a drop-in for WAS *Image Save*: the same `output_path` and `filename_prefix`
    inputs and the same file names.
  - It skips WAS's history: each WAS save re-checked every file it had ever saved (on the
    show share, one network request each) and rewrote its `was_history.json`. That took
    about 0.4 s per map. AI Farm Save Image also writes uncompressed (`compress_level` 0).
  - Rounding to 8-bit is done on the GPU.
- **8-bit in between.** The maps are 8-bit PNGs between ComfyUI and the farm, so they
  carry 8 bits of precision even in the EXRs. Height can show steps when used for
  displacement. AI Farm Save Image can now write 16-bit PNGs (`bit_depth` 16) and float
  EXRs (`bit_depth` 32, decision 0076); CHORD's graph still saves 8-bit.
- **CHORD works at 1024×1024, so textures are scaled to 1024 first.** ComfyUI-Chord
  resizes the texture to 1024² for the model and for Normal to Height anyway, then resizes
  the maps back. So the manifest sets `work_resolution: 1024`: a larger texture is scaled
  down before the workflow (longer side 1024, aspect kept), and the maps come out at that
  size.
  - **Why:** less for every step around CHORD to handle. The EXR conversion, the colour
    conversion, the load into ComfyUI, the map saves and the EXR writing all work on 1024²
    instead of 4096², 16 times fewer pixels. The detail is the same: CHORD only ever saw
    1024².
  - **EXRs** are scaled in `scene_linear` as they're converted, before the colour
    conversion. **png/jpg/tif** inputs larger than 1024 are scaled into the scratch folder,
    with no colour change. Textures of 1024 or less are read as they are.
  - **UDIM tiles** are each scaled to fit, so a 2048×1024 tile becomes 1024×512.
  - The dashboard and the Nuke panel show the scaling before you submit (*4096×4096 →
    1024×1024*).
  - For maps at the texture's own size, remove `work_resolution` from the manifest. They
    then have 1024² worth of detail, scaled up.
- **Nuke:** *Import outputs* on a texture job makes one Read per map, in a row. UDIM
  tiles read as frames (1001, 1002, 1011, …), missing tiles show black.

### Comfy Tatami (`tatami_pbr`)

`tatami_pbr` is set up as `chord_pbr` is: the same input, naming params, output folder and EXR conversion. It
runs Comfy Tatami, ported from ComfyUI's *Comfy Tatami: Image to Material* template: five LoRAs on
Qwen-Image-Edit-2509, one per map, each with Marigold v2's conditioning and VAE. Its weights are Apache-2.0, so
`policy.yaml` clears it for production.

| Tatami output | Channel | EXR |
|---|---|---|
| base colour | `color01` | half, converted from color_picking to scene_linear (ACEScg) |
| normal | `nrm02` | half, values kept |
| height | `bmp02` | 32-bit float, values kept |
| roughness | `spcr01` | half, values kept |
| ambient occlusion | `ao01` | half, values kept |

- **No metalness.** Tatami doesn't estimate it; Comfy says to paint it by hand.
- **2048, not 1024.** Tatami works best at 2K (it was trained on 1024 px crops of 2048 px renders), so its
  `work_resolution` is 2048. Its maps are saved as 16-bit PNGs between ComfyUI and the farm, not 8-bit.
- **Seamless (tileable texture)**, off by default. On, the model and its VAEs wrap around the image's edges
  (ComfyUI's *Seamless Tiling* and *Seamless Tiling (VAE)*, from ComfyUI 0.49.0), so a texture that repeats gives
  maps that repeat too. Leave it off for UDIM tiles, whose edges meet their neighbours, not each other, and for a
  texture that doesn't repeat.
- **One tile per run** (`per_run: 1`) until it has been measured on a farm GPU: each tile goes through the 20B
  model five times at up to 2048 px.
- **Flat, top-down textures only.** For a photo of a scene, use the Marigold v2 workflows.

### Tatami from a prompt (`tatami_t2m`)

`tatami_t2m` makes a material from nothing but a prompt, ported from Comfy's *Comfy Tatami: Text to Material*
template: MiniMax H3 Image makes a seamless, top-down 2048 px texture, and Tatami makes its maps, as `tatami_pbr`
does. It is on rnd (and bri3) only: MiniMax H3's licence is not cleared for production.

- **What it writes:** the texture itself as `color02` (as made, lit) beside Tatami's five maps (`color01` base
  colour, `nrm02`, `bmp02`, `spcr01`, `ao01`), one 1001 tile each, named by the TEX convention like any texture set.
- **Where:** the Output folder is required (it says the show, and the asset when it's in an asset's folder); the
  maps go into `<asset or shot>/<shot or show>.tatamit2m_vNNN/` inside it. Name the material with *Channel
  description* (`color01-mossyStones`).
- **Seamless** is on by default here: the texture is made to repeat.
- **Prompt:** describe a surface seen from straight above. Comfy's own advice: start with *Seamless tileable
  texture, flat top-down orthographic view of …* and end with *even soft lighting, no vignette, no perspective*.
- A texture workflow with no input is one 1001 tile, frame 0 (decision 0345).

`tatami_qwen_t2m` (*Tatami PBR material from a prompt (Qwen-Image)*) is the same with Qwen-Image 2512 making the
texture, so it runs on production shows: every weight it loads is Apache-2.0 (decision 0346). Qwen-Image makes the
texture at 1328 px, its native size, and it is scaled to Tatami's 2048 px before the maps are made, so `color02` is
softer than MiniMax's. *Seamless* wraps Qwen-Image's model and VAE as well as Tatami's, on by default. *Fast mode*
(off by default) makes the texture in 4 steps with Qwen-Image's Lightning LoRA instead of 50; the maps take as long
either way.

### Large textures: sets of batches

CHORD estimates every tile of a run in one pass on the GPU, so its memory grows with
the number of tiles: 5 tiles used about 29 GB of the 5090's 32 GB. So a texture with more
tiles than its input's `per_run` (4 for `chord_pbr`) is submitted as a **set**:

- **You submit it once** and it shows as one job: *rockA_diffuse v001 · 148 batches*, with
  progress in tiles (*230/591 UDIMs*) and a time left from its finished batches.
- **One output folder.** The set takes one version; every batch writes its maps into it.
  The file names are per UDIM, so batches never overwrite each other.
- **Each batch is an ordinary run** of up to 4 tiles, with its own scratch folder,
  conversion, retries and cancel. Open the set in the dashboard to see them.
- **Other jobs get in between.** The farm picks the next run by priority, then the user
  with the fewest runs on the GPU, then the set (or job) with the fewest. So someone else's
  job, or your own small one, waits for at most a batch or two, not the whole set.
- **Conversion stays one batch ahead** of the GPU: each worker converts only the run it
  takes next, so other jobs' inputs get converted in between and scratch space stays small.
- **A failed batch doesn't stop the set.** The rest carry on, and the set ends *failed*,
  listing which UDIMs didn't finish and why. **Retry failed** (dashboard, Nuke panel, or
  `comfyfarm_client.py retry-failed <set id>`) runs just those batches again, into the
  same folder. **Run again** runs the whole set as a new version.
- **Cancel** cancels every batch that hasn't finished. The maps already written stay, and
  Retry failed can finish the set later.
- **Tiles of different sizes go in different batches**, even in a set smaller than the
  batch size: one run's images go through the model as one batch, so they must all be the
  same size (AI Farm Load Images refuses a mix; VHS would crop them to one size).
- **Timing on the farm machine** (4K EXR tiles at `work_resolution` 1024): 1 tile 5 s,
  2 tiles 8 s, 3 tiles 11 s, 4 tiles 15 s, 5 tiles 18 s. That's about 2 s per run plus
  3.3 s per tile, so batches of 4 cost 3.75 s a tile. 591 tiles take roughly 35 minutes.
- **Height per tile.** CHORD stretches each tile's height to 0–1 on its own, so bump
  strength can differ a little between UDIMs. That doesn't depend on the batch size: each
  tile is computed on its own.

### OCIO

The farm does two colour conversions, with the small OCIO config in this repo's `ocio/`
folder. `git pull` on each worker updates it (see *Deploying → Updating*). They are a
Nuke Write and Read set to `default (color_picking)` in Rodeo's published show config
(bri3's `config_1_0_v1`):

| What | From | To |
|---|---|---|
| EXR inputs (plates, textures) → PNG for ComfyUI | `scene_linear` (ACEScg) | `color_picking` (ACES Rec.709 output transform) |
| Texture colour maps from ComfyUI → EXR | `color_picking` | `scene_linear` |
| Texture data maps (normal, bump, ...) | values kept, tagged `data` | |

- **It matches Nuke.** `ocio/config.ocio` keeps only what these conversions use from the
  published config: the ACEScg matrix and the ACES Rec.709 output transform's three LUTs.
  The shot's white balance cancels in both directions, so it's left out.
  - In Nuke, linear grey 0.02 / 0.05 / 0.18 / 0.5 / 1.0 gives PNG codes 23 / 43 / 99 /
    170 / 209. The farm gives the same, and `python -m comfyfarm check` and the tests
    fail if it doesn't.
  - The tests also compare it pixel for pixel with the published config, kept in
    `ocio/reference/`.
  - How to update it when the published config changes is in `ocio/README.md`.
- **The PNGs are tone-mapped,** like the `ACES-look` view in Nuke: it's an output transform,
  not a plain sRGB curve.
- **Bright colour maps come back above 1.0.** Linear 1.0 lands at PNG 209, and the way back
  undoes the highlight roll-off: 220 comes back as 1.32, 240 as 3.0, 255 as 16.3. So a
  ComfyUI colour map brighter than 209 gives an EXR above 1.0, which for a base colour is
  more than 100% reflectance. Check bright materials with `oiiotool --stats`.
- **Settings:** only `ocio.config` in `config.yaml`, the config file (default
  `ocio/config.ocio`). Each job is frozen with the config it was submitted with.

To check by eye in Nuke: load `ocio/config.ocio`, or the show's published config. A Write
with `default (color_picking)` gives the farm's PNG, and a Read with `default
(color_picking)` brings a ComfyUI PNG back to linear.

### Input formats

The ComfyUI workflow only ever reads PNG frames. Other inputs are converted on the farm
machine first, into `convert.scratch_dir`. Conversion runs while the GPU works on other
jobs, and the frames are deleted when the job finishes. Settings live under `convert:`
in `config.yaml`.

- **PNG / JPG / TIF / WebP:** read directly, as before. If the workflow has a
  `work_resolution` (see *Workflow manifests*) and the image is larger, it's scaled down to
  it into the scratch folder first, with `oiiotool` (no colour change, 8-bit PNG).
- **EXR sequences:** converted with `oiiotool` and the farm's OCIO config, from
  `scene_linear` to `color_picking`. That's the same conversion as a Nuke Write with its
  output transform set to `default (color_picking)`, as WriteNukleus writes the PNG
  preprocess.
  - RGB only, cropped to the display window (`--ch R,G,B --croptofull`).
  - An EXR with no plain R, G, B is read by its layer (decision 0238). A Houdini render names its
    image `rgba.R`, `rgba.G`, `rgba.B`: the layer called `rgba` is the image, as Nuke reads it.
    Without one, the only layer that has R, G and B is. With several such layers and none called
    `rgba`, the job fails and names them. A single grey channel is copied into R, G and B.
  - Output is 8-bit PNG at plate resolution, or scaled down to the workflow's
    `work_resolution` if it has one (in `scene_linear`, before the colour conversion).
  - The PNGs are written uncompressed by default. `convert.exr.png_compression` sets the
    zlib level: 0 is off (the default), 1 is fast, 6 is OpenImageIO's own default, 9 is
    smallest. They're scratch files ComfyUI reads once.
    - On the farm machine, a 4K frame took 8.3 s at level 6 and 1.9 s at 0.
    - Uncompressed takes about 3 bytes per pixel, so a 4096² frame is 50 MB.
    - Raise the level only if scratch disk space runs short. It changes the files' size on
      disk, not memory: ComfyUI decodes every frame to the same full-size image either way.
  - **The conversion cache** (decision 0301, off by default): with `convert.cache.enabled` in the
    manager's `config.yaml`, the converted frames are also kept beside the EXRs, in
    `ai_preprocess/<key>/`. A later job that reads the same frames the same way copies them into its
    scratch folder instead of converting them.
    - The key names what makes the pixels: `png8_<from>-<to>_<size>_<digest>`, e.g.
      `png8_scene_linear-color_picking_full_3f2a9c1b`. Size is the workflow's `work_resolution`, or
      `full`. The digest covers `convert.exr.extra_args` and the OCIO config file's contents.
    - Each kept frame carries its EXR's modification time. An EXR written again since is converted again;
      a published version's frames are always reused.
    - Only the frames not kept are converted, and then kept: a longer range on the same plate converts
      the new frames alone.
    - The farm deletes nothing in `ai_preprocess/`: the pipeline's purger removes it with the files.
      Frames are written under a name of the job's own and renamed when whole.
    - A machine that can't write there (no write access inside the published version) converts as
      before, and the job carries a warning saying where and why.
    - The frames stay on show storage: a 4K frame is about 25 MB uncompressed.
      `convert.cache.png_compression` sets their zlib level (default: `convert.exr.png_compression`);
      it slows the first job's conversion, not the later ones.
    - Movies and images scaled to a `work_resolution` are not kept.
  - **The prep graph** (decision 0304, off by default): with `convert.prep.enabled` too, a job with an
    EXR input of more than `convert.prep.over` frames (50) is queued held. Its frames are converted on
    Tractor's blades into the cache, and the job joins the queue when the graph says they are kept; its
    GPU machine then copies them.
    - The manager first asks the cache: an input with `over` frames or fewer left to convert goes straight
      to a GPU, so a second job on the same plate never waits for Tractor.
    - Else it runs `convert.prep.command` (dispatchGraph the bank's `graphs/comfyfarm_prep` `--job <id>`)
      in a clean login shell, as publishing does. The graph reads the job's conversions from
      `GET /api/v1/jobs/<id>/prep` and says it is done with `POST` to the same address, each of its
      lanes for its share; the job waits for every lane.
    - How a lane runs on a blade is set here, not in the graph: `convert.prep.packages` (the rez
      packages that give it Python 3.10 or newer and oiiotool; empty: the blade's own), `python`,
      `frame_workers` (oiiotool at once per lane), `oiiotool` (a blade's, when it isn't on the PATH), and
      `repo`, where blades find a copy of the repo's `ocio/` folder.
    - The graph, `graphs/comfyfarm_prep/` (decision 0305), has eight lanes, each a Tractor task of its own.
      A lane takes its run of each input's frames (the first eighth, the second, ...), converts those the
      cache doesn't keep with the farm's own code, a few at a time, keeps them, and tells the farm. That
      code is `resources/comfyfarm_fileio/`, a copy of `comfyfarm/fileio` written by its `build.py`: run it
      when `fileio` changes. A lane that fails fails its task in Tractor too.
    - To deploy it, on Rodeo's network: copy the whole `graphs/comfyfarm_prep` folder to
      `/rdo/bank/comfy_farm/graphs/comfyfarm_prep/`, and the repo's `ocio/` folder to
      `/rdo/bank/comfy_farm/ocio/`; set `convert.prep.packages` to rez packages with Python 3.10+ and an
      oiiotool built with OpenColorIO; check that the artist the Tractor job runs as can write in
      `.published/.../ai_preprocess/`.
    - While it waits, the job's stage says so: `its 240 frames are being converted on Tractor (job
      6501887)`. Job lists carry `prep`: its state, frames, Tractor job, and dispatchGraph's output.
    - A graph that can't be dispatched, says it failed, or says nothing in `convert.prep.wait_minutes`
      (120) lets the job go to a GPU, which converts what isn't kept; the job carries a warning that says
      why. Cancelling the job doesn't stop its Tractor job.
    - **`convert.prep.alembic`** (decision 0307, off by default): a placeholder from the Nuke panel or the
      dashboard whose publish is an Alembic, or a USD over one, and whose USD no job made yet, isn't
      refused at submit. The job reads the USD that will be made, `ai_preprocess/<name>.usdc` beside the
      version's files, and is held, whatever `hold` says: no GPU machine can make it. The graph's first
      lane makes it with the pipeline's usdcat, as the Houdini graph does (the resolver's copy in the
      graph's `resources/`); the other lanes convert frames, if the job has any to convert. When the graph
      is done and the USD is there, the job joins the queue. When the graph fails, can't be dispatched or
      says nothing in time, or says it is done and the USD isn't there, the job fails, saying why: it can't
      run without it. *Run again* holds the new job the same way if the USD still isn't there.
    - With it on, an `.abc` typed as a path, for an input that reads USD, is made one USD the same way
      (decision 0309): `ai_preprocess/<name>.usdc` beside it, with the pipeline of the show whose folder it
      is in (a file in no show's folder is refused). A typed file may be exported again over the same name,
      so its USD carries the Alembic's time and is made again once the Alembic changes; the form says
      before submitting whether Tractor makes it or the job reads one made before. An Alembic a frame is
      still refused.
    - **`convert.prep.hold: false`** (decision 0306): the job is never held. Tractor's own start takes
      minutes (over five on the first real runs), which holding adds to every job. The job is queued as any
      other, and its graph is dispatched only if no machine has taken it `convert.prep.after_seconds` (60)
      after it was queued, so Tractor converts while it waits for a GPU. A GPU machine that takes it first
      copies what the lanes kept so far and converts the rest; a graph not dispatched yet is then
      `overtaken` and never sent. The graph's word changes nothing for the job: while it is queued, its
      timeline says when its frames went to Tractor and when they were kept, or why not.
- **If EXR colours look wrong** (lifted, shifted), compare numbers rather than by eye.
  On the farm machine:

  ```
  .venv\Scripts\python tools\ocio_compare.py
  .venv\Scripts\python tools\ocio_compare.py --exr D:\test\tile.1001.exr --nuke-png D:\test\tile_nuke.1001.png
  ```

  - **Without files**, it converts a test ramp with the farm's exact oiiotool commands. It
    compares them with OpenColorIO and with the values measured in Nuke.
  - **With `--exr` and `--nuke-png`**, it also converts your EXR and compares the result with
    the PNG Nuke wrote from it with `default (color_picking)`.
  - **The header** shows which oiiotool, OpenImageIO and OpenColorIO the farm uses.
- **Movies (.mov/.mp4/.m4v/.mxf):** extracted with `ffmpeg` (the one pip installs; a
  system ffmpeg/ffprobe is used instead if you set `convert.tools`), numbered from the movie's
  timecode (`00:00:41:17` at 24 fps = frame 1001; drop-frame handled). A range on the
  input picks frames by those numbers. With no timecode, numbering starts at
  `convert.movie.default_start` (1001) and the job carries a warning. Movies are assumed
  to be display-referred with the look already baked in, like the PNG preprocess, so
  they get no colour transform. Untagged movies are decoded as BT.709. If the workflow
  has a `work_resolution` and the movie is larger, its frames are scaled down to it as
  they're extracted (lanczos, aspect kept).
  - **Slates:** in `.mov` files inside a `movhistory` folder, the first frame is a slate,
    so it's dropped. The plate keeps its timecode frame numbers: a slate at 1000 means
    the plate is 1001 onwards. Set by `convert.movie.slate` in `config.yaml`.

### ShotGrid Version links

With ShotGrid lookups set up (see *ShotGrid lookups*), any input takes a Version's link
instead of a path, in the dashboard, the Nuke panel and the client:

```
https://rodeofx.shotgrid.autodesk.com/detail/Version/4865327
https://rodeofx.shotgrid.autodesk.com/page/9921#Version_4865327     (a page with it open)
https://rodeofx.shotgrid.autodesk.com/detail/Version/4865327 1001-1050   (some of its frames)
https://rodeofx.shotgrid.autodesk.com/detail/Version/4865327 middle      (one frame, an input of one image)
```

A frame word (`first`, `middle`, `last`) after the link is kept for an input of one image, as after a path
(decision 0296): an Automate's input of one image fed by the Version that fired comes so (decision 0300).

The manager asks ShotGrid for the Version (read only) and reads:

- **Its frames** (`sg_path_to_frames`, the published images), over the Version's frame range
  (`sg_first_frame`–`sg_last_frame`) unless frames follow the link. ShotGrid's lone `#` is
  read as the padding the files on disk have (`x.#.exr` with `x.0977.exr` is `x.####.exr`).
- **Else its movie** (`sg_path_to_movie`): when it has no frames, or they're no longer on
  disk (the destination line says so).
- **The show and shot come from the Version** (its Project and Shot), not from the path, and
  the sequence from the shot's name (`yht_1040` → `yht`, as in the pipeline; it's what the
  Shot's ShotGrid Sequence should be too). The output folder and the publish fields follow
  them.

The destination line and the job's details show the Version, with a link back to it. The
job keeps the link as its input, so *Run again* asks ShotGrid again. A link to another
ShotGrid site, a Version ShotGrid doesn't have, or one with neither frames nor a movie is
refused, and so is a link while ShotGrid can't be asked (the message says why; paste the
path instead). A request ShotGrid refuses (a field the site doesn't have) says so and doesn't
hold the show and shot lists back; only a ShotGrid that doesn't answer is left alone for
`retry_seconds`. The Version fields used are `shotgrid.version_fields` in `config.yaml`;
`tools/sg_probe.py <link>` (on the manager) shows what ShotGrid holds for a Version.

### Batch Submit

The dashboard's **Batch Submit** tab makes one job per row of a table, one workflow per table,
in three steps (decision 0253): **1 Workflow** (picked as on Submit, its picture and
description, and *When each job is done*), **2 Rows** (the source below and what it needs),
both as wide as Submit's form, then **3 Jobs**, the table, the window's full width.
Three sources fill it, switched in step 2. Each keeps its own table: switching shows the other
source's rows (or none yet), and coming back brings these back as they were. The first two make
each ShotGrid Version a row with its link as the input (see *ShotGrid Version links*):

- **Playlist:** paste a ShotGrid Playlist's link (or its id) and *Load*; its Versions come in
  the playlist's order.
- **ShotGrid query:** a show's Versions found by a few filters (below), in shot order.
- **Variations:** one input for every row, and a row for each combination of the values given
  to some of the workflow's fields: wedges (below).

- **Columns:** the shot, the Version (a link to it) and its frames (for Variations, the
  variation and the input), then the workflow's own
  fields, as in the Submit form, then, for a workflow that publishes, *Publish*, *Step*,
  *Nuke template*, *Description* and *Dry run*, then where the row writes and its state, the
  last column (scroll right for it on a narrow window; the shot stays pinned on the left).
- **Fill:** the cell under each header sets that column for every ticked row. Any cell can
  still be changed per row; a cell that differs from its column is outlined. The table and
  the fill are kept in the browser, but only what you set in the fill yourself stays: the
  other columns take the farm's defaults as they are when the page loads (the publish step
  `publish.default_step`, the template, a manifest's), and so do the rows not changed on
  their own.
- **Checks:** the manager checks every row as the Submit form's "Will write" line does, its
  publish included (a show without a folder, a shot ShotGrid doesn't have…), a few at a time,
  again after each change: *ready* (with notes, e.g. a Version read from its movie, and where
  it publishes), or why it can't run. A row that can't run starts unticked. Rows going into
  the same folder show `v002+`: they take the next versions, in the order they're sent.
- **Publishing:** *When each job is done*, under the workflow, on every source: *Publish it to
  its shot* ticks Publish on the ticked rows, as the fill row does, and then shows the step,
  the Nuke template, the description and *Dry run* (decision 0215). The step, template and dry
  run are every row's; Publish and Description are the table's columns too, so a row can
  differ. Each row publishes to its own Version's show and shot. When the workflow can't be
  published, it says why. Where the farm's own publish graph publishes (decision 0322, see *The farm's own
  publish graph*), the block also has the **outputs** on one line (*Choose…* opens their ticks and names) and
  **Dispatch template**, one graph, step, variant and set of options for every job of the batch. Rows that go
  to different shots are offered the templates published on the project or the facility, which each of them
  can reach (a shot's own template of that name wins); rows that all go to one are offered all of its own. A
  row in a show the graph doesn't publish to keeps the Nuke template, and nothing is dispatched after it. What
  is set there is kept with the table.
- **Submit:** *Submit N jobs* sends the ticked ready rows, one ordinary job each, one at a
  time in the table's order; each row also has its own *Submit*. It asks first when that's
  more than 20 jobs. A
  refused row says why and stays ticked; the others go on. *Stop* sends no more.
- **After sending:** a sent row is unticked and follows its job live (queued, running with its
  progress, done, its publish), its id opening it in the queue; *Submit again* sends it once
  more. The log under the table keeps what was sent and refused.
- **Kept in your browser:** each source's table, its sent jobs and the log survive a reload;
  nobody else sees them. ↻ loads the playlist again, keeping your edits.

Versions picked in ShotGrid come to the table too (see *ShotGrid right-click*): several
selected and right-clicked, or Version links pasted into the Playlist field (one or more).
The info line says how many, and which ShotGrid doesn't have.

A link opens it with a playlist loaded: `/#batch?playlist=<link or id>&workflow=<name>`,
or with Versions: `/#batch?versions=<id>,<id>,…`. `GET /api/v1/shotgrid/playlist?link=`
and `GET /api/v1/shotgrid/versions?ids=` give the rows
(`comfyfarm_client.shotgrid_playlist(link)`, `shotgrid_versions(ids)` from Python).

#### Variations

One input, many settings: a workflow wedged on one shot (decisions 0203, 0215). The table is
written row by row: **one row is one job**, with exactly the values it shows, so which values
run together is yours to say.

- **Input, the same for every row:** a Version link or a path, as on Submit (`<link> 990` for
  one frame of it). A Version link shows its card under the field: its name, show, shot, frames
  and status from ShotGrid. The table starts with one row, the fill row's values, once there's
  an input; changing it changes every row not sent yet.
- **Vary:** *+ Vary another field* picks one of the workflow's fields (any but its inputs and
  its output folder). The fields varied come first in the table, in gold, and name each row;
  × stops varying one, which sets every row not sent back to the fill row's value for it.
- **The rows:** write each row's values in its cells. ⧉ copies a row below it, × takes it out,
  *+ Add a row* copies the last; *Clear* starts again from one row. A row written here stays
  ticked when it can't run yet, saying why. 64 rows at most. Quicker ways to many rows:
  - a range or a list typed in a number cell (`1 to 8`, `0.5 to 2 step 0.5`, `1, 2, 5`), then
    Enter or Tab: a row for each value, the rest of the row copied, each checked against the
    field's bounds;
  - lines pasted into a cell (a column from a spreadsheet): the rows from there down take one
    each, new rows copying the last;
  - *1, 2, 3 ↓* in a varied whole number's fill cell numbers the rows down from the first
    (seeds);
  - *Every combination* makes a row for each mix of the values already in the gold columns, the
    first field changing slowest; a row there already keeps its other cells and its job.

  A typed range or pasted lines vary that field from then on. Two rows that would run the same
  job say so (*same values as row 1*).
- **Names:** each row, and its job, is named after the input's shot and its variation, a number
  by its value and a text by its place down the table (`hm151_1290 · seed 3 · prompt 2`), so the
  queue tells the jobs apart. A publish's description is the row's variation unless one is
  written. Rows going into the same folder take the next versions in the table's order.
- **Another workflow** keeps the rows and the values they vary that it has too.

Only the rows' checks, the Version's card and the jobs reach the farm. The panel is kept in
your browser with the table.

#### The ShotGrid query

Pick a show, narrow it down, and *Search* (or Enter in a text field):

- **Sequences** and **Shots:** dropdowns of the show's, as the publish fields list them (shots
  with a status the lists hide, `hld omt hdn void`, are left out). The shots offered are those
  of the sequences picked. Type in a long list to filter it, then *Tick shown*. None picked
  means all.
- **Name contains:** words in the Version's name (`mp01`); several words find any of them.
- **Status**, **Pipeline Step** and **Department**: each a dropdown of the values the show's
  Versions have, with how many, as ShotGrid labels them. Several picked find any of them. At
  Rodeo, Department `Plate` marks plates (`Reference` the references).
  - **Which fields:** `shotgrid.query.fields` in the manager's config. Any Version list, text
    or link field can be added, e.g. `task: sg_task` (a link, listed by the Task's name across
    shots, `LINEUP (AUTO)`) or `type: sg_version_type`. Task and Type are off by default: at
    Rodeo they weren't useful in a query.
  - A text or linked field ShotGrid can't list, or with more than 300 values, is typed instead
    ("contains"); a list field always stays a dropdown, since ShotGrid takes no "contains" on
    one.
  - A field the site doesn't have, or none of the show's Versions fill in, is left out (*N not
    offered ⓘ* says why).
  - On Rodeo's site (probed): Status is a status list, Pipeline Step a link to a Step,
    Department a list, Version Number a number.
- **Created:** in the last day, week, month…
- **Latest of each shot and name** (on by default): only the highest version of each Version
  name in each shot. The name is the Version's name without its version
  (`yht_1040.lineup.autoLineup.v3` → `yht_1040.lineup.autoLineup`; a movie's extension goes
  too); the highest is by `sg_version_number`, else the name's `vN`, else the newest.

Only Versions of shots (not assets) with frames or a movie are found, since a row needs one.
The newest 5000 are looked at and 500 rows given at most (`shotgrid.query.scan`,
`max_rows`): when there are more, the info line says so. Hovering the info line shows the
query the table came from; ↻ runs it again, keeping your edits. ↻ next to the filters asks
ShotGrid again for the show's sequences, shots and values (they're kept 10 minutes).

The browser never sends ShotGrid filters: it names a show and the values picked, and the
manager builds the filters from what it offered for that show, refusing anything else. It's
read only, with the manager's own ShotGrid script. `GET /api/v1/shotgrid/query/options?show=`
gives what a show offers; `POST /api/v1/shotgrid/query` gives the rows.

### ShotGrid right-click

Three ways to bring a Version or a Playlist from ShotGrid to the farm (the dashboard's
*From ShotGrid* dialog, at `/#shotgrid`, explains the first two and the menu).

**ShotGrid's right-click menu**, on the Versions and Playlists of the shows in
`deploy/shotgrid/menu.yaml`: a submission form, like the Nuke panel's, shaped by what a menu
can do.

```
right-click ▸ AI Farm Open ▸   every workflow with an image input
```

| Picked in ShotGrid | Opens |
|---|---|
| one Version | the **Submit** form, the workflow picked, the Version as its input |
| several Versions | **Batch Submit**, a row each |
| a Playlist | **Batch Submit**, a row per Version, in the playlist's order |

- *Publish when done* is ticked (the form's checkbox, Batch Submit's Publish column) for a
  workflow that publishes (`publish: false` in `menu.yaml` leaves it unticked). The dashboard's
  user is ShotGrid's login when none is entered yet. Nothing is sent until you submit.
- **Which workflows** is worked out from their manifests (`comfyfarm/shotgrid/menu.py`):
  those with an image input. `shotgrid: false` in a manifest leaves a workflow out (and out of
  the Automate tab), `shotgrid: {menu: false}` out of the menu alone (an Automate may run it,
  decision 0090), `shotgrid: {title: …}` names it in the menu.
- **Submit folders, off for now.** `menus: [open, submit, publish]` in `menu.yaml` adds
  *AI Farm Submit ▸* and *AI Farm Submit + Publish ▸*, for the workflows a Version alone
  can run (one required input taking frames, every other field optional: LTX 2.5 alpha
  generation; CHORD's manifest keeps it out with `shotgrid: {submit: false}`, as Versions are
  mostly plates and precomps, not UDIM tiles). One Version is then submitted at once with the
  workflow's defaults, as ShotGrid's `user_login` (else `anonymous`, not checked yet), and the
  tab shows the job (`#queue?job=<id>`); several open Batch Submit with `send=1`, which sends
  them once checked; when it can't submit, the tab says why with a link to the form. Only
  ShotGrid's own POST submits; with `auth.api_keys` set it opens the form. They're off while
  every click opens a new tab anyway: they'll come back when the manager has https and
  ShotGrid can show the result over its own page (its modal overlay).
- ShotGrid is on https and the farm on http, so Chrome warns that the form isn't secure
  (*Send anyway*), every time, until the manager has https (planned).

**The AI Farm button:** a bookmarklet. Drag it from the *From ShotGrid* dialog onto the
browser's bookmarks bar once; then click it on a ShotGrid page with a Version or a Playlist
open. It reads the page's address: a Version's or Playlist's own page (`/detail/Version/<id>`),
one open over a page (`#Version_<id>`), the Media Center (`type=Version&id=…`, or a playlist
in its tree). A page that only lists them (a Shots or Versions page) doesn't name one: open
it, or drag it instead. The farm opens in a tab of its own, reused by the next click: a
Version in the Submit form, a Playlist in Batch Submit.

**Drag and drop:** drag a Version's or Playlist's name (its link) from ShotGrid onto the
dashboard, anywhere but a field (a field takes it as text, as before).

#### Setting the menu up

`deploy/shotgrid/menu.yaml` says which shows have the menu (`raa: all`, or a list of
workflows for a show), `farm_url` (the manager's address as artists' browsers reach it),
`publish` (Open ticks Publish when done) and `menus` (the folders: `[open]`).
`GET /api/v1/shotgrid/menu` shows the menu the manager makes of it: the items, and why
each workflow is where it is.

ShotGrid's items (Action Menu Items) are made to match it by `tools/sg_ami.py`, run after
deploying the manager whenever a show or a workflow is added. It needs a ShotGrid connection
that may create them (not the manager's read-only script): the pipeline's own client
(`--pipeline`: `rdo_publish_pipeline`, in a rez environment that has it, or in Maya; the
file is standalone, standard library only, Python 3.7+), or an admin script. It only shows
what it would do until `--apply`:

```python
# Maya's Script Editor (Python)
import sys; sys.path.insert(0, "/mntx/raid/pdominik/comfyui-farm/tools")
import sg_ami
sg_ami.main(["--pipeline", "--farm", "http://wrk1125l.rodeofx.com:9090"])   # then with "--apply"
```

```bash
cd /mntx/raid/pdominik/comfyui-farm
rez env <the package with rdo_publish_pipeline> -- python tools/sg_ami.py --pipeline --farm http://wrk1125l.rodeofx.com:9090
# or an admin script (the key: SG_ADMIN_SCRIPT_KEY, or it asks)
export SG_ADMIN_SCRIPT_NAME=<the admin script's name>
PYTHONPATH=. $(cat run/python) tools/sg_ami.py --farm http://wrk1125l.rodeofx.com:9090
```

- It reads the farm's menu, then creates the items ShotGrid doesn't have, changes those that
  differ (title, folder, order, shows' projects), and deletes any other item posting to the
  farm (the first *Send to AI Farm* pair included). Run again, it changes nothing.
- It reads ActionMenuItem's fields first, and stops when the menu has problems (a show
  ShotGrid doesn't have, a workflow that isn't on the farm) or the site can't hold folders.
- `--remove --apply` deletes every item posting to the farm. `--pipeline-path <folder>`
  imports `rdo_publish_pipeline` from a folder instead of rez; with `--pipeline`, `--site`
  checks the client is on that site.
- An admin script's key is used for that run only: never written, never printed (not even
  in ShotGrid's error messages). With `--pipeline` no key passes through it at all.

#### The manager keeping it in step

With `shotgrid.menu_sync.enabled: true` in its `config.yaml`, the manager runs that sync
itself, so nobody has to after a change:

- **When:** 20 s after it starts, then every `check_minutes` (5) when the menu differs from
  the one it last synced (`menu.yaml` edited, a workflow added or changed), and every
  `every_hours` (24) anyway, which puts back an item changed by hand in ShotGrid.
  `POST /api/v1/shotgrid/menu/sync` runs it now.
- **How:** it can't make the items with its own read-only script, and the pipeline's client
  lives in the studio's rez environment, not in the farm's Python. So, as publishing runs
  dispatchGraph, it runs `shotgrid.menu_sync.command` in a clean login shell: the show's
  pipeline context, then rez by its full path (in a terminal `rez` is an alias, which a
  script's shell doesn't expand), then the tool with the menu it wrote to
  `<data>/shotgrid_menu.json` (`{tool}`, `{menu}`, `{farm}`, `{show}`: `menu_sync.show`, else
  `menu.yaml`'s first show, else the one the last good sync used):
  `source …/rdo_rez_launcher/current/env/set_context.sh raa && /rdo/software/rez/rez_installations/linux/rocky8/current/bin/rez/rez env rdo_publish_pipeline -- python tools/sg_ami.py --pipeline --menu-json <menu> --apply`
- **No shows in `menu.yaml`** (every line under `shows:` commented out) takes every
  AI Farm item off ShotGrid at the next sync (decision 0067). The pipeline's context still
  needs a show: `menu_sync.show`, else the one the last good sync used, which the manager
  keeps in `<data>/shotgrid_menu_sync.json`. Put the shows back to bring the menu back. To
  hide a few workflows rather than the whole menu, use `disabled_workflows` (*Turning a
  workflow off*).
- **When it doesn't:** a menu with problems, without a `farm_url`, or with no items while
  it names shows (the workflows didn't load) isn't synced. A failed run is tried again at
  the next check. `GET /api/v1/shotgrid/menu`'s `sync` says how the last one went (when,
  why, created / changed / deleted, the tool's output), and the manager's log too.

To try it by hand on the manager, as the manager runs it (a clean login shell; without
`--apply` it changes nothing; it takes a few seconds to resolve):

```bash
env -i HOME=$HOME USER=$USER LOGNAME=$USER /bin/bash -lc \
  "source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh raa && /rdo/software/rez/rez_installations/linux/rocky8/current/bin/rez/rez env rdo_publish_pipeline -- python /mntx/raid/pdominik/comfyui-farm/tools/sg_ami.py --pipeline --farm http://wrk1125l.rodeofx.com:9090"
```

When that shows the menu ("… as they are"), switch it on and restart the manager. If the
studio's rez moves (another OS, another path), change `menu_sync.command` to what works.

### Automates

The dashboard's **Automate** tab makes a Daiquiri Automate that runs a farm workflow on a
Version when it changes status: a SAM3 mask of every new roto precomp of two sequences, say
(decisions 0084, 0085). It is off until `shotgrid.automate.enabled: true` in the manager's
`config.yaml`, and needs the ShotGrid lookups. It writes to ShotGrid only with
`shotgrid.automate.publish: true` too (see *Publishing them* below); until then it builds the
Automate and tries it, and its options can be copied into ShotGrid by hand.

The form is four numbered steps, each in a box of its own with what it comes to so far beside
its title (decision 0202).

1. **Show and trigger:** the show, the statuses the Version flips to (Approved ticked), its
   steps (search them; Roto, Compositing…), its publish type (`plate`, `precomp`,
   `render.comp`, or type one), Daiquiri's context type and publish-flow tokens, and the whole
   show or some sequences (listed from the show's shots in ShotGrid, with how many). Each
   picked sequence takes all its shots, new ones too, or *Pick shots*: only the shots clicked
   (search them), and none added later. *Select all* picks every shot, or every one the search
   finds, to click the few to leave out; *Invert* swaps the picked and the rest (decision 0212).
   The context is written for you: `hm152_` for a whole sequence, `hm151_1290$` for a picked shot.
2. **Workflow:** picked as on Submit, among those a status flip can run: any that takes an input,
   images or a file. That includes the outside providers' (fal.ai, Griptape Cloud) (decision 0090):
   the builder then warns what each match spends and the show's cap, and Try says what one Version
   costs. The others are listed with why not (no input; textures; `shotgrid: false`; the policy).
   Then each of its inputs (decision 0300), with the Submit form's rows (decision 0299):
   - **The Version that fired**, on an input that takes images (a daily is one image sequence): its
     frames, or on an input of one image the Frame picked (First, Middle, Last or a number). The
     main input starts as it, as every Automate was before. Not on geometry or a cache: one
     animation daily holds several instances.
   - **A placeholder**, on the **Current** context, the shot of the Version that fired: looked up
     each time it fires, on that shot, so one Automate works on every shot. Its menus list a shot
     it fires on (the first picked), and its Version is Latest or Latest approved (a number would
     be the same on every shot). Or on a **Custom** context, a show and an asset, a sequence or a
     shot: the same publish for every Version. Geometry and caches start as a Current placeholder.
     The other shots of a sequence or a show publish what the listed one doesn't, so here the
     Type and each token are typed or picked (decision 0332): each token is a field that takes
     what you type, with the listed shot's values under it, and *Another type* names a type that
     shot hasn't published, from every type the pipeline has a flow for. What is typed is
     checked against nothing when the Automate is saved; Try on a Version says what it reads on
     that shot. Only a mandatory token left empty, or a token that isn't one word (letters,
     digits, `_` and `-`, no dot), stops the save.
   - **A path**: the same file on every shot.

   The outputs always go to the shot of the Version that fired, whatever the inputs are. Then its
   settings, *Publish the result* (step, template, description, as on Submit) and *Dry run* (the
   farm checks the job and queues nothing).

   In a show the farm's own publish graph publishes to (decision 0323) *Publish the result* has that
   graph's fields in place of the Nuke template, as Batch Submit has them: the **outputs** on one line,
   with *Choose…* to leave one out or give it a name of your own, and **Dispatch template**, off until
   ticked, the published Nuke or Houdini template dispatched after the publish of each job it queues.
   Its Step and Variant menus are asked for a shot it fires on (the first picked) and list only the
   templates published on the project or the facility, which every shot it fires on can reach; a shot
   that has a template of that name of its own uses its own. Where there is none, type them. The
   publish sends no daily, so its step may be a trigger step; a Nuke template of a trigger step is
   refused unless *No daily* is ticked behind *More…*, since the daily it sends could fire the
   Automate again, and a Houdini template of one is warned about.
3. **Try it on a Version:** a Version link or id. The farm says whether the Automate would fire
   for it, for what it can read (the step, the shot; the publish type is Daiquiri's to check),
   and does the dry run of the job the graph would ask for, with each input as it would read it
   on that Version (a placeholder looked up on its shot, with the manager's `publish.lookup`).
   Nothing is queued.
4. **Name and publish:** the name (`AI Farm - <workflow> - <prompt>` unless changed, one per
   show) and a description. *Publish* creates it in ShotGrid as **Approved**, with you as its job
   owner: Daiquiri runs it from the next flip. After that, or when it was opened with *Edit*,
   the button is *Save changes* (*Make a new one instead* starts a new one from the form).

Beside the form: how it will run, from ShotGrid to the result, its fields as ShotGrid will hold
them, and the command Daiquiri will run, with *Copy*. The form is kept in that browser.

**Options nobody types.** Daiquiri runs
`dispatchGraph <graph> --step … --description "<notice>" --versionId … --sgEventId … <options>`
in a shell, the options pasted in as they are. So the farm writes them
(`comfyfarm/shotgrid/automate.py`, `graph_options()`), and anything else that writes options for
the farm's graph uses the same function:

```
--workflow sam3_mask --params "{'prompt': 'people'}" --publish --publishParams "{'step': 'roto'}" --dryRun
--workflow nedo_cloth --params "{'body': 'publish: type=deformedGeometry.usd name=anim.char01.body.A.hi
  version=approved', 'garment': 'publish: project=bri3 asset=prpLanterns type=geometry.usd
  name=model.main.cloth.A.hi version=latest'}" --inputParam none
--workflow sam3_mask --params "{'prompt': 'people'}" --publish --publishParams "{'step': 'roto', 'outputs':
  {'frames': {'tokens': {'name': 'mask'}}}, 'dispatch_template': {'graph': 'nuke', 'step': 'comp', 'variant':
  'Main'}}"
```

Each input is in `--params` (decision 0300): `fired` (or `fired middle`, an input of one image) for the
Version that fired, `publish: …` with no `project=` for a placeholder on the Current context, with
`project=` for a Custom one, anything else a path. The main input left as the Version that fired, when it
is named `input`, writes nothing, as before; when no input is `input` the farm writes `--inputParam none`,
so the graph feeds the Version only to those that say `fired`.

Only the settings that differ from the workflow's defaults are written. A prompt, name or
description with `` " ' $ ` \ ; | & < > { } ``, a line break or a tab, or a letter outside plain
ASCII (é: the graph runs Python 2.7 on some shows), is refused with what to change. An
Automate that would publish to a step it fires on is refused: it would fire on its own result.

Of a publish by the farm's own graph (decision 0323) `--publishParams` holds two dicts besides, each
only when the form asks something: `outputs` (`{'depth': False, 'frames': {'tokens': {'name': 'mask'}}}`:
an output left out, or its own name tokens) and `dispatch_template` (its `graph`, `step` and `variant`,
then only what was set: `options`, `frame_range`, `description`, `latest_workfile`, `disable_daily`,
`chunk_size`, `render_node`). The manager checks both as it checks a job's (the output exists, the
template's words, Dispatch template switched on) before it writes them, and every text in them by the same
rule as a prompt, said by where it is (*Dispatch template's option hdri has ;*). What only an entity can
say, whether the shot has that template and which options the template published, is asked of the pipeline
when a job it queued is done and about to be published: a job whose shot doesn't have the template is not
published, and its publish says why in the Queue. *Try it on a Version* checks the rest on one shot.

In `config.yaml` (`shotgrid.automate`): `graph` (the Automate's process, the farm's graph in
the bank folder), `publish_types` (offered first), `statuses` (ticked on a new one) and
`step_field` (the Version's step, for Try). The farm's graph, `comfyfarm_trigger` (in use
since 8 November; its source is `graphs/comfyfarm_trigger/`, copied to the bank folder), takes
these options: it queues `--workflow` on the Version (its `input`, or the param `--inputParam`
names) with `--params` over the defaults, named `daiquiri <Version> <workflow>`, and asks for the
result to be published with `--publishParams` when the job is done (its `outputs` and
`dispatch_template` passed to the farm as they are, decision 0323; a copy of the graph from before that
decision refuses them, *publishParams has outputs*, so copy the folder to the bank before an Automate
asks for either); `--dryRun` only plans it. It
reads each of the workflow's inputs that says `fired` or `publish:` (decision 0300): the Version's
link, with its frame word after it, or the publish looked up with the studio pipeline on the
Version's shot (Current) or its own context (Custom), by its own copy of the farm's lookup
(`resources/comfyfarm_resolver.py`, written by `build.py`, decision 0292: copy the whole folder to
the bank). It tells the farm to put the outputs on the Version's shot (`outputs_at`).

**Published** (the switch beside the title): every Daiquiri Automate whose process is the farm's
graph, on every show, read with the manager's own script. Each with what it runs, when it fires,
its owner and status, and:

- *Edit* opens it in New; *Save changes* writes them to the same Automate.
- *Copy to…* a show opens it in New as a new Automate for that show, its sequences to pick
  again (they belong to a show); on its own show, its name gets "(copy)".
- *Hold* (Daiquiri skips it) and *Approve*; *Delete* (click twice; ShotGrid keeps it in its
  trash).

Edit, Hold, Approve and Delete are for its job owner, the logins in `shotgrid.automate.admins`
and the farm's admins (`auth.admins`). One whose options weren't written by the farm is listed
but can't be edited here.

#### Publishing them

The manager's ShotGrid script is read only, so, as for the right-click menu, the manager runs
`tools/sg_daiquiri.py` with the pipeline's ShotGrid client, in a clean login shell: the show's
pipeline context, then rez by its full path (`shotgrid.automate.command`). It writes what to do
to a JSON file in its data folder (`automates/`), deleted afterwards. The tool only touches
Automates that run the farm's graph, and checks again what the form checked (the options, the
name, the show, the status, a name already taken on the show); it prints what it did, then
`RESULT: {…}` for the manager. With `publish: true` set:

- `hold_status` (`hld`) is what Hold sets: if the site has no such status for Daiquiri's
  Automates, Hold says which it has; set the right one.
- `admins`: logins that may change anyone's farm Automate.
- `timeout` (300 s), `shell`, `command`: as `menu_sync`'s.

To try the tool by hand on the manager without changing anything (no `--apply`), with a request
the manager would write:

```bash
cat > /tmp/request.json <<'JSON'
{"action": "status", "graph": "/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger", "id": 123, "status": "hld"}
JSON
env -i HOME=$HOME USER=$USER LOGNAME=$USER /bin/bash -lc \
  "source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh raa && /rdo/software/rez/rez_installations/linux/rocky8/current/bin/rez/rez env rdo_publish_pipeline -- python /mntx/raid/pdominik/comfyui-farm/tools/sg_daiquiri.py --pipeline --request /tmp/request.json"
```

## Adding or updating a workflow

1. In ComfyUI: **Workflow → Export (API)**. Save it as `workflows/<name>/workflow_api.json`.
   Blank out show-specific paths. The gateway fills those per job, and this keeps show
   codes out of git.
2. Write `workflows/<name>/process.yaml` (copy one of the farm's, e.g. `ltx25_alpha_gen`; see below),
   with its `task:` (see *Menus: providers and tasks*). A `manifest.yaml` still loads.
3. `python -m comfyfarm check`, then restart the gateway. The check reads both halves of the
   definition. The manager itself checks only the head; each agent checks the wiring of its
   copy and tells the manager, which disables a workflow any agent finds broken.

Paths left in the export from your last ComfyUI session are harmless: the gateway
overwrites the input, output and save-path nodes on every job.

Re-exporting can renumber nodes. Because every manifest target names its node class,
a renumbered workflow fails the check with a clear message. It can't silently write
a value into the wrong node.

### Workflow pictures

A definition's folder may hold a picture, `thumbnail.webp` (or `.png`, `.jpg`): the dashboard
shows it beside the picked workflow on Submit, Batch and Automate and in the workflow search
(decision 0079), and so do the Nuke and Houdini panels (as a PNG where the DCC's Qt can't read
WebP: `?format=png`, decision 0253). A square
of about 350 px, an animated webp if you like, as ComfyUI's own templates have. It isn't part
of what runs: it is left out of a process definition's fingerprint, and changing it never
stops a machine from running the workflow. The pictures that came from ComfyUI's templates
(Comfy-Org/workflow_templates, MIT) are listed with their licence in
`workflows/THUMBNAILS.md`.

### Workflows ported from ComfyUI's templates

155 definitions are ported from ComfyUI's own templates (Comfy-Org/workflow_templates, decision 0204):
text to image, image edit, image and text to video, depth, normals and pose maps, upscalers (a new task,
*Upscale and retime*) and more. Each `process.yaml` says which template and commit it came from.

- They are in artists' menus and, where they take an image, in ShotGrid's right-click menu (decision 0259). They
  were checked against ComfyUI 0.46.4's validation and `comfyfarm check` and most have not yet run on a farm GPU,
  so a first job of one may fail; say so to the farm's team. Until 6 December 2026 they were hidden (0204).
- Each lists its models with their licences. Most licences aren't on production's allow list, so those
  workflows run on rnd only until the licence is reviewed and added to `policy.yaml`.
- Their knobs are few: the prompt, a seed, the size or the clip's length, and where it matters the one
  setting that defines the workflow. Everything else is as the template sets it.
- To port a newer template, follow the same steps (decision 0204): export it from ComfyUI's frontend at the
  farm's pinned version, swap in the farm's load and save nodes, name the models with their network
  sub-folder, expose the knobs as `INPUT <Name>` primitives, and run `python -m comfyfarm check`.

### process.yaml

The farm's workflows are written as `process.yaml`; the older `manifest.yaml` still loads
(never both in one folder). A process.yaml says the same things in two halves: a head any kind of job shares, with what
the workflow takes and writes, and a `runner:` block with which ComfyUI node does each
thing. `docs/decisions/0015-process-yaml.md` and `0019-the-head-says-what-a-definition-writes.md`
have the why.

```yaml
id: wan22_i2i
label: WAN 2.2 image to image
task: image-edit              # in the menus: Provider > Task > Workflow
requires: {vram_gb: 24}
class: interactive            # or batch: a process definition's long job (see Batch jobs)
targets: [pool]               # and/or tractor
limits: {max_minutes: 30}
models:
  - {file: wan2.2_i2v_low_noise_14B.safetensors, licence: apache-2.0}
params:
  input: {type: input, takes: image, label: Image, required: true}
  prompt: {type: string, label: Prompt}        # type, label, default, min/max, choices
writes:
  frames: {ext: png}          # it writes a frame sequence of this type
  preview: true               # the farm makes a preview movie (false: none; own: the graph makes one)
runner:
  type: comfyui
  template: workflow_api.json
  params:
    input:
      loader: {node: "254", class: ComfyFarmLoadImage}
    prompt:                                    # the nodes it drives
      targets: [{node: "6", input: text, class: CLIPTextEncode}]
  outputs:
    frames: {node: "256", class: ComfyFarmSaveImage, path_input: output_path, prefix_input: filename_prefix}
```

Other kinds of output take the generic route (decision 0036): `writes.file: {ext: txt}`, with
the node that writes the files in `runner.outputs.file: {node: "12", prefix_input:
filename_prefix}`. The node gets the job's prefix, and the agent fetches the files ComfyUI
lists for it and names them after the job, as for a process (see *Process runner*). With
`path_input` the node also gets the job's folder and writes there itself, as the frames' node
does; the agent then takes the files in that folder that start with the prefix, and nothing
stays in ComfyUI's output folder. Geometry is written that way: see *Geometry outputs*.

A texture workflow says `writes.textures` instead of `writes.frames`: `name`, `dir`, `ext`,
`batch`, and `maps` with each map's `channel`, `name`, `colorspace`, `color` and `bits`.
Its `runner.textures` has `path_input`, `prefix_input` and `maps` keyed by channel, each
with the `node` and `class` that saves it. An input whose loader reads every file in its
folder (VHS Load Images Path) says `own_folder: true` in the head (in a manifest, on the
input param).

Each half needs the other (frames in `writes` and their node in `runner.outputs`), and a
key in the wrong half is refused with a message saying where it goes.

`class`, `targets`, `limits`, `models`, `eval` and `version` are optional. They are checked
when the workflow loads. `models` (every weights file the workflow loads, with its licence)
is what the farm's policy checks licences against (see *Policy*; `models: []` for none). A
process's entry may say `at`, where the file is in the farm's weights folder,
`<share.dir>/weights` (decision 0283): `{file: nedo_2026_12_05.pt, licence: ..., at:
nedo/2026_12_05/nedo_2026_12_05.pt}`. The manager finds it there when a job is planned (and
refuses the job if it isn't), and job.json's `weights` gives the run its path on the machine,
by file. The artist never types it.
`eval` is the definition's reference job (see *Evals*). `class: batch` makes a process
definition's jobs batch jobs (see *Batch jobs*). `limits: {max_minutes: 30}` is a run's time
limit: a process's (see *Process runner*) and a ComfyUI run's (see *A run's limits in
ComfyUI*). `targets` is not used yet.
`python tools/manifest_to_process.py workflows/<name>` prints a manifest as a process.yaml
(`--write` saves it; comments are not carried over, and you remove the manifest yourself). A
converted workflow keeps its fingerprint until a head field is added, so machines on the old
and the new file still agree.

#### Menus: providers and tasks

Every menu reads Provider > Task > Workflow, for example ComfyUI Local > Masking > SAM3
(decision 0054). Four optional fields place a definition there:

```yaml
task: masking                 # a task in workflows/tasks.yaml
provider: comfyui-local       # only when it isn't its runner type's usual one
family: sam3-matte            # the same model on several providers (their prices are compared)
hidden: true                  # kept out of artists' menus (gpu_test); the dashboard and CLI still run it
```

- **Providers** are files in `providers/`, one each, named like the provider:
  - `label` (its name in the menus), `runner` (the runner type its definitions have) and
    `target` (where its jobs go);
  - `offsite` (its jobs send material outside Rodeo) and `order` (smallest first);
  - an optional `description`.

  Today there are `comfyui-local` (every `runner.type: comfyui` definition's),
  `python-local` (every `runner.type: process` one's) and `fal` (fal.ai, below).
- **Tasks** are `workflows/tasks.yaml`, in menu order: Masking, Video, Image create, Image edit,
  Image upscale, Textures, Upscale and retime, Utility, Geometry, Simulation, Motion and Tests. An image workflow that takes an
  image is under Image edit, one that makes it from a prompt alone under Image create, and one that
  makes a still sharper or larger under Image upscale (decision 0259).
- **Checks.** An unknown task or provider, or a provider whose runner type isn't the
  definition's, turns the definition off with the reason. A definition with no task still
  loads.
- **Not in the fingerprint.** These fields don't change what runs, so moving a workflow to
  another task never makes a machine refuse a job.
- **`python -m comfyfarm check`** checks the providers' and tasks' files and says where
  each workflow shows ("in the menus under ComfyUI Local > Masking").
- **`GET /api/v1/catalog?show=bri3`** is the tree every client draws its menus from:
  providers in their order, their tasks in tasks.yaml's order, workflows by label.
  - A provider or task with nothing in it isn't listed. A workflow with no task is under
    Other.
  - A workflow the show's policy refuses stays listed, with `allowed: false`, the reason
    and the rule, so a menu can say why.
  - Hidden ones are left out unless `hidden=true` (the dashboard).
  - Each workflow also says `production: true` or `false`, with `production_reason`: whether
    the policy's licence rules let a production show (any show they don't leave out, such as
    `rnd`) use it (decision 0267). On a production show the Nuke and Houdini panels and
    right-click menus list only the `true` ones; on a show the licence rules leave out (`rnd`),
    they list everything those rules allow there (decision 0270). `policy.yaml` alone decides:
    there is no per-machine setting. The dashboard lists all.
  - `python comfyfarm_client.py catalog show=bri3` prints it the way the menus read.

#### API definitions and the gateway

A job can also run at an outside provider, fal.ai first, through the gateway: an agent on
the manager's machine with lanes instead of GPUs (decision 0055). An API definition is a
process.yaml with `runner: {type: api}`:

```yaml
id: nano_banana2_edit_fal
task: image-edit
provider: fal                 # an API definition names its provider
models: [{file: fal-ai/nano-banana-2/edit, licence: google-via-fal}]   # the model it uses there
cost: {unit: image, price: 0.08, by: {param: resolution, factors: {"1K": 1, "2K": 1.5}}}
params:
  input: {type: input, takes: image, required: true, primary: true}
  prompt: {type: text, required: true}
  output_path: {type: output_folder}
writes: {frames: {ext: png}}
runner:
  type: api
  endpoint: fal-ai/nano-banana-2/edit
  upload: {input: image_urls}   # inputs: uploaded, their URLs sent in this field
  send: {prompt: prompt}        # other params: sent as this field
  fixed: {num_images: 1}        # sent as they are; no artist sets them
```

- **Its jobs go to the gateway only** (`targets: [gateway]`, the default for an API
  definition). They take a lane of their provider and never wait behind GPU jobs; a
  gateway takes nothing else.
- **An API provider's file** also has `adapter` (the gateway's code that speaks to it),
  `lanes` (its jobs at once on a gateway) and `keys` (the names of the keys the gateway's
  file holds, never the keys). `providers/fal.yaml`: fal.ai, off-site, 2 lanes.
- **Off until switched on.** An outside provider's workflows show in the menus and can be
  submitted only when the manager's config.yaml lists it:

  ```yaml
  providers:
    enabled: [fal]
  ```

  Until then the menus leave them out and a submit is refused, saying so. The farm's own
  GPUs (ComfyUI Local, Python Local) are always on.
- **Then only for the shows the policy allows** (*Policy*, *Outside providers*): none
  until a rule in `policy.yaml` allows it, and none with policy off.
- **What is sent.** The fixed fields, each `send` param under its field, and each `upload`
  field: the URLs of its inputs, in the params' order. fal.ai names a field that takes
  several URLs `..._urls` (a list is sent) and one that takes one `..._url`. An empty param
  or input isn't sent, so the provider uses its default. A choice param can send something
  other than its text (decision 0069): `runner.values` gives what each of its choices sends,
  for every choice, such as an image size's width and height:

  ```yaml
  send: {size: image_size}
  values:
    size:
      "2048 x 1152 (16:9)": {width: 2048, height: 1152}
      "2048 x 2048 (1:1)": {width: 2048, height: 2048}
  ```

  `workflows/nano_banana2_edit_fal`
  is the first: the input and an optional reference, prompt, resolution and aspect ratio;
  one PNG, and no web or image search, fixed. `nano_banana_pro_edit_fal` is the same with
  Nano Banana Pro, at $0.15 an image, twice that at 4K (see *More fal.ai models*).
- **Images from a prompt** (decision 0068). `nano_banana2_fal` and `nano_banana_pro_fal`
  make an image from a prompt alone (fal.ai > Image create > Nano Banana 2, Nano Banana Pro); see
  *Jobs with no input image*. `birefnet_v2_fal` cuts one image's subject out of its
  background, or gives its matte (fal.ai > Masking > BiRefNet background removal), for
  $0.000575 a compute second. `flux2_pro_fal` is FLUX.2 [pro] from a prompt, at six sizes
  up to 2048 x 2048 (fal.ai > Image create > FLUX 2 Pro), by the megapixel. By the token (decision
  0071): `gpt_image2_fal` and `gpt_image2_edit_fal`, OpenAI's GPT Image 2 from a prompt and
  as an edit with an optional mask, at sizes up to 3840 x 2160; `nano_banana2_1_fal`, Nano
  Banana 2.1 from a prompt, about half Nano Banana 2's price.
- **Videos** (decisions 0073, 0074). A video model's definition writes its video's frames,
  for Nuke:

  ```yaml
  writes: {frames: {ext: png, video: true}}
  ```

  The gateway downloads fal.ai's video (`{"video": {"url": ...}}`) into the run's folder,
  checks it is an MP4, and writes every frame of it with ffmpeg as an 8-bit PNG; the frames
  handler renames them for the shot, numbered on from the start frame (from 1001 with no
  input), as many as the video has, and makes its preview movie. The video itself stays in
  the gateway's run folder. A definition can keep the video as it is instead, `writes: {movie:
  {ext: mp4}}`: one MP4 named after the job, played by the dashboard. An API definition writes
  frames or a movie, one of them. A model that returns a ZIP of frames instead (Griptape's LTX HDR) says
  `writes: {frames: {ext: exr, archive: zip}}` (decision 0220): the gateway unpacks the ZIP's EXRs, in the order
  of their names and under names of its own, and the frames handler numbers them on from the first input frame
  as it does a video's. `kling3_pro_i2v_fal` is Kling 3.0 Pro from a start frame, an
  optional end frame and a prompt, 3 to 15 seconds, no soundtrack (fal.ai > Video > Kling 3.0
  Pro (start frame to video)); `kling3_pro_t2v_fal` the same from a prompt alone, at 16:9, 9:16
  or 1:1. fal.ai's pricing API says $0.14 a second for both, its page $0.112 with no
  soundtrack: a job is held at $0.14 and billed at $0.112. `wan3_i2v_fal` and `wan3_t2v_fal`:
  Alibaba's Wan 3.0, 2 to 30 seconds at 480p, 720p or 1080p, $0.05, $0.10 or $0.20 a second
  (`cost.by` the resolution). `seedance2_i2v_fal` and `seedance2_t2v_fal`: ByteDance's Seedance
  2.0, 4 to 15 seconds at 480p to 4K. fal.ai bills it by the token and its pricing API doesn't
  price it, so its estimate is its reviewed price (`provider_price: false`): $0.31 a second at
  720p, a factor for each size, rounded up from fal.ai's token formula; "auto" seconds, which
  nothing could price beforehand, aren't offered. A pricing call fal.ai refuses (404) is asked
  again one endpoint at a time, so one it doesn't price keeps no other price away.
- **Video inputs** (decision 0077). An API definition's primary input can take a clip, which
  goes to the provider as one MP4:

  ```yaml
  input: {type: input, takes: video, label: Clip, required: true, primary: true,
          seconds: {min: 3, max: 15}}
  ...
  cost: {unit: second, price: 0.168, quantity: {input: seconds}}
  ```

  The input is a sequence or a movie, 2 frames or more (a still is refused). The manager works
  out its frame rate (a movie's own, else `preview.fps`, 24) and its seconds, refuses a clip
  outside `seconds`, and holds the job by them (`quantity: {input: seconds}`). The agent
  prepares its frames as for any input (EXRs through the shot's OCIO look, a movie's range
  extracted, plates over `work_resolution` scaled down); the gateway then encodes them with
  ffmpeg into `<param>.mp4` in the run's folder (H.264, CRF 12, BT.709, no sound, each side made
  even) and uploads that one file to a `..._url` field. `kling_o3_pro_edit_fal` is the first:
  Kling O3 Pro's video edit, a clip of 3 to 15 seconds, a prompt and an optional reference image,
  $0.168 a second of the clip, its result as frames numbered on from the clip's first frame
  (fal.ai > Video > Kling O3 Pro (video edit)). `comfyfarm fal draft` drafts a `video_url` field
  as such an input. `seedvr_upscale_image_fal` and `seedvr_upscale_video_fal` (decision 0222) are
  SeedVR2's upscale of an image and of a clip, each side 1.5, 2, 3 or 4 times as long (fal.ai >
  Image / Video): fal.ai bills them by the megapixel of the result, so the image one is held at 50
  megapixels, the most a job can be, and the video one by the second of the clip, at a reviewed
  price and the square of the factor (`provider_price: false`).
- **What it costs** (decision 0059). An API definition has a `cost` block, from its
  provider's page for the model, reviewed like the rest of the definition:
  - `unit`: the provider's billing unit (image);
  - `price`: one unit's price in US dollars when it was reviewed;
  - `quantity`: how many units a job is, a number or `{param: <a param>}`, a number param or
    a choice of numbers (a video's seconds, which fal.ai offers as "5", "10"; decision 0073),
    1 if left out. A provider that bills by the compute second can't say
    beforehand how many a job takes, so the definition holds more than one takes (BiRefNet:
    20), and the provider's bill says what it was. By the megapixel, a size's factor is its
    megapixels, rounded up (FLUX 2 Pro: 3 at 2048 x 1152), each at the full price, though
    fal.ai charges those after the first at half: the estimate is never under the bill;
  - `by`: a choice param and a factor for each of its choices (Nano Banana 2: 0.75× at
    0.5K, 1.5× at 2K, 2× at 4K);
  - `provider_price: false` (decision 0071) for a model billed by the token, which fal.ai's
    pricing API prices at "$1 a unit": that prices no job, so the estimate is the reviewed
    price, worked out from the model's page (GPT Image 2: $0.22 an image at high quality and
    1024 x 1024, by size), never under what is charged. The bill settles it.

  The gateway reads each provider's prices every `gateway.prices_hours` (a day), from its
  pricing API, and sends them with what it can run. When a job is planned, the manager
  estimates it from that day's price, or from the reviewed one until the gateway has read
  it. The estimate shows in the preview as `Cost` and is kept with the job
  (`info.cost`).
  - A price that moved more than 10% from the reviewed one is used, and noted.
  - A price in another unit or another currency than US dollars is refused, never
    converted: the definition needs reviewing. A unit is the same whatever its case, its
    plural, or the spaces, hyphens or underscores between its words: fal.ai's pricing says
    `images` where the definition says `image`, and `compute seconds` for `compute-second`.
  - The price isn't in the definition's fingerprint, so a review needs no gateway update.
  - The job is checked against its show's cap and held against it when it is queued
    (*Budgets*, under *Policy*).
- **Its model, listed.** An off-site definition lists the model it uses there and its
  licence under `models:`, so licence rules see it.

#### The gateway

The gateway is an agent with `gateway.enabled` in its config (`gateway.example.yaml`),
run beside the GPU agent on the manager's machine (decisions 0056, 0057). It has the API
runner alone: no ComfyUI and no GPU, and it says its lanes when it checks in. The
Machines page shows its lanes where a GPU machine shows its GPU (`gateway · fal ×2`).
Rollouts, ComfyUI syncs and the Runner environments panel leave it out.

On the manager's machine, from the checkout:

```bash
cp gateway.example.yaml gateway.yaml            # then edit: manager; paths and convert.tools as in agent.yaml
mkdir -p ~/.comfyfarm
(umask 077 && read -rs KEY && printf '%s\n' "$KEY" > ~/.comfyfarm/fal_requests.key)   # paste the key, then Enter
(umask 077 && read -rs KEY && printf '%s\n' "$KEY" > ~/.comfyfarm/fal_billing.key)    # the billing key, for the bill
deploy/linux/farmctl.sh start mock_fal          # fal.ai's stand-in, while live is off
deploy/linux/farmctl.sh check gateway           # its providers, keys and definitions; never a key
deploy/linux/farmctl.sh start gateway           # or install_cron.sh gateway: kept running
```

`read -rs` keeps the key off the screen and out of the shell's history, and the umask makes
the file readable by this account alone. For the stand-in, any made-up word is the key.
`farmctl.sh stop|restart|status|log gateway` (and `mock_fal`) work as for the manager. The
gateway reads its keys when it starts: restart it after changing them.

- **Keys.** Each in a file of its own, readable by its account alone (a file others can
  read is refused), named in `gateway.yaml` under `providers.<name>.keys`; `~` is the
  account's home. The file holds the key alone, as plain text: a byte-order mark some
  editors put first is dropped, and any other character a key can't have is refused,
  saying so. The gateway reads them when it starts and sends them to the provider only:
  they are in no log, job, event, run folder or output (`tests/test_api_runner.py` and
  `tests/test_e2e_gateway.py` check). git ignores `gateway.yaml` and `*.key`.
  fal.ai takes two: `requests` sends the jobs, and `billing` (a key with fal.ai's BILLING
  permissions) reads its bill and balance for the ledger (*Budgets*). Without a billing key
  the jobs still run; `farmctl.sh check gateway` says the bill can't be read.
- **Each job:** its inputs are converted as for any job (an EXR to PNG), uploaded, and the
  job is sent once. What is sent is in the run folder (`gateway.runs_dir/<attempt>`) before
  it goes, and the request's id as soon as fal.ai gives it. Its status is asked every
  `poll_seconds`; what it made is downloaded into the output folder at once and renamed
  like any job's frames. Its time limit is `limits.max_minutes` (or
  `gateway.default_minutes`), the provider's queue included: then it is cancelled there.
- **Never paid for twice.** A job is sent again only when it certainly never left (no
  connection, or the provider said it was too busy). If the gateway lost the answer, or
  stopped while sending, the job fails, saying to look in the provider's request history.
  After a restart the gateway follows its jobs again from their run folders.
- **What fal.ai keeps.** Uploads and results are kept `media_seconds` (an hour unless
  `gateway.yaml` says), asked for with each upload and job. Each job is sent with
  `X-Fal-Store-IO: 0`, so its inputs and outputs aren't kept in the account's request
  history (fal.ai keeps them 90 days otherwise), unless `keep_payloads: true`. Nano Banana 2
  edit asks for `sync_mode`: its result comes back in fal.ai's answer, never as a file on
  fal.ai's CDN.
- **Only the reviewed endpoint.** Each job is sent with `x-app-fal-disable-fallback`, so
  fal.ai never runs it on another endpoint it thinks equivalent: what runs is what the
  definition's review priced.
- **fal.ai itself only when `live`.** With `live: true` for fal in `gateway.yaml` (and its
  `url` empty) the gateway sends jobs to fal.ai, which charges the account for each one
  (decision 0062). The key goes to fal.ai's queue, REST and API hosts only, the upload token
  to its CDN, and results are downloaded from its CDN alone, over https.
  `farmctl.sh check gateway` then asks fal.ai two questions it answers for free (its prices
  with the requests key, the balance with the billing key) and says whether each key works.
  Never a job.
- **Otherwise a stand-in.** Without `live` the gateway sends jobs only to a stand-in on its
  own machine, `tools/mock_fal.py`, which takes no money and sends nothing out:

  ```bash
  deploy/linux/farmctl.sh start mock_fal        # python tools/mock_fal.py --gateway gateway.yaml
  ```

  It answers where `gateway.yaml` sends fal.ai's jobs (`providers.fal.url`, e.g.
  `http://127.0.0.1:8189`) and takes the keys in its `keys` files. Its bill charges $0 for
  each job, since it takes no money; `python tools/mock_fal.py --gateway gateway.yaml --bill`
  charges each at fal.ai's price instead, to see the ledger match a bill. Any other
  address is refused unless `live`. In the
  prompt, `MOCK_FAIL` makes its model fail, `MOCK_POLICY` its content check refuse it and
  `MOCK_SLOW` it run a minute.

#### Jobs with no input image

A definition with no input (`type: input`), such as a model that makes an image from a prompt,
has nothing to name its job's outputs or say its show (decision 0068). Its Output folder does:

- **It is required** (`required: true` on the `output_folder` param; the farm refuses the
  definition without it). The Nuke node has no input arrow, and its Output folder knob is
  marked `*`.
- **The show, sequence and shot** come from where the folder sits on show storage, read with
  `paths.context_patterns` as an input's path is: `/rdo/shows/rnd/_project_ref/...` is the
  rnd show, `/rdo/shows/raa/bpash/1545/movhistory/...` the shot bpash_1545. The show is what
  the policy's rules and a paid job's cap see. A folder in no show is refused, saying so.
- **Names:** `<shot>.<tag>_vNNN.1001.png` (the show's name when the folder has no shot),
  numbered from 1001, the studio's first frame (`convert.movie.default_start`). Each run takes
  the next free version. In a shot's folder the frames go into a folder named after the
  shot, as `output_dir` says; a folder with no shot holds them itself.
- Not in ShotGrid's right-click menu, which starts from a Version: `shotgrid: {menu: false}` (an Automate
  may still run it, decision 0090).

#### Inputs that are not images

A process can take geometry, a cache, a camera or any other file (decisions 0263, 0264). The
input says what it takes, and the farm checks the file and gives the run its path. The process
reads the file as it is, unless the input says `adapt: {to: arrays}`: then the farm reads it
too, and the run gets arrays (see *Geometry the farm reads into arrays*).

```yaml
params:
  garment: {type: input, takes: geometry, label: Garment, required: true, primary: true,
            accepts: [usd, obj]}
  body:    {type: input, takes: cache, label: Body, required: true, max_gb: 8}
  camera:  {type: input, takes: camera, label: Camera}
  weights: {type: input, takes: file, accepts: [npz], label: Weights}
```

| `takes` | What | Extensions, unless `accepts:` narrows them |
|---|---|---|
| `geometry` | one file: a mesh or points | usd, usda, usdc, obj, ply, glb |
| `cache` | geometry over frames: one file, or one file a frame (`body.%04d.obj 1001-1100`) | usd, usda, usdc, obj, ply |
| `camera` | one file | usd, usda, usdc |
| `file` | anything else | none: `accepts:` lists them, e.g. `[npz]` |

- **What the artist types** is a path on show storage. A cache written one file a frame is its
  pattern and frames, as an image sequence is; the pattern alone means every frame in the folder,
  and a missing frame is refused. Frames after one file of a cache or a camera
  (`body.usd 1001-1100`) are the ones the job uses of it; the farm doesn't open the file, so it
  keeps them as typed.
- **Checked when the job is planned**, before it is queued: the extension, that the file is there
  as the farm's machines see it, a per-frame cache's frames, and its size against `max_gb` when
  the input has one. Alembic, .bgeo and scene files are refused with what to do: export USD. The
  farm reads neither (decision 0263). With `convert.prep.alembic` on, one `.abc` typed for an input that
  reads USD is made one USD by the prep graph instead (decision 0309, below).
- **Which input names the outputs.** With an image input, that one does, as always. With none,
  a file input does, and its path says the job's show and shot as an image's would: the one
  marked `primary: true` (it must be `required`), or the only one when it is required. A
  definition whose file inputs are all optional needs a required Output folder, as one with no
  input (above).
- **The run gets them in `job.json`'s `files`** (see *Process runner*), and the machine that
  takes the job checks it can read each before it starts the command. The job keeps them in its
  info (`files`, `files_posix`) and its provenance file lists them (`inputs.files`).
- **On the dashboard** the field shows which extensions it takes, the *Will write* block
  lists each file with its frames and size, and a job's details show their paths. In the Nuke and
  Houdini panels it is the path with **Browse…**, and in Houdini **From selected**, which exports
  the selected SOP, camera or LOP as USD (*Houdini panel*). Houdini's dispatch node doesn't take
  one yet (step 7 of the plan).
- Process definitions only. A ComfyUI graph or an outside provider can't be given one yet, and a
  definition that says so is refused when it loads. `eval.inputs` takes one as it takes an image.

#### Geometry outputs

A process can write cameras, point clouds, meshes and caches (decisions 0263, 0265). They are
one kind of output, `geometry`, with each output named: a job that solves a shot writes its
camera, its point cloud and its mesh as three outputs, and whoever loads them knows which is
which.

```yaml
writes:
  geometry:
    camera: {role: camera, ext: usd, also: [nk]}
    cloud:  {role: points, ext: ply}
    mesh:   {role: mesh, ext: usd}
    sim:    {role: cache, ext: obj, per_frame: true, required: false}
```

| `role` | What | `ext` |
|---|---|---|
| `camera` | a camera, one file holding its frames | usd, usda, usdc |
| `points` | a point cloud | ply, usd, usda, usdc |
| `mesh` | a mesh | usd, usda, usdc, obj, ply, glb |
| `cache` | geometry over frames: one USD, or one file a frame (`per_frame: true`; an OBJ or PLY holds one frame, so a cache of them always is) | usd, usda, usdc, obj, ply |

USD is the farm's interchange format and a point cloud is a PLY (Peter, 6 December). There is no
Alembic and no .bgeo among them: Houdini writes those when it publishes (step 6 of the plan).

- **`also`** lists the extensions of files that go with an output under its name, such as the
  Nuke script beside a camera. **`required: false`** is an output a run may leave out; any
  other that is missing fails the job.
- **What the run is told.** `job.json`'s `writes.geometry` has `dir`, `prefix`, and under
  `outputs` each output with the `path` to write: `<dir>/<prefix>_<output>.<ext>`, a per-frame
  one's with `%04d` for the frame. A per-frame output is numbered with the shot's own frame
  numbers; `first_frame` is where to start when the run has nothing better (the input's first
  frame, else the studio's, 1001). A file that goes with an output is `<prefix>_<output>.<its
  ext>`. `scene_unit` is the studio's unit in metres, when the manager's config has one.
- **What the run may say of an output:** a `<prefix>_<output>.json` beside it, with any of
  `meters_per_unit`, `up_axis` (X, Y or Z), `fps`, `first`, `last`, `points`, `faces`, `bounds`
  (`[[x, y, z], [x, y, z]]`) and `note`. The farm keeps those it knows and removes the file.
- **What the farm does with them.** Each file is renamed after the job, like frames:
  `abc_0010.solve_v001.camera.usd`, `abc_0010.solve_v001.sim.1001.obj`. It checks that a USD,
  a PLY and a GLB start as their format does, and that no file is empty; a run that fails
  either fails the job, since a DCC would refuse the file later with less to go on. It reads
  what a PLY's header (points, faces) and a text USD's (unit, up axis, frames, rate) say, which
  win over the run's `.json`. Nothing is converted here and no library opens the files: an
  output the farm writes itself, from arrays, is the next section.
- **The record.** The job's `outputs.artifacts` has one `geometry` entry whose `outputs` list
  each output: `name`, `role`, `ext`, `file` and `file_posix` (a per-frame one's pattern, with
  `frames` and `count`), `bytes`, what was recorded of it, and `also` with the files beside it.
  The dashboard shows a row an output in the job's details. The provenance file lists every
  file, a frame at a time, so retention treats them as it treats frames.
- **The studio's unit.** `geometry: {scene_unit: 0.1}` in the manager's `config.yaml` says one
  scene unit is a decimetre. Unset by default. With it, runs are told the unit, and an output
  recorded in another unit gets a warning on the job saying by how much to scale it.
- **Without frames**, the geometry chooses the output folder and its version, as other files
  do; the first output's name is what *Will write* shows. A run that writes files its
  definition doesn't name gets a warning, and they are left where they are.
- **From a ComfyUI graph** (decision 0271), a node of the graph does what a process does: it
  is given the job's folder and prefix and writes `<prefix>_<output>.<ext>` there (or the
  `.npz` of an output the farm writes from arrays, below), with its `.json` beside it.

  ```yaml
  runner:
    outputs:
      geometry:
        node: "116"
        class: ComfyFarmSaveDA3Geometry
        path_input: output_path          # the node's input for the folder: required
        prefix_input: filename_prefix
        scene_unit: {node: "115", class: ComfyFarmDA3Metres, input: scene_unit}
  ```

  `scene_unit` is optional: a node's input that takes `geometry.scene_unit`, for what the
  graph writes in the studio's unit beside the geometry (a depth pass); left as the graph has
  it when the studio has set none. `da3_shot_camera` is the first.
- A `warning` in an output's `.json` is given on the job (a scale that is a guess), and
  isn't kept in the record.
- Process definitions and ComfyUI workflows: an outside provider that says `writes.geometry`
  is refused when it loads. Not here yet: publishing (through Houdini, step 6), loading back
  into Houdini and Nuke (steps 7 and 8), and an output of several files that only make sense
  together, such as an OBJ with its texture maps.

`geo_test` writes three of them from an OBJ: see *The geometry test* under *Process runner*.

#### Geometry the farm writes from arrays

A model gives numbers, not USD: points, faces, a camera's matrices. An output that says
`adapt: {from: arrays}` is written by the farm from them (decision 0269), so no process carries
its own USD writer, and every file comes out in the studio's unit, Y up, laid out the same way.

```yaml
writes:
  geometry:
    camera: {role: camera, ext: usd, also: [nk], adapt: {from: arrays}}
    cloud:  {role: points, ext: ply, adapt: {from: arrays}}
    mesh:   {role: mesh, ext: usd, adapt: {from: arrays}}
    sim:    {role: cache, ext: usd, adapt: {from: arrays}}
```

- **What the run leaves.** For such an output, `job.json`'s `path` ends in `.npz`:
  `<dir>/<prefix>_<output>.npz`, one NumPy file (`numpy.savez`) of *the farm's arrays*, always
  in **metres, Y up, right-handed**, whatever the studio's unit:

  | Array | For | What |
  |---|---|---|
  | `points` | geometry | `(points, 3)`; a cache's `(frames, points, 3)` |
  | `faces` | a mesh, a cache | `(faces, 3)` or `(faces, 4)`, each face's points numbered from 0, counter-clockwise seen from outside; or a flat list with `face_counts`, the size of each face |
  | `colors`, `normals`, `uvs` | geometry | one a point: `(points, 3)` colours 0 to 1 (or 0 to 255 as bytes), `(points, 3)`, `(points, 2)` |
  | `face_uvs` | a mesh, a cache | in place of `uvs` where they have seams: `(corners, 2)`, one for each point of each face, in the faces' order. A USD takes them; an OBJ and a PLY are written without (decision 0361) |
  | `camera_to_world` | a camera | `(frames, 4, 4)`: where the camera is each frame. It looks down its -Z with +Y up, as USD's, Nuke's and glTF's cameras do |
  | `focal_px`, `width`, `height` | a camera | the focal length in pixels (one number, or one a frame) of an image this many pixels |
  | `frames` | a cache, a camera | the frame number of each step; without it they count from `first_frame` |
  | `fps` | a cache, a camera | frames a second |

- **What the farm writes from them,** after the run, on the machine that ran it:

  | `role` | `ext` from arrays | The file |
  |---|---|---|
  | `camera` | usd, usda, usdc | a `Camera` at `/camera`, its transform and focal length keyed on its frames, on a 36 mm wide filmback (the field of view is the job's). `also: [nk]` writes a Nuke `Camera2` beside it, as `da3_shot_camera`'s |
  | `points` | ply, usd, usda, usdc | a binary PLY, x y z and red green blue; or USD `Points` at `/geo/points` |
  | `mesh` | usd, usda, usdc, obj, ply | a USD `Mesh` at `/geo/mesh`, not subdivided; or an OBJ, or a binary PLY with faces |
  | `cache` | usd, usda, usdc; obj or ply with `per_frame: true` | one USD with the points keyed on the frames and the faces written once; or one OBJ or PLY a frame |

  A `.usd` is USD's binary form. Positions are divided by the studio's unit
  (`geometry.scene_unit`), and a USD says it in `metersPerUnit` with `upAxis = "Y"`: at Rodeo,
  1 unit is a decimetre, and Houdini and Solaris read the file at the right size. With no
  `scene_unit` set, the files are in metres. A GLB is never written (a provider's is passed
  through as it came), and neither is Alembic or .bgeo.
- **What it says of each file** goes into the job's record with no `.json` from the run: the
  unit, the up axis, how many points and faces, the bounds, the frames and the rate. A `.json`
  the run leaves beside the arrays is kept with it (a `note`, say). The record's `adapter` says
  which build of the environment wrote the files.
- **Arrays the farm can't write fail the job,** and the error says what is wrong with them for
  whoever wrote the process: *the farm couldn't write the run's mesh from its arrays: faces
  names point 11, and there are 8 (numbered from 0)*. The arrays are removed from the output
  folder either way.
- **The `geo` environment.** The adapter is a script of the farm (`comfyfarm/adapters/`) that
  the agent runs in the `geo` runner environment (`environments/geo`: usd-core, numpy,
  trimesh), so the farm's own Python needs none of them. A machine takes a job with such an
  output only with `geo` built at its checkout's version, whatever environment the process
  itself runs in: `agent --check` says *the environment geo isn't built on …: run `python -m
  comfyfarm env install geo` there*, and the manager gives it no such job until it is.
  Roll it out like any environment (`env publish geo`, `env rollout geo latest`); with
  `evals.gate` on, the rollout runs the evals of every definition written in it.
- A ComfyUI workflow's node leaves the same arrays in the job's folder (decision 0271), and
  its machine needs `geo` built just the same: `agent --check` and the Machines page say so of
  the workflow. The input side is next: *Geometry the farm reads into arrays*.

`geo_adapt_test` leaves arrays for all four roles: see *The geometry adapter test* under
*Process runner*.

#### Geometry the farm reads into arrays

A model takes numbers, not USD. An input that says `adapt: {to: arrays}` is read by the farm
before the run (decision 0273), so no process carries its own USD reader, and every process
gets its geometry the same way: *the farm's arrays*, in **metres, Y up, right-handed**, whatever
unit and up axis the file was written in.

```yaml
params:
  garment: {type: input, takes: geometry, label: Garment, required: true, primary: true,
            adapt: {to: arrays}}
  body:    {type: input, takes: cache, label: Body, required: true, adapt: {to: arrays}}
  camera:  {type: input, takes: camera, label: Camera, adapt: {to: arrays}}
```

- **What the run gets.** `job.json`'s `files.<param>` keeps the file's path and gains `arrays`,
  one NumPy `.npz` in the run's folder (`numpy.load(job["files"]["garment"]["arrays"])`), and
  `read`, what the farm says it holds. The arrays are the ones a run leaves for an output
  (above), so what one process writes another reads:

  | Array | For | What |
  |---|---|---|
  | `points` | geometry, a cache | `(points, 3)`; a cache's `(frames, points, 3)`. Every mesh of the file together, each where its transforms put it |
  | `faces`, `face_counts` | a mesh, a cache | `(faces, 3)` or `(faces, 4)` when every face has as many points, else a flat list with `face_counts`; counter-clockwise seen from outside. None: a point cloud |
  | `triangles` | a mesh, a cache | `(triangles, 3)`: the same faces cut into triangles, for a process that wants those |
  | `colors` | geometry | `(points, 3)`, 0 to 1, when the file has one a point |
  | `prims`, `prim_points`, `prims_from`, `prims_unit`, `prims_up` | geometry, a cache, from one USD | which mesh the points came from: each prim's path and how many of the points are its, in order, and the file and the unit and up axis it was read in. A process that keeps its points in order hands them back with its result, and the farm writes it to the same prims (decision 0282) |
  | `pintoanimation` | geometry, a cache, from a USD | `(points,)`: how pinned each point is, as Vellum names it (1 pinned, 0 free), when a mesh of the file says it in a `pintoanimation` primvar a point; a mesh that says none gives 0s, and one given a face is left out with a note (decision 0284). `read.pinned` counts the points at 0.5 or more |
  | `camera_to_world` | a camera | `(frames, 4, 4)`, looking down its -Z with +Y up |
  | `focal_px`, `width`, `height` | a camera | its lens, as for an output. A USD camera names no image size, so the image is 1920 wide at the filmback's shape: only `focal_px / width`, the field of view, is the camera's. `focal_length`, `horizontal_aperture` and `vertical_aperture` are as the file says them |
  | `frames`, `fps` | a cache, a camera | the frame numbers read, and the file's rate when it says one |

- **What it reads,** on the machine that runs the job, just before the command starts (the job
  shows *reading the geometry*):

  | `takes` | From | How |
  |---|---|---|
  | `geometry` | usd, usda, usdc | every `Mesh` a render would show (not hidden, not a guide or a proxy; instances too), or the `Points` when there is no mesh. A file that moves is read at its first frame |
  | | obj | as it is: a face keeps its points, however many, and point 1 of the file is point 0 |
  | | ply, glb | by trimesh, nothing merged; faces of more than 3 points come as triangles |
  | `cache` | usd, usda, usdc | one file, at each frame: the frames typed after the path (or a placeholder's Frames), else the file's frame range from its first key on (a USD made of an Alembic says a range from 0, decision 0291), else from its first key to its last |
  | | usd, obj, ply, one a frame | each file as one frame |
  | `camera` | usd, usda, usdc | the file's one camera (of several, its default prim) at each frame; one that never moves, with no frames given, is one frame |

  A cache keeps its points from frame to frame, only moved: one whose point count changes is
  refused. Normals and UVs are not read; a process that needs them reads the file itself.
- **Units and up.** A USD says its own (`metersPerUnit`, `upAxis`) and is read as it says. A
  USD that says no unit, and an OBJ or a PLY, which can't, are taken in the studio's unit
  (`geometry.scene_unit`) with Y up; a GLB is metres, as glTF says. When a file's unit isn't
  the studio's the job gets a warning (*garment.usd says 1 unit = 1 m and the studio's scenes
  are 0.1 m a unit: it was read as the file says*), since a file that states the wrong unit
  comes out the wrong size and nothing else can tell. A studio whose USDs say a unit its scenes
  don't use sets `geometry.usd_unit: studio` (decision 0279): every USD is then read in
  `geometry.scene_unit`, whatever it says, its up axis still its own, and the job says what the
  file said (*cone.usd says 1 unit = 1 m and was read in the studio's unit, 0.1 m a unit, as the
  farm reads every USD*). Houdini's USD ROP says 1 m a unit whatever the scene's is, so Rodeo
  turns it on. An OBJ, a PLY and a GLB are read as before.
- **A file the farm can't read fails the job** before the command starts, with what is wrong
  for the artist: *The farm couldn't read Garment: garment.usd holds no mesh and no points the
  farm reads*, with what it holds instead and what to do. A USD shape given by its size alone
  (a Cone, Sphere, Cube, Cylinder or Capsule, as Solaris's shape LOPs write them) has no points
  or faces, so it is refused like curves and volumes: make it a polygon mesh in SOPs first. An input may be at most 8 GB as arrays (200 frames of a million points are 2.2).
- **The arrays are the run's alone:** they sit in the run's folder and are removed when it
  ends, however it ended.
- **The `geo` environment** is needed on the machine, as for an output the farm writes: a
  definition with such an input goes only to machines that have it built, and a rollout of
  `geo` runs its eval.
- `takes: file` is never read by the farm. Process definitions only, as every input that is
  not an image.

`geo_read_test` takes all three and hands them back: see *The geometry read test* under
*Process runner*.

#### Griptape Cloud

Griptape Cloud's model proxy is a second outside provider on the gateway (decision 0086): the
API Griptape's own Nuke nodes use, spoken directly by `comfyfarm/runners/api/griptape.py`, so
no Griptape engine, library or environment runs on any machine. Rodeo's Griptape account pays.
Its first model is LTX alpha generation (`ltx/video-alpha-gen`, Griptape's `ltx:video-alpha-gen`),
a matte of a clip, offered as Griptape Cloud > Masking > LTX alpha generation
(`workflows/ltx_alpha_griptape`, decision 0088): a clip in, the matte as PNG frames numbered like it.
Its price is a placeholder, $0.20 a second of clip, until Rodeo's rate is known: change `cost.price`.
It is published through Daiquiri like the ComfyUI workflows (decision 0089): *Publish when done* on Submit and
the Publish button on a finished job, with the template saved for it or the global one.

It is off until three things say otherwise, as for fal.ai: `providers.enabled: [griptape]` in the
manager's `config.yaml`, `live: true` for it in `gateway.yaml` (the gateway sends nothing to
Griptape Cloud itself without it, and says so), and a policy rule allowing the provider for the
show (`providers: [{name: ..., shows: [...], allow: [griptape]}]`, decision 0058). The key is the
account's `GT_CLOUD_API_KEY`, in a file of its own on the gateway's machine only (`chmod 600`, never
in git, the bank folder or a Griptape bundle's `.env`):

```yaml
gateway:
  providers:
    griptape:
      lanes: 2                          # its jobs at once; empty: providers/griptape.yaml's
      url: http://127.0.0.1:8190        # the stand-in (tools/mock_griptape.py); empty with live: true
      live: false                       # true: send jobs to Griptape Cloud itself, which charges for them
      keys:
        requests: ~/.comfyfarm/griptape_cloud.key
```

The models it knows are listed in `comfyfarm/runners/api/griptape_models.py` (decision 0216), each
reviewed by hand: the proxy's model id, the fields and the values it takes, its inputs, and how its
body is put together. A definition's endpoint names one (`google/gemini-image`, `openai/gpt-image`,
`bytedance/seedream`, `bytedance/seedance-2`, `bytedance/seedance-2-5`, `kling/omni`, `kling/kling-4`,
`topaz/enhance`, `topaz/matting`, `ltx/video-alpha-gen`, `ltx/video-hdr`, `rodin/gen2`), and `upload:`,
`send:` and `fixed:` say what goes into it, as for fal.ai; one that names a field, input or value the
model doesn't have is refused when it loads. A value that is wrong only for the model a job picked is
refused before anything is sent, so it costs nothing.

Its workflows (decision 0217), under Griptape Cloud in the menus, are Griptape's gizmos' as the farm's
definitions: Image create and Image edit > Nano Banana Pro, GPT Image and Seedream (a text one under Image create, an
*edit* one that takes an input and up to three references under Image edit); Image upscale > Topaz enhance and upscale; Masking > Topaz matte and LTX alpha
generation. Their prices are placeholders from the providers' public lists. Only what a model makes is written:
Nano Banana and Seedream make JPEGs, the others PNGs. Video > Seedance 2.0, Seedance 2.5, Kling Omni and Kling 4.0
(decision 0219), each as text to video, start frame (and end frame) to video, and reference images to video, written as
the video's frames; their reference videos and audio need a public URL and are not offered. Video > LTX HDR
(decision 0220) remakes a clip as scene-linear EXR frames, numbered like it. Utility > Rodin 3D (decision 0221), from
a prompt or from one to five images, writes a GLB, as a file named after the job: an API definition may write a file
(`writes: {file: {ext: glb}}`) as well as frames or a movie.

What to know:
- An input goes inside the request (Griptape's storage is on Azure, which Rodeo's network doesn't
  reach), up to about 11 MB a file; a model's body holds the file as a data URI, or as base64 alone
  where the model wants that, and nothing of it is kept in a run's folder. The gateway makes it as good as fits (decision 0087): CRF 12, then 18, 23,
  28 and 33 until it is under the limit, and the job's warnings say when it wasn't the first. One too big
  even then is refused before it is sent, saying to give a shorter range or a smaller `work_resolution`.
  What a model made is read from the generation's artifacts, streamed from the proxy with the key
  (the links Griptape lists are on Azure too); only LTX alpha generation still uses its own signed
  links, which last an hour and are downloaded at once.
- A job still in Griptape's queue can be cancelled. One that has started cannot: Griptape finishes it
  and bills it, and the farm's job shows as cancelled without waiting.
- Griptape Cloud has no price list or bill the gateway reads, so a definition states its price and the
  ledger keeps its estimates. Griptape's own budgets can refuse a job: the artist is told which.
- `python tools/mock_griptape.py --gateway gateway.yaml` is the stand-in for trying a gateway with no
  account; tests and CI use it and never reach Griptape Cloud.

#### More fal.ai models

A new fal.ai model is one reviewed process.yaml in one pull request (decision 0065). Its first
draft comes from fal.ai itself: on the gateway's machine, from the checkout,

```bash
env -u PYTHONPATH -u PYTHONHOME "$(cat run/python)" -m comfyfarm fal draft fal-ai/nano-banana-pro/edit
env -u PYTHONPATH -u PYTHONHOME "$(cat run/python)" -m comfyfarm fal draft fal-ai/nano-banana-pro/edit --write
```

prints the draft, or writes it into `workflows/<name>/process.yaml` (never over a folder that
is there). The endpoint is its id on its page at `fal.ai/models`: the maker's name for a model
fal.ai runs for its maker (`openai/gpt-image-2`, `google/nano-banana-2.1`), though fal.ai's
schema files those under `fal-ai/`. It reads fal.ai the way the gateway does, with
`gateway.yaml` (`--gateway` for another file): its requests key, and fal.ai itself only with
`live: true`, otherwise the stand-in, which describes its own models. It asks two free
questions, never a job: the model API's description of the endpoint (its name,
category, licence type, and an OpenAPI schema of what it takes and returns), and its price.

What the draft makes of them:

- Each image field (`..._url`, `..._urls`) is an input. The first, or the one fal.ai requires,
  is `input`, required, since the farm names a job's outputs after it; a field that takes
  several also gets an optional `reference`. An endpoint that takes no image gets a required
  Output folder instead, which says the job's show (*Jobs with no input image*).
- The prompt is a text param, first after the inputs. A field with choices is a choice, a number
  a number with its range, a yes/no a checkbox, each with fal.ai's default and help, in fal.ai's
  order (its form's, when the schema gives one). A field that takes a preset's name or a width
  and height (`image_size`) is a choice of the presets, with a TODO: to offer other sizes, name
  the choices for artists and say what each sends under `runner.values`.
- The label is fal.ai's name for the model, with what the endpoint does when the name doesn't
  say (`Nano Banana Pro edit`): a model's endpoints share one name.
- What the farm decides is fixed, never the artist's: one image, a PNG, the result in fal.ai's
  answer (`sync_mode`), no web search; a video with no soundtrack (`generate_audio: false`).
- A model's finer knobs (temperature, safety levels, a conversation, a video's several shots
  or elements, its encoder) are left to fal.ai's defaults, named in a comment.
- An `images` or `image` result is frames; a `video` result is its frames too (`writes: {frames:
  {ext: png, video: true}}`, decision 0074).
- A partner's endpoint that fal.ai's schema files under another name (`bytedance/seedance-2.0/
  image-to-video` as `fal-ai/seedance-2/image-to-video`) is found by its path after the app; the
  job still goes to the name asked for.
- `cost` has the pricing API's price and unit; by the second, with a `duration` param, its
  quantity is that param.

What it couldn't decide is a `TODO` line at its top, and `comfyfarm fal draft` also lists them,
with what the farm says of the draft as it is. A price it couldn't read is 0, which the farm
refuses, so the definition can't run until someone writes the reviewed price.

The review, before the pull request:

- the price against the model's page, and what changes it (`cost.by`: a multiple at 4K);
- what the artist may set: drop what an artist shouldn't touch, and write labels and help for
  artists;
- the licence (`models:`), the menu's task, the label, the tag and the description;
- the `Drafted by` line at the top says it was reviewed, and when.

fal.ai's endpoints the farm can't run yet are drafted too, with a `TODO` saying why:

- one that takes a video or audio (video inputs are step 9's next pull request);
- one that returns audio.

The tests check that every reviewed fal.ai definition the stand-in knows sends only the fields
fal.ai's schema has, and fixes what its draft fixes (`tests/test_fal_draft.py`).

Everything below about manifests holds for both. In a process.yaml the per-parameter
`targets`, `loader`, `path_node`, `empty` and `given`, and the sections `template`,
`node_packs` and `sequence`, sit under `runner:`. What a manifest's `outputs`, `textures`
and top-level `preview` say is split between `writes:` and `runner:` as above.

### Workflow manifests

The manifest says what artists can set and where each value goes in the API JSON.
Anything not listed stays exactly as exported. In the example below, `seed` shows how a
plain setting is written; the shipped `ltx25_alpha_gen` has only `input` and `output_path`.

```yaml
name: ltx25_alpha_gen          # id used by the API and clients
label: LTX 2.5 alpha generation
tag: alpha                     # goes into output folder and file names
template: workflow_api.json

params:                        # becomes the form in the dashboard, in this order
  seed:
    type: int                  # int | float | bool | text | string | choice
    label: Seed
    default: 42
    min: 0                     # optional: min, max, multiple_of, choices (for choice), help
    targets:                   # where the value is written; one param can drive several nodes
      - {node: "5516:4832", input: noise_seed, class: RandomNoise}

  input:                       # the images the workflow takes
    type: input
    takes: images              # images: a batch of frames | image: exactly one
    label: Input sequence
    required: true
    loader: {node: "9104", class: ComfyFarmLoadImages}               # the node that reads it
    path_node: {node: "9094", input: value, class: PrimitiveString}  # optional, informational
    # frames: {max: 257}       # optional: longer inputs are refused
  output_path: {type: output_folder, label: Output folder}

# work_resolution: 1024        # optional: inputs larger than this (px, longer side) are
                               # scaled down to it before the workflow, aspect kept
# requires: {vram_gb: 32, tags: [nightly]}   # optional: the machines that may run it: the
                               # least GPU memory (GB, as the card is sold: a 5090 is 32) and
                               # labels from their agent.yaml `tags` (linux / windows always set)
# publish: {step: comp}        # optional: the step publishing offers first, else publish.default_step (ai);
                               # publish: false keeps a video/image workflow from being published;
                               # publish: {template: false}: no Nuke template publishes it, only the farm's own
                               # publish graph does, where publish.graph is on (a workflow that writes geometry)
# preview: false               # optional: no preview movie of the frames (see Preview movies)
# shotgrid: {submit: false}    # optional: ShotGrid's right-click menu (see ShotGrid right-click): false keeps
                               # it out of the menu and the Automate tab, menu: false out of the menu alone,
                               # submit: false out of the Submit folders, title: its name there
# node_packs: [RES4LYF]        # optional: node packs it needs that none of its nodes shows (custom_nodes
                               # folder names), e.g. one adding samplers to KSampler; see The farm's ComfyUI

outputs:                       # nodes the gateway points at each job's versioned folder
  root_node: {node: "9093", input: value, class: PrimitiveString}
  frames: {node: "9109", class: "Image Save", path_input: output_path, prefix_input: filename_prefix, ext: png}
  # optional: the workflow's own video node, copied instead of the farm's preview movie
  preview: {node: "...", class: VHS_VideoCombine, prefix_input: filename_prefix}
```

- **Plain params** (`int`, `text`, …) are written straight into `targets`: node id as
  it appears in the API JSON (`"5516:4832"` for nodes inside groups/subgraphs), the
  input name, and the class as a guard. Validation (min/max/required) happens before
  anything reaches ComfyUI.
- **`input` and `output_folder`** take no `targets`; the gateway wires them in.
  An input is mapped to the farm path, frame-checked and given to its `loader`. A folder
  means the one sequence (or texture) in it; a folder holding several is refused. One
  input per workflow for now.
  - `takes: images`: a batch of frames (a sequence, a movie's frames, a still as a batch
    of one). `frames: {max: N}` refuses longer inputs. In texture workflows, `per_run`
    is the most tiles one run takes (more make a set; see *Large textures*).
  - `takes: image`: exactly one image, for AI Farm Load Image. A sequence or movie must
    name its frame (`…/plate.%04d.png 1050`); without one it's refused with the frames it
    has. The output is numbered like that frame.
  - `takes: video`: a clip sent as one MP4, for an API definition's primary input only
    (decision 0077; see *Video inputs* under the API definitions).
  - Older manifests write an `images` input as `type: sequence`, with `loader` and
    `path_node` in a `sequence:` section. Both work; clients see either as the same field.
- **Several inputs** (a plate, its matte, a reference image): one `type: input` param each.
  - One is `primary: true`. It must be required; it names the outputs and numbers their frames.
  - `match: <primary>`: read at the primary's frames. Given as a pattern alone, the matte
    gets the plate's range; with other frames it's refused.
  - `required: false`: may be left empty. Left empty, its loader gets an empty path with
    `optional` on (a small black image, so the graph still validates), and its `empty`
    values are written into the graph: point them at whatever switches that branch off.
    `given` values are written when it's given.
  - Each input converts into its own scratch folder. Texture workflows take one input.

  ```yaml
  plate: {type: input, takes: images, primary: true, required: true,
          loader: {node: "9104", class: ComfyFarmLoadImages}}
  matte: {type: input, takes: images, match: plate, required: false,
          loader: {node: "9120", class: ComfyFarmLoadImages},
          empty: [{node: "9121", input: value, class: PrimitiveBoolean, value: false}],
          given: [{node: "9121", input: value, class: PrimitiveBoolean, value: true}]}
  ``` An output folder is checked (parent exists, on show storage,
  outside `.published`) and used as the root for `paths.output_dir` (`{root}/{shot}`);
  the version is the first one with no files there and no queued job claiming it.
  `POST /api/v1/plan` shows the result without queuing.
- **Nodes in `sequence` and `outputs` belong to the gateway.** A plain param targeting
  them would be overwritten on every job, which is why the output folder is its own type
  rather than a param pointed at `OUTPUT_PATH`.
- **The loader** (`sequence.loader`) is the node that reads the input:
  - `ComfyFarmLoadImage` (*AI Farm Load Image*): one image, for `takes: image`. It gets
    a file, or a pattern and its frame.
  - `ComfyFarmLoadImages` (*AI Farm Load Images*, from `comfyui_nodes/`): gets the exact
    files, a frame pattern plus a frame list (`1001-1158`, `1001,1002,1011`). Nothing else in
    the folder matters, a missing frame stops the run, and images of different sizes are
    refused rather than cropped. Its `path` also takes a range as copied from Nuke
    (`…/plate.%04d.png 1001-1158`), so the workflow runs by hand in ComfyUI too. Same
    outputs as VHS: IMAGE, MASK (from alpha), frame_count; then frame_numbers
    (`1001,1002,1011`, the frames read), for nodes that take a frame number.
  - `VHS_LoadImagesPath`, for downloaded workflows: it reads the whole folder in name
    order, so the farm works out `skip_first_images`/`image_load_cap` and refuses a range
    that other images in the folder sort into.
  - Workflows never load movies: one with a video loader node (`VHS_LoadVideo`,
    `VHS_LoadVideoPath`, core `LoadVideo`) is refused. The farm extracts a movie's frames
    first, numbered from its timecode.
- **Text checks:** `pattern` (a regex the value must match; empty is always allowed) and
  `invalid` (the message when it doesn't).
- **`work_resolution`** (pixels, 64 or more): for workflows that work at a fixed size
  anyway, like CHORD at 1024. Larger inputs are scaled down to it before the workflow
  runs, so nothing around the workflow handles pixels it would throw away. Inputs that fit
  are untouched. Leave it out to pass inputs at their own size. Applies to images, EXRs
  and movies (decision 0072). The masking workflows set 1920: plates are often far larger
  than their models work at, and their output then comes out at that size.
- **Texture workflows** have a `textures` section instead of `outputs.frames`: the file
  name template, and per map its save node (`node`, `class`), TEX `channel`,
  `colorspace` token (default `acescg`), `color: true` for a colour map (color_picking → scene_linear), and `bits`
  (`half`/`float`). Optional `dir`: output folder templates, the first whose tokens the
  input gives wins (default `{root}/{shot}/…`, then `{root}/{asset}/…`, then
  `{root}/{source}.{tag}_v{version:03d}`). Params with `naming: true` (`uvset`, `tile`,
  `state`, `description`, `numbering`) go into the file names and take no `targets`.
  The most tiles per run is the input's `per_run` (older manifests: `textures.batch`); a
  texture with more is a set of batches (see *Large textures*). Set it from the GPU memory
  one run of that many tiles needs.
  See `workflows/chord_pbr/process.yaml` (there, the maps' nodes are under `runner.textures`).
- Removing a param from the manifest changes the API: clients still sending it get
  "Unknown parameter". The Nuke panel and dashboard read the parameters from the farm,
  so they follow on their own; only scripts that send the old name need changing.

### Turning a workflow off

To stop offering a workflow for a while without taking it out of the repo, name it in the
manager's `config.yaml` and restart the manager (`deploy/linux/farmctl.sh restart manager`):

```yaml
disabled_workflows: [ltx25_alpha_gen, ltx25_layout_render, sam3_ltx_alpha]
```

A workflow named there (decision 0066):
- is in no menu or list: the Nuke panel, the dashboard (its hidden ones too), ShotGrid's
  menu at its next sync, `/api/v1/workflows` and the catalogue;
- is refused at submit, with a message saying it is turned off and where;
- fails, saying so, if a job of it was queued before it was turned off. A job already on a
  machine finishes;
- is never evaluated, and isn't counted in a machine's problems;
- stays in the repo and in the farm's ComfyUI environment (`comfyfarm comfyui snapshot`
  still counts its node packs and models), and policy rules that name it stay valid.

`python -m comfyfarm check` lists each one as `[ off]`. A name in the list that isn't a
definition is a warning in the manager's log. Take a name out of the list and restart the
manager to bring the workflow back. Agents need nothing: they take only what the manager
hands out.

## Operations notes

When something goes wrong (an agent or the manager down, jobs failing or waiting, a machine
that can't run a workflow), follow `docs/runbook.md`: it starts from what you see.

- **Logs:** `logs/comfyfarm.log` (rotating), plus `logs/*-service.log` for the services. Each
  agent on another machine logs to `logs/agent-<name>.log` there, and ComfyUI, when its agent
  starts it, to `logs/comfyui-<name>.log`. `farmctl.sh` keeps console output in
  `logs/manager.out` and `logs/agent.out`.
- **Free VRAM:** *Free VRAM* on the dashboard's Machines page asks that machine's ComfyUI to
  unload its models and empty its cache, when the farm has no job on it (drain it first) and
  ComfyUI has no prompt queued. The memory cell's tooltip then says what ComfyUI held
  before and after, or why it wasn't freed. The next job there loads its models again.
- **Restart ComfyUI:** *Restart ComfyUI* on the Machines page asks that machine's agent to stop
  its ComfyUI and start it again (`POST /api/v1/workers/<name>/restart`, admins only once API
  keys exist), also when ComfyUI hangs and doesn't answer. It does so only when the farm has no
  job in it (drain it first), ComfyUI has no prompt queued by hand, no sync is updating it, and
  the agent started that ComfyUI itself (`comfyui_launch` in its `agent.yaml`). A job prepared
  ahead that isn't in ComfyUI yet is not in the way (it is sent once ComfyUI is back), nor is a
  run ComfyUI was asked to stop and didn't (see *A run's limits in ComfyUI*). With
  `comfyui_launch.restart_on_fault` the agent does this by itself after such a run or a CUDA
  error (see *A failure that was the machine's*). The machine
  shows *restarting* and takes no jobs until ComfyUI is back; when it couldn't, a line under the
  machine says why (decision 0338).
- **GPU probe:** set `gpu_probe: {enabled: true}` in an agent's `agent.yaml` to have it read
  its GPUs with `nvidia-smi` (it comes with the NVIDIA driver) every 30 s. The Machines page
  then shows each card's memory in use by any program, not only ComfyUI, with its driver
  and how busy it is in the tooltip. `python -m comfyfarm agent --check` lists the cards it
  finds either way. Jobs are still placed by what ComfyUI reports; the process runner will
  place by the probe.
- **JSON logs:** set `log_json: true` in `config.yaml` (and in an agent's `agent.yaml`) to also get
  `logs/comfyfarm.jsonl` and `logs/agent-<name>.jsonl`: the same lines as the text log, one JSON
  object each, for a log collector. Fields: `ts` (UTC), `level`, `logger`, `role` (`manager` or
  `agent`), `host`, `agent` (its name, on an agent), `msg`, and, when the line is about one, `job`
  (the 8-character id) and `worker`; `error` holds a traceback. Off by default.
- **Dashboard speed:** the manager gzips the dashboard's page, its scripts and the API's answers
  for a browser that takes them (previews, pictures and fonts as they are). The Queue table is
  drawn while the tab is open, and then only the jobs that changed; the Automate tab reads
  ShotGrid when it is opened; a browser tab in the background gets the live updates but asks for
  nothing else (decision 0093).
- **State:** `data/comfyfarm.db` (SQLite). Back it up or delete it; nothing else depends on it.
- **Restarts:**
  - Manager restarts mid-job: agents carry on, and report what finished meanwhile when it's back.
  - Agent (or `standalone`) restarts mid-job: it reads its ComfyUI's queue and history and finishes the job.
  - ComfyUI crashes mid-job: the job is requeued once (`farm.max_attempts`), with a warning on the job.
  - A job fails for a reason that was its machine's: with `farm.retry_elsewhere` it runs once
    more on another machine (see *A failure that was the machine's*).
  - An agent loses a job before it reaches ComfyUI (it fails as it takes it, or restarts while
    converting): that counts as an attempt too, so the job fails after `farm.max_attempts`
    instead of going between queued and preparing for ever. The error names the agent's log.
  - Jobs of an agent that stops checking in, or whose ComfyUI stays unreachable, for 5
    minutes are requeued.
- **Pin WAS Node Suite.** `ltx25_alpha_gen` saves frames with WAS *Image Save* using its
  `output_path` input (`chord_pbr` uses *AI Farm Save Image* instead). The current WAS release replaced that input with a sandboxed
  `root` setting. Don't update WAS on the farm machine without re-testing; the preflight
  check flags it if it happens.
- **This workflow's outputs are at the working resolution** (1088 on the shorter side, fixed
  in the workflow), not the plate's. Reformat in comp if you need plate res. If the model returns
  a different number of frames than it was given, the job carries a warning.
- **Security:** with no API keys, anyone on the network can submit and cancel, and user
  names are taken on trust. Set `auth.api_keys` to require keys. Set `agents.token` so only
  your agents can check in and take jobs.

## Development

`CLAUDE.md` holds the working rules (layering, tests, how a change is made), `docs/plan.md` the
build plan and `docs/decisions/` the reasons behind it. Every pull request runs the full suite on
GitHub Actions (`.github/workflows/tests.yml`): Linux must pass; Windows is reported but does not
block yet.

```bash
pip install -r requirements-dev.txt               # the farm's requirements + what only the tests use
python -m unittest discover -s tests -t . -v      # unit + end-to-end (2-3 minutes)

# Manual testing without a GPU:
python tools/mock_comfyui.py --port 8188 --output mock_output
python -m comfyfarm standalone                    # `serve` is the same, under its old name
```

`standalone` runs the manager and an agent for each ComfyUI in `workers:`, in one process.
Agents talk to the manager only through the messages in `comfyfarm/protocol.py`, in the
same process (`agent/link.py`'s `LocalLink`) or over HTTP (`HttpLink`). `tests/test_agent.py`
runs the manager and agents together against an in-memory ComfyUI: jobs, cancels, lost
runs, restarts of either side, leases, agents with their own path mappings.
`tests/test_layout.py` keeps the layers apart: `fileio` imports with the standard library
alone, the manager doesn't need the agent or the web stack, and the agent doesn't need the
manager. So most tests run with just pydantic and pyyaml installed; `test_agent` also needs
httpx and websockets, and the end-to-end suites the whole of `requirements.txt`.

`tests/test_e2e.py` runs `standalone` against the mock. It covers submit to done (frame
renaming, preview, versioning), cancelling in each state, failures with tracebacks, bad
input, a restart mid-job, a ComfyUI crash mid-job, and a missing node pack.
`tests/test_e2e_agents.py` runs a `manager` and two `agent` processes, each with its own
mock ComfyUI, one seeing show storage under another folder: jobs spread over both, inputs
converted on the agent, cancels, an agent restarting, an agent gone for good, the
manager restarting, an agent keeping its ComfyUI running, `agent --check`, and the shared
client finding the manager. `tests/test_share.py` covers the shared folder and read
permissions, `tests/test_agent_host.py` the ComfyUI launcher and `manager.json` lookup, and
`tests/test_deploy.py` the deploy scripts (Linux scripts with stand-ins for conda, Python
and crontab; on Windows, that every PowerShell script parses).

`tests/test_nuke.py` covers the Nuke panel's logic and its Nuke helpers (with a stand-in
`nuke` module), and the end-to-end suite drives the panel's logic against the gateway. The
Qt widgets need a real Nuke (or PySide) to try.
