"""Ribbons drawn live by the compendium's `GN_RibbonStrip` geometry group, from a spine object of particles.

The group builds the camera-facing strip, its two UV layers and the per-vertex particle values from Scene Time, so one
object animates the ribbon's whole life. This module writes the spine and sets the group's inputs.

* **Routes** (`route`, chosen from the transforms file when the renderer is planned):
  - `spines` -- a ribbon renderer of an event-spawned emitter lists one spine per ribbon: each particle's position at
    spawn, spawn time (system age) and lifetime. A local-space emitter's spine hangs on the renderer's pivot; a
    world-space one is laid in world space, each particle moved by the pivot's transform at its spawn time.
  - `schedule` -- a world-space emitter whose spine has no length (its shape is the owner's motion) and whose particle
    list gives every particle's spawn time and spawn position: each particle at the socket's world position at its
    spawn time, plus its own spawn offset. One ribbon.
  - `owner_path` -- a world-space spawn-per-unit emitter with neither: the socket's path over the clip as a poly curve
    with `ww_time` (seconds since the system start) per point; the group lays one particle per `Spawn Spacing`.
  A local-space owner-motion trail collapses to one point in the game too: not placed, reported.
* **The spine object**: a vertex-only mesh (a poly curve for the owner path), POINT `ww_spawn_time`, `ww_lifetime`
  and `ww_ribbon`. `Age Mode` Spawn Time; `Emitter Start` = the system start on the scene clock (a notify's on frame, or
  the scene start for a cue, reported).
* **Table read**: the renderer's curve table (the object mesh renderers read, `curve_tables`), Block 0 (the
  representative particle, reported when the table has more blocks). The constants are the particle values the static
  strip would write (`simpleeffect_r.point_values`, unbound dynamic parameters per master); the table wins where it
  has the channel. `Width Source` Table when the table has `ww_lut_width` (its rows are the width in cm, so `Width` 1),
  else the constant width, else 1 cm (reported).
* **UV**: UV0 / UV1 menus, scale and offset from `uv0Settings` / `uv1Settings` (an edge mode the export does not write
  is `Locked`). A master whose UV0 is frame B (`frame_b` rows, and the `M_SimpleEffect_R` two-layer rule outside
  `ScaledUniformly`) gets `ScaledUsingRibbonSegmentLength` with Locked edges, as the static strip writes it. The group
  writes V = 1 - side; a master on neither UV rule had V = side on the static strip (reported).
* **Emitter colour factor**: a colour whose curve reads the emitter age (`atAge.atEmitterAge`) is keyed on `Emitter
  Color Factor` over the scene clock, as the ratio to its value at emitter age 0 (the file's colour is evaluated
  there). A one-value curve named for alpha drives A, a three- or four-value curve RGB(A); anything else is reported.
* **Not built, reported**: ribbon twist, facing modes other than Screen (built as Screen), custom tessellation, the
  per-particle U override, per-particle table blocks, particles that move after spawn, a truncated particle list,
  spawn-per-unit speed checks, a local-space owner path.
"""

import math

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import curve_tables, effect_sources, row_engine, ue_space
from ..core import modifiers

GROUP = "GN_RibbonStrip"
UV_LAYERS = ("UV0", "UV1")              # the group's `Store UV0` / `Store UV1` (CORNER FLOAT2)
HELPERS = ("GN_CT_Read", "GN_RibbonU")
SPINES, SCHEDULE, OWNER_PATH = "spines", "schedule", "owner_path"
SEGMENT, UNIFORM, TILED = "ScaledUsingRibbonSegmentLength", "ScaledUniformly", "TiledOverRibbonLength"
DISTRIBUTIONS = (SEGMENT, UNIFORM, TILED)
LOCKED, SMOOTH = "Locked", "SmoothTransition"
SPAWN_ATTR, LIFE_ATTR, RIBBON_ATTR, TIME_ATTR = "ww_spawn_time", "ww_lifetime", "ww_ribbon", "ww_time"
WIDTH_CHANNEL = "ww_lut_width"
COLOR_FACTOR = "Emitter Color Factor"
SCREEN = "Screen"
PROPERTY = "ww_ribbon_group"            # on the spine object: its route
UNIT_SCALE = 0.01
MOVE_TOLERANCE = 1e-3                   # cm: a table position that changes more than this over age moves the particle


# ---------------------------------------------------------------------- the route

def per_unit(emitter):
    """The emitter's spawn-per-unit settings ({spacing, speedChecks, lifetime, localSpace}), or None."""
    for row in (emitter or {}).get("spawn") or []:
        if isinstance(row, dict) and isinstance(row.get("perUnit"), dict):
            return row["perUnit"]
    return None


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def clean_spines(record):
    """The record's `spines` as [{ribbon, particles [(position cm, spawn s, lifetime s or None)]}], invalid rows out."""
    found = []
    for spine in record.get("spines") or []:
        if not isinstance(spine, dict):
            continue
        points, times = spine.get("points") or [], spine.get("times") or []
        lives = spine.get("lifetimes") if isinstance(spine.get("lifetimes"), list) else []
        rows = []
        for i, (point, time) in enumerate(zip(points, times)):
            if isinstance(point, list) and len(point) == 3 and all(number(c) for c in point) and number(time):
                life = lives[i] if i < len(lives) and number(lives[i]) else None
                rows.append(([float(c) for c in point], float(time), float(life) if life is not None else None))
        if rows:
            found.append({"ribbon": int(spine["ribbon"]) if number(spine.get("ribbon")) else len(found),
                          "particles": rows})
    return found


def schedule(emitter, export):
    """[(spawn position cm, spawn s, lifetime s or None)] from the emitter's particle list, or None when a particle has
    no spawn time or no numeric spawn position for this renderer."""
    particles = (emitter or {}).get("particles")
    listed = particles.get("list") if isinstance(particles, dict) else None
    if not listed:
        return None
    rows = []
    for particle in listed:
        if not isinstance(particle, dict) or not number(particle.get("spawnTime")):
            return None
        position = (((particle.get("renderers") or {}).get(str(export)) or {}).get("position") or {}).get("spawn")
        if not (isinstance(position, list) and len(position) == 3 and all(number(c) for c in position)):
            return None
        life = particle.get("lifetime")
        rows.append(([float(c) for c in position], float(particle["spawnTime"]), float(life) if number(life) else None))
    return rows


def route(emitter, record, has_length):
    """How the group draws this ribbon renderer: {source, spines, local, per_unit, truncated}, or None (the static
    strip, or not placed). `has_length`: the record's age spine has a length (particles laid out in emitter space)."""
    emitter = emitter or {}
    local = emitter.get("localSpace") is not False
    unit = per_unit(emitter)
    count = (emitter.get("particles") or {}).get("count") if isinstance(emitter.get("particles"), dict) else None
    truncated = bool((count or {}).get("truncated")) if isinstance(count, dict) else False
    spines = clean_spines(record)
    if spines:
        return {"source": SPINES, "spines": spines, "local": local, "per_unit": unit, "truncated": False}
    if has_length:
        return None
    spine = record.get("spine") or {}
    if spine.get("source") == "age" and not local:
        rows = schedule(emitter, record.get("export"))
        if rows:
            return {"source": SCHEDULE, "spines": [{"ribbon": 0, "particles": rows}], "local": False,
                    "per_unit": unit, "truncated": truncated}
    if unit is not None and not local and not unit.get("localSpace"):
        return {"source": OWNER_PATH, "spines": [], "local": False, "per_unit": unit, "truncated": False}
    return None


def describe(strip):
    """The report part of a group route."""
    if strip["source"] == OWNER_PATH:
        return "ribbon via %s from the socket path (spawn per unit, spacing %s cm)" % (
            GROUP, (strip.get("per_unit") or {}).get("spacing"))
    count = sum(len(s["particles"]) for s in strip["spines"])
    return "ribbon via %s, %d %s, %d particles (%s)" % (
        GROUP, len(strip["spines"]), "ribbon" if len(strip["spines"]) == 1 else "ribbons", count,
        "spines at spawn" if strip["source"] == SPINES else "the particle list along the socket path")


# ---------------------------------------------------------------------- the build

def group(ctx):
    """`GN_RibbonStrip` (with its nested groups), appended from the compendium once; None when it is not there."""
    from .masters import refraction_mp
    return refraction_mp.groups_named(ctx, (GROUP,) + HELPERS).get(GROUP)


def scene_of(ctx):
    return getattr(ctx, "scene", None) or bpy.context.scene


def fps_of(scene):
    return scene.render.fps / (scene.render.fps_base or 1.0)


def pivot_at(ctx, pivot, frames):
    """{frame: the pivot's world matrix there}, the scene put back on its frame afterwards."""
    # From the socket bone's baked pose, not one scene evaluation per frame (notifies.world_matrices_at; checked on the
    # first frame, else the old per-frame route).
    from ..animation import notifies
    return notifies.world_matrices_at(scene_of(ctx), pivot, frames)


def spine_positions(ctx, pivot, strip, start_frame, rate, timed, where):
    """[(Blender position, spawn s, lifetime s or None, ribbon)] and whether the object hangs on the pivot."""
    rows = [(p, t, life, s["ribbon"]) for s in strip["spines"] for p, t, life in s["particles"]]
    if strip["local"]:
        return [(ue_vector(p), t, life, r) for p, t, life, r in rows], True
    if not timed:
        row_engine.code(ctx, "warn", "ribbon_owner_static", "%s: a world-space ribbon placed without a timeline: every "
                        "particle at the socket's placement, so the trail has no shape" % where)
    frames = {round(start_frame + t * rate, 4) for _p, t, _l, _r in rows} if timed else set()
    matrices = pivot_at(ctx, pivot, frames) if frames else {}
    rest = pivot.matrix_world.copy()
    return [((matrices.get(round(start_frame + t * rate, 4), rest) if timed else rest) @ ue_vector(p), t, life, r)
            for p, t, life, r in rows], False


def ue_vector(v):
    return Vector((v[0], -v[1], v[2])) * ue_space.UE_SCALE


def spine_mesh(name, rows, lifetime):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(p) for p, _t, _l, _r in rows], [], [])
    for attr, kind, values, key in ((SPAWN_ATTR, "FLOAT", [t for _p, t, _l, _r in rows], "value"),
                                    (LIFE_ATTR, "FLOAT", [life if life is not None else lifetime
                                                          for _p, _t, life, _r in rows], "value"),
                                    (RIBBON_ATTR, "INT", [r for _p, _t, _l, r in rows], "value")):
        layer = mesh.attributes.new(attr, kind, "POINT")
        layer.data.foreach_set(key, np.asarray(values, np.int32 if kind == "INT" else np.float32))
    mesh.update()
    return mesh


def owner_curve(ctx, pivot, name, start_frame, rate, where):
    """The socket's world path from the system start to the scene end as a poly curve, `ww_time` per point."""
    scene = scene_of(ctx)
    end = max(int(math.ceil(start_frame)) + 1, scene.frame_end)
    frames = [start_frame] + list(range(int(math.floor(start_frame)) + 1, end + 1))
    matrices = pivot_at(ctx, pivot, frames)
    curves = bpy.data.hair_curves.new(name)
    curves.add_curves([len(frames)])
    curves.set_types(type="POLY")
    positions = [matrices[f].translation for f in frames]
    curves.position_data.foreach_set("vector", np.asarray([tuple(p) for p in positions], np.float32).reshape(-1))
    layer = curves.attributes.new(TIME_ATTR, "FLOAT", "POINT")
    layer.data.foreach_set("value", np.asarray([(f - start_frame) / rate for f in frames], np.float32))
    row_engine.code(ctx, "note", "ribbon_owner_path", "%s: the socket path over frames %.2f-%d (%d points)"
                    % (where, start_frame, end, len(frames)))
    return curves


def build(ctx, step, plan, pivot, target, name, master, offset):
    """The spine object with `GN_RibbonStrip` on it (its `Material` set later by `set_material`), linked into `target`.
    Returns (object, modifier); the modifier is None when the compendium has no group (reported)."""
    strip = plan["strip"]
    scene = scene_of(ctx)
    rate = fps_of(scene)
    spawn_frame = step.get("spawn_frame")
    timed = spawn_frame is not None
    start_frame = float(spawn_frame) if timed else float(scene.frame_start)
    lifetime = float(plan.get("lifetime") or (strip.get("per_unit") or {}).get("lifetime") or 1.0)
    def make_data():
        """(spine data, local): read the pivot over the scene clock for a world-space route."""
        if strip["source"] == OWNER_PATH:
            return (owner_curve(ctx, pivot, name, start_frame, rate, name) if timed
                    else spine_mesh(name, [], lifetime)), False
        rows, hangs = spine_positions(ctx, pivot, strip, start_frame, rate, timed, name)
        return spine_mesh(name, rows, lifetime), hangs

    local = strip["source"] != OWNER_PATH and strip["local"]
    # A world-space route reads the socket on the scene clock: a notify places its effects with the armature in the
    # rest pose, so the read waits until the pose is back (`notifies.place` runs `ctx.after_pose`).
    later = getattr(ctx, "after_pose", None)
    deferred = timed and not local and later is not None
    if deferred:
        data = bpy.data.hair_curves.new(name) if strip["source"] == OWNER_PATH else spine_mesh(name, [], lifetime)
    else:
        data, local = make_data()
    if strip["source"] == OWNER_PATH and not timed:
        row_engine.code(ctx, "warn", "ribbon_owner_static", "%s: a spawn-per-unit trail without a timeline: the "
                        "owner does not move, so the game spawns no particle; nothing is drawn" % name)
    obj = bpy.data.objects.new(name, data)
    obj[PROPERTY] = strip["source"]
    target.objects.link(obj)

    def toward_camera(data):
        # The draw-order offset, along the direction from the spine's middle to the camera at placement.
        if not offset or scene.camera is None:
            return
        if hasattr(data, "vertices"):
            points = [v.co for v in data.vertices]
        else:
            points = [Vector(p.position) for p in getattr(data, "points", [])]
        middle = sum(points, Vector()) / len(points) if points else pivot.matrix_world.translation
        towards = scene.camera.matrix_world.translation - middle
        if towards.length > 1e-9:
            obj.location = towards.normalized() * offset

    if local:
        obj.parent = pivot
        obj.matrix_parent_inverse = Matrix.Identity(4)
        from . import placer
        obj.matrix_basis = placer.camera_offset(ctx, pivot, (0.0, 0.0, 0.0), offset)
    elif not deferred:
        toward_camera(data)
    if deferred:
        def fill(obj=obj):
            old = obj.data
            new, _hangs = make_data()
            for material in old.materials:
                new.materials.append(material)
            obj.data = new
            toward_camera(new)
            if old.users == 0:
                (bpy.data.hair_curves if strip["source"] == OWNER_PATH else bpy.data.meshes).remove(old)
        later.append(fill)
    found = group(ctx)
    if found is None:
        row_engine.code(ctx, "warn", "ribbon_group_missing", "%s: %s is not in the compendium; the ribbon is not "
                        "drawn" % (name, GROUP))
        return obj, None
    modifier = obj.modifiers.new(GROUP, "NODES")
    modifier.node_group = found
    modifier.show_viewport = modifier.show_render = True
    record = plan.get("record") or {}
    lay = curve_tables.find(ctx, plan.get("system") or step.get("system"), (step.get("item") or {}).get("export"),
                            step)
    table = curve_tables.table_object(ctx, lay)[0] if lay is not None else None
    values = {"Age Mode": "Spawn Time", "Emitter Start": start_frame / rate, "Lifetime": lifetime, "Cull": True,
              "Path Mode": "Owner Path" if strip["source"] == OWNER_PATH else "Particles", "Facing": SCREEN,
              "Use Active Camera": True, "Unit Scale": UNIT_SCALE, "Table": table, "Block": 0}
    if strip["source"] == OWNER_PATH:
        values["Spawn Spacing"] = float((strip.get("per_unit") or {}).get("spacing") or 1.0)
    width = width_values(ctx, plan, lay, name)
    uv, uv_line = uv_values(ctx, record, master, name)
    menus = {k: v for k, v in dict(values, **width, **uv).items() if isinstance(v, str)}
    curve_tables.set_inputs(ctx, modifier, {k: v for k, v in dict(values, **width, **uv).items()
                                            if not isinstance(v, str)}, name)
    curve_tables.set_menus(ctx, modifier, menus, name)
    plan["group_modifier"] = modifier.name
    plan["table_lay"] = lay             # the table this step reads (a DataAsset's own one included)
    reports(ctx, plan, strip, lay, record, name)
    keyed = emitter_colour(ctx, obj, modifier, record, start_frame, rate, timed, name)
    row_engine.code(ctx, "note", "ribbon_group", "%s: %s (%s), Emitter Start %.4f s%s, Lifetime %s s, table %s, Width "
                    "%s x %s, %s%s" % (
                        name, GROUP, describe(strip), start_frame / rate,
                        "" if timed else " (the scene start: no timeline)", round(lifetime, 4),
                        table.name if table is not None else "none", width["Width"], width["Width Source"], uv_line,
                        ", Emitter Color Factor keyed" if keyed else ""))
    return obj, modifier


def set_material(ctx, obj, modifier, material, plan, master):
    """The strip's material and the table read's constants, once the renderer's copy exists."""
    if modifier is None:
        return
    lay = plan["table_lay"] if "table_lay" in plan else curve_tables.find(ctx, plan.get("system"), plan.get("export"))
    values = table_constants(ctx, plan, material, master, lay, obj.name)
    values["Material"] = material
    curve_tables.set_inputs(ctx, modifier, values, obj.name)


# ---------------------------------------------------------------------- inputs

def table_constants(ctx, plan, material, master, lay, where):
    """The table read's constants: the particle values the static strip writes, at age 0; the table's channels win."""
    from . import effect_materials
    from .masters import simpleeffect_r
    node = effect_materials.group_node(material) if material is not None else None
    probe = {"points": [None], "ages": [0.0], "attrs": plan.get("attrs") or {}, "unbound": plan.get("unbound")}
    found, missing = simpleeffect_r.point_values(probe, node, master)
    channels = (lay or {}).get("attributes") or {}
    driven = {"color": "ww_lut_color" in channels, "dynamic0": "ww_lut_dyn0" in channels,
              "dynamic1": "ww_lut_dyn1" in channels}
    still = [k for k, ok in driven.items() if not ok and ((plan.get("attrs") or {}).get(k) or (None, {}))[1]]
    if still:
        row_engine.code(ctx, "warn", "ribbon_value_static", "%s: %s change over age but are not in the curve table: "
                        "their age-0 values on every particle" % (where, ", ".join(still)))
    if missing:
        row_engine.code(ctx, "warn", "particle_value_default", "%s: %s not known from the transforms file; the copy's "
                        "socket value stands in" % (where, ", ".join(missing)))
    return {"Particle Color": tuple(found[simpleeffect_r.COLOR_ATTRIBUTE][0]), "Write Particle Color": True,
            "Color Scale": 1.0, "DP0": tuple(found["ww_DynParam0"][0]), "Write DP0": True,
            "DP1": tuple(found["ww_DynParam1"][0]), "Write DP1": True, "Write DP2": False, "Write DP3": False,
            "Life Gate": True, "Write Mat Params": False}


def width_values(ctx, plan, lay, where):
    """{Width, Width Source}: the table's width rows (cm), else the constant width, else 1 cm (reported)."""
    from . import niagara_values
    if lay is not None and WIDTH_CHANNEL in lay["attributes"]:
        return {"Width": 1.0, "Width Source": "Table"}
    width = ((plan.get("record") or {}).get("attributes") or {}).get("ribbonWidth") or {}
    value = niagara_values.constant(width)
    if value is not None and number(value[0]):
        return {"Width": float(value[0]), "Width Source": "Constant"}
    row_engine.code(ctx, "warn", "ribbon_width_runtime", "%s: the ribbon width is neither constant nor in the curve "
                    "table: 1 cm" % where)
    return {"Width": 1.0, "Width Source": "Constant"}


def settings_mode(settings, key, default):
    return str((settings or {}).get(key) or default).split("::")[-1]


def uv_set(ctx, settings, prefix, frame_b, where):
    """One UV layer's inputs from its settings; `frame_b` forces distance / length with Locked edges."""
    settings = settings if isinstance(settings, dict) else {}
    distribution = settings_mode(settings, "DistributionMode", SEGMENT)
    if distribution not in DISTRIBUTIONS:
        row_engine.code(ctx, "warn", "ribbon_uv_distribution", "%s: %s distribution %s is not built; %s"
                        % (where, prefix, distribution, SEGMENT))
        distribution = SEGMENT
    lead, trail = settings_mode(settings, "LeadingEdgeMode", LOCKED), settings_mode(settings, "TrailingEdgeMode", LOCKED)
    scale = float(((settings.get("Scale") or {}).get("X")) or 1.0) if isinstance(settings.get("Scale"), dict) else 1.0
    offset = float(((settings.get("Offset") or {}).get("X")) or 0.0) if isinstance(settings.get("Offset"), dict) else 0.0
    if frame_b and distribution != UNIFORM and distribution != TILED:
        lead = trail = LOCKED
    found = {prefix + " Distribution": distribution, prefix + " Leading Edge": lead, prefix + " Trailing Edge": trail,
             prefix + " Scale": scale, prefix + " Offset": offset}
    tiling = settings.get("TilingLength")
    if distribution == TILED:
        if number(tiling) and tiling > 0:
            found[prefix + " Tile Length"] = float(tiling)
        else:
            row_engine.code(ctx, "warn", "ribbon_uv_tiling", "%s: %s tiles over the ribbon length with no "
                            "TilingLength; the group's 100 cm" % (where, prefix))
    return found


def uv_values(ctx, record, master, where):
    """The UV0 / UV1 inputs for this master, and the report part."""
    from .masters import simpleeffect_r
    zero = record.get("uv0Settings") or {}
    one = record.get("uv1Settings") or {}
    two_sets = row_engine.two_sets(master)
    if two_sets:
        uv0 = uv_set(ctx, zero, "UV0", False, where)
    elif simpleeffect_r.two_uv(master):
        uv0 = uv_set(ctx, zero, "UV0", True, where)
    elif row_engine.frame_b(master):
        uv0 = uv_set(ctx, {}, "UV0", True, where)
    else:
        uv0 = uv_set(ctx, zero, "UV0", False, where)
        row_engine.code(ctx, "warn", "ribbon_group_v", "%s: %s is on neither ribbon UV rule: the group writes V = 1 - "
                        "side, the static strip wrote V = side" % (where, master))
    uv1 = uv_set(ctx, one, "UV1", False, where)
    if zero.get("bEnablePerParticleUOverride"):
        row_engine.code(ctx, "warn", "ribbon_u_override", "%s: the per-particle U override is not built by %s; UV0 "
                        "follows the distribution" % (where, GROUP))
    line = "UV0 %s %s / %s, UV1 %s %s / %s" % tuple(
        found[p + k] for found, p in ((uv0, "UV0"), (uv1, "UV1"))
        for k in (" Distribution", " Leading Edge", " Trailing Edge"))
    return dict(uv0, **uv1), line


# ---------------------------------------------------------------------- emitter colour

def colour_factor(entries):
    """[(emitter age s, (r, g, b, a) factor)] from `atEmitterAge` entries, or (None, why)."""
    ages, factors = None, None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        times, rows = entry.get("ages") or [], entry.get("values") or []
        if len(times) < 2 or len(times) != len(rows) or not all(number(t) for t in times):
            return None, "curve %s has no usable samples" % entry.get("curve")
        width = len(rows[0]) if isinstance(rows[0], list) else 0
        if width == 1 and "alpha" in str(entry.get("curve") or "").lower():
            slots = (3,)
        elif width in (3, 4):
            slots = tuple(range(width))
        else:
            return None, "curve %s: %d value(s), which colour channel it drives is not known" % (
                entry.get("curve"), width)
        base = rows[0]
        if any(not number(base[i]) or abs(float(base[i])) < 1e-9 for i in range(width)):
            return None, "curve %s is 0 at emitter age 0, so its ratio is not known" % entry.get("curve")
        own = np.ones((len(times), 4))
        for i, slot in enumerate(slots):
            own[:, slot] = [float(r[i]) / float(base[i]) if number(r[i]) else 1.0 for r in rows]
        if ages is None:
            ages, factors = np.asarray(times, np.float64), own
        else:
            for c in range(4):
                factors[:, c] *= np.interp(ages, np.asarray(times, np.float64), own[:, c])
    if ages is None:
        return None, "no curve"
    return [(float(a), tuple(float(v) for v in f)) for a, f in zip(ages, factors)], None


def emitter_colour(ctx, obj, modifier, record, start_frame, rate, timed, where):
    """Key `Emitter Color Factor` from the colour's emitter-age curves. True when keyed."""
    colour = ((record.get("attributes") or {}).get("color") or {})
    entries = (colour.get("atAge") or {}).get("atEmitterAge") if isinstance(colour.get("atAge"), dict) else None
    if not entries:
        return False
    samples, why = colour_factor(entries)
    if samples is None:
        row_engine.code(ctx, "warn", "ribbon_emitter_colour", "%s: the colour's emitter-age curve is not keyed: %s"
                        % (where, why))
        return False
    if not timed:
        row_engine.code(ctx, "warn", "ribbon_emitter_colour", "%s: the colour's emitter-age curve needs a timeline; "
                        "Emitter Color Factor stays 1" % where)
        return False
    ids = modifiers.input_identifiers(modifier.node_group)
    if COLOR_FACTOR not in ids:
        return False
    from .masters import base_ref
    for age, factor in samples:
        modifiers.set_input(modifier, ids[COLOR_FACTOR], factor)
        base_ref.key_input(obj, modifier, ids[COLOR_FACTOR], start_frame + age * rate)
    from . import sprites
    sprites.linear(obj)
    return True


# ---------------------------------------------------------------------- reports

def reports(ctx, plan, strip, lay, record, where):
    facing = record.get("facingMode") or SCREEN
    if str(facing).split("::")[-1] != SCREEN:
        row_engine.code(ctx, "warn", "ribbon_facing", "%s: facing %s is not built; Screen" % (where, facing))
    tessellation = record.get("tessellation") or {}
    factor = tessellation.get("factor")
    if str(tessellation.get("mode") or "").split("::")[-1] == "Custom" and number(factor) and factor > 1:
        row_engine.code(ctx, "warn", "ribbon_tessellation", "%s: custom tessellation x%s is not built; one segment "
                        "per particle" % (where, factor))
    if any("twist" in n for n in plan.get("notes") or ()):
        row_engine.code(ctx, "warn", "ribbon_twist", "%s: the ribbon twist is not built" % where)
    if lay is not None and lay["blocks"] > 1:
        row_engine.code(ctx, "note", "ribbon_block_representative", "%s: every particle reads the table's "
                        "representative block (%d particle blocks not used)" % (where, lay["blocks"] - 1))
    if lay is not None and "ww_lut_pos" in lay["attributes"]:
        rows = lay["attributes"]["ww_lut_pos"].reshape(lay["blocks"], lay["rows"], 4)[:, :, :3]
        spread = float(np.abs(rows - rows[:, :1, :]).max()) if rows.size else 0.0
        if spread > MOVE_TOLERANCE:
            row_engine.code(ctx, "warn", "ribbon_particles_move", "%s: the particles move up to %.3g cm after spawn; "
                            "the spine holds their spawn positions" % (where, spread))
    if strip.get("truncated"):
        row_engine.code(ctx, "warn", "ribbon_schedule_truncated", "%s: the particle list is cut at the extractor's "
                        "cap; the later particles are missing" % where)
    unit = strip.get("per_unit")
    if unit:
        checks = unit.get("speedChecks")
        if strip["source"] == OWNER_PATH and checks:
            row_engine.code(ctx, "warn", "ribbon_speed_checks", "%s: spawn-per-unit speed checks %s are not modelled"
                            % (where, checks))
        elif strip["source"] != OWNER_PATH:
            row_engine.code(ctx, "note", "ribbon_per_unit", "%s: the emitter also spawns per unit (%sspacing %s cm); "
                            "not modelled%s" % (where, "local space, " if unit.get("localSpace") else "",
                                                unit.get("spacing"), " (local space collapses to the socket)"
                                                if unit.get("localSpace") else ""))
    system = effect_sources.leaf(plan.get("system") or "")
    if lay is None:
        row_engine.code(ctx, "warn", "ribbon_table_missing", "%s: %s renderer %s has no curve table; the particle "
                        "values are the constants" % (where, system, plan.get("export")))
