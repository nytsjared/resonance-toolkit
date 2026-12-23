"""The game's colour grading at the display stage: the table `grading_table` builds, as an image the compositor reads.

The compositor group `WW_GameTonemap` looks the display curve's output up in a 32 x 32 x 32 table when its input
`Use Grading LUT` is on. The table is the image `WW_GradingLUT` (1024 x 32, float, Non-Color, packed into the user's
file) on the group's Image node `GL Table`. The switch is turned on only together with an assigned image: with no image
the group reads black, so a copy of the group added later (an effect added by hand) is given the table as soon as
the scene updates, and when a file opens, as long as something reads it (the mode wants a grade, or a switch was
turned on by hand).

Which table, by the Grading mode (`ww_map_grading_mode`):

* Game: a map's own grade at the hour; with no map imported (a character scene) the plain display curve, the switch
  off, exactly the curve without any grading;
* Custom: a colour table picked from the export (`Scene/LUT`) at a chosen strength, with the map's other grading
  settings; it stays when the hour changes;
* Neutral: the game's neutral grade (no colour table);
* Off: the plain display curve (the switch off).

In Game and Custom the map panel's gamma, shadows gamma and saturation multiply the map's values (1 keeps them) and
its white temperature replaces the map's (0 keeps it); they stay when the hour changes.

A map's grade: the colour table and its intensity of the hour's time-of-day weathers (blended by hour as the other
weather values; a volume's weather or the chosen weather that sets its own table goes over them), and the grading
settings of the level's post-process volumes that hold the scene camera, lowest priority first, each giving only the
settings it marks as its own. A volume's blend radius is not followed: the camera is inside or not.

A colour table the export lacks gives the neutral grade, with a report line. The table is rebuilt when the hour, the
weather or the mode changes.
"""

import json
import zlib
from pathlib import Path

import bpy
import numpy as np
from bpy.app.handlers import persistent

from ..core import json_read
from . import grading_table

GROUP = "WW_GameTonemap"
TABLE_NODE = "GL Table"
SWITCH = "Use Grading LUT"
IMAGE = "WW_GradingLUT"
LUT_FOLDER = "Client/Content/Aki/Scene/LUT"

MODE = "ww_map_grading_mode"
CUSTOM = "ww_map_grading_table"
STRENGTH = "ww_map_grading_strength"
GAMMA = "ww_map_grading_gamma"
SHADOWS_GAMMA = "ww_map_grading_shadows_gamma"
SATURATION = "ww_map_grading_saturation"
WHITE_TEMP = "ww_map_grading_white_temp"
# The panel's adjustments: (property, grading setting). Gamma, shadows gamma and saturation multiply the map's value
# (1 keeps it); the white temperature replaces it (0 keeps it).
SCALES = ((GAMMA, "ColorGamma"), (SHADOWS_GAMMA, "ColorGammaShadows"), (SATURATION, "ColorSaturation"))
FOLDER = "ww_map_grading_folder"                # the export's colour-table folder, on the scene
APPLIED = "ww_map_grading_applied"              # what the last build used, for the panel and the checks
GAME_TABLE = "ww_map_grading_game_table"       # the strongest colour table of the last Game build and its weight
NONE = "NONE"                                   # no colour table picked

MODES = (("GAME", "Game", "The map's own grading at the hour; off when no map is imported"),
         ("CUSTOM", "Custom", "A colour table from the export at a chosen strength, over the map's other grading "
                              "settings; it stays when the hour changes"),
         ("NEUTRAL", "Neutral", "The game's grading with no colour table"),
         ("OFF", "Off", "The plain display curve, no grading"))


# ------------------------------------------------------------------- reading the map

def weather_grading(post_process):
    """{"lut": package or None, "intensity": float or None} of a weather's post-process block: the values it marks as
    its own."""
    block = post_process or {}
    lut = block.get("ColorGradingLUT") if block.get("bOverride_ColorGradingLUT") else None
    if isinstance(lut, dict):
        lut = lut.get("ObjectPath")
    intensity = block.get("ColorGradingIntensity") if block.get("bOverride_ColorGradingIntensity") else None
    return {"lut": json_read.clean_texture_path(lut) if lut else None,
            "intensity": float(intensity) if isinstance(intensity, (int, float)) else None}


def strip_file(export_root, package):
    """The PNG of a colour table package in the export, or None."""
    if not package or export_root is None:
        return None
    path = export_root / (json_read.clean_texture_path(package) + ".png")
    return str(path) if path.is_file() else None


def collect(environment, export_root, weathers):
    """The grading part of the map's time-of-day data: the level's grading volumes, the colour tables the weathers name
    with their files (None when the export lacks one) and the export's colour-table folder."""
    from . import map_time
    volumes = []
    for volume in environment.get("post_process_volumes") or ():
        settings = ((volume.get("properties") or {}).get("Settings")) or {}
        rows = grading_table.own_fields(settings)
        if not rows:
            continue
        brush = volume.get("brush") or {}
        box = map_time.volume_box({"bounds": {"world": brush.get("world") or volume.get("world") or {},
                                              "shape": brush.get("body_setup") or {}}})
        unbound = bool(volume.get("unbound") or (volume.get("properties") or {}).get("bUnbound"))
        if box is None and not unbound:
            continue
        weight = volume.get("blend_weight")
        volumes.append({"name": volume.get("actor") or "", "priority": float(volume.get("priority") or 0.0),
                        "min": box[0] if box else None, "max": box[1] if box else None, "unbound": unbound,
                        "weight": 1.0 if weight is None else float(weight), "rows": rows})
    packages = sorted({(w.get("grading") or {}).get("lut") for w in weathers.values()} - {None})
    return {"volumes": volumes, "strips": {p: strip_file(export_root, p) for p in packages},
            "folder": str(export_root / LUT_FOLDER) if export_root is not None else ""}


# ------------------------------------------------------------------- the grade at a place and hour

def rows_at(grading, position):
    """The grading settings at `position` (game cm; None: only the volumes without bounds): every volume holding it,
    lowest priority first, each over the ones below with its blend weight."""
    rows = {}
    found = [v for v in (grading or {}).get("volumes") or ()
             if v["unbound"] or (position is not None and v["min"] is not None
                                 and all(v["min"][i] <= position[i] <= v["max"][i] for i in range(3)))]
    base = grading_table.defaults()
    for volume in sorted(found, key=lambda v: v["priority"]):
        weight = min(max(volume["weight"], 0.0), 1.0)
        for name, value in volume["rows"].items():
            below = rows.get(name, base[name])
            if isinstance(value, list):
                rows[name] = [b + (v - b) * weight for b, v in zip(below, value)]
            else:
                rows[name] = below + (value - below) * weight
    return rows


def strips_at(data, hour, position):
    """[(colour table package, weight)] of the hour: the time-of-day weathers' tables weighted by hour and intensity
    (a weather without a table of its own is left out of the blend), or the table a volume's weather or the chosen
    weather sets over them. [] when none sets one."""
    from . import map_time
    weathers = data.get("weathers") or {}
    _name, over = map_time.override_at(data, position)
    own = (over or {}).get("grading") or {}
    weights = map_time.blend_weights(data["entries"], hour)
    setting = [((weathers.get(w) or {}).get("grading") or {}, weight) for w, weight in weights]
    setting = [(g, weight) for g, weight in setting if g.get("lut") and weight > 0.0]
    if own.get("lut") or own.get("intensity") is not None:
        lut = own.get("lut") or (max(setting, key=lambda s: s[1])[0]["lut"] if setting else None)
        intensity = own.get("intensity")
        if intensity is None:
            intensity = 1.0
        return [(lut, intensity)] if lut else []
    total = sum(weight for _g, weight in setting)
    if total <= 0.0:
        return []
    return grading_table.combined_strips(
        [(g["lut"], weight / total * (1.0 if g.get("intensity") is None else g["intensity"])) for g, weight in setting])


# ------------------------------------------------------------------- the image

def read_strip(path):
    """A colour table PNG as (16, 256, 3) floats, top row first, the stored bytes / 255 (no colour conversion); None when
    it cannot be read or is not 256 x 16."""
    try:
        image = bpy.data.images.load(path, check_existing=False)
    except RuntimeError:
        return None
    try:
        image.colorspace_settings.name = "Non-Color"
        if tuple(image.size) != (256, 16):
            return None
        pixels = np.empty(256 * 16 * 4, np.float32)
        image.pixels.foreach_get(pixels)
        return np.ascontiguousarray(pixels.reshape(16, 256, 4)[::-1, :, :3])
    finally:
        bpy.data.images.remove(image)


def table_image(volume):
    """`WW_GradingLUT` holding `volume`: made or reused, 1024 x 32 float, Non-Color, packed into the file."""
    image = bpy.data.images.get(IMAGE)
    if image is not None and (tuple(image.size) != (grading_table.WIDTH, grading_table.SIZE)
                              or not image.is_float):
        bpy.data.images.remove(image)
        image = None
    if image is None:
        image = bpy.data.images.new(IMAGE, grading_table.WIDTH, grading_table.SIZE, alpha=False, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "NONE"
    image.pixels.foreach_set(np.ascontiguousarray(grading_table.image_pixels(volume)).ravel())
    image.update()
    image.pack()
    return image


def group():
    return next((g for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree"
                 and g.name.split(".")[0] == GROUP), None)


def table_nodes():
    """The `GL Table` nodes of every copy of the tonemap group."""
    return [n for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree" and g.name.split(".")[0] == GROUP
            for n in g.nodes if n.name == TABLE_NODE]


def has_map(scene):
    """A map is imported into the scene: the map import gives the scene its origin before it places the first chunk."""
    from . import map_space
    return scene is not None and map_space.ORIGIN_TAG in scene


def effective_mode(scene, data=None):
    """The Grading mode that applies: Game with no map imported (and no map data given) is Off."""
    mode = getattr(scene, MODE, "GAME")
    if mode == "GAME" and data is None and not has_map(scene):
        return "OFF"
    return mode


def fill_missing(scene):
    """Give every copy of the tonemap group that has no table the scene's table: a copy added after the import (an
    effect added by hand, a group appended again) would otherwise read black once its switch is on. Builds the table
    when there is none yet. Does nothing while nothing reads the table (no grade wanted, every switch off). Returns how
    many nodes took it."""
    empty = [n for n in table_nodes() if n.image is None]
    if not empty:
        return 0
    wanted = effective_mode(scene) != "OFF"
    if not wanted:
        from ..importer import compositor
        if not any(compositor.values(scene, SWITCH)):
            return 0
    image = bpy.data.images.get(IMAGE)
    if image is None or not image.has_data:
        if wanted:
            apply(scene)
            return len(empty)
        image = table_image(grading_table.build_volume())      # a switch turned on by hand: the neutral grade
    for node in empty:
        node.image = image
    return len(empty)


_busy = False


@persistent
def _on_update(scene, depsgraph=None):
    global _busy
    if _busy:
        return
    _busy = True
    try:
        fill_missing(scene)
    finally:
        _busy = False


@persistent
def _on_load(*_args):
    for scene in bpy.data.scenes:
        _on_update(scene)


def switch(scene, on):
    """`Use Grading LUT` on the scene's compositor entries. Returns how many places took it."""
    from ..importer import compositor
    return compositor.set_input(scene, SWITCH, bool(on))


# ------------------------------------------------------------------- applying

def _position(scene):
    from . import map_space
    camera = scene.camera
    if camera is None:
        return None
    return map_space.game_position(camera.matrix_world.translation, scene.get(map_space.ORIGIN_TAG))


def plan(scene, data=None, hour=None, position=None):
    """What to build: {"mode", "rows", "strips": [(package, weight)], "files": {package: file}} or {"mode": "OFF"}."""
    from . import map_time
    mode = effective_mode(scene, data)
    if mode == "OFF":
        return {"mode": mode, "no_map": getattr(scene, MODE, "GAME") != "OFF"}
    data = map_time.stored(scene) if data is None else data
    grading = (data or {}).get("grading")
    rows, strips, files = {}, [], {}
    if grading is not None and mode in ("GAME", "CUSTOM"):
        hour = float(getattr(scene, map_time.HOUR, 12.0)) if hour is None else hour
        rows = rows_at(grading, position)
        files = dict(grading.get("strips") or {})
        if mode == "GAME":
            data = dict(data, choice=map_time.chosen(data, getattr(scene, map_time.WEATHER, map_time.NORMAL)))
            strips = strips_at(data, hour, position)
    if mode == "CUSTOM":
        package = getattr(scene, CUSTOM, NONE)
        if package and package != NONE:
            strips = [(package, float(getattr(scene, STRENGTH, 1.0)))]
            folder = scene.get(FOLDER) or (grading or {}).get("folder") or ""
            path = Path(folder) / (package.rsplit("/", 1)[-1] + ".png") if folder else None
            files[package] = str(path) if path is not None and path.is_file() else None
    if mode in ("GAME", "CUSTOM"):
        rows = adjusted(rows, scene)
    return {"mode": mode, "rows": rows, "strips": strips, "files": files}


def adjusted(rows, scene):
    """`rows` with the panel's adjustments on top: a factor on the vector's w (which scales its x, y and z), the white
    temperature in place of the map's when it is not 0."""
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in rows.items()}
    base = grading_table.defaults()
    for prop, name in SCALES:
        factor = float(getattr(scene, prop, 1.0))
        if factor != 1.0:
            value = list(out.get(name, base[name]))
            value[3] *= factor
            out[name] = value
    kelvin = float(getattr(scene, WHITE_TEMP, 0.0))
    if kelvin > 0.0:
        out["WhiteTemp"] = max(kelvin, 1000.0)          # the white balance is defined from 1000 K up
    return out


def apply(scene, data=None, hour=None, position=None):
    """Build the table for the scene's mode and put it on the tonemap group. Returns {"mode", "strips", "missing",
    "image", "switched"}: `missing` lists the colour tables the export lacks (the neutral grade is used instead)."""
    if position is None and data is None:
        position = _position(scene)
    wanted = plan(scene, data, hour, position)
    result = {"mode": wanted["mode"], "strips": [], "missing": [], "image": None, "switched": 0}
    if wanted["mode"] == "OFF":
        result["switched"] = switch(scene, False)
        scene[APPLIED] = "Off (no map)" if wanted.get("no_map") else "Off"
        return result
    strips = []
    for package, weight in wanted["strips"]:
        path = wanted["files"].get(package)
        strip = read_strip(path) if path else None
        if strip is None:
            result["missing"].append(package)
            continue
        strips.append((strip, weight))
    if result["missing"]:
        strips = []                                     # a table the export lacks: the neutral grade
    volume = grading_table.build_volume(wanted["rows"], strips)
    image = table_image(volume)
    nodes = table_nodes()
    for node in nodes:
        node.image = image
    result["image"] = image.name
    result["strips"] = [(p, w) for p, w in wanted["strips"]] if strips else []
    result["switched"] = switch(scene, bool(nodes))
    if wanted["mode"] == "GAME":
        strongest = max(result["strips"], key=lambda s: s[1]) if result["strips"] else None
        scene[GAME_TABLE] = json.dumps([strongest[0], float(strongest[1])] if strongest else ["", 0.0])
    scene[APPLIED] = (", ".join("%s %.2f" % (p.rsplit("/", 1)[-1], w) for p, w in result["strips"])
                      or "neutral")
    return result


def setup(scene, report=None, export_root=None, category="setup"):
    """At character setup, or a map import without a time of day: remember the export's colour tables and build the
    scene's grade."""
    if export_root is not None:
        scene[FOLDER] = str(Path(export_root) / LUT_FOLDER)
    result = apply(scene)
    if report is not None:
        warn(report, result, category)
    return result


def warn(report, result, category="map"):
    if result["missing"]:
        report.warn(category, "the colour grading tables not in the export: %s; the neutral grading is used"
                    % ", ".join(sorted(p.rsplit("/", 1)[-1] for p in result["missing"])))
    elif result["mode"] != "OFF" and not result["switched"]:
        report.warn(category, "the compositor has no %s entry with the %s switch: the grading table is built but not "
                              "shown" % (GROUP, SWITCH))


# ------------------------------------------------------------------- the panel's values

_TABLES = []                                    # the table list's items, kept alive for Blender


def table_items(self, context):
    """The colour tables in the export's folder, by package path."""
    folder = Path(self.get(FOLDER) or "") if isinstance(self, bpy.types.Scene) and self.get(FOLDER) else None
    names = sorted(p.stem for p in folder.glob("*.png")) if folder is not None and folder.is_dir() else []
    # Each item keeps a number made from its name, so a saved choice survives a changed folder.
    _TABLES[:] = [(NONE, "None", "", 0)] + [(LUT_FOLDER + "/" + n, n, "", zlib.crc32(n.encode("utf-8")) & 0x7FFFFFFF)
                                           for n in names]
    return _TABLES


def _changed(self, context):
    """A setting changed: build again. Custom with no table picked starts from the last Game build's table."""
    if getattr(self, MODE, "GAME") == "CUSTOM" and getattr(self, CUSTOM, NONE) in ("", NONE):
        try:
            held = json.loads(self.get(GAME_TABLE) or '["", 0.0]')
        except (TypeError, ValueError):
            held = ["", 0.0]
        if held[0] and any(item[0] == held[0] for item in table_items(self, context)):
            # Registered properties are not the scene's custom properties: set through the property, whose own
            # update builds the table again.
            setattr(self, CUSTOM, held[0])
            if getattr(self, CUSTOM, NONE) == held[0]:
                setattr(self, STRENGTH, min(max(float(held[1]), 0.0), 1.0))
                return
    apply(self)


def register():
    scene = bpy.types.Scene
    setattr(scene, MODE, bpy.props.EnumProperty(
        name="Grading", items=MODES, default="GAME", update=_changed,
        description="The colour grading after the display curve. Blender-side control"))
    setattr(scene, CUSTOM, bpy.props.EnumProperty(
        name="Colour Table", items=table_items, update=_changed,
        description="The colour table the Custom grading uses, from the export's colour tables. Blender-side control"))
    setattr(scene, STRENGTH, bpy.props.FloatProperty(
        name="Strength", default=1.0, min=0.0, max=1.0, update=_changed,
        description="How much of the colour table the Custom grading uses: 0 keeps only the rest of the grading. "
                    "Blender-side control"))
    for prop, label, text in ((GAMMA, "Gamma", "the map's gamma (all ranges)"),
                              (SHADOWS_GAMMA, "Shadows Gamma", "the map's shadows gamma"),
                              (SATURATION, "Saturation", "the map's saturation (all ranges)")):
        setattr(scene, prop, bpy.props.FloatProperty(
            name=label, default=1.0, min=0.01, soft_min=0.5, soft_max=2.0, step=1, precision=3, update=_changed,
            description="Multiplier on %s in the Game and Custom grading: 1 keeps the game's value. It stays when "
                        "the hour changes. Blender-side control" % text))
    setattr(scene, WHITE_TEMP, bpy.props.FloatProperty(
        name="White Temperature", default=0.0, min=0.0, soft_max=15000.0, step=1000, precision=0,
        update=_changed,
        description="The white balance temperature (kelvin) the Game and Custom grading use; 0 keeps the game's "
                    "value. It stays when the hour changes. Blender-side control"))
    if _on_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_update)
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    for name in (MODE, CUSTOM, STRENGTH, GAMMA, SHADOWS_GAMMA, SATURATION, WHITE_TEMP):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
