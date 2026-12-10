"""The farm's geometry adapter, inputs (decision 0273): a file a job was given, read into the
farm's arrays for the process that runs it.

The process runner runs it before a run, in the `geo` runner environment (environments/geo):

    python -I geometry_in.py <request.json>

It is a script and not part of the farm's package, as geometry_out.py is: the standard
library, numpy, usd-core and trimesh only, and nothing of the farm. The farm's half, which
writes the request and reads the result, is comfyfarm/adapters/__init__.py.

**What it reads**, by what the input takes:

  geometry   one USD (.usd, .usda, .usdc), OBJ, PLY or GLB: one frame of it
  cache      one USD with its points keyed on frames, or a file a frame (USD, OBJ or PLY)
  camera     one USD with one camera

**What it leaves.** The farm's arrays (geometry_out.py says them), one NumPy .npz an input,
always in metres, Y up and right-handed, whatever the file's unit and up axis:

  geometry and cache
    points      (points, 3), or (frames, points, 3) for a cache: where each point is in the world,
                every mesh of the file together, each under its own transforms
    faces       (faces, 3) or (faces, 4) when every face has as many points, else a flat list
                with `face_counts`; counter-clockwise seen from outside. None: a point cloud
    triangles   (triangles, 3): the same faces cut into triangles, for a process that wants those
    colors      (points, 3), 0 to 1, when every point of the file has one
    pintoanimation  (points,): how pinned each point is, as Vellum names it (1 pinned, 0 free),
                when a USD's mesh says it (a `pintoanimation` primvar, decision 0284); a mesh
                of the file that says none gives 0s
    frames      (frames,): a cache's frame numbers
    fps         a number, when the file says one

  and where the points came from, when they are one USD's (decision 0282)
    prims       (prims,) text: the path of each mesh (or point cloud) they came from, in order
    prim_points (prims,): how many of the points are each one's, in the same order
    prims_from  the USD's path; prims_unit, prims_up: the unit and up axis it was read in.
                A process that keeps its points in order hands these back with its own, and
                the farm writes its result to the same prims, in that file's space

  a camera
    camera_to_world   (frames, 4, 4), looking down its -Z with +Y up
    focal_px, width, height   its lens as the focal length in pixels of an image that size. A
                      USD's camera says no image size, so the image is 1920 wide at the
                      filmback's shape: only focal_px / width, the field of view, is the camera's
    focal_length, horizontal_aperture, vertical_aperture   as the file says them (millimetres)
    frames, fps       as above; no frames: the camera doesn't move and the file says no range

**Units and up.** A USD says its own: metersPerUnit and upAxis. One that says no unit, and an
OBJ or a PLY, which can't, are taken in the studio's scene unit (request.scene_unit metres a
unit; 1 when the studio has set none) with Y up. A GLB is metres with Y up, as glTF says. With
request.usd_unit "studio" (decision 0279) every USD is read in the studio's unit, whatever it
says: its up axis is still its own.

Normals and UVs are not read: a process that needs them reads the file, whose path it still has.

The request: {scene_unit, usd_unit, max_gb, result, inputs: [{name, takes, files: [...], numbers:
[...] or None, first, last, arrays}]}. `numbers` are a per-frame cache's frames, one a file; `first` and
`last` the frames the artist gave after one file. The result: {inputs: {name: {read: {...}} or
{error: "..."}}}: `read` is what the arrays hold, for the job's record, and its `notes` what the
artist should know of how it was read."""

from __future__ import annotations

import json
import os
import sys

import numpy as np

USD = ("usd", "usda", "usdc")
READS = {"geometry": USD + ("obj", "ply", "glb"), "cache": USD + ("obj", "ply"), "camera": USD}
WIDTH = 1920.0                          # the image a USD camera's lens is said for: it names none
Z_UP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])     # a Z-up world's (x, y, z) as Y-up's
GB = 2 ** 30
PINS = "pintoanimation"                 # Vellum's point attribute for a pinned point, as a USD primvar (0284)


class AdaptError(ValueError):
    """What is wrong with an input's file, said for the artist who gave it."""


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower().lstrip(".")


def _name(path: str) -> str:
    return os.path.basename(path)


def _unit_text(unit: float) -> str:
    return f"1 unit = {unit:g} m"


class Read:
    """One frame of geometry as a file has it: points in the file's own unit and up axis
    turned to metres and Y up by `settle`."""

    def __init__(self, points, counts=None, indices=None, colors=None, prims=None, pins=None):
        self.points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        self.prims = prims                      # [(a USD prim's path, how many of the points are its)]
        self.pins = pins                        # (points,) float32: each point's pintoanimation, or None
        self.notes: list[str] = []
        self.counts = self.indices = None
        if counts is not None and len(counts):
            counts = np.asarray(counts, dtype=np.int32).reshape(-1)
            indices = np.asarray(indices, dtype=np.int32).reshape(-1)
            real = counts >= 3                  # a face of 1 or 2 points is no face: left out
            if not real.all():
                counts, indices = counts[real], indices[np.repeat(real, counts)]
            if len(counts):
                self.counts, self.indices = counts, indices
        self.colors = colors


class Source:
    """What a file said of itself, and what was taken where it said nothing."""

    def __init__(self, unit: float, unit_from: str, up: str, fps: float | None = None, prims: int = 1,
                 said: float | None = None):
        self.unit, self.unit_from, self.up, self.fps, self.prims = unit, unit_from, up, fps, prims
        self.said = said                        # the unit the file says, where the studio's was taken instead
        self.frame: float | None = None         # the frame one frame of a moving file was read at
        self.notes: list[str] = []              # what the artist should know of how it was read


def settle(points: np.ndarray, source: Source) -> np.ndarray:
    """Points in the file's unit and up axis as metres, Y up."""
    p = points * source.unit
    return p @ Z_UP.T if source.up == "Z" else p


# ---------------------------------------------------------------- OBJ, PLY, GLB
def read_obj(path: str) -> Read:
    """An OBJ's points and faces as they are: a face keeps its points, however many, and
    point 1 of the file is point 0 of the arrays. Texture and normal indices are dropped; a
    negative index counts back from the last point read. Colours after a point's x y z are kept."""
    points, colors, counts, indices = [], [], [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for number, line in enumerate(f, 1):
                if line.startswith("v "):
                    parts = line.split()
                    try:
                        points.append((float(parts[1]), float(parts[2]), float(parts[3])))
                        if len(parts) >= 7:
                            colors.append((float(parts[4]), float(parts[5]), float(parts[6])))
                    except (ValueError, IndexError):
                        raise AdaptError(f"{_name(path)}, line {number}: `{line.strip()[:60]}` isn't a point "
                                         f"(v x y z)") from None
                elif line.startswith("f "):
                    corners = line.split()[1:]
                    try:
                        face = [int(c.split("/")[0]) for c in corners]
                    except ValueError:
                        raise AdaptError(f"{_name(path)}, line {number}: `{line.strip()[:60]}` isn't a face "
                                         f"(f 1 2 3)") from None
                    face = [i - 1 if i > 0 else len(points) + i for i in face]
                    if len(face) < 3 or min(face) < 0 or max(face) >= len(points):
                        raise AdaptError(f"{_name(path)}, line {number}: `{line.strip()[:60]}` names a point the "
                                         f"file hasn't given yet, or fewer than 3")
                    counts.append(len(face))
                    indices.extend(face)
    except OSError as e:
        raise AdaptError(f"{_name(path)} can't be read ({e.strerror or e})") from None
    if not points:
        raise AdaptError(f"{_name(path)} has no points (no `v x y z` lines): is it an OBJ?")
    rgb = np.clip(np.array(colors, dtype=np.float32), 0.0, 1.0) if len(colors) == len(points) else None
    return Read(points, counts, indices, rgb)


def read_trimesh(path: str) -> Read:
    """A PLY or a GLB, read by trimesh as it is (nothing merged or reordered). A GLB's meshes
    come together, each under its own transforms; faces of more than 3 points come as triangles."""
    import trimesh
    try:
        loaded = trimesh.load(path, process=False)
    except Exception as e:  # noqa: BLE001  (whatever the file makes trimesh say)
        raise AdaptError(f"{_name(path)} can't be read as a .{_ext(path)} file ({type(e).__name__}: "
                         f"{str(e)[:200]})") from None
    if isinstance(loaded, trimesh.Scene):
        if not loaded.geometry:
            raise AdaptError(f"{_name(path)} holds no geometry")
        try:
            loaded = loaded.to_mesh()
        except Exception as e:  # noqa: BLE001
            raise AdaptError(f"{_name(path)} holds no mesh the farm can read ({type(e).__name__})") from None
    points = np.asarray(getattr(loaded, "vertices", ()), dtype=np.float64).reshape(-1, 3)
    if not len(points):
        raise AdaptError(f"{_name(path)} holds no points")
    faces = np.asarray(getattr(loaded, "faces", ()), dtype=np.int64).reshape(-1, 3)
    colors = None
    if len(faces):
        visual = getattr(loaded, "visual", None)
        if getattr(visual, "kind", None) == "vertex":
            colors = np.asarray(visual.vertex_colors)
    else:
        colors = getattr(loaded, "colors", None)
        colors = None if colors is None else np.asarray(colors)
    if colors is not None and colors.ndim == 2 and len(colors) == len(points) and colors.shape[1] >= 3:
        colors = (colors[:, :3].astype(np.float32) / (255.0 if colors.dtype.kind in "iu" else 1.0)).clip(0.0, 1.0)
    else:
        colors = None
    return Read(points, np.full(len(faces), 3) if len(faces) else None, faces.reshape(-1), colors)


# ---------------------------------------------------------------- USD
def open_stage(path: str):
    from pxr import Usd
    try:
        stage = Usd.Stage.Open(path)
    except Exception as e:  # noqa: BLE001  (pxr raises its own Tf.ErrorException)
        said = str(e).strip().splitlines()
        raise AdaptError(f"{_name(path)} can't be opened as USD" + (f" ({said[-1][:200]})" if said else "")) from None
    if stage is None:
        raise AdaptError(f"{_name(path)} can't be opened as USD")
    return stage


def stage_source(stage, scene_unit: float | None, studio_unit: bool = False) -> Source:
    """The unit and up axis a stage says, and the studio's unit where it says none. With
    studio_unit the studio's unit is taken whatever the stage says (decision 0279): a studio
    whose USDs say a unit its scenes don't use (Houdini's USD ROP says 1 m a unit)."""
    from pxr import UsdGeom
    said = None
    if stage.HasAuthoredMetadata(UsdGeom.Tokens.metersPerUnit):
        said = float(UsdGeom.GetStageMetersPerUnit(stage))
    if said is not None and not (studio_unit and scene_unit):
        unit, unit_from, said = said, "file", None
    else:
        unit, unit_from = float(scene_unit or 1.0), "studio" if scene_unit else "none"
    if not unit > 0:
        raise AdaptError(f"it says 1 unit = {unit:g} m (metersPerUnit), which no scene has")
    up = str(UsdGeom.GetStageUpAxis(stage)) if stage.HasAuthoredMetadata(UsdGeom.Tokens.upAxis) else "Y"
    fps = float(stage.GetTimeCodesPerSecond()) if stage.HasAuthoredMetadata("timeCodesPerSecond") else None
    return Source(unit, unit_from, up, fps, said=said)


def _seen(stage, kind):
    """The stage's prims of a kind that a render would show: not hidden, a guide or a proxy.
    Instances are gone into, since their geometry is the scene's too."""
    from pxr import Usd, UsdGeom
    for prim in stage.Traverse(Usd.TraverseInstanceProxies(Usd.PrimDefaultPredicate)):
        if not prim.IsA(kind):
            continue
        seen = UsdGeom.Imageable(prim)
        if seen.ComputePurpose() in (UsdGeom.Tokens.guide, UsdGeom.Tokens.proxy):
            continue
        if seen.ComputeVisibility() == UsdGeom.Tokens.invisible:
            continue
        yield prim


def _reversed(counts: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Each face's points the other way round, the faces in their order."""
    starts = np.cumsum(counts) - counts
    face = np.repeat(np.arange(len(counts)), counts)
    at = np.arange(len(indices))
    return indices[starts[face] + (starts[face] + counts[face] - 1 - at)]


def _colors(prim, count: int, time):
    """A colour a point (displayColor), or None when the prim says them another way."""
    from pxr import UsdGeom
    primvar = UsdGeom.PrimvarsAPI(prim).GetPrimvar("displayColor")
    value = primvar.ComputeFlattened(time) if primvar and primvar.HasValue() else None
    if value is None or not len(value):
        return None
    rgb = np.array(value, dtype=np.float32).reshape(-1, 3)
    if len(rgb) == 1:
        return np.repeat(rgb, count, axis=0)
    return rgb if len(rgb) == count and primvar.GetInterpolation() in ("vertex", "varying") else None


def _pins(prim, count: int, time) -> tuple[np.ndarray | None, str | None]:
    """How pinned each point is (a `pintoanimation` primvar, as Vellum names the point
    attribute), or None when the prim says nothing of it. A value for the whole mesh is every
    point's. One said per face is no point's: left out, with a note that says so."""
    from pxr import UsdGeom
    primvar = UsdGeom.PrimvarsAPI(prim).GetPrimvar(PINS)
    value = primvar.ComputeFlattened(time) if primvar and primvar.HasValue() else None
    if value is None or not len(value):
        return None, None
    try:
        pins = np.array(value, dtype=np.float32).reshape(-1)
    except (TypeError, ValueError):
        return None, f"{prim.GetPath()}'s {PINS} isn't a number, so none of its points is pinned"
    if primvar.GetInterpolation() == UsdGeom.Tokens.constant and len(pins) == 1:
        return np.repeat(pins, count), None
    if len(pins) == count and primvar.GetInterpolation() in (UsdGeom.Tokens.vertex, UsdGeom.Tokens.varying):
        return pins, None
    given = {UsdGeom.Tokens.uniform: "a face", UsdGeom.Tokens.faceVarying: "a face corner (a vertex attribute in "
             "Houdini)"}.get(primvar.GetInterpolation(), f"as {len(pins)} values for {count} points")
    return None, (f"{prim.GetPath()}'s {PINS} is given {given}, not a point, so none of its points is pinned: make "
                  f"it a point attribute")


# USD's shapes given by their size alone: no points, no faces (Houdini's Cone, Sphere, Cube LOPs write them).
SIZED = ("Cube", "Sphere", "Cone", "Cylinder", "Capsule", "Plane", "Cylinder_1", "Capsule_1")


def refusal(stage, name: str) -> str:
    """Why a stage has nothing the farm reads, said with what it does hold and what to do: a
    Cone from Solaris is a shape with no points, curves are curves, a mesh may be hidden."""
    from pxr import Usd, UsdGeom
    said = f"{name} holds no mesh and no points the farm reads (a USD's Mesh and Points prims)"
    held: dict[str, list[str]] = {}
    left_out = 0
    for prim in stage.Traverse(Usd.TraverseInstanceProxies(Usd.PrimDefaultPredicate)):
        if not prim.IsA(UsdGeom.Gprim):
            continue
        if prim.IsA(UsdGeom.Mesh) or prim.IsA(UsdGeom.Points):
            left_out += 1               # _seen() left it out: hidden, a guide or a proxy
            continue
        held.setdefault(prim.GetTypeName().replace("_1", ""), []).append(str(prim.GetPath()))
    if not held:
        if left_out:
            return (f"{said}: its meshes are hidden, guides or proxies, which the farm leaves out as a render does. "
                    f"Make the geometry visible, with its purpose default or render")
        return f"{said}: it holds no geometry at all"
    parts = []
    for kind, paths in held.items():
        curves = kind.endswith("Curves")
        if len(paths) == 1:
            what = "curves" if curves else "a volume" if kind == "Volume" else f"a {kind}"
            parts.append(f"{what} ({paths[0]})")
        else:
            what = "curves" if curves else "volumes" if kind == "Volume" else f"{kind} prims"
            parts.append(f"{len(paths)} {what} ({paths[0]} and {len(paths) - 1} more)")
    text = f"{said}: it holds " + (parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1])
    sized = [k for k in held if k in SIZED]
    if sized:
        text += (f". A {' or a '.join(sized)} is a shape USD gives by its size alone, with no points or faces (what "
                 f"Solaris's {sized[0]} LOP makes)")
    return (text + ". Make it a polygon mesh before it is exported: in Houdini, polygons in SOPs, brought into "
                   "Solaris with a SOP Import")


class Shapes:
    """The meshes of a stage, or its point clouds when it has no mesh: what they are is read
    once, and where their points are at each frame asked for."""

    def __init__(self, stage, path: str):
        from pxr import Usd, UsdGeom
        self.path = path
        self.prims = [p for p in _seen(stage, UsdGeom.Mesh)]
        self.meshes = bool(self.prims)
        if not self.prims:
            self.prims = [p for p in _seen(stage, UsdGeom.Points)]
        if not self.prims:
            raise AdaptError(refusal(stage, _name(path)))
        self.Usd, self.UsdGeom = Usd, UsdGeom

    def sampled(self) -> list[float]:
        """Every time the points or a transform above them are keyed on."""
        times: set[float] = set()
        for prim in self.prims:
            times.update(self.UsdGeom.PointBased(prim).GetPointsAttr().GetTimeSamples())
            at = prim
            while at and at.IsA(self.UsdGeom.Xformable):
                times.update(self.UsdGeom.Xformable(at).GetTimeSamples())
                at = at.GetParent()
        return sorted(times)

    def at(self, frame: float | None, whole: bool = True) -> Read:
        """The scene at a frame (None: where nothing is keyed). `whole`: with its faces and
        colours, which a cache reads once."""
        time = self.Usd.TimeCode.Default() if frame is None else self.Usd.TimeCode(float(frame))
        points, counts, indices, colors, offset, parts = [], [], [], [], 0, []
        pins, notes = [], []
        for prim in self.prims:
            p = self.UsdGeom.PointBased(prim).GetPointsAttr().Get(time)
            if p is None or not len(p):
                continue
            parts.append((str(prim.GetPath()), len(p)))
            m = np.array(self.UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(time), dtype=np.float64)
            local = np.array(p, dtype=np.float64).reshape(-1, 3)
            points.append(local @ m[:3, :3] + m[3, :3])         # USD's matrices act on row vectors
            if whole and self.meshes:
                mesh = self.UsdGeom.Mesh(prim)
                c, i = mesh.GetFaceVertexCountsAttr().Get(time), mesh.GetFaceVertexIndicesAttr().Get(time)
                c = np.array(c if c is not None else (), dtype=np.int64)
                i = np.array(i if i is not None else (), dtype=np.int64)
                if (c < 0).any() or c.sum() != len(i) or (len(i) and (i.min() < 0 or i.max() >= len(local))):
                    raise AdaptError(f"{_name(self.path)}: the mesh {prim.GetPath()} has faces that don't fit its "
                                     f"points")
                # Seen from outside its faces go counter-clockwise: a left-handed mesh's, and a
                # mirrored one's, go the other way as the file has them.
                left = mesh.GetOrientationAttr().Get(time) == self.UsdGeom.Tokens.leftHanded
                if len(c) and left != (np.linalg.det(m[:3, :3]) < 0):
                    i = _reversed(c, i)
                counts.append(c)
                indices.append(i + offset)
            if whole:
                colors.append(_colors(prim, len(local), time))
                pinned, note = _pins(prim, len(local), time)
                pins.append((pinned, len(local)))
                if note:
                    notes.append(note)
            offset += len(local)
        if not points:
            raise AdaptError(f"{_name(self.path)}: its geometry has no points" +
                             ("" if frame is None else f" at frame {frame:g}"))
        rgb = np.concatenate(colors) if colors and all(c is not None for c in colors) else None
        # Pins when a mesh says them: a mesh that says none pins nothing.
        said = None
        if any(p is not None for p, _n in pins):
            said = np.concatenate([p if p is not None else np.zeros(n, dtype=np.float32) for p, n in pins])
        # Where each point came from, for a result written back to the same prims: not when one
        # is in an instance, since a layer over the file can't change what an instance holds.
        where = None if any(p.IsInstanceProxy() for p in self.prims) else parts
        read = Read(np.concatenate(points), np.concatenate(counts) if counts else None,
                    np.concatenate(indices) if indices else None, rgb, where, said)
        read.notes = notes
        return read


def _stage_frames(stage) -> list[int] | None:
    """The frames a stage says it runs over (None: it says none)."""
    if not stage.HasAuthoredTimeCodeRange():
        return None
    first, last = int(round(stage.GetStartTimeCode())), int(round(stage.GetEndTimeCode()))
    return list(range(first, last + 1)) if last >= first else None


def _from_first_key(frames: list[int] | None, keys, name: str, notes: list) -> list[int] | None:
    """The frames a file says, from where it is first keyed on (decision 0291). usdcat writes a USD made of an
    Alembic a range from 0, the Alembic's own start, whatever frames its shapes are keyed on: a static asset
    keyed at 1001 alone said 0-1001 (Peter, 10 December), and NeDO simulated a thousand frames of it. Before its
    first key nothing in the file moves, so nothing is lost but frames that repeat it."""
    if not frames or not len(keys):
        return frames
    first = int(np.ceil(min(keys)))
    if not frames[0] < first <= frames[-1]:
        return frames
    notes.append(f"{name} says frames {frames[0]}-{frames[-1]}, and nothing in it is keyed before {first}: read "
                 f"from {first}" + (", where it is keyed alone. Give the frames to use (Frames on a placeholder, "
                                    f"or after the path)" if first == frames[-1] else ""))
    return list(range(first, frames[-1] + 1))


def _asked(i: dict) -> list[int] | None:
    """The frames the artist gave after the file."""
    if i.get("first") is None or i.get("last") is None:
        return None
    return list(range(int(i["first"]), int(i["last"]) + 1))


# ---------------------------------------------------------------- one input
def _faces(read: Read) -> dict:
    """A frame's faces as the farm's arrays have them, and the same cut into triangles."""
    if read.counts is None:
        return {}
    counts, indices = read.counts, read.indices
    out = {}
    if (counts == counts[0]).all() and counts[0] in (3, 4):
        out["faces"] = indices.reshape(-1, int(counts[0]))
    else:
        out["faces"], out["face_counts"] = indices, counts
    # A fan from each face's first point: face (a, b, c, d) is (a, b, c) and (a, c, d).
    starts = np.cumsum(counts) - counts
    fans = counts - 2
    face = np.repeat(np.arange(len(counts)), fans)
    step = np.arange(len(face)) - np.repeat(np.cumsum(fans) - fans, fans)
    out["triangles"] = np.stack([indices[starts[face]], indices[starts[face] + step + 1],
                                 indices[starts[face] + step + 2]], axis=1).astype(np.int32)
    return out


def _too_large(frames: int, points: int, max_gb: float | None, what: str) -> None:
    size = frames * points * 12                 # x, y, z as 4-byte floats
    if max_gb and size > max_gb * GB:
        raise AdaptError(f"{what} is {frames} frame(s) of {points:,} points, {size / GB:.1f} GB as arrays, and the "
                         f"farm reads up to {max_gb:g} GB: give fewer frames, or a lighter cache")


def _one_frame(path: str, scene_unit: float | None, frame: int | None = None,
               studio_unit: bool = False) -> tuple[Read, Source]:
    """One file as one frame of geometry. A USD that moves is read at `frame`, or with none
    given at its first: the one its frame range starts on, else the first it is keyed on."""
    ext = _ext(path)
    if ext in USD:
        stage = open_stage(path)
        source = stage_source(stage, scene_unit, studio_unit)
        shapes = Shapes(stage, path)
        source.prims = len(shapes.prims)
        keys = shapes.sampled()
        if keys and frame is None:          # a range before its first key (an Alembic's 0) reads that key's
            source.frame = frame = (_from_first_key(_stage_frames(stage), keys, "", []) or [keys[0]])[0]
        return shapes.at(frame if keys else None), source
    studio = Source(float(scene_unit or 1.0), "studio" if scene_unit else "none", "Y")
    if ext == "obj":
        return read_obj(path), studio
    if ext == "ply":
        return read_trimesh(path), studio
    if ext == "glb":
        return read_trimesh(path), Source(1.0, "format", "Y")
    raise AdaptError(f"the farm reads no .{ext} into arrays (it reads usd, usda, usdc, obj, ply and glb)")


def placed(read: Read, source: Source, path: str) -> dict:
    """Where a USD's points came from (decision 0282): its prims, how many points each has,
    and the file and the space it was read in. None of it for a file of another kind."""
    if not read.prims:
        return {}
    return {"prims": np.array([p for p, _n in read.prims]),
            "prim_points": np.array([n for _p, n in read.prims], dtype=np.int64),
            "prims_from": np.array(os.path.abspath(path)), "prims_unit": np.float64(source.unit),
            "prims_up": np.array(source.up)}


def _pinned(read: Read, source: Source) -> dict:
    """The points' pins, when a mesh says them (decision 0284), and what the artist should
    know of the ones that couldn't be read."""
    source.notes += read.notes
    return {} if read.pins is None else {PINS: read.pins.astype(np.float32)}


def geometry(i: dict, scene_unit: float | None, max_gb: float | None,
             studio_unit: bool = False) -> tuple[dict, Source, list[int] | None]:
    """A geometry file, or a cache, as arrays, with what its file said and its frames."""
    files, numbers = i["files"], i.get("numbers")
    if i["takes"] != "cache":
        read, source = _one_frame(files[0], scene_unit, None, studio_unit)
        _too_large(1, len(read.points), max_gb, _name(files[0]))
        arrays = {"points": settle(read.points, source).astype(np.float32), **_faces(read),
                  **placed(read, source, files[0]), **_pinned(read, source)}
        if read.colors is not None:
            arrays["colors"] = read.colors
        return arrays, source, None
    if numbers:                                 # one file a frame
        first, source = _one_frame(files[0], scene_unit, numbers[0], studio_unit)
        _too_large(len(files), len(first.points), max_gb, "the cache")
        points = np.empty((len(files), len(first.points), 3), dtype=np.float32)
        points[0] = settle(first.points, source)
        for n, (path, number) in enumerate(zip(files[1:], numbers[1:]), 1):
            read, said = _one_frame(path, scene_unit, number, studio_unit)
            if len(read.points) != len(first.points):
                raise AdaptError(f"frame {number} has {len(read.points):,} points and frame {numbers[0]} has "
                                 f"{len(first.points):,}: a cache the farm reads keeps its points from frame to "
                                 f"frame, only moved")
            points[n] = settle(read.points, said)
        frames = [int(x) for x in numbers]
    else:                                       # one USD, its points keyed on frames
        path = files[0]
        if _ext(path) not in USD:
            raise AdaptError(f"{_name(path)} is one .{_ext(path)} file, which holds one frame: a cache is one USD "
                             f"with its frames, or a file a frame (name.####.{_ext(path)})")
        stage = open_stage(path)
        source = stage_source(stage, scene_unit, studio_unit)
        shapes = Shapes(stage, path)
        source.prims = len(shapes.prims)
        frames, keys = _asked(i), None
        if frames is None:
            keys = shapes.sampled()
            frames = _from_first_key(_stage_frames(stage), keys, _name(path), source.notes)
        if frames is None:
            if not keys:
                raise AdaptError(f"{_name(path)} holds one frame: nothing in it is keyed and it says no frame "
                                 f"range. Export the cache with its frames, or give them after the path "
                                 f"({_name(path)} 1001-1100)")
            frames = list(range(int(np.floor(keys[0])), int(np.ceil(keys[-1])) + 1))
        first = shapes.at(frames[0])
        _too_large(len(frames), len(first.points), max_gb, _name(path))
        points = np.empty((len(frames), len(first.points), 3), dtype=np.float32)
        points[0] = settle(first.points, source)
        for n, frame in enumerate(frames[1:], 1):
            read = shapes.at(frame, whole=False)
            if len(read.points) != len(first.points):
                raise AdaptError(f"{_name(path)} has {len(read.points):,} points at frame {frame} and "
                                 f"{len(first.points):,} at frame {frames[0]}: a cache the farm reads keeps its "
                                 f"points from frame to frame, only moved")
            points[n] = settle(read.points, source)
    arrays = {"points": points, **_faces(first), "frames": np.array(frames, dtype=np.int32)}
    if not numbers:                             # one USD: a file a frame has no one file to go back to
        arrays.update(placed(first, source, files[0]))
    arrays.update(_pinned(first, source))       # as the first frame says them
    if first.colors is not None:
        arrays["colors"] = first.colors
    return arrays, source, frames


def camera(i: dict, scene_unit: float | None, studio_unit: bool = False) -> tuple[dict, Source, list[int] | None, dict]:
    """A USD's camera as arrays: where it is each frame, and its lens."""
    from pxr import Usd, UsdGeom
    path = i["files"][0]
    if _ext(path) not in USD:
        raise AdaptError(f"a camera is read from USD, not .{_ext(path)}")
    stage = open_stage(path)
    source = stage_source(stage, scene_unit, studio_unit)
    found = [p for p in _seen(stage, UsdGeom.Camera)]
    default = stage.GetDefaultPrim()
    if len(found) > 1 and default and default.IsA(UsdGeom.Camera):
        found = [default]
    if not found:
        raise AdaptError(f"{_name(path)} holds no camera")
    if len(found) > 1:
        names = ", ".join(str(p.GetPath()) for p in found[:4]) + (" ..." if len(found) > 4 else "")
        raise AdaptError(f"{_name(path)} holds {len(found)} cameras ({names}) and the farm reads one: export the "
                         f"shot's camera alone")
    prim = found[0]
    cam = UsdGeom.Camera(prim)
    frames = _asked(i)
    if frames is None:
        keys: set[float] = set(cam.GetFocalLengthAttr().GetTimeSamples())
        at = prim
        while at and at.IsA(UsdGeom.Xformable):
            keys.update(UsdGeom.Xformable(at).GetTimeSamples())
            at = at.GetParent()
        frames = _from_first_key(_stage_frames(stage), sorted(keys), _name(path), source.notes)    # an Alembic's too
        if frames is None:
            frames = list(range(int(np.floor(min(keys))), int(np.ceil(max(keys))) + 1)) if keys else None
    matrices, focals, shape = [], [], None
    turn = np.eye(4)
    if source.up == "Z":
        turn[:3, :3] = Z_UP
    for frame in frames or [None]:
        gf = cam.GetCamera(Usd.TimeCode.Default() if frame is None else Usd.TimeCode(frame))
        m = np.array(gf.transform, dtype=np.float64).T             # as a matrix that acts on column vectors
        # Its rotation alone: a scale above the camera sizes its icon, not its picture.
        u, _s, vt = np.linalg.svd(m[:3, :3])
        r = u @ vt
        if np.linalg.det(r) < 0:
            raise AdaptError(f"{_name(path)}: the camera {prim.GetPath()} is mirrored (a negative scale above "
                             f"it), which no lens does")
        world = np.eye(4)
        world[:3, :3], world[:3, 3] = r, m[:3, 3] * source.unit
        matrices.append(turn @ world)
        if not (gf.focalLength > 0 and gf.horizontalAperture > 0 and gf.verticalAperture > 0):
            raise AdaptError(f"{_name(path)}: the camera {prim.GetPath()} has no lens the farm can read (its focal "
                             f"length and apertures need to be above 0)")
        focals.append(float(gf.focalLength))
        shape = shape or (float(gf.horizontalAperture), float(gf.verticalAperture))
    focal = np.array(focals, dtype=np.float64)
    arrays = {"camera_to_world": np.array(matrices, dtype=np.float64),
              "focal_px": focal / shape[0] * WIDTH, "width": np.float64(WIDTH),
              "height": np.float64(WIDTH * shape[1] / shape[0]),
              "focal_length": focal, "horizontal_aperture": np.float64(shape[0]),
              "vertical_aperture": np.float64(shape[1])}
    if frames:
        arrays["frames"] = np.array(frames, dtype=np.int32)
    lens = {"camera": str(prim.GetPath()), "focal_length": [round(float(focal.min()), 4), round(float(focal.max()), 4)],
            "aperture": [round(shape[0], 4), round(shape[1], 4)]}
    return arrays, source, frames, lens


def _bounds(points: np.ndarray) -> list:
    flat = points.reshape(-1, 3)
    return [[round(float(x), 6) for x in flat.min(axis=0)], [round(float(x), 6) for x in flat.max(axis=0)]]


def adapt(i: dict, scene_unit: float | None, max_gb: float | None, studio_unit: bool = False) -> dict:
    """Read one input into its arrays file: what the arrays hold, for the job's record."""
    takes = i["takes"]
    if takes not in READS:
        raise AdaptError(f"the farm reads geometry, a cache or a camera into arrays, not an input that takes {takes}")
    if not i.get("files"):
        raise AdaptError("no file was given")
    for path in i["files"]:
        if _ext(path) not in READS[takes]:
            raise AdaptError(f"the farm reads no .{_ext(path)} into arrays for an input that takes {takes} (it "
                             f"reads {', '.join(READS[takes])})")
    if takes == "camera":
        arrays, source, frames, more = camera(i, scene_unit, studio_unit)
        read = {**more}
    else:
        arrays, source, frames = geometry(i, scene_unit, max_gb, studio_unit)
        read = {"points": int(arrays["points"].shape[-2]), "bounds": _bounds(arrays["points"]),
                "prims": source.prims}
        if "faces" in arrays:
            read["faces"] = int(len(arrays.get("face_counts", arrays["faces"])))
            read["triangles"] = int(len(arrays["triangles"]))
        if "colors" in arrays:
            read["colors"] = True
        if PINS in arrays:
            read["pinned"] = int((arrays[PINS] >= 0.5).sum())     # the points a pin holds, as a process counts them
    if source.fps:
        arrays["fps"] = np.float64(source.fps)
        read["fps"] = source.fps
    if frames:
        read.update(first=frames[0], last=frames[-1], frames=len(frames))
    elif source.frame is not None:
        read["frame"] = source.frame            # one frame of a file that moves: the one read
    read.update(takes=takes, meters_per_unit=source.unit, unit_from=source.unit_from, up_axis=source.up)
    if source.said is not None:
        read["file_meters_per_unit"] = source.said      # what it says, set aside for the studio's unit
    notes = list(source.notes)
    name = _name(i["files"][0])
    if source.unit_from == "file" and scene_unit and abs(source.unit - scene_unit) > 1e-9 * scene_unit:
        notes.append(f"{name} says {_unit_text(source.unit)} and the studio's scenes are {scene_unit:g} m a unit: "
                     f"it was read as the file says")
    if source.said is not None and abs(source.said - source.unit) > 1e-9 * source.unit:
        notes.append(f"{name} says {_unit_text(source.said)} and was read in the studio's unit, {source.unit:g} m a "
                     f"unit, as the farm reads every USD (geometry.usd_unit: studio)")
    if source.unit_from == "none":
        notes.append(f"{name} says no unit and the farm has no scene unit set (geometry.scene_unit): its numbers "
                     f"were taken as metres")
    if notes:
        read["notes"] = notes
    folder = os.path.dirname(i["arrays"])
    if folder:
        os.makedirs(folder, exist_ok=True)
    stem = i["arrays"][:-len(".npz")] if i["arrays"].lower().endswith(".npz") else i["arrays"]
    part = f"{stem}.part.npz"                   # numpy adds .npz to a name without it
    try:
        np.savez(part, **arrays)
        os.replace(part, i["arrays"])
    finally:
        if os.path.exists(part):
            os.remove(part)
    return read


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -I geometry_in.py <request.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        request = json.load(f)
    unit = request.get("scene_unit")
    unit = float(unit) if unit else None
    studio_unit = request.get("usd_unit") == "studio"     # every USD in the studio's unit (decision 0279)
    max_gb = request.get("max_gb")
    inputs = {}
    for i in request.get("inputs") or []:
        try:
            inputs[i["name"]] = {"read": adapt(i, unit, max_gb, studio_unit)}
        except AdaptError as e:
            inputs[i["name"]] = {"error": str(e)}
        except MemoryError:
            inputs[i["name"]] = {"error": "this machine ran out of memory reading it: give fewer frames, or a "
                                          "lighter file"}
        except OSError as e:
            inputs[i["name"]] = {"error": f"{type(e).__name__}: {e}"}
    part = request["result"] + ".part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump({"inputs": inputs}, f)
    os.replace(part, request["result"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
