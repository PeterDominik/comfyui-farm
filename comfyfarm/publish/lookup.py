"""A placeholder looked up by the manager (decision 0295): for a job from the Nuke panel or the dashboard, whose
inputs may name a publish rather than a path (`publish: project=drb3 sequence=306025 shot=306025_0430
type=precomp name=comp.primary.keyframe.main version=approved`).

The lookup is the farm's one resolver (comfyfarm/publish/resolver.py, decision 0292), the same the Houdini graph
runs. It needs the pipeline's packages, which live in the studio's rez environment, not in the farm's Python. So, as
publishing does with dispatchGraph, the manager runs it as a command in a clean login shell (publish.lookup.shell
and .command):

    source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh <show> &&
    /rdo/software/rez/.../rez env rdo_publish_pipeline --
        python <repo>/comfyfarm/publish/resolver.py --reference <it> --kind <what the input takes>
        --on "the input's placeholder" --no-flatten

and reads the answer on its last line. --no-flatten: the manager makes no USD of an Alembic (a request isn't the
place for minutes of usdcat): such a publish is refused unless a job from Houdini or an Automate made it already.

A lookup takes a few seconds (rez resolves the environment). What it found is kept for cache_seconds, so the form's
Reads line and the submit that follows ask once; a lookup that broke is never kept. A few run at once at most."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from . import dispatch
from . import resolver as R

log = logging.getLogger("comfyfarm.publish.lookup")

__all__ = ["Lookup", "TOOL", "kinds"]

TOOL = Path(__file__).resolve().with_name("resolver.py")
# A reference's values are names, numbers and ranges. The command gets them quoted all the same; anything else is
# refused before a shell starts (CLAUDE.md, Identity: no endpoint runs what it is handed).
PLAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
OUTPUT_KEPT = 1500                      # characters of a broken lookup's output in its answer


def kinds(schema: dict) -> dict:
    """What each input of a workflow takes, from its schema (as GET /api/v1/workflows lists it, and the Houdini
    graph reads it): {param: {takes}} for an image input, {param: {takes, accepts}} for a file."""
    out = {}
    for p in schema.get("params") or []:
        if p.get("file_takes"):
            out[p["name"]] = {"takes": p["file_takes"], "accepts": list(p.get("accepts") or [])}
        elif p.get("takes"):
            out[p["name"]] = {"takes": p["takes"]}
    return out


class Lookup:
    """`find(reference, kind)` -> {"ok": True, "source": {...}} or {"ok": False, "why": ...}, each with "seconds"
    and "cached". `cfg`: publish.lookup. `run`: runs an argv (dispatch.run; tests)."""

    def __init__(self, cfg, run=dispatch.run, tool: Path = TOOL):
        self.cfg = cfg
        self._run = run
        self.tool = Path(tool)
        self._lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._slots = threading.BoundedSemaphore(max(1, int(cfg.workers)))

    def find(self, reference: str, kind: dict | None = None, refresh: bool = False) -> dict:
        reference = " ".join((reference or "").split())
        try:
            ref = R.reference(reference)            # refused here, without the pipeline, when it can't be read
        except R.PublishError as e:
            return {"ok": False, "why": str(e), "seconds": 0.0, "cached": False}
        if ref["version"] == "job":
            return {"ok": False, "why": "version=job (From the job above) is the Houdini node's: here a placeholder "
                                        "takes Latest, Latest approved or a version number.",
                    "seconds": 0.0, "cached": False}
        odd = [w for w in reference[len(R.PUBLISH):].split() if not PLAIN.match(w.partition("=")[2])]
        if odd:
            return {"ok": False, "why": f"The placeholder has {odd[0]!r:.80}: its values are names, numbers and "
                                        f"ranges (letters, digits, '_', '.' and '-').", "seconds": 0.0, "cached": False}
        key = (reference, json.dumps(kind or {}, sort_keys=True))
        now = time.time()
        with self._lock:
            for k in [k for k, (at, _) in self._cache.items() if now - at >= self.cfg.cache_seconds]:
                del self._cache[k]
            kept = None if refresh else self._cache.get(key)
        if kept:
            return dict(kept[1], cached=True)
        values = {"tool": self.tool, "reference": reference, "kind": key[1], "on": self.cfg.on, "show": ref["project"]}
        began = time.time()
        try:
            argv = dispatch.command(self.cfg.shell, self.cfg.command, values, "publish.lookup.command")
        except ValueError as e:
            return {"ok": False, "why": str(e), "broken": True, "seconds": 0.0, "cached": False}
        with self._slots:
            code, output = self._run(argv, self.cfg.timeout)
        answer = self._answer(code, output)
        answer.update(seconds=round(time.time() - began, 2), cached=False)
        if answer.get("broken"):
            log.warning("Placeholder lookup broke for %s (exit %s): %s", reference, code, answer["why"])
        else:
            with self._lock:
                self._cache[key] = (time.time(), answer)
            log.info("Placeholder %s: %s in %.1f s", reference,
                     answer["source"]["frames"] if answer["ok"] else "refused", answer["seconds"])
        return answer

    @staticmethod
    def _answer(code: int, output: str) -> dict:
        """The resolver's answer from its last MARK line; without one, the lookup broke, and why."""
        for line in reversed((output or "").splitlines()):
            if line.startswith(R.MARK + " "):
                try:
                    answer = json.loads(line[len(R.MARK) + 1:])
                except ValueError:
                    break
                if isinstance(answer, dict) and (answer.get("ok") is True and isinstance(answer.get("source"), dict)
                                                 or answer.get("ok") is False and answer.get("why")):
                    return {k: answer[k] for k in ("ok", "source", "why") if k in answer}
                break
        lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
        tail = lines[-1] if lines else "no output"
        if code == 124:
            why = f"the farm's lookup of the placeholder didn't finish in time ({tail})"
        elif code == 127:
            why = f"the farm's lookup of the placeholder couldn't start ({tail})"
        else:
            why = f"the farm's lookup of the placeholder broke (exit {code}): {tail}"
        return {"ok": False, "why": why[:400] + ". Ask the farm's admins: publish.lookup in the manager's config.yaml.",
                "broken": True, "output": (output or "")[-OUTPUT_KEPT:]}
