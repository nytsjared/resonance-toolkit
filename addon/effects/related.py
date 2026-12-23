"""The models a BP or an animation brings in, shaded like a standalone import.

A BP attachment (a weapon, a prop) or a cue / notify's skeletal or static mesh DataAsset (Daniya's staff on Hold01) is
imported by the placer, which fills only effect masters. So each such model also runs its own material stages (the
prop / weapon / character routing of a standalone import) on the objects the placer placed -- a sub-context on its
`.uemodel` (its kind from the path, as an import), the scene and the report shared:

* Its JSONs and textures; stage 5 (the per-material split, the materials, the compendium groups, the outline copies)
  without the placer; stage 6 (values, effects, outline values); the modifiers (outlines, Light Direction). Never the
  scene finishing's `finish.run`: no purge, no collections, and the armature is not marked as an imported model.
* The split parts keep the placer's name with the part after it, its tags and keys (`mesh_split` copies the object).
* A model whose slots all hold a placer effect copy (`ww_mi`) is left alone; a model with no JSON is reported
  when its JSONs are read and keeps its imported materials.
"""

import bpy

from ..core import kinds, pipeline
from ..importer import mesh_split

PARTS_SUFFIX_SEP = "_"
MODEL_TAG = "ww_related_model"          # on placed objects: the model package they came from
CLIENT = "client/"


# ------------------------------------------------------------------------- one copy per model

def package_of(path):
    """`client/content/.../model/x` (lower case, no extension) of a `.uemodel` path or a package
    path, or None. Two copies are the same model when these match."""
    if not path:
        return None
    text = str(path).replace("\\", "/").lower()
    at = text.find(CLIENT)
    if at < 0:
        return None
    text = text[at:]
    return text[:-len(".uemodel")] if text.endswith(".uemodel") else text


def tag_placed(objects, package):
    key = package_of(package)
    for obj in objects:
        if obj is not None and key:
            obj[MODEL_TAG] = key


def regular_armatures(package, keep=()):
    """Armatures of regular imports (Run Setup) of `package`, never one in `keep`."""
    from ..importer import finish
    from . import placer
    key = package_of(package)
    return [o for o in bpy.data.objects if key and o.type == "ARMATURE" and o not in keep
            and not o.get(placer.PLACED) and package_of(o.get(finish.MODEL_PROPERTY)) == key]


def remove_import(armature):
    """A regular import: the armature, everything parented below it, and the materials only it
    used. Returns the names removed."""
    doomed = [armature] + list(armature.children_recursive)
    materials = {s.material for o in doomed for s in getattr(o, "material_slots", ())
                 if s.material is not None}
    names = [o.name for o in doomed]
    for obj in doomed:
        data = obj.data if obj.type == "MESH" else None
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)
    return names


def drop_regular_copies(ctx, package, keep=()):
    """A model the BP or an animation placed is in the scene once: a
    regular import of the same `.uemodel` goes, whichever came first."""
    for armature in regular_armatures(package, keep):
        names = remove_import(armature)
        ctx.report.note("related: %s was in the scene from a regular import too; that copy is "
                        "removed (%s), the placed one kept" % (package_of(package).rsplit("/", 1)[-1],
                                                               ", ".join(names[:6])))


def drop_own_copy(ctx):
    """After Run Setup: when its model is already placed by a BP or an animation, the
    copy this run imported goes and the placed one stays."""
    key = package_of(ctx.model_path)
    if not key or ctx.armature is None:
        return False
    from . import placer
    placed = [o for o in bpy.data.objects if o.get(MODEL_TAG) == key and o.get(placer.PLACED)]
    if not placed:
        return False
    names = remove_import(ctx.armature)
    ctx.armature = ctx.mesh = None
    ctx.parts, ctx.part_objects = {}, []
    ctx.report.warn("setup", "%s is already in the scene, placed by a blueprint or an animation "
                             "(%s); the copy this run imported is removed (%d object(s))"
                    % (key.rsplit("/", 1)[-1], placed[0].name, len(names)))
    return True


def is_effect(meshes):
    """Every slot holds a placer effect copy (a model with any other slot is a model import, its
    effect slots copies made by the model's own fill)."""
    from . import effect_materials
    slots = [slot for mesh in meshes for slot in mesh.material_slots]
    return bool(slots) and all(slot.material is not None and slot.material.get(effect_materials.MI_PROPERTY)
                               for slot in slots)


def mixed(ctx, materials):
    """A placed model whose material instances are not all effect masters the placer fills
    (`materials`: their packages): shaded as a model import, the placer's copies not made."""
    plan = getattr(ctx, "placer", None)
    if plan is None:
        return False
    from . import effect_sources
    found = [mi for mi in materials if mi]
    return any(not effect_sources.filled(getattr(plan.materials.get(mi), "status", None)) for mi in found)


MODEL_FEATURES = ("extra_sections", "outline_slot")     # master row fields only a model import builds


def model_features(ctx, materials):
    """A placed model whose effect masters build parts only a model import makes (`MODEL_FEATURES`: overlays on a
    section's extra material list, an outline shell): shaded as a model import, the placer's copies not made. Used for
    blueprint components, not for effect DataAssets placed per notify (a model import per copy would cost too much)."""
    plan = getattr(ctx, "placer", None)
    if plan is None:
        return False
    from . import row_engine
    for mi in (m for m in materials if m):
        info = plan.materials.get(mi)
        if info is not None and any(row_engine.row_of(getattr(info, "master", None)).get(f) for f in MODEL_FEATURES):
            return True
    return False


def shade(ctx, path, armature, meshes, label, suffix=""):
    """The model at `path`, already placed as `meshes` (+ `armature`): its own shading.
    Returns the meshes afterwards (the split parts). `suffix`: the multi-character `_2` the
    placed names end with, kept last."""
    meshes = [m for m in meshes if m is not None and m.type == "MESH"]
    if not meshes:
        return meshes
    if is_effect(meshes):
        return meshes
    out = []
    for mesh in meshes:
        out += shade_one(ctx, path, armature, mesh, label, suffix)
    return out


INSTANCE_PROPERTY = "ww_instance_of"       # on a character instance's head empties: its armature


def instance_of(ctx, path, armature):
    """A placed model that is another instance of a playable character: a Role model with its own armature, not the
    character the run built."""
    return kinds.kind_of(path) == kinds.ROLE and armature is not None \
        and armature is not getattr(ctx, "armature", None)


def follow_outlines(ctx, sub):
    """The model's outlines shown in the viewport when the character's are: one placed later joins a character whose
    outlines are already on."""
    from ..core import modifiers
    character = getattr(ctx, "armature", None)
    while character is not None and character.parent is not None and character.parent.type == "ARMATURE":
        character = character.parent            # an effect of a placed model: the character that model belongs to
    if character is not None:
        modifiers.join_outlines(character, mesh_split.objects(sub))


def shade_one(ctx, path, armature, mesh, label, suffix=""):
    sub = pipeline.new_context(path, ctx.shader_blend, report=ctx.report,
                               compendium_blend=getattr(ctx, "compendium_blend", None))
    if getattr(ctx, "export_root", None) is not None:
        sub.export_root = ctx.export_root if sub.export_root is None else sub.export_root
    sub.scene = ctx.scene
    sub.related = True                  # stage 5 leaves the placer out
    sub.import_related = False
    # The character's material buffs: this model builds its state materials for them.
    sub.buff_states = list(getattr(getattr(ctx, "placer", None), "buff_states", None) or [])
    sub.armature, sub.mesh = armature, mesh
    # The blueprint that placed it: its material overrides are read with the model's slots.
    from ..importer import bp_overrides
    placed_by = str(mesh.get(bp_overrides.TAG) or "")
    sub.blueprint_component = tuple(placed_by.split("|", 1)) if "|" in placed_by else None
    # The second character's copy of a model is `<name>_2` too (Zanni_2's sunnies), so its
    # materials do not come in as `.001`.
    sub.character = (kinds.character_name(path) or mesh.name) + (suffix or "")
    instance = instance_of(ctx, path, armature)
    if instance:
        # A second instance of a playable character (a notify's own-model copy): its own head
        # set, keyed by the copy, so its face does not read the main character's head.
        sub.head_character = "%s %s" % (sub.character, label)
    original = mesh.name
    imported = {s.material for s in mesh.material_slots if s.material is not None}
    ctx.report.note("related: %s -- %s shading from %s" % (label, kinds.kind_of(path), path.name))
    pipeline.stage_3(sub, verbose=False)
    if not sub.json:
        return [mesh]
    pipeline.stage_4(sub, verbose=False)
    pipeline.stage_5(sub, verbose=False)
    pipeline.stage_6(sub, verbose=False)
    from ..core import modifiers
    from . import model_effects
    modifiers.run(sub)
    model_effects.strip_modifiers(sub)
    follow_outlines(ctx, sub)
    if instance:
        home = mesh.users_collection[0] if mesh.users_collection else None
        for obj in (getattr(sub, "head_objects", None) or {}).values():
            if home is not None and home not in obj.users_collection:
                for collection in list(obj.users_collection):
                    collection.objects.unlink(obj)
                home.objects.link(obj)
            obj[INSTANCE_PROPERTY] = armature
    # The model's own imported materials, replaced by its copies: removed once nothing uses them
    # (the placer runs after the scene finishing's purge, so they would stay in the file).
    for material in imported:
        if material.users == 0:
            bpy.data.materials.remove(material)
    parts = {}
    for material_name, obj in (getattr(sub, "parts", None) or {}).items():
        if obj not in parts.values():   # a controller's MI shares its part's object
            parts[material_name] = obj
    stem = original[:-len(suffix)] if suffix and original.endswith(suffix) else original
    if len(parts) > 1:
        for material_name, obj in parts.items():
            obj.name = stem + PARTS_SUFFIX_SEP + mesh_split.part_name(material_name) + suffix
    for obj in parts.values() if len(parts) == 1 else ():
        obj.name = original
    return list(parts.values()) or [mesh]
