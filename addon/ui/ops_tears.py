"""Look > Tears: the tear type, Mirror, Animate Growth and Place, and the Show switches.

Tear Type, Mirror and Animate Growth are settings on the character's armature. The three Show switches are ordinary
properties there too, so they can be keyed: the tears' visibility follows them through drivers (`effects.tears`).
"""

import bpy
from bpy.props import BoolProperty, EnumProperty

from ..effects import tears

TYPE, MIRROR, GROWTH = "ww_tear_type", "ww_tear_mirror", "ww_tear_growth"
TYPES = ((tears.BEAD, "Bead", "A drop at the outer lower-lid corner, with its ring"),
         (tears.LID, "Lid Tear", "Tears along the lower lid"),
         (tears.CHEEK, "Down The Face", "A streak from the lid corner down to the chin's height, along a curve you "
                                        "can edit or along an annotation stroke"))


def tear_context(context, report=None):
    """The paths Place reads (the export, the shader file, the effects file) for the character's model."""
    from ..core import package, pipeline, prefs
    from ..importer import finish
    from ..states import state_list
    armature = state_list.chosen(context)
    addon_prefs = prefs.get(context)
    model = finish.model_of(armature) if armature is not None else None
    ctx = pipeline.new_context(
        model_path=str(model) if model else None,
        shader_blend=prefs.blend_choice(package.SHADER, context),
        export_root_override=addon_prefs.export_root_override if addon_prefs else None,
        compendium_blend=prefs.blend_choice(package.COMPENDIUM, context),
        report=report)
    ctx.scene = context.scene
    return ctx


class WW_OT_place_tear(bpy.types.Operator):
    """Build the chosen tear at the 3D cursor, snapped to the skin of the eye nearest to it (with Mirror, on the
    other eye too). Placing a tear again replaces that one"""

    bl_idname = "ww.place_tear"
    bl_label = "Place"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..states import state_list
        armature = state_list.chosen(context)
        if armature is None:
            cls.poll_message_set("Select a character")
            return False
        return True

    def execute(self, context):
        from ..effects.tear_assets import TearError
        from ..states import state_list
        armature = state_list.chosen(context)
        ctx = tear_context(context)
        kind = getattr(armature, TYPE)
        try:
            made = tears.place(ctx, armature, kind, context.scene.cursor.location.copy(),
                               mirror=getattr(armature, MIRROR), animate=getattr(armature, GROWTH))
        except TearError as failure:
            self.report({"ERROR"}, str(failure))
            return {"CANCELLED"}
        for _category, message in ctx.report.warnings[:5]:
            self.report({"WARNING"}, message)
        self.report({"INFO"}, "Placed %s" % ", ".join(o.name for o in made))
        return {"FINISHED"}


class WW_OT_tear_from_annotation(bpy.types.Operator):
    """Build the streak down the face along the last annotation stroke, from its upper end down (with Mirror, on the
    other cheek too). Edit the streak's curve afterwards to change its path; the streak stays on the skin, so a point
    pulled away from the face moves it less, and a stroke that leaves the face ends at the face's edge"""

    bl_idname = "ww.tear_from_annotation"
    bl_label = "Streak From Annotation"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..states import state_list
        if state_list.chosen(context) is None:
            cls.poll_message_set("Select a character")
            return False
        if tears.annotation_stroke(context.scene) is None:
            cls.poll_message_set("Draw a stroke with the Annotate tool first")
            return False
        return True

    def execute(self, context):
        from ..effects.tear_assets import TearError
        from ..states import state_list
        armature = state_list.chosen(context)
        ctx = tear_context(context)
        try:
            made = tears.place(ctx, armature, tears.CHEEK, None, mirror=getattr(armature, MIRROR),
                               animate=getattr(armature, GROWTH), stroke=tears.annotation_stroke(context.scene))
        except TearError as failure:
            self.report({"ERROR"}, str(failure))
            return {"CANCELLED"}
        for _category, message in ctx.report.warnings[:5]:
            self.report({"WARNING"}, message)
        self.report({"INFO"}, "Placed %s" % ", ".join(o.name for o in made))
        return {"FINISHED"}


CLASSES = (WW_OT_place_tear, WW_OT_tear_from_annotation)


def draw(layout, armature):
    """The Tears section of the Look panel, closed until opened."""
    header, body = layout.panel("ww_tears", default_closed=True)
    header.label(text="Tears")
    if body is None:
        return
    body.use_property_split = True
    body.use_property_decorate = False
    body.prop(armature, TYPE, text="Tear Type")
    body.prop(armature, MIRROR)
    if getattr(armature, TYPE) == tears.CHEEK:
        body.prop(armature, GROWTH)
    body.operator(WW_OT_place_tear.bl_idname, icon="PIVOT_CURSOR")
    if getattr(armature, TYPE) == tears.CHEEK:
        body.operator(WW_OT_tear_from_annotation.bl_idname, icon="GREASEPENCIL")
    shown = body.column(heading="Show")
    shown.use_property_decorate = True
    shown.prop(armature, tears.SHOW[tears.BEAD], text="Bead")
    lid = shown.row()
    lid.active = not getattr(armature, tears.SHOW[tears.BEAD])
    lid.prop(armature, tears.SHOW[tears.LID], text="Lid Tear")
    shown.prop(armature, tears.SHOW[tears.CHEEK], text="Cheek Tear")


def register_properties():
    obj = bpy.types.Object
    setattr(obj, TYPE, EnumProperty(
        name="Tear Type", items=TYPES, default=tears.BEAD, options=set(),
        description="Which tear Place builds"))
    setattr(obj, MIRROR, BoolProperty(
        name="Mirror", default=True, options=set(),
        description="Place the same tear on the other eye too, mirrored across the head's centre"))
    setattr(obj, GROWTH, BoolProperty(
        name="Animate Growth", default=True, options=set(),
        description="Grow the streak down the face over 63 frames from the current frame (keys you can move or "
                    "delete); off, the streak is shown whole"))
    setattr(obj, tears.SHOW[tears.BEAD], BoolProperty(
        name="Show Bead", default=False, update=tears.show_changed, description="Show the beads; can be keyed"))
    setattr(obj, tears.SHOW[tears.LID], BoolProperty(
        name="Show Lid Tear", default=False, update=tears.show_changed,
        description="Show the lid tears; can be keyed. They stay hidden while Show Bead is on"))
    setattr(obj, tears.SHOW[tears.CHEEK], BoolProperty(
        name="Show Cheek Tear", default=False, update=tears.show_changed, description="Show the streaks down the face; can be keyed"))


def unregister_properties():
    for name in (TYPE, MIRROR, GROWTH) + tuple(tears.SHOW.values()):
        if hasattr(bpy.types.Object, name):
            delattr(bpy.types.Object, name)
