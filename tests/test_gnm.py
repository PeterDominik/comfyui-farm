"""Google's GNM v4 (workflows/gnm_shape) and GNM Head Prediction (workflows/gnm_head_fit), decision NNNN: the
definitions, their environment, what their processes do around the models, and a job of each through the farm.

GNM itself needs its environment, a GPU for its fitter and 3.6 GB of weights, so nothing here runs it: stand-ins give
a head of a few points, and the tests check the frames are read as GNM wants them and what it answers comes back in
the farm's axes, with what is wrong said for the artist. What GNM makes of a plate is the pilot's to show.

    python -m unittest tests.test_gnm -v
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_envs import UV, make  # noqa: E402
from test_geometry_adapters import LIBRARIES, NEEDS, WithGeo  # noqa: E402
from test_process_runner import Agent  # noqa: E402

from comfyfarm.definitions import DefinitionRegistry  # noqa: E402
from comfyfarm.envs import build as EB  # noqa: E402
from comfyfarm.envs import spec as ES  # noqa: E402
from comfyfarm.manager import policy as PO  # noqa: E402
from comfyfarm.runners.process import ProcessDefinition  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FIT, SHAPE = REPO / "workflows" / "gnm_head_fit", REPO / "workflows" / "gnm_shape"
NUMPY = importlib.util.find_spec("numpy") is not None
PIL = importlib.util.find_spec("PIL") is not None
SCIPY = importlib.util.find_spec("scipy") is not None
CV2 = importlib.util.find_spec("cv2") is not None
HEAD_FILE = "gnm-v4/v4_0/gnm_head.npz"

# In place of the definitions' run.py: the same process, with a square for a head, 1 m from the camera, that goes 1 cm
# to the right a frame; its lines aren't drawn, which needs OpenCV.
STAND_IN_FIT = '''
import importlib.util, os, sys
import numpy as np
from types import SimpleNamespace
here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("real", os.path.join(here, "real.py"))
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)
SQUARE = np.array([[-.1, -.1, 0], [-.1, .1, 0], [.1, .1, 0], [.1, -.1, 0]], np.float32)

def load(job, folders):
    return {"head": SimpleNamespace(quads=np.array([[0, 1, 2, 3]]), num_vertices=4, joint_names=("neck", "head"),
                                    quad_uvs_udim=np.array([[[0, 0], [1, 0], [1, 1], [0, 1]]], np.float32),
                                    quad_indices_for_group=lambda name: [0])}

def fit(job, models, frames, focal_px, steps, times):
    n = len(frames)
    points = np.stack([SQUARE + [0.01 * i, 0.2, 1] for i in range(n)]).astype(np.float32)
    zeros = np.zeros((n, 2, 3))
    return {"points": points, "rest": SQUARE, "focal_px": focal_px or 100.0, "found": np.ones(n, bool),
            "confidence": np.ones(n), "error_px": np.full(n, 0.5), "identity": np.zeros(3),
            "expression": np.zeros((n, 5)), "rotations": zeros, "translation": zeros[:, 0],
            "blendshapes": np.full((n, 2), 0.25), "blendshape_names": ["jaw_open", "lip_pucker"]}

real.draw = lambda frame, *a: frame
run = real.run
real.run = lambda job: run(job, loader=load, fitter=fit)
sys.exit(real.main())
'''
STAND_IN_SHAPE = '''
import importlib.util, os, sys
import numpy as np
from types import SimpleNamespace
here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("real", os.path.join(here, "real.py"))
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)

class Body:
    identity_dim, expression_dim = 4, 2
    identity_names = ["skel_left_hand_thumb_1", "body_000", "teeth_000", "hand_000"]
    skeletal_pca_mapping = np.eye(1)
    quads = np.array([[0, 1, 2, 3]])
    quad_uvs_udim = np.array([[[0, 0], [1, 0], [1, 1], [0, 1]]], np.float32)
    def __call__(self, identity, expression):
        return np.array([[0, 0, 0], [.1, 0, 0], [.1, .1, 0], [0, .1, 0]]) + [0, 1, 0]

run = real.run
real.run = lambda job: run(job, loader=lambda path: (Body(), None))
sys.exit(real.main())
'''


def load_run(folder: Path):
    spec = importlib.util.spec_from_file_location(folder.name + "_run", folder / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_weights(folder: Path) -> None:
    """The weights folder as the README says to fill it, with nothing in the files."""
    run = load_run(FIT)
    for f in (HEAD_FILE, HEAD_FILE.replace("head", "body"),
              *(f"{d}/{f}" for d in (run.GMR, *run.GLR.values(), run.MAPPER) for f in run.MODEL_FILES)):
        (folder / f).parent.mkdir(parents=True, exist_ok=True)
        (folder / f).write_bytes(b"x")


def policy_refuses(wf, show: str) -> str | None:
    rules = PO.parse((REPO / "policy.example.yaml").read_text(encoding="utf-8"),
                     known=set(DefinitionRegistry(REPO / "workflows").workflows))
    return next((r.name for r in rules.licences if r.matches(show) and r.offending(wf.models)), None)


class TheDefinitions(unittest.TestCase):
    def test_the_fit_loads_and_says_what_it_reads_and_writes(self):
        wf = ProcessDefinition(FIT)
        self.assertEqual((wf.wiring_problems, wf.problems), ([], []))
        self.assertEqual((wf.runner_type, wf.task, wf.provider), ("process", "motion", "python-local"))
        self.assertEqual((wf.environments, wf.requires["tags"]), (["gnm", "geo"], ["linux"]))
        head = yaml.safe_load((FIT / "process.yaml").read_text(encoding="utf-8"))
        self.assertEqual({k: g["role"] for k, g in head["writes"]["geometry"].items()},
                         {"head": "cache", "neutral": "mesh", "camera": "camera"})
        self.assertEqual(head["params"]["matte"]["match"], "input")

    def test_the_shape_loads_and_needs_only_a_folder(self):
        wf = ProcessDefinition(SHAPE)
        self.assertEqual((wf.wiring_problems, wf.problems), ([], []))
        self.assertEqual((wf.task, wf.environments), ("geometry", ["gnm", "geo"]))
        self.assertEqual([k for k, p in wf.params.items() if p.required], ["output_path"])      # it says the show

    def test_production_may_run_both(self):
        """Google's code and weights are Apache-2.0, learned from people who consented."""
        for folder in (FIT, SHAPE):
            wf = ProcessDefinition(folder)
            self.assertEqual({m["licence"] for m in wf.models}, {"apache-2.0"})
            self.assertIsNone(policy_refuses(wf, "raa"))

    def test_the_fits_weights_are_where_its_process_looks(self):
        run, wf = load_run(FIT), ProcessDefinition(FIT)
        self.assertEqual([m["at"] for m in wf.models if m.get("at")],
                         [f"gnm/{HEAD_FILE}", f"gnm/{run.GMR}/model.tflite"])
        self.assertEqual({m["file"] for m in wf.models if not m.get("at")},
                         {f"{d.rsplit('/', 1)[1]}/model.tflite" for d in (*run.GLR.values(), run.MAPPER)})

    def test_the_processes_and_the_environment_name_one_commit(self):
        spec = ES.load("gnm")
        self.assertEqual((spec.platforms, spec.locked, spec.stale), (["linux"], True, None))
        project = tomllib.loads((spec.folder / "pyproject.toml").read_text(encoding="utf-8"))
        rev = project["tool"]["uv"]["sources"]["google-gnm"]["rev"]
        self.assertEqual({load_run(f).COMMIT for f in (FIT, SHAPE)} if NUMPY else {rev}, {rev})
        lock = tomllib.loads((spec.folder / "uv.lock").read_text(encoding="utf-8"))
        locked = {p["name"]: p for p in lock["package"]}
        self.assertTrue(locked["google-gnm"]["source"]["git"].endswith("#" + rev))
        self.assertIn("jax-cuda13-plugin", locked)                  # the GPU's half of JAX
        self.assertFalse({"tensorflow", "opencv-python"} & set(locked))     # stood in for, and headless instead


@unittest.skipUnless(NUMPY and PIL, "needs numpy and Pillow")
class TheFit(unittest.TestCase):
    """gnm_head_fit's process, GNM aside: a square head 1 m away, in a picture's axes (y down, z away)."""

    def setUp(self):
        import numpy as np
        self.np, self.fit = np, load_run(FIT)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write_weights(self.tmp / "w")
        self.found = [True] * 4
        self.mattes = []
        self.square = np.array([[-.1, -.1, 0], [-.1, .1, 0], [.1, .1, 0], [.1, -.1, 0]], np.float32)
        if not CV2:
            patch = mock.patch.object(self.fit, "draw", lambda frame, *a: frame)
            patch.start()
            self.addCleanup(patch.stop)

    def job(self, count=4, matte=False, size=(96, 54), **params):
        from PIL import Image
        plates, numbers = [], list(range(1001, 1001 + count))
        self.mattes = []
        for n in numbers:
            plates.append(str(self.tmp / f"plate.{n}.png"))
            Image.new("RGB", size, (200, 40, 40)).save(plates[-1])
            if matte:
                self.mattes.append(str(self.tmp / f"matte.{n}.png"))
                m = Image.new("L", size)
                m.paste(255, (40, 20, 60, 40))
                m.save(self.mattes[-1])
        d = {"params": params, "input": {"files": plates, "numbers": numbers},
             "inputs": {"matte": {"files": self.mattes, "numbers": numbers}} if matte else {},
             "weights": {"gnm_head.npz": str(self.tmp / "w" / HEAD_FILE)},
             "output_dir": str(self.tmp), "frames_prefix": "fit",
             "writes": {"geometry": {"outputs": {n: {"path": str(self.tmp / f"{n}.npz")}
                                                 for n in ("head", "neutral", "camera")}},
                        "file": {"dir": str(self.tmp), "prefix": "report"}},
             **{k: str(self.tmp / k) for k in ("events", "result", "cancel")}}
        (self.tmp / "job.json").write_text(json.dumps(d), encoding="utf-8")
        return self.fit.Job(str(self.tmp / "job.json"))

    def go(self, job, fitter=None, vertices=4):
        np = self.np

        def load(job, folders):
            self.folders = folders
            return {"head": SimpleNamespace(
                quads=np.array([[0, 1, 2, 3]]), num_vertices=vertices, joint_names=("neck", "head"),
                quad_uvs_udim=np.array([[[0, 0], [1, 0], [1, 1], [0, 1]]]), quad_indices_for_group=lambda name: [0])}

        def fit(job, models, frames, focal_px, steps, times):
            self.seen, self.focal, self.steps, n = frames, focal_px, steps, len(frames)
            found = np.array(self.found[:n])
            return {"points": np.stack([self.square + [0.01 * i, 0.2, 1] for i in range(n)]).astype(np.float32),
                    "rest": self.square, "focal_px": focal_px or 100.0, "found": found, "confidence": np.ones(n),
                    "error_px": np.where(found, 0.5, np.nan), "identity": np.zeros(3), "expression": np.zeros((n, 5)),
                    "rotations": np.zeros((n, 2, 3)), "translation": np.zeros((n, 3)),
                    "blendshapes": np.full((n, 2), 0.25), "blendshape_names": ["jaw_open", "lip_pucker"]}
        self.fit.run(job, loader=load, fitter=fitter or fit)
        return {n: dict(np.load(self.tmp / f"{n}.npz")) for n in ("head", "neutral", "camera")}

    def refused(self, job, text, fitter=None, **more):
        with self.assertRaises(self.fit.Stop) as e:
            self.go(job, fitter, **more)
        self.assertIn(text, str(e.exception))
        self.assertFalse((self.tmp / "head.npz").exists())

    def test_the_head_comes_back_in_the_farms_axes_in_front_of_its_camera(self):
        np = self.np
        out = self.go(self.job(fps=25, steps=300))
        # 20 cm below the middle of the picture and 1 m away: down and in front of a camera that looks down -Z.
        np.testing.assert_allclose(out["head"]["points"][0], [[-.1, -.1, -1], [-.1, -.3, -1], [.1, -.3, -1],
                                                              [.1, -.1, -1]], atol=1e-6)
        np.testing.assert_allclose(out["head"]["points"][3][:, 0], self.square[:, 0] + 0.03, atol=1e-6)
        np.testing.assert_allclose(out["neutral"]["points"], self.square)
        for name in ("head", "neutral"):
            self.assertEqual(out[name]["face_uvs"].tolist(), [[0, 0], [1, 0], [1, 1], [0, 1]])
        cam = out["camera"]
        np.testing.assert_allclose(cam["camera_to_world"], np.repeat(np.eye(4)[None], 4, axis=0))
        self.assertEqual((cam["width"], cam["height"], cam["focal_px"], cam["fps"]), (96, 54, 100, 25))
        self.assertEqual((out["head"]["frames"].tolist(), self.steps), ([1001, 1002, 1003, 1004], 300))
        self.assertEqual(sorted(p.name for p in self.tmp.glob("fit_*.png")),
                         [f"fit_{i:05d}.png" for i in (1, 2, 3, 4)])

    def test_the_camera_and_the_head_put_each_point_where_the_plate_has_it(self):
        """What the camera's arrays mean (0269): a point, through it, is on the pixel GNM saw it at."""
        np = self.np
        out = self.go(self.job())
        x, y, z = out["head"]["points"][2].T
        f, w, h = (float(out["camera"][k]) for k in ("focal_px", "width", "height"))
        seen = self.fit.project(self.square + np.float32([0.02, 0.2, 1]), 100.0, 96, 54)
        np.testing.assert_allclose(np.stack([w / 2 + f * x / -z, h / 2 - f * y / -z], 1), seen, atol=1e-3)

    def test_the_lens(self):
        job = self.job(focal_length=50, filmback=25)
        self.go(job)
        self.assertEqual((self.focal, job.warnings), (192.0, []))           # twice the width: 2 x 96 pixels
        os.remove(self.tmp / "head.npz")
        job = self.job()
        self.go(job)
        self.assertIsNone(self.focal)
        self.assertIn("GNM worked the lens out itself", job.warnings[0])
        os.remove(self.tmp / "head.npz")
        self.refused(self.job(focal_length=50), "Give the Filmback width with the Focal length")

    def test_the_numbers_beside_it(self):
        self.found = [True, False, False, True]
        job = self.job()
        self.go(job)
        self.assertIn("No face was found on frames 1002-1003", job.warnings[0])
        with open(self.tmp / "report.blendshapes.csv", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual((rows[0], rows[1], len(rows)), (["frame", "jaw_open", "lip_pucker"],
                                                         ["1001", "0.25000", "0.25000"], 5))
        report = json.loads((self.tmp / "report.json").read_text(encoding="utf-8"))
        self.assertEqual((report["face_found"], report["error_px"]), (self.found, [0.5, None, None, 0.5]))
        self.assertEqual((report["lens"], report["model"]["commit"]), ("worked out", self.fit.COMMIT))

    def test_the_matte_leaves_the_others_out(self):
        self.go(self.job(matte=True))
        frame, grey = self.seen[0], [self.fit.GREY] * 3
        # The person is 20 x 20 from (40, 20): a quarter of that is kept around them, nothing cut to their outline.
        self.assertEqual(frame[30, 50].tolist(), [200, 40, 40])
        self.assertEqual([frame[15, 35].tolist(), frame[44, 64].tolist()], [[200, 40, 40]] * 2)
        self.assertEqual([frame[14, 50].tolist(), frame[30, 34].tolist(), frame[30, 65].tolist()], [grey] * 3)

    def test_mattes_it_cant_use(self):
        from PIL import Image
        job = self.job(matte=True)
        Image.new("L", (96, 54)).save(self.mattes[1])
        self.go(job)                                                        # empty on one frame: said, and carried on
        self.assertIn("The matte is empty on frame 1002", job.warnings[0])
        os.remove(self.tmp / "head.npz")
        for m in self.mattes:
            Image.new("L", (96, 54)).save(m)
        self.refused(job, "The matte is empty on every frame")
        Image.new("L", (54, 54), 255).save(self.mattes[0])
        self.refused(job, "The matte isn't the same shape as the input at frame 1001")

    def test_missing_weights_are_named(self):
        run = self.fit
        self.go(self.job(landmarks="small"))
        self.assertTrue(self.folders["landmarks"].endswith("glr_head_small"))
        os.remove(self.tmp / "head.npz")
        os.remove(self.tmp / "w" / run.GLR["large"] / "metadata.json")
        self.refused(self.job(), "glr_head_large has no metadata.json")
        self.go(self.job(landmarks="small"))                                # which doesn't load the large one

    def test_what_goes_wrong_in_the_fit_is_said(self):
        def oom(*_a):
            raise RuntimeError("RESOURCE_EXHAUSTED: Out of memory while trying to allocate 2.00GiB")
        self.refused(self.job(), "The GPU ran out of memory", oom)
        self.square = self.square * self.np.nan
        self.refused(self.job(), "GNM's fit fell apart")
        self.refused(self.job(), "4 frames of the head are 9.6 GB, more than the 8", vertices=200_000_000)

    def test_a_cancel_writes_nothing(self):
        self.job()
        (self.tmp / "cancel").write_text("")
        with mock.patch.dict(os.environ, {"COMFYFARM_JOB": str(self.tmp / "job.json")}):
            self.assertEqual(self.fit.main(), 0)
        self.assertFalse((self.tmp / "head.npz").exists())

    @unittest.skipUnless(SCIPY, "needs scipy")
    def test_a_frame_with_no_face_starts_between_its_neighbours(self):
        np = self.np
        values = {"expression": np.array([[9.], [0.], [9.], [2.], [9.]]), "translation": np.zeros((5, 3)),
                  "rotations": np.zeros((5, 1, 3))}
        values["rotations"][1], values["rotations"][3] = [[np.pi - 0.1, 0, 0]], [[-np.pi + 0.1, 0, 0]]
        out = self.fit.fill(values, np.array([False, True, False, True, False]))
        self.assertEqual(out["expression"][:, 0].tolist(), [0, 0, 1, 2, 2])
        self.assertAlmostEqual(abs(out["rotations"][2, 0, 0]), np.pi, places=6)     # the short way round, not 0

    @unittest.skipUnless(CV2, "needs OpenCV")
    def test_only_the_faces_turned_to_the_camera_are_drawn(self):
        np = self.np
        frame, points = np.zeros((54, 96, 3), np.uint8), self.square + np.float32([0, 0, 1])
        faces = np.array([[0, 1, 2, 3]])
        self.assertTrue(self.fit.draw(frame, points, faces, 100.0).any())
        self.assertFalse(self.fit.draw(frame, points, faces[:, ::-1], 100.0).any())


@unittest.skipUnless(NUMPY, "needs numpy")
class TheShape(unittest.TestCase):
    """gnm_shape's process, with a model of three points and samplers that say what they were asked."""

    def setUp(self):
        import enum

        import numpy as np
        self.np, self.shape = np, load_run(SHAPE)
        self.asked = asked = []

        class Sampler:
            def sample_identity(self, gender, ethnicity, count, rng):
                asked.append((gender.name, ethnicity.name))
                return rng.standard_normal((count, 3))

            def sample_expression(self, label, count, rng):
                asked.append(label.name)
                return np.ones((count, 2)) + rng.standard_normal((count, 2)) * 0.1
        self.samplers = SimpleNamespace(
            Gender=enum.IntEnum("Gender", ["FEMALE", "MALE"], start=0),
            Ethnicity=enum.IntEnum("Ethnicity", ["WHITE", "BLACK"], start=0),
            Expression=enum.IntEnum("Expression", ["HAPPY", "PUCKER"], start=0),
            IdentitySampler=Sampler, ExpressionSampler=Sampler)
        self.model = SimpleNamespace(identity_dim=3, expression_dim=2)

    def person(self, model=None, **p):
        return self.shape.person(model or self.model, self.samplers, p)

    def test_a_seed_is_a_person(self):
        a, _, picked = self.person(seed=4, gender="female", ethnicity="black")
        b, _, _ = self.person(seed=4, gender="female", ethnicity="black", expression="happy")
        c, _, _ = self.person(seed=5, gender="female", ethnicity="black")
        self.assertEqual(a.tolist(), b.tolist())                            # an expression doesn't change who it is
        self.assertNotEqual(a.tolist(), c.tolist())
        self.assertEqual((self.asked[0], picked), (("FEMALE", "BLACK"), {"gender": "female", "ethnicity": "black"}))
        self.assertEqual(self.person(seed=4, variation=0)[0].tolist(), [0, 0, 0])

    def test_an_expression_and_its_strength(self):
        self.assertEqual(self.person(seed=1)[1].tolist(), [0, 0])
        one = self.person(seed=1, expression="pucker")[1]
        half = self.person(seed=1, expression="pucker", strength=0.5)[1]
        self.np.testing.assert_allclose(half, one / 2, rtol=1e-6)
        self.assertEqual(self.person(seed=1, expression="pucker", strength=0)[1].tolist(), [0, 0])
        self.assertIn(self.person(seed=1, expression="any")[2]["expression"], ("happy", "pucker"))

    def test_every_choice_of_the_form_is_a_label_the_process_can_look_up(self):
        params = yaml.safe_load((SHAPE / "process.yaml").read_text(encoding="utf-8"))["params"]
        for name in ("gender", "ethnicity", "expression"):
            for choice in params[name]["choices"]:
                self.assertRegex(choice, r"^[a-z_]+$")

    def test_a_bodys_bones_vary_together_and_its_teeth_and_eyes_not(self):
        np = self.np
        names = ["skel_left_knee", "skel_left_hand_thumb_1", "body_000", "face_000", "teeth_000", "hand_000",
                 "eyes_000"]
        model = SimpleNamespace(identity_dim=7, expression_dim=2, identity_names=names,
                                skeletal_pca_mapping=np.array([[1.0, 1.0], [0.0, 0.0]]))
        identity, _, picked = self.person(model, part="body", seed=2)
        self.assertEqual((identity[0], identity[4], identity[6], picked), (identity[1], 0, 0, {}))
        self.assertTrue(all(identity[[0, 2, 3, 5]]))
        self.assertEqual(self.asked, [])                                    # GNM's sampler of people is a head's


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES and PIL, NEEDS)
class ThroughTheFarm(WithGeo):
    """A job of each as the repo has them, GNM aside."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make(cls.envs, "gnm", deps=("numpy==2.5.3",), check=["python", "-c", "import numpy"])
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.lock(ES.load("gnm"), UV, cls.builds)
            EB.install(ES.load("gnm"), cls.builds, UV, log=lambda _m: None)
        real = EB.current_python
        patch = mock.patch.object(EB, "current_python", lambda root, name: (
            Path(sys.executable) if name == "gnm" and real(root, name) else real(root, name)))
        patch.start()
        cls.addClassCleanup(patch.stop)

    def definitions(self):
        from PIL import Image
        for source, stand_in in ((FIT, STAND_IN_FIT), (SHAPE, STAND_IN_SHAPE)):
            folder = self.workflows / source.name
            shutil.copytree(source, folder)
            (folder / "run.py").rename(folder / "real.py")
            (folder / "run.py").write_text(stand_in, encoding="utf-8")
            head = yaml.safe_load((folder / "process.yaml").read_text(encoding="utf-8"))
            head.pop("requires")                # the tests' machine is whatever runs them
            (folder / "process.yaml").write_text(yaml.safe_dump(head, sort_keys=False), encoding="utf-8")
        shot = Path(self.root, "shows/xyz/.published/abc/abc_0010/plate")
        shot.mkdir(parents=True)
        for n in range(1001, 1005):
            Image.new("RGB", (96, 54), (200, 40, 40)).save(shot / f"plate.{n}.png")
        write_weights(Path(self.root, "bank/weights/gnm"))
        self.at = "/rdo/shows/xyz/.published/abc/abc_0010/plate"

    def setUp(self):
        super().setUp()
        self.farm.cfg.share.dir = str(Path(self.root, "bank"))
        self.farm.cfg.geometry.scene_unit = 0.1

    def test_a_head_fitted_to_a_plate(self):
        from pxr import Usd, UsdGeom
        row = self.done(self.farm.submit("gnm_head_fit", {"input": f"{self.at}/plate.%04d.png 1002-1004",
                                                          "focal_length": 36, "filmback": 36}, "ann"))
        self.assertEqual(row["warnings"], [])
        names = os.listdir(row["output_dir"])
        for name in ("head.usd", "neutral.usd", "camera.usd", "camera.nk", "json", "blendshapes.csv"):
            self.assertIn(f"plate.gnmfit_v001.{name}", names)
        self.assertEqual(sum(n.endswith(".png") for n in names), 3)
        made = {g["name"]: g for a in row["outputs"]["artifacts"] for g in a.get("outputs") or []}
        self.assertEqual((made["head"]["role"], made["head"]["first"], made["head"]["last"]), ("cache", 1002, 1004))
        self.assertIn("with the lens it was given", made["camera"]["note"])
        stage = Usd.Stage.Open(made["head"]["file"])                        # held: its prims go with it
        first = UsdGeom.Mesh(stage.GetPrimAtPath("/geo/mesh")).GetPointsAttr().Get(Usd.TimeCode(1004))[0]
        self.assertEqual([round(x, 3) for x in first], [-0.8, -1.0, -10.0])         # decimetres, before the camera

    def test_a_body_made_from_nothing(self):
        from pxr import Usd, UsdGeom
        row = self.done(self.farm.submit("gnm_shape", {"part": "body", "seed": 3,
                                                       "output_path": "/rdo/shows/xyz/gnm"}, "ann"))
        [mesh] = [g for a in row["outputs"]["artifacts"] for g in a.get("outputs") or []]
        self.assertEqual((mesh["role"], mesh["points"], mesh["faces"]), ("mesh", 4, 1))
        stage = Usd.Stage.Open(mesh["file"])
        st = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath("/geo/mesh")).GetPrimvar("st")
        self.assertEqual((st.GetInterpolation(), len(st.Get())), ("faceVarying", 4))
        [report] = Path(row["output_dir"]).glob("*.json")
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["model"]["name"], "GNM Body v4")


if __name__ == "__main__":
    unittest.main()
