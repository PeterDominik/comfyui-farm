"""Inputs that are not images (decision 0264): a geometry file, a cache, a camera, or any other
file a process takes by its extension. What an artist typed resolved to the file the run reads
(fileio/files.py), what a definition says of such an input and what is wrong with it
(definitions.py), and one through the farm: planned, kept with the job, handed to the process
in job.json's `files`.

    python -m unittest tests.test_file_inputs -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_process_runner import Agent, Farmed, definition  # noqa: E402

from comfyfarm.config import PathsConfig  # noqa: E402
from comfyfarm.definitions import Definition, DefinitionRegistry, ParamError  # noqa: E402
from comfyfarm.fileio import files as F  # noqa: E402
from comfyfarm.fileio.errors import SequenceError  # noqa: E402
from comfyfarm.manager.farm import FarmError  # noqa: E402
from comfyfarm.runners.process import with_paths  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


class Resolved(unittest.TestCase):
    """What an artist typed -> the file, or a cache's files, as the farm's machines see them."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = str(self.tmp).replace("\\", "/")
        self.geo = self.tmp / "shows" / "raa" / ".published" / "bpash" / "bpash_1545" / "geo"
        self.geo.mkdir(parents=True)
        (self.geo / "cloth.usd").write_bytes(b"PXR-USDC" + b"\0" * 2040)
        for n in (1001, 1002, 1003, 1005):
            (self.geo / f"body.{n}.obj").write_bytes(b"v 0 0 0\n" * n)
        self.pc = PathsConfig(mappings=[{"posix": "/rdo/shows", "windows": f"{self.root}/shows"}])
        self.at = "/rdo/shows/raa/.published/bpash/bpash_1545/geo"

    def resolve(self, raw, takes="geometry", **kw):
        return F.resolve_file(raw, self.pc, takes, who="Garment", **kw)

    def refused(self, raw, takes="geometry", **kw) -> str:
        with self.assertRaises(SequenceError) as e:
            self.resolve(raw, takes, **kw)
        return str(e.exception)

    def test_one_file_as_the_farm_sees_it(self):
        f = self.resolve(f"{self.at}/cloth.usd")
        self.assertEqual((f.farm_path, f.directory, f.filename), (f"{self.root}/shows/raa/.published/bpash/bpash_1545"
                                                                  f"/geo/cloth.usd", f.directory, "cloth.usd"))
        self.assertTrue(f.directory.endswith("/geo/"))
        self.assertEqual((f.ext, f.takes, f.bytes, f.per_frame, f.frame_count), ("usd", "geometry", 2048, False, None))
        # Its path says the show and shot, and its name the outputs', as an image input's does.
        self.assertEqual((f.show, f.seq_name, f.shot, f.source), ("raa", "bpash", "bpash_1545", "cloth"))
        self.assertEqual(F.files_of(f.as_dict()), ([f.farm_path], None))
        self.assertEqual(F.summary(f), {"takes": "geometry", "name": "cloth.usd", "ext": "usd", "per_frame": False,
                                        "frames": None, "first": None, "last": None, "bytes": 2048,
                                        "size": "2.0 KB"})
        self.assertIsNone(F.summary(None))

    def test_what_is_refused_and_why(self):
        self.assertEqual(self.refused(""), "Garment: no file given.")
        self.assertEqual(self.refused(f"{self.at}/cloth.abc"),
                         "Garment takes .usd, .usda, .usdc, .obj, .ply or .glb files, not .abc. The farm doesn't "
                         "read Alembic, .bgeo or scene files: export it as USD (.usd) from Houdini or Maya.")
        self.assertEqual(self.refused(f"{self.at}/cloth.png", accepts=["npz"]), "Garment takes .npz files, not .png.")
        self.assertEqual(self.refused(f"{self.at}/cloth.abc", "file", accepts=["npz", "json"]),
                         "Garment takes .npz or .json files, not .abc.")         # no USD offered: no hint
        self.assertIn(f"and {self.at} is a folder. Give the file itself.", self.refused(self.at))
        self.assertIn("cloth.obj not found in", self.refused(f"{self.at}/cloth.obj"))
        self.assertEqual(self.refused(f"{self.at}/body.%04d.obj 1001-1003"),
                         "Garment takes one file, and body.%04d.obj names a file a frame. Give one file.")
        self.assertEqual(self.refused(f"{self.at}/cloth.usd 1001-1003"),
                         "Garment takes one file: leave the frames (1001-1003) out.")
        self.assertEqual(self.refused(f"{self.at}/cloth.usd", max_gb=0.000001),
                         "Garment is 2.0 KB, and this workflow takes up to 1e-06 GB.")

    def test_a_cache_one_file_a_frame(self):
        f = self.resolve(f"{self.at}/body.%04d.obj 1001-1003", "cache")
        self.assertEqual((f.first, f.last, f.frame_count, f.per_frame, f.source), (1001, 1003, 3, True, "body"))
        self.assertEqual(f.bytes, 8 * (1001 + 1002 + 1003))
        files, numbers = F.files_of(f.as_dict())
        self.assertEqual(([os.path.basename(x) for x in files], numbers),
                         (["body.1001.obj", "body.1002.obj", "body.1003.obj"], [1001, 1002, 1003]))
        self.assertTrue(all(os.path.isfile(x) for x in files))
        # The pattern alone is every frame there is, and none may be missing.
        self.assertEqual(self.refused(f"{self.at}/body.####.obj", "cache"),
                         "Garment: missing frames in body.####.obj: 1004.")
        self.assertEqual(self.refused(f"{self.at}/body.%04d.obj 1003-1005", "cache"),
                         "Garment: missing frames in body.%04d.obj: 1004.")
        self.assertIn("no files matching none.%04d.obj", self.refused(f"{self.at}/none.%04d.obj", "cache"))
        # The dashboard's live preview adds up no sizes.
        self.assertIsNone(self.resolve(f"{self.at}/body.%04d.obj 1001-1003", "cache", sizes=False).bytes)

    def test_frames_after_one_file_are_the_ones_the_job_uses(self):
        """A cache or a camera in one file: the farm doesn't open it, so it keeps them as given."""
        (self.geo / "body.usd").write_bytes(b"#usda 1.0\n")
        for takes in ("cache", "camera"):
            f = self.resolve(f"{self.at}/body.usd 1001-1100", takes)
            self.assertEqual((f.first, f.last, f.frame_count, f.per_frame), (1001, 1100, 100, False), takes)
            self.assertEqual(F.files_of(f.as_dict()), ([f.farm_path], None))

    def test_without_looking_at_the_disk(self):
        pc = PathsConfig(validate_inputs=False)
        f = F.resolve_file("/elsewhere/not/there.ply", pc, "geometry")
        self.assertEqual((f.farm_path, f.bytes, f.show), ("/elsewhere/not/there.ply", None, None))
        f = F.resolve_file("/elsewhere/c.%04d.ply 5-9", pc, "cache")
        self.assertEqual((f.frame_count, len(F.files_of(f.as_dict())[0])), (5, 5))

    def test_what_each_kind_may_be(self):
        self.assertEqual(F.accepted("camera"), ("usd", "usda", "usdc"))
        self.assertEqual(F.accepted("geometry", ["OBJ"]), ("obj",))
        self.assertEqual(F.accepted("file"), ())
        self.assertEqual([F.size_text(n) for n in (None, 10, 1536, 5 * 2 ** 30, 3000 * 2 ** 30)],
                         ["", "10 bytes", "1.5 KB", "5.0 GB", "3000.0 GB"])

    def test_job_json_gets_its_files_in_order(self):
        f = self.resolve(f"{self.at}/body.%04d.obj 1001-1002", "cache").as_dict()
        got = with_paths(f)
        self.assertEqual((len(got["files"]), got["numbers"], got["takes"]), (2, [1001, 1002], "cache"))
        self.assertIsNone(with_paths(None))
        self.assertEqual(with_paths({"odd": 1}), {"odd": 1})        # a shape this farm doesn't know


def write(root: Path, params: dict, runner: str = "process", **more) -> Definition:
    folder = root / "sim"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    block = {"process": {"type": "process", "environment": "gpu-test", "command": ["python", "{definition}/run.py"]},
             "api": {"type": "api", "endpoint": "fal-ai/x/y", "upload": {}, "send": {}, "fixed": {}}}[runner]
    p = {"id": "sim", "params": params, "writes": {"file": {"ext": "json"}}, "runner": block, **more}
    (folder / "process.yaml").write_text(json.dumps(p), encoding="utf-8")
    return Definition(folder)


GARMENT = {"type": "input", "takes": "geometry", "label": "Garment", "required": True}
BODY = {"type": "input", "takes": "cache", "label": "Body", "required": True}


class Head(unittest.TestCase):
    """What a definition says of an input that is not an image, and what is wrong with it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def problems(self, params, **more):
        return write(self.tmp, params, **more).head_problems

    def test_a_file_input_is_not_an_image_input(self):
        wf = write(self.tmp, {"garment": {**GARMENT, "accepts": ["usd", "obj"], "max_gb": 4,
                                          "help": "The garment at rest."}})
        self.assertEqual(wf.head_problems, [])
        self.assertEqual((wf.ports, wf.port, wf.sequence_param), ({}, None, None))
        port = wf.files["garment"]
        self.assertEqual((port.takes, port.extensions, port.required, port.max_gb),
                         ("geometry", ("usd", "obj"), True, 4))
        self.assertIs(wf.file_port, port)                           # the only one, and required: it names the outputs
        self.assertEqual(wf.params["garment"].type, "file")
        self.assertEqual(wf.schema()["params"], [{
            "name": "garment", "type": "file", "label": "Garment", "required": True, "default": None,
            "help": "The garment at rest.", "file_takes": "geometry", "accepts": ["usd", "obj"], "primary": True}])
        self.assertEqual(wf.validate({"garment": " /a/b.usd "}), {"garment": " /a/b.usd "})
        with self.assertRaisesRegex(ParamError, "Garment is required."):
            wf.validate({})

    def test_its_kinds_formats_unless_it_says(self):
        wf = write(self.tmp, {"garment": GARMENT, "body": {**BODY, "primary": True},
                              "cam": {"type": "input", "takes": "camera"},
                              "weights": {"type": "input", "takes": "file", "accepts": ["npz"]}})
        self.assertEqual(wf.head_problems, [])
        self.assertEqual({n: f.extensions for n, f in wf.files.items()},
                         {"garment": F.FORMATS["geometry"], "body": F.FORMATS["cache"],
                          "cam": ("usd", "usda", "usdc"), "weights": ("npz",)})
        self.assertEqual(wf.file_port.name, "body")                 # the one marked primary
        self.assertEqual([p["primary"] for p in wf.schema()["params"]], [False, True, False, False])

    def test_what_is_wrong_with_one(self):
        said = self.problems({"g": {**GARMENT, "accepts": ["abc"]}})
        self.assertEqual(said, ["param g: accepts: abc isn't a geometry format the farm knows (usd, usda, usdc, obj, "
                                "ply, glb); an input of any other format is takes: file"])
        self.assertEqual(self.problems({"g": {"type": "input", "takes": "file", "required": True}}),
                         ["param g: takes file needs accepts: the extensions it takes, e.g. accepts: [npz]"])
        for bad in ([], "usd", [".usd"], ["USD"], [3]):
            self.assertEqual(self.problems({"g": {**GARMENT, "accepts": bad}}),
                             ["param g: accepts is a list of extensions in lower case without their dot, e.g. "
                              "accepts: [usd, obj]"], bad)
        self.assertEqual(self.problems({"g": {**GARMENT, "frames": {"max": 10}, "match": "plate"}}), [
            f"param g: {k} isn't something an input that takes geometry has (type, takes, accepts, label, help, "
            f"required, primary, max_gb, adapt)" for k in ("frames", "match")])
        self.assertEqual(self.problems({"g": {**GARMENT, "max_gb": 0}}),
                         ["param g: max_gb 0 isn't a size in GB, e.g. max_gb: 4"])

    def test_which_input_names_the_outputs(self):
        # Several, and none says: as a definition with no input (decision 0068), unless one is marked.
        folder = "an output_folder param with required: true, which says the job's show (decision 0068)"
        self.assertEqual(self.problems({"garment": GARMENT, "body": BODY}), [
            f"several inputs (garment, body) and none names the outputs: mark one primary: true (and required: "
            f"true), or give {folder}"])
        self.assertEqual(self.problems({"garment": GARMENT, "body": BODY,
                                        "out": {"type": "output_folder", "required": True}}), [])
        self.assertEqual(self.problems({"garment": {**GARMENT, "primary": True}, "body": {**BODY, "primary": True}}),
                         ["only one input can be primary (found garment, body)"])
        said = self.problems({"g": {"type": "input", "takes": "geometry", "primary": True}})
        self.assertIn("param g: the primary input names the outputs, so it must be required", said)
        # One that is optional names nothing: the folder says the show, as with no input.
        self.assertEqual(self.problems({"g": {"type": "input", "takes": "geometry"}}),
                         [f"param g: left empty it can't name the outputs: make it required: true, or give {folder}"])
        self.assertEqual(self.problems({"g": {"type": "input", "takes": "geometry"},
                                        "out": {"type": "output_folder", "required": True}}), [])
        # Beside an image input, the image input names them.
        plate = {"type": "input", "takes": "images", "required": True}
        wf = write(self.tmp, {"plate": plate, "g": GARMENT})
        self.assertEqual((wf.head_problems, wf.file_port, wf.port.name), ([], None, "plate"))
        self.assertEqual(self.problems({"plate": plate, "g": {**GARMENT, "primary": True}}),
                         ["param g: an image input names the outputs here; primary is for a definition with no image "
                          "input"])

    def test_only_a_process_takes_one_for_now(self):
        said = self.problems({"g": GARMENT}, runner="api", provider="fal", task="tests", models=[
            {"file": "fal-ai/x/y", "licence": "provider-terms"}], cost={"unit": "image", "price": 0.1})
        self.assertIn("param g: takes geometry is for process definitions (runner: {type: process}); a ComfyUI graph "
                      "or an outside provider can't be given such a file yet", said)

    def test_a_wrong_takes_names_them_all(self):
        self.assertEqual(self.problems({"g": {"type": "input", "takes": "mesh", "required": True}}),
                         ["param g: takes must be image, images or video, or for a file that is not an image "
                          "geometry, cache, camera or file, not 'mesh'"])

    def test_an_eval_gives_one_as_it_gives_an_image(self):
        folder = self.tmp / "sim"
        params = {"g": GARMENT, "out": {"type": "output_folder"}}
        checks = {"files": {"json": 1}}
        self.assertEqual(self.problems(params, eval={"inputs": {"g": "eval/cube.obj"}, "checks": checks}),
                         ["eval.inputs.g: eval/cube.obj isn't in sim/"])
        self.assertEqual(self.problems(params, eval={"inputs": {}, "checks": checks}),
                         ["eval.inputs: the required input g isn't given"])
        self.assertEqual(self.problems(params, eval={"inputs": {"g": "run.py"}, "params": {"g": "x"},
                                                     "checks": checks}),
                         ["eval.inputs.g: run.py isn't in sim/", "eval.params: g is an input: give it in eval.inputs"])
        self.assertFalse(folder.joinpath("run.py").exists())

    def test_no_other_definition_in_the_repo_changed(self):
        """Only the farm's three geometry tests, NeDO and ActionMesh take such an input yet (decisions
        0265, 0269, 0273, 0276, 0360), so each other keeps the request it made before."""
        registry = DefinitionRegistry(REPO / "workflows")
        self.assertEqual([n for n, wf in registry.workflows.items() if wf.files],
                         ["actionmesh_v2", "geo_adapt_test", "geo_read_test", "geo_test", "nedo_cloth"])
        wf = registry.workflows["gpu_test"]
        self.assertNotIn("files", wf.request({}, None, "/out"))
        self.assertNotIn("file_takes", json.dumps(wf.schema()))


@unittest.skipIf(Agent is None, "the agent needs httpx and websockets")
class ThroughTheFarm(Farmed):
    """A process job whose inputs are a garment and a body cache: planned by the manager, kept
    with the job, and read by the command from job.json's `files`."""

    def definitions(self):
        definition(self.workflows, "sim", params={"garment": {**GARMENT, "primary": True, "accepts": ["usd", "obj"]},
                                                  "body": {**BODY, "required": False}},
                   writes={"file": {"ext": "json"}})
        definition(self.workflows, "plain", params={"output_path": {"type": "output_folder", "required": True}},
                   writes={"file": {"ext": "json"}})
        geo = Path(self.root, "shows/xyz/.published/abc/abc_0010/geo")
        geo.mkdir(parents=True)
        (geo / "garment.usd").write_bytes(b"PXR-USDC" + b"\0" * 92)
        for n in (1001, 1002):
            (geo / f"body.{n}.obj").write_bytes(b"v 0 0 0\n")
        self.at = "/rdo/shows/xyz/.published/abc/abc_0010/geo"

    def test_it_is_planned_from_the_file(self):
        plan = self.farm.plan("sim", {"garment": f"{self.at}/garment.usd", "body": f"{self.at}/body.%04d.obj"})
        s = self.farm.plan_summary(plan)
        self.assertEqual((s["show"], s["seq"], s["shot"], s["source"]), ("xyz", "abc", "abc_0010", "garment"))
        self.assertEqual(s["first_file"], "garment.sim_v001.json")              # named after the garment
        self.assertTrue(s["output_dir"].endswith("/shows/xyz/_project_ref/_cg/comfyui/renders/abc_0010"))
        self.assertEqual(s["files"]["garment"], {"takes": "geometry", "name": "garment.usd", "ext": "usd",
                                                 "per_frame": False, "frames": None, "first": None, "last": None,
                                                 "bytes": 100, "size": "100 bytes"})
        self.assertEqual((s["files"]["body"]["frames"], s["files"]["body"]["first"], s["files"]["body"]["bytes"]),
                         (2, 1001, None))                                       # a preview adds up no sizes
        self.assertEqual((s["frames"], s["inputs"]), (None, {}))
        # Left empty, an optional one is None.
        s = self.farm.plan_summary(self.farm.plan("sim", {"garment": f"{self.at}/garment.usd"}))
        self.assertEqual(s["files"]["body"], None)

    def test_a_wrong_file_is_refused_before_it_is_queued(self):
        for params, why in (
                ({"garment": f"{self.at}/garment.abc"}, "Garment takes .usd or .obj files, not .abc. The farm doesn't"),
                ({"garment": f"{self.at}/missing.usd"}, "Garment: missing.usd not found in"),
                ({"garment": f"{self.at}/garment.usd", "body": f"{self.at}/body.%04d.obj 1001-1004"},
                 "Body: missing frames in body.%04d.obj: 1003, 1004."),
                ({}, "Garment is required.")):
            with self.assertRaises((SequenceError, ParamError, FarmError)) as e:
                self.farm.submit("sim", params, "ann")
            self.assertIn(why, str(e.exception))
        self.assertEqual(self.store.list(), [])

    def test_the_command_reads_it_from_job_json(self):
        job = self.farm.submit("sim", {"garment": f"{self.at}/garment.usd",
                                       "body": f"{self.at}/body.%04d.obj 1001-1002"}, "ann")
        info = job["info"]
        self.assertEqual((info["show"], info["shot"], info["source"], info["input"]), ("xyz", "abc_0010", "garment",
                                                                                      None))
        self.assertEqual(info["files_posix"], {"garment": f"{self.at}/garment.usd",
                                               "body": f"{self.at}/body.%04d.obj"})
        self.assertEqual((info["files"]["body"]["bytes"], info["files"]["garment"]["takes"]), (16, "geometry"))
        self.farm.cfg.provenance.enabled = True
        row = self.done(job)
        [report] = row["outputs"]["file"]["files"]
        self.assertTrue(report.endswith("/abc_0010/garment.sim_v001.json"), report)
        seen = self.store.get(job["id"], with_prompt=True)["prompt"]["job"]      # job.json, as the machine wrote it
        self.assertEqual(sorted(seen["files"]), ["body", "garment"])
        garment, body = seen["files"]["garment"], seen["files"]["body"]
        root = str(self.root).replace("\\", "/")       # as the farm writes a Windows machine's paths
        self.assertEqual((garment["files"], garment["numbers"], garment["ext"]),
                         ([f"{root}/shows/xyz/.published/abc/abc_0010/geo/garment.usd"], None, "usd"))
        self.assertEqual(([os.path.basename(f) for f in body["files"]], body["numbers"], body["per_frame"]),
                         (["body.1001.obj", "body.1002.obj"], [1001, 1002], True))
        self.assertTrue(all(os.path.isfile(f) for f in garment["files"] + body["files"]))
        self.assertEqual((seen["input"], seen["inputs"]), (None, {}))

    def test_its_provenance_file_names_them(self):
        self.farm.cfg.provenance.enabled = True
        row = self.done(self.farm.submit("sim", {"garment": f"{self.at}/garment.usd"}, "ann"))
        doc = json.loads(Path(row["outputs"]["provenance"]).read_text(encoding="utf-8"))
        self.assertEqual(doc["inputs"]["files"], {"garment": f"{self.at}/garment.usd", "body": None})
        self.assertEqual((doc["inputs"]["input"], doc["shot"]["source"]), (None, "garment"))

    def test_a_machine_that_cannot_read_it_says_so(self):
        job = self.farm.submit("sim", {"garment": f"{self.at}/garment.usd"}, "ann")
        os.remove(Path(self.root, "shows/xyz/.published/abc/abc_0010/geo/garment.usd"))
        self.beat()
        self.until(lambda: self.store.get(job["id"])["status"] == "failed", what="the job to fail")
        self.assertIn("gpu1 can't read Garment: ", self.store.get(job["id"])["error"])
        self.assertIn("garment.usd isn't there as this machine sees it.", self.store.get(job["id"])["error"])

    def test_the_other_definitions_get_no_files(self):
        job = self.farm.submit("plain", {"output_path": "/rdo/shows/xyz/out"}, "ann")
        self.assertNotIn("files", job["info"])
        self.done(job)
        row = self.store.get(job["id"], with_prompt=True)
        self.assertNotIn("files", row["request"])
        self.assertNotIn("files", row["prompt"]["job"])


if __name__ == "__main__":
    unittest.main()
