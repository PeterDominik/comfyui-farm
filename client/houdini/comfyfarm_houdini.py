"""Houdini side of the ComfyUI farm: the panel's host adapter and the menu commands.

Install: each artist runs `python3 <share>/client/houdini/install_for_me.py` once, which adds a
Houdini package (comfyfarm.json) putting this folder on HOUDINI_PATH and the shared client on
PYTHONPATH. The farm's address comes from the manager.json in the shared folder, or
$COMFYFARM_URL. An AI Farm menu opens the panel (also a Python Panel tab, "AI Farm").

Artist workflow: the same form as in Nuke. "From selected" takes the selected render ROP's
output (Karma, Mantra, RenderMan, USD Render ...), a Fetch's source ROP, or a File COP, with
the ROP's frame range. On an input that takes geometry, a cache or a camera it exports the
selected SOP, geo object, camera or LOP as a USD beside the scene (comfyfarm_export.py). When a
job is done its outputs are imported (Import outputs): a File
COP reads its frames in /img/comfyfarm, a Sublayer in /stage each USD (a camera, a mesh, a
cache), a File SOP in /obj an OBJ or a PLY; and "Open in RV" plays the frames. A texture job's
maps (CHORD, Tatami) can also become a MaterialX material, in the network the artist is in or in
the Solaris stage (comfyfarm_material.py, decisions 0340, 0343 and 0344).

Layout of this file:
  the core     everything that doesn't need Houdini: frame patterns from two evaluated
               paths, farm inputs, File COP patterns, where each output goes (unit-tested)
  the host     what the panel calls (comfyfarm_panel.load_host), and the menu commands
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import comfyfarm_client as farm
import comfyfarm_material as material

# What the panel calls this DCC's things (the host adapter, comfyfarm_panel.load_host).
LOAD_LABEL = "Import outputs"
AUTO_LOAD_LABEL = "Import the outputs when my jobs finish"
SELECT_TIP = "render ROP's output (or a Fetch's, or a File COP's file)"
# "From selected" on an input that takes geometry, a cache or a camera (decision 0275).
FILE_TIP = ("Export the selected SOP, geo object, camera or LOP as USD, into a comfyfarm folder beside the scene, "
            "and use that file")
DEFAULT_INPUT = "publish"     # an input starts as A placeholder, as on the AI Farm node (decision 0297)

IMAGE_EXTENSIONS = (".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".dpx", ".hdr", ".pic", ".tga", ".bmp")
MOVIE_EXTENSIONS = (".mov", ".mp4", ".m4v", ".mxf")
# Where a node keeps the image it writes or reads, in the order they're tried: Mantra, Karma,
# USD Render, RenderMan, Composite ROP, OpenGL, then File COPs (COP2 and Copernicus).
IMAGE_PARMS = ("vm_picture", "picture", "outputimage", "ri_display_0", "ri_display", "copoutput", "filename1",
               "filename", "file")
FETCH_TYPES = ("fetch",)
COP_NETWORK = "/img/comfyfarm"
# Where a job's geometry goes (decision 0274): USD is Solaris's, as a layer on the stage; the
# formats that are geometry and nothing else go to SOPs, each in a geo object of its own.
STAGE, OBJECTS = "/stage", "/obj"
USD = ("usd", "usda", "usdc")
# A SOP for each of the other formats: (its type, the parameter that holds the file).
SOPS = {"obj": ("file", "file"), "ply": ("file", "file"), "abc": ("file", "file"), "fbx": ("file", "file"),
        "glb": ("gltf", "filename"), "gltf": ("gltf", "filename")}


# ============================================================== the core (no Houdini)
def is_image(path: str | None) -> bool:
    return bool(path) and os.path.splitext(path.split(" ")[0])[1].lower() in IMAGE_EXTENSIONS + MOVIE_EXTENSIONS


def frame_pattern(at_a: str, at_b: str, frame_a: int, frame_b: int) -> str | None:
    """The frame pattern of a path evaluated at two frames: '/r/x.1001.exr' and '/r/x.1002.exr'
    -> '/r/x.%04d.exr'. The same text at both frames is a still (returned as it is). None: the
    two differ in another way than the frame number, so no pattern can be told."""
    if at_a == at_b:
        return at_a
    for m in re.finditer(r"\d+", at_a):
        digits = m.group()
        if int(digits) != frame_a:
            continue
        for number_b in (str(frame_b).zfill(len(digits)), str(frame_b)):
            if at_a[:m.start()] + number_b + at_a[m.end():] == at_b:
                token = f"%0{len(digits)}d" if len(digits) > 1 else "%d"   # 1001 at $F is read as %04d too
                return at_a[:m.start()] + token + at_a[m.end():]
    return None


def farm_input(pattern: str, first: int, last: int, frame: int | None = None) -> str:
    """The farm input for a pattern: 'path first-last', 'path frame' (one-image workflows), the
    path alone for a still or a movie."""
    path = pattern.replace("\\", "/")
    if os.path.splitext(path)[1].lower() in MOVIE_EXTENSIONS or not re.search(r"%0?\d*d", path):
        return path
    if frame is not None:
        return f"{path} {int(frame)}"
    return f"{path} {int(first)}-{int(last)}"


def houdini_pattern(pattern: str) -> str:
    """A farm frame pattern as Houdini reads it: %04d, ####, @@@@ -> $F4; %d, # -> $F."""
    def token(m):
        width = int(m.group(1) or 0) if m.group().startswith("%") else len(m.group())
        return f"$F{width}" if width > 1 else "$F"
    return re.sub(r"%0?(\d*)d|#+|@+", token, pattern)


def rv_pattern(pattern: str) -> str:
    """A frame pattern as RV reads it: %04d -> @@@@ (one @ per digit), %d -> #."""
    return re.sub(r"%0?(\d*)d", lambda m: "@" * int(m.group(1)) if m.group(1) else "#", pattern)


def _key(path: str | None) -> str:
    """Compare paths regardless of slashes and frame token style."""
    path = (path or "").replace("\\", "/").split(" ")[0]
    return re.sub(r"%0?\d*d|#+|@+|\$F\d*|\$\{F\d*\}", "#", path).lower()


def where_it_goes(item: dict) -> tuple[str, str] | None:
    """Where Import outputs puts one of a job's outputs (comfyfarm_client.outputs_of): ('cop',
    'file') for frames, a map or a still; ('lop', 'sublayer') for a USD; ('sop', <its SOP>) for
    the other geometry formats. None: Houdini gets no node for it (a movie, a report)."""
    if item["kind"] in ("frames", "map", "image"):
        return "cop", "file"
    if item["kind"] in ("camera", "mesh", "points", "cache"):
        if item["ext"] in USD:
            return "lop", "sublayer"
        if item["ext"] in SOPS and item["kind"] != "camera":
            return "sop", SOPS[item["ext"]][0]
    return None


def node_name(job: dict, item: dict) -> str:
    """A node's name for one output of a job: job_ab12 for its frames, ab12_basecolor for a
    map, job_ab12_camera for a named output."""
    if item["kind"] == "map":
        name = f"{job['short_id']}_{item['name']}"
    else:
        name = f"job_{job['short_id']}" + (f"_{item['name']}" if item["name"] else "")
    return re.sub(r"\W", "_", name)


# ============================================================== the host (needs Houdini)
def _hou():
    import hou   # only inside Houdini; the core above runs anywhere
    return hou


def _source_rop(node):
    """A Fetch's source ROP (a chain of Fetches is followed), else the node itself."""
    seen = set()
    while node is not None and node.type().name() in FETCH_TYPES and node.path() not in seen:
        seen.add(node.path())
        parm = node.parm("source")
        node = node.node(parm.eval()) if parm is not None and parm.eval() else None
    return node


def _image_parm(node):
    for name in IMAGE_PARMS:
        parm = node.parm(name)
        if parm is not None and is_image(parm.eval()):
            return parm
    return None


def _frame_range(node) -> tuple[int, int]:
    """The ROP's frame range (its current frame when it renders only that), else the playbar's."""
    hou = _hou()
    trange, f = node.parm("trange"), node.parmTuple("f")
    if trange is not None and f is not None:
        if trange.eval() == 0:
            return int(hou.frame()), int(hou.frame())
        first, last = f.eval()[:2]
        return int(first), int(last)
    first, last = hou.playbar.frameRange()
    return int(first), int(last)


def frame_range() -> tuple[int, int]:
    """The playbar's frames: a cache placeholder's Frames start as them, as the AI Farm node's (decision 0291)."""
    first, last = _hou().playbar.frameRange()
    return int(first), int(last)


def node_sequence(node, frame: int | None = None) -> str | None:
    """The farm input for a node: its image's 'path first-last' (Fetches followed to their
    source). With `frame` (workflows that take one image): 'path frame'."""
    rop = _source_rop(node)
    parm = _image_parm(rop) if rop is not None else None
    if parm is None:
        return None
    first, last = _frame_range(rop)
    pattern = frame_pattern(parm.evalAtFrame(first), parm.evalAtFrame(first + 1), first, first + 1)
    if pattern is None:
        return None
    return farm_input(pattern, first, last, frame)


def selected_sequences(one_frame: bool = False) -> list[tuple[str, str]]:
    """(node path, farm input) for each selected node with an image, in selection order.
    `one_frame`: at the current frame, for workflows that take one image."""
    hou = _hou()
    frame = int(hou.frame()) if one_frame else None
    out = []
    for n in hou.selectedNodes():
        value = node_sequence(n, frame)
        if value:
            out.append((n.path(), value))
    return out


def selection_hint(label: str) -> str:
    """Why "From selected" found nothing to use, for the panel's message."""
    names = [n.name() for n in _hou().selectedNodes()]
    if not names:
        return f"Nothing is selected: select the render ROP, Fetch or File COP for {label}, then click From selected."
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return (f"{shown} {'writes' if len(names) == 1 else 'write'} no image the panel knows: select the render ROP, "
            f"Fetch or File COP for {label}, then click From selected.")


def _expand(path: str) -> str:
    """$HIP, $JOB ... expanded, frame tokens kept (as %0Nd)."""
    hou = _hou()
    marked = re.sub(r"\$\{?F(\d*)\}?", lambda m: f"\x00{m.group(1)}\x00", path)
    expanded = hou.text.expandString(marked) if hasattr(hou, "text") else hou.expandString(marked)
    return re.sub(r"\x00(\d*)\x00", lambda m: f"%0{m.group(1)}d" if m.group(1) else "%d", expanded)


def browse_sequence() -> str | None:
    """Houdini's file browser (shows sequences as name.$F4.exr)."""
    hou = _hou()
    value = hou.ui.selectFile(title="AI Farm input (image sequence, image or movie)", collapse_sequences=True,
                              file_type=hou.fileType.Image)
    return _expand(value).replace("\\", "/") if value else None


def browse_folder() -> str | None:
    hou = _hou()
    value = hou.ui.selectFile(title="AI Farm output folder", file_type=hou.fileType.Directory)
    return _expand(value).replace("\\", "/").rstrip("/") if value else None


def browse_file(port: dict) -> str | None:
    """Houdini's file browser for an input that is not an image (a workflow's `type: file`
    param), a cache's files a frame shown as one. Every file is listed: what the input accepts
    is in the title, and the farm says so of a file it doesn't take."""
    hou = _hou()
    label = port.get("label") or port.get("name") or "file"
    accepts = ", ".join(f".{e}" for e in port.get("accepts") or [])
    value = hou.ui.selectFile(title=f"AI Farm input: {label}" + (f" ({accepts})" if accepts else ""),
                              file_type=hou.fileType.Any, collapse_sequences=port.get("file_takes") == "cache")
    return _expand(value).replace("\\", "/") if value else None


def selected_file(port: dict) -> tuple[str, str, str]:
    """"From selected" on an input that takes geometry, a cache or a camera: the selected node
    written as a USD beside the scene (comfyfarm_export, decision 0275). Returns (the node, the
    farm's input, what was written in words). ValueError, saying what to select or do, when
    nothing selected can be exported for it."""
    import comfyfarm_export as X
    label = port.get("label") or port.get("name") or "the input"
    nodes = _hou().selectedNodes()
    if not nodes:
        raise ValueError(f"Nothing is selected: select the SOP, geo object, camera or LOP for {label}, then click "
                         f"From selected.")
    value, what = X.export(nodes[0], port.get("file_takes") or "")
    note = f"Exported {what['node']} to {what['path']}" + (f" ({X.said(what)})" if X.said(what) else "")
    if what.get("left_out"):
        note += f". Left out, not polygons: {what['left_out']}"
    if len(nodes) > 1:
        note += f". {len(nodes)} nodes are selected: used {nodes[0].name()}"
    return nodes[0].path(), value, note + "."


def _cop_network():
    """/img/comfyfarm, the farm's compositing network, made the first time. In /img a COP
    network is the type `img` (a Composite Network): `cop2net` is its name inside other networks,
    and /img refuses it (Peter's import, 7 December)."""
    hou = _hou()
    net = hou.node(COP_NETWORK)
    if net is None:
        try:
            net = hou.node("/img").createNode("img", COP_NETWORK.rsplit("/", 1)[1])
        except Exception as e:   # noqa: BLE001 - hou.OperationFailed and whatever else this Houdini says
            raise _Skip(f"Houdini couldn't make a compositing network in /img for it: {farm.error_text(e)}") from None
    return net


class _Skip(Exception):
    """An output Houdini gets no node for; the text is why, for the artist."""


def _labelled(node, label: str):
    node.setComment(label)
    node.setGenericFlag(_hou().nodeFlag.DisplayComment, True)
    return node


def _reading(nodes, type_name: str, parm_name: str, path: str):
    """The node of this type among `nodes` whose parameter already holds the file, or None."""
    wanted = _key(path)
    for n in nodes:
        parm = n.parm(parm_name)
        if n.type().name() == type_name and parm is not None and _key(parm.unexpandedString()) == wanted:
            return n
    return None


def _made(parent, type_name: str, name: str, parm_name: str, path: str, numbered: bool = False):
    """A new node of this type under `parent` reading the file (`numbered`: a file a frame, its
    pattern written as Houdini reads it). A type this Houdini doesn't have, or one whose
    parameter is named otherwise, is said rather than left half made."""
    try:
        node = parent.createNode(type_name, name)
    except Exception as e:   # noqa: BLE001 - hou.OperationFailed and whatever else this Houdini says
        raise _Skip(f"Houdini couldn't make a {type_name} node for it: {farm.error_text(e)}") from None
    parm = node.parm(parm_name)
    if parm is None:
        node.destroy()
        raise _Skip(f"this Houdini's {type_name} node has no {parm_name} parameter to take the file")
    parm.set(houdini_pattern(path) if numbered else path)
    return node


def _file_cop(job: dict, item: dict, label: str):
    """The File COP reading frames, a map or a still in /img/comfyfarm: the one already there,
    else a new one."""
    net = _cop_network()
    node = _reading(net.children(), "file", "filename1", item["path"])
    if node is not None:
        return node, False
    node = _made(net, "file", node_name(job, item), "filename1", item["path"], numbered=item["first"] is not None)
    return _labelled(node, label), True


def _sublayer(job: dict, item: dict, label: str):
    """A Sublayer LOP in /stage for a USD: a camera, a mesh, a cache or points. It is left
    unwired: where it goes in the stage is the artist's."""
    stage = _hou().node(STAGE)
    if stage is None:
        raise _Skip(f"this scene has no {STAGE} to load a USD in")
    node = _reading(stage.children(), "sublayer", "filepath1", item["path"])
    if node is not None:
        return node, False
    node = _labelled(_made(stage, "sublayer", node_name(job, item), "filepath1", item["path"],
                           numbered=bool(item.get("per_frame"))), label)
    node.moveToGoodPosition()
    return node, True


def _geo_object(job: dict, item: dict, label: str):
    """A geo object in /obj holding the SOP that reads the file (a File SOP for an OBJ or a
    PLY, by its frame pattern for a cache of a file a frame)."""
    type_name, parm_name = SOPS[item["ext"]]
    objects = _hou().node(OBJECTS)
    for geo in objects.children():
        if geo.type().name() == "geo" and _reading(geo.children(), type_name, parm_name, item["path"]) is not None:
            return geo, False
    try:
        geo = objects.createNode("geo", node_name(job, item))
    except Exception as e:   # noqa: BLE001
        raise _Skip(f"Houdini couldn't make a geo object for it: {farm.error_text(e)}") from None
    try:
        sop = _made(geo, type_name, re.sub(r"\W", "_", item["name"] or "file"), parm_name, item["path"],
                    numbered=bool(item.get("per_frame")))
    except _Skip:
        geo.destroy()
        raise
    sop.setDisplayFlag(True)            # the object shows what it reads
    sop.setRenderFlag(True)
    _labelled(geo, label).moveToGoodPosition()
    return geo, True


def import_outputs(job: dict, near: str | None = None) -> dict:
    """Import outputs: the node each of a finished job's files needs (decision 0274). Frames,
    each map of a texture job and a still get a File COP in /img/comfyfarm; a USD (a camera, a
    mesh, a cache, points) a Sublayer in /stage; an OBJ or a PLY a File SOP in a geo object in
    /obj. A node that already reads a file is selected, not made again. `near` isn't used: none
    of these lives beside the ROP the input came from. Returns {nodes, imported: [output],
    skipped: [(output, why)]} (comfyfarm_client.outputs_of's items): comfyfarm_client.import_text
    says it in words."""
    hou = _hou()
    result = {"nodes": [], "imported": [], "skipped": []}
    if job.get("status") != "done":
        return result
    cops = False
    for item in farm.outputs_of(job):
        label = f"comfyfarm {job['short_id']}\n{item['name'] or job.get('workflow', '')}"
        where = where_it_goes(item)
        try:
            if where is None:
                if item["kind"] == "movie":
                    raise _Skip("Houdini has no node here for a movie: copy its path from the job's menu")
                raise _Skip(f"no node reads a .{item['ext']} file" if item["ext"] else "no node reads it")
            make = {"cop": _file_cop, "lop": _sublayer, "sop": _geo_object}[where[0]]
            node, _new = make(job, item, label)
        except _Skip as e:
            result["skipped"].append((item, str(e)))
            continue
        except Exception as e:   # noqa: BLE001 - one node Houdini refuses must not stop the job's others
            result["skipped"].append((item, f"Houdini couldn't make its node: {farm.error_text(e)}"))
            continue
        cops = cops or where[0] == "cop"
        result["nodes"].append(node)
        result["imported"].append(item)
    if cops:
        _cop_network().layoutChildren()     # the farm's own network: the others are the artist's
    if result["nodes"]:
        for n in hou.selectedNodes():
            n.setSelected(False)
        for n in result["nodes"]:
            n.setSelected(True)
    return result


def open_in_rv(job: dict) -> str | None:
    """Play a finished job in RV: through the studio's File COP helper when it's there, else `rv`
    on the PATH. Returns why it couldn't, or None."""
    pattern = farm.output_pattern(job)
    if job.get("status") != "done" or not pattern:
        return f"Job {job.get('short_id')} has no finished frames."
    try:
        from rdo_houdini.nodeDefaults.nodes import FileCop2   # the pipeline's "Open in RV" (dispatch_nuke_rdo)
        frames = next((i for i in farm.outputs_of(job) if i["kind"] in ("frames", "map")), None)
        if frames is not None:
            node, _new = _file_cop(job, frames, f"comfyfarm {job['short_id']}\n{job.get('workflow', '')}")
            FileCop2(node).openFileInRV()
            return None
    except (ImportError, _Skip):            # no studio helper, or no File COP to give it: rv itself
        pass
    rv = shutil.which("rv")
    if not rv:
        return "RV isn't on this machine's PATH: copy the output path from the job's menu instead."
    out = job.get("outputs") or {}
    args = [rv, rv_pattern(pattern.replace("\\", "/"))]
    if out.get("first") is not None:
        args += ["-in", str(out["first"]), "-out", str(out.get("last") or out["first"])]
    subprocess.Popen(args, close_fds=True)   # noqa: S603 - RV with a path the farm gave
    return None


# A material from a texture job's maps (comfyfarm_material, decision 0340): the panel's job menu
# offers MATERIAL_ACTIONS on a job that has_maps.
MATERIAL_ACTIONS = material.ACTIONS
has_maps = material.has_maps
make_material = material.make
material_text = material.material_text


def log(text: str) -> None:
    print(text)


CREATED_TIP = "Tractor runs it with the renders"


def create_node(wf: dict, raw: dict | None = None, job_name: str = "", publish_on: bool = False,
                pub_values: dict | None = None, source: dict | None = None, provider: str = "") -> str:
    """Create node: an AI Farm dispatch node in the ROP network (comfyfarm_rop, decision 0092),
    wired from the selected node: after a slapcomp, or below the renders beside it. A path in the
    form's input field, typed or taken From selected, is the node's A path as it stands: `source`
    (the node From selected read it off) is not followed, the node reads nothing off the nodes
    above it (decision 0237)."""
    import comfyfarm_rop
    # Any workflow the show's policy allows: the farm says which param the node's Input feeds (decision 0277).
    node, how = comfyfarm_rop.create(wf, raw=raw, publish_on=publish_on, pub_values=pub_values, input_param="input")
    return f"{node.name()} ({how})"


def catalog_loaded(tree, workflows) -> None:
    """The panel has loaded the farm's menus: the ROP network's right-click menu follows them."""
    import comfyfarm_rop
    comfyfarm_rop.catalog_loaded(tree, workflows)


# ---------------------------------------------------------------- menu commands
PANEL_INTERFACE = "comfyfarm"   # python_panels/comfyfarm.pypanel


def show_panel():
    """Open the AI Farm panel in a floating pane (it can be docked like any Python Panel)."""
    hou = _hou()
    tab = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.PythonPanel, size=(900, 800))
    tab.setActiveInterface(hou.pypanel.interfaceByName(PANEL_INTERFACE))
    tab.showToolbar(False)
    return tab


def load_job() -> None:
    """Menu command: a finished job's outputs imported, by its id."""
    hou = _hou()
    button, job_id = hou.ui.readInput("AI Farm job id", buttons=("OK", "Cancel"), close_choice=1)
    if button != 0 or not job_id.strip():
        return
    try:
        job = farm.get(job_id.strip())
    except farm.FarmError as e:
        hou.ui.displayMessage(str(e))
        return
    if job["status"] != "done":
        hou.ui.displayMessage(farm.describe(job))
        return
    result = import_outputs(job)
    if result["skipped"] or not result["imported"]:     # all of it came in: the nodes say so themselves
        hou.ui.displayMessage("AI Farm: " + farm.import_text(job, result))


def material_job() -> None:
    """Menu command: a material from a finished texture job's maps, by its id, in the network the
    artist is in or in the Solaris stage, read by UV or triplanar."""
    hou = _hou()
    button, job_id = hou.ui.readInput("AI Farm texture job id (CHORD, Tatami)", buttons=("OK", "Cancel"),
                                      close_choice=1)
    if button != 0 or not job_id.strip():
        return
    try:
        job = farm.get(job_id.strip())
    except farm.FarmError as e:
        hou.ui.displayMessage(str(e))
        return
    if job["status"] != "done" or not has_maps(job):
        hou.ui.displayMessage(farm.describe(job) if job["status"] != "done"
                              else f"Job {job['short_id']} wrote no texture maps.")
        return
    short = {"here": "In this network", "stage": "In the stage", "here triplanar": "Triplanar, in this network",
             "stage triplanar": "Triplanar, in the stage"}
    labels = [short.get(key, label) for key, label in MATERIAL_ACTIONS]
    choice = hou.ui.displayMessage("Make the material where?", buttons=tuple(labels) + ("Cancel",),
                                   close_choice=len(labels))
    if choice >= len(labels):
        return
    result = make_material(job, MATERIAL_ACTIONS[choice][0])
    hou.ui.displayMessage("AI Farm: " + material_text(job, result))
