"""Mari side of the AI farm: the panel's host adapter, a texture job's maps as Mari channels, and a
shader that reads them (decision 0350).

Install: each artist runs `python3 <share>/client/mari/install_for_me.py` once, which writes a
start-up script into their Mari Scripts folder (~/Mari/Scripts, Documents\\Mari\\Scripts on Windows)
putting the shared client and this folder on Mari's Python path. An AI Farm menu then opens the panel
(a Mari palette) and imports a job by its id.

Artist workflow: the same form as in Nuke and Houdini. "From selected" takes the images selected in
Mari's Image Manager. When a texture job (CHORD, Tatami) is done:

  Import outputs        each map becomes a channel of the current object, named <maps' folder>_<role>
                        (rock_diffuse_chord_v001_basecolor), its UDIM tiles imported onto the object's
                        patches of the same number. A still or frames open in the Image Manager.
  Import material > Arnold Standard Surface | USD Preview Surface
                        the same channels, and a shader of that kind reading them, made current:

    basecolor (color01) -> Diffuse/Base Color    roughness (spcr01) -> Specular Roughness / Roughness
    normal (nrm02)      -> Normal Map / Normal   metalness (metal01) -> Metalness / Metallic
    height (bmp02)      -> Displacement          ao (ao01)           -> a channel, not connected

The maps are linear EXRs: the colour map's channel is read as scene linear (ACEScg), the others Raw,
so Mari doesn't convert them. A map whose channel is already on the object is used as it is, not
imported again. A tile the object has no patch for is left out, and said.

Which map is which, and UDIM or frames, are the same rules as Houdini's material (client/comfyfarm_maps.py).

Layout of this file:
  the core     what to make: channels' names, Mari's path templates, tiles, sizes, which shader input
               takes which map, the words for the panel (unit-tested, no Mari)
  the host     what the panel calls (comfyfarm_panel.load_host), making channels and shaders, and the
               menu commands (needs Mari)
"""

from __future__ import annotations

import os
import re
import struct

import comfyfarm_client as farm
from comfyfarm_maps import ORDER, has_maps, material_name, numbered_by, role_of
from comfyfarm_picture import frame_file

# What the panel calls this DCC's things (the host adapter, comfyfarm_panel.load_host).
LOAD_LABEL = "Import outputs"
AUTO_LOAD_LABEL = "Import the outputs when my jobs finish"
SELECT_TIP = "Image Manager image's file"
DEFAULT_INPUT = "path"       # a texture artist's input is a file, as in Nuke (decision 0297)

# The panel's job menu: a shader of each kind Mari has for the renders Rodeo makes. The words after the
# key are how Mari names the shader type, letters and digits only and lower case, in the order tried.
ENGINES = (("arnold", "Arnold Standard Surface", ("arnoldstandardsurface", "aistandardsurface")),
           ("usd", "USD Preview Surface", ("usdpreviewsurface", "usdpreview")))
ACTIONS = tuple((key, f"Import material/{label}") for key, label, _types in ENGINES)
# Each map's shader input, as each shader may name it (letters and digits only, lower case), in the order tried.
INPUTS = {"basecolor": ("basecolor", "diffusecolor", "diffusecolour", "color", "diffuse"),
          "roughness": ("specularroughness", "roughness"),
          "metalness": ("metalness", "metallic"),
          "normal": ("normalmap", "normal"),
          "height": ("displacementmap", "displacement", "bumpmap", "bump"),
          "ao": ("ambientocclusion", "occlusion")}
SCALAR = ("roughness", "metalness", "height", "ao")          # one value a pixel
# The farm's maps are ACEScg: the colour map's channel reads them as that, by whichever name this OCIO
# config gives it (the farm's own calls it acescg, ACES's ACES - ACEScg).
SCENE_LINEAR = ("acescg", "aces - acescg", "utility - linear - ap1", "lin_ap1", "scene_linear")
DEPTH = 16                    # the maps are half-float EXRs
SIZES = (256, 512, 1024, 2048, 4096, 8192, 16384, 32768)     # what a Mari channel can be
DEFAULT_SIZE = 2048           # when a map's size can't be read: Tatami's own


# ============================================================== the core (no Mari)
def _letters(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def mari_template(item: dict) -> str:
    """A map's files as Mari imports them: always a $UDIM template where the name has a tile, since Mari puts an
    image on a patch only through one (a plain path with tiles is refused, and imports nothing without them; Peter's
    test in Mari 7.1, 17 December). Tiles: the pattern's number. One file or a map with frames (its first frame: a
    channel holds one texture): the tile in its name, .1001. -> .$UDIM.; a name with none, the path itself."""
    by = numbered_by(item)
    if by == "udim":
        return re.sub(r"%0?\d*d", "$UDIM", item["path"])
    path = frame_file(item["path"], int(item.get("first") or 1)) if by == "frame" else item["path"]
    folder, name = os.path.split(path)
    name = re.sub(r"(?<=[._])1\d{3}(?=[._])", "$UDIM", name, count=1)
    return f"{folder}/{name}" if folder else name


def tiles_of(item: dict) -> list[int]:
    """The UDIM tiles a map has: first to last for tiles, else the one tile 1001 (a texture without
    tiles is the 0-1 square)."""
    if numbered_by(item) == "udim":
        first = int(item.get("first") or 1001)
        return list(range(first, int(item.get("last") or first) + 1))
    return [1001]


def first_file(item: dict) -> str:
    """The map's first file, to read its size from."""
    template = mari_template(item)
    return template.replace("$UDIM", str(tiles_of(item)[0]))


def image_size(path: str) -> tuple[int, int] | None:
    """(width, height) of an EXR (its data window) or a PNG, from its header; None: neither, or unreadable."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            if head == b"\x89PNG\r\n\x1a\n":
                f.read(8)                                   # IHDR's length and type
                return struct.unpack(">II", f.read(8))
            if head[:4] != b"\x76\x2f\x31\x01":
                return None
            while True:
                name = _cstring(f)
                if not name:
                    return None
                kind, size = _cstring(f), struct.unpack("<i", f.read(4))[0]
                if name == b"dataWindow" and kind == b"box2i":
                    x0, y0, x1, y1 = struct.unpack("<iiii", f.read(16))
                    return x1 - x0 + 1, y1 - y0 + 1
                f.seek(size, os.SEEK_CUR)
    except (OSError, struct.error):
        return None


def _cstring(f) -> bytes | None:
    out = bytearray()
    while len(out) < 256:
        c = f.read(1)
        if not c:
            return None
        if c == b"\0":
            return bytes(out)
        out += c
    return None


def channel_size(size: tuple[int, int] | None) -> int:
    """The channel's size for a map of this size: the smallest Mari size that holds it, so no detail is
    lost (2048 for a 2048 map, 4096 for a 3000 one), at most 32768; 2048 when the size is unknown."""
    if not size:
        return DEFAULT_SIZE
    edge = max(size)
    return next((s for s in SIZES if s >= edge), SIZES[-1])


def plan(job: dict, udims: list[int] | None = None, size_of=None) -> dict:
    """What Mari makes of a finished texture job: {name, maps: {role: {channel, template, tiles, missing,
    size, shape, stretch, colour, scalar, item}}, skipped: [(item, why)]}. `shape`: the map's (width, height);
    `stretch`: it isn't square, so it is stretched onto the square patch after the import (see _stretch).
    `udims`: the current object's patches; a tile it has none for is `missing`, a map with no tile on it is
    skipped. A second map of a role is skipped."""
    if job.get("status") != "done":
        return {"name": "", "maps": {}, "skipped": []}
    size_of = size_of or image_size
    items = [i for i in farm.outputs_of(job) if i["kind"] == "map"]
    name = material_name(job, items)
    maps, skipped = {}, []
    for item in items:
        role = role_of(item["name"])
        if role is None:
            skipped.append((item, "no channel of a material takes it"))
            continue
        if role in maps:
            skipped.append((item, f"{maps[role]['item']['name']} is already the {role}"))
            continue
        tiles = tiles_of(item)
        on = [t for t in tiles if udims is None or t in udims]
        if not on:
            skipped.append((item, f"the object has no patch for its {_tiles_text(tiles)}"))
            continue
        shape = size_of(first_file(item))
        maps[role] = {"channel": f"{name}_{role}", "template": mari_template(item), "tiles": on,
                      "missing": [t for t in tiles if t not in on], "size": channel_size(shape),
                      "shape": shape, "stretch": bool(shape) and shape[0] != shape[1],
                      "colour": role == "basecolor", "scalar": role in SCALAR, "item": item}
    return {"name": name, "maps": {r: maps[r] for r in ORDER if r in maps}, "skipped": skipped}


def _tiles_text(tiles: list[int]) -> str:
    return f"tile {tiles[0]}" if len(tiles) == 1 else f"tiles {tiles[0]}-{tiles[-1]}"


def pick(names: list[str], wanted: tuple) -> str | None:
    """The first of `names` (Mari's, as it spells them) that is one of `wanted` (letters and digits, lower
    case), in `wanted`'s order; None: none of them."""
    by = {_letters(n): n for n in names}
    for w in wanted:
        if w in by:
            return by[w]
    # Then a name that only adds a word to one of them ('BaseColorInput', 'inputs:normal'), for the longer,
    # unambiguous ones: 'color' alone would find 'SubsurfaceColor'.
    for w in wanted:
        if len(w) >= 6:
            found = [n for key, n in by.items() if key.startswith(w) or key.endswith(w)]
            if len(found) == 1:
                return found[0]
    return None


def shader_type(available: list[str], engine: str) -> str | None:
    """Which of Mari's standalone shader types (shaderStandaloneTypeList, 'Lighting/Standalone/...' or a
    plain name) is this engine's; None: this Mari has none."""
    wanted = next((types for key, _label, types in ENGINES if key == engine), ())
    by_last = {_letters(t.rsplit("/", 1)[-1]): t for t in available}
    return next((by_last[w] for w in wanted if w in by_last), None)


def engine_label(engine: str) -> str:
    return next((label for key, label, _types in ENGINES if key == engine), engine)


def tiles_note(maps: dict) -> str:
    """The tiles left out because the object has no patch for them, in a sentence; '' when none were."""
    missing = sorted({t for m in maps.values() for t in m.get("missing") or []})
    if not missing:
        return ""
    left = "it was" if len(missing) == 1 else "they were"
    return f" The object has no patch for {_tiles_text(missing)}: {left} left out."


def material_text(job: dict, result: dict) -> str:
    """What Import material did, for the panel's message line and the menu's dialog."""
    short = job.get("short_id")
    if job.get("status") != "done":
        return f"Job {short} has no finished maps ({job.get('status')})."
    if result.get("why"):
        return f"{short}: no material was made. {result['why']}"
    shader = result.get("shader") or ""
    made_channels = [n for n, made in result.get("channels") or [] if made]
    kept = [n for n, made in result.get("channels") or [] if not made]
    if result.get("made"):
        text = f"{short}: made the {engine_label(result.get('engine', ''))} shader {shader}"
        wired = result.get("wired") or []
        if wired:
            text += ", reading " + farm._listed(wired)
        text += "."
    else:
        text = f"{short}: the shader {shader} was already there"
        wired = result.get("wired") or []
        text += f"; plugged in {farm._listed(wired)} and made it current." if wired else "; made it current."
    if made_channels:
        text += f" New channels: {farm._listed(made_channels)}."
    if kept:
        text += f" Already on the object, used as they are: {farm._listed(kept)}."
    if result.get("unwired"):
        text += (f" Not connected (the shader has no input for {farm._listed(result['unwired'])}): "
                 "the channels are there.")
        if result.get("inputs"):
            text += f" Its inputs: {', '.join(result['inputs'])}."
    if result.get("made") and "height" in (result.get("wired") or []):
        text += " The height map drives displacement: check its scale for the asset."
    text += tiles_note(result.get("maps") or {})
    if result.get("skipped"):
        text += " Left out: " + "; ".join(f"{i['name']} ({why})" for i, why in result["skipped"]) + "."
    return text


# ============================================================== the host (needs Mari)
def _mari():
    import mari   # only inside Mari; the core above runs anywhere
    return mari


class _Refused(Exception):
    """Mari can't take the maps; the text is why, for the artist."""


def _object():
    """The current object, which the channels go onto."""
    mari = _mari()
    if mari.projects.current() is None:
        raise _Refused("Open a Mari project first: the maps become channels of its current object.")
    geo = mari.geo.current()
    if geo is None:
        raise _Refused("Select an object in the project first: the maps become its channels.")
    return geo


def _udims(geo) -> list[int]:
    return [p.udim() for p in geo.patchList()]


def _colour(channel, m: dict) -> None:
    """The colour map read as scene linear, the data maps Raw: Mari mustn't convert either."""
    mari = _mari()
    config = channel.colorspaceConfig()
    native = mari.ColorspaceConfig.COLORSPACE_STAGE_NATIVE
    if m["colour"]:
        name = pick(config.availableColorspaces(native), tuple(_letters(s) for s in SCENE_LINEAR))
        if name:
            config.setColorspace(native, name)
        config.setRaw(False)
    else:
        config.setRaw(True)
    config.setScalar(m["scalar"])
    channel.setColorspaceConfig(config)


def _import(channel, m: dict) -> None:
    """The map's files into the channel as a new layer, each tile onto the patch of its number (Mari reads the
    $UDIM template; a tile the object has no patch for is not read), scaled to the channel's size. Mari says
    nothing when it reads no file, so the layers are counted: none added, and the artist is told."""
    mari = _mari()
    before = len(channel.layerList())
    channel.importImages(m["template"], mari.ImageSet.SCALE_THE_IMAGE)
    if len(channel.layerList()) == before:
        raise _Refused(f"Mari read no image from {m['template']}: check the file is there and readable")
    if m.get("stretch"):
        _stretch(channel.layerList()[0], m)


def _qsize(w: int, h: int):
    try:
        from PySide6.QtCore import QSize
    except ImportError:
        from PySide2.QtCore import QSize
    return QSize(w, h)


def _first(opened):
    """mari.images.open gives a list of images; older Mari versions gave the image."""
    return opened[0] if isinstance(opened, (list, tuple)) else opened


def _stretch(layer, m: dict) -> None:
    """A map that isn't square onto the new layer's square patches. Mari's import leaves such a patch empty
    (a 480 x 640 Tatami map came in black, Peter's Mari 7.1, 17 December), so each tile is opened, stretched
    to the patch, given the patch's bit depth (copyFrom needs both to match) and copied in."""
    mari = _mari()
    w, h = m["shape"]
    for udim in m["tiles"]:
        target = layer.imageSet().image(udim)
        image = None
        try:
            image = _first(mari.images.open(m["template"].replace("$UDIM", str(udim))))
            image.resize(_qsize(*target.size()))
            image.convertDepth(target.depth())
            target.copyFrom(image)
        except Exception as e:  # noqa: BLE001 - Mari raises ValueError and RuntimeError alike
            raise _Refused(f"the map is {w} x {h} and Mari's patches are square; Mari could not stretch it onto "
                           f"patch {udim} ({e}). Make the texture square, or import it by hand") from e
        finally:
            if image is not None:
                try:
                    image.close()           # out of the Image Manager again: it was only the source
                except Exception:   # noqa: BLE001
                    pass


def _imported(channel) -> bool:
    """The channel holds an import: more than the empty layer Mari makes it with."""
    return len(channel.layerList()) > 1


def _channel(geo, m: dict):
    """The map's channel on the object: (channel, True) imported now, (channel, False) already there with its
    import. A channel of that name with nothing imported (an import that failed) gets the import now."""
    found = None
    try:
        found = geo.findChannel(m["channel"])
    except Exception:   # noqa: BLE001 - Mari raises for a name it hasn't
        found = None
    if found is not None and _imported(found):
        return found, False
    channel = found if found is not None else geo.createChannel(m["channel"], m["size"], m["size"], DEPTH)
    _colour(channel, m)
    _import(channel, m)
    return channel, True


def _channels(job: dict) -> tuple:
    geo = _object()
    p = plan(job, _udims(geo))
    if not p["maps"]:
        raise _Refused("None of the job's maps fits the object." + (
            " " + "; ".join(f"{i['name']}: {why}" for i, why in p["skipped"]) if p["skipped"] else ""))
    made = {}
    for role, m in list(p["maps"].items()):
        try:
            made[role] = _channel(geo, m)
        except _Refused as e:           # one map Mari can't read: said, the others still come in
            p["skipped"].append((m["item"], str(e)))
            del p["maps"][role]
    if not made:
        raise _Refused("Mari imported none of the maps. " + "; ".join(f"{i['name']}: {why}" for i, why in p["skipped"]))
    return geo, p, made


def _open_image(item: dict) -> None:
    """A still, or a sequence's first frame, into the Image Manager (a reference to paint from)."""
    path = frame_file(item["path"], int(item.get("first") or 1)) if item["kind"] == "frames" else item["path"]
    _mari().images.open(path)


def import_outputs(job: dict, near: str | None = None) -> dict:
    """Import outputs: each map of a texture job a channel of the current object (its tiles on the object's
    patches); a still or frames into the Image Manager. Returns {nodes, imported: [output], skipped: [(output,
    why)]} (comfyfarm_client.outputs_of's items): comfyfarm_client.import_text says it in words. `near` isn't
    used: Mari has no node to put anything beside."""
    result = {"nodes": [], "imported": [], "skipped": []}
    if job.get("status") != "done":
        return result
    items = farm.outputs_of(job)
    maps = [i for i in items if i["kind"] == "map"]
    if maps:
        try:
            _geo, p, made = _channels(job)
        except _Refused as e:
            result["skipped"] += [(i, str(e)) for i in maps]
        else:
            for role, (channel, _new) in made.items():
                result["nodes"].append(channel)
                result["imported"].append(p["maps"][role]["item"])
            result["skipped"] += p["skipped"]
            note = tiles_note(p["maps"]).strip()
            if note:
                log(f"[comfyfarm] {job.get('short_id')}: {note}")
    for item in items:
        if item["kind"] == "map":
            continue
        if item["kind"] in ("image", "frames") and item["ext"] in farm.IMAGES:
            try:
                _open_image(item)
            except Exception as e:   # noqa: BLE001 - one image Mari refuses must not stop the others
                result["skipped"].append((item, f"Mari couldn't open it: {farm.error_text(e)}"))
                continue
            result["imported"].append(item)
        else:
            result["skipped"].append((item, f"Mari has nothing to read a .{item['ext']} file" if item["ext"]
                                      else "Mari has nothing to read it"))
    return result


def make_material(job: dict, where: str) -> dict:
    """Import material: the job's maps as channels of the current object (as Import outputs) and a shader
    of the engine `where` names reading them, made current. A shader of that name already there is made
    current, not made again. Returns {made, shader, engine, wired, unwired, channels: [(name, made)], maps,
    skipped} or {why}."""
    if job.get("status") != "done":
        return {}
    try:
        geo = _object()
        kind = shader_type(list(geo.shaderStandaloneTypeList()), where)
        if kind is None:
            raise _Refused(f"This Mari has no {engine_label(where)} shader.")
        geo, p, made = _channels(job)
    except _Refused as e:
        return {"why": str(e)}
    name = f"{p['name']}_{where}"
    result = {"engine": where, "shader": name, "maps": p["maps"], "skipped": p["skipped"],
              "channels": [(ch.name(), new) for ch, new in made.values()], "wired": [], "unwired": []}
    shader = None
    try:
        shader = geo.findShader(name)
    except Exception:   # noqa: BLE001 - Mari raises for a name it hasn't
        shader = None
    if shader is None:
        shader = geo.createStandaloneShader(name, kind)
        result["made"] = True
    # Plugged in every time, a shader already there too: one made by an earlier import (before its channels
    # held pixels, say) was otherwise left empty (Peter's Mari 7.1, 17 December).
    inputs = list(shader.inputNameList())
    for role, (channel, _new) in made.items():
        port = pick(inputs, INPUTS.get(role, ()))
        if port is None:
            result["unwired"].append(role)
            continue
        try:
            shader.setInput(port, channel)
        except Exception as e:  # noqa: BLE001 - Mari raises ValueError and RuntimeError alike
            result["unwired"].append(role)
            log(f"AI Farm: Mari refused {channel.name()} on {name}'s {port}: {e}")
            continue
        result["wired"].append(role)
    if result["unwired"]:
        result["inputs"] = inputs
        log(f"AI Farm: {name}'s inputs are {', '.join(inputs)}")
    geo.setCurrentShader(shader)
    return result


def log(text: str) -> None:
    print(text)


# ---------------------------------------------------------------- the panel's other calls
def selected_sequences(one_frame: bool = False) -> list[tuple[str, str]]:
    """From selected: the images selected in the Image Manager, by their files, as (name, path)."""
    found = []
    for image in _mari().images.selected():
        try:
            path = image.filePath()
        except Exception:   # noqa: BLE001 - an image made in Mari has no file
            path = ""
        if path:
            found.append((os.path.basename(path), path.replace("\\", "/")))
    return found


def selection_hint(label: str) -> str:
    return f"Select an image in the Image Manager (one with a file) for {label}, or browse to it."


def browse_sequence() -> str | None:
    return _mari().utils.getOpenFileName(None, "AI Farm input") or None


def browse_folder() -> str | None:
    return _mari().utils.getExistingDirectory(None, "AI Farm output folder") or None


MATERIAL_ACTIONS = ACTIONS


# ---------------------------------------------------------------- menu and palette
PALETTE = "AI Farm"
MENU = "MainWindow/AI Farm"
_palette = None


def show_panel():
    """Open the AI Farm panel as a Mari palette (dockable like any), or bring it to the front."""
    global _palette
    mari = _mari()
    if _palette is None:
        import comfyfarm_panel
        _palette = mari.palettes.create(PALETTE, comfyfarm_panel.ComfyFarmPanel())
    _palette.showInFront()
    return _palette


def _job_by_id(title: str) -> dict | None:
    """Ask for a job id; the job, or None (cancelled, or said why)."""
    from comfyfarm_panel import QtWidgets
    job_id, ok = QtWidgets.QInputDialog.getText(None, "AI Farm", title)
    if not ok or not job_id.strip():
        return None
    try:
        return farm.get(job_id.strip())
    except farm.FarmError as e:
        _say(str(e))
        return None


def _say(text: str) -> None:
    from comfyfarm_panel import QtWidgets
    QtWidgets.QMessageBox.information(None, "AI Farm", text)


def load_job() -> None:
    """Menu command: a finished job's outputs imported, by its id."""
    job = _job_by_id("AI Farm job id")
    if job is None:
        return
    if job["status"] != "done":
        _say(farm.describe(job))
        return
    _say(farm.import_text(job, import_outputs(job)))


def material_job() -> None:
    """Menu command: a finished texture job's maps as channels and a shader, by its id."""
    from comfyfarm_panel import QtWidgets
    job = _job_by_id("AI Farm texture job id (CHORD, Tatami)")
    if job is None:
        return
    if job["status"] != "done" or not has_maps(job):
        _say(farm.describe(job) if job["status"] != "done" else f"Job {job['short_id']} wrote no texture maps.")
        return
    labels = [label for _key, label, _types in ENGINES]
    label, ok = QtWidgets.QInputDialog.getItem(None, "AI Farm: import material", "Which shader?", labels, 0, False)
    if not ok:
        return
    where = ENGINES[labels.index(label)][0]
    _say(material_text(job, make_material(job, where)))


COMMANDS = (("Open panel", "show_panel"),
            ("Import a finished job's outputs...", "load_job"),
            ("Import a texture job's material...", "material_job"))


_menu_installed = False


def install_menu() -> None:
    """The AI Farm menu in Mari's menu bar (a start-up script calls it). Once a session: the user Scripts folder's
    script and the startup folder's may both be there."""
    global _menu_installed
    if _menu_installed:
        return
    _menu_installed = True
    mari = _mari()
    for label, call in COMMANDS:
        script = f"import comfyfarm_mari; comfyfarm_mari.{call}()"
        try:
            action = mari.actions.create(f"/AI Farm/{label}", script)
        except Exception:   # noqa: BLE001 - a Mari that wants plain names
            action = mari.actions.create(label, script)
        mari.menus.addAction(action, MENU)
