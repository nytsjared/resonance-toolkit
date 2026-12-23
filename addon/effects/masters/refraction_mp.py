"""`M_Refraction_MP` mesh particles: the colour copy and its distortion twin.

Seen on Daniya's `R1Hold_Dg02` ripple dish, `MI_Trans_Noise_790001_MP`. The compendium's `NG_ES_Master` must have
`Refraction`, `Dyn Distortion`, `UseColorFloor` and the output `Distortion Intensity`. The map row carries
`switch_defaults`, `force` (`UseColorFloor` on, the colour floor of this PS), `reset_unset` / `reset_keep` and `kinds`
mesh; its named rules are here:

* `mesh_dynamics_refraction` -- a mesh renderer's dynamic parameters, the particle-input mapping with DP1.w ->
  `Dyn Distortion`; unbound: DP0 0 / 0 / 1 (Base / Mask / Second offset), DP1 1 / 1 / **0** / 1 (Amount /
  Edge / Dissolve Offset / Distortion). Bound but given no value or curve by the transforms file (or no
  `materialInputs` at all): the game's values for the dish, reported -- never guessed.
* `refraction_mp_gaps` -- reported, not built: `G1_center_circle`, `G2_view_angle`,
  `G4_second_uv_offset`, `G9_noise_undecoded`, `G11_refraction_depth_bias`, `blend_not_decoded`, and a
  `Refraction` outside 0..10 (`refraction_value`).
* `distortion_copy` -- a placed object whose copy has `Refraction` != 0 gets a twin: the same mesh,
  its own `<copy>_Distortion` material (the colour copy's values and images, rim AOVs gone, `Shader` off the
  output, frame `Distortion Out`: Geometry Normal -> `FacingSign` -> `NG_DistortionOffset` -> AOV
  `DistortionOffset`, `NG_DistortionWriter` on the surface; Dithered, culling off; `HalfFOV` / `ViewSizeX` from
  the scene camera at import), shadow off, in the scene's `Distortion` collection. The colour object keeps the
  twin's name and takes it along when removed.
* This master only: the particle scale is baked into the vertices and the imported normals kept as custom
  split normals (UE turns the normal by the orientation only); the object scale is 1. A keyed scale cannot be
  baked: reported.
"""


import bpy
from mathutils import Matrix

from ...shading import distortion, effect_compendium, values
from ...core import json_read, naming
from .. import row_engine
from ...core import reroute

MASTER = "M_Refraction_MP"
RULE_DYNAMICS = "mesh_dynamics_refraction"
RULE_COPY = "distortion_copy"
RULE_GAPS = "refraction_mp_gaps"
UNBOUND = {"dynamic0": {"Dyn Base Offset": 0.0, "Dyn Mask Offset": 0.0, "Dyn Second Offset": 1.0},
           "dynamic1": {"Dyn Dissolve Amount": 1.0, "Dyn Edge": 1.0, "Dyn Dissolve Offset": 0.0,
                        "Dyn Distortion": 1.0}}
# The game's values for the dish: DP0 (0.194276 fitted, 0, -, 1.50405), DP1 (0.995761, 0.997975, 0,
# 0.529998).
CAPTURE = {"dynamic0": {"Dyn Base Offset": 0.194276, "Dyn Mask Offset": 0.0,
                        "Dyn Second Offset": 1.50405},
           "dynamic1": {"Dyn Dissolve Amount": 0.995761, "Dyn Edge": 0.997975,
                        "Dyn Dissolve Offset": 0.0, "Dyn Distortion": 0.529998}}
REFRACTION, INTENSITY = "Refraction", "Distortion Intensity"
REFRACTION_RANGE = (0.0, 10.0)
TRANSLUCENT = "BLEND_Translucent"
TWIN = "ww_distortion_twin"            # on the colour object: its twin's name
TWIN_OF = "ww_distortion_of"           # on the twin: the colour object's name
DISTORTION_SUFFIX = "_Distortion"
FACING_SIGN, OFFSET_GROUP = "FacingSign", "NG_DistortionOffset"
DROP_NODES = ("AOV RIM", "AOV RimColor")
FRAME = "Distortion Out"
OUTPUT = "Material Output"


def rule(master, name):
    return row_engine.has_rule(master, name)


# ------------------------------------------------------------------------- dynamic parameters

def dynamics(ctx, node, master, unbound, particle, series, where):
    """The unbound fallbacks; a bound parameter with no value from the file takes the game's
    value, reported. `unbound` None: the renderer has no `materialInputs`."""
    if node is None or not rule(master, RULE_DYNAMICS):
        return []
    given = set(particle or {}) | {k[0] for k in (series or {})}
    fallen = []
    for key in ("dynamic0", "dynamic1"):
        known = unbound is not None
        table = UNBOUND[key] if known and key in unbound else CAPTURE[key]
        for socket_name, value in table.items():
            socket = node.inputs.get(socket_name)
            if socket is None or socket.is_linked:
                continue
            if table is CAPTURE[key] and socket_name in given:
                continue            # the file gave it
            values.set_socket(socket, value)
            if table is CAPTURE[key]:
                fallen.append(socket_name)
    if fallen:
        row_engine.code(ctx, "warn", "dp_capture_fallback", "%s: %s %s no value in the transforms "
                        "file; the game's values for Dg02 stand in"
                        % (where, ", ".join(fallen), "have" if len(fallen) > 1 else "has"))
    return fallen


# ------------------------------------------------------------------------- gaps

def gaps(ctx, node, master, view, material_json, where):
    if not rule(master, RULE_GAPS):
        return
    scalar = lambda key: float(view.scalars.get(key) or 0.0)   # noqa: E731
    if view.switches.get("UseCenterCircleMask") and scalar("Opacity_CenterIntensity"):
        row_engine.code(ctx, "warn", "G1_center_circle", "%s: the centre-circle mask (intensity "
                        "%s) is not built" % (where, scalar("Opacity_CenterIntensity")))
    if scalar("ViewAngleFadeArea"):
        row_engine.code(ctx, "warn", "G2_view_angle", "%s: ViewAngleFadeArea %s is not built"
                        % (where, scalar("ViewAngleFadeArea")))
    offset = tuple(view.colors.get("Second_UV_Offset") or (0.0, 0.0))[:2]
    if any(abs(float(c)) > 1e-6 for c in offset):
        row_engine.code(ctx, "warn", "G4_second_uv_offset", "%s: Second_UV_Offset %s has no input"
                        % (where, tuple(round(float(c), 4) for c in offset)))
    if view.switches.get("UseNoise"):
        # Reported, not built, with `UseNoise` off: the noise wiring of this master is undecoded,
        # so NG_ES_Master's own noise is not borrowed for it.
        if "UseNoise" in node.inputs:
            node.inputs["UseNoise"].default_value = False
        row_engine.code(ctx, "warn", "G9_noise_undecoded", "%s: UseNoise on in the chain; its "
                        "wiring in this master is undecoded, the noise stays off" % where)
    if scalar("RefractionDepthBias"):
        row_engine.code(ctx, "warn", "G11_refraction_depth_bias", "%s: RefractionDepthBias %s (the "
                        "depth fade is not built)" % (where, scalar("RefractionDepthBias")))
    blend = json_read.base_property(material_json, "BlendMode")
    if blend != TRANSLUCENT:
        row_engine.code(ctx, "warn", "blend_not_decoded", "%s: %s -- only the translucent "
                        "permutation is supported" % (where, blend))
    amount = scalar(REFRACTION)
    if not REFRACTION_RANGE[0] <= amount <= REFRACTION_RANGE[1]:
        row_engine.code(ctx, "warn", "refraction_value", "%s: Refraction %s outside %s..%s"
                        % ((where, amount) + REFRACTION_RANGE))


# ------------------------------------------------------------------------- the distortion twin

def group_of(material):
    """The copy's group node: `NG_ES_Master` or an aliased template's (such as `NG_Dispersion`)."""
    from .. import effect_materials
    return effect_materials.group_node(material)


def wants_twin(material):
    """A colour copy of a `distortion_copy` row with `Refraction` != 0."""
    if material is None or not rule(material.get("ww_master"), RULE_COPY):
        return False
    from . import vat_tools
    if vat_tools.handles(material.get("ww_master")):
        return vat_tools.wants_twin(material)       # family B: its colour copy has Refraction 0, the twin the master's Ref
    node = group_of(material) if material.node_tree else None
    socket = node.inputs.get(REFRACTION) if node is not None else None
    return socket is not None and abs(float(socket.default_value)) > 0.0


def camera_values(ctx):
    """`HalfFOV` (degrees, the horizontal half angle) and `ViewSizeX` (the render width)."""
    from ...core import camera_view
    scene = ctx.scene
    if scene is None:
        return None, None
    return camera_view.half_fov(scene), float(camera_view.pixels(scene)[0])


def groups(ctx):
    return groups_named(ctx, (FACING_SIGN, OFFSET_GROUP))


def groups_named(ctx, names):
    """Compendium node groups by name: reused when already in the file, else appended."""
    found = {name: naming.find(bpy.data.node_groups, name) for name in names}
    wanted = [name for name, group in found.items() if group is None]
    if wanted:
        from ...shading import fx
        compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
        if compendium is not None:
            found.update(fx.append_groups(ctx, compendium, set(wanted)))
    return found


def distortion_material(ctx, colour):
    """The colour copy's distortion copy, made once per colour copy."""
    name = naming.strip_suffix(colour.name) + DISTORTION_SUFFIX
    made = next((m for m in bpy.data.materials if naming.same(m.name, name)
                 and m.get(TWIN_OF) == colour.name), None)
    if made is not None:
        return made
    found = groups(ctx)
    missing = [g for g, v in found.items() if v is None]
    if missing:
        ctx.report.warn("effect", "%s: %s not in the compendium, so it has no distortion copy"
                                  % (colour.name, ", ".join(missing)))
        return None
    material = colour.copy()
    material.name = name
    material[TWIN_OF] = colour.name
    material["ww_own_material"] = True
    tree = material.node_tree
    for node in [n for n in tree.nodes if naming.strip_suffix(n.name) in DROP_NODES]:
        tree.nodes.remove(node)
    group = group_of(material)
    output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output),
                  None)
    if group is None or output is None or INTENSITY not in group.outputs:
        ctx.report.warn("effect", "%s: no group node with %s, or no output; no distortion copy"
                                  % (colour.name, INTENSITY))
        bpy.data.materials.remove(material)
        return None
    reroute.unlink(tree, output.inputs["Surface"])
    frame = tree.nodes.new("NodeFrame")
    frame.name = frame.label = FRAME
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    facing = tree.nodes.new("ShaderNodeGroup")
    facing.node_tree = found[FACING_SIGN]
    offset = tree.nodes.new("ShaderNodeGroup")
    offset.node_tree = found[OFFSET_GROUP]
    aov = tree.nodes.new("ShaderNodeOutputAOV")
    aov.aov_name = distortion.AOV
    x, y = output.location.x, output.location.y
    for node, label, dx, dy in ((geometry, "Geometry", -900, -300), (facing, "Facing Sign", -700, -300),
                                (offset, "Distortion Offset", -450, -300),
                                (aov, "AOV " + distortion.AOV, -150, -300)):
        node.name = node.label = label
        node.location = (x + dx, y + dy)
        node.parent = frame
    tree.links.new(geometry.outputs["Normal"], facing.inputs[0])
    tree.links.new(facing.outputs[0], offset.inputs["Normal"])
    tree.links.new(group.outputs[INTENSITY], offset.inputs["Intensity"])
    tree.links.new(offset.outputs[0], aov.inputs["Color"])
    distortion.add_writer(material, offset.outputs[0], output, (x - 200, y), frame)
    fov, width = camera_values(ctx)
    if fov is not None and "HalfFOV" in offset.inputs:
        offset.inputs["HalfFOV"].default_value = fov
    if width is not None and "ViewSizeX" in offset.inputs:
        offset.inputs["ViewSizeX"].default_value = width
    ctx.report.note("effect: %s: HalfFOV %s, ViewSizeX %s from the scene camera at import; they "
                    "do not follow it" % (material.name, None if fov is None else round(fov, 4),
                                          width))
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = False
    from .. import masters as hooks
    for master in hooks.modules(hooks.AFTER_TWIN):
        master.after_twin(ctx, material, material.name)
    return material


def twin(ctx, obj):
    """The distortion twin of one placed colour object, or None."""
    if obj.type != "MESH" or not any(wants_twin(s.material) for s in obj.material_slots):
        return None
    home = distortion.scene_collection(ctx.scene)
    if home is None:
        row_engine.code(ctx, "warn", "distortion_layer_missing", "the scene has no %s collection, so %s has no "
                        "distortion twin (never put in the main layer: its depth hides the colour disc)"
                        % (distortion.COLLECTION, obj.name))
        return None
    copies = [distortion_material(ctx, s.material) if wants_twin(s.material) else None
              for s in obj.material_slots]
    if not any(copies):
        return None
    made = obj.copy()                  # the same mesh, transform, parent and action
    made.name = naming.strip_suffix(obj.name) + DISTORTION_SUFFIX
    for collection in list(made.users_collection):
        collection.objects.unlink(made)
    home.objects.link(made)
    for slot, material in zip(made.material_slots, copies):
        slot.link = "OBJECT"
        slot.material = material
    made.visible_shadow = False
    from .. import placer
    for key in [k for k in made.keys() if k != placer.PLACED]:
        del made[key]               # the colour object's tags (notify, renderer...) are its own
    made[TWIN_OF] = obj.name
    obj[TWIN] = made.name
    ctx.report.note("effect: %s -> distortion twin %s in %s" % (obj.name, made.name, home.name))
    return made


def remove_twin(obj):
    """The twin of a colour object about to be removed, removed first (it shares the mesh)."""
    name = obj.get(TWIN)
    found = bpy.data.objects.get(name) if name else None
    if found is None or found.get(TWIN_OF) != obj.name:
        return
    owned = [s.material for s in found.material_slots if s.material is not None]
    bpy.data.objects.remove(found, do_unlink=True)
    for material in owned:
        if material.users == 0 and material.get(TWIN_OF):
            bpy.data.materials.remove(material)


# ------------------------------------------------------------------------- scale baking

def bakes(ctx, masters):
    return any(rule(master, RULE_DYNAMICS) for master in masters)


def bake_scale(ctx, top, keyed, where):
    """The scale into the vertices, the imported normals kept; the object scale 1."""
    if top.type != "MESH":
        row_engine.code(ctx, "warn", "G8_normals", "%s: a skeletal mesh; its particle scale "
                        "stays on the object (normals by the inverse transpose)" % where)
        return False
    if keyed:
        row_engine.code(ctx, "warn", "G8_normals", "%s: the particle scale is keyed over age; it "
                        "stays on the object (normals by the inverse transpose)" % where)
        return False
    location, rotation, scale = top.matrix_basis.decompose()
    if all(abs(s - 1.0) < 1e-9 for s in scale):
        return False
    mesh = top.data
    normals = [tuple(n.vector) for n in mesh.corner_normals]
    mesh.transform(Matrix.Diagonal(scale).to_4x4())
    mesh.normals_split_custom_set(normals)
    top.matrix_basis = Matrix.Translation(location) @ rotation.to_matrix().to_4x4()
    return True
