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
                                  entity) gives them, else the farm reads them from the input's path (optional)
    --dryRun                      have the farm plan the job, and check the publish, and queue nothing

Standard library only, and Python 2.7 as well as 3, like comfyfarm_trigger: the graph job runs in the rez
build the show pins. It speaks the manager's REST API itself: the address from COMFYFARM_URL, else the "url"
in manager.json (COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE, /rdo/bank/comfy_farm), and
COMFYFARM_API_KEY if one is set. The pipeline's packages (rdo_context, rdo_publish_pipeline) are imported
only when an input is a publish: a job that is given paths needs none of them.

The farm's USD has no Alembic plugin, so a USD that references Alembic (the animation department's caches: a
payload.usd over its .abc) opens empty there (decision 0289). For such a publish this job runs the pipeline's own
`usdcat --flatten` (rez package `usd`, in a clean login shell with the show's context, as the manager runs the
pipeline's commands; COMFYFARM_USDCAT replaces the command) and gives the farm the one USD it writes, in
`ai_preprocess/` beside the version's files. A version's files never change, so a later job reuses it; the
pipeline's purger removes the folder with the version, and this script deletes nothing there.
"""
from __future__ import print_function

import ast
import getpass
import json
import os
import re
import socket
import subprocess
import sys
import time

try:  # Python 3
    from urllib.error import HTTPError, URLError
    from urllib.request import ProxyHandler, Request, build_opener
except ImportError:  # Python 2.7
    from urllib2 import HTTPError, ProxyHandler, Request, URLError, build_opener

try:  # Python 3
    from shlex import quote
except ImportError:  # Python 2.7
    from pipes import quote

try:
    STRING_TYPES = (basestring,)  # noqa: F821  Python 2: str and unicode
except NameError:
    STRING_TYPES = (str,)

SHARE = os.environ.get("COMFYFARM_SHARE", "/rdo/bank/comfy_farm")   # holds manager.json
PLACEHOLDER = "REQUIRED"                                           # the graph's default for what must be given
TIMEOUT = 30                                                       # seconds, per request
PUBLISH_KEYS = ("show", "shot", "kind", "step", "template", "description", "dry_run")   # the farm's `publish` object
LATEST = "latest:"
ERROR = "error:"                                                   # the node's input row: why it has none
RANGE = re.compile(r"^(.*\S)\s+(-?\d+(?:-\d+)?)$")                 # 'path first-last' or 'path frame'
VERSION_DIR = re.compile(r"^v(\d+)$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")                 # a show's or a shot's name
NO_INPUT = "none"                                                  # --inputParam: the workflow takes no input
PUBLISH = "publish:"                                               # the input is a published file, by name
REFERENCE_KEYS = ("project", "sequence", "shot", "asset", "type", "name", "version", "frame", "frames", "file",
                  "job", "after", "by")
WORD = re.compile(r"^([A-Za-z]+)=(\S+)$")                          # one key=value of a publish reference
RULES = ("latest", "approved", "job")                              # or a version number
STREAM = "user/publishedFilesToApprove"     # a precomp's metadata: what the Houdini submit sent its job to approve
FRAMES = ("first", "middle", "last")                               # or a frame number
NEWEST = 2                              # versions of each publish looked at for an unnamed publish: its newest
UNFINISHED = ("ip",)                    # ShotGrid's status of a version registered before its files are done
GONE = ("omt", "del", "void")
SIDECARS = (".json", ".ndjson")                                    # as the pipeline's own path helper skips
MOVIES = (".mov", ".mp4", ".mxf", ".webm", ".mkv")
PICTURES = (".exr", ".dpx", ".tif", ".tiff", ".png", ".jpg", ".jpeg", ".tga", ".hdr") + MOVIES
ALEMBIC = "abc"                         # what the pipeline's caches are, and the farm's USD can't read (decision 0289)
USD = ("usd", "usda", "usdc")
ABC_ASSET = re.compile(r"@[^@\n]*\.abc(?::SDF_FORMAT_ARGS:[^@\n]*)?@", re.IGNORECASE)   # an asset path, in USD text
TEXT_SCAN = 4 * 2 ** 20                 # bytes of a USD written as text looked at for one
PREPROCESS = "ai_preprocess"            # beside a version's files: what the farm made of them (Peter, 9 December)
LAUNCHER = "/rdo/rodeo/setup/rdo_rez_launcher/current"
REZ = "/rdo/software/rez/rez_installations/linux/rocky8/current/bin/rez/rez"
# The pipeline's USD, which reads Alembic. The show's context gives rez the studio's packages. {show} {source}
# {target}, each quoted. COMFYFARM_USDCAT replaces it.
USDCAT = ("source " + LAUNCHER + "/env/set_context.sh {show} && " + REZ +
          " env usd -- usdcat --flatten {source} -o {target}")
NUMBERED = re.compile(r"^(.*[._])(\d+)(\.[A-Za-z0-9]+)$")                  # x.1001.exr
RV_RANGE = re.compile(r"^(.*?)(\d+)-(\d+)(#|@+)(\.[A-Za-z0-9]+)$")         # x.1001-1007#.exr, the pipeline's notation


class FarmError(RuntimeError):
    """The farm refused the request or can't be reached; the message says why."""


class PublishError(ValueError):
    """A publish the input names can't be read; the message says which, why, and what to do."""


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


def reference(text):
    """'publish: project=bri3 asset=envSchool type=precomp name=env.primary.main.defPart version=latest'
    -> {'project': 'bri3', 'asset': 'envSchool', 'type': 'precomp', 'name': ..., 'version': 'latest'}.
    The version is 'latest', 'approved' or a number (an int here); the frame 'first', 'middle', 'last' or a
    number; the frames, of a cache, 'first-last' ((first, last) here). Plain words only, so the row holds none
    of the characters the graph's options refuse."""
    ref = {}
    for word in text[len(PUBLISH):].split():
        m = WORD.match(word)
        if not m or m.group(1) not in REFERENCE_KEYS:
            raise PublishError("The input '%s' has '%s': a publish is named with %s." % (
                text, word, ", ".join("%s=" % k for k in REFERENCE_KEYS)))
        ref[m.group(1)] = m.group(2)
    # Without a name it is whatever the jobs above made of that type in this submit, told by its workfile.
    unnamed = "name" not in ref and ref.get("version") == "job" and "job" in ref
    missing = [k for k in ("project", "type", "name") if k not in ref and not (k == "name" and unnamed)]
    if missing:
        raise PublishError("The input '%s' doesn't say which publish: %s missing." % (
            text, " and ".join("%s=" % k for k in missing)))
    if "asset" in ref and ("shot" in ref or "sequence" in ref):
        raise PublishError("The input '%s' names an asset and a shot: a publish belongs to one." % text)
    if "shot" in ref and "sequence" not in ref:
        raise PublishError("The input '%s' names a shot without its sequence= (the pipeline needs both)." % text)
    for key, words in (("version", RULES), ("frame", FRAMES)):
        value = ref.get(key, "latest" if key == "version" else None)
        if value is not None and value not in words:
            number = re.match(r"^v?(-?\d+)$", value) if key == "version" else re.match(r"^(-?\d+)$", value)
            if not number:
                raise PublishError("The input '%s' has %s=%s: it is %s or a number." % (
                    text, key, value, ", ".join(words)))
            value = int(number.group(1))
        if value is not None:
            ref[key] = value
    if "frames" in ref:          # a cache's frames, which a static one has none of (decision 0291)
        m = re.match(r"^(-?\d+)-(-?\d+)$", ref["frames"])
        if not m or int(m.group(1)) > int(m.group(2)):
            raise PublishError("The input '%s' has frames=%s: it is the first and the last frame, 1001-1100." % (
                text, ref["frames"]))
        ref["frames"] = (int(m.group(1)), int(m.group(2)))
    if ref["version"] == "job":
        # Which submit: its Houdini workfile ('env.houdini.untitled:v4'), and the newest finished version then.
        if "job" in ref:
            m = re.match(r"^(\S+):v(\d+)$", ref["job"])
            if not m:
                raise PublishError("The input '%s' has job=%s: it is the submit's workfile, <name>:v<number>." % (
                    text, ref["job"]))
            ref["job"] = (m.group(1), int(m.group(2)))
        if "after" in ref:
            if not re.match(r"^\d+$", ref["after"]):
                raise PublishError("The input '%s' has after=%s: it is a version number." % (text, ref["after"]))
            ref["after"] = int(ref["after"])
        if "job" not in ref and "after" not in ref:
            raise PublishError("The input '%s' asks for the version the job above made, and doesn't say which "
                               "submit (job= or after=). Make the AI Farm node again, or set its Version to "
                               "Latest." % text)
    return ref


def publish_files(paths):
    """A published file's files as the farm reads them: [(path or frame pattern, first, last)]. Numbered files
    are one sequence ('x.%04d.exr', 1001, 1007), in whichever way the pipeline lists them (every file, or
    'x.1001-1007#.exr'); a lone file is itself, first and last None. Sidecars (.json) are left out."""
    found, groups = [], {}
    for path in paths:
        path = ("%s" % (path,)).replace("\\", "/")
        if path.lower().endswith(SIDECARS):
            continue
        m = RV_RANGE.match(path)
        if m:
            width = 4 if m.group(4) == "#" else len(m.group(4))
            found.append(["%s%%0%dd%s" % (m.group(1), width, m.group(5)), int(m.group(2)), int(m.group(3))])
            continue
        m = NUMBERED.match(path)
        if not m:
            found.append([path, None, None])
            continue
        key = (m.group(1), m.group(3))
        if key not in groups:
            groups[key] = {"digits": [], "paths": []}
            found.append(key)
        groups[key]["digits"].append(m.group(2))
        groups[key]["paths"].append(path)
    out = []
    for item in found:
        if isinstance(item, list):
            out.append(tuple(item))
            continue
        digits, files = groups[item]["digits"], groups[item]["paths"]
        widths = set(len(d) for d in digits)
        padded = any(d.startswith("0") and len(d) > 1 for d in digits)
        if len(digits) < 2 or (len(widths) > 1 and padded):     # one file, or numbers that are no frame count
            out.extend((f, None, None) for f in files)
            continue
        token = "%%0%dd" % widths.pop() if len(widths) == 1 and (padded or len(digits[0]) > 1) else "%d"
        frames = [int(d) for d in digits]
        out.append((item[0] + token + item[1], min(frames), max(frames)))
    return out


def _ext(path):
    return os.path.splitext(path)[1].lower().lstrip(".")


def _file_names(them):
    return ", ".join(os.path.basename(f[0]) for f in them[:8]) + (" ..." if len(them) > 8 else "")


def pick_files(files, part, label, kind=None):
    """The one thing of a publish the workflow reads. For an image input, or one the farm said nothing of: the
    files whose name has `part`, else its only image sequence, else its only picture or movie, else its only
    file. For an input that is a file (`kind` has the extensions it accepts): see _pick_file. More than one:
    say which there are."""
    names = _file_names
    if not files:
        raise PublishError("%s has no files: was it published empty?" % label)
    if kind and kind.get("accepts") is not None:
        return _pick_file(files, part, label, kind)
    if part:
        chosen = [f for f in files if part in os.path.basename(f[0])]
        if len(chosen) != 1:
            raise PublishError("%s has %s with '%s' in the name (%s). Change Files on the AI Farm node." % (
                label, "no file" if not chosen else "%d files" % len(chosen), part, names(chosen or files)))
        return chosen[0]
    pictures = [f for f in files if f[0].lower().endswith(PICTURES)]
    sequences = [f for f in pictures if f[1] is not None and not f[0].lower().endswith(MOVIES)]
    for them in (sequences, pictures, files):
        if len(them) == 1:
            return them[0]
        if them:
            raise PublishError("%s holds %d things the workflow could read: %s. Say which with Files on the "
                               "AI Farm node (file=<part of the name>)." % (label, len(them), names(them)))


def _pick_file(files, part, label, kind):
    """For an input that is a file (decision 0264): among the publish's files of the extensions it accepts, and
    its Alembic when it reads USD (made one USD below), the one whose name has `part`, else the only one, a file
    the farm reads before an Alembic."""
    accepts = [("%s" % a).lower().lstrip(".") for a in kind["accepts"]]
    reads_usd = any(a in USD for a in accepts)
    usable = [f for f in files if _ext(f[0]) in accepts or (reads_usd and _ext(f[0]) == ALEMBIC)]
    if part:
        chosen = [f for f in usable if part in os.path.basename(f[0])]
        if len(chosen) != 1:
            raise PublishError("%s has %s with '%s' in the name that this input takes (%s). Change Files on the AI "
                               "Farm node." % (label, "no file" if not chosen else "%d files" % len(chosen), part,
                                               _file_names(chosen or usable or files)))
        return chosen[0]
    if not usable:
        takes = ", ".join("." + a for a in accepts) or "no file at all"
        raise PublishError("%s holds no file the workflow's %s input takes (%s): it has %s. Pick another publish "
                           "on the AI Farm node, or give it a path." % (label, kind.get("takes") or "file", takes,
                                                                         _file_names(files)))
    readable = [f for f in usable if _ext(f[0]) != ALEMBIC]
    for them in (readable, usable):
        if len(them) == 1:
            return them[0]
        if them:
            raise PublishError("%s holds %d files the workflow's %s input could read: %s. Say which with Files on "
                               "the AI Farm node (file=<part of the name>)." % (
                                   label, len(them), kind.get("takes") or "file", _file_names(them)))


def over_alembic(found, files, kind):
    """Whether the picked file must be made one USD before the farm reads it (decision 0289): it is Alembic, or a
    USD published beside an Alembic (the animation department's payload.usd over its .abc) or, written as text,
    naming one; and the input reads USD (or the farm said nothing of it). A binary USD isn't opened: this job has
    no USD of its own."""
    if kind is not None and not any(("%s" % a).lower().lstrip(".") in USD for a in kind.get("accepts") or ()):
        return False                                                  # an image input, or one that takes no USD
    ext = _ext(found[0])
    if ext == ALEMBIC:
        return True
    if ext not in USD:
        return False
    if any(_ext(f[0]) == ALEMBIC for f in files):
        return True
    if found[1] is not None:
        return False                                                  # a USD a frame: not opened, frame by frame
    try:
        with open(found[0], "rb") as handle:
            head = handle.read(TEXT_SCAN)
    except (IOError, OSError):
        return False                                                  # the farm says so, when it reads it
    return head.startswith(b"#usda") and bool(ABC_ASSET.search(head.decode("utf-8", "replace")))


def _shell(argv):
    """(exit code, output) of a command. The job waits for it: Tractor stops the task when it is cancelled."""
    try:
        with open(os.devnull) as nothing:
            process = subprocess.Popen(argv, stdin=nothing, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            output = process.communicate()[0]
    except OSError as error:
        return 127, "%s: %s" % (argv[0], error)
    return process.returncode, output.decode("utf-8", "replace")


def flatten(found, show, label, run=None):
    """A publish's Alembic, or its USD over one, as one USD the farm reads: (path, None, None). Made once per
    version, with the pipeline's usdcat, in ai_preprocess/ beside the version's files; a version's files never
    change, so a later job reuses it. Written under a name of this job's own and renamed when whole, so two jobs
    never read half a file. Nothing is deleted there: the pipeline's purger removes the folder with the version."""
    source = found[0]
    if found[1] is not None:
        raise PublishError("%s is a cache of one Alembic or USD file a frame (%s): the farm can't read it, and this "
                           "job converts one file only. Publish the cache as one USD file." % (
                               label, os.path.basename(source)))
    folder = os.path.dirname(source) + "/" + PREPROCESS
    stem = os.path.splitext(os.path.basename(source))[0]
    target = folder + "/" + stem + ".usdc"
    what = "is Alembic" if _ext(source) == ALEMBIC else "is a USD over Alembic"
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        _say("%s %s: made into one USD before, %s" % (label, what, target))
        return (target, None, None)
    try:
        os.makedirs(folder)
    except OSError as error:
        if not os.path.isdir(folder):
            raise PublishError("%s %s, which the farm can't read, and this job (%s on %s) can't make the folder for "
                               "the USD it would write, %s: %s. Ask the pipeline team for write access there, or "
                               "give the AI Farm node a USD path." % (label, what, getpass.getuser(),
                                                                      socket.gethostname(), folder, error))
    partial = "%s/%s.%s-%d.usdc" % (folder, stem, socket.gethostname().split(".")[0], os.getpid())
    command = (os.environ.get("COMFYFARM_USDCAT") or USDCAT).format(
        show=quote(show), source=quote(source), target=quote(partial))
    user = getpass.getuser()
    # A clean login shell: the pipeline's environment, not this graph job's (rez's own settings from the graph's
    # resolve would leak into the usd package's).
    argv = ["env", "-i", "HOME=%s" % os.path.expanduser("~"), "USER=%s" % user, "LOGNAME=%s" % user,
            "/bin/bash", "-lc", command]
    _say("%s %s: making it one USD with the pipeline's usdcat: %s" % (label, what, command))
    began = time.time()
    code, output = (run or _shell)(argv)
    # usdcat writes the file whole or not at all; it was seen to crash once on exit after writing it (Tractor
    # report, 9 December). So the file says whether it worked, and the exit code is only told.
    if not os.path.isfile(partial) or os.path.getsize(partial) == 0:
        raise PublishError("%s %s, and the pipeline's usdcat couldn't make it one USD the farm reads (exit code %s "
                           "on %s): %s" % (label, what, code, socket.gethostname(),
                                           (output or "no output").strip()[-1500:]))
    if code:
        _say("WARNING: usdcat ended with exit code %s after writing the file whole" % code)
    try:
        os.rename(partial, target)
    except OSError as error:
        raise PublishError("%s: can't name the USD usdcat wrote %s (%s)." % (label, target, error))
    _say("%s: one USD in %d s, %s" % (label, time.time() - began, target))
    return (target, None, None)


def farm_frames(found, frame, label, frames=None):
    """What the farm takes for (path or pattern, first, last): 'x.%04d.exr 1001-1007', one frame of it for a
    workflow of one image ('x.%04d.exr 1004'), or the lone file. `frames` (first, last), a cache's: the frames
    the job uses of it, after a lone file ('body.usdc 1001-1100', decision 0291) or of the files a frame."""
    path, first, last = found
    if frames is not None and frame is None:
        if first is not None and not (first <= frames[0] and frames[1] <= last):
            raise PublishError("%s has frames %d-%d, not %d-%d. Change Frames on the AI Farm node." % (
                label, first, last, frames[0], frames[1]))
        return "%s %d-%d" % (path, frames[0], frames[1])
    if first is None:
        return path
    if frame is None:
        return "%s %d-%d" % (path, first, last)
    number = {"first": first, "middle": (first + last) // 2, "last": last}.get(frame, frame)
    if not first <= number <= last:
        raise PublishError("%s has frames %d-%d, not frame %d. Change Frame on the AI Farm node." % (
            label, first, last, number))
    return "%s %d" % (path, number)


class Pipeline(object):
    """The studio pipeline's lookup, the one a PlaceholderRdo and Houdini's publish menus read
    (rdo_publish_pipeline.manager), loaded when the first publish is asked for. Every call to the pipeline
    is in this class: a change in its API is a change here."""

    def __init__(self):
        try:
            import rdo_context
            from rdo_publish_pipeline import manager
        except Exception as error:  # noqa: BLE001  whatever the packages raise as they load, the job can't go on
            raise PublishError(
                "The input is a publish, and this job's Python (%s on %s) can't load the pipeline's lookup: %s: "
                "%s. The graph job needs rdo_context and rdo_publish_pipeline: add them to the graph's "
                "rezPackages (graphs/comfyfarm_houdini/build.py), or set the node's Input to a path." % (
                    sys.version.split()[0], socket.gethostname(), type(error).__name__, error))
        self.contexts, self.manager = rdo_context, manager

    def context(self, ref):
        """The reference's entity, built as the pipeline's context rows build one."""
        if "asset" in ref:
            return self.contexts.Asset(ref["project"], ref["asset"])
        if "shot" in ref:
            return self.contexts.Shot(ref["project"], ref["sequence"], ref["shot"])
        if "sequence" in ref:
            return self.contexts.Sequence(ref["project"], ref["sequence"])
        return self.contexts.Project(ref["project"])

    def publishes(self, context, kind, name=None):
        """The entity's publishes of this type, and name: manager.find, one ShotGrid query. The publishes
        come back holding their versions, so picking one below asks ShotGrid nothing more."""
        if name:
            return list(self.manager.find(context, name=name, publishType=kind) or [])
        return list(self.manager.find(context, publishType=kind) or [])

    def version(self, publish, rule):
        """The published file the rule names, or None. Latest is the pipeline's latestValid: versions in
        progress, omitted and deleted are left out. Approved is its latestApproved."""
        if rule == "latest":
            rule = self.manager.version.latestValid if hasattr(self.manager.version, "latestValid") \
                else self.manager.version.latest
        elif rule == "approved":
            rule = self.manager.version.latestApproved
        return publish.version(rule)

    def statuses(self, publish):
        """[(version number, ShotGrid status)], oldest first."""
        return sorted((int(number), "%s" % (status,)) for number, status in publish.statuses())

    def stream(self, published):
        """What a published file's job was sent to approve (its metadata), as the pipeline writes each:
        "<PublishedFile context='..', publishName='..', publishType='workfile', version='v4' published>"."""
        try:
            found = published.metadata[STREAM]
        except Exception:  # noqa: BLE001  a publish without it (a render), or metadata that can't be read
            return []
        return ["%s" % (item,) for item in found or []]

    def user(self, published):
        """Who published it, as text."""
        return "%s" % (getattr(published, "user", "") or "",)


def _where(ref):
    return " ".join(ref[k] for k in ("project", "sequence", "shot", "asset") if k in ref)


def _no_version(label, where, rule, statuses):
    """Why the rule finds no version, with the versions there are."""
    have = ", ".join("v%d %s" % pair for pair in statuses[-6:])
    if not statuses:
        return "%s in %s has never been published." % (label, where)
    if rule == "approved":
        return ("%s in %s has no approved version (%s). Approve one in ShotGrid, or set Version to Latest on "
                "the AI Farm node." % (label, where, have))
    if rule == "latest":
        return ("%s in %s has no finished version (%s): a version in progress is still being written. Submit "
                "again when its job is done, or wire the AI Farm node after that job." % (label, where, have))
    return "%s in %s has no v%d (%s). Change Version on the AI Farm node." % (label, where, rule, have)


def _marks(job):
    """What a stream's entry says when it is this workfile: its name and its version, each in quotes,
    escaped or not."""
    name, number = job
    quote = r"""[\\'"]"""
    return (re.compile("publishName=%s*%s%s" % (quote, re.escape(name), quote)),
            re.compile("version=%s*v?%d%s" % (quote, number, quote)))


def _names(workfiles, marks):
    return any(all(mark.search(item) for mark in marks) for item in workfiles)


def of_the_submit(ref, pipeline, context, where):
    """With no publish named: the one of this type the jobs above made in this submit -> (the publish, the
    published file, how it was told). The submit's Houdini workfile is the only mark: the pipeline publishes
    it anew for every submit and hands it to the slapcomp's job, which keeps it in what it publishes. So the
    node needs no name, and a template that writes under another name than the artist expects is still
    found. Each publish's newest versions are looked at; one that names no workfile (asset review) is not
    this rule's to guess."""
    kind, marks = ref["type"], _marks(ref["job"])
    workfile = "%s v%d" % ref["job"]
    publishes = [p for p in pipeline.publishes(context, kind)]
    made, unmarked = [], []
    for publish in publishes:
        newest = [n for n, status in pipeline.statuses(publish) if status not in GONE][-NEWEST:]
        for n in reversed(newest):
            published = pipeline.version(publish, n)
            workfiles = [item for item in pipeline.stream(published) if "workfile" in item] if published else []
            if _names(workfiles, marks):
                made.append((publish, published))
                break
            if published is not None and not workfiles and n == newest[-1]:
                unmarked.append("%s v%d" % (_text(getattr(publish, "name", "")), n))
    if len(made) == 1:
        return made[0][0], made[0][1], "it is the %s whose stream names this submit's workfile, %s" % (kind, workfile)
    if made:
        raise PublishError("The jobs above published %d %ss in %s in this submit (workfile %s): %s. Pick the one "
                           "to read as the Publish on the AI Farm node, and submit again." % (
                               len(made), kind, where, workfile, ", ".join(sorted(
                                   "%s v%d" % (_text(getattr(p, "name", "")), int(f.versionNumber)) for p, f in made))))
    if not publishes:
        raise PublishError("%s has no %s publish at all, so the jobs above published none in this submit "
                           "(workfile %s). Did the job above fail, or does it publish another type? Look at its "
                           "job, and at the Type on the AI Farm node." % (where, kind, workfile))
    review = ""
    if unmarked:
        review = (" %s name%s no workfile at all, as a slapcomp in asset review leaves it: if that is this "
                  "submit's, pick it as the Publish on the AI Farm node." % (
                      ", ".join(unmarked[:6]), "s" if len(unmarked) == 1 else ""))
    raise PublishError("No %s in %s was published by this submit (workfile %s; %d looked at). Did the job above "
                       "fail? Look at its job.%s" % (kind, where, workfile, len(publishes), review))


def from_the_job(publish, ref, pipeline, label, where):
    """The version the jobs above made in this submit -> (the published file, how it was told apart).
    First the one whose stream names the submit's Houdini workfile: the pipeline publishes that workfile
    anew for every submit and hands it to the slapcomp's job, so it is the submit's own mark. Else, among
    the versions that name no workfile at all (asset review leaves it out; a render has no stream), the
    newest finished since the submit, this artist's if several are. A version that names another workfile
    is another submit's, and is never taken."""
    statuses = pipeline.statuses(publish)
    after = ref.get("after")
    since = [(n, status) for n, status in statuses if status not in GONE and (after is None or n > after)][-12:]
    files = [(n, status, pipeline.version(publish, n)) for n, status in since]
    files = [(n, status, published, [item for item in pipeline.stream(published) if "workfile" in item])
             for n, status, published in files if published is not None]
    others = []
    if "job" in ref:
        name, number = ref["job"]
        marks = _marks(ref["job"])
        for n, status, published, workfiles in reversed(files):
            if _names(workfiles, marks):
                return published, "its stream names this submit's workfile, %s v%d" % (name, number)
        others = [n for n, status, published, workfiles in files if workfiles]
        files = [found for found in files if not found[3]]
    done = [(n, published) for n, status, published, workfiles in files if status not in UNFINISHED]
    if after is not None and done:
        artist = ("%s" % ref.get("by", "")).lower()
        mine = [(n, published) for n, published in done if artist and artist in pipeline.user(published).lower()]
        n, published = (mine or done)[-1]
        return published, "the newest finished since the submit (it had v%d then)%s" % (
            after, ", published by %s" % ref["by"] if mine else "")
    have = ", ".join("v%d %s" % pair for pair in statuses[-6:]) or "no version"
    if after is not None:
        have += "; it had v%d when submitted" % after
    if others:
        have += "; %s made by another submit" % ", ".join("v%d" % n for n in others)
    raise PublishError("%s in %s has no version from this submit (%s). Did the job above fail, or does it "
                       "publish under another name? Look at its job, and at the Publish on the AI Farm node." % (
                           label, where, have))


def resolve(ref, pipeline, kind=None):
    """A publish reference -> what the farm reads and which version that is: {'frames', 'type', 'name',
    'version', 'status', 'where'[, 'how', 'converted']}. One lookup, now: nothing waits for a version to appear.
    `kind`: what the input takes, as input_kinds has it (None: the farm didn't say)."""
    where, context = _where(ref), pipeline.context(ref)
    if "name" not in ref:
        publish, published, how = of_the_submit(ref, pipeline, context, where)
        ref = dict(ref, name=_text(getattr(publish, "name", "")))
        return _source(ref, published, where, how, kind)
    label = "%s %s" % (ref["type"], ref["name"])
    found = [p for p in pipeline.publishes(context, ref["type"], ref["name"])
             if _text(getattr(p, "name", "")) == ref["name"]]
    if not found:
        others = sorted(set(_text(getattr(p, "name", "")) for p in pipeline.publishes(context, ref["type"])))
        raise PublishError("There is no %s in %s. %s Pick one on the AI Farm node, or wire the node after the "
                           "job that publishes it." % (label, where, (
                               "Its %s publishes are: %s." % (ref["type"], ", ".join(others[:12]))
                               if others else "It has no %s publish at all." % ref["type"])))
    rule, how = ref["version"], None
    if rule == "job":
        published, how = from_the_job(found[0], ref, pipeline, label, where)
    else:
        published = pipeline.version(found[0], rule)
    if published is None:
        raise PublishError(_no_version(label, where, rule, pipeline.statuses(found[0])))
    return _source(ref, published, where, how, kind)


def _source(ref, published, where, how=None, kind=None):
    """What the farm reads of a published file, once it is one that can be read."""
    number, status = int(published.versionNumber), _text(getattr(published, "status", ""))
    label = "%s %s v%d" % (ref["type"], ref["name"], number)
    if status in UNFINISHED:
        raise PublishError("%s in %s is still in progress: its files aren't all written. Submit again when its "
                           "job is done, or wire the AI Farm node after that job." % (label, where))
    if status in GONE:
        raise PublishError("%s in %s was omitted or deleted (status %s). Change Version on the AI Farm "
                           "node." % (label, where, status))
    files = publish_files(list(published.path))
    found = pick_files(files, ref.get("file"), label, kind)
    converted = None
    if over_alembic(found, files, kind):
        converted, found = found[0], flatten(found, ref["project"], label)
    source = {"frames": farm_frames(found, ref.get("frame"), label, ref.get("frames")), "type": ref["type"],
              "name": ref["name"],
              "version": number, "status": status, "where": where}
    if how:
        source["how"] = how
    if converted:
        source["converted"] = converted
    return source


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
    asset or a sequence, else the ROP's context (the farm asks ShotGrid what its entity is)."""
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
