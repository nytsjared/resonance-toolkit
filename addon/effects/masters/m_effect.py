"""`M_Effect`, the legacy `Mat\\` effect master (`UseMainTex` permutation only), and its curve sets.

Seen on Changli's and BaiLian's effects. An unsupported MI is drawn with the placeholder; the curve sets share one
Curve Set menu; the known emitters ship as data; where no curve set exists the transforms file's values stand. The row
`M_Effect` of `data/master_map.json` carries the value set (`force`) and `images` (`MainTex` on `Image Base`); the
material fill (`effect_materials.fill`) sets `Additive` from the resolved blend. The rules here:

* `refuse` (`m_effect_unsupported`) -- an MI whose chain turns on a static other than `UseMainTex` (or leaves it off),
  or moves `FlowIntensity`, `NiagaraShiftColorParam`, the `MainTex` tiling or offset off their identities, is drawn
  with the placeholder. Scalars of a compiled-out term (dissolution, `Mask_Rotation`) are inert and ignored.
* `after_fill` (`m_effect_main_fold`) -- `Base_ColorTint` = (`MainColor`.rgb x `Brightness` x `Brightness_R/G/B`, 1),
  `Base_Alpha_Multiply` = `MainColor`.a, the leaf's values else the master's (1, 1, 1, 1) / 1; a Masked or other blend
  is reported and built translucent; culling off (NoCull).
* `link_colour` -- only when a curve group writes the attributes: a curve-set mesh's copy gets `NG_ES_ParticleInputs`
  `ParticleColor` (+ A) linked, nothing else (the spawner links its own two).
* `geometry_facing` / `apply` -- an entry of `data/niagara_curve_groups.json` with `facing` turns its mesh by
  `GN_ES_MeshFacing` after `GN_Niagara` (no `_Facing` empty, object rotation the system's); no shadow on an `M_Effect`
  mesh. `M_Distortion` entries (Linren's and Taohua's discs, CameraPlane) take the same path.
* `sprite_source` -- an `M_Effect` sprite with no spawner keeps the transforms file's values (`curve_group_missing`).
"""

from ...core import naming
from .. import row_engine
from ...shading import values

MASTER = "M_Effect"
RULE_FOLD, RULE_UNSUPPORTED, RULE_LINKS = "m_effect_main_fold", "m_effect_unsupported", "m_effect_particle_links"
MAIN_SWITCH = "UseMainTex"
# A scalar away from its identity is a term the rebuilt permutation does not compile in (or an unverified mapping).
IDENTITY_SCALARS = {"FlowIntensity": 0.0, "NiagaraShiftColorParam": 0.0, "Main_U_Tiling": 1.0, "Main_V_Tiling": 1.0,
                    "Main_U_Offset": 0.0, "Main_V_Offset": 0.0}
MAIN_COLOR, BRIGHTNESS, CHANNELS = "MainColor", "Brightness", ("Brightness_R", "Brightness_G", "Brightness_B")
TINT, ALPHA_MULTIPLY = "Base_ColorTint", "Base_Alpha_Multiply"
BLEND_TRANSLUCENT, BLEND_ADDITIVE = "BLEND_Translucent", "BLEND_Additive"
PARTICLE_GROUP = "NG_ES_ParticleInputs"
COLOUR_LINKS = (("ParticleColor", "ParticleColor"), ("ParticleColor A", "ParticleColor A"))
FACING_GROUP = "GN_ES_MeshFacing"
FACING_MASTERS = (MASTER, "M_Distortion")           # the masters of the curve-set entries with a `facing`


def handles(master):
    return row_engine.has_rule(master, RULE_FOLD)


# ---------------------------------------------------------------------- the rebuilt permutation

def unsupported(info):
    """Why this MI is not the rebuilt `UseMainTex` permutation, or None."""
    material_json = getattr(info, "json", None)
    switches = dict(getattr(material_json, "switches", {}) or {})
    scalars = dict(getattr(material_json, "scalars", {}) or {})
    reasons = []
    if not switches.get(MAIN_SWITCH):
        reasons.append("%s %s" % (MAIN_SWITCH, "off" if MAIN_SWITCH in switches else "unset"))
    on = sorted(k for k, v in switches.items() if v and k != MAIN_SWITCH)
    if on:
        reasons.append("static %s on" % ", ".join(on))
    for name, identity in IDENTITY_SCALARS.items():
        if name in scalars and abs(float(scalars[name]) - identity) > 1e-9:
            reasons.append("%s %s" % (name, round(float(scalars[name]), 6)))
    return "; ".join(reasons) or None


def refuse(ctx, plan, mis):
    """An `M_Effect` MI outside the rebuilt permutation: drawn with the placeholder, reported."""
    for mi in mis:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is None or not handles(info.master):
            continue
        why = unsupported(info)
        if why is None:
            continue
        from .. import placeholder
        placeholder.mark(plan, "%s is a permutation of %s that is not supported (%s)" % (info.name, info.master, why))
        row_engine.code(ctx, "warn", RULE_UNSUPPORTED, "%s: %s; only UseMainTex is supported (Mask, Flow, Rim go with "
                        "M_Distortion); drawn with the placeholder" % (info.name, why))
        return True
    return False


# ---------------------------------------------------------------------- the fill

def fold(view):
    """(Base_ColorTint, Base_Alpha_Multiply) from the leaf's MainColor and Brightness values, the master's identities
    where the chain leaves them unset."""
    colour = tuple(float(c) for c in tuple(view.colors.get(MAIN_COLOR) or (1.0, 1.0, 1.0, 1.0))[:4])
    colour = colour + (1.0,) * (4 - len(colour))
    brightness = float(view.scalars.get(BRIGHTNESS, 1.0))
    channels = [float(view.scalars.get(name, 1.0)) for name in CHANNELS]
    tint = tuple(colour[i] * brightness * channels[i] for i in range(3)) + (1.0,)
    return tint, colour[3]


def after_fill(ctx, material, node, master, view, material_json, where):
    """The MainColor fold, the unsupported blends and the culling, before the row's `force`."""
    if not handles(master):
        return
    tint, alpha = fold(view)
    for name, value in ((TINT, tint), (ALPHA_MULTIPLY, alpha)):
        if name in node.inputs and not node.inputs[name].is_linked:
            values.set_socket(node.inputs[name], value)
        else:
            row_engine.code(ctx, "warn", RULE_FOLD, "%s: no free input %s for the MainColor fold" % (where, name))
    from ...core import json_read
    blend = json_read.base_property(material_json, "BlendMode") or BLEND_TRANSLUCENT
    if blend not in (BLEND_TRANSLUCENT, BLEND_ADDITIVE):
        row_engine.code(ctx, "warn", "m_effect_blend_unsupported", "%s: %s is not supported; built translucent" % (where, blend))
        if row_engine.USE_ALPHA_TEST in node.inputs and not node.inputs[row_engine.USE_ALPHA_TEST].is_linked:
            values.set_socket(node.inputs[row_engine.USE_ALPHA_TEST], False)
        material.surface_render_method = "BLENDED"
    material.use_backface_culling = False           # TwoSided, NoCull


# ---------------------------------------------------------------------- particle colour links

def link_colour(ctx, material, where):
    """`NG_ES_ParticleInputs` `ParticleColor` (+ A) into the master group, nothing else. Returns the links made."""
    from .. import effect_materials
    group, source = effect_materials.group_node(material), values.group_node(material, PARTICLE_GROUP)
    if group is None or source is None:
        row_engine.code(ctx, "warn", RULE_LINKS, "%s: no %s / master group node, so the particle colour is not read"
                        % (where, PARTICLE_GROUP))
        return 0
    made = 0
    for output, socket_name in COLOUR_LINKS:
        out, into = source.outputs.get(output), group.inputs.get(socket_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", RULE_LINKS, "%s: %s.%s -> %s is missing" % (where, PARTICLE_GROUP, output,
                                                                                    socket_name))
            continue
        material.node_tree.links.new(out, into)
        made += 1
    return made


# ---------------------------------------------------------------------- mesh facing and the shadow

def facing_entry(ctx, step):
    from . import base_ref
    entry, _emitter = base_ref.lookup(ctx, step)
    return entry if entry is not None and entry.get("facing") and entry.get("master") in FACING_MASTERS else None


def facing_group(ctx):
    from . import refraction_mp
    return refraction_mp.groups_named(ctx, (FACING_GROUP,)).get(FACING_GROUP)


def geometry_facing(ctx, step):
    """The placer's hook: an entry with `facing` turns the mesh by `GN_ES_MeshFacing` (no `_Facing` empty, no rotation)."""
    if facing_entry(ctx, step) is None:
        return False
    if facing_group(ctx) is None:
        row_engine.code(ctx, "warn", "group_missing", "%s is not in the compendium, so %s faces the camera by the _Facing "
                        "empty" % (FACING_GROUP, step["item"]["mesh"]))
        return False
    return True


def masters_of(mesh):
    return {s.material.get("ww_master") for s in mesh.material_slots if s.material is not None}


def apply(ctx, mesh, step, where):
    """No shadow on an `M_Effect` mesh; `GN_ES_MeshFacing` with the entry's `facing`, after `GN_Niagara`, last, on a
    mesh that wears the entry's master (the `M_Distortion` discs too)."""
    masters = masters_of(mesh)
    if any(handles(m) for m in masters):
        mesh.visible_shadow = False
    entry = facing_entry(ctx, step)
    if entry is None or entry["master"] not in masters or not geometry_facing(ctx, step):
        return None
    from ...core import modifiers
    from . import sky_effect
    group = facing_group(ctx)
    modifier = mesh.modifiers.new(FACING_GROUP, "NODES")
    modifier.node_group = group
    ids = modifiers.input_identifiers(group)
    missing = []
    for key, value in entry["facing"].items():
        if key not in ids or not modifiers.set_input(modifier, ids[key], tuple(value) if isinstance(value, list) else value):
            missing.append(key)
    if missing:
        row_engine.code(ctx, "warn", "group_input_missing", "%s: %s has no %s" % (where, FACING_GROUP, ", ".join(missing)))
    sky_effect.keep_last(mesh)
    row_engine.code(ctx, "note", "mesh_facing", "%s: %s after the curve group (%s), Mesh Orientation %s / %s" % (
        where, FACING_GROUP, entry.get("curve_set") or entry.get("group"), entry["facing"].get("Mesh Orientation XYZ"),
        entry["facing"].get("Mesh Orientation W")))
    return modifier


# ---------------------------------------------------------------------- sprites

def sprite_source(ctx, steps, system):
    """An `M_Effect` sprite renderer with no spawner (no curve table) keeps the transforms file's values: reported."""
    from .. import placeholder, effect_sources
    step = next((s for s in steps if s["particle"] is not None), None)
    if step is None or step.get("spawner") or not step["particle"].get("placed") or step["particle"].get(placeholder.KEY):
        return
    info = ctx.placer.materials.get(step["particle"].get("material"))
    if info is None or not handles(info.master):
        return
    row_engine.code(ctx, "warn", "curve_group_missing", "%s / %s renderer %s (%s): no curve table for this emitter; its "
                    "colour and size are the transforms file's" % (
                        effect_sources.leaf(system or ""), step["particle"].get("emitter"), step["item"].get("export"),
                        naming.strip_suffix(info.name)))
