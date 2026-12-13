"""Daiquiri's graph, comfyfarm_trigger (graphs/comfyfarm_trigger): the graph file is what build.py writes, with the
parameters dispatchGraph needs; its script stays what a graph job can run (Python 2.7 as well as 3, the standard
library only: the job runs in the rez build the show pins, and `raa`'s is Python 2.7); and it asks the farm to plan or
queue a job for a ShotGrid Version, and to publish it when it is done. The farm is a stand-in: nothing is queued.

These files are the graph's source; what Daiquiri runs is a copy of them in the bank folder. This test cannot see
the bank folder (CI is outside Rodeo's network), so after a change copy the folder there and compare the two (`cmp`).

    python -m unittest tests.test_trigger_graph -v
"""

import ast
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "graphs" / "comfyfarm_trigger"
SCRIPT = HERE / "resources" / "comfyfarm_trigger.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILD = load("comfyfarm_trigger_build", HERE / "build.py")
G = load("comfyfarm_trigger_script", SCRIPT)


class Graph(unittest.TestCase):
    def test_the_file_is_what_build_writes(self):
        self.assertEqual((HERE / "comfyfarm_trigger.json").read_text(encoding="utf-8"), BUILD.text(),
                         "Run python graphs/comfyfarm_trigger/build.py")

    def test_the_lookup_is_a_copy_of_the_farms(self):
        """One resolver (decisions 0292, 0300): the script loads the copy build.py makes of
        comfyfarm/publish/resolver.py, beside it, so the folder stands alone in the bank."""
        copy = (HERE / "resources" / "comfyfarm_resolver.py").read_text(encoding="utf-8")
        self.assertEqual(copy, BUILD.resolver(), "Run python graphs/comfyfarm_trigger/build.py")
        self.assertTrue(copy.endswith((REPO / "comfyfarm" / "publish" / "resolver.py").read_text(encoding="utf-8")))
        self.assertEqual(G.R.__file__, str(HERE / "resources" / "comfyfarm_resolver.py"))
        self.assertEqual(G.R.ON, "the Automate's input (Automate tab)")         # where the artist changes it
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "comfyfarm_trigger.py"
            script.write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(ImportError) as e:
                load("comfyfarm_trigger_alone", script)
        self.assertIn("Copy the whole graphs/comfyfarm_trigger folder", str(e.exception))

    def test_its_parameters(self):
        g = json.loads(BUILD.text())
        values = {k: v[0]["_value"][0]["parameters"]["value"] for k, v in g["parameters"].items()}
        self.assertEqual(values, {"versionId": "REQUIRED", "workflow": "REQUIRED", "params": {}, "dryRun": False,
                                  "publish": False, "publishParams": {}, "description": "", "inputParam": "input"})
        # What dispatchGraph needs to make Daiquiri's --versionId and --workflow required, a flag of --dryRun and
        # --publish, and dicts of the two others: the default's type is how each value is cast.
        self.assertIsInstance(values["dryRun"], bool)
        self.assertIsInstance(values["publish"], bool)
        self.assertIsInstance(values["params"], dict)

    def test_every_data_node_reaches_the_process_and_it_runs_the_script(self):
        g = json.loads(BUILD.text())
        nodes = {n["_id"]: n for n in g["topLevelNodes"]}
        run = [n for n in g["topLevelNodes"] if n.get("classDefinition") == "PythonProcess"]
        self.assertEqual(len(run), 1)
        run = run[0]
        self.assertEqual(nodes[run["inputParameters"]["processScript"]["_id"]]["parameters"],
                         {"exists": True, "filePath": "resources/comfyfarm_trigger.py"})
        seen, todo = set(), [run["inputParameters"]["processInput"]["_id"]]
        while todo:
            i = todo.pop()
            seen.add(i)
            n = nodes.get(i)
            if n and n.get("classDefinition") == "Merge":
                todo += [p["_id"] for p in n["inputParameters"].values()]
        data = {v[0]["_value"][0]["_id"] for v in g["parameters"].values()}
        self.assertLessEqual(data, seen)

    def test_the_node_ids_are_unique(self):
        ids = []

        def walk(o):
            if isinstance(o, dict):
                if "classDefinition" in o:
                    ids.append(o["_id"])
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads(BUILD.text())["parameters"])
        walk([n for n in json.loads(BUILD.text())["topLevelNodes"] if "classDefinition" in n
              and n["classDefinition"] != "Data"])
        self.assertEqual(len(ids), len(set(ids)))


class WhatAGraphJobCanRun(unittest.TestCase):
    """The script runs in the graph job's own process, in the show's Python: 2.7 on older shows."""

    # Python 3 only syntax; ast.parse in Python 3 can't tell us a 2.7 parser would refuse it, so look for it.
    NOT_IN_27 = (ast.JoinedStr, ast.AnnAssign, ast.Nonlocal, ast.YieldFrom, ast.AsyncFunctionDef, ast.Await,
                 ast.NamedExpr)
    STDLIB = {"__future__", "ast", "getpass", "imp", "importlib", "json", "os", "re", "socket", "sys", "urllib",
              "urllib2"}

    def setUp(self):
        self.tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))

    def test_no_python_3_only_syntax(self):
        for node in ast.walk(self.tree):
            self.assertNotIsInstance(node, self.NOT_IN_27, "line %s" % getattr(node, "lineno", "?"))
            if isinstance(node, ast.arg):
                self.assertIsNone(node.annotation, "an annotation, line %s" % node.lineno)
            if isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.assertEqual(node.args.kwonlyargs, [], "a keyword-only argument, line %s" % node.lineno)
                if isinstance(node, ast.FunctionDef):
                    self.assertIsNone(node.returns, "a return annotation, line %s" % node.lineno)

    def test_the_standard_library_only(self):
        imported = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        self.assertLessEqual(imported, self.STDLIB, "a graph job's Python may lack anything else")

    def test_print_is_the_function(self):
        futures = [n for n in self.tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__"]
        self.assertIn("print_function", {a.name for f in futures for a in f.names})

    def test_it_defines_what_the_engine_calls(self):
        execute = [n for n in self.tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute"]
        self.assertEqual(len(execute), 1)
        self.assertEqual([a.arg for a in execute[0].args.args], ["processInput", "processArguments"])


class Execute(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def call(path, body=None):
            self.calls.append((path, body))
            if path.startswith("/api/v1/shotgrid/versions"):
                return {"rows": [{"input": "shotgrid: version 4898930", "version": {"code": "bpash_1430_v001"}}]}
            if path == "/api/v1/plan":
                return {"publish": self.verdict}
            return {"id": "j1", "info": {"publish_request": {"step": "comp", "user": "x"}}}
        self.verdict = {"request": {"step": "comp"}}
        self._call, G._call = G._call, call
        self.addCleanup(setattr, G, "_call", self._call)
        os.environ["COMFYFARM_URL"] = "http://farm.example:9090"
        self.addCleanup(os.environ.pop, "COMFYFARM_URL", None)

    def run_graph(self, **data):
        data.setdefault("versionId", 4898930)
        out = io.StringIO()
        with redirect_stdout(out):
            result = G.execute(data)
        return result, out.getvalue()

    def test_queues_the_job_for_the_version(self):
        result, log = self.run_graph(workflow="ltx25_alpha_gen")
        self.assertEqual([c[0] for c in self.calls], ["/api/v1/shotgrid/versions?ids=4898930", "/api/v1/jobs"])
        body = self.calls[-1][1]
        self.assertEqual(body["workflow"], "ltx25_alpha_gen")
        self.assertEqual(body["params"], {"input": "shotgrid: version 4898930"})
        self.assertEqual(body["name"], "daiquiri bpash_1430_v001 ltx25_alpha_gen")
        self.assertIsNone(body["publish"])
        self.assertEqual(result["job"], "j1")
        self.assertFalse(result["dry_run"])
        self.assertIn("[comfyfarm_trigger] queued job j1", log)

    def test_params_go_over_the_default_input(self):
        self.run_graph(workflow="w", params="{'prompt': 'people', 'input': 'mine'}")
        self.assertEqual(self.calls[-1][1]["params"], {"prompt": "people", "input": "mine"})
        self.run_graph(workflow="w", params={"seed": 7})                    # a dict, as dispatchGraph gives it
        self.assertEqual(self.calls[-1][1]["params"], {"input": "shotgrid: version 4898930", "seed": 7})
        self.run_graph(workflow="w", params='{"a": 1}')                     # JSON text is accepted too
        self.assertEqual(self.calls[-1][1]["params"]["a"], 1)

    def test_a_dry_run_only_plans(self):
        result, log = self.run_graph(workflow="w", dryRun=True)
        self.assertEqual([c[0] for c in self.calls][-1], "/api/v1/plan")
        self.assertNotIn("/api/v1/jobs", [c[0] for c in self.calls])
        self.assertTrue(result["dry_run"])
        self.assertIn("nothing was queued", log)

    def test_publish_asks_for_the_daiquiri_note(self):
        self.run_graph(workflow="w", publish=True, description="Daily was generated by automated process")
        self.assertEqual(self.calls[-1][1]["publish"], {"description": "Daily was generated by automated process"})
        self.run_graph(workflow="w", publish=True)                          # no note: the farm's defaults apply
        self.assertEqual(self.calls[-1][1]["publish"], {})

    def test_publish_params_win_over_the_note(self):
        self.run_graph(workflow="w", publish=True, description="note",
                       publishParams="{'step': 'comp', 'description': 'mine', 'dry_run': True}")
        self.assertEqual(self.calls[-1][1]["publish"], {"step": "comp", "description": "mine", "dry_run": True})

    def test_publish_params_without_publish_publish_nothing(self):
        result, log = self.run_graph(workflow="w", publishParams={"step": "comp"})
        self.assertIsNone(self.calls[-1][1]["publish"])
        self.assertIn("WARNING: publishParams without --publish", log)

    def test_a_typo_in_publish_params_is_refused_not_defaulted(self):
        with self.assertRaises(ValueError) as caught:
            self.run_graph(workflow="w", publish=True, publishParams={"stpe": "comp"})
        self.assertIn("stpe", str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_a_publish_by_the_farms_own_graph_keeps_its_outputs_and_its_template(self):
        """Decision 0323: publishParams holds two dicts besides, and the farm's `publish` gets them as they are."""
        said = {"step": "roto", "outputs": {"frames": {"tokens": {"name": "mask"}}, "depth": False},
                "dispatch_template": {"graph": "houdini", "step": "cfx", "variant": "clothSim", "chunk_size": 5,
                                      "options": {"hdri": "studio, soft", "sss": "1.0"}, "disable_daily": True}}
        self.run_graph(workflow="w", publish=True, description="note", publishParams=dict(said))   # dispatchGraph's
        self.assertEqual(self.calls[-1][1]["publish"], dict(said, description="note"))
        self.run_graph(workflow="w", publish=True, publishParams=repr(said))                      # or its text
        self.assertEqual(self.calls[-1][1]["publish"], said)
        sent = len(self.calls)
        for bad in ({"outputs": "frames"}, {"outputs": ["frames"]}, {"outputs": "{'frames': False}"},
                    {"dispatch_template": 3}, {"dispatch_template": None}):
            with self.assertRaises(ValueError) as caught:
                self.run_graph(workflow="w", publish=True, publishParams=bad)
            self.assertIn("publishParams' %s must be a dict" % list(bad)[0], str(caught.exception))
        self.assertEqual(len(self.calls), sent)                             # the farm was asked nothing

    def test_what_the_farm_writes_for_it_is_what_the_graph_reads(self):
        """The Automate's options (comfyfarm.shotgrid.automate.graph_options), split as a shell splits them."""
        from comfyfarm.shotgrid import automate as A
        self.assertEqual(G.GRAPH_KEYS, A.GRAPH_KEYS)
        said = {"outputs": {"frames": {"tokens": {"name": "mask", "variant": "v2"}}},
                "dispatch_template": {"graph": "nuke", "step": "comp", "variant": "Main", "frame_range": "1001-1010",
                                      "description": "Slap comp (auto), 50%", "latest_workfile": True}}
        _, words = A.graph_options("w", {"prompt": "people"}, publish=True, publish_params=said)
        given = dict(A.dispatch_pairs(words))                               # {option: its value, "" for a flag}
        self.assertEqual(sorted(given), ["params", "publish", "publishParams", "workflow"])
        self.run_graph(workflow=given["workflow"], params=given["params"], publish=True,
                       publishParams=given["publishParams"])
        self.assertEqual(self.calls[-1][1]["publish"], said)
        self.assertEqual(self.calls[-1][1]["params"], {"input": "shotgrid: version 4898930", "prompt": "people"})

    def test_a_long_note_is_cut_to_the_farms_limit(self):
        note = "Daily [made here](https://sg.example/detail/Version/1) " + "x" * 600
        self.run_graph(workflow="w", publish=True, description=note)
        sent = self.calls[-1][1]["publish"]["description"]
        self.assertLessEqual(len(sent), G.DESCRIPTION_LIMIT)
        self.assertTrue(sent.endswith("..."))
        self.assertNotIn("https://sg.example", sent)                        # the links lost their urls first
        short = "see [this](https://sg.example/x) one"
        self.run_graph(workflow="w", publish=True, description=short)
        self.assertEqual(self.calls[-1][1]["publish"]["description"], short)   # under the limit: kept whole

    def test_a_dry_run_says_when_the_publish_would_be_refused(self):
        self.verdict = {"why": "step 'xx' is not a step of this show"}
        with self.assertRaises(G.FarmError) as caught:
            self.run_graph(workflow="w", dryRun=True, publish=True)
        self.assertIn("would be refused", str(caught.exception))
        self.assertIn("xx", str(caught.exception))

    def test_it_fails_early_and_says_what_to_put_where(self):
        for data in ({}, {"workflow": "REQUIRED"}, {"workflow": "  "}):
            with self.assertRaises(ValueError) as caught:
                self.run_graph(**data)
            self.assertIn("--workflow", str(caught.exception))
        with self.assertRaises(ValueError) as caught:                       # runGraphPy doesn't check REQUIRED
            self.run_graph(workflow="w", versionId="REQUIRED")
        self.assertIn("versionId", str(caught.exception))
        for bad in ("abc", "12.5", "", None):
            with self.assertRaises(ValueError):
                self.run_graph(workflow="w", versionId=bad)
        with self.assertRaises(ValueError):
            self.run_graph(workflow="w", params="[1, 2]")                   # not a dict
        self.assertEqual(self.calls, [])                                    # nothing reached the farm

    def test_a_version_id_may_arrive_as_text_or_a_number(self):
        for given in (4898930, "4898930", " 4898930 "):
            self.calls.clear()
            self.run_graph(workflow="w", versionId=given)
            self.assertEqual(self.calls[0][0], "/api/v1/shotgrid/versions?ids=4898930")


sys.path.insert(0, str(REPO))
from comfyfarm.definitions import Definition  # noqa: E402
from tests.test_houdini_graph import Publish, Published, Usdcat, stand_in  # noqa: E402

LINK = "https://sg.example/detail/Version/4898930"
SHOT = ("Shot", "drb3", "306025", "306025_0430")
HERO = ("Asset", "drb3", "chrHero")


class ExecuteInputs(unittest.TestCase):
    """Decision 0300: each input the Automate names is the Version that fired it, a placeholder (on the Current
    context, the Version's shot, or a Custom one) or a path; the outputs go to the Version's shot."""

    def setUp(self):
        self.calls = []
        self.workflows = {"workflows": [Definition(REPO / "workflows" / n).schema()
                                        for n in ("nedo_cloth", "flux2_klein_edit", "wan_vace_inpainting")
                                        if (REPO / "workflows" / n).is_dir()]}
        self.version = {"code": "306025_0430_anim_v012", "show": "drb3", "sequence": "306025",
                        "shot": "306025_0430", "asset": None}

        def call(path, body=None):
            self.calls.append((path, body))
            if path.startswith("/api/v1/shotgrid/versions"):
                return {"rows": [{"input": LINK, "version": self.version}]}
            if path == "/api/v1/workflows":
                return self.workflows
            if path == "/api/v1/plan":
                return {}
            return {"id": "j1"}
        G._call, self._call = call, G._call
        self.addCleanup(setattr, G, "_call", self._call)
        os.environ["COMFYFARM_URL"] = "http://farm.example:9090"
        self.addCleanup(os.environ.pop, "COMFYFARM_URL", None)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root, True))
        self.anim = root / "anim" / "v12"
        self.anim.mkdir(parents=True)
        (root / "cloth" / "v3").mkdir(parents=True)
        body = Publish("animation.char01.body.A.hi", "deformedGeometry.usd",
                       [Published(12, "apr", [self.anim.as_posix() + "/body.usd"])])
        cloth = Publish("model.main.cloth.A.hi", "geometry.usd",
                        [Published(3, "apr", [(root / "cloth" / "v3").as_posix() + "/cloth.usd"])])
        plate = Publish("mp01.acescg.undistorted.main", "plate",
                        [Published(5, "apr", ["/s/p5/p.1001-1084#.exr"])])
        contexts, package, self.manager = stand_in({SHOT: [body, plate], HERO: [cloth]})
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)
        G.R._shell, shell = Usdcat(), G.R._shell
        self.addCleanup(setattr, G.R, "_shell", shell)

    def run_graph(self, **data):
        data.setdefault("versionId", 4898930)
        out = io.StringIO()
        with redirect_stdout(out):
            result = G.execute(data)
        return result, out.getvalue()

    def test_nedo_on_the_shots_animation(self):
        """Peter's case: the cloth is the character's (Custom), the body the animation of the shot that fired
        (Current), and the outputs go to that shot."""
        garment = "publish: project=drb3 asset=chrHero type=geometry.usd name=model.main.cloth.A.hi version=approved"
        body = "publish: type=deformedGeometry.usd name=animation.char01.body.A.hi version=approved frames=1001-1100"
        result, log = self.run_graph(workflow="nedo_cloth", inputParam="none",
                                     params={"garment": garment, "body": body, "fabric": "medium"})
        sent = self.calls[-1][1]
        self.assertEqual(self.calls[-1][0], "/api/v1/jobs")
        self.assertEqual(sent["params"]["body"], self.anim.as_posix() + "/body.usd 1001-1100")
        self.assertTrue(sent["params"]["garment"].endswith("/cloth/v3/cloth.usd"))
        self.assertEqual(sent["params"]["fabric"], "medium")
        self.assertNotIn("input", sent["params"])                            # --inputParam none
        self.assertEqual(sent["outputs_at"], {"show": "drb3", "sequence": "306025", "shot": "306025_0430"})
        self.assertEqual(sent["published_inputs"]["body"]["where"], "drb3 306025 306025_0430")
        self.assertEqual(sent["published_inputs"]["garment"]["version"], 3)
        self.assertEqual([c[0] for c in self.calls].count("/api/v1/workflows"), 1)   # asked once, for both
        self.assertIn("body: deformedGeometry.usd animation.char01.body.A.hi in drb3 306025 306025_0430, Latest "
                      "Approved is v12 (apr)", log)
        self.assertIn("its outputs go to drb3 306025_0430, the Version's", log)
        self.assertEqual(result["sources"]["body"]["version"], 12)

    def test_the_version_with_its_frame(self):
        self.run_graph(workflow="flux2_klein_edit", inputParam="none", params={"input": "fired middle",
                                                                               "prompt": "fired"})
        sent = self.calls[-1][1]
        self.assertEqual(sent["params"], {"input": LINK + " middle", "prompt": "fired"})   # a prompt stays text
        self.assertEqual(self.calls[1][0], "/api/v1/workflows")
        self.run_graph(workflow="flux2_klein_edit", params={"input": "fired 1042"})
        self.assertEqual(self.calls[-1][1]["params"]["input"], LINK + " 1042")

    def test_as_before_the_version_is_the_input(self):
        self.run_graph(workflow="sam3_mask", params={"prompt": "people"})
        self.assertEqual([c[0] for c in self.calls], ["/api/v1/shotgrid/versions?ids=4898930", "/api/v1/jobs"])
        self.assertEqual(self.calls[-1][1]["params"], {"input": LINK, "prompt": "people"})
        self.assertEqual(self.calls[-1][1]["outputs_at"]["shot"], "306025_0430")
        self.assertNotIn("published_inputs", self.calls[-1][1])

    def test_a_current_placeholder_on_a_version_with_no_shot(self):
        self.version = {"code": "x", "show": "drb3", "sequence": None, "shot": None, "asset": None}
        with self.assertRaises(G.PublishError) as e:
            self.run_graph(workflow="flux2_klein_edit", params={"input": "publish: type=plate name=x frame=first"})
        self.assertIn("Give the input a Custom context", str(e.exception))
        self.assertNotIn("/api/v1/jobs", [c[0] for c in self.calls])

    def test_a_missing_publish_names_the_automate(self):
        with self.assertRaises(G.PublishError) as e:
            self.run_graph(workflow="nedo_cloth", inputParam="none",
                           params={"garment": "/r/cloth.usd", "body": "publish: type=deformedGeometry.usd name=nope"})
        self.assertIn("the Automate's input (Automate tab)", str(e.exception))
        self.assertNotIn("wire", str(e.exception))
        self.assertNotIn("/api/v1/jobs", [c[0] for c in self.calls])

    def test_an_input_param_that_isnt_a_name(self):
        with self.assertRaises(ValueError):
            self.run_graph(workflow="w", inputParam="a b")


class AutomateWords(unittest.TestCase):
    """The resolver's two readings for an Automate (decision 0300), as the graph's copy has them."""

    def test_fired(self):
        self.assertEqual(G.R.fired("fired", LINK), LINK)
        self.assertEqual(G.R.fired(" fired last ", LINK), LINK + " last")
        self.assertEqual(G.R.fired("fired -3", LINK), LINK + " -3")
        for other in ("fire", "fired up", "/r/fired.exr", "publish: type=x name=y", ""):
            self.assertIsNone(G.R.fired(other, LINK), other)

    def test_in_context(self):
        shot = {"show": "drb3", "sequence": "306025", "shot": "306025_0430"}
        self.assertEqual(G.R.in_context("publish: type=plate name=x", shot),
                         "publish: project=drb3 sequence=306025 shot=306025_0430 type=plate name=x")
        self.assertEqual(G.R.in_context("publish: type=plate name=x", {"show": "drb3", "asset": "chrHero"}),
                         "publish: project=drb3 asset=chrHero type=plate name=x")
        custom = "publish: project=bri3 asset=envSchool type=precomp name=x"
        self.assertEqual(G.R.in_context(custom, shot), custom)                # its own context
        for version in ({}, {"show": "drb3"}, {"show": "drb3", "shot": "loose"}, {"show": "a b", "asset": "x"}):
            with self.assertRaises(G.PublishError, msg=version):
                G.R.in_context("publish: type=plate name=x", version)
        with self.assertRaises(G.PublishError) as e:
            G.R.in_context("publish: asset=x type=plate name=x", shot)
        self.assertIn("without project=", str(e.exception))


class TheFarmsAddress(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.environ.pop, "COMFYFARM_ADDRESS_FILE", None)
        os.environ.pop("COMFYFARM_URL", None)

    def test_the_environment_wins_then_manager_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manager.json"
            path.write_text(json.dumps({"url": "http://m.example:9090/"}), encoding="utf-8")
            os.environ["COMFYFARM_ADDRESS_FILE"] = str(path)
            self.assertEqual(G._base_url(), "http://m.example:9090")
            os.environ["COMFYFARM_URL"] = "http://other.example:1/"
            self.addCleanup(os.environ.pop, "COMFYFARM_URL", None)
            self.assertEqual(G._base_url(), "http://other.example:1")

    def test_a_missing_address_says_where_it_looked(self):
        os.environ["COMFYFARM_ADDRESS_FILE"] = "/nonexistent/manager.json"
        with self.assertRaises(G.FarmError) as caught:
            G._base_url()
        self.assertIn("/nonexistent/manager.json", str(caught.exception))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manager.json"
            path.write_text("{}", encoding="utf-8")
            os.environ["COMFYFARM_ADDRESS_FILE"] = str(path)
            with self.assertRaises(G.FarmError) as caught:
                G._base_url()
            self.assertIn("no url", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
