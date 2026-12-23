"""Ribbons from the extractor's `particleAges` and the two-UV-set path.

* **Particles.** A ribbon renderer's `particleAges` lists the normalized age of each particle of one ribbon at steady
  state, head (newest) to tail. The spine (`spine.points`, sampled at the five ages) is resampled at those ages --
  linearly, so the polyline is unchanged -- and the strip gets one vertex pair per particle; the `M_SimpleEffect_R`
  per-vertex values are read at the particle ages (the curve tables, when they reproduce the samples).
* **Two UV sets** (a row opts in with `ribbon.uv` `two_sets`): UV0 = frame A, UV1 = frame B, both (U, 1 - side);
  `UseUVInputs` is the row's. Frame A for the default distribution `ScaledUsingRibbonSegmentLength`: U0 = dist / L x
  scale + offset, stretched by L / (L - lead - trail) and shifted by -lead / (L - lead - trail) for a `SmoothTransition`
  edge, lead / trail the parts of the end segments the end particles' ages leave (UE 4.26's per-ribbon rule:
  **reasoned from UE 4.26, not checked against the game** -- reported `frame_a_unverified`). An edge mode the settings
  do not write is `Locked` (UE's struct default; the export writes non-defaults only -- reported). A per-particle U
  override is not built here: the `M_SimpleEffect_R` U0 forms or frame B stand, reported.
* **`ScaledUniformly` + a `SmoothTransition` edge** (`frame_a_uniform`; `simpleeffect_r.u0_values` calls it): U0 is
  uniform in the particle index, U0_i = (i - lead) / (S - lead - trail) x scale + offset, S = N - 1 segments, lead / trail =
  `edge_part` for a `SmoothTransition` edge, else 0. The leading edge is checked against Daniya's ribbons in game (the game's per-ribbon
  U0Scale / U0Offset to 6.7e-8); the trailing edge is reasoned (UE 4.26). For equal segments it equals the distance-based
  frame A. `ScaledUniformly` with no `SmoothTransition` edge, an enabled override or no particle ages is not built here.
"""

from mathutils import Vector

SEGMENT = "ScaledUsingRibbonSegmentLength"
UNIFORM = "ScaledUniformly"
SMOOTH, LOCKED = "SmoothTransition", "Locked"
TWO_SETS = "two_sets"


def mode(settings, key, default):
    return str((settings or {}).get(key) or default).split("::")[-1]


def resample(points, widths, ages):
    """The spine (and widths) at the particle ages, linear between the spine's own sample ages."""
    from . import simpleeffect_r
    spine_ages = simpleeffect_r.ages_of(len(points))

    def at(values, age):
        for (a0, v0), (a1, v1) in zip(zip(spine_ages, values), zip(spine_ages[1:], values[1:])):
            if a0 <= age <= a1:
                f = 0.0 if a1 == a0 else (age - a0) / (a1 - a0)
                return v0 + (v1 - v0) * f
        return values[0] if age < spine_ages[0] else values[-1]

    vectors = [Vector(p) for p in points]
    return ([list(at(vectors, a)) for a in ages], [float(at(list(map(float, widths)), a)) for a in ages])


def particle_ages(record):
    """The `particleAges` normalized ages (head to tail), or None."""
    found = (record.get("particleAges") or {}).get("normalizedAges") if isinstance(record, dict) else None
    if not found or len(found) < 2 or any(not isinstance(a, (int, float)) for a in found):
        return None
    return [float(a) for a in found]


def edge_part(ages, leading):
    """The fraction of the end segment a SmoothTransition edge leaves (UE 4.26's per-ribbon rule)."""
    if leading:
        step = ages[1] - ages[0]
        off = step - ages[0] if ages[0] < step else 0.0
    else:
        step = ages[-1] - ages[-2]
        off = step - (1.0 - ages[-1]) if (1.0 - ages[-1]) < step else 0.0
    return off / step if step > 0 else 0.0


def frame_a(plan):
    """(U0 per point, report kind, code, message) for the two-UV-set path, or None to fall back."""
    from . import simpleeffect_r
    settings = (plan.get("u0") or {}).get("settings") or {}
    ages = plan.get("ages")
    distribution = mode(settings, "DistributionMode", SEGMENT)
    if settings.get("bEnablePerParticleUOverride") or distribution != SEGMENT or ages is None:
        return None
    dist = simpleeffect_r.distances(plan["points"])
    total = dist[-1]
    if total <= 1e-12 or len(dist) < 2:
        return None
    leading, trailing = mode(settings, "LeadingEdgeMode", LOCKED), mode(settings, "TrailingEdgeMode", LOCKED)
    lead_d = dist[1] * edge_part(ages, True) if leading == SMOOTH else 0.0
    trail_d = (dist[-1] - dist[-2]) * edge_part(ages, False) if trailing == SMOOTH else 0.0
    available = total - (lead_d + trail_d)
    if available <= 1e-12:
        return None
    stretch = total / available
    shift = -(lead_d / total) * stretch
    scale = float(((settings.get("Scale") or {}).get("X")) or 1.0)
    offset = float(((settings.get("Offset") or {}).get("X")) or 0.0)
    u0 = [(d / total * stretch + shift) * scale + offset for d in dist]
    written = [k for k in ("LeadingEdgeMode", "TrailingEdgeMode") if k in settings]
    return (u0, "warn", "frame_a_unverified",
            "UV0 = frame A (%s, edges %s / %s%s, stretch %s, shift %s): the SmoothTransition terms are reasoned "
            "from UE 4.26, not checked in the game" % (SEGMENT, leading, trailing,
                                             "" if len(written) == 2 else ", unwritten edges taken as Locked",
                                             round(stretch, 5), round(shift, 5)))


def frame_a_uniform(plan):
    """(U0 per point, "note", "u0_scaled_uniformly", message) for `ScaledUniformly` with a `SmoothTransition` edge, or None.

    None for any other distribution, both edges `Locked` / unwritten, an enabled per-particle U override, `plan["ages"]` missing
    or not one per point, fewer than two points, or a span S - lead - trail <= 1e-12 (the caller's own U0 forms stand)."""
    settings = (plan.get("u0") or {}).get("settings") or {}
    ages = plan.get("ages")
    points = plan.get("points") or []
    if mode(settings, "DistributionMode", SEGMENT) != UNIFORM or settings.get("bEnablePerParticleUOverride"):
        return None
    if ages is None or len(points) < 2 or len(ages) != len(points):
        return None
    leading, trailing = mode(settings, "LeadingEdgeMode", LOCKED), mode(settings, "TrailingEdgeMode", LOCKED)
    if SMOOTH not in (leading, trailing):
        return None
    lead = edge_part(ages, True) if leading == SMOOTH else 0.0
    trail = edge_part(ages, False) if trailing == SMOOTH else 0.0
    span = (len(points) - 1) - lead - trail
    if span <= 1e-12:
        return None
    scale = float(((settings.get("Scale") or {}).get("X")) or 1.0)
    offset = float(((settings.get("Offset") or {}).get("X")) or 0.0)
    u0 = [((i - lead) / span) * scale + offset for i in range(len(points))]
    written = [k for k in ("LeadingEdgeMode", "TrailingEdgeMode") if k in settings]
    return (u0, "note", "u0_scaled_uniformly",
            "UV0 = frame A (%s, edges %s / %s%s, lead %s, trail %s): U0 = (i - lead) / (segments - lead - trail); leading edge "
            "checked in game on Daniya's trail, trailing reasoned (UE 4.26)" % (UNIFORM, leading, trailing,
                                                                      "" if len(written) == 2 else ", unwritten edges taken as Locked",
                                                                      round(lead, 5), round(trail, 5)))
