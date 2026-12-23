"""`M_SimpleEffect_Base_Ref` (Lupa's ground ring `Mod_Circle_30002`) and the Niagara curve groups.

The master's parameters are space-named (`Noise UV`, `Smooth`, `Dissolve Tex`, statics `Use Mask Tex`,
`Mask Clamp`, masks `Diss Channel`): the row's `base_ref` block (`params`, `switches`, `masks`, `textures`) maps
them onto `NG_ES_Master` before the by-name fill, for every MI of the master.

* Values: `params` (a vector's xyz into the socket, its w into `<socket> A`), `switches`, `Mask Clamp` ->
  `Mask_bClamp` 1 / 0, the static masks -> `Dissolve_ChannelSwitch` / `Base_AlphaSwitch` (+ A), `Use R To Emissive`
  false -> E = Base.R (`Base_EmissiveSwitch` (1, 0, 0) / A 0, `Base_bUseChannelAsEmissive` 1); the Second is
  compiled out (its texture not loaded). The row's `force` and `reset_unset` do the rest. A `params` index that is a
  list composes a vector (`M_SpLineOffset_Base`'s `Base_UV` = (1, 1, `Base Speed`.R): numbers constant, letters the
  parameter's channels); the block's `reports` list names report codes by a static's or a scalar's value.
  `pass_names` true (`M_SimpleEffect_Base`, whose names are already `NG_ES_Master`'s): the chain's own names pass
  through as well (the renamed ones included), less those the map read; no `unverified` note.
* Reports (one line each, with the MI): `ref_unverified` (`Ref` set != 1), `ref_default_unknown` (unset),
  `mask_clamp_form_deferred` (Mask + Noise + `Mask Noise Strength` != 0), `base_ref_not_covered` (`Use R To
  Emissive` true or unset, `Use Second Tex` true), `use_base_unset`, `unverified` (a parameter the map does not
  cover).
* Curve groups (`data/niagara_curve_groups.json`): a renderer of a listed system and emitter (the Baozha
  `Kuosan02003`) gets the group as its last modifier, enabled -- `Normalized Age` the Effects panel age, keyed 0 -> 1
  over the lifetime with Animate effect materials, `Lifetime` the file's (`lifetime_unverified`), `Alpha Factor`
  the group's -- object scale 1 (the group scales the vertices), and a copy of the material with the ten
  `NG_ES_ParticleInputs` links. Only after the axes check (`mesh_axes_mismatch`). Any other renderer of the
  master: `curve_group_missing`, no links (they would read missing attributes: black and opaque). No group is
  generated at import.
"""

import functools
from pathlib import Path
from types import SimpleNamespace

from ...core import json_read
from .. import effect_sources, row_engine

RULE = "base_ref"
TABLE = Path(__file__).resolve().parents[2] / "data" / "niagara_curve_groups.json"
REF, MASK_TEX, NOISE, MASK_NOISE = "Ref", "Use Mask Tex", "Use Noise", "Mask Noise Strength"
R_TO_E, SECOND, USE_BASE = "Use R To Emissive", "Use Second Tex", "Use Base"
E_SWITCH, E_FROM_CHANNEL = "Base_EmissiveSwitch", "Base_bUseChannelAsEmissive"
CURVES_PROPERTY = "ww_curve_group"
# The node and link counts the template must have: 19 nodes + 3 frames, 23 links.
TEMPLATE_NODES, TEMPLATE_LINKS = 22, 23
BOUNDS_TOLERANCE = 1e-3                 # m, on the imported mesh's local bounds


def spec(master):
    return row_engine.row_of(master).get(RULE) or {}


def handles(master):
    return row_engine.has_rule(master, RULE)


def translate(ctx, view, material_json, master, where):
    """The chain's view with this master's names mapped onto `NG_ES_Master`'s, plus the reports."""
    if not handles(master):
        return view
    row = spec(master)
    scalars, colors, switches, textures = {}, {}, {}, {}
    used = set()
    for socket, (param, index) in (row.get("params") or {}).items():
        if index is None and param in view.scalars:
            scalars[socket] = float(view.scalars[param])
        elif index == "xyz" and param in view.colors:
            colors[socket] = tuple(float(c) for c in tuple(view.colors[param])[:4])
        elif isinstance(index, int) and param in view.colors:
            scalars[socket] = float(tuple(view.colors[param])[index])
        elif isinstance(index, list) and param in view.colors:
            # A composed vector: a number is a constant, a letter (r, g, b, a) the parameter's channel.
            colour = tuple(float(c) for c in tuple(view.colors[param])[:4]) + (0.0,) * 4
            composed = [colour["rgba".index(c)] if isinstance(c, str) else float(c) for c in index]
            colors[socket] = tuple(composed + [0.0] * (4 - len(composed)))
        else:
            continue
        used.add(param)
    for param, socket in (row.get("switches") or {}).items():
        if param in view.switches:
            switches[socket] = bool(view.switches[param])
            used.add(param)
    for param, socket in (row.get("switch_scalars") or {}).items():
        if param in view.switches:
            scalars[socket] = 1.0 if view.switches[param] else 0.0
            used.add(param)
    masks = getattr(material_json, "masks", {}) or {}
    for param, socket in (row.get("masks") or {}).items():
        if param in masks:
            colors[socket] = tuple(float(c) for c in tuple(masks[param])[:4])
            used.add(param)
    for param, key in (row.get("textures") or {}).items():
        if param in view.textures:
            textures[key] = view.textures[param]
            used.add(param)
    name = getattr(material_json, "name", None) or where
    if row.get("emissive") == "force":
        # The row's `force` sets the emissive path (a master that reads Base alpha only).
        used.add(R_TO_E)
    elif R_TO_E not in view.switches and row.get("unset_r_to_e") == "false":
        # ClampY rows: unset is read as false (E = Base.R): the reference MI leaves it unset and emits from R.
        view.switches[R_TO_E] = False
        row_engine.code(ctx, "note", "r_to_e_unset", "%s: %s unset, read as false (E = Base.R) as the reference "
                        "MI; the game's output does not tell the two apart" % (name, R_TO_E))
    if view.switches.get(R_TO_E) is False:
        colors[E_SWITCH] = (1.0, 0.0, 0.0, 0.0)
        scalars[E_FROM_CHANNEL] = 1.0
        used.add(R_TO_E)
    elif row.get("emissive") != "force":
        row_engine.code(ctx, "warn", "base_ref_not_covered", "%s: %s %s -- only E = Base.R is verified against the game; "
                        "the group's emissive switch is kept" % (name, R_TO_E, "true" if view.switches.get(R_TO_E)
                                                                 else "unset"))
        used.add(R_TO_E)
    reports(ctx, view, name, row)
    if row.get("pass_names"):
        # A master named as NG_ES_Master's inputs (M_SimpleEffect_Base): the view's own names pass, but those the
        # map read, and the map's values lie on top.
        mapped = set(scalars) | set(colors) | set(switches) | set(textures)
        return SimpleNamespace(**{part: dict({k: v for k, v in getattr(view, part).items()
                                              if k not in used or k in mapped}, **own)
                                  for part, own in (("scalars", scalars), ("colors", colors),
                                                    ("switches", switches), ("textures", textures))})
    used |= {REF, USE_BASE} | set(row.get("geometry") or ())      # `geometry`: read by a geometry stage
    left = sorted(k for k in list(view.scalars) + list(view.colors) + list(view.switches) + list(view.textures)
                  if k not in used and k not in effect_sources.renames().values())
    if left:
        row_engine.code(ctx, "note", "unverified", "%s: %s not mapped by the %s map (dead in this permutation or "
                        "not supported)" % (name, ", ".join(left), RULE))
    return SimpleNamespace(scalars=scalars, colors=colors, switches=switches, textures=textures)


def reports(ctx, view, name, row=None):
    ref = view.scalars.get(REF)
    if not (row or {}).get("ref_reports", True):
        pass                        # ClampY rows: no Ref / Use Base in their MIs
    elif ref is None:
        row_engine.code(ctx, "warn", "ref_default_unknown", "%s: Ref unset -- the master's default is not in the "
                        "export" % name)
    elif abs(float(ref) - 1.0) > 1e-9:
        row_engine.code(ctx, "warn", "ref_unverified", "%s: Ref %s -- the game's pixel shader does not read it; its role "
                        "is unverified" % (name, round(float(ref), 6)))
    if view.switches.get(MASK_TEX) and view.switches.get(NOISE) and float(view.scalars.get(MASK_NOISE, 0.0) or 0.0):
        row_engine.code(ctx, "warn", "mask_clamp_form_deferred", "%s: Mask Noise Strength %s with the mask and the "
                        "noise on -- the graph adds it before the clamp, the game after" % (
                            name, round(float(view.scalars[MASK_NOISE]), 6)))
    if view.switches.get(SECOND):
        row_engine.code(ctx, "warn", "base_ref_not_covered", "%s: Use Second Tex on -- the Second block is not in "
                        "the rebuilt permutation; forced off" % name)
    if USE_BASE not in view.switches and (row or {}).get("ref_reports", True):
        row_engine.code(ctx, "note", "use_base_unset", "%s: Use Base unset -- the Base is sampled as on" % name)
    for entry in (row or {}).get("reports") or ():
        value = row_report_value(entry, view)
        if value is not None:
            row_engine.code(ctx, entry.get("kind", "warn"), entry["code"], "%s: %s %s -- %s" % (
                name, entry.get("switch") or entry.get("scalar"), value, entry.get("text", "")))


def row_report_value(entry, view):
    """A row's `reports` entry {code, text, kind, switch + is | scalar + not}: the MI's value when the entry applies
    (the switch set to `is`; the scalar set and not `not`), else None. An unset parameter never reports."""
    if entry.get("switch") is not None:
        found = view.switches.get(entry["switch"])
        return None if found is None or bool(found) != bool(entry.get("is", True)) else bool(found)
    found = view.scalars.get(entry.get("scalar"))
    if found is None or abs(float(found) - float(entry.get("not", 0.0))) <= 1e-9:
        return None
    return round(float(found), 6)


# ---------------------------------------------------------------------- curve groups

@functools.lru_cache(maxsize=1)
def table():
    return json_read.load(TABLE) or {}


def masters_of(ctx, item, root):
    from .. import effect_sources
    return {getattr(ctx.placer.materials.get(mi), "master", None)
            for mi in (item["materials"] or [m for _s, m in effect_sources.mesh_slots(root, item["mesh"])]) if mi}


def wants_curves(master):
    """A master whose renderers read the ww_* attributes of a curve group: Base_Ref, VertexAnimation, FlashDiamond,
    PBRShadingEffect01, M_Effect, M_Distortion."""
    from .. import masters as hooks
    return ((handles(master) and spec(master).get("curve_groups", True))
            or hooks.any_handles(hooks.CURVE_GROUPS, master))


def lookup(ctx, step):
    """(table entry or None, emitter name) for a planned renderer -- no reports."""
    from .. import effect_sources, niagara_values
    root = effect_sources.root_of(ctx)
    system = step.get("system")
    if not system or step["item"].get("export") is None:
        return None, None
    transforms, _note = niagara_values.load_transforms(root, system)
    emitter, _record = niagara_values.renderer_record(transforms, step["item"]["export"]) if transforms else (None, None)
    emitter_name = (emitter or {}).get("name")
    found = next((g for g in table().get("groups") or []
                  if effect_sources.leaf(system) in g.get("systems", ()) and g.get("emitter") == emitter_name), None)
    return found, emitter_name


def spawn_offset(ctx, step):
    """The seconds between the system start and the particle's spawn (the table's, measured), else 0."""
    found, _emitter = lookup(ctx, step)
    return float((found or {}).get("spawn_offset") or 0.0) if (found or {}).get("scene_time") else 0.0


def entry_for(ctx, step, mesh, where, table=False):
    """The curve-group entry for this renderer, or None (reported `curve_group_missing` /
    `mesh_axes_mismatch` when one of its materials wants one, `wants_curves`; a PBR renderer without one is not
    reported here, nor a renderer with a curve `table`, which then reads its table)."""
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    item = step["item"]
    if not any(wants_curves(m) for m in masters_of(ctx, item, root)):
        return None
    system = step.get("system")
    found, emitter_name = lookup(ctx, step)
    if found is None:
        found = family_entry(ctx, step, mesh, emitter_name, where)          # the mesh family, reported
        if found is not None:
            return found
        if table:
            return None             # the renderer's curve table stands in
        from . import pbr_effect
        if any(pbr_effect.handles(m) for m in masters_of(ctx, item, root)):
            return None             # most PBR renderers have no curves (the rings); apply() reports where it matters
        from . import m_distortion
        stand = "its colour and scale are the transforms file's"             if any(m_distortion.handles(m) for m in masters_of(ctx, item, root))             else "no particle links (the placer's constants stand)"
        row_engine.code(ctx, "warn", "curve_group_missing", "%s: %s emitter %s has no curve group; %s"
                        % (where, effect_sources.leaf(system), emitter_name, stand))
        return None
    if not axes_match(mesh, found.get("mesh_bounds")):
        row_engine.code(ctx, "warn", "mesh_axes_mismatch", "%s: %s's local bounds are not the table's (%s); %s "
                        "is not applied" % (where, mesh.name, found.get("mesh_bounds"), found["group"]))
        return None
    if len(found.get("systems", ())) > 1:
        row_engine.code(ctx, "note", "system_unconfirmed", "%s: drawn by %s; the game's output does not tell %s apart"
                        % (where, effect_sources.leaf(system), " / ".join(found["systems"])))
    return found


def family_entry(ctx, step, mesh, emitter_name, where):
    """A FlashDiamond VAT mesh of another system: the verified entry of its mesh family's Curve Set, reported
    `curve_set_unverified_emitter` (the curves are verified per system and emitter only)."""
    from . import flash_diamond
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    if not any(flash_diamond.handles(m) for m in masters_of(ctx, step["item"], root)) or mesh is None:
        return None
    curve_set = flash_diamond.family_curve_set(effect_sources.leaf(step["item"]["mesh"]))
    verified = next((g for g in table().get("groups") or [] if g.get("curve_set") == curve_set), None)
    if verified is None:
        return None
    row_engine.code(ctx, "warn", "curve_set_unverified_emitter", "%s: %s / %s takes the %s Curve Set of its mesh family "
                    "(verified on %s / %s only)" % (where, effect_sources.leaf(step.get("system") or ""), emitter_name, curve_set,
                                                    verified["systems"][0], verified["emitter"]))
    return dict(verified, mesh_bounds=None)


def axes_match(mesh, bounds):
    """The imported mesh's vertex count and local bounds against the table's `mesh_bounds` (the mesh as imported)."""
    if mesh is None or mesh.type != "MESH" or not bounds:
        return False
    data = mesh.data
    if len(data.vertices) != bounds.get("vertices", len(data.vertices)):
        return False
    lows = [min(v.co[i] for v in data.vertices) for i in range(3)]
    highs = [max(v.co[i] for v in data.vertices) for i in range(3)]
    return all(abs(a - b) <= BOUNDS_TOLERANCE for a, b in zip(lows + highs, bounds["min"] + bounds["max"]))


def template_check(ctx, material, where):
    """Check the copy before the links: 19 nodes + 3 frames, 23 links. The template's unused `NG_ES_Ray` and
    `NG_ES_PolarUV` nodes and their UV links are not counted, nor `Noise x BaseUV` (a later addition),
    which splits one link in two: one node and one link more, nor the mesh-select nodes (`mesh_select.template_extra`)
    or a `Vertex Alpha COL0` node a row's vertex-alpha rule added before the check."""
    from . import decal, depth_mp, mesh_select, ray_s, sky_effect
    from ...shading import scene_colors
    tree = material.node_tree
    extra = [n for n in (ray_s.ray_node(material), decal.polar_node(material),
                         tree.nodes.get(depth_mp.VERTEX_ALPHA_NODE),
                         scene_colors.colors_node(material)) if n is not None]    # the scene's light node
    nodes = len(tree.nodes) - len(extra)
    links = len(tree.links) - sum(len(s.links) for n in extra for s in tuple(n.inputs) + tuple(n.outputs))
    if sky_effect.noise_node(material) is not None:
        nodes, links = nodes - 1, links - 1
    more_nodes, more_links = mesh_select.template_extra(material)
    nodes, links = nodes - more_nodes, links - more_links
    if (nodes, links) != (TEMPLATE_NODES, TEMPLATE_LINKS):
        row_engine.code(ctx, "warn", "template_mismatch", "%s: the copy has %d nodes / %d links, not the "
                        "recipe's %d / %d" % (where, nodes, links, TEMPLATE_NODES, TEMPLATE_LINKS))


def link_particles(ctx, material, where):
    """The ten NG_ES_ParticleInputs links (the `M_SimpleEffect_R` set), on a copy whose object has the curve group; an
    `M_Effect` copy the two colour links only; a `M_VertexAnimationTools_001` copy its family's (`vat_tools`); an
    `M_Distortion` copy one added node and those two links."""
    from . import m_distortion, m_effect, simpleeffect_r, vat_tools
    if m_distortion.handles(material.get("ww_master")):
        return m_distortion.link_colour(ctx, material, where)
    from . import foliage_vat
    if foliage_vat.handles(material.get("ww_master")):
        return foliage_vat.link_particles(ctx, material, where)
    template_check(ctx, material, where)
    if vat_tools.handles(material.get("ww_master")):
        return vat_tools.link_particles(ctx, material, where)
    if m_effect.handles(material.get("ww_master")):
        return m_effect.link_colour(ctx, material, where)
    return simpleeffect_r.link_inputs(ctx, material, where,
                                      row_engine.row_of(material.get("ww_master")).get("particle_links"))


def apply_group(ctx, mesh, entry, plan, keyed, where, step=None):
    """The curve group last on the mesh, its age and lifetime. Returns the modifier or None.
    Also the entry's `curve_set`; with `scene_time` and a notify's on frame (`step`), the scene-time age."""
    from .. import effect_keys
    from ...core import modifiers
    from . import refraction_mp
    found = refraction_mp.groups_named(ctx, (entry["group"], entry["helper"]))
    group = found.get(entry["group"])
    if group is None:
        row_engine.code(ctx, "warn", "curve_group_missing", "%s: %s is not in the compendium" % (where,
                                                                                               entry["group"]))
        return None
    modifier = mesh.modifiers.new(entry["group"], "NODES")
    modifier.node_group = group
    modifier.show_viewport = modifier.show_render = True
    names = {i.name: i.identifier for i in group.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    inputs = entry.get("inputs") or {}
    # An entry's own `lifetime` (a Curve Set whose curves run in seconds of their own: JzTrail02's 1.0) wins
    # over the file's; its `values` are further group inputs by name (XuliR2s' Particle Scale Base).
    lifetime = entry.get("lifetime") or (plan.get("lifetime") if plan else None)
    if lifetime and inputs.get("lifetime") in names:
        modifiers.set_input(modifier, names[inputs["lifetime"]], float(lifetime))
    for key, value in (entry.get("values") or {}).items():
        if key not in names or not modifiers.set_input(modifier, names[key], value):
            row_engine.code(ctx, "warn", "curve_group_input_missing", "%s: %s has no input %s" % (where, group.name, key))
    if entry.get("curve_set"):
        socket = names.get(inputs.get("curve_set", "Curve Set"))
        if socket is None or not modifiers.set_input(modifier, socket, entry["curve_set"]) \
                or modifiers.get_input(modifier, socket) != entry["curve_set"]:
            row_engine.code(ctx, "warn", "curve_set_missing", "%s: %s has no Curve Set item %s; the group's "
                            "default stands" % (where, group.name, entry["curve_set"]))
    spawn = (step or {}).get("spawn_frame")
    if entry.get("scene_time") and spawn is not None and names.get(inputs.get("scene_time")) \
            and names.get(inputs.get("spawn_time")):
        return scene_time_group(ctx, mesh, modifier, entry, names, inputs, spawn, lifetime, where, step)
    age_name = names.get(inputs.get("age"))
    choice = effect_keys.choice(ctx)
    age = 0.0 if choice == effect_keys.SPAWN else float(choice)
    animated = keyed is not None and effect_keys.animate(ctx) and age_name is not None
    if age_name is not None:
        modifiers.set_input(modifier, age_name, age)
        if animated:
            for value, frame in ((0.0, keyed(0.0)), (1.0, keyed(1.0))):
                modifiers.set_input(modifier, age_name, value)
                key_input(mesh, modifier, age_name, frame)
    mesh[CURVES_PROPERTY] = entry["group"]
    row_engine.code(ctx, "note", "curve_group", "%s: %s%s, Normalized Age %s, Lifetime %s s, Alpha Factor the "
                    "group's" % (where, entry["group"], curve_set_text(entry),
                                 "keyed 0 -> 1" if animated else round(age, 4), lifetime))
    entry_reports(ctx, entry, lifetime, where, step)
    return modifier


def curve_set_text(entry):
    return " (Curve Set %s)" % entry["curve_set"] if entry.get("curve_set") else ""


def scene_time_group(ctx, mesh, modifier, entry, names, inputs, spawn, lifetime, where, step):
    """A notify's renderer ages with the scene: UseSceneTimeAge on, Spawn Time = on frame / fps + the
    entry's spawn offset (the particle spawns that long after the system). An entry's `burst_time` replaces the
    particle's own spawn delay (already in the on frame): Spawn Time = the system start + the emitter's burst."""
    from ...core import modifiers
    scene = ctx.scene
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    offset = float(entry.get("spawn_offset") or 0.0)
    if entry.get("burst_time") is not None:
        offset = float(entry["burst_time"]) - float((step or {}).get("particle_spawn") or 0.0)
    start = float(spawn) / fps + offset
    modifiers.set_input(modifier, names[inputs["scene_time"]], True)
    modifiers.set_input(modifier, names[inputs["spawn_time"]], start)
    mesh[CURVES_PROPERTY] = entry["group"]
    row_engine.code(ctx, "note", "curve_group", "%s: %s%s, scene-time age from %.4f s (frame %.2f + %.4f s), "
                    "Lifetime %s s" % (where, entry["group"], curve_set_text(entry), start, spawn, offset,
                                       lifetime))
    entry_reports(ctx, entry, lifetime, where, step)
    return modifier


def entry_reports(ctx, entry, lifetime, where, step=None):
    """The table entry's reports: an unverified lifetime, an unknown alpha factor, a measured spawn offset, a fixed
    colour random scale, a system not checked against the game."""
    from .. import effect_sources
    if entry.get("lifetime_unverified"):
        row_engine.code(ctx, "warn", "lifetime_unverified", "%s: Lifetime %s s is the file's emitter lifetime; %s"
                        % (where, lifetime, entry["lifetime_unverified"]))
    if entry.get("alpha_factor") == "unknown":
        row_engine.code(ctx, "note", "alpha_factor_unknown", "%s: Alpha Factor 0.5 (the group's) -- its source in "
                        "the game is unknown" % where)
    if entry.get("spawn_offset") and (step or {}).get("spawn_frame") is not None:
        row_engine.code(ctx, "warn", "spawn_offset_measured", "%s: the particle spawns %.4f s after the system: "
                        "measured in the game, not read from the asset" % (where, entry["spawn_offset"]))
    if entry.get("color_random_fixed") is not None:
        row_engine.code(ctx, "note", "color_random_fixed", "%s: Color Random Scale %s fixed (the game draws one "
                        "per spawn, 0.5-1.1 x the colour)" % (where, entry["color_random_fixed"]))
    system = effect_sources.leaf((step or {}).get("system") or "")
    if system and system in (entry.get("unverified_systems") or ()):
        row_engine.code(ctx, "warn", "dg3_unverified", "%s: %s carries the same emitter record as %s but was not "
                        "checked against the game" % (where, system, entry["systems"][0]))


def key_input(obj, modifier, identifier, frame):
    """A keyframe on a geometry-node modifier input."""
    from ...core import modifiers
    path = modifiers.input_path(modifier, identifier)
    obj.keyframe_insert(path, frame=frame)
    for curve in _curves(obj, path):
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"


def _curves(obj, path):
    data = obj.animation_data
    if data is None or data.action is None:
        return []
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    return [c for c in (bag.fcurves if bag is not None else []) if c.data_path == path]
