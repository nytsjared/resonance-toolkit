"""The Objects sub-panel of the Map panel: the mesh catalog as a grid with pictures, the imports made, and the foliage
tools."""

import bpy

from ..maps import map_chunks, map_objects, map_objects_import, map_time
from . import ops_objects
from .panel import Panel

COLUMNS = 3
NAME_LENGTH = 16


def _short(text, length=NAME_LENGTH):
    return text if len(text) <= length else text[:length - 1] + "…"


def _tile(layout, row, root, picked):
    box = layout.box()
    icon = ops_objects.preview_icon(row, root)
    if icon:
        box.template_icon(icon_value=icon, scale=4.0)
    else:
        box.label(text="No picture", icon="IMAGE_DATA")
    box.label(text=_short(row.name))
    if row.size[0] or row.size[1]:
        line = box.row()
        line.enabled = False
        line.scale_y = 0.7
        line.label(text="%.3g x %.3g x %.3g m" % row.size)
    reason = map_objects.reason_not_importable(row, root)
    line = box.row(align=True)
    line.enabled = not reason
    line.operator("ww.objects_pick", text="Picked" if picked else "Pick", icon="CHECKBOX_HLT" if picked else "CHECKBOX_DEHLT",
                  depress=picked).key = row.key
    line.operator("ww.objects_import", text="", icon="IMPORT").key = row.key
    if reason:
        note = box.row()
        note.scale_y = 0.7
        note.label(text="Not exported", icon="ERROR")


class WW_PT_map_objects(Panel, bpy.types.Panel):
    bl_label = "Map Objects"
    header_icon = "OBJECT_DATA"
    game_icon = "SP_ArchiveCailiao"
    bl_parent_id = "WW_PT_map"
    bl_options = {"DEFAULT_CLOSED"}

    def draw_header_preset(self, context):
        self.layout.operator("ww.objects_refresh", text="", icon="FILE_REFRESH", emboss=False)

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        root = ops_objects.export_root(context)
        shown, problem, total = ops_objects.visible_rows(context)
        if not total:
            row = layout.row()
            row.enabled = False
            row.label(text=problem or "The catalog has no meshes", icon="INFO")
            self._imports(layout, context)
            return
        column = layout.column(align=True)
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(wm, ops_objects.GROUP)
        column.prop(wm, ops_objects.SUBTYPE)
        column.prop(wm, ops_objects.REGION)
        layout.prop(wm, ops_objects.SEARCH, icon="VIEWZOOM", text="")
        pages = max(1, -(-len(shown) // ops_objects.PAGE_SIZE))
        page = min(getattr(wm, ops_objects.PAGE), pages - 1)
        layout.label(text="%d of %d meshes" % (len(shown), total))
        if pages > 1:
            line = layout.row(align=True)
            before = line.row(align=True)
            before.enabled = page > 0
            before.operator("ww.objects_page", text="", icon="TRIA_LEFT").delta = -1
            line.label(text="Page %d of %d" % (page + 1, pages))
            after = line.row(align=True)
            after.enabled = page < pages - 1
            after.operator("ww.objects_page", text="", icon="TRIA_RIGHT").delta = 1
        grid = layout.grid_flow(row_major=True, columns=COLUMNS, even_columns=True, even_rows=False, align=True)
        picked = ops_objects._state["picked"]
        start = page * ops_objects.PAGE_SIZE
        for row in shown[start:start + ops_objects.PAGE_SIZE]:
            _tile(grid.column(), row, root, row.key in picked)
        buttons = layout.row(align=True)
        buttons.scale_y = 1.3
        buttons.operator("ww.objects_import", text="Import Picked (%d)" % len(picked), icon="IMPORT").key = ""
        buttons.operator("ww.objects_clear", text="", icon="X")
        buttons.enabled = bool(picked)
        self._imports(layout, context)

    def _imports(self, layout, context):
        found = map_objects_import.batches(context.scene)
        if found:
            header, body = layout.panel("ww_objects_imports", default_closed=False)
            header.label(text="Imported (%d)" % len(found))
            if body is not None:
                for batch in found:
                    row = body.row(align=True)
                    row.label(text=batch.name, icon="OUTLINER_COLLECTION")
                    row.operator("ww.objects_remove", text="", icon="TRASH").batch = batch.name
        obj = ops_objects.active_foliage(context)
        if obj is not None:
            box = layout.box()
            box.label(text="Foliage: %d cop%s" % (len(obj.data.vertices), "y" if len(obj.data.vertices) == 1 else "ies"),
                      icon="OUTLINER_OB_POINTCLOUD")
            box.operator("ww.objects_scatter", icon="PARTICLES")
            row = box.row(align=True)
            row.operator("ww.objects_add_copy", icon="ADD")
            row.operator("ww.objects_reset", text="Reset", icon="LOOP_BACK")
        scene = context.scene
        if map_time.stored(scene) is not None and not map_chunks.chunks(scene):      # no map: the scene's own lighting
            column = layout.column()
            column.use_property_split = True
            column.use_property_decorate = False
            column.prop(scene, map_time.HOUR)
            column.prop(scene, map_time.WEATHER)
        layout.operator("ww.objects_mark_asset", icon="ASSET_MANAGER")


CLASSES = (WW_PT_map_objects,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
