"""DVD depth (workflows/dvd_depth, decision 0337 to be renamed): the definition, its environment and what its
process does around the model.

DVD itself needs a GPU, torch and 4.5 GB of weights, so nothing here runs it: a stand-in model gives each window the
shot's own depth, scaled and shifted by an amount of its own, as a window of DVD's relative depth is, and the tests
check the shot comes back on one scale. What DVD makes of a plate is the pilot's to show.

    python -m unittest tests.test_dvd -v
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

from comfyfarm.definitions import DefinitionRegistry
from comfyfarm.envs import spec as ES
from comfyfarm.manager import policy as PO

REPO = Path(__file__).resolve().parent.parent
DVD = REPO / "workflows" / "dvd_depth"
NUMPY = importlib.util.find_spec("numpy") is not None
PIL = importlib.util.find_spec("PIL") is not None


def load_run():
    spec = importlib.util.spec_from_file_location("dvd_run", DVD / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Definition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = DefinitionRegistry(REPO / "workflows")
        cls.wf = cls.reg.workflows["dvd_depth"]

    def test_a_process_in_its_own_environment_on_linux(self):
        wf = self.wf
        self.assertEqual((wf.runner_type, wf.task, wf.provider), ("process", "utility", "python-local"))
        self.assertEqual(wf.frames_ext, "exr")
        self.assertFalse(wf.makes_preview)                      # float EXRs: no preview movie (as DA3's raw depth)
        raw = __import__("yaml").safe_load((DVD / "process.yaml").read_text(encoding="utf-8"))
        self.assertEqual(raw["runner"]["environment"], "dvd")
        self.assertEqual(raw["requires"], {"tags": ["linux"]})
        self.assertEqual(raw["work_resolution"], 1920)
        self.assertEqual(raw["params"]["input"]["takes"], "images")

    def test_its_weights_are_in_the_farms_weights_folder(self):
        self.assertEqual(self.wf.weights, {
            "dvd_1.1.safetensors": "dvd/1.1/dvd_1.1.safetensors",
            "wan2.1_t2v_1.3b_dit.safetensors": "dvd/wan2.1_t2v_1.3b/wan2.1_t2v_1.3b_dit.safetensors",
            "Wan2.1_VAE.pth": "dvd/wan2.1_t2v_1.3b/Wan2.1_VAE.pth"})
        run = load_run() if NUMPY else None
        if run:
            self.assertEqual({run.DVD_CHECKPOINT, run.WAN_DIT, run.WAN_VAE}, {m["file"] for m in self.wf.models})

    def test_rnd_only_by_the_licence_rules(self):
        """DVD's weights are CC BY-NC 4.0: production shows refuse it, rnd runs it (decisions 0070, 0270)."""
        self.assertEqual({m["file"]: m["licence"] for m in self.wf.models}["dvd_1.1.safetensors"], "cc-by-nc-4.0")
        rules = PO.parse((REPO / "policy.example.yaml").read_text(encoding="utf-8"), known=set(self.reg.workflows))

        def refused(show):
            return next((r.name for r in rules.licences if r.matches(show) and r.offending(self.wf.models)), None)
        self.assertEqual(refused("raa"), "production-cleared-licences")
        self.assertIsNone(refused("rnd"))


class Environment(unittest.TestCase):
    def test_dvd_at_one_commit_and_what_inference_never_imports_left_out(self):
        spec = ES.load("dvd")
        self.assertEqual(spec.platforms, ["linux"])
        project = tomllib.loads((spec.folder / "pyproject.toml").read_text(encoding="utf-8"))
        rev = project["tool"]["uv"]["sources"]["dvd"]["rev"]
        if NUMPY:
            self.assertEqual(load_run().COMMIT, rev)
        lock = tomllib.loads((spec.folder / "uv.lock").read_text(encoding="utf-8"))
        names = {p["name"] for p in lock["package"]}
        [dvd] = [p for p in lock["package"] if p["name"] == "dvd"]
        self.assertTrue(dvd["source"]["git"].endswith("#" + rev), dvd["source"])
        self.assertFalse(names & {"deepspeed", "gradio", "spaces", "cupy-cuda12x", "controlnet-aux"}, names)
        self.assertLessEqual({"torch", "diffusers", "peft", "openexr", "pillow", "modelscope"}, names)
        [torch] = [p for p in lock["package"] if p["name"] == "torch"]
        self.assertEqual(torch["version"], "2.14.1")


@unittest.skipUnless(NUMPY, "needs numpy")
class Windows(unittest.TestCase):
    """The sizes and windows DVD's own script uses, and its stitching."""

    @classmethod
    def setUpClass(cls):
        cls.dvd = load_run()

    def test_the_working_size(self):
        self.assertEqual(self.dvd.work_size(1080, 1920, 480), (480, 864))     # 853.3 wide, up to a multiple of 16
        self.assertEqual(self.dvd.work_size(1080, 1920, 720), (720, 1280))
        self.assertEqual(self.dvd.work_size(1920, 1080, 480), (864, 480))     # portrait
        self.assertEqual(self.dvd.work_size(858, 2048, 480), (480, 1152))      # 2.39:1

    def test_windows_as_dvds_script_makes_them(self):
        r = self.dvd
        self.assertEqual(r.windows(50, 81, 21), [(0, 50)])
        self.assertEqual(r.windows(100, 81, 21), [(0, 81), (19, 100)])
        self.assertEqual(r.windows(200, 81, 21), [(0, 81), (60, 141), (119, 200)])
        self.assertEqual([r.window_length(n) for n in (81, 80, 45, 5, 3)], [81, 77, 45, 5, 5])
        self.assertEqual([r.padded(n) for n in (81, 19, 1, 4, 6)], [81, 21, 1, 5, 9])

    def test_windows_are_stitched_onto_one_scale(self):
        import numpy as np
        r = self.dvd
        truth = np.linspace(0.1, 0.9, 200 * 6 * 8, dtype=np.float32).reshape(200, 6, 8)
        spans = r.windows(200, 81, 21)
        parts = [((truth[a:b] - shift) / scale).astype(np.float32)
                 for (a, b), (scale, shift) in zip(spans, [(1.0, 0.0), (1.2, 0.05), (0.9, -0.02)])]
        out = r.stitch(parts, spans)
        self.assertEqual(out.shape, truth.shape)
        np.testing.assert_allclose(out, truth, atol=1e-4)

    def test_a_scale_past_dvds_limits_is_held_to_them(self):
        import numpy as np
        r = self.dvd
        ref = np.ones((4, 2, 2), np.float32)
        ramp = np.arange(4, dtype=np.float32)[:, None, None] * ref
        # The second window's first two frames (0, 0.1) are the first's last two (2, 3): x10 + 2 would match them.
        out = r.stitch([ramp, ramp * 0.1], [(0, 4), (2, 6)])
        self.assertEqual(tuple(round(x, 4) for x in r.scale_and_shift(ramp[:2] * 0.1, ramp[2:])), (10.0, 2.0))
        np.testing.assert_allclose(out[-1], 0.3 * 1.5 + 2.0, rtol=1e-6)    # held to x1.5, as DVD holds it


@unittest.skipUnless(NUMPY and PIL, "needs numpy and Pillow")
class Run(unittest.TestCase):
    """run.py's run() with a stand-in model: each window comes back as the frames' brightness, scaled and shifted
    by an amount of its own."""

    def setUp(self):
        import numpy as np
        from PIL import Image
        self.np = np
        self.dvd = load_run()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "in").mkdir()
        (self.tmp / "out").mkdir()
        self.files = []
        for i in range(30):
            p = self.tmp / "in" / f"plate.{1001 + i}.png"
            Image.fromarray(np.full((54, 96, 3), 40 + 6 * i, np.uint8)).save(p)
            self.files.append(str(p))
        self.weights = {}
        for name in ("dvd_1.1.safetensors", "wan2.1_t2v_1.3b_dit.safetensors", "Wan2.1_VAE.pth"):
            (self.tmp / name).write_bytes(b"x")
            self.weights[name] = str(self.tmp / name)
        self.written = {}

    def job(self, **params):
        d = {"params": {"working_size": 32, "window": 13, "overlap": 5, **params}, "input": {"files": self.files},
             "output_dir": str(self.tmp / "out"), "frames_prefix": "_comfyfarm_x_frames", "weights": self.weights,
             "events": str(self.tmp / "events.jsonl"), "result": str(self.tmp / "result.json"),
             "cancel": str(self.tmp / "cancel")}
        (self.tmp / "job.json").write_text(json.dumps(d), encoding="utf-8")
        return self.dvd.Job(str(self.tmp / "job.json"))

    def go(self, job, infer=None):
        np = self.np
        calls = []

        def fake_infer(pipe, clip):
            calls.append(clip.shape)
            scale, shift = [(1.0, 0.0), (1.3, 0.1), (0.8, -0.05), (1.1, 0.02)][len(calls) - 1]
            return ((clip.mean(axis=-1).astype(np.float32) / 255.0 - shift) / scale).astype(np.float32)

        def fake_write(path, depth):
            self.written[os.path.basename(path)] = depth
        with mock.patch.object(self.dvd, "write_exr", fake_write):
            self.dvd.run(job, model_loader=lambda *files: ("pipe", files), model_infer=infer or fake_infer)
        return calls

    def test_the_shot_comes_back_on_one_scale_at_the_inputs_size(self):
        np = self.np
        calls = self.go(self.job())
        self.assertEqual(calls, [(13, 32, 64, 3)] * 4)          # 30 frames: 1-13, 9-21, 17-29 and the last 13, 18-30
        self.assertEqual(sorted(self.written), [f"_comfyfarm_x_frames_{i:05d}.exr" for i in range(1, 31)])
        first, last = self.written["_comfyfarm_x_frames_00001.exr"], self.written["_comfyfarm_x_frames_00030.exr"]
        self.assertEqual(first.shape, (54, 96))
        self.assertAlmostEqual(float(first.mean()), 40 / 255, places=3)
        self.assertAlmostEqual(float(last.mean()), (40 + 6 * 29) / 255, places=3)
        events = [json.loads(x) for x in (self.tmp / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1], {"progress": 1.0, "stage": "done"})
        self.assertIn({"progress": 0.05, "stage": "window 1/4: frames 1-13"}, events)

    def test_a_missing_weights_file_is_said(self):
        os.remove(self.weights["dvd_1.1.safetensors"])
        with self.assertRaises(self.dvd.Stop) as e:
            self.go(self.job())
        self.assertIn("can't read DVD's weights file dvd_1.1.safetensors", str(e.exception))
        self.assertIn("weights folder", str(e.exception))

    def test_out_of_memory_says_what_to_lower(self):
        def oom(pipe, clip):
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        with self.assertRaises(self.dvd.Stop) as e:
            self.go(self.job(), infer=oom)
        self.assertIn("ran out of memory on a window of 13 frames at 64 x 32", str(e.exception))
        self.assertIn("Lower the working size or the window", str(e.exception))

    def test_frames_of_another_size_are_refused(self):
        from PIL import Image
        Image.fromarray(self.np.zeros((60, 96, 3), self.np.uint8)).save(self.files[4])
        with self.assertRaises(self.dvd.Stop) as e:
            self.go(self.job())
        self.assertIn("Frame 5 of the input (plate.1005.png) is 96 x 60", str(e.exception))

    def test_an_overlap_as_long_as_the_window_is_refused(self):
        with self.assertRaises(self.dvd.Stop) as e:
            self.go(self.job(window=9, overlap=9))
        self.assertIn("less than the window (9 frames)", str(e.exception))

    def test_a_cancel_stops_before_the_next_window(self):
        def cancel_after_first(pipe, clip, n=[]):
            n.append(1)
            (self.tmp / "cancel").write_text("")
            return self.np.zeros(clip.shape[:3], self.np.float32)
        self.go(self.job(), infer=cancel_after_first)
        self.assertEqual(self.written, {})

    def test_main_writes_the_error_for_the_artist(self):
        os.remove(self.weights["Wan2.1_VAE.pth"])
        self.job()
        with mock.patch.dict(os.environ, {"COMFYFARM_JOB": str(self.tmp / "job.json")}), \
                mock.patch.object(sys, "stderr"):
            self.assertEqual(self.dvd.main(), 1)
        self.assertIn("Wan2.1_VAE.pth", json.loads((self.tmp / "result.json").read_text())["error"])


if __name__ == "__main__":
    unittest.main()
