"""Depth Anything 3's 3D half, finished (decision 0271; the spike was 0078): the farm's nodes
that scale a shot to metres and leave its camera, point cloud and mesh as the farm's arrays,
a ComfyUI graph writing the geometry kind, and the definition through a manager and an agent.

A made-up shot stands in for Depth Anything 3: a camera 1.5 m above flat ground under a sky,
moving forward and panning, in units of 2.5 m as DA3-Base would give it, with DA3
Metric-Large's depth of the sampled frames. Numpy stands in for torch.

    python -m unittest tests.test_da3_geometry -v

The adapter's part and the job need numpy and usd-core (requirements-dev.txt).
"""
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "comfyui_nodes"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from comfyfarm_nodes import da3_geometry as DG  # noqa: E402
from comfyfarm_nodes import save_image as SI  # noqa: E402

from comfyfarm import adapters  # noqa: E402
from comfyfarm.envs import build as EB  # noqa: E402
from comfyfarm.fileio import farmnodes  # noqa: E402
from comfyfarm.runners.comfyui_workflow import Workflow  # noqa: E402

try:   # the agent talks to ComfyUI with httpx and websockets
    import test_agent as TA
except ImportError:   # pragma: no cover
    TA = None

LIBRARIES = all(importlib.util.find_spec(m) is not None for m in ("numpy", "pxr"))
NEEDS = "the adapter needs numpy and usd-core (requirements-dev.txt)"
H, W, RES = 108, 192, 56                # the plate, and the working size DA3 ran at
FOCAL = 160.0                           # the lens, in the plate's pixels
OWN = 2.5                               # metres in one of the shot's own units
GROUND = 1.5                            # metres from the camera down to the ground


def yaw(deg: float) -> np.ndarray:
    """A turn about OpenCV's y (down): the camera pans."""
    a = math.radians(deg)
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


class Shot:
    """What Run Depth Anything 3 gives for the made-up shot, and what the truth is."""

    def __init__(self, frames: int = 5, first: int = 1001, resolution: int = RES):
        ph, pw = DG.processed_size(H, W, resolution)        # what DA3 saw, and gives its lens for
        self.numbers = list(range(first, first + frames))
        self.frame_numbers = ",".join(str(n) for n in self.numbers)
        v, u = np.mgrid[0:H, 0:W]
        rays = np.stack([(u + 0.5 - W / 2) / FOCAL, (v + 0.5 - H / 2) / FOCAL, np.ones((H, W))], -1)
        es, ks, depths, skies, confs, images, self.centres = [], [], [], [], [], [], []
        for i in range(frames):
            turn, centre = yaw(4 * i), np.array([0.2 * i, 0.0, 0.5 * i])
            down = (rays @ turn.T)[..., 1]                  # how fast each pixel's ray goes down
            hit = down > 1e-6
            metres = np.where(hit, GROUND / np.where(hit, down, 1.0), 1000.0)   # along the lens axis
            depths.append(metres)
            skies.append((~hit).astype(np.float32))
            confs.append(np.where(hit, 5.0, 1.0) + 0.001 * v)
            es.append(np.hstack([turn.T, (-turn.T @ (centre / OWN))[:, None]]))
            # The lens in the pixels of the image the model saw: each side scaled on its own.
            ks.append(np.array([[FOCAL * pw / W, 0, pw / 2], [0, FOCAL * ph / H, ph / 2], [0, 0, 1.0]]))
            images.append(np.stack([u / W, v / H, np.full((H, W), i / frames)], -1))
            self.centres.append(centre)
        self.metres, self.sky = np.array(depths), np.array(skies)
        self.net_focal = FOCAL * 0.5 * (pw / W + ph / H)    # as AI Farm DA3 Metres reads it off the shot's camera
        self.geometry = {"mode": "multiview", "depth": (self.metres / OWN).astype(np.float32),
                         "confidence": np.array(confs, np.float32), "extrinsics": np.array([es]),
                         "intrinsics": np.array([ks]), "image": np.array(images, np.float32)}

    def metric(self, picked: list[int], off=None) -> dict:
        """DA3 Metric-Large on the picked frames: metres x 300 / the focal length in pixels;
        `off` scales each frame's, for frames that disagree."""
        raw = self.metres[picked] * (DG.METRIC_FOCAL / self.net_focal)
        if off is not None:
            raw = raw * np.asarray(off, float)[:, None, None]
        return {"mode": "mono", "depth": raw.astype(np.float32), "sky": self.sky[picked]}


class Frames(unittest.TestCase):
    def test_sampled_evenly_with_the_ends_and_the_meshs_frame(self):
        self.assertEqual(DG.sample(100, 4), [0, 33, 66, 99])
        self.assertEqual(DG.sample(100, 4, include=50), [0, 33, 50, 66, 99])
        self.assertEqual(DG.sample(3, 16), [0, 1, 2])                       # a short shot: all of it
        self.assertEqual(DG.sample(9, 1), [4])
        self.assertEqual(DG.sample(1, 16, include=0), [0])

    def test_a_frame_by_its_number_or_the_middle_one(self):
        frames = [1001, 1002, 1003, 1004, 1005]
        self.assertEqual((DG.frame_index(frames, 0), DG.frame_index(frames, 1004)), (2, 3))
        with self.assertRaises(ValueError) as e:
            DG.frame_index(frames, 1200)
        self.assertEqual(str(e.exception), "The mesh's frame 1200 isn't one of the shot's (1001-1005): give one of "
                                           "them, or 0 for the middle frame.")

    def test_frames_from_the_loader_or_counted(self):
        self.assertEqual(DG.parse_frames("1001,1002,1005", 3), [1001, 1002, 1005])
        self.assertEqual(DG.parse_frames("", 3), [1, 2, 3])
        self.assertEqual(DG.parse_frames("1001,1002", 3), [1, 2, 3])       # not one each: counted

    def test_picked_is_the_sample_nodes_own(self):
        self.assertEqual(DG.parse_picked("0,7,14", 15), [0, 7, 14])
        for bad in ("", "0,7,15", "7,0", "a,b", "-1,2"):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                DG.parse_picked(bad, 15)
            self.assertIn("`picked` needs to be AI Farm Sample Frames' own output for this shot (15 frames)",
                          str(e.exception))

    def test_the_size_da3_sees_an_image_at(self):
        """As ComfyUI's compute_target_size: the longer side to the working size, each side to
        the nearest multiple of 14."""
        self.assertEqual(DG.processed_size(1080, 1920, 504), (280, 504))
        self.assertEqual(DG.processed_size(1920, 1080, 504), (504, 280))
        self.assertEqual(DG.processed_size(1000, 1000, 504), (504, 504))
        self.assertEqual(DG.processed_size(858, 2048, 1008), (420, 1008))
        self.assertEqual(DG.processed_size(1080, 1920, 504, "lower_bound_resize"), (504, 896))

    def test_the_sample_node(self):
        images = np.arange(10 * 2 * 2 * 3, dtype=np.float32).reshape(10, 2, 2, 3)
        numbers = ",".join(str(n) for n in range(1001, 1011))
        got, picked = DG.ComfyFarmSampleFrames().pick(images, 3, numbers, 1003)
        self.assertEqual(picked, "0,2,4,9")
        self.assertTrue(np.array_equal(got, images[[0, 2, 4, 9]]))
        self.assertEqual(DG.ComfyFarmSampleFrames().pick(images, 3)[1], "0,4,5,9")     # the middle frame's with them
        self.assertEqual(DG.ComfyFarmSampleFrames.RETURN_TYPES, ("IMAGE", "STRING"))


class Metres(unittest.TestCase):
    def setUp(self):
        self.shot = Shot()
        self.picked = [0, 2, 4]

    def test_the_factor_is_found_and_the_shot_scaled_once(self):
        metric = self.shot.metric(self.picked)
        found = DG.find_scale(self.shot.geometry, metric, self.picked)
        self.assertAlmostEqual(found["scale"], OWN, places=5)
        self.assertEqual((found["frames"], found["sampled"]), (3, 3))
        self.assertLess(found["disagreement"], 1e-5)
        out, depth = DG.to_metres(self.shot.geometry, metric, self.picked, scene_unit=0.1)
        ground = self.shot.sky == 0
        self.assertTrue(np.allclose(np.asarray(out["depth"])[ground], self.shot.metres[ground], rtol=1e-5))
        # The camera's moves by the same factor: where it stands, in metres.
        e = np.asarray(out["extrinsics"])[0]
        for i, centre in enumerate(self.shot.centres):
            self.assertTrue(np.allclose(-e[i, :3, :3].T @ e[i, :3, 3], centre, atol=1e-5))
        # The depth for the EXRs: one channel, in the studio's unit (decimetres).
        self.assertEqual(depth.shape, (5, H, W, 1))
        self.assertTrue(np.allclose(np.asarray(depth)[..., 0][ground], self.shot.metres[ground] / 0.1, rtol=1e-5))
        self.assertEqual(SI.to_float32(depth[0]).shape, (H, W))             # AI Farm Save Image writes one Y channel
        # What came in is as it was: other nodes may hold it.
        self.assertTrue(np.allclose(np.asarray(self.shot.geometry["depth"])[ground], self.shot.metres[ground] / OWN))
        self.assertEqual(out["metres"], found)
        self.assertEqual(DG.said_of_scale(found), (
            "In metres: Depth Anything 3's own scale times 2.5, by DA3 Metric-Large's depth of 3 frame(s), which "
            "agree within 1%.", None))

    def test_the_sky_and_the_unsure_pixels_dont_count(self):
        """The sky's depth is whatever the model made up: here a thousand metres in both."""
        metric = self.shot.metric(self.picked)
        metric["depth"] = np.where(metric["sky"] > 0.5, 7.0, metric["depth"]).astype(np.float32)
        self.assertAlmostEqual(DG.find_scale(self.shot.geometry, metric, self.picked)["scale"], OWN, places=5)
        # Without a sky from the metric model, the shot's own confidence still leaves it out.
        del metric["sky"]
        self.assertAlmostEqual(DG.find_scale(self.shot.geometry, metric, self.picked)["scale"], OWN, places=5)

    def test_frames_that_disagree_make_it_a_guess(self):
        metric = self.shot.metric(self.picked, off=[0.6, 1.0, 1.5])
        found = DG.find_scale(self.shot.geometry, metric, self.picked)
        self.assertAlmostEqual(found["scale"], OWN, places=5)               # the median frame's
        self.assertAlmostEqual(found["disagreement"], 0.5, places=5)
        note, warning = DG.said_of_scale(found)
        self.assertTrue(note.endswith("which agree within 50%."), note)
        self.assertEqual(warning, "The scale of the Depth Anything 3 camera, point cloud, mesh and depth is a guess: "
                                  "the 3 sampled frames disagree by 50% on how many metres one of its units is. "
                                  "Measure something whose size you know and rescale all four together.")
        # Within a quarter of each other is the model's own noise: no warning.
        self.assertIsNone(DG.said_of_scale(DG.find_scale(
            self.shot.geometry, self.shot.metric(self.picked, off=[0.9, 1.0, 1.2]), self.picked))[1])

    def test_no_scale_leaves_the_shot_in_its_own_units(self):
        metric = self.shot.metric(self.picked)
        metric["sky"] = np.ones_like(metric["sky"])                         # all sky, says the metric model
        out, depth = DG.to_metres(self.shot.geometry, metric, self.picked, scene_unit=0.1)
        self.assertEqual(out["metres"], {"scale": None, "disagreement": None, "frames": 0, "sampled": 3})
        self.assertIs(out["depth"], self.shot.geometry["depth"])
        self.assertTrue(np.allclose(np.asarray(depth)[..., 0], np.asarray(self.shot.geometry["depth"]) / 0.1))
        note, warning = DG.said_of_scale(out["metres"])
        self.assertEqual(note, "In Depth Anything 3's own units, not metres: no scale was found.")
        self.assertIn("none of the 3 sampled frame(s) had enough confident pixels outside the sky", warning)
        self.assertEqual(DG.said_of_scale(None), ("In Depth Anything 3's own units, not metres.", None))
        for text in (note, warning):
            self.assertLessEqual(len(text), 300)                            # what the farm keeps of each

    def test_the_metres_rule_can_be_switched_off(self):
        """metric_focal 0: the metric model's output is metres as it is (ComfyUI's notes say so
        of Metric-Large; DA3's README says focal / 300, which is the default)."""
        metric = self.shot.metric(self.picked)
        metric["depth"] = self.shot.metres[self.picked].astype(np.float32)
        self.assertAlmostEqual(DG.find_scale(self.shot.geometry, metric, self.picked, 0.0)["scale"], OWN, places=5)

    def test_what_it_cant_work_with(self):
        metric = self.shot.metric(self.picked)
        with self.assertRaises(ValueError) as e:
            DG.find_scale(self.shot.geometry, metric, [0, 2])
        self.assertIn("`picked` names 2 frame(s) and the metric depth has 3", str(e.exception))
        with self.assertRaises(ValueError) as e:
            DG.find_scale({"mode": "mono", "depth": np.ones((1, 4, 4))}, metric, self.picked)
        self.assertIn("needs Run Depth Anything 3 in multiview mode", str(e.exception))
        small = dict(metric, depth=metric["depth"][:, ::2, ::2])
        with self.assertRaises(ValueError) as e:
            DG.find_scale(self.shot.geometry, small, self.picked)
        self.assertIn("run both on the same images", str(e.exception))

    def test_the_node(self):
        out, depth = DG.ComfyFarmDA3Metres().scale(self.shot.geometry, self.shot.metric(self.picked), "0,2,4", 0.1)
        self.assertAlmostEqual(out["metres"]["scale"], OWN, places=5)
        self.assertEqual(depth.shape, (5, H, W, 1))
        self.assertEqual(DG.ComfyFarmDA3Metres.RETURN_TYPES, ("DA3_GEOMETRY", "IMAGE"))
        spec = DG.ComfyFarmDA3Metres.INPUT_TYPES()["required"]
        self.assertEqual((spec["scene_unit"][1]["default"], spec["metric_focal"][1]["default"]), (1.0, 300.0))


class Arrays(unittest.TestCase):
    """AI Farm Save DA3 Geometry: the camera, the cloud and the mesh as the farm's arrays, in
    metres, y up, lined up with each other."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.shot = Shot()
        self.picked = [0, 2, 4]
        self.metric = self.shot.metric(self.picked)
        self.geometry = DG.to_metres(self.shot.geometry, self.metric, self.picked)[0]

    def save(self, geometry=None, picked="0,2,4", sky=True, mesh_frame=0, **more):
        wrote = DG.save_geometry(geometry or self.geometry, self.tmp, "_cfj1_geometry", RES, self.shot.frame_numbers,
                                 picked, self.metric if sky else None, mesh_frame,
                                 **{"max_points": 3000, "mesh_points": 800, **more})
        self.assertEqual([os.path.basename(p) for p in wrote],
                         ["_cfj1_geometry_camera.npz", "_cfj1_geometry_cloud.npz", "_cfj1_geometry_mesh.npz"])
        arrays = []
        for p in wrote:
            with np.load(p, allow_pickle=False) as z:
                arrays.append({k: z[k] for k in z.files})
        said = [json.loads(Path(p[:-4] + ".json").read_text(encoding="utf-8")) for p in wrote]
        return arrays, said

    def through(self, camera: dict, i: int, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the written camera of frame i sees world points: pixels across and down."""
        m = camera["camera_to_world"][i]
        seen = (points - m[:3, 3]) @ m[:3, :3]              # in the camera: x right, y up, looking down -z
        return (camera["focal_px"][i] * seen[:, 0] / -seen[:, 2] + W / 2,
                -camera["focal_px"][i] * seen[:, 1] / -seen[:, 2] + H / 2)

    def test_the_camera(self):
        (camera, _cloud, _mesh), (said, _, _) = self.save()
        self.assertEqual(sorted(camera), ["camera_to_world", "focal_px", "frames", "height", "width"])
        self.assertEqual((camera["frames"].tolist(), int(camera["width"]), int(camera["height"])),
                         ([1001, 1002, 1003, 1004, 1005], W, H))
        # The lens at the plate's size, though DA3 gave it for a 56 x 28 image squeezed both ways.
        self.assertTrue(np.allclose(camera["focal_px"], FOCAL))
        m = camera["camera_to_world"]
        for i, centre in enumerate(self.shot.centres):
            self.assertTrue(np.allclose(m[i, :3, 3], centre * [1, -1, -1], atol=1e-5))      # y up, in metres
            self.assertTrue(np.allclose(m[i, :3, :3] @ m[i, :3, :3].T, np.eye(3), atol=1e-9))
            # It looks down its -z where OpenCV's looks down +z, at the same place; +y is up.
            self.assertTrue(np.allclose(m[i, :3, :3] @ [0, 0, -1], DG.AXES @ (yaw(4 * i) @ [0, 0, 1]), atol=1e-9))
            self.assertTrue(np.allclose(m[i, :3, :3] @ [0, 1, 0], [0, 1, 0], atol=1e-9))
        self.assertEqual(said, {"note": "Depth Anything 3's camera of 5 frame(s) (1001-1005) at 192 x 108. In metres: "
                                        "Depth Anything 3's own scale times 2.5, by DA3 Metric-Large's depth of 3 "
                                        "frame(s), which agree within 1%."})
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".part")], [])

    def test_a_rotation_thats_slightly_off_is_made_one(self):
        """DA3's matrices are rotations to a few decimals; a USD camera that shears is refused."""
        rough = dict(self.geometry, extrinsics=np.array(self.geometry["extrinsics"], copy=True))
        rough["extrinsics"][0, :, :3, :3] *= 1.004
        (camera, _, _), _ = self.save(rough)
        for m in camera["camera_to_world"]:
            self.assertTrue(np.allclose(m[:3, :3] @ m[:3, :3].T, np.eye(3), atol=1e-9))

    def test_the_cloud(self):
        (camera, cloud, _mesh), (_, said, _) = self.save()
        points = cloud["points"]
        self.assertEqual((points.dtype, cloud["colors"].dtype, cloud["colors"].shape), (np.float32, np.uint8,
                                                                                         points.shape))
        self.assertLessEqual(len(points), 3000)
        self.assertGreater(len(points), 500)
        # Every frame's points lie on the one ground, 1.5 m under the camera: no sky among them.
        self.assertTrue(np.allclose(points[:, 1], -GROUND, atol=1e-4))
        # Points of every sampled frame: each is seen by the middle camera where the ground is.
        _across, down = self.through(camera, 2, points.astype(np.float64))
        self.assertTrue((down > H / 2).all())
        self.assertEqual(said["note"], f"{len(points)} points from 3 of the shot's frames (1001-1005), every 5th "
                                       f"pixel each way, without the sky and each frame's least confident quarter. "
                                       f"In metres: Depth Anything 3's own scale times 2.5, by DA3 Metric-Large's "
                                       f"depth of 3 frame(s), which agree within 1%.")
        # The plate's colours: red goes across the plate, as the made-up images do.
        first = self.shot.geometry["image"][0]
        self.assertIn(tuple(cloud["colors"][0]), {tuple((first[r, c] * 255).round().astype(np.uint8))
                                                  for r in range(H) for c in range(W)})

    def test_the_cloud_without_a_sky_mask_drops_the_unsure_quarter(self):
        (_, cloud, _), (_, said, _) = self.save(sky=False, picked="")
        # Nothing picked for it: 16 frames of its own choosing, which is all 5 of this shot.
        self.assertIn("points from 5 of the shot's frames (1001-1005)", said["note"])
        self.assertIn("without each frame's least confident quarter", said["note"])
        # The made-up sky is the least sure, a thousand metres away: most of it is gone.
        self.assertLess((cloud["points"][:, 1] > -1.0).mean(), 0.5)

    def test_the_mesh_lines_up_with_the_camera_and_the_plate(self):
        (camera, _cloud, mesh), (_, _, said) = self.save()
        points, faces, uvs = mesh["points"].astype(np.float64), mesh["faces"], mesh["uvs"]
        self.assertEqual((faces.shape[1], faces.dtype, mesh["colors"].dtype), (4, np.int32, np.uint8))
        self.assertEqual((int(faces.min()), int(faces.max())), (0, len(points) - 1))     # only the points it uses
        self.assertTrue(np.allclose(points[:, 1], -GROUND, atol=1e-4))
        # A point seen through the written camera of its frame falls on the pixel its uv names.
        across, down = self.through(camera, 2, points)
        self.assertTrue(np.allclose(across / W, uvs[:, 0], atol=1e-6))
        self.assertTrue(np.allclose(1 - down / H, uvs[:, 1], atol=1e-6))
        # Each face is counter-clockwise seen from the camera: its normal looks back at it.
        a, b, c = (points[faces[:, k]] for k in (0, 1, 2))
        normals = np.cross(b - a, c - b)
        self.assertTrue(((normals * (camera["camera_to_world"][2, :3, 3] - a)).sum(1) > 0).all())
        self.assertEqual(said["note"], "Frame 1003's depth as a surface seen from its camera, every 6th pixel each "
                                       "way, with the plate's colours and uvs; open where the depth jumps and at the "
                                       "sky. In metres: Depth Anything 3's own scale times 2.5, by DA3 Metric-Large's "
                                       "depth of 3 frame(s), which agree within 1%.")

    def test_the_mesh_is_open_where_the_depth_jumps(self):
        """A box standing on the ground, 2 m from the camera: no face joins it to the ground
        far behind it."""
        g = dict(self.geometry, depth=np.array(self.geometry["depth"], copy=True))
        g["depth"][2, 60:, 80:110] = np.minimum(g["depth"][2, 60:, 80:110], 2.0)
        (_, _, mesh), _ = self.save(g, mesh_points=5000)
        z = -mesh["points"][:, 2]                           # the middle camera looks nearly down -z
        spans = np.ptp(z[mesh["faces"]], axis=1) / z[mesh["faces"]].min(axis=1)
        self.assertLess(spans.max(), 0.5)
        self.assertTrue((np.abs(mesh["points"][:, 1] + GROUND) > 0.05).any())          # the box is in it

    def test_the_frame_asked_for(self):
        (_, _, mesh), (_, _, said) = self.save(mesh_frame=1005)
        self.assertTrue(said["note"].startswith("Frame 1005's depth"))
        with self.assertRaises(ValueError) as e:
            self.save(mesh_frame=1200)
        self.assertIn("The mesh's frame 1200 isn't one of the shot's (1001-1005)", str(e.exception))

    def test_a_scale_thats_a_guess_is_the_cameras_warning(self):
        guess = DG.to_metres(self.shot.geometry, self.shot.metric(self.picked, off=[0.6, 1.0, 1.5]), self.picked)[0]
        _, (camera, cloud, mesh) = self.save(guess)
        self.assertIn("is a guess: the 3 sampled frames disagree by 50%", camera["warning"])
        self.assertNotIn("warning", cloud)                  # said once
        self.assertNotIn("warning", mesh)

    def test_what_it_cant_work_with(self):
        with self.assertRaises(ValueError) as e:
            DG.save_geometry({"mode": "mono", "depth": np.ones((1, 4, 4))}, self.tmp, "c", RES)
        self.assertIn("needs Run Depth Anything 3 in multiview mode", str(e.exception))
        broken = dict(self.geometry, extrinsics=np.array(self.geometry["extrinsics"], copy=True))
        broken["extrinsics"][0, 1, 0, 0] = np.nan
        with self.assertRaises(ValueError) as e:
            self.save(broken)
        self.assertIn("pose estimation failed", str(e.exception))
        self.metric["sky"] = np.ones_like(self.metric["sky"])
        with self.assertRaises(ValueError) as e:
            self.save()
        self.assertIn("left no point to make a cloud of", str(e.exception))
        self.assertEqual(os.listdir(self.tmp), [])          # nothing half written

    def test_the_node(self):
        sys.modules["folder_paths"] = types.SimpleNamespace(get_output_directory=lambda: self.tmp)
        self.addCleanup(sys.modules.pop, "folder_paths", None)
        out = DG.ComfyFarmSaveDA3Geometry().save(self.geometry, "", "_cfj1_geometry", RES, self.shot.frame_numbers,
                                                 "0,2,4", self.metric, max_points=3000, mesh_points=800)
        self.assertEqual(out, {"ui": {"text": ["_cfj1_geometry_camera.npz", "_cfj1_geometry_cloud.npz",
                                               "_cfj1_geometry_mesh.npz"]}})
        self.assertTrue(DG.ComfyFarmSaveDA3Geometry.OUTPUT_NODE)
        self.assertEqual(DG.NAMES, ("camera", "cloud", "mesh"))
        for cls in ("ComfyFarmSampleFrames", "ComfyFarmDA3Metres", "ComfyFarmSaveDA3Geometry"):
            self.assertIn(cls, farmnodes.CLASSES)


@unittest.skipUnless(LIBRARIES, NEEDS)
class ThroughTheAdapter(unittest.TestCase):
    """The nodes' arrays are the farm's arrays: the adapter of decision 0269 writes them as
    they are, in the studio's unit."""

    def test_the_four_line_up_in_decimetres(self):
        from pxr import Usd, UsdGeom
        from test_geometry_adapters import the_script
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        shot = Shot()
        metric = shot.metric([0, 2, 4])
        geometry, depth = DG.to_metres(shot.geometry, metric, [0, 2, 4], scene_unit=0.1)
        DG.save_geometry(geometry, tmp, "p", RES, shot.frame_numbers, "0,2,4", metric, max_points=3000,
                         mesh_points=800)
        script = the_script()
        for name, role, ext, also in (("camera", "camera", "usd", {"nk": f"{tmp}/p_camera.nk"}),
                                      ("cloud", "points", "ply", {}), ("mesh", "mesh", "usd", {})):
            done = script.adapt({"name": name, "role": role, "ext": ext, "per_frame": False,
                                 "arrays": f"{tmp}/p_{name}.npz", "path": f"{tmp}/p_{name}.{ext}", "also": also},
                                0.1, 1001)
            self.assertEqual(done["said"]["meters_per_unit"], 0.1)
        stage = Usd.Stage.Open(f"{tmp}/p_camera.usd")
        self.assertAlmostEqual(UsdGeom.GetStageMetersPerUnit(stage), 0.1)
        camera = UsdGeom.Camera(stage.GetPrimAtPath("/camera"))
        self.assertEqual((stage.GetStartTimeCode(), stage.GetEndTimeCode()), (1001, 1005))
        self.assertAlmostEqual(camera.GetFocalLengthAttr().Get(1003), 36 * FOCAL / W, places=4)
        where = np.array(UsdGeom.Xformable(camera).ComputeLocalToWorldTransform(1005)).reshape(4, 4)[3, :3]
        self.assertTrue(np.allclose(where, shot.centres[4] * [1, -1, -1] / 0.1, atol=1e-4))      # in decimetres
        self.assertIn(" focal {{curve x1001 30 ", Path(f"{tmp}/p_camera.nk").read_text(encoding="utf-8"))
        surface = Usd.Stage.Open(f"{tmp}/p_mesh.usd")       # held: a prim of a stage that is gone is invalid
        mesh = UsdGeom.Mesh(surface.GetPrimAtPath("/geo/mesh"))
        points = np.array(mesh.GetPointsAttr().Get())
        self.assertTrue(np.allclose(points[:, 1], -GROUND / 0.1, atol=1e-3))                    # 15 dm down
        self.assertEqual(set(mesh.GetFaceVertexCountsAttr().Get()), {4})
        # The depth EXR's value at a pixel is how far along the lens axis the mesh's point there
        # is from the camera, in the same decimetres.
        m = np.array(UsdGeom.Xformable(camera).ComputeLocalToWorldTransform(1003)).reshape(4, 4).T
        seen = (points - m[:3, 3]) @ m[:3, :3]
        uv = np.array(UsdGeom.PrimvarsAPI(mesh.GetPrim()).GetPrimvar("st").Get())
        cols, rows = (uv[:, 0] * W - 0.5).round().astype(int), ((1 - uv[:, 1]) * H - 0.5).round().astype(int)
        self.assertTrue(np.allclose(-seen[:, 2], np.asarray(depth)[2, rows, cols, 0], rtol=1e-4))
        self.assertTrue(Path(f"{tmp}/p_cloud.ply").read_bytes().startswith(b"ply\n"))


class TheDefinition(unittest.TestCase):
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "da3_shot_camera")

    def test_what_it_takes_and_writes(self):
        wf = self.wf
        self.assertEqual((wf.problems, wf.wiring_problems), ([], []))
        self.assertEqual((wf.label, wf.task, wf.frames_ext, wf.makes_preview),
                         ("Depth Anything 3 camera, depth and geometry", "utility", "exr", False))
        arrays = {"per_frame": False, "required": True, "adapt": {"from": "arrays"}}
        self.assertEqual(wf.writes, {"geometry": {
            "camera": {"role": "camera", "ext": "usd", "also": ["nk"], **arrays},
            "cloud": {"role": "points", "ext": "ply", "also": [], **arrays},
            "mesh": {"role": "mesh", "ext": "usd", "also": [], **arrays}}})
        self.assertEqual(list(wf.writes["geometry"]), list(DG.NAMES))       # the names the node leaves them under
        # Both models are Apache-2.0; the one that gives metres and a camera at once isn't, and isn't here.
        self.assertEqual(wf.models, [{"file": "depth_anything_3_base.safetensors", "licence": "apache-2.0"},
                                     {"file": "depth_anything_3_metric_large.safetensors", "licence": "apache-2.0"}])
        # A machine needs the adapters' environment built to take it (decision 0269).
        self.assertEqual(wf.environments, ["geo"])
        self.assertNotIn("precision", wf.params)
        with self.assertRaises(Exception):
            wf.validate({"input": "x", "resolution": "500"})                  # not a multiple of 14

    def test_the_graph_for_a_job(self):
        wf = self.wf
        p = wf.build(wf.validate({"input": "x", "resolution": 518, "mesh_frame": 1042, "samples": 8}), out_dir="/o",
                     frames_prefix="raw", writes={"geometry": {"prefix": "_cfj1_geometry", "dir": "/o", "ext": None,
                                                               "scene_unit": 0.1, "first_frame": 1001}})
        shot, metric = p["93"]["inputs"], p["114"]["inputs"]
        self.assertEqual((shot["mode"], shot["mode.pose_method"], shot["resolution"], shot["image"]),
                         ("multiview", "cam_dec", 518, ["97", 0]))
        # Metric-Large sees the sampled frames one by one, at the size the shot was seen at: the
        # shot's own focal length is then the one its metres rule needs.
        self.assertEqual((metric["mode"], metric["resolution"], metric["resize_method"], metric["image"]),
                         ("mono", 518, shot["resize_method"], ["112", 0]))
        self.assertEqual(p["113"]["inputs"]["model_name"], "depth_anything_3_metric_large.safetensors")
        self.assertEqual(p["112"]["inputs"], {"count": 8, "include_frame": 1042, "images": ["97", 0],
                                              "frame_numbers": ["97", 3]})
        self.assertEqual(p["115"]["inputs"], {"scene_unit": 0.1, "metric_focal": 300.0, "da3_geometry": ["93", 0],
                                              "metric_geometry": ["114", 0], "picked": ["112", 1]})
        # The depth frames are the metres node's, in the studio's unit; the geometry node writes
        # into the job's folder under the job's prefix.
        self.assertEqual((p["108"]["inputs"]["images"], p["108"]["inputs"]["bit_depth"],
                          p["108"]["inputs"]["output_path"]), (["115", 1], "32", "/o"))
        save = p["116"]["inputs"]
        self.assertEqual((save["output_path"], save["filename_prefix"], save["resolution"], save["mesh_frame"]),
                         ("/o", "_cfj1_geometry", 518, 1042))
        self.assertEqual((save["da3_geometry"], save["sky_geometry"], save["picked"], save["frame_numbers"]),
                         (["115", 0], ["114", 0], ["112", 1], ["97", 3]))
        # ComfyUI's DA3 casts its input to float32, not its weights: fp32 or it stops.
        self.assertEqual((p["94"]["inputs"]["weight_dtype"], p["113"]["inputs"]["weight_dtype"]), ("fp32", "fp32"))
        # Its depth head 8 frames at a time (AI Farm DA3 Head Chunks, between the loader and DA3).
        self.assertEqual((shot["da3_model"], p["111"]["inputs"]), (["111", 0],
                         {"frames_at_once": 8, "da3_model": ["94", 0]}))
        # A studio that has set no scene unit: the graph's own, metres.
        p = wf.build(wf.validate({"input": "x"}), out_dir="/o", frames_prefix="raw", writes={
            "geometry": {"prefix": "_cfj1_geometry", "dir": "/o", "ext": None, "scene_unit": None}})
        self.assertEqual(p["115"]["inputs"]["scene_unit"], 1.0)

    def test_every_node_the_graph_names_is_wired_as_its_class_takes_it(self):
        """The farm's own nodes: each input the graph gives is one the node has."""
        graph = json.loads((REPO / "workflows/da3_shot_camera/workflow_api.json").read_text(encoding="utf-8"))
        for node in graph.values():
            cls = getattr(DG, node["class_type"], None)
            if cls is None:
                continue
            spec = cls.INPUT_TYPES()
            known = {**spec["required"], **spec.get("optional", {})}
            self.assertLessEqual(set(node["inputs"]), set(known), node["class_type"])
            self.assertLessEqual(set(spec["required"]), set(node["inputs"]), node["class_type"])

    def test_wiring_that_names_a_missing_input_is_found(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        shutil.copytree(REPO / "workflows" / "da3_shot_camera", tmp / "d")
        path = tmp / "d" / "process.yaml"
        text = path.read_text(encoding="utf-8")
        for old, new, why in (
                ("path_input: output_path\n      prefix_input: filename_prefix\n      scene_unit",
                 "path_input: folder\n      prefix_input: filename_prefix\n      scene_unit",
                 "outputs.geometry: node 116 has no input 'folder'"),
                ("input: scene_unit}", "input: unit}", "outputs.geometry.scene_unit: node 115 has no input 'unit'"),
                ("class: ComfyFarmDA3Metres, input", "class: DA3Render, input",
                 "outputs.geometry.scene_unit: node 115 is ComfyFarmDA3Metres, manifest expects DA3Render")):
            self.assertIn(old, text)
            path.write_text(text.replace(old, new), encoding="utf-8")
            self.assertIn(why, Workflow(tmp / "d").check_wiring())

    def test_rnd_only_in_the_example_policy(self):
        import yaml
        rules = yaml.safe_load((REPO / "policy.example.yaml").read_text(encoding="utf-8"))["shows"]
        spike = next(r for r in rules if r["name"] == "spikes-on-rnd")
        self.assertEqual((spike["shows"], spike["except"], spike["deny"]), (["*"], ["rnd"], ["da3_shot_camera", "da3_multi_plate"]))


class TheRunner(unittest.TestCase):
    """The ComfyUI runner with a kind whose node writes into the job's folder."""

    def setUp(self):
        try:
            from comfyfarm.config import AgentConfig
            from comfyfarm.runners.comfyui import ComfyUIRunner
        except ImportError:   # pragma: no cover
            self.skipTest("needs the agent's dependencies (httpx, websockets)")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runner = ComfyUIRunner(AgentConfig(name="gpu1", comfyui="http://gpu1:8188", base_dir=self.tmp))
        self.wf = Workflow(REPO / "workflows" / "da3_shot_camera")
        self.runner._workflows = lambda: {"da3_shot_camera": self.wf}
        self.run_ = SimpleNamespace(job={"workflow": "da3_shot_camera"}, runner=self.runner, finished=False)

    def test_its_files_are_those_in_the_jobs_folder(self):
        import asyncio
        for name in ("_cfj1_geometry_mesh.npz", "_cfj1_geometry_camera.npz", "_cfj2_geometry_camera.npz", "plate.exr"):
            Path(self.tmp, name).write_bytes(b"x")
        spec = {"dir": self.tmp, "prefix": "_cfj1_geometry", "ext": None}
        # Whatever ComfyUI's history lists for the node: it wrote into the folder.
        hist = {"outputs": {"116": {"text": ["_cfj1_geometry_camera.npz"]}}}
        got = self.runner.files(self.run_, hist, "geometry", spec)
        self.assertEqual(got, [os.path.join(self.tmp, n) for n in ("_cfj1_geometry_camera.npz",
                                                                   "_cfj1_geometry_mesh.npz")])
        self.assertEqual(self.runner.files(self.run_, hist, "geometry", {**spec, "dir": f"{self.tmp}/gone"}), [])
        self.assertEqual(self.runner.files(self.run_, hist, "file", spec), [])        # no node for it
        asyncio.run(self.runner.fetch(got[0], os.path.join(self.tmp, "plate.camera.npz")))      # renamed there
        self.assertEqual(sorted(os.listdir(self.tmp)), ["_cfj1_geometry_mesh.npz", "_cfj2_geometry_camera.npz",
                                                        "plate.camera.npz", "plate.exr"])

    def test_a_machine_without_the_adapters_environment_cant_take_it(self):
        self.runner.object_info = None
        with mock.patch.object(self.wf, "check_object_info", lambda oi: []):
            problems = self.runner.processes()["da3_shot_camera"]["problems"]
            self.assertEqual(problems, ["the environment geo isn't built on gpu1: run `python -m comfyfarm env "
                                        "install geo` there"])
            with mock.patch.object(adapters, "lacks", lambda envs, machine, name: None):
                self.assertEqual(self.runner.processes()["da3_shot_camera"]["problems"], [])

    def test_the_environment_isnt_switched_under_a_run(self):
        self.assertEqual(self.runner.environments_in_use(), set())
        self.runner.host = SimpleNamespace(runs=lambda: [self.run_])
        self.assertEqual(self.runner.environments_in_use(), {"geo"})
        self.run_.finished = True
        self.assertEqual(self.runner.environments_in_use(), set())


@unittest.skipIf(TA is None or TA.Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES, NEEDS)
class ThroughTheFarm(TA.AgentTests if TA else unittest.TestCase):
    """The definition as the repo has it: planned by the manager, its graph built by an agent,
    the farm's own nodes run on the made-up shot in ComfyUI's place, and the adapter writing the
    files the job's record lists. On the agent tests' harness, without their tests (below)."""

    def setUp(self):
        super().setUp()
        self.cfg.geometry.scene_unit = 0.1
        # The tests' own Python has numpy and usd-core: it stands in for the geo environment.
        for target, name, value in ((adapters, "lacks", lambda envs, machine, environment="geo": None),
                                    (EB, "current_python", lambda root, name: Path(sys.executable))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.shot = Shot(frames=3, resolution=504)          # the working size the job asks for

    def comfyui_runs(self, a, job, off=None):
        """ComfyUI runs the job's graph: the farm's nodes, with what the graph gives each."""
        pid = self.dispatched(a, job)
        p = a.runner.client.prompts[pid]
        self.msg(a, "execution_start", prompt_id=pid)
        sample, metres, frames, save = (p[n]["inputs"] for n in ("112", "115", "108", "116"))
        images, picked = DG.ComfyFarmSampleFrames().pick(self.shot.geometry["image"], sample["count"],
                                                         self.shot.frame_numbers, sample["include_frame"])
        metric = self.shot.metric(DG.parse_picked(picked, 3), off)
        geometry, depth = DG.ComfyFarmDA3Metres().scale(self.shot.geometry, metric, picked, metres["scene_unit"],
                                                        metres["metric_focal"])
        SI.save_images(depth, frames["output_path"], frames["filename_prefix"], bit_depth=32)
        DG.ComfyFarmSaveDA3Geometry().save(geometry, save["output_path"], save["filename_prefix"],
                                           save["resolution"], self.shot.frame_numbers, picked, metric,
                                           save["mesh_frame"], 3000, 800, save["resize_method"])
        a.runner.client.hist[pid] = {"outputs": {}, "status": {"status_str": "success", "completed": True}}
        self.msg(a, "execution_success", prompt_id=pid)
        self.until(lambda: self.job(job["id"])["status"] in ("done", "failed"), what="done")
        return self.job(job["id"]), p

    def test_camera_cloud_mesh_and_depth_in_the_studios_unit(self):
        from pxr import Usd, UsdGeom
        a = self.ready(self.agent())
        asked = {"input": f"{TA.SEQ} 1001-1003", "mesh_frame": 1002}
        told = self.farm.plan_summary(self.farm.plan("da3_shot_camera", asked))
        self.assertEqual([(x["kind"], x["name"].split("da3cam_v001.")[1]) for x in told["artifacts"]],
                         [("camera", "camera.usd"), ("points", "cloud.ply"), ("mesh", "mesh.usd")])
        job = self.farm.submit("da3_shot_camera", asked, "ann")
        done, p = self.comfyui_runs(a, job)
        self.assertEqual((done["status"], done["error"]), ("done", None))
        self.assertEqual(done["warnings"] or [], [])
        folder = done["output_dir"]
        base = "abc_0010.pre.v1.da3cam_v001"
        # The graph was given the job's folder and prefix, and the studio's unit.
        self.assertEqual((p["116"]["inputs"]["output_path"], p["115"]["inputs"]["scene_unit"],
                          p["116"]["inputs"]["mesh_frame"]), (folder, 0.1, 1002))
        self.assertTrue(p["116"]["inputs"]["filename_prefix"].endswith("_geometry"))
        self.assertEqual(sorted(os.listdir(folder)), [
            f"{base}.1001.exr", f"{base}.1002.exr", f"{base}.1003.exr", f"{base}.camera.nk", f"{base}.camera.usd",
            f"{base}.cloud.ply", f"{base}.mesh.usd"])                       # no arrays, no notes left behind
        out = done["outputs"]
        self.assertEqual((out["frames"], out["first"], out["last"]), (3, 1001, 1003))
        geo = out["geometry"]
        self.assertEqual(geo["adapter"]["environment"], "geo")
        camera, cloud, mesh = geo["outputs"]
        self.assertEqual([(r["name"], r["role"], os.path.basename(r["file"]), r["meters_per_unit"], r["up_axis"])
                          for r in geo["outputs"]],
                         [("camera", "camera", f"{base}.camera.usd", 0.1, "Y"),
                          ("cloud", "points", f"{base}.cloud.ply", 0.1, "Y"),
                          ("mesh", "mesh", f"{base}.mesh.usd", 0.1, "Y")])
        self.assertEqual((camera["first"], camera["last"], [os.path.basename(f) for f in camera["also"]]),
                         (1001, 1003, [f"{base}.camera.nk"]))
        self.assertIn("In metres: Depth Anything 3's own scale times 2.5", camera["note"])
        self.assertTrue(mesh["note"].startswith("Frame 1002's depth as a surface"))
        self.assertGreater(cloud["points"], 500)
        self.assertGreater(mesh["faces"], 50)
        # They line up, in decimetres: the camera stands where the shot's did, 15 dm above the mesh.
        stage = Usd.Stage.Open(f"{folder}/{base}.camera.usd")
        where = np.array(UsdGeom.Xformable(stage.GetPrimAtPath("/camera")).ComputeLocalToWorldTransform(1003))
        self.assertTrue(np.allclose(where.reshape(4, 4)[3, :3], self.shot.centres[2] * [1, -1, -1] / 0.1, atol=1e-4))
        surface = Usd.Stage.Open(f"{folder}/{base}.mesh.usd")
        points = np.array(UsdGeom.Mesh(surface.GetPrimAtPath("/geo/mesh")).GetPointsAttr().Get())
        self.assertTrue(np.allclose(points[:, 1], -GROUND / 0.1, atol=1e-3))
        self.assertIn(b"Y", Path(f"{folder}/{base}.1001.exr").read_bytes()[:400])      # one float channel

    def test_a_scale_thats_a_guess_warns_the_job(self):
        a = self.ready(self.agent())
        job = self.farm.submit("da3_shot_camera", {"input": f"{TA.SEQ} 1001-1003"}, "ann")
        done, _ = self.comfyui_runs(a, job, off=[0.6, 1.0, 1.5])
        self.assertEqual((done["status"], done["error"]), ("done", None))
        self.assertEqual([w for w in done["warnings"] if "guess" in w], [
            "The scale of the Depth Anything 3 camera, point cloud, mesh and depth is a guess: the 3 sampled frames "
            "disagree by 50% on how many metres one of its units is. Measure something whose size you know and "
            "rescale all four together."])
        camera = done["outputs"]["geometry"]["outputs"][0]
        self.assertNotIn("warning", camera)                 # the job's, not the record's
        self.assertIn("which agree within 50%", camera["note"])

    def test_a_machine_without_the_environment_isnt_given_the_job(self):
        with mock.patch.object(adapters, "lacks", lambda envs, machine, environment="geo": (
                f"the environment geo isn't built on {machine}: run `python -m comfyfarm env install geo` there")):
            a = self.ready(self.agent())
            job = self.farm.submit("da3_shot_camera", {"input": f"{TA.SEQ} 1001-1003"}, "ann")
            self.beat(a)
            failed = self.job(job["id"])
            # The only machine there is can't: said at once, with what to do about it.
            self.assertEqual((failed["status"], failed["error"]), (
                "failed", "The farm machine can't run this workflow: the environment geo isn't built on gpu1: run "
                          "`python -m comfyfarm env install geo` there. Run `python -m comfyfarm check` on the farm "
                          "machine."))


for _name in dir(ThroughTheFarm.__mro__[1]):       # the harness's own tests are test_agent's to run
    if _name.startswith("test_") and _name not in vars(ThroughTheFarm):
        setattr(ThroughTheFarm, _name, None)


def CAT(values, dim):                              # torch.cat's call, with numpy
    return np.concatenate(values, axis=dim)


class HeadChunks(unittest.TestCase):
    """AI Farm DA3 Head Chunks: DA3's depth head on a few frames at a time gives what it gives
    on all of them at once, joined back in order; numpy's concatenate stands in for torch.cat."""

    class Head:                                     # a DPT head: each frame's depth on its own
        def __init__(self):
            self.calls = []

        def forward(self, feats, H, W, patch_start_idx=0, **kwargs):
            f = feats[0][0]                         # (B, S, N, C)
            self.calls.append((f.shape[1], H, W, kwargs))
            return {"depth": f.sum(-1) * H, "ray": np.stack([f.mean(-1)] * 6, -1) + W}

        def __call__(self, *args, **kwargs):        # as nn.Module calls its forward
            return self.forward(*args, **kwargs)

    def feats(self, views=20):
        rng = np.random.default_rng(3)
        return [(rng.random((1, views, 12, 4)), rng.random((1, views, 4))) for _ in range(4)]

    def test_the_same_depth_a_few_frames_at_a_time(self):
        from comfyfarm_nodes import da3_chunks as DC
        head, feats = self.Head(), self.feats(20)
        whole = head(feats, H=280, W=504, patch_start_idx=0)
        DC.patch_head(head, 8, cat=CAT)
        head.calls.clear()
        parts = head(feats, H=280, W=504, patch_start_idx=0, extra=1)
        self.assertEqual([c[0] for c in head.calls], [8, 8, 4])            # 20 views, 8 at a time
        self.assertEqual(head.calls[0][1:], (280, 504, {"extra": 1}))
        self.assertEqual(set(parts), {"depth", "ray"})
        for key in whole:
            self.assertEqual(parts[key].shape, whole[key].shape)
            self.assertTrue(np.array_equal(parts[key], whole[key]), key)
        self.assertIsInstance(head, self.Head)                              # Run DA3's isinstance checks hold

    def test_few_frames_go_as_they_are_and_repatching_doesnt_stack(self):
        from comfyfarm_nodes import da3_chunks as DC
        head = self.Head()
        DC.patch_head(head, 8, cat=CAT)
        DC.patch_head(head, 4, cat=CAT)                         # again: around the original
        head(self.feats(1), H=14, W=14)                                    # mono mode: one view
        head(self.feats(10), H=14, W=14)
        self.assertEqual([c[0] for c in head.calls], [1, 4, 4, 2])
        self.assertEqual(head.forward.comfyfarm_chunks, 4)

    def test_the_node(self):
        from comfyfarm_nodes import da3_chunks as DC
        diffusion = types.SimpleNamespace(head=self.Head())
        model = types.SimpleNamespace(model=types.SimpleNamespace(diffusion_model=diffusion))
        self.assertIs(DC.ComfyFarmDA3HeadChunks().patch(model, 8)[0], model)
        self.assertEqual(model.model.diffusion_model.head.forward.comfyfarm_chunks, 8)
        spec = DC.ComfyFarmDA3HeadChunks.INPUT_TYPES()["required"]
        self.assertEqual((spec["da3_model"], spec["frames_at_once"][1]["default"]), (("DA3_MODEL",), 8))


class CollectingAFileFromComfyUI(unittest.TestCase):
    def test_comfyuis_file_is_copied_to_a_path_given_as_text(self):
        """The generic route (artifacts.base) names the file it copies as text; ComfyUI's client
        took only a Path ('str' object has no attribute 'with_name', the spike on the 5090)."""
        try:
            import asyncio
            import httpx
            from comfyfarm.runners.comfy import ComfyClient
        except ImportError:
            self.skipTest("httpx isn't installed")
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)

        def view(request):
            self.assertEqual(dict(request.url.params), {"filename": "_cfj1_file.nk", "subfolder": "", "type": "output"})
            return httpx.Response(200, content=b"Camera2 {}\n")

        async def go():
            client = ComfyClient("http://comfy.test")
            await client.http.aclose()
            client.http = httpx.AsyncClient(base_url="http://comfy.test", transport=httpx.MockTransport(view))
            dest = os.path.join(tmp, "plate.rodin_v001.nk")
            await client.download("_cfj1_file.nk", "", "output", dest)
            await client.http.aclose()
            return dest
        dest = asyncio.run(go())
        self.assertEqual(Path(dest).read_bytes(), b"Camera2 {}\n")
        self.assertEqual(os.listdir(tmp), ["plate.rodin_v001.nk"])


if __name__ == "__main__":
    unittest.main()
