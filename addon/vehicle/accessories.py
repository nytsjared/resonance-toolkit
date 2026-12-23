"""Bike accessories: one item on each of the two accessory parts, any frame.

An accessory is a model of its own (the doll, a cube), imported through the ordinary stages, so its materials,
outlines and light are those of any model. Its armature is then parented to the bike's attach bone with the game's
relative transform, and its idle animation is put on it. The game reads the attach bone and transform from the
accessory's own decoration row (`placement` in the vehicle table); the same transform on every frame, since all frames
share one skeleton. The placement itself (the game's bone frame, the transform) is `importer/attach.py`, shared with
the character accessories.
"""

import bpy

from ..importer import attach
from . import vehicle_import as build, vehicle_table as catalog

OWNER = "ww_vehicle_accessory"            # on an accessory's armature: its accessory part


def accessory_armature(bike, part):
    """The armature of the accessory on `part`, or None."""
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and obj.get(OWNER) == part and obj.parent == bike:
            return obj
    return None


def on_bike(armature):
    """The armatures of every accessory hung on `armature` (none when it is not a bike)."""
    return [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(OWNER) and o.parent == armature]


def objects_of(armature):
    """The accessory's armature and every object it deforms or parents."""
    found = [armature]
    for obj in bpy.data.objects:
        if obj is armature:
            continue
        if obj.parent == armature or any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            found.append(obj)
    return found


def place(bike, accessory, row, report):
    """Parent the accessory's armature to the bike's attach bone with the row's transform. True when placed."""
    placement = row.get("placement") or {}
    transforms = placement.get("transforms") or [{}]
    return attach.on_bone(bike, accessory, placement.get("socket"), transforms[0], catalog.accessory_label(row), report)


def idle(accessory, root, row, report):
    """The accessory's idle animation on its armature. True when one was put on."""
    path = catalog.package_file(root, row.get("idle_anim"), ".ueanim")
    return attach.idle(accessory, path, catalog.accessory_label(row), report)


def remove(bike, part, report):
    """Take the accessory off `part`. True when there was one."""
    accessory = accessory_armature(bike, part)
    bike[build.ACCESSORY + str(part)] = 0
    if accessory is None:
        return False
    from ..core import remove_character
    remove_character.run(accessory, report)
    return True


def set_accessory(bike, part, accessory_id, root, new_context, report, on_stage=None):
    """Put accessory `accessory_id` on `part` (0 = none). `new_context(mesh path)` makes the import's context;
    `on_stage` is `pipeline.run`'s progress callback. Returns (ok, message)."""
    remove(bike, part, report)
    if not accessory_id:
        return True, "Accessory %d removed" % part
    row = catalog.accessory(root, accessory_id)
    if row is None:
        return False, "accessory %s is not in the export's vehicle table" % accessory_id
    if row.get("part") != part:
        return False, "%s goes on accessory part %s" % (catalog.accessory_label(row), row.get("part"))
    mesh = catalog.package_file(root, row.get("mesh"), ".uemodel")
    if mesh is None:
        return False, "%s's mesh is not in the export" % catalog.accessory_label(row)
    from ..core import pipeline
    ctx = new_context(mesh)
    pipeline.run(ctx, verbose=False, on_stage=on_stage)
    for category, message in ctx.report.warnings:
        report.warn(category, message)
    accessory = getattr(ctx, "armature", None)
    if accessory is None:
        return False, "%s imported no armature" % catalog.accessory_label(row)
    accessory[OWNER] = part
    place(bike, accessory, row, report)
    idle(accessory, root, row, report)
    from ..core import modifiers
    modifiers.join_outlines(bike, objects_of(accessory))
    bike[build.ACCESSORY + str(part)] = int(accessory_id)
    return True, "%s attached to %s" % (catalog.accessory_label(row), bike.name)


def toggle(bike, part):
    """Hide or show the accessory on `part` in the viewport and the render together. Returns the new hidden state,
    or None without one."""
    accessory = accessory_armature(bike, part)
    if accessory is None:
        return None
    objects = objects_of(accessory)
    hidden = not any(o.hide_render for o in objects)
    for obj in objects:
        obj.hide_viewport = hidden
        obj.hide_render = hidden
    return hidden
