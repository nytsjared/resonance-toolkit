"""The map's stand-in occluder and the view-layer modes.

Every view layer that draws the whole map multiplies the render time, so the map is drawn in one layer only. The other
layers still need the map to hide what is behind it (a character's face behind a wall), so each chunk gets a cheap
stand-in: its larger placements at their lowest level of detail, plus its landscape, joined into one mesh without
materials. A view layer has one of three modes (`ww_map_mode` on the view layer):

    visible   the whole map is drawn; the stand-in is excluded
    occluder  the map's collections are excluded and the stand-in is held out: nothing of the map is drawn, but it
              still hides what is behind it
    hidden    the map is excluded and so is the stand-in

A layer with no mode set is Visible when the scene has no layer named "Complete", and otherwise Visible if it is that
layer and an occluder if it is any other. The map's lights are never excluded: a character is lit the same in every
layer.
"""

import threading
import time

import bpy
import numpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Quaternion, Vector


from . import map_chunks, map_meshes, map_states

MODE = "ww_map_mode"
VISIBLE, OCCLUDER, HIDDEN = "visible", "occluder", "hidden"
MODES = ((VISIBLE, "Visible", "The whole map is drawn in this layer"),
         (OCCLUDER, "Occluder", "The map is not drawn but hides what is behind it"),
         (HIDDEN, "Hidden", "The map is not in this layer at all"))
MAIN_LAYER = "Complete"
USE = "ww_map_occluder"                 # the scene switch: build the stand-in at import
SIZE = "ww_map_occluder_size"           # the scene setting: smallest largest-extent (m) a placement needs to be in it
DEFAULT_SIZE = 11.25
TAG = "ww_map_occluder"                 # on a chunk's collection: the name of its stand-in's collection
COUNTS = "ww_map_occluder_counts"       # on that collection: what it holds


# ------------------------------------------------------------------- the stand-in

def _triangles(mesh):
    """(vertices as an n x 3 array, triangle corner indices as an m x 3 array) of a mesh, in its own space."""
    mesh.calc_loop_triangles()
    vertices = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float32)
    mesh.vertices.foreach_get("co", vertices)
    corners = numpy.empty(len(mesh.loop_triangles) * 3, dtype=numpy.int32)
    mesh.loop_triangles.foreach_get("vertices", corners)
    return vertices.reshape(-1, 3), corners.reshape(-1, 3)


def _apply(matrix, vertices):
    m = numpy.array(matrix, dtype=numpy.float64)
    return vertices @ m[:3, :3].T + m[:3, 3]


def _point_values(obj):
    """(locations n x 3, rotations n x 4 as w x y z, scales n x 3, mesh positions, level counts) of a point object."""
    mesh = obj.data
    n = len(mesh.vertices)
    location = numpy.empty(n * 3, dtype=numpy.float32)
    mesh.vertices.foreach_get("co", location)
    rotation = numpy.empty(n * 4, dtype=numpy.float32)
    mesh.attributes["rotation"].data.foreach_get("value", rotation)
    scale = numpy.empty(n * 3, dtype=numpy.float32)
    mesh.attributes["scale"].data.foreach_get("vector", scale)
    position = numpy.empty(n, dtype=numpy.int32)
    mesh.attributes["mesh_index"].data.foreach_get("value", position)
    levels = numpy.ones(n, dtype=numpy.int32)
    if "lod_count" in mesh.attributes:
        mesh.attributes["lod_count"].data.foreach_get("value", levels)
    return location.reshape(-1, 3), rotation.reshape(-1, 4), scale.reshape(-1, 3), position, numpy.maximum(levels, 1)


def _mesh_objects(ctx, obj):
    """The mesh objects a point object instances, in the order its `mesh_index` counts."""
    name = obj.get(map_chunks.LOOK_MESHES_TAG)
    collection = bpy.data.collections.get(name) if name else ctx.meshes_collection
    return map_meshes.natural_sorted(collection.objects)


def placement_matrices(ctx, size_m, first_level=False, keys=None):
    """[(lowest level mesh object, 4 x 4 matrix)] for every placement of this import whose largest extent is at least
    `size_m`, from the chunk's static (not foliage, not see-through) point objects.

    With `first_level`, the finest imported level is taken instead of the lowest, and each item also says whether the
    matrix mirrors (a third item, True for a negative determinant). With `keys`, only the layer sets in `keys` are
    walked."""
    found = []
    for key, collection in ctx.layer_collections.items():
        if keys is not None and key not in keys:
            continue
        for obj in collection.objects:
            if obj.type != "MESH" or "rotation" not in obj.data.attributes:
                continue
            objects = _mesh_objects(ctx, obj)
            locations, rotations, scales, positions, levels = _point_values(obj)
            extents = {}
            for i in range(len(locations)):
                at = int(positions[i]) if first_level else min(int(positions[i]) + int(levels[i]) - 1,
                                                                len(objects) - 1)
                if at >= len(objects):
                    continue
                if at < 0:
                    continue
                low = objects[at]
                if low.type != "MESH":
                    continue
                extent = extents.get(at)
                if extent is None:
                    extent = extents[at] = max(low.dimensions)
                if extent * float(numpy.abs(scales[i]).max()) < size_m:
                    continue
                matrix = Matrix.LocRotScale(Vector(locations[i]), Quaternion(rotations[i]), Vector(scales[i]))
                world = matrix @ low.matrix_world
                found.append((low, world, world.determinant() < 0.0) if first_level else (low, world))
    return found


def build(ctx, size_m=None):
    """Make the chunk's stand-in: one mesh object, in a collection of its own linked to the scene (not under the chunk,
    so the chunk can be excluded without it). Returns {"placements", "polygons", "seconds"} or None without anything to
    make it from."""
    began = time.perf_counter()
    size = float(size_m if size_m is not None else getattr(ctx.scene, SIZE, DEFAULT_SIZE))
    parts = []
    cache = {}
    chosen = placement_matrices(ctx, size)
    for low, matrix in chosen:
        data = cache.get(low.data.name)
        if data is None:
            data = cache[low.data.name] = _triangles(low.data)
        parts.append((_apply(matrix, data[0]), data[1]))
    for obj in ctx.collection.all_objects:
        if obj.type == "MESH" and obj.name.startswith(ctx.place + " Landscape"):
            vertices, corners = _triangles(obj.data)
            parts.append((_apply(obj.matrix_world, vertices), corners))
    if not parts:
        return None
    offset = numpy.cumsum([0] + [len(p[0]) for p in parts[:-1]])
    vertices = numpy.concatenate([p[0] for p in parts]).astype(numpy.float32)
    corners = numpy.concatenate([p[1] + o for p, o in zip(parts, offset)]).astype(numpy.int32)
    name = "%s Occluder" % ctx.collection.name
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", vertices.ravel())
    count = len(corners)
    mesh.loops.add(count * 3)
    mesh.loops.foreach_set("vertex_index", corners.ravel())
    mesh.polygons.add(count)
    mesh.polygons.foreach_set("loop_start", numpy.arange(count, dtype=numpy.int32) * 3)
    mesh.polygons.foreach_set("loop_total", numpy.full(count, 3, dtype=numpy.int32))
    mesh.update(calc_edges=True)
    obj = bpy.data.objects.new(name, mesh)
    obj.visible_shadow = False
    collection = bpy.data.collections.new(name)
    collection.objects.link(obj)
    ctx.scene.collection.children.link(collection)
    ctx.collection[TAG] = collection.name
    counts = {"placements": len(chosen), "polygons": count, "seconds": round(time.perf_counter() - began, 2)}
    collection[COUNTS] = "%d placements, %d triangles, %.1f s" % (counts["placements"], count, counts["seconds"])
    return counts


def remove(chunk):
    """Remove a chunk's stand-in (its collection, object and mesh)."""
    collection = bpy.data.collections.get(chunk.get(TAG, ""))
    if collection is None:
        return
    map_chunks.remove_objects(list(collection.objects))
    bpy.data.collections.remove(collection)


# ------------------------------------------------------------------- the modes

def mode_of(scene, view_layer):
    """A view layer's mode: its own setting, else the default for its name."""
    own = view_layer.get(MODE)
    if own in (VISIBLE, OCCLUDER, HIDDEN):
        return own
    if any(layer.name == MAIN_LAYER for layer in scene.view_layers):
        return VISIBLE if view_layer.name == MAIN_LAYER else OCCLUDER
    return VISIBLE


def _layer_collections(root):
    for child in root.children:
        yield child
        yield from _layer_collections(child)


def _find(root, collection):
    for lc in _layer_collections(root):
        if lc.collection is collection:
            return lc
    return None


def _only_lights(collection):
    objects = list(collection.all_objects)
    return bool(objects) and all(o.type == "LIGHT" for o in objects)


def _set(layer_collection, exclude, holdout=None):
    if layer_collection.exclude != exclude:
        layer_collection.exclude = exclude
    if holdout is not None and layer_collection.holdout != holdout:
        layer_collection.holdout = holdout


def apply_chunk(view_layer, mode, chunk):
    """Set one chunk's collections in one view layer for `mode`."""
    root = view_layer.layer_collection
    top = _find(root, chunk)
    if top is None:
        return
    _set(top, False)
    for lc in _layer_collections(top):
        if mode == VISIBLE:
            if map_states.LAYERS_TAG not in lc.collection:      # the data-layer collections follow the state (below)
                _set(lc, False)
        else:
            _set(lc, not _only_lights(lc.collection))
    stand_in = bpy.data.collections.get(chunk.get(TAG, ""))
    if stand_in is not None:
        proxy = _find(root, stand_in)
        if proxy is not None:
            _set(proxy, mode != OCCLUDER, holdout=mode == OCCLUDER)


def apply_modes(scene, chunk=None):
    """Apply every view layer's mode to `chunk` (every chunk of the scene without it)."""
    for view_layer in scene.view_layers:
        mode = mode_of(scene, view_layer)
        for one in ([chunk] if chunk is not None else map_chunks.chunks(scene)):
            apply_chunk(view_layer, mode, one)
    map_states.apply(scene)


def set_mode(scene, view_layer, mode):
    view_layer[MODE] = mode
    apply_modes(scene)


def copy_properties(scene):
    """Give every view layer the `ww_*` properties the first one has and it lacks (the landscape grid, the colour map
    window, the scene colours and so on), and a mode where it has none. Nothing is overwritten. Returns the number of
    properties copied."""
    layers = list(scene.view_layers)
    if len(layers) < 2:
        return 0
    first, copied = layers[0], 0
    for layer in layers[1:]:
        for key in list(first.keys()):
            if key.startswith("ww_") and key not in layer:
                layer[key] = first[key]
                copied += 1
        if MODE not in layer:
            layer[MODE] = mode_of(scene, layer)
    return copied


def on_main_thread():
    """True on Blender's main thread. A render started from the window runs its handlers on a render thread, where
    switching collections on or off makes Blender rebuild the scene while the window may be rebuilding it too (a
    crash); there the layers are left as the main thread set them."""
    return threading.current_thread() is threading.main_thread()


def layer_signature(scene):
    """The scene's view layers by name, with the modes set on them: what decides the collections' state."""
    return tuple((layer.name, layer.get(MODE)) for layer in scene.view_layers)


_seen = {}                               # scene name -> layer signature the collections were last set for


def refresh(scene):
    """Copy the map's properties to every layer and set every chunk's collections for each layer's mode, on the main
    thread only. Returns whether it ran."""
    if not on_main_thread() or not map_chunks.chunks(scene):
        return False
    copy_properties(scene)
    apply_modes(scene)
    _seen[scene.name] = layer_signature(scene)
    return True


@persistent
def _render_init(*_args):
    """A render never sees a layer without the map's properties or with its collections in the wrong state. On a
    render thread nothing is changed: the main thread keeps the layers set (`_layers_changed`)."""
    try:
        refresh(bpy.context.scene)
    except Exception as failure:         # a render must not fail on this
        _first_failure(failure)


@persistent
def _layers_changed(scene, *_args):
    """After a scene update on the main thread: when a view layer was added, renamed or given another mode, set the
    map's collections again, so the next render already finds them right."""
    try:
        if on_main_thread() and _seen.get(scene.name) != layer_signature(scene):
            refresh(scene)
    except Exception as failure:
        _first_failure(failure)


_failed = []        # the first error a handler swallowed this session


def _first_failure(failure):
    """Print the first error the handlers swallow, once a session: a handler must not fail, but must not hide it."""
    if not _failed:
        _failed.append(failure)
        print("Map occluder: setting the map's collections for the view layers failed (%s: %s); the occluder "
              "collections may be wrong until the next import." % (type(failure).__name__, failure))


@persistent
def _file_loaded(*_args):
    _seen.clear()


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Occluder Stand-In", default=True,
        description="At import, make one light mesh of the map's larger placements and its ground, held out in every "
                    "view layer but the one named Complete, so the other layers do not draw the map but it still hides "
                    "what is behind it. Blender-side control"))
    setattr(bpy.types.Scene, SIZE, bpy.props.FloatProperty(
        name="Occluder Size (m)", default=DEFAULT_SIZE, min=0.0, soft_max=100.0,
        description="Placements whose largest side is at least this long are in the stand-in. Blender-side control"))
    for handlers, function in _handlers():
        if function not in handlers:
            handlers.append(function)


def _handlers():
    return ((bpy.app.handlers.render_init, _render_init), (bpy.app.handlers.depsgraph_update_post, _layers_changed),
            (bpy.app.handlers.load_post, _file_loaded))


def unregister():
    for handlers, function in _handlers():
        if function in handlers:
            handlers.remove(function)
    for name in (USE, SIZE):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
