"""Placements with their own vertex colours: a mesh copy that carries them.

The game lets a placed mesh carry its own vertex colours, one set per level of detail, in place of the mesh's
(painted per placement: the layered foam of a waterfall, the tints of rocks and ground). The map export lists them per
component (`override_vertex_colors`: level, vertex count, where its bytes start) and writes the bytes to a file beside
the manifest (4 bytes a vertex, R G B A, in the mesh level's vertex order; equal sets stored once).

Such a placement is instanced from a copy of its mesh, and of each lighter level, whose `COL0` holds its colours. The
copy keeps the mesh's materials and is shared by every placement with the same colours. Each mesh level takes the
set of its own level, else the one set with its vertex count (a placement can hold a set for a level the exported mesh
lacks); a level with neither keeps the mesh's own colours, and the import says so.
"""

import zlib
from pathlib import Path

import bpy
import numpy as np

from . import map_lods, map_meshes

ATTRIBUTE = "COL0"
COPY_SUFFIX = "~%06x"          # a copy's name: the mesh object's name + this (sorts after the mesh's lighter levels)


def colour_file(manifest):
    """The manifest's vertex colour file, or None when the manifest has none or the file is missing."""
    block = manifest.data.get("vertex_colors") or {}
    if not block.get("file"):
        return None
    path = Path(manifest.path).parent / block["file"]
    return path if path.is_file() else None


def write_colours(mesh, data, offset, vertices):
    """Set `mesh`'s `COL0` (per face corner, bytes) from `vertices` R G B A bytes at `offset` in `data`. Returns
    whether they fit the mesh."""
    if vertices != len(mesh.vertices) or offset < 0 or offset + 4 * vertices > len(data):
        return False
    colours = np.frombuffer(data, dtype=np.uint8, count=4 * vertices, offset=offset).reshape(vertices, 4)
    corners = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    attribute = mesh.color_attributes.get(ATTRIBUTE)
    if attribute is not None and (attribute.domain != "CORNER" or attribute.data_type != "BYTE_COLOR"):
        mesh.color_attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = mesh.color_attributes.new(ATTRIBUTE, "BYTE_COLOR", "CORNER")
    attribute.data.foreach_set("color", (colours[corners] / 255.0).astype(np.float32).ravel())
    return True


def matching(sets, level, vertices):
    """The colour set for a mesh level of `vertices` vertices: the level's own when it fits, else the one set that
    has that vertex count (a placement can hold a set for a level the exported mesh does not have, so its sets sit
    one level ahead), else None."""
    own = sets.get(level)
    if own is not None and int(own["vertices"]) == vertices:
        return own
    fits = [s for s in sets.values() if int(s["vertices"]) == vertices]
    return fits[0] if len(fits) == 1 else None


def make_copies(ctx, lods=None):
    """The mesh copies for this import's placements that carry their own colours. Adds each copy to
    `ctx.mesh_objects` / `ctx.lod_objects` (and `lods`) under an index of its own (negative) and sets
    `ctx.colour_meshes` {placement id: that index}. Returns {"placements", "copies", "mismatched"}."""
    ctx.colour_meshes = {}
    counts = {"placements": 0, "copies": 0, "mismatched": 0}
    entries = [e for key, e in map_meshes.placements(ctx.manifest) if key == "components"
               and e.get("override_vertex_colors") and str(e.get("id")) not in ctx.known_ids]
    if not entries:
        return counts
    path = colour_file(ctx.manifest)
    if path is None:
        ctx.report.warn("map", "%d placement(s) have their own vertex colours, but the manifest's colour file is not "
                               "in the export; they keep their meshes' colours" % len(entries))
        return counts
    data = path.read_bytes()
    made = {}
    for entry in entries:
        index = int(entry["mesh"])
        base = ctx.mesh_objects.get(index)
        if base is None:
            continue
        sets = {int(s["lod"]): s for s in entry["override_vertex_colors"]}
        key = (index, tuple(sorted((level, int(s["offset"]), int(s["vertices"])) for level, s in sets.items())))
        if key not in made:
            # Named by the colours themselves: offsets point into each chunk's own colour file.
            digest = 0
            for level, offset, count in key[1]:
                digest = zlib.crc32(data[offset:offset + 4 * count], zlib.crc32(repr((level, count)).encode("utf-8"), digest))
            name = base.name + COPY_SUFFIX % (digest & 0xFFFFFF)
            levels = []
            for level, source in enumerate([base] + list(ctx.lod_objects.get(index, ()))):
                level_name = name if level == 0 else map_lods.lod_name(name, level)
                obj = bpy.data.objects.get(level_name)
                if obj is None or obj.type != "MESH":
                    mesh = source.data.copy()
                    mesh.name = level_name
                    found = matching(sets, level, len(mesh.vertices))
                    if found is None:
                        counts["mismatched"] += level in sets
                    elif not write_colours(mesh, data, int(found["offset"]), int(found["vertices"])):
                        counts["mismatched"] += 1
                    obj = bpy.data.objects.new(level_name, mesh)
                    counts["copies"] += 1
                if ctx.meshes_collection.objects.get(obj.name) is None:
                    ctx.meshes_collection.objects.link(obj)
                levels.append(obj)
            own = -1 - len(made)
            ctx.mesh_objects[own] = levels[0]
            ctx.lod_objects[own] = levels[1:]
            if lods is not None and index in lods:
                lods[own] = lods[index]
            made[key] = own
        ctx.colour_meshes[str(entry["id"])] = made[key]
        counts["placements"] += 1
    return counts
