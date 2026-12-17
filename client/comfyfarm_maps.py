"""A texture job's maps (CHORD, Tatami) as a DCC reads them: which map is which (its role in a
material), whether its files are UDIM tiles or frames, and a name for what is made of them. Houdini's
material (houdini/comfyfarm_material.py, decision 0340) and Mari's channels read the same maps the
same way, so the rules live here, once. Standard library only: no DCC.
"""

from __future__ import annotations

import os
import re

# A map's role from its TEX channel's letters (color01, nrm02 ...) or a map's own name.
CHANNELS = {"color": "basecolor", "diff": "basecolor", "nrm": "normal", "bmp": "height", "dsp": "height",
            "spcr": "roughness", "rgh": "roughness", "metal": "metalness", "ao": "ao"}
NAMES = {"basecolor": "basecolor", "base_color": "basecolor", "albedo": "basecolor", "diffuse": "basecolor",
         "normal": "normal", "height": "height", "bump": "height", "displacement": "height",
         "roughness": "roughness", "metalness": "metalness", "metallic": "metalness", "ao": "ao",
         "occlusion": "ao"}
ORDER = ("basecolor", "roughness", "metalness", "normal", "height", "ao")


def role_of(channel: str) -> str | None:
    """'color01' -> 'basecolor', 'nrm02' -> 'normal', 'normal' -> 'normal'; None: not a map a
    material takes."""
    name = (channel or "").lower()
    if name in NAMES:
        return NAMES[name]
    m = re.match(r"([a-z]+)\d+", name)
    return CHANNELS.get(m.group(1)) if m else None


def numbered_by(item: dict) -> str | None:
    """What the number in a map's pattern is: 'udim', 'frame', or None for one file. The TEX
    names end .<UDIM>.<frame>.exr, so which of the two is the pattern's says it; a name of
    another kind is read as UDIM tiles when its numbers are UDIMs (1001 to 1999)."""
    base = os.path.basename(item["path"])
    if not re.search(r"%0?\d*d", base):
        return None
    if re.search(r"%0?\d*d\.\d+\.[^.]+$", base):
        return "udim"
    if re.search(r"\.\d+\.%0?\d*d\.[^.]+$", base):
        return "frame"
    first = item.get("first") or 0
    return "udim" if 1001 <= first <= 1999 else "frame"


def material_name(job: dict, items: list) -> str:
    """The material's node name: the maps' folder (<source>.chord_v001 -> source_chord_v001),
    else the job's short id."""
    folder = os.path.basename(os.path.dirname(items[0]["path"])) if items else ""
    return re.sub(r"\W", "_", folder or f"job_{job.get('short_id', '')}").strip("_") or "material"


def has_maps(job: dict) -> bool:
    """The job wrote texture maps: the panel offers a material for it."""
    return bool((job.get("outputs") or {}).get("maps"))
