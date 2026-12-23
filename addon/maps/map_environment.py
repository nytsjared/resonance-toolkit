"""The map scene around the placements: cloud shadows, the world, the camera's far clip, and the sea's doubled patches.

* Cloud shadows: the scene lighting's cloud group takes one image for the scene and its values as scene properties.
  The image and values are the active weather's light-function settings, else the engine's defaults (`T_2DCloud`,
  speed 0.005, fade 100,000 cm, tile 50,000 cm); the map's sun light gives the brightness far away (0.5 unless set).
* The world: the sky world, which the camera sees and which lights nothing (every other ray sees black), with ray
  tracing on. The scene lighting brings the sky light and reflections itself. Its moon is the weather's moon picture.
  Without the sky world in the world .blend: diffuse rays see black, every other ray the weather's sky cube.
* The far clip: the camera sees the whole chunk, and at least 20 km while the cloud layer is in the scene.
* The game's PC default quality: the sun's shadow detail stops at the size of a pixel of the game's nearest shadow
  cascade (its map size over twice its distance), and the levels of detail switch at the game's distance scale.
* The sea: the open world places some sea patches twice, once in the main world and once in a region world behind the
  region's layer. The main world's copy is left out where mesh, area and sea level match.
* The sea beyond the area: the open world's ocean planes are in every export. One is kept only where the area (grown
  by the far distance) overlaps its rectangle and the ground there goes below its sea level (read from the region
  terrain files); with no ground file to judge by it is kept.
"""

import math
from pathlib import Path

import bpy
from mathutils import Vector

from ..core import json_read

CLOUD_GROUP = "NG_SceneCloudShadow"
CLOUD_NODE = "Cloud Texture"
CLOUD_DEFAULT = "Client/Content/Aki/Render/RuntimeBP/GI/CloudCard/T_2DCloud"
CLOUD_SPEED, CLOUD_FADE, CLOUD_TILE = 0.005, 100000.0, 50000.0
DISABLED_BRIGHTNESS = 0.5
WORLD_NAME = "WW Map World"
WORLD_TAG = "ww_map_world"
SKY_WORLD = "WW_SceneSky"
SKY_GROUP = "NG_SceneSky"
MOON_NODE = "Moon Texture"
FAR_CLIP_MIN = 2000.0           # metres
CLOUD_CLIP_MIN = 20000.0        # metres: the far clip while the cloud layer is in the scene
CLOUD_LAYER_TAG = "ww_sky_cloud_layer"
CLOUD_CLIP_MARGIN = 0.1        # the far clip reaches this share past the cloud layer's farthest corner
MAIN_WORLD_CELL = "persistent:AkiWorld_WP"


# ------------------------------------------------------------------- reading

def weather_clouds(misc):
    """The cloud values a weather's `MiscSetting` sets: {key: value} for the ones it overrides."""
    found = {}
    texture = misc.get("LightFunctionTexture")
    if misc.get("bOverride_LightFunctionTexture") and isinstance(texture, dict) and texture.get("ObjectPath"):
        found["texture"] = json_read.clean_texture_path(texture["ObjectPath"])
    for key, name in (("speed", "LightFunctionSpeed"), ("fade", "LightFunctionFadeDistance"),
                      ("angle", "LightFunctionAngle")):
        if misc.get("bOverride_" + name, name in misc) and misc.get(name) is not None:
            found[key] = float(misc[name])
    scale_bias = misc.get("LightFunctionMapUVScaleBias")
    if isinstance(scale_bias, dict) and misc.get("bOverride_LightFunctionMapUVScaleBias", True):
        found["tile"] = [float(scale_bias.get("X", CLOUD_TILE)), float(scale_bias.get("Y", CLOUD_TILE)), 0.0]
        found["bias"] = [float(scale_bias.get("Z", 0.0)), float(scale_bias.get("W", 0.0)), 0.0]
    return found


def scene_light_brightness(manifest):
    for light in manifest.block("lights"):
        props = light.get("properties") or {}
        if isinstance(props, dict) and props.get("bIsMainDirectionalLight"):
            value = props.get("DisabledBrightness")
            return float(value) if value is not None else DISABLED_BRIGHTNESS
    return DISABLED_BRIGHTNESS


def _texture_index(manifest):
    """{package: [the files the texture list names for it, in list order]}, made once per texture list."""
    entries = manifest.block("textures")
    held = getattr(manifest, "_texture_index", None)
    if held is not None and held[0] is entries and held[1] == len(entries):
        return held[2]
    index = {}
    for entry in entries:
        if entry.get("file"):
            index.setdefault(json_read.clean_texture_path(entry.get("package") or ""), []).append(entry["file"])
    manifest._texture_index = (entries, len(entries), index)
    return index


CAPPED_SUFFIX = "_max2048.png"


def texture_file(manifest, export_root, package, full=False):
    """The file the manifest names for a texture package (a capped PNG, a full PNG or an EXR), else the capped PNG
    beside the package when it exists. With `full`, a file that is not the capped copy comes first and the capped copy
    is the last resort: for pictures whose values the capped copy does not keep (the cloud masks)."""
    package = json_read.clean_texture_path(package)
    root = Path(export_root)
    candidates = [root / name for name in _texture_index(manifest).get(package, ())]
    candidates += [root / (package + suffix) for suffix in (CAPPED_SUFFIX, ".png", ".exr")]
    if full:
        candidates = [c for c in candidates if not c.name.endswith(CAPPED_SUFFIX)] +                      [c for c in candidates if c.name.endswith(CAPPED_SUFFIX)]
    for path in candidates:
        if path.is_file():
            return path
    return None


def doubled_sea(manifest):
    """Ids of the main world's sea components that a region world places again (same mesh, area and sea level)."""
    sea = manifest.block("environment").get("sea") or []
    regional = {(s.get("mesh"), tuple(s.get("rect") or ()), float(s.get("sea_level") or 0.0))
                for s in sea if s.get("data_layers")}
    return {s["component"] for s in sea
            if not s.get("data_layers") and s.get("cell") == MAIN_WORLD_CELL
            and (s.get("mesh"), tuple(s.get("rect") or ()), float(s.get("sea_level") or 0.0)) in regional}


SEA_SAMPLES = 48          # ground samples a side over the part of the area a sea plane covers


def _overlap(a, b):
    """The rectangle [x0, y0, x1, y1] both rectangles hold, or None."""
    rect = [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]
    return rect if rect[0] < rect[2] and rect[1] < rect[3] else None


def unreached_sea(manifest, export_root):
    """Ids of the main world's sea planes the area does not need: its rectangle misses the area grown by the far
    distance, or the ground there never goes below the plane's sea level. A plane is kept when that cannot be told
    (no area box, no ground file, a point without ground)."""
    box = manifest.data.get("box")
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return set()
    reach = float(manifest.data.get("far_ring") or 0.0)
    area = [float(box[0]) - reach, float(box[1]) - reach, float(box[2]) + reach, float(box[3]) + reach]
    candidates = [s for s in manifest.block("environment").get("sea") or ()
                  if not s.get("data_layers") and s.get("rect") and s.get("component")]
    skip, regions = set(), None
    for sea in candidates:
        common = _overlap([float(v) for v in sea["rect"]], area)
        if common is None:
            skip.add(sea["component"])
            continue
        if regions is None:
            from . import map_terrain
            regions = []
            for path in map_terrain.sidecars(manifest, export_root):
                try:
                    regions.append(map_terrain.Region(path, export_root))
                except (OSError, KeyError, ValueError):
                    continue
        level = float(sea.get("sea_level") or 0.0)
        near = [r for r in regions if r.overlaps(common)]
        if near and _stays_above(near, common, level):
            skip.add(sea["component"])
    return skip


def _stays_above(regions, rect, level):
    """True when every sampled point of `rect` has ground above `level` (cm) in one of the region files."""
    for j in range(SEA_SAMPLES):
        y = rect[1] + (j + 0.5) * (rect[3] - rect[1]) / SEA_SAMPLES
        for i in range(SEA_SAMPLES):
            x = rect[0] + (i + 0.5) * (rect[2] - rect[0]) / SEA_SAMPLES
            height = None
            for region in regions:
                height = region.height(x, y)
                if height is not None:
                    break
            if height is None or height <= level:
                return False
    return True


# ------------------------------------------------------------------- the scene

def cloud_image(path):
    """The cloud image, loaded once, in the colour space its sidecar gives."""
    image = bpy.data.images.load(str(path), check_existing=True)
    sidecar = Path(str(path)[:-4] + ".json")
    srgb = True
    data = json_read.load(sidecar) if sidecar.is_file() else None
    if isinstance(data, dict) and "srgb" in data:
        srgb = bool(data["srgb"])
    image.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
    return image


def apply_clouds(scene, clouds, brightness, export_root, texture_path=None):
    """Write the cloud values for the scene; returns the image used, or None when there is none."""
    group = bpy.data.node_groups.get(CLOUD_GROUP)
    path = texture_path
    image = None
    if path is not None and group is not None:
        node = group.nodes.get(CLOUD_NODE)
        if node is not None:
            image = cloud_image(path)
            node.image = image
    scene["ww_cloud_texture_on"] = 1.0 if image is not None else 0.0
    scene["ww_cloud_speed"] = float(clouds.get("speed", CLOUD_SPEED))
    scene["ww_cloud_fade_distance"] = float(clouds.get("fade", CLOUD_FADE))
    scene["ww_cloud_angle"] = float(clouds.get("angle", 0.0))
    scene["ww_cloud_tile"] = tuple(clouds.get("tile", (CLOUD_TILE, CLOUD_TILE, 0.0)))
    scene["ww_cloud_bias"] = tuple(clouds.get("bias", (0.0, 0.0, 0.0)))
    scene["ww_cloud_contrast"] = 0.0
    scene["ww_cloud_disabled_brightness"] = float(brightness)
    return image


def engine_default(manifest):
    """The game's PC default quality settings from the manifest's `engine` block, or {} when it has none."""
    engine = manifest.data.get("engine")
    found = engine.get("pc_default") if isinstance(engine, dict) else None
    return found if isinstance(found, dict) else {}


def sun_shadow_limit(settings):
    """The size in metres of a pixel of the game's nearest sun shadow cascade (its map size over the cascade's width,
    twice its distance), or None when the settings lack either."""
    resolution = (settings.get("shadow") or {}).get("r.Shadow.MaxCSMResolution")
    distances = settings.get("cascade_distances_cm") or ()
    if not resolution or not distances or not distances[0]:
        return None
    return 2.0 * float(distances[0]) * 0.01 / float(resolution)


def lod_distance_scale(settings):
    value = (settings.get("lod") or {}).get("r.StaticMeshLODDistanceScale")
    return float(value) if value else None


SHADOW_STEPS = 16     # EEVEE's most: a map's sun shadow spans the far ring, and fewer steps lose the soft edges


def apply_engine(scene, manifest, sun, lod_key):
    """The sun lamp's shadow detail limit and the scene's level-of-detail distance scale (stored under `lod_key`)
    from the game's PC default. Returns (shadow limit, distance scale), None for one the manifest lacks.

    Also raises the scene's shadow steps to `SHADOW_STEPS`: the sun's soft shadow is traced through the depth of every
    caster, a map's casters reach a kilometre and more (the far ring, the placements a render does not cull), and with
    the default 6 steps the near shadows turn hard, grainy and lighter."""
    eevee = getattr(scene, "eevee", None)
    if eevee is not None and eevee.shadow_step_count < SHADOW_STEPS:
        eevee.shadow_step_count = SHADOW_STEPS
    settings = engine_default(manifest)
    limit = sun_shadow_limit(settings)
    if limit is not None and sun is not None and hasattr(sun.data, "shadow_maximum_resolution"):
        sun.data.shadow_maximum_resolution = limit
    scale = lod_distance_scale(settings)
    if scale is not None:
        scene[lod_key] = scale
    return limit, scale


def apply_sky_world(scene):
    """The sky world on the scene, with ray tracing on; None when the file has no sky world."""
    world = bpy.data.worlds.get(SKY_WORLD)
    if world is None:
        return None
    if scene.world is not world:
        scene.world = world
    eevee = getattr(scene, "eevee", None)
    if eevee is not None and not eevee.use_raytracing:
        eevee.use_raytracing = True
    return world


LIGHT_GROUP = "NG_SceneDeferredLight"
CUBE_NAMES = ("WW_SkyCube", "WW_SkyCube_mip1", "WW_SkyCube_mip2", "WW_SkyCube_mip3", "WW_SkyCube_mip4")
CUBE_NODES = ("Cube Mip 0", "Cube Mip 1", "Cube Mip 2", "Cube Mip 3", "Cube Mip 4")
LUT_NAME, LUT_NODE = "WW_EnvBRDF_LUT", "Cube LUT"
LUT_SIZE = (128, 32)            # view angle across, roughness up
LUT_SAMPLES = 2048
CUBE_ON = "ww_sky_cube_on"
SKY_LEVEL = "ww_sky_reflection_level"   # the level's sky reflection strength (`map_reflection_boxes`), 1 outdoors


def reflection_table(width=LUT_SIZE[0], height=LUT_SIZE[1], samples=LUT_SAMPLES):
    """The split-sum reflection table: for each texel, the view angle's cosine across and the roughness up (texel
    centres), how much of the light a GGX surface reflects, split into the part that scales with its base
    reflectance (red) and the part added on top (green). GGX lobe sampled at alpha = roughness squared, the joint
    Smith visibility term in the engine's approximate form, Schlick's Fresnel. Returns a (height, width, 2) array."""
    import numpy as np
    index = np.arange(samples, dtype=np.uint64)
    bits = index.copy()
    for shift, mask in ((16, 0x0000FFFF), (8, 0x00FF00FF), (4, 0x0F0F0F0F), (2, 0x33333333), (1, 0x55555555)):
        bits = ((bits & mask) << shift) | ((bits >> shift) & mask)
    e1, e2 = (index + 0.5) / samples, (bits & 0xFFFFFFFF).astype(np.float64) / 2.0 ** 32
    nov = ((np.arange(width) + 0.5) / width)[:, None]
    view_x, view_z = np.sqrt(1.0 - nov * nov), nov
    table = np.zeros((height, width, 2))
    for row in range(height):
        alpha = ((row + 0.5) / height) ** 2
        cos_t = np.sqrt((1.0 - e2) / (1.0 + (alpha * alpha - 1.0) * e2))[None, :]
        half_x = np.sqrt(1.0 - cos_t * cos_t) * np.cos(2.0 * np.pi * e1)[None, :]
        voh = view_x * half_x + view_z * cos_t
        nol = 2.0 * voh * cos_t - view_z
        lit = nol > 0.0
        nol, voh = np.where(lit, nol, 1.0), np.clip(voh, 0.0, 1.0)
        vis = 0.5 / (nol * (nov * (1.0 - alpha) + alpha) + nov * (nol * (1.0 - alpha) + alpha))
        weight = np.where(lit, nol * vis * 4.0 * voh / cos_t, 0.0)
        fresnel = (1.0 - voh) ** 5
        table[row, :, 0] = ((1.0 - fresnel) * weight).sum(axis=1) / samples
        table[row, :, 1] = (fresnel * weight).sum(axis=1) / samples
    return table


def reflection_table_image():
    """The reflection table as an image (built once, packed into the file so it travels with it), plain numbers at
    full precision."""
    image = bpy.data.images.get(LUT_NAME)
    if image is None or tuple(image.size) != LUT_SIZE:
        import numpy as np
        if image is not None:
            bpy.data.images.remove(image)
        width, height = LUT_SIZE
        image = bpy.data.images.new(LUT_NAME, width, height, alpha=False, float_buffer=True)
        rgba = np.zeros((height, width, 4), dtype=np.float32)
        rgba[..., :2] = reflection_table(width, height)
        rgba[..., 3] = 1.0
        image.pixels.foreach_set(rgba.ravel())
        image.pack()
    image.colorspace_settings.name = "Non-Color"
    if image.use_half_precision:
        image.use_half_precision = False
    return image


def cube_files(path):
    """The sky picture at `path` and its four smaller versions beside it (`<name>.mip1.exr` .. `.mip4.exr`), or None
    when any is missing."""
    if path is None:
        return None
    path = Path(str(path))
    stem = str(path)[:-len(path.suffix)] if path.suffix else str(path)
    found = [path] + [Path("%s.mip%d%s" % (stem, level, path.suffix)) for level in range(1, 5)]
    return found if all(p.is_file() for p in found) else None


def _data_image(name, path):
    """The image `name` reading `path` as plain numbers at full float precision; the same image, re-pointed, when
    the file changes."""
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.load(str(path))
        image.name = name
    elif Path(bpy.path.abspath(image.filepath)) != Path(str(path)):
        image.filepath = str(path)
        image.reload()
    image.colorspace_settings.name = "Non-Color"
    if image.use_half_precision:
        image.use_half_precision = False
    return image


def apply_sky_cube(scene, path):
    """The weather's sky picture (and its smaller versions) and the reflection table on the scene lighting group, so
    the scene materials reflect the sky; `ww_sky_cube_on` is the level's sky reflection strength (`SKY_LEVEL`, 1
    unless the level's reflection volumes dim it) when all are set, else 0 (no sky reflection). Returns whether they
    are set."""
    group = bpy.data.node_groups.get(LIGHT_GROUP)
    nodes = [group.nodes.get(n) for n in CUBE_NODES + (LUT_NODE,)] if group is not None else []
    files = cube_files(path)
    ready = bool(nodes) and all(nodes) and files is not None
    if ready:
        for node, name, file in zip(nodes, CUBE_NAMES, files):
            image = _data_image(name, file)
            if node.image is not image:
                node.image = image
        lut = reflection_table_image()
        lut_node = nodes[-1]
        if lut_node.image is not lut:
            lut_node.image = lut
        if lut_node.interpolation != "Closest":
            lut_node.interpolation = "Closest"
        if lut_node.extension != "EXTEND":
            lut_node.extension = "EXTEND"
        sky_cube_on_materials(bpy.data.images.get(CUBE_NAMES[0]))
        sky_mips_on_materials()
    scene[CUBE_ON] = float(scene.get(SKY_LEVEL, 1.0)) if ready else 0.0
    return ready


AREA_CUBE_PREFIX = "WW_AreaCube_"   # a material's own area reflection cube: the weather change leaves it
SKY_CUBE_NODE = "Sky cube"      # the water and sea templates' own sky picture (a mirror-sharp reflection)


def sky_cube_on_materials(image):
    """The weather's sky picture on every material's own sky node (by name or label), except one that holds its own
    area reflection cube. The image is re-pointed when the weather changes, so the materials follow it."""
    if image is None:
        return 0
    changed = 0
    for material in bpy.data.materials:
        tree = material.node_tree
        if tree is None:
            continue
        for node in tree.nodes:
            if node.type != "TEX_ENVIRONMENT" or SKY_CUBE_NODE not in (node.name, node.label) or node.image is image:
                continue
            if node.image is not None and node.image.name.startswith(AREA_CUBE_PREFIX):
                continue
            node.image = image
            changed += 1
    return changed


def sky_mips_on_materials():
    """The weather's sky picture at each smaller size on every material's own node of the same name as the scene
    lighting group's (`Cube Mip 0` to `Cube Mip 4`), so a template that reads a blurred sky reflection itself follows
    the weather like the scene lighting does. A node holding its own area reflection cube is left alone."""
    images = [bpy.data.images.get(name) for name in CUBE_NAMES]
    changed = 0
    for material in bpy.data.materials:
        tree = material.node_tree
        if tree is None:
            continue
        for node in tree.nodes:
            if node.type != "TEX_ENVIRONMENT" or node.name not in CUBE_NODES:
                continue
            image = images[CUBE_NODES.index(node.name)]
            if image is None or node.image is image:
                continue
            if node.image is not None and node.image.name.startswith(AREA_CUBE_PREFIX):
                continue
            node.image = image
            changed += 1
    return changed


def apply_moon(path, settings):
    """The moon picture on the sky group: the image at `path` (one per file, reused), clamped or repeating and in
    the colour space its package gives; no picture (no moon) when `path` is None. Returns the image, or None."""
    group = bpy.data.node_groups.get(SKY_GROUP)
    node = group.nodes.get(MOON_NODE) if group is not None else None
    if node is None:
        return None
    image = None
    if path is not None:
        image = bpy.data.images.load(str(path), check_existing=True)
        image.colorspace_settings.name = "sRGB" if settings.get("srgb", True) else "Non-Color"
    if node.image is not image:
        node.image = image
    extension = "EXTEND" if settings.get("clamp") else "REPEAT"
    if node.extension != extension:
        node.extension = extension
    return image


def apply_world(scene, cube_path, fallback_colour=(0.3, 0.4, 0.5)):
    """The map world when the world .blend has no sky world: black for diffuse rays, the sky cube (else a flat sky
    colour) for every other ray."""
    world = bpy.data.worlds.get(WORLD_NAME) or bpy.data.worlds.new(WORLD_NAME)
    world[WORLD_TAG] = True
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputWorld")
    mix = tree.nodes.new("ShaderNodeMixShader")
    path = tree.nodes.new("ShaderNodeLightPath")
    sky = tree.nodes.new("ShaderNodeBackground")
    black = tree.nodes.new("ShaderNodeBackground")
    black.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    if cube_path is not None:
        texture = tree.nodes.new("ShaderNodeTexEnvironment")
        texture.image = bpy.data.images.load(str(cube_path), check_existing=True)
        try:
            texture.image.colorspace_settings.name = "Linear Rec.709"
        except TypeError:      # a colour configuration without that name: the float image stays linear anyway
            pass
        tree.links.new(texture.outputs["Color"], sky.inputs["Color"])
        texture.location = (-500, 100)
    else:
        sky.inputs["Color"].default_value = tuple(fallback_colour) + (1.0,)
    tree.links.new(path.outputs["Is Diffuse Ray"], mix.inputs["Fac"])
    tree.links.new(sky.outputs["Background"], mix.inputs[1])
    tree.links.new(black.outputs["Background"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    path.location, sky.location, black.location = (-300, 300), (-250, 100), (-250, -100)
    mix.location, output.location = (0, 100), (200, 100)
    # The scene's own sun lights and shadows the map: no second sun taken out of the sky, and none of its shadows,
    # which redraw the whole map's geometry as the view moves.
    if hasattr(world, "sun_threshold"):
        world.sun_threshold = 0.0
    if hasattr(world, "use_sun_shadow"):
        world.use_sun_shadow = False
    scene.world = world
    return world


def apply_far_clip(scene, manifest, scale_factor=0.01):
    """Raise the far clip of the scene camera and of every 3D view to reach the map (and the cloud layer when it is
    in the scene); a larger clip already set is kept. Returns the camera's far clip, or None without a camera."""
    box = manifest.data.get("box")
    if not box:
        return None
    diagonal = math.hypot(box[2] - box[0], box[3] - box[1]) * scale_factor
    layers = [o for o in scene.objects if o.get(CLOUD_LAYER_TAG)]
    floor = CLOUD_CLIP_MIN if layers else FAR_CLIP_MIN
    camera = scene.camera
    if layers and camera is not None:
        eye = camera.matrix_world.translation
        reach = max(cloud_reach([o.matrix_world @ Vector(c) for c in o.bound_box], eye) for o in layers)
        floor = max(floor, reach)
    clip = max(floor, 2.0 * diagonal)
    raise_view_clip(clip)
    camera = scene.camera
    if camera is None or camera.type != "CAMERA":
        return None
    if camera.data.clip_end < clip:
        camera.data.clip_end = clip
    return camera.data.clip_end


def cloud_reach(corners, eye, margin=CLOUD_CLIP_MARGIN):
    """The far clip (m) that reaches a cloud layer from `eye`: the farthest of its box's `corners` (world places, m)
    from `eye`, plus a margin (a share of that distance) so the layer's rim is not cut by a small move."""
    far = max(math.dist(tuple(c), tuple(eye)) for c in corners)
    return far * (1.0 + margin)


def raise_view_clip(clip):
    """Every 3D view's far clip at least `clip` (m), so the far map and the cloud layer are drawn while navigating."""
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "VIEW_3D" and space.clip_end < clip:
                    space.clip_end = clip
