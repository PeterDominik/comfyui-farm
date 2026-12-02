"""Depth Anything 3 under ComfyUI Local > Utility (decision 0076): Peter's two exports with
nothing to set but the input, the normalised map as 16-bit PNGs and the raw depth as float
EXRs. And `comfyfarm check` matching ComfyFarm Save Image's bit depth to writes.frames.ext."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from comfyfarm.runners.comfyui_workflow import Workflow

REPO = Path(__file__).resolve().parents[1]
DA3 = {"depth_anything3_normalized": ("v2_style", "16", "png", "da3depth"),
       "depth_anything3_raw": ("raw", "32", "exr", "da3raw")}


class DepthAnything3Tests(unittest.TestCase):
    def test_both_are_utilities_with_nothing_to_set(self):
        for name, (_norm, _bits, ext, tag) in DA3.items():
            with self.subTest(workflow=name):
                wf = Workflow(REPO / "workflows" / name)
                self.assertEqual(wf.problems, [])
                self.assertEqual((wf.task, wf.tag, wf.frames_ext, wf.work_resolution), ("utility", tag, ext, 1920))
                self.assertEqual([p["name"] for p in wf.schema()["params"]], ["input", "output_path"])
                self.assertEqual(wf.models, [{"file": "depth_anything_3_mono_large.safetensors",
                                              "licence": "apache-2.0"}])     # Large, Giant, Nested: CC BY-NC
                self.assertEqual(wf.node_packs, [])                          # ComfyUI's own DA3 nodes

    def test_the_graph_runs_at_the_frames_own_size(self):
        """The farm scales plates to 1920, so the export's Scale Image to Max Dimension is gone,
        and DA3 sees the longer side at its own size: upper_bound_resize, not lower (Peter's
        export ran a 1920 x 1080 frame at about 3416 x 1918)."""
        for name, (norm, bits, _ext, _tag) in DA3.items():
            with self.subTest(workflow=name):
                g = Workflow(REPO / "workflows" / name).template
                self.assertEqual(sorted(g, key=int), ["92", "93", "94", "97", "99", "100", "101", "102", "108"])
                self.assertNotIn("ImageScaleToMaxDimension", {n["class_type"] for n in g.values()})
                run = g["93"]["inputs"]
                self.assertEqual((g["93"]["class_type"], run["image"], run["resize_method"], run["mode"]),
                                 ("DA3Inference", ["97", 0], "upper_bound_resize", "mono"))
                self.assertEqual(run["resolution"], ["99", 1])                 # min(longer side, 1920)
                self.assertEqual((g["100"]["inputs"]["image"], g["102"]["inputs"]["value"]), (["97", 0], 1920))
                self.assertEqual(g["94"]["inputs"]["model_name"], "depth_anything_3_mono_large.safetensors")
                render = g["92"]["inputs"]
                self.assertEqual((render["output"], render["output.normalization"], render["output.apply_sky_clip"]),
                                 ("depth", norm, False))
                self.assertEqual((g["108"]["inputs"]["images"], g["108"]["inputs"]["bit_depth"]), (["92", 0], bits))

    def test_raw_depth_has_no_preview_movie(self):
        """Its values run far past 1: a movie of them would be white."""
        self.assertFalse(Workflow(REPO / "workflows" / "depth_anything3_raw").makes_preview)
        self.assertTrue(Workflow(REPO / "workflows" / "depth_anything3_normalized").makes_preview)

    def test_a_job_writes_into_the_save_node(self):
        wf = Workflow(REPO / "workflows" / "depth_anything3_raw")
        p = wf.build(wf.validate({"input": "x"}), out_dir="/out", frames_prefix="_comfyfarm_1234abcd_raw")
        self.assertEqual((p["108"]["inputs"]["output_path"], p["108"]["inputs"]["filename_prefix"]),
                         ("/out", "_comfyfarm_1234abcd_raw"))


class SaveFormatCheckTests(unittest.TestCase):
    """ComfyFarm Save Image writes .exr at bit_depth 32 and .png otherwise; the farm finds the
    frames by writes.frames.ext, so the two have to agree."""

    def copy(self, name: str, bits: str | None = None, ext: str | None = None) -> Workflow:
        d = Path(tempfile.mkdtemp()) / name
        self.addCleanup(shutil.rmtree, d.parent, True)
        shutil.copytree(REPO / "workflows" / name, d)
        if bits is not None:
            g = json.loads((d / "workflow_api.json").read_text(encoding="utf-8"))
            g["108"]["inputs"]["bit_depth"] = bits
            if not bits:                                    # the input left out, as in older graphs
                del g["108"]["inputs"]["bit_depth"]
            (d / "workflow_api.json").write_text(json.dumps(g), encoding="utf-8")
        if ext is not None:
            y = (d / "process.yaml").read_text(encoding="utf-8")
            (d / "process.yaml").write_text(y.replace("frames: {ext: exr}", f"frames: {{ext: {ext}}}")
                                            .replace("frames: {ext: png}", f"frames: {{ext: {ext}}}"), encoding="utf-8")
        return Workflow(d)

    def test_a_16_bit_save_with_exr_frames(self):
        wf = self.copy("depth_anything3_raw", bits="16")
        self.assertEqual(wf.wiring_problems, [
            "outputs.frames: node 108 'ComfyFarm Save Image' writes .png files at bit_depth 16, but writes.frames.ext "
            "is exr: set its bit_depth to 32, or writes.frames.ext to png"])

    def test_a_32_bit_save_with_png_frames(self):
        wf = self.copy("depth_anything3_normalized", bits="32")
        self.assertEqual(wf.wiring_problems, [
            "outputs.frames: node 108 'ComfyFarm Save Image' writes .exr files at bit_depth 32, but writes.frames.ext "
            "is png: set its bit_depth to 8 or 16, or writes.frames.ext to exr"])

    def test_no_bit_depth_is_8_bit_png(self):
        """Graphs saved before the input existed (CHORD's) write 8-bit PNGs."""
        wf = self.copy("depth_anything3_raw", bits="")
        self.assertIn("writes .png files at bit_depth 8, but writes.frames.ext is exr", wf.wiring_problems[0])
        for name in ("birefnet_comfy", "multimatte", "sam3_mask", "chord_pbr"):
            self.assertEqual(Workflow(REPO / "workflows" / name).wiring_problems, [])

if __name__ == "__main__":
    unittest.main()
