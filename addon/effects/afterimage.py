"""The Effects panel's Afterimage section: place or remove an afterimage of the chosen character.

`place` runs the type's family (`afterimage_ol` or `afterimage_new`) with a `Settings`; `remove` takes the character's
afterimage of one type, or of every type, away. Placing again replaces the character's earlier afterimage of that
type. Everything placed carries the armature's name and the type id (`afterimage_shared.OWNER` / `TYPE`), which is how
Remove Afterimage and Remove Character find it. Nothing here saves the file.

The panel's schedule: Start and End (0 = not set) and Every N Frames (0 = the type's default). A range places a copy
every N frames from Start to End; End alone is the last spawn frame of the type's own copy count and spacing (the
Carlotta afterimage's default: two copies 0.5826 s apart). Lifetime (0 = the DataAsset's) is how long the curve table
of the Adam Smasher Sandevistan afterimage runs; the Carlotta afterimage's curves are inside its modifier.

Move: Custom keeps the schedule above; a move (`afterimage_moves`, read from the character's own export when the menu
opens) spawns its notifies' copies, Start being the frame the move starts.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

from . import afterimage_absorbed, afterimage_clone, afterimage_holo, afterimage_moves, afterimage_new, afterimage_ol
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError, Settings

FAMILIES = {"GhostOL": afterimage_ol, "GhostNew": afterimage_new, "GhostHolo": afterimage_holo,
            "GhostAbsorbed": afterimage_absorbed, "AbsorbedClone": afterimage_clone}
CLONE_FAMILY = "AbsorbedClone"
OL_FAMILY = "GhostOL"
CONTENT = ("Client", "Content", "Aki")

# The panel's settings, on the scene.
TYPE_PROPERTY = "ww_afterimage_type"
PRESET_PROPERTY = "ww_afterimage_preset"
START_PROPERTY = "ww_afterimage_start"
END_PROPERTY = "ww_afterimage_end"
EVERY_PROPERTY = "ww_afterimage_every"
SCHEDULE_PROPERTY = "ww_afterimage_schedule"
LIFETIME_PROPERTY = "ww_afterimage_lifetime"
WEAPON_PROPERTY = "ww_afterimage_weapon"
MOVE_PROPERTY = "ww_afterimage_move"
FIELDS = (TYPE_PROPERTY, PRESET_PROPERTY, SCHEDULE_PROPERTY, START_PROPERTY, END_PROPERTY, EVERY_PROPERTY, LIFETIME_PROPERTY,
          WEAPON_PROPERTY, MOVE_PROPERTY)


def family_of(type_id):
    """The type's own `family` when it has one (two families under one master row), else its master row's."""
    return shared.family(shared.type_entry(type_id))


def uses_lifetime(type_id):
    """False for a type whose curves live in its modifier (the Lifetime setting does nothing there)."""
    try:
        return family_of(type_id) != OL_FAMILY
    except AfterimageError:
        return False


def place(scene, armature, settings, report):
    """Place `settings`' afterimage for `armature`; returns the ghost object. Raises AfterimageError with the reason
    when a precondition fails; the report gets every other finding."""
    cfg = shared.configure(settings)
    if armature is not None and not cfg["ARMATURE_NAME"]:
        cfg["ARMATURE_NAME"] = armature.name      # the character it is placed on, not a search of the scene
    family = FAMILIES.get(shared.family(cfg["TYPE"]))
    if family is None:
        raise AfterimageError("no placement for the family %s" % shared.family(cfg["TYPE"]))
    return family.place(scene, cfg, report, owner=armature)


def remove(armature, type_id=None):
    """The armature's afterimage of `type_id` (every type: None). Returns the number of datablocks removed."""
    removed = shared.remove_tagged(armature, type_id)
    if removed and (type_id is None or family_of_safe(type_id) == HOLO_FAMILY):
        refresh_distortion()        # the twin's distortion layer and compositor entry follow the remaining materials
    return removed


HOLO_FAMILY = "GhostHolo"


def family_of_safe(type_id):
    try:
        return family_of(type_id)
    except AfterimageError:
        return None


class _Quiet:
    """A report for the scene-state call after a removal: nothing to say."""

    def note(self, *args, **kwargs):
        pass

    def warn(self, *args, **kwargs):
        pass


def refresh_distortion():
    from ..shading import distortion
    distortion.scene_state(bpy.context.scene, _Quiet())


def placed(armature, type_id=None):
    """The armature's afterimage objects (of `type_id`, or of any type)."""
    return [o for o in shared.tagged_objects(armature) if type_id is None or o.get(shared.TYPE) == type_id]


# ---------------------------------------------------------------------- the panel's settings

def content_root(armature, context=None):
    """The export's `Client/Content/Aki` folder for the character, or None."""
    from ..core import prefs
    from ..states import state_switch
    root = prefs.export_root(state_switch.model_path_of(armature), context)
    return root.joinpath(*CONTENT) if root is not None else None


def compendium(context=None):
    from ..core import prefs
    from ..shading import effect_compendium
    return effect_compendium.compendium_path(prefs.shader_blend(context), prefs.compendium_blend(context))


def character_name(armature):
    from ..core import multi, naming
    return multi.character_of(armature) or naming.strip_suffix(armature.name)


def settings_from_scene(scene, armature, context=None):
    """The panel's values as Settings for `armature`."""
    type_id = getattr(scene, TYPE_PROPERTY)
    family = family_of(type_id)
    preset = getattr(scene, PRESET_PROPERTY) or None
    if preset not in shared.presets(type_id):
        preset = None
    weapon = bool(getattr(scene, WEAPON_PROPERTY))
    lifetime = float(getattr(scene, LIFETIME_PROPERTY))
    settings = Settings(type_id=type_id, preset=preset, character=character_name(armature),
                        armature_name=armature.name, include_weapon=weapon,
                        lifetime_s=lifetime if lifetime > 0.0 and family != OL_FAMILY else None,
                        compendium=compendium(context), content_root=content_root(armature, context))
    # The inverted-hull family takes its weapons into the culling collection: off leaves them out.
    if family == OL_FAMILY and not weapon:
        settings.weapon_objects = []
    for key, value in shared.panel_schedule(type_id, scene, int(getattr(scene, START_PROPERTY)),
                                            int(getattr(scene, END_PROPERTY)),
                                            int(getattr(scene, EVERY_PROPERTY)),
                                            getattr(scene, SCHEDULE_PROPERTY),
                                            getattr(scene, MOVE_PROPERTY, shared.CUSTOM) or shared.CUSTOM).items():
        setattr(settings, key, value)
    return settings


# Blender keeps only a pointer to an enum's strings, so the items stay referenced here.
_type_items = []
_preset_items = []
_move_items = []


def moves_for(scene, armature, context=None):
    """{move name: move} the type can place for `armature`, from its export ({} without one). Moves whose notifies
    spawn another DataAsset are left out."""
    if armature is None:
        return {}
    try:
        cfg = shared.configure(Settings(type_id=getattr(scene, TYPE_PROPERTY),
                                        content_root=content_root(armature, context)))
        if shared.family(cfg["TYPE"]) == CLONE_FAMILY:
            return afterimage_clone.moves(cfg)          # the type's listed moves: their clones, not ghost notifies
        want = shared.type_data_asset(cfg)
        return {name: move for name, move in shared.type_moves(cfg).items()
                if afterimage_moves.data_assets(move) == [want]}
    except (AfterimageError, OSError):
        return {}


def move_summary(move, fps):
    """`n copies over s seconds` of a move, for the menu and the panel."""
    frames = afterimage_moves.spawn_frames(0, move["notifies"], fps)
    rates = "/".join("%g" % n["rate"] for n in move["notifies"])
    return "%d copies, frames +%d to +%d, %s per second" % (len(frames), frames[0], frames[-1], rates) if frames         else "no copies"


def move_life(move, fps, type_id):
    """The copy life a move gives the type, for the panel."""
    if family_of(type_id) != OL_FAMILY:
        return "DataAsset's StartTime; GhostLifeTime %s when the DataAsset has none" % "/".join(
            "%g" % n["lifetime"] for n in move["notifies"])
    life, which, mixed = afterimage_moves.lifetime(move["notifies"], fps)
    return "%g s (GhostLifeTime%s)" % (life, " of notify %d, used for all" % which if mixed else "")


def move_items(self, context):
    armature = _chosen(context) if context is not None else None
    fps = self.render.fps / self.render.fps_base
    found = moves_for(self, armature, context)
    _move_items[:] = [(shared.CUSTOM, "Custom", "The Schedule menu, Start, End and Every N")] + [
        (name, name, "%s (%s)" % (move_summary(found[name], fps), found[name]["path"])) for name in sorted(found)]
    return _move_items


def type_items(_self, _context):
    _type_items[:] = [(type_id, entry.get("name", type_id), "%s, master %s" % (entry.get("name", type_id),
                                                                              entry.get("master")))
                      for type_id, entry in shared.types().items()] or [("", "(no afterimage types)", "")]
    return _type_items


def preset_tip(preset):
    """The Material instance menu's tooltip for one preset."""
    if not isinstance(preset, dict) or "material_instance" not in preset:
        return "The material instance's values"
    tip = "Material instance %s" % preset["material_instance"]
    if preset.get("needs"):
        tip += "; not drawn yet: it needs %s" % ", ".join(preset["needs"])
    return tip


def preset_items(self, _context):
    type_id = getattr(self, TYPE_PROPERTY, "")
    found = shared.presets(type_id)
    try:
        default = shared.default_preset(shared.type_entry(type_id))
    except AfterimageError:
        default = None
    names = sorted(found, key=lambda name: (name != default, name))
    _preset_items[:] = [(name, name, preset_tip(found[name])) for name in names] \
        or [("", "(no presets)", "")]
    return _preset_items


def type_changed(scene, _context):
    """A new type starts on its own default preset."""
    try:
        default = shared.default_preset(shared.type_entry(getattr(scene, TYPE_PROPERTY)))
    except AfterimageError:
        return
    if default:
        setattr(scene, PRESET_PROPERTY, default)


def register_properties():
    scene = bpy.types.Scene
    setattr(scene, TYPE_PROPERTY, EnumProperty(
        name="Afterimage type", description="Which afterimage to place on the selected character",
        items=type_items, update=type_changed))
    setattr(scene, PRESET_PROPERTY, EnumProperty(
        name="Material instance", description="The material instance whose values the afterimage takes",
        items=preset_items))
    setattr(scene, SCHEDULE_PROPERTY, EnumProperty(
        name="Schedule", description="When the copies spawn",
        items=((shared.RANGE, "Frame Range", "A copy every N frames from Start to End"),
               (shared.LAST, "Copies Ending At", "The type's own number of copies at its own spacing, the last one "
                                                 "at End (Carlotta: 2 copies, 0.58 s apart)")),
        default=shared.RANGE))
    setattr(scene, START_PROPERTY, IntProperty(
        name="Start frame", description="The first spawn frame", default=1))
    setattr(scene, END_PROPERTY, IntProperty(
        name="End frame", description="The last spawn frame", default=60))
    setattr(scene, EVERY_PROPERTY, IntProperty(
        name="Every N frames", description="A copy every N frames between Start and End. 0: the type's default",
        default=0, min=0))
    setattr(scene, LIFETIME_PROPERTY, FloatProperty(
        name="Lifetime", description="How long each copy lives, in seconds. 0: the DataAsset's own. Not used by the "
                                     "Carlotta afterimage, whose curves are in its modifier",
        default=0.0, min=0.0, soft_max=10.0, precision=4, step=1))
    setattr(scene, MOVE_PROPERTY, EnumProperty(
        name="Move", description="A move of the character whose afterimage notifies set the spawn frames (read from "
                                 "the export: copies per second and window of each notify; Start = the frame the move "
                                 "starts). Custom: the Schedule menu",
        items=move_items))
    setattr(scene, WEAPON_PROPERTY, BoolProperty(
        name="Include Weapon", description="Copy the weapon with the body (Carlotta: cull the hull against the "
                                           "weapon too)", default=True))


def unregister_properties():
    for name in FIELDS:
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)


# ---------------------------------------------------------------------- operators

def _chosen(context):
    from ..states import state_list
    return state_list.chosen(context)


class WW_OT_place_afterimage(bpy.types.Operator):
    """Place the chosen afterimage on the selected character: posed copies at the spawn frames, joined into one object
    that fades over each copy's age. Placing again replaces this character's earlier one of the same type"""

    bl_idname = "ww.place_afterimage"
    bl_label = "Place Afterimage"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if _chosen(context) is None:
            cls.poll_message_set("Select a character")
            return False
        if not getattr(context.scene, TYPE_PROPERTY, ""):
            cls.poll_message_set("No afterimage types")
            return False
        return True

    def execute(self, context):
        from ..core import report
        from ..ui import status
        armature = _chosen(context)
        run_report = report.Report()
        try:
            with status.busy(context, status.character_name(armature), "Placing an afterimage on"):
                settings = settings_from_scene(context.scene, armature, context)
                ghost = place(context.scene, armature, settings, run_report)
        except AfterimageError as failure:
            run_report.print()
            status.record(armature, "Afterimage", "Not placed: %s" % failure, run_report.as_text().splitlines(),
                          problem=True)
            self.report({"ERROR"}, "Afterimage not placed: %s" % failure)
            return {"CANCELLED"}
        run_report.print()
        line = "%s placed%s" % (ghost.name, ", %d warning(s)" % len(run_report) if len(run_report) else "")
        status.record(armature, "Afterimage", line, run_report.as_text().splitlines() if len(run_report) else ())
        self.report({"WARNING"} if len(run_report) else {"INFO"}, line)
        return {"FINISHED"}


class WW_OT_remove_afterimage(bpy.types.Operator):
    """Remove the selected character's afterimage of the chosen type: its object, table object, culling collection
    and material copy"""

    bl_idname = "ww.remove_afterimage"
    bl_label = "Remove Afterimage"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        armature = _chosen(context)
        if armature is None:
            cls.poll_message_set("Select a character")
            return False
        if not placed(armature, getattr(context.scene, TYPE_PROPERTY, "") or None):
            cls.poll_message_set("The selected character has no afterimage of this type")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        armature = _chosen(context)
        count = remove(armature, getattr(context.scene, TYPE_PROPERTY, "") or None)
        self.report({"INFO"}, "%d afterimage datablock(s) removed" % count)
        return {"FINISHED"}


CLASSES = (WW_OT_place_afterimage, WW_OT_remove_afterimage)
