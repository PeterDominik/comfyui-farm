"""The published templates of a shot or an asset, and a template's own options, read from the studio pipeline the
way Batchquiri (rdo_graph_dispatcher) fills its table (decision 0318). The manager runs this file as a command in
the pipeline's shell, as it runs the placeholder's resolver (decision 0295): it needs the pipeline's Python, which
the farm's doesn't have. It reads and changes nothing.

    python template_finder.py --ask '{"project": "bri3", "kind": "shot", "sequence": "305046",
                                      "shot": "305046_0010"}'
    python template_finder.py --ask '{..., "template": {"graph": "nuke", "step": "comp", "variant": "main"}}'
    python template_finder.py --ask '{..., "of": {"graph": "nuke", "step": "comp"}}'

What it finds, as Batchquiri does:

- A template is a publish of type `workfileTemplate`, named `{step}.{applicationName}.{variant}`. It is looked for
  on the entity and on each of its parents (sequence, project, facility); of two with one name the nearest wins,
  and `level` says where it comes from.
- A template's options are a publish of type `workfileContextOptions` with the same three tokens, the nearest too.
  Its file is JSON: a list of {name, label, value, type, menu_items, hidden}; `type` is checkbox (its value 0.0 or
  1.0), int_menu or string_menu (menu_items: [label, value] pairs), heading (a label between options, no value),
  or text, or missing, for a line of text. Houdini templates have one; a Nuke template keeps its exposed
  parameters in its script, and has none (docs/rodeo-publish-pipeline.md, "The update_and_render graphs").
- The entity's frame range (ShotGrid's, through the pipeline), which `start` and `step-3` are worked out from.

One step's templates (`of`: a graph and a step, decision 0333) are a smaller question than every template of the
entity, some hundreds of them: the pipeline is asked with those two tokens, as it is for a template's options. What
Batchquiri never asks isn't taken on trust: when the pipeline refuses the tokens, or finds nothing with them, every
template is read as before, and `narrow` says which it was ("narrow"; "checked", nothing either way; "missed",
only the whole read found the step's; "refused: ...") and `steps` then lists the steps of that graph that do have
a template. With them come the options of the template a form starts on (`options_of`: the variant asked, else
`main`, else the first), so a form asks once.

Its last line is MARK and JSON: {"ok": true, "templates": [{graph, step, variant, level, name}], "range": {start,
end} or null, "options": [...] or null, "unread": bool, "notes": [...], "timings": {load, templates, range,
options: seconds}}, `options` only when a template was named and has some, `unread` when it has some and their file
couldn't be read; or {"ok": false, "why": <what the artist reads>}. Exit 0 either way; another code is a lookup
that broke.

Standard library only, and it parses as Python 2.7: an older show's pipeline runs it. Every call to the pipeline is
in the class Pipeline: a change in its API is a change there."""

from __future__ import print_function

import json
import socket
import sys
import time

__all__ = ["MARK", "TEMPLATES", "OPTIONS", "LEVELS", "Pipeline", "find", "main", "starts_on"]

MARK = "COMFYFARM_TEMPLATES"            # main()'s answer: the last line that starts with it, then JSON
TEMPLATES = "workfileTemplate"          # the publish type of a template
OPTIONS = "workfileContextOptions"      # and of its options
LEVELS = ("shot", "sequence", "asset", "project", "facility")       # where a template comes from, nearest first
FIELDS = ("name", "label", "value", "type", "menu_items", "hidden")     # what an option holds
OPTIONS_MAX, TEXT_MAX = 200, 500


class FindError(ValueError):
    """What the artist reads."""


class Pipeline(object):
    """The studio pipeline, as Batchquiri asks it (rdo_context, rdo_context.query and
    rdo_publish_pipeline.manager), loaded here. Every call to the pipeline is in this class."""

    def __init__(self):
        try:
            import rdo_context
            import rdo_context.query
            from rdo_publish_pipeline import manager
        except Exception as error:  # noqa: BLE001  whatever the packages raise as they load, nothing can be asked
            raise FindError(
                "This lookup's Python (%s on %s) can't load the pipeline: %s: %s. The farm runs it with `rez env "
                "rdo_publish_pipeline` (publish.graph.dispatch_template.find.command in the manager's config.yaml): "
                "check it there." % (sys.version.split()[0], socket.gethostname(), type(error).__name__, error))
        self.contexts, self.manager = rdo_context, manager

    def context(self, ask):
        """The entity, built as the pipeline's context rows build one."""
        if ask["kind"] == "asset":
            return self.contexts.Asset(ask["project"], ask["asset"])
        if ask["kind"] == "sequence":
            return self.contexts.Sequence(ask["project"], ask["sequence"])
        return self.contexts.Shot(ask["project"], ask["sequence"], ask["shot"])

    def lineage(self, context):
        """The entity, then each of its parents: a template published on any of them is the entity's."""
        seen = []
        while context is not None and len(seen) < 8:
            seen.append(context)
            context = getattr(context, "parent", None)
        return seen

    def templates(self, context, graph=None, step=None):
        """The valid template publishes on this one context: manager.find, one ShotGrid query. With a graph and a
        step, only theirs: the two tokens narrow the query, given as they are for a template's options."""
        if graph and step:
            return list(self.manager.find(context, publishType=TEMPLATES, status=self.manager.status.valid,
                                          step=step, applicationName=graph) or [])
        return list(self.manager.find(context, publishType=TEMPLATES, status=self.manager.status.valid) or [])

    def tokens(self, publish):
        """A publish's name as its parts: {step, applicationName, variant}."""
        return dict(publish.getTokenValues() or {})

    def level(self, publish):
        """Where a publish lives, by its context's type: the leaf types first, as one may inherit from another."""
        context = getattr(publish, "context", None)
        for word, kind in (("shot", "Shot"), ("sequence", "Sequence"), ("asset", "Asset"), ("project", "Project"),
                           ("facility", "Facility")):
            kind = getattr(self.contexts, kind, None)
            if kind is not None and isinstance(context, kind):
                return word
        return None

    def options_file(self, context, graph, step, variant):
        """The file of a template's options, the nearest publish of them, or None when it has none."""
        found = self.manager.find(context, OPTIONS, mode=self.manager.search.cascaded,
                                  status=self.manager.status.valid, step=step, applicationName=graph,
                                  variant=variant)
        if not found:
            return None
        published = found[0].version(self.manager.version.latestApprovedOrLatest)
        paths = list(getattr(published, "path", None) or []) if published is not None else []
        return "%s" % (paths[0],) if paths else None

    def frame_range(self, context):
        """The entity's frame range as the pipeline reads it from ShotGrid: {start, end, ...}, or None for a
        sequence, which has none. ValueError when the pipeline can't say."""
        if isinstance(context, self.contexts.Asset):
            return self.contexts.query.getAssetFrameRange(context)
        if isinstance(context, self.contexts.Shot):
            return self.contexts.query.getShotFrameRange(context)
        return None


def _text(value, limit=TEXT_MAX):
    return ("%s" % (value,))[:limit]


def _plain(value):
    """A value of an options file as JSON carries it: a tick, a number, text, or nothing."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _text(value)


def _ask(ask):
    """The ask, checked: FindError when it isn't one."""
    if not isinstance(ask, dict):
        raise FindError("The lookup was asked nothing it can read.")
    kind = ask.get("kind") or "shot"
    need = {"shot": ("project", "sequence", "shot"), "asset": ("project", "asset"),
            "sequence": ("project", "sequence")}.get(kind)
    if need is None:
        raise FindError("The lookup knows a shot, an asset and a sequence, not %r." % (kind,))
    missing = [k for k in need if not ask.get(k)]
    if missing:
        raise FindError("The lookup of a %s needs its %s." % (kind, " and ".join(missing)))
    out = dict((k, _text(ask[k], 64)) for k in need)
    out["kind"] = kind
    template = ask.get("template")
    if template is not None:
        if not isinstance(template, dict) or not all(template.get(k) for k in ("graph", "step", "variant")):
            raise FindError("A template is named by its graph, step and variant.")
        out["template"] = dict((k, _text(template[k], 64)) for k in ("graph", "step", "variant"))
    of = ask.get("of")
    if of is not None:
        if template is not None:
            raise FindError("The lookup lists one step's templates or reads one template's options, not both.")
        if not isinstance(of, dict) or not all(of.get(k) for k in ("graph", "step")):
            raise FindError("A step's templates are asked by their graph and step.")
        out["of"] = dict((k, _text(of[k], 64)) for k in ("graph", "step", "variant") if of.get(k))
    return out


def templates(pipeline, context, graph=None, step=None):
    """Every template of the entity: [{graph, step, variant, level, name}], the nearest of each name, sorted. With a
    graph and a step, the pipeline is asked for theirs alone, and nothing else it may answer is kept."""
    nearest = {}
    for context_ in pipeline.lineage(context):
        for publish in pipeline.templates(context_, graph, step):
            tokens = pipeline.tokens(publish)
            if not all(tokens.get(k) for k in ("step", "applicationName", "variant")):
                continue
            if graph and step and (_text(tokens["applicationName"], 64), _text(tokens["step"], 64)) != (graph, step):
                continue
            level = pipeline.level(publish)
            rank = LEVELS.index(level) if level in LEVELS else len(LEVELS)
            # A template's name is its three tokens, as the pipeline joins them: comp.nuke.Main
            name = ".".join(_text(tokens[k], 64) for k in ("step", "applicationName", "variant"))
            if name not in nearest or rank < nearest[name][0]:
                nearest[name] = (rank, {"graph": _text(tokens["applicationName"], 64),
                                        "step": _text(tokens["step"], 64), "variant": _text(tokens["variant"], 64),
                                        "level": level, "name": _text(name, 200)})
    return sorted((found for _, found in nearest.values()), key=lambda t: (t["graph"], t["step"], t["variant"]))


def step_templates(pipeline, context, of):
    """One step's templates of one graph -> (the templates, `narrow`, the graph's steps that have one or None).
    The pipeline is asked with the two tokens first. Batchquiri never asks that way, so an answer of nothing isn't
    taken on trust: every template is read then, as Batchquiri reads them, which says whether the step has none
    ("checked") or the tokens didn't narrow as thought ("missed"), and which steps do have one."""
    graph, step = of["graph"], of["step"]
    refused = None
    try:
        found = templates(pipeline, context, graph, step)
    except Exception as error:  # noqa: BLE001  whatever the pipeline raises at tokens it was never asked with here
        found, refused = [], "refused: %s: %s" % (type(error).__name__, _text(error, 200))
    if found:
        return found, "narrow", None
    whole = [t for t in templates(pipeline, context) if t["graph"] == graph]
    mine = [t for t in whole if t["step"] == step]
    return mine, refused or ("missed" if mine else "checked"), sorted(set(t["step"] for t in whole))


def starts_on(found, of):
    """The template a form starts on among a step's: the variant it asked for, else `main`, else the first. The
    dashboard picks the same one (pgPick, static/publish.js), so its options are the ones worth reading now."""
    variants = [t["variant"] for t in found]
    for variant in [of.get("variant")] + [v for v in variants if v.lower() == "main"] + variants[:1]:
        if variant and variant in variants:
            return {"graph": of["graph"], "step": of["step"], "variant": variant}
    return None


def options(pipeline, context, template, read=None):
    """(a template's options as its file lists them, None), (None, None) when it has none, or (None, a note)
    when its file can't be read. `read`: reads a file's text (tests)."""
    path = pipeline.options_file(context, template["graph"], template["step"], template["variant"])
    if not path:
        return None, None
    try:
        if read is None:
            with open(path) as handle:
                data = json.load(handle)
        else:
            data = json.loads(read(path))
    except (IOError, OSError, ValueError) as error:
        return None, "The options of %s/%s couldn't be read (%s: %s)." % (template["step"], template["variant"],
                                                                         path, error)
    if isinstance(data, dict):      # one option, or the list under a key: taken as the list it stands for
        data = data.get("options") if isinstance(data.get("options"), list) else [data]
    found = []
    for item in (data if isinstance(data, list) else [])[:OPTIONS_MAX]:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        one = {"name": _text(item["name"], 64), "label": _text(item.get("label") or item["name"], 200),
               "value": _plain(item.get("value")), "type": _text(item.get("type") or "", 32),
               "hidden": bool(item.get("hidden")), "menu_items": []}
        for entry in (item.get("menu_items") or [])[:OPTIONS_MAX]:
            # [label, value], as the pipeline's menus hold them; a bare value is its own label
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                one["menu_items"].append([_text(entry[0], 200), _plain(entry[1])])
            elif not isinstance(entry, (list, tuple, dict)):
                one["menu_items"].append([_text(entry, 200), _plain(entry)])
        found.append(one)
    return found, None


def frame_range(pipeline, context):
    """({start, end} of the entity, None), (None, None) when it has none, or (None, a note)."""
    try:
        found = pipeline.frame_range(context)
    except Exception as error:  # noqa: BLE001  ShotGrid, or a shot with no range: the templates are still listed
        return None, "The pipeline couldn't say the entity's frame range (%s: %s)." % (type(error).__name__, error)
    try:
        return ({"start": int(found["start"]), "end": int(found["end"])}, None) if found else (None, None)
    except (KeyError, TypeError, ValueError):
        return None, "The pipeline's frame range of the entity has no start and end (%s)." % _text(found, 200)


def find(ask, pipeline, read=None, clock=time.time):
    """What the manager asked for: the entity's templates and frame range, and the options of the template it
    named; or one step's templates (`of`), and the options of the one a form starts on. `timings`: the seconds each
    part took, which is how the farm's admins see what a lookup's wait is made of."""
    ask = _ask(ask)
    context = pipeline.context(ask)
    result = {"options": None, "unread": False, "notes": [], "timings": {}}
    template, of, began = ask.get("template"), ask.get("of"), clock()
    if of:
        result["templates"], result["narrow"], steps = step_templates(pipeline, context, of)
        if steps is not None:
            result["steps"] = steps
        template = result["options_of"] = starts_on(result["templates"], of)
    else:
        result["templates"] = templates(pipeline, context)
    began = _timed(result, "templates", began, clock)
    result["range"], note = frame_range(pipeline, context)
    if note:
        result["notes"].append(note)
    began = _timed(result, "range", began, clock)
    if template:
        result["options"], note = options(pipeline, context, template, read)
        if note:
            result["unread"] = True
            result["notes"].append(note)
        _timed(result, "options", began, clock)
    return result


def _timed(result, part, began, clock):
    now = clock()
    result["timings"][part] = round(max(0.0, now - began), 2)
    return now


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="List an entity's published templates with the studio pipeline.")
    parser.add_argument("--ask", required=True,
                        help="JSON: {project, kind, sequence, shot | asset[, template | of]}")
    args = parser.parse_args(argv)
    try:
        ask = json.loads(args.ask)
    except ValueError as error:
        parser.error("--ask is JSON: %s" % error)
    try:
        began = time.time()
        pipeline = Pipeline()
        loaded = round(max(0.0, time.time() - began), 2)
        result = dict(find(ask, pipeline), ok=True)
        result["timings"]["load"] = loaded
    except FindError as error:
        result = {"ok": False, "why": "%s" % (error,)}
    print("%s %s" % (MARK, json.dumps(result, sort_keys=True)))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
