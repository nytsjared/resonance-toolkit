"""`M_Motor_Com`: bike frames, bike wraps and the bike props on `NG_Shader_Motor`, in a copy of the compendium's
`WW_Shader_Motor` template.

One fill serves every place the master is drawn: a vehicle's own slots at import (`prepare` and `run`, from the
pipeline), a wrap picked for a part later (`vehicle/wraps.py`), and any other caller that holds a copy of the
template and a material's JSON (`fill`).

* Every free input of the group goes back to its interface default, then the switches, then the chain over the
  master JSON's own defaults by name. A four-number parameter fills `<name>` (x, y, z) and `<name> A` (w). The
  derived values (squared roughness, the sparkle edges, the rim bias) are worked out inside the group, so every
  input takes the JSON value as it is.
* Switches: the chain's statics; one the chain does not name keeps the master's default (`SWITCH_DEFAULTS`).
  `UseEffectMaterial` gates `UseRim` and `UseSecond`; the static component mask `EffectMaskChannel` picks the
  channel. `UseELayer` stays off (a material controller turns the E-layer on while the game runs, the chain never
  does) and the E-layer inputs keep their defaults. `UseEnvLights` is on.
* Images by parameter. The six mesh slots (`MESH_SLOTS`) hold the chain's texture; one the chain leaves unset gets
  no image and its links to the group are removed, so the input's own default acts: those defaults are the
  master's default textures (a 1x1 colour each). The closure slots (`CLOSURE_SLOTS`) load the chain's texture, else
  the master's default texture from the export. The shadow LUT fills the four LUT taps, Closest. The cube map is
  the export's atlas beside the cube, Closest and Extend. `E_Tex` stays empty.
* Colour space: fixed per slot where the master fixes it (`FIXED_COLORSPACE`), else from the texture's own JSON.
* `HalfFOV`: the scene camera's horizontal half angle in degrees, when the scene has a camera.
* Dithered, back faces culled for the camera and for shadows unless the material is two-sided.
"""

from ..core import json_read, naming
from . import routing, textures
from ..core import reroute

MASTER = "M_Motor_Com"
TEMPLATE = routing.MOTOR
GROUP = NODE = "NG_Shader_Motor"
# A switch the chain does not name holds the master's value: off for `UseCarPaintMask` (the ice cat names it not,
# turns car paint on, and draws the scalar-squared mask), on for `UseAutoShadowColor`.
SWITCH_DEFAULTS = {"UseNormalTexture_Base": False, "Use_CrystalMetal": False, "UsePBRMask": False, "UseMatCap": False,
                   "UseAOMAP": False, "UseCarPaint": False, "UseCarPaintMask": False, "UseCarPaintMask_Base": False,
                   "Use_HueShift": False, "UseAutoShadowColor": True, "UseBreathLight": False,
                   "UseEffectMaterial": False, "UseRim": False, "UseSecond": False, "UseSparkle": False,
                   "UseDecalFlowLight": False}
E_LAYER, ENV_LIGHTS, HALF_FOV = "UseELayer", "UseEnvLights", "HalfFOV"
# The artist's controls on the group: no game material names them, they keep their defaults.
ARTIST = ("AmbientBlend", "EnvIntensity", "EnvLiftShadow", "EnvSharpness", "EnvToonThreshold", "EnvSpecIntensity")
MASK_CHANNEL = "EffectMaskChannel"
MASK_DEFAULT = (0.0, 0.0, 0.0, 1.0)       # the master's mask reads the alpha channel
E_PREFIX = "E_"
# Fed by the template's own nodes (images, closures, scene colours, time).
LINKED = ("Time", "Ambient Color", "Shadow Color", "Light Color", "Rim Tint")
MESH_SLOTS = ("MainTex", "Normal_Roughness_Metallic", "ID_Mask", "Decal_Tex", "Decal_Tex_Normal", "FX_Mask")
CLOSURE_SLOTS = ("MatCapTex", "PBRCubeMap", "CommonNoiseMap", "R_Noise_A_Mask", "Second_RGB", "FlowLight_ColorTex",
                 "Crystal_NomralTex", "Crystal_Tex")
LUT_SLOT, LUT_NODES = "ShadowColorLUT", ("LUT 00", "LUT 10", "LUT 01", "LUT 11")
CUBE_SLOT, E_TEX = "PBRCubeMap", "E_Tex"
FIXED_COLORSPACE = {"MainTex": "sRGB", "Normal_Roughness_Metallic": "Non-Color", "ID_Mask": "Non-Color",
                    "Decal_Tex": "sRGB", "Decal_Tex_Normal": "Non-Color", "MatCapTex": "sRGB",
                    "PBRCubeMap": "Non-Color", "ShadowColorLUT": "Non-Color", "CommonNoiseMap": "sRGB",
                    "Second_RGB": "sRGB", "Crystal_NomralTex": "sRGB", "Crystal_Tex": "sRGB"}
ALPHA = " Alpha"


# ---------------------------------------------------------------------- the chain

def group_node(material):
    if material is None or material.node_tree is None:
        return None
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def switches(material_json):
    """The group's switches from the chain, the master's value where the chain names none."""
    named = getattr(material_json, "switches", None) or {}
    found = {name: bool(named.get(name, default)) for name, default in SWITCH_DEFAULTS.items()}
    found[E_LAYER] = False
    found[ENV_LIGHTS] = True
    return found


def mask_channel(material_json):
    """(x, y, z, w) of the static component mask; the master's alpha channel when the chain names none."""
    mask = (getattr(material_json, "masks", None) or {}).get(MASK_CHANNEL)
    return tuple(float(v) for v in mask) if mask else MASK_DEFAULT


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


def half_fov(scene):
    """The scene camera's horizontal half angle in degrees, or None without a camera. Auto sensor fit puts the sensor
    width on the longer side, so a portrait render reads its vertical angle from the sensor width."""
    from ..core import camera_view
    return camera_view.half_fov(scene) if scene is not None else None


def write_values(ctx, node, material_json, where, scene=None):
    """Interface defaults, the switches, the mask channel, then the chain over the master's defaults by name.
    Returns (written, missed)."""
    from . import values
    reset_inputs(node)
    found = switches(material_json)
    for name, value in found.items():
        if name in node.inputs:
            values.write(node.inputs[name], value)
    handled = set(found) | set(LINKED) | set(ARTIST) | set(MESH_SLOTS) | set(CLOSURE_SLOTS) | {LUT_SLOT, E_TEX, HALF_FOV}
    handled |= {name + ALPHA for name in MESH_SLOTS}
    handled |= {s.name for s in node.inputs if s.name.startswith(E_PREFIX)}
    channel = mask_channel(material_json)
    if MASK_CHANNEL in node.inputs:
        node.inputs[MASK_CHANNEL].default_value = channel[:3]
        if MASK_CHANNEL + " A" in node.inputs:
            node.inputs[MASK_CHANNEL + " A"].default_value = channel[3]
        handled |= {MASK_CHANNEL, MASK_CHANNEL + " A"}
    fov = half_fov(scene if scene is not None else getattr(ctx, "scene", None))
    if fov is not None and HALF_FOV in node.inputs:
        node.inputs[HALF_FOV].default_value = fov
    view = json_read.with_master_defaults(material_json)
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    if missed:
        ctx.report.warn("value", "%s: neither the chain nor the master names %s, so they keep the group's defaults"
                                 % (where, ", ".join(missed)))
    return written, missed


# ---------------------------------------------------------------------- images

def image_node(material, name):
    return next((n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"
                 and naming.strip_suffix(n.name) == name), None)


def texture_for(material_json, key, root):
    """(written, path, from the master) for one texture parameter: the chain's, else the master's default."""
    written = (getattr(material_json, "textures", None) or {}).get(key)
    master = False
    if not written:
        written = ((json_read.master_defaults(material_json) or {}).get("textures") or {}).get(key)
        master = bool(written)
    if not written:
        return None, None, master
    path = (getattr(material_json, "resolved", None) or {}).get(key) if not master else None
    if path is None:
        path = json_read.resolve_texture(written, root, getattr(material_json, "model_dir", None),
                                         getattr(material_json, "home_dirs", ()))
    return written, path, master


def link_mesh_slot(material, node, key, on):
    """Link the slot's image to the group's `<key>` and `<key> Alpha`, or remove those links so the inputs' own
    defaults act."""
    source = image_node(material, key)
    links = material.node_tree.links
    for socket_name, output in ((key, "Color"), (key + ALPHA, "Alpha")):
        socket = node.inputs.get(socket_name)
        if socket is None:
            continue
        reroute.unlink(material.node_tree, socket)
        if on and source is not None:
            links.new(source.outputs[output], socket)


def colorspace(key, path, report):
    return FIXED_COLORSPACE.get(key) or textures.colorspace_for(path, report)


def load(ctx, key, path, where, target_nodes, interpolation="Linear", extension="REPEAT"):
    image = textures.load_image(path, ctx.report)
    if image is None:
        return False
    textures.set_colorspace(image, colorspace(key, path, ctx.report))
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    for target in target_nodes:
        target.image = image
        target.interpolation = interpolation
        target.extension = extension
    return True


def mesh_images(ctx, material, node, material_json, root, where):
    """The six mesh-UV slots. Returns (filled, left at the input's default)."""
    filled, defaulted = [], []
    for key in MESH_SLOTS:
        target = image_node(material, key)
        written = (getattr(material_json, "textures", None) or {}).get(key)
        path = None
        if written:
            path = (getattr(material_json, "resolved", None) or {}).get(key) or json_read.resolve_texture(
                written, root, getattr(material_json, "model_dir", None), getattr(material_json, "home_dirs", ()))
        if target is None:
            ctx.report.warn("texture", "%s has no %s node, so %s is not drawn" % (material.name, key, key))
            continue
        if not written:
            target.image = None
            link_mesh_slot(material, node, key, False)
            defaulted.append(key)
            continue
        if path is None or not path.is_file():
            ctx.report.warn("texture", "%s: no file for %s (%s), so it is drawn with the master's default"
                                       % (where, key, routing.clean_stem(written)))
            target.image = None
            link_mesh_slot(material, node, key, False)
            defaulted.append(key)
            continue
        if load(ctx, key, path, where, (target,)):
            link_mesh_slot(material, node, key, True)
            filled.append(key)
    return filled, defaulted


def closure_images(ctx, material, material_json, root, where):
    """The closure slots, the LUT and the cube. Returns the slots filled."""
    filled = []
    for key in CLOSURE_SLOTS + (LUT_SLOT,):
        targets = ([image_node(material, n) for n in LUT_NODES] if key == LUT_SLOT else [image_node(material, key)])
        targets = [t for t in targets if t is not None]
        if not targets:
            ctx.report.warn("texture", "%s has no %s node, so %s is not drawn" % (material.name, key, key))
            continue
        written, path, _master = texture_for(material_json, key, root)
        if not written:
            ctx.report.warn("texture", "%s: neither the chain nor the master names %s, so it stays empty"
                                       % (where, key))
            continue
        if key == CUBE_SLOT:
            path = routing.cube_atlas_for(written, root)
            if path is None or not path.is_file():
                ctx.report.warn("texture", "%s: no cube atlas for %s, so %s stays empty (it is read only with "
                                           "UseMatCap off)" % (where, routing.clean_stem(written), key))
                for target in targets:
                    target.image = None
                continue
            if load(ctx, key, path, where, targets, "Closest", "EXTEND"):
                filled.append(key)
            continue
        if path is None or not path.is_file():
            ctx.report.warn("texture", "%s: no file for %s (%s), so it keeps the template's image"
                                       % (where, key, routing.clean_stem(written)))
            continue
        closest = key == LUT_SLOT
        if load(ctx, key, path, where, targets, "Closest" if closest else "Linear"):
            filled.append(key)
    e_tex = image_node(material, E_TEX)
    if e_tex is not None:
        e_tex.image = None              # the E-layer is off
    return filled


# ---------------------------------------------------------------------- settings

def settings(material, two_sided):
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = not two_sided
    material.use_backface_culling_shadow = not two_sided


def fill(ctx, material, material_json, obj=None, root=None, where=None, scene=None):
    """A `WW_Shader_Motor` copy from one material's chain: values, switches, images, settings. `root`: the export
    root the textures resolve from (the context's by default). Returns (inputs written, inputs missed)."""
    where = where or "%s/%s" % (material.name, NODE)
    node = group_node(material)
    if node is None:
        ctx.report.warn("material", "%s has no %s node, so it keeps the template's values" % (material.name, GROUP))
        return 0, 0
    root = root if root is not None else getattr(ctx, "export_root", None)
    written, missed = write_values(ctx, node, material_json, where, scene)
    _filled, defaulted = mesh_images(ctx, material, node, material_json, root, where)
    closure_images(ctx, material, material_json, root, where)
    settings(material, json_read.two_sided(material_json))
    if obj is not None:
        obj.visible_shadow = True
    if defaulted:
        ctx.report.note("material: %s: %s unset in the chain, drawn with the master's default"
                        % (where, ", ".join(defaulted)))
    return len(written) + len(SWITCH_DEFAULTS), len(missed)


# ---------------------------------------------------------------------- model slots

def wants(material_json):
    return routing.is_motor(material_json)


def prepare(ctx):
    """Stage 5 -- append `WW_Shader_Motor` from the compendium, once, before the material stage copies it."""
    ctx.motor_template = None
    if not any(wants(m) for m in (getattr(ctx, "json", None) or {}).values()):
        return None
    from . import heart
    ctx.motor_template = heart.append_material(
        ctx, TEMPLATE, "material", "the M_Motor_Com slots keep their imported materials")
    return ctx.motor_template


def run(ctx):
    """Stage 6 -- every model material on `WW_Shader_Motor`, filled from its chain. Returns the parts filled."""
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
