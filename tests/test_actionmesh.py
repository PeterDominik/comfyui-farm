"""ActionMesh V2 (workflows/actionmesh_v2, decision 0360): the definition, its environment, what its process does
around the model, and a job of it through the farm.

ActionMesh itself needs a GPU, torch and 18 GB of weights, so nothing here runs it: a stand-in moves the mesh along a
known path, and the tests check the subject is cut out as ActionMesh wants it and the mesh comes back as it was given.
What ActionMesh makes of a plate is the pilot's to show.

    python -m unittest tests.test_actionmesh -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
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
FOLDER = REPO / "workflows" / "actionmesh_v2"
NUMPY = importlib.util.find_spec("numpy") is not None
PIL = importlib.util.find_spec("PIL") is not None
SKIMAGE = importlib.util.find_spec("skimage") is not None
LICENCE = "fair-noncommercial-research-license"

# In place of the definition's run.py: the same process, with a model that moves the mesh 10 cm along X a frame, or
# makes a triangle when it is given none.
STAND_IN = '''
import importlib.util, os, sys
import numpy as np
spec = importlib.util.spec_from_file_location("real", os.path.join(os.path.dirname(os.path.abspath(__file__)), "real.py"))
real = importlib.util.module_from_spec(spec)
spec.loader.exec_module(real)

def animate(model, frames, points, triangles):
    assert all(f.mode == "RGBA" and f.width == f.height for f in frames)
    if points is None:
        points, triangles = np.eye(3), np.array([[0, 1, 2]])
    return np.stack([points + [0.1 * i, 0, 0] for i in range(len(frames))]), triangles, 0

run = real.run
real.run = lambda job: run(job, model_loader=lambda *a: None, model_animate=animate)
sys.exit(real.main())
'''


def load_run():
    spec = importlib.util.spec_from_file_location("actionmesh_run", FOLDER / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_weights(folder: Path) -> None:
    """The weights folder as the README says to fill it, with nothing in the files."""
    run = load_run()
    for name, files in (("ActionMeshV2", run.ACTIONMESH_FILES), ("dinov2-large", run.DINO_FILES),
                        ("TripoSG", run.VAE_FILES + run.MAKE_FILES)):
        for f in files:
            (folder / name / f).parent.mkdir(parents=True, exist_ok=True)
            (folder / name / f).write_bytes(b"x")


def write_shot(folder: Path, count: int, first: int = 1001) -> None:
    """A plate of `count` frames and its matte: a square subject 20 pixels wide that moves 2 pixels a frame."""
    import numpy as np
    from PIL import Image
    for i in range(count):
        plate, matte = np.full((54, 96, 3), 90, np.uint8), np.zeros((54, 96), np.uint8)
        plate[10:30, 5 + 2 * i:25 + 2 * i] = (200, 40, 40)
        matte[10:30, 5 + 2 * i:25 + 2 * i] = 255
        Image.fromarray(plate).save(folder / f"plate.{first + i}.png")
        Image.fromarray(matte).save(folder / f"matte.{first + i}.png")


class TheDefinition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = ProcessDefinition(FOLDER)

    def test_it_loads_and_says_what_it_reads_and_writes(self):
        wf = self.wf
        self.assertEqual((wf.wiring_problems, wf.problems), ([], []))
        self.assertEqual((wf.runner_type, wf.task, wf.provider), ("process", "motion", "python-local"))
        self.assertEqual(wf.environments, ["actionmesh", "geo"])
        self.assertEqual({k: (f.takes, bool(f.adapt)) for k, f in wf.files.items()}, {"mesh": ("geometry", True)})
        self.assertEqual(wf.requires["tags"], ["linux"])
        head = yaml.safe_load((FOLDER / "process.yaml").read_text(encoding="utf-8"))
        self.assertEqual(head["writes"]["geometry"], {"anim": {"role": "cache", "ext": "usd",
                                                               "adapt": {"from": "arrays"}}})
        self.assertEqual(head["params"]["matte"]["match"], "input")

    def test_its_licence_keeps_it_on_rnd(self):
        """Meta's licence is for non-commercial research, its results included: production refuses it, rnd runs it."""
        self.assertEqual({m["file"]: m["licence"] for m in self.wf.models},
                         {"model.safetensors": LICENCE, "diffusion_pytorch_model.safetensors": "mit",
                          "dinov2-large/model.safetensors": "apache-2.0"})
        rules = PO.parse((REPO / "policy.example.yaml").read_text(encoding="utf-8"),
                         known=set(DefinitionRegistry(REPO / "workflows").workflows))

        def refused(show):
            return next((r.name for r in rules.licences if r.matches(show) and r.offending(self.wf.models)), None)
        self.assertEqual(refused("raa"), "production-cleared-licences")
        self.assertIsNone(refused("rnd"))

    def test_the_process_and_the_environment_name_one_commit(self):
        spec = ES.load("actionmesh")
        self.assertEqual((spec.platforms, spec.locked, spec.stale), (["linux"], True, None))
        project = tomllib.loads((spec.folder / "pyproject.toml").read_text(encoding="utf-8"))
        rev = project["tool"]["uv"]["sources"]["actionmeshv2"]["rev"]
        self.assertIn(f'COMMIT = "{rev}"', (FOLDER / "run.py").read_text(encoding="utf-8"))
        lock = tomllib.loads((spec.folder / "uv.lock").read_text(encoding="utf-8"))
        locked = {p["name"]: p for p in lock["package"]}
        self.assertTrue(locked["actionmeshv2"]["source"]["git"].endswith("#" + rev))
        self.assertEqual(locked["torch"]["version"], "2.14.1")
        self.assertTrue(any(d["name"].startswith("nvidia-cudnn-cu") for d in locked["torch"]["dependencies"]))
        self.assertFalse({"diso", "gsplat"} & set(locked))      # both compile against a CUDA toolkit


@unittest.skipUnless(NUMPY and PIL, "needs numpy and Pillow")
class TheProcess(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.np, self.am = np, load_run()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        write_shot(self.tmp, 16)
        write_weights(self.tmp / "w")
        self.numbers = list(range(1001, 1017))
        # A square and, apart from it, a point no face uses.
        self.points = np.array([[0, 0, 0], [5, 5, 5], [1, 0, 0], [1, 1, 0], [0, 1, 0]], np.float64)
        self.mesh = {"points": self.points, "faces": np.array([[0, 2, 3, 4]]),
                     "triangles": np.array([[0, 2, 3], [0, 3, 4]]), "prims": np.array(["/a"]),
                     "prim_points": np.array([5])}

    def files(self, name):
        return [str(self.tmp / f"{name}.{n}.png") for n in self.numbers]

    def job(self, mesh=True, matte=True, **params):
        d = {"params": params, "input": {"files": self.files("plate"), "numbers": self.numbers},
             "inputs": {"matte": {"files": self.files("matte"), "numbers": self.numbers}} if matte else {},
             "weights": {self.am.MOTION: str(self.tmp / "w/ActionMeshV2/motion_diffusion_model/model.safetensors"),
                         self.am.TRIPOSG: str(self.tmp / "w/TripoSG/vae/diffusion_pytorch_model.safetensors")},
             "writes": {"geometry": {"outputs": {"anim": {"path": str(self.tmp / "anim.npz")}}},
                        "file": {"dir": str(self.tmp), "prefix": "report"}},
             **{k: str(self.tmp / k) for k in ("events", "result", "cancel")}}
        if mesh:
            self.np.savez(self.tmp / "mesh.npz", **self.mesh)
            d["files"] = {"mesh": {"arrays": str(self.tmp / "mesh.npz")}}
        (self.tmp / "job.json").write_text(json.dumps(d), encoding="utf-8")
        return self.am.Job(str(self.tmp / "job.json"))

    def go(self, job, animate=None, still=0):
        def moves(model, frames, points, triangles):
            self.frames, self.given = frames, points
            if points is None:
                points, triangles = self.np.eye(3), self.np.array([[0, 1, 2]])
            return self.np.stack([points + [i, 0, 0] for i in range(len(frames))]), triangles, still
        self.am.run(job, model_loader=lambda *a: None, model_animate=animate or moves)
        with self.np.load(self.tmp / "anim.npz") as z:
            return {k: z[k] for k in z.files}

    def refused(self, job, text, animate=None):
        with self.assertRaises(self.am.Stop) as e:
            self.go(job, animate)
        self.assertIn(text, str(e.exception))
        self.assertFalse((self.tmp / "anim.npz").exists())

    def test_a_given_mesh_comes_back_with_its_own_points_faces_and_prims(self):
        job = self.job(fps=25)
        out = self.go(job)
        self.assertEqual(len(self.given), 4)                            # the loose point isn't ActionMesh's to move
        self.assertEqual(out["points"].shape, (16, 5, 3))
        self.np.testing.assert_allclose(out["points"][0], self.points)
        self.np.testing.assert_allclose(out["points"][15][[0, 2, 3, 4]], self.points[[0, 2, 3, 4]] + [15, 0, 0])
        self.np.testing.assert_allclose(out["points"][15][1], self.points[1])
        self.assertEqual((out["faces"].tolist(), out["prims"].tolist(), float(out["fps"])), ([[0, 2, 3, 4]], ["/a"], 25))
        self.assertEqual(out["frames"].tolist(), self.numbers)
        self.assertEqual(job.warnings, ["1 point of the mesh no face uses stayed where they were."])
        report = json.loads((self.tmp / "report.json").read_text())
        self.assertEqual((report["mesh"], report["frames"], report["points"]), ("given", [1001, 1016], 4))

    def test_without_a_mesh_the_made_one_comes_back(self):
        out = self.go(self.job(mesh=False))
        self.assertIsNone(self.given)
        self.assertEqual((out["points"].shape, out["faces"].tolist()), ((16, 3, 3), [[0, 1, 2]]))
        self.assertNotIn("prims", out)

    def test_the_subject_is_cut_out_in_one_square_for_the_shot(self):
        self.go(self.job())
        # It goes from x 5 to 55 over the shot and is 20 high: 50 across, with a tenth of that around it.
        self.assertEqual({f.size for f in self.frames}, {(60, 60)})
        for i, frame in enumerate(self.frames):
            alpha = self.np.asarray(frame)[..., 3]
            self.assertEqual(self.am.box_of(alpha), (5 + 2 * i, 20, 25 + 2 * i, 40))
            self.assertEqual(self.np.asarray(frame)[30, 15 + 2 * i].tolist(), [200, 40, 40, 255])

    def test_a_large_subject_is_made_smaller(self):
        with mock.patch.object(self.am, "LARGEST", 30):
            self.go(self.job())
        self.assertEqual({f.size for f in self.frames}, {(30, 30)})

    def test_mattes_of_every_kind_read_as_one_channel(self):
        from PIL import Image
        np = self.np
        white = np.zeros((4, 4), np.uint8)
        white[1:3, 1:3] = 255
        rgb = np.dstack([white] * 3)
        for image in (Image.fromarray(white), Image.fromarray(rgb), Image.fromarray(white.astype(np.uint16) * 257),
                      Image.fromarray(np.dstack([rgb, np.full((4, 4), 255, np.uint8)])),        # opaque: its white
                      Image.fromarray(np.dstack([np.full_like(rgb, 90), white]))):              # a cut-out: its alpha
            with self.subTest(image.mode):
                np.testing.assert_array_equal(self.am.mask_in(image), white)

    def test_an_input_with_its_own_alpha_needs_no_matte(self):
        from PIL import Image
        for plate, matte in zip(self.files("plate"), self.files("matte")):
            with Image.open(plate) as p, Image.open(matte) as m:
                cut = p.convert("RGBA")
                cut.putalpha(m)
            cut.save(plate)
        self.go(self.job(matte=False))
        self.assertEqual(self.am.box_of(self.np.asarray(self.frames[0])[..., 3]), (5, 20, 25, 40))

    def test_what_it_cant_use_is_said_before_the_model_loads(self):
        from PIL import Image
        self.refused(self.job(matte=False), "Give a Matte")
        Image.new("L", (96, 54)).save(self.files("matte")[4])
        self.refused(self.job(), "The matte is empty at frame 1005")
        Image.new("L", (54, 54), 255).save(self.files("matte")[4])
        self.refused(self.job(), "isn't the same shape")
        self.numbers = self.numbers[:15]
        self.refused(self.job(), "The input is 15 frames: ActionMesh needs at least 16.")

    def test_a_cloud_and_a_mesh_too_heavy_for_a_cache_are_refused(self):
        self.mesh.pop("triangles")
        self.refused(self.job(), "The mesh is a point cloud")
        with self.assertRaisesRegex(self.am.Stop, "600 frames of a mesh of 2000000 points are 13.4 GB, more than the 8"):
            self.am.check_size(2_000_000, 600)

    def test_missing_weights_are_named(self):
        """Every file the run loads: a missing one would be looked for on Hugging Face."""
        os.remove(self.tmp / "w/dinov2-large/model.safetensors")
        self.refused(self.job(), "dinov2-large has no model.safetensors")
        write_weights(self.tmp / "w")
        os.remove(self.tmp / "w/TripoSG/model_index.json")
        self.go(self.job())                                             # not needed when the mesh is given
        os.remove(self.tmp / "anim.npz")
        self.refused(self.job(mesh=False), "TripoSG has no model_index.json")

    def test_what_goes_wrong_in_the_model_is_said(self):
        def oom(*_a):
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        self.refused(self.job(), "Turn on Low GPU memory", oom)

        def nan(model, frames, points, triangles):
            moved = self.np.repeat(points[None], len(frames), axis=0)
            moved[3] = self.np.nan
            return moved, triangles, 0
        self.refused(self.job(), "fell apart at frame 1004", nan)
        job = self.job()
        self.go(job, still=2)
        self.assertIn("2 of the mesh's 4 points are in loose pieces", job.warnings[-1])

    def test_a_cancel_writes_nothing(self):
        self.job()
        (self.tmp / "cancel").write_text("")
        with mock.patch.dict(os.environ, {"COMFYFARM_JOB": str(self.tmp / "job.json")}):
            self.assertEqual(self.am.main(), 0)
        self.assertFalse((self.tmp / "anim.npz").exists())

    @unittest.skipUnless(SKIMAGE, "needs scikit-image")
    def test_a_surface_is_closed_and_wound_as_disos(self):
        """What stands in for diso: a ball whose volume is known only near its surface, as TripoSG leaves it."""
        np = self.np
        grid = np.mgrid[0:41, 0:41, 0:41].astype(np.float32)
        sdf = np.sqrt(((grid - 20.3) ** 2).sum(0)) - 11.2
        points, triangles = self.am.marching_cubes(np.where(np.abs(sdf) < 2.5, sdf, np.nan))
        a, b, c = (points[triangles[:, ::-1][:, k]] for k in range(3))          # turned over, as TripoSG does
        self.assertAlmostEqual(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6), 5884.9, delta=60)
        edges = np.sort(triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        self.assertEqual(set(np.unique(edges, axis=0, return_counts=True)[1]), {2})     # no hole


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
@unittest.skipUnless(LIBRARIES and PIL, NEEDS)
class ThroughTheFarm(WithGeo):
    """A job of actionmesh_v2 as the repo has it, the model aside."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        make(cls.envs, "actionmesh", deps=("numpy==2.5.3",), check=["python", "-c", "import numpy"])
        with mock.patch.dict(os.environ, {"FAKE_BUILDER_LOG": ""}):
            EB.lock(ES.load("actionmesh"), UV, cls.builds)
            EB.install(ES.load("actionmesh"), cls.builds, UV, log=lambda _m: None)
        real = EB.current_python
        patch = mock.patch.object(EB, "current_python", lambda root, name: (
            Path(sys.executable) if name == "actionmesh" and real(root, name) else real(root, name)))
        patch.start()
        cls.addClassCleanup(patch.stop)

    def definitions(self):
        folder = self.workflows / "actionmesh_v2"
        shutil.copytree(FOLDER, folder)
        (folder / "run.py").rename(folder / "real.py")
        (folder / "run.py").write_text(STAND_IN, encoding="utf-8")
        head = yaml.safe_load((folder / "process.yaml").read_text(encoding="utf-8"))
        head.pop("requires")                    # the tests' machine is whatever runs them
        (folder / "process.yaml").write_text(yaml.safe_dump(head, sort_keys=False), encoding="utf-8")
        shot = Path(self.root, "shows/rnd/.published/abc/abc_0010/geo")
        shot.mkdir(parents=True)
        write_shot(shot, 18)
        write_weights(Path(self.root, "bank/weights/actionmesh"))
        self.at = "/rdo/shows/rnd/.published/abc/abc_0010/geo"

    def setUp(self):
        super().setUp()
        self.farm.cfg.share.dir = str(Path(self.root, "bank"))
        self.farm.cfg.geometry.scene_unit = 0.1

    def test_a_usd_mesh_comes_back_animated_at_its_own_path(self):
        from pxr import Gf, Usd, UsdGeom
        stage = Usd.Stage.CreateNew(str(Path(self.root, "shows/rnd/.published/abc/abc_0010/geo/dog.usda")))
        UsdGeom.SetStageMetersPerUnit(stage, 0.1)
        UsdGeom.SetStageUpAxis(stage, "Y")
        UsdGeom.Xform.Define(stage, "/dog").AddTranslateOp().Set(Gf.Vec3d(0, 5, 0))
        mesh = UsdGeom.Mesh.Define(stage, "/dog/body")
        mesh.CreatePointsAttr([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)])
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
        stage.GetRootLayer().Save()
        job = self.farm.submit("actionmesh_v2", {"input": f"{self.at}/plate.%04d.png 1002-1018",
                                                 "matte": f"{self.at}/matte.%04d.png", "mesh": f"{self.at}/dog.usda"},
                               "ann")
        row = self.done(job)
        self.assertEqual(row["warnings"], [])
        self.assertEqual(sorted(os.listdir(row["output_dir"])),
                         ["plate.actionmesh_v001.anim.usd", "plate.actionmesh_v001.json"])
        [anim] = next(a for a in row["outputs"]["artifacts"] if a.get("outputs"))["outputs"]
        self.assertEqual((anim["role"], anim["points"], anim["faces"], anim["first"], anim["last"]),
                         ("cache", 4, 1, 1002, 1018))
        self.assertEqual(anim["note"], "ActionMesh V2: the mesh it was given, over frames 1002-1018")
        out = Usd.Stage.Open(anim["file"])
        body = UsdGeom.Mesh(out.GetPrimAtPath("/dog/body"))
        for n, frame in enumerate((1002, 1003, 1018)):          # 10 cm a frame: 1 decimetre, in the mesh's own space
            first = body.GetPointsAttr().Get(Usd.TimeCode(frame))[0]
            self.assertEqual([round(x, 4) for x in first], [float(frame - 1002), 0.0, 0.0])

    def test_a_job_without_a_mesh(self):
        job = self.farm.submit("actionmesh_v2", {"input": f"{self.at}/plate.%04d.png 1001-1016",
                                                 "matte": f"{self.at}/matte.%04d.png"}, "ann")
        row = self.done(job)
        [anim] = next(a for a in row["outputs"]["artifacts"] if a.get("outputs"))["outputs"]
        self.assertEqual((anim["points"], anim["first"], anim["last"], anim["note"]),
                         (3, 1001, 1016, "ActionMesh V2: a mesh made from the first frame, over frames 1001-1016"))


if __name__ == "__main__":
    unittest.main()
