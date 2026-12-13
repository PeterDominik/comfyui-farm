"""The farm's Houdini graph, comfyfarm_houdini (graphs/comfyfarm_houdini, decision 0198): the graph
file is what build.py writes, with the parameters dispatchGraph needs; its script resolves
`latest:` frames, takes a publish's show and shot from the ROP's context, and asks the farm to
plan or queue the job. The farm is a stand-in: nothing is queued.

An input can name a publish (`publish: project=.. type=.. name=..`, decision 0230): the script
looks it up with the studio pipeline when the job starts. The pipeline here is a stand-in with
the signatures of rdo_context and rdo_publish_pipeline.manager as their sources have them.
An input that is a file takes the publish's file of a kind it reads, as the farm's own
definitions list them; Alembic, or a USD over it, is made one USD with the pipeline's usdcat,
which is a stand-in here too (decision 0289).

    python -m unittest tests.test_houdini_graph -v
"""

import ast
import importlib.util
import io
import json
import os
import shlex
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "graphs" / "comfyfarm_houdini"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILD = load("comfyfarm_houdini_build", HERE / "build.py")
G = load("comfyfarm_houdini_script", HERE / "resources" / "comfyfarm_houdini.py")
sys.path.insert(0, str(REPO))
from comfyfarm.definitions import Definition  # noqa: E402

# What the farm's GET /api/v1/workflows says of two workflows, from their own definitions: the graph reads it.
WORKFLOWS = {"workflows": [Definition(REPO / "workflows" / n).schema() for n in ("nedo_cloth", "flux2_klein_edit")]}


class Graph(unittest.TestCase):
    def test_the_file_is_what_build_writes(self):
        self.assertEqual((HERE / "comfyfarm_houdini.json").read_text(encoding="utf-8"), BUILD.text(),
                         "Run python graphs/comfyfarm_houdini/build.py")

    def test_the_lookup_is_a_copy_of_the_farms(self):
        """One resolver (decision 0292): the script loads the copy build.py makes of comfyfarm/publish/resolver.py,
        beside it, so the folder stands alone in the bank."""
        copy = (HERE / "resources" / "comfyfarm_resolver.py").read_text(encoding="utf-8")
        self.assertEqual(copy, BUILD.resolver(), "Run python graphs/comfyfarm_houdini/build.py")
        self.assertTrue(copy.endswith((REPO / "comfyfarm" / "publish" / "resolver.py").read_text(encoding="utf-8")))
        self.assertTrue(copy.startswith("# A copy of comfyfarm/publish/resolver.py"))
        self.assertEqual(G.R.__file__, str(HERE / "resources" / "comfyfarm_resolver.py"))
        self.assertIs(G.resolve, G.R.resolve)

    def test_a_bank_folder_without_the_copy_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "comfyfarm_houdini.py"
            script.write_text((HERE / "resources" / "comfyfarm_houdini.py").read_text(encoding="utf-8"),
                              encoding="utf-8")
            with self.assertRaises(ImportError) as e:
                load("comfyfarm_houdini_alone", script)
        self.assertIn("comfyfarm_resolver.py is missing", str(e.exception))
        self.assertIn("Copy the whole graphs/comfyfarm_houdini folder", str(e.exception))

    def test_check_says_when_the_copy_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(BUILD, "COPY", Path(tmp) / "copy.py"):
            (Path(tmp) / "copy.py").write_text(BUILD.resolver() + "# changed by hand\n", encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(BUILD.main(["--check"]), 1)
            self.assertIn("copy.py: differs from build.py: run it", out.getvalue())

    def test_its_parameters(self):
        g = json.loads(BUILD.text())
        values = {k: v[0]["_value"][0]["parameters"]["value"] for k, v in g["parameters"].items()}
        self.assertEqual(values, {"workflow": "REQUIRED", "input": "REQUIRED", "params": {}, "dryRun": False,
                                  "publish": False, "publishParams": {}, "project": "", "entity": "",
                                  "inputParam": "input"})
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
        self.calls, self.asked = [], []

        def call(path, body=None):
            if body is None:                        # what the workflow's inputs take: asked, nothing is sent
                self.asked.append(path)
                return WORKFLOWS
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
        self.assertNotIn("published_inputs", body)                                # a path: nothing to tell
        self.assertEqual(result["job"], "j1")
        self.assertIn("[comfyfarm_houdini] queued job j1", log)

    def test_the_input_feeds_the_param_the_node_names(self):                  # decision 0277
        self.run_graph(workflow="geo_test", input="/r/a.abc", inputParam="geometry", params="{}",
                       project="bri3", entity="301011_0070")
        body = self.calls[-1][1]
        self.assertEqual(body["params"], {"geometry": "/r/a.abc"})
        self.assertEqual((body["show"], body["shot"]), (None, None))              # the path says them
        with self.assertRaises(ValueError):
            self.run_graph(workflow="w", input="/r/a.exr", inputParam="a b")

    def test_a_workflow_that_takes_no_input(self):                               # decision 0277
        result, log = self.run_graph(workflow="flux_t2i", input="none", inputParam="none",
                                     params="{'prompt': 'a snowman'}", project="bri3", entity="envSchool")
        path, body = self.calls[-1]
        self.assertEqual(path, "/api/v1/jobs")
        self.assertEqual(body["params"], {"prompt": "a snowman"})                 # no input at all
        self.assertEqual((body["show"], body["shot"], body["name"]), ("bri3", "envSchool", "houdini flux_t2i"))
        self.assertEqual((result["job"], result["input"]), ("j1", None))
        self.assertIn("no input: flux_t2i takes none", log)
        self.run_graph(workflow="flux_t2i", input="none", inputParam="none", params="{}", dryRun=True,
                       project="bri3", entity="envSchool")
        self.assertEqual(self.calls[-1][0], "/api/v1/plan")
        self.assertEqual(self.calls[-1][1]["show"], "bri3")

    def test_publish_takes_the_rop_context(self):
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, publishParams={}, project="bri3",
                       entity="301011_0070")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "bri3", "shot": "301011_0070"})
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, publishParams="{'shot': '301011_0080'}",
                       project={"type": "Project", "name": "bri3"}, entity="/shows/bri3/301011/301011_0070")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "bri3", "shot": "301011_0080"})
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, project="", entity="has space")
        self.assertEqual(self.calls[-1][1]["publish"], {})                       # the farm reads the path

    def test_publish_to_an_asset_sequence_or_shot(self):
        """The node's Publish to (decision 0246): a name with its kind, else the node's Context."""
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, project="bri3", entity="301011_0070",
                       publishParams="{'show': 'zoo', 'shot': 'envSchool', 'kind': 'asset'}")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "zoo", "shot": "envSchool", "kind": "asset"})
        # A show or a kind with no name: the Context's show and entity, never mixed with another show.
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, project="bri3", entity="301011_0070",
                       publishParams="{'show': 'zoo', 'kind': 'asset', 'step': 'comp'}")
        self.assertEqual(self.calls[-1][1]["publish"], {"show": "bri3", "shot": "301011_0070", "step": "comp"})

    def test_a_publish_by_the_farms_graph_carries_its_outputs_and_template(self):
        """Decision 0328: the two dicts go to the farm as they are, which reads and checks them."""
        asks = {"outputs": {"mesh": False, "frames": {"tokens": {"name": "mask"}}},
                "dispatch_template": {"graph": "nuke", "step": "comp", "variant": "Main", "options": {"hdri": "soft"}}}
        self.run_graph(workflow="w", input="/r/x.exr", publish=True, project="bri3", entity="301011_0070",
                       publishParams=repr(dict(asks, step="ai")))
        self.assertEqual(self.calls[-1][1]["publish"], dict(asks, show="bri3", shot="301011_0070", step="ai"))
        for bad in ({"outputs": "frames"}, {"dispatch_template": ["nuke", "comp"]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                self.run_graph(workflow="w", input="/r/x.exr", publish=True, publishParams=bad)
            self.assertIn("must be a dict", str(e.exception))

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
        self.assertEqual(str(e.exception), "The AI Farm node had no input when it was submitted: "
                                           "/out/n: Input is A path, and the path is empty.")


class Reference(unittest.TestCase):
    def test_a_publish_by_name(self):
        ref = G.reference("publish: project=bri3 asset=envSchool type=precomp name=env.primary.main.defPart")
        self.assertEqual(ref, {"project": "bri3", "asset": "envSchool", "type": "precomp",
                               "name": "env.primary.main.defPart", "version": "latest"})
        ref = G.reference("publish:project=bri3 sequence=301011 shot=301011_0070 type=plate name=bg01 "
                          "version=v12 frame=middle file=bg01_acescg")
        self.assertEqual((ref["sequence"], ref["shot"], ref["version"], ref["frame"], ref["file"]),
                         ("301011", "301011_0070", 12, "middle", "bg01_acescg"))
        self.assertEqual(G.reference("publish: project=p type=t name=n version=approved frame=1004")["frame"], 1004)

    def test_what_it_refuses(self):
        for text, why in (("publish: project=bri3 type=precomp", "name= missing"),
                          ("publish: asset=x", "project= and type= and name= missing"),
                          ("publish: project=p type=t name=n colour=red", "'colour=red'"),
                          ("publish: project=p type=t name=n version=newest", "version=newest"),
                          ("publish: project=p type=t name=n frame=half", "frame=half"),
                          ("publish: project=p shot=s type=t name=n", "without its sequence="),
                          ("publish: project=p asset=a shot=s sequence=q type=t name=n", "an asset and a shot")):
            with self.subTest(text=text), self.assertRaises(G.PublishError) as e:
                G.reference(text)
            self.assertIn(why, str(e.exception))


class PublishFiles(unittest.TestCase):
    def test_numbered_files_are_one_sequence(self):
        files = ["/p/v9/x.v9.%d.exr" % f for f in range(1001, 1008)] + ["/p/v9/publish.json"]
        self.assertEqual(G.R.publish_files(files), [("/p/v9/x.v9.%04d.exr", 1001, 1007)])
        self.assertEqual(G.R.publish_files(["/p/x.%d.png" % f for f in (8, 9, 10)]), [("/p/x.%d.png", 8, 10)])
        self.assertEqual(G.R.publish_files(["/p/x.0998.png", "/p/x.1002.png"]), [("/p/x.%04d.png", 998, 1002)])

    def test_the_pipelines_own_notation(self):
        self.assertEqual(G.R.publish_files(("/p/v9/x.v9.1001-1007#.exr",)), [("/p/v9/x.v9.%04d.exr", 1001, 1007)])
        self.assertEqual(G.R.publish_files(["/p/x.1-20@@@.exr"]), [("/p/x.%03d.exr", 1, 20)])

    def test_lone_files_and_windows_slashes(self):
        self.assertEqual(G.R.publish_files(["/p/v2/shot.mov", "/p/v2/x.1001.exr", "S:\\p\\still.png"]),
                         [("/p/v2/shot.mov", None, None), ("/p/v2/x.1001.exr", None, None),
                          ("S:/p/still.png", None, None)])

    def test_which_one_the_workflow_reads(self):
        seq, mov, thumb, script = ("/p/x.%04d.exr", 1, 9), ("/p/x.mov", None, None), ("/p/thumb.png", None, None), \
            ("/p/x.nk", None, None)
        self.assertEqual(G.R.pick_files([script, thumb, mov, seq], None, "precomp x v2"), seq)   # the sequence
        self.assertEqual(G.R.pick_files([script, mov], None, "precomp x v2"), mov)               # else the picture
        self.assertEqual(G.R.pick_files([script], None, "precomp x v2"), script)                 # else what there is
        two = [("/p/beauty.%04d.exr", 1, 9), ("/p/depth.%04d.exr", 1, 9)]
        self.assertEqual(G.R.pick_files(two, "depth", "render x v2"), two[1])
        for files, part, why in ((two, None, "holds 2 things the workflow could read: beauty.%04d.exr, depth"),
                                 (two, "normal", "no file with 'normal' in the name"),
                                 (two, ".exr", "2 files with '.exr' in the name"), ([], None, "has no files")):
            with self.subTest(part=part, files=files), self.assertRaises(G.PublishError) as e:
                G.R.pick_files(files, part, "render x v2")
            self.assertIn(why, str(e.exception))

    def test_which_file_an_input_that_is_a_file_reads(self):                    # decision 0289
        geometry = {"takes": "geometry", "accepts": ["usd", "usda", "usdc", "obj", "ply", "glb"]}
        payload, abc, sidecar = ("/p/v3/payload.usd", None, None), ("/p/v3/body.abc", None, None), \
            ("/p/v3/notes.txt", None, None)
        self.assertEqual(G.R.pick_files([sidecar, abc, payload], None, "x v3", geometry), payload)   # USD first
        self.assertEqual(G.R.pick_files([sidecar, abc], None, "x v3", geometry), abc)    # else its Alembic, made USD
        two = [("/p/v3/geo.usd", None, None), ("/p/v3/geo.obj", None, None)]
        self.assertEqual(G.R.pick_files(two, ".obj", "x v3", geometry), two[1])
        weights = {"takes": "file", "accepts": ["pt"]}
        self.assertEqual(G.R.pick_files([sidecar, ("/p/w.pt", None, None)], None, "w v1", weights), ("/p/w.pt", None,
                                                                                                    None))
        cache = {"takes": "cache", "accepts": ["usd", "usda", "usdc", "obj", "ply"]}
        frames = ("/p/v3/body.%04d.usd", 1001, 1100)
        self.assertEqual(G.R.pick_files([frames, sidecar], None, "x v3", cache), frames)
        for files, part, kind, why in (
                (two, None, geometry, "holds 2 files the workflow's geometry input could read: geo.usd, geo.obj"),
                ([("/p/x.bgeo.sc", None, None)], None, geometry, "holds no file the workflow's geometry input takes "
                                                                  "(.usd, .usda, .usdc, .obj, .ply, .glb): it has "
                                                                  "x.bgeo.sc"),
                ([abc], None, {"takes": "file", "accepts": ["pt"]}, "takes (.pt): it has body.abc"),
                (two, "fbx", geometry, "no file with 'fbx' in the name that this input takes")):
            with self.subTest(part=part, files=files), self.assertRaises(G.PublishError) as e:
                G.R.pick_files(files, part, "x v3", kind)
            self.assertIn(why, str(e.exception))
        # An image input is read as before.
        images = [("/p/x.nk", None, None), ("/p/x.%04d.exr", 1, 9)]
        self.assertEqual(G.R.pick_files(images, None, "x v3", {"takes": "images"}), images[1])

    def test_which_publishes_are_made_one_usd(self):                             # decision 0289
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, True))
        (folder / "wrap.usda").write_text('#usda 1.0\ndef Xform "body" (\n    payload = @./anim/body.abc@\n)\n{}\n')
        (folder / "plain.usda").write_text('#usda 1.0\ndef Mesh "body" {}\n')
        (folder / "crate.usd").write_bytes(b"PXR-USDC" + b"\0" * 64 + b"@x.abc@")
        geometry = {"takes": "geometry", "accepts": ["usd", "usda", "usdc", "obj"]}
        lone = lambda name: (folder.as_posix() + "/" + name, None, None)       # noqa: E731
        abc = ("/p/body.abc", None, None)
        for found, files, kind, made in (
                (abc, [abc], geometry, True),                                   # Alembic itself
                (lone("crate.usd"), [lone("crate.usd"), abc], geometry, True),  # a USD published beside one
                (lone("wrap.usda"), [lone("wrap.usda")], geometry, True),       # a USD written as text, naming one
                (lone("plain.usda"), [lone("plain.usda")], geometry, False),
                (lone("crate.usd"), [lone("crate.usd")], geometry, False),      # binary: not opened
                (abc, [abc], None, True),                                       # the farm didn't say: as a file
                (abc, [abc], {"takes": "images"}, False),                       # an image input: never
                (abc, [abc], {"takes": "file", "accepts": ["obj", "ply"]}, False),   # takes no USD
                (("/p/x.%04d.exr", 1, 9), [("/p/x.%04d.exr", 1, 9)], None, False)):
            with self.subTest(found=found[0], kind=kind):
                self.assertEqual(G.R.over_alembic(found, files, kind), made)

    def test_frames_as_the_farm_takes_them(self):
        seq = ("/p/x.%04d.exr", 1001, 1007)
        self.assertEqual(G.R.farm_frames(seq, None, "x"), "/p/x.%04d.exr 1001-1007")
        self.assertEqual([G.R.farm_frames(seq, f, "x") for f in ("first", "middle", "last", 1002)],
                         ["/p/x.%04d.exr 1001", "/p/x.%04d.exr 1004", "/p/x.%04d.exr 1007", "/p/x.%04d.exr 1002"])
        self.assertEqual(G.R.farm_frames(("/p/x.mov", None, None), "middle", "x"), "/p/x.mov")
        with self.assertRaises(G.PublishError) as e:
            G.R.farm_frames(seq, 1100, "precomp x v9")
        self.assertIn("has frames 1001-1007, not frame 1100", str(e.exception))


class Usdcat:
    """The pipeline's usdcat, as the job runs it: writes the target the command names, or doesn't."""

    def __init__(self, code=0, writes=True, output="usdcat: done"):
        self.code, self.writes, self.output, self.argv = code, writes, output, []

    def __call__(self, argv):
        self.argv.append(argv)
        words = shlex.split(argv[-1])
        if self.writes:
            Path(words[words.index("-o") + 1]).write_bytes(b"PXR-USDC flattened")
        return self.code, self.output


class Flatten(unittest.TestCase):
    """A publish's Alembic, or its USD over one, made one USD in ai_preprocess/ beside its files (decision 0289)."""

    def setUp(self):
        self.version = Path(tempfile.mkdtemp()) / "deformedGeometry" / "v3"
        self.version.mkdir(parents=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.version.parent.parent, True))
        self.source = (self.version.as_posix() + "/payload.usd", None, None)
        os.environ.pop("COMFYFARM_USDCAT", None)

    def flatten(self, run, found=None):
        out = io.StringIO()
        with redirect_stdout(out):
            made = G.R.flatten(found or self.source, "bri3", "deformedGeometry body v3", run)
        return made, out.getvalue()

    def test_made_once_beside_the_versions_files(self):
        run = Usdcat()
        made, log = self.flatten(run)
        target = self.version.as_posix() + "/ai_preprocess/payload.usdc"
        self.assertEqual(made, (target, None, None))
        self.assertEqual(Path(target).read_bytes(), b"PXR-USDC flattened")
        self.assertEqual(sorted(p.name for p in (self.version / "ai_preprocess").iterdir()), ["payload.usdc"])
        argv = run.argv[0]
        self.assertEqual(argv[:2] + argv[-3:-1], ["env", "-i", "/bin/bash", "-lc"])     # the pipeline's environment
        self.assertIn("/env/set_context.sh bri3 && ", argv[-1])
        self.assertIn(" env usd -- usdcat --flatten %s -o " % shlex.quote(self.source[0]), argv[-1])   # a temp
        # folder's name may need quoting (Windows' RUNNER~1)
        self.assertIn("is a USD over Alembic: making it one USD", log)
        made, log = self.flatten(run)                                     # a later job reuses it
        self.assertEqual((made[0], len(run.argv)), (target, 1))
        self.assertIn("made into one USD before", log)

    def test_the_command_can_be_changed_and_its_values_are_quoted(self):
        os.environ["COMFYFARM_USDCAT"] = "usdcat --flatten {source} -o {target} # {show}"
        self.addCleanup(os.environ.pop, "COMFYFARM_USDCAT", None)
        odd = self.version / "my cache"
        odd.mkdir()
        run = Usdcat()
        made, _ = self.flatten(run, (odd.as_posix() + "/body's.abc", None, None))
        self.assertTrue(made[0].endswith("/my cache/ai_preprocess/body's.usdc"))
        self.assertEqual(shlex.split(run.argv[0][-1])[2], odd.as_posix() + "/body's.abc")

    def test_a_crash_on_exit_after_a_whole_file_is_only_told(self):
        made, log = self.flatten(Usdcat(code=-6, output="pure virtual method called"))
        self.assertTrue(Path(made[0]).is_file())
        self.assertIn("WARNING: usdcat ended with exit code -6 after writing the file whole", log)

    def test_what_it_refuses(self):
        with self.assertRaises(G.PublishError) as e:
            self.flatten(Usdcat(code=1, writes=False, output="Error: no such package: usd"))
        self.assertIn("the pipeline's usdcat couldn't make it one USD the farm reads (exit code 1", str(e.exception))
        self.assertIn("no such package: usd", str(e.exception))
        self.assertFalse((self.version / "ai_preprocess" / "payload.usdc").exists())
        with self.assertRaises(G.PublishError) as e:
            self.flatten(Usdcat(), (self.version.as_posix() + "/body.%04d.abc", 1001, 1100))
        self.assertIn("one Alembic or USD file a frame", str(e.exception))
        blocked = self.version / "blocked"
        blocked.mkdir()
        (blocked / "ai_preprocess").write_text("a file where the folder goes")
        with self.assertRaises(G.PublishError) as e:
            self.flatten(Usdcat(), (blocked.as_posix() + "/payload.usd", None, None))
        self.assertIn("can't make the folder for the USD it would write", str(e.exception))
        self.assertIn("Ask the pipeline team for write access there", str(e.exception))


# ---------------------------------------------------------------- a stand-in for the pipeline
class Number:
    """rdo_publish_manager's PublishedVersion: an object, with int()."""

    def __init__(self, value):
        self.value = value

    def __int__(self):
        return self.value


class Published:
    def __init__(self, number, status, paths, metadata=None, user=""):
        self.versionNumber, self.status, self.path = Number(number), status, tuple(paths)
        self.metadata, self.user = dict(metadata or {}), user


class Publish:
    """rdo_publish_pipeline's Publish: version() takes a number or a manager.version member, with the
    statuses each member takes as rdo_publish_manager/_core/_publish.py has them."""

    def __init__(self, name, kind, versions):
        self.name, self.publishType = name, kind
        self._versions = {int(v.versionNumber): v for v in versions}

    def version(self, requested):
        if isinstance(requested, int):
            return self._versions.get(requested)
        keep = {"latestValid": lambda s: s not in ("omt", "ip", "void", "del"),
                "latest": lambda s: s not in ("omt", "ip", "void", "del"),
                "latestApproved": lambda s: s in ("apr", "psh", "fin")}[requested]
        numbers = [n for n, v in self._versions.items() if keep(v.status)]
        return self._versions[max(numbers)] if numbers else None

    def statuses(self):
        for number, version in self._versions.items():
            yield Number(number), version.status


def stand_in(publishes):
    """(rdo_context, rdo_publish_pipeline, its manager) as modules, over {context: [Publish]}; the manager
    keeps the calls it got."""
    contexts = types.ModuleType("rdo_context")
    contexts.Asset = lambda project, asset: ("Asset", project, asset)
    contexts.Shot = lambda project, sequence, shot: ("Shot", project, sequence, shot)
    contexts.Sequence = lambda project, sequence: ("Sequence", project, sequence)
    contexts.Project = lambda project: ("Project", project)
    manager = types.ModuleType("rdo_publish_pipeline.manager")
    manager.version = types.SimpleNamespace(latest="latest", latestValid="latestValid",
                                            latestApproved="latestApproved")
    manager.calls = []

    def find(context, flowName=None, name=None, publishType=None, mode="regular", status="all",  # noqa: N803
             sgFilters=None, **kwargs):
        manager.calls.append((context, name, publishType))
        return [p for p in publishes.get(context, []) if p.publishType == publishType and name in (None, p.name)]
    manager.find = find
    package = types.ModuleType("rdo_publish_pipeline")
    package.manager = manager
    return contexts, package, manager


SCHOOL = ("Asset", "bri3", "envSchool")
NAME = "env.primary.main.defPart"
V9 = ["/shows/bri3/precomp/v9/%s.v9.%d.exr" % (NAME, f) for f in range(1001, 1008)] + ["/shows/bri3/precomp/v9/p.json"]


def precomps():
    return {SCHOOL: [
        Publish(NAME, "precomp", [Published(7, "apr", ["/s/v7/x.1001-1007#.exr"]), Published(8, "omt", ["/s/v8/x.mov"]),
                                  Published(9, "new", V9), Published(10, "ip", ["/s/v10/x.1001.exr"])]),
        Publish("env.primary.shots.defPart", "precomp", [Published(1, "new", ["/s/v1/y.mov"])]),
        Publish("env.beauty", "render", [])]}


class Resolve(unittest.TestCase):
    """The lookup, through the script's Pipeline class, against the stand-in modules."""

    def setUp(self):
        contexts, package, self.manager = stand_in(precomps())
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)

    def resolve(self, more=""):
        ref = G.reference("publish: project=bri3 asset=envSchool type=precomp name=%s %s" % (NAME, more))
        return G.resolve(ref, G.Pipeline())

    def test_latest_is_the_newest_finished_version(self):
        got = self.resolve()
        self.assertEqual(got, {"frames": "/shows/bri3/precomp/v9/%s.v9.%%04d.exr 1001-1007" % NAME, "type": "precomp",
                               "name": NAME, "version": 9, "status": "new", "where": "bri3 envSchool"})
        self.assertEqual(self.manager.calls, [(SCHOOL, NAME, "precomp")])       # one question to the pipeline

    def test_approved_manual_and_one_frame(self):
        self.assertEqual(self.resolve("version=approved")["frames"], "/s/v7/x.%04d.exr 1001-1007")
        self.assertEqual(self.resolve("version=9 frame=middle")["frames"],
                         "/shows/bri3/precomp/v9/%s.v9.%%04d.exr 1004" % NAME)

    def test_a_shot_a_sequence_and_a_show(self):
        pipeline = G.Pipeline()
        for words, context in (("sequence=301011 shot=301011_0070", ("Shot", "bri3", "301011", "301011_0070")),
                               ("sequence=301011", ("Sequence", "bri3", "301011")), ("", ("Project", "bri3"))):
            ref = G.reference("publish: project=bri3 %s type=plate name=bg01" % words)
            self.assertEqual(pipeline.context(ref), context)

    def test_why_there_is_nothing_to_read(self):
        for more, why in (("version=10", "precomp %s v10 in bri3 envSchool is still in progress" % NAME),
                          ("version=8", "v8 in bri3 envSchool was omitted or deleted (status omt)"),
                          ("version=12", "has no v12 (v7 apr, v8 omt, v9 new, v10 ip)")):
            with self.subTest(more=more), self.assertRaises(G.PublishError) as e:
                self.resolve(more)
            self.assertIn(why, str(e.exception))
        for name, kind, more, why in (
                ("env.primary.shots.defPart", "precomp", "version=approved", "has no approved version (v1 new)"),
                ("env.beauty", "render", "", "render env.beauty in bri3 envSchool has never been published"),
                ("env.primary.typo.defPart", "precomp", "", "Its precomp publishes are: env.primary.main.defPart, "
                                                            "env.primary.shots.defPart."),
                ("x", "cache", "", "It has no cache publish at all.")):
            ref = G.reference("publish: project=bri3 asset=envSchool type=%s name=%s %s" % (kind, name, more))
            with self.subTest(name=name), self.assertRaises(G.PublishError) as e:
                G.resolve(ref, G.Pipeline())
            self.assertIn(why, str(e.exception))

    def test_latest_with_only_a_version_in_progress(self):
        contexts, package, manager = stand_in({SCHOOL: [Publish("n", "render", [Published(1, "ip", ["/x.1.exr"])])]})
        with mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                           "rdo_publish_pipeline.manager": manager}):
            with self.assertRaises(G.PublishError) as e:
                G.resolve(G.reference("publish: project=bri3 asset=envSchool type=render name=n"), G.Pipeline())
        self.assertIn("has no finished version (v1 ip): a version in progress is still being written",
                      str(e.exception))


# What a Houdini submit hands the slapcomp's job, as the pipeline writes each into the precomp's metadata.
STREAM_ITEM = ("<PublishedFile context='<Asset project='bri3' name='envSchool' step='env'>', publishName='%s', "
               "publishType='%s', version='v%d' published>")
WORKFILE = "env.houdini.untitled"


def made_by(workfile, user="peterd", escaped=False):
    """A precomp's metadata and artist: the render it read, and the submit's Houdini workfile (asset review
    leaves the workfile out: None)."""
    items = [STREAM_ITEM % ("env.beauty", "render", 4)]
    if workfile is not None:
        items.append(STREAM_ITEM % (WORKFILE, "workfile", workfile))
    if escaped:
        items = [item.replace("'", "\\'") for item in items]
    return {"metadata": {"user/publishedFilesToApprove": items, "user/frameRange": [1001, 1007]}, "user": user}


def submits():
    """Four submits of the slapcomp: v7 (workfile v3), v8 (v4), v9 by another artist (v5), v10 still rendering."""
    return {SCHOOL: [
        Publish(NAME, "precomp", [Published(7, "apr", ["/s/v7/x.1001-1007#.exr"], **made_by(3)),
                                  Published(8, "new", ["/s/v8/x.1001-1007#.exr"], **made_by(4)),
                                  Published(9, "new", ["/s/v9/x.1001-1007#.exr"], **made_by(5, user="annab")),
                                  Published(10, "ip", ["/s/v10/x.1001.exr"], **made_by(6))]),
        Publish("env.review", "precomp", [Published(1, "new", ["/s/r1/x.mov"], **made_by(None)),
                                          Published(2, "new", ["/s/r2/x.mov"], **made_by(None, user="annab")),
                                          Published(3, "new", ["/s/r3/x.mov"], **made_by(None)),
                                          Published(4, "new", ["/s/r4/x.mov"], **made_by(None, user="annab"))]),
        Publish("env.escaped", "precomp", [Published(1, "new", ["/s/e1/x.mov"], **made_by(4, escaped=True))])]}


class FromTheJobAbove(unittest.TestCase):
    """version=job: the version the jobs above made in this submit (decision 0234)."""

    def setUp(self):
        contexts, package, self.manager = stand_in(submits())
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)

    def resolve(self, more, name=NAME):
        ref = G.reference("publish: project=bri3 asset=envSchool type=precomp name=%s version=job %s" % (name, more))
        return G.resolve(ref, G.Pipeline())

    def test_the_words(self):
        ref = G.reference("publish: project=p asset=a type=precomp name=n version=job job=%s:v4 after=7 by=peterd"
                          % WORKFILE)
        self.assertEqual((ref["version"], ref["job"], ref["after"], ref["by"]), ("job", (WORKFILE, 4), 7, "peterd"))
        for words, why in (("version=job", "doesn't say which submit (job= or after=)"),
                           ("version=job job=untitled", "it is the submit's workfile, <name>:v<number>"),
                           ("version=job after=v7", "after=v7: it is a version number")):
            with self.subTest(words=words), self.assertRaises(G.PublishError) as e:
                G.reference("publish: project=p asset=a type=precomp name=n " + words)
            self.assertIn(why, str(e.exception))

    def test_the_version_whose_stream_names_the_submits_workfile(self):
        got = self.resolve("job=%s:v4 after=7 by=peterd" % WORKFILE)
        self.assertEqual((got["version"], got["frames"]), (8, "/s/v8/x.%04d.exr 1001-1007"))     # not the newer v9
        self.assertEqual(got["how"], "its stream names this submit's workfile, env.houdini.untitled v4")
        self.assertEqual(self.resolve("job=%s:v5 after=7 by=peterd" % WORKFILE)["version"], 9)   # whoever made it
        self.assertEqual(self.resolve("job=%s:v3" % WORKFILE)["version"], 7)                     # without after=
        self.assertEqual(self.resolve("job=%s:v4" % WORKFILE, name="env.escaped")["version"], 1)  # quotes escaped

    def test_only_the_workfiles_own_name_and_version_count(self):
        # The render in v9's stream is at v4 too, and the name is no prefix match: v4 of the workfile is v8's.
        self.assertEqual(self.resolve("job=%s:v4" % WORKFILE)["version"], 8)
        for words in ("job=env.houdini.untitle:v4", "job=env.beauty:v4", "job=%s:v40" % WORKFILE):
            with self.subTest(words=words), self.assertRaises(G.PublishError) as e:
                self.resolve(words)
            self.assertIn("has no version from this submit (v7 apr, v8 new, v9 new, v10 ip; v7, v8, v9, v10 made "
                          "by another submit)", str(e.exception))

    def test_a_version_of_another_submit_is_never_taken(self):
        # The submit's own slapcomp made nothing (workfile v7): v8 and v9 are newer, finished, and other submits'.
        with self.assertRaises(G.PublishError) as e:
            self.resolve("job=%s:v7 after=7 by=peterd" % WORKFILE)
        self.assertIn("has no version from this submit (v7 apr, v8 new, v9 new, v10 ip; it had v7 when submitted; "
                      "v8, v9, v10 made by another submit). Did the job above fail", str(e.exception))

    def test_the_submits_version_still_in_progress(self):
        with self.assertRaises(G.PublishError) as e:
            self.resolve("job=%s:v6 after=9" % WORKFILE)
        self.assertIn("precomp %s v10 in bri3 envSchool is still in progress" % NAME, str(e.exception))

    def test_no_workfile_in_the_stream_the_newest_finished_since_the_submit(self):
        got = self.resolve("job=%s:v9 after=1 by=peterd" % WORKFILE, name="env.review")       # asset review
        self.assertEqual(got["version"], 3)                                  # this artist's, not annab's v4
        self.assertEqual(got["how"], "the newest finished since the submit (it had v1 then), published by peterd")
        got = self.resolve("after=1 by=nobody", name="env.review")
        self.assertEqual((got["version"], got["how"]), (4, "the newest finished since the submit (it had v1 then)"))
        self.assertEqual(self.resolve("after=3 by=peterd", name="env.review")["version"], 4)   # the only one since

    def test_nothing_made_since_the_submit(self):
        for more, name, why in (
                ("after=4 by=peterd", "env.review", "precomp env.review in bri3 envSchool has no version from "
                 "this submit (v1 new, v2 new, v3 new, v4 new; it had v4 when submitted)"),
                ("after=9 by=peterd", NAME, "(v7 apr, v8 new, v9 new, v10 ip; it had v9 when submitted)"),
                ("job=%s:v9" % WORKFILE, "env.review", "Did the job above fail, or does it publish under another")):
            with self.subTest(more=more), self.assertRaises(G.PublishError) as e:
                self.resolve(more, name=name)
            self.assertIn(why, str(e.exception))


CLOSEUP = "env.primary.shotsCloseup.defPart"


def templates():
    """Peter's scene of 5 December: the slapcomp's template was switched, so this submit (workfile v4) wrote
    shotsCloseup, while main is what the other template wrote before. And a precomp of asset review."""
    return {SCHOOL: [
        Publish(NAME, "precomp", [Published(6, "apr", ["/s/v6/x.1001-1007#.exr"], **made_by(2)),
                                  Published(7, "apr", ["/s/v7/x.1001-1007#.exr"], **made_by(3))]),
        Publish(CLOSEUP, "precomp", [Published(1, "new", ["/s/c1/c.1001-1017#.exr"], **made_by(4)),
                                     Published(2, "omt", ["/s/c2/c.mov"], **made_by(9))]),
        Publish("env.review", "precomp", [Published(1, "new", ["/s/r1/x.mov"], **made_by(None))]),
        Publish("env.beauty", "render", [Published(4, "new", ["/s/b4/b.1001-1017#.exr"], **made_by(4))])]}


class OfTheSubmit(unittest.TestCase):
    """version=job with no name=: whatever publish of the type this submit's jobs made (decision 0237)."""

    def use(self, publishes):
        contexts, package, self.manager = stand_in(publishes)
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)

    def setUp(self):
        self.use(templates())

    def resolve(self, version, kind="precomp"):
        ref = G.reference("publish: project=bri3 asset=envSchool type=%s version=job job=%s:v%d"
                          % (kind, WORKFILE, version))
        return G.resolve(ref, G.Pipeline())

    def test_the_words(self):
        ref = G.reference("publish: project=p asset=a type=precomp version=job job=%s:v4" % WORKFILE)
        self.assertEqual((ref["version"], ref["job"]), ("job", (WORKFILE, 4)))
        self.assertNotIn("name", ref)
        # Only the submit's workfile can find a publish that isn't named.
        for words in ("version=job after=7", "version=latest", "version=job", ""):
            with self.subTest(words=words), self.assertRaises(G.PublishError) as e:
                G.reference("publish: project=p asset=a type=precomp " + words)
            self.assertIn("doesn't say which publish: name= missing", str(e.exception))

    def test_the_publish_the_template_wrote(self):
        got = self.resolve(4)
        self.assertEqual((got["name"], got["version"], got["frames"]), (CLOSEUP, 1, "/s/c1/c.%04d.exr 1001-1017"))
        self.assertEqual(got["how"], "it is the precomp whose stream names this submit's workfile, %s v4" % WORKFILE)
        self.assertEqual(self.manager.calls, [(SCHOOL, None, "precomp")])               # one question of ShotGrid
        self.assertEqual((self.resolve(3)["name"], self.resolve(3)["version"]), (NAME, 7))   # another submit's own
        self.assertEqual(self.resolve(4, kind="render")["name"], "env.beauty")          # the type is the node's

    def test_only_the_newest_versions_are_looked_at(self):
        self.assertEqual(self.resolve(2)["version"], 6)                                 # main's last two
        self.use({SCHOOL: [Publish(NAME, "precomp", [Published(n, "new", ["/s/x.mov"], **made_by(n))
                                                     for n in (1, 2, 3)])]})
        with self.assertRaises(G.PublishError):
            self.resolve(1)                                                             # two newer since
        self.assertEqual(self.resolve(2)["version"], 2)

    def test_nothing_made_by_this_submit(self):
        with self.assertRaises(G.PublishError) as e:
            self.resolve(8)
        self.assertIn("No precomp in bri3 envSchool was published by this submit (workfile %s v8; 3 looked at). "
                      "Did the job above fail? Look at its job. env.review v1 names no workfile at all, as a "
                      "slapcomp in asset review leaves it: if that is this submit's, pick it as the Publish"
                      % WORKFILE, str(e.exception))
        with self.assertRaises(G.PublishError) as e:
            self.resolve(9)                                                             # closeup v2 was omitted
        self.assertIn("No precomp in bri3 envSchool was published by this submit", str(e.exception))
        with self.assertRaises(G.PublishError) as e:
            self.resolve(4, kind="matte")
        self.assertIn("bri3 envSchool has no matte publish at all, so the jobs above published none in this submit "
                      "(workfile %s v4). Did the job above fail, or does it publish another type?" % WORKFILE,
                      str(e.exception))

    def test_a_template_that_writes_two(self):
        self.use({SCHOOL: [Publish(NAME, "precomp", [Published(8, "new", ["/s/v8/x.mov"], **made_by(4))]),
                           Publish(CLOSEUP, "precomp", [Published(1, "new", ["/s/c1/c.mov"], **made_by(4))])]})
        with self.assertRaises(G.PublishError) as e:
            self.resolve(4)
        self.assertIn("The jobs above published 2 precomps in bri3 envSchool in this submit (workfile %s v4): "
                      "%s v8, %s v1. Pick the one to read as the Publish on the AI Farm node, and submit again."
                      % (WORKFILE, NAME, CLOSEUP), str(e.exception))

    def test_its_version_still_in_progress(self):
        self.use({SCHOOL: [Publish(CLOSEUP, "precomp", [Published(1, "ip", ["/s/c1/c.1001.exr"], **made_by(4))])]})
        with self.assertRaises(G.PublishError) as e:
            self.resolve(4)
        self.assertIn("precomp %s v1 in bri3 envSchool is still in progress" % CLOSEUP, str(e.exception))


class ExecuteAPublish(Execute):
    """--input names a publish: the job is queued on the files of the version the rule takes."""

    def setUp(self):
        super().setUp()
        contexts, package, self.manager = stand_in(precomps())
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)
        self.given = "publish: project=bri3 asset=envSchool type=precomp name=%s" % NAME

    def test_queues_the_publishs_frames(self):
        result, log = self.run_graph(workflow="flux2_klein_edit", input=self.given, params="{'prompt': 'fog'}")
        frames = "/shows/bri3/precomp/v9/%s.v9.%%04d.exr 1001-1007" % NAME
        self.assertEqual(self.calls[-1][1]["params"], {"prompt": "fog", "input": frames})
        self.assertEqual(result["sources"]["input"]["version"], 9)
        # The farm is told what the frames were read from (decision 0235); the frames themselves are the param.
        self.assertEqual(self.calls[-1][1]["published_inputs"], {"input": {
            "type": "precomp", "name": NAME, "version": 9, "status": "new", "where": "bri3 envSchool"}})
        self.assertIn("input: precomp %s in bri3 envSchool, Latest is v9 (new)" % NAME, log)
        self.assertIn("input: %s" % frames, log)

    def test_another_input_of_the_workflow(self):
        mask = "publish: project=bri3 asset=envSchool type=precomp name=env.primary.shots.defPart version=1"
        _, log = self.run_graph(workflow="w", input="/r/x.%04d.exr 1-9",
                                params={"mask": mask, "prompt": "publish: the fog rolls in"})
        self.assertEqual(self.calls[-1][1]["params"], {"mask": "/s/v1/y.mov", "prompt": "publish: the fog rolls in",
                                                       "input": "/r/x.%04d.exr 1-9"})    # a prompt stays a prompt
        self.assertIn("mask: precomp env.primary.shots.defPart in bri3 envSchool, Manual is v1 (new)", log)

    def test_a_dry_run_looks_up_and_queues_nothing(self):
        result, log = self.run_graph(workflow="w", input=self.given + " frame=first", dryRun=True)
        self.assertEqual([c[0] for c in self.calls], ["/api/v1/plan"])
        self.assertTrue(self.calls[-1][1]["params"]["input"].endswith(".v9.%04d.exr 1001"))
        self.assertEqual(self.calls[-1][1]["published_inputs"]["input"]["version"], 9)   # checked by the dry run too
        self.assertIn("nothing was queued", log)

    def test_nothing_is_queued_when_the_publish_cant_be_read(self):
        with self.assertRaises(G.PublishError):
            self.run_graph(workflow="w", input=self.given + " version=approved file=nothing")
        self.assertEqual(self.calls, [])

    def test_from_the_job_above_says_how_it_told(self):
        contexts, package, manager = stand_in(submits())
        with mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                           "rdo_publish_pipeline.manager": manager}):
            result, log = self.run_graph(workflow="w", input=self.given + " version=job job=%s:v4 after=7 by=peterd"
                                         % WORKFILE)
        self.assertEqual(self.calls[-1][1]["params"]["input"], "/s/v8/x.%04d.exr 1001-1007")
        self.assertEqual(result["sources"]["input"]["how"], "its stream names this submit's workfile, %s v4" % WORKFILE)
        self.assertEqual(self.calls[-1][1]["published_inputs"]["input"]["how"], result["sources"]["input"]["how"])
        self.assertIn("input: precomp %s in bri3 envSchool, From the job above is v8 (new)" % NAME, log)
        self.assertIn("input: v8 because its stream names this submit's workfile, %s v4" % WORKFILE, log)

    def test_whatever_the_job_above_published_is_named_in_the_log(self):
        contexts, package, manager = stand_in(templates())
        with mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                           "rdo_publish_pipeline.manager": manager}):
            result, log = self.run_graph(workflow="w", input="publish: project=bri3 asset=envSchool type=precomp "
                                                             "version=job job=%s:v4" % WORKFILE)
        self.assertEqual(self.calls[-1][1]["params"]["input"], "/s/c1/c.%04d.exr 1001-1017")
        # The farm is told which publish it turned out to be, as for a named one (decision 0235).
        self.assertEqual(self.calls[-1][1]["published_inputs"]["input"]["name"], CLOSEUP)
        self.assertIn("input: precomp %s in bri3 envSchool, From the job above is v1 (new)" % CLOSEUP, log)
        self.assertIn("input: v1 because it is the precomp whose stream names this submit's workfile, %s v4"
                      % WORKFILE, log)

    def test_a_path_needs_no_pipeline(self):
        with mock.patch.dict(sys.modules, {"rdo_context": None, "rdo_publish_pipeline": None}):
            self.run_graph(workflow="w", input="/r/x.exr")                       # a path: nothing is imported
            self.assertEqual(self.calls[-1][0], "/api/v1/jobs")
            with self.assertRaises(G.PublishError) as e:
                self.run_graph(workflow="w", input=self.given)
        self.assertIn("can't load the pipeline's lookup", str(e.exception))
        self.assertIn("rezPackages", str(e.exception))


class ExecuteAGeometryPublish(Execute):
    """A workflow's geometry input names the animation department's cache: its payload.usd over an .abc is made
    one USD, which the job reads (decision 0289)."""

    def setUp(self):
        super().setUp()
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root, True))
        self.version = root / "deformedGeometry" / "v3"
        self.version.mkdir(parents=True)
        files = [self.version.as_posix() + "/" + n for n in ("payload.usd", "body.abc", "publish.json")]
        rest = root / "rest" / "v1"
        rest.mkdir(parents=True)
        body = Publish("body.main", "deformedGeometry", [Published(3, "new", files)])
        garment = Publish("dress", "geometry.usd", [Published(1, "apr", [rest.as_posix() + "/dress.usd"])])
        contexts, package, self.manager = stand_in({SCHOOL: [body, garment]})
        patch = mock.patch.dict(sys.modules, {"rdo_context": contexts, "rdo_publish_pipeline": package,
                                              "rdo_publish_pipeline.manager": self.manager})
        patch.start()
        self.addCleanup(patch.stop)
        self.usdcat = Usdcat()
        G.R._shell, shell = self.usdcat, G.R._shell
        self.addCleanup(setattr, G.R, "_shell", shell)
        self.addCleanup(os.environ.pop, "COMFYFARM_USDCAT", None)
        os.environ.pop("COMFYFARM_USDCAT", None)

    def test_the_cache_is_read_as_one_usd(self):
        where = "publish: project=bri3 asset=envSchool"
        result, log = self.run_graph(
            workflow="nedo_cloth", inputParam="garment", input=where + " type=geometry.usd name=dress",
            params={"body": where + " type=deformedGeometry name=body.main"})
        params = self.calls[-1][1]["params"]
        made = self.version.as_posix() + "/ai_preprocess/payload.usdc"
        self.assertEqual(params, {"garment": made.replace("deformedGeometry/v3/ai_preprocess/payload.usdc",
                                                          "rest/v1/dress.usd"), "body": made})
        self.assertEqual(len(self.usdcat.argv), 1)                       # the garment is USD alone: as it is
        self.assertEqual(self.asked, ["/api/v1/workflows"])              # asked once, for both inputs
        self.assertEqual(result["sources"]["body"]["converted"], self.version.as_posix() + "/payload.usd")
        self.assertEqual(self.calls[-1][1]["published_inputs"]["body"], {
            "type": "deformedGeometry", "name": "body.main", "version": 3, "status": "new",
            "where": "bri3 envSchool"})                                   # the farm is told the publish, as before
        self.assertIn("body: read as one USD, made of %s/payload.usd" % self.version.as_posix(), log)

    def test_a_caches_frames_go_after_its_file(self):
        """Decision 0291: a static Alembic made one USD said frames 0-1001 (Peter's first NeDO run). The node's
        Frames say which the job uses: after the lone file, as the farm takes a cache's frames."""
        where = "publish: project=bri3 asset=envSchool"
        self.run_graph(workflow="nedo_cloth", inputParam="garment", input=where + " type=geometry.usd name=dress",
                       params={"body": where + " type=deformedGeometry name=body.main frames=1001-1100"})
        self.assertEqual(self.calls[-1][1]["params"]["body"],
                         self.version.as_posix() + "/ai_preprocess/payload.usdc 1001-1100")
        self.assertEqual(G.reference(where + " type=x name=y frames=1001-1001")["frames"], (1001, 1001))
        for bad in ("1100-1001", "1001", "a-b"):
            with self.assertRaises(G.PublishError) as e:
                G.reference(where + " type=x name=y frames=" + bad)
            self.assertIn("it is the first and the last frame, 1001-1100", str(e.exception))
        # The files a frame: the frames asked must be there.
        self.assertEqual(G.R.farm_frames(("/c/body.%04d.usd", 1001, 1100), None, "body", (1010, 1020)),
                         "/c/body.%04d.usd 1010-1020")
        with self.assertRaises(G.PublishError) as e:
            G.R.farm_frames(("/c/body.%04d.usd", 1001, 1100), None, "body v3", (1, 1100))
        self.assertIn("body v3 has frames 1001-1100, not 1-1100. Change Frames on the AI Farm node.", str(e.exception))

    def test_a_path_asks_the_farm_nothing_more(self):
        self.run_graph(workflow="nedo_cloth", inputParam="garment", input="/r/dress.usd")
        self.assertEqual((self.asked, self.usdcat.argv), ([], []))

    def test_the_farm_away_reads_it_as_images(self):
        def away(path, body=None):
            if body is None:
                raise G.FarmError("Can't reach the farm")
            self.calls.append((path, body))
            return {"id": "j2"}
        G._call = away
        with self.assertRaises(G.PublishError) as e:
            self.run_graph(workflow="nedo_cloth", inputParam="body",
                           input="publish: project=bri3 asset=envSchool type=deformedGeometry name=body.main")
        self.assertIn("holds 2 things the workflow could read", str(e.exception))      # as before this change


class Python27(unittest.TestCase):
    def test_the_script_keeps_to_what_python_2_7_parses(self):
        """The graph job runs in the rez build the show pins, Python 2.7 on the older ones: no f-strings,
        annotations, keyword-only arguments, nonlocal, walrus, yield from, raise from or async. The lookup it
        loads too (decision 0292)."""
        for name in ("comfyfarm_houdini.py", "comfyfarm_resolver.py"):
            text = (HERE / "resources" / name).read_text(encoding="utf-8")
            refused = (ast.JoinedStr, ast.AnnAssign, ast.Nonlocal, ast.NamedExpr, ast.YieldFrom,
                       ast.AsyncFunctionDef, ast.Await, ast.MatMult)
            for node in ast.walk(ast.parse(text)):
                where = "%s line %s" % (name, getattr(node, "lineno", "?"))
                self.assertNotIsInstance(node, refused, where)
                if isinstance(node, ast.FunctionDef):
                    self.assertFalse(node.args.kwonlyargs or node.returns, where)
                    self.assertFalse(any(a.annotation for a in node.args.args), where)
                if isinstance(node, ast.Raise):
                    self.assertIsNone(node.cause, where)
            self.assertIn("from __future__ import print_function", text)

    def test_the_standard_library_only(self):
        """Nothing of the farm, nor anything a show's Python may not have; the pipeline's packages only inside
        the class that calls them, as a publish is looked up."""
        for name in ("comfyfarm_houdini.py", "comfyfarm_resolver.py"):
            tree = ast.parse((HERE / "resources" / name).read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported |= {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom):
                    self.assertEqual(node.level, 0, name)
                    imported.add(node.module.split(".")[0])
            allowed = set(sys.stdlib_module_names) | {"urllib2", "imp", "pipes", "rdo_context", "rdo_publish_pipeline"}
            self.assertEqual(sorted(imported - allowed), [], name)


if __name__ == "__main__":
    unittest.main()
