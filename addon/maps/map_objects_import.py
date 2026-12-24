"""Import meshes picked from the mesh catalog into the scene, through the map import's own mesh and material steps.

A pick becomes one of two things, decided by what its materials are:
* a plain mesh object at the 3D cursor (the mesh data is shared with every other object of the same mesh);
* for foliage (a material whose master has a shadow proxy), a point object that instances the mesh, so any number
  of copies cost one mesh (`map_objects_scatter` adds the copies); it carries the map's wind, shadow proxy and
  levels of detail and is never left out for distance.

Each import makes a collection of its own under the scene; Remove takes it, its objects, the shadow proxies, and the
meshes and materials nothing else uses. The import runs as a job in steps (`core/steps.py`).
"""

from pathlib import Path

import bpy

from ..core import json_read
from ..importer import ueformat
from . import (map_chunks, map_display, map_files, map_grading, map_foliage, map_grass, map_import, map_instancing, map_lods, map_materials,
               map_meshes, map_objects, map_objects_lighting, map_objects_scatter, map_scene_materials, map_shadow_proxy, map_space)

BATCH_TAG = "ww_object_batch"           # on an import's collection
MESHES_TAG = "ww_object_meshes"         # on it: the name of its hidden mesh collection
FOLIAGE_TAG = "ww_object_foliage"       # on a point object of foliage
OBJECT_TAG = map_objects_scatter.OBJECT_TAG
INFO_TAG = "ww_object_info"             # on an object: {"group", "subtype", "region", "thumbnail", "name"}
GROUP_NAME = "Objects"


def batches(scene):
    return [c for c in scene.collection.children_recursive if c.get(BATCH_TAG)]


def make_context(rows, scene, world, export_root, manifest, on_step=None):
    ctx = map_import.MapContext(manifest, scene, Path(world), export_root)
    ctx.on_step = on_step
    ctx.apart_ids = frozenset()
    ctx.water_ids = frozenset()
    ctx.far_sea = frozenset()
    return ctx


def _cursor(scene, context):
    cursor = getattr(scene, "cursor", None)
    return cursor.location.copy() if cursor is not None else None


def import_steps(rows, scene, context=None, export_root=None, centre=None, on_step=None, world_blend=None):
    """Import `rows` (catalog rows) at `centre` (Blender metres; default the 3D cursor), with the world .blend of the
    preferences or `world_blend`. Returns (the import's
    collection or None, a message). A job (`core/steps.py`)."""
    from mathutils import Vector
    if export_root is None:
        return None, "the export folder is not known"
    if getattr(scene, "uf_settings", None) is None:
        return None, ("the UEFormat extension is not enabled in this Blender, and meshes are read through it: turn it "
                      "on in Preferences > Get Extensions, then import again")
    world = world_blend or map_files.world_blend(context)
    reason = map_files.precheck(world)
    if reason:
        return None, reason
    unavailable = [r for r in rows if map_objects.reason_not_importable(r, export_root)]
    rows = [r for r in rows if r not in unavailable]
    if not rows:
        return None, "none of the picked meshes is in the export yet: export them in the Studio first"
    centre = Vector(centre) if centre is not None else (_cursor(scene, context) or Vector((0.0, 0.0, 0.0)))
    manifest = map_objects.manifest_of(rows, export_root)
    ctx = make_context(rows, scene, world, export_root, manifest, on_step)
    found, missing = map_files.append(world)
    if missing:
        return None, "the world .blend lacks %s; install the map groups into it" % ", ".join(missing)
    ctx.instancer = found[map_files.INSTANCER]
    ctx.placeholder = found[map_files.PLACEHOLDER]
    batch = bpy.data.collections.new(rows[0].name if len(rows) == 1 else "%s and %d more" % (rows[0].name, len(rows) - 1))
    batch[BATCH_TAG] = True
    scene.collection.children.link(batch)
    ctx.collection = batch
    ctx.meshes_collection = bpy.data.collections.new("%s Meshes" % batch.name)
    ctx.meshes_collection[BATCH_TAG] = True
    batch[MESHES_TAG] = ctx.meshes_collection.name
    previous_origin = map_space.origin()
    map_space.set_origin(None)
    try:
        message = yield from _build(ctx, rows, batch, centre, context, unavailable)
    except BaseException:
        remove_batch(scene, batch)
        raise
    finally:
        map_space.set_origin(previous_origin)
    if not any(o.get(OBJECT_TAG) for o in batch.all_objects):
        warned = ctx.report.warnings[0][1] if ctx.report.warnings else "no mesh could be imported"
        remove_batch(scene, batch)
        return None, "nothing was imported: %s" % warned
    return batch, message


def _build(ctx, rows, batch, centre, context, unavailable):
    manifest, export_root = ctx.manifest, ctx.export_root
    used = set(range(len(rows)))
    yield ctx.mark("importing the meshes", 0.05)
    ctx.mesh_span = (0.05, 0.5)
    skeletal = {i for i in used if is_skeletal(rows[i])}
    for index in sorted(skeletal):
        yield ctx.mark("importing %s" % rows[index].name, 0.05)
        _import_skeletal(ctx, index, rows[index])
    yield from map_meshes.import_meshes_steps(ctx, used - skeletal)
    ctx.mesh_span = None
    meshes = manifest.block("meshes")
    yield ctx.mark("making the materials", 0.55)
    with json_read.cache_scope():
        one_sided = map_materials.one_sided_slots(map_meshes.placements(manifest), meshes, manifest.block("materials"),
                                                  export_root, {})
        map_materials.apply_sides(ctx.mesh_objects, ctx.lod_objects, one_sided, ctx.placeholder, meshes)
        lacking = map_scene_materials.prepare(ctx)
        if lacking:
            ctx.report.warn("setup", "the world .blend lacks the material template(s) %s; their materials keep the "
                                     "flat stand-in" % ", ".join(lacking))
        yield from map_scene_materials.route_meshes_steps(ctx)
    map_scene_materials.apply_object_flags(ctx)
    map_scene_materials.exact_colours(ctx)
    foliage = {i for i, obj in ctx.mesh_objects.items() if i >= 0 and map_shadow_proxy.object_kind(obj)}
    for index in [i for i in list(ctx.lod_objects) if i not in foliage]:
        for level in ctx.lod_objects[index]:
            data = level.data
            bpy.data.objects.remove(level)
            if data is not None and data.users == 0:
                bpy.data.meshes.remove(data)
        ctx.lod_objects[index] = []
    from mathutils import Vector
    offsets = map_objects.row_offsets(rows)
    spots = {i: centre + Vector((offsets[i], 0.0, 0.0)) for i in range(len(rows))}
    yield ctx.mark("placing the objects", 0.7)
    made = []
    for index, obj in sorted(ctx.mesh_objects.items()):
        if index in foliage or index < 0 or obj.type != "MESH":
            continue
        new = bpy.data.objects.new(rows[index].name, obj.data)
        new.location = spots[index]
        new.visible_shadow = obj.visible_shadow
        new.visible_camera = obj.visible_camera
        batch.objects.link(new)
        _mark(new, rows[index])
        made.append(new)
    points = []
    if foliage:
        points = yield from _place_foliage(ctx, rows, foliage, spots, context)
    map_scene_materials.report(ctx)
    scene = ctx.scene
    if not map_chunks.chunks(scene):         # a scene without a map has no display stage or colour grade yet
        from ..core import prefs
        map_display.ensure(scene, prefs.shader_blend(context) or ctx.world_blend, ctx.report)
        if not scene.get(map_grading.APPLIED):
            map_grading.setup(scene, ctx.report, export_root, "map")
    if map_objects_lighting.needed(scene):
        yield ctx.mark("setting the lighting", 0.9)
        map_objects_lighting.set_up(scene, ctx.world_blend, export_root, ctx.report)
    folded = map_scene_materials.merge_duplicates()
    for obj in made + points:
        obj.select_set(True)
    parts = []
    if made:
        parts.append("%d object(s)" % len(made))
    if points:
        parts.append("%d foliage object(s) (%d mesh(es)), copies with Scatter" % (len(points), len(foliage)))
    text = "imported %s%s" % (" and ".join(parts) or "nothing", ("; %d not in the export" % len(unavailable))
                              if unavailable else "")
    if folded:
        text += "; %d material(s) folded into look-alikes" % folded
    if ctx.report.warnings:
        text += " (%d warning(s): %s)" % (len(ctx.report.warnings), ctx.report.warnings[0][1])
    text += "".join("; " + n for n in ctx.report.notes if "camera" in n)
    return text


def is_skeletal(row):
    """Whether a row's mesh is a skeletal one (its name starts with SK_)."""
    return row.package.rsplit("/", 1)[-1].upper().startswith("SK_")


def _import_skeletal(ctx, index, row):
    """A skeletal mesh as a plain mesh in its rest pose: imported with its armature, the mesh kept and the armature
    dropped, then made into the shared mesh object the material steps work on."""
    name = map_meshes.object_name(row.package)
    obj = map_meshes._shared(ctx, name)
    if obj is None:
        path = map_objects.mesh_path(row, ctx.export_root)

        def make(_level):
            before = set(bpy.data.objects)
            ueformat.import_model(path, ctx.report, scene=ctx.scene)
            new = [o for o in bpy.data.objects if o not in before]
            roots = [o for o in new if o.parent is None or o.parent not in new]
            for extra in roots[1:]:
                bpy.data.objects.remove(extra)
            return roots[0] if roots else None

        mesh = map_meshes._import_mesh(ctx, path, row.name, lod=0, make=make)
        if mesh is None:
            return
        obj = map_meshes._new_object(ctx, name, mesh)
    ctx.mesh_objects[index] = obj
    ctx.lod_objects[index] = []


def _mark(obj, row):
    obj[OBJECT_TAG] = row.package
    obj[INFO_TAG] = {"name": row.name, "group": row.group, "subtype": row.subtype, "region": row.region,
                     "thumbnail": row.thumbnail or ""}


def _place_foliage(ctx, rows, foliage, spots, context):
    """The point objects of the foliage picks, built by the map's own placement step on a manifest that holds only
    them. Returns the point objects."""
    scene, export_root = ctx.scene, ctx.export_root
    plain = ctx.manifest
    ctx.manifest = map_objects.manifest_of(rows, export_root, foliage=frozenset(foliage), plain=False)
    for entry in ctx.manifest.block("instances"):
        index = int(entry["mesh"])
        place = map_space.game_position(tuple(spots[index]))
        for item in [entry["world"], entry["local"]] + list(entry["transforms"]):
            item["location"] = [place[0], place[1], place[2]]
    meshes = ctx.manifest.block("meshes")
    try:
        with json_read.cache_scope():
            lods = {index: map_lods.mesh_lods(meshes[index], export_root, 1 + len(ctx.lod_objects.get(index, ())))
                    for index in ctx.mesh_objects}
        order = map_meshes.order(ctx.mesh_objects, ctx.lod_objects)
        yield ctx.mark("placing the foliage", 0.8)
        yield from map_instancing.build_steps(ctx, order, lods)
    finally:
        ctx.manifest = plain
    camera = map_lods.make_camera(scene, context, map_lods.instancer_objects(scene))
    if camera is not None:
        map_lods.sync_camera(scene)
        ctx.report.note("the scene had no camera, so %s was added: the foliage's levels of detail follow it" % camera.name)
    points = []
    for collection in ctx.foliage_collections:
        points.extend(o for o in collection.objects if o.type == "MESH" and o.get(map_foliage.TAG)
                      and not map_shadow_proxy.is_proxy(o))
    names = {o.name for o in points}
    kept = points + [o for o in map_shadow_proxy.proxies(scene) if o.get(map_shadow_proxy.PROXY_TAG) in names]
    for obj in kept:                      # a placed copy is never left out for distance or thinned in a render
        obj[map_foliage.UNCULLED_TAG] = True
    map_foliage.apply_unculled(scene, kept)
    packages = [rows[i].package for i in sorted(foliage)]
    for obj in points:
        obj[FOLIAGE_TAG] = True
        obj[map_objects_scatter.POINT_TAG] = True
        _mark(obj, rows[min(foliage)])
        obj["ww_object_rows"] = packages
    map_grass.apply(scene)
    return points


# ------------------------------------------------------------------- remove

def remove_batch(scene, batch):
    """Remove an import: its collection and objects, the shadow proxies of its point objects, and the meshes and
    materials nothing else uses. Returns (objects removed, meshes removed)."""
    removed = [0, 0]
    objects = list(batch.all_objects)
    names = {o.name for o in objects}
    proxies = [o for o in bpy.data.objects if o.get(map_shadow_proxy.PROXY_TAG) in names]
    looks = {o.get(map_chunks.LOOK_MESHES_TAG) for o in objects} - {None}
    for obj in list(dict.fromkeys(objects + proxies)):
        try:
            data = obj.data if obj.type == "MESH" else None
            bpy.data.objects.remove(obj)
        except (ReferenceError, RuntimeError):
            continue
        removed[0] += 1
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
    for name in looks:
        collection = bpy.data.collections.get(name)
        if collection is not None:
            _drop_collection_objects(collection, removed)
    mesh_name = batch.get(MESHES_TAG, "")
    for collection in [c for c in bpy.data.collections
                       if c.get(map_shadow_proxy.SOURCE_TAG) is not None
                       and c.get(map_shadow_proxy.SOURCE_TAG) in looks | {mesh_name}]:
        _drop_collection_objects(collection, removed)
    mesh_collection = bpy.data.collections.get(batch.get(MESHES_TAG, ""))
    if mesh_collection is not None:
        for part in list(mesh_collection.objects):
            mesh_collection.objects.unlink(part)
            if not part.users_collection:
                data = part.data
                bpy.data.objects.remove(part)
                if data is not None and data.users == 0:
                    bpy.data.meshes.remove(data)
                    removed[1] += 1
        bpy.data.collections.remove(mesh_collection)
    for child in list(batch.children_recursive):
        bpy.data.collections.remove(child)
    bpy.data.collections.remove(batch)
    map_scene_materials.drop_unused()
    return tuple(removed)


def _drop_collection_objects(collection, removed):
    for part in list(collection.objects):
        data = part.data if part.type == "MESH" else None
        bpy.data.objects.remove(part)
        if data is not None and data.users == 0:
            bpy.data.meshes.remove(data)
            removed[1] += 1
    bpy.data.collections.remove(collection)
