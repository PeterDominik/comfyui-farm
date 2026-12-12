"""An input on the panel's form: A path or A placeholder (decision 0297), as on Houdini's node (decision 0290).

A path is what the panel always had: a file, a sequence or a movie, typed, browsed or From selected. An input of
one image given a sequence or a movie gets a Frame row, First, Middle, Last or a number, sent after the path
(`… middle`, decision 0296).

A placeholder names a publish, as Rodeo's PlaceholderRdo does, and the farm looks it up when the job is submitted
(decision 0295): its Context (Current, the session's, or Custom, a show and an asset, a sequence or a shot), its
Type, one menu per token of the type's naming template (decision 0293), its Version (Latest, Latest approved or a
number), the Frame of an input of one image or the Frames of the others, and Only files named. Reads says what the
farm finds for it now. The form sends the farm the reference the graph and the manager read:

    publish: project=drb3 sequence=306025 shot=306025_0430 type=plate name=mp01.acescg.undistorted.main version=latest

Everything here is plain Python, without Qt or a DCC, so it is unit-tested (tests/test_panel_inputs.py); the rows
themselves are comfyfarm_panel.InputRows.
"""

from __future__ import annotations

import re

MODES = ("path", "publish")
MODE_LABELS = {"path": "A path", "publish": "A placeholder"}       # Houdini's node says the same
CONTEXTS = ("current", "custom")
CONTEXT_LABELS = {"current": "Current", "custom": "Custom"}
FRAMES = ("first", "middle", "last", "number")
FRAME_LABELS = {"first": "First", "middle": "Middle", "last": "Last", "number": "A frame number"}
RULES = ("latest", "approved")
# ShotGrid's statuses as an artist reads them in Reads and the Version menu; others are shown as they are.
STATUS_WORDS = {"apr": "approved", "psh": "pushed", "fin": "final", "ip": "in progress", "rev": "pending review",
                "wtg": "waiting", "omt": "omitted", "del": "deleted", "void": "void"}
FILE_KINDS = ("geometry", "cache", "camera")       # the inputs that are not images that can be a placeholder
PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")  # a word the reference can carry (the graph's and the manager's)
PREFIX = "publish:"
_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_NUMBERED = re.compile(r"%0?\d*d|#+|\$F\d*|@+")    # a frame pattern in a file name
MOVIES = (".mov", ".mp4", ".m4v", ".mxf", ".webm", ".mkv")
_RANGE = re.compile(r"^(?P<path>.*?\S)\s+(?P<first>-?\d+)\s*-\s*(?P<last>-?\d+)\s*$")
_ONE = re.compile(r"^(?P<path>.*?\S)\s+(?P<frame>-?\d+)\s*$")
_WORD = re.compile(r"^(?P<path>.*?\S)\s+(first|middle|last)\s*$", re.IGNORECASE)
_FRAMES = re.compile(r"^\s*(-?\d+)\s*-\s*(-?\d+)\s*$")


class InputError(ValueError):
    """Why an input gives the farm nothing yet, as the artist reads it."""


# ------------------------------------------------------------ which inputs
def can_be_placeholder(p: dict) -> bool:
    """An input that can be A placeholder: an image input, or one that takes geometry, a cache or a camera."""
    return p.get("type") == "sequence" or (p.get("type") == "file" and p.get("file_takes") in FILE_KINDS)


def one_image(p: dict) -> bool:
    return p.get("type") == "sequence" and p.get("takes") == "image"


def is_cache(p: dict) -> bool:
    return p.get("file_takes") == "cache"


def start_mode(saved, default: str | None) -> str:
    """An input's mode when the form is built: the artist's last for that input, else the DCC's (A path in Nuke,
    A placeholder in Houdini)."""
    for value in (saved, default):
        if value in MODES:
            return str(value)
    return "path"


# ------------------------------------------------------------ A path
def wants_frame(p: dict, text: str) -> bool:
    """The Frame row under A path: an input of one image given a sequence, a movie or a folder, with no frame
    after it (a range is fine: the frame is taken from it)."""
    if not one_image(p):
        return False
    text = (text or "").strip()
    if not text or text.startswith(PREFIX):
        return False
    m = _RANGE.match(text)
    if m:
        text = m.group("path")
    elif _ONE.match(text) or _WORD.match(text):
        return False
    name = text.replace("\\", "/").rstrip("/").rpartition("/")[2]
    ext = name.rpartition(".")[2].lower() if "." in name else ""
    return bool(_NUMBERED.search(name)) or name.lower().endswith(MOVIES) or not ext


def path_value(text: str, frame: str | None = None, number: int | None = None) -> str:
    """The path as the farm takes it: with the Frame row's word, or its number, after it (decision 0296)."""
    text = (text or "").strip()
    if not text or frame not in FRAMES:
        return text
    if frame == "number":
        m = _RANGE.match(text)
        return f"{m.group('path') if m else text} {int(number or 0)}"
    return f"{text} {frame}"


# ------------------------------------------------------------ A placeholder
def current_words(context: dict) -> dict:
    """The session's context (RDO_CURRENT_*, comfyfarm_panel.PanelModel.rdo_context) as a reference names it:
    {project, sequence, shot}, {project, asset} or {project, sequence}; {} without a show. A shot's sequence is the
    session's, else its name's start (<sequence>_<number>, as the pipeline names shots)."""
    show = context.get("show")
    if not show:
        return {}
    if context.get("shot"):
        sequence = context.get("sequence") or context["shot"].rpartition("_")[0]
        return {"project": show, "sequence": sequence, "shot": context["shot"]}
    if context.get("asset"):
        return {"project": show, "asset": context["asset"]}
    if context.get("sequence"):
        return {"project": show, "sequence": context["sequence"]}
    return {"project": show}


def context_text(words: dict) -> str:
    """Current, greyed: 'drb3 › 306025 › 306025_0430'."""
    return " › ".join(words[k] for k in ("project", "sequence", "shot", "asset") if words.get(k))


def custom_words(show: str, kind: str, entity: str, sequence: str = "") -> dict:
    """A Custom context: its show and an asset, a sequence or a shot (with the shot's sequence)."""
    show, entity, sequence = (show or "").strip(), (entity or "").strip(), (sequence or "").strip()
    if kind == "asset":
        return {"project": show, "asset": entity}
    if kind == "sequence":
        return {"project": show, "sequence": entity}
    return {"project": show, "sequence": sequence or entity.rpartition("_")[0], "shot": entity}


def entity_of(words: dict) -> tuple[str, str]:
    """(kind, name) of a context's words, as the farm's menus ask: ('shot', '306025_0430')."""
    for kind in ("shot", "asset", "sequence"):
        if words.get(kind):
            return kind, words[kind]
    return "", ""


def default_token(token: str) -> str:
    """What PlaceholderRdo puts in a token left empty: `part` -> `defPart` (rdo_houdini's nodeParmFactory)."""
    return "def%s" % token.capitalize()


def tokens_of(template: str | None) -> list[str]:
    return list(dict.fromkeys(_TOKEN.findall(template or "")))


def join_name(template: str | None, values: dict) -> str:
    """A publish's name from its tokens, as the pipeline names one: a token left empty is its default."""
    return _TOKEN.sub(lambda m: (values.get(m.group(1)) or "").strip() or default_token(m.group(1)), template or "")


def split_name(template: str | None, name: str) -> dict | None:
    """A publish's name as its tokens, by its flow's template (a token is anything but a dot; one that comes back
    is the same again), or None when the name doesn't follow it: the farm's flows (comfyfarm.shotgrid.flows)."""
    if not template:
        return None
    out, seen, at = [], set(), 0
    for m in _TOKEN.finditer(template):
        out.append(re.escape(template[at:m.start()]))
        out.append(f"(?P={m.group(1)})" if m.group(1) in seen else f"(?P<{m.group(1)}>[^.]+?)")
        seen.add(m.group(1))
        at = m.end()
    out.append(re.escape(template[at:]))
    m = re.match("^" + "".join(out) + "$", name or "")
    return {t: m.group(t) for t in seen} if m else None


def reference_words(text: str) -> dict:
    """A reference's words, as the form wrote them: 'publish: project=drb3 type=plate' -> {project, type}. Only
    what a form writes is read; the farm's own reader checks them (comfyfarm.publish.resolver)."""
    text = (text or "").strip()
    if not text.startswith(PREFIX):
        return {}
    return dict(w.split("=", 1) for w in text[len(PREFIX):].split() if "=" in w)


def frames_words(text: str, label: str) -> str:
    """The Frames row: '1001-1100', '' when left empty (all the publish's frames)."""
    text = (text or "").strip()
    if not text:
        return ""
    m = _FRAMES.match(text)
    if not m or int(m.group(1)) > int(m.group(2)):
        raise InputError(f"{label}: Frames is {text}: it is the first and the last frame, 1001-1100. Empty: all of "
                         f"them.")
    return f"{int(m.group(1))}-{int(m.group(2))}"


def reference(values: dict, context: dict, label: str, p: dict | None = None) -> str:
    """The input's placeholder as the farm reads one. `values`: the rows', {ctx, show, kind, entity, sequence,
    type, template, mandatory, tokens, name, version ('latest', 'approved' or a number), frame, number, frames,
    file};
    `context`: the session's (rdo_context). A token left empty is its default, as PlaceholderRdo names it, but for
    the flow's mandatory ones (`mandatory`). InputError says what is missing, as the artist reads it."""
    p = p or {}
    if values.get("ctx") == "custom":
        kind = values.get("kind") or "shot"
        if not (values.get("show") or "").strip():
            raise InputError(f"{label} is A placeholder with a Custom context, and it names no show. Pick the Show.")
        if not (values.get("entity") or "").strip():
            raise InputError(f"{label} is A placeholder with a Custom context, and it names no {kind}. Pick one, or "
                             f"type it as ShotGrid has it.")
        where = custom_words(values["show"], kind, values["entity"], values.get("sequence") or "")
    else:
        where = current_words(context)
        if not where.get("project") or not (where.get("asset") or where.get("sequence")):
            raise InputError(f"{label} is A placeholder, and this session's context names no shot or asset "
                             f"(RDO_CURRENT_SHOW and RDO_CURRENT_SHOT or RDO_CURRENT_ASSET). Give it a Custom "
                             f"context.")
    kind_ = (values.get("type") or "").strip()
    if not kind_:
        raise InputError(f"{label} is A placeholder, and its Type is empty. Pick one from its menu.")
    if values.get("template"):
        tokens = values.get("tokens") or {}
        missing = [t for t in values.get("mandatory") or [] if not (tokens.get(t) or "").strip()]
        if missing:
            one = len(missing) == 1
            raise InputError(f"{label} is A placeholder, and its {' and '.join(missing)} {'is' if one else 'are'} "
                             f"empty: the {kind_} flow names every publish with {'it' if one else 'them'}. Pick from "
                             f"the menus.")
        name = join_name(values["template"], tokens)
    else:
        name = (values.get("name") or "").strip()
        if not name:
            raise InputError(f"{label} is A placeholder, and its Publish is empty. Pick one from its menu.")
    words = dict(where, type=kind_, name=name)
    rule = values.get("version")
    rule = "latest" if rule in (None, "") else rule
    if rule not in RULES:
        try:
            rule = int(str(rule).lstrip("v"))
        except ValueError:
            raise InputError(f"{label}: Version is {rule}: Latest, Latest approved or a version's number.") from None
        if rule < 1:
            raise InputError(f"{label}: Version is {rule}: give the version's number, or pick Latest.")
    words["version"] = rule
    if one_image(p):
        frame = values.get("frame") or "first"
        words["frame"] = int(values.get("number") or 0) if frame == "number" else frame
    else:
        frames = frames_words(values.get("frames") or "", label)
        if frames:
            words["frames"] = frames
    part = (values.get("file") or "").strip()
    if part:
        words["file"] = part
    for key, value in words.items():
        if not PLAIN.match(str(value).lstrip("-")):
            field = {"project": "Show", "sequence": "Sequence", "shot": "Shot", "asset": "Asset", "type": "Type",
                     "name": "Publish", "file": "Only files named"}.get(key, key)
            raise InputError(f"{label}: its {field} is {value}: one word of letters, digits, . _ and -, as ShotGrid "
                             f"has it.")
    order = ("project", "sequence", "shot", "asset", "type", "name", "version", "frame", "frames", "file")
    return PREFIX + " " + " ".join(f"{k}={words[k]}" for k in order if k in words)


def version_text(number) -> str:
    return f"v{int(number):03d}"


def version_items(publish: dict | None) -> list[tuple[str, object]]:
    """The Version menu, (text, value): Latest and Latest approved with the version each takes now, then the
    publish's versions, newest first, with their status and who published them."""
    publish = publish or {}
    latest, approved = publish.get("latest"), publish.get("approved")
    items = [(f"Latest ({version_text(latest)})" if latest else "Latest", "latest"),
             (f"Latest approved ({version_text(approved)})" if approved else
              ("Latest approved (none yet)" if publish else "Latest approved"), "approved")]
    for v in publish.get("versions") or []:
        status = STATUS_WORDS.get(v.get("status"), v.get("status") or "")
        by = f" · {v['by']}" if v.get("by") else ""
        items.append((f"{version_text(v['version'])} · {status}{by}", int(v["version"])))
    return items


def type_items(answer: dict) -> list[tuple[str, str]]:
    """The Type menu: the context's publish types with how many publishes of each."""
    return [(f"{t['type']}  ({t['publishes']})", t["type"]) for t in answer.get("types") or []]


def _frames_said(frames: str) -> str:
    m = _RANGE.match(frames or "")
    if m:
        first, last = int(m.group("first")), int(m.group("last"))
        return f"{first}-{last} ({last - first + 1} frames)"
    m = _ONE.match(frames or "")
    if m:
        return f"frame {m.group('frame')}"
    return "one file"


def reads_text(answer: dict | None) -> tuple[str, bool]:
    """Reads, from the farm's lookup (decision 0295): ('✓ plate mp01… v012 (approved) · 1001-1084 (84 frames)',
    True), or why it finds nothing, False."""
    if not answer:
        return "", True
    if not answer.get("ok"):
        return answer.get("why") or "The farm couldn't look it up.", False
    s = answer.get("source") or {}
    status = STATUS_WORDS.get(s.get("status"), s.get("status") or "")
    text = f"✓ {s.get('type')} {s.get('name')} {version_text(s.get('version') or 0)}"
    text += f" ({status})" if status else ""
    text += f" · {_frames_said(s.get('frames') or '')}"
    if s.get("flatten"):            # its USD made on Tractor before the job runs (decision 0307)
        text += " · an Alembic, made one USD on Tractor before the job runs"
    elif s.get("converted"):
        text += " · an Alembic, read as the USD made of it"
    return text, True
