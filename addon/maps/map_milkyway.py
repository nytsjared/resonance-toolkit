"""The Milky Way layer of the sky world: its hour values and its pictures.

* Hour values: each weather's Milky Way settings, written as scene values the sky's Milky Way reads. A weather that
  stores a Milky Way setting gives every value, the sky's own value where it leaves one out; a weather that stores
  none gives nothing, so the weathers around it decide (and with none, the sky's own values show). A layer weather
  gives only the values it marks as its own and stores. A four-float game vector becomes two three-float values.
* The band is on only when the weather in force names all three of its pictures; this switch and the pictures come
  from the weather with the largest hour weight, a volume's or chosen weather's over it, never blended.
* The pictures go on the image nodes of the Milky Way group: a missing file leaves its node empty. The sparkle
  picture is fixed.
"""

from pathlib import Path

import bpy

from ..core import json_read

GROUP = "NG_SceneMilkyWay"
ON = "ww_sky_milkyway_on"
TEXTURES = "Client/Content/Aki/Render/RuntimeBP/GI/Skybox/Texture/"
SPARKLE = TEXTURES + "T_Stars"
# (game field, scene value, kind, the sky's own value). Kinds: "rgb", "float", "vec3", or "vec4" (two values: x y and
# z w, each with a third float 0).
FIELDS = (
    ("MilkyWayTint", ("ww_sky_milkyway_tint",), "rgb", ((0.668403, 0.668403, 0.668403),)),
    ("MilkyWayBrightness", ("ww_sky_milkyway_brightness",), "float", ((8.0,),)),
    ("StarBrightness", ("ww_sky_milkyway_star_brightness",), "float", ((5.0,),)),
    ("DisortionStrength", ("ww_sky_milkyway_distortion_strength",), "float", ((0.05,),)),
    ("MilkyWayUV", ("ww_sky_milkyway_uv_scale", "ww_sky_milkyway_uv_offset"), "vec4",
     ((1.0, 1.0, 0.0), (0.0, 0.0, 0.0))),
    ("DisortionUV", ("ww_sky_milkyway_distortion_tiling", "ww_sky_milkyway_distortion_pan"), "vec4",
     ((1.0, 1.0, 0.0), (0.01, 0.0, 0.0))),
    ("StarUV", ("ww_sky_milkyway_star_uv_scale", "ww_sky_milkyway_star_uv_offset"), "vec4",
     ((1.0, 1.0, 0.0), (0.0, 0.0, 0.0))),
    ("MilkyWayPosition", ("ww_sky_milkyway_position",), "vec3", ((52.130325, -8.014804, -46.531868),)),
)
KEYS = tuple(key for _field, keys, _kind, _default in FIELDS for key in keys)
# (game field, image node, colour space, the picture the sky uses with no weather naming one)
PICTURES = (
    ("MilkWayTexture", "Milky Way Image", "sRGB", TEXTURES + "T_MilkyWay"),
    ("MilkWayStarTexture", "Milky Way Star Mask", "Non-Color", TEXTURES + "T_MilkyWayMask"),
    ("DisortionTexture", "Milky Way Curl", "Non-Color", TEXTURES + "T_CloudNoise_Curl"),
)
SPARKLE_NODE = "Milky Way Sparkle"


def _marked(block, field):
    return bool(block.get("bOverride_" + field))


def _split(value, kind):
    """A stored game value as a list of three-float (or one-float) values, one per scene value."""
    if kind == "float":
        return [[float(value)]]
    if kind == "rgb":
        return [[float(value.get(k, 0.0)) for k in ("R", "G", "B")]]
    if kind == "vec3":
        return [[float(value.get(k, 0.0)) for k in ("X", "Y", "Z")]]
    return [[float(value.get("X", 0.0)), float(value.get("Y", 0.0)), 0.0],
            [float(value.get("Z", 0.0)), float(value.get("W", 0.0)), 0.0]]


def fields(block, layer=False):
    """A weather's Milky Way values {scene value: [floats] or None}.

    No setting stored: every value None (left to the weathers around it). A weather that is not a layer: its stored
    values, the sky's own value for the rest. A layer: only what it marks as its own, None where it stores no value."""
    block = block if isinstance(block, dict) else {}
    if not block:
        return {key: None for key in KEYS}
    found = {}
    for field, keys, kind, default in FIELDS:
        if layer and not _marked(block, field):
            continue
        value = block.get(field)
        if isinstance(value, (dict, int, float)) and not isinstance(value, bool):
            found.update(zip(keys, _split(value, kind)))
        else:
            found.update(zip(keys, (None,) * len(keys) if layer else (list(d) for d in default)))
    return found


def pictures(block, layer=False):
    """The pictures a weather gives {game field: package, or "" for none}; None when it gives none. A weather that is
    not a layer and stores a setting gives all three; a layer only those it marks as its own."""
    block = block if isinstance(block, dict) else {}
    if not block:
        return None
    found = {}
    for field, _node, _space, _default in PICTURES:
        if layer and not _marked(block, field):
            continue
        value = block.get(field)
        found[field] = (json_read.clean_texture_path(value["ObjectPath"])
                        if isinstance(value, dict) and value.get("ObjectPath") else "")
    return found or None


def resolve(below, over):
    """The pictures in force (`over` put on `below`) and the on switch: 1 when all three are named, 0 when one is
    missing, None when no weather gives any."""
    merged = dict(below or {})
    merged.update(over or {})
    if not merged:
        return None, None
    return merged, 1.0 if all(merged.get(field) for field, _n, _s, _d in PICTURES) else 0.0


def picture_file(export_root, package):
    """The picture beside its package: the full PNG, else the capped one; None when neither is in the export."""
    for suffix in (".png", "_max2048.png"):
        path = Path(export_root) / (json_read.clean_texture_path(package) + suffix)
        if path.is_file():
            return path
    return None


def wanted(weathers):
    """Every picture the weathers, the sky's defaults and the sparkle may need."""
    found = {SPARKLE} | {default for _f, _n, _s, default in PICTURES}
    for info in weathers.values():
        found.update(p for p in ((info or {}).get("milky_pictures") or {}).values() if p)
    return found


def write(scene, on):
    if on is not None:
        scene[ON] = float(on)
    elif ON in scene:
        del scene[ON]


def apply(chosen, files):
    """The pictures on the Milky Way group's image nodes: `chosen` {game field: package} (the sky's defaults where it
    is None), the sparkle always; `files` {package: file}. Returns {node: whether it has a picture}."""
    group = bpy.data.node_groups.get(GROUP)
    if group is None:
        return {}
    chosen = chosen if chosen is not None else {field: default for field, _n, _s, default in PICTURES}
    want = [(node, space, chosen.get(field)) for field, node, space, _default in PICTURES]
    want.append((SPARKLE_NODE, "Non-Color", SPARKLE))
    result = {}
    for node_name, colour_space, package in want:
        node = group.nodes.get(node_name)
        if node is None or node.type != "TEX_IMAGE":
            continue
        path = files.get(package) if package else None
        image = None
        if path and Path(path).is_file():
            image = bpy.data.images.load(str(path), check_existing=True)
            if image.colorspace_settings.name != colour_space:
                image.colorspace_settings.name = colour_space
            if image.alpha_mode != "CHANNEL_PACKED":
                image.alpha_mode = "CHANNEL_PACKED"
        if node.image is not image:
            node.image = image
        if node.interpolation != "Linear":
            node.interpolation = "Linear"
        if node.extension != "REPEAT":
            node.extension = "REPEAT"
        result[node_name] = image is not None
    return result
