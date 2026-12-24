"""The cloud layer: the big cloud shell over the map, drawn for the camera only.

* The object: the cloud prefab's top cloud mesh, one per scene, at the prefab's place when the map has the prefab,
  else under the camera at height 0, at the prefab's size (4500). It has the scene cloud material and is seen by
  camera rays only: it lights, reflects and shadows nothing. While it exists the camera sees at least 20 km far.
* The preset: the weather in force names a cloud type; its preset asset (`DA_<type>`) gives the cloud pictures (a
  mask and a noise picture, set on the cloud group), the speeds and tilings (scene properties `ww_sky_cloud_*`) and
  the layer's turn about the vertical. A value the preset leaves out is taken off the scene, so the group's own value
  shows. A weather with no preset leaves the layer without pictures: it draws nothing.
* The layer's colours are time-of-day values (`map_time`).
"""

import math
from pathlib import Path

import bpy

from ..core import json_read
from . import map_environment, map_files, map_space

CLOUD_MATERIAL = "WW_SceneClouds"
CLOUD_GROUP = "NG_SceneClouds"
MASK_NODE = "Cloud Mask"
NOISE_NODE = "Cloud Noise"
OBJECT_NAME = "WW Cloud Layer"
LAYER_TAG = map_environment.CLOUD_LAYER_TAG
PREFAB_CLASS = "BP_CloudPrefab_C"
PREFAB_COMPONENT = "Cloud_Top"
MESH_FILE = "Client/Content/Aki/Render/RuntimeBP/GI/NewCloud/Mesh/CloudTop_lods.uemodel"
PRESET_FOLDERS = ("Client/Content/Aki/Render/RuntimeBP/GI/NewCloud/BP/DA",
                  "Client/Content/Aki/Render/DefaultGI/LevelGIData")      # the second: newer areas, beside their weathers
LAYER_SCALE = 4500.0
# (preset field, scene property): the preset's numbers; a field the preset leaves out is not written.
PRESET_FIELDS = (
    ("CloudSpeed", "ww_sky_cloud_speed"),
    ("NoiseSpeed", "ww_sky_cloud_noise_speed"),
    ("NoiseTilling", "ww_sky_cloud_noise_tilling"),
    ("NoiseStrength", "ww_sky_cloud_noise_strength"),
)
UV_SET = "ww_sky_cloud_uv1uv2"
UV_TILING = "ww_sky_cloud_uv_tiling"
# (picture, node, colour space)
PICTURES = (("mask", MASK_NODE, "Non-Color"), ("noise", NOISE_NODE, "sRGB"))


# ------------------------------------------------------------------- reading the preset

def preset_file(export_root, kind):
    """The exported preset asset for a cloud type (`DA_<type>.json`; a few leave `Cloud_` out of the name), or None."""
    if not kind:
        return None
    for name in dict.fromkeys((kind, kind.removeprefix("Cloud_"))):
        for folder in PRESET_FOLDERS:
            found = sorted((Path(export_root) / folder).rglob("DA_%s.json" % name))
            if found:
                return found[0]
    return None


def preset(export_root, kind):
    """The cloud preset of a cloud type, as JSON-ready values, or None when the export has none:
    {"name", "images": {"mask", "noise"} (package paths), "values": {scene property: float}, "angle" (degrees),
    "override_material" (the preset draws with another material)}."""
    file = preset_file(export_root, kind)
    data = json_read.load(file) if file is not None else None
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                 None) if isinstance(data, list) else None
    if entry is None:
        return None
    props = entry["Properties"]
    top = props.get("CloudTop") or {}
    images = {}
    for name, field in (("mask", "Mask"), ("noise", "NoiseMap")):
        texture = top.get(field)
        images[name] = json_read.clean_texture_path(texture["ObjectPath"]) if isinstance(texture, dict) and \
            texture.get("ObjectPath") else None
    values = {key: float(top[field]) for field, key in PRESET_FIELDS if top.get(field) is not None}
    values[UV_SET] = 0.0 if top.get("bYesUV1NoUV2", True) else 1.0
    values[UV_TILING] = float(top.get("UVTiling", 1.0))
    return {
        "name": entry.get("Name") or file.stem,
        "images": images,
        "values": values,
        "angle": float(top.get("CloudAngle") or 0.0),
        "override_material": bool(top.get("OverrideMaterial") or props.get("OverrideMaterial")),
    }


def prefab_component(manifest):
    """The cloud prefab's top cloud in the manifest (its component entry), or None."""
    for entry in manifest.block("components"):
        if entry.get("actor_class") == PREFAB_CLASS and str(entry.get("id", "")).endswith("." + PREFAB_COMPONENT):
            return entry
    return None


def is_layer(entry):
    """Whether a manifest entry is the cloud prefab's top cloud (placed by this step, not as an ordinary mesh)."""
    return entry.get("actor_class") == PREFAB_CLASS and str(entry.get("id", "")).endswith("." + PREFAB_COMPONENT)


# ------------------------------------------------------------------- the scene

def layer_object(scene):
    for obj in scene.objects:
        if obj.get(LAYER_TAG):
            return obj
    return None


def _mesh_path(manifest, export_root, entry):
    meshes = manifest.block("meshes")
    index = entry.get("mesh") if entry is not None else None
    mesh = meshes[int(index)] if index is not None and 0 <= int(index) < len(meshes) else {}
    for name in (mesh.get("file"), mesh.get("file_all_lods"), MESH_FILE, MESH_FILE.replace("_lods.", ".")):
        if name and (Path(export_root) / name).is_file():
            return Path(export_root) / name
    return None


def _camera_only(obj):
    obj.visible_camera = True
    for name in ("visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter",
                 "visible_shadow"):
        setattr(obj, name, False)
    for name in ("hide_probe_volume", "hide_probe_sphere", "hide_probe_plane"):
        setattr(obj, name, True)


def place(ctx, manifest, export_root, world):
    """The scene's cloud layer object, made once: returns (object or None, reason when it is not made)."""
    scene = ctx.scene
    found = layer_object(scene)
    if found is not None:
        return found, ""
    blocks, missing = map_files.append(world, groups=(), materials=(CLOUD_MATERIAL,))
    if missing:
        return None, "the world .blend has no cloud material (%s)" % CLOUD_MATERIAL
    entry = prefab_component(manifest)
    path = _mesh_path(manifest, export_root, entry)
    if path is None:
        return None, "the cloud mesh is not in the export (%s)" % MESH_FILE.rsplit("/", 1)[-1]
    from . import map_meshes
    mesh = map_meshes._import_mesh(ctx, path, "the cloud layer")
    if mesh is None:
        return None, "the cloud mesh could not be imported"
    material = blocks[CLOUD_MATERIAL]
    for i in range(len(mesh.materials)):
        mesh.materials[i] = material
    if hasattr(mesh, "shade_smooth"):
        mesh.shade_smooth()
    obj = bpy.data.objects.new(OBJECT_NAME, mesh)
    obj[LAYER_TAG] = True
    scene.collection.objects.link(obj)
    if entry is not None:
        world_transform = entry.get("world") or {}
        obj.location = map_space.position(world_transform.get("location") or (0.0, 0.0, 0.0))
        size = (world_transform.get("scale") or (LAYER_SCALE,))[0]
    else:
        camera = scene.camera
        x, y = (camera.matrix_world.translation[:2]) if camera is not None else (0.0, 0.0)
        obj.location = (x, y, map_space.position((0.0, 0.0, 0.0))[2])
        size = LAYER_SCALE
    obj.scale = (size, size, size)
    _camera_only(obj)
    return obj, ""


def _picture(path, colour_space):
    image = bpy.data.images.load(str(path), check_existing=True)
    if image.colorspace_settings.name != colour_space:
        image.colorspace_settings.name = colour_space
    if image.alpha_mode != "CHANNEL_PACKED":
        image.alpha_mode = "CHANNEL_PACKED"
    return image


def apply(scene, chosen, files):
    """The cloud preset `chosen` (from `preset`, or None) on the scene: pictures, values and the layer's turn.
    Returns {"preset": its name or None, "pictures": whether both are set, "override_material"}. A preset that draws
    with another material leaves the layer as it is."""
    result = {"preset": (chosen or {}).get("name"), "pictures": False,
              "override_material": bool((chosen or {}).get("override_material"))}
    if result["override_material"]:
        return result
    group = bpy.data.node_groups.get(CLOUD_GROUP)
    images = (chosen or {}).get("images") or {}
    set_count = 0
    for picture, node_name, colour_space in PICTURES:
        node = group.nodes.get(node_name) if group is not None else None
        if node is None:
            continue
        path = files.get(images.get(picture)) if images.get(picture) else None
        image = _picture(path, colour_space) if path else None
        if node.image is not image:
            node.image = image
        if node.interpolation != "Linear":
            node.interpolation = "Linear"
        if node.extension != "REPEAT":
            node.extension = "REPEAT"
        set_count += image is not None
    result["pictures"] = set_count == len(PICTURES)
    values = (chosen or {}).get("values") or {}
    for key in [k for _f, k in PRESET_FIELDS] + [UV_SET, UV_TILING]:
        if key in values:
            scene[key] = float(values[key])
        elif key in scene:
            del scene[key]
    obj = layer_object(scene)
    if obj is not None:
        obj.rotation_euler = (0.0, 0.0, -math.radians((chosen or {}).get("angle", 0.0)))
    return result
