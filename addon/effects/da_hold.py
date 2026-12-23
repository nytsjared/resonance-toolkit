"""The visible value of a DataAsset-evaluated system (no bpy).

A DataAsset's transforms file evaluates the system with the DataAsset's User.* parameters; a curve parameter is read at
the pass time, where a fade-in curve is often still 0, so its renderers come out invisible. The file also gives each
curve parameter's value where it holds (`holdValue`, where the effect's loop starts). When every user parameter a
renderer depends on holds at the system's own default, the renderer's values while the effect holds are the system
file's: those are taken for that renderer (its value records, the listed particles' values of the same attributes, and
its curve-table entry). Otherwise the DataAsset's values stay and the renderer is reported.
"""

import copy

TOLERANCE = 1.0e-6


def _records(renderer):
    """{attribute: record} of a renderer's records that name the user parameters they read."""
    found = {}
    for source in ((renderer.get("attributes") or {}), renderer, (renderer.get("materialInputs") or {})):
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(value.get("userDefaults"), list):
                found.setdefault(key, value)
    return found


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) <= TOLERANCE * (1.0 + abs(float(b)))
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _renderers(emitter):
    for kind in ("spriteRenderers", "meshRenderers", "ribbonRenderers"):
        for renderer in emitter.get(kind) or []:
            if isinstance(renderer, dict):
                yield kind, renderer


def plan(asset_data, base_data):
    """[(emitter name, export, kind, attributes, held parameters)] to take from the system file, and
    [(emitter name, export, reason)] left on the DataAsset's values although a parameter changes after the pass time."""
    user = (asset_data or {}).get("userParameters") or {}
    params = {p.get("name"): p for p in user.get("parameters") or [] if isinstance(p, dict)}
    defaults = (base_data or {}).get("userDefaults") or {}
    base_emitters = {e.get("name"): e for e in (base_data or {}).get("emitters") or []}
    take, left = [], []
    for emitter in (asset_data or {}).get("emitters") or []:
        for kind, renderer in _renderers(emitter):
            records = _records(renderer)
            used = sorted({n for r in records.values() for n in r["userDefaults"]})
            moving = [n for n in used if (params.get(n) or {}).get("source") == "curve"
                      and "holdValue" in params[n] and not _same(params[n].get("value"), params[n]["holdValue"])]
            if not moving:
                continue
            export = renderer.get("export")
            base_emitter = base_emitters.get(emitter.get("name"))
            base_renderer = None
            if base_emitter is not None:
                base_renderer = next((r for _k, r in _renderers(base_emitter) if r.get("export") == export), None)
            if base_renderer is None:
                left.append((emitter.get("name"), export, "the system file has no such renderer"))
                continue
            differ = []
            for name in used:
                p = params.get(name)
                held = defaults.get(name) if p is None else (p.get("holdValue") if p.get("source") == "curve" else p.get("value"))
                if name not in defaults or not _same(held, defaults[name]):
                    differ.append(name)
            if differ:
                left.append((emitter.get("name"), export, "%s hold away from the system default" % ", ".join(differ)))
                continue
            take.append((emitter.get("name"), export, kind, sorted(records), moving))
    return take, left


def apply(asset_data, base_data):
    """(data, taken, left): `data` is `asset_data` itself when nothing is taken, else a copy with the taken renderers'
    records and listed particle values from the system file. `taken` / `left` as `plan`."""
    take, left = plan(asset_data, base_data)
    if not take:
        return asset_data, take, left
    data = copy.deepcopy(asset_data)
    base_emitters = {e.get("name"): e for e in base_data.get("emitters") or []}
    emitters = {e.get("name"): e for e in data.get("emitters") or []}
    for name, export, kind, attributes, _moving in take:
        emitter, base_emitter = emitters[name], base_emitters[name]
        renderers = emitter.get(kind) or []
        base_renderer = next(r for _k, r in _renderers(base_emitter) if r.get("export") == export)
        for i, renderer in enumerate(renderers):
            if renderer.get("export") == export:
                renderers[i] = copy.deepcopy(base_renderer)
        key = str(export)
        listed = ((emitter.get("particles") or {}).get("list")) or []
        base_listed = ((base_emitter.get("particles") or {}).get("list")) or []
        same_length = len(listed) == len(base_listed)
        for i, particle in enumerate(listed):
            values = (particle.get("renderers") or {}).get(key)
            if not isinstance(values, dict):
                continue
            base_values = ((base_listed[i].get("renderers") or {}).get(key) or {}) if same_length else {}
            for attribute in attributes:
                if attribute in base_values:
                    values[attribute] = copy.deepcopy(base_values[attribute])
                else:
                    values.pop(attribute, None)      # the renderer's record (now the system file's) stands in
    data["heldFromSystem"] = [{"emitter": n, "export": e, "attributes": a, "parameters": m} for n, e, _k, a, m in take]
    return data, take, left


def apply_tables(asset_tables, base_tables, taken):
    """The DataAsset's tables with the taken renderers' entries from the system's tables file (a copy when changed)."""
    if not taken or not isinstance(asset_tables, dict) or not isinstance(base_tables, dict):
        return asset_tables
    exports = {str(e.get("export")) for e in taken} if isinstance(taken[0], dict) else {str(t[1]) for t in taken}
    base = {}
    for emitter in base_tables.get("emitters") or []:
        for key, entry in (emitter.get("renderers") or {}).items():
            if key in exports:
                base[key] = entry
    if not base:
        return asset_tables
    data = copy.deepcopy(asset_tables)
    for emitter in data.get("emitters") or []:
        renderers = emitter.get("renderers") or {}
        for key in list(renderers):
            if key in base:
                renderers[key] = copy.deepcopy(base[key])
    return data
