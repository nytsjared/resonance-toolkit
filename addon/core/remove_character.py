"""Remove Character: one imported model out of the file, with what Run Setup, the rig tools and the effect tools made
for it, and nothing another character or the user still uses.

The order:

1. The rig and metarig, through Remove Rig's own code (widgets, the face panel copy, the `<Char>_Rig` collection).
2. The clip effects (`notifies.remove` for every clip), the placed effects under `Effects` (the blueprint's
   collection, its cues and display-pose collections, its blocks' collection and every block's marker) with the
   models placed for the character, the character's effect fog records, its afterimages (their objects, table
   objects, culling collections and material copies) and its floor trails (their objects, anchor Empties and material
   copies).
3. The character's objects: everything in `<Char>`, the objects parented to or deformed by its armature (its bangs in
   the shared `Bangs`, its distortion shells), the objects carrying its name (head empties, fire-hair empties), its
   face-shadow caster and, in a scene made before the portals, its old BlackHole set; then the emptied `<Char>` collections.
4. The data those objects held -- meshes, armature data, material copies, the images those materials show, actions --
   each only when nothing else uses it any more, and the character's report text.
5. The scene-wide switches (glass, black hole, Distortion, the environment lights) worked out again from the
   characters that are left.

Only what was collected from the character is checked; there is no file-wide purge. A template material (one the
addon appended, or one kept with a fake user for the next character), a node group, a shared collection and the loose
face panel are never removed. A material copy carries its template's appended tag (Blender copies ID properties), so a
copy is told from a template by what the copy step writes on it: its source material instance.
"""

import json
from types import SimpleNamespace

import bpy

from . import multi, naming
from . import report as report_module

# What a copy step writes on every material it makes for a character: the material instance it was built from
# (body, outline, state and buff-state copies), or the effect material instance it fills (effect and ghost copies).
COPY_PROPERTIES = ("ww_source", "ww_mi")
IMAGE_NODES = ("TEX_IMAGE", "TEX_ENVIRONMENT")


# ----------------------------------------------------------------------------- helpers

def alive(block):
    """False for a datablock an earlier step has already removed."""
    try:
        return block.name is not None
    except ReferenceError:
        return False


def character_of(armature):
    """The character's name as Run Setup gave it, else the rig tools' reading of the armature's name."""
    from ..rig import skeleton
    return multi.character_of(armature) or skeleton.character_of(armature)


def shared_collections():
    """The collections every character shares, by name: never removed."""
    from ..effects import anchor_bake, front_layer, placer
    from ..face import face_panel
    from ..importer import finish
    from ..shading import distortion, face_shadow, see_through
    return {finish.CHARACTERS, finish.TEMPLATE_BANGS, finish.TEMPLATE_MAIN, placer.EFFECTS, face_panel.COLLECTION,
            face_shadow.COLLECTION, distortion.COLLECTION, front_layer.FRONT_COLLECTION,
            anchor_bake.COLLECTION, see_through.PARTS, see_through.LAMPS, *see_through.SETS}


def is_copy(material):
    return any(key in material for key in COPY_PROPERTIES)


def is_template(block):
    """A template material: appended by the addon or kept with a fake user, and not a copy made for a character."""
    if not isinstance(block, bpy.types.Material) or is_copy(block):
        return False
    return bool(block.get(multi.APPENDED)) or block.use_fake_user


def owned(block):
    """A datablock the addon made for the character and kept with a fake user (state materials, ghost materials,
    face-curve actions): its fake user goes with the character."""
    if isinstance(block, bpy.types.Material):
        return is_copy(block)
    return isinstance(block, bpy.types.Action)


def character_collection(scene, character):
    """`<Char>`, found, never made."""
    from ..importer import finish
    tagged = [c for c in scene.collection.children_recursive if c.get(finish.CHARACTER_TAG)]
    return next((c for c in tagged if c.name == character), None) \
        or next((c for c in tagged if naming.same(c.name, character)), None)


def tree(collection):
    return [collection] + list(collection.children_recursive) if collection is not None else []


# ----------------------------------------------------------------------------- the survey

def effect_collections(scene, armature, character):
    """([the blueprint's placed collections under `Effects`, its blocks' collection among them], the clip collection
    or None)."""
    from ..animation import effect_blocks, notifies
    from ..effects import effect_sources, placer
    effects = next((c for c in scene.collection.children if naming.same(c.name, placer.EFFECTS)), None)
    if effects is None:
        return [], None
    suffix = placer.suffix_of(SimpleNamespace(character=character))
    blueprint = armature.get(effect_sources.BLUEPRINT_PROPERTY) or ""
    names = [armature.get(effect_sources.CUE_HOME_PROPERTY) or ""]
    if blueprint:
        names += [blueprint + suffix, blueprint + placer.CUES_SUFFIX + suffix, blueprint + placer.KPOSE_SUFFIX + suffix]
    # The blocks added on their own (Add Effect Block, a recipe, a preset, a saved block): `effect_blocks.home_of`.
    names.append(notifies.blueprint_of(armature, character) + effect_blocks.BLOCKS_SUFFIX + suffix)
    clips = notifies.blueprint_of(armature, character) + notifies.ANIM_SUFFIX + suffix
    found = [c for c in effects.children if c.name in names and c.get(placer.PLACED)]
    clip_home = next((c for c in effects.children if c.name == clips and c.get(placer.PLACED)), None)
    return found, clip_home


# The geometry-node input types that hold a datablock.
DATABLOCK_SOCKETS = ("NodeSocketObject", "NodeSocketMaterial", "NodeSocketImage")


def modifier_values(modifier):
    """The datablocks a geometry-node modifier's inputs hold: objects, materials and images."""
    from . import modifiers
    group = getattr(modifier, "node_group", None)
    if modifier.type != "NODES" or group is None:
        return []
    return [modifiers.get_input(modifier, item.identifier) for item in group.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
            and item.socket_type in DATABLOCK_SOCKETS]


def casters_of(objects):
    """The face-shadow casters that read one of `objects`."""
    from ..shading import face_shadow
    home = naming.find(bpy.data.collections, face_shadow.COLLECTION)
    names = {o.name for o in objects}
    found = []
    for obj in home.all_objects if home is not None else ():
        sources = [v for m in obj.modifiers for v in modifier_values(m) if isinstance(v, bpy.types.Object)]
        if any(s.name in names for s in sources) or (obj.name.endswith("_FS") and obj.name[:-3] in names):
            found.append(obj)
    return found


def setup_homes():
    """The shared collections Run Setup and the effect tools put a character's objects in: its bangs in `Bangs`, its distortion shells and overlays in `Distortion`, its face-shadow caster in
    `WW_FaceShadowMesh`, its depth-test-off effects in `WW_AlwaysFront`."""
    from ..effects import front_layer
    from ..importer import finish
    from ..shading import distortion, face_shadow
    wanted = {finish.TEMPLATE_BANGS, distortion.COLLECTION, face_shadow.COLLECTION, front_layer.FRONT_COLLECTION}
    return [c for c in bpy.context.scene.collection.children_recursive if naming.strip_suffix(c.name) in wanted]


def of_another_model(obj, armature, character):
    """Does `obj`, or a parent of it below `armature`, belong to another imported model (its own name or model)?"""
    from ..importer import finish
    probe = obj
    while probe is not None and probe != armature:
        name = probe.get(multi.CHARACTER_PROPERTY)
        if (name and name != character) or finish.MODEL_PROPERTY in probe:
            return True
        probe = probe.parent
    return False


def survey(armature):
    """Everything Remove Character would act on, found before anything is removed."""
    from ..effects import combiner, related
    from ..effects.masters import distortion_mp
    from ..face import face_panel
    from ..rig import metarig, rig_generate
    scene = bpy.context.scene
    character = character_of(armature)
    rig, built = rig_generate.existing(character), metarig.existing(character)
    effects, clip_home = effect_collections(scene, armature, character)
    from ..shading import black_hole
    holes = black_hole.old_collections(scene, armature)      # an unconverted old scene's portals
    home = character_collection(scene, character)
    # `<Char>_Main` is nested in `<Char>`; a scene made by an older version may still have it inside the shared `Bangs`.
    from ..importer import finish
    main = next((c for c in scene.collection.children_recursive if c.name == character + finish.MAIN_SUFFIX), None)
    apart = [main] if main is not None and main not in tree(home) else []

    objects, seen = [], set()

    def add(obj):
        if obj is not None and obj not in seen:
            seen.add(obj)
            objects.append(obj)

    for top in effects + ([clip_home] if clip_home is not None else []):
        for collection in tree(top):
            for obj in collection.objects:
                add(obj)
            for obj in distortion_mp.placed_for(collection):
                add(obj)
    for collection in [home] + apart if home is not None else apart:
        for obj in collection.all_objects:
            add(obj)
    for obj in (rig, built):
        add(obj)
    add(armature)
    for obj in bpy.data.objects:
        if obj.get(multi.CHARACTER_PROPERTY) == character or obj.get(combiner.OWNER_PROPERTY) == armature:
            add(obj)
    # Its afterimages and their table objects, wherever they were linked.
    from ..effects import afterimage, curvetrail
    for obj in afterimage.placed(armature):
        add(obj)
    # Its floor trails and their anchor Empties.
    for obj in curvetrail.placed(armature):
        add(obj)
    for collection in holes:
        for obj in collection.all_objects:
            add(obj)

    # Found only through a parent or an Armature modifier: the character's only when Run Setup put it where it puts
    # the character's objects, else another model's or the user's, which stay.
    linked = list(armature.children_recursive) + [c for o in list(objects) for c in o.children_recursive]
    for obj in bpy.data.objects:
        if any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            linked += [obj] + list(obj.children_recursive)
    homes = set()
    for collection in setup_homes():
        homes |= set(collection.all_objects)
    kept = []
    for obj in linked:
        if obj in seen or obj in kept:
            continue
        if obj in homes and not of_another_model(obj, armature, character):
            add(obj)
        else:
            kept.append(obj)
    # A placed model's own head empties and BlackHole set, once its armature is on the list.
    for obj in bpy.data.objects:
        if obj.get(related.INSTANCE_PROPERTY) in seen:
            add(obj)
    for obj in casters_of(objects):
        add(obj)

    # The loose face panel and the template scene's own objects are never the character's.
    panel_home = naming.find(bpy.data.collections, face_panel.COLLECTION)
    panel = set(panel_home.all_objects) if panel_home is not None else set()
    objects = [o for o in objects if o not in panel and not (naming.strip_suffix(o.name) == multi.HEAD_ORIGIN
                                                             and not o.get(multi.CHARACTER_PROPERTY))]
    going = set(objects)
    kept = [o for o in kept if o not in going]

    shared = shared_collections()
    collections = []
    for collection in [c for top in effects + ([clip_home] if clip_home else []) + [home] + apart + holes
                       for c in tree(top)]:
        if collection not in collections and naming.strip_suffix(collection.name) not in shared:
            collections.append(collection)
    from ..shading import see_through
    for name in (see_through.fit(character, "_SeeThrough"), see_through.fit(character, "_SeeThroughCasters")):
        collection = bpy.data.collections.get(name)
        if collection is not None and collection not in collections:
            collections.append(collection)

    found = SimpleNamespace(scene=scene, armature=armature, character=character, rig=rig, metarig=built,
                            effects=effects, clip_home=clip_home, clips=[c.name for c in clip_home.children]
                            if clip_home is not None else [], black_holes=holes, objects=objects,
                            collections=collections, text=bpy.data.texts.get(report_module.text_name(character)),
                            kept=kept, unparent=[o for o in kept if o.parent is not None and o.parent in going])
    gather(found)
    return found


def gather(found):
    """The datablocks the character's objects hold: object data, materials, images and actions."""
    from ..effects import ghost
    from ..shading import see_through
    from ..states import controllers
    data, materials, images, actions, keys = [], [], [], [], []

    def add(into, block):
        if block is not None and block not in into:
            into.append(block)

    holders = []
    for obj in found.objects:
        holders.append(obj)
        if obj.data is not None:
            add(data, obj.data)
            holders.append(obj.data)
            shape_keys = getattr(obj.data, "shape_keys", None)
            if shape_keys is not None:
                add(keys, shape_keys)
                holders.append(shape_keys)
        for slot in obj.material_slots:
            add(materials, slot.material)
        for modifier in obj.modifiers:
            for value in modifier_values(modifier):
                if isinstance(value, bpy.types.Material):
                    add(materials, value)
                elif isinstance(value, bpy.types.Image):
                    add(images, value)
        # The buff-state materials, which wait unassigned until a state is chosen.
        try:
            states = json.loads(obj.get(controllers.STATES_PROPERTY, "{}"))
        except ValueError:
            states = {}
        for entry in states.values():
            add(materials, bpy.data.materials.get((entry or {}).get("material") or ""))
            add(materials, bpy.data.materials.get((entry or {}).get("outline") or ""))
        held = obj.get(controllers.NONE_MATERIAL)
        if isinstance(held, bpy.types.Material):
            add(materials, held)
    owner = found.armature.name
    for material in bpy.data.materials:
        if material.get(ghost.OWNER) == owner and material.get(ghost.GHOST):
            add(materials, material)
        # A copy made for the character that waits on no object (a hologram state's material) records its character.
        elif is_copy(material) and found.character and material.get(multi.CHARACTER_PROPERTY) == found.character:
            add(materials, material)
        elif found.character and material.get(see_through.OWNER) == found.character:
            add(materials, material)       # the see-through copy, gate and shadow materials
    for material in materials:
        holders.append(material)
        if material.node_tree is not None:
            holders.append(material.node_tree)
            for node in material.node_tree.nodes:
                if node.type in IMAGE_NODES:
                    add(images, node.image)
    for holder in holders:
        animation = getattr(holder, "animation_data", None)
        if animation is None:
            continue
        add(actions, animation.action)
        for track in animation.nla_tracks:
            for strip in track.strips:
                add(actions, strip.action)
    # Earlier clips the armature no longer plays: their actions are made for one of these objects.
    names = {o.name for o in found.objects}
    for action in bpy.data.actions:
        if any(slot.target_id_type == "OBJECT" and slot.name_display in names for slot in action.slots):
            add(actions, action)
    found.data, found.materials, found.images, found.actions, found.keys = data, materials, images, actions, keys


# ----------------------------------------------------------------------------- the plan

def predicted(found):
    """The datablocks that would have no user left once the objects go: {kind: [names]}."""
    candidates = [b for b in found.data + found.keys + found.materials + found.images + found.actions
                  if not is_template(b) and (owned(b) or not b.use_fake_user)]
    if not candidates:
        return {}
    users = bpy.data.user_map(subset=candidates)
    doomed = set(found.objects)
    for collection in found.collections:
        doomed.add(collection)
    changed = True
    while changed:
        changed = False
        for block in candidates:
            if block in doomed:
                continue
            if all(user in doomed for user in users.get(block, ())):
                doomed.add(block)
                tree_of = getattr(block, "node_tree", None)
                if tree_of is not None:
                    doomed.add(tree_of)
                changed = True
    return {
        "object data": [b.name for b in found.data if b in doomed],
        "materials": [b.name for b in found.materials if b in doomed],
        "images": [b.name for b in found.images if b in doomed],
        "actions": [b.name for b in found.actions if b in doomed],
    }


def plan(armature):
    """What Remove Character would remove, counted per kind, in the order it goes: {kind: count}."""
    found = survey(armature)
    data = predicted(found)
    counts = {
        "rig": int(found.rig is not None) + int(found.metarig is not None),
        "clip effects": len(found.clips),
        "effect collections": len(found.effects),
        "objects": len(found.objects),
        "collections": len(found.collections),
        "object data": len(data.get("object data", ())),
        "materials": len(data.get("materials", ())),
        "images": len(data.get("images", ())),
        "actions": len(data.get("actions", ())),
        "report": int(found.text is not None),
        "kept": len(found.kept),
    }
    return counts


def describe(counts):
    """`3 objects, 12 materials, ...` -- the kinds with something to remove."""
    labels = {"rig": "rig / metarig", "report": "report text"}
    text = ", ".join("%d %s" % (n, labels.get(kind, kind)) for kind, n in counts.items()
                     if n and kind != "kept") or "nothing"
    if counts.get("kept"):
        text += "; kept: %d objects of other models or the user" % counts["kept"]
    return text


# ----------------------------------------------------------------------------- the run

def remove_objects(objects):
    removed = 0
    for obj in objects:
        if alive(obj):
            bpy.data.objects.remove(obj, do_unlink=True)
            removed += 1
    return removed


def remove_collections(collections, shared):
    """The emptied collections, innermost first. Returns (removed, [names kept because something is still in them])."""
    removed, kept = 0, []
    for collection in reversed(collections):
        if not alive(collection) or naming.strip_suffix(collection.name) in shared:
            continue
        if collection.all_objects:
            kept.append(collection.name)
            continue
        bpy.data.collections.remove(collection)
        removed += 1
    return removed, kept


def remove_unused(blocks):
    """Each of `blocks` that nothing uses any more, a template never. Returns (removed names, kept names, names whose
    user count was left over).

    "Uses" is what Blender's user map finds: a datablock, a slot, a modifier input or a property that points at it.
    The bare user count is not enough: removing a geometry-node modifier leaves the count its inputs held (a copied
    object's modifiers taken off, as the monster overlay does), so a material can count a user nothing is behind.
    Repeated until nothing more goes, since one block can hold another (a property pointing at a material)."""
    removed, kept, stale = [], [], []
    while True:
        waiting = [b for b in blocks if alive(b) and not is_template(b) and b.name not in kept]
        users = bpy.data.user_map(subset=waiting) if waiting else {}
        free = [b for b in waiting if not users.get(b) and (owned(b) or not b.use_fake_user)]
        if not free:
            break
        for block in free:
            if block.users - int(block.use_fake_user) > 0:
                stale.append(block.name)
            removed.append(block.name)
            block.use_fake_user = False
        bpy.data.batch_remove(ids=free)
    kept = [b.name for b in blocks if alive(b) and not is_template(b)]
    return removed, kept, stale


def object_mode():
    """Out of Edit or Pose mode: removing data under an edit session is not safe. No data path exists for it."""
    if bpy.context.mode != "OBJECT" and bpy.context.view_layer.objects.active is not None:
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass


def run(armature, report=None):
    """Remove the character `armature` belongs to. Returns ({kind: count removed}, [summary lines]), the kinds those
    of `plan`."""
    report = report if report is not None else report_module.Report()
    object_mode()
    # A bike's accessories and frame parts, or a character's accessories, are models of their own hung on it: they go
    # with it.
    from ..importer import character_accessories
    from ..vehicle import accessories, frame_parts
    for accessory in (accessories.on_bike(armature) + frame_parts.on_bike(armature)
                      + character_accessories.on_character(armature)):
        run(accessory, report)
    if armature.get(character_accessories.OWNER) and armature.parent is not None:
        character_accessories.show_part(armature.parent, armature[character_accessories.OWNER])
    found = survey(armature)
    scene, character = found.scene, found.character
    shared = shared_collections()

    # Another model's or the user's objects hung on the character stay where they are in the world, unparented: taken
    # off first, before Remove Rig lets the armature fall back from the rig's pose.
    bpy.context.view_layer.update()
    for obj in found.unparent:
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.parent_type, obj.parent_bone = "OBJECT", ""
        obj.matrix_world = world
    if found.kept:
        report.note("Remove Character: kept %d object(s) of other models or the user, %d unparented: %s"
                    % (len(found.kept), len(found.unparent), ", ".join(sorted(o.name for o in found.kept)[:12])))

    # 1. The rig, metarig, widgets and face panel copy (Remove Rig notes what it did in the report).
    if found.rig is not None or found.metarig is not None:
        from ..rig import rig_remove
        _lines, problem = rig_remove.run(armature, character, report)
        if problem:
            report.warn("rig", "Remove Character: %s" % problem)

    # 2. The clip effects, the placed effects and the models placed for the character.
    from ..animation import notifies
    from ..effects import afterimage, curvetrail, effect_fog, placer
    for clip in found.clips:
        notifies.remove(scene, armature, clip)
    # Every block's timeline marker (effect and state blocks); their objects go with the collections and parts below.
    from ..animation import block_handle, effect_blocks, state_blocks
    for module in (effect_blocks, state_blocks):
        for entry in module.registry(armature).values():
            block_handle.remove_marker(entry)
    block_handle.forget()
    effect_fog.drop(scene, lambda record: record.get("owner") == armature.name)
    afterimage.remove(armature)
    curvetrail.remove(armature)
    for collection in found.effects:
        if alive(collection):
            placer.clear(collection)
    tops = [c for c in found.effects + [found.clip_home] if c is not None and alive(c)]
    remove_objects([o for top in tops for c in tree(top) for o in c.objects])
    remove_collections([c for top in tops for c in tree(top)], shared)

    # 3. The character's objects, then its emptied collections.
    remove_objects(found.objects)
    _count, kept_collections = remove_collections(found.collections, shared)
    for name in kept_collections:
        report.warn("setup", "Remove Character: %s still holds objects that are not %s's, so it stays"
                    % (name, character))

    # 4. The data nothing uses any more, and the report.
    for kind, blocks in (("object data", found.data), ("materials", found.materials), ("images", found.images),
                         ("actions", found.actions)):
        _removed, kept, stale = remove_unused(blocks)
        if stale:
            report.note("Remove Character: %d of its %s counted a user nothing points at (left by a removed modifier); "
                        "removed: %s" % (len(stale), kind, ", ".join(sorted(stale)[:12])))
        if kept:
            report.note("Remove Character: %d of its %s still used elsewhere, so kept: %s"
                        % (len(kept), kind, ", ".join(sorted(kept)[:12]) + (", ..." if len(kept) > 12 else "")))
    if found.text is not None and alive(found.text):
        bpy.data.texts.remove(found.text)

    # 5. The scene-wide switches from the characters that are left.
    from ..shading import black_hole, distortion, env_lights, glass
    from ..shading import heta
    states = [("glass", glass.scene_state(scene, report)), ("black hole", black_hole.scene_state(scene, report)),
              ("Distortion", distortion.scene_state(scene, report)), ("HETA", heta.scene_state(scene, report))]
    env_lights.link_lights(scene)
    from ..shading import face_shadow
    face_shadow.sync_receivers(scene)   # an emptied receiver set would light everything: back to Characters
    from ..shading import see_through
    see_through.scene_state(scene, report)  # the lamps go with the last character's copies
    from ..effects.masters import volume_cloud
    volume_cloud.scene_state(scene)     # the cloud's viewport / render properties, once no cloud is left

    # What went, by any step: each collected datablock that is no longer in the file.
    def gone(blocks):
        return sum(1 for block in blocks if block is not None and not alive(block))

    done = {
        "rig": gone([found.rig, found.metarig]),
        "clip effects": len(found.clips),
        "effect collections": gone(found.effects),
        "objects": gone(found.objects),
        "collections": gone(found.collections),
        "object data": gone(found.data),
        "materials": gone(found.materials),
        "images": gone(found.images),
        "actions": gone(found.actions),
        "report": gone([found.text]),
        "kept": len(found.kept),
    }
    lines = ["%s removed: %s" % (character, describe(done)),
             "scene: %s" % ", ".join("%s %s" % (name, "on" if on else "off") for name, on in states)]
    for line in lines:
        report.note("Remove Character: " + line)
    return done, lines
