"""The model library's operators and its asset shelf: Set Up Model Library (the dialog and the build that writes a
kind a few hundred assets per timer step), Check Model Library, Update Library, Register Library, the Model Shelf
toggle, and the shelf's click: a confirm, then the same import Run Setup does with the tile's row in the parts list.

What the panel line shows comes from module state filled by the operators (`status`), never by reading the export
while drawing.
"""

import bpy
from bpy.props import BoolProperty, BoolVectorProperty, EnumProperty, StringProperty

from ..core import prefs
from ..library import asset_library, model_library
from . import ops_catalog, ops_setup, picker

SHELF_ID = "VIEW3D_AST_ww_models"
NOT_EXPORTED = "%s is not in the export any more; run Check Model Library"
# The Parts choice shows this many alternative groups and other parts at most.
ALTERNATIVES, OTHERS = 3, 8
# Two lines: one is cut off at the dialog's width.
ACCESSORY_NOTE = ("Its character is not selected, so it imports on its own,",
                  "at the origin.")
VIEW = "ww_library_view"
NO_VIEW = "NONE"
# The picker's items, built from the state file when it changes (Blender keeps no copy of dynamic enum strings), and
# the chosen view's filter, read once per change rather than once per asset.
_views = {"stamp": None, "items": []}
# What the shelf's `asset_poll` compares with, worked out once per view: Blender calls it for every asset of every
# library, several times over, each time the pointer moves onto another tile (about 7,000 calls per hover with every
# kind built). `ids` are the view's catalog ids. Reset by a view change and by a rebuild (the state file's stamp).
_poll = {"key": None, "ids": frozenset()}
# The open import dialog's Parts choice and its enum items (Blender keeps no copy of dynamic enum strings).
_parts = {"key": None, "choices": None, "items": {}, "base_model": None}
_clicked = {"key": None, "time": 0.0}       # the last tile clicked, against a second call for the same click
# The Set Up dialog's numbers (counted when it opens), the last Check's result and the build's progress.
_dialog = {"root": None, "items": None, "missing": None, "summary": None}
status = {"root": None, "checked": None, "new_catalogs": 0, "building": "", "line": ""}


def export_root(context):
    return picker.export_root(context)


def has_catalog(root):
    return root is not None and (root / model_library.catalog.CHARACTER).is_dir()


def counted(context, fresh=False):
    """(items, missing, summary) of the export, counted once per export (and again when `fresh`)."""
    root = export_root(context)
    if fresh or _dialog["root"] != root or _dialog["items"] is None:
        items, missing = model_library.all_items(root)
        _dialog.update(root=root, items=items, missing=missing, summary=model_library.summary(items, missing))
    return _dialog["items"], _dialog["missing"], _dialog["summary"]


def run_check(context, fresh=True):
    """Compare the export with what was built; the result goes to `status` for the panel."""
    items, _missing, _summary = counted(context, fresh)
    status["checked"] = model_library.check(items, asset_library.load_state())
    status["root"] = export_root(context)
    return status["checked"]


def check_quietly(context):
    """Check after Find Model's catalog was rebuilt, when there is a library to check."""
    if asset_library.state() == "ready" and has_catalog(export_root(context)):
        try:
            run_check(context)
        except OSError as error:
            print("Resonance Toolkit: model library check failed: %s" % error)


class Reporter:
    """Something with `report`, for `import_row` called from a script or a test."""
    def __init__(self):
        self.lines = []

    def report(self, level, message):
        self.lines.append((set(level), message))
        print("Resonance Toolkit: %s" % message)


def import_row(context, key, operator, parts=None, run=True, progress=None):
    """`import_row_steps` run at once; `progress` a `Progress`, or None."""
    from ..core import steps
    return steps.run_through(import_row_steps(context, key, operator, parts, run), progress)


def import_row_steps(context, key, operator, parts=None, run=True):
    """Put the library row `key` in the parts list as Find Model does (or, with `parts`, those split part files, as
    its "Parts of" does), then import it as Run Setup does (asking for the shader and compendium first, as Run Setup
    does, when they are not set). `run` False stops once the list is filled. A job (`core/steps.py`)."""
    root = export_root(context)
    if key.startswith(model_library.ACCESSORY_PREFIX):
        return (yield from import_accessory_alone(context, key, operator, run))
    row = model_library.row_for_key(root, key) if root is not None else None
    files = list(parts) if parts else (row.files if row is not None else [])
    if row is None or not all(f.is_file() for f in files):
        operator.report({"WARNING"}, NOT_EXPORTED % (row.name if row is not None else key))
        return {"CANCELLED"}
    if parts:
        picked, look = [(str(f), "") for f in parts], ""
    else:
        picked, look = model_library.pick_of(row)
    picker.apply_pick(context.scene, picker.FIND, -1, picked, look)
    if not run:
        return {"FINISHED"}
    _line, left = picker.left_note(row)
    if left:
        operator.report({"INFO"}, "Left to Import Blueprint Meshes: %s" % left)
    return (yield from run_import(context, operator))


def run_import(context, operator):
    """Run Setup's import of the parts list, asking for the shader and compendium first when they are not set. A job
    (`core/steps.py`)."""
    from . import ops_setup
    if prefs.get(context) is not None and context.window is not None:
        if prefs.shader_blend(context) is None:
            bpy.ops.ww.pick_shader_blend("INVOKE_DEFAULT", then_run=True)
            return {"FINISHED"}
        if prefs.compendium_blend(context) is None:
            bpy.ops.ww.pick_compendium_blend("INVOKE_DEFAULT", then_run=True)
            return {"FINISHED"}
    return (yield from ops_setup.setup_steps(context, operator))


def accessory_row(context, key):
    from ..importer import character_accessories
    try:
        accessory_id = int(key[len(model_library.ACCESSORY_PREFIX):])
    except ValueError:
        return None
    return character_accessories.accessory(export_root(context), accessory_id)


def import_accessory_alone(context, key, operator, run=True):
    """An accessory of the accessory table imported as a model of its own, at the origin. A job (`core/steps.py`)."""
    from ..importer import character_accessories as table
    root = export_root(context)
    row = accessory_row(context, key)
    mesh = table.package_file(root, table.variant_of(row).get("mesh"), ".uemodel") if row is not None else None
    if mesh is None:
        operator.report({"WARNING"}, NOT_EXPORTED % (table.label(row) if row is not None else key))
        return {"CANCELLED"}
    picker.apply_pick(context.scene, picker.FIND, -1, [(str(mesh), table.label(row))], "")
    if not run:
        return {"FINISHED"}
    return (yield from run_import(context, operator))


def put_accessory_on(context, key, character, operator):
    """Import an accessory and hang it on `character`, one of its owners, as the game does. A job
    (`core/steps.py`)."""
    from ..core import report as report_module
    from ..core import steps
    from ..importer import character_accessories as table
    from . import ops_vehicle
    row = accessory_row(context, key)
    if row is None:
        operator.report({"WARNING"}, NOT_EXPORTED % key)
        return {"CANCELLED"}
    report = report_module.Report()
    ok, message = yield from steps.stages(table.put_on_steps(character, row, export_root(context),
                                                             ops_vehicle.new_context_for(context), report))
    for category, line in report.warnings:
        print("Resonance Toolkit: [%s] %s" % (category, line))
    operator.report({"INFO"} if ok else {"WARNING"}, message)
    return {"FINISHED"} if ok else {"CANCELLED"}


def owner_selected(context, key):
    """The selected character's armature when the accessory `key` is one of its, else None."""
    from ..importer import character_accessories as table
    from . import selection
    row = accessory_row(context, key)
    character = selection.character_armature(context) if row is not None else None
    if character is None or table.owner_of(row, export_root(context), character) is None:
        return None
    return character


# ---------------------------------------------------------------------- Set Up

def kind_properties():
    return {"use_" + kind.name: BoolProperty(name=kind.label, default=kind.default) for kind in model_library.KINDS}


class WW_OT_library_setup(bpy.types.Operator):
    """Write the model library (one picture tile per importable model) and add it to Preferences > File Paths >
    Asset Libraries. Run it again if the library files were deleted or moved"""
    bl_idname = "ww.library_setup"
    bl_label = "Set Up Model Library"

    __annotations__ = kind_properties()

    @classmethod
    def poll(cls, context):
        root = export_root(context)
        if root is None:
            cls.poll_message_set("Choose the export folder first (Import ▸ Get Started, or the Preferences)")
            return False
        if not has_catalog(root):
            cls.poll_message_set("the export folder holds no Client/Content/Aki/Character")
            return False
        return not status["building"]

    def invoke(self, context, event):
        _items, _missing, summary = counted(context, fresh=True)
        built = asset_library.load_state()["kinds"]
        for kind in model_library.KINDS:
            tiles, pictured = summary[kind.name][:2]
            on = kind.name in built or (kind.default and pictured > 0)
            setattr(self, "use_" + kind.name, bool(on and tiles))
        return context.window_manager.invoke_props_dialog(self, width=640, title="Set Up Model Library",
                                                          confirm_text="Set Up")

    def draw(self, context):
        layout = self.layout
        _items, missing, summary = counted(context)
        column = layout.column(align=True)
        column.label(text='Adds "%s" to Preferences > File Paths > Asset Libraries.' % asset_library.LIBRARY_NAME,
                     icon="INFO")
        column.label(text="Files: %s" % asset_library.folder(create=False))
        layout.separator()
        for kind in model_library.KINDS:
            tiles, pictured, _gone, size, seconds = summary[kind.name]
            row = layout.split(factor=0.3)
            check = row.row()
            check.enabled = tiles > 0 and pictured > 0
            check.prop(self, "use_" + kind.name)
            if not tiles:
                row.label(text="none in the export")
            elif not pictured:
                row.label(text="%s tiles, no pictures: export the %s thumbnails in the Studio first"
                               % (format(tiles, ","), kind.thumbnails or kind.label))
            else:
                row.label(text="%s tiles · %s pictured · %s · %s"
                               % (format(tiles, ","), format(pictured, ","), size_text(size), time_text(seconds)))
        gone = sum(missing.values())
        if gone:
            layout.label(text="%s in the game but not exported are left out" % format(gone, ","), icon="GHOST_DISABLED")
        from ..vehicle import vehicle_table
        if vehicle_table.table(export_root(context)) is not None:
            layout.label(text="The vehicle wraps move into this library (the old wrap library entry is removed)",
                         icon="AUTO")

    def execute(self, context):
        chosen = [kind.name for kind in model_library.KINDS if getattr(self, "use_" + kind.name)]
        if not chosen:
            self.report({"WARNING"}, "choose at least one kind")
            return {"CANCELLED"}
        asset_library.register_library()
        context.preferences.is_dirty = True
        prefs.save(self)                    # without it a restart forgets the entry when Preferences do not auto-save
        move_wraps(context, self)
        if context.window is None:
            model_library.build_kinds(export_root(context), chosen)
            return {"FINISHED"}
        bpy.ops.ww.library_build("INVOKE_DEFAULT", kinds=",".join(chosen))
        return {"FINISHED"}             # the build runs in steps on its own


def move_wraps(context, operator):
    """Write the wraps into this library's folder and drop the wrap library of their own."""
    from ..core import report as report_module
    from ..vehicle import vehicle_table, wrap_library
    root = export_root(context)
    if vehicle_table.table(root) is None:
        return
    report = report_module.Report()
    if wrap_library.build(root, report, into_model_library=True):
        wrap_library.move_to_model_library()
    for category, line in report.warnings:
        print("Resonance Toolkit: [%s] %s" % (category, line))


def size_text(megabytes):
    return "%.1f MB" % megabytes if megabytes < 1000 else "%.1f GB" % (megabytes / 1024)


def time_text(seconds):
    return "under a second" if seconds < 1 else ("%d s" % round(seconds) if seconds < 90 else
                                                 "%d min" % round(seconds / 60))


class WW_OT_library_build(bpy.types.Operator):
    """Write the chosen kinds of the model library, a few hundred tiles at a time (Esc cancels; a cancelled kind
    keeps its previous file)"""
    bl_idname = "ww.library_build"
    bl_label = "Build Model Library"
    bl_options = {"INTERNAL"}

    kinds: StringProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        if status["building"]:                  # one build at a time, even before the first one's first step
            return {"CANCELLED"}
        items, _missing, _summary = counted(context)
        self.queue = [name for name in self.kinds.split(",") if name in items]
        if not self.queue:
            return {"CANCELLED"}
        status["building"] = "starting (Esc cancels)"
        self.items = items
        self.build = None
        self.catalogs_before = set(asset_library.read_catalogs())
        self.total = sum(len(items[name]) for name in self.queue)
        self.done_before = 0
        self.written = []
        wm = context.window_manager
        self.timer = wm.event_timer_add(0.01, window=context.window)
        wm.progress_begin(0, max(1, self.total))
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC":
            if self.build is not None:
                self.build.cancel()
            return self.end(context, cancelled=True)
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if self.build is None:
            name = self.queue.pop(0)
            self.build = model_library.make_build(name, self.items[name])
        more = self.build.step()
        done = self.done_before + self.build.done
        context.window_manager.progress_update(done)
        status["building"] = "%s %d / %d (Esc cancels)" % (model_library.BY_NAME[self.build.kind].label,
                                                           self.build.done, self.build.total)
        context.workspace.status_text_set("Model library: " + status["building"])
        if not more:
            self.build.finish()
            self.written.append(self.build.kind)
            self.done_before += self.build.total
            self.build = None
            if not self.queue:
                return self.end(context)
        return {"RUNNING_MODAL"}

    def end(self, context, cancelled=False):
        from ..vehicle import wrap_library
        wrap_library.ensure_shared_catalogs()
        wm = context.window_manager
        wm.event_timer_remove(self.timer)
        wm.progress_end()
        if getattr(context, "workspace", None) is not None:
            context.workspace.status_text_set(None)
        status["building"] = ""
        status["new_catalogs"] = len(set(asset_library.read_catalogs()) - self.catalogs_before)
        if self.written:
            run_check(context, fresh=False)
        labels = ", ".join(model_library.BY_NAME[name].label for name in self.written) or "nothing"
        self.report({"WARNING"} if cancelled else {"INFO"},
                    ("Model library: cancelled; written: %s" if cancelled else "Model library written: %s") % labels)
        screen = getattr(context, "screen", None)      # None when Blender cancels the build during a file load
        if self.written and screen is not None:
            ops_catalog.refresh_library(context)        # else the shelf stays as it was until its own Refresh
        for area in (screen.areas if screen is not None else ()):
            area.tag_redraw()
        return {"CANCELLED"} if cancelled else {"FINISHED"}

    def cancel(self, context):
        if self.build is not None:
            self.build.cancel()
        self.end(context, cancelled=True)


# ---------------------------------------------------------------------- Check, Update, Register, Show

class WW_OT_library_check(bpy.types.Operator):
    """Compare the model library with the export: new, changed and removed models per kind"""
    bl_idname = "ww.library_check"
    bl_label = "Check Model Library"

    @classmethod
    def poll(cls, context):
        return asset_library.state() == "ready" and has_catalog(export_root(context)) and not status["building"]

    def execute(self, context):
        from ..importer import catalog
        from ..vehicle import wrap_library
        catalog.forget()
        if wrap_library.tidy_entries():
            context.preferences.is_dirty = True
            prefs.save(self)
        if wrap_library.ensure_shared_catalogs():
            self.report({"INFO"}, "Model library: the wrap catalogs are back (Body, Left side, Right side)")
        found = run_check(context)
        self.report({"INFO"}, "Model library: " + (check_text(found) if found else "up to date"))
        return {"FINISHED"}


def check_text(found):
    new = sum(n for n, _c, _r in found.values())
    changed = sum(c for _n, c, _r in found.values())
    removed = sum(r for _n, _c, r in found.values())
    parts = ["%s new" % format(new, ",")] if new else []
    parts += ["%d changed" % changed] if changed else []
    parts += ["%d removed" % removed] if removed else []
    return "out of date (%s)" % ", ".join(parts)


class WW_OT_library_hide_tabs_note(bpy.types.Operator):
    """Hide this message until an update adds new shelf tabs"""
    bl_idname = "ww.library_hide_tabs_note"
    bl_label = "Hide Message"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        status["new_catalogs"] = 0
        return {"FINISHED"}


class WW_OT_library_update(bpy.types.Operator):
    """Rebuild only the kinds that changed in the export"""
    bl_idname = "ww.library_update"
    bl_label = "Update Library"

    @classmethod
    def poll(cls, context):
        return bool(status["checked"]) and not status["building"]

    def execute(self, context):
        names = list(status["checked"])
        if context.window is None:
            model_library.build_kinds(export_root(context), names)
            run_check(context, fresh=False)
            return {"FINISHED"}
        bpy.ops.ww.library_build("INVOKE_DEFAULT", kinds=",".join(names))
        return {"FINISHED"}             # the build runs in steps on its own


class WW_OT_library_register(bpy.types.Operator):
    """Add the model library's folder to Preferences > File Paths > Asset Libraries again (its files are there)"""
    bl_idname = "ww.library_register"
    bl_label = "Register Library"

    def execute(self, context):
        from ..vehicle import wrap_library
        asset_library.register_library()
        wrap_library.tidy_entries()
        context.preferences.is_dirty = True
        prefs.save(self)
        ops_catalog.refresh_library(context)
        return {"FINISHED"}


class WW_OT_show_model_shelf(bpy.types.Operator):
    """Show or hide the model shelf at the bottom of this viewport"""
    bl_idname = "ww.show_model_shelf"
    bl_label = "Model Shelf"

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def execute(self, context):
        space = context.space_data
        space.show_region_asset_shelf = not space.show_region_asset_shelf
        return {"FINISHED"}


def shelf_shown(context):
    """Whether this viewport shows its asset shelf (the panel draws the eye pressed then)."""
    space = getattr(context, "space_data", None)
    return space is not None and space.type == "VIEW_3D" and bool(space.show_region_asset_shelf)


# ---------------------------------------------------------------------- the click

class WW_OT_library_activate(bpy.types.Operator):
    """Import this model (asks first)"""
    bl_idname = "ww.library_activate"
    bl_label = "Import Model"
    bl_options = {"INTERNAL"}

    # Filled by the asset shelf when a tile is clicked (Blender's asset reference properties).
    asset_library_type: EnumProperty(items=[(k, k.title(), "") for k in ("ALL", "LOCAL", "ESSENTIALS",
                                                                          "ONLINE_ESSENTIALS", "CUSTOM")],
                                     default="CUSTOM", options={"HIDDEN", "SKIP_SAVE"})
    asset_library_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    relative_asset_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    # How long to wait for the click's release before opening the dialog anyway (it was released before the shelf
    # called this operator).
    RELEASE_WAIT = 0.4
    TWICE = 1.0             # s: a second call for the same tile within this is the same click

    def execute(self, context):
        file_name, name = asset_library.asset_reference(self.relative_asset_identifier)
        key = asset_library.key_of(file_name, name)
        if not key:
            self.report({"WARNING"}, "%s is not in the library's list; run Set Up Model Library again" % (name or "?"))
            return {"CANCELLED"}
        self.key, self.asset_name, self.kind = key, name, model_library.kind_of_file(file_name)
        if context.window is None or bpy.app.background:
            return self.open_dialog()
        # The shelf can call this twice for one click: a second call for the same tile within a moment does nothing,
        # so only one dialog opens (a second one would stay behind after the import).
        import time
        now = time.perf_counter()
        if _clicked["key"] == key and now - _clicked["time"] < self.TWICE:
            return {"CANCELLED"}
        _clicked.update(key=key, time=now)
        # The shelf strip calls this on the mouse press, and the dialog opens under the pointer, often with its
        # confirm button there: the same click's release would confirm it. So the dialog opens after the release.
        self.started = now
        wm = context.window_manager
        self.timer = wm.event_timer_add(0.05, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        import time
        released = event.type == "LEFTMOUSE" and event.value == "RELEASE"
        waited = event.type == "TIMER" and time.perf_counter() - self.started > self.RELEASE_WAIT
        if not (released or waited):
            return {"PASS_THROUGH"} if event.type in ("TIMER", "MOUSEMOVE", "INBETWEEN_MOUSEMOVE")                 else {"RUNNING_MODAL"}
        context.window_manager.event_timer_remove(self.timer)
        result = self.open_dialog()
        return {"FINISHED"} if "CANCELLED" not in result else {"CANCELLED"}

    def open_dialog(self):
        if self.key.startswith(model_library.VEHICLE_PREFIX):
            frame = self.key[len(model_library.VEHICLE_PREFIX):]
            return bpy.ops.ww.import_vehicle("INVOKE_DEFAULT", frame=frame)
        return bpy.ops.ww.import_library_row("INVOKE_DEFAULT", key=self.key, name=self.asset_name, kind=self.kind)


class WW_OT_import_library_row(ops_setup.AfterDialog, bpy.types.Operator):
    """Import a model of the library: it replaces the parts list, then Run Setup's import runs"""
    bl_idname = "ww.import_library_row"
    bl_label = "Import Model"
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    key: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    # The tile's kind, from the library file it is in ("" when not given: then read from the export's catalog).
    kind: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    mode: EnumProperty(name="Import", items=[("FULL", "Full model", "The whole model, as Find Model has it"),
                                             ("PARTS", "Parts", "The Body part and the parts chosen below")],
                       default="FULL", options={"SKIP_SAVE"})
    alternative_0: EnumProperty(name="Alternative", items=lambda s, c: alternative_items(0), options={"SKIP_SAVE"})
    alternative_1: EnumProperty(name="Alternative", items=lambda s, c: alternative_items(1), options={"SKIP_SAVE"})
    alternative_2: EnumProperty(name="Alternative", items=lambda s, c: alternative_items(2), options={"SKIP_SAVE"})
    others: BoolVectorProperty(name="Other parts", size=OTHERS, default=(False,) * OTHERS, options={"SKIP_SAVE"})
    accessory_owner: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    put_on: StringProperty(options={"HIDDEN", "SKIP_SAVE"})        # the character an accessory goes on, or ""

    def invoke(self, context, event):
        root = export_root(context)
        kind, row, model, choices = dialog_facts(root, self.key, self.kind)
        title = "Import %s?" % (self.name or "this model")
        _parts.update(key=None, choices=None, items={}, base_model=None)
        if self.key.startswith(model_library.ACCESSORY_PREFIX):
            from ..importer import character_accessories as table
            found = accessory_row(context, self.key)
            self.accessory_owner = (table.owner_name(found) if found is not None else "") or "?"
            character = owner_selected(context, self.key)
            if character is not None:
                self.put_on = character.name
                return context.window_manager.invoke_props_dialog(
                    self, width=440, title="Put %s on %s?" % (self.name, character.name), confirm_text="Put On")
            return context.window_manager.invoke_props_dialog(self, width=440, title=title,
                                                              confirm_text="Import on its own")
        if kind == "characters":
            if choices is not None:
                _parts.update(key=self.key, choices=choices, base_model=model)
                return context.window_manager.invoke_props_dialog(self, width=360, title=title, confirm_text="Import")
        if kind == "character_accessories" and row is not None:
            self.accessory_owner = row.sub or "?"
            return context.window_manager.invoke_props_dialog(self, width=440, title=title,
                                                              confirm_text="Import on its own")
        return context.window_manager.invoke_confirm(self, event, title=title, message=list_message(context),
                                                     confirm_text="Import")

    def draw(self, context):
        layout = self.layout
        if self.put_on:
            layout.label(text="Imported, then hung on %s as the game wears it." % self.put_on)
            return
        if self.accessory_owner:
            owner = self.accessory_owner
            if owner == "?":
                layout.label(text="A character accessory (the export does not name its owner yet).")
            else:
                layout.label(text="%s accessory." % (owner + "'" if owner.endswith("s") else owner + "'s"))
            for line in ACCESSORY_NOTE:
                layout.label(text=line)
            if owner != "?":
                layout.label(text="To put it on, select %s and click the tile again." % owner)
            layout.label(text=list_message(context))
            return
        layout.label(text=list_message(context))
        layout.row().prop(self, "mode", expand=True)
        choices = _parts["choices"] if _parts["key"] == self.key else None
        if self.mode != "PARTS" or choices is None:
            return
        base = _parts["base_model"]
        column = layout.column(align=True)
        column.label(text="%s (always)" % model_library.part_name(base, choices["base"]), icon="CHECKMARK")
        for index, (name, _paths) in enumerate(choices["groups"][:ALTERNATIVES]):
            row = column.row(align=True)
            row.label(text=name)
            row.prop(self, "alternative_%d" % index, expand=True)
        for index, path in enumerate(choices["others"][:OTHERS]):
            column.prop(self, "others", index=index, text=model_library.part_name(base, path))

    def progress_name(self, context):
        return self.name or "the model"

    def steps(self, context):
        if self.put_on:
            character = bpy.data.objects.get(self.put_on)
            if character is not None:
                return (yield from put_accessory_on(context, self.key, character, self))
        parts = None
        choices = _parts["choices"] if _parts["key"] == self.key else None
        if self.mode == "PARTS" and choices is not None:
            count = min(ALTERNATIVES, len(choices["groups"]))
            alternatives = [getattr(self, "alternative_%d" % n) for n in range(count)]
            others = [p for n, p in enumerate(choices["others"][:OTHERS]) if self.others[n]]
            parts = model_library.parts_pick(choices, alternatives, others)
        result = yield from import_row_steps(context, self.key, self, parts=parts)
        if self.accessory_owner and self.accessory_owner != "?" and result == {"FINISHED"}:
            self.report({"INFO"}, "%s imported on its own: select %s and click its tile to put it on"
                                  % (self.name or "The accessory", self.accessory_owner))
        return result


def dialog_facts(root, key, kind=""):
    """(kind, row, model, choices) the click's dialog needs for the library key `key` of a tile of `kind`: the row
    (None unless read), a character's model file and its Parts choice (None when it has none).

    Opens without the export's catalog: building it walks the whole export (seconds, once per session), and the
    import after the confirm builds it anyway. A tile's kind comes from its library file, a character's model from
    its key; only a kind not given, or an accessory of the catalog (its owner's name), reads the catalog here."""
    kind = kind or None
    row = model = choices = None
    if root is None or key.startswith(model_library.ACCESSORY_PREFIX):
        return kind, row, model, choices
    if kind in (None, "character_accessories"):
        row = model_library.row_for_key(root, key)
        kind = model_library.kind_of(row) if row is not None else None
    if kind == "characters":
        if row is None:
            model = model_library.character_model(root, key)
        elif len(row.files) == 1:
            model = row.files[0]
        choices = model_library.choices_of(model) if model is not None else None
    return kind, row, model, choices


def alternative_items(index):
    """The enum items of the Parts choice's alternative group `index` (`Up1`, `Up2`), kept alive in `_parts`."""
    found = _parts["items"].get(index)
    if found is None:
        groups = (_parts["choices"] or {}).get("groups", [])
        paths = groups[index][1] if index < len(groups) else []
        base = _parts["base_model"]
        found = [(str(p), model_library.part_name(base, p), "", n) for n, p in enumerate(paths)] \
            or [("NONE", "-", "", 0)]
        _parts["items"][index] = found
    return found


def list_message(context):
    from . import parts_list
    rows = len(parts_list.items(context.scene))
    return "Replaces the parts list (%d row%s)." % (rows, "" if rows == 1 else "s") if rows else \
        "Fills the parts list and imports."


# ---------------------------------------------------------------------- the view picker

def state_stamp():
    path = asset_library.folder(create=False) / asset_library.STATE_FILE
    try:
        return (str(path), path.stat().st_mtime)
    except OSError:
        return (str(path), 0)


def view_items(_self, _context):
    """The picker's items: each built kind, a big kind per sub-catalog, with its tile count."""
    stamp = state_stamp()
    if _views["stamp"] != stamp:
        found = model_library.views(asset_library.load_state()) if stamp[1] else []
        _views["items"] = [(identifier, "%s (%s)" % (label, format(tiles, ",")),
                            "Show only these models in the shelf and in Browse Models", n)
                           for n, (identifier, label, tiles) in enumerate(found)] \
            or [(NO_VIEW, "Nothing built", "Set up the model library first", 0)]
        _views["stamp"] = stamp
        _poll["key"] = None                 # a rebuild may have changed a kind's catalogs
    return _views["items"]


def view_changed(_self, context):
    _poll["key"] = None
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def poll_filter():
    """The chosen view's catalog ids, worked out when the view changed."""
    if _poll["key"] is None:
        wm = bpy.context.window_manager
        value = getattr(wm, VIEW, NO_VIEW) if wm is not None else NO_VIEW
        ids = model_library.view_filter(value, asset_library.load_state()) if value != NO_VIEW else set()
        _poll["ids"] = frozenset(ids)
        _poll["key"] = value
    return _poll["ids"]


def in_view(asset):
    """Whether a library asset belongs to the chosen view: one set lookup of its catalog id (never its file path,
    which is slow to read)."""
    return asset.metadata.catalog_id in poll_filter()


@bpy.app.handlers.persistent
def forget_view(*_args):
    """A loaded file brings its own window manager, with the picker back on its first view."""
    _poll["key"] = None


# ---------------------------------------------------------------------- the shelf

class VIEW3D_AST_ww_models(bpy.types.AssetShelf):
    bl_space_type = "VIEW_3D"
    bl_idname = SHELF_ID
    bl_activate_operator = "WW_OT_library_activate"
    bl_default_preview_size = 96
    bl_options = {"STORE_ENABLED_CATALOGS_IN_PREFERENCES", "NO_ASSET_DRAG"}

    @classmethod
    def poll(cls, context):
        if context.mode != "OBJECT" or asset_library.state() != "ready":
            return False
        # A selected bike shows the wrap shelf there instead; the panel's Browse Models… pop-over still works.
        region = getattr(context, "region", None)
        in_shelf = region is not None and region.type.startswith("ASSET_SHELF")
        if in_shelf:
            from . import ops_vehicle
            return ops_vehicle.active_bike(context) is None
        return True

    @classmethod
    def asset_poll(cls, asset):
        # One view at a time (the panel's picker): every tile of the Browse pop-over is laid out at once. A view's
        # catalog ids are this library's own and never the wraps', so the catalog test is the whole test.
        return in_view(asset)


# ---------------------------------------------------------------------- the panel line

def draw_line(layout, context):
    """The Import panel's first rows, the ways to choose a model: a ready library shows Browse Models… with Find
    Model (search by name), Show Model Shelf and Check Model Library as icons beside it, then the shelf's view; else
    Find Model, then what state the library is in and the one button that moves it on."""
    root = export_root(context)
    state = asset_library.state()
    if status["building"] or state != "ready":
        layout.operator("ww.find_model", text="Find Model", icon="VIEWZOOM").caller = "FIND"
    if status["building"]:
        layout.label(text="Model library: " + status["building"], icon="TIME")
        return
    if state == "ready":
        # Blender's own operator opens the shelf as a pop-over from a button of normal size (the pop-over template
        # draws a large preview box, too big for the sidebar). One text button per row: the others are icons.
        row = layout.row(align=True)
        row.operator("wm.call_asset_shelf_popover", text="Browse Models…", icon="IMAGE_DATA").name = SHELF_ID
        row.operator("ww.find_model", text="", icon="VIEWZOOM").caller = "FIND"
        row.operator("ww.show_model_shelf", text="", icon="HIDE_OFF", depress=shelf_shown(context))
        row.operator("ww.library_check", text="", icon="FILE_REFRESH")
        layout.prop(context.window_manager, VIEW, text="")
        found = status["checked"]
        if found:
            # Lines of their own: the sidebar is too narrow for a line and a button side by side.
            column = layout.column(align=True)
            column.label(text="Model library " + check_text(found), icon="ERROR")
            column.operator("ww.library_update")
        if status["new_catalogs"]:
            column = layout.column(align=True)
            row = column.row(align=True)
            row.label(text="%d new shelf tabs start off:" % status["new_catalogs"], icon="INFO")
            row.operator("ww.library_hide_tabs_note", text="", icon="X", emboss=False)
            column.label(text="turn them on in the shelf's catalog menu")
        return
    column = layout.column(align=True)
    if root is None or not has_catalog(root):
        column.label(text="Model library: set the export folder", icon="ASSET_MANAGER")
        column.operator("ww.library_setup", text="Set Up Model Library…")
    elif state == "unregistered":
        column.label(text="Model library not in Preferences", icon="ASSET_MANAGER")
        column.operator("ww.library_register")
    elif state == "missing":
        column.label(text="Model library files missing", icon="ERROR")
        column.operator("ww.library_setup", text="Set Up Again…")
    else:
        column.label(text="Model library not set up", icon="ASSET_MANAGER")
        column.operator("ww.library_setup", text="Set Up Model Library…")


CLASSES = (WW_OT_library_setup, WW_OT_library_build, WW_OT_library_check, WW_OT_library_hide_tabs_note,
           WW_OT_library_update,
           WW_OT_library_register, WW_OT_show_model_shelf, WW_OT_library_activate, WW_OT_import_library_row,
           VIEW3D_AST_ww_models)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    setattr(bpy.types.WindowManager, VIEW, EnumProperty(
        name="Models", description="Which models the shelf and Browse Models show", items=view_items,
        update=view_changed))
    if forget_view not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(forget_view)


def unregister():
    if forget_view in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(forget_view)
    delattr(bpy.types.WindowManager, VIEW)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
