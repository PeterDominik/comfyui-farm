"""Every input on the dashboard's Submit form is A path or A placeholder (static/inputs.js, decision 0299): which
inputs, a path's Frame, the reference a placeholder's rows send (read back by the farm's own reader), the Version
menu, Reads, the aside's lines and the rows a form starts with; and the page using them. On the Automate tab
(decision 0300) also The Version that fired and the Current context, and an Automate's inputs read back; its Type
and tokens are typed or picked (decision 0332).

The functions touch no page, so node runs them alone. Skipped where node isn't installed; GitHub's runners have
it."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dashboard_envs import HARNESS, NODE, STATIC   # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCRIPT = STATIC / "inputs.js"

SEQ = {"name": "input", "label": "Input", "type": "sequence", "required": True, "primary": True}
ONE = {"name": "reference", "label": "Reference image", "type": "sequence", "takes": "image", "required": True}
MASK = {"name": "mask", "label": "Mask", "type": "sequence"}
GARMENT = {"name": "garment", "label": "Garment", "type": "file", "file_takes": "geometry", "required": True}
BODY = {"name": "body", "label": "Body", "type": "file", "file_takes": "cache", "required": True}
PLATE = {"template": "{element}.{colorspace}.{distortion}.{variant}",
         "mandatory": ["element", "colorspace", "distortion"]}


def rows(**kw) -> dict:
    out = {"show": "drb3", "kind": "shot", "entity": "306025_0430", "type": "plate", **PLATE,
           "tokens": {"element": "mp01", "colorspace": "acescg", "distortion": "undistorted", "variant": "main"},
           "version": "latest"}
    out.update(kw)
    return out


def reader():
    """The farm's own reader of a reference: the resolver (decision 0292)."""
    spec = importlib.util.spec_from_file_location("resolver", REPO / "comfyfarm" / "publish" / "resolver.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(NODE, "node isn't installed")
class Inputs(unittest.TestCase):
    def run_js(self, *cases):
        with tempfile.TemporaryDirectory() as tmp:
            harness, data = Path(tmp) / "harness.js", Path(tmp) / "cases.json"
            harness.write_text(HARNESS, encoding="utf-8")
            data.write_text(json.dumps(list(cases)), encoding="utf-8")
            out = subprocess.run([NODE, str(harness), str(SCRIPT), str(data)], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def ref(self, values, p=SEQ, label="Input"):
        return self.run_js(["inputReference", [values, label, p]])[0]

    # ------------------------------------------------------------ which inputs
    def test_which_inputs(self):
        said = self.run_js(*[["canBePlaceholder", [p]] for p in (
            SEQ, ONE, GARMENT, BODY, {"type": "file", "file_takes": "camera"}, {"type": "file", "file_takes": "file"},
            {"type": "text"}, {"type": "output_folder"})])
        self.assertEqual(said, [True, True, True, True, True, False, False, False])

    # ------------------------------------------------------------ A path
    def test_a_paths_frame(self):
        wants = self.run_js(*[["wantsFrame", [ONE, t]] for t in (
            "/rdo/a.%04d.exr 1001-1084", "/rdo/a.%04d.exr", "/rdo/a.####.exr", "/rdo/clip.mov", "/rdo/frames/",
            "/rdo/a.%04d.exr 1050", "/rdo/a.%04d.exr middle", "/rdo/still.exr", "", "publish: project=x")])
        self.assertEqual(wants, [True, True, True, True, True, False, False, False, False, False])
        self.assertEqual(self.run_js(["wantsFrame", [SEQ, "/rdo/a.%04d.exr 1001-1084"]])[0], False)   # takes all
        said = self.run_js(["pathValue", ["/rdo/a.%04d.exr 1001-1084", "middle", ""]],
                           ["pathValue", ["/rdo/a.%04d.exr 1001-1084", "number", "1050"]],
                           ["pathValue", ["/rdo/clip.mov", "last", ""]], ["pathValue", [" /rdo/x.exr ", None, ""]])
        self.assertEqual(said, ["/rdo/a.%04d.exr 1001-1084 middle", "/rdo/a.%04d.exr 1050", "/rdo/clip.mov last",
                                "/rdo/x.exr"])

    # ------------------------------------------------------------ A placeholder
    def test_the_reference_the_farm_reads(self):
        r = self.ref(rows())
        self.assertEqual(r, {"reference": "publish: project=drb3 sequence=306025 shot=306025_0430 type=plate "
                                          "name=mp01.acescg.undistorted.main version=latest"})
        words = reader().reference(r["reference"])
        self.assertEqual((words["project"], words["shot"], words["type"], words["name"], words["version"]),
                         ("drb3", "306025_0430", "plate", "mp01.acescg.undistorted.main", "latest"))

    def test_an_assets_and_a_sequences(self):
        asset = self.ref(rows(kind="asset", entity="prpLanterns", type="geometry.usd", template=None, mandatory=[],
                              name="model.main.cloth.A.hi", version=3), p=GARMENT, label="Garment")
        self.assertEqual(asset["reference"], "publish: project=drb3 asset=prpLanterns type=geometry.usd "
                                             "name=model.main.cloth.A.hi version=3")
        seq = self.ref(rows(kind="sequence", entity="306025"))
        self.assertTrue(seq["reference"].startswith("publish: project=drb3 sequence=306025 type=plate "))

    def test_an_empty_token_is_its_default_but_the_mandatory_ones(self):
        r = self.ref(rows(tokens={"element": "mp01", "colorspace": "acescg", "distortion": "undistorted"}))
        self.assertIn("name=mp01.acescg.undistorted.defVariant ", r["reference"])
        r = self.ref(rows(tokens={"element": "mp01"}))
        self.assertEqual(r["why"], "Input is A placeholder, and its colorspace and distortion are empty: the plate "
                                   "flow names every publish with them. Pick from the menus.")
        self.assertEqual(self.run_js(["defaultToken", ["instanceName"]])[0], "defInstancename")   # as Python's

    def test_versions_frames_and_files(self):
        one = self.ref(rows(version="approved", frame="middle", file="rgba"), p=ONE, label="Reference image")
        self.assertTrue(one["reference"].endswith(" version=approved frame=middle file=rgba"), one)
        number = self.ref(rows(version=12, frame="number", number="1050"), p=ONE, label="Reference image")
        self.assertTrue(number["reference"].endswith(" version=12 frame=1050"), number)
        cache = self.ref(rows(type="deformedGeometry.usd", template=None, name="anim.char01.body.A.hi",
                              frames="1001-1100"), p=BODY, label="Body")
        self.assertTrue(cache["reference"].endswith(" version=latest frames=1001-1100"), cache)
        words = reader().reference(cache["reference"])
        self.assertEqual(words["frames"], (1001, 1100))
        self.assertEqual(self.ref(rows(frames="1100-1001"), p=BODY, label="Body")["why"],
                         "Body: Frames is 1100-1001: it is the first and the last frame, 1001-1100. Empty: all of "
                         "them.")
        self.assertIn("Version is 0", self.ref(rows(version="0"))["why"])

    def test_what_it_lacks(self):
        self.assertEqual(self.ref(rows(show=""))["why"],
                         "Input is A placeholder, and its context names no show. Pick the Show.")
        self.assertEqual(self.ref(rows(entity=""))["why"], "Input is A placeholder, and its context names no asset, "
                                                           "sequence or shot. Pick one from the list.")
        self.assertEqual(self.ref(rows(type=""))["why"], "Input is A placeholder, and its Type is empty. Pick one.")
        self.assertEqual(self.ref(rows(template=None, mandatory=[], name=""))["why"],
                         "Input is A placeholder, and its Publish is empty. Pick one from its menu.")
        self.assertIn("its Only files named is a b", self.ref(rows(file="a b"))["why"])
        # An optional input left with no Type sends nothing.
        self.assertEqual(self.ref(rows(type=""), p=MASK, label="Mask"), {"reference": ""})
        self.assertEqual(self.ref(rows(type="", entity="", show=""), p=MASK, label="Mask"), {"reference": ""})

    def test_the_version_menu(self):
        publish = {"latest": 13, "approved": 12, "versions": [
            {"version": 14, "status": "ip", "by": "pdominik"}, {"version": 13, "status": "rev"},
            {"version": 12, "status": "apr", "by": "ana"}]}
        said, none, empty = self.run_js(["versionItems", [publish]], ["versionItems", [None]],
                                        ["versionItems", [{"versions": []}]])
        self.assertEqual(said, [["Latest (v013)", "latest"], ["Latest approved (v012)", "approved"],
                                ["v014 · in progress · pdominik", 14], ["v013 · pending review", 13],
                                ["v012 · approved · ana", 12]])
        self.assertEqual(none, [["Latest", "latest"], ["Latest approved", "approved"]])
        self.assertEqual(empty[1], ["Latest approved (none yet)", "approved"])

    def test_reads(self):
        found = {"ok": True, "source": {"type": "plate", "name": "mp01.acescg.undistorted.main", "version": 12,
                                        "status": "apr", "frames": "/rdo/x.%04d.exr 1001-1084"}}
        one = {"ok": True, "source": {**found["source"], "frames": "/rdo/x.%04d.exr 1042"}}
        usd = {"ok": True, "source": {"type": "geometry", "name": "main.hi.A.cloth", "version": 3, "status": "apr",
                                      "frames": "/rdo/ai_preprocess/cloth.usdc", "converted": True}}
        later = {"ok": True, "source": {**usd["source"], "flatten": {"to": "/rdo/ai_preprocess/cloth.usdc"}}}
        said = self.run_js(["readsText", [found]], ["readsText", [one]], ["readsText", [usd]],
                           ["readsText", [{"ok": False, "why": "No approved version yet."}]], ["readsText", [None]],
                           ["readsText", [later]])
        self.assertEqual(said, [
            {"text": "✓ plate mp01.acescg.undistorted.main v012 (approved) · 1001-1084 (84 frames)", "ok": True},
            {"text": "✓ plate mp01.acescg.undistorted.main v012 (approved) · frame 1042", "ok": True},
            {"text": "✓ geometry main.hi.A.cloth v003 (approved) · one file · an Alembic, read as the USD made of "
                     "it", "ok": True},
            {"text": "No approved version yet.", "ok": False}, {"text": "", "ok": True},
            {"text": "✓ geometry main.hi.A.cloth v003 (approved) · one file · an Alembic, made one USD on Tractor "
                     "before the job runs", "ok": True}])                              # decision 0307

    def test_the_asides_lines(self):
        ref = self.ref(rows(version="approved", frame="middle"), p=ONE)["reference"]
        said = self.run_js(["inputSummary", ["path", "/rdo/a.%04d.exr 1001-1084", "", SEQ]],
                           ["inputSummary", ["path", "/rdo/a.%04d.exr 1001-1084 middle", "", ONE]],
                           ["inputSummary", ["path", "/rdo/a.%04d.exr 1050", "", ONE]],
                           ["inputSummary", ["path", "", "", MASK]],
                           ["inputSummary", ["publish", ref, "", ONE]],
                           ["inputSummary", ["publish", "", "Input is A placeholder, and …", SEQ]])
        self.assertEqual(said, ["A path, as typed", "A path, its middle frame", "A path, frame 1050", "nothing",
                                "plate mp01.acescg.undistorted.main, Latest approved of 306025_0430, frame middle",
                                "nothing yet: see its Reads line"])

    def test_the_rows_a_form_starts_with(self):
        last = {"show": "bri3", "entity": "prpLanterns", "kind": "asset"}
        own = {"mode": "publish", "show": "drb3", "entity": "306025_0430", "kind": "shot", "type": "plate",
               "tokens": {"element": "mp01"}, "version": 12}
        fresh, mine, broken = self.run_js(["startRows", [None, last]], ["startRows", [own, last]],
                                          ["startRows", ["nonsense", None]])
        self.assertEqual((fresh["mode"], fresh["show"], fresh["entity"], fresh["kind"], fresh["type"]),
                         ("path", "bri3", "prpLanterns", "asset", ""))        # A path stays the default
        self.assertEqual((mine["mode"], mine["show"], mine["type"], mine["tokens"], mine["version"]),
                         ("publish", "drb3", "plate", {"element": "mp01"}, 12))
        self.assertEqual((broken["mode"], broken["show"], broken["version"]), ("path", "", "latest"))


    # ------------------------------------------------------------ an Automate's (decision 0300)
    def test_the_version_that_fired(self):
        said = self.run_js(*[["canBeFired", [p]] for p in (SEQ, ONE, MASK, GARMENT, BODY)])
        self.assertEqual(said, [True, True, True, False, False])      # an animation daily holds several instances
        said = self.run_js(["firedValue", [SEQ, "middle", ""]], ["firedValue", [ONE, "middle", ""]],
                           ["firedValue", [ONE, "number", "1050"]], ["firedValue", [ONE, None, ""]])
        self.assertEqual(said, ["fired", "fired middle", "fired 1050", "fired first"])
        for value in said:
            self.assertIsNotNone(reader().FIRED.match(value), value)       # as the trigger graph reads it
        lines = self.run_js(["inputSummary", ["fired", "fired", "", SEQ]],
                            ["inputSummary", ["fired", "fired middle", "", ONE]],
                            ["inputSummary", ["fired", "fired 1050", "", ONE]])
        self.assertEqual(lines, ["The Version that fired, its frames", "The Version that fired, its middle frame",
                                 "The Version that fired, frame 1050"])

    def test_a_current_context(self):
        current = rows(show="", entity="", kind="", current=True, version="approved")
        r = self.ref(current)
        self.assertEqual(r, {"reference": "publish: type=plate name=mp01.acescg.undistorted.main version=approved"})
        fired = {"show": "drb3", "sequence": "306025", "shot": "306025_0430"}
        words = reader().reference(reader().in_context(r["reference"], fired))   # the trigger graph's
        self.assertEqual((words["project"], words["shot"], words["name"]),
                         ("drb3", "306025_0430", "mp01.acescg.undistorted.main"))
        self.assertIn("would be the same version on every shot", self.ref({**current, "version": 12})["why"])
        self.assertEqual(self.ref({**current, "type": ""}, p=MASK, label="Mask"), {"reference": ""})
        self.assertEqual(self.ref({**current, "type": ""})["why"],
                         "Input is A placeholder, and its Type is empty. Pick one.")
        line = self.run_js(["inputSummary", ["publish", r["reference"], "", SEQ]])[0]
        self.assertEqual(line, "plate mp01.acescg.undistorted.main, Latest approved of the shot of the Version that "
                               "fired")

    def test_an_automates_input_read_back(self):
        said = self.run_js(*[["rowsOf", [v]] for v in (
            "fired", "fired middle", "fired 1050", "/rdo/a.%04d.exr 1001-1084 last", "/rdo/a.exr", "", None,
            "publish: type=plate name=mp01.acescg.undistorted.main version=approved frame=last",
            "publish: project=bri3 asset=prpLanterns type=geometry.usd name=model.main.cloth.A.hi version=v3 "
            "frames=1001-1100 file=cloth")])
        fired, middle, number, word, path, empty, none, current, custom = said
        self.assertEqual(fired, {"mode": "fired", "fframe": "first", "fnumber": ""})
        self.assertEqual((middle["fframe"], number["fframe"], number["fnumber"]), ("middle", "number", "1050"))
        self.assertEqual(word, {"mode": "path", "path": "/rdo/a.%04d.exr 1001-1084", "pframe": "last", "pnumber": ""})
        self.assertEqual((path["path"], path["pframe"]), ("/rdo/a.exr", "first"))
        self.assertEqual((empty, none), (None, None))
        self.assertEqual((current["mode"], current["ctx"], current["show"], current["type"], current["name"],
                          current["version"], current["frame"]),
                         ("publish", "current", "", "plate", "mp01.acescg.undistorted.main", "approved", "last"))
        self.assertEqual((custom["ctx"], custom["show"], custom["kind"], custom["entity"], custom["version"],
                          custom["frames"], custom["file"]),
                         ("custom", "bri3", "asset", "prpLanterns", 3, "1001-1100", "cloth"))

    # ------------------------------------------------------------ typed or picked (decision 0332)
    def test_a_typed_token_no_publish_of_the_listed_shot_has(self):
        """Peter, 14 December: an Automate on a sequence lists one shot's publishes, and couldn't be saved with what
        the other shots publish. Typed, the reference names it all the same, and the trigger graph reads it."""
        typed = rows(show="", entity="", kind="", current=True, typed=True, type="precomp",
                     template="{step}.{variant}.{name}.{part}", mandatory=["step", "variant", "name", "part"],
                     tokens={"step": "anim", "variant": "main", "name": "layout", "part": "main"})
        r = self.ref(typed)
        self.assertEqual(r, {"reference": "publish: type=precomp name=anim.main.layout.main version=latest"})
        fired = {"show": "bri3", "sequence": "301011", "shot": "301011_0070"}
        words = reader().reference(reader().in_context(r["reference"], fired))
        self.assertEqual((words["shot"], words["type"], words["name"]), ("301011_0070", "precomp",
                                                                        "anim.main.layout.main"))

    def test_a_typed_field_says_to_type_what_it_lacks(self):
        typed = rows(current=True, typed=True, show="", entity="", kind="")
        r = self.ref({**typed, "tokens": {"element": "mp01", "colorspace": "acescg"}})
        self.assertEqual(r["why"], "Input is A placeholder, and its distortion is empty: the plate flow names every "
                                   "publish with it. Type it, or pick from the list.")
        r = self.ref({**typed, "tokens": {"element": "mp01"}})
        self.assertTrue(r["why"].endswith("names every publish with them. Type them, or pick from the lists."))
        r = self.ref({**typed, "template": None, "mandatory": [], "type": "notAFlow", "name": ""})
        self.assertEqual(r["why"], "Input is A placeholder, and its Publish is empty. Type its name, or pick it from "
                                   "the list.")
        self.assertEqual(self.ref({**typed, "template": None, "mandatory": [], "type": "notAFlow", "name": "old_one"}),
                         {"reference": "publish: type=notAFlow name=old_one version=latest"})
        self.assertIn("Pick from the menus.", self.ref(rows(tokens={"element": "mp01"}))["why"])      # Submit's

    def test_a_typed_token_is_one_word_without_a_dot(self):
        typed = rows(current=True, typed=True, show="", entity="", kind="")
        r = self.ref({**typed, "tokens": {"element": "mp01", "colorspace": "aces.cg", "distortion": "undistorted"}})
        self.assertEqual(r["why"], "Input: its colorspace is aces.cg: a token is one word of letters, digits, _ and "
                                   "-. The plate flow puts the dots between its tokens.")
        for odd in ("a b", "-a", "a;b", "$(x)"):
            said = self.ref({**typed, "tokens": {"element": odd, "colorspace": "acescg", "distortion": "undist"}})
            self.assertIn(f"its element is {odd}:", said["why"], odd)
        fine = self.ref({**typed, "tokens": {"element": "mp_01-b", "colorspace": "acescg", "distortion": "undist"}})
        self.assertEqual(fine["reference"], "publish: type=plate name=mp_01-b.acescg.undist.defVariant version=latest")

    def test_a_typed_fields_list(self):
        menu, empty = self.run_js(["tokenMenu", [["main"], ["alt", "main", "primary"]]], ["tokenMenu", [None, None]])
        self.assertEqual((menu, empty), (["main", "alt", "primary"], []))       # what fits first, then the rest
        steps = ["comp", "lighting", "precomp", "roto"]
        nothing, picked, typed, none, case = self.run_js(
            ["comboRows", [steps, ""]], ["comboRows", [steps, "Roto"]], ["comboRows", [steps, "comp"]],
            ["comboRows", [steps, "anim"]], ["comboRows", [steps, "  LIGHT"]])
        self.assertEqual(nothing, {"rows": steps, "more": 0, "none": False})
        self.assertEqual(picked["rows"], steps)                                 # a value picked: the list whole
        self.assertEqual(typed["rows"], steps)                                  # comp is one of them, whole
        self.assertEqual(none, {"rows": steps, "more": 0, "none": True})        # typed stays, the values to pick too
        self.assertEqual(case["rows"], ["lighting"])
        first = self.run_js(["comboRows", [["gaussianSplattingTraining", "plate", "plateBundle"], "plat"]])[0]
        self.assertEqual(first["rows"], ["plate", "plateBundle", "gaussianSplattingTraining"])   # its start first
        many = self.run_js(["comboRows", [[f"t{i}" for i in range(70)], "t", 60]])[0]
        self.assertEqual((len(many["rows"]), many["more"]), (60, 10))

    def test_a_type_typed(self):
        flows = ["plate", "precomp", "geometry.usd"]
        said = self.run_js(["typeTyped", [" Precomp ", flows]], ["typeTyped", ["GEOMETRY.USD", flows]],
                           ["typeTyped", ["myOwn", flows]], ["typeTyped", ["", flows]], ["typeTyped", ["plate", None]])
        self.assertEqual(said, ["precomp", "geometry.usd", "myOwn", "", "plate"])

    def test_an_automates_rows_start(self):
        kept = {"mode": "fired", "ctx": "custom", "fframe": "last", "path": "/rdo/a.exr"}
        mine, fresh = self.run_js(["startRows", [kept, None]], ["startRows", [None, None]])
        self.assertEqual((mine["mode"], mine["ctx"], mine["fframe"], mine["path"]), ("fired", "custom", "last",
                                                                                    "/rdo/a.exr"))
        self.assertEqual((fresh["mode"], fresh["ctx"], fresh["fframe"]), ("path", "current", "first"))

class ThePage(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")
        self.js = SCRIPT.read_text(encoding="utf-8")

    def test_the_page_loads_it_and_the_farm_serves_it(self):
        self.assertIn('<script src="/inputs.js"></script>', self.html)
        self.assertLess(self.html.index('<script src="/inputs.js"></script>'), self.html.index("function renderForm()"))
        app = (REPO / "comfyfarm" / "manager" / "app.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/inputs.js", include_in_schema=False)', app)

    def test_every_input_that_can_be_one_has_its_rows(self):
        self.assertIn("if (canBePlaceholder(p)) state.inputs[p.name] = inputSlot(wf, p,", self.html)
        self.assertIn("let v = state.inputs?.[p.name] ? state.inputs[p.name].value()", self.html)   # what Submit sends
        self.assertIn('<span class="lbl">At submit, the farm looks up</span>', self.html)

    def test_a_placeholder_naming_nothing_stops_the_preview_and_submit(self):
        self.assertEqual(self.html.count("inputErrors()"), 3)      # defined, the preview, Submit

    def test_a_link_or_a_carried_path_is_a_path(self):
        self.assertIn('state.inputs?.[seqP.name]?.setMode("path");', self.html)     # a ShotGrid Version's link
        self.assertIn('state.inputs?.[p.name]?.setMode("path");', self.html)        # another workflow's path

    def test_the_farms_calls(self):
        self.assertIn('api("/api/v1/shotgrid/published?" + qs.toString())', self.js)        # the menus (0293)
        self.assertIn('api("/api/v1/placeholders/lookup", { method: "POST"', self.js)        # Reads (0295)
        self.assertIn('destFields(px, { show: s.show, shot: s.entity, kind: s.kind }, {}, "Asset, sequence or shot")',
                      self.js)                                                             # Publish to's field (0242)

    def test_the_automate_tab_uses_the_same_rows(self):                 # decision 0300
        auto = (STATIC / "automate.js").read_text(encoding="utf-8")
        self.assertIn("const slot = inputSlot(wf, p, changed, {", auto)
        self.assertIn('prefix: "ax_", pathId: "ap_" + p.name, key: AUTO_IN_KEY, fired: canBeFired(p), current: true,',
                      auto)
        self.assertIn('data-field="inputs.${esc(p.name)}"', self.js)       # the farm's problems are said under it
        self.assertIn("sampleChanged()", self.js)

    def test_the_automate_tabs_type_and_tokens_are_typed_or_picked(self):   # decision 0332
        auto = (STATIC / "automate.js").read_text(encoding="utf-8")
        self.assertIn("typed: true,", auto)
        self.assertNotIn("typed: true", self.html)                         # Submit's stay menus: its shot is the one
        self.assertIn("if (o.typed) { drawTyped(); return; }", self.js)
        self.assertIn('role="combobox" aria-autocomplete="list"', self.js)
        self.assertIn("const stale = o.typed ? [] :", self.js)             # a typed token is never let go
        self.assertIn("if (!o.typed || fillEmpty)", self.js)               # nor a field the artist emptied filled
        self.assertIn("&& !current() && !o.typed) {", self.js)             # nor a typed type dropped
        self.assertIn("if (document.activeElement !== inp && inp.value !== said) inp.value = said;", self.js)
        self.assertIn(".combo.tokc", self.html)

    def test_batch_keeps_paths(self):
        batch = (STATIC / "batch.js").read_text(encoding="utf-8")
        self.assertNotIn("inputSlot", batch)


if __name__ == "__main__":
    unittest.main()
