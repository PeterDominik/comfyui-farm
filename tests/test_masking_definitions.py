"""The ComfyUI Local masking definitions work at 1920 (decision 0072): the farm scales a plate
down as it converts it, so their graphs carry no resize nodes of their own."""
import unittest
from pathlib import Path

from comfyfarm.runners.comfyui_workflow import Workflow

REPO = Path(__file__).resolve().parents[1]
MASKING = ("sam3_mask", "sam31_mask", "birefnet_comfy", "multimatte")


class WorkResolutionTests(unittest.TestCase):
    def test_every_masking_definition_works_at_1920_and_scales_nothing_itself(self):
        for name in MASKING:
            with self.subTest(workflow=name):
                wf = Workflow(REPO / "workflows" / name)
                self.assertEqual(wf.problems, [])
                self.assertEqual(wf.work_resolution, 1920)
                classes = {n["class_type"] for n in wf.template.values()}
                self.assertFalse(classes & {"ImageScaleToMaxDimension", "ComfyMathExpression", "GetImageSize"},
                                 classes)


class MultiMatteTests(unittest.TestCase):
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "multimatte")

    def test_the_loader_feeds_multimatte_and_its_matte_is_saved(self):
        g = self.wf.template
        self.assertEqual(sorted(g), ["15", "16", "2"])
        self.assertEqual(g["2"]["inputs"]["image"], ["15", 0])
        self.assertEqual(g["16"]["inputs"]["images"], ["2", 2])               # MASK_IMAGE: the black-and-white matte
        self.assertEqual(self.wf.node_packs, ["comfyui-rmbg"])

    def test_the_form(self):
        p = self.wf.build(self.wf.validate({"input": "x"}))
        self.assertEqual((p["2"]["inputs"]["prompt"], p["2"]["inputs"]["mask_offset"]), ("", 0))   # empty: the main subject
        p = self.wf.build(self.wf.validate({"input": "x", "prompt": "woman in red dress", "edge_offset": "-4",
                                            "edge_blur": "2"}))
        self.assertEqual({k: p["2"]["inputs"][k] for k in ("prompt", "mask_offset", "mask_blur")},
                         {"prompt": "woman in red dress", "mask_offset": -4, "mask_blur": 2})
        for bad in ({"prompt": "-x"}, {"edge_offset": "65"}, {"edge_blur": "-1"}):
            with self.assertRaises(Exception):
                self.wf.validate({"input": "x", **bad})


if __name__ == "__main__":
    unittest.main()
