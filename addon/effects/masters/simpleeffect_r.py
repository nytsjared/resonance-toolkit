"""`M_SimpleEffect_R` ribbons: two UV layers and per-vertex particle values.

Seen on Lupa's `R1a06_Weiba` ribbon, `MI_Trans_Trail_005_R`. The ribbon, translucent colour pass only (Additive and
Masked are other pixel shaders: placed, reported). The map row carries `switch_defaults`, `force` (`UseUVInputs`,
`UseColorFloor`, `UseAddMix` on, `NoScreenFade` off), `reset_unset` / `reset_keep` and `kinds` ribbon; its named rules
are here:

* `ribbon_two_uv_layers` -- `UV0` (active render) = (U0, 1 - side), `UV1` = frame B (U1 = distance
  from the head / length, 1 - side). U0 = the record's `ribbonU0Override` where `uv0Settings` enables
  the per-particle override and the extractor folded it to `System.TraveledDistance` x slope: U0 =
  -slope x the distance from the head (older particles spawned earlier, at a shorter travelled
  distance, so U0 falls toward the tail), phase 0 at the head (the game's start value is not
  knowable). Otherwise `ScaledUniformly` with a `SmoothTransition` edge and particle ages:
  `ribbon_uv.frame_a_uniform` (U0 uniform in the particle index, lead / trail from the end ages; note
  `u0_scaled_uniformly`); otherwise `TiledOverRibbonLength`: distance / `TilingLength`; otherwise
  frame B. Either way reported.
* `particle_attributes` -- `ww_ParticleColor`, `ww_DynParam0`, `ww_DynParam1`, FLOAT_COLOR on the
  points, from the particle values at each spine point's age (Blender's linear interpolation between
  the points is the game's lerp). Unbound: DP0 (0, 0, 1, 0), DP1 (1, 1, 0, 1); a master with rule
  `dp0w_fallback_1` (`M_AdvancedEffect_R`) has its own unbound DP0, (0, 0, 1, 1). All three are always
  written (an absent attribute reads colour 0, alpha 1). A component the file leaves unknown takes the
  copy's socket value (the template's), reported. The copy links the template's `NG_ES_ParticleInputs`
  node to `ParticleColor` (+ A) and the eight `Dyn *` inputs, so its particle sockets carry no values
  and no keys.
* `simpleeffect_r_reports` -- reported, not built: unset statics, `Refraction` != 0 (no
  distortion object), a blend other than Translucent, `*_bScreenUV`, `Second_UV_Offset`, a UV switch
  past UV1, an edge colour with `UseDissolve`, the Second layer (`second_untested`).

`runtime_channel_vectors` needs nothing: without `deprecated_base_channels` the channel vectors
are written from the JSON by name. Object shadow visibility off (this master only).
"""

from mathutils import Vector

from ...core import json_read
from .. import effect_materials, niagara_values, row_engine
from ...shading import values

MASTER = "M_SimpleEffect_R"
RULE_TWO_UV = "ribbon_two_uv_layers"
RULE_ATTRIBUTES = "particle_attributes"
RULE_REPORTS = "simpleeffect_r_reports"
SHADOW_OFF = (MASTER,)
PARTICLE_GROUP = "NG_ES_ParticleInputs"
COLOR_ATTRIBUTE = "ww_ParticleColor"
ATTRIBUTES = {niagara_values.COLOR_INPUT: COLOR_ATTRIBUTE, "dynamic0": "ww_DynParam0",
              "dynamic1": "ww_DynParam1"}
UNBOUND = {"dynamic0": (0.0, 0.0, 1.0, 0.0), "dynamic1": (1.0, 1.0, 0.0, 1.0)}
# NG_ES_ParticleInputs output -> NG_ES_Master input.
LINKS = dict([("ParticleColor", niagara_values.PARTICLE_COLOR), ("ParticleColor A", niagara_values.PARTICLE_ALPHA)]
             + [("DP0.%s" % c, s) for c, s in zip("xyzw", niagara_values.PARTICLE_SOCKETS["dynamic0"])]
             + [("DP1.%s" % c, s) for c, s in zip("xyzw", niagara_values.PARTICLE_SOCKETS["dynamic1"])])
TRAVELLED = "System.TraveledDistance"
TILED = "TiledOverRibbonLength"
UNSET_STATICS = ("UseNoise", "UseMaskTex", "UseDissolve")
SCREEN_UVS = ("Base_bScreenUV", "Mask_bScreenUV", "Dissolve_bScreenUV", "Second_bScreenUV")
TRANSLUCENT = "BLEND_Translucent"


def two_uv(master):
    return row_engine.has_rule(master, RULE_TWO_UV)


def per_vertex(master, kind):
    """This renderer's particle values go into point attributes, not sockets."""
    return kind == row_engine.RIBBON and row_engine.has_rule(master, RULE_ATTRIBUTES)


# ------------------------------------------------------------------------- the two UV layers

def distances(points):
    """The distance of each spine point from the head (points[0]), in the file's units (cm)."""
    found = [0.0]
    for a, b in zip(points, points[1:]):
        found.append(found[-1] + (Vector(b) - Vector(a)).length)
    return found


def u0_values(plan):
    """(U0 per spine point, report kind, code, message)."""
    travelled = distances(plan["points"])
    length = travelled[-1]
    u0 = plan.get("u0") or {}
    settings = u0.get("settings") or {}
    override = u0.get("override") if isinstance(u0.get("override"), dict) else {}
    affine = override.get("affine") or []
    if settings.get("bEnablePerParticleUOverride"):
        term = affine[0] if len(affine) == 1 and isinstance(affine[0], dict) else {}
        slope = term.get("slope")
        if term.get("input") == TRAVELLED and isinstance(slope, (int, float)):
            return ([-float(slope) * d for d in travelled], "note", "u0_override",
                    "U0 = RibbonU0Override = %s x %s: -%s x the distance from the head, phase 0 at "
                    "the head (the game's start value is not knowable)"
                    % (TRAVELLED, round(float(slope), 6), round(float(slope), 6)))
        why = "the per-particle U0 override is not folded to %s x slope (%s)" % (
            TRAVELLED, ", ".join(sorted({str(t.get("input")) for t in affine
                                         if isinstance(t, dict)})) or "no affine")
    else:
        why = "no per-particle U0 override"
    from . import ribbon_uv                 # lazy: ribbon_uv imports this module lazily too
    uniform = ribbon_uv.frame_a_uniform(plan)
    if uniform is not None:
        u0_uniform, level, tag, message = uniform
        return (u0_uniform, level, tag, "%s; %s" % (why, message))
    mode = str(settings.get("DistributionMode") or "")
    tiling = settings.get("TilingLength")
    if mode.endswith(TILED) and isinstance(tiling, (int, float)) and tiling > 0:
        return ([d / float(tiling) for d in travelled], "warn", "u0_tiled",
                "%s; U0 = the distance from the head / TilingLength %s (edge modes not modelled)"
                % (why, tiling))
    return ([d / length if length > 1e-12 else 0.0 for d in travelled], "warn", "u0_frame_b",
            "%s, distribution %s; UV0 = frame B" % (why, mode.split("::")[-1] or "default"))


# ------------------------------------------------------------------------- particle attributes

def link_inputs(ctx, material, where, only=None):
    """The template's `NG_ES_ParticleInputs` node into the group's particle inputs (`only`: just these outputs, a
    row's `particle_links`)."""
    group = effect_materials.group_node(material)
    source = values.group_node(material, PARTICLE_GROUP)
    if group is None or source is None:
        row_engine.code(ctx, "warn", "particle_inputs_missing", "%s: the copy has no %s node, so "
                        "the ribbon's per-vertex particle values are not read" % (where, PARTICLE_GROUP))
        return False
    links = material.node_tree.links
    for output_name, input_name in LINKS.items():
        if only is not None and output_name not in only:
            continue
        out, into = source.outputs.get(output_name), group.inputs.get(input_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "particle_inputs_missing", "%s: %s.%s -> %s is missing"
                            % (where, PARTICLE_GROUP, output_name, input_name))
            continue
        if not into.is_linked:
            links.new(out, into)
    return True


def ages_of(count):
    """The particle age of each spine point: the file's five sample ages, else evenly spread."""
    from .. import sprites
    if count == len(sprites.AGES):
        return list(sprites.AGES)
    return [i / (count - 1) if count > 1 else 0.0 for i in range(count)]


def at_age(samples, age):
    """A component's five (age, value) samples, linear at `age`."""
    for (a0, v0), (a1, v1) in zip(samples, samples[1:]):
        if a0 <= age <= a1:
            return v0 if a1 == a0 else v0 + (v1 - v0) * (age - a0) / (a1 - a0)
    return samples[0][1] if age < samples[0][0] else samples[-1][1]


def point_values(plan, node, master=None):
    """{attribute: [(r, g, b, a) per spine point]} and the components that took the copy's
    socket value. A master with rule `dp0w_fallback_1` (`M_AdvancedEffect_R`) has its own unbound DP0."""
    from . import advancedeffect_r
    unbound_values = dict(UNBOUND)
    if advancedeffect_r.unbound_dp0(master) is not None:
        unbound_values["dynamic0"] = advancedeffect_r.unbound_dp0(master)
    count = len(plan["points"])
    ages = plan.get("ages") or ages_of(count)          # the particles' own ages first
    found, missing = {}, []
    for key, attribute in ATTRIBUTES.items():
        if key in unbound_values and key in (plan.get("unbound") or ()):
            found[attribute] = [unbound_values[key]] * count
            continue
        static, keys = plan["attrs"].get(key) or (None, {})
        sockets = niagara_values.PARTICLE_SOCKETS[key]
        if key == niagara_values.COLOR_INPUT:
            colour = node.inputs.get(niagara_values.PARTICLE_COLOR) if node is not None else None
            alpha = node.inputs.get(niagara_values.PARTICLE_ALPHA) if node is not None else None
            fallback = (list(colour.default_value)[:3] if colour is not None else [1.0] * 3) + \
                [float(alpha.default_value) if alpha is not None else 1.0]
            names = ["%s.%s" % (niagara_values.PARTICLE_COLOR, c) for c in "rgb"] + [niagara_values.PARTICLE_ALPHA]
        else:
            fallback = [float(node.inputs[s].default_value) if node is not None and s in node.inputs
                        else 0.0 for s in sockets]
            names = list(sockets)
        rows = []
        for age in ages:
            row = []
            for c in range(4):
                if c in keys:
                    row.append(at_age(keys[c], age))
                elif static and c < len(static) and static[c] is not None:
                    row.append(float(static[c]))
                else:
                    row.append(fallback[c])
                    if names[c] not in missing:
                        missing.append(names[c])
            rows.append(tuple(row))
        found[attribute] = rows
    return found, missing


def write_attributes(ctx, plan, obj, material):
    """The three point attributes on the strip (two vertices per spine point)."""
    node = effect_materials.group_node(material) if material is not None else None
    found, missing = point_values(plan, node, material.get("ww_master") if material is not None else None)
    mesh = obj.data
    for attribute, rows in found.items():
        layer = mesh.color_attributes.get(attribute)
        if layer is not None:
            mesh.color_attributes.remove(layer)
        layer = mesh.color_attributes.new(attribute, "FLOAT_COLOR", "POINT")
        for i, row in enumerate(rows):
            for vertex in (2 * i, 2 * i + 1):
                if vertex < len(layer.data):
                    layer.data[vertex].color = row
    if missing:
        row_engine.code(ctx, "warn", "particle_value_default", "%s: %s not known from the "
                        "transforms file; the copy's socket value stands in"
                        % (obj.name, ", ".join(missing)))
    return found


# ------------------------------------------------------------------------- reports

def reports(ctx, node, master, view, material_json, where):
    if not row_engine.has_rule(master, RULE_REPORTS):
        return
    scalar = lambda key: float(view.scalars.get(key) or 0.0)   # noqa: E731
    unset = [s for s in UNSET_STATICS if s not in view.switches]
    if unset:
        row_engine.code(ctx, "warn", "static_unset", "%s: %s unset in the chain (the master "
                        "exports no defaults): %s" % (where, ", ".join(unset), ", ".join(
                            "%s %s" % (s, "on" if node.inputs[s].default_value else "off")
                            for s in unset if s in node.inputs)))
    if scalar("Refraction"):
        row_engine.code(ctx, "warn", "refraction_no_object", "%s: Refraction %s -- no distortion "
                        "object for this master (Distortion Intensity reads the alpha before the "
                        "particle alpha and the fade: up to 0.094 off); colour only"
                        % (where, scalar("Refraction")))
    blend = json_read.base_property(material_json, "BlendMode")
    if blend != TRANSLUCENT:
        row_engine.code(ctx, "warn", "blend_not_decoded", "%s: %s -- only the translucent "
                        "permutation is supported" % (where, blend))
    screen = [k for k in SCREEN_UVS if scalar(k)]
    if screen:
        row_engine.code(ctx, "warn", "screen_uv_untested", "%s: %s on -- untested in Blender"
                        % (where, ", ".join(screen)))
    offset = tuple(view.colors.get("Second_UV_Offset") or (0.0, 0.0))[:2]
    if any(abs(float(c)) > 1e-6 for c in offset):
        row_engine.code(ctx, "warn", "second_uv_offset", "%s: Second_UV_Offset %s has no input"
                        % (where, tuple(round(float(c), 4) for c in offset)))
    far = sorted(k for k in row_engine.UV_SWITCHES if view.colors.get(k) is not None
                 and any(abs(float(v)) > 1e-6 for v in tuple(view.colors[k])[2:4]))
    if far:
        row_engine.code(ctx, "warn", "uv2_switch", "%s: %s select(s) UV2 or above; the ribbon "
                        "has UV0 / UV1 only" % (where, ", ".join(far)))
    dissolve = node.inputs.get("UseDissolve")
    edge = tuple(node.inputs[row_engine.EDGE_COLOUR].default_value)[:3] \
        if row_engine.EDGE_COLOUR in node.inputs else ()
    if dissolve is not None and dissolve.default_value and any(abs(float(c)) > 1e-6 for c in edge):
        row_engine.code(ctx, "note", "edge_colour", "%s: %s %s with UseDissolve -- live only where "
                        "Dyn Edge (DP1.y) is not 0" % (where, row_engine.EDGE_COLOUR,
                                                       tuple(round(float(c), 4) for c in edge)))
    second = node.inputs.get(row_engine.SECOND_SWITCH)
    if second is not None and second.default_value:
        row_engine.code(ctx, "warn", "second_untested", "%s: UseSecondTex on -- the Second layer "
                        "is mapped onto NG_ES_Master's Second path, untested" % where)
