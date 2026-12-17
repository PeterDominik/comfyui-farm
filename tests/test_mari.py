"""Mari's side of the farm (client/mari/comfyfarm_mari.py, decision 0350): a CHORD or Tatami job's maps as
channels of the current object and a shader reading them, the panel's adapter and the installer, with a
stand-in `mari`.

    python -m unittest tests.test_mari -v
"""

import importlib
import importlib.util
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/mari"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
M = importlib.import_module("comfyfarm_mari")

CHORD = ("color01", "nrm02", "bmp02", "spcr01", "metal01")
TATAMI = ("color01", "nrm02", "bmp02", "spcr01", "ao01")
FOLDER = "/rdo/shows/bri3/assets/rock/rock_diffuse.chord_v001"


def texture_job(channels=CHORD, short="ab12", tiles=True, last=1003, status="done", more=None):
    number = "%04d.0000" if tiles else "1001.0000"
    maps = {c: {"name": c, "pattern": f"{FOLDER}/acescg_map1_noTile_defState_{c}.{number}.exr",
                "pattern_posix": f"{FOLDER}/acescg_map1_noTile_defState_{c}.{number}.exr",
                "first": 1001, "last": last if tiles else 1001} for c in channels}
    out = {"maps": maps}
    out.update(more or {})
    return {"id": "j" + short, "short_id": short, "status": status, "workflow": "chord_pbr", "outputs": out}


def no_size(_path):
    return None


# ---------------------------------------------------------------- a small fake Mari
class Config:
    NATIVE = "native"

    def __init__(self, spaces=("Raw", "acescg", "sRGB - Texture")):
        self.spaces, self.space, self.raw, self.scalar = list(spaces), None, False, False

    def availableColorspaces(self, stage=None):  # noqa: N802
        return list(self.spaces)

    def setColorspace(self, stage, name):  # noqa: N802
        self.space = name

    def setRaw(self, on):  # noqa: N802
        self.raw = on

    def setScalar(self, on):  # noqa: N802
        self.scalar = on


class Image:
    def __init__(self, path="", size=(1024, 1024), depth="half"):
        self.path, self._size, self._depth, self.copied, self.closed = path, list(size), depth, None, False

    def size(self):
        return list(self._size)

    def depth(self):
        return self._depth

    def resize(self, qsize):
        self._size = [qsize.width(), qsize.height()]

    def convertDepth(self, depth):  # noqa: N802
        self._depth = depth

    def copyFrom(self, other):  # noqa: N802
        if other.size() != self.size() or other.depth() != self.depth():   # as Mari 7.1 refuses it
            raise ValueError("Cannot copy from an image which has different dimensions or format.")
        self.copied = other.path

    def close(self):
        self.closed = True


class Layer(str):
    """A layer: its name (the tests compare names) and its images, one per patch."""
    def imageSet(self):  # noqa: N802
        if not hasattr(self, "images"):
            self.images = {}
        return types.SimpleNamespace(image=lambda udim: self.images.setdefault(udim, Image()))


class Channel:
    def __init__(self, name, w, h, depth):
        self._name, self.size, self.depth, self.config, self.imported = name, (w, h), depth, Config(), []
        self.layers, self.reads = ["Base"], True       # as Mari makes a channel; reads: the import finds its file

    def name(self):
        return self._name

    def colorspaceConfig(self):  # noqa: N802
        return self.config

    def setColorspaceConfig(self, config):  # noqa: N802
        self.config = config

    def importImages(self, *args):  # noqa: N802
        self.imported.append(args)
        if self.reads and "$UDIM" in args[0]:          # Mari 7.1 puts an image on a patch only through a template
            self.layers.insert(0, Layer("Layer"))

    def layerList(self):  # noqa: N802
        return list(self.layers)


class Shader:
    def __init__(self, name, kind, inputs):
        self._name, self.kind, self.inputs, self.wired = name, kind, list(inputs), {}

    def name(self):
        return self._name

    def inputNameList(self):  # noqa: N802
        return list(self.inputs)

    def setInput(self, name, channel):  # noqa: N802
        self.wired[name] = channel


# Each shader as Mari offers it, with its inputs as Mari names them: Arnold's as Peter's Mari 7.1 listed them
# (17 December), USD Preview Surface's from Foundry's shader reference pages.
ARNOLD = ("DiffuseWeight DiffuseColor DiffuseRoughness Metalness SpecularWeight SpecularColor SpecularRoughness "
          "SpecularIOR Anisotropy Rotation TransmissionWeight TransmissionColor TransmissionDepth TransmissionScatter "
          "TransmissionScatAnis TransmissionDisp TransmissionRoughness SSSWeight SSSColor SSSRadius SSSScale "
          "CoatWeight CoatColor CoatRoughness CoatIOR SheenWeight SheenColor SheenRoughness ThinThick ThinIOR "
          "EmissionWeight EmissionColor Opacity Normal Bump Vector Displacement").split()
SHADERS = {"Lighting/Standalone/Arnold Standard Surface": tuple(ARNOLD),
           "Lighting/Standalone/USD Preview Surface": ("diffuseColor", "metallic", "roughness", "normal",
                                                      "displacement", "occlusion")}


class Patch:
    def __init__(self, udim):
        self._udim = udim

    def udim(self):
        return self._udim


class Geo:
    def __init__(self, udims=(1001, 1002, 1003), shaders=SHADERS):
        self.udims, self.shader_types = list(udims), dict(shaders)
        self.channels, self.shaders, self.current = {}, {}, None

    def patchList(self):  # noqa: N802
        return [Patch(u) for u in self.udims]

    def findChannel(self, name):  # noqa: N802
        return self.channels.get(name)

    def createChannel(self, name, w, h, depth):  # noqa: N802
        self.channels[name] = Channel(name, w, h, depth)
        return self.channels[name]

    def shaderStandaloneTypeList(self):  # noqa: N802
        return list(self.shader_types)

    def findShader(self, name):  # noqa: N802
        return self.shaders.get(name)

    def createStandaloneShader(self, name, kind):  # noqa: N802
        self.shaders[name] = Shader(name, kind, self.shader_types[kind])
        return self.shaders[name]

    def setCurrentShader(self, shader):  # noqa: N802
        self.current = shader


def fake_mari(geo=None, project=True):
    m = types.ModuleType("mari")
    m.geo = types.SimpleNamespace(current=lambda: geo)
    m.projects = types.SimpleNamespace(current=lambda: object() if project else None)
    m.ColorspaceConfig = types.SimpleNamespace(COLORSPACE_STAGE_NATIVE=Config.NATIVE)
    m.ImageSet = types.SimpleNamespace(SCALE_THE_IMAGE="scale image")
    m.LayerStack = types.SimpleNamespace(CREATE_NEW_LAYERS="new layers")
    m.opened = []
    m.sources = []

    def open_image(path):
        m.opened.append(path)
        m.sources.append(Image(path, (480, 640), "float"))
        return [m.sources[-1]]
    m.images = types.SimpleNamespace(open=open_image, selected=lambda: [])
    return m


# ---------------------------------------------------------------- the core
class Core(unittest.TestCase):
    def test_tiles_become_mari_udim_templates(self):
        item = farm.outputs_of(texture_job())[0]
        self.assertEqual(M.mari_template(item), f"{FOLDER}/acescg_map1_noTile_defState_color01.$UDIM.0000.exr")
        self.assertEqual(M.tiles_of(item), [1001, 1002, 1003])
        self.assertEqual(M.first_file(item), f"{FOLDER}/acescg_map1_noTile_defState_color01.1001.0000.exr")

    def test_one_file_is_a_template_for_its_tile(self):
        """Mari imports onto a patch only through a $UDIM template (Peter's Mari 7.1, 17 December)."""
        item = farm.outputs_of(texture_job(tiles=False))[0]
        self.assertEqual(M.mari_template(item), f"{FOLDER}/acescg_map1_noTile_defState_color01.$UDIM.0000.exr")
        self.assertEqual(M.tiles_of(item), [1001])
        plain = {"kind": "map", "name": "color01", "path": "/o/v1001_x/rock_color.exr", "first": None}
        self.assertEqual(M.mari_template(plain), "/o/v1001_x/rock_color.exr")

    def test_frames_take_the_first(self):
        item = {"kind": "map", "name": "color01", "path": "/o/tex.1001.%04d.exr", "first": 5, "last": 9}
        self.assertEqual(M.mari_template(item), "/o/tex.$UDIM.0005.exr")
        self.assertEqual(M.tiles_of(item), [1001])

    def test_channel_size_holds_the_map(self):
        self.assertEqual(M.channel_size((2048, 2048)), 2048)
        self.assertEqual(M.channel_size((3000, 1500)), 4096)
        self.assertEqual(M.channel_size((100, 100)), 256)
        self.assertEqual(M.channel_size((90000, 10)), 32768)
        self.assertEqual(M.channel_size(None), M.DEFAULT_SIZE)

    def test_image_size_from_an_exr_and_a_png_header(self):
        with tempfile.TemporaryDirectory() as d:
            exr = os.path.join(d, "a.exr")
            with open(exr, "wb") as f:
                f.write(b"\x76\x2f\x31\x01" + struct.pack("<i", 2))
                f.write(b"compression\0compression\0" + struct.pack("<i", 1) + b"\x03")
                f.write(b"dataWindow\0box2i\0" + struct.pack("<i", 16) + struct.pack("<iiii", 0, 0, 2047, 1023))
                f.write(b"\0")
            png = os.path.join(d, "a.png")
            with open(png, "wb") as f:
                f.write(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 640, 480))
            self.assertEqual(M.image_size(exr), (2048, 1024))
            self.assertEqual(M.image_size(png), (640, 480))
            self.assertIsNone(M.image_size(os.path.join(d, "missing.exr")))

    def test_plan_names_a_channel_per_role(self):
        p = M.plan(texture_job(TATAMI), [1001, 1002, 1003], size_of=lambda _p: (2048, 2048))
        self.assertEqual(p["name"], "rock_diffuse_chord_v001")
        self.assertEqual(list(p["maps"]), ["basecolor", "roughness", "normal", "height", "ao"])
        base = p["maps"]["basecolor"]
        self.assertEqual(base["channel"], "rock_diffuse_chord_v001_basecolor")
        self.assertEqual((base["colour"], base["scalar"], base["size"]), (True, False, 2048))
        self.assertEqual((p["maps"]["height"]["colour"], p["maps"]["height"]["scalar"]), (False, True))
        self.assertEqual(p["maps"]["normal"]["scalar"], False)

    def test_tiles_the_object_has_no_patch_for_are_left_out(self):
        p = M.plan(texture_job(last=1004), [1001, 1002], size_of=no_size)
        self.assertEqual(p["maps"]["basecolor"]["tiles"], [1001, 1002])
        self.assertEqual(p["maps"]["basecolor"]["missing"], [1003, 1004])
        self.assertIn("no patch for tiles 1003-1004", M.tiles_note(p["maps"]))
        none = M.plan(texture_job(), [1010], size_of=no_size)
        self.assertEqual(none["maps"], {})
        self.assertIn("no patch for its tiles 1001-1003", none["skipped"][0][1])

    def test_a_map_no_material_takes_or_a_second_of_a_role_is_skipped(self):
        p = M.plan(texture_job(("color01", "color02", "mask01")), None, size_of=no_size)
        self.assertEqual(list(p["maps"]), ["basecolor"])
        self.assertEqual([i["name"] for i, _why in p["skipped"]], ["color02", "mask01"])

    def test_an_unfinished_job_makes_nothing(self):
        self.assertEqual(M.plan(texture_job(status="running"))["maps"], {})

    def test_shader_types_and_inputs_found_by_their_letters(self):
        types_ = ["Lighting/Standalone/Arnold Standard Surface", "Lighting/Standalone/USD Preview Surface",
                  "Lighting/Standalone/Principled BRDF"]
        self.assertEqual(M.shader_type(types_, "arnold"), types_[0])
        self.assertEqual(M.shader_type(types_, "usd"), types_[1])
        self.assertEqual(M.shader_type(["Ai Standard Surface"], "arnold"), "Ai Standard Surface")
        self.assertIsNone(M.shader_type(types_[2:], "arnold"))
        self.assertEqual(M.pick(["DiffuseWeight", "DiffuseColor"], M.INPUTS["basecolor"]), "DiffuseColor")
        self.assertEqual(M.pick(["Normal Map", "Bump Map"], M.INPUTS["normal"]), "Normal Map")
        self.assertIsNone(M.pick(["Opacity"], M.INPUTS["ao"]))

    def test_the_menu_offers_a_material_per_shader(self):
        self.assertEqual(list(M.MATERIAL_ACTIONS), [("arnold", "Import material/Arnold Standard Surface"),
                                                    ("usd", "Import material/USD Preview Surface")])
        for name in ("has_maps", "make_material", "material_text", "import_outputs", "selected_sequences",
                     "selection_hint", "browse_sequence", "browse_folder", "log"):
            self.assertTrue(callable(getattr(M, name)), name)


# ---------------------------------------------------------------- with a stand-in Mari
class Host(unittest.TestCase):
    def setUp(self):
        self.geo = Geo()
        self.mari = fake_mari(self.geo)
        patcher = mock.patch.dict(sys.modules, {"mari": self.mari})
        patcher.start()
        self.addCleanup(patcher.stop)
        sizes = mock.patch.object(M, "image_size", return_value=(2048, 2048))
        sizes.start()
        self.addCleanup(sizes.stop)
        qsize = mock.patch.object(M, "_qsize", lambda w, h: types.SimpleNamespace(width=lambda: w, height=lambda: h))
        qsize.start()                                   # no Qt here
        self.addCleanup(qsize.stop)

    def test_import_outputs_makes_a_channel_per_map(self):
        job = texture_job()
        result = M.import_outputs(job)
        self.assertEqual(len(result["imported"]), 5)
        self.assertEqual(result["skipped"], [])
        base = self.geo.channels["rock_diffuse_chord_v001_basecolor"]
        self.assertEqual((base.size, base.depth), ((2048, 2048), 16))
        self.assertEqual(base.imported, [(f"{FOLDER}/acescg_map1_noTile_defState_color01.$UDIM.0000.exr",
                                          "scale image")])
        self.assertEqual(base.layers, ["Layer", "Base"])
        self.assertEqual((base.config.space, base.config.raw, base.config.scalar), ("acescg", False, False))
        rough = self.geo.channels["rock_diffuse_chord_v001_roughness"]
        self.assertEqual((rough.config.raw, rough.config.scalar), (True, True))
        self.assertIn("imported 5 maps", farm.import_text(job, result))

    def test_a_channel_already_there_is_not_imported_again(self):
        M.import_outputs(texture_job())
        before = self.geo.channels["rock_diffuse_chord_v001_basecolor"]
        M.import_outputs(texture_job())
        self.assertIs(self.geo.channels["rock_diffuse_chord_v001_basecolor"], before)
        self.assertEqual(len(before.imported), 1)

    def test_an_import_mari_reads_nothing_from_is_said(self):
        geo = self.geo
        real = geo.createChannel

        def silent(*a):
            ch = real(*a)
            ch.reads = False
            return ch
        geo.createChannel = silent
        job = texture_job()
        result = M.import_outputs(job)
        self.assertEqual(result["imported"], [])
        self.assertEqual(len(result["skipped"]), 5)
        self.assertIn("Mari read no image from", result["skipped"][0][1])
        self.assertIn("nothing was imported", farm.import_text(job, result))

    def test_an_empty_channel_left_by_a_failed_import_is_filled(self):
        empty = self.geo.createChannel("rock_diffuse_chord_v001_basecolor", 1024, 1024, 16)
        M.import_outputs(texture_job())
        self.assertEqual(empty.layers, ["Layer", "Base"])

    def test_a_map_that_isnt_square_is_stretched_onto_each_patch(self):
        """Mari's import leaves a patch black for a 480 x 640 map (Peter's Mari 7.1, 17 December)."""
        with mock.patch.object(M, "image_size", return_value=(480, 640)):
            result = M.import_outputs(texture_job(("color01",)))
        self.assertEqual(len(result["imported"]), 1)
        layer = self.geo.channels["rock_diffuse_chord_v001_basecolor"].layers[0]
        self.assertEqual(sorted(layer.images), [1001, 1002, 1003])
        self.assertEqual(layer.images[1002].copied, f"{FOLDER}/acescg_map1_noTile_defState_color01.1002.0000.exr")
        self.assertTrue(all(s.closed for s in self.mari.sources))

    def test_a_square_map_is_left_to_the_import(self):
        with mock.patch.object(M, "image_size", return_value=(2048, 2048)):
            M.import_outputs(texture_job(("color01",)))
        self.assertEqual(self.mari.opened, [])

    def test_a_map_mari_cant_stretch_is_said(self):
        with mock.patch.object(M, "image_size", return_value=(480, 640)), \
                mock.patch.object(Image, "convertDepth", lambda self, d: None):
            job = texture_job(("color01",))
            result = M.import_outputs(job)
        self.assertEqual(result["imported"], [])
        self.assertIn("480 x 640 and Mari's patches are square", result["skipped"][0][1])

    def test_a_still_opens_in_the_image_manager_and_a_movie_is_said(self):
        job = texture_job(more={"frame_pattern": "/o/x.%04d.exr"})
        job["outputs"] = {"image": "/o/ref.png", "first": 1, "last": 1}
        with mock.patch.object(farm, "outputs_of", return_value=[
                {"kind": "image", "name": "", "path": "/o/ref.png", "ext": "png", "first": None, "last": None},
                {"kind": "movie", "name": "", "path": "/o/x.mov", "ext": "mov", "first": None, "last": None}]):
            result = M.import_outputs(job)
        self.assertEqual(self.mari.opened, ["/o/ref.png"])
        self.assertEqual([i["ext"] for i, _why in result["skipped"]], ["mov"])

    def test_no_project_says_what_to_open(self):
        self.mari.projects.current = lambda: None
        result = M.import_outputs(texture_job())
        self.assertEqual(len(result["skipped"]), 5)
        self.assertIn("Open a Mari project first", result["skipped"][0][1])
        made = M.make_material(texture_job(), "arnold")
        self.assertIn("Open a Mari project first", M.material_text(texture_job(), made))

    def test_arnold_material_reads_each_map(self):
        job = texture_job(TATAMI)
        result = M.make_material(job, "arnold")
        shader = self.geo.shaders["rock_diffuse_chord_v001_arnold"]
        self.assertIs(self.geo.current, shader)
        self.assertEqual(shader.kind, "Lighting/Standalone/Arnold Standard Surface")
        self.assertEqual(sorted(shader.wired), ["DiffuseColor", "Displacement", "Normal", "SpecularRoughness"])
        self.assertEqual(shader.wired["DiffuseColor"].name(), "rock_diffuse_chord_v001_basecolor")
        self.assertEqual(result["unwired"], ["ao"])
        text = M.material_text(job, result)
        self.assertIn("made the Arnold Standard Surface shader rock_diffuse_chord_v001_arnold", text)
        self.assertIn("no input for ao", text)
        self.assertIn("displacement", text)

    def test_usd_preview_surface_takes_the_ao_too(self):
        result = M.make_material(texture_job(TATAMI), "usd")
        shader = self.geo.shaders["rock_diffuse_chord_v001_usd"]
        self.assertEqual(sorted(shader.wired), ["diffuseColor", "displacement", "normal", "occlusion", "roughness"])
        self.assertEqual(result["unwired"], [])

    def test_a_second_import_makes_the_shader_current_and_reuses_the_channels(self):
        M.make_material(texture_job(), "arnold")
        again = M.make_material(texture_job(), "arnold")
        self.assertFalse(again.get("made"))
        self.assertTrue(all(not new for _name, new in again["channels"]))
        self.assertIn("already there", M.material_text(texture_job(), again))

    def test_a_shader_already_there_gets_the_maps_plugged_in(self):
        """A shader left empty by an earlier import is filled (Peter's Mari 7.1, 17 December)."""
        self.geo.createStandaloneShader("rock_diffuse_chord_v001_arnold", "Lighting/Standalone/Arnold Standard Surface")
        again = M.make_material(texture_job(), "arnold")
        shader = self.geo.shaders["rock_diffuse_chord_v001_arnold"]
        self.assertFalse(again.get("made"))
        self.assertIn("DiffuseColor", shader.wired)
        self.assertIn("plugged in", M.material_text(texture_job(), again))

    def test_inputs_named_with_an_extra_word_are_found(self):
        self.assertEqual(M.pick(["inputs:base_color", "SubsurfaceColor"], M.INPUTS["basecolor"]), "inputs:base_color")
        self.assertEqual(M.pick(["SubsurfaceColor", "CoatColor"], M.INPUTS["basecolor"]), None)
        self.assertEqual(M.pick(["NormalCamera", "Normal"], M.INPUTS["normal"]), "Normal")

    def test_the_shaders_inputs_are_said_when_a_map_has_none(self):
        result = M.make_material(texture_job(TATAMI), "arnold")
        text = M.material_text(texture_job(TATAMI), result)
        self.assertIn("Its inputs: DiffuseWeight, DiffuseColor, DiffuseRoughness", text)

    def test_a_mari_without_the_shader_says_so(self):
        self.geo.shader_types = {"Lighting/Standalone/Principled BRDF": ()}
        result = M.make_material(texture_job(), "arnold")
        self.assertEqual(result["why"], "This Mari has no Arnold Standard Surface shader.")
        self.assertEqual(self.geo.channels, {})

    def test_the_panel_finds_mari(self):
        panel = importlib.import_module("comfyfarm_panel")
        self.assertIs(panel.load_host(), M)


class Installer(unittest.TestCase):
    def test_adds_and_removes_the_start_up_script(self):
        spec = importlib.util.spec_from_file_location("mari_install", REPO / "client/mari/install_for_me.py")
        inst = importlib.util.module_from_spec(spec)   # by path: Nuke and Houdini have an install_for_me.py too
        spec.loader.exec_module(inst)
        with tempfile.TemporaryDirectory() as home, mock.patch("builtins.print"):
            self.assertEqual(inst.main([], home=home, env={}), 0)
            path = os.path.join(inst.scripts_dir(home), inst.SCRIPT)
            text = Path(path).read_text()
            self.assertIn("comfyfarm_mari.install_menu()", text)
            self.assertIn("/client/mari", text)
            compile(text, path, "exec")
            self.assertEqual(inst.main([], home=home, env={}), 0)             # again: rewritten, not doubled
            self.assertEqual(Path(path).read_text(), text)
            self.assertEqual(inst.main(["--remove"], home=home, env={}), 0)
            self.assertFalse(os.path.exists(path))
        with tempfile.TemporaryDirectory() as home, mock.patch("builtins.print") as said:
            self.assertEqual(inst.main([], home=home, env={"MARI_SCRIPT_PATH": "/pipe/a"}), 1)
            self.assertFalse(os.path.exists(os.path.join(inst.scripts_dir(home), inst.SCRIPT)))
            text = said.call_args[0][0]
            self.assertIn("/client/mari/startup", text)
            self.assertIn("MARI_SCRIPT_PATH=$MARI_SCRIPT_PATH", text)
        self.assertTrue(inst.scripts_dir("/h", windows=True).replace("\\", "/").endswith("Documents/Mari/Scripts"))


class StartupFolder(unittest.TestCase):
    """client/mari/startup/comfyfarm_ai_farm.py, which Mari runs from MARI_SCRIPT_PATH: it finds the client by its own
    path, or by the variable where Mari runs it with no __file__, and adds the menu once."""

    def run_script(self, with_file: bool):
        script = REPO / "client/mari/startup/comfyfarm_ai_farm.py"
        calls = []
        fake = types.ModuleType("comfyfarm_mari")
        fake.install_menu = lambda: calls.append(1)
        env = {"MARI_SCRIPT_PATH": os.pathsep.join(["/pipe/a", str(script.parent)])}
        scope = {"__name__": "__main__"}
        if with_file:
            scope["__file__"] = str(script)
        with mock.patch.dict(sys.modules, {"comfyfarm_mari": fake}), mock.patch.dict(os.environ, env), \
                mock.patch.object(sys, "path", list(sys.path)):
            exec(compile(script.read_text(), str(script), "exec"), scope)
            self.assertIn(str(REPO / "client"), sys.path)
            self.assertIn(str(REPO / "client" / "mari"), sys.path)
        return calls

    def test_by_its_own_path(self):
        self.assertEqual(self.run_script(True), [1])

    def test_by_the_variable(self):
        self.assertEqual(self.run_script(False), [1])

    def test_the_menu_is_added_once(self):
        actions = []
        mari = fake_mari(Geo())
        mari.actions = types.SimpleNamespace(create=lambda name, script: actions.append(name) or name)
        mari.menus = types.SimpleNamespace(addAction=lambda action, path: None)
        with mock.patch.dict(sys.modules, {"mari": mari}), mock.patch.object(M, "_menu_installed", False):
            M.install_menu()
            M.install_menu()
        self.assertEqual(len(actions), len(M.COMMANDS))


if __name__ == "__main__":
    unittest.main()
