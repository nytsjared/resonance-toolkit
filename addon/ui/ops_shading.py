"""The shading operators: outlines, mipmaps, environmental lights, damage, the viewport compositor, the scene refreshes
Refresh Materials and Select Light."""


import bpy
from bpy.props import EnumProperty

from ..shading import damage, mipmaps, routing
from ..core import modifiers, report
from ..states import state_switch
from . import selection


def character(context):
    """The character the state, see-through and damage buttons act on: the selected one, else the one the panel
    shows them for."""
    from ..states import state_list
    return state_switch.armature_of(context.active_object) or state_list.chosen(context)


class WW_OT_toggle_viewport_compositor(bpy.types.Operator):
    """Turn the viewport compositor on or off for this 3D viewport"""

    bl_idname = "ww.toggle_viewport_compositor"
    bl_label = "Toggle Viewport Compositor"
    bl_options = {"REGISTER"}

    ON = "ALWAYS"
    OFF = "DISABLED"

    @classmethod
    def poll(cls, context):
        return getattr(context.space_data, "type", None) == "VIEW_3D"

    def execute(self, context):
        shading = context.space_data.shading
        # CAMERA counts as on: the toggle only ever moves between on and off, and does not
        # throw away a camera-only setting without saying so.
        shading.use_compositor = self.OFF if shading.use_compositor != self.OFF else self.ON
        self.report({"INFO"}, "Viewport compositor %s"
                              % ("off" if shading.use_compositor == self.OFF else "on"))
        return {"FINISHED"}


class WW_OT_toggle_outlines(bpy.types.Operator):
    """Show or hide the outlines on every mesh of the character and on the models placed for it, in the viewport"""

    bl_idname = "ww.toggle_outlines"
    bl_label = "Toggle Outlines"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(modifiers.outline_modifiers(selection.character_armature(context)))

    def execute(self, context):
        armature = selection.character_armature(context)
        found = modifiers.outline_modifiers(armature)
        # Any one showing counts as on, so a half-on character is turned fully off first.
        show = not any(m.show_viewport for m in found)
        if armature is not None:
            found = found + modifiers.placed_outline_modifiers(armature)
        from ..shading import drop_weights
        for modifier in found:
            modifier.show_viewport = show
            drop_weights.follow(modifier)
        self.report({"INFO"}, "Outlines %s on %d mesh(es)"
                              % ("on" if show else "off", len(found)))
        return {"FINISHED"}


class WW_OT_mip_level(bpy.types.Operator):
    """Choose the mip level of the selected model's textures (any kind). Off uses the original files; a texture with fewer mips stays at its last one"""

    bl_idname = "ww.mip_level"
    bl_label = "Mipmap Level"
    bl_options = {"REGISTER", "UNDO"}

    level: EnumProperty(
        name="Mipmap Level",
        items=[(str(n), mipmaps.label(n), "") for n in range(mipmaps.MAX_LEVEL + 1)],
    )

    @classmethod
    def poll(cls, context):
        from ..states import state_list
        if state_list.chosen(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def execute(self, context):
        from ..states import state_list
        armature = state_list.chosen(context)
        level = int(self.level)
        changed, with_mips = mipmaps.apply(armature, level)
        if not with_mips:
            self.report({"WARNING"}, mipmaps.NO_MIPS)
            return {"CANCELLED"}
        self.report({"INFO"}, "Mipmap Level %s: %d of %d texture(s) changed"
                              % (mipmaps.label(level), changed, with_mips))
        return {"FINISHED"}


class WW_OT_refresh_outlines(bpy.types.Operator):
    """Set every outline's ViewSizeX/Y again from the current render resolution, so the line stays one pixel wide"""

    bl_idname = "ww.refresh_outlines"
    bl_label = "Refresh Outlines"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from ..shading import outlines
        done, (width, height) = outlines.refresh(context.scene)
        if not done:
            self.report({"WARNING"}, "No outline modifier in the file")
            return {"CANCELLED"}
        self.report({"INFO"}, "%d outline(s) set to %d x %d" % (done, width, height))
        return {"FINISHED"}


class WW_OT_refresh_scene_effects(bpy.types.Operator):
    """Set the glass, black hole and Distortion states from every material in the scene"""

    bl_idname = "ww.refresh_scene_effects"
    bl_label = "Refresh Scene Effects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from ..shading import black_hole, distortion, glass, heta
        run_report = report.Report()
        glass_on = glass.scene_state(context.scene, run_report)
        hole_on = black_hole.scene_state(context.scene, run_report, convert=True)
        distortion_on = distortion.scene_state(context.scene, run_report)
        heta_on = heta.scene_state(context.scene, run_report)
        run_report.print()
        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    "Glass %s, Black hole %s, Distortion %s, HETA %s"
                    % ("on" if glass_on else "off", "on" if hole_on else "off",
                       "on" if distortion_on else "off", "on" if heta_on else "off"))
        return {"FINISHED"}


class WW_OT_env_lights(bpy.types.Operator):
    """Turn UseEnvLights on or off on every material of the selected character, weapon, prop or monster, outlines included; kept through Switch State"""

    bl_idname = "ww.env_lights"
    bl_label = "Use Environmental Lights"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..shading import env_lights
        return env_lights.character_of(context.active_object) is not None

    def execute(self, context):
        from ..shading import env_lights
        collection = env_lights.character_of(context.active_object)
        on, changed = env_lights.toggle(collection)
        self.report({"INFO"}, "Environmental lights %s on %d material(s) of %s"
                              % ("on" if on else "off", len(changed), collection.name))
        return {"FINISHED"}


class WW_OT_update_scene_dependencies(bpy.types.Operator):
    """Set the scene's effect layers and compositor switches, every outline's resolution, everything that follows the camera (to the active one), and the env lights' shadow linking"""

    bl_idname = "ww.update_scene_dependencies"
    bl_label = "Update Scene Dependencies"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from ..shading import scene_deps
        run_report = report.Report()
        summary = scene_deps.update(context.scene, run_report)
        run_report.print()
        self.report({"WARNING"} if len(run_report) else {"INFO"}, summary)
        return {"FINISHED"}


class WW_OT_switch_state(bpy.types.Operator):
    """Swap this character to its other look, for every part that has one"""

    bl_idname = "ww.switch_state"
    bl_label = "Switch State"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return character(context) is not None

    def execute(self, context):
        armature = character(context)
        if armature is None:
            self.report({"ERROR"}, "Select the character's armature or one of its meshes")
            return {"CANCELLED"}

        moved, run_report = state_switch.switch(armature)
        if not moved:
            self.report({"WARNING"}, "Nothing on this character has a second state")
            return {"CANCELLED"}

        from ..shading import see_through
        see_through.refresh(armature, run_report)       # the see-through copies follow the new look
        run_report.print()
        state = getattr(run_report, "state_label", None)
        if state:
            # A state-table row: say which state the character is in.
            message = "State %s: %d change(s)" % (state, len(moved))
        else:
            message = "Switched %d material(s): %s" % (
                len(moved), ", ".join(routing.part_of(new) for _old, new in moved))
        self.report({"WARNING"} if len(run_report) else {"INFO"}, message)
        return {"FINISHED"}


class WW_OT_rebuild_see_through(bpy.types.Operator):
    """Make this character's see-through copies again from its materials as they are now (changes made by hand to a copy's material are lost)"""

    bl_idname = "ww.rebuild_see_through"
    bl_label = "Rebuild See-Through"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return character(context) is not None

    def execute(self, context):
        from ..shading import see_through
        armature = character(context)
        if armature is None:
            self.report({"ERROR"}, "Select the character's armature or one of its meshes")
            return {"CANCELLED"}
        run_report = report.Report()
        made = see_through.rebuild(armature, run_report)
        see_through.scene_state(context.scene, run_report)
        run_report.print()
        if not made:
            self.report({"WARNING"}, "Nothing to see through on this character, or no scene camera")
            return {"CANCELLED"}
        self.report({"INFO"}, "See-through made again: %s" % ", ".join(o.name for o in made))
        return {"FINISHED"}


class WW_OT_remove_see_through(bpy.types.Operator):
    """Take this character's see-through copies, casters and materials away; its bangs show to shader rays again"""

    bl_idname = "ww.remove_see_through"
    bl_label = "Remove See-Through"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return character(context) is not None

    def execute(self, context):
        from ..shading import see_through
        armature = character(context)
        if armature is None:
            self.report({"ERROR"}, "Select the character's armature or one of its meshes")
            return {"CANCELLED"}
        removed = see_through.remove_for(see_through.character_of(armature), armature=armature)
        see_through.scene_state(context.scene)
        if not removed:
            self.report({"WARNING"}, "This character has no see-through parts")
            return {"CANCELLED"}
        self.report({"INFO"}, "See-through removed: %d object(s)" % len(removed))
        return {"FINISHED"}


class WW_OT_toggle_damage(bpy.types.Operator):
    """Swap this character's textures for their damaged pair, and turn the new shaders' damage on or off"""

    bl_idname = "ww.toggle_damage"
    bl_label = "Toggle Damage"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return character(context) is not None

    def execute(self, context):
        armature = character(context)
        if armature is None:
            self.report({"ERROR"}, "Select the character's armature or one of its meshes")
            return {"CANCELLED"}

        moved, run_report, switched = damage.toggle(armature)
        if not moved and not switched:
            self.report({"WARNING"}, "This character has no damaged textures and no "
                                     "new-shading damage")
            return {"CANCELLED"}

        run_report.print()
        parts = []
        if moved:
            parts.append("swapped %d texture(s) on %d material(s)"
                         % (len(moved), len({name for name, _n, _w, _i in moved})))
        if switched:
            parts.append("damage values on %d material(s)" % len(switched))
        message = "; ".join(parts)
        self.report({"WARNING"} if len(run_report) else {"INFO"},
                    message[:1].upper() + message[1:])
        return {"FINISHED"}


# The enum's items must outlive the call that builds them.
class WW_OT_refresh_materials(bpy.types.Operator):
    """Bring every character in the file up to date with the shader .blend and the effect compendium: their groups and templates appended again, every character's materials rebuilt, hand edits and the shown state kept"""

    bl_idname = "ww.refresh_materials"
    bl_label = "Refresh Materials"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..core import refresh_materials
        if not refresh_materials.models()[0]:
            cls.poll_message_set("No characters in the file")
            return False
        return True

    def invoke(self, context, event):
        from ..core import refresh_materials
        found, _unknown = refresh_materials.models()
        return context.window_manager.invoke_confirm(
            self, event, title="Refresh Materials",
            message="This rebuilds the materials of every character in the file (%d) from the shader .blend and the "
                    "effect compendium. It can take a while." % len(found),
            confirm_text="Refresh", icon="WARNING")

    def execute(self, context):
        from ..core import prefs, refresh_materials
        if prefs.shader_blend(context) is None:
            self.report({"ERROR"}, "No shader .blend chosen: Run Setup asks for it")
            return {"CANCELLED"}
        run_report = report.Report()
        _rebuilt, lines = refresh_materials.run(run_report)
        run_report.print()
        self.report({"WARNING"} if len(run_report) else {"INFO"}, "; ".join(lines))
        return {"FINISHED"}


class WW_OT_select_light(bpy.types.Operator):
    """Select the light direction the selected character's toon shading reads (its own, or the scene's), to turn it with R"""

    bl_idname = "ww.select_light"
    bl_label = "Select Light"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..shading import own_light
        from ..states import state_list
        if own_light.light_for(context.scene, state_list.chosen(context)) is None:
            cls.poll_message_set("The scene has no Light Direction")
            return False
        return True

    def execute(self, context):
        from ..shading import own_light
        from ..states import state_list
        light = own_light.light_for(context.scene, state_list.chosen(context))
        layer = context.view_layer
        if layer.objects.get(light.name) is None:
            self.report({"WARNING"}, "%s is not in this view layer" % light.name)
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        light.hide_set(False)
        for obj in layer.objects:
            obj.select_set(False)
        light.select_set(True)
        layer.objects.active = light
        self.report({"INFO"}, "%s selected: rotate it (R) to move the light" % light.name)
        return {"FINISHED"}
