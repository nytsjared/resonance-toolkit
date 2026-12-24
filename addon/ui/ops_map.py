"""The Map panel's operators and scene properties: Import Map and the list of the export's map manifests, Remove
Chunk, and the data-layer choices."""

import collections
import json
import time
import zlib
from pathlib import Path

import bpy
from bpy.props import EnumProperty, StringProperty

from ..core import prefs
from . import map_counts, map_window
from .ops_setup import AfterDialog
from ..maps import (map_area, map_charlight, map_chunks, map_effects, map_far, map_media, map_fog, map_foliage, map_grading, map_grass, map_grass_wind, map_import, map_lean_cleanup, map_light_prints, map_lights, map_lods, map_manifest, map_sections, map_shot, map_tiles,
                    map_occluder, map_rain, map_scene_effects, map_scene_materials, map_shadow_proxy, map_states, map_time, map_water_refraction)

PICK = "ww_map_pick"
MAP = "ww_map_map"
PATH = map_area.PATH_PROP
NAMES_FILE = "map_section_names.json"   # in the user cache folder: {manifest path: the name the user typed}
_sections = {}       # {export root: [map_sections.Section]}
_items = {}          # {(export root, Map list entry): [(identifier, label, description, icon, number)]}; kept alive for Blender
_map_items = {}      # {export root: [...]}
_stamps = {}         # {export root: (the Map folder's stamp when it was read, at the last look, the time of that look)}
_kept = collections.deque(maxlen=6)     # lists replaced while a panel may still show them: Blender needs their texts
STAMP_SECONDS = 2.0


def cache_folder():
    """The add-on's own folder for small cached files (names, counts, pictures); never the export."""
    package = __package__.rsplit(".", 1)[0]
    try:
        return Path(bpy.utils.extension_path_user(package, path="cache", create=True))
    except (ValueError, KeyError, TypeError):
        return Path(bpy.utils.user_resource("DATAFILES", path="%s/cache" % package, create=True))


def typed_names():
    try:
        with open(cache_folder() / NAMES_FILE, encoding="utf-8") as handle:
            names = json.load(handle)
        return names if isinstance(names, dict) else {}
    except (OSError, ValueError):
        return {}


def set_typed_name(path, name):
    names = typed_names()
    if name:
        names[str(path)] = name
    else:
        names.pop(str(path), None)
    with open(cache_folder() / NAMES_FILE, "w", encoding="utf-8") as handle:
        json.dump(names, handle, indent=1, ensure_ascii=False)


def sections(context=None):
    """The export's map sections, named and sorted, read once per export folder; read again when a map file was added
    or removed since, and by Refresh."""
    root = prefs.current_export_root(context)
    key = str(root)
    read, seen, looked = _stamps.get(key, (None, None, None))
    if root is not None and (looked is None or time.monotonic() - looked > STAMP_SECONDS):
        now = map_manifest.folder_stamp(root)
        if looked is None:
            read = now
        elif now != read and now == seen:       # changed, and at rest since the last look: not while an export writes
            forget_lists()
            read = now
        _stamps[key] = (read, now, time.monotonic())
    if key not in _sections:
        _sections[key] = map_sections.build(map_manifest.scan(root), root, typed_names()) if root is not None else []
    return _sections[key]


def section_of(scene, context=None):
    """The listed section of the scene's chosen manifest, or None (a file outside the export, or none chosen)."""
    path = getattr(scene, PATH, "")
    if not path:
        return None
    path = Path(bpy.path.abspath(path))
    for section in sections(context):
        if section.path == path:
            return section
    return None


def _number(text):
    return zlib.crc32(text.encode("utf-8")) & 0x3FFFFFFF


def map_items(self, context):
    root = str(prefs.current_export_root(context))
    sections(context)                       # first: a changed folder drops the lists kept here
    if root not in _map_items:
        items, heading = [], None
        for key, name, country in map_sections.maps_of(sections(context)):
            if country != heading:
                heading = country
                items.append(("", country or "Other", ""))    # a column headed by the country, as in the game's Switch Map
            items.append((key, name, "The exported sections of %s" % (
                "this region of %s" % country if country else "these maps"), "", _number(key)))
        _map_items[root] = items or [("", "No map sections in the export", "", "", 0)]
    return _map_items[root]


def _chosen_map(scene, context):
    try:
        return getattr(scene, MAP)
    except (TypeError, ValueError):
        return ""


def manifest_items(self, context):
    """The chosen map's sections for the panel's list."""
    root = str(prefs.current_export_root(context))
    sections(context)
    map_key = _chosen_map(self, context)
    key = (root, map_key)
    if key not in _items:
        items = []
        for section in sections(context):
            if section.region_key != map_key:
                continue
            items.append((section.key, section.label, section.details, "", _number(section.key)))
        _items[key] = items or [("", "No map sections in the export", "", "", 0)]
    return _items[key]


def pick_changed(self, context):
    if getattr(self, PICK, ""):
        setattr(self, PATH, getattr(self, PICK))
        if map_area.active(self):
            map_window.ensure_running()


def map_changed(self, context):
    """A new map: choose its first section, so the list and the file to import agree."""
    items = manifest_items(self, context)
    if items and items[0][0]:
        setattr(self, PICK, items[0][0])


def empty_lines(context=None):
    """Why the Map list is empty and what to do, as short lines for the panel; none when there are maps."""
    if sections(context):
        return ()
    if prefs.current_export_root(context) is None:
        return ("Choose the export folder in the add-on's preferences",)
    return ("No map files in the export folder",
            "In the Studio, open Map export and choose",
            "this folder as its Output folder:",
            str(prefs.current_export_root(context)))


def forget_lists():
    _kept.append((dict(_items), dict(_map_items)))
    _stamps.clear()
    _sections.clear()
    _items.clear()
    _map_items.clear()
    map_sections.clear_cache()


class WW_OT_map_refresh(bpy.types.Operator):
    bl_idname = "ww.map_refresh"
    bl_label = "Refresh Map List"
    bl_description = "Read the export's map sections again. Blender-side control"

    def execute(self, context):
        forget_lists()
        return {"FINISHED"}


class WW_OT_map_section_name(bpy.types.Operator):
    bl_idname = "ww.map_section_name"
    bl_label = "Name This Section"
    bl_description = ("Type your own name for this map section; leave it empty to use the game's name again. "
                      "Blender-side control")

    name: StringProperty(name="Name", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        section = section_of(context.scene, context)
        if section is None:
            self.report({"WARNING"}, "Choose a map section first")
            return {"CANCELLED"}
        self.name = section.name if section.typed else ""
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        section = section_of(context.scene, context)
        if section is None:
            return {"CANCELLED"}
        set_typed_name(section.path, self.name.strip())
        forget_lists()
        return {"FINISHED"}


class WW_OT_map_open_window(bpy.types.Operator):
    bl_idname = "ww.map_open_window"
    bl_label = "Open Map Window"
    bl_description = ("Opens a second window looking down on the section, with the game's map picture under the box. "
                      "Only the box shows there; the main view, the render and the file are not changed. "
                      "Blender-side control")

    @classmethod
    def poll(cls, context):
        return not bpy.app.background

    def execute(self, context):
        reason = map_window.open_window(context)
        if reason:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        return {"FINISHED"}


class WW_OT_map_window_objects(bpy.types.Operator):
    bl_idname = "ww.map_window_objects"
    bl_label = "Show Scene Objects"
    bl_description = ("Shows the scene's other objects in the map window, to see where a character or camera stands; "
                      "pressed again, only the box shows. Blender-side control")

    def execute(self, context):
        reason = map_window.toggle_scene_objects(context)
        if reason:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        return {"FINISHED"}


class WW_OT_map_frame_level(bpy.types.Operator):
    bl_idname = "ww.map_frame_level"
    bl_label = "Show Level"
    bl_description = "Looks at this underground level in the map window. Blender-side control"

    level: StringProperty(name="Level", options={"SKIP_SAVE"})

    def execute(self, context):
        cur = map_window.current(context.scene, context)
        level = map_tiles.level_by_id(cur.tiles, self.level) if cur.tiles is not None else None
        band = map_window.band_rect(context.scene, cur)
        if level is None or band is None:
            return {"CANCELLED"}
        centre = map_tiles.drawn_centre(level, map_tiles.widen(band, map_tiles.NEARBY_CM),
                                        map_window.alpha_of(cur))
        if map_window.window_alive() is None:
            reason = map_window.open_window(context)
            if reason:
                self.report({"WARNING"}, reason)
                return {"CANCELLED"}
        map_window.frame(context, cur, centre)
        return {"FINISHED"}


BOX_TARGETS = (
    ("CURSOR", "3D Cursor", "Puts the middle of the box on the 3D cursor. Blender-side control"),
    ("SELECTED", "Selected", "Puts the middle of the box on the active object. Blender-side control"),
    ("SECTION", "Section Centre", "Puts the box back in the middle of the section. Blender-side control"))


class WW_OT_map_box_to(bpy.types.Operator):
    bl_idname = "ww.map_box_to"
    bl_label = "Move Box To"
    bl_description = "Move the box. Blender-side control"
    bl_options = {"REGISTER", "UNDO"}

    target: EnumProperty(name="To", options={"SKIP_SAVE"}, items=BOX_TARGETS)

    @classmethod
    def description(cls, context, properties):
        return dict((i[0], i[2]) for i in BOX_TARGETS).get(properties.target, cls.bl_description)

    def execute(self, context):
        scene = context.scene
        if self.target == "CURSOR":
            x, y = scene.cursor.location[0], scene.cursor.location[1]
        elif self.target == "SELECTED":
            active = context.view_layer.objects.active
            if active is None or active.get(map_area.BOX_TAG):
                self.report({"WARNING"}, "Select an object other than the box first")
                return {"CANCELLED"}
            x, y = active.matrix_world.translation[0], active.matrix_world.translation[1]
        else:
            x, y = map_area.section_centre(scene)
        map_area.move_box(scene, x, y)
        return {"FINISHED"}


UNDERGROUND_LAYER = "DataLayerRuntime_EncloseSpace"     # the data layer holding a section's underground rooms


def underground_layer(scene):
    """The scene's data layer of underground rooms, or None (its sibling layers with longer names are not it)."""
    for layer, _short, _group, _active in map_states.layers_in_scene(scene):
        if layer == UNDERGROUND_LAYER or layer.endswith("_" + UNDERGROUND_LAYER):
            return layer
    return None


def wants_underground(scene):
    """True when the import is to show the underground rooms: an area import with a level below ground chosen. With
    Import Only an Area off the import is always the whole section as the start state shows it."""
    return map_area.active(scene) and map_window.chosen_level(scene)[2] < 0


def show_underground(scene):
    """Turn the underground rooms' layer on (the start state leaves it off), leaving the other layers of its group as
    they are. Returns a line for the message."""
    layer = underground_layer(scene)
    if layer is None:
        return "this section has no underground rooms to show"
    choices = map_states.choices(scene)
    choices[layer] = 1
    scene[map_states.CHOICES] = choices
    map_states.apply(scene)
    return "the underground rooms are shown"


class WW_OT_map_import(AfterDialog, bpy.types.Operator):
    bl_idname = "ww.map_import"
    bl_label = "Import Map"
    bl_description = "Import the chosen map manifest into the scene: its meshes, placements and lights"
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    filepath: StringProperty(name="Manifest", subtype="FILE_PATH", options={"SKIP_SAVE"})

    def progress_name(self, context):
        path = self.filepath or getattr(context.scene, PATH, "")
        return Path(path).stem.replace("WW_Map_", "") if path else "the map"

    def steps(self, context):
        path = self.filepath or getattr(context.scene, PATH, "")
        if not path:
            self.report({"WARNING"}, "Choose a map manifest first")
            return {"CANCELLED"}
        underground = wants_underground(context.scene)
        ctx, message = yield from map_import.run_steps(bpy.path.abspath(path), context.scene, context=context)
        if ctx is None:
            self.report({"WARNING"}, message)
            return {"CANCELLED"}
        if underground:
            message += "; " + show_underground(context.scene)
        if ctx.report.warnings:
            message += " (%d warning%s, see the text %s)" % (
                len(ctx.report.warnings), "" if len(ctx.report.warnings) == 1 else "s",
                "WW_Map_Report_" + ctx.place)
        self.report({"INFO"}, message)
        return {"FINISHED"}


class WW_OT_map_remove(bpy.types.Operator):
    bl_idname = "ww.map_remove"
    bl_label = "Remove Chunk"
    bl_description = ("Remove this map chunk: its placements, lights and report, and the meshes no other chunk in the "
                      "scene uses")
    bl_options = {"REGISTER", "UNDO"}

    chunk: StringProperty(name="Chunk", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        collection = bpy.data.collections.get(self.chunk)
        if collection is None or collection not in map_chunks.chunks(context.scene):
            self.report({"WARNING"}, "No map chunk named %s in this scene" % self.chunk)
            return {"CANCELLED"}
        removed = map_chunks.remove(context.scene, collection)
        map_far.refresh(context.scene)
        map_states.apply(context.scene)
        map_grass.apply(context.scene)
        self.report({"INFO"}, "Removed %s and %d mesh(es) no other chunk uses" % (self.chunk, removed))
        return {"FINISHED"}


class WW_OT_map_far(AfterDialog, bpy.types.Operator):
    bl_idname = "ww.map_far"
    bl_label = "Import Far Ring"
    bl_description = ("Import this chunk's far ring: the towers, towns and merged far meshes around it, out to the "
                      "Far Distance, at their lightest detail. Pressed again after the Far Distance changed, it "
                      "rebuilds the far ring")
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    chunk: StringProperty(name="Chunk", options={"SKIP_SAVE"})
    progress_verb = "Far ring of"

    def progress_name(self, context):
        return self.chunk

    def steps(self, context):
        collection = bpy.data.collections.get(self.chunk)
        if collection is None or collection not in map_chunks.chunks(context.scene):
            self.report({"WARNING"}, "No map chunk named %s in this scene" % self.chunk)
            return {"CANCELLED"}
        if map_far.has_far(collection):
            done = yield from map_far.refresh_steps(context.scene, only=collection)
            self.report({"INFO"}, "Rebuilt the far ring of %s" % self.chunk if done
                        else "The far ring of %s already matches the Far Distance" % self.chunk)
            return {"FINISHED"}
        placed, message = yield from map_far.run_steps(context.scene, collection, context=context)
        self.report({"WARNING"} if placed is None else {"INFO"}, message)
        return {"CANCELLED"} if placed is None else {"FINISHED"}


class WW_OT_map_fill_area(AfterDialog, bpy.types.Operator):
    bl_idname = "ww.map_fill_area"
    bl_label = "Fill Area"
    bl_description = ("Import what stands inside the box Render Area for this chunk (its landscape, water and "
                      "landmarks are already in). Pressed again after moving or scaling the box, it removes the old "
                      "area, frees what nothing uses any more and imports the new one")
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    chunk: StringProperty(name="Chunk", options={"SKIP_SAVE"})
    progress_verb = "Area of"

    def progress_name(self, context):
        return self.chunk

    def steps(self, context):
        collection = bpy.data.collections.get(self.chunk)
        if collection is None or collection not in map_chunks.chunks(context.scene):
            self.report({"WARNING"}, "No map chunk named %s in this scene" % self.chunk)
            return {"CANCELLED"}
        placed, message = yield from map_area.fill_steps(context.scene, collection, context=context)
        self.report({"WARNING"} if placed is None else {"INFO"}, message)
        return {"CANCELLED"} if placed is None else {"FINISHED"}


class WW_OT_map_layer(bpy.types.Operator):
    bl_idname = "ww.map_layer"
    bl_label = "Map Layer"
    bl_description = ("Show or hide what this data layer holds; turning a layer on turns the others of its group "
                      "off")
    bl_options = {"REGISTER", "UNDO"}

    layer: StringProperty(name="Layer", options={"SKIP_SAVE"})
    on: bpy.props.BoolProperty(name="On", options={"SKIP_SAVE"})

    def execute(self, context):
        map_states.set_layer(context.scene, self.layer, self.on)
        return {"FINISHED"}


class WW_OT_map_layers_reset(bpy.types.Operator):
    bl_idname = "ww.map_layers_reset"
    bl_label = "Reset Layers"
    bl_description = "Forget the layer choices and show the chosen state's own layers"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        map_states.reset(context.scene)
        return {"FINISHED"}


class WW_OT_map_prepare_shot(bpy.types.Operator):
    bl_idname = "ww.map_prepare_shot"
    bl_label = "Prepare Shot"
    bl_description = ("Look through the scene camera over the frame range and mark the map placements the shot does "
                      "not need; with Shot Culling on, renders leave them out. Run it again after changing the shot")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            kept, total, frames, seconds, empty = map_shot.prepare(context.scene)
        except ValueError as error:
            self.report({"WARNING"}, "Prepare Shot: %s" % error)
            return {"CANCELLED"}
        self.report({"INFO"}, "Shot prepared: %d of %d placements kept, %d object(s) left out whole, %d frame(s) "
                    "looked at, %.1f s" % (kept, total, empty, frames, seconds))
        return {"FINISHED"}


class WW_OT_map_clear_shot(bpy.types.Operator):
    bl_idname = "ww.map_clear_shot"
    bl_label = "Clear Shot"
    bl_description = "Forget the prepared shot: renders show every map placement again"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        map_shot.clear(context.scene)
        return {"FINISHED"}


class WW_OT_map_restore_materials(bpy.types.Operator):
    bl_idname = "ww.map_restore_materials"
    bl_label = "Restore Materials"
    bl_description = ("Put the original scene materials back on the map's objects in place of the lean copies an "
                      "earlier version made, and remove the copies")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        removed = map_lean_cleanup.restore_scene()
        self.report({"INFO"}, "%d lean material(s) replaced by their originals" % removed)
        return {"FINISHED"}


class WW_OT_map_shadow_proxy_remove(bpy.types.Operator):
    bl_idname = "ww.map_shadow_proxy_remove"
    bl_label = "Remove Shadow Proxies"
    bl_description = ("Delete the shadow proxies of these plants and let them cast with their own material. Proxy "
                      "makes them again")
    bl_options = {"REGISTER", "UNDO"}

    kind: EnumProperty(items=[(k, k.title(), "") for k in map_shadow_proxy.KINDS], options={"SKIP_SAVE"})

    def execute(self, context):
        removed = map_shadow_proxy.remove(context.scene, self.kind)
        map_grass.apply(context.scene)
        self.report({"INFO"}, "Removed %d shadow prox(ies)" % removed)
        return {"FINISHED"}


class WW_OT_map_shadow_proxy_match(bpy.types.Operator):
    bl_idname = "ww.map_shadow_proxy_match"
    bl_label = "Match Shadow Proxies"
    bl_description = ("Give every shadow proxy the geometry-node values of its plants again, after values were "
                      "changed by hand")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        changed = map_shadow_proxy.match_all(context.scene)
        self.report({"INFO"}, "%d value(s) copied to the shadow proxies" % changed)
        return {"FINISHED"}


class WW_OT_map_view_layer_mode(bpy.types.Operator):
    bl_idname = "ww.map_view_layer_mode"
    bl_label = "Map Mode"
    bl_description = "How this view layer treats the map: drawn, held out as an occluder, or hidden"
    bl_options = {"REGISTER", "UNDO"}

    layer: StringProperty(name="Layer", options={"SKIP_SAVE"})
    mode: EnumProperty(name="Mode", items=map_occluder.MODES, options={"SKIP_SAVE"})

    def execute(self, context):
        view_layer = context.scene.view_layers.get(self.layer)
        if view_layer is None:
            return {"CANCELLED"}
        map_occluder.set_mode(context.scene, view_layer, self.mode)
        return {"FINISHED"}


class WW_OT_map_copy_settings(bpy.types.Operator):
    bl_idname = "ww.map_copy_settings"
    bl_label = "Copy Map Settings to New Layers"
    bl_description = ("Give every view layer the map settings the first one has and it lacks (the landscape grid, the "
                      "colour map, the scene colours), and its default map mode. Nothing is overwritten")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        copied = map_occluder.copy_properties(context.scene)
        map_occluder.apply_modes(context.scene)
        self.report({"INFO"}, "Copied %d map setting(s) to the other view layers" % copied)
        return {"FINISHED"}


CLASSES = (WW_OT_map_refresh, WW_OT_map_import, WW_OT_map_remove, WW_OT_map_far, WW_OT_map_fill_area, WW_OT_map_layer,
           WW_OT_map_layers_reset, WW_OT_map_prepare_shot, WW_OT_map_clear_shot, WW_OT_map_restore_materials,
           WW_OT_map_shadow_proxy_remove, WW_OT_map_shadow_proxy_match, WW_OT_map_view_layer_mode,
           WW_OT_map_copy_settings, WW_OT_map_section_name, WW_OT_map_box_to, WW_OT_map_open_window,
           WW_OT_map_window_objects, WW_OT_map_frame_level)


def register():
    map_lights.register()
    map_scene_effects.register()
    map_states.register()
    map_foliage.register()
    map_grass.register()
    map_shadow_proxy.register()
    map_grass_wind.register()
    map_grading.register()
    map_time.register()
    map_rain.register()
    map_lods.register()
    map_charlight.register()
    map_far.register()
    map_fog.register()
    map_scene_materials.register()
    map_shot.register()
    map_occluder.register()
    map_light_prints.register()
    map_effects.register()
    map_media.register()
    map_water_refraction.register()
    map_area.register()
    setattr(bpy.types.Scene, PATH, StringProperty(
        name="Manifest", subtype="FILE_PATH",
        description="The map manifest to import (WW_Map_*.json, written by the FModel exporter)"))
    setattr(bpy.types.Scene, MAP, EnumProperty(
        name="Map", items=map_items, update=map_changed,
        description="The region whose exported sections the list shows, grouped by country as in the game's map. "
                    "Blender-side control"))
    setattr(bpy.types.Scene, PICK, EnumProperty(
        name="Section", items=manifest_items, update=pick_changed,
        description="The map section to import: one exported part of the map. Blender-side control"))
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    map_window.register()
    map_counts.register()


def unregister():
    map_counts.unregister()
    map_window.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    for name in (PICK, MAP, PATH):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
    map_area.unregister()
    map_effects.unregister()
    map_media.unregister()
    map_water_refraction.unregister()
    map_light_prints.unregister()
    map_occluder.unregister()
    map_shot.unregister()
    map_scene_materials.unregister()
    map_fog.unregister()
    map_far.unregister()
    map_charlight.unregister()
    map_lods.unregister()
    map_rain.unregister()
    map_time.unregister()
    map_grading.unregister()
    map_grass_wind.unregister()
    map_shadow_proxy.unregister()
    map_grass.unregister()
    map_foliage.unregister()
    map_states.unregister()
    map_lights.unregister()
    map_scene_effects.unregister()
