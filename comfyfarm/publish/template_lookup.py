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
cache_seconds, so a form's menus and the publish that follows ask once; one that broke is never kept.

A form asks for one step's templates (`of`, decision 0333), a smaller question to the pipeline than all of an
entity's. The finder says in `timings` what its own seconds went on, and the log line of each lookup holds them
beside the whole wait: the rest is the shell and rez."""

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
    `of`: {graph, step[, variant]} in its place: only that step's templates of that graph, with "narrow" (how the
    pipeline was asked), "steps" (the graph's steps that have a template, when every template was read after all)
    and "options_of" (the template whose options the answer holds: the variant asked, else main, else the first).
    `cfg`: publish.graph.dispatch_template.find. `run`: runs an argv (dispatch.run; tests)."""

    def __init__(self, cfg, run=dispatch.run, tool: Path = TOOL):
        self.cfg = cfg
        self._run = run
        self.tool = Path(tool)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict]] = {}
        self._slots = threading.BoundedSemaphore(max(1, int(cfg.workers)))

    def find(self, where: dict, template: dict | None = None, refresh: bool = False,
             of: dict | None = None) -> dict:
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
        elif of:
            ask["of"] = {}
            for key in ("graph", "step", "variant"):
                value = str(of.get(key) or "")
                if not value and key == "variant":          # none asked for: the finder starts on main
                    continue
                if not PLAIN.fullmatch(value):
                    return _refused(f"A step's templates are asked by their graph and step: {value!r:.80} isn't a "
                                    f"{key}'s name.")
                ask["of"][key] = value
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
        if ask.get("of"):
            entity += f", {ask['of']['graph']} {ask['of']['step']}"
        if answer.get("broken"):
            log.warning("Template lookup broke for %s (exit %s): %s", entity, code, answer["why"])
        else:
            with self._lock:
                self._cache[key] = (time.time(), answer)
            log.info("Templates of %s: %s in %.1f s%s", entity,
                     len(answer["templates"]) if answer["ok"] else "refused", answer["seconds"],
                     self._spent(answer))
            if str(answer.get("narrow") or "narrow") not in ("narrow", "checked"):
                # The smaller question didn't work as thought: the answer is right, and no faster than before.
                log.warning("The pipeline didn't give %s's templates when asked by step and graph (%s): every "
                            "template was read instead.", entity, answer["narrow"])
        return answer

    @staticmethod
    def _spent(answer: dict) -> str:
        """What the finder's own seconds went on, for the log: the wait's other part is the shell and rez."""
        timings = answer.get("timings") or {}
        if not timings:
            return ""
        parts = ", ".join(f"{k} {timings[k]:.1f}" for k in ("load", "templates", "range", "options") if k in timings)
        asked = f"; asked {answer['narrow']}" if answer.get("narrow") else ""
        return f" (in the pipeline's Python {sum(timings.values()):.1f} s: {parts}{asked})"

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
                    out = {"ok": True, "templates": [t for t in answer["templates"] if isinstance(t, dict)],
                           "range": rng if isinstance(rng, dict) else None,
                           "options": options if isinstance(options, list) else None,
                           "unread": bool(answer.get("unread")),
                           "notes": [str(n)[:500] for n in (answer.get("notes") or [])[:10]]}
                    # One step's templates: how the pipeline was asked, and what else that answer holds.
                    if isinstance(answer.get("narrow"), str):
                        of = answer.get("options_of")
                        out["narrow"] = answer["narrow"][:300]
                        out["options_of"] = ({k: str(of.get(k) or "")[:64] for k in ("graph", "step", "variant")}
                                             if isinstance(of, dict) else None)
                        if isinstance(answer.get("steps"), list):
                            out["steps"] = [str(s)[:64] for s in answer["steps"][:200]]
                    timings = answer.get("timings")
                    if isinstance(timings, dict):
                        out["timings"] = {str(k)[:32]: round(float(v), 2) for k, v in list(timings.items())[:8]
                                          if isinstance(v, (int, float)) and not isinstance(v, bool)}
                    return out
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
