"""Kimodo text to motion (workflows/kimodo_motion): the definition, its environment, what its process does around the
model, and the Maya scene it writes from a BVH.

Kimodo itself needs a GPU, torch and 18 GB of weights, so nothing here runs it: a stand-in model and writer take its
place, and the tests check what the run asks of them and what it leaves. The Maya scene is the farm's own code
(maya_scene.py, the standard library only): its tests read a small BVH and check the joints, rotation orders and keys
Maya is given. What Kimodo makes of a prompt, and Maya of the scene, is the pilot's to show.

    python -m unittest tests.test_kimodo -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from comfyfarm.definitions import DefinitionRegistry
from comfyfarm.envs import spec as ES
from comfyfarm.manager import policy as PO

REPO = Path(__file__).resolve().parent.parent
KIMODO = REPO / "workflows" / "kimodo_motion"

BVH = """HIERARCHY
ROOT Root
{
  OFFSET 0 0 0
  CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation
  JOINT Hips
  {
    OFFSET 0.0 100.0 0.0
    CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation
    JOINT Left-Up.Leg
    {
      OFFSET 10 -5 0
      CHANNELS 3 Yrotation Xrotation Zrotation
      End Site
      {
        OFFSET 0 -40 0
      }
    }
  }
}
MOTION
Frames: 2
Frame Time: 0.0416667
0 0 0 0 0 0 1 95 2 10 20 30 5 6 7
0 0 0 0 0 0 1.5 94 3 11 21 31 -0.0000001 6 7
"""


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"kimodo_{name}", KIMODO / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Definition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = DefinitionRegistry(REPO / "workflows")
        cls.wf = cls.reg.workflows["kimodo_motion"]

    def test_a_process_in_its_own_environment_on_linux(self):
        wf = self.wf
        self.assertEqual(wf.problems, [])
        self.assertEqual((wf.runner_type, wf.task, wf.provider), ("process", "motion", "python-local"))
        raw = __import__("yaml").safe_load((KIMODO / "process.yaml").read_text(encoding="utf-8"))
        self.assertEqual(raw["runner"]["environment"], "kimodo")
        self.assertEqual(raw["requires"], {"tags": ["linux"]})
        self.assertEqual(raw["writes"], {"file": {}})           # every file it writes: .bvh, .ma, .npz, .json
        self.assertTrue(raw["params"]["prompt"]["required"])
        self.assertTrue(raw["params"]["output_path"]["required"])   # no input: the folder says the show and shot

    def test_its_weights_are_in_the_farms_weights_folder(self):
        run = load("run")
        self.assertEqual(self.wf.weights, {
            run.KIMODO_FILE: f"kimodo/{run.MODEL}/{run.KIMODO_FILE}",
            run.LLAMA_FILE: f"kimodo/text_encoders/meta-llama/Meta-Llama-3-8B-Instruct/{run.LLAMA_FILE}",
            run.MNTP_FILE: f"kimodo/text_encoders/McGill-NLP/{run.MNTP}/{run.MNTP_FILE}"})

    def test_cleared_for_production_by_the_licence_rules(self):
        """The NVIDIA Open Model License and Llama 3's are in policy.example.yaml's production list: production
        shows and rnd both run it."""
        self.assertEqual({m["licence"] for m in self.wf.models}, {"nvidia-open-model-license", "llama-3-community",
                                                                  "mit"})
        rules = PO.parse((REPO / "policy.example.yaml").read_text(encoding="utf-8"), known=set(self.reg.workflows))

        def refused(show):
            return next((r.name for r in rules.licences if r.matches(show) and r.offending(self.wf.models)), None)
        self.assertIsNone(refused("raa"))
        self.assertIsNone(refused("rnd"))


class Environment(unittest.TestCase):
    def test_kimodo_at_one_commit_and_the_demo_left_out(self):
        spec = ES.load("kimodo")
        self.assertEqual(spec.platforms, ["linux"])
        project = tomllib.loads((spec.folder / "pyproject.toml").read_text(encoding="utf-8"))
        rev = project["tool"]["uv"]["sources"]["kimodo"]["rev"]
        self.assertEqual(load("run").COMMIT, rev)
        lock = tomllib.loads((spec.folder / "uv.lock").read_text(encoding="utf-8"))
        names = {p["name"] for p in lock["package"]}
        [kimodo] = [p for p in lock["package"] if p["name"] == "kimodo"]
        self.assertTrue(kimodo["source"]["git"].endswith("#" + rev), kimodo["source"])
        self.assertFalse(names & {"gradio", "scenepic"}, names)
        self.assertLessEqual({"torch", "transformers", "peft", "bvhio", "hydra-core"}, names)
        versions = {p["name"]: p["version"] for p in lock["package"]}
        self.assertEqual((versions["torch"], versions["transformers"]), ("2.14.1", "5.1.0"))


class TheAsks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kr = load("run")

    def test_one_action_a_line(self):
        r = self.kr
        self.assertEqual(r.actions("A person walks forward.\n\n  then   waves. Twice  \n"),
                         ["A person walks forward.", "then waves, Twice."])
        with self.assertRaisesRegex(r.Stop, "Describe the motion"):
            r.actions(" \n . ")
        with self.assertRaisesRegex(r.Stop, "up to 8"):
            r.actions("\n".join(f"step {k}" for k in range(9)))

    def test_seconds_for_all_or_one_an_action(self):
        r = self.kr
        self.assertEqual(r.durations("4", 3), [4.0, 4.0, 4.0])
        self.assertEqual(r.durations("4 3, 5", 3), [4.0, 3.0, 5.0])
        self.assertEqual(r.durations(None, 2), [5.0, 5.0])
        self.assertEqual(r.kimodo_frames([4.0, 0.5]), [120, 15])
        with self.assertRaisesRegex(r.Stop, "2 lengths for 3 actions"):
            r.durations("4 3", 3)
        with self.assertRaisesRegex(r.Stop, "out of range"):
            r.durations("12", 1)
        with self.assertRaisesRegex(r.Stop, "isn't a number"):
            r.durations("four", 1)

    def test_a_seed_a_take(self):
        r = self.kr
        self.assertEqual(r.take_seeds(7, 3), [7, 8, 9])
        picked = r.take_seeds(None, 2)
        self.assertEqual(picked[1], picked[0] + 1)


class Fixture(unittest.TestCase):
    """A job.json and a weights folder laid out as process.yaml says."""

    def setUp(self):
        self.kr = load("run")
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        r = self.kr
        w = t / "weights" / "kimodo"
        files = {r.KIMODO_FILE: w / r.MODEL / r.KIMODO_FILE,
                 r.LLAMA_FILE: w / "text_encoders/meta-llama/Meta-Llama-3-8B-Instruct" / r.LLAMA_FILE,
                 r.MNTP_FILE: w / "text_encoders/McGill-NLP" / r.MNTP / r.MNTP_FILE}
        for p in files.values():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
        (w / r.MODEL / "config.yaml").write_text("{}")
        for name in (r.MNTP, r.SUPERVISED):
            folder = w / "text_encoders/McGill-NLP" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / r.MNTP_FILE).write_bytes(b"x")
            (folder / "adapter_config.json").write_text(json.dumps(
                {"base_model_name_or_path": "meta-llama/Meta-Llama-3-8B-Instruct", "r": 16}))
        self.weights = {k: str(v) for k, v in files.items()}
        self.out = t / "out"
        self.out.mkdir()
        self.job_path = t / "job.json"

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, **params):
        t = Path(self.tmp.name)
        self.job_path.write_text(json.dumps({
            "params": {"prompt": "A person walks forward.\nThey wave.", **params}, "weights": self.weights,
            "events": str(t / "events.jsonl"), "result": str(t / "result.json"), "cancel": str(t / "cancel"),
            "writes": {"file": {"dir": str(self.out), "prefix": "_comfyfarm_1234abcd_file", "ext": None}}}))
        return self.kr.Job(str(self.job_path))


@unittest.skipUnless(sys.platform != "win32", "the run links the adapters' files, as on the farm's Linux machines")
class Offline(Fixture):
    def test_the_adapter_points_at_the_farms_llama(self):
        r = self.kr
        with tempfile.TemporaryDirectory() as scratch:
            env = r.offline_environment(self.job(), scratch, True)
            self.assertEqual(env["CHECKPOINT_DIR"], os.path.dirname(os.path.dirname(self.weights[r.KIMODO_FILE])))
            self.assertEqual((env["TEXT_ENCODER_MODE"], env["HF_HUB_OFFLINE"], env["TEXT_ENCODER_DEVICE"]),
                             ("local", "1", "cpu"))
            mntp = Path(env["TEXT_ENCODERS_DIR"]) / "McGill-NLP" / r.MNTP
            cfg = json.loads((mntp / "adapter_config.json").read_text())
            self.assertEqual(cfg, {"base_model_name_or_path": os.path.dirname(self.weights[r.LLAMA_FILE]), "r": 16})
            self.assertTrue((mntp / r.MNTP_FILE).is_symlink())
            self.assertTrue((Path(env["TEXT_ENCODERS_DIR"]) / "McGill-NLP" / r.SUPERVISED / r.MNTP_FILE).exists())
            # The weights folder's own copy is left as it was downloaded.
            src = Path(self.weights[r.MNTP_FILE]).parent / "adapter_config.json"
            self.assertIn("meta-llama/", src.read_text())

    def test_a_missing_folder_is_said_for_the_admin(self):
        r = self.kr
        os.remove(Path(self.weights[r.KIMODO_FILE]).parent / "config.yaml")
        with tempfile.TemporaryDirectory() as scratch, self.assertRaisesRegex(r.Stop, "config.yaml"):
            r.offline_environment(self.job(), scratch, False)
        sup = Path(self.weights[r.MNTP_FILE]).parent.parent / r.SUPERVISED / "adapter_config.json"
        (Path(self.weights[r.KIMODO_FILE]).parent / "config.yaml").write_text("{}")
        os.remove(sup)
        with tempfile.TemporaryDirectory() as scratch, self.assertRaisesRegex(r.Stop, r.SUPERVISED):
            r.offline_environment(self.job(), scratch, False)
        self.weights[r.LLAMA_FILE] = "/nowhere/" + r.LLAMA_FILE
        with tempfile.TemporaryDirectory() as scratch, self.assertRaisesRegex(r.Stop, "can't read Kimodo's weights"):
            r.offline_environment(self.job(), scratch, False)


@unittest.skipUnless(sys.platform != "win32", "the run links the adapters' files, as on the farm's Linux machines")
class Run(Fixture):
    def stand_ins(self, error=None):
        asked = {"generate": [], "write": []}

        def loader(env):
            asked["env"] = env
            return "model"

        def generate(model, texts, frames, seed, steps, clean_feet, fps):
            if error:
                raise error
            asked["generate"].append((texts, frames, seed, steps, clean_feet, fps))
            return {"frames": round(sum(frames) * fps / 30)}

        def write(job, take, motion, fps, start, standard_tpose, notes):
            asked["write"].append((take, fps, start, standard_tpose, notes))
            for ext in ("bvh", "ma", "npz"):
                Path(job.out(ext, take)).write_text(ext)
            return {"frames": motion["frames"], "joints": 77}
        return asked, loader, generate, write

    def test_takes_with_their_seeds_and_a_report(self):
        r = self.kr
        asked, loader, generate, write = self.stand_ins()
        report = r.run(self.job(seconds="4 2", takes=2, seed=40, fps=24, start_frame=1001, clean_feet=False),
                       loader, generate, write)
        self.assertEqual(asked["generate"], [(["A person walks forward.", "They wave."], [120, 60], 40, 100, False, 24.0),
                                             (["A person walks forward.", "They wave."], [120, 60], 41, 100, False, 24.0)])
        self.assertEqual([(k, fps, start, tpose) for k, fps, start, tpose, _ in asked["write"]],
                         [(1, 24.0, 1001, True), (2, 24.0, 1001, True)])
        self.assertIn("seed 41", asked["write"][1][4])
        self.assertEqual(sorted(os.listdir(self.out)), [
            "_comfyfarm_1234abcd_file.bvh", "_comfyfarm_1234abcd_file.json", "_comfyfarm_1234abcd_file.ma",
            "_comfyfarm_1234abcd_file.npz", "_comfyfarm_1234abcd_file_take2.bvh", "_comfyfarm_1234abcd_file_take2.ma",
            "_comfyfarm_1234abcd_file_take2.npz"])
        saved = json.loads((self.out / "_comfyfarm_1234abcd_file.json").read_text())
        self.assertEqual(saved["takes"][1]["seed"], 41)
        self.assertEqual((saved["takes"][0]["first_frame"], saved["takes"][0]["last_frame"]), (1001, 1144))
        self.assertEqual(report["model"], "Kimodo-SOMA-RP-v1.2")
        self.assertNotIn("TEXT_ENCODER_DEVICE", asked["env"])

    def test_a_rate_maya_lacks_is_refused_before_the_gpu(self):
        r = self.kr
        asked, loader, generate, write = self.stand_ins()
        with self.assertRaisesRegex(r.maya_scene.BvhError, "whole number"):
            r.run(self.job(fps=23.976), loader, generate, write)
        self.assertNotIn("env", asked)

    def test_out_of_memory_says_what_to_do(self):
        r = self.kr
        _, loader, generate, write = self.stand_ins(RuntimeError("CUDA out of memory. Tried to allocate 2 GiB"))
        with self.assertRaisesRegex(r.Stop, "Text encoder on CPU"):
            r.run(self.job(), loader, generate, write)


class MayaScene(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load("maya_scene")

    def test_a_bvh_is_read(self):
        b = self.m.read(BVH)
        self.assertEqual([j.name for j in b.joints], ["Root", "Hips", "Left-Up.Leg"])
        self.assertEqual([j.column for j in b.joints], [0, 6, 12])
        self.assertEqual(b.joints[1].offset, (0.0, 100.0, 0.0))
        self.assertEqual(len(b.frames), 2)
        self.assertAlmostEqual(b.fps, 24.0, places=3)

    def test_rotation_orders_as_maya_names_them(self):
        order = self.m.rotate_order
        self.assertEqual(self.m.ORDERS[order(["Zrotation", "Yrotation", "Xrotation"])], "xyz")
        self.assertEqual(self.m.ORDERS[order(["Yrotation", "Xrotation", "Zrotation"])], "zxy")
        self.assertEqual(self.m.ORDERS[order(["Xposition", "Yposition", "Zposition", "Xrotation", "Yrotation",
                                              "Zrotation"])], "zyx")

    def test_frame_rates(self):
        self.assertEqual([self.m.time_unit(f) for f in (24, 25, 30, 48, 60, 12)],
                         ["film", "pal", "ntsc", "show", "ntscf", "12fps"])
        with self.assertRaises(self.m.BvhError):
            self.m.time_unit(29.97)

    def test_the_scene(self):
        ma = self.m.write(self.m.read(BVH), start=1001, notes='take 1 "walk"')
        self.assertTrue(ma.startswith("//Maya ASCII"))
        self.assertIn("currentUnit -l centimeter -a degree -t film;", ma)
        self.assertIn('fileInfo "comfyfarm" "take 1 \\"walk\\"";', ma)
        self.assertIn('createNode joint -n "Hips" -p "Root";\n\tsetAttr ".t" -type "double3" 0 100 0 ;', ma)
        self.assertIn('createNode joint -n "Left_Up_Leg" -p "Hips";', ma)
        self.assertIn('setAttr ".ro" 2;', ma)                   # Y X Z channels: Z first, then X, then Y: zxy
        self.assertEqual(ma.count("createNode joint"), 3)       # no joint for the end site
        self.assertIn('createNode animCurveTL -n "Hips_ty";\n\tsetAttr -s 3 ".ktv[0:2]" 1000 100 1001 95 1002 94;', ma)
        self.assertIn('createNode animCurveTA -n "Left_Up_Leg_rz";\n\tsetAttr -s 3 ".ktv[0:2]" 1000 0 1001 7 1002 7;', ma)
        self.assertIn('".ktv[0:2]" 1000 0 1001 5 1002 0;', ma)    # -0.0000001 is written 0
        self.assertIn('connectAttr "Left_Up_Leg_ry.o" "Left_Up_Leg.ry";', ma)
        self.assertEqual(len(re.findall(r"^connectAttr", ma, re.M)), 15)
        self.assertIn("playbackOptions -min 1001 -max 1002 -ast 1001 -aet 1002", ma)   # the rest pose before it
        self.assertIn('".ktv[0:2]" 1000 0 1001 1 1002 1.5;', ma)     # Hips' tx at rest: its OFFSET's x, 0

    def test_a_broken_bvh_is_said(self):
        with self.assertRaisesRegex(self.m.BvhError, "says 2 frames"):
            self.m.read(BVH.rsplit("\n", 2)[0] + "\n")
        with self.assertRaisesRegex(self.m.BvhError, "isn't a BVH"):
            self.m.read("not a bvh")

    def test_names_maya_can_take_and_unique(self):
        taken = set()
        self.assertEqual([self.m.maya_name(n, taken) for n in ("Hips", "Hips", "1st joint", "")],
                         ["Hips", "Hips2", "_1st_joint", "joint"])


def _matrix(order: str, angles) -> list:
    """The rotation of Euler angles applied as a BVH's channels say (first channel outermost), as nested lists."""
    import math as m

    def axis(a, d):
        c, s = m.cos(m.radians(d)), m.sin(m.radians(d))
        return {"X": [[1, 0, 0], [0, c, -s], [0, s, c]], "Y": [[c, 0, s], [0, 1, 0], [-s, 0, c]],
                "Z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[a]

    def mul(p, q):
        return [[sum(p[i][k] * q[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    r = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    for a, d in zip(order, angles):
        r = mul(r, axis(a, d))
    return r


class Smoothness(unittest.TestCase):
    """Peter's first takes (12-18): bones came and went in Maya. Kimodo's slerp made NaN of every joint that didn't
    move (the hands' all 240 frames), and the BVH's Euler angles flipped between frames (decision 0357)."""

    @classmethod
    def setUpClass(cls):
        cls.kr = load("run")
        cls.m = load("maya_scene")

    def test_the_resample_plan(self):
        self.assertEqual(self.kr.resample_plan(300, 30.0, 30.0), ("step", 1))
        self.assertEqual(self.kr.resample_plan(300, 30.0, 15.0), ("step", 2))
        how, plan = self.kr.resample_plan(300, 30.0, 24.0)
        self.assertEqual((how, len(plan), plan[0], plan[-1][:2]), ("blend", 240, (0, 1, 0.0), (299, 299)))

    def test_a_joint_that_doesnt_move_stays_a_number(self):
        np = __import__("numpy")
        still = np.tile(np.array([0.7071068, 0.0, 0.7071068, 0.0], dtype=np.float32), (300, 2, 1))
        root = np.zeros((300, 3), dtype=np.float32)
        quats, root24 = self.kr.resample(still, root, 30.0, 24.0)
        self.assertEqual(quats.shape, (240, 2, 4))
        self.assertTrue(np.isfinite(quats).all())
        self.assertTrue(np.allclose(quats, still[0], atol=1e-6))

    def test_slerp_halfway(self):
        np = __import__("numpy")
        a = np.array([[1.0, 0.0, 0.0, 0.0]])
        b = np.array([[0.0, 0.0, 0.0, 1.0]])            # 180 degrees about z
        q = self.kr.slerp(a, b, np.array([[0.5]]))
        self.assertTrue(np.allclose(q, [[0.7071068, 0.0, 0.0, 0.7071068]], atol=1e-6))

    def test_nan_is_found(self):
        np = __import__("numpy")
        self.assertEqual(self.kr.unfinished({"a": np.zeros(3), "b": np.array([0.0, np.nan]), "fps": 24.0}), ["b"])

    def test_the_euler_filter_keeps_each_rotation_and_takes_the_flips_out(self):
        rows = [(170.0, 10.0, 20.0), (-175.0, 12.0, 25.0), (5.0, 170.0, -155.0), (178.0, 5.0, 30.0)]
        out = self.m.euler_filter(rows)
        for before, after in zip(rows, out):
            for r1, r2 in zip(_matrix("ZYX", before), _matrix("ZYX", after)):
                for v1, v2 in zip(r1, r2):
                    self.assertAlmostEqual(v1, v2, places=9)
        steps = [max(abs(p - q) for p, q in zip(a, b)) for a, b in zip(out, out[1:])]
        self.assertLess(max(steps), 30.0, out)

    def test_a_bvh_with_nan_is_refused(self):
        head, motion = BVH.split("Frame Time: 0.0416667")
        bad = head + "Frame Time: 0.0416667\n" + " ".join(["nan"] + motion.split()[1:]) + "\n"
        with self.assertRaisesRegex(self.m.BvhError, "NaN"):
            self.m.read(bad)


if __name__ == "__main__":
    unittest.main()
