"""`M_SimpleEffect_ClampY` (Lupa's smoke ring `Mod_Cirle_30002`, `MI_Trans_Liudong_30056`).

Values go on `NG_ES_Master` (its ClampY path); the map row carries Base_Ref's name map plus `Mask Alpha Channel`, the
forced ClampY inputs, and rule `clampy`, which only reports the places where the copy may differ from the game:

* `clampy_u_pan` when `Base UV`.B != 0: the U pan follows `Dyn Base Offset` here, where the game pans it with time;
* `clampy_mask_clamp` when the MI sets `Mask Clamp`: the clamp's form is taken from Base_Ref and is not confirmed for
  this master;
* `clampy_additive` for an additive MI: no additive ClampY MI has been compared with the game;
* `clampy_static_frame`: a placed copy holds one static frame of the renderer's particle values;
* `clampy_base_offset_missing`: a renderer without a `Base Offset` (DP0.x) value leaves `Dyn Base Offset` at 0, so the
  band stays where it is instead of sliding as it does in the game.
"""

from .. import row_engine

RULE = "clampy"
BASE_UV, MASK_CLAMP = "Base UV", "Mask Clamp"
BASE_OFFSET = "Dyn Base Offset"


def handles(master):
    return row_engine.has_rule(master, RULE)


def reports(ctx, master, material_json, where):
    """The MI's own report lines, once per filled copy."""
    if not handles(master) or material_json is None:
        return
    name = getattr(material_json, "name", None) or where
    colors = getattr(material_json, "colors", {}) or {}
    pan = colors.get(BASE_UV)
    if pan is not None and abs(float(tuple(pan)[2])) > 1e-9:
        row_engine.code(ctx, "warn", "clampy_u_pan", "%s: Base UV.B %s -- the U pan follows Dyn Base Offset here, "
                        "the game pans it with time" % (name, round(float(tuple(pan)[2]), 6)))
    if MASK_CLAMP in (getattr(material_json, "switches", {}) or {}):
        row_engine.code(ctx, "warn", "clampy_mask_clamp", "%s: Mask Clamp set -- its form is reasoned from "
                        "Base_Ref, unverified" % name)
    from ...core import json_read
    if json_read.base_property(material_json, "BlendMode") == "BLEND_Additive":
        row_engine.code(ctx, "warn", "clampy_additive", "%s: additive -- no additive ClampY MI is verified against "
                        "the game" % name)


def static_frame(ctx, master, particle, label, where):
    """The renderer's particle values as one frame; DP0.x missing is reported, not invented."""
    if not handles(master) or label is None:
        return
    row_engine.code(ctx, "note", "clampy_static_frame", "%s: Base Offset and the colour are a static frame of the "
                    "renderer's particle values (no curve group)" % where)
    if not particle or BASE_OFFSET not in particle:
        row_engine.code(ctx, "warn", "clampy_base_offset_missing", "%s: the renderer has no Base Offset (DP0.x) "
                        "value, so Dyn Base Offset stays 0 and the band sits unslid" % where)
