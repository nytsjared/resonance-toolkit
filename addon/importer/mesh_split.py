"""One object per material, at the start of material setup.

The imported mesh is split by material before the copies are assigned: every material its faces
use gets an object of its own, `<Char>_<Part>` (the English name, `ctx.character`; the part
`routing.part_of`). Separate objects render faster than one mesh with many materials. It is also
what the outline needs -- `GN_Outlines` takes one main material per modifier, so each outlined part
is its own object with its own modifier, last in its stack.

Each part is a copy of the imported object (parent, Armature modifier, vertex groups, the
attributes `UV0`-`UV3` and `COL0` come with it; the last part is the imported object itself) with
the other materials' faces deleted and their slots removed -- bmesh only. No vertices are merged.
Shape keys that move nothing on a part are dropped from it, so the face panel drives the parts the
face keys reach and not every piece of clothing.

The parts other stages need on their own -- the bangs, Zanni's fire hair and the distortion
shells -- are simply their material's object (`object_for`).
"""

import bpy
import numpy

from ..core import naming
from ..shading import routing

MI_PREFIX = "MI_"
BASIS = 1e-6         # a key closer to the basis than this everywhere moves nothing


def part_name(source):
    """`Up` from `MI_R2T1LuhesiMd10011Up`; the name without `MI_` when no part is known."""
    part = routing.part_of(source)
    if part:
        return part
    stem = naming.strip_suffix(source)
    return stem[len(MI_PREFIX):] if stem.startswith(MI_PREFIX) else stem


def used_materials(obj):
    """[(material, [slot indices])] in slot order, for the materials some face uses."""
    used_slots = set()
    for polygon in obj.data.polygons:
        used_slots.add(polygon.material_index)
    found = {}
    for index, slot in enumerate(obj.material_slots):
        if slot.material is None or index not in used_slots:
            continue
        found.setdefault(slot.material.name, (slot.material, []))[1].append(index)
    return list(found.values())


def drop_still_keys(obj):
    """Remove the shape keys that move no vertex of this part; all of them when only the
    basis would be left. Returns how many were removed."""
    keys = obj.data.shape_keys
    if keys is None or len(keys.key_blocks) < 2:
        return 0
    count = len(obj.data.vertices)
    basis = numpy.empty(count * 3, dtype=numpy.float32)
    keys.key_blocks[0].data.foreach_get("co", basis)
    still = []
    for block in keys.key_blocks[1:]:
        co = numpy.empty(count * 3, dtype=numpy.float32)
        block.data.foreach_get("co", co)
        if count == 0 or float(numpy.abs(co - basis).max()) < BASIS:
            still.append(block)
    if len(still) == len(keys.key_blocks) - 1:
        obj.shape_key_clear()
        return len(still)
    for block in still:
        obj.shape_key_remove(block)
    return len(still)


def run(ctx):
    """Split `ctx.mesh` by material. Fills `ctx.parts` {imported material name: object} and
    `ctx.part_objects`; `ctx.mesh` becomes the first part object. Returns the objects."""
    from . import finish
    source = ctx.mesh
    ctx.parts, ctx.part_objects = {}, []
    if source is None:
        return []
    groups = used_materials(source)
    if not groups:
        ctx.report.warn("setup", "%s has no faces with a material, so nothing was split"
                                 % source.name)
        return []
    for position, (material, slots) in enumerate(groups):
        if position == len(groups) - 1:
            obj = source                    # the last part keeps the imported object
        else:
            obj = source.copy()
            obj.data = source.data.copy()
            for collection in source.users_collection:
                collection.objects.link(obj)
        keep = set(slots)
        finish.keep_index_faces(obj.data, keep)
        finish.keep_slots(obj, lambda m, wanted=material: m == wanted)
        name = "%s_%s" % (ctx.character, part_name(material.name))
        obj.name = obj.data.name = name
        dropped = drop_still_keys(obj)
        if dropped and obj.data.shape_keys is not None:
            ctx.report.note("setup: %s keeps %d shape key(s) of its own, %d that move nothing "
                            "on it dropped" % (obj.name, len(obj.data.shape_keys.key_blocks),
                                               dropped))
        ctx.parts[naming.strip_suffix(material.name)] = obj
        ctx.part_objects.append(obj)
    by_import_part(ctx)
    ctx.mesh = ctx.part_objects[0]
    ctx.report.note("setup: %s split into %d object(s), one per material: %s"
                    % (ctx.character, len(ctx.part_objects),
                       ", ".join(o.name for o in ctx.part_objects)))
    return ctx.part_objects


def part_numbers(obj):
    """The import part number of each face of `obj` (`model_import.PART_ATTRIBUTE`), or None without them."""
    from .model_import import PART_ATTRIBUTE
    found = obj.data.attributes.get(PART_ATTRIBUTE)
    if found is None or found.domain != "FACE":
        return None
    values = numpy.zeros(len(obj.data.polygons), dtype=numpy.int32)
    found.data.foreach_get("value", values)
    return values


def keep_part_faces(mesh_data, number):
    """Keep only the faces of import part `number`. bmesh only."""
    import bmesh
    from .model_import import PART_ATTRIBUTE
    bm = bmesh.new()
    bm.from_mesh(mesh_data)
    layer = bm.faces.layers.int.get(PART_ATTRIBUTE)
    doomed = [f for f in bm.faces if layer is not None and f[layer] != number]
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
    bm.to_mesh(mesh_data)
    bm.free()
    mesh_data.update()


def by_import_part(ctx):
    """A material object that holds faces of two imported parts (Kernel Puppet: Joy's `Weapon01` on the body's MI)
    as one object per part: the lowest part keeps the object, each other one is a copy `<Char>_<part label>`
    (`<object>_<label>` when that name is taken) on the same armature. The part numbers are removed after."""
    from .model_import import PART_ATTRIBUTE
    labels = getattr(ctx, "import_part_labels", None) or {}
    result = []
    for obj in ctx.part_objects:
        result.append(obj)
        values = part_numbers(obj)
        found = sorted(set(values.tolist())) if values is not None and len(values) else []
        for number in found[1:]:
            piece = obj.copy()
            piece.data = obj.data.copy()
            for collection in obj.users_collection:
                collection.objects.link(piece)
            keep_part_faces(piece.data, number)
            label = labels.get(number) or str(number)
            name = "%s_%s" % (ctx.character, label)
            if name in bpy.data.objects:
                name = "%s_%s" % (obj.name, label)
            piece.name = piece.data.name = name
            drop_still_keys(piece)
            result.append(piece)
            ctx.report.note("setup: %s's faces of %s are an object of their own, %s" % (obj.name, label, piece.name))
        if len(found) > 1:
            keep_part_faces(obj.data, found[0])
    for obj in result:
        found = obj.data.attributes.get(PART_ATTRIBUTE)
        if found is not None:
            obj.data.attributes.remove(found)
    ctx.part_objects = result


def object_for(ctx, name):
    """The part object that shows the material `name` (an imported material name, or the
    source name of a material copy), or None."""
    parts = getattr(ctx, "parts", None) or {}
    found = parts.get(naming.strip_suffix(name))
    if found is not None:
        return found
    material = (getattr(ctx, "materials", None) or {}).get(name)
    for obj in getattr(ctx, "part_objects", None) or ():
        if material is not None and any(s.material == material for s in obj.material_slots):
            return obj
    return None


def objects(ctx):
    """Every part object, in slot order (the imported mesh alone before the split)."""
    found = list(getattr(ctx, "part_objects", None) or ())
    return found or ([ctx.mesh] if ctx.mesh is not None else [])
