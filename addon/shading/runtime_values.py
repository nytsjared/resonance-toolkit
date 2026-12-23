"""Runtime values and manual adjustments, written after the JSON.

Some parameters are set by the game at runtime, so the exported JSON holds the asset's value,
not the one the frame was drawn with. Those rows hold the value the game renders with. The
others are manual adjustments, where the JSON value does not look right in Blender. This is the
only place the addon writes a value that is not in the JSON. Add rows only for a value the game
is known to render with, or for a manual adjustment the user asked for.

    {source material: {group input: (value, where it came from)}}

An input named `<group>/<input>` belongs to an effect node of that group (`NG_XingHen`), written
once that node is in (`apply_effect`); a plain name to the material's value groups (`apply`).

A row applies to the material it names and nothing else -- not to its other states: Aimisi's
`Fx02` and `Fx03` keep their JSON values.
"""

from ..core import naming
from . import values

MANUAL = "manual adjustment"
GREY_04 = (0.04, 0.04, 0.04, 1.0)
SANHUA_EYE = {
    "NG_XingHen/UVpositionX": (-0.025, MANUAL),
    "NG_XingHen/XingHenPosition": (1.0, MANUAL),
    "NG_XingHen/UVScaleY": (1.0, MANUAL),
}

# Aimisi's Mech form: the game's breath pulse and its skin colour as the game draws them. The skin is not the MI's:
# the albedo follows the skin term, which is 0 here (no skin factor, no type mask; the region is the vertex colour).
# The breath thresholds come from the general rules in `partc.py`.
MECH_FORM = {
    "UseGameBreathPulse": (True, "runtime value (the game's breath pulse)"),
    "UseGameSkinColor": (True, "runtime value (the game's skin term)"),
    "UseSkinMask": (False, "runtime value (the game's skin term)"),
    "DefaultSkinFactor": (0.0, "runtime value (the game's skin term)"),
    "SkinColor": ((1.0, 1.0, 1.0, 1.0), "runtime value (the master's default)"),
    "UseTypeMask": (False, "runtime value (no type mask in the game's draw)"),
}
MECH_FORM_PARTS = ("Head1", "Head2", "Body", "Hand", "Leg", "Wing")

RUNTIME_VALUES = {
    "MI_R2T1AimisiMd10011Fx01": {
        "HeartTransition_Power_Layer1": (20.0, "runtime value (JSON = 0)"),
        "HeartTransition_Power_Layer2": (20.0, "runtime value (JSON = 0)"),
    },
    "MI_R2T1SanhuaMd10011Eye": SANHUA_EYE,
    "MI_R2T1SanhuaMd20011Eye": SANHUA_EYE,
    # The JSON's 0.03 is the value the game renders with, at which the overlay writes nothing;
    # the template's 0.6 is the value wanted on screen.
    "MI_ML1LinrenMd00201BodyBT": {
        "NG_MonsterSPDistortion/UseRefract": (0.6, "manual adjustment"),
    },
    "MI_R2T1SanhuaMd10011Up": {
        "UseToonSpecular": (False, MANUAL),
        "StockingLightColor": (GREY_04, MANUAL),
    },
}
RUNTIME_VALUES.update({"MI_R2T1AimisiGDMd10011" + part: MECH_FORM for part in MECH_FORM_PARTS})
EFFECT_SEPARATOR = "/"


def _write(ctx, material, nodes, rows):
    written = []
    for input_name, (value, source) in rows.items():
        targets = [node for node in nodes if input_name in node.inputs
                   and not node.inputs[input_name].is_linked]
        if not targets:
            ctx.report.warn("value", "%s: no input %s for the runtime value %s (%s)"
                                     % (material.name, input_name, value, source))
            continue
        for node in targets:
            values.set_socket(node.inputs[input_name], value)
        written.append("%s = %s (%s)" % (input_name, value, source))
    if written:
        ctx.report.note("%s: runtime value(s) over the JSON -- %s"
                        % (material.name, "; ".join(written)))
    return written


def apply(ctx, name, material, template):
    """Write this material's plain rows onto its value groups' inputs. Returns what was written."""
    rows = {k: v for k, v in RUNTIME_VALUES.get(name, {}).items() if EFFECT_SEPARATOR not in k}
    if not rows:
        return []
    nodes = [values.group_node(material, tree) for tree in values.VALUE_GROUPS.get(template, ())]
    return _write(ctx, material, [node for node in nodes if node is not None], rows)


def effect_rows(name, group):
    """{input: (value, source)} for this material's rows on an effect node of `group`."""
    prefix = group + EFFECT_SEPARATOR
    return {k[len(prefix):]: v for k, v in RUNTIME_VALUES.get(name, {}).items()
            if k.startswith(prefix)}


def apply_effect(ctx, name, material, node):
    """Write this material's `<group>/<input>` rows onto the effect node `node`."""
    rows = effect_rows(name, naming.strip_suffix(node.node_tree.name))
    return _write(ctx, material, [node], rows) if rows else []
