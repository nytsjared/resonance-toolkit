"""Write the JSON values onto each material's group node inputs.

Values go on the **group node's inputs in that material**, never on the group datablock:
editing the datablock would change every material at once.
"""

import math
import struct
from pathlib import Path

import bpy

from ..core import json_read, naming, package
from . import routing

# UE writes an angle in degrees; Blender keeps one in radians. Only
# `LightOffset_Pitch` has this socket, on NG_Shader_Character_V1 and NG_Shader_Character_V2.
# Without the conversion Shorekeeper's -15 lands as -859 on screen.
ANGLE_SOCKET = "NodeSocketFloatAngle"

# `X_A`, and `X A` with a space (NG_FireHair, GN_FireHairWPO).
ALPHA_SUFFIXES = ("_A", " A")

# Returned when the JSON has nothing for a socket. Not None, and not False: both are
# values a socket can legitimately take.
MISSING = object()

# The group node(s) that take values, per template.
VALUE_GROUPS = {
    routing.EYE: ("NG_Shader_Eye",),        # one group
    routing.OLD_CHARACTER: ("NG_Shader_Character_V1",),
    routing.NEW_CHARACTER: ("NG_Shader_Character_V2",),
    routing.XINGSTAR_TEMPLATE: (),
    routing.GLASS: ("NG_GlassLensUV", "NG_GlassLens"),
    routing.HEART: ("NG_HeartEffect",),
    routing.EFFECT_SPACE: (),
    routing.DISTORTION: (),     # `distortion.write_values` instead
    # The core first (it is the chain's main group), then the SDF flow and the face animation atlas's UV.
    routing.MONSTER: ("NG_Shader_Monster", "NG_MonsterSDFFlow", "NG_FaceAniAtlasUV"),
    routing.MONSTER_PBR: ("NG_Shader_MonsterPBR",),     # PBR monsters
    routing.REFRACTION: (),     # `refraction.fill` instead
    routing.WPO_HAIR: ("NG_MonsterHairUnlit", "NG_HairStrandUV"),     # `M_Char_WPOHair`
    routing.WEAPON_SP: (),      # `weapon_sp.fill` instead
    routing.IRID_HUE: (),       # `irid_hue.fill` instead
    routing.SPECTRALRIFT: (),   # `spectralrift.fill` instead
    routing.MOTOR: (),          # `motor.fill` instead
    routing.JAEGER: (),         # `jaeger.fill` instead
}
# Groups filled only when the chain turns their switch on (else they keep the template's off, unreported).
GATED = {"NG_FaceAniAtlasUV": "UseFaceAniMap"}
# Template values of the addon's own that no JSON may overwrite.
TEMPLATE_KEPT = {"NG_Shader_MonsterPBR": ("UseAOBaseColor", "AOBaseColorWeight"),
                 # Not a JSON value: the scene's ambient colour, which `scene_colors.wire` links after this pass.
                 "NG_MonsterHairUnlit": ("Ambient Color",)}
# Static switches off when the chain does not name them, not the template's on. The SDF flow's `UseSDFEffect` too (on
# in the template, off in Md00301's Hair, Bangs, Down and Tail, where it washes the hair white).
ABSENT_OFF = {"NG_Shader_MonsterPBR": ("Use_Detail_Base", "Use_Detail_Dust", "Use_RimLight"),
              "NG_MonsterSDFFlow": ("UseSDFEffect",)}
# Static switches on when the chain does not name them: the master's default. A part with SDF and XingHen that leaves
# `UseOutSideSDF` out still draws the XingHen circle; only a part that names it off (Crownless Head) keeps the flow on
# the SDF-flag texels.
ABSENT_ON = {"NG_MonsterSDFFlow": ("UseOutSideSDF",)}
# 0 when neither the chain nor the master names them: never the template's EmissionColor (12, 12, 12), which draws
# white patches on Md00301's Tail.
ABSENT_ZERO = {"NG_Shader_Monster": ("EmissionColor", "Main_EmissionPower", "SDFColor")}
# The toon monster core's two PBR switches are off when the chain does not name them, as in the master: `UsePBR` off
# draws the albedo with no PBR term (the Stalkers); `UsePBRMask` off reads the constant `Metalllic` / `Roughness` and
# `PBRRate` instead of the normal map's blue and alpha and `PBRRateIntensity` (the Thundstaff).
# `UseAlphaBlendMode` drops the emission band's x Lit; absent = off, the legacy path. Skipped while the
# installed shader has no such input.
ABSENT_OFF["NG_Shader_Monster"] = ("UsePBR", "UsePBRMask", "UseAlphaBlendMode")
# The monster hair WPO's strand cut is on only where the chain turns `UseFireHair` on (Lorelei, not Jue).
ABSENT_OFF["NG_MonsterHairUnlit"] = ("UseFireHair",)
# The cores that read the chain over the master's `CachedExpressionData` defaults (child -> parent ->
# master).
MASTER_VIEW = (routing.MONSTER, routing.MONSTER_PBR, routing.WPO_HAIR)

# The switches that are not name matches. These are node **group** names, not the
# template material names: `WW_Shader_Character_V1` is the material, and the group
# node inside it carries `NG_Shader_Character_V1`.
TRANSLUCENCY = "NG_Translucency"
IS_FACE_GROUP = "NG_Shader_Character_V1"
# Both merged groups take the role switches.
ROLE_GROUPS = ("NG_Shader_Character_V1", "NG_Shader_Character_V2")
IS_FACE = "IsFace"
IS_HAIR = "IsHair"          # the merged group's hair half
EMISSION = "Emission"
EMISSION_COLOR = "EmissionColor"
EMISSION_GROUPS = ("NG_Shader_Character_V1", "NG_Shader_Character_V2")
ALPHA_PART = "Alpha"
USE_TRANSLUCENT = "UseTranslucent"
# The cloth switch does not make a part see-through: the game draws the cloth opaque and blends only its
# `_HETA` companion over a body part that stamps the stencil (`heta.py`). Kept for the tests and the report.
USE_TRANSLUCENT_CLOTH = "UseTranslucentCloth"
USE_FURRY = "UseFurry"
USE_MASK_OPACITY_A = "UseMaskOpacityA"      # the monster opacity gate
# The DarkTide detail normal on the monster core: `UseDetailNormal` on where the chain names a `DetailNormalTex` or sets
# `UseBumpOffset` (provisional), on DarkTide chains only; the rest are name matches there and never written elsewhere (off gives exactly the plain
# `Normal Map`).
MONSTER_CORE = "NG_Shader_Monster"
USE_DETAIL_NORMAL, USE_BUMP_OFFSET = "UseDetailNormal", "UseBumpOffset"
DETAIL_NORMAL_INPUTS = ("DetailNormalStrength", "DetailNormalTexUV", "DetailNormalTexUV A")
DETAIL_NORMAL_IMAGES = ("DetailNormalTex", "RangeMaskTex")
# `BasePropertyOverrides.BlendMode` values that mean the material is see-through. A translucent material cuts by its
# opacity like a masked one does (a weapon's effect slot that keeps thin strands in MainTex.a).
BLEND_MODE = "BlendMode"
SEE_THROUGH_BLENDS = ("BLEND_Masked", "BLEND_Translucent")
# The new body's own blend-mode switch: mirrors the JSON. On
# NG_Shader_Character_V2 the body role only; face and hair are set off.
BLEND_MASKED = "BLEND_Masked"
BLEND_TRANSLUCENT = "BLEND_Translucent"
# The master whose opacity has no UseTranslucent switch.
COM_SPECIAL = "M_Char_Com_Special"
BLEND_GROUPS = ("NG_Shader_Character_V2",)
# The old core's face-style ramp on a body: the ramp colour follows the light's angle around the head and the mask's blue
# channel, as on the face, instead of the surface direction.
USE_FACE_RAMP = "UseFaceRamp"
# V2 switches with a rule for a JSON chain that leaves them unset: the body's light pitch on, PBR
# off on every role.
V1_GROUP = "NG_Shader_Character_V1"
V2_GROUP = "NG_Shader_Character_V2"
USE_LIGHT_PITCH = "UseLightOffset_Pitch"
USE_PBR = "UsePBR"
# The game forms, on for V2 body and face.
USE_GAME_SWITCHES = ("UseGameSolidShadow", "UseGameRT1zMask", "UseGameSpecSign",
                     "UseGameSpecMask")
USE_BREATH_LIGHT = "UseBreathLight"
USE_TYPE_MASK = "UseTypeMask"
# `M_CharV2_Com`'s values for keys a V2 body or face chain leaves unset (read from the master
# export; the group's own defaults are the hair's). The master is hashed in its JSON, so they
# live here. `MatcapMaxMip` stays 5: the master's 10 is outside the atlas range. No `n_RampID`
# and no `n_RampInt`: the template's own (RampID 2, 2, 2, 2, 2, for shading reasons) stay when
# the chain is silent, not the master's 0/1/2/4/4.
V2_MASTER = {
    "ShadowProcess": 0.5, "ShadowWidth": 0.01,
    "SolidShadowProcess": 0.2, "SolidShadow_RampPosition": 0.2, "SolidShadowWidth": 0.1,
    "SolidShadowStrength": 1.0,
    "SkinMin": 5.0, "SkinMax": 5.0,
    "MetalMatCapBack": 4.0, "ExtraMatcapMin": 5.0, "ExtraMatcapMax": 5.0, "MatcapMaxMip": 5.0,
    "0_Roughness": 0.9, "1_Roughness": 0.9, "2_Roughness": 0.9, "3_Roughness": 0.9,
    "4_Roughness": 0.9,
    "DamageIntensity": 0.0,
    "SkinSubsurfaceColor": (0.5, 0.228, 0.034, 1.0),
}
# The lens inputs no JSON carries. A note, not a warning.
LENS_INVENTED = ("ThickAxis",)
LENS_GROUP = "NG_GlassLens"
USE_THICK_COLOR = "UseThickColor"
NEW_SHADING = "NewShading"

# The Bangs AOV node sits at the top level of the new template (V2), so each copy
# has its own. White marks the bangs half, black the hair. The AOV is a colour one, so the
# node's `Color` input is what carries it; its `Value` input is not used.
BANGS_AOV = "BangsAOV"
BANGS_AOV_INPUT = "Color"
# The old-character template (V1) writes its AOVs through one `NG_AOVs` group node; its only
# unlinked input, `BangsMask`, is black by default and white on the bangs.
AOV_GROUP = "NG_AOVs"
AOV_BANGS_INPUT = "BangsMask"
BANGS_AOV_ON = (1.0, 1.0, 1.0, 1.0)
BANGS_AOV_OFF = (0.0, 0.0, 0.0, 1.0)

# The eye's UV node. `UseDifferentColorEyes` means the two eyes take their colour
# from different parts of the texture, which lives on a second UV map. `HDMFUV`, the other
# UV node in the same material, stays on UV0 either way.
EYE_UV_NODE = "EyeUV"
DIFFERENT_EYES = "UseDifferentColorEyes"
DEFAULT_EYE_UV = "UV0"
DIFFERENT_EYES_UV = "UV2"

# The Tacet Mark's colours. The XingStar template takes no other JSON value (its group's other defaults are the
# addon's), but a mark may have a colour of its own: every Role and NPC star material sets these black, as the template
# does; Abby's (`MI_NM006Star`) sets them red.
XINGHEN_GROUP = "NG_XingHen"
XINGHEN_COLOURS = ("SDFColor", "SDFColor02")

# The eye's one JSON Vector spread over five inputs.
PARALLAX_GROUP = "NG_Parallax"
PARALLAX_OFFSET = "ParallaxOffset"


def group_node(material, tree_name):
    """The group node by its node tree's name, Blender suffix stripped."""
    if material is None or material.node_tree is None:
        return None
    for node in material.node_tree.nodes:
        if (node.type == "GROUP" and node.node_tree is not None
                and naming.same(node.node_tree.name, tree_name)):
            return node
    return None


# -------------------------------------------------------------------- name matches

# Every socket takes its own key, 0 included: `NG_Shader_Character_V2` has an `n_ScaleArea`
# input of its own, so the JSON's `n_ScaleArea` is not folded into `n_Scale`.
SCALE_AREA_SUFFIX = "_ScaleArea"


def value_for(socket, material_json, name):
    """The value for one socket, or MISSING.

    The name has to match a JSON key exactly: case, spaces, brackets, CJK and typos
    included. A panel makes no difference to a name.
    """
    kind = socket.type
    scalars, switches, colors = (material_json.scalars, material_json.switches,
                                 material_json.colors)

    key = name
    if kind in ("VALUE", "INT"):
        if key in scalars:
            return scalars[key]
        if key in switches:
            return 1 if switches[key] else 0
    elif kind == "BOOLEAN":
        if key in switches:
            return bool(switches[key])
        if key in scalars:
            # Covers keys like UseUVGradient_DYN, which arrive as a scalar.
            return scalars[key] > 0.5
    elif kind == "RGBA":
        if key in colors:
            return colors[key]
    elif kind == "VECTOR":
        if key in colors:
            return colors[key][:3]
    # A colour the JSON writes whole that the group splits into two sockets: RGB into `X` (a
    # vector or colour, above) and A into the float `X_A` (`Sparkle_UV_Switch`, the eye's
    # `HeightLight_Color`; `X A` with a space on FireHair's `WPOTexSW A`). Only when `X_A` has no key of its own.
    if kind == "VALUE":
        for suffix in ALPHA_SUFFIXES:
            if name.endswith(suffix):
                colour = colors.get(name[:-len(suffix)])
                if colour is not None and len(colour) > 3:
                    return colour[3]
    return MISSING


# The template's own values, for a State Switch to put back before the next state writes its
# JSON. Without them a key one state names and the other does not keeps the previous state's
# value: Jingran's second state names an `EmissionColor`, his first does not, and going back
# would leave the second state's glow on. Images are kept the same way
# (`materials.TEMPLATE_IMAGES`); this does it for the value groups' unlinked inputs.
TEMPLATE_VALUES = "ww_template_values"


def plain(value):
    """A socket value as an ID property can hold it, or None. A menu's value is text, which is not kept (an empty
    one would otherwise read as an empty vector)."""
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return None
    try:
        return [float(v) for v in value]
    except (TypeError, ValueError):
        return None


def template_values(material, template):
    """{group: {input identifier: value}} for the value groups of a fresh copy."""
    found = {}
    for tree in VALUE_GROUPS.get(template, ()):
        node = group_node(material, tree)
        if node is None:
            continue
        found[tree] = {s.identifier: value for s in node.inputs
                       if not s.is_linked and hasattr(s, "default_value")
                       and (value := plain(s.default_value)) is not None}
    return found


def reset_to_template(material, template, report=None):
    """Put the value groups back to the template's values. The snapshot taken at the copy,
    else (a character set up before it existed) the template material as it is now.
    Returns the number of inputs written."""
    snapshot = material.get(TEMPLATE_VALUES)
    if snapshot is None:
        from . import materials
        source = materials.find_template(template)
        snapshot = template_values(source, template) if source is not None else None
    if snapshot is None:
        if report is not None:
            report.warn("value", "%s: no template values to go back to, so a value the new "
                                 "state does not name keeps the old state's" % material.name)
        return 0
    written = 0
    for tree, inputs in dict(snapshot).items():
        node = group_node(material, tree)
        if node is None:
            continue
        for socket in node.inputs:
            value = inputs.get(socket.identifier)
            if value is None or socket.is_linked or not hasattr(socket, "default_value"):
                continue
            write(socket, tuple(value) if isinstance(value, (list, tuple))
                                    or hasattr(value, "to_list") else value)
            written += 1
    return written


def write(socket, value):
    """Set `socket.default_value`, unless the socket already holds exactly what the write would store. Every write
    sends an update through the file, which costs more the more materials it holds, and filling a copy writes most
    of its sockets more than once (the template's default, the row's, the material's own value)."""
    if not _holds(socket.default_value, value):
        socket.default_value = value


def _stored(value):
    """A float as a socket stores it (32-bit)."""
    return struct.unpack("f", struct.pack("f", value))[0]


def _holds(current, value):
    try:
        if isinstance(current, bool) or isinstance(current, int):
            return type(value) in (bool, int) and current == value
        if isinstance(current, float):
            return type(value) in (int, float) and current == _stored(float(value))
        if isinstance(current, str) or current is None or isinstance(current, bpy.types.ID):
            return current == value
        held, new = tuple(current), tuple(value)
        return len(held) == len(new) and all(type(b) in (int, float) and a == _stored(float(b))
                                             for a, b in zip(held, new))
    except (TypeError, ValueError, OverflowError, struct.error):
        return False


def set_socket(socket, value):
    """Write a value in whatever shape the socket wants. Returns what was written."""
    if socket.type == "INT":
        written = int(round(value))
    elif socket.type == "BOOLEAN":
        written = bool(value)
    elif socket.type == "RGBA":
        written = tuple(value)[:4]
    elif socket.type == "VECTOR":
        written = tuple(value)[:3]
    elif socket.bl_idname == ANGLE_SOCKET:
        written = math.radians(float(value))
    else:
        written = float(value)
    write(socket, written)
    return written


def took_the_value(socket, written):
    """Did the socket keep what it was given?

    A Factor socket clamps to 0..1 and says nothing, and any subtype could coerce. Reading
    back turns a silent change into a report line.
    """
    got = socket.default_value
    if socket.type == "BOOLEAN":
        return bool(got) == bool(written)
    if socket.type in ("RGBA", "VECTOR"):
        return all(abs(float(a) - float(b)) <= 1e-5 * max(1.0, abs(float(b)))
                   for a, b in zip(tuple(got), tuple(written)))
    return abs(float(got) - float(written)) <= 1e-5 * max(1.0, abs(float(written)))


def write_matches(node, material_json, handled=(), report=None, where=""):
    """Every unlinked input whose name is a JSON key. Returns (written, missed).

    A linked input is skipped: it is fed by a node, so a value written there does nothing
    and reporting it as missing would bury the real gaps.
    """
    written, missed = [], []
    for socket in node.inputs:
        if socket.is_linked or socket.name in handled:
            continue
        value = value_for(socket, material_json, socket.name)
        if value is MISSING:
            missed.append(socket.name)
            continue
        given = set_socket(socket, value)
        written.append(socket.name)
        if report is not None and not took_the_value(socket, given):
            report.warn("value", "%s.%s would not take %s and holds %s instead"
                                 % (where, socket.name, given, socket.default_value))
    return written, missed


# ------------------------------------------------------------------ special switches

def set_switch(node, name, value, handled):
    """Set a switch by name if the group has it, and mark it as dealt with."""
    if node is None or name not in node.inputs:
        return False
    write(node.inputs[name], bool(value))
    handled.setdefault(naming.strip_suffix(node.node_tree.name), set()).add(name)
    return True


def bangs_aov(ctx, name, material):
    """The bangs mask is white on the Bangs part and black otherwise, either way.

    The new template (V2) carries a `BangsAOV` node; the old one (V1) an `NG_AOVs` group node
    with a `BangsMask` input. Both at the material's top level, so a copy gets its own and the two
    halves can differ.
    """
    if material.node_tree is None:
        return False
    node = material.node_tree.nodes.get(BANGS_AOV) or naming.find(
        material.node_tree.nodes, BANGS_AOV)
    input_name = BANGS_AOV_INPUT
    if node is None:
        node = group_node(material, AOV_GROUP)
        input_name = AOV_BANGS_INPUT
    if node is None:
        return False
    socket = node.inputs.get(input_name)
    if socket is None:
        # GustlingWaters_V2's NG_AOVs has no BangsMask (the bangs shadow is not a compositor
        # pass): a missing input is a no-op. Older shader files still have it.
        return False
    # Which part carries the bangs is a per-model answer, so that the mask and
    # the bangs collection mark the same faces. The models in `routing.BANGS_FROM_HAIR` keep
    # theirs on `Hair`.
    on = routing.part_kind(name) == routing.bangs_part_kind(ctx.model_path)
    write(socket, BANGS_AOV_ON if on else BANGS_AOV_OFF)
    return True


def has_key(material_json, key):
    """Does the JSON chain (child over parent) say anything about `key`?"""
    return (key in material_json.switches or key in material_json.scalars
            or key in material_json.colors)


def monster_flag(material_json, key):
    """A monster JSON's flag as a number: the static switch when the chain has one, else the scalar
    (`UseTranslucent` is a scalar on some monster masters), else 0."""
    if key in material_json.switches:
        return 1.0 if material_json.switches[key] else 0.0
    return float(material_json.scalars.get(key, 0.0) or 0.0)


def set_value(node, name, value, handled):
    """Write a value by name if the group has it, and mark it as dealt with."""
    if node is None or name not in node.inputs:
        return False
    set_socket(node.inputs[name], value)
    handled.setdefault(naming.strip_suffix(node.node_tree.name), set()).add(name)
    return True


def v2_defaults(ctx, name, material, material_json, handled):
    """NG_Shader_Character_V2's rules beyond the name matches. A value in the JSON chain (the
    character MI, then `MI_CharV2_Body` / `_Face` / `_Hair`) is written by the name matches as
    usual; these fill what the chain leaves unset, and set the switches no JSON carries.

    * every role: `UsePBR` off when unset
    * body: `UseLightOffset_Pitch` on when unset
    * body and face: the four `UseGame*` switches on; the master's values for unset keys
      (`V2_MASTER`), not the group's hair defaults; `UseBreathLight` off when unset

    `UseRegionID` and `UseRampIDMask` are the JSON's alone, by name: a rule of their own would
    turn `UseRampIDMask` on for faces whose JSON never names it.
    """
    node = group_node(material, V2_GROUP)
    if node is None:
        return
    role = routing.role_of(name)
    if not has_key(material_json, USE_PBR):
        set_switch(node, USE_PBR, False, handled)
    if role == "body" and not has_key(material_json, USE_LIGHT_PITCH):
        set_switch(node, USE_LIGHT_PITCH, True, handled)
    if role == "hair":
        return
    for switch in USE_GAME_SWITCHES:
        set_switch(node, switch, True, handled)
    # The breath light off unless the JSON chain names it.
    if not has_key(material_json, USE_BREATH_LIGHT):
        set_switch(node, USE_BREATH_LIGHT, False, handled)
    for key, value in V2_MASTER.items():
        if not has_key(material_json, key):
            set_value(node, key, value, handled)


def eye_uv(ctx, name, material, material_json):
    """The eye reads a second UV map when `UseDifferentColorEyes` is on.

    Only the node named `EyeUV`. `HDMFUV` sits in the same material and stays put.
    """
    if routing.part_kind(name) != "Eye" or material.node_tree is None:
        return False
    node = material.node_tree.nodes.get(EYE_UV_NODE)
    if node is None or not hasattr(node, "uv_map"):
        ctx.report.warn("value", "%s has no %s UV node" % (material.name, EYE_UV_NODE))
        return False

    different = bool(material_json.switches.get(DIFFERENT_EYES))
    wanted = DIFFERENT_EYES_UV if different else DEFAULT_EYE_UV
    from ..importer import mesh_split
    obj = mesh_split.object_for(ctx, name) or ctx.mesh
    if different and obj is not None:
        present = [layer.name for layer in obj.data.uv_layers]
        if wanted not in present:
            ctx.report.warn("value", "%s asks for %s but %s has only %s"
                                     % (DIFFERENT_EYES, wanted, obj.name,
                                        ", ".join(present) or "none"))
            return False
    node.uv_map = wanted
    return different


def special_switches(ctx, name, material, material_json, handled):
    """The switches that are not plain name matches: IsFace, IsHair, UseFaceRamp on V1, the V2 defaults,
    UseBreathLight on V1, Emission, UseTypeMask on Role hair, the PartC, diamond and skin-mask
    rules, the lens's UseThickColor, UseTranslucent, the DarkTide detail normal, BLEND_Masked
    and UseFurry. Returns the material's UseTranslucent."""
    part = routing.part_of(name)

    # IsFace: on for the Face part, off otherwise; IsHair on for Hair and Bangs. Set explicitly
    # either way; never both.
    kind = routing.part_kind(name)
    for tree in ROLE_GROUPS:
        node = group_node(material, tree)
        for switch, on in ((IS_FACE, kind == "Face"), (IS_HAIR, kind in routing.HAIR_KINDS)):
            if node is not None and not set_switch(node, switch, on, handled):
                ctx.report.warn("value", "%s has no %s input" % (tree, switch))
    # UseFaceRamp on V1: on for a part that is not the face when its chain turns the switch on; off on the face, which
    # takes the face ramp whatever the switch says. Nothing is written while the installed shader has no such input.
    set_switch(group_node(material, V1_GROUP), USE_FACE_RAMP,
               kind != "Face" and bool(material_json.switches.get(USE_FACE_RAMP)), handled)
    v2_defaults(ctx, name, material, material_json, handled)
    # On V1 the JSON's `UseBreathLight` would turn the pulse on for 26 Role bodies; V1 takes the
    # role value, off, as the pulse is not built.
    set_switch(group_node(material, V1_GROUP), USE_BREATH_LIGHT, False, handled)

    # Emission: on only when the JSON's EmissionColor is
    # not black (RGB; its alpha is not a colour). Still off on an old-generation part named
    # Alpha -- V1 keeps its transparency mask in MainTex.a, so emission there would light up
    # the cutout.
    colour = material_json.colors.get(EMISSION_COLOR)
    emission = (colour is not None and any(float(c) > 0.0 for c in tuple(colour)[:3])
                and not (ctx.generations.of(name) == "old" and ALPHA_PART in part))
    # UseTypeMask: on for Role hair unless the JSON chain names it. The V1 template's node holds
    # it off, and almost no hair JSON sets it. NPC, weapon and prop chains follow the PartC rules
    # instead.
    from ..core import kinds
    from . import partc
    if (routing.role_of(name) == "hair" and not has_key(material_json, USE_TYPE_MASK)
            and kinds.rules_of(material_json) is None):
        for tree in ROLE_GROUPS:
            set_switch(group_node(material, tree), USE_TYPE_MASK, True, handled)
    for tree in EMISSION_GROUPS:
        set_switch(group_node(material, tree), EMISSION, emission, handled)

    # The PartC rules on NPC, weapon and prop chains.
    partc.apply(ctx, name, material, material_json, handled, set_switch, set_value)
    # The crystal hair's rules, on `UseDiamond` materials only.
    from . import diamond
    diamond.apply(ctx, name, material, material_json, handled, set_switch, set_value)
    # UseSkinMask: one rule for every chain, after PartC and the diamond.
    from . import skin_mask
    skin_mask.apply(ctx, name, material, material_json, handled, set_switch)

    translucent = bool(material_json.switches.get(USE_TRANSLUCENT))
    from ..core import kinds
    if (translucent and kinds.rules_of(material_json) == kinds.NPC_RULES
            and not material_json.overrides.get(BLEND_MODE)):
        # An NPC's opaque material (no blend mode in its chain) draws solid whatever the switch says (Jingwei's body).
        translucent = False
    if material_json.switches.get(routing.BLUR_GLASS):
        # The refraction only works through the transparent branch: with UseTranslucent off,
        # NG_BlurGlass's Opacity reaches nothing (Mone's legs).
        translucent = True
    if routing.is_lens(material_json):
        # WW_Glass is a translucent shader through and through; its
        # template has UseTranslucent on, and a lens JSON's own switch must not undo it.
        translucent = True
        # UseThickColor from the static switch, explicitly either way. Yuanwu's JSON has no
        # such key and the template node is on, which lit his thick band; the game has it off.
        set_switch(group_node(material, LENS_GROUP), USE_THICK_COLOR,
                   material_json.switches.get(USE_THICK_COLOR), handled)
    if routing.is_xingstar(name):
        # The Tacet Mark is always translucent. Its JSON (a library parent) has no
        # UseTranslucent key, so reading the switch would turn it off.
        translucent = True
    if ctx.generations.of(name) == "old" and ALPHA_PART in part:
        # An old-shading Alpha part is translucent whether or not the JSON says
        # so. Augusta's Alpha JSON has no UseTranslucent key at all.
        translucent = True
    if (material_json.overrides.get(BLEND_MODE) in SEE_THROUGH_BLENDS
            and not material_json.switches.get(USE_FURRY)):
        # The material's own blend mode says the game draws it with transparency, though no
        # switch does: Daniya's Up01 has holes and none of the rules above. Fur materials are
        # masked for their fur and clip through UseFurry, so they are left alone.
        translucent = True
    if (json_read.base_property(material_json, BLEND_MODE) == BLEND_TRANSLUCENT
            and any(naming.strip_suffix(Path(p).stem) == COM_SPECIAL
                    for p in getattr(material_json, "parents", ()) or ())):
        # `M_Char_Com_Special` has no UseTranslucent switch: with the translucent blend mode its opacity is always
        # drawn, whatever the chain says (an NPC's visor that sets no UseTranslucent).
        translucent = True
    if (routing.is_monster(material_json) and not routing.is_monster_pbr(material_json)
            and not material_json.switches.get(USE_FURRY)):
        # On an `M_CharMonster*` material Masked alone means nothing: see-through only with BLEND_Masked,
        # UseMaskOpacityA on and UseTranslucent >= 0.5 (either may be a scalar in a monster JSON). Md00301's Up01 is
        # Masked, its MainTex alpha the emission / shadow band.
        translucent = (json_read.base_property(material_json, BLEND_MODE) == BLEND_MASKED
                       and monster_flag(material_json, USE_MASK_OPACITY_A) >= 0.5
                       and monster_flag(material_json, USE_TRANSLUCENT) >= 0.5)
    set_switch(group_node(material, TRANSLUCENCY), USE_TRANSLUCENT, translucent, handled)
    detail_normal(ctx, material, material_json, handled)
    # The body group's BLEND_Masked input mirrors the JSON's blend mode, explicitly
    # either way. Not a name match: the JSON carries it as a value, not a parameter.
    for tree in BLEND_GROUPS:
        set_switch(group_node(material, tree), BLEND_MASKED,
                   material_json.overrides.get(BLEND_MODE) == BLEND_MASKED
                   and routing.role_of(name) == "body", handled)
    # UseFurry on every Translucency, explicitly either way: on only when
    # the JSON says so. Fur materials often have UseTranslucent off and still clip.
    node = group_node(material, TRANSLUCENCY)
    if node is not None and not set_switch(node, USE_FURRY,
                                           material_json.switches.get(USE_FURRY), handled):
        ctx.report.warn("fur", "%s has no %s input -- the shader .blend is older than "
                               "the fur setup" % (TRANSLUCENCY, USE_FURRY))
    return translucent


def detail_normal(ctx, material, material_json, handled):
    """`UseDetailNormal` on a DarkTide chain that names a `DetailNormalTex` or sets `UseBumpOffset`; on any other
    monster the four inputs are marked handled, so not even a name match writes them.

    The DarkTide parts that leave `UseBumpOffset` unset or false still name their own detail map and mask, so the
    detail is taken as compiled for them too (a provisional rule until a draw of one is checked)."""
    node = group_node(material, MONSTER_CORE)
    if node is None:
        return
    if not routing.is_dark_tide(material_json):
        handled.setdefault(MONSTER_CORE, set()).update((USE_DETAIL_NORMAL,) + DETAIL_NORMAL_INPUTS)
        return
    if USE_DETAIL_NORMAL not in node.inputs:
        ctx.report.warn("value", "%s: %s has no %s -- %s"
                                 % (material.name, MONSTER_CORE, USE_DETAIL_NORMAL, package.OLDER_SHADER))
        return
    on = bool(material_json.switches.get(USE_BUMP_OFFSET)) or DETAIL_NORMAL_IMAGES[0] in material_json.textures
    set_switch(node, USE_DETAIL_NORMAL, on, handled)
    if on:
        nodes = material.node_tree.nodes
        empty = [n for n in DETAIL_NORMAL_IMAGES if nodes.get(n) is None or nodes[n].image is None]
        if empty:
            ctx.report.warn("texture", "%s: %s on with no image in %s (the slot stays unset)"
                                       % (material.name, USE_DETAIL_NORMAL, ", ".join(empty)))


def eye_parallax(ctx, name, material, material_json, handled):
    """One JSON Vector over five inputs: UL = -R, UR = R, VL = VR = G, bias = B.

    The U offset mirrors between the eyes. It is UL that takes the negative: the other way
    round puts a kink in the middle of the iris.
    """
    node = group_node(material, PARALLAX_GROUP)
    if node is None:
        return
    offset = material_json.colors.get(PARALLAX_OFFSET)
    if offset is None:
        ctx.report.warn("value", "%s has no %s, so the eye parallax inputs keep their "
                                 "defaults" % (name, PARALLAX_OFFSET))
        return
    red, green, blue = offset[0], offset[1], offset[2]
    mapping = (("ParallaxOffset_UL", -red), ("ParallaxOffset_UR", red),
               ("ParallaxOffset_VL", green), ("ParallaxOffset_VR", green),
               ("ParallaxDepthBias", blue))
    done = handled.setdefault(PARALLAX_GROUP, set())
    for socket_name, value in mapping:
        if socket_name in node.inputs:
            write(node.inputs[socket_name], value)
            done.add(socket_name)
        else:
            ctx.report.warn("value", "%s has no input named %s"
                                     % (PARALLAX_GROUP, socket_name))


def xingstar_colours(material, material_json):
    """The mark's two colours from the chain, where it names them; the rest of the group keeps the template's."""
    node = group_node(material, XINGHEN_GROUP)
    if node is None:
        return
    for key in XINGHEN_COLOURS:
        socket = node.inputs.get(key)
        if socket is None or socket.is_linked:
            continue
        value = value_for(socket, material_json, key)
        if value is not MISSING:
            set_socket(socket, value)


def lens_leftovers(ctx, material, material_json):
    """Lens parameters in the JSON that no socket of either lens group has.

    Only the lens's own namespace counts -- the `HL*`/colour/opacity names the two groups
    are built from -- so the switches every material carries are not listed.
    """
    sockets = set()
    for tree in VALUE_GROUPS[routing.GLASS]:
        node = group_node(material, tree)
        if node is not None:
            sockets.update(s.name for s in node.inputs)
    keys = set(material_json.scalars) | set(material_json.colors)
    lens_words = ("HL", "MatCap", "MaCap", "Reflec", "Opacity", "Edge", "Thick",
                  "Environment", "BaseColor")
    unused = sorted(k for k in keys if k not in sockets and k.startswith(lens_words))
    if unused:
        ctx.report.warn("value", "%s: lens parameters in the JSON with no socket: %s"
                                 % (material.name, ", ".join(unused)))


# -------------------------------------------------------------------------------- the run

def share_npc_skin_color(ctx):
    """One skin colour for an NPC's parts. Its `SkinColor` is set on some parts' materials (the face and the lower body)
    and left to the dye parent's default on others (the upper body), so the parts would be two skins. A part with none
    takes the colour another part of the same model has."""
    from ..core import kinds
    npc = [j for j in ctx.json.values() if j is not None and kinds.rules_of(j) == kinds.NPC_RULES]
    colour = next((j.colors["SkinColor"] for j in npc if j.colors.get("SkinColor") is not None), None)
    if colour is None:
        return
    for material_json in npc:
        if material_json.colors.get("SkinColor") is None:
            material_json.colors["SkinColor"] = colour


def run(ctx):
    """Every value write, over every material the import made. Returns {material:
    UseTranslucent}. The outline copies take their values in `outlines.prepare`."""
    translucency = {}
    share_npc_skin_color(ctx)

    for name, material in ctx.materials.items():
        material_json = ctx.json[name]
        template = routing.template_for(name, ctx.generations.of(name), material_json)
        if template in (routing.EFFECT_SPACE, routing.DISTORTION, routing.REFRACTION, routing.SPECTRALRIFT):
            # Materials kept as they were set up by hand: not even the special switches. The
            # distortion's name matches are `distortion.write_values`.
            continue
        handled = {}

        translucency[name] = special_switches(ctx, name, material, material_json, handled)
        bangs_aov(ctx, name, material)
        eye_uv(ctx, name, material, material_json)
        eye_parallax(ctx, name, material, material_json, handled)
        if template == routing.MONSTER:
            from .monster import face_ani
            face_ani.apply(ctx, name, material, material_json)      # the atlas's UV set

        for tree in VALUE_GROUPS.get(template, ()):
            if tree in GATED and not material_json.switches.get(GATED[tree]):
                continue
            node = group_node(material, tree)
            if node is None:
                ctx.report.warn("value", "%s has no %s node" % (material.name, tree))
                continue
            kept = set(TEMPLATE_KEPT.get(tree, ()))
            for switch in ABSENT_OFF.get(tree, ()):
                if switch in node.inputs and switch not in material_json.switches:
                    write(node.inputs[switch], False)
                    kept.add(switch)
            for switch in ABSENT_ON.get(tree, ()):
                if switch in node.inputs and switch not in material_json.switches:
                    write(node.inputs[switch], True)
                    kept.add(switch)
            # The PBR core reads the chain over the master's defaults; the toon monster core too.
            view = (json_read.with_master_defaults(material_json)
                    if template in MASTER_VIEW else material_json)
            for socket_name in ABSENT_ZERO.get(tree, ()):
                socket = node.inputs.get(socket_name)
                if socket is not None and not socket.is_linked and not has_key(view, socket_name):
                    set_socket(socket, (0.0, 0.0, 0.0, 0.0) if socket.type == "RGBA" else 0.0)
                    kept.add(socket_name)
            if tree == "NG_Shader_Character_V2":
                from . import hair_halftone
                hair_halftone.apply(ctx, node, material_json)
                kept |= hair_halftone.names()
            _written, missed = write_matches(
                node, view, handled.get(tree, set()) | kept,
                report=ctx.report, where="%s/%s" % (material.name, tree))
            if template == routing.GLASS:
                invented = [m for m in missed if m in LENS_INVENTED]
                missed = [m for m in missed if m not in LENS_INVENTED]
                if invented:
                    ctx.report.note("%s/%s: %s keeps its default -- no JSON carries it"
                                    % (material.name, tree, ", ".join(invented)))
            if missed:
                # Per material, the group inputs that got no JSON value. They keep
                # the template's default, which is what a missing key inherits anyway.
                ctx.report.warn("value", "%s/%s kept %d default(s): %s"
                                         % (material.name, tree, len(missed),
                                            ", ".join(missed)))

        if template == routing.GLASS:
            lens_leftovers(ctx, material, material_json)
        if template == routing.XINGSTAR_TEMPLATE:
            xingstar_colours(material, material_json)

        # Runtime values the game is known to render with, over the JSON, last.
        from . import runtime_values
        runtime_values.apply(ctx, name, material, template)

    return translucency
