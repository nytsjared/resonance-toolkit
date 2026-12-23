"""Legacy `M_Distortion` (`Effect\\Materials\\Mat\\`): the `M_Distortion_MP` template with a flow input.

Seen on Linren's `MI_Normal_40002`, the firework ribbon `MI_Normal_80098` and Taohua's `MI_Normal_002`. The owner scale
is the notify's own `Scale` (no table); an emitter without a Curve Set keeps the transforms file's values; the blue = 0
flow copy is made in memory and packed. The row `M_Distortion` of `data/master_map.json` routes the MI to
`WW_Distortion_MP`; `distortion_mp` keeps the object rules (one object in `Distortion`, its particle values, the
removal) and hands the fill here. The rules:

* `legacy_distortion_value_set` -- the four groups reset to their interface defaults, then the JSON names mapped onto
  `UVs` / `FX` / `Flow UVs` / `Distortion Offset` (the map the shader project's `m_distortion_cases.py` checks, its
  `sockets_from_params`). `UseMask` is a value set, not a socket: `Mask_AlphaSwitch` the one-hot of `MAsk Channel`,
  `Mask_Invert` 0; off (or `MaskTex` the white default) `Mask_AlphaSwitch` 0 and `Mask_Invert` 1. `UseFlow` is the
  one Boolean (`FX` > `UseFlow`).
* `mask_channel_master_default` -- `MAsk Channel` inherited from the master, whose JSON has no default: R (assumed).
* `flowtex_default` -- `UseFlow` on and `FlowTex` unset: the master's black is not drawn by an empty image node.
* `flowtex_bc5_blue_zero_copy` -- a `FlowTex` whose texture JSON says `PF_BC5` (`T_Normal_007` on `MI_Normal_50004`):
  the game reads B = 0, A = 1; a `<name>_B0` copy with that, packed, on both flow nodes; the original untouched.
* `distortion_offset_unsupported`, `refraction_depth_bias_global` -- reported, not set.
* `mesh_dynamics_curve_set` -- with a curve set the copy gets one `NG_ES_ParticleInputs` node and its two colour links
  (`link_colour`); without one the transforms file's colour stands, `curve_group_missing` from `base_ref.entry_for`.
"""

import bpy

from ...core import json_read, naming, package
from .. import model_effects, row_engine
from ...shading import textures, values

MASTER = "M_Distortion"
RULE = "legacy_distortion_value_set"
UVS, FX, FLOW, OFFSET = "NG_DistortionMP_UV", "NG_DistortionMP", "NG_FlowUV", "NG_DistortionOffset"
GROUPS = (UVS, FX, FLOW, OFFSET)
USE_MASK, USE_FLOW, CHANNEL = "UseMask", "UseFlow", "MAsk Channel"
STALE_STATIC = "UseMask_UV1"
DEPTH_BIAS = "RefractionDepthBias"
# The value set's fixed inputs: the master has no parameters for them.
FIXED = {UVS: {"Normal_UVSwitch G": 0.0, "Normal_Rotation": 0.0, "Mask_UVSwitch G": 0.0, "Mask_bScreenUV": 0.0,
               "Mask_UV A": 0.0, "Mask_bClamp": 0.0, "Dyn Mask Offset": 0.0, "UseSpecificTime": 0.0,
               "EffectTime": 0.0, "EffectTimeScale": 1.0}}
CHANNEL_SWITCH = {"R": ((1.0, 0.0, 0.0), 0.0), "G": ((0.0, 1.0, 0.0), 0.0), "B": ((0.0, 0.0, 1.0), 0.0),
                  "A": ((0.0, 0.0, 0.0), 1.0)}
MASK_OFF = ((0.0, 0.0, 0.0), 0.0, 1.0)              # Mask_AlphaSwitch, A, Mask_Invert: the mask factor exactly 1
IMAGES = {"normal": ("RefractionTex", ("Image Normal",)), "mask": ("MaskTex", ("Image Mask",)),
          "flow": ("FlowTex", ("Image Flow A", "Image Flow B"))}
# The colour spaces the game reads the images in (the colour table decides; a difference is reported).
EXPECTED_SPACE = {"normal": textures.NON_COLOR, "mask": textures.SRGB, "flow": textures.SRGB}
BC5 = "PF_BC5"
BC5_SUFFIX = "_B0"
BC5_OF = "ww_bc5_blue_zero_of"
PARTICLE_GROUP = "NG_ES_ParticleInputs"
PARTICLE_NODE = "Particle Inputs"
COLOUR_LINKS = (("ParticleColor", "ParticleColor"), ("ParticleColor A", "ParticleColor A"))


def handles(master):
    return row_engine.has_rule(master, RULE)


def nodes_of(material):
    return {name: values.group_node(material, name) for name in GROUPS}


# ---------------------------------------------------------------------- the statics

def statics(info):
    """(UseMask, UseFlow, channel letter or None, channel inherited) from the MI's statics (absent = off)."""
    material_json = info.json
    switches = dict(getattr(material_json, "switches", {}) or {})
    mask = (getattr(material_json, "masks", {}) or {}).get(CHANNEL)
    letters = [c for c, bit in zip("RGBA", mask or ()) if bit]
    channel = letters[0] if len(letters) == 1 else None
    return bool(switches.get(USE_MASK)), bool(switches.get(USE_FLOW)), channel, mask is None


# ---------------------------------------------------------------------- the value set

def fill(ctx, material, info, obj):
    """The copy's four groups from the MI, by the value-set map; its images. Returns (written, kept)."""
    from .. import effect_materials
    from . import refraction_mp
    found = nodes_of(material)
    where = material.name
    missing = [name for name, node in found.items() if node is None]
    fx = found[FX]
    if missing or USE_FLOW not in fx.inputs:
        row_engine.code(ctx, "warn", "template_outdated", "%s: the template has no %s, so it keeps its values (%s)"
                        % (where, ", ".join(missing) or "FX > UseFlow", package.OLDER_COMPENDIUM))
        return 0, 0
    for node in found.values():
        row_engine.reset_inputs(node, info.master)
    view = effect_materials.merged(info.json)
    use_mask, use_flow, channel, inherited = statics(info)
    written, kept = [], []

    def put(group, socket_name, value):
        socket = found[group].inputs.get(socket_name)
        if socket is None or socket.is_linked:
            kept.append(socket_name)
            return
        values.set_socket(socket, value)
        written.append(socket_name)

    def scalar(name):
        value = view.scalars.get(name)
        if value is None:
            row_engine.code(ctx, "warn", "value_missing", "%s: %s is in neither the MI nor the master; the group's "
                            "default stands" % (where, name))
        return None if value is None else float(value)

    def triple(group, socket_name, names, tail=0.0):
        got = [scalar(n) for n in names]
        if all(v is not None for v in got):
            put(group, socket_name, tuple(got) + (tail,) * (3 - len(got)))

    # UVs -- the normal and mask UVs (Normal_UV = U tiling, V tiling, U speed; A = V speed).
    triple(UVS, "Normal_UV", ("Distortion_U_Tiling", "Distortion_V_Tiling", "Distortion_U_Speed"))
    speed = scalar("Distortion_V_Speed")
    if speed is not None:
        put(UVS, "Normal_UV A", speed)
    triple(UVS, "Mask_UV", ("Mask_U_Tiling", "Mask_V_Tiling"))
    triple(UVS, "Mask_UV_Offset", ("Mask_U_Offset", "Mask_V_Offset"))
    rotation = scalar("Mask_Rotation")
    if rotation is not None:
        put(UVS, "Mask_Rotation", rotation)
    for group, fixed in FIXED.items():
        for socket_name, value in fixed.items():
            put(group, socket_name, value)
    offsets = {n: view.scalars.get(n) for n in ("Distortion_U_Offset", "Distortion_V_Offset")}
    if any(float(v or 0.0) for v in offsets.values()):
        row_engine.code(ctx, "warn", "distortion_offset_unsupported", "%s: %s; the normal UV offset is a constant 0 in "
                        "NG_DistortionMP_UV, not set" % (where, ", ".join("%s %s" % kv for kv in offsets.items())))

    # Flow UVs -- the four flow scalars and FlowSpeed (R, G pan sample A; B, A pan sample B).
    for name in ("Flow_U_Tiling", "Flow_V_Tiling", "Flow_U_Offset", "Flow_V_Offset"):
        value = scalar(name)
        if value is not None:
            put(FLOW, name, value)
    flow_speed = view.colors.get("FlowSpeed")
    if flow_speed is None:
        row_engine.code(ctx, "warn", "value_missing", "%s: FlowSpeed is in neither the MI nor the master; the group's "
                        "default stands" % where)
    else:
        flow_speed = tuple(float(v) for v in flow_speed) + (0.0,) * (4 - len(flow_speed))
        put(FLOW, "FlowSpeed", flow_speed[:3])
        put(FLOW, "FlowSpeed A", flow_speed[3])

    # FX -- the mask value set, UseFlow, FlowIntensity; the row's force (Normal_Strength, Distortion_Intensity,
    # Mask_Alpha_Multiply 1) last.
    mask_written = view.textures.get("MaskTex")
    mask_white = not mask_written or textures.is_white_default(mask_written)
    if use_mask and inherited:
        row_engine.code(ctx, "warn", "mask_channel_master_default", "%s: %s inherited from the master, whose JSON has no "
                        "default: R (an assumption until the game's value is known)" % (info.name, CHANNEL))
        channel = "R"
    if use_mask and channel is None:
        row_engine.code(ctx, "warn", "mask_channel_not_one_hot", "%s: %s %s is not one channel; Mask_AlphaSwitch keeps "
                        "the group's default" % (info.name, CHANNEL, (info.json.masks or {}).get(CHANNEL)))
    elif use_mask and not mask_white:
        switch, switch_a = CHANNEL_SWITCH[channel]
        put(FX, "Mask_AlphaSwitch", switch)
        put(FX, "Mask_AlphaSwitch A", switch_a)
        put(FX, "Mask_Invert", 0.0)
    else:
        # UseMask off, or on with the master's white MaskTex (factor 1): an empty image node reads 0, so invert it.
        switch, switch_a, invert = MASK_OFF
        put(FX, "Mask_AlphaSwitch", switch)
        put(FX, "Mask_AlphaSwitch A", switch_a)
        put(FX, "Mask_Invert", invert)
    if use_flow and not use_mask:
        row_engine.code(ctx, "warn", "flow_without_mask", "%s: UseFlow without UseMask is used by no verified MI; built as "
                        "the UseMask + UseFlow set with mask factor 1" % info.name)
    put(FX, USE_FLOW, use_flow)
    intensity = scalar("FlowIntensity")
    if intensity is not None:
        put(FX, "FlowIntensity", intensity)
    for socket_name, value in (row_engine.row_of(info.master).get("force") or {}).items():
        put(FX, socket_name, tuple(value) if isinstance(value, list) else value)

    switches = dict(getattr(info.json, "switches", {}) or {})
    if STALE_STATIC in switches and not getattr(ctx, "_stale_static_noted", False):
        ctx._stale_static_noted = True
        row_engine.code(ctx, "note", "stale_static_ignored", "%s: %s is a stale static of the M_Distortion MIs (not a "
                        "parameter of the current master): not mapped" % (info.name, STALE_STATIC))
    if float(view.scalars.get(DEPTH_BIAS) or 0.0):
        row_engine.code(ctx, "warn", "refraction_depth_bias_global", "%s: %s %s: the depth fade is not built"
                        % (where, DEPTH_BIAS, view.scalars.get(DEPTH_BIAS)))
    fov, width = refraction_mp.camera_values(ctx)
    for socket_name, value in (("HalfFOV", fov), ("ViewSizeX", width)):
        if value is not None:
            put(OFFSET, socket_name, value)
    ctx.report.note("effect: %s: HalfFOV %s, ViewSizeX %s from the scene camera at import; they do not follow it"
                    % (where, None if fov is None else round(fov, 4), width))
    material.use_backface_culling = not json_read.base_property(info.json, "TwoSided")
    images(ctx, material, info, view, use_mask and not mask_white, use_flow)
    ctx.report.note("effect: %s (M_Distortion: UseMask %s%s, UseFlow %s)" % (
        where, use_mask, " channel %s" % channel if use_mask else "", use_flow))
    return len(written), len(kept)


# ---------------------------------------------------------------------- images

def images(ctx, material, info, view, use_mask, use_flow):
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    wanted = {"normal": True, "mask": use_mask, "flow": use_flow}
    for role, (key, node_names) in IMAGES.items():
        if not wanted[role]:
            continue
        written = view.textures.get(key)
        if role == "flow" and (key not in (info.json.textures or {}) or not written):
            row_engine.code(ctx, "warn", "flowtex_default", "%s: UseFlow on and FlowTex unset: the master's black "
                            "(0, 0, 0, 1) is not drawn by an empty image node; the flow nodes stay empty" % info.name)
            continue
        if not written:
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keep(s) the template's"
                                       % (material.name, key, effect_sources.leaf(effect_sources.norm(written)), ", ".join(node_names)))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
            if role == "flow" and pixel_format(path) == BC5:
                image = blue_zero_copy(ctx, image, info.name)
            elif image.colorspace_settings.name != EXPECTED_SPACE[role]:
                row_engine.code(ctx, "warn", "colour_space_differs", "%s: %s is %s by the colour table, the game "
                                "reads it as %s" % (material.name, image.name, image.colorspace_settings.name,
                                                    EXPECTED_SPACE[role]))
        for node_name in node_names:
            node = model_effects.image_node_named(material, node_name)
            if node is not None:
                node.image = image


def pixel_format(path):
    data = json_read.load(str(path).rsplit(".", 1)[0] + ".json")
    entry = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    return entry.get("PixelFormat")


def blue_zero_copy(ctx, image, mi):
    """The BC5 normal map the game reads with B = 0, A = 1: `<name>_B0`, made once and packed; the original image is
    not changed."""
    import numpy as np
    from pathlib import Path
    texture = Path(naming.strip_suffix(image.name)).stem            # the image is named by its file
    name = texture + BC5_SUFFIX
    copy = next((i for i in bpy.data.images if naming.same(i.name, name) and i.get(BC5_OF)), None)
    if copy is None:
        width, height = image.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        pixels[2::4] = 0.0
        pixels[3::4] = 1.0
        copy = bpy.data.images.new(name, width, height, alpha=True)
        textures.set_colorspace(copy, image.colorspace_settings.name)
        textures.set_alpha_mode(copy, textures.ALPHA_MODE)
        copy.pixels.foreach_set(pixels)
        copy.pack()
        copy[BC5_OF] = texture
    row_engine.code(ctx, "warn", "flowtex_bc5_blue_zero_copy", "%s: FlowTex %s is BC5 (the game reads B = 0, A = 1): "
                    "both flow nodes use the packed copy %s" % (mi, texture, copy.name))
    return copy


# ---------------------------------------------------------------------- particle colour links

def link_colour(ctx, material, where):
    """One `NG_ES_ParticleInputs` node, `ParticleColor` (+ A) into `FX`. Returns the links made."""
    from . import refraction_mp
    fx = values.group_node(material, FX)
    group = refraction_mp.groups_named(ctx, (PARTICLE_GROUP,)).get(PARTICLE_GROUP)
    if fx is None or group is None:
        row_engine.code(ctx, "warn", "particle_links", "%s: no %s, so the particle colour is not read"
                        % (where, FX if fx is None else PARTICLE_GROUP))
        return 0
    source = values.group_node(material, PARTICLE_GROUP)
    if source is None:
        source = material.node_tree.nodes.new("ShaderNodeGroup")
        source.node_tree = group
        source.name = source.label = PARTICLE_NODE
        source.location = (fx.location.x - 300.0, fx.location.y - 400.0)
    made = 0
    for output, socket_name in COLOUR_LINKS:
        out, into = source.outputs.get(output), fx.inputs.get(socket_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "particle_links", "%s: %s.%s -> FX %s is missing" % (where, PARTICLE_GROUP,
                                                                                            output, socket_name))
            continue
        material.node_tree.links.new(out, into)
        made += 1
    return made
