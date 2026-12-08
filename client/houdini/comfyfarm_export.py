"""Geometry out of a Houdini scene as a USD the farm reads (decision 0275).

A job's input that takes geometry, a cache or a camera is a file on show storage (decision
0264), and the farm reads USD, never Alembic or .bgeo (decision 0263): Houdini reads those, so
Houdini's client writes the USD. The panel's "From selected" on such an input exports the
selected node and fills in the path:

  a SOP, or a geo object (its display SOP)   its polygons, or its points when it has none, in
                                             world space: one frame for geometry, the playbar's
                                             frames for a cache; its colours (Cd) and its pins
                                             (Vellum's pintoanimation, decision 0284) come along
  a camera object                            its place and lens over the playbar's frames
  a LOP                                      its stage as it stands, for geometry or a cache; its
                                             one camera, for a camera

The file goes beside the scene, $HIP/comfyfarm/<scene>/<node>.<stamp>.usd: on show storage when
the scene is, where the farm reads it and reads the show and the shot off its path. It states
no unit of length: a Houdini scene is in the studio's unit, which is what the farm takes for a
file that says none (decision 0273). A LOP's stage keeps the unit it states.

USD is written with Houdini's own pxr and numpy. Nothing is cooked through a ROP and no node is
made in the scene.

Layout of this file:
  the core     arrays to a USD file: needs pxr and numpy, not Houdini (unit-tested with usd-core,
               and read back by the farm's own reader)
  the host     a node's arrays: needs hou
"""

from __future__ import annotations

import os
import re
import time

FOLDER = "comfyfarm"            # beside the scene file
EXPORTS = ("geometry", "cache", "camera")       # what an input takes that a node can be exported for
MOVING = ("cache", "camera")                    # exported over the playbar's frames
PINS = "pintoanimation"         # Vellum's point attribute for a pinned point: the farm reads it (decision 0284)


class ExportError(ValueError):
    """Why a node can't be exported, for the artist."""


# ============================================================== the core (no Houdini)
def prim_name(name: str) -> str:
    """A node's name as a USD prim's: letters, digits and _, not starting with a digit."""
    name = re.sub(r"\W", "_", name or "") or "geo"
    return "_" + name if name[0].isdigit() else name


def export_path(scene: str, node: str, stamp: str) -> str:
    """Where a node's export goes: <the scene's folder>/comfyfarm/<scene>/<node>.<stamp>.usd.
    The stamp keeps a job that is still queued on the file it was given when the node is
    exported again."""
    folder, name = os.path.split(scene.replace("\\", "/"))
    return "/".join([folder, FOLDER, os.path.splitext(name)[0], f"{prim_name(node)}.{stamp}.usd"])


def farm_input(path: str, frames: list | None) -> str:
    """The path as the farm's form takes it: with its frames after it when it has several."""
    return f"{path} {frames[0]}-{frames[-1]}" if frames and len(frames) > 1 else path


def _stage(path: str, frames: list, fps: float):
    from pxr import Usd, UsdGeom
    os.makedirs(os.path.dirname(path), exist_ok=True)
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)             # Houdini's
    if len(frames) > 1:
        stage.SetStartTimeCode(frames[0])
        stage.SetEndTimeCode(frames[-1])
        stage.SetTimeCodesPerSecond(fps)
        stage.SetFramesPerSecond(fps)
    return stage


def write_geometry(path: str, name: str, frames: list, fps: float, points_at, counts=None, indices=None,
                   colors=None, pins=None) -> dict:
    """One Mesh at /<name> (Points, with no faces), its points as `points_at(frame)` gives them
    ((N, 3) floats): keyed on each of several frames, a plain value for one. `counts` and
    `indices` are the faces as Houdini has them, wound clockwise, which the file says
    (leftHanded), as Houdini's own USD does. `pins`, a number a point (ints or floats, as the
    attribute is), is written as a `pintoanimation` primvar a point, as Houdini's own USD
    writes a point attribute. Returns {points, faces, frames}, and `pinned` with pins.

    ExportError when the number of points changes from one frame to the next: a cache keeps
    its points (the farm reads it as one block, decision 0273)."""
    import numpy as np
    from pxr import Usd, UsdGeom, Vt
    stage = _stage(path, frames, fps)
    faces = 0 if counts is None else len(counts)
    if faces:
        prim = UsdGeom.Mesh.Define(stage, "/" + prim_name(name))
        prim.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.asarray(counts, dtype=np.int32)))
        prim.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.asarray(indices, dtype=np.int32)))
        prim.CreateOrientationAttr(UsdGeom.Tokens.leftHanded)
        prim.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)   # the polygons as they are, not a subdivision cage
    else:
        prim = UsdGeom.Points.Define(stage, "/" + prim_name(name))
    stage.SetDefaultPrim(prim.GetPrim())
    attr, number = prim.CreatePointsAttr(), None
    for frame in frames:
        points = np.ascontiguousarray(points_at(frame), dtype=np.float32).reshape(-1, 3)
        if number is None:
            number = len(points)
            if not number:
                raise ExportError("it has no points")
            if faces and int(np.max(indices)) >= number:
                raise ExportError("its faces name points it doesn't have")
        elif len(points) != number:
            raise ExportError(f"it has {number} points at frame {frames[0]} and {len(points)} at frame {frame}, and a "
                              f"cache keeps its points: export it from before the node that changes their number")
        attr.Set(Vt.Vec3fArray.FromNumpy(points), Usd.TimeCode(frame) if len(frames) > 1 else Usd.TimeCode.Default())
    if colors is not None and len(colors) == number:
        shown = prim.CreateDisplayColorPrimvar(UsdGeom.Tokens.vertex)
        shown.Set(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(colors, dtype=np.float32).reshape(-1, 3)))
    what = {"points": number, "faces": faces, "frames": len(frames)}
    if pins is not None and len(pins) == number:
        from pxr import Sdf
        pins = np.asarray(pins).reshape(-1)
        whole = pins.dtype.kind in "iub"
        primvar = UsdGeom.PrimvarsAPI(prim).CreatePrimvar(
            PINS, Sdf.ValueTypeNames.IntArray if whole else Sdf.ValueTypeNames.FloatArray, UsdGeom.Tokens.vertex)
        primvar.Set(Vt.IntArray.FromNumpy(pins.astype(np.int32)) if whole
                    else Vt.FloatArray.FromNumpy(pins.astype(np.float32)))
        what["pinned"] = int((pins >= 0.5).sum())
    stage.GetRootLayer().Save()
    return what


def write_camera(path: str, name: str, frames: list, fps: float, matrix_at, focal_at, aperture: tuple,
                 unit: float | None = None, up: str | None = None) -> dict:
    """One Camera at /<name>: its world transform (`matrix_at(frame)`, 16 numbers as Houdini
    and USD both write a matrix, acting on row vectors) and focal length keyed on each of
    several frames, its filmback (`aperture`: width, height) fixed. `unit` and `up` only when the
    source states them (a LOP's stage)."""
    from pxr import Gf, Usd, UsdGeom
    if not (aperture[0] > 0 and aperture[1] > 0):
        raise ExportError("its aperture is 0")
    stage = _stage(path, frames, fps)
    if unit:
        UsdGeom.SetStageMetersPerUnit(stage, unit)
    if up:
        UsdGeom.SetStageUpAxis(stage, up)
    cam = UsdGeom.Camera.Define(stage, "/" + prim_name(name))
    stage.SetDefaultPrim(cam.GetPrim())
    xform, focal = cam.AddTransformOp(), cam.CreateFocalLengthAttr()
    for frame in frames:
        at = Usd.TimeCode(frame) if len(frames) > 1 else Usd.TimeCode.Default()
        xform.Set(Gf.Matrix4d(*[float(v) for v in matrix_at(frame)]), at)
        mm = float(focal_at(frame))
        if not mm > 0:
            raise ExportError(f"its focal length is {mm:g} at frame {frame}")
        focal.Set(mm, at)
    cam.CreateHorizontalApertureAttr(float(aperture[0]))
    cam.CreateVerticalApertureAttr(float(aperture[1]))
    stage.GetRootLayer().Save()
    return {"frames": len(frames)}


def cameras_of(stage) -> list:
    """The cameras of a stage, as the farm's reader finds them."""
    from pxr import Usd, UsdGeom
    return [p for p in stage.Traverse(Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Camera)]


def write_stage_camera(path: str, stage, frames: list, fps: float) -> dict:
    """A stage's one camera written alone, as write_camera writes one: where it is in the world
    and its lens, at each frame, in the stage's own unit and up axis when it states them."""
    from pxr import Usd, UsdGeom
    found = cameras_of(stage)
    if not found:
        raise ExportError("its stage holds no camera")
    if len(found) > 1:
        names = ", ".join(str(p.GetPath()) for p in found[:4]) + (" ..." if len(found) > 4 else "")
        raise ExportError(f"its stage holds {len(found)} cameras ({names}): pick a LOP whose stage has the shot's "
                          f"camera alone (a Prune or an Isolate above it)")
    cam = UsdGeom.Camera(found[0])

    def lens(frame):
        return cam.GetCamera(Usd.TimeCode(frame) if len(frames) > 1 else Usd.TimeCode.Default())

    def matrix_at(frame):
        m = lens(frame).transform
        return [m[r][c] for r in range(4) for c in range(4)]
    first = lens(frames[0])
    unit = UsdGeom.GetStageMetersPerUnit(stage) if stage.HasAuthoredMetadata(UsdGeom.Tokens.metersPerUnit) else None
    up = UsdGeom.GetStageUpAxis(stage) if stage.HasAuthoredMetadata(UsdGeom.Tokens.upAxis) else None
    said = write_camera(path, found[0].GetName(), frames, fps, matrix_at, lambda f: lens(f).focalLength,
                        (first.horizontalAperture, first.verticalAperture), unit=unit, up=up)
    return dict(said, camera=str(found[0].GetPath()))


def write_stage(path: str, stage) -> dict:
    """A LOP's stage as it stands, flattened into one file: the farm reads every mesh in it a
    render would show, each under its transforms, in the unit and up axis the stage states."""
    from pxr import Usd, UsdGeom
    meshes = sum(1 for p in stage.Traverse(Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Mesh))
    clouds = sum(1 for p in stage.Traverse(Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Points))
    if not meshes and not clouds:
        raise ExportError("its stage holds no mesh and no points")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not stage.Export(path):
        raise ExportError(f"its stage couldn't be written to {path}")
    return {"meshes": meshes, "clouds": clouds}


def said(what: dict) -> str:
    """What was exported, in a few words, for the panel's message line."""
    parts = []
    for key, one, many in (("meshes", "mesh", "meshes"), ("clouds", "point cloud", "point clouds"),
                           ("points", "point", "points"), ("faces", "face", "faces"), ("frames", "frame", "frames"),
                           ("pinned", "pinned", "pinned")):
        n = what.get(key)
        if n and not (key == "frames" and n == 1):
            parts.append(f"{n:,} {one if n == 1 else many}")
    return ", ".join(parts)


# ============================================================== the host (needs Houdini)
def _hou():
    import hou   # only inside Houdini; the core above runs anywhere
    return hou


def scene_file() -> str:
    """The scene's file, which says where exports go. ExportError for a scene never saved."""
    hou = _hou()
    path = hou.hipFile.path()
    if hou.hipFile.isNewFile() or not os.path.dirname(path):
        raise ExportError("Save the scene first: the export goes into a comfyfarm folder beside it, where the farm "
                          "reads it.")
    return path


def frames_of(takes: str) -> list:
    """The frames a node is exported at: the playbar's for a cache or a camera, the current one
    for geometry."""
    hou = _hou()
    if takes not in MOVING:
        return [int(hou.frame())]
    first, last = hou.playbar.frameRange()
    return list(range(int(first), int(last) + 1))


def source_of(node):
    """(kind, node to read) for a node an input can be exported from: ('sop', the SOP), for a
    geo object its display SOP; ('camera', a camera object); ('lop', a LOP). ExportError for
    any other node."""
    category, type_name = node.type().category().name(), node.type().name()
    if category == "Sop":
        return "sop", node
    if category == "Lop":
        return "lop", node
    if category == "Object":
        if type_name.split("::")[0] == "cam":
            return "camera", node
        shown = node.displayNode() if hasattr(node, "displayNode") else None
        if shown is not None and shown.type().category().name() == "Sop":
            return "sop", shown
    raise ExportError(f"{node.path()} is a {type_name} node: select a SOP, a geo object, a camera or a LOP")


def _world(sop, frame):
    """The transform of the object a SOP is in at a frame, as a 4x4 acting on row vectors; None
    for a SOP that is in no object (a SOP network in a LOP)."""
    import numpy as np
    hou = _hou()
    obj = sop.creator()
    if obj is None or not hasattr(obj, "worldTransformAtTime"):
        return None
    m = np.array(obj.worldTransformAtTime(hou.frameToTime(frame)).asTuple(), dtype=np.float64).reshape(4, 4)
    return None if np.allclose(m, np.eye(4)) else m


def _points(sop, frame):
    """A SOP's points at a frame, in world space."""
    import numpy as np
    geo = sop.geometryAtFrame(frame)
    if geo is None:
        raise ExportError(f"it cooked no geometry at frame {frame}: {'; '.join(sop.errors()) or 'no error is given'}")
    points = np.frombuffer(geo.pointFloatAttribValuesAsString("P"), dtype=np.float32).reshape(-1, 3)
    m = _world(sop, frame)
    return points if m is None else points.astype(np.float64) @ m[:3, :3] + m[3, :3]


def topology(geo) -> tuple:
    """A SOP geometry's closed polygons as (vertex counts, point numbers), with what else it holds:
    {primitive type: how many}."""
    hou = _hou()
    counts, indices, others = [], [], {}
    for prim in geo.prims():
        if prim.type() == hou.primType.Polygon and prim.isClosed():
            vertices = prim.vertices()
            counts.append(len(vertices))
            indices.extend(v.point().number() for v in vertices)
        else:
            name = prim.type().name()
            others[name] = others.get(name, 0) + 1
    return counts, indices, others


def _pins(geo):
    """The geometry's pins, Vellum's `pintoanimation` point attribute, as Houdini holds it (an
    int, or a float), at the first frame: None when it has none."""
    import numpy as np
    hou = _hou()
    attrib = geo.findPointAttrib(PINS)
    if attrib is None:
        return None
    if attrib.size() != 1 or attrib.dataType() not in (hou.attribData.Int, hou.attribData.Float):
        raise ExportError(f"its {PINS} point attribute isn't one number a point (Vellum's is an int, 1 for a pinned "
                          f"point): fix it, or remove it if it isn't for pins")
    if attrib.dataType() == hou.attribData.Int:
        return np.frombuffer(geo.pointIntAttribValuesAsString(PINS), dtype=np.int32)
    return np.frombuffer(geo.pointFloatAttribValuesAsString(PINS), dtype=np.float32)


def export_sop(sop, path: str, frames: list, fps: float) -> dict:
    """A SOP's polygons (its points alone when it has no primitive) written as USD."""
    import numpy as np
    geo = sop.geometryAtFrame(frames[0])
    if geo is None:
        raise ExportError(f"it cooked no geometry: {'; '.join(sop.errors()) or 'no error is given'}")
    counts, indices, others = topology(geo)
    packed = sorted(n for n in others if "Packed" in n or "Alembic" in n)
    if packed:
        raise ExportError(f"it holds packed primitives ({', '.join(packed)}), as Houdini loads an Alembic or a packed "
                          f"cache: put an Unpack SOP after it and select that")
    if others and not counts:
        raise ExportError(f"it holds no polygons ({', '.join(sorted(others))}): put a Convert SOP after it and select "
                          f"that")
    colors = None
    if geo.findPointAttrib("Cd") is not None:
        colors = np.frombuffer(geo.pointFloatAttribValuesAsString("Cd"), dtype=np.float32).reshape(-1, 3)
    what = write_geometry(path, sop.name(), frames, fps, lambda frame: _points(sop, frame), counts, indices, colors,
                          _pins(geo))
    if others:
        what["left_out"] = ", ".join(f"{n} {name}" for name, n in sorted(others.items()))
    return what


def export_camera(node, path: str, frames: list, fps: float) -> dict:
    """A camera object's place in the world and its lens, written as USD. Its filmback's
    height follows its resolution and pixel aspect, as Houdini's own does."""
    hou = _hou()

    def at(name, frame):
        parm = node.parm(name)
        if parm is None:
            raise ExportError(f"it has no {name} parameter, which a camera has")
        return float(parm.evalAtFrame(frame))
    width = at("aperture", frames[0])
    height = width * at("resy", frames[0]) / (at("resx", frames[0]) * (at("aspect", frames[0]) or 1.0))
    return write_camera(path, node.name(), frames, fps,
                        lambda frame: node.worldTransformAtTime(hou.frameToTime(frame)).asTuple(),
                        lambda frame: at("focal", frame), (width, height))


def export_lop(node, path: str, takes: str, frames: list, fps: float) -> dict:
    """A LOP's stage: all of it for geometry or a cache, its one camera for a camera. A LOP
    that changes over time holds one frame at a time, so several frames can't be read off it."""
    stage = node.stage()
    if stage is None:
        raise ExportError(f"it has no stage: {'; '.join(node.errors()) or 'no error is given'}")
    if len(frames) > 1 and node.isTimeDependent():
        raise ExportError("it changes over time, and a LOP's stage holds one frame at a time: write it with a USD "
                          "ROP and browse to that file, or select the SOP or the camera object it comes from")
    if takes == "camera":
        return write_stage_camera(path, stage, frames, fps)
    return write_stage(path, stage)


def export(node, takes: str, stamp: str | None = None) -> tuple[str, dict]:
    """Export a node for an input that takes geometry, a cache or a camera. Returns (the farm's
    input: the file, with its frames when it has several; what was written). ExportError, with
    the node's path first, when it can't be."""
    hou = _hou()
    if takes not in EXPORTS:
        raise ExportError(f"A node can be exported for geometry, a cache or a camera, not for {takes}.")
    kind, source = source_of(node)
    if (kind == "camera") != (takes == "camera") and kind != "lop":
        wanted = "a camera object or a LOP with the camera" if takes == "camera" else "a SOP, a geo object or a LOP"
        raise ExportError(f"{node.path()} is {'a camera' if kind == 'camera' else 'geometry'}, and this input takes "
                          f"{'a camera' if takes == 'camera' else takes}: select {wanted}.")
    stamp = stamp or time.strftime("%y%m%d_%H%M%S")
    path, again = export_path(scene_file(), node.name(), stamp), 1
    while os.path.exists(path):         # the same second, or the same stamp given twice: never over a file
        again += 1
        path = export_path(scene_file(), node.name(), f"{stamp}_{again}")
    frames, fps = frames_of(takes), float(hou.fps())
    try:
        if kind == "sop":
            what = export_sop(source, path, frames, fps)
        elif kind == "camera":
            what = export_camera(source, path, frames, fps)
        else:
            what = export_lop(source, path, takes, frames, fps)
    except ExportError as e:
        _remove(path)
        raise ExportError(f"{node.path()} can't be exported: {e}.") from None
    except Exception:
        _remove(path)
        raise
    what.setdefault("frames", len(frames))
    kept = frames if what["frames"] > 1 else None
    return farm_input(path, kept), dict(what, path=path, node=node.path())


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
