"""Bone weights dropped before the outline: a small modifier just before `GN_Outlines`.

The outline shell is a copy of the deformed mesh, and the copy carries every attribute of it, the bone weights too:
one per bone, over 350 on a character's part. Once the armature has deformed the mesh nothing reads them (the outline
reads its colour, UV and fur-mask attributes, the light vectors their own), and copying them was about a fifth of what
the outline costs on every evaluation, paid again for each rendered view layer.

The modifier removes them by name pattern: a vertex group's leading letters (`Bip001LUpArmTwist1` -> `Bip*`), each
checked against every attribute the mesh keeps, so a pattern that would also match one (a UV map, `COL0`, an attribute
an earlier modifier stores) is replaced by the exact names. It is shown and hidden in the viewport with the outline
(Toggle Outlines), so playback without outlines does not pay for it.
"""

import hashlib
import re

import bpy

from ..core import naming

MODIFIER_NAME = "WW Drop Bone Weights"
GROUP_NAME = "WW_DropBoneWeights"
PATTERNS_PROPERTY = "ww_patterns"
LEADING = re.compile(r"^[A-Za-z]+")
WILDCARD, EXACT = "Wildcard", "Exact"
STORE_NODE = "GeometryNodeStoreNamedAttribute"
REST_POSITION = "rest_position"   # Object.add_rest_position_attribute's copy, read after the outline (OilPaint Coat)


def kept_names(obj, before):
    """Every attribute name the mesh keeps: its own (UV maps, colours, normals ...) and what the modifiers before the
    outline store (`before`)."""
    groups = {vg.name for vg in obj.vertex_groups}
    names = {a.name for a in obj.data.attributes if a.name not in groups}
    names |= {uv.name for uv in obj.data.uv_layers}
    names.add(REST_POSITION)    # never matched by a pattern, present or not
    for modifier in before:
        if modifier.type == "NODES" and modifier.node_group is not None:
            names |= stored_names(modifier.node_group, set())
    return names


def stored_names(group, seen):
    """The attribute names a node group (and the groups inside it) stores."""
    found = set()
    for node in group.nodes:
        if node.bl_idname == STORE_NODE and not node.inputs["Name"].is_linked:
            found.add(node.inputs["Name"].default_value)
        elif node.bl_idname == "GeometryNodeGroup" and node.node_tree and node.node_tree.name not in seen:
            seen.add(node.node_tree.name)
            found |= stored_names(node.node_tree, seen)
    return found


def patterns(obj, keep):
    """[(mode, pattern)] removing every vertex group of `obj` and nothing in `keep`."""
    by_prefix = {}
    for vg in obj.vertex_groups:
        match = LEADING.match(vg.name)
        by_prefix.setdefault(match.group(0) if match else vg.name, []).append(vg.name)
    found = []
    for prefix, names in sorted(by_prefix.items()):
        if any(name.startswith(prefix) for name in keep):
            found.extend((EXACT, name) for name in sorted(names))
        else:
            found.append((WILDCARD, prefix + "*"))
    return found


def group_for(found):
    """The node group removing `found`, made once per set of patterns and shared. Its name carries a digest of the
    patterns, so characters with other bones get their own group under its own name, never a `.001`."""
    key = "\n".join("%s %s" % pair for pair in found)
    name = "%s_%s" % (GROUP_NAME, hashlib.md5(key.encode("utf-8")).hexdigest()[:8])
    for group in bpy.data.node_groups:
        if naming.strip_suffix(group.name) == name and group.get(PATTERNS_PROPERTY) == key:
            return group
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group[PATTERNS_PROPERTY] = key
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = group.nodes.new("NodeGroupInput")
    out = group.nodes.new("NodeGroupOutput")
    last = source.outputs[0]
    for index, (mode, pattern) in enumerate(found):
        node = group.nodes.new("GeometryNodeRemoveAttribute")
        node.location = (200 * (index + 1), 0)
        node.inputs["Pattern Mode"].default_value = mode
        node.inputs["Name"].default_value = pattern
        group.links.new(last, node.inputs["Geometry"])
        last = node.outputs["Geometry"]
    out.location = (200 * (len(found) + 1), 0)
    group.links.new(last, out.inputs[0])
    return group


def add(obj, outline):
    """The modifier just before `outline` on `obj`, shown in the viewport as the outline is. None without weights."""
    if not obj.vertex_groups:
        return None
    index = list(obj.modifiers).index(outline)
    found = patterns(obj, kept_names(obj, list(obj.modifiers)[:index]))
    modifier = obj.modifiers.get(MODIFIER_NAME) or obj.modifiers.new(name=MODIFIER_NAME, type="NODES")
    modifier.node_group = group_for(found)
    at, before = list(obj.modifiers).index(modifier), list(obj.modifiers).index(outline)
    # Moving down shifts the outline up by one: the slot just before it is then one less.
    if at != before - 1:
        obj.modifiers.move(at, before if at > before else before - 1)
    modifier.show_viewport = outline.show_viewport
    modifier.show_render = outline.show_render
    return modifier


def follow(outline):
    """Show or hide the drop modifier of `outline`'s object in the viewport as the outline is."""
    obj = outline.id_data
    modifier = obj.modifiers.get(MODIFIER_NAME)
    if modifier is not None:
        modifier.show_viewport = outline.show_viewport
