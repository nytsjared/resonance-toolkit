"""`M_EffectDispersion_MP` (the rainbow caustic star disc and its distortion pass).

The copy is the generic fill of the template `WW_EffectDispersion_MP` on its `NG_Dispersion` node (a
`defaults.group_aliases` entry): the chain by name, `Additive` from the blend, `CausticTex` on `Image Caustic` (the
row's `images`, colour space Non-Color), the fade node by the `depth_fade` rule, the Niagara-bound `Saturation` /
`Radius` as on `M_SimpleEffect_MP`, the distortion twin by `distortion_copy` (generalised to any aliased group). This
module adds what is the master's own:

* DP0 -- the renderer's `DynamicMaterialParameter` x / y are `Refraction` / `Density` (the master's
  DynamicParameterNames); the other dynamic components feed nothing. Unbound: 1 / 1 (identity; 0 would blank the
  colour and the distortion).
* `System Age` -- the system age at Scene Time 0: minus the spawn time in the scene (a notify's on frame), 0 without a
  timeline (as for `M_Ray_S`); part of the particle values, so copies of other spawns differ. Never keyed.
* Particle colour and DP0 -- typed on the copy like the other particle inputs, instead of the attribute links: a placed
  disc keeps the Niagara colour, up to 3 in the game, and needs no `ww_ParticleColor`. No Dispersion emitter has a curve
  group, so the template's `NG_ES_ParticleInputs` stays unlinked.
* Reports: `permutation_not_decoded` (a blend other than additive), `permutation_unverified` (no `UseDepthFade` static:
  `MI_Add_Dispersion_140001_MP`), `dispersion_unmapped` (`Speed` / `Stertch` / `Twitch` off their master defaults:
  not written), `texture_missing` (an empty `Image Caustic` renders nothing).
"""

from .. import model_effects, row_engine
from ...shading import routing, values

MASTER = "M_EffectDispersion_MP"
GROUP = "NG_Dispersion"
# The particle-input socket names for DP0.x / DP0.y (niagara_values.PARTICLE_SOCKETS) -> this group's.
DP_SOCKETS = {"Dyn Base Offset": "Refraction", "Dyn Mask Offset": "Density"}
UNBOUND_DP0 = {"Refraction": 1.0, "Density": 1.0}
AGE = "System Age"
DEPTH_SWITCH, ADDITIVE_BLEND, FADE_GROUP = "UseDepthFade", "BLEND_Additive", "NG_ES_SceneDepthFade"
UNMAPPED = {"Speed": 1.0, "Stertch": 1.0, "Twitch": 1.0}     # the master's defaults
CAUSTIC = "Image Caustic"


def handles(master):
    """The MP master or a `same_as` row of it (`M_EffectDispersion_S`)."""
    return routing.canonical_master(master) == MASTER


def _renamed(key):
    name = key[0] if isinstance(key, tuple) else key
    if name in DP_SOCKETS:
        return (DP_SOCKETS[name],) + key[1:] if isinstance(key, tuple) else DP_SOCKETS[name]
    return None if name in dropped() else key


def dropped():
    from .. import niagara_values
    return {n for k in ("dynamic0", "dynamic1") for n in niagara_values.PARTICLE_SOCKETS[k] if n and n not in DP_SOCKETS}


def particle_values(ctx, particle, series, ages, keyed):
    """The particle input values under this group's names, plus `System Age` for a placement with a timeline."""
    out = []
    for table in (particle, series, ages):
        if not table:
            out.append(table)
            continue
        renamed = {}
        for key, value in table.items():
            new = _renamed(key)
            if new is not None:
                renamed[new] = value
        out.append(renamed)
    particle, series, ages = out
    if keyed is not None and ctx.scene is not None:
        fps = ctx.scene.render.fps / (ctx.scene.render.fps_base or 1.0)
        particle = dict(particle or {})
        particle[AGE] = -float(keyed(0.0)) / fps
    return particle, series, ages


def after_copy(ctx, material, info, unbound, where):
    """The unbound DP0, the reports and the caustic image's sampling, on a new copy."""
    from .. import effect_materials
    node = effect_materials.group_node(material)
    if node is None:
        return
    if "dynamic0" in (unbound or ()):
        for socket_name, value in UNBOUND_DP0.items():
            if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
                values.set_socket(node.inputs[socket_name], value)
        row_engine.code(ctx, "note", "dispersion_unbound_dp0", "%s: DP0 unbound: Refraction / Density 1 (identity)" % where)
    view = effect_materials.merged(info.json)
    if info.blend != ADDITIVE_BLEND:
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: %s -- only the additive permutation is verified; "
                        "Additive off draws NG_ES_BlendTail's translucent tail, never compared" % (where, info.blend))
    if DEPTH_SWITCH not in view.switches:
        # The template's fade node has UseDepthFade on (the rebuilt permutation), and depth_fade does not touch the
        # node while the switch is off, so it is turned off here.
        fade = values.group_node(material, FADE_GROUP)
        if fade is not None and DEPTH_SWITCH in fade.inputs:
            fade.inputs[DEPTH_SWITCH].default_value = False
        row_engine.code(ctx, "warn", "permutation_unverified", "%s: no %s static -- the depth fade off; the rest of "
                        "this PS is not the one checked in the game" % (where, DEPTH_SWITCH))
    off = ["%s %s" % (k, view.scalars[k]) for k, default in UNMAPPED.items()
           if k in view.scalars and abs(float(view.scalars[k]) - default) > 1e-6]
    if off:
        row_engine.code(ctx, "warn", "dispersion_unmapped", "%s: %s -- which of PanSpeed / PolarScale / SphereRadius "
                        "they feed is not supported; the template's stand" % (where, ", ".join(off)))
    image = model_effects.image_node_named(material, CAUSTIC)
    if image is not None and image.image is None:
        row_engine.code(ctx, "warn", "texture_missing", "%s: %s is empty (CausticTex unresolved): the disc renders "
                        "nothing" % (where, CAUSTIC))
    elif image is not None:
        image.interpolation, image.extension = "Linear", "REPEAT"

