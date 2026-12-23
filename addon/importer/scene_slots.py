"""Scene slots: a mesh section on `MI_Scene<X>` wears the material of its partner slot `MI_<X>`.

Some monsters keep all of a part's geometry on a slot named `MI_Scene<X>` whose material is `MI_Empty`, and give the
real material to a slot `MI_<X>` that no section uses (the Pickets' and Kernel Puppet's `MI_SceneBody` / `MI_Body`,
Forbidden Bastion's `MI_SceneShieldL` / `MI_ShieldL`). As exported, the part draws nothing. The game puts a material
on the Scene slot at runtime: its look in combat is the partner slot's material, and a `ReplaceBaseMaterials`
controller swaps in a scene material (a stone disguise) instead. A static import shows the combat look, so the
section's slot takes the partner's material before the materials are read. The scene material is not built.

UEFormat makes one Blender slot per mesh section, named after the section's material, and it does not keep the slot
names. A section's slot is found in the model JSON by index when the imported slots match the JSON's materials index
by index; otherwise the `MI_Empty` slots are paired in order, and only when there are as many on both sides.
"""

import re
from pathlib import Path

import bpy

from ..core import naming

SCENE_PREFIX = "MI_Scene"
MAIN_PREFIX = "MI_"
EMPTY_MATERIAL = "MI_Empty"
OBJECT_NAME = re.compile(r"'(?P<name>[^']+)'\s*$")


def json_slots(model_path, export_root=None, blueprint=None):
    """[(slot name, material leaf)] from the model's own JSON, in slot order, with the blueprint's material overrides
    in place (`bp_overrides`); [] without one."""
    from . import bp_overrides
    found = []
    for name, reference in bp_overrides.overridden_slots(model_path, export_root, blueprint):
        reference = reference or {}
        match = OBJECT_NAME.search(str(reference.get("ObjectName") or ""))
        leaf = match.group("name") if match else str(reference.get("ObjectPath") or "").rsplit("/", 1)[-1]
        found.append((name, leaf.split(".")[0]))
    return found


def partners(slots):
    """{index of an `MI_Scene<X>` slot on `MI_Empty`: the material of slot `MI_<X>`} for the pairs that exist."""
    by_name = {name: material for name, material in slots}
    found = {}
    for index, (name, material) in enumerate(slots):
        if not name.startswith(SCENE_PREFIX) or not naming.same_asset(material, EMPTY_MATERIAL):
            continue
        partner = by_name.get(MAIN_PREFIX + name[len(SCENE_PREFIX):])
        if partner and not naming.same_asset(partner, EMPTY_MATERIAL):
            found[index] = partner
    return found


def section_slots(mesh, slots):
    """{Blender slot index: model JSON slot index} for the mesh's `MI_Empty` slots, or {} when they cannot be told
    apart."""
    names = [naming.strip_suffix(m.name) if m else "" for m in mesh.materials]
    if len(names) <= len(slots) and all(naming.same_asset(n, slots[i][1]) for i, n in enumerate(names)):
        return {i: i for i, n in enumerate(names) if naming.same_asset(n, EMPTY_MATERIAL)}
    blender = [i for i, n in enumerate(names) if naming.same_asset(n, EMPTY_MATERIAL)]
    exported = [i for i, (_name, m) in enumerate(slots) if naming.same_asset(m, EMPTY_MATERIAL)]
    return dict(zip(blender, exported)) if len(blender) == len(exported) else {}


def apply(ctx, model_path, new_objects, blueprint=None):
    """Put each Scene section's partner material on its slot, for the meshes one import added. Returns
    [(Scene slot name, partner material)]. A Scene slot the blueprint overrides is no longer `MI_Empty` and keeps
    the override."""
    slots = json_slots(model_path, getattr(ctx, "export_root", None), blueprint)
    pairs = partners(slots)
    if not pairs:
        return []
    done = []
    for obj in [o for o in new_objects if o.type == "MESH"]:
        mapping = section_slots(obj.data, slots)
        if not mapping:
            ctx.report.warn("material", "%s: the Scene slots (%s) could not be matched to the imported sections, "
                                        "so they keep MI_Empty" % (Path(model_path).name,
                                                                   ", ".join(slots[i][0] for i in pairs)))
            continue
        for blender_index, json_index in mapping.items():
            partner = pairs.get(json_index)
            if partner is None:
                continue
            material = bpy.data.materials.get(partner) or bpy.data.materials.new(partner)
            obj.data.materials[blender_index] = material
            done.append((slots[json_index][0], partner))
    if done:
        ctx.report.note("material: %s: the Scene slot(s) wear their partner's material, the combat look (%s); "
                        "the scene look a material controller swaps in is not built"
                        % (Path(model_path).name, ", ".join("%s <- %s" % pair for pair in done)))
    return done
