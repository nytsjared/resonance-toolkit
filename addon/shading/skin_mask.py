"""`UseSkinMask`: when the skin is on. The template holds it off.

The game reads the scalar `UseSkinMask_DYN` (>= 0.5: skin from the ID mask). Only a few library
parents set the switch, each with the scalar at 1 (`MI_Char_Face`, `MI_CharNPCDyeFace`,
`MI_Char_NPCDyeBody`, `MI_Char_NPCBody`); no parent sets it false, so unset means off. On
`MI_Char_Body` bodies the leaf decides, per material. A **flat** JSON has the leaf's overrides
only, its chain lost, so there "absent" means "unknown" and the material's own signals decide:

1. Raw: on when the resolved `UseSkinMask_DYN` >= 0.5 or the resolved switch is true; else off
   (AimisiGD stays off). A flat JSON that names either itself is read the same way -- it is the
   leaf's own override, not an unknown (Yangyang's Body: `UseSkinMask: false`, off).
2. Flat face -- an `SDF` texture or `UseFaceRamp` on: on (every raw face parent sets it).
3. Flat body in an NPC or Role folder: on when the leaf turns `UseSkinAllRampColor` or
   `UseUVGradient` on, or carries a `_Skin` ramp, and is not an effect, ghost or translucent
   material (`UseEffectMaterial`, `UseGhost`, `UseTranslucent` on). NPC 205's `Up` and `Down`.
4. Flat hair or eye (and an `_OL`, which is never a material here): off.

5. Whole-face skin: `UseFaceAni_SkinMask` at 1 with no face-animation map makes every texel skin (the game lerps the
   skin value to 1 by it), so the vertex colour no longer marks skin: off, with `DefaultSkinFactor` 1. With the map on,
   the shader's own face-animation skin path takes it.

Switches count only when true. The blend mode, the `_DYN` spellings of the flat signals and
the `_Skin` suffix have not been checked against the whole export. A material with no JSON
keeps the template's off.
"""

from pathlib import Path

from ..core import kinds
from . import routing, values

SKIN_MASK, SKIN_DYN = "UseSkinMask", "UseSkinMask_DYN"
DYN_ON = 0.5
FACE_RAMP = "UseFaceRamp"
SDF = "SDF"
BODY_SIGNALS = ("UseSkinAllRampColor", "UseUVGradient")
SKIN_RAMP_SUFFIX = "_Skin"
NOT_SKIN = ("UseEffectMaterial", "UseGhost", "UseTranslucent")
FACE_ANI_SKIN, FACE_ANI_MAP, DEFAULT_SKIN = "UseFaceAni_SkinMask", "UseFaceAniMap", "DefaultSkinFactor"
SKIN_KINDS = (kinds.ROLE, kinds.NPC)


def stem(written):
    return Path(str(written).replace("\\", "/").split(".")[0]).name


def wanted(ctx, name, material_json):
    """(on, which rule) for one material, or (None, reason) when it is left as it is."""
    if material_json is None or material_json.raw is None:
        return None, "no JSON"
    switches, scalars = material_json.switches, material_json.scalars
    if material_json.raw:
        if SKIN_DYN in scalars:
            return scalars[SKIN_DYN] >= DYN_ON or bool(switches.get(SKIN_MASK)), "raw"
        return bool(switches.get(SKIN_MASK)), "raw"
    textures = list(material_json.textures.items())
    # Rule 4 first: an eye carries the face SDF in its MaskTex.
    if routing.part_kind(name) == "Eye" or routing.role_of(name) == "hair":
        return False, "flat hair or eye"
    # A flat JSON that names the switch or the scalar itself: the leaf's own override,
    # read as rule 1 (Yangyang's Body says `UseSkinMask: false`; her Down true, `_DYN` 1).
    if SKIN_DYN in scalars or SKIN_MASK in switches:
        return (scalars.get(SKIN_DYN, 0.0) >= DYN_ON or bool(switches.get(SKIN_MASK)),
                "flat, named by the leaf")
    if (switches.get(FACE_RAMP) is True
            or any(SDF in key or SDF in stem(path) for key, path in textures)):
        return True, "flat face"
    # An NPC material keeps the NPC rule on a model in a monster folder (`MO1XunWeiManMd00001`'s `NH_MaleM` suit).
    if kinds.kind_of(ctx.model_path) not in SKIN_KINDS and kinds.rules_of(material_json) != kinds.NPC_RULES:
        return False, "flat, not a character"
    if any(switches.get(key) is True for key in NOT_SKIN):
        return False, "flat effect, ghost or translucent"
    signal = (any(switches.get(key) is True for key in BODY_SIGNALS)
              or any(stem(path).endswith(SKIN_RAMP_SUFFIX) or key.endswith(SKIN_RAMP_SUFFIX)
                     for key, path in textures))
    return signal, "flat body"


def whole_face_skin(material_json):
    """Rule 5: `UseFaceAni_SkinMask` on without the face-animation map."""
    return (material_json.scalars.get(FACE_ANI_SKIN, 0.0) >= DYN_ON
            and not material_json.switches.get(FACE_ANI_MAP))


def apply(ctx, name, material, material_json, handled, set_switch):
    """Write the decision onto every value group that has the switch. Returns it."""
    on, rule = wanted(ctx, name, material_json)
    if on is None:
        return None
    whole = whole_face_skin(material_json)
    if whole:
        on, rule = False, "whole-face skin"
    template = routing.template_for(name, ctx.generations.of(name), material_json)
    written = [tree for tree in values.VALUE_GROUPS.get(template, ())
               if set_switch(values.group_node(material, tree), SKIN_MASK, on, handled)]
    if whole:
        for tree in written:
            values.set_value(values.group_node(material, tree), DEFAULT_SKIN, 1.0, handled)
    if written and rule.startswith("flat") and on:
        ctx.report.note("value: %s -- UseSkinMask on from a flat JSON (%s)"
                        % (material.name, rule))
    return on
