"""The workflows ported from ComfyUI's own templates (decision 0204), as a set: each says where it came
from, is in artists' menus (decision 0259), lists its models with their
licence, and its graph uses the farm's loaders and saver, not ComfyUI's.

    python -m unittest tests.test_ported_templates -v
"""

from __future__ import annotations

import json
import unittest

import yaml

from comfyfarm.definitions import DefinitionRegistry
from tests.ported import PORTED, REPO

# ComfyUI's own file nodes, which the farm swaps for its own.
NOT_ON_THE_FARM = {"LoadImage", "LoadVideo", "GetVideoComponents", "SaveImage", "SaveVideo", "SaveAnimatedWEBP",
                   "CreateVideo"}
# Nodes that show something. One is kept only where the graph reads its output on (a prompt enhancer's
# text through Preview as Text, a control image through Preview Image), since ComfyUI 0.46 passes it on.
PREVIEWS = {"PreviewImage", "PreviewAny", "MaskPreview"}


class Ported(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.defs = DefinitionRegistry(REPO / "workflows").workflows

    def test_there_are_the_ports(self):
        self.assertGreaterEqual(len(PORTED), 155)
        self.assertLessEqual(PORTED, set(self.defs))

    def test_each_says_where_it_came_from(self):
        for name in sorted(PORTED):
            with self.subTest(definition=name):
                head = (REPO / "workflows" / name / "process.yaml").read_text(encoding="utf-8")
                self.assertRegex(head, r"Ported from ComfyUI's template \S+\n# \(Comfy-Org/workflow_templates at [0-9a-f]{12}")

    def test_in_artists_menus(self):
        # Shown before a first GPU job (decision 0259). Only the ones with no image to start from stay out of
        # ShotGrid's right-click menu: there is nothing to start them from a Version (decision 0068). A texture
        # port is Open only there, as chord_pbr: a Version's frames are not UDIM tiles (decision 0339).
        for name in sorted(PORTED):
            with self.subTest(definition=name):
                wf = self.defs[name]
                self.assertFalse(wf.hidden)
                shown = {"submit": False} if wf.task == "textures" else True
                self.assertEqual(wf.shotgrid, {"menu": False} if not wf.ports else shown)
                self.assertEqual(wf.problems, [])

    def test_models_with_their_licence(self):
        for name in sorted(PORTED):
            with self.subTest(definition=name):
                models = self.defs[name].models
                self.assertIsNotNone(models)            # [] for one that loads no weights
                for m in models:
                    self.assertRegex(m["licence"], r"^[a-z0-9][a-z0-9.+-]*$")
                    self.assertNotEqual(m["licence"], "unreviewed")      # every one has its own id

    def test_the_farms_loaders_and_saver(self):
        for name in sorted(PORTED):
            with self.subTest(definition=name):
                graph = json.loads((REPO / "workflows" / name / "workflow_api.json").read_text(encoding="utf-8"))
                classes = {n["class_type"] for n in graph.values()}
                self.assertEqual(classes & NOT_ON_THE_FARM, set())
                self.assertIn("ComfyFarmSaveImage", classes)
                self.assertEqual(sorted(graph, key=int), [str(i) for i in range(1, len(graph) + 1)])
                read = {v[0] for n in graph.values() for v in n["inputs"].values() if isinstance(v, list) and
                        len(v) == 2 and isinstance(v[0], str)}
                shown_only = [i for i, n in graph.items() if n["class_type"] in PREVIEWS and i not in read]
                self.assertEqual(shown_only, [])

    def test_the_knobs_are_input_nodes(self):
        """What an artist sets is an INPUT <Name> primitive, or the prompt on its encoder, as Peter's examples."""
        for name in sorted(PORTED):
            with self.subTest(definition=name):
                folder = REPO / "workflows" / name
                graph = json.loads((folder / "workflow_api.json").read_text(encoding="utf-8"))
                runner = yaml.safe_load((folder / "process.yaml").read_text(encoding="utf-8"))["runner"]
                for param in runner["params"].values():
                    for t in param.get("targets", []):
                        node = graph[str(t["node"])]
                        self.assertEqual(node["class_type"], t["class"])
                        if node["class_type"].startswith("Primitive"):
                            self.assertRegex(node["_meta"]["title"], r"^INPUT \S")


if __name__ == "__main__":
    unittest.main()
