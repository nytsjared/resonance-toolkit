"""`GN_ParticleSpawn` spawners for notify emitters with a known value set, placed automatically in place of the
per-particle objects; without the node groups the per-particle objects stay.

The addon cannot derive the group's inputs from the Niagara export: the module values come from a reading of each
emitter's Niagara VM script, made outside the addon. `data/particle_spawn.json` lists the emitters that have one.

* Plan (`placer.plan_steps`, notifies only): a listed renderer keeps one step, marked `spawner`, in place of its
  per-particle steps; a renderer export other than the file's, a refused plan, or the groups missing from the
  compendium keep those steps (reported).
* Build (`notifies.place`): `N<tag>_<emitter>_Spawner`, a one-vertex mesh at the identity with no parent, Shadow off,
  one Nodes modifier `GN_ParticleSpawn` with the file's inputs by name, `UseSceneTimeAge` and `Use Active Camera` on;
  its particle mesh (the shared `PS_UnitQuad`, or the renderer's mesh, hidden), its curve table `<spawner>_CurveTable`
  (POINT FLOAT_COLOR `ww_lut`), its own `WW_<MI>` copy with `NG_ES_ParticleInputs` `ParticleColor` (+ A) linked.
* Bake (`notifies.place`, once the armature is back in its pose): `anchor_bake.bake` over the notify window
  (`notifies.window`, the clip's end when it has none); a notify not attached to its socket is one sample on its first
  frame. Visibility: on at the notify, off at its end + `Lifetime Max`.
* Remove: `placer.remove_placed` drops the spawner's anchor path with it, and `PS_UnitQuad` once nothing uses it.
* A buff's stream (`data/buff_spawn.json`, `choose_cue`, `build_cue`): a gameplay cue has no timeline, so its
  steady stream of particles is one spawner that loops, in the cue's own pivot, with no anchor path. Its clock is a
  driver on `Local Time` that exists only while the object is shown (`sync_clock`); hidden, `Local Time` is 0 and
  nothing reads scene time.
* The rule (`spawner_values.plan`): with the scene option "Particle streams" on Spawner (the default), every stream
  renderer the rule takes becomes a spawner whose inputs are worked out from the export's own fields, listed or not;
  a listed emitter keeps its own values only where the export has none (the game's loop and schedule win). On
  Objects the file entries are the only spawners, as before. Every renderer's route and reason is reported.
"""

import functools
import json
from pathlib import Path

import bpy
from mathutils import Matrix

from . import anchor_bake, row_engine
from ..core import modifiers, naming
from ..shading import values

DATA = Path(__file__).resolve().parents[1] / "data" / "particle_spawn.json"
FORMAT = "wuwa.particle_spawn"
BUFF_DATA = DATA.with_name("buff_spawn.json")
BUFF_FORMAT = "wuwa.buff_spawn"
GROUP = anchor_bake.GROUP
GROUPS = (GROUP, "GN_PS_Hash", "GN_PS_Draws", "GN_PS_Schedule", "GN_PS_Shape", "GN_PS_Motion", "GN_PS_AnchorSample",
          "GN_PS_CurveTable", "GN_NiagaraLUTIndex")
SPAWNER_SUFFIX, TABLE_SUFFIX = "_Spawner", "_CurveTable"
STREAMS_PROPERTY = "ww_particle_streams"        # the scene option: "SPAWNER" (default) or "OBJECTS"
SPAWNER_MODE, OBJECTS_MODE = "SPAWNER", "OBJECTS"
IDENTITY_TABLE = [[1.0, 1.0, 1.0, 0.0], [1.0, 1.0, 1.0, 1.0]]      # a stream with no curve table of its own
QUAD = "PS_UnitQuad"
LUT = "ww_lut"
SPAWNER_PROPERTY, EMITTER_PROPERTY = "ww_spawner", "ww_spawner_emitter"
LOOP_PROPERTY = "ww_spawner_loop"       # on a cue's spawner: the seconds its clock folds into
CLOCK_INPUTS = ("UseSceneTimeAge", "Use Local Time", "Local Time")
OWN_MATERIAL = "ww_spawner_material"
PARTICLE_GROUP = "NG_ES_ParticleInputs"
COLOUR_LINKS = (("ParticleColor", "ParticleColor"), ("ParticleColor A", "ParticleColor A"))
# The particle inputs' Dynamic Parameter outputs, in the order of the master's sockets (`PARTICLE_SOCKETS`).
DP_OUTPUTS = {"dynamic0": ("DP0.x", "DP0.y", "DP0.z", "DP0.w"), "dynamic1": ("DP1.x", "DP1.y", "DP1.z", "DP1.w")}
UNIT_QUAD, RENDERER = "unit_quad", "renderer"
SCENE_INPUTS = {"UseSceneTimeAge": True, "Use Active Camera": True}
# The spawner's switch to the table's driven channels (off: the legacy reading). Its Dynamic Parameter defaults are the
# master's own, set in the group, so the placer writes none.
USE_TABLE = "Use Curve Table"
TABLE_DEFAULTS = {"DP0": "ww_lut_dyn0", "DP1": "ww_lut_dyn1"}   # left at the group's defaults when the table drives them


# ---------------------------------------------------------------------- the data file

@functools.lru_cache(maxsize=4)
def _load(path, _mtime):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data if data.get("format") == FORMAT else None


def table():
    """The data file, or None (absent, or another format)."""
    if not DATA.is_file():
        return None
    return _load(str(DATA), DATA.stat().st_mtime)


@functools.lru_cache(maxsize=4)
def _load_buff(path, _mtime):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data if data.get("format") == BUFF_FORMAT else None


def buff_table():
    """The buff stream file, or None (absent, or another format)."""
    if not BUFF_DATA.is_file():
        return None
    return _load_buff(str(BUFF_DATA), BUFF_DATA.stat().st_mtime)


def buff_entry(system, emitter):
    """The listed buff stream for a system package and emitter name (suffixes stripped, case ignored), or None."""
    data = buff_table()
    if data is None or not system or not emitter:
        return None
    key = (naming.strip_suffix(str(system).replace("\\", "/")).lower(), str(emitter).lower())
    return next((e for e in data.get("emitters") or []
                 if (naming.strip_suffix(e["system"]).lower(), e["emitter"].lower()) == key), None)


def entry_for(system, emitter):
    """The listed emitter for a system package and emitter name (suffixes stripped, case ignored), or None."""
    data = table()
    if data is None or not system or not emitter:
        return None
    key = (naming.strip_suffix(str(system).replace("\\", "/")).lower(), str(emitter).lower())
    return next((e for e in data.get("emitters") or []
                 if (naming.strip_suffix(e["system"]).lower(), e["emitter"].lower()) == key), None)


# ---------------------------------------------------------------------- the groups

def groups(ctx):
    """{name: group or None}, appended from the compendium once per run (`multi.append_groups` folds `.001` twins)."""
    found = getattr(ctx, "ps_groups", None)
    if found is None:
        from ..shading import effect_compendium
        from ..core import multi
        compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
        got = multi.append_groups(compendium, GROUPS, ctx.report) if compendium is not None else {}
        found = ctx.ps_groups = {name: got.get(name) for name in GROUPS}
    return found


def missing_groups(ctx):
    return [name for name, group in groups(ctx).items() if group is None]


# ---------------------------------------------------------------------- plan

def streams_mode(ctx):
    """"SPAWNER" (default) or "OBJECTS": the context's `particle_streams`, else the scene's option."""
    value = getattr(ctx, "particle_streams", None)
    if value is None:
        scene = getattr(ctx, "scene", None) or bpy.context.scene
        value = getattr(scene, STREAMS_PROPERTY, SPAWNER_MODE)
    return OBJECTS_MODE if value == OBJECTS_MODE else SPAWNER_MODE


def has_cone_shape(ctx):
    """Whether the compendium's spawner group offers the Cone spawn shape (an older group fills a cone as a box)."""
    found = groups(ctx)
    for group in (found.get(GROUP), found.get("GN_PS_Shape")):
        for node in (group.nodes if group is not None else ()):
            if node.bl_idname == "GeometryNodeMenuSwitch" and getattr(node, "data_type", "") == "VECTOR":
                if any(item.name == "Cone" for item in node.enum_items):
                    return True
    return False


def has_size_spread(ctx):
    """Whether the compendium's spawner group offers the size spread inputs (an older group draws the table size)."""
    group = groups(ctx).get(GROUP)
    return group is not None and any(item.item_type == "SOCKET" and item.name == "Size Spread Smaller"
                                     for item in group.interface.items_tree)


def rule_result(ctx, system, emitter, export, transforms, step, context, window=None):
    """`spawner_values.plan` for one renderer (the DataAsset's own tables file when it has one); cached per run."""
    from functools import partial
    from . import curve_tables, effect_sources, spawner_values
    asset = (step or {}).get("user_asset")
    cache = getattr(ctx, "ps_rule_cache", None)
    if cache is None:
        cache = ctx.ps_rule_cache = {}
    key = (str(system), str(emitter), str(export), asset, context, window)
    if getattr(ctx, "ps_cone_checked", None) is None:
        ctx.ps_cone_checked = True
        spawner_values.CONE_SHAPE = has_cone_shape(ctx)
        spawner_values.SIZE_SPREAD = has_size_spread(ctx)
    if key not in cache:
        try:
            tables, _note = curve_tables.load(effect_sources.root_of(ctx), system, asset)
        except Exception:               # a tables file that cannot be read is the same as none
            tables = None
        run = partial(spawner_values.plan, transforms, emitter, export, tables, None, context, groups=True)
        found = run(window=window)
        cache[key] = (found, run)
    return cache[key]


def rule_entry(ctx, system, emitter, export, transforms, step, context, hand=None):
    """The spawner entry the rule gives for one renderer, or None (the code reported). A listed `hand` entry keeps its own
    values except the schedule, where the game's win; when the rule refuses it, the listed entry stands as it is."""
    from . import spawner_values
    result, run = rule_result(ctx, system, emitter, export, transforms, step, context)
    where = "%s / %s renderer %s" % (system.rsplit("/", 1)[-1], emitter, export)
    if result.code is not None:
        route(ctx, system, emitter, export, "spawner" if hand is not None else "objects", result.code, None)
        row_engine.code(ctx, "note", result.code, "%s: %s" % (where, "the listed values stand" if hand is not None
                                                             else "the per-particle objects stand"))
        return hand
    rule = {"quality": result.quality, "meta": result.meta, "notes": list(result.notes), "run": run}
    if hand is not None:
        found = dict(hand, inputs=spawner_values.merge_listed(hand["inputs"], result.inputs), rule=rule)
    else:
        meta = result.meta
        found = {"system": system, "emitter": emitter, "renderer_export": export, "kind": meta["kind"],
                 "particle_mesh": UNIT_QUAD if meta.get("particle_mesh") == "unit_quad" else RENDERER,
                 "inputs": dict(result.inputs), "curve_table": [list(r) for r in IDENTITY_TABLE], "rule": rule}
    return found


def taken(ctx, found, where):
    """The report lines of a renderer that became a spawner: its route, its quality and what the rule set aside."""
    rule = found.get("rule")
    if rule is None:
        return
    route(ctx, found["system"], found["emitter"], found["renderer_export"], "spawner", None, rule["quality"])
    for code, text in rule["notes"]:
        row_engine.code(ctx, "note", code, "%s: %s" % (where, text))
    row_engine.code(ctx, "note", "spawner_route", "%s: spawner, %s motion" % (where, rule["quality"]))


def route(ctx, system, emitter, export, how, code, quality):
    """One line per renderer for the run: the route, the fallback code and the motion quality (a test reads this)."""
    lines = getattr(ctx, "ps_routes", None)
    if lines is None:
        lines = ctx.ps_routes = []
    lines.append({"system": system, "emitter": emitter, "export": export, "route": how, "code": code,
                  "quality": quality})


def choose(ctx, steps, system, item, ages, transforms=None, lasting=False):
    """The steps of one renderer (one per particle): a listed emitter's, or any emitter the rule takes (`transforms`: its
    system's file), become one spawner step, marked `spawner`. A cue (no `ages`) takes only a buff stream (`choose_cue`); an
    effect worn all the time (`lasting`) takes every renderer (`choose_lasting`)."""
    if lasting:
        return choose_lasting(ctx, steps, system, item, transforms)
    if not ages:
        return choose_cue(ctx, steps, system, item, transforms)
    if not steps or steps[0]["particle"] is None:
        return steps
    plan = steps[0]["particle"]
    found = entry_for(system, plan.get("emitter"))
    if transforms is not None and item.get("export") is not None and plan.get("emitter") \
            and streams_mode(ctx) == SPAWNER_MODE:
        found = rule_entry(ctx, system, plan["emitter"], item["export"], transforms, steps[0], "notify", found)
    if found is None:
        return steps
    where = "%s / %s renderer %s" % (system.rsplit("/", 1)[-1], found["emitter"], item.get("export"))
    if item.get("export") != found.get("renderer_export"):
        row_engine.code(ctx, "warn", "spawner_export_mismatch", "%s: the data file says renderer %s; no spawner, the "
                        "per-particle objects stand" % (where, found.get("renderer_export")))
        return steps
    runtime = not plan["placed"] and "runtime" in str(plan.get("reason") or "")
    if not plan["placed"] and not runtime:
        return steps            # disabled, or refused for its material: no spawner either
    missing = missing_groups(ctx)
    if missing:
        if not getattr(ctx, "ps_reported", False):
            row_engine.code(ctx, "warn", "spawner_groups_missing", "the compendium has no %s; the listed emitters keep "
                            "their per-particle objects" % ", ".join(missing))
            ctx.ps_reported = True
        return steps
    taken(ctx, found, where)
    step = steps[0]
    step["spawner"] = found
    step["replaces"] = len(steps)
    step["replaced_placed"] = sum(1 for s in steps if s["particle"]["placed"])
    # The group runs the emitter's own schedule (its Burst Time): the window starts at the notify (+ the DataAsset's delay),
    # not at the first listed particle's spawn time that the per-particle steps add.
    step["delay"] = step["delay"] - step.get("particle_spawn", 0.0)
    if runtime:
        # The per-particle objects are not placed (a world-space emitter's position needs the owner); the spawner computes
        # its own positions, so it is placed all the same.
        step["particle"] = dict(plan, placed=True, reason=None,
                                notes=list(plan.get("notes") or []) + ["spawner: %s" % plan.get("reason")])
    return [step]


def buff_rule_entry(ctx, system, emitter, export, transforms, step):
    """A cue's mesh stream the rule takes, as a buff entry (its clock folds into `meta['fold_period']`), or None."""
    result, run = rule_result(ctx, system, emitter, export, transforms, step, "buff")
    if result.code is not None or result.meta.get("kind") != "mesh":
        return None
    meta = result.meta
    return {"system": system, "emitter": emitter, "renderer_export": export, "kind": "mesh", "particle_mesh": RENDERER,
            "inputs": dict(result.inputs), "curve_table": [], "loop": float(meta.get("fold_period") or 12.8),
            "frame_rotation": list(meta.get("frame_rotation") or (0.0, 0.0, 0.0)),
            "rule": {"quality": result.quality, "meta": meta, "notes": list(result.notes), "run": run}}


def choose_cue(ctx, steps, system, item, transforms=None):
    """A cue's mesh renderer that the buff stream file lists (or, with the scene option on Spawner, that the rule takes
    as a stream), as one spawner step marked `spawner` and `buff`. Every other renderer keeps its steps. Needs a
    renderer that reads the effect space, a character with a star, the spawner's groups and the renderer's curve
    table; any of them missing keeps the representative particle."""
    if not steps or steps[0]["particle"] is None or steps[0].get("kind") or item.get("export") is None:
        return steps
    plan = steps[0]["particle"]
    found = buff_entry(system, plan.get("emitter"))
    if found is None and transforms is not None and plan.get("emitter") and plan["placed"] \
            and streams_mode(ctx) == SPAWNER_MODE and (steps[0].get("layer") or {}).get("read"):
        found = buff_rule_entry(ctx, system, plan["emitter"], item["export"], transforms, steps[0])
    if found is None or item["export"] != found.get("renderer_export") or not plan["placed"]:
        return steps
    if not (steps[0].get("layer") or {}).get("read"):
        return steps
    from ..shading import black_hole
    if not black_hole.has_star(ctx):
        return steps
    where = "%s / %s renderer %s" % (system.rsplit("/", 1)[-1], found["emitter"], item["export"])
    missing = missing_groups(ctx)
    if missing:
        if not getattr(ctx, "ps_reported", False):
            row_engine.code(ctx, "warn", "spawner_groups_missing", "the compendium has no %s; the listed emitters keep "
                            "their per-particle objects" % ", ".join(missing))
            ctx.ps_reported = True
        return steps
    from . import curve_tables
    if curve_tables.find(ctx, system, item["export"], steps[0]) is None:
        row_engine.code(ctx, "warn", "spawner_table", "%s: no curve table, so the stream keeps its representative "
                        "particle" % where)
        return steps
    taken(ctx, found, where)
    step = steps[0]
    step["spawner"], step["buff"], step["replaces"] = found, True, 1
    return [step]


def choose_lasting(ctx, steps, system, item, transforms):
    """A renderer of an effect worn all the time (`effects_at_import`), as one spawner step whose clock repeats: a stream
    folds as a buff's does, a burst plays again on every loop of its emitter. Only an emitter in local space, which
    follows its bone without an anchor path; any other keeps its steps."""
    from . import spawner_values
    plan = steps[0]["particle"] if steps else None
    if plan is None or not plan["placed"] or transforms is None or item.get("export") is None \
            or streams_mode(ctx) != SPAWNER_MODE or missing_groups(ctx):
        return steps
    emitter, export = plan.get("emitter"), item["export"]
    result, run = rule_result(ctx, system, emitter, export, transforms, steps[0], "buff")
    if result.code == "spawner_not_stream":         # one particle per loop is enough here
        result = run(window=None, force=True)
    elif result.code is not None:
        return steps
    if not result.inputs.get("Local Space") or not result.meta.get("fold_period"):
        return steps
    sprite = result.meta.get("kind") != "mesh"
    inputs = dict(result.inputs, **{"Emit Stop": spawner_values.NEVER})     # the second loop spawns as the first
    found = {"system": system, "emitter": emitter, "renderer_export": export, "kind": result.meta.get("kind"),
             "particle_mesh": UNIT_QUAD if sprite else RENDERER, "inputs": inputs,
             "curve_table": [list(r) for r in IDENTITY_TABLE], "loop": float(result.meta["fold_period"]),
             "frame_rotation": list(result.meta.get("frame_rotation") or (0.0, 0.0, 0.0)), "lasting": True,
             "rule": {"quality": result.quality, "meta": result.meta, "notes": list(result.notes), "run": run}}
    taken(ctx, found, "%s / %s renderer %s" % (system.rsplit("/", 1)[-1], emitter, export))
    step = steps[0]
    step["spawner"], step["buff"], step["replaces"] = found, True, len(steps)
    return [step]


# ---------------------------------------------------------------------- build

def unit_quad():
    """The shared hidden `PS_UnitQuad`: 1 x 1 m, centred, normal +Z, `UV0` and `UV1` 0-1."""
    obj = bpy.data.objects.get(QUAD)
    if obj is not None and obj.type == "MESH":
        return obj
    mesh = bpy.data.meshes.new(QUAD)
    mesh.from_pydata([(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)], [], [(0, 1, 2, 3)])
    for layer in ("UV0", "UV1"):
        uv = mesh.uv_layers.new(name=layer)
        for loop, co in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
            loop.uv = co
    mesh.update()
    obj = bpy.data.objects.new(QUAD, mesh)
    obj.hide_render = obj.hide_viewport = True
    anchor_bake.path_collection(bpy.context.scene).objects.link(obj)
    return obj


def renderer_mesh(ctx, step, target, name):
    """The renderer's mesh, imported as the placer imports it, hidden; `UV1` = `UV0` when the mesh has no second set (the
    materials read both). None when it is not in the export."""
    from . import placer, effect_sources
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".uemodel")
    if path is None or not path.is_file():
        return None
    armature, meshes = placer.import_mesh(ctx, path, target)
    if armature is not None or len(meshes) != 1:
        for obj in meshes + ([armature] if armature else []):
            placer.remove_placed(obj)
        return None
    obj = meshes[0]
    obj.name = name
    obj.hide_render = obj.hide_viewport = True
    layers = obj.data.uv_layers
    if "UV1" not in layers and "UV0" in layers:
        source = [loop.uv[:] for loop in layers["UV0"].data]
        uv = layers.new(name="UV1")
        for loop, co in zip(uv.data, source):
            loop.uv = co
        row_engine.code(ctx, "note", "spawner_uv1", "%s: the mesh has UV0 only; UV1 = UV0 (the material reads both)" % name)
    return obj


def curve_table(rows, name, target, ctx=None, layout=None):
    """The spawner's curve table. With the renderer's curve-table `layout`: its shared table object (`curve_tables`),
    with `ww_lut` = the rows resampled to its layout, always written (no rows: (1, 1, 1, age)). Otherwise `<spawner>_CurveTable`: one vertex per row, POINT
    FLOAT_COLOR `ww_lut` = the rows; hidden."""
    from . import placer
    if layout is not None:
        from . import curve_tables
        return curve_tables.table_object(ctx, layout, legacy=list(rows or []))[0]
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(rows))
    attribute = mesh.attributes.new(LUT, "FLOAT_COLOR", "POINT")
    attribute.data.foreach_set("color", [float(v) for row in rows for v in (list(row) + [0.0] * 4)[:4]])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.hide_render = True
    obj[placer.PLACED] = True
    target.objects.link(obj)
    return obj


def keep_dp_links(copy, inputs, table_obj):
    """Unlink a Dynamic Parameter the spawner does not set (no input from the export, not driven by its curve table):
    the master then keeps its own socket defaults, as before the particle inputs were linked."""
    tree = getattr(copy, "node_tree", None)
    if tree is None:
        return
    driven = set(table_obj.data.attributes.keys()) if table_obj is not None and table_obj.data is not None else set()
    unset = [n for n, (key, attr) in enumerate(TABLE_DEFAULTS.items()) if key not in inputs and attr not in driven]
    outputs = {name for n in unset for name in DP_OUTPUTS["dynamic%d" % n]}
    for link in [l for l in tree.links if l.from_node.type == "GROUP" and l.from_node.node_tree is not None
                 and l.from_node.node_tree.name.startswith(PARTICLE_GROUP) and l.from_socket.name in outputs]:
        tree.links.remove(link)


def material(ctx, step, spawner_name):
    """The spawner's own `WW_<MI>` copy: filled as the placer fills it, the renderer's bound values, the master's
    own links (such as `M_SubUV_MP`'s DynamicParameter2 links), and `NG_ES_ParticleInputs` -> `ParticleColor` (+ A) and
    the Dynamic Parameter 0 / 1 sockets the master has (a socket the master already feeds keeps its link).
    No per-object particle values: the group writes the four `ww_*` per vertex. Returns (copy, info); the copy is None
    when the MI has no template. A material that is not recreated takes the shared placeholder, and the step's plan
    says why."""
    from . import effect_materials, effect_sources, niagara_values, placeholder
    from . import masters as hooks
    plan, item = step["particle"], step["item"]
    if step.get("kind"):
        mi, kind = plan.get("material"), step["kind"]
    else:
        root = effect_sources.root_of(ctx)
        mis = item["materials"] or [m for _slot, m in effect_sources.mesh_slots(root, item["mesh"]) if m]
        mi, kind = (mis[0] if mis else None), row_engine.MESH
    info = ctx.placer.materials.get(mi) if mi else None
    if not plan.get(placeholder.KEY) and placeholder.unbuilt(info):
        placeholder.mark(plan, placeholder.unbuilt(info))
    if plan.get(placeholder.KEY):
        return placeholder.material(), info
    template = ctx.placer.templates.get(info.template) if info is not None and info.template else None
    if template is None or not effect_sources.filled(info.status):
        return None, info
    copy = template.copy()
    copy.name = "%s%s__%s" % (effect_materials.MATERIAL_PREFIX, info.name, spawner_name)
    copy.use_fake_user = False
    if "ww_appended" in copy:
        del copy["ww_appended"]
    copy[effect_materials.MI_PROPERTY] = info.name
    copy["ww_master"], copy["ww_master_status"] = info.master, info.status
    copy["ww_own_material"] = True
    copy[OWN_MATERIAL] = True
    effect_materials.fill(ctx, copy, info, None, kind)
    effect_materials.apply_bound(ctx, copy, niagara_values.bound_values(plan.get("record"))[0], info.master, kind)
    for master in hooks.modules(hooks.AFTER_COPY):
        master.after_copy(ctx, copy, info, copy.name)       # the group writes ww_DynParam2 itself
    group, source = effect_materials.group_node(copy), values.group_node(copy, PARTICLE_GROUP)
    if group is None or source is None:
        row_engine.code(ctx, "warn", "spawner_links", "%s: no %s / master group node, so the particle colour is not read"
                        % (copy.name, PARTICLE_GROUP))
        return copy, info
    for output, socket_name in COLOUR_LINKS:
        out, into = source.outputs.get(output), group.inputs.get(socket_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "spawner_links", "%s: %s.%s -> %s is missing" % (copy.name, PARTICLE_GROUP,
                                                                                         output, socket_name))
            continue
        copy.node_tree.links.new(out, into)
    for key, outputs in DP_OUTPUTS.items():
        for output, socket_name in zip(outputs, niagara_values.PARTICLE_SOCKETS[key]):
            out, into = source.outputs.get(output), group.inputs.get(socket_name) if socket_name else None
            if out is None or into is None or into.is_linked:
                continue
            copy.node_tree.links.new(out, into)
    return copy, info


def drop_material(material):
    """The copy of a spawner that is not built after all; the shared placeholder stays."""
    if material.get(OWN_MATERIAL):
        bpy.data.materials.remove(material)


def tag_placeholder(step, spawner):
    """A spawner drawn with the placeholder says why, as any other effect object does."""
    from . import placeholder
    reason = step["particle"].get(placeholder.KEY)
    if reason:
        spawner[placeholder.PROPERTY] = reason


def set_inputs(ctx, modifier, inputs, where):
    """The inputs by name (identifiers looked up); colours padded to RGBA, vectors as tuples. Returns the names not set."""
    group = modifier.node_group
    items = {i.name: i for i in group.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    lost = []
    for name, value in inputs.items():
        item = items.get(name)
        if item is None:
            lost.append(name)
            continue
        if isinstance(value, list):
            value = tuple(float(v) for v in value)
            size = len(item.default_value) if hasattr(getattr(item, "default_value", None), "__len__") else len(value)
            if len(value) < size:
                # A colour's alpha 1; a vector's missing components 0 (`Pivot` is the renderer's 2D pivotInUV).
                pad = (1.0,) if item.socket_type == "NodeSocketColor" and size - len(value) == 1 else (0.0,) * (size - len(value))
                row_engine.code(ctx, "note", "spawner_inputs", "%s: %s %s padded to %d components with %s"
                                % (where, name, value, size, pad))
                value = value + pad
        if not modifiers.set_input(modifier, item.identifier, value):
            lost.append(name)
    if lost:
        row_engine.code(ctx, "warn", "spawner_inputs", "%s: %s not set (no such input)" % (where, ", ".join(sorted(lost))))
    return lost


def notify_window(step):
    """The step's spawner entry. A stream that never stops (the rule's `meta['window']`) is worked out again for the
    notify: it runs from the notify's start to its end, or the clip's end, and then for one more `Lifetime Max`."""
    found = step["spawner"]
    rule = found.get("rule")
    if not rule or rule["meta"].get("window") is None:
        return found
    frames = step.get("notify_frames") or {}
    on, rate = frames.get("on"), frames.get("rate")
    end = frames.get("stop") if frames.get("stop") is not None else frames.get("last")
    if on is None or end is None or not rate:
        return found
    from . import spawner_values
    again = rule["run"](window=max(0.0, (end - on) / float(rate)))
    if again.code is not None:
        return found
    inputs = spawner_values.merge_listed(found["inputs"], again.inputs)       # only the schedule moves with the window
    found = dict(found, inputs=inputs, rule=dict(rule, meta=again.meta))
    step["spawner"] = found
    return found


def stop_frame_of(found, on, fps):
    """The frame the emitter stops when the game removes its particles at once (`onStop: kill`), else None."""
    rule = found.get("rule") or {}
    meta = rule.get("meta") or {}
    if not meta.get("kill_on_stop"):
        return None
    inputs = found.get("inputs") or {}
    seconds = meta.get("stop_at")
    if seconds is None:
        seconds = float(inputs.get("Rate Start") or 0.0) + float(inputs.get("Loop Count") or 1.0) \
            * float(inputs.get("Loop Duration") or 0.0)
    return on + float(seconds) * fps


def build(ctx, step, target, stem, suffix):
    """The spawner of one marked step. Returns (spawner, [spawner], [made objects]) or None (reported)."""
    from . import placer
    found = notify_window(step)
    name = "%s_%s%s%s" % (stem, found["emitter"], SPAWNER_SUFFIX, suffix)
    group = groups(ctx).get(GROUP)
    if group is None:
        return None
    copy, info = material(ctx, step, name)
    if copy is None:
        row_engine.code(ctx, "warn", "spawner_material", "%s: the emitter's material has no template; no spawner" % name)
        return None
    made = []
    if found.get("particle_mesh") == UNIT_QUAD:
        particle_mesh = unit_quad()
    else:
        particle_mesh = renderer_mesh(ctx, step, target, name + "_Mesh")
        if particle_mesh is None:
            row_engine.code(ctx, "warn", "spawner_mesh", "%s: the renderer's mesh is not in the export; no spawner" % name)
            drop_material(copy)
            return None
        made.append(particle_mesh)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    spawner = bpy.data.objects.new(name, mesh)
    spawner[placer.PLACED] = True
    spawner[SPAWNER_PROPERTY] = True
    spawner[EMITTER_PROPERTY] = found["emitter"]
    tag_placeholder(step, spawner)
    spawner.visible_shadow = False
    target.objects.link(spawner)
    from . import curve_tables
    rows = found.get("curve_table") or []
    layout = curve_tables.find(ctx, step.get("system"), step["item"].get("export"), step)
    table_obj = curve_table(rows, name + TABLE_SUFFIX, target, ctx, layout)
    shared = layout is not None
    if shared:
        row_engine.code(ctx, "note", "curve_table", "%s: Curve Table %s (%d rows x %d blocks; %s)%s" % (
            name, table_obj.name, layout["rows"], layout["blocks"], ", ".join(sorted(layout["attributes"])) or
            "no attributes", "; ww_lut the identity (1, 1, 1, age): no curve of its own" if not rows
            else "; ww_lut resampled from %d rows" % len(rows) if len(rows) != layout["rows"] else ""))
    else:
        row_engine.code(ctx, "note", "curve_table_not_used", "%s: no curve table for this renderer: the spawner's "
                        "own rows" % name)
    modifier = spawner.modifiers.new(GROUP, "NODES")
    modifier.node_group = group
    inputs = dict(found.get("inputs") or {})
    inputs.update(SCENE_INPUTS)
    inputs.update({"Particle Mesh": particle_mesh, "Curve Table": table_obj, "Material": copy})
    if shared and USE_TABLE not in modifiers.input_identifiers(group):
        # A compendium without the switch keeps the legacy reading (its default off is the same).
        row_engine.code(ctx, "warn", "curve_table_switch_missing", "%s: %s has no %s input, so the table's channels "
                        "are not used" % (name, GROUP, USE_TABLE))
    elif shared:
        inputs[USE_TABLE] = True
        # A parameter the table does not drive takes the group's own default, the master's Dynamic Parameter
        # default; the data file's stand-in values would win over it.
        driven = set(table_obj.data.attributes.keys()) if table_obj is not None and table_obj.data is not None else set()
        dropped = [key for key, attr in TABLE_DEFAULTS.items() if attr in driven and inputs.pop(key, None) is not None]
        if dropped:
            row_engine.code(ctx, "note", "curve_table_dp_default", "%s: %s left to the curve table (it drives them)"
                            % (name, " / ".join(dropped)))
    keep_dp_links(copy, inputs, table_obj if shared else None)
    set_inputs(ctx, modifier, inputs, name)
    # The object carries the material too, so the face material index the group writes resolves to it.
    mesh.materials.append(copy)
    step["spawner_parts"] = {"table": table_obj, "mesh": particle_mesh, "material": copy, "info": info}
    # A shared table object outlives this spawner: it is not keyed or tagged with it.
    return spawner, [spawner], [spawner] + ([] if shared else [table_obj]) + made


def build_cue(ctx, step, carrier, bone, frame, target, stem, suffix):
    """The spawner of one marked buff step: a child of the cue's pivot (at the bone, as a placed particle's pivot is),
    turned by the file's `frame_rotation` so the spawner's disc and swirl lie in the stream's plane, with no anchor
    path (the emitter is in local space). Returns (pivot, [spawner], [made objects]) or None (reported). The step's
    `portal_objects` is the spawner alone: the helper meshes it made are not portals."""
    from math import radians
    from . import curve_tables, effect_sources, placer
    from ..shading import black_hole
    found, item = step["spawner"], step["item"]
    quad = found.get("particle_mesh") == UNIT_QUAD
    base = "%s_%s" % (stem, found["emitter"] if found.get("lasting") else effect_sources.leaf(item["mesh"]))
    name = base + SPAWNER_SUFFIX + suffix
    group = groups(ctx).get(GROUP)
    if group is None:
        return None
    copy, info = material(ctx, step, name)
    if copy is None:
        row_engine.code(ctx, "warn", "spawner_material", "%s: the emitter's material has no template; no spawner" % name)
        return None
    particle_mesh = unit_quad() if quad else renderer_mesh(ctx, step, target, base + "_Mesh" + suffix)
    if particle_mesh is None:
        row_engine.code(ctx, "warn", "spawner_mesh", "%s: the renderer's mesh is not in the export; no spawner" % name)
        drop_material(copy)
        return None
    pivot = placer.empty(ctx, base + placer.PIVOT_SUFFIX + suffix, target)
    placer.place_on(pivot, carrier, bone, frame, step["anchor"], update=False)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    spawner = bpy.data.objects.new(name, mesh)
    spawner[placer.PLACED] = True
    spawner[SPAWNER_PROPERTY] = True
    spawner[EMITTER_PROPERTY] = found["emitter"]
    tag_placeholder(step, spawner)
    spawner[LOOP_PROPERTY] = float(found["loop"])
    spawner.visible_shadow = False
    target.objects.link(spawner)
    spawner.parent = pivot
    spawner.matrix_parent_inverse = Matrix.Identity(4)
    spawner.rotation_euler = tuple(radians(v) for v in found.get("frame_rotation") or (0.0, 0.0, 0.0))
    layout = curve_tables.find(ctx, step.get("system"), item.get("export"), step)
    table_obj = curve_table(found.get("curve_table") or [], name + TABLE_SUFFIX, target, ctx, layout)
    shared = layout is not None
    row_engine.code(ctx, "note", "curve_table", "%s: Curve Table %s%s" % (
        name, table_obj.name, " (%d rows x %d blocks; each particle takes its own block's colour)" % (
            layout["rows"], layout["blocks"]) if shared else ""))
    modifier = spawner.modifiers.new(GROUP, "NODES")
    modifier.node_group = group
    inputs = dict(found.get("inputs") or {})
    inputs.update(SCENE_INPUTS)
    inputs.update({"Particle Mesh": particle_mesh, "Curve Table": table_obj, "Material": copy,
                   "Use Local Time": True, "Local Time": 0.0, "Spawn Time": 0.0})
    # The portal route draws this renderer's plane larger (`black_hole.COVER`); here it is the mesh scale, because the
    # object's own scale would also spread the stream.
    cover = black_hole.COVER.get(effect_sources.leaf(item["mesh"])) if not found.get("lasting") else None
    if cover is not None:
        inputs["Mesh Scale"] = float(inputs.get("Mesh Scale", 1.0)) * cover
        spawner[black_hole.COVER_DONE] = cover
    if shared and USE_TABLE not in modifiers.input_identifiers(group):
        row_engine.code(ctx, "warn", "curve_table_switch_missing", "%s: %s has no %s input, so the table's channels "
                        "are not used" % (name, GROUP, USE_TABLE))
    elif shared:
        inputs[USE_TABLE] = True
        if found.get("lasting"):            # as `build`: what the table drives is left to it
            for key, attribute in TABLE_DEFAULTS.items():
                if attribute in table_obj.data.attributes:
                    inputs.pop(key, None)
    keep_dp_links(copy, inputs, table_obj if shared else None)
    set_inputs(ctx, modifier, inputs, name)
    mesh.materials.append(copy)
    step["spawner_parts"] = {"table": table_obj, "mesh": particle_mesh, "material": copy, "info": info}
    step["portal_objects"] = [spawner]
    if found.get("lasting"):
        sync_clock(spawner, ctx.scene)
        if "Seed" not in inputs:            # the same effect on another bone draws another pattern
            from zlib import crc32
            set_inputs(ctx, modifier, {"Seed": 1 + crc32(("%s %s" % (bone, found["emitter"])).encode()) % 9999}, name)
    return pivot, [spawner], [pivot, spawner] + ([] if quad else [particle_mesh]) + ([] if shared else [table_obj])


def path_window(notify, step, start, rate, end):
    """(first shown frame, end frame or None, why, last frame of the anchor path, socket or None) of a spawner."""
    from ..animation import notifies
    effect = notify["effect"]
    on, off, why = notifies.window(notify, dict(step, particle=None), start, rate)
    attached = effect.get("attachToSocket") is not False
    last = (off if off is not None else end) if attached else on
    socket = effect.get("socket")
    return on, off, why, last, None if socket in anchor_bake.NO_BONE else socket


def read_poses_steps(scene, armature, spawners, start, rate, end):
    """A job: the armature's pose on every frame the clip's spawners [(spawner, notify, step)] need, each frame
    evaluated once. Yields (frames done, frames); returns the `Poses` for `bake`."""
    from . import ue_space
    poses = anchor_bake.Poses(scene, armature, meshes_off=True)
    wanted = []
    for _spawner, notify, step in spawners:
        on, _off, _why, last, socket = path_window(notify, step, start, rate, end)
        bone = ue_space.find_bone(armature, socket) if socket is not None else None
        if socket is None or bone is not None:                    # a missing bone: `bake` reports it
            name = bone.name if bone is not None else None
            wanted += [(on + k, name) for k in range(anchor_bake.sample_count(on, last))]
    yield from poses.read_steps(wanted)
    return poses


def bake(ctx, spawner, armature, notify, step, start, rate, end, poses=None):
    """Once the armature is back in its pose: the anchor path over the notify window, and the visibility keys.
    `poses`: from `read_poses_steps`. Returns the report line, or None when the bake is refused (reported)."""
    from ..animation import notifies
    scene = ctx.scene
    effect = notify["effect"]
    on, off, why, last, socket = path_window(notify, step, start, rate, end)
    try:
        # The step's anchor: the notify's location, rotation and scale x the group's x the DataAsset's transform.
        result = anchor_bake.bake(scene, spawner, armature, socket, effect.get("location") or (0.0, 0.0, 0.0), on, last,
                                  True, local_matrix=step.get("anchor"), poses=poses)
    except anchor_bake.AnchorError as failure:
        row_engine.code(ctx, "warn", "spawner_bake", "%s: the anchor path is not baked: %s" % (spawner.name, failure))
        return None
    for warning in result.warnings:
        row_engine.code(ctx, "warn", "spawner_bake", "%s: %s" % (spawner.name, warning))
    fps = anchor_bake.fps_of(scene)
    tail = float((step["spawner"].get("inputs") or {}).get("Lifetime Max") or 0.0)
    hide = off + tail * fps if off is not None else None          # the last sparks finish their life
    rule = step["spawner"].get("rule") or {}
    if hide is None and (rule.get("meta") or {}).get("window") is not None:
        hide = end + tail * fps                    # a stream that never stops: the notify's window + Lifetime Max
    killed = stop_frame_of(step["spawner"], on, fps)
    if killed is not None:                          # `onStop: kill`: gone at the stop, not Lifetime Max later
        hide = killed if hide is None else min(hide, killed)
    parts = step.get("spawner_parts") or {}
    own_table = parts.get("table") is not None and not parts["table"].get("ww_table_source")
    notifies.key_visibility([spawner, parts["table"]] if own_table else [spawner], start, on, hide)
    mesh = parts.get("mesh")
    return ("%s: %s, %d path sample(s) %.3f-%.3f s (%s), Spawn Time %.3f s, particle mesh %s, material %s, on %.2f, off %s; "
            "replaces %d per-particle step(s), %d of them placed before" % (
                spawner.name, step["spawner"]["emitter"], result.samples, result.t0, result.t1,
                ("%s on %s" % (armature.name, socket)) if socket else "%s's origin" % armature.name, result.t0,
                mesh.name if mesh else "?", parts["material"].name if parts.get("material") else "?", on,
                ("%.2f (%s + Lifetime Max %.2f s)" % (hide, why, tail)) if hide is not None else why,
                step.get("replaces", 1), step.get("replaced_placed", 0))
            + ("; rule: %s motion%s" % (rule.get("quality"), ", ends at the emitter's stop" if killed is not None else "")
               if rule else ""))


# ---------------------------------------------------------------------- the clock of a cue's spawner

def clock_expression(loop):
    """The seconds the spawner reads while shown, as a simple expression (no Python driver, so it runs with auto-run
    off): `loop` plus the scene time folded into one loop, t - loop floor(t / loop). The schedule lists two loops, so
    the stream is already running at the first frame and repeats without a gap in its count."""
    return "%g + frame * base / fps - %g * floor(frame * base / fps / %g)" % (loop, loop, loop)


def cue_modifier(obj):
    return next((md for md in obj.modifiers if md.type == "NODES" and md.node_group is not None
                 and naming.strip_suffix(md.node_group.name) == GROUP), None)


def sync_clock(obj, scene=None):
    """A cue spawner's clock: `Use Local Time` on and `Local Time` driven by the frame while the object is shown; hidden
    (disabled in viewports and render), the driver is removed and `Local Time` is 0, so a hidden stream is not
    evaluated again on a frame change and reads no scene time. Returns True when the clock is driven afterwards, False
    when `obj` is not a cue spawner, is hidden, or its group has no local-time pair."""
    loop = obj.get(LOOP_PROPERTY)
    md = cue_modifier(obj) if loop else None
    if md is None:
        return False
    ids = modifiers.input_identifiers(md.node_group)
    if not all(n in ids for n in CLOCK_INPUTS):
        return False
    scene = scene or bpy.context.scene
    modifiers.set_input(md, ids["UseSceneTimeAge"], True)
    modifiers.set_input(md, ids["Use Local Time"], True)
    path = modifiers.input_path(md, ids["Local Time"])
    data = obj.animation_data
    found = data.drivers.find(path) if data is not None else None
    if obj.hide_viewport and obj.hide_render:
        if found is not None:
            obj.driver_remove(path)
        modifiers.set_input(md, ids["Local Time"], 0.0)
        return False
    if found is None:
        driver = obj.driver_add(path).driver
        driver.type = "SCRIPTED"
        for var_name, prop in (("fps", "render.fps"), ("base", "render.fps_base")):
            var = driver.variables.new()
            var.name, var.type = var_name, "SINGLE_PROP"
            var.targets[0].id_type = "SCENE"
            var.targets[0].id = scene
            var.targets[0].data_path = prop
        found = obj.animation_data.drivers.find(path)
    expression = clock_expression(float(loop))
    if found.driver.expression != expression:
        found.driver.expression = expression
    return True


# ---------------------------------------------------------------------- remove

def forget(obj):
    """Before a placed object goes (`placer.remove_placed`): a spawner's anchor path goes with it. True for a spawner."""
    if not obj.get(SPAWNER_PROPERTY):
        return False
    path = bpy.data.objects.get(anchor_bake.path_name(obj))
    if path is not None:
        data = path.data
        bpy.data.objects.remove(path, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
    return True


def drop_quad():
    """`PS_UnitQuad` once no spawner uses it."""
    quad = bpy.data.objects.get(QUAD)
    if quad is None:
        return False
    for obj in bpy.data.objects:
        for modifier in obj.modifiers:
            if modifier.type == "NODES" and modifier.node_group is not None \
                    and naming.strip_suffix(modifier.node_group.name) == GROUP:
                items = modifiers.input_identifiers(modifier.node_group)
                if "Particle Mesh" in items and modifiers.get_input(modifier, items["Particle Mesh"]) == quad:
                    return False
    data = quad.data
    bpy.data.objects.remove(quad, do_unlink=True)
    if data is not None and data.users == 0:
        bpy.data.meshes.remove(data)
    return True
