"""The Mech panel's operators: Import Mech, Apply Preset, Set Part, Reset Paint."""

import bpy
from bpy.props import EnumProperty, IntProperty

from ..core import prefs
from ..mech import mech_dye, mech_import, mech_table
from . import ops_setup, picker
from .ops_vehicle import finish, new_context_for, select_only
from .panel_mech import active_mech

_mech_items = {}            # kept alive: Blender keeps no copy of dynamic enum strings
_CATEGORIES = [(c, mech_dye.PART_LABELS[c], "") for c in mech_dye.PARTS]


def export_root(context):
    return picker.export_root(context)


def mech_enum(self, context):
    root = export_root(context)
    key = str(root)
    if key not in _mech_items:
        _mech_items[key] = [(str(r["id"]), mech_table.label(r), "", i) for i, r in enumerate(mech_table.mechs(root))] \
            or [("0", "No mech table in the export", "", 0)]
    return _mech_items[key]


class WW_OT_import_mech(ops_setup.AfterDialog, bpy.types.Operator):
    """Import the mech with its default parts, ready for paint"""
    bl_idname = "ww.import_mech"
    bl_label = "Import Mech"
    bl_options = {"REGISTER", "UNDO"}

    mech: EnumProperty(name="Mech", items=mech_enum)

    @classmethod
    def poll(cls, context):
        if prefs.get(context) is None or mech_table.table(export_root(context)) is None:
            cls.poll_message_set("the export has no mech table")
            return False
        return context.mode == "OBJECT"

    def invoke(self, context, event):
        if len(mech_table.mechs(export_root(context))) <= 1:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Import")

    def progress_name(self, context):
        return "the mech"

    def run(self, context, progress=None):
        from ..core import pipeline
        root = export_root(context)
        row = mech_table.mech(root, int(self.mech)) if self.mech else mech_table.mech(root)
        if row is None:
            return finish(self, False, "the export has no mech")
        made = None
        try:
            made = mech_import.import_mech(new_context_for(context), root, row,
                                           on_stage=progress.on_stage if progress else None)
        except pipeline.PreCheckFailed as failure:
            return finish(self, False, str(failure))
        if made is None:
            return finish(self, False, "the mech has no parts in the export")
        select_only(context, made)
        return finish(self, True, "Imported %s" % mech_table.label(row))


class MechOperator:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_mech(context) is None:
            cls.poll_message_set("select a mech imported with Import Mech")
            return False
        return True


class WW_OT_mech_apply_preset(MechOperator, bpy.types.Operator):
    """Put a preset's parts and paint on the selected mech"""
    bl_idname = "ww.mech_apply_preset"
    bl_label = "Apply Preset"

    preset: IntProperty(name="Preset", default=0)

    def execute(self, context):
        root, export = active_mech(context), export_root(context)
        ok, message = mech_import.apply_preset(root, mech_table.preset(export, self.preset), export,
                                               new_context_for(context))
        return finish(self, ok, message)


class WW_OT_mech_set_part(MechOperator, bpy.types.Operator):
    """Show another part of this category; the paint stays"""
    bl_idname = "ww.mech_set_part"
    bl_label = "Set Part"

    category: EnumProperty(items=_CATEGORIES)
    part: IntProperty(name="Part", default=0)

    def execute(self, context):
        ok = mech_import.set_variant(active_mech(context), self.category, self.part, new_context_for(context),
                                     export_root(context))
        return finish(self, ok, "Part shown" if ok else "that part's mesh is not in the export")


class WW_OT_mech_reset_part(MechOperator, bpy.types.Operator):
    """Put the paint of one category, or of every category, back to the original colours"""
    bl_idname = "ww.mech_reset_part"
    bl_label = "Reset Paint"

    category: EnumProperty(items=_CATEGORIES + [("ALL", "All", "")], default="ALL")

    def execute(self, context):
        root, export = active_mech(context), export_root(context)
        if self.category == "ALL":
            mech_import.reset_all(root, export)
            root.pop("ww_mech_preset", None)
        else:
            mech_import.reset_part(root, self.category, export)
        return {"FINISHED"}


class WW_OT_mech_zone_default(MechOperator, bpy.types.Operator):
    """Use the part's original colour for this paint zone"""
    bl_idname = "ww.mech_zone_default"
    bl_label = "No change"

    category: EnumProperty(items=_CATEGORIES)
    zone: IntProperty(name="Zone", default=0, min=0, max=3)

    def execute(self, context):
        root, export = active_mech(context), export_root(context)
        part_row = mech_table.part(export, root.get(mech_import.VARIANT + self.category))
        found = mech_table.default_colors(export, part_row)
        if self.zone < len(found):
            setattr(root, mech_dye.prop_name(self.category, self.zone), tuple(found[self.zone]))
        return {"FINISHED"}


CLASSES = (WW_OT_import_mech, WW_OT_mech_apply_preset, WW_OT_mech_set_part, WW_OT_mech_reset_part,
           WW_OT_mech_zone_default)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
