"""The farm's publish graph (decisions 0310 to 0314): a finished AI Farm job's outputs published as they are, each a
pipeline publish of its own registered in ShotGrid: its frames, with the Nuke script that recreates the job as their
workfile, and each USD file of its geometry (a mesh, a cache, a camera, a point cloud), each linked to the publishes
the job was made from.

The farm's manager dispatches this graph when an artist asks for a job to be published, in a show and for a workflow
that publish.graph names:

    dispatchGraph <the bank's graphs/comfyfarm_publish/comfyfarm_publish> --publish <the farm's id of the publish>

The graph is one PythonProcess that runs this script, which

1. asks the farm what to publish: GET /api/v1/publishes/<publish>/work. The answer (`work`) holds where it goes
   (project, and shot with its sequence, asset or sequence), the description, each output (its flow, the tokens of
   its name, and its frames with their filename template, or its one file, at studio paths), the job's record as
   metadata, and the workfile's text;
2. checks every file before the pipeline is asked anything: each is there and not empty. A publish that fails
   part of the way leaves a void entry in ShotGrid and uses up a version number, so what can be known first is;
3. builds the pipeline's context and looks up each publish the job was made from (`dependencies` in the answer: a
   placeholder's by where it is, its type, name and version; a typed path's by the path). One the pipeline doesn't
   find is a note on the publish, not its failure;
4. writes the workfile into a temporary folder and prepares its publish (flow `workfile`), then prepares each
   output's through symbolic links in the temporary folder: frames each added with the flow's filename template
   so the published names follow it, a geometry file alone (the pipeline names a publish's one file after the
   publish); the metadata, the dependencies (the inputs' publishes, and the workfile for the frames), the
   description. Then validates every one of them;
5. a dry run (`dry_run` in the answer) stops there: everything was checked under its real name, nothing registered;
6. else tells the farm it is about to publish (POST {"stage": "publishing"}), which the farm lets one task do,
   once: a task Tractor runs a second time is told no, and publishes nothing twice. Then publishes the workfile and
   each output;
7. tells the farm how it went: POST /api/v1/publishes/<publish>/work {ok, published: [{output, type, name, version,
   path, files}], why, notes}. A failure fails the task too, so Tractor shows it; the farm was told first. Of
   published frames it also says where they are (`media`, their pattern, `first`, `last`) and which are `missing`,
   having looked at each: the farm dispatches the raw daily of them when the artist asked for one (decision 0314).

The pipeline copies what it publishes and leaves the sources alone (docs/rodeo-publish-pipeline.md). The links are
there because the pipeline's own ingest graph publishes from links, with a note that a failed graph's input may be
cleaned up: until a failed publish on a test show has shown the farm's files stay, a clean-up finds links. The only
folder this script removes is the temporary one it made.

Every call to the pipeline is in the class Pipeline: a change in its API is a change there. It uses the publish
manager (rdo_publish_pipeline.manager: prepare, FileToPublish.addFile, validate, publish) rather than the graph
nodes Prepare and Publish, so one graph publishes any flow; decision 0310 keeps a graph per publish type as the
fallback.

Standard library only, Python 2.7 as well as 3: it runs in the graph job's own process, in the show's Python. It
speaks the manager's REST API itself: the address from COMFYFARM_URL, else the "url" in manager.json
(COMFYFARM_ADDRESS_FILE, else the share's, COMFYFARM_SHARE, /rdo/bank/comfy_farm), and COMFYFARM_API_KEY if one is
set.
"""
from __future__ import print_function

import getpass
import json
import os
import re
import shutil
import socket
import sys
import tempfile

try:  # Python 3
    from urllib.error import HTTPError, URLError
    from urllib.request import ProxyHandler, Request, build_opener
except ImportError:  # Python 2.7
    from urllib2 import HTTPError, ProxyHandler, Request, URLError, build_opener

try:
    STRING_TYPES = (basestring,)  # noqa: F821  Python 2: str and unicode
    TEXT = unicode  # noqa: F821
except NameError:
    STRING_TYPES = (str,)
    TEXT = None

VERSION = 4                                                        # of `work` and of the answer: the farm's is checked
SHARE = os.environ.get("COMFYFARM_SHARE", "/rdo/bank/comfy_farm")   # holds manager.json
PLACEHOLDER = "REQUIRED"                                           # the graph's default for what must be given
TIMEOUT = 30                                                       # seconds, per request
NUMBER = re.compile(r"%0?(\d*)d")                                  # a frame's number in the farm's patterns
NUMBERED = re.compile(r"^(.*[._])(\d+)(\.[A-Za-z0-9]+)$")           # a published frame: name.v3.1001.png
RV_RANGE = re.compile(r"^(.*?)(\d+)-(\d+)(#|@+)(\.[A-Za-z0-9]+)$")  # or the pipeline's notation: name.1001-1007#.png
SHOWN = 5                                                          # missing files named in an error
COPY_AGAIN = "Copy the whole graphs/comfyfarm_publish folder from the farm's repo to the bank again."
PIPELINE_HELP = ("The graph must run in the show's pipeline environment, as dispatchGraph starts it; tell the "
                 "farm's admins.")


class FarmError(RuntimeError):
    """The farm refused the request or can't be reached; the message says why."""


class PublishFailed(RuntimeError):
    """The publish can't be made, or failed; the farm is told, and the message says why."""


class NotAgain(RuntimeError):
    """The farm says this publish isn't waiting for this task (it is over, or another task has it)."""


# ================================================================ the farm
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
        print("[comfyfarm_publish] %s" % text)
    except UnicodeError:
        print("[comfyfarm_publish] %s" % text.encode("ascii", "replace"))
    sys.stdout.flush()


def _text(value):
    return "" if value is None else ("%s" % (value,)).strip()


def _native(value):
    """JSON's values as the pipeline takes them: Python 2's own str where JSON gave unicode."""
    if TEXT is not None and isinstance(value, TEXT):
        return value.encode("utf-8")
    if isinstance(value, dict):
        return dict((_native(k), _native(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return [_native(v) for v in value]
    return value


# ================================================================ the pipeline
class Pipeline(object):
    """Rodeo's publish pipeline, as docs/rodeo-publish-pipeline.md describes it (rdo_publish_pipeline 6.11.1).
    Every call to it is here."""

    def __init__(self):
        try:
            import rdo_context
            from rdo_publish_pipeline import manager
        except Exception as error:  # noqa: BLE001  whatever the packages raise as they load, nothing can be published
            raise PublishFailed("This task's Python (%s on %s) can't load the pipeline's publish manager: %s: %s. %s"
                                % (sys.version.split()[0], socket.gethostname(), type(error).__name__, error,
                                   PIPELINE_HELP))
        self.contexts, self.manager = rdo_context, manager

    def context(self, where):
        """The pipeline's context for {project, and sequence + shot, or asset, or sequence, or nothing more}."""
        if where.get("asset"):
            return self.contexts.Asset(where["project"], where["asset"])
        if where.get("shot"):
            return self.contexts.Shot(where["project"], where["sequence"], where["shot"])
        if where.get("sequence"):
            return self.contexts.Sequence(where["project"], where["sequence"])
        return self.contexts.Project(where["project"])

    def find(self, where, kind, name, number):
        """The published file of this type, name and version number in a context, or None. The calls the farm's
        placeholder lookup makes (comfyfarm/publish/resolver.py): manager.find, one ShotGrid query, whose
        publishes hold their versions."""
        for publish in list(self.manager.find(self.context(where), name=name, publishType=kind) or []):
            if _text(getattr(publish, "name", "")) == name:
                return publish.version(int(number))
        return None

    def at(self, path):
        """The published file that holds this path (any file under its version folder). The pipeline raises
        ValueError when the path is no registered publish."""
        return self.manager.PublishedFile.fromPath(path)

    def name(self, published):
        """A published file as it names itself: <publish name>_v<N>."""
        return _text(getattr(published, "name", "")) or "a publish"

    def prepare(self, files, context, flow, tokens):
        """A publish about to be made (a FileToPublish) of these files: a path, {layer: path} for a file in a
        folder under the version, or [] to add each with add()."""
        return self.manager.prepare(files, context, flow, **tokens)

    def add(self, item, path, template, frame, ext):
        """One frame, to be published under the flow's filename template."""
        item.addFile(path, template, tokens={"frame": frame, "ext": ext})

    def describe(self, item, description, metadata, dependencies):
        """What the publish says of itself. The description is always given: without it, metadata and
        dependencies, the pipeline publishes a list of files one publish each."""
        for key, value in sorted((metadata or {}).items()):
            item.metadata[key] = value
        item.metadata.dependencies = dict(dependencies or {})
        item.description = description

    def validate(self, item):
        """The pipeline's own checks before a publish (the files are there, the context is ShotGrid's, the flow's
        mandatory dependencies). False when this pipeline's publish has no such check to ask."""
        check = getattr(item, "validate", None)
        if check is None:
            return False
        check()
        return True

    def publish(self, item, context, flow, tokens):
        """Publish it: the published file. The pipeline answers with a list, of which its own scripts take the
        first; a dependency is always published before, by run(), so the list is this publish alone."""
        made = list(self.manager.publish(item, context=context, flowName=flow, **tokens) or [])
        if not made:
            raise PublishFailed("The pipeline's publish answered with nothing for %s." % flow)
        return made[0]

    def facts(self, published):
        """{version, path, files} of a published file, as far as it says."""
        out = {"version": None, "path": None, "files": None}
        try:
            out["version"] = int(published.versionNumber)
        except Exception:  # noqa: BLE001  a pipeline whose version isn't a number says so in the log
            _say("WARNING: the publish's version isn't a number: %r" % (getattr(published, "versionNumber", None),))
        try:
            out["path"] = "%s" % (published.path.rootDirectory,)
            out["files"] = len(tuple(published.path))
        except Exception as error:  # noqa: BLE001
            _say("WARNING: the publish's path can't be read: %s" % (error,))
        return out

    def listing(self, published):
        """The published file's files as the pipeline lists them, as text: every file, or a sequence in its own
        notation (name.1001-1007#.png). [] when it can't be read."""
        try:
            return [("%s" % (path,)).replace("\\", "/") for path in tuple(published.path)]
        except Exception as error:  # noqa: BLE001
            _say("WARNING: the publish's files can't be listed: %s" % (error,))
            return []


# ================================================================ what is published
def frame_files(output):
    """[(the frame's number as its file has it, the file)] of an output: its pattern (name.%04d.png) from first to
    last, numbered on with no gap as the farm writes them. A pattern with no number is one file."""
    pattern, first, last = _text(output.get("pattern")), int(output["first"]), int(output["last"])
    found = NUMBER.search(pattern)
    if not found:
        return [("%04d" % first, pattern)]
    width = int(found.group(1) or 1)
    return [("%0*d" % (width, n), NUMBER.sub(lambda m, n=n: "%0*d" % (int(m.group(1) or 1), n), pattern, count=1))
            for n in range(first, last + 1)]


def output_files(output):
    """[(number, file)] of an output: a sequence's frames, or the one file of a geometry output (no number)."""
    if output.get("kind", "frames") == "frames":
        return frame_files(output)
    path = _text(output.get("file"))
    return [(None, path)] if path else []


def check_files(work):
    """{output: its files} once every file is there and not empty; PublishFailed names the first that aren't."""
    files, bad, total = {}, [], 0
    for output in work.get("outputs") or []:
        frames = output_files(output)
        files[output["output"]] = frames
        total += len(frames)
        for _, path in frames:
            try:
                if os.path.getsize(path) <= 0:
                    bad.append("%s (empty)" % path)
            except OSError:
                bad.append("%s (missing)" % path)
    if not total:
        raise PublishFailed("The farm named no file to publish.")
    if bad:
        more = " and %d more" % (len(bad) - SHOWN) if len(bad) > SHOWN else ""
        raise PublishFailed("%d of the job's %d files can't be published from %s: %s%s. Nothing was published. If "
                            "the farm's retention removed them, run the job again."
                            % (len(bad), total, socket.gethostname(), ", ".join(bad[:SHOWN]), more))
    return files


def media_of(paths, ext):
    """The published frames among a publish's files, as whatever reads them next is given them (a daily, a
    presentation): {"media": the pattern (name.v3.%04d.png), "first", "last"}, or None when the listing holds no
    numbered file of this extension. The pipeline lists every file, or the sequence in its own notation."""
    end, found = ".%s" % _text(ext).lower(), {}
    for path in paths:
        if not path.lower().endswith(end):
            continue                    # the pipeline's own files beside them
        ranged = RV_RANGE.match(path)
        if ranged:
            width = 4 if ranged.group(4) == "#" else len(ranged.group(4))
            return {"media": "%s%%0%dd%s" % (ranged.group(1), width, ranged.group(5)),
                    "first": int(ranged.group(2)), "last": int(ranged.group(3))}
        numbered = NUMBERED.match(path)
        if numbered:
            found.setdefault((numbered.group(1), len(numbered.group(2)), numbered.group(3)), []).append(
                int(numbered.group(2)))
    if not found:
        return None
    (head, width, tail), numbers = max(found.items(), key=lambda item: len(item[1]))
    return {"media": "%s%%0%dd%s" % (head, width, tail), "first": min(numbers), "last": max(numbers)}


def frames_missing(media):
    """The frames of a published sequence that aren't on disk or are empty, read where they were published. A hole
    matters to whatever reads them next: the pipeline's create_daily fills one with a link inside the folder it is
    given, which here is the published one."""
    head, _, rest = media["media"].rpartition("%")       # the number media_of put in: the last one, 0<width>d
    width, tail = int(rest[1:rest.index("d")]), rest[rest.index("d") + 1:]
    missing = []
    for number in range(media["first"], media["last"] + 1):
        try:
            if os.path.getsize("%s%0*d%s" % (head, width, number, tail)) <= 0:
                missing.append(number)
        except OSError:
            missing.append(number)
    return missing


def published_frames(listing, output, version, notes):
    """What to tell the farm of the frames just published: {media, first, last, missing, files}, or {} when the
    publish's listing can't be read as one. The publish is made by now: nothing here fails it."""
    try:
        media = media_of(listing, output["ext"])
        if not media:
            _say("WARNING: the publish lists no numbered .%s file: %r" % (output["ext"], listing[:3]))
            return {}
        missing = frames_missing(media)
    except Exception as error:  # noqa: BLE001
        _say("WARNING: the published frames can't be looked at (%s: %s)" % (type(error).__name__, error))
        return {}
    if missing:
        notes.append("%s %s v%s: %d of its published frames are missing or empty (%s%s)."
                     % (output["flow"], output["name"], version, len(missing),
                        ", ".join("%d" % n for n in missing[:SHOWN]), ", ..." if len(missing) > SHOWN else ""))
    return dict(media, missing=missing[:SHOWN * 4], files=media["last"] - media["first"] + 1 - len(missing))


def script_name(script):
    """The workfile's publish name, as the pipeline joins it: step.applicationName[.name]."""
    tokens = script.get("tokens") or {}
    return ".".join(_text(tokens.get(k)) for k in ("step", "applicationName", "name") if tokens.get(k))


def link_frames(folder, frames):
    """Each file as a symbolic link in `folder`, under its own name: [(number, link)]. The pipeline copies what
    the links point at; whatever cleans up after a failed publish finds the links."""
    os.makedirs(folder)
    out = []
    for number, path in frames:
        link = os.path.join(folder, os.path.basename(path))
        os.symlink(path, link)
        out.append((number, link))
    return out


def look_up(work, pipeline, notes):
    """{key: the published file} for each publish the job was made from that the pipeline finds. One it doesn't
    find, or can't be asked about, is a note: the publish is made without that link."""
    found, names = {}, {}
    for dep in work.get("dependencies") or []:
        if dep.get("path"):
            what = "Input %s, %s," % (dep.get("param"), dep["path"])
        else:
            what = "Input %s, %s %s v%s in %s," % (dep.get("param"), dep.get("type"), dep.get("name"),
                                                 dep.get("version"), " ".join(
                _text((dep.get("context") or {}).get(k)) for k in ("project", "sequence", "shot", "asset")
                if (dep.get("context") or {}).get(k)))
        try:
            if dep.get("path"):
                published = pipeline.at(dep["path"])
            else:
                published = pipeline.find(dep["context"], dep["type"], dep["name"], dep["version"])
        except Exception as error:  # noqa: BLE001  whatever the pipeline raises: a link less, never a publish less
            notes.append("%s isn't a publish the pipeline finds (%s: %s): it isn't linked."
                         % (what, type(error).__name__, error))
            _say("WARNING: %s" % notes[-1])
            continue
        if published is None:
            notes.append("%s isn't a publish the pipeline finds: it isn't linked." % what)
            _say("WARNING: %s" % notes[-1])
            continue
        found[dep["key"]] = published
        names[dep["key"]] = "%s (%s)" % (dep.get("param") or dep["key"], pipeline.name(published))
        _say("linked: %s is %s" % (what.rstrip(","), pipeline.name(published)))
    if found:       # worded for a dry run too, which finds them and registers nothing
        notes.append("Dependencies, the publishes the job was made from: %s." % "; ".join(
            names[key] for key in sorted(names)))
    return found


def run(work, pipeline, claim):
    """Prepare, validate and (unless a dry run) publish what `work` names. `claim()`: asked once everything is
    checked and before anything is registered; False: not this task's to publish. The answer for the farm:
    {"published": [...], "notes": [...]}. PublishFailed carries what was published before it failed (`.published`,
    `.notes`)."""
    published, notes = [], []
    dry = bool(work.get("dry_run"))
    files = check_files(work)
    temp = tempfile.mkdtemp(prefix="comfyfarm_publish_")
    try:
        try:
            context = pipeline.context(work["context"])
            description = work.get("description") or "AI Farm"
            metadata = work.get("metadata") or {}
            linked = look_up(work, pipeline, notes)
            script, script_item = work.get("workfile"), None
            if script:
                path = os.path.join(temp, os.path.basename(_text(script.get("file"))) or "aifarm.nk")
                text = script.get("text") or ""
                with open(path, "wb") as handle:
                    handle.write(text if isinstance(text, bytes) else text.encode("utf-8"))
                script_item = pipeline.prepare(path, context, script["flow"], script["tokens"])
                pipeline.describe(script_item, description, metadata, {})
                _say("prepared the workfile: %s %s" % (script["flow"], script_name(script)))
            items = []
            for output in work.get("outputs") or []:
                links = link_frames(os.path.join(temp, output["output"]), files[output["output"]])
                said = dict(metadata, **(output.get("metadata") or {}))
                # Only what asks for the workfile is linked to it: the pictures. Before step 2 every output did.
                wants = output.get("workfile", True)
                if output.get("kind", "frames") == "frames":
                    item = pipeline.prepare([], context, output["flow"], output["tokens"])
                    for number, link in links:
                        pipeline.add(item, link, output["template"], number, output["ext"])
                    _say("prepared %s %s: %d files, named by the template %s"
                         % (output["flow"], output["name"], len(links), output["template"]))
                else:
                    layer = _text(output.get("layer"))
                    one = links[0][1]
                    item = pipeline.prepare({layer: one} if layer else one, context, output["flow"], output["tokens"])
                    _say("prepared %s %s: %s%s" % (output["flow"], output["name"], os.path.basename(one),
                                                 " in %s/" % layer if layer else ""))
                pipeline.describe(item, description, said,
                                  dict(linked, workfile=script_item) if script_item and wants else linked)
                items.append((output, item, said, wants))
            checked = [pipeline.validate(item) for item in ([script_item] if script_item else [])
                       + [item for _, item, _, _ in items]]
            if not all(checked):
                notes.append("This pipeline's publish has no validate() to ask: its own checks weren't run "
                             "before publishing.")
            if dry:
                if script:
                    published.append({"output": "workfile", "type": script["flow"], "files": 1, "version": None,
                                      "name": script_name(script)})
                for output, _, _, _ in items:
                    published.append({"output": output["output"], "type": output["flow"], "name": output["name"],
                                      "version": None, "files": len(files[output["output"]])})
                return {"published": published, "notes": notes}
            if not claim():
                raise NotAgain("The farm says this publish isn't waiting to be published (a task published it, or "
                               "it was given up on): nothing is published by this one.")
            done = None
            if script_item:
                try:
                    done = pipeline.publish(script_item, context, script["flow"], script["tokens"])
                except Exception as error:  # noqa: BLE001  whatever the pipeline raises
                    if script.get("required"):
                        raise
                    notes.append("The workfile couldn't be published (%s: %s): the output is published without "
                                 "it." % (type(error).__name__, error))
                    _say("WARNING: %s" % notes[-1])
                else:
                    facts = pipeline.facts(done)
                    published.append(dict(facts, output="workfile", type=script["flow"], name=script_name(script)))
                    _say("published the workfile: v%s, %s" % (facts["version"], facts["path"]))
            for output, item, said, wants in items:
                # The published workfile in place of the one about to be: it isn't published a second time.
                pipeline.describe(item, description, said,
                                  dict(linked, workfile=done) if done is not None and wants else linked)
                made = pipeline.publish(item, context, output["flow"], output["tokens"])
                facts = pipeline.facts(made)
                wanted = len(files[output["output"]])
                if output.get("kind", "frames") == "frames":
                    # Where the published frames are and whether each is there: what a daily of them is given.
                    facts.update(published_frames(pipeline.listing(made), output, facts["version"], notes))
                published.append(dict(facts, output=output["output"], type=output["flow"], name=output["name"]))
                _say("published %s %s: v%s, %s files, %s" % (output["flow"], output["name"], facts["version"],
                                                           facts["files"], facts["path"]))
                if facts["files"] is not None and facts["files"] != wanted:
                    notes.append("%s %s v%s holds %d files, and the job has %d: look at it before using it."
                                 % (output["flow"], output["name"], facts["version"], facts["files"], wanted))
            return {"published": published, "notes": notes}
        except NotAgain:
            raise
        except PublishFailed as error:
            error.published, error.notes = published, notes
            raise
        except Exception as error:  # noqa: BLE001  the pipeline's own errors, told to the artist as they are
            failed = PublishFailed("%s: %s" % (type(error).__name__, error))
            failed.published, failed.notes = published, notes
            raise failed
    finally:
        shutil.rmtree(temp, ignore_errors=True)      # this task's own folder: links and the workfile's text


def execute(processInput, processArguments=None):
    """Publish a finished AI Farm job's outputs as the farm asks, and tell the farm what each became.

    Args:
        processInput (:class:`GenericContainer`): publish (the farm's id of the publish).
        processArguments (None): Not used.

    Returns:
        dict: The publish, and what was published.

    Raises:
        ValueError: When the publish is missing.
        FarmError: When the farm can't be reached.
        NotAgain: When the publish is over already, or another task has it.
        PublishFailed: When it couldn't be published (the farm was told).
    """
    publish = _text(dict(processInput).get("publish"))
    if not publish or publish == PLACEHOLDER:
        raise ValueError("No publish: the farm dispatches this graph with --publish <the farm's id of the publish>.")
    path = "/api/v1/publishes/%s/work" % publish
    _say("publish %s: python %s on %s as %s, farm at %s" % (publish, sys.version.split()[0], socket.gethostname(),
                                                           getpass.getuser(), _base_url()))
    answer = _call(path)
    if not answer.get("ok"):
        raise FarmError(answer.get("why") or "The farm has no such publish.")
    if not answer.get("open"):
        raise NotAgain("The farm says this publish is %s already: nothing is published by this task. To publish the "
                       "job again, ask for it in the farm." % answer.get("state"))
    work = _native(answer.get("work") or {})

    def tell(body):
        said = _call(path, body)
        _say("told the farm: %s" % json.dumps(said, sort_keys=True))
        return said

    try:
        if work.get("version") != VERSION:
            raise PublishFailed("The farm speaks version %r of the publish graph's work, and this graph version %d. "
                                "%s" % (work.get("version"), VERSION, COPY_AGAIN))
        _say("%s%s to %s" % ("DRY RUN, nothing is published: " if work.get("dry_run") else "", "; ".join(
            "%s %s (%s file%s)" % (o.get("flow"), o.get("name"), o.get("count"), "" if o.get("count") == 1 else "s")
            for o in work.get("outputs") or []), json.dumps(work.get("context"), sort_keys=True)))
        result = run(work, Pipeline(), lambda: bool(tell({"stage": "publishing"}).get("ok")))
    except PublishFailed as error:
        tell({"ok": False, "why": ("%s" % (error,))[:4000], "published": getattr(error, "published", []),
              "notes": [n[:500] for n in getattr(error, "notes", [])]})
        raise
    tell({"ok": True, "published": result["published"], "notes": [n[:500] for n in result["notes"]]})
    return {"publish": publish, "dry_run": bool(work.get("dry_run")), "published": result["published"]}


if __name__ == "__main__":
    # The script alone, for a test on a workstation in the show's context: python comfyfarm_publish.py <publish>
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    print(json.dumps(execute({"publish": sys.argv[1]}), indent=1, sort_keys=True))
