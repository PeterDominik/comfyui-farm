"""Depth Anything 3 on several plates (decision 0294): the farm nodes that join two to four
plates into one multi-view run and take it apart again, and the definition through a manager
and an agent.

test_da3_geometry's made-up shot stands in for Depth Anything 3: its first frames are plate A,
the rest plate B, all in one world. Numpy stands in for torch.

    python -m unittest tests.test_da3_plates -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "comfyui_nodes"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from comfyfarm_nodes import da3_geometry as DG  # noqa: E402
from comfyfarm_nodes import da3_plates as DP  # noqa: E402
from comfyfarm_nodes import save_image as SI  # noqa: E402
import test_da3_geometry as TG  # noqa: E402

from comfyfarm import adapters  # noqa: E402
from comfyfarm.envs import build as EB  # noqa: E402
from comfyfarm.fileio import farmnodes  # noqa: E402
from comfyfarm.runners.comfyui_workflow import Workflow  # noqa: E402

H, W = TG.H, TG.W
TA = TG.TA


def plates(*shapes, numbers=None):
    """Made-up plates of (frames, height, width), each frame filled with its plate's number."""
    out = [np.full((n, h, w, 3), i + 1, np.float32) for i, (n, h, w) in enumerate(shapes)]
    numbers = numbers or [",".join(str(1001 + f) for f in range(n)) for n, _h, _w in shapes]
    return out, numbers


class Joining(unittest.TestCase):
    def test_a_plate_fits_plate_a_with_its_shape_and_centre(self):
        self.assertEqual(DP.fit(54, 96, 108, 192), [0, 0, 108, 192])            # the same shape, scaled
        self.assertEqual(DP.fit(100, 100, 108, 192), [0, 42, 108, 108])        # square: black either side
        self.assertEqual(DP.fit(1080, 2560, 1080, 1920), [135, 0, 810, 1920])    # wider: black above and below
        top, left, h, w = DP.fit(101, 333, 108, 192)
        self.assertEqual(((108 - h) % 2, (192 - w) % 2, top * 2 + h, left * 2 + w), (0, 0, 108, 192))

    def test_the_batch_and_where_each_plate_is(self):
        images, numbers = plates((2, H, W), (3, 100, 100))
        batch, lay = DP.join(images + [None, None], numbers + ["", ""])
        self.assertEqual(batch.shape, (5, H, W, 3))
        self.assertEqual(lay, {"height": H, "width": W, "plates": [
            {"name": "a", "start": 0, "count": 2, "frames": [1001, 1002], "size": [H, W], "box": [0, 0, H, W]},
            {"name": "b", "start": 2, "count": 3, "frames": [1001, 1002, 1003], "size": [100, 100],
             "box": [0, 42, 108, 108]}]})
        self.assertTrue((batch[:2] == 1).all())
        self.assertTrue((batch[2:, :, 42:150] == 2).all())
        self.assertTrue((batch[2:, :, :42] == 0).all() and (batch[2:, :, 150:] == 0).all())
        # Taken back out, each plate is its own frames at its box.
        self.assertEqual(DP.crop(batch, lay, "B").shape, (3, 108, 108, 3))
        self.assertTrue((DP.crop(batch, lay, "b") == 2).all())
        self.assertTrue(np.array_equal(DP.crop(batch, lay, "A"), batch[:2]))

    def test_an_optional_plate_left_empty_is_not_one(self):
        """AI Farm Load Images gives an optional input left empty as one black 64 x 64 image with no
        frame numbers."""
        images, numbers = plates((2, H, W), (2, H, W), (1, 64, 64), (3, H, W))
        batch, lay = DP.ComfyFarmJoinPlates().join(images[0], numbers[0], images[1], numbers[1], images[2], "",
                                                   images[3], numbers[3])
        lay = DP.read_layout(lay)
        self.assertEqual([(p["name"], p["start"], p["count"]) for p in lay["plates"]],
                         [("a", 0, 2), ("b", 2, 2), ("d", 4, 3)])
        self.assertEqual(len(batch), 7)
        with self.assertRaises(ValueError) as e:
            DP.plate(lay, "c")
        self.assertEqual(str(e.exception), "There is no plate C in this run: it has A, B, D.")

    def test_what_is_refused(self):
        images, numbers = plates((2, H, W), (1, 64, 64))
        with self.assertRaises(ValueError) as e:
            DP.join(images, [numbers[0], ""])
        self.assertEqual(str(e.exception), "Depth Anything 3 on several plates needs plate A and at least one more: "
                                           "give plate B.")
        images, numbers = plates((200, 4, 4), (101, 4, 4))
        with self.assertRaises(ValueError) as e:
            DP.join(images, numbers)
        self.assertEqual(str(e.exception), "The plates have 301 frames together (A 200, B 101), and Depth Anything "
                                           "3 takes at most 300 at once: give each a shorter range.")
        for bad in ("", "[]", "{}", "nonsense"):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                DP.read_layout(bad)
            self.assertIn("`plates` needs to be AI Farm Join Plates' own output", str(e.exception))

    def test_frames_of_every_plate_are_sampled(self):
        images, numbers = plates((10, 4, 4), (30, 4, 4), (2, 4, 4))
        _, lay = DP.join(images, numbers)
        picked = DP.sample_plates(lay, 16)
        # Shared by length, at least two of each, the ends of each among them, plate A's middle frame too.
        self.assertEqual(picked, [0, 3, 5, 6, 9] + [10, 13, 16, 19, 22, 24, 27, 30, 33, 36, 39] + [40, 41])
        self.assertIn(1009 - 1001, DP.sample_plates(lay, 16, mesh_frame=1009))
        got, said = DP.ComfyFarmSamplePlates().pick(np.arange(42), json.dumps(lay), 16, 0)
        self.assertEqual((got.tolist(), said), (picked, ",".join(map(str, picked))))

    def test_the_black_around_a_plate_has_no_depth(self):
        lay = {"height": 4, "width": 6, "plates": [
            {"name": "a", "start": 0, "count": 1, "frames": [1], "size": [4, 6], "box": [0, 0, 4, 6]},
            {"name": "b", "start": 1, "count": 2, "frames": [1, 2], "size": [4, 4], "box": [0, 1, 4, 4]}]}
        geometry = {"depth": np.ones((3, 4, 6), np.float32)}
        out = DP.clear_outside(geometry, lay)
        self.assertTrue((out["depth"][0] == 1).all())
        self.assertEqual(out["depth"][1:].sum(axis=(1, 2)).tolist(), [16.0, 16.0])
        self.assertTrue((out["depth"][1:, :, [0, 5]] == 0).all())
        self.assertTrue((geometry["depth"] == 1).all())                       # what came in is as it was
        with self.assertRaises(ValueError) as e:
            DP.clear_outside({"depth": np.ones((2, 4, 6))}, lay)
        self.assertIn("run Depth Anything 3 on AI Farm Join Plates' images", str(e.exception))


class Saving(unittest.TestCase):
    """The made-up shot's frames 0-2 are plate A (1001-1003), 3-5 plate B (2001-2003)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.shot = TG.Shot(frames=6)
        self.lay = DP.layout([(H, W), (H, W)], [3, 3], ["1001,1002,1003", "2001,2002,2003"])

    def save(self, lay=None):
        lay = lay or self.lay
        picked = DP.sample_plates(lay, 4)
        metric = self.shot.metric(picked)
        geometry, depth = DP.ComfyFarmDA3PlatesMetres().scale(self.shot.geometry, json.dumps(lay), metric,
                                                              ",".join(map(str, picked)), 0.1)
        wrote = DP.save_plates(geometry, lay, self.tmp, "_cfj1_geometry", TG.RES, ",".join(map(str, picked)), metric,
                               1002, 3000, 800)
        arrays = {}
        for p in wrote:
            with np.load(p, allow_pickle=False) as z:
                arrays[os.path.basename(p)[len("_cfj1_geometry_"):-4]] = {k: z[k] for k in z.files}
        said = {n: json.loads(Path(self.tmp, f"_cfj1_geometry_{n}.json").read_text(encoding="utf-8")) for n in arrays}
        return arrays, said, depth

    def test_a_camera_for_each_plate_in_one_world(self):
        arrays, said, depth = self.save()
        self.assertEqual(list(arrays), ["camera_a", "camera_b", "cloud", "mesh"])
        a, b = arrays["camera_a"], arrays["camera_b"]
        self.assertEqual((a["frames"].tolist(), b["frames"].tolist()), ([1001, 1002, 1003], [2001, 2002, 2003]))
        self.assertEqual((int(b["width"]), int(b["height"])), (W, H))
        self.assertTrue(np.allclose(np.concatenate([a["focal_px"], b["focal_px"]]), TG.FOCAL))
        # Where each stands, in metres, y up: plate B's cameras are the shot's frames 3-5.
        both = np.concatenate([a["camera_to_world"], b["camera_to_world"]])
        for i, centre in enumerate(self.shot.centres):
            self.assertTrue(np.allclose(both[i, :3, 3], centre * [1, -1, -1], atol=1e-5))
        self.assertEqual(said["camera_b"], {"note": (
            "Depth Anything 3's camera of plate B, 3 frame(s) (2001-2003), solved with plate(s) A in one world. "
            "In metres: Depth Anything 3's own scale times 2.5, by DA3 Metric-Large's depth of 5 frame(s), which "
            "agree within 1%.")})
        # The cloud is of both plates and lies on the one ground; the mesh is plate A's.
        self.assertTrue(np.allclose(arrays["cloud"]["points"][:, 1], -TG.GROUND, atol=1e-4))
        self.assertIn("from 5 frames (3 of plate A, 2 of plate B)", said["cloud"]["note"])
        self.assertTrue(said["mesh"]["note"].startswith("Plate A's frame 1002's depth as a surface"))
        self.assertEqual(depth.shape, (6, H, W, 1))
        self.assertEqual(DP.ComfyFarmPlateFrames().take(depth, json.dumps(self.lay), "A")[0].shape, (3, H, W, 1))
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith(".part")], [])

    def test_a_plate_of_another_shape_is_seen_through_its_box(self):
        """Plate B half as tall as A, on A's canvas: black above and below, which has no depth."""
        lay = DP.layout([(H, W), (H // 2, W)], [3, 3], ["1001,1002,1003", "2001,2002,2003"])
        top, _left, h, w = lay["plates"][1]["box"]
        self.assertEqual((top, h, w), (27, 54, W))
        arrays, _said, _ = self.save(lay)
        b = arrays["camera_b"]
        # Its own size, with the lens of the canvas: the same focal length in pixels and the same centre.
        self.assertEqual((int(b["width"]), int(b["height"])), (W, 54))
        self.assertTrue(np.allclose(b["focal_px"], TG.FOCAL))
        # Plate B's frames give points only from inside its box: half of each frame, so fewer in all
        # than when it fills the canvas, and the same from plate A's.
        full, _said, _ = self.save()
        self.assertLess(len(arrays["cloud"]["points"]), len(full["cloud"]["points"]))
        self.assertGreater(len(arrays["cloud"]["points"]), len(full["cloud"]["points"]) // 2)

    def test_the_node_writes_what_the_definition_names(self):
        wf = Workflow(REPO / "workflows" / "da3_multi_plate")
        self.assertEqual(list(wf.writes["geometry"]), list(DP.NAMES))


class TheDefinition(unittest.TestCase):
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "da3_multi_plate")

    def test_what_it_takes_and_writes(self):
        wf = self.wf
        self.assertEqual((wf.problems, wf.wiring_problems), ([], []))
        self.assertEqual((wf.label, wf.task, wf.frames_ext, wf.makes_preview),
                         ("Depth Anything 3 on several plates", "utility", "exr", False))
        self.assertEqual(wf.port.name, "input")                               # plate A names the outputs
        self.assertEqual([(p.name, p.required) for p in wf.ports.values()],
                         [("input", True), ("plate_b", True), ("plate_c", False), ("plate_d", False)])
        geo = wf.writes["geometry"]
        self.assertEqual({n: (o["role"], o["required"]) for n, o in geo.items()}, {
            "camera_a": ("camera", True), "camera_b": ("camera", True), "camera_c": ("camera", False),
            "camera_d": ("camera", False), "cloud": ("points", True), "mesh": ("mesh", True)})
        self.assertTrue(all(o["adapt"] == {"from": "arrays"} for o in geo.values()))
        self.assertEqual(wf.models, [{"file": "depth_anything_3_base.safetensors", "licence": "apache-2.0"},
                                     {"file": "depth_anything_3_metric_large.safetensors", "licence": "apache-2.0"}])
        self.assertEqual(wf.environments, ["geo"])

    def test_the_graph_for_a_job(self):
        wf = self.wf
        seq = SimpleSeq
        p = wf.build(wf.validate({"input": "x", "plate_b": "y", "resolution": 518, "mesh_frame": 1042, "samples": 8}),
                     seq("/a.%04d.png", 1001, 1003), out_dir="/o", frames_prefix="raw",
                     inputs={"plate_b": seq("/b.%04d.png", 2001, 2005)},
                     writes={"geometry": {"prefix": "_cfj1_geometry", "dir": "/o", "ext": None, "scene_unit": 0.1}})
        # Plates C and D left empty: their loaders give a black image and no frame numbers.
        self.assertEqual((p["99"]["inputs"]["path"], p["99"]["inputs"]["optional"]), ("", True))
        self.assertEqual((p["100"]["inputs"]["path"], p["100"]["inputs"]["optional"]), ("", True))
        self.assertNotEqual(p["98"]["inputs"]["path"], "")
        shot = p["93"]["inputs"]
        self.assertEqual((shot["mode"], shot["resolution"], shot["image"]), ("multiview", 518, ["120", 0]))
        self.assertEqual(p["121"]["inputs"], {"count": 8, "mesh_frame": 1042, "images": ["120", 0],
                                              "plates": ["120", 1]})
        self.assertEqual((p["114"]["inputs"]["mode"], p["114"]["inputs"]["image"]), ("mono", ["121", 0]))
        self.assertEqual(p["122"]["inputs"]["scene_unit"], 0.1)
        self.assertEqual((p["123"]["inputs"]["plate"], p["108"]["inputs"]["images"]), ("A", ["123", 0]))
        save = p["124"]["inputs"]
        self.assertEqual((save["output_path"], save["filename_prefix"], save["resolution"], save["mesh_frame"]),
                         ("/o", "_cfj1_geometry", 518, 1042))
        self.assertEqual((save["da3_geometry"], save["plates"], save["picked"], save["sky_geometry"]),
                         (["122", 0], ["120", 1], ["121", 1], ["114", 0]))

    def test_every_farm_node_the_graph_names_is_wired_as_its_class_takes_it(self):
        graph = json.loads((REPO / "workflows/da3_multi_plate/workflow_api.json").read_text(encoding="utf-8"))
        seen = set()
        for node in graph.values():
            cls = getattr(DP, node["class_type"], None) or getattr(DG, node["class_type"], None)
            if cls is None:
                continue
            seen.add(node["class_type"])
            spec = cls.INPUT_TYPES()
            known = {**spec["required"], **spec.get("optional", {})}
            self.assertLessEqual(set(node["inputs"]), set(known), node["class_type"])
            self.assertLessEqual(set(spec["required"]), set(node["inputs"]), node["class_type"])
        self.assertLessEqual({"ComfyFarmJoinPlates", "ComfyFarmSamplePlates", "ComfyFarmDA3PlatesMetres",
                              "ComfyFarmPlateFrames", "ComfyFarmSaveDA3Plates"}, seen)
        self.assertLessEqual(seen, set(farmnodes.CLASSES) - {"ComfyFarmLoadImages"} | {"ComfyFarmLoadImages"})

    def test_rnd_only_in_the_example_policy(self):
        import yaml
        rules = yaml.safe_load((REPO / "policy.example.yaml").read_text(encoding="utf-8"))["shows"]
        spike = next(r for r in rules if r["name"] == "spikes-on-rnd")
        self.assertIn("da3_multi_plate", spike["deny"])


def SimpleSeq(pattern: str, first: int, last: int):
    """A resolved input sequence, as the manager gives one to the graph."""
    from comfyfarm.fileio.inputs import Sequence
    folder, _, name = pattern.rpartition("/")
    return Sequence(raw=f"{pattern} {first}-{last}", farm_path=pattern, directory=folder + "/", filename=name,
                    first=first, last=last, frame_count=last - first + 1, skip=0, cap=0, show="rnd", shot=None)


@unittest.skipIf(TA is None or TA.Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(TG.LIBRARIES, TG.NEEDS)
class ThroughTheFarm(TA.AgentTests if TA else unittest.TestCase):
    """The definition as the repo has it, planned by the manager, its graph built by an agent,
    the farm's nodes run in ComfyUI's place on the made-up shot, and the adapter writing a camera
    for each plate."""

    def setUp(self):
        super().setUp()
        self.cfg.geometry.scene_unit = 0.1
        for target, name, value in ((adapters, "lacks", lambda envs, machine, environment="geo": None),
                                    (EB, "current_python", lambda root, name: Path(sys.executable))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.shot = TG.Shot(frames=5, resolution=504)       # plate A: 1001-1003, plate B: 1001-1002

    def comfyui_runs(self, a, job):
        pid = self.dispatched(a, job)
        p = a.runner.client.prompts[pid]
        self.msg(a, "execution_start", prompt_id=pid)
        sample, metres, frames, save = (p[n]["inputs"] for n in ("121", "122", "108", "124"))
        _, lay = DP.ComfyFarmJoinPlates().join(self.shot.geometry["image"][:3], "1001,1002,1003",
                                               self.shot.geometry["image"][3:], "1001,1002")
        _, picked = DP.ComfyFarmSamplePlates().pick(self.shot.geometry["image"], lay, sample["count"],
                                                    sample["mesh_frame"])
        metric = self.shot.metric(DG.parse_picked(picked, 5))
        geometry, depth = DP.ComfyFarmDA3PlatesMetres().scale(self.shot.geometry, lay, metric, picked,
                                                              metres["scene_unit"], metres["metric_focal"])
        a_depth, = DP.ComfyFarmPlateFrames().take(depth, lay, frames.get("plate", "A"))
        SI.save_images(a_depth, frames["output_path"], frames["filename_prefix"], bit_depth=32)
        DP.ComfyFarmSaveDA3Plates().save(geometry, lay, save["output_path"], save["filename_prefix"],
                                         save["resolution"], picked, metric, save["mesh_frame"], 3000, 800,
                                         save["resize_method"])
        a.runner.client.hist[pid] = {"outputs": {}, "status": {"status_str": "success", "completed": True}}
        self.msg(a, "execution_success", prompt_id=pid)
        self.until(lambda: self.job(job["id"])["status"] in ("done", "failed"), what="done")
        return self.job(job["id"]), p

    def test_a_camera_for_each_plate_the_cloud_the_mesh_and_plate_as_depth(self):
        a = self.ready(self.agent())
        asked = {"input": f"{TA.SEQ} 1001-1003", "plate_b": f"{TA.SEQ} 1001-1002"}
        job = self.farm.submit("da3_multi_plate", asked, "ann")
        done, p = self.comfyui_runs(a, job)
        self.assertEqual((done["status"], done["error"]), ("done", None))
        folder, base = done["output_dir"], "abc_0010.pre.v1.da3plates_v001"
        self.assertEqual(sorted(os.listdir(folder)), [
            f"{base}.1001.exr", f"{base}.1002.exr", f"{base}.1003.exr", f"{base}.camera_a.nk",
            f"{base}.camera_a.usd", f"{base}.camera_b.nk", f"{base}.camera_b.usd", f"{base}.cloud.ply",
            f"{base}.mesh.usd"])
        geo = done["outputs"]["geometry"]["outputs"]
        self.assertEqual([(r["name"], r["role"], r.get("first"), r.get("last")) for r in geo], [
            ("camera_a", "camera", 1001, 1003), ("camera_b", "camera", 1001, 1002), ("cloud", "points", None, None),
            ("mesh", "mesh", None, None)])
        # Plates C and D were left empty: no camera of theirs, and nothing said of it.
        self.assertEqual([w for w in done["warnings"] or [] if "camera_c" in w or "camera_d" in w], [])


for _name in dir(ThroughTheFarm.__mro__[1]):       # the harness's own tests are test_agent's to run
    if _name.startswith("test_") and _name not in vars(ThroughTheFarm):
        setattr(ThroughTheFarm, _name, None)


if __name__ == "__main__":
    unittest.main()
