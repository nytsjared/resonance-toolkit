"""`M_SimpleEffect_CM`: a value set on `NG_ES_Master` in a `WW_ES_Master` copy (36 child MIs).

The map row's `recipe` `simple_effect_cm` names this module. The by-name fill, the row's `defaults` (the master's own
defaults, not the group's interface values, which are another master's), `switch_defaults`, `force` and the UseAllUV
routing (`uvswitch_routing`, `advanced_cm.route_uv`) come from the generic path. Here:

* `after_fill` -- `Base_bClampY` back to the row's default (no `UseClampY` static reads it); a Masked child's alpha
  test with `AlphaTestOffset` 0 (the generic path writes 0.333 for every Masked
  copy) and Dithered drawing, which the Blended setting of the generic path would otherwise replace; culling follows
  `TwoSided` there. Reports: `UseAdvancedScreenPosition` (the term is not built), a static the rebuild does not know
  (`unsupported_static`), `UseBase` off (`use_base_false_hw`), and a copy that draws nothing (`Base_Alpha_Multiply` 0).
* `model_defaults` -- the row's `defaults` on a model's copy too (a weapon or character part wearing one of these MIs),
  for every input the chain does not set; the placed path writes them in `effect_materials.fill`.
* `after_images` -- `UseBase` off: the Base image is the white default (`T_DefaultColorWhite_D`), an unverified
  reading of the game's shader without the Base layer.
* `after_copy` -- `UseMaskTex` on: the Mask sampled at mip 0, as the game's `SampleLevel` reads it
  (`vertex_anim.mask_mip0`, without the vertex-alpha link).
"""

from .. import row_engine
from ...shading import textures, values

MASTER = "M_SimpleEffect_CM"
RECIPE = "simple_effect_cm"
# Statics the rebuild covers, mapped or knowingly ignored (the mobile-only ones), and the term that is not built.
KNOWN_STATICS = ("UseNoise", "UseSecondTex", "UseMaskTex", "UseDissolve", "UseAllUV", "UseBase",
                 "UseSecondInMobile", "UseNoiseInMobile")
ADVANCED_SCREEN = "UseAdvancedScreenPosition"
HONOURED_STATICS = ("UseBase", "UseSecondInMobile", "UseNoiseInMobile", ADVANCED_SCREEN)
MASKED_OFFSET = 0.0
BASE_IMAGE, BASE_ALPHA = "Image Base", "Base_Alpha_Multiply"
MASK_SWITCH = "UseMaskTex"
# JSON keys that read nothing on this master although the group has an input of that name: `Base_bClampY` without a
# `UseClampY` static (the two Snakes, `Trans_Chunse_None`). The row's default goes back.
IGNORED_KEYS = ("Base_bClampY",)


def handles(master):
    return row_engine.row_of(master).get("recipe") == RECIPE


def honoured(master):
    """The statics this master answers for without a group input (not `switches_not_in_group`)."""
    return HONOURED_STATICS if handles(master) else ()


def statics(material_json):
    return {k: bool(v) for k, v in (getattr(material_json, "switches", {}) or {}).items()}


def use_base(material_json):
    return statics(material_json).get("UseBase", True)


def after_fill(ctx, material, node, master, view, material_json, where):
    """The Masked form and the reports. Returns True for a copy of this master."""
    if not handles(master):
        return False
    from ...core import json_read
    if json_read.base_property(material_json, "BlendMode") == row_engine.BLEND_MASKED:
        if row_engine.CLIP_OFFSET in node.inputs and not node.inputs[row_engine.CLIP_OFFSET].is_linked:
            values.set_socket(node.inputs[row_engine.CLIP_OFFSET], MASKED_OFFSET)
        material.surface_render_method = "DITHERED"
        material.use_backface_culling = not json_read.base_property(material_json, "TwoSided")
    found = statics(material_json)
    defaults = row_engine.row_of(master).get("defaults") or {}
    for key in IGNORED_KEYS:
        if key in defaults and key in node.inputs and not node.inputs[key].is_linked:
            values.set_socket(node.inputs[key], defaults[key])
    if found.get(ADVANCED_SCREEN):
        row_engine.code(ctx, "warn", "advanced_screen_position_not_built", "%s: UseAdvancedScreenPosition -- the "
                        "term is not built (nothing in the export shows it); the Second layer reads plain screen UVs"
                        % where)
    unknown = sorted(k for k, on in found.items() if on and k not in KNOWN_STATICS + (ADVANCED_SCREEN,))
    if unknown:
        row_engine.code(ctx, "warn", "unsupported_static", "%s: %s on -- not a static the rebuild of %s covers; "
                        "not built" % (where, ", ".join(unknown), MASTER))
    if not use_base(material_json):
        row_engine.code(ctx, "warn", "use_base_false_hw", "%s: UseBase off -- the Base image is the white default "
                        "(an unverified reading of the shader without its Base layer)" % where)
    return True


def reports_after_force(ctx, node, master, where):
    """A copy that draws nothing: `Base_Alpha_Multiply` 0 leaves no alpha, as the game's shader computes it."""
    if not handles(master) or BASE_ALPHA not in node.inputs or node.inputs[BASE_ALPHA].is_linked:
        return False
    if abs(float(node.inputs[BASE_ALPHA].default_value)) > 1e-9:
        return False
    row_engine.code(ctx, "note", "cm_draws_nothing", "%s: Base_Alpha_Multiply 0 -- the copy draws nothing, as the "
                    "game's shader computes it" % where)
    return True


def model_defaults(node, master, view):
    """The row's `defaults` on a model copy, where the chain says nothing. Returns the inputs written."""
    if not handles(master):
        return set()
    written = set()
    for socket_name, value in (row_engine.row_of(master).get("defaults") or {}).items():
        if socket_name in view.scalars or socket_name in view.colors or socket_name in view.switches:
            continue
        if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            values.set_socket(node.inputs[socket_name], value)
            written.add(socket_name)
    return written


def after_images(ctx, material, master, material_json, where):
    """`UseBase` off: the white default in the Base image node."""
    if not handles(master) or use_base(material_json):
        return False
    from . import vertex_anim
    image_node = vertex_anim._node(material, BASE_IMAGE)
    if image_node is None:
        return False
    image_node.image = textures.white_default()
    return True


def after_copy(ctx, material, info, where):
    """`UseMaskTex` on: the Mask at mip 0. Returns True when built."""
    return mask(ctx, material, info.master, info.json, where)


def mask(ctx, material, master, material_json, where):
    if not handles(master) or not statics(material_json).get(MASK_SWITCH):
        return False
    from . import vertex_anim
    return vertex_anim.mask_mip0(ctx, material, where, vertex_alpha=False)
