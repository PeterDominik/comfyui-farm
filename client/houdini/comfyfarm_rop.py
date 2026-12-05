"""Houdini's ComfyFarm dispatch node (decision 0092): a farm workflow in a ROP network, run by
Tractor after the renders, through the farm's Houdini graph (graphs/comfyfarm_houdini, decision
0198; Daiquiri's comfyfarm_trigger is left as it is).

The node is Rodeo's own dispatch_graph_rdo: tractorSubmit only submits nodes of its own types,
and gives each dispatch node a Tractor job that waits (--afterjids) for the jobs of the nodes
above it. So where the node is wired decides when the AI job runs:

  renders -> merge -> dispatch_nuke_rdo -> ComfyFarm -> tractor_rdo     after the slapcomp
  renders -> merge -> dispatch_nuke_rdo -\\
                  \\-> ComfyFarm ---------+-> merge -> tractor_rdo       beside it, after the renders

Its Graph Options are written by the farm (POST /api/v1/automates/dispatch), from the panel's
form, with the same rules and writer as a Daiquiri Automate's. One more row, `input`, is a
Python expression evaluated when Tractor submits: the slapcomp's newest render (`latest:` and
the path its Previous Renders shows; the graph takes the newest vN when it runs), the render
ROP's frames, or a typed path. Its ComfyFarm folder picks which.

A ROP's right-click menu has ComfyFarm too (OPmenu.xml beside this file, decision 0210): the
farm's Provider > Task > Workflow tree, as Nuke's Tab menu has it, then a node after that ROP.

Layout of this file:
  the core     the input and the rows, and which nodes are which (unit-tested with a fake hou)
  the node     creating it, its ComfyFarm folder, and wiring it into the network
  the menu     the right-click menu: pick a workflow, give what it needs, make the node
"""

from __future__ import annotations

import json
import re

import comfyfarm_client as farm
import comfyfarm_houdini as H
from comfyfarm_panel import PanelModel

GRAPH_TYPE = "rdo::dispatch_graph_rdo"
SLAPCOMP, TRACTOR = "dispatch_nuke_rdo", "tractor_rdo"
SUBMITTERS = ("tractor_rdo", "dispatch_graph_rdo", "dispatch_nuke_rdo", "dispatch_houdini_rdo", "dispatch_daily_rdo")
PASS_THROUGH = ("merge", "null", "switch", "subnet", "output")     # tractorSubmit's connection nodes, but Fetch
LATEST = "latest:"
INPUT_MODES = ("auto", "slapcomp", "render", "path")
INPUT_LABELS = ("Auto (the slapcomp above, else the render)", "The slapcomp's newest render",
                "The render ROP's frames", "A path")
# The input row's expression. Whatever goes wrong in it reaches the graph as `error:` and why: Tractor's
# submit reads a failed expression as an empty value, which the graph's parser rejects with no word of why.
NOT_LOADED = "the ComfyFarm client is not loaded in this Houdini. Run install_for_me.py and restart Houdini"
INPUT_EXPR = ("try:\n    import comfyfarm_rop\nexcept Exception:\n    return 'error:" + NOT_LOADED + "'\n"
              "return comfyfarm_rop.input_row(hou.pwd())")
ERROR = "error:"
FORBIDDEN = "\"'$`\\;|&<>{}"     # as the farm's Daiquiri options (comfyfarm.shotgrid.automate)
USER_DATA = "comfyfarm"


class InputError(ValueError):
    """Why the node has no input to give the farm, as the artist reads it."""


# ============================================================== the core
def kind(node) -> str:
    """A node type's name without its namespace and version: rdo::tractor_rdo::2.0 -> tractor_rdo."""
    t = node.type()
    try:
        return t.nameComponents()[2]
    except AttributeError:
        return t.name()


def _inputs(node) -> list:
    return [n for n in node.inputs() if n is not None]


def upstream(node, kinds) -> object | None:
    """The first node of one of these kinds above `node`, depth first along its inputs."""
    seen, todo = set(), list(reversed(_inputs(node)))
    while todo:
        n = todo.pop()
        if n.path() in seen:
            continue
        seen.add(n.path())
        if kind(n) in kinds:
            return n
        todo.extend(reversed(_inputs(n)))
    return None


def render_rop(node) -> object | None:
    """The first render above `node` with an image the farm can read: through merges, nulls
    and dispatch nodes (a slapcomp's own renders), a Fetch followed to its ROP."""
    seen, todo = set(), list(reversed(_inputs(node)))
    while todo:
        n = todo.pop()
        if n.path() in seen:
            continue
        seen.add(n.path())
        if kind(n) not in PASS_THROUGH + SUBMITTERS and H.node_sequence(n):
            return n
        todo.extend(reversed(_inputs(n)))
    return None


def check(value: str, node_path: str) -> str:
    """The input as the graph gets it (a list item, no shell): one line of plain ASCII, none
    of the characters the farm's Daiquiri options refuse, and not read as a flag."""
    value = (value or "").strip()
    bad = "".join(sorted({c for c in value if c in FORBIDDEN}))
    if bad:
        raise InputError(f"{node_path}: the input {value} has {' '.join(bad)}, which the farm's graph refuses. "
                         f"Render to a path without them.")
    if any(not " " <= c <= "~" for c in value):
        raise InputError(f"{node_path}: the input {value} isn't plain ASCII (the graph runs Python 2.7 on some "
                         f"shows). Render to a plain path.")
    if value.startswith("-"):
        raise InputError(f"{node_path}: the input can't start with -, dispatchGraph would read it as an option.")
    return value


def slapcomp_input(slap) -> str:
    """`latest:` and the frames the slapcomp's Previous Renders shows: the graph takes the
    newest vN of them when it runs, after the slapcomp's job."""
    parm = slap.parm("image_filename")
    first, last = H._frame_range(slap)
    path = parm.evalAtFrame(first) if parm is not None else ""
    if not path:
        raise InputError(f"{slap.path()} shows no previous render, so the farm can't tell where its frames go. "
                         f"Render the slapcomp once (or press Refresh in its Previous Renders), or set the "
                         f"ComfyFarm node's Input to the render ROP's frames.")
    pattern = H.frame_pattern(path, parm.evalAtFrame(first + 1), first, first + 1) or path
    return LATEST + H.farm_input(pattern.replace("\\", "/"), first, last)


def input_value(node) -> str:
    """The `input` row, when Tractor submits: as the node's ComfyFarm folder says."""
    mode = _eval(node, "cf_input") or "auto"
    if mode == "path":
        value = _eval(node, "cf_path")
        if not value:
            raise InputError(f"{node.path()}: Input is A path, and the path is empty. Type the frames "
                             f"(path.%04d.exr 1001-1100) or pick another Input.")
        return check(value, node.path())
    slap = upstream(node, (SLAPCOMP,)) if mode in ("auto", "slapcomp") else None
    if mode == "slapcomp" and slap is None:
        raise InputError(f"{node.path()}: Input is the slapcomp's render, and there is no dispatch_nuke_rdo above it. "
                         f"Wire it after the slapcomp, or pick another Input.")
    if slap is not None:
        return check(slapcomp_input(slap), node.path())
    rop_path = _eval(node, "cf_rop")
    rop = node.node(rop_path) if rop_path else render_rop(node)
    value = H.node_sequence(rop) if rop is not None else None
    if not value:
        raise InputError(f"{node.path()}: no render above it writes an image the farm can read. Wire it below the "
                         f"renders' merge, pick the Render ROP in its ComfyFarm folder, or type a path.")
    return check(value, node.path())


def input_row(node) -> str:
    """The `input` row's value: the input, or `error:` and why there is none, for the graph to say
    in Tractor's log (decision 0214). Never empty, never a character the graph refuses."""
    try:
        return input_value(node)
    except Exception as e:  # noqa: BLE001  any failure must reach the log, not an empty value
        why = str(e) if isinstance(e, InputError) else f"{node.path()}: {type(e).__name__}: {e}"
        text = "".join(c if " " <= c <= "~" and c not in FORBIDDEN else " " for c in why)
        return ERROR + (" ".join(text.split()) or "no input")


def _eval(node, name: str) -> str:
    # evalAsString: a menu's eval() is the picked item's index, its token is what is compared.
    parm = node.parm(name)
    return str(parm.evalAsString()).strip() if parm is not None else ""


def node_name(workflow: str) -> str:
    return "comfyfarm_" + (re.sub(r"[^A-Za-z0-9_]", "_", workflow or "") or "ai")


def mode_for(raw: dict, source: dict | None, input_param: str | None,
             one_image: bool = False) -> tuple[str, str, str]:
    """(Input, Render ROP, path) for a new node, from the panel's form: the node the input came
    from (From selected) is the render; a typed path is the path; else Auto. A workflow that takes
    one image keeps the form's path, which names the frame: the render's would be all its frames."""
    typed = str(raw.get(input_param) or "").strip() if input_param else ""
    if source and input_param in source and not (one_image and typed):
        return "render", source[input_param], ""
    return ("path", "", typed) if typed else ("auto", "", "")


# ============================================================== the node (needs Houdini)
def _folder(hou, workflow_label: str, mode: str, rop: str, path: str):
    menu = hou.MenuParmTemplate("cf_input", "Input", INPUT_MODES, INPUT_LABELS, default_value=INPUT_MODES.index(mode))
    rop_t = hou.StringParmTemplate("cf_rop", "Render ROP", 1, default_value=(rop,),
                                   string_type=hou.stringParmType.NodeReference,
                                   help="Empty: the first render above this node with an image.")
    path_t = hou.StringParmTemplate("cf_path", "Path", 1, default_value=(path,),
                                    string_type=hou.stringParmType.FileReference,
                                    help="The frames, as the farm takes them: /path/x.%04d.exr 1001-1100")
    wf_t = hou.LabelParmTemplate("cf_workflow", "Workflow", column_labels=(workflow_label,))
    rop_t.setConditional(hou.parmCondType.HideWhen, '{ cf_input != "render" }')
    path_t.setConditional(hou.parmCondType.HideWhen, '{ cf_input != "path" }')
    return hou.FolderParmTemplate("comfyfarm", "ComfyFarm", parm_templates=(wf_t, menu, rop_t, path_t))


def _unique(parent, name: str) -> str:
    out, i = name, 1
    while parent.node(out) is not None:
        i += 1
        out = f"{name}{i}"
    return out


def _rewire(target, old, new) -> None:
    for i, n in enumerate(target.inputs()):
        if n is not None and n.path() == old.path():
            target.setInput(i, new)


def wire(node, anchor) -> str:
    """Wire the new node from `anchor` (the selected node) toward the Tractor node, and say how.
    After a slapcomp: the node takes its place above Tractor. Below the renders (a merge, a
    Fetch, a ROP): the node runs beside the slapcomp, both merged into Tractor."""
    node.setInput(0, anchor)
    parent = node.parent()
    below = [o for o in anchor.outputs() if o.path() != node.path()]
    if kind(anchor) == SLAPCOMP:
        for o in below:
            _rewire(o, anchor, node)
        return "after the slapcomp" + ("" if below else ": connect it to the Tractor node")
    tractors = [o for o in below if kind(o) == TRACTOR]
    for o in tractors:
        _rewire(o, anchor, node)
    joined = False
    for s in (o for o in below if kind(o) in SUBMITTERS and kind(o) != TRACTOR):
        for t in [o for o in s.outputs() if kind(o) == TRACTOR]:
            merge = parent.createNode("merge", _unique(parent, "comfyfarm_merge"))
            merge.setInput(0, s)
            merge.setInput(1, node)
            _rewire(t, s, merge)
            joined = True
    if joined:
        return "beside the slapcomp, after the renders"
    return "after the renders" + ("" if tractors else ": connect it to the Tractor node")


def create(wf: dict, raw: dict | None = None, publish_on: bool = False, pub_values: dict | None = None,
           source: dict | None = None, input_param: str | None = None, anchor=None, parent=None):
    """A ComfyFarm dispatch node for the workflow, with the farm's options, wired from `anchor`
    (or the selected node). Returns (node, how it is wired)."""
    hou = H._hou()
    raw = dict(raw or {})
    pub = dict(pub_values or {}) if publish_on else {}
    params = {k: v for k, v in raw.items() if k != input_param}
    got = farm.dispatch_options(wf["name"], params, publish=publish_on, publish_params=pub, show=pub.get("show"))
    if not got.get("ok"):
        raise ValueError(" ".join(p["text"] for p in got.get("problems") or []) or "The farm refused the options.")
    if anchor is None:
        picked = [n for n in hou.selectedNodes() if n.parent() is not None]
        anchor = picked[0] if picked else None
    parent = parent or (anchor.parent() if anchor is not None else hou.node("/out"))
    node = parent.createNode(GRAPH_TYPE, _unique(parent, node_name(wf["name"])))
    node.parm("graphName").set(got["graph"])
    rows = [list(p) for p in got["pairs"]] + [["input", ""]]
    node.parm("graphOptions").set(len(rows))
    for i, (name, value) in enumerate(rows):
        node.parm(f"graphOptionName_{i}").set(name)
        node.parm(f"graphOptionValue_{i}").set(value)
    node.parm(f"graphOptionValue_{len(rows) - 1}").setExpression(INPUT_EXPR, hou.exprLanguage.Python)
    one = any(p.get("name") == input_param and p.get("takes") == "image" for p in wf.get("params") or [])
    mode, rop, path = mode_for(raw, source, input_param, one_image=one)
    group = node.parmTemplateGroup()
    group.append(_folder(hou, (got.get("workflow") or {}).get("label") or wf["name"], mode, rop, path))
    node.setParmTemplateGroup(group)
    node.setUserData(USER_DATA, json.dumps({"workflow": wf["name"], "params": params, "publish": publish_on,
                                            "publish_params": pub, "options": got.get("options")}))
    node.setComment(f"ComfyFarm: {(got.get('workflow') or {}).get('label') or wf['name']}")
    how = wire(node, anchor) if anchor is not None else "not wired: connect it between the renders and Tractor"
    node.moveToGoodPosition()
    return node, how


# ============================================================== the menu (needs Houdini)
INPUT_TYPES = ("sequence", "image_sequence")


def menu_choices(tree: list | None, workflows: list[dict]) -> dict:
    """The right-click menu's tree, as hou.ui.selectFromTree takes it: {'Provider/Task/Workflow':
    (workflow name, why the show may not use it, or None)}, as Nuke's Tab menu lists them.
    Without the farm's menus (an older farm), the workflows by name. Disabled ones aren't listed."""
    def part(text: str) -> str:
        return str(text).replace("/", "-")                  # a / would open another level
    if tree is None:
        return {part(w.get("label") or w["name"]): (w["name"], None) for w in workflows if w.get("enabled", True)}
    out = {}
    for p in tree:
        for t in p.get("tasks") or []:
            for w in t.get("workflows") or []:
                if not w.get("enabled", True):
                    continue
                why = None if w.get("allowed", True) else (w.get("reason") or "The farm's policy refuses it.")
                path = "/".join(part(x) for x in (PanelModel.provider_text(p), t["label"], PanelModel.workflow_text(w)))
                out[path] = (w["name"], why)
    return out


def asks(wf: dict) -> list[dict]:
    """What the menu asks before it makes the node: the settings the workflow needs that have no
    default (a prompt). The input is worked out by the node, the output folder and the rest are
    the farm's defaults."""
    return [p for p in wf.get("params") or [] if p.get("required") and p.get("default") in (None, "")
            and p.get("type") not in INPUT_TYPES + ("output_folder", "bool") and not p.get("takes")]


def takes_one_image(wf: dict, name: str = "input") -> bool:
    return any(p.get("name") == name and p.get("takes") == "image" for p in wf.get("params") or [])


def add_from_menu(node):
    """Right-click a ROP > ComfyFarm: pick a workflow, fill in what it needs, and get its node
    wired after that ROP (after a slapcomp, or below the renders beside it), as Create node does."""
    hou = H._hou()

    def say(text: str):
        hou.ui.displayMessage(text, title="ComfyFarm", severity=hou.severityType.Warning)
    if kind(node) == TRACTOR:
        return say("Right-click the slapcomp (dispatch_nuke_rdo) or the renders' merge: the AI node goes "
                   "between it and the Tractor node.")
    try:
        workflows = farm.workflows()
        tree = PanelModel(client=farm).load_catalog(PanelModel.rdo_context().get("show"))
    except farm.FarmError as e:
        return say(f"The farm can't be reached: {e}")
    choices = menu_choices(tree, workflows)
    if not choices:
        return say("The farm has no workflows to offer.")
    picked = hou.ui.selectFromTree(sorted(choices, key=str.lower), exclusive=True, title="ComfyFarm",
                                   message=f"The workflow to run after {node.name()}:")
    if not picked or picked[0] not in choices:              # cancelled, or a folder picked
        return None
    name, why = choices[picked[0]]
    if why:
        return say(why)
    wf = next((w for w in workflows if w["name"] == name), None)
    if wf is None:
        return say(f"The farm has no workflow {name} any more.")
    raw = {}
    needed = asks(wf)
    if needed:
        button, values = hou.ui.readMultiInput(
            f"{wf.get('label') or name} needs these. The rest are the farm's defaults.",
            [p.get("label") or p["name"] for p in needed], buttons=("Create", "Cancel"), default_choice=0,
            close_choice=1, title="ComfyFarm")
        if button != 0:
            return None
        raw = {p["name"]: v.strip() for p, v in zip(needed, values)}
    if takes_one_image(wf):                     # one image: the render's frame at the playbar's
        rop = node if kind(node) not in PASS_THROUGH + SUBMITTERS else render_rop(node)
        frames = H.node_sequence(rop, int(hou.frame())) if rop is not None else None
        if frames:
            raw["input"] = frames
    try:
        made, how = create(wf, raw=raw, input_param="input", anchor=node)
    except ValueError as e:
        return say(f"Couldn't create the node: {e}")
    hou.ui.setStatusMessage(f"ComfyFarm: {made.name()} ({how})")
    return made
