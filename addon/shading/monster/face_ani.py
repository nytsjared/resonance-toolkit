"""A monster's face animation atlas (`UseFaceAniMap`): which UV set `FaceAniMap` is read with.

The atlas image goes into the template's `FaceAniMap` node by its JSON key (`routing.LOCAL_NODES`), and
`NG_FaceAniAtlasUV` takes `UseFaceAniMap` and `AniSwitch_Face_Int` by name with the other monster values
(`values.VALUE_GROUPS`). The UV set is not a material parameter: the material instance's `TextureStreamingData` lists,
per texture, the `UVChannelIndex` the game samples it with, so it is read there by the texture's name, nearest JSON
first. The `FaceAniMapUV` UV Map node then reads `UV<n>`, as the import names the mesh's UV sets.

Some material instances list no entry for the atlas (only the textures the engine streamed when it cooked them). The
channel is fixed by the master's graph, not by the instance: every instance on the monster master that does list the
atlas lists the same channel, so a missing entry takes the master's.
"""

from pathlib import Path

import bpy

from ...core import json_read, naming

UV_NODE = "FaceAniMapUV"
TEXTURE_KEY = "FaceAniMap"
STREAMING = "TextureStreamingData"
UV_PREFIX = "UV"
# The channel each master samples the atlas with, as every instance of it that lists the atlas says.
MASTER_UV = {"M_CharMonster_SP": 2}


def master_uv(material_json):
    """(the master's atlas channel, the master's name) for the chain's master, or (None, None)."""
    for parent in getattr(material_json, "parents", None) or ():
        name = naming.strip_suffix(Path(parent).stem)
        if name in MASTER_UV:
            return MASTER_UV[name], name
    return None, None


def streaming_entries(data):
    """The `TextureStreamingData` items of one parsed JSON (on the material instance's properties)."""
    found = []
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict):
            continue
        for holder in (entry.get("Properties") or {}, entry):
            items = holder.get(STREAMING) if isinstance(holder, dict) else None
            if isinstance(items, list):
                found.extend(i for i in items if isinstance(i, dict))
    return found


def uv_index(material_json):
    """(the UV channel the game reads `FaceAniMap` with, the texture's name); (None, name) when no JSON lists it."""
    written = material_json.textures.get(TEXTURE_KEY)
    if not written:
        return None, None
    name = json_read.clean_texture_path(written).rsplit("/", 1)[-1]
    for path in [material_json.path] + list(material_json.parents or []):
        if not path:
            continue
        for item in streaming_entries(json_read.load(Path(path))):
            if item.get("TextureName") == name and isinstance(item.get("UVChannelIndex"), int):
                return int(item["UVChannelIndex"]), name
    return None, name


def users(material):
    return [o for o in bpy.data.objects if o.type == "MESH" and any(s.material == material for s in o.material_slots)]


def apply(ctx, name, material, material_json):
    """Point the `FaceAniMapUV` node at the atlas's UV set. A material without the atlas, or a template without the
    node, is left as it is. Returns True when the node was set."""
    node = material.node_tree.nodes.get(UV_NODE) if material.node_tree is not None else None
    if node is None or node.bl_idname != "ShaderNodeUVMap" or not material_json.textures.get(TEXTURE_KEY):
        return False
    index, texture = uv_index(material_json)
    source = "the JSON's UVChannelIndex"
    if index is None:
        index, master = master_uv(material_json)
        if index is None:
            ctx.report.warn("value", "%s: no UVChannelIndex for %s in the JSON's %s, so %s keeps the template's UV "
                                     "map" % (material.name, texture, STREAMING, UV_NODE))
            return False
        source = "%s's channel; the JSON's %s does not list it" % (master, STREAMING)
    layer = UV_PREFIX + str(index)
    node.uv_map = layer
    lacking = [o.name for o in users(material) if layer not in o.data.uv_layers]
    if lacking:
        ctx.report.warn("value", "%s: %s reads %s with %s, which %s has not" % (
            material.name, UV_NODE, texture, layer, ", ".join(lacking)))
    else:
        ctx.report.note("%s: %s reads %s with %s (%s)" % (material.name, UV_NODE, texture, layer, source))
    return True
