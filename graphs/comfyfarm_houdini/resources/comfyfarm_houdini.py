"""Houdini -> comfy-farm: queue one comfy-farm job for the frames a ROP network made (decision 0198).

This is the only node of the `comfyfarm_houdini` graph (a PythonProcess, run inside the graph job). Houdini's
AI Farm dispatch node (a dispatch_graph_rdo, decision 0092) dispatches it through Rodeo's tractorSubmit as

    dispatchGraph <this graph> --afterjids [<the jobs above it>] --workflow <name> [--params "{..}"]
                  [--publish [--publishParams "{..}"]] [--dryRun] --input <frames>

so it runs once the renders (and the slapcomp, when the node is below it) are done. It is comfyfarm_trigger's
twin for frames instead of a ShotGrid Version; comfyfarm_trigger, which Daiquiri runs, is left as it is.

    --workflow <name>             the comfy-farm workflow to run                                   (required)
    --input <frames>              what the workflow reads, as the farm takes it: '/path/x.%04d.exr 1001-1100',
                                  one image, or a movie. 'latest:<frames>' takes the newest vN folder beside
                                  the one in the path, now (the slapcomp's render: nothing reserves its
                                  version, so the newest when its job is done is the one it made).
                                  'publish: <key>=<value> ...' is a published file by name, looked up once,
                                  now, with the studio pipeline's own lookup (decision 0230):
                                      project=bri3 asset=envSchool        or  sequence=301011 shot=301011_0070
                                      type=precomp name=env.primary.main.defPart
                                      version=latest | approved | <number>          (latest when left out)
                                      version=job job=<workfile>:v<N> after=<N> by=<artist>   the version the
                                          jobs above made in this submit (decision 0234): the one whose
                                          stream names the submit's Houdini workfile, else the newest
                                          finished since the submit (it had v<after> then)
                                      type=precomp version=job job=<workfile>:v<N>   with no name=: whatever
                                          publish of that type the jobs above made in this submit, found by
                                          the submit's Houdini workfile alone (decision 0237)
                                      frame=first | middle | last | <number>        (a workflow of one image)
                                      file=<part of a file's name>      (a publish of several file sequences)
                                  A value of --params that starts with 'publish: project=' is looked up
                                  the same way (a workflow's other inputs).                        (required)
                                  An input that is a file (geometry, a cache, a camera, decision 0264) takes
                                  the publish's file of an extension it accepts, as the farm lists the
                                  workflow's inputs; one that is Alembic, or a USD published over Alembic,
                                  is first made one USD the farm reads (decision 0289, below).
    --inputParam <name>           the workflow's param --input feeds (decision 0277): its main input when that
                                  isn't named input; `none` for a workflow that takes no input (a prompt
                                  alone): --input is then left out of the job, and the job's show and shot
                                  are the node's context                       (optional, input when left out)
    --params "{'prompt': '..'}"   more workflow params, a Python or JSON dict                      (optional)
    --publish                     publish the result when the job is done (the farm's defaults)    (optional)
    --publishParams "{..}"        changes to that publish: show, shot, step, template, description, dry_run.
                                  Without show and shot, the ROP's context (dispatchGraph's project and
                                  entity) gives them, else the farm reads them from the input's path. Of a
                                  publish by the farm's own publish graph also `outputs` and
                                  `dispatch_template`, each a dict the farm reads and checks as it is
                                  (decision 0328)                                                  (optional)
    --dryRun                      have the farm plan the job, and check the publish, and queue nothing

Standard library only, and Python 2.7 as well as 3, like comfyfarm_trigger: the graph job runs in the rez
build the show pins. It speaks the manager's REST API itself: the address from COMFYFARM_URL, else the "url"
in manager.json (COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE, /rdo/bank/comfy_farm), and
COMFYFARM_API_KEY if one is set. The pipeline's packages (rdo_context, rdo_publish_pipeline) are imported
only when an input is a publish: a job that is given paths needs none of them.

A publish is looked up by comfyfarm_resolver.py beside this script, which build.py copies from the farm's
comfyfarm/publish/resolver.py (decision 0292): its file picking, and its Alembic made one USD (decision 0289), are
described there. The folder stands alone in the bank: copy it whole.
"""
from __future__ import print_function

import ast
import getpass
import json
import os
import re
import socket
import sys

try:  # Python 3
    from urllib.error import HTTPError, URLError
    from urllib.request import ProxyHandler, Request, build_opener
except ImportError:  # Python 2.7
    from urllib2 import HTTPError, ProxyHandler, Request, URLError, build_opener

try:
    STRING_TYPES = (basestring,)  # noqa: F821  Python 2: str and unicode
except NameError:
    STRING_TYPES = (str,)

SHARE = os.environ.get("COMFYFARM_SHARE", "/rdo/bank/comfy_farm")   # holds manager.json
PLACEHOLDER = "REQUIRED"                                           # the graph's default for what must be given
TIMEOUT = 30                                                       # seconds, per request
PUBLISH_KEYS = ("show", "shot", "kind", "step", "template", "description", "dry_run")   # the farm's `publish` object
GRAPH_KEYS = ("outputs", "dispatch_template")      # and, of a publish by the farm's own graph, these two dicts
LATEST = "latest:"
ERROR = "error:"                                                   # the node's input row: why it has none
RANGE = re.compile(r"^(.*\S)\s+(-?\d+(?:-\d+)?)$")                 # 'path first-last' or 'path frame'
VERSION_DIR = re.compile(r"^v(\d+)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")                 # a show's or a shot's name
NO_INPUT = "none"                                                  # --inputParam: the workflow takes no input


HERE = os.path.dirname(os.path.abspath(__file__))
RESOLVER = os.path.join(HERE, "comfyfarm_resolver.py")              # build.py's copy of comfyfarm/publish/resolver.py


def _load_resolver():
    """The lookup, comfyfarm_resolver.py beside this script (decision 0292), loaded by its path as Daiquiri loads
    this script: nothing on sys.path decides which copy it is."""
    if not os.path.isfile(RESOLVER):
        raise ImportError("%s is missing: the graph's folder in the bank is incomplete. Copy the whole "
                          "graphs/comfyfarm_houdini folder there again." % RESOLVER)
    try:
        import importlib.util
    except ImportError:  # Python 2.7
        import imp
        return imp.load_source("comfyfarm_resolver", RESOLVER)
    spec = importlib.util.spec_from_file_location("comfyfarm_resolver", RESOLVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = _load_resolver()
PUBLISH, PublishError, Pipeline = R.PUBLISH, R.PublishError, R.Pipeline
reference, resolve = R.reference, R.resolve


class FarmError(RuntimeError):
    """The farm refused the request or can't be reached; the message says why."""


def _base_url():
    """The manager's address: COMFYFARM_URL, else the url in manager.json."""
    url = os.environ.get("COMFYFARM_URL", "").strip().rstrip("/")
    if url:
        return url
    path = os.environ.get("COMFYFARM_ADDRESS_FILE") or os.path.join(SHARE, "manager.json")
    try:
        with open(path) as handle:
            url = (json.load(handle).get("url") or "").strip().rstrip("/")
    except (IOError, OSError, ValueError) as error:
        raise FarmError("Can't read the farm's address from %s: %s" % (path, error))
    if not url:
        raise FarmError("There is no url in %s." % path)
    return url


def _call(path, body=None):
    """The farm's JSON answer to GET `path`, or to POST `body` (a dict) to it."""
    headers = {"Accept": "application/json", "X-User": getpass.getuser()}
    key = os.environ.get("COMFYFARM_API_KEY")
    if key:
        headers["X-API-Key"] = key
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    base = _base_url()
    opener = build_opener(ProxyHandler({}))      # straight to the manager, whatever http_proxy says
    try:
        reply = opener.open(Request(base + path, data=data, headers=headers), timeout=TIMEOUT)
        return json.loads(reply.read().decode("utf-8", "replace") or "{}")
    except HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8", "replace")).get("detail")
        except Exception:  # noqa: BLE001  the body isn't ours: keep the status line
            detail = None
        raise FarmError(detail if isinstance(detail, STRING_TYPES)
                        else "HTTP %s from %s%s: %s" % (error.code, base, path, detail or error.reason))
    except URLError as error:
        raise FarmError("Can't reach the farm at %s from %s: %s" % (base, socket.gethostname(), error.reason))
    except (socket.timeout, socket.error) as error:
        raise FarmError("The farm at %s didn't answer from %s: %s" % (base, socket.gethostname(), error))


def _say(text):
    try:
        print("[comfyfarm_houdini] %s" % text)
    except UnicodeError:
        print("[comfyfarm_houdini] %s" % text.encode("ascii", "replace"))
    sys.stdout.flush()


R._say = _say                           # the lookup's lines in the job's log, as this script's


def _text(value):
    return "" if value is None else ("%s" % (value,)).strip()


def _dict(value, name):
    """A dict option (nothing given: {}). A dict literal or JSON text is accepted."""
    if not value:
        return {}
    if isinstance(value, STRING_TYPES):
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            value = json.loads(value)
    if not isinstance(value, dict):
        raise ValueError("%s must be a dict, got %r." % (name, value))
    return dict(value)


def latest(frames, listdir=os.listdir, isdir=os.path.isdir):
    """'latest:/s/precomp/x/v4/x_v4.%04d.exr 1001-1010' -> the same frames in the newest vN folder beside v4
    (v4 itself when it is the newest), the same vN in the file name. The version folder is the last folder of
    the path named v<digits>; its padding is kept."""
    path, rng = frames, ""
    m = RANGE.match(frames)
    if m:
        path, rng = m.group(1), " " + m.group(2)
    folders = path.split("/")
    at = next((i for i in range(len(folders) - 2, -1, -1) if VERSION_DIR.match(folders[i])), None)
    if at is None:
        raise ValueError("%s%s has no version folder (v<number>) to take the newest of." % (LATEST, frames))
    parent = "/".join(folders[:at]) or "/"
    old = folders[at]
    try:
        names = [n for n in listdir(parent) if VERSION_DIR.match(n) and isdir(os.path.join(parent, n))]
    except OSError as error:
        raise ValueError("Can't list the versions in %s: %s" % (parent, error))
    if not names:
        raise ValueError("There is no version folder in %s: did the slapcomp render?" % parent)
    newest = max(names, key=lambda n: int(VERSION_DIR.match(n).group(1)))
    folders[at] = newest
    if newest != old:
        last = len(folders) - 1
        folders[last] = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(old), newest, folders[last])
    return "/".join(folders) + rng


def input_kinds(workflow):
    """What each input of the workflow takes, as the farm lists its workflows: {param: {'takes': image | images |
    video}} for an image input, {param: {'takes': geometry | cache | camera | file, 'accepts': [extensions]}} for
    one that is a file (decision 0264). Asked once, when an input is a publish; {} when the farm doesn't say (the
    publish is then picked as an image input's)."""
    try:
        answer = _call("/api/v1/workflows")
    except FarmError as error:
        _say("WARNING: the farm didn't say what %s's inputs take (%s): a publish is read as images." % (
            workflow, error))
        return {}
    for item in (answer.get("workflows") or []) if isinstance(answer, dict) else []:
        if not isinstance(item, dict) or item.get("name") != workflow:
            continue
        kinds = {}
        for param in item.get("params") or []:
            if param.get("file_takes"):
                kinds[param["name"]] = {"takes": param["file_takes"], "accepts": list(param.get("accepts") or [])}
            elif param.get("takes"):
                kinds[param["name"]] = {"takes": param["takes"]}
        return kinds
    return {}


def _context_name(value):
    """dispatchGraph's project or entity as a plain name, or None (it may come as a dict or a path)."""
    if isinstance(value, dict):
        value = value.get("name") or value.get("code")
    text = _text(value).rstrip("/").rsplit("/", 1)[-1]
    return text if NAME.match(text) else None


def _publish_request(data):
    """The farm's `publish` object, or None. Show, shot and its kind: publishParams' when they name a shot, an
    asset or a sequence, else the ROP's context (the farm asks ShotGrid what its entity is). Of a publish by the
    farm's own graph it may hold `outputs` and `dispatch_template`, each a dict the farm reads and checks as it
    is (decision 0328), as comfyfarm_trigger passes them."""
    changes = _dict(data.get("publishParams"), "publishParams")
    unknown = sorted(set(changes) - set(PUBLISH_KEYS) - set(GRAPH_KEYS))
    if unknown:
        raise ValueError("publishParams has %s: the farm's publish takes %s." % (
            ", ".join(unknown), ", ".join(PUBLISH_KEYS + GRAPH_KEYS)))
    for key in GRAPH_KEYS:
        if key in changes and not isinstance(changes[key], dict):
            raise ValueError("publishParams' %s must be a dict, got %r." % (key, changes[key]))
    if not data.get("publish"):
        if changes:
            _say("WARNING: publishParams without --publish: nothing will be published.")
        return None
    request = {}
    for key, given in (("show", data.get("project")), ("shot", data.get("entity"))):
        name = _context_name(given)
        if name:
            request[key] = name
    if not changes.get("shot"):
        # The node's Context (decision 0246): its show goes with its entity, never a show of the node's own.
        changes.pop("show", None)
        changes.pop("kind", None)
    request.update(changes)
    return request


def execute(processInput, processArguments=None):
    """Queue (or, with dryRun, only plan) the farm job for the ROP network's frames.

    Args:
        processInput (:class:`GenericContainer`): workflow, input, params (dict), dryRun (bool), publish (bool),
            publishParams (dict), and dispatchGraph's context: project, entity.
        processArguments (None): Not used.

    Returns:
        dict: What was queued (job id) or planned.

    Raises:
        ValueError: When the workflow, the input or an option is missing or malformed.
        FarmError: When the farm refuses the job or can't be reached.
    """
    data = dict(processInput)
    workflow = _text(data.get("workflow"))
    if not workflow or workflow == PLACEHOLDER:
        raise ValueError("No workflow: the AI Farm node's Graph Options need --workflow <name>.")
    target = _text(data.get("inputParam")) or "input"
    if target == NO_INPUT:              # a workflow that takes no input (decision 0277): the node sends none
        return _queue(data, workflow, None, {}, {})
    if not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$", target):
        raise ValueError("--inputParam %s isn't a param's name." % target)
    given = _text(data.get("input"))
    if given.startswith(ERROR):        # the node couldn't work out its input when Tractor submitted it
        why = given[len(ERROR):].strip().rstrip(".")
        raise ValueError("The AI Farm node had no input when it was submitted: %s." % why)
    if not given or given == PLACEHOLDER:
        raise ValueError("No input: the AI Farm node's Graph Options need --input <frames>.")
    extra = _dict(data.get("params"), "params")

    _say("python %s on %s, farm at %s" % (sys.version.split()[0], socket.gethostname(), _base_url()))
    frames = latest(given[len(LATEST):].strip()) if given.startswith(LATEST) else given
    if frames != given:
        _say("%s -> %s" % (given, frames))
    # Every input that names a publish is looked up here, once, as the job starts (decision 0230).
    sources, pipeline, kinds = {}, None, None
    # A param is one only when it reads as the node writes it, 'publish: project=...': a prompt may say more.
    named = [(target, given)] + sorted((key, value.strip()) for key, value in extra.items()
                                       if key != target and isinstance(value, STRING_TYPES)
                                        and re.match(r"^%s\s*project=\S" % PUBLISH, value.strip()))
    for key, text in named:
        if not text.startswith(PUBLISH):
            continue
        ref = reference(text)
        pipeline = pipeline or Pipeline()
        kinds = input_kinds(workflow) if kinds is None else kinds
        source = resolve(ref, pipeline, kinds.get(key))
        rule = {"latest": "Latest", "approved": "Latest Approved", "job": "From the job above"}.get(
            ref["version"], "Manual")
        _say("%s: %s %s in %s, %s is v%d (%s)" % (key, source["type"], source["name"], source["where"], rule,
                                                 source["version"], source["status"] or "no status"))
        if source.get("how"):
            _say("%s: v%d because %s" % (key, source["version"], source["how"]))
        if source.get("converted"):
            _say("%s: read as one USD, made of %s" % (key, source["converted"]))
        _say("%s: %s" % (key, source["frames"]))
        sources[key] = source
        if key == target:
            frames = source["frames"]
        else:
            extra[key] = source["frames"]
    params = dict(extra)
    params[target] = frames
    return _queue(data, workflow, frames, params, sources)


def _queue(data, workflow, frames, params, sources):
    """Ask the farm for the job (or, with dryRun, only its plan). `frames`: the input as the farm gets it,
    None for a workflow that takes no input: the job's show and shot are then the node's context."""
    if frames is None:
        params = _dict(data.get("params"), "params")
        _say("python %s on %s, farm at %s" % (sys.version.split()[0], socket.gethostname(), _base_url()))
        _say("no input: %s takes none" % workflow)
    publish = _publish_request(data)
    dry_run = bool(data.get("dryRun"))
    show = (_context_name(data.get("project")) or None) if frames is None else None
    shot = (_context_name(data.get("entity")) or None) if frames is None else None
    # What each input was read from goes with the job, for its record and its provenance file (decision 0235):
    # the frames alone don't say which publish or version they are.
    told = dict((key, dict((k, v) for k, v in source.items() if k not in ("frames", "converted")
                           and v not in (None, "")))
                for key, source in sources.items())
    _say("workflow %s, params %s" % (workflow, json.dumps(params)))
    if publish is not None:
        _say("publish when done, asked for: %s" % json.dumps(publish))

    if dry_run:
        body = {"workflow": workflow, "params": params, "show": show, "shot": shot, "publish": publish}
        if told:
            body["published_inputs"] = told
        answer = _call("/api/v1/plan", body)
        if publish is not None:
            verdict = answer.get("publish") or {}
            if verdict.get("why"):
                raise FarmError("Publishing would be refused: %s" % verdict["why"])
            if verdict.get("request"):
                _say("publish when done, as the farm completes it: %s" % json.dumps(verdict["request"]))
        _say("dry run: the farm accepts it, nothing was queued")
        return {"dry_run": True, "workflow": workflow, "input": frames, "publish": publish, "sources": sources}

    name = "houdini %s %s" % (os.path.basename(frames.split(" ")[0]), workflow) if frames else "houdini " + workflow
    body = {"workflow": workflow, "params": params, "name": name[:200], "priority": 0, "show": show, "shot": shot,
            "user": getpass.getuser(), "publish": publish}
    if told:
        body["published_inputs"] = told
    job = _call("/api/v1/jobs", body)
    _say("queued job %s" % job.get("id"))
    if publish is not None:
        accepted = dict((job.get("info") or {}).get("publish_request") or {})
        accepted.pop("user", None)
        _say("it publishes when done: %s" % json.dumps(accepted or publish))
    return {"dry_run": False, "workflow": workflow, "input": frames, "job": job.get("id"), "publish": publish,
            "sources": sources}
