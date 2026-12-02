"""The ComfyUI Local masking definitions work at 1920 (decision 0072): the farm scales a plate
down as it converts it, so their graphs carry no resize nodes of their own."""
import unittest
from pathlib import Path

from comfyfarm.runners.comfyui_workflow import Workflow

REPO = Path(__file__).resolve().parents[1]
MASKING = ("sam3_mask", "sam31_mask", "birefnet_comfy", "multimatte", "birefnet_ll")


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
        self.assertEqual(sorted(g), ["15", "16", "17", "18", "2"])
        self.assertEqual(g["17"]["class_type"], "RebatchImages")                # 4 frames at a time by default
        self.assertEqual((g["17"]["inputs"]["images"], g["17"]["inputs"]["batch_size"]), (["15", 0], ["18", 0]))
        self.assertEqual(g["2"]["inputs"]["image"], ["17", 0])
        self.assertEqual(g["16"]["inputs"]["images"], ["2", 2])               # MASK_IMAGE: the black-and-white matte
        # refine_foreground only cleans the cut-out (output 0, not saved), on the CPU, minutes a frame
        self.assertIs(g["2"]["inputs"]["refine_foreground"], False)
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


class BiRefNetLlTests(unittest.TestCase):
    """Peter asked for the pack's model dropdown to be the artist's choice (1 December 2026)."""
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "birefnet_ll")

    def test_the_mask_node_takes_the_working_size(self):
        g = self.wf.template
        self.assertEqual(g["2"]["class_type"], "GetMaskByBiRefNet")          # not RembgByBiRefNet: always 1024
        self.assertEqual((g["2"]["inputs"]["model"], g["2"]["inputs"]["images"]), (["1", 0], ["8", 0]))
        self.assertEqual((g["8"]["class_type"], g["8"]["inputs"]["images"]), ("RebatchImages", ["7", 0]))
        self.assertEqual(g["5"]["inputs"]["mask"], ["2", 0])
        self.assertEqual(self.wf.node_packs, ["comfyui_birefnet_ll"])

    def test_the_model_and_the_size(self):
        p = self.wf.build(self.wf.validate({"input": "x"}))
        self.assertEqual((p["1"]["inputs"]["model_name"], p["2"]["inputs"]["width"], p["2"]["inputs"]["height"]),
                         ("General-HR", 2048, 2048))
        p = self.wf.build(self.wf.validate({"input": "x", "model": "Matting", "working_size": "1024"}))
        self.assertEqual((p["1"]["inputs"]["model_name"], p["2"]["inputs"]["width"], p["2"]["inputs"]["height"]),
                         ("Matting", 1024, 1024))
        for bad in ({"model": "General-legacy"}, {"working_size": "4096"}, {"working_size": "1000"}):
            with self.assertRaises(Exception):
                self.wf.validate({"input": "x", **bad})

    def test_every_model_on_offer_is_listed_with_its_licence(self):
        choices = next(p for p in self.wf.schema()["params"] if p["name"] == "model")["choices"]
        self.assertEqual(sorted(m["file"] for m in self.wf.models), sorted(f"BiRefNet/{c}.safetensors" for c in choices))
        self.assertEqual({m["licence"] for m in self.wf.models}, {"mit"})


class FramesAtOnceTests(unittest.TestCase):
    """Peter, 1 December 2026: MultiMatte and BiRefNet_ll take the shot 4 frames at a time, like
    birefnet_comfy. SAM3 mask and SAM 3.1 don't: SAM3 mask tracks through the whole shot."""
    def test_the_batch_size(self):
        for name, node in (("multimatte", "18"), ("birefnet_ll", "9"), ("birefnet_comfy", "29")):
            with self.subTest(workflow=name):
                wf = Workflow(REPO / "workflows" / name)
                self.assertEqual(wf.build(wf.validate({"input": "x"}))[node]["inputs"]["value"], 4)
                self.assertEqual(wf.build(wf.validate({"input": "x", "batch_size": "1"}))[node]["inputs"]["value"], 1)
                with self.assertRaises(Exception):
                    wf.validate({"input": "x", "batch_size": "33"})

    def test_sam3_sees_the_whole_shot(self):
        for name in ("sam3_mask", "sam31_mask"):
            with self.subTest(workflow=name):
                wf = Workflow(REPO / "workflows" / name)
                self.assertNotIn("RebatchImages", {n["class_type"] for n in wf.template.values()})
                self.assertNotIn("batch_size", [p["name"] for p in wf.schema()["params"]])


if __name__ == "__main__":
    unittest.main()
