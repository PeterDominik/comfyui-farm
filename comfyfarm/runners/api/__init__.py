"""The API runner and its adapters (decisions 0055, 0056).

An API definition runs at an outside provider, on the farm's gateway: runner.py is the
runner (base.Runner), and each provider has an adapter here, named by its providers/<name>.yaml
(`adapter: fal` is fal.py, `adapter: griptape` griptape.py). The runner knows jobs, the run folder and the farm's files;
an adapter knows one provider's HTTP API and its keys, which it sends to that provider and
nowhere else.

An adapter module has

    NEEDS               the keys (providers/<name>.yaml's keys) it uses now
    check(wf)           what's wrong with a definition for this provider: the same on every
                        machine (`broken`, decision 0020)
    Adapter(keys, url, media_seconds, transport)
      problems()        why it can't send anything (no key, a URL it may not use)
      upload(path, content_type) -> url      an input, where the provider can read it
      body(api, values, urls) -> dict        what is sent: fixed, sent and uploaded fields
      submit(endpoint, body) -> request      {"id": ...} and what it needs to follow it
      status(request) -> {"state": queued | running | done | failed, "position", "error",
                          "error_type", "metrics"}
      result(request) -> dict                what the provider says it made
      outputs(result) -> [url]               the files it made, in order: images, or a video
      cancel(request) -> removed | requested | completed | unknown
      download(url, dest)
      close()

Everything that goes wrong is an ApiError, whose message is for the artist. Its `kind` says
what the runner may do: `refused` (the provider said no: never sent again), `transient`
(asking again is safe) or `unknown` (the job may have reached the provider: never sent
again, so it is never paid for twice)."""

from __future__ import annotations

ADAPTERS = ("fal", "griptape")
WRITES = ("frames", "movie", "file")    # what an API definition may write: images, a video, or a file (0073, 0221)


class ApiError(Exception):
    """A provider's answer, or no answer, said for the artist."""

    def __init__(self, message: str, kind: str = "refused"):
        super().__init__(message)
        self.kind = kind                # refused | transient | unknown


def writes_problems(wf) -> list[str]:
    """What's wrong with what an API definition writes, for every provider: frames (the images
    it makes, renamed to the shot's frames) or a movie (the video it makes, named after the
    job), one of them (decision 0073)."""
    # The head's writes: frames in its outputs, the generic kinds (decision 0036) in its writes.
    kinds = sorted({*(wf.writes or {}), *(["frames"] if getattr(wf, "frames_ext", None) else [])})
    other = [k for k in kinds if k not in WRITES]
    if other:
        return [f"writes.{other[0]}: an API definition writes frames (images), a movie (a video) or a file"]
    if len(kinds) > 1:
        return ["writes: an API definition writes frames, a movie or a file, one of them: what a model returns is "
                "one or the other"]
    return []


def module(name: str):
    """An adapter's module by its name in providers/ (None: no such adapter). Imported when
    asked, so the farm needs none of them until a gateway uses one."""
    if name not in ADAPTERS:
        return None
    from importlib import import_module
    return import_module(f"{__name__}.{name}")


__all__ = ["ADAPTERS", "WRITES", "ApiError", "module", "writes_problems"]
