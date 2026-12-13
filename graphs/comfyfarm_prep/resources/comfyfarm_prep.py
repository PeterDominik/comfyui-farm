"""The prep graph's lane (decision 0305): a farm job's long EXR inputs converted into the conversion cache on
Tractor's blades, before a GPU machine takes the job (decision 0304).

The farm's manager holds a job whose EXR input has more than convert.prep.over frames left to convert, and
dispatches this graph for it:

    dispatchGraph <the bank's graphs/comfyfarm_prep/comfyfarm_prep> --job <the farm's job id>

The graph has eight PythonProcess nodes, one per lane, that hang on nothing but the job: each is a task of its own on
a blade of its own, and runs this script, which

1. asks the farm for the job's conversions: GET /api/v1/jobs/<job>/prep;
2. runs comfyfarm_prep_lane.py beside it in the farm's Python, as `run` in that answer says (convert.prep's
   packages, rez and python): `rez env <packages> -- python -I -B comfyfarm_prep_lane.py <the answer> <lane>
   <lanes>`, or the python alone with no packages. The lane converts its share of the frames the cache doesn't keep,
   with the farm's own code (comfyfarm_fileio/, build.py's copy of comfyfarm/fileio), and keeps them in
   ai_preprocess/ beside the EXRs;
3. tells the farm: POST /api/v1/jobs/<job>/prep {ok, kept, why, lane, lanes}. The job joins the queue once every
   lane has said its frames are kept, or as soon as one fails; its GPU machine then copies the kept frames and
   converts any others itself.

The first lane makes the job's Alembic inputs one USD first (decision 0307), when the answer lists some under
`flatten`: the resolver's flatten (comfyfarm_resolver.py beside this script, build.py's copy of
comfyfarm/publish/resolver.py) runs the pipeline's usdcat in a clean login shell, into ai_preprocess/ beside the
Alembic, as the Houdini graph does. The job can't run without them: a lane that can't make one fails, and so does
the job.

A lane that fails fails its task too, so Tractor shows it; the farm has been told already. A job cancelled while
it waited is converted all the same: the frames are kept for the next job on that plate.

Standard library only, Python 2.7 as well as 3: it runs in the graph job's own process, in the show's Python. It
speaks the manager's REST API itself: the address from COMFYFARM_URL, else the "url" in manager.json
(COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE, /rdo/bank/comfy_farm), and COMFYFARM_API_KEY if one is
set. The lane is Python 3.10 or newer, the farm's, so it runs in a process of its own.
"""
from __future__ import print_function

import getpass
import json
import os
import socket
import subprocess
import sys
import tempfile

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
MARK = "COMFYFARM_PREP "                                           # the lane's last word, on its own line
TAIL = 30                                                          # lines of a lane that died, told to the farm
HERE = os.path.dirname(os.path.abspath(__file__))
LANE = os.path.join(HERE, "comfyfarm_prep_lane.py")
RESOLVER = os.path.join(HERE, "comfyfarm_resolver.py")              # build.py's copy of comfyfarm/publish/resolver.py


class FarmError(RuntimeError):
    """The farm refused the request or can't be reached; the message says why."""


class LaneError(RuntimeError):
    """The lane couldn't convert or keep its frames; the farm was told, and the message says why."""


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
        print("[comfyfarm_prep] %s" % text)
    except UnicodeError:
        print("[comfyfarm_prep] %s" % text.encode("ascii", "replace"))
    sys.stdout.flush()


def _text(value):
    return "" if value is None else ("%s" % (value,)).strip()


def _lane(value):
    """(lane, lanes) from the lane's Data node: {"index": i, "of": n}."""
    try:
        lane, lanes = int(value["index"]), int(value["of"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("The graph's lane node says %r: build the graph again with its build.py." % (value,))
    if not 0 <= lane < lanes:
        raise ValueError("Lane %d of %d: build the graph again with its build.py." % (lane, lanes))
    return lane, lanes


def command(run, work_file, lane, lanes):
    """The lane's command line: the farm's Python, from rez packages when `run` names some."""
    python = _text(run.get("python")) or "python3"
    lane_cmd = [python, "-I", "-B", LANE, work_file, str(lane), str(lanes)]
    packages = [_text(p) for p in run.get("packages") or [] if _text(p)]
    if not packages:
        return lane_cmd
    return [_text(run.get("rez")) or "rez", "env"] + packages + ["--"] + lane_cmd


def _run_lane(argv):
    """Run the lane, its lines in this job's log as they come. (exit code, its result or None, its last lines)."""
    _say("running %s" % " ".join(argv))
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        return None, None, ["Can't run %s: %s" % (argv[0], error)]
    result, tail = None, []
    for raw in iter(proc.stdout.readline, b""):
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith(MARK):
            try:
                result = json.loads(line[len(MARK):])
            except ValueError:
                result = None
            continue
        _say(line)
        tail = (tail + [line])[-TAIL:]
    proc.stdout.close()
    return proc.wait(), result, tail


def _load_resolver():
    """The resolver, comfyfarm_resolver.py beside this script (decision 0307), loaded by its path: nothing on
    sys.path decides which copy it is."""
    if not os.path.isfile(RESOLVER):
        raise ImportError("%s is missing: the graph's folder in the bank is incomplete. Copy the whole "
                          "graphs/comfyfarm_prep folder there again." % RESOLVER)
    try:
        import importlib.util
    except ImportError:  # Python 2.7
        import imp
        return imp.load_source("comfyfarm_resolver", RESOLVER)
    spec = importlib.util.spec_from_file_location("comfyfarm_resolver", RESOLVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def flatten(items):
    """The first lane's part (decision 0307): each Alembic input of the job made one USD with the pipeline's
    usdcat, as the resolver's flatten makes it for the Houdini graph. {"ok": True} or {"ok": False, "why"} on the
    first it couldn't make."""
    try:
        resolver = _load_resolver()
    except ImportError as error:
        return {"ok": False, "why": "%s" % (error,)}
    resolver.ON = "the input"           # the form's, which can't be wired after a job, as the manager's lookup says
    resolver.WIRED = False
    for item in items:
        source, show = _text(item.get("from")), _text(item.get("show"))
        label = _text(item.get("label")) or _text(item.get("param")) or "The input"
        if not source or not show:
            return {"ok": False, "why": "The farm asked for an Alembic made one USD without its file or show: %r"
                                        % (item,)}
        try:
            # stamped: an Alembic typed as a path, made again when it changes (decision 0309)
            made = resolver.flatten((source, None, None), show, label, stamped=bool(item.get("stamped")))[0]
        except resolver.PublishError as error:
            return {"ok": False, "why": "%s" % (error,)}
        if made != _text(item.get("to")):
            _say("WARNING: %s was made as %s, not %s as the farm said" % (label, made, item.get("to")))
    return {"ok": True}


def execute(processInput, processArguments=None):
    """Convert this lane's share of the job's frames into the conversion cache (and, the first lane, its Alembic
    inputs into USD), and tell the farm.

    Args:
        processInput (:class:`GenericContainer`): job (the farm's job id), lane ({"index": i, "of": n}, the lane's
            Data node).
        processArguments (None): Not used.

    Returns:
        dict: The job, the lane, and how many frames it converted.

    Raises:
        ValueError: When the job or the lane is missing or malformed.
        FarmError: When the farm can't be reached.
        LaneError: When the lane couldn't convert or keep its frames, or make a USD (the farm was told).
    """
    data = dict(processInput)
    job = _text(data.get("job"))
    if not job or job == PLACEHOLDER:
        raise ValueError("No job: the farm dispatches this graph with --job <the farm's job id>.")
    lane, lanes = _lane(data.get("lane"))
    _say("lane %d of %d for job %s: python %s on %s, farm at %s" % (lane + 1, lanes, job, sys.version.split()[0],
                                                                    socket.gethostname(), _base_url()))
    work = _call("/api/v1/jobs/%s/prep" % job)
    if not work.get("ok"):
        _say("Nothing to convert: %s" % (work.get("why") or "the farm has no prep for that job."))
        return {"job": job, "lane": lane, "kept": 0}
    if not work.get("held"):
        _say("The job isn't waiting for it any more (%s): its frames are kept for the next job all the same."
             % work.get("status"))
    result = {"ok": True, "kept": 0}
    if lane == 0 and work.get("flatten"):
        result = flatten(work["flatten"])
    if result.get("ok") and work.get("inputs"):
        result = _convert(work, lane, lanes)
    report = {"ok": bool(result.get("ok")), "kept": int(result.get("kept") or 0), "lane": lane, "lanes": lanes}
    if not report["ok"]:
        report["why"] = _text(result.get("why"))[:4000] or "it did not say why"
    answer = _call("/api/v1/jobs/%s/prep" % job, report)
    _say("told the farm: %s" % json.dumps(answer, sort_keys=True))
    if not report["ok"]:
        raise LaneError("Lane %d of %d: %s" % (lane + 1, lanes, report["why"]))
    _say("lane %d of %d: %d frames converted and kept" % (lane + 1, lanes, report["kept"]))
    return {"job": job, "lane": lane, "kept": report["kept"]}


def _convert(work, lane, lanes):
    """The lane's share of the frames, converted and kept by comfyfarm_prep_lane.py in the farm's Python: its
    result, {ok, kept, why}."""
    handle, work_file = tempfile.mkstemp(prefix="comfyfarm_prep_", suffix=".json")
    try:
        with os.fdopen(handle, "w") as out:
            json.dump(work, out)
        code, result, tail = _run_lane(command(work.get("run") or {}, work_file, lane, lanes))
    finally:
        try:
            os.remove(work_file)
        except OSError:
            pass
    if result is None:
        last = " | ".join(line for line in tail[-8:] if line.strip()) or "no output"
        result = {"ok": False, "why": "The lane stopped before it said how it went (exit %s): %s" % (code, last)}
    return result


if __name__ == "__main__":
    # The script alone, for a test on a workstation: python comfyfarm_prep.py <job> [<lane> <lanes>]
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    one = {"index": int(sys.argv[2]), "of": int(sys.argv[3])} if len(sys.argv) > 3 else {"index": 0, "of": 1}
    print(json.dumps(execute({"job": sys.argv[1], "lane": one})))
