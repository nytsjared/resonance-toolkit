"""Placements as points: one vertex-only object per set of data layers, instanced by `GN_MapInstancer`.

Each point carries its rotation (a quaternion in Blender's axes), its scale and the position of its mesh in the
chunk's mesh collection, and the placement's custom primitive values 3, 11 and 12 as `cpd_3`, `cpd_11` and `cpd_12`
(scene masters read them: the stone's tiling factor, the bush's colour slice and glow band; each written only where a
placement has one other than 0, since a missing attribute reads 0), and
`bounds_center_z`, the height of the middle of the placed mesh's box in centimetres, where a mesh's material reads
it. The point objects stay at the world origin with no rotation or scale: the instancer measures its distance cull
in world space.
"""

from pathlib import Path

import bpy
import mathutils

from ..core import json_read, modifiers
from . import (map_chunks, map_environment, map_foliage, map_glow, map_grass, map_grass_wind, map_lods, map_materials,
               map_meshes)
from . import map_scene_materials, map_space

MODIFIER = "Map Instancer"                  # shown in the viewport only
RENDER_MODIFIER = "Map Instancer Render"    # used in renders only, with the render settings
SEE_THROUGH_LABEL = "Light Volumes"     # the hidden collection of see-through placements
FOLIAGE_LABEL = "Foliage"
NO_VALUE = -1.0                         # `instance_value` where the list carries none
PLACEMENT_VALUE = "cpd_3"               # the placement's custom primitive value 3, on the points
PLACEMENT_VALUES = ((PLACEMENT_VALUE, 3), ("cpd_11", 11), ("cpd_12", 12))  # (point attribute, value index)
SPHERE_VALUES = (4, 5, 6, 7)            # custom primitive values: centre offset (cm, the instance's own axes) and radius (cm)
COLOUR_VALUES = (("cpd_0_2", (0, 1, 2)), ("cpd_8_10", (8, 9, 10)))   # (point attribute, the three value indices): two linear colours
SPHERE_CENTRE = "ww_dither_centre"      # on the points: the dither sphere's centre, Blender metres
SPHERE_RADIUS = "ww_dither_radius"      # on the points: its radius, Blender metres (0: no cut)
BOUNDS_VALUE = "bounds_center_z"        # the height of the middle of the placed mesh's box, cm, on the points
LOOK_SOURCE = "ww_map_look_source"      # on a mesh copy: the name of the mesh object it copies


def original_positions(obj, indices, position):
    """`indices` (the point object's `mesh_index` values) as positions in the chunk's mesh collection, `position`
    being {mesh object name: position}: a point object with a look counts in its own copies."""
    copies = bpy.data.collections.get(obj.get(map_chunks.LOOK_MESHES_TAG, ""))
    if copies is None:
        return list(indices)
    ordered = map_meshes.natural_sorted(copies.objects)
    return [position[ordered[i][LOOK_SOURCE]] for i in indices]


GAMEPLAY_LAYER = "Gameplay"      # a layer of its own for a level's Gameplay sublevel: off until the user turns it on
GAMEPLAY_LABEL = "Gameplay Objects"
GAMEPLAY_PREFIX = "Gameplay_"   # the game names its Gameplay sublevels this way


def from_gameplay_level(entry):
    """True for an entry of a Gameplay sublevel: stand-in figures and props the game moves, swaps or removes as a
    quest goes, so the game does not show them as placed."""
    level = str(entry.get("id") or entry.get("actor") or "").split(":", 1)[0]
    return level.startswith(GAMEPLAY_PREFIX)


def layer_key(entry):
    """The set of data layers an entry needs, as a sorted tuple (empty: always shown). An entry of a Gameplay
    sublevel also needs the Gameplay layer, which no state turns on."""
    layers = set(entry.get("data_layers") or ())
    if from_gameplay_level(entry):
        layers.add(GAMEPLAY_LAYER)
    return tuple(sorted(layers))


UNCULLED_TAG = "ww_map_unculled"  # on a point object of meshes too large for the distance cull
UNCULLED = -1.0                 # a look's cull value for a mesh larger than the distance cull: never left out for distance
HUGE_RADIUS = 400.0             # metres: a mesh whose bounding radius is this large or more (the sea) is not culled by distance


def look_of(entry, foliage, grass=False):
    """(casts a shadow, drawn to the camera, foliage cull distance in metres or 0, grass) for one entry, as the game
    stores them: a shadow-only entry (not drawn in the main pass) still casts; the cull distance is a foliage list's
    own. Grass lists get point objects of their own, so the grass shadow setting reaches only them."""
    cast = entry.get("cast_shadow") is not False
    camera = entry.get("render_in_main_pass") is not False
    cull = float(entry.get("cull_end_cm") or 0.0) * 0.01 if foliage else 0.0
    return cast, camera, cull, bool(grass)


def _unculled(look):
    """`look` with its cull marked as never by distance."""
    return look[0], look[1], UNCULLED, look[3]


def look_label(look):
    cast, camera, cull, grass = look
    parts = ["Grass"] if grass else []
    if not cast:
        parts.append("No Shadow")
    if not camera:
        parts.append("Shadow Only")
    if cull == UNCULLED:
        parts.append("Unculled")
    elif cull:
        parts.append("%.0f m" % cull)
    return (" " + " ".join(parts)) if parts else ""


def apply_look(obj, look):
    """The object's foliage cull distance from the game's list. Its shadow and camera flags go on the meshes it
    instances (`look_meshes`): on the point object they never reach the instances. Grass is marked, with the game's
    shadow flag, for the grass shadow setting."""
    cull = look[2]
    if cull == UNCULLED:
        obj[UNCULLED_TAG] = True
    elif cull:
        obj[map_foliage.GAME_CULL] = cull
    if look[3]:
        obj[map_grass.GRASS_TAG] = True
        obj[map_grass.GAME_CAST] = look[0]


def look_meshes(meshes_collection, points, look, name):
    """(mesh collection, points) for placements with a look. The default look instances the chunk's meshes as they
    are. A placement that casts no shadow, or is drawn to shadows only, instances copies of just the meshes it uses
    (with their lighter levels), which share the mesh data and carry the shadow and camera flags; the points'
    `mesh_index` is renumbered to the copies' order. Grass always gets copies: the grass shadow setting changes them."""
    cast, camera, _cull, grass = look
    if cast and camera and not grass:
        return meshes_collection, points
    objects = map_meshes.natural_sorted(meshes_collection.objects)
    used = set()
    for point in points:
        levels = max(int(point[5][0]), 1) if len(point) > 5 else 1
        used.update(range(point[0], point[0] + levels))
    kept = sorted(n for n in used if n < len(objects))
    position = {old: new for new, old in enumerate(kept)}
    collection = bpy.data.collections.new(name)
    width = len(str(len(kept)))
    for new, old in enumerate(kept):
        copy = objects[old].copy()
        copy.name = "%s %0*d" % (collection.name, width, new)
        copy.visible_shadow = cast
        copy.visible_camera = camera
        copy[LOOK_SOURCE] = objects[old].name
        collection.objects.link(copy)
    return collection, [(position.get(p[0], 0),) + tuple(p[1:]) for p in points]


def reads_attribute(material, name):
    """Whether a material reads the instancer attribute `name` (on its own nodes)."""
    tree = getattr(material, "node_tree", None)
    return tree is not None and any(n.type == "ATTRIBUTE" and n.attribute_type == "INSTANCER" and n.attribute_name
                                    == name for n in tree.nodes)


def mesh_box_centre(ctx, mesh_index, cache):
    """The centre of a mesh's box as the game keeps it (`ExtendedBounds`, with any extension the asset sets), in
    Blender's mesh axes and metres, or None when the mesh's file does not give it."""
    if mesh_index not in cache:
        meshes = ctx.manifest.block("meshes")
        package = meshes[mesh_index].get("package") if 0 <= mesh_index < len(meshes) else None
        found = None
        data = json_read.load(Path(ctx.export_root) / (package + ".json")) if package else None
        for item in data if isinstance(data, list) else ([data] if isinstance(data, dict) else ()):
            bounds = (item.get("Properties") or {}).get("ExtendedBounds") if isinstance(item, dict) else None
            if isinstance(bounds, dict):
                origin = bounds.get("Origin") or {}
                found = mathutils.Vector(map_space.location((origin.get("X", 0.0), origin.get("Y", 0.0),
                                                             origin.get("Z", 0.0))))
                break
        cache[mesh_index] = found
    return cache[mesh_index]


def bounds_centres(ctx, meshes_collection, points):
    """Per point: the height of the middle of its placed mesh's box in Blender's axes, in centimetres (0 where none
    is needed), or None for every point when no mesh of `points` has a material that reads it. The game's own box
    where the export gives one (fast geometry), else the mesh's box placed with the point, else the box of the
    imported mesh."""
    ordered = map_meshes.natural_sorted(meshes_collection.objects)
    boxes = {}
    for index in {p[0] for p in points}:
        obj = ordered[index] if 0 <= index < len(ordered) else None
        if obj is not None and obj.type == "MESH" and any(reads_attribute(m, BOUNDS_VALUE)
                                                          for m in (s.material for s in obj.material_slots)):
            corners = [obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box]
            boxes[index] = sum(corners, mathutils.Vector()) / 8.0
    if not boxes:
        return None
    centres, cache = [], {}
    for point in points:
        if point[0] not in boxes:
            centres.append(0.0)
            continue
        given, mesh_index = point[7] if len(point) > 7 else (None, -1)
        if given is not None:
            centres.append(given)
            continue
        local = mesh_box_centre(ctx, mesh_index, cache)
        local = boxes[point[0]] if local is None else local
        scale = point[3]
        offset = mathutils.Quaternion(point[2]) @ mathutils.Vector((local.x * scale[0], local.y * scale[1],
                                                                    local.z * scale[2]))
        centres.append((point[1][2] + offset.z) / map_space.SCALE)
    return centres


def place_points(ctx, name, points, collection, foliage, look):
    """One point object for `points` in `collection`, with its look and both instancers."""
    meshes_collection, points = look_meshes(ctx.meshes_collection, points, look, name + " Meshes")
    obj = point_object(name, points, collection, values=foliage)
    map_glow.write(obj.data, points)
    centres = None if foliage else bounds_centres(ctx, meshes_collection, points)
    if centres is not None:
        obj.data.attributes.new(BOUNDS_VALUE, "FLOAT", "POINT").data.foreach_set("value", centres)
    if meshes_collection is not ctx.meshes_collection:
        obj[map_chunks.LOOK_MESHES_TAG] = meshes_collection.name
    apply_look(obj, look)
    add_instancer(obj, ctx.instancer, meshes_collection, ctx.scene.camera)
    return obj


def entry_ids(key, entry):
    """The ids one entry places: its own id, one per instance of a plain instance list (`<list id>#<n>`), or one
    for a whole foliage list (`<list id>#*`): a chunk's foliage runs to hundreds of thousands of instances, and a
    neighbouring chunk exports a shared list whole, so the list is the unit."""
    if key == "instances":
        if map_meshes.is_foliage(entry):
            return ["%s#*" % entry.get("id")]
        numbers = entry.get("area_index") or range(len(entry.get("transforms") or ()))   # a list cut by the area
        return ["%s#%d" % (entry.get("id"), n) for n in numbers]
    return [str(entry.get("id"))]


def collect(manifest, order, export_root, counts=None, known=frozenset(), placed_ids=None, skip=frozenset(),
            lods=None, apart=frozenset(), far=False, colours=None, material_copies=None, wind_rows=None,
            glow_rows=None):
    """{(layer set, see-through, foliage, look, wind, glow): [(position, location, rotation, scale, value, lod, cpd,
    (box z, mesh)), ...]} for every placement this import makes (`value` is the list's per-instance value, -1 where there is none; `lod` is the mesh's
    `map_lods.mesh_lods` from `lods` {manifest index: ...}, `map_lods.NONE` where it is not given; `cpd` the custom
    primitive values of `PLACEMENT_VALUES` (3, 11, 12), 0 where there is none; `box z` the height of the game's own box of the placement in centimetres
    from the scene's origin where the export gives one, else None, and `mesh` the manifest's mesh index).

    Placements whose id is in `known` (already in the scene from another chunk) are skipped; the ids placed are added
    to `placed_ids`. `counts` (a dict) gets "missing" (the mesh is not imported), "known" (already in the scene),
    "see_through" (every material see-through), "partly_see_through" and "foliage" (foliage instances placed).
    Placements whose id is in `apart` are left to a step that places them as objects of their own. With `far`, the
    far ring's placements are collected instead. `colours` {placement id: mesh index}: placements instanced from a
    mesh copy that carries their own vertex colours (`map_vertex_colors`). `material_copies` {(mesh index, slot
    packages): copy index}: placements that give their mesh other materials (`map_scene_materials`). `wind_rows`
    {master package: row}: grass lists whose material's row has a wind stage get point objects of their own per
    material instance (`wind` = that instance's package, "" for every other placement; `map_grass_wind`).
    `glow_rows` {master package: row}: placements whose first slot's master has `map.point_attributes` are not
    see-through: they go to a visible group of their own (`glow` = the row's `shown_label`, "" for every other
    placement) and their points carry the row's attribute values at index 7 (`map_glow`).
    """
    counts = counts if counts is not None else {}
    for name in ("missing", "known", "see_through", "partly_see_through", "foliage", "doubled", "glow"):
        counts.setdefault(name, 0)
    placed_ids = placed_ids if placed_ids is not None else []
    meshes, materials = manifest.block("meshes"), manifest.block("materials")
    cache, master_cache = {}, {}        # the second for the masters alone: `cache` keys packages for other values
    groups = {}
    for key, entry in map_meshes.placements(manifest, far):
        if str(entry.get("id")) in skip:
            counts["doubled"] += 1
            continue
        if str(entry.get("id")) in apart:
            continue
        foliage = key == "instances" and map_meshes.is_foliage(entry)
        items = entry.get("transforms") or () if key == "instances" else (entry.get("world"),)
        ids = entry_ids(key, entry)
        index = (colours or {}).get(str(entry.get("id")), int(entry["mesh"])) if key == "components" else int(
            entry["mesh"])
        if material_copies and entry.get("override_materials") and 0 <= int(entry["mesh"]) < len(meshes):
            packages = tuple(map_scene_materials.picture_packages(entry, meshes[int(entry["mesh"])], materials))
            index = material_copies.get((index, packages), index)
        position = order.get(index)
        if position is None:
            counts["missing"] += len(items)
            continue
        if foliage:
            if ids[0] in known:
                counts["known"] += len(items)
                continue
            values = entry.get("instance_value") or ()
        else:
            values = ()
        primitive = () if foliage else (entry.get("custom_primitive_data") or ())
        cpd = tuple(float(primitive[i]) if len(primitive) > i and primitive[i] is not None else 0.0
                    for i in [i for _name, i in PLACEMENT_VALUES] + list(SPHERE_VALUES)
                    + [i for _name, indices in COLOUR_VALUES for i in indices])
        box = entry.get("world_bounds") if key == "fastgeo" else None        # the game's own box, game cm
        given_z = float(box["Origin"].get("Z", 0.0)) - map_space.origin()[2] if box and "Origin" in box else None
        mesh_entry = meshes[int(entry["mesh"])] if 0 <= int(entry["mesh"]) < len(meshes) else {}
        lod = (lods or {}).get(index, map_lods.NONE)
        clear = map_materials.see_through(entry, mesh_entry, materials, export_root, cache)
        grass = foliage and map_materials.is_grass(entry, mesh_entry, materials, export_root, cache)
        look = look_of(entry, foliage, grass)
        if not foliage and lod[2] >= HUGE_RADIUS:           # the sea: its point is far from where it is seen
            look = _unculled(look)
        wind = map_grass_wind.source_of(entry, mesh_entry, materials, export_root, master_cache, wind_rows) if (
            foliage and wind_rows) else ""
        glow = map_glow.source_of(entry, mesh_entry, materials, export_root, master_cache, glow_rows) if (
            glow_rows and not foliage) else None
        if glow:
            clear = ""
        target = groups.setdefault((layer_key(entry), clear == "all", foliage, look, wind, glow[0] if glow else ""),
                                   [])
        for n, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            if not foliage:
                item_id = ids[n]
                if item_id in known:
                    counts["known"] += 1
                    continue
                placed_ids.append(item_id)
            counts["see_through"] += clear == "all"
            counts["partly_see_through"] += clear == "some"
            counts["foliage"] += foliage
            location, rotation, scale = map_space.transform(item)
            value = float(values[n]) if n < len(values) and values[n] is not None else NO_VALUE
            counts["glow"] += bool(glow)
            if glow:
                map_glow.tally(counts, glow)
            point = (position, location, rotation, scale, value, lod, cpd, (given_z, int(entry["mesh"])))
            target.append(point + (glow[1],) if glow else point)
        if foliage:
            placed_ids.append(ids[0])
    return {key: points for key, points in groups.items() if points}


def sphere_of(point, values):
    """(centre, radius) in Blender metres of a placement's dither sphere from its custom values 4-7: the centre is the
    placement's origin plus the offset (cm, along the placement's own scaled axes), the radius the value times the
    placement's largest scale; (origin, 0) where the values give no radius."""
    location, rotation, scale = point[1], point[2], point[3]
    if len(values) < 4 or not values[3]:
        return tuple(location), 0.0
    from mathutils import Quaternion, Vector
    offset = Vector(map_space.direction(values[:3])) * 0.01
    offset = Vector((offset.x * scale[0], offset.y * scale[1], offset.z * scale[2]))
    centre = Vector(location) + Quaternion(rotation) @ offset
    return tuple(centre), float(values[3]) * 0.01 * max(abs(c) for c in scale)


def point_object(name, points, collection, values=False):
    """A vertex-only object holding `points` with the attributes the instancer reads, and `instance_value` when
    `values` is set. Points that carry a level-of-detail entry also get the sizes the instancer switches levels at,
    and each custom primitive value of `PLACEMENT_VALUES` (`cpd_3`, `cpd_11`, `cpd_12`) that any of them has other
    than 0, the dither sphere, and the two colours `cpd_0_2` and `cpd_8_10` (values 0-2 and 8-10, linear, as the
    game stores them). A point's values are a tuple in that order, or one number for `cpd_3` alone."""
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(points))
    mesh.vertices.foreach_set("co", [c for p in points for c in p[1]])
    attribute = mesh.attributes.new("rotation", "QUATERNION", "POINT")
    attribute.data.foreach_set("value", [c for p in points for c in p[2]])
    attribute = mesh.attributes.new("scale", "FLOAT_VECTOR", "POINT")
    attribute.data.foreach_set("vector", [c for p in points for c in p[3]])
    attribute = mesh.attributes.new("mesh_index", "INT", "POINT")
    attribute.data.foreach_set("value", [p[0] for p in points])
    if values:
        attribute = mesh.attributes.new("instance_value", "FLOAT", "POINT")
        attribute.data.foreach_set("value", [p[4] for p in points])
    if points and len(points[0]) > 5:
        lods = [p[5] for p in points]
        attribute = mesh.attributes.new("lod_count", "INT", "POINT")
        attribute.data.foreach_set("value", [lod[0] for lod in lods])
        attribute = mesh.attributes.new("lod_radius", "FLOAT", "POINT")
        attribute.data.foreach_set("value", [lod[2] * max(abs(c) for c in p[3]) for p, lod in zip(points, lods)])
        for k in range(3):
            attribute = mesh.attributes.new("lod_screen_%d" % (k + 1), "FLOAT", "POINT")
            attribute.data.foreach_set("value", [lod[1][k] for lod in lods])
        attribute = mesh.attributes.new("cull_screen", "FLOAT", "POINT")
        attribute.data.foreach_set("value", [lod[3] for lod in lods])
    if points and len(points[0]) > 6:
        rows = [p[6] if isinstance(p[6], tuple) else (p[6],) for p in points]
        for k, (attribute_name, _index) in enumerate(PLACEMENT_VALUES):
            values = [row[k] if k < len(row) else 0.0 for row in rows]
            if any(values):
                attribute = mesh.attributes.new(attribute_name, "FLOAT", "POINT")
                attribute.data.foreach_set("value", values)
        first = len(PLACEMENT_VALUES) + len(SPHERE_VALUES)
        for k, (attribute_name, _indices) in enumerate(COLOUR_VALUES):
            colours = [tuple(row[first + 3 * k + j] if first + 3 * k + j < len(row) else 0.0 for j in range(3))
                       for row in rows]
            if any(any(c) for c in colours):
                attribute = mesh.attributes.new(attribute_name, "FLOAT_VECTOR", "POINT")
                attribute.data.foreach_set("vector", [c for colour in colours for c in colour])
        spheres = [sphere_of(p, row[len(PLACEMENT_VALUES):]) for p, row in zip(points, rows)]
        if any(radius for _centre, radius in spheres):
            attribute = mesh.attributes.new(SPHERE_CENTRE, "FLOAT_VECTOR", "POINT")
            attribute.data.foreach_set("vector", [c for centre, _radius in spheres for c in centre])
            attribute = mesh.attributes.new(SPHERE_RADIUS, "FLOAT", "POINT")
            attribute.data.foreach_set("value", [radius for _centre, radius in spheres])
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def add_instancer(obj, group, meshes_collection, camera):
    """The instancer twice on `obj`: for the viewport and for renders, each set by the viewport or render settings.
    Returns the viewport one."""
    ids = modifiers.input_identifiers(group)
    made = []
    for name, viewport in ((MODIFIER, True), (RENDER_MODIFIER, False)):
        modifier = obj.modifiers.new(name, "NODES")
        modifier.node_group = group
        modifier.show_viewport = viewport
        modifier.show_render = not viewport
        modifiers.set_input(modifier, ids["Meshes"], meshes_collection)
        if camera is not None:
            modifiers.set_input(modifier, ids["Camera"], camera)
        made.append(modifier)
    return made[0]


def layer_label(key, short_names):
    if not key:
        return "Always"
    return " + ".join(short_names.get(name, name) for name in key)


def build(ctx, order, lods=None):
    """`build_steps` run at once."""
    from ..core import steps
    return steps.run_through(build_steps(ctx, order, lods))


def build_steps(ctx, order, lods=None):
    """One point object per layer set, each in a collection of its own under the chunk's collection. See-through
    placements go to a hidden collection of their own per layer set. Returns the number of placements made. A job
    (`core/steps.py`): yields a progress line before each point object."""
    counts = {}
    with json_read.cache_scope():
        groups = collect(ctx.manifest, order, ctx.export_root, counts, ctx.known_ids, ctx.placed_ids,
                         map_environment.doubled_sea(ctx.manifest) | getattr(ctx, "far_sea", frozenset()), lods,
                         getattr(ctx, "apart_ids", frozenset()),
                         colours=getattr(ctx, "colour_meshes", None),
                         material_copies=getattr(ctx, "material_meshes", None),
                         wind_rows=map_grass_wind.rows_of(ctx), glow_rows=map_glow.rows_of(ctx))
    if counts["doubled"]:
        ctx.report.note("%d sea patch(es) are left out: placed again behind a region's layer (its own copy stays), or "
                        "beyond what the area reaches" % counts["doubled"])
    if counts["known"]:
        ctx.report.note("%d placement(s) are already in the scene from another chunk and were not placed again"
                        % counts["known"])
    if counts["missing"]:
        ctx.report.warn("map", "%d placement(s) are left out because their mesh could not be imported"
                        % counts["missing"])
    short_names = {GAMEPLAY_LAYER: GAMEPLAY_LABEL}
    layers = (ctx.manifest.data.get("data_layers") or {}).get("layers") or ()
    for layer in layers:
        if isinstance(layer, dict) and layer.get("name"):
            short_names[layer["name"]] = layer.get("short") or layer["name"]
    placed = 0
    foliage_objects, static_objects, instancers = [], [], []
    collections = {}
    winds = []
    glow_labels = {}
    for number, (key, clear, foliage, look, wind, glow) in enumerate(sorted(groups)):
        yield "placing the meshes (%d/%d)" % (number + 1, len(groups)), None
        label = layer_label(key, short_names)
        if glow:
            label = glow if not key else "%s %s" % (glow, label)
        if foliage:
            label = FOLIAGE_LABEL if not key else "%s %s" % (FOLIAGE_LABEL, label)
        if clear:
            label = SEE_THROUGH_LABEL if not key else "%s %s" % (SEE_THROUGH_LABEL, label)
            if foliage:
                label += " " + FOLIAGE_LABEL
        collection = collections.get((key, clear, foliage, glow))
        if collection is None:
            collection = collections[(key, clear, foliage, glow)] = bpy.data.collections.new("%s %s" % (ctx.place, label))
            ctx.collection.children.link(collection)
            collection["ww_map_layers"] = list(key)
            if clear:
                collection.hide_viewport = True
                collection.hide_render = True
                ctx.see_through_collections.append(collection)
            if foliage:
                ctx.foliage_collections.append(collection)
            elif glow:
                ctx.glow_collections.append(collection)
            elif not clear:
                ctx.layer_collections[key] = collection
        points = groups[(key, clear, foliage, look, wind, glow)]
        glow_labels[glow] = glow_labels.get(glow, 0) + len(points) if glow else 0
        wind_label = " " + wind.rsplit("/", 1)[-1] if wind else ""
        obj = place_points(ctx, "%s Placements %s%s%s" % (ctx.place, label, look_label(look), wind_label), points,
                           collection, foliage, look)
        if wind:
            winds.append((obj, wind))
        map_lods.follow_camera(obj, ctx.scene)
        instancers.append(obj)
        if foliage:
            obj[map_foliage.TAG] = True
            foliage_objects.append(obj)
        elif obj.get(UNCULLED_TAG):
            map_foliage.apply_unculled(ctx.scene, [obj])
        else:
            obj[map_foliage.STATIC_TAG] = True
            static_objects.append(obj)
        placed += len(points)
    if foliage_objects:
        map_foliage.apply(ctx.scene, objects=foliage_objects)
        map_grass.apply(ctx.scene)
    if winds:
        map_grass_wind.build(ctx, winds)
    if static_objects:
        map_foliage.apply_static(ctx.scene, objects=static_objects)
    map_lods.apply(ctx.scene, objects=instancers)
    if counts["see_through"]:
        ctx.report.note("%d see-through placement(s) (light volumes, glows, fog shapes) are in the hidden collection "
                        "'%s %s': their materials are not built yet, and the grey stand-in would draw them solid"
                        % (counts["see_through"], ctx.place, SEE_THROUGH_LABEL))
    own_lines = map_glow.report_lines(counts, ctx.place, getattr(ctx, "material_counts", {}).get("picture_copies", 0))
    for label, shown in sorted(glow_labels.items()):
        if label in own_lines:
            ctx.report.note(own_lines[label])
        elif label:
            ctx.report.note("%d light glow(s) are shown in '%s %s': one shared material, the colour, size and fade "
                            "in point attributes of the placements" % (shown, ctx.place, label))
    if counts["partly_see_through"]:
        ctx.report.note("%d placement(s) have some see-through slots; they are shown, with the grey stand-in on every "
                        "slot" % counts["partly_see_through"])
    ctx.counts_see_through = counts["see_through"]
    ctx.counts_foliage = counts["foliage"]
    return placed
