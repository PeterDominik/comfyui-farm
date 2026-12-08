"""Geometry a job writes (decisions 0263, 0265): cameras, point clouds, meshes and caches, as
the named outputs of one kind.

    writes:
      geometry:
        camera: {role: camera, ext: usd, also: [nk]}
        cloud:  {role: points, ext: ply}
        mesh:   {role: mesh, ext: usd}
        sim:    {role: cache, ext: obj, per_frame: true, required: false}

Each output has a role, which says what it is to whoever loads it, and an extension. It is one
file, or with `per_frame` one file a frame. `also` lists files that go with it under the same
name (a Nuke script beside a camera's USD). An output is expected unless `required: false`.

The run writes each into the folder the job gives it, named <prefix>_<output>.<ext>, a
per-frame one <prefix>_<output>.<frame>.<ext> with the shot's own frame numbers. Beside any of
them it may leave <prefix>_<output>.json saying what the file holds: meters_per_unit, up_axis,
fps, first, last, points, faces, prims, bounds, note; a `warning` there is one the job gives (a scale
that is a guess). The farm names the files after the job (plate.geotest_v001.cloud.ply), checks
that each starts as its format does, reads what a PLY's or a text USD's own header says, and
keeps a record of each output for the job's details.

**From arrays** (decision 0269). An output that says `adapt: {from: arrays}` is written by the
farm: the run leaves <prefix>_<output>.npz, the farm's arrays in metres, Y up
(comfyfarm/adapters/geometry_out.py), and after the run the agent's adapter writes the output's
file from it in the studio's scene unit, in the `geo` runner environment. A machine without
that environment built can't take the job. An output without it is written by the run as
before. Points a process kept from a USD it was given go back to that file's prims, in its
space and unit (decision 0282).

**From a ComfyUI graph** (decision 0271). A process reads the folder and each output's path in
job.json. A graph's node is given them: runner.outputs.geometry names the node, its input for
the prefix and its input for the job's folder (path_input), where it writes
<prefix>_<output>.<ext or npz> itself; `scene_unit: {node, class, input}` there gives a node
the studio's scene unit, for what the graph writes in it beside the geometry (a depth)."""

from __future__ import annotations

import asyncio
import json
import os
import re

from .. import adapters
from ..fileio import outputs as O
from ..fileio import paths as P
from .base import EXT, Generic, PlanContext, RunContext, base_name

# What each role may be written as. USD is the farm's interchange format and a point cloud is
# PLY (decision 0263); the farm writes no Alembic and no .bgeo, which Houdini does at publish.
ROLES = {
    "camera": ("usd", "usda", "usdc"),
    "points": ("ply", "usd", "usda", "usdc"),
    "mesh": ("usd", "usda", "usdc", "obj", "ply", "glb"),
    "cache": ("usd", "usda", "usdc", "obj", "ply"),
}
ONE_FRAME = ("obj", "ply")              # formats that hold one frame: a cache of them is one file a frame
KEYS = ("role", "ext", "per_frame", "also", "required", "adapt")
# What the farm's adapter writes from a run's arrays (decision 0269), by role. A GLB is kept as
# a provider delivered it, never written; the one companion is a camera's Nuke script.
ADAPTED = {"camera": ("usd", "usda", "usdc"), "points": ("ply", "usd", "usda", "usdc"),
           "mesh": ("usd", "usda", "usdc", "obj", "ply"), "cache": ("usd", "usda", "usdc", "obj", "ply")}
ARRAYS = "npz"                          # what a run leaves for an adapted output: <prefix>_<output>.npz
NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
# How a file of each format starts. A .usd is either of USD's two forms; an OBJ is plain text.
MAGIC = {"usd": (b"PXR-USDC", b"#usda 1.0"), "usdc": (b"PXR-USDC",), "usda": (b"#usda 1.0",),
         "ply": (b"ply\n", b"ply\r\n"), "glb": (b"glTF",)}
# What a run may say of an output in its .json, and what each has to be.
META = {"meters_per_unit": (int, float), "up_axis": (str,), "fps": (int, float), "first": (int,), "last": (int,),
        "points": (int,), "faces": (int,), "prims": (int,), "bounds": (list,), "note": (str,), "warning": (str,)}
ROLE_TEXT = {"camera": "a camera", "points": "a point cloud", "mesh": "a mesh", "cache": "a cache"}


def _listed(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def file_name(base: str, name: str, o: dict, frame: int | None = None, ext: str | None = None) -> str:
    """An output's file as the farm names it: <base>.<output>.<ext>; a per-frame one's pattern
    <base>.<output>.%04d.<ext>, or with `frame` that frame's file."""
    number = "" if not o.get("per_frame") or ext else (".%04d" if frame is None else f".{frame:04d}")
    return f"{base}.{name}{number}.{ext or o['ext']}"


def probe(path: str, ext: str) -> dict:
    """What a file's own header says, where it can be read without a library: a PLY's point and
    face counts; a text USD's unit, up axis, frames and rate. A binary USD says nothing here."""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except OSError:
        return {}
    out: dict = {}
    if head.startswith(b"ply"):
        text = head.split(b"end_header", 1)[0].decode("ascii", "replace")
        for key, element in (("points", "vertex"), ("faces", "face")):
            m = re.search(rf"^element {element} (\d+)\s*$", text, re.M)
            if m:
                out[key] = int(m.group(1))
    elif head.startswith(b"#usda"):
        text = head.decode("utf-8", "replace")
        text = text[:text.index("\n)") if "\n)" in text else 4096]       # the layer's own metadata
        for key, field, cast in (("meters_per_unit", "metersPerUnit", float), ("fps", "framesPerSecond", float),
                                 ("first", "startTimeCode", lambda v: int(float(v))),
                                 ("last", "endTimeCode", lambda v: int(float(v)))):
            m = re.search(rf"^\s*{field}\s*=\s*(-?[0-9.eE+-]+)\s*$", text, re.M)
            if m:
                try:
                    out[key] = cast(m.group(1))
                except ValueError:
                    pass
        m = re.search(r'^\s*upAxis\s*=\s*"([XYZ])"\s*$', text, re.M)
        if m:
            out["up_axis"] = m.group(1)
    return out


def _said(raw) -> dict:
    """A run's .json about an output, keeping what the farm knows the meaning of."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, kinds in META.items():
        v = raw.get(key)
        if v is None or isinstance(v, bool) or not isinstance(v, kinds):
            continue
        if key == "up_axis" and v not in ("X", "Y", "Z"):
            continue
        if key == "bounds" and not (len(v) == 2 and all(isinstance(c, list) and len(c) == 3 and all(
                isinstance(x, (int, float)) and not isinstance(x, bool) for x in c) for c in v)):
            continue
        out[key] = v[:300] if isinstance(v, str) else v
    return out


class Geometry(Generic):
    kind = "geometry"
    runners = ("process", "comfyui")    # which runners' definitions may write it, for now
    in_folder = True                    # a graph's node writes into the job's folder (path_input), as a process does
    wiring = ("scene_unit",)            # what of the job a graph's node may be given beside the prefix and folder

    # ------------------------------------------------ the head
    def head(self, section) -> dict:
        """writes.geometry as the definition says it: {output: {role, ext, per_frame, also,
        required}}, each filled in (ValueError: what is wrong with it)."""
        example = "{camera: {role: camera, ext: usd}, cloud: {role: points, ext: ply}}"
        if not isinstance(section, dict) or not section:
            raise ValueError(f"writes.geometry: needs its outputs by name, e.g. {example}")
        out = {}
        for name, o in section.items():
            where = f"writes.geometry.{name}"
            if not (isinstance(name, str) and NAME.match(name)):
                raise ValueError(f"{where}: an output's name is lower case letters, digits and _, starting with a "
                                 f"letter (it goes into the file names), e.g. camera")
            if not isinstance(o, dict):
                raise ValueError(f"{where}: needs to be a section, e.g. {{role: camera, ext: usd}}")
            for k in o:
                if k not in KEYS:
                    raise ValueError(f"{where}: unknown key {k} (it takes {', '.join(KEYS)})")
            role, ext = o.get("role"), o.get("ext")
            if role not in ROLES:
                raise ValueError(f"{where}.role: what it is, one of {', '.join(ROLES)}")
            if ext not in ROLES[role]:
                raise ValueError(f"{where}.ext: {ROLE_TEXT[role]} is written as {_listed(ROLES[role])}, not "
                                 f"{ext!r}" + (": the farm writes no Alembic or .bgeo, Houdini does when it publishes"
                                               if ext in ("abc", "bgeo") else ""))
            per_frame, required, also = o.get("per_frame", False), o.get("required", True), o.get("also") or []
            if not isinstance(per_frame, bool) or not isinstance(required, bool):
                raise ValueError(f"{where}: per_frame and required are true or false")
            if per_frame and role == "camera":
                raise ValueError(f"{where}: a camera is one file that holds its frames, not per_frame")
            if role == "cache" and ext in ONE_FRAME and not per_frame:
                raise ValueError(f"{where}: an {ext} holds one frame, so a cache of them is per_frame: true")
            if not (isinstance(also, list) and all(isinstance(a, str) and EXT.match(a) for a in also)) \
                    or len(set(also)) != len(also):
                raise ValueError(f"{where}.also: the extensions of the files that go with it, e.g. also: [nk]")
            if ext in also:
                raise ValueError(f"{where}.also: {ext} is the output itself")
            if "json" in also:
                raise ValueError(f"{where}.also: json is taken, by what the run says of the output")
            if also and per_frame:
                raise ValueError(f"{where}.also: is for an output of one file, not a per_frame one")
            out[name] = {"role": role, "ext": ext, "per_frame": per_frame, "also": list(also), "required": required}
            if "adapt" in o:
                out[name]["adapt"] = self._adapt_head(where, o["adapt"], role, ext, per_frame, also)
        return out

    @staticmethod
    def _adapt_head(where: str, adapt, role: str, ext: str, per_frame: bool, also: list) -> dict:
        """`adapt: {from: arrays}`: the farm writes the output from the arrays the run leaves."""
        if adapt != {"from": "arrays"}:
            raise ValueError(f"{where}.adapt: says what the farm writes the output from, and it knows "
                             f"{{from: arrays}}")
        if ext not in ADAPTED[role]:
            raise ValueError(f"{where}.adapt: the farm writes {ROLE_TEXT[role]} from arrays as "
                             f"{_listed(ADAPTED[role])}, not {ext}")
        if per_frame and role != "cache":
            raise ValueError(f"{where}.adapt: from arrays, {ROLE_TEXT[role]} is one frame: one file a frame is a "
                             f"cache's (role: cache)")
        if per_frame and ext not in ONE_FRAME:
            raise ValueError(f"{where}.adapt: from arrays, a USD holds a cache's frames in one file: per_frame is "
                             f"for a cache of {_listed(ONE_FRAME)}")
        if ARRAYS in also:
            raise ValueError(f"{where}.also: {ARRAYS} is what the run leaves for it, and the farm removes it")
        wrong = [a for a in also if (role, a) != ("camera", "nk")]
        if wrong:
            raise ValueError(f"{where}.also: from arrays the farm writes a camera's nk beside it and nothing else, "
                             f"not {wrong[0]}")
        return {"from": "arrays"}

    def environments(self, wf) -> list[str]:
        """The runner environments its outputs are written in besides the runner's own: the
        adapters', when an output is written from arrays. A machine needs it built."""
        outputs = (getattr(wf, "writes", None) or {}).get(self.kind) or {}
        return [adapters.ENVIRONMENT] if any(isinstance(o, dict) and o.get("adapt") for o in outputs.values()) else []

    # ------------------------------------------------ the manager's half
    def plan(self, plan: dict, ctx: PlanContext) -> dict:
        pc, wf = ctx.cfg.paths, plan["wf"]
        outputs = wf.writes[self.kind]
        chose = not plan.get("out_dir")
        if chose:
            self._folder(plan, ctx, None)       # it writes no frames: these choose the folder
        tokens = plan.get("name_tokens") or {"source": plan["source"], "show": plan["show"], "seq": plan["seq_name"],
                                             "shot": plan["shot"], "tag": wf.tag, "version": plan["version"]}
        base = base_name(pc.frame_name, dict(tokens, ext=""))
        named = {name: {**o, "name": file_name(base, name, o)} for name, o in outputs.items()}
        if chose:
            plan.update(first_file=next(iter(named.values()))["name"], last_file=None,
                        what=", ".join(ROLE_TEXT[o["role"]] for o in outputs.values()))
        # The frame a per-frame output starts at when the run has nothing better: the frames', else
        # the main file input's, else the studio's first frame.
        first = plan.get("first_frame")
        if first is None:
            main = (plan.get("files") or {}).get(getattr(getattr(wf, "file_port", None), "name", None))
            first = main.first if main is not None and main.first is not None else \
                ctx.cfg.convert.movie.default_start
        unit = getattr(getattr(ctx.cfg, "geometry", None), "scene_unit", None)
        plan.setdefault("writes", {})[self.kind] = {
            "dir": plan["out_dir"], "prefix": f"_comfyfarm_{ctx.job_id[:8]}_{self.kind}", "ext": None, "base": base,
            "first_frame": first, "scene_unit": unit, "outputs": named}
        return plan

    def request(self, plan: dict) -> dict:
        """What the runner is told: the folder, the prefix, and for each output the file to write
        (`path`; a per-frame one's with %04d for the frame)."""
        w = plan["writes"][self.kind]
        outputs = {}
        for name, o in w["outputs"].items():
            number = ".%04d" if o["per_frame"] else ""
            outputs[name] = {"role": o["role"], "ext": o["ext"], "per_frame": o["per_frame"], "also": o["also"],
                             "required": o["required"],
                             "path": f"{w['dir']}/{w['prefix']}_{name}{number}.{o['ext']}"}
            if o.get("adapt"):          # the run leaves its arrays, and the farm writes the file from them
                outputs[name].update(adapt=o["adapt"], path=f"{w['dir']}/{w['prefix']}_{name}.{ARRAYS}")
        return {"writes": {self.kind: {"dir": w["dir"], "prefix": w["prefix"], "ext": None,
                                       "first_frame": w["first_frame"], "scene_unit": w["scene_unit"],
                                       "outputs": outputs}}}

    def summary(self, plan: dict) -> dict:
        w = plan["writes"][self.kind]
        return {"artifacts": [{"kind": o["role"], "name": o["name"]} for o in w["outputs"].values()]}

    # ------------------------------------------------ the agent's half
    async def collect(self, ctx: RunContext) -> tuple[dict, list[str]]:
        w = ctx.info["writes"][self.kind]
        mappings = ctx.cfg.paths.mappings
        spec = {"dir": w["dir"], "prefix": w["prefix"], "ext": None}
        entries = ctx.runner.files(ctx.run, ctx.result, self.kind, spec)
        # The outputs the farm writes from arrays (decision 0269): written now, under the names
        # the run would have used, so what follows treats them as it treats the run's own.
        adapter = await self._adapt(ctx, w, entries)
        if adapter:
            entries = ctx.runner.files(ctx.run, ctx.result, self.kind, spec)
        found = {_name(e): e for e in entries}
        records, warnings = [], []
        for name, o in w["outputs"].items():
            stem, ext = f"{w['prefix']}_{name}", o["ext"]
            if o["per_frame"]:
                numbered = re.compile(rf"^{re.escape(stem)}\.(-?\d+)\.{re.escape(ext)}$", re.I)
                got = {int(m.group(1)): n for n in list(found) for m in [numbered.match(n)] if m}
            else:
                got = {None: n for n in list(found) if n.lower() == f"{stem}.{ext}".lower()}
            side = next((n for n in found if n.lower() == f"{stem}.json"), None)
            with_it = {a: next((n for n in found if n.lower() == f"{stem}.{a}".lower()), None) for a in o["also"]}
            if not got:
                if o["required"]:
                    wanted = f"{stem}.<frame>.{ext}" if o["per_frame"] else f"{stem}.{ext}"
                    raise RuntimeError(f"the run wrote no {name} ({wanted} in {w['dir']}), though its definition "
                                       f"says it writes one")
                continue                        # an optional one: what was left of it is said below
            files = []
            for number in sorted(got, key=lambda n: (n is None, n)):
                dest = os.path.join(w["dir"], file_name(w["base"], name, o, frame=number))
                await ctx.runner.fetch(found.pop(got[number]), dest)
                O.readable(dest)
                files.append(P.normalize(dest))
            sizes = await asyncio.to_thread(lambda: [_size(f) for f in files])
            empty = [os.path.basename(f) for f, s in zip(files, sizes) if not s]
            if empty:
                raise RuntimeError(f"the run's {name} is empty ({empty[0]}"
                                   + (f" and {len(empty) - 1} more" if len(empty) > 1 else "") + ")")
            size = sum(sizes)
            await asyncio.to_thread(_starts_right, files[0], ext, name)
            said: dict = {}
            if side:
                part = os.path.join(w["dir"], file_name(w["base"], name, o, ext="json") + ".part")
                await ctx.runner.fetch(found.pop(side), part)
                try:
                    said = _said(await asyncio.to_thread(_read_json, part))
                except (OSError, ValueError) as e:
                    warnings.append(f"What the run said of its {name} ({side}) can't be read: {e}")
                finally:
                    await asyncio.to_thread(_remove, part)
            if said.get("warning"):             # the run's own warning about it: the job's, not the record's
                warnings.append(said.pop("warning"))
            beside = []
            for a, n in with_it.items():
                if n is None:
                    warnings.append(f"The run wrote its {name} with no .{a} file beside it, which its definition "
                                    f"says goes with it.")
                    continue
                dest = os.path.join(w["dir"], file_name(w["base"], name, o, ext=a))
                await ctx.runner.fetch(found.pop(n), dest)
                O.readable(dest)
                beside.append(P.normalize(dest))
            # The file's own header wins over what the run said of it: it is what a DCC reads.
            meta = {**said, **await asyncio.to_thread(probe, files[0], ext)}
            numbers = sorted(n for n in got if n is not None)
            shown = P.normalize(os.path.join(w["dir"], file_name(w["base"], name, o))) if o["per_frame"] else files[0]
            record = {"name": name, "role": o["role"], "ext": ext, "file": shown,
                      "file_posix": P.to_posix(shown, mappings), "count": len(files), "bytes": size, **meta}
            if numbers:
                record.update(frames=P.frames_text(numbers), first=numbers[0], last=numbers[-1])
            if beside:
                record.update(also=beside, also_posix=[P.to_posix(f, mappings) for f in beside])
            unit, scene = meta.get("meters_per_unit"), w.get("scene_unit")
            if unit and scene and abs(unit - scene) > 1e-9 * max(unit, scene):
                warnings.append(f"The {name} is written with 1 unit = {unit:g} m, and the studio's scene unit is "
                                f"{scene:g} m: scale it by {unit / scene:g} when you load it.")
            records.append(record)
        if found:
            left = sorted(found)
            warnings.append(f"The run wrote {len(left)} file(s) its definition doesn't name ({', '.join(left[:5])}"
                            + (", …" if len(left) > 5 else "") + f"). They are left in {w['dir']}.")
        if not records:
            raise RuntimeError(f"the run wrote no geometry ({w['prefix']}_* in {w['dir']}), though its definition "
                               f"says it writes some")
        files = [r["file"] for r in records]
        return {self.kind: {"files": files, "files_posix": [r["file_posix"] for r in records],
                            "outputs": records, **({"adapter": adapter} if adapter else {})}}, warnings

    async def _adapt(self, ctx: RunContext, w: dict, entries: list) -> dict | None:
        """Each output its definition says the farm writes from arrays: the run's .npz turned
        into the output's file, in the studio's unit, by the adapter in its own environment
        (comfyfarm/adapters). Returns which build wrote them (None: no output is adapted, or
        the run left none of them)."""
        found = {_name(e): e for e in entries}
        asked = []
        for name, o in w["outputs"].items():
            if not o.get("adapt"):
                continue
            stem = f"{w['prefix']}_{name}"
            arrays = next((n for n in found if n.lower() == f"{stem}.{ARRAYS}"), None)
            if arrays is None:
                if o["required"]:
                    raise RuntimeError(f"the run left no arrays for its {name} ({stem}.{ARRAYS} in {w['dir']}), "
                                       f"though its definition says the farm writes it from them")
                continue
            local = os.path.join(w["dir"], arrays)
            entry = found[arrays]
            if not (isinstance(entry, (str, os.PathLike)) and os.path.abspath(entry) == os.path.abspath(local)):
                await ctx.runner.fetch(entry, local)
            number = ".%04d" if o["per_frame"] else ""
            asked.append({"name": name, "role": o["role"], "ext": o["ext"], "per_frame": o["per_frame"],
                          "arrays": local, "path": os.path.join(w["dir"], f"{stem}{number}.{o['ext']}"),
                          "sidecar": os.path.join(w["dir"], f"{stem}.json"),
                          "also": {a: os.path.join(w["dir"], f"{stem}.{a}") for a in o["also"]}})
        if not asked:
            return None
        if ctx.report:
            await ctx.report("writing the geometry files")
        envs = ctx.cfg.resolve(ctx.cfg.envs.dir)
        request = {"scene_unit": w.get("scene_unit"), "first_frame": w.get("first_frame"), "outputs": asked}
        try:
            result = await asyncio.to_thread(adapters.run, adapters.GEOMETRY_OUT, request, envs, ctx.cfg.name)
        except adapters.AdapterError as e:
            raise RuntimeError(f"the farm couldn't write the run's geometry from its arrays: {e}") from None
        finally:
            # The arrays were the way there, not an output: gone whether or not they could be
            # written, since a cache's are large and the folder is the show's.
            for a in asked:
                await asyncio.to_thread(_remove, a["arrays"])
        for a in asked:
            said = (result.get("outputs") or {}).get(a["name"]) or {}
            if said.get("error") or not said.get("wrote"):
                raise RuntimeError(f"the farm couldn't write the run's {a['name']} from its arrays: "
                                   f"{said.get('error') or 'the adapter said nothing of it'}")
        return adapters.about(envs)

    def written(self, info: dict, outputs: dict) -> list[str]:
        """Every file of it: a per-frame output's frames one by one, and what goes with each."""
        out = []
        for r in (outputs.get(self.kind) or {}).get("outputs") or []:
            if r.get("frames"):
                out += [P.frame_file(r["file"], n) for n in P.parse_frames(r["frames"])]
            else:
                out.append(r["file"])
            out += r.get("also") or []
        return out


def _name(entry) -> str:
    """A file a runner listed, by name: a path (a process's), or ComfyUI's entry for one."""
    return os.path.basename(entry) if isinstance(entry, (str, os.PathLike)) else str(entry.get("filename") or "")


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _read_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _starts_right(path: str, ext: str, name: str) -> None:
    """A file that doesn't start as its format does fails the job: a DCC would refuse it later,
    with less to go on."""
    starts = MAGIC.get(ext.lower())
    if not starts:
        return
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError as e:
        raise RuntimeError(f"the run's {name} ({os.path.basename(path)}) can't be read: {e.strerror or e}") from None
    if not head.startswith(starts):
        raise RuntimeError(f"the run's {name} ({os.path.basename(path)}) doesn't start as a .{ext} file does: it "
                           f"starts {head[:8]!r}")


HANDLER = Geometry()
