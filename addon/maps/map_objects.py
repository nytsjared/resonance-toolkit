"""The mesh catalog the export writes beside the maps, and what an object import takes from it.

The catalog (`Client/Content/Aki/WW_MeshCatalog.json`, format `wuwa.mesh_catalog`) has one row per exported mesh: its
name, its group, subtype and region, its size, its material slots and its picture. This module reads it, filters it
for the picker and makes a map manifest in memory from picked rows, so that an object import goes through the same
mesh and material steps as a map import and an object looks as it does in a map.

Pure Python, no Blender.
"""

import copy
import json
from pathlib import Path

from . import map_manifest

FORMAT = "wuwa.mesh_catalog"
MAJOR = 1
CATALOG = ("Client", "Content", "Aki", "WW_MeshCatalog.json")
ALL = "All"
GAP = 0.1                       # the space between objects laid in a row, as a share of the larger of the two sizes
NO_FILE = "not exported: export it in the Studio"
LODS_SUFFIX = "_lods.uemodel"

_cache = {}                     # {path: (modification time, size, rows, problem)}


class Row:
    """One mesh of the catalog."""

    def __init__(self, key, data):
        self.key = key
        self.package = str(data.get("package") or key)
        self.name = str(data.get("name") or self.package.rsplit("/", 1)[-1])
        self.file = data.get("file") or ""
        self.group = str(data.get("group") or "Other")
        self.subtype = str(data.get("subtype") or "Other")
        self.region = str(data.get("region") or "Other")
        size = data.get("size_m")
        self.size = tuple(float(v or 0.0) for v in size[:3]) if isinstance(size, (list, tuple)) and len(size) >= 3 \
            else (0.0, 0.0, 0.0)
        self.lods = int(data.get("lods") or 1)
        self.slots = [s for s in (data.get("slots") or ()) if isinstance(s, dict)]
        self.thumbnail = data.get("thumbnail") or ""
        self.search = ("%s %s %s %s %s" % (self.name, self.package, self.group, self.subtype, self.region)).lower()

    def __repr__(self):
        return "Row(%s)" % self.package


def catalog_file(export_root):
    return Path(export_root).joinpath(*CATALOG) if export_root is not None else None


def read(export_root):
    """(rows, problem): the catalog's rows sorted by name, or ([], the reason there are none). Read again only when
    the file changed."""
    path = catalog_file(export_root)
    if path is None or not path.is_file():
        return [], "no mesh catalog in the export: export objects on the Studio's World assets page first"
    stat = path.stat()
    found = _cache.get(path)
    if found is not None and found[:2] == (stat.st_mtime, stat.st_size):
        return found[2], found[3]
    rows, problem = [], ""
    try:
        with open(path, "rb") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        data, problem = None, "the mesh catalog could not be read: %s" % error
    if data is not None:
        version = data.get("version") if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            problem = "not a mesh catalog"
        elif isinstance(version, bool) or not isinstance(version, int) or version < 1:
            problem = "the mesh catalog's version is unreadable"
        elif version > MAJOR:
            problem = "the mesh catalog was written by a newer exporter: update the add-on"
        else:
            entries = data.get("entries")
            entries = entries if isinstance(entries, dict) else {}
            rows = sorted((Row(key, value) for key, value in (entries or {}).items() if isinstance(value, dict)),
                          key=lambda r: (r.name.lower(), r.package))
    _cache[path] = (stat.st_mtime, stat.st_size, rows, problem)
    return rows, problem


def forget():
    _cache.clear()


# ------------------------------------------------------------------- the picker's lists

def choices(rows, group=ALL, subtype=ALL):
    """(groups, subtypes of the group, regions of the group and subtype), each sorted, as plain names."""
    groups = sorted({r.group for r in rows})
    in_group = [r for r in rows if group in (ALL, r.group)]
    subtypes = sorted({r.subtype for r in in_group})
    regions = sorted({r.region for r in in_group if subtype in (ALL, r.subtype)})
    return groups, subtypes, regions


def filtered(rows, group=ALL, subtype=ALL, region=ALL, text=""):
    """The rows of the group, subtype and region whose name, package or category holds every word of `text`."""
    words = text.lower().split()
    return [r for r in rows
            if group in (ALL, r.group) and subtype in (ALL, r.subtype) and region in (ALL, r.region)
            and all(w in r.search for w in words)]


def mesh_path(row, export_root):
    """The mesh file of a row when it is in the export, else None."""
    if not row.file or export_root is None:
        return None
    path = Path(export_root) / row.file
    return path if path.is_file() and path.suffix.lower() == ".uemodel" else None


def thumbnail_path(row, export_root):
    if not row.thumbnail or export_root is None:
        return None
    path = Path(export_root) / row.thumbnail
    return path if path.is_file() else None


def reason_not_importable(row, export_root):
    """Why a row cannot be imported, or "" when it can."""
    return "" if mesh_path(row, export_root) is not None else NO_FILE


# ------------------------------------------------------------------- the layout

def row_offsets(rows):
    """The X offset (metres) of each row's object, objects side by side with a gap, the row centred on 0."""
    widths = [max(r.size[0], 0.1) for r in rows]
    gaps = [GAP * max(a, b) for a, b in zip(widths, widths[1:])]
    centres, at = [], 0.0
    for index, width in enumerate(widths):
        centres.append(at + width / 2.0)
        at += width + (gaps[index] if index < len(gaps) else 0.0)
    middle = at / 2.0
    return [c - middle for c in centres]


# ------------------------------------------------------------------- the manifest in memory

def mesh_entry(row, export_root):
    """A manifest `meshes` entry for a row. The lighter levels are listed only when the file that holds them sits
    beside the mesh."""
    entry = {"package": row.package, "file": row.file, "lod_count": 1,
             "slots": [{"name": s.get("name") or "", "material": s.get("material")} for s in row.slots]}
    if row.lods > 1 and row.file and export_root is not None:
        beside = str(row.file)
        beside = beside[:-len(".uemodel")] + LODS_SUFFIX if beside.lower().endswith(".uemodel") else ""
        if beside and (Path(export_root) / beside).is_file():
            entry["file_all_lods"] = beside
            entry["lod_count"] = row.lods
    return entry


def manifest_of(rows, export_root, foliage=frozenset(), plain=True):
    """A `wuwa.map` manifest in memory with one mesh per row. Rows whose index is in `foliage` are one foliage list
    each; the others are one component each (none with `plain` off); every placement sits at the game's origin: the caller puts the
    objects where they go."""
    meshes = [mesh_entry(r, export_root) for r in rows]
    transform = {"location": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0, 1.0, 1.0]}
    components, instances = [], []
    for index, row in enumerate(rows):
        entry = {"id": "object:%d:%s" % (index, row.package), "mesh": index, "override_materials": [],
                 "world": copy.deepcopy(transform), "local": copy.deepcopy(transform)}
        if index in foliage:
            instances.append(dict(entry, type="FoliageInstancedStaticMeshComponent",
                                  transforms=[copy.deepcopy(transform)]))
        elif plain:
            components.append(dict(entry, type="StaticMeshComponent"))
    data = {"format": map_manifest.FORMAT, "version": map_manifest.MAJOR, "units": "cm", "meshes": meshes,
            "components": components, "instances": instances, "materials": [], "textures": [], "levels": []}
    return map_manifest.Manifest(Path(export_root or ".") / "Objects.json", data)
