"""Which character a panel tool acts on, worked out from the selection."""


import bpy

from ..rig import skeleton
from ..states import state_switch


def character_armature(context):
    """The armature of the character the active object belongs to, or the one imported."""
    obj = context.active_object
    if obj is not None and obj.type == "ARMATURE":
        return obj
    if obj is not None and obj.type == "MESH":
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object is not None:
                return modifier.object
        if obj.parent is not None and obj.parent.type == "ARMATURE":
            return obj.parent
    found = skeleton.chosen()
    return found[0] if len(found) == 1 else None


def chosen_character():
    """The one imported armature a character tool acts on, or None."""
    found = skeleton.chosen()
    return found[0] if len(found) == 1 else None


def chosen_animated():
    """The imported armature the animation tools act on, of any kind -- a character, monster,
    weapon or NPC (monsters and weapons have clips and clip effects too): the one the selection
    belongs to, else the character tools' choice, else the only one in the file."""
    active = getattr(bpy.context, "active_object", None)
    picked = skeleton.imported_of(active) or state_switch.armature_of(active)
    if picked is not None:
        return picked
    character = chosen_character()
    if character is not None:
        return character
    from ..importer import finish
    imported = [o for o in bpy.data.objects if o.type == "ARMATURE" and finish.MODEL_PROPERTY in o]
    return imported[0] if len(imported) == 1 else None
