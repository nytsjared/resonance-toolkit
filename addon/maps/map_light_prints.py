"""Light prints laid on the ground at import: the map's window and lamp light pictures, as glowing meshes.

Each light print the import builds becomes a small grid shaped once to the ground under it (`map_light_print_bake`
does the maths). The prints that share a light picture and a layer set are one mesh, in a collection the map states
show and hide like the placements. One material per light picture adds the light to what is behind it; its strength
blends between the print's day and night brightness by the scene's day / night value.

The ground a print lands on is only what is shown whenever the print is shown: the placements of the same or fewer
layers, and the landscape. Rays skip the back of a surface and go on. The ground's colour is the mean of its colour
picture, one value per material.

When the ground is edited later, the prints stay where they were laid.
"""

import time

import bpy
import numpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import map_files, map_instancing, map_light_print_bake as bake, map_occluder, map_scene_materials, map_space

USE = "ww_map_light_prints"             # the scene switch
NIGHT_ONLY = "ww_map_light_prints_night_only"   # the scene switch: prints with no layer show at night only
NIGHT_SUFFIX = "_Night"                 # the night layer's name ends with this
LABEL = "Light Prints"
MATERIAL_PREFIX = "Light Print "
COLOUR_ATTRIBUTE = "ww_print_colour"
BRIGHTNESS_ATTRIBUTE = "ww_print_brightness"
UV_NAME = "UVMap"
GLOBALS_GROUP = "NG_SceneGlobals"
DAY_NIGHT_SOCKET = "Socket_18"          # the group's Day Night Factor output


# ------------------------------------------------------------------------------------------------ the ground

def _mesh_triangles(mesh):
    """(vertices n x 3, corners m x 3, material slot per triangle) of a mesh, in its own space."""
    vertices, corners = map_occluder._triangles(mesh)
    slots = numpy.zeros(len(corners), dtype=numpy.int32)
    if len(corners):
        mesh.loop_triangles.foreach_get("material_index", slots)
    return vertices, corners, slots


def _box_bounds(entries):
    """Each print box's world bounds in Blender space, as (n x 3 low, n x 3 high)."""
    lows, highs = [], []
    for entry in entries:
        corners = numpy.array([map_space.position(c) for c in bake.box_corners(entry)])
        lows.append(corners.min(axis=0))
        highs.append(corners.max(axis=0))
    return numpy.array(lows), numpy.array(highs)


def _overlaps(obj, matrix, lows, highs):
    corners = numpy.array([tuple(matrix @ Vector(c)) for c in obj.bound_box])
    low, high = corners.min(axis=0), corners.max(axis=0)
    return bool(numpy.any(numpy.all(low <= highs, axis=1) & numpy.all(high >= lows, axis=1)))


class Ground:
    """One ray target: the triangles of some objects, with each triangle's material and mirroring."""

    def __init__(self, parts):
        vertices, polygons, materials, mirrored = [], [], [], []
        offset = 0
        for obj, matrix, flip, cache in parts:
            data = cache.get(obj.data.name)
            if data is None:
                data = cache[obj.data.name] = _mesh_triangles(obj.data)
            points, corners, slots = data
            if not len(corners):
                continue
            vertices.append(map_occluder._apply(matrix, points))
            polygons.append(corners + offset)
            offset += len(points)
            names = [s.material for s in obj.material_slots]
            materials.extend(names[i] if 0 <= i < len(names) else None for i in slots.tolist())
            mirrored.extend([flip] * len(corners))
        self.materials, self.mirrored = materials, mirrored
        self.tree = None
        if vertices:
            self.tree = BVHTree.FromPolygons(numpy.concatenate(vertices).tolist(),
                                             numpy.concatenate(polygons).tolist())

    def ray_cast(self, origin, direction, length):
        location, normal, index, distance = self.tree.ray_cast(Vector(origin), Vector(direction), length)
        if location is None:
            return None
        return tuple(location), tuple(normal), self.materials[index], self.mirrored[index], distance


def _caster(grounds):
    """cast(origin, direction, length) for the bake: game units in and out, the near ground first, then the far."""
    nudge = bake.NUDGE_CM * map_space.SCALE

    def cast(origin, direction, length):
        start = map_space.position(origin)
        way = Vector(map_space.direction(direction)).normalized()
        for ground in grounds:
            if ground.tree is None:
                continue
            found = bake.cast_through(ground.ray_cast, start, tuple(way), length * map_space.SCALE, nudge)
            if found is not None:
                return map_space.game_position(found[0], map_space.origin()), found[1]
        return None
    return cast


def _landscape(ctx):
    return [obj for obj in ctx.collection.all_objects
            if obj.type == "MESH" and obj.name.startswith(ctx.place + " Landscape")]


def _far_objects(ctx):
    from . import map_far
    collection = bpy.data.collections.get(ctx.collection.get(map_far.FAR_TAG, ""))
    return [obj for obj in collection.all_objects if obj.type == "MESH"] if collection is not None else []


def _grounds(ctx, key, entries, cache):
    """[near ground, far ground] for the prints of one layer set."""
    allowed = {k for k in ctx.layer_collections if set(k) <= set(key)} | {()}
    lows, highs = _box_bounds(entries)
    parts = [(obj, matrix, flip, cache)
             for obj, matrix, flip in map_occluder.placement_matrices(ctx, 0.0, first_level=True, keys=allowed)
             if _overlaps(obj, matrix, lows, highs)]
    parts += [(obj, obj.matrix_world, obj.matrix_world.determinant() < 0.0, cache) for obj in _landscape(ctx)]
    far = [(obj, obj.matrix_world, obj.matrix_world.determinant() < 0.0, cache) for obj in _far_objects(ctx)
           if _overlaps(obj, obj.matrix_world, lows, highs)]
    return [Ground(parts), Ground(far)]


# ------------------------------------------------------------------------------------------------ ground colour

def _colour_image(material):
    """The first image (by node name) of a material that is an sRGB colour picture, or None."""
    if material is None or not material.node_tree:
        return None
    for node in sorted(material.node_tree.nodes, key=lambda n: n.name):
        image = getattr(node, "image", None) if node.type == "TEX_IMAGE" else None
        if image is not None and image.colorspace_settings.name == "sRGB" \
                and bake.is_colour_picture(image.filepath or image.name):
            return image
    return None


def ground_colour(material, cache):
    """The mean linear colour of a material's colour picture (read at 16 x 16), or None without one."""
    name = material.name if material is not None else None
    if name in cache:
        return cache[name]
    image = _colour_image(material)
    colour = None
    if image is not None:
        copy = image.copy()
        try:
            copy.scale(16, 16)
            pixels = numpy.empty(len(copy.pixels), dtype=numpy.float32)
            copy.pixels.foreach_get(pixels)
            rgb = pixels.reshape(-1, 4)[:, :3].astype(numpy.float64)
            rgb = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
            colour = tuple(float(c) for c in rgb.mean(axis=0))
        except (RuntimeError, ValueError):
            colour = None
        finally:
            bpy.data.images.remove(copy)
    cache[name] = colour
    return colour


# ------------------------------------------------------------------------------------------------ meshes

def _mesh(name, merged):
    vertices = numpy.array([map_space.position(v) for v in merged["vertices"]], dtype=numpy.float32)
    faces = numpy.array(merged["faces"], dtype=numpy.int32)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", vertices.ravel())
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.ravel())
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set("loop_start", numpy.arange(len(faces), dtype=numpy.int32) * 4)
    mesh.polygons.foreach_set("loop_total", numpy.full(len(faces), 4, dtype=numpy.int32))
    mesh.update(calc_edges=True)
    colour = mesh.attributes.new(COLOUR_ATTRIBUTE, "FLOAT_COLOR", "POINT")     # values above 1 are kept
    colour.data.foreach_set("color", numpy.array(merged["colour"], dtype=numpy.float32).ravel())
    brightness = mesh.attributes.new(BRIGHTNESS_ATTRIBUTE, "FLOAT_VECTOR", "POINT")
    brightness.data.foreach_set("vector", numpy.array(merged["brightness"], dtype=numpy.float32).ravel())
    uv = mesh.uv_layers.new(name=UV_NAME)
    uv.data.foreach_set("uv", numpy.array(merged["uv"], dtype=numpy.float32)[faces.ravel()].ravel())
    mesh.uv_layers.active = uv
    return mesh


# ------------------------------------------------------------------------------------------------ the material

def _socket(sockets, identifier):
    return next(s for s in sockets if s.identifier == identifier)


def material(name, image, globals_group):
    """The light material of one light picture, shared by every chunk: an existing one of that name is used as it
    is."""
    found = bpy.data.materials.get(name)
    if found is not None:
        return found
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    frames = {}
    for label in ("Print Values", "Print Light", "Output"):
        frame = frames[label] = nodes.new("NodeFrame")
        frame.label = label
        frame.name = label + " Frame"          # a frame and a node may not share a name: "Print Light" is both

    def add(kind, node_name, frame, x, y):
        node = nodes.new(kind)
        node.name = node.label = node_name
        node.parent = frames[frame]
        node.location = (x, y)
        return node
    colour = add("ShaderNodeAttribute", "Print Colour", "Print Values", -900, 200)
    colour.attribute_type, colour.attribute_name = "GEOMETRY", COLOUR_ATTRIBUTE
    brightness = add("ShaderNodeAttribute", "Print Brightness", "Print Values", -900, -50)
    brightness.attribute_type, brightness.attribute_name = "GEOMETRY", BRIGHTNESS_ATTRIBUTE
    split = add("ShaderNodeSeparateXYZ", "Brightness Split", "Print Values", -700, -50)
    scene_values = add("ShaderNodeGroup", "Scene Values", "Print Values", -700, -250)
    scene_values.node_tree = globals_group
    blend = add("ShaderNodeMix", "Day Night Brightness", "Print Values", -500, -100)
    blend.data_type, blend.factor_mode, blend.blend_type = "FLOAT", "UNIFORM", "MIX"
    blend.clamp_factor, blend.clamp_result = True, False
    picture = add("ShaderNodeTexImage", "Light Picture", "Print Light", -900, 500)
    picture.interpolation, picture.projection, picture.extension = "Linear", "FLAT", "EXTEND"
    picture.image = image
    picture_alpha = add("ShaderNodeVectorMath", "Picture Alpha", "Print Light", -600, 500)
    picture_alpha.operation = "SCALE"
    tint = add("ShaderNodeVectorMath", "Print Tint", "Print Light", -400, 400)
    tint.operation = "MULTIPLY"
    strength = add("ShaderNodeMath", "Strength", "Print Light", -300, 100)
    strength.operation, strength.use_clamp = "MULTIPLY", False
    light = add("ShaderNodeVectorMath", "Print Light", "Print Light", -150, 300)
    light.operation = "SCALE"
    emission = add("ShaderNodeEmission", "Print Emission", "Output", 50, 300)
    _socket(emission.inputs, "Strength").default_value = 1.0
    see_through = add("ShaderNodeBsdfTransparent", "See Through", "Output", 50, 450)
    _socket(see_through.inputs, "Color").default_value = (1.0, 1.0, 1.0, 1.0)
    add_light = add("ShaderNodeAddShader", "Add Light", "Output", 250, 350)
    output = add("ShaderNodeOutputMaterial", "Material Output", "Output", 450, 350)
    output.target = "ALL"
    for a, out, b, into in (
            (brightness, "Vector", split, "Vector"),
            (scene_values, DAY_NIGHT_SOCKET, blend, "Factor_Float"),
            (split, "X", blend, "A_Float"),
            (split, "Y", blend, "B_Float"),
            (picture, "Color", picture_alpha, "Vector"),
            (picture, "Alpha", picture_alpha, "Scale"),
            (picture_alpha, "Vector", tint, "Vector"),
            (colour, "Color", tint, "Vector_001"),
            (blend, "Result_Float", strength, "Value"),
            (colour, "Alpha", strength, "Value_001"),
            (tint, "Vector", light, "Vector"),
            (strength, "Value", light, "Scale"),
            (light, "Vector", emission, "Color"),
            (see_through, "BSDF", add_light, "Shader"),
            (emission, "Emission", add_light, "Shader_001"),
            (add_light, "Shader", output, "Surface")):
        if a.outputs and b.inputs:
            try:
                links.new(_socket(a.outputs, out), _socket(b.inputs, into))
            except StopIteration:            # the scene values group is missing: the factor stays at its value
                pass
    return mat


def night_layer(manifest):
    """The name of the map's night layer, or None when the manifest lists none."""
    for layer in (manifest.data.get("data_layers") or {}).get("layers") or ():
        name = layer.get("name") if isinstance(layer, dict) else None
        if name and str(name).endswith(NIGHT_SUFFIX):
            return name
    return None


def print_key(entry, night, night_only):
    """The layer set a print is shown with. A print with no layer is shown all day in the game's data; with
    `night_only` it joins the night layer, so it is shown at night only."""
    key = map_instancing.layer_key(entry)
    if night_only and night and not key:
        return (night,)
    return key


def _picture(ctx, package):
    image = map_scene_materials.picture(ctx.manifest, ctx.export_root, package, True,
                                        limit=map_scene_materials._limit(ctx))
    if image is not None:
        image.alpha_mode = "STRAIGHT"
    return image


# ------------------------------------------------------------------------------------------------ build

def build(ctx):
    """Lay the chunk's light prints on the ground. Returns the counts (`map_light_print_bake.counts`)."""
    began = time.perf_counter()
    prints = bake.collect(ctx.manifest.block("decals"), ctx.known_ids)
    results, todo = [], []
    for entry, kind, outcome in prints:
        if outcome is not None or kind != bake.SIMPLE:
            results.append((kind, None, outcome or kind))
        else:
            todo.append(entry)
    parents, pictures, missing = {}, {}, set()
    for entry in todo:
        path = (entry.get("material") or {}).get("parent_path")
        if path and path not in parents:
            try:
                values = map_scene_materials.values_of(path, ctx.export_root, {})
                parents[path] = bake.parent_values(values.scalars, values.colors)
            except (OSError, ValueError, KeyError, TypeError):
                parents[path] = {}
        package = bake.light_texture(entry)
        if package and package not in pictures:
            pictures[package] = _picture(ctx, package)
            if pictures[package] is None:
                missing.add(bake.texture_stem(package))
    by_key = {}
    night = night_layer(ctx.manifest)
    night_only = bool(getattr(ctx.scene, NIGHT_ONLY, True))
    for entry in todo:
        package = bake.light_texture(entry)
        if not package or pictures.get(package) is None:
            if not package:
                missing.add("(none named)")
            results.append((bake.SIMPLE, None, bake.MISSING_PICTURE))
            continue
        by_key.setdefault(print_key(entry, night, night_only), []).append(entry)
    colours, mesh_cache, baked = {}, {}, []
    for key, entries in sorted(by_key.items()):
        cast = _caster(_grounds(ctx, key, entries, mesh_cache))
        for entry in entries:
            result = bake.bake_print(entry, parents.get((entry.get("material") or {}).get("parent_path"), {}), cast,
                                     lambda material: ground_colour(material, colours))
            group = bake.group_key(entry, key)
            results.append((bake.SIMPLE, group, result))
            if "skip" not in result:
                baked.append((group, result))
                ctx.placed_ids.append(str(entry.get("id")))
    short_names = {map_instancing.GAMEPLAY_LAYER: map_instancing.GAMEPLAY_LABEL}
    for layer in (ctx.manifest.data.get("data_layers") or {}).get("layers") or ():
        if isinstance(layer, dict) and layer.get("name"):
            short_names[layer["name"]] = layer.get("short") or layer["name"]
    groups = bake.merge(baked)
    globals_group = None
    if groups:
        found, _absent = map_files.append(ctx.world_blend, groups=(GLOBALS_GROUP,), materials=())
        globals_group = found.get(GLOBALS_GROUP)
    collections = {}
    for (package, key), merged in sorted(groups.items()):
        stem = bake.texture_stem(package)
        collection = collections.get(key)
        if collection is None:
            collection = collections[key] = bpy.data.collections.new(
                "%s %s %s" % (ctx.place, LABEL, map_instancing.layer_label(key, short_names)))
            ctx.collection.children.link(collection)
            collection["ww_map_layers"] = list(key)
        name = "%s %s %s" % (ctx.place, LABEL, stem)
        obj = bpy.data.objects.new(name, _mesh(name, merged))
        obj.visible_shadow = False
        obj.data.materials.append(material(MATERIAL_PREFIX + stem, pictures[package], globals_group))
        collection.objects.link(obj)
    found = bake.counts(results)
    found["seconds"] = round(time.perf_counter() - began, 2)
    ctx.counts["Light prints"] = bake.report_line(found)
    if missing:
        ctx.report.warn("map", "light pictures not in the export: %s; their light prints are left out"
                        % ", ".join(sorted(missing)))
    return found


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Light Prints", default=True,
        description="At import, lay the map's window and lamp light prints on the ground as glowing meshes, shaped "
                    "once to the ground under them, with the light pictures from the export. Off: no light prints are "
                    "made. Blender-side control"))


    setattr(bpy.types.Scene, NIGHT_ONLY, bpy.props.BoolProperty(
        name="Night Only", default=True,
        description="Show the light prints that have no layer in the game data at night only, as the other light "
                    "prints are. Off: they are shown all day. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, NIGHT_ONLY):
        delattr(bpy.types.Scene, NIGHT_ONLY)
    if hasattr(bpy.types.Scene, USE):
        delattr(bpy.types.Scene, USE)
