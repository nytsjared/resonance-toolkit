"""The Map panel (3D Viewport > Sidebar): pick a map manifest from the export and import it; the imported chunks,
each with Remove; the hour and weather (the rest of the lighting is set from the game at import), the foliage settings and the data layers the chunks depend on."""

from pathlib import Path

import bpy

from ..maps import (map_area, map_chunks, map_effect_sets, map_effects, map_far, map_light_prints, map_media, map_foliage, map_grading, map_grass, map_grass_wind, map_lights, map_lods, map_occluder, map_rain, map_scene_materials, map_shadow_proxy, map_shot,
                    map_states, map_time, map_water_refraction)
from . import map_counts, map_window, ops_map
from .panel import Panel


_SEEN = {}      # {scene name: (file counts, found)}: what the panel shows, worked out again when objects or
                # collections are added or removed (a redraw would otherwise walk every object several times)


def _presence(scene):
    """(chunks, lamps, placements, foliage, grass wind, time data) of the scene, kept between redraws."""
    key = (len(bpy.data.objects), len(bpy.data.collections), len(bpy.data.texts), len(scene.objects))
    found = _SEEN.get(scene.name)
    if found is None or found[0] != key:
        lamps = placements = foliage = wind = False
        for obj in scene.objects:
            if obj.type == "LIGHT":
                lamps = lamps or bool(obj.data.get(map_lights.TAG))
            elif obj.type == "MESH":
                placements = placements or bool(obj.get(map_foliage.STATIC_TAG))
                foliage = foliage or bool(obj.get(map_foliage.TAG))
                wind = wind or bool(obj.get(map_grass_wind.TAG))
        chunks = [c.name for c in map_chunks.chunks(scene)]
        found = _SEEN[scene.name] = (key, (chunks, lamps, placements, foliage, wind,
                                           map_time.stored(scene) is not None))
    chunks, *rest = found[1]
    return ([c for c in (bpy.data.collections.get(n) for n in chunks) if c is not None], *rest)


def _grey(layout, text, icon="NONE"):
    row = layout.row()
    row.enabled = False
    row.label(text=text, icon=icon)


def prop_row(layout, scene, prop, enabled=True):
    """One scene option on its own row, label left and value right."""
    row = layout.row()
    row.use_property_split = True
    row.use_property_decorate = False
    row.enabled = enabled
    row.prop(scene, prop)


def draw_section(layout, scene, context):
    """Map and section rows, the grey line under them, and the closed File sub-panel. Returns the listed section."""
    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    column.prop(scene, ops_map.MAP)
    row = layout.row(align=True)
    row.prop(scene, ops_map.PICK, text="")
    row.operator("ww.map_section_name", text="", icon="GREASEPENCIL")
    row.operator("ww.map_refresh", text="", icon="FILE_REFRESH")
    section = ops_map.section_of(scene, context)
    if section is not None:
        _grey(layout, section.details)
        if section.older:
            _grey(layout, "Made with an older game version")
        if section.map_list_older:
            _grey(layout, "The export's map list is older than this file")
    elif getattr(scene, ops_map.PATH, ""):
        if Path(bpy.path.abspath(getattr(scene, ops_map.PATH))).is_dir():
            _grey(layout, "File holds a folder; it needs a map file", icon="ERROR")
        else:
            _grey(layout, "A file outside the export folder")
    lines = ops_map.empty_lines(context)
    if lines:
        column = layout.column(align=True)
        column.scale_y = 0.8
        for number, line in enumerate(lines):
            _grey(column, line, icon="BLANK1" if number else "INFO")
    header, body = layout.panel("ww_map_file", default_closed=True)
    header.label(text="File")
    if body is not None:
        body.prop(scene, ops_map.PATH, text="")
    return section


def draw_area(layout, scene, context, section):
    """The render area block: the switch, then (on) the box's place and size and the box buttons."""
    box = layout.box()
    box.prop(scene, map_area.USE)
    if not getattr(scene, map_area.USE, False):
        return
    map_window.ensure_running()
    draw_estimate(box, scene)
    cur = map_window.current(scene, context)
    reason = map_window.no_picture_reason(cur)
    icon = map_window.thumbnail_icon()
    if icon and not reason:
        box.template_icon(icon_value=icon, scale=9.0)
    loaded, total = map_window.loading()
    if loaded < total:
        _grey(box, "Loading map picture (%d of %d)..." % (loaded, total))
    row = box.row(align=True)
    row.scale_y = 1.3
    row.enabled = not reason
    row.operator("ww.map_open_window", icon="WINDOW")
    if reason:
        _grey(box, reason)
    elif map_window.window_alive() is not None:
        box.operator("ww.map_window_objects", depress=map_window.scene_objects_shown(),
                     icon="HIDE_OFF" if map_window.scene_objects_shown() else "HIDE_ON")
    if not reason:
        draw_levels(box, scene, cur)
    column = box.column(align=True)
    column.use_property_split = True
    column.use_property_decorate = False
    row = column.row(align=True)
    row.prop(scene, map_area.CENTRE_X, text="Centre X")
    row.prop(scene, map_area.CENTRE_Y, text="Y")
    row = column.row(align=True)
    row.prop(scene, map_area.WIDTH)
    row.prop(scene, map_area.DEPTH)
    box.label(text="Move Box To")
    row = box.row(align=True)
    for target, text, icon in (("CURSOR", "3D Cursor", "PIVOT_CURSOR"), ("SELECTED", "Selected", "RESTRICT_SELECT_OFF"),
                               ("SECTION", "Section Centre", "PIVOT_BOUNDBOX")):
        row.operator("ww.map_box_to", text=text, icon=icon).target = target
    header, body = box.panel("ww_map_area_more", default_closed=True)
    header.label(text="More")
    if body is not None:
        body.use_property_split = True
        body.use_property_decorate = False
        body.prop(scene, map_area.MARGIN)
        body.prop(scene, map_area.LANDMARK)
        body.prop(scene, map_area.LEVELS)
    hint = _box_hint(scene, section)
    column = box.column(align=True)
    column.scale_y = 0.8
    for line in hint:
        _grey(column, line)


def draw_estimate(layout, scene):
    """Placements and materials the box holds, the memory range with its dot, the sections the box also covers."""
    first, second, icon, cover = map_counts.lines()
    column = layout.column(align=True)
    if first:
        column.label(text=first)
        if second:
            column.operator("ww.map_memory_note", text=second, icon=icon or "NONE", emboss=False)
    elif not map_counts.has_grid() and ops_map.section_of(scene) is not None:
        _grey(column, "No counts file beside this section.")
        column.operator("ww.map_count_section", icon="VIEWZOOM")
    else:
        _grey(column, "Counting what the box holds...")
    if cover:
        _grey(column, cover)


NEARBY_ROWS = 2                     # underground places nearby with a button of their own; the rest on one line


def draw_levels(layout, scene, cur):
    """The Map Level menu (only when a level has drawn pixels inside the box), its grey line, and the underground
    lines."""
    found = map_window.levels(scene, cur)
    if found is None:
        return
    if found.entries:
        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(scene, map_window.LEVEL)
        _grey(layout, "Shows this level's map picture and imports its rooms.")
    if not found.ready:
        _grey(layout, "Looking for underground levels...")
        return
    _grey(layout, found.line)
    places = {}
    for identifier, name in found.nearby:            # "Lockpit: 2nd Floor" and "Lockpit" are one place
        places.setdefault(name.split(": ")[0], identifier)
    for name, identifier in list(places.items())[:NEARBY_ROWS]:
        layout.operator("ww.map_frame_level", text="Underground nearby: %s" % name, icon="VIEWZOOM",
                        emboss=False).level = identifier
    if len(places) > NEARBY_ROWS:
        _grey(layout, "Also nearby: %s" % ", ".join(list(places)[NEARBY_ROWS:]))


def _box_hint(scene, section):
    """The hint under the box controls: how to move it, or where it lies against the section."""
    box_rect = map_area.rect(scene, origin=map_area.planned_origin(scene))
    lines = ["Move the box (G) or scale it (S), then Import."]
    if section is None or section.box is None or box_rect is None or map_area.planned_origin(scene) is None:
        return lines
    s = section.box
    inside = box_rect[0] >= s[0] and box_rect[1] >= s[1] and box_rect[2] <= s[2] and box_rect[3] <= s[3]
    meets = box_rect[2] > s[0] and box_rect[0] < s[2] and box_rect[3] > s[1] and box_rect[1] < s[3]
    if not meets:
        return ["The box is outside this section: nothing but", "ground, water and landmarks will be imported."]
    if not inside:
        lines.append("Part of the box is outside this section.")
    return lines


class WW_PT_map(Panel, bpy.types.Panel):
    bl_label = "Map (Beta)"
    header_icon = "WORLD"
    game_icon = "SP_IconGuideCompass"
    bl_order = 12
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        section = draw_section(layout, scene, context)
        prop_row(layout, scene, map_scene_materials.SIZE)
        prop_row(layout, scene, map_occluder.USE)
        if getattr(scene, map_occluder.USE, True):
            prop_row(layout, scene, map_occluder.SIZE)
        prop_row(layout, scene, map_effects.USE)
        prop_row(layout, scene, map_effect_sets.USE)
        prop_row(layout, scene, map_light_prints.USE)
        prop_row(layout, scene, map_light_prints.NIGHT_ONLY, enabled=getattr(scene, map_light_prints.USE, False))
        prop_row(layout, scene, map_media.USE)
        prop_row(layout, scene, map_water_refraction.USE)
        draw_area(layout, scene, context, section)
        layout.operator("ww.map_import", icon="IMPORT")

        chunks, lamps, placements, foliage, wind, timed = _presence(scene)
        if not chunks:
            return
        header, body = layout.panel("ww_map_chunks", default_closed=False)
        header.label(text="Chunks")
        if body is not None:
            for chunk in chunks:
                row = body.row(align=True)
                row.label(text=chunk.name, icon="OUTLINER_COLLECTION")
                far = row.row(align=True)
                far.enabled = not map_far.has_far(chunk) or map_far.needs_update(scene, chunk)
                far.operator("ww.map_far", text="", icon="WORLD").chunk = chunk.name
                row.operator("ww.map_remove", text="", icon="TRASH").chunk = chunk.name
            row = body.row()
            row.use_property_split = True
            row.use_property_decorate = False
            row.prop(scene, map_far.DISTANCE)
            for chunk in chunks:
                if not map_area.has_overview(chunk):
                    continue
                area = map_area.area_collection(chunk)
                counts = area.get(map_area.COUNTS_TAG) if area is not None else None
                text = "Refill Area" if area is not None else "Fill Area"
                body.operator("ww.map_fill_area", text=text if len(chunks) == 1 else "%s: %s" % (text, chunk.name),
                              icon="SELECT_SET").chunk = chunk.name
                if counts:
                    body.label(text="Area: %d placements, %d meshes, %d materials, %d lamps" % tuple(counts))
                else:
                    body.label(text="Landscape, water and landmarks only: move the box, then Fill Area", icon="INFO")

        header, body = layout.panel("ww_map_view_layers", default_closed=False)
        header.label(text="View Layers")
        if body is not None:
            for view_layer in scene.view_layers:
                row = body.row(align=True)
                row.label(text=view_layer.name, icon="RENDERLAYERS")
                mode = map_occluder.mode_of(scene, view_layer)
                menu = row.operator_menu_enum("ww.map_view_layer_mode", "mode",
                                              text=dict((m[0], m[1]) for m in map_occluder.MODES)[mode])
                menu.layer = view_layer.name
            body.operator("ww.map_copy_settings", icon="COPYDOWN")

        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        if timed:                                   # the rest of the lighting is set from the game at import
            column.prop(scene, map_time.HOUR)
            column.prop(scene, map_time.WEATHER)
            column.prop(scene, map_rain.AMOUNT, slider=True)
            column.prop(scene, map_rain.ANGLE)
        else:
            column.prop(scene, map_states.STATE, text="State")

        if chunks:
            header, body = layout.panel("ww_map_grading", default_closed=True)
            header.label(text="Grading")
            if body is not None:
                body.use_property_split = True
                body.use_property_decorate = False
                body.prop(scene, map_grading.MODE)
                if getattr(scene, map_grading.MODE) == "CUSTOM":
                    body.prop(scene, map_grading.CUSTOM)
                    body.prop(scene, map_grading.STRENGTH)
                if getattr(scene, map_grading.MODE) in ("GAME", "CUSTOM"):
                    column = body.column(align=True)
                    for prop in (map_grading.GAMMA, map_grading.SHADOWS_GAMMA, map_grading.SATURATION,
                                 map_grading.WHITE_TEMP):
                        column.prop(scene, prop)
                applied = scene.get(map_grading.APPLIED)
                if applied:
                    body.label(text="Color table: %s" % applied)

        if placements:
            header, body = layout.panel("ww_map_viewport", default_closed=True)
            header.label(text="Viewport")
            if body is not None:
                body.use_property_split = True
                body.use_property_decorate = False
                column = body.column(heading="Placements")
                column.prop(scene, map_foliage.STATIC_CULL, text="Cull")
                column.prop(scene, map_foliage.STATIC_RADIUS, text="Radius")
                column = body.column(heading="Detail")
                column.prop(scene, map_lods.USE, text="Levels of Detail")
                column.prop(scene, map_lods.USE_CULL, text="Small Object Cull")
                column.prop(scene, map_lods.BIAS, text="Bias")
                column.prop(scene, map_lods.RENDER_FULL, text="Full Detail in Renders")

            header, body = layout.panel("ww_map_shot", default_closed=True)
            header.label(text="Shot")
            if body is not None:
                body.use_property_split = True
                body.use_property_decorate = False
                body.prop(scene, map_shot.USE)
                row = body.row(align=True)
                row.operator("ww.map_prepare_shot", icon="CAMERA_DATA")
                row.operator("ww.map_clear_shot", text="", icon="X")
                counts = scene.get(map_shot.COUNTS)
                if counts:
                    body.label(text="%d of %d placements kept" % (counts[0], counts[1]))
                    if map_shot.is_stale(scene):
                        body.label(text="The shot changed: prepare it again", icon="ERROR")
                elif getattr(scene, map_shot.USE, False):
                    body.label(text="No shot prepared: nothing is left out", icon="INFO")
                column = body.column()
                column.prop(scene, map_shot.STEP)
                column.prop(scene, map_shot.OVERSCAN)
                column.prop(scene, map_shot.SUN_REACH)
                column.prop(scene, map_shot.NEAR)

        if foliage:
            header, body = layout.panel("ww_map_foliage", default_closed=True)
            header.label(text="Foliage")
            if body is not None:
                body.use_property_split = True
                body.use_property_decorate = False
                column = body.column(heading="Viewport")
                column.prop(scene, map_foliage.CULL, text="Cull")
                column.prop(scene, map_foliage.KEEP)
                column = body.column(heading="Render")
                column.prop(scene, map_foliage.RENDER_CULL, text="Cull")
                column.prop(scene, map_foliage.RENDER_KEEP, text="Keep One In")
                body.prop(scene, map_foliage.USE_GAME_CULL)
                column = body.column(heading="Shadows")
                for kind, name in (("grass", map_grass.SHADOWS), ("bush", map_shadow_proxy.BUSH),
                                   ("foliage", map_shadow_proxy.FOLIAGE)):
                    row = column.row(align=True)
                    row.prop(scene, name, text=kind.title())
                    row.operator("ww.map_shadow_proxy_remove", text="", icon="TRASH").kind = kind
                column.operator("ww.map_shadow_proxy_match")
                if wind:
                    column = body.column(heading="Wind")
                    column.prop(scene, map_grass_wind.USE, text="Grass Wind")
                    row = column.row()
                    row.active = bool(getattr(scene, map_grass_wind.USE, False))
                    row.prop(scene, map_grass_wind.NEAR, text="Near Radius")
                body.prop(scene, map_foliage.RADIUS)

        layers = map_states.layers_in_scene(scene)
        if layers:
            header, body = layout.panel("ww_map_layers", default_closed=True)
            header.label(text="Layers (%d)" % len(layers))
            if body is not None:
                body.operator("ww.map_layers_reset", icon="LOOP_BACK")
                for layer, short, group, active in layers:
                    row = body.row(align=True)
                    toggle = row.operator("ww.map_layer", text=short, icon="CHECKBOX_HLT" if active else
                                          "CHECKBOX_DEHLT", emboss=False, depress=active)
                    toggle.layer = layer
                    toggle.on = not active
                    if group:
                        row.label(text=group if group != short else "", icon="LINKED")


CLASSES = (WW_PT_map,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
