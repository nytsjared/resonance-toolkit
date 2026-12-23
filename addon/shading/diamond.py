"""Kmola's crystal hair: the `UseDiamond` materials on `NG_Shader_Character_V1`.

The shader `.blend` carries the diamond groups already (`NG_DiamondLayer` inside the V1 core, `NG_ConstMR`,
`NG_UVToBlender`) and the template's `Diamond_MainTex` closure zone, so nothing is re-appended
here. A material is a diamond material when its JSON turns `UseDiamond` on -- in the export, Kmola's
`Hair_2` / `Bangs_2` (V2) and `Hair_3` / `Bangs_3` (V3). The value rules apply to those only:
the other `M_Char_Com_Special` MIs are not verified against the game.

    values  `apply`     -- the value rules, after PartC, before the name matches
    stage 6 `const_mr`  -- V3: constant Metalllic / Roughness when `使用PBRMask` is off
    routing             -- `Diamond_MainTex` into the template's closure zone; MatCapTex kept
                           as the template's packed image
"""


from . import values
from ..core import reroute

USE_DIAMOND = "UseDiamond"
PBR_MASK = "使用PBRMask"
# The Boolean sub-switches, ON where the JSON is silent (the compiled permutation).
SUB_SWITCHES = ("UseDiamond_LocalMask", "UseDiamond_UV_Panner", "UseDiamond_Star",
                "UseDiamond_Flash")
UNSET_ON = ("UseMatCap",) + SUB_SWITCHES
# Linked in the template; `UseSkinMask` is `skin_mask.py`'s.
NEVER = ("UseFaceAniMap", "UseSkinMask")
SWITCH_PREFIX = "Use"
TWO_SIDED, TWO_SIDED_OVERRIDE = "TwoSided", "bOverride_TwoSided"
# The game's nlerp gate needs |pitch| >= 0.5; below it the offset does nothing.
PITCH, PITCH_GATE = "LightOffset_Pitch", 0.5
# JSON key -> socket, where the names differ.
RENAMED = (("PBRRate", "PBRRateIntensity"), ("OpacityScale", "OpacityIntensity"))
SHADOW_PAIR = ("ShadowHi", "ShadowLo")
SHADOW_WIDTH = "ShadowWidth"
# SolidShadowView 0.9, for the compiled permutation's literal SolidShadowWidth 0.1.
SOLID_SHADOW_VIEW = ("SolidShadowView", 0.9)
TOON_PLUS = "UseToonPlus"
TOON_PLUS_OFF = (("MaskShadowOffsetStrength", 0.0), ("ShadowOffsetAdjustFactor", 0.0),
                 ("ShadowOffsetPower", 1.0))
TOON_SPECULAR = "UseToonSpecular"
SPEC_STRENGTH = "SpecStrength"

CONST_MR = "NG_ConstMR"
CONST_MR_NODE = "ConstMR"
CONST_MR_LABEL = "ConstMR (Metalllic / Roughness)"
NORMAL_NODE = "PM_Normals"
CONST_MR_VALUES = ("Metalllic", "Roughness")


def is_diamond(material_json):
    return bool(material_json is not None and material_json.switches.get(USE_DIAMOND))


# ---------------------------------------------------------------------------- value rules

def apply(ctx, name, material, material_json, handled, set_switch, set_value):
    """The value rules on a diamond material. Each value set here is marked handled, so
    the name match does not write over it."""
    if not is_diamond(material_json):
        return []
    node = values.group_node(material, values.V1_GROUP)
    if node is None:
        return []
    has = lambda key: values.has_key(material_json, key)  # noqa: E731
    done = []

    # Every Boolean `Use*` the JSON leaves unset: off (identity), but UseMatCap and the four
    # sub-switches on.
    for socket in node.inputs:
        key = socket.name
        if (socket.type != "BOOLEAN" or socket.is_linked or not key.startswith(SWITCH_PREFIX)
                or key in NEVER or has(key)):
            continue
        set_switch(node, key, key in UNSET_ON, handled)
        done.append("%s %s" % (key, "on" if key in UNSET_ON else "off"))

    # Static switches that are on: TwoSided from the override flag. These diamonds are drawn two-sided even when the
    # flag carries no value, unlike the general rule in json_read.base_property, where a flag alone means one-sided.
    if material_json.overrides.get(TWO_SIDED_OVERRIDE) or material_json.overrides.get(TWO_SIDED):
        set_switch(node, TWO_SIDED, True, handled)

    pitch = material_json.scalars.get(PITCH)
    if pitch is not None and abs(pitch) < PITCH_GATE:
        set_value(node, PITCH, 0.0, handled)
        done.append("%s %s -> 0 (below the %s gate)" % (PITCH, pitch, PITCH_GATE))

    for key, socket in RENAMED:
        if key == "PBRRate" and material_json.switches.get(PBR_MASK) is not False:
            continue            # only when the PBR mask is off
        if key in material_json.scalars:
            set_value(node, socket, material_json.scalars[key], handled)
            done.append("%s = %s" % (socket, key))

    if all(k in material_json.scalars for k in SHADOW_PAIR):
        hi, lo = (material_json.scalars[k] for k in SHADOW_PAIR)
        set_value(node, SHADOW_WIDTH, (hi - lo) / 2.0, handled)
        done.append("%s = (ShadowHi - ShadowLo) / 2" % SHADOW_WIDTH)
    set_value(node, SOLID_SHADOW_VIEW[0], SOLID_SHADOW_VIEW[1], handled)

    if not has(TOON_PLUS):
        for key, value in TOON_PLUS_OFF:
            set_value(node, key, value, handled)
        done.append("%s unset: MaskShadowOffsetStrength / ShadowOffsetAdjustFactor 0" % TOON_PLUS)
    if not has(TOON_SPECULAR):
        set_value(node, SPEC_STRENGTH, 0.0, handled)
        done.append("%s unset: %s 0" % (TOON_SPECULAR, SPEC_STRENGTH))

    ctx.report.note("effect: %s -- diamond (Kmola crystal) rules: %s"
                    % (material.name, "; ".join(d for d in done
                                                if not d.endswith((" on", " off")))))
    return done


# ---------------------------------------------------------------------------- constant metal / roughness

def const_mr(ctx):
    """On a diamond material whose `使用PBRMask` is off, `NG_ConstMR` between
    `PM_Normals` and the wrapper: the texture's colour in, constant Metalllic (blue) and
    Roughness (alpha) out; the texture's own alpha stays unlinked."""
    wanted = [name for name, j in ctx.json.items()
              if is_diamond(j) and j.switches.get(PBR_MASK) is False and name in ctx.materials]
    if not wanted:
        return []
    from ..core import multi
    group = multi.append_groups(ctx.shader_blend, (CONST_MR,), ctx.report).get(CONST_MR)
    if group is None:
        ctx.report.warn("effect", "%s is not in the shader .blend, so %s keep the texture's "
                                  "metal and roughness" % (CONST_MR, ", ".join(wanted)))
        return []
    built = []
    for name in wanted:
        material = ctx.materials[name]
        tree = material.node_tree
        image = tree.nodes.get(NORMAL_NODE)
        wrapper = values.group_node(material, values.V1_GROUP)
        if image is None or wrapper is None:
            ctx.report.warn("effect", "%s has no %s or wrapper node, so no %s"
                                      % (material.name, NORMAL_NODE, CONST_MR))
            continue
        node = tree.nodes.new("ShaderNodeGroup")
        node.node_tree = group
        node.name, node.label = CONST_MR_NODE, CONST_MR_LABEL
        node.parent = image.parent
        node.location = (image.location.x + image.width + 60, image.location.y)
        for link in reroute.links(tree):
            if link.from_node == image and link.to_node == wrapper:
                tree.links.remove(link.link)
        reroute.prune(tree)
        tree.links.new(image.outputs["Color"], node.inputs["Normal Map"])
        tree.links.new(node.outputs["Normal Map"], wrapper.inputs["Normal Map (_N)"])
        tree.links.new(node.outputs["Normal Map Alpha"], wrapper.inputs["Normal Map Alpha"])
        for key in CONST_MR_VALUES:
            value = ctx.json[name].scalars.get(key)
            if value is None:
                ctx.report.warn("effect", "%s: the JSON names no %s, so %s keeps its default"
                                          % (material.name, key, CONST_MR))
                continue
            values.set_socket(node.inputs[key], value)
        built.append(material.name)
    if built:
        ctx.report.note("effect: %s on %s (%s off)" % (CONST_MR, ", ".join(built), PBR_MASK))
    return built
