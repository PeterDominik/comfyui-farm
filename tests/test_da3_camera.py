"""The Depth Anything 3 spike (decision 0078): ComfyFarm Save Camera turns DA3's multi-view
camera (OpenCV world-to-camera matrices, pixel intrinsics) into a Nuke Camera2, and the
definition that runs it on rnd. Numpy stands in for torch."""
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "comfyui_nodes"))
from comfyfarm_nodes import save_camera as SC  # noqa: E402

from comfyfarm.runners.comfyui_workflow import Workflow  # noqa: E402


def world_to_camera(r_c2w: np.ndarray, centre) -> np.ndarray:
    """An OpenCV [R|t] for a camera at `centre` turned by r_c2w (camera axes in world)."""
    r = r_c2w.T
    return np.hstack([r, (-r @ np.asarray(centre, float))[:, None]])


def yaw(deg: float) -> np.ndarray:
    """A turn about OpenCV's y (down): the camera pans."""
    a = math.radians(deg)
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


def k(fx=500.0, cx=252.0, cy=142.0):
    return np.array([[fx, 0, cx], [0, fx, cy], [0, 0, 1.0]])


class Rotations(unittest.TestCase):
    def test_zxy_angles_rebuild_the_matrix(self):
        rng = np.random.default_rng(7)
        for _ in range(200):
            rx, ry, rz = rng.uniform(-1.5, 1.5), rng.uniform(-3.1, 3.1), rng.uniform(-3.1, 3.1)
            r = SC.rotation_zxy(rx, ry, rz)
            self.assertTrue(np.allclose(SC.rotation_zxy(*SC.euler_zxy(r)), r, atol=1e-9))
        r = SC.rotation_zxy(math.pi / 2, 0.3, 0.0)                   # straight down: z folds into y
        self.assertTrue(np.allclose(SC.rotation_zxy(*SC.euler_zxy(r)), r, atol=1e-9))


class Cameras(unittest.TestCase):
    def test_at_the_origin_looking_ahead_is_nukes_rest(self):
        cam = SC.nuke_cameras(np.array([world_to_camera(np.eye(3), [0, 0, 0])]), np.array([k()]))[0]
        self.assertTrue(np.allclose(cam["translate"], [0, 0, 0]) and np.allclose(cam["rotate"], [0, 0, 0]))
        self.assertAlmostEqual(cam["hfov"], 2 * math.atan(252 / 500))

    def test_its_place_and_where_it_looks(self):
        """y and z flip with the world (y-up, as ComfyUI's DA3 mesh is); Nuke's camera looks
        down its -z where DA3's looks down +z, at the same world point."""
        r = yaw(30) @ np.array([[1, 0, 0], [0, math.cos(0.2), -math.sin(0.2)], [0, math.sin(0.2), math.cos(0.2)]])
        cam = SC.nuke_cameras(np.array([world_to_camera(r, [1, 2, 3])]), np.array([k()]))[0]
        self.assertTrue(np.allclose(cam["translate"], [1, -2, -3]))
        r_nuke = SC.rotation_zxy(*np.radians(cam["rotate"]))
        self.assertTrue(np.allclose(r_nuke @ [0, 0, -1], SC.AXES @ (r @ [0, 0, 1])))      # where it looks
        self.assertTrue(np.allclose(r_nuke @ [0, 1, 0], SC.AXES @ (r @ [0, -1, 0])))      # which way is up
        # A turn about OpenCV's y (down) is the opposite turn about Nuke's y (up).
        self.assertAlmostEqual(cam["rotate"][1], -30.0, places=6)

    def test_a_pan_past_180_doesnt_flip(self):
        es = [world_to_camera(yaw(a), [0, 0, 0]) for a in range(150, 231, 20)]
        ys = [c["rotate"][1] for c in SC.nuke_cameras(np.array(es), np.array([k()] * len(es)))]
        self.assertTrue(np.allclose(np.diff(ys), ys[1] - ys[0]), ys)                         # steady steps
        self.assertAlmostEqual(abs(ys[1] - ys[0]), 20.0, places=6)


class Script(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def geometry(self, n=3):
        es = [world_to_camera(yaw(5 * i), [0.1 * i, 0, 0]) for i in range(n)]
        return {"mode": "multiview", "extrinsics": np.array([es]), "intrinsics": np.array([[k()] * n]),
                "depth": np.ones((n, 284, 504), np.float32)}

    def test_a_camera2_keyed_on_the_shots_frames(self):
        path = SC.save_camera(self.geometry(), "1001,1002,1003", self.tmp, "_cfj1_file")
        self.assertEqual(os.path.basename(path), "_cfj1_file.nk")
        text = Path(path).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Depth Anything 3 multi-view camera: 3 frames (1001-1003) at 504 x 284."))
        self.assertIn("Camera2 {\n inputs 0\n rot_order ZXY\n translate {{curve x1001 0 x1002 0.1 x1003 0.2} "
                      "{curve x1001 0 x1002 0 x1003 0} {curve x1001 0 x1002 0 x1003 0}}", text)
        self.assertIn(f" focal {{{{curve x1001 {36 * 500 / 504:.6g}", text)                  # 36 mm wide filmback
        self.assertIn(" haperture 36\n vaperture 20.2857\n name DA3_camera\n}", text)     # 36 x 284 / 504
        self.assertFalse(os.path.exists(path + ".part"))

    def test_frames_from_the_loader_or_counted(self):
        self.assertEqual(SC.parse_frames("1001,1002,1005", 3), [1001, 1002, 1005])
        self.assertEqual(SC.parse_frames("", 3), [1, 2, 3])
        self.assertEqual(SC.parse_frames("1001,1002", 3), [1, 2, 3])       # not one each: counted

    def test_mono_mode_solves_no_camera(self):
        with self.assertRaises(ValueError) as e:
            SC.save_camera({"mode": "mono", "depth": np.ones((1, 4, 4))}, "", self.tmp, "c")
        self.assertIn("needs Run Depth Anything 3 in multiview mode", str(e.exception))
        g = self.geometry()
        g["extrinsics"][0, 1, 0, 0] = np.nan
        with self.assertRaises(ValueError) as e:
            SC.save_camera(g, "", self.tmp, "c")
        self.assertIn("pose estimation failed", str(e.exception))

    def test_the_node(self):
        import types
        sys.modules["folder_paths"] = types.SimpleNamespace(get_output_directory=lambda: self.tmp)
        self.addCleanup(sys.modules.pop, "folder_paths", None)
        out = SC.ComfyFarmSaveCamera().save(self.geometry(), "_cfj1_file", "1001,1002,1003")
        self.assertEqual(out, {"ui": {"files": [{"filename": "_cfj1_file.nk", "subfolder": "", "type": "output"}]}})
        self.assertTrue(SC.ComfyFarmSaveCamera.OUTPUT_NODE)


class CollectingTheCamera(unittest.TestCase):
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
            dest = os.path.join(tmp, "plate.da3cam_v001.nk")
            await client.download("_cfj1_file.nk", "", "output", dest)
            await client.http.aclose()
            return dest
        dest = asyncio.run(go())
        self.assertEqual(Path(dest).read_bytes(), b"Camera2 {}\n")
        self.assertEqual(os.listdir(tmp), ["plate.da3cam_v001.nk"])


class TheSpike(unittest.TestCase):
    def test_the_definition(self):
        wf = Workflow(REPO / "workflows" / "da3_shot_camera")
        self.assertEqual(wf.problems, [])
        self.assertEqual((wf.task, wf.frames_ext, wf.makes_preview, wf.writes), ("utility", "exr", False,
                                                                                 {"file": {"ext": "nk"}}))
        self.assertEqual(wf.models, [{"file": "depth_anything_3_base.safetensors", "licence": "apache-2.0"}])
        p = wf.build(wf.validate({"input": "x"}), out_dir="/o", frames_prefix="raw",
                     writes={"file": {"prefix": "_cfj1_file", "dir": "/o", "ext": "nk"}})
        run = p["93"]["inputs"]
        self.assertEqual((run["mode"], run["mode.pose_method"], run["resolution"], run["image"]),
                         ("multiview", "cam_dec", 504, ["97", 0]))
        self.assertEqual(p["110"]["inputs"], {"filename_prefix": "_cfj1_file", "da3_geometry": ["93", 0],
                                              "frame_numbers": ["97", 3]})
        self.assertEqual((p["108"]["inputs"]["bit_depth"], p["92"]["inputs"]["output.normalization"]), ("32", "raw"))
        # ComfyUI's DA3 camera decoder casts its input to float32, not its weights: fp32 or it stops.
        self.assertEqual(p["94"]["inputs"]["weight_dtype"], "fp32")
        # Its depth head 8 frames at a time (ComfyFarm DA3 Head Chunks, between the loader and DA3).
        self.assertEqual((p["93"]["inputs"]["da3_model"], p["111"]["inputs"]), (["111", 0],
                         {"frames_at_once": 8, "da3_model": ["94", 0]}))
        self.assertNotIn("precision", wf.params)
        with self.assertRaises(Exception):
            wf.validate({"input": "x", "resolution": "500"})                  # not a multiple of 14

    def test_rnd_only_in_the_example_policy(self):
        import yaml
        rules = yaml.safe_load((REPO / "policy.example.yaml").read_text(encoding="utf-8"))["shows"]
        spike = next(r for r in rules if r["name"] == "spikes-on-rnd")
        self.assertEqual((spike["shows"], spike["except"], spike["deny"]), (["*"], ["rnd"], ["da3_shot_camera"]))


if __name__ == "__main__":
    unittest.main()


def CAT(values, dim):                              # torch.cat's call, with numpy
    return np.concatenate(values, axis=dim)


class HeadChunks(unittest.TestCase):
    """ComfyFarm DA3 Head Chunks: DA3's depth head on a few frames at a time gives what it gives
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
        import types
        diffusion = types.SimpleNamespace(head=self.Head())
        model = types.SimpleNamespace(model=types.SimpleNamespace(diffusion_model=diffusion))
        self.assertIs(DC.ComfyFarmDA3HeadChunks().patch(model, 8)[0], model)
        self.assertEqual(model.model.diffusion_model.head.forward.comfyfarm_chunks, 8)
        spec = DC.ComfyFarmDA3HeadChunks.INPUT_TYPES()["required"]
        self.assertEqual((spec["da3_model"], spec["frames_at_once"][1]["default"]), (("DA3_MODEL",), 8))
