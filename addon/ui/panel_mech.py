"""The Mech panel (3D Viewport > Sidebar > WuWa): a header row for the selected mech with its menu, a Presets sub-panel
(the game's recommended looks as an icon grid) and a Parts sub-panel with one box per part (Head, Torso, Legs,
Thrusters, Weapon), each with its four paint zones as colour wheels. A colour change moves one object property; the
shader reads it through an Attribute node, so the view answers at once."""

import bpy
from bpy.props import EnumProperty

from ..mech import mech_dye, mech_import, mech_slots, mech_table
from . import picker
from .panel import Panel

ROOT_MARK = "ww_mech_root"
PRESET_KEY = "ww_mech_preset"       # on the root: the id of the preset last applied
TOLERANCE = 1e-3                    # two colours this close count as the same
NO_EXPORT = "Export folder not found. Set it in the add-on preferences."
NO_TABLE = "The export has no mech table (re-run Essentials > Model names in the FModel fork)."

_preset_items = {}                  # kept alive: Blender keeps no copy of dynamic enum strings


def active_mech(context):
    obj = context.active_object
    while obj is not None:
        if obj.get(ROOT_MARK):
            return obj
        obj = obj.parent
    return None


def same_color(a, b):
    return all(abs(float(x) - float(y)) <= TOLERANCE for x, y in zip(tuple(a)[:3], tuple(b)[:3]))


def part_defaults(root, export, category):
    """The four default colours of the part shown for a category (empty when the table has none)."""
    part_row = mech_table.part(export, root.get(mech_import.VARIANT + category))
    return mech_table.default_colors(export, part_row)


def active_preset(root, export):
    found = root.get(PRESET_KEY)
    return mech_table.preset(export, found) if found else None


def is_modified(root, export, preset):
    """True when the mech's parts or colours differ from the preset's."""
    for category, (part_id, colors) in mech_slots.preset_plan(export, preset).items():
        if part_id and part_id != root.get(mech_import.VARIANT + category):
            return True
        for zone, wanted in enumerate(colors):
            if not same_color(mech_dye.zone_color(root, category, zone), wanted):
                return True
    return False


# ---------------------------------------------------------------------- icons

def icon_id(key, path):
    """The preview icon id of an image file, loaded once; 0 when there is no file."""
    if path is None:
        return 0
    from ..vehicle import vehicle_previews
    previews = vehicle_previews.collection()
    found = previews.get(key)
    if found is None:
        found = previews.load(key, str(path), "IMAGE")
    return found.icon_id


def row_icon(export, prefix, row, size="icon_80"):
    return icon_id("mech_%s_%s" % (prefix, (row or {}).get("id")), mech_table.icon_file(export, row, size)) \
        if row is not None else 0


def category_icon(export, category):
    return row_icon(export, "type", mech_table.part_type(export, category))


# ---------------------------------------------------------------------- preset picker

def _picker_presets(context):
    """[preset row] of the selected mech's recommended presets."""
    root, export = active_mech(context), picker.export_root(context)
    if root is None or export is None:
        return []
    return mech_table.presets(export, root.get(mech_import.MECH_ID))


def preset_items(self, context):
    export = picker.export_root(context)
    found = _picker_presets(context)
    key = (str(export), tuple(p.get("id") for p in found))
    if key not in _preset_items:
        items = [(str(p.get("id")), mech_table.label(p), "Applies the look to this mech: parts and paint.",
                  row_icon(export, "preset", p, "card"), i) for i, p in enumerate(found)]
        _preset_items.clear()
        _preset_items[key] = items or [("none", "No presets in the export", "", 0, 0)]
    return _preset_items[key]


def preset_get(self):
    context = bpy.context
    root = active_mech(context)
    wanted = str(root.get(PRESET_KEY)) if root is not None and root.get(PRESET_KEY) else None
    for item in preset_items(self, context):
        if item[0] == wanted:
            return item[4]
    return 0


def preset_set(self, value):
    context = bpy.context
    root, export = active_mech(context), picker.export_root(context)
    found = _picker_presets(context)
    if root is None or not 0 <= value < len(found):
        return
    from .ops_vehicle import new_context_for
    mech_import.apply_preset(root, found[value], export, new_context_for(context))


# ---------------------------------------------------------------------- operators and menu

class WW_OT_mech_reset_dye(bpy.types.Operator):
    bl_idname = "ww.mech_reset_dye"
    bl_label = "Reset Paint"
    bl_description = "Set the paint zones of one part, or of every part, back to white (no change)"
    bl_options = {"REGISTER", "UNDO"}

    part: bpy.props.StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return active_mech(context) is not None

    def execute(self, context):
        mech_dye.reset(active_mech(context), self.part or None)
        return {"FINISHED"}


class WW_MT_mech(bpy.types.Menu):
    bl_label = "Mech"
    bl_idname = "WW_MT_mech"

    def draw(self, context):
        self.layout.operator("ww.import_mech", icon="IMPORT")


# ---------------------------------------------------------------------- panels

def message_box(layout, text):
    box = layout.box()
    for line in text.split(". "):
        box.label(text=line if line.endswith(".") else line + ".")


def import_button(layout, enabled=True):
    row = layout.row()
    row.enabled = enabled
    row.scale_y = 1.2
    row.operator("ww.import_mech", icon="IMPORT")


def header_row(layout, root, export):
    row = layout.row(align=True)
    mech_row = mech_table.mech(export, root.get(mech_import.MECH_ID))
    text, model = root.name, mech_table.label(mech_row) if mech_row is not None else ""
    if model and model != text:
        text = "%s \u00b7 %s" % (text, model)
    icon = row_icon(export, "mech", mech_row)
    row.label(text=text, icon_value=icon) if icon else row.label(text=text, icon="ARMATURE_DATA")
    row.menu("WW_MT_mech", text="", icon="DOWNARROW_HLT")


class WW_PT_mech(Panel, bpy.types.Panel):
    bl_label = "Mech"
    header_icon = "ARMATURE_DATA"
    game_icon = "T_MechaIconParts01"
    bl_order = 12
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        root = active_mech(context)
        export = picker.export_root(context)
        if export is None:
            message_box(layout, NO_EXPORT)
            import_button(layout, False)
        elif mech_table.table(export) is None:
            message_box(layout, NO_TABLE)
            import_button(layout, False)
        elif root is None:
            layout.label(text="No mech selected", icon="INFO")
            import_button(layout)
        else:
            header_row(layout, root, export)


class MechSubPanel(Panel):
    bl_parent_id = "WW_PT_mech"

    @classmethod
    def poll(cls, context):
        return active_mech(context) is not None and mech_table.table(picker.export_root(context)) is not None


class WW_PT_mech_presets(MechSubPanel, bpy.types.Panel):
    bl_label = "Presets"
    header_icon = "BOOKMARKS"
    game_icon = "SP_IconVisionAssemble"

    def draw(self, context):
        layout = self.layout
        root, export = active_mech(context), picker.export_root(context)
        layout.label(text="Sets the parts and paint")
        if not _picker_presets(context):
            layout.label(text="No presets in the export.")
            return
        layout.label(text="Recommended")
        layout.template_icon_view(context.scene, "ww_mech_preset_pick", show_labels=True, scale=6.0, scale_popup=5.0)
        active = active_preset(root, export)
        if active is not None:
            modified = is_modified(root, export, active)
            layout.label(text="Active: %s%s" % (mech_table.label(active), " (modified)" if modified else ""))


def zone_cell(cell, root, export, category, zone, default, wanted):
    """One paint zone: its label (with the changed marker), the colour wheel and the No change button."""
    top = cell.row(align=True)
    top.label(text=mech_dye.ZONE_LABEL % (zone + 1))
    if wanted is not None and not same_color(mech_dye.zone_color(root, category, zone), wanted):
        top.label(text="", icon="DOT")
    cell.prop(root, mech_dye.prop_name(category, zone), text="")
    at_default = default is not None and same_color(mech_dye.zone_color(root, category, zone), default)
    button = cell.row()
    button.enabled = default is not None
    op = button.operator("ww.mech_zone_default", text="No change", depress=at_default)
    op.category, op.zone = category, zone


def variant_line(box, root, export, category):
    """Weapon-style variant buttons, only for a category with more than one part. Returns True when drawn."""
    found = mech_table.parts(export, category, root.get(mech_import.MECH_ID))
    if len(found) <= 1:
        return False
    shown = root.get(mech_import.VARIANT + category)
    column = box.column(align=True)
    for part_row in found:
        row = column.row(align=True)
        row.enabled = all(mech_table.package_file(export, m, ".uemodel") is not None
                          for m in mech_slots.part_meshes(export, part_row))
        icon = row_icon(export, "part", part_row)
        op = row.operator("ww.mech_set_part", text=mech_table.label(part_row), depress=part_row.get("id") == shown,
                          **({"icon_value": icon} if icon else {}))
        op.category, op.part = category, int(part_row.get("id") or 0)
    return True


class WW_PT_mech_parts(MechSubPanel, bpy.types.Panel):
    bl_label = "Parts"
    header_icon = "MESH_DATA"
    game_icon = "T_MechaIconParts02"

    def draw(self, context):
        layout = self.layout
        root, export = active_mech(context), picker.export_root(context)
        preset = active_preset(root, export)
        plan = mech_slots.preset_plan(export, preset) if preset is not None else {}
        for category in mech_dye.PARTS:
            box = layout.box()
            row = box.row(align=True)
            icon = category_icon(export, category)
            name = mech_dye.PART_LABELS[category]
            row.label(text=name, icon_value=icon) if icon else row.label(text=name, icon=mech_dye.PART_ICONS[category])
            found = mech_table.parts(export, category, root.get(mech_import.MECH_ID))
            if len(found) <= 1:
                standard = row.row()
                standard.alignment = "RIGHT"
                standard.enabled = False
                standard.label(text="Standard")
            row.operator("ww.mech_reset_part", text="", icon="LOOP_BACK").category = category
            variant_line(box, root, export, category)
            defaults = part_defaults(root, export, category)
            wanted = plan.get(category, (None, []))[1]
            grid = box.grid_flow(row_major=True, columns=2, align=False)
            for zone in mech_dye.ZONES:
                zone_cell(grid.column(), root, export, category, zone,
                          defaults[zone] if zone < len(defaults) else None,
                          wanted[zone] if zone < len(wanted) else None)
        layout.operator("ww.mech_reset_part", text="Reset All Paint", icon="LOOP_BACK").category = "ALL"


PANELS = (WW_OT_mech_reset_dye, WW_MT_mech, WW_PT_mech, WW_PT_mech_presets, WW_PT_mech_parts)


def register():
    mech_dye.register_props()
    bpy.types.Scene.ww_mech_preset_pick = EnumProperty(
        name="Preset", description="Applies the look to this mech: parts and paint.", items=preset_items,
        get=preset_get, set=preset_set)
    for cls in PANELS:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(PANELS):
        bpy.utils.unregister_class(cls)
    if hasattr(bpy.types.Scene, "ww_mech_preset_pick"):
        del bpy.types.Scene.ww_mech_preset_pick
    mech_dye.unregister_props()
