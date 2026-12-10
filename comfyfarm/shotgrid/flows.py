"""Rodeo's publish flows: each publish type's naming template and its tokens (decision 0293).

The pipeline names a publish from its flow's template: a precomp is `{step}.{variant}.{name}.{part}`, so
`comp.primary.keyframe.main` is step comp, variant primary, name keyframe and part main. A placeholder shows one
menu per token, in the template's order, as Rodeo's PlaceholderRdo does. The flows are the pipeline team's snapshot
of `rdo_publish_flow_configs`, kept in the repository as docs/rodeo-publish-flows.md (its summary table is read
here, so that file is the only list): regenerate it when the package changes. A flow's name is its publish type in
every flow of the snapshot, and the type is what ShotGrid's TankPublishedFile holds (`tank_type`)."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Flow", "load", "default"]

# | `precomp` | `precomp` | `{step}.{variant}.{name}.{part}` | `step`, `variant`, `name`, `part` | ...
_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|\s*`([^`]*)`\s*\|([^|]*)\|")
_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def default(token: str) -> str:
    """What PlaceholderRdo puts in a token left empty: `part` -> `defPart` (rdo_houdini's nodeParmFactory)."""
    return "def%s" % token.capitalize()


@dataclass(frozen=True)
class Flow:
    name: str
    type: str                       # the publish type, ShotGrid's tank_type
    template: str
    tokens: tuple[str, ...]         # in the template's order, each once
    mandatory: tuple[str, ...]

    @property
    def pattern(self) -> re.Pattern:
        """The template as a pattern: a token is one or more characters but a dot; a token that comes back is the
        same value again."""
        out, seen, at = [], set(), 0
        for m in _TOKEN.finditer(self.template):
            out.append(re.escape(self.template[at:m.start()]))
            token = m.group(1)
            out.append(f"(?P={token})" if token in seen else f"(?P<{token}>[^.]+?)")
            seen.add(token)
            at = m.end()
        out.append(re.escape(self.template[at:]))
        return re.compile("^" + "".join(out) + "$")

    def split(self, name: str) -> dict[str, str] | None:
        """A publish's name as its token values, or None when the name doesn't follow the template (a publish made
        before the flow, or by hand)."""
        m = self.pattern.match(name or "")
        return {t: m.group(t) for t in self.tokens} if m else None

    def join(self, values: dict[str, str]) -> str | None:
        """The publish's name from its token values, or None while one is missing."""
        if any(not values.get(t) for t in self.tokens):
            return None
        return _TOKEN.sub(lambda m: values[m.group(1)], self.template)


def _parse(text: str) -> dict[str, Flow]:
    flows = {}
    for line in text.splitlines():
        m = _ROW.match(line)
        if not m or m.group(1) == "Flow":
            continue
        name, kind, template, mandatory = m.group(1), m.group(2), m.group(3), m.group(4)
        tokens = tuple(dict.fromkeys(_TOKEN.findall(template)))
        flows[name] = Flow(name=name, type=kind, template=template, tokens=tokens,
                           mandatory=tuple(re.findall(r"`([^`]+)`", mandatory)))
    return flows


def load(path) -> dict[str, Flow]:
    """The flows by name, read from the doc's summary table; read again when the file changes. A file that can't be
    read gives no flows: the menus then offer the publishes' names whole, without token menus."""
    path = Path(path)
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    with _lock:
        cached = _cache.get(str(path))
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            flows = _parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            return {}
        _cache[str(path)] = (stamp, flows)
        return flows
