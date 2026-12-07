"""Daiquiri Automates that run a farm workflow: the dashboard's Automate tab (decision 0084).

A Daiquiri Automate is a ShotGrid entity (CustomEntity23) that Daiquiri's event daemon reads
on every Version status change. One fires when its own status is Approved, the Version's new
status is one of its trigger statuses, the Version's published file is of one of its trigger
steps and has its publish type, and the shot is in its trigger context (the whole show, some
sequences, or picked shots of them: context_of()). Daiquiri then runs,
in a shell on a pipeline blade:

  dispatchGraph <sg_process> --step <step> --description "<notice>" --versionId <id>
                --sgEventId <event> <sg_options>

For the farm, sg_process is the farm's graph (comfyfarm_trigger, in the bank folder), which
asks the manager to queue the workflow on that Version, and to publish the result when the
job is done if --publish is given (README: Daiquiri).

Daiquiri pastes sg_options into that shell as it is, and the Automate's name and description
go into the double-quoted notice. So the farm writes the options itself, from what the form
picked, and refuses any text with a character a shell reads (FORBIDDEN), or that isn't plain
printable ASCII (the graph runs Python 2.7 on some shows). The options it writes are read
back as a shell would split them before they are offered (shell_safe).

What is here, none of which writes to ShotGrid:
  runs_from_a_flip()  why a workflow can't run from a status flip, or None
  graph_options()     the options the farm's graph takes, written safely: the only writer
  build()             the Automate's fields and options from the form, what stops it from
                      being published (problems) and what to look at (warnings)
  fires()             whether it would fire for a Version, for the parts the farm can read
                      (its status, its step, its shot); the publish type is Daiquiri's alone
  options_of()        the farm's options read back, and spec_of() the form that wrote an
                      Automate, to edit it or copy it to another show (decision 0085)
  dispatch_pairs()    the same options as a dispatch_graph_rdo's name/value rows, for
                      Houdini's AI Farm dispatch node (decision 0092)

The manager's side (comfyfarm.manager.automates) asks ShotGrid and the farm for the rest."""

from __future__ import annotations

import ast
import json
import math
import re
import shlex

__all__ = ["FORBIDDEN", "STATUS", "PUBLISH_KEYS", "unsafe", "runs_from_a_flip", "runs_from_houdini", "input_param",
           "form_params", "sequence_of", "sequences", "context_of", "matches", "literal", "graph_options",
           "dispatch_pairs", "build", "fires",
           "shell_safe", "options_of", "spec_of"]

# What a shell reads in a double-quoted string or around it. Some are safe inside the quotes,
# but none is needed in a prompt, a name or a description, and refusing them all keeps the
# options plain text however Daiquiri quotes them.
FORBIDDEN = "\"'$`\\;|&<>{}"
STATUS = "apr"                 # Approved: Daiquiri fires it (Peter, 2026-12-03: live once published)
CONTEXT_TYPES = ("", "Shot", "Asset")
_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")          # a workflow's or a param's name
_SEQUENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]*$")         # no regex characters in the context
_STATUS = re.compile(r"^[A-Za-z0-9_]{1,16}$")
_PUBLISH_TYPE = re.compile(r"^[A-Za-z0-9_.]+(/[A-Za-z0-9_.]+)*$")
_TOKENS = re.compile(r"^[A-Za-z0-9_=|.*+?()\[\]\\ -]*$")      # Daiquiri's regex filters; not in the shell
_GRAPH = re.compile(r"^/[A-Za-z0-9_./-]+$")
NAME_MAX, DESCRIPTION_MAX = 100, 300
# What the graph's publishParams takes. kind (shot, asset or sequence: what `shot` names, decision 0246) is sent
# only when set, so Daiquiri's comfyfarm_trigger, which doesn't know it, never gets it from an Automate.
PUBLISH_KEYS = ("show", "shot", "kind", "step", "template", "description", "dry_run")
PUBLISH_KINDS = ("shot", "asset", "sequence")


def unsafe(text: str, what: str) -> str | None:
    """Why a text can't go into what Daiquiri runs, as the artist reads it, or None."""
    if not isinstance(text, str):
        return f"{what} must be text."
    bad = "".join(sorted({c for c in text if c in FORBIDDEN}))
    if bad:
        return (f"{what} has {' '.join(bad)}, which Daiquiri's shell would read as a command. Use letters, digits, "
                f"spaces and , . : - _ / ( ) + = ? ! # % @ * [ ] instead.")
    if any(c in "\r\n\t" for c in text):
        return f"{what} is on more than one line: Daiquiri passes it on one. Put it on one line."
    odd = "".join(sorted({c for c in text if not " " <= c <= "~"}))
    if odd:
        return (f"{what} has {odd}, which isn't plain ASCII: the farm's graph runs Python 2.7 on some shows. "
                f"Use plain letters.")
    return None


def runs_from_a_flip(wf, provider=None, refused: str | None = None, one_image: bool = False) -> str | None:
    """Why a workflow can't run from a status flip, or None. The farm's graph gives it the
    Version as `input`, and nothing else: so it needs one input of that name that takes frames
    (or a clip), and no other required input. One at an outside provider may run (decision 0090):
    the policy (`refused`), the show's cap and the farm's yes above `budgets.confirm_above` stand
    between a flip and the money, and the builder says what each match spends.
    `provider`: its catalog.Provider, no longer a reason; `refused`: why the policy refuses it on
    the show; `one_image`: a workflow that takes one image may run, as from Houdini's node, whose
    input names its frame (decision 0208). Houdini's node has its own rule: runs_from_houdini."""
    if not wf.enabled:
        return "it's disabled: " + "; ".join(wf.problems)
    if wf.shotgrid is False:
        return "its definition keeps it out of ShotGrid (shotgrid: false)"
    if getattr(wf, "textures", None):
        return "it makes textures from an asset's texture folder, not from a Version's frames"
    port = wf.port
    if port is None:
        return "it has no image input for the Version"
    if port.name != "input":
        return f"its image input is {port.name}, and the farm's graph gives the Version as input"
    if port.takes == "image" and not one_image:
        return "it takes one image, so the Version's frame would have to be picked"
    others = [p for p in wf.other_ports if p.required]
    if others:
        return "it also needs " + ", ".join(wf.params[p.name].label or p.name for p in others)
    if refused:
        return refused
    return None


def runs_from_houdini(wf, refused: str | None = None) -> str | None:
    """Why a workflow can't have Houdini's AI Farm node, or None (decision 0277). The node is a form: its
    Input feeds the workflow's main input whatever its name, a workflow with none has no Input, and its
    other inputs are fields. So only a workflow the farm can't run at all, or the show's policy refuses
    (`refused`, policy.yaml), is left out."""
    if not wf.enabled:
        return "it's disabled: " + "; ".join(wf.problems)
    return refused


def input_param(wf) -> str | None:
    """The param Houdini's node's Input feeds: the workflow's main image input, else its main file
    (decision 0264), else None: a workflow that takes no input, a prompt alone (decision 0277)."""
    if wf.port is not None:
        return wf.port.name
    return wf.file_port.name if getattr(wf, "file_port", None) is not None else None


def form_params(wf) -> list[dict]:
    """The params an Automate can set (their schema): all but the inputs and the output
    folder, which the farm decides for each Version."""
    return [p.schema() for n, p in wf.params.items() if n not in wf.ports and p.type != "output_folder"]


def sequence_of(shot: str) -> str:
    """A shot's sequence, from its code (<sequence>_<number>, as lookup.version() reads them)."""
    return shot.rpartition("_")[0]


def sequences(shots: list[dict]) -> list[dict]:
    """A show's sequences as the pipeline names them, from its shots' codes, with how many shots
    each has and their codes, to pick some (decision 0202): [{code, shots, names}]."""
    names: dict[str, list[str]] = {}
    for s in shots:
        seq = sequence_of(s["code"])
        if seq:
            names.setdefault(seq, []).append(s["code"])
    return [{"code": k, "shots": len(names[k]), "names": sorted(names[k], key=str.lower)}
            for k in sorted(names, key=str.lower)]


def context_of(show: str, seqs: list[str], shots: list[str] | None = None) -> str:
    """Daiquiri's trigger context: the show, or for each sequence a prefix for its shots, or its
    picked shots. Daiquiri compares each (a regex) to the Version's context name, from its
    start, and to its show's name: `301011_` is every shot of sequence 301011 and nothing else,
    new ones too; `301011_0070$` is that one shot (decision 0202)."""
    if not seqs:
        return show
    out = []
    for seq in seqs:
        picked = [s for s in shots or [] if sequence_of(s) == seq]
        out += [f"{s}$" for s in picked] if picked else [f"{seq}_"]
    return " ".join(out)


def matches(context: str, name: str | None, show: str | None) -> bool:
    """Whether a trigger context matches a Version's context (its shot) or show, as Daiquiri
    reads it: a pattern from the start of the name, `!-` before one to leave it out."""
    names = [n for n in (name, show) if n]
    hit = False
    for pattern in context.split():
        leave_out = pattern.startswith("!-")
        try:
            rx = re.compile(pattern[2:] if leave_out else pattern)
        except re.error:
            continue
        if any(rx.match(n) for n in names):
            if leave_out:
                return False
            hit = True
    return hit


def _value(v) -> str:
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError("a number must be finite")
        return repr(v)
    if isinstance(v, str):
        why = unsafe(v, "A value")
        if why:
            raise ValueError(why)
        return f"'{v}'"
    raise ValueError(f"a value can't be {type(v).__name__}")


def literal(d: dict) -> str:
    """A dict as the Python literal the graph reads (ast.literal_eval, Python 2.7 and 3), with
    single quotes only, so it can sit in double quotes in the shell."""
    for k in d:
        if not _NAME.match(str(k)):
            raise ValueError(f"{k!r} isn't a name")
    return "{" + ", ".join(f"'{k}': {_value(v)}" for k, v in d.items()) + "}"


def shell_safe(options: str, words: list[str]) -> bool:
    """Whether options read back, as a shell splits them, as exactly these words, with
    nothing the shell would expand or run."""
    if any(c in options for c in "$`\\;|&<>\n\r"):
        return False
    try:
        return shlex.split(options) == words
    except ValueError:
        return False


def graph_options(workflow: str, params: dict | None = None, publish: bool = False, publish_params: dict | None = None,
                  dry_run: bool = False, input_param: str = "input") -> tuple[str, list[str]]:
    """The farm's graph's options (sg_options, or the end of a dispatchGraph line) for a job:
    `--workflow <name> [--params "<dict>"] [--publish [--publishParams "<dict>"]] [--dryRun]`,
    and the words a shell splits them into. `params` and `publish_params` are plain values
    (text, numbers, true or false), already checked as a submit checks them; publish_params
    takes the farm's publish keys (show, shot, kind, step, template, description, dry_run).

    ValueError when a name or a value can't go into a shell as it is (unsafe), or the result
    wouldn't read back as these words (shell_safe). This is the one place they are written:
    anything that hands Daiquiri or dispatchGraph options for the farm's graph uses it."""
    if not _NAME.match(str(workflow or "")):
        raise ValueError(f"{workflow!r} isn't a workflow's name")
    unknown = sorted(set(publish_params or {}) - set(PUBLISH_KEYS))
    if unknown:
        raise ValueError(f"publishParams takes {', '.join(PUBLISH_KEYS)}, not {', '.join(unknown)}")
    words, parts = ["--workflow", workflow], ["--workflow", workflow]
    if input_param != "input":
        # Houdini's graph only (decision 0277): which param its --input feeds, `none` for no input.
        if not _NAME.match(str(input_param or "")):
            raise ValueError(f"{input_param!r} isn't a param's name")
        words += ["--inputParam", input_param]
        parts += ["--inputParam", input_param]
    if params:
        words += ["--params", literal(params)]
        parts += ["--params", f'"{literal(params)}"']
    if publish:
        words.append("--publish")
        parts.append("--publish")
        if publish_params:
            words += ["--publishParams", literal(publish_params)]
            parts += ["--publishParams", f'"{literal(publish_params)}"']
    elif publish_params:
        raise ValueError("publishParams without --publish: the graph would only warn and publish nothing")
    if dry_run:
        words.append("--dryRun")
        parts.append("--dryRun")
    options = " ".join(parts)
    if not shell_safe(options, words):
        raise ValueError("the options wouldn't read back as written")
    return options, words


def dispatch_pairs(words: list[str]) -> list[list[str]]:
    """graph_options()' words as a dispatch_graph_rdo's Graph Options rows, [[name, value]]:
    Rodeo's tractorSubmit passes each row on as `--name value` (a list, no shell), so a flag
    (--publish, --dryRun) gets an empty value, which dispatchGraph ignores for a flag."""
    out: list[list[str]] = []
    i = 0
    while i < len(words):
        name = words[i]
        if not name.startswith("--"):
            raise ValueError(f"{name!r} isn't an option's name")
        value = words[i + 1] if i + 1 < len(words) and not words[i + 1].startswith("--") else None
        out.append([name[2:], value or ""])
        i += 1 if value is None else 2
    return out


def _problem(field: str, text: str) -> dict:
    return {"field": field, "text": text}


def _params(wf, given: dict, problems: list, skip: tuple = ()) -> dict:
    """The values that differ from the workflow's defaults, checked as a submit checks them and
    for the shell: what --params says. A required one without a default must be given. `skip`:
    params given another way (Houdini's node's Input, when it feeds a file input)."""
    out = {}
    form = {p["name"] for p in form_params(wf)} - set(skip)
    for name in sorted(set(given) - form):
        problems.append(_problem(f"params.{name}", f"{wf.label} has no setting {name} an Automate can give."))
    for name, p in wf.params.items():
        if name not in form:
            continue
        raw = given.get(name)
        label = p.label or name
        if raw is None or raw == "":
            if p.required and p.default in (None, ""):
                problems.append(_problem(f"params.{name}", f"{label} is required: {wf.label} needs it."))
            continue
        try:
            value = p.coerce(raw)
        except ValueError as e:
            problems.append(_problem(f"params.{name}", str(e)))
            continue
        if isinstance(value, str):
            why = unsafe(value, label)
            if why:
                problems.append(_problem(f"params.{name}", why))
                continue
        if isinstance(value, float) and not math.isfinite(value):
            problems.append(_problem(f"params.{name}", f"{label} must be a finite number."))
            continue
        try:
            default = p.coerce(p.default) if p.default not in (None, "") else None
        except ValueError:
            default = None
        if value != default or p.required:
            out[name] = value
    return out


def build(spec: dict, wf, *, show: str, graph: str, user: str, statuses: list[str] | None,
          steps: list[dict] | None, seqs: list[dict] | None, publish: dict | None, why_not: str | None,
          shots_total: int | None = None, spends: dict | None = None) -> dict:
    """The Automate the form describes: {name, fields, options, words, command, params,
    publish_params, problems: [{field, text}], warnings: [{kind, text}], notes, shots}.

    - `spec`: the form, as the dashboard sends it (manager.automates.Spec).
    - `statuses`: the Version statuses the site has (None: ShotGrid can't say; any plain code).
    - `steps`: the site's steps [{id, code, short_name}] (None: ShotGrid can't say).
    - `seqs`: the show's sequences [{code, shots}] (None: ShotGrid can't say).
    - `publish`: what publishing the workflow takes (Publisher.options), or None.
    - `why_not`: why the workflow can't run from a status flip (runs_from_a_flip).
    - `spends`: for a workflow at an outside provider, {provider, price, cap, confirm_above}, as
      the manager worked them out (cap: the show's, said as text, or None): the warning that each
      match spends money (decision 0090).
    Nothing here asks anything: the manager gives what ShotGrid and the farm said."""
    problems: list[dict] = []
    warnings: list[dict] = []
    notes: list[str] = []
    label = (wf.label or wf.name) if wf is not None else ""

    if wf is None or why_not:
        problems.append(_problem("workflow", f"{label or spec.get('workflow') or 'That workflow'} can't run from "
                                             f"a status flip: {why_not or 'there is no such workflow'}."))
    if not _GRAPH.match(graph or ""):
        problems.append(_problem("graph", "The farm's graph (shotgrid.automate.graph in the manager's config.yaml) "
                                          "must be an absolute path of letters, digits and . _ - /."))

    # ------------------------------------------------------------ when it fires
    picked = [str(s).strip() for s in spec.get("statuses") or [] if str(s).strip()]
    if not picked:
        problems.append(_problem("statuses", "Pick at least one status: the automate fires when a Version flips "
                                             "to one of them."))
    for s in picked:
        if not _STATUS.match(s) or (statuses is not None and s not in statuses):
            problems.append(_problem("statuses", f"{s} isn't a Version status in ShotGrid."))
    by_id = {s["id"]: s for s in steps or []}
    step_ids = [s for s in spec.get("steps") or []]
    chosen = []
    for sid in step_ids:
        s = by_id.get(sid)
        if s is None and steps is not None:
            problems.append(_problem("steps", f"Step {sid} isn't one of ShotGrid's pipeline steps."))
        elif s is not None:
            chosen.append(s)
    if not step_ids:
        problems.append(_problem("steps", "Pick at least one step: Daiquiri compares it to the step of the "
                                          "Version's published file."))
    ptype = str(spec.get("publish_type") or "").strip()
    if not ptype:
        problems.append(_problem("publish_type", "Pick a publish type: Daiquiri looks for a published file of "
                                                 "that type behind the Version."))
    elif not _PUBLISH_TYPE.match(ptype):
        problems.append(_problem("publish_type", f"The publish type {ptype} won't do: letters, digits, . and _, "
                                                 f"with / between steps (render/workfile)."))
    whole = spec.get("scope") != "sequences"
    picked_seqs = [str(s).strip() for s in spec.get("sequences") or [] if str(s).strip()]
    picked_shots = list(dict.fromkeys(str(s).strip() for s in spec.get("shots") or [] if str(s).strip()))
    known = {s["code"]: s["shots"] for s in seqs or []}
    names = {s["code"]: set(s.get("names") or []) for s in seqs or []}
    if whole:
        picked_seqs, picked_shots = [], []
    elif not picked_seqs:
        problems.append(_problem("sequences", "Pick at least one sequence, or the whole show."))
    for s in picked_seqs:
        if not _SEQUENCE.match(s) or (seqs is not None and s not in known):
            problems.append(_problem("sequences", f"{s} isn't one of {show}'s sequences."))
    for s in picked_shots:                         # shots picked in a sequence: only those (decision 0202)
        seq = sequence_of(s)
        if not _SEQUENCE.match(s) or seq not in picked_seqs:
            problems.append(_problem("shots", f"{s} isn't a shot of a picked sequence."))
        elif seqs is not None and s not in names.get(seq, ()):
            problems.append(_problem("shots", f"{s} isn't one of {seq}'s shots in ShotGrid."))
    context = context_of(show, picked_seqs, picked_shots)
    shots = shots_total if whole else (sum(len([p for p in picked_shots if sequence_of(p) == s]) or known.get(s, 0)
                                           for s in picked_seqs) if seqs is not None else None)
    ctype = spec.get("context_type") or ""
    if ctype not in CONTEXT_TYPES:
        problems.append(_problem("context_type", "Context type must be Shot, Asset or any."))
    tokens = str(spec.get("tokens") or "").strip()
    if tokens and (not _TOKENS.match(tokens) or len(tokens) > 200):
        problems.append(_problem("tokens", "Publish-flow tokens are name=pattern filters (element=mp01|el01), "
                                           "separated by spaces."))

    # ------------------------------------------------------------ what runs
    params = _params(wf, spec.get("params") or {}, problems) if wf is not None and not why_not else {}
    publishes = bool(spec.get("publish"))
    pp: dict = {}
    pstep = None
    if publishes and wf is not None and not why_not:
        if publish is None or publish.get("why"):
            problems.append(_problem("publish", f"{label} can't be published from the farm: "
                                                f"{(publish or {}).get('why') or 'publishing is off'}"))
        else:
            pstep = str(spec.get("publish_step") or publish.get("step") or "").strip()
            if pstep not in (publish.get("steps") or []):
                problems.append(_problem("publish_step", f"{pstep or 'No step'} isn't one of the steps the farm "
                                                         f"publishes to ({', '.join(publish.get('steps') or [])})."))
            elif pstep != publish.get("step"):
                pp["step"] = pstep
            template = str(spec.get("template") or publish.get("template") or "").strip()
            if template not in (publish.get("templates") or []):
                problems.append(_problem("template", f"{template or 'No template'} isn't a usable Nuke template "
                                                     f"for {label}."))
            elif template != publish.get("template"):
                pp["template"] = template
            pdesc = str(spec.get("publish_description") or "").strip()
            why = unsafe(pdesc, "The daily's description") if pdesc else None
            if why:
                problems.append(_problem("publish_description", why))
            elif pdesc:
                if len(pdesc) > 500:
                    problems.append(_problem("publish_description", "The daily's description is over 500 "
                                                                    "characters, the farm's limit."))
                else:
                    pp["description"] = pdesc
    dry = bool(spec.get("dry_run"))

    # ------------------------------------------------------------ the entity's own text
    first_text = next((v for v in params.values() if isinstance(v, str) and v.strip()), "")
    default_name = f"AI Farm - {label}" + (f" - {first_text[:40]}" if first_text else "")
    name = str(spec.get("name") or "").strip() or "".join(c for c in default_name if c not in FORBIDDEN)
    why = unsafe(name, "The name")
    if why:
        problems.append(_problem("name", why))
    elif len(name) > NAME_MAX:
        problems.append(_problem("name", f"The name is over {NAME_MAX} characters."))
    description = str(spec.get("description") or "").strip()
    why = unsafe(description, "The description") if description else None
    if why:
        problems.append(_problem("description", why))
    elif len(description) > DESCRIPTION_MAX:
        problems.append(_problem("description", f"The description is over {DESCRIPTION_MAX} characters: Daiquiri "
                                                f"puts it in the note on every Version it fires for."))

    # ------------------------------------------------------------ what Daiquiri runs
    options, words = "", []
    if wf is not None:
        try:
            options, words = graph_options(wf.name, params, publish=publishes, publish_params=pp, dry_run=dry)
        except ValueError as e:                    # a value _params let through: never, but never pass it on
            problems.append(_problem("options", f"The farm couldn't write options Daiquiri's shell would read as "
                                                f"they are ({e}). Tell the farm's admins."))

    # ------------------------------------------------------------ what to look at
    if publishes and pstep:
        loop = [s for s in chosen if pstep.lower() in (s["short_name"].lower(), s["code"].lower())]
        statuses_said = " or ".join(picked) or "a trigger status"
        if loop:
            problems.append(_problem("publish_step", f"It publishes its daily in {pstep}, which is also a trigger step "
                                                     f"({loop[0]['code']}): when that daily flips to {statuses_said}, "
                                                     f"it could trigger itself again. Publish to another step, or "
                                                     f"take {loop[0]['code']} out of the trigger steps."))
        else:
            notes.append(f"Its daily goes to {pstep}, which isn't a trigger step, so it can't trigger itself.")
    elif not publishes:
        notes.append("Nothing is published back to ShotGrid, so it can't trigger itself.")
    if whole and not any(p["field"] == "sequences" for p in problems):
        n = f"any of {shots} shots" if shots else "any shot"
        warnings.append({"kind": "scope", "text": f"The whole show: every matching status flip on {n} of {show} "
                                                  f"queues a farm job. Narrow it to sequences unless that's "
                                                  f"what you want."})
    if spends and wf is not None and not why_not and not dry:
        bits = [f"Each Version that matches spends money at {spends['provider']} ({spends['price']})."]
        if spends.get("cap"):
            bits.append(spends["cap"])
        if spends.get("confirm_above"):
            bits.append(f"A job estimated at ${spends['confirm_above']:g} or more is refused, since a status flip "
                        f"can't say yes for an artist.")
        bits.append("A Version that flips to a picked status again runs, and spends, again. Try it on a Version "
                    "to see what one costs.")
        warnings.append({"kind": "spends", "text": " ".join(bits)})
    if dry:
        notes.append("Dry run: the farm only checks each job and queues nothing. Take it off once a status flip "
                     "shows it works.")

    fields = {
        "code": name, "description": description, "project": show,
        "sg_status_list": STATUS,
        "sg_trigger_status": ",".join(picked),
        "sg_trigger_steps": [{"type": "Step", "id": s["id"], "name": s["code"]} for s in chosen],
        "sg_publish_type": ptype,
        "sg_trigger_context": context,
        "sg_context_type": ctype,
        "sg_publishflow_tokens": tokens,
        "sg_process": graph,
        "sg_options": options,
        "sg_step": None,                             # the daily's own step; the farm's graph doesn't use it
        "sg_job_owner": user,
        "sg_watchers": [],
        "tags": [],
    }
    command = (f'dispatchGraph {graph} --step <the daily\'s step> --description "<Daiquiri\'s notice>" '
               f"--versionId <the Version> --sgEventId <the event> {options}").rstrip()
    return {"name": name, "fields": fields, "options": options, "words": words, "command": command,
            "params": params, "publish_params": pp if publishes else None, "publish_step": pstep,
            "problems": problems, "warnings": warnings, "notes": notes, "shots": shots, "whole": whole,
            "ok": not problems}


def fires(built: dict, version: dict, step: dict | None, step_known: bool) -> list[dict]:
    """Whether an Automate would fire for a Version, for the parts the farm can read:
    [{what, ok, says}], ok True, False, or None when the farm can't tell.

    - `built`: build()'s answer; `version`: lookup.version()'s.
    - `step`: the Version's pipeline step ({id, name}) or None; `step_known`: whether the
      site's Version has that field (else the step isn't checked)."""
    f = built["fields"]
    statuses = [s for s in f["sg_trigger_status"].split(",") if s]
    now = version.get("status") or "none"
    said = " or ".join(statuses) or "(no status)"
    out = [{"what": "Status", "ok": None,
            "says": f"it fires when the Version flips to {said} (it is {now} now)"}]
    trigger = {s["id"]: s["name"] for s in f["sg_trigger_steps"]}
    if not step_known:
        out.append({"what": "Step", "ok": None, "says": "Daiquiri compares the step of its published file; the "
                                                        "farm can't read the Version's step on this site"})
    elif step is None:
        out.append({"what": "Step", "ok": False, "says": "the Version has no pipeline step"})
    else:
        ok = step.get("id") in trigger
        out.append({"what": "Step", "ok": ok, "says": f"{step.get('name')} is {'' if ok else 'not '}a trigger step"})
    show = f["project"]
    if version.get("show") and show and version["show"].lower() != show.lower():
        out.append({"what": "Context", "ok": False,
                    "says": f"it's a Version of {version['show']}, and this automate is for {show}"})
    else:
        where = version.get("shot") or version.get("entity")
        ok = matches(f["sg_trigger_context"], where, version.get("show"))
        verb = "matches" if ok else "doesn't match"
        out.append({"what": "Context", "ok": ok,
                    "says": f"{where or 'its context'} {verb} {f['sg_trigger_context'] or '(no context)'}"})
    out.append({"what": "Publish type", "ok": None,
                "says": f"Daiquiri looks for a published file of type {f['sg_publish_type'] or '(none)'} behind it; "
                        f"the farm can't read that"})
    return out


def options_of(options: str | None) -> dict | None:
    """The farm's options read back: {workflow, params, publish, publish_params, dry_run}, or
    None when they aren't what graph_options() writes (typed by hand in ShotGrid, say). Only
    read: nothing here is run, and the dicts are literals (ast.literal_eval), or JSON."""
    try:
        words = shlex.split(options or "")
    except ValueError:
        return None
    out = {"workflow": "", "params": {}, "publish": False, "publish_params": {}, "dry_run": False}
    i = 0
    while i < len(words):
        w = words[i]
        if w in ("--workflow", "--params", "--publishParams") and i + 1 < len(words):
            value, i = words[i + 1], i + 2
            if w == "--workflow":
                if not _NAME.match(value):
                    return None
                out["workflow"] = value
                continue
            try:
                d = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                try:
                    d = json.loads(value)
                except ValueError:
                    return None
            if not isinstance(d, dict):
                return None
            out["params" if w == "--params" else "publish_params"] = d
        elif w == "--publish":
            out["publish"], i = True, i + 1
        elif w == "--dryRun":
            out["dry_run"], i = True, i + 1
        else:
            return None
    return out if out["workflow"] else None


def spec_of(fields: dict, show: str) -> dict | None:
    """The form that would write an Automate (as the dashboard sends it to build()), to edit it
    or copy it to another show; None when its options aren't the farm's. `fields`: the
    Automate as ShotGrid gives it; `show`: its show's code."""
    o = options_of(fields.get("sg_options"))
    if o is None:
        return None
    context = str(fields.get("sg_trigger_context") or "").split()
    seqs = [c[:-1] for c in context if c.endswith("_") and _SEQUENCE.match(c[:-1])]
    shots = [c[:-1] for c in context if c.endswith("$") and _SEQUENCE.match(c[:-1]) and sequence_of(c[:-1])]
    for s in shots:                                # a picked shot's sequence is picked, with only those shots
        if sequence_of(s) not in seqs:
            seqs.append(sequence_of(s))
    pp = o["publish_params"]
    return {
        "show": show, "name": str(fields.get("code") or ""), "description": str(fields.get("description") or ""),
        "statuses": [s.strip() for s in str(fields.get("sg_trigger_status") or "").split(",") if s.strip()],
        "steps": [s["id"] for s in fields.get("sg_trigger_steps") or [] if isinstance(s, dict) and s.get("id")],
        "publish_type": str(fields.get("sg_publish_type") or ""),
        # The whole show, or its sequences; a context the form can't write (typed in ShotGrid) comes
        # back as the sequences it names, for the artist to check.
        "scope": "show" if not context or context == [show] else "sequences", "sequences": seqs, "shots": shots,
        "context_type": str(fields.get("sg_context_type") or ""),
        "tokens": str(fields.get("sg_publishflow_tokens") or ""),
        "workflow": o["workflow"], "params": o["params"], "publish": o["publish"],
        "publish_step": str(pp.get("step") or ""), "template": str(pp.get("template") or ""),
        "publish_description": str(pp.get("description") or ""), "dry_run": o["dry_run"]}
