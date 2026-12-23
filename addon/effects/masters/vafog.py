"""`M_VertexAnimation_Fog_MP`: ChongLou's local-space WPO glow and Kanteleila's VAT jellyfish / fish.

The values go on `WW_ES_Master` through the map row (`Base_bAddSecond` fold, `vafog_depth_fade` in `depth_fade.py`, the
by-name fill, the row's `force`, `particle_links` for the six particle inputs); the vertex stage of the reference
permutation (`Use WPO` + `UseLocalSpace`) is `mesh_wpo.py`'s (`GN_ES_MeshWPO`, the noise and local-space sockets by name,
the particle scale after it). This module holds the row's own rules:

* `vafog_vat` -- an MI with `Use WPO` off and a `MorphTexture` other than `T_DefaultColorBlack_Linear_D` is a true VAT:
  `GN_ES_VAT` (as `vat_tools` family B: `UseMorphTargetRows` on, the MI's `VertexAnim_Frame` / `VertexAnim_TimeDebug` /
  `VertexAnim_Strength`, the float `.exr`) then `GN_ES_ParticleScale`, so the particle scale reaches the vertex after the
  offset. `MorphTexture` at the master's default is no vertex stage (a black texture is a zero offset). The phase DP2.x
  comes from the renderer's curve table (`Write DP2`); none: the group's unbound 1 = the last frame.
* `rim_before_particle` -- the game lerps the rim before the particle colour: `Rim_Color`.rgb x `ParticleColor` goes
  into `Group > Rim_Color` (a `Rim x Particle` Vector Math node on `NG_ES_ParticleInputs`' colour; a copy whose particle
  colour is a constant folds it into the socket). `rim_emissive_ceil` -- `Rim_EffectAsEmissiveColor` = ceil(value) (the
  constant buffer holds the ceil).
* `center_circle_mask` -- `UseCenterCircleMask` on: `NG_ES_CenterCircleMask` (compendium) between
  `NG_ES_MeshSelect` and `Group > GlobalOpacity` with the three `Opacity_Center*` values; the group missing: reported,
  drawn without.
* `vafog_reports` -- `effect_time_not_modelled`, `wpo_noise_screen_uv_not_built`, `rim_alpha_not_built`,
  `second_uv_offset_not_built`, `permutation_not_decoded`, and `wpo_noise_unverified` (note, in `mesh_wpo.py`) when the
  WPO-mask noise is on. The vertex alpha (`Opacity_bVertexAlphaToMask`) is linked from the template's `Mesh Select COL0`
  only on a mesh that has `COL0` (a link to a missing attribute reads 0 and the mesh vanishes).
* Every mesh of the master casts no shadow.
"""

import math

from ...core import naming
from .. import row_engine
from ...shading import values
from . import center_mask

MASTER = "M_VertexAnimation_Fog_MP"
RULE_VAT, RULE_RIM, RULE_CEIL = "vafog_vat", "rim_before_particle", "rim_emissive_ceil"
RULE_CCM, RULE_REPORTS = center_mask.RULE_CCM, "vafog_reports"
WPO_SWITCH, LOCAL_SPACE = "Use WPO", "UseLocalSpace"
MORPH_KEY, MORPH_DEFAULT = "MorphTexture", "T_DefaultColorBlack_Linear_D"
VAT_GROUP, SCALE_GROUP = "GN_ES_VAT", "GN_ES_ParticleScale"
VAT_KEYS = {"VertexAnim_Frame": "VertexAnim_Frame", "VertexAnim_TimeDebug": "VertexAnim_TimeDebug",
            "VertexAnim_Strength": "VertexAnim_Strength"}
CCM_GROUP, CCM_NODE, CCM_INSTALLER = center_mask.CCM_GROUP, center_mask.CCM_NODE, center_mask.CCM_INSTALLER
CCM_SWITCH = center_mask.CCM_SWITCH
CCM_INPUTS = center_mask.CCM_INPUTS
MESH_SELECT_GROUP, MESH_SELECT_COL0, CCM_OUT = "NG_ES_MeshSelect", "Mesh Select COL0", "GlobalOpacity Out"
OPACITY, RIM_NODE, RIM_COLOUR = "GlobalOpacity", "Rim x Particle", "Rim_Color"
BASE_NOISE = "Base_NoiseStrength"
RIM_EMISSIVE, RIM_ALPHA, TO_MASK = "Rim_EffectAsEmissiveColor", "Rim_EffectAsAlpha", "Opacity_bVertexAlphaToMask"
PARTICLE_GROUP, PARTICLE_COLOUR = "NG_ES_ParticleInputs", "ParticleColor"
VERTEX_ALPHA, VERTEX_COLOUR = "Vertex Alpha", "COL0"
VERTEX_ALPHA_PROPERTY = "ww_vafog_vertex_alpha"
# The statics this master answers for without a group input: the vertex stage (`mesh_wpo`), the circle mask
# (`center_circle_mask`), `UseBase` on (the group always draws the Base; off is reported) and the mobile quality
# switches, which change nothing on PC (DECODE_NOTES 2).
HONOURED_STATICS = (WPO_SWITCH, LOCAL_SPACE, CCM_SWITCH, "UseBase", "UseNoiseInMobile", "UseSecondInMobile",
                    "UseCenterPowerInMobile")
# Reported: the engine time fold, and statics not supported for this master.
EFFECT_TIME = ("EffectTime", "UseSpecificTime", "EffectTimeScale")
UNDECODED_STATICS = ("UseDissolve", "UseAllUV", "UseClampY", "UseDitherMask", "UseNoiseMask", "UseFade",
                     "UseSceneColorTint", "UseBatchVAT", "UseWrappingUV", "UseSpriteEdgeMask",
                     "Use3ChannelWpoTexture")


def handles(master):
    return master == MASTER


def honoured(master):
    return HONOURED_STATICS if handles(master) else ()


def statics(info):
    return {k: bool(v) for k, v in (getattr(info.json, "switches", {}) or {}).items()}


def is_vat(info, view=None):
    """`vafog_vat`: `Use WPO` off and a `MorphTexture` that is not the master's black default."""
    from .. import effect_materials, effect_sources
    if not row_engine.has_rule(info.master, RULE_VAT) or statics(info).get(WPO_SWITCH):
        return False
    view = view or effect_materials.merged(info.json)
    written = view.textures.get(MORPH_KEY)
    if not written:
        return False
    return effect_sources.leaf(effect_sources.norm(written)).split(".")[0] != MORPH_DEFAULT


# ---------------------------------------------------------------------- the fill (row_engine.after_fill)

def after_fill(ctx, material, node, master, view, material_json, where):
    """`rim_emissive_ceil`, `Base_NoiseStrength` 0 with the noise compiled out, and `vafog_reports` on one filled copy
    (before the row's `force`)."""
    if not handles(master):
        return
    if row_engine.has_rule(master, RULE_CEIL):
        socket = node.inputs.get(RIM_EMISSIVE)
        if socket is not None and not socket.is_linked:
            wanted = float(math.ceil(float(socket.default_value)))
            if wanted != float(socket.default_value):
                values.write(socket, wanted)
                row_engine.code(ctx, "note", RULE_CEIL, "%s: %s ceil -> %s (the constant buffer holds the ceil)"
                                % (where, RIM_EMISSIVE, wanted))
    noise = node.inputs.get("UseNoise")
    strength = node.inputs.get(BASE_NOISE)
    if noise is not None and not noise.default_value and strength is not None and not strength.is_linked             and float(strength.default_value) != 0.0:
        values.write(strength, 0.0)                         # Noise compiled out: no Base noise
    if row_engine.has_rule(master, RULE_REPORTS):
        reports(ctx, node, view, material_json, where)


def reports(ctx, node, view, material_json, where):
    """The row's reports: the time fold, the screen-UV noise, the rim alpha, the second UV offset, other statics."""
    switches = {k: bool(v) for k, v in (getattr(material_json, "switches", {}) or {}).items()}
    set_time = [k for k in EFFECT_TIME if k in view.scalars and k in getattr(material_json, "scalars", {})]
    if set_time:
        row_engine.code(ctx, "warn", "effect_time_not_modelled", "%s: the chain sets %s; the 3600 s MF_EffectTime fold "
                        "is not modelled (the parameters sit at the master defaults in the reference MIs)"
                        % (where, ", ".join(set_time)))
    if float(view.scalars.get("WPOMask_NoiseStrength") or 0.0) and (
            float(view.scalars.get("Noise_bScreenUV") or 0.0) or tuple(view.colors.get("Noise_bScreenUV") or ())):
        row_engine.code(ctx, "warn", "wpo_noise_screen_uv_not_built", "%s: the WPO-mask noise with Noise_bScreenUV; the "
                        "vertex screen-UV option is not built" % where)
    if math.ceil(float(view.scalars.get(RIM_ALPHA) or 0.0)) != 0:
        row_engine.code(ctx, "warn", "rim_alpha_not_built", "%s: %s %s; the rim as alpha is not built (the rim "
                        "colour only)" % (where, RIM_ALPHA, view.scalars.get(RIM_ALPHA)))
    offset = view.colors.get("Second_UV_Offset") or ()
    if any(abs(float(v)) > 1e-9 for v in tuple(offset)[:3]):
        row_engine.code(ctx, "warn", "second_uv_offset_not_built", "%s: Second_UV_Offset %s has no socket; not "
                        "applied" % (where, tuple(round(float(v), 5) for v in tuple(offset)[:3])))
    undecoded = sorted(k for k in UNDECODED_STATICS if switches.get(k))
    if switches.get("UseBase") is False:
        undecoded.append("UseBase off")
    if undecoded:
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: the chain sets %s, not supported for %s; built "
                        "without it" % (where, ", ".join(undecoded), MASTER))


# ---------------------------------------------------------------------- the copy (AFTER_COPY, material_for)

def after_copy(ctx, material, info, where):
    """The centre circle mask node and the vertex-alpha mark, on a new copy (after its particle links)."""
    if not handles(info.master):
        return
    from .. import effect_materials
    view = effect_materials.merged(info.json)
    node = effect_materials.group_node(material)
    if node is None:
        return
    if row_engine.has_rule(info.master, RULE_CCM) and statics(info).get(CCM_SWITCH):
        center_circle_mask(ctx, material, node, view, where)
    if float(view.scalars.get(TO_MASK) or 0.0) > 0.5:
        material[VERTEX_ALPHA_PROPERTY] = True


def center_circle_mask(ctx, material, node, view, where):
    """`NG_ES_CenterCircleMask` between `NG_ES_MeshSelect` and `Group > GlobalOpacity` (Nodes 3.4): `center_mask`'s."""
    return center_mask.center_circle_mask(ctx, material, node, view, where)


def finish(ctx, material, info):
    """`rim_before_particle`, after the particle values are written (material_for's tail): the rim colour times the
    particle colour into `Group > Rim_Color` (Nodes 3.3)."""
    if not handles(info.master) or not row_engine.has_rule(info.master, RULE_RIM):
        return
    from .. import effect_materials
    node = effect_materials.group_node(material)
    if node is None or "UseRim" not in node.inputs or not node.inputs["UseRim"].default_value \
            or RIM_COLOUR not in node.inputs or node.inputs[RIM_COLOUR].is_linked:
        return
    where = material.name
    rim = tuple(float(c) for c in tuple(node.inputs[RIM_COLOUR].default_value)[:3])
    colour = node.inputs.get(PARTICLE_COLOUR)
    source = values.group_node(material, PARTICLE_GROUP)
    if colour is not None and colour.is_linked and source is not None and PARTICLE_COLOUR in source.outputs:
        math_node = material.node_tree.nodes.new("ShaderNodeVectorMath")
        math_node.operation = "MULTIPLY"
        math_node.name = math_node.label = RIM_NODE
        math_node.parent = node.parent
        x, y = node.location
        math_node.location = (x - 300.0, y - 400.0)
        math_node.inputs[0].default_value = rim
        material.node_tree.links.new(source.outputs[PARTICLE_COLOUR], math_node.inputs[1])
        material.node_tree.links.new(math_node.outputs["Vector"], node.inputs[RIM_COLOUR])
        row_engine.code(ctx, "note", RULE_RIM, "%s: Rim_Color %s x the particle colour (%s) into the group "
                        "(the game lerps the rim before the particle colour)" % (
                            where, tuple(round(c, 4) for c in rim), source.name))
        return
    factor = tuple(float(c) for c in tuple(colour.default_value)[:3]) if colour is not None else (1.0, 1.0, 1.0)
    folded = tuple(r * f for r, f in zip(rim, factor)) + (1.0,)
    values.write(node.inputs[RIM_COLOUR], folded)
    row_engine.code(ctx, "note", RULE_RIM, "%s: Rim_Color %s x the particle colour %s folded into the socket (no "
                    "particle links on this copy; a keyed particle colour is not followed)" % (
                        where, tuple(round(c, 4) for c in rim), tuple(round(c, 4) for c in factor)))


def check_mesh(ctx, obj, material):
    """The vertex alpha (`Opacity_bVertexAlphaToMask` 1): the template's `Mesh Select COL0` Alpha into `Vertex Alpha`
    on a mesh that has `COL0`; without it the socket stays 1 (a link to a missing attribute reads 0)."""
    if material is None or not material.get(VERTEX_ALPHA_PROPERTY) or obj is None or obj.type != "MESH":
        return
    from .. import effect_materials
    node = effect_materials.group_node(material)
    socket = node.inputs.get(VERTEX_ALPHA) if node is not None else None
    if socket is None:
        return
    if VERTEX_COLOUR not in obj.data.attributes:
        row_engine.code(ctx, "warn", "vertex_alpha_missing", "%s: no %s on the mesh, so %s keeps vertex alpha 1 "
                        "(unlinked)" % (obj.name, VERTEX_COLOUR, material.name))
        return
    attribute = next((n for n in material.node_tree.nodes if naming.same(n.name, MESH_SELECT_COL0)), None)
    if attribute is None:
        row_engine.code(ctx, "warn", "vertex_alpha_missing", "%s: the template has no %s node, so Vertex Alpha stays "
                        "unlinked" % (material.name, MESH_SELECT_COL0))
        return
    if not socket.is_linked:
        material.node_tree.links.new(attribute.outputs["Alpha"], socket)
        row_engine.code(ctx, "note", RULE_REPORTS, "%s: %s Alpha -> Vertex Alpha (the mesh has %s)"
                        % (material.name, MESH_SELECT_COL0, VERTEX_COLOUR))


# ---------------------------------------------------------------------- the vertex stages

def info_of(ctx, mesh):
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    return next((i for i in ctx.placer.materials.values()
                 if i is not None and i.name in names and handles(i.master)), None)


def apply(ctx, mesh, step, where):
    """APPLY_BUILT: shadow off; a true VAT gets `GN_ES_VAT` then `GN_ES_ParticleScale` (`vafog_vat`). The WPO of the
    reference permutation is `mesh_wpo.apply`'s (`vertex_stage`, last in the stack). Returns the modifiers added."""
    from . import flash_diamond, vat_tools
    from .. import effect_materials
    info = info_of(ctx, mesh)
    if info is None:
        return []
    mesh.visible_shadow = False
    view = effect_materials.merged(info.json)
    if not is_vat(info, view):
        return []
    exr, name = flash_diamond.vat_texture(ctx, info, MORPH_KEY)
    if exr is None:
        row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s.exr is missing (the VAT is signed; the .hdr "
                        "loses the negative offsets); no VAT or particle scale stage, the mesh at rest" % (where, name))
        return []
    settings = dict(vat_tools.VAT_SETTINGS, MorphTexture=vat_tools._image(exr))
    missing = []
    for key, socket_name in VAT_KEYS.items():
        if key in view.scalars:
            settings[socket_name] = float(view.scalars[key])
        elif socket_name == "VertexAnim_Frame":
            missing.append(key)
    if missing:
        row_engine.code(ctx, "warn", "vat_frame_missing", "%s: %s sets no frame count, so %s's default stands (the "
                        "texture's height holds more rows than frames)" % (where, info.name, VAT_GROUP))
    made = [m for m in (vat_tools._add(ctx, mesh, VAT_GROUP, settings, where),
                        vat_tools._add(ctx, mesh, SCALE_GROUP, {}, where)) if m is not None]
    row_engine.code(ctx, "note", RULE_VAT, "%s: %s on %s, VertexAnim_Frame %s (the MI's), UseMorphTargetRows on, then "
                    "%s (the particle scale after the offset); unverified (from the game files, no game frame)" % (
                        where, VAT_GROUP, exr.name, settings.get("VertexAnim_Frame"), SCALE_GROUP))
    return made


def scale_after_wpo(ctx, obj, where):
    """The reference permutation's WPO under a curve table: the table group would scale the vertices before the offset
    (the game scales the offset with the particle, e.g. x 1.5 on Z). `GN_ES_ParticleScale` after the
    WPO group makes `curve_tables.finish` put the table's scale mode on `Attribute`. Returns the modifier or None."""
    from .. import curve_tables
    from . import refraction_mp
    if curve_tables.table_modifier(obj) is None:
        return None
    group = refraction_mp.groups_named(ctx, (SCALE_GROUP,)).get(SCALE_GROUP)
    if group is None:
        row_engine.code(ctx, "warn", "vat_group_missing", "%s: %s is not in the compendium, so the table scales the "
                        "vertices before the WPO" % (where, SCALE_GROUP))
        return None
    modifier = obj.modifiers.new(SCALE_GROUP, "NODES")
    modifier.node_group = group
    row_engine.code(ctx, "note", "wpo_scale_after", "%s: %s after the WPO (the particle scale reaches the vertex after "
                    "the offset)" % (where, SCALE_GROUP))
    return modifier

