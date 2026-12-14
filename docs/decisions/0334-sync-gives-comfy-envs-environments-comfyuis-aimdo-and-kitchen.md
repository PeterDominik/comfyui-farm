# 0334. Sync gives comfy-env's environments ComfyUI's comfy-aimdo and comfy-kitchen

Date: 2026-12-14. Status: accepted.

## Context

SAM3 (`comfyui-sam3`, a shared pack) runs its nodes in its own Python, which comfy-env builds with pixi in a
per-user workspace (`~/.ce`, `%LOCALAPPDATA%\Programs\comfy-env`, or `$COMFY_ENV_ROOT`). ComfyUI's own code is
imported there too (`comfy_api.latest` → `comfy.utils` → `comfy.storage`). ComfyUI 0.46 pins `comfy-aimdo==0.6.0`
and `comfy-kitchen==0.2.41`, and imports `comfy_aimdo.storage` unguarded. comfy-aimdo has that module only from
about 0.5.4.

SAM3's `comfy-env.toml` asks for `comfy-aimdo = "*"` and `comfy-kitchen = "*"`, so an environment got whatever was
current the day it was built. comfy-env 0.3.89, which SAM3's `requirements.txt` pins, skips its install while its own
version and the packs' tomls are unchanged (`install.hash`). Upgrading ComfyUI never rebuilds the environment. On
Peter's workstations (Windows and Linux) SAM3 then failed with `No module named 'comfy_aimdo.storage'`. Installing
ComfyUI's versions into the environment fixed it on Windows.

comfy-env 0.4.x replicates the host's pins of these two packages itself. It can't be used, because SAM3 pins
comfy-env 0.3.89 and sync installs the packs' requirements.

## Decision

- `machine.collect` reads each environment in comfy-env's workspace (`isolated_envs`): its Python and its versions of
  `ISOLATED_PACKAGES` (`comfy-aimdo`, `comfy-kitchen`). It reads ComfyUI's own versions of them too. The workspace is
  found as comfy-env finds it, for the user collect runs as.
- An environment differs when its version isn't the environment file's pin, or ComfyUI's installed version when the
  file has none. A missing package counts too. verify and the Machines tab list it (`what: isolated_env`).
- Sync installs the wanted versions into it with `pip install --no-deps` from pypi.org, after its main pip step. The
  versions are read when the step runs, so a ComfyUI upgraded earlier in the same sync is what counts. `--no-deps`
  leaves the environment's torch as comfy-env built it.
- It is on without a switch, against the rule that new behaviour starts off. Sync only acts with `--apply` on a drained
  machine, after printing the step, as for every other difference it fixes.

## Consequences

- A new comfy-env environment (another pack) is covered without a change here.
- Only these two packages are aligned. Another package ComfyUI imports and an environment lacks would need adding to
  `ISOLATED_PACKAGES`.
- If comfy-env reinstalls the environment later (new comfy-env or pack toml), pixi may put its locked versions back.
  The next verify lists that, and the next sync fixes it.
- A machine where ComfyUI runs as a different user than sync sees a different workspace. Not seen on the farm yet.
