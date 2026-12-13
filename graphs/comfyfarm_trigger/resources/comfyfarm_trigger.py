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
                                  --dry-run (checked, nothing sent). Without --publish nothing is published.
                                  In a show the farm's own publish graph publishes to (decision 0323) also
                                  `outputs`, a dict of what is asked of each output ({'camera': False,
                                  'frames': {'tokens': {'name': 'mask'}}}), and `dispatch_template`, a dict
                                  naming the published template dispatched after the publish ({'graph': 'nuke',
                                  'step': 'comp', 'variant': 'main'}): passed on as they are, the farm checks
                                  them                                                        (optional)
    --params "{'prompt': '..'}"   more workflow params, a Python or JSON dict, merged over the
                                  default {'input': <the Version's link>}                      (optional)
    --inputParam <name>           the param the Version feeds when params don't name it, `input` when left out;
                                  `none` when every input is given in params (decision 0300)   (optional)
    --dryRun                      have the farm plan the job, and check the publish, and queue
                                  nothing                                                      (optional)

Each of the workflow's inputs in --params is one of three (decision 0300, the Automate tab writes them):

    'fired'  or  'fired middle'   the Version that fired it, as --inputParam's is; on an input of one image
                                  with its frame: first, middle, last or a number
    'publish: type=.. name=.. version=latest|approved [frame=..|frames=..] [file=..]'
                                  a placeholder on the Current context: looked up now on the Version's shot
                                  (or asset), so one Automate works on every shot it fires on
    'publish: project=.. asset=.. (or sequence=.. shot=..) type=.. name=.. version=..'
                                  a placeholder on a Custom context: the same publish for every Version
    anything else                 a path, as the farm takes it

A placeholder is looked up with the studio pipeline, by comfyfarm_resolver.py beside this script, which build.py
copies from the farm's comfyfarm/publish/resolver.py (decision 0292), as the Houdini graph does: an input that is a
file takes the publish's file of a kind it reads, and Alembic, or a USD over it, is first made one USD the farm reads
(decision 0289). The pipeline's packages are imported only then. The folder stands alone in the bank: copy it whole.

The job's outputs go to the shot of the Version that fired it, whatever its inputs are (Peter, 10 December): the
graph tells the farm so (outputs_at). With the Version as the input, as before, that is where they went anyway.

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
GRAPH_KEYS = ("outputs", "dispatch_template")      # and, of a publish by the farm's own graph, these two dicts
DESCRIPTION_LIMIT = 500                                            # the farm refuses a longer publish description
MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
NO_INPUT = "none"                                                  # --inputParam: params give every input
PARAM = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")               # a param's name
# A placeholder in params when the farm can't say which params are inputs: nothing but key=value words, as the
# Automate tab writes it. A prompt that starts with the same word ('publish: the fog rolls in') stays a prompt.
REFERENCE_ONLY = re.compile(r"^publish:(\s+[A-Za-z]+=\S+)+$")
HERE = os.path.dirname(os.path.abspath(__file__))
RESOLVER = os.path.join(HERE, "comfyfarm_resolver.py")              # build.py's copy of comfyfarm/publish/resolver.py


def _load_resolver():
    """The lookup, comfyfarm_resolver.py beside this script (decision 0292), loaded by its path as Daiquiri loads
    this script: nothing on sys.path decides which copy it is."""
    if not os.path.isfile(RESOLVER):
        raise ImportError("%s is missing: the graph's folder in the bank is incomplete. Copy the whole "
                          "graphs/comfyfarm_trigger folder there again." % RESOLVER)
    try:
        import importlib.util
    except ImportError:  # Python 2.7
        import imp
        return imp.load_source("comfyfarm_trigger_resolver", RESOLVER)
    spec = importlib.util.spec_from_file_location("comfyfarm_trigger_resolver", RESOLVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = _load_resolver()
PUBLISH, PublishError, Pipeline = R.PUBLISH, R.PublishError, R.Pipeline
# Where the artist changes a placeholder, as the lookup's messages name it; an Automate is never wired after a job.
R.ON, R.WIRED = "the Automate's input (Automate tab)", False
R.PIPELINE_HELP = ("The graph job needs rdo_context and rdo_publish_pipeline: add them to the graph's rezPackages "
                   "(graphs/comfyfarm_trigger/build.py), or give the Automate's input a path.")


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


R._say = _say                           # the lookup's lines in the job's log, as this script's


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
    own description for the daily; publishParams changes it (its description wins). Of a publish by the farm's own
    graph it may hold `outputs` and `dispatch_template`, each a dict the farm reads and checks as it is."""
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
    note = _short(data.get("description"))
    if note:
        request["description"] = note
    request.update(changes)
    return request


def input_kinds(workflow):
    """What each input of the workflow takes, as the farm lists its workflows: {param: {'takes': image | images |
    video}} for an image input, {param: {'takes': geometry | cache | camera | file, 'accepts': [extensions]}} for
    one that is a file (decision 0264). Asked once, when an input is fired or a placeholder; {} when the farm doesn't
    say (each is then read by its words alone, and a publish is picked as an image input's)."""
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


def _outputs_at(version):
    """Where the job's outputs go: the shot (or the show) of the Version that fired it, whatever its inputs are
    (decision 0300). None when the farm didn't say the Version's show (an older manager)."""
    at = dict((k, _text(version.get(k))) for k in ("show", "sequence", "shot") if _text(version.get(k)))
    return at if at.get("show") else None


def _inputs(workflow, params, link, version):
    """The params with each input the Automate named as fired or a placeholder replaced by what the farm reads
    (decision 0300): the Version's link (with its frame), or the publish's files, looked up now. -> (params, {input:
    the publish it read}). Only the workflow's inputs are read so: a prompt is text, whatever its words."""
    named = sorted((key, value.strip()) for key, value in params.items() if isinstance(value, STRING_TYPES)
                   and (R.FIRED.match(value.strip()) or value.strip().startswith(PUBLISH)))
    if not named:
        return params, {}
    kinds = input_kinds(workflow)
    out, sources, pipeline = dict(params), {}, None
    for key, text in named:
        if kinds and key not in kinds:
            continue                    # not an input: a prompt that happens to say it
        given = R.fired(text, link)
        if given is not None:
            out[key] = given
            _say("%s: the Version that fired it, %s" % (key, given))
            continue
        if not kinds and not REFERENCE_ONLY.match(text):
            continue
        ref = R.reference(R.in_context(text, version))
        pipeline = pipeline or Pipeline()
        source = R.resolve(ref, pipeline, kinds.get(key))
        rule = {"latest": "Latest", "approved": "Latest Approved"}.get(ref["version"], "Manual")
        _say("%s: %s %s in %s, %s is v%d (%s)" % (key, source["type"], source["name"], source["where"], rule,
                                                 source["version"], source["status"] or "no status"))
        if source.get("converted"):
            _say("%s: read as one USD, made of %s" % (key, source["converted"]))
        _say("%s: %s" % (key, source["frames"]))
        out[key] = source["frames"]
        sources[key] = source
    return out, sources


def execute(processInput, processArguments=None):
    """Queue (or, with dryRun, only plan) the farm job for the Version.

    Args:
        processInput (:class:`GenericContainer`): versionId, workflow, params (dict), inputParam, dryRun (bool),
            publish (bool), publishParams (dict) and description (Daiquiri's note).
        processArguments (None): Not used.

    Returns:
        dict: What was queued (job id) or planned.

    Raises:
        ValueError: When the workflow, the Version id or an option is missing or malformed.
        PublishError: When an input's placeholder can't be read on this Version's shot.
        FarmError: When the farm refuses the input or can't be reached.
    """
    data = dict(processInput)
    workflow = _text(data.get("workflow"))
    if not workflow or workflow == PLACEHOLDER:
        raise ValueError("No workflow: put --workflow <name> in the Daiquiri entity's sg_options.")
    if _text(data.get("versionId")) == PLACEHOLDER:
        raise ValueError("No versionId: Daiquiri passes --versionId, a hand-run dispatch has to as well.")
    version_id = _version_id(data.get("versionId"))
    target = _text(data.get("inputParam")) or "input"
    if target != NO_INPUT and not PARAM.match(target):
        raise ValueError("--inputParam %s isn't a param's name." % target)
    extra = _dict(data.get("params"), "params")
    publish = _publish_request(data)
    dry_run = bool(data.get("dryRun"))

    _say("python %s on %s, farm at %s" % (sys.version.split()[0], socket.gethostname(), _base_url()))

    # The farm gives the Version's link in the form it resolves, and says when ShotGrid has no such Version.
    row = _call("/api/v1/shotgrid/versions?ids=%d" % version_id)["rows"][0]
    link = row["input"]
    version = row.get("version") or {}
    code = version.get("code") or "%d" % version_id
    params = {} if target == NO_INPUT else {target: link}
    params.update(extra)
    params, sources = _inputs(workflow, params, link, version)
    at = _outputs_at(version)
    _say("Version %d (%s) -> workflow %s, params %s" % (version_id, code, workflow, json.dumps(params)))
    if at and (sources or target != "input"):
        _say("its outputs go to %s, the Version's" % " ".join(at[k] for k in ("show", "shot") if k in at))
    if publish is not None:
        _say("publish when done, asked for: %s" % json.dumps(publish))
    # What each placeholder was read from goes with the job, for its record and provenance (decision 0235).
    told = dict((key, dict((k, v) for k, v in source.items() if k not in ("frames", "converted")
                           and v not in (None, "")))
                for key, source in sources.items())

    if dry_run:
        body = {"workflow": workflow, "params": params, "show": None, "shot": None, "publish": publish}
        if at:
            body["outputs_at"] = at
        if told:
            body["published_inputs"] = told
        answer = _call("/api/v1/plan", body)
        if publish is not None:
            verdict = answer.get("publish") or {}
            if verdict.get("why"):
                raise FarmError("Publishing would be refused: %s" % verdict["why"])
            if verdict.get("request"):
                _say("publish when done, as the farm completes it: %s" % json.dumps(verdict["request"]))
            else:
                _say("WARNING: the farm didn't say whether it would publish (an older manager?)")
        _say("dry run: the farm accepts it, nothing was queued")
        return {"dry_run": True, "version": version_id, "workflow": workflow, "input": link, "publish": publish,
                "sources": sources}

    body = {"workflow": workflow, "params": params, "name": "daiquiri %s %s" % (code, workflow), "priority": 0,
            "show": None, "shot": None, "user": getpass.getuser(), "publish": publish}
    if at:
        body["outputs_at"] = at
    if told:
        body["published_inputs"] = told
    job = _call("/api/v1/jobs", body)
    _say("queued job %s" % job.get("id"))
    if publish is not None:
        accepted = dict((job.get("info") or {}).get("publish_request") or {})
        accepted.pop("user", None)
        _say("it publishes when done: %s" % json.dumps(accepted or publish))
    return {"dry_run": False, "version": version_id, "workflow": workflow, "input": link, "job": job.get("id"),
            "publish": publish, "sources": sources}
