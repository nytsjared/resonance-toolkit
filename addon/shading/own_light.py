"""Own: Light. A character lit by a light direction of its own instead of the scene's shared `Light Direction`.

The toon shaders do not read Blender lights: their light comes from the `Light Direction` empty, through the object
input of every `GN_LightVectors` modifier (and of the effect masters that read a light the same way). On, the
character gets `Light Direction <Char>`, a copy of the shared empty at its current rotation, and every modifier of
the character that read the shared empty reads the copy: its body, parts and outlines, its weapon and attachments,
and the effects and blocks placed on it. Off, they read the shared one again and the copy goes.

Objects placed later take the character's light through `light_for`; `refresh` catches any that still read the
shared one.
"""

import bpy

from ..core import modifiers, multi, naming

PROPERTY = "ww_own_light"           # on the armature: its own light empty
OBJECT_SOCKET = "NodeSocketObject"


def shared(scene):
    return multi.light_direction(scene)


def own(armature):
    """The character's own light empty, or None."""
    if armature is None:
        return None
    obj = armature.get(PROPERTY)
    if not isinstance(obj, bpy.types.Object):
        return None
    try:
        name = obj.name
    except ReferenceError:
        return None
    return obj if name in bpy.data.objects else None


def light_for(scene, armature=None):
    """The light a character's modifiers read: its own when it has one, else the scene's."""
    return own(armature) or shared(scene)


def character_objects(armature):
    """The character's objects: those parented under its armature at any depth, and those that name it as owner
    (a draw-order combiner has no parent)."""
    from ..states import state_list
    return [o for o in bpy.data.objects if o is not armature and state_list.owned(armature, o)]


def retarget(armature, old, new):
    """Every object input of the character's geometry-node modifiers that reads `old` reads `new`. Returns the
    count."""
    if old is None or new is None or old == new:
        return 0
    done = 0
    for obj in character_objects(armature):
        for modifier in getattr(obj, "modifiers", ()):
            if modifier.type != "NODES" or modifier.node_group is None:
                continue
            for item in modifier.node_group.interface.items_tree:
                if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" \
                        or getattr(item, "socket_type", "") != OBJECT_SOCKET:
                    continue
                if modifiers.get_input(modifier, item.identifier) == old:
                    modifiers.set_input(modifier, item.identifier, new)
                    done += 1
        if done:
            obj.update_tag()
    return done


def own_name(armature):
    return "%s %s" % (multi.LIGHT_DIRECTION, multi.character_of(armature) or naming.strip_suffix(armature.name))


def set_own(armature, on, scene):
    """Own light on: a copy of the shared empty for the character, read by all of its modifiers. Off: back to the
    shared one, the copy removed. Returns a line for the status bar."""
    common = shared(scene)
    mine = own(armature)
    if on:
        if mine is not None:
            return "%s already has its own light" % own_name(armature)
        if common is None:
            return "the scene has no %s to copy" % multi.LIGHT_DIRECTION
        mine = common.copy()
        mine.name = own_name(armature)
        for collection in common.users_collection:
            collection.objects.link(mine)
        armature[PROPERTY] = mine
        count = retarget(armature, common, mine)
        return "%s: %d input(s) now read %s" % (naming.strip_suffix(armature.name), count, mine.name)
    if mine is None:
        return "no light of its own"
    count = retarget(armature, mine, common) if common is not None else 0
    del armature[PROPERTY]
    bpy.data.objects.remove(mine)
    return "%d input(s) read the scene's %s again" % (count, multi.LIGHT_DIRECTION)


def refresh(armature, scene=None):
    """After objects were placed on the character: those still reading the shared light read its own."""
    mine = own(armature)
    if mine is None:
        return 0
    return retarget(armature, shared(scene or bpy.context.scene), mine)
