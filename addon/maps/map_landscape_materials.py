"""The landscape's ground material: one copy of the ground template per root material instance.

A landscape component whose root material instance chains to a ground master gets a copy of the world .blend's
template for that master (`WW_SceneLandscape` for the tessellated master, `WW_SceneLandscapePlain` for the plain one and
`WW_SceneLandscapeSnow` for the snow one when its instance uses the supported switch set; one copy per instance,
shared by the components that use it). Its values come from the instance's
chain; `Use Layer n` is on for every layer any component of that instance paints; the layers' colour and normal
pictures are the slices of the instance's texture arrays; the six data pictures (`map_landscape_atlas`) are those of
the copy's grid. A place with stacked landscapes has more than one grid: an instance used on several grids gets one
copy per grid, and a copy for another grid than the main one reads that grid's view layer values through its own
copies of the groups that read them. Components on any other master keep the flat stand-in.
"""

import json

import bpy

from ..core import json_read
from . import map_chunks, map_environment, map_files, map_manifest, map_scene_materials as scene_materials
from . import map_landscape_atlas as atlas
from . import map_landscape_colour as colour
from . import map_space

MASTER = "Client/Content/Aki/Render/Shaders/Scene/Landscape/M_Landscape_2_Tesslation"
TEMPLATE = "WW_SceneLandscape"
PLAIN_MASTER = "Client/Content/Aki/Render/Shaders/Scene/Landscape/M_Landscape"
PLAIN_TEMPLATE = "WW_SceneLandscapePlain"
SNOW_MASTER = "Client/Content/Aki/Render/Shaders/Scene/Landscape/M_Landscape_3_SnowTesslation"
SNOW_TEMPLATE = "WW_SceneLandscapeSnow"
TEMPLATES = {MASTER: TEMPLATE, PLAIN_MASTER: PLAIN_TEMPLATE, SNOW_MASTER: SNOW_TEMPLATE}
# Masters whose look is not built yet; their instances keep the stand-in and are reported with the unsupported sets.
UNBUILT_MASTERS = ("Client/Content/Aki/Render/Shaders/Scene/Landscape/M_Landscape_3_Hole_SnowTesslation",)
# The plain master's one supported switch set: these switches on, the ones in PLAIN_OFF off. The instances with
# another set (task colour map, mask map, wet layer, no AO or micro shadow, colour map off) keep the stand-in.
PLAIN_ON = ("1UseSingleChannelColor", "UseColorArray", "UseAO", "UseMacroShadow")
PLAIN_OFF = ("IsTask", "FirstLayerUseMaskMap", "UseWetLayer")
PLAIN_NOT_OFF = ("1UseColorMap",)
# The snow master's one supported switch set. Task colour map, magnetic storm, point lattice, the hidden-zone and
# sand mask sets keep the stand-in.
SNOW_ON = ("1UseSingleChannelColor", "UseColorArray", "UseAO", "UseMacroShadow", "EnableSnowTesslation",
           "UseHighTesslation", "UseSnowMask", "UseSnowParticle", "UseWetLayer", "FirstLayerUseMaskMap")
SNOW_OFF = ("IsTask", "OpenMagneticStorm", "OpenPointLattice", "UseWuYinQu", "Use Branch_2_SandMask")
SWITCH_SETS = {PLAIN_MASTER: (PLAIN_ON, PLAIN_OFF, PLAIN_NOT_OFF), SNOW_MASTER: (SNOW_ON, SNOW_OFF, ())}
HEIGHTMAP_NORMAL_TEMPLATES = (PLAIN_TEMPLATE, SNOW_TEMPLATE)
GROUP_NODE = "Landscape"
TAG = "ww_map_landscape_root"           # on a material: the root instance package it was filled from
BUILT = "ww_landscape_built"            # on a scene: {grid label: [what its pictures were built from, covered,
                                        # left out]} as JSON, so an import that adds no ground keeps the pictures
GRID_TAG = "ww_map_landscape_grid"      # on a material: the label of the grid it reads ("" or absent: the main grid)
GROUP_GRID_TAG = "ww_map_landscape_grid"  # on a group copy: the grid label its view layer reads were moved to
FIXED_PICTURES = {                      # image node: texture package (fixed by the master)
    "Blend Noise Image": "Client/Content/Aki/Render/Common/T_PerlinNoiseSmall",
    "Banked Noise Image": "Client/Content/Aki/Render/RuntimeBP/TrailFields/Textures/T_Perlin_Noise_N",
    "Banked Normal Image": "Client/Content/Aki/Render/RuntimeBP/TrailFields/Textures/T_Ground_Gravel_N",
    "Glitter Noise Image": "Client/Content/Aki/Render/Common/T_GlitterNoise",
}
# Pictures the game draws while playing (footprints in the snow); the scene gets their rest state: image node:
# (picture name, RGBA, extension).
REST_PICTURES = {
    "Trail Image": ("WW_SnowTrailRest", (127.0 / 255.0, 0.0, 0.0, 0.0), "EXTEND"),
    "Wider Trail Image": ("WW_SnowWiderTrailRest", (0.0, 0.0, 0.0, 0.0), "REPEAT"),
}
TRAIL_WINDOW = "ww_trail_window"        # view layer: (1 / size x, 1 / size y, window min x, min y) in game cm
TRAIL_WINDOW_SIZE = 4096.0              # cm; the rest window is centred on the scene origin
ROW = {"reset_unset": True, "map": {"nodes": [GROUP_NODE]}}
COLOR_ARRAY, NORMAL_ARRAY = "ColorTextureArray", "NormalTextureArray"
_OTHER_CHUNKS = {}                      # {manifest path: (modified time, landscape components, colour map tiles)}


def master_of(ctx, root):
    """The master a root material instance chains to, or None."""
    cache = getattr(ctx, "master_cache", None)
    if cache is None:
        cache = ctx.master_cache = {}
    return scene_materials.master_of(root, ctx.export_root, cache) if root else None


def set_supported(values, master=PLAIN_MASTER):
    """Whether an instance of a master with a switch set uses the master's supported set."""
    on, off, not_off = SWITCH_SETS[master]
    switches = values.switches
    return (all(bool(switches.get(n, False)) for n in on)
            and not any(bool(switches.get(n, False)) for n in off)
            and all(bool(switches.get(n, True)) for n in not_off))


def plain_supported(values):
    """Whether an instance of the plain master uses the supported switch set."""
    return set_supported(values, PLAIN_MASTER)


def is_decoded(ctx, root):
    """Whether a root material instance chains to a ground master and, on a master with a switch set, uses its
    supported set. Instances with another set, and those of a master not built yet, are counted in
    `ctx.landscape_unsupported` {instance name: components}."""
    master = master_of(ctx, root)
    if master == MASTER:
        return True
    if master in UNBUILT_MASTERS:
        supported = False
    elif master in SWITCH_SETS:
        cache = getattr(ctx, "plain_supported", None)
        if cache is None:
            cache = ctx.plain_supported = {}
        if root not in cache:
            cache[root] = set_supported(scene_materials.values_of(root, ctx.export_root, ROW), master)
        supported = cache[root]
    else:
        return False
    if not supported:
        unsupported = getattr(ctx, "landscape_unsupported", None)
        if unsupported is None:
            unsupported = ctx.landscape_unsupported = {}
        unsupported[_leaf(root)] = unsupported.get(_leaf(root), 0) + 1
    return supported


def _leaf(package):
    return json_read.clean_texture_path(package).rsplit("/", 1)[-1]


# ------------------------------------------------------------------- the material

def _template(ctx, name=TEMPLATE):
    found, _missing = map_files.append(ctx.world_blend, groups=(), materials=(name,))
    return found.get(name)


def _layer_picture(ctx, values, array, slice_number, srgb_default):
    """The picture of one slice of a texture array, at the scene's picture size, or None."""
    package = values.textures.get(array)
    if not package:
        return None
    entry = scene_materials._texture_entry(ctx.manifest, package) or {}
    files = entry.get("layer_files") or []
    if not 0 <= slice_number < len(files):
        return None
    path = ctx.export_root / files[slice_number]
    if not path.is_file():
        return None
    meta = scene_materials._sidecar(path)
    srgb = bool(meta["srgb"]) if "srgb" in meta else srgb_default
    limit = scene_materials._limit(ctx)
    path = scene_materials.limited(path, limit, meta)
    return scene_materials._settings(bpy.data.images.load(str(path), check_existing=True), srgb)


def fill_pictures(ctx, material, values):
    """The layers' pictures and the fixed ones; the pictures it could not find, as (node, texture or None)."""
    missing = []
    nodes = material.node_tree.nodes
    for n in range(1, atlas.LAST_LAYER + 1):
        try:
            slice_number = int(values.scalars.get("%dSliceIndex" % n, 0))
        except (TypeError, ValueError):
            slice_number = 0
        for suffix, array, srgb in (("Color", COLOR_ARRAY, True), ("Normal", NORMAL_ARRAY, False)):
            node = nodes.get("Layer %d %s" % (n, suffix))
            if node is None or node.type != "TEX_IMAGE":
                continue
            image = _layer_picture(ctx, values, array, slice_number, srgb)
            if image is None:
                missing.append((node.name, values.textures.get(array)))
                continue
            node.image, node.interpolation, node.extension = image, "Linear", "REPEAT"
    for name, package in FIXED_PICTURES.items():
        node = nodes.get(name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        path = map_environment.texture_file(ctx.manifest, ctx.export_root, package)
        if path is None:
            missing.append((name, package))
            continue
        meta = scene_materials._sidecar(path)
        image = scene_materials._settings(bpy.data.images.load(str(path), check_existing=True),
                                          bool(meta.get("srgb", False)))
        node.image, node.interpolation, node.extension = image, "Linear", "REPEAT"
    for name, (picture, rgba, extension) in REST_PICTURES.items():
        node = nodes.get(name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        node.image, node.interpolation, node.extension = rest_picture(picture, rgba), "Linear", extension
    return missing


def rest_picture(name, rgba, size=4):
    """A small flat picture of one colour (data, not colour), made once."""
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.new(name, size, size, alpha=True, float_buffer=False)
    image.colorspace_settings.is_data = True
    image.alpha_mode = "CHANNEL_PACKED"
    image.generated_color = rgba                # kept by the .blend without packing
    return image


def write_trail_window(scene):
    """The rest trail window, centred on the scene origin, on every view layer that has none yet."""
    half = TRAIL_WINDOW_SIZE / 2.0
    for layer in scene.view_layers:
        if TRAIL_WINDOW not in layer:
            layer[TRAIL_WINDOW] = (1.0 / TRAIL_WINDOW_SIZE, 1.0 / TRAIL_WINDOW_SIZE, -half, -half)


def _reads_grid(tree, memo):
    """Whether a node tree reads a grid's view layer values, itself or through its groups."""
    if tree.name in memo:
        return memo[tree.name]
    memo[tree.name] = False
    found = False
    for node in tree.nodes:
        if node.type == "ATTRIBUTE" and node.attribute_type == "VIEW_LAYER" and node.attribute_name in (
                atlas.ORIGIN, atlas.GRID):
            found = True
        elif node.type == "GROUP" and node.node_tree is not None and _reads_grid(node.node_tree, memo):
            found = True
    memo[tree.name] = found
    return found


def _grid_tree(tree, label, memo):
    """The copy of a group that reads grid `label`'s values (made once per group and grid)."""
    name = "%s Grid %s" % (tree.name, label)
    made = bpy.data.node_groups.get(name)
    if made is not None and made.get(GROUP_GRID_TAG) == label:
        return made
    made = tree.copy()
    made.name = name
    made[GROUP_GRID_TAG] = label
    _retarget_nodes(made, label, memo)
    return made


def _retarget_nodes(tree, label, memo):
    for node in tree.nodes:
        if node.type == "ATTRIBUTE" and node.attribute_type == "VIEW_LAYER" and node.attribute_name in (
                atlas.ORIGIN, atlas.GRID):
            node.attribute_name = atlas.value_name(label, node.attribute_name)
        elif node.type == "GROUP" and node.node_tree is not None and _reads_grid(node.node_tree, memo):
            node.node_tree = _grid_tree(node.node_tree, label, memo)


def material_for(ctx, root, label=""):
    """The ground material of one root instance on grid `label` ("" the main grid), made and filled on first use, or
    None without the template."""
    clean = json_read.clean_texture_path(root)
    for material in bpy.data.materials:
        if material.get(TAG) == clean and material.get(GRID_TAG, "") == label:
            return material
    name = TEMPLATES.get(master_of(ctx, root), TEMPLATE)
    if name in (getattr(ctx, "landscape_templates_missing", None) or ()):
        return None
    template = _template(ctx, name)
    if template is None:
        missing = getattr(ctx, "landscape_templates_missing", None)
        if missing is None:
            missing = ctx.landscape_templates_missing = set()
        missing.add(name)
        return None
    material = template.copy()
    material.name = _leaf(root) if not label else "%s Grid %s" % (_leaf(root), label)
    material[TAG] = clean
    if label:
        material[GRID_TAG] = label
        _retarget_nodes(material.node_tree, label, {})
    values = scene_materials.values_of(root, ctx.export_root, ROW)
    scene_materials.fill_inputs(material, ROW, values)
    if name in HEIGHTMAP_NORMAL_TEMPLATES:
        group = material.node_tree.nodes.get(GROUP_NODE)
        socket = group.inputs.get("Use Heightmap Normal") if group is not None else None
        if socket is not None and not socket.is_linked:
            socket.default_value = True
    missing = fill_pictures(ctx, material, values)
    scene_materials.count_missing(ctx, _leaf(root), missing)
    if name == SNOW_TEMPLATE:
        write_trail_window(ctx.scene)
    return material


def _use_layers(material, layers):
    node = material.node_tree.nodes.get(GROUP_NODE)
    if node is None:
        return
    for n in range(1, atlas.LAST_LAYER + 1):
        socket = node.inputs.get("Use Layer %d" % n)
        if socket is not None and not socket.is_linked:
            socket.default_value = n == 1 or n in layers


# ------------------------------------------------------------------- the scene's landscape

def _chunk_data(path):
    """The near landscape components and colour map tiles of an earlier chunk's manifest (kept until the file
    changes)."""
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return [], []
    kept = _OTHER_CHUNKS.get(str(path))
    if kept is None or kept[0] != stamp:
        try:
            manifest = map_manifest.load(path)
            kept = (stamp, atlas.entries_of([manifest]), colour.tiles_of(manifest))
        except (map_manifest.ManifestError, OSError, ValueError):
            kept = (stamp, [], [])
        _OTHER_CHUNKS[str(path)] = kept
    return kept[1], kept[2]


def scene_components(ctx):
    """Every near landscape component and colour map tile of the scene's chunks (this import's manifest first), each
    once: ([components], [tiles])."""
    from pathlib import Path
    lists = [(atlas.entries_of([ctx.manifest]), colour.tiles_of(ctx.manifest))]
    for collection in map_chunks.chunks(ctx.scene):
        path = Path(collection.get(map_chunks.ROOT_TAG, ""))
        if path != Path(str(ctx.manifest.path)):
            lists.append(_chunk_data(path))
    seen, found, tiles, seen_tiles = set(), [], [], set()
    for entries, chunk_tiles in lists:
        for entry in entries:
            key = str(entry.get("id"))
            if key not in seen:
                seen.add(key)
                found.append(entry)
        for tile in chunk_tiles:
            if tile[:2] not in seen_tiles:
                seen_tiles.add(tile[:2])
                tiles.append(tile)
    return found, tiles


def grid_labels(ctx):
    """{component id: grid label} over every landscape component of the scene (worked out once per import)."""
    found = getattr(ctx, "landscape_grid_labels", None)
    if found is None:
        entries, _tiles = scene_components(ctx)
        split = atlas.grids(entries, ctx.scene.get(atlas.MAIN_GRID))
        found = {str(e.get("id")): label for label, _identity, part in split for e in part}
        ctx.landscape_grids = split
        ctx.landscape_grid_labels = found
        if split:
            ctx.scene[atlas.MAIN_GRID] = split[0][1]
    return found


def refresh(ctx, images):
    """Rebuild the data pictures of every grid over the scene's landscape components, point every ground material at
    its grid's pictures and switch on the layers each instance paints there. Returns {"grid", "grids", "left_out",
    "materials"}."""
    materials = [m for m in bpy.data.materials if m.get(TAG)]
    counts = {"grid": 0, "grids": 0, "left_out": 0, "materials": len(materials)}
    if not materials:
        return counts
    entries, tiles = scene_components(ctx)
    grid_labels(ctx)
    made_by_label, rebuilt = {}, set()
    read = {m.get(GRID_TAG, "") for m in materials}
    try:
        built = json.loads(ctx.scene.get(BUILT, "{}"))
    except ValueError:
        built = {}
    for label, _identity, part in ctx.landscape_grids:
        if label not in read:                           # only stand-in components there: no pictures needed
            continue
        digest = _digest(ctx.scene, part)
        kept = _kept_images(label) if (built.get(label) or [None])[0] == digest else None
        if kept is not None:                            # the same components as last time: keep the pictures
            made_by_label[label] = kept
            counts["grid"] += built[label][1]
            counts["left_out"] += built[label][2]
            counts["grids"] += 1
            continue
        arrays = atlas.build_arrays(part, images)
        if arrays is None:
            counts["left_out"] += len(part)
            continue
        made_by_label[label] = atlas.make_images(arrays, label)
        atlas.write_attributes(ctx.scene, arrays, label)
        counts["grid"] += arrays.covered
        counts["left_out"] += arrays.left_out
        counts["grids"] += 1
        built[label] = [digest, arrays.covered, arrays.left_out]
        rebuilt.add(label)
    ctx.scene[BUILT] = json.dumps(built)
    if not made_by_label:
        return counts
    tiles_key = json.dumps(sorted(str(t) for t in tiles))
    kept_colour = bpy.data.images.get(colour.NAME)
    if not rebuilt and kept_colour is not None and ctx.scene.get(BUILT + "_colour") == tiles_key:
        map_picture = (kept_colour, None, 0)            # the same tiles: keep the colour picture
    else:
        map_picture = colour.build(tiles, ctx.manifest, ctx.export_root, colour.tile_size_cm(ctx.manifest))
        if map_picture is not None:
            ctx.scene[BUILT + "_colour"] = tiles_key
            rebuilt.add(None)
    if map_picture is not None and map_picture[1] is not None:
        colour.write_window(ctx.scene, map_picture[1])
        counts["colour_tiles_missing"] = map_picture[2]
    layers = {}
    for entry in entries:
        key = (json_read.clean_texture_path(atlas.root_of(entry) or ""),
               ctx.landscape_grid_labels.get(str(entry.get("id")), ""))
        layers.setdefault(key, set()).update(atlas.paint_layers(entry))
    for material in materials:
        label = material.get(GRID_TAG, "")
        made = made_by_label.get(label)
        if made is None:
            continue
        for name, image in made.items():
            node = material.node_tree.nodes.get(name + " Image")
            if node is None or node.type != "TEX_IMAGE":
                continue
            node.image = image
            node.interpolation = "Closest" if name == "Index Map" else "Linear"
            node.extension = "EXTEND"
        if map_picture is not None:
            node = material.node_tree.nodes.get("Colour Map Image")
            if node is not None and node.type == "TEX_IMAGE":
                node.image, node.interpolation, node.extension = map_picture[0], "Linear", "EXTEND"
            group = material.node_tree.nodes.get(GROUP_NODE)
            socket = group.inputs.get("Use Colour Map") if group is not None else None
            if socket is not None and not socket.is_linked:
                socket.default_value = True
        _use_layers(material, layers.get((material[TAG], label), set()))
    atlas.clear_old()
    return counts


def _digest(scene, part):
    """What a grid's pictures are built from: its components and the scene's origin."""
    return json.dumps([sorted(str(e.get("id")) for e in part), list(scene.get(map_space.ORIGIN_TAG) or ())])


def _kept_images(label):
    """{picture name: image} of a grid's six pictures when all are in the file, else None."""
    found = {name: bpy.data.images.get(atlas.picture_name(label, name)) for name in atlas.NAMES}
    return found if all(image is not None for image in found.values()) else None

