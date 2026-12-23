"""Blueprint material overrides: a BP component's `OverrideMaterials` replace the mesh's material slots by index.

A blueprint draws a skeletal or static mesh through a component (`CharacterMesh0` for the body, `OtherCase<N>` for a
weapon or a prop), and the component may list `OverrideMaterials`: entry N, when it names a material, is drawn on the
mesh's slot N in place of the slot's own material; `None` keeps the slot's own. Soulfrayer's bow string is a mesh whose
own slot names an effect instance, and its blueprint draws a toon instance there; Kernel Puppet's variants draw their
own instances on one shared mesh.

Which blueprint a model is drawn by:

* a placed blueprint attachment: the blueprint that placed it, and its component;
* a model imported on its own: of the blueprints that draw the mesh (any component, with or without overrides), the
  one named after the model's folder (`BP_<folder>` beside `<folder>\\Model\\`), else the one whose name is the start
  of the mesh's name (`BP_MO1JiBinMd00101` for `MO1JiBinMd00101Weapon01`), else the only one, else none when they do
  not agree. A blueprint that draws the mesh without overrides keeps the mesh's own materials.

An override whose instance is not in the export leaves the slot on the mesh's own material, with a warning.

UEFormat makes one Blender slot per mesh section, named after the section's material, without the slot names; the
Blender slots are matched to the model JSON's slots by material name, in order.
"""

import json
import os
import re
from pathlib import Path

import bpy

from ..core import json_read, naming

BP_PREFIX = "BP_"
BP_FOLDER = "Client/Content/Aki/Character"
COMPONENT_SUFFIX = "_GEN_VARIABLE"
MESH_KEYS = ("SkeletalMesh", "SkinnedAsset", "StaticMesh")
OVERRIDES_KEY = "OverrideMaterials"
MODEL_FOLDER = "model"
NONE = "None"
TAG = "ww_blueprint_component"          # on a placed attachment's meshes: "<blueprint package>|<component>"
SCENE_SLOT, MAIN_SLOT, OUTLINE_SUFFIX = "MI_Scene", "MI_", "_OL"
OBJECT_PATH = re.compile(r"'([^']+)'")

_files = {}         # export root -> [blueprint JSON paths]
_draws = {}         # export root -> `draws_index`: mesh package -> [(blueprint package, component, overrides or None)]
_forced = {}        # model path -> [material package or None per slot]: slots a caller sets itself (`ctx.slot_override`)


def forget():
    """Drop the copies kept in memory. The next lookup checks the kept index against the export's folder and file
    time stamps, so blueprints written again since then are read fresh."""
    _files.clear()
    _draws.clear()


def force(model_path, slot_override):
    """Set (`{slot index: material package}`) or clear (None, empty) the materials a caller puts on a model's slots
    itself; they take the place of a blueprint's overrides for that model."""
    key = str(model_path)
    if slot_override:
        size = max(slot_override) + 1
        _forced[key] = [norm(slot_override.get(i)) for i in range(size)]
    else:
        _forced.pop(key, None)


def is_forced(model_path):
    return str(model_path) in _forced


def norm(reference):
    """`Client/Content/Aki/x/y` from an object reference or path; None for none."""
    if isinstance(reference, dict):
        reference = reference.get("ObjectPath") or reference.get("AssetPathName")
    text = str(reference or "")
    if not text or text == NONE:
        return None
    if "'" in text:
        text = OBJECT_PATH.findall(text)[-1]
    return re.sub(r"\.[^./]+$", "", text.replace("\\", "/"))


def same(a, b):
    return bool(a) and bool(b) and a.lower() == b.lower()


def leaf(package):
    return (package or "").rsplit("/", 1)[-1]


def package_of(model_path, export_root):
    """The model's package, `Client/Content/Aki/.../X`, or None outside the export root."""
    try:
        relative = Path(model_path).resolve().relative_to(Path(export_root).resolve())
    except (ValueError, OSError, TypeError):
        return None
    return relative.with_suffix("").as_posix()


def blueprint_files(export_root):
    root = str(export_root)
    if root not in _files:
        found = []
        for folder, _dirs, files in os.walk(Path(export_root) / BP_FOLDER):
            found += [os.path.join(folder, f) for f in files if f.startswith(BP_PREFIX) and f.endswith(".json")]
        _files[root] = sorted(found)
    return _files[root]


def draws(export_root, mesh_package):
    """[(blueprint package, component, [override package or None] or None)] for every blueprint component that draws
    the mesh, in file order."""
    index = _draws.get(str(export_root))
    if index is None:
        index = _draws[str(export_root)] = cached_index(export_root)
    return list(index.get(mesh_package.lower(), ()))


CACHE_VERSION = 1


def cache_file(export_root):
    """The on-disk copy of the export's blueprint index, in the add-on's user folder (one file per export folder)."""
    import hashlib
    name = "blueprint_index_%s.json" % hashlib.sha1(str(Path(export_root).resolve()).lower().encode()).hexdigest()[:16]
    package = __package__.rsplit(".", 1)[0]
    try:
        folder = Path(bpy.utils.extension_path_user(package, path="cache", create=True))
    except (ValueError, KeyError, TypeError):
        folder = Path(bpy.utils.user_resource("DATAFILES", path="%s/cache" % package, create=True))
    return folder / name


def _stamps(root, folders, files):
    """{folder: mtime} and {file: [mtime, size]}, relative to `root`; None when one of them is gone."""
    try:
        return ({f: os.stat(os.path.join(root, f)).st_mtime_ns for f in folders},
                {f: [st.st_mtime_ns, st.st_size] for f in files for st in [os.stat(os.path.join(root, f))]})
    except OSError:
        return None


def cached_index(export_root):
    """`draws_index`, kept on disk between sessions: building it walks every folder of the export's characters and
    reads every blueprint JSON (about 2 s), while checking the kept copy reads only each folder's and file's time
    stamp. A folder gains or loses a file -> its time stamp changes; a file rewritten -> its own does. Any change, or
    no kept copy, builds the index again and keeps it."""
    root = str(Path(export_root) / BP_FOLDER)
    try:
        path = cache_file(export_root)
    except (OSError, RuntimeError):
        path = None
    try:
        kept = json.loads(path.read_text(encoding="utf-8")) if path is not None else None
    except (OSError, ValueError):
        kept = None
    if isinstance(kept, dict) and kept.get("version") == CACHE_VERSION and kept.get("root") == root:
        stamps = _stamps(root, kept["folders"], kept["files"])
        if stamps is not None and stamps[0] == kept["folders"] and stamps[1] == kept["files"]:
            _files[str(export_root)] = [os.path.join(root, f) for f in sorted(kept["files"])]
            return {mesh: [(b, c, o) for b, c, o in rows] for mesh, rows in kept["index"].items()}
    folders, found = [], []
    for folder, _dirs, names in os.walk(root):              # one walk for both: the folders and `blueprint_files`
        folders.append(os.path.relpath(folder, root))
        found += [os.path.join(folder, f) for f in names if f.startswith(BP_PREFIX) and f.endswith(".json")]
    _files[str(export_root)] = sorted(found)
    index = draws_index(export_root)
    files = [os.path.relpath(f, root) for f in blueprint_files(export_root)]
    stamps = _stamps(root, folders, files)
    if path is not None and stamps is not None:
        try:
            path.write_text(json.dumps({"version": CACHE_VERSION, "root": root, "folders": stamps[0],
                                        "files": stamps[1], "index": index}), encoding="utf-8")
        except OSError:
            pass
    return index


def draws_index(export_root):
    """{mesh package (lower case): [(blueprint package, component, overrides or None)]} over every blueprint of the
    export, each file read once. An import asks for hundreds of meshes, and reading every blueprint again for each one
    was most of the time it spent here."""
    index = {}
    root = Path(export_root).resolve()
    for path in blueprint_files(export_root):
        try:
            with open(path, "rb") as handle:
                data = json.loads(handle.read().decode("utf-8-sig"))
        except (OSError, ValueError):
            continue
        blueprint = Path(path).resolve().relative_to(root).with_suffix("").as_posix()
        for export in data if isinstance(data, list) else [data]:
            properties = (export or {}).get("Properties") or {} if isinstance(export, dict) else {}
            mesh = next((norm(properties[k]) for k in MESH_KEYS if properties.get(k)), None)
            if not mesh:
                continue
            overrides = properties.get(OVERRIDES_KEY)
            if overrides is not None:
                overrides = [norm(item) for item in overrides]
            component = str(export.get("Name") or "")
            if component.endswith(COMPONENT_SUFFIX):
                component = component[:-len(COMPONENT_SUFFIX)]
            index.setdefault(mesh.lower(), []).append((blueprint, component, overrides))
    return index


def components(export_root, blueprint):
    """{component: (mesh package, (override package or None, ...))} for every mesh component the blueprint's own JSON
    lists; {} when the export has no JSON for it."""
    path = Path(export_root) / (blueprint + ".json")
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    found = {}
    for export in data if isinstance(data, list) else [data]:
        properties = (export or {}).get("Properties") or {} if isinstance(export, dict) else {}
        if not isinstance(properties, dict):
            continue
        mesh = next((norm(properties[k]) for k in MESH_KEYS if properties.get(k)), None)
        if mesh is None:
            continue
        component = str(export.get("Name") or "")
        if component.endswith(COMPONENT_SUFFIX):
            component = component[:-len(COMPONENT_SUFFIX)]
        found[component] = (mesh, tuple(norm(item) for item in properties.get(OVERRIDES_KEY) or ()))
    return found


def model_folder(model_path):
    """The folder above the nearest `Model` folder of the model (`ME1JueXiLingMd00301`), or ""."""
    for parent in Path(model_path).parents:
        if parent.name.lower() == MODEL_FOLDER:
            return parent.parent.name
    return ""


def choose(model_path, export_root, blueprint=None):
    """(blueprint package, component, overrides or None, note) for the model; (None, None, None, note) when no
    blueprint is chosen. `blueprint`: (package, component) of the blueprint that placed it."""
    if str(model_path) in _forced:
        return "slot table", "", _forced[str(model_path)], ""
    mesh = package_of(model_path, export_root) if export_root else None
    if mesh is None:
        return None, None, None, ""
    found = draws(export_root, mesh)
    if blueprint and blueprint[0]:
        package, component = blueprint
        mine = [f for f in found if same(f[0], package) and (not component or same(f[1], component))]
        return (mine[0] + ("",)) if mine else (None, None, None, "")
    if not found:
        return None, None, None, ""
    names = {}
    for entry in found:
        names.setdefault(entry[0], []).append(entry)
    stem = Path(model_path).stem.lower()
    own = [p for p in names if leaf(p).lower() == (BP_PREFIX + model_folder(model_path)).lower()]
    prefixed = sorted((p for p in names if stem.startswith(leaf(p)[len(BP_PREFIX):].lower())),
                      key=lambda p: -len(leaf(p)))
    agreed = len({json.dumps(e[2]) for e in found}) == 1
    picked = own[0] if own else prefixed[0] if prefixed else next(iter(names)) if len(names) == 1 or agreed else None
    if picked is None:
        return None, None, None, "drawn by %d blueprints that disagree (%s), so it keeps its own materials" % (
            len(names), ", ".join(leaf(p) for p in names))
    entries = names[picked]
    note = ""
    if len({json.dumps(e[2]) for e in entries}) > 1:
        note = "%s draws it in %d components with different overrides; %s's are used" % (
            leaf(picked), len(entries), entries[0][1])
    return entries[0] + (note,)


def raw_slots(model_path):
    """[(slot name, material reference dict or None)] from the model's own JSON, in slot order."""
    model_json = json_read.model_json_for(model_path)
    for entry in (json_read.load(model_json) or []) if model_json else []:
        if not isinstance(entry, dict):
            continue
        slots = json_read.material_slots(entry)
        if slots:
            return [(str(s.get(json_read.SLOT_NAME) or ""),
                     next((s[k] for k in json_read.MATERIAL_KEYS if isinstance(s.get(k), dict)), None)) for s in slots]
    return []


def exists(export_root, package):
    return (Path(export_root) / (package + ".json")).is_file()


def by_index(model_path, export_root, blueprint=None, slots=None):
    """{slot index: override package} for the slots the chosen blueprint replaces with an instance in the export, and
    [override packages not in the export]. `slots`: the mesh's slot list when the caller has it (only its length and
    own materials are read)."""
    _bp, _component, overrides, _note = choose(model_path, export_root, blueprint)
    if not overrides:
        return {}, []
    slots = raw_slots(model_path) if slots is None else slots
    found, missing = {}, []
    for index, package in enumerate(overrides[:len(slots)]):
        if not package:
            continue
        own = norm(slots[index][1])
        if same(own, package):
            continue
        if not exists(export_root, package):
            missing.append(package)
            continue
        found[index] = package
    return found, missing


def reference(package):
    """A model-JSON material reference for an override package."""
    return {"ObjectName": "MaterialInstanceConstant'%s'" % leaf(package), "ObjectPath": package + ".0"}


def overridden_slots(model_path, export_root, blueprint=None):
    """The model JSON's slots [(slot name, material reference)] with the blueprint's overrides in place."""
    slots = raw_slots(model_path)
    if not export_root or not slots:
        return slots
    found, _missing = by_index(model_path, export_root, blueprint, slots)
    return [(name, reference(found[i]) if i in found else material) for i, (name, material) in enumerate(slots)]


def part_slot(slot_name, material_name):
    """The slot name a part is read from for an overridden slot: a Scene slot is its partner's (`MI_SceneBody` ->
    `MI_Body`), and an outline instance on a main slot gives no part (None)."""
    name = str(slot_name or "")
    if name.startswith(MAIN_SLOT) and naming.strip_suffix(material_name).endswith(OUTLINE_SUFFIX):
        return None
    if name.startswith(SCENE_SLOT):
        return MAIN_SLOT + name[len(SCENE_SLOT):]
    return name


def section_map(mesh, slots, loose=False):
    """{Blender slot index: model JSON slot index}: each Blender slot's material matched to the JSON slots holding it,
    in order; a material on a different number of slots on the two sides is left out."""
    names = [naming.strip_suffix(m.name) if m else "" for m in mesh.materials]
    exported = [leaf(norm(material)) for _name, material in slots]
    found = {}
    for name in set(names):
        blender = [i for i, n in enumerate(names) if n == name]
        json_side = [i for i, n in enumerate(exported) if naming.same_asset(n, name)]
        if loose or len(blender) == len(json_side):     # loose: a slot table sets the slots itself
            found.update(zip(blender, json_side))
    return found


def remove_unused(materials):
    """Remove the materials the overrides replaced that nothing else uses (UEFormat's own materials of the import).
    A related model is imported after the setup's purge, so they would otherwise stay in the file unused."""
    for material in materials:
        if material.users == 0 and not material.use_fake_user and material.library is None:
            bpy.data.materials.remove(material)


def apply(ctx, model_path, new_objects, blueprint=None):
    """Put the blueprint's overrides on the slots of the meshes one import added. Returns [(slot name, override)]."""
    export_root = getattr(ctx, "export_root", None)
    if export_root is None:
        return []
    package, component, overrides, note = choose(model_path, export_root, blueprint)
    name = Path(str(model_path)).name
    if note:
        ctx.report.note("material: %s: %s" % (name, note))
    meshes = [o for o in new_objects if o.type == "MESH"]
    if blueprint and blueprint[0]:
        for obj in meshes:
            obj[TAG] = "%s|%s" % (blueprint[0], blueprint[1] or "")
    if not overrides:
        return []
    slots = raw_slots(model_path)
    found, missing = by_index(model_path, export_root, blueprint, slots)
    if missing:
        ctx.report.warn("material", "%s: %s's %s overrides with %s, not in the export; the mesh's own material stays"
                        % (name, leaf(package), component, ", ".join(leaf(m) for m in missing)))
    done, replaced = [], []
    for obj in meshes:
        mapping = section_map(obj.data, slots, loose=is_forced(model_path))
        for blender_index, json_index in mapping.items():
            if json_index not in found:
                continue
            material_name = leaf(found[json_index])
            previous = obj.data.materials[blender_index]
            material = bpy.data.materials.get(material_name) or bpy.data.materials.new(material_name)
            obj.data.materials[blender_index] = material
            if previous is not None and previous != material and previous not in replaced:
                replaced.append(previous)
            done.append((slots[json_index][0], material_name))
    remove_unused(replaced)
    if done:
        ctx.report.note("material: %s: %s's %s draws %s" % (
            name, leaf(package), component, ", ".join("%s <- %s" % pair for pair in done)))
    return done
