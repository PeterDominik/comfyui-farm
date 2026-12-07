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
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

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

    def test_its_parameters(self):
        g = json.loads(BUILD.text())
        values = {k: v[0]["_value"][0]["parameters"]["value"] for k, v in g["parameters"].items()}
        self.assertEqual(values, {"versionId": "REQUIRED", "workflow": "REQUIRED", "params": {}, "dryRun": False,
                                  "publish": False, "publishParams": {}, "description": ""})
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
    STDLIB = {"__future__", "ast", "getpass", "json", "os", "re", "socket", "sys", "urllib", "urllib2"}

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
