"""The animation operators: a game animation onto the default rig, face curves, expression presets and the
chain physics bake.

Every one acts on the character the panel's header names (`state_list.chosen`): the one the selection belongs to,
of any kind."""

import os
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from ..animation import anim_import, kawaii, physics_bake, physics_groups
from ..rig import rig_generate, skeleton
from ..face import face_curves, face_presets
from ..core import report
from ..states import state_list
from . import ops_setup


def character(context=None):
    """The character the Animation panel's header names."""
    return state_list.chosen(context)


class WW_OT_remove_animation(bpy.types.Operator):
    """Take the imported clip off the selected character: its action (with the ribbon), its face animation, the props' clips it started and a physics bake on it. The character goes back to its rest pose. The clip's effects stay (Remove Clip Effects removes them); the scene's frame range stays"""

    bl_idname = "ww.remove_animation"
    bl_label = "Remove Animation"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..animation import notifies
        armature = character(context)
        if notifies.baked_action(armature) is None and not face_curves.imported_actions(armature):
            cls.poll_message_set("The selected character has no imported animation")
            return False
        return True

    def invoke(self, context, event):
        from ..animation import notifies
        action = notifies.baked_action(character(context))
        if action is None:
            return context.window_manager.invoke_confirm(
                self, event, title="Remove Animation",
                message="This removes the face animation from the character. The face goes back to rest.",
                confirm_text="Remove", icon="WARNING")
        return context.window_manager.invoke_confirm(
            self, event, title="Remove Animation",
            message="This removes %s from the character, with its face animation and the props' clips it started. Its effects stay. The "
                    "character goes back to its rest pose." % os.path.splitext(os.path.basename(
                        action[anim_import.ANIM_PATH]))[0],
            confirm_text="Remove", icon="WARNING")

    def execute(self, context):
        from ..animation import follow_clips, notifies
        from . import status
        # The effects are not touched: Remove Clip Effects is its own button, and finds them afterwards through the
        # clip's name kept on the armature.
        armature = character(context)
        face = face_curves.clear(armature)
        action = notifies.baked_action(armature)
        if action is None:
            context.view_layer.update()
            self.report({"INFO"}, "Face animation removed" if face else "No animation to remove")
            return {"FINISHED"}
        stem = os.path.splitext(os.path.basename(action[anim_import.ANIM_PATH]))[0]
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        if physics_bake.RECORD in armature:
            physics_bake.clear(armature)
        props = follow_clips.remove_for(context.scene, stem)
        armature[notifies.REMOVED_CLIP] = stem
        action = notifies.baked_action(armature)            # the clear may have given the action back its keys
        armature.animation_data.action = None
        if action is not None and action.users == 0:
            bpy.data.actions.remove(action)
        for bone in armature.pose.bones:
            bone.location = (0.0, 0.0, 0.0)
            bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            bone.rotation_euler = (0.0, 0.0, 0.0)
            bone.scale = (1.0, 1.0, 1.0)
        rows = dict(armature.get(status.STATUS) or {})
        for key in ("Animation", "Physics"):
            rows.pop(key, None)
        armature[status.STATUS] = rows
        line = "%s removed%s%s; its effects stay" % (stem, ", the face animation with it" if face else "", ", %d prop clip(s) with it" % props if props else "")
        self.report({"INFO"}, line)
        return {"FINISHED"}


def has_face(armature):
    return armature is not None and bool(face_curves.meshes(armature))


class WW_OT_import_animation(ops_setup.AfterDialog, bpy.types.Operator, ImportHelper):
    """Import a game animation and its ribbon animation onto the selected character's, monster's or weapon's default rig, combined and baked into one action, with the clips its blueprint props follow (Import Effects places the effects)"""

    bl_idname = "ww.import_animation"
    bl_label = "Import Animation"
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    filename_ext = ".ueanim"
    filter_glob: StringProperty(default="*.ueanim", options={"HIDDEN"})
    # Off by default: the range the user set stays as it is.
    set_range: BoolProperty(
        name="Set Frame Range to Clip", default=False,
        description="Set the scene's start and end frames to the clip's. Off: the scene's frame range stays as it is")

    @classmethod
    def poll(cls, context):
        # The default rig only: no generated rig, and UEFormat is there.
        armature = character(context)
        if armature is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        if "import_ueanim" not in dir(bpy.ops.uf):
            cls.poll_message_set("UEFormat is not installed, so a game animation cannot be read")
            return False
        if rig_generate.existing(skeleton.character_of(armature)) is not None:
            cls.poll_message_set("The rig is generated. Remove it to import onto the game skeleton")
            return False
        return True

    def invoke(self, context, event):
        folder = anim_import.common_anim_folder(character(context))
        if folder is not None:
            self.filepath = str(folder) + os.sep
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def progress_name(self, context):
        return os.path.basename(self.filepath)

    def steps(self, context):
        armature = character(context)
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        # The clip and its props' own clips only; Import Effects places the effects (no
        # effects without asking for them).
        from ..core import timing
        timing.begin("Import Animation %s" % os.path.basename(self.filepath))
        action, frames, ribbon, warnings = yield from anim_import.run_steps(armature, self.filepath, effects=False)
        timing.end()
        for warning in warnings:
            print("WW Animation: " + warning)
        if action is None:
            self.report({"ERROR"}, "; ".join(warnings) or "nothing was imported")
            return {"CANCELLED"}
        message = "%s baked, frames %d-%d%s" % (
            action.name, frames[0], frames[1],
            (" with %s" % ribbon.name) if ribbon is not None else "")
        scene = context.scene
        if self.set_range:
            scene.frame_start, scene.frame_end = int(frames[0]), int(frames[1])
            message += "; the scene's frame range is now the clip's"
        elif (scene.frame_start, scene.frame_end) != (int(frames[0]), int(frames[1])):
            message += "; the scene's frame range stays %d-%d" % (scene.frame_start, scene.frame_end)
        from . import status
        status.record(armature, "Animation", message, warnings)
        self.report({"WARNING"} if warnings else {"INFO"},
                    "; ".join([message] + warnings))
        return {"FINISHED"}


class WW_OT_import_face_curves(bpy.types.Operator, ImportHelper):
    """Read a .ueanim's shape-key curves onto the face, matching names exactly"""

    bl_idname = "ww.import_face_curves"
    bl_label = "Face Animation"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = face_curves.SUFFIX
    filter_glob: StringProperty(default="*" + face_curves.SUFFIX, options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        if not has_face(character(context)):
            cls.poll_message_set("The selected character has no face shape keys")
            return False
        return True

    def execute(self, context):
        armature = character(context)
        if not has_face(armature):
            self.report({"ERROR"}, "the selected character has no face shape keys")
            return {"CANCELLED"}

        run_report = report.Report()
        actions, hits, misses, problem = face_curves.run(armature, self.filepath,
                                                         run_report)
        run_report.print()
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}

        self.report({"WARNING"} if misses else {"INFO"},
                    "%d curve(s) onto %d mesh(es), %d skipped"
                    % (hits, len(actions), len(misses)))
        return {"FINISHED"}


# Blender keeps only a pointer to an enum's strings, so the items stay referenced here.
_items = []


def preset_items(self, context):
    """The selected character's expression clips: the shared faces, then its own."""
    armature = character(context)
    found = face_presets.clips(armature) if armature is not None else []
    _items[:] = [(str(path), label, where) for path, label, where in found] or [("", "(no expression clips)", "")]
    return _items


class WW_OT_face_preset(bpy.types.Operator):
    """Hold one of the game's expressions on the selected character's face: through the face panel when it is set up, so the sliders still move it, else on the shape keys"""

    bl_idname = "ww.face_preset"
    bl_label = "Expression"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "preset"

    preset: EnumProperty(name="Expression", items=preset_items)

    @classmethod
    def poll(cls, context):
        if not has_face(character(context)):
            cls.poll_message_set("The selected character has no face shape keys")
            return False
        return True

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        armature = character(context)
        if armature is None or not self.preset:
            self.report({"ERROR"}, "no expression clips for this character in the export")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        lines = []
        done = face_presets.apply(armature, self.preset, lines)
        for line in lines:
            print("WW Expression: " + line)
        self.report({"INFO"} if done and len(lines) == 1 else {"WARNING"}, "; ".join(lines))
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_clear_face_preset(bpy.types.Operator):
    """Take the expression preset off the selected character's face"""

    bl_idname = "ww.clear_face_preset"
    bl_label = "Clear Expression"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        armature = character(context)
        if armature is None or face_presets.NAME not in armature:
            cls.poll_message_set("No expression held")
            return False
        return True

    def execute(self, context):
        face_presets.clear(character(context))
        return {"FINISHED"}


def clip_range(armature):
    """The frames of the clip last imported onto the character, or None when it has none."""
    data = armature.animation_data if armature is not None else None
    action = data.action if data is not None else None
    frames = action.get(anim_import.FRAMES) if action is not None else None
    if frames is None or len(frames) != 2:
        return None
    return int(frames[0]), int(frames[1])


STILL_PREROLL = 30                  # frames a still settles over when no pre-roll is set
PREVIEW_HALF = 15                   # a preview bakes this many frames either side of the current one
PREVIEW = "ww_physics_preview"      # on the armature: the preview's frames and the settings Keep bakes with


def still_chosen(self, context):
    """A still settles from a pre-roll: one is offered when none is set."""
    if self.span == "STILL" and self.preroll == 0:
        self.preroll = STILL_PREROLL


def physics_armature(context=None):
    """The header's character, when the export has its chain physics."""
    armature = character(context)
    model = physics_bake.model_of(armature)
    return armature if model is not None and kawaii.blueprint_path(model).is_file() else None


def without_physics(context=None):
    """The header's character when it is a playable one whose export lacks its chain physics, else None."""
    armature = character(context)
    model = physics_bake.model_of(armature)
    if model is None or kawaii.blueprint_path(model).is_file():
        return None
    return armature if "/Character/Role/" in Path(model).as_posix() else None


class WW_OT_bake_physics(ops_setup.AfterDialog, bpy.types.Operator):
    """Simulate the game's hair, skirt and Piao physics over a frame range, following the rig or the imported animation, and key the result on the chains"""

    bl_idname = "ww.bake_physics"
    bl_label = "Bake Physics"
    bl_options = {"REGISTER", "UNDO"}

    span: EnumProperty(
        name="Bake", default="RANGE", update=still_chosen,
        items=(("RANGE", "Frame Range", "Key every frame from Start to End"),
               ("STILL", "Still", "Key the current frame only, for a pose: the chains settle into it over the "
                                  "pre-roll before it"),
               ("PREVIEW", "Preview", "Bake a short stretch around the current frame to check the settings; Keep "
                                      "in the Physics panel then bakes Start to End with them, Discard clears it")))
    start: IntProperty(name="Start", description="The first frame keyed (when the bake opens: the imported clip's "
                                                 "first frame, else the scene's start)")
    end: IntProperty(name="End", description="The last frame keyed (when the bake opens: the imported clip's last "
                                             "frame, else the scene's end)")
    preroll: IntProperty(
        name="Pre-roll", min=0, soft_max=120, default=0,
        description="Frames simulated before Start and not keyed, so the chains arrive moving with the motion "
                    "before Start, or settled when there is none")
    loop: BoolProperty(
        name="Loop", default=False,
        description="For a looping motion: the range runs twice and only the second run is keyed, so the chains at "
                    "End lead into Start")
    collision: EnumProperty(
        name="Collision", default=physics_bake.BODY_MESH,
        items=((physics_bake.BODY_MESH, "Body Mesh",
                "The character's own skin, split by vertex weight into pieces that move with their bones"),
               (physics_bake.GAME_SHAPES, "Game Shapes", "The spheres and capsules the game's physics uses")))
    margin: bpy.props.FloatProperty(
        name="Margin", min=0.0, soft_max=10.0, default=0.0, precision=1,
        description="Extra distance, in centimetres, that every chain bone keeps from the body (or from the game "
                    "shapes): raise it when hair or cloth cuts into a shoulder or the back")
    wind: BoolProperty(
        name="Wind", default=False,
        description="Blow the chains with the scene's Wind force fields: along each field's Z axis, at its Strength "
                    "in metres per second, with the game's random gusts")

    @classmethod
    def poll(cls, context):
        if physics_armature(context) is None:
            cls.poll_message_set("The export has no physics blueprint for the selected character")
            return False
        return True

    def invoke(self, context, event):
        scene = context.scene
        self.start, self.end = clip_range(physics_armature(context)) or (scene.frame_start, scene.frame_end)
        self.wind = bool(physics_bake.wind_fields(scene))
        armature = physics_armature(context)
        self.margin = float(armature.get(physics_bake.MARGIN, 0.0)) if armature is not None else 0.0
        physics_groups.fill(armature)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "span", expand=True)
        if self.span == "STILL":
            row = layout.row()
            row.label(text="Frame %d, settling over the pre-roll" % context.scene.frame_current, icon="INFO")
        else:
            if self.span == "PREVIEW":
                frame = context.scene.frame_current
                layout.label(text="Frames %d-%d now; Keep bakes this range:" % (frame - PREVIEW_HALF,
                                                                               frame + PREVIEW_HALF), icon="INFO")
            column = layout.column(align=True)
            column.prop(self, "start", text="Frame Start")
            column.prop(self, "end", text="End")
        layout.prop(self, "preroll")
        layout.prop(self, "loop")
        layout.prop(self, "collision")
        layout.prop(self, "margin", text="Margin (cm)")
        row = layout.row()
        row.enabled = bool(physics_bake.wind_fields(context.scene))
        row.prop(self, "wind", text="Wind" if row.enabled else "Wind (add a Wind force field)")
        armature = physics_armature(context)
        if armature is not None and getattr(armature, physics_groups.LIST, None):
            # The groups' own values are in the Animation panel's Physics Groups.
            row = layout.row()
            row.label(text="Groups")
            row.label(text=physics_groups.summary(armature), icon="INFO")

    progress_verb = "Baking physics on"

    def progress_name(self, context):
        from ..core import multi, naming
        armature = physics_armature(context)
        if armature is None:
            return "the character"
        return multi.character_of(armature) or naming.strip_suffix(armature.name)

    def run(self, context, progress=None):
        armature = physics_armature(context)
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        lines = []
        scene = context.scene
        if self.span == "STILL":
            start = end = scene.frame_current
        else:
            start, end = (self.start, self.end) if self.properties.is_property_set("start") or \
                self.properties.is_property_set("end") else (scene.frame_start, scene.frame_end)
        settings = {"preroll": int(self.preroll), "loop": bool(self.loop), "collision": self.collision,
                    "wind": bool(self.wind), "margin": float(self.margin), "start": int(start), "end": int(end)}
        if self.span == "PREVIEW":
            frame = scene.frame_current
            start, end = frame - PREVIEW_HALF, frame + PREVIEW_HALF
        done = physics_bake.bake(armature, lines, start=start, end=end, preroll=self.preroll, loop=self.loop,
                                 collision=self.collision, wind=self.wind,
                                 overrides=physics_groups.overrides(armature),
                                 on_step=progress.step if progress else None, margin=self.margin)
        armature[physics_bake.MARGIN] = float(self.margin)          # the next bake opens on it
        if done and self.span == "PREVIEW":
            armature[PREVIEW] = dict(settings, preview=[int(start), int(end)])
        elif PREVIEW in armature:
            del armature[PREVIEW]
        for line in lines:
            print("WW Physics: " + line)
        from . import status
        status.record(armature, "Physics", lines[0] if lines else "nothing baked", lines[1:], problem=not done)
        self.report({"INFO"} if done else {"ERROR"}, "; ".join(lines[:2]) or "nothing baked")
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_UL_physics_groups(bpy.types.UIList):
    """The character's physics groups: on or off, and how strongly each follows its simulation."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index=0, flt_flag=0):
        # The name takes the larger share: it is the only way to tell the rows apart.
        split = layout.split(factor=0.7, align=True)
        left = split.row(align=True)
        left.prop(item, "use", text="")
        name = left.row(align=True)
        name.active = item.use
        name.label(text=item.name)
        right = split.row(align=True)
        right.active = item.use
        right.prop(item, "strength", text="", emboss=False)


class WW_OT_read_physics_groups(bpy.types.Operator):
    """Read the selected character's physics groups from its physics blueprint into the list"""

    bl_idname = "ww.read_physics_groups"
    bl_label = "Read Groups"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return WW_OT_bake_physics.poll(context)

    def execute(self, context):
        count = physics_groups.fill(physics_armature(context))
        if not count:
            self.report({"WARNING"}, "no physics group in the blueprint")
            return {"CANCELLED"}
        self.report({"INFO"}, "%d physics group(s)" % count)
        return {"FINISHED"}


class WW_OT_clear_physics(bpy.types.Operator):
    """Take the physics bake off: the chains go back to the rig or the imported animation"""

    bl_idname = "ww.clear_physics"
    bl_label = "Clear Physics"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        armature = physics_armature(context)
        if armature is None or physics_bake.RECORD not in armature:
            from ..core import naming
            cls.poll_message_set("No physics bake on %s" % (naming.strip_suffix(armature.name) if armature
                                                                 else "the selected character"))
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        armature = physics_armature(context)
        physics_bake.clear(armature)
        if PREVIEW in armature:
            del armature[PREVIEW]
        return {"FINISHED"}


def preview_of(armature):
    """The physics preview on the character, or None."""
    found = armature.get(PREVIEW) if armature is not None else None
    return found.to_dict() if hasattr(found, "to_dict") else found


class WW_OT_keep_physics_preview(ops_setup.AfterDialog, bpy.types.Operator):
    """Bake the whole frame range with the settings the preview used"""

    bl_idname = "ww.keep_physics_preview"
    bl_label = "Keep"
    bl_options = {"REGISTER", "UNDO"}
    progress_verb = "Baking physics on"

    @classmethod
    def poll(cls, context):
        if preview_of(physics_armature(context)) is None:
            cls.poll_message_set("No physics preview on the selected character")
            return False
        return True

    def progress_name(self, context):
        return naming_of(physics_armature(context))

    def run(self, context, progress=None):
        armature = physics_armature(context)
        found = preview_of(armature)
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        lines = []
        done = physics_bake.bake(armature, lines, start=found["start"], end=found["end"], preroll=found["preroll"],
                                 loop=found["loop"], collision=found["collision"], wind=found["wind"],
                                 overrides=physics_groups.overrides(armature),
                                 on_step=progress.step if progress else None, margin=found["margin"])
        if done:
            del armature[PREVIEW]
        from . import status
        status.record(armature, "Physics", lines[0] if lines else "nothing baked", lines[1:], problem=not done)
        self.report({"INFO"} if done else {"ERROR"}, "; ".join(lines[:2]) or "nothing baked")
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_discard_physics_preview(bpy.types.Operator):
    """Take the physics preview off: the chains go back to the rig or the imported animation"""

    bl_idname = "ww.discard_physics_preview"
    bl_label = "Discard"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return WW_OT_keep_physics_preview.poll(context)

    def execute(self, context):
        armature = physics_armature(context)
        physics_bake.clear(armature)
        del armature[PREVIEW]
        return {"FINISHED"}


# ---------------------------------------------------------------------- the editable collider

def collider_owner(context):
    """The character whose collider is meant: the header's, or the collider's own when it is active."""
    from ..animation import physics_collider
    obj = context.active_object
    if obj is not None and obj.get(physics_collider.OWNER) is not None:
        return obj[physics_collider.OWNER]
    return physics_armature(context)


class WW_OT_show_collider(bpy.types.Operator):
    """Make the body collider an object you can edit: delete faces (a sleeve), add or move faces, give faces another bone. Bake Physics then collides with it instead of the automatic split. Shown as wire, never rendered"""

    bl_idname = "ww.show_collider"
    bl_label = "Show Collider"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if physics_armature(context) is None:
            cls.poll_message_set("The export has no physics blueprint for the selected character")
            return False
        return True

    def execute(self, context):
        from ..animation import physics_collider
        armature = physics_armature(context)
        found = physics_collider.collider_object(armature)
        if found is None:
            if context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            found, line = physics_bake.make_collider(armature)
            self.report({"INFO"}, line)
        found.hide_set(False)
        return {"FINISHED"}


class WW_OT_reset_collider(bpy.types.Operator):
    """Make the collider again from the body meshes: your edits to it are lost"""

    bl_idname = "ww.reset_collider"
    bl_label = "Reset Collider"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..animation import physics_collider
        if physics_collider.collider_object(collider_owner(context)) is None:
            cls.poll_message_set("The character has no collider of its own (Show Collider makes one)")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        _obj, line = physics_bake.make_collider(collider_owner(context))
        self.report({"INFO"}, line)
        return {"FINISHED"}


class WW_OT_remove_collider(bpy.types.Operator):
    """Remove the collider object: Bake Physics goes back to the automatic split of the body meshes"""

    bl_idname = "ww.remove_collider"
    bl_label = "Remove Collider"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return WW_OT_reset_collider.poll(context)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        from ..animation import physics_collider
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        found = physics_collider.collider_object(collider_owner(context))
        mesh = found.data
        bpy.data.objects.remove(found)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        return {"FINISHED"}


_bone_items = []                    # kept alive for the enum (see _block_items)


def collider_bones(self, context):
    armature = collider_owner(context)
    _bone_items[:] = [(b.name, b.name, "") for b in armature.data.bones if b.use_deform] \
        if armature is not None else []
    return _bone_items or [("NONE", "No bone", "")]


class WW_OT_assign_collider_bone(bpy.types.Operator):
    """Make the collider's selected faces move with another bone (in Edit mode on the collider)"""

    bl_idname = "ww.assign_collider_bone"
    bl_label = "Assign Bone"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "bone"

    bone: EnumProperty(name="Bone", items=collider_bones)

    @classmethod
    def poll(cls, context):
        from ..animation import physics_collider
        obj = context.active_object
        if obj is None or obj.get(physics_collider.OWNER) is None or context.mode != "EDIT_MESH":
            cls.poll_message_set("Select the collider, enter Edit mode and select the faces")
            return False
        return True

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from ..animation import physics_collider
        if self.bone == "NONE":
            return {"CANCELLED"}
        obj = context.active_object
        bpy.ops.object.mode_set(mode="OBJECT")         # the selection reaches the mesh data on leaving Edit mode
        selected = [p.index for p in obj.data.polygons if p.select]
        count = physics_collider.assign(obj, self.bone, selected)
        bpy.ops.object.mode_set(mode="EDIT")
        self.report({"INFO"}, "%d face(s) now move with %s" % (count, self.bone))
        return {"FINISHED"}


def naming_of(armature):
    from ..core import multi, naming
    return (multi.character_of(armature) or naming.strip_suffix(armature.name)) if armature else "the character"


# ---------------------------------------------------------------------- state blocks (BuildingBlocksDesign slice 1a)

_block_items = []           # kept alive: Blender reads dynamic enum strings after the callback returns


def block_controllers(self, context):
    from ..animation import state_blocks
    armature = character(context)
    _block_items[:] = [(package, label, package) for package, label in state_blocks.candidates(armature)]         if armature is not None else []
    return _block_items or [("NONE", "No controller with custom values or dissolve", "")]


def block_ids(self, context):
    from ..animation import state_blocks
    armature = character(context)
    _block_items[:] = [(b, b, "") for b in sorted(state_blocks.registry(armature))] if armature is not None else []
    return _block_items or [("NONE", "No block", "")]


class WW_OT_add_state_block(bpy.types.Operator):
    """Add one of the character's material controllers as a block: its Start / Loop / End as NLA strips on the parts it reaches, with the game's curves, which you can move, scale, repeat and edit"""

    bl_idname = "ww.add_state_block"
    bl_label = "Add State Block"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "controller"

    controller: EnumProperty(name="Controller", items=block_controllers)
    start: IntProperty(name="Start Frame", default=1, description="The frame the block starts on")
    hold: bpy.props.FloatProperty(name="Hold (s)", default=1.0, min=0.0,
                                  description="How long the Loop phase holds before the End phase")
    ask: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def invoke(self, context, event):
        self.start = context.scene.frame_current
        if self.properties.is_property_set("controller"):
            # Chosen already (a tile of Browse States): straight to the start and the hold.
            return context.window_manager.invoke_props_dialog(self, title="Add State Block")
        self.ask = True             # after the search, a dialog for the start and the hold
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        block_controllers(self, context)
        label = next((name for key, name, _tip in _block_items if key == self.controller), self.controller)
        layout.label(text=label)
        layout.prop(self, "start")
        layout.prop(self, "hold")

    def execute(self, context):
        from ..animation import state_blocks
        if self.controller == "NONE":
            self.report({"WARNING"}, "the character has no controller with custom values or a dissolve")
            return {"CANCELLED"}
        if self.ask:
            self.ask = False
            return context.window_manager.invoke_props_dialog(self, title="Add State Block")
        lines = []
        made = state_blocks.add(character(context), self.controller, float(self.start), self.hold, lines)
        for line in lines:
            print("WW Block: " + line)
        self.report({"INFO"} if made else {"WARNING"}, "; ".join(lines[-2:]) or "nothing built")
        return {"FINISHED"} if made else {"CANCELLED"}


class WW_OT_remove_state_block(bpy.types.Operator):
    """Remove a state block: its strips and actions, and the material inputs no other block reads"""

    bl_idname = "ww.remove_state_block"
    bl_label = "Remove State Block"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "block"

    block: EnumProperty(name="Block", items=block_ids)

    @classmethod
    def poll(cls, context):
        from ..animation import state_blocks
        armature = character(context)
        return armature is not None and bool(state_blocks.registry(armature))

    def invoke(self, context, event):
        if self.properties.is_property_set("block"):
            return context.window_manager.invoke_confirm(self, event, title="Remove State Block",
                                                         message="Remove %s?" % self.block, confirm_text="Remove")
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from ..animation import state_blocks
        lines = []
        state_blocks.remove(character(context), self.block, lines)
        self.report({"INFO"}, "; ".join(lines) or "nothing removed")
        return {"FINISHED"}


# ---------------------------------------------------------------------- effect blocks

_effect_items = []          # kept alive for the enum (see _block_items)


def effect_systems(self, context):
    from ..animation import effect_blocks
    armature = character(context)
    _effect_items[:] = [(key, label, key) for key, label in effect_blocks.catalog(armature)] \
        if armature is not None else []
    return _effect_items or [("NONE", "No effect in this character's clips (WW_Notifies.json)", "")]


def effect_block_ids(self, context):
    from ..animation import effect_blocks
    armature = character(context)
    _effect_items[:] = [(b, b, "") for b in sorted(effect_blocks.registry(armature))] if armature is not None else []
    return _effect_items or [("NONE", "No effect block", "")]


class WW_OT_add_effect_block(bpy.types.Operator):
    """Add one effect system from the character's clips on its own: placed from the current frame, its animation in NLA strips you can move and scale"""

    bl_idname = "ww.add_effect_block"
    bl_label = "Add Effect Block"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "system"

    system: EnumProperty(name="System", items=effect_systems)
    start: IntProperty(name="Start Frame", default=1, description="The frame the effect starts on")
    socket: StringProperty(name="Socket", default="",
                           description="The bone it sits on; empty: the one the game uses")
    ask: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def invoke(self, context, event):
        self.start = context.scene.frame_current
        self.socket = ""
        if self.properties.is_property_set("system"):
            # Chosen already (a tile of Browse Effects): straight to the start and the socket.
            return context.window_manager.invoke_props_dialog(self, title="Add Effect Block")
        self.ask = True             # after the search, a dialog for the start and the socket
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        armature = character(context)
        effect_systems(self, context)
        label = next((name for key, name, _tip in _effect_items if key == self.system), self.system)
        layout.label(text=label)
        layout.prop(self, "start")
        if armature is not None and armature.type == "ARMATURE":
            layout.prop_search(self, "socket", armature.data, "bones", text="Socket")
        else:
            layout.prop(self, "socket")
        layout.label(text="Empty socket: the bone the game uses", icon="INFO")

    def execute(self, context):
        from ..animation import effect_blocks
        if self.system == "NONE":
            self.report({"WARNING"}, "no effect in this character's clips")
            return {"CANCELLED"}
        if self.ask:
            self.ask = False
            return context.window_manager.invoke_props_dialog(self, title="Add Effect Block")
        lines = []
        armature = character(context)
        from . import status
        with status.busy(context, status.character_name(armature), "Adding an effect block to"):
            made = effect_blocks.add(armature, self.system, float(self.start), self.socket.strip(), lines)
        for line in lines:
            print("WW Effect Block: " + line)
        status.record(armature, "Block", (lines[-1] if lines else "nothing placed"), lines[:-1], problem=not made)
        if made:
            from ..shading import own_light
            own_light.refresh(armature, context.scene)
        self.report({"INFO"} if made else {"WARNING"}, "; ".join(lines[-1:]) or "nothing placed")
        return {"FINISHED"} if made else {"CANCELLED"}


class WW_OT_remove_effect_block(bpy.types.Operator):
    """Remove an effect block: its objects, strips and the material copies nothing else uses"""

    bl_idname = "ww.remove_effect_block"
    bl_label = "Remove Effect Block"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "block"

    block: EnumProperty(name="Block", items=effect_block_ids)

    @classmethod
    def poll(cls, context):
        from ..animation import effect_blocks
        armature = character(context)
        return armature is not None and bool(effect_blocks.registry(armature))

    def invoke(self, context, event):
        if self.properties.is_property_set("block"):
            return context.window_manager.invoke_confirm(self, event, title="Remove Effect Block",
                                                         message="Remove %s?" % self.block, confirm_text="Remove")
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from ..animation import effect_blocks
        lines = []
        effect_blocks.remove(character(context), self.block, lines)
        self.report({"INFO"}, "; ".join(lines) or "nothing removed")
        return {"FINISHED"}


def block_start(armature, block_id):
    """Where an effect block starts now, or None."""
    from ..animation import effect_blocks
    block = effect_blocks.registry(armature).get(block_id) if armature is not None else None
    return float(block.get("start") or 0.0) if block is not None else None


def fill_start(self, context):
    start = block_start(character(context), self.block)
    if start is not None:
        self.start = start


class WW_OT_retime_effect_block(bpy.types.Operator):
    """Move an effect block's strips (all its objects and materials at once) to a new start frame and change its speed"""

    bl_idname = "ww.retime_effect_block"
    bl_label = "Retime Effect Block"
    bl_options = {"REGISTER", "UNDO"}

    block: EnumProperty(name="Block", items=effect_block_ids, update=fill_start)
    start: bpy.props.FloatProperty(name="Start", default=1.0, description="The frame the block starts on")
    speed: bpy.props.FloatProperty(name="Speed", default=1.0, min=0.05, max=20.0,
                                   description="How fast it plays: 0.5 is twice as slow, 2 twice as fast")

    @classmethod
    def poll(cls, context):
        return WW_OT_remove_effect_block.poll(context)

    def invoke(self, context, event):
        fill_start(self, context)
        self.speed = 1.0
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "block")
        layout.prop(self, "start")
        layout.prop(self, "speed")

    def execute(self, context):
        from ..animation import effect_blocks
        lines = []
        now = block_start(character(context), self.block)
        offset = (self.start - now) if now is not None else 0.0
        done = effect_blocks.retime(character(context), self.block, offset, self.speed, lines)
        self.report({"INFO"}, "; ".join(lines) or "nothing retimed")
        return {"FINISHED"} if done else {"CANCELLED"}


class WW_OT_effect_block_visible(bpy.types.Operator):
    """Show or hide an effect block, whatever its timing says; its timing is kept"""

    bl_idname = "ww.effect_block_visible"
    bl_label = "Effect Block Visible"
    bl_options = {"REGISTER", "UNDO"}

    block: EnumProperty(name="Block", items=effect_block_ids)

    @classmethod
    def poll(cls, context):
        return WW_OT_remove_effect_block.poll(context)

    def execute(self, context):
        from ..animation import effect_blocks
        armature = character(context)
        block = effect_blocks.registry(armature).get(self.block)
        if block is None:
            return {"CANCELLED"}
        visible = not block.get("visible", True)
        count = effect_blocks.set_visible(armature, self.block, visible)
        self.report({"INFO"}, "%s %s (%d object(s))" % (self.block, "shown" if visible else "hidden", count))
        return {"FINISHED"}


class WW_OT_effect_block_look(bpy.types.Operator):
    """Change this effect block's look: Intensity, Tint and Opacity over the whole effect. 1 and white leave it as in the game"""

    bl_idname = "ww.effect_block_look"
    bl_label = "Effect Block Look"
    bl_options = {"REGISTER", "UNDO"}

    block: EnumProperty(name="Block", items=effect_block_ids)
    intensity: bpy.props.FloatProperty(name="Intensity", default=1.0, min=0.0, soft_max=10.0,
                                       description="Blender-side control. How bright the effect's colour is")
    tint: bpy.props.FloatVectorProperty(name="Tint", subtype="COLOR", size=3, default=(1.0, 1.0, 1.0), min=0.0,
                                        soft_max=1.0, description="Blender-side control. A colour the effect's colour "
                                        "is multiplied by")
    opacity: bpy.props.FloatProperty(name="Opacity", default=1.0, min=0.0, soft_max=1.0,
                                     description="Blender-side control. How opaque the effect is")

    @classmethod
    def poll(cls, context):
        return WW_OT_remove_effect_block.poll(context)

    def invoke(self, context, event):
        from ..animation import effect_blocks
        look = (effect_blocks.registry(character(context)).get(self.block) or {}).get("look") or {}
        self.intensity = look.get("Intensity", 1.0)
        self.tint = look.get("Tint", (1.0, 1.0, 1.0))
        self.opacity = look.get("Opacity", 1.0)
        return context.window_manager.invoke_props_dialog(self, title="Look: %s" % self.block)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "intensity")
        layout.prop(self, "tint")
        layout.prop(self, "opacity")

    def execute(self, context):
        from ..animation import effect_blocks
        lines = []
        values = {"Intensity": self.intensity, "Tint": tuple(self.tint), "Opacity": self.opacity}
        reached = effect_blocks.set_look(character(context), self.block, values, lines)
        self.report({"INFO"} if reached else {"WARNING"}, "; ".join(lines))
        return {"FINISHED"} if reached else {"CANCELLED"}


class WW_OT_select_effect_block(bpy.types.Operator):
    """Select this effect block, so the NLA editor shows its one track: drag or scale the strip to retime the whole effect. Shift also selects its objects"""

    bl_idname = "ww.select_effect_block"
    bl_label = "Select Effect Block"
    bl_options = {"REGISTER", "UNDO"}

    block: EnumProperty(name="Block", items=effect_block_ids)
    objects: BoolProperty(name="With Its Objects", default=False, options={"SKIP_SAVE"},
                          description="Select the block's objects as well as its handle")

    @classmethod
    def poll(cls, context):
        return WW_OT_remove_effect_block.poll(context)

    def invoke(self, context, event):
        self.objects = event.shift
        return self.execute(context)

    def execute(self, context):
        from ..animation import effect_blocks
        block = effect_blocks.registry(character(context)).get(self.block)
        if block is None:
            return {"CANCELLED"}
        layer = context.view_layer
        handle = layer.objects.get(block.get("handle") or "")
        names = block.get("objects") or [] if self.objects or handle is None else []
        objects = [layer.objects.get(name) for name in names]
        objects = [o for o in objects if o is not None]
        if handle is None and not objects:
            self.report({"WARNING"}, "%s has no object in this view layer" % self.block)
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for obj in layer.objects:
            obj.select_set(False)
        for obj in objects:
            obj.select_set(True)
        if handle is not None:
            handle.select_set(True)
            from ..animation import block_handle
            block_handle.select_handle_strip(block)     # the drag then moves the handle's strip only
        layer.objects.active = handle if handle is not None else objects[0]
        self.report({"INFO"}, "%s: %s selected" % (self.block, "its handle" + (" and %d object(s)" % len(objects)
                                                                               if objects else "")
                                                 if handle is not None else "%d object(s)" % len(objects)))
        return {"FINISHED"}
