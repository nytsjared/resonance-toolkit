"""The Vehicle panel's operators and the wrap shelf: Import Vehicle, the part rows, wraps, accessories, frame parts,
Rebuild,
Remove, Set Up Wrap Library, and the viewport asset shelf whose click applies a wrap."""

import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty

from ..core import package, prefs
from ..core import report as report_module
from ..vehicle import accessories, frame_effects, frame_glow, frame_parts, vehicle_import, vehicle_previews, vehicle_table, wrap_library, wraps
from . import ops_catalog, ops_setup, picker

SHELF_ID = "VIEW3D_AST_ww_vehicle"
WRAP_CATALOG_IDS = frozenset(wrap_library.catalog_id(part) for part in vehicle_table.PARTS)
PART_ITEMS = [(p, vehicle_table.PART_LABELS[p], "") for p in vehicle_table.PARTS]
_frame_items = {}          # kept alive: Blender keeps no copy of dynamic enum strings
_pick_items = {}


def export_root(context):
    return picker.export_root(context)


def active_bike(context):
    return vehicle_import.bike_of(context.active_object) if context.active_object is not None else None


def new_context_for(context):
    """A function making an import context for a mesh, with the stored shader, compendium and export paths."""
    from ..core import pipeline
    addon_prefs = prefs.get(context)

    def make(mesh):
        return pipeline.new_context(model_path=mesh, shader_blend=prefs.blend_choice(package.SHADER, context),
                                    export_root_override=addon_prefs.export_root_override,
                                    compendium_blend=prefs.blend_choice(package.COMPENDIUM, context))
    return make


def finish(operator, ok, message, report=None):
    """Report a result on the status line; the run's warnings go to the console. Returns the operator result."""
    for category, line in (report.warnings if report is not None else ()):
        print("Resonance Toolkit: [%s] %s" % (category, line))
    if ok and report is not None and report.warnings:
        message += " (%d warning%s, see the console)" % (len(report.warnings), "" if len(report.warnings) == 1 else "s")
    operator.report({"INFO"} if ok else {"WARNING"}, message)
    return {"FINISHED"} if ok else {"CANCELLED"}


# ---------------------------------------------------------------------- Import Vehicle

def frame_items(self, context):
    """The frames for the import dialog, built once per export: Blender keeps no copy of a dynamic enum's strings, so
    a list rebuilt on every redraw shows freed text and icons."""
    root = export_root(context)
    key = str(root)
    if key not in _frame_items:
        items = []
        for index, row in enumerate(vehicle_table.frames(root)):
            owner = vehicle_table.frame_owner(row)
            items.append((str(row["id"]), vehicle_table.frame_label(row, root),
                          ("%s's bike" % owner) if owner else "The default bike",
                          vehicle_previews.frame_icon(root, row), index))
        _frame_items[key] = items or [("0", "No vehicle table in the export", "", 0, 0)]
    return _frame_items[key]


class WW_OT_import_vehicle(ops_setup.AfterDialog, bpy.types.Operator):
    """Import a bike frame with its materials, outlines and light, ready for wraps and accessories"""
    bl_idname = "ww.import_vehicle"
    bl_label = "Import Vehicle"
    bl_options = {"REGISTER", "UNDO"}

    frame: EnumProperty(name="Frame", items=frame_items)

    @classmethod
    def poll(cls, context):
        if prefs.get(context) is None or vehicle_table.table(export_root(context)) is None:
            cls.poll_message_set("the export has no vehicle table (run Essentials > Model names in the Studio)")
            return False
        return context.mode == "OBJECT"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Import")

    def draw(self, context):
        layout = self.layout
        layout.template_icon_view(self, "frame", show_labels=True, scale=6.0, scale_popup=6.0)
        root = export_root(context)
        row = vehicle_table.frame(root, int(self.frame or 0))
        if row is not None:
            layout.label(text=vehicle_table.frame_label(row, root), icon="AUTO")

    def progress_name(self, context):
        root = export_root(context)
        row = vehicle_table.frame(root, int(self.frame or 0))
        return vehicle_table.frame_label(row, root) if row is not None else "the bike"

    def run(self, context, progress=None):
        from ..core import pipeline
        root = export_root(context)
        row = vehicle_table.frame(root, int(self.frame or 0))
        if row is None:
            return finish(self, False, "pick a frame")
        mesh = vehicle_table.package_file(root, row.get("mesh"), ".uemodel")
        if mesh is None:
            return finish(self, False, "%s's mesh is not in the export" % vehicle_table.frame_label(row, root))
        ctx = new_context_for(context)(mesh)
        try:
            bike = vehicle_import.import_vehicle(ctx, row, on_stage=progress.on_stage if progress else None)
        except pipeline.PreCheckFailed as failure:
            return finish(self, False, str(failure))
        if bike is None:
            return finish(self, False, "the frame imported no armature", ctx.report)
        select_only(context, bike)
        return finish(self, True, "Imported %s" % vehicle_table.frame_label(row, root), ctx.report)


def select_only(context, obj):
    for other in context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


# ---------------------------------------------------------------------- parts and wraps

class BikeOperator:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_bike(context) is None:
            cls.poll_message_set("select a bike imported with Import Vehicle")
            return False
        return True


class WW_OT_select_part(BikeOperator, bpy.types.Operator):
    """Select this part of the bike"""
    bl_idname = "ww.vehicle_select_part"
    bl_label = "Select Part"

    part: EnumProperty(items=PART_ITEMS)

    def execute(self, context):
        bike = active_bike(context)
        obj = vehicle_import.part_objects(bike).get(self.part)
        context.scene.ww_vehicle_part = self.part
        if obj is None:
            return finish(self, False, "this bike has no %s part" % vehicle_table.PART_LABELS[self.part])
        select_only(context, obj)
        return {"FINISHED"}


class WW_OT_apply_wrap(bpy.types.Operator):
    """Apply this wrap to its part of the selected bike"""
    bl_idname = "ww.apply_wrap"
    bl_label = "Apply Wrap"
    bl_options = {"REGISTER", "UNDO"}

    wrap_id: IntProperty(name="Wrap", default=0)
    # Filled by the asset shelf when a tile is clicked (Blender's asset reference properties).
    asset_library_type: EnumProperty(items=[(k, k.title(), "") for k in ("ALL", "LOCAL", "ESSENTIALS",
                                                                          "ONLINE_ESSENTIALS", "CUSTOM")],
                                     default="CUSTOM", options={"HIDDEN", "SKIP_SAVE"})
    asset_library_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    relative_asset_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return active_bike(context) is not None

    def execute(self, context):
        bike = active_bike(context)
        wrap_id = self.wrap_id
        asset = getattr(context, "asset", None)
        if not wrap_id and asset is not None:
            wrap_id = wrap_library.wrap_id_of(asset) or 0
        if not wrap_id and self.relative_asset_identifier:
            wrap_id = wrap_library.wrap_id_named(export_root(context), self.relative_asset_identifier) or 0
        if not wrap_id:
            return finish(self, False, "no wrap picked")
        report = report_module.Report()
        ok, message = wraps.apply_wrap(bike, wrap_id, export_root(context), context.scene, report)
        return finish(self, ok, message, report)


class WW_OT_reset_wrap(BikeOperator, bpy.types.Operator):
    """Put the frame's stock material back"""
    bl_idname = "ww.reset_wrap"
    bl_label = "Reset Wrap"

    part: EnumProperty(items=PART_ITEMS + [("ALL", "All", "")], default="ALL")

    def execute(self, context):
        bike = active_bike(context)
        report = report_module.Report()
        parts = vehicle_table.PARTS if self.part == "ALL" else (self.part,)
        results = [wraps.reset(bike, p, export_root(context), context.scene, report)
                   for p in parts if p in vehicle_import.part_objects(bike)]
        ok = bool(results) and all(r[0] for r in results)
        message = "All parts reset to the stock material" if self.part == "ALL" and ok else \
            (results[-1][1] if results else "this bike has no wrap parts")
        return finish(self, ok, message, report)


class WW_OT_copy_wrap_side(BikeOperator, bpy.types.Operator):
    """Apply the same design to the other side, when the game has one"""
    bl_idname = "ww.copy_wrap_side"
    bl_label = "Copy to Other Side"

    part: EnumProperty(items=PART_ITEMS[:2])

    def execute(self, context):
        report = report_module.Report()
        ok, message = wraps.copy_side(active_bike(context), self.part, export_root(context), context.scene, report)
        return finish(self, ok, message, report)


class WW_OT_copy_wraps_from(BikeOperator, bpy.types.Operator):
    """Copy another bike's wraps to this one"""
    bl_idname = "ww.copy_wraps_from"
    bl_label = "Copy Wraps From"

    source: StringProperty()

    def execute(self, context):
        bike = active_bike(context)
        source = bpy.data.objects.get(self.source)
        if source is None or not vehicle_import.is_bike(source):
            return finish(self, False, "no bike named %s" % self.source)
        report = report_module.Report()
        applied, skipped = wraps.copy_from(bike, source, export_root(context), context.scene, report)
        message = "Copied wraps from %s" % source.name
        if skipped:
            message += "; %s skipped" % ", ".join(vehicle_table.PART_LABELS[p] for p in skipped)
        return finish(self, bool(applied), message, report)


# ---------------------------------------------------------------------- accessories

class WW_OT_set_accessory(BikeOperator, bpy.types.Operator):
    """Put this accessory on the bike, or take the part's accessory off"""
    bl_idname = "ww.set_accessory"
    bl_label = "Set Accessory"

    part: IntProperty(default=1, min=1, max=2)
    accessory_id: IntProperty(default=0)

    def execute(self, context):
        from ..core import pipeline
        bike = active_bike(context)
        report = report_module.Report()
        row = vehicle_table.accessory(export_root(context), self.accessory_id) if self.accessory_id else None
        progress = ops_setup.Progress(context, vehicle_table.accessory_label(row)) \
            if row is not None and context.window is not None else None
        try:
            ok, message = accessories.set_accessory(bike, self.part, self.accessory_id, export_root(context),
                                                    new_context_for(context), report,
                                                    progress.on_stage if progress else None)
        except pipeline.PreCheckFailed as failure:
            return finish(self, False, str(failure))
        finally:
            if progress is not None:
                progress.end()
        select_only(context, bike)
        return finish(self, ok, message, report)


class WW_OT_toggle_accessory(BikeOperator, bpy.types.Operator):
    """Hide or show this accessory in the viewport and the render"""
    bl_idname = "ww.toggle_accessory"
    bl_label = "Hide or Show Accessory"

    part: IntProperty(default=1, min=1, max=2)

    def execute(self, context):
        hidden = accessories.toggle(active_bike(context), self.part)
        if hidden is None:
            return finish(self, False, "no accessory on part %d" % self.part)
        return {"FINISHED"}


def accessory_menu(part):
    class Menu(bpy.types.Menu):
        bl_idname = "WW_MT_vehicle_accessory_%d" % part
        bl_label = "Accessory %d" % part

        def draw(self, context):
            layout = self.layout
            root = export_root(context)
            item = layout.operator("ww.set_accessory", text="None", icon="X")
            item.part, item.accessory_id = part, 0
            for row in vehicle_table.accessories(root, part):
                item = layout.operator("ww.set_accessory", text=vehicle_table.accessory_label(row),
                                       icon_value=vehicle_previews.item_icon(root, row, "accessory"))
                item.part, item.accessory_id = part, row["id"]
    Menu.__name__ = "WW_MT_vehicle_accessory_%d" % part
    return Menu


ACCESSORY_MENUS = tuple(accessory_menu(p) for p in vehicle_table.ACCESSORY_PARTS)


# ---------------------------------------------------------------------- frame parts

class WW_OT_toggle_frame_part(BikeOperator, bpy.types.Operator):
    """Put this part of the frame's blueprint on the bike, or take it off"""
    bl_idname = "ww.toggle_frame_part"
    bl_label = "Frame Part"

    item: EnumProperty(items=[(i, frame_parts.ITEM_LABELS[i], "") for i in frame_parts.ITEMS])

    def execute(self, context):
        from ..core import pipeline
        bike = active_bike(context)
        report = report_module.Report()
        placing = not frame_parts.is_on(bike, self.item)
        progress = ops_setup.Progress(context, frame_parts.ITEM_LABELS[self.item], verb="Placing")             if placing and context.window is not None else None
        try:
            ok, message = frame_parts.toggle(
                bike, self.item, export_root(context), new_context_for(context), report,
                progress.stages if progress else None)
        except pipeline.PreCheckFailed as failure:
            return finish(self, False, str(failure))
        finally:
            if progress is not None:
                progress.end()
        select_only(context, bike)
        return finish(self, ok, message, report)


class WW_OT_toggle_frame_glow(BikeOperator, bpy.types.Operator):
    """Show or hide the glow the frame's blueprint carries, in the viewport and the render"""
    bl_idname = "ww.toggle_frame_glow"
    bl_label = "Frame Glow"

    def execute(self, context):
        bike = active_bike(context)
        if not frame_glow.objects(bike, context.scene):
            return finish(self, False, "this frame has no glow")
        frame_glow.show(bike, context.scene, not frame_glow.is_shown(bike))
        return {"FINISHED"}


class WW_OT_place_frame_effects(BikeOperator, bpy.types.Operator):
    """Place the frame's default effects (its four buffs' cues) on the bike, or take them off"""
    bl_idname = "ww.place_frame_effects"
    bl_label = "Default Effects"

    def execute(self, context):
        bike = active_bike(context)
        if frame_effects.is_placed(bike):
            frame_effects.remove(bike, context.scene)
            return finish(self, True, "Default effects removed from %s" % bike.name)
        report = report_module.Report()
        progress = ops_setup.Progress(context, "the default effects", verb="Placing")             if context.window is not None else None
        try:
            ok, message = place_frame_effects(context, bike, report, progress)
        finally:
            if progress is not None:
                progress.end()
        select_only(context, bike)
        return finish(self, ok, message, report)


def place_frame_effects(context, bike, report, progress=None):
    return frame_effects.place(bike, export_root(context), prefs.shader_blend(context), prefs.compendium_blend(context),
                               report, progress.step if progress else None)


class WW_OT_toggle_frame_effect(BikeOperator, bpy.types.Operator):
    """Show or hide this default effect in the viewport and the render"""
    bl_idname = "ww.toggle_frame_effect"
    bl_label = "Show or Hide Effect"

    cue: StringProperty()

    def execute(self, context):
        bike = active_bike(context)
        frame_effects.show_cue(bike, context.scene, self.cue, not frame_effects.is_shown(bike, self.cue))
        return {"FINISHED"}


# ---------------------------------------------------------------------- the bike

class WW_OT_rebuild_vehicle(BikeOperator, ops_setup.AfterDialog, bpy.types.Operator):
    """Import the bike's frame again; its wraps, accessories and frame parts are kept"""
    bl_idname = "ww.rebuild_vehicle"
    bl_label = "Rebuild Vehicle"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Rebuild %s?" % active_bike(context).name,
            message="Rebuilds the meshes and materials. Wraps, accessories and frame parts are kept.", confirm_text="Rebuild")

    progress_verb = "Rebuilding"

    def progress_name(self, context):
        bike = active_bike(context)
        return bike.name if bike is not None else "the bike"

    def run(self, context, progress=None):
        from ..core import pipeline, remove_character
        bike = active_bike(context)
        root = export_root(context)
        frame = vehicle_table.frame(root, int(bike.get(vehicle_import.FRAME, 0)))
        if frame is None:
            return finish(self, False, "the bike's frame is not in the export's vehicle table")
        kept_wraps = {p: int(bike.get(vehicle_import.WRAP + p, 0) or 0) for p in vehicle_table.PARTS}
        kept_accessories = {p: int(bike.get(vehicle_import.ACCESSORY + str(p), 0) or 0)
                            for p in vehicle_table.ACCESSORY_PARTS}
        kept_parts = frame_parts.recorded(bike)
        glow_shown = frame_glow.is_shown(bike)
        effects_placed = frame_effects.is_placed(bike)
        effects_hidden = bike.get(frame_effects.HIDDEN)
        report = report_module.Report()
        mesh = vehicle_table.package_file(root, frame.get("mesh"), ".uemodel")
        if mesh is None:                # checked before the bike goes, so a missing file leaves it in place
            return finish(self, False, "the bike's frame mesh is not in the export")
        remove_character.run(bike, report)
        ctx = new_context_for(context)(mesh)
        try:
            bike = vehicle_import.import_vehicle(ctx, frame, on_stage=progress.stages("frame") if progress else None)
        except pipeline.PreCheckFailed as failure:
            return finish(self, False, str(failure))
        if bike is None:
            return finish(self, False, "the frame imported no armature", ctx.report)
        if not glow_shown:
            frame_glow.show(bike, context.scene, False)
        if progress is not None:
            progress.step("the wraps")
        for wrap_id in kept_wraps.values():
            if wrap_id:
                wraps.apply_wrap(bike, wrap_id, root, context.scene, report)
        for part, accessory_id in kept_accessories.items():
            if accessory_id:
                on_stage = progress.stages("accessory %d" % part) if progress else None
                accessories.set_accessory(bike, part, accessory_id, root, new_context_for(context), report,
                                          on_stage)
        for item in kept_parts:
            frame_parts.place_item(bike, item, root, new_context_for(context), report,
                                   progress.stages if progress else None)
        if effects_placed:
            bike[frame_effects.HIDDEN] = effects_hidden or "[]"
            place_frame_effects(context, bike, report, progress)
        select_only(context, bike)
        return finish(self, True, "Rebuilt %s; wraps and accessories re-applied" % bike.name, report)


class WW_OT_remove_vehicle(BikeOperator, bpy.types.Operator):
    """Remove the bike with its materials, accessories and frame parts"""
    bl_idname = "ww.remove_vehicle"
    bl_label = "Remove Vehicle"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Remove %s?" % active_bike(context).name,
            message="Deletes its collection, materials and accessories. Ctrl+Z brings it back.", confirm_text="Remove")

    def execute(self, context):
        from ..core import remove_character
        bike = active_bike(context)
        name = bike.name
        remove_character.run(bike)
        return finish(self, True, "Removed %s" % name)


class WW_OT_setup_wrap_library(bpy.types.Operator):
    """Write the wrap library and add it to Preferences > File Paths > Asset Libraries"""
    bl_idname = "ww.setup_wrap_library"
    bl_label = "Set Up Wrap Library"

    @classmethod
    def poll(cls, context):
        if vehicle_table.table(export_root(context)) is None:
            cls.poll_message_set("the export has no vehicle table")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Set up the wrap library?",
            message='Adds the asset library "%s" to Preferences > File Paths and writes one asset per wrap into %s.'
                    % (wrap_library.LIBRARY_NAME, wrap_library.folder()), confirm_text="Set Up")

    def execute(self, context):
        if wrap_library.shared() is not None:
            # The wraps already live in the model library: its Preferences entry was what was missing.
            wrap_library.register_library()
            wrap_library.tidy_entries()
            context.preferences.is_dirty = True
            prefs.save(self)
            return finish(self, True, "Wrap library ready: the model library is registered again")
        report = report_module.Report()
        count = wrap_library.build(export_root(context), report)
        if not count:
            return finish(self, False, "no wraps written", report)
        wrap_library.register_library()
        wrap_library.tidy_entries()
        context.preferences.is_dirty = True
        prefs.save(self)
        ops_catalog.refresh_library(context)
        return finish(self, True, "Wrap library set up: %d wraps" % count, report)


class WW_OT_show_wrap_shelf(bpy.types.Operator):
    """Show the asset shelf in this viewport"""
    bl_idname = "ww.show_wrap_shelf"
    bl_label = "Show Wrap Shelf"

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def execute(self, context):
        context.space_data.show_region_asset_shelf = True
        return {"FINISHED"}


# ---------------------------------------------------------------------- the shelf

class VIEW3D_AST_ww_vehicle(bpy.types.AssetShelf):
    bl_space_type = "VIEW_3D"
    bl_idname = SHELF_ID
    bl_activate_operator = "WW_OT_apply_wrap"
    bl_default_preview_size = 96
    bl_options = {"DEFAULT_VISIBLE", "STORE_ENABLED_CATALOGS_IN_PREFERENCES", "NO_ASSET_DRAG"}

    @classmethod
    def poll(cls, context):
        bike = active_bike(context)
        return (context.mode == "OBJECT" and bike is not None and bool(vehicle_import.part_objects(bike))
                and wrap_library.state() == "ready")

    @classmethod
    def asset_poll(cls, asset):
        # Blender calls this for every asset of every library on each hover (thousands of calls), and an asset's file
        # path is slow to read: the wraps' three catalog ids, the same in the old and the shared wrap file, are the
        # whole test.
        return asset.metadata.catalog_id in WRAP_CATALOG_IDS


# ---------------------------------------------------------------------- the fallback picker

def pick_items(self, context):
    """The active part's wraps, for the picker shown without the library: stock first, ids as identifiers."""
    root = export_root(context)
    part = context.scene.ww_vehicle_part
    key = (str(root), part)
    if key not in _pick_items:
        labels = vehicle_table.wrap_labels(root)
        items = [("0", "Stock", "The frame's own material", "X", 0)]
        for index, row in enumerate(vehicle_table.wraps(root, part), start=1):
            items.append((str(row["id"]), labels.get(row["id"], str(row["id"])), vehicle_table.quality_name(row),
                          vehicle_previews.wrap_icon(root, row["id"]), index))
        _pick_items[key] = items
    return _pick_items[key]


def pick_update(self, context):
    bike = active_bike(context)
    if bike is None:
        return
    root = export_root(context)
    report = report_module.Report()
    wrap_id = int(context.scene.ww_wrap_pick or 0)
    if wrap_id:
        wraps.apply_wrap(bike, wrap_id, root, context.scene, report)
    else:
        wraps.reset(bike, context.scene.ww_vehicle_part, root, context.scene, report)
    for category, line in report.warnings:
        print("Resonance Toolkit: [%s] %s" % (category, line))


CLASSES = (WW_OT_import_vehicle, WW_OT_select_part, WW_OT_apply_wrap, WW_OT_reset_wrap, WW_OT_copy_wrap_side,
           WW_OT_copy_wraps_from, WW_OT_set_accessory, WW_OT_toggle_accessory, WW_OT_toggle_frame_part, WW_OT_toggle_frame_glow,
           WW_OT_place_frame_effects, WW_OT_toggle_frame_effect,
           WW_OT_rebuild_vehicle,
           WW_OT_remove_vehicle, WW_OT_setup_wrap_library, WW_OT_show_wrap_shelf, VIEW3D_AST_ww_vehicle) \
    + ACCESSORY_MENUS


def register():
    vehicle_previews.register()
    bpy.types.Scene.ww_vehicle_part = EnumProperty(name="Part", items=PART_ITEMS, default="AL")
    bpy.types.Scene.ww_wrap_pick = EnumProperty(name="Wrap", items=pick_items, update=pick_update)
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.ww_wrap_pick
    del bpy.types.Scene.ww_vehicle_part
    vehicle_previews.unregister()
