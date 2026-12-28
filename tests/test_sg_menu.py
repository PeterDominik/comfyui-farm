"""ShotGrid's right-click menu as the farm builds it (comfyfarm.shotgrid.menu, chunk 13c):
which workflow goes in which folder (Submit, Submit + Publish, Open) from its manifest,
the shows from deploy/shotgrid/menu.yaml, and the items."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from comfyfarm.shotgrid import menu as M
from comfyfarm.runners.comfyui_workflow import Workflow, WorkflowRegistry
from tests.ported import PORTED

REPO = Path(__file__).resolve().parent.parent
REGISTRY = WorkflowRegistry(REPO / "workflows")
FARM = "http://wrk1125l.rodeofx.com:9090"


def publishes(wf):          # as the publisher says while publishing is on: not textures
    return None if wf.textures or (wf.publish and "off" in wf.publish) else {"step": "lay"}


class Fit(unittest.TestCase):
    def test_the_farms_workflows(self):
        got = {wf.name: M.fit(wf, publishes(wf) is not None) for wf in REGISTRY.workflows.values()}
        # The ports from ComfyUI's templates are in the menu (decision 0259), save those with no image to start
        # from: there is nothing to start them from a Version (decision 0068).
        self.assertEqual({n for n, f in got.items() if n in PORTED and not f["open"]},
                         {n for n in PORTED if not REGISTRY.workflows[n].ports})
        self.assertGreater(len({n for n, f in got.items() if n in PORTED and f["open"]}), 90)
        self.assertEqual({n: (f["open"], f["submit"], f["publish"]) for n, f in got.items() if n not in PORTED},
                         {"ltx25_alpha_gen": (True, True, True),          # one input, frames, nothing else needed
                          "chord_pbr": (True, False, False),              # Open only: says its manifest
                          "ltx25_layout_render": (True, False, False),    # two inputs and a prompt
                          "h3_vanish_anything": (True, False, False),     # what to remove has to be said
                          "sam3_ltx_alpha": (True, False, False),         # the subject has to be named
                          "sam3_mask": (True, False, False),              # so has the prompt
                          "sam31_mask": (True, False, False),             # and SAM 3.1's
                          "birefnet_comfy": (True, True, True),           # frames, nothing else needed
                          "birefnet_ll": (True, True, True),              # and its model has a default
                          "flux2_klein_edit": (True, False, False),       # one image, and its prompt
                          "multimatte": (True, True, True),               # frames; its prompt may be empty
                          "depth_anything3_normalized": (True, True, True),   # frames, nothing to set
                          "depth_anything3_raw": (True, True, True),
                          "da3_shot_camera": (False, False, False),       # a spike: shotgrid: false
                          "da3_multi_plate": (False, False, False),
                          "wan22_i2i": (True, False, False)})             # one image: its frame has to be picked
        self.assertEqual(got["ltx25_layout_render"]["why"], "it also needs Reference frame; it needs Prompt")
        self.assertEqual(got["sam3_ltx_alpha"]["why"], "it needs Subject")
        self.assertEqual(got["wan22_i2i"]["why"], "it takes one image, so a Version's frame has to be picked")
        self.assertEqual(got["chord_pbr"]["why"], "shotgrid: {submit: false} in its manifest")   # plates aren't UDIMs
        self.assertFalse(M.fit(REGISTRY.workflows["ltx25_alpha_gen"], False)["publish"])    # publishing off

    def manifest(self, extra: str) -> Workflow:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copytree(REPO / "workflows" / "ltx25_alpha_gen", d / "wf")
        m = d / "wf" / "process.yaml"         # head keys: the same in a manifest
        m.write_bytes(m.read_bytes() + b"\n" + extra.encode() + b"\n")
        return Workflow(d / "wf")

    def test_menu_false_keeps_it_out_of_the_menu_only(self):
        """Decision 0090: out of ShotGrid's right-click menu, but not out of an Automate."""
        from comfyfarm.shotgrid import automate as A
        wf = self.manifest("shotgrid: {menu: false}")
        self.assertEqual(wf.problems, [])
        out = M.fit(wf, True)
        self.assertEqual((out["open"], out["submit"], out["publish"], out["why"]),
                         (False, False, False, "shotgrid: {menu: false} in its manifest"))
        self.assertEqual(M.build([wf], publishes, {"raa": "all"}, FARM)["items"], [])
        self.assertIsNone(A.runs_from_a_flip(wf))                               # an Automate may still run it
        self.assertIn("shotgrid: false", A.runs_from_a_flip(self.manifest("shotgrid: false")))   # the old way: no

    def test_the_manifest_says(self):
        out = M.fit(self.manifest("shotgrid: false"), True)
        self.assertEqual((out["open"], out["submit"], out["why"]), (False, False, "shotgrid: false in its manifest"))
        wf = self.manifest("shotgrid: {submit: false, title: LTX alpha}")
        self.assertEqual((M.fit(wf, True)["open"], M.fit(wf, True)["submit"]), (True, False))
        self.assertEqual(M.build([wf], publishes, {"raa": "all"}, FARM)["items"][0]["title"], "LTX alpha")
        for bad in ("shotgrid: yes please", "shotgrid: {submit: 'no'}", "shotgrid: {menu: 'no'}",
                    "shotgrid: {automate: true}"):
            self.assertIn("shotgrid: needs to be false", " ".join(self.manifest(bad).problems), bad)
        self.assertEqual(M.fit(self.manifest("shotgrid: {submit: false, title: x}\nrequires: 3"), True)["open"], False)


class Shows(unittest.TestCase):
    def write(self, text: str) -> Path:
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "menu.yaml").write_bytes(text.encode())
        return d / "menu.yaml"

    def test_the_repos_own(self):
        # Whichever shows it lists today (it is edited as shows come and go): it must load clean.
        s = M.load(REPO / "deploy" / "shotgrid" / "menu.yaml")
        self.assertEqual({k: v for k, v in s.items() if k != "shows"},
                         {"farm_url": FARM, "menus": ["open"], "publish": True, "problems": []})
        self.assertIn("raa", s["shows"])
        self.assertTrue(all(v == "all" or isinstance(v, list) for v in s["shows"].values()), s["shows"])

    def test_forms_and_problems(self):
        s = M.load(self.write("shows: [raa, bri3]"))
        self.assertEqual((s["shows"], s["farm_url"], s["menus"], s["publish"]), ({"raa": "all", "bri3": "all"}, None, ["open"], True))
        s = M.load(self.write("farm_url: http://x:9090/\nshows: {raa: all, bri3: [ltx25_alpha_gen]}\n"
                              "menus: [publish, open, submit]\npublish: false"))
        self.assertEqual((s["shows"], s["farm_url"], s["menus"], s["publish"]),
                         ({"raa": "all", "bri3": ["ltx25_alpha_gen"]}, "http://x:9090", ["submit", "publish", "open"], False))
        s = M.load(self.write("farm_url: wrk1125l\nshows: {'bad code': all, raa: 3}\nmenus: [open, delete]\npublish: yes please"))
        self.assertEqual(len(s["problems"]), 5, s["problems"])
        self.assertEqual(s["menus"], ["open"])                                    # what it was given doesn't count
        self.assertIn("isn't there", M.load(self.write("").parent / "nope.yaml")["problems"][0])


class Items(unittest.TestCase):
    def test_the_menu(self):
        wfs = [wf for wf in REGISTRY.workflows.values() if wf.name not in PORTED]     # the ports: Fit, as a set
        m = M.build(wfs, publishes, {"raa": "all", "bri3": ["ltx25_alpha_gen", "nope"]}, FARM + "/",
                    menus=("open", "submit", "publish"))
        self.assertEqual(m["problems"], ["show bri3: there's no workflow nope"])
        rows = [(i["folder"], i["title"], i["entity_type"], ",".join(i["shows"])) for i in m["items"]]
        self.assertEqual(rows, [
            ("AI Farm Submit", "BiRefNet background removal", "Version", "raa"),
            ("AI Farm Submit", "BiRefNet matte (pick the model)", "Version", "raa"),
            ("AI Farm Submit", "Depth Anything 3 depth (normalised)", "Version", "raa"),
            ("AI Farm Submit", "Depth Anything 3 depth (raw)", "Version", "raa"),
            ("AI Farm Submit", "LTX 2.5 alpha generation", "Version", "raa,bri3"),
            ("AI Farm Submit", "MultiMatte (soft matte from a prompt)", "Version", "raa"),
            ("AI Farm Submit + Publish", "BiRefNet background removal", "Version", "raa"),
            ("AI Farm Submit + Publish", "BiRefNet matte (pick the model)", "Version", "raa"),
            ("AI Farm Submit + Publish", "Depth Anything 3 depth (normalised)", "Version", "raa"),
            ("AI Farm Submit + Publish", "Depth Anything 3 depth (raw)", "Version", "raa"),
            ("AI Farm Submit + Publish", "LTX 2.5 alpha generation", "Version", "raa,bri3"),
            ("AI Farm Submit + Publish", "MultiMatte (soft matte from a prompt)", "Version", "raa"),
            ("AI Farm Open", "BiRefNet background removal", "Version", "raa"),
            ("AI Farm Open", "BiRefNet background removal", "Playlist", "raa"),
            ("AI Farm Open", "BiRefNet matte (pick the model)", "Version", "raa"),
            ("AI Farm Open", "BiRefNet matte (pick the model)", "Playlist", "raa"),
            ("AI Farm Open", "CHORD PBR maps from a diffuse texture", "Version", "raa"),
            ("AI Farm Open", "CHORD PBR maps from a diffuse texture", "Playlist", "raa"),
            ("AI Farm Open", "Depth Anything 3 depth (normalised)", "Version", "raa"),
            ("AI Farm Open", "Depth Anything 3 depth (normalised)", "Playlist", "raa"),
            ("AI Farm Open", "Depth Anything 3 depth (raw)", "Version", "raa"),
            ("AI Farm Open", "Depth Anything 3 depth (raw)", "Playlist", "raa"),
            ("AI Farm Open", "Flux 2 Klein 4B edit", "Version", "raa"),
            ("AI Farm Open", "Flux 2 Klein 4B edit", "Playlist", "raa"),
            ("AI Farm Open", "H3 Vanish Anything: remove what a sentence names", "Version", "raa"),
            ("AI Farm Open", "H3 Vanish Anything: remove what a sentence names", "Playlist", "raa"),
            ("AI Farm Open", "LTX 2.5 alpha generation", "Version", "raa,bri3"),
            ("AI Farm Open", "LTX 2.5 alpha generation", "Playlist", "raa,bri3"),
            ("AI Farm Open", "LTX 2.5 layout to render", "Version", "raa"),
            ("AI Farm Open", "LTX 2.5 layout to render", "Playlist", "raa"),
            ("AI Farm Open", "MultiMatte (soft matte from a prompt)", "Version", "raa"),
            ("AI Farm Open", "MultiMatte (soft matte from a prompt)", "Playlist", "raa"),
            ("AI Farm Open", "SAM 3.1 mask (every match)", "Version", "raa"),
            ("AI Farm Open", "SAM 3.1 mask (every match)", "Playlist", "raa"),
            ("AI Farm Open", "SAM3 x LTX alpha (one subject)", "Version", "raa"),
            ("AI Farm Open", "SAM3 x LTX alpha (one subject)", "Playlist", "raa"),
            ("AI Farm Open", "SAM3 mask", "Version", "raa"),
            ("AI Farm Open", "SAM3 mask", "Playlist", "raa"),
            ("AI Farm Open", "Wan 2.2 image to image", "Version", "raa"),
            ("AI Farm Open", "Wan 2.2 image to image", "Playlist", "raa")])
        self.assertEqual(m["items"][10]["url"], FARM + "/api/v1/shotgrid/ami?action=publish&workflow=ltx25_alpha_gen")
        # Submit, + Publish, Open: the folder in the hundreds, the workflow's place among all of them after it.
        self.assertEqual([i["list_order"] // 100 for i in m["items"][:13]][::6], [1, 2, 3])
        self.assertEqual(m["folders"], ["AI Farm Submit", "AI Farm Submit + Publish", "AI Farm Open"])
        self.assertEqual(M.build(wfs, publishes, {}, FARM)["items"], [])                      # no shows: no menu
        only = M.build(wfs, publishes, {"raa": "all"}, FARM)                                 # the default: Open only
        self.assertEqual((only["folders"], len(only["items"])), (["AI Farm Open"], 28))
        self.assertEqual([i["list_order"] // 100 for i in only["items"]][:2], [3, 3])       # as with the other folders on


if __name__ == "__main__":
    unittest.main()
