"""Maya's side of the farm (client/maya): Import outputs (a Kimodo motion's .ma into a namespace of its own and its
skeleton made a HumanIK character; meshes, caches and cameras with Maya's importers), the panel's adapter, and the
installer, with a stand-in `maya.cmds` and `maya.mel`. Nothing here has run in Maya.

    python -m unittest tests.test_maya -v
"""

import importlib
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/maya"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
M = importlib.import_module("comfyfarm_maya")

SOMA77 = ("Root Hips Spine1 Spine2 Chest Neck1 Neck2 Head HeadEnd Jaw LeftEye RightEye LeftShoulder LeftArm "
          "LeftForeArm LeftHand LeftHandThumb1 RightShoulder RightArm RightForeArm RightHand LeftLeg LeftShin "
          "LeftFoot LeftToeBase LeftToeEnd RightLeg RightShin RightFoot RightToeBase RightToeEnd").split()
FOLDER = "/rdo/shows/bri3/sq010/sh0100/renders/kimodo/v001"


def motion_job(folder=FOLDER, takes=2, status="done"):
    files = []
    for k in range(1, takes + 1):
        stem = f"{folder}/sh0100.kimodo_v001" + ("" if k == 1 else f"_take{k}")
        files += [stem + ".bvh", stem + ".ma", stem + ".npz"]
    files.append(f"{folder}/sh0100.kimodo_v001.json")
    return {"id": "jab12", "short_id": "ab12", "status": status, "workflow": "kimodo_motion",
            "outputs": {"file": {"files": files}}}


def scene_text(start=1001, end=1120):
    return (f'//Maya ASCII 2022 scene\ncreateNode joint -n "Hips";\ncreateNode script -n "sceneConfigurationScriptNode";'
            f'\n\tsetAttr ".b" -type "string" "playbackOptions -min {start} -max {end} -ast {start} -aet {end} ";\n')


# ---------------------------------------------------------------- a small fake Maya
class Cmds:
    def __init__(self, loaded=("objExport",), joints=SOMA77, fail_import=None):
        self.loaded, self.joints, self.fail_import = set(loaded), list(joints), fail_import
        self.namespaces, self.imports, self.plugins, self.selected = set(), [], [], None
        self.time, self.times, self.range = 1050.0, [], None

    def pluginInfo(self, name, query=False, loaded=False):  # noqa: N802
        return name in self.loaded

    def loadPlugin(self, name, quiet=False):  # noqa: N802
        if name == "missingPlugin":
            raise RuntimeError("Plug-in, missingPlugin, was not found on MAYA_PLUG_IN_PATH.")
        self.loaded.add(name)
        self.plugins.append(name)

    def namespace(self, exists=None):
        return exists in self.namespaces

    def file(self, path, i=False, type=None, namespace=None, **kw):  # noqa: A002
        if self.fail_import:
            raise RuntimeError(self.fail_import)
        self.imports.append((path, type, namespace))
        self.namespaces.add(namespace)
        if type == "mayaAscii":
            return [f"{namespace}:{j}" for j in self.joints] + [f"{namespace}:Hips_tx"]
        return [f"{namespace}:mesh"]

    def objectType(self, node):  # noqa: N802
        return "joint" if node.rsplit(":", 1)[-1] in self.joints else "transform"

    def currentTime(self, t=None, query=False):  # noqa: N802
        if query:
            return self.time
        self.time = t
        self.times.append(t)

    def playbackOptions(self, **kw):  # noqa: N802
        self.range = kw

    def objExists(self, node):  # noqa: N802
        return True

    def select(self, nodes, replace=False):
        self.selected = list(nodes)


class Mel:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def eval(self, text):
        if self.fail and self.fail in text:
            raise RuntimeError("Character definition is not valid")
        self.calls.append(text)
        if text.startswith("hikCreateCharacter"):
            return text.split('"')[1]
        return None


class Adapter(unittest.TestCase):
    def fake(self, cmds=None, mel=None):
        self.cmds, self.mel = cmds or Cmds(), mel or Mel()
        patches = [mock.patch.object(M, "_cmds", lambda: self.cmds), mock.patch.object(M, "_mel", lambda: self.mel),
                   mock.patch.object(M, "log", lambda text: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class Core(unittest.TestCase):
    def test_namespaces_maya_can_take(self):
        self.assertEqual(M.namespace({"path": f"{FOLDER}/sh0100.kimodo_v001_take2.ma"}), "sh0100_kimodo_v001_take2")
        self.assertEqual(M.namespace({"path": "/x/1001-a.b.usd"}), "_1001_a_b")
        self.assertEqual(M.namespace({"path": "/o/rock.obj"}, shared=True), "rock_obj")

    def test_what_import_outputs_does_with_a_motion(self):
        planned = [(os.path.basename(i["path"]), how, why) for i, how, why in M.plan(motion_job())]
        self.assertEqual([(n, how) for n, how, _ in planned], [
            ("sh0100.kimodo_v001.bvh", None), ("sh0100.kimodo_v001.ma", "ma"), ("sh0100.kimodo_v001.npz", None),
            ("sh0100.kimodo_v001_take2.bvh", None), ("sh0100.kimodo_v001_take2.ma", "ma"),
            ("sh0100.kimodo_v001_take2.npz", None), ("sh0100.kimodo_v001.json", None)])
        self.assertEqual(planned[0][2], "the .ma beside it is the same motion")
        self.assertEqual(planned[2][2], "Maya has nothing to read a .npz file")
        self.assertEqual(M.plan(motion_job(status="running")), [])

    def test_a_bvh_alone_and_other_outputs(self):
        job = {"status": "done", "short_id": "cd34", "outputs": {
            "file": {"files": ["/o/walk.bvh", "/o/rock.glb", "/o/a.png", "/o/c.mov"]},
            "geometry": {"outputs": [{"role": "mesh", "file": "/o/m.usd"}, {"role": "cache", "file": "/o/c.%04d.obj"},
                                     {"role": "camera", "file": "/o/cam.abc"}]}}}
        got = {os.path.basename(i["path"]): (how, why) for i, how, why in M.plan(job)}
        self.assertEqual(got["walk.bvh"], (None, "Maya has no BVH importer"))
        self.assertEqual(got["m.usd"][0], "usd")
        self.assertEqual(got["cam.abc"][0], "abc")
        self.assertEqual(got["c.%04d.obj"], (None, "a file a frame: Maya imports one file"))
        self.assertIn("image plane", got["a.png"][1])
        self.assertIn("movie", got["c.mov"][1])
        self.assertEqual(got["rock.glb"], (None, "Maya has nothing to read a .glb file"))

    def test_humanik_slots_of_kimodos_skeleton(self):
        slots, missing = M.hik_slots([f"|ns:Root|ns:{j}" for j in SOMA77])
        self.assertEqual(missing, [])
        by_id = {node_id: joint.rsplit(":", 1)[-1] for joint, node_id in slots}
        self.assertEqual((by_id[0], by_id[1], by_id[2], by_id[3], by_id[8], by_id[20], by_id[24]),
                         ("Root", "Hips", "LeftLeg", "LeftShin", "Spine1", "Neck1", "Chest"))
        self.assertEqual(len(slots), 23)
        _, missing = M.hik_slots(["ns:Hips", "ns:Head"])
        self.assertIn("LeftShin", missing)

    def test_the_first_key_from_the_farms_scene(self):
        self.assertEqual(M.first_key(scene_text(1001)), 1001)
        self.assertIsNone(M.first_key("//Maya ASCII 2022 scene\n"))


class ImportOutputs(Adapter):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = self.tmp.name.replace("\\", "/")
        for name in ("sh0100.kimodo_v001.ma", "sh0100.kimodo_v001_take2.ma"):
            Path(self.folder, name).write_text(scene_text(1001, 1120))

    def test_each_take_imported_and_made_a_humanik_character(self):
        self.fake()
        result = M.import_outputs(motion_job(self.folder))
        self.assertEqual([(os.path.basename(p), t, ns) for p, t, ns in self.cmds.imports], [
            ("sh0100.kimodo_v001.ma", "mayaAscii", "sh0100_kimodo_v001"),
            ("sh0100.kimodo_v001_take2.ma", "mayaAscii", "sh0100_kimodo_v001_take2")])
        self.assertEqual([m["character"] for m in result["motions"]],
                         ["sh0100_kimodo_v001_hik", "sh0100_kimodo_v001_take2_hik"])
        self.assertEqual(self.cmds.times, [1000, 1050.0, 1000, 1050.0])    # the T-pose frame, then back
        self.assertEqual(self.cmds.range, {"min": 1001, "max": 1120, "animationStartTime": 1001,
                                           "animationEndTime": 1120})
        self.assertIn('setCharacterObject("sh0100_kimodo_v001:LeftShin", "sh0100_kimodo_v001_hik", 3, 0);',
                      self.mel.calls)
        self.assertEqual(self.mel.calls[-1], "hikToggleLockDefinition;")
        text = farm.import_text(motion_job(self.folder), result) + " " + M.import_more_text(result)
        self.assertIn("ab12: imported sh0100.kimodo_v001.ma and sh0100.kimodo_v001_take2.ma.", text)
        self.assertIn("pick it as your character's Source in Character Controls", text)
        self.assertIn("the .ma beside it is the same motion", text)

    def test_a_second_import_changes_nothing(self):
        self.fake()
        self.cmds.namespaces.add("sh0100_kimodo_v001")
        result = M.import_outputs(motion_job(self.folder, takes=1))
        self.assertEqual(self.cmds.imports, [])
        self.assertIn((result["skipped"][1][0]["path"].endswith(".ma"),
                       "it is already in the scene, in the namespace sh0100_kimodo_v001"),
                      [(i["path"].endswith(".ma"), why) for i, why in result["skipped"]])

    def test_humanik_refusing_still_leaves_the_motion(self):
        self.fake(mel=Mel(fail="hikToggleLockDefinition"))
        result = M.import_outputs(motion_job(self.folder, takes=1))
        self.assertEqual(len(result["imported"]), 1)
        self.assertIn("HumanIK said: Character definition is not valid", result["motions"][0]["why"])
        self.assertEqual(self.cmds.time, 1050.0)                          # the time put back all the same
        self.assertIn("characterise it by hand on frame 1000", M.motion_text(result["motions"]))

    def test_a_skeleton_that_isnt_kimodos(self):
        self.fake(Cmds(joints=["Hips", "Head"]))
        result = M.import_outputs(motion_job(self.folder, takes=1))
        self.assertIn("it has no LeftLeg", result["motions"][0]["why"])
        self.assertEqual(self.mel.calls, [])

    def test_a_mesh_with_its_plugin_loaded_first(self):
        self.fake()
        job = {"status": "done", "short_id": "cd34", "outputs": {"geometry": {"outputs": [
            {"role": "mesh", "file": "/o/rock.usd"}, {"role": "mesh", "file": "/o/rock.obj"}]}}}
        result = M.import_outputs(job)
        self.assertEqual(self.cmds.plugins, ["mayaUsdPlugin"])               # objExport was already loaded
        self.assertEqual([t for _p, t, _ns in self.cmds.imports], ["USD Import", "OBJ"])
        self.assertEqual(result["motions"], [])
        self.assertEqual(self.cmds.selected, ["rock_usd:mesh", "rock_obj:mesh"])

    def test_an_import_maya_refuses_is_said(self):
        self.fake(Cmds(fail_import="File read failed"))
        result = M.import_outputs(motion_job(self.folder, takes=1))
        self.assertEqual(result["imported"], [])
        self.assertIn("Maya couldn't import it: File read failed", [why for _i, why in result["skipped"]])


class Panel(Adapter):
    def test_from_selected(self):
        cmds = Cmds()
        attrs = {"tex.fileTextureName": "C:\\plates\\a.%04d.exr", "plane.imageName": "/p/b.exr"}
        cmds.ls = lambda selection=False: ["tex", "cam", "planeT"]
        cmds.listRelatives = lambda n, shapes=False: {"planeT": ["plane"]}.get(n, [])
        cmds.objectType = lambda n: {"tex": "file", "plane": "imagePlane"}.get(n, "transform")
        cmds.getAttr = lambda a: attrs[a]
        self.fake(cmds)
        self.assertEqual(M.selected_sequences(), [("tex", "C:/plates/a.%04d.exr"), ("plane", "/p/b.exr")])

    def test_the_panel_finds_maya(self):
        maya = types.ModuleType("maya")
        maya.cmds = types.SimpleNamespace(file=lambda *a, **k: None)
        maya.__path__ = []
        saved = {k: sys.modules.get(k) for k in ("maya", "maya.cmds", "nuke", "hou", "mari")}
        try:
            for k in ("nuke", "hou", "mari"):
                sys.modules[k] = None                                          # import fails: not these DCCs
            sys.modules["maya"], sys.modules["maya.cmds"] = maya, maya.cmds
            panel = importlib.import_module("comfyfarm_panel")
            self.assertIs(panel.load_host(), M)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


class Installer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("maya_install", REPO / "client/maya/install_for_me.py")
        cls.i = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.i)

    def test_the_modules_folder(self):
        i = self.i
        self.assertEqual(i.modules_dir("/home/a", {}, "linux"), os.path.join("/home/a", "maya", "modules"))
        self.assertEqual(i.modules_dir("C:/U/a", {}, "win32"), os.path.join("C:/U/a", "Documents", "maya", "modules"))
        self.assertEqual(i.modules_dir("/home/a", {"MAYA_APP_DIR": "/prefs/maya"}, "linux"),
                         os.path.join("/prefs/maya", "modules"))

    def test_add_and_remove(self):
        i = self.i
        with tempfile.TemporaryDirectory() as home, mock.patch("builtins.print"):
            self.assertEqual(i.main([], home=home, env={}), 0)
            mod = Path(i.modules_dir(home, {}), i.MODULE)
            text = mod.read_text()
            self.assertTrue(text.startswith("+ AIFarm 1.0 "))
            self.assertTrue(text.strip().endswith("client/maya"))
            self.assertEqual(i.main(["--remove"], home=home, env={}), 0)
            self.assertFalse(mod.exists())

    def test_an_unknown_word_installs_nothing(self):
        i = self.i
        with tempfile.TemporaryDirectory() as home, mock.patch("builtins.print"):
            self.assertEqual(i.main(["--help"], home=home, env={}), 2)
            self.assertFalse(Path(i.modules_dir(home, {}), i.MODULE).exists())

    def test_a_module_path_without_the_users_folder_is_said(self):
        i = self.i
        self.assertEqual(i.module_path_note("/c/maya", "/h/maya/modules", {}), "")
        self.assertEqual(i.module_path_note("/c/maya", "/h/maya/modules", {"MAYA_MODULE_PATH": "/h/maya/modules"}), "")
        self.assertEqual(i.module_path_note("/c/maya", "/h/maya/modules",
                                            {"MAYA_MODULE_PATH": os.pathsep.join(["/rez/mods", "/c/maya/modules"])}), "")
        note = i.module_path_note("/c/maya", "/h/maya/modules", {"MAYA_MODULE_PATH": "/rez/mods"})
        self.assertIn("MAYA_MODULE_PATH=$MAYA_MODULE_PATH" + os.pathsep + "/c/maya/modules", note)

    def test_the_farms_own_module_names_the_client_folder_relatively(self):
        # Appended to MAYA_MODULE_PATH by a launcher (decision 0355): the module must find client/maya from wherever
        # the bank is mounted, so its path is relative to the .mod file.
        text = (REPO / "client/maya/modules/comfyfarm.mod").read_text()
        self.assertEqual(text.split(), ["+", "AIFarm", "1.0", ".."])
        self.assertTrue((REPO / "client/maya/modules/../scripts/userSetup.py").is_file())

    def test_the_start_up_script_puts_the_client_on_the_path(self):
        text = (REPO / "client/maya/scripts/userSetup.py").read_text()
        self.assertIn("executeDeferred(\"import comfyfarm_maya; comfyfarm_maya.install_menu()\")", text)
        compile(text, "userSetup.py", "exec")

    def _run_as_maya_does(self, filename):
        """Maya's executeUserSetup: execfile into __main__'s namespace, where __file__ is Maya's, not this file's."""
        path = REPO / "client/maya/scripts/userSetup.py"
        deferred = []
        utils = types.ModuleType("maya.utils")
        utils.executeDeferred = deferred.append
        maya = types.ModuleType("maya")
        maya.utils = utils
        saved = list(sys.path)
        try:
            client = {str(REPO / "client"), str(REPO / "client/maya")}   # as a fresh Maya has them: not there
            sys.path[:] = [p for p in sys.path if os.path.normpath(os.path.abspath(p)) not in client]
            with mock.patch.dict(sys.modules, {"maya": maya, "maya.utils": utils}), mock.patch("builtins.print"):
                base = list(sys.path)
                sys.path.append(str(path.parent))
                exec(compile(path.read_text(), filename, "exec"), {"__name__": "__main__", "__file__": "/maya/bin/x"})
            added = [p for p in sys.path if p not in base]
        finally:
            sys.path[:] = saved
        return added, deferred

    def test_the_start_up_script_finds_its_folder_without_file(self):
        path = REPO / "client/maya/scripts/userSetup.py"
        for filename in (str(path), "<string>"):     # its own code object, then Python's path
            added, deferred = self._run_as_maya_does(filename)
            self.assertIn(str(REPO / "client"), [os.path.normpath(p) for p in added], filename)
            self.assertIn(str(REPO / "client/maya"), [os.path.normpath(p) for p in added], filename)
            self.assertEqual(deferred, ["import comfyfarm_maya; comfyfarm_maya.install_menu()"])


if __name__ == "__main__":
    unittest.main()
