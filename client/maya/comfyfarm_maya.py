"""Maya side of the AI farm: the panel's host adapter, a job's outputs imported into the scene, and a motion's
skeleton made a HumanIK character, ready to drive a rig (decision in this file's pull request, README "Maya panel").

Install: each artist runs `python3 <share>/client/maya/install_for_me.py` once, which adds a marked block to their
userSetup.py (in Maya's user scripts folder) putting the shared client and this folder on Maya's Python path and
adding an AI Farm menu. The menu opens the panel (a dockable window) and imports a job by its id.

Artist workflow: the same form as in Nuke, Houdini and Mari. "From selected" takes the file texture or image plane
selected in the scene, by its file. When a job is done, Import outputs brings in what Maya reads:

  a motion (Kimodo's .ma)   imported into a namespace of its own (kimodo_v001, kimodo_v001_take2), its joints keyed
                            from 1001 and its rest pose (a T-pose) on the frame before; the skeleton is then defined
                            as a HumanIK character, <namespace>_hik, so it can be picked as the Source of the
                            artist's own character (HumanIK's Character Controls). The playback range is the motion's.
  a mesh, a cache, a camera  OBJ, FBX, Alembic and USD, each with Maya's own importer (its plug-in loaded first), into a
                            namespace of its own
  frames, stills, movies     not imported: Maya puts a picture on an image plane, which is a camera's: copy the path
                            from the job's menu
  a .bvh beside a .ma        not imported: the .ma is the same motion, and Maya has no BVH importer

A namespace already in the scene is not imported again: the job's outputs are there.

Layout of this file:
  the core     what to import and how: each output's importer, its namespace, which joint is which HumanIK slot
               (unit-tested, no Maya)
  the host     what the panel calls (comfyfarm_panel.load_host), importing, HumanIK, the menu (needs Maya)
"""

from __future__ import annotations

import os
import re

import comfyfarm_client as farm

# What the panel calls this DCC's things (the host adapter, comfyfarm_panel.load_host).
LOAD_LABEL = "Import outputs"
AUTO_LOAD_LABEL = "Import the outputs when my jobs finish"
SELECT_TIP = "Selected file texture's or image plane's file"
DEFAULT_INPUT = "path"       # an input starts as A path, as in Nuke and Mari (decision 0297)

# Maya's importer for each extension: (its file type, as `file -type` names it; the plug-in that brings it).
IMPORTERS = {"ma": ("mayaAscii", None),
             "mb": ("mayaBinary", None),
             "obj": ("OBJ", "objExport"),
             "fbx": ("FBX", "fbxmaya"),
             "abc": ("Alembic", "AbcImport"),
             "usd": ("USD Import", "mayaUsdPlugin"),
             "usda": ("USD Import", "mayaUsdPlugin"),
             "usdc": ("USD Import", "mayaUsdPlugin")}

# HumanIK's slots (its node ids, as hikGetNodeIdFromName gives them) and the joint of Kimodo's SOMA skeleton in
# each. SOMA names the thigh LeftLeg and the knee LeftShin; HumanIK names them LeftUpLeg and LeftLeg. The fingers,
# the eyes and the jaw are not mapped: the body drives the character.
HIK_SLOTS = (("Reference", 0, "Root"), ("Hips", 1, "Hips"),
             ("LeftUpLeg", 2, "LeftLeg"), ("LeftLeg", 3, "LeftShin"), ("LeftFoot", 4, "LeftFoot"),
             ("RightUpLeg", 5, "RightLeg"), ("RightLeg", 6, "RightShin"), ("RightFoot", 7, "RightFoot"),
             ("Spine", 8, "Spine1"), ("LeftArm", 9, "LeftArm"), ("LeftForeArm", 10, "LeftForeArm"),
             ("LeftHand", 11, "LeftHand"), ("RightArm", 12, "RightArm"), ("RightForeArm", 13, "RightForeArm"),
             ("RightHand", 14, "RightHand"), ("Head", 15, "Head"), ("LeftToeBase", 16, "LeftToeBase"),
             ("RightToeBase", 17, "RightToeBase"), ("LeftShoulder", 18, "LeftShoulder"),
             ("RightShoulder", 19, "RightShoulder"), ("Neck", 20, "Neck1"), ("Spine1", 23, "Spine2"),
             ("Spine2", 24, "Chest"))
NEEDED = ("Hips", "LeftLeg", "LeftShin", "LeftFoot", "RightLeg", "RightShin", "RightFoot", "Spine1", "LeftArm",
          "LeftForeArm", "LeftHand", "RightArm", "RightForeArm", "RightHand", "Head")   # HumanIK's minimum


# ============================================================== the core (no Maya)
def namespace(item: dict, shared: bool = False) -> str:
    """The namespace a file is imported into: its name without the extension, as Maya can take it
    (shot.kimodo_v001_take2.ma gives shot_kimodo_v001_take2). `shared`: another output of the job has the same
    name, so the extension is kept (rock.usd and rock.obj give rock_usd and rock_obj)."""
    base = os.path.basename(item["path"])
    stem = base if shared or "." not in base else base.rsplit(".", 1)[0]
    ns = re.sub(r"[^A-Za-z0-9_]", "_", stem) or "aifarm"
    return "_" + ns if ns[0].isdigit() else ns


def plan(job: dict) -> list[tuple[dict, str | None, str]]:
    """What Import outputs does with each of a finished job's outputs: [(item, how, why)]. `how` is the
    importer's extension (IMPORTERS) or None, left out for `why`."""
    if job.get("status") != "done":
        return []
    items = farm.outputs_of(job)
    scenes = {os.path.splitext(i["path"])[0] for i in items if i["ext"] in ("ma", "mb")}
    out = []
    for item in items:
        ext = item["ext"]
        if ext == "bvh":
            why = "the .ma beside it is the same motion" if os.path.splitext(item["path"])[0] in scenes else \
                "Maya has no BVH importer"
            out.append((item, None, why))
        elif ext in IMPORTERS and not item.get("per_frame"):
            out.append((item, ext, ""))
        elif item["kind"] in ("frames", "image", "map"):
            out.append((item, None, "Maya shows a picture on a camera's image plane: copy its path from the job's "
                                    "menu"))
        elif item["kind"] == "movie":
            out.append((item, None, "Maya has no node here for a movie: copy its path from the job's menu"))
        elif item.get("per_frame"):
            out.append((item, None, "a file a frame: Maya imports one file"))
        else:
            out.append((item, None, f"Maya has nothing to read a .{ext} file" if ext else "Maya has nothing to read "
                                                                                     "it"))
    return out


def hik_slots(joints: list[str]) -> tuple[list[tuple[str, int]], list[str]]:
    """Which of these joints (as Maya names them, a namespace before the name) goes in which HumanIK slot:
    ([(joint, slot id)], [the minimum's joints that are missing]). An empty second list: HumanIK can
    characterise it."""
    by_name = {j.rsplit(":", 1)[-1].rsplit("|", 1)[-1]: j for j in joints}
    slots = [(by_name[soma], node_id) for _hik, node_id, soma in HIK_SLOTS if soma in by_name]
    return slots, [soma for soma in NEEDED if soma not in by_name]


def first_key(scene_text: str) -> int | None:
    """The first frame a farm-made .ma keys the motion on, from its playback range (the rest pose is the frame
    before); None: not one of the farm's."""
    m = re.search(r"playbackOptions -min (-?\d+) -max (-?\d+)", scene_text)
    return int(m.group(1)) if m else None


def motion_text(made: list[dict]) -> str:
    """What happened to each motion's HumanIK character, in a sentence, for the panel's message line."""
    parts = []
    for m in made:
        if m.get("character"):
            parts.append(f"{m['namespace']} is the HumanIK character {m['character']} (its T-pose on frame "
                         f"{m['rest_frame']}): pick it as your character's Source in Character Controls")
        elif m.get("why"):
            parts.append(f"{m['namespace']} wasn't made a HumanIK character ({m['why']}): characterise it by hand on "
                         f"frame {m.get('rest_frame', 'before the motion')}")
    return ("" if not parts else "; ".join(parts) + ".")


def import_more_text(result: dict) -> str:
    """The panel's message line after Import outputs: what became of each motion's HumanIK character."""
    return motion_text(result.get("motions", []))


# ============================================================== the host (needs Maya)
def _cmds():
    from maya import cmds   # only inside Maya; the core above runs anywhere
    return cmds


def _mel():
    from maya import mel
    return mel


class _Skip(Exception):
    """An output Maya can't take; the text is why, for the artist."""


def _load_plugin(name: str | None) -> None:
    if not name:
        return
    cmds = _cmds()
    if cmds.pluginInfo(name, query=True, loaded=True):
        return
    try:
        cmds.loadPlugin(name, quiet=True)
    except Exception as e:   # noqa: BLE001 - RuntimeError, as Maya raises it
        raise _Skip(f"Maya couldn't load its {name} plug-in: {farm.error_text(e)}") from None


def _import(item: dict, ext: str, shared: bool = False) -> tuple[str, list[str]]:
    """The file into a namespace of its own: (namespace, the new nodes)."""
    cmds = _cmds()
    ns = namespace(item, shared)
    if cmds.namespace(exists=ns):
        raise _Skip(f"it is already in the scene, in the namespace {ns}")
    kind, plugin = IMPORTERS[ext]
    _load_plugin(plugin)
    try:
        nodes = cmds.file(item["path"], i=True, type=kind, namespace=ns, mergeNamespacesOnClash=False,
                          ignoreVersion=True, returnNewNodes=True, preserveReferences=True) or []
    except Exception as e:   # noqa: BLE001
        raise _Skip(f"Maya couldn't import it: {farm.error_text(e)}") from None
    return ns, nodes


def _rest_frame(item: dict) -> int | None:
    try:
        with open(item["path"], encoding="utf-8", errors="replace") as f:
            start = first_key(f.read())
    except OSError:
        return None
    return None if start is None else start - 1


def characterise(ns: str, nodes: list[str], rest_frame: int | None) -> dict:
    """The motion's skeleton defined as a HumanIK character, <ns>_hik, on its rest frame (the T-pose), and
    locked: {namespace, character, rest_frame} or {namespace, why}. The scene's time is put back after."""
    cmds, mel = _cmds(), _mel()
    joints = [n for n in nodes if cmds.objectType(n) == "joint"]
    slots, missing = hik_slots(joints)
    out = {"namespace": ns, "rest_frame": rest_frame}
    if missing:
        return dict(out, why="it has no " + farm._listed(missing))
    if rest_frame is None:
        return dict(out, why="the scene doesn't say which frame is its rest pose")
    now = cmds.currentTime(query=True)
    try:
        cmds.currentTime(rest_frame)
        mel.eval("HIKCharacterControlsTool;")                   # loads HumanIK's scripts and its window
        character = mel.eval(f'hikCreateCharacter("{ns}_hik")')
        for joint, node_id in slots:
            mel.eval(f'setCharacterObject("{joint}", "{character}", {node_id}, 0);')
        mel.eval("hikUpdateDefinitionUI;")
        mel.eval("hikToggleLockDefinition;")
    except Exception as e:   # noqa: BLE001 - HumanIK's MEL raises RuntimeError with its own words
        return dict(out, why=f"HumanIK said: {farm.error_text(e)}")
    finally:
        cmds.currentTime(now)
    return dict(out, character=character)


def _play_range(item: dict) -> None:
    """The playback range made the motion's, as the scene says it (a .ma imported doesn't run its script node)."""
    try:
        with open(item["path"], encoding="utf-8", errors="replace") as f:
            m = re.search(r"playbackOptions -min (-?\d+) -max (-?\d+)", f.read())
    except OSError:
        return
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        _cmds().playbackOptions(min=a, max=b, animationStartTime=a, animationEndTime=b)


def import_outputs(job: dict, near: str | None = None) -> dict:
    """Import outputs: each file of a finished job Maya reads, imported into a namespace of its own; a motion's
    skeleton made a HumanIK character. Returns {nodes, imported: [output], skipped: [(output, why)], motions}
    (comfyfarm_client.outputs_of's items): comfyfarm_client.import_text says it in words, motion_text the
    characters. `near` isn't used: Maya has no node to put anything beside."""
    result = {"nodes": [], "imported": [], "skipped": [], "motions": []}
    if job.get("status") != "done":
        return result
    planned = plan(job)
    stems = [os.path.splitext(i["path"])[0] for i, how, _ in planned if how]
    for item, how, why in planned:
        if how is None:
            result["skipped"].append((item, why))
            continue
        try:
            ns, nodes = _import(item, how, stems.count(os.path.splitext(item["path"])[0]) > 1)
        except _Skip as e:
            result["skipped"].append((item, str(e)))
            continue
        result["nodes"] += nodes
        result["imported"].append(item)
        if how in ("ma", "mb") and any(_cmds().objectType(n) == "joint" for n in nodes):
            _play_range(item)
            motion = characterise(ns, nodes, _rest_frame(item))
            result["motions"].append(motion)
            log(f"[comfyfarm] {job.get('short_id')}: {motion_text([motion])}")
    if result["nodes"]:
        _cmds().select([n for n in result["nodes"] if _cmds().objExists(n)], replace=True)
    return result


def log(text: str) -> None:
    print(text)


# ---------------------------------------------------------------- the panel's other calls
def selected_sequences(one_frame: bool = False) -> list[tuple[str, str]]:
    """From selected: the file textures and image planes selected, by their files, as (node, path)."""
    cmds = _cmds()
    found = []
    for node in cmds.ls(selection=True) or []:
        shapes = [node] + (cmds.listRelatives(node, shapes=True) or [])
        for n in shapes:
            kind = cmds.objectType(n)
            attr = {"file": "fileTextureName", "imagePlane": "imageName"}.get(kind)
            if attr:
                path = cmds.getAttr(f"{n}.{attr}") or ""
                if path:
                    found.append((n, path.replace("\\", "/")))
                break
    return found


def selection_hint(label: str) -> str:
    return f"Select a file texture or an image plane (one with a file) for {label}, or browse to it."


def browse_sequence() -> str | None:
    picked = _cmds().fileDialog2(fileMode=1, caption="AI Farm input")
    return picked[0] if picked else None


def browse_folder() -> str | None:
    picked = _cmds().fileDialog2(fileMode=3, caption="AI Farm output folder")
    return picked[0] if picked else None


# ---------------------------------------------------------------- menu and window
MENU = "comfyfarm_ai_farm_menu"
WINDOW = "comfyfarm_ai_farm_panel"
_window = None


def show_panel():
    """Open the AI Farm panel as a dockable Maya window, or bring it to the front."""
    global _window
    import comfyfarm_panel
    from maya.app.general.mayaMixin import MayaQWidgetDockableMixin

    if _window is None:
        class Window(MayaQWidgetDockableMixin, comfyfarm_panel.QtWidgets.QWidget):
            def __init__(self):
                super().__init__()
                self.setObjectName(WINDOW)
                self.setWindowTitle("AI Farm")
                layout = comfyfarm_panel.QtWidgets.QVBoxLayout(self)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(comfyfarm_panel.ComfyFarmPanel())
        _window = Window()
    _window.show(dockable=True)
    _window.raise_()
    return _window


def _say(text: str) -> None:
    _cmds().confirmDialog(title="AI Farm", message=text, button=["OK"])


def load_job() -> None:
    """Menu command: a finished job's outputs imported, by its id."""
    cmds = _cmds()
    answer = cmds.promptDialog(title="AI Farm", message="AI Farm job id", button=["Import", "Cancel"],
                               defaultButton="Import", cancelButton="Cancel", dismissString="Cancel")
    job_id = cmds.promptDialog(query=True, text=True).strip() if answer == "Import" else ""
    if not job_id:
        return
    try:
        job = farm.get(job_id)
    except farm.FarmError as e:
        _say(str(e))
        return
    if job["status"] != "done":
        _say(farm.describe(job))
        return
    result = import_outputs(job)
    _say((farm.import_text(job, result) + " " + import_more_text(result)).strip())


COMMANDS = (("Open panel", "show_panel"),
            ("Import a finished job's outputs...", "load_job"))


def install_menu() -> None:
    """The AI Farm menu in Maya's main menu bar (userSetup.py calls it, deferred until the window is there).
    Made again when it is already there, so a second call changes nothing."""
    cmds = _cmds()
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)
    cmds.menu(MENU, parent="MayaWindow", label="AI Farm", tearOff=True)
    for label, call in COMMANDS:
        cmds.menuItem(label=label, parent=MENU, command=f"import comfyfarm_maya; comfyfarm_maya.{call}()",
                      sourceType="python")
