"""The scene's foliage inputs, one of each per scene, read by every `GN_FoliageWind` (placed foliage effects now,
scene grass later): the wind clock and the characters that push the grass.

* `WW_FoliageScene`: an empty mesh at the identity, hidden from the render, in the collection `WW_Scene`, with the
  modifier `GN_FoliageScene` (the wind direction, speed, phase, UV scale and gain, the foliage quality tier, the
  interactors, the push radius, the player, the wind-field box). Its values are the game's own defaults, written once
  when the object is made; a value changed by hand afterwards stays. `Player` follows the character whose effect
  was placed last.
* `WW_GrassInteractors` (inside `WW_Scene`): one empty `WW_Interactor_<character>` per character, held at the
  armature's root bone by a Copy Location constraint: the feet, where the character touches the ground, which is
  where the push sphere's bowl sits. It carries the character's name, so Remove Character takes it away. Only a scene
  with foliage has them: placing foliage gives every character in the scene one (`scene_object`), and a character
  set up into such a scene gets its own (`add_interactors_if_foliage`); a scene without foliage has none.
"""

import bpy

from ..core import modifiers, multi, naming
from . import row_engine

SCENE_OBJECT = "WW_FoliageScene"
SCENE_GROUP = "GN_FoliageScene"
HOME = "WW_Scene"
INTERACTORS = "WW_GrassInteractors"
PREFIX = "WW_Interactor_"
ROOT_BONE = "Root"
# The game's own scene defaults (map values are not exported).
DEFAULTS = {"Wind Direction": (1.0, 0.0, 0.0), "Wind Speed": -0.1, "Wind Phase": 0.0,
            "Wind UV Scale": (0.0003, 0.0003, 0.0), "Wind Gain": 1.0, "Foliage Quality": 2.0,
            "Interaction Radius": 0.7, "WindFieldSize": (0.0, 0.0, 0.0), "WindFieldData": (0.0, 0.0, 0.0)}
INTERACTORS_INPUT, PLAYER_INPUT = "Interactors", "Player"


def _collection(scene, name, parent):
    found = naming.find(bpy.data.collections, name)
    if found is None:
        found = bpy.data.collections.new(name)
    if parent is None:
        if found.name not in scene.collection.children:
            scene.collection.children.link(found)
    elif found.name not in parent.children:
        parent.children.link(found)
    return found


def home(scene):
    return _collection(scene, HOME, None)


def interactors(scene):
    return _collection(scene, INTERACTORS, home(scene))


def interactor_name(character):
    return PREFIX + character


def interactor_of(armature):
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    return bpy.data.objects.get(interactor_name(character))


def root_bone(armature):
    bones = armature.data.bones if armature is not None and armature.type == "ARMATURE" else ()
    return next((b.name for b in bones if naming.strip_suffix(b.name).lower() == ROOT_BONE.lower()), None)


def add_interactor(scene, armature, report=None):
    """The character's interactor empty, made once, at the armature's root bone. Returns it."""
    if armature is None or armature.type != "ARMATURE":
        return None
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    name = interactor_name(character)
    obj = bpy.data.objects.get(name)
    if obj is None:
        obj = bpy.data.objects.new(name, None)
        obj.empty_display_type = "SPHERE"
        obj.empty_display_size = 0.1
        obj.hide_render = True
    target = interactors(scene)
    if obj.name not in target.objects:
        target.objects.link(obj)
    obj[multi.CHARACTER_PROPERTY] = character
    constraint = next((c for c in obj.constraints if c.type == "COPY_LOCATION"), None) \
        or obj.constraints.new("COPY_LOCATION")
    constraint.target = armature
    bone = root_bone(armature)
    constraint.subtarget = bone or ""
    if bone is None and report is not None:
        report.warn("setup", "%s: %s has no %s bone, so its interactor follows the armature's origin"
                    % (name, armature.name, ROOT_BONE))
    return obj


def add_interactors(ctx):
    """Every character in the scene gets its interactor, the one set up now included. Returns them."""
    scene = ctx.scene
    armatures = [o for o in scene.objects if o.type == "ARMATURE" and o.get(multi.CHARACTER_PROPERTY)]
    own = getattr(ctx, "armature", None)
    if own is not None and own not in armatures:
        armatures.append(own)
    return [o for o in (add_interactor(scene, a, ctx.report) for a in armatures) if o is not None]


def has_foliage(scene):
    """Whether `scene` holds `WW_FoliageScene` (foliage was placed in it)."""
    obj = bpy.data.objects.get(SCENE_OBJECT)
    return obj is not None and scene in obj.users_scene


def add_interactors_if_foliage(ctx):
    """At setup: the characters' interactors when the scene already has foliage, else nothing (no empty pushing grass
    that is not there). Returns them."""
    return add_interactors(ctx) if has_foliage(ctx.scene) else []


def scene_object(ctx):
    """`WW_FoliageScene`, made with `GN_FoliageScene` the first time; None when the compendium lacks the group
    (reported). `Player` is set to the current character's interactor."""
    from .masters import refraction_mp
    scene = ctx.scene
    obj = bpy.data.objects.get(SCENE_OBJECT)
    made = obj is None
    if made:
        group = refraction_mp.groups_named(ctx, (SCENE_GROUP,)).get(SCENE_GROUP)
        if group is None:
            row_engine.code(ctx, "warn", "foliage_scene_missing", "%s is not in the compendium: no %s, so the "
                            "foliage has no wind and no push" % (SCENE_GROUP, SCENE_OBJECT))
            return None
        obj = bpy.data.objects.new(SCENE_OBJECT, bpy.data.meshes.new(SCENE_OBJECT))
        obj.hide_render = True
        modifier = obj.modifiers.new(SCENE_GROUP, "NODES")
        modifier.node_group = group
        ids = modifiers.input_identifiers(group)
        for name, value in dict(DEFAULTS, **{INTERACTORS_INPUT: interactors(scene)}).items():
            if name not in ids or not modifiers.set_input(modifier, ids[name], value):
                row_engine.code(ctx, "warn", "foliage_scene_input", "%s has no input %s" % (SCENE_GROUP, name))
    target = home(scene)
    if obj.name not in target.objects:
        target.objects.link(obj)
    add_interactors(ctx)
    modifier = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
                     and naming.strip_suffix(m.node_group.name) == SCENE_GROUP), None)
    armature = getattr(ctx, "armature", None)
    player = add_interactor(scene, armature, ctx.report) if armature is not None else None
    if modifier is not None and player is not None:
        ids = modifiers.input_identifiers(modifier.node_group)
        if PLAYER_INPUT in ids:
            modifiers.set_input(modifier, ids[PLAYER_INPUT], player)
        obj.update_tag()
    if made:
        row_engine.code(ctx, "note", "foliage_scene", "%s made: %s, Interactors %s, Player %s" % (
            SCENE_OBJECT, ", ".join("%s %s" % kv for kv in DEFAULTS.items()), INTERACTORS,
            player.name if player is not None else "none"))
    return obj
