"""A material from a finished texture job (CHORD, Tatami): its maps wired into a MaterialX
material for Karma, in the network the artist is in or in the Solaris stage (decision 0340).

Import outputs gives each map a File COP; this is the step after it, for a look artist who
wants the maps on a surface. The material is a Karma Material Builder (MaterialX Standard
Surface inside) when this Houdini can make one, else a Standard Surface node on its own:

  basecolor (color01)  -> base_color             roughness (spcr01) -> specular_roughness
  normal (nrm02)       -> a Normal Map -> normal  metalness (metal01) -> metalness
  height (bmp02)       -> the builder's Displacement node, wired to its displacement output (at
                          the node's own scale); beside a bare Standard Surface, a Displacement node
                          that isn't connected, as there is no output to wire it to
  ao (ao01)            -> an image node, not connected: Standard Surface has no input for it

UDIM tiles are read with <UDIM>, an animated texture with $F4. The maps are linear EXRs (the
colour map in scene_linear, the others data), so the data maps are read Raw.

A triplanar material (decision 0344) reads each map with a MaterialX Triplanar Projection instead
of an image node, projected along X, Y and Z in object space, so it needs no UVs. The positions it
projects come through one Multiply node, the texture's scale, shared by every map. A triplanar
projection has no tiles, so it reads the first UDIM tile. A tangent-space normal map doesn't follow
a projection, so where there is a height map the normal comes from it through a Bump node and the
normal map is left out; with no height map the normal map goes through a Normal Map node as for
UVs, which is only close.

An Arnold material (HtoA, decision 0348) is the same maps in an Arnold Material Builder: an
Arnold Standard Surface, an Arnold Image a map (UDIM tiles as <udim>), the normal through an Arnold
Normal Map, the height straight into the material's displacement (its height is the object's,
Arnold's disp_height), and for a triplanar one an Arnold Triplanar after each image, every one's
scale following the first's, and the normal bumped from the height (Bump 2D).

Layout of this file:
  the core     the plan: which map is which, its path as Houdini reads it, the material's name,
               and the words for the panel (unit-tested, no Houdini)
  the host     making the nodes (needs Houdini)
"""

from __future__ import annotations

import os
import re

import comfyfarm_client as farm

# The panel's job menu (comfyfarm_panel.load_host): what to make and where, as its place in the
# menu, a submenu a '/' (Peter, 17 December: Import material > render engine > Triplanar or UV >
# where). The key's words: the engine (karma when none), triplanar or not, here or stage.
ENGINES = (("karma", "Karma"), ("arnold", "Arnold"))
ACTIONS = tuple((f"{engine} {place}{' triplanar' if tri else ''}", f"Import material/{label}/{kind}/{where}")
                for engine, label in ENGINES
                for tri, kind in ((True, "Triplanar"), (False, "UV"))
                for place, where in (("here", "This network"), ("stage", "Solaris Stage")))
STAGE = "/stage"
MATERIALS = "/mat"

# A map's role from its TEX channel's letters (color01, nrm02 ...) or a map's own name.
CHANNELS = {"color": "basecolor", "diff": "basecolor", "nrm": "normal", "bmp": "height", "dsp": "height",
            "spcr": "roughness", "rgh": "roughness", "metal": "metalness", "ao": "ao"}
NAMES = {"basecolor": "basecolor", "base_color": "basecolor", "albedo": "basecolor", "diffuse": "basecolor",
         "normal": "normal", "height": "height", "bump": "height", "displacement": "height",
         "roughness": "roughness", "metalness": "metalness", "metallic": "metalness", "ao": "ao",
         "occlusion": "ao"}
ORDER = ("basecolor", "roughness", "metalness", "normal", "height", "ao")
# What each role's image node reads as (its signature) and where it goes on the Standard Surface.
SIGNATURE = {"basecolor": "color3", "normal": "vector3"}          # the rest are floats
SURFACE_INPUT = {"basecolor": "base_color", "roughness": "specular_roughness", "metalness": "metalness",
                 "normal": "normal"}


# ============================================================== the core (no Houdini)
def role_of(channel: str) -> str | None:
    """'color01' -> 'basecolor', 'nrm02' -> 'normal', 'normal' -> 'normal'; None: not a map a
    material takes."""
    name = (channel or "").lower()
    if name in NAMES:
        return NAMES[name]
    m = re.match(r"([a-z]+)\d+", name)
    return CHANNELS.get(m.group(1)) if m else None


def numbered_by(item: dict) -> str | None:
    """What the number in a map's pattern is: 'udim', 'frame', or None for one file. The TEX
    names end .<UDIM>.<frame>.exr, so which of the two is the pattern's says it; a name of
    another kind is read as UDIM tiles when its numbers are UDIMs (1001 to 1999)."""
    base = os.path.basename(item["path"])
    if not re.search(r"%0?\d*d", base):
        return None
    if re.search(r"%0?\d*d\.\d+\.[^.]+$", base):
        return "udim"
    if re.search(r"\.\d+\.%0?\d*d\.[^.]+$", base):
        return "frame"
    first = item.get("first") or 0
    return "udim" if 1001 <= first <= 1999 else "frame"


def houdini_path(item: dict) -> str:
    """A map's files as a MaterialX image node reads them: <UDIM> for tiles, $F4 for frames."""
    path, by = item["path"], numbered_by(item)
    if by == "udim":
        return re.sub(r"%0?\d*d", "<UDIM>", path)
    if by == "frame":
        return re.sub(r"%0?(\d*)d", lambda m: f"$F{int(m.group(1))}" if m.group(1) else "$F", path)
    return path


def material_name(job: dict, items: list) -> str:
    """The material's node name: the maps' folder (<source>.chord_v001 -> source_chord_v001),
    else the job's short id."""
    folder = os.path.basename(os.path.dirname(items[0]["path"])) if items else ""
    return re.sub(r"\W", "_", folder or f"job_{job.get('short_id', '')}").strip("_") or "material"


def triplanar_path(item: dict) -> str:
    """A map's files as a triplanar projection reads them: it has no UVs, so no tiles: the first
    UDIM tile, or the frames as for UVs."""
    path = houdini_path(item)
    return path.replace("<UDIM>", str(item.get("first") or 1001))


def plan(job: dict, triplanar: bool = False, engine: str = "karma") -> dict:
    """What a material from this job holds: {name, triplanar, maps: {role: {path, channel, item}},
    skipped: [(item, why)]}. Only a finished job's maps count; a second map of a role is left out.
    A triplanar material is named <name>_triplanar, reads the first UDIM tile, and leaves the normal
    map out when there is a height map (the normal is bumped from it). An Arnold one is named
    <name>_arnold[_triplanar] and reads UDIM tiles as Arnold does, <udim>."""
    if job.get("status") != "done":
        return {"name": "", "maps": {}, "skipped": [], "triplanar": triplanar, "engine": engine}
    items = [i for i in farm.outputs_of(job) if i["kind"] == "map"]
    maps, skipped = {}, []
    for item in items:
        role = role_of(item["name"])
        if role is None:
            skipped.append((item, "no input of the material takes it"))
        elif role in maps:
            skipped.append((item, f"the material reads {maps[role]['channel']} as its {role}"))
        else:
            path = triplanar_path(item) if triplanar else houdini_path(item)
            if engine == "arnold":
                path = path.replace("<UDIM>", "<udim>")
            maps[role] = {"path": path, "channel": item["name"], "item": item}
    if triplanar and "normal" in maps and "height" in maps:
        skipped.append((maps.pop("normal")["item"], "a triplanar material bumps its normal from the height map"))
    ordered = {r: maps[r] for r in ORDER if r in maps}
    name = material_name(job, items) + ("_arnold" if engine == "arnold" else "") + ("_triplanar" if triplanar else "")
    return {"name": name, "maps": ordered, "skipped": skipped, "triplanar": triplanar, "engine": engine,
            "tiles": triplanar and any(numbered_by(m["item"]) == "udim" for m in ordered.values())}


def has_maps(job: dict) -> bool:
    """The job wrote texture maps: the panel offers a material for it."""
    return bool((job.get("outputs") or {}).get("maps"))


def material_text(job: dict, result: dict) -> str:
    """What making a material did, for the panel's message line and the menu's dialog."""
    short = job.get("short_id")
    if job.get("status") != "done":
        return f"Job {short} has no finished maps ({job.get('status')})."
    if result.get("why"):
        return f"{short}: no material was made. {result['why']}"
    node = result.get("node")
    where = node.path() if node is not None else ""
    used = result.get("wired") or []
    text = f"{short}: made {where}" if result.get("made") else f"{short}: {where} already reads these maps, selected it"
    if result.get("made") and used:
        text += ", with " + (used[0] if len(used) == 1 else ", ".join(used[:-1]) + " and " + used[-1])
    text += "."
    if result.get("made") and "height" in used and result.get("engine") == "arnold":
        text += " The height map drives displacement: set its height on the object (Arnold's disp_height)."
    elif result.get("made") and "height" in used:
        text += " The height map drives displacement at the Displacement node's scale: check it for the asset."
    elif result.get("made") and "height" in (result.get("maps") or {}):
        text += " The height map is on a Displacement node that isn't connected: there is no displacement output."
    scale_at = result.get("scale_at") or "the texture_scale node"
    if result.get("made") and result.get("bumped"):
        text += f" Its normal is bumped from the height map. Scale the textures on {scale_at}."
    elif result.get("made") and result.get("triplanar"):
        text += f" Scale the textures on {scale_at}."
    if result.get("made") and result.get("tiles"):
        text += " A triplanar projection has no UDIM tiles: it reads the first."
    if result.get("made") and "ao" in (result.get("maps") or {}):
        text += " The AO map is read but not connected: Standard Surface has no input for it."
    if result.get("made") and result.get("stage") == "after":
        text += f" It is on the stage after {result.get('after')}: assign it with an Assign Material LOP."
    elif result.get("made") and result.get("stage") == "unwired":
        text += " It is not wired into the stage: put it in the chain, then assign it with an Assign Material LOP."
    if result.get("skipped"):
        text += " Left out: " + "; ".join(f"{i['name']} ({why})" for i, why in result["skipped"]) + "."
    return text


# ============================================================== the host (needs Houdini)
def _hou():
    import hou   # only inside Houdini; the core above runs anywhere
    return hou


class _Refused(Exception):
    """Houdini wouldn't make the material; the text is why, for the artist."""


def _network_editor_pwd():
    """The network the artist is looking at: the current Network Editor tab's, else any's."""
    hou = _hou()
    editors = [t for t in hou.ui.paneTabs() if t.type() == hou.paneTabType.NetworkEditor]
    editors.sort(key=lambda t: not t.isCurrentTab())
    return editors[0].pwd() if editors else None


def _home(node):
    """Where a material can go from `node`: ('vop', the network) for /mat, a Material Network or
    a Material Library; ('lop', the network) for a LOP network; None for anything else. From
    inside a material (a builder's subnet) it is the network that holds the material."""
    hou = _hou()
    while node is not None and node.type().category() == hou.vopNodeTypeCategory():
        node = node.parent()
    if node is None:
        return None
    kids = node.childTypeCategory()
    if kids == hou.vopNodeTypeCategory():
        return "vop", node
    if kids == hou.lopNodeTypeCategory():
        return "lop", node
    return None


def _choose(parm, wanted: tuple) -> None:
    """Set a menu parameter to the first of `wanted` its menu has (a Houdini's names differ:
    a float image is 'default' in some, 'float' in others), case aside. None there: left alone."""
    if parm is None:
        return
    try:
        items = list(parm.menuItems())
    except Exception:   # noqa: BLE001 - not a menu
        items = []
    for want in wanted:
        hit = next((i for i in items if i.lower() == want.lower()), None)
        if hit is not None:
            parm.set(hit)
            return


IMAGE = {False: ("mtlximage", ("file",)), True: ("mtlxtriplanarprojection", ("filex", "filey", "filez"))}


def _image(net, name: str, role: str, path: str, triplanar: bool = False, position=None):
    """The node reading a map: a MaterialX Image, or a Triplanar Projection with the same file on
    its three axes and its positions from `position` (the texture's scale)."""
    type_name, files = IMAGE[triplanar]
    node = net.createNode(type_name, name)
    if any(node.parm(f) is None for f in files):
        node.destroy()
        raise _Refused(f"this Houdini's {type_name} node has no {files[0]} parameter")
    for f in files:
        node.parm(f).set(path)
    if position is not None:
        node.setNamedInput("position", position, "out")
    signature = SIGNATURE.get(role)
    _choose(node.parm("signature"), (signature,) if signature else ("default", "float"))
    if role != "basecolor":   # data: no colour conversion
        _choose(node.parm("filecolorspace"), ("Raw", "raw", "Utility - Raw"))
    node.setComment(role)
    node.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    return node


def _output(builder, kind: str):
    """What inside a builder takes its `kind` ('surface', 'displacement') and how to wire into it:
    (node, input name or index). Houdini 21's Karma Material Builder has one Subnet Outputs node
    (Material_Outputs_and_AOVs, inputs surface, displacement, properties); older ones a Subnet
    Connector per output, named by its parmname. (None, None): none."""
    for n in builder.children():
        if n.type().name() == "subnetoutput":
            return n, kind
    for n in builder.children():
        parm = n.parm("parmname") if n.type().name() == "subnetconnector" else None
        if parm is not None and parm.eval() == kind:
            return n, 0
    return None, None


def _wire(node, into, src) -> None:
    """src's output into `node` at an input named or numbered by `into`."""
    if isinstance(into, str):
        node.setNamedInput(into, src, "out")
    else:
        node.setInput(into, src)


def _builder(net, name: str):
    """A Karma Material Builder named `name` in `net` and the Standard Surface inside it, made as
    the Tab menu makes one (voptoolutils). (builder, surface); (None, None) when this Houdini
    can't make one here, and the material is a Standard Surface on its own instead."""
    try:
        import voptoolutils
        made = voptoolutils._setupMtlXBuilderSubnet(destination_node=net, name=name,
                                                    mask=voptoolutils.KARMAMTLX_TAB_MASK,
                                                    folder_label="Karma Material Builder")
    except Exception:   # noqa: BLE001 - an older or newer Houdini without it, or one that refuses
        return None, None
    builder = made if hasattr(made, "createNode") else net.node(name)
    if builder is None:
        return None, None
    surface = next((n for n in builder.children() if n.type().name() == "mtlxstandard_surface"), None)
    if surface is None:
        surface = builder.createNode("mtlxstandard_surface", "mtlxstandard_surface")
        out, into = _output(builder, "surface")
        if out is not None:
            _wire(out, into, surface)
    return builder, surface


def _displacement(builder):
    """The builder's Displacement node, wired to its displacement output: the one the Tab menu made
    (Peter's Houdini 21, 17 December: mtlxdisplacement into Material_Outputs_and_AOVs), else a new
    one wired there. None: the builder has no displacement output to wire one to."""
    out, into = _output(builder, "displacement")
    if out is None:
        return None
    disp = next((n for n in builder.children() if n.type().name() == "mtlxdisplacement"), None)
    if disp is None:
        disp = builder.createNode("mtlxdisplacement", "mtlxdisplacement")
        _wire(out, into, disp)
    return disp


ARNOLD_IMAGE = ("arnold::image", ("filename",))


def _reading(net, paths: list, name: str = "", triplanar: bool = False, engine: str = "karma"):
    """The material in `net` with an image node (a triplanar projection, for a triplanar one)
    reading one of `paths`: the builder holding it, or, for an image node beside its Standard
    Surface, that surface (named `name`) when it's there. Arnold's UV and triplanar materials both
    read with Arnold Images, so an Arnold one is only the builder named `name`."""
    type_name, files = ARNOLD_IMAGE if engine == "arnold" else IMAGE[triplanar]
    tops = [net.node(name)] if engine == "arnold" and name else net.children()
    for top in [t for t in tops if t is not None]:
        for n in [top] + list(top.children()):
            parm = n.parm(files[0]) if n.type().name() == type_name else None
            if parm is not None and parm.unexpandedString() in paths:
                return (net.node(name) or top) if n is top and name else top
    return None


def _build(net, p: dict, job: dict):
    """The material in the VOP network `net`: (its node, whether it was made, roles wired, bumped)."""
    if p["engine"] == "arnold":
        return _build_arnold(net, p, job)
    paths = [m["path"] for m in p["maps"].values()]
    found = _reading(net, paths, p["name"], p["triplanar"])
    if found is not None:
        return found, False, [], False
    builder, surface = _builder(net, p["name"])
    inside = builder if builder is not None else net
    if surface is None:
        try:
            surface = net.createNode("mtlxstandard_surface", p["name"])
        except Exception as e:   # noqa: BLE001
            raise _Refused(f"Houdini couldn't make a MaterialX Standard Surface in {net.path()}: "
                           f"{farm.error_text(e)}") from None
    material = builder if builder is not None else surface
    prefix = "" if builder is not None else p["name"] + "_"
    wired, bumped = [], False
    try:
        position = _texture_scale(inside, prefix) if p["triplanar"] else None
        for role, m in p["maps"].items():
            image = _image(inside, f"{prefix}{role}", role, m["path"], p["triplanar"], position)
            if role == "height" and p["triplanar"]:     # the normal: bumped from the height, as projected
                bumped = _bump(inside, prefix, image, surface)
            if role == "normal":
                normal = inside.createNode("mtlxnormalmap", f"{prefix}normalmap")
                normal.setNamedInput("in", image, "out")
                surface.setNamedInput("normal", normal, "out")
            elif role == "height":
                disp = _displacement(builder) if builder is not None else None
                if disp is None:     # a bare Standard Surface: no output to wire displacement to
                    disp = inside.createNode("mtlxdisplacement", f"{prefix}displacement")
                    disp.setNamedInput("displacement", image, "out")
                    disp.setComment("not connected: a Standard Surface on its own has no displacement output")
                    disp.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
                    continue
                disp.setNamedInput("displacement", image, "out")
            elif role == "ao":
                continue
            else:
                surface.setNamedInput(SURFACE_INPUT[role], image, "out")
            wired.append(role)
    except _Refused:
        material.destroy()
        raise
    except Exception as e:   # noqa: BLE001 - leave nothing half made
        material.destroy()
        raise _Refused(f"Houdini couldn't wire the maps: {farm.error_text(e)}") from None
    label = f"comfyfarm {job.get('short_id')}\n{job.get('workflow', '')}"
    material.setComment(label)
    material.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    if builder is not None:
        builder.layoutChildren()
    else:
        net.layoutChildren(items=[material] + [n for n in net.children() if n.name().startswith(prefix)])
    material.moveToGoodPosition()
    return material, True, wired, bumped


def _texture_scale(net, prefix: str):
    """The positions a triplanar material projects: object space through one Multiply, the
    texture's scale (1: a texture a scene unit; 2: two), which every map's projection reads."""
    pos = net.createNode("mtlxposition", f"{prefix}position")
    _choose(pos.parm("space"), ("object",))
    scale = net.createNode("mtlxmultiply", f"{prefix}texture_scale")
    _choose(scale.parm("signature"), ("vector3FA", "vector3"))
    scale.setNamedInput("in1", pos, "out")
    if scale.parm("in2") is not None:
        scale.parm("in2").set(1.0)
    elif scale.parmTuple("in2") is not None:
        scale.parmTuple("in2").set((1.0, 1.0, 1.0))
    scale.setComment("texture scale: raise in2 to tile the textures smaller")
    scale.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    return scale


def _bump(net, prefix: str, height, surface) -> bool:
    """A triplanar material's normal, bumped from its projected height (a tangent-space normal map
    doesn't follow a projection). False: this Houdini has no Bump node here."""
    try:
        bump = net.createNode("mtlxbump", f"{prefix}bump")
    except Exception:   # noqa: BLE001 - no MaterialX Bump in this Houdini: the surface keeps its normal
        return False
    bump.setNamedInput("height", height, "out")
    surface.setNamedInput("normal", bump, "out")
    return True


def _arnold_output(builder):
    """The Arnold Material Builder's output: its OUT_material (an Arnold Material, inputs surface and
    displacement), made when the builder came without one. (node, surface input, displacement input)."""
    for n in builder.children():
        if n.type().name() == "arnold_material":
            return n, "surface", "displacement"
    for n in builder.children():
        if n.type().name() == "suboutput":      # an older HtoA's builder
            return n, 0, 1
    return builder.createNode("arnold_material", "OUT_material"), "surface", "displacement"


def _build_arnold(net, p: dict, job: dict):
    """An Arnold material (HtoA) in the VOP network `net`: an Arnold Material Builder holding an
    Arnold Standard Surface and an Arnold Image a map; for a triplanar one, an Arnold Triplanar after
    each image, all scaled as the first. (its node, made, roles wired, bumped)."""
    paths = [m["path"] for m in p["maps"].values()]
    found = _reading(net, paths, p["name"], p["triplanar"], "arnold")
    if found is not None:
        return found, False, [], False
    try:
        builder = net.createNode("arnold_materialbuilder", p["name"])
    except Exception as e:   # noqa: BLE001 - no HtoA here
        raise _Refused(f"Houdini couldn't make an Arnold Material Builder in {net.path()} (is Arnold, HtoA, "
                       f"loaded in this Houdini?): {farm.error_text(e)}") from None
    wired, bumped, first = [], False, None
    try:
        out, surface_in, disp_in = _arnold_output(builder)
        surface = next((n for n in builder.children() if n.type().name() == "arnold::standard_surface"), None)
        if surface is None:
            surface = builder.createNode("arnold::standard_surface", "standard_surface")
        _wire_arnold(out, surface_in, surface)
        for role, m in p["maps"].items():
            image = builder.createNode("arnold::image", role)
            if image.parm("filename") is None:
                raise _Refused("this Houdini's Arnold Image node has no filename parameter")
            image.parm("filename").set(m["path"])
            if role != "basecolor":   # data: no colour conversion
                _choose(image.parm("color_space"), ("Raw", "raw", "Utility - Raw", "linear"))
            image.setComment(role)
            image.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
            source = image
            if p["triplanar"]:
                source = builder.createNode("arnold::triplanar", f"{role}_triplanar")
                source.setNamedInput("input", image, 0)
                _choose(source.parm("coord_space"), ("object",))
                if first is None:
                    first = source
                else:
                    _follow(source, first, "scale")
            if role == "height":
                _wire_arnold(out, disp_in, source)
                if p["triplanar"]:      # the normal: bumped from the projected height
                    bump = builder.createNode("arnold::bump2d", "bump")
                    bump.setNamedInput("bump_map", source, 0)
                    surface.setNamedInput("normal", bump, 0)
                    bumped = True
            elif role == "normal":
                normal = builder.createNode("arnold::normal_map", "normal_map")
                normal.setNamedInput("input", source, 0)
                surface.setNamedInput("normal", normal, 0)
            elif role == "ao":
                continue
            else:
                surface.setNamedInput(SURFACE_INPUT[role], source, 0)
            wired.append(role)
    except _Refused:
        builder.destroy()
        raise
    except Exception as e:   # noqa: BLE001 - leave nothing half made
        builder.destroy()
        raise _Refused(f"Houdini couldn't wire the maps: {farm.error_text(e)}") from None
    if first is not None:
        p["scale_at"] = f"{first.name()}'s Scale (the other triplanars follow it)"
    builder.setComment(f"comfyfarm {job.get('short_id')}\n{job.get('workflow', '')}")
    builder.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    builder.layoutChildren()
    builder.moveToGoodPosition()
    return builder, True, wired, bumped


def _wire_arnold(node, into, src) -> None:
    if isinstance(into, str):
        node.setNamedInput(into, src, 0)
    else:
        node.setInput(into, src, 0)


def _follow(node, leader, name: str) -> None:
    """Each of node's `name` parameters follows leader's (an expression), so one edit scales all."""
    mine, theirs = node.parmTuple(name), leader.parmTuple(name)
    if mine is None or theirs is None:
        return
    for a, b in zip(mine, theirs):
        a.setExpression(f'ch("../{leader.name()}/{b.name()}")')


def _library(lops, p: dict, job: dict):
    """A Material Library LOP in the LOP network `lops` holding the material. When the stage's
    display node ends its chain, the library is put after it and shown, so the material is on
    the stage; else it is left unwired, where the artist puts it."""
    for lib in lops.children():
        named = p["name"] if p["engine"] == "arnold" else ""
        if lib.type().name() == "materiallibrary" and _reading(lib, [m["path"] for m in p["maps"].values()], named,
                                                               p["triplanar"], p["engine"]):
            return lib, False, [], None, False
    try:
        lib = lops.createNode("materiallibrary", p["name"])
    except Exception as e:   # noqa: BLE001
        raise _Refused(f"Houdini couldn't make a Material Library in {lops.path()}: {farm.error_text(e)}") from None
    try:
        _node, _made, wired, bumped = _build(lib, p, job)
    except _Refused:
        lib.destroy()
        raise
    lib.setComment(f"comfyfarm {job.get('short_id')}\n{job.get('workflow', '')}")
    lib.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    shown = getattr(lops, "displayNode", lambda: None)()
    after = None
    if shown is not None and shown != lib and not shown.outputs():
        lib.setInput(0, shown)
        lib.setDisplayFlag(True)
        after = shown.name()
    lib.moveToGoodPosition()
    return lib, True, wired, after, bumped


def make(job: dict, where: str = "here") -> dict:
    """A material from a finished texture job's maps. where='here': in the network the artist is
    in (/mat, a Material Network or a Material Library), a Material Library when that is a LOP
    network, else in /mat; where='stage': a Material Library in the LOP network the artist is in,
    else in /stage. With 'triplanar' ('here triplanar'): the maps projected along X, Y and Z instead
    of read by UV (decision 0344). With 'arnold' ('arnold stage'): an Arnold material instead of
    Karma's MaterialX (decision 0348); 'karma' or no engine: Karma's. Returns {node, made, wired, maps,
    skipped, why, stage, after, triplanar, tiles, bumped, engine, scale_at}: material_text says it."""
    hou = _hou()
    words = where.split()
    triplanar, engine = "triplanar" in words, "arnold" if "arnold" in words else "karma"
    where = "stage" if "stage" in words else "here"
    p = plan(job, triplanar, engine)
    result = {"node": None, "made": False, "wired": [], "maps": p["maps"], "skipped": p["skipped"], "why": "",
              "stage": None, "triplanar": triplanar, "tiles": p.get("tiles"), "bumped": False, "engine": engine}
    if job.get("status") != "done":
        return result
    if not p["maps"]:
        result["why"] = "The job wrote no maps a material takes: Import outputs brings them in as File COPs."
        return result
    try:
        home = _home(_network_editor_pwd())
    except Exception:   # noqa: BLE001 - no UI (hython): the defaults below
        home = None
    try:
        if where == "stage" or (home is not None and home[0] == "lop"):
            lops = home[1] if home is not None and home[0] == "lop" else hou.node(STAGE)
            if lops is None:
                raise _Refused(f"this scene has no {STAGE} to make it in")
            node, made, wired, after, bumped = _library(lops, p, job)
            result.update(stage="after" if after else "unwired", after=after)
        else:
            net = home[1] if home is not None else hou.node(MATERIALS)
            if net is None:
                raise _Refused(f"this scene has no {MATERIALS} to make it in")
            node, made, wired, bumped = _build(net, p, job)
    except _Refused as e:
        result["why"] = str(e)[:1].upper() + str(e)[1:] + "."
        return result
    except Exception as e:   # noqa: BLE001 - the DCC's own errors, of any kind
        result["why"] = f"Houdini refused it: {farm.error_text(e)}."
        return result
    result.update(node=node, made=made, wired=wired, bumped=bumped, scale_at=p.get("scale_at"))
    for n in hou.selectedNodes():
        n.setSelected(False)
    node.setSelected(True)
    return result
