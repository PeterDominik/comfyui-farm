"""Depth Anything 3's shot as geometry in metres (decision 0271): three farm nodes that take
Run Depth Anything 3's multi-view result (DA3-Small or -Base: a camera for every frame and a
depth that holds from frame to frame, in a scale of its own) to a camera, a point cloud, a
mesh and a depth that line up, in metres.

- **AI Farm Sample Frames** picks a few frames spread over the shot, and the frame the mesh is
  made of, for DA3 Metric-Large to look at one by one.
- **AI Farm DA3 Metres** finds how many metres one of the shot's units is and scales the shot
  by it. DA3 Metric-Large's output times the focal length in pixels of the image it saw, over
  300, is metres (Depth Anything 3's README); the focal length is the one the shot's own
  camera has for that frame. A frame's ratio is the median, over its confident pixels outside
  the sky, of those metres over the shot's depth; the shot's factor is the median of the
  frames' ratios. It multiplies the depth and the camera's moves alike, so they stay lined up.
  The depth also comes out as an image in the studio's scene unit, for the EXRs. When the
  frames disagree by more than a quarter the scale is called a guess; when none can be read
  the shot stays in DA3's own units. Either is said in the camera's note and warned of.
- **AI Farm Save DA3 Geometry** leaves the farm's arrays (comfyfarm/adapters/geometry_out.py:
  metres, Y up, cameras looking down -Z) in the job's folder, as <prefix>_camera.npz,
  <prefix>_cloud.npz and <prefix>_mesh.npz, each with a .json note. The farm's adapter writes
  the USD, PLY and Nuke files from them in the studio's unit.

Axes. DA3's are OpenCV's (x right, y down, looking down +z). The farm's are y up with cameras
looking down -z, so the world is turned 180 degrees about x, as ComfyUI's own DA3 mesh is.

Lens. DA3 gives each frame's intrinsics in the pixels of the image it ran on (the working
size, each side a multiple of 14), while its depth is at the plate's size. The focal length
is taken to the plate's size, one for both directions, with the principal point at the
centre; the same lens unprojects the cloud and the mesh, so a point seen through the written
camera falls on the pixel it came from.

The cloud is every Nth pixel of the sampled frames, without the sky (Metric-Large says where
it is) and each frame's least confident quarter. The mesh is one frame's depth as a surface
seen from its camera, with the plate's colours and uvs, left open where the depth jumps: for
projection and layout, not a closed model of the set.

Numpy only, besides torch's tensors."""
import json
import math
import os

import numpy as np

AXES = np.diag([1.0, -1.0, -1.0])       # OpenCV <-> the farm's arrays (glTF, USD, Nuke): y and z flipped
PATCH = 14                              # DA3 sees images whose sides are multiples of it
METRIC_FOCAL = 300.0                    # DA3 Metric-Large: output x focal length in pixels / 300 = metres
GRID = 4                                # the scale reads every 4th pixel each way: plenty for a median
ENOUGH = 200                            # the pixels a sampled frame needs left for its ratio to count
GUESS = 0.25                            # sampled frames further than this from the scale: it is a guess
LEAST_CONFIDENT = 0.25                  # the share of a frame's pixels a cloud leaves out
BREAK = 0.04                            # a mesh cell is left open when its corners' depths differ by more than
                                        # this share for each pixel it spans (never more than half): a jump
NAMES = ("camera", "cloud", "mesh")     # the outputs it leaves, as the definition names them


def _array(x, dtype=np.float64) -> np.ndarray:
    if hasattr(x, "detach"):                # a torch tensor
        x = x.detach().float().cpu().numpy()
    return np.asarray(x, dtype=dtype)


def _copy(x):
    return x.clone() if hasattr(x, "clone") else np.array(x, copy=True)


# ---------------------------------------------------------------- frames
def parse_frames(text: str, count: int) -> list[int]:
    """AI Farm Load Images' frame_numbers ("1001,1002,..." or one a line), else 1..count."""
    nums = [int(x) for x in str(text or "").replace(",", " ").split() if x.lstrip("-").isdigit()]
    return nums if len(nums) == count else list(range(1, count + 1))


def frame_index(frames: list[int], wanted: int) -> int:
    """Where a frame of the shot is among its frames, by its number; 0: the middle one."""
    if not wanted:
        return len(frames) // 2
    if wanted not in frames:
        raise ValueError(f"The mesh's frame {wanted} isn't one of the shot's ({frames[0]}-{frames[-1]}): give one "
                         f"of them, or 0 for the middle frame.")
    return frames.index(wanted)


def sample(total: int, count: int, include: int | None = None) -> list[int]:
    """`count` of `total` frames spread evenly, the first and the last among them, and
    `include` whatever the count."""
    n = max(1, min(int(count), total))
    picked = {total // 2} if n == 1 else {int(round(i * (total - 1) / (n - 1))) for i in range(n)}
    if include is not None:
        picked.add(include)
    return sorted(picked)


def parse_picked(text: str, total: int) -> list[int]:
    """AI Farm Sample Frames' `picked` ("0,7,14"): which of the shot's frames, counted from 0."""
    try:
        picked = [int(x) for x in str(text or "").replace(",", " ").split()]
    except ValueError:
        picked = []
    if not picked or any(b <= a for a, b in zip(picked, picked[1:])) or picked[0] < 0 or picked[-1] >= total:
        raise ValueError(f"`picked` needs to be AI Farm Sample Frames' own output for this shot ({total} frames), "
                         f"not {str(text)[:60]!r}.")
    return picked


# ---------------------------------------------------------------- the lens and the cameras
def _to_patch(x: int) -> int:
    down = (x // PATCH) * PATCH
    up = down + PATCH
    return up if abs(up - x) <= abs(x - down) else down


def processed_size(height: int, width: int, resolution: int, method: str = "upper_bound_resize") -> tuple[int, int]:
    """The (height, width) Run Depth Anything 3 scales an image to before the model sees it,
    as ComfyUI works it out (comfy/ldm/depth_anything_3/preprocess.py): the longer side to
    `resolution` (the shorter, for lower_bound_resize), each side to the nearest multiple of 14."""
    scale = resolution / float(max(height, width) if method == "upper_bound_resize" else min(height, width))
    return max(1, _to_patch(int(round(height * scale)))), max(1, _to_patch(int(round(width * scale))))


def _shot(geometry: dict, who: str) -> tuple[np.ndarray, np.ndarray]:
    """A multi-view DA3_GEOMETRY's (frames, 3, 4) world-to-camera matrices and (frames, 3, 3)
    intrinsics, checked."""
    if not isinstance(geometry, dict) or geometry.get("mode") != "multiview" or "extrinsics" not in geometry \
            or "intrinsics" not in geometry:
        raise ValueError(f"{who} needs Run Depth Anything 3 in multiview mode (DA3-Small or -Base): mono mode "
                         f"solves no camera.")
    e, k = _array(geometry["extrinsics"])[0], _array(geometry["intrinsics"])[0]
    if not (np.isfinite(e).all() and np.isfinite(k).all()):
        raise ValueError("Depth Anything 3's camera has values that aren't numbers: its pose estimation failed on "
                         "this shot. Try the other pose method, or fewer frames.")
    return e, k


def cameras(extrinsics, intrinsics, height: int, width: int, resolution: int,
            method: str = "upper_bound_resize") -> tuple[np.ndarray, np.ndarray]:
    """Each frame's camera as the farm's arrays have it: (frames, 4, 4) camera-to-world
    matrices, y up, looking down -z, and (frames,) focal lengths in pixels of the
    height x width image the depth is. extrinsics: (frames, 3, 4) world-to-camera [R|t],
    OpenCV axes; intrinsics: (frames, 3, 3), in pixels of the image the model ran on."""
    e, k = _array(extrinsics), _array(intrinsics)
    # The nearest rotation to each: DA3's are rotations to a few decimals, and a USD camera
    # that shears is refused.
    u, _, vt = np.linalg.svd(e[:, :3, :3])
    flip = np.linalg.det(u @ vt) < 0
    u[flip, :, -1] *= -1
    r_c2w = (u @ vt).transpose(0, 2, 1)
    centre = -np.einsum("sij,sj->si", r_c2w, e[:, :3, 3])
    m = np.tile(np.eye(4), (e.shape[0], 1, 1))
    m[:, :3, :3] = AXES @ r_c2w @ AXES
    m[:, :3, 3] = centre @ AXES
    ph, pw = processed_size(height, width, resolution, method)
    focal = 0.5 * (k[:, 0, 0] * width / pw + k[:, 1, 1] * height / ph)
    if not (focal > 0).all():
        raise ValueError("Depth Anything 3's camera has no lens (a focal length of 0 or less): its pose estimation "
                         "failed on this shot. Try the other pose method.")
    return m, focal


def points_of(depth: np.ndarray, focal: float, camera: np.ndarray, rows: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """Where the pixels (rows x cols) of one frame's depth are in the world: (rows, cols, 3).
    The depth is along the lens axis; a pixel is seen through its centre."""
    height, width = depth.shape
    z = depth[np.ix_(rows, cols)].astype(np.float64)
    x = (cols + 0.5 - width / 2.0) / focal
    y = -(rows + 0.5 - height / 2.0) / focal
    seen = np.stack([x[None, :] * z, y[:, None] * z, -z], axis=-1)
    return seen @ camera[:3, :3].T + camera[:3, 3]


# ---------------------------------------------------------------- metres
def find_scale(shot: dict, metric: dict, picked: list[int], metric_focal: float = METRIC_FOCAL) -> dict:
    """How many metres one of the shot's units is: {scale (None: none found), disagreement,
    frames (how many sampled frames counted), sampled}."""
    _e, k = _shot(shot, "AI Farm DA3 Metres")
    if len(metric["depth"]) != len(picked):
        raise ValueError(f"AI Farm DA3 Metres: `picked` names {len(picked)} frame(s) and the metric depth has "
                         f"{len(metric['depth'])}: wire both from the same AI Farm Sample Frames.")
    conf, sky = shot.get("confidence"), metric.get("sky")
    ratios = []
    for j, i in enumerate(picked):
        own = _array(shot["depth"][i], np.float32)[::GRID, ::GRID]
        raw = _array(metric["depth"][j], np.float32)[::GRID, ::GRID]
        if own.shape != raw.shape:
            raise ValueError(f"AI Farm DA3 Metres: the metric depth is {raw.shape} and the shot's {own.shape} at "
                             f"every {GRID}th pixel: run both on the same images.")
        # The focal length of the image the metric model saw: the shot's own camera's, which is
        # in those pixels when both models run at the same working size.
        metres = raw * (0.5 * (k[i, 0, 0] + k[i, 1, 1]) / metric_focal) if metric_focal > 0 else raw
        keep = np.isfinite(own) & np.isfinite(metres) & (own > 0) & (metres > 0)
        if sky is not None:
            keep &= _array(sky[j], np.float32)[::GRID, ::GRID] < 0.5
        if conf is not None and keep.any():
            c = _array(conf[i], np.float32)[::GRID, ::GRID]
            keep &= c >= np.median(c[keep])                 # the more confident half
        if keep.sum() >= ENOUGH:
            ratios.append(float(np.median(metres[keep] / own[keep])))
    if not ratios:
        return {"scale": None, "disagreement": None, "frames": 0, "sampled": len(picked)}
    scale = float(np.median(ratios))
    return {"scale": scale, "disagreement": float(max(abs(r / scale - 1.0) for r in ratios)), "frames": len(ratios),
            "sampled": len(picked)}


def to_metres(shot: dict, metric: dict, picked: list[int], scene_unit: float = 1.0,
              metric_focal: float = METRIC_FOCAL):
    """The shot scaled to metres (its depth and its cameras' places; `metres` says how), and
    its depth in the studio's scene unit as a one-channel image."""
    found = find_scale(shot, metric, picked, metric_focal)
    scale = found["scale"] or 1.0
    out = dict(shot)
    if scale != 1.0:
        out["depth"] = shot["depth"] * scale
        moved = _copy(shot["extrinsics"])
        moved[..., :3, 3] *= scale          # the world scaled: a world-to-camera [R|t]'s t scales with it
        out["extrinsics"] = moved
    out["metres"] = found
    unit = float(scene_unit) if scene_unit and scene_unit > 0 else 1.0
    depth = out["depth"] if unit == 1.0 else out["depth"] / unit
    return out, depth[..., None]


def said_of_scale(found: dict | None) -> tuple[str, str | None]:
    """The scale in a sentence for the camera's record, and the job's warning when it is a
    guess or there is none."""
    what = "Depth Anything 3 camera, point cloud, mesh and depth"
    fix = "Measure something whose size you know and rescale all four together."
    if not found:
        return "In Depth Anything 3's own units, not metres.", None
    if not found.get("scale"):
        return ("In Depth Anything 3's own units, not metres: no scale was found.",
                f"No scale was found for the {what}: none of the {found['sampled']} sampled frame(s) had enough "
                f"confident pixels outside the sky. They are in its own units, not metres. {fix}")
    apart = found["disagreement"]
    agree = f", which agree within {max(1, math.ceil(apart * 100 - 1e-6))}%." if found["frames"] > 1 else "."
    note = (f"In metres: Depth Anything 3's own scale times {found['scale']:.4g}, by DA3 Metric-Large's depth of "
            f"{found['frames']} frame(s){agree}")
    if apart > GUESS:
        return note, (f"The scale of the {what} is a guess: the {found['frames']} sampled frames disagree by "
                      f"{round(apart * 100)}% on how many metres one of its units is. {fix}")
    return note, None


# ---------------------------------------------------------------- the cloud and the mesh
def _grid(height: int, width: int, most: int) -> tuple[int, np.ndarray, np.ndarray]:
    """Every Nth pixel each way, so that no more than `most` are taken: N, the rows, the columns."""
    step = max(1, math.ceil(math.sqrt(height * width / max(1, most))))
    return step, np.arange(step // 2, height, step), np.arange(step // 2, width, step)


def _every(step: int) -> str:
    return {1: "every pixel", 2: "every 2nd pixel", 3: "every 3rd pixel"}.get(step, f"every {step}th pixel")


def _colours(image, rows, cols) -> np.ndarray:
    return (np.clip(_array(image, np.float32)[np.ix_(rows, cols)][..., :3], 0.0, 1.0) * 255.0).round().astype(np.uint8)


def cloud(geometry: dict, cams: np.ndarray, focal: np.ndarray, picked: list[int], sky=None,
          max_points: int = 2_000_000) -> dict:
    """The sampled frames' pixels as one point cloud: {points, colors, step}."""
    height, width = geometry["depth"].shape[1:3]
    step, rows, cols = _grid(height, width, max(1, max_points // len(picked)))
    conf, image = geometry.get("confidence"), geometry.get("image")
    points, colours = [], []
    for j, i in enumerate(picked):
        depth = _array(geometry["depth"][i], np.float32)
        z = depth[np.ix_(rows, cols)]
        keep = np.isfinite(z) & (z > 0)
        if sky is not None:
            keep &= _array(sky[j], np.float32)[np.ix_(rows, cols)] < 0.5
        if conf is not None and keep.any():
            c = _array(conf[i], np.float32)[np.ix_(rows, cols)]
            keep &= c >= np.quantile(c[keep], LEAST_CONFIDENT)
        if not keep.any():
            continue
        points.append(points_of(depth, focal[i], cams[i], rows, cols)[keep].astype(np.float32))
        colours.append(_colours(image[i], rows, cols)[keep] if image is not None else None)
    if not points:
        raise ValueError("Depth Anything 3 left no point to make a cloud of: every sampled frame is sky, or has no "
                         "depth. Check the shot it was given.")
    out = {"points": np.concatenate(points), "step": step}
    if all(c is not None for c in colours):
        out["colors"] = np.concatenate(colours)
    return out


def mesh(geometry: dict, cams: np.ndarray, focal: np.ndarray, index: int, sky=None,
         max_points: int = 1_000_000) -> dict:
    """One frame's depth as a surface seen from its camera: {points, faces, uvs, colors, step}.
    Four-sided faces, counter-clockwise seen from the camera, none across a jump in depth."""
    height, width = geometry["depth"].shape[1:3]
    step, rows, cols = _grid(height, width, max_points)
    depth = _array(geometry["depth"][index], np.float32)
    z = depth[np.ix_(rows, cols)]
    ok = np.isfinite(z) & (z > 0)
    if sky is not None:
        ok &= _array(sky, np.float32)[np.ix_(rows, cols)] < 0.5
    safe = np.where(ok, z, 1.0)
    corners = (safe[:-1, :-1], safe[1:, :-1], safe[1:, 1:], safe[:-1, 1:])      # each cell's, round from top left
    whole = ok[:-1, :-1] & ok[1:, :-1] & ok[1:, 1:] & ok[:-1, 1:] \
        & (np.maximum.reduce(corners) <= np.minimum.reduce(corners) * (1.0 + min(0.5, BREAK * step)))
    number = np.arange(z.size).reshape(z.shape)
    faces = np.stack([number[:-1, :-1][whole], number[1:, :-1][whole], number[1:, 1:][whole],
                      number[:-1, 1:][whole]], axis=1)
    if not len(faces):
        raise ValueError("The mesh's frame has no surface to make a mesh of: it is all sky, or its depth jumps "
                         "everywhere. Pick another frame.")
    used = np.unique(faces)                 # only the points a face uses, numbered again
    again = np.full(z.size, -1, dtype=np.int64)
    again[used] = np.arange(len(used))
    r, c = np.divmod(used, z.shape[1])
    out = {"points": points_of(depth, focal[index], cams[index], rows, cols).reshape(-1, 3)[used].astype(np.float32),
           "faces": again[faces].astype(np.int32),
           "uvs": np.stack([(cols[c] + 0.5) / width, 1.0 - (rows[r] + 0.5) / height], axis=1).astype(np.float32),
           "step": step}
    if geometry.get("image") is not None:
        out["colors"] = _colours(geometry["image"][index], rows, cols).reshape(-1, 3)[used]
    return out


# ---------------------------------------------------------------- leaving the arrays
def _leave(folder: str, prefix: str, name: str, arrays: dict, note: str, warning: str | None = None) -> str:
    """<prefix>_<name>.npz and, beside it, <prefix>_<name>.json with what to say of it."""
    path = os.path.join(folder, f"{prefix}_{name}.npz")
    with open(path + ".part", "wb") as f:
        np.savez(f, **arrays)
    os.replace(path + ".part", path)
    said = os.path.join(folder, f"{prefix}_{name}.json")
    with open(said + ".part", "w", encoding="utf-8") as f:
        json.dump({"note": note, **({"warning": warning} if warning else {})}, f)
    os.replace(said + ".part", said)
    return path


def save_geometry(geometry: dict, folder: str, prefix: str, resolution: int, frame_numbers: str = "",
                  picked: str = "", sky_geometry: dict | None = None, mesh_frame: int = 0,
                  max_points: int = 2_000_000, mesh_points: int = 1_000_000,
                  resize_method: str = "upper_bound_resize") -> list[str]:
    """Write the shot's camera, point cloud and mesh as the farm's arrays into `folder`; the
    paths of the three .npz files."""
    e, k = _shot(geometry, "AI Farm Save DA3 Geometry")
    count = e.shape[0]
    height, width = (int(x) for x in geometry["depth"].shape[1:3])
    frames = parse_frames(frame_numbers, count)
    cams, focal = cameras(e, k, height, width, resolution, resize_method)
    index = frame_index(frames, mesh_frame)
    chosen = parse_picked(picked, count) if str(picked or "").strip() else sample(count, 16, index)
    sky = (sky_geometry or {}).get("sky")
    if sky is not None and len(sky) != len(chosen):
        raise ValueError(f"AI Farm Save DA3 Geometry: `picked` names {len(chosen)} frame(s) and sky_geometry has "
                         f"{len(sky)}: wire both from the same AI Farm Sample Frames.")
    points = cloud(geometry, cams, focal, chosen, sky, max_points)
    surface = mesh(geometry, cams, focal, index, sky[chosen.index(index)] if sky is not None and index in chosen
                   else None, mesh_points)
    scale, warning = said_of_scale(geometry.get("metres"))
    os.makedirs(folder, exist_ok=True)
    shot = f"{frames[0]}-{frames[-1]}"
    no_sky, at_sky = ("the sky and ", " and at the sky") if sky is not None else ("", "")
    return [
        _leave(folder, prefix, "camera", {
            "camera_to_world": cams, "focal_px": focal, "width": width, "height": height,
            "frames": np.asarray(frames, dtype=np.int32)},
            f"Depth Anything 3's camera of {count} frame(s) ({shot}) at {width} x {height}. {scale}", warning),
        _leave(folder, prefix, "cloud", {key: v for key, v in points.items() if key != "step"},
               f"{len(points['points'])} points from {len(chosen)} of the shot's frames ({shot}), "
               f"{_every(points['step'])} each way, without {no_sky}each frame's least confident quarter. {scale}"),
        _leave(folder, prefix, "mesh", {key: v for key, v in surface.items() if key != "step"},
               f"Frame {frames[index]}'s depth as a surface seen from its camera, {_every(surface['step'])} each "
               f"way, with the plate's colours and uvs; open where the depth jumps{at_sky}. {scale}"),
    ]


# ---------------------------------------------------------------- the nodes
class ComfyFarmSampleFrames:
    """A few of a shot's frames, spread evenly over it, for a model that looks at them one by
    one; `picked` says which they are."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "count": ("INT", {"default": 16, "min": 1, "max": 64,
                                  "tooltip": "How many frames, the first and the last among them."}),
            },
            "optional": {
                "frame_numbers": ("STRING", {
                    "forceInput": True,
                    "tooltip": "AI Farm Load Images' frame_numbers: include_frame is one of them (else 1, 2, ...)."}),
                "include_frame": ("INT", {
                    "default": 0, "min": 0, "max": 9999999,
                    "tooltip": "A frame of the shot, by its number, that is among them whatever the count: the "
                               "one the mesh is made of. 0: the middle frame."}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("images", "picked")
    FUNCTION = "pick"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def pick(self, images, count, frame_numbers="", include_frame=0):
        total = len(images)
        picked = sample(total, count, frame_index(parse_frames(frame_numbers, total), include_frame))
        return (images[picked], ",".join(str(i) for i in picked))


class ComfyFarmDA3Metres:
    """Scale Depth Anything 3's multi-view shot to metres by DA3 Metric-Large's depth of the
    sampled frames; the depth comes out in the studio's scene unit too, for the EXRs."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "da3_geometry": ("DA3_GEOMETRY", {"tooltip": "The shot: Run Depth Anything 3 in multiview mode."}),
                "metric_geometry": ("DA3_GEOMETRY", {
                    "tooltip": "DA3 Metric-Large in mono mode on AI Farm Sample Frames' images, at the same "
                               "resolution and resize method as the shot."}),
                "picked": ("STRING", {"forceInput": True, "tooltip": "AI Farm Sample Frames' picked."}),
                "scene_unit": ("FLOAT", {
                    "default": 1.0, "min": 0.0001, "max": 1000.0, "step": 0.0001,
                    "tooltip": "The size of one studio unit in metres (the farm sets it per job): the depth "
                               "image is in these units. The geometry stays in metres for the farm's adapter."}),
                "metric_focal": ("FLOAT", {
                    "default": METRIC_FOCAL, "min": 0.0, "max": 10000.0,
                    "tooltip": "DA3 Metric-Large's output times the focal length in pixels over this is metres "
                               "(300, by its README). 0: its output is metres as it is."}),
            },
        }

    RETURN_TYPES = ("DA3_GEOMETRY", "IMAGE")
    RETURN_NAMES = ("da3_geometry", "depth")
    FUNCTION = "scale"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def scale(self, da3_geometry, metric_geometry, picked, scene_unit=1.0, metric_focal=METRIC_FOCAL):
        chosen = parse_picked(picked, len(da3_geometry["depth"]))
        return to_metres(da3_geometry, metric_geometry, chosen, scene_unit, metric_focal)


class ComfyFarmSaveDA3Geometry:
    """Leave Depth Anything 3's camera, a point cloud of the sampled frames and one frame's mesh
    as the farm's arrays in the job's folder; the farm writes the USD, PLY and Nuke files."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "da3_geometry": ("DA3_GEOMETRY", {"tooltip": "The shot, from AI Farm DA3 Metres."}),
                "output_path": ("STRING", {
                    "default": "",
                    "tooltip": "Folder to write into (the farm sets it per job). Empty = ComfyUI's output folder."}),
                "filename_prefix": ("STRING", {
                    "default": "geometry",
                    "tooltip": "Written as <prefix>_camera.npz, <prefix>_cloud.npz and <prefix>_mesh.npz."}),
                "resolution": ("INT", {
                    "default": 504, "min": 140, "max": 2520, "step": PATCH,
                    "tooltip": "The resolution Run Depth Anything 3 ran the shot at: its camera's lens is in "
                               "those pixels."}),
            },
            "optional": {
                "frame_numbers": ("STRING", {
                    "forceInput": True,
                    "tooltip": "AI Farm Load Images' frame_numbers: the camera is keyed on them (else 1, 2, ...)."}),
                "picked": ("STRING", {
                    "forceInput": True,
                    "tooltip": "AI Farm Sample Frames' picked: the frames the cloud is made of (else 16 of them)."}),
                "sky_geometry": ("DA3_GEOMETRY", {
                    "tooltip": "DA3 Metric-Large's result on the picked frames: its sky is left out."}),
                "mesh_frame": ("INT", {"default": 0, "min": 0, "max": 9999999,
                                       "tooltip": "The frame the mesh is made of, by its number. 0: the middle one."}),
                "max_points": ("INT", {"default": 2_000_000, "min": 1000, "max": 50_000_000,
                                       "tooltip": "The most points the cloud holds."}),
                "mesh_points": ("INT", {"default": 1_000_000, "min": 1000, "max": 20_000_000,
                                        "tooltip": "The most points the mesh holds."}),
                "resize_method": (["upper_bound_resize", "lower_bound_resize"], {
                    "default": "upper_bound_resize", "tooltip": "As Run Depth Anything 3's."}),
            },
        }

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def save(self, da3_geometry, output_path, filename_prefix, resolution, frame_numbers="", picked="",
             sky_geometry=None, mesh_frame=0, max_points=2_000_000, mesh_points=1_000_000,
             resize_method="upper_bound_resize"):
        folder = (output_path or "").strip()
        if not folder:
            import folder_paths
            folder = folder_paths.get_output_directory()
        wrote = save_geometry(da3_geometry, folder, filename_prefix or "geometry", resolution, frame_numbers, picked,
                              sky_geometry, mesh_frame, max_points, mesh_points, resize_method)
        return {"ui": {"text": [os.path.basename(p) for p in wrote]}}
