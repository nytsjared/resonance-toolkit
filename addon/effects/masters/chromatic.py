"""`M_AdvancedEffect_CA_MP`: the colour-split mesh effect, a value set on `NG_ES_Master` in a `WW_ES_Master` copy.

The by-name fill writes the colour-split inputs (`Chromatic_Base`, `Chromatic_Rotation`) and the row's `key_map` the
radial switch, whose game name is not an input name. This module adds the row's rule `chromatic_when_needed`:

* `UseChromatic` is on only where the colour-split law differs from the plain law: a non-zero `Chromatic_Base`, or
  `Base_bUseChannelAsEmissive` non-zero together with a non-zero `Base_EmissiveSwitch` alpha or any non-zero
  `Base_AlphaSwitch` colour channel. Everywhere else the plain law is exactly the game's, and off costs less;
* terms the group does not draw are reported (`ca_mp_unbuilt_term`) when the material sets them non-zero: the
  colour-split dither, the desaturation after refine, the colour texture's offset and the rim alpha path.

Runs in `row_engine.after_fill`, before the row's `force`. A compendium whose `NG_ES_Master` lacks the row's
`requires` inputs is refused before the fill (`row_engine.refused`).
"""

from .. import row_engine
from ...shading import values

MASTER = "M_AdvancedEffect_CA_MP"
RULE = "chromatic_when_needed"
SWITCH = "UseChromatic"
# The terms the group does not draw, with the components the game reads (1: a scalar).
UNBUILT = {"Chromatic_UseDither": 1, "Base_Desaturation": 1, "Second_UV_Offset": 2, "Rim_EffectAsAlpha": 1,
           "Rim_EffectAsAlphaInvert": 1}


def handles(master):
    return bool(master) and row_engine.has_rule(master, RULE)


def found(view, name):
    """A parameter's value from the chain over the master's defaults: a float, a tuple, or None when unset."""
    if name in view.scalars:
        return float(view.scalars[name])
    if name in view.colors:
        return tuple(float(c) for c in tuple(view.colors[name]))
    if name in view.switches:
        return 1.0 if view.switches[name] else 0.0
    return None


def scalar(view, name):
    value = found(view, name)
    return 0.0 if value is None else (value if isinstance(value, float) else value[0])


def components(view, name, count=4):
    value = found(view, name)
    if value is None:
        return (0.0,) * count
    value = (value,) if isinstance(value, float) else value
    return (tuple(value) + (0.0,) * count)[:count]


def needed(view):
    """Does the colour split change this material's look (the rule in the module docstring)?"""
    channel = scalar(view, "Base_bUseChannelAsEmissive") != 0.0
    return (scalar(view, "Chromatic_Base") != 0.0
            or (channel and components(view, "Base_EmissiveSwitch")[3] != 0.0)
            or (channel and any(c != 0.0 for c in components(view, "Base_AlphaSwitch")[:3])))


def unbuilt(view):
    """{parameter: value} of the terms the group does not draw that this material sets non-zero."""
    out = {}
    for name, count in UNBUILT.items():
        value = found(view, name)
        if value is None:
            continue
        read = (value,) if isinstance(value, float) else tuple(value)[:count]
        if any(v != 0.0 for v in read):
            out[name] = value
    return out


def after_fill(ctx, material, node, master, view, material_json, where):
    """`UseChromatic` by the rule and the not-drawn terms reported. Returns True for a copy of this master."""
    if not handles(master):
        return False
    socket = node.inputs.get(SWITCH)          # present: the row's `requires` refused a group without it
    if socket is not None and not socket.is_linked:
        values.set_socket(socket, needed(view))
    for name, value in unbuilt(view).items():
        shown = round(value, 6) if isinstance(value, float) else tuple(round(v, 6) for v in value)
        row_engine.code(ctx, "warn", "ca_mp_unbuilt_term", "%s: %s is %s; the group does not draw this term, so "
                        "the copy draws as if it were 0" % (where, name, shown))
    return True
