"""Niagara sprite and ribbon renderers, placed on the imported character.

Read from a version-4 `<NS>.niagara_transforms.json`; older files place none.

* A sprite: `_Pivot` at the socket (as for mesh renderers) -> `_Facing` at the particle's position, turned
  to the camera (or along its velocity / alignment vector, or along a custom facing vector) -> a
  unit quad, origin at the renderer's `pivotInUV`, scaled to `spriteSize`.
* A ribbon: a strip along the file's spine (head = age 0), one width per point, its side vector
  facing the scene camera at placement.
* Material: a copy of the template **per renderer** (`WW_<MI>__<object>`), filled from the chain,
  with the sprite inputs (`UseSubUV`, `SubImageSize`, `SubImageIndex`, `System Age` 0; `UseSubUVBlend` from the
  renderer's `subImageBlend` on a row with the rule `sub_image_blend`) and the particle colour and dynamic parameters. A renderer whose master is not supported (no row, or no template) is
  drawn with the flat placeholder (`placeholder`); one without a material is not placed.
* With a timeline (notifies) the size, rotation, position and the material inputs are keyed over
  the particle's life; without one (cues) the spawn values are used.
"""

import math

import bpy
from mathutils import Matrix, Vector

from . import placeholder, placer, effect_materials, effect_sources, niagara_values, ue_space, row_engine
from .masters import simpleeffect_r
from ..core import package
from ..shading import values

SPRITE, RIBBON = "sprite", "ribbon"
KINDS = {"NiagaraSpriteRendererProperties": SPRITE, "NiagaraRibbonRendererProperties": RIBBON}
RECORDS = {SPRITE: "spriteRenderers", RIBBON: "ribbonRenderers"}
MIN_VERSION = 4
AGES = (0.0, 0.25, 0.5, 0.75, 1.0)
CAMERA_FACING = ("FaceCamera", "FaceCameraPlane", "FaceCameraPosition",
                 "FaceCameraDistanceBlend")
PLANE_FACING = "FaceCameraPlane"
# The defaults of an attribute a version-4 file leaves out (size and width have none).
DEFAULTS = {"position": [0.0, 0.0, 0.0], "velocity": [0.0, 0.0, 0.0], "spriteRotation": [0.0],
            "subImageIndex": [0.0], "color": [1.0, 1.0, 1.0, 1.0], "ribbonTwist": [0.0]}
SPRITE_ATTRIBUTES = ("position", "spriteSize", "spriteRotation", "subImageIndex", "color",
                     "dynamic0", "dynamic1")
VECTORS = {"velocity": "velocity", "align": "spriteAlignment", "facing": "spriteFacing"}
OWN_PROPERTY = "ww_own_material"    # a renderer's own copy, removed with its object
KIND_PROPERTY = "ww_kind"           # sprite / ribbon: copies are shared within a kind
SUB_UV, SUB_SIZE, SUB_INDEX, AGE = "UseSubUV", "SubImageSize", "SubImageIndex", "System Age"
# The renderer's `subImageBlend` (frame N mixed with N + 1 by frac(index)) on `NG_ES_Master`, for a row with the rule.
SUB_BLEND, RULE_SUB_BLEND = "UseSubUVBlend", "sub_image_blend"
BLEND_INSTALLER = package.OLDER_COMPENDIUM


# ---------------------------------------------------------------------- the file

def renderers(properties_by_index):
    """Sprite / ribbon renderers of a system JSON: [{kind, export, material, sort, ...}]."""
    found = []
    for index, kind, properties in properties_by_index:
        found.append({"kind": kind, "export": index, "mesh": None,
                      "material": effect_sources.norm(properties.get("Material")),
                      "materials": None, "facing": None,
                      "sort": properties.get("SortOrderHint", 0),
                      "bindings": niagara_values.material_bindings(properties)})
    return found


def record_of(transforms, export, kind):
    """(emitter, renderer) of the version-4 file for the renderer at `export`, or (None, None)."""
    for emitter in (transforms or {}).get("emitters") or []:
        for record in emitter.get(RECORDS[kind]) or []:
            if record.get("export") == export:
                return emitter, record
    return None, None


def components(entry, name=None):
    """(value per component or None, {component: [(age, value)]}): a constant, the spawn value
    of an over-age attribute (its age-0 value where the spawn one is unknown) and the keys of
    every component whose five samples are all numbers; an absent attribute's default."""
    if not isinstance(entry, dict):
        return (list(DEFAULTS[name]) if name in DEFAULTS else None), {}
    if entry.get("source") in niagara_values.UNBOUND:
        return (list(DEFAULTS[name]) if name in DEFAULTS else None), {}
    if entry.get("constant"):
        return [float(v) for v in entry.get("value") or []], {}
    at = entry.get("atAge") or {}
    rows, spawn = at.get("values") or [], at.get("spawn") or []
    if not rows:
        return None, {}
    static, keys = [], {}
    from . import niagara_curves
    for c in range(len(rows[0] or [])):
        column = [row[c] if row is not None and c < len(row) else None for row in rows]
        if len(column) == len(AGES) and None not in column:
            # The curve tables when they reproduce the five samples.
            keys[c] = niagara_curves.dense_series(entry, c) or list(zip(AGES, [float(v) for v in column]))
        first = spawn[c] if c < len(spawn) and spawn[c] is not None else column[0]
        static.append(float(first) if first is not None else None)
    return static, keys


def unbound(attributes):
    """The dynamic parameters the renderer does not feed (absent,
    unbound in the JSON (`bindingInJson` false), or a `default` / `unwritten` source)."""
    return sorted(key for key in ("dynamic0", "dynamic1")
                  if not isinstance(attributes.get(key), dict)
                  or attributes[key].get("bindingInJson") is False
                  or attributes[key].get("source") in niagara_values.UNBOUND)


def complete(entry, name=None):
    """Every component known: a constant, a default, or all five samples numbers."""
    static, keys = components(entry, name)
    if static is None or None in static:
        return False
    if not isinstance(entry, dict) or entry.get("constant") or entry.get("source") in \
            niagara_values.UNBOUND:
        return True
    return len(keys) == len(static)


def inputs_left(entry, record, role):
    left = ((entry or {}).get("atAge") or {}).get("inputsLeft") or sorted(
        {i for row in record.get("runtime") or [] if row.get("role") == role
         for i in row.get("inputs") or []})
    return ", ".join(left) or "no inputs listed"


# ---------------------------------------------------------------------- plans

def plan(item, transforms, system):
    """How one sprite or ribbon renderer is placed, in the shape the placer's mesh
    plans have: {kind, placed, reason, notes, record, lifetime, burst, sort, ...}."""
    found = {"kind": item["kind"], "placed": True, "reason": None, "notes": [], "record": None,
             "lifetime": None, "burst": False, "sort": item["sort"], "facing": None,
             "keys": None, "material": item["material"], "system": system,
             "export": item["export"]}
    if transforms is None or (transforms.get("version") or 0) < MIN_VERSION:
        found.update(placed=False, reason="needs a version %d transforms file" % MIN_VERSION)
        return found
    emitter, record = record_of(transforms, item["export"], item["kind"])
    if record is None:
        found.update(placed=False, reason="not in %s's transforms file" % effect_sources.leaf(system))
        return found
    found["record"] = record
    found["emitter"] = emitter.get("name")
    found["lifetime"] = niagara_values.particle_lifetime(dict(
        emitter, evaluation=emitter.get("particleEvaluation") or emitter.get("evaluation")))
    found["burst"] = emitter.get("spawnMode") == "burst"
    event = niagara_values.event_spawn(emitter)                 # one particle at its event time
    if event is not None:
        found["event_spawn"], found["particle_life"] = event, True
    found["sort"] = record.get("sortOrderHint", found["sort"])
    found["material"] = effect_sources.norm(record.get("material")) or item["material"]
    found["quality"] = record.get("qualityLevelMask")
    found["randoms"] = (emitter.get("particleEvaluation") or {}).get("randoms")
    found["local_space"] = emitter.get("localSpace")
    if not emitter.get("enabled", True) or not record.get("enabled", True):
        found.update(placed=False, reason="disabled in the system")
        return found
    if item["kind"] == SPRITE:
        return sprite_plan(found, record)
    return ribbon_plan(found, record, emitter)


def sprite_plan(found, record):
    attributes = record.get("attributes") or {}
    for name in ("position", "spriteSize"):
        if not complete(attributes.get(name), name):
            found.update(placed=False, reason="%s is runtime (%s)" % (
                name, inputs_left(attributes.get(name), record,
                                  "position" if name == "position" else "size")))
            return found
    alignment = record.get("alignment") or "Unaligned"
    facing = record.get("facingMode") or "FaceCamera"
    mode = "camera"
    if alignment == "VelocityAligned":
        if complete(attributes.get("velocity"), "velocity"):
            mode = "velocity"
        else:
            found["notes"].append("VelocityAligned, but the velocity is runtime: camera-facing")
    elif alignment == "CustomAlignment":
        if complete(attributes.get("spriteAlignment")):
            mode = "align"
        else:
            found["notes"].append("CustomAlignment, but the vector is runtime: camera-facing")
    if facing == "CustomFacingVector":
        if complete(attributes.get("spriteFacing")):
            mode = "facing"
        else:
            found["notes"].append("CustomFacingVector, but the vector is runtime: "
                                  "camera-facing")
    elif facing not in CAMERA_FACING:
        found["notes"].append("facing %s not modelled: camera-facing" % facing)
    if mode == "camera" and facing != PLANE_FACING:
        found["notes"].append("%s built as FaceCameraPlane" % facing)
    found.update(mode=mode, facing=facing, alignment=alignment, unbound=unbound(attributes),
                 attrs={name: components(attributes.get(name), name)
                        for name in SPRITE_ATTRIBUTES},
                 vector=(components(attributes.get(VECTORS[mode]), VECTORS[mode])[0]
                         if mode in VECTORS else None),
                 vector_keys=(components(attributes.get(VECTORS[mode]), VECTORS[mode])[1]
                              if mode in VECTORS else {}),
                 pivot=record.get("pivotInUV") or [0.5, 0.5],
                 sub_size=record.get("subImageSize") or [1.0, 1.0],
                 sub_blend=bool(record.get("subImageBlend")))
    return found


def ribbon_plan(found, record, emitter=None):
    from . import ribbon_group
    spine = record.get("spine") or {}
    points = spine.get("points") or []
    has_length = spine.get("source") == "age" and len(points) >= 2 \
        and simpleeffect_r.distances(points)[-1] >= 1e-6
    strip = ribbon_group.route(emitter, record, has_length)
    if strip is not None:
        return group_plan(found, record, strip)
    unit = ribbon_group.per_unit(emitter)
    if unit is not None:
        found["notes"].append("spawn per unit (spacing %s cm)%s: not modelled" % (
            unit.get("spacing"), ", local space: it collapses to the socket"
            if found.get("local_space") is not False or unit.get("localSpace") else ""))
    if spine.get("source") != "age" or not spine.get("points"):
        found.update(placed=False, reason="spine %s: %s%s" % (
            spine.get("source"), spine.get("note") or "",
            (" (%s)" % ", ".join(spine.get("inputs") or [])) if spine.get("inputs") else ""))
        return found
    attributes = record.get("attributes") or {}
    if not has_length:
        # Every particle at one place: a trail drawn by the owner's motion. A world-space one with a particle list
        # goes to the group above; this one is local (it collapses to the socket) or has no list.
        found.update(placed=False, reason="trail: shape from the owner's motion (the spine has no "
                                          "length)")
        found["notes"].append("local space" if found.get("local_space") is not False else "no particle list")
        return found
    width = attributes.get("ribbonWidth") or {}
    static, keys = components(width)
    if width.get("constant") and static:
        widths = [static[0]] * len(points)
    elif 0 in keys:
        # At each spine point's age (five samples, or the curve tables' denser keys).
        widths = [simpleeffect_r.at_age(keys[0], a) for a in simpleeffect_r.ages_of(len(points))]
    else:
        widths = [1.0] * len(points)
        found["notes"].append("ribbon width runtime: 1 cm")
    twist = attributes.get("ribbonTwist") or {}
    if not (twist.get("constant") and not (twist.get("value") or [0])[0]) and \
            twist.get("source") not in niagara_values.UNBOUND:
        found["notes"].append("ribbon twist not modelled")
    if record.get("uv0Settings"):
        found["notes"].append("UV settings %s not applied" % sorted(record["uv0Settings"]))
    if record.get("uv1Settings"):
        # The one-layer path writes frame B with Locked edges and the default
        # distribution; anything else is not implemented.
        found["notes"].append("UV1 settings %s not implemented: frame B written with the default "
                              "distribution" % sorted(record["uv1Settings"]))
    if found.get("local_space") is False:
        found["notes"].append("world space: in the game it also stretches with the socket's "
                              "motion; the at-rest part only")
    from .masters import ribbon_uv
    ages = ribbon_uv.particle_ages(record)              # one vertex pair per particle
    if ages is not None:
        points, widths = ribbon_uv.resample(points, widths, ages)
        found["notes"].append("%d particles (particleAges, %s)" % (
            len(ages), (record.get("particleAges") or {}).get("source")))
    found["ages"] = ages
    found.update(points=points, widths=widths, facing=record.get("facingMode") or "Screen",
                 unbound=unbound(attributes),
                 u0={"override": attributes.get("ribbonU0Override"),
                     "settings": record.get("uv0Settings") or {}},
                 attrs={"color": components(attributes.get("color"), "color"),
                        "dynamic0": components(attributes.get("dynamic0")),
                        "dynamic1": components(attributes.get("dynamic1"))})
    return found


def group_plan(found, record, strip):
    """A ribbon the `GN_RibbonStrip` group draws (`ribbon_group`): the particle values as the static strip reads them;
    `points` / `widths` are ribbon 0 at spawn, for the report and for the static strip when the group is missing."""
    from . import ribbon_group
    attributes = record.get("attributes") or {}
    twist = attributes.get("ribbonTwist") or {}
    if not (twist.get("constant") and not (twist.get("value") or [0])[0]) and \
            twist.get("source") not in niagara_values.UNBOUND:
        found["notes"].append("ribbon twist not modelled")
    first = strip["spines"][0]["particles"] if strip["spines"] else []
    width = niagara_values.constant(attributes.get("ribbonWidth") or {})
    found.update(strip=strip, points=[p for p, _t, _l in first], ages=None,
                 widths=[float(width[0]) if width and isinstance(width[0], (int, float)) else 1.0] * len(first),
                 facing=record.get("facingMode") or "Screen", unbound=unbound(attributes),
                 u0={"override": attributes.get("ribbonU0Override"), "settings": record.get("uv0Settings") or {}},
                 attrs={"color": components(attributes.get("color"), "color"),
                        "dynamic0": components(attributes.get("dynamic0")),
                        "dynamic1": components(attributes.get("dynamic1"))})
    found["notes"].append(ribbon_group.describe(strip))
    return found


# ---------------------------------------------------------------------- objects

def ue_vector(v):
    return Vector((v[0], -v[1], v[2])) * ue_space.UE_SCALE


def sprite_quad(name, pivot):
    """A unit quad in its XY plane (normal +Z), origin at the UV pivot (UE UV, V down)."""
    pu, pv = pivot
    mesh = bpy.data.meshes.new(name)
    corners = [(-pu, pv, 0.0), (1 - pu, pv, 0.0), (1 - pu, pv - 1, 0.0), (-pu, pv - 1, 0.0)]
    mesh.from_pydata(corners, [], [(0, 3, 2, 1)])
    layer = mesh.uv_layers.new(name="UV0")
    for loop, vertex in zip(mesh.polygons[0].loop_indices, mesh.polygons[0].vertices):
        x, y, _z = corners[vertex]
        layer.data[loop].uv = (x + pu, y - pv + 1)      # Blender (0, 1) = UE's top-left (0, 0)
    mesh.update()
    return bpy.data.objects.new(name, mesh)


def ribbon_strip(name, points, widths, camera_local, frame_b=False, u0=None):
    """A strip along the spine, side vector = tangent x (direction to the camera). UV0: with
    `frame_b` (the row's `ribbon.uv` `one_set_frame_b`) frame B -- U = distance from the head
    (points[0], the youngest) / length, side 0 on -Right, Blender V = 1 - side; otherwise U =
    point index / (n - 1), V = side. With `u0` (one U per point) two layers: UV0 (active render)
    = (U0, 1 - side), UV1 = frame B."""
    n = len(points)
    vertices, uvs = [], []
    travelled = [0.0]
    for a, b in zip(points, points[1:]):
        travelled.append(travelled[-1] + (b - a).length)
    for i, p in enumerate(points):
        tangent = points[min(i + 1, n - 1)] - points[max(i - 1, 0)]
        tangent = tangent.normalized() if tangent.length > 1e-9 else Vector((0.0, 0.0, 1.0))
        view = (camera_local - p) if camera_local is not None else Vector((0.0, -1.0, 0.0))
        side = tangent.cross(view.normalized() if view.length > 1e-9 else Vector((0, -1, 0)))
        side = side.normalized() if side.length > 1e-9 else Vector((1.0, 0.0, 0.0))
        half = widths[i] * ue_space.UE_SCALE * 0.5
        vertices += [p - side * half, p + side * half]
        index_u = i / (n - 1) if n > 1 else 0.0
        if u0 is not None:
            uvs += [(u0[i], 1.0), (u0[i], 0.0)]
        elif frame_b:
            u = travelled[i] / travelled[-1] if travelled[-1] > 1e-12 else index_u
            uvs += [(u, 1.0), (u, 0.0)]
        else:
            uvs += [(index_u, 0.0), (index_u, 1.0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], [(2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1)
                                    for i in range(n - 1)])
    layer = mesh.uv_layers.new(name="UV0")
    for polygon in mesh.polygons:
        for loop, vertex in zip(polygon.loop_indices, polygon.vertices):
            layer.data[loop].uv = uvs[vertex]
    if u0 is not None:
        second = mesh.uv_layers.new(name="UV1")
        for polygon in mesh.polygons:
            for loop, vertex in zip(polygon.loop_indices, polygon.vertices):
                i = vertex // 2
                u = travelled[i] / travelled[-1] if travelled[-1] > 1e-12 else i / max(n - 1, 1)
                second.data[loop].uv = (u, 1.0 - vertex % 2)
        layer.active_render = True
    mesh.update()
    return bpy.data.objects.new(name, mesh)


def key_series(obj, path, index, points):
    """`obj.<path>[index]` keyed at every (frame, value) of `points` in one write (a curve-table sprite has a key per
    frame of life on several channels: one `keyframe_insert` per key cost ~75 s on Calbrena's Burst01 prop clips).
    A later point on the same frame wins, as a repeated `keyframe_insert` would. The property is left at the last value.
    Interpolation is set by the caller (`linear`)."""
    last = key_points(obj, "OBJECT", path, index, points)
    if last is not None:
        getattr(obj, path)[index] = last


def key_points(owner, id_type, path, index, points):
    """F-curve `path`[index] of the ID `owner` (an object, a node tree) keyed at every (frame, value) of `points` in
    one write, without touching the property: no update per key (a node socket's value set sends an update through
    the file). A later point on the same frame wins. Returns the value at the last frame (None: no points)."""
    found = {}
    for frame, value in points:
        found[float(frame)] = float(value)
    if not found:
        return None
    from bpy_extras import anim_utils
    data = owner.animation_data or owner.animation_data_create()
    if data.action is None:
        action = bpy.data.actions.new(owner.name)
        data.action = action
    if data.action_slot is None:
        data.action_slot = data.action.slots.new(id_type=id_type, name=owner.name)
    bag = anim_utils.action_ensure_channelbag_for_slot(data.action, data.action_slot)
    curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
    items = sorted(found.items())
    points_ = curve.keyframe_points
    if len(points_):                        # merge with keys already there (none on a fresh sprite)
        old = [0.0] * (2 * len(points_))
        points_.foreach_get("co", old)
        merged = dict(zip(old[0::2], old[1::2]))
        merged.update(found)
        items = sorted(merged.items())
        points_.clear()
    points_.add(len(items))
    coords = [c for pair in items for c in pair]
    points_.foreach_set("co", coords)
    points_.foreach_set("handle_left", coords)
    points_.foreach_set("handle_right", coords)
    curve.update()
    return items[-1][1]


def linear(obj, constant_paths=()):
    """Linear interpolation on an object's (or node tree's) transform / value keys; the
    paths in `constant_paths` constant (a sub-image cell does not blend). Socket paths name
    the input by index, so the caller resolves them."""
    data = obj.animation_data
    if data is None or data.action is None:
        return
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    for curve in (bag.fcurves if bag is not None else []):
        if curve.data_path.startswith("hide"):
            continue
        constant = curve.data_path in constant_paths
        for point in curve.keyframe_points:
            point.interpolation = "CONSTANT" if constant else "LINEAR"


# Sprite attributes the curve tables carry ({attribute: table channel}).
TABLE_KEYS = {"position": "ww_lut_pos", "spriteSize": "ww_lut_size", "spriteRotation": "ww_lut_spin",
              "color": "ww_lut_color", "dynamic0": "ww_lut_dyn0", "dynamic1": "ww_lut_dyn1"}
TABLE_TOLERANCE = 1e-3          # relative: the table must reproduce the five sampled values


def keyed_ages(plan, fps):
    """One normalized age per scene frame of the particle's life (at least the five samples' spacing)."""
    life = float(plan.get("lifetime") or 0.0)
    count = max(4, int(math.ceil(life * fps))) if life > 0 else 4
    return [i / count for i in range(count + 1)]


def table_keys(ctx, step, plan, where):
    """Key a sprite's attributes over age from its particle's curve-table block (one key per frame of life), in place
    of the five samples; a table that does not reproduce the samples is reported and left out."""
    import numpy as np
    from . import curve_tables
    lay = curve_tables.find(ctx, step.get("system"), step["item"].get("export"), step)
    if lay is None:
        return False
    block, _life, _spawn = curve_tables.block_of(lay, step)
    if step.get("particle_index") is not None and not block:
        row_engine.code(ctx, "warn", "sprite_table_block", "%s: particle UniqueID %s is not in the curve table; its "
                        "five samples stand" % (where, step.get("particle_uid")))
        return False
    rows = lay["rows"]
    grid = np.linspace(0.0, 1.0, rows)
    scene = getattr(ctx, "scene", None) or bpy.context.scene
    ages = keyed_ages(plan, scene.render.fps / (scene.render.fps_base or 1.0))
    used = []
    for name, channel in TABLE_KEYS.items():
        table = lay["attributes"].get(channel)
        static, keys = plan["attrs"].get(name) or (None, {})
        if table is None or not keys:
            continue
        block_rows = table[block * rows:(block + 1) * rows].astype(np.float64)
        dense = {}
        for c, samples in keys.items():
            got = {round(a, 6): v for a, v in samples}
            for age in AGES:
                want = got.get(round(age, 6))
                have = float(np.interp(age, grid, block_rows[:, c]))
                if want is not None and abs(have - want) > TABLE_TOLERANCE * max(1.0, abs(want)):
                    row_engine.code(ctx, "warn", "sprite_table_mismatch", "%s: the curve table's %s does not match "
                                    "the transforms file at age %g (%g, file %g); its five samples stand"
                                    % (where, name, age, have, want))
                    dense = None
                    break
            if dense is None:
                break
            dense[c] = [(a, float(np.interp(a, grid, block_rows[:, c]))) for a in ages]
        if dense:
            plan["attrs"][name] = (static, dense)
            used.append(name)
    if used:
        plan["notes"].append("%s keyed every frame of its life from the curve table (block %d)"
                             % (" / ".join(used), block))
    return bool(used)


def emitter_factor(ctx, step, plan, where):
    """A colour whose curve reads the emitter's age (`atAge.atEmitterAge`) on a copy built from the representative
    particle: its keys times the curve's ratio to emitter age 0 at the particle's emitter age (its spawn time + its
    age). A copy built from the particle list (version 5.5) already has it in its values."""
    if step.get("particle_index") is not None:
        return False
    entry = ((plan.get("record") or {}).get("attributes") or {}).get("color") or {}
    entries = (entry.get("atAge") or {}).get("atEmitterAge") if isinstance(entry.get("atAge"), dict) else None
    static, keys = plan["attrs"].get("color") or (None, {})
    if not entries or not keys:
        return False
    from . import ribbon_group
    samples, why = ribbon_group.colour_factor(entries)
    if samples is None:
        row_engine.code(ctx, "warn", "sprite_emitter_colour", "%s: the colour's emitter-age curve is not applied: %s"
                        % (where, why))
        return False
    import numpy as np
    times = np.asarray([t for t, _f in samples])
    life = float(plan.get("lifetime") or 0.0)
    spawn = float(step.get("particle_spawn") or 0.0)
    for c in list(keys):
        factors = np.asarray([f[c] for _t, f in samples])
        keys[c] = [(a, v * float(np.interp(spawn + a * life, times, factors))) for a, v in keys[c]]
    plan["notes"].append("colour times its emitter-age curve")
    return True


def build(ctx, step, carrier, bone, frame, target, stem, suffix, keyed=None, offset=0.0):
    """Build one sprite or ribbon. Returns (attached, [the quad or strip], made)."""
    plan = step["particle"]
    name = "%s_%s%s_%s" % (stem, "S" if plan["kind"] == SPRITE else "R", step["item"]["export"],
                           plan.get("emitter") or "")
    if step.get("particle_index") is not None:
        name += "_P%02d" % step["particle_index"]          # one quad per particle
    pivot = placer.empty(ctx, name + placer.PIVOT_SUFFIX + suffix, target)
    placer.place_on(pivot, carrier, bone, frame, step["anchor"], update=False)     # updated by the caller
    made = [pivot]
    if plan["kind"] == SPRITE:
        if keyed is not None:
            table_keys(ctx, step, plan, name + suffix)
            emitter_factor(ctx, step, plan, name + suffix)
        obj, facing = build_sprite(ctx, plan, pivot, target, name, suffix, keyed)
        made.append(facing)
        obj.location.z = offset              # draw-order offset: the quad faces the camera along +Z
    else:
        bpy.context.view_layer.update()
        info = ctx.placer.materials.get(plan["material"]) if plan.get("material") else None
        master = info.master if info is not None else None
        drawn = group_strip(ctx, step, plan, pivot, target, name + suffix, master, offset)
        if drawn is not None:
            return finish_group(ctx, step, plan, drawn, made, keyed, master)
    if plan["kind"] != SPRITE:
        camera = ctx.scene.camera
        camera_local = (pivot.matrix_world.inverted() @ camera.matrix_world.translation
                        if camera is not None else None)
        u0 = None
        if simpleeffect_r.two_uv(master) or row_engine.two_sets(master):
            # UV0 from the U0 override (or the distance forms), UV1 frame B; a `two_sets` row's
            # UV0 is frame A where the distribution allows it.
            from .masters import ribbon_uv
            found = ribbon_uv.frame_a(plan) if row_engine.two_sets(master) else None
            if row_engine.two_sets(master) and found is None:
                row_engine.code(ctx, "warn", "frame_a_not_built", "%s: frame A is built for %s without a "
                                "per-particle U override and with particle ages only; the U0 values stand"
                                % (name + suffix, ribbon_uv.SEGMENT))
            u0, level, tag, message = found or simpleeffect_r.u0_values(plan)
            from .masters import advancedeffect_r
            if tag == "u0_frame_b" and master == advancedeffect_r.MASTER:
                level = "note"          # M_AdvancedEffect_R's own UV0 (distance / length), not a fallback
            plan["notes"] = [n for n in plan["notes"] if not n.startswith("UV settings")]
            row_engine.code(ctx, level, tag, "%s: %s" % (name + suffix, message))
        obj = ribbon_strip(name + suffix, [ue_vector(p) for p in plan["points"]],
                           plan["widths"], camera_local, row_engine.frame_b(master), u0)
        if master in simpleeffect_r.SHADOW_OFF:
            obj.visible_shadow = False
        obj[placer.PLACED] = True
        target.objects.link(obj)
        obj.parent = pivot
        obj.matrix_parent_inverse = Matrix.Identity(4)
        # The draw-order offset, along the direction to the camera at placement.
        obj.matrix_basis = placer.camera_offset(ctx, pivot, (0.0, 0.0, 0.0), offset)
    made.append(obj)
    obj["ww_renderer"] = "%s_%s" % (effect_sources.leaf(step["system"]), step["item"]["export"])
    if plan.get(placeholder.KEY):
        copy = placeholder.apply(obj, plan[placeholder.KEY])        # its master not supported, flat
    else:
        copy = material(ctx, plan, obj, keyed)
        from .masters import distortion_mp
        distortion_mp.relocate(ctx, obj, target)                   # an M_Distortion ribbon: `Distortion` only
    if plan.get("per_vertex"):
        simpleeffect_r.write_attributes(ctx, plan, obj, copy)
    return pivot, [obj], made


def group_strip(ctx, step, plan, pivot, target, name, master, offset):
    """(spine object, modifier) for a ribbon the group draws, or None for the static strip: no group route, or the
    compendium lacks the group and ribbon 0 at spawn has a length (reported)."""
    if not plan.get("strip"):
        return None
    from . import ribbon_group
    points = plan.get("points") or []
    if ribbon_group.group(ctx) is None and len(points) >= 2 and simpleeffect_r.distances(points)[-1] >= 1e-6:
        row_engine.code(ctx, "warn", "ribbon_group_missing", "%s: %s is not in the compendium; the static strip of "
                        "ribbon 0 at spawn stands" % (name, ribbon_group.GROUP))
        return None
    return ribbon_group.build(ctx, step, plan, pivot, target, name, master, offset)


def finish_group(ctx, step, plan, drawn, made, keyed, master):
    """The group's spine object: its material copy, then the group's `Material` and table constants."""
    from . import ribbon_group
    obj, modifier = drawn
    pivot = made[0]
    if master in simpleeffect_r.SHADOW_OFF:
        obj.visible_shadow = False
    obj[placer.PLACED] = True
    made.append(obj)
    obj["ww_renderer"] = "%s_%s" % (effect_sources.leaf(step["system"]), step["item"]["export"])
    if plan.get(placeholder.KEY):
        copy = placeholder.apply(obj, plan[placeholder.KEY])        # its master not supported, flat
    else:
        copy = material(ctx, plan, obj, keyed)
        from .masters import distortion_mp
        distortion_mp.relocate(ctx, obj, obj.users_collection[0] if obj.users_collection else None)
    if copy is None and obj.data.materials:
        copy = obj.data.materials[0]
    ribbon_group.set_material(ctx, obj, modifier, copy, plan, master)
    return pivot, [obj], made


def build_sprite(ctx, plan, pivot, target, name, suffix, keyed):
    attrs = plan["attrs"]
    facing = placer.empty(ctx, name + placer.FACING_SUFFIX + suffix, target)
    facing.parent = pivot
    facing.matrix_parent_inverse = Matrix.Identity(4)
    facing.location = ue_vector(attrs["position"][0])
    camera = ctx.scene.camera
    if plan["mode"] == "camera":
        placer.face_camera(ctx, facing)
    else:
        vector = ue_vector(plan["vector"])
        vector = vector if vector.length > 1e-9 else Vector((0.0, 0.0, 1.0))
        facing.rotation_mode = "QUATERNION"
        if plan["mode"] in ("velocity", "align"):
            # The texture's top (+Y) along the vector, turned about it toward the camera.
            facing.rotation_quaternion = vector.to_track_quat("Y", "Z")
            vector_keys = plan.get("vector_keys") or {}
            if keyed is not None and all(c in vector_keys for c in range(3)) \
                    and len({tuple(a for a, _v in vector_keys[c]) for c in range(3)}) == 1:
                # Along the vector at every keyed age (UE aligns it every frame), not only at spawn.
                previous = None
                turns = {c: [] for c in range(4)}
                for i, (age, _v) in enumerate(vector_keys[0]):
                    turned = ue_vector([vector_keys[c][i][1] for c in range(3)])
                    if turned.length <= 1e-9:
                        continue
                    quaternion = turned.to_track_quat("Y", "Z")
                    if previous is not None and quaternion.dot(previous) < 0.0:
                        quaternion.negate()
                    previous = quaternion
                    for c in range(4):
                        turns[c].append((keyed(age), quaternion[c]))
                for c in range(4):
                    key_series(facing, "rotation_quaternion", c, turns[c])
            track = facing.constraints.new("LOCKED_TRACK")
            track.name = placer.COPY_CAMERA
            track.target, track.lock_axis, track.track_axis = camera, "LOCK_Y", "TRACK_Z"
        else:
            facing.rotation_quaternion = vector.to_track_quat("Z", "Y")
    quad = sprite_quad(name + suffix, plan["pivot"])
    quad[placer.PLACED] = True
    target.objects.link(quad)
    quad.parent = facing
    quad.matrix_parent_inverse = Matrix.Identity(4)
    size = attrs["spriteSize"][0]
    rotation = (attrs["spriteRotation"][0] or [0.0])[0] or 0.0
    quad.scale = (size[0] * ue_space.UE_SCALE, size[1] * ue_space.UE_SCALE, 1.0)
    # **Sign unverified**: UE rotates in screen space; the known sprites use 180, where the sign makes no difference.
    quad.rotation_euler = (0.0, 0.0, -math.radians(rotation))
    if keyed is not None:
        for c, samples in attrs["spriteSize"][1].items():
            key_series(quad, "scale", c, [(keyed(age), v * ue_space.UE_SCALE) for age, v in samples])
        key_series(quad, "rotation_euler", 2,
                   [(keyed(age), -math.radians(v)) for age, v in attrs["spriteRotation"][1].get(0, [])])
        for c, samples in attrs["position"][1].items():
            key_series(facing, "location", c,
                       [(keyed(age), (-v if c == 1 else v) * ue_space.UE_SCALE) for age, v in samples])
        linear(quad)
        linear(facing)
    return quad, facing


# ---------------------------------------------------------------------- material

def ready(ctx, plan):
    """None when the renderer's material can be built (its master has a template), else why not.
    The placer draws a renderer whose master has no template (distortion sprites among them) with the flat
    placeholder."""
    info = ctx.placer.materials.get(plan["material"]) if plan["material"] else None
    if info is None:
        return "no material"
    if not effect_sources.filled(info.status) or ctx.placer.templates.get(info.template) is None:
        return "master %s has no template yet (%s)" % (info.master or "unknown", info.status)
    return None


def sprite_values(plan, chosen):
    """The renderer's inputs at the chosen age ({socket: value}), the series to
    key ({(socket, index): [(age, value)]}) and what the remove operator needs ({(socket,
    index): {spawn, ages}})."""
    from . import effect_keys
    attrs = plan["attrs"]
    found, series, ages = {}, {}, {}

    def component(name, comp, c, socket, index):
        static, keys = comp
        spawn = static[c] if static and c < len(static) else None
        column = [v for _a, v in keys[c]] if c in keys else None
        value = effect_keys.at_choice(chosen, spawn, column)
        if c in keys:
            series[(socket, index)] = keys[c]
            ages[(socket, index)] = {"spawn": spawn, "ages": column}
        return value

    if plan["kind"] == SPRITE:
        sx, sy = plan["sub_size"]
        found[SUB_UV] = (sx, sy) != (1.0, 1.0)
        found[SUB_SIZE] = (sx, sy, 0.0)
        cell = component("subImageIndex", attrs["subImageIndex"], 0, SUB_INDEX, None)
        if cell is not None:
            found[SUB_INDEX] = cell
        found[AGE] = 0.0
    rgb = [component("color", attrs["color"], c, niagara_values.PARTICLE_COLOR, c) for c in range(3)]
    if None not in rgb and attrs["color"][0]:
        found[niagara_values.PARTICLE_COLOR] = tuple(rgb) + (1.0,)
    else:
        for c in range(3):
            series.pop((niagara_values.PARTICLE_COLOR, c), None)
            ages.pop((niagara_values.PARTICLE_COLOR, c), None)
    if attrs["color"][0]:
        alpha = component("color", attrs["color"], 3, niagara_values.PARTICLE_ALPHA, None)
        if alpha is not None:
            found[niagara_values.PARTICLE_ALPHA] = alpha
    for key in ("dynamic0", "dynamic1"):
        for c, socket_name in enumerate(niagara_values.PARTICLE_SOCKETS[key]):
            if socket_name and attrs[key][0] is not None:
                v = component(key, attrs[key], c, socket_name, None)
                if v is not None:
                    found[socket_name] = v
    return found, series, ages


def sub_image_note(ctx, plan, found, mi):
    """Report a sub-image grid's index: the index the file gives is used and reported unverified
    (whether the game's is fixed or random per particle is not known, so it can differ from the
    file's); no index at all is reported."""
    if plan["kind"] != SPRITE or not found.get(SUB_UV):
        return None
    where = "%s renderer %s (%s)" % (effect_sources.leaf(plan.get("system") or ""), plan.get("export"),
                                     effect_sources.leaf(mi))
    if SUB_INDEX not in found:
        row_engine.code(ctx, "warn", "subimage_index_unknown", "%s: a %s sub-image grid but no index "
                        "in the transforms file, so SubImageIndex keeps the template's"
                        % (where, " x ".join("%g" % v for v in found[SUB_SIZE][:2])))
        return "unknown"
    row_engine.code(ctx, "note", "subimage_index_unverified", "%s: SubImageIndex %g from the "
                    "transforms file; whether the game's index is fixed or random per particle is "
                    "not known" % (where, found[SUB_INDEX]))
    return "unverified"


def sub_image_blend(plan, found, master):
    """The renderer's `subImageBlend` -> `UseSubUVBlend` on a row with the rule `sub_image_blend`, only with the
    sub-image grid on (`UseSubUV`); any other master notes it as not modelled. Returns True when written."""
    if plan["kind"] != SPRITE or not plan.get("sub_blend") or not found.get(SUB_UV):
        return False
    if not row_engine.has_rule(master, RULE_SUB_BLEND):
        note = "sub-image blending not modelled for %s" % (master or "this master")
        if note not in plan["notes"]:
            plan["notes"].append(note)
        return False
    found[SUB_BLEND] = True
    return True


def material(ctx, plan, obj, keyed):
    """The renderer's material: with **Animate effect materials** and a
    timeline, its own copy with its inputs keyed over age; otherwise one value per input (at
    the chosen age) and a copy shared by every renderer of that MI with those values."""
    from . import effect_keys
    info = ctx.placer.materials[plan["material"]]
    chosen = effect_keys.choice(ctx)
    found, series, ages = sprite_values(plan, chosen)
    from .masters import ray_s
    age = ray_s.system_age(ctx, info.master, keyed)
    if age is not None and plan["kind"] == SPRITE:
        found[AGE] = age            # M_Ray_S: the system age at Scene Time 0, never keyed
    sub_image_note(ctx, plan, found, info.name)
    sub_image_blend(plan, found, info.master)
    plan["per_vertex"] = simpleeffect_r.per_vertex(info.master, plan["kind"])
    if plan["per_vertex"]:
        found, series, ages = {}, {}, {}        # in the strip's point attributes
    animated = keyed is not None and bool(series) and effect_keys.animate(ctx)
    colour = {k: v for k, v in series.items()
              if k[0] in (niagara_values.PARTICLE_COLOR, niagara_values.PARTICLE_ALPHA)}
    if keyed is not None and not animated and plan["kind"] == SPRITE and colour:
        # A sprite on a timeline fades as its particle does: its colour and alpha are keyed on its own copy whatever
        # Animate effect materials says (that option still decides every other input).
        series, ages = colour, {k: ages[k] for k in colour if k in ages}
        animated = True
        plan["notes"].append("colour keyed over age; the other inputs at %s" % effect_keys.label(chosen))
    bound = niagara_values.bound_values(plan.get("record"))[0]
    signature = niagara_values.particle_signature(found) + niagara_values.bound_signature(bound)
    obj[OWN_PROPERTY] = True
    if not animated:
        # A ribbon's copy is its own (its UV inputs differ, `ribbon.force`): shared by kind.
        shared = next((m for m in bpy.data.materials if m.get(effect_materials.MI_PROPERTY) == info.name
                       and m.get(OWN_PROPERTY) and not m.get(effect_keys.KEYED)
                       and m.get(KIND_PROPERTY) == plan["kind"]
                       and m.get(effect_materials.PARTICLE_PROPERTY) == signature), None)
        if shared is not None:
            obj.data.materials.append(shared)
            ray_s.dp2(ctx, shared, obj, plan, info.master, shared.name)    # the quad's own attribute
            plan["sockets"] = sorted(found)
            plan["material_age"] = chosen
            return shared
    template = ctx.placer.templates[info.template]

    def prepare(copy):
        copy.name = "%s%s__%s" % (effect_materials.MATERIAL_PREFIX, info.name, obj.name)
        copy.use_fake_user = False
        if "ww_appended" in copy:
            del copy["ww_appended"]
        copy[effect_materials.MI_PROPERTY] = info.name
        copy["ww_master"], copy["ww_master_status"] = info.master, info.status
        copy[OWN_PROPERTY] = True
        copy[KIND_PROPERTY] = plan["kind"]
        copy[effect_materials.PARTICLE_PROPERTY] = signature
    copy = effect_materials.filled_copy(ctx, template, info, obj, plan["kind"], prepare)
    effect_materials.apply_bound(ctx, copy, bound, info.master, plan["kind"])
    obj.data.materials.append(copy)
    from .masters import distortion_mp
    if distortion_mp.handles(info.master):
        # A distortion ribbon: its colour binding's values on FX, no particle node.
        plan["sockets"] = distortion_mp.write_particles(ctx, copy, found)
        plan["material_age"] = chosen
        return copy
    node = effect_materials.group_node(copy)
    if node is None:
        return copy
    if plan["per_vertex"]:
        simpleeffect_r.link_inputs(ctx, copy, copy.name)
    # The renderer's unbound dynamic parameters and the master's particle rules, per master.
    row_engine.unbound_inputs(ctx, node, info.master, plan.get("unbound"), plan["kind"],
                              copy.name)
    row_engine.particle_rules(node, info.master, plan["kind"], found, series, ages)
    row_engine.force(ctx, node, info.master, plan["kind"], copy.name)   # last, over the particles
    written = []
    for name, value in sorted(found.items()):
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            values.set_socket(socket, value)
            written.append(name)
    if found.get(SUB_BLEND) and SUB_BLEND not in node.inputs:
        row_engine.code(ctx, "warn", "subuv_blend_unpatched", "%s: the renderer blends sub-images, but %s has no %s; "
                        "drawn without the blend (%s)"
                        % (copy.name, node.node_tree.name, SUB_BLEND, BLEND_INSTALLER))
    plan["sockets"] = written
    plan["material_age"] = chosen
    ray_s.dp2(ctx, copy, obj, plan, info.master, copy.name)        # a bound DP2
    if animated:
        plan["keyed_sockets"] = effect_keys.key_sockets(copy, node, series, keyed)
        effect_keys.store(copy, ages)
    return copy


# ---------------------------------------------------------------------- report

def describe(plan):
    """The report's parts for one sprite or ribbon."""
    if not plan["placed"]:
        return ["not placed, %s" % plan["reason"]] + plan["notes"]
    parts = []
    if plan["kind"] == SPRITE:
        attrs = plan["attrs"]
        parts.append("sprite, %s-facing, size %s cm at %s cm (spawn)" % (
            {"camera": "camera", "velocity": "velocity", "align": "alignment",
             "facing": "vector"}[plan["mode"]], niagara_values.rounded(attrs["spriteSize"][0]),
            niagara_values.rounded(attrs["position"][0])))
        keyed = sorted(k for k, (_s, ks) in attrs.items() if ks)
        if keyed:
            parts.append("over age: %s" % ", ".join(keyed))
    elif plan.get("strip"):
        parts.append("ribbon, %s" % ("live (%s)" % plan["group_modifier"] if plan.get("group_modifier")
                                     else "not drawn by the group"))
    else:
        parts.append("ribbon, %d spine points, widths %s cm" % (
            len(plan["points"]), niagara_values.rounded(plan["widths"])))
    if plan.get("per_vertex"):
        parts.append("particle values per vertex")
    if plan.get("sockets"):
        parts.append("inputs %s" % ", ".join(plan["sockets"]))
    if plan.get("keyed_sockets"):
        parts.append("keyed %s" % ", ".join(plan["keyed_sockets"]))
    elif plan.get("material_age"):
        from . import effect_keys
        parts.append("material inputs at %s" % effect_keys.label(plan["material_age"]))
    if plan.get("quality") is not None:
        parts.append("qualityLevelMask %s" % plan["quality"])
    if plan.get("randoms"):
        parts.append("randoms %s" % plan["randoms"])
    return parts + plan["notes"]
