"""The Automate tab's Daiquiri Automates (comfyfarm.shotgrid.automate, comfyfarm.manager.automates,
decision 0084): the options the farm writes for Daiquiri's shell and what they refuse, which
workflows can run from a status flip, the Automate's fields from the form, whether it would
fire for a Version, and the endpoints, against a stand-in ShotGrid. Nothing here writes to
ShotGrid, and nothing is queued."""

from __future__ import annotations

import ast
import shlex
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.manager import automates as AUT
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.events import EventBus
from comfyfarm.manager.farm import Farm, FarmError
from comfyfarm.definitions import DefinitionRegistry, ParamError
from comfyfarm.shotgrid import ShotGrid
from comfyfarm.shotgrid import automate as A

REPO = Path(__file__).resolve().parent.parent
GRAPH = "/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/comfyfarm_trigger"
HOUDINI_GRAPH = "/rdo/bank/comfy_farm/graphs/comfyfarm_houdini/comfyfarm_houdini"
SITE = "https://rodeofx.shotgrid.autodesk.com"
STEPS = [{"id": 1, "code": "Ingest", "short_name": "ingest", "entity_type": "Project"},
         {"id": 2, "code": "Compositing", "short_name": "comp", "entity_type": "Shot"},
         {"id": 3, "code": "Roto", "short_name": "roto", "entity_type": "Shot"}]
SEQS = [{"code": "301011", "shots": 19, "names": [f"301011_{n:04d}" for n in range(10, 200, 10)]},
        {"code": "302065", "shots": 2, "names": ["302065_0010", "302065_0020"]}]
PUBLISH = {"why": None, "steps": ["comp", "roto", "prep"], "step": "comp", "templates": ["_global/default", "alpha"],
           "labels": {}, "template": "_global/default", "dry_run": False}


def png(w: int = 8, h: int = 6) -> bytes:
    raw = b"".join(b"\x00" + b"\x40\x40\x40" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def registry() -> DefinitionRegistry:
    if not hasattr(registry, "cached"):
        registry.cached = DefinitionRegistry(REPO / "workflows")    # the manager's view of them
    return registry.cached


def spec(**kw) -> dict:
    return {"show": "bri3", "statuses": ["apr", "psh"], "steps": [1], "publish_type": "plate", "scope": "sequences",
            "sequences": ["301011"], "shots": [], "context_type": "", "tokens": "", "workflow": "sam3_mask",
            "params": {"prompt": "people"}, "publish": False, "publish_step": "", "template": "",
            "publish_description": "", "dry_run": False, "name": "", "description": "", "inputs": {},
            "outputs": None, "dispatch_template": None, **kw}


def build(**kw) -> dict:
    s = spec(**{k: v for k, v in kw.items() if k in spec()})
    wf = registry().workflows.get(s["workflow"])
    return A.build(s, wf, show="bri3", graph=kw.get("graph", GRAPH), user="pdominik",
                   statuses=["apr", "psh", "rev"], steps=STEPS, seqs=SEQS, publish=kw.get("publish_info", PUBLISH),
                   why_not=kw.get("why_not"), shots_total=21, asked=kw.get("asked"))


def asked(**kw) -> dict:
    """What the manager checked of a publish by the farm's own graph (Publisher.asked_of_graph)."""
    return {"outputs": None, "dispatch_template": None, "problems": [], **kw}


NUKE = {"graph": "nuke", "step": "comp", "variant": "Main"}
HOUDINI = {"graph": "houdini", "step": "cfx", "variant": "clothSim", "options": {"hdri": "studio, soft", "sss": "1.0"}}


def fields_with_problems(b: dict) -> list[str]:
    return [p["field"] for p in b["problems"]]


class Options(unittest.TestCase):
    """What Daiquiri pastes into a shell: written by the farm, plain text, read back as written."""

    def test_the_options_the_graph_takes(self):
        self.assertEqual(A.graph_options("sam3_mask"), ("--workflow sam3_mask", ["--workflow", "sam3_mask"]))
        opts, words = A.graph_options("sam3_mask", {"prompt": "people", "threshold": 0.4, "invert": True},
                                      publish=True, publish_params={"step": "roto"}, dry_run=True)
        self.assertEqual(opts, "--workflow sam3_mask --params \"{'prompt': 'people', 'threshold': 0.4, 'invert': True}\" "
                               "--publish --publishParams \"{'step': 'roto'}\" --dryRun")
        self.assertEqual(shlex.split(opts), words)
        # The graph reads each dict with ast.literal_eval (Python 2.7 and 3): the values come back as they went in.
        self.assertEqual(ast.literal_eval(words[3]), {"prompt": "people", "threshold": 0.4, "invert": True})
        self.assertEqual(ast.literal_eval(words[6]), {"step": "roto"})
        self.assertEqual(A.graph_options("w", publish=True)[0], "--workflow w --publish")

    def test_what_a_shell_would_read_is_refused(self):
        for bad in ('people"; rm -rf ~; echo "', "people'", "$(id)", "`id`", "a\\b", "a;b", "a|b", "a&b", "a<b", "a>b",
                    "{x}", "two\nlines", "tab\there", "café", "\x00"):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                A.graph_options("sam3_mask", {"prompt": bad})
        for name in ("-rf", "a b", "a;b", "", "$x"):
            with self.subTest(workflow=name), self.assertRaises(ValueError):
                A.graph_options(name)
        with self.assertRaises(ValueError):
            A.graph_options("w", {"a b": 1})                       # a param's name
        with self.assertRaises(ValueError):
            A.graph_options("w", {"n": float("inf")})
        with self.assertRaises(ValueError) as e:
            A.graph_options("w", publish=True, publish_params={"stepp": "comp"})
        self.assertIn("show, shot, kind, step, template, description, dry_run", str(e.exception))
        with self.assertRaises(ValueError):
            A.graph_options("w", publish=False, publish_params={"step": "comp"})

    def test_a_publish_by_the_farms_graph_says_more(self):
        """Its outputs and its Dispatch template (decision 0323): dicts of plain values in the same literal."""
        pp = {"step": "roto", "outputs": {"frames": {"tokens": {"name": "mask"}}, "depth": False},
              "dispatch_template": {**HOUDINI, "frame_range": "1001-1010", "chunk_size": 5, "latest_workfile": True}}
        opts, words = A.graph_options("sam3_mask", {"prompt": "people"}, publish=True, publish_params=pp)
        self.assertEqual(opts, "--workflow sam3_mask --params \"{'prompt': 'people'}\" --publish --publishParams "
                               "\"{'step': 'roto', 'outputs': {'frames': {'tokens': {'name': 'mask'}}, 'depth': "
                               "False}, 'dispatch_template': {'graph': 'houdini', 'step': 'cfx', 'variant': "
                               "'clothSim', "
                               "'options': {'hdri': 'studio, soft', 'sss': '1.0'}, 'frame_range': '1001-1010', "
                               "'chunk_size': 5, 'latest_workfile': True}}\"")
        self.assertEqual(shlex.split(opts), words)
        self.assertEqual(ast.literal_eval(words[6]), pp)                    # as the graph reads it, 2.7 and 3
        self.assertEqual(A.options_of(opts)["publish_params"], pp)
        for bad, why in (({"step": {"a": 1}}, "publishParams' step is one value"),
                         ({"outputs": "frames"}, "publishParams' outputs is a dict"),
                         ({"dispatch_template": ["nuke"]}, "publishParams' dispatch_template is a dict"),
                         ({"outputs": {"a": {"b": {"c": {"d": 1}}}}}, "a dict within too many"),
                         ({"outputs": {"fra mes": False}}, "isn't a name"),
                         ({"dispatch_template": {**NUKE, "description": "it's"}}, "Daiquiri's shell would read"),
                         ({"dispatch_template": {**NUKE, "options": {"a": None}}}, "a value can't be NoneType"),
                         ({"dispatch_template": {**NUKE, "options": {"a": "$(id)"}}}, "Daiquiri's shell would read")):
            with self.subTest(publish_params=bad), self.assertRaises(ValueError) as e:
                A.graph_options("sam3_mask", publish=True, publish_params=bad)
            self.assertIn(why, str(e.exception))

    def test_where_a_value_of_them_is_wrong_is_said(self):
        self.assertIsNone(A.unsafe_within({**HOUDINI, "chunk_size": 3, "disable_daily": True}, "Dispatch template"))
        self.assertIsNone(A.unsafe_within({"frames": {"tokens": {"name": "mask"}}, "depth": False}, "An output"))
        for value, what, says in (
                ({**NUKE, "description": "it's done"}, "Dispatch template", "Dispatch template's description has '"),
                ({**NUKE, "options": {"hdri": "a;b"}}, "Dispatch template", "Dispatch template's option hdri has ;"),
                ({"frames": {"tokens": {"name": "ma`sk"}}}, "An output", "The frames output's name has `"),
                ({"frames": {"tokens": {"na me": "mask"}}}, "An output", "An output has the name 'na me'"),
                ({**NUKE, "variant": "café"}, "Dispatch template", "Dispatch template's variant has é")):
            with self.subTest(value=value):
                self.assertIn(says, A.unsafe_within(value, what))

    def test_text_people_write_is_allowed(self):
        for ok in ("people", "red car, person (left) + dog: 50%!", "a/b_c-d.e [x] = y? #1 @ *"):
            with self.subTest(value=ok):
                self.assertIsNone(A.unsafe(ok, "Prompt"))
                opts, words = A.graph_options("sam3_mask", {"prompt": ok})
                self.assertEqual(ast.literal_eval(words[3]), {"prompt": ok})

    def test_why_a_text_is_refused_reads_for_an_artist(self):
        self.assertIn("Prompt has ; which Daiquiri's shell would read as a command", A.unsafe("a;b", "Prompt")
                      .replace(",", ""))
        self.assertIn("isn't plain ASCII", A.unsafe("café", "Prompt"))
        self.assertIn("on more than one line", A.unsafe("a\nb", "Prompt"))

    def test_shell_safe(self):
        self.assertTrue(A.shell_safe("--workflow w", ["--workflow", "w"]))
        self.assertFalse(A.shell_safe("--workflow w; id", ["--workflow", "w;", "id"]))
        self.assertFalse(A.shell_safe("--workflow w", ["--workflow", "x"]))
        self.assertFalse(A.shell_safe('--params "{', ["--params", "{"]))

    def test_the_module_needs_only_the_standard_library(self):
        """A DCC's Python (a Houdini node) may write the same options with it. It reads a placeholder with the farm's
        resolver (decision 0300), which needs only the standard library too (tests.test_layout)."""
        tree = ast.parse((REPO / "comfyfarm/shotgrid/automate.py").read_text(encoding="utf-8"))
        imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                    for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import) else [n])}
        self.assertEqual(sorted(imported - set(sys.stdlib_module_names) - {"__future__", "publish"}), [])
        farm = [(n.module, [a.name for a in n.names]) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                and n.level]
        self.assertEqual(farm, [("publish", ["resolver"])])


class DispatchRows(unittest.TestCase):
    """The same options as a dispatch_graph_rdo's Graph Options rows (Houdini, decision 0087)."""

    def test_rows_from_words(self):
        _, words = A.graph_options("sam3_mask", {"prompt": "people"}, publish=True, publish_params={"step": "roto"},
                                   dry_run=True)
        self.assertEqual(A.dispatch_pairs(words), [["workflow", "sam3_mask"], ["params", "{'prompt': 'people'}"],
                                                   ["publish", ""], ["publishParams", "{'step': 'roto'}"],
                                                   ["dryRun", ""]])
        self.assertEqual(A.dispatch_pairs(["--workflow", "x", "--publish"]), [["workflow", "x"], ["publish", ""]])
        with self.assertRaises(ValueError):
            A.dispatch_pairs(["workflow", "x"])


class Eligible(unittest.TestCase):
    """Which of the repo's workflows can run from a status flip: any with an input, since each input is the Version
    that fired, a placeholder or a path (decision 0300); not a prompt alone, a texture set, or one kept out."""

    def why(self, name, provider=None, refused=None):
        return A.runs_from_a_flip(registry().workflows[name], provider, refused)

    def test_the_repos_workflows(self):
        for name in ("sam3_mask", "birefnet_comfy", "multimatte", "depth_anything3_raw",
                     "flux2_klein_edit",                  # one image: the Version's frame is picked (fired middle)
                     "ltx25_layout_render",               # its Reference frame is a placeholder or a path
                     "nedo_cloth"):                       # geometry and a cache: placeholders or paths
            self.assertIsNone(self.why(name), name)
        self.assertIn("textures", self.why("chord_pbr"))
        self.assertIn("shotgrid: false", self.why("da3_shot_camera"))
        self.assertEqual(self.why("sam3_mask", refused="not on bri3"), "not on bri3")

    def test_an_outside_providers_workflows_can_run_from_a_flip(self):
        """Decision 0090: the policy, the cap and the farm's yes stand between a flip and the money, so the
        provider is no longer a reason. The other rules still hold: a prompt-only one (decision 0300: a still may)."""
        from comfyfarm import catalog as C
        for name in ("ltx_alpha_griptape", "kling_o3_pro_edit_fal"):          # a clip in, named input
            wf = registry().workflows[name]
            self.assertIsNotNone(wf.cost)
            self.assertIsNone(A.runs_from_a_flip(wf, C.current().providers.get(wf.provider)), name)
        self.assertIsNone(self.why("nano_banana2_edit_fal"))                   # an image edit: its frame is picked
        self.assertIn("takes no input", self.why("nano_banana2_fal"))          # text to image: no Version in it
        self.assertEqual(self.why("ltx_alpha_griptape", refused="Show bri3 isn't cleared to send work to "
                                                                  "Griptape Cloud"),
                         "Show bri3 isn't cleared to send work to Griptape Cloud")     # the policy still decides

    def test_the_form_leaves_out_the_input_and_the_output_folder(self):
        names = [p["name"] for p in A.form_params(registry().workflows["sam3_mask"])]
        self.assertEqual(names, ["prompt", "threshold"])


class Inputs(unittest.TestCase):
    """Each input of an Automate is the Version that fired it, a placeholder or a path (decision 0300): what --params
    says of each, and what the form can't give."""

    def problems(self, b):
        return {p["field"]: p["text"] for p in b["problems"]}

    def test_the_main_input_left_empty_is_the_version_as_before(self):
        b = build()
        self.assertEqual((b["ok"], b["inputs"], b["input_param"]), (True, {}, "input"))
        self.assertEqual(b["options"], "--workflow sam3_mask --params \"{'prompt': 'people'}\"")   # as before 0300
        self.assertEqual(build(inputs={"input": "fired"})["options"], b["options"])

    def test_a_placeholder_on_the_main_input(self):
        current = "publish: type=plate name=mp01.acescg.undistorted.main version=approved"
        b = build(inputs={"input": current})
        self.assertEqual((b["ok"], b["input_param"]), (True, "input"))      # params give it: no --inputParam
        self.assertIn(f"'input': '{current}'", b["options"])
        self.assertNotIn("--inputParam", b["options"])
        custom = "publish: project=bri3 asset=chrHero type=precomp name=comp.primary.keyframe.main version=7"
        self.assertTrue(build(inputs={"input": custom})["ok"])               # a number: the same on every shot
        path = "/rdo/shows/bri3/plates/x.%04d.exr 1001-1084"
        self.assertEqual(build(inputs={"input": path})["params"]["input"], path)

    def test_one_image_names_its_frame(self):
        b = build(workflow="flux2_klein_edit", params={"prompt": "dusk"}, inputs={"input": "fired middle"})
        self.assertEqual((b["ok"], b["params"]["input"]), (True, "fired middle"), b["problems"])
        b = build(workflow="flux2_klein_edit", params={"prompt": "dusk"}, inputs={"input": "fired"})
        self.assertIn("pick which frame of the Version that fired", self.problems(b)["inputs.input"])
        b = build(workflow="flux2_klein_edit", params={"prompt": "dusk"})     # no default: which frame?
        self.assertIn("Input image is required", self.problems(b)["inputs.input"])
        b = build(workflow="flux2_klein_edit", params={"prompt": "dusk"}, inputs={"input": "fired 1042"})
        self.assertEqual(b["params"]["input"], "fired 1042")
        b = build(inputs={"input": "fired middle"})                           # sam3 reads every frame
        self.assertIn("a frame is for an input of one image", self.problems(b)["inputs.input"])
        b = build(inputs={"input": "fired centre"})
        self.assertIn("isn't the Version that fired with a frame", self.problems(b)["inputs.input"])

    def test_nedo_from_an_animation_daily(self):
        """Peter's case (10 December): the cloth is the character's, the body the shot's animation, and the outputs
        go to the shot of the Version that fired. Neither input can be that Version."""
        garment = "publish: project=bri3 asset=chrHero type=geometry.usd name=model.main.cloth.A.hi version=approved"
        body = "publish: type=deformedGeometry.usd name=animation.char01.body.A.hi version=latest frames=1001-1100"
        b = build(workflow="nedo_cloth", params={}, inputs={"garment": garment, "body": body})
        self.assertEqual((b["ok"], b["input_param"]), (True, "none"), b["problems"])
        self.assertEqual(b["inputs"], {"garment": garment, "body": body})
        self.assertIn("--inputParam none", b["options"])                     # the graph gives the Version to none
        self.assertEqual(A.options_of(b["options"])["params"], {"garment": garment, "body": body})
        b = build(workflow="nedo_cloth", params={}, inputs={"garment": "fired", "body": body})
        self.assertIn("an animation daily holds several instances", self.problems(b)["inputs.garment"])
        b = build(workflow="nedo_cloth", params={}, inputs={"body": body})
        self.assertIn("Garment is required", self.problems(b)["inputs.garment"])

    def test_what_a_placeholder_cant_say(self):
        def why(text, **kw):
            return self.problems(build(inputs={"input": text}, **kw)).get("inputs.input", "")
        self.assertIn("same version on every shot", why("publish: type=plate name=x version=3"))
        self.assertIn("From the job above is Houdini's", why("publish: project=bri3 asset=a type=precomp name=x "
                                                             "version=job job=w:v1"))
        self.assertIn("without project=", why("publish: shot=301011_0070 type=plate name=x"))
        self.assertIn("doesn't say which publish", why("publish: type=plate"))
        self.assertIn("Frame is for an input of one image", why("publish: type=plate name=x frame=first"))
        self.assertIn("which Daiquiri's shell would read", why("publish: type=plate name=x;rm"))
        self.assertEqual(why("publish: type=plate name=x version=approved frames=1001-1010"), "")

    def test_a_prompt_is_not_an_input(self):
        b = build(params={"prompt": "fired"})
        self.assertEqual((b["ok"], b["params"]["prompt"], b["input_param"]), (True, "fired", "input"))

    def test_the_form_read_back_has_its_inputs_apart(self):
        body = "publish: type=deformedGeometry.usd name=animation.char01.body.A.hi version=latest"
        b = build(workflow="nedo_cloth", params={"fabric": "medium"}, inputs={"garment": "/r/cloth.usd", "body": body})
        fields = {**b["fields"], "project": {"type": "Project", "id": 1}}
        back = A.split_inputs(A.spec_of(fields, "bri3"), registry().workflows["nedo_cloth"])
        self.assertEqual(back["inputs"], {"garment": "/r/cloth.usd", "body": body})
        self.assertEqual(back["params"], {k: v for k, v in b["params"].items() if k not in back["inputs"]})


class Context(unittest.TestCase):
    def test_sequences_from_shot_names(self):
        shots = [{"code": "301011_0010"}, {"code": "301011_0020"}, {"code": "dev_bramoul_010"}, {"code": "loose"}]
        self.assertEqual(A.sequences(shots), [{"code": "301011", "shots": 2, "names": ["301011_0010", "301011_0020"]},
                                              {"code": "dev_bramoul", "shots": 1, "names": ["dev_bramoul_010"]}])

    def test_daiquiris_context(self):
        self.assertEqual(A.context_of("bri3", []), "bri3")
        self.assertEqual(A.context_of("bri3", ["301011", "302065"]), "301011_ 302065_")
        self.assertTrue(A.matches("301011_ 302065_", "301011_0070", "bri3"))
        self.assertFalse(A.matches("301011_ 302065_", "3010110_0070", "bri3"))
        self.assertFalse(A.matches("301011_", "303046_0010", "bri3"))
        self.assertTrue(A.matches("bri3", "303046_0010", "bri3"))                  # the whole show, by its name
        self.assertFalse(A.matches("dev_ !-dev_bramoul", "dev_bramoul_010", "x"))  # Daiquiri's leave-out
        self.assertTrue(A.matches("dev_ !-dev_bramoul", "dev_0010", "x"))
        self.assertFalse(A.matches("", "dev_0010", "x"))

    def test_picked_shots(self):                                   # decision 0202
        self.assertEqual(A.context_of("bri3", ["301011", "302065"], ["301011_0070", "301011_0010"]),
                         "301011_0070$ 301011_0010$ 302065_")
        self.assertEqual(A.context_of("bri3", ["301011"], ["302065_0010"]), "301011_")    # not of a picked sequence
        context = "301011_0070$ 302065_"
        self.assertTrue(A.matches(context, "301011_0070", "bri3"))
        self.assertFalse(A.matches(context, "301011_00700", "bri3"))
        self.assertFalse(A.matches(context, "301011_0070b", "bri3"))
        self.assertFalse(A.matches(context, "301011_0080", "bri3"))
        self.assertTrue(A.matches(context, "302065_0990", "bri3"))
        self.assertEqual(A.sequence_of("dev_bramoul_010"), "dev_bramoul")


class Built(unittest.TestCase):
    def test_the_automates_fields(self):
        b = build()
        self.assertEqual(b["problems"], [])
        self.assertTrue(b["ok"])
        self.assertEqual(b["fields"], {
            "code": "AI Farm - SAM3 mask - people", "description": "", "project": "bri3", "sg_status_list": "apr",
            "sg_trigger_status": "apr,psh", "sg_trigger_steps": [{"type": "Step", "id": 1, "name": "Ingest"}],
            "sg_publish_type": "plate", "sg_trigger_context": "301011_", "sg_context_type": "",
            "sg_publishflow_tokens": "", "sg_process": GRAPH,
            "sg_options": "--workflow sam3_mask --params \"{'prompt': 'people'}\"", "sg_step": None,
            "sg_job_owner": "pdominik", "sg_watchers": [], "tags": []})
        self.assertEqual(b["shots"], 19)
        self.assertEqual(b["command"], f'dispatchGraph {GRAPH} --step <the daily\'s step> --description '
                                       f'"<Daiquiri\'s notice>" --versionId <the Version> --sgEventId <the event> '
                                       f"--workflow sam3_mask --params \"{{'prompt': 'people'}}\"")
        self.assertEqual(b["notes"], ["Nothing is published back to ShotGrid, so it can't trigger itself."])

    def test_on_picked_shots(self):                                # decision 0202
        b = build(sequences=["301011", "302065"], shots=["301011_0070", "301011_0010"])
        self.assertEqual(b["problems"], [])
        self.assertEqual(b["fields"]["sg_trigger_context"], "301011_0070$ 301011_0010$ 302065_")
        self.assertEqual(b["shots"], 4)                                    # two picked, and all 2 of 302065
        b = build(sequences=["301011"], shots=["301011_0075", "302065_0010", "301011_0010;id"])
        self.assertEqual([p["text"] for p in b["problems"]],
                         ["301011_0075 isn't one of 301011's shots in ShotGrid.",
                          "302065_0010 isn't a shot of a picked sequence.",
                          "301011_0010;id isn't a shot of a picked sequence."])
        b = build(scope="show", shots=["301011_0070"])                     # the whole show: no shots picked
        self.assertEqual((b["problems"], b["fields"]["sg_trigger_context"]), ([], "bri3"))

    def test_defaults_stay_out_of_the_options(self):
        b = build(params={"prompt": "people", "threshold": "0.5"})          # sam3_mask's default threshold
        self.assertEqual(b["params"], {"prompt": "people"})
        b = build(params={"prompt": "people", "threshold": "0.35"})
        self.assertEqual(b["params"], {"prompt": "people", "threshold": 0.35})

    def test_what_stops_it(self):
        b = build(statuses=[], steps=[], publish_type="", sequences=[], params={})
        self.assertEqual(fields_with_problems(b), ["statuses", "steps", "publish_type", "sequences", "params.prompt"])
        self.assertFalse(b["ok"])
        b = build(statuses=["zzz"], steps=[99], publish_type="plate;id", sequences=["999999", "a.*"],
                  context_type="Camera", tokens="a;b")
        self.assertEqual(fields_with_problems(b), ["statuses", "steps", "publish_type", "sequences", "sequences",
                                                   "context_type", "tokens"])
        b = build(params={"prompt": "people$(id)", "nope": 1})
        self.assertEqual(fields_with_problems(b), ["params.nope", "params.prompt"])
        self.assertNotIn("$", b["options"])
        b = build(params={"prompt": "people", "threshold": "2"})            # above its max
        self.assertEqual(fields_with_problems(b), ["params.threshold"])
        b = build(name='AI Farm "x"', description="two\nlines")
        self.assertEqual(fields_with_problems(b), ["name", "description"])
        b = build(why_not="it takes one image")
        self.assertEqual(fields_with_problems(b), ["workflow"])
        self.assertIn("can't run from a status flip: it takes one image", b["problems"][0]["text"])
        b = build(graph="relative/graph; id")
        self.assertIn("graph", fields_with_problems(b))

    def test_publishing(self):
        b = build(publish=True, publish_step="roto")
        self.assertEqual(b["problems"], [])
        self.assertEqual(b["fields"]["sg_options"],
                         "--workflow sam3_mask --params \"{'prompt': 'people'}\" --publish --publishParams \"{'step': 'roto'}\"")
        self.assertEqual(b["notes"], ["Its daily goes to roto, which isn't a trigger step, so it can't trigger itself."])
        b = build(publish=True)                                              # the workflow's step and template
        self.assertTrue(b["options"].endswith("--publish"))
        b = build(publish=True, template="alpha", publish_description="Alpha for comp")
        self.assertEqual(b["publish_params"], {"template": "alpha", "description": "Alpha for comp"})
        b = build(publish=True, publish_step="lay", template="nope", publish_description="a'b")
        self.assertEqual(fields_with_problems(b), ["publish_step", "template", "publish_description"])
        b = build(publish=True, publish_info={**PUBLISH, "why": "Publishing isn't switched on."})
        self.assertEqual(fields_with_problems(b), ["publish"])

    def test_a_daily_that_would_trigger_itself(self):
        b = build(publish=True, publish_step="comp", steps=[1, 2])
        self.assertEqual(fields_with_problems(b), ["publish_step"])
        self.assertIn("It publishes its daily in comp, which is also a trigger step (Compositing): when that daily "
                      "flips to apr or psh, it could trigger itself again.", b["problems"][0]["text"])

    def test_a_publish_by_the_farms_own_graph(self):
        """Where the farm's graph publishes (decision 0323): no Nuke template, and what the manager checked of the
        form's outputs and Dispatch template goes into the options as it is."""
        outs = {"frames": {"tokens": {"name": "mask"}}}
        b = build(publish=True, publish_step="roto", template="alpha", publish_description="Masks for comp",
                  asked=asked(outputs=outs, dispatch_template=NUKE))
        self.assertEqual((b["problems"], b["publish_road"]), ([], "graph"))
        self.assertEqual(b["publish_params"], {"step": "roto", "outputs": outs, "dispatch_template": NUKE,
                                               "description": "Masks for comp"})       # and no template
        self.assertEqual(b["fields"]["sg_options"],
                         "--workflow sam3_mask --params \"{'prompt': 'people'}\" --publish --publishParams \"{'step': "
                         "'roto', 'outputs': {'frames': {'tokens': {'name': 'mask'}}}, 'dispatch_template': {'graph': "
                         "'nuke', 'step': 'comp', 'variant': 'Main'}, 'description': 'Masks for comp'}\"")
        self.assertEqual(ast.literal_eval(b["words"][-1]), b["publish_params"])
        self.assertEqual(b["notes"], ["The farm's own graph publishes without a daily, so the publish can't trigger "
                                      "it again. Its template is of comp, which isn't a trigger step."])
        b = build(publish=True, asked=asked())                              # nothing said of either
        self.assertTrue(b["options"].endswith("--publish"))
        self.assertEqual(b["notes"], ["The farm's own graph publishes without a daily, so the publish can't trigger "
                                      "it again."])
        # A step that is also a trigger step can't loop: no daily comes of the publish (unlike a Nuke template's).
        b = build(publish=True, publish_step="comp", steps=[1, 2], asked=asked())
        self.assertEqual((b["problems"], b["publish_step"]), ([], "comp"))
        self.assertEqual(build(publish=True)["publish_road"], "template")
        self.assertIsNone(build()["publish_road"])

    def test_what_the_manager_refused_of_it_is_said_on_its_field(self):
        b = build(publish=True, asked=asked(problems=[{"field": "outputs", "text": "sam3_mask has no output depth."},
                                                      {"field": "dispatch_template", "text": "It's off."}]))
        self.assertEqual([(p["field"], p["text"]) for p in b["problems"]],
                         [("outputs", "sam3_mask has no output depth."), ("dispatch_template", "It's off.")])
        b = build(publish=True, publish_description="it's", asked=asked(
            outputs={"frames": {"tokens": {"name": "ma;sk"}}},
            dispatch_template={**NUKE, "description": "the artist's"}))
        self.assertEqual(fields_with_problems(b), ["outputs", "dispatch_template", "publish_description"])
        self.assertIn("The frames output's name has ;", b["problems"][0]["text"])
        self.assertIn("Dispatch template's description has '", b["problems"][1]["text"])
        self.assertIn("The publish's description has '", b["problems"][2]["text"])
        self.assertEqual(b["publish_params"], {})                           # none of them is written
        self.assertNotIn(";", b["options"])

    def test_where_a_nuke_template_publishes_they_are_refused(self):
        b = build(publish=True, outputs={"frames": False}, dispatch_template=NUKE)
        self.assertEqual(fields_with_problems(b), ["outputs", "dispatch_template"])
        self.assertEqual(b["problems"][0]["text"],
                         "Its outputs are for a publish by the farm's own publish graph, which doesn't publish to "
                         "bri3: a Nuke template does. Leave them out.")
        self.assertIn("Dispatch template is for a publish by the farm's own publish graph", b["problems"][1]["text"])
        self.assertEqual(b["publish_params"], {})
        # Not published at all: what the form still holds of them is not looked at.
        self.assertEqual(build(outputs={"frames": False}, dispatch_template=NUKE)["problems"], [])

    def test_a_template_that_would_trigger_it_again(self):
        """Nuke's graph sends a daily in the template's step unless it's told not to; the publish itself sends none."""
        b = build(publish=True, steps=[1, 2], asked=asked(dispatch_template=NUKE))
        self.assertEqual(fields_with_problems(b), ["dispatch_template"])
        self.assertEqual(b["problems"][0]["text"],
                         "It dispatches a Nuke template of comp, which is also a trigger step (Compositing): when the "
                         "daily that template sends flips to apr or psh, it could trigger itself again. Pick a "
                         "template of another step, tick No daily behind More…, or take Compositing out of the "
                         "trigger steps.")
        b = build(publish=True, steps=[1, 2], asked=asked(dispatch_template={**NUKE, "disable_daily": True}))
        self.assertEqual((b["problems"], b["warnings"]), ([], []))
        self.assertEqual(b["notes"], ["The farm's own graph publishes without a daily, so the publish can't trigger "
                                      "it again. Its template sends no daily either."])
        b = build(publish=True, steps=[1, 2], asked=asked(dispatch_template={**HOUDINI, "step": "Compositing"}))
        self.assertEqual(b["problems"], [])
        self.assertEqual(b["warnings"], [{"kind": "loop", "text":
                                          "It dispatches a template of Compositing, which is also a trigger step "
                                          "(Compositing). If what that template renders is sent as a daily and flips "
                                          "to apr or psh, this Automate runs again."}])
        b = build(publish=True, steps=[1, 2], asked=asked(dispatch_template=HOUDINI))     # of cfx: no trigger step
        self.assertEqual((b["problems"], b["warnings"]), ([], []))
        self.assertIn("Its template is of cfx, which isn't a trigger step.", b["notes"][0])

    def test_the_form_read_back_has_its_graph_publish(self):
        outs = {"frames": {"tokens": {"name": "mask"}}}
        b = build(publish=True, publish_step="roto", asked=asked(outputs=outs, dispatch_template=HOUDINI))
        back = A.spec_of({**b["fields"], "project": {"type": "Project", "id": 1}}, "bri3")
        self.assertEqual((back["publish"], back["publish_step"], back["template"]), (True, "roto", ""))
        self.assertEqual((back["outputs"], back["dispatch_template"]), (outs, HOUDINI))
        again = build(**{**back, "asked": asked(outputs=back["outputs"], dispatch_template=back["dispatch_template"])})
        self.assertEqual(again["fields"]["sg_options"], b["fields"]["sg_options"])
        plain = A.spec_of({**build(publish=True)["fields"], "project": {"type": "Project", "id": 1}}, "bri3")
        self.assertEqual((plain["outputs"], plain["dispatch_template"]), (None, None))

    def test_a_workflow_that_spends_says_what_a_match_costs(self):
        spends = {"provider": "Griptape Cloud", "price": "about $0.2 a second",
                  "cap": "bri3's cap is $50, with $49.74 left.", "confirm_above": 5}
        b = A.build(spec(workflow="ltx_alpha_griptape", params={}), registry().workflows["ltx_alpha_griptape"],
                    show="bri3", graph=GRAPH, user="pdominik", statuses=["apr", "psh", "rev"], steps=STEPS, seqs=SEQS,
                    publish=None, why_not=None, shots_total=21, spends=spends)
        [w] = [w for w in b["warnings"] if w["kind"] == "spends"]
        self.assertIn("spends money at Griptape Cloud (about $0.2 a second)", w["text"])
        self.assertIn("bri3's cap is $50, with $49.74 left.", w["text"])
        self.assertIn("$5 or more is refused, since a status flip can't say yes", w["text"])
        self.assertIn("runs, and spends, again", w["text"])
        self.assertEqual(b["problems"], [])
        quiet = A.build(spec(), registry().workflows["sam3_mask"], show="bri3", graph=GRAPH, user="u",
                        statuses=["apr", "psh", "rev"], steps=STEPS, seqs=SEQS, publish=None, why_not=None,
                        shots_total=21, spends=None)
        self.assertEqual([w for w in quiet["warnings"] if w["kind"] == "spends"], [])

    def test_the_whole_show_is_said(self):
        b = build(scope="show")
        self.assertEqual(b["fields"]["sg_trigger_context"], "bri3")
        self.assertEqual(b["shots"], 21)
        self.assertEqual([w["kind"] for w in b["warnings"]], ["scope"])
        self.assertIn("every matching status flip on any of 21 shots of bri3 queues a farm job", b["warnings"][0]["text"])

    def test_a_dry_run(self):
        b = build(dry_run=True)
        self.assertTrue(b["options"].endswith(" --dryRun"))
        self.assertIn("Dry run", b["notes"][-1])

    def test_without_shotgrids_lists(self):
        s = spec()
        b = A.build(s, registry().workflows["sam3_mask"], show="bri3", graph=GRAPH, user="u", statuses=None,
                    steps=None, seqs=None, publish=None, why_not=None)
        self.assertEqual(b["fields"]["sg_trigger_steps"], [])
        self.assertIsNone(b["shots"])


class Fires(unittest.TestCase):
    VERSION = {"id": 5, "code": "301011_0070.plate.v1", "status": "rev", "show": "bri3", "shot": "301011_0070",
               "entity": "301011_0070"}

    def checks(self, version=None, step=None, known=True, **kw):
        return {c["what"]: c for c in A.fires(build(**kw), version or self.VERSION, step, known)}

    def test_what_the_farm_can_read(self):
        c = self.checks(step={"id": 1, "name": "Ingest"})
        self.assertEqual({k: v["ok"] for k, v in c.items()},
                         {"Status": None, "Step": True, "Context": True, "Publish type": None})
        self.assertEqual(c["Status"]["says"], "it fires when the Version flips to apr or psh (it is rev now)")
        self.assertEqual(c["Context"]["says"], "301011_0070 matches 301011_")
        c = self.checks(step={"id": 3, "name": "Roto"}, sequences=["302065"])
        self.assertEqual((c["Step"]["ok"], c["Context"]["ok"]), (False, False))
        self.assertEqual(c["Step"]["says"], "Roto is not a trigger step")
        self.assertIsNone(self.checks(known=False)["Step"]["ok"])
        self.assertFalse(self.checks(step=None)["Step"]["ok"])
        c = self.checks(version={**self.VERSION, "show": "bc1"})
        self.assertEqual(c["Context"]["says"], "it's a Version of bc1, and this automate is for bri3")


# ---------------------------------------------------------------------------------- the manager
STATUS = {"apr": "Approved", "psh": "Pushed", "rev": "Pending Review"}


class FakeShotGrid:
    """Answers the reads the Automate tab makes, like shotgun_api3; records them."""

    def __init__(self, frames: str):
        self.calls = []
        self.version = {"type": "Version", "id": 4865327, "code": "301011_0070.ingest.plate.v1",
                        "entity": {"type": "Shot", "id": 1, "name": "301011_0070"},
                        "project": {"type": "Project", "id": 11}, "sg_status_list": "psh",
                        "sg_path_to_frames": frames, "sg_path_to_movie": None, "sg_first_frame": 1001,
                        "sg_last_frame": 1004, "sg_pipeline_step": {"type": "Step", "id": 1, "name": "Ingest"}}

    def find(self, entity, filters, fields=None, order=None, limit=0, **kw):
        self.calls.append((entity, fields))
        if entity == "Project":
            return [{"type": "Project", "id": 11, "name": "Bridgerton 3", "tank_name": "bri3"}]
        if entity == "Shot":
            named = [f[2] for f in filters if f[0] == "code"]
            return [{"type": "Shot", "id": i, "code": c, "sg_sequence": None, "sg_status_list": "ip"}
                    for i, c in enumerate(["301011_0070", "301011_0080", "302065_0010"], 1) if c in named or not named]
        if entity == "Step":
            return [{"type": "Step", **s} for s in STEPS]
        if entity == "Asset":
            return [{"type": "Asset", "id": 7, "code": "envSchool"}] \
                if any(f[0] == "code" and f[2] == "envSchool" for f in filters) else []
        if entity == "Version":
            if any(f[0] == "id" and f[2] != self.version["id"] for f in filters):
                return []
            return [{k: v for k, v in self.version.items() if k in ("type", "id", *fields)}]
        raise AssertionError(entity)

    def find_one(self, entity, filters, fields=None, **kw):
        rows = self.find(entity, filters, fields)
        return rows[0] if rows else None

    def schema_field_read(self, entity):
        return {"sg_status_list": {"data_type": {"value": "status_list"}, "properties": {
            "valid_values": {"value": list(STATUS)}, "display_values": {"value": STATUS}}}}


class ManagerSetup(unittest.TestCase):
    """A farm with ShotGrid's reads stood in: no tests of its own."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        frames = self.tmp / "frames"
        frames.mkdir()
        for f in range(1001, 1005):
            (frames / f"plate.{f}.png").write_bytes(png())
        (self.tmp / "tpl" / "_global").mkdir(parents=True)
        shutil.copy(REPO / "tests/templates/publish_default.nk", self.tmp / "tpl/_global/default.nk")
        (self.tmp / "shows" / "bri3").mkdir(parents=True)
        self.fake = FakeShotGrid(str(frames / "plate.####.png"))
        self.farm = self.make(True)

    def make(self, on: bool) -> Farm:
        cfg = Config.model_validate({
            "database": str(self.tmp / f"farm{int(on)}.db"), "workers": [], "preview": {"enabled": False},
            "publish": {"enabled": True, "steps": ["comp", "roto"], "default_step": "comp",
                        "templates": str(self.tmp / "tpl"), "staging": str(self.tmp / "tpl/.staging"),
                        "show_folder": str(self.tmp / "shows/{show}")},
            "shotgrid": {"enabled": True, "refresh_hold": 0, "automate": {"enabled": on}}})
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, registry(), EventBus())
        farm.shotgrid = ShotGrid(cfg.shotgrid, connect=lambda: self.fake)
        return farm


class Manager(ManagerSetup):
    def test_off_by_default(self):
        self.assertFalse(Config().shotgrid.automate.enabled)
        farm = self.make(False)
        self.assertEqual(AUT.options(farm, "bri3"), {"enabled": False, "why": AUT.OFF})
        for call in (lambda: AUT.build(farm, spec(), "u"), lambda: AUT.try_on(farm, spec(), "4865327", "u")):
            with self.assertRaises(FarmError) as e:
                call()
            self.assertEqual(e.exception.status, 404)

    def test_what_the_form_offers(self):
        o = AUT.options(self.farm, "BRI3")
        self.assertEqual((o["enabled"], o["show"], o["why"], o["shows"]), (True, "bri3", None, ["bri3"]))
        self.assertEqual(o["statuses"], [{"value": "apr", "label": "Approved"}, {"value": "psh", "label": "Pushed"},
                                         {"value": "rev", "label": "Pending Review"}])
        self.assertEqual([s["code"] for s in o["steps"]], ["Compositing", "Ingest", "Roto"])
        self.assertEqual(o["sequences"], [{"code": "301011", "shots": 2, "names": ["301011_0070", "301011_0080"]},
                                          {"code": "302065", "shots": 1, "names": ["302065_0010"]}])
        self.assertEqual(o["shots"], 3)
        self.assertEqual(o["graph"], GRAPH)
        ws = {w["name"]: w for w in o["workflows"]}
        self.assertIsNone(ws["sam3_mask"]["why"])
        self.assertEqual([p["name"] for p in ws["sam3_mask"]["params"]], ["prompt", "threshold"])
        self.assertEqual(ws["sam3_mask"]["publish"]["templates"], ["_global/default"])
        self.assertEqual(ws["sam3_mask"]["place"], "ComfyUI Local › Masking")
        self.assertIsNone(ws["flux2_klein_edit"]["why"])                     # its frame is picked (decision 0300)
        self.assertEqual([p["name"] for p in ws["flux2_klein_edit"]["inputs"]], ["input"])
        self.assertEqual(ws["flux2_klein_edit"]["inputs"][0]["takes"], "image")
        self.assertEqual(ws["sam3_mask"]["main"], "input")
        whys = [w["why"] is not None for w in o["workflows"]]
        self.assertEqual(whys, sorted(whys))                                  # those it can run first
        self.assertNotIn("nano_banana_pro_edit_fal", ws)                     # fal.ai isn't switched on here

    def test_build_and_an_unknown_show(self):
        b = AUT.build(self.farm, spec(sequences=["301011"]), "pdominik")
        self.assertEqual(b["problems"], [])
        self.assertEqual(b["workflow"], {"name": "sam3_mask", "label": "SAM3 mask"})
        self.assertEqual(b["shots"], 2)
        b = AUT.build(self.farm, spec(show="zz9", sequences=[]), "pdominik")
        self.assertEqual(b["problems"][0], {"field": "show", "text": "zz9 isn't one of the active shows in ShotGrid."})

    def test_try_on_a_version(self):
        link = f"{SITE}/detail/Version/4865327"
        t = AUT.try_on(self.farm, spec(publish=True, publish_step="roto"), link, "pdominik")
        self.assertEqual(t["version"]["code"], "301011_0070.ingest.plate.v1")
        c = {x["what"]: x for x in t["checks"]}
        self.assertEqual({k: v["ok"] for k, v in c.items()},
                         {"Status": None, "Step": True, "Context": True, "Publish type": None, "Dry run": True})
        self.assertIn("the farm would queue SAM3 mask on 4 frames (1001-1004)", c["Dry run"]["says"])
        self.assertIn("and publish it to roto when done", c["Dry run"]["says"])
        self.assertTrue(t["fires"])
        self.assertEqual(t["plan"]["frames"], 4)
        self.assertEqual(self.farm.store.list(limit=10), [])                  # nothing queued
        t = AUT.try_on(self.farm, spec(sequences=["302065"]), "4865327", "pdominik")    # a bare id
        self.assertFalse(t["fires"])
        self.assertEqual({x["what"]: x["ok"] for x in t["checks"]}["Context"], False)
        t = AUT.try_on(self.farm, spec(params={}), link, "pdominik")
        self.assertEqual(t["checks"][-1], {"what": "Dry run", "ok": None, "says": "the form has something to fix first"})

    def test_try_with_its_inputs(self):
        """Decision 0300: the Try reads each input as the graph will, on this Version: fired is its link with the
        frame, a Current placeholder is on its shot (the farm's lookup, stood in here), and the outputs go there."""
        link = f"{SITE}/detail/Version/4865327"
        frames = str(self.tmp / "frames" / "plate.%04d.png")
        asked = []

        class Lookup:
            def find(self, text, kind=None, refresh=False):
                asked.append(text)
                return {"ok": True, "source": {"frames": f"{frames} 1001-1004", "type": "plate", "name": "mp01",
                                               "version": 3, "status": "apr", "where": "bri3 301011_0070"}}
        self.farm.lookup = Lookup()
        self.farm.cfg.publish.lookup.enabled = True
        current = "publish: type=plate name=mp01 version=approved"
        t = AUT.try_on(self.farm, spec(inputs={"input": current}), link, "pdominik")
        self.assertEqual(asked, ["publish: project=bri3 sequence=301011 shot=301011_0070 type=plate name=mp01 "
                                 "version=approved"])
        dry = {x["what"]: x for x in t["checks"]}["Dry run"]
        self.assertTrue(dry["ok"], dry["says"])
        self.assertEqual(t["plan"]["placeholders"]["input"]["version"], 3)
        self.assertEqual(t["plan"]["outputs_at"], {"show": "bri3", "sequence": "301011", "shot": "301011_0070"})
        self.assertEqual(t["inputs"], [{"name": "input", "what": "Input sequence", "says": f"plate mp01 v3 (apr) of "
                                        f"bri3 301011_0070: {frames} 1001-1004"}])
        t = AUT.try_on(self.farm, spec(workflow="flux2_klein_edit", params={"prompt": "dusk"},
                                       inputs={"input": "fired middle"}), link, "pdominik")
        dry = {x["what"]: x for x in t["checks"]}["Dry run"]
        self.assertTrue(dry["ok"], dry["says"])
        self.assertEqual((t["plan"]["frames"], t["plan"]["first"]), (1, 1002))   # the halfway frame, the earlier
        self.assertEqual(t["inputs"][0]["says"], "the Version that fired, its frame middle")

    def test_outputs_go_where_they_are_told(self):
        """An Automate's job writes to the shot of the Version that fired it, whatever its inputs' paths say; Run
        again keeps it (decision 0300)."""
        frames = str(self.tmp / "frames" / "plate.%04d.png")
        at = {"show": "bri3", "sequence": "302065", "shot": "302065_0010"}
        plan = self.farm.plan("sam3_mask", {"input": f"{frames} 1001-1004", "prompt": "people"}, at=at)
        self.assertEqual((plan["show"], plan["seq_name"], plan["shot"]), ("bri3", "302065", "302065_0010"))
        self.assertIn("302065_0010", plan["out_dir"])
        self.assertEqual(self.farm.plan_summary(plan)["outputs_at"], at)
        job = self.farm.submit("sam3_mask", {"input": f"{frames} 1001-1004", "prompt": "people"}, "pdominik", at=at)
        self.assertEqual(job["info"]["outputs_at"], at)
        again = self.farm.retry(job["id"], "pdominik")
        self.assertEqual((again["info"]["shot"], again["info"]["outputs_at"]), ("302065_0010", at))
        for bad in ({"shot": "x"}, {"show": "../x"}, {"show": "bri3", "folder": "x"}, ["bri3"], {"show": 3}):
            with self.assertRaises(ParamError, msg=bad):
                self.farm.plan("sam3_mask", {"input": f"{frames} 1001-1004", "prompt": "people"}, at=bad)
        self.assertNotIn("outputs_at", self.farm.submit("sam3_mask", {"input": f"{frames} 1001-1004",
                                                                      "prompt": "people"}, "pdominik",
                                                        show="bri3", shot="301011_0070")["info"])

    def test_a_version_it_cant_try(self):
        for link, status in ((f"{SITE}/detail/Version/77", 404), ("https://elsewhere.example/detail/Version/1", 400),
                             ("not a link", 400)):
            with self.subTest(link=link), self.assertRaises(FarmError) as e:
                AUT.try_on(self.farm, spec(), link, "u")
            self.assertEqual(e.exception.status, status)


    def test_dispatch_options_for_houdini(self):
        d = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask",
                                          "params": {"prompt": "people", "input": "/x.%04d.exr"}})
        self.assertEqual((d["ok"], d["graph"]), (True, HOUDINI_GRAPH))         # not Daiquiri's (decision 0198)
        # The input is the node's own row, not the farm's.
        self.assertEqual(d["pairs"], [["workflow", "sam3_mask"], ["params", "{'prompt': 'people'}"]])
        d = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                                          "publish_params": {"show": "bri3", "shot": "301011_0070", "step": "comp",
                                                             "template": "_global/default", "description": "",
                                                             "dry_run": True}})
        # The workflow's own step and template are left out.
        self.assertEqual(d["publish_params"], {"show": "bri3", "shot": "301011_0070", "dry_run": True})
        self.assertEqual(d["pairs"][2:], [
            ["publish", ""], ["publishParams", "{'show': 'bri3', 'shot': '301011_0070', 'dry_run': True}"]])
        bad = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "rm -rf; x"},
                                            "publish": True, "publish_params": {"step": "lay", "colour": "red"}})
        self.assertFalse(bad["ok"])
        self.assertEqual(sorted(p["field"] for p in bad["problems"]),
                         ["params.prompt", "publish.colour", "publish.step"])
        self.assertEqual(bad["pairs"], [])
        # What the name is: an asset, a sequence or a shot, with the name (decision 0246).
        asset = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                                              "publish_params": {"show": "bri3", "shot": "envSchool", "kind": "asset"}})
        self.assertEqual(asset["pairs"][-1],
                         ["publishParams", "{'show': 'bri3', 'shot': 'envSchool', 'kind': 'asset'}"])
        for pp, why in (({"shot": "x", "kind": "facility"}, "isn't what a publish goes to"),
                        ({"kind": "asset"}, "needs a name"),
                        ({"shot": "301011", "kind": "sequence"}, "publish.sequence_flag")):
            with self.subTest(pp=pp):
                bad = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"},
                                                    "publish": True, "publish_params": pp})
                self.assertEqual([p["field"] for p in bad["problems"]], ["publish.kind"])
                self.assertIn(why, bad["problems"][0]["text"])
        self.farm.cfg.publish.sequence_flag = "--sequences"
        seq = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                                            "publish_params": {"shot": "301011", "kind": "sequence"}})
        self.assertEqual(seq["publish_params"], {"shot": "301011", "kind": "sequence"})
        # The panel's output folder goes through; empty, the farm picks it (decision 0209).
        out = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {
            "prompt": "people", "output_path": "/rdo/shows/bri3/_project_ref/_cg/comfyui/renders/test3"}})
        self.assertEqual((out["ok"], out["params"]["output_path"]),
                         (True, "/rdo/shows/bri3/_project_ref/_cg/comfyui/renders/test3"))
        out = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people",
                                                                               "output_path": ""}})
        self.assertEqual((out["ok"], "output_path" in out["params"]), (True, False))
        out = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people",
                                                                               "output_path": "/r/$HOME"}})
        self.assertEqual([p["field"] for p in out["problems"]], ["params.output_path"])
        # One image is fine from Houdini: the node's input names the frame (decision 0208).
        one = AUT.dispatch_node(self.farm, {"workflow": "flux2_klein_edit", "params": {"prompt": "dusk"}})
        self.assertEqual((one["ok"], one["problems"]), (True, []))
        no = AUT.dispatch_node(self.farm, {"workflow": "no_such_workflow"})
        self.assertIn("no such workflow", no["problems"][0]["text"])

    def test_dispatch_takes_a_workflows_other_inputs(self):
        """Decision 0277: a workflow that also needs a reference image runs from Houdini's node, which gives
        its path."""
        wf = self.farm.registry.workflows["ltx25_layout_render"]
        ref = next(p for p in wf.other_ports if p.required)
        label = wf.params[ref.name].label
        needed = [n for n, p in wf.params.items() if p.required and p.default in (None, "") and n not in wf.ports]
        given = {n: "dusk" for n in needed}
        ok = AUT.dispatch_node(self.farm, {"workflow": wf.name, "params": {
            **given, "input": "/x.%04d.exr", ref.name: " /rdo/shows/bri3/render/ref.%04d.exr 1009 "}})
        self.assertEqual((ok["ok"], ok["problems"]), (True, []))
        self.assertEqual(ok["params"][ref.name], "/rdo/shows/bri3/render/ref.%04d.exr 1009")
        self.assertNotIn("input", ok["params"])                    # still the node's own row
        self.assertIn(f"'{ref.name}': '/rdo/shows/bri3/render/ref.%04d.exr 1009'", dict(ok["pairs"])["params"])
        missing = AUT.dispatch_node(self.farm, {"workflow": wf.name, "params": given})
        self.assertEqual([p["field"] for p in missing["problems"]], [f"params.{ref.name}"])
        self.assertIn(f"{label} is required", missing["problems"][0]["text"])
        self.assertIsNotNone(missing["workflow"])                  # the node is still made, and says what it needs
        for value, why in (("/r/$HOME/x.exr", "Daiquiri's shell"), (["/a.exr"], "must be a path")):
            with self.subTest(value=value):
                bad = AUT.dispatch_node(self.farm, {"workflow": wf.name, "params": {**given, ref.name: value}})
                self.assertEqual([p["field"] for p in bad["problems"]], [f"params.{ref.name}"])
                self.assertIn(why, bad["problems"][0]["text"])

    def test_dispatch_takes_every_workflow_the_policy_allows(self):
        """Decision 0277 (Peter: "allow all workflows to have nodes created"): a still, a texture
        workflow, one kept out of ShotGrid, one with no input. Not one the farm can't run, or the
        show's policy refuses."""
        wfs = self.farm.registry.workflows
        for name in ("chord_pbr", "da3_shot_camera", "flux2_klein_edit"):
            with self.subTest(name=name):
                if name != "flux2_klein_edit":                                      # a status flip still can't
                    self.assertIsNotNone(AUT._why_not(self.farm, wfs[name], None))
                wf = wfs[name]
                needed = {n: "x" for n, p in wf.params.items() if p.required and p.default in (None, "")
                          and n not in wf.ports and n != A.input_param(wf)}
                d = AUT.dispatch_node(self.farm, {"workflow": name, "params": needed})
                self.assertIsNotNone(d["workflow"], d["problems"])
                self.assertEqual(d["input_param"], A.input_param(wf))
        t2i = next(n for n, wf in wfs.items() if A.input_param(wf) is None and wf.enabled and not wf.hidden
                   and "prompt" in wf.params and not self.farm.provider_off(wf))
        d = AUT.dispatch_node(self.farm, {"workflow": t2i, "params": {"prompt": "a snowman"}})
        self.assertIsNone(d["input_param"])
        self.assertIn(["inputParam", "none"], d["pairs"])
        self.assertNotIn("inputParam", [k for k, _ in AUT.dispatch_node(
            self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}})["pairs"]])
        wf = wfs["sam3_mask"]
        with mock.patch.object(type(wf), "enabled", new_callable=mock.PropertyMock, return_value=False):
            off = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask"})
        self.assertIn("disabled", off["problems"][0]["text"])
        self.assertEqual(A.runs_from_houdini(wfs["sam3_mask"], "not on bri3"), "not on bri3")

    def test_dispatch_checks_where_it_publishes(self):
        """The node's submit asks what the graph's job would be refused when it asks for the job, after the
        renders: where the publish goes, its Context or the name in Publish to (decision 0255)."""
        def node(pp=None, context=None):
            spec = {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                    "publish_params": pp or {}}
            if context is not None:
                spec["context"] = context
            return AUT.dispatch_node(self.farm, spec)

        ok = node(context={"show": "bri3", "shot": "301011_0070"})            # the node's Context, a shot
        self.assertEqual((ok["ok"], ok["publish_params"]), (True, {}))          # the options don't name it
        self.assertTrue(node(context={"show": "bri3", "shot": "envSchool"})["ok"])     # an asset (0239)
        gone = node(context={"show": "bri3", "shot": "301011_9999"})
        self.assertEqual([p["field"] for p in gone["problems"]], ["publish.destination"])
        self.assertIn("goes to 301011_9999 of bri3 (the node's Context)", gone["problems"][0]["text"])
        self.assertIn("There's no shot or asset 301011_9999 in bri3 in ShotGrid.", gone["problems"][0]["text"])
        self.assertEqual(gone["pairs"], [])
        # Publish to names it: that, not the Context. A show typed beside it is that show's.
        typed = node({"shot": "envSchol", "kind": "asset"}, {"show": "bri3", "shot": "301011_0070"})
        self.assertIn("goes to envSchol of bri3 (Publish to)", typed["problems"][0]["text"])
        self.assertIn("There's no asset envSchol", typed["problems"][0]["text"])
        self.assertTrue(node({"shot": "envSchool", "kind": "asset"}, {"show": "bri3", "shot": "301011_9999"})["ok"])
        other = node({"show": "nowhere3", "shot": "301011_0070"}, {"show": "bri3", "shot": "301011_0070"})
        self.assertIn("nowhere3", other["problems"][0]["text"])                # no folder on disk for it
        # A show without a name is the Context's, as the graph reads it.
        self.assertTrue(node({"show": "nowhere3"}, {"show": "bri3", "shot": "301011_0070"})["ok"])
        # Nothing to go on: the graph's job says what's missing, as before.
        self.assertTrue(node()["ok"])
        self.assertTrue(node(context={"show": "bri3"})["ok"])
        # ShotGrid away refuses nothing (decision 0239): Daiquiri has the last word.
        self.farm.shotgrid = ShotGrid(self.farm.cfg.shotgrid, connect=lambda: (_ for _ in ()).throw(OSError("down")))
        self.assertTrue(node(context={"show": "bri3", "shot": "301011_9999"})["ok"])
        self.assertEqual(AUT.destination({"shot": "a", "kind": "asset", "dry_run": True}, {"show": "s", "shot": "b"}),
                         {"show": "s", "shot": "a", "kind": "asset"})

    def test_no_such_workflow_from_the_node(self):
        no = AUT.dispatch_node(self.farm, {"workflow": "no_such_workflow"})
        self.assertIn("no such workflow", no["problems"][0]["text"])
        with self.assertRaises(FarmError):
            AUT.dispatch_node(self.make(False), {"workflow": "sam3_mask"})


class GraphPublish(ManagerSetup):
    """A show the farm's own publish graph publishes to (decision 0323): the form's outputs and Dispatch template
    are checked as a job's would be, and go into the Automate's options."""

    OUTS = {"frames": {"tokens": {"name": "mask"}}}

    def make(self, on: bool) -> Farm:
        farm = super().make(on)
        gc = farm.cfg.publish.graph
        gc.enabled, gc.shows = True, ["bri3"]
        gc.dispatch_template.enabled = True
        return farm

    def spec(self, **kw) -> dict:
        return spec(**{"publish": True, "publish_step": "roto", "outputs": self.OUTS, "dispatch_template": dict(NUKE),
                       **kw})

    def test_the_form_is_offered_what_the_graph_publishes(self):
        ws = {w["name"]: w for w in AUT.options(self.farm, "bri3")["workflows"]}
        g = ws["sam3_mask"]["publish"]["graph"]
        self.assertEqual((g["shows"], g["dispatch_template"]), (["bri3"], ["nuke", "houdini"]))
        self.assertEqual([(o["output"], o["type"], o["name"]) for o in g["outputs"]],
                         [("frames", "render", "comp.main.sam3mask.main")])
        self.assertIn("no_template", ws["sam3_mask"]["publish"])

    def test_built_with_its_outputs_and_its_template(self):
        b = AUT.build(self.farm, self.spec(), "pdominik")
        self.assertEqual((b["problems"], b["publish_road"]), ([], "graph"))
        self.assertEqual(b["publish_params"], {"step": "roto", "outputs": self.OUTS, "dispatch_template": NUKE})
        self.assertTrue(b["options"].endswith(
            "--publish --publishParams \"{'step': 'roto', 'outputs': {'frames': {'tokens': {'name': 'mask'}}}, "
            "'dispatch_template': {'graph': 'nuke', 'step': 'comp', 'variant': 'Main'}}\""))
        # Only what was said of the template is written: the options are read by people in ShotGrid too.
        b = AUT.build(self.farm, self.spec(dispatch_template={**HOUDINI, "frame_range": "fml", "chunk_size": None,
                                                              "latest_workfile": False, "description": ""}), "u")
        self.assertEqual(b["publish_params"]["dispatch_template"], {**HOUDINI, "frame_range": "fml"})
        b = AUT.build(self.farm, spec(publish=True), "u")                   # the publish alone
        self.assertEqual((b["problems"], b["publish_road"], b["publish_params"]), ([], "graph", {}))

    def test_checked_as_a_jobs_would_be(self):
        b = AUT.build(self.farm, self.spec(outputs={"depth": False},
                                           dispatch_template={"graph": "maya", "step": "comp"}), "u")
        self.assertEqual([(p["field"], p["text"]) for p in b["problems"]],
                         [("outputs", "There is no output 'depth' to publish (frames)."),
                          ("dispatch_template", "Dispatch template: pick the graph, nuke or houdini ('maya' isn't "
                                                "one).")])
        self.assertNotIn("depth", b["options"])
        b = AUT.build(self.farm, self.spec(dispatch_template={**NUKE, "options": {"hdri": "it's"}}), "u")
        self.assertEqual(fields_with_problems(b), ["dispatch_template"])
        self.farm.cfg.publish.graph.dispatch_template.enabled = False
        b = AUT.build(self.farm, self.spec(), "u")
        self.assertEqual(fields_with_problems(b), ["dispatch_template"])
        self.assertIn("publish.graph.dispatch_template.enabled", b["problems"][0]["text"])
        self.assertEqual(AUT.build(self.farm, self.spec(dispatch_template=None), "u")["problems"], [])

    def test_a_show_a_nuke_template_publishes_to(self):
        self.farm.cfg.publish.graph.shows = ["abc"]
        b = AUT.build(self.farm, self.spec(), "u")
        self.assertEqual((fields_with_problems(b), b["publish_road"]), (["outputs", "dispatch_template"], "template"))
        b = AUT.build(self.farm, spec(publish=True, publish_step="roto"), "u")
        self.assertEqual((b["problems"], b["publish_params"]), ([], {"step": "roto"}))
        # What only the graph publishes (geometry) has no other road there.
        body = "publish: type=deformedGeometry.usd name=animation.char01.body.A.hi version=latest"
        b = AUT.build(self.farm, spec(workflow="nedo_cloth", params={"fabric": "medium"}, publish=True,
                                      inputs={"garment": "/r/cloth.usd", "body": body}), "u")
        self.assertEqual([(p["field"], p["text"]) for p in b["problems"]],
                         [("publish", "NeDO cloth simulation is published only by the farm's own publish graph, "
                                      "which publishes to abc: bri3 is not one of them.")])

    def node(self, **pp) -> dict:
        """Houdini's AI Farm node asking for its options, with Publish when done ticked."""
        return AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True,
                                             "show": "bri3", "publish_params": pp})

    def test_houdinis_node_asks_the_same(self):                                 # decision 0328
        d = self.node(step="roto", template="_global/default", outputs=self.OUTS, dispatch_template=dict(NUKE))
        self.assertEqual((d["problems"], d["publish_road"]), ([], "graph"))
        # No Nuke template on this road, whatever the node's menu holds.
        self.assertEqual(d["publish_params"], {"step": "roto", "outputs": self.OUTS, "dispatch_template": NUKE})
        self.assertEqual(d["pairs"][-1], [
            "publishParams", "{'step': 'roto', 'outputs': {'frames': {'tokens': {'name': 'mask'}}}, "
                             "'dispatch_template': {'graph': 'nuke', 'step': 'comp', 'variant': 'Main'}}"])
        g = d["publish_options"]["graph"]                    # what the node's form needs of the graph, as it is now
        self.assertEqual((g["shows"], g["dispatch_template"], [o["output"] for o in g["outputs"]]),
                         (["bri3"], ["nuke", "houdini"], ["frames"]))
        plain = self.node()
        self.assertEqual((plain["problems"], plain["publish_road"], plain["publish_params"]), ([], "graph", {}))
        # Checked as a job's would be, each named by its field.
        bad = self.node(outputs={"depth": False}, dispatch_template={"graph": "maya", "step": "comp"})
        self.assertEqual([(p["field"], p["text"]) for p in bad["problems"]],
                         [("publish.outputs", "There is no output 'depth' to publish (frames)."),
                          ("publish.dispatch_template", "Dispatch template: pick the graph, nuke or houdini ('maya' "
                                                        "isn't one).")])
        self.assertEqual(bad["pairs"], [])
        bad = self.node(dispatch_template={**NUKE, "options": {"hdri": "it's"}})
        self.assertEqual(fields_with_problems(bad), ["publish.dispatch_template"])
        bad = self.node(outputs={"frames": False})
        self.assertIn("nothing to publish", bad["problems"][0]["text"])
        # Without Publish when done nothing of it is asked, and the node still learns what the graph offers.
        off = AUT.dispatch_node(self.farm, {"workflow": "sam3_mask", "params": {"prompt": "people"}})
        self.assertEqual((off["ok"], off["publish_road"], off["publish_options"]["graph"]["shows"]),
                         (True, None, ["bri3"]))

    def test_houdinis_node_where_a_nuke_template_publishes(self):
        # The road is the destination's show: Publish to's, else the node's Context's, else the session's.
        self.farm.cfg.publish.graph.shows = ["abc"]
        d = self.node(step="roto", template="_global/default")
        self.assertEqual((d["problems"], d["publish_road"], d["publish_params"]), ([], "template", {"step": "roto"}))
        bad = self.node(outputs=self.OUTS, dispatch_template=dict(NUKE))
        self.assertEqual(fields_with_problems(bad), ["publish.outputs", "publish.dispatch_template"])
        self.assertIn("a Nuke template does. Leave it out.", bad["problems"][1]["text"])
        spec_ = {"workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True, "show": "abc",
                 "publish_params": {"outputs": self.OUTS}}
        self.assertEqual(AUT.dispatch_node(self.farm, spec_)["publish_road"], "graph")
        there = AUT.dispatch_node(self.farm, {**spec_, "show": "bri3", "context": {"show": "abc", "shot": "x_0010"}})
        self.assertEqual(there["publish_road"], "graph")
        named = AUT.dispatch_node(self.farm, {**spec_, "publish_params": {"show": "bri3", "shot": "301011_0070",
                                                                          "outputs": self.OUTS}})
        self.assertEqual((named["publish_road"], fields_with_problems(named)), ("template", ["publish.outputs"]))

    def test_tried_on_a_version(self):
        t = AUT.try_on(self.farm, self.spec(), f"{SITE}/detail/Version/4865327", "pdominik")
        dry = t["checks"][-1]
        self.assertEqual((dry["what"], dry["ok"]), ("Dry run", True))
        self.assertTrue(dry["says"].endswith("and publish it to roto when done, then dispatch the Nuke template "
                                             "comp/Main"), dry["says"])
        req = t["plan"]["publish"]["request"]
        self.assertEqual((req["road"], req["template"], req["outputs"]), ("graph", None, self.OUTS))
        self.assertEqual({k: req["dispatch_template"][k] for k in NUKE}, NUKE)


class Paid(ManagerSetup):
    """The farm with Griptape Cloud and fal.ai switched on, the policy allowing them on bri3 with a cap
    (decision 0090): the Automate tab offers their workflows and says what a match spends."""

    def make(self, on: bool) -> Farm:
        (self.tmp / "policy.yaml").write_text(
            "version: 1\nproviders:\n  - {name: pilot, shows: [bri3], allow: [fal, griptape], reason: The pilot}\n"
            "budgets:\n  confirm_above: 5\n  rules:\n  - {name: pilot-cap, shows: [bri3], cap: 50, reason: The pilot}\n",
            encoding="utf-8")
        cfg = Config.model_validate({
            "database": str(self.tmp / f"farm{int(on)}.db"), "workers": [], "preview": {"enabled": False},
            "providers": {"enabled": ["fal", "griptape"]}, "policy": {"enabled": True,
                                                                     "file": str(self.tmp / "policy.yaml")},
            "publish": {"enabled": True, "steps": ["comp", "roto"], "default_step": "comp",
                        "templates": str(self.tmp / "tpl"), "staging": str(self.tmp / "tpl/.staging"),
                        "show_folder": str(self.tmp / "shows/{show}")},
            "shotgrid": {"enabled": True, "refresh_hold": 0, "automate": {"enabled": on}}})
        store = JobStore(Path(cfg.database))
        self.addCleanup(store.close)
        farm = Farm(cfg, store, registry(), EventBus())
        farm.shotgrid = ShotGrid(cfg.shotgrid, connect=lambda: self.fake)
        return farm

    def ltx(self, **kw) -> dict:
        return spec(workflow="ltx_alpha_griptape", params={}, **kw)

    def test_their_workflows_are_offered(self):
        ws = {w["name"]: w for w in AUT.options(self.farm, "bri3")["workflows"]}
        for name in ("ltx_alpha_griptape", "kling_o3_pro_edit_fal"):
            self.assertIsNone(ws[name]["why"], name)
        self.assertEqual(ws["ltx_alpha_griptape"]["place"], "Griptape Cloud › Masking")
        self.assertIsNone(ws["nano_banana2_edit_fal"]["why"])                    # a still: its frame is picked
        self.assertIsNone(ws["sam3_mask"]["why"])

    def test_a_show_the_policy_doesnt_allow_is_told_why(self):
        ws = {w["name"]: w for w in AUT.options(self.farm, "zz9")["workflows"]}
        self.assertIn("Griptape Cloud", ws["ltx_alpha_griptape"]["why"])
        self.assertIn("no policy rule allows it", ws["ltx_alpha_griptape"]["why"])
        self.assertIsNone(ws["sam3_mask"]["why"])                                # the farm's own GPUs: unaffected

    def test_the_build_says_what_a_match_spends(self):
        b = AUT.build(self.farm, self.ltx(), "pdominik")
        self.assertEqual(b["problems"], [])
        [w] = [w for w in b["warnings"] if w["kind"] == "spends"]
        self.assertIn("spends money at Griptape Cloud (about $0.2 a second)", w["text"])
        self.assertIn("bri3's cap is $50, with $50.00 left.", w["text"])
        self.assertIn("$5 or more is refused", w["text"])
        quiet = AUT.build(self.farm, spec(), "pdominik")                         # SAM3 is free
        self.assertEqual([w for w in quiet["warnings"] if w["kind"] == "spends"], [])

    def test_try_says_what_one_version_would_cost(self):
        t = AUT.try_on(self.farm, self.ltx(), f"{SITE}/detail/Version/4865327", "pdominik")
        c = {x["what"]: x for x in t["checks"]}
        self.assertTrue(c["Dry run"]["ok"], c["Dry run"]["says"])
        self.assertIn("the farm would queue LTX alpha generation on 4 frames", c["Dry run"]["says"])
        self.assertIn("About $", c["Dry run"]["says"])
        self.assertIn("Griptape Cloud", c["Dry run"]["says"])
        self.assertEqual(self.farm.store.list(limit=10), [])                      # nothing queued, nothing spent

    def test_a_job_over_confirm_above_is_refused_for_a_flip(self):
        self.farm.policy.rules.budgets.confirm_above = 0.001
        t = AUT.try_on(self.farm, self.ltx(), f"{SITE}/detail/Version/4865327", "pdominik")
        c = {x["what"]: x for x in t["checks"]}
        self.assertFalse(c["Dry run"]["ok"])
        self.assertIn("a status flip has no one to ask", c["Dry run"]["says"])
        self.assertFalse(t["fires"])


class Endpoints(unittest.TestCase):
    def setUp(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

        def make(on):
            app = create_app(Config.model_validate({
                "database": str(self.tmp / f"farm{int(on)}.db"), "workers": [], "workflows_dir": str(REPO / "workflows"),
                "shotgrid": {"enabled": True, "automate": {"enabled": on}}}), local_agents=False)
            app.state.farm.shotgrid = ShotGrid(app.state.farm.cfg.shotgrid, connect=lambda: FakeShotGrid("/nowhere"))
            self.addCleanup(app.state.farm.store.close)
            return TestClient(app)
        self.make = make

    def test_off(self):
        c = self.make(False)
        self.assertEqual(c.get("/api/v1/automates/options").json()["enabled"], False)
        self.assertEqual(c.post("/api/v1/automates/build", json=spec()).status_code, 404)
        self.assertEqual(c.post("/api/v1/automates/try", json={**spec(), "version": "1"}).status_code, 404)
        self.assertEqual(c.post("/api/v1/automates/dispatch", json={"workflow": "sam3_mask"}).status_code, 404)
        r = c.get("/automate.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.headers["content-type"])

    def test_on(self):
        c = self.make(True)
        self.assertEqual(c.get("/api/v1/automates/options?show=bri3").json()["sequences"],
                         [{"code": "301011", "shots": 2, "names": ["301011_0070", "301011_0080"]},
                          {"code": "302065", "shots": 1, "names": ["302065_0010"]}])
        b = c.post("/api/v1/automates/build", json=spec(), headers={"X-User": "jdoe"}).json()
        self.assertEqual((b["ok"], b["fields"]["sg_job_owner"]), (True, "jdoe"))
        self.assertEqual(c.post("/api/v1/automates/build", json={**spec(), "scope": "everything"}).status_code, 422)
        # What the form picked for an input reaches the builder (decision 0300): the API's model keeps it.
        current = "publish: type=plate name=mp01.acescg.undistorted.main version=approved"
        b = c.post("/api/v1/automates/build", json=spec(inputs={"input": current})).json()
        self.assertEqual((b["ok"], b["inputs"]), (True, {"input": current}))
        self.assertIn(f"'input': '{current}'", b["options"])
        t = c.post("/api/v1/automates/try", json={**spec(), "version": f"{SITE}/detail/Version/4865327"}).json()
        self.assertEqual(t["checks"][-1]["what"], "Dry run")
        self.assertFalse(t["checks"][-1]["ok"])                               # its frames aren't on disk here
        d = c.post("/api/v1/automates/dispatch", json={"workflow": "sam3_mask", "params": {"prompt": "people"}}).json()
        self.assertEqual((d["ok"], d["pairs"][0]), (True, ["workflow", "sam3_mask"]))

    def test_the_graphs_publish_reaches_the_builder(self):
        """The request's model names both (decision 0323): a field it doesn't name is dropped before the builder."""
        c = self.make(True)
        farm = c.app.state.farm
        farm.cfg.publish.enabled = True
        gc = farm.cfg.publish.graph
        gc.enabled, gc.shows, gc.dispatch_template.enabled = True, ["bri3"], True
        outs = {"frames": {"tokens": {"name": "mask"}}}
        b = c.post("/api/v1/automates/build", json=spec(publish=True, outputs=outs, dispatch_template=NUKE)).json()
        self.assertEqual((b["problems"], b["publish_road"]), ([], "graph"))
        self.assertEqual(b["publish_params"], {"outputs": outs, "dispatch_template": NUKE})
        refused = c.post("/api/v1/automates/build", json=spec(publish=True, outputs=["frames"]))
        self.assertEqual(refused.status_code, 422)                          # a list is not what an output is asked
        # Houdini's node asks the same in its publish's fields (decision 0328), and hears what the graph offers.
        d = c.post("/api/v1/automates/dispatch", json={
            "workflow": "sam3_mask", "params": {"prompt": "people"}, "publish": True, "show": "bri3",
            "publish_params": {"outputs": outs, "dispatch_template": NUKE}}).json()
        self.assertEqual((d["problems"], d["publish_road"], d["publish_params"]),
                         ([], "graph", {"outputs": outs, "dispatch_template": NUKE}))
        self.assertEqual(d["publish_options"]["graph"]["shows"], ["bri3"])


if __name__ == "__main__":
    unittest.main()
