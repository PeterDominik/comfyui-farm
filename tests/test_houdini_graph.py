"""The farm's Houdini graph, comfyfarm_houdini (graphs/comfyfarm_houdini, decision 0198): the graph
file is what build.py writes, with the parameters dispatchGraph needs; its script resolves
`latest:` frames, takes a publish's show and shot from the ROP's context, and asks the farm to
plan or queue the job. The farm is a stand-in: nothing is queued.

    python -m unittest tests.test_houdini_graph -v
"""

import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "graphs" / "comfyfarm_houdini"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILD = load("comfyfarm_houdini_build", HERE / "build.py")
G = load("comfyfarm_houdini_script", HERE / "resources" / "comfyfarm_houdini.py")


class Graph(unittest.TestCase):
    def test_the_file_is_what_build_writes(self):
        self.assertEqual((HERE / "comfyfarm_houdini.json").read_text(encoding="utf-8"), BUILD.text(),
                         "Run python graphs/comfyfarm_houdini/build.py")

    def test_its_parameters(self):
        g = json.loads(BUILD.text())
        values = {k: v[0]["_value"][0]["parameters"]["value"] for k, v in g["parameters"].items()}
        self.assertEqual(values, {"workflow": "REQUIRED", "input": "REQUIRED", "params": {}, "dryRun": False,
                                  "publish": False, "publishParams": {}, "project": "", "entity": ""})
        self.assertNotIn("versionId", values)                                     # frames, not a Version
        nodes = {n["_id"]: n for n in g["topLevelNodes"]}
        run = [n for n in g["topLevelNodes"] if n.get("classDefinition") == "PythonProcess"][0]
        script = nodes[run["inputParameters"]["processScript"]["_id"]]
        self.assertEqual(script["parameters"]["filePath"], "resources/comfyfarm_houdini.py")
        # Every Data node reaches the process through the merges.
        seen, todo = set(), [run["inputParameters"]["processInput"]["_id"]]
        while todo:
            i = todo.pop()
            seen.add(i)
            n = nodes.get(i)
            if n and n.get("classDefinition") == "Merge":
                todo += [p["_id"] for p in n["inputParameters"].values()]
        data = {v[0]["_value"][0]["_id"] for v in g["parameters"].values()}
        self.assertLessEqual(data, seen)


class Latest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, True))
        for v in ("v3", "v4", "v12", "vx", "notes"):
            (self.root / "precomp" / v).mkdir(parents=True)
        (self.root / "precomp" / "v20.txt").write_text("not a folder")
        self.base = self.root.as_posix() + "/precomp"

    def test_the_newest_version_folder_and_its_name(self):
        got = G.latest(f"{self.base}/v4/x_v4.%04d.exr 1001-1010")
        self.assertEqual(got, f"{self.base}/v12/x_v12.%04d.exr 1001-1010")
        self.assertEqual(G.latest(f"{self.base}/v12/x.%04d.exr"), f"{self.base}/v12/x.%04d.exr")
        self.assertEqual(G.latest(f"{self.base}/v3/v3x_v3.exr 1001"), f"{self.base}/v12/v3x_v12.exr 1001")

    def test_padding_is_kept(self):
        (self.root / "precomp" / "v013").mkdir()
        self.assertEqual(G.latest(f"{self.base}/v004/x_v004.%04d.exr"), f"{self.base}/v013/x_v013.%04d.exr")

    def test_what_it_refuses(self):
        with self.assertRaises(ValueError):
            G.latest("/r/render/x.%04d.exr 1-2")                                  # no version folder
        with self.assertRaises(ValueError):
            G.latest(f"{self.root.as_posix()}/nothing/v1/x.exr")                  # nothing to list


class Execute(unittest.TestCase):
    def setUp(self):
        self.calls = []

        def call(path, body=None):
            self.calls.append((path, body))
            if path == "/api/v1/plan":
                return {"publish": {"request": {"step": "comp"}}}
            return {"id": "j1", "info": {"publish_request": {"step": "comp", "user": "x"}}}
        self._call, G._call = G._call, call
        self.addCleanup(setattr, G, "_call", self._call)
        os.environ["COMFYFARM_URL"] = "http://farm.example:9090"
        self.addCleanup(os.environ.pop, "COMFYFARM_URL", None)

    def run_graph(self, **data):
        out = io.StringIO()
        with redirect_stdout(out):
            result = G.execute(data)
        return result, out.getvalue()

    def test_queues_the_frames(self):
        result, log = self.run_graph(workflow="sam3_mask", input="/r/x.%04d.exr 1001-1010",
                                     params="{'prompt': 'people'}", dryRun=False, publish=False, publishParams={},
                                     project="bri3", entity="301011_0070")
        path, body = self.calls[-1]
        self.assertEqual(path, "/api/v1/jobs")
        self.assertEqual(body["params"], {"prompt": "people", "input": "/r/x.%04d.exr 1001-1010"})
        self.assertEqual((body["name"], body["publish"]), ("houdini x.%04d.exr sam3_mask", None))
        self.assertEqual(result["job"], "j1")
        self.assertIn("[comfyfarm_houdini] queued job j1", log)

    def test_publish_takes_the_rop_context(self):
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, publishParams={}, project="bri3",
                       entity="301011_0070")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "bri3", "shot": "301011_0070"})
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, publishParams="{'shot': '301011_0080'}",
                       project={"type": "Project", "name": "bri3"}, entity="/shows/bri3/301011/301011_0070")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "bri3", "shot": "301011_0080"})
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, project="", entity="has space")
        self.assertEqual(self.calls[-1][1]["publish"], {})                       # the farm reads the path

    def test_dry_run_only_plans(self):
        result, log = self.run_graph(workflow="w", input="/r/x.exr", dryRun=True, publish=True)
        self.assertEqual([c[0] for c in self.calls], ["/api/v1/plan"])
        self.assertTrue(result["dry_run"])
        self.assertIn("nothing was queued", log)

    def test_what_it_refuses(self):
        for data in ({"workflow": "REQUIRED", "input": "/r/x.exr"}, {"workflow": "w", "input": "REQUIRED"},
                     {"workflow": "w", "input": "/r/x.exr", "publish": True, "publishParams": {"colour": 1}}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.run_graph(**data)
        self.assertEqual(self.calls, [])

    def test_the_nodes_error_reaches_the_log(self):
        with self.assertRaises(ValueError) as e:
            self.run_graph(workflow="w", input="error:/out/n: Input is A path, and the path is empty.")
        self.assertEqual(str(e.exception), "The ComfyFarm node had no input when it was submitted: "
                                           "/out/n: Input is A path, and the path is empty.")


if __name__ == "__main__":
    unittest.main()
