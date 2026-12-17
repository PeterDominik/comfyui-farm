"""A material from a finished texture job in Houdini (client/houdini/comfyfarm_material.py,
decision 0340): which map is which, their paths as a MaterialX image reads them, and the nodes
made in /mat, in the network the artist is in, or in the Solaris stage, with a stand-in `hou`.

    python -m unittest tests.test_houdini_material -v
"""

import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
for sub in ("client", "client/houdini"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))
farm = importlib.import_module("comfyfarm_client")
M = importlib.import_module("comfyfarm_material")

CHANNELS = ("color01", "nrm02", "bmp02", "spcr01", "metal01")          # CHORD's
TATAMI = ("color01", "nrm02", "bmp02", "spcr01", "ao01")


def texture_job(channels=CHANNELS, short="ab12", workflow="chord_pbr", tiles=True):
    folder = "/rdo/shows/bri3/assets/rock/rock_diffuse.chord_v001"
    number = "%04d.0000" if tiles else "1001.0000"
    maps = {c: {"name": c, "pattern": f"{folder}/acescg_map1_noTile_defState_{c}.{number}.exr",
                "pattern_posix": f"{folder}/acescg_map1_noTile_defState_{c}.{number}.exr",
                "first": 1001, "last": 1012 if tiles else 1001} for c in channels}
    return {"id": "j" + short, "short_id": short, "status": "done", "workflow": workflow, "outputs": {"maps": maps}}


# ---------------------------------------------------------------- a small fake Houdini
class Category:
    def __init__(self, name):
        self.name = name


class NodeType:
    def __init__(self, name, category):
        self._name, self._category = name, category

    def name(self):
        return self._name

    def category(self):
        return self._category


class Parm:
    def __init__(self, value="", menu=(), name=""):
        self.value, self.menu, self._name, self.expression = value, tuple(menu), name, None

    def name(self):
        return self._name

    def setExpression(self, text):  # noqa: N802
        self.expression = text

    def set(self, v):
        self.value = v

    def eval(self):
        return self.value

    def unexpandedString(self):  # noqa: N802
        return self.value

    def menuItems(self):  # noqa: N802
        return self.menu


# What each node type's network holds, and the parameters a node of the type has.
KIDS = {"mat": "vop", "stage": "lop", "lopnet": "lop", "materiallibrary": "vop", "obj": "obj", "geo": "sop",
        "subnet": "vop", "arnold_materialbuilder": "vop"}
PARMS = {"mtlximage": lambda: {"file": Parm(), "signature": Parm("color3", ("default", "color3", "vector3")),
                               "filecolorspace": Parm("", ("auto", "ACEScg", "Raw"))},
         "mtlxtriplanarprojection": lambda: {f: Parm() for f in ("filex", "filey", "filez")},
         "mtlxposition": lambda: {"space": Parm("world", ("world", "object", "model"))},
         "mtlxmultiply": lambda: {"signature": Parm("default", ("default", "vector3", "vector3FA")),
                                  "in2": Parm(0.0)},
         "subnetconnector": lambda: {"parmname": Parm("")},
         "arnold::image": lambda: {"filename": Parm(), "color_space": Parm("auto", ("auto", "ACEScg", "Raw"))},
         "arnold::triplanar": lambda: {"coord_space": Parm("world", ("world", "object", "pref"))}}
TUPLES = {"arnold::triplanar": lambda: {"scale": tuple(Parm(1.0, name=f"scale{a}") for a in "xyz")}}


class Node:
    def __init__(self, hou, path, type_name, parent=None):
        self.hou, self._path, self.parent_node = hou, path, parent
        lop = parent is not None and KIDS.get(parent.type().name()) == "lop"
        vop = parent is not None and KIDS.get(parent.type().name()) == "vop"
        category = hou.vop if vop else hou.lop if lop else hou.manager
        self._type = NodeType(type_name, category)
        self.parms = PARMS.get(type_name, dict)()
        self.tuples = TUPLES.get(type_name, dict)()
        self.kids, self.ins, self.named, self.comment = [], {}, {}, ""
        self.selected = self.shown = False
        hou.nodes[path] = self

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[1]

    def type(self):
        return self._type

    def parent(self):
        return self.parent_node

    def childTypeCategory(self):  # noqa: N802
        return {"vop": self.hou.vop, "lop": self.hou.lop}.get(KIDS.get(self._type.name()), self.hou.other)

    def parm(self, name):
        return self.parms.get(name)

    def parmTuple(self, name):  # noqa: N802
        return self.tuples.get(name)

    def node(self, rel):
        return self.hou.nodes.get(f"{self._path}/{rel}")

    def children(self):
        return list(self.kids)

    def createNode(self, type_name, name):  # noqa: N802
        if type_name in self.hou.missing:
            raise RuntimeError("Invalid node type name")
        n = Node(self.hou, f"{self._path}/{name}", type_name, self)
        self.kids.append(n)
        if type_name == "arnold_materialbuilder":   # as HtoA makes one: its output, a Standard Surface into it
            out = n.createNode("arnold_material", "OUT_material")
            out.setNamedInput("surface", n.createNode("arnold::standard_surface", "standard_surface1"), 0)
        return n

    def destroy(self):
        self.parent_node.kids.remove(self)
        for p in [p for p in self.hou.nodes if p == self._path or p.startswith(self._path + "/")]:
            del self.hou.nodes[p]

    def setInput(self, index, node, output=0):  # noqa: N802
        self.ins[index] = node

    def setNamedInput(self, name, node, output):  # noqa: N802
        if name in self.hou.refused_inputs:
            raise RuntimeError(f"no input named {name}")
        self.named[name] = node

    def outputs(self):
        return [n for n in self.hou.nodes.values() if self in n.ins.values() or self in n.named.values()]

    def displayNode(self):  # noqa: N802
        return next((n for n in self.kids if n.shown), None)

    def setDisplayFlag(self, on):  # noqa: N802
        for n in self.parent_node.kids:
            n.shown = False
        self.shown = on

    def setSelected(self, v):  # noqa: N802
        self.selected = v

    def setComment(self, text):  # noqa: N802
        self.comment = text

    def setGenericFlag(self, *a):  # noqa: N802
        pass

    def layoutChildren(self, items=()):  # noqa: N802
        pass

    def moveToGoodPosition(self):  # noqa: N802
        pass


class Tab:
    def __init__(self, hou, pwd, current=True):
        self.hou, self._pwd, self.current = hou, pwd, current

    def type(self):
        return self.hou.paneTabType.NetworkEditor

    def isCurrentTab(self):  # noqa: N802
        return self.current

    def pwd(self):
        return self._pwd


def fake_hou():
    h = types.ModuleType("hou")
    h.nodes, h.tabs, h.missing, h.refused_inputs = {}, [], set(), set()
    h.vop, h.lop, h.manager, h.other = Category("Vop"), Category("Lop"), Category("Manager"), Category("Object")
    h.vopNodeTypeCategory = lambda: h.vop
    h.lopNodeTypeCategory = lambda: h.lop
    h.node = lambda p: h.nodes.get(p)
    h.selectedNodes = lambda: [n for n in h.nodes.values() if n.selected]
    h.nodeFlag = types.SimpleNamespace(DisplayComment=1)
    h.paneTabType = types.SimpleNamespace(NetworkEditor="net", SceneViewer="view")
    h.ui = types.SimpleNamespace(paneTabs=lambda: h.tabs)
    for path, type_name in (("/mat", "mat"), ("/stage", "stage"), ("/obj", "obj")):
        Node(h, path, type_name)
    return h


def fake_voptoolutils(hou, works=True, style="h21"):
    """As the Tab menu makes a Karma Material Builder. h21, as in Peter's Houdini (17 December): one
    Subnet Outputs node, Material_Outputs_and_AOVs, its surface from a Standard Surface, its
    displacement from a MaterialX Displacement, its properties from Karma Material Properties.
    connectors, as older ones: a Subnet Connector per output, only the surface wired."""
    v = types.ModuleType("voptoolutils")
    v.KARMAMTLX_TAB_MASK = "karma"

    def setup(destination_node=None, name=None, mask=None, folder_label=None):
        if not works:
            raise RuntimeError("Cannot delete nodes while cooking.")
        b = destination_node.createNode("subnet", name)
        surface = b.createNode("mtlxstandard_surface", "mtlxstandard_surface")
        if style == "h21":
            out = b.createNode("subnetoutput", "Material_Outputs_and_AOVs")
            out.setNamedInput("surface", surface, "out")
            out.setNamedInput("displacement", b.createNode("mtlxdisplacement", "mtlxdisplacement"), "out")
            out.setNamedInput("properties", b.createNode("kma_material_properties", "material_properties"), "out")
            b.createNode("subnet_inputs", "inputs")
            return b
        out = b.createNode("subnetconnector", "surface_output")
        out.parms["parmname"].set("surface")
        out.setInput(0, surface)
        b.createNode("subnetconnector", "displacement_output").parms["parmname"].set("displacement")
        return b
    v._setupMtlXBuilderSubnet = setup
    return v


class MaterialCore(unittest.TestCase):
    def test_each_map_has_its_role_by_channel_or_name(self):
        self.assertEqual([M.role_of(c) for c in CHANNELS + ("ao01",)],
                         ["basecolor", "normal", "height", "roughness", "metalness", "ao"])
        self.assertEqual(M.role_of("basecolor"), "basecolor")     # an older job's maps keyed by name
        self.assertIsNone(M.role_of("mask01"))
        self.assertIsNone(M.role_of(""))

    def test_udim_tiles_frames_and_one_file_as_houdini_reads_them(self):
        tiles = {"path": "/t/acescg_map1_noTile_defState_color01.%04d.0000.exr", "first": 1001}
        frames = {"path": "/t/acescg_map1_noTile_defState_color01.1001.%04d.exr", "first": 1}
        self.assertEqual(M.houdini_path(tiles), "/t/acescg_map1_noTile_defState_color01.<UDIM>.0000.exr")
        self.assertEqual(M.houdini_path(frames), "/t/acescg_map1_noTile_defState_color01.1001.$F4.exr")
        self.assertEqual(M.houdini_path({"path": "/t/one.1001.0000.exr"}), "/t/one.1001.0000.exr")
        self.assertEqual(M.houdini_path({"path": "/t/bc.%04d.png", "first": 1001}), "/t/bc.<UDIM>.png")
        self.assertEqual(M.houdini_path({"path": "/t/bc.%04d.png", "first": 1}), "/t/bc.$F4.png")

    def test_a_chord_and_a_tatami_job_planned(self):
        with mock.patch.object(farm, "POSIX", True):
            chord, tatami = M.plan(texture_job()), M.plan(texture_job(TATAMI, workflow="tatami_pbr"))
        self.assertEqual(chord["name"], "rock_diffuse_chord_v001")
        self.assertEqual(list(chord["maps"]), ["basecolor", "roughness", "metalness", "normal", "height"])
        self.assertTrue(chord["maps"]["normal"]["path"].endswith("_nrm02.<UDIM>.0000.exr"))
        self.assertEqual(list(tatami["maps"]), ["basecolor", "roughness", "normal", "height", "ao"])
        self.assertEqual(chord["skipped"], [])

    def test_a_second_map_of_a_role_and_an_unknown_one_are_left_out(self):
        with mock.patch.object(farm, "POSIX", True):
            p = M.plan(texture_job(("color01", "color02", "mask01")))
        self.assertEqual(list(p["maps"]), ["basecolor"])
        self.assertEqual([(i["name"], why) for i, why in p["skipped"]],
                         [("color02", "the material reads color01 as its basecolor"),
                          ("mask01", "no input of the material takes it")])

    def test_only_a_finished_texture_job_has_maps(self):
        self.assertTrue(M.has_maps(texture_job()))
        self.assertFalse(M.has_maps({"status": "done", "outputs": {"frame_pattern": "/o/x.%04d.exr"}}))
        self.assertEqual(M.plan({**texture_job(), "status": "running"})["maps"], {})


class MaterialHost(unittest.TestCase):
    def host(self, builder=True, builder_works=True, style="h21"):
        hou = fake_hou()
        mods = {"hou": hou}
        if builder:
            mods["voptoolutils"] = fake_voptoolutils(hou, builder_works, style)
        patchers = [mock.patch.dict(sys.modules, mods), mock.patch.object(farm, "POSIX", True)]
        if not builder:
            patchers.append(mock.patch.dict(sys.modules, {"voptoolutils": None}))
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return hou

    def surface_inputs(self, surface):
        return {name: (n.type().name(), n.parm("file").value if n.parm("file") else n.name())
                for name, n in surface.named.items()}

    def test_with_no_network_editor_a_builder_in_mat_wired_as_karma_reads_it(self):
        hou = self.host()
        job = texture_job()
        got = M.make(job)
        builder = got["node"]
        self.assertEqual(builder.path(), "/mat/rock_diffuse_chord_v001")
        self.assertTrue(got["made"] and builder.selected)
        surface = builder.node("mtlxstandard_surface")
        wired = self.surface_inputs(surface)
        self.assertEqual(sorted(wired), ["base_color", "metalness", "normal", "specular_roughness"])
        self.assertTrue(wired["base_color"][1].endswith("_color01.<UDIM>.0000.exr"))
        self.assertEqual(wired["normal"][0], "mtlxnormalmap")
        normal_image = builder.node("normalmap").named["in"]
        self.assertEqual(normal_image.parm("signature").value, "vector3")
        self.assertEqual(normal_image.parm("filecolorspace").value, "Raw")
        self.assertEqual(builder.node("basecolor").parm("filecolorspace").value, "")     # scene_linear: as read
        self.assertEqual(builder.node("roughness").parm("signature").value, "default")  # a float
        # The height map drives the builder's own Displacement node, which feeds the material's output
        # (Peter, 17 December: it went to a second Displacement node that nothing read).
        disp = builder.node("mtlxdisplacement")
        self.assertIs(disp.named["displacement"], builder.node("height"))
        self.assertIs(builder.node("Material_Outputs_and_AOVs").named["displacement"], disp)
        self.assertEqual([n.type().name() for n in builder.children()].count("mtlxdisplacement"), 1)
        self.assertEqual(M.material_text(job, got),
                         "ab12: made /mat/rock_diffuse_chord_v001, with basecolor, roughness, metalness, normal and "
                         "height. The height map drives displacement at the Displacement node's scale: check it for "
                         "the asset.")
        again = M.make(job)                                                   # already there: selected, not made again
        self.assertIs(again["node"], builder)
        self.assertFalse(again["made"])
        self.assertEqual(len(hou.node("/mat").children()), 1)
        self.assertEqual(M.material_text(job, again),
                         "ab12: /mat/rock_diffuse_chord_v001 already reads these maps, selected it.")

    def test_a_triplanar_material_projects_every_map_through_one_texture_scale(self):
        hou = self.host()
        job = texture_job()
        got = M.make(job, "here triplanar")
        builder = got["node"]
        self.assertEqual(builder.path(), "/mat/rock_diffuse_chord_v001_triplanar")
        scale = builder.node("texture_scale")
        self.assertEqual((scale.parm("signature").value, scale.parm("in2").value), ("vector3FA", 1.0))
        self.assertEqual(scale.named["in1"].parm("space").value, "object")
        surface = builder.node("mtlxstandard_surface")
        color = surface.named["base_color"]
        self.assertEqual(color.type().name(), "mtlxtriplanarprojection")
        first_tile = ("/rdo/shows/bri3/assets/rock/rock_diffuse.chord_v001/"
                      "acescg_map1_noTile_defState_color01.1001.0000.exr")
        self.assertEqual({color.parm(f).value for f in ("filex", "filey", "filez")}, {first_tile})
        self.assertIs(color.named["position"], scale)
        self.assertIs(surface.named["specular_roughness"].named["position"], scale)
        # The normal is bumped from the projected height, which also drives displacement; nrm02 is left out.
        bump = surface.named["normal"]
        self.assertEqual(bump.type().name(), "mtlxbump")
        self.assertIs(bump.named["height"], builder.node("height"))
        self.assertIs(builder.node("mtlxdisplacement").named["displacement"], builder.node("height"))
        self.assertIsNone(builder.node("normal"))
        text = M.material_text(job, got)
        self.assertIn("with basecolor, roughness, metalness and height.", text)
        self.assertIn("Its normal is bumped from the height map. Scale the textures on the texture_scale node.", text)
        self.assertIn("A triplanar projection has no UDIM tiles: it reads the first.", text)
        self.assertIn("nrm02 (a triplanar material bumps its normal from the height map)", text)
        # Beside the UV material, not mistaken for it, and not made twice.
        uv = M.make(job)["node"]
        self.assertEqual(uv.path(), "/mat/rock_diffuse_chord_v001")
        self.assertIs(M.make(job, "here triplanar")["node"], builder)
        self.assertEqual(len(hou.node("/mat").children()), 2)

    def test_a_triplanar_material_with_no_height_reads_its_normal_map_and_in_the_stage(self):
        hou = self.host()
        job = texture_job(("color01", "nrm02"), tiles=False)
        got = M.make(job, "stage triplanar")
        lib = got["node"]
        self.assertEqual(lib.path(), "/stage/rock_diffuse_chord_v001_triplanar")
        builder = lib.node("rock_diffuse_chord_v001_triplanar")
        normal = builder.node("mtlxstandard_surface").named["normal"]
        self.assertEqual(normal.type().name(), "mtlxnormalmap")
        self.assertEqual(normal.named["in"].type().name(), "mtlxtriplanarprojection")
        text = M.material_text(job, got)
        self.assertNotIn("bumped", text)
        self.assertNotIn("UDIM", text)                                        # one file: nothing said

    def test_an_arnold_material_by_uv(self):
        hou = self.host()
        job = texture_job()
        got = M.make(job, "arnold here")
        builder = got["node"]
        self.assertEqual((builder.path(), builder.type().name()),
                         ("/mat/rock_diffuse_chord_v001_arnold", "arnold_materialbuilder"))
        out = builder.node("OUT_material")
        surface = out.named["surface"]
        self.assertEqual(surface.name(), "standard_surface1")              # HtoA's own, not a second one
        self.assertTrue(surface.named["base_color"].parm("filename").value.endswith("_color01.<udim>.0000.exr"))
        self.assertEqual(surface.named["base_color"].parm("color_space").value, "auto")
        self.assertEqual(surface.named["specular_roughness"].parm("color_space").value, "Raw")
        self.assertIs(surface.named["metalness"], builder.node("metalness"))
        self.assertEqual(surface.named["normal"].type().name(), "arnold::normal_map")
        self.assertIs(surface.named["normal"].named["input"], builder.node("normal"))
        self.assertIs(out.named["displacement"], builder.node("height"))
        text = M.material_text(job, got)
        self.assertIn("with basecolor, roughness, metalness, normal and height.", text)
        self.assertIn("set its height on the object (Arnold's disp_height)", text)
        self.assertIs(M.make(job, "arnold here")["node"], builder)          # not twice
        self.assertEqual(M.make(job)["node"].path(), "/mat/rock_diffuse_chord_v001")   # Karma's beside it

    def test_an_arnold_triplanar_material_in_the_stage(self):
        hou = self.host()
        job = texture_job(TATAMI, workflow="tatami_pbr")
        got = M.make(job, "arnold stage triplanar")
        lib = got["node"]
        self.assertEqual(lib.path(), "/stage/rock_diffuse_chord_v001_arnold_triplanar")
        builder = lib.node("rock_diffuse_chord_v001_arnold_triplanar")
        surface = builder.node("OUT_material").named["surface"]
        color = surface.named["base_color"]
        self.assertEqual((color.name(), color.type().name()), ("basecolor_triplanar", "arnold::triplanar"))
        self.assertEqual(color.parm("coord_space").value, "object")
        self.assertTrue(color.named["input"].parm("filename").value.endswith("_color01.1001.0000.exr"))
        rough = surface.named["specular_roughness"]
        self.assertEqual([p.expression for p in rough.parmTuple("scale")],
                         [f'ch("../basecolor_triplanar/scale{a}")' for a in "xyz"])
        self.assertIsNone(color.parmTuple("scale")[0].expression)           # the one to edit
        self.assertEqual(surface.named["normal"].type().name(), "arnold::bump2d")
        self.assertIs(surface.named["normal"].named["bump_map"], builder.node("height_triplanar"))
        self.assertIs(builder.node("OUT_material").named["displacement"], builder.node("height_triplanar"))
        text = M.material_text(job, got)
        self.assertIn("Scale the textures on basecolor_triplanar's Scale (the other triplanars follow it).", text)
        self.assertIn("nrm02 (a triplanar material bumps its normal from the height map)", text)

    def test_without_arnold_it_says_so_and_leaves_nothing(self):
        hou = self.host()
        hou.missing = {"arnold_materialbuilder"}
        got = M.make(texture_job(), "arnold here")
        self.assertIn("is Arnold, HtoA, loaded in this Houdini?", got["why"])
        self.assertEqual(hou.node("/mat").children(), [])

    def test_an_older_builder_of_connectors_gets_a_displacement_node_wired_to_its_output(self):
        hou = self.host(style="connectors")
        builder = M.make(texture_job())["node"]
        disp = builder.node("mtlxdisplacement")
        self.assertIs(disp.named["displacement"], builder.node("height"))
        self.assertIs(builder.node("displacement_output").ins[0], disp)

    def test_in_a_material_network_the_artist_is_in_and_from_inside_a_builder(self):
        hou = self.host()
        matnet = hou.node("/obj").createNode("geo", "rock").createNode("mat", "matnet1")
        inner = matnet.createNode("subnet", "lookdev")
        hou.tabs = [Tab(hou, hou.node("/obj"), current=False), Tab(hou, inner)]
        got = M.make(texture_job(TATAMI, workflow="tatami_pbr"))
        self.assertEqual(got["node"].path(), "/obj/rock/matnet1/rock_diffuse_chord_v001")
        self.assertIsNotNone(got["node"].node("ao"))
        self.assertIn("The AO map is read but not connected", M.material_text(texture_job(TATAMI), got))

    def test_from_obj_it_goes_to_mat(self):
        hou = self.host()
        hou.tabs = [Tab(hou, hou.node("/obj"))]
        self.assertEqual(M.make(texture_job())["node"].path(), "/mat/rock_diffuse_chord_v001")

    def test_in_the_stage_after_the_display_node(self):
        hou = self.host()
        last = hou.node("/stage").createNode("sublayer", "rock_asset")
        last.shown = True
        hou.tabs = [Tab(hou, hou.node("/obj"))]
        job = texture_job()
        got = M.make(job, "stage")
        lib = got["node"]
        self.assertEqual((lib.path(), lib.type().name()), ("/stage/rock_diffuse_chord_v001", "materiallibrary"))
        self.assertIs(lib.ins[0], last)
        self.assertTrue(lib.shown and not last.shown)
        self.assertIsNotNone(lib.node("rock_diffuse_chord_v001/mtlxstandard_surface"))
        self.assertIn("It is on the stage after rock_asset: assign it with an Assign Material LOP.",
                      M.material_text(job, got))
        self.assertFalse(M.make(job, "stage")["made"])                        # not twice
        self.assertEqual(len(hou.node("/stage").children()), 2)

    def test_in_the_stage_beside_a_chain_that_goes_on_it_is_left_unwired(self):
        hou = self.host()
        a, b = (hou.node("/stage").createNode("sublayer", n) for n in ("a", "b"))
        b.setInput(0, a)
        a.shown = True                                                        # the artist views mid-chain
        got = M.make(texture_job(), "stage")
        self.assertEqual(got["node"].ins, {})
        self.assertTrue(a.shown)
        self.assertIn("It is not wired into the stage", M.material_text(texture_job(), got))

    def test_in_a_lop_network_this_network_is_a_material_library(self):
        hou = self.host()
        lopnet = hou.node("/obj").createNode("lopnet", "lops")
        hou.tabs = [Tab(hou, lopnet)]
        got = M.make(texture_job())
        self.assertEqual((got["node"].path(), got["node"].type().name()),
                         ("/obj/lops/rock_diffuse_chord_v001", "materiallibrary"))

    def test_without_a_material_builder_a_standard_surface_on_its_own(self):
        for kw in ({"builder": False}, {"builder_works": False}):
            with self.subTest(**kw):
                hou = self.host(**kw)
                got = M.make(texture_job())
                surface = got["node"]
                self.assertEqual((surface.path(), surface.type().name()),
                                 ("/mat/rock_diffuse_chord_v001", "mtlxstandard_surface"))
                self.assertTrue(self.surface_inputs(surface)["base_color"][1].endswith("<UDIM>.0000.exr"))
                self.assertIsNotNone(hou.node("/mat/rock_diffuse_chord_v001_basecolor"))
                disp = hou.node("/mat/rock_diffuse_chord_v001_displacement")    # nothing to wire it to
                self.assertEqual(disp.outputs(), [])
                self.assertIn("isn't connected: there is no displacement output", M.material_text(texture_job(), got))
                self.assertIs(M.make(texture_job())["node"], surface)             # found again by its images

    def test_what_houdini_refuses_is_said_and_nothing_is_left_half_made(self):
        hou = self.host()
        hou.refused_inputs = {"metalness"}
        got = M.make(texture_job())
        self.assertIsNone(got["node"])
        self.assertEqual(hou.node("/mat").children(), [])
        self.assertEqual(M.material_text(texture_job(), got),
                         "ab12: no material was made. Houdini couldn't wire the maps: no input named metalness.")
        hou.refused_inputs, hou.missing = set(), {"materiallibrary"}
        got = M.make(texture_job(), "stage")
        self.assertTrue(got["why"].startswith("Houdini couldn't make a Material Library in /stage"))

    def test_a_job_with_no_maps_or_not_finished(self):
        self.host()
        frames = {"short_id": "cd34", "status": "done", "outputs": {"frame_pattern": "/o/x.%04d.exr"}}
        got = M.make(frames)
        self.assertEqual(M.material_text(frames, got), "cd34: no material was made. The job wrote no maps a "
                         "material takes: Import outputs brings them in as File COPs.")
        running = {**texture_job(), "status": "running"}
        self.assertEqual(M.material_text(running, M.make(running)), "Job ab12 has no finished maps (running).")

    def test_the_houdini_adapter_offers_it_to_the_panel(self):
        self.host()
        h = importlib.import_module("comfyfarm_houdini")
        # The job menu's submenus (Peter, 17 December): Import material > engine > Triplanar or UV > where.
        self.assertEqual(list(h.MATERIAL_ACTIONS), [
            ("karma here triplanar", "Import material/Karma/Triplanar/This network"),
            ("karma stage triplanar", "Import material/Karma/Triplanar/Solaris Stage"),
            ("karma here", "Import material/Karma/UV/This network"),
            ("karma stage", "Import material/Karma/UV/Solaris Stage"),
            ("arnold here triplanar", "Import material/Arnold/Triplanar/This network"),
            ("arnold stage triplanar", "Import material/Arnold/Triplanar/Solaris Stage"),
            ("arnold here", "Import material/Arnold/UV/This network"),
            ("arnold stage", "Import material/Arnold/UV/Solaris Stage")])
        for name in ("has_maps", "make_material", "material_text"):
            self.assertTrue(callable(getattr(h, name)), name)
        menu = (REPO / "client/houdini/MainMenuCommon.xml").read_text()
        self.assertIn("comfyfarm_houdini.material_job()", menu)


if __name__ == "__main__":
    unittest.main()
