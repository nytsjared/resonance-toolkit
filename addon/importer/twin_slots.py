"""Twin slots: a section whose MI shares its name with another MI of the same import wears a material of its own.

Suhsin `MB1TianyanhuanxinMd00311`: slot `MI_Hair01` holds `Model\\MI_..Hair` (`Hair_D_1`), slot `MI_Hair02` (the top of
the hair) and the `_Hair02` mesh hold `Model\\MB1TianyanhuanxinMd00311_Hair02\\MI_..Hair` (the plain `Hair_D`, Spark,
SDF, its `_FX` maps), which the game draws as two materials. UEFormat names a Blender material by the MI's name only and
reuses one of that name, so both slots came in on one material. Here each twin section (`json_read.twin_packages`)
takes the material `<MI>@<folder>` (`MI_..Hair@Hair02`), which `ModelMaterials.aliases` reads back to its own JSON.

The section's slot is `face_shadow.section_slot` (`LODMaterialMap`, else the section's `MaterialIndex`); UEFormat makes
one Blender slot per section, in section order. A section whose material is not that slot's MI (a blueprint override
put another) is left alone.
"""

from pathlib import Path

import bpy

from ..core import json_read, naming


def model_paths(ctx):
    """The import's models, the base first."""
    if getattr(ctx, "part_paths", None):
        return [p for p in ctx.part_paths if p]
    paths = [getattr(ctx, "model_path", None), getattr(ctx, "second_model", None)]
    paths += list(getattr(ctx, "npc_parts", None) or [])
    return [p for p in paths if p]


def apply(ctx, model_path, new_objects, blueprint=None):
    """Put each twin section on its own material, for the meshes one import added. Returns [(slot name, twin)]."""
    from ..shading import face_shadow
    from . import bp_overrides
    export_root = getattr(ctx, "export_root", None)
    paths = model_paths(ctx) or [model_path]
    twins = json_read.twin_packages(paths, export_root, blueprint)
    if not twins:
        return []
    entry = face_shadow.mesh_entry(model_path)
    if entry is None:
        return []
    slots = json_read.material_slots(entry)
    is_base = Path(str(model_path)).resolve() == Path(str(paths[0])).resolve()
    references = bp_overrides.overridden_slots(model_path, export_root, blueprint if is_base else None)
    done = []
    for obj in [o for o in new_objects if o.type == "MESH"]:
        for section, material in enumerate(obj.data.materials):
            index = face_shadow.section_slot(entry, slots, section)
            if material is None or not isinstance(index, int) or not 0 <= index < len(references):
                continue
            slot_name, reference = references[index]
            if not isinstance(reference, dict) or not reference.get("ObjectPath"):
                continue
            cleaned = json_read.clean_texture_path(reference["ObjectPath"])
            twin = twins.get(cleaned.lower())
            if twin is None or not naming.same_asset(material.name, cleaned.rsplit("/", 1)[-1]):
                continue
            obj.data.materials[section] = bpy.data.materials.get(twin) or bpy.data.materials.new(twin)
            done.append((slot_name, twin))
    if done:
        ctx.report.note("material: %s: same-named MI of another folder on its own material: %s" % (
            Path(str(model_path)).name, ", ".join("%s <- %s" % pair for pair in done)))
    return done
