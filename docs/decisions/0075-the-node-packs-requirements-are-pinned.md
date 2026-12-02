# 0075. The node packs' requirements are pinned in the environment file

Date: 2026-12-01. Status: accepted.

## Context

On 1 December Peter installed ComfyUI-RMBG 3.4.0 (`multimatte`) and ComfyUI_BiRefNet_ll 1.1.4
(`birefnet_ll`). Both live in the farm library's `custom_nodes`, so every machine loads the same
copy, and both have a `requirements.txt`: RMBG's names seventeen packages, eleven of them outside
the list the environment file tracked (`transparent-background`, `segment-anything`, `groundingdino-py`, `nobg`, `hydra-core`,
`omegaconf`, `iopath`, `decord`, `ftfy`, `protobuf` below 6, `typing_extensions`); BiRefNet_ll's
names numpy, opencv-python and timm.

The environment file (decision 0033, `deploy/comfyui/environment.yaml`) pinned a fixed list of
packages, torch & co. (`KEY_PACKAGES`). Nothing else reached the other machines:

- `snapshot` recorded none of a pack's requirements.
- `sync` installs a pack's requirements only when it installs or updates that pack, and it never
  touches a shared pack: it's every machine's.
- The install scripts install the shared packs' requirements once, when a machine is set up.

So a machine whose ComfyUI Python didn't get them by hand loads the shared packs without what
they import. RMBG loads each of its node files on its own and drops those that fail, so its nodes
go missing one file at a time.

## Decision

- **`snapshot` pins what the farm's node packs ask pip for.** For each pack the farm's workflows
  use, it reads `requirements.txt` where the reference machine has it, and pins every package
  named there at the version installed in ComfyUI's Python, under `packages`, after torch & co.
  Names are compared as pip compares them (`typing_extensions` is `typing-extensions`).
- **The pack's entry lists them** (`requirements:`), so a reviewer sees which pack a pin is for.
- **`requirements.txt` only**: the file ComfyUI-Manager, the Comfy registry and `sync` install.
  Options (`-r`, `--index-url`), editable installs, URLs (`git+https://...`), local paths and
  comments name nothing to pin, and are left out.
- **A package named only with an environment marker** (`; sys_platform == "win32"`) is pinned for
  the reference's OS only, the other OS's pin kept from the file, like `triton-windows`. torch &
  co. keep their own rules whatever a pack's marker says.
- **A package a pack asks for that the reference doesn't have isn't pinned,** and `snapshot` warns:
  that pack's requirements weren't installed there.
- **Nothing else changes.** `verify`, the agents' checks and the dashboard compare the new pins
  like the others. `sync` installs those that differ in its one `pip install`, torch & co. held,
  from pypi.org. That is how a shared pack's requirements reach every machine.
- **No switch.** `snapshot` writes a file that is reviewed and committed; a machine changes only
  when a sync of the committed file runs.

## Consequences

- The file gets longer: every farm pack's requirements, a dozen from RMBG alone. The next
  snapshot also pins the requirements of the packs already there (Chord, LTXVideo, KJNodes, ...).
- Their dependencies aren't pinned, as before: pip resolves them on each machine within the pins.
- A pack used only by workflows a machine never gets (`requires`) has its requirements pinned and
  installed there too. They're small next to the models, and the rule stays simple.
- RMBG asks for both `onnxruntime` and `onnxruntime-gpu`, two distributions of the same module.
  Whatever the reference has is pinned; if it has both, every machine gets both, as RMBG's own
  install gives. The farm's RMBG node (MultiMatte) runs on torch.
- The environment file itself is written by `comfyfarm comfyui snapshot` on the reference machine
  (wrk59467w-5090), with the packs' requirements installed there; this decision changes the code.
