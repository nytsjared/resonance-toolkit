"""Scene water (rivers, the sea) as objects of their own, with the geometry the water material reads.

The water material reads two things from its mesh: the light direction (`GN_LightVectors`, from an empty that turns
with the scene sun) and the depth down to the ground under each point (`GN_SceneWaterBed`, a ray cast down to the
landscape). The depth is measured from the object's own place, so a water placement cannot be one of the instancer's
instances: each becomes an object that shares its mesh. Meshes as large as the sea get a Simple subdivision first, so
the depth changes across their large faces.

Placements are picked by their materials: any slot routed to a row whose template is a water template.
"""

import re

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

from ..core import json_read, modifiers
from . import map_files, map_instancing, map_materials, map_meshes, map_space, map_time

TEMPLATES = ("WW_SceneWater", "WW_SceneOcean")
LIGHT_GROUP = "GN_LightVectors"
BED_GROUP = "GN_SceneWaterBed"
LIGHT_MODIFIER = "Light Vectors"
SUBDIVISION = "Water Subdivision"
BED_MODIFIER = "Water Bed"
WATER_TAG = "ww_map_water"           # on a water object: the placement id it stands for
SUN_EMPTY_TAG = "ww_map_water_sun"   # on the empty that turns with the scene sun
BED_TAG = "ww_map_water_bed"         # on a chunk's collection: the name of its ground collection for the water
SUN_EMPTY = "Water Light Direction"
LABEL = "Water"
BED_LABEL = "Water Bed"
SUBDIVISION_LEVELS = 2               # the viewport's
SUBDIVISION_RENDER_LEVELS = 3
BASIN_TAG = "ww_map_water_basin"     # on an object of the water's ground collection that stands for a placed mesh
CUT_TAG = "ww_map_water_cut"         # on an object (and its mesh) holding the landscape faces along one water piece
PIECES_TAG = "ww_map_water_pieces"   # on the chunk's ground collection: the names of the pieces' own ground collections
GROUND_FAMILY = "lit (PBR) mesh"     # the material rows whose meshes count as solid ground
BASIN_MARGIN = 0.5                   # metres: how far past a water piece's outline a mesh still counts as its basin
SHALLOW_MISS_DEPTH = 0.19            # metres: depth of a pool or river piece whose ray finds no ground (the sea keeps the
                                     # node group's deep default)


def water_packages(ctx):
    """The material packages routed to a water template."""
    return {package for package, row in (getattr(ctx, "routed_rows", None) or {}).items()
            if row.get("template") in TEMPLATES}


def _is_water(entry, mesh, materials, packages):
    return any(p in packages for p in map_materials.slot_packages(entry, mesh, materials) if p)


def placement_ids(ctx, skip=frozenset()):
    """The ids of the entries whose placements are water (left out of the instancer, placed by `build`)."""
    packages = water_packages(ctx)
    if not packages:
        return frozenset()
    meshes, materials = ctx.manifest.block("meshes"), ctx.manifest.block("materials")
    found = set()
    for key, entry in map_meshes.placements(ctx.manifest):
        if key == "instances" and map_meshes.is_foliage(entry):
            continue
        entry_id = str(entry.get("id"))
        if entry_id in skip:
            continue
        index = int(entry["mesh"])
        if 0 <= index < len(meshes) and _is_water(entry, meshes[index], materials, packages):
            found.add(entry_id)
    return frozenset(found)


def sun_empty(scene):
    """The empty whose -Z points toward the scene sun (the light direction `GN_LightVectors` reads): a child of the
    scene sun lamp turned half a turn, so it follows the time of day by itself."""
    for obj in scene.objects:
        if obj.get(SUN_EMPTY_TAG):
            return obj
    lamp = map_time.sun_lamp(scene)
    obj = bpy.data.objects.new(SUN_EMPTY, None)
    obj.empty_display_type = "SINGLE_ARROW"
    obj[SUN_EMPTY_TAG] = True
    obj.parent = lamp
    obj.rotation_euler = (3.141592653589793, 0.0, 0.0)
    obj.hide_render = True
    scene.collection.objects.link(obj)
    return obj


def bed_collection(ctx):
    """A collection holding the chunk's landscape objects (the ground the depth is measured to), linked nowhere so it
    draws nothing of its own; its name is kept on the chunk's collection, which removes it with the chunk."""
    from . import map_landscape
    name = "%s %s" % (ctx.place, BED_LABEL)
    collection = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    prefix = "%s %s" % (ctx.place, map_landscape.LABEL)
    for obj in ctx.collection.all_objects:
        if obj.type == "MESH" and obj.name.startswith(prefix) and collection.objects.get(obj.name) is None:
            collection.objects.link(obj)
    ctx.collection[BED_TAG] = collection.name
    return collection


def is_sea(ctx, entry, mesh, materials, huge):
    """True for the open sea: a large mesh, or one whose water slots all use the ocean template."""
    if huge:
        return True
    rows = getattr(ctx, "routed_rows", None) or {}
    templates = {rows[p].get("template") for p in map_materials.slot_packages(entry, mesh, materials)
                 if p and p in rows and rows[p].get("template") in TEMPLATES}
    return templates == {"WW_SceneOcean"}


def _bounds(obj, matrix):
    """The (min, max) corners of `obj`'s box once placed with `matrix`."""
    corners = [matrix @ Vector(c) for c in obj.bound_box]
    return (Vector(min(c[i] for c in corners) for i in range(3)), Vector(max(c[i] for c in corners) for i in range(3)))


def _is_ground(ctx, entry, mesh, materials):
    """True when a placement can be ground under the water: one of its slots is a solid (lit) material the add-on
    builds. Foliage, light cards, decals, glow and sprites are not."""
    rows = getattr(ctx, "routed_rows", None) or {}
    return any(rows.get(p, {}).get("family") == GROUND_FAMILY and rows[p].get("template") not in TEMPLATES
               for p in map_materials.slot_packages(entry, mesh, materials) if p)


class _Ground:
    """A landscape object's faces with their outlines, to cut out the faces along a water piece."""

    def __init__(self, obj):
        mesh = obj.data
        self.obj, count = obj, len(mesh.vertices)
        self.points = np.empty(count * 3, np.float32)
        mesh.vertices.foreach_get("co", self.points)
        self.points = self.points.reshape(-1, 3)
        self.corners = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("vertex_index", self.corners)
        self.starts, self.sizes = (np.empty(len(mesh.polygons), np.int32) for _ in range(2))
        mesh.polygons.foreach_get("loop_start", self.starts)
        mesh.polygons.foreach_get("loop_total", self.sizes)
        self.low = self.high = None
        if len(self.starts):
            matrix = np.array(obj.matrix_basis)
            placed = (self.points @ matrix[:2, :3].T + matrix[:2, 3])[self.corners]
            self.low = np.minimum.reduceat(placed, self.starts)
            self.high = np.maximum.reduceat(placed, self.starts)

    def cut(self, outline, name):
        """An object at the same place with the faces that overlap `outline` (x0, y0, x1, y1), or None without any."""
        if self.low is None:
            return None
        x0, y0, x1, y1 = outline
        faces = np.flatnonzero((self.low[:, 0] <= x1) & (self.high[:, 0] >= x0)
                               & (self.low[:, 1] <= y1) & (self.high[:, 1] >= y0))
        if not len(faces):
            return None
        sizes = self.sizes[faces]
        starts = np.concatenate(([0], np.cumsum(sizes)[:-1])).astype(np.int32)
        loops = np.repeat(self.starts[faces] - starts, sizes) + np.arange(int(sizes.sum()))
        used, corners = np.unique(self.corners[loops], return_inverse=True)
        mesh = bpy.data.meshes.new(name)
        mesh.vertices.add(len(used))
        mesh.vertices.foreach_set("co", self.points[used].ravel())
        mesh.loops.add(len(corners))
        mesh.loops.foreach_set("vertex_index", corners.astype(np.int32).ravel())
        mesh.polygons.add(len(faces))
        mesh.polygons.foreach_set("loop_start", starts)
        mesh.update(calc_edges=True)
        obj = bpy.data.objects.new(name, mesh)
        obj.matrix_basis = self.obj.matrix_basis
        obj[CUT_TAG] = mesh[CUT_TAG] = True
        return obj


def add_basins(ctx, bed, pieces, skip):
    """Put the solid static meshes under each pool or river piece (its basin floor, walls and quay) into a ground
    collection of that piece. `pieces` are the placed non-sea water objects; a mesh counts for a piece when its box
    overlaps the piece's outline and reaches below the piece's surface. Each mesh is one copy that shares the mesh,
    linked to the collections of the pieces it serves and to nothing else (it draws nothing). Of the landscape
    a piece gets only the faces along its outline: the depth is measured straight up and down, so no other face can be
    hit, and every piece holds its own copy of its ground in memory. Returns the number of copies."""
    if not pieces:
        return 0
    outlines = []
    for piece in pieces:
        low, high = _bounds(piece, piece.matrix_basis)
        outlines.append((low.x - BASIN_MARGIN, low.y - BASIN_MARGIN, high.x + BASIN_MARGIN, high.y + BASIN_MARGIN, high.z))
    meshes, materials = ctx.manifest.block("meshes"), ctx.manifest.block("materials")
    wanted = {}                                # (mesh, place) -> the finest level found there
    for key, entry in map_meshes.placements(ctx.manifest):
        if str(entry.get("id")) in skip or (key == "instances" and map_meshes.is_foliage(entry)):
            continue
        index = _source_index(ctx, key, entry, meshes, materials)
        source = ctx.mesh_objects.get(index)
        if source is None or source.type != "MESH" or not len(source.data.polygons):
            continue
        if not _is_ground(ctx, entry, meshes[int(entry["mesh"])], materials):
            continue
        items = entry.get("transforms") or () if key == "instances" else (entry.get("world"),)
        for item in items:
            if not isinstance(item, dict):
                continue
            location, rotation, scale = map_space.transform(item)
            matrix = Matrix.LocRotScale(location, Quaternion(rotation), scale)
            low, high = _bounds(source, matrix)
            served = [n for n, (x0, y0, x1, y1, top) in enumerate(outlines)
                      if low.x <= x1 and high.x >= x0 and low.y <= y1 and high.y >= y0 and low.z < top]
            if not served:
                continue
            level = re.search(r"_LOD(\d+)$", source.name)
            level = int(level.group(1)) if level else 0
            same = (re.sub(r"_LOD\d+$", "", source.name), tuple(round(c, 2) for c in location))
            if same not in wanted or wanted[same][0] > level:      # one copy of a mesh in one place: its finest level
                wanted[same] = (level, source, location, rotation, scale, served)
    found = {}                                 # piece index -> copies serving it
    copies = 0
    for _level, source, location, rotation, scale, served in wanted.values():
        obj = source.copy()
        obj.name = source.name
        obj.rotation_mode = "QUATERNION"
        obj.location, obj.rotation_quaternion, obj.scale = location, rotation, scale
        obj[BASIN_TAG] = True
        copies += 1
        for n in served:
            found.setdefault(n, []).append(obj)
    ground = [_Ground(o) for o in bed.objects if not o.get(BASIN_TAG)]
    names = []
    for n, outline in enumerate(outlines):
        cuts = [g.cut(outline[:4], "%s %d" % (bed.name, n + 1)) for g in ground]
        collection = bpy.data.collections.new("%s %d" % (bed.name, n + 1))
        names.append(collection.name)
        for obj in [c for c in cuts if c is not None] + found.get(n, []):
            collection.objects.link(obj)
        modifier = pieces[n].modifiers.get(BED_MODIFIER)
        ids = modifiers.input_identifiers(modifier.node_group) if modifier is not None else {}
        if "Bed" in ids:
            modifiers.set_input(modifier, ids["Bed"], collection)
    bed[PIECES_TAG] = ";".join(names)
    return copies


def remove_basins(bed):
    """Delete the copies and landscape cuts `add_basins` made and the ground collections of the pieces."""
    for name in str(bed.get(PIECES_TAG, "")).split(";"):
        collection = bpy.data.collections.get(name)
        if collection is None:
            continue
        for obj in [o for o in collection.objects if o.get(BASIN_TAG) or o.get(CUT_TAG)]:
            mesh = obj.data
            bpy.data.objects.remove(obj)
            if mesh is not None and mesh.get(CUT_TAG) and not mesh.users:
                bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(collection)


def add_stack(obj, light_group, bed_group, light, bed, huge, miss_depth=None):
    """`GN_LightVectors`, a Simple subdivision when `huge`, and `GN_SceneWaterBed`, in that order. `miss_depth` is the
    depth written where no ground lies under a point (the node group's own value when None)."""
    modifier = obj.modifiers.new(LIGHT_MODIFIER, "NODES")
    modifier.node_group = light_group
    ids = modifiers.input_identifiers(light_group)
    if "Light Direction" in ids:
        modifiers.set_input(modifier, ids["Light Direction"], light)
    if huge:
        sub = obj.modifiers.new(SUBDIVISION, "SUBSURF")
        sub.subdivision_type = "SIMPLE"
        sub.levels = SUBDIVISION_LEVELS
        sub.render_levels = SUBDIVISION_RENDER_LEVELS
    modifier = obj.modifiers.new(BED_MODIFIER, "NODES")
    modifier.node_group = bed_group
    ids = modifiers.input_identifiers(bed_group)
    if "Bed" in ids:
        modifiers.set_input(modifier, ids["Bed"], bed)
    if miss_depth is not None and "Miss Depth" in ids:
        modifiers.set_input(modifier, ids["Miss Depth"], miss_depth)


def _source_index(ctx, key, entry, meshes, materials):
    """The mesh index the instancer would use for this entry (its vertex-colour or material copy where there is one)."""
    index = int(entry["mesh"])
    if key == "components":
        index = (getattr(ctx, "colour_meshes", None) or {}).get(str(entry.get("id")), index)
    copies = getattr(ctx, "material_meshes", None)
    if copies and entry.get("override_materials") and 0 <= int(entry["mesh"]) < len(meshes):
        packages = tuple(map_materials.slot_packages(entry, meshes[int(entry["mesh"])], materials))
        index = copies.get((index, packages), index)
    return index


def build(ctx, lods=None):
    """An object per water placement (ids in `ctx.water_ids`), with the water geometry stack.
    Returns {"objects", "missing", "subdivided"} or None when there is no water."""
    wanted = getattr(ctx, "water_ids", frozenset())
    if not wanted:
        return None
    counts = {"objects": 0, "missing": 0, "subdivided": 0, "basin": 0}
    pieces = []
    found, lacking = map_files.append(ctx.world_blend, groups=(LIGHT_GROUP, BED_GROUP), materials=())
    if lacking:
        ctx.report.warn("setup", "the world .blend lacks %s: the water has no light direction or ground depth (it "
                                 "reads as deep water)" % ", ".join(lacking))
    light = sun_empty(ctx.scene)
    bed = bed_collection(ctx)
    collection = bpy.data.collections.new("%s %s" % (ctx.place, LABEL))
    ctx.collection.children.link(collection)
    meshes, materials = ctx.manifest.block("meshes"), ctx.manifest.block("materials")
    with json_read.cache_scope():
        for key, entry in map_meshes.placements(ctx.manifest):
            entry_id = str(entry.get("id"))
            if entry_id not in wanted:
                continue
            index = _source_index(ctx, key, entry, meshes, materials)
            source = ctx.mesh_objects.get(index)
            items = entry.get("transforms") or () if key == "instances" else (entry.get("world"),)
            ids = map_instancing.entry_ids(key, entry)
            if source is None:
                counts["missing"] += len(items)
                continue
            radius = (lods or {}).get(index, (0, 0, 0.0))[2]
            for n, item in enumerate(items):
                if not isinstance(item, dict) or ids[n] in ctx.known_ids:
                    continue
                obj = source.copy()
                obj.name = source.name
                location, rotation, scale = map_space.transform(item)
                obj.location = location
                obj.rotation_mode = "QUATERNION"
                obj.rotation_quaternion = rotation
                obj.scale = scale
                obj.visible_shadow = False
                obj.hide_viewport = obj.hide_render = False
                obj[WATER_TAG] = ids[n]
                huge = radius * max(abs(c) for c in scale) >= map_instancing.HUGE_RADIUS
                if not lacking:
                    sea = is_sea(ctx, entry, meshes[int(entry["mesh"])], materials, huge)
                    add_stack(obj, found[LIGHT_GROUP], found[BED_GROUP], light, bed, huge,
                              None if sea else SHALLOW_MISS_DEPTH)
                    counts["subdivided"] += huge
                    if not sea:
                        pieces.append(obj)
                collection.objects.link(obj)
                ctx.placed_ids.append(ids[n])
                counts["objects"] += 1
    if pieces:
        counts["basin"] = add_basins(ctx, bed, pieces, wanted)
    if counts["missing"]:
        ctx.report.warn("map", "%d water placement(s) are left out because their mesh could not be imported"
                        % counts["missing"])
    ctx.report.note("%d water placement(s) are objects of their own with the light direction and the ground depth "
                    "(%d large one(s) subdivided, %d basin / quay mesh(es) added to the ground)"
                    % (counts["objects"], counts["subdivided"], counts["basin"]))
    return counts
