"""The sky layers of an instance level: their copies of the shipped templates and the values written on their objects.

An instance level (a dungeon or boss arena) draws two camera-only layers over its own sky: a cloud top and an
anomaly layer. Each takes a mask picture and a noise picture from its material instance, so each distinct pair of
pictures gets its own copy of the shipped template; the shipped groups and materials are never changed (the open
world's cloud layer uses them).

* `properties` / `write_properties`: the values every layer object carries, from its material instance, else the
  master's default (the scene's own typed defaults are not the master's).
* `copy_name`: `<template name> <mask name> <hash>`, at most 63 bytes, one name per pair of pictures.
* `cloud_material` / `anomaly_material`: the template copy for a pair, made once per pair.

Nothing here reads the clock or drives a shader node.
"""

import zlib

NAME_LIMIT = 63                               # bytes of a Blender datablock name
FADE_HEIGHT_PER_SCALE = 0.44444446            # metres of height fade per unit of the layer's scale

CLOUD_TEMPLATE, CLOUD_GROUP, ANOMALY_TEMPLATE = "WW_SceneInstanceClouds", "NG_SceneClouds", "WW_SceneAnomalies"
CLOUD_NODE = "Clouds"                         # the material's node that calls the cloud group
CLOUD_IMAGES = ("Cloud Mask", "Cloud Noise")  # image nodes inside the cloud group copy
ANOMALY_IMAGES = ("Anomaly Mask", "Anomaly Noise")

# property -> (game parameter, value when the instance leaves it out)
CLOUD = {
    "ww_inst_cloud_speed": ("CloudSpeed", 0.0),
    "ww_inst_cloud_uv1uv2": ("UV1UV2", 0.0),
    "ww_inst_cloud_uv_tiling": ("UVTiling", 1.0),
    "ww_inst_cloud_rotation": ("Rotation", 0.0),
    "ww_inst_cloud_noise_speed": ("NoiseSpeed", 0.0),
    "ww_inst_cloud_noise_tilling": ("NoiseTilling", 1.0),
    "ww_inst_cloud_noise_strength": ("NoiseStrength", 0.0),
}
ANOMALY = {
    "ww_inst_anom_intensity": ("Intensity", 1.0),
    "ww_inst_anom_noise_speed": ("NoiseSpeed", 1.0),
    "ww_inst_anom_noise_tilling": ("NoiseTilling", 1.0),
    "ww_inst_anom_noise_strength": ("NoiseStrength", 0.0),
}
ANOMALY_COLOUR = ("ww_inst_anom_color", "Color", (1.0, 1.0, 1.0))
FADE_PROPERTY = "ww_inst_cloud_fade_height"


def properties(kind, values=None, scale=None):
    """{property: value} for a layer object. `kind` is "cloud" or "anomaly"; `values` the instance's scalars and
    colours by game name; `scale` the layer's scale (rig times component), which sets the cloud layer's fade height."""
    values = values or {}
    table = CLOUD if kind == "cloud" else ANOMALY
    found = {name: float(values.get(source, default)) for name, (source, default) in table.items()}
    if kind == "cloud":
        found[FADE_PROPERTY] = float(scale) * FADE_HEIGHT_PER_SCALE if scale else 2000.0
    else:
        name, source, default = ANOMALY_COLOUR
        colour = values.get(source, default)
        found[name] = tuple(float(c) for c in list(colour)[:3])          # three floats, the alpha is not read
    return found


def write_properties(obj, kind, values=None, scale=None):
    """Write every property of `properties` on the object; returns how many."""
    found = properties(kind, values, scale)
    for name, value in found.items():
        obj[name] = value
    return len(found)


def pair_key(mask, noise):
    return (mask or "", noise or "")


def copy_name(template, mask, noise, limit=NAME_LIMIT):
    """`<template> <mask> <hash>` cut to `limit` bytes; the hash of the pair keeps two cut names apart."""
    tag = "%04x" % (zlib.crc32(("%s|%s" % pair_key(mask, noise)).encode("utf-8")) & 0xFFFF)
    stem = (mask or "none").replace("\\", "/").rsplit("/", 1)[-1]
    room = limit - len(template.encode("utf-8")) - len(tag) - 2
    cut = stem.encode("utf-8")[:max(room, 0)].decode("utf-8", "ignore")
    return "%s %s %s" % (template, cut, tag)


def cloud_material(cache, mask_image, noise_image, mask, noise):
    """The cloud layer's material for a pair of pictures: a copy of the cloud group with the two pictures inside, and
    a copy of the template that calls it. Made once per pair; the shipped group and material stay as they are."""
    import bpy
    key = ("cloud",) + pair_key(mask, noise)
    if key in cache:
        return cache[key]
    template, group = bpy.data.materials.get(CLOUD_TEMPLATE), bpy.data.node_groups.get(CLOUD_GROUP)
    if template is None or group is None:
        cache[key] = None
        return None
    group_copy = group.copy()
    group_copy.name = copy_name(CLOUD_GROUP, mask, noise)
    for node_name, image in zip(CLOUD_IMAGES, (mask_image, noise_image)):
        node = group_copy.nodes.get(node_name)
        if node is not None and image is not None:
            node.image = image
    material = template.copy()
    material.name = copy_name(CLOUD_TEMPLATE, mask, noise)
    node = material.node_tree.nodes.get(CLOUD_NODE)
    if node is not None:
        node.node_tree = group_copy
    cache[key] = material
    return material


def anomaly_material(cache, mask_image, noise_image, mask, noise):
    """The anomaly layer's material for a pair of pictures: a copy of the template with the pictures on its nodes."""
    import bpy
    key = ("anomaly",) + pair_key(mask, noise)
    if key in cache:
        return cache[key]
    template = bpy.data.materials.get(ANOMALY_TEMPLATE)
    if template is None:
        cache[key] = None
        return None
    material = template.copy()
    material.name = copy_name(ANOMALY_TEMPLATE, mask, noise)
    for node_name, image in zip(ANOMALY_IMAGES, (mask_image, noise_image)):
        node = material.node_tree.nodes.get(node_name)
        if node is not None and image is not None:
            node.image = image
    cache[key] = material
    return material
