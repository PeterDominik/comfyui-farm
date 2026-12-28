"""H3 Vanish Anything (workflows/h3_vanish_anything, decision 0362): the author's sampling, with the plate's length
and framing kept around it.

    python -m unittest tests.test_h3_vanish -v
"""

from __future__ import annotations

import math
import unittest
from pathlib import Path

from comfyfarm.definitions import ParamError
from comfyfarm.fileio.inputs import Sequence
from comfyfarm.manager import policy as PO
from comfyfarm.runners.comfyui_workflow import Workflow

REPO = Path(__file__).resolve().parent.parent
MATHS = {"max": max, "round": round, "sqrt": math.sqrt}        # what ComfyUI's Math Expression offers of these


class H3VanishTests(unittest.TestCase):
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "h3_vanish_anything")

    def build(self, frames: int = 40, **values):
        seq = Sequence(raw="x", farm_path="//srv/p/sh.%04d.png", directory="//srv/p/", filename="sh.%04d.png",
                       first=1001, last=1000 + frames, frame_count=frames, skip=0, cap=0, show="rnd", shot=None)
        return self.wf.build(self.wf.validate({"input": "x", "prompt": "Remove the car.", **values}), seq,
                             "//srv/out/sh.h3vanish_v001")

    def of(self, graph: dict, cls: str) -> dict:
        found, = [n["inputs"] for n in graph.values() if n["class_type"] == cls]
        return found

    def test_it_loads_and_its_knobs_reach_the_graph(self):
        self.assertEqual((self.wf.problems, self.wf.static_check()), ([], []))
        g = self.build(prompt="Remove the ropes.", strength=2.0, megapixels=0.26, seed=7, fast=True)
        self.assertEqual([g[str(i)]["inputs"]["value"] for i in range(2, 7)], ["Remove the ropes.", 2.0, 0.26, True, 7])
        self.assertEqual(self.of(g, "LoraLoaderModelOnly")["strength_model"], ["3", 0])
        self.assertEqual(self.of(g, "MiniMaxH3ReferenceToVideo")["prompt"], ["2", 0])
        self.assertEqual(self.of(g, "RandomNoise")["noise_seed"], ["6", 0])

    def test_the_authors_settings_are_the_defaults(self):
        g = self.build()
        self.assertEqual([g[str(i)]["inputs"]["value"] for i in (3, 4, 5)], [1.6, 0.59, False])
        steps = self.of(g, "ComfySwitchNode")
        self.assertEqual((g[steps["on_false"][0]]["inputs"]["value"], g[steps["on_true"][0]]["inputs"]["value"]), (25, 12))
        self.assertEqual((self.of(g, "BasicScheduler")["scheduler"], self.of(g, "KSamplerSelect")["sampler_name"]),
                         ("simple", "euler"))

    def test_the_shot_goes_in_twice(self):
        """To the text encoder, with no VAE as the LoRA was trained, and as a guide on every frame."""
        g = self.build()
        seen, guide = self.of(g, "MiniMaxH3ReferenceToVideo"), self.of(g, "MiniMaxH3AddGuide")
        self.assertEqual(seen["ref_videos.ref_video_0"], ["11", 0])
        self.assertNotIn("vae", seen)
        self.assertEqual((guide["image"], guide["frame_idx"]), (["15", 0], 0))
        self.assertEqual(g["15"]["inputs"]["image"], ["11", 0])

    def test_any_length_is_held_up_to_one_h3_takes_and_cut_back(self):
        g = self.build()
        rule, held = g["10"]["inputs"]["expression"], g["8"]["inputs"]["amount"]
        for frames in range(1, 346):
            n = eval(rule, {"__builtins__": {}}, {**MATHS, "a": frames})      # noqa: S307 - our own expression
            self.assertEqual(n % 17, 5, frames)
            self.assertTrue(frames <= n <= min(345, frames + held), (frames, n))
        self.assertEqual(g["10"]["inputs"]["values.a"], ["1", 2])             # the plate's frame count
        self.assertEqual((g["31"]["inputs"]["image"], g["31"]["inputs"]["length"]), (["30", 0], ["1", 2]))

    def test_nothing_is_cropped_and_it_comes_back_at_the_plates_size(self):
        g = self.build()
        for i in ("15", "32"):
            self.assertEqual((g[i]["class_type"], g[i]["inputs"]["crop"]), ("ImageScale", "disabled"))
        self.assertEqual((g["32"]["inputs"]["width"], g["32"]["inputs"]["height"]), (["12", 0], ["12", 1]))
        self.assertEqual(g["12"]["inputs"]["image"], ["1", 0])
        self.assertEqual(self.of(g, "ComfyFarmSaveImage")["images"], ["32", 0])

        def size(width, height, megapixels):
            names = {**MATHS, "a": width, "b": height, "c": megapixels}
            return tuple(eval(g[i]["inputs"]["expression"], {"__builtins__": {}}, names) for i in ("13", "14"))  # noqa: S307
        self.assertEqual([size(1920, 1080, mp) for mp in (0.26, 0.59, 1.0)], [(672, 384), (1024, 576), (1344, 736)])
        self.assertEqual(size(1920, 804, 0.59), (1184, 512))

    def test_a_longer_shot_is_refused_not_cut(self):
        port = self.wf.ports["input"] if isinstance(self.wf.ports, dict) else self.wf.ports[0]
        self.assertEqual(port.max_frames, 345)
        with self.assertRaises(ParamError):
            self.wf.validate({"input": "x"})                                  # nothing named to remove

    def test_its_licence_keeps_it_off_production(self):
        self.assertEqual({m["licence"] for m in self.wf.models}, {"minimax-h3-license"})
        rules = PO.parse((REPO / "policy.example.yaml").read_text(encoding="utf-8"),
                         known={p.parent.name for p in (REPO / "workflows").glob("*/process.yaml")})
        refused = {show: [r.name for r in rules.licences if r.matches(show) and r.offending(self.wf.models)]
                   for show in ("raa", "rnd")}
        self.assertEqual(refused, {"raa": ["production-cleared-licences"], "rnd": []})


if __name__ == "__main__":
    unittest.main()
