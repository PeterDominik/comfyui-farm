"""Houdini's AI Farm dispatch node (decision 0092): a farm workflow in a ROP network, run by
Tractor after the renders, through the farm's Houdini graph (graphs/comfyfarm_houdini, decision
0198; Daiquiri's comfyfarm_trigger is left as it is).

The node is Rodeo's own dispatch_graph_rdo: tractorSubmit only submits nodes of its own types,
and gives each dispatch node a Tractor job that waits (--afterjids) for the jobs of the nodes
above it. So where the node is wired decides when the AI job runs:

  renders -> merge -> dispatch_nuke_rdo -> AI Farm -> tractor_rdo     after the slapcomp
  renders -> merge -> dispatch_nuke_rdo -\\
                  \\-> AI Farm ---------+-> merge -> tractor_rdo       beside it, after the renders

The node is a form (decision 0231): its AI Farm folder has the input, the workflow's settings
as fields (its other image inputs, a reference or a mask, as paths: decision 0277), and Publish
when done, as the panel's submission form has them. The pipeline's Graph
folder (the graph's path and its option rows) is hidden: the farm writes those rows from the form
(POST /api/v1/automates/dispatch, the same rules and writer as a Daiquiri Automate's) when the
node is made, when its Check button is pressed, and when Tractor submits (tractorSubmit runs the
node's `tractorSubmitValidate` user data first, and shows what it refuses in the node's Errors).
Plan only gives the graph its --dryRun: the job looks up its input, asks the farm, and queues nothing.
One row, `input`, stays a Python expression evaluated as Tractor submits: a placeholder for a
publish, or a typed path.

The Input "A placeholder" (decision 0233) stands for a publish, as a PlaceholderRdo does in Nuke: its
type and name in the node's own context, and a version rule (Latest, Latest Approved, Manual).
The node writes the graph a reference in words, and the graph job looks the version up when it
starts (graphs/comfyfarm_houdini, decision 0230). A wire then only says which jobs run first.
A fourth rule, From the job above (decision 0234), is the version those jobs make in this very
submit: the node tells the graph the submit's Houdini workfile, which the pipeline publishes anew
for each submit and hands to the slapcomp's job, and the newest version there was at the submit.
A node made after a slapcomp starts that way with its Publish left empty (decision 0237): the job
takes whatever precomp that slapcomp publishes in this submit, found by the workfile alone, so
nothing on the node has to be kept in step with the slapcomp's template. The node reads nothing
off the nodes above it any more: not the slapcomp's Previous Renders (the Auto input did, and it
names what the artist last looked at), not a render node's image path (The render ROP's frames
did, and Rodeo's USD render nodes carry none). A wire only says which jobs run first.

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

import comfyfarm_client as farm
import comfyfarm_houdini as H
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
        return check(value, node.path())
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
    return ("path", typed) if typed else ("", "")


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

    def types(self, context) -> list:
        """The publish types the context has publishes of, as the pipeline's Type menus list them."""
        flows = tuple(flow.name for flow in self.store.getPublishFlows())
        return [str(t) for t in self.store.getAllPublishTypes(context, flows)]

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


def publish_words(node) -> dict:
    """What the node's form says of its publish: {type, name, version, frame, file}, with the
    version 'latest', 'approved', 'job' or a number, and no name when the Publish is left empty
    for the job above to say. InputError for what is missing."""
    kind, name = _eval(node, "cf_in_type"), _eval(node, "cf_in_name")
    rule = _eval(node, "cf_in_version") or "latest"
    for value, label in ((kind, "Type"), (name, "Publish")):
        if not value and label == "Publish" and rule == "job":
            continue                  # whatever the slapcomp above publishes of that type (decision 0237)
        if not value:
            raise InputError(f"{node.path()}: Input is A placeholder, and its {label} is empty. Pick one from its "
                             f"menu, or type it as ShotGrid has it."
                             + (" Only Version From the job above can leave it empty: the job then takes whatever "
                                "the slapcomp above publishes." if label == "Publish" else ""))
        if len(value.split()) != 1:
            raise InputError(f"{node.path()}: the publish's {label} is {value}: it is one word, as ShotGrid has it.")
    words = {"type": kind, "version": rule}
    if name:
        words["name"] = name
    if words["version"] == "manual":
        number = node.parm("cf_in_number")
        words["version"] = int(number.eval()) if number is not None else 0
        if words["version"] < 1:
            raise InputError(f"{node.path()}: Version is Manual, and its number is {words['version']}. Give the "
                             f"version's number, or pick Latest.")
    frame = _eval(node, "cf_in_frame")                # a workflow of one image has the field
    if frame == "number":
        words["frame"] = int(node.parm("cf_in_frame_number").eval())
    elif frame:
        words["frame"] = frame
    part = _eval(node, "cf_in_file")
    if part:
        if len(part.split()) != 1:
            raise InputError(f"{node.path()}: Only files named is {part}: give one part of a file's name.")
        words["file"] = part
    return words


def publish_reference(node, pipe=None) -> str:
    """The `input` row for a publish, as the farm's graph reads one (graphs/comfyfarm_houdini,
    decision 0230): `publish: project=bri3 asset=envSchool type=precomp name=... version=latest`.
    The entity is the node's own context, as its Context rows say."""
    words = publish_words(node)
    pipe = pipe or pipeline()
    where = pipe.words(pipe.context(node))
    if not where.get("project") or not (where.get("asset") or where.get("sequence")):
        raise InputError(f"{node.path()}: Input is A placeholder, and the node's Context names no asset or shot. "
                         f"Set it in the node's Context rows.")
    parts = [f"{k}={where[k]}" for k in ("project", "sequence", "shot", "asset") if where.get(k)]
    parts += [f"{k}={words[k]}" for k in ("type", "name", "version", "frame", "file") if k in words]
    if words["version"] == "job":
        parts += submit_words(node, words, where, pipe, "publish: " + " ".join(parts))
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


def submit_words(node, words: dict, where: dict, pipe, so_far: str = "") -> list[str]:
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
            raise NoMark(f"{node.path()}: the Publish is left empty, for whatever {words['type']} the slapcomp above "
                         f"publishes, and no job above has published this submit's Houdini workfile, which is how "
                         f"the farm finds it. Pick the Publish from its menu, and tell the farm's admins.", so_far)
        return out
    before = _state(node).get("before") or {}
    if before.get("of") == _of(words, where):
        out.append(f"after={int(before['n'])}")
    if not out:
        raise InputError(f"{node.path()}: Version is From the job above, and the node can't tell this submit "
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


def unnamed_state(node, kind_: str, above: list) -> tuple[str, list[str]]:
    """The Publish left empty with From the job above (decision 0237): the job takes whatever
    publish of that type the slapcomp above makes in this submit, found by the submit's Houdini
    workfile. So nothing names it on the node, and a template that writes under another name than
    the artist expects is still read. Said from the wiring alone: nothing is asked of ShotGrid.
    It needs a slapcomp above that is not in asset review, whose job is not handed the workfile."""
    slaps = [n for n in above if kind(n) == SLAPCOMP]
    if not slaps:
        return "No slapcomp is above this node.", [
            f"{node.path()}: the Publish is left empty, which takes whatever {kind_} the slapcomp above publishes "
            f"in this submit, and no slapcomp (Dispatch Nuke) is above this node. Wire the node after the "
            f"slapcomp, or pick the Type and the Publish it reads from their menus (a render's, say)."]
    marked = [n for n in slaps if not _on(n, ASSET_REVIEW)]
    if not marked:
        return f"{slaps[0].name()} is in Asset Review Mode: pick the Publish.", [
            f"{node.path()}: the Publish is left empty, and {slaps[0].path()} is in Asset Review Mode. Its job is "
            f"then not handed this submit's Houdini workfile, which is how the farm tells the {kind_} it publishes "
            f"from any other. Pick the Publish from its menu: the job takes the version made since the submit."]
    return (f"Whatever {kind_} {marked[0].name()} publishes in this submit. The job finds it when it starts, by the "
            f"submit's Houdini workfile."), []


def publish_state(node, fresh: bool = False, pipe=None) -> tuple[str, list[str]]:
    """(what the publish reads now, in a line for the node; what stops a submit). The job looks
    again when it starts, so a version the jobs above still have to make is no problem here:
    only a publish or a version that nothing in this submit could make is."""
    words = publish_words(node)
    above = jobs_above(node)
    if "name" not in words:
        return unnamed_state(node, words["type"], above)
    pipe = pipe or pipeline()
    context = pipe.context(node)
    where = " ".join(pipe.words(context).values())
    label, rule = f"{words['type']} {words['name']}", words["version"]
    after = f"the job above ({above[0].name()})" if above else ""
    if rule == "job" and not above:               # said without ShotGrid: the wiring alone decides it
        return "No job is above this node.", [
            f"{node.path()}: Version is From the job above, and no job is above this node to make {label}. "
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
            f"{node.path()}: there is no {label} in {where}, and no job above this node that could publish it. "
            f"Pick the Publish from its menu, or wire the node after the job that publishes it."]
    have = ", ".join(f"v{n} {status}" for n, status in versions[-6:])
    picked = pick_version(versions, rule)
    if picked is None:
        if isinstance(rule, int):
            return f"{label} has no v{rule} ({have}).", [
                f"{node.path()}: {label} in {where} has no v{rule}. Its versions are {have}. Change Version."]
        if above:
            return f"{label} has no version {said} takes yet ({have}): {after} has to make one.", []
        return f"{label} has no version {said} takes ({have}).", [
            f"{node.path()}: {label} in {where} has no version that {said} takes ({have}), and no job above this "
            f"node that could make one. " + ("Approve one in ShotGrid, or set Version to Latest."
                                             if rule == "approved" else "Wait for its job, or change Version.")]
    number, status = picked
    line = f"{label} in {where}: {said} is v{number} ({status}) now."
    if isinstance(rule, int):
        state = "in progress, " if status in UNFINISHED else "omitted or deleted, " if status in GONE else ""
        line = f"{label} v{number} in {where} ({state}{status})."
        if status in GONE:
            return line, [f"{node.path()}: {label} v{number} in {where} was omitted or deleted ({status}). "
                          f"Change Version."]
    newer = [v for v in versions if v[0] > number and v[1] in UNFINISHED]
    if newer and not isinstance(rule, int):
        line += f" v{newer[-1][0]} is in progress: it is read once it is done."
    if not isinstance(rule, int):
        line += " The job takes the one there is when it starts."
    return line, []


def show_reads(node, fresh: bool = False) -> list[str]:
    """Write what the publish reads now into the node's Reads line, and return what stops a submit.
    Nothing is raised: this runs from a field's callback and from the submit's check."""
    if _eval(node, "cf_input") != "publish":
        return []
    try:
        line, problems = publish_state(node, fresh=fresh)
    except InputError as e:
        line, problems = str(e).split(": ", 1)[-1], [str(e)]
    except Exception as e:  # noqa: BLE001  ShotGrid away, a pipeline that changed
        line = f"Couldn't be looked up now ({type(e).__name__}: {e}). The job looks when it starts."
        problems = []
    reads = node.parm("cf_in_reads")
    if reads is not None:
        try:
            reads.set(line)
        except Exception:  # noqa: BLE001  a locked parm: the line is a nicety
            pass
    if fresh:
        try:
            before = submit_start(node)
        except Exception:  # noqa: BLE001  not looked up: no number, rather than an older submit's
            before = None
        state = _state(node)
        if state.get("before") != before:
            state["before"] = before
            _save(node, state)
    return problems


def start(node) -> None:
    """What a new node reads when the form gave it no path (decision 0237): the placeholder for
    what the slapcomp above publishes in this submit. A placeholder, Type precomp, the Publish
    left empty, Version From the job above. After a slapcomp nothing is left to set. Anywhere
    else its Check says what it waits for, and the artist picks the Type and the Publish it reads
    (a render's, say). A workflow of one image takes the frame at the playbar."""
    values = {"cf_input": "publish", "cf_in_type": PRECOMP, "cf_in_name": "", "cf_in_version": "job"}
    if node.parm("cf_in_frame") is not None:            # one image: the frame the artist is looking at
        values.update(cf_in_frame="number", cf_in_frame_number=int(H._hou().frame()))
    for name, value in values.items():
        node.parm(name).set(value)
    show_reads(node)


def submit_start(node, pipe=None) -> dict | None:
    """For From the job above: the newest version the publish has now, noted as the submit is
    checked (ShotGrid was just asked), for the graph job to take a newer one. None for the other
    rules, and for a Publish left empty (the submit's workfile alone finds that one)."""
    words = publish_words(node)
    if words["version"] != "job" or "name" not in words:
        return None
    pipe = pipe or pipeline()
    context = pipe.context(node)
    versions = pipe.versions(context, words["type"]).get(words["name"])
    return {"of": _of(words, pipe.words(context)), "n": newest_done(versions)}


def _menu(items, current: str) -> list[str]:
    """A string field's menu, as Houdini takes it (token, label, token, label...): the items, and
    the field's own value when it isn't one of them, so that picking never loses what was typed."""
    items = [str(i) for i in items if str(i)]
    if current and current not in items:
        items.append(current)
    return [x for item in items for x in (item, item)]


def type_menu(node) -> list[str]:
    """The Type field's menu: the publish types the node's context has. Never raises."""
    try:
        pipe = pipeline()
        return _menu(pipe.types(pipe.context(node)), _eval(node, "cf_in_type"))
    except Exception:  # noqa: BLE001  no pipeline, ShotGrid away: the field still takes what is typed
        return _menu([], _eval(node, "cf_in_type"))


def name_menu(node) -> list[str]:
    """The Publish field's menu: left empty (with From the job above, whatever the slapcomp above
    publishes), then the publishes of that type in the node's context. Never raises."""
    try:
        pipe, kind_ = pipeline(), _eval(node, "cf_in_type")
        names = sorted(pipe.versions(pipe.context(node), kind_), key=str.lower) if kind_ else []
        return ["", ANY_LABEL] + _menu(names, _eval(node, "cf_in_name"))
    except Exception:  # noqa: BLE001
        return ["", ANY_LABEL] + _menu([], _eval(node, "cf_in_name"))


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
    label, default, help, choices, min, max, required}. All but the input the node's Input feeds
    (`input_name`; "" to work it out, None for a workflow with no input): another image input (a
    reference image, a mask) is a path field (decision 0277). A number with no default is a text
    field, so that empty still means the workflow's own."""
    if input_name == "":
        input_name = main_input(wf)
    out, used = [], set()
    for p in wf.get("params") or []:
        if input_name is not None and p["name"] == input_name:
            continue
        image = p.get("type") in INPUT_TYPES or bool(p.get("takes"))
        kind = "file" if image else KINDS.get(p.get("type") or "string", "string")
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
            tip = (tip + " " if tip else "") + FILE_TIP + ("" if p.get("required") else " Empty: none.")
        spec = {"param": p["name"], "parm": parm, "kind": kind, "default": p.get("default"), "help": tip,
                "label": (p.get("label") or p["name"]) + (" *" if needed else ""), "required": bool(needed)}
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
    here = node.parm(HERE_PARM)
    return params, True, publish_params(pub, here=here is not None and bool(here.eval()))


def publish_params(values: dict, here: bool = False) -> dict:
    """The publish fields as the farm's publishParams. `here` (Publish to the node's Context): no show,
    name or kind, the graph takes the node's Context. A show and a kind go only with a name: an empty
    name is the node's Context, and a show typed beside it would name another show's entity."""
    out = {k: v for k, v in values.items() if v not in (None, "", False)}
    if here or not str(out.get("shot") or "").strip():
        for key in ("show", "shot", "kind"):
            out.pop(key, None)
    return out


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
    params, publish_on, pub = form_values(node, state)
    asked = {"params": params, "publish": publish_on, "publish_params": pub}
    plan_only = plans_only(node)
    if plan_only:              # only when on: a node asked before this field existed still matches its form
        asked["dry_run"] = True
    context = node_destination(node) if publish_on else None
    if context:                # only with one: a node asked before this existed still matches its form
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
    problems = [p["text"] for p in got.get("problems") or []]
    if not got.get("ok") and not problems:
        problems = ["The farm refused this node's options."]
    # Refused: only the workflow's row stays, and the input row says why (input_row), so a job that got
    # submitted anyway fails with that sentence and not with half its settings.
    write_rows(node, (got.get("pairs") or []) if not problems else [["workflow", state["workflow"]]])
    state.update(asked=asked, problems=problems, options=got.get("options") or "")
    _save(node, state)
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
        if not _eval(node, spec["parm"]):
            label = spec.get("label") or spec["param"]
            out.append((spec["param"], f"{node.path()}: {label.rstrip(' *')} is required, and it is empty. "
                                       f"Fill it in on the node's AI Farm folder."))
    return out


def submit_problems(node) -> list[str]:
    """What stops this node from being submitted, in sentences: a field the workflow needs left empty,
    what the farm refuses in its form, and an input it can't work out. [] for a node made before the
    form (it has no fields to read)."""
    state = _state(node)
    if "form" not in state:
        return []
    empty = missing(node, state)
    said = {f"params.{param}" for param, _ in empty}
    problems = [text for _, text in empty] + refresh(node, said=said)
    publish = show_reads(node, fresh=True)            # a publish: what ShotGrid has of it now
    try:
        input_value(node)
    except NoMark:
        pass                                          # only a submit has it: the row says so should it lack one
    except InputError as e:
        if not publish:                               # else the publish's own problem says it already
            problems.append(str(e))
    return problems + publish + wired_twice(node)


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
    if kind == "file":
        return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip,
                                      string_type=hou.stringParmType.FileReference, file_type=hou.fileType.Image)
    return hou.StringParmTemplate(name, label, 1, default_value=(v,), help=tip)


def names_elsewhere(values: dict, context: dict) -> bool:
    """The panel's publish fields name a destination of their own: a name other than the session's shot
    or asset, or another show. Else the new node publishes to its Context (the session's, as it starts)."""
    name = str(values.get("shot") or "").strip()
    if not name:
        return False
    show = str(values.get("show") or "").strip()
    return name not in (context.get("shot"), context.get("asset")) or bool(show and show != context.get("show"))


def _publish_fields(hou, wf: dict, options: dict, values: dict, on: bool, here: bool = True) -> list:
    """Publish when done and its fields, as the panel's form has them (the farm's publish keys).
    Where it publishes: the node's Context (ticked, the Context folder's one context), else a Type
    (asset, sequence, shot) and a name of a show (decision 0246). A workflow the farm can't publish
    says so in their place."""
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
    kinds = [k for k, _ in PUB_KINDS]
    kind = str(values.get("kind") or "shot")
    python = hou.scriptLanguage.Python
    where = [
        hou.ToggleParmTemplate(HERE_PARM, "Publish to the node's Context", default_value=bool(here),
                               help="The asset or shot of the Context folder at the bottom of this node, the one "
                                    "the job runs in. Untick to publish to another asset, sequence or shot."),
        hou.StringParmTemplate("cf_pub_show", "Show", 1, default_value=(str(values.get("show") or ""),),
                               help="The show of the name below. Empty: the show of this node's Context."),
        hou.MenuParmTemplate("cf_pub_kind", "Type", kinds, [label for _, label in PUB_KINDS],
                             default_value=kinds.index(kind) if kind in kinds else kinds.index("shot"),
                             help="What the name below is: a sequence gets one Version, linked to the sequence."),
        hou.StringParmTemplate("cf_pub_shot", "Name", 1, default_value=(str(values.get("shot") or ""),),
                               item_generator_script=MENU_SCRIPT.format("entity_menu"),
                               item_generator_script_language=python, menu_type=hou.menuType.StringReplace,
                               help="The asset, sequence or shot the result is published to, of the type above. "
                                    "Empty: this node's Context."),
    ]
    where[0].setConditional(hou.parmCondType.HideWhen, "{ cf_publish == 0 }")
    for t in where[1:]:
        t.setConditional(hou.parmCondType.HideWhen, "{ cf_publish == 0 } { %s == 1 }" % HERE_PARM)
    fields = [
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
    return [toggle] + where + fields


def entity_names(show: str, kind: str) -> list[str]:
    """The show's assets, sequences or shots, as the farm's ShotGrid lookups have them, kept a minute.
    [] when the farm or ShotGrid can't say: the Name field still takes what is typed."""
    key, now = show.lower(), time.time()
    had = _entities.get(key)
    if had is None or now - had[0] > ENTITY_KEEP:
        try:
            data = farm.shotgrid_entities(show)
        except farm.FarmError:
            data = {}
        had = _entities[key] = (now, data)
    return [x["code"] for x in PanelModel.entity_items(had[1]) if x["kind"] == kind]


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


def _publish_rows(hou, one_image: bool) -> list:
    """The Input's rows for A placeholder, as a PlaceholderRdo has them: which publish (its type and
    name, with the pipeline's menus, or typed), which version, and what that reads now. The entity
    is the node's own Context. A workflow of one image also picks its frame."""
    python = hou.scriptLanguage.Python

    def named(name: str, label: str, menu: str, tip: str):
        return hou.StringParmTemplate(name, label, 1, default_value=("",), help=tip,
                                      item_generator_script=MENU_SCRIPT.format(menu),
                                      item_generator_script_language=python, menu_type=hou.menuType.StringReplace,
                                      script_callback=READS_CALL, script_callback_language=python)
    number = hou.IntParmTemplate("cf_in_number", "Number", 1, default_value=(1,), min=1, min_is_strict=True,
                                 script_callback=READS_CALL, script_callback_language=python)
    reads = hou.StringParmTemplate("cf_in_reads", "Reads", 1, default_value=("",),
                                   help="What the publish reads now. Check looks again.")
    rows = [
        named("cf_in_type", "Type", "type_menu", "The publish's type, as ShotGrid has it (precomp for a slapcomp's "
              "result). The menu lists the types the node's Context has."),
        named("cf_in_name", "Publish", "name_menu", "The publish's name, as ShotGrid has it. The menu lists the "
              "ones of that type in the node's Context. One that doesn't exist yet can be typed. Left empty, with "
              "Version From the job above: whatever the slapcomp above publishes of that type in this submit."),
        hou.MenuParmTemplate("cf_in_version", "Version", RULES, RULE_LABELS, default_value=0,
                             script_callback=READS_CALL, script_callback_language=python,
                             help="Which version the job reads, looked up when the job starts. Latest leaves out "
                                  "versions still in progress. From the job above is the version the job this "
                                  "node is wired after makes in this submit, whatever else is published "
                                  "meanwhile."),
        number]
    manual, numbered = ' { cf_in_version != "manual" }', ' { cf_in_frame != "number" }'
    also = ["", "", "", manual]                         # when each row is hidden, beyond another Input
    if one_image:
        frame = hou.IntParmTemplate("cf_in_frame_number", "Frame number", 1, default_value=(1001,))
        rows += [hou.MenuParmTemplate("cf_in_frame", "Frame", FRAMES, FRAME_LABELS, default_value=0,
                                      help="The workflow takes one image: which frame of the publish."), frame]
        also += ["", numbered]
    rows += [hou.StringParmTemplate("cf_in_file", "Only files named", 1, default_value=("",),
                                    help="For a publish with several file sequences: part of the name of the one "
                                         "to read. Empty: its only image sequence."), reads]
    for t, more in zip(rows, also + ["", ""]):
        t.setConditional(hou.parmCondType.HideWhen, '{ cf_input != "publish" }' + more)
    reads.setConditional(hou.parmCondType.DisableWhen, '{ cf_input != "" }')      # always: it is the node's to write
    return rows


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


def _folder(hou, workflow_label: str, mode: str, path: str, settings: tuple = (), publish: tuple = (),
            one_image: bool = False, description: str | None = None, has_input: bool = True):
    """The AI Farm folder, top to bottom as the panel's form: the workflow's name and description,
    its input, its settings, Publish when done, and Check."""
    simple = getattr(getattr(hou, "folderType", None), "Simple", None)

    def section(name: str, label: str, items):
        kw = {"folder_type": simple} if simple is not None else {}
        return hou.FolderParmTemplate(name, label, parm_templates=tuple(items), **kw)
    menu = hou.MenuParmTemplate("cf_input", "Input", INPUT_MODES, INPUT_LABELS, default_value=INPUT_MODES.index(mode))
    path_t = hou.StringParmTemplate("cf_path", "Path", 1, default_value=(path,),
                                    string_type=hou.stringParmType.FileReference,
                                    help="The frames, as the farm takes them: /path/x.%04d.exr 1001-1100")
    path_t.setConditional(hou.parmCondType.HideWhen, '{ cf_input != "path" }')
    try:
        head = _header(hou, workflow_label, description)
    except Exception:  # noqa: BLE001  the header must never cost the artist the form below it
        head = [hou.LabelParmTemplate("cf_workflow", "Workflow", column_labels=(workflow_label,))]
    # A workflow that takes no input (a prompt alone) has no Input section (decision 0277).
    parts = head + ([section("cf_f_input", "Input", [menu, path_t] + _publish_rows(hou, one_image))]
                    if has_input else [])
    if settings:
        parts.append(section("cf_f_settings", "Settings", settings))
    if publish:
        parts.append(section("cf_f_publish", "Publish", publish))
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
    mode, path = mode_for(raw, main if main in raw else input_param)
    specs = form_specs(wf, main)
    group = node.parmTemplateGroup()
    _arrange(group, _folder(hou, label, mode or "publish", path,
                            settings=tuple(_field(hou, s, raw.get(s["param"])) for s in specs),
                            publish=tuple(_publish_fields(hou, wf, options, pub, publish_on, here=here)),
                            one_image=one, description=description, has_input=main is not None))
    node.setParmTemplateGroup(group)
    _fill_header(node, label, description)
    _save(node, {"workflow": wf["name"], "label": label, "input": main,
                 "form": [{k: s[k] for k in ("param", "parm", "kind", "label", "required")} for s in specs]})
    node.setUserData(HOOK_DATA, HOOK)
    write_rows(node, [["workflow", wf["name"]]])
    node.parm("graphOptionValue_0").setExpression(INPUT_EXPR, hou.exprLanguage.Python)
    problems = refresh(node)                    # the rows, from the form as the node has it
    node.setComment(f"AI Farm: {label}")
    how = wire(node, anchor) if anchor is not None else "not wired: connect it between the renders and Tractor"
    if not mode and main is not None:
        start(node)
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
    default (a prompt). The input is worked out by the node, the output folder and the rest are
    the farm's defaults."""
    return [p for p in wf.get("params") or [] if p.get("required") and p.get("default") in (None, "")
            and p.get("type") not in INPUT_TYPES + ("output_folder", "bool") and not p.get("takes")]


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
