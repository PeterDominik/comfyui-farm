"""Houdini -> comfy-farm: queue one comfy-farm job for the frames a ROP network made (decision 0198).

This is the only node of the `comfyfarm_houdini` graph (a PythonProcess, run inside the graph job). Houdini's
ComfyFarm dispatch node (a dispatch_graph_rdo, decision 0092) dispatches it through Rodeo's tractorSubmit as

    dispatchGraph <this graph> --afterjids [<the jobs above it>] --workflow <name> [--params "{..}"]
                  [--publish [--publishParams "{..}"]] [--dryRun] --input <frames>

so it runs once the renders (and the slapcomp, when the node is below it) are done. It is comfyfarm_trigger's
twin for frames instead of a ShotGrid Version; comfyfarm_trigger, which Daiquiri runs, is left as it is.

    --workflow <name>             the comfy-farm workflow to run                                   (required)
    --input <frames>              what the workflow reads, as the farm takes it: '/path/x.%04d.exr 1001-1100',
                                  one image, or a movie. 'latest:<frames>' takes the newest vN folder beside
                                  the one in the path, now (the slapcomp's render: nothing reserves its
                                  version, so the newest when its job is done is the one it made) (required)
    --params "{'prompt': '..'}"   more workflow params, a Python or JSON dict                      (optional)
    --publish                     publish the result when the job is done (the farm's defaults)    (optional)
    --publishParams "{..}"        changes to that publish: show, shot, step, template, description, dry_run.
                                  Without show and shot, the ROP's context (dispatchGraph's project and
                                  entity) gives them, else the farm reads them from the input's path (optional)
    --dryRun                      have the farm plan the job, and check the publish, and queue nothing

Standard library only, and Python 2.7 as well as 3, like comfyfarm_trigger: the graph job runs in the rez
build the show pins. It speaks the manager's REST API itself: the address from COMFYFARM_URL, else the "url"
in manager.json (COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE, /rdo/bank/comfy_farm), and
COMFYFARM_API_KEY if one is set.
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
PUBLISH_KEYS = ("show", "shot", "step", "template", "description", "dry_run")   # the farm's `publish` object
LATEST = "latest:"
ERROR = "error:"                                                   # the node's input row: why it has none
RANGE = re.compile(r"^(.*\S)\s+(-?\d+(?:-\d+)?)$")                 # 'path first-last' or 'path frame'
VERSION_DIR = re.compile(r"^v(\d+)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")                 # a show's or a shot's name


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


def _context_name(value):
    """dispatchGraph's project or entity as a plain name, or None (it may come as a dict or a path)."""
    if isinstance(value, dict):
        value = value.get("name") or value.get("code")
    text = _text(value).rstrip("/").rsplit("/", 1)[-1]
    return text if NAME.match(text) else None


def _publish_request(data):
    """The farm's `publish` object, or None. Show and shot: publishParams', else the ROP's context."""
    changes = _dict(data.get("publishParams"), "publishParams")
    unknown = sorted(set(changes) - set(PUBLISH_KEYS))
    if unknown:
        raise ValueError("publishParams has %s: the farm's publish takes %s." % (", ".join(unknown),
                                                                                 ", ".join(PUBLISH_KEYS)))
    if not data.get("publish"):
        if changes:
            _say("WARNING: publishParams without --publish: nothing will be published.")
        return None
    request = {}
    for key, given in (("show", data.get("project")), ("shot", data.get("entity"))):
        name = _context_name(given)
        if name:
            request[key] = name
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
        raise ValueError("No workflow: the ComfyFarm node's Graph Options need --workflow <name>.")
    given = _text(data.get("input"))
    if given.startswith(ERROR):        # the node couldn't work out its input when Tractor submitted it
        why = given[len(ERROR):].strip().rstrip(".")
        raise ValueError("The ComfyFarm node had no input when it was submitted: %s." % why)
    if not given or given == PLACEHOLDER:
        raise ValueError("No input: the ComfyFarm node's Graph Options need --input <frames>.")
    frames = latest(given[len(LATEST):].strip()) if given.startswith(LATEST) else given
    extra = _dict(data.get("params"), "params")
    publish = _publish_request(data)
    dry_run = bool(data.get("dryRun"))

    _say("python %s on %s, farm at %s" % (sys.version.split()[0], socket.gethostname(), _base_url()))
    if frames != given:
        _say("%s -> %s" % (given, frames))
    params = dict(extra)
    params["input"] = frames
    _say("workflow %s, params %s" % (workflow, json.dumps(params)))
    if publish is not None:
        _say("publish when done, asked for: %s" % json.dumps(publish))

    if dry_run:
        answer = _call("/api/v1/plan", {"workflow": workflow, "params": params, "show": None, "shot": None,
                                        "publish": publish})
        if publish is not None:
            verdict = answer.get("publish") or {}
            if verdict.get("why"):
                raise FarmError("Publishing would be refused: %s" % verdict["why"])
            if verdict.get("request"):
                _say("publish when done, as the farm completes it: %s" % json.dumps(verdict["request"]))
        _say("dry run: the farm accepts it, nothing was queued")
        return {"dry_run": True, "workflow": workflow, "input": frames, "publish": publish}

    name = "houdini %s %s" % (os.path.basename(frames.split(" ")[0]), workflow)
    job = _call("/api/v1/jobs", {"workflow": workflow, "params": params, "name": name[:200], "priority": 0,
                                 "show": None, "shot": None, "user": getpass.getuser(), "publish": publish})
    _say("queued job %s" % job.get("id"))
    if publish is not None:
        accepted = dict((job.get("info") or {}).get("publish_request") or {})
        accepted.pop("user", None)
        _say("it publishes when done: %s" % json.dumps(accepted or publish))
    return {"dry_run": False, "workflow": workflow, "input": frames, "job": job.get("id"), "publish": publish}
