"""Find the bangs, sort the collections, and clear the template away."""

import bmesh
import bpy

from ..core import naming
from ..shading import routing

BANGS_PART = "Bangs"
SPHERE = "Sphere"

# The template scene already carries these two. `Main` becomes the first character's
# `<Char>_Main`. `Bangs` is **shared** by every character's bangs and
# keeps its name and the template's view-layer states: Distortion
# excludes it.
TEMPLATE_MAIN = "Main"
TEMPLATE_BANGS = "Bangs"
# The template's `Characters` holds `Main`, `Bangs` and `WW_FaceShadowMesh`: the face-shadow
# lights reach that collection only (their receiver). Every imported model's `<Char>` goes in it too.
CHARACTERS = "Characters"
MAIN_SUFFIX = "_Main"
BANGS_SUFFIX = "_Bangs"
# The view layers that exclude the template's `Main`, recorded on the scene the first
# time, so every character's collection is excluded where `Main` was (Distortion).
MAIN_EXCLUDED = "ww_main_excluded"


def keep_index_faces(mesh_data, slot_indices):
    """Keep only the faces whose material slot is in `slot_indices`. bmesh only."""
    bm = bmesh.new()
    bm.from_mesh(mesh_data)
    doomed = [f for f in bm.faces if f.material_index not in slot_indices]
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
    bm.to_mesh(mesh_data)
    bm.free()
    mesh_data.update()


def keep_slots(obj, keep):
    """Remove every material slot of `obj` whose material `keep(material)` rejects.

    `materials.pop` renumbers the faces above the removed slot, so what each face shows
    does not change. Popped from the end, so the indices still to visit stay valid.
    """
    materials = obj.data.materials
    for index in reversed(range(len(materials))):
        if not keep(materials[index]):
            materials.pop(index=index)


def separate_bangs(ctx):
    """The bangs object: the object of the material that carries the bangs, usually `Bangs`; on
    the models that keep their bangs on the hair it is `Hair` (`routing.bangs_part_kind`). Every
    material is its own object from the start, so nothing is split here. Stored as `ctx.bangs`;
    returns the object, or None."""
    from . import mesh_split
    kind = routing.bangs_part_kind(ctx.model_path)
    name = next((n for n in ctx.materials if routing.part_kind(n) == kind), None)
    bangs = mesh_split.object_for(ctx, name) if name else None
    if bangs is None:
        ctx.report.note("no Bangs material, so there is no bangs object")
        return None
    if kind != BANGS_PART:
        ctx.report.note("this model keeps its bangs on the %s material, so that object is the "
                        "bangs" % kind)
    if not bangs.data.polygons:
        ctx.report.warn("setup", "%s has no faces" % bangs.name)
    ctx.bangs = bangs
    return bangs


def main_exclusions(scene):
    """The view layers that exclude the template's `Main`, read once and kept on the scene.
    A file set up by an older version, with no record and no `Main`: the layers that exclude
    the shared `Bangs`."""
    recorded = scene.get(MAIN_EXCLUDED)
    if recorded is not None:
        return list(recorded)
    template = naming.find(scene.collection.children_recursive, TEMPLATE_MAIN)
    source = template if template is not None else naming.find(scene.collection.children_recursive,
                                                                 TEMPLATE_BANGS)
    names = []
    for view_layer in scene.view_layers:
        layer = layer_for(view_layer.layer_collection, source) if source else None
        if layer is not None and layer.exclude:
            names.append(view_layer.name)
    scene[MAIN_EXCLUDED] = names
    return names


def characters_collection(scene, report=None):
    """`Characters`, the template's home of every character (wherever the file nests it); made at the
    scene root, reported, when the scene has none (an older template)."""
    found = naming.find(scene.collection.children_recursive, CHARACTERS)
    if found is None:
        found = bpy.data.collections.new(CHARACTERS)
        scene.collection.children.link(found)
        if report is not None:
            report.warn("setup", "the template scene had no %s collection, so a new one was made; the "
                                 "face-shadow lights reach only what their receiver collection holds"
                        % CHARACTERS)
    return found


def main_collection(ctx):
    """`<Char>_Main`: the template's `Main` for the first character, a new one after that."""
    wanted = ctx.character + MAIN_SUFFIX
    found = naming.find(ctx.scene.collection.children_recursive, wanted)
    if found is None:
        found = naming.find(ctx.scene.collection.children_recursive, TEMPLATE_MAIN)
    if found is None:
        found = bpy.data.collections.new(wanted)
        characters_collection(ctx.scene, ctx.report).children.link(found)
    found.name = wanted
    return found


def bangs_collection(ctx):
    """The one `Bangs` collection every character's bangs go in, inside `Characters`."""
    found = naming.find(ctx.scene.collection.children_recursive, TEMPLATE_BANGS)
    if found is None:
        found = bpy.data.collections.new(TEMPLATE_BANGS)
        characters_collection(ctx.scene, ctx.report).children.link(found)
        ctx.report.warn("setup", "the template scene had no %s collection, so a new one was "
                                 "made; check what the view layers exclude" % TEMPLATE_BANGS)
    return found


def exclude_where_main_was(ctx, collection, layers):
    """`collection` excluded in every view layer that excluded the template's `Main`, and
    nowhere else. Nesting needs this: a collection in a new place is included everywhere, so
    Distortion would render the whole character. A view layer that already has it right is left
    alone: setting the switch also sets every collection inside, a hidden rig-widget one too."""
    for view_layer in ctx.scene.view_layers:
        layer = layer_for(view_layer.layer_collection, collection)
        wanted = view_layer.name in layers
        if layer is not None and layer.exclude != wanted:
            layer.exclude = wanted


def character_collection(scene, character):
    """`<Char>`, the one collection every collection of the character sits in, inside
    `Characters` (a `<Char>` an older run left at the scene root is moved in)."""
    home = characters_collection(scene)
    found = next((c for c in scene.collection.children_recursive if naming.same(c.name, character)
                  and c.get(CHARACTER_TAG)), None) or naming.find(home.children, character) \
        or naming.find(scene.collection.children, character)
    if found is None:
        found = bpy.data.collections.new(character)
        home.children.link(found)
    found[CHARACTER_TAG] = True
    if found.name not in home.children:
        unlink_elsewhere(scene, found, home)
    return found


def unlink_elsewhere(scene, collection, parent):
    """`collection` into `parent` and out of every other collection of the scene. Linked first, so it is
    never left with no user."""
    if collection.name not in parent.children:
        parent.children.link(collection)
    for other in [scene.collection] + list(scene.collection.children_recursive):
        if other is not parent and other is not collection and collection.name in other.children:
            other.children.unlink(collection)


# Each character's collections in a colour of their own (Blender's eight).
CHARACTER_TAG = "ww_character"
COLOR_TAGS = tuple("COLOR_%02d" % n for n in range(1, 9))


def character_colour(scene, character):
    """The colour tag of `<Char>`: its own, else the first no other character uses (cycling when
    all eight are taken). The whole `<Char>` tree is painted with it. Returns the tag."""
    parent = character_collection(scene, character)
    if parent.color_tag not in COLOR_TAGS:
        others = [c for c in bpy.data.collections if c.get(CHARACTER_TAG) and c is not parent]
        used = [c.color_tag for c in others if c.color_tag in COLOR_TAGS]
        free = [tag for tag in COLOR_TAGS if tag not in used]
        parent.color_tag = free[0] if free else COLOR_TAGS[len(others) % len(COLOR_TAGS)]
    paint(parent, parent.color_tag)
    return parent.color_tag


def colour_of(obj):
    """The colour of the character collection (`<Char>`) that holds `obj`, or None."""
    if obj is None:
        return None
    for parent in [c for c in bpy.data.collections if c.get(CHARACTER_TAG)]:
        if obj.name in parent.all_objects and parent.color_tag in COLOR_TAGS:
            return parent.color_tag
    return None


def paint(collection, tag):
    """`collection` and everything nested in it in `tag`."""
    if collection is None or tag not in COLOR_TAGS:
        return
    collection.color_tag = tag
    for child in collection.children_recursive:
        child.color_tag = tag


def nest(scene, character, collection):
    """Move `collection` from the scene root into `<Char>`. Returns `<Char>`.

    ⚠ Linked into the parent before it is unlinked from the root, so it is never left
    with no user. Its place in each view layer is new afterwards, and a view layer's
    exclusion belongs to that place -- so whoever nests a collection sets it again.
    """
    parent = character_collection(scene, character)
    if collection is parent:
        return parent
    unlink_elsewhere(scene, collection, parent)
    return parent


def layer_for(layer_collection, collection):
    """A view layer's entry for `collection`, wherever it is nested."""
    if layer_collection.collection is collection:
        return layer_collection
    for child in layer_collection.children:
        found = layer_for(child, collection)
        if found is not None:
            return found
    return None


def move(obj, target):
    """Into `target` and out of everywhere else."""
    if obj is None:
        return
    for existing in list(obj.users_collection):
        if existing != target:
            existing.objects.unlink(obj)
    if obj.name not in target.objects:
        target.objects.link(obj)


def sort_collections(ctx):
    """`<Char>_Main`, inside `<Char>`, takes the armature, every part object but the bangs and the
    distortion shells, the fire-hair objects and the head empties; the bangs go in the shared
    `Bangs`. Returns (main, bangs)."""
    layers = main_exclusions(ctx.scene)
    main = main_collection(ctx)
    bangs = bangs_collection(ctx)
    move(ctx.armature, main)
    from . import mesh_split
    shells = set(getattr(ctx, "distortion", None) or ())
    for obj in mesh_split.objects(ctx):
        if obj is not ctx.bangs and obj not in shells:
            move(obj, main)
    for obj in getattr(ctx, "fire_hair_objects", None) or ():
        move(obj, main)
    for obj in (getattr(ctx, "head_objects", None) or {}).values():
        move(obj, main)
    move(ctx.bangs, bangs)
    parent = nest(ctx.scene, ctx.character, main)
    # The character's compendium objects (Lupa_Fire) beside <Char>_Main.
    extra = getattr(ctx, "fire_objects", None)
    if extra is not None:
        nest(ctx.scene, ctx.character, extra)
    exclude_where_main_was(ctx, parent, layers)
    character_colour(ctx.scene, ctx.character)
    return main, bangs


def purge(ctx):
    """Drop what nothing uses, rather than waiting for the next save.

    The unused templates -- the other generation's materials, the placeholder images they
    held -- keep weighing the file down until it is saved and reopened. `orphans_purge`
    does it now, recursively, so one pass is enough.
    """
    removed = 0
    try:
        removed = bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True,
                                         do_recursive=True)
    except (AttributeError, TypeError) as error:
        ctx.report.warn("setup", "could not purge unused data: %s" % error)
        return 0
    if removed:
        ctx.report.note("purged %d unused datablock(s)" % removed)
    return removed


def swap_material(slot, material):
    """Put `material` in `slot`, and remove the material it replaces when nothing else uses it (UEFormat's own
    material for an imported effect mesh, often its `WorldGridMaterial` stand-in). Effects are placed after the purge,
    so a replaced material would otherwise stay in the file unused."""
    previous = slot.material
    slot.material = material
    if previous is not None and previous != material and previous.users == 0 and not previous.use_fake_user \
            and previous.library is None:
        bpy.data.materials.remove(previous)


def cleanup(ctx):
    """Delete Sphere and its mesh, purge unused data, then leave the armature selected and active.

    After the modifiers are added, so the geometry-node groups already have a user of their own.
    """
    from .scene_setup import TEMPLATE_SPHERE
    sphere = next((o for o in ctx.scene.objects if o.get(TEMPLATE_SPHERE)), None)
    if sphere is None:
        ctx.report.note("there was no template %s to delete" % SPHERE)
    else:
        data = sphere.data
        bpy.data.objects.remove(sphere)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)

    purge(ctx)
    select_character(ctx)


def select_character(ctx):
    """The character's armature selected and active, nothing else selected. Again at the end of
    stage 7: the placer's imports (BP attachments) leave their own armature active."""
    # The view layer still lists the object that has just gone until it catches up.
    bpy.context.view_layer.update()
    view_layer = bpy.context.view_layer
    for obj in ctx.scene.objects:
        if obj is not None and obj.name in view_layer.objects:
            obj.select_set(False)
    if ctx.armature is not None and ctx.armature.name in view_layer.objects:
        ctx.armature.select_set(True)
        view_layer.objects.active = ctx.armature


MODEL_PROPERTY = "ww_model"
# An NPC's other parts, for Switch State after a reload.
PARTS_PROPERTY = "ww_model_parts"
# What the other parts were to the import: the second part of a two-part model, or an NPC's or a monster's parts
# (Refresh Materials imports them again the same way).
PARTS_ROLE_PROPERTY = "ww_model_parts_role"
SECOND_PART, NPC_PARTS = "second", "npc"
# The way each other part joined (`core.context`: model, own, garment), in the order of PARTS_PROPERTY.
PARTS_JOINS_PROPERTY = "ww_model_parts_joins"


def model_of(obj):
    """The model path stored on `obj`, as a Path, re-read under the current export folder when it moved; None when
    there is none."""
    from ..core import prefs
    return prefs.relocated(obj.get(MODEL_PROPERTY)) if obj is not None else None


def remember_model(ctx):
    """Keep the model's path on the armature, for the state and rig tools.

    An ID property costs nothing while the file is open -- nothing reads it until a tool
    is pressed -- and it survives save and reload, which a run's context does not.
    """
    if ctx.armature is not None and ctx.model_path is not None:
        ctx.armature[MODEL_PROPERTY] = str(ctx.model_path)
        parts = [p for p in getattr(ctx, "import_parts", []) or [] if p.path is not None]
        if parts:
            ctx.armature[PARTS_PROPERTY] = [str(p.path) for p in parts]
            ctx.armature[PARTS_JOINS_PROPERTY] = [p.join for p in parts]
            # Kept for files set up before the joins were recorded per part.
            ctx.armature[PARTS_ROLE_PROPERTY] = NPC_PARTS if getattr(ctx, "npc_parts", None) else SECOND_PART
        from . import variants
        variants.remember(ctx)      # the other blueprints that draw this body, and the one shown


# Solid shading shows each material's active image node when Object Color is
# Texture. `MainTex` is the base colour in every template; XingStar has no image at all.
MAIN_TEXTURE = "MainTex"
SOLID_COLOR = "TEXTURE"


def show_textures(ctx):
    """Solid mode in texture colour, each material showing its `MainTex`.

    The viewport setting lives on the screens, not the scene, so every 3D viewport of every
    workspace is set -- only its Object Color, never the shading mode itself. The scene's
    own Solid setting (Workbench renders) is set too.
    """
    shown = []
    for material in set(ctx.materials.values()):
        tree = material.node_tree
        node = tree.nodes.get(MAIN_TEXTURE) if tree is not None else None
        if node is not None and node.type == "TEX_IMAGE":
            tree.nodes.active = node
            shown.append(material.name)

    ctx.scene.display.shading.color_type = SOLID_COLOR
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "VIEW_3D":
                    space.shading.color_type = SOLID_COLOR
    ctx.report.note("Solid shading shows textures: %s active on %d material(s)"
                    % (MAIN_TEXTURE, len(shown)))
    return shown


XINGSTAR_PREFIX = "WW_XingStar"


def star_casts_no_shadow(ctx):
    """A mesh that wears only the Tacet Mark material (the old characters' separate star mesh) casts no shadow, or the
    mark's shadow falls on the face."""
    stars = []
    for obj in ctx.scene.objects:
        names = [slot.material.name for slot in obj.material_slots if slot.material is not None]
        if obj.type == "MESH" and names and all(n.startswith(XINGSTAR_PREFIX) for n in names):
            obj.visible_shadow = False
            stars.append(obj.name)
    if stars:
        ctx.report.note("Tacet Mark mesh casts no shadow: %s" % ", ".join(stars))


def run(ctx):
    """Bangs, collections, view layers, Solid shading and the cleanup."""
    separate_bangs(ctx)
    star_casts_no_shadow(ctx)
    # The distortion shells into the `Distortion` collection, before the sort, which leaves them there.
    from ..shading import distortion
    distortion.separate(ctx)
    # The body's fire-hair objects, collected for the sort.
    from ..shading import fire_hair
    fire_hair.separate(ctx)
    _main, bangs = sort_collections(ctx)
    remember_model(ctx)
    show_textures(ctx)
    cleanup(ctx)
    return ctx.bangs
