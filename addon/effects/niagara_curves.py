"""A particle attribute from the transforms file's baked curve tables.

Each curve row of a material input carries its whole baked table (`lut`, one list of channels per sample), the input
range it covers (`lutTime`) and, per sampled age, the value its input has (`atAge.curveInputs`). The file does not
say how the curves combine into the attribute (Lupa's burst alpha is Color.a x Scale Alpha x AlphaScale), so a
component is taken from the tables only when a **product of some of its listed curves times one constant**
reproduces all five sampled values (`atAge.values`, within `TOLERANCE`); the smallest such product wins. Otherwise
the component keeps its five samples. A curve's input between the sampled ages is read linearly from
`curveInputs` -- accepted only when those are linear in the age (normalized age, the common case).

LUT lookup (the extractor's rule): index = (input - lutTime[0]) / (lutTime[1] - lutTime[0]) x (samples - 1),
linear, clamped. A 4-channel curve feeds component c; a 3-channel one components 0-2; a 1-channel one every
component.
"""

from itertools import combinations

AGES = (0.0, 0.25, 0.5, 0.75, 1.0)
TOLERANCE = 1e-4                 # relative, on the five sampled values
DENSE = 21                       # ages of a keyed series built from the tables (every 0.05 of the life)


def lut_at(curve, value):
    table, span = curve.get("lut") or [], curve.get("lutTime") or [0.0, 1.0]
    if not table:
        return None
    width = float(span[1]) - float(span[0])
    t = 0.0 if width == 0 else (float(value) - float(span[0])) / width
    t = min(max(t, 0.0), 1.0) * (len(table) - 1)
    i = min(int(t), len(table) - 2) if len(table) > 1 else 0
    f = t - i
    a, b = table[i], table[min(i + 1, len(table) - 1)]
    return [float(x) + (float(y) - float(x)) * f for x, y in zip(a, b)]


def channel(row, component):
    if row is None:
        return None
    if len(row) == 1:
        return row[0]
    return row[component] if component < len(row) else None


def input_function(samples):
    """The curve's input as a function of the age, from its five sampled inputs; None when not linear."""
    if not samples or len(samples) != len(AGES) or any(s is None for s in samples):
        return None
    start, end = float(samples[0]), float(samples[-1])
    for age, s in zip(AGES, samples):
        if abs(start + (end - start) * age - float(s)) > 1e-5 * max(1.0, abs(end), abs(start)):
            return None
    return lambda age, start=start, end=end: start + (end - start) * age


def curves_of(entry):
    """[(curve row, input function)] of an attribute's tabled curves whose input is known over the age."""
    inputs = ((entry or {}).get("atAge") or {}).get("curveInputs") or {}
    found, seen = [], set()
    for curve in list(entry.get("curves") or []) + list(entry.get("updateCurves") or []):
        call = curve.get("call")
        if call in seen or not curve.get("lut"):
            continue
        seen.add(call)
        function = input_function(inputs.get(call))
        if function is not None:
            found.append((curve, function))
    return found


def component_function(entry, component):
    """age -> value for one component from the tables, or None (keeps the five samples)."""
    rows = ((entry or {}).get("atAge") or {}).get("values") or []
    if len(rows) != len(AGES):
        return None
    want = [row[component] if row is not None and component < len(row) else None for row in rows]
    if None in want:
        return None
    candidates = curves_of(entry)
    for size in range(1, len(candidates) + 1):
        for subset in combinations(candidates, size):
            def product(age, subset=subset):
                value = 1.0
                for curve, function in subset:
                    picked = channel(lut_at(curve, function(age)), component)
                    if picked is None:
                        return None
                    value *= picked
                return value
            got = [product(a) for a in AGES]
            if None in got:
                continue
            pivot = max(range(len(AGES)), key=lambda i: abs(got[i]))
            if abs(got[pivot]) < 1e-9:
                continue
            k = float(want[pivot]) / got[pivot]
            if all(abs(k * g - float(w)) <= TOLERANCE * max(1.0, abs(float(w))) for g, w in zip(got, want)):
                return lambda age, product=product, k=k: k * product(age)
    return None


def dense_series(entry, component):
    """[(age, value)] at `DENSE` ages from the tables, or None."""
    function = component_function(entry, component)
    if function is None:
        return None
    ages = [i / (DENSE - 1) for i in range(DENSE)]
    return [(age, float(function(age))) for age in ages]
