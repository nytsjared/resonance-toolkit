"""The PartC material rules for NPC, weapon and prop chains on `NG_Shader_Character_V1`.

Called from `values.special_switches` before the JSON's name matches, so what it sets is marked
handled and a JSON key of the same name does not overwrite it. Role and monster chains on
`M_Char_Com` get the shadow-gate and emission-threshold rules (`role_rules`); every `M_Char_Com`
chain gets the game-dither rule (`game_dither`) and the skin-ramp rule (`skin_ramp_albedo`). A
monster's `M_Char_Com` part also gets its skin-colour rule (`monster_skin`).
"""

from pathlib import Path

from ..core import kinds
from . import routing

V1_GROUP = "NG_Shader_Character_V1"
FACE_ANI_GROUP = "NG_FaceAniAtlasUV"

# The shadow gate is 1 - SolidShadowWidth; the JSON's own SolidShadowView is never written.
SOLID_SHADOW_VIEW, SOLID_SHADOW_WIDTH, MASTER_WIDTH = "SolidShadowView", "SolidShadowWidth", 0.1
# The static switches with a known unset value: read from the chain, and where no level of the
# chain sets one, the value below, mostly off. The template node holds Role values, `UsePBR` on
# among them, which no NPC body without the switch has.
UNSET_SWITCHES = {"UseIDColor": False, "UseTypeMask": False, "UseMainTexA": False,
                  "UsePBR": False, "UseNormalMap": False, "UseToonSpecular": False,
                  "UseDoubleSpecular": True, "UseRampMask": False}
# Part-assembled NPCs: these on when the chain leaves them unset.
PART_NPC_UNSET = {"UseMainTexA": True}


def is_part_npc(material_json):
    """An NPC material from a `<Body>_Suit` / `_Face` / `_Hair` folder (an NPC assembled from parts), or from a folder
    holding a generic NPC part's model (the parts in one folder, or copied out of the export). Unique NPCs share the
    parts' dye parents, so the chain alone does not tell."""
    from ..importer import npc_parts
    path = getattr(material_json, "path", None)
    if path is None:
        return False
    return npc_parts.body_type(path) is not None or npc_parts.holds_part(Path(path).parent)


# Legacy blocks the NPC / weapon permutations do not compile.
NEUTRAL = {"StockingIntensity": 0.0, "StockingLightColor": (0.0, 0.0, 0.0, 1.0),
           "UseAnisotropy": False}
# Master values for unset keys.
MASTER = {"DecodeShadowThreshold": 0.5, "SolidShadowProcess": 0.2,
          "SolidShadow_RampPosition": 0.4, "ShadowOffsetAdjustFactor": 1.0,
          "ShadowOffsetPower": 1.0, "MaskShadowOffsetStrength": 0.0, "SpecStrength": 0.1,
          "SkinSubsurfaceColor": (0.5, 0.228081, 0.033854, 1.0)}
# The core's EmissionBreathThreshold reads the JSON's DecodeSpecThreshold;
# the weapon gate reads the JSON's EmissionBreathThreshold. Master 0.9 both.
BREATH_THRESHOLD, SPEC_THRESHOLD, BREATH_GATE = ("EmissionBreathThreshold",
                                                 "DecodeSpecThreshold", "EmissionBreathGate")
MASTER_THRESHOLD = 0.9
# The weapon's pulse, masters for unset keys.
BREATHE_MASTER = {"BreatheStrength": 2.0, "BreatheFrequency": 0.0, "BreathePropotion": 0.5}
# The band-2 tint the game gives a dyed weapon at runtime (in no JSON).
DYED_WEAPON_TINT = ("3BaseColorTint", (0.71, 0.594625, 0.5325, 1.0))
# The face atlas, on the material's helper node.
FACE_ANI_SWITCH, FACE_ANI_N, FACE_ANI_INDEX = "UseFaceAniMap", "AniSwitch_Face_Int", "FaceAniIndex"
MASTER_FACE_ANI_N = 5.0
# A monster's M_Char_Com parts.
GAME_SKIN_COLOR, RAMP_MASK = "UseGameSkinColor", "UseRampMask"
# The skin ramp in the base colour: on an `M_Char_Com` chain, off when unset.
SKIN_RAMP_ALBEDO = "UseSkinAllRampColor"
FACE_ANI_GRID = ("FaceAniRows", "FaceAniColumns")
# The game's dithered alpha clip: on for every chain that ends in `M_Char_Com` itself with
# UseTranslucent and BLEND_Masked, unless UseAlphaBlendMode. TranslucentDitherVaule from the
# chain, else the master's 1.2.
USE_GAME_DITHER, DITHER_VALUE, MASTER_DITHER = "UseGameDither", "TranslucentDitherVaule", 1.2
USE_TRANSLUCENT, USE_ALPHA_BLEND = "UseTranslucent", "UseAlphaBlendMode"
BLEND_MODE, BLEND_MASKED = "BlendMode", "BLEND_Masked"
BLEND_TRANSLUCENT = "BLEND_Translucent"
# A softer permanent-shadow gate on hair and bangs: not a game value (0 is the game's gate), it hides the
# compression speckle of the hair mask's gate band in close-ups. Every other part gets 0.
GATE_SOFTNESS, HAIR_GATE_SOFTNESS = "SolidShadowGateSoftness", 0.3


def resolved(material_json, key, default=None):
    """A switch's chain value: the static switch, else a scalar read as > 0.5, else `default`."""
    if key in material_json.switches:
        return bool(material_json.switches[key])
    if key in material_json.scalars:
        return material_json.scalars[key] > 0.5
    return default


def scalar(material_json, key, default):
    return material_json.scalars.get(key, default)


def is_white(colour):
    return colour is None or all(abs(float(c) - 1.0) < 1e-6 for c in tuple(colour)[:3])


def monster_skin(ctx, name, node, material_json, handled, set_switch):
    """A monster's `M_Char_Com` part applies the MI `SkinColor` to all skin (`[ID.r >= 0.9]`), as the game's face
    pixel shader does: `UseGameSkinColor` on, everything else the JSON's. Not Role faces, whose game behaviour is
    unchecked. On the face `UseRampMask` must be on (off turns it pink): checked, never written."""
    set_switch(node, GAME_SKIN_COLOR, True, handled)
    if routing.role_of(name) == "face" and not resolved(material_json, RAMP_MASK, False):
        ctx.report.warn("value", "%s: a monster face on M_Char_Com with %s off; the face turns pink against the game "
                                 "(left as the JSON has it)" % (name, RAMP_MASK))


def skin_ramp_albedo(material_json):
    """`UseSkinAllRampColor` for an `M_Char_Com` chain (NPC, weapon, prop, Role or monster): the chain's value, off
    when no level sets it. The game mixes the skin ramp into the base colour only with this switch or `UseRampMask` on;
    the shader takes either. None for any other chain, which keeps the JSON's name match and the template's on."""
    if not reaches_char_com(material_json):
        return None
    return bool(resolved(material_json, SKIN_RAMP_ALBEDO, False))


def reaches_char_com(material_json):
    """The chain (its own path, then its parents) reaches `M_Char_Com` itself (not `_Special`)."""
    chain = [getattr(material_json, "path", None)] + list(getattr(material_json, "parents", []) or [])
    return any(p and Path(p).stem == kinds.CHAR_COM for p in chain)


def game_dither(node, material_json, handled, set_switch, set_value):
    """`UseGameDither` on an `M_Char_Com` chain with UseTranslucent and BLEND_Masked (not
    UseAlphaBlendMode), written either way; when on, `TranslucentDitherVaule` from the chain,
    else the master's 1.2."""
    from ..core import json_read
    on = (reaches_char_com(material_json)
          and bool(resolved(material_json, USE_TRANSLUCENT, False))
          and json_read.base_property(material_json, BLEND_MODE) == BLEND_MASKED
          and not resolved(material_json, USE_ALPHA_BLEND, False))
    set_switch(node, USE_GAME_DITHER, on, handled)
    if on:
        set_value(node, DITHER_VALUE, scalar(material_json, DITHER_VALUE, MASTER_DITHER), handled)
    elif json_read.base_property(material_json, BLEND_MODE) == BLEND_TRANSLUCENT:
        # A truly translucent material is drawn with its texture alpha times OpacityIntensity; the dither value only
        # belongs to the clipped (masked) draw, and the JSON's 1.2 would turn the opacity to 1 (an NPC's glass pane).
        set_value(node, DITHER_VALUE, 0.0, handled)
    return on


def gate_softness(node, name, material_json, handled, set_value):
    """`SolidShadowGateSoftness`: 0.3 on an `M_Char_Com` hair or bangs part, 0 elsewhere, written either way so a
    state switch or a new setup never keeps an old value. No JSON names it."""
    soft = HAIR_GATE_SOFTNESS if (reaches_char_com(material_json) and routing.role_of(name) == "hair") else 0.0
    set_value(node, GATE_SOFTNESS, soft, handled)
    return soft


def role_rules(node, material_json, handled, set_value):
    """Role and monster `M_Char_Com` chains: the shadow gate is 1 - SolidShadowWidth (never the
    JSON's SolidShadowView); the core's EmissionBreathThreshold is the game's
    DecodeSpecThreshold (where the band starts) and its EmissionBreathGate the game's
    EmissionBreathThreshold (the pulse gate). Masters 0.1 / 0.9 / 0.9."""
    set_value(node, SOLID_SHADOW_VIEW,
              1.0 - scalar(material_json, SOLID_SHADOW_WIDTH, MASTER_WIDTH), handled)
    set_value(node, BREATH_THRESHOLD, scalar(material_json, SPEC_THRESHOLD, MASTER_THRESHOLD), handled)
    set_value(node, BREATH_GATE, scalar(material_json, BREATH_THRESHOLD, MASTER_THRESHOLD), handled)


def apply(ctx, name, material, material_json, handled, set_switch, set_value):
    """The NPC and weapon rules onto the material's V1 node and FaceAni helper. `set_switch`,
    `set_value` are `values`' own (they mark the input handled). Returns the rule set
    applied (`npc`, `wp`) or None."""
    from . import values
    rules = kinds.rules_of(material_json)
    node = values.group_node(material, V1_GROUP)
    if node is None:
        return None
    # Every M_Char_Com chain: the game's dithered alpha clip.
    game_dither(node, material_json, handled, set_switch, set_value)
    # Every M_Char_Com chain: the softened gate on hair and bangs.
    gate_softness(node, name, material_json, handled, set_value)
    # Every M_Char_Com chain: the skin ramp in the base colour only when the chain turns it on.
    skin_ramp = skin_ramp_albedo(material_json)
    if skin_ramp is not None:
        set_switch(node, SKIN_RAMP_ALBEDO, skin_ramp, handled)
    if kinds.is_monster_char_com(material_json):
        # A monster's M_Char_Com part: the Role rules, its skin rule, and the face atlas when the chain turns it on
        # (a summon's face, as an NPC's).
        role_rules(node, material_json, handled, set_value)
        monster_skin(ctx, name, node, material_json, handled, set_switch)
        if resolved(material_json, FACE_ANI_SWITCH, False):
            face_atlas(ctx, material, material_json)
        return None
    if rules is None:
        # Role chains on the master.
        if reaches_char_com(material_json):
            role_rules(node, material_json, handled, set_value)
        # A face atlas the chain turns on (a character accessory's face, the Rover's cat): routing put the atlas in
        # MainTex, so the helper must pick one cell of it, or the whole sheet shows.
        if resolved(material_json, FACE_ANI_SWITCH, False):
            face_atlas(ctx, material, material_json)
        return None
    role = routing.role_of(name)

    # The shadow gate, 1 - SolidShadowWidth (provisional until checked on a model): never the
    # JSON's SolidShadowView.
    set_value(node, SOLID_SHADOW_VIEW,
              1.0 - scalar(material_json, SOLID_SHADOW_WIDTH, MASTER_WIDTH), handled)

    # An NPC assembled from parts (its material in a `<Body>_Suit` / `_Face` / `_Hair` folder,
    # not Function or Role): `UseMainTexA` on when the chain leaves it unset; off, the model
    # ignores the light. Its `UseSkinMask` is `skin_mask.py`'s: raw parts resolve through their
    # parents.
    unset = dict(UNSET_SWITCHES)
    part_npc = rules == kinds.NPC_RULES and is_part_npc(material_json)
    if part_npc:
        unset.update(PART_NPC_UNSET)

    # IsHair only on hair whose alpha is a see-through mask.
    main_tex_a = resolved(material_json, "UseMainTexA", unset["UseMainTexA"])
    set_switch(node, "IsHair", rules == kinds.NPC_RULES and role == "hair" and not main_tex_a,
               handled)
    set_switch(node, "IsFace", rules == kinds.NPC_RULES and role == "face", handled)

    # The switches with a known unset value; the rest are the JSON's name matches.
    for key, value in unset.items():
        set_switch(node, key, resolved(material_json, key, value), handled)
    # The game's skin colour. `UseSkinMask` is left to `skin_mask.py`, which decides it for
    # every chain.
    set_switch(node, "UseGameSkinColor", True, handled)

    # No ramp unless the chain turns the ramp on.
    ramp_key = "UseFaceRamp" if role == "face" else "UseRampColor"
    if not resolved(material_json, ramp_key, False):
        set_value(node, "RampInt", 0.0, handled)
        set_switch(node, "UseRampMask", False, handled)
    elif "RampInt" not in material_json.scalars and not material_json.textures.get("Ramp"):
        # The ramp is on but the chain gives it neither a strength nor a ramp texture: nothing to apply. The template's
        # own strength (1.0) would light the whole face.
        set_value(node, "RampInt", 0.0, handled)

    # Legacy blocks off.
    for key, value in NEUTRAL.items():
        if isinstance(value, bool):
            set_switch(node, key, value, handled)
        else:
            set_value(node, key, value, handled)

    # Master values where the chain says nothing.
    for key, value in MASTER.items():
        if not values.has_key(material_json, key):
            set_value(node, key, value, handled)
    set_value(node, BREATH_THRESHOLD, scalar(material_json, SPEC_THRESHOLD, MASTER_THRESHOLD),
              handled)

    if rules == kinds.WP_RULES:
        # TwoSided from the material's own property.
        set_switch(node, "TwoSided", bool(material_json.overrides.get("TwoSided")), handled)
        # The game's breath pulse.
        set_switch(node, "UseGameBreathPulse", True, handled)
        set_value(node, BREATH_GATE, scalar(material_json, BREATH_THRESHOLD, MASTER_THRESHOLD),
                  handled)
        for key, value in BREATHE_MASTER.items():
            if not values.has_key(material_json, key):
                set_value(node, key, value, handled)
        # A dyed weapon's band-2 tint, unless the chain sets a coloured one.
        tint_key, tint = DYED_WEAPON_TINT
        if (kinds.kind_of(ctx.model_path) == kinds.WEAPON
                and resolved(material_json, "UseIDColor", False)
                and is_white(material_json.colors.get(tint_key))):
            set_value(node, tint_key, tint, handled)
    else:
        # NPC chains keep the legacy pulse, and take the face atlas.
        set_switch(node, "UseGameBreathPulse", False, handled)
        face_atlas(ctx, material, material_json)
    return rules


def face_atlas(ctx, material, material_json):
    """`UseFaceAniMap` and its cell count on the `FaceAni UV` helper, cell (0, 0)."""
    from . import values
    helper = values.group_node(material, FACE_ANI_GROUP)
    if helper is None:
        ctx.report.warn("value", "%s has no %s node" % (material.name, FACE_ANI_GROUP))
        return None
    on = bool(resolved(material_json, FACE_ANI_SWITCH, False))
    helper.inputs[FACE_ANI_SWITCH].default_value = on
    if FACE_ANI_N in helper.inputs:
        helper.inputs[FACE_ANI_N].default_value = scalar(material_json, FACE_ANI_N,
                                                         MASTER_FACE_ANI_N)
    if FACE_ANI_INDEX in helper.inputs:
        helper.inputs[FACE_ANI_INDEX].default_value = 1.0
    # Rows / Columns 0 = use AniSwitch_Face_Int (the template node holds 3).
    for key in FACE_ANI_GRID:
        if key in helper.inputs:
            helper.inputs[key].default_value = 0.0
    return on
