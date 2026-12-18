# 0357. Kimodo's takes are resampled with the farm's own slerp, and the Maya scene is Euler-filtered

Date: 2026-12-18. Status: accepted.

## Context

Peter's first Kimodo takes (24 fps) showed bones coming and going in Maya. Their `.npz` had NaN on 50 to 60 of the 77
joints on every frame: Kimodo's `resample_motion_dict_to_kimodo_fps` (e1c219c) slerps with `sin(angle)` clamped to
1e-8, so a joint that doesn't move between two frames gets a zero quaternion and a NaN rotation matrix. The BVH's
Euler angles also flipped between frames (a forearm from 175 to -6 degrees), which Maya's curves spin through.

## Decision

- `run.py` resamples Kimodo's 30 fps itself: the same frame plan as Kimodo's, a numpy slerp that blends nearly equal
  rotations linearly and normalises, then Kimodo's `complete_motion_dict`. Kimodo's resampler is not called.
- A take with a NaN or infinite value, in Kimodo's output or after resampling, is refused, not written.
- `maya_scene.py` refuses a BVH with NaN or inf, and Euler-filters each joint's rotations: of the equal rotations
  (each angle plus or minus 360, and first + 180, 180 - second, third + 180), the nearest to the frame before, from
  the rest pose's zeros. The BVH stays as Kimodo's writer makes it.

## Consequences

When Kimodo fixes its slerp upstream, the farm's can stay: it is the same plan, and the test of a still joint holds
either way.
