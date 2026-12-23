"""The `GN_ParticleSpawn` inputs of one Niagara renderer, worked out from the export's own fields.

Pure Python (no `bpy`): the input is one parsed `<NS>.niagara_transforms.json` (format 5, minor version 6 or later;
the emitters carry `loop`), the optional `<NS>.niagara_tables.json`, and the DataAsset's float overrides when the caller
has them. The output is the inputs dictionary keyed by the group's input names, a quality and, when the renderer
cannot take a spawner, the report code that says why.

    values(transforms, "Fire", 46, tables, overrides)  ->  (inputs, "exact" | "approx", code or None)

* `code` is set only when the renderer keeps its per-particle objects (`FALLBACK`); `inputs` is then empty. Findings
  that do not stop the spawner (a flattened rate curve, a motion that is only approximate, ...) are in
  `plan(...).notes` as `(code, text)` pairs, and `quality` is `"approx"` when the motion is not exact.
* Gate, in order: stream spawn (rate, mixed, or a burst of listed or counted particles), sprite or mesh renderer,
  a listed particle table or a constant position, positions that are not symbolic, no event / per-unit spawn, the rate
  the list shows, a small shape residual, a motion form the group's drag solves, the compendium's groups.
* Schedule: loop, delay, stop, burst, rate, lifetime and the particle budget come from `emitters[].loop`,
  `spawn[]`, `particleEvaluation` / `evaluation` and `particles.list[]`. A notify stream that never stops runs for its
  window plus its longest lifetime; a buff (always-on) stream folds into one loop of at least `FOLD_PERIOD`.
* Shape: classified from the listed spawn positions (`classify_shape`). Motion: the exported spawn velocity and the
  fitted drag and acceleration; where the export has no exact fit, the list's own velocity.
* The hash constants (`Seed`, `Draw K`, every `* Stream` / `* K`) are not in the export: the group defaults stay.
"""

import base64
import struct
import math

FALLBACK = (
    "spawner_not_stream", "spawner_renderer", "spawner_no_list", "spawner_symbolic_position", "spawner_spawn_mode",
    "spawner_rate_check", "spawner_fit_poor", "spawner_motion_form", "spawner_groups_missing",
)
NO_LOOP = "spawner_no_loop"             # an older file: the emitter carries no loop block, so no schedule can be read
CODES = FALLBACK + (NO_LOOP,)
NOTES = ("spawner_motion_approx", "spawner_rate_flattened", "spawner_rate_override", "spawner_rate_inputs",
         "spawner_particles_clamped", "spawner_burst_times", "spawner_rate_rows", "spawner_lifetime_listed",
         "spawner_vary_dp", "spawner_shape_offset", "spawner_shape_exported")

CONTEXTS = ("notify", "buff")
UNIT_SCALE = 0.01                       # the group converts the export's centimetres to metres
SPRITE_MESH_SCALE, MESH_MESH_SCALE = 0.01, 1.0
NEVER = 1.0e9                           # Emit Stop of a stream that does not stop
FOLD_PERIOD = 12.8                      # seconds an always-on stream folds into at least (no visible repeat)
FOLD_LOOPS = 2                          # the previous loop's tail is alive when the clock wraps
NEVER_LOOPS = 60.0                      # a loop this long never repeats within an effect
DEFAULT_WINDOW = 10.0                   # seconds a notify stream runs when the caller gives no window
MAX_PARTICLES = 4096                    # the group's own limit
BURST_ONLY_MIN = 1                      # burst-only emitters take a spawner from one listed particle
SIZE_SPREAD = True                      # the group has Size Spread Smaller / Larger (else every particle takes the table size)
CONE_SHAPE = True                       # the group has the Cone shape (else a cone is filled as its bounding box)
SHAPE_LIST_MIN = 8                      # a rate stream listing fewer particles takes the export's fitted shape when it has one
RATE_TOLERANCE = 0.05
SMALL = 1.0e-6

QUIET_FORMS = ("implicit", "none")      # forms of `motion.update.form` the group's drag solves
BURST_BATCH_GAP = 1.0e-4
FACING = {"sprite": {"CustomFacingVector": "Fixed"}, "mesh": {"Default": "Fixed", "Velocity": "Velocity"}}


# ---------------------------------------------------------------------- small helpers

def num(value, default=None):
    """A float from a number or a numeric string ("NaN" stays NaN); `default` for anything else."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def vec(value, size=3):
    """A list of `size` floats (NaN allowed), or None when `value` is not such a list."""
    if not isinstance(value, (list, tuple)) or len(value) < size:
        return None
    out = [num(v) for v in value[:size]]
    return None if any(v is None for v in out) else out


def finite(values):
    return all(v is not None and math.isfinite(v) for v in values)


def mean(values):
    return sum(values) / len(values) if values else 0.0


def clean(value):
    """A float without float noise from the export's float32 storage."""
    return float("%.7g" % value)


class Result:
    """What `plan` returns: `inputs`, `quality`, `code` (the fallback code or None), `notes` ((code, text) pairs) and
    `meta` (what the placer needs and the group has no input for: the renderer's kind, mesh and curve source, the
    emitter's stop kind, the fold period ...)."""

    def __init__(self):
        self.inputs, self.quality, self.code, self.notes, self.meta = {}, None, None, [], {}

    def note(self, code, text):
        self.notes.append((code, text))

    def as_tuple(self):
        return self.inputs, self.quality, self.code


# ---------------------------------------------------------------------- reading the file

def emitter_of(transforms, emitter):
    """The emitter dict for a name (or the dict itself), or None."""
    if isinstance(emitter, dict):
        return emitter
    return next((e for e in (transforms or {}).get("emitters") or [] if e.get("name") == emitter), None)


def renderer_of(emitter, export):
    """(kind, renderer dict or None, reason): kind is "sprite" or "mesh" for an enabled sprite or mesh renderer with
    this export index; otherwise None with the reason (a ribbon, a light, a decal, a missing or disabled renderer)."""
    key = str(export)
    for kind, field in (("sprite", "spriteRenderers"), ("mesh", "meshRenderers")):
        for found in emitter.get(field) or []:
            if str(found.get("export")) == key:
                if found.get("enabled") is False:
                    return None, found, "the renderer is disabled"
                return kind, found, None
    for found in (emitter.get("ribbonRenderers") or []) + (emitter.get("otherRenderers") or []):
        if str(found.get("export")) == key:
            return None, found, "a %s renderer" % (found.get("type") or "ribbon").lower()
    return None, None, "no sprite or mesh renderer with this export index"


def listed(emitter):
    """The listed particles that the emitter's own schedule spawned (event spawns left out)."""
    particles = emitter.get("particles")
    items = particles.get("list") if isinstance(particles, dict) else None
    if not isinstance(items, list):
        return []
    return [p for p in items if isinstance(p, dict) and "source" not in p
            and not str(p.get("batch")).startswith("EventHandler")]


def is_rate_batch(particle):
    return str(particle.get("batch")).startswith("SpawnRate")


def attribute(renderer, kind, key):
    """A renderer's attribute record (`position`, `color`, `spriteSize`, `scale`, `dynamic0` ...), or None."""
    if kind == "sprite":
        found = (renderer.get("attributes") or {}).get(key)
        if found is None and key.startswith("dynamic"):
            found = (renderer.get("materialInputs") or {}).get(key)
        return found
    found = renderer.get(key)
    if found is None:
        found = (renderer.get("materialInputs") or {}).get(key)
    return found


def spawn_value(record):
    """The value an attribute record holds at spawn when it is one number list, else None."""
    if not isinstance(record, dict):
        return None
    at_age = record.get("atAge")
    if isinstance(at_age, dict) and isinstance(at_age.get("spawn"), list):
        out = [num(v) for v in at_age["spawn"]]
        if out and finite(out):
            return out
    value = record.get("value")
    if isinstance(value, list) and value and all(isinstance(v, (int, float)) for v in value):
        return [float(v) for v in value]
    return None


def listed_values(items, export, key, size):
    """The attribute's spawn vectors of the listed particles: (rows, complete). `complete` is False when a particle
    has no such attribute or holds a null / non-numeric component (a symbolic value)."""
    rows, complete = [], True
    for particle in items:
        found = ((particle.get("renderers") or {}).get(str(export)) or {}).get(key)
        spawn = found.get("spawn") if isinstance(found, dict) else None
        row = [num(v) for v in spawn[:size]] if isinstance(spawn, list) and len(spawn) >= size else None
        if row is None or not finite(row):
            complete = False
            continue
        rows.append(row)
    return rows, complete


# ---------------------------------------------------------------------- the gate

def spawn_rows(emitter, mode):
    return [s for s in emitter.get("spawn") or [] if s.get("mode") == mode]


def burst_particles(items):
    return [p for p in items if not is_rate_batch(p)]


def rate_particles(items):
    return [p for p in items if is_rate_batch(p)]


def curve_rate(row):
    """(loop ages, rates) of a rate curve row, from loop age 0 on (a negative age is inside the loop delay)."""
    curve = row.get("rateCurve")
    if not isinstance(curve, dict):
        return [], []
    ages, rates = curve.get("loopAge") or [], curve.get("rate") or []
    pairs = [(num(a), num(r)) for a, r in zip(ages, rates)]
    pairs = [(a, r) for a, r in pairs if a is not None and r is not None and math.isfinite(a) and math.isfinite(r)]
    return [a for a, _ in pairs], [r for _, r in pairs]


def integrate(ages, rates, start, end):
    """The area under the piecewise-linear curve between `start` and `end`; the last rate holds beyond its samples."""
    if not ages or end <= start:
        return 0.0
    total = 0.0
    for i in range(len(ages)):
        a0, r0 = ages[i], rates[i]
        a1, r1 = (ages[i + 1], rates[i + 1]) if i + 1 < len(ages) else (end + 1.0, r0)
        lo, hi = max(a0, start), min(a1, end)
        if hi <= lo or a1 <= a0:
            continue
        ra = r0 + (r1 - r0) * (lo - a0) / (a1 - a0)
        rb = r0 + (r1 - r0) * (hi - a0) / (a1 - a0)
        total += 0.5 * (ra + rb) * (hi - lo)
    return total


def rate_of(emitter, row, overrides, result):
    """(rate, ok): the spawn rate in particles per second and whether it can be read. Records the notes."""
    source = row.get("rateFrom")
    rate = num(row.get("rate"))
    if source == "runtime":
        return None, False
    if source == "curve":
        ages, rates = curve_rate(row)
        if not ages:
            return None, False
        loop = emitter.get("loop") or {}
        duration = num(loop.get("duration"), 0.0)
        end = min(duration, ages[-1]) if 0.0 < duration < NEVER_LOOPS * 100 else ages[-1]
        end = max(end, 0.0)
        start = max(ages[0], 0.0)
        span = end - start
        value = integrate(ages, rates, start, end) / span if span > SMALL else rates[0]
        result.note("spawner_rate_flattened", "the rate follows a curve over the loop; it becomes its mean %.4g per second"
                    % value)
        return value, True
    if rate is None or not math.isfinite(rate):
        return None, False
    if source == "userParameters":
        names = list(row.get("rateInputs") or [])
        short = lambda n: str(n).split("In.", 1)[-1]                       # noqa: E731
        given = {short(k): v for k, v in (overrides or {}).items() if num(v) is not None}
        if len(names) == 1 and short(names[0]) in given:
            value = num(given[short(names[0])])
            result.note("spawner_rate_override", "the rate is the DataAsset's %s = %.4g (the export's default is %.4g)"
                        % (short(names[0]), value, rate))
            return value, True
        if len(names) > 1 and any(short(n) in given for n in names):
            result.note("spawner_rate_inputs", "the rate reads several user values (%s); the export's default %.4g stays"
                        % (", ".join(names), rate))
    return rate, True


def rate_check(emitter, row, items):
    """True when the listed rate-batch spawn times agree with the row's rate (constant or user default) within 5 %, or
    with the rate curve's area (curve). A list with fewer than two rate particles cannot disagree."""
    source = row.get("rateFrom")
    if source == "runtime":
        return False
    times = sorted(num(p.get("spawnTime"), 0.0) for p in rate_particles(items))
    if len(times) < 2:
        return True
    if source == "curve":
        ages, rates = curve_rate(row)
        if not ages:
            return False
        expected = integrate(ages, rates, 0.0, times[-1])
        return abs(expected - len(times)) <= max(RATE_TOLERANCE * expected, 1.5)
    rate = num(row.get("rate"))
    if rate is None or not math.isfinite(rate) or rate <= 0.0:
        return False
    step = (times[-1] - times[0]) / (len(times) - 1)
    return step > 0.0 and abs(step * rate - 1.0) <= RATE_TOLERANCE


def positions_state(items, emitter, kind, renderer, export):
    """("list", points) for a usable particle list (one particle or more), ("constant", [point]) for one constant spawn position,
    ("symbolic", None) for positions the export keeps symbolic, ("none", None) otherwise."""
    record = attribute(renderer, kind, "position")
    if len(items) >= 1:
        rows, complete = listed_values(items, export, "position", 3)
        if not complete or not rows:
            return "symbolic", None
        return "list", rows
    value = spawn_value(record)
    if isinstance(record, dict) and record.get("constant") and value is not None and len(value) >= 3:
        return "constant", [value[:3]]
    return "none", None


def exported_shape(emitter):
    """The shape group inputs from the export's fitted `spawnShape` (cm, emitter frame), for an emitter whose particles
    are not listed (or a stream listing few); None when it has none or the fit failed. A cone fills the group's Cone
    shape: apex as the shape offset, unit axis, half angle and the along-axis range; with `CONE_SHAPE` off (or a cone
    record without those) it is filled as its bounding box. A torus or mesh shape is not taken."""
    found = emitter.get("spawnShape")
    if not isinstance(found, dict) or found.get("error"):
        return None
    kind = found.get("shape")

    def vec(v):
        return [clean(num(x)) for x in v[:3]] if isinstance(v, list) and len(v) >= 3 and finite([num(x) for x in v[:3]]) else None

    def offset(centre):
        return {"Shape Offset": centre} if centre and any(abs(c) > 1e-9 for c in centre) else {}

    if kind == "point":
        return {"inputs": dict(offset(vec(found.get("centroid"))), Shape="Point"), "residual": 0.0, "kind": "exported point"}
    if kind == "sphere" and isinstance(found.get("sphere"), dict):
        sp = found["sphere"]
        inner = num(sp.get("innerRadius"), 0.0)
        return {"inputs": dict(offset(vec(sp.get("center"))), Shape="Sphere", **{
            "Surface Only": False, "Radius": clean(num(sp.get("radius"), 0.0)), "Inner Radius": clean(inner)}),
            "residual": 0.0, "kind": "exported sphere"}
    if kind == "cylinder" and isinstance(found.get("cylinder"), dict):
        cy = found["cylinder"]
        return {"inputs": dict(offset(vec(cy.get("center"))), Shape="Cylinder", **{
            "Surface Only": False, "Radius": clean(num(cy.get("radius"), 0.0)),
            "Half Height": clean(0.5 * num(cy.get("height"), 0.0))}), "residual": 0.0, "kind": "exported cylinder"}
    cone = found.get("cone")
    if kind == "cone" and isinstance(cone, dict) and CONE_SHAPE:
        apex, axis = vec(cone.get("apex")), vec(cone.get("axis"))
        along = cone.get("alongAxisFromApex") or {}
        near, far = num(along.get("min"), 0.0), num(along.get("max"), num(cone.get("length"), 0.0))
        angle = num(cone.get("halfAngleDeg"))
        length = math.sqrt(sum(a * a for a in axis)) if axis else 0.0
        if apex and length > 1e-6 and angle is not None and far > near >= 0.0:
            return {"inputs": dict(offset(apex), Shape="Cone", **{
                "Cone Axis": [clean(a / length) for a in axis], "Cone Half Angle": clean(angle),
                "Cone Near": clean(near), "Cone Far": clean(far)}), "residual": 0.0, "kind": "exported cone"}
    if kind in ("box", "cone"):
        bounds = found.get("bounds") or {}
        lo, hi = vec(bounds.get("min")), vec(bounds.get("max"))
        if kind == "box" and isinstance(found.get("box"), dict):
            centre, size = vec(found["box"].get("center")), vec(found["box"].get("size"))
        elif lo and hi:
            centre, size = [clean(0.5 * (a + b)) for a, b in zip(lo, hi)], [clean(b - a) for a, b in zip(lo, hi)]
        else:
            return None
        if not centre or not size:
            return None
        return {"inputs": dict(offset(centre), Shape="Box", **{"Box Size": size}), "residual": 0.0,
                "kind": "exported " + kind}
    return None


# ---------------------------------------------------------------------- the shape classifier

def ks_distance(sample):
    """The largest gap between the sorted sample (values in 0 .. 1) and the uniform distribution."""
    sample = sorted(min(1.0, max(0.0, v)) for v in sample)
    n = len(sample)
    return max((abs(v - (i + 0.5) / n) for i, v in enumerate(sample)), default=0.0)


def jacobi_eigen(matrix):
    """Eigenvalues (ascending) and unit eigenvectors of a symmetric 3 x 3 matrix, by Jacobi rotations."""
    a = [row[:] for row in matrix]
    vectors = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(40):
        p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda ij: abs(a[ij[0]][ij[1]]))
        if abs(a[p][q]) < 1e-15:
            break
        theta = 0.5 * math.atan2(2.0 * a[p][q], a[q][q] - a[p][p])
        c, s = math.cos(theta), math.sin(theta)
        for k in range(3):
            a[k][p], a[k][q] = c * a[k][p] - s * a[k][q], s * a[k][p] + c * a[k][q]
        for k in range(3):
            a[p][k], a[q][k] = c * a[p][k] - s * a[q][k], s * a[p][k] + c * a[q][k]
        for k in range(3):
            vectors[k][p], vectors[k][q] = c * vectors[k][p] - s * vectors[k][q], s * vectors[k][p] + c * vectors[k][q]
    order = sorted(range(3), key=lambda i: a[i][i])
    return [a[i][i] for i in order], [[vectors[k][i] for k in range(3)] for i in order]


def normal_rotation(normal):
    """The Blender XYZ Euler angles (degrees) that turn +Z onto `normal`, with no turn about Z."""
    nx, ny, nz = normal
    angles = (math.degrees(-math.asin(max(-1.0, min(1.0, ny)))), math.degrees(math.atan2(nx, nz)))
    return [round(angles[0], 4) + 0.0, round(angles[1], 4) + 0.0, 0.0]


def percentile(values, share):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def variation(values):
    """The standard deviation over the mean (0 for an empty or zero set)."""
    m = mean(values)
    return math.sqrt(mean([(v - m) ** 2 for v in values])) / m if m > 0.0 else 0.0


def classify_shape(points):
    """Fit one spawn shape to the listed spawn positions (cm, owner at the origin).

    Point when every position is within 0.5 cm of one place. A flat set (also a tilted plane: `frame_rotation`
    then turns the shape's axis onto the plane's normal) is a ring when its radii agree and a disc otherwise. Else a
    sphere surface when the radii agree within 5 % (standard deviation over mean) and the points also reach the poles
    (|z| near R), a cylinder surface when the horizontal radii agree, a box when the farthest point sits near the corner
    of the extents, and a filled sphere (inner radius = the smallest radius) otherwise. Positions are pushed a little
    outward by the spawn sub-step, so a surface radius is the 10th percentile. The residual is how far the fill
    departs from an even fill, in units of its 99.9 % bound: above 1 is a poor fit. Returns a dict: `inputs` (group
    input names), `residual`, `kind` and, for a tilted plane, `frame_rotation`.
    """
    n = len(points)
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    centre = [0.0, 0.0, 0.0]
    for i in range(3):
        tol = max(0.5, 0.05 * (hi[i] - lo[i]))
        if lo[i] > tol or hi[i] < -tol:
            centre[i] = 0.5 * (lo[i] + hi[i])
    q = [[p[i] - centre[i] for i in range(3)] for p in points]
    shape = {"Shape Offset": [clean(c) for c in centre]} if any(abs(c) > 1e-9 for c in centre) else {}
    radii = [math.sqrt(sum(v * v for v in p)) for p in q]
    rmax, rmin = max(radii), min(radii)
    if rmax < 0.5:
        return {"inputs": dict(shape, Shape="Point"), "residual": 0.0, "kind": "point"}
    frame = None
    if n >= 4:
        cov = [[mean([p[i] * p[j] for p in q]) for j in range(3)] for i in range(3)]
        values_, axes = jacobi_eigen(cov)
        if values_[0] <= 1e-4 * values_[2] and values_[1] > 1e-3 * values_[2]:
            normal = axes[0]
            pivot = 2 if abs(normal[2]) > 1e-6 else max(range(3), key=lambda i: abs(normal[i]))
            normal = [v if normal[pivot] > 0 else -v for v in normal]
            if abs(normal[2]) < math.cos(math.radians(2.0)):
                frame = normal
                q = [[sum(p[i] * axes[k][i] for i in range(3)) for k in (2, 1, 0)] for p in q]
    rxy = [math.hypot(p[0], p[1]) for p in q]
    rxy_max = max(rxy)
    hz = max(abs(p[2]) for p in q)
    bound = 1.95 / math.sqrt(n) + 0.05
    few = n < 3
    out = {"frame_rotation": normal_rotation(frame)} if frame is not None else {}
    if not few and not frame and variation(radii) < RATE_TOLERANCE and hz >= 0.85 * rmax:
        return dict(out, inputs=dict(shape, Shape="Sphere", **{"Surface Only": True, "Radius": clean(percentile(radii, 0.1))}),
                    residual=0.5, kind="sphere surface")
    if hz < max(0.5, 0.02 * rxy_max):
        if not few and rxy_max > 0.0 and variation(rxy) < RATE_TOLERANCE:
            return dict(out, inputs=dict(shape, Shape="Cylinder", **{"Surface Only": True,
                                                                    "Radius": clean(percentile(rxy, 0.1)), "Half Height": 0.0}),
                        residual=0.5, kind="ring")
        d = ks_distance([(r / rxy_max) ** 2 for r in rxy]) if rxy_max > 0.0 else 0.0
        return dict(out, inputs=dict(shape, Shape="Cylinder", **{"Surface Only": False, "Radius": clean(rxy_max),
                                                                "Half Height": 0.0}),
                    residual=d / bound, kind="disc")
    if not few and rxy_max > 0.0 and variation(rxy) < RATE_TOLERANCE:
        return dict(out, inputs=dict(shape, Shape="Cylinder", **{"Surface Only": True,
                                                                "Radius": clean(percentile(rxy, 0.1)),
                                                                "Half Height": clean(hz)}),
                    residual=0.5, kind="cylinder surface")
    half = [max(abs(p[i]) for p in q) for i in range(3)]
    corner = math.sqrt(sum(h * h for h in half))
    if rmax >= 0.85 * corner:
        d = 0.0
        for i in range(3):
            lo_i, hi_i = min(p[i] for p in q), max(p[i] for p in q)
            if hi_i - lo_i > 1e-6:
                d = max(d, ks_distance([(p[i] - lo_i) / (hi_i - lo_i) for p in q]))
        return dict(out, inputs=dict(shape, Shape="Box", **{"Box Size": [clean(2.0 * h) for h in half]}),
                    residual=d / bound, kind="box")
    span = rmax ** 3 - rmin ** 3
    d = ks_distance([(r ** 3 - rmin ** 3) / span for r in radii]) if span > 0.0 else 0.0
    return dict(out, inputs=dict(shape, Shape="Sphere", **{"Surface Only": False, "Radius": clean(rmax),
                                                          "Inner Radius": clean(rmin)}),
                residual=d / bound, kind="sphere volume")


# ---------------------------------------------------------------------- lifetime

def lifetime_range(emitter, items):
    """(low, high, how): the emitter's lifetime range. A set `lifetime` that every listed particle shows; else the
    evaluated base with the smallest random range that holds every listed lifetime; else the list widened by one
    sample step."""
    lives = [x for x in (num(p.get("lifetime")) for p in items) if x is not None and math.isfinite(x)]
    fixed = num(emitter.get("lifetime"))
    if fixed is not None and math.isfinite(fixed) and (not lives or max(abs(v - fixed) for v in lives) < 1e-3):
        return fixed, fixed, "lifetime"
    evaluation = emitter.get("particleEvaluation") or emitter.get("evaluation") or {}
    base = num(evaluation.get("lifetime"))
    if base is not None and math.isfinite(base) and evaluation.get("lifetimeFrom") == "spawn":
        if not lives:
            return base, base, "evaluation"
        widths = sorted({abs(num(r[1], 0.0)) for r in evaluation.get("randoms") or [] if isinstance(r, list) and len(r) >= 2})
        for width in widths:
            low, high = base - 0.5 * width, base + 0.5 * width
            if min(lives) >= low - 1e-4 and max(lives) <= high + 1e-4:
                return low, high, "evaluation"
    if lives:
        step = (max(lives) - min(lives)) / max(1, len(lives) - 1)
        return max(0.0, min(lives) - step), max(lives) + step, "list"
    return None


# ---------------------------------------------------------------------- the rule

def plan(transforms, emitter, renderer, tables=None, overrides=None, context="notify", window=None, groups=True,
         force=False):
    """The `Result` for one renderer of one emitter.

    `emitter`: the emitter's name (or its dict). `renderer`: its export index. `tables`: the parsed tables file, or None.
    `overrides`: the DataAsset's float overrides by user-parameter name (`{"User.Rate": 12.0}`), or None. `context`:
    "notify" (a skill or cue with a timeline: `window` seconds, default `DEFAULT_WINDOW`) or "buff" (an always-on
    stream whose clock folds). `groups`: False when the compendium has no spawner groups. `force`: compute the inputs
    even when the gate fails (the code stays set); the unit tests use it for a listed emitter and the stream check.
    """
    result = Result()
    source = emitter_of(transforms, emitter)
    if source is None:
        result.code = "spawner_renderer"
        return result
    kind, rend, why = renderer_of(source, renderer)
    items = listed(source)
    loop = source.get("loop")
    rows_rate = spawn_rows(source, "rate")
    mode = source.get("spawnMode")
    bursts = burst_particles(items)

    def fail(code):
        if result.code is None:
            result.code = code
        return result.code is not None and not force

    result.meta.update({"kind": kind, "renderer_export": renderer, "listed": len(items), "context": context})
    # 1. a stream: rate or mixed spawn, or a burst of many listed particles
    counted = sum(int(round(r["count"])) for r in spawn_rows(source, "burst") if isinstance(r.get("count"), (int, float)))
    stream = mode in ("rate", "mixed") or (mode == "burst" and max(len(bursts), counted) >= BURST_ONLY_MIN)
    if not stream and fail("spawner_not_stream"):
        return result
    # 2. a sprite or mesh renderer, enabled
    if kind is None and fail("spawner_renderer"):
        result.meta["why"] = why
        return result
    if not isinstance(loop, dict) and fail(NO_LOOP):
        return result
    # 3. a version-5 list of 2 or more particles, or a constant position
    state, points = ("none", None) if kind is None else positions_state(items, source, kind, rend, renderer)
    few = state == "list" and mode in ("rate", "mixed") and len(points or []) < SHAPE_LIST_MIN
    cone = CONE_SHAPE and (source.get("spawnShape") or {}).get("shape") == "cone"    # the list fit has no cone
    exported = exported_shape(source) if state in ("none", "symbolic") or few or cone else None
    if exported is not None:
        state, points = "exported", None
    if state == "none" and fail("spawner_no_list"):
        return result
    # 4. positions that are not symbolic
    if state == "symbolic" and fail("spawner_symbolic_position"):
        return result
    # 5. no event or per-unit spawn rows
    if any(s.get("mode") in ("event", "perUnit") for s in source.get("spawn") or []) and fail("spawner_spawn_mode"):
        return result
    # 6. the rate the list shows
    rate_row = next((s for s in rows_rate if s.get("rateFrom") != "runtime"), rows_rate[0] if rows_rate else None)
    if rate_row is not None and items and not rate_check(source, rate_row, items) and fail("spawner_rate_check"):
        return result
    if rate_row is not None and rate_row.get("rateFrom") is None and rate_row.get("rate") is None and fail("spawner_rate_check"):
        return result
    # 7. the shape
    shape = exported
    if points:
        shape = classify_shape(points)
        if shape["residual"] > 1.0 and fail("spawner_fit_poor"):
            result.meta["shape"] = shape["kind"]
            return result
    # 8. a motion form the group's drag solves
    motion = source.get("motion")
    update = (motion or {}).get("update") or {}
    if motion is not None and update.get("form") not in (None,) + QUIET_FORMS and fail("spawner_motion_form"):
        return result
    # 9. the compendium
    if not groups and fail("spawner_groups_missing"):
        return result
    if result.code is not None and not force:
        return result
    if kind is None or not isinstance(loop, dict):
        return result
    fill(result, transforms, source, kind, rend, renderer, items, points, shape, rate_row, motion, tables, overrides,
         context, window)
    return result


def fill(result, transforms, source, kind, rend, export, items, points, shape, rate_row, motion, tables, overrides,
         context, window):
    """The inputs, quality and meta of a renderer that passed the gate (or was forced)."""
    inputs = result.inputs
    loop = source["loop"]
    delay = num(loop.get("delay"), 0.0) or 0.0
    duration = num(loop.get("duration"), 0.0) or 0.0
    count = loop.get("count")
    behavior = loop.get("behavior")
    stop_at = num(loop.get("stopAt"))
    infinite = behavior == "infinite" or (count is None and stop_at is None)
    inputs["Unit Scale"] = UNIT_SCALE
    inputs["Local Space"] = bool(source.get("localSpace"))

    # lifetime
    found = lifetime_range(source, items)
    if found is None:
        life_low = life_high = 1.0
        result.note("spawner_lifetime_listed", "no lifetime in the export; one second")
    else:
        life_low, life_high, how = found
        if how == "list":
            result.note("spawner_lifetime_listed", "lifetime %.3f-%.3f from the listed particles, widened by one step"
                        % (life_low, life_high))
    inputs["Lifetime Min"], inputs["Lifetime Max"] = clean(life_low), clean(life_high)

    # burst
    burst_rows = spawn_rows(source, "burst")
    burst_listed = burst_particles(items)
    burst_total = sum(int(round(r["count"])) for r in burst_rows if isinstance(r.get("count"), (int, float)))
    if not burst_rows or any(not isinstance(r.get("count"), (int, float)) for r in burst_rows):
        burst_total = max(burst_total, len(burst_listed))       # a count the export leaves open: the listed particles
    times = sorted(num(p.get("spawnTime"), 0.0) for p in burst_listed)
    burst_time = times[0] if times else delay
    if times and times[-1] - times[0] > BURST_BATCH_GAP:
        result.note("spawner_burst_times", "the burst particles spawn at several times (%.3f-%.3f s); the group has one "
                    "burst time, the first" % (times[0], times[-1]))
        result.meta["burst_times"] = [clean(t) for t in sorted(set(round(t, 4) for t in times))]
    inputs["Burst Count"], inputs["Burst Time"] = burst_total, clean(burst_time)

    # rate
    rate = 0.0
    if rate_row is not None:
        value, _ = rate_of(source, rate_row, overrides, result)
        rate = value if value is not None else 0.0
    if len([r for r in spawn_rows(source, "rate") if (num(r.get("rate"), 0.0) or 0.0) > 0.0]) > 1:
        result.note("spawner_rate_rows", "several rate rows: the first one is used")
    inputs["Spawn Rate"] = clean(rate)
    rate_times = sorted(num(p.get("spawnTime"), 0.0) for p in rate_particles(items))
    phase = max(0.0, rate_times[0] - delay) if rate_times else 0.0
    inputs["Rate Start"], inputs["Rate Phase"] = clean(delay), clean(phase)

    # loop
    life_for_notify = life_high
    if context == "buff":
        if infinite:
            period = FOLD_PERIOD if duration >= NEVER_LOOPS or duration <= SMALL else math.ceil(FOLD_PERIOD / duration - 1e-9) * duration
        else:
            period = duration
        loop_duration, loop_count, stop = period, FOLD_LOOPS, (NEVER if stop_at is None or infinite else stop_at)
        result.meta["fold_period"] = clean(period)
    else:
        loop_duration = duration
        if infinite:
            wait = DEFAULT_WINDOW if window is None else float(window)
            horizon = wait + life_for_notify
            loop_count = max(1, int(math.ceil(horizon / duration - 1e-9))) if duration > SMALL else 1
            result.meta["window"] = clean(wait)
            stop = NEVER
            if loop_count > 1 and not burst_rows and rate > 0.0 and (rate_row or {}).get("rateFrom") in ("constant", "userParameters"):
                # a steady rate keeps its spawn remainder across loops: one long loop, so a loop shorter than the
                # spawn interval still spawns at the rate
                loop_duration, loop_count = duration * loop_count, 1
                result.meta["loops_joined"] = True
        else:
            loop_count = max(1, int(count)) if isinstance(count, (int, float)) else 1
            stop = stop_at if stop_at is not None else NEVER
    inputs["Loop Duration"], inputs["Loop Count"], inputs["Emit Stop"] = clean(loop_duration), loop_count, clean(stop)
    result.meta["behavior"] = behavior
    result.meta["on_stop"] = loop.get("onStop")
    result.meta["kill_on_stop"] = loop.get("onStop") == "kill"
    result.meta["stop_at"] = stop_at

    # particle budget: the count of one loop times the loops
    span = loop_duration if loop_duration > SMALL else NEVER
    span = min(span, stop)
    if context != "buff" and infinite:
        span = min(span, result.meta["window"] + life_for_notify)
    per_loop = burst_total + (int(math.ceil(rate * max(0.0, span - delay - phase) - SMALL)) if rate > 0.0 else 0)
    maximum = loop_count * per_loop
    if maximum > MAX_PARTICLES:
        result.note("spawner_particles_clamped", "%d particles needed, the group holds %d" % (maximum, MAX_PARTICLES))
        result.meta["wanted_particles"] = maximum
        maximum = MAX_PARTICLES
    inputs["Max Particles"] = max(1, maximum)

    # shape
    if shape is not None:
        inputs.update(shape["inputs"])
        result.meta["shape"] = shape["kind"]
        if shape["kind"].startswith("exported"):
            result.note("spawner_shape_exported", "the spawn shape is the export's fitted %s%s" % (
                shape["kind"][9:], " (filled as its bounding box)" if inputs.get("Shape") == "Box" and shape["kind"] == "exported cone" else ""))
        result.meta["shape_residual"] = clean(shape["residual"])
        if "frame_rotation" in shape:
            result.meta["frame_rotation"] = shape["frame_rotation"]

    appearance(result, transforms, source, kind, rend, export, items, tables)
    motion_values(result, transforms, source, kind, rend, export, items, motion)


def spread_of(rows, size):
    """(minimum, maximum) per component over `rows`."""
    return [min(r[i] for r in rows) for i in range(size)], [max(r[i] for r in rows) for i in range(size)]


def appearance(result, transforms, source, kind, rend, export, items, tables):
    inputs = result.inputs
    # scale
    key, size = ("spriteSize", 2) if kind == "sprite" else ("scale", 3)
    rows, complete = listed_values(items, export, key, size)
    if not rows:
        single = spawn_value(attribute(rend, kind, key))
        rows = [single[:size]] if single and len(single) >= size else []
    if rows:
        low, high = spread_of(rows, size)
        if size == 2:
            low, high = low + [low[0]], high + [high[0]]
            rows3 = [r + [r[0]] for r in rows]
        else:
            rows3 = rows
        inputs["Scale Min"], inputs["Scale Max"] = [clean(v) for v in low], [clean(v) for v in high]
        inputs["Uniform Scale"] = all(abs(r[0] - r[1]) <= 1e-4 * (abs(r[0]) + 1e-9) and
                                      (size == 2 or abs(r[0] - r[2]) <= 1e-4 * (abs(r[0]) + 1e-9)) for r in rows3)
    inputs["Mesh Scale"] = SPRITE_MESH_SCALE if kind == "sprite" else MESH_MESH_SCALE
    # rotation (sprites carry a rotation angle; a mesh's orientation is left to the curve table)
    if kind == "sprite":
        rot, _ = listed_values(items, export, "spriteRotation", 1)
        if not rot:
            single = spawn_value(attribute(rend, kind, "spriteRotation"))
            rot = [single[:1]] if single else []
        if rot:
            inputs["Rotation Min"], inputs["Rotation Max"] = clean(min(r[0] for r in rot)), clean(max(r[0] for r in rot))
    # colour: the two ends of the listed range along the channel that varies most
    colours, _ = listed_values(items, export, "color", 4)
    if not colours:
        single = spawn_value(attribute(rend, kind, "color"))
        colours = [single[:4] if len(single) >= 4 else (single + [1.0])[:4]] if single else []
    if colours:
        channel = max(range(3), key=lambda i: max(c[i] for c in colours) - min(c[i] for c in colours))
        first = min(colours, key=lambda c: c[channel])
        last = max(colours, key=lambda c: c[channel])
        inputs["Color A"], inputs["Color B"] = [clean(v) for v in first[:3]] + [1.0], [clean(v) for v in last[:3]] + [1.0]
        record = attribute(rend, kind, "color") or {}
        curved = bool(record.get("curves") or record.get("updateCurves"))
        inputs["Alpha"] = 1.0 if curved else clean(mean([c[3] for c in colours]))
    # dynamic parameters
    for index, name in ((0, "DP0"), (1, "DP1")):
        rows, _ = listed_values(items, export, "dynamic%d" % index, 4)
        if not rows:
            single = spawn_value(attribute(rend, kind, "dynamic%d" % index))
            rows = [(single + [0.0] * 4)[:4]] if single else []
        if rows:
            low, high = spread_of(rows, 4)
            if any(h - l > 1e-4 * (abs(h) + 1.0) for l, h in zip(low, high)):
                result.note("spawner_vary_dp", "%s varies across the listed particles; its mean is used" % name)
            inputs[name] = [clean(mean([r[i] for r in rows])) for i in range(4)]
    rows, _ = listed_values(items, export, "dynamic2", 4)
    if not rows:
        single = spawn_value(attribute(rend, kind, "dynamic2"))
        rows = [(single + [0.0] * 4)[:4]] if single else []
    if rows:
        low, high = spread_of(rows, 4)
        inputs.update({"DP2 X Base": clean(low[0]), "DP2 X Span": clean(high[0] - low[0]), "DP2 Rows": clean(mean([r[1] for r in rows])),
                       "DP2 Columns": clean(mean([r[2] for r in rows])), "DP2 Param4": clean(mean([r[3] for r in rows]))})
    elif kind == "sprite" and isinstance(rend.get("subImageSize"), list) and len(rend["subImageSize"]) >= 2:
        columns, rows_ = num(rend["subImageSize"][0], 1.0), num(rend["subImageSize"][1], 1.0)
        if columns > 1.0 or rows_ > 1.0:
            index, _ = listed_values(items, export, "subImageIndex", 1)
            base = min(r[0] for r in index) if index else 0.0
            top = max(r[0] for r in index) if index else 0.0
            inputs.update({"DP2 X Base": clean(base), "DP2 X Span": clean(top - base), "DP2 Rows": clean(rows_),
                           "DP2 Columns": clean(columns)})
    # facing and pivot
    if kind == "sprite":
        alignment, facing = rend.get("alignment"), rend.get("facingMode")
        if alignment == "VelocityAligned":
            inputs["Facing"] = "Velocity"
        elif alignment == "CustomAlignment" or facing == "CustomFacingVector":
            inputs["Facing"] = "Fixed"
        else:
            inputs["Facing"] = "Camera"
        pivot = vec(rend.get("pivotInUV"), 2)
        inputs["Pivot"] = [clean(pivot[0]), clean(pivot[1]), 0.0] if pivot else [0.5, 0.5, 0.0]
        result.meta["particle_mesh"] = "unit_quad"
    else:
        inputs["Facing"] = {"CameraPlane": "Camera", "CameraPosition": "Camera"}.get(
            rend.get("facingMode"), FACING["mesh"].get(rend.get("facingMode"), "Fixed"))
        inputs["Pivot"] = [0.5, 0.5, 0.0]
        result.meta["particle_mesh"] = "renderer"
        result.meta["mesh"] = rend.get("mesh")
        if inputs["Facing"] == "Fixed":
            turn = mesh_orientation(rend)
            if turn is not None:
                inputs["Use Mesh Orientation"] = True
                inputs["Mesh Orientation"] = turn
    offset = camera_offset(rend, kind, result)
    if offset is not None:
        inputs["Camera Offset"] = offset
    # the curve table: the tables file when it has this renderer, else the values over age in the transforms file
    result.meta["curve_source"] = "tables" if tables_have(tables, source, export) else (
        "atAge" if any(isinstance(attribute(rend, kind, k), dict) and attribute(rend, kind, k).get("atAge")
                       for k in ("color", "spriteSize", "scale")) else None)
    if result.meta["curve_source"] and scale_over_age(rend, kind):
        inputs["Use Table Scale"] = True
    if kind == "sprite" and result.meta["curve_source"] == "tables" and SIZE_SPREAD:
        spread = size_spread(items, export, table_curve(tables, source, export, "spriteSize"))
        if spread is not None:
            inputs["Size Spread Smaller"], inputs["Size Spread Larger"] = spread


def table_curve(tables, emitter, export, key):
    """The tables file's representative curve for `key` (first component, one value per age), or None."""
    for entry in (tables or {}).get("emitters") or []:
        if entry.get("name") != emitter.get("name"):
            continue
        found = ((entry.get("renderers") or {}).get(str(export)) or {})
        text = (found.get("representative") or {}).get(key)
        width = len((found.get("components") or {}).get(key) or []) or 1
        if not isinstance(text, str):
            return None
        try:
            raw = base64.b64decode(text)
        except ValueError:
            return None
        count = len(raw) // 4
        if count < width * 2:
            return None
        values = struct.unpack("<%df" % count, raw[:count * 4])
        return [values[i] for i in range(0, count - count % width, width)]
    return None


def size_spread(items, export, curve):
    """(smaller, larger) for the group's size spread: each listed particle's size over age divided by the table's
    curve at the same ages gives its own factor (the shape is shared); the even range of those factors, widened by one
    step at each end, around 1. None when the list is short, the factors disagree over age or there is no spread."""
    if not curve or len(items or []) < SHAPE_LIST_MIN:
        return None
    factors = []
    for particle in items:
        found = ((particle.get("renderers") or {}).get(str(export)) or {}).get("spriteSize") or {}
        rows = found.get("values")
        if not isinstance(rows, list) or len(rows) < 2:
            continue
        ratios = []
        for j, row in enumerate(rows):
            value = num(row[0] if isinstance(row, list) and row else row)
            at = j / (len(rows) - 1) * (len(curve) - 1)
            low = int(math.floor(at))
            high = min(low + 1, len(curve) - 1)
            ref = curve[low] + (curve[high] - curve[low]) * (at - low)
            if value is not None and abs(ref) > 1e-6:
                ratios.append(value / ref)
        if not ratios:
            continue
        mean = sum(ratios) / len(ratios)
        if max(abs(r - mean) for r in ratios) > 1e-3 * max(abs(mean), 1e-6):
            return None                     # this particle's size is not the table's curve scaled
        factors.append(mean)
    if len(factors) < SHAPE_LIST_MIN:
        return None
    low, high = min(factors), max(factors)
    if high - low <= 0.01 * max(abs(high), 1e-6):
        return None
    step = (high - low) / (len(factors) - 1)
    return clean(max(0.0, 1.0 - (low - step))), clean(max(0.0, (high + step) - 1.0))


def mesh_orientation(rend):
    """A mesh renderer's constant orientation as a Blender Euler angle (radians), or None when the export draws it per
    particle or changes it over time. UE (x, y, z, w) -> Blender (w, -x, y, -z): the rotation mirrored through the
    XZ plane (S.R.S, S = diag(1, -1, 1)), the same rotation as the map import's (-w, x, -y, z)."""
    record = rend.get("meshOrientation")
    if not isinstance(record, dict) or not record.get("constant"):
        return None
    if any("rient" in str(x.get("attribute", "")) or x.get("role") == "orientation" for x in (rend.get("runtime") or [])
           if isinstance(x, dict)):
        return None
    value = spawn_value(record)
    if not value or len(value) < 4:
        return None
    x, y, z, w = value[:4]
    length = math.sqrt(x * x + y * y + z * z + w * w)
    if length < SMALL:
        return None
    w, x, y, z = w / length, -x / length, y / length, -z / length
    # quaternion (w, x, y, z) -> XYZ Euler, the order a rotation socket stores (R = Rz . Ry . Rx)
    r00, r01, r02 = 1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)
    r10, r11, r12 = 2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)
    r20, r21, r22 = 2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)
    pitch = math.asin(max(-1.0, min(1.0, -r20)))
    if abs(r20) < 1.0 - 1.0e-9:
        roll, yaw = math.atan2(r21, r22), math.atan2(r10, r00)
    else:                                            # pitch +-90 deg: the roll folds into the yaw
        roll, yaw = 0.0, math.atan2(-r01, r11)
    return [clean(roll), clean(pitch), clean(yaw)]


def camera_offset(rend, kind, result):
    """The renderer's camera offset in cm (toward the camera), or None when the export has none."""
    record = attribute(rend, kind, "cameraOffset")
    if record is None:
        record = (rend.get("attributes") or {}).get("cameraOffset")
    if not isinstance(record, dict):
        return None
    value = spawn_value(record)
    if not value:
        return None
    if not record.get("constant", True) or record.get("curves") or record.get("updateCurves"):
        result.note("spawner_camera_offset", "the camera offset varies; its spawn value %.3f is used" % value[0])
    return clean(value[0]) if abs(value[0]) > SMALL else None


def scale_over_age(rend, kind):
    """True when a mesh renderer's scale changes over the particle's age."""
    if kind != "mesh":
        return False
    record = attribute(rend, kind, "scale")
    if not isinstance(record, dict):
        return False
    if record.get("curves") or record.get("updateCurves"):
        return True
    rows = ((record.get("atAge") or {}).get("values")) or []
    rows = [r for r in rows if isinstance(r, list) and finite([num(v) for v in r])]
    return any(abs(num(a) - num(b)) > 1e-5 * (abs(num(b)) + 1.0) for r in rows[1:] for a, b in zip(r, rows[0]))


def tables_have(tables, emitter, export):
    """True when the tables file holds a block for this emitter's renderer."""
    for entry in (tables or {}).get("emitters") or []:
        if entry.get("name") == emitter.get("name") and str(export) in (entry.get("renderers") or {}):
            return True
    return False


def position_deltas(items, export, ages, lifetimes):
    """Per-particle velocity (cm/s) from the listed position at the first listed age after spawn."""
    out = []
    if len(ages) < 2 or ages[1] <= 0.0:
        return out
    for particle, life in zip(items, lifetimes):
        found = ((particle.get("renderers") or {}).get(str(export)) or {}).get("position") or {}
        spawn, values = vec(found.get("spawn")), found.get("values")
        later = vec(values[1]) if isinstance(values, list) and len(values) > 1 else None
        if spawn is None or later is None or not finite(spawn + later) or not life or life <= 0.0:
            continue
        out.append([(later[i] - spawn[i]) / (ages[1] * life) for i in range(3)])
    return out


def motion_values(result, transforms, source, kind, rend, export, items, motion):
    """Velocity, drag and acceleration. Exact when the export's spawn velocity and update fit are both exact and no
    term was set aside; otherwise the same fields as an approximation, or the list's own velocity."""
    inputs = result.inputs
    reasons = []
    low = mid = high = None
    spawn_velocity = (motion or {}).get("spawnVelocity") or {}
    update = (motion or {}).get("update") or {}
    sim = source.get("simTarget")
    if motion is None:
        if sim == "GPU":
            reasons.append("a GPU emitter has no motion fit: the velocity comes from the listed positions, no forces")
        else:
            position = attribute(rend, kind, "position")
            if isinstance(position, dict) and position.get("updated"):
                reasons.append("the position is updated by a module with no velocity fit: the velocity comes from the "
                               "listed positions, no forces")
    else:
        if spawn_velocity.get("exact") and all(isinstance(spawn_velocity.get(k), list) for k in ("randomLow", "randomMid", "randomHigh")):
            low, mid, high = (vec(spawn_velocity[k]) for k in ("randomLow", "randomMid", "randomHigh"))
            if high is not None and mid is not None and low is not None and not finite(low) and finite(mid + high):
                low = [m * 2.0 - h if not math.isfinite(l) else l for l, m, h in zip(low, mid, high)]
                reasons.append("the spawn velocity at the low end of its random range is undefined (NaN); it is taken as "
                               "the mirror of the high end about the middle")
            elif low is None or high is None or not finite(low + high):
                low = high = None
                reasons.append("the exported spawn velocity has undefined components")
        else:
            reasons.append("the spawn velocity has no exact fit")
        if update.get("exact") is not True:
            reasons.append("the update force fit is not exact (%s)" % (update.get("why") or "no reason given"))
            near = update.get("atOrigin")
            if isinstance(near, dict) and near.get("form") in QUIET_FORMS:
                update = near
            else:
                update = {}
        elif update.get("nonlinearModules") or update.get("fieldTerms"):
            reasons.append("noise or field terms (%s) are set aside in the fit" % ", ".join(update.get("nonlinearModules") or []))
    if low is not None and high is not None:
        inputs["Velocity Box Min"] = [clean(v) for v in low]
        inputs["Velocity Box Max"] = [clean(v) for v in high]
    else:
        ages = (transforms.get("evaluation") or {}).get("normalizedAges") or [0.0, 0.25]
        ages = [num(a, 0.0) for a in ages]
        lives = [num(p.get("lifetime")) for p in items]
        listed_velocity, _ = listed_values(items, export, "velocity", 3)
        rows = listed_velocity or position_deltas(items, export, ages, lives)
        if rows:
            lo, hi = spread_of(rows, 3)
            inputs["Velocity Box Min"], inputs["Velocity Box Max"] = [clean(v) for v in lo], [clean(v) for v in hi]
        elif motion is not None:
            reasons.append("no listed velocity to take the spawn velocity from")
    drag, a_low, a_high = vec(update.get("drag"), 2), vec(update.get("accelRandomLow")), vec(update.get("accelRandomHigh"))
    if drag is not None and a_low is not None and a_high is not None and finite(drag + a_low + a_high):
        inputs["Drag Min"], inputs["Drag Max"] = clean(drag[0]), clean(drag[1])
        mean_a = [0.5 * (a + b) for a, b in zip(a_low, a_high)]
        inputs["Acceleration"] = [clean(v) for v in mean_a]
        if any(abs(a - b) > 1e-3 * (1.0 + abs(m)) for a, b, m in zip(a_low, a_high, mean_a)):
            reasons.append("the acceleration has a random range; the group has one acceleration, its mean")
    inputs.setdefault("Gravity Min", 0.0)
    inputs.setdefault("Gravity Max", 0.0)
    result.quality = "approx" if reasons else "exact"
    if reasons:
        result.note("spawner_motion_approx", "; ".join(reasons))
    result.meta["motion"] = reasons


def values(transforms, emitter, renderer, tables=None, overrides=None, context="notify", window=None, groups=True):
    """`(inputs, quality, code)` for one renderer: the rule's inputs and their quality ("exact" or "approx" motion), or
    `({}, None, code)` when the renderer keeps its per-particle objects."""
    found = plan(transforms, emitter, renderer, tables, overrides, context, window, groups)
    if found.code is not None:
        return {}, None, found.code
    return found.as_tuple()


# ---------------------------------------------------------------------- a listed entry beside the rule

SCHEDULE_KEYS = ("Burst Time", "Rate Start", "Rate Phase", "Emit Stop", "Loop Duration", "Loop Count", "Max Particles")


def merge_listed(listed_inputs, game_inputs):
    """A hand-listed entry's inputs with the game's loop and schedule values on top (the game's win where both exist);
    every other value stays the listed one."""
    merged = dict(listed_inputs)
    for key in SCHEDULE_KEYS:
        if key in game_inputs:
            merged[key] = game_inputs[key]
    return merged
