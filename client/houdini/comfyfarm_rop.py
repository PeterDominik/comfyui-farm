"""Houdini's AI Farm dispatch node (decision 0092): a farm workflow in a ROP network, run by
Tractor after the renders, through the farm's Houdini graph (graphs/comfyfarm_houdini, decision
0198; Daiquiri's comfyfarm_trigger is left as it is).

The node is Rodeo's own dispatch_graph_rdo: tractorSubmit only submits nodes of its own types,
and gives each dispatch node a Tractor job that waits (--afterjids) for the jobs of the nodes
above it. So where the node is wired decides when the AI job runs:

  renders -> merge -> dispatch_nuke_rdo -> AI Farm -> tractor_rdo     after the slapcomp
  renders -> merge -> dispatch_nuke_rdo -\\
                  \\-> AI Farm ---------+-> merge -> tractor_rdo       beside it, after the renders

The node is a form (decision 0231): its AI Farm folder has the input, the workflow's other inputs
(a reference, a mask, a body's cache: decision 0277), the workflow's settings as fields, and Publish
when done, as the panel's submission form has them. Every input is A placeholder or A path (decision
0290), each with its own context: Current, the pipeline's Context folder, which sits above the form,
or Custom, a show and an asset, sequence or shot of its own. The pipeline's Graph
folder (the graph's path and its option rows) is hidden: the farm writes those rows from the form
(POST /api/v1/automates/dispatch, the same rules and writer as a Daiquiri Automate's) when the
node is made, when its Check button is pressed, and when Tractor submits (tractorSubmit runs the
node's `tractorSubmitValidate` user data first, and shows what it refuses in the node's Errors).
Plan only gives the graph its --dryRun: the job looks up its input, asks the farm, and queues nothing.
One row, `input`, stays a Python expression evaluated as Tractor submits: a placeholder for a
publish, or a typed path.

The Input "A placeholder" (decision 0233) stands for a publish, as a PlaceholderRdo does in Nuke: its
type and name in the node's own context (or the input's Custom one), and a version rule (Latest, Latest
Approved, Manual). The node writes the graph a reference in words, and the graph job looks the version up
when it starts (graphs/comfyfarm_houdini, decision 0230): the Input's in its `input` row, another input's
in the --params the farm writes (decision 0290). A wire then only says which jobs run first.
A fourth rule, From the job above (decision 0234), is the version those jobs make in this very
submit: the node tells the graph the submit's Houdini workfile, which the pipeline publishes anew
for each submit and hands to the slapcomp's job, and the newest version there was at the submit.
A node made after a slapcomp starts that way with its Publish left empty (decision 0237): the job
takes whatever precomp that slapcomp publishes in this submit, found by the workfile alone, so
nothing on the node has to be kept in step with the slapcomp's template. The node reads nothing
off the nodes above it any more: not the slapcomp's Previous Renders (the Auto input did, and it
names what the artist last looked at), not a render node's image path (The render ROP's frames
did, and Rodeo's USD render nodes carry none). A wire only says which jobs run first.

Where the farm's own publish graph publishes the node's destination (decision 0328), Publish when done
has no Nuke template: the outputs in a line, Dispatch template as a tick of its own, and "Outputs and
template…", which opens the panel's own fields for both (comfyfarm_panel.publish_more_dialog), as
Nuke's AI Farm node does (decision 0327). What they ask is kept in the node's user data and goes into
the rows the farm writes; the rules are comfyfarm_publish's, the panel's own.

The ROP network's right-click menu (the Tab menu) has AI Farm > Provider > Task > Workflow, as
Nuke's node graph has it (decision 0232): shelf tools the client writes from the farm's menus
into the artist's Houdini preferences. A ROP's own right-click menu has one entry (OPmenu.xml
beside this file, decision 0210), which shows the same tree in a dialog.

Layout of this file:
  the core     the input and the rows, and which nodes are which (unit-tested with a fake hou)
  a publish    the input as a publish: the pipeline's lookups, the reference, what it reads now
  the form     the workflow's settings as fields, the rows the farm writes from them, the submit check
  the node     creating it, its AI Farm folder, and wiring it into the network
  the menu     the right-click menus: pick a workflow, and its node is made
"""

from __future__ import annotations

import getpass
import json
import os
import re
import textwrap
import time
from functools import partial

import comfyfarm_client as farm
import comfyfarm_houdini as H
import comfyfarm_inputs as CI
import comfyfarm_publish as CP    # a publish by the farm's own graph: its outputs, Dispatch template (decision 0328)
from comfyfarm_panel import PanelModel

GRAPH_TYPE = "rdo::dispatch_graph_rdo"
SLAPCOMP, TRACTOR = "dispatch_nuke_rdo", "tractor_rdo"
PRECOMP = "precomp"                             # the type a slapcomp publishes its result as
# A slapcomp in asset review hands its job the files to review and not the submit's Houdini workfile
# (tractorSubmit.hda.DispatchNuke.getPublishedFilesToApprove), so its precomp carries no mark of the submit.
ASSET_REVIEW = "assetReviewModePublishedFilesToApprove"
ANY_LABEL = "(whatever the slapcomp above publishes)"          # the Publish field left empty, in its menu
SUBMITTERS = ("tractor_rdo", "dispatch_graph_rdo", "dispatch_nuke_rdo", "dispatch_houdini_rdo", "dispatch_daily_rdo")
PASS_THROUGH = ("merge", "null", "switch", "subnet", "output")     # tractorSubmit's connection nodes, but Fetch
INPUT_MODES = ("publish", "path")
# "A placeholder", as a PlaceholderRdo is in Nuke: it stands for a publish, and the version is found when the
# job runs. Its token stays `publish`, which nodes already made and the graph's reference say.
INPUT_LABELS = ("A placeholder", "A path")
# Inputs a node made before decision 0237 can still say, each with why it went. All three read something off
# the nodes above. Two read the precomp named in the slapcomp's Previous Renders, the newest version folder of
# it: a slapcomp whose template writes another name was read as an older precomp of another template, without
# a word. The third read a render node's image path, which Rodeo's USD render nodes don't carry.
PREVIOUS_RENDERS = "it read the precomp named in the slapcomp's Previous Renders, which can be another template's"
REMOVED = {"auto": ("Auto", PREVIOUS_RENDERS), "slapcomp": ("The slapcomp's newest render", PREVIOUS_RENDERS),
           "render": ("The render ROP's frames", "it read the image path off the render node, which not every "
                                                 "render node carries, and a placeholder reads the same render "
                                                 "once it is published")}
# A publish as the input (decision 0233): which one, and which of its versions the job reads when it starts.
# From the job above (decision 0234) is the version the jobs this node is wired after make in this submit.
RULES = ("latest", "approved", "manual", "job")
RULE_LABELS = ("Latest", "Latest Approved", "Manual", "From the job above")
PLAIN = re.compile(r"^[A-Za-z0-9_.-]+$")       # a word the graph's reference can carry
FRAMES = ("first", "middle", "last", "number")
FRAME_LABELS = ("The first frame", "The middle frame", "The last frame", "A frame number")
UNFINISHED, GONE, APPROVED = ("ip",), ("omt", "del", "void"), ("apr", "psh", "fin")    # ShotGrid's statuses
# The input row's expression. Whatever goes wrong in it reaches the graph as `error:` and why: Tractor's
# submit reads a failed expression as an empty value, which the graph's parser rejects with no word of why.
NOT_LOADED = "the AI Farm client is not loaded in this Houdini. Run install_for_me.py and restart Houdini"
INPUT_EXPR = ("try:\n    import comfyfarm_rop\nexcept Exception:\n    return 'error:" + NOT_LOADED + "'\n"
              "return comfyfarm_rop.input_row(hou.pwd())")
ERROR = "error:"
FORBIDDEN = "\"'$`\\;|&<>{}"     # as the farm's Daiquiri options (comfyfarm.shotgrid.automate)
USER_DATA = "comfyfarm"
PARM_PREFIX = "cf_p_"             # parm names of the workflow's settings
# A workflow's other image inputs, as path fields (decision 0277): what the farm takes in one, as the panel's.
FILE_TIP = ("A path, as the farm takes it: a file (/path/ref.1001.exr), or a sequence or movie with its frame "
            "after it (/path/x.%04d.exr 1001). It is read as it is when the job starts.")
KINDS = {"string": "string", "text": "string", "int": "int", "float": "float", "bool": "bool", "choice": "choice",
         "output_folder": "folder"}
PUB_PARMS = {"show": "cf_pub_show", "shot": "cf_pub_shot", "kind": "cf_pub_kind", "step": "cf_pub_step",
             "template": "cf_pub_template", "description": "cf_pub_desc",
             "dry_run": "cf_pub_dry"}      # the farm's publish keys, as parms
# Publish to, when it isn't the node's Context: the Type menu, as Rodeo's own nodes order it (decision 0246).
PUB_KINDS = (("asset", "Asset"), ("sequence", "Sequence"), ("shot", "Shot"))
HERE_PARM = "cf_pub_here"         # Publish to the node's Context: the one context, the Context folder's
# A publish by the farm's own graph (decision 0328). Two hidden toggles the node sets, which the rows' conditions
# read: the destination's show is one the graph publishes to, and the farm dispatches templates.
GRAPH_PARM, OFFERED_PARM = "cf_pub_graph", "cf_dsp_offered"
DISPATCH_PARMS = ("cf_dsp", "cf_dsp_said")      # Dispatch template's section of the node (decision 0334)


def _parm_name(t) -> str:
    """A parm template's name (hou's is a method)."""
    return t.name() if callable(getattr(t, "name", None)) else str(getattr(t, "name", ""))
ROAD_CALL = "import comfyfarm_rop; comfyfarm_rop.pub_road(kwargs['node'])"
MORE_CALL = "import comfyfarm_rop; comfyfarm_rop.publish_more(kwargs['node'])"
NO_TEMPLATE = "none picked: press Outputs and template…"
# Said in Outputs and template… where the node names no shot or asset (decision 0333): Show and Publish to are the
# node's own parameters, not that window's. {why}: what its input, which the farm reads one from then, gave.
NOWHERE = ("This node names no shot or asset to publish to: neither its Publish to nor its Context does, and {why}. "
           "Name one on the node, or give it its input, and open this window again: the templates offered are the "
           "ones that shot or asset can reach.")
_host = None                      # what asks the farm for the node's dialog (the panel's Host), once made
ENTITY_KEEP = 60                  # seconds a show's ShotGrid entities are kept for the Name menu
_entities: dict = {}
# tractorSubmit runs this user data's Python on each node before it submits (its locals: node, errors), and
# shows a NodeError in the submitting node's Errors. Anything else raised there would stop the submit with a
# traceback, so the hook raises nothing, and a Houdini without the client gets a sentence too.
HOOK_DATA = "tractorSubmitValidate"
NOT_CHECKED = "This node was not checked: " + NOT_LOADED + "."
HOOK = ("try:\n    import comfyfarm_rop\nexcept ImportError:\n    comfyfarm_rop = None\n"
        "if comfyfarm_rop is None:\n    from rdo_houdini.errors import NodeError\n\n"
        "    class ComfyFarmNotLoaded(NodeError):\n        '''" + NOT_CHECKED + "'''\n"
        "    errors.append(ComfyFarmNotLoaded(node))\nelse:\n    comfyfarm_rop.on_submit(node, errors)\n")
# Rodeo's submit dialog shows an error's text as it comes, in a box that doesn't wrap: a problem on one line
# ran off its edge, with what to do about it out of sight. So a problem goes to it on lines this long at most.
ERROR_WIDTH = 110
CHECK_CALL = "import comfyfarm_rop; comfyfarm_rop.check_node(kwargs['node'])"
READS_CALL = "import comfyfarm_rop; comfyfarm_rop.show_reads(kwargs['node'])"
MENU_SCRIPT = ("try:\n    import comfyfarm_rop\n    return comfyfarm_rop.{}(kwargs['node'])\n"
               "except Exception:\n    return []")                 # a field's menu: a function's body, never raising
# Every input is A placeholder or A path (decision 0290): the main one is the node's Input, with the field names
# nodes made before have; each other input has its own section, its path the workflow's field (cf_p_<name>) and
# its placeholder's fields cf_x_<name>_<field>. A field's menu and callback name the input they are of.
MAIN = {"param": None, "label": "Input", "mode": "cf_input", "path": "cf_path", "pre": "cf_in_"}
OTHER_PREFIX = "cf_x_"
READS_FOR = "import comfyfarm_rop; comfyfarm_rop.show_reads(kwargs['node'], which={!r})"
MENU_FOR = ("try:\n    import comfyfarm_rop\n    return comfyfarm_rop.{}(kwargs['node'], {!r})\n"
            "except Exception:\n    return []")
# A placeholder's context (decision 0290), as a PlaceholderRdo's in Nuke: Current is the node's Context folder,
# as Houdini set it; Custom is a show and an asset, a sequence or a shot of the input's own.
CONTEXTS = ("current", "custom")
CONTEXT_LABELS = ("Current", "Custom")
SHOWS_KEEP = 300                  # seconds the farm's list of shows is kept for the Show menus
_shows: dict = {}
# A placeholder's name, one row per token of its type's naming template (decision 0298), as PlaceholderRdo has it:
# `<pre>flow` (hidden) holds the Type's flow as the pipeline says it, {type, template, tokens, mandatory}, and
# `<pre>tok_<token>` each token. A node made before has no `<pre>flow`: its Publish field is the name, as before.
FLOW, TOKEN = "flow", "tok_"
TYPE_CALL = "import comfyfarm_rop; comfyfarm_rop.type_changed(kwargs['node'])"
TYPE_FOR = "import comfyfarm_rop; comfyfarm_rop.type_changed(kwargs['node'], {!r})"
TOKEN_MENU = ("try:\n    import comfyfarm_rop\n    return comfyfarm_rop.token_menu(kwargs['node'], {!r}, {!r})\n"
              "except Exception:\n    return []")
# A path on an input of one image: which frame of a sequence or movie (decision 0296), sent after the path.
PATH_FRAMES = ("typed",) + CI.FRAMES
PATH_FRAME_LABELS = ("As typed after the path",) + tuple(CI.FRAME_LABELS[f] for f in CI.FRAMES)
# A file input's path, as the farm takes it (decision 0264).
GEO_TIP = ("A path, as the farm takes it: a file (/path/garment.usd), or a cache's frames (/path/body.%04d.usd "
           "1001-1100). It is read as it is when the job starts.")


class InputError(ValueError):
    """Why the node has no input to give the farm, as the artist reads it."""


class NoMark(InputError):
    """The Publish is left empty and no submit is running: the submit's Houdini workfile, which is
    what finds the publish, is only there while Tractor submits. `reference` is the row without it."""

    def __init__(self, text: str, reference: str = ""):
        super().__init__(text)
        self.reference = reference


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


def takes_input(node) -> bool:
    """The node has an Input: its workflow takes one (decision 0277). A node made before says so too."""
    return _state(node).get("input", GRAPH_INPUT) is not None


def input_value(node) -> str:
    """The `input` row, when Tractor submits: as the node's AI Farm folder says. `none` for a workflow
    that takes no input: the graph's --inputParam none leaves it out."""
    if not takes_input(node):
        return NO_INPUT
    mode = _eval(node, "cf_input") or "publish"
    if mode in REMOVED:
        label, why = REMOVED[mode]
        raise InputError(f"{node.path()}: its Input is {label}, which the farm no longer has: {why}. Set Input to "
                         f"A placeholder. After a slapcomp, Version From the job above with the Publish left empty "
                         f"takes whatever that slapcomp publishes. For a render, pick its Type and its Publish.")
    if mode == "path":
        value = _eval(node, "cf_path")
        if not value:
            raise InputError(f"{node.path()}: Input is A path, and the path is empty. Type the frames "
                             f"(path.%04d.exr 1001-1100) or set Input to A placeholder.")
        return check(path_frame(node, MAIN, value), node.path())
    return check(publish_reference(node), node.path())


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
    return "aifarm_" + (re.sub(r"[^A-Za-z0-9_]", "_", workflow or "") or "ai")


def mode_for(raw: dict, input_param: str | None) -> tuple[str, str]:
    """(Input, path) for a new node, from the panel's form: a path in its input field, typed or
    taken From selected, is A path as it stands. With none the node has no Input yet, and starts
    as a placeholder (`start`)."""
    typed = str(raw.get(input_param) or "").strip() if input_param else ""
    if typed.startswith(CI.PREFIX):
        return "publish", ""          # the panel's placeholder (decision 0297): create() fills its rows
    return ("path", typed) if typed else ("", "")


def other_slot(spec: dict) -> dict:
    """Another input of the workflow, as the node has it (decision 0290): {param, label, mode, path, pre,
    required, takes}. Its path is its field of the form; its placeholder's fields start with `pre`."""
    base = spec["parm"][len(PARM_PREFIX):] if spec["parm"].startswith(PARM_PREFIX) else spec["parm"]
    pre = f"{OTHER_PREFIX}{base}_"
    return {"param": spec["param"], "label": str(spec.get("label") or spec["param"]).rstrip(" *"),
            "mode": pre + "mode", "path": spec["parm"], "pre": pre, "required": bool(spec.get("required")),
            "takes": spec.get("takes"), "file_takes": spec.get("file_takes")}


def slots(node) -> list[dict]:
    """The node's inputs, each A placeholder or A path: its Input, then the workflow's others in its order.
    A node made before decision 0290 has its other inputs as plain paths: they are none of these."""
    return ([MAIN] if takes_input(node) else []) + [other_slot(s) for s in _state(node).get("form") or []
                                                     if s.get("input")]


def _slot(node, which: str | None = None) -> dict:
    """The input a field is of: its param's name, None for the node's Input."""
    if not which:
        return MAIN
    for spec in _state(node).get("form") or []:
        if spec.get("input") and spec["param"] == which:
            return other_slot(spec)
    raise InputError(f"{node.path()} has no input {which}.")


def _at(node, slot: dict) -> str:
    """How a sentence about an input starts: the node, and which input when it isn't the node's Input."""
    return f"{node.path()}: " + ("" if slot["param"] is None else f"{slot['label']}: ")


def _mode(node, slot: dict) -> str:
    """publish (A placeholder) or path. A node made before has its other inputs as paths."""
    if node.parm(slot["mode"]) is None:
        return "publish" if slot["param"] is None else "path"
    return _eval(node, slot["mode"]) or "publish"


def _given(node, slot: dict) -> bool:
    """The input names something: a path, or a placeholder with a Type or a Publish."""
    if _mode(node, slot) == "path":
        return bool(_eval(node, slot["path"]))
    return bool(_eval(node, slot["pre"] + "type") or _eval(node, slot["pre"] + "name"))


def _flow(node, slot: dict) -> dict:
    """The Type's flow as the node keeps it (decision 0298): {type, template, tokens, mandatory}, {} when the type
    has none the pipeline knows, or the node was made before."""
    try:
        flow = json.loads(_eval(node, slot["pre"] + FLOW) or "{}")
    except ValueError:
        return {}
    return flow if isinstance(flow, dict) and flow.get("template") else {}


def slot_value(node, slot: dict) -> str:
    """What the graph gets for an input: the node's Input row (input_value), or another input's value in the
    graph's --params, a path or a placeholder's reference (decision 0290), "" for one that names nothing."""
    if slot["param"] is None:
        return input_value(node)
    if not _given(node, slot):
        return ""
    if _mode(node, slot) == "path":
        return check(path_frame(node, slot, _eval(node, slot["path"])), node.path())
    return check(publish_reference(node, slot=slot), node.path())


def path_frame(node, slot: dict, value: str) -> str:
    """A path on an input of one image with its Frame row's word or number after it (decision 0296): First, Middle,
    Last of the sequence or movie, or a number. As typed (and a node made before): the path as it is."""
    how = _eval(node, slot["pre"] + "pframe")
    if how not in CI.FRAMES:
        return value
    number = node.parm(slot["pre"] + "pframe_number")
    return CI.path_value(value, how, int(number.eval()) if number is not None else 0)


# ============================================================== a publish as the input (decision 0233)
class Pipeline:
    """Rodeo's pipeline as the node reads it: the node's context, and the publishes ShotGrid has in
    it, through the calls Houdini's own publish menus make (rdo_houdini.nodeParmFactory._store).
    Every call to the pipeline is in this class, loaded when a node first needs it: a change in
    its API is a change here, and the tests give the node a stand-in."""

    def __init__(self):
        import rdo_context
        from rdo_houdini.nodeParmFactory import _store
        from tractorSubmit.hda import DispatchGraph
        self.contexts, self.store, self.dispatch = rdo_context, _store, DispatchGraph

    def context(self, node):
        """The node's context, as its Context rows say (tractorSubmit's own reading of them)."""
        return self.dispatch(node).getContext()

    def words(self, context) -> dict:
        """The context as the graph's reference names it: {project, asset} or {project, sequence, shot}."""
        c, out = self.contexts, {}
        if isinstance(context, c.Project):
            out["project"] = context.project.name
        if isinstance(context, c.Asset):
            out["asset"] = context.name
        if isinstance(context, c.Sequence):
            out["sequence"] = context.sequence.name
        if isinstance(context, c.Shot):
            out["shot"] = context.name
        return {k: str(v) for k, v in out.items() if v}

    def entity(self, words: dict):
        """A Custom context (decision 0290) as the pipeline's: built from its words as the farm's graph builds
        a reference's (graphs/comfyfarm_houdini)."""
        c = self.contexts
        if words.get("asset"):
            return c.Asset(words["project"], words["asset"])
        if words.get("shot"):
            return c.Shot(words["project"], words["sequence"], words["shot"])
        if words.get("sequence"):
            return c.Sequence(words["project"], words["sequence"])
        return c.Project(words["project"])

    def types(self, context) -> list:
        """The publish types the context has publishes of, as the pipeline's Type menus list them."""
        flows = tuple(flow.name for flow in self.store.getPublishFlows())
        return [str(t) for t in self.store.getAllPublishTypes(context, flows)]

    def flow(self, kind: str) -> dict | None:
        """A publish type's naming template, as the pipeline's flows have it (rdo_flow.PublishFlow): {type,
        template, tokens, mandatory}, None for a type no flow names."""
        import rdo_flow
        try:
            flow = rdo_flow.PublishFlow(kind)
        except Exception:  # noqa: BLE001  ValueError for a type no flow names: its Publish is typed whole
            return None
        return {"type": kind, "template": str(flow.template), "tokens": [str(t) for t in flow.getTemplateTokens()],
                "mandatory": [str(t) for t in flow.getTemplateMandatoryTokens()]}

    def token_values(self, context, kind: str) -> list[dict]:
        """Each publish of a type in the context as its tokens, as PlaceholderRdo's menus read them
        (rdo_houdini's nodeParmFactory, _getAvailableTokens): one ShotGrid query, kept for the session."""
        return [{str(k): str(v) for k, v in dict(p.getTokenValues()).items()}
                for p in self.store.getPublishes(context, kind)]

    def versions(self, context, kind: str, fresh: bool = False) -> dict:
        """{a publish's name: [(version, ShotGrid status)], oldest first} for a type: one ShotGrid query,
        which the pipeline keeps for the session. `fresh` asks again (at a submit, at Check)."""
        if fresh:
            self.store.removeFromCache(self.store.getAllPublishes, context, kind)
        return {str(p.name): sorted((int(number), str(status)) for number, status in p.statuses())
                for p in self.store.getAllPublishes(context, kind)}

    def workfile(self) -> tuple | None:
        """The Houdini workfile this submit published, as (its publish's name, its version): the
        pipeline publishes it once for a submit, when the first job above needs it, and forgets it
        when the submit ends. Read from its text, which is what the slapcomp's job is handed.
        None outside a submit, and when nothing above publishes one."""
        try:
            from rdo_houdini.autoPublish.core import Publisher
            text = str(Publisher._publishedWorkfile or "")
        except Exception:  # noqa: BLE001  a pipeline that keeps it elsewhere: the graph has its other way
            return None
        name, number = re.search(r"publishName='([^']+)'", text), re.search(r"version='v?(\d+)'", text)
        return (name.group(1), int(number.group(1))) if name and number else None


_pipeline: dict = {}


def pipeline():
    """The pipeline, loaded once. InputError when this Houdini has none (outside Rodeo, a bare session)."""
    if "it" not in _pipeline:
        try:
            _pipeline["it"] = Pipeline()
        except Exception as e:  # noqa: BLE001  whatever the packages raise as they load
            raise InputError(f"Input is A placeholder, and this Houdini can't load the pipeline's lookup "
                             f"({type(e).__name__}: {e}). Start Houdini from the pipeline, or pick another "
                             f"Input.") from None
    return _pipeline["it"]


def publish_words(node, slot: dict = MAIN) -> dict:
    """What the node's form says of an input's publish: {type, name, version, frame, file}, with the
    version 'latest', 'approved', 'job' or a number, and no name when the Publish is left empty
    for the job above to say. InputError for what is missing."""
    pre, label = slot["pre"], slot["label"]
    kind, name = _eval(node, pre + "type"), _eval(node, pre + "name")
    rule = _eval(node, pre + "version") or "latest"
    flow = _flow(node, slot) if kind else {}
    if flow:                                         # one row per token (decision 0298): the name is theirs
        values = {t: _eval(node, pre + TOKEN + t) for t in flow["tokens"]}
        missing = [t for t in flow.get("mandatory") or [] if not values.get(t)]
        if not any(values.values()) and rule == "job":
            name = ""                                # whatever the slapcomp above publishes (decision 0237)
        elif missing:
            raise InputError(f"{_at(node, slot)}A placeholder, and its {' and '.join(missing)} "
                             f"{'is' if len(missing) == 1 else 'are'} empty: the {kind} flow names every publish "
                             f"with {'it' if len(missing) == 1 else 'them'}. Pick from the menus.")
        else:
            name = CI.join_name(flow["template"], values)
    for value, field in ((kind, "Type"), (name, "Publish")):
        if not value and field == "Publish" and rule == "job":
            continue                  # whatever the slapcomp above publishes of that type (decision 0237)
        if not value:
            raise InputError(f"{node.path()}: {label} is A placeholder, and its {field} is empty. Pick one from its "
                             f"menu, or type it as ShotGrid has it."
                             + (" Only Version From the job above can leave it empty: the job then takes whatever "
                                "the slapcomp above publishes." if field == "Publish" else ""))
        if len(value.split()) != 1:
            raise InputError(f"{_at(node, slot)}the publish's {field} is {value}: it is one word, as ShotGrid has "
                             f"it.")
    words = {"type": kind, "version": rule}
    if name:
        words["name"] = name
    if words["version"] == "manual":
        number = node.parm(pre + "number")
        words["version"] = int(number.eval()) if number is not None else 0
        if words["version"] < 1:
            raise InputError(f"{_at(node, slot)}Version is Manual, and its number is {words['version']}. Give the "
                             f"version's number, or pick Latest.")
    frames = _eval(node, pre + "frames")              # a cache has the field (decision 0291)
    if frames:
        m = re.match(r"^(\d+)\s*-\s*(\d+)$", frames)
        if not m or int(m.group(1)) > int(m.group(2)):
            raise InputError(f"{_at(node, slot)}Frames is {frames}: it is the first and the last frame, 1001-1100. "
                             f"Empty: the frames the cache's file says.")
        words["frames"] = f"{int(m.group(1))}-{int(m.group(2))}"
    frame = _eval(node, pre + "frame")                # a workflow of one image has the field
    if frame == "number":
        words["frame"] = int(node.parm(pre + "frame_number").eval())
    elif frame:
        words["frame"] = frame
    part = _eval(node, pre + "file")
    if part:
        if len(part.split()) != 1:
            raise InputError(f"{_at(node, slot)}Only files named is {part}: give one part of a file's name.")
        words["file"] = part
    return words


def show_list() -> list[str]:
    """The active shows, as the farm's ShotGrid lookups have them, kept a few minutes. [] when it can't say."""
    now, had = time.time(), _shows.get("it")
    if had is None or now - had[0] > SHOWS_KEEP:
        try:
            data = farm.shotgrid_projects()
        except farm.FarmError:
            data = {}
        had = _shows["it"] = (now, [str(p.get("code")) for p in data.get("projects") or [] if p.get("code")])
    return had[1]


def shot_sequence(show: str, shot: str) -> str:
    """A shot's sequence, as the farm's ShotGrid lookups have it, "" when they don't say."""
    return next((str(x.get("sequence") or "") for x in _entity_data(show).get("shots") or []
                 if str(x.get("code")) == shot), "")


def custom_words(node, slot: dict, pipe=None) -> dict:
    """A Custom context's words (decision 0290), as the graph's reference names them: its Show (the node's
    Context's when empty) and its Name, an asset, a sequence or a shot (with the shot's sequence)."""
    pre, at = slot["pre"], _at(node, slot)
    show = _eval(node, pre + "show")
    if not show:
        pipe = pipe or pipeline()
        show = str(pipe.words(pipe.context(node)).get("project") or "")
    kind_, name = _eval(node, pre + "kind") or "shot", _eval(node, pre + "entity")
    if not show:
        raise InputError(f"{at}its Context is Custom, and it names no show, nor does the node's Context. Pick the "
                         f"Show.")
    if not name:
        raise InputError(f"{at}its Context is Custom, and it names no {kind_}. Pick one from the Name menu, or "
                         f"type it as ShotGrid has it.")
    for value, field in ((show, "Show"), (name, "Name")):
        if not PLAIN.match(value):
            raise InputError(f"{at}its Context's {field} is {value}: one word of letters, digits, . _ and -, as "
                             f"ShotGrid has it.")
    if kind_ == "asset":
        return {"project": show, "asset": name}
    if kind_ == "sequence":
        return {"project": show, "sequence": name}
    sequence = shot_sequence(show, name)
    if not sequence or not PLAIN.match(sequence):
        raise InputError(f"{at}its Context is Custom, and the farm doesn't know shot {name} of {show} (or its "
                         f"sequence). Pick it from the Name menu; if it isn't there, the farm can't reach ShotGrid "
                         f"now.")
    return {"project": show, "sequence": sequence, "shot": name}


def place_of(node, slot: dict = MAIN, pipe=None) -> tuple:
    """(the pipeline's context, its words) an input's placeholder is looked up in: the node's Context folder
    (Current), or the input's own (Custom, decision 0290)."""
    pipe = pipe or pipeline()
    if _eval(node, slot["pre"] + "ctx") == "custom":
        words = custom_words(node, slot, pipe)
        return pipe.entity(words), words
    context = pipe.context(node)
    return context, pipe.words(context)


def publish_reference(node, pipe=None, slot: dict = MAIN) -> str:
    """An input's placeholder as the farm's graph reads one (graphs/comfyfarm_houdini, decision 0230):
    `publish: project=bri3 asset=envSchool type=precomp name=... version=latest`. The entity is the
    node's own context, as its Context rows say, or the input's own (decision 0290)."""
    words = publish_words(node, slot)
    pipe = pipe or pipeline()
    _context, where = place_of(node, slot, pipe)
    if not where.get("project") or not (where.get("asset") or where.get("sequence")):
        raise InputError(f"{node.path()}: {slot['label']} is A placeholder, and the node's Context names no asset or "
                         f"shot. Set it in the node's Context rows, or give the input a Custom context.")
    parts = [f"{k}={where[k]}" for k in ("project", "sequence", "shot", "asset") if where.get(k)]
    parts += [f"{k}={words[k]}" for k in ("type", "name", "version", "frame", "frames", "file") if k in words]
    if words["version"] == "job":
        parts += submit_words(node, words, where, pipe, "publish: " + " ".join(parts), slot)
    return "publish: " + " ".join(parts)


def _of(words: dict, where: dict) -> str:
    """Which publish a note in the node's state is about."""
    return " ".join([words["type"], words["name"]] + [where[k] for k in ("project", "sequence", "shot", "asset")
                                                      if where.get(k)])


def newest_done(versions: list | None) -> int:
    """The newest version that isn't in progress, 0 when there is none: what a submit starts from.
    A version in progress may be this submit's own (a render above gets its version before the
    node is checked), so it is not counted."""
    return max([n for n, status in versions or [] if status not in UNFINISHED], default=0)


def _before(node, slot: dict) -> dict:
    """Where this submit starts for an input's publish (From the job above), as the node noted it."""
    state = _state(node)
    if slot["param"] is None:
        return state.get("before") or {}
    return (state.get("befores") or {}).get(slot["param"]) or {}


def _note_before(node, slot: dict, before) -> None:
    state = _state(node)
    if slot["param"] is None:
        if state.get("before") == before:
            return
        state["before"] = before
    else:
        befores = state.setdefault("befores", {})
        if befores.get(slot["param"]) == before:
            return
        befores[slot["param"]] = before
    _save(node, state)


def submit_words(node, words: dict, where: dict, pipe, so_far: str = "", slot: dict = MAIN) -> list[str]:
    """How the graph job tells this submit's version from any other (From the job above):
    `job=` the submit's Houdini workfile, the exact mark when the slapcomp's job was handed it;
    `after=` the newest version there was when the submit was checked; `by=` the artist. With the
    Publish left empty the workfile is the only mark there can be: the other two are of one publish."""
    out = []
    mark = pipe.workfile()
    if mark and PLAIN.match(mark[0]):
        out.append(f"job={mark[0]}:v{mark[1]}")
    if "name" not in words:
        if not out:
            raise NoMark(f"{_at(node, slot)}the Publish is left empty, for whatever {words['type']} the slapcomp above "
                         f"publishes, and no job above has published this submit's Houdini workfile, which is how "
                         f"the farm finds it. Pick the Publish from its menu, and tell the farm's admins.", so_far)
        return out
    before = _before(node, slot)
    if before.get("of") == _of(words, where):
        out.append(f"after={int(before['n'])}")
    if not out:
        raise InputError(f"{_at(node, slot)}Version is From the job above, and the node can't tell this submit "
                         f"from the others: ShotGrid didn't say which versions there are, and no job above has "
                         f"published the Houdini workfile. Press Check, or submit again once ShotGrid answers.")
    artist = getpass.getuser()
    return out + ([f"by={artist}"] if PLAIN.match(artist) else [])


def pick_version(versions: list, rule):
    """The (version, status) a rule takes among a publish's versions, as the pipeline picks:
    Latest leaves out versions in progress, omitted and deleted; Latest Approved takes approved,
    pushed and final ones; a number takes that version. None when the rule finds none."""
    if isinstance(rule, int):
        return next((v for v in versions if v[0] == rule), None)
    wanted = [v for v in versions if (v[1] in APPROVED if rule == "approved" else v[1] not in UNFINISHED + GONE)]
    return wanted[-1] if wanted else None


def _feeds(node) -> list:
    """What a submitter submits as its own: the nodes above it, through merges and the like, as far
    as the next submitter (which has its own job)."""
    seen, out, todo = set(), [], list(_inputs(node))
    while todo:
        n = todo.pop()
        if n.path() in seen:
            continue
        seen.add(n.path())
        if kind(n) in SUBMITTERS and not _bypassed(n):
            continue
        out.append(n)
        todo.extend(_inputs(n))
    return out


def _bypassed(node) -> bool:
    try:
        return bool(node.isBypassed())
    except AttributeError:
        return False


def submitters_above(node) -> list:
    """Every dispatch node above this one whose job Tractor submits before it."""
    seen, out, todo = set(), [], list(_inputs(node))
    while todo:
        n = todo.pop()
        if n.path() in seen:
            continue
        seen.add(n.path())
        if kind(n) in SUBMITTERS and not _bypassed(n):
            out.append(n)
        todo.extend(_inputs(n))
    return out


def jobs_above(node) -> list:
    """The jobs Tractor runs before this node's: the dispatch nodes above it, then what is wired
    into the node itself (renders, through merges and Fetches), which it submits as its own."""
    return submitters_above(node) + [n for n in _feeds(node) if kind(n) not in PASS_THROUGH]


def wired_twice(node) -> list[str]:
    """Renders wired into this node that a dispatch node above it submits too: tractorSubmit gives
    such a render a version for each of the two (and, with several renders merged above, can
    render it twice). The wire adds nothing: the node runs after that dispatch node anyway."""
    mine = {n.path(): n for n in _feeds(node) if kind(n) not in PASS_THROUGH}
    out = []
    for above in submitters_above(node):
        for n in _feeds(above):
            if n.path() in mine:
                out.append(f"{n.path()} is wired into {node.path()} and into {above.path()} above it: Tractor "
                           f"would give it two versions in one submit. Take the wire from {n.name()} to "
                           f"{node.name()} away: the node runs after {above.name()} anyway. To read that render, "
                           f"pick its publish as the placeholder (its Type and its Publish).")
                mine.pop(n.path())
    return out


def _on(node, name: str) -> bool:
    parm = node.parm(name)
    try:
        return bool(parm.eval()) if parm is not None else False
    except Exception:  # noqa: BLE001  a field of another kind: read as off
        return False


def unnamed_state(node, kind_: str, above: list, slot: dict = MAIN) -> tuple[str, list[str]]:
    """The Publish left empty with From the job above (decision 0237): the job takes whatever
    publish of that type the slapcomp above makes in this submit, found by the submit's Houdini
    workfile. So nothing names it on the node, and a template that writes under another name than
    the artist expects is still read. Said from the wiring alone: nothing is asked of ShotGrid.
    It needs a slapcomp above that is not in asset review, whose job is not handed the workfile."""
    slaps = [n for n in above if kind(n) == SLAPCOMP]
    if not slaps:
        return "No slapcomp is above this node.", [
            f"{_at(node, slot)}the Publish is left empty, which takes whatever {kind_} the slapcomp above publishes "
            f"in this submit, and no slapcomp (Dispatch Nuke) is above this node. Wire the node after the "
            f"slapcomp, or pick the Type and the Publish it reads from their menus (a render's, say)."]
    marked = [n for n in slaps if not _on(n, ASSET_REVIEW)]
    if not marked:
        return f"{slaps[0].name()} is in Asset Review Mode: pick the Publish.", [
            f"{_at(node, slot)}the Publish is left empty, and {slaps[0].path()} is in Asset Review Mode. Its job is "
            f"then not handed this submit's Houdini workfile, which is how the farm tells the {kind_} it publishes "
            f"from any other. Pick the Publish from its menu: the job takes the version made since the submit."]
    return (f"Whatever {kind_} {marked[0].name()} publishes in this submit. The job finds it when it starts, by the "
            f"submit's Houdini workfile."), []


def publish_state(node, fresh: bool = False, pipe=None, slot: dict = MAIN) -> tuple[str, list[str]]:
    """(what an input's publish reads now, in a line for the node; what stops a submit). The job looks
    again when it starts, so a version the jobs above still have to make is no problem here:
    only a publish or a version that nothing in this submit could make is."""
    words = publish_words(node, slot)
    above = jobs_above(node)
    if "name" not in words:
        return unnamed_state(node, words["type"], above, slot)
    pipe = pipe or pipeline()
    context, named = place_of(node, slot, pipe)
    where = " ".join(named.values())
    at = _at(node, slot)
    label, rule = f"{words['type']} {words['name']}", words["version"]
    after = f"the job above ({above[0].name()})" if above else ""
    if rule == "job" and not above:               # said without ShotGrid: the wiring alone decides it
        return "No job is above this node.", [
            f"{at}Version is From the job above, and no job is above this node to make {label}. "
            f"Wire the node after the job that publishes it (the slapcomp, or the render), or set Version to "
            f"Latest."]
    versions = pipe.versions(context, words["type"], fresh=fresh).get(words["name"])
    said = f"v{rule}" if isinstance(rule, int) else RULE_LABELS[RULES.index(rule)]
    if rule == "job":
        now = pick_version(versions or [], "latest")
        return (f"{label} in {where}: the version {after} makes in this submit. "
                + (f"It has v{now[0]} ({now[1]}) now." if now else "It has no finished version yet.")), []
    if versions is None:
        if above:
            return f"{label} is not in {where} yet: {after} has to publish it before this job starts.", []
        return f"{label} is not in {where}.", [
            f"{at}there is no {label} in {where}, and no job above this node that could publish it. "
            f"Pick the Publish from its menu, or wire the node after the job that publishes it."]
    have = ", ".join(f"v{n} {status}" for n, status in versions[-6:])
    picked = pick_version(versions, rule)
    if picked is None:
        if isinstance(rule, int):
            return f"{label} has no v{rule} ({have}).", [
                f"{at}{label} in {where} has no v{rule}. Its versions are {have}. Change Version."]
        if above:
            return f"{label} has no version {said} takes yet ({have}): {after} has to make one.", []
        return f"{label} has no version {said} takes ({have}).", [
            f"{at}{label} in {where} has no version that {said} takes ({have}), and no job above this "
            f"node that could make one. " + ("Approve one in ShotGrid, or set Version to Latest."
                                             if rule == "approved" else "Wait for its job, or change Version.")]
    number, status = picked
    line = f"{label} in {where}: {said} is v{number} ({status}) now."
    if isinstance(rule, int):
        state = "in progress, " if status in UNFINISHED else "omitted or deleted, " if status in GONE else ""
        line = f"{label} v{number} in {where} ({state}{status})."
        if status in GONE:
            return line, [f"{at}{label} v{number} in {where} was omitted or deleted ({status}). "
                          f"Change Version."]
    newer = [v for v in versions if v[0] > number and v[1] in UNFINISHED]
    if newer and not isinstance(rule, int):
        line += f" v{newer[-1][0]} is in progress: it is read once it is done."
    if not isinstance(rule, int):
        line += " The job takes the one there is when it starts."
    return line, []


def show_reads(node, fresh: bool = False, which: str | None = None) -> list[str]:
    """Write what each input's publish reads now into its Reads line (`which`: that input's only), and return
    what stops a submit. Nothing is raised: this runs from a field's callback and from the submit's check."""
    try:
        chosen = [_slot(node, which)] if which else slots(node)
    except InputError:
        return []
    return [text for slot in chosen for text in _reads(node, slot, fresh)]


def _reads(node, slot: dict, fresh: bool = False) -> list[str]:
    """One input's Reads line, and what stops a submit. With `fresh` (a submit, Check), ShotGrid is asked
    again and where this submit starts is noted (From the job above)."""
    if _mode(node, slot) != "publish":
        return []
    if slot["param"] is not None and not _given(node, slot):
        line, problems = ("Nothing picked: the workflow needs it." if slot.get("required")
                          else "Nothing picked: the workflow runs without it."), []
    else:
        try:
            line, problems = publish_state(node, fresh=fresh, slot=slot)
        except InputError as e:
            line, problems = str(e).split(": ", 1)[-1], [str(e)]
        except Exception as e:  # noqa: BLE001  ShotGrid away, a pipeline that changed
            line = f"Couldn't be looked up now ({type(e).__name__}: {e}). The job looks when it starts."
            problems = []
    reads = node.parm(slot["pre"] + "reads")
    if reads is not None:
        try:
            reads.set(line)
        except Exception:  # noqa: BLE001  a locked parm: the line is a nicety
            pass
    if fresh:
        try:
            before = submit_start(node, slot=slot)
        except Exception:  # noqa: BLE001  not looked up: no number, rather than an older submit's
            before = None
        _note_before(node, slot, before)
    return problems


def start(node) -> None:
    """What a new node reads when the form gave it no path (decision 0237): the placeholder for
    what the slapcomp above publishes in this submit. A placeholder, Type precomp, the Publish
    left empty, Version From the job above. After a slapcomp nothing is left to set. Anywhere
    else its Check says what it waits for, and the artist picks the Type and the Publish it reads
    (a render's, say). A workflow of one image takes the frame at the playbar. An Input that is a file
    (geometry, a cache: decision 0290) is no slapcomp's: it starts as a placeholder with nothing picked."""
    if _state(node).get("input_file"):
        node.parm("cf_input").set("publish")
        show_reads(node)
        return
    values = {"cf_input": "publish", "cf_in_type": PRECOMP, "cf_in_name": "", "cf_in_version": "job"}
    if node.parm("cf_in_frame") is not None:            # one image: the frame the artist is looking at
        values.update(cf_in_frame="number", cf_in_frame_number=int(H._hou().frame()))
    for name, value in values.items():
        node.parm(name).set(value)
    show_reads(node)


def submit_start(node, pipe=None, slot: dict = MAIN) -> dict | None:
    """For From the job above: the newest version an input's publish has now, noted as the submit is
    checked (ShotGrid was just asked), for the graph job to take a newer one. None for the other
    rules, and for a Publish left empty (the submit's workfile alone finds that one)."""
    if slot["param"] is not None and (_mode(node, slot) != "publish" or not _given(node, slot)):
        return None
    words = publish_words(node, slot)
    if words["version"] != "job" or "name" not in words:
        return None
    pipe = pipe or pipeline()
    context, where = place_of(node, slot, pipe)
    versions = pipe.versions(context, words["type"]).get(words["name"])
    return {"of": _of(words, where), "n": newest_done(versions)}


def _menu(items, current: str) -> list[str]:
    """A string field's menu, as Houdini takes it (token, label, token, label...): the items, and
    the field's own value when it isn't one of them, so that picking never loses what was typed."""
    items = [str(i) for i in items if str(i)]
    if current and current not in items:
        items.append(current)
    return [x for item in items for x in (item, item)]


def _typed(node, which: str | None, field: str) -> str:
    try:
        return _eval(node, _slot(node, which)["pre"] + field)
    except InputError:
        return ""


def type_menu(node, which: str | None = None) -> list[str]:
    """An input's Type menu: the publish types its context has. Never raises."""
    current = _typed(node, which, "type")
    try:
        pipe = pipeline()
        return _menu(pipe.types(place_of(node, _slot(node, which), pipe)[0]), current)
    except Exception:  # noqa: BLE001  no pipeline, ShotGrid away: the field still takes what is typed
        return _menu([], current)


def name_menu(node, which: str | None = None) -> list[str]:
    """An input's Publish menu: left empty (with From the job above, whatever the slapcomp above
    publishes), then the publishes of that type in its context. Never raises."""
    current = _typed(node, which, "name")
    try:
        pipe, kind_ = pipeline(), _typed(node, which, "type")
        context = place_of(node, _slot(node, which), pipe)[0] if kind_ else None
        names = sorted(pipe.versions(context, kind_), key=str.lower) if kind_ else []
        return ["", ANY_LABEL] + _menu(names, current)
    except Exception:  # noqa: BLE001
        return ["", ANY_LABEL] + _menu([], current)


def token_menu(node, which: str | None, token: str) -> list[str]:
    """A token's menu (decision 0298): its values among the type's publishes in the input's context that have the
    tokens picked before it, as PlaceholderRdo's cascade. Never raises."""
    current = _typed(node, which, TOKEN + token)
    try:
        slot = _slot(node, which)
        flow = _flow(node, slot)
        order = flow["tokens"]
        before = {t: _eval(node, slot["pre"] + TOKEN + t) for t in order[:order.index(token)]}
        before = {k: v for k, v in before.items() if v}
        pipe = pipeline()
        candidates = pipe.token_values(place_of(node, slot, pipe)[0], flow["type"])
        values = {c.get(token) for c in candidates if c.get(token) and all(c.get(k) == v for k, v in before.items())}
        return _menu(sorted(values, key=str.lower), current)
    except Exception:  # noqa: BLE001  no pipeline, ShotGrid away: the field still takes what is typed
        return _menu([], current)


def type_changed(node, which: str | None = None) -> None:
    """The Type's callback: the rows of its name (decision 0298), then what it reads now."""
    try:
        set_tokens(node, _slot(node, which))
    except Exception:  # noqa: BLE001  a callback must not raise: the Publish field still takes the name
        pass
    show_reads(node, which=which)


def set_tokens(node, slot: dict, values: dict | None = None) -> dict:
    """One row per token of the Type's naming template (decision 0298), after Type, as a PlaceholderRdo's: the flow
    as the pipeline says it, the rows of another type's taken out, a token the two share keeping its value. A type
    no flow names, or a Houdini without the pipeline, has none: its Publish field is the name. A node made before
    has no rows for it and is left as it is. Returns the flow ({} without one)."""
    pre = slot["pre"]
    if node.parm(pre + FLOW) is None:
        return {}
    kind_ = _eval(node, pre + "type")
    old = _flow(node, slot)
    if old and old.get("type") == kind_ and not values:
        return old
    flow = None
    if kind_:
        try:
            flow = pipeline().flow(kind_)
        except Exception:  # noqa: BLE001  no pipeline here: the Publish field
            flow = None
    new = (flow or {}).get("tokens") or []
    # The rows the node has: the old flow's, and the new one's too. A node that lost its flow to the bug below has
    # rows and no flow: picking its Type again makes them anew instead of adding a second row of the same name.
    had = [t for t in dict.fromkeys((old.get("tokens") or []) + new) if node.parm(pre + TOKEN + t) is not None]
    keep = {t: _eval(node, pre + TOKEN + t) for t in had}
    keep.update(values or {})
    hou = H._hou()
    group = node.parmTemplateGroup()
    for t in had:
        if group.find(pre + TOKEN + t) is not None:
            group.remove(pre + TOKEN + t)
    for t in reversed(new):
        group.insertAfter(pre + "type", _token_row(hou, slot, t, t in flow.get("mandatory", [])))
    node.setParmTemplateGroup(group)
    # Every parm is fetched again: a hou.Parm fetched before setParmTemplateGroup isn't the node's parm after it.
    # Setting one kept from before left the flow empty on Rodeo's Houdini, and with it the token menus.
    node.parm(pre + FLOW).set(json.dumps(flow) if flow else "")
    for t in new:
        node.parm(pre + TOKEN + t).set(keep.get(t) or "")
    return flow or {}


def fill_from_reference(node, slot: dict, text: str) -> None:
    """An input the panel's form gave as A placeholder (decision 0297): the node's rows say the same publish. Its
    context is Current when it is the session's, else Custom; its name goes into the Type's token rows, or into
    Publish for a type no flow names."""
    words = CI.reference_words(text)
    if not words.get("type"):
        return
    pre = slot["pre"]
    node.parm(slot["mode"]).set("publish")
    where = {k: words[k] for k in ("project", "sequence", "shot", "asset") if words.get(k)}
    session = CI.current_words(PanelModel.rdo_context())
    custom = bool(where) and (CI.entity_of(where) != CI.entity_of(session) or where.get("project") != session.get(
        "project"))
    if custom:
        kind_, entity = CI.entity_of(where)
        for name, value in (("ctx", "custom"), ("show", where.get("project", "")), ("kind", kind_ or "shot"),
                            ("entity", entity)):
            if node.parm(pre + name) is not None:
                node.parm(pre + name).set(value)
    node.parm(pre + "type").set(words["type"])
    flow = set_tokens(node, slot)
    tokens = CI.split_name(flow.get("template"), words.get("name", "")) if flow else None
    if tokens:
        for t, v in tokens.items():
            node.parm(pre + TOKEN + t).set(v)
    else:
        node.parm(pre + "name").set(words.get("name", ""))
    version = words.get("version", "latest")
    if version in ("latest", "approved"):
        node.parm(pre + "version").set(version)
    elif version.isdigit():
        node.parm(pre + "version").set("manual")
        node.parm(pre + "number").set(int(version))
    frame = words.get("frame")
    if frame and node.parm(pre + "frame") is not None:
        if frame.lstrip("-").isdigit():
            node.parm(pre + "frame").set("number")
            node.parm(pre + "frame_number").set(int(frame))
        else:
            node.parm(pre + "frame").set(frame)
    for name in ("frames", "file"):
        if node.parm(pre + name) is not None:
            node.parm(pre + name).set(words.get(name, ""))


def show_menu(node, which: str | None = None) -> list[str]:
    """A Custom context's Show menu: the active shows the farm knows. Never raises."""
    current = _typed(node, which, "show")
    try:
        return _menu(sorted(show_list(), key=str.lower), current)
    except Exception:  # noqa: BLE001
        return _menu([], current)


def place_menu(node, which: str | None = None) -> list[str]:
    """A Custom context's Name menu: the show's assets, sequences or shots, as its Entity says. The show: its
    Show, else the node's Context's. Never raises."""
    current = _typed(node, which, "entity")
    try:
        slot = _slot(node, which)
        show = _eval(node, slot["pre"] + "show")
        if not show:
            pipe = pipeline()
            show = str(pipe.words(pipe.context(node)).get("project") or "")
        names = entity_names(show, _eval(node, slot["pre"] + "kind") or "shot") if show else []
        return _menu(sorted(names, key=str.lower), current)
    except Exception:  # noqa: BLE001
        return _menu([], current)


# ============================================================== the form (decision 0231)
def main_input(wf: dict) -> str | None:
    """The param the node's Input feeds, as the farm says it (decision 0277): the workflow's main image
    input (marked primary, else `input`, else its first), else its main file input, else None: a workflow
    that takes no input. The farm's answer (dispatch_options' input_param) has the last word."""
    params = wf.get("params") or []
    images = [p for p in params if p.get("type") in INPUT_TYPES or p.get("takes")]
    for p in images:
        if p.get("primary"):
            return p["name"]
    for p in images:
        if p["name"] == GRAPH_INPUT:
            return p["name"]
    if images:
        return images[0]["name"]
    return next((p["name"] for p in params if p.get("file_takes") and p.get("primary")), None)


def form_specs(wf: dict, input_name: str | None = "") -> list[dict]:
    """The workflow's settings as the node's fields, in the workflow's order: {param, parm, kind,
    label, default, help, choices, min, max, required}, and for another input `input` and what it takes.
    All but the input the node's Input feeds (`input_name`; "" to work it out, None for a workflow with no
    input): another input, an image (a reference, a mask) or a file (geometry, a cache, a camera), is
    A placeholder or A path (decisions 0277, 0290), its path this field. A number with no default is a
    text field, so that empty still means the workflow's own."""
    if input_name == "":
        input_name = main_input(wf)
    out, used = [], set()
    for p in wf.get("params") or []:
        if input_name is not None and p["name"] == input_name:
            continue
        image = p.get("type") in INPUT_TYPES or bool(p.get("takes"))
        geo = not image and bool(p.get("file_takes"))
        kind = "file" if image or geo else KINDS.get(p.get("type") or "string", "string")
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
        if kind == "file":
            hint = PanelModel.file_hint(p) if geo else ""
            tip = ((tip + " " if tip else "") + (GEO_TIP if geo else FILE_TIP) + (f" {hint}." if hint else "")
                   + ("" if p.get("required") else " Empty: none."))
        spec = {"param": p["name"], "parm": parm, "kind": kind, "default": p.get("default"), "help": tip,
                "label": (p.get("label") or p["name"]) + (" *" if needed else ""), "required": bool(needed)}
        if kind == "file":
            spec.update(input=True, takes=p.get("takes") or ("" if geo else "images"),
                        file_takes=p.get("file_takes") if geo else None)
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
        if spec.get("input"):          # A placeholder's reference, or the path (decision 0290)
            try:
                params[spec["param"]] = slot_value(node, other_slot(spec))
            except NoMark as e:        # no submit running: the submit's check writes the row with its mark
                params[spec["param"]] = e.reference
            except Exception:  # noqa: BLE001  the check says why; the farm gets none, refused if it is needed
                params[spec["param"]] = ""
        elif spec["kind"] == "bool":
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
    here = node.parm(HERE_PARM)
    out = publish_params(pub, here=here is not None and bool(here.eval()))
    if by_graph(node, state):
        # The farm's own graph publishes there (decision 0328): no Nuke template, and what the node holds of the
        # outputs and of the template dispatched after. What can't be sent, the submit's check says.
        out.pop("template", None)
        asks = graph_asks(node, state)
        out.update({k: asks[k] for k in CP_KEYS if asks.get(k)})
    return params, True, out


def publish_params(values: dict, here: bool = False) -> dict:
    """The publish fields as the farm's publishParams. `here` (Publish to the node's Context): no show,
    name or kind, the graph takes the node's Context. A show and a kind go only with a name: an empty
    name is the node's Context, and a show typed beside it would name another show's entity."""
    out = {k: v for k, v in values.items() if v not in (None, "", False)}
    if here or not str(out.get("shot") or "").strip():
        for key in ("show", "shot", "kind"):
            out.pop(key, None)
    return out


# ---- a publish by the farm's own graph (decision 0328)
CP_KEYS = ("outputs", "dispatch_template")      # what the node adds to the farm's publish keys on that road


def graph_options(state: dict) -> dict:
    """What the farm said of its own publish graph for the node's workflow, as it last answered."""
    kept = state.get("publish_options")
    return kept if isinstance(kept, dict) else {}


def _named(node) -> str:
    """Publish to's name, when the node publishes elsewhere than its Context."""
    here = node.parm(HERE_PARM)
    return "" if here is not None and here.eval() else _eval(node, "cf_pub_shot")


def pub_show(node) -> str:
    """The show the node publishes to: Publish to's when it names something, else its Context's, else the
    session's. A show goes only with a name (publish_params)."""
    if _named(node) and _eval(node, "cf_pub_show"):
        return _eval(node, "cf_pub_show")
    return ((node_destination(node) or {}).get("show") or _eval(node, "cf_pub_show")
            or PanelModel.rdo_context().get("show") or "")


def by_graph(node, state: dict | None = None) -> bool:
    """Whether the farm's own graph publishes this node's jobs: by the show it publishes to, as every form."""
    if node.parm(GRAPH_PARM) is None:
        return False                    # a node made before the road, a workflow the graph has nothing for
    return CP.by_graph(graph_options(_state(node) if state is None else state), pub_show(node))


def node_entity(node) -> dict:
    """The shot, asset or sequence the node publishes to, as the templates' lookup takes it: {show, shot, kind}.
    Publish to's, else the node's Context."""
    name = _named(node)
    if name:
        return CP.where({"show": pub_show(node), "shot": name, "kind": _eval(node, "cf_pub_kind") or "shot"})
    try:
        pipe = pipeline()
        where = pipe.words(pipe.context(node))
    except Exception:  # noqa: BLE001  no pipeline here: the dialog's Step and Variant are typed
        where = {}
    kind = next((k for k in ("shot", "asset", "sequence") if where.get(k)), "")
    return CP.where({"show": where.get("project") or pub_show(node), "shot": where.get(kind) if kind else "",
                     "kind": kind})


def output_rows(state: dict) -> list[dict]:
    """The outputs as the node has them: the workflow's, with what was left out or named."""
    return CP.outputs_set(CP.outputs(graph_options(state)), state.get("outputs"))


def dispatch_on(node, state: dict) -> bool:
    """Dispatch template is ticked, where the farm dispatches templates."""
    parm = node.parm("cf_dsp")
    offered = (graph_options(state).get("graph") or {}).get("dispatch_template")
    return bool(offered and parm is not None and parm.eval())


def graph_asks(node, state: dict | None = None) -> dict:
    """What the node adds to a publish's request on the graph's road: {outputs?, dispatch_template?}, or {"why"}
    for the artist to read. A tick without a template picked is refused: nothing would follow the publish."""
    state = _state(node) if state is None else state
    dispatch = None
    if dispatch_on(node, state):
        ask = state.get("dispatch")
        dispatch = {"ask": ask} if ask else {"why": "Dispatch template is ticked and no template is picked: pick "
                                                    "one with Outputs and template…, or untick it."}
    return CP.form_ask(output_rows(state), dispatch)


def outputs_line(node, state: dict) -> str:
    """The outputs in a line, for the node: how many are published and under which names, or what is wrong."""
    rows = output_rows(state)
    step = _eval(node, "cf_pub_step")
    names = ", ".join(f"{r['type']} {CP.name(r['tokens'], step, r['own'])}" for r in rows if r["on"] and not r["why"])
    return CP.outputs_problem(rows) or f"{CP.outputs_said(rows)} {names}".strip()


def template_line(node, state: dict) -> str:
    """The template picked for Dispatch template, in a line; what to do when it is ticked with none."""
    ask, on = state.get("dispatch"), dispatch_on(node, state)
    if not ask:
        return NO_TEMPLATE if on else ""
    return CP.dispatch_said(ask) + ("" if on else " (not ticked: not dispatched)")


def _set(node, name: str, value) -> None:
    parm = node.parm(name)
    if parm is None:
        return
    try:
        parm.set(value)
    except Exception:  # noqa: BLE001  a row the node can't write is a line not said, never a failed callback
        pass


def pub_road(node) -> None:
    """The road the node's destination takes, said above the publish fields, and that road's rows: where the
    farm's own graph publishes, no Nuke template, the outputs in a line and Dispatch template with the template
    picked for it. Called when the node is made, when the farm answers, and by the fields that decide it."""
    if node.parm(GRAPH_PARM) is None:
        return
    state = _state(node)
    options, show = graph_options(state), pub_show(node)
    graph = CP.by_graph(options, show)
    _set(node, GRAPH_PARM, int(graph))
    _set(node, OFFERED_PARM, int(bool((options.get("graph") or {}).get("dispatch_template"))))
    _set(node, "cf_pub_road", "\n".join(textwrap.wrap(CP.road_note(options, graph, show), WRAP)))
    _set(node, "cf_pub_outs_said", outputs_line(node, state) if graph else "")
    _set(node, "cf_dsp_said", template_line(node, state) if graph else "")


def _ui():
    """The panel's Qt half, for the node's dialog, or None where there is no Qt or no window (hython)."""
    try:
        if not H._hou().isUIAvailable():
            return None
    except Exception:  # noqa: BLE001  a Houdini that doesn't say: Qt decides
        pass
    import comfyfarm_panel as ui
    return ui if getattr(ui, "QtWidgets", None) is not None and hasattr(ui, "publish_more_dialog") else None


def _ui_host(ui):
    """What asks the farm for the dialog's fields: one for the session."""
    global _host
    if _host is None:
        _host = ui.Host(PanelModel(client=farm))
    return _host


def set_publish_more(node, outputs: dict | None, on: bool | None, dispatch: dict | None) -> None:
    """Outputs and template…'s answer onto the node: what the request says of the outputs, the tick, and the
    template picked. A template stays picked while its tick is off, so ticking it again brings it back.
    `on` None: the tick couldn't be set there (no Publish when done), so the node's stays as it is."""
    state = _state(node)
    state.pop("outputs", None)
    if outputs:
        state["outputs"] = outputs
    if dispatch:
        state["dispatch"] = dispatch
    _save(node, state)
    if on is not None:
        _set(node, "cf_dsp", int(bool(on and dispatch)))
    pub_road(node)


def plan_params(node, state: dict) -> dict:
    """The node's settings and inputs as a job's params, for the farm's plan of it: its form's, and its Input
    under the param it feeds. InputError for an Input that names nothing yet."""
    params, _on, _pub = form_values(node, state)
    main = state.get("input", GRAPH_INPUT)
    return dict(params, **{main: input_value(node)}) if main else params


def publish_more(node):
    """Outputs and template…: the panel's own fields for a publish by the farm's graph (decision 0326), for the
    shot or asset the node publishes to; OK keeps what they ask on the node. Returns the dialog; None where there
    is none, or none yet.

    A node whose Publish to and Context name no shot or asset (a session on the show alone) publishes where its
    input's path says: the graph leaves it to the farm. The farm is asked which that is, as it reads it at submit
    (its plan of the job), and the window opens for that one once it answers (decision 0333)."""
    hou = H._hou()
    state = _state(node)
    if not by_graph(node, state):
        hou.ui.displayMessage(CP.road_note(graph_options(state), False, pub_show(node))
                              or "The farm's own publish graph doesn't publish this workflow.", title="AI Farm")
        return None
    ui = _ui()
    if ui is None:
        hou.ui.displayMessage("Outputs and template… needs Houdini's window, which this session doesn't have.",
                              title="AI Farm")
        return None
    entity = node_entity(node)
    if entity["shot"]:
        return _open_more(ui, node, entity)
    try:
        params = plan_params(node, state)
    except Exception:  # noqa: BLE001  an Input that names nothing yet, a placeholder only a submit works out
        return _open_more(ui, node, entity, NOWHERE.format(why="its input names none the farm can read yet"))
    path = node.path()

    def planned(plan, error):
        n = hou.node(path)
        if n is None:
            return
        target = PanelModel.plan_target(plan) if plan else {}
        name = target.get("shot") or target.get("asset") or ""
        if not name:
            why = f"the farm couldn't read one from its input ({error})" if error else "its input's path names none"
            _open_more(ui, n, entity, NOWHERE.format(why=why))
            return
        # The show as the graph sends it: the Context's when it names one, else the path's.
        _open_more(ui, n, CP.where({"show": entity["show"] or target.get("show"), "shot": name,
                                    "kind": "shot" if target.get("shot") else "asset"}))
    _status(hou, "AI Farm: asking the farm which shot or asset the node's input names…")
    _in_background(ui, lambda: farm.plan(state["workflow"], params, show=entity["show"] or None), planned)
    return None


def _in_background(ui, work, done) -> None:
    """Ask the farm without holding Houdini's window, as the panel does: `done(result, error)` in the UI thread."""
    _ui_host(ui)._async(work, done)


def _status(hou, text: str) -> None:
    try:
        hou.ui.setStatusMessage(text)
    except Exception:  # noqa: BLE001  a session without a status line: the window opens all the same
        pass


def _open_more(ui, node, entity: dict, nowhere: str = ""):
    """Outputs and template… as the node stands, for `entity`: {show, shot, kind}. `nowhere`: what its fields say
    where that names no shot or asset. Returns the dialog."""
    hou = H._hou()
    state = _state(node)
    path = node.path()

    def done(got):
        n = hou.node(path)
        if n is not None:
            set_publish_more(n, got.get("outputs"), got.get("dispatch_on"), got.get("dispatch_template"))
    try:
        window = hou.qt.mainWindow()
    except Exception:  # noqa: BLE001  the dialog is then a window of its own
        window = None
    ticked = node.parm("cf_dsp")
    return ui.publish_more_dialog(
        _ui_host(ui), dict(graph_options(state), workflow=state.get("workflow")), entity,
        _eval(node, "cf_pub_step"), asked=state.get("outputs"), want=state.get("dispatch"),
        on=bool(ticked is not None and ticked.eval()), publishing=_on(node, "cf_publish"), parent=window, done=done,
        nowhere=nowhere)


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


def plans_only(node) -> bool:
    """Plan only is ticked: the graph gets --dryRun, and queues nothing."""
    parm = node.parm("cf_plan_only")
    return bool(parm.eval()) if parm is not None else False


def refresh(node, said: set | frozenset = frozenset()) -> list[str]:
    """Write the node's rows from its form, as the farm writes them, and return what the farm
    refuses in it, in sentences. With the farm away, rows that still match the form stand.
    `said`: the farm's problems of these fields are left out of what is returned (said already)."""
    state = _state(node)
    plan_only = plans_only(node)
    for first in (True, False):
        params, publish_on, pub = form_values(node, state)
        asked = {"params": params, "publish": publish_on, "publish_params": pub}
        if plan_only:          # only when on: a node asked before this field existed still matches its form
            asked["dry_run"] = True
        context = node_destination(node) if publish_on else None
        if context:            # only with one: a node asked before this existed still matches its form
            asked["context"] = context
        try:
            got = farm.dispatch_options(state["workflow"], params, publish=publish_on, publish_params=pub,
                                        dry_run=plan_only, show=pub.get("show") or _eval(node, "cf_pub_show")
                                        or PanelModel.rdo_context().get("show"),
                                        **({"context": context} if context else {}))
        except farm.FarmError as e:
            if state.get("asked") == asked and not state.get("problems"):
                return []
            return [f"{node.path()}: the farm can't be reached ({e}), and this node's form changed since the farm "
                    f"last wrote its options. Submit again once the farm answers."]
        offered = got.get("publish_options")
        if not first or not isinstance(offered, dict) or offered == state.get("publish_options") \
                or node.parm(GRAPH_PARM) is None:
            break
        # The farm's publish graph isn't what the node last heard (a show added, Dispatch template switched off):
        # what the form sends follows it, so it is asked once more, as the graph is now (decision 0328).
        state["publish_options"] = offered
        _save(node, state)
    problems = [p["text"] for p in got.get("problems") or []]
    if not got.get("ok") and not problems:
        problems = ["The farm refused this node's options."]
    # Refused: only the workflow's row stays, and the input row says why (input_row), so a job that got
    # submitted anyway fails with that sentence and not with half its settings.
    write_rows(node, (got.get("pairs") or []) if not problems else [["workflow", state["workflow"]]])
    state.update(asked=asked, problems=problems, options=got.get("options") or "")
    _save(node, state)
    pub_road(node)
    return [p["text"] for p in got.get("problems") or [] if p.get("field") not in said] if said else problems


def node_destination(node, pipe=None) -> dict | None:
    """The node's Context as the graph publishes to it: {show, shot}, the shot being its shot, asset or
    sequence, as dispatchGraph names its project and entity. None where the pipeline can't say: the
    farm then checks the publish only when the graph's job asks for the job, as before."""
    try:
        pipe = pipe or pipeline()
        where = pipe.words(pipe.context(node))
    except Exception:  # noqa: BLE001  no pipeline here, a Context the pipeline can't read
        return None
    entity = where.get("shot") or where.get("asset") or where.get("sequence")
    return {"show": where["project"], "shot": entity} if where.get("project") and entity else None


def missing(node, state: dict | None = None) -> list[tuple[str, str]]:
    """The fields the workflow needs that are empty on the node, [(param, sentence)]: said by the node
    itself, so that a submit with the farm away is stopped too (Peter, 7 December: "a check in place on
    submit to confirm all required fields are there")."""
    state = _state(node) if state is None else state
    out = []
    for spec in state.get("form") or []:
        if not spec.get("required") or spec.get("kind") not in ("string", "file", "folder"):
            continue
        label = (spec.get("label") or spec["param"]).rstrip(" *")
        if spec.get("input") and node.parm(other_slot(spec)["mode"]) is not None:
            slot = other_slot(spec)
            if not _given(node, slot):
                out.append((spec["param"], f"{node.path()}: {label} is required, and it names nothing. "
                                           + ("Type its path." if _mode(node, slot) == "path" else
                                              "Pick its placeholder's Type and Publish, or set it to A path.")))
        elif not _eval(node, spec["parm"]):
            out.append((spec["param"], f"{node.path()}: {label} is required, and it is empty. "
                                       f"Fill it in on the node's AI Farm folder."))
    return out


def submit_problems(node) -> list[str]:
    """What stops this node from being submitted, in sentences: a field the workflow needs left empty,
    what the farm refuses in its form, and an input it can't work out. [] for a node made before the
    form (it has no fields to read)."""
    state = _state(node)
    if "form" not in state:
        return []
    # Each placeholder first: what ShotGrid has of it now, and where this submit starts (From the job above),
    # which another input's reference carries in the rows the farm writes next (decision 0290).
    reads = {slot["param"]: _reads(node, slot, fresh=True) for slot in slots(node)}
    empty = missing(node, state)
    said = {f"params.{param}" for param, _ in empty}
    own = []
    for slot in slots(node):
        if slot["param"] is None:
            continue
        if reads[slot["param"]]:                      # its placeholder's own problem says it
            said.add(f"params.{slot['param']}")
            continue
        try:
            slot_value(node, slot)
        except NoMark:
            pass                                      # only a submit has it: the submit writes the row with it
        except Exception as e:  # noqa: BLE001  a path the graph refuses, a context the pipeline can't read
            own.append(str(e) if isinstance(e, InputError) else
                       f"{_at(node, slot)}its placeholder couldn't be worked out ({type(e).__name__}: {e}).")
            said.add(f"params.{slot['param']}")
    if _on(node, "cf_publish") and by_graph(node, state):
        why = graph_asks(node, state).get("why")         # no output left to publish, a tick without its template
        if why:
            own.append(f"{node.path()}: {why}")
    problems = [text for _, text in empty] + own + refresh(node, said=said)
    publish = reads.get(None, [])
    try:
        input_value(node)
    except NoMark:
        pass                                          # only a submit has it: the row says so should it lack one
    except InputError as e:
        if not publish:                               # else the publish's own problem says it already
            problems.append(str(e))
    return problems + [text for texts in reads.values() for text in texts] + wired_twice(node)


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


def on_lines(text: str, width: int = ERROR_WIDTH) -> str:
    """A problem on lines of `width` characters at most, for a box that doesn't wrap. A node's path or a
    publish's name is never cut: a word longer than a line keeps a line to itself."""
    return "\n".join(textwrap.fill(line, width, break_long_words=False, break_on_hyphens=False) or line
                     for line in text.splitlines())


def on_submit(node, errors: list | None = None) -> list[str]:
    """tractorSubmit's check of the node (its `tractorSubmitValidate` user data calls this), and
    the Check button's: the rows are written from the form, and each problem goes to `errors` as
    a NodeError, on lines its dialog can show. Nothing is raised: the submit would stop with a traceback.
    What is returned is the problems as written: the Check button's own dialog wraps them."""
    try:
        problems = submit_problems(node)
    except Exception as e:  # noqa: BLE001
        problems = [f"{node.path()}: AI Farm couldn't check this node ({type(e).__name__}: {e}). "
                    f"Tell the farm's admins."]
    if errors is not None:
        errors.extend(node_error(node, on_lines(text)) for text in problems)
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
    if kind == "file":            # a geometry, cache or camera file: any file the browser shows
        shown = getattr(hou.fileType, "Any", hou.fileType.Image) if spec.get("file_takes") else hou.fileType.Image
        return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip,
                                      string_type=hou.stringParmType.FileReference, file_type=shown)
    return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip)


def names_elsewhere(values: dict, context: dict) -> bool:
    """The panel's publish fields name a destination of their own: a name other than the session's shot
    or asset, or another show. Else the new node publishes to its Context (the session's, as it starts)."""
    name = str(values.get("shot") or "").strip()
    if not name:
        return False
    show = str(values.get("show") or "").strip()
    return name not in (context.get("shot"), context.get("asset")) or bool(show and show != context.get("show"))


def _publish_fields(hou, wf: dict, options: dict, values: dict, on: bool, here: bool = True,
                    dispatch: bool = False) -> list:
    """Publish when done and its fields, as the panel's form has them (the farm's publish keys).
    Where it publishes: the node's Context (ticked, the Context folder's one context), else a Type
    (asset, sequence, shot) and a name of a show (decision 0246). A workflow the farm can't publish
    says so in their place.

    A workflow the farm's own publish graph publishes (`options` has its `graph`, decision 0328) has that
    road's rows too, shown where the node's destination is a show the graph publishes to (pub_road sets the two
    hidden toggles their conditions read): a line saying the road, the outputs in a line, Dispatch template
    (`dispatch`: ticked from the start) with its template in a line, and Outputs and template…; the Nuke
    template is hidden there. The fields that decide the road call pub_road."""
    why = options.get("why") if wf.get("publish") else "the farm has no publish for this workflow's result"
    if why:
        return [hou.LabelParmTemplate("cf_pub_why", "Publish when done", column_labels=(f"Not available: {why}",))]
    graph = bool(options.get("graph"))
    python = hou.scriptLanguage.Python
    follow = {"script_callback": ROAD_CALL, "script_callback_language": python} if graph else {}
    toggle = hou.ToggleParmTemplate(
        "cf_publish", "Publish when done", default_value=bool(on),
        help=("Once the AI job is done. In a show the farm's own publish graph publishes to: each output its own "
              "publish, registered in ShotGrid. In any other: a Nuke template rendered with the frames on Tractor "
              "(Daiquiri), with a daily in Artist Review." if graph else
              "A Nuke template rendered with the frames on Tractor (Daiquiri), with a daily in Artist Review, "
              "once the AI job is done."))
    steps = [str(s) for s in options.get("steps") or []]
    keys = [str(k) for k in options.get("templates") or []]
    labels = [(options.get("labels") or {}).get(k) or PanelModel.template_label(k) for k in keys]
    want = values.get("template") if values.get("template") in keys else options.get("template")
    kinds = [k for k, _ in PUB_KINDS]
    kind = str(values.get("kind") or "shot")
    where = [
        hou.ToggleParmTemplate(HERE_PARM, "Publish to the node's Context", default_value=bool(here),
                               help="The asset or shot of the Context folder above this node's form, the one "
                                    "the job runs in. Untick to publish to another asset, sequence or shot.",
                               **follow),
        hou.StringParmTemplate("cf_pub_show", "Show", 1, default_value=(str(values.get("show") or ""),),
                               help="The show of the name below. Empty: the show of this node's Context.", **follow),
        hou.MenuParmTemplate("cf_pub_kind", "Type", kinds, [label for _, label in PUB_KINDS],
                             default_value=kinds.index(kind) if kind in kinds else kinds.index("shot"),
                             help="What the name below is: a sequence gets one Version, linked to the sequence."),
        hou.StringParmTemplate("cf_pub_shot", "Name", 1, default_value=(str(values.get("shot") or ""),),
                               item_generator_script=MENU_SCRIPT.format("entity_menu"),
                               item_generator_script_language=python, menu_type=hou.menuType.StringReplace,
                               help="The asset, sequence or shot the result is published to, of the type above. "
                                    "Empty: this node's Context.", **follow),
    ]
    where[0].setConditional(hou.parmCondType.HideWhen, "{ cf_publish == 0 }")
    for t in where[1:]:
        t.setConditional(hou.parmCondType.HideWhen, "{ cf_publish == 0 } { %s == 1 }" % HERE_PARM)
    fields = [
        hou.StringParmTemplate("cf_pub_step", "Step", 1, default_value=(str(values.get("step") or ""),),
                               menu_items=steps, menu_labels=steps, menu_type=hou.menuType.StringReplace,
                               help="Empty: the workflow's own step.", **follow),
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
    if not graph:
        return [toggle] + where + fields
    hide, grey = hou.parmCondType.HideWhen, hou.parmCondType.DisableWhen
    off, other = "{ cf_publish == 0 }", "{ %s == 0 }" % GRAPH_PARM
    never = "{ %s != 2 }" % GRAPH_PARM              # always: a line is the node's to write, as an input's Reads
    marks = [hou.ToggleParmTemplate(name, name, default_value=False, is_hidden=True)
             for name in (GRAPH_PARM, OFFERED_PARM)]
    road = hou.LabelParmTemplate("cf_pub_road", "", column_labels=("",))
    try:
        road.setLabelParmType(hou.labelParmType.Message)
    except Exception:  # noqa: BLE001  an older Houdini: a plain label row
        pass
    road.setConditional(hide, off)
    fields[1].setConditional(hide, "%s { %s == 1 }" % (off, GRAPH_PARM))      # no Nuke template on the graph's road
    outs = hou.StringParmTemplate("cf_pub_outs_said", "Outputs", 1, default_value=("",),
                                  help="What is published, each output a publish of its own, and under which "
                                       "names. Outputs and template… changes it.")
    outs.setConditional(hide, f"{off} {other}")
    tick = hou.ToggleParmTemplate(
        "cf_dsp", "Dispatch template", default_value=bool(dispatch),
        help="After the publish, as Batchquiri does: a template the pipeline has published for Nuke or Houdini is "
             "dispatched on Tractor, reads what was just published and sends its own daily. Needs Publish when "
             "done.", **follow)
    # In sight on the graph's road and greyed until Publish when done is ticked (Peter, 13 December).
    tick.setConditional(hide, "%s { %s == 0 }" % (other, OFFERED_PARM))
    tick.setConditional(grey, off)
    said = hou.StringParmTemplate("cf_dsp_said", "Template", 1, default_value=("",),
                                  help="The template dispatched after the publish. Outputs and template… picks it.")
    said.setConditional(hide, "%s %s { %s == 0 }" % (off, other, OFFERED_PARM))
    for line in (outs, said):
        line.setConditional(grey, never)
    more = hou.ButtonParmTemplate(
        "cf_pub_more", "Outputs and template…", script_callback=MORE_CALL, script_callback_language=python,
        help="Which outputs are published and under which names, and the template dispatched after: the panel's "
             "own fields, for the shot or asset this node publishes to.")
    more.setConditional(hide, f"{off} {other}")
    # Dispatch template last, after Dry run, which stays with the publish as it covers both: _folder puts the two
    # in a section of their own (Peter, 14 December).
    return [toggle, road] + marks + where + fields[:-1] + [outs, more] + fields[-1:] + [tick, said]


def _entity_data(show: str) -> dict:
    """The show's assets, sequences and shots, as the farm's ShotGrid lookups have them, kept a minute.
    {} when the farm or ShotGrid can't say."""
    key, now = show.lower(), time.time()
    had = _entities.get(key)
    if had is None or now - had[0] > ENTITY_KEEP:
        try:
            data = farm.shotgrid_entities(show)
        except farm.FarmError:
            data = {}
        had = _entities[key] = (now, data)
    return had[1]


def entity_names(show: str, kind: str) -> list[str]:
    """The show's assets, sequences or shots. [] when the farm or ShotGrid can't say: the Name field still
    takes what is typed."""
    return [x["code"] for x in PanelModel.entity_items(_entity_data(show)) if x["kind"] == kind]


def entity_menu(node) -> list[str]:
    """The Name field's menu: the show's entities of the Type picked. The show: the Show field, else the
    node's Context's project. Never raises."""
    current = _eval(node, "cf_pub_shot")
    try:
        show = _eval(node, "cf_pub_show")
        if not show:
            pipe = pipeline()
            show = pipe.words(pipe.context(node)).get("project", "")
        names = entity_names(show, _eval(node, "cf_pub_kind") or "shot") if show else []
        return _menu(sorted(names, key=str.lower), current)
    except Exception:  # noqa: BLE001  no pipeline, no farm: the field still takes what is typed
        return _menu([], current)


def _publish_rows(hou, one_image: bool, slot: dict = MAIN) -> list:
    """An input's rows for A placeholder, as a PlaceholderRdo has them: its context (Current, the node's
    Context folder, or Custom, a show and an asset, sequence or shot of its own: decision 0290), which
    publish (its type and name, with the pipeline's menus, or typed), which version, and what that reads
    now. An input of one image also picks its frame."""
    python, pre, mode = hou.scriptLanguage.Python, slot["pre"], slot["mode"]
    files = bool(slot.get("file_takes"))
    if slot["param"] is None:                         # the node's Input: the calls nodes made before have
        call, type_call = READS_CALL, TYPE_CALL

        def script(menu: str) -> str:
            return MENU_SCRIPT.format(menu)
    else:
        call, type_call = READS_FOR.format(slot["param"]), TYPE_FOR.format(slot["param"])

        def script(menu: str) -> str:
            return MENU_FOR.format(menu, slot["param"])

    def named(name: str, label: str, menu: str, tip: str, callback: str | None = None):
        return hou.StringParmTemplate(pre + name, label, 1, default_value=("",), help=tip,
                                      item_generator_script=script(menu),
                                      item_generator_script_language=python, menu_type=hou.menuType.StringReplace,
                                      script_callback=callback or call, script_callback_language=python)
    kinds = [k for k, _ in PUB_KINDS]
    context = [
        hou.MenuParmTemplate(pre + "ctx", "Context", CONTEXTS, CONTEXT_LABELS, default_value=0,
                             script_callback=call, script_callback_language=python,
                             help="Where the publish is looked up. Current: the node's Context folder, as Houdini "
                                  "set it. Custom: a show and an asset, a sequence or a shot of this input's own."),
        named("show", "Show", "show_menu", "The show the publish is in. Empty: the node's Context's show."),
        hou.MenuParmTemplate(pre + "kind", "Entity", kinds, [label for _, label in PUB_KINDS],
                             default_value=kinds.index("shot"), script_callback=call,
                             script_callback_language=python, help="What the name below is."),
        named("entity", "Name", "place_menu", "The asset, sequence or shot the publish is in, as ShotGrid has it. "
              "The menu lists the show's ones of the Entity above.")]
    number = hou.IntParmTemplate(pre + "number", "Number", 1, default_value=(1,), min=1, min_is_strict=True,
                                 script_callback=call, script_callback_language=python)
    reads = hou.StringParmTemplate(pre + "reads", "Reads", 1, default_value=("",),
                                   help="What the publish reads now. Check looks again.")
    rows = context + [
        named("type", "Type", "type_menu", "The publish's type, as ShotGrid has it"
              + (" (precomp for a slapcomp's result)" if slot["param"] is None else "")
              + ". The menu lists the types its context has. Its name is then one row per token of the type's "
                "naming template, as on a PlaceholderRdo.", callback=type_call),
        named("name", "Publish", "name_menu", "The publish's name, as ShotGrid has it, for a type no flow names. "
              "The menu lists the ones of that type in its context. One that doesn't exist yet can be typed. Left "
              "empty, with Version From the job above: whatever the slapcomp above publishes of that type in this "
              "submit."),
        hou.MenuParmTemplate(pre + "version", "Version", RULES, RULE_LABELS, default_value=0,
                             script_callback=call, script_callback_language=python,
                             help="Which version the job reads, looked up when the job starts. Latest leaves out "
                                  "versions still in progress. From the job above is the version the job this "
                                  "node is wired after makes in this submit, whatever else is published "
                                  "meanwhile."),
        number]
    if slot.get("file_takes") == "cache":       # a static cache has no frames of its own (decision 0291)
        rows.append(hou.StringParmTemplate(
            pre + "frames", "Frames", 1, default_value=(_playbar(hou),),
            help="The frames the job uses of the cache, first-last (1001-1100). A cache that doesn't move, a static "
                 "asset say, has none of its own: this is how long the job runs. Filled from the playbar when the "
                 "node was made. Empty: the frames the cache's file says."))
    custom = ' { %sctx != "custom" }' % pre
    manual, numbered = ' { %sversion != "manual" }' % pre, ' { %sframe != "number" }' % pre
    # Publish only names a publish whose Type the pipeline's flows don't split into tokens (decision 0298), so it
    # shows once a Type is picked: before, a new node showed it, and read as the old one name field (decision 0302).
    flowed = ' { %s%s != "" } { %stype == "" }' % (pre, FLOW, pre)
    also = ["", custom, custom, custom, "", flowed, "", manual]   # when each row is hidden, beyond another mode
    also += [""] * (len(rows) - len(also))
    if one_image:
        frame = hou.IntParmTemplate(pre + "frame_number", "Frame number", 1, default_value=(1001,))
        rows += [hou.MenuParmTemplate(pre + "frame", "Frame", FRAMES, FRAME_LABELS, default_value=0,
                                      help="The workflow takes one image: which frame of the publish."), frame]
        also += ["", numbered]
    rows += [hou.StringParmTemplate(pre + "file", "Only files named", 1, default_value=("",),
                                    help="For a publish with several files: part of the name of the one to read. "
                                         + ("Empty: its file of a kind the workflow takes (a USD before an "
                                            "Alembic, which the job makes a USD of)." if files else
                                            "Empty: its only image sequence.")), reads]
    for t, more in zip(rows, also + ["", ""]):
        t.setConditional(hou.parmCondType.HideWhen, '{ %s != "publish" }' % mode + more)
    reads.setConditional(hou.parmCondType.DisableWhen, '{ %s != "" }' % mode)   # always: it is the node's to write
    rows.append(hou.StringParmTemplate(pre + FLOW, "Flow", 1, default_value=("",), is_hidden=True))
    return rows


def _token_row(hou, slot: dict, token: str, mandatory: bool):
    """One token of a placeholder's name (decision 0298): its menu lists what the context has published, given the
    tokens before it, as a PlaceholderRdo's."""
    python, which = hou.scriptLanguage.Python, slot["param"]
    t = hou.StringParmTemplate(
        slot["pre"] + TOKEN + token, token, 1, default_value=("",),
        help=f"The publish's {token}, a token of its type's naming template"
             + (", which every publish of the type has." if mandatory else
                f". Empty: {CI.default_token(token)}, as the pipeline names it."),
        item_generator_script=TOKEN_MENU.format(which, token), item_generator_script_language=python,
        menu_type=hou.menuType.StringReplace, script_callback=READS_CALL if which is None else READS_FOR.format(which),
        script_callback_language=python)
    t.setConditional(hou.parmCondType.HideWhen, '{ %s != "publish" }' % slot["mode"])
    return t


def _path_frame_rows(hou, slot: dict) -> list:
    """A path on an input of one image: which frame of the sequence or movie (decision 0296)."""
    pre, mode = slot["pre"], slot["mode"]
    menu = hou.MenuParmTemplate(pre + "pframe", "Frame", PATH_FRAMES, PATH_FRAME_LABELS, default_value=0,
                                help="The workflow takes one image. As typed: the frame after the path, or the file "
                                     "itself. Else the first, middle or last frame of the sequence or movie (or of "
                                     "the range after it), or a number.")
    number = hou.IntParmTemplate(pre + "pframe_number", "Frame number", 1, default_value=(1001,))
    menu.setConditional(hou.parmCondType.HideWhen, '{ %s != "path" }' % mode)
    number.setConditional(hou.parmCondType.HideWhen, '{ %s != "path" } { %spframe != "number" }' % (mode, pre))
    return [menu, number]


def _playbar(hou) -> str:
    """The playbar's range as a Frames row takes it, "" when Houdini doesn't say."""
    try:
        first, last = hou.playbar.frameRange()[:2]
        return f"{int(first)}-{int(last)}"
    except Exception:  # noqa: BLE001  no UI (hython): the cache's own frames
        return ""


def _input_section(hou, spec: dict, value, section):
    """Another input's section (decision 0290): A placeholder or A path, as the node's Input. A path the panel
    gave is A path as it stands; else it starts as A placeholder, Houdini's way (Peter, 8 December)."""
    slot = other_slot(spec)
    given = str(field_value(spec, value) or "")
    if given.startswith(CI.PREFIX):
        given, value = "", None       # the panel's placeholder (decision 0297): create() fills its rows
    menu = hou.MenuParmTemplate(slot["mode"], str(spec.get("label") or spec["param"]), INPUT_MODES, INPUT_LABELS,
                                default_value=INPUT_MODES.index("path" if given else "publish"),
                                script_callback=READS_FOR.format(spec["param"]),
                                script_callback_language=hou.scriptLanguage.Python,
                                help=("Required: the workflow needs it. " if spec.get("required") else
                                      "Optional: nothing picked, the workflow runs without it. ")
                                + "A placeholder stands for a publish, looked up when the job starts. A path is "
                                  "read as it is.")
    path_t = _field(hou, dict(spec, label="Path"), value)
    path_t.setConditional(hou.parmCondType.HideWhen, '{ %s != "path" }' % slot["mode"])
    one = spec.get("takes") == "image"
    name = "cf_f_" + slot["pre"][len("cf_"):].rstrip("_")
    return section(name, str(spec.get("label") or spec["param"]),
                   [menu, path_t] + (_path_frame_rows(hou, slot) if one else []) + _publish_rows(hou, one, slot))


# The header: the workflow's name and description, as the panels and the dashboard show a workflow
# (decision 0260). No picture: Houdini's parameter pane shows text only, the icon strip's icons are too
# small for a thumbnail, and the network editor's pictures are what Nuke's DAG dropped (decision 0258).
WRAP = 90


def header_texts(label: str, description: str | None) -> tuple[str, str]:
    """The header's two rows: the workflow's name, and its description broken into lines (the
    pane's Message label keeps the breaks it is given)."""
    import textwrap
    desc = " ".join(str(description or "").split())
    return str(label), "\n".join(textwrap.wrap(desc, WRAP))


def _header(hou, label: str, description: str | None) -> list:
    name, desc = header_texts(label, description)
    kinds = getattr(hou, "labelParmType", None)

    def row(parm: str, text: str, kind: str):
        # The type is set after: LabelParmTemplate's constructor takes no label_param_type, and a
        # keyword it doesn't know stops the whole AI Farm folder from being made.
        t = hou.LabelParmTemplate(parm, "", column_labels=(text,))
        try:
            t.setLabelParmType(getattr(kinds, kind))
        except Exception:  # noqa: BLE001  an older Houdini: a plain label row still names the workflow
            pass
        return t
    return [row("cf_workflow", name, "Heading")] + ([row("cf_description", desc, "Message")] if desc else [])


def _fill_header(node, label: str, description: str | None) -> None:
    """A Heading or a Message label shows its parm's value, not its column label: set both."""
    for parm, text in zip(("cf_workflow", "cf_description"), header_texts(label, description)):
        p = node.parm(parm)
        if p is not None and text:
            try:
                p.set(text)
            except Exception:  # noqa: BLE001  a Houdini whose label takes no value shows the column label
                pass


def _section(hou, name: str, label: str, items):
    simple = getattr(getattr(hou, "folderType", None), "Simple", None)
    kw = {"folder_type": simple} if simple is not None else {}
    return hou.FolderParmTemplate(name, label, parm_templates=tuple(items), **kw)


def _folder(hou, workflow_label: str, mode: str, path: str, settings: tuple = (), publish: tuple = (),
            one_image: bool = False, description: str | None = None, has_input: bool = True, inputs: tuple = (),
            input_file: str | None = None):
    """The AI Farm folder, top to bottom as the panel's form: the workflow's name and description,
    its input (`input_file`: what it takes when it is a file, geometry say, and not images), its other
    inputs (each A placeholder or A path: `inputs`, their sections), its settings, Publish when done,
    and Check."""
    def section(name: str, label: str, items):
        return _section(hou, name, label, items)
    menu = hou.MenuParmTemplate("cf_input", "Input", INPUT_MODES, INPUT_LABELS, default_value=INPUT_MODES.index(mode))
    path_t = hou.StringParmTemplate("cf_path", "Path", 1, default_value=(path,),
                                    string_type=hou.stringParmType.FileReference,
                                    **({"file_type": getattr(hou.fileType, "Any", hou.fileType.Image),
                                        "help": GEO_TIP} if input_file else
                                       {"help": "The frames, as the farm takes them: /path/x.%04d.exr 1001-1100"}))
    path_t.setConditional(hou.parmCondType.HideWhen, '{ cf_input != "path" }')
    try:
        head = _header(hou, workflow_label, description)
    except Exception:  # noqa: BLE001  the header must never cost the artist the form below it
        head = [hou.LabelParmTemplate("cf_workflow", "Workflow", column_labels=(workflow_label,))]
    # A workflow that takes no input (a prompt alone) has no Input section (decision 0277).
    rows = _publish_rows(hou, one_image, dict(MAIN, file_takes=input_file) if input_file else MAIN)
    framed = _path_frame_rows(hou, MAIN) if one_image else []
    parts = head + ([section("cf_f_input", "Input", [menu, path_t] + framed + rows)] if has_input else []) \
        + list(inputs)
    if settings:
        parts.append(section("cf_f_settings", "Settings", settings))
    if publish:
        # Dispatch template is a section of its own after Publish, as Input, Settings and Publish are (Peter, 14
        # December), in sight where its tick is: on the graph's road, where the farm offers it.
        dispatch = [t for t in publish if _parm_name(t) in DISPATCH_PARMS]
        parts.append(section("cf_f_publish", "Publish", [t for t in publish if _parm_name(t) not in DISPATCH_PARMS]))
        if dispatch:
            folder = section("cf_f_dispatch", "Dispatch template", dispatch)
            folder.setConditional(hou.parmCondType.HideWhen, "{ %s == 0 } { %s == 0 }" % (GRAPH_PARM, OFFERED_PARM))
            parts.append(folder)
    # The graph's --dryRun (decision 0236): the first submit of a new set-up can be a look, not a job.
    parts.append(hou.ToggleParmTemplate(
        "cf_plan_only", "Plan only", default_value=False,
        help="The graph job looks up the input (a publish's version), asks the farm whether it would take the job "
             "and its publish, says what it found in its Tractor log, and queues nothing. The jobs above still "
             "run. Turn it off for the real job."))
    parts.append(hou.ButtonParmTemplate(
        "cf_check", "Check", script_callback=CHECK_CALL, script_callback_language=hou.scriptLanguage.Python,
        help="What Tractor's submit would refuse in this node, said now: its settings, its input, its publish."))
    return section("comfyfarm", "AI Farm", parts)


def _arrange(group, form) -> None:
    """The node as the artist sees it: the pipeline's Context folder first, then the form (a placeholder's
    Current context is that folder: decision 0290), and the pipeline's Graph folder (the graph's path and
    its option rows, which the farm writes) hidden. A Houdini that won't do one of them still gets the
    form, below the rest."""
    try:
        group.insertAfter(group.findIndicesForFolder("Context"), form)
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
    try:
        given = input_value(node)
    except NoMark as e:                               # the Check button: no submit is running
        given = f"{e.reference} and this submit's Houdini workfile, added when Tractor submits"
    if not takes_input(node):
        given = "none: the workflow takes no input"
    lines = [f"{state.get('label') or state.get('workflow')} is ready: Tractor submits it with the renders.",
             f"Input: {given}"]
    if plans_only(node):
        lines.insert(1, "Plan only: the graph job says what it would do in its Tractor log, and queues nothing.")
    if _eval(node, "cf_input") == "publish" and node.parm("cf_in_reads") is not None:
        lines.append(f"Reads: {node.parm('cf_in_reads').eval()}")
    for slot in slots(node)[1 if takes_input(node) else 0:]:             # the other inputs (decision 0290)
        try:
            value = slot_value(node, slot) or "none"
        except NoMark as e:
            value = f"{e.reference} and this submit's Houdini workfile, added when Tractor submits"
        except Exception as e:  # noqa: BLE001  the check said why already
            value = str(e)
        lines.append(f"{slot['label']}: {value}")
        reads = node.parm(slot["pre"] + "reads")
        if _mode(node, slot) == "publish" and _given(node, slot) and reads is not None:
            lines.append(f"Reads: {reads.eval()}")
    if publish_on:
        dry = " (dry run: nothing goes to Tractor)" if pub.get("dry_run") else ""
        lines.append("Publish when done: yes" + (f", step {pub['step']}" if pub.get("step") else "") + dry)
        if by_graph(node, state):
            lines.append(f"Outputs: {outputs_line(node, state)}")
            if dispatch_on(node, state):
                lines.append(f"Dispatch template: {template_line(node, state)}")
    elif node.parm("cf_publish") is not None:
        lines.append("Publish when done: no")
    return "\n".join(lines)


def check_node(node) -> list[str]:
    """The node's Check button: what Tractor's submit would refuse, said now."""
    hou = H._hou()
    problems = on_submit(node)
    if problems:
        hou.ui.displayMessage("\n\n".join(problems), title="AI Farm", severity=hou.severityType.Warning)
    else:
        hou.ui.displayMessage(summary(node), title="AI Farm")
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
            merge = parent.createNode("merge", _unique(parent, "aifarm_merge"))
            merge.setInput(0, s)
            merge.setInput(1, node)
            _rewire(t, s, merge)
            joined = True
    if joined:
        return "beside the slapcomp, after the renders"
    return "after the renders" + ("" if tractors else ": connect it to the Tractor node")


def create(wf: dict, raw: dict | None = None, publish_on: bool = False, pub_values: dict | None = None,
           input_param: str | None = None, anchor=None, parent=None):
    """An AI Farm dispatch node for the workflow: its form filled from `raw` (the panel's form),
    its rows written by the farm, wired from `anchor` (or the selected node). Returns (node, how
    it is wired, and what its form still needs). ValueError when the workflow can't run from the
    farm's graph at all: no node then. A path in the form's input field is A path as it stands.
    A form that gives none leaves it to the node (`start`): a placeholder for what the slapcomp
    above publishes in this submit."""
    hou = H._hou()
    raw = dict(raw or {})
    pub = dict(pub_values or {})
    # What the panel's form asked of a publish by the farm's own graph (decision 0326): kept on the node, not
    # fields of its own. `road` and `why` are the form's words about itself.
    asks = {k: pub.pop(k, None) for k in CP_KEYS}
    for k in ("road", "why"):
        pub.pop(k, None)
    # The param the node's Input feeds (decision 0277): the farm says; the panel's form has it under its name.
    guess = main_input(wf)
    params = {k: v for k, v in raw.items() if k not in (input_param, guess)}
    here = not names_elsewhere(pub, PanelModel.rdo_context())
    sent = publish_params(pub, here=here) if publish_on else {}
    got = farm.dispatch_options(wf["name"], params, publish=publish_on, publish_params=sent,
                                show=(pub.get("show") or PanelModel.rdo_context().get("show")) if publish_on else None)
    if not got.get("workflow") or not got.get("graph"):
        raise ValueError(" ".join(p["text"] for p in got.get("problems") or []) or "The farm refused the options.")
    main = got["input_param"] if "input_param" in got else guess            # an older farm doesn't say
    label = (got.get("workflow") or {}).get("label") or wf.get("label") or wf["name"]
    description = (got.get("workflow") or {}).get("description") or wf.get("description")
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
    one = any(p.get("name") == main and p.get("takes") == "image" for p in wf.get("params") or [])
    files = next((p.get("file_takes") for p in wf.get("params") or [] if p.get("name") == main
                  and p.get("type") not in INPUT_TYPES and not p.get("takes")), None)
    mode, path = mode_for(raw, main if main in raw else input_param)
    specs = form_specs(wf, main)
    group = node.parmTemplateGroup()
    _arrange(group, _folder(hou, label, mode or "publish", path,
                            settings=tuple(_field(hou, s, raw.get(s["param"])) for s in specs if not s.get("input")),
                            publish=tuple(_publish_fields(hou, wf, options, pub, publish_on, here=here,
                                                          dispatch=bool(asks["dispatch_template"]))),
                            one_image=one, description=description, has_input=main is not None,
                            inputs=tuple(_input_section(hou, s, raw.get(s["param"]), partial(_section, hou))
                                         for s in specs if s.get("input")), input_file=files))
    node.setParmTemplateGroup(group)
    _fill_header(node, label, description)
    keep = ("param", "parm", "kind", "label", "required", "input", "takes", "file_takes")
    graph = {}
    if options.get("graph") and not options.get("why"):
        graph = {"publish_options": {k: options.get(k) for k in ("graph", "no_template", "dry_run")},
                 **({"outputs": asks["outputs"]} if asks["outputs"] else {}),
                 **({"dispatch": asks["dispatch_template"]} if asks["dispatch_template"] else {})}
    _save(node, {"workflow": wf["name"], "label": label, "input": main, **({"input_file": files} if files else {}),
                 "form": [{k: s[k] for k in keep if k in s} for s in specs], **graph})
    node.setUserData(HOOK_DATA, HOOK)
    write_rows(node, [["workflow", wf["name"]]])
    node.parm("graphOptionValue_0").setExpression(INPUT_EXPR, hou.exprLanguage.Python)
    problems = refresh(node)                    # the rows, from the form as the node has it
    node.setComment(f"AI Farm: {label}")
    how = wire(node, anchor) if anchor is not None else "not wired: connect it between the renders and Tractor"
    if not mode and main is not None:
        start(node)
    for slot in slots(node):           # the panel's placeholders (decision 0297), into the node's own rows
        given = str(raw.get(main if slot["param"] is None else slot["param"]) or "")
        if given.startswith(CI.PREFIX):
            fill_from_reference(node, slot, given)
            show_reads(node, which=slot["param"])
    if problems:
        how += ". Its form still needs: " + " ".join(problems)
    node.moveToGoodPosition()
    return node, how


# ============================================================== the menu (needs Houdini)
INPUT_TYPES = ("sequence", "image_sequence")
GRAPH_INPUT = "input"             # the image input the graph's --input gives: the node's Input
NO_INPUT = "none"                 # the input row of a workflow that takes none (--inputParam none)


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
    default (a prompt). The inputs are the node's to pick (A placeholder or A path), the output folder
    and the rest are the farm's defaults."""
    return [p for p in wf.get("params") or [] if p.get("required") and p.get("default") in (None, "")
            and p.get("type") not in INPUT_TYPES + ("output_folder", "bool") and not p.get("takes")
            and not p.get("file_takes")]


# ---- the ROP network's own right-click menu (the Tab menu), as Nuke's node graph has it (decision 0232)
TOOLS_FILE = "comfyfarm_workflows.shelf"
TOOL_PREFIX = "comfyfarm_wf_"
MENU = "AI Farm"
_WORKFLOW = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")       # a workflow's name, as the farm writes them
_menu_written: dict = {}


def menu_tools(tree: list | None, workflows: list[dict]) -> list[dict]:
    """One Tab-menu tool for each workflow the farm offers, in the menus' order: {name, label,
    submenu, workflow}, the submenu AI Farm/Provider/Task as Nuke's. One the show may not use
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
             "<!-- Written by AI Farm from the farm's menus, and written again when they change: "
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


def loaded_tools() -> dict:
    """The farm's tools this Houdini has now: {name: {label, file, submenus}}. {} where it can't say."""
    hou = H._hou()
    try:
        found = hou.shelves.tools()
    except Exception:  # noqa: BLE001  a Houdini without shelves
        return {}
    out = {}
    for name, tool in (found or {}).items():
        if not str(name).startswith(TOOL_PREFIX):
            continue
        out[str(name)] = {"label": _ask(tool, "label"), "file": _ask(tool, "filePath"),
                          "submenus": [str(x) for x in (_ask(tool, "toolMenuLocations", ()) or ())]}
    return out


def _ask(tool, method: str, default=""):
    try:
        return getattr(tool, method)()
    except Exception:  # noqa: BLE001  a Houdini whose hou.Tool lacks it: the check says less
        return default


def menu_check(tools: list[dict], loaded: dict, path: str) -> list[str]:
    """Why a workflow the farm offers isn't in the right-click menu as written, one sentence each: [] when
    every tool is there, from our file, with its label and under its submenu. `loaded` is loaded_tools()."""
    out = []
    norm = os.path.normcase
    for t in tools:
        got = loaded.get(t["name"])
        where = f"{t['submenu']} > {t['label']}"
        if got is None:
            out.append(f"{where}: Houdini hasn't loaded it ({t['name']}).")
        elif got.get("file") and norm(os.path.abspath(str(got["file"]))) != norm(os.path.abspath(path)):
            out.append(f"{where}: Houdini has it from another file, {got['file']}.")
        elif got.get("label") and got["label"] != t["label"]:
            out.append(f"{where}: Houdini has it labelled {got['label']}.")
        elif got.get("submenus") and t["submenu"] not in got["submenus"]:
            out.append(f"{where}: Houdini has it under {', '.join(got['submenus'])}.")
    return out


def _warn(text: str):
    hou = H._hou()
    hou.ui.displayMessage(text, title="AI Farm", severity=hou.severityType.Warning)


def refresh_menu(kwargs: dict | None = None):
    """AI Farm > Refresh the workflows menu, and the menu's own first entry: ask the farm for
    its menus for the session's show, and write them as the ROP network's right-click menu."""
    hou = H._hou()
    try:
        workflows = farm.workflows()
        tree = PanelModel(client=farm).load_catalog(PanelModel.rdo_context().get("show"))
        tools = menu_tools(tree, workflows)
        before = loaded_tools()                           # what the menu had when it was opened
        path, count = write_menu(tree, workflows)
    except farm.FarmError as e:
        return _warn(f"The farm can't be reached: {e}")
    except OSError as e:
        return _warn(f"The menu couldn't be written into your Houdini preferences: {e}")
    hou.ui.setStatusMessage(f"AI Farm: {count} workflows in the ROP network's right-click menu, under {MENU}.")
    report = menu_report(tools, before, loaded_tools(), path)
    if report:
        hou.ui.displayMessage(report, title="AI Farm", severity=hou.severityType.Warning)
    return count


def menu_report(tools: list[dict], before: dict, after: dict, path: str) -> str:
    """What Refresh tells the artist when the menu wasn't, or isn't, the farm's: which workflows were
    missing before it, and which still are and why. "" when both are whole, or Houdini can't say."""
    if not after:
        return ""                                 # a Houdini that can't list its tools: nothing to compare
    missing = [f"{t['submenu']} > {t['label']}" for t in tools if t["name"] not in before]
    still = menu_check(tools, after, path)
    if not (missing and before) and not still:
        return ""
    lines = [f"The farm offers {len(tools)} workflows for this show."]
    if missing and before:
        lines += [f"Before this refresh, the menu lacked {len(missing)} of them:"] + [f"  {m}" for m in missing]
    if still:
        lines += [f"Still not in the menu as written after it ({len(still)}):"] + [f"  {m}" for m in still]
    else:
        lines += ["They are all in the menu now."]
    lines += ["", f"The menu's file: {path}"]
    return "\n".join(lines)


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
    """A workflow picked in the ROP network's right-click menu (AI Farm > Provider > Task >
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
    try:
        made, how = create(wf, raw={}, input_param="input", anchor=anchor, parent=parent)
    except ValueError as e:
        return _warn(f"Couldn't create the node: {e}")
    try:
        if anchor is None and pane is not None:
            made.setPosition(pane.cursorPosition())
        made.setSelected(True, clear_all_selected=True)   # its form shows in the parameters
    except Exception:  # noqa: BLE001  where it stands is a nicety
        pass
    hou.ui.setStatusMessage(f"AI Farm: {made.name()} ({how})")
    return made


def add_from_menu(node):
    """Right-click a ROP > AI Farm: pick a workflow, fill in what it needs, and get its node
    wired after that ROP (after a slapcomp, or below the renders beside it), as Create node does."""
    hou = H._hou()

    def say(text: str):
        hou.ui.displayMessage(text, title="AI Farm", severity=hou.severityType.Warning)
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
    picked = hou.ui.selectFromTree(sorted(choices, key=str.lower), exclusive=True, title="AI Farm",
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
            close_choice=1, title="AI Farm")
        if button != 0:
            return None
        raw = {p["name"]: v.strip() for p, v in zip(needed, values)}
    try:
        made, how = create(wf, raw=raw, input_param="input", anchor=node)
    except ValueError as e:
        return say(f"Couldn't create the node: {e}")
    hou.ui.setStatusMessage(f"AI Farm: {made.name()} ({how})")
    return made
