"""`M_Tiaodai`: the flowing ring trail, a value set on `NG_ES_Master` in a `WW_ES_Master` copy, filled here.

The master reads its own parameter names (Chinese), so the by-name fill does not reach it; this module maps them onto
the group's inputs:

* every free input to its interface default (the row's `reset_unset`), then the values below, the row's `force` last;
* the two statics from the material chain, both on when the chain leaves them unset (the master's own value):
  `U还是V流动` (on: the main and colour textures pan in U; off: in V) and `是否使用颜色贴图`, whose name reads the wrong
  way round: off compiles the colour texture in, so `UseSecondTex` is its inverse;
* the disturb texture: the master's white default reads exactly 1, so the disturb shift is folded into
  `Base_UV_Offset` (offset + strength on U and V) with `UseNoise` off and no Noise image; any other texture turns
  `UseNoise` on, its red channel driving both main axes (`UseNoiseR`);
* the main colour add `主贴图color` x `亮度` goes into `Post Second Add` as a colour (after the colour-texture product),
  with `Base_Emissive_Add` 0;
* the colour texture: tiled by its own tiling, panned on the same axis as the main texture, desaturated by
  `颜色贴图去色`, scaled by `颜色贴图强度` (through `Base_Refine`.z); `Dyn Second Offset` 0. The group has no colour-texture
  offset: a non-zero `颜色贴图_U_Offset` / `_V_offset` is reported (`tiaodai_colour_offset`) and not drawn;
* the mask: `流动遮罩` weighted by `RGB遮罩`;
* `Additive` from the resolved blend mode;
* images by node label: `Image Base` (`主贴图`), `Image Mask` (`流动遮罩`), `Image Second` (`颜色贴图`, only with the colour
  texture) and `Image Noise` (`扰动贴图`, only when not folded); `Image Dissolve` empty. Colour space from the texture's
  JSON, Linear, alpha Channel Packed, Extend when the texture clamps on both axes, else Repeat;
* drawn Blended, culling from `TwoSided`, Transparency Overlap on.

The compendium's `NG_ES_Master` must carry the row's `requires` inputs (a newer compendium); without
them the copy is left as the template (`tiaodai_not_installed`). A parameter the chain and the master's defaults both
lack leaves its input at the interface default and is reported (`tiaodai_value_missing`).
"""

import struct

from .. import row_engine
from ...core import json_read, package
from ...shading import textures, values

MASTER = "M_Tiaodai"
RULE = "tiaodai"
INSTALLER = package.OLDER_COMPENDIUM
U_OR_V, USE_COLOUR = "U还是V流动", "是否使用颜色贴图"
STATIC_DEFAULTS = {U_OR_V: True, USE_COLOUR: True}       # the master's own values
DISTURB, MAIN, COLOUR, MASK = "扰动贴图", "主贴图", "颜色贴图", "流动遮罩"
# Image node labels per texture parameter.
IMAGE_OF = {MAIN: "Image Base", MASK: "Image Mask", COLOUR: "Image Second", DISTURB: "Image Noise"}
DISSOLVE_IMAGE = "Image Dissolve"
CLAMP = "TA_Clamp"


def handles(master):
    return bool(master) and row_engine.has_rule(master, RULE)


def f32(value):
    """A float as a 32-bit socket stores it."""
    return struct.unpack("f", struct.pack("f", float(value)))[0]


class Params:
    """The chain's values over the master's defaults, by parameter name; a missing one is recorded."""

    def __init__(self, view):
        self.view = view
        self.missing = []

    def scalar(self, name):
        if name in self.view.scalars:
            return float(self.view.scalars[name])
        self.missing.append(name)
        return None

    def color(self, name):
        if name in self.view.colors:
            return tuple(float(c) for c in tuple(self.view.colors[name])[:4])
        self.missing.append(name)
        return None


def vec3(*parts):
    """(x, y, z) as 32-bit floats, or None when a part is missing."""
    return None if any(p is None for p in parts) else tuple(f32(p) for p in parts)


def statics(view):
    return {name: bool(view.switches.get(name, default)) for name, default in STATIC_DEFAULTS.items()}


def folded(view):
    """The disturb texture is the master's white default (reads exactly 1): folded into the Base offset."""
    return textures.is_white_default(view.textures.get(DISTURB))


def socket_values(view, blend):
    """{group input: value} of one copy and the parameter names neither the chain nor the master holds. An input
    whose parameter is missing is left out."""
    p = Params(view)
    if not view.textures.get(DISTURB):
        p.missing.append(DISTURB)                  # neither folded nor sampled: UseNoise on with no image
    st = statics(view)
    u_flow = st[U_OR_V]
    use_colour = not st[USE_COLOUR]
    fold = folded(view)
    strength = p.scalar("扰乱强度")
    u_pan = p.scalar("主贴图U流动速度") if u_flow else 0.0
    v_pan = 0.0 if u_flow else p.scalar("主贴图V流动速度")
    out = {
        "UVParam": vec3(p.scalar("扰乱贴图_U_Tiling"), p.scalar("扰乱贴图_V_Tiling"), p.scalar("U_Speed")),
        "UVParam A": p.scalar("V_Speed"),
        "Offset": vec3(p.scalar("扰乱_U_Offset"), p.scalar("扰乱_V_offset"), 0.0),
        "UseNoise": not fold,
        "Noise_Offset": 0.0,
        "Noise_Strength": strength,
        "Dyn Noise Mul": 1.0,
        "UseNoiseR": True,
        "Base_UV": vec3(p.scalar("主帖图_U_Tiling"), p.scalar("主帖图_V_Tiling"), u_pan),
        "Base_UV A": v_pan,
        "Base_NoiseStrength": 1.0,
        "Base_EmissiveSwitch": (1.0, 0.0, 0.0),
        "Base_EmissiveSwitch A": 0.0,
        "Base_bUseChannelAsEmissive": 0.0,
        "Base_Refine A": 1.0,
        "Base_Emissive_Add": 0.0,
        "Base_ColorTint": (1.0, 1.0, 1.0, 1.0),
        "Base_AlphaSwitch": (0.0, 0.0, 0.0),
        "Base_AlphaSwitch A": 1.0,
        "Base_Alpha_Multiply": 1.0,
        "UseSecondTex": use_colour,
        "Second_UVSwitch G": 0.0,
        "Base_bAddSecond": 0.0,
        "UseAddMix": False,
        "UseMaskTex": True,
        "Mask_UV": vec3(p.scalar("遮罩_U_Tiling"), p.scalar("遮罩_V_Tiling"), 0.0),
        "Mask_UV A": 0.0,
        "Mask_UV_Offset": vec3(p.scalar("遮罩_U_Offset"), p.scalar("遮罩_V_offset"), 0.0),
        "Mask_NoiseStrength": 0.0,
        "Mask_AlphaSwitch A": 0.0,
        "Mask_Invert": 0.0,
        "Mask_Alpha_Multiply": 1.0,
        "Additive": blend == "BLEND_Additive",
        "Opacity_bVertexAlphaToMask": 0.0,
        "Vertex Alpha": 1.0,
        "UVSwitch": 0.0, "ClampTime": 0.0, "PreAdd": (0.0, 0.0, 0.0), "PostAdd": (0.0, 0.0, 0.0),
        "Base_UVSwitch G": 0.0, "Mask_UVSwitch G": 0.0, "Mask_bScreenUV": 0.0,
    }
    main_u, main_v = p.scalar("主贴图_U_Offset"), p.scalar("主贴图_V_offset")
    if fold:
        # 32-bit sum, as the game adds the two parameters.
        shift = strength
        out["Base_UV_Offset"] = None if None in (main_u, main_v, shift) else (
            f32(f32(main_u) + f32(shift)), f32(f32(main_v) + f32(shift)), 0.0)
    else:
        out["Base_UV_Offset"] = vec3(main_u, main_v, 0.0)
    gain = p.scalar("颜色贴图强度") if use_colour else 1.0
    out["Base_Refine"] = vec3(1.0, 1.0, gain)
    tint, brightness = p.color("主贴图color"), p.scalar("亮度")
    out["Post Second Add"] = None if None in (tint, brightness) else (
        tuple(f32(f32(c) * f32(brightness)) for c in tint[:3]) + (1.0,))
    if use_colour:
        colour_pan_u = p.scalar("颜色贴图U流动速度") if u_flow else 0.0
        out["Second_UV"] = vec3(p.scalar("颜色贴图_U_Tiling"), p.scalar("颜色贴图_V_Tiling"), colour_pan_u)
        out["Second_UV A"] = 0.0 if u_flow else p.scalar("颜色贴图V流动速度")
        out["Second_Contorl"] = vec3(p.scalar("颜色贴图去色"), 1.0, 0.0)
    else:
        out["Second_UV"], out["Second_UV A"], out["Second_Contorl"] = (1.0, 1.0, 0.0), 0.0, (0.0, 1.0, 0.0)
    weights = p.color("RGB遮罩")
    out["Mask_AlphaSwitch"] = None if weights is None else tuple(f32(c) for c in weights[:3])
    out = {k: (f32(v) if isinstance(v, float) else v) for k, v in out.items()}
    return {k: v for k, v in out.items() if v is not None}, sorted(set(p.missing))


def colour_offset(view):
    """The colour texture's offset (U, V), which the group cannot draw, or None when it is 0 or not compiled in."""
    if statics(view)[USE_COLOUR]:
        return None
    found = (float(view.scalars.get("颜色贴图_U_Offset", 0.0)), float(view.scalars.get("颜色贴图_V_offset", 0.0)))
    return found if any(abs(v) > 0.0 for v in found) else None


def image_roles(view):
    """The texture parameters a copy loads."""
    roles = [MAIN, MASK]
    if not folded(view):
        roles.append(DISTURB)
    if not statics(view)[USE_COLOUR]:
        roles.append(COLOUR)
    return roles


def installed(node, master):
    return [name for name in row_engine.row_of(master).get("requires") or () if name not in node.inputs]


def fill(ctx, material, info, obj):
    """The copy's group values, images and settings. Returns (inputs written, inputs left at the default)."""
    from .. import effect_materials
    master = info.master
    node = effect_materials.group_node(material)
    where = "%s/%s" % (material.name, row_engine.GROUP)
    if node is None:
        row_engine.code(ctx, "warn", "tiaodai_not_installed", "%s has no %s node, so it keeps the template's values"
                        % (material.name, row_engine.GROUP))
        return 0, 0
    missing = installed(node, master)
    if missing:
        row_engine.code(ctx, "warn", "tiaodai_not_installed", "%s: NG_ES_Master has no %s (%s). The copy keeps "
                        "the template's values" % (where, ", ".join(missing), INSTALLER))
        return 0, 0
    row_engine.reset_inputs(node, master)
    view = effect_materials.merged(info.json)
    found, absent = socket_values(view, info.blend)
    written = []
    for name, value in found.items():
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            values.set_socket(socket, value)
            written.append(name)
    if absent:
        row_engine.code(ctx, "warn", "tiaodai_value_missing", "%s: %s in neither the chain nor the master's defaults; "
                        "the inputs they feed keep the interface default" % (where, ", ".join(absent)))
    offset = colour_offset(view)
    if offset is not None:
        row_engine.code(ctx, "warn", "tiaodai_colour_offset", "%s: 颜色贴图 offset %s is not drawn (the group has no "
                        "colour-texture offset)" % (where, tuple(round(v, 6) for v in offset)))
    row_engine.force(ctx, node, master, row_engine.MESH, where)
    row_engine.verified_leaf(ctx, master, info.json, where)
    images(ctx, material, info, view, where)
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = not json_read.base_property(info.json, "TwoSided")
    material.use_transparency_overlap = True
    return len(written) + len(row_engine.forced(master, row_engine.MESH)), len(absent)


def image_node(material, label):
    """A template image node by label (its name carries `.001`), else by name."""
    from .. import model_effects
    return next((n for n in material.node_tree.nodes if n.type == "TEX_IMAGE" and n.label == label), None) \
        or model_effects.image_node_named(material, label)


def extension(path):
    """Extend when the texture's JSON clamps both axes, else Repeat."""
    from pathlib import Path
    data = json_read.load(Path(path).with_suffix(".json")) if path else None
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict) or not str(entry.get("Type", "")).startswith("Texture"):
            continue
        props = entry.get("Properties") or {}
        clamped = props.get("AddressX", "TA_Wrap") == CLAMP and props.get("AddressY", "TA_Wrap") == CLAMP
        return "EXTEND" if clamped else "REPEAT"
    return "REPEAT"


def images(ctx, material, info, view, where):
    from .. import effect_sources, model_effects
    root = effect_sources.root_of(ctx)
    roles = image_roles(view)
    for key, label in IMAGE_OF.items():
        node = image_node(material, label)
        if node is None:
            row_engine.code(ctx, "warn", "image_node_missing", "%s: no image node %s for %s" % (where, label, key))
            continue
        if key not in roles:
            node.image = None                  # not read by this permutation
            continue
        written = view.textures.get(key)
        if not written:
            ctx.report.warn("texture", "%s: the chain binds no %s, so %s stays empty" % (where, key, label))
            node.image = None
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s stays empty"
                                       % (where, key, effect_sources.leaf(effect_sources.norm(written)), label))
            node.image = None
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        node.image = image
        node.interpolation = "Linear"
        node.extension = extension(path)
    dissolve = image_node(material, DISSOLVE_IMAGE)
    if dissolve is not None:
        dissolve.image = None
