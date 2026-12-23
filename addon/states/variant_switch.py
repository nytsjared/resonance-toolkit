"""Variant: show another blueprint's look on an imported model (the list is `importer.variants`).

The model is built again beside itself with the variant blueprint drawing the body (its material overrides) and its
attachments placed (its own weapon), as Refresh Materials builds a model again:

1. the shown state is taken off (Nightmare Mode, the State list's look and buffs, lights, mipmaps);
2. a temporary model is set up from the recorded model files with the variant blueprint;
3. its body materials replace the model's slot by slot and keep the model's names; hand edits are not carried, since
   the variant brings its own values (the report counts the ones dropped);
4. each blueprint attachment of the temporary model takes the place of the model's own of that component: the old
   one is removed, the new one is parented where the old one was (the same bone, the same offset), moved into its
   collection and given its name;
5. the temporary model is removed and the shown state goes back on.

The fourth step runs only with the scene's "Import Blueprint Meshes" on, as an import places attachments only then: off, the
pick changes the body alone and the model's attachments stay as they are (none, for a model imported with it off), so
Default comes back to the import exactly.

The default entry builds the model with the blueprint Run Setup picks, as imported. Nothing aborts: a model that cannot
be built again keeps its look, with the reason in the report.
"""

import bpy

from ..core import multi, naming
from ..core import report as report_module

TAG_COMPONENT = "ww_component"
TAG_CUE = "ww_cue"


def attachment_groups(body):
    """{component, lower case: [objects]} for the blueprint attachments the placer put on `body`: each top object
    parented to the body (a carrier armature, a mesh on a bone, a mesh bound to the body) with everything below it."""
    from ..effects import placer
    found = {}
    for top in [o for o in body.children if o.get(placer.PLACED) and not o.get(TAG_CUE)]:
        group = [top] + list(top.children_recursive)
        component = next((o.get(TAG_COMPONENT) for o in group if o.get(TAG_COMPONENT)), None)
        if component and not any(o.get(TAG_CUE) for o in group):
            found.setdefault(str(component).lower(), []).extend(group)
    return found


def suffix_of(character):
    found = multi.SUFFIX.match(character or "")
    return "_" + found.group("n") if found else ""


def rename(name, old_suffix, new_suffix):
    stem = naming.strip_suffix(name)
    if new_suffix and stem.endswith(new_suffix):
        stem = stem[:-len(new_suffix)]
    return stem + old_suffix


def retarget(obj, old_body, new_body):
    """Everything on `obj` that points at the temporary body points at the model's body instead."""
    for modifier in obj.modifiers:
        if getattr(modifier, "object", None) == new_body:
            modifier.object = old_body
    for constraint in obj.constraints:
        if getattr(constraint, "target", None) == new_body:
            constraint.target = old_body
    if obj.get(multi.CHARACTER_PROPERTY):
        obj[multi.CHARACTER_PROPERTY] = old_body.get(multi.CHARACTER_PROPERTY, obj[multi.CHARACTER_PROPERTY])


def remove(objects):
    from ..effects import placer
    for obj in sorted(objects, key=lambda o: o.type == "ARMATURE"):      # meshes before their armatures
        if obj.name not in bpy.data.objects:
            continue
        if obj.type == "MESH":
            placer.remove_placed(obj)
        else:
            bpy.data.objects.remove(obj, do_unlink=True)


def move_attachments(armature, ctx, character, report):
    """The temporary model's attachments in place of the model's own, component by component. Returns lines."""
    old_groups, new_groups = attachment_groups(armature), attachment_groups(ctx.armature)
    old_suffix, new_suffix = suffix_of(character), suffix_of(ctx.character)
    temporary = ctx.character
    lines = []
    home = next((g[0].users_collection[0] for g in old_groups.values() if g and g[0].users_collection), None)
    for component, new in new_groups.items():
        old = old_groups.get(component, [])
        collections = list(old[0].users_collection) if old and old[0].users_collection else \
            ([home] if home is not None else [])
        names = {o.name: o for o in old}
        remove(old)
        for obj in new:
            for collection in list(obj.users_collection):
                collection.objects.unlink(obj)
            for collection in collections:
                collection.objects.link(obj)
            retarget(obj, armature, ctx.armature)
            wanted = rename(obj.name, old_suffix, new_suffix)
            if wanted not in bpy.data.objects:
                obj.name = wanted
            for slot in getattr(obj, "material_slots", ()):
                material = slot.material
                if material is not None and temporary in material.name:
                    wanted = material.name.replace(temporary, character, 1)
                    if wanted not in bpy.data.materials:
                        material.name = wanted
        top = new[0]
        parent_type, parent_bone = top.parent_type, top.parent_bone
        inverse, basis = top.matrix_parent_inverse.copy(), top.matrix_basis.copy()
        top.parent = armature
        top.parent_type = parent_type
        if parent_type == "BONE":
            top.parent_bone = parent_bone
        top.matrix_parent_inverse = inverse
        top.matrix_basis = basis
        meshes = sorted({naming.strip_suffix(o.get("ww_mesh") or "").rsplit("/", 1)[-1] for o in new
                         if o.get("ww_mesh")})
        lines.append("%s: %s%s" % (top.get(TAG_COMPONENT) or component, ", ".join(meshes) or top.name,
                                   "" if names else " (new)"))
    for component in sorted(set(old_groups) - set(new_groups)):
        lines.append("%s: kept, the variant does not place it" % component)
    return lines


def blueprint_meshes(scene=None):
    """The scene's "Import Blueprint Meshes" (off when unset, as the panel's default)."""
    scene = scene if scene is not None else bpy.context.scene
    return bool(getattr(scene, "ww_import_related", False))


def switch(armature, key, report=None, shader_blend=None, compendium_blend=None, attachments=None):
    """Show the variant `key` (a blueprint package; "" the default) on the model. Returns (done, [lines]).
    `attachments`: place the variant's attachments; None reads the scene's "Import Blueprint Meshes"."""
    from ..core import refresh_materials, remove_character
    from ..importer import variants
    report = report if report is not None else report_module.Report()
    entries = variants.listed(armature)
    if key not in [k for k, _label, _text in entries]:
        return False, ["%s is not one of this model's variants" % (key or "the default")]
    shader, compendium = refresh_materials.library_paths(shader_blend, compendium_blend)
    if shader is None or not shader.is_file():
        report.warn("setup", "Variant: no shader .blend (%s); the model keeps its look" % (shader or "unset"))
        return False, ["no shader .blend"]
    remove_character.object_mode()
    character = refresh_materials.name_of(armature)
    edits = refresh_materials.read_edits(armature, report)
    dropped = sum(len(v or ()) for v in edits.values())
    shown = refresh_materials.take_off(armature)
    lines = []
    place = blueprint_meshes() if attachments is None else bool(attachments)

    def move(ctx):
        lines.extend(move_attachments(armature, ctx, character, report))

    try:
        moved = refresh_materials.rebuild(armature, {}, shader, compendium, report, variant=key,
                                          attachments=move if place else None)
    finally:
        refresh_materials.put_back(armature, shown, report)
    if moved is None:
        return False, ["the model could not be built again; it keeps its look (see the report)"]
    armature[variants.PICK_PROPERTY] = key
    label = variants.label_of(armature)
    report.note("Variant: %s shows %s: %d material(s) replaced%s" % (
        character, label, len(moved), "; attachments " + "; ".join(lines) if lines else
        "" if place else "; attachments not placed (Import Blueprint Meshes is off)"))
    if dropped:
        report.warn("material", "Variant: %s: %d hand edit(s) were not carried to %s's materials"
                    % (character, dropped, label))
    return True, ["%s: %d material(s), %d attachment(s)" % (label, len(moved), len(lines))]
