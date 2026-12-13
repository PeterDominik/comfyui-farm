"""The published templates of a shot or an asset, asked of the pipeline by the manager (decision 0318): the menus of
Dispatch template (decision 0317), and the check that a template exists before a publish is made for it.

The list is the pipeline's own (comfyfarm/publish/template_finder.py reads it as Batchquiri does), and the pipeline's
packages live in the studio's rez environment, not in the farm's Python. So, as a placeholder's lookup does (decision
0295), the manager runs the finder as a command in a clean login shell (publish.graph.dispatch_template.find.shell
and .command):

    source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh <show> &&
    /rdo/software/rez/.../rez env rdo_publish_pipeline --
        python <repo>/comfyfarm/publish/template_finder.py --ask '<the entity, and a template, as JSON>'

and reads the answer on its last line. Every value in the ask is a name the manager has checked, and the whole ask is
one quoted argument (CLAUDE.md, Identity: no endpoint runs what it is handed).

A lookup takes a few seconds (rez resolves the environment, the pipeline asks ShotGrid). What it found is kept for
cache_seconds, so a form's menus and the publish that follows ask once; one that broke is never kept."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from . import dispatch
from . import template_finder as TF

log = logging.getLogger("comfyfarm.publish.template_lookup")

__all__ = ["TemplateLookup", "TOOL", "OFF"]

TOOL = Path(__file__).resolve().with_name("template_finder.py")
OFF = ("The farm doesn't ask the pipeline for published templates yet (publish.graph.dispatch_template.find.enabled "
       "is off in the manager's config.yaml).")
# A show, a sequence, a shot, an asset, a step, a variant: names. Anything else is refused before a shell starts.
PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
OUTPUT_KEPT = 1500                      # characters of a broken lookup's output in its answer
ENTITY = {"shot": ("project", "sequence", "shot"), "asset": ("project", "asset"), "sequence": ("project", "sequence")}


def _refused(why: str, **more) -> dict:
    return {"ok": False, "why": why, "seconds": 0.0, "cached": False, **more}


class TemplateLookup:
    """`find(where, template)` -> {"ok": True, "templates": [...], "range": {start, end} | None, "options": [...] |
    None, "unread": bool, "notes": [...]} or {"ok": False, "why": ...}, each with "seconds" and "cached"; a lookup
    that broke has "broken", and one that is switched off "off". `where`: a publish's context, {project, kind, and
    sequence + shot | asset | sequence}. `template`: {graph, step, variant}, whose options are then read too.
    `cfg`: publish.graph.dispatch_template.find. `run`: runs an argv (dispatch.run; tests)."""

    def __init__(self, cfg, run=dispatch.run, tool: Path = TOOL):
        self.cfg = cfg
        self._run = run
        self.tool = Path(tool)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict]] = {}
        self._slots = threading.BoundedSemaphore(max(1, int(cfg.workers)))

    def find(self, where: dict, template: dict | None = None, refresh: bool = False) -> dict:
        if not self.cfg.enabled:
            return _refused(OFF, off=True)
        kind = (where or {}).get("kind") or "shot"
        if kind not in ENTITY:
            return _refused(f"The farm lists the templates of a shot, an asset or a sequence, not of a {kind!r:.40}.")
        ask = {"kind": kind}
        for key in ENTITY[kind]:
            value = str((where or {}).get(key) or "")
            if not PLAIN.fullmatch(value):
                return _refused(f"The farm can't list templates without the {kind}'s {key}." if not value else
                                f"{value!r:.80} isn't a {key}'s name (letters, digits, '_', '.' and '-').")
            ask[key] = value
        if template:
            ask["template"] = {}
            for key in ("graph", "step", "variant"):
                value = str(template.get(key) or "")
                if not PLAIN.fullmatch(value):
                    return _refused(f"A template is named by its graph, step and variant: {value!r:.80} isn't a "
                                    f"{key}'s name.")
                ask["template"][key] = value
        key = json.dumps(ask, sort_keys=True)
        now = time.time()
        with self._lock:
            for k in [k for k, (at, _) in self._cache.items() if now - at >= self.cfg.cache_seconds]:
                del self._cache[k]
            kept = None if refresh else self._cache.get(key)
        if kept:
            return dict(kept[1], cached=True)
        began = time.time()
        try:
            argv = dispatch.command(self.cfg.shell, self.cfg.command, {"tool": self.tool, "ask": key,
                                                                       "show": ask["project"]},
                                    "publish.graph.dispatch_template.find.command")
        except (ValueError, IndexError) as e:
            return _refused(str(e), broken=True)
        with self._slots:
            code, output = self._run(argv, self.cfg.timeout)
        answer = self._answer(code, output)
        answer.update(seconds=round(time.time() - began, 2), cached=False)
        entity = " ".join(ask[k] for k in ENTITY[kind])
        if answer.get("broken"):
            log.warning("Template lookup broke for %s (exit %s): %s", entity, code, answer["why"])
        else:
            with self._lock:
                self._cache[key] = (time.time(), answer)
            log.info("Templates of %s: %s in %.1f s", entity,
                     len(answer["templates"]) if answer["ok"] else "refused", answer["seconds"])
        return answer

    @staticmethod
    def _answer(code: int, output: str) -> dict:
        """The finder's answer from its last MARK line; without one, the lookup broke, and why."""
        for line in reversed((output or "").splitlines()):
            if line.startswith(TF.MARK + " "):
                try:
                    answer = json.loads(line[len(TF.MARK) + 1:])
                except ValueError:
                    break
                if isinstance(answer, dict) and answer.get("ok") is True and isinstance(answer.get("templates"), list):
                    rng, options = answer.get("range"), answer.get("options")
                    return {"ok": True, "templates": [t for t in answer["templates"] if isinstance(t, dict)],
                            "range": rng if isinstance(rng, dict) else None,
                            "options": options if isinstance(options, list) else None,
                            "unread": bool(answer.get("unread")),
                            "notes": [str(n)[:500] for n in (answer.get("notes") or [])[:10]]}
                if isinstance(answer, dict) and answer.get("ok") is False and answer.get("why"):
                    return {"ok": False, "why": str(answer["why"])[:1000]}
                break
        lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
        tail = lines[-1] if lines else "no output"
        if code == 124:
            why = f"the farm's lookup of the published templates didn't finish in time ({tail})"
        elif code == 127:
            why = f"the farm's lookup of the published templates couldn't start ({tail})"
        else:
            why = f"the farm's lookup of the published templates broke (exit {code}): {tail}"
        return {"ok": False, "broken": True, "output": (output or "")[-OUTPUT_KEPT:],
                "why": why[:400] + ". Ask the farm's admins: publish.graph.dispatch_template.find in the manager's "
                                   "config.yaml."}
