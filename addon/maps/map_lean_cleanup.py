"""Lean copies left in files made by earlier versions of the add-on.

Earlier versions could give the map's objects lean render copies of the scene materials, keeping the originals with
a fake user. A file saved then still has them: the originals go back in every slot and the copies are removed at the
next import or chunk removal, or with the Restore Materials operator.
"""

import bpy

SOURCE_PROP = "ww_source_material"      # on a lean copy: the name of its original


def lean_copies():
    """The lean copies in the file: {lean material: its original}."""
    found = {}
    for mat in bpy.data.materials:
        source = mat.get(SOURCE_PROP)
        if source:
            original = bpy.data.materials.get(source)
            if original is not None:
                found[mat] = original
    return found


def original(material):
    """The material a slot really stands for: the original of a lean copy, else the material itself."""
    source = material.get(SOURCE_PROP) if material is not None else None
    return bpy.data.materials.get(source, material) if source else material


def restore_scene():
    """The originals back in every slot and the lean copies removed. Returns how many copies were removed."""
    leans = lean_copies()
    if not leans:
        return 0
    for obj in bpy.data.objects:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material in leans:
                slot.material = leans[slot.material]
    bpy.data.batch_remove(list(leans))
    return len(leans)
