"""A chunk's far ring: what the game shows from far away around the near cells, out to a set distance, placed by the
same instancer as the near placements.

**What is kept.** The game loads a cell when the camera comes within its grid's loading range; the far ring keeps a
far cell when its area comes within both that range and the Far Distance of the chunk's near cells:
- the real meshes of the streaming grids (`Grid_StaticMeshHLOD_*`: rocks, walls, ruins, loaded within 100 m to 1.6 km),
  with their levels of detail from the first lighter one (they are never seen as close as the near placements);
- the meshes loaded from very far (towers, towns, landmarks) and the merged far meshes (`Grid_HLOD_*`) that stand for
  whole areas, each at its lightest level of detail.
Imposter cards for distant trees and props are left out (they only make sense at the game's own distances), and so is
the far landscape, which the terrain ring and region terrain stand for.

The far ring's meshes go into a mesh collection of their own (`<place> Far Meshes`), so the near placements' mesh
order is untouched. Its placements go into `<place> Far`, one collection per set of data layers, like the near ones,
without the near placements' distance cull (they are distant by nature); the levels of detail and the small-object
cull work as for the near ones.

**Covered cells.** A far cell stands in for cells of other grids (its `stands_for`: static meshes and foliage for an
imposter or HLOD cell, the landscape for a far landscape cell). A merged far mesh also stands for the real meshes
built into it, the streaming grids. Where near cells of those grids (from any chunk in the scene) and the streaming
cells the far ring keeps cover the far cell's whole area, the game draws them instead, so the far cell is left out; a
cell only partly covered stays. Cells that stand for nothing (meshes kept from very far) always stay. The choice is made again
when a chunk is added or removed.
"""

import fnmatch
import json
import time
from pathlib import Path

import bpy

from ..core import json_read
from . import (map_chunks, map_files, map_glow, map_import, map_instancing, map_lods, map_manifest, map_materials,
               map_meshes, map_report, map_terrain)

FAR_TAG = "ww_map_far"                  # on a chunk's collection: the name of its far collection
NEAR_CELLS = "ww_map_near_cells"        # on a chunk's collection: its near cells as JSON [[grid, x0, y0, x1, y1]]
FAR_LABEL = "Far"
SAMPLES = 8                             # samples per side when testing whether near cells cover a far cell
NOTHING = "none"
SKIPPED = "ww_map_far_skipped"          # on a far collection: the far cells it leaves out
DISTANCE = "ww_map_far_distance"        # scene setting: how far around the near cells the far ring reaches
USED_DISTANCE = "ww_map_far_used"       # on a far collection: the distance it was built with, in cm
SKIPPED_GRIDS = ("Grid_Imposter_*", "Grid_LandscapeHLOD")  # far grids never kept: imposter cards, far landscape
REAL_GRIDS = ("Grid_StaticMeshHLOD_*",)     # streaming grids of real meshes, built into the merged far meshes
MERGED_GRIDS = ("Grid_HLOD_*",)             # merged far meshes: they also stand for the streaming grids
REAL_FIRST_LEVEL = 1                        # the real meshes' finest level imported: never seen close enough for 0
CM = 100.0


def rect_of(cell):
    """A cell's area [x0, y0, x1, y1] in cm from its `bounds`, else its `content_bounds`; None when it has none."""
    bounds = cell.get("bounds") or {}
    low, high = bounds.get("min"), bounds.get("max")
    if low and high and high[0] > low[0] and high[1] > low[1]:
        return [float(low[0]), float(low[1]), float(high[0]), float(high[1])]
    content = cell.get("content_bounds") or {}
    low, high = content.get("Min"), content.get("Max")
    if content.get("IsValid") and low and high and high["X"] > low["X"] and high["Y"] > low["Y"]:
        return [float(low["X"]), float(low["Y"]), float(high["X"]), float(high["Y"])]
    return None


def stands_for(cell):
    """The grid name patterns a far cell stands in for ([] when it stands for none): the names before the
    explanation in its `stands_for`, split at "/"."""
    text = str(cell.get("stands_for") or "").strip()
    if not text or text.lower().startswith(NOTHING):
        return []
    names = text.split("(", 1)[0]
    return [name.strip() for name in names.split("/") if name.strip()]


def near_cells(manifest):
    """[[grid, x0, y0, x1, y1]] of the manifest's near cells that have an area."""
    found = []
    for cell in manifest.block("cells"):
        if isinstance(cell, dict) and cell.get("ring") == "near":
            rect = rect_of(cell)
            if rect is not None:
                found.append([str(cell.get("grid") or "")] + rect)
    return found


def store_near_cells(collection, manifest):
    collection[NEAR_CELLS] = json.dumps(near_cells(manifest))


def scene_near_cells(scene):
    found = []
    for chunk in map_chunks.chunks(scene):
        try:
            found.extend(json.loads(chunk.get(NEAR_CELLS, "[]")))
        except ValueError:
            continue
    return found


def _matches(cell, patterns):
    grid = str(cell.get("grid") or "")
    return any(fnmatch.fnmatchcase(grid, pattern) for pattern in patterns)


def covered(cell, near):
    """True when near cells of the grids `cell` stands for cover its whole area (sampled on a grid of points)."""
    patterns = stands_for(cell)
    if patterns and _matches(cell, MERGED_GRIDS):
        patterns = patterns + list(REAL_GRIDS)
    rect = rect_of(cell)
    if not patterns or rect is None:
        return False
    mine = [r[1:] for r in near if any(fnmatch.fnmatchcase(r[0], p) for p in patterns)]
    if not mine:
        return False
    x0, y0, x1, y1 = rect
    for i in range(SAMPLES):
        x = x0 + (i + 0.5) * (x1 - x0) / SAMPLES
        for j in range(SAMPLES):
            y = y0 + (j + 0.5) * (y1 - y0) / SAMPLES
            if not any(a <= x <= c and b <= y <= d for a, b, c, d in mine):
                return False
    return True


def covered_cells(manifest, near):
    return {str(c.get("name")) for c in manifest.block("cells")
            if isinstance(c, dict) and c.get("ring") == "far" and covered(c, near)}


def kept_grid(cell):
    return not _matches(cell, SKIPPED_GRIDS)


def is_real(cell):
    return _matches(cell, REAL_GRIDS)


def cell_reach(cell, reach):
    """How far from the near cells the cell is kept: its grid's loading range, at most `reach` (cm)."""
    loading = cell.get("loading_range")
    try:
        return min(reach, float(loading)) if loading else reach
    except (TypeError, ValueError):
        return reach


def gap(rect, other):
    """The distance between two areas [x0, y0, x1, y1]; 0 when they touch or overlap."""
    dx = max(other[0] - rect[2], rect[0] - other[2], 0.0)
    dy = max(other[1] - rect[3], rect[1] - other[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


def within(cell, own, reach):
    """True when the far cell's area comes within `reach` (cm) of one of the areas `own`."""
    rect = rect_of(cell)
    return rect is not None and any(gap(rect, r) <= reach for r in own)


def left_out(manifest, near, own, reach):
    """The far cells the far ring leaves out: imposter cards and the far landscape, those farther from the chunk's own
    near areas `own` than their loading range or `reach` (cm), and those the near cells in the scene (`near`) and the
    kept streaming cells cover."""
    far = [c for c in manifest.block("cells") if isinstance(c, dict) and c.get("ring") == "far"]
    reached = [c for c in far if kept_grid(c) and within(c, own, cell_reach(c, reach))]
    real = [[str(c.get("grid") or "")] + rect_of(c) for c in reached if is_real(c) and rect_of(c)]
    cover = list(near) + real
    kept = {str(c.get("name")) for c in reached if not covered(c, cover)}
    return {str(c.get("name")) for c in far} - kept


def real_cells(manifest):
    return {str(c.get("name")) for c in manifest.block("cells")
            if isinstance(c, dict) and c.get("ring") == "far" and is_real(c)}


def reach_of(scene):
    return float(getattr(scene, DISTANCE, 1000.0)) * CM


def own_areas(chunk):
    try:
        return [r[1:] for r in json.loads(chunk.get(NEAR_CELLS, "[]"))]
    except ValueError:
        return []


def needs_update(scene, chunk):
    """True when the chunk's far ring was built with another Far Distance than the scene's."""
    far = far_collection(chunk)
    return far is not None and abs(float(far.get(USED_DISTANCE, -1.0)) - reach_of(scene)) > 0.5


def far_collection(chunk):
    return bpy.data.collections.get(chunk.get(FAR_TAG, ""))


def has_far(chunk):
    return far_collection(chunk) is not None


def _clear_points(far):
    for child in list(far.children):
        if map_terrain.TERRAIN_TAG in child:
            continue
        map_chunks.remove_look_meshes(child.objects)
        map_chunks.remove_objects(child.objects)
        bpy.data.collections.remove(child)


def terrain_collection(far):
    return next((c for c in far.children if map_terrain.TERRAIN_TAG in c), None)


def _terrain(ctx, chunk, far, reach):
    """(Re)build the chunk's terrain ring and region terrain out to `reach` cm."""
    collection = terrain_collection(far)
    if collection is None:
        collection = bpy.data.collections.new("%s %s %s" % (ctx.place, FAR_LABEL, map_terrain.TERRAIN_LABEL))
        far.children.link(collection)
    map_terrain.clear(collection)
    return map_terrain.build(ctx, collection, own_areas(chunk), reach)


def _drop_unused(meshes_collection, mesh_objects, lod_objects):
    """Remove the far meshes no longer used after a rebuild (unless another collection still holds them), so the
    instancer's mesh order matches the meshes in use."""
    keep = {o.name for o in mesh_objects.values()} | {o.name for levels in lod_objects.values() for o in levels}
    going = []
    for obj in list(meshes_collection.objects):
        if obj.name in keep:
            continue
        if len(obj.users_collection) > 1:
            meshes_collection.objects.unlink(obj)
            continue
        going.append(obj)
    map_chunks.remove_objects(going)


def register():
    setattr(bpy.types.Scene, DISTANCE, bpy.props.FloatProperty(
        name="Far Distance", default=1000.0, min=0.0, soft_max=10000.0, subtype="DISTANCE", unit="LENGTH",
        description="How far around a chunk's near cells its far ring reaches: towers, towns and the merged far "
                    "meshes within it are placed. Larger reaches cost memory and import time; press the far ring "
                    "button again to apply a change. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, DISTANCE):
        delattr(bpy.types.Scene, DISTANCE)


def _place(ctx, far, order, lods, skip_cells):
    """The far ring's point objects in `far`, leaving out placements of the cells in `skip_cells`. Returns
    (placed, cells left out)."""
    apart = {str(e.get("id")) for _k, e in map_meshes.placements(ctx.manifest, far=True)
             if str(e.get("cell")) in skip_cells}
    counts, placed_ids = {}, []
    with json_read.cache_scope():
        groups = map_instancing.collect(ctx.manifest, order, ctx.export_root, counts, ctx.known_ids, placed_ids,
                                        frozenset(), lods, frozenset(apart), far=True,
                                        glow_rows=map_glow.rows_of(ctx))
    placed, objects, collections = 0, [], {}
    for key, clear, foliage, look, wind, glow in sorted(groups):
        label = map_instancing.layer_label(key, {})
        if glow:
            label = glow if not key else "%s %s" % (glow, label)
        if clear:
            label = "%s %s" % (map_instancing.SEE_THROUGH_LABEL, label)
        collection = collections.get((key, clear, glow))
        if collection is None:
            collection = collections[(key, clear, glow)] = bpy.data.collections.new(
                "%s %s %s" % (ctx.place, FAR_LABEL, label))
            far.children.link(collection)
            collection["ww_map_layers"] = list(key)
            if clear:
                collection.hide_viewport = True
                collection.hide_render = True
        points = groups[(key, clear, foliage, look, wind, glow)]
        obj = map_instancing.place_points(ctx, "%s Far Placements %s%s" % (ctx.place, label,
                                                                        map_instancing.look_label(look)),
                                          points, collection, foliage, look)
        map_lods.follow_camera(obj, ctx.scene)
        obj[map_lods.FAR_TAG] = True
        objects.append(obj)
        placed += len(points)
    if objects:
        map_lods.apply(ctx.scene, objects=objects)
    map_chunks.save_far_ids(ctx.collection, placed_ids)
    return placed, len(skip_cells), counts


def _context(chunk, scene, world_blend, export_root):
    path = Path(chunk[map_chunks.ROOT_TAG])
    manifest = map_manifest.load(path)
    export_root = Path(export_root) if export_root is not None else map_import.export_root_of(path)
    ctx = map_import.MapContext(manifest, scene, Path(world_blend), export_root)
    ctx.collection = chunk
    found, missing = map_files.append(world_blend)
    if missing:
        return None, "the world .blend lacks %s; install the map groups into it" % ", ".join(missing)
    ctx.instancer = found[map_files.INSTANCER]
    ctx.placeholder = found[map_files.PLACEHOLDER]
    others = {c for c in map_chunks.chunks(scene) if c is not chunk}
    ctx.known_ids = frozenset(i for c in others for i in map_chunks.ids_of(c, far=True))
    return ctx, ""


def _meshes(ctx):
    """Import (or find again, by name) the far ring's meshes into `ctx.meshes_collection`. Returns (imported, order,
    lods). A job (`core/steps.py`)."""
    real = real_cells(ctx.manifest)
    used, detailed = set(), set()
    for _k, entry in map_meshes.placements(ctx.manifest, far=True):
        cell = str(entry.get("cell"))
        if cell not in ctx.far_left_out:
            (detailed if cell in real else used).add(int(entry["mesh"]))
    # Real meshes are seen from as close as the near cells' edge: their levels of detail from the first lighter one;
    # the rest only their lightest.
    ctx.mesh_span = (0.05, 0.3)
    imported = yield from map_meshes.import_meshes_steps(ctx, detailed, first=REAL_FIRST_LEVEL)
    ctx.mesh_span = (0.3, 0.6)
    imported += yield from map_meshes.import_meshes_steps(ctx, used - detailed, lods=False, lightest=True)
    ctx.mesh_span = None
    yield ctx.mark("checking which faces the game draws", 0.6)
    order = map_meshes.order(ctx.mesh_objects, ctx.lod_objects)
    meshes = ctx.manifest.block("meshes")
    with json_read.cache_scope():
        one_sided = map_materials.one_sided_slots(map_meshes.placements(ctx.manifest, far=True), meshes,
                                                  ctx.manifest.block("materials"), ctx.export_root, {})
        map_materials.apply_sides(ctx.mesh_objects, ctx.lod_objects, one_sided, ctx.placeholder, meshes)
        firsts = getattr(ctx, "mesh_first", {})        # the real meshes start at a lighter level
        lods = {index: map_lods.mesh_lods(meshes[index], ctx.export_root, 1 + len(ctx.lod_objects.get(index, ())),
                                          first=firsts.get(index, 0))
                for index in ctx.mesh_objects}
    return imported, order, lods


def run(scene, chunk, world_blend=None, context=None, export_root=None, on_step=None):
    """`run_steps` run at once."""
    from ..core import steps
    return steps.run_through(run_steps(scene, chunk, world_blend, context, export_root, on_step))


def run_steps(scene, chunk, world_blend=None, context=None, export_root=None, on_step=None):
    """Import the far ring of the chunk collection `chunk`. Returns (placements made, message); (None, reason) when
    it cannot. `on_step(label, fraction)` is told how far it is. A job (`core/steps.py`)."""
    if chunk is None or map_chunks.ROOT_TAG not in chunk:
        return None, "not a map chunk"
    if has_far(chunk):
        return None, "%s already has its far ring" % chunk.name
    start = time.perf_counter()
    map_import.use_origin(scene)
    world = world_blend or map_files.world_blend(context)
    reason = map_files.precheck(world)
    if reason:
        return None, reason
    try:
        ctx, reason = _context(chunk, scene, world, export_root)
    except map_manifest.ManifestError as error:
        return None, str(error)
    if ctx is None:
        return None, reason
    map_import.keep_for_cancel(scene, world)
    ctx.on_step = on_step
    yield ctx.mark("choosing the far cells", 0.02)
    meshes_collection = bpy.data.collections.new("%s Far Meshes" % chunk.name)
    meshes_collection[map_chunks.ROOT_TAG] = chunk[map_chunks.ROOT_TAG]
    chunk[map_chunks.FAR_MESHES_TAG] = meshes_collection.name
    ctx.meshes_collection = meshes_collection
    reach = reach_of(scene)
    skip = left_out(ctx.manifest, scene_near_cells(scene), own_areas(chunk), reach)
    ctx.far_left_out = skip
    imported, order, lods = yield from _meshes(ctx)
    far = bpy.data.collections.new("%s %s" % (chunk.name, FAR_LABEL))
    chunk.children.link(far)
    chunk[FAR_TAG] = far.name
    yield ctx.mark("placing the far meshes", 0.65)
    placed, left, counts = _place(ctx, far, order, lods, skip)
    yield ctx.mark("building the terrain ring", 0.75)
    terrain = _terrain(ctx, chunk, far, reach)
    far[SKIPPED] = sorted(skip)
    far[USED_DISTANCE] = reach
    from . import map_states
    map_states.apply(scene)
    seconds = time.perf_counter() - start
    lines = ["", "[far ring]",
             "  %d placement(s) of %d mesh(es) (%d imported), %.1f s" % (placed, len(ctx.mesh_objects), imported,
                                                                         seconds),
             "  %d far cell(s) left out: imposter cards, farther than %.0f m, or covered by near cells"
             % (left, reach / CM),
             "  terrain ring: %d component(s); region terrain: %d quad(s) from %s"
             % (terrain["ring"], terrain["region_quads"], ", ".join(terrain["regions"]) or "no file")]
    if counts.get("known"):
        lines.append("  %d placement(s) already in the scene from another chunk" % counts["known"])
    if counts.get("missing"):
        lines.append("  %d placement(s) left out: their mesh could not be imported" % counts["missing"])
    lines.extend("  %s" % line for line in ctx.report.as_text().splitlines() if line.strip())
    text = bpy.data.texts.get(map_report.TEXT_PREFIX + ctx.place)
    if text is not None:
        text.write("\n".join(lines) + "\n")
    return placed, "%s far ring: %d placements of %d meshes within %.0f m" % (
        ctx.place, placed, len(ctx.mesh_objects), reach / CM)


def refresh(scene, world_blend=None, only=None, on_step=None):
    """`refresh_steps` run at once."""
    from ..core import steps
    return steps.run_through(refresh_steps(scene, world_blend, only, on_step))


def refresh_steps(scene, world_blend=None, only=None, on_step=None):
    """Choose again which far cells each chunk's far ring (or only the chunk `only`'s) leaves out, after a chunk was
    added or removed or the Far Distance changed. Returns the number of chunks whose far ring was rebuilt. A job
    (`core/steps.py`)."""
    near = scene_near_cells(scene)
    reach = reach_of(scene)
    map_import.use_origin(scene)
    done = 0
    for chunk in map_chunks.chunks(scene):
        if only is not None and chunk is not only:
            continue
        far = far_collection(chunk)
        meshes_collection = bpy.data.collections.get(chunk.get(map_chunks.FAR_MESHES_TAG, ""))
        if far is None or meshes_collection is None:
            continue
        world = world_blend or map_files.world_blend(None)
        try:
            ctx, _reason = _context(chunk, scene, world, None)
        except map_manifest.ManifestError:
            continue
        if ctx is None:
            continue
        ctx.on_step = on_step
        yield ctx.mark("rebuilding the far ring of %s" % chunk.name, 0.02)
        skip = left_out(ctx.manifest, near, own_areas(chunk), reach)
        terrain = terrain_collection(far)
        if terrain is None or abs(float(terrain.get(map_terrain.TERRAIN_TAG, -1.0)) - reach) > 0.5:
            _terrain(ctx, chunk, far, reach)
            if skip == set(far.get(SKIPPED, ())):
                far[USED_DISTANCE] = reach
                done += 1
                continue
        if skip == set(far.get(SKIPPED, ())):
            far[USED_DISTANCE] = reach
            continue
        ctx.meshes_collection = meshes_collection
        ctx.far_left_out = skip
        _imported, order, lods = yield from _meshes(ctx)
        yield ctx.mark("placing the far meshes", 0.65)
        _clear_points(far)
        _drop_unused(meshes_collection, ctx.mesh_objects, ctx.lod_objects)
        _place(ctx, far, order, lods, skip)
        far[SKIPPED] = sorted(skip)
        far[USED_DISTANCE] = reach
        done += 1
    if done:
        from . import map_states
        map_states.apply(scene)
    return done
