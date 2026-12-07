"""Daiquiri -> comfy-farm: queue one comfy-farm job for the ShotGrid Version that fired Daiquiri.

This is the only node of the `comfyfarm_trigger` graph (a PythonProcess, run inside the graph job).
Daiquiri dispatches the graph as

    dispatchGraph <this graph> --step .. --description .. --versionId <id> --sgEventId <id> <sg_options>

so the Daiquiri entity's `sg_options` carries what the graph needs besides the Version:

    --workflow <name>             the comfy-farm workflow to run                                   (required)
    --publish                     publish the result when the job is done: the manager then dispatches
                                  update_and_render_nuke for it. The farm's defaults apply (step from the
                                  workflow's manifest, template `default`, show and shot from the Version) and
                                  the daily's description is Daiquiri's own note              (optional)
    --publishParams "{'step': 'comp', 'template': 'default', 'description': '..', 'dry_run': True}"
                                  changes to that publish, the keys of the farm's `publish` object: show, shot,
                                  step, template, description, dry_run. `dry_run` makes it a dispatchGraph
                                  --dry-run (checked, nothing sent). Without --publish nothing is published
                                                                                              (optional)
    --params "{'prompt': '..'}"   more workflow params, a Python or JSON dict, merged over the
                                  default {'input': <the Version's link>}                      (optional)
    --dryRun                      have the farm plan the job, and check the publish, and queue
                                  nothing                                                      (optional)

Only the Version goes to the farm, as its link (the farm's README, "ShotGrid Version links"): the
manager asks ShotGrid for its frames and takes show, shot and output folder from the Version.

Standard library only, and Python 2.7 as well as 3, on purpose: the graph job runs in the rez build the
show pins, and older builds are Python 2.7 (rdo_graph_core 9.2), where the farm's own client (Python 3.7+)
can't even be imported. So this speaks the manager's REST API itself, as the client does: the address from
COMFYFARM_URL, else the "url" in manager.json (COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE,
/rdo/bank/comfy_farm), and COMFYFARM_API_KEY if one is set.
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
DESCRIPTION_LIMIT = 500                                            # the farm refuses a longer publish description
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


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
        print("[comfyfarm_trigger] %s" % text)
    except UnicodeError:
        print("[comfyfarm_trigger] %s" % text.encode("ascii", "replace"))
    sys.stdout.flush()


def _text(value):
    return "" if value is None else ("%s" % (value,)).strip()


def _version_id(value):
    text = _text(value)
    if not text.isdigit():
        raise ValueError("versionId must be a ShotGrid Version id, got %r." % (value,))
    return int(text)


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


def _short(note):
    """Daiquiri's note within the farm's limit: its markdown links lose their urls first, then the end is cut."""
    note = _text(note)
    if len(note) > DESCRIPTION_LIMIT:
        note = MARKDOWN_LINK.sub(r"\1", note)
    if len(note) > DESCRIPTION_LIMIT:
        note = note[:DESCRIPTION_LIMIT - 3].rstrip() + "..."
    return note


def _publish_request(data):
    """The farm's `publish` object (publish when the job is done), or None. --publish asks for it, with Daiquiri's
    own description for the daily; publishParams changes it (its description wins)."""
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
    note = _short(data.get("description"))
    if note:
        request["description"] = note
    request.update(changes)
    return request


def execute(processInput, processArguments=None):
    """Queue (or, with dryRun, only plan) the farm job for the Version.

    Args:
        processInput (:class:`GenericContainer`): versionId, workflow, params (dict), dryRun (bool), publish (bool),
            publishParams (dict) and description (Daiquiri's note).
        processArguments (None): Not used.

    Returns:
        dict: What was queued (job id) or planned.

    Raises:
        ValueError: When the workflow, the Version id or an option is missing or malformed.
        FarmError: When the farm refuses the input or can't be reached.
    """
    data = dict(processInput)
    workflow = _text(data.get("workflow"))
    if not workflow or workflow == PLACEHOLDER:
        raise ValueError("No workflow: put --workflow <name> in the Daiquiri entity's sg_options.")
    if _text(data.get("versionId")) == PLACEHOLDER:
        raise ValueError("No versionId: Daiquiri passes --versionId, a hand-run dispatch has to as well.")
    version_id = _version_id(data.get("versionId"))
    extra = _dict(data.get("params"), "params")
    publish = _publish_request(data)
    dry_run = bool(data.get("dryRun"))

    _say("python %s on %s, farm at %s" % (sys.version.split()[0], socket.gethostname(), _base_url()))

    # The farm gives the Version's link in the form it resolves, and says when ShotGrid has no such Version.
    row = _call("/api/v1/shotgrid/versions?ids=%d" % version_id)["rows"][0]
    link = row["input"]
    code = (row.get("version") or {}).get("code") or "%d" % version_id
    params = {"input": link}
    params.update(extra)
    _say("Version %d (%s) -> workflow %s, params %s" % (version_id, code, workflow, json.dumps(params)))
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
            else:
                _say("WARNING: the farm didn't say whether it would publish (an older manager?)")
        _say("dry run: the farm accepts it, nothing was queued")
        return {"dry_run": True, "version": version_id, "workflow": workflow, "input": link, "publish": publish}

    job = _call("/api/v1/jobs", {"workflow": workflow, "params": params, "name": "daiquiri %s %s" % (code, workflow),
                                 "priority": 0, "show": None, "shot": None, "user": getpass.getuser(),
                                 "publish": publish})
    _say("queued job %s" % job.get("id"))
    if publish is not None:
        accepted = dict((job.get("info") or {}).get("publish_request") or {})
        accepted.pop("user", None)
        _say("it publishes when done: %s" % json.dumps(accepted or publish))
    return {"dry_run": False, "version": version_id, "workflow": workflow, "input": link, "job": job.get("id"),
            "publish": publish}
