"""Import the `.uemodel` and find out what came in."""

from pathlib import Path

import bpy

from ..core import naming, paths
from . import ueformat

# A lining shell the game draws under a garment: a skeletal mesh of its own beside the model, on the model's skeleton
# (Linnaea's base outfit has `R2T1LinnaeaMd10011_BKM`, a component of her blueprint). It writes the stencil stamp that
# tells the garment where it is lined, so it comes in with the model whatever the blueprint option says.
LINING_SUFFIX = "_BKM"


def set_import_settings(ctx, scene):
    """`uf_settings` is per scene, so Reorient Bones goes on the template scene.

    Nothing else is touched: UEFormat's other defaults are what the setup wants.
    """
    settings = getattr(scene, "uf_settings", None)
    if settings is None:
        ctx.report.warn("setup", "UEFormat's scene settings are missing; the model will "
                                 "import with Reorient Bones off")
        return False
    settings.reorient_bones = True
    return True


def import_model(ctx, scene, model=None, blueprint=None):
    """Import one model through UEFormat (`ueformat.import_model`).

    `blueprint`: (blueprint package, component) of the blueprint that places it, whose material overrides it wears;
    without one, the blueprint is found from the model (`bp_overrides`).

    Returns the objects the import added, found by comparing the object list before and
    after, because neither UEFormat's importer nor its operator returns them.
    """
    model = model if model is not None else ctx.model_path
    before = set(bpy.data.objects.keys())
    ueformat.import_model(model, ctx.report, scene)
    new_objects = [o for o in bpy.data.objects if o.name not in before]
    if not new_objects:
        ctx.report.warn("setup", "the import added no objects")
    from . import bp_overrides, scene_slots, twin_slots
    # Before the slots are read: the blueprint's overrides by slot index, then a Scene section still on MI_Empty
    # wears its partner, then a same-named MI of another folder gets a material of its own.
    bp_overrides.apply(ctx, model, new_objects, blueprint)
    scene_slots.apply(ctx, model, new_objects, blueprint)
    twin_slots.apply(ctx, model, new_objects, blueprint)
    white_vertex_colors(ctx, model, new_objects)
    return new_objects


# UEFormat's name for a mesh's vertex colours, which the shaders read.
VERTEX_COLOR = "COL0"


def white_vertex_colors(ctx, model, new_objects):
    """A white `COL0` on each imported mesh that came without vertex colours.

    A skeletal mesh cooked without colours draws in game with the engine's null colour buffer, one white texel, so
    every vertex reads (1, 1, 1, 1); a Blender attribute that is missing reads 0. A face with no type mask takes its
    skin from vertex colour R, so without this it would read no skin where the game reads full skin.
    """
    added = []
    for obj in [o for o in new_objects if o.type == "MESH"]:
        mesh = obj.data
        if len(mesh.color_attributes) or not len(mesh.loops):
            continue
        layer = mesh.color_attributes.new(VERTEX_COLOR, "BYTE_COLOR", "CORNER")
        layer.data.foreach_set("color", [1.0] * (4 * len(layer.data)))
        if mesh.color_attributes.active_color is None:
            mesh.color_attributes.active_color = layer
        mesh.color_attributes.render_color_index = list(mesh.color_attributes).index(layer)
        added.append(obj.name)
    if added:
        ctx.report.note("setup: %s has no vertex colours; a white %s stands in, as the engine draws it (%s)"
                        % (Path(str(model)).name, VERTEX_COLOR, ", ".join(added)))
    return added


def lining_path(model_path):
    """The lining `.uemodel` beside the model, or None."""
    path = paths.to_path(model_path)
    if path is None:
        return None
    candidate = path.with_name(path.stem + LINING_SUFFIX + path.suffix)
    return candidate if candidate.is_file() else None


def add_lining(ctx, scene):
    """The lining onto the model's armature, its mesh joined into the model's mesh, as a second part is joined.
    Returns the lining's material names (also kept on the context), or [] when there is none."""
    path = lining_path(ctx.model_path)
    if path is None or ctx.armature is None or ctx.mesh is None:
        return []
    from . import model_parts, npc_parts
    spare_armature, spare_mesh = model_parts.pick(import_model(ctx, scene, path))
    if spare_armature is None or spare_mesh is None:
        ctx.report.warn("setup", "%s came in without its armature or mesh, so the lining is left out" % path.name)
        for obj in (spare_armature, spare_mesh):
            if obj is not None:
                bpy.data.objects.remove(obj, do_unlink=True)
        return []
    # Read before the join: the slots are merged into the model's after it.
    names = [naming.strip_suffix(slot.material.name) for slot in spare_mesh.material_slots
             if slot.material is not None and slot.material.name.startswith("MI_")]
    added = npc_parts.add_missing_bones(ctx.armature, spare_armature)
    if added:
        ctx.report.note("lining: %d bone(s) of %s copied onto %s" % (len(added), spare_armature.name,
                                                                     ctx.armature.name))
    model_parts.join_onto(ctx.armature, ctx.mesh, spare_armature, spare_mesh)
    ctx.lining_materials = names
    ctx.report.note("lining: %s joined onto %s (%s)" % (path.name, ctx.mesh.name, ", ".join(names) or "no material"))
    return names


def identify(ctx, new_objects):
    """Pick the armature and the mesh out of what the import added."""
    armatures = [o for o in new_objects if o.type == "ARMATURE"]
    meshes = [o for o in new_objects if o.type == "MESH"]

    if not armatures and meshes:
        # A static mesh: a bone-less armature stands in as its root, so it is a model like any other (tagged, found
        # from its mesh, removed whole by Remove Character).
        armatures = [static_root(ctx, meshes)]
    elif not armatures:
        ctx.report.warn("setup", "the import produced no armature")
    elif len(armatures) > 1:
        ctx.report.warn("setup", "the import produced %d armatures: %s"
                                 % (len(armatures), ", ".join(o.name for o in armatures)))

    if not meshes:
        ctx.report.warn("setup", "the import produced no mesh")

    # The name carries the character, so prefer a mesh that matches the importer's naming pattern.
    named = [o for o in meshes if naming.character_from_mesh(o.name)]
    if len(meshes) > 1:
        ctx.report.warn("setup", "the import produced %d meshes: %s -- using %s"
                                 % (len(meshes), ", ".join(o.name for o in meshes),
                                    (named or meshes)[0].name))

    ctx.armature = armatures[0] if armatures else None
    ctx.mesh = (named or meshes)[0] if meshes else None

    if ctx.mesh is not None:
        ctx.character = naming.character_from_mesh(ctx.mesh.name)
        from ..core import kinds
        # The English name (`Fleurdelys`, `Lillibet`; Role models too), else the name in the
        # mesh's name (`Fuludelisi`), else the model's (`R5Sword509`, `NH_FemaleM_185`).
        names = kinds.english_names(ctx.model_path)
        missing = kinds.names_missing(ctx.model_path)
        if missing:
            ctx.report.warn("setup", "the export has no %s, so models are named by their files: run the FModel "
                                     "fork's Essentials > Model names" % missing)
        if names or (not ctx.character and kinds.kind_of(ctx.model_path) != kinds.ROLE):
            ctx.character = kinds.character_name(ctx.model_path)
        if len(names) > 1:
            ctx.report.note("%s has several names in the table: %s; %s is used"
                            % (ctx.model_path.stem, ", ".join(names), ctx.character))
        # A picked NPC look with a name names the character, over its suit's.
        from ..states import npc_look
        look = npc_look.name_for(ctx)
        if look:
            ctx.character = look
        # One part of a model made of several (a mech): the whole model's name, already unique.
        whole = getattr(ctx, "whole_name", None)
        if whole:
            ctx.character = whole
        elif not ctx.character:
            ctx.report.warn("setup", "the mesh name %s does not match %s, so the character "
                                     "name is unknown"
                                     % (ctx.mesh.name, naming.MESH_NAME.pattern))
        elif ctx.scene is not None:
            # The second Zanni in a scene is `Zanni_2`.
            from ..core import multi
            unique = multi.unique_name(ctx.character, ctx.scene)
            if unique != ctx.character:
                ctx.report.note("the scene already has %s, so this one is %s"
                                % (ctx.character, unique))
            ctx.character = unique
            if ctx.armature is not None:
                ctx.armature[multi.CHARACTER_PROPERTY] = ctx.character

    if ctx.armature is not None and ctx.mesh is not None:
        if not naming.same(ctx.armature.name, ctx.mesh.name + "_Skeleton"):
            ctx.report.warn("setup", "the armature is named %s, not %s_Skeleton"
                                     % (ctx.armature.name, ctx.mesh.name))
    return ctx.armature, ctx.mesh


# On the bone-less armature made for a static mesh.
STATIC_ROOT_PROPERTY = "ww_static_root"


def static_root(ctx, meshes):
    """A bone-less armature `<mesh>_Skeleton` beside the static mesh(es), each parented to it in place."""
    mesh = next((o for o in meshes if naming.character_from_mesh(o.name)), meshes[0])
    data = bpy.data.armatures.new(mesh.name + "_Skeleton")
    root = bpy.data.objects.new(data.name, data)
    for collection in mesh.users_collection:
        collection.objects.link(root)
    root[STATIC_ROOT_PROPERTY] = True
    for obj in meshes:
        world = obj.matrix_world.copy()
        obj.parent = root
        obj.matrix_world = world
    ctx.report.note("setup: %s is a static mesh; the bone-less armature %s holds it" % (mesh.name, root.name))
    return root


def check_reoriented(ctx):
    """Confirm Reorient Bones actually applied.

    Setting `uf_settings` on the wrong scene imports with Reorient Bones off and says
    nothing. UEFormat marks a reoriented bone that has children with a
    `reorient_direction` custom property, so the result can be read back rather than
    trusted. `post_quat` is no use for this: reorient_utils writes it too.
    """
    if ctx.armature is None or ctx.armature.get(STATIC_ROOT_PROPERTY):
        return False
    bones = [b for b in ctx.armature.data.bones if not b.get("is_socket")]
    if not bones:
        ctx.report.warn("setup", "the armature %s has no bones" % ctx.armature.name)
        return False
    if not any("reorient_direction" in bone for bone in bones):
        ctx.report.warn("setup", "the bones were imported without Reorient Bones")
        return False
    return True


# Each part's faces carry its number (0 the base) until `mesh_split` has made one object per material and part.
PART_ATTRIBUTE = "ww_import_part"


def tag_part(mesh, index):
    """Every face of `mesh` marked as part `index`."""
    if mesh is None or mesh.type != "MESH":
        return
    data = mesh.data
    found = data.attributes.get(PART_ATTRIBUTE)
    if found is None:
        found = data.attributes.new(PART_ATTRIBUTE, "INT", "FACE")
    found.data.foreach_set("value", [index] * len(data.polygons))


def part_label(base, path):
    """`Weapon01` for `MO1JiBinMd00001Weapon01` on `MO1JiBinMd00001`, `Up2` for `R2T1DaniyaMd10011_Up2`: the part's
    file name without the base model's code; the whole name when it does not start with it."""
    from . import model_parts
    base, stem = Path(base), Path(path).stem
    code = model_parts.model_of(base) or base.stem.split("_")[0]
    label = stem[len(code):].strip("_") if code and stem.lower().startswith(code.lower()) else stem
    return label or stem


def placed_by_blueprint(ctx, parts):
    """{part path: component} for the picked parts the blueprint's attachments place (Kernel Puppet: Joy's
    `Weapon01`, its `OtherCases1`), read from the attachments file the placer will use; {} with "Import Blueprint
    Meshes" off."""
    if not getattr(ctx, "import_related", False) or not parts:
        return {}
    from ..core import report as report_module
    from ..effects import effect_sources
    root, folder = effect_sources.root_of(ctx), effect_sources.model_folder(ctx)
    if root is None or folder is None:
        return {}
    own = ctx.report
    ctx.report = report_module.Report()          # the placer reports its choice of file itself
    try:
        _file, data = effect_sources.per_character(ctx, root, folder)
    finally:
        ctx.report = own
    placed = {}
    for item in (data or {}).get("attachments") or []:
        mesh = effect_sources.norm(item.get("mesh") or "")
        if mesh:
            placed[mesh.lower()] = item.get("component") or "?"
    found = {}
    for path in parts:
        try:
            package = Path(path).resolve().relative_to(Path(root).resolve()).with_suffix("").as_posix().lower()
        except ValueError:
            continue
        if package in placed:
            found[path] = placed[package]
    return found


def join_parts(ctx, scene, new_objects):
    """The base and every part of `ctx.import_parts` as one model: the split parts of the base's own model first (one
    skeleton, `model_parts.merge`), then the others (bones copied on by name, `npc_parts.merge`). A Role base keeps the
    plain model's names, so `identify` and the rig read it like any other. Returns (armature, mesh).

    The meshes are joined for the stages up to the material split, each part's faces numbered (`PART_ATTRIBUTE`):
    `mesh_split` gives every part objects of its own on the one armature. With "Import Blueprint Meshes" on, a part
    the blueprint places itself is left to the blueprint (no second copy)."""
    from . import model_parts, npc_parts
    kept = model_parts.pick(new_objects)
    if None in kept:
        ctx.report.warn("setup", "the base part came in without its armature or mesh, so the parts were not "
                                 "assembled")
        return identify(ctx, [o for o in kept if o is not None])
    left = placed_by_blueprint(ctx, ctx.npc_parts)
    if left:
        ctx.report.note("setup: %s left to the blueprint, which places it (%s; Import Blueprint Meshes is on)"
                        % (", ".join(p.name for p in left), ", ".join(left[p] for p in left)))
        ctx.import_parts = [p for p in ctx.import_parts if p.path not in left]
    labels = {}
    tag_part(kept[1], 0)
    for path in ctx.model_parts:
        other = model_parts.pick(import_model(ctx, scene, path))
        if None in other:
            ctx.report.warn("setup", "%s came in without its armature or mesh and was left out" % path.name)
            for obj in other:
                if obj is not None:
                    bpy.data.objects.remove(obj, do_unlink=True)
            continue
        labels[len(labels) + 1] = part_label(ctx.model_path, path)
        tag_part(other[1], len(labels))
        kept = model_parts.merge(ctx, kept, other, path)
    others = []
    for path in ctx.npc_parts:
        other = model_parts.pick(import_model(ctx, scene, path))
        if other[1] is not None:
            labels[len(labels) + 1] = part_label(ctx.model_path, path)
            tag_part(other[1], len(labels))
        others.append(other)
    ctx.import_part_labels = labels
    if others:
        # A part needs a mesh; a static mesh has no armature of its own and is joined unweighted.
        whole = [o for o in others if o[1] is not None]
        for spare_armature, spare_mesh in others:
            if spare_mesh is None and spare_armature is not None:
                # Nothing to join: a stray armature would stay in the scene with no character to remove it.
                bpy.data.objects.remove(spare_armature, do_unlink=True)
        if len(whole) < len(others):
            ctx.report.warn("setup", "%d part(s) came in without an armature or mesh and were left out"
                            % (len(others) - len(whole)))
        kept = npc_parts.merge(ctx, kept, whole)
    return identify(ctx, list(kept))


def run(ctx):
    """The whole import, on the scene the context already holds."""
    scene = ctx.scene if ctx.scene is not None else bpy.context.scene
    set_import_settings(ctx, scene)
    # A variant pick draws the body with its own blueprint's overrides.
    new_objects = import_model(ctx, scene, blueprint=getattr(ctx, "blueprint_component", None))
    if getattr(ctx, "import_parts", None):
        # The parts in, one character out, before anything else.
        armature, mesh = join_parts(ctx, scene, new_objects)
    else:
        armature, mesh = identify(ctx, new_objects)
        add_lining(ctx, scene)
    check_reoriented(ctx)
    return armature, mesh
