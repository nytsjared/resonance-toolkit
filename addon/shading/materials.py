"""Copy the templates onto the mesh, then put the textures in their nodes.

Where each texture goes is decided by `routing.build_plan`, so stage 4 can load exactly
what stage 5 assigns. This module carries the plan out and reports what it could not do.

Nodes are found by node **name**, never by label: the labels read like
"Main Color (sRGB, Channel Packed)".
"""

import bpy

from ..core import json_read, naming
from . import routing, textures
from ..core import reroute

# The material JSON a copy was built from, kept on the copy for the State Switch tool.
SOURCE_PROPERTY = "ww_source"


def find_template(name):
    """The template material, by name with any Blender suffix stripped."""
    return naming.find(bpy.data.materials, name)


# The part templates whose copies cull back faces as the game does. The outline, monster and effect templates
# keep the settings their own modules give them.
CULLED_TEMPLATES = (routing.OLD_CHARACTER, routing.NEW_CHARACTER, routing.EYE, routing.XINGSTAR_TEMPLATE,
                    routing.GLASS)


def set_culling(material, template_name, material_json):
    """Back faces culled for the camera and for shadows unless the material is two-sided: the game draws a
    one-sided part with back faces culled in both its colour and its shadow pass, a two-sided one with neither.
    Without a JSON the copy keeps the template's settings. Returns the `TwoSided` read, or None when nothing
    was set."""
    if template_name not in CULLED_TEMPLATES or getattr(material_json, "path", None) is None:
        return None
    two_sided = json_read.two_sided(material_json)
    material.use_backface_culling = not two_sided
    material.use_backface_culling_shadow = not two_sided
    return two_sided


# ---------------------------------------------------------------------------- materials

def build(ctx):
    """A copy of the right template per material, renamed, into every slot.

    The template itself is never assigned; it keeps a fake user, so the end-of-setup purge
    leaves it for the next character.
    """
    ctx.materials = {}
    ctx.outlines = {}           # `outlines.prepare` fills it from the _OL JSONs
    two_sided = []

    for name in ctx.json:
        generation = ctx.generations.of(name)
        template_name = routing.template_for(name, generation, ctx.json[name])
        new_name = routing.new_name_for(name, ctx.character, generation, ctx.json[name])
        if template_name is None or new_name is None:
            if is_helper(name):
                # A helper mesh the game never shows as a surface: hidden, not reported as unrouted.
                ctx.helper_parts = (getattr(ctx, "helper_parts", None) or []) + [name]
                continue
            if empty_master(ctx, name):
                # A main slot on `M_Empty` draws nothing in game (Galbrena's `MI_Alpha` wears
                # `MI_Eye_OL` until a material controller swaps one in): nothing to set up, the part hidden.
                ctx.empty_parts = (getattr(ctx, "empty_parts", None) or []) + [name]
                continue
            # Matched neither the part rule nor the XingStar rule.
            ctx.report.warn("material", "%s matches no rule for a template and was left alone"
                                        % name)
            continue

        template = find_template(template_name)
        if template is None:
            ctx.report.warn("material", "the template %s is not in the file, so %s was "
                                        "left alone" % (template_name, name))
            continue

        material = template.copy()
        material.name = new_name
        if set_culling(material, template_name, ctx.json[name]):
            two_sided.append(routing.part_of(name) or name)
        if template_name == routing.HEART:
            # Its textures live inside groups; the copy owns its own.
            from . import heart
            heart.own_groups(material)
            heart.check_template(ctx, material)
            heart.snapshot(material)
        # What each texture node held before the textures went in, for a State Switch to put
        # back on a node the new state's JSON does not name.
        material[TEMPLATE_IMAGES] = template_images(material)
        from . import values
        material[values.TEMPLATE_VALUES] = values.template_values(material, template_name)
        # Which JSON this copy was built from. The State Switch tool reads it long
        # after the run, when the context is gone and the name may have been changed.
        material[SOURCE_PROPERTY] = name
        ctx.materials[name] = material
        replace_in_slots(ctx, name, material)

    if two_sided:
        ctx.report.note("material: two-sided, back faces drawn: %s" % ", ".join(sorted(two_sided)))
    return ctx.materials


EMPTY_MASTER = "M_Empty"
# Masters with no parameters, no expressions and no compiled shader: they draw nothing. `M_Effect_Empty` is
# the effect-side twin (its `Effect/Special/MI_Empty`, `MI_ShaderParticles_FenYanHua_001/002`).
EMPTY_MASTERS = (EMPTY_MASTER, "M_Effect_Empty")
EMPTY_PROPERTY = "ww_empty"         # on a part object hidden for its M_Empty material (Buff State shows it)
HELPER_PROPERTY = "ww_helper"       # on a part object hidden as a helper mesh (nothing shows it)
# Materials of helper meshes, not surfaces: the engine's default material (Feilian Beringal's weapon `Cylinder`, an
# editor leftover) and `MI_SkeletalMesh_SceneShot`, an unlit, translucent, textureless mask drawn for a scene shot
# (Hyvatia's `MI_Mask1` / `MI_Mask2` meshes).
HELPER_MATERIALS = ("DefaultMaterial", "WorldGridMaterial", "MI_SkeletalMesh_SceneShot")


def is_helper(name):
    return any(naming.same_asset(name, helper) for helper in HELPER_MATERIALS)


def empty_master(ctx, name):
    """Does material `name`'s chain reach `M_Empty`? Read from its JSON, else from the path the mesh JSON gives it (a
    library MI such as `MI_Eye_OL` is not one of the model's own, so no JSON is read for it)."""
    from pathlib import Path
    from . import face_shadow
    from ..core import json_read
    from ..effects import effect_sources
    material_json = (getattr(ctx, "json", None) or {}).get(name)
    paths = [getattr(material_json, "path", None)] if material_json is not None else []
    for model in face_shadow.model_paths(ctx):
        entry = face_shadow.mesh_entry(model)
        for slot in json_read.material_slots(entry) if entry else []:
            reference = face_shadow.slot_reference(slot)
            if reference and naming.same_asset(effect_sources.leaf(effect_sources.norm(reference)), name):
                paths.append(effect_sources.package_file(ctx.export_root, effect_sources.norm(reference), ".json"))
    for path in [p for p in paths if p is not None and Path(p).is_file()]:
        _parsed, chain, ok = json_read.read_chain(path, ctx.export_root)
        if ok and any(naming.strip_suffix(Path(p).stem) in EMPTY_MASTERS for p in chain):
            return True
    return False


def hide_empty(ctx):
    """Stage 7 -- the parts whose material is on `M_Empty`, hidden (viewport and render), reported."""
    from ..importer import mesh_split
    hidden = []
    for name in getattr(ctx, "empty_parts", None) or []:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        obj.hide_viewport = obj.hide_render = True
        obj[EMPTY_PROPERTY] = True
        hidden.append(obj.name)
    if hidden:
        ctx.report.note("material: %s on %s (draws nothing in game until a material controller replaces it): hidden"
                        % (", ".join(sorted(set(getattr(ctx, "empty_parts", [])))), ", ".join(hidden)))
    helpers = []
    for name in getattr(ctx, "helper_parts", None) or []:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        obj.hide_viewport = obj.hide_render = True
        obj[HELPER_PROPERTY] = True
        helpers.append(obj.name)
    if helpers:
        ctx.report.note("material: %s on %s (a helper mesh, not a surface the game shows): hidden"
                        % (", ".join(sorted(set(ctx.helper_parts))), ", ".join(helpers)))
    return hidden + helpers


TEMPLATE_IMAGES = "ww_template_images"


def template_images(material):
    """{node name: [image name, its file]} for every top-level texture node of a fresh
    copy -- the template's own images ("" for an empty node)."""
    found = {}
    for node in material.node_tree.nodes if material.node_tree else ():
        if node.type != "TEX_IMAGE":
            continue
        image = node.image
        found[node.name] = ([image.name, bpy.path.abspath(image.filepath)] if image is not None
                            else ["", ""])
    return found


def template_image(material, node_name):
    """The image a node held in the template, found again by name or loaded from its file;
    None for a node that was empty, or one never recorded (a material set up before this)."""
    entry = (material.get(TEMPLATE_IMAGES) or {}).get(node_name)
    if not entry or not entry[0]:
        return None
    name, filepath = entry[0], entry[1]
    image = bpy.data.images.get(name)
    if image is None and filepath:
        try:
            image = bpy.data.images.load(filepath, check_existing=True)
        except RuntimeError:
            image = None
    return image


def replace_in_slots(ctx, source_name, material):
    """The copy replaces the imported material in every slot that holds it, on
    every part object."""
    from ..importer import mesh_split
    replaced = 0
    for obj in mesh_split.objects(ctx):
        for slot in obj.material_slots:
            if slot.material is not None and naming.same(slot.material.name, source_name):
                slot.material = material
                replaced += 1
    if not replaced:
        ctx.report.warn("material", "%s is in no slot on %s's objects"
                                    % (source_name, ctx.character))
    return replaced


# ----------------------------------------------------------------------------- textures

def set_node_image(tree, node_name, image):
    """Put an image in a node found by name. False when the node is not there."""
    node = tree.nodes.get(node_name) if tree is not None else None
    if node is None or not hasattr(node, "image"):
        return False
    node.image = image
    return True


def place_image(material, node_name, image):
    """Into the material's own node; for a Heart, into every node of that key in the
    groups it owns. False when nothing took it."""
    if set_node_image(material.node_tree, node_name, image):
        return True
    from . import heart
    return bool(material.get(heart.OWNS_GROUPS)) and heart.place(material, node_name, image) > 0


def image_at(ctx, path):
    return ctx.images.get(textures.key(path))


def assign(ctx):
    """Carry out the plan on every material's own nodes, then the per-template node settings
    (matcap colour space, monster nodes, face mask extension, new-template nodes)."""
    plan = routing.plan_for(ctx)

    for name, nodes in plan.local.items():
        material = ctx.materials.get(name)
        if material is None:
            continue
        for node_name, path in nodes.items():
            if (node_name == routing.XINGSTAR_NODE
                    and plan.templates.get(name) != routing.XINGSTAR_TEMPLATE):
                continue    # the mark's star; `effect_compendium.build_star` makes its node
            image = image_at(ctx, path)
            if image is None:
                ctx.report.warn("texture", "%s: %s was never loaded" % (name, node_name))
            elif not place_image(material, node_name, image):
                ctx.report.warn("texture", "%s has no node named %s" % (name, node_name))

    report_plan(ctx, plan, clear_placeholders(ctx, plan))
    from .monster import hair_wpo
    for name, material in ctx.materials.items():
        matcaps_srgb(material)
        monster_nodes(ctx, material, name, plan.templates.get(name), plan.local.get(name, {}))
        hair_wpo.albedo(ctx, name, material, plan.templates.get(name))     # a UseWPOUV3 hair's albedo
        face_mask_extension(material, name, plan.templates.get(name))
        v2_nodes(ctx, material, name, plan.templates.get(name), plan.local.get(name, {}))
    return plan


V2_CLOSEST = ("face", "hair")      # TypeMask Closest on these roles, Linear on a body


def v2_nodes(ctx, material, name, template, planned):
    """The new template's per-role node
    settings: `TypeMask` Closest on a face and hair (Linear on a body, as the template has it);
    `PM_Normals` unlinked when the JSON names no normal map -- an empty image node outputs 0,
    which on `Normal Map Alpha` opens the PBR gate the group's own default (1.0) keeps shut."""
    if template != routing.NEW_CHARACTER or material.node_tree is None:
        return
    tree = material.node_tree
    type_mask = tree.nodes.get(routing.TYPE_MASK_NODE)
    if type_mask is not None and type_mask.type == "TEX_IMAGE":
        type_mask.interpolation = ("Closest" if routing.role_of(name) in V2_CLOSEST
                                   else "Linear")
    normals = tree.nodes.get(routing.NORMAL_NODE)
    if normals is not None and routing.NORMAL_NODE not in planned:
        for socket in normals.outputs:
            reroute.unlink_out(tree, socket)


def face_mask_extension(material, name, template):
    """On the old template a face's `MaskTex` (its SDF) is set to
    Extend; a hair's `_HM` and a body's node keep the template's setting."""
    if template != routing.OLD_CHARACTER or routing.part_kind(name) != "Face":
        return False
    node = material.node_tree.nodes.get(routing.MASK_TEX) if material.node_tree else None
    if node is None or node.type != "TEX_IMAGE":
        return False
    node.extension = routing.FACE_MASK_EXTENSION
    return True


# Colour spaces no file name gives. CommonNoise is data but sRGB; the cube atlas is float data.
MONSTER_COLORSPACES = {"CommonNoise": "sRGB", routing.CUBE_NODE: "Non-Color"}


# A monster part whose JSON names no `_N`: the core's normal inputs, unlinked, take these (the
# template's empty image would tilt the normals).
MONSTER_CORE = "NG_Shader_Monster"
MONSTER_NO_NORMAL = {"Normal Map (_N)": (0.5, 0.5, 0.0, 1.0), "Normal Map Alpha": 1.0}


def monster_nodes(ctx, material, name, template, planned):
    """The monster template's images that need a colour space their name does not say, and the flat normal
    when the JSON names no `_N`."""
    if template != routing.MONSTER or material.node_tree is None:
        return
    for node_name, space in MONSTER_COLORSPACES.items():
        image = getattr(material.node_tree.nodes.get(node_name), "image", None)
        if image is not None and image.colorspace_settings.name != space:
            textures.set_colorspace(image, space)
    if routing.MONSTER_NORMAL_NODE in planned:
        return
    from . import values
    core = values.group_node(material, MONSTER_CORE)
    if core is None:
        return
    for socket_name, value in MONSTER_NO_NORMAL.items():
        socket = core.inputs.get(socket_name)
        if socket is None:
            continue
        reroute.unlink(material.node_tree, socket)
        values.set_socket(socket, value)
    ctx.report.note("texture: %s names no normal map, so %s's normal inputs are unlinked and flat"
                    % (name, MONSTER_CORE))


def matcaps_srgb(material):
    """Whatever a `MatCapTex` node shows is sRGB, the template's own image
    included (it is Non-Color in the shader .blend; only this file's copy changes)."""
    node = material.node_tree.nodes.get(routing.MATCAP_NODE) if material.node_tree else None
    image = getattr(node, "image", None)
    if image is not None and image.colorspace_settings.name != textures.SRGB:
        textures.set_colorspace(image, textures.SRGB)
        return True
    return False


def clear_placeholders(ctx, plan):
    """Empty the nodes the plan says have not earned their placeholder.

    Only the old template ships with one (`Placeholder_ID.png` in `TypeMask`), so
    on every other template this finds an empty node and does nothing. Returns what was
    actually emptied, so the report can say that rather than "keeps its placeholder".
    """
    cleared = set()
    for name, node_name in plan.clear_local:
        material = ctx.materials.get(name)
        tree = material.node_tree if material is not None else None
        node = tree.nodes.get(node_name) if tree is not None else None
        if node is None or getattr(node, "image", None) is None:
            continue
        node.image = None
        cleared.add((name, node_name))
    return cleared


def report_plan(ctx, plan, cleared=()):
    """Report everything left on a placeholder."""
    for name, node, why, detail in plan.missing_local:
        what = "was emptied" if (name, node) in cleared else "keeps its placeholder"
        ctx.report.warn("texture", "%s: %s %s -- %s"
                                   % (name, node, what, "%s for %s" % (why, detail)
                                      if detail else why))
        if why == routing.NO_FILE:
            ctx.report.missing_file(detail.rsplit("/", 1)[-1], "%s %s" % (name, node))


def run(ctx):
    """Build the materials, then assign their textures."""
    build(ctx)
    assign(ctx)
    return ctx.materials


# ------------------------------------------------------------------------------ the record

# On every material Run Setup builds for a model: what it built, as JSON -- each node's unlinked input values (by
# identifier, with the input's name), a Value or RGB node's output value, and an image node's image name. Refresh
# Materials reads the difference from it as the user's hand edits.
BUILT_PROPERTY = "ww_built"
TOLERANCE = 1e-5
VALUE_NODES = ("VALUE", "RGB")
IMAGE_NODES = ("TEX_IMAGE", "TEX_ENVIRONMENT")


def plain_value(value):
    """A socket value as JSON can hold it, or None for one it cannot (a datablock, a closure)."""
    if isinstance(value, bpy.types.ID):
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    try:
        return [float(v) for v in value]
    except (TypeError, ValueError):
        return None


def animated_paths(tree):
    """The data paths keyed or driven on a node tree: their values are the animation's, not an edit."""
    data = getattr(tree, "animation_data", None)
    if data is None:
        return set()
    found = {curve.data_path for curve in data.drivers}
    if data.action is not None:
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
        found |= {curve.data_path for curve in (bag.fcurves if bag is not None else ())}
    return found


def socket_values(sockets, animated):
    found = {}
    for socket in sockets:
        if socket.is_linked or not hasattr(socket, "default_value"):
            continue
        if animated and socket.path_from_id("default_value") in animated:
            continue
        value = plain_value(socket.default_value)
        if value is not None:
            found[socket.identifier] = [socket.name, value]
    return found


def snapshot(material):
    """{node name: {"inputs": {identifier: [name, value]}, "outputs": ..., "image": name}} for the material's own
    nodes. A node inside a group is the group's, not the material's, so it is not read."""
    tree = material.node_tree if material is not None else None
    if tree is None:
        return {}
    animated = animated_paths(tree)
    nodes = {}
    for node in tree.nodes:
        entry = {"inputs": socket_values(node.inputs, animated)}
        if node.type in VALUE_NODES:
            entry["outputs"] = socket_values(node.outputs, animated)
        if node.type in IMAGE_NODES:
            entry["image"] = node.image.name if node.image is not None else ""
        nodes[node.name] = entry
    return nodes


def record(material):
    """Keep what `material` holds now as what was built."""
    import json
    material[BUILT_PROPERTY] = json.dumps(snapshot(material))


def built_by(ctx):
    """Every material the run built for the model: its body, outline, state and buff-state copies, and the copies
    its objects carry in a slot or a geometry-node input (distortion shells, overlays). Placed effects are left
    out: their materials are not rebuilt."""
    from ..core import modifiers
    from ..effects import placer
    found = []

    def add(material):
        if not isinstance(material, bpy.types.Material) or material in found:
            return
        try:
            built = SOURCE_PROPERTY in material
        except ReferenceError:          # removed later in the run (a duplicate copy the run cleaned up)
            return
        if built:
            found.append(material)

    for material in list((getattr(ctx, "materials", None) or {}).values()) \
            + list((getattr(ctx, "outlines", None) or {}).values()):
        add(material)
    armature = getattr(ctx, "armature", None)
    for obj in armature.children_recursive if armature is not None else ():
        if obj.get(placer.PLACED):
            continue
        for slot in obj.material_slots:
            add(slot.material)
        # Buff-state copies the part wears only while a state is on (a character part's custom-parameter copy).
        import json
        from ..states import controllers
        try:
            states = json.loads(obj.get(controllers.STATES_PROPERTY, "{}"))
        except ValueError:
            states = {}
        for entry in states.values():
            add(bpy.data.materials.get((entry or {}).get("material") or ""))
            add(bpy.data.materials.get((entry or {}).get("outline") or ""))
        for modifier in obj.modifiers:
            group = getattr(modifier, "node_group", None)
            if modifier.type != "NODES" or group is None:
                continue
            for item in group.interface.items_tree:
                if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" \
                        and item.socket_type == "NodeSocketMaterial":
                    add(modifiers.get_input(modifier, item.identifier))
    return found


def record_built(ctx):
    """The end of setup: every material built for the model keeps a record of what it was built with. Returns
    the materials recorded."""
    made = built_by(ctx)
    for material in made:
        record(material)
    return made


def same_value(first, second):
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(same_value(a, b) for a, b in zip(first, second))
    if isinstance(first, (bool, str)) or isinstance(second, (bool, str)):
        return first == second
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return abs(first - second) <= TOLERANCE * max(1.0, abs(first), abs(second))
    return first == second


def hand_edits(material):
    """What differs from the record, as [{node, kind, key, name, value}]: kind `input`, `output` or `image` is
    carried; `added`, `removed` and `linked` are reported, not carried. None for a material with no record."""
    import json
    raw = material.get(BUILT_PROPERTY)
    if not raw:
        return None
    try:
        built = json.loads(raw)
    except ValueError:
        return None
    now = snapshot(material)
    tree = material.node_tree
    edits = []
    for node_name, entry in built.items():
        current = now.get(node_name)
        if current is None:
            edits.append({"node": node_name, "kind": "removed"})
            continue
        for kind in ("inputs", "outputs"):
            for key, (name, value) in (entry.get(kind) or {}).items():
                held = (current.get(kind) or {}).get(key)
                if held is None:
                    node = tree.nodes.get(node_name)
                    if any(s.identifier == key and s.is_linked for s in getattr(node, kind, ())):
                        edits.append({"node": node_name, "kind": "linked", "key": key, "name": name})
                    continue
                if not same_value(held[1], value):
                    edits.append({"node": node_name, "kind": kind[:-1], "key": key, "name": name,
                                  "value": held[1]})
        if "image" in entry and current.get("image", "") != entry["image"]:
            edits.append({"node": node_name, "kind": "image", "value": current.get("image", "")})
    for node_name in now:
        if node_name not in built:
            edits.append({"node": node_name, "kind": "added"})
    return edits


def find_socket(sockets, key, name):
    """By identifier; else by name when exactly one socket has it."""
    found = next((s for s in sockets if s.identifier == key), None)
    if found is not None:
        return found
    named = [s for s in sockets if s.name == name]
    return named[0] if len(named) == 1 else None


def set_value(socket, value):
    current = socket.default_value
    if isinstance(value, list) and hasattr(current, "__len__") and not isinstance(current, str):
        socket.default_value = (list(value) + list(current)[len(value):])[:len(current)]
    else:
        socket.default_value = value


NOT_CARRIED = {
    "added": "a node added by hand is not carried",
    "removed": "a node deleted by hand is not deleted again",
    "linked": "a link made by hand is not carried",
}


def apply_edits(material, edits):
    """Put hand edits on `material` by node name and input. Returns [(edit, why)] for those that could not go
    on."""
    tree = material.node_tree
    left = []
    for edit in edits:
        kind = edit["kind"]
        if kind in NOT_CARRIED:
            left.append((edit, NOT_CARRIED[kind]))
            continue
        node = tree.nodes.get(edit["node"]) if tree is not None else None
        if node is None:
            left.append((edit, "the node is gone"))
            continue
        if kind == "image":
            image = bpy.data.images.get(edit["value"]) if edit["value"] else None
            if edit["value"] and image is None:
                left.append((edit, "the image %s is not in the file" % edit["value"]))
            elif hasattr(node, "image"):
                node.image = image
            else:
                left.append((edit, "the node holds no image any more"))
            continue
        socket = find_socket(node.inputs if kind == "input" else node.outputs, edit["key"], edit["name"])
        if socket is None or not hasattr(socket, "default_value"):
            left.append((edit, "the input %s is gone" % edit["name"]))
            continue
        if socket.is_linked:
            left.append((edit, "the input %s is linked now" % edit["name"]))
            continue
        try:
            set_value(socket, edit["value"])
        except (TypeError, ValueError, AttributeError) as error:
            left.append((edit, "the value does not fit the input %s (%s)" % (edit["name"], error)))
    return left
