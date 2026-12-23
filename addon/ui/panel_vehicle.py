"""The Vehicle panel (3D Viewport > Sidebar > WuWa): Import Vehicle, then for the selected bike its header row, the
Wraps sub-panel (one row per part, the wrap library or its fallback picker), the Accessories sub-panel and the
Frame Parts sub-panel (the frame blueprint's trails and funnels, the glider wings, the frame glow; each on or off) and the
Default Effects sub-panel (the frame's buff cues, placed on demand, each shown or hidden)."""

import bpy

from ..vehicle import accessories, frame_effects, frame_glow, frame_parts, vehicle_import, vehicle_previews, vehicle_table, wrap_library, wraps
from . import ops_vehicle
from .panel import Panel


def bike_header(layout, context, bike, root):
    row = layout.row(align=True)
    frame = vehicle_table.frame(root, int(bike.get(vehicle_import.FRAME, 0)))
    icon = vehicle_previews.frame_icon(root, frame) if frame is not None else 0
    label = vehicle_table.frame_label(frame, root) if frame is not None else "Unknown frame"
    row.label(text="%s · %s" % (bike.name, label), icon_value=icon) if icon else row.label(
        text="%s · %s" % (bike.name, label), icon="AUTO")
    row.menu("WW_MT_vehicle_bike", text="", icon="DOWNARROW_HLT")


class WW_MT_vehicle_bike(bpy.types.Menu):
    bl_label = "Bike"
    bl_idname = "WW_MT_vehicle_bike"

    def draw(self, context):
        layout = self.layout
        bike = ops_vehicle.active_bike(context)
        layout.operator("ww.rebuild_vehicle", icon="FILE_REFRESH")
        others = [b for b in vehicle_import.bikes(context.scene) if b is not bike]
        layout.separator()
        layout.label(text="Copy wraps from")
        if not others:
            layout.label(text="(no other bike)")
        for other in others:
            layout.operator("ww.copy_wraps_from", text=other.name, icon="COPYDOWN").source = other.name
        layout.separator()
        layout.operator("ww.remove_vehicle", icon="TRASH")


class WW_PT_vehicle(Panel, bpy.types.Panel):
    bl_label = "Vehicle"
    header_icon = "AUTO"
    game_icon = "SP_IconMotorcycle"
    bl_order = 11
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        root = ops_vehicle.export_root(context)
        bike = ops_vehicle.active_bike(context)
        if bike is not None:
            bike_header(layout, context, bike, root)
        else:
            layout.label(text="No bike selected", icon="INFO")
        layout.operator("ww.import_vehicle", icon="IMPORT")


class BikeSubPanel(Panel):
    bl_parent_id = "WW_PT_vehicle"

    @classmethod
    def poll(cls, context):
        return ops_vehicle.active_bike(context) is not None


class WW_PT_vehicle_wraps(BikeSubPanel, bpy.types.Panel):
    bl_label = "Wraps"
    header_icon = "MATERIAL"
    game_icon = "SP_IconShopSkinMoto"

    def draw(self, context):
        layout = self.layout
        bike = ops_vehicle.active_bike(context)
        root = ops_vehicle.export_root(context)
        parts = vehicle_import.part_objects(bike)
        if not parts:
            layout.label(text="This frame has no wrap parts", icon="INFO")
            return
        state = wrap_library.state()
        if state != "ready":
            box = layout.box()
            box.label(text="Wrap library not found" if state == "missing" else "Wrap library not set up",
                      icon="ERROR" if state == "missing" else "INFO")
            box.operator("ww.setup_wrap_library", text="Set Up Again" if state == "missing" else "Set Up Wrap Library…")
        labels = vehicle_table.wrap_labels(root)
        active_part = context.scene.ww_vehicle_part
        selected = context.active_object.get(vehicle_import.PART) if context.active_object is not None else None
        for part in vehicle_table.PARTS:
            if part not in parts:
                continue
            wrap_id = int(bike.get(vehicle_import.WRAP + part, 0) or 0)
            row = layout.row(align=True)
            icon = vehicle_previews.wrap_icon(root, wrap_id) if wrap_id else 0
            text = "%s: %s" % (vehicle_table.PART_LABELS[part], labels.get(wrap_id, "Stock") if wrap_id else "Stock")
            pick = row.operator("ww.vehicle_select_part", text=text, depress=selected == part,
                                **({"icon_value": icon} if icon else {"icon": "MATERIAL"}))
            pick.part = part
            if part in ("AL", "AR"):
                sub = row.row(align=True)
                sub.enabled = bool(wrap_id) and wraps.other_side(root, wrap_id) is not None
                sub.operator("ww.copy_wrap_side", text="", icon="ARROW_LEFTRIGHT").part = part
            sub = row.row(align=True)
            sub.enabled = bool(wrap_id)
            sub.operator("ww.reset_wrap", text="", icon="LOOP_BACK").part = part
        if state == "ready":
            space = context.space_data
            if space is not None and space.type == "VIEW_3D" and not space.show_region_asset_shelf:
                box = layout.box()
                box.label(text="The asset shelf is hidden in this viewport")
                box.operator("ww.show_wrap_shelf", icon="ASSET_MANAGER")
            else:
                layout.template_asset_shelf_popover(ops_vehicle.SHELF_ID, name="Browse Wraps…", icon="ASSET_MANAGER")
        else:
            row = layout.row()
            row.prop(context.scene, "ww_vehicle_part", expand=True)
            layout.template_icon_view(context.scene, "ww_wrap_pick", show_labels=True, scale=5.0, scale_popup=4.0)
            layout.label(text="Applies to %s" % vehicle_table.PART_LABELS[active_part])
        layout.operator("ww.reset_wrap", text="Reset All", icon="LOOP_BACK").part = "ALL"


class WW_PT_vehicle_accessories(BikeSubPanel, bpy.types.Panel):
    bl_label = "Accessories"
    header_icon = "PLUGIN"

    def draw(self, context):
        layout = self.layout
        bike = ops_vehicle.active_bike(context)
        root = ops_vehicle.export_root(context)
        for part in vehicle_table.ACCESSORY_PARTS:
            accessory_id = int(bike.get(vehicle_import.ACCESSORY + str(part), 0) or 0)
            row_data = vehicle_table.accessory(root, accessory_id) if accessory_id else None
            row = layout.row(align=True)
            text = vehicle_table.accessory_label(row_data) if row_data is not None else "None"
            icon = vehicle_previews.accessory_icon(root, accessory_id) if accessory_id else 0
            row.label(text="Accessory %d" % part)
            row.menu("WW_MT_vehicle_accessory_%d" % part, text=text,
                     **({"icon_value": icon} if icon else {}))
            armature = accessories.accessory_armature(bike, part)
            if armature is not None:
                hidden = armature.hide_render
                row.operator("ww.toggle_accessory", text="", icon="HIDE_ON" if hidden else "HIDE_OFF").part = part


class WW_PT_vehicle_frame_parts(BikeSubPanel, bpy.types.Panel):
    bl_label = "Frame Parts"
    header_icon = "MESH_DATA"
    game_icon = "SP_IconMotorcycleDev"

    def draw(self, context):
        layout = self.layout
        bike = ops_vehicle.active_bike(context)
        for item in frame_parts.ITEMS:
            on = frame_parts.is_on(bike, item)
            layout.operator("ww.toggle_frame_part", text=frame_parts.ITEM_LABELS[item],
                            icon="CHECKBOX_HLT" if on else "CHECKBOX_DEHLT", depress=on).item = item
        if frame_glow.objects(bike, context.scene):
            shown = frame_glow.is_shown(bike)
            layout.operator("ww.toggle_frame_glow", text="Frame Glow",
                            icon="CHECKBOX_HLT" if shown else "CHECKBOX_DEHLT", depress=shown)


class WW_PT_vehicle_frame_effects(BikeSubPanel, bpy.types.Panel):
    bl_label = "Default Effects"
    header_icon = "LIGHT"
    game_icon = "SP_RoleBofang2"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        bike = ops_vehicle.active_bike(context)
        root = ops_vehicle.export_root(context)
        placed = frame_effects.is_placed(bike)
        layout.operator("ww.place_frame_effects", text="Remove Default Effects" if placed else "Place Default Effects",
                        icon="TRASH" if placed else "ADD")
        if not placed:
            return
        frame = vehicle_table.frame(root, int(bike.get(vehicle_import.FRAME, 0)))
        column = layout.column(align=True)
        drawn = frame_effects.objects_by_cue(bike, context.scene)
        for row in frame_effects.rows(root, frame):
            if not drawn.get(str(row["cue"])):
                continue
            shown = frame_effects.is_shown(bike, row["cue"])
            column.operator("ww.toggle_frame_effect", text=frame_effects.label(row),
                            icon="HIDE_OFF" if shown else "HIDE_ON", depress=shown).cue = str(row["cue"])


PANELS = (WW_MT_vehicle_bike, WW_PT_vehicle, WW_PT_vehicle_wraps, WW_PT_vehicle_accessories, WW_PT_vehicle_frame_parts,
          WW_PT_vehicle_frame_effects)


def register():
    for cls in PANELS:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(PANELS):
        bpy.utils.unregister_class(cls)
