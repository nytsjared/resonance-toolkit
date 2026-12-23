"""One material for the placed renderers whose own copies differ only in their particle values.

A sprite on a timeline gets a material copy of its own, because its colour and alpha are keyed over its life, and each
copy also holds its particle's own values (a random spawn colour, a size, a dynamic parameter). Each copy is evaluated
on every frame in every depsgraph that holds the object (keyed visibility keeps hidden objects in it), about 2 MB per
copy per depsgraph, so a clip with a few hundred sprites holds well over a gigabyte in copies.

`share(objects)` runs after the keys have moved onto the objects (`effect_blocks.materials_to_attributes`). It sorts
the own copies worn by `objects` by their shape: everything a render reads except the float, colour and vector values
on the top-level group nodes' free inputs. Copies of one shape become one material:
- every such input whose value differs between the copies reads an object attribute (`effect_blocks.wire_attribute`),
  and each object gets its copy's value as a constant property;
- the first copy by name stays, the others are remapped to it and removed;
- what the Unkey Effects operator needs (each copy's values over age) moves to the objects.

The look stays exact: each object's material reads the same values it read before, from its attributes. A colour's
alpha, integer and boolean inputs, and anything else outside those values stay part of the shape, so copies that
differ there keep their own material. A copy whose tree still holds an animation, or one worn by an object with more
than one material slot or by an object outside `objects`, is left alone.
"""

import bpy

from . import effect_keys, effect_materials, sprites

SHARED = "ww_shared_material"      # on a shared copy: its particle values are on its objects' attributes
OBJECT_AGES = "ww_particle_ages"   # on an object of a shared copy: the copy's values over age (effect_keys.STORED)
PER_COPY = (effect_materials.PARTICLE_PROPERTY, effect_keys.STORED)    # bookkeeping that names one copy's values
ATTRIBUTABLE = ("VALUE", "RGBA", "VECTOR")

SKIP_PROPS = {"rna_type", "name", "name_full", "original", "users", "use_fake_user", "use_extra_user", "is_embedded_data",
              "is_missing", "is_runtime_data", "is_evaluated", "tag", "is_library_indirect", "library", "library_weak_reference",
              "asset_data", "override_library", "preview", "session_uid", "id_type", "is_editmode", "location",
              "location_absolute", "width", "height", "dimensions", "select", "show_options", "show_preview", "hide",
              "show_texture", "label_size", "bl_idname", "bl_label", "bl_description", "bl_icon", "bl_static_type",
              "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default", "bl_height_min", "bl_height_max",
              "internal_links", "warning_propagation", "color", "use_custom_color", "color_tag", "parent",
              "is_active_output", "id_data"}
_props_cache = {}
FREE = "<free>"                     # a value left out of the shape


def _props(rna):
    """The simple and pointer properties worth comparing on one RNA type, read once per type."""
    found = _props_cache.get(rna.identifier)
    if found is None:
        found = [(p.identifier, p.type == "POINTER") for p in rna.properties
                 if p.identifier not in SKIP_PROPS and p.type in ("BOOLEAN", "INT", "FLOAT", "STRING", "ENUM", "POINTER")]
        _props_cache[rna.identifier] = found
    return found


def _value(value):
    if isinstance(value, bpy.types.ID):
        return ("ID", value.name, value.library.filepath if value.library else None)
    if isinstance(value, bpy.types.bpy_struct):
        return None
    if hasattr(value, "__len__") and not isinstance(value, str):
        try:
            return tuple(_value(v) for v in value)
        except TypeError:
            return None
    if isinstance(value, float):
        return round(value, 6)
    return value


def _struct(owner, depth=0):
    """`owner`'s properties; a nested settings struct (a texture node's image user, its mapping) one level down."""
    out = []
    for name, pointer in _props(owner.bl_rna):
        try:
            value = getattr(owner, name)
        except (AttributeError, RuntimeError):
            continue
        if pointer and value is not None and not isinstance(value, bpy.types.ID):
            if depth == 0:
                out.append((name, _struct(value, 1)))
            continue
        out.append((name, _value(value)))
    return tuple(out)


def _custom(holder, skip=()):
    out = []
    for key in holder.keys():
        if key in skip:
            continue
        value = holder[key]
        out.append((key, repr(value.to_dict()) if hasattr(value, "to_dict") else _value(value)))
    return tuple(sorted(out))


def _free(node, socket):
    """The input's value, or FREE when it may differ between copies of one shape: a free float / colour / vector input
    of a top-level group node (a colour's alpha stays: an attribute carries only red, green and blue), and a wired
    attribute's own value, which no object of the copy reads."""
    from ..animation import effect_blocks
    value = _value(socket.default_value) if hasattr(socket, "default_value") else None
    if node.get(effect_blocks.ATTR_TAG) and node.type == "MIX" or node.type == "GROUP" and socket.type in ATTRIBUTABLE:
        # A colour mix keeps its first input's alpha: that part stays the material's own.
        return (FREE, value[3]) if socket.type == "RGBA" else FREE
    return value


def _tree(tree):
    nodes = []
    for node in sorted(tree.nodes, key=lambda n: n.name):
        inputs = tuple((s.identifier, _free(node, s)) for s in node.inputs if not s.is_linked)
        nodes.append((node.name, node.bl_idname, _struct(node), _custom(node), inputs))
    links = tuple(sorted((link.from_node.name, link.from_socket.identifier, link.to_node.name,
                          link.to_socket.identifier, link.is_muted) for link in tree.links))
    return tuple(nodes), links


def _animated(holder):
    data = holder.animation_data
    return data is not None and (data.action is not None or len(data.nla_tracks) or len(data.drivers))


def keyed_inputs(tree):
    """[(F-curve, socket)] of the tree's own keys when every one keys a free float / colour / vector input of a
    top-level group node (what an object attribute can carry: not a colour's alpha); [] with no keys; None
    otherwise."""
    data = tree.animation_data
    if data is None:
        return []
    if len(data.nla_tracks) or len(data.drivers):
        return None
    if data.action is None:
        return []
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    found = []
    for curve in (bag.fcurves if bag is not None else []):
        if not curve.data_path.endswith(".default_value"):
            return None
        try:
            socket = tree.path_resolve(curve.data_path.rsplit(".", 1)[0])
        except ValueError:
            return None
        if socket.node.type != "GROUP" or socket.is_linked or socket.type not in ATTRIBUTABLE                 or socket.type == "RGBA" and curve.array_index > 2:
            return None
        found.append((curve, socket))
    return found


def shape(material):
    """Everything a render reads from `material` but its free particle values and the keys on them, as a hashable
    value; None when the copy cannot be shared."""
    tree = material.node_tree
    if tree is None or _animated(material):
        return None
    keyed = keyed_inputs(tree)
    if keyed is None:
        return None
    paths = tuple(sorted((c.data_path, c.array_index) for c, _s in keyed))
    return (_struct(material), _custom(material, PER_COPY), _tree(tree), paths)


def _differing(copies):
    """[(node name, input identifier)] of the free group inputs whose values differ between `copies`."""
    first = copies[0].node_tree
    found = []
    for node in first.nodes:
        if node.type != "GROUP":
            continue
        for index, socket in enumerate(node.inputs):
            if socket.is_linked or socket.type not in ATTRIBUTABLE:
                continue
            value = _value(socket.default_value)
            for other in copies[1:]:
                twin = other.node_tree.nodes[node.name].inputs[index]
                if _value(twin.default_value) != value:
                    found.append((node.name, socket.identifier))
                    break
    return found


def _users(copies, objects):
    """{copy: [its objects]} when every user of every copy is an object of `objects` with one material slot."""
    found = {c: [] for c in copies}
    holders = {c: set() for c in copies}            # what holds the slot: the object or its mesh
    for obj in objects:
        slots = getattr(obj, "material_slots", [])
        for slot in slots:
            if slot.material in found:
                if len(slots) != 1:
                    return None
                found[slot.material].append(obj)
                holders[slot.material].add(obj if slot.link == "OBJECT" else obj.data)
    for copy in copies:
        if copy.users != len(holders[copy]):
            return None
    return found


def share(objects):
    """Give every group of own copies of one shape worn by `objects` one material. Returns (copies before, copies
    after, input curves moved onto the objects)."""
    from ..animation import effect_blocks
    objects = list(objects)
    copies = {}
    for obj in objects:
        for slot in getattr(obj, "material_slots", []):
            material = slot.material
            if material is not None and material.get(sprites.OWN_PROPERTY) and material.library is None \
                    and not material.get(SHARED):
                copies[material.name] = material
    groups = {}
    for material in copies.values():
        key = shape(material)
        if key is not None:
            groups.setdefault(key, []).append(material)
    gone, actions, curves = [], [], 0
    for found in groups.values():
        if len(found) < 2:
            continue
        users = _users(found, objects)
        if users is None:
            continue
        found.sort(key=lambda m: (len(m.name), m.name))
        keep = found[0]
        tree = keep.node_tree
        wired = effect_blocks.wired_of(tree)
        # The keys first: each copy's curves onto its objects, the input wired once on the shared copy.
        for copy in found:
            for curve, socket in keyed_inputs(copy.node_tree):
                name = effect_blocks.attribute_name(socket.node, socket)
                effect_blocks.curve_to_objects(curve, socket, name, users[copy])
                curves += 1
        for _curve, socket in keyed_inputs(tree):
            node = tree.nodes[socket.node.name]
            effect_blocks.wire_attribute(tree, node, socket, effect_blocks.attribute_name(node, socket), wired)
        for copy in found:
            data = copy.node_tree.animation_data
            if data is not None and data.action is not None:
                actions.append(data.action)
                data.action = None
        differing = _differing(found)
        for node_name, identifier in differing:
            node = tree.nodes[node_name]
            socket = next(s for s in node.inputs if s.identifier == identifier)
            name = effect_blocks.attribute_name(node, socket)
            for copy in found:
                twin = next(s for s in copy.node_tree.nodes[node_name].inputs if s.identifier == identifier)
                value = list(twin.default_value)[:3] if hasattr(twin.default_value, "__len__") \
                    else float(twin.default_value)
                for obj in users[copy]:
                    if name not in obj:
                        obj[name] = value
            effect_blocks.wire_attribute(tree, node, socket, name, wired)
        for copy in found:
            for obj in users[copy]:
                obj[effect_blocks.ATTR_ON] = 1.0
                if copy.get(effect_keys.STORED):
                    obj[OBJECT_AGES] = copy[effect_keys.STORED]
        for prop in PER_COPY:
            if prop in keep:
                del keep[prop]
        keep[SHARED] = True
        for other in found[1:]:
            # The one slot of each user (`_users`), set directly: `user_remap` and a removal each walk the whole file.
            for obj in users[other]:
                obj.material_slots[0].material = keep
            gone.append(other)
    if gone:
        bpy.data.batch_remove(gone)
    actions = [a for a in {a.as_pointer(): a for a in actions}.values() if a.users == 0]
    if actions:
        bpy.data.batch_remove(actions)
    return len(copies), len(copies) - len(gone), curves
