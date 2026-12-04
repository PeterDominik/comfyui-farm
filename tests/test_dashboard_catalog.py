"""The dashboard's workflow pickers, Provider > Task > Workflow (static/catalog.js, decisions 0054
and 0079): what each picker lists and picks, what the search finds, the menus Batch Submit
keeps, from data shaped as GET /api/v1/catalog gives it; and the pickers in the page.

The functions that decide what to show touch no page, so node runs them alone. Skipped
where node isn't installed; GitHub's runners have it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

from comfyfarm import catalog as C                     # noqa: E402
from comfyfarm.definitions import DefinitionRegistry   # noqa: E402
from tests.ported import PORTED                         # noqa: E402

SCRIPT = STATIC / "catalog.js"
REPO = Path(__file__).resolve().parent.parent


def farm_tree() -> list:
    """The farm's own catalogue, hidden ones too, as the dashboard asks for it with no outside
    provider switched on (providers.enabled, decision 0055): the farm's GPUs only. Without the ports
    from ComfyUI's templates (decision 0204), which would bury these few in a hundred and fifty."""
    cat = C.load()
    own = [wf for wf in DefinitionRegistry(REPO / "workflows").workflows.values()
           if cat.providers[wf.provider].target == "pool" and wf.name not in PORTED]
    return json.loads(json.dumps(cat.tree(own, hidden=True)))


@unittest.skipUnless(NODE, "node isn't installed")
class Picks(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_first_of_each_when_nothing_is_picked(self):
        pick, = self.run_js(["catalogPick", [farm_tree(), None, None, None]])
        self.assertEqual([o["label"] for o in pick["providers"]], ["ComfyUI Local", "Python Local"])
        self.assertEqual([o["label"] for o in pick["tasks"]], ["Masking", "Video", "Image", "Textures", "Utility"])
        self.assertEqual([o["value"] for o in pick["workflows"]], ["birefnet_comfy", "birefnet_ll", "ltx25_alpha_gen", "multimatte", "sam31_mask",
                                                                  "sam3_mask", "sam3_ltx_alpha"])
        self.assertEqual((pick["provider"], pick["task"], pick["workflow"]),
                         ("comfyui-local", "masking", "birefnet_comfy"))

    def test_a_provider_then_its_tasks(self):
        tree = farm_tree()
        python, textures, gone = self.run_js(["catalogPick", [tree, "python-local", None, None]],
                                             ["catalogPick", [tree, "comfyui-local", "textures", None]],
                                             ["catalogPick", [tree, "comfyui-local", "relight", "nope"]])
        self.assertEqual(([o["label"] for o in python["tasks"]], python["workflow"]), (["Tests"], "batch_test"))
        self.assertEqual([o["label"] for o in python["workflows"]],
                         ["Batch test (process runner) (hidden from artists)",
                          "GPU test (process runner) (hidden from artists)"])
        self.assertEqual((textures["task"], textures["workflow"]), ("textures", "chord_pbr"))
        self.assertEqual((gone["task"], gone["workflow"]), ("masking", "birefnet_comfy"))    # gone: the first

    def test_a_workflow_by_name(self):
        tree = farm_tree()
        where = self.run_js(["catalogWhere", [tree, "wan22_i2i"]], ["catalogWhere", [tree, "gpu_test"]],
                            ["catalogWhere", [tree, "nope"]], ["catalogWhere", [None, "wan22_i2i"]])
        self.assertEqual(where, [{"provider": "comfyui-local", "task": "image"},
                                 {"provider": "python-local", "task": "tests"}, None, None])
        pick, = self.run_js(["catalogPick", [tree, "comfyui-local", "masking", "sam3_ltx_alpha"]])
        self.assertEqual(pick["workflow"], "sam3_ltx_alpha")

    def test_no_task_and_what_an_artists_menu_wouldnt_show(self):
        tree = [{"name": "comfyui-local", "label": "ComfyUI Local", "offsite": False, "tasks": [
                    {"name": "video", "label": "Video", "workflows": [
                        {"name": "a", "label": "A", "description": "Makes A.", "hidden": False, "enabled": False}]},
                    {"name": None, "label": "Other", "workflows": [{"name": "b", "label": "B", "hidden": False}]}]},
                {"name": "fal", "label": "fal.ai", "offsite": True, "tasks": []}]
        other, where, first = self.run_js(["catalogPick", [tree, "comfyui-local", "", None]],
                                          ["catalogWhere", [tree, "b"]],
                                          ["catalogPick", [tree, "comfyui-local", None, None]])
        self.assertEqual((other["task"], other["workflow"]), ("", "b"))
        self.assertEqual(other["tasks"], [{"value": "video", "label": "Video"}, {"value": "", "label": "Other"}])
        self.assertEqual(where, {"provider": "comfyui-local", "task": ""})
        self.assertEqual(first["workflows"], [{"value": "a", "label": "A (turned off)", "title": "Makes A."}])
        self.assertEqual(first["providers"][1], {"value": "fal", "label": "fal.ai (off-site)"})
        empty, = self.run_js(["catalogPick", [tree, "fal", None, None]])
        self.assertEqual((empty["tasks"], empty["workflows"], empty["task"], empty["workflow"]), ([], [], None, None))
        nothing, = self.run_js(["catalogPick", [None, None, None, None]])
        self.assertEqual((nothing["providers"], nothing["provider"]), ([], None))


@unittest.skipUnless(NODE, "node isn't installed")
class Pages(unittest.TestCase):
    """Submit's workflow cards, two rows a page (decision 0XXX): the ones artists see first, then
    those hidden from them, and which page buttons to offer."""

    run_js = Picks.run_js

    def test_the_artists_workflows_first(self):
        tree = [{"name": "comfyui-local", "label": "ComfyUI Local", "offsite": False, "tasks": [
                    {"name": "image", "label": "Image", "workflows": [
                        {"name": "port_a", "label": "Port A", "hidden": True},
                        {"name": "flux", "label": "Flux", "hidden": False},
                        {"name": "port_b", "label": "Port B", "hidden": True, "enabled": False},
                        {"name": "wan", "label": "Wan", "hidden": False}]}]}]
        port_b = {"label": "Port B", "hidden": True, "enabled": False}
        first, picked, labels = self.run_js(["catalogPick", [tree, None, None, None]],
                                            ["catalogPick", [tree, "comfyui-local", "image", "port_b"]],
                                            ["catalogCardLabel", [port_b]])
        self.assertEqual([o["value"] for o in first["workflows"]], ["flux", "wan", "port_a", "port_b"])
        self.assertEqual(first["workflow"], "flux")                  # an artist's, not the first port
        self.assertEqual(picked["workflow"], "port_b")
        self.assertEqual(labels, "Port B (turned off)")              # hidden shows on its picture instead

    def test_the_real_image_task_with_its_ports(self):
        cat = C.load()
        own = [wf for wf in DefinitionRegistry(REPO / "workflows").workflows.values()
               if cat.providers[wf.provider].target == "pool"]
        tree = json.loads(json.dumps(cat.tree(own, hidden=True)))
        image = next(t for p in tree for t in p["tasks"] if t["name"] == "image")
        hidden = [w["hidden"] for w in image["workflows"]]
        self.assertGreater(len(hidden), 12)                          # more than one page
        ordered, = self.run_js(["catalogArtistsFirst", [image["workflows"]]])
        flags = [w["hidden"] for w in ordered]
        self.assertEqual(flags, sorted(flags))                       # every artist's before every hidden one
        self.assertEqual(sorted(w["name"] for w in ordered), sorted(w["name"] for w in image["workflows"]))

    def test_which_page_buttons(self):
        one, first, middle, last, beyond, empty, two = self.run_js(
            ["catalogPages", [5, 12, 0]], ["catalogPages", [105, 12, 0]], ["catalogPages", [105, 12, 4]],
            ["catalogPages", [105, 12, 8]], ["catalogPages", [105, 12, 40]], ["catalogPages", [0, 12, 3]],
            ["catalogPages", [24, 12, 1]])
        self.assertEqual(one, {"page": 0, "pages": 1, "from": 0, "to": 5, "buttons": [0]})
        self.assertEqual(first, {"page": 0, "pages": 9, "from": 0, "to": 12, "buttons": [0, 1, None, 8]})
        self.assertEqual(middle["buttons"], [0, None, 3, 4, 5, None, 8])
        self.assertEqual((middle["from"], middle["to"]), (48, 60))
        self.assertEqual(last, {"page": 8, "pages": 9, "from": 96, "to": 105, "buttons": [0, None, 7, 8]})
        self.assertEqual(beyond["page"], 8)                          # kept in range
        self.assertEqual(empty, {"page": 0, "pages": 1, "from": 0, "to": 0, "buttons": [0]})
        self.assertEqual(two["buttons"], [0, 1])


@unittest.skipUnless(NODE, "node isn't installed")
class Search(Picks):
    def test_every_word_anywhere_label_first(self):
        tree = farm_tree()
        sam, depth, none, blank = self.run_js(["catalogSearch", [tree, "sam3"]], ["catalogSearch", [tree, "DEPTH raw"]],
                                              ["catalogSearch", [tree, "zebra"]], ["catalogSearch", [tree, "  "]])
        self.assertEqual([h["name"] for h in sam][:2], ["sam3_mask", "sam3_ltx_alpha"])   # the labels starting with it
        self.assertIn("sam31_mask", [h["name"] for h in sam])                           # "sam3" is in its name
        self.assertEqual(sam[0], {"name": "sam3_mask", "label": "SAM3 mask", "path": "ComfyUI Local › Masking",
                                  "description": sam[0]["description"], "thumbnail": True, "offsite": False})
        self.assertEqual([h["name"] for h in depth][0], "depth_anything3_raw")    # both words in its label
        self.assertEqual(len(depth), 3)                                         # "raw" in the others' descriptions
        self.assertEqual((none, blank), ([], []))

    def test_a_task_or_a_provider_finds_its_workflows(self):
        tree = farm_tree()
        textures, tests, few = self.run_js(["catalogSearch", [tree, "textures"]], ["catalogSearch", [tree, "python local"]],
                                           ["catalogSearch", [tree, "mask", 2]])
        self.assertIn("chord_pbr", [h["name"] for h in textures])
        self.assertEqual({h["path"] for h in tests}, {"Python Local › Tests"})
        self.assertEqual(len(few), 2)

    def test_batch_keeps_only_what_it_can_run(self):
        tree = farm_tree()
        only, = self.run_js(["catalogOnly", [tree, ["sam3_mask", "chord_pbr", "gpu_test"]]])
        self.assertEqual([(p["name"], [(t["name"], [w["name"] for w in t["workflows"]]) for t in p["tasks"]]) for p in only],
                         [("comfyui-local", [("masking", ["sam3_mask"]), ("textures", ["chord_pbr"])]),
                          ("python-local", [("tests", ["gpu_test"])])])
        none, = self.run_js(["catalogOnly", [tree, []]])
        self.assertEqual(none, [])


class SubmitTab(unittest.TestCase):
    def test_the_pickers_in_the_page(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        script = SCRIPT.read_text(encoding="utf-8")
        # Loaded before the page's own script, so the pickers are there when it boots.
        self.assertLess(html.index('<script src="/catalog.js"></script>'), html.index("const $ = (s, el = document)"))
        self.assertIn('<div class="pickers plain" id="catalogPickers">', html)
        for el in ("provSelect", "taskSelect", "wfSelect", "catalogPickers"):
            self.assertIn(f'id="{el}"', html)
            self.assertIn(f'"#{el}"', script)
        self.assertIn("await catalogInit();", html)
        self.assertIn("catalogShow(d.workflow); renderForm();", html)
        self.assertIn('api("/api/v1/catalog?hidden=true")', script)
        # The page buttons come under the cards, and the hidden tag on each card's picture.
        self.assertLess(html.index('id="wfCards"'), html.index('id="wfPager"'))
        self.assertIn('<span class="lbl hidtag">Hidden from artists</span>', script)
        for el in ("wfSearch", "wfResults", "wfCards", "wfPager"):
            self.assertIn(f'id="{el}"', html)
            self.assertIn(f'"#{el}"', script)

    def test_batch_has_the_same_pickers(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        batch = (STATIC / "batch.js").read_text(encoding="utf-8")
        for el in ("bProv", "bTask", "batchWf", "bSearch", "bResults", "batchPickers"):
            self.assertIn(f'id="{el}"', html)
            self.assertIn(f'"#{el}"', batch)
        self.assertIn("catalogPicker(tree,", batch)
        self.assertIn("catalogOnly(catalogTree, usable.map(w => w.name))", batch)


class QueueTab(unittest.TestCase):
    def test_an_open_traceback_stays_open(self):
        # The table is drawn again every second while a job runs: what is unfolded is kept.
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.assertIn('<details data-tb="${esc(j.id)}"${state.tracebacks.has(j.id) ? " open" : ""}>', html)
        self.assertIn('$("#jobs").addEventListener("toggle"', html)

    def test_no_nuke_publish_templates_tab(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        for gone in ('data-tab="templates"', 'id="tab-templates"', "loadTemplates", "tplForm"):
            self.assertNotIn(gone, html)


if __name__ == "__main__":
    unittest.main()
