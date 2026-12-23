"""A Niagara renderer's values from the extractor's transforms file: whether and how it is placed (scale, position,
orientation, over its age), its particle material inputs, one entry per particle of a particle list, and the
material parameters bound to Niagara variables."""

import json
import re
from types import SimpleNamespace

from mathutils import Matrix, Vector

from . import row_engine
from ..core import json_read
from . import da_hold, effect_sources, ue_space

TRANSFORMS_SUFFIX = ".niagara_transforms.json"

# The rotation into Blender: R = F . S . Q . S, F = Rz(-90) Ry(-90) in the camera frame for the two camera-facing
# modes (CameraPosition built as CameraPlane, within 3 degrees at portrait distances). With no transforms file Q is
# unknown and R = F.
TRANSFORMS_FORMAT = "wuwa.niagara_transforms"
TRANSFORMS_VERSION = 4
CAMERA_FACING = ("CameraPlane", "CameraPosition")

# The particle Color and DynamicMaterialParameters 0/1 on `NG_ES_Master` (dynamic parameter 2 has its own readers;
# 3 is read by the mesh-select master only, below).
COLOR_INPUT = "color"
PARTICLE_COLOR, PARTICLE_ALPHA = "ParticleColor", "ParticleColor A"
PARTICLE_SOCKETS = {COLOR_INPUT: (PARTICLE_COLOR, PARTICLE_ALPHA),
                    "dynamic0": ("Dyn Base Offset", "Dyn Mask Offset", "Dyn Noise Mul",
                                 "Dyn Second Offset"),
                    "dynamic1": ("Dyn Dissolve Amount", "Dyn Edge", "Dyn Dissolve Offset",
                                 "Dyn Distortion")}     # DP1.w, the distortion masters' input
UNBOUND = ("default", "unwritten")   # the attribute is not fed: renderer / material defaults
# DynamicMaterialParameter3.x, read by the mesh-select master only, on its own node (not on `NG_ES_Master`).
MESH_SELECT_INPUT, MESH_SELECT = "dynamic3", "Dyn Mesh Select"


# ---------------------------------------------------------------------- particles

def load_transforms(root, system, asset=None):
    """(the system's transforms file, a note or None). A file in another format is skipped: the renderers are then
    placed as without one. `asset`: a DataAsset's name; its sibling `<NS>.<DA>.niagara_transforms.json` (the system
    evaluated with that DataAsset's User.* overrides; it carries `userParameters`) is read when it exists; its
    `<NS>.<DA>.hold.niagara_transforms.json` (the same evaluated where the effect holds) is read first when present."""
    path, held = None, False
    if asset:
        for stem, is_hold in (("." + asset + ".hold", True), ("." + asset, False)):
            path = effect_sources.package_file(root, system, stem + TRANSFORMS_SUFFIX)
            if path is not None and path.is_file():
                held = is_hold
                break
            path = None
    if path is None:
        path = effect_sources.package_file(root, system, TRANSFORMS_SUFFIX)
    if path is None or not path.is_file():
        return None, None
    data = json_read.load(path)
    if not isinstance(data, dict) or data.get("format") != TRANSFORMS_FORMAT:
        return None, "%s%s is not a %s file, so it is skipped" % (effect_sources.leaf(system), TRANSFORMS_SUFFIX,
                                                                  TRANSFORMS_FORMAT)
    version = data.get("version")
    if not isinstance(version, int) or version < 1:
        return None, "%s%s has no version, so it is skipped" % (effect_sources.leaf(system), TRANSFORMS_SUFFIX)
    note = None
    if version > TRANSFORMS_VERSION:
        note = ("%s%s is version %d; its version-%d fields are read"
                % (effect_sources.leaf(system), TRANSFORMS_SUFFIX, version, TRANSFORMS_VERSION))
    if asset and not held and isinstance(data.get("userParameters"), dict):
        data, held_note = held_values(root, system, data)
        note = "; ".join(n for n in (note, held_note) if n) or None
    return data, note


def held_values(root, system, data):
    """A DataAsset's file with the renderers whose user parameters hold at the system defaults taken from the system
    file (`da_hold`), and a note naming what was taken and what was left."""
    path = effect_sources.package_file(root, system, TRANSFORMS_SUFFIX)
    base = json_read.load(path) if path is not None and path.is_file() else None
    if not isinstance(base, dict) or base.get("format") != TRANSFORMS_FORMAT:
        return data, None
    data, taken, left = da_hold.apply(data, base)
    parts = []
    if taken:
        parts.append("%d renderer(s) take the system's values while the effect holds (%s)" % (
            len(taken), ", ".join("%s/%s" % (t[0], t[1]) for t in taken)))
    if left:
        parts.append("%d renderer(s) keep the DataAsset's start values: %s" % (
            len(left), "; ".join("%s/%s %s" % l for l in left)))
    return data, "; ".join(parts) or None


def renderer_record(transforms, export):
    """(emitter, renderer) of the transforms file for the renderer at `export` in the system
    JSON -- by index, never by name -- or (None, None)."""
    for emitter in (transforms or {}).get("emitters") or []:
        for renderer in emitter.get("meshRenderers") or []:
            if renderer.get("export") == export:
                return emitter, renderer
    return None, None


def constant(entry):
    """A transforms-file value: its numbers when constant, else None."""
    if not isinstance(entry, dict) or not entry.get("constant"):
        return None
    value = entry.get("value")
    return [float(v) for v in value] if value and None not in value else None


def steady(entry):
    """A constant value, or one whose `atAge` spawn and every sample are the same (the extractor keeps `constant`
    for values that fold with no assumption); else None."""
    value = constant(entry)
    if value is not None:
        return value
    at = (entry or {}).get("atAge") or {}
    rows = [at.get("spawn")] + list(at.get("values") or [])
    if len(rows) < 2 or any(not r or None in r or len(r) != len(rows[0]) for r in rows):
        return None
    first = [float(v) for v in rows[0]]
    return first if all(abs(float(v) - f) < 1e-6 for r in rows for v, f in zip(r, first)) else None


def at_age(entry, chosen, normalized):
    """Without a timeline (a cue): the value at the Effect material age, the `atAge` spawn or the sample at
    that normalized age; None when it is unknown."""
    from . import effect_keys
    at = (entry or {}).get("atAge") or {}
    if chosen == effect_keys.SPAWN:
        row = at.get("spawn")
    else:
        index = next((i for i, a in enumerate(normalized) if abs(float(a) - float(chosen)) < 1e-6), None)
        rows = at.get("values") or []
        row = rows[index] if index is not None and index < len(rows) else None
    return [float(v) for v in row] if row and None not in row else None


def event_spawn(emitter):
    """The time an event-spawned emitter's one particle spawns (its one handler's one
    `spawnTimes` entry, s), else None."""
    rows = [r for r in emitter.get("spawn") or [] if r.get("mode") == "event"]
    if emitter.get("spawnMode") != "event" or len(rows) != 1 or rows[0].get("count") != 1:
        return None
    times = rows[0].get("spawnTimes")
    if not isinstance(times, list) or len(times) != 1 or not isinstance(times[0], (int, float)):
        return None
    return float(times[0])


def runtime_inputs(rows, roles):
    """The sorted inputs a non-constant value still depends on."""
    found = set()
    for row in rows or []:
        if row.get("role") in roles:
            found.update(row.get("inputs") or [])
    return sorted(found)


def over_age(entry, ages):
    """An attribute's values at the file's normalized ages: one row per age, or None.
    A constant attribute repeats its value; an `atAge` with any unknown component is None."""
    value = constant(entry)
    if value is not None:
        return [value] * len(ages)
    rows = ((entry or {}).get("atAge") or {}).get("values") or []
    if len(rows) != len(ages) or any(r is None or None in r for r in rows):
        return None
    return [[float(v) for v in row] for row in rows]


def assumed_values(ctx, transforms, system):
    """The extractor's `assumedValues` (camera 500 cm, system age 0, ...): what this system's values
    rest on, one report line per system and run."""
    rows = (transforms or {}).get("assumedValues") or []
    if getattr(ctx, "assumed_reported", None) is None:
        ctx.assumed_reported = set()
    seen = ctx.assumed_reported
    if not rows or system in seen:
        return
    seen.add(system)
    row_engine.code(ctx, "note", "assumed_values", "%s: values rest on %s" % (effect_sources.leaf(system), "; ".join(
        "%s = %s (%s)" % (r.get("name"), rounded(r.get("value")) if isinstance(r.get("value"), (list, tuple))
                          else r.get("value"), r.get("assumed")) for r in rows)))


def particle_lifetime(emitter):
    """The particle's lifetime, s: the emitter's, else the age evaluation's (v3), else None."""
    value = emitter.get("lifetime")
    if value is None:
        value = (emitter.get("evaluation") or {}).get("lifetime")
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


SURFACE_CALL = re.compile(r"^call:.*\.(GetSkinnedTriangleData\w*|RandomFilteredTriangle|RandomTriangle\w*)$")


def surface_spawn(record):
    """The renderer's position comes from a skeletal-mesh surface sample (`User.UserSkeletalMesh`'s random triangle):
    the only runtime calls its position reads are skinned-triangle calls."""
    calls = [i for i in runtime_inputs((record or {}).get("runtime"), ("position",)) if i.startswith("call:")]
    return bool(calls) and all(SURFACE_CALL.search(c) for c in calls)


def particle_plan(item, transforms, system, ages=False, age=None):
    """How one Niagara mesh renderer is placed: {placed, reason, location, rotation, scale, facing, sort, notes,
    record, keys, lifetime, burst}. `ages` (notifies): a renderer whose scale or position is not constant is placed
    with `keys` [(normalized age, location, rotation, scale)] when the version-3 file has every value over its age;
    cues have no timeline and take the values at `age`, the Effect material age."""
    plan = {"placed": True, "reason": None, "location": Vector(), "rotation": Matrix.Identity(4),
            "scale": Vector((1.0, 1.0, 1.0)), "facing": item["facing"], "sort": item["sort"],
            "notes": [], "record": None, "keys": None, "lifetime": None, "burst": False}
    if transforms is None:
        plan["notes"].append("no transforms file, so scale 1 and no rotation")
        return plan
    emitter, record = renderer_record(transforms, item["export"])
    if record is None:
        plan["notes"].append("renderer %s is not in %s's transforms file, so scale 1 and no "
                             "rotation" % (item["export"], effect_sources.leaf(system)))
        return plan
    plan["record"] = record
    plan["facing"] = record.get("facingMode") or plan["facing"]
    plan["sort"] = record.get("sortOrderHint", plan["sort"])
    plan["lifetime"] = particle_lifetime(emitter)
    plan["emitter"] = emitter.get("name")
    plan["system"] = system
    plan["burst"] = emitter.get("spawnMode") == "burst"
    plan["local_space"] = emitter.get("localSpace")
    if not emitter.get("enabled", True) or not record.get("enabled", True):
        plan.update(placed=False, reason="disabled in the system")
        return plan
    event = event_spawn(emitter)
    if event is not None:
        # One particle at its event time, dying at its lifetime like a burst particle.
        plan["event_spawn"], plan["particle_life"] = event, True
        plan["notes"].append("emitter %s spawns one particle by event at %.3f s" % (emitter.get("name"), event))
    elif emitter.get("spawnMode") not in (None, "burst"):
        plan["notes"].append("emitter %s spawns by %s: one particle stands for the stream"
                             % (emitter.get("name"), emitter.get("spawnMode")))
    if plan["facing"] not in CAMERA_FACING + ("Default",):
        plan["notes"].append("facing %s is not modelled: mesh-local rotation" % plan["facing"])
    scale, position = steady(record.get("scale")), steady(record.get("position"))
    orientation = steady(record.get("meshOrientation"))
    normalized = (transforms.get("evaluation") or {}).get("normalizedAges") or []
    if position is None and surface_spawn(record):
        # Spawned on the owner's skinned mesh (a random triangle the file cannot evaluate): placed at a point of the
        # character's body by the placer (`placer.surface_point`), the particle's own motion left out (assumed).
        plan["surface_spawn"] = True
        position = [0.0, 0.0, 0.0]
        plan["notes"].append("position: a point on the character's body (skinned-mesh spawn, %s); its motion "
                             "after spawn is not evaluated (assumed still)" % ", ".join(
                                 i for i in runtime_inputs(record.get("runtime"), ("position",))
                                 if SURFACE_CALL.search(i)))
    if (scale is None or position is None) and not ages:
        # No timeline: the values at the Effect material age.
        from . import effect_keys
        chosen = age or effect_keys.SPAWN
        found = {k: at_age(record.get(k), chosen, normalized) for k in ("scale", "position", "meshOrientation")}
        if (scale or found["scale"]) is not None and (position or found["position"]) is not None:
            plan["notes"].append("no timeline: %s at %s" % (" and ".join(
                n for n, v in (("scale", scale), ("position", position)) if v is None), effect_keys.label(chosen)))
            scale, position = scale or found["scale"], position or found["position"]
            orientation = orientation or found["meshOrientation"]
    if scale is None or position is None:
        rows = {key: over_age(record.get(key), normalized) if ages and normalized else None
                for key in ("scale", "position", "meshOrientation")}
        if plan.get("surface_spawn") and rows["position"] is None and normalized:
            rows["position"] = [list(position)] * len(normalized)
        if rows["scale"] is None or rows["position"] is None or plan["lifetime"] is None:
            plan.update(placed=False, reason="runtime %s (%s)" % (
                " and ".join(n for n, v in (("scale", scale), ("position", position))
                             if v is None),
                ", ".join(runtime_inputs(record.get("runtime"), ("scale", "position")))
                or "no inputs listed"))
            return plan
        if rows["meshOrientation"] is None and orientation is None:
            plan["notes"].append("runtime orientation, so no rotation")
        turned = rows["meshOrientation"] or [orientation] * len(normalized)
        plan["orientation"] = turned[0] if turned else None              # GN_ES_MeshFacing's quaternion
        plan["keys"] = [(age, Vector((p[0], -p[1], p[2])) * ue_space.UE_SCALE, ue_space.particle_rotation(q),
                         Vector(size))
                        for age, p, q, size in zip(normalized, rows["position"], turned,
                                                   rows["scale"])]
        plan["notes"].append("keyed over its %.2f s life at ages %s (version-3 values)"
                             % (plan["lifetime"], ", ".join("%g" % a for a in normalized)))
        _age, plan["location"], plan["rotation"], plan["scale"] = plan["keys"][0]
        return plan
    if orientation is None:
        plan["notes"].append("runtime orientation (%s), so no rotation" % ", ".join(
            runtime_inputs(record.get("runtime"), ("orientation", "meshOrientation"))))
    plan["location"] = Vector((position[0], -position[1], position[2])) * ue_space.UE_SCALE
    plan["rotation"] = ue_space.particle_rotation(orientation)
    plan["orientation"] = list(orientation) if orientation is not None else None    # for GN_ES_MeshFacing
    plan["scale"] = Vector(scale)
    return plan


def particle_inputs(record, chosen=None):
    """(values {socket: value}, [runtime lines], [systemValues / userDefaults used], series {(socket, index):
    [(age, value)]}, ages {(socket, index): {spawn, ages}}) from a version-2+ renderer, or None without
    `materialInputs` (a version-1 file). A component that is not constant but has every sample over age (version 3)
    takes its value at `chosen` (`effect_keys.SPAWN` or an age) and its samples go in `series` for keying."""
    from . import effect_keys
    chosen = chosen or effect_keys.SPAWN
    inputs = (record or {}).get("materialInputs")
    if not isinstance(inputs, dict):
        return None
    found, runtime, used, series, ages = {}, [], set(), {}, {}
    for key, sockets in PARTICLE_SOCKETS.items():
        entry = inputs.get(key) or {}
        source = entry.get("source")
        used.update(entry.get("userDefaults") or [])
        used.update(entry.get("systemValues") or [])
        if source in UNBOUND:
            # An unbound colour is white; an unbound dynamic parameter leaves the
            # material's own Dynamic Parameter defaults, which are the template's.
            if key == COLOR_INPUT:
                found.update({PARTICLE_COLOR: (1.0, 1.0, 1.0, 1.0), PARTICLE_ALPHA: 1.0})
            continue
        value = list(entry.get("value") or [None] * 4)
        at = entry.get("atAge") or {}
        rows, spawn = at.get("values") or [], at.get("spawn") or []
        targets = ([(PARTICLE_COLOR, 0), (PARTICLE_COLOR, 1), (PARTICLE_COLOR, 2),
                    (PARTICLE_ALPHA, None)] if key == COLOR_INPUT
                   else [(name, None) for name in sockets])
        missing, rgb = [], [None, None, None]
        for c, (name, index) in enumerate(targets):
            if name is None:
                continue
            v = value[c] if c < len(value) else None
            if v is None and rows:
                column = [row[c] if row is not None and c < len(row) else None for row in rows]
                first = spawn[c] if c < len(spawn) and spawn[c] is not None else column[0]
                v = effect_keys.at_choice(chosen, first, column)
                if None not in column and len(column) == len(effect_keys.AGES):
                    from . import niagara_curves
                    # The baked curve tables when they reproduce the five samples.
                    series[(name, index)] = niagara_curves.dense_series(entry, c) or list(
                        zip(effect_keys.AGES, [float(x) for x in column]))
                    ages[(name, index)] = {"spawn": first, "ages": column}
            if v is None:
                missing.append(name if index is None else "%s.%s" % (name, "rgb"[index]))
            elif index is None:
                found[name] = float(v)
            else:
                rgb[index] = float(v)
        channels = ["%s.%s" % (PARTICLE_COLOR, c) for c in "rgb"]
        if all(c in missing for c in channels):
            missing = [PARTICLE_COLOR] + [m for m in missing if m not in channels]
        if key == COLOR_INPUT and None not in rgb:
            found[PARTICLE_COLOR] = tuple(rgb) + (1.0,)
        elif key == COLOR_INPUT:
            for i in range(3):
                series.pop((PARTICLE_COLOR, i), None)
                ages.pop((PARTICLE_COLOR, i), None)
        if missing:
            attribute = entry.get("attribute") or key
            rows_ = [r for r in inputs.get("runtime") or []
                     if str(r.get("attribute", "")).split(".")[0] == attribute]
            line = "%s runtime (%s)" % (", ".join(missing), ", ".join(sorted(
                {i for r in rows_ for i in r.get("inputs") or []})) or "no inputs listed")
            for curve in entry.get("curves") or []:
                line += "; curve %s t0 %s t1 %s range %s-%s" % (
                    curve.get("call"), rounded(curve.get("t0")), rounded(curve.get("t1")),
                    rounded(curve.get("min")), rounded(curve.get("max")))
            for curve in entry.get("updateCurves") or []:
                line += "; over life %s t0 %s t1 %s" % (curve.get("call"),
                                                        rounded(curve.get("t0")),
                                                        rounded(curve.get("t1")))
            runtime.append(line)
    select = mesh_select_value(inputs.get(MESH_SELECT_INPUT), chosen)
    if select is not None:
        found[MESH_SELECT], varies = select
        if varies:
            runtime.append("%s held at %s; it changes over the particle's life (%s)" % (
                MESH_SELECT, round(found[MESH_SELECT], 6), ", ".join(str(round(v, 4)) for v in varies)))
    return found, runtime, sorted(used), series, ages


def mesh_select_value(entry, chosen):
    """(DynamicMaterialParameter3.x at the chosen age, [its samples over life] when it changes, else []), or None
    when the renderer leaves it unbound. The mesh-select master reads it; the others drop it."""
    from . import effect_keys
    if not isinstance(entry, dict) or entry.get("bindingInJson") is False or entry.get("source") in UNBOUND:
        return None
    value = (entry.get("value") or [None])[0]
    at = entry.get("atAge") or {}
    column = [row[0] if row else None for row in at.get("values") or []]
    if value is None:
        spawn = (at.get("spawn") or [None])[0]
        value = effect_keys.at_choice(chosen, spawn if spawn is not None else (column or [None])[0], column)
    if value is None:
        return None
    known = [float(v) for v in column if v is not None]
    varies = known if known and max(known) - min(known) > 1e-6 else []
    return float(value), varies


def unbound_of(record):
    """The dynamic parameters a version-2+ mesh renderer does not feed (absent, unbound
    in the JSON, or a `default` / `unwritten` source); None without `materialInputs`."""
    inputs = (record or {}).get("materialInputs")
    if not isinstance(inputs, dict):
        return None
    return sorted(key for key in ("dynamic0", "dynamic1")
                  if not isinstance(inputs.get(key), dict)
                  or inputs[key].get("bindingInJson") is False
                  or inputs[key].get("source") in UNBOUND)


def rounded(values):
    return tuple(round(float(v), 4) for v in values) if values else ()


def particle_signature(values):
    """What makes two renderers' particle values the same; '' for none."""
    if not values:
        return ""
    return json.dumps({k: rounded(v) if isinstance(v, (tuple, list)) else round(v, 5)
                       for k, v in sorted(values.items())}, sort_keys=True)


# ---------------------------------------------------------------------- every particle

RENDERER_LISTS = ("meshRenderers", "spriteRenderers", "ribbonRenderers")
# The flipbook cell is drawn fresh per placement; the file's DP2 is a single random draw, so the particle list's
# value is not used.
PARTICLE_KEEP = ("dynamic2",)


def particle_views(transforms, export, ages):
    """[(particle, transforms view)] for the renderer's emitter's version-5 `particles` list, or None (no list,
    an error, or one particle: the representative particle stands). Each view is the file with that particle's values
    and lifetime in place of the representative's. Without a timeline (`ages` false: a cue) only the particles of the
    first spawn time are taken, at their spawn values; for an emitter spawned only by one-shot events, every particle
    spawned within the first one's lifetime (they are alive together)."""
    emitter = next((e for e in (transforms or {}).get("emitters") or []
                    if any(r.get("export") == export for key in RENDERER_LISTS for r in e.get(key) or [])), None)
    block = (emitter or {}).get("particles")
    found = block.get("list") if isinstance(block, dict) else None
    if not found or len(found) < 2:
        return None
    first = min(spawn_time(p) for p in found)
    # One-shot events (transforms 5.6 `eventKind` spawn / trace: one event per source particle, e.g. Lili's flower
    # field growing outward over ~1 s): a cue's still shows every particle alive together, not only the first frame's.
    last = first
    if not ages and one_shot_events(emitter):
        lives = [p.get("lifetime") for p in found if isinstance(p.get("lifetime"), (int, float))]
        last = first + (min(lives) if lives else 0.0)
    views = []
    for particle in found:
        if not ages and spawn_time(particle) > last + 1e-6:
            continue
        values = (particle.get("renderers") or {}).get(str(export))
        if values is None:
            continue
        copy = dict(emitter)
        lifetime = particle.get("lifetime")
        if isinstance(lifetime, (int, float)) and lifetime > 0:
            copy["lifetime"] = float(lifetime)
        for key in RENDERER_LISTS:
            copy[key] = [with_particle(r, values, ages) if r.get("export") == export else r
                         for r in emitter.get(key) or []]
        view = dict(transforms)
        view["emitters"] = [copy]
        views.append((particle, view))
    return views if len(views) > 1 else None


def one_shot_events(emitter):
    """The emitter spawns only by one-shot events: every spawn row is an event row whose `eventKind` (transforms 5.6)
    is spawn or trace."""
    rows = [r for r in (emitter or {}).get("spawn") or [] if isinstance(r, dict)]
    return bool(rows) and all(r.get("mode") == "event" and r.get("eventKind") in ("spawn", "trace") for r in rows)


def with_particle(record, values, ages):
    """A renderer record carrying one particle's {attribute: {spawn, values}} in its `atAge` (and, without a timeline,
    as its constant value). The attribute is found where the record keeps it: on the record (a mesh renderer's scale,
    orientation, position), in `materialInputs`, or in a sprite / ribbon record's `attributes`."""
    # Copied down to the dictionaries written below only: the rest of the record is read, never written, and a deep
    # copy per particle cost seconds on a clip with a few thousand particles.
    record = dict(record)
    for name in ("materialInputs", "attributes"):
        if isinstance(record.get(name), dict):
            record[name] = dict(record[name])
    inputs = record.get("materialInputs") if isinstance(record.get("materialInputs"), dict) else {}
    attributes = record.get("attributes") if isinstance(record.get("attributes"), dict) else {}
    for key, sampled in values.items():
        if key in PARTICLE_KEEP or not isinstance(sampled, dict):
            continue
        holder = next((h for h in (record, inputs, attributes) if isinstance(h.get(key), dict)), None)
        if holder is None:
            continue
        entry = dict(holder[key])
        entry["atAge"] = dict(entry.get("atAge") or {}, spawn=sampled.get("spawn"), values=sampled.get("values") or [],
                              inputsLeft=[])
        spawn = sampled.get("spawn")
        if not ages and spawn is not None and None not in spawn:
            entry["value"], entry["constant"] = list(spawn), True
        elif holder is record and entry.get("constant") and spawn is not None and None not in spawn:
            # The representative's constant is not this particle's (an attribute an event script writes, e.g.
            # Lili's FlowerScale: the spawn script's 0): the particle's own value, constant only if it stays so.
            rows = sampled.get("values") or []
            if all(list(r) == list(spawn) for r in rows):
                entry["value"] = list(spawn)
            else:
                entry["value"], entry["constant"] = [None] * len(spawn), False
        holder[key] = entry
    return record


def spawn_time(particle, plan=None):
    """A version-5 list particle's spawn time, else the plan's one event-spawned particle's, else 0."""
    value = (particle or {}).get("spawnTime")
    if not isinstance(value, (int, float)) and particle is None:
        value = (plan or {}).get("event_spawn")
    return float(value) if isinstance(value, (int, float)) else 0.0


def mark_particle(plan, particle, index, count):
    """The plan of one particle of a list: its index, and a line for the report."""
    plan["particle_index"], plan["particle_count"] = index, count
    plan["particle_life"] = True            # it dies at its own lifetime, whatever the spawn mode
    plan["notes"] = [n for n in plan["notes"] if "one particle stands for the stream" not in n]
    life = particle.get("lifetime")
    plan["notes"].append("particle %d of %d (UniqueID %s, spawn %.3f s, life %s s; version-5 list)"
                         % (index + 1, count, particle.get("uniqueId"), spawn_time(particle),
                            "%.2f" % life if isinstance(life, (int, float)) else "?"))


def bound_params(ctx, entry, item, record=None):
    """Every MI parameter a Niagara renderer binds to a Niagara variable: with a version-4.2 transforms file its value
    is written (`bound_values`), else the MI's own value stays."""
    where = "%s renderer %s (%s)" % (
        effect_sources.leaf(entry.get("system") or entry["name"]), item.get("export"),
        effect_sources.leaf(item.get("material") or "") or ", ".join(effect_sources.leaf(m) for m in item.get("materials") or []))
    if record is not None and "materialParameters" in record:
        found, notes = bound_values(record)
        for name, value in sorted(found.items()):
            if isinstance(value, list) and len(value) == 1:
                value = value[0]
            row_engine.code(ctx, "note", "niagara_bound_param", "%s: %s = %s from the transforms "
                            "file" % (where, name, rounded(value) if isinstance(value, list)
                                      else round(float(value), 5)))
        for kind, message in notes:
            row_engine.code(ctx, kind, "niagara_bound_param", "%s: %s" % (where, message))
        return
    for binding in item.get("bindings") or ():
        row_engine.code(ctx, "warn", "niagara_bound_param", "%s: %s is bound to %s; the transforms "
                        "file has no value for it, so the MI's value stays"
                        % (where, binding[0], binding[1]))


def bound_values(record):
    """The renderer's Niagara-bound MI parameters from a version-4.2 transforms file: ({parameter: value}
    to write, [(report kind, message)]). `unwritten` keeps the MI's value; a value over the
    emitter's age is written at 0 s and reported (no timeline for it here)."""
    found, notes = {}, []
    for entry in (record or {}).get("materialParameters") or []:
        name = entry.get("parameter") if isinstance(entry, dict) else None
        if not name:
            continue
        value = entry.get("value")
        if entry.get("source") == "unwritten":
            notes.append(("note", "%s <- %s: no script writes it, the MI's value stays"
                                  % (name, entry.get("variable"))))
            continue
        if not entry.get("constant", True):
            at = entry.get("atAge") or {}
            times, rows = at.get("times") or [], at.get("values") or []
            value = rows[0] if rows else value
            notes.append(("warn", "%s <- %s changes over the emitter's age (%s to %s s); its value "
                                  "at 0 s is written" % (name, entry.get("variable"),
                                                         times[0] if times else "?",
                                                         times[-1] if times else "?")))
        flat = value if isinstance(value, list) else [value]
        if not flat or any(v is None for v in flat):
            notes.append(("warn", "%s <- %s: no value in the transforms file (%s), the MI's value "
                                  "stays" % (name, entry.get("variable"), entry.get("source"))))
            continue
        found[name] = [float(v) for v in flat] if isinstance(value, list) else float(value)
    return found, notes


def bound_view(bound):
    """The bound values as a JSON view `values.write_matches` reads (the map's renames too)."""
    scalars, colors = {}, {}
    for name, value in (bound or {}).items():
        if isinstance(value, list) and len(value) > 1:
            colors[name] = tuple(value) + (0.0,) * (4 - len(value))
        else:
            scalars[name] = value[0] if isinstance(value, list) else value
    for old, new in ((effect_sources.master_map().get("defaults") or {}).get("renames") or {}).items():
        if old in scalars:
            scalars.setdefault(new, scalars[old])
        if old in colors:
            colors.setdefault(new, colors[old])
    return SimpleNamespace(scalars=scalars, colors=colors, switches={}, textures={})


def bound_signature(bound):
    """What tells two renderers' bound values apart."""
    return "|bound:" + json.dumps(bound, sort_keys=True) if bound else ""


def material_bindings(properties):
    """[(MI parameter, Niagara variable)] of a renderer's `MaterialParameterBindings`."""
    found = []
    for binding in properties.get("MaterialParameterBindings") or []:
        if not isinstance(binding, dict):
            continue
        name = binding.get("MaterialParameterName")
        variable = (binding.get("NiagaraVariable") or {}).get("Name")
        if name:
            found.append((str(name), str(variable or "?")))
    return found
