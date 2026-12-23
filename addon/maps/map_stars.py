"""The star layer of the sky world: its pictures and its material values.

* The star map: the weather in force names a star cube (a volume's weather where it sets one, else the hour's main
  weather, else the star material's own). The sky reads it as a six-face strip, `<package>_FaceAtlas.png` beside the
  cube package in the export (written by the exporter's shader-asset step); without the strip the star map is empty.
* The star noise, the newer stars' picture and their noise come from the star materials (`MI_Stars`, and
  `MI_Stars_v2` for the newer stars), as do the values on the sky world's `Stars` node (the classic stars' intensity,
  speed and flicker, the newer stars' size, intensity, tiling and flicker speed).
* The stars' hour values (colour, size, speed, switches, tiling, fog colour, the newer-star switch) are time-of-day
  values (`map_time`).
"""

from pathlib import Path

import bpy

from ..core import json_read
from . import map_environment

STAR_GROUP = "NG_SceneStars"
STAR_NODE = "Stars"                     # the star group's node in the sky world
MATERIAL = "Client/Content/Aki/Render/RuntimeBP/GI/Skybox/Material/MI_Stars"
MATERIAL_V2 = "Client/Content/Aki/Render/RuntimeBP/GI/Skybox/Material/MI_Stars_v2"
STAR_MAP_DEFAULT = "Client/Content/Aki/Render/RuntimeBP/GI/Skybox/Texture/Star_Glitter"
ATLAS_SUFFIX = "_FaceAtlas.png"
# (material, parameter, node input): the values written on the world's star node.
VALUES = (
    (MATERIAL, "StarIntensity", "StarIntensity"),
    (MATERIAL, "Speed", "Speed"),
    (MATERIAL, "Flicker Number", "Flicker Number"),
    (MATERIAL_V2, "Star_UV", "Star_UV"),
    (MATERIAL_V2, "StarSize_V2_Min", "StarSize_V2_Min"),
    (MATERIAL_V2, "StarSize_V2_Max", "StarSize_V2_Max"),
    (MATERIAL_V2, "StarIntensity_V2_Min", "StarIntensity_V2_Min"),
    (MATERIAL_V2, "StarIntensity_V2_Max", "StarIntensity_V2_Max"),
    (MATERIAL_V2, "FlickerSpeed", "FlickerSpeed"),
)
# (picture, material, parameter, image node, colour space, extension)
PICTURES = (
    ("star_map", None, None, "Star Map", "Non-Color", "EXTEND"),
    ("noise", MATERIAL, "Noise", "Star Noise", "sRGB", "REPEAT"),
    ("texture", MATERIAL, "StarTex_V2", "Star Texture", "sRGB", "REPEAT"),
    ("noise_v2", MATERIAL_V2, "Noise_V2", "Star Noise V2", "sRGB", "REPEAT"),
)


def _parameters(export_root, package):
    """{"scalars": {name: float}, "textures": {name: package}, "parent": package or None} of a material instance."""
    file = Path(export_root) / (package + ".json")
    data = json_read.load(file) if file.is_file() else None
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                 None) if isinstance(data, list) else None
    props = (entry or {}).get("Properties") or {}
    scalars = {v["ParameterInfo"]["Name"]: float(v["ParameterValue"])
               for v in props.get("ScalarParameterValues") or () if v.get("ParameterValue") is not None}
    textures = {v["ParameterInfo"]["Name"]: json_read.clean_texture_path(v["ParameterValue"]["ObjectPath"])
                for v in props.get("TextureParameterValues") or ()
                if isinstance(v.get("ParameterValue"), dict) and v["ParameterValue"].get("ObjectPath")}
    return {"found": entry is not None, "scalars": scalars, "textures": textures}


def material_values(export_root):
    """The star materials' values, JSON-ready: {"values": {node input: float}, "pictures": {picture: package},
    "star_map": the material's own star cube, "missing": [materials not in the export]}. The newer stars' material
    takes the classic one's value where it sets none."""
    classic = _parameters(export_root, MATERIAL)
    newer = _parameters(export_root, MATERIAL_V2)
    chain = {MATERIAL: (classic,), MATERIAL_V2: (newer, classic)}
    values, pictures = {}, {}
    for material, parameter, name in VALUES:
        found = next((p["scalars"][parameter] for p in chain[material] if parameter in p["scalars"]), None)
        if found is not None:
            values[name] = found
    for picture, material, parameter, _node, _space, _extension in PICTURES:
        if material is not None:
            found = next((p["textures"][parameter] for p in chain[material] if parameter in p["textures"]), None)
            if found:
                pictures[picture] = found
    return {"values": values, "pictures": pictures,
            "star_map": classic["textures"].get("StarMap_PC") or STAR_MAP_DEFAULT,
            "missing": [m.rsplit("/", 1)[-1] for m, p in ((MATERIAL, classic), (MATERIAL_V2, newer)) if not p["found"]]}


def atlas_file(export_root, package):
    """The star cube's six-face strip beside its package, or None."""
    path = Path(export_root) / (json_read.clean_texture_path(package) + ATLAS_SUFFIX)
    return path if path.is_file() else None


def star_node():
    world = bpy.data.worlds.get(map_environment.SKY_WORLD)
    if world is None or world.node_tree is None:
        return None
    node = world.node_tree.nodes.get(STAR_NODE)
    return node if node is not None and node.type == "GROUP" else None


def apply(star_map, files, material):
    """The star pictures (the strip at `files[star_map]`, the material's pictures at their `files` entries) on the star
    group and the material's values on the world's star node. Returns {picture: whether it is set}."""
    group = bpy.data.node_groups.get(STAR_GROUP)
    pictures = dict((material or {}).get("pictures") or {}, star_map=star_map)
    result = {}
    for picture, _material, _parameter, node_name, colour_space, extension in PICTURES:
        node = group.nodes.get(node_name) if group is not None else None
        if node is None:
            result[picture] = False
            continue
        path = files.get(pictures.get(picture)) if pictures.get(picture) else None
        image = None
        if path:
            image = bpy.data.images.load(str(path), check_existing=True)
            if image.colorspace_settings.name != colour_space:
                image.colorspace_settings.name = colour_space
            if image.alpha_mode != "CHANNEL_PACKED":
                image.alpha_mode = "CHANNEL_PACKED"
        if node.image is not image:
            node.image = image
        if node.interpolation != "Linear":
            node.interpolation = "Linear"
        if node.extension != extension:
            node.extension = extension
        result[picture] = image is not None
    node = star_node()
    for name, value in ((material or {}).get("values") or {}).items():
        socket = node.inputs.get(name) if node is not None else None
        if socket is not None and not socket.is_linked and socket.default_value != value:
            socket.default_value = value
    return result
