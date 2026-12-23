"""`M_Jaeger_Com`: the mech's armour, swords and thruster on a copy of the compendium's `WW_Shader_Jaeger` template.

The template is the vehicle shader with a four-colour dye in front of its colour picture and a glow behind it, so
`motor.fill` does the shader's values and images and this module adds what the mech has on top:

* the dye mask (`DyeIDMask`, linear, real alpha) and the four dye colours, one per paint zone;
* the glow group's own copies of the values the glow reads;
* `ID_Mask` is the mech's colour mask picture here, so it is read as colour, not as data.
"""

from . import routing

MASTER = "M_Jaeger_Com"
TEMPLATE = routing.JAEGER
DYE_NODE, GLOW_NODE, MASK_NODE = "NG_JaegerDye", "NG_JaegerGlow", "DyeIDMask"
SHADER_NODE = "NG_Shader_Motor"
DYE_COLORS = tuple("%d_DyeColor" % i for i in range(4))
DYE_MASK = "DyeIDMask"
WHITE = (1.0, 1.0, 1.0, 1.0)
# Values the glow group reads: it keeps its own copy beside the shader's.
GLOW_VALUES = ("UseAlphaBlendMode", "Use_MotorDecal", "EmissionColor", "Main_EmissionPower", "EmissionMaskMin",
               "EmissionMaskMax")


def wants(material_json):
    return routing.is_jaeger(material_json)


def node_of(material, name):
    if material is None or material.node_tree is None:
        return None
    return material.node_tree.nodes.get(name)


def write_dye(material, colors):
    """Set the four paint-zone colours (RGB or RGBA, linear). `colors` None or short entries leave white."""
    node = node_of(material, DYE_NODE)
    if node is None:
        return False
    for i, name in enumerate(DYE_COLORS):
        value = (colors[i] if colors is not None and i < len(colors) and colors[i] is not None else WHITE)
        if len(value) == 3:
            value = tuple(value) + (1.0,)
        if name in node.inputs:
            node.inputs[name].default_value = tuple(value)
    return True


def read_dye(material):
    """[four RGBA tuples] now on the material, or None without the dye group."""
    node = node_of(material, DYE_NODE)
    if node is None:
        return None
    return [tuple(node.inputs[n].default_value) if n in node.inputs else WHITE for n in DYE_COLORS]


def link_dye(material):
    """The shader's base colour from the dye group again: `motor.fill` links the colour picture straight to the
    shader, which leaves the paint without any effect. True when the dye feeds the shader."""
    dye, shader = node_of(material, DYE_NODE), node_of(material, SHADER_NODE)
    if dye is None or shader is None:
        return False
    material.node_tree.links.new(dye.outputs["Color"], shader.inputs["MainTex"])
    return True


def dye_images(ctx, material, material_json, root, where):
    """The dye mask picture (linear, its alpha is the fourth zone), and `ID_Mask` read as colour."""
    from . import motor, textures
    target = motor.image_node(material, MASK_NODE)
    written, path, _master = motor.texture_for(material_json, DYE_MASK, root)
    if target is not None:
        image = textures.load_image(path, ctx.report) if path is not None and path.is_file() else None
        if image is None:
            target.image = None         # no mask: the dye is the identity
            if written:
                ctx.report.warn("texture", "%s: no file for %s (%s), so the dye does nothing"
                                           % (where, DYE_MASK, routing.clean_stem(written)))
        else:
            textures.set_colorspace(image, "Non-Color")
            textures.set_alpha_mode(image, "CHANNEL_PACKED")
            target.image = image
    ids = motor.image_node(material, "ID_Mask")
    if ids is not None and ids.image is not None:
        textures.set_colorspace(ids.image, "sRGB")


def glow_values(ctx, material, material_json, where):
    """The glow group's own copies of the values it reads, by name."""
    from ..core import json_read
    from . import values
    node = node_of(material, GLOW_NODE)
    if node is None:
        return
    view = json_read.with_master_defaults(material_json)
    skip = {s.name for s in node.inputs if s.name not in GLOW_VALUES}
    values.write_matches(node, view, skip, report=ctx.report, where="%s/%s" % (where, GLOW_NODE))


def dye_values(ctx, material, material_json, where):
    from ..core import json_read
    from . import values
    node = node_of(material, DYE_NODE)
    if node is None:
        ctx.report.warn("material", "%s has no %s node, so it keeps the template's dye" % (material.name, DYE_NODE))
        return
    view = json_read.with_master_defaults(material_json)
    skip = {s.name for s in node.inputs if s.name not in DYE_COLORS}
    values.write_matches(node, view, skip, report=ctx.report, where="%s/%s" % (where, DYE_NODE))


def fill(ctx, material, material_json, obj=None, root=None, where=None, scene=None):
    """A `WW_Shader_Jaeger` copy from one material's chain. Returns (inputs written, inputs missed)."""
    from . import motor
    where = where or material.name
    root = root if root is not None else getattr(ctx, "export_root", None)
    result = motor.fill(ctx, material, material_json, obj, root, where, scene)
    link_dye(material)
    dye_values(ctx, material, material_json, where)
    glow_values(ctx, material, material_json, where)
    dye_images(ctx, material, material_json, root, where)
    return result


def prepare(ctx):
    """Stage 5 -- append `WW_Shader_Jaeger` from the compendium, once, when a mech material is in the model."""
    ctx.jaeger_template = None
    if not any(wants(m) for m in (getattr(ctx, "json", None) or {}).values()):
        return None
    from . import heart
    ctx.jaeger_template = heart.append_material(
        ctx, TEMPLATE, "material", "the %s slots keep their imported materials" % MASTER)
    return ctx.jaeger_template


def run(ctx):
    """Stage 6 -- every mech material filled from its chain. Returns the parts filled."""
    from ..importer import mesh_split
    done = []
    for name, material in (getattr(ctx, "materials", None) or {}).items():
        material_json = ctx.json.get(name)
        if material is None or not wants(material_json):
            continue
        fill(ctx, material, material_json, mesh_split.object_for(ctx, name), ctx.export_root)
        done.append(routing.part_of(name) or name)
    if done:
        ctx.report.note("material: %s on %s, from %s" % (MASTER, ", ".join(done), TEMPLATE))
    return done
