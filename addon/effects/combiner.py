"""The draw-order combiner: one rendered object per Niagara system whose blended renderers must keep the game's order from
every view.

EEVEE sorts Blended **objects** by the view depth of their origins, so separate objects lose the game order when the camera
turns; inside one object Blender draws the material slots in slot order. The combiner joins the system's renderers into
one object, slots in game order.

* **Trigger** (per system, in one `place_cue` plan): at least two **joinable** steps -- a placed mesh renderer (no
  sprite / ribbon `kind`, no decal) with a layering record that is blended and reads no effect space -- and one of them a
  **dome**: drawn with a `single_object_order` master (`M_SkyEffect`) at particle scale >= 500, or drawn with a
  `join_renderers` master (`M_SimpleEffect_MeshSelect_MP`: stacked cards that share an origin). Without the compendium
  group: the draw-order step, nothing hidden, `combiner_needs_join_group`.
* **Sources** -- the joined steps are built as always, with no draw-order offset, and their meshes linked, bottom first in
  `placer.draw_order`'s order, to `<cue>_<NS>_Sources` (hidden in viewport and render at collection level, where the
  sources still evaluate; never object-hidden, so the State list's show / hide leaves them alone). A material that comes
  back after another one gets its own copy on that renderer (slots follow first appearance): `combiner_material_copied`.
  A mesh moved out of its collection during placement (a distortion-only object) or with a depth-test-off slot (the front
  layer) stays a loose object: `combiner_kind_outside`.
* **Combiner** -- `<cue>_<NS>_Combined`: an empty mesh object at the world origin, no parent, no shadow, one Nodes modifier
  `GN_ES_DrawOrder` (`Sources` = the collection; `Collection Info` -> `Realize Instances`), tagged with the cue (shown and
  hidden with it) and owned by the character armature (`ww_owner`: it has no parent to find it by). After the build its
  evaluated material list is checked against the expected order: `combiner_order_unverified` otherwise.
* **Reports** -- one note per combiner (system, renderers in order, slots); `combiner_kind_outside` for the system's steps
  left out; `combiner_no_layering` for a mesh step with no layering record; `per_particle_depth_sort` for a joined renderer
  sorted by ViewDistance / ViewDepth (instance order kept); `order_between_systems` when other blended steps of the cue stay
  outside (systems are reported against each other, never merged). The draw order's own `sort_tie` notes stay.
* **Large meshes** -- a joinable step of a system that does not trigger whose mesh bounds
  (`ExtendedBounds.SphereRadius`, the mesh JSON) times its particle scale exceed 100 m: `large_mesh_no_combiner`.
"""

import bpy

from ..core import naming
from . import row_engine

GROUP = "GN_ES_DrawOrder"
GROUP_INPUT = "Sources"
RULE = "single_object_order"
JOIN_RULE = "join_renderers"           # a master whose system's renderers are always joined
DOME_SCALE = 500.0                      # UE particle scale from which a sky-effect mesh is a dome
LARGE_RADIUS = 100.0                    # m: a mesh this large without a combiner is reported
SOURCES_SUFFIX, COMBINED_SUFFIX = "_Sources", "_Combined"
SOURCE_PROPERTY = "ww_combiner_source"  # on a source mesh: its cue id
COMBINER_PROPERTY = "ww_combiner"       # on the combiner: its system
OWNER_PROPERTY = "ww_owner"             # on the combiner: the character armature
DEPTH_SORTS = ("ViewDistance", "ViewDepth")
UE_SCALE = 0.01


def joinable(step):
    plan = step.get("particle")
    layer = step.get("layer")
    return bool(plan and plan.get("placed") and not step.get("kind") and step.get("decal") is None
                and layer and layer["blended"] and not layer["read"])


def masters_of(ctx, step):
    from . import effect_sources
    item = step["item"]
    root = effect_sources.root_of(ctx)
    found = []
    for mi in item.get("materials") or [m for _s, m in effect_sources.mesh_slots(root, item["mesh"])]:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is not None and info.master:
            found.append(info.master)
    return found


def particle_scale(step):
    scale = step["particle"].get("scale")
    return max(abs(float(v)) for v in scale) if scale is not None else 1.0


def is_dome(ctx, step):
    return particle_scale(step) >= DOME_SCALE and any(row_engine.has_rule(m, RULE) for m in masters_of(ctx, step))


def joins_always(ctx, step):
    return any(row_engine.has_rule(m, JOIN_RULE) for m in masters_of(ctx, step))


def triggers(ctx, step):
    return is_dome(ctx, step) or joins_always(ctx, step)


def radius_m(ctx, step):
    """The mesh's bounding sphere times its particle scale, in metres, or None without bounds."""
    from ..core import json_read
    from . import effect_sources
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".json")
    data = json_read.load(path) if path is not None else None
    for export in data if isinstance(data, list) else []:
        bounds = (export.get("Properties") or {}).get("ExtendedBounds") if isinstance(export, dict) else None
        if isinstance(bounds, dict) and bounds.get("SphereRadius") is not None:
            return float(bounds["SphereRadius"]) * particle_scale(step) * UE_SCALE
    return None


def group(ctx):
    from .masters import refraction_mp
    return refraction_mp.groups_named(ctx, (GROUP,)).get(GROUP)


def plan(ctx, planned, where):
    """{system: [joined steps, bottom first]} for the systems that trigger, and their reports."""
    from . import placer, effect_sources
    order = placer.draw_order(planned)
    systems = []
    for step in planned:
        if step.get("system") and step.get("system") not in systems:
            systems.append(step.get("system"))
    joins = {}
    for system in systems:
        steps = [s for s in planned if s.get("system") == system and s.get("particle")
                 and s["particle"].get("placed")]
        candidates = [s for s in steps if joinable(s)]
        if len(candidates) < 2 or not any(triggers(ctx, s) for s in candidates):
            for step in candidates:
                radius = radius_m(ctx, step)
                if radius is not None and radius > LARGE_RADIUS:
                    row_engine.code(ctx, "note", "large_mesh_no_combiner", "%s: %s %s is %.0f m across at scale %.4g "
                                    "and draws on its own (no combiner for %s): its order against the system's other "
                                    "blended renderers follows its origin" % (
                                        where, effect_sources.leaf(system), step["layer"]["id"], 2 * radius,
                                        particle_scale(step), effect_sources.leaf(system)))
            continue
        if group(ctx) is None:
            row_engine.code(ctx, "warn", "combiner_needs_join_group", "%s: %s needs one object in game order, but the "
                            "shader file has no %s draw-order group; the draw-order step stands, nothing hidden"
                            % (where, effect_sources.leaf(system), GROUP))
            continue
        for step in steps:
            if step in candidates:
                continue
            if not step.get("kind") and step.get("decal") is None and not step.get("layer"):
                row_engine.code(ctx, "note", "combiner_no_layering", "%s: %s renderer %s has no layering record, so it "
                                "stays outside the combiner" % (where, effect_sources.leaf(system), step["item"].get("export")))
            else:
                row_engine.code(ctx, "note", "combiner_kind_outside", "%s: %s %s (%s) stays a loose object" % (
                    where, effect_sources.leaf(system), (step.get("layer") or {}).get("id") or step["item"].get("export"),
                    step.get("kind") or ("decal" if step.get("decal") is not None else
                                         "not blended" if not step["layer"]["blended"] else "reads the effect space")))
        joins[system] = [s for s in order if s in candidates]
    if joins:
        outside = [s for s in order if s.get("system") not in joins]
        if outside:
            row_engine.code(ctx, "note", "order_between_systems", "%s: %d blended renderer(s) of %s stay outside the "
                            "combiner of %s; their order against it follows the object origins (one combiner per "
                            "system)" % (where, len(outside), ", ".join(sorted({effect_sources.leaf(s.get("system") or "")
                                                                                for s in outside})),
                                         ", ".join(effect_sources.leaf(s) for s in joins)))
    return joins


def build(ctx, cue_id, system, steps, meshes_by_step, target, suffix, where):
    """The sources and the combiner for one system. Returns (combiner or None, [source meshes])."""
    from . import front_layer, placer, effect_sources
    stem = "%s_%s" % (cue_id, effect_sources.leaf(system))
    sources, renderers = [], []
    for step in steps:
        for mesh in meshes_by_step.get(id(step)) or []:
            if target not in mesh.users_collection or front_layer.front_slots(mesh)[0]:
                row_engine.code(ctx, "note", "combiner_kind_outside", "%s: %s %s stays a loose object (%s)" % (
                    where, effect_sources.leaf(system), step["layer"]["id"],
                    "depth test off: the front layer" if front_layer.front_slots(mesh)[0]
                    else "moved out of the effect collection"))
                continue
            sources.append(mesh)
            renderers.append(step["layer"]["id"])
            if step["layer"].get("sort_mode") in DEPTH_SORTS:
                row_engine.code(ctx, "note", "per_particle_depth_sort", "%s: %s is sorted by %s per particle in the "
                                "game; the combiner keeps instance order" % (where, step["layer"]["id"],
                                                                             step["layer"]["sort_mode"]))
    if len(sources) < 2:
        return None, []
    copy_repeats(ctx, sources, renderers, where)
    home = placer.collection(target, stem + SOURCES_SUFFIX + suffix)
    home.hide_viewport = True
    home.hide_render = True
    for mesh in sources:                     # bottom first: Collection Info keeps the link order
        for collection in list(mesh.users_collection):
            collection.objects.unlink(mesh)
        home.objects.link(mesh)
        mesh[SOURCE_PROPERTY] = str(cue_id)
    data = bpy.data.meshes.new(stem + COMBINED_SUFFIX + suffix)
    combiner = bpy.data.objects.new(stem + COMBINED_SUFFIX + suffix, data)
    target.objects.link(combiner)
    combiner.visible_shadow = False
    combiner[placer.PLACED] = True
    combiner[COMBINER_PROPERTY] = system
    if getattr(ctx, "armature", None) is not None:
        combiner[OWNER_PROPERTY] = ctx.armature
    modifier = combiner.modifiers.new(GROUP, "NODES")
    modifier.node_group = group(ctx)
    from ..core import modifiers
    identifier = modifiers.input_identifiers(modifier.node_group).get(GROUP_INPUT)
    if identifier is None or not modifiers.set_input(modifier, identifier, home):
        row_engine.code(ctx, "warn", "combiner_needs_join_group", "%s: %s has no %s input" % (where, GROUP, GROUP_INPUT))
    expected = []
    for mesh in sources:
        for slot in mesh.material_slots:
            if slot.material is not None and slot.material.name not in expected:
                expected.append(slot.material.name)
    found = evaluated_slots(combiner)
    if found != expected:
        row_engine.code(ctx, "warn", "combiner_order_unverified", "%s: %s's slots %s, expected %s" % (
            where, combiner.name, found, expected))
    row_engine.code(ctx, "note", "combiner", "%s: %s joins %s's %d renderer object(s) in game order %s; slots %s" % (
        where, combiner.name, effect_sources.leaf(system), len(sources), ", ".join(dict.fromkeys(renderers)), ", ".join(expected)))
    return combiner, sources


def copy_repeats(ctx, sources, renderers, where):
    """A material that comes back after another one gets its own copy on that renderer
    (`<material>_<renderer>`), its mesh data made single-user so the copy stays on this object."""
    seen, last = set(), None
    for mesh, renderer in zip(sources, renderers):
        for index, slot in enumerate(mesh.material_slots):
            material = slot.material
            if material is None:
                continue
            if material.name in seen and material.name != last:
                if mesh.data.users > 1:
                    mesh.data = mesh.data.copy()
                copy = material.copy()
                copy.name = "%s_%s" % (naming.strip_suffix(material.name), renderer.replace("/", "_"))
                mesh.data.materials[index] = copy
                row_engine.code(ctx, "note", "combiner_material_copied", "%s: %s comes back after other slots; %s has "
                                "its own copy %s" % (where, material.name, mesh.name, copy.name))
                material = copy
            seen.add(material.name)
            last = material.name


def evaluated_slots(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    evaluated = obj.evaluated_get(depsgraph)
    try:
        mesh = evaluated.to_mesh()
    except RuntimeError:
        return []
    found = [m.name for m in mesh.materials if m is not None]
    evaluated.to_mesh_clear()
    return found
