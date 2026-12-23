"""Light glows: the soft sphere lamps (the volumetric light sphere masters) placed as visible meshes.

A row of `data/master_map.json` with `map.point_attributes` {attribute: [parameter, ...]} marks a master whose
placements carry their own values. Every sphere of a place wears one shared material; its colour, size and fade come
from point attributes of the instancer instead of one material per lamp.

* A placement's value of a parameter is the master's default, under the material instance's chain, under the
  placement's own override of its first slot (`override_materials`).
* One to three parameters of an attribute make a vector (missing ones 0); a colour parameter makes a colour. An
  entry `"1 - Name"` writes the complement of that value; `"Name.R"` (G, B, A) one component of a vector parameter.
* The points go to the visible collection `<place> <shown_label>` (the row's `map.shown_label`), not to the hidden
  see-through one.
* A row's `map.bp_properties` {"bp": blueprint package, "properties": {blueprint property: parameter}}: a placement
  of that blueprint takes the blueprint's own defaults between the instance's chain and its own override, so the order
  is master defaults, instance chain, blueprint defaults, the placement's override. A texture property is a picture
  parameter: the picture a placement names comes from its own override (`map_scene_materials.picture_packages` gives
  it a material copy of its own, `map.override_pictures`); the blueprint's picture applies only through that override.
* A row's `map.report` {"noun", "flicker" [switches], "unbuilt_values" [parameters], "night_only" parameter}: what the
  import's report line counts for the row's placements (`tally`, `report_lines`).
"""

from pathlib import Path

from ..core import json_read
from . import map_materials, map_scene_materials as scene_materials

POINT_VALUES = 8            # index of a point's glow values in the tuple `map_instancing.collect` builds (after the box)


def rows_of(ctx):
    """{master package: row} for the routed rows with point attributes whose template the world file has (without
    it the placements keep the hidden see-through collection: the stand-in material would draw them solid)."""
    table = getattr(ctx, "row_table", None)
    if table is None:
        table = scene_materials.rows()
    found = getattr(ctx, "templates", None)
    return {master: row for master, (_name, row) in table.items()
            if isinstance(row["map"].get("point_attributes"), dict)
            and (found is None or row.get("template") in found)}


def _override_values(override):
    """{name: number or (r, g, b, a)} from a placement's dynamic material override, or {}."""
    found = {}
    if not isinstance(override, dict):
        return found
    for item in override.get("scalar") or ():
        found[item["ParameterInfo"]["Name"]] = float(item["ParameterValue"])
    for item in override.get("vector") or ():
        c = item["ParameterValue"]
        found[item["ParameterInfo"]["Name"]] = (float(c.get("R", 0.0)), float(c.get("G", 0.0)),
                                                float(c.get("B", 0.0)), float(c.get("A", 1.0)))
    return found


class Attributes(dict):
    """The attribute values of one placement; `facts` holds what the report counts."""
    facts = None


def blueprint_values(package, names, export_root, cache):
    """({parameter: number or (r, g, b, a)}, {parameter: texture package}) of a blueprint's own defaults for the
    properties `names` {property: parameter}; empty when the blueprint is not in the export."""
    key = ("blueprint", package)
    if key not in cache:
        data = json_read.load(Path(export_root) / (json_read.clean_texture_path(package) + ".json"))
        found = {}
        for item in data if isinstance(data, list) else ():
            if isinstance(item, dict) and str(item.get("Name", "")).startswith("Default__"):
                found = item.get("Properties") or {}
                break
        cache[key] = found
    numbers, textures = {}, {}
    for name, parameter in names.items():
        value = cache[key].get(name)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            numbers[parameter] = float(value)
        elif isinstance(value, dict) and "ObjectPath" in value:
            textures[parameter] = json_read.clean_texture_path(value["ObjectPath"])
        elif isinstance(value, dict) and "R" in value:
            numbers[parameter] = (float(value["R"]), float(value.get("G", 0.0)), float(value.get("B", 0.0)),
                                  float(value.get("A", 1.0)))
    return numbers, textures


def _read(name, values):
    """One parameter's value, or None when neither the master, the chain nor the override has it."""
    if name.startswith("1 - "):
        inner = _read(name[4:], values)
        return None if not isinstance(inner, float) else 1.0 - inner
    base, _dot, part = name.partition(".")
    if part and part in ("R", "G", "B", "A"):                       # one component of a vector parameter
        whole = values.get(base)
        return float(whole["RGBA".index(part)]) if isinstance(whole, tuple) and len(whole) > "RGBA".index(part) else None
    return values.get(name)


def _attribute(names, values):
    """(kind, value) of one attribute: ("color", (r, g, b, a)) or ("vector", (x, y, z))."""
    found = [_read(n, values) for n in names]
    if len(names) == 1 and isinstance(found[0], tuple):
        c = found[0]
        return "color", (c[0], c[1], c[2], 1.0)
    return "vector", tuple((v if isinstance(v, float) else 0.0) for v in (found + [0.0, 0.0, 0.0])[:3])


def source_of(entry, mesh_entry, materials, export_root, cache, rows):
    """(shown label, {attribute: (kind, value)}) for a placement whose first slot material's master is a row with
    point attributes, else None. `cache` {package: values} holds the instance values read from the export. The
    attribute dict's `facts` {master, package, flicker, unbuilt, night_only} is what the report counts."""
    packages = map_materials.slot_packages(entry, mesh_entry, materials)
    if not packages or not packages[0]:
        return None
    package = packages[0]
    master = scene_materials.master_of(package, export_root, cache.setdefault("master", {}))
    row = rows.get(master) if master else None
    if row is None:
        return None
    held = cache.setdefault("values", {}).get(package)
    if held is None:
        read = scene_materials.values_of(package, export_root, row)
        held = cache["values"][package] = (dict(read.scalars, **read.colors), dict(read.switches))
    values, switches = dict(held[0]), held[1]
    block = row["map"]
    override = (entry.get("override_materials") or [None])[0]
    source = block.get("bp_properties")
    if source and json_read.clean_texture_path(entry.get("bp_class") or "") == json_read.clean_texture_path(
            source["bp"]):
        numbers, _pictures = blueprint_values(source["bp"], source["properties"], export_root, cache)
        values.update(numbers)
    values.update(_override_values(override))
    found = Attributes((attribute, _attribute(names, values)) for attribute, names in block["point_attributes"].items())
    report = block.get("report") or {}
    found.facts = {
        "master": master, "package": package,
        "flicker": any(switches.get(n) for n in report.get("flicker") or ()),
        "unbuilt": any(isinstance(values.get(n), float) and values[n] != 0.0
                       for n in report.get("unbuilt_values") or ()),
        "night_only": bool(report.get("night_only")) and isinstance(values.get(report["night_only"]), float)
        and values[report["night_only"]] > 0.0,
        "noun": report.get("noun")}
    return block.get("shown_label", ""), found


def tally(counts, glow):
    """One placed point of a glow row into `counts["glow_report"]` {label: {...}} for `report_lines`."""
    label, attributes = glow
    facts = getattr(attributes, "facts", None)
    if not facts or not facts.get("noun"):
        return
    found = counts.setdefault("glow_report", {}).setdefault(
        label, {"nouns": {}, "packages": set(), "flicker": 0, "unbuilt": 0, "night_only": 0})
    found["nouns"][facts["noun"]] = found["nouns"].get(facts["noun"], 0) + 1
    found["packages"].add(facts["package"])
    for name in ("flicker", "unbuilt", "night_only"):
        found[name] += bool(facts[name])


def report_lines(counts, place, copies=0):
    """{label: report line} for the shown groups whose rows have a `map.report`; the others keep the plain line.
    `copies`: the material copies made for the pictures placements name."""
    lines = {}
    for label, found in sorted((counts.get("glow_report") or {}).items()):
        nouns = " and ".join("%d %s(s)" % (n, noun) for noun, n in sorted(found["nouns"].items()))
        line = "%s in '%s %s' (%d material(s)); %d use flicker (game files only), %d a sky tint that is not built" % (
            nouns, place, label, len(found["packages"]), found["flicker"], found["unbuilt"])
        if found["night_only"]:
            line += "; %d light only at night" % found["night_only"]
        if copies:
            line += "; %d material copy(ies) for the pictures the placements name" % copies
        lines[label] = line
    return lines


def write(mesh, points):
    """The glow attributes on a point object's mesh (POINT domain), for points whose tuple holds them. One object can
    hold points of different glow masters (a light cone and a light shaft share a mesh); a point without an attribute
    gets zero there, as a point without glow values does."""
    glow = [p[POINT_VALUES] if len(p) > POINT_VALUES else None for p in points]
    if not any(glow):
        return
    for attribute in sorted({a for g in glow if g for a in g}):
        kind = next(g[attribute][0] for g in glow if g and attribute in g)
        if kind == "color":
            data = mesh.attributes.new(attribute, "FLOAT_COLOR", "POINT")
            data.data.foreach_set("color", [c for g in glow for c in (g[attribute][1] if g and attribute in g else (0.0, 0.0, 0.0, 1.0))])
        else:
            data = mesh.attributes.new(attribute, "FLOAT_VECTOR", "POINT")
            data.data.foreach_set("vector", [c for g in glow for c in (g[attribute][1] if g and attribute in g else (0.0, 0.0, 0.0))])
