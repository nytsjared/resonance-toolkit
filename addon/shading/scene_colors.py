"""The scene's colours: ambient, shadow, light and rim tint, global or per character, set from the panel.

The shader's materials carry these colours as plain inputs on their main group. A value on a node, changed, makes
EEVEE rebuild every material that holds it (about a second per change with two characters in the viewport); a
custom property read by an Attribute node does not (under 0.1 s). So every material gets one shared group,
`WW_SceneColors`, that gives each colour as:

* the character's own colour when its objects carry the property (`ww_color_shadow` ... on each mesh, read as an
  Object attribute);
* else the scene's colour when the scene carries it (read as a View Layer attribute);
* else the material's own value, kept on the group node's input, so a file without the properties looks as built.

A property is stored with alpha 1 and a missing one reads as 0, so the attribute's alpha chooses. The group holds no
value of its own, so a colour change never rebuilds a material.

Effects take their light from the scene too: no effect carries a light value of its own. An effect group's
`SceneLightColor` (the light tint of `NG_ES_LightTint`, the foliage subsurface) reads `Light Color`; the foliage
backlight's `Rim Tint` reads `Rim Tint`. An effect's own value is never kept: without a property it reads white,
which leaves the tint an exact identity.
"""

import bpy

from ..core import naming

GROUP = "WW_SceneColors"
COLORS = ("ambient", "shadow", "light", "rim")
LABELS = {"ambient": "Ambient Color", "shadow": "Shadow Color", "light": "Light Color", "rim": "Rim Tint"}
INPUTS = {"Ambient Color": "ambient", "Shadow Color": "shadow", "Light Color": "light", "Rim Tint": "rim",
          "RimTint": "rim", "SceneLightColor": "light"}   # the inputs the colours reach, by the groups' own names
# Effect inputs: the scene's colour or white, never the material's own value (no light placeholder).
NEUTRAL_INPUTS = ("SceneLightColor",)
WHITE = (1.0, 1.0, 1.0, 1.0)
PREFIX = "ww_color_"                # + the colour: the property on the scene and on a character's meshes
WORLD = "ww_colors_world"           # on the armature: its colours follow the map's weather (they sit on its meshes too)


def prop_name(color):
    return PREFIX + color


# ---------------------------------------------------------------------- the group

def group():
    """`WW_SceneColors`, built once per file: each colour from the objects', else the scene's, else the default."""
    found = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == GROUP
                  and g.bl_idname == "ShaderNodeTree"), None)
    if found is not None:
        return found
    tree = bpy.data.node_groups.new(GROUP, "ShaderNodeTree")
    for color in COLORS:
        socket = tree.interface.new_socket(LABELS[color], in_out="INPUT", socket_type="NodeSocketColor")
        socket.default_value = (1.0, 1.0, 1.0, 1.0)
    for color in COLORS:
        tree.interface.new_socket(LABELS[color], in_out="OUTPUT", socket_type="NodeSocketColor")
    inputs = tree.nodes.new("NodeGroupInput")
    outputs = tree.nodes.new("NodeGroupOutput")
    inputs.location, outputs.location = (-700, 0), (500, 0)
    for row, color in enumerate(COLORS):
        y = -row * 300
        scene = tree.nodes.new("ShaderNodeAttribute")
        scene.attribute_type, scene.attribute_name = "VIEW_LAYER", prop_name(color)
        scene.location = (-450, y + 80)
        own = tree.nodes.new("ShaderNodeAttribute")
        own.attribute_type, own.attribute_name = "OBJECT", prop_name(color)
        own.location = (-450, y - 100)
        global_mix = mix(tree, (-150, y))
        tree.links.new(scene.outputs["Alpha"], global_mix.inputs["Factor"])
        tree.links.new(inputs.outputs[LABELS[color]], global_mix.inputs["A"])
        tree.links.new(scene.outputs["Color"], global_mix.inputs["B"])
        own_mix = mix(tree, (150, y))
        tree.links.new(own.outputs["Alpha"], own_mix.inputs["Factor"])
        tree.links.new(global_mix.outputs["Result"], own_mix.inputs["A"])
        tree.links.new(own.outputs["Color"], own_mix.inputs["B"])
        tree.links.new(own_mix.outputs["Result"], outputs.inputs[LABELS[color]])
    return tree


def mix(tree, location):
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.clamp_factor = True
    node.location = location
    return node


# ---------------------------------------------------------------------- the materials

def targets(material):
    """[(input, colour)] of the material's top-level groups that a colour reaches and nothing feeds yet."""
    return tree_targets(material.node_tree if material is not None else None)


def tree_targets(tree):
    found = []
    if tree is None:
        return found
    for node in tree.nodes:
        if node.type != "GROUP" or node.node_tree is None or naming.strip_suffix(node.node_tree.name) == GROUP:
            continue
        for socket in node.inputs:
            color = INPUTS.get(socket.name)
            if color is not None and not socket.is_linked and socket.type == "RGBA":
                found.append((socket, color))
    return found


def colors_node(material):
    return next((n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == GROUP), None) if material.node_tree else None


def wire(material):
    """Feed the material's colour inputs from `WW_SceneColors`, its own values kept as the group's defaults (an
    effect's `SceneLightColor`: white). Returns the inputs wired (0 when there were none, or all are wired already)."""
    if material is None:
        return 0
    return wire_tree(material.node_tree)


def wire_tree(tree):
    """`wire` on a material's node tree (the fill passes hold the tree, not the material)."""
    found = tree_targets(tree)
    if not found:
        return 0
    node = next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == GROUP), None)
    if node is None:
        node = tree.nodes.new("ShaderNodeGroup")
        node.node_tree = group()
        node.label = "Scene Colors"
        first = found[0][0].node
        node.location = (first.location.x - 300, first.location.y + 200)
    for socket, color in found:
        node.inputs[LABELS[color]].default_value = WHITE if socket.name in NEUTRAL_INPUTS else socket.default_value
        tree.links.new(node.outputs[LABELS[color]], socket)
    return len(found)


def run(ctx):
    """Every material the setup built, outline copies included."""
    done = 0
    for material in list((getattr(ctx, "materials", None) or {}).values()) + \
            list((getattr(ctx, "outlines", None) or {}).values()):
        done += wire(material)
    if done:
        ctx.report.note("setup: %d colour input(s) read the scene's and the character's colours (%s)" % (done, GROUP))
    return done


def wire_character(armature):
    """After a material swap or refill: every material on the character's meshes wired again."""
    if armature is None:
        return
    seen = set()
    for obj in armature.children_recursive:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material is not None and slot.material.name not in seen:
                seen.add(slot.material.name)
                wire(slot.material)
        for modifier in getattr(obj, "modifiers", ()):
            if modifier.type == "NODES":
                for item in (modifier.node_group.interface.items_tree if modifier.node_group else ()):
                    if getattr(item, "socket_type", "") == "NodeSocketMaterial" and item.in_out == "INPUT":
                        from ..core import modifiers
                        material = modifiers.get_input(modifier, item.identifier)
                        if isinstance(material, bpy.types.Material) and material.name not in seen:
                            seen.add(material.name)
                            wire(material)


# ---------------------------------------------------------------------- the values

def default(color):
    """The colour a material shows without any property: the first wired material's own value, else white."""
    for material in bpy.data.materials:
        node = colors_node(material) if material.node_tree is not None else None
        if node is not None and node.outputs[LABELS[color]].is_linked:
            return tuple(node.inputs[LABELS[color]].default_value)
    return (1.0, 1.0, 1.0, 1.0)


def scene_color(scene, color):
    value = scene.get(prop_name(color))
    return tuple(value) if value is not None else default(color)


def set_scene_color(scene, color, value):
    scene[prop_name(color)] = (value[0], value[1], value[2], 1.0)
    scene.update_tag()              # a custom property alone does not make the viewport read it again


def meshes(armature):
    """The character's meshes and its see-through copies (which read the same per-object colours)."""
    if armature is None:
        return []
    from . import see_through
    return [o for o in armature.children_recursive if o.type == "MESH"] + see_through.copies_of(armature)


def has_own(armature):
    """The character keeps colours of its own (not those its World option writes)."""
    if armature is not None and armature.get(WORLD):
        return False
    return any(prop_name(c) in o for o in meshes(armature) for c in COLORS)


def own_color(armature, color, scene):
    for obj in meshes(armature):
        if prop_name(color) in obj:
            return tuple(obj[prop_name(color)])
    return scene_color(scene, color)


def set_own_color(armature, color, value):
    for obj in meshes(armature):
        obj[prop_name(color)] = (value[0], value[1], value[2], 1.0)
        obj.update_tag()


def set_own(armature, on, scene):
    """Own colours on: the character's meshes take the scene's colours as their own, to change from there. Off: the
    properties go, and the character follows the scene again."""
    for obj in meshes(armature):
        for color in COLORS:
            if on:
                if prop_name(color) not in obj:
                    value = scene_color(scene, color)
                    obj[prop_name(color)] = (value[0], value[1], value[2], 1.0)
            elif prop_name(color) in obj:
                del obj[prop_name(color)]
        obj.update_tag()


def has_rim(armature):
    """The character's materials take a rim tint (a monster's)."""
    for obj in meshes(armature):
        for slot in obj.material_slots:
            node = colors_node(slot.material) if slot.material is not None else None
            if node is not None and node.outputs[LABELS["rim"]].is_linked:
                return True
    return False
