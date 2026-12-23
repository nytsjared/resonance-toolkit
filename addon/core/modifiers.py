"""The geometry-node modifiers on the part objects, their inputs, and the head directions the face shadow reads."""

import bpy

from . import naming

LIGHT_VECTORS = "GN_LightVectors"
OUTLINES = "GN_Outlines"
# `GN_Outlines` takes one main and one outline material per modifier; `outlines.py` fills it.

# The bone whose directions the shading reads, through `GN_LightVectors`' own inputs.
HEAD_BONE = "Bip001Head"
ARMATURE_INPUT, HEAD_BONE_INPUT, HEAD_REST_INPUT = "Armature", "Head Bone", "Head Rest Rotation"
# A file set up by an earlier version keeps its own `GN_LightVectors`, which reads four empties instead.
HEAD_ORIGIN = "Head Origin"


def input_identifiers(group):
    """{input name: identifier}. Looked up, never hardcoded.

    Modifier inputs are keyed by socket identifier, not by name. An identifier is handed
    out when the socket is made, so it survives a rename but not a delete-and-recreate.
    """
    found = {}
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT":
            found[item.name] = item.identifier
    return found


def input_path(modifier, identifier):
    """The data path of one modifier input's value, for keyframes and drivers on the object."""
    return 'modifiers["%s"].properties.inputs.%s.value' % (modifier.name, identifier)


def _input_item(modifier, identifier):
    """The modifier's handle on one input, or None for an unknown identifier. A modifier without a node group has no
    `inputs` at all."""
    inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
    return getattr(inputs, identifier, None) if inputs is not None else None


def get_input(modifier, identifier):
    """A geometry-node modifier input's value, by identifier, or None.

    The inputs live at `modifier.properties.inputs.<identifier>.value`. Modifiers have no ID properties, so
    `modifier["Socket_2"]` raises TypeError.
    """
    item = _input_item(modifier, identifier)
    return item.value if item is not None else None


def set_input(modifier, identifier, value):
    """Write a geometry-node modifier input by identifier. False when there is no such input."""
    item = _input_item(modifier, identifier)
    if item is None:
        return False
    item.value = value
    return True


DATABLOCK_SOCKETS = ("NodeSocketMaterial", "NodeSocketImage", "NodeSocketObject", "NodeSocketCollection",
                     "NodeSocketTexture")


def remove(obj, modifier):
    """Take `modifier` off `obj`. A geometry-node modifier's datablock inputs are emptied first: removing the modifier
    does not give back the users its material, image and object inputs held, so those would never reach zero users."""
    group = getattr(modifier, "node_group", None) if modifier.type == "NODES" else None
    if group is not None:
        for item in group.interface.items_tree:
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" \
                    and getattr(item, "socket_type", "") in DATABLOCK_SOCKETS:
                try:
                    set_input(modifier, item.identifier, None)
                except (TypeError, KeyError, AttributeError):
                    pass
    data = obj.animation_data
    if data is not None:                # drivers on its inputs would be left pointing at nothing
        prefix = 'modifiers["%s"].' % modifier.name
        for curve in [d for d in data.drivers if d.data_path.startswith(prefix)]:
            data.drivers.remove(curve)
    obj.modifiers.remove(modifier)


def add_modifier(ctx, obj, name, group_name):
    """One geometry-node modifier on `obj`, appended after whatever is already there."""
    group = naming.find(bpy.data.node_groups, group_name)
    if group is None:
        ctx.report.warn("modifier", "the node group %s is not in the file" % group_name)
        return None
    modifier = obj.modifiers.new(name=group_name, type="NODES")
    modifier.node_group = group
    return modifier


def fitted_parts(armature):
    """The names of the meshes that belong to `armature`'s model on skeletons of their own: every part of a mech, the
    hidden variants too, and a bike's accessories and frame parts."""
    from ..mech import mech_dye, mech_rig
    from ..vehicle import accessories, frame_parts, vehicle_import
    root = mech_rig.root_of(armature)
    if root is not None:
        return {o.name for o in root.children_recursive if o.get(mech_dye.PART_MARK)}
    if not vehicle_import.is_bike(armature):
        return set()
    return {o.name for piece in armature.children
            if piece.type == "ARMATURE" and (accessories.OWNER in piece or frame_parts.OWNER in piece)
            for o in piece.children_recursive}


def outline_modifiers(armature=None):
    """Every `GN_Outlines` modifier on the character's part objects.

    The character is the one `armature` deforms, with its fitted parts (`fitted_parts`). With none given, every outline modifier in the file, which with one character in the
    scene is the same thing. A Buff State's effect shell is no outline and is left out.
    """
    from ..shading import outlines
    parts = fitted_parts(armature) if armature is not None else ()
    found = []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        if armature is not None and obj.name not in parts and not (
                obj.parent is armature
                or any(m.type == "ARMATURE" and m.object is armature for m in obj.modifiers)):
            continue
        for modifier in obj.modifiers:
            group = getattr(modifier, "node_group", None)
            if modifier.type == "NODES" and group is not None \
                    and naming.strip_suffix(group.name) == OUTLINES \
                    and naming.strip_suffix(modifier.name) != outlines.SHELL_MODIFIER:
                found.append(modifier)
    return found


def placed_outline_modifiers(armature):
    """The outline modifiers on the models placed for the character: its blueprint's weapons and props, and the models
    its clips and effects bring in. They have their own skeletons, so `outline_modifiers` does not reach them. A part
    whose outline a Buff State has taken off is left out."""
    from . import multi, remove_character
    from ..effects import related
    from ..shading import outlines
    from ..mech import mech_rig
    from ..states import buff_states
    if armature is None:
        return []
    root = mech_rig.root_of(armature)
    placed, clips = remove_character.effect_collections(
        bpy.context.scene, armature, multi.character_of(armature) or armature.name)
    homes = {c.name for home in placed + ([clips] if clips is not None else []) for c in remove_character.tree(home)}
    found = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or not obj.get(related.MODEL_TAG) or buff_states.NONE_OUTLINE_SHOWN in obj:
            continue
        above = obj.parent
        while above is not None and above != armature and above != root:
            above = above.parent
        if above is not None or any(c.name in homes for c in obj.users_collection):
            found += outlines.outline_modifiers(obj)
    return found


def join_outlines(armature, objects):
    """Show the outlines of `objects` in the viewport when the character's are: a model placed, or a mech part added,
    later joins a character whose outlines are already on."""
    from ..shading import drop_weights, outlines
    if not any(m.show_viewport for m in outline_modifiers(armature)):
        return
    for obj in objects:
        for modifier in outlines.outline_modifiers(obj):
            modifier.show_viewport = True
            drop_weights.follow(modifier)


def add_modifiers(ctx):
    """The modifier stack on every part object: the import's Armature, GN_LightVectors, then the
    part's own -- GN_FurFins, GN_FireHairWPO, GN_MonsterHairWPO, GN_SharedValues, a monster's WPO, the water sword's -- and GN_Outlines
    last, on the parts an `_OL` pairs with. Made in that order: nothing is moved afterwards.
    Returns (the GN_LightVectors modifiers, the GN_Outlines modifiers)."""
    from ..shading import fire_dissolve, fire_hair, fur, outlines
    from ..importer import mesh_split
    objects = mesh_split.objects(ctx)
    if not objects:
        ctx.report.warn("modifier", "there is no mesh to put the modifiers on")
        return [], []
    lights = []
    for obj in objects:
        light = add_modifier(ctx, obj, LIGHT_VECTORS, LIGHT_VECTORS)
        if light is not None:
            fill_light_vectors(ctx, light)
            lights.append(light)
    if getattr(ctx, "fur", None):
        fur.add_modifiers(ctx, ctx.scene.camera if ctx.scene else None)
    # One GN_FireHairWPO per fire-hair material, before the outline.
    fire_hair.add_modifiers(ctx)
    # One GN_MonsterHairWPO per hair WPO part (M_Char_WPOHair, M_CharMonster UseHairWPO), so the shell follows it.
    from ..shading.monster import hair_wpo
    hair_wpo.add_modifiers(ctx)
    # GN_SharedValues writes `e_diss` before the outline shell is made.
    fire_dissolve.add_modifier(ctx)
    # A monster body's CustomizedDir WPO, so the shell follows it.
    from ..shading.monster import monster, monster_pbr
    monster.add_modifiers(ctx)
    monster_pbr.add_modifiers(ctx)  # PBR monsters: COL0 float, GN_MachineWaveBodyWPO
    from ..shading import water_sword
    water_sword.add_modifiers(ctx)  # the water sword's vertex offsets (its parts have no outline)
    built = outlines.add_modifiers(ctx)
    from ..shading import fx_states
    fx_states.apply_at_import(ctx)  # a tabled companion state's outlines, now that the modifiers are on
    for obj in objects:
        order = [m.type for m in obj.modifiers]
        if order and order[0] != "ARMATURE":
            ctx.report.warn("modifier", "%s's stack starts with %s, not the Armature (%s)"
                                        % (obj.name, order[0],
                                           ", ".join(m.name for m in obj.modifiers)))
    return lights, built


def reads_head_bone(group):
    """True when this `GN_LightVectors` reads the head bone itself; False for an earlier file's, which needs empties."""
    return group is not None and ARMATURE_INPUT in input_identifiers(group)


def head_rest(armature):
    """The rotation that undoes the head bone's own rest rotation, or None without that bone. Read from the rest pose,
    so it is right however the armature is posed or placed, and stored on the modifier, so it stays right after the
    pose is applied as the rest pose."""
    bone = armature.data.bones.get(HEAD_BONE) if armature is not None else None
    return bone.matrix_local.to_quaternion().inverted().to_euler() if bone is not None else None


def fill_light_vectors(ctx, modifier):
    """The character's armature and head bone in `GN_LightVectors`' inputs (only when the character has a head the
    shading reads), and the scene's shared `Light Direction`."""
    from . import multi
    identifiers = input_identifiers(modifier.node_group)
    wanted = dict(getattr(ctx, "head_objects", None) or {})
    if reads_head_bone(modifier.node_group):
        wanted = {ARMATURE_INPUT: ctx.armature if getattr(ctx, "head_bone", False) else None}
        rest = head_rest(wanted[ARMATURE_INPUT])
        if rest is not None:
            wanted.update({HEAD_BONE_INPUT: HEAD_BONE, HEAD_REST_INPUT: rest})
    elif not wanted:
        # No head of its own: the inputs left empty, not the template's.
        wanted = {name: None for name in (HEAD_ORIGIN,) + multi.HEAD_CHILDREN}
    from ..shading import own_light
    # The character's own light when it has one (Look ▸ Light ▸ Own), else the scene's.
    light = own_light.light_for(ctx.scene, getattr(ctx, "armature", None))
    if light is not None:
        wanted[multi.LIGHT_DIRECTION] = light
    for name, value in wanted.items():
        identifier = identifiers.get(name)
        if identifier is None:
            ctx.report.warn("modifier", "%s has no input named %s" % (LIGHT_VECTORS, name))
            continue
        set_input(modifier, identifier, value)


# ------------------------------------------------------------------------- head origin

def head_origin(ctx):
    """Only in a file from an earlier version: snap the character's `Head Origin` to the head bone and set its Child Of
    inverse.
    That is the character's own copy (`Head Origin <Char>`); the template's stays unbound.

    All data API: the snap and Set Inverse operators both want an editor context.
    """
    obj = (getattr(ctx, "head_objects", None) or {}).get(HEAD_ORIGIN)
    if obj is None:
        ctx.report.warn("modifier", "the scene has no %s object" % HEAD_ORIGIN)
        return False
    if ctx.armature is None:
        ctx.report.warn("modifier", "there is no armature to attach %s to" % HEAD_ORIGIN)
        return False

    bone = ctx.armature.pose.bones.get(HEAD_BONE)
    if bone is None:
        ctx.report.warn("modifier", "the armature has no %s bone, so %s was left alone"
                                    % (HEAD_BONE, HEAD_ORIGIN))
        return False

    constraint = next((c for c in obj.constraints if c.type == "CHILD_OF"), None)
    if constraint is None:
        ctx.report.warn("modifier", "%s has no Child Of constraint" % HEAD_ORIGIN)
        return False

    # Matrices are only right once the depsgraph has caught up with the import.
    bpy.context.view_layer.update()
    obj.matrix_world.translation = ctx.armature.matrix_world @ bone.head

    constraint.target = ctx.armature
    constraint.subtarget = HEAD_BONE

    # The inverse has to be taken after the target is set -- that is what pressing Set
    # Inverse does.
    bpy.context.view_layer.update()
    constraint.inverse_matrix = (ctx.armature.matrix_world @ bone.matrix).inverted()
    return True


SDF_SHADOW = "UseSDFShadow"


def monster_head(ctx):
    """A monster gets its head read only when a material's chain turns
    `UseSDFShadow` on (Md00301's Face), or when it wears NPC materials (an NPC-class model in a monster folder,
    `MO1XunWeiManMd00001` in the shared `NH_MaleM` parts): the face SDF reads the head's axes."""
    from . import kinds
    return kinds.kind_of(ctx.model_path) == kinds.MONSTER and any(
        bool(material_json.switches.get(SDF_SHADOW)) or kinds.rules_of(material_json) == kinds.NPC_RULES
        for material_json in ctx.json.values())


def run(ctx):
    """The head the shading reads and the part objects' modifiers."""
    from . import kinds, multi
    # Weapons and props read the shared Light Direction only.
    heads = kinds.kind_of(ctx.model_path) in kinds.WITH_HEAD or monster_head(ctx)
    group = naming.find(bpy.data.node_groups, LIGHT_VECTORS)
    direct = reads_head_bone(group)
    ctx.head_bone = heads and direct and ctx.armature is not None
    if heads and direct and head_rest(ctx.armature) is None:
        ctx.report.warn("modifier", "%s has no %s bone, so its face shadow follows the whole armature"
                                    % (ctx.character, HEAD_BONE))
    # An earlier file's group reads empties: each character, and each instance a notify places (Daniya's Body01, which
    # goes by `head_character`), gets its own set.
    empties = heads and not direct
    ctx.head_objects = multi.head_set(ctx.scene, getattr(ctx, "head_character", None) or ctx.character) \
        if empties else {}
    if empties and not ctx.head_objects:
        ctx.report.warn("modifier", "the scene has no %s to copy for %s"
                                    % (HEAD_ORIGIN, ctx.character))
    # The character's compendium objects and tail-axis empties, which GN_FireHairWPO reads.
    from ..shading import fire_hair
    fire_hair.add_objects(ctx)
    light, outlines = add_modifiers(ctx)
    if empties:
        head_origin(ctx)
    return light, outlines
