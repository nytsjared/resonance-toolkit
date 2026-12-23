"""The face's look, set from the panel: a custom face shadow (one of the shader's atlas shadows) and the blush.

These are the user's choice: no game material sets them. They go on the character's Face and Eye materials (the eyes
take the face's shadow so the two match; only the face has the blush), on every top-level group node that has the
input. The panel reads the values back from the materials, so it always shows what is there, and the values set are
kept on the armature (`ww_face_look`) so a material swap (a look, a buff, damage, Refresh Materials) puts them back.

The choices come from the shader itself: the shadow's numbers from the type input's own range, the blush types from
its menu.
"""

import json

from ..core import naming
from . import materials, routing

SHADOW = "UseFaceShadowAtlas"
SHADOW_TYPE = "FaceShadowAtlasType"
BLUSH_TYPE = "FaceBlushType"
BLUSH = "FaceBlushIntensity"
INPUTS = (SHADOW, SHADOW_TYPE, BLUSH_TYPE, BLUSH)
KINDS = ("Face", "Eye")
STORED = "ww_face_look"             # on the armature: {input: value} as set from the panel


def face_materials(armature):
    """The character's Face and Eye materials, once each."""
    found = []
    if armature is None:
        return found
    for obj in armature.children_recursive:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material in found or material.node_tree is None:
                continue
            source = material.get(materials.SOURCE_PROPERTY)
            if source and routing.part_kind(naming.strip_suffix(source)) in KINDS:
                found.append(material)
    from . import see_through
    for material in see_through.copy_materials(armature):
        if material not in found and material.node_tree is not None:
            found.append(material)       # the see-through copies take the same writes as the face and eyes
    return found


def sockets(armature, name):
    """[(group node, input)] for every unlinked input `name` on the face materials' top-level groups."""
    found = []
    for material in face_materials(armature):
        for node in material.node_tree.nodes:
            if node.type != "GROUP" or node.node_tree is None:
                continue
            socket = node.inputs.get(name)
            if socket is not None and not socket.is_linked:
                found.append((node, socket))
    return found


def applies(armature):
    """The character has a face shadow or a blush to set."""
    return bool(sockets(armature, SHADOW) or sockets(armature, BLUSH))


def has_blush(armature):
    return bool(sockets(armature, BLUSH))


def value(armature, name, default):
    """The input's value on the first face material that has it."""
    found = sockets(armature, name)
    return found[0][1].default_value if found else default


def stored(armature):
    try:
        return dict(json.loads(armature.get(STORED, "{}")))
    except (TypeError, ValueError):
        return {}


def write(armature, name, new):
    for _node, socket in sockets(armature, name):
        socket.default_value = new


def set_value(armature, name, new):
    """Write the input on every face material and keep it for the next material swap."""
    write(armature, name, new)
    kept = stored(armature)
    kept[name] = new
    armature[STORED] = json.dumps(kept)


def reapply(armature):
    """After a material swap or refill: the values set from the panel again."""
    if armature is None or STORED not in armature:
        return
    for name, new in stored(armature).items():
        write(armature, name, new)


def shadow_range(armature):
    """(lowest, highest) shadow number: the type input's own range in the shader, or None."""
    for node, _socket in sockets(armature, SHADOW_TYPE):
        item = next((i for i in node.node_tree.interface.items_tree if i.item_type == "SOCKET"
                     and i.in_out == "INPUT" and i.name == SHADOW_TYPE), None)
        if item is not None and hasattr(item, "min_value"):
            return int(round(item.min_value)), int(round(item.max_value))
    return None


def menu_items(tree, name, depth=0):
    """The items of the Menu Switch a group's menu input `name` reaches, through nested groups, or []. A menu input
    lists no items of its own: they are the switch's."""
    if tree is None or depth > 6:
        return []
    for link in tree.links:
        if link.from_node.type != "GROUP_INPUT" or link.from_socket.name != name:
            continue
        target = link.to_node
        if target.type == "MENU_SWITCH":
            return [item.name for item in target.enum_definition.enum_items]
        if target.type == "GROUP":
            found = menu_items(target.node_tree, link.to_socket.name, depth + 1)
            if found:
                return found
    return []


def blush_types(armature):
    """The blush menu's items, as the shader names them (`Blush Type 1`, ...)."""
    found = sockets(armature, BLUSH_TYPE)
    return menu_items(found[0][0].node_tree, BLUSH_TYPE) if found else []
