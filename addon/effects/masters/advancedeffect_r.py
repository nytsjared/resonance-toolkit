"""`M_AdvancedEffect_R` ribbons: the `M_SimpleEffect_R` ribbon path with this master's own DP0 fallback and reports.

Rebuilt from Daniya's `R1Hold_Dg02` pair: additive `MI_Trans_Trail_790019_R` and translucent
`MI_Trans_Trail_790018_R`, values on `NG_ES_Master` plus `NG_ES_ParticleInputs`. The map row reuses the `M_SimpleEffect_R` rules
`ribbon_two_uv_layers` (UV0 = the per-particle U0 override where set, else frame B = distance / length; UV1 = frame
B, read only where a `*_UVSwitch G` picks it) and `particle_attributes` (`ww_ParticleColor`, `ww_DynParam0`,
`ww_DynParam1` per vertex, from each renderer's own record: the extractor resolves each renderer's bindings, `col01` /
`R01` on renderer 0, `Color` / `RibbonWidth` on renderer 1). Its own rules are here:

* `dp0w_fallback_1` -- an unbound DP0 is (0, 0, 1, **1**): `Dyn Second Offset` = DP0.w falls back to 1 on this
  master (the `M_SimpleEffect_R` fallback (0, 0, 1, 0) is wrong here). DP1 stays (1, 1, 0, 1).
* `advancedeffect_r_reports` -- reported, not built: the centre /
  view opacity terms (`Opacity_CenterPower` / `Opacity_CenterIntensity` != 0), `UseCameraDirectionVector` != 0,
  `Second_UV_Offset` != 0, `UseNoise` on (wiring not supported for this master), unset `UseSecondTex` / `UseMaskTex`
  (defaults unknown), other statics on (other permutations), `Refraction` != 0 (no distortion object),
  `*_bScreenUV` != 0 (screen-locked tiles: render at the game's aspect in camera view), a blend other than
  Additive / Translucent.
"""

from ...core import json_read
from .. import row_engine

MASTER = "M_AdvancedEffect_R"
RULE_DP0W = "dp0w_fallback_1"
RULE_REPORTS = "advancedeffect_r_reports"
UNBOUND_DP0 = (0.0, 0.0, 1.0, 1.0)
UNSET_STATICS = ("UseSecondTex", "UseMaskTex")
OTHER_STATICS = ("UseDepthFade", "UseNoiseInMobile", "UseCenterCircleMask", "UseCenterPowerInMobile",
                 "UseDistanceNoise", "NoSceneColorTint", "Dissolve_UseGradient", "UseNoiseMask")
CENTRE_TERMS = ("Opacity_CenterPower", "Opacity_CenterIntensity")
SCREEN_UVS = ("Base_bScreenUV", "Mask_bScreenUV", "Dissolve_bScreenUV", "Second_bScreenUV", "bScreenUV",
              "Noise_bScreenUV")
DECODED_BLENDS = ("BLEND_Additive", "BLEND_Translucent")


def unbound_dp0(master):
    """This master's unbound DP0, or None (the caller's own fallback stands)."""
    return UNBOUND_DP0 if row_engine.has_rule(master, RULE_DP0W) else None


def reports(ctx, node, master, view, material_json, where):
    if not row_engine.has_rule(master, RULE_REPORTS):
        return []
    said = []

    def say(kind, tag, message):
        row_engine.code(ctx, kind, tag, "%s: %s" % (where, message))
        said.append(tag)

    scalar = lambda key: float(view.scalars.get(key) or 0.0)   # noqa: E731
    centre = [(k, scalar(k)) for k in CENTRE_TERMS if abs(scalar(k)) > 1e-6]
    if centre:
        say("warn", "centre_view_opacity", "%s -- the centre / view opacity terms are not built "
            "(up to 0.83 alpha off at power 2)" % ", ".join("%s %s" % (k, round(v, 4)) for k, v in centre))
    if abs(scalar("UseCameraDirectionVector")) > 1e-6:
        say("warn", "camera_direction_vector", "UseCameraDirectionVector %s -- the camera-forward "
            "alternative of the centre term is not built" % scalar("UseCameraDirectionVector"))
    offset = tuple(view.colors.get("Second_UV_Offset") or (0.0, 0.0))[:2]
    if any(abs(float(c)) > 1e-6 for c in offset):
        say("warn", "second_uv_offset", "Second_UV_Offset %s has no input"
            % (tuple(round(float(c), 4) for c in offset),))
    noise = node.inputs.get("UseNoise")
    if noise is not None and noise.default_value:
        say("warn", "noise_undecoded", "UseNoise on -- the noise wiring of this master is not supported; "
            "NG_ES_Master's noise path is drawn as it stands")
    unset = [s for s in UNSET_STATICS if s not in view.switches]
    if unset:
        say("warn", "static_unset", "%s unset in the chain (the master exports no defaults): %s"
            % (", ".join(unset), ", ".join("%s %s" % (s, "on" if node.inputs[s].default_value else "off")
                                           for s in unset if s in node.inputs)))
    other = [s for s in OTHER_STATICS if view.switches.get(s)]
    if other:
        say("warn", "permutation_not_decoded", "%s on -- another permutation of this master, not "
            "decoded" % ", ".join(other))
    if abs(scalar("Refraction")) > 1e-6:
        say("warn", "refraction_no_object", "Refraction %s -- no distortion object for this master; "
            "colour only" % scalar("Refraction"))
    screen = [k for k in SCREEN_UVS if abs(scalar(k)) > 1e-6]
    if screen:
        say("note", "screen_uv", "%s on -- screen-locked tiles: check in camera view at the game's "
            "aspect" % ", ".join(screen))
    blend = json_read.base_property(material_json, "BlendMode")
    if blend not in DECODED_BLENDS:
        say("warn", "blend_not_decoded", "%s -- only the Additive and Translucent permutations are "
            "decoded" % blend)
    return said
