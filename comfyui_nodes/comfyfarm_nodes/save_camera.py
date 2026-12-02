"""ComfyFarm Save Camera: the camera Depth Anything 3 solves from a shot, as a Nuke script.

Run Depth Anything 3 in multi-view mode (DA3-Small or -Base) gives each frame a world-to-camera
matrix and the camera's intrinsics (DA3_GEOMETRY's extrinsics and intrinsics). This node
writes them as one animated Camera2 node in a .nk file, keyed on the shot's frame numbers
(ComfyFarm Load Images' frame_numbers), which Nuke opens with File > Import Script or by
pasting it (decision 0078).

- Axes: DA3's are OpenCV's (x right, y down, the camera looking down +z). Nuke's world is
  y-up and its camera looks down -z, so the world is turned 180 degrees about x, as ComfyUI's
  own DA3 mesh is (glTF's axes): the camera lines up with a mesh or point cloud made from the
  same geometry, and with the depth, which is in the same units.
- Rotation: Euler angles in degrees for rot_order ZXY (Nuke's default): R = Ry Rx Rz.
  Each channel is unwrapped from frame to frame, so a camera that turns past 180 doesn't flip.
- Lens: a 36 mm horizontal filmback, the focal length from the intrinsics' fx over the width
  they are for (twice cx), the vertical filmback by the frame's aspect. Only the field of view
  is DA3's; the filmback is a convention.
- Scale: DA3's units, not metres: the camera's moves and the depth's values share them.
- The header says how many frames and at what size, and the GPU memory PyTorch peaked at since
  this ComfyUI started or the last camera was saved, for working out how long a shot fits.

Written into ComfyUI's output folder as <filename_prefix>.nk and listed in the run's outputs,
where the farm collects it (writes: file, decision 0036). Numpy only, besides torch's tensors."""
import math
import os

import numpy as np

AXES = np.diag([1.0, -1.0, -1.0])          # OpenCV <-> Nuke / glTF: y and z flipped
FILMBACK = 36.0                             # mm, horizontal


def _array(x) -> np.ndarray:
    if hasattr(x, "detach"):                # a torch tensor
        x = x.detach().float().cpu().numpy()
    return np.asarray(x, dtype=np.float64)


def euler_zxy(r: np.ndarray) -> tuple[float, float, float]:
    """(rx, ry, rz) in radians with r = Ry(ry) Rx(rx) Rz(rz): Nuke's rot_order ZXY."""
    rx = math.asin(max(-1.0, min(1.0, -r[1, 2])))
    if abs(r[1, 2]) < 1 - 1e-9:
        ry = math.atan2(r[0, 2], r[2, 2])
        rz = math.atan2(r[1, 0], r[1, 1])
    else:                                   # looking straight up or down: z folds into y
        ry = math.atan2(-r[2, 0], r[0, 0])
        rz = 0.0
    return rx, ry, rz


def rotation_zxy(rx: float, ry: float, rz: float) -> np.ndarray:
    """Ry Rx Rz, for checking euler_zxy."""
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), math.cos(rz), math.sin(rz)
    x = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    y = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    z = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return y @ x @ z


def nuke_cameras(extrinsics, intrinsics) -> list[dict]:
    """Each frame's camera in Nuke's terms: {translate, rotate (degrees, ZXY), hfov (radians)}.
    extrinsics: (S, 3, 4) world-to-camera [R|t], OpenCV axes; intrinsics: (S, 3, 3) pixels."""
    e, k = _array(extrinsics), _array(intrinsics)
    out, last = [], None
    for i in range(e.shape[0]):
        r, t = e[i, :3, :3], e[i, :3, 3]
        r_c2w, centre = r.T, -r.T @ t
        r_nuke = AXES @ r_c2w @ AXES        # the world turned to y-up, the camera to look down -z
        angles = np.array(euler_zxy(r_nuke))
        if last is not None:                # unwrapped: the nearest turn to the frame before
            angles = last + (angles - last + math.pi) % (2 * math.pi) - math.pi
        last = angles
        fx, cx = float(k[i, 0, 0]), float(k[i, 0, 2])
        width = 2.0 * cx if cx > 0 else None
        hfov = 2.0 * math.atan(width / (2.0 * fx)) if width and fx > 0 else None
        out.append({"translate": (AXES @ centre).tolist(), "rotate": np.degrees(angles).tolist(), "hfov": hfov})
    return out


def parse_frames(text: str, count: int) -> list[int]:
    """ComfyFarm Load Images' frame_numbers ("1001,1002,..." or one a line), else 1..count."""
    nums = [int(x) for x in str(text or "").replace(",", " ").split() if x.lstrip("-").isdigit()]
    return nums if len(nums) == count else list(range(1, count + 1))


def _curve(values: list[float], frames: list[int]) -> str:
    # Rounded first, so float noise (1e-18) and -0 read as the 0 they are.
    return "{curve " + " ".join(f"x{f} {round(v, 9) + 0.0:.6g}" for f, v in zip(frames, values)) + "}"


def nuke_script(cams: list[dict], frames: list[int], width: int, height: int, note: list[str],
                name: str = "DA3_camera") -> str:
    """One animated Camera2 node, with `note` as comment lines above it."""
    aspect = height / width if width else 9 / 16
    focal = [FILMBACK / (2.0 * math.tan(c["hfov"] / 2.0)) if c["hfov"] else 50.0 for c in cams]
    tr = [_curve([c["translate"][a] for c in cams], frames) for a in range(3)]
    rot = [_curve([c["rotate"][a] for c in cams], frames) for a in range(3)]
    lines = [f"# {n}" for n in note] + [
        "Camera2 {",
        " inputs 0",
        " rot_order ZXY",
        f" translate {{{' '.join(tr)}}}",
        f" rotate {{{' '.join(rot)}}}",
        f" focal {{{_curve(focal, frames)}}}",
        f" haperture {FILMBACK:g}",
        f" vaperture {FILMBACK * aspect:.6g}",
        f" name {name}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def _peak_gpu() -> str | None:
    try:
        import torch
        if not torch.cuda.is_available():
            return None
        peak = max(torch.cuda.max_memory_allocated(i) for i in range(torch.cuda.device_count()))
        total = torch.cuda.get_device_properties(0).total_memory
        for i in range(torch.cuda.device_count()):
            torch.cuda.reset_peak_memory_stats(i)
        return f"{peak / 2**30:.1f} GB of {total / 2**30:.1f} GB"
    except Exception:                       # noqa: BLE001 - a note, never a reason to fail
        return None


def save_camera(geometry: dict, frame_numbers: str, folder: str, prefix: str) -> str:
    """Write <folder>/<prefix>.nk from a multi-view DA3_GEOMETRY; the path written."""
    if geometry.get("mode") != "multiview" or "extrinsics" not in geometry:
        raise ValueError("ComfyFarm Save Camera needs Run Depth Anything 3 in multiview mode (DA3-Small or "
                         "-Base): mono mode solves no camera.")
    e, k = _array(geometry["extrinsics"])[0], _array(geometry["intrinsics"])[0]
    if not np.isfinite(e).all():
        raise ValueError("Depth Anything 3's camera has non-finite values: its pose estimation failed on this "
                         "shot. Try the other pose method, or fewer frames.")
    count = e.shape[0]
    frames = parse_frames(frame_numbers, count)
    h, w = (_array(geometry["depth"]).shape[1:3]) if "depth" in geometry else (0, 0)
    cams = nuke_cameras(e, k)
    peak = _peak_gpu()
    note = [f"Depth Anything 3 multi-view camera: {count} frames ({frames[0]}-{frames[-1]}) at {w} x {h}.",
            "Units are DA3's, the same as the shot's raw depth, not metres. rot_order ZXY, filmback 36 mm wide.",
            *([f"Peak GPU memory (PyTorch, since ComfyUI started or the last camera saved): {peak}."] if peak else [])]
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{prefix}.nk")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(nuke_script(cams, frames, w, h, note))
    os.replace(tmp, path)
    return path


class ComfyFarmSaveCamera:
    """Save the camera Depth Anything 3 solved (multi-view mode) as a Nuke Camera2, keyed on the
    shot's frames."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "da3_geometry": ("DA3_GEOMETRY",),
                "filename_prefix": ("STRING", {
                    "default": "camera",
                    "tooltip": "Written as <prefix>.nk in ComfyUI's output folder (the farm sets it per job)."}),
            },
            "optional": {
                "frame_numbers": ("STRING", {
                    "forceInput": True,
                    "tooltip": "ComfyFarm Load Images' frame_numbers: the camera is keyed on them (else 1, 2, ...)."}),
            },
        }

    RETURN_TYPES = ()
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "ComfyFarm"
    DESCRIPTION = __doc__

    def save(self, da3_geometry, filename_prefix, frame_numbers=""):
        import folder_paths
        folder = folder_paths.get_output_directory()
        path = save_camera(da3_geometry, frame_numbers, folder, filename_prefix or "camera")
        return {"ui": {"files": [{"filename": os.path.basename(path), "subfolder": "", "type": "output"}]}}
