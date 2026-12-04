"""Rodin Gen-2 from Griptape Cloud, and a file written by an API definition (decision 0221): the model's body,
the largest 3D model taken, what a definition for it is checked against, and both Rodin definitions run end to
end through the manager, the gateway agent and the stand-in (tools/mock_griptape.py). Nothing here ever reaches
Griptape Cloud.

    python -m unittest tests.test_griptape_rodin -v
"""

import os
import unittest
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from comfyfarm.definitions import Definition
    from comfyfarm.runners.api import ApiError, writes_problems
    from comfyfarm.runners.api import griptape as G
    from tests.test_griptape import Agent, GatewayHarness, REPO, definition
    from tests.test_griptape_models import ModelCase
except ImportError:   # pragma: no cover
    Agent = None
    GatewayHarness = ModelCase = unittest.TestCase


@unittest.skipIf(Agent is None, "the gateway needs httpx")
@unittest.skipIf(Image is None, "needs PIL")
class RodinBody(ModelCase):
    def make(self, fixed: dict, files: int = 0, **values):
        api = {"endpoint": "rodin/gen2", "upload": {"image": "image"} if files else {},
               "send": {k: k for k in values}, "fixed": {"geometry_file_format": "glb", **fixed}}
        paths = {"image": [self.picture(f"i{n}.png") for n in range(files)]} if files else {}
        import asyncio
        return asyncio.run(self.run_job(api, values, paths))

    def test_a_prompt_alone(self):
        body, req, st, result, outs, dests = self.make({"material": "Shaded", "quality": "extra-low",
                                                        "mesh_mode": "Raw"}, prompt="a simple chair", seed=42)
        sent = self.sent(req)
        self.assertEqual(body["model"], "rodin-gen2")
        self.assertEqual((sent["tier"], sent["prompt"], sent["seed"], "images" in sent, "condition_mode" in sent),
                         ("Gen-2", "a simple chair", 42, False, False))
        self.assertEqual(result["takes"], "model_3d")
        self.assertEqual(Path(dests[0]).read_bytes()[:4], b"glTF")

    def test_images_and_the_condition_mode_only_with_several(self):
        _, req, *_ = self.make({}, files=1)
        sent = self.sent(req)
        self.assertTrue(sent["images"][0].startswith("data:image/png;base64,"))
        self.assertNotIn("condition_mode", sent)
        _, req, *_ = self.make({}, files=3, condition_mode="fuse")
        self.assertEqual((len(self.sent(req)["images"]), self.sent(req)["condition_mode"]), (3, "fuse"))

    def test_nothing_to_go_on_is_refused_before_anything_is_sent(self):
        with self.assertRaises(ApiError) as e:
            self.make({})
        self.assertIn("a prompt or at least one image", str(e.exception))
        self.assertEqual(self.mock.calls, [])

    def test_of_several_models_the_largest_is_taken(self):
        _, req, st, result, outs, dests = self.make({"material": "All"}, prompt="a chair")
        kinds = [a["kind"] for a in result["artifacts"]]
        self.assertEqual(kinds, ["model_3d", "model_3d", "image"])         # the preview image isn't taken
        self.assertEqual(len(outs), 1)
        self.assertTrue(outs[0].endswith("/artifacts/1"))                  # the second, the bigger, the PBR one
        self.assertGreater(os.path.getsize(dests[0]), 500)


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class RodinDefinitions(GatewayHarness):
    DEFINITIONS = ("rodin_txt_griptape", "rodin_griptape")

    def test_both_are_checked_and_write_a_glb_file(self):
        from comfyfarm import catalog as C
        for name in self.DEFINITIONS:
            with self.subTest(definition=name):
                wf = Definition(REPO / "workflows" / name)
                self.assertEqual((wf.problems, G.check(wf), writes_problems(wf)), ([], [], []))
                self.assertEqual((wf.writes, wf.frames_ext, wf.provider, wf.task),
                                 ({"file": {"ext": "glb"}}, None, "griptape", "utility"))
                self.assertEqual(C.current().problems(wf.task, "griptape", "api", True), [])
                self.assertFalse(wf.cost["provider_price"])

    def test_the_adapter_wants_a_glb_file(self):
        text = (REPO / "workflows" / "rodin_txt_griptape" / "process.yaml").read_text(encoding="utf-8")
        for old, new, why in (("file: {ext: glb}", "file: {ext: obj}", "the 3D model is a GLB"),
                              ("file: {ext: glb}", "frames: {ext: png}", "makes a 3D model")):
            with self.subTest(new=new):
                self.assertIn(why, " ".join(G.check(definition(self.tmp / "d", text.replace(old, new)))))

    @unittest.skipIf(Image is None, "needs PIL")
    def test_a_text_job_writes_one_glb(self):
        g = self.gateway()
        values = {"prompt": "a simple chair", "quality": "extra-low", "material": "Shaded",
                  "output_path": f"{self.root}/shows/out"}
        jid = self.farm.submit("rodin_txt_griptape", values, "ann", show="rnd")["id"]
        self.beat(g)
        j = self.ended(jid)
        files = j["outputs"]["file"]["files"]
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith(".gtrodintxt_v001.glb"), files[0])
        self.assertEqual(Path(files[0]).read_bytes()[:4], b"glTF")
        (gen,) = self.mock.generations.values()
        self.assertEqual((gen["model"], gen["body"]["quality"], gen["body"]["geometry_file_format"]),
                         ("rodin-gen2", "extra-low", "glb"))
        self.assertEqual(self.store.spend_of(jid)["amount"], 1.0)

    @unittest.skipIf(Image is None, "needs PIL")
    def test_an_images_job_sends_them_and_takes_the_biggest_glb(self):
        folder = self.tmp / "shows" / "clip"
        folder.mkdir(exist_ok=True)
        for n in ("a", "b"):
            Image.new("RGB", (64, 36), (90, 40, 90)).save(folder / f"{n}.1001.png")
        g = self.gateway()
        values = {"input": f"{self.root}/shows/clip/a.%04d.png 1001",
                  "reference": f"{self.root}/shows/clip/b.%04d.png 1001", "material": "All",
                  "output_path": f"{self.root}/shows/out"}
        jid = self.farm.submit("rodin_griptape", values, "ann", show="rnd")["id"]
        self.beat(g)
        j = self.ended(jid)
        (path,) = j["outputs"]["file"]["files"]
        self.assertTrue(Path(path).name.endswith(".gtrodin_v001.glb"), path)
        self.assertGreater(os.path.getsize(path), 500)                      # the PBR one: the biggest
        (gen,) = self.mock.generations.values()
        self.assertEqual((len(gen["body"]["images"]), gen["body"]["condition_mode"]), (2, "concat"))


if __name__ == "__main__":
    unittest.main()
