"""The Effects panel's Trail section: place or remove the floor trail a character's skates draw (`curvetrail_place`).

Type is the trail's DataAsset, listed from the selected character's export. Socket: both skates (the default), one
skate, any bone of the character's armature, or any object as the anchor. Move: an animation of the character whose
trail notifies key `Emit` (Move Start = the frame it starts); Custom: Emit on from Start to End. Lifetime takes the
DataAsset's `CurveLifeTime` whenever the type changes and can be edited. Nothing here saves the file.
"""

import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

from . import curvetrail_moves
from . import curvetrail_place as trail
from .curvetrail_place import Settings, TrailError

TYPE_PROPERTY = "ww_curvetrail_type"
SOCKET_PROPERTY = "ww_curvetrail_socket"
BONE_PROPERTY = "ww_curvetrail_bone"
OBJECT_PROPERTY = "ww_curvetrail_object"
MOVE_PROPERTY = "ww_curvetrail_move"
MOVE_START_PROPERTY = "ww_curvetrail_move_start"
START_PROPERTY = "ww_curvetrail_start"
END_PROPERTY = "ww_curvetrail_end"
LIFETIME_PROPERTY = "ww_curvetrail_lifetime"
FIELDS = (TYPE_PROPERTY, SOCKET_PROPERTY, BONE_PROPERTY, OBJECT_PROPERTY, MOVE_PROPERTY, MOVE_START_PROPERTY,
          START_PROPERTY, END_PROPERTY, LIFETIME_PROPERTY)
CUSTOM = trail.CUSTOM


def _chosen(context):
    from ..states import state_list
    return state_list.chosen(context)


def model_path(armature):
    from ..states import state_switch
    return state_switch.model_path_of(armature) if armature is not None else None


def content_root(armature, context=None):
    from . import afterimage
    return afterimage.content_root(armature, context) if armature is not None else None


def compendium(context=None):
    from . import afterimage
    return afterimage.compendium(context)


def character_name(armature):
    from . import afterimage
    return afterimage.character_name(armature)


def data_assets(armature, context=None):
    """The trail DataAssets the character's export has (names)."""
    try:
        return trail.data_assets_for(content_root(armature, context), model_path(armature))
    except (OSError, TrailError):
        return []


def data_asset_info(armature, name, context=None):
    """(material instance leaf, CurveLifeTime) of a DataAsset, or (None, None)."""
    try:
        path = trail.data_asset_file(content_root(armature, context), name)
        props = trail.read_data_asset(path) if path is not None else {}
    except (OSError, TrailError, TypeError):
        return None, None
    written = (props.get("Material") or {}).get("ObjectPath") or ""
    mi = written.rsplit("/", 1)[-1].split(".")[0] or None
    life = props.get("CurveLifeTime")
    if life is None:
        life = (trail.row().get("gn_from_da") or {}).get("Lifetime", [None, 1.0])[1]
    return mi, float(life)


def moves_for(scene, armature):
    """{move name: move} of the character whose notifies play the selected DataAsset ({} without a character)."""
    if armature is None:
        return {}
    want = getattr(scene, TYPE_PROPERTY, "")
    try:
        return {name: move for name, move in trail.moves_of(model_path(armature)).items()
                if want in curvetrail_moves.data_assets(move)}
    except (OSError, TrailError):
        return {}


def has_skates(armature):
    try:
        pair = trail.row()["sockets"]
    except TrailError:
        return False
    return armature is not None and all(b in armature.data.bones for b in pair.values())


def move_summary(scene, move):
    """`L 2 windows, R 1 window` of the selected type on the skates, for the panel."""
    fps = scene.render.fps / scene.render.fps_base
    want = getattr(scene, TYPE_PROPERTY, "")
    parts = []
    for side, bone in trail.row()["sockets"].items():
        n = len(curvetrail_moves.windows(move, want, bone, fps))
        parts.append("%s %d window%s" % (side, n, "" if n == 1 else "s"))
    return ", ".join(parts)


def settings_from_scene(scene, armature, context=None):
    move = getattr(scene, MOVE_PROPERTY, "") or CUSTOM
    lifetime = float(getattr(scene, LIFETIME_PROPERTY))
    return Settings(data_asset=getattr(scene, TYPE_PROPERTY), socket=getattr(scene, SOCKET_PROPERTY),
                    bone=getattr(scene, BONE_PROPERTY) or None, anchor_object=getattr(scene, OBJECT_PROPERTY),
                    move=move, move_start=int(getattr(scene, MOVE_START_PROPERTY)),
                    start=int(getattr(scene, START_PROPERTY)), end=int(getattr(scene, END_PROPERTY)),
                    lifetime=lifetime if lifetime > 0.0 else None, character=character_name(armature),
                    compendium=compendium(context), content_root=content_root(armature, context))


def place(scene, armature, settings, report):
    """Place `settings`' trail on `armature`; returns one row per trail (see `curvetrail_place.place`)."""
    return trail.place(scene, armature, settings, report, model_path=model_path(armature))


def remove(armature, data_asset=None):
    return trail.remove(armature, data_asset)


def placed(armature, data_asset=None):
    """The armature's trail objects and anchors (trails of `data_asset` only, when given)."""
    if armature is None:
        return []
    found = trail.trails_of(armature, data_asset)
    return found if data_asset is not None else found + trail.anchors_of(armature)


# ---------------------------------------------------------------------- the panel's settings

# Blender keeps only a pointer to an enum's strings, so the items stay referenced here.
_type_items = []
_move_items = []


def type_items(_self, context):
    armature = _chosen(context) if context is not None else None
    items = []
    for name in data_assets(armature, context):
        mi, life = data_asset_info(armature, name, context)
        short = trail.mi_leaf(mi) if mi else "?"
        items.append((name, "%s (MI %s)" % (name.replace("DA_Fx_CTDecal_", ""), short),
                      "%s: material instance %s, CurveLifeTime %s s" % (name, mi, life)))
    _type_items[:] = items or [("", "(no trails in this character's export)", "")]
    return _type_items


_move_items_key = [None]


def move_items(self, context):
    armature = _chosen(context) if context is not None else None
    # Blender asks on every redraw; rebuild only when the character, the type or the frame rate changed.
    key = (armature.name if armature is not None else None, str(model_path(armature)),
           getattr(self, TYPE_PROPERTY, ""), self.render.fps, self.render.fps_base)
    if key == _move_items_key[0] and _move_items:
        return _move_items
    found = moves_for(self, armature)
    _move_items[:] = [(CUSTOM, "Custom", "Emit on from Start to End")] + [
        (name, name, "%s (%s)" % (move_summary(self, found[name]), found[name]["path"])) for name in sorted(found)]
    _move_items_key[0] = key
    return _move_items


def type_changed(scene, context):
    """A new type starts with its DataAsset's lifetime."""
    armature = _chosen(context)
    _mi, life = data_asset_info(armature, getattr(scene, TYPE_PROPERTY, ""), context)
    if life is not None:
        setattr(scene, LIFETIME_PROPERTY, life)


def register_properties():
    scene = bpy.types.Scene
    setattr(scene, TYPE_PROPERTY, EnumProperty(
        name="Trail type", description="The trail's DataAsset, from the selected character's export",
        items=type_items, update=type_changed))
    setattr(scene, SOCKET_PROPERTY, EnumProperty(
        name="Socket", description="Where the trail is drawn from",
        items=((trail.BOTH, "Both Skates", "One trail per skate socket (Bone_Piao237_L and _R)"),
               (trail.LEFT, "Left Skate", "The left skate socket alone (Bone_Piao237_L)"),
               (trail.RIGHT, "Right Skate", "The right skate socket alone (Bone_Piao237_R)"),
               (trail.BONE, "Bone...", "Any bone of the character's armature"),
               (trail.OBJECT, "Object...", "Any object, used directly as the anchor (no floor offset)")),
        default=trail.BOTH))
    setattr(scene, BONE_PROPERTY, StringProperty(
        name="Bone", description="The bone the anchor Empty is parented to"))
    setattr(scene, OBJECT_PROPERTY, PointerProperty(
        name="Anchor", description="The object the trail follows", type=bpy.types.Object))
    setattr(scene, MOVE_PROPERTY, EnumProperty(
        name="Move", description="An animation of the character whose trail notifies key Emit per socket (read from "
                                 "the export; Move Start = the frame it starts). Custom: Emit from Start to End",
        items=move_items))
    setattr(scene, MOVE_START_PROPERTY, IntProperty(
        name="Move start", description="The frame the move starts", default=1))
    setattr(scene, START_PROPERTY, IntProperty(
        name="Start frame", description="The first frame the trail records", default=1))
    setattr(scene, END_PROPERTY, IntProperty(
        name="End frame", description="The last frame the trail records", default=60))
    setattr(scene, LIFETIME_PROPERTY, FloatProperty(
        name="Lifetime", description="How long a point of the trail lives, in seconds (the DataAsset's "
                                     "CurveLifeTime when the type is chosen)",
        default=1.0, min=0.0, soft_max=10.0, precision=3, step=1))


def unregister_properties():
    for name in FIELDS:
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)


# ---------------------------------------------------------------------- operators

class WW_OT_place_trail(bpy.types.Operator):
    """Place the chosen floor trail on the selected character: one trail object per socket, following an anchor
    Empty on the bone (or the chosen object). Placing again replaces this character's trail of that type"""

    bl_idname = "ww.place_trail"
    bl_label = "Place Trail"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if _chosen(context) is None:
            cls.poll_message_set("Select a character")
            return False
        if not getattr(context.scene, TYPE_PROPERTY, ""):
            cls.poll_message_set("No trails in this character's export")
            return False
        return True

    def execute(self, context):
        from ..core import report
        from ..ui import status
        armature = _chosen(context)
        run_report = report.Report()
        try:
            with status.busy(context, status.character_name(armature), "Placing a trail on"):
                rows = place(context.scene, armature, settings_from_scene(context.scene, armature, context),
                             run_report)
        except TrailError as failure:
            run_report.print()
            status.record(armature, "Trail", "Not placed: %s" % failure, run_report.as_text().splitlines(),
                          problem=True)
            self.report({"ERROR"}, "Trail not placed: %s" % failure)
            return {"CANCELLED"}
        run_report.print()
        line = "%s placed%s" % (", ".join(r["trail"] for r in rows),
                                ", %d warning(s)" % len(run_report) if len(run_report) else "")
        status.record(armature, "Trail", line, run_report.as_text().splitlines() if len(run_report) else ())
        self.report({"WARNING"} if len(run_report) else {"INFO"}, line)
        return {"FINISHED"}


class WW_OT_remove_trail(bpy.types.Operator):
    """Remove the selected character's floor trails of the chosen type: the trail objects, the anchors no other trail
    follows and the material copies nothing else uses"""

    bl_idname = "ww.remove_trail"
    bl_label = "Remove Trail"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        armature = _chosen(context)
        if armature is None:
            cls.poll_message_set("Select a character")
            return False
        if not placed(armature, getattr(context.scene, TYPE_PROPERTY, "") or None):
            cls.poll_message_set("The selected character has no trail of this type")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        count = remove(_chosen(context), getattr(context.scene, TYPE_PROPERTY, "") or None)
        self.report({"INFO"}, "%d trail datablock(s) removed" % count)
        return {"FINISHED"}


CLASSES = (WW_OT_place_trail, WW_OT_remove_trail)
