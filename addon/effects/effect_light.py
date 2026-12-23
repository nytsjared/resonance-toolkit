"""Placer lights from `EffectModelLight_C` DataAssets, and the effect lifetime clock they (and the DataAsset
curves of a Niagara effect) run on.

* Which lights: an `EffectModelLight_C` DataAsset a clip's notify places, when the same clip places objects of a
  master whose row carries the rule `effect_model_light` (the receivers). The light lights those objects only (light
  linking); a clip with no receiver gets no light (reported `effect_light_no_receiver`). Gameplay cues place none
  (reported `effect_light_cue`).
* The light: a Blender point light `<character>_<DataAsset>`, parented to the armature at the DataAsset's `Location`
  (cm -> m, y mirrored); `use_custom_distance` on, `cutoff_distance` = `Radius` / 100. Colour a neutral 0.5 grey (the
  scene's colours are not exported), the DataAsset's own colour kept in `ww_captured_color`. `ww_ignore` = 1, so the
  character light setup leaves it alone. Energy = the `Intensity` curve x `WATTS_PER_UNIT`, keyed over the effect's
  lifetime clock; the character colour and intensity of the DataAsset are not modelled.
* The clock (`EffectLifeTime`): `SetTime(StartTime, LoopTime, EndTime)`. It loops when StartTime < 0 or LoopTime > 0.
  While the effect plays, PassTime runs from 0; once it reaches StartTime + LoopTime it wraps back by LoopTime (to
  StartTime when LoopTime is about 0). When the effect is stopped (a state notify's end), PassTime runs on from where
  it is to StartTime + LoopTime + EndTime, and the effect ends there. A curve of the DataAsset is read at PassTime.
"""

import math

import bpy

from . import row_engine

KIND = "EffectModelLight_C"
RULE = "effect_model_light"
WATTS_PER_UNIT = 10.0                   # Blender watts per unit of the DataAsset's Intensity (a placeholder)
NEUTRAL = (0.5, 0.5, 0.5)               # the neutral scene light colour; the DataAsset's own colour is kept beside it
CAPTURED, IGNORE, OWNER = "ww_captured_color", "ww_ignore", "ww_effect_light"
NEAR_ZERO = 0.001                       # the lifetime's own threshold for a zero LoopTime
RECEIVERS_SUFFIX = "_Receivers"


# ---------------------------------------------------------------------- curves

def keys_of(field):
    """A DataAsset float field -> [(time, value, mode, arrive, leave)], or a constant [(0, value, ...)]; None when
    the field is not a number or a curve."""
    if not isinstance(field, dict):
        return None
    if field.get("bUseCurve"):
        raw = ((field.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or []
        keys = [(float(k.get("Time", 0.0)), float(k.get("Value", 0.0)), str(k.get("InterpMode") or "RCIM_Linear"),
                 float(k.get("ArriveTangent", 0.0)), float(k.get("LeaveTangent", 0.0))) for k in raw]
        if keys:
            return sorted(keys, key=lambda k: k[0])
    constant = field.get("Constant")
    return [(0.0, float(constant), "RCIM_Constant", 0.0, 0.0)] if isinstance(constant, (int, float)) else None


def user_keys(curve):
    """The extractor's `userParameters` curve [{time, value, interp, arriveTangent, leaveTangent}] -> keys."""
    modes = {"linear": "RCIM_Linear", "constant": "RCIM_Constant", "cubic": "RCIM_Cubic"}
    return sorted(((float(k["time"]), float(k["value"]), modes.get(str(k.get("interp")), "RCIM_Linear"),
                   float(k.get("arriveTangent", 0.0)), float(k.get("leaveTangent", 0.0)))
                   for k in curve if isinstance(k, dict) and "time" in k and "value" in k), key=lambda k: k[0])


def evaluate(keys, t):
    """Unreal's rich curve for unweighted keys: held before the first key and after the last."""
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for (t0, v0, mode, _a0, leave), (t1, v1, _m1, arrive, _l1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            span = t1 - t0
            if span <= 0.0:
                return v1
            u = (t - t0) / span
            if mode == "RCIM_Constant":
                return v0
            if mode == "RCIM_Cubic":
                p1, p2 = v0 + leave * span / 3.0, v1 - arrive * span / 3.0
                w = 1.0 - u
                return w * w * w * v0 + 3.0 * w * w * u * p1 + 3.0 * w * u * u * p2 + u * u * u * v1
            return v0 + (v1 - v0) * u
    return keys[-1][1]


# ---------------------------------------------------------------------- the lifetime clock

def loops(start, loop):
    return start < 0.0 or loop > 0.0


def pass_time(start, loop, end, tau, stop=None):
    """PassTime `tau` seconds after the effect starts, stopped at `stop` (seconds, None = never); None once it has
    ended."""
    def playing(t):
        if not loops(start, loop) or t < start + loop:
            return t
        if loop <= NEAR_ZERO:
            return start
        return start + math.fmod(t - start, loop)

    life = start + loop + end
    if stop is None or tau <= stop:
        p = playing(tau)
        return p if loops(start, loop) or p <= life else None
    p = playing(stop) + (tau - stop)
    return p if p <= life else None


def timeline(life, stop, rate, value, last=None):
    """[(seconds after the start, value(PassTime))] on every frame (1 / `rate`) of the effect's life, with the
    interior keys of a run of equal values dropped. `stop`: when the effect is stopped (seconds, None = never);
    `last`: the latest time worth keying for an effect that never ends (the clip's end)."""
    start, loop, end = life
    total = start + loop + end
    if stop is not None:
        at = pass_time(start, loop, end, stop)
        finish = stop + max(total - (at if at is not None else total), 0.0)
    elif loops(start, loop):
        finish = last if last is not None else max(start + loop, 0.0)
    else:
        finish = total
    times = sorted({i / rate for i in range(int(math.ceil(finish * rate)) + 1) if i / rate <= finish}
                   | {finish} | ({stop} if stop is not None and stop <= finish else set()))
    found = []
    for tau in times:
        p = pass_time(start, loop, end, tau, stop)
        found.append((tau, value(total if p is None else p)))
    out = []
    for i, (tau, v) in enumerate(found):
        before = found[i - 1][1] if i else None
        after = found[i + 1][1] if i + 1 < len(found) else None
        if i == 0 or i == len(found) - 1 or abs(v - before) > 1e-9 or abs(v - after) > 1e-9:
            out.append((tau, v))
    return out


def lifetime_of(properties):
    """(StartTime, LoopTime, EndTime) of a DataAsset's properties, a missing one read as its class default 0 (the
    export leaves a default out); None when it has none of the three."""
    start, loop, end = properties.get("StartTime"), properties.get("LoopTime"), properties.get("EndTime")
    if not any(isinstance(v, (int, float)) for v in (start, loop, end)):
        return None
    start = start if isinstance(start, (int, float)) else 0.0
    return (float(start), float(loop) if isinstance(loop, (int, float)) else 0.0,
            float(end) if isinstance(end, (int, float)) else 0.0)


# ---------------------------------------------------------------------- the DataAsset

def read(properties, package):
    """An `EffectModelLight_C` DataAsset's properties -> {name, location (cm), radius, falloff, colour, intensity
    keys, lifetime, notes}."""
    name = package.rsplit("/", 1)[-1]
    notes = []
    location = (properties.get("Location") or {})
    constant = location.get("Constant") if isinstance(location, dict) else None
    if isinstance(location, dict) and location.get("bUseCurve"):
        notes.append("%s: an animated Location is held at its constant" % name)
    xyz = [float((constant or {}).get(c, 0.0)) for c in "XYZ"]
    radius = (properties.get("Radius") or {}).get("Constant")
    falloff = (properties.get("FalloffExponent") or {}).get("Constant")
    colour = (properties.get("Color") or {}).get("Constant") or {}
    intensity = keys_of(properties.get("Intensity"))
    if intensity is None:
        notes.append("%s: no Intensity; the light stays dark" % name)
    return {"name": name, "package": package, "location": xyz,
            "radius": float(radius) if isinstance(radius, (int, float)) else None,
            "falloff": float(falloff) if isinstance(falloff, (int, float)) else None,
            "colour": [float(colour.get(c, 1.0)) for c in "RGB"] if colour else None,
            "intensity": intensity, "lifetime": lifetime_of(properties), "notes": notes}


def receivers_of(objects):
    """The objects among `objects` whose material's master row carries the rule: what the clip's lights light."""
    found = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        masters = {s.material.get("ww_master") for s in obj.material_slots if s.material is not None}
        if any(m and row_engine.has_rule(m, RULE) for m in masters):
            found.append(obj)
    return found


def build(ctx, armature, light, home, on, stop, rate, receivers, last=None):
    """The point light for one placed DataAsset, keyed from scene frame `on`; `stop` the frame the effect is stopped
    (None: never). Returns the light object."""
    from ..core import multi
    from . import placer
    character = multi.character_of(armature) or armature.name
    name = "%s_%s" % (character, light["name"])
    data = bpy.data.lights.new(name, "POINT")
    data.color = NEUTRAL
    if light["radius"] is not None:
        data.use_custom_distance = True
        data.cutoff_distance = light["radius"] / 100.0
    obj = bpy.data.objects.new(name, data)
    home.objects.link(obj)
    obj.parent = armature
    x, y, z = light["location"]
    obj.location = (x / 100.0, -y / 100.0, z / 100.0)
    obj[CAPTURED] = list(light["colour"]) if light["colour"] else []
    obj[IGNORE] = 1
    obj[OWNER] = light["package"]
    obj[placer.PLACED] = True
    obj[multi.CHARACTER_PROPERTY] = character
    keyed = key_energy(obj, light, on, stop, rate, last)
    linked = bpy.data.collections.new(name + RECEIVERS_SUFFIX)
    for receiver in receivers:
        linked.objects.link(receiver)
    obj.light_linking.receiver_collection = linked
    row_engine.code(ctx, "note", "effect_light", "%s: point light at (%g, %g, %g) cm, cutoff %s m, colour %s "
                    "(the DataAsset's %s), energy = Intensity x %g W keyed on %d frames from frame %.2f%s; lights %d "
                    "object(s) only: %s" % (
                        name, x, y, z, round(data.cutoff_distance, 4) if light["radius"] is not None else "none",
                        NEUTRAL, tuple(round(c, 6) for c in light["colour"] or ()), WATTS_PER_UNIT, keyed, on,
                        ", stopped at frame %.2f" % stop if stop is not None else ", never stopped",
                        len(receivers), ", ".join(sorted(r.name for r in receivers)[:6])))
    for note in light["notes"]:
        row_engine.code(ctx, "note", "effect_light", note)
    return obj


def key_energy(obj, light, on, stop, rate, last=None):
    """Energy keyed over the lifetime clock (LINEAR between frames). Returns the keys made."""
    data = obj.data
    keys = light["intensity"]
    if not keys:
        data.energy = 0.0
        return 0
    life = light["lifetime"] or (0.0, 0.0, 0.0)
    tau_stop = (stop - on) / rate if stop is not None else None
    tau_last = (last - on) / rate if last is not None else None
    made = 0
    if on > 0.0:
        data.energy = 0.0
        data.keyframe_insert("energy", frame=0.0)
        made += 1
    frame = value = None
    for tau, value in timeline(life, tau_stop, rate, lambda p: WATTS_PER_UNIT * max(0.0, evaluate(keys, p)), tau_last):
        frame = on + tau * rate
        data.energy = value
        data.keyframe_insert("energy", frame=frame)
        made += 1
    if frame is not None and value and (tau_stop is not None or not loops(life[0], life[1])):
        data.energy = 0.0                               # the effect has ended: the light goes off
        data.keyframe_insert("energy", frame=frame + 1.0)
        made += 1
    linear(data, hold_first=on > 0.0)
    return made


def linear(idblock, hold_first=False):
    from bpy_extras import anim_utils
    anim = idblock.animation_data
    if anim is None or anim.action is None:
        return
    bag = anim_utils.action_get_channelbag_for_slot(anim.action, anim.action_slot)
    for curve in (bag.fcurves if bag is not None else []):
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
        if hold_first and len(curve.keyframe_points):
            curve.keyframe_points[0].interpolation = "CONSTANT"     # off until the effect spawns, no ramp
