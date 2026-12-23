"""The spawner inputs of a scene effect's mesh emitter, read from the system's transforms file.

A map's effect actors (fountains, waterfalls, bubbles) are Niagara systems. `convert` turns one mesh renderer of one
emitter into the input set `GN_ParticleSpawn` takes (names as in `data/particle_spawn.json`), or says why it cannot.
Nothing here needs Blender: the planner that places the objects (`maps/map_effects.py`) calls it with the emitter
record read from `<system>.niagara_transforms.json`.

What is read from the file: the burst count and time, the rate (a constant, or the spacing of the listed spawn times
when the file only holds a curve), the loop, the lifetime range, the particle's place and size (a constant, a size
curve over age, or a box fitted to the listed positions), the particle's own colour and dynamic parameters (left in
the record for the material fill). What is refused, with the reason: motion (speed, drag, forces), a spawn along a
curve of the emitter's age that the list does not carry, a mesh turned over time, ribbons and sprites, events.

An emitter that is played once (`behavior` "once") repeats on the system's loop unless `repeat_once` is False: a
standing fountain keeps running.
"""

import math

LOOPS = 2                      # loops the schedule lists (the clock folds into one loop; the last particles of the
                               # previous loop are still alive in the next)
MAX_PARTICLES = 4096
DEFAULT_BUDGET = 64            # particles one emitter lists before the cap is raised on purpose
TIME_TOLERANCE = 1e-3
POSITION_TOLERANCE = 2.0       # cm, a listed position against the fitted shape


class Refused(Exception):
    """The emitter cannot be converted; the message says why."""


def _flip(vector):
    """A UE (x, y, z) vector as the spawner's Blender axes (x, -y, z)."""
    return [float(vector[0]), 0.0 - float(vector[1]) if vector[1] else 0.0, float(vector[2])]


def _value(entry):
    """The constant value of a renderer channel, or None when it is not constant."""
    if not isinstance(entry, dict) or not entry.get("constant"):
        return None
    value = entry.get("value")
    if isinstance(value, (list, tuple)) and all(isinstance(v, (int, float)) for v in value):
        return [float(v) for v in value]
    return None


def _spawns(emitter):
    modes = {str(s.get("mode")) for s in emitter.get("spawn") or ()}
    for mode in modes:
        if mode not in ("burst", "rate"):
            raise Refused("spawn mode %s is not converted" % mode)
    return [s for s in emitter.get("spawn") or () if s.get("mode") == "burst"], \
           [s for s in emitter.get("spawn") or () if s.get("mode") == "rate"]


def _check_motion(emitter):
    motion = emitter.get("motion")
    if not motion:
        return
    speed = (motion.get("spawnVelocity") or {}).get("speed") or [0.0, 0.0]
    if any(abs(float(s)) > 1e-6 for s in speed):
        raise Refused("the particles have a start speed (not converted)")
    update = motion.get("update") or {}
    if update.get("modules") or update.get("nonlinear"):
        raise Refused("the particles have forces (%s; not converted)" % ", ".join(update.get("modules") or ["nonlinear"]))


def _lifetime(emitter, listed):
    if listed:
        values = [float(p["lifetime"]) for p in listed]
        return min(values), max(values)
    value = (emitter.get("evaluation") or {}).get("lifetime")
    if value is None:
        value = emitter.get("lifetime")
    if value is None:
        raise Refused("the file gives no lifetime")
    return float(value), float(value)


def _rate(rate_spawn, listed, notes):
    """(spawn rate per second, time of the first rate particle) from the module, or from the listed spawn times when the
    rate is a curve of the emitter's age."""
    rated = [p for p in listed if str(p.get("batch", "")).startswith("SpawnRate")]
    first = min((float(p["spawnTime"]) for p in rated), default=0.0)
    rate = rate_spawn.get("rate")
    if rate_spawn.get("rateFrom") == "constant" and rate:
        return float(rate), first
    if len(rated) >= 2:
        times = sorted(float(p["spawnTime"]) for p in rated)
        steps = [b - a for a, b in zip(times, times[1:])]
        step = sum(steps) / len(steps)
        if max(abs(s - step) for s in steps) > 1e-3:
            raise Refused("the listed spawn times are not evenly spaced (a rate curve)")
        notes.append("rate %s from the listed spawn times" % rate_spawn.get("rateFrom"))
        return 1.0 / step, first
    if rate:
        notes.append("rate %s taken as a constant %.3g/s" % (rate_spawn.get("rateFrom"), float(rate)))
        return float(rate), first
    raise Refused("the spawn rate is not in the file")


def _place(renderer, listed, key):
    """(shape, offset, box size, notes) of the particle's start: a constant offset, or a box over the listed positions."""
    constant = _value(renderer.get("position"))
    if constant is not None:
        return "Point", _flip(constant), [0.0, 0.0, 0.0], []
    points = []
    for p in listed:
        got = ((p.get("renderers") or {}).get(key) or {}).get("position") or {}
        if got.get("spawn") and None not in got["spawn"]:
            points.append([float(v) for v in got["spawn"][:3]])
    if len(points) < 2:
        raise Refused("the start position is not constant and the file lists no positions")
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    centre = [(a + b) / 2 for a, b in zip(low, high)]
    size = [b - a for a, b in zip(low, high)]
    return "Box", _flip(centre), [size[0], size[1], size[2]], \
        ["start position: a box fitted to %d listed positions (the draws are stand-ins)" % len(points)]


def _size(renderer, listed, key):
    """(Scale Min, Scale Max, size curve or None, notes): a constant, or the curve over five ages."""
    constant = _value(renderer.get("scale"))
    if constant is not None:
        return constant, constant, None, []
    entry = renderer.get("scale") or {}
    values = (entry.get("atAge") or {}).get("values")
    if values and all(v and None not in v for v in values):
        return [1.0, 1.0, 1.0], [1.0, 1.0, 1.0], [[float(c) for c in v[:3]] for v in values], \
            ["size over age from the renderer's five samples (the per-particle draws differ: %s)"
             % ((entry.get("spread") or "mixed"),)]
    seen = [((p.get("renderers") or {}).get(key) or {}).get("scale", {}).get("values") for p in listed]
    seen = [v for v in seen if v and all(row and None not in row for row in v)]
    if seen:
        mean = [[sum(float(s[i][c]) for s in seen) / len(seen) for c in range(3)] for i in range(len(seen[0]))]
        return [1.0, 1.0, 1.0], [1.0, 1.0, 1.0], mean, \
            ["size over age: the mean of %d listed particles" % len(seen)]
    raise Refused("the size over age is not in the file")


def table_rows(curve, count=128):
    """The spawner's curve table rows (size X scale, size Y scale, alpha scale, spin) over normalised age, from a size
    curve of five samples: each row is the curve linearly resampled, divided by its first non-zero sample (the base the
    spawner's `Scale Min` / `Max` carry). The table has no Z channel: Z stays at its mean (see `size_base`)."""
    base = size_base(curve)
    last = len(curve) - 1
    rows = []
    for i in range(count):
        a = i / (count - 1) * last
        k = min(int(a), last - 1)
        f = a - k
        x = curve[k][0] * (1 - f) + curve[k + 1][0] * f
        y = curve[k][1] * (1 - f) + curve[k + 1][1] * f
        rows.append([round(x / base[0], 7), round(y / base[1], 7), 1.0, 0.0])
    return rows


def size_base(curve):
    """(x, y, z) the table's rows are relative to: the first non-zero X and Y sample, and the mean Z."""
    def first(axis):
        return next((float(v[axis]) for v in curve if abs(v[axis]) > 1e-9), 1.0)
    return [first(0), first(1), sum(float(v[2]) for v in curve) / len(curve)]


def _renderer_key(emitter, index):
    return str(emitter["meshRenderers"][index].get("export"))


def convert(emitter, index=0, repeat_once=True):
    """The spawner inputs of mesh renderer `index` of `emitter` (a record of the transforms file).

    Returns {"inputs", "size_curve", "notes", "once", "renderer", "particles"}; raises Refused with the reason."""
    if emitter.get("enabled") is False:
        raise Refused("the emitter is off")
    renderers = emitter.get("meshRenderers") or []
    if index >= len(renderers):
        raise Refused("the emitter has no mesh renderer %d" % index)
    renderer = renderers[index]
    if renderer.get("enabled") is False:
        raise Refused("the renderer is off")
    if emitter.get("simTarget") not in (None, "CPU"):
        raise Refused("a %s emitter" % emitter.get("simTarget"))
    _check_motion(emitter)
    notes = []
    ori = _value(renderer.get("meshOrientation"))
    if ori is None:
        spread = ((emitter.get("particles") or {}).get("spread") or {}).get(str(renderer.get("export"))) or {}
        if spread.get("meshOrientation") in ("drawn", "mixed"):
            notes.append("the mesh turn is drawn per particle: not applied")
            ori = [0.0, 0.0, 0.0, 1.0]
        else:
            raise Refused("the mesh turns over time (not converted)")
    # UE quaternion (x, y, z, w) as a Blender quaternion (w, x, y, z): S.R.S with S = diag(1, -1, 1), which is
    # (w, -x, y, -z) (the same rotation as the map import's (-w, x, -y, z))
    orientation = [ori[3], -ori[0], ori[1], -ori[2]]
    bursts, rates = _spawns(emitter)
    if not bursts and not rates:
        raise Refused("the emitter spawns nothing in the file")
    particles = emitter.get("particles") or {}
    listed = particles.get("list") or []
    key = _renderer_key(emitter, index)
    low, high = _lifetime(emitter, listed)

    loop = emitter.get("loop") or {}
    duration = loop.get("duration")
    if not duration:
        duration = max(float(particles.get("horizon") or 0.0), high)
        notes.append("no loop duration in the file: %.3g s (the horizon)" % duration)
    once = loop.get("behavior") == "once"
    repeats = (not once) or repeat_once
    if once:
        notes.append("played once in the game; %s" % ("repeats on the system loop" if repeat_once else "plays once"))

    burst_count = int(sum(int(b.get("count") or 0) for b in bursts))
    burst_time = min((float(p["spawnTime"]) for p in listed if str(p.get("batch", "")).startswith("SpawnBurst")),
                     default=0.0)
    rate, first = (0.0, 0.0)
    if rates:
        rate, first = _rate(rates[0], listed, notes)
    shape, offset, box, place_notes = _place(renderer, listed, key)
    scale_min, scale_max, curve, size_notes = _size(renderer, listed, key)
    notes += place_notes + size_notes

    per_loop = burst_count + (int(math.ceil((duration - first) * rate - 1e-6)) if rate else 0)
    cap = per_loop * (LOOPS if repeats else 1)
    if cap > MAX_PARTICLES:
        raise Refused("%d particles over the cap of %d" % (cap, MAX_PARTICLES))
    inputs = {
        "Unit Scale": 0.01, "Local Space": bool(emitter.get("localSpace")), "Max Particles": max(cap, 1),
        "Burst Count": burst_count, "Burst Time": float(burst_time), "Spawn Rate": float(rate),
        "Rate Start": float(first), "Rate Phase": 0.0, "Emit Stop": 1e9,
        "Loop Duration": float(duration), "Loop Count": LOOPS if repeats else 1,
        "Lifetime Min": low, "Lifetime Max": high, "Seed": int(particles.get("instanceSeed") or 0),
        "Shape": shape, "Surface Only": False, "Shape Offset": offset, "Box Size": box,
        "Mesh Scale": 1.0, "Scale Min": scale_min, "Scale Max": scale_max, "Uniform Scale": False,
        "Facing": "Fixed", "Alpha": 1.0,
    }
    rows = None
    if curve:
        base = size_base(curve)
        inputs["Scale Min"] = inputs["Scale Max"] = base
        rows = table_rows(curve)
    problems = verify(inputs, listed, duration)
    if problems:
        raise Refused("; ".join(problems))
    return {"inputs": inputs, "size_curve": curve, "curve_table": rows, "notes": notes, "once": once, "renderer": key,
            "orientation": orientation,
            "particles": per_loop}


def verify(inputs, listed, duration):
    """What the listed particles say against the inputs (nothing is listed for a burst of one): the number in the first
    loop, their spawn times, their lifetimes. Returns the list of mismatches."""
    if not listed:
        return []
    problems = []
    rate, first = inputs["Spawn Rate"], inputs["Rate Start"]
    expected = [inputs["Burst Time"]] * inputs["Burst Count"]
    if rate:
        expected += [first + k / rate for k in range(int(math.ceil((duration - first) * rate - 1e-6)))]
    expected = sorted(expected)
    times = sorted(float(p["spawnTime"]) for p in listed if float(p["spawnTime"]) <= duration + 1e-6)
    if len(times) != len(expected):
        problems.append("the first loop holds %d listed particles, the inputs give %d" % (len(times), len(expected)))
    else:
        for got, want in zip(times, expected):
            if abs(got - want) > TIME_TOLERANCE:
                problems.append("a listed spawn time %.4f is not %.4f" % (got, want))
                break
    low, high = inputs["Lifetime Min"], inputs["Lifetime Max"]
    for p in listed:
        if not (low - 1e-6 <= float(p["lifetime"]) <= high + 1e-6):
            problems.append("a listed lifetime is outside the range")
            break
    return problems
