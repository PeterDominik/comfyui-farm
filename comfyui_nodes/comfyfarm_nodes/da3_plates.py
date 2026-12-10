"""Depth Anything 3 on several plates at once (decision 0294): the farm nodes that put two to
four plates into one multi-view run and take the result apart again, plate by plate.

Depth Anything 3 takes any number of views of a scene, with no camera known, and solves every
view's camera in one world (its paper: "from an arbitrary number of visual inputs"). Run Depth
Anything 3 takes one batch of images of one size, so:

- **AI Farm Join Plates** puts the plates in one batch on a canvas of plate A's size. Another
  plate is scaled to fit inside it, its shape kept, and centred, with black around it when its
  shape is not A's; the same lens then sees it, with its centre at the canvas's centre. It says
  where each plate is in the batch (`plates`, JSON): its frames, their numbers and its box.
- **AI Farm Sample Plates** picks frames from every plate for DA3 Metric-Large, and plate A's
  mesh frame among them.
- **AI Farm DA3 Plates Metres** clears the depth outside each plate's box (DA3's depth of the
  black is made up) and scales the run to metres as AI Farm DA3 Metres does (da3_geometry.py).
- **AI Farm Plate Frames** takes one plate's frames back out of the batch, at its box: plate
  A's depth for the EXRs.
- **AI Farm Save DA3 Plates** leaves a camera for each plate (camera_a ... camera_d), one point
  cloud of the sampled frames of every plate and plate A's mesh, as the farm's arrays.

Numpy only, besides torch's tensors."""
import json

import numpy as np

from . import da3_geometry as DG

LETTERS = "abcd"
MOST = 300                              # frames of all the plates together, as da3_shot_camera's one plate
NAMES = ("camera_a", "camera_b", "camera_c", "camera_d", "cloud", "mesh")


# ---------------------------------------------------------------- where each plate is
def fit(height: int, width: int, canvas_h: int, canvas_w: int) -> list[int]:
    """The box [top, left, height, width] a plate of height x width takes on the canvas: as
    large as fits with its shape kept, centred; what is left either side is even, so its centre
    is the canvas's own."""
    s = min(canvas_h / height, canvas_w / width)
    h, w = max(1, min(canvas_h, round(height * s))), max(1, min(canvas_w, round(width * s)))
    h -= (canvas_h - h) % 2
    w -= (canvas_w - w) % 2
    return [(canvas_h - h) // 2, (canvas_w - w) // 2, max(1, h), max(1, w)]


def layout(sizes: list, counts: list[int], numbers: list[str]) -> dict:
    """Where each plate is in the joined batch. sizes: each plate's (height, width); counts:
    its frames, 0 for a plate not given; numbers: AI Farm Load Images' frame_numbers."""
    given = [i for i, n in enumerate(counts) if n]
    if not given or given[0] != 0 or len(given) < 2:
        raise ValueError("Depth Anything 3 on several plates needs plate A and at least one more: give plate B.")
    canvas_h, canvas_w = (int(x) for x in sizes[0])
    plates, start = [], 0
    for i in given:
        h, w = (int(x) for x in sizes[i])
        plates.append({"name": LETTERS[i], "start": start, "count": int(counts[i]),
                       "frames": DG.parse_frames(numbers[i], int(counts[i])), "size": [h, w],
                       "box": [0, 0, canvas_h, canvas_w] if i == 0 else fit(h, w, canvas_h, canvas_w)})
        start += int(counts[i])
    if start > MOST:
        told = ", ".join(f"{p['name'].upper()} {p['count']}" for p in plates)
        raise ValueError(f"The plates have {start} frames together ({told}), and Depth Anything 3 takes at most "
                         f"{MOST} at once: give each a shorter range.")
    return {"height": canvas_h, "width": canvas_w, "plates": plates}


def read_layout(text: str) -> dict:
    try:
        out = json.loads(text)
        out["plates"][0]["box"]
        return out
    except (TypeError, ValueError, KeyError, IndexError):
        raise ValueError(f"`plates` needs to be AI Farm Join Plates' own output, not {str(text)[:60]!r}.") from None


def plate(lay: dict, name: str) -> dict:
    found = next((p for p in lay["plates"] if p["name"] == str(name).lower()), None)
    if found is None:
        given = ", ".join(p["name"].upper() for p in lay["plates"])
        raise ValueError(f"There is no plate {str(name).upper()} in this run: it has {given}.")
    return found


def outside(lay: dict) -> np.ndarray:
    """(frames, height, width): True where a frame's pixel is outside its plate's box."""
    out = np.ones((sum(p["count"] for p in lay["plates"]), lay["height"], lay["width"]), dtype=bool)
    for p in lay["plates"]:
        top, left, h, w = p["box"]
        out[p["start"]:p["start"] + p["count"], top:top + h, left:left + w] = False
    return out


def sample_plates(lay: dict, count: int, mesh_frame: int = 0) -> list[int]:
    """`count` frames of the joined batch shared among the plates by their length, at least two
    of each (one of a single-frame plate), spread evenly over each, plate A's mesh frame among
    them. Counted from 0 in the batch."""
    total = sum(p["count"] for p in lay["plates"])
    picked = []
    for p in lay["plates"]:
        n = min(p["count"], max(2, round(int(count) * p["count"] / total)))
        include = DG.frame_index(p["frames"], mesh_frame) if p["name"] == "a" else None
        picked += [p["start"] + i for i in DG.sample(p["count"], n, include)]
    return sorted(set(picked))


# ---------------------------------------------------------------- images, torch's or numpy's
def _resize(images, h: int, w: int):
    if images.shape[1] == h and images.shape[2] == w:
        return images
    if hasattr(images, "permute"):          # a torch tensor (frames, height, width, channels)
        import torch.nn.functional as F
        return F.interpolate(images.permute(0, 3, 1, 2), size=(h, w), mode="bilinear", align_corners=False,
                             antialias=True).permute(0, 2, 3, 1)
    rows = ((np.arange(h) + 0.5) * images.shape[1] / h).astype(int)
    cols = ((np.arange(w) + 0.5) * images.shape[2] / w).astype(int)
    return images[:, rows][:, :, cols]


def _on_canvas(images, box: list[int], height: int, width: int):
    top, left, h, w = box
    scaled = _resize(images, h, w)
    if (h, w) == (height, width):
        return scaled
    shape = (images.shape[0], height, width, images.shape[3])
    canvas = images.new_zeros(shape) if hasattr(images, "new_zeros") else np.zeros(shape, dtype=images.dtype)
    canvas[:, top:top + h, left:left + w] = scaled
    return canvas


def _join(batches: list):
    if hasattr(batches[0], "permute"):
        import torch
        return torch.cat(batches, 0)
    return np.concatenate(batches, 0)


def join(images: list, numbers: list[str]):
    """The plates (None or an empty frame_numbers: not given) in one batch on plate A's canvas,
    and where each is."""
    counts = [0 if im is None or not str(n or "").strip() else len(im) for im, n in zip(images, numbers)]
    sizes = [(im.shape[1], im.shape[2]) if im is not None else (0, 0) for im in images]
    lay = layout(sizes, counts, [str(n or "") for n in numbers])
    batch = _join([_on_canvas(images[LETTERS.index(p["name"])], p["box"], lay["height"], lay["width"])
                   for p in lay["plates"]])
    return batch, lay


def crop(images, lay: dict, name: str):
    """One plate's frames out of the joined batch (or anything frame for frame like it), at its box."""
    p = plate(lay, name)
    top, left, h, w = p["box"]
    return images[p["start"]:p["start"] + p["count"], top:top + h, left:left + w]


def clear_outside(geometry: dict, lay: dict) -> dict:
    """The run with its depth 0 outside each plate's box: what DA3 made of the black around a
    plate is no depth, so the scale, the cloud and the mesh leave it out."""
    depth = geometry["depth"]
    if tuple(depth.shape[:3]) != (sum(p["count"] for p in lay["plates"]), lay["height"], lay["width"]):
        raise ValueError(f"The depth is {tuple(depth.shape[:3])} and the joined plates "
                         f"{(sum(p['count'] for p in lay['plates']), lay['height'], lay['width'])}: run Depth Anything "
                         f"3 on AI Farm Join Plates' images, with `plates` from the same node.")
    mask = outside(lay)
    if not mask.any():
        return geometry
    out = dict(geometry)
    if hasattr(depth, "masked_fill"):
        import torch
        out["depth"] = depth.masked_fill(torch.from_numpy(mask).to(depth.device), 0.0)
    else:
        out["depth"] = np.where(mask, 0.0, depth).astype(depth.dtype)
    return out


# ---------------------------------------------------------------- leaving the arrays
def save_plates(geometry: dict, lay: dict, folder: str, prefix: str, resolution: int, picked: str = "",
                sky_geometry: dict | None = None, mesh_frame: int = 0, max_points: int = 2_000_000,
                mesh_points: int = 1_000_000, resize_method: str = "upper_bound_resize") -> list[str]:
    """A camera for each plate, one cloud of the sampled frames of all of them and plate A's
    mesh, as the farm's arrays in `folder`; the paths of the .npz files."""
    import os
    geometry = clear_outside(geometry, lay)
    e, k = DG._shot(geometry, "AI Farm Save DA3 Plates")
    count, height, width = e.shape[0], lay["height"], lay["width"]
    cams, focal = DG.cameras(e, k, height, width, resolution, resize_method)
    a = plate(lay, "a")
    index = DG.frame_index(a["frames"], mesh_frame)
    chosen = DG.parse_picked(picked, count) if str(picked or "").strip() else sample_plates(lay, 16, mesh_frame)
    sky = (sky_geometry or {}).get("sky")
    if sky is not None and len(sky) != len(chosen):
        raise ValueError(f"AI Farm Save DA3 Plates: `picked` names {len(chosen)} frame(s) and sky_geometry has "
                         f"{len(sky)}: wire both from the same AI Farm Sample Plates.")
    points = DG.cloud(geometry, cams, focal, chosen, sky, max_points)
    surface = DG.mesh(geometry, cams, focal, index, sky[chosen.index(index)] if sky is not None and index in chosen
                      else None, mesh_points)
    scale, warning = DG.said_of_scale(geometry.get("metres"))
    os.makedirs(folder, exist_ok=True)
    names = [p["name"].upper() for p in lay["plates"]]
    wrote = []
    for p in lay["plates"]:
        s, n = p["start"], p["count"]
        top, left, h, w = p["box"]
        others = [x for x in names if x != p["name"].upper()]
        # The box's size on the canvas: the lens is in the canvas's pixels, and the box's centre is
        # the canvas's, so the camera sees what the plate shows.
        wrote.append(DG._leave(folder, prefix, f"camera_{p['name']}", {
            "camera_to_world": cams[s:s + n], "focal_px": focal[s:s + n], "width": w, "height": h,
            "frames": np.asarray(p["frames"], dtype=np.int32)},
            f"Depth Anything 3's camera of plate {p['name'].upper()}, {n} frame(s) ({p['frames'][0]}-"
            f"{p['frames'][-1]}), solved with plate(s) {', '.join(others)} in one world. {scale}",
            warning if p["name"] == "a" else None))
    seen = ", ".join(f"{sum(1 for i in chosen if p['start'] <= i < p['start'] + p['count'])} of plate "
                     f"{p['name'].upper()}" for p in lay["plates"])
    no_sky = "the sky and " if sky is not None else ""
    wrote.append(DG._leave(folder, prefix, "cloud", {key: v for key, v in points.items() if key != "step"},
                           f"{len(points['points'])} points from {len(chosen)} frames ({seen}), "
                           f"{DG._every(points['step'])} each way, without {no_sky}each frame's least confident "
                           f"quarter. {scale}"))
    wrote.append(DG._leave(folder, prefix, "mesh", {key: v for key, v in surface.items() if key != "step"},
                           f"Plate A's frame {a['frames'][index]}'s depth as a surface seen from its camera, "
                           f"{DG._every(surface['step'])} each way, with the plate's colours and uvs; open where the "
                           f"depth jumps. {scale}"))
    return wrote


# ---------------------------------------------------------------- the nodes
_PLATES = ("STRING", {"forceInput": True, "tooltip": "AI Farm Join Plates' plates: where each plate is in the batch."})


class ComfyFarmJoinPlates:
    """Two to four plates in one batch for Run Depth Anything 3 in multiview mode, on a canvas
    of plate A's size; `plates` says where each is."""

    @classmethod
    def INPUT_TYPES(cls):
        def one(x):
            return {f"images_{x}": ("IMAGE",),
                    f"frame_numbers_{x}": ("STRING", {"forceInput": True,
                                                      "tooltip": f"Plate {x.upper()}'s AI Farm Load Images "
                                                                 f"frame_numbers (empty: not given)."})}
        return {"required": {**one("a"), **one("b")}, "optional": {**one("c"), **one("d")}}

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("images", "plates")
    FUNCTION = "join"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def join(self, images_a, frame_numbers_a, images_b, frame_numbers_b, images_c=None, frame_numbers_c="",
             images_d=None, frame_numbers_d=""):
        batch, lay = join([images_a, images_b, images_c, images_d],
                          [frame_numbers_a, frame_numbers_b, frame_numbers_c, frame_numbers_d])
        return (batch, json.dumps(lay))


class ComfyFarmSamplePlates:
    """A few frames of every plate, spread evenly over each, for a model that looks at them one
    by one; `picked` says which they are in the batch."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "plates": _PLATES,
                "count": ("INT", {"default": 16, "min": 2, "max": 64,
                                  "tooltip": "How many frames in all, shared among the plates by their length."}),
            },
            "optional": {
                "mesh_frame": ("INT", {"default": 0, "min": 0, "max": 9999999,
                                       "tooltip": "A frame of plate A, by its number, that is among them: the one "
                                                  "the mesh is made of. 0: its middle frame."}),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("images", "picked")
    FUNCTION = "pick"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def pick(self, images, plates, count, mesh_frame=0):
        picked = sample_plates(read_layout(plates), count, mesh_frame)
        return (images[picked], ",".join(str(i) for i in picked))


class ComfyFarmDA3PlatesMetres:
    """AI Farm DA3 Metres for joined plates: the depth outside each plate's box is cleared
    first, so the black around a plate counts for nothing."""

    @classmethod
    def INPUT_TYPES(cls):
        spec = DG.ComfyFarmDA3Metres.INPUT_TYPES()
        return {"required": {"da3_geometry": spec["required"]["da3_geometry"], "plates": _PLATES,
                             **{k: v for k, v in spec["required"].items() if k != "da3_geometry"}}}

    RETURN_TYPES = ("DA3_GEOMETRY", "IMAGE")
    RETURN_NAMES = ("da3_geometry", "depth")
    FUNCTION = "scale"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def scale(self, da3_geometry, plates, metric_geometry, picked, scene_unit=1.0, metric_focal=DG.METRIC_FOCAL):
        shot = clear_outside(da3_geometry, read_layout(plates))
        return DG.ComfyFarmDA3Metres().scale(shot, metric_geometry, picked, scene_unit, metric_focal)


class ComfyFarmPlateFrames:
    """One plate's frames out of the joined batch, at its own box: what was made of it alone."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "plates": _PLATES,
                             "plate": (list(LETTERS.upper()), {"default": "A"})}}

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "take"
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def take(self, images, plates, plate):
        return (crop(images, read_layout(plates), plate),)


class ComfyFarmSaveDA3Plates:
    """Leave a camera for each plate, a point cloud of every plate's sampled frames and plate
    A's mesh as the farm's arrays in the job's folder; the farm writes the USD, PLY and Nuke
    files."""

    @classmethod
    def INPUT_TYPES(cls):
        spec = DG.ComfyFarmSaveDA3Geometry.INPUT_TYPES()
        optional = {k: v for k, v in spec["optional"].items() if k != "frame_numbers"}
        optional["picked"] = ("STRING", {"forceInput": True, "tooltip": "AI Farm Sample Plates' picked."})
        optional["mesh_frame"] = ("INT", {"default": 0, "min": 0, "max": 9999999,
                                          "tooltip": "Plate A's frame the mesh is made of, by its number. 0: its "
                                                     "middle one."})
        required = dict(spec["required"])
        required["filename_prefix"] = ("STRING", {
            "default": "geometry",
            "tooltip": "Written as <prefix>_camera_a.npz (one a plate), <prefix>_cloud.npz and <prefix>_mesh.npz."})
        return {"required": {"da3_geometry": required.pop("da3_geometry"), "plates": _PLATES, **required},
                "optional": optional}

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "AI Farm"
    DESCRIPTION = __doc__

    def save(self, da3_geometry, plates, output_path, filename_prefix, resolution, picked="", sky_geometry=None,
             mesh_frame=0, max_points=2_000_000, mesh_points=1_000_000, resize_method="upper_bound_resize"):
        import os
        folder = (output_path or "").strip()
        if not folder:
            import folder_paths
            folder = folder_paths.get_output_directory()
        wrote = save_plates(da3_geometry, read_layout(plates), folder, filename_prefix or "geometry", resolution,
                            picked, sky_geometry, mesh_frame, max_points, mesh_points, resize_method)
        return {"ui": {"text": [os.path.basename(p) for p in wrote]}}
