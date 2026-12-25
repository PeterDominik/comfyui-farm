"""The farm's geometry adapter, outputs (decision 0269): the arrays a job left, written as the
files the studio reads: USD, PLY, OBJ, and a Nuke script beside a camera.

The agent runs it after a run, in the `geo` runner environment (environments/geo):

    python -I geometry_out.py <request.json>

It is a script and not part of the farm's package: the standard library, numpy and usd-core
only, and nothing of the farm, since `python -I` in another environment sees neither the
farm's code nor its packages. The farm's half, which writes the request and reads the result,
is comfyfarm/adapters/__init__.py.

**The farm's arrays.** One NumPy .npz an output, always in metres, Y up, right-handed:

  geometry (a mesh, a point cloud, a cache)
    points      (points, 3), or (frames, points, 3) for a cache
    faces       (faces, 3) or (faces, 4): each face's points, counter-clockwise seen from
                outside; or a flat list with `face_counts`, the size of each face
    frames      (frames,): the frame number of each step of points (else from first_frame on)
    colors      (points, 3): 0 to 1, or 0 to 255 as uint8
    normals     (points, 3), uvs (points, 2)
    face_uvs    (corners, 2), in place of uvs where they have seams: one for each point of each
                face, in the faces' order (decision 0361); in a USD, not in an OBJ or a PLY
    fps         a number
    prims, prim_points, prims_from, prims_unit, prims_up
                where the points came from, as geometry_in.py leaves them for a USD it read
                (decision 0282): the points go back to the same prims of that file, in its space

  a camera
    camera_to_world   (frames, 4, 4): where the camera is each frame; it looks down its -Z
                      with +Y up, as USD's, Nuke's and glTF's cameras do
    focal_px          a number, or (frames,): the focal length in pixels of an image that is
    width, height     this many pixels
    frames, fps       as above

**What it writes.** Values in the studio's scene unit (request.scene_unit metres a unit; 1
when the studio has set none), which a USD also says in metersPerUnit, with upAxis Y. Beside
each output a .json of what it holds, for the farm's record: the unit, the up axis, how many
points and faces, its bounds, its frames.

**Back where they came from** (decision 0282). Points that came from a USD's prims, and that a
process kept in order, are written as a USD to the same prims: each a mesh at its own path with
its points and extent on every frame, the file's faces, and its `name` and `path` primvars,
under parents of the types the file gives them. Nothing else of the file is copied, and no
transform is written: each mesh's points are in its own space, the file's transforms above and
on it undone frame by frame, in the unit and up axis the file was read in. Layered over that
file, as a studio stacks a cloth cache over the model, the transforms below apply once and the
points land where the process put them.

The request: {scene_unit, first_frame, result, outputs: [{name, role, ext, per_frame, arrays,
path, sidecar, also: {nk: path}}]}. The result: {outputs: {name: {wrote: [...], said: {...}} or
{error: "..."}}}. An output that can't be written is said for the artist and stops no other."""

from __future__ import annotations

import json
import math
import os
import struct
import sys

import numpy as np

FILMBACK = 36.0                         # mm, horizontal: only the field of view is the job's
USD = ("usd", "usda", "usdc")
Z_UP = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])     # as geometry_in.py turns a Z-up file
# A mesh's primvars that go back with its points, as a cfx cache carries them (decision 0282),
# and its pins as Vellum names them (decision 0284).
CARRIED = ("name", "path", "pintoanimation")


class AdaptError(ValueError):
    """What is wrong with an output's arrays, said for whoever wrote the process."""


# ---------------------------------------------------------------- reading the arrays
def load(path: str) -> dict:
    try:
        with np.load(path, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}
    except (OSError, ValueError, EOFError) as e:
        raise AdaptError(f"{os.path.basename(path)} can't be read as a NumPy .npz ({e}): write it with "
                         f"numpy.savez") from None


def _numbers(a, what: str) -> np.ndarray:
    a = np.asarray(a)
    if a.dtype.kind not in "fiu":
        raise AdaptError(f"{what} holds {a.dtype}, not numbers")
    if a.dtype.kind == "f" and not np.isfinite(a).all():
        raise AdaptError(f"{what} has values that aren't numbers (NaN or infinite)")
    return a


def _scalar(arrays: dict, key: str) -> float | None:
    if key not in arrays:
        return None
    a = _numbers(arrays[key], key)
    if a.size != 1:
        raise AdaptError(f"{key} is one number, not {a.shape}")
    return float(a.reshape(-1)[0])


def _frames(arrays: dict, count: int, first: int) -> list[int]:
    if "frames" not in arrays:
        return list(range(first, first + count))
    f = _numbers(arrays["frames"], "frames").reshape(-1)
    if len(f) != count:
        raise AdaptError(f"frames names {len(f)} frame(s) and there are {count}")
    frames = [int(x) for x in f]
    if any(b <= a for a, b in zip(frames, frames[1:])):
        raise AdaptError("frames needs to go up, each frame once")
    return frames


class Geometry:
    """An output's points over its frames, its faces, and what goes with each point."""

    def __init__(self, arrays: dict, role: str, first: int):
        if "points" not in arrays:
            raise AdaptError(f"its arrays have no `points` (they have {', '.join(sorted(arrays)) or 'nothing'})")
        p = _numbers(arrays["points"], "points")
        if p.ndim == 2:
            p = p[None]
        if p.ndim != 3 or p.shape[2] != 3:
            raise AdaptError(f"points is {arrays['points'].shape}: it needs to be (points, 3), or (frames, points, 3)")
        if not p.shape[1]:
            raise AdaptError("points is empty")
        if role != "cache" and p.shape[0] != 1:
            raise AdaptError(f"points holds {p.shape[0]} frames, and a {'point cloud' if role == 'points' else role} "
                             f"is one: frames are a cache's (role: cache)")
        self.points = np.ascontiguousarray(p, dtype=np.float32)
        self.frames = _frames(arrays, p.shape[0], first)
        self.fps = _scalar(arrays, "fps")
        self.count = p.shape[1]
        self.counts, self.indices = self._faces(arrays) if role != "points" else (None, None)
        if role == "mesh" and self.counts is None:
            raise AdaptError("its arrays have no `faces`: a mesh needs them (role: points is a cloud without)")
        self.colors = self._per_point(arrays, "colors", 3)
        if self.colors is not None:
            raw = arrays["colors"]
            self.colors = np.clip(self.colors / 255.0 if raw.dtype.kind in "iu" else self.colors, 0.0, 1.0)
        self.normals = self._per_point(arrays, "normals", 3)
        self.uvs = self._per_point(arrays, "uvs", 2)
        self.face_uvs = self._per_corner(arrays, "face_uvs", 2)
        if self.uvs is not None and self.face_uvs is not None:
            raise AdaptError("uvs and face_uvs are the same thing, one a point and one a face's corner: give one")

    def _per_point(self, arrays: dict, key: str, width: int) -> np.ndarray | None:
        if key not in arrays:
            return None
        a = _numbers(arrays[key], key)
        if a.shape != (self.count, width):
            raise AdaptError(f"{key} is {a.shape}: it needs one for each point, ({self.count}, {width})")
        return np.ascontiguousarray(a, dtype=np.float32)

    def _per_corner(self, arrays: dict, key: str, width: int) -> np.ndarray | None:
        """One a corner of each face, in the faces' order: UVs with seams, on points that have none (decision 0361)."""
        if key not in arrays:
            return None
        if self.indices is None:
            raise AdaptError(f"{key} is one a face's corner, and there are no `faces`")
        a = _numbers(arrays[key], key)
        if a.shape != (len(self.indices), width):
            raise AdaptError(f"{key} is {a.shape}: it needs one for each face's corner, ({len(self.indices)}, {width})")
        return np.ascontiguousarray(a, dtype=np.float32)

    def _faces(self, arrays: dict):
        if "faces" not in arrays:
            return None, None
        f = _numbers(arrays["faces"], "faces")
        if f.dtype.kind == "f":
            raise AdaptError("faces holds fractions: it names points by their number, from 0")
        if "face_counts" in arrays:
            counts = _numbers(arrays["face_counts"], "face_counts").reshape(-1).astype(np.int32)
            indices = f.reshape(-1).astype(np.int32)
            if counts.sum() != len(indices) or (counts < 3).any():
                raise AdaptError(f"face_counts adds up to {int(counts.sum())} and faces has {len(indices)} entries "
                                 f"(each face has 3 points or more)")
        else:
            if f.ndim != 2 or f.shape[1] < 3:
                raise AdaptError(f"faces is {f.shape}: it needs to be (faces, 3) or (faces, 4), or a flat list with "
                                 f"`face_counts`")
            counts = np.full(f.shape[0], f.shape[1], dtype=np.int32)
            indices = np.ascontiguousarray(f, dtype=np.int32).reshape(-1)
        if not len(counts):
            return None, None
        if indices.min() < 0 or indices.max() >= self.count:
            bad = int(indices.max() if indices.max() >= self.count else indices.min())
            raise AdaptError(f"faces names point {bad}, and there are {self.count} (numbered from 0)")
        return counts, indices

    @property
    def faces(self) -> int:
        return 0 if self.counts is None else len(self.counts)


class Camera:
    """A camera over its frames: where it is, and its lens."""

    def __init__(self, arrays: dict, first: int):
        if "camera_to_world" not in arrays:
            raise AdaptError(f"its arrays have no `camera_to_world` (they have "
                             f"{', '.join(sorted(arrays)) or 'nothing'})")
        m = _numbers(arrays["camera_to_world"], "camera_to_world").astype(np.float64)
        if m.ndim == 2:
            m = m[None]
        if m.ndim != 3 or m.shape[1:] != (4, 4):
            raise AdaptError(f"camera_to_world is {arrays['camera_to_world'].shape}: it needs to be (frames, 4, 4)")
        rot = m[:, :3, :3]
        if not np.allclose(rot @ rot.transpose(0, 2, 1), np.eye(3), atol=1e-3):
            raise AdaptError("camera_to_world scales or shears: its 3 x 3 part needs to be a rotation")
        if (np.linalg.det(rot) < 0).any():
            raise AdaptError("camera_to_world mirrors: turn the camera's axes to x right, y up, looking down -z")
        self.matrices = m
        self.frames = _frames(arrays, m.shape[0], first)
        self.fps = _scalar(arrays, "fps")
        width, height = _scalar(arrays, "width"), _scalar(arrays, "height")
        if "focal_px" not in arrays or not width or not height or width <= 0 or height <= 0:
            raise AdaptError("a camera needs its lens: `focal_px`, the focal length in pixels, with the image's "
                             "`width` and `height` in pixels")
        focal = _numbers(arrays["focal_px"], "focal_px").astype(np.float64).reshape(-1)
        if len(focal) == 1:
            focal = np.repeat(focal, m.shape[0])
        if len(focal) != m.shape[0] or (focal <= 0).any():
            raise AdaptError(f"focal_px is one number above 0, or one a frame ({m.shape[0]})")
        self.aspect = height / width
        self.focal_mm = FILMBACK * focal / width          # on a 36 mm wide filmback: the same field of view


class Placed:
    """Where an output's points came from (decision 0282): the prims of one USD, in order, and
    the unit and up axis that file was read in."""

    def __init__(self, arrays: dict, count: int):
        paths = np.asarray(arrays["prims"]).reshape(-1)
        numbers = _numbers(arrays.get("prim_points", []), "prim_points").reshape(-1)
        if paths.dtype.kind != "U" or not len(paths) or len(numbers) != len(paths):
            raise AdaptError("prims needs to be the prims' paths, with prim_points saying how many points each has")
        if (numbers < 1).any() or int(numbers.sum()) != count:
            raise AdaptError(f"prim_points adds up to {int(numbers.sum())} and there are {count} points")
        bad = [str(x) for x in paths if not str(x).startswith("/")]
        if bad:
            raise AdaptError(f"prims names {bad[0]}, which is not a prim's path")
        self.paths, self.points = [str(x) for x in paths], [int(n) for n in numbers]
        self.starts = np.concatenate([[0], np.cumsum(numbers)[:-1]]).astype(np.int64)
        self.source = str(np.asarray(arrays.get("prims_from", "")).reshape(-1)[0]) if "prims_from" in arrays else ""
        if not self.source:
            raise AdaptError("prims needs prims_from, the USD they are in")
        self.unit = _scalar(arrays, "prims_unit")
        if not self.unit or self.unit <= 0:
            raise AdaptError("prims needs prims_unit, the metres a unit the file was read in")
        self.up = str(np.asarray(arrays.get("prims_up", "Y")).reshape(-1)[0])
        if self.up not in ("Y", "Z"):
            raise AdaptError(f"prims_up is {self.up!r}: Y or Z")

    def space(self, points: np.ndarray) -> np.ndarray:
        """Points in metres, Y up, as they were in the file: its unit and up axis."""
        p = points.astype(np.float64) / self.unit
        return p @ Z_UP if self.up == "Z" else p


# ---------------------------------------------------------------- writing
def _whole(path: str, write) -> None:
    """Whole or not at all: written under another name with the same extension (USD picks its
    format by it), then renamed."""
    stem, ext = os.path.splitext(path)
    part = f"{stem}.part{ext}"
    try:
        write(part)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def _bounds(points: np.ndarray) -> list:
    flat = points.reshape(-1, 3)
    return [[round(float(x), 6) for x in flat.min(axis=0)], [round(float(x), 6) for x in flat.max(axis=0)]]


def write_usd(path: str, g: Geometry, unit: float) -> None:
    """A Mesh, or Points when it has no faces, under /geo; a cache's points keyed on its frames."""
    from pxr import Sdf, Usd, UsdGeom, Vt

    def write(part: str) -> None:
        stage = Usd.Stage.CreateNew(part)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
        UsdGeom.SetStageMetersPerUnit(stage, unit)
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/geo").GetPrim())
        if g.faces:
            prim = UsdGeom.Mesh.Define(stage, "/geo/mesh")
            prim.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(g.counts))
            prim.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(g.indices))
            prim.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)     # the surface as it is, not smoothed
        else:
            prim = UsdGeom.Points.Define(stage, "/geo/points")
        points, extent = prim.CreatePointsAttr(), prim.CreateExtentAttr()
        moving = len(g.frames) > 1
        for frame, p in zip(g.frames, g.points):
            at = Usd.TimeCode(frame) if moving else Usd.TimeCode.Default()
            points.Set(Vt.Vec3fArray.FromNumpy(p), at)
            extent.Set(Vt.Vec3fArray.FromNumpy(np.stack([p.min(axis=0), p.max(axis=0)])), at)
        if g.colors is not None:
            prim.CreateDisplayColorPrimvar(UsdGeom.Tokens.vertex).Set(Vt.Vec3fArray.FromNumpy(g.colors))
        if g.normals is not None:
            prim.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(g.normals))
            prim.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        if g.faces and (g.uvs is not None or g.face_uvs is not None):
            corners = g.face_uvs is not None
            st = UsdGeom.PrimvarsAPI(prim).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                         UsdGeom.Tokens.faceVarying if corners
                                                         else UsdGeom.Tokens.vertex)
            st.Set(Vt.Vec2fArray.FromNumpy(g.face_uvs if corners else g.uvs))
        _times(stage, g.frames if moving else [], g.fps)
        stage.GetRootLayer().Save()
    _whole(path, write)


def write_in_place(path: str, g: Geometry, where: Placed) -> dict:
    """The points back on the prims they came from (decision 0282): what it wrote, said."""
    from pxr import Sdf, Usd, UsdGeom, Vt
    name = os.path.basename(where.source)
    try:
        source = Usd.Stage.Open(where.source)
    except Exception as e:  # noqa: BLE001  (pxr raises its own Tf.ErrorException)
        said = str(e).strip().splitlines()
        raise AdaptError(f"{name}, which the points came from, can't be opened as USD any more"
                         + (f" ({said[-1][:200]})" if said else "")) from None
    if source is None:
        raise AdaptError(f"{name}, which the points came from, can't be opened as USD any more")
    moving = len(g.frames) > 1
    first = Usd.TimeCode(g.frames[0])
    prims = []
    for at, count in zip(where.paths, where.points):
        prim = source.GetPrimAtPath(at)
        if not prim or not prim.IsA(UsdGeom.PointBased):
            raise AdaptError(f"{name} has no mesh at {at} any more: the file changed after the job read it")
        held = UsdGeom.PointBased(prim).GetPointsAttr().Get(first)
        if held is None or len(held) != count:
            raise AdaptError(f"{name}'s {at} has {0 if held is None else len(held)} points and the result has "
                             f"{count} for it: the file changed after the job read it")
        prims.append(prim)
    world = where.space(g.points)                       # (frames, points, 3), as the file had them
    xf = UsdGeom.XformCache()
    faces = 0

    def write(part: str) -> None:
        nonlocal faces
        stage = Usd.Stage.CreateNew(part)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z if where.up == "Z" else UsdGeom.Tokens.y)
        UsdGeom.SetStageMetersPerUnit(stage, where.unit)
        for src in prims:                               # its parents, of the types the file gives them
            for above in src.GetPath().GetPrefixes()[:-1]:
                if not stage.GetPrimAtPath(above):
                    stage.DefinePrim(above, source.GetPrimAtPath(above).GetTypeName())
        roots = [p.GetName() for p in stage.GetPseudoRoot().GetChildren()]
        named = source.GetDefaultPrim()             # the file's own, so a reference to this one finds the same prim
        root = named.GetName() if named and named.GetName() in roots else roots[0]
        stage.SetDefaultPrim(stage.GetPrimAtPath(f"/{root}"))
        for src, start, count in zip(prims, where.starts, where.points):
            dst = stage.DefinePrim(src.GetPath(), src.GetTypeName())
            if src.IsA(UsdGeom.Mesh):
                mesh = UsdGeom.Mesh(src)
                for get in (mesh.GetFaceVertexCountsAttr, mesh.GetFaceVertexIndicesAttr):
                    a = get()
                    value = a.Get(first)
                    if value is not None:
                        dst.CreateAttribute(a.GetName(), a.GetTypeName(), False, a.GetVariability()).Set(value)
                faces += len(mesh.GetFaceVertexCountsAttr().Get(first) or [])
                for get in (mesh.GetOrientationAttr, mesh.GetSubdivisionSchemeAttr):
                    a = get()                           # as the file says them, and only where it does
                    if a.HasAuthoredValue():
                        dst.CreateAttribute(a.GetName(), a.GetTypeName(), False, a.GetVariability()).Set(a.Get())
            shape = UsdGeom.PointBased(dst)
            points, extent = shape.CreatePointsAttr(), shape.CreateExtentAttr()
            for frame, p in zip(g.frames, world):
                xf.SetTime(Usd.TimeCode(frame))
                undo = np.linalg.inv(np.array(xf.GetLocalToWorldTransform(src), dtype=np.float64))
                own = (p[start:start + count] @ undo[:3, :3] + undo[3, :3]).astype(np.float32)
                at = Usd.TimeCode(frame) if moving else Usd.TimeCode.Default()
                points.Set(Vt.Vec3fArray.FromNumpy(own), at)
                extent.Set(Vt.Vec3fArray.FromNumpy(np.stack([own.min(axis=0), own.max(axis=0)])), at)
            given, made = UsdGeom.PrimvarsAPI(src), UsdGeom.PrimvarsAPI(dst)
            for carried in CARRIED:
                pv = given.GetPrimvar(carried)
                if not pv or not pv.HasValue():
                    continue
                out = made.CreatePrimvar(carried, pv.GetTypeName(),
                                         pv.GetInterpolation() if pv.HasAuthoredInterpolation() else "",
                                         pv.GetElementSize() if pv.HasAuthoredElementSize() else -1)
                out.Set(pv.Get(first))
                if pv.IsIndexed():
                    out.SetIndices(pv.GetIndices(first))
        _times(stage, g.frames if moving else [], g.fps)
        stage.GetRootLayer().Save()
    _whole(path, write)
    return {"meters_per_unit": where.unit, "up_axis": where.up, "prims": len(prims), "faces": faces,
            "bounds": _bounds(world)}


def _times(stage, frames: list, fps: float | None) -> None:
    if frames:
        stage.SetStartTimeCode(frames[0])
        stage.SetEndTimeCode(frames[-1])
    if fps:
        stage.SetTimeCodesPerSecond(fps)
        stage.SetFramesPerSecond(fps)


def write_ply(path: str, points: np.ndarray, colors: np.ndarray | None, counts, indices) -> None:
    """A binary PLY: x y z as floats, colours as bytes, faces as lists."""
    n = len(points)
    fields = [("x", "<f4"), ("y", "<f4"), ("z", "<f4")] + ([("r", "u1"), ("g", "u1"), ("b", "u1")] if colors is not None
                                                           else [])
    vertex = np.empty(n, dtype=fields)
    vertex["x"], vertex["y"], vertex["z"] = points[:, 0], points[:, 1], points[:, 2]
    if colors is not None:
        rgb = np.rint(colors * 255.0).astype(np.uint8)
        vertex["r"], vertex["g"], vertex["b"] = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    head = ["ply", "format binary_little_endian 1.0", "comment written by the AI Farm", f"element vertex {n}",
            "property float x", "property float y", "property float z"]
    if colors is not None:
        head += ["property uchar red", "property uchar green", "property uchar blue"]
    faces = 0 if counts is None else len(counts)
    if faces:
        head += [f"element face {faces}", "property list uchar int vertex_indices"]

    def write(part: str) -> None:
        with open(part, "wb") as f:
            f.write(("\n".join(head) + "\nend_header\n").encode("ascii"))
            f.write(vertex.tobytes())
            if faces and (counts == counts[0]).all():           # every face the same size: one block
                k = int(counts[0])
                block = np.empty(faces, dtype=[("n", "u1"), ("i", "<i4", (k,))])
                block["n"], block["i"] = k, indices.reshape(faces, k)
                f.write(block.tobytes())
            elif faces:
                at = 0
                for k in counts.tolist():
                    f.write(struct.pack(f"<B{k}i", k, *indices[at:at + k].tolist()))
                    at += k
    _whole(path, write)


def write_obj(path: str, points: np.ndarray, counts, indices) -> None:
    def write(part: str) -> None:
        with open(part, "w", encoding="ascii", newline="\n") as f:
            f.write("# written by the AI Farm\n")
            np.savetxt(f, points, fmt="v %.7g %.7g %.7g")
            if counts is not None and len(counts) and (counts == counts[0]).all():
                k = int(counts[0])
                np.savetxt(f, indices.reshape(-1, k) + 1, fmt="f " + " ".join(["%d"] * k))
            elif counts is not None:
                at = 0
                for k in counts.tolist():
                    f.write("f " + " ".join(str(i + 1) for i in indices[at:at + k].tolist()) + "\n")
                    at += k
    _whole(path, write)


def write_usd_camera(path: str, c: Camera, unit: float) -> None:
    """A Camera at /camera, its transform and focal length keyed on its frames."""
    from pxr import Gf, Usd, UsdGeom

    def write(part: str) -> None:
        stage = Usd.Stage.CreateNew(part)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
        UsdGeom.SetStageMetersPerUnit(stage, unit)
        cam = UsdGeom.Camera.Define(stage, "/camera")
        stage.SetDefaultPrim(cam.GetPrim())
        xform, focal = cam.AddTransformOp(), cam.CreateFocalLengthAttr()
        moving = len(c.frames) > 1
        for frame, m, mm in zip(c.frames, c.matrices, c.focal_mm):
            at = Usd.TimeCode(frame) if moving else Usd.TimeCode.Default()
            m = m.copy()
            m[:3, 3] /= unit
            xform.Set(Gf.Matrix4d(*m.T.reshape(-1).tolist()), at)      # USD's matrices act on row vectors
            focal.Set(float(mm), at)
        cam.CreateHorizontalApertureAttr(FILMBACK)
        cam.CreateVerticalApertureAttr(FILMBACK * c.aspect)
        cam.CreateClippingRangeAttr(Gf.Vec2f(0.01 / unit, 100000.0 / unit))     # 1 cm to 100 km
        _times(stage, c.frames if moving else [], c.fps)
        stage.GetRootLayer().Save()
    _whole(path, write)


def euler_zxy(r: np.ndarray) -> tuple[float, float, float]:
    """(rx, ry, rz) in radians with r = Ry(ry) Rx(rx) Rz(rz): Nuke's rot_order ZXY."""
    rx = math.asin(max(-1.0, min(1.0, -r[1, 2])))
    if abs(r[1, 2]) < 1 - 1e-9:
        return rx, math.atan2(r[0, 2], r[2, 2]), math.atan2(r[1, 0], r[1, 1])
    return rx, math.atan2(-r[2, 0], r[0, 0]), 0.0       # looking straight up or down: z folds into y


def _curve(values, frames: list[int]) -> str:
    # Rounded first, so float noise (1e-18) and -0 read as the 0 they are.
    return "{curve " + " ".join(f"x{f} {round(float(v), 9) + 0.0:.6g}" for f, v in zip(frames, values)) + "}"


def nuke_script(c: Camera, unit: float, note: list[str], name: str = "farm_camera") -> str:
    """One animated Camera2 node, with `note` as comment lines above it. Rotations are Euler
    angles for rot_order ZXY, each unwrapped from frame to frame so a camera that turns past
    180 degrees doesn't flip."""
    angles, last = [], None
    for m in c.matrices:
        a = np.array(euler_zxy(m[:3, :3]))
        if last is not None:
            a = last + (a - last + math.pi) % (2 * math.pi) - math.pi
        angles.append(a)
        last = a
    deg = np.degrees(np.array(angles))
    tr = [_curve(c.matrices[:, a, 3] / unit, c.frames) for a in range(3)]
    rot = [_curve(deg[:, a], c.frames) for a in range(3)]
    lines = [f"# {n}" for n in note] + [
        "Camera2 {", " inputs 0", " rot_order ZXY", f" translate {{{' '.join(tr)}}}", f" rotate {{{' '.join(rot)}}}",
        f" focal {{{_curve(c.focal_mm, c.frames)}}}", f" haperture {FILMBACK:g}",
        f" vaperture {FILMBACK * c.aspect:.6g}", f" name {name}", "}"]
    return "\n".join(lines) + "\n"


def write_nk(path: str, c: Camera, unit: float) -> None:
    note = [f"A camera written by the AI Farm: {len(c.frames)} frame(s), {c.frames[0]}-{c.frames[-1]}.",
            f"1 unit = {unit:g} m. rot_order ZXY, filmback {FILMBACK:g} mm wide."]

    def write(part: str) -> None:
        with open(part, "w", encoding="utf-8", newline="\n") as f:
            f.write(nuke_script(c, unit, note))
    _whole(path, write)


# ---------------------------------------------------------------- one output
def adapt(o: dict, unit: float, first: int) -> dict:
    """Write one output from its arrays: {wrote: [files], said: what it holds}."""
    role, ext = o["role"], o["ext"].lower()
    arrays = load(o["arrays"])
    said = {"meters_per_unit": unit, "up_axis": "Y"}
    wrote = []
    if role == "camera":
        if ext not in USD:
            raise AdaptError(f"a camera is written as USD, not .{ext}")
        c = Camera(arrays, first)
        write_usd_camera(o["path"], c, unit)
        wrote.append(o["path"])
        for also, path in (o.get("also") or {}).items():
            if also != "nk":
                raise AdaptError(f"the farm writes no .{also} beside a camera (a Nuke script, nk, it does)")
            write_nk(path, c, unit)
            wrote.append(path)
        said.update(first=c.frames[0], last=c.frames[-1], **({"fps": c.fps} if c.fps else {}))
        return {"wrote": wrote, "said": said}
    g = Geometry(arrays, role, first)
    if "prims" in arrays and ext in USD and not o.get("per_frame") and g.faces:
        said = write_in_place(o["path"], g, Placed(arrays, g.count))
        if len(g.frames) > 1:
            said.update(first=g.frames[0], last=g.frames[-1])
        said.update(points=g.count, **({"fps": g.fps} if g.fps else {}))
        return {"wrote": [o["path"]], "said": said}
    g.points = g.points / np.float32(unit)                  # metres into the studio's unit
    if o.get("per_frame"):
        if ext in USD:
            raise AdaptError("a per-frame USD isn't written: one USD holds a cache's frames (per_frame: false)")
        for frame, p in zip(g.frames, g.points):
            _one_frame(o["path"] % frame, ext, g, p)
            wrote.append(o["path"] % frame)
    elif ext in USD:
        write_usd(o["path"], g, unit)
        wrote.append(o["path"])
        if len(g.frames) > 1:
            said.update(first=g.frames[0], last=g.frames[-1])
    else:
        if len(g.frames) > 1:
            raise AdaptError(f"a .{ext} holds one frame and points has {len(g.frames)}: write it as USD, or one "
                             f"file a frame (per_frame: true)")
        _one_frame(o["path"], ext, g, g.points[0])
        wrote.append(o["path"])
    said.update(points=g.count, bounds=_bounds(g.points), **({"faces": g.faces} if g.faces else {}),
                **({"fps": g.fps} if g.fps else {}))
    return {"wrote": wrote, "said": said}


def _one_frame(path: str, ext: str, g: Geometry, points: np.ndarray) -> None:
    if ext == "ply":
        write_ply(path, points, g.colors, g.counts, g.indices)
    elif ext == "obj":
        write_obj(path, points, g.counts, g.indices)
    else:
        raise AdaptError(f"the farm writes no .{ext} from arrays (it writes usd, usda, usdc, ply and obj)")


def _sidecar(path: str, said: dict) -> None:
    """What the output holds, beside it: over what the run said of it there, if it did."""
    before = {}
    try:
        with open(path, encoding="utf-8") as f:
            before = json.load(f)
    except (OSError, ValueError):
        pass
    merged = {**(before if isinstance(before, dict) else {}), **said}
    part = path + ".part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump(merged, f)
    os.replace(part, path)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -I geometry_out.py <request.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        request = json.load(f)
    unit = float(request.get("scene_unit") or 1.0)
    first = int(request.get("first_frame") or 1)
    outputs = {}
    for o in request.get("outputs") or []:
        try:
            done = adapt(o, unit, first)
            _sidecar(o["sidecar"], done["said"])
            outputs[o["name"]] = done
        except AdaptError as e:
            outputs[o["name"]] = {"error": str(e)}
        except (OSError, MemoryError) as e:
            outputs[o["name"]] = {"error": f"{type(e).__name__}: {e}"}
    part = request["result"] + ".part"
    with open(part, "w", encoding="utf-8") as f:
        json.dump({"outputs": outputs}, f)
    os.replace(part, request["result"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
