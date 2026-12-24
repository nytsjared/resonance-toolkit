"""The Setup operators: the shader and compendium pickers, the model fields, Run Setup, Remove Model and Reset
Paths."""

import os

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from ..shading import effect_compendium
from ..core import moved_export, package, paths, pipeline, prefs, remove_character, report
from ..core.context import SetupError
from . import parts_list, stepped


# The only file the Model field ever wants.
MODEL_EXT = ".uemodel"


class WW_OT_pick_shader_blend(bpy.types.Operator, ImportHelper):
    """Choose the .blend holding the WuWa shader and the WW_Scene template"""

    bl_idname = "ww.pick_shader_blend"
    bl_label = "Choose Shader .blend"
    bl_options = {"INTERNAL"}

    filename_ext = ".blend"
    filter_glob: StringProperty(default="*.blend", options={"HIDDEN"})

    then_run: BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"})

    def execute(self, context):
        addon_prefs = prefs.get(context)
        if addon_prefs is None:
            self.report({"ERROR"}, package.PRODUCT + " is not registered as an add-on")
            return {"CANCELLED"}
        addon_prefs.shader_blend_path = self.filepath
        prefs.save(self)
        if self.then_run:
            # Not straight to the run: the compendium may still need confirming.
            if prefs.compendium_blend(context) is None:
                bpy.ops.ww.pick_compendium_blend("INVOKE_DEFAULT", then_run=True)
            else:
                bpy.ops.ww.run_setup("INVOKE_DEFAULT")    # in steps, as the button runs it
        return {"FINISHED"}


class WW_OT_pick_compendium_blend(bpy.types.Operator, ImportHelper):
    """Confirm the .blend holding the effect compendium (per-character and per-effect node groups)"""

    bl_idname = "ww.pick_compendium_blend"
    bl_label = "Confirm Effect Compendium .blend"
    bl_options = {"INTERNAL"}

    filename_ext = ".blend"
    filter_glob: StringProperty(default="*.blend", options={"HIDDEN"})

    then_run: BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"})

    def invoke(self, context, event):
        # Open on the one beside the shader .blend, so confirming is one click.
        beside = effect_compendium.compendium_path(prefs.shader_blend(context))
        if beside is not None:
            self.filepath = str(beside)
        return super().invoke(context, event)

    def execute(self, context):
        addon_prefs = prefs.get(context)
        if addon_prefs is None:
            self.report({"ERROR"}, package.PRODUCT + " is not registered as an add-on")
            return {"CANCELLED"}
        addon_prefs.compendium_blend_path = self.filepath
        prefs.save(self)
        if self.then_run:
            bpy.ops.ww.run_setup("INVOKE_DEFAULT")    # in steps, as the button runs it
        return {"FINISHED"}


class WW_OT_pick_export_folder(bpy.types.Operator):
    """Choose the exports folder of Resonance Toolkit: Studio (the one holding Client). Pictures this scene still looks for in an older folder are found again"""

    bl_idname = "ww.pick_export_folder"
    bl_label = "Choose Export Folder"
    bl_options = {"INTERNAL"}

    directory: StringProperty(subtype="DIR_PATH")

    def invoke(self, context, event):
        addon_prefs = prefs.get(context)
        current = paths.to_path(addon_prefs.export_root_override) if addon_prefs is not None else None
        if current is not None and current.is_dir():
            self.directory = str(current)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        addon_prefs = prefs.get(context)
        if addon_prefs is None:
            self.report({"ERROR"}, package.PRODUCT + " is not registered as an add-on")
            return {"CANCELLED"}
        root = export_root_of(self.directory)
        if root is None:
            self.report({"ERROR"}, "%s holds no %s folder and is not inside one" % (self.directory,
                                                                                   paths.CLIENT_DIR_NAME))
            return {"CANCELLED"}
        addon_prefs.export_root_override = str(root)        # and this scene's pictures are looked for there
        prefs.save(self)
        pictures = moved_export.sentence()
        self.report({"INFO"}, "Export folder: %s" % root + ("; " + pictures if pictures else ""))
        return {"FINISHED"}


def export_root_of(folder):
    """The export root for a chosen folder: the folder itself when it holds `Client`, else the parent of the `Client`
    folder it is inside. None when it is neither."""
    folder = paths.to_path(folder)
    if folder is None or not folder.is_dir():
        return None
    if (folder / paths.CLIENT_DIR_NAME).is_dir():
        return folder
    if folder.name.lower() == paths.CLIENT_DIR_NAME.lower():
        return folder.parent
    return paths.find_export_root(folder / "x")


# The effect settings Run Setup carries to the new scene.
EFFECT_FIELDS = ("ww_import_related", "ww_animate_materials", "ww_merge_particles", "ww_particle_streams",
                 "ww_material_age", "ww_import_kpose", "ww_decal_age",
                 "ww_effect_fog")


class WW_OT_pick_model(bpy.types.Operator, ImportHelper):
    """Choose the character's .uemodel"""

    bl_idname = "ww.pick_model"
    bl_label = "Choose Model"
    bl_options = {"INTERNAL"}

    filename_ext = MODEL_EXT
    # A character's Model folder holds hundreds of textures and JSONs beside the
    # one file wanted, so the browser lists nothing else.
    filter_glob: StringProperty(default="*" + MODEL_EXT, options={"HIDDEN"})

    # The row of the parts list to fill; -1 adds a part.
    index: IntProperty(default=-1, options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def description(cls, context, properties):
        """A row's tooltip: what it is and its full path."""
        found = parts_list.paths_of(context.scene)
        if 0 <= properties.index < len(found):
            return "%s: %s" % ("Model" if properties.index == 0 else "Part %d" % (properties.index + 1),
                               found[properties.index])
        return "Add a part (.uemodel) to the list" if found else "Choose the model (.uemodel)"

    def invoke(self, context, event):
        # Open where this row's file is, else where the first part is (a part of the same model sits beside it),
        # else in the export folder.
        found = parts_list.paths_of(context.scene)
        own = paths.to_path(found[self.index]) if 0 <= self.index < len(found) else None
        first = paths.to_path(found[0]) if found else None
        root = parts_list.export_root(context.scene, getattr(prefs.get(context), "export_root_override", None))
        if own is not None and own.parent.is_dir():
            self.filepath = str(own)
        elif first is not None and first.parent.is_dir():
            # A trailing separator opens the folder with no file chosen.
            self.filepath = os.path.join(str(first.parent), "")
        elif root is not None and root.is_dir():
            self.filepath = os.path.join(str(root), "")
        return super().invoke(context, event)

    def execute(self, context):
        bpy.ops.ww.part_add(path=self.filepath, index=self.index)
        return {"FINISHED"}


class WW_OT_reset_paths(bpy.types.Operator):
    """Forget the chosen shader .blend, effect compendium, world .blend and export root: the add-on's own files are used again"""

    bl_idname = "ww.reset_paths"
    bl_label = "Reset Paths"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Reset Paths", message="Forget the export folder and any shader files you chose? "
                                                      "The add-on's own shader files are used again", confirm_text="Reset")

    def execute(self, context):
        addon_prefs = prefs.get(context)
        if addon_prefs is None:
            self.report({"ERROR"}, package.PRODUCT + " is not registered as an add-on")
            return {"CANCELLED"}
        addon_prefs.shader_blend_path = ""
        addon_prefs.compendium_blend_path = ""
        addon_prefs.world_blend_path = ""
        addon_prefs.export_root_override = ""
        prefs.save(self)
        self.report({"INFO"}, "Paths cleared")
        return {"FINISHED"}


class Progress:
    """The status bar's progress line ("Importing Calcharo: building the materials (5/8)") and Blender's progress
    cursor for a long button that holds Blender until it is done.
    Blender does not redraw during it, so each step draws the whole window once (`wm.redraw_timer`, the one way to
    draw from inside a running operator). The whole window: drawing the status bar region alone never reached the
    screen (seen in real use), and the first step's draw is what takes a closed dialog off the screen."""

    def __init__(self, context, name, verb="Importing"):
        self.context, self.title = context, "%s %s" % (verb, name)
        self.wm = context.window_manager
        self.wm.progress_begin(0, 100)
        self.show("starting", 0)

    def show(self, label, percent):
        self.context.workspace.status_text_set("%s: %s" % (self.title, label))
        self.wm.progress_update(int(percent))
        window = self.context.window
        if window is None or bpy.app.background:
            return
        try:
            with self.context.temp_override(window=window):
                bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        except (RuntimeError, TypeError):
            pass

    def step(self, label, fraction=None):
        """A step of the button's own (`label`), `fraction` of the way through when known."""
        self.show(label, 100.0 * (fraction or 0.0))

    def stages(self, prefix=""):
        """A `pipeline.run` `on_stage` callback whose line starts with `prefix` ("putting on Denia's Doll")."""
        def on_stage(index, count, label):
            text = "%s (%d/%d)" % (label, index + 1, count)
            self.show("%s: %s" % (prefix, text) if prefix else text, 100.0 * index / max(1, count))
        return on_stage

    def on_stage(self, index, count, label):
        self.stages()(index, count, label)

    def end(self):
        self.wm.progress_end()
        self.context.workspace.status_text_set(None)


class AfterDialog(stepped.Stepped):
    """For a long button started from a dialog (a confirm, a settings dialog, the file browser): the dialog closes and
    the window redraws first, then `run(context, progress)` does the work with the progress line (`progress_name`,
    `progress_verb`). Without a window or an event loop (a script, a background run) `run(context, None)` runs at once.

    A button that defines `steps(context)`, a job (`core/steps.py`), runs it in steps once the dialog is gone
    (`stepped.Stepped`); its `run` is the same job run at once.

    A settings dialog stays open until its operator finishes, so `execute` finishes at once and calls the operator
    again from a timer with the same settings (`deferred`); that call starts a short timer of its own and then runs."""
    progress_verb = "Importing"
    deferred: BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    def progress_name(self, context):
        return "the model"

    def settings(self):
        """The operator's settings as keyword arguments for calling it again."""
        found = {}
        for prop in self.properties.bl_rna.properties:
            name = prop.identifier
            if name in ("rna_type", "deferred") or prop.type in ("POINTER", "COLLECTION")                     or not self.properties.is_property_set(name):
                continue
            value = getattr(self, name)
            found[name] = tuple(value) if getattr(prop, "is_array", False) else value
        return found

    def run(self, context, progress):
        from ..core import steps
        return steps.run_through(self.steps(context), progress) or {"FINISHED"}

    def execute(self, context):
        if context.window is None or bpy.app.background:
            return self.run(context, None)
        if stepped.busy():
            self.report({"WARNING"}, stepped.BUSY_MESSAGE)
            return {"CANCELLED"}
        if not self.deferred:
            window, screen = context.window, context.window.screen
            area, region = context.area, context.region
            idname = self.bl_idname             # `WW_OT_name` on a registered operator, `ww.name` in its class
            group, _sep, name = idname.partition("_OT_") if "_OT_" in idname else idname.partition(".")
            operator = getattr(getattr(bpy.ops, group.lower()), name)
            settings = self.settings()

            def again():
                override = {"window": window, "screen": screen}
                if area is not None and area in screen.areas[:]:
                    override.update(area=area, region=region)
                try:
                    with bpy.context.temp_override(**override):
                        operator("EXEC_DEFAULT", deferred=True, **settings)
                except (RuntimeError, ReferenceError, TypeError) as error:
                    print("%s: %s" % (idname, error))
                return None

            bpy.app.timers.register(again, first_interval=0.01)
            return {"FINISHED"}
        wm = context.window_manager
        self._ticks = 0
        self._timer = wm.event_timer_add(0.05, window=context.window)
        wm.modal_handler_add(self)
        self._modal = True                      # `start` then adds no second handler
        return {"RUNNING_MODAL"}

    def modal_waiting(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        self._ticks += 1
        if self._ticks < 2:                     # one tick for the dialog to go and the window to redraw
            return {"RUNNING_MODAL"}
        context.window_manager.event_timer_remove(self._timer)
        if hasattr(self, "steps"):
            return self.start(context, self.steps(context),
                              "%s %s" % (self.progress_verb, self.progress_name(context)))
        progress = Progress(context, self.progress_name(context), self.progress_verb)
        try:
            return self.run(context, progress)
        finally:
            progress.end()


def run_setup(context, operator, progress=None):
    """Run Setup's import of the parts list, reporting through `operator` (anything with `report`). Called by
    Run Setup and by a model library tile's import; `progress` a `Progress`, or None."""
    from ..core import steps
    return steps.run_through(setup_steps(context, operator), progress)


def setup_steps(context, operator):
    """`run_setup` as a job (`core/steps.py`)."""
    from ..core import steps
    addon_prefs = prefs.get(context)
    if addon_prefs is None:
        operator.report({"ERROR"}, package.PRODUCT + " is not registered as an add-on")
        return {"CANCELLED"}

    scene = context.scene
    # The list's first file is the model and the others join it (`part_list`: an NPC's Suit is the base wherever
    # it is, and each part joins as its folder says).
    ctx = pipeline.new_context(
        model_path=None,
        # The path as text, not prefs.shader_blend(): a stored path that has gone missing
        # should be named by the pre-check rather than reported as "no shader chosen".
        shader_blend=prefs.blend_choice(package.SHADER, context),
        export_root_override=addon_prefs.export_root_override,
        compendium_blend=prefs.blend_choice(package.COMPENDIUM, context),
        parts=parts_list.paths_of(scene),
    )
    ctx.import_related = scene.ww_import_related
    ctx.place_cues = False                          # the State list places them
    ctx.import_kpose = scene.ww_import_kpose
    ctx.animate_materials = scene.ww_animate_materials
    ctx.merge_particles = scene.ww_merge_particles
    ctx.particle_streams = scene.ww_particle_streams
    ctx.material_age = scene.ww_material_age
    ctx.decal_age = scene.ww_decal_age
    fields = {name: getattr(scene, name) for name in EFFECT_FIELDS}
    rows = parts_list.rows_of(scene)
    ctx.look = parts_list.look_of(scene)        # an NPC look starts in its own materials

    from ..core import timing
    timing.begin("Run Setup")
    try:
        yield from steps.stages(pipeline.run_steps(ctx))
    except pipeline.PreCheckFailed as failure:
        for result in failure.results:
            print("Resonance Toolkit: " + str(result))
        operator.report({"ERROR"}, str(failure))
        return {"CANCELLED"}
    except SetupError as error:
        ctx.report.print()
        operator.report({"ERROR"}, str(error))
        return {"CANCELLED"}

    # The accessories the character's skin wears by default in the game (Denia's doll), each a model of its own.
    if ctx.armature is not None and ctx.export_root is not None:
        from ..importer import character_accessories
        from . import ops_vehicle
        make = ops_vehicle.new_context_for(context)

        def accessory_context(mesh):        # the panel's import choices hold for the accessories too
            made = make(mesh)
            made.import_related = ctx.import_related
            made.place_cues = ctx.place_cues
            made.import_kpose = ctx.import_kpose
            return made
        yield from character_accessories.put_on_defaults_steps(ctx.armature, ctx.export_root,
                                                               accessory_context, ctx.report)
    ctx.report.print()
    timing.mark("report print")
    # ⚠ Setup replaces the scene with `WW_Scene`, and the parts list lives on the scene it replaced -- without
    # this the list would be empty and the Paths box would say the export root is "not detected". Carry it
    # across, item by item (a collection cannot be set as a whole).
    new_scene = bpy.context.scene
    if hasattr(new_scene, parts_list.LIST):
        for name, value in fields.items():
            setattr(new_scene, name, value)
        parts_list.set_parts(new_scene, rows)
    # The panel's Physics Groups list, read now so the new character has its rows at once.
    if ctx.armature is not None:
        from ..animation import physics_groups
        physics_groups.fill(ctx.armature)
    # One line in the status bar, the detail in the text datablock.
    level = "WARNING" if len(ctx.report) else "INFO"
    operator.report({level}, "%s -- see %s in the Text Editor"
                    % (ctx.report.summary(), report.text_name(ctx.character)))
    timing.end("%d objects, %d materials in the file" % (len(bpy.data.objects), len(bpy.data.materials)))
    return {"FINISHED"}


class WW_OT_run_setup(stepped.Stepped, bpy.types.Operator):
    """Set the character up: import the model and wire up the shader"""

    bl_idname = "ww.run_setup"
    bl_label = "Run Setup"
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    def invoke(self, context, event):
        # Ask for the shader .blend when neither the Preferences nor the add-on's own folder has one, or a chosen one
        # has gone missing -- and the effect compendium after it, the same way.
        if prefs.get(context) is not None:
            if prefs.shader_blend(context) is None:
                bpy.ops.ww.pick_shader_blend("INVOKE_DEFAULT", then_run=True)
                return {"FINISHED"}
            if prefs.compendium_blend(context) is None:
                bpy.ops.ww.pick_compendium_blend("INVOKE_DEFAULT", then_run=True)
                return {"FINISHED"}
        if context.window is None or bpy.app.background:
            return self.execute(context)
        # In steps: Blender stays drawn, the status bar shows the progress and a Cancel button.
        return self.start(context, setup_steps(context, self), "Importing %s" % self.model_name(context))

    def model_name(self, context):
        name = parts_list.row_name(context.scene, 0) if parts_list.items(context.scene) else ""
        return name or "the model"

    def execute(self, context):
        if context.window is None:
            return run_setup(context, self)
        # A script's call: the import holds Blender until it is done, the status bar naming each stage meanwhile.
        progress = Progress(context, self.model_name(context))
        try:
            return run_setup(context, self, progress)
        finally:
            progress.end()


class WW_OT_remove_character(bpy.types.Operator):
    """Remove the selected model from the file: its rig, effects, objects, collections and the data only it uses"""

    bl_idname = "ww.remove_character"
    bl_label = "Remove Model"
    bl_options = {"REGISTER", "UNDO"}

    @staticmethod
    def chosen():
        """The selected character's imported armature, or None."""
        from ..core import multi
        from ..importer import finish
        from ..states import state_list
        active = getattr(bpy.context, "active_object", None)
        if active is not None and state_list.character_of(active) is None:
            # The selection belongs to no imported model: never fall back to another one, which would remove the
            # wrong model.
            return None
        armature = state_list.chosen()
        if armature is None or not (armature.get(multi.CHARACTER_PROPERTY) or finish.MODEL_PROPERTY in armature):
            return None
        return armature

    @classmethod
    def poll(cls, context):
        if cls.chosen() is None:
            cls.poll_message_set("Select the model to remove")
            return False
        return True

    def invoke(self, context, event):
        armature = self.chosen()
        counts = remove_character.plan(armature)
        return context.window_manager.invoke_confirm(
            self, event, title="Remove %s" % remove_character.character_of(armature),
            message="This removes %s." % remove_character.describe(counts), confirm_text="Remove", icon="WARNING")

    def execute(self, context):
        armature = self.chosen()
        if armature is None:
            self.report({"ERROR"}, "select the model to remove")
            return {"CANCELLED"}
        run_report = report.Report()
        _done, lines = remove_character.run(armature, run_report)
        run_report.print()
        self.report({"WARNING"} if len(run_report) else {"INFO"}, "; ".join(lines))
        return {"FINISHED"}


def report_text(context):
    """The selected character's setup report text (or the only character's), or None."""
    from ..rig import skeleton
    from ..states import state_list
    armature = state_list.chosen(context)
    if armature is None:
        return None
    return bpy.data.texts.get(report.text_name(skeleton.character_of(armature)))


class WW_OT_open_report(bpy.types.Operator):
    """Open the selected character's setup report (or the text named) in a Text Editor: one already on screen, else a new window"""

    bl_idname = "ww.open_report"
    bl_label = "Open Report"

    name: StringProperty(name="Text", description="The text to open; empty for the selected character's setup report",
                         options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return True

    @classmethod
    def description(cls, context, properties):
        """The setup report's own tooltip: whose it is and its warnings by category."""
        if properties.name:
            return "Open %s in a Text Editor" % properties.name
        text = report_text(context)
        if text is None:
            return cls.__doc__
        return "Open %s: %s" % (text.name, report.summary_line(text) or "the setup report")

    def execute(self, context):
        text = bpy.data.texts.get(self.name) if self.name else report_text(context)
        if text is None:
            self.report({"ERROR"}, "no report for the selection" if not self.name else "no text %s" % self.name)
            return {"CANCELLED"}
        area = next((a for a in context.screen.areas if a.type == "TEXT_EDITOR"), None)
        if area is None:
            windows = set(context.window_manager.windows)
            bpy.ops.wm.window_new()
            window = next((w for w in context.window_manager.windows if w not in windows), None)
            if window is None:
                self.report({"ERROR"}, "Blender opened no new window; the report is the text %s" % text.name)
                return {"CANCELLED"}
            area = window.screen.areas[0]
            area.type = "TEXT_EDITOR"
        space = area.spaces.active
        space.text = text
        space.top = 0
        space.show_word_wrap = True
        return {"FINISHED"}


def chosen_models(scene):
    """The parts list's files, in its order: what Run Setup reads."""
    return parts_list.paths_of(scene)


def export_check_text(context):
    """The last Check Export's text, when it checked the model now chosen, or None."""
    from ..importer import export_check
    text = bpy.data.texts.get(export_check.TEXT_NAME)
    models = chosen_models(context.scene)
    if text is None or not models or text.get(export_check.MODEL) != str(paths.to_path(models[0])):
        return None
    return text


class WW_OT_check_export(bpy.types.Operator):
    """Check the export for what the chosen model needs before Run Setup: what the import needs, then what the optional features need (effects, physics, expressions, animation, weapons), each with what to export in the Studio"""

    bl_idname = "ww.check_export"
    bl_label = "Check Export"

    @classmethod
    def poll(cls, context):
        if not chosen_models(context.scene):
            cls.poll_message_set("Choose a model first")
            return False
        return True

    def execute(self, context):
        from ..importer import export_check
        models = chosen_models(context.scene)
        items, root, problem = export_check.run(models)
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        text = export_check.write(items, models, root)
        line = export_check.summary_line(text)
        print("WW Check Export: " + line)
        for item in items:
            print("WW Check Export:   [%s] %s -- %s" % (item.group, item.what, item.fix))
        self.report({"WARNING"} if any(i.group == export_check.IMPORT for i in items) else {"INFO"}, line)
        return {"FINISHED"}


def status_record(armature, key, line, details=(), problem=False, text=None):
    """`status.record`, for the packages below `ui` that import this module already."""
    from . import status
    status.record(armature, key, line, details, problem, text)
