"""Import Vehicle: one bike frame through the ordinary import, then the wrap parts on objects of their own.

The frame mesh runs the same stages as any model (UEFormat import, one object per material, the motor and glass
materials, outlines, light vectors). In the game three slots of every frame with wrap parts -- the left side, the
right side and the body -- wear the same material until a wrap replaces one, so the ordinary split puts them on one
object. Here each becomes its own object, `<bike>_AL`, `<bike>_AR`, `<bike>_B`, with its own copy of the material and
its own outline modifier, so a wrap on one side leaves the other alone.

Everything the panel needs is kept on the bike's armature: the frame id, the stock material of each wrap part (what
Reset puts back), the wrap on each part (0 = stock) and the accessory on each accessory part.
"""

import json
from pathlib import Path

import bpy

from ..core import json_read, naming
from . import vehicle_table as catalog

FRAME = "ww_vehicle_frame"            # on the armature: the frame id
STOCK = "ww_vehicle_stock"            # on the armature: {part: stock material package}, as JSON
WRAP = "ww_wrap_"                     # on the armature, + part: the wrap id, 0 = stock
ACCESSORY = "ww_accessory_"           # on the armature, + accessory part: the accessory id, 0 = none
PART = "ww_vehicle_part"              # on a wrap part's object: AL, AR or B
WRAP_SLOTS = {"MI_Motorcycle_AL": "AL", "MI_Motorcycle_AR": "AR", "MI_Motorcycle_B": "B"}


def slot_materials(mesh_path):
    """[(slot name, material package)] from the mesh JSON's material list, in slot order."""
    data = json_read.load(Path(mesh_path).with_suffix(".json"))
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "SkeletalMaterials" in node:
                for entry in node["SkeletalMaterials"] or []:
                    material = (entry or {}).get("Material") or {}
                    package = str(material.get("ObjectPath") or "").rsplit(".", 1)[0]
                    found.append((entry.get("MaterialSlotName") or "", package))
                return True
            return any(walk(v) for v in node.values())
        if isinstance(node, list):
            return any(walk(v) for v in node)
        return False

    walk(data)
    return found


def is_bike(obj):
    return obj is not None and obj.type == "ARMATURE" and FRAME in obj


def bike_of(obj):
    """The bike armature an object belongs to (the armature itself, a part, an accessory), or None."""
    seen = 0
    while obj is not None and seen < 8:
        if is_bike(obj):
            return obj
        if obj.type == "MESH":
            for modifier in obj.modifiers:
                if modifier.type == "ARMATURE" and is_bike(modifier.object):
                    return modifier.object
        obj = obj.parent
        seen += 1
    return None


def bikes(scene):
    return [o for o in scene.objects if is_bike(o)]


def part_objects(armature):
    """{part: object} of a bike's wrap parts."""
    found = {}
    for obj in bpy.data.objects:
        part = obj.get(PART)
        if part and bike_of(obj) == armature:
            found[part] = obj
    return found


def stock(armature):
    try:
        return json.loads(armature.get(STOCK) or "{}")
    except ValueError:
        return {}


def wrap_parts(slots):
    """{part: material package} for the frame's wrap slots."""
    return {WRAP_SLOTS[slot]: package for slot, package in slots if slot in WRAP_SLOTS}


# ---------------------------------------------------------------------- the wrap parts

def outline_main(obj, material):
    """Point the object's outline modifier at its own material."""
    from ..core import modifiers
    from ..shading import outlines
    for modifier in obj.modifiers:
        if modifier.type == "NODES" and modifier.node_group is not None \
                and naming.strip_suffix(modifier.node_group.name) == outlines.GN_GROUP:
            ids = outlines.by_name(modifier.node_group)
            if "Main Material" in ids:
                modifiers.set_input(modifier, ids["Main Material"], material)


def split_wrap_parts(ctx, slots):
    """Each wrap slot on an object of its own with its own material copy. Returns {part: object}."""
    from ..importer import finish, mesh_split
    made = {}
    by_object = {}
    names = [naming.strip_suffix(Path(p).name) for _s, p in slots]
    for index, (slot, _package) in enumerate(slots):
        part = WRAP_SLOTS.get(slot)
        if part is None:
            continue
        name = names[index]
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            ctx.report.warn("setup", "the %s slot's object was not found, so its wraps cannot be picked" % slot)
            continue
        # The slot's place among the slots that wear the same material: the object keeps them in that order.
        local = sum(1 for other in names[:index] if other == name)
        by_object.setdefault(obj, []).append((local, part))
    for obj, entries in by_object.items():
        total = len(obj.material_slots)
        source_material = obj.material_slots[0].material if total else None
        whole = len(entries) == total           # every slot of the object is a wrap part: it becomes the last
        for position, (local, part) in enumerate(entries):
            piece = obj if whole and position == len(entries) - 1 else obj.copy()
            if piece is not obj:
                piece.data = obj.data.copy()
                for collection in obj.users_collection:
                    collection.objects.link(piece)
            finish.keep_index_faces(piece.data, {local})
            for index in reversed(range(len(piece.data.materials))):
                if index != local:
                    piece.data.materials.pop(index=index)
            material = source_material.copy() if source_material is not None else None
            if material is not None:
                material.name = "WW_Motor_%s_%s" % (part, ctx.character)
                piece.data.materials[0] = material
                outline_main(piece, material)
            piece.name = piece.data.name = "%s_%s" % (ctx.character, part)
            piece[PART] = part
            made[part] = piece
        if not whole:
            taken = {local for local, _p in entries}
            finish.keep_index_faces(obj.data, set(range(total)) - taken)
            for index in sorted(taken, reverse=True):
                obj.data.materials.pop(index=index)
    if made:
        ctx.report.note("setup: wrap parts on objects of their own: %s"
                        % ", ".join(o.name for o in made.values()))
    return made


# ---------------------------------------------------------------------- import

def import_vehicle(ctx, frame_row, slots=None, on_stage=None):
    """Run the stages on a frame's mesh (`ctx` from `pipeline.new_context` on that mesh), then the wrap parts and
    the records. Returns the bike armature, or None. `on_stage`: `pipeline.run`'s progress callback."""
    from ..core import pipeline
    pipeline.run(ctx, verbose=False, on_stage=on_stage)
    armature = getattr(ctx, "armature", None)
    if armature is None:
        ctx.report.warn("setup", "the frame imported no armature, so it cannot take wraps or accessories")
        return None
    slots = slots if slots is not None else slot_materials(ctx.model_path)
    armature[FRAME] = int(frame_row.get("id") or 0)
    armature[STOCK] = json.dumps(wrap_parts(slots))
    for part in catalog.PARTS:
        armature[WRAP + part] = 0
    for part in catalog.ACCESSORY_PARTS:
        armature[ACCESSORY + str(part)] = 0
    split_wrap_parts(ctx, slots)
    from . import frame_glow                # the blueprint's glow systems, on whenever the frame is shown
    frame_glow.place(armature, ctx.export_root, ctx.shader_blend, ctx.compendium_blend, ctx.report)
    return armature
