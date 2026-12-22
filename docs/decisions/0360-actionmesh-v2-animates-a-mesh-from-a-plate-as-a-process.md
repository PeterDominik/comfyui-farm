# 0360. ActionMesh V2 animates a mesh from a plate, as a process on rnd

Date: 2026-12-22. Status: accepted.

## Context

Peter asked (22 December 2026) for Meta's ActionMesh V2
([facebookresearch/actionmeshv2](https://github.com/facebookresearch/actionmeshv2), first released on 20 December) on
the farm. What it is, at the commit used here (`7e88a4eb`):

- It animates a 3D asset, a mesh or 3D Gaussians, to follow a video of 16 frames or more. The asset is given, posed as
  the first frame, or made from that frame (TripoSG for a mesh). A diffusion model moves 128 nodes on the asset, 16
  frames at a time, and a mesh is skinned to them. It keeps the mesh's points and faces.
- Its code and weights are under Meta's **FAIR Noncommercial Research License**. It covers "any outputs or results" too:
  none may be used "in connection with any commercial uses". The TripoSG and DINOv2 weights it loads are MIT and
  Apache-2.0.
- The subject has to be cut out. Frames without alpha are matted with RMBG-1.4, for flat backgrounds only; its README
  says to extract the subject of a real video first.
- Its instructions compile two packages against a CUDA toolkit: `diso`, the marching cubes TripoSG makes a mesh with,
  and `gsplat`, for Gaussians. Farm machines have the NVIDIA driver, not the toolkit.
- It writes a skinned GLB. It is not a ComfyUI node.

## Decision

- **A process, `actionmesh_v2`, in an environment of its own, `actionmesh`**, Linux only, as `nedo`, `dvd` and `kimodo`
  are, for the reasons of 0337. ActionMesh and TripoSG's package are installed from ActionMesh's repository at one
  commit. ActionMesh names no versions but two upper bounds, so the environment pins them, with the farm's torch 2.14.1.
- **rnd only, by the licence rule**: its weights carry `fair-noncommercial-research-license`, which
  `production-cleared-licences` doesn't take. docs/licences.md says why.
- **The mesh goes through the farm's arrays both ways** (0269, 0273), not ActionMesh's GLB: any format the farm reads
  can be animated, units and up axis stay the farm's, and a mesh from a USD goes back to its own prims (0282), to layer
  over its file with its UVs and materials. It is written as a cache of points, which is exact; the GLB's skin holds
  four joints a point and is an approximation.
- **The matte is an input**, read at the plate's frames (`match`), which any masking workflow of the farm makes. RMBG-1.4
  is left out: it is for flat backgrounds and is another non-commercial model. A plate of PNGs that has its own alpha
  needs no matte.
- **Meshes only.** The farm has no format, reader or publish for animated Gaussians, and they need `gsplat` and
  TripoSplat's weights.
- **`diso` is stood in for** by a module of that name in the process, which does the one call TripoSG makes with
  scikit-image's marching cubes on the CPU. Only making a mesh needs it. The surface is the same volume's, with other
  triangles, and is thinned to the job's face count afterwards as ActionMesh does. An installed `diso` is used instead.
- **The task is Motion**, whose description now takes in a mesh's motion from a plate.

## Consequences

- Nothing made with it may go into a show. Whether a studio's own tests on `rnd` are the "noncommercial research" the
  licence means is legal's to say.
- The motion is in the mesh's own space. ActionMesh knows no camera: a moving camera is taken for the subject's motion,
  and nothing lines the mesh up with the plate.
- Tested on a CPU: ActionMesh's own pipeline, in the environment as locked, with small random weights, through this
  process, for a given mesh, with Low GPU memory, and for a made one, whose marching cubes ran at full size. Unproven:
  Meta's weights, a GPU, and how much of the card it needs.
- Not built: 3D Gaussians, the skinned GLB, and ActionMesh's decoupling of a mesh's identity from its pose.
