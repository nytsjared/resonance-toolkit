"""The map's meshes: each one imported once, kept as a mesh object that every chunk using it shares.

Placements never get an object of their own: the instancer picks the mesh by its position among the children of the
chunk's mesh collection, in name order; a mesh's lighter levels of detail sit right after it. A mesh object is named
after its package (`WWM_<name>_<checksum>`), so a neighbouring chunk or a second import finds it again instead of
importing it twice.
"""

import functools
import json
import zlib
from pathlib import Path

import bpy

from ..importer import ueformat
from . import map_cloud_layer, map_lods, map_materials, map_mesh_build

PREFIX = "WWM_"
NAME_LIMIT = 40
UV_FIRST = "UV0"
WHITE_COLOUR = "COL0"
FOLIAGE_TYPE = "Foliage"         # instance lists of this component type are foliage
FAR_RING = "far"                 # entries of the far ring, imported with the far ring


def is_hidden(entry):
    """A placement the game never draws: `visible` false or hidden in game."""
    return entry.get("visible") is False or entry.get("hidden_in_game") is True


def is_foliage(entry):
    """A foliage instance list (placed on objects of its own, with the foliage settings)."""
    return FOLIAGE_TYPE in str(entry.get("type") or "")


SKY_ACTOR = "BP_GlobalGI_C"        # the level's sky dome: the map world stands in for it


def left_for_later(entry):
    """Why an entry is not placed now: "far" (the far-ring import places it), "sky" (the level's sky dome: the map
    world stands in for it), "cloud" (the cloud layer, placed by its own step), or "" when this import places it."""
    if entry.get("ring") == FAR_RING:
        return "far"
    if entry.get("actor_class") == SKY_ACTOR:
        return "sky"
    if map_cloud_layer.is_layer(entry):
        return "cloud"
    return ""


def placements(manifest, far=False):
    """(block, entry) for every entry this step places: a mesh, not hidden, not left for a later step. With `far`,
    the far ring's entries instead (the far-ring import)."""
    for key in ("components", "fastgeo", "instances"):
        for entry in manifest.block(key):
            if entry.get("mesh") is None or is_hidden(entry):
                continue
            reason = left_for_later(entry)
            if (reason == FAR_RING) if far else not reason:
                yield key, entry


def used_meshes(manifest, skip=frozenset()):
    """The manifest indices of the meshes this import's placements use, and {reason: count} of the entries left out
    (hidden, far; an instance list counts its instances). Entries whose id is in `skip` (placed whole by another
    step) are left out without a count."""
    used, left = set(), {}
    for key in ("components", "fastgeo", "instances"):
        for entry in manifest.block(key):
            if entry.get("mesh") is None or str(entry.get("id")) in skip:
                continue
            reason = "hidden" if is_hidden(entry) else left_for_later(entry)
            if reason:
                size = len(entry.get("transforms") or ()) if key == "instances" else 1
                left[reason] = left.get(reason, 0) + size
                continue
            used.add(int(entry["mesh"]))
    return used, left


def mesh_file(entry, export_root):
    """The file to import for a manifest mesh: its own `.uemodel`, else the all-LODs file (read at LOD 0)."""
    for key in ("file", "file_all_lods"):
        relative = entry.get(key)
        if relative:
            path = export_root / relative
            if path.is_file():
                return path
    return None


def object_name(package):
    """The shared mesh object's name for a mesh package: readable, and unique through a checksum of the full path."""
    stem = package.rsplit("/", 1)[-1][:NAME_LIMIT]
    return "%s%s_%08x" % (PREFIX, stem, zlib.crc32(package.encode("utf-8")))


def _leftovers(objects, materials_before=None, images_before=None, materials=()):
    """What a mesh import made besides the mesh itself, to remove: (its objects, candidate materials, candidate
    images). With `materials_before` / `images_before` (names), every material and image not among them is a
    candidate; else only `materials`, those of them the import made (untagged)."""
    if materials_before is not None:
        materials = [m for m in bpy.data.materials if m.name not in materials_before]
    else:
        materials = [m for m in dict.fromkeys(materials) if m is not None and not m.tag]
    images = [i for i in bpy.data.images if i.name not in images_before] if images_before is not None else []
    return list(objects), materials, images


def remove_leftovers(leftovers):
    """Remove the objects of `leftovers` (lists from `_leftovers`), then their data, materials and images nothing else
    uses, each kind in one pass: removing one at a time searches the whole file for users every time."""
    objects = list(dict.fromkeys(o for objs, _m, _i in leftovers for o in objs))
    data = list(dict.fromkeys(o.data for o in objects if o.data is not None))
    if objects:
        bpy.data.batch_remove(objects)
    unused = [d for d in data if d.users == 0 and isinstance(d, (bpy.types.Mesh, bpy.types.Armature))]
    if unused:
        bpy.data.batch_remove(unused)
    rest = [m for _o, mats, _i in leftovers for m in mats] + [i for _o, _m, imgs in leftovers for i in imgs]
    unused = [i for i in dict.fromkeys(rest) if i.users == 0]
    if unused:
        bpy.data.batch_remove(unused)
    leftovers.clear()


def _discard(ctx, found):
    """Hold `found` (from `_leftovers`) for the end of the import pass, or remove it now outside one."""
    pending = getattr(ctx, "leftovers", None)
    if pending is None:
        remove_leftovers([found])
    else:
        pending.append(found)


def check_conventions(mesh, label, report):
    """The mesh conventions the scene masters rely on: the first UV map named UV0, and a colour attribute (a white one
    is added when the mesh has none)."""
    if mesh.uv_layers and mesh.uv_layers[0].name != UV_FIRST:
        report.warn("map", "%s: its first UV map is named %s, not %s" % (label, mesh.uv_layers[0].name, UV_FIRST))
    if not mesh.color_attributes:
        attribute = mesh.color_attributes.new(WHITE_COLOUR, "BYTE_COLOR", "CORNER")
        attribute.data.foreach_set("color", [1.0] * (4 * len(mesh.loops)))


def _slot_name(material):
    """An imported slot's name: its material's, without the number Blender adds to a repeated name."""
    if material is None:
        return ""
    name = material.name
    stem, dot, number = name.rpartition(".")
    return stem if dot and number.isdigit() and len(number) >= 3 else name


def section_materials(path, level, count):
    """The material number (the mesh's own list of materials) each imported slot uses, read from the model's JSON
    beside `path`: the file lists its slots in section order, which need not be the order of the material list. [] when
    the JSON is missing or its sections do not match the `count` imported slots."""
    path = Path(path)
    stem = path.stem[:-5] if path.stem.endswith("_lods") else path.stem
    try:
        with open(path.with_name(stem + ".json"), encoding="utf8") as handle:
            data = json.load(handle)
        levels = next(o for o in data if o.get("Type") == "StaticMesh")["RenderData"]["LODs"]
        sections = levels[min(level, len(levels) - 1)]["Sections"]
        found = [int(section["MaterialIndex"]) for section in sections]
    except (OSError, ValueError, StopIteration, KeyError, TypeError, IndexError):
        return []
    return found if len(found) == count and len(set(found)) == count else []


def _import_mesh(ctx, path, label, lod=None, make=None):
    """One mesh from `path` (at level of detail `lod`, or built by `make` from a file read once), with the placeholder
    material on every slot; None, reported, when it fails."""
    report = ctx.report
    # The direct importer returns what it made (the object, with any skeleton or collision pieces as children), so the
    # scene need not be compared before and after; the operator does not, so then it is.
    direct = make is not None or ueformat.direct_available()
    if direct:
        bpy.data.materials.tag(True)            # the import's own materials come untagged
        objects_before = materials_before = images_before = None
    else:
        objects_before = set(bpy.data.objects)
        materials_before = {m.name for m in bpy.data.materials}
        images_before = {i.name for i in bpy.data.images}
    try:
        if make is not None:
            created = make(lod)
        elif direct:
            created = map_mesh_build.import_object(path, scene=ctx.scene, lod=lod)
        else:
            ueformat.import_model(path, report, scene=ctx.scene, lod=lod)
    except Exception as error:     # one broken file must not stop the map
        report.warn("map", "%s could not be imported: %s" % (label, error))
        return None
    if direct:
        made = [] if created is None else [created] + list(created.children_recursive)
    else:
        made = [o for o in bpy.data.objects if o not in objects_before]
    found = [o for o in made if o.type == "MESH"]
    imported = [m for o in found for m in o.data.materials]
    leftovers = _leftovers(made, materials_before, images_before, imported)
    if not found:
        _discard(ctx, leftovers)
        report.warn("map", "%s imported no mesh" % label)
        return None
    mesh = found[0].data
    if len(found) > 1:
        report.warn("map", "%s imported %d mesh objects; the first is used" % (label, len(found)))
    names = [_slot_name(m) for m in mesh.materials]
    # Replaced in place: clearing the slots would also set every face to the first one.
    for slot in range(len(names)):
        mesh.materials[slot] = ctx.placeholder
    if not names:
        mesh.materials.append(ctx.placeholder)
    # The import's objects go at the end of the pass; the caller's object takes the mesh before then. Outside a pass
    # the mesh is held while they go.
    holder = None if getattr(ctx, "leftovers", None) is not None else bpy.data.objects.new("_ww_holder", mesh)
    _discard(ctx, leftovers)
    if holder is not None:
        bpy.data.objects.remove(holder)
    mesh[map_materials.SLOT_NAMES] = names or [""]
    mesh[map_materials.SOURCE_FILE] = str(path)
    order = section_materials(path, lod or 0, len(names))
    if order:
        mesh[map_materials.SLOT_INDEX] = order
    check_conventions(mesh, label, report)
    return mesh


def _shared(ctx, name):
    """The existing mesh object `name`, linked into this chunk's meshes, or None."""
    existing = bpy.data.objects.get(name)
    if existing is None or existing.type != "MESH":
        return None
    if ctx.meshes_collection.objects.get(existing.name) is None:
        ctx.meshes_collection.objects.link(existing)
    return existing


def _new_object(ctx, name, mesh):
    obj = bpy.data.objects.new(name, mesh)
    ctx.meshes_collection.objects.link(obj)
    return obj


class _Levels:
    """A mesh's all-levels file, read once for every level built from it."""

    def __init__(self, path, scene):
        self.path, self.scene, self.found = path, scene, None

    def make(self):
        """UEFormat's builder for this file, or None when this UEFormat has none (each level then reads the file)."""
        if self.found is None:
            self.found = map_mesh_build.level_maker(self.path, self.scene) or False
        return self.found or None


def _import_lightest(ctx, index, entry):
    """A mesh's lightest level of detail alone, named like the level the near import makes, so a mesh both use is
    shared. Returns (object, imported); (None, False), reported, when it fails."""
    report = ctx.report
    name = object_name(entry.get("package") or "mesh %d" % index)
    label = entry.get("package", "mesh %d" % index).rsplit("/", 1)[-1]
    level = max(int(entry.get("lod_count") or 1), 1) - 1
    all_lods = ctx.export_root / entry["file_all_lods"] if entry.get("file_all_lods") else None
    if level and (all_lods is None or not all_lods.is_file()):
        level = 0
    target = map_lods.lod_name(name, level) if level else name
    obj = _shared(ctx, target)
    if obj is not None:
        return obj, False
    path = all_lods if level else mesh_file(entry, ctx.export_root)
    if path is None:
        report.warn("map", "%s has no mesh file in the export; its placements are left out" % label)
        return None, False
    make = None
    if path == all_lods:
        try:
            make = _Levels(all_lods, ctx.scene).make()
        except Exception as error:     # one broken file must not stop the map
            report.warn("map", "%s could not be read: %s" % (label, error))
            return None, False
    mesh = _import_mesh(ctx, path, label, lod=level, make=make)
    if mesh is None:
        report.warn("map", "%s: its placements are left out" % label)
        return None, False
    return _new_object(ctx, target, mesh), True


def import_meshes(ctx, used, lods=True, lightest=False, first=0):
    """`import_meshes_steps` run at once."""
    from ..core import steps
    return steps.run_through(import_meshes_steps(ctx, used, lods, lightest, first))


def import_meshes_steps(ctx, used, lods=True, lightest=False, first=0):
    """Import each used mesh once into `ctx.meshes_collection`, and with `lods` its lighter levels of detail beside it;
    with `lightest`, only each mesh's lightest level (for distant placements); with `first`, the levels from that one
    on, so a mesh only ever seen from a distance skips its full detail.
    Fills `ctx.mesh_objects` {manifest index: object} and `ctx.lod_objects` {manifest index: [level 1, 2, ...]} and
    returns the number of meshes imported. What each import makes besides its mesh is removed at the end, at once.
    A job (`core/steps.py`): yields a progress line before each mesh. In steps, what the importer links to the
    active collection goes to a hidden one instead (`scene_state.Holding`), so the viewport doesn't draw the raw
    meshes between steps."""
    from ..core import scene_state, steps
    ctx.leftovers = []
    holding = scene_state.Holding(bpy.context.view_layer, HOLDING_NAME) if steps.stepping() else None
    try:
        return (yield from _import_meshes(ctx, used, lods, lightest, first))
    finally:
        remove_leftovers(ctx.leftovers)
        ctx.leftovers = None
        if holding is not None:
            holding.close()


HOLDING_NAME = "Importing the map meshes"


def _import_meshes(ctx, used, lods, lightest, first):
    report = ctx.report
    meshes = ctx.manifest.block("meshes")
    done = 0
    span = getattr(ctx, "mesh_span", None)
    step = getattr(ctx, "step", None) if span else None
    shown_from, shown_to = span or (0.0, 1.0)
    total = len(used)
    for count, index in enumerate(sorted(used)):
        shown = "importing the meshes (%d/%d)" % (count + 1, total)
        fraction = shown_from + (shown_to - shown_from) * count / max(1, total)
        if step is not None:
            step(shown, fraction, force=False)
        yield shown, fraction
        if index < 0 or index >= len(meshes):
            report.warn("map", "a placement names mesh %d, which the manifest does not list" % index)
            continue
        entry = meshes[index]
        if lightest:
            obj, imported = _import_lightest(ctx, index, entry)
            if obj is not None:
                ctx.mesh_objects[index] = obj
                ctx.lod_objects[index] = []
                done += imported
            continue
        name = object_name(entry.get("package") or "mesh %d" % index)
        label = entry.get("package", "mesh %d" % index).rsplit("/", 1)[-1]
        levels = min(int(entry.get("lod_count") or 1), map_lods.MAX_LODS) if lods else 1
        all_lods = ctx.export_root / entry["file_all_lods"] if entry.get("file_all_lods") else None
        maker = _Levels(all_lods, ctx.scene)
        start = first if 0 < first < levels and all_lods is not None and all_lods.is_file() else 0
        if start:
            name_first = map_lods.lod_name(name, start)
            obj = _shared(ctx, name_first)
            if obj is None:
                try:
                    make = maker.make()
                except Exception as error:     # one broken file must not stop the map
                    report.warn("map", "%s could not be read: %s" % (label, error))
                    continue
                mesh = _import_mesh(ctx, all_lods, "%s level %d" % (label, start), lod=start, make=make)
                if mesh is None:
                    report.warn("map", "%s: its placements are left out" % label)
                    continue
                obj = _new_object(ctx, name_first, mesh)
                done += 1
        else:
            obj = _shared(ctx, name)
        if obj is None:
            path = mesh_file(entry, ctx.export_root)
            if path is None:
                report.warn("map", "%s has no mesh file in the export; its placements are left out" % label)
                continue
            make = None
            if levels > 1 and path == all_lods:
                try:
                    make = maker.make()
                except Exception as error:     # one broken file must not stop the map
                    report.warn("map", "%s could not be read: %s" % (label, error))
                    continue
            mesh = _import_mesh(ctx, path, label, lod=0, make=make)
            if mesh is None:
                report.warn("map", "%s: its placements are left out" % label)
                continue
            obj = _new_object(ctx, name, mesh)
            done += 1
        ctx.mesh_objects[index] = obj
        if not hasattr(ctx, "mesh_first"):
            ctx.mesh_first = {}             # {manifest index: the level of detail its first object is}
        ctx.mesh_first[index] = start
        lighter = []
        for level in range(start + 1, levels):
            lod_obj = _shared(ctx, map_lods.lod_name(name, level))
            if lod_obj is None:
                if all_lods is None or not all_lods.is_file():
                    break
                try:
                    make = maker.make()
                except Exception as error:     # one broken file must not stop the map
                    report.warn("map", "%s: its levels of detail could not be read: %s" % (label, error))
                    break
                mesh = _import_mesh(ctx, all_lods, "%s level %d" % (label, level), lod=level, make=make)
                if mesh is None:
                    break
                lod_obj = _new_object(ctx, map_lods.lod_name(name, level), mesh)
            lighter.append(lod_obj)
        ctx.lod_objects[index] = lighter
    return done


def _digits(text, i):
    """(leading zeros, the digits after them, the index after the run) of the digit run starting at text[i]."""
    end = i
    while end < len(text) and text[end].isdigit():
        end += 1
    run = text[i:end]
    value = run.lstrip("0")
    return len(run) - len(value), value, end


def natural_compare(a, b):
    """Blender's natural, case-insensitive name order: the order the instancer's collection hands out its children.
    Digit runs compare by value (leading zeros only break a tie), '.' comes first, a shorter name first, and case
    decides last."""
    i = j = 0
    tie = 0
    while True:
        if i < len(a) and j < len(b) and a[i].isdigit() and b[j].isdigit():
            zeros_a, value_a, i = _digits(a, i)
            zeros_b, value_b, j = _digits(b, j)
            if len(value_a) != len(value_b):
                return 1 if len(value_a) > len(value_b) else -1
            if value_a != value_b:
                return 1 if value_a > value_b else -1
            if not tie and zeros_a != zeros_b:
                tie = 1 if zeros_a > zeros_b else -1
        if i >= len(a) or j >= len(b):
            break
        c1, c2 = a[i].lower(), b[j].lower()
        if c1 != c2:
            if c1 == ".":
                return -1
            if c2 == ".":
                return 1
            return -1 if c1 < c2 else 1
        i += 1
        j += 1
    if tie:
        return tie
    return (a > b) - (a < b)


_ORDERS = {}                    # {names in plain order: the same names in natural order}, the last few sorted


def natural_names(names):
    """`names` in natural order (see `natural_compare`). The same set of names is sorted once: an import sorts its
    mesh collection many times over."""
    plain = tuple(sorted(names))
    found = _ORDERS.get(plain)
    if found is None:
        found = sorted(plain, key=functools.cmp_to_key(natural_compare))
        if len(_ORDERS) >= 16:
            _ORDERS.clear()
        _ORDERS[plain] = found
    return list(found)


def natural_sorted(objects):
    """The objects (or other datablocks) in the natural order of their names."""
    by_name = {obj.name: obj for obj in objects}
    return [by_name[name] for name in natural_names(by_name)]


def order(mesh_objects, lod_objects=None):
    """{manifest index: position of its object among the chunk collection's children in name order}. A mesh's lighter
    levels (`lod_objects`) are named after it, so they sort right after it."""
    names = natural_names({obj.name for obj in mesh_objects.values()}
                          | {obj.name for objects in (lod_objects or {}).values() for obj in objects})
    position = {name: i for i, name in enumerate(names)}
    return {index: position[obj.name] for index, obj in mesh_objects.items()}
