"""BiRefNet background removal (workflows/birefnet_comfy): the shot goes to the GPU a few
frames at a time. ComfyUI's Remove Background moves its whole batch to the GPU at full size,
and a 106-frame 4K plate ran the 3090 out of memory (30 November 2026)."""
import unittest
from pathlib import Path

from comfyfarm.runners.comfyui_workflow import Workflow

REPO = Path(__file__).resolve().parents[1]


class BatchesTests(unittest.TestCase):
    def setUp(self):
        self.wf = Workflow(REPO / "workflows" / "birefnet_comfy")

    def test_the_definition_matches_its_graph(self):
        self.assertEqual(self.wf.problems, [])
        self.assertEqual([p["name"] for p in self.wf.schema()["params"]], ["input", "batch_size", "output_path"])
        self.assertEqual(self.wf.port.max_frames, 200)

    def test_remove_background_takes_the_batches_not_the_shot(self):
        g = self.wf.template
        self.assertEqual(g["28"]["class_type"], "RebatchImages")
        self.assertEqual(g["28"]["inputs"]["images"], ["26", 0])            # the whole shot, as loaded
        self.assertEqual(g["22"]["inputs"]["image"], ["28", 0])             # Remove Background
        self.assertEqual(g["28"]["inputs"]["batch_size"], ["29", 0])

    def test_it_saves_the_matte_subject_white(self):
        """Peter, 1 December 2026: the mask only, like the other masking workflows. Remove
        Background's mask is the foreground, so nothing inverts it on the way to Save."""
        g = self.wf.template
        self.assertEqual(sorted(g), ["22", "23", "26", "27", "28", "29", "30"])
        self.assertEqual((g["30"]["class_type"], g["30"]["inputs"]["mask"]), ("MaskToImage", ["22", 0]))
        self.assertEqual(g["27"]["inputs"]["images"], ["30", 0])
        self.assertFalse({"InvertMask", "JoinImageWithAlpha"} & {n["class_type"] for n in g.values()})

    def test_frames_at_once(self):
        self.assertEqual(self.wf.build(self.wf.validate({"input": "x"}))["29"]["inputs"]["value"], 4)
        self.assertEqual(self.wf.build(self.wf.validate({"input": "x", "batch_size": "2"}))["29"]["inputs"]["value"], 2)
        for bad in ("0", "33"):
            with self.assertRaises(Exception):
                self.wf.validate({"input": "x", "batch_size": bad})


if __name__ == "__main__":
    unittest.main()
