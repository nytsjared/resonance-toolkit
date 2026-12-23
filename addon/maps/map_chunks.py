"""The map chunks in a scene: which ones are there, the ids each placed, and removing one.

Every imported chunk keeps the ids of what it placed (components, FastGeo entries, instances, lights) in a text
datablock, one per line. A neighbouring chunk skips ids already placed, so the shared edge is not doubled; removing a
chunk removes only what is its own, and the meshes no other chunk uses.
"""

import bpy

ROOT_TAG = "ww_map"                 # on a chunk's collection and its mesh collection: the manifest path
MESHES_TAG = "ww_map_meshes"        # on a chunk's collection: the name of its mesh collection
IDS_PREFIX = "WW_Map_Ids_"
FAR_IDS_PREFIX = "WW_Map_FarIds_"   # the ids a chunk's far ring placed
FAR_MESHES_TAG = "ww_map_far_meshes"    # on a chunk's collection: the name of its far ring's mesh collection
AREA_IDS_PREFIX = "WW_Map_AreaIds_"     # the ids a chunk's render area placed
AREA_MESHES_TAG = "ww_map_area_meshes"  # on a chunk's collection: the name of its render area's mesh collection
MESH_TAGS = (MESHES_TAG, FAR_MESHES_TAG, AREA_MESHES_TAG)
REPORT_PREFIX = "WW_Map_Report_"
LOOK_MESHES_TAG = "ww_map_look_meshes"  # on a point object: its collection of mesh copies that carry its look


def remove_objects(objects, data_types=(bpy.types.Mesh,)):
    """Remove `objects`, then their data of `data_types` nothing else uses. Done in two batches: removing objects one
    by one makes Blender look through every material's nodes for each of them, which is slow in a large scene.
    Returns the number of objects removed."""
    objects = list(dict.fromkeys(o for o in objects if o is not None))
    data = list(dict.fromkeys(o.data for o in objects if isinstance(o.data, data_types)))
    if objects:
        bpy.data.batch_remove(objects)
    unused = [d for d in data if d.users == 0]
    if unused:
        bpy.data.batch_remove(unused)
    return len(objects)


def remove_look_meshes(objects):
    """Remove the mesh copies the point objects among `objects` instance for their look (the meshes stay)."""
    names = [obj.get(LOOK_MESHES_TAG, "") for obj in list(objects)]    # read first: removing changes the iterated list
    for name in names:
        collection = bpy.data.collections.get(name) if name else None
        if collection is None:
            continue
        remove_objects(collection.objects, ())
        bpy.data.collections.remove(collection)


def chunks(scene):
    """The chunk collections linked to the scene, by name."""
    return sorted((c for c in scene.collection.children_recursive if ROOT_TAG in c and MESHES_TAG in c),
                  key=lambda c: c.name)


def ids_text_name(collection):
    return IDS_PREFIX + collection.name


def known_ids(scene):
    """Every id the scene's chunks have placed."""
    found = set()
    for collection in chunks(scene):
        for name in (ids_text_name(collection), FAR_IDS_PREFIX + collection.name, AREA_IDS_PREFIX + collection.name):
            text = bpy.data.texts.get(name)
            if text is not None:
                found.update(line for line in text.as_string().splitlines() if line)
    return found


def ids_of(collection, far=False):
    """The ids one chunk placed, its render area's included (with `far`, its far ring's too)."""
    found = set()
    for name in (ids_text_name(collection), AREA_IDS_PREFIX + collection.name) + (
            (FAR_IDS_PREFIX + collection.name,) if far else ()):
        text = bpy.data.texts.get(name)
        if text is not None:
            found.update(line for line in text.as_string().splitlines() if line)
    return found


def save_far_ids(collection, ids):
    name = FAR_IDS_PREFIX + collection.name
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    text.from_string("\n".join(sorted(set(ids))))
    return text


def save_area_ids(collection, ids):
    name = AREA_IDS_PREFIX + collection.name
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    text.from_string("\n".join(sorted(set(ids))))
    return text


def save_ids(collection, ids):
    name = ids_text_name(collection)
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    # One id per line, set in one call: a text block handles many short lines far faster than one long line.
    text.from_string("\n".join(sorted(set(ids))))
    return text


def _remove_collection_tree(collection):
    for child in list(collection.children):
        _remove_collection_tree(child)
    remove_objects(collection.objects, (bpy.types.Mesh, bpy.types.Light))
    bpy.data.collections.remove(collection)


def remove(scene, collection):
    """Remove one chunk: its collections, placements and lights, its id list and report, and the meshes no other
    chunk uses. Returns the number of meshes removed."""
    others = set()
    for other in chunks(scene):
        if other is collection:
            continue
        for tag in MESH_TAGS:
            other_meshes = bpy.data.collections.get(other.get(tag, ""))
            if other_meshes is not None:
                others.update(o.name for o in other_meshes.objects)
    from . import map_occluder              # imports this module; here to avoid a loop
    map_occluder.remove(collection)
    remove_look_meshes(collection.all_objects)
    removed = 0
    for tag in MESH_TAGS:
        meshes_collection = bpy.data.collections.get(collection.get(tag, ""))
        if meshes_collection is None:
            continue
        going = []
        for obj in list(meshes_collection.objects):
            if obj.name in others or obj.name not in bpy.data.objects:
                continue
            if any(c is not meshes_collection for c in obj.users_collection):
                meshes_collection.objects.unlink(obj)     # the other mesh collection of this chunk keeps it
                continue
            going.append(obj)
        removed += remove_objects(going)
        from . import map_shadow_proxy          # imports this module's users; here to avoid a loop
        map_shadow_proxy.drop_for(meshes_collection.name)     # its shadow proxies go with it
        bpy.data.collections.remove(meshes_collection)
    bed = bpy.data.collections.get(collection.get("ww_map_water_bed", ""))
    if bed is not None:                     # the water's ground collection: links only (its basin copies are its own)
        from . import map_water
        map_water.remove_basins(bed)
        bpy.data.collections.remove(bed)
    for prefix in (IDS_PREFIX, FAR_IDS_PREFIX, AREA_IDS_PREFIX, REPORT_PREFIX):
        text = bpy.data.texts.get(prefix + collection.name)
        if text is not None:
            bpy.data.texts.remove(text)
    _remove_collection_tree(collection)
    if not chunks(scene):
        from . import map_water_offset
        map_water_offset.clear(scene)
    from . import map_scene_materials           # imports this module's users; here to avoid a loop
    map_scene_materials.drop_unused()
    return removed
