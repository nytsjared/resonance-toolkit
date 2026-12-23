"""`M_AdvancedEffectAirWall_MP`: the window light beams (a cylinder per beam, one particle each).

The values go on `WW_ES_Master` through the map row, which is `M_AdvancedEffect_MP`'s with the three rules below on top.
The row's `force` turns the centre fade on and the view-angle fade and second texture off.

* `uv_scale_add_bake` -- the game adds the actor's `UV_ScaleU_Add` to the horizontal tiling of every layer at run time.
  After the fill, x of `UVParam`, `Base_UV`, `Mask_UV` and `Dissolve_UV` is multiplied by 1 + `UV_ScaleU_Add` (y by
  1 + the vertical add, 0 when the actor has none). The value is part of the copy's signature, so two beams with
  different values never share a copy.
* `ambient_light_strength` -- `LightColorStrength` is the actor's `ambient_light_strength_override`; an actor without
  one keeps the material's own value, reported.
* `center_circle_mask` -- `center_mask.center_circle_mask`, when the material's `UseCenterCircleMask` is on.

A beam's per-actor numbers (colour, base offset, dissolve, noise strength, the tiling add, the ambient override) are
read from the effects file's placement values; which dynamic channel carries which user parameter is read from the
system's transforms file (`materialInputs`), never fixed per scene. A channel that is not a plain user parameter keeps
the transforms file's value and is reported.
"""

import json
import math

from ...shading import values
from .. import niagara_values, row_engine
from . import center_mask

MASTER = "M_AdvancedEffectAirWall_MP"
RULE_BAKE, RULE_AMBIENT = "uv_scale_add_bake", "ambient_light_strength"
BAKE_SOCKETS = ("UVParam", "Base_UV", "Mask_UV", "Dissolve_UV")
AMBIENT_SOCKET = "LightColorStrength"
# The placement values that are not sockets: they travel in the particle values under these keys until the copy exists.
UV_ADD, UV_ADD_V, AMBIENT = "UV_ScaleU_Add", "UV_ScaleV_Add", "ambient_light_strength_override"
EXTRA_KEYS = (UV_ADD, UV_ADD_V, AMBIENT)
COLOUR_PARAMETER = "Color"
USER_PREFIX = "User."
MATERIAL_KEYS = ("color", "dynamic0", "dynamic1", "dynamic2", "dynamic3")
TOLERANCE = 1e-6


def handles(master):
    return master == MASTER


def honoured(master):
    """The static switch the master answers for without a group input: the circle mask."""
    return (center_mask.CCM_SWITCH,) if handles(master) else ()


# ---------------------------------------------------------------------- the placement's values

def _user_name(text):
    return text[len(USER_PREFIX):] if text.startswith(USER_PREFIX) else text


def placement_values(record, parameters, ambient=None, defaults=None):
    """(particle {socket: value}, extras {key: value}, [problems]) for one beam.

    `record`: the renderer's record of the transforms file; `parameters`: the placement's user values;
    `ambient`: the actor's own ambient override or None; `defaults`: the system's own user values (`userDefaults`). The record's own values come first (what the system leaves
    on each channel); a user parameter then replaces the component that carries it. A component is the carrier of a
    parameter when the channel's constant value equals the parameter's default, which is how the transforms file
    shows a plain pass-through; a channel bound to anything else keeps its value and is a problem."""
    problems = []
    found = niagara_values.particle_inputs(record)
    particle = dict(found[0]) if found else {}
    extras = {}
    inputs = (record or {}).get("materialInputs") if isinstance((record or {}).get("materialInputs"), dict) else {}
    defaults = defaults or {}
    for key in MATERIAL_KEYS:
        entry = inputs.get(key) or {}
        names = [_user_name(u) for u in entry.get("userDefaults") or ()]
        if key == "color":
            if any(n.split(".")[0] == COLOUR_PARAMETER for n in names) and COLOUR_PARAMETER in parameters:
                colour = parameters[COLOUR_PARAMETER]
                particle[niagara_values.PARTICLE_COLOR] = tuple(float(c) for c in colour[:3]) + (1.0,)
                particle[niagara_values.PARTICLE_ALPHA] = 1.0
            elif not names and COLOUR_PARAMETER in parameters:
                problems.append("the colour channel reads no user parameter, so the placement's %s is not used"
                                % COLOUR_PARAMETER)
            continue
        wanted = [n for n in names if n in parameters]
        if not wanted:
            continue
        sockets = niagara_values.PARTICLE_SOCKETS.get(key)
        value = list(entry.get("value") or [None] * 4)
        claimed = {}
        for name in wanted:
            if name == UV_ADD:
                extras[UV_ADD] = float(parameters[name])           # the tiling add is baked, it has no channel
                continue
            if sockets is None:
                problems.append("%s feeds a channel with no socket (%s)" % (name, key))
                continue
            default = defaults.get(USER_PREFIX + name)
            matches = [c for c, socket in enumerate(sockets) if c < len(value) and value[c] is not None
                       and default is not None and math.isclose(float(value[c]), float(default), abs_tol=TOLERANCE)]
            claimed[name] = matches
        taken = {m[0] for m in claimed.values() if len(m) == 1}
        for name, matches in claimed.items():
            free = [c for c in matches if len(matches) == 1 or c not in taken]
            if len(free) != 1:
                problems.append("%s: its channel in %s cannot be told from the transforms file (%d candidates); "
                                "the file's value is kept" % (name, key, len(free)))
                continue
            particle[sockets[free[0]]] = float(parameters[name])
    if UV_ADD_V in parameters:
        extras[UV_ADD_V] = float(parameters[UV_ADD_V])
    if ambient is not None:
        extras[AMBIENT] = float(ambient)
    return particle, extras, problems


def missing_parameters(record, parameters):
    """The user parameters the renderer's channels read that the placement does not give (colour parts count as one)."""
    inputs = (record or {}).get("materialInputs") if isinstance((record or {}).get("materialInputs"), dict) else {}
    bound = {_user_name(u).split(".")[0] for key in MATERIAL_KEYS for u in (inputs.get(key) or {}).get("userDefaults") or ()}
    return sorted(n for n in bound if n not in parameters)


def split(info, particle):
    """(particle without the placement-only keys, those keys): the signature carries them, the copy writes them."""
    if info is None or not handles(info.master) or not particle:
        return particle, {}
    kept = {k: v for k, v in particle.items() if k not in EXTRA_KEYS}
    return kept, {k: particle[k] for k in EXTRA_KEYS if k in particle}


def signature(extras):
    return "|airwall:" + json.dumps({k: round(float(v), 5) for k, v in sorted(extras.items())}) if extras else ""


# ---------------------------------------------------------------------- the copy

def after_copy(ctx, material, info, where):
    """The centre circle mask node, on a new copy of the master's."""
    if not handles(info.master):
        return
    from .. import effect_materials
    node = effect_materials.group_node(material)
    if node is None or not row_engine.has_rule(info.master, center_mask.RULE_CCM):
        return
    switches = {k: bool(v) for k, v in (getattr(info.json, "switches", {}) or {}).items()}
    if switches.get(center_mask.CCM_SWITCH):
        center_mask.center_circle_mask(ctx, material, node, effect_materials.merged(info.json), where)


def finish(ctx, material, info, extras):
    """The tiling bake and the ambient strength, on a copy whose values are written."""
    if not handles(info.master):
        return
    from .. import effect_materials
    node = effect_materials.group_node(material)
    if node is None:
        return
    where = material.name
    if row_engine.has_rule(info.master, RULE_BAKE):
        bake(ctx, node, extras.get(UV_ADD), extras.get(UV_ADD_V), where)
    if row_engine.has_rule(info.master, RULE_AMBIENT):
        ambient(ctx, node, extras.get(AMBIENT), where)


def bake(ctx, node, add_u, add_v, where):
    """x of each layer's tiling times 1 + the horizontal add (y times 1 + the vertical add, 0 when there is none)."""
    k_u, k_v = 1.0 + float(add_u or 0.0), 1.0 + float(add_v or 0.0)
    if add_u is None:
        row_engine.code(ctx, "warn", "airwall_param_missing", "%s: the placement has no %s, so the tiling is not "
                        "widened (a factor of 1)" % (where, UV_ADD))
    done = []
    for name in BAKE_SOCKETS:
        socket = node.inputs.get(name)
        if socket is None or socket.is_linked:
            continue
        held = tuple(float(c) for c in socket.default_value)
        values.write(socket, (held[0] * k_u, held[1] * k_v) + held[2:])
        done.append(name)
    row_engine.code(ctx, "note", RULE_BAKE, "%s: x of %s times %s, y times %s" % (
        where, ", ".join(done) or "no layer", round(k_u, 5), round(k_v, 5)))
    return done


def ambient(ctx, node, strength, where):
    socket = node.inputs.get(AMBIENT_SOCKET)
    if socket is None or socket.is_linked:
        return
    if strength is None:
        row_engine.code(ctx, "note", RULE_AMBIENT, "%s: the actor sets no ambient light strength; the material's "
                        "own %s stands" % (where, round(float(socket.default_value), 5)))
        return
    values.write(socket, float(strength))
    row_engine.code(ctx, "note", RULE_AMBIENT, "%s: %s = %s (the actor's own value)" % (
        where, AMBIENT_SOCKET, round(float(strength), 5)))


# ---------------------------------------------------------------------- scene inputs

def vertex_fog(ctx, objects, materials):
    """`GN_ES_VertexFog` last on each beam object and `UseVertexFog` on in its materials, when the scene's effect-fog
    switch is on and the group is in the file; otherwise off, said once. Returns the objects given the fog."""
    import bpy
    from .. import effect_fog
    from ...core import naming
    if not objects:
        return []
    group = naming.find(bpy.data.node_groups, effect_fog.GROUP)
    if not getattr(ctx.scene, effect_fog.ENABLE_PROPERTY, False) or group is None:
        row_engine.code(ctx, "warn", "airwall_fog_off", "the beams are drawn without vertex fog (%s)" % (
            "the fog group is missing" if group is None else "the scene's Effect Fog switch is off"))
        return []
    from .. import effect_materials
    done = []
    for obj in objects:
        if not effect_fog.fog_modifiers(obj):
            modifier = obj.modifiers.new(effect_fog.GROUP, "NODES")
            modifier.node_group = group
        modifier = effect_fog.fog_modifiers(obj)[0]
        index = list(obj.modifiers).index(modifier)
        if index != len(obj.modifiers) - 1:
            obj.modifiers.move(index, len(obj.modifiers) - 1)
        done.append(obj)
    for material in materials:
        node = effect_materials.group_node(material)
        if node is not None and effect_fog.USE_VERTEX_FOG in node.inputs:
            node.inputs[effect_fog.USE_VERTEX_FOG].default_value = True
    return done
