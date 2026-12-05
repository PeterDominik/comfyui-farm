"""Houdini's ComfyFarm dispatch node (decision 0092): a farm workflow in a ROP network, run by
Tractor after the renders, through the farm's Houdini graph (graphs/comfyfarm_houdini, decision
0198; Daiquiri's comfyfarm_trigger is left as it is).

The node is Rodeo's own dispatch_graph_rdo: tractorSubmit only submits nodes of its own types,
and gives each dispatch node a Tractor job that waits (--afterjids) for the jobs of the nodes
above it. So where the node is wired decides when the AI job runs:

  renders -> merge -> dispatch_nuke_rdo -> ComfyFarm -> tractor_rdo     after the slapcomp
  renders -> merge -> dispatch_nuke_rdo -\\
                  \\-> ComfyFarm ---------+-> merge -> tractor_rdo       beside it, after the renders

The node is a form (decision 0231): its ComfyFarm folder has the input, the workflow's settings
as fields, and Publish when done, as the panel's submission form has them. The pipeline's Graph
folder (the graph's path and its option rows) is hidden: the farm writes those rows from the form
(POST /api/v1/automates/dispatch, the same rules and writer as a Daiquiri Automate's) when the
node is made, when its Check button is pressed, and when Tractor submits (tractorSubmit runs the
node's `tractorSubmitValidate` user data first, and shows what it refuses in the node's Errors).
One row, `input`, stays a Python expression evaluated as Tractor submits: the slapcomp's newest
render (`latest:` and the path its Previous Renders shows; the graph takes the newest vN when it
runs), the render ROP's frames, or a typed path.

The ROP network's right-click menu (the Tab menu) has ComfyFarm > Provider > Task > Workflow, as
Nuke's node graph has it (decision 0000): shelf tools the client writes from the farm's menus
into the artist's Houdini preferences. A ROP's own right-click menu has one entry (OPmenu.xml
beside this file, decision 0210), which shows the same tree in a dialog.

Layout of this file:
  the core     the input and the rows, and which nodes are which (unit-tested with a fake hou)
  the form     the workflow's settings as fields, the rows the farm writes from them, the submit check
  the node     creating it, its ComfyFarm folder, and wiring it into the network
  the menu     the right-click menus: pick a workflow, and its node is made
"""

from __future__ import annotations

import json
import os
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
PARM_PREFIX = "cf_p_"             # parm names of the workflow's settings
KINDS = {"string": "string", "text": "string", "int": "int", "float": "float", "bool": "bool", "choice": "choice",
         "output_folder": "folder"}
PUB_PARMS = {"show": "cf_pub_show", "shot": "cf_pub_shot", "step": "cf_pub_step", "template": "cf_pub_template",
             "description": "cf_pub_desc", "dry_run": "cf_pub_dry"}      # the farm's publish keys, as parms
# tractorSubmit runs this user data's Python on each node before it submits (its locals: node, errors), and
# shows a NodeError in the submitting node's Errors. Anything else raised there would stop the submit with a
# traceback, so the hook raises nothing, and a Houdini without the client gets a sentence too.
HOOK_DATA = "tractorSubmitValidate"
NOT_CHECKED = "This node was not checked: " + NOT_LOADED + "."
HOOK = ("try:\n    import comfyfarm_rop\nexcept ImportError:\n    comfyfarm_rop = None\n"
        "if comfyfarm_rop is None:\n    from rdo_houdini.errors import NodeError\n\n"
        "    class ComfyFarmNotLoaded(NodeError):\n        '''" + NOT_CHECKED + "'''\n"
        "    errors.append(ComfyFarmNotLoaded(node))\nelse:\n    comfyfarm_rop.on_submit(node, errors)\n")
CHECK_CALL = "import comfyfarm_rop; comfyfarm_rop.check_node(kwargs['node'])"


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


def _row_error(why: str) -> str:
    text = "".join(c if " " <= c <= "~" and c not in FORBIDDEN else " " for c in why)
    return ERROR + (" ".join(text.split()) or "no input")


def input_row(node) -> str:
    """The `input` row's value: the input, or `error:` and why there is none, for the graph to say
    in Tractor's log (decision 0214). Never empty, never a character the graph refuses. A form the
    farm refused says so here too, should the node be submitted without its check."""
    try:
        problems = _state(node).get("problems")
        if problems:
            return _row_error(f"{node.path()}: " + " ".join(problems))
        return input_value(node)
    except Exception as e:  # noqa: BLE001  any failure must reach the log, not an empty value
        return _row_error(str(e) if isinstance(e, InputError) else f"{node.path()}: {type(e).__name__}: {e}")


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


# ============================================================== the form (decision 0231)
def form_specs(wf: dict) -> list[dict]:
    """The workflow's settings as the node's fields, in the workflow's order: {param, parm, kind,
    label, default, help, choices, min, max}. All but its inputs: the node's Input gives those.
    A number with no default is a text field, so that empty still means the workflow's own."""
    out, used = [], set()
    for p in wf.get("params") or []:
        if p.get("type") in INPUT_TYPES or p.get("takes"):
            continue
        kind = KINDS.get(p.get("type") or "string", "string")
        choices = [str(c) for c in p.get("choices") or []]
        if (kind == "choice" and not choices) or (kind in ("int", "float") and p.get("default") in (None, "")):
            kind = "string"
        parm = PARM_PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", p["name"])
        while parm in used:
            parm += "_"
        used.add(parm)
        needed = p.get("required") and p.get("default") in (None, "")
        tip = p.get("help") or ""
        if kind == "folder" and not p.get("required"):
            tip = (tip + " " if tip else "") + "Empty: the farm picks it, as for any job."
        spec = {"param": p["name"], "parm": parm, "kind": kind, "default": p.get("default"), "help": tip,
                "label": (p.get("label") or p["name"]) + (" *" if needed else "")}
        if kind == "choice":
            spec["choices"] = choices
        for k in ("min", "max"):
            if p.get(k) is not None:
                spec[k] = p[k]
        out.append(spec)
    return out


def field_value(spec: dict, value):
    """A form value (the panel's text, or the workflow's default) as the node's field takes it.
    One that won't do falls back to the default, then to empty. Text is on one line: the graph's
    options are."""
    kind = spec["kind"]
    for v in (value, spec.get("default")):
        if v is None:
            continue
        try:
            if kind == "bool":
                return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
            if kind == "int":
                return int(float(str(v).strip()))
            if kind == "float":
                return float(str(v).strip())
            if kind == "choice":
                if str(v) in spec["choices"]:
                    return str(v)
                continue
            return " ".join(str(v).split("\n")).strip()
        except ValueError:
            continue
    if kind == "choice":
        return spec["choices"][0]
    return {"bool": False, "int": 0, "float": 0.0}.get(kind, "")


def _state(node) -> dict:
    """What the node keeps about itself (user data): its workflow, its fields, what the farm was
    last asked and what it refused. {} for a node that isn't ours, or was made before the form."""
    try:
        got = json.loads(node.userData(USER_DATA) or "{}")
    except (AttributeError, TypeError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _save(node, state: dict) -> None:
    node.setUserData(USER_DATA, json.dumps(state))


def form_values(node, state: dict | None = None) -> tuple[dict, bool, dict]:
    """(settings, Publish when done, the publish's fields), read from the node's form."""
    state = _state(node) if state is None else state
    params = {}
    for spec in state.get("form") or []:
        parm = node.parm(spec["parm"])
        if parm is None:
            continue
        if spec["kind"] == "bool":
            params[spec["param"]] = bool(parm.eval())
        elif spec["kind"] in ("int", "float"):
            params[spec["param"]] = parm.eval()
        else:
            params[spec["param"]] = _eval(node, spec["parm"])
    on = node.parm("cf_publish")
    if on is None or not on.eval():
        return params, False, {}
    pub = {}
    for key, name in PUB_PARMS.items():
        parm = node.parm(name)
        if parm is None:
            continue
        value = bool(parm.eval()) if key == "dry_run" else _eval(node, name)
        if value:
            pub[key] = value
    return params, True, pub


def write_rows(node, pairs: list) -> None:
    """The node's Graph Options rows: `input` first (its value is the expression, set once when
    the node is made), then the farm's. First, so the expression's row never moves when Publish
    when done adds or drops rows."""
    rows = [["input", None]] + [list(p) for p in pairs]
    node.parm("graphOptions").set(len(rows))
    for i, (name, value) in enumerate(rows):
        node.parm(f"graphOptionName_{i}").set(name)
        if value is not None:
            node.parm(f"graphOptionValue_{i}").set(value)


def refresh(node) -> list[str]:
    """Write the node's rows from its form, as the farm writes them, and return what the farm
    refuses in it, in sentences. With the farm away, rows that still match the form stand."""
    state = _state(node)
    params, publish_on, pub = form_values(node, state)
    asked = {"params": params, "publish": publish_on, "publish_params": pub}
    try:
        got = farm.dispatch_options(state["workflow"], params, publish=publish_on, publish_params=pub,
                                    show=pub.get("show"))
    except farm.FarmError as e:
        if state.get("asked") == asked and not state.get("problems"):
            return []
        return [f"{node.path()}: the farm can't be reached ({e}), and this node's form changed since the farm "
                f"last wrote its options. Submit again once the farm answers."]
    problems = [p["text"] for p in got.get("problems") or []]
    if not got.get("ok") and not problems:
        problems = ["The farm refused this node's options."]
    # Refused: only the workflow's row stays, and the input row says why (input_row), so a job that got
    # submitted anyway fails with that sentence and not with half its settings.
    write_rows(node, (got.get("pairs") or []) if not problems else [["workflow", state["workflow"]]])
    state.update(asked=asked, problems=problems, options=got.get("options") or "")
    _save(node, state)
    return problems


def submit_problems(node) -> list[str]:
    """What stops this node from being submitted, in sentences: what the farm refuses in its form,
    and an input it can't work out. [] for a node made before the form (it has no fields to read)."""
    if "form" not in _state(node):
        return []
    problems = refresh(node)
    try:
        input_value(node)
    except InputError as e:
        problems.append(str(e))
    return problems


_errors: dict = {}


def node_error(node, text: str):
    """The sentence as Rodeo's NodeError (its docstring is the message's template), which
    tractorSubmit shows in the submitting node's Errors with a link to this node."""
    if "class" not in _errors:
        try:
            from rdo_houdini.errors import NodeError
        except ImportError:                      # no pipeline here: what tractorSubmit reads of one
            class NodeError(Exception):
                def __init__(self, node, *args):
                    self.node, self.shortMessage = node, (self.__doc__ or "{}").format(*args)
                    super().__init__(self.shortMessage)

        class ComfyFarmError(NodeError):
            """{}"""
        _errors["class"] = ComfyFarmError
    return _errors["class"](node, text)


def on_submit(node, errors: list | None = None) -> list[str]:
    """tractorSubmit's check of the node (its `tractorSubmitValidate` user data calls this), and
    the Check button's: the rows are written from the form, and each problem goes to `errors` as
    a NodeError. Nothing is raised: the submit would stop with a traceback."""
    try:
        problems = submit_problems(node)
    except Exception as e:  # noqa: BLE001
        problems = [f"{node.path()}: ComfyFarm couldn't check this node ({type(e).__name__}: {e}). "
                    f"Tell the farm's admins."]
    if errors is not None:
        errors.extend(node_error(node, text) for text in problems)
    return problems


# ============================================================== the node (needs Houdini)
def _field(hou, spec: dict, value):
    kind, name, label, tip = spec["kind"], spec["parm"], spec["label"], spec.get("help") or None
    v = field_value(spec, value)
    if kind == "bool":
        return hou.ToggleParmTemplate(name, label, default_value=v, help=tip)
    if kind in ("int", "float"):
        make, cast = (hou.IntParmTemplate, int) if kind == "int" else (hou.FloatParmTemplate, float)
        limits = {}
        if spec.get("min") is not None:
            limits.update(min=cast(spec["min"]), min_is_strict=True)
        if spec.get("max") is not None:
            limits.update(max=cast(spec["max"]), max_is_strict=True)
        return make(name, label, 1, default_value=(v,), help=tip, **limits)
    if kind == "choice":
        return hou.MenuParmTemplate(name, label, spec["choices"], spec["choices"],
                                    default_value=spec["choices"].index(v), help=tip)
    if kind == "folder":
        return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip,
                                      string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Directory)
    return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip)


def _publish_fields(hou, wf: dict, options: dict, values: dict, on: bool) -> list:
    """Publish when done and its fields, as the panel's form has them (the farm's publish keys).
    A workflow the farm can't publish says so in their place."""
    why = options.get("why") if wf.get("publish") else "the farm has no publish for this workflow's result"
    if why:
        return [hou.LabelParmTemplate("cf_pub_why", "Publish when done", column_labels=(f"Not available: {why}",))]
    toggle = hou.ToggleParmTemplate("cf_publish", "Publish when done", default_value=bool(on),
                                    help="A Nuke template rendered with the frames on Tractor (Daiquiri), with a "
                                         "daily in Artist Review, once the AI job is done.")
    steps = [str(s) for s in options.get("steps") or []]
    keys = [str(k) for k in options.get("templates") or []]
    labels = [(options.get("labels") or {}).get(k) or PanelModel.template_label(k) for k in keys]
    want = values.get("template") if values.get("template") in keys else options.get("template")
    fields = [
        hou.StringParmTemplate("cf_pub_show", "Show", 1, default_value=(str(values.get("show") or ""),),
                               help="Empty: the show of the input's path."),
        hou.StringParmTemplate("cf_pub_shot", "Shot", 1, default_value=(str(values.get("shot") or ""),),
                               help="Empty: the shot of the input's path."),
        hou.StringParmTemplate("cf_pub_step", "Step", 1, default_value=(str(values.get("step") or ""),),
                               menu_items=steps, menu_labels=steps, menu_type=hou.menuType.StringReplace,
                               help="Empty: the workflow's own step."),
        (hou.MenuParmTemplate("cf_pub_template", "Nuke template", keys, labels,
                              default_value=keys.index(want) if want in keys else 0) if keys else
         hou.StringParmTemplate("cf_pub_template", "Nuke template", 1, default_value=("",),
                                help="Empty: the workflow's first template.")),
        hou.StringParmTemplate("cf_pub_desc", "Description", 1, default_value=(str(values.get("description") or ""),),
                               help="Empty: " + (options.get("description") or "Auto Publish")),
        hou.ToggleParmTemplate("cf_pub_dry", "Dry run",
                               default_value=bool(options.get("dry_run") or values.get("dry_run")),
                               help="Daiquiri checks it, nothing goes to Tractor."),
    ]
    for t in fields:
        t.setConditional(hou.parmCondType.HideWhen, "{ cf_publish == 0 }")
    return [toggle] + fields


def _folder(hou, workflow_label: str, mode: str, rop: str, path: str, settings: tuple = (), publish: tuple = ()):
    """The ComfyFarm folder, top to bottom as the panel's form: the workflow, its input, its
    settings, Publish when done, and Check."""
    simple = getattr(getattr(hou, "folderType", None), "Simple", None)

    def section(name: str, label: str, items):
        kw = {"folder_type": simple} if simple is not None else {}
        return hou.FolderParmTemplate(name, label, parm_templates=tuple(items), **kw)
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
    parts = [wf_t, section("cf_f_input", "Input", (menu, rop_t, path_t))]
    if settings:
        parts.append(section("cf_f_settings", "Settings", settings))
    if publish:
        parts.append(section("cf_f_publish", "Publish", publish))
    parts.append(hou.ButtonParmTemplate(
        "cf_check", "Check", script_callback=CHECK_CALL, script_callback_language=hou.scriptLanguage.Python,
        help="What Tractor's submit would refuse in this node, said now: its settings, its input, its publish."))
    return section("comfyfarm", "ComfyFarm", parts)


def _arrange(group, form) -> None:
    """The node as the artist sees it: the form first, and the pipeline's Graph folder (the graph's
    path and its option rows, which the farm writes) hidden. A Houdini that won't do one of them
    still gets the form, below the rest."""
    try:
        group.insertBefore(group.findIndicesForFolder("Context"), form)
    except Exception:  # noqa: BLE001  hou.OperationFailed, or a node with no Context folder
        group.append(form)
    try:
        group.hideFolder("Graph", True)
    except Exception:  # noqa: BLE001
        for name in ("graphName", "graphOptions"):
            try:
                group.hide(name, True)
            except Exception:  # noqa: BLE001  the rows stay in sight: the node works as before
                pass


def summary(node) -> str:
    """What the Check button says when nothing stops the node."""
    state = _state(node)
    _params, publish_on, pub = form_values(node, state)
    lines = [f"{state.get('label') or state.get('workflow')} is ready: Tractor submits it with the renders.",
             f"Input: {input_value(node)}"]
    if publish_on:
        dry = " (dry run: nothing goes to Tractor)" if pub.get("dry_run") else ""
        lines.append("Publish when done: yes" + (f", step {pub['step']}" if pub.get("step") else "") + dry)
    elif node.parm("cf_publish") is not None:
        lines.append("Publish when done: no")
    return "\n".join(lines)


def check_node(node) -> list[str]:
    """The node's Check button: what Tractor's submit would refuse, said now."""
    hou = H._hou()
    problems = on_submit(node)
    if problems:
        hou.ui.displayMessage("\n\n".join(problems), title="ComfyFarm", severity=hou.severityType.Warning)
    else:
        hou.ui.displayMessage(summary(node), title="ComfyFarm")
    return problems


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
    """A ComfyFarm dispatch node for the workflow: its form filled from `raw` (the panel's form),
    its rows written by the farm, wired from `anchor` (or the selected node). Returns (node, how
    it is wired, and what its form still needs). ValueError when the workflow can't run from the
    farm's graph at all: no node then."""
    hou = H._hou()
    raw = dict(raw or {})
    pub = dict(pub_values or {})
    params = {k: v for k, v in raw.items() if k != input_param}
    got = farm.dispatch_options(wf["name"], params, publish=publish_on, publish_params=pub if publish_on else {},
                                show=pub.get("show") if publish_on else None)
    if not got.get("workflow") or not got.get("graph"):
        raise ValueError(" ".join(p["text"] for p in got.get("problems") or []) or "The farm refused the options.")
    label = (got.get("workflow") or {}).get("label") or wf.get("label") or wf["name"]
    options = {}
    if wf.get("publish"):
        try:
            options = farm.publish_options(wf["name"])
        except farm.FarmError as e:
            options = {"why": str(e)}
        if not pub:
            pub = PanelModel.publish_prefill(None, PanelModel.rdo_context(), options)
    if anchor is None and parent is None:       # the panel's Create node: after the selected node
        picked = [n for n in hou.selectedNodes() if n.parent() is not None]
        anchor = picked[0] if picked else None
    parent = parent or (anchor.parent() if anchor is not None else hou.node("/out"))
    node = parent.createNode(GRAPH_TYPE, _unique(parent, node_name(wf["name"])))
    node.parm("graphName").set(got["graph"])
    one = any(p.get("name") == input_param and p.get("takes") == "image" for p in wf.get("params") or [])
    mode, rop, path = mode_for(raw, source, input_param, one_image=one)
    specs = form_specs(wf)
    group = node.parmTemplateGroup()
    _arrange(group, _folder(hou, label, mode, rop, path,
                            settings=tuple(_field(hou, s, raw.get(s["param"])) for s in specs),
                            publish=tuple(_publish_fields(hou, wf, options, pub, publish_on))))
    node.setParmTemplateGroup(group)
    _save(node, {"workflow": wf["name"], "label": label,
                 "form": [{k: s[k] for k in ("param", "parm", "kind")} for s in specs]})
    node.setUserData(HOOK_DATA, HOOK)
    write_rows(node, [["workflow", wf["name"]]])
    node.parm("graphOptionValue_0").setExpression(INPUT_EXPR, hou.exprLanguage.Python)
    problems = refresh(node)                    # the rows, from the form as the node has it
    node.setComment(f"ComfyFarm: {label}")
    how = wire(node, anchor) if anchor is not None else "not wired: connect it between the renders and Tractor"
    if problems:
        how += ". Its form still needs: " + " ".join(problems)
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


# ---- the ROP network's own right-click menu (the Tab menu), as Nuke's node graph has it (decision 0000)
TOOLS_FILE = "comfyfarm_workflows.shelf"
TOOL_PREFIX = "comfyfarm_wf_"
MENU = "ComfyFarm"
_WORKFLOW = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")       # a workflow's name, as the farm writes them
_menu_written: dict = {}


def menu_tools(tree: list | None, workflows: list[dict]) -> list[dict]:
    """One Tab-menu tool for each workflow the farm offers, in the menus' order: {name, label,
    submenu, workflow}, the submenu ComfyFarm/Provider/Task as Nuke's. One the show may not use
    is listed and says why when picked. Without the farm's menus (an older farm): by name."""
    def part(text) -> str:
        return " ".join(str(text).replace("/", "-").split())           # a / would open another level
    found = []
    if tree is None:
        found = [(w["name"], part(w.get("label") or w["name"]), MENU) for w in workflows if w.get("enabled", True)]
    for p in tree or []:
        for t in p.get("tasks") or []:
            for w in t.get("workflows") or []:
                if w.get("enabled", True):
                    found.append((w["name"], part(PanelModel.workflow_text(w)),
                                  "/".join((MENU, part(PanelModel.provider_text(p)), part(t["label"])))))
    out, used = [], set()
    for workflow, label, submenu in found:
        if not _WORKFLOW.match(str(workflow)):
            continue                            # it goes into the tool's script as it is
        name = TOOL_PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", workflow)
        while name in used:                     # a workflow under two tasks: a tool for each
            name += "_"
        used.add(name)
        out.append({"name": name, "label": label, "submenu": submenu, "workflow": workflow})
    return out


def tools_xml(tools: list[dict]) -> str:
    """The tools as a .shelf file: each in the Tab menu of ROP networks, under its submenu."""
    from xml.sax.saxutils import escape, quoteattr
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             "<!-- Written by ComfyFarm from the farm's menus, and written again when they change: "
             "edits here are lost. -->",
             "<shelfDocument>"]
    for t in tools:
        lines += [f'  <tool name={quoteattr(t["name"])} label={quoteattr(t["label"])}>',
                  '    <toolMenuContext name="network">',
                  "      <contextNetType>ROP</contextNetType>",
                  "    </toolMenuContext>",
                  f"    <toolSubmenu>{escape(t['submenu'])}</toolSubmenu>",
                  '    <script scriptType="python"><![CDATA[import comfyfarm_rop',
                  f"comfyfarm_rop.add_from_tab({json.dumps(t['workflow'])}, kwargs)]]></script>",
                  "  </tool>"]
    return "\n".join(lines + ["</shelfDocument>", ""])


def write_menu(tree: list | None, workflows: list[dict], folder: str | None = None) -> tuple[str, int]:
    """Write the farm's workflows as Tab-menu tools into the artist's Houdini preferences and load
    them into this session: (the file, how many). Houdini loads every .shelf in a toolbar folder
    on its path as it starts, so the menu is there next time too, as it was last written. A
    workflow the farm dropped stays in the menu until Houdini restarts, and says so when picked."""
    hou = H._hou()
    tools = menu_tools(tree, workflows)
    text = tools_xml(tools)
    folder = folder or os.path.join(hou.homeHoudiniDirectory(), "toolbar")
    path = os.path.join(folder, TOOLS_FILE)
    if _menu_written.get(path) == text:
        return path, len(tools)                 # this session has it already
    os.makedirs(folder, exist_ok=True)
    try:
        with open(path, encoding="utf-8") as fh:
            same = fh.read() == text
    except OSError:
        same = False
    if not same:
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(path + ".tmp", path)
    hou.shelves.loadFile(path)
    _menu_written[path] = text
    return path, len(tools)


def _warn(text: str):
    hou = H._hou()
    hou.ui.displayMessage(text, title="ComfyFarm", severity=hou.severityType.Warning)


def refresh_menu(kwargs: dict | None = None):
    """ComfyFarm > Refresh the workflows menu, and the menu's own first entry: ask the farm for
    its menus for the session's show, and write them as the ROP network's right-click menu."""
    hou = H._hou()
    try:
        workflows = farm.workflows()
        tree = PanelModel(client=farm).load_catalog(PanelModel.rdo_context().get("show"))
        _path, count = write_menu(tree, workflows)
    except farm.FarmError as e:
        return _warn(f"The farm can't be reached: {e}")
    except OSError as e:
        return _warn(f"The menu couldn't be written into your Houdini preferences: {e}")
    hou.ui.setStatusMessage(f"ComfyFarm: {count} workflows in the ROP network's right-click menu, under {MENU}.")
    return count


def catalog_loaded(tree: list | None, workflows: list[dict]) -> None:
    """The panel has the farm's menus: the right-click menu follows them. Never the panel's problem."""
    try:
        write_menu(tree, workflows)
    except Exception:  # noqa: BLE001  a read-only preferences folder, a Houdini without shelves
        pass


def _tab_anchor(kwargs: dict, parent):
    """The node the new one goes after: the one whose output the menu was opened on, else the
    ROP selected in that network, as Nuke connects a new node to the selected one."""
    for node, _index in kwargs.get("inputs") or []:
        if node is not None:
            return node
    name = kwargs.get("inputnodename")
    if name and parent is not None and parent.node(name) is not None:
        return parent.node(name)
    hou = H._hou()
    for node in hou.selectedNodes():
        if parent is not None and node.parent() is not None and node.parent().path() == parent.path() \
                and kind(node) != TRACTOR:
            return node
    return None


def add_from_tab(name: str, kwargs: dict | None = None):
    """A workflow picked in the ROP network's right-click menu (ComfyFarm > Provider > Task >
    Workflow): its node, wired after the node the menu was opened from (or the selected ROP), else
    left where the menu was opened. Nothing is asked: the node is the form (decision 0231), and
    says what it still needs."""
    hou = H._hou()
    kwargs = kwargs or {}
    pane = kwargs.get("pane")
    try:
        parent = pane.pwd() if pane is not None else None
    except Exception:  # noqa: BLE001  a pane that isn't a network editor
        parent = None
    parent = parent or hou.node("/out")
    anchor = _tab_anchor(kwargs, parent)
    if anchor is not None and kind(anchor) == TRACTOR:
        return _warn("The AI node goes between the renders (or the slapcomp) and the Tractor node: open the "
                     "menu on the slapcomp's or the merge's output.")
    try:
        workflows = farm.workflows()
        tree = PanelModel(client=farm).load_catalog(PanelModel.rdo_context().get("show"))
    except farm.FarmError as e:
        return _warn(f"The farm can't be reached: {e}")
    entry = PanelModel.entry(tree, name)[2]
    if entry is not None and not entry.get("allowed", True):
        return _warn(entry.get("reason") or "The farm's policy refuses it.")
    wf = next((w for w in workflows if w["name"] == name), None)
    if wf is None:
        return _warn(f"The farm has no workflow {name} any more. It leaves this menu when Houdini restarts.")
    raw = {}
    if anchor is not None and takes_one_image(wf):         # one image: the render's frame at the playbar's
        rop = anchor if kind(anchor) not in PASS_THROUGH + SUBMITTERS else render_rop(anchor)
        frames = H.node_sequence(rop, int(hou.frame())) if rop is not None else None
        if frames:
            raw["input"] = frames
    try:
        made, how = create(wf, raw=raw, input_param="input", anchor=anchor, parent=parent)
    except ValueError as e:
        return _warn(f"Couldn't create the node: {e}")
    try:
        if anchor is None and pane is not None:
            made.setPosition(pane.cursorPosition())
        made.setSelected(True, clear_all_selected=True)   # its form shows in the parameters
    except Exception:  # noqa: BLE001  where it stands is a nicety
        pass
    hou.ui.setStatusMessage(f"ComfyFarm: {made.name()} ({how})")
    return made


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
