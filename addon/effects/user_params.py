"""A Niagara DataAsset's `FloatParameters` override the system's `User.*` parameters.

In game, the effect's script hands the DataAsset's `FloatParameters` (each a constant, or a curve over the effect's
`PassTime`) to the engine every tick, which sets them as the system's `User.<Key>`. The extractor folds every `User.*` at the system's own default (the transforms file's
`userDefaults`), so its values and tables are those of the defaults.

What the placer can redo without the extractor: a material-input component whose per-channel `runtime` row reads
**only the overridden parameter and one curve sampled at it** (`call:<curve>`; new = k x LUT(override)), or **only the
parameter** (new = k x override, read as linear), and whose default value is constant over the age; k = the folded
value over LUT(default) (or the default). k = 1 is the curve sample itself, e.g. Shouanren Field1 `BatchedlIZI001`
Color = `LerpColor(User.Lerp)`. The rewrite goes into the transforms record (value, `atAge`, the particle list) and,
as `rows`, into the renderer's curve table. Every other use of an overridden parameter (a scale, a folded alpha) is
returned as unresolved: the tables keep the default there.

Time: a curve is read at `PASS_TIME` (the effect's start), and held. In game Shouanren's `User.Lerp` reads 1.0 at
system age 5.874 s, which a literal loop wrap of `PassTime` (`LoopTime` 1.001 s) would put near 0.14; whether the
colour cycles in game is not known. The report lists every curve's range, so a held value that
is not the whole story is visible.
"""

import copy as copying

from . import niagara_curves

PREFIX = "User."
PASS_TIME = 0.0                 # the effect's PassTime the curves are read at (held over the effect's life)
TOLERANCE = 1e-5                # relative: the default value constant over age, k = 1 ("exact")
COMPONENTS = {"color": "rgba"}  # channel letters per materialInputs key; the rest are xyzw
OTHER_BLOCKS = ("ColorParameters", "VectorParameters")   # vector User.* overrides: reported, not applied


# ---------------------------------------------------------------------- the DataAsset

def read(properties):
    """({"User.<Key>": {"constant", "keys" [(time, value, interp)] or None}} from a DataAsset's `FloatParameters`,
    ["<block> <Key>" of its colour / vector parameters]): those are not applied (reported)."""
    found = {}
    for entry in (properties or {}).get("FloatParameters") or []:
        key, value = entry.get("Key"), entry.get("Value") or {}
        if not key:
            continue
        keys = None
        if value.get("bUseCurve"):
            raw = ((value.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or []
            keys = sorted((float(k.get("Time", 0.0)), float(k.get("Value", 0.0)),
                           str(k.get("InterpMode") or "RCIM_Linear")) for k in raw)
        found[PREFIX + str(key)] = {"constant": float(value.get("Constant", 0.0)), "keys": keys or None}
    other = ["%s %s" % (block, entry.get("Key")) for block in OTHER_BLOCKS
             for entry in (properties or {}).get(block) or [] if isinstance(entry, dict)]
    return found, other


def curve_at(keys, t):
    """A rich curve's value at `t`: linear (cubic read as linear) or constant between keys, constant outside."""
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0, mode), (t1, v1, _m) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            if t1 == t0 or mode == "RCIM_Constant":
                return v0 if t < t1 else v1
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return keys[-1][1]


def value_at(param, t=PASS_TIME):
    return curve_at(param["keys"], t) if param.get("keys") else param["constant"]


def describe(name, param, t=PASS_TIME):
    """`User.Lerp` = 1 (curve 0.05 -> 1, 1 -> 0, 1.3 -> 0.6, read at PassTime 0)."""
    if not param.get("keys"):
        return "%s = %g (constant)" % (name, param["constant"])
    keys = ", ".join("%g -> %g" % (k[0], round(k[1], 6)) for k in param["keys"])
    cubic = any(k[2] == "RCIM_Cubic" for k in param["keys"])
    return "%s = %g (curve %s%s, read at PassTime %g)" % (name, round(value_at(param, t), 6), keys,
                                                        "; cubic keys read as linear" if cubic else "", t)


def varies(param):
    keys = param.get("keys") or []
    return len({round(k[1], 9) for k in keys}) > 1


# ---------------------------------------------------------------------- the transforms record

def channels(entry, key):
    letters = COMPONENTS.get(key, "xyzw")
    attribute = str(entry.get("attribute") or key)
    return ["%s.%s" % (attribute, c) for c in letters]


def runtime_rows(holder, record):
    rows = list((holder or {}).get("runtime") or []) + list((record or {}).get("runtime") or [])
    return {str(r.get("attribute")): set(r.get("inputs") or []) for r in rows if isinstance(r, dict)}


def default_component(entry, c):
    """The component's folded value when it is the same at spawn and every sampled age, else None."""
    value = entry.get("value") or []
    if c < len(value) and value[c] is not None:
        return float(value[c])
    at = entry.get("atAge") or {}
    column = [row[c] if row is not None and c < len(row) else None for row in at.get("values") or []]
    spawn = at.get("spawn") or []
    if c < len(spawn):
        column.append(spawn[c])
    if not column or None in column:
        return None
    first = float(column[0])
    if any(abs(float(v) - first) > TOLERANCE * max(1.0, abs(first)) for v in column):
        return None
    return first


def plan_entry(entry, key, record, holder, overrides, defaults):
    """({component: (new value, k, parameter, curve call or None, override, ratio)}, [unresolved parameters]) for one
    attribute. A component is rewritten when its runtime row reads only the overridden parameter and one curve
    sampled at it (new = k x LUT(override)), or only the parameter (new = k x override); k = the folded value over its
    value at the default. A parameter is resolved when every component whose row reads it was rewritten."""
    used = [u for u in entry.get("userDefaults") or [] if u in overrides]
    if not used:
        return {}, []
    rows = runtime_rows(holder, record)
    names = channels(entry, key)
    curves = [c for c in list(entry.get("curves") or []) + list(entry.get("updateCurves") or []) if c.get("lut")]
    done = {}
    for c, channel in enumerate(names):
        inputs = rows.get(channel) or set()
        was = default_component(entry, c)
        if was is None:
            continue
        for parameter in used:
            if parameter not in inputs or parameter not in defaults:
                continue
            found = None
            if inputs == {parameter}:
                found = (float(defaults[parameter]), overrides[parameter], None)
            else:
                for curve in curves:
                    if curve.get("input") == parameter and inputs == {parameter, "call:" + str(curve.get("call"))}:
                        old = niagara_curves.channel(niagara_curves.lut_at(curve, float(defaults[parameter])), c)
                        new = niagara_curves.channel(niagara_curves.lut_at(curve, overrides[parameter]), c)
                        if old is not None and new is not None:
                            found = (old, new, curve.get("call"))
                        break
            if found is None or abs(found[0]) < 1e-9:
                continue
            k = was / found[0]
            # (new value, k, parameter, curve call, override, ratio new / old for a list particle's own value)
            done[c] = (k * found[1], k, parameter, found[2], overrides[parameter], found[1] / found[0])
    left = []
    for parameter in used:
        reading = [c for c, ch in enumerate(names) if parameter in (rows.get(ch) or ())]
        if not reading or any(c not in done or done[c][2] != parameter for c in reading):
            left.append(parameter)
    return done, left


def rewrite_entry(entry, done):
    """A copy of the attribute with the rewritten components in `value` and `atAge` (and the curves' `curveInputs`
    at the override, so a dense series agrees)."""
    entry = dict(entry)
    size = max(len(entry.get("value") or []), 1 + max(done))
    value = (list(entry.get("value") or []) + [None] * size)[:size]
    for c, item in done.items():
        value[c] = item[0]
    entry["value"] = value
    entry["constant"] = None not in value
    at = entry.get("atAge")
    if isinstance(at, dict):
        at = dict(at)
        at["spawn"] = set_components(at.get("spawn"), done)
        at["values"] = [set_components(row, done) for row in at.get("values") or []]
        inputs = dict(at.get("curveInputs") or {})
        for _new, _k, _parameter, call, override, _ratio in done.values():
            if call in inputs:
                inputs[call] = [override] * len(inputs[call] or [])
        at["curveInputs"] = inputs
        entry["atAge"] = at
    return entry


def set_components(row, done):
    if row is None:
        return row
    row = list(row)
    for c, item in done.items():
        if c < len(row):
            row[c] = item[0]
    return row


def scale_components(row, done):
    """A list particle's own row with each rewritten component times LUT(override) / LUT(default): its own k kept
    (a per-particle spread survives)."""
    if row is None:
        return row
    row = list(row)
    for c, item in done.items():
        if c < len(row) and row[c] is not None:
            row[c] = float(row[c]) * item[5]
    return row


HOLDERS = ("materialInputs", "attributes")


def plan_record(record, overrides, defaults):
    """{attribute key: {component: (new, k, parameter, call, override, ratio)}}, {parameter: [where it stays at its default]} for one
    renderer record."""
    rewrites, unresolved = {}, {}
    for holder_key in HOLDERS:
        holder = (record or {}).get(holder_key)
        if not isinstance(holder, dict):
            continue
        for key, entry in holder.items():
            if not isinstance(entry, dict) or "userDefaults" not in entry:
                continue
            done, left = plan_entry(entry, key, record, holder, overrides, defaults)
            if done:
                rewrites[key] = done
            for parameter in left:
                unresolved.setdefault(parameter, []).append(key)
    for key, entry in (record or {}).items():
        # A mesh renderer's own scale / position / orientation.
        if key in HOLDERS or not isinstance(entry, dict):
            continue
        for parameter in entry.get("userDefaults") or []:
            if parameter in overrides:
                unresolved.setdefault(parameter, []).append(key)
    return rewrites, unresolved


def apply_record(record, rewrites):
    record = copying.deepcopy(record)
    for holder_key in HOLDERS:
        holder = record.get(holder_key)
        if not isinstance(holder, dict):
            continue
        for key, done in rewrites.items():
            if isinstance(holder.get(key), dict):
                holder[key] = rewrite_entry(holder[key], done)
    return record


def apply(transforms, overrides):
    """(transforms with the overrides applied, {export: {key: {component: (new, k, parameter, call, override, ratio)}}},
    {export: {parameter: [attributes left at the default]}}, {parameter: value}) for one system and one DataAsset's
    parameters. The file is not changed; an override equal to the default changes nothing."""
    defaults = {k: float(v) for k, v in ((transforms or {}).get("userDefaults") or {}).items()
                if isinstance(v, (int, float))}
    values = {name: float(value_at(param)) for name, param in overrides.items()}
    differ = {n: v for n, v in values.items() if n not in defaults or abs(v - defaults[n]) > 1e-9}
    if not transforms or not differ:
        return transforms, {}, {}, values
    out = dict(transforms)
    emitters, rewrites, unresolved = [], {}, {}
    from .niagara_values import RENDERER_LISTS
    for emitter in transforms.get("emitters") or []:
        changed = dict(emitter)
        mine = {}
        for list_key in RENDERER_LISTS:
            renderers = []
            for record in emitter.get(list_key) or []:
                export = record.get("export")
                done, left = plan_record(record, differ, defaults)
                if left:
                    unresolved[export] = left
                if done:
                    rewrites[export] = mine[str(export)] = done
                    record = apply_record(record, done)
                renderers.append(record)
            changed[list_key] = renderers
        if mine and isinstance(emitter.get("particles"), dict):
            changed["particles"] = particles_with(emitter["particles"], mine)
        emitters.append(changed)
    out["emitters"] = emitters
    return out, rewrites, unresolved, values


def particles_with(block, mine):
    """The version-5 particle list with the rewritten components in each particle's renderer values."""
    block = dict(block)
    found = []
    for particle in block.get("list") or []:
        particle = dict(particle)
        renderers = dict(particle.get("renderers") or {})
        for export, keys in mine.items():
            values = renderers.get(export)
            if not isinstance(values, dict):
                continue
            values = dict(values)
            for key, done in keys.items():
                sampled = values.get(key)
                if isinstance(sampled, dict):
                    values[key] = dict(sampled, spawn=scale_components(sampled.get("spawn"), done),
                                       values=[scale_components(r, done) for r in sampled.get("values") or []])
            renderers[export] = values
        particle["renderers"] = renderers
        found.append(particle)
    block["list"] = found
    return block


# ---------------------------------------------------------------------- the curve table

def table_rows(rewrites, export):
    """{"rows": {table attribute key: {component: value}}, "tag": name part} for a renderer's curve table, or None."""
    done = rewrites.get(export) if rewrites else None
    if not done:
        return None
    used = {v[2]: v[4] for comps in done.values() for v in comps.values()}
    return {"rows": {key: {c: float(v[0]) for c, v in comps.items()} for key, comps in done.items()},
            "tag": tag(used)}


def tag(values):
    """A short, stable name part for a table rewritten with these parameter values ("Lerp1")."""
    return "_".join("%s%s" % (n[len(PREFIX):] if n.startswith(PREFIX) else n, ("%.4g" % v).replace(".", "p"))
                    for n, v in sorted(values.items()))


def with_rows(lay, user, attributes):
    """A copy of a curve-table layout with the rewritten components set on every row and block (`attributes`: the
    tables' {file key: (table attribute, components)}); its `overrides` gain "User_<tag>", so the table object is
    not shared with the defaults' table. A component the table keeps symbolic stays out."""
    import numpy as np
    if not lay or not user:
        return lay
    out = dict(lay)
    out["attributes"] = dict(lay["attributes"])
    changed = False
    for key, comps in user["rows"].items():
        name = (attributes.get(key) or (None,))[0]
        if name not in out["attributes"]:
            continue                    # not in the table (symbolic): the transforms constant carries it
        array = out["attributes"][name].copy()
        for c, value in comps.items():
            array[:, c] = np.float32(value)
        out["attributes"][name] = array
        changed = True
    if not changed:
        return lay
    out["overrides"] = list(lay.get("overrides") or []) + ["User_" + user["tag"]]
    return out
