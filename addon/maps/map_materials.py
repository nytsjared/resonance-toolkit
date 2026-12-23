"""Which material each slot of a placement draws with, and whether those materials are see-through.

A placement's slot takes the component's override for that slot when it has one (an index into the manifest's
material list, or a runtime material whose parent is named), else the mesh's own slot material. A material is
see-through when its blend mode, resolved up its parent chain the way the engine does, is translucent, additive,
modulate or alpha-composite. Placements whose every slot is see-through (light volumes, glows, fog shapes) are kept
apart from the solid geometry: the flat grey stand-in would draw them as solid shapes.

A slot is one-sided when its material, resolved the same way, is not two-sided. A mesh slot that every placement of
the mesh draws one-sided takes a copy of the stand-in material that hides back faces, as the game does; a slot any
placement draws two-sided, or whose material is not in the export, keeps the stand-in that shows both sides.

The manifest lists every slot of a mesh over all its levels of detail; an imported level holds only the slots it
draws. Each imported mesh keeps its slots' names, and a slot is matched to the manifest's slot of that name.
"""

import os
from pathlib import Path

import bpy

from ..core import json_read

ONE_SIDED_SUFFIX = " One-Sided"
TWO_SIDED_TAG = "ww_map_two_sided"      # on a mesh: the slots some chunk's placements draw two-sided
SLOT_NAMES = "ww_map_slot_names"        # on a mesh: its slots' names as imported
SOURCE_FILE = "ww_map_source_file"     # on a mesh: the file it was imported from
SLOT_INDEX = "ww_map_slot_index"        # on a mesh: each slot's place in the game mesh's material list

SEE_THROUGH = frozenset(("BLEND_Translucent", "BLEND_Additive", "BLEND_Modulate", "BLEND_AlphaComposite",
                         "BLEND_AlphaHoldout"))
CHAIN_LIMIT = 12


class _Chain:
    """The shape `json_read.base_property` reads: the material's JSON and its parents' JSONs, nearest first."""

    def __init__(self, path, parents):
        self.path = path
        self.parents = parents


OBJECT_MARK = "@object:"                 # in a material key: package, then the name of one material inside that package


def slot_package(slot):
    """The material key of a manifest slot: its package, plus the object's name when the package holds several
    materials (the game's generated far-area packages hold one per baked area), else just the package."""
    package, name = slot.get("material"), slot.get("material_object")
    if package and name and name != str(package).rsplit("/", 1)[-1].split(".")[0]:
        return package + OBJECT_MARK + name
    return package


def leaf_of(package):
    """The short name of a material key: the object's name for a key with one, else the package's last part."""
    package = str(package)
    if OBJECT_MARK in package:
        return package.partition(OBJECT_MARK)[2]
    return json_read.clean_texture_path(package).rsplit("/", 1)[-1]


def _object_file(path, name):
    """A file holding only the object `name` of the package JSON `path` (so the chain code, which reads a package's
    first material, reads that one), kept in the add-on's user folder; `path` itself when the object is not there."""
    import hashlib
    import json
    stat = path.stat()
    stamp = hashlib.sha1(("%s|%d|%d|%s" % (path, stat.st_size, stat.st_mtime_ns, name)).encode("utf-8")).hexdigest()[:16]
    package = __package__.rsplit(".", 1)[0]
    try:
        folder = Path(bpy.utils.extension_path_user(package, path="material_objects", create=True))
    except (ValueError, KeyError, TypeError):
        folder = Path(bpy.utils.user_resource("DATAFILES", path="%s/material_objects" % package, create=True))
    target = folder / ("%s.json" % stamp)
    if not target.is_file():
        data = json_read.load(path)
        found = [e for e in data if isinstance(e, dict) and e.get("Name") == name and isinstance(e.get("Properties"), dict)] \
            if isinstance(data, list) else []
        if not found:
            return path
        target.write_text(json.dumps(found[:1]), encoding="utf-8", newline="\n")
    return target


def material_path(package, export_root):
    base, _mark, name = str(package).partition(OBJECT_MARK)
    path = Path(export_root) / (json_read.clean_texture_path(base) + ".json")
    if not path.is_file():
        return None
    return _object_file(path, name) if name else path


def chain_of(package, export_root):
    """The material's JSON and its parents' JSONs, or None when the material's JSON is not in the export."""
    first = material_path(package, export_root)
    if first is None:
        return None
    parents, current = [], first
    for _step in range(CHAIN_LIMIT):
        data = json_read.load(current)
        entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                     None) if isinstance(data, list) else None
        parent = (entry or {}).get("Properties", {}).get("Parent")
        if not isinstance(parent, dict) or not parent.get("ObjectPath"):
            break
        found = material_path(parent["ObjectPath"], export_root)
        if found is None or found in parents or found == first:
            break
        parents.append(found)
        current = found
    return _Chain(first, parents)


# The few fields the map reads of a material JSON, per file (path, size, time written): a map's materials share a
# handful of parents, which every material would otherwise read again.
_ENTRIES = {}
_KEPT = ("BlendMode", "TwoSided")


def _entry(path):
    """(type, {kept property: value, "BasePropertyOverrides": ...}, parent package or None) of one material JSON, or
    None when it has no properties."""
    try:
        stat = os.stat(str(path))
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _ENTRIES:
        data = json_read.load(path)
        entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                     None) if isinstance(data, list) else None
        if entry is None:
            _ENTRIES[key] = None
        else:
            properties = entry["Properties"]
            kept = {k: properties[k] for k in _KEPT if k in properties}
            kept["BasePropertyOverrides"] = properties.get("BasePropertyOverrides") or {}
            parent = properties.get("Parent")
            _ENTRIES[key] = (entry.get("Type"), kept,
                             parent.get("ObjectPath") if isinstance(parent, dict) else None)
    return _ENTRIES[key]


def resolved(package, export_root, key):
    """`key` (`BlendMode`, `TwoSided`) of a material, resolved up its parent chain as `json_read.base_property` does;
    None when the material's JSON is not in the export."""
    first = material_path(package, export_root)
    if first is None:
        return None
    default = json_read.BASE_DEFAULTS.get(key)
    bare = key[1:] if len(key) > 1 and key[0] == "b" and key[1].isupper() else key
    seen, path = {first}, first
    for _step in range(CHAIN_LIMIT + 1):
        entry = _entry(path)
        if entry is None:
            break
        kind, properties, parent = entry
        if kind == json_read.MATERIAL_TYPE:
            return properties.get(key, default)
        block = properties["BasePropertyOverrides"]
        if block.get("bOverride_" + key) or block.get("bOverride_" + bare):
            return block.get(key, default)
        path = material_path(parent, export_root) if parent else None
        if path is None or path in seen:
            break
        seen.add(path)
    return default


def blend_mode(package, export_root, cache):
    """The material's blend mode (`BLEND_Opaque`, ...), or None when its JSON is not in the export."""
    if package not in cache:
        cache[package] = resolved(package, export_root, "BlendMode")
    return cache[package]


def is_two_sided(package, export_root, cache):
    """Whether the material is two-sided, or None when its JSON is not in the export."""
    key = ("two_sided", package)
    if key not in cache:
        value = resolved(package, export_root, "TwoSided")
        cache[key] = None if value is None else bool(value)
    return cache[key]


def one_sided_slots(placements, meshes, materials, export_root, cache):
    """{mesh index: [slot is one-sided for every placement]} over `placements` ((block, entry) pairs)."""
    found = {}
    for _key, entry in placements:
        index = int(entry["mesh"])
        if not 0 <= index < len(meshes):
            continue
        packages = slot_packages(entry, meshes[index], materials)
        flags = [bool(p) and is_two_sided(p, export_root, cache) is False for p in packages]
        known = found.get(index)
        found[index] = flags if known is None else [a and b for a, b in zip(known, flags)]
    return found


def one_sided_material(placeholder):
    """The stand-in material's copy that hides back faces."""
    name = placeholder.name + ONE_SIDED_SUFFIX
    found = bpy.data.materials.get(name)
    if found is None:
        found = placeholder.copy()
        found.name = name
        found.use_backface_culling = True
        found.use_backface_culling_shadow = True        # back faces cast no shadow either, as in the game
    return found


def slot_order(mesh, slots):
    """For each slot of the imported `mesh`, the index of its slot in the manifest's `slots`, or None when no slot
    there has its name (or whose material has it). A mesh without kept names matches by position when the counts agree."""
    count = len(mesh.materials)
    names = list(mesh.get(SLOT_NAMES, ()))
    if len(names) == count:
        listed = [s.get("name") for s in slots]
        leaves = [str(s.get("material") or "").rsplit("/", 1)[-1].split(".")[0] for s in slots]   # "Name.Name" -> "Name"
        # The file lists its slots in section order; the game's list (and a placement's overrides) go by the material
        # list, so the mesh's own numbers decide when they are kept and agree with the names.
        numbers = list(mesh.get(SLOT_INDEX, ()))
        if len(numbers) == count and all(
                0 <= k < len(slots) and names[n] in (listed[k], leaves[k]) for n, k in enumerate(numbers)):
            return numbers
        # A slot the manifest names differently from the file is matched by its material's name. Slots that share
        # a name (two sections with one material) take the listed ones in turn, not the first twice.
        taken, order = {}, []
        for n in names:
            pool = [i for i, name in enumerate(listed) if name == n]
            if not pool and n:
                pool = [i for i, leaf in enumerate(leaves) if leaf == n]
            seen = taken.get(n, 0)
            taken[n] = seen + 1
            order.append(pool[min(seen, len(pool) - 1)] if pool else None)
        return order
    return list(range(count)) if count == len(slots) else [None] * count


def apply_sides(mesh_objects, lod_objects, one_sided, placeholder, meshes=()):
    """Give each imported mesh's slots the one-sided stand-in where `one_sided` says so; a slot shown two-sided
    stays (or goes back to) the two-sided one, so a mesh shared by several chunks shows both sides when any needs
    it. A slot not matched to the manifest's (`meshes`) is left as it is. Returns the slots made one-sided."""
    culled = one_sided_material(placeholder)
    made = 0
    for index, obj in mesh_objects.items():
        flags = one_sided.get(index)
        if flags is None:
            continue
        listed = meshes[index].get("slots") or [] if 0 <= index < len(meshes) else [{}] * len(flags)
        for level in [obj] + list(lod_objects.get(index, ())):
            mesh = level.data
            slots = mesh.materials
            order = slot_order(mesh, listed)
            if all(n is None for n in order):
                continue
            two_sided = set(mesh.get(TWO_SIDED_TAG, ())) | {
                n for n, own in enumerate(order) if own is not None and own < len(flags) and not flags[own]}
            if two_sided:
                mesh[TWO_SIDED_TAG] = sorted(two_sided)
            for n, own in enumerate(order):
                if own is None:
                    continue
                if n in two_sided:
                    if slots[n] is culled:
                        slots[n] = placeholder
                elif slots[n] is placeholder:
                    slots[n] = culled
                    made += 1
    return made


def slot_packages(entry, mesh, materials):
    """The material package of each slot of one placement."""
    slots = mesh.get("slots") or []
    overrides = entry.get("override_materials") or []
    found = []
    for index, slot in enumerate(slots):
        override = overrides[index] if index < len(overrides) else None
        package = None
        if isinstance(override, int) and 0 <= override < len(materials):
            package = materials[override].get("package")
        elif isinstance(override, dict):
            parent = override.get("parent")
            package = override.get("parent_path") or (
                materials[parent].get("package") if isinstance(parent, int) and 0 <= parent < len(materials) else None)
        found.append(package or slot_package(slot))
    return found


def _in_grass_family(package, export_root, cache):
    """True when the material's master is one of the game's grass masters (its name holds "Grass": M_Grass_4,
    M_SpecularFoliage_Grass_3_0, ...). The master decides, not the instance's name: bush instances named "Gra" run up
    to a bush master."""
    key = ("grass", package)
    if key not in cache:
        found, name, seen = False, package, set()
        for _step in range(CHAIN_LIMIT + 1):
            path = material_path(name, export_root)
            if path is None or path in seen:
                break
            seen.add(path)
            entry = _entry(path)
            if entry is None:
                break
            if entry[0] == json_read.MATERIAL_TYPE:
                found = "grass" in name.rsplit("/", 1)[-1].split(".")[0].lower()
                break
            if not entry[2]:
                break
            name = entry[2]
        cache[key] = found
    return cache[key]


def is_grass(entry, mesh, materials, export_root, cache):
    """True when a slot of the placement draws with a grass material."""
    return any(p and _in_grass_family(p, export_root, cache) for p in slot_packages(entry, mesh, materials))


def see_through(entry, mesh, materials, export_root, cache):
    """"all" when every slot's material is see-through, "some" when only some are, "" otherwise."""
    modes = [blend_mode(p, export_root, cache) if p else None for p in slot_packages(entry, mesh, materials)]
    clear = [m in SEE_THROUGH for m in modes]
    if clear and all(clear):
        return "all"
    return "some" if any(clear) else ""
