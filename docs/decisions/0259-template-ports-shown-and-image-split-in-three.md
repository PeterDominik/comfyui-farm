# 0259. The template ports are shown to artists, and Image is split into create, edit and upscale

Date: 2026-12-06. Status: accepted.

## Context

Decision 0204 kept the 155 workflows ported from ComfyUI's templates hidden (`hidden: true`), and those that
take an image out of ShotGrid's right-click menu (`shotgrid: {menu: false}`), until each had run once on a farm
GPU. Few have, so artists saw 56 workflows while the dashboard listed 213, and the Houdini and Nuke menus showed
the same 56. Peter asked on 6 December 2026 to show them all.

With them shown, the Image task held 121 workflows: those that make a still from a prompt and those that remake
one were mixed, with the still upscalers beside them or under Upscale and retime with the shot upscalers. Peter
asked for Image to be split into Image create and Image edit, and for an Image upscale task.

## Decision

- Every port loses `hidden: true`. The ports that take an image also lose `shotgrid: {menu: false}`, which
  was there for the same reason, so they are in ShotGrid's menu. The 57 that take no image keep it: there is
  nothing to start them from a Version (decision 0068).
- The farm's own tests (`gpu_test`, `batch_test`) stay hidden: they are not artists' tools.
- `image` is replaced by three tasks, in menu order after Video:
  - `image-create` (Image create): no image in; the still is made from a prompt.
  - `image-edit` (Image edit): an image in (any input port), remade, restyled, relit or guided by it.
  - `image-upscale` (Image upscale): a still made sharper or larger. Five definitions: SeedVR2 7B, Z-Image-Turbo
    2K, Image upscale (interpolation), fal.ai's SeedVR2 image upscale and Griptape's Topaz enhance and upscale.
- The rule for create or edit is mechanical, whether the definition has an input port, so a new definition's
  place is clear. ControlNet-style workflows (depth or pose to image) and reference ones go under Image edit by it.
- PiD latent upscale makes a 4K image from a prompt with no image in, so it moves from Upscale and retime to
  Image create. Upscale and retime keeps the shot upscalers and frame interpolation.
- A fal.ai draft (`comfyfarm fal draft`) puts text-to-image under `image-create` and image-to-image under
  `image-edit`.
- Licence policy is untouched. A port whose model licence isn't on production's allow list is still refused on
  production by `policy.yaml`; being shown never lets it run where policy says no.

## Consequences

- Artists see every port in the dashboard, Nuke and Houdini, most of them never run on a GPU. A first job of
  one may fail; the README says to tell the farm's team.
- `menu` and `hidden` are not in a definition's fingerprint, but `shotgrid` is: the 98 ports that lost
  `shotgrid: {menu: false}` have a new fingerprint, so each machine needs the new checkout before it takes their
  jobs, as with any definition change. Moving a workflow to another task changes no fingerprint.
- ShotGrid's menu grows by 98 workflows (on Version and Playlist) once the menu sync runs on Rodeo's network;
  nothing changes in ShotGrid before then. Putting one back out of the menu is the one line in its process.yaml.
- A panel or the dashboard that remembered the task `image` falls back as it does for any task that is gone
  (`catalogPick`): to the remembered workflow's place, or the first task. Automates and Daiquiri name the
  workflow, not its task, so they are not affected.
