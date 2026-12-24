"""The rig operators: Build Metarig, Generate Rig, Rig Bone Chain, Remove Rig, the chain bind and the face panel."""


import bpy

from ..rig import (chain_rig, corrective, metarig, modes, rig_bind, rig_generate, rig_prechecks, rig_remove,
    skeleton, twist)
from ..face import face_build, face_panel
from ..core import package, paths, prefs, report
from ..mech import mech_rig


class WW_OT_build_metarig(bpy.types.Operator):
    """Fit a Rigify metarig to this character's skeleton"""

    bl_idname = "ww.build_metarig"
    bl_label = "Build Metarig"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        # A WW armature is in the file and no metarig exists for it yet.
        found = skeleton.chosen_for_rig()
        if len(found) != 1:
            return False
        return metarig.existing(skeleton.character_of(found[0])) is None

    def execute(self, context):
        run_report = report.Report()
        results = rig_prechecks.run()
        failed = rig_prechecks.failures(results)
        if failed:
            for result in results:
                print("WW Rig: " + str(result))
            self.report({"ERROR"}, "; ".join(
                "%s: %s" % (r.name, r.detail) if r.detail else r.name for r in failed))
            return {"CANCELLED"}

        armature = skeleton.find_armature(run_report)
        rig_text = metarig.text_name(skeleton.character_of(armature))
        built = metarig.build(armature, skeleton.character_of(armature), run_report)
        metarig.write_report(run_report, armature, built, name=rig_text)
        run_report.print()

        if built is None:
            self.report({"ERROR"}, "the metarig could not be built -- see %s"
                                   % rig_text)
            return {"CANCELLED"}
        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    "%s built with %d bones -- see %s in the Text Editor"
                    % (built.name, len(built.data.bones), rig_text))
        return {"FINISHED"}


class WW_OT_generate_rig(bpy.types.Operator):
    """Fit a Rigify metarig to the skeleton, set its parameters and generate the control rig"""

    bl_idname = "ww.generate_rig"
    bl_label = "Generate Rig"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        # No rig has been generated for the character yet. The metarig is built first when
        # there is none (Build Metarig is not on the panel).
        found = skeleton.chosen_for_rig()
        if len(found) != 1:
            cls.poll_message_set("Select a character, or a monster or NPC with a human body")
            return False
        if rig_generate.existing(skeleton.character_of(found[0])) is not None:
            cls.poll_message_set("The rig is already generated")
            return False
        return True

    def execute(self, context):
        run_report = report.Report()
        results = rig_prechecks.run()
        failed = rig_prechecks.failures(results)
        if failed:
            self.report({"ERROR"}, "; ".join(
                "%s: %s" % (r.name, r.detail) if r.detail else r.name for r in failed))
            return {"CANCELLED"}

        armature = skeleton.find_armature(run_report)
        character = skeleton.character_of(armature)
        rig_text = metarig.text_name(character)
        built = metarig.existing(character)
        if built is None:
            # The metarig first, as Build Metarig does.
            built = metarig.build(armature, character, run_report)
            if built is None:
                metarig.write_report(run_report, armature, built, name=rig_text)
                run_report.print()
                self.report({"ERROR"}, "the metarig could not be built -- see %s"
                                       % rig_text)
                return {"CANCELLED"}

        from . import status
        with status.busy(context, character, "Generating the rig of"):
            rig, bound, twisted = build_rig(armature, built, character, run_report)
        _summary_rig = rig

        metarig.write_report(run_report, armature, built, name=rig_text, rig=_summary_rig)
        run_report.print()

        if rig is None:
            status.record(armature, "Rig", "Rigify could not generate", problem=True, text=rig_text)
            self.report({"ERROR"}, "Rigify could not generate -- see %s"
                                   % rig_text)
            return {"CANCELLED"}
        # Both sit right under the rig and only get in the way of it. Hidden, not removed:
        # Remove Rig shows them again.
        rig_remove.show([armature, built], hidden=True)
        pose_on(context, rig)
        status.record(armature, "Rig", "%s: %d bones, driving %d plus %d twist%s" % (
            rig.name, len(rig.data.bones), len(bound), len(twisted),
            ", %d warning(s)" % len(run_report) if len(run_report) else ""), text=rig_text)
        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    "%s generated with %d bones, driving %d plus %d twist -- see %s in "
                    "the Text Editor"
                    % (rig.name, len(rig.data.bones), len(bound), len(twisted),
                       rig_text))
        return {"FINISHED"}


def pose_on(context, rig):
    """Leave the user posing: the rig selected, active and in Pose mode. Best effort: a context with no view layer
    to switch in keeps Object mode."""
    try:
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for obj in context.view_layer.objects:
            obj.select_set(False)
        rig.select_set(True)
        context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="POSE")
    except RuntimeError:
        pass


def build_rig(armature, built, character, run_report):
    """The whole of what Generate Rig does after the metarig: generate, bind, twist and
    correctives."""
    mech = mech_rig.is_leader(armature)
    if mech:
        mech_rig.rest_carriers(armature)
    rig, _offsets = rig_generate.run(built, armature, character, run_report)
    if rig is None:
        if mech:
            mech_rig.pose_carriers(armature)
        return None, [], []

    if mech:
        mech_rig.place(armature, rig)
    # Generate carries on through the binding: a rig that drives nothing is not a useful
    # thing to stop at.
    bound, _off = rig_bind.run(armature, rig, run_report)
    if mech:            # no twist or corrective bones
        mech_rig.adopt(armature, rig, run_report)
        return rig, bound, []
    # Twist and correctives are relationships inside the game skeleton, so they do not depend on the
    # rig; they are built here because this is the button that rigs.
    twisted = twist.run(armature, run_report)
    corrective.run(armature, run_report)
    corrective.drive(armature, skeleton.body_type(armature), run_report)
    return rig, bound, twisted


class WW_OT_remove_rig(bpy.types.Operator):
    """Remove the rig and metarig and go back to the imported armature. A face panel copy on the rig is deleted; one on the imported armature is kept"""

    bl_idname = "ww.remove_rig"
    bl_label = "Remove Rig"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        found = skeleton.chosen_for_rig()
        if len(found) != 1:
            return False
        character = skeleton.character_of(found[0])
        return (metarig.existing(character) is not None
                or rig_generate.existing(character) is not None)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        found = skeleton.chosen_for_rig()
        armature = found[0] if len(found) == 1 else None
        lines, problem = rig_remove.run(armature, skeleton.character_of(armature))
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        for line in lines:
            print("WW Rig: " + line)
        self.report({"INFO"}, "; ".join(lines))
        return {"FINISHED"}


class WW_OT_rig_chain(bpy.types.Operator):
    """Add one IK control that the selected chain of bones follows. Select the chain's bones on the rig in Pose mode, the last one active"""

    bl_idname = "ww.rig_chain"
    bl_label = "Rig Bone Chain"
    bl_options = {"REGISTER", "UNDO"}

    @staticmethod
    def source(context):
        """(the armature whose bones are selected, the imported armature they stand for), or (None, None). The rig's
        chain controls carry the game bones' names, so a selection on the rig reads as one on the imported armature."""
        obj = context.active_object
        if context.mode != "POSE" or obj is None or obj.type != "ARMATURE":
            return None, None
        imported = skeleton.imported_of(obj)
        if imported is None:
            return None, None
        if obj is imported or obj is rig_generate.existing(skeleton.character_of(imported)):
            return obj, imported
        return None, None

    @classmethod
    def poll(cls, context):
        if cls.source(context)[0] is None:
            cls.poll_message_set("Select the rig, enter Pose mode and select the chain's bones, the last one active")
            return False
        return True

    def execute(self, context):
        run_report = report.Report()
        picked_on, armature = self.source(context)
        character = skeleton.character_of(armature)

        chosen = [b.name for b in (context.selected_pose_bones or []) if b.id_data is picked_on]
        active = context.active_pose_bone
        tip = active.name if active is not None and active.id_data is picked_on else None
        names, problem = chain_rig.chain_from(armature, [n for n in chosen if n in armature.data.bones],
                                              tip if tip in armature.data.bones else None)
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        stray = chain_rig.usable(armature, names)
        if stray:
            self.report({"ERROR"}, "%s is driven elsewhere and cannot be a chain"
                                   % stray[0])
            return {"CANCELLED"}

        rig = rig_generate.existing(character)
        if rig is None:
            self.report({"ERROR"}, "no rig for %s -- press Generate Rig first" % character)
            return {"CANCELLED"}

        # ⚠ Out of pose mode before touching another object: `mode_set` cannot leave pose
        # mode on one object to enter edit mode on another.
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        control, problem = chain_rig.build(rig, names, run_report)
        run_report.print()
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}

        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    "%s now drives %d bone(s) from %s"
                    % (control, len(names), names[0]))
        return {"FINISHED"}


class WW_OT_setup_face_panel(bpy.types.Operator):
    """Merge the face panel into the selected armature, split the per-side keys and drive the face"""

    bl_idname = "ww.setup_face_panel"
    bl_label = "Setup Face Panel"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        # The character's own armature, its rig or its metarig, with face shape keys of its own (the meshes'
        # fallback to the file's one skeleton would let a monster or a weapon through).
        if obj is None or obj.type != "ARMATURE" or skeleton.imported_of(obj) is None:
            cls.poll_message_set("Select the character's armature or its rig")
            return False
        meshes, note = face_panel.meshes_for(skeleton.imported_of(obj))
        if not meshes or note:
            cls.poll_message_set("The selected armature drives no face shape keys")
            return False
        return True

    def execute(self, context):
        target = context.active_object
        shader = paths.to_path(prefs.blend_choice(package.SHADER, context))

        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        run_report = report.Report()
        from . import status
        owner = skeleton.imported_of(target)
        with status.busy(context, status.character_name(owner), "Setting up the face panel of"):
            lines, problem = face_panel.run(target, shader, run_report)
        run_report.print()
        if problem:
            status.record(owner, "Face", problem, run_report.as_text().splitlines(), problem=True)
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        for line in lines:
            print("Face panel: %s" % line)
        status.record(owner, "Face", face_panel.SUCCESS, list(lines) + run_report.as_text().splitlines()
                      if len(run_report) else list(lines))
        self.report({"INFO"}, face_panel.SUCCESS)
        return {"FINISHED"}


class WW_OT_build_face(bpy.types.Operator):
    """Build the face slider board on the rig and drive the shape keys from it"""

    bl_idname = "ww.build_face"
    bl_label = "Build Face"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        found = skeleton.chosen()
        if len(found) != 1:
            return False
        return rig_generate.existing(skeleton.character_of(found[0])) is not None

    def execute(self, context):
        armature = skeleton.chosen()[0]
        rig = rig_generate.existing(skeleton.character_of(armature))
        if rig is None:
            self.report({"ERROR"}, "no rig -- press Generate Rig first")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

        run_report = report.Report()
        built, problem = face_build.build(armature, rig, run_report)
        run_report.print()
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}

        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    "%d face control(s) on %s" % (built, rig.name))
        return {"FINISHED"}


class WW_OT_toggle_chain_bind(bpy.types.Operator):
    """Hand the hair, skirt and Piao back and forth between the rig and a physics addon"""

    bl_idname = "ww.toggle_chain_bind"
    bl_label = "Chain Bind"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        found = skeleton.chosen_for_rig()
        return len(found) == 1 and bool(modes.constraints(found[0], (modes.CHAIN_GROUP,)))

    def execute(self, context):
        armature = skeleton.chosen_for_rig()[0]
        live = not modes.chain_bind_live(armature)
        run_report = report.Report()
        modes.set_chain_bind(armature, live, run_report)
        run_report.print()
        self.report({"INFO"}, "the chains %s"
                              % ("follow the rig" if live else "are free for physics"))
        return {"FINISHED"}
