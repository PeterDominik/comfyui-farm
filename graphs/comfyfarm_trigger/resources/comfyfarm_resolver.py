# A copy of comfyfarm/publish/resolver.py, written by graphs/comfyfarm_trigger/build.py (decision 0300).
# Edit that file and run build.py: never this one.
"""A placeholder's lookup: a publish named by its context, type, name and version rule -> the files the farm reads
(decision 0230). One file, shared: the farm's graphs run a copy of it (decision 0292). build.py copies it into the
graph's resources as comfyfarm_resolver.py, beside the graph's script, which loads it from there: a graph folder
must stand alone in the bank. Edit this file, never a copy; build.py --check says when a copy is stale.

A reference is one line of plain words, as the AI Farm node writes it (decision 0233):

    publish: project=bri3 asset=envSchool type=precomp name=env.primary.main.defPart version=latest

reference() reads it; resolve() looks it up once, now, with the studio pipeline's own lookup (Pipeline, the one
place that calls rdo_context and rdo_publish_pipeline.manager), and says what the farm reads of it and which
version that is. The pipeline's packages are imported only when a publish is looked up.

Standard library only, and Python 2.7 as well as 3: a graph job runs in the rez build the show pins, and `raa`'s
Python is 2.7. Nothing of the farm is imported.

The farm's USD has no Alembic plugin, so a USD that references Alembic (the animation department's caches: a
payload.usd over its .abc) opens empty there (decision 0289). For such a publish this job runs the pipeline's own
`usdcat --flatten` (rez package `usd`, in a clean login shell with the show's context, as the manager runs the
pipeline's commands; COMFYFARM_USDCAT replaces the command) and gives the farm the one USD it writes, in
`ai_preprocess/` beside the version's files. A version's files never change, so a later job reuses it; the
pipeline's purger removes the folder with the version, and this file deletes nothing there. An Alembic typed as a
path on a form is made one USD the same way by the farm's prep graph (decision 0309), stamped with the Alembic's
time: a file still being worked on changes, so its USD is made again when it does.
"""
from __future__ import print_function

import getpass
import os
import re
import socket
import subprocess
import sys
import time

try:  # Python 3
    from shlex import quote
except ImportError:  # Python 2.7
    from pipes import quote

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
# Where the artist changes a placeholder, as the messages name it. A graph job's is the AI Farm node, which can be
# wired after the job that publishes it; the manager's lookup at submit (main(), --on) names its form's input, which
# can't, and makes no USD of an Alembic (--no-flatten, decision 0295): it says where the USD goes, and the farm's prep
# graph makes it before the job runs, or the manager refuses the input (decision 0307).
ON = "the AI Farm node"
WIRED = True
FLATTEN = True
PIPELINE_HELP = ("The graph job needs rdo_context and rdo_publish_pipeline: add them to the graph's rezPackages "
                 "(graphs/comfyfarm_houdini/build.py), or set the node's Input to a path.")
MARK = "COMFYFARM_RESOLVED"             # main()'s answer: the last line that starts with it, then JSON


class PublishError(ValueError):
    """A publish the input names can't be read; the message says which, why, and what to do."""


def _say(text):
    """A line of the lookup's log. A graph that loads this file sets its own, with its name in front."""
    try:
        print("[comfyfarm_resolver] %s" % text)
    except UnicodeError:
        print("[comfyfarm_resolver] %s" % text.encode("ascii", "replace"))
    sys.stdout.flush()


def _text(value):
    return "" if value is None else ("%s" % (value,)).strip()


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
            raise PublishError("%s has %s with '%s' in the name (%s). Change Files on %s." % (
                label, "no file" if not chosen else "%d files" % len(chosen), part, names(chosen or files), ON))
        return chosen[0]
    pictures = [f for f in files if f[0].lower().endswith(PICTURES)]
    sequences = [f for f in pictures if f[1] is not None and not f[0].lower().endswith(MOVIES)]
    for them in (sequences, pictures, files):
        if len(them) == 1:
            return them[0]
        if them:
            raise PublishError("%s holds %d things the workflow could read: %s. Say which with Files on %s "
                               "(file=<part of the name>)." % (label, len(them), names(them), ON))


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
            raise PublishError("%s has %s with '%s' in the name that this input takes (%s). Change Files on %s." % (
                label, "no file" if not chosen else "%d files" % len(chosen), part,
                _file_names(chosen or usable or files), ON))
        return chosen[0]
    if not usable:
        takes = ", ".join("." + a for a in accepts) or "no file at all"
        raise PublishError("%s holds no file the workflow's %s input takes (%s): it has %s. Pick another publish "
                           "on %s, or give it a path." % (label, kind.get("takes") or "file", takes,
                                                          _file_names(files), ON))
    readable = [f for f in usable if _ext(f[0]) != ALEMBIC]
    for them in (readable, usable):
        if len(them) == 1:
            return them[0]
        if them:
            raise PublishError("%s holds %d files the workflow's %s input could read: %s. Say which with Files on "
                               "%s (file=<part of the name>)." % (
                                   label, len(them), kind.get("takes") or "file", _file_names(them), ON))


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


def _what(source):
    return "is Alembic" if _ext(source) == ALEMBIC else "is a USD over Alembic"


def not_made(label, source):
    """Why an input that is Alembic, or a USD over one, can't be read from a job submitted from a form, when the
    farm's prep graph doesn't make its USD (decision 0307)."""
    return ("%s %s, which the farm can't read, and a job submitted from here can't make it one USD yet: a job from "
            "Houdini's AI Farm node or an Automate does, and later jobs from here reuse what it made. Submit it from "
            "Houdini once, or give %s a USD path." % (label, _what(source), ON))


def usd_of(source):
    """Where the farm's one USD of an Alembic, or of a USD over one, goes: ai_preprocess/<its name>.usdc beside it."""
    return "%s/%s/%s.usdc" % (os.path.dirname(source), PREPROCESS, os.path.splitext(os.path.basename(source))[0])


def made_from(target, source):
    """Whether target, the USD flatten(stamped=True) made of source, is there and was made of source as it is now:
    it carries source's time (decision 0309), so an Alembic written again since is made again."""
    try:
        return os.path.getsize(target) > 0 and abs(os.path.getmtime(target) - os.path.getmtime(source)) < 0.001
    except OSError:
        return False


def flatten(found, show, label, run=None, stamped=False):
    """A publish's Alembic, or its USD over one, as one USD the farm reads: (path, None, None). Made once per
    version, with the pipeline's usdcat, in ai_preprocess/ beside the version's files; a version's files never
    change, so a later job reuses it. Written under a name of this job's own and renamed when whole, so two jobs
    never read half a file. Nothing is deleted there: the pipeline's purger removes the folder with the version.
    With --no-flatten (the manager's lookup) nothing is made: the path the USD will have comes back, not there yet.
    `stamped`: an Alembic typed as a path, which may change (decision 0309): the USD takes its time, and is reused
    only while the two match, else made again over the old one."""
    source = found[0]
    if found[1] is not None:
        raise PublishError("%s is a cache of one Alembic or USD file a frame (%s): the farm can't read it, and this "
                           "job converts one file only. Publish the cache as one USD file." % (
                               label, os.path.basename(source)))
    folder = os.path.dirname(source) + "/" + PREPROCESS
    stem = os.path.splitext(os.path.basename(source))[0]
    target = usd_of(source)
    what = _what(source)
    if made_from(target, source) if stamped else os.path.isfile(target) and os.path.getsize(target) > 0:
        _say("%s %s: made into one USD before, %s" % (label, what, target))
        return (target, None, None)
    if not FLATTEN:
        return (target, None, None)
    try:
        os.makedirs(folder)
    except OSError as error:
        if not os.path.isdir(folder):
            raise PublishError("%s %s, which the farm can't read, and this job (%s on %s) can't make the folder for "
                               "the USD it would write, %s: %s. Ask the pipeline team for write access there, or "
                               "give %s a USD path." % (label, what, getpass.getuser(),
                                                        socket.gethostname(), folder, error, ON))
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
    if stamped:
        try:
            os.utime(partial, (time.time(), os.path.getmtime(source)))
        except OSError as error:            # read all the same; the next job makes it again
            _say("WARNING: can't give %s the Alembic's time (%s): the next job makes it again" % (partial, error))
    try:
        # Over an old one when the Alembic changed (stamped): os.replace does that on Windows too; Python 2.7 has only
        # rename, which does it on Linux, where the graphs run.
        getattr(os, "replace", os.rename)(partial, target)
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
            raise PublishError("%s has frames %d-%d, not %d-%d. Change Frames on %s." % (
                label, first, last, frames[0], frames[1], ON))
        return "%s %d-%d" % (path, frames[0], frames[1])
    if first is None:
        return path
    if frame is None:
        return "%s %d-%d" % (path, first, last)
    number = {"first": first, "middle": (first + last) // 2, "last": last}.get(frame, frame)
    if not first <= number <= last:
        raise PublishError("%s has frames %d-%d, not frame %d. Change Frame on %s." % (
            label, first, last, number, ON))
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
                "%s. %s" % (sys.version.split()[0], socket.gethostname(), type(error).__name__, error,
                            PIPELINE_HELP))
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


def _wire():
    """The end of a message for a version not done yet: a graph job's node can wait for the job that makes it."""
    return ", or wire %s after that job" % ON if WIRED else ""


def _where(ref):
    return " ".join(ref[k] for k in ("project", "sequence", "shot", "asset") if k in ref)


def _no_version(label, where, rule, statuses):
    """Why the rule finds no version, with the versions there are."""
    have = ", ".join("v%d %s" % pair for pair in statuses[-6:])
    if not statuses:
        return "%s in %s has never been published." % (label, where)
    if rule == "approved":
        return ("%s in %s has no approved version (%s). Approve one in ShotGrid, or set Version to Latest on "
                "%s." % (label, where, have, ON))
    if rule == "latest":
        return ("%s in %s has no finished version (%s): a version in progress is still being written. Submit "
                "again when its job is done%s." % (label, where, have, _wire()))
    return "%s in %s has no v%d (%s). Change Version on %s." % (label, where, rule, have, ON)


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
        raise PublishError("There is no %s in %s. %s Pick one on %s%s." % (label, where, (
            "Its %s publishes are: %s." % (ref["type"], ", ".join(others[:12]))
            if others else "It has no %s publish at all." % ref["type"]), ON,
            ", or wire the node after the job that publishes it" if WIRED else ""))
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
                           "job is done%s." % (label, where, _wire()))
    if status in GONE:
        raise PublishError("%s in %s was omitted or deleted (status %s). Change Version on %s." % (
            label, where, status, ON))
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
        if not os.path.isfile(found[0]):
            # Not made yet (--no-flatten): what the farm's prep graph is to make, and why the input is refused
            # where it doesn't (decision 0307).
            source["flatten"] = {"from": converted, "to": found[0], "show": ref["project"], "label": label,
                                 "why": not_made(label, converted)}
    return source


# ------------------------------------------------------------------ an Automate's inputs (decision 0300)
# Daiquiri's graph (comfyfarm_trigger) runs an Automate when a Version's status changes. Each of the workflow's inputs
# is the Version that fired it, a placeholder or a path. Both readings are here, once: the graph runs them, and the
# manager's Try on a Version runs the same to show what the graph will do.
FIRED = re.compile(r"^fired(?:\s+(first|middle|last|-?\d+))?$")       # the Version that fired, then its frame
CONTEXT_KEYS = ("project", "sequence", "shot", "asset")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")                     # a show's, a sequence's, a shot's or an asset's


def fired(text, link):
    """An Automate's input that is the Version that fired it: 'fired', or 'fired middle' on an input of one image
    (first, middle, last or a frame number) -> the Version's link as the farm reads it, with that frame after it.
    None when the input is something else."""
    m = FIRED.match(_text(text))
    if not m:
        return None
    return link + (" " + m.group(1) if m.group(1) else "")


def in_context(text, version):
    """A placeholder on an Automate's Current context names no project=: it is on the shot (or asset) of the Version
    that fired the Automate, so one Automate works on every shot. `version`: that Version as the farm gives it,
    {show, sequence, shot, asset}. -> the reference with that context in front. One that names its project is on its
    own (Custom) context and comes back as it is."""
    text = _text(text)
    words = text[len(PUBLISH):].split()
    keys = [w.split("=", 1)[0] for w in words]
    if "project" in keys:
        return text
    named = [k for k in keys if k in CONTEXT_KEYS]
    if named:
        raise PublishError("The input '%s' has %s= without project=: a Current context names neither, and a Custom "
                           "one names both." % (text, named[0]))
    show, sequence, shot, asset = [_text((version or {}).get(k)) for k in ("show", "sequence", "shot", "asset")]
    if shot:
        where = ["sequence=%s" % sequence, "shot=%s" % shot] if sequence else []
    elif asset:
        where = ["asset=%s" % asset]
    else:
        where = ["sequence=%s" % sequence] if sequence else []
    if not show or not where or not all(NAME.match(w.split("=", 1)[1]) for w in where) or not NAME.match(show):
        raise PublishError("The input '%s' is looked up on the shot of the Version that fired, and that Version (%s) "
                           "has no shot, sequence or asset to look it up on. Give the input a Custom context."
                           % (text, " ".join(x for x in (show, sequence, shot, asset) if x) or "no context"))
    return " ".join([PUBLISH, "project=%s" % show] + where + words)


def main(argv=None):
    """The manager's lookup at submit (decision 0295), run in the pipeline shell with the pipeline's Python:

        python resolver.py --reference 'publish: project=.. sequence=.. shot=.. type=.. name=.. version=..'
                           [--kind '{"takes": "geometry", "accepts": ["usd", "obj"]}'] [--on 'the input']
                           [--no-flatten]

    Its last line is MARK and JSON: {"ok": true, "source": {frames, type, name, version, status, where}} or
    {"ok": false, "why": <what the artist reads>}. Anything else the pipeline prints goes before it. Exit 0 either
    way; another code is a lookup that broke (the output says how). With --no-flatten, an input that is Alembic, or a
    USD over one, whose USD wasn't made yet has source.flatten {from, to, show, label, why}: frames name the USD to
    be made, and `why` is what the artist reads when the farm doesn't make it (decision 0307)."""
    import argparse
    import json
    global ON, WIRED, FLATTEN, PIPELINE_HELP
    parser = argparse.ArgumentParser(description="Look a placeholder up with the studio pipeline.")
    parser.add_argument("--reference", required=True, help="publish: <key>=<value> ...")
    parser.add_argument("--kind", default="", help="what the input takes, as JSON: {takes[, accepts]}")
    parser.add_argument("--on", default="", help="where the artist changes the placeholder, for the messages")
    parser.add_argument("--no-flatten", action="store_true",
                        help="make no USD of an Alembic: say where it goes and what it is made of instead")
    args = parser.parse_args(argv)
    if args.on:
        ON, WIRED = args.on, False
        PIPELINE_HELP = ("The farm's lookup runs `rez env rdo_publish_pipeline` (publish.lookup.command in the "
                         "manager's config.yaml): check it there.")
    FLATTEN = not args.no_flatten
    try:
        kind = json.loads(args.kind) if args.kind else None
        if kind is not None and not isinstance(kind, dict):
            raise ValueError("not an object")
    except ValueError as error:
        parser.error("--kind is a JSON object: %s" % error)
    try:
        result = {"ok": True, "source": resolve(reference(args.reference.strip()), Pipeline(), kind)}
    except PublishError as error:
        result = {"ok": False, "why": "%s" % (error,)}
    print("%s %s" % (MARK, json.dumps(result, sort_keys=True)))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
