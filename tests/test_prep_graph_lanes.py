"""The prep graph, comfyfarm_prep (graphs/comfyfarm_prep, decision 0305): the graph file is what build.py writes,
eight lanes that hang on the job alone; its script asks the farm for the job's conversions, runs its lane in the
farm's Python with the farm's own code (build.py's copy of comfyfarm/fileio), and tells the farm how it went.

The farm here is the manager's own prep (decision 0304), called as the API would; the lanes run for real, in this
Python, with the stand-in oiiotool. A blade sees show storage at its studio paths: the stand-in moves them under a
temporary folder.

    python -m unittest tests.test_prep_graph_lanes -v
"""

import ast
import asyncio
import importlib.util
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "graphs" / "comfyfarm_prep"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_prep_graph import (FRAMES, LABEL, PLATE, STUDIO, TYPED, TYPED_USDC, USDC, AlembicBase, Base,  # noqa: E402
                             TypedBase)
from test_textures import FAKE_OIIOTOOL  # noqa: E402

from comfyfarm.fileio import cache as K  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILD = load("comfyfarm_prep_build", HERE / "build.py")
G = load("comfyfarm_prep_script", HERE / "resources" / "comfyfarm_prep.py")
LOAD_RESOLVER = G._load_resolver                  # the script's own, before a test stands in for it
LANE = load("comfyfarm_prep_lane", HERE / "resources" / "comfyfarm_prep_lane.py")
NODE = "rodeofx.com:rdo_graph_core/Node"


class Graph(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads(BUILD.text())

    def test_the_file_is_what_build_writes(self):
        self.assertEqual((HERE / "comfyfarm_prep.json").read_text(encoding="utf-8"), BUILD.text(),
                         "Run python graphs/comfyfarm_prep/build.py")

    def test_the_lanes_code_is_a_copy_of_the_farms(self):
        """One fileio: the lane converts and keeps frames with the farm's own code, copied beside it so the folder
        stands alone in the bank, as the resolver's copy (decision 0292)."""
        written = BUILD.copies()
        self.assertEqual(sorted(p.name for p in written), sorted(p.name for p in BUILD.COPY.glob("*.py")),
                         "Run python graphs/comfyfarm_prep/build.py")
        for path, text in written.items():
            copy = path.read_text(encoding="utf-8")
            self.assertEqual(copy, text, f"{path.name}: run python graphs/comfyfarm_prep/build.py")
            self.assertTrue(copy.startswith(f"# A copy of comfyfarm/fileio/{path.name}, written by"))
            self.assertTrue(copy.endswith((REPO / "comfyfarm" / "fileio" / path.name).read_text(encoding="utf-8")))
        self.assertLessEqual({"cache.py", "convert.py", "wire.py", "errors.py", "outputs.py"},
                             {p.name for p in written})

    def test_the_first_lanes_resolver_is_a_copy_of_the_farms(self):
        """One resolver: the first lane makes an Alembic input one USD with the flatten the Houdini graph runs, from
        a copy beside the script (decision 0307)."""
        copy = (HERE / "resources" / "comfyfarm_resolver.py").read_text(encoding="utf-8")
        self.assertEqual(copy, BUILD.resolver(), "Run python graphs/comfyfarm_prep/build.py")
        self.assertTrue(copy.startswith("# A copy of comfyfarm/publish/resolver.py, written by "
                                        "graphs/comfyfarm_prep/build.py"))
        self.assertTrue(copy.endswith((REPO / "comfyfarm" / "publish" / "resolver.py").read_text(encoding="utf-8")))

    def test_check_says_when_a_copy_is_stale_or_left_over(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(BUILD, "COPY", Path(tmp)), \
                mock.patch.object(BUILD, "HERE", Path(tmp)):
            with redirect_stdout(io.StringIO()):
                BUILD.main([])
                self.assertEqual(BUILD.main(["--check"]), 0)
            (Path(tmp) / "cache.py").write_text("# changed by hand\n", encoding="utf-8")
            (Path(tmp) / "gone.py").write_text("", encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(BUILD.main(["--check"]), 1)
            self.assertIn("cache.py: differs from build.py: run it", out.getvalue())
            self.assertIn("gone.py: not one build.py writes: run it", out.getvalue())
            with redirect_stdout(io.StringIO()):
                BUILD.main([])
            self.assertFalse((Path(tmp) / "gone.py").exists())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(BUILD.main(["--check"]), 0)

    def test_its_parameter(self):
        """The farm's job id, which dispatchGraph requires: the rest the graph asks the farm for."""
        self.assertEqual(list(self.graph["parameters"]), ["job"])
        data = self.graph["parameters"]["job"][0]["_value"][0]
        self.assertEqual((data["classDefinition"], data["parameters"]), ("Data", {"name": "job", "value": "REQUIRED"}))

    def test_eight_lanes_that_hang_on_the_job_alone(self):
        """Nothing wires one lane to another, so each is a task of its own (dispatchGraph's pre-expanded mode)."""
        nodes = {n["_id"]: n for n in self.graph["topLevelNodes"] if "classDefinition" in n}
        job = self.graph["parameters"]["job"][0]["_value"][0]["_id"]
        runs = [n for n in nodes.values() if n["classDefinition"] == "PythonProcess"]
        self.assertEqual(len(runs), BUILD.LANES)
        self.assertEqual(BUILD.LANES, 8)
        script = {n["inputParameters"]["processScript"]["_id"] for n in runs}
        self.assertEqual(len(script), 1)
        self.assertEqual(nodes[script.pop()]["parameters"], {"exists": True, "filePath": "resources/comfyfarm_prep.py"})
        self.assertTrue((HERE / "resources" / "comfyfarm_prep.py").is_file())
        lanes = []
        for run in runs:
            self.assertEqual(run["parameters"]["rezPackages"], None)        # in the job's own process, as 8.2 says
            merge = nodes[run["inputParameters"]["processInput"]["_id"]]
            self.assertEqual(merge["classDefinition"], "Merge")
            self.assertEqual(merge["inputParameters"]["data1"]["_id"], job)
            lane = nodes[merge["inputParameters"]["data2"]["_id"]]
            self.assertEqual((lane["classDefinition"], lane["parameters"]["name"]), ("Data", "lane"))
            lanes.append(lane["parameters"]["value"])
        self.assertEqual(lanes, [{"index": i, "of": 8} for i in range(8)])

    def test_every_node_has_its_own_id(self):
        ids = []

        def walk(obj):
            if isinstance(obj, dict):
                if "classDefinition" in obj or obj.get("_type", "").endswith("/tuple"):
                    ids.append(obj["_id"])
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)
        walk(self.graph)
        self.assertEqual(len(ids), len(set(ids)))


class WhatAGraphJobCanRun(unittest.TestCase):
    """comfyfarm_prep.py runs in the graph job's own process, in the show's Python: 2.7 on older shows."""

    NOT_IN_27 = (ast.JoinedStr, ast.AnnAssign, ast.Nonlocal, ast.YieldFrom, ast.AsyncFunctionDef, ast.Await,
                 ast.NamedExpr)
    STDLIB = {"__future__", "getpass", "json", "os", "socket", "subprocess", "sys", "tempfile", "urllib", "urllib2",
              "imp", "importlib"}                   # the resolver's copy, loaded by its path (decision 0307)

    def setUp(self):
        self.tree = ast.parse((HERE / "resources" / "comfyfarm_prep.py").read_text(encoding="utf-8"))

    def test_no_python_3_only_syntax(self):
        for node in ast.walk(self.tree):
            self.assertNotIsInstance(node, self.NOT_IN_27, "line %s" % getattr(node, "lineno", "?"))
            if isinstance(node, ast.arg):
                self.assertIsNone(node.annotation, "an annotation, line %s" % node.lineno)
            if isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.assertEqual(node.args.kwonlyargs, [], "a keyword-only argument, line %s" % node.lineno)
                if isinstance(node, ast.FunctionDef):
                    self.assertIsNone(node.returns, "a return annotation, line %s" % node.lineno)
            if isinstance(node, ast.Raise):
                self.assertIsNone(node.cause, "raise from, line %s" % node.lineno)
            if isinstance(node, ast.Starred):
                self.fail("a starred expression, line %s" % node.lineno)

    def test_the_standard_library_only(self):
        imported = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        self.assertLessEqual(imported, self.STDLIB, "a graph job's Python may lack anything else")

    def test_print_is_the_function_and_it_defines_what_the_engine_calls(self):
        futures = [n for n in self.tree.body if isinstance(n, ast.ImportFrom) and n.module == "__future__"]
        self.assertIn("print_function", {a.name for f in futures for a in f.names})
        execute = [n for n in self.tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute"]
        self.assertEqual([a.arg for a in execute[0].args.args], ["processInput", "processArguments"])


class TheLaneStandsAlone(unittest.TestCase):
    """comfyfarm_prep_lane.py runs with `python -I` in the farm's Python on a blade, with no checkout of the farm:
    the standard library and the copy beside it."""

    def test_the_lane_imports_the_standard_library_and_its_copy(self):
        tree = ast.parse((HERE / "resources" / "comfyfarm_prep_lane.py").read_text(encoding="utf-8"))
        imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                    for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import) else [n])}
        self.assertEqual(sorted(imported - set(sys.stdlib_module_names)), ["comfyfarm_fileio"])

    def test_the_copy_needs_nothing_else_to_be_imported(self):
        """Its `from ..config` are type hints (TYPE_CHECKING), and OpenImageIO, PyOpenColorIO and imageio_ffmpeg
        are tried inside a function: a module imports with the standard library alone."""
        for path in sorted(BUILD.COPY.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    self.assertTrue({a.name.split(".")[0] for a in node.names} <= set(sys.stdlib_module_names),
                                    f"{path.name} line {node.lineno}")
                elif isinstance(node, ast.ImportFrom):
                    self.assertTrue(node.level == 1 or node.module.split(".")[0] in sys.stdlib_module_names
                                    | {"__future__"}, f"{path.name} line {node.lineno}")
                elif isinstance(node, ast.If) and "TYPE_CHECKING" not in ast.dump(node.test):
                    self.assertFalse([n for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom))],
                                     f"{path.name} line {node.lineno}")

    def test_it_runs_with_python_isolated(self):
        """Without the repo on its path, as on a blade: its usage, from the copy alone."""
        import subprocess
        r = subprocess.run([sys.executable, "-I", "-B", str(HERE / "resources" / "comfyfarm_prep_lane.py")],
                           capture_output=True, text=True, cwd=tempfile.gettempdir())
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("One lane of the prep graph", r.stderr)

    def test_each_lane_its_run_of_frames(self):
        frames = list(range(1001, 1011))
        runs = [LANE.share(frames, i, 4) for i in range(4)]
        self.assertEqual(runs, [[1001, 1002], [1003, 1004, 1005], [1006, 1007], [1008, 1009, 1010]])
        self.assertEqual([f for r in runs for f in r], frames)
        self.assertEqual([len(LANE.share(frames[:3], i, 8)) for i in range(8)], [0, 0, 1, 0, 0, 1, 0, 1])

    def test_the_command(self):
        run = {"packages": [], "python": "/usr/bin/python3.11", "rez": "/rez"}
        lane = str(HERE / "resources" / "comfyfarm_prep_lane.py")
        self.assertEqual(G.command(run, "/tmp/w.json", 2, 8),
                         ["/usr/bin/python3.11", "-I", "-B", lane, "/tmp/w.json", "2", "8"])
        run["packages"] = ["python-3.11", "openimageio"]
        self.assertEqual(G.command(run, "/tmp/w.json", 0, 8),
                         ["/rez", "env", "python-3.11", "openimageio", "--", "/usr/bin/python3.11", "-I", "-B", lane,
                          "/tmp/w.json", "0", "8"])


class LaneBase(Base):
    """The graph's eight lanes for a job the manager held, each run as Tractor would run its task."""

    blade = None          # a stand-in for the OCIO config a blade reads, when it isn't the farm's

    def prep(self):
        # The stand-in oiiotool is in the repo, which the farm's answer names as @repo: the blade's is this one.
        return {"python": sys.executable, "oiiotool": FAKE_OIIOTOOL, "frame_workers": 2, "repo": str(REPO)}

    def setUp(self):
        super().setUp()
        self.log = f"{self.root}/oiio.log"
        os.environ["FAKE_OIIOTOOL_LOG"] = self.log
        self.addCleanup(os.environ.pop, "FAKE_OIIOTOOL_LOG", None)
        self.told = []
        patcher = mock.patch.object(G, "_call", self.call)
        patcher.start()
        self.addCleanup(patcher.stop)
        mock.patch.object(G, "_base_url", lambda: "http://farm:8100").start()
        self.addCleanup(mock.patch.stopall)

    def call(self, path, body=None):
        """The farm's API, as app.py answers it, and a blade's view of show storage."""
        job_id = path.split("/")[4]
        if body is None:
            work = json.dumps(self.farm.preps.work(job_id)).replace('"/rdo/shows/', f'"{self.root}/shows/')
            work = json.loads(work)
            for item in work.get("inputs") or []:
                item["convert"]["config"] = self.blade or item["convert"]["config"]
            return work
        self.told.append(body)
        return self.farm.preps.report(job_id, **body)

    def lane(self, job, i, of=8):
        with redirect_stdout(io.StringIO()) as out:
            try:
                return G.execute({"job": job["id"], "lane": {"index": i, "of": of}}), out.getvalue()
            except Exception as e:      # noqa: BLE001  the log, for the failure's message
                e.log = out.getvalue()
                raise

    def kept(self, job):
        c = dict(job["info"]["input"]["convert"])
        where = K.folder(c)
        return sorted(os.listdir(where)) if os.path.isdir(where) else []



class Lanes(LaneBase):
    def test_the_lanes_keep_the_frames_and_the_job_joins_the_queue(self):
        job = self.submit()
        self.round()
        results = []
        for i in range(8):
            self.assertNotIn(job["id"], self.queued())                      # held until every lane is in
            results.append(self.lane(job, i)[0])
        self.assertEqual([r["kept"] for r in results], [0, 1, 0, 1, 0, 1, 0, 1])     # 4 frames, 8 lanes
        self.assertIn(job["id"], self.queued())
        rec = self.farm.store.prep(job["id"])
        self.assertEqual((rec["state"], rec["kept"]), ("done", 4))
        self.assertEqual(self.kept(job), [f"{PLATE}.{f}.png" for f in range(1001, 1005)])
        c = dict(job["info"]["input"]["convert"])
        for f in range(1001, 1005):                                         # each with its EXR's time
            self.assertEqual(os.stat(K.folder(c) + c["dst_pattern"] % f).st_mtime_ns,
                             os.stat(f"{self.dir}/{PLATE}.{f}.exr").st_mtime_ns)
        by_frame = {f: f"{PLATE}.{f}.exr" for f in range(1001, 1005)}
        self.assertEqual(K.Cache(c).missing(by_frame, list(by_frame)), [])  # its GPU machine converts nothing
        self.assertEqual([b["lane"] for b in self.told], list(range(8)))
        self.assertEqual({b["lanes"] for b in self.told}, {8})

    def test_its_log_says_what_it_did(self):
        job = self.submit()
        self.round()
        _, log = self.lane(job, 1)
        self.assertIn(f"lane 2 of 8 for job {job['id']}", log)
        self.assertIn(f"running {sys.executable} -I -B ", log)
        self.assertIn("input: frames 1001-1001 of ", log)
        self.assertIn("lane 2 of 8: 1 frames converted and kept", log)

    def test_a_lane_that_fails_lets_the_job_go_and_fails_its_task(self):
        job = self.submit()
        self.round()
        Path(f"{self.dir}/ai_preprocess").write_bytes(b"")              # in the way: no folder can be made there
        self.lane(job, 0)                                                   # no frames of its own
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 1)
        self.assertIn("Lane 2 of 8: The converted frames couldn't be kept in", str(e.exception))
        self.assertIn(job["id"], self.queued())                             # the GPU converts, as before
        warning = self.farm.store.get(job["id"])["warnings"][-1]
        self.assertIn("its lane 2 of 8: The converted frames couldn't be kept", warning)
        self.assertIn("its GPU machine converts the frames the cache doesn't keep", warning)

    def test_a_lane_that_cant_start(self):
        job = self.submit()
        self.round()
        self.farm.cfg.convert.prep.python = f"{self.root}/no/python"
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 1)
        self.assertIn("The lane stopped before it said how it went (exit None): Can't run", str(e.exception))
        self.assertIn(job["id"], self.queued())

    def test_a_blade_whose_ocio_config_isnt_the_farms(self):
        job = self.submit()
        self.round()
        self.blade = f"{self.root}/bank/ocio/config.ocio"
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 1)
        self.assertIn(f"There is no OCIO config at {self.blade}: copy the repo's ocio/ folder", str(e.exception))
        os.makedirs(f"{self.root}/bank/ocio")
        Path(self.blade).write_text("ocio_profile_version: 2\n# an older copy\n")
        job = self.submit()
        self.round()
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 1)
        self.assertIn("isn't the farm's, so the frames would be kept where its GPU machines never look",
                      str(e.exception))
        self.assertEqual(self.kept(job), [])

    def test_a_job_cancelled_while_it_waited_is_converted_all_the_same(self):
        job = self.submit()
        self.round()
        asyncio.run(self.farm.cancel(job["id"]))
        self.farm.preps.tick()
        result, log = self.lane(job, 3)
        self.assertEqual(result["kept"], 1)
        self.assertIn("The job isn't waiting for it any more", log)
        self.assertIn("Its prep is cancelled already", log)
        self.assertEqual(self.kept(job), [f"{PLATE}.1002.png"])

    def test_a_job_the_farm_has_no_prep_for(self):
        job = self.submit(FRAMES.replace("1001-1004", "1001-1002"))     # not over: never held
        result, log = self.lane(job, 0)
        self.assertEqual(result["kept"], 0)
        self.assertIn("Nothing to convert: The farm has no prep for that job.", log)
        self.assertEqual(self.told, [])

    def test_what_it_refuses(self):
        with self.assertRaisesRegex(ValueError, "No job: the farm dispatches this graph with --job"):
            G.execute({"job": "REQUIRED", "lane": {"index": 0, "of": 8}})
        with self.assertRaisesRegex(ValueError, "build the graph again"):
            G.execute({"job": "x", "lane": {"index": 8, "of": 8}})
        with self.assertRaisesRegex(ValueError, "build the graph again"):
            G.execute({"job": "x", "lane": None})



class Usdcat:
    """The graph's own copy of the resolver, whose usdcat is a stand-in that writes the file."""

    def setUp(self):
        super().setUp()
        self.usdcats = []
        self.usdcat_fails = None
        resolver = load("comfyfarm_prep_resolver", HERE / "resources" / "comfyfarm_resolver.py")
        resolver._shell = self.usdcat
        mock.patch.object(G, "_load_resolver", lambda: resolver).start()

    def usdcat(self, argv):
        """The pipeline's usdcat in its login shell: the target after -o, written whole (or not, failing)."""
        self.usdcats.append(argv[-1])
        if self.usdcat_fails:
            return 1, self.usdcat_fails
        words = shlex.split(argv[-1])
        Path(words[words.index("-o") + 1]).write_bytes(b"PXR-USDC flattened")
        return 0, ""


class AlembicLanes(Usdcat, LaneBase, AlembicBase):
    """A job whose input is a USD over an Alembic (decision 0307): the graph's first lane makes it one USD with the
    resolver's flatten, from the graph's own copy of the resolver."""

    def test_the_first_lane_makes_the_usd_and_the_job_joins_the_queue(self):
        job = self.submit()
        self.round()
        result, log = self.lane(job, 0)
        self.assertEqual(result["kept"], 0)
        self.assertEqual(Path(self.made_at).read_bytes(), b"PXR-USDC flattened")
        [command] = self.usdcats
        self.assertIn("set_context.sh xyz && ", command)
        source = f"{self.root}/shows/xyz/.published/abc/abc_0010/deformedGeometry/v3/payload.usd"
        self.assertIn(f"usdcat --flatten {shlex.quote(source)} -o ", command)   # quoted where needed (Windows: ~)
        self.assertIn(f"{LABEL}: one USD in ", log)
        self.assertNotIn("running ", log)                                   # no frames: no lane process
        for i in range(1, 8):                                               # the other lanes have nothing to do
            self.assertEqual(self.lane(job, i)[0]["kept"], 0)
        self.assertEqual(len(self.usdcats), 1)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["waits_for"]), ("queued", None))
        self.assertIn(job["id"], self.queued())
        self.assertEqual(job["params"]["geometry"], USDC)

    def test_a_usdcat_that_fails_fails_the_lane_and_the_job(self):
        job = self.submit()
        self.round()
        self.usdcat_fails = "Error: no plugin to read abc files"
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 0)
        self.assertIn("Lane 1 of 8: " + LABEL + " is a USD over Alembic, and the pipeline's usdcat couldn't make it "
                      "one USD the farm reads (exit code 1 on ", str(e.exception))
        self.assertIn("Error: no plugin to read abc files", str(e.exception))
        job = self.farm.store.get(job["id"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("Error: no plugin to read abc files", job["error"])
        self.assertIn(f"needs the USD it makes of the Alembic ({USDC}), which isn't there", job["error"])

    def test_made_by_a_job_before_the_lane_reads_it_as_it_is(self):
        job = self.submit()
        self.round()
        self.make_usd()
        result, log = self.lane(job, 0)
        self.assertEqual(self.usdcats, [])
        self.assertIn("made into one USD before", log)

    def test_a_graph_folder_without_its_resolver(self):
        mock.patch.object(G, "RESOLVER", f"{self.root}/nowhere/comfyfarm_resolver.py").start()
        mock.patch.object(G, "_load_resolver", LOAD_RESOLVER).start()      # the script's own, not the stand-in
        job = self.submit()
        self.round()
        with self.assertRaises(G.LaneError) as e:
            self.lane(job, 0)
        self.assertIn("comfyfarm_resolver.py is missing: the graph's folder in the bank is incomplete. Copy the whole "
                      "graphs/comfyfarm_prep folder there again.", str(e.exception))
        self.assertEqual(self.farm.store.get(job["id"])["status"], "failed")



class TypedLanes(Usdcat, LaneBase, TypedBase):
    """An Alembic typed as a path (decision 0309): the first lane makes its USD stamped with the Alembic's time, and
    makes it again once the Alembic is written again."""

    def test_the_first_lane_makes_it_with_the_alembics_time(self):
        job = self.submit()
        self.round()
        result, log = self.lane(job, 0)
        self.assertEqual(Path(self.made_at).read_bytes(), b"PXR-USDC flattened")
        self.assertAlmostEqual(os.path.getmtime(self.made_at), os.path.getmtime(self.abc), delta=0.001)
        [command] = self.usdcats
        self.assertIn("set_context.sh xyz && ", command)
        self.assertIn(f"usdcat --flatten {shlex.quote(self.abc)} -o ", command)
        self.assertIn("Geometry: one USD in ", log)
        for i in range(1, 8):
            self.lane(job, i)
        job = self.farm.store.get(job["id"])
        self.assertEqual((job["status"], job["waits_for"], job["params"]["geometry"]), ("queued", None, TYPED_USDC))
        self.assertIsNone(self.submit()["waits_for"])                       # the next job reads it as it is

    def test_written_again_it_is_made_again(self):
        job = self.submit()
        self.round()
        for i in range(8):
            self.lane(job, i)
        later = os.path.getmtime(self.abc) + 60
        Path(self.abc).write_bytes(b"Ogawa, exported again")
        os.utime(self.abc, (later, later))
        job = self.submit()
        self.assertEqual(job["waits_for"], "prep")
        self.round()
        for i in range(8):
            self.lane(job, i)
        self.assertEqual(len(self.usdcats), 2)
        self.assertAlmostEqual(os.path.getmtime(self.made_at), later, delta=0.001)
        self.assertEqual(self.farm.store.get(job["id"])["waits_for"], None)

    def test_made_by_hand_isnt_taken_for_it(self):
        job = self.submit()
        self.round()
        self.make_usd(stamped=False)
        os.utime(self.made_at, (1.0, 1.0))
        result, log = self.lane(job, 0)
        self.assertEqual(len(self.usdcats), 1)
        self.assertNotIn("made into one USD before", log)


if __name__ == "__main__":
    unittest.main()
