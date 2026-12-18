"""A BVH as a Maya ASCII scene (workflows/kimodo_motion): the skeleton as joints, each channel as an animation curve
keyed on every frame, so Maya opens or imports the motion with nothing installed. Maya has no BVH importer of its
own, and FBX needs Autodesk's SDK, which can't be installed from PyPI: a .ma is plain text Maya reads everywhere.

The standard library only, so the farm's tests read it with no GPU and no Kimodo, and the run imports it as is.

What it keeps of the BVH:

  - every joint, named as the BVH names it (a name Maya can't take, such as one with a space, gets underscores), at
    its OFFSET from its parent, with no joint orient: the BVH's rest pose is the joints' zero pose;
  - each joint's rotation order from its CHANNELS: Zrotation Yrotation Xrotation turns about X first, then Y, then Z,
    which Maya calls xyz;
  - each channel's value on each frame, keyed from the first frame the job asked for, at the BVH's frame rate;
  - the rest pose keyed on the frame before (1000 for a motion from 1001): every rotation 0, every joint at its
    OFFSET. HumanIK characterises a skeleton in the pose it is in, so that frame is where the artist does it (the
    T-pose by default); the playback range starts after it;
  - the BVH's unit, centimetres for Kimodo's: Maya converts on import into a scene of another unit.

End sites are not joints. A BVH with a value that isn't a number (NaN, inf) is refused: Maya would draw those joints
nowhere, so bones come and go (decision 0357).

Rotations are Euler-filtered, as Maya's Euler filter does: of the angles that give a frame's rotation (each plus or
minus 360, and the other solution, first + 180, 180 - second, third + 180, in the channels' order), the ones nearest
the frame before, from the rest pose's zeros on. A BVH writes each frame's angles alone, so a forearm near a turn
flips from 175 to -6 degrees between two frames, and Maya's curves spin the joint through every frame between."""

from __future__ import annotations

import math
import re

# Maya's names for a frame rate (currentUnit -t). Another whole rate is "<n>fps", which Maya 2017 and later know.
TIME_UNITS = {15: "game", 24: "film", 25: "pal", 30: "ntsc", 48: "show", 50: "palf", 60: "ntscf"}
AXES = "XYZ"
ATTR = {"Xposition": "tx", "Yposition": "ty", "Zposition": "tz",
        "Xrotation": "rx", "Yrotation": "ry", "Zrotation": "rz"}
ORDERS = ["xyz", "yzx", "zxy", "xzy", "yxz", "zyx"]     # Maya's rotateOrder values, in its enum's order


class BvhError(ValueError):
    """The BVH can't be read: what is wrong with it."""


class Joint:
    def __init__(self, name: str, parent: "Joint | None"):
        self.name, self.parent = name, parent
        self.offset = (0.0, 0.0, 0.0)
        self.channels: list[str] = []
        self.column = 0                 # its first channel's column in a frame's line


class Bvh:
    def __init__(self, joints: list[Joint], frames: list[list[float]], frame_time: float):
        self.joints, self.frames, self.frame_time = joints, frames, frame_time

    @property
    def fps(self) -> float:
        return 1.0 / self.frame_time


def read(text: str) -> Bvh:
    """A BVH's hierarchy and motion."""
    tokens = text.split()
    i, joints, stack, column = 0, [], [], 0

    def take() -> str:
        nonlocal i
        if i >= len(tokens):
            raise BvhError("the file ends in the middle of its hierarchy")
        i += 1
        return tokens[i - 1]

    if take() != "HIERARCHY":
        raise BvhError("it doesn't start with HIERARCHY: it isn't a BVH")
    while True:
        word = take()
        if word in ("ROOT", "JOINT"):
            if word == "ROOT" and stack:
                raise BvhError("a ROOT inside another joint")
            joint = Joint(take(), stack[-1] if stack else None)
            joints.append(joint)
            stack.append(joint)
            if take() != "{":
                raise BvhError(f"no {{ after {word} {joint.name}")
        elif word == "End":
            take()                                          # Site
            depth = 0
            while True:
                t = take()
                depth += t == "{"
                depth -= t == "}"
                if depth == 0 and t == "}":
                    break
        elif word == "OFFSET":
            stack[-1].offset = tuple(float(take()) for _ in range(3))
        elif word == "CHANNELS":
            n = int(take())
            stack[-1].channels = [take() for _ in range(n)]
            for c in stack[-1].channels:
                if c not in ATTR:
                    raise BvhError(f"{stack[-1].name} has a channel BVH doesn't have: {c}")
            stack[-1].column = column
            column += n
        elif word == "}":
            stack.pop()
        elif word == "MOTION":
            break
        else:
            raise BvhError(f"unexpected {word!r} in the hierarchy")
    if stack:
        raise BvhError("the hierarchy's braces don't close")
    if not joints:
        raise BvhError("it has no joints")
    if take() != "Frames:":
        raise BvhError("no Frames: after MOTION")
    count = int(take())
    if (take(), take()) != ("Frame", "Time:"):
        raise BvhError("no Frame Time: after Frames:")
    frame_time = float(take())
    if frame_time <= 0:
        raise BvhError(f"its Frame Time is {frame_time}")
    values = [float(t) for t in tokens[i:]]
    if not all(math.isfinite(v) for v in values):
        raise BvhError("its motion has values that aren't numbers (NaN or infinite)")
    if len(values) != count * column:
        raise BvhError(f"it says {count} frames of {column} channels, and has {len(values)} values")
    frames = [values[f * column:(f + 1) * column] for f in range(count)]
    return Bvh(joints, frames, frame_time)


def rotate_order(channels: list[str]) -> int:
    """Maya's rotateOrder for a joint's rotation channels as BVH lists them: BVH applies them from the last listed to
    the first (Z Y X turns about X first), Maya names an order by the first axis turned."""
    axes = "".join(c[0].lower() for c in channels if c.endswith("rotation"))
    if len(axes) != 3:
        return 0
    return ORDERS.index(axes[::-1])


def time_unit(fps: float) -> str:
    whole = round(fps)
    if abs(fps - whole) > 1e-3:
        raise BvhError(f"Maya has no frame rate of {fps:g}: use a whole number of frames a second")
    return TIME_UNITS.get(whole) or f"{whole}fps"


def maya_name(name: str, taken: set) -> str:
    n = re.sub(r"[^A-Za-z0-9_]", "_", name) or "joint"
    if n[0].isdigit():
        n = "_" + n
    base, k = n, 1
    while n in taken:
        k += 1
        n = f"{base}{k}"
    taken.add(n)
    return n


def _num(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _nearest(v: float, ref: float) -> float:
    return v + 360.0 * round((ref - v) / 360.0)


def euler_filter(rows: list[tuple[float, float, float]], first=(0.0, 0.0, 0.0)) -> list[tuple[float, float, float]]:
    """Three rotation channels' values, frame by frame in the channels' order, each frame as near the one before
    (`first` before the first) as an equal rotation can be."""
    out, prev = [], tuple(first)
    for a, b, c in rows:
        best = None
        for x, y, z in ((a, b, c), (a + 180.0, 180.0 - b, c + 180.0)):
            cand = (_nearest(x, prev[0]), _nearest(y, prev[1]), _nearest(z, prev[2]))
            cost = sum(abs(p - q) for p, q in zip(cand, prev))
            if best is None or cost < best[0]:
                best = (cost, cand)
        prev = best[1]
        out.append(prev)
    return out


def write(bvh: Bvh, start: int = 1001, unit: str = "centimeter", notes: str = "") -> str:
    """The Maya ASCII scene of a BVH, keyed from frame `start`, its rest pose on the frame before."""
    tu = time_unit(bvh.fps)
    taken: set = set()
    names = {id(j): maya_name(j.name, taken) for j in bvh.joints}
    end = start + max(len(bvh.frames), 1) - 1
    out = ["//Maya ASCII 2022 scene", "//Codeset: UTF-8", 'requires maya "2022";',
           f"currentUnit -l {unit} -a degree -t {tu};"]
    if notes:
        out.append(f'fileInfo "comfyfarm" "{_escape(notes)}";')
    for j in bvh.joints:
        parent = f' -p "{names[id(j.parent)]}"' if j.parent else ""
        out.append(f'createNode joint -n "{names[id(j)]}"{parent};')
        out.append(f'\tsetAttr ".t" -type "double3" {" ".join(_num(v) for v in j.offset)} ;')
        order = rotate_order(j.channels)
        if order:
            out.append(f'\tsetAttr ".ro" {order};')
    curves = []
    for j in bvh.joints:
        values = {k: [frame[j.column + k] for frame in bvh.frames] for k in range(len(j.channels))}
        turns = [k for k, ch in enumerate(j.channels) if ch.endswith("rotation")]
        if len(turns) == 3:
            filtered = euler_filter(list(zip(*(values[k] for k in turns))))
            for n, k in enumerate(turns):
                values[k] = [row[n] for row in filtered]
        for k, channel in enumerate(j.channels):
            attr = ATTR[channel]
            node = f"{names[id(j)]}_{attr}"
            kind = "animCurveTA" if attr.startswith("r") else "animCurveTL"
            rest = j.offset[AXES.index(channel[0])] if attr.startswith("t") else 0.0
            keys = " ".join([f"{start - 1} {_num(rest)}"] +
                            [f"{start + f} {_num(v)}" for f, v in enumerate(values[k])])
            count = len(bvh.frames) + 1
            out.append(f'createNode {kind} -n "{node}";')
            out.append(f'\tsetAttr -s {count} ".ktv[0:{count - 1}]" {keys};')
            curves.append((node, names[id(j)], attr))
    for node, joint, attr in curves:
        out.append(f'connectAttr "{node}.o" "{joint}.{attr}";')
    # The frame range, as Maya keeps it in its own files: a script node run when the scene is opened.
    out.append('createNode script -n "sceneConfigurationScriptNode";')
    out.append(f'\tsetAttr ".b" -type "string" "playbackOptions -min {start} -max {end} -ast {start} -aet {end} ";')
    out.append('\tsetAttr ".st" 6;')
    out.append("// End of the farm's scene")
    return "\n".join(out) + "\n"


def _escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
