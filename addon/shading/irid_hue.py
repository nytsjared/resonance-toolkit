"""`M_AdvancedEffect_IridHueShift`: the hue-shifting, unlit weapon sections (Knife, Knuckles, Sword, Scabbard, Device and
Gun weapons) on `WW_IridHueShift`, in a copy of the compendium's `WW_IridHueShift` template.

* Every free input of the `Hue shift` node goes back to its interface default (the master's defaults), then the
  chain over the master JSON's own defaults fills it by name. A four-number parameter fills `<name>` (x, y, z) and
  `<name> A` (w); a colour takes its RGB with alpha 1. The normal-map and second-layer switches come from the chain
  by name and are off when it does not name them.
* Images by parameter (`SLOTS`): the hue colour texture, the normal map, the second layer texture and the weapon
  mask. Colour space from each texture's own JSON, Linear, Repeat. A slot the material has no texture for stays empty.
* The sections are opaque, so the material is Dithered. Back faces are culled, for the
  camera and for shadows, unless the material is two-sided. The object casts shadows.
* The sun direction is read only when `NoH/NoVBlend` is above zero; the input stays unlinked otherwise, and is
  linked to the scene's light group when the chain asks for it.
* Material lookup goes by the full package path the model's JSON gives, never by the asset name: two weapons can
  carry an instance of the same name with different values.
"""

from ..core import json_read, naming
from . import routing

MASTER = "M_AdvancedEffect_IridHueShift"
TEMPLATE = routing.IRID_HUE
GROUP, NODE = "WW_IridHueShift", "IridHueShift"
# Fed by the template's own nodes or closures: the UV, the images, the tangent frame, the second layer's zones.
LINKED = ("HueShiftValues Texture", "UV", "Light Direction", "NormalMap", "Bitangent", "Second_RGB",
          "R_Noise_A_Mask")
# Set by the scene, not by the material: the second layer's own clock.
BLENDER_SIDE = ("Use Local Time", "Local Time")
# Texture parameter -> image node (the same name).
SLOTS = {"HueShiftValues": "HueShiftValues", "NormalMap": "NormalMap", "Second_RGB": "Second_RGB",
         "R_Noise_A_Mask": "R_Noise_A_Mask"}
LIGHT_INPUT, LIGHT_GROUP, LIGHT_OUTPUT = "Light Direction", "NdotL", "Pure Light Direction"
SUN_BLEND = "NoH/NoVBlend"
# The switches the artist reads back, with the value the legacy path has (off).
SWITCHES = ("UseNormalMap", "UseSecond")


# ---------------------------------------------------------------------- the chain

def group_node(material):
    if material is None or material.node_tree is None:
        return None
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def reset_inputs(node):
    """Every free input to its interface default."""
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" or not hasattr(item, "default_value"):
            continue
        socket = next((s for s in node.inputs if s.identifier == item.identifier), None)
        if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
            try:
                socket.default_value = item.default_value
            except (TypeError, ValueError, AttributeError):
                pass


def write_values(ctx, node, material_json, where):
    """Interface defaults, then the chain over the master's defaults by name. Returns (written, missed)."""
    from . import values
    reset_inputs(node)
    handled = set(LINKED) | set(BLENDER_SIDE)
    view = json_read.with_master_defaults(material_json)
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    if missed:
        ctx.report.warn("value", "%s: neither the chain nor the master names %s, so they keep the group's defaults"
                                 % (where, ", ".join(missed)))
    return written, missed


def sun_blend(material_json):
    """`NoH/NoVBlend` over the master's defaults."""
    view = json_read.with_master_defaults(material_json)
    return float(view.scalars.get(SUN_BLEND, 0.0) or 0.0)


# ---------------------------------------------------------------------- images and light

def images(ctx, material, material_json, root, where):
    """The slots' textures. Returns the slots filled."""
    from . import textures, weapon_sp
    filled = []
    for key, node_name in SLOTS.items():
        target = weapon_sp.image_node(material, node_name)
        if target is None:
            ctx.report.warn("texture", "%s has no %s node, so %s is not drawn" % (material.name, node_name, key))
            continue
        written, path, _master = weapon_sp.texture_for(material_json, key, root)
        if not written:
            target.image = None
            continue
        if path is None or not path.is_file():
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keeps the template's"
                                       % (where, key, routing.clean_stem(written), node_name))
            continue
        image = textures.load_image(path, ctx.report)
        if image is None:
            continue
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
        target.image = image
        target.interpolation = "Linear"
        target.extension = "REPEAT"
        filled.append(key)
    return filled


def link_light(ctx, material, node, material_json, where):
    """Link the scene's light direction into the group when the chain mixes in the sun term. Returns True when linked."""
    import bpy
    if sun_blend(material_json) == 0.0:
        return False
    socket = node.inputs.get(LIGHT_INPUT)
    if socket is None or socket.is_linked:
        return False
    group = naming.find(bpy.data.node_groups, LIGHT_GROUP)
    if group is None or not any(item.name == LIGHT_OUTPUT and getattr(item, "in_out", "") == "OUTPUT"
                                for item in group.interface.items_tree):
        ctx.report.warn("effect", "%s: the sun term is on but the scene light group is not in the file, so the "
                                  "light direction stays at the group's default" % where)
        return False
    tree = material.node_tree
    light = tree.nodes.new("ShaderNodeGroup")
    light.node_tree = group
    light.name = light.label = "Scene light"
    tree.links.new(light.outputs[LIGHT_OUTPUT], socket)
    return True


# ---------------------------------------------------------------------- settings and the object

def settings(material, two_sided):
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = not two_sided
    material.use_backface_culling_shadow = not two_sided


def prepare_object(obj):
    """The object casts shadows (the game's depth pass draws it)."""
    if obj is not None:
        obj.visible_shadow = True


def fill(ctx, material, material_json, obj=None, root=None, where=None):
    """A `WW_IridHueShift` copy from one material's chain: values, images, settings; the object, when given, casts
    shadows. Returns (inputs written, inputs missed)."""
    where = where or "%s/%s" % (material.name, NODE)
    node = group_node(material)
    if node is None:
        ctx.report.warn("material", "%s has no %s node, so it keeps the template's values" % (material.name, GROUP))
        return 0, 0
    root = root if root is not None else getattr(ctx, "export_root", None)
    written, missed = write_values(ctx, node, material_json, where)
    images(ctx, material, material_json, root, where)
    link_light(ctx, material, node, material_json, where)
    settings(material, json_read.two_sided(material_json))
    prepare_object(obj)
    return len(written), len(missed)


# ---------------------------------------------------------------------- model slots

def wants(material_json):
    return routing.is_irid_hue(material_json)


def prepare(ctx):
    """Stage 5 -- append `WW_IridHueShift` from the compendium, once, before the material stage copies it."""
    ctx.irid_hue_template = None
    if not any(wants(m) for m in (getattr(ctx, "json", None) or {}).values()):
        return None
    from . import heart
    ctx.irid_hue_template = heart.append_material(
        ctx, TEMPLATE, "material", "the M_AdvancedEffect_IridHueShift slots keep their imported materials")
    return ctx.irid_hue_template


def run(ctx):
    """Stage 6 -- every model material on `WW_IridHueShift`, filled from its chain. Returns the parts filled."""
    from ..importer import mesh_split
    done = []
    for name, material in (getattr(ctx, "materials", None) or {}).items():
        material_json = ctx.json.get(name)
        if material is None or not wants(material_json):
            continue
        obj = mesh_split.object_for(ctx, name)
        fill(ctx, material, material_json, obj, ctx.export_root)
        done.append(routing.part_of(name) or name)
    if done:
        ctx.report.note("material: %s on %s, from %s" % (MASTER, ", ".join(done), TEMPLATE))
    return done
