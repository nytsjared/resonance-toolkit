"""`M_VertexAnimation_ScreenCapture`, Luosela's photograph card (`MI_VertexAnimation_ScreenCapture_39002`).

The runtime snapshot is reported only; the undecoded permutations get the plain value set. The row
(`data/master_map.json`) carries the 46-key value set as `force` on a `WW_ES_Master` copy; `row_engine.particle_rules`
drops forced inputs from the particle values (`ParticleColor` stays (1, 1, 1, 1)). The rules here:

* `screen_capture_snapshot` -- the Base image is a runtime snapshot, not an MI texture: `Image Base` stays empty (the
  card is black) and `frozen render required` is reported once per MI. No stand-in is loaded.
* Dithered from the opaque BlendMode (the row's `material` key is informational), culling from `TwoSided`.
* `uvswitch_vec4` -- the JSON `UVSwitch` is the Base switch, never the noise socket `UVSwitch`; the row forces
  `Base_UVSwitch G` 0 (one UV set: the game reads UV min(k, NumTexCoords - 1)). On a mesh with more UV layers a switch
  other than UV0 is reported.
* A translucent BlendMode or a static switch on (`_770001`, `_Burst`): `permutation_not_decoded`, the plain value
  set placed.
"""

from ...core import json_read, naming
from .. import row_engine

MASTER = "M_VertexAnimation_ScreenCapture"
RULE_SNAPSHOT, RULE_UVSWITCH = "screen_capture_snapshot", "uvswitch_vec4"
UVSWITCH = "UVSwitch"
BLEND_OPAQUE = "BLEND_Opaque"
NOTED = "_screen_capture_noted"


def handles(master):
    return row_engine.has_rule(master, RULE_SNAPSHOT)


def after_fill(ctx, material, node, master, view, material_json, where):
    """The snapshot report, the render method and culling, the permutation check -- before the row's `force`."""
    if not handles(master):
        return
    mi = naming.strip_suffix(material_json.material or "") or where
    noted = getattr(ctx, NOTED, None)
    if noted is None:
        noted = set()
        setattr(ctx, NOTED, noted)
    if mi not in noted:
        noted.add(mi)
        row_engine.code(ctx, "warn", RULE_SNAPSHOT, "frozen render required: %s (%s); Image Base stays empty, the card is "
                        "black" % (mi, MASTER))
    blend = json_read.base_property(material_json, "BlendMode") or BLEND_OPAQUE
    on = sorted(k for k, v in (getattr(material_json, "switches", {}) or {}).items() if v)
    if blend != BLEND_OPAQUE or on:
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: %s%s is not the rebuilt _39002 permutation; its "
                        "plain value set is placed" % (mi, blend, "; statics on %s" % ", ".join(on) if on else ""))
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = not json_read.base_property(material_json, "TwoSided")


def uv_switch(ctx, info, obj, where):
    """The JSON `UVSwitch` read as the Base switch; on a mesh with more than one UV layer a switch off UV0 is
    reported (the row forces UV0)."""
    if info is None or not row_engine.has_rule(info.master, RULE_UVSWITCH):
        return
    value = getattr(info.json, "colors", {}).get(UVSWITCH)
    if value is None or obj is None or getattr(obj, "type", None) != "MESH" or len(obj.data.uv_layers) <= 1:
        return
    from .. import effect_materials
    hot = effect_materials.one_hot(value)
    if hot is None or hot[1] != 0:
        row_engine.code(ctx, "warn", RULE_UVSWITCH, "%s: UVSwitch %s on a mesh with %d UV layers; Base_UVSwitch G is "
                        "forced to UV0" % (where, tuple(round(v, 4) for v in value), len(obj.data.uv_layers)))

