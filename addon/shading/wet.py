"""The wet look of a character: a switch, an amount and a "follow the scene rain" switch.

Two compendium groups carry the look: `NG_CharWetPre` (the wet amount, the wet base colour and the metallic / roughness
offsets) and `NG_CharWetPost` (the dark streaks and drops, the wet highlights and the composite). They sit in the character's
materials only while the look is on: turning it on inserts both groups, moves the ten slot values onto the first group and
reads the material's own textures, colours and time; turning it off takes everything out and puts back the links and the ten
values exactly as they were.

The panel's Wetness slider drives the `Wet` input (a driver on the armature's property, so it can be keyed); "Follow scene rain"
makes the character as wet as the scene's rain amount where that is larger. Eyes, brows and the star part are left alone; face
materials get the skin variant.

The four textures are not kept in the shader or compendium files: they are read from the user's export folder when the look
goes on. With one missing the look stays off, one line is printed, and nothing changes.

What the panel set is kept on the armature (`ww_wet_state`), so a material swap puts it back.
"""

import json
from pathlib import Path

import bpy
import numpy

from ..core import naming
from . import damage, materials, routing, textures

PRE, POST = "NG_CharWetPre", "NG_CharWetPost"
HOST = "NG_Shader_Character_V2"
HOST_V1 = "NG_Shader_Character_V1"
LIGHT_GROUP = "NG_V1NdotL"             # the first-generation shader's own light-direction group
HOSTS = (HOST, HOST_V1)
PRE_NODE, POST_NODE = "Wet Pre", "Wet Post"
FRAME = "Wet"                             # the one frame the inserted nodes sit in
# every helper a material of an earlier version can carry stays in the list, so the look goes off cleanly there too
HELPERS = ("Wet Light", "Wet Coords", "Wet Height", "Wet UV", "Wet UV3", "Wet UV3 Split", "Wet Rest Attr", "Wet Rain Attr", "Wet Day Attr", "Wet Clip Red", "Wet Rim Mask")
NMAP, NMAP_ALPHA = "Normal Map (_N)", "Normal Map Alpha"   # the first-generation shader's normal map: blue is metal, alpha is roughness
UNDO = "ww_wet_undo"                      # on the material: what to put back when the look goes off
USE, AMOUNT, FOLLOW = "UseWet", "Wet", "FollowSceneRain"
AMOUNT_PROPERTY = "ww_ui_wetness"         # on the armature: the slider; a real property, so it can be keyed
DARK, DARK_PROPERTY = "Wet Darkness", "ww_ui_wet_dark"   # how much of the wet colour change shows; the second slider
STORED = "ww_wet_state"                   # on the armature: {"on": bool, "follow": bool}
MAIN = "Main Color (_D)"
SLOTS = tuple("%d_%s" % (k, kind) for kind in ("Metallic", "Roughness") for k in range(5))
RAIN_ATTRIBUTE, DAY_ATTRIBUTE = "ww_rain_intensity", "ww_day_night_smooth"
ROLE_FOLDER = "Client/Content/Aki/Character/Role/CommonTexture/Wet"
COMMON_FOLDER = "Client/Content/Aki/Render/Common"
# texture file, folder, the image nodes of each group that read it
TEXTURES = (("T_RainFlow_Draw_FTM", ROLE_FOLDER, {POST: ("Flow Mask",)}),
            ("T_RainFlow_Proc_M", ROLE_FOLDER, {POST: ("Flow Strip",)}),
            ("T_RainDrop_Draw_FTM", ROLE_FOLDER, {POST: ("Drop",)}),
            ("T_WetNoise_01", COMMON_FOLDER, {POST: ("Noise",), PRE: ("Base Noise",)}))
NON_COLOR = "Non-Color"
SKIPPED_KINDS = ("Eye", routing.XINGSTAR)


# how light the wet skin of the face is, by character (the other characters keep the group's own value)
FACE_SKIN_LIGHTNESS = {"linnaea": 0.82}


def character_key(armature):
    """Lower case model name of the character, the key of FACE_SKIN_LIGHTNESS."""
    model = str(armature.get("ww_model", "")) if armature is not None else ""
    stem = Path(model).stem.lower() if model else ""
    return next((name for name in FACE_SKIN_LIGHTNESS if name in stem), "")


def host_node(material):
    if material is None or material.node_tree is None:
        return None
    for node in material.node_tree.nodes:
        if node.type == "GROUP" and node.node_tree is not None and naming.strip_suffix(node.node_tree.name) in HOSTS:
            return node
    return None


def is_v1(host):
    """The first-generation shader: one slot, no ten metallic / roughness sockets; metal and roughness ride in its normal map."""
    return host is not None and naming.strip_suffix(host.node_tree.name) == HOST_V1


def part_name(material):
    """The game material's name when the add-on kept it, else the material's own."""
    return material.get(materials.SOURCE_PROPERTY) or material.name


def eligible(material):
    """A character material the look can go on: the new shader group, and not an eye, a brow or the star."""
    if host_node(material) is None:
        return False
    name = part_name(material)
    if routing.part_kind(name) in SKIPPED_KINDS or "brow" in name.lower():
        return False
    return True


def materials_of(armature):
    return [m for m in (damage.character_materials(armature) if armature is not None else []) if eligible(m)]


def nodes_of(material):
    nodes = material.node_tree.nodes
    return nodes.get(PRE_NODE), nodes.get(POST_NODE)


def applies(armature):
    """The character has materials the look can go on."""
    return bool(materials_of(armature))


def export_root(armature):
    from ..states import controller_states
    return controller_states.export_root(armature)[0]


def texture_files(armature):
    """{texture name: Path} of the textures found in the export folder; a missing one is left out."""
    root = export_root(armature)
    if root is None:
        return {}
    found = {}
    for name, folder, _nodes in TEXTURES:
        path = Path(root) / folder / (name + ".png")
        if path.is_file():
            found[name] = path
    return found


def textures_available(armature):
    return len(texture_files(armature)) == len(TEXTURES)


def _inputs(group):
    return {i.name for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"}


def stale(name, group):
    """A copy of a group from an earlier version of the look (its sockets differ from today's)."""
    names = _inputs(group)
    return ("Use Baked Height" not in names) if name == PRE else ("Rest Position" in names)


def compendium_groups(report=None):
    """{name: group} of the two groups, appended from the compendium when the file lacks them or holds an older copy."""
    from ..core import multi, prefs
    from . import effect_compendium
    found = {}
    for name in (PRE, POST):
        group = multi.tagged(bpy.data.node_groups, name)
        if group is not None and stale(name, group):
            del group[multi.APPENDED]
            group.use_fake_user = False
            group.name = name + "_replaced"
            group = None
        if group is not None:
            found[name] = group
    if len(found) < 2:
        path = effect_compendium.compendium_path(prefs.shader_blend(), prefs.compendium_blend())
        if path is not None:
            found.update(multi.append_groups(path, [n for n in (PRE, POST) if n not in found], report, "wet"))
            multi.keep(found.values())
    return found if len(found) == 2 else None


def load_textures(armature, groups):
    """Put the images on the groups' image nodes. True when every node has its image."""
    files = texture_files(armature)
    if len(files) != len(TEXTURES):
        return False
    ready = True
    for name, _folder, targets in TEXTURES:
        for group_name, node_names in targets.items():
            for node_name in node_names:
                node = groups[group_name].nodes.get(node_name)
                if node is None:
                    ready = False
                    continue
                if node.image is None:
                    image = textures.load_image(files[name])
                    if image is None:
                        ready = False
                        continue
                    textures.set_colorspace(image, NON_COLOR)
                    textures.set_alpha_mode(image, "CHANNEL_PACKED")
                    node.image = image
    return ready


def state(armature):
    try:
        return dict(json.loads(armature.get(STORED, "{}")))
    except (TypeError, ValueError):
        return {}


def keep(armature, key, value):
    kept = state(armature)
    kept[key] = value
    armature[STORED] = json.dumps(kept)


def _source(socket):
    """(node name, output identifier) of what feeds an input socket, or None."""
    return (socket.links[0].from_node.name, socket.links[0].from_socket.identifier) if socket.is_linked else None


def _value(socket):
    value = socket.default_value
    return list(value) if hasattr(value, "__len__") else value


def _first_object(armature, material):
    for obj in bpy.data.objects:
        if obj.type == "MESH" and obj.parent == armature and material.name in [s.material.name for s in obj.material_slots if s.material]:
            return obj
    return None


def _new(tree, kind, name, x, y):
    node = tree.nodes.new(kind)
    node.name = node.label = name
    node.location = (x, y)
    return node


def _in_frame(frame, node, dx, dy):
    node.parent = frame
    node.location = (dx, dy)


def _link_skin(tree, host, pre, first_generation):
    """Skin inside a body material: the per-pixel mask the shader itself uses, read from the same type mask texture.
    First generation: the texture's red above 0.9. Second generation: the region range (SkinMin..SkinMax) of the texture's alpha,
    or of the region map when the shader has it switched on. Returns True when the second-generation per-pixel mask is fully linked."""
    def feed(host_name, pre_name):
        socket = host.inputs.get(host_name)
        if socket is not None and socket.is_linked:
            tree.links.new(socket.links[0].from_socket, pre.inputs[pre_name])
            return True
        return False
    if first_generation:
        feed("Type Mask (_ID)", "Skin Type Mask")
        return False
    if feed("Type Mask Alpha (_ID)", "Skin Type Alpha"):
        for host_name, pre_name in (("SkinMin", "Skin Region Min"), ("SkinMax", "Skin Region Max")):
            socket = host.inputs.get(host_name)
            if socket is None:
                continue
            if socket.is_linked:
                tree.links.new(socket.links[0].from_socket, pre.inputs[pre_name])
            else:
                pre.inputs[pre_name].default_value = socket.default_value
        pre.inputs["Use Region Skin"].default_value = True
        # with the region map switched on the body shader takes the region from the region map instead of the type mask alpha
        use = host.inputs.get("UseRegionID")
        needs_map = use is not None and (use.is_linked or bool(use.default_value))
        mapped = feed("RegionIDTex (_RGID)", "Skin Region Map")
        if mapped:
            if use is not None and use.is_linked:
                tree.links.new(use.links[0].from_socket, pre.inputs["Use Region Map"])
            elif use is not None:
                pre.inputs["Use Region Map"].default_value = bool(use.default_value)
        # the mask is complete when everything the shader reads for its region is linked
        return mapped or not needs_map
    return False


def _props(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data[0].get("Properties") if data and isinstance(data, list) and isinstance(data[0], dict) else None


def _merged(props, root, depth=0):
    """({scalar name: value}, {static switch name: bool}) of a material instance with its parent chain under it."""
    scalars, switches = {}, {}
    parent = (props.get("Parent") or {}).get("ObjectPath", "")
    if depth < 4 and root is not None and parent.startswith("Client/"):
        up = _props(Path(root) / (parent.rsplit(".", 1)[0] + ".json"))
        if up is not None:
            scalars, switches = _merged(up, root, depth + 1)
    for item in props.get("ScalarParameterValues") or []:
        scalars[item["ParameterInfo"]["Name"]] = item["ParameterValue"]
    for item in (props.get("StaticParameters") or {}).get("StaticSwitchParameters") or []:
        switches[item["ParameterInfo"]["Name"]] = bool(item.get("Value"))
    return scalars, switches


def part_values(dark, refl, slot):
    """The per-part strengths of the second group, from the part's two wet material instances (merged with their parents).
    A name the instances do not carry keeps the cloth value, so an empty pair gives the group's own defaults."""
    def get(table, name, default):
        return float(table.get(name, default))
    k = "%02d_" % slot
    wet_flow = get(dark, k + "DarkFlow_Int", 3.0)
    side, up = get(dark, k + "DarkDrop_Side_Int", 0.5), get(dark, k + "DarkDrop_Up_Int", 0.3)
    top_int, top_range = get(dark, "DarkDrop_TopClip_Range_Int", 0.65), get(dark, "DarkDrop_TopClip_Range", -0.45)
    r_side, r_up = get(refl, k + "Drop_Side_Int", 2.0), get(refl, k + "Drop_Up_Int", 1.0)
    r_top_int, r_top_range = get(refl, "Drop_TopClip-Range_Int", 0.65), get(refl, "Drop_TopClip-Range", 0.0)
    light, shadow = get(refl, "Proc_Drop_Light_Int", 3.0), get(refl, "Proc_Drop_Shadow_Int", 3.0)
    return {"Darken Weight Scale": 1.0 - wet_flow, "Side Edge Min": get(dark, "DarkFlow_ClipMax", 0.7),
            "Drop Side Gain": up - side, "Drop Side Base": side,
            "Top Drops Darken Gain": top_int, "Top Drops Darken Offset": top_range * top_int,
            "Proc Dark Gain": 1.0 - 0.2 * side, "Drop Fade Min": get(dark, "DarkDrop_FadeMin", 0.5),
            "Flow High Scale": get(refl, k + "FlowHigh_Int", 5.0), "Flow Base Scale": get(refl, k + "FlowBase_Int", 8.0),
            "Glint Gain": r_up - r_side, "Glint Base": r_side,
            "Top Drops Reflect Gain": r_top_int, "Top Drops Reflect Offset": r_top_range * r_top_int,
            "Spark Gap Base": shadow, "Spark Gap Toon": light - shadow,
            "Side Drop Tile Size": get(dark, "DarkDrop_Side_Tiling", 12.0)}


def wet_instances(armature, material):
    """(dark values, reflect values, clip switch on, slot) read from the part's wet material instances in the export, or None."""
    root = export_root(armature)
    model = str(armature.get("ww_model", "")) if armature is not None else ""
    name = str(part_name(material))
    if root is None or not model:
        return None
    folder = Path(model).parent / "Wet"
    stem = name if name.startswith("MI_") else "MI_" + name
    dark_path, refl_path = folder / (stem + "_Darken.json"), folder / (stem + "_Reflect.json")
    dark_props, refl_props = _props(dark_path), _props(refl_path)
    if dark_props is None or refl_props is None:
        return None
    dark, dark_switches = _merged(dark_props, root)
    refl, _refl_switches = _merged(refl_props, root)
    own = [item["ParameterInfo"]["Name"] for item in dark_props.get("ScalarParameterValues") or []]
    slot = 4 if routing.part_kind(name) == "Face" or any(n.startswith("04_") for n in own) else 0
    return dark, refl, bool(dark_switches.get("Use_TypeMask_R_Clip")), slot


def face_rim(armature):
    """The face-rim switch: on = parts whose wet look the game cuts with the type mask keep that cut (rim only)."""
    return bool(state(armature).get("face_rim", True))


def _clip_wanted(armature, material):
    """The part's wet look is cut by the type mask's red channel."""
    found = wet_instances(armature, material)
    if found is None:
        return routing.part_kind(part_name(material)) in ("Face", "Hair")
    return found[2]


# First-generation faces, and second-generation faces of characters without their own wet settings, can have no rim mask (their face map
# is 1 over the whole face). The female characters share one face layout, so the red channel of a second-generation female face map
# (about 0 over the face, 1 at its rim) is read on their UV.
RIM_MASKS = ("Client/Content/Aki/Character/Role/FemaleM/Qianxia/R2T1QianXiaMd20011/Model/T_R2T1QianXiaMd20011Face_ID.png",
             "Client/Content/Aki/Character/Role/FemaleM/LinNai/R2T1LinnaeaMd20011/Model/T_R2T1LinnaeaMd20011Face_FTM.png")
RIM_NODE = "Wet Rim Mask"


def _no_cut_area(material):
    """The part's own type mask has no cut in its red channel: the red is high nearly everywhere, so it would leave the whole face wet."""
    socket = host_node(material).inputs.get("Type Mask (_ID)")
    node = socket.links[0].from_node if socket is not None and socket.is_linked else None
    image = getattr(node, "image", None)
    if image is None or not image.size[0] or not image.size[1]:
        return False
    buffer = numpy.empty(image.size[0] * image.size[1] * 4, dtype=numpy.float32)
    image.pixels.foreach_get(buffer)
    return float((buffer[0::4] < 0.2).mean()) < 0.25


def rim_mask_file(armature, material):
    """The shared female face rim map for a female character's face that has no rim map of its own (any first-generation face, or a
    second-generation face whose own mask has no cut), else None."""
    host = host_node(material)
    if routing.part_kind(part_name(material)) != "Face":
        return None
    model = str(armature.get("ww_model", "")) if armature is not None else ""
    root = export_root(armature)
    if root is None or not any(part.startswith("female") for part in Path(model).as_posix().lower().split("/")):
        return None
    if not is_v1(host) and not _no_cut_area(material):
        return None
    for name in RIM_MASKS:
        path = Path(root) / name
        if path.is_file():
            return path
    return None


def _set_clip(material, armature, on):
    """Link (on) or unlink (off) the cut to the second group's clip: the type mask's red channel, or for a first-generation female face the
    shared face rim map; off leaves the clip at 1."""
    tree = material.node_tree
    _pre, post = nodes_of(material)
    host = host_node(material)
    if post is None or host is None or post.inputs.get("Wet Clip") is None:
        return
    for link in list(post.inputs["Wet Clip"].links):
        tree.links.remove(link)
    post.inputs["Wet Clip"].default_value = 1.0
    split, rim_node = tree.nodes.get("Wet Clip Red"), tree.nodes.get(RIM_NODE)
    source = None
    rim = rim_mask_file(armature, material) if on and _clip_wanted(armature, material) else None
    frame = tree.nodes.get(FRAME)
    if rim is not None:
        image = textures.load_image(rim)
        if image is not None:
            textures.set_colorspace(image, NON_COLOR)
            if rim_node is None:
                rim_node = _new(tree, "ShaderNodeTexImage", RIM_NODE, 150, -300)
                if frame is not None:
                    _in_frame(frame, rim_node, 150, -300)
            rim_node.image = image
            rim_node.interpolation = "Linear"
            uv = tree.nodes.get("Wet UV")
            if uv is not None:
                for link in list(rim_node.inputs["Vector"].links):
                    tree.links.remove(link)
                tree.links.new(uv.outputs["UV"], rim_node.inputs["Vector"])
            source = rim_node.outputs["Color"]
    if source is None:
        if rim_node is not None:
            tree.nodes.remove(rim_node)
        socket = host.inputs.get("Type Mask (_ID)")
        if on and _clip_wanted(armature, material) and socket is not None and socket.is_linked:
            source = socket.links[0].from_socket
    if source is not None:
        if split is None:
            split = _new(tree, "ShaderNodeSeparateColor", "Wet Clip Red", 350, -300)
            split.mode = "RGB"
            if frame is not None:
                _in_frame(frame, split, 350, -300)
        for link in list(split.inputs["Color"].links):
            tree.links.remove(link)
        tree.links.new(source, split.inputs["Color"])
        tree.links.new(split.outputs["Red"], post.inputs["Wet Clip"])
    else:
        if split is not None:
            tree.nodes.remove(split)
        rim_node = tree.nodes.get(RIM_NODE)
        if rim_node is not None:
            tree.nodes.remove(rim_node)


def set_face_rim(armature, value):
    """Switch the rim-only cut on or off on every material that already carries the look, and keep the choice for the next insert."""
    keep(armature, "face_rim", bool(value))
    for material in materials_of(armature):
        if PRE_NODE in material.node_tree.nodes:
            _set_clip(material, armature, bool(value))


def _link_part(tree, frame, host, post, armature, material):
    """The part's own strengths into the second group, and the clip: the type mask's red channel where the part's wet look is cut by it."""
    found = wet_instances(armature, material)
    if found is not None:
        dark, refl, _clip, slot = found
        for key, value in part_values(dark, refl, slot).items():
            post.inputs[key].default_value = value
    _set_clip(material, armature, face_rim(armature))


def insert(armature, material, groups):
    """Put Pre and Post into one material; the undo record goes on the material first."""
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    host = host_node(material)
    if PRE_NODE in nodes:
        return True
    light_group = None
    if host.outputs.get("Light Direction") is None:
        light_group = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == LIGHT_GROUP), None)
        if light_group is None:
            return False
    main_tex, scene_time, scene_colors = nodes.get("MainTex"), nodes.get("Scene Time"), None
    translucency = None
    for node in nodes:
        if node.type == "GROUP" and node.node_tree is not None:
            base = naming.strip_suffix(node.node_tree.name)
            if base == "WW_SceneColors":
                scene_colors = node
            elif base == "NG_Translucency":
                translucency = node
    if main_tex is None or translucency is None or host.inputs.get(MAIN) is None:
        return False
    # what feeds the translucency group's Color: the shader's Final, or an effect node that sits behind it (sparkle, star)
    before_source = _source(translucency.inputs["Color"]) or (host.name, host.outputs["Final"].identifier)
    final = nodes[before_source[0]].outputs[before_source[1]]
    record = {"main": _source(host.inputs[MAIN]), "values": {}, "links": {}, "color": before_source}
    slots = [name for name in SLOTS if host.inputs.get(name) is not None]
    for name in slots:
        socket = host.inputs[name]
        record["values"][name] = _value(socket)
        record["links"][name] = _source(socket)
    first_generation = is_v1(host)
    nmap = _source(host.inputs[NMAP]) if first_generation and host.inputs.get(NMAP) is not None else None
    nmap_alpha = _source(host.inputs[NMAP_ALPHA]) if first_generation and host.inputs.get(NMAP_ALPHA) is not None else None
    if nmap is not None:
        record["nmap"] = nmap
    if nmap_alpha is not None:
        record["nmap_alpha"] = nmap_alpha
    material[UNDO] = json.dumps(record)
    # one frame under the shader node holds everything inserted; the nodes sit in one row, left to right
    height = host.dimensions.y if host.dimensions.y > 0 else 3200.0
    frame = _new(tree, "NodeFrame", FRAME, host.location.x - 1200, host.location.y - height - 300)
    frame.label = FRAME
    pre = _new(tree, "ShaderNodeGroup", PRE_NODE, 0, 0)
    pre.node_tree = groups[PRE]
    post = _new(tree, "ShaderNodeGroup", POST_NODE, 700, 0)
    post.node_tree = groups[POST]
    obj = _first_object(armature, material)
    uv_names = [layer.name for layer in obj.data.uv_layers] if obj is not None else []
    uv0 = _new(tree, "ShaderNodeUVMap", "Wet UV", -300, 0)
    if uv_names:
        uv0.uv_map = uv_names[0]
    _in_frame(frame, uv0, -300, 0)
    if len(uv_names) >= 4:
        uv3 = _new(tree, "ShaderNodeUVMap", "Wet UV3", -300, -200)
        uv3.uv_map = uv_names[3]
        _in_frame(frame, uv3, -300, -200)
        links.new(uv3.outputs["UV"], pre.inputs["Baked Height UV"])
        pre.inputs["Use Baked Height"].default_value = True
    _in_frame(frame, pre, 0, 0)
    _in_frame(frame, post, 700, 0)
    # the first group
    links.new(main_tex.outputs["Color"], pre.inputs["Base Color"])
    links.new(uv0.outputs["UV"], pre.inputs["UV"])
    translucent = host.inputs.get("UseTranslucentCloth")
    if translucent is not None and translucent.default_value:
        links.new(main_tex.outputs["Alpha"], pre.inputs["Opacity"])
    mask_linked = _link_skin(tree, host, pre, first_generation)
    # a face counts as skin everywhere only when the per-pixel mask is not available: with it the lashes, brows and mouth keep the plain values
    is_face = routing.part_kind(part_name(material)) == "Face"
    pre.inputs["Skin Mask"].default_value = 1.0 if is_face and not mask_linked else 0.0
    if is_face:
        lightness = FACE_SKIN_LIGHTNESS.get(character_key(armature))
        if lightness is not None:
            pre.inputs["WetSkin_Lightness"].default_value = lightness
    for name in slots:
        src = record["links"][name]
        if src is not None:
            links.new(nodes[src[0]].outputs[src[1]], pre.inputs[name])
        else:
            pre.inputs[name].default_value = host.inputs[name].default_value
        for link in list(host.inputs[name].links):
            links.remove(link)
        links.new(pre.outputs[name], host.inputs[name])
    # the first-generation shader keeps metal in the normal map's blue and roughness in its alpha: they pass through the first group
    for key, socket_name, pre_in, pre_out in (("nmap", NMAP, "Normal Map", "Normal Map"), ("nmap_alpha", NMAP_ALPHA, "Normal Map Alpha", "Normal Map Alpha")):
        src = record.get(key)
        if src is not None:
            links.new(nodes[src[0]].outputs[src[1]], pre.inputs[pre_in])
            for link in list(host.inputs[socket_name].links):
                links.remove(link)
            links.new(pre.outputs[pre_out], host.inputs[socket_name])
    for link in list(host.inputs[MAIN].links):
        links.remove(link)
    links.new(pre.outputs["Base Color"], host.inputs[MAIN])
    # the second group
    links.new(final, post.inputs["Color"])
    for link in list(translucency.inputs["Color"].links):
        links.remove(link)
    links.new(post.outputs["Color"], translucency.inputs["Color"])
    links.new(pre.outputs["Wet Amount"], post.inputs["Wet Amount"])
    links.new(pre.outputs["Front Direction"], post.inputs["Front Direction"])
    links.new(pre.outputs["Feet Level"], post.inputs["Wet From Feet"])
    links.new(pre.outputs["UV"], post.inputs["UV"])
    links.new(pre.outputs["Height"], post.inputs["Height"])
    _link_part(tree, frame, host, post, armature, material)
    if scene_time is None:
        scene_time = _new(tree, "GeometryNodeInputSceneTime", "Scene Time", host.location.x + 100, host.location.y - height - 300)
    links.new(scene_time.outputs["Seconds"], post.inputs["Time"])
    links.new(main_tex.outputs["Color"], post.inputs["Main Color"])
    links.new(main_tex.outputs["Alpha"], post.inputs["Main Color Alpha"])
    if host.outputs.get("Light Direction") is not None:
        links.new(host.outputs["Light Direction"], post.inputs["Light Direction"])
    else:
        # an older shader file without the Light Direction output on the first-generation shader: the light group, fed the same pitch, gives the same vector
        print("Wet: light direction taken from the light group (the shader file has no Light Direction output on this shader)")
        light = _new(tree, "ShaderNodeGroup", "Wet Light", -300, -450)
        light.node_tree = light_group
        _in_frame(frame, light, -300, -450)
        pitch = host.inputs.get("LightOffset_Pitch")
        if pitch is not None:
            if pitch.is_linked:
                links.new(pitch.links[0].from_socket, light.inputs["LightOffset_Pitch"])
            else:
                light.inputs["LightOffset_Pitch"].default_value = pitch.default_value
        links.new(light.outputs["Light Direction"], post.inputs["Light Direction"])
    if scene_colors is not None:
        links.new(scene_colors.outputs["Shadow Color"], post.inputs["Shadow Color"])
        links.new(scene_colors.outputs["Light Color"], post.inputs["Light Color"])
    if bpy.context.scene.get(DAY_ATTRIBUTE) is not None:
        day = _new(tree, "ShaderNodeAttribute", "Wet Day Attr", 400, -450)
        day.attribute_type, day.attribute_name = "VIEW_LAYER", DAY_ATTRIBUTE
        _in_frame(frame, day, 400, -450)
        links.new(day.outputs["Fac"], post.inputs["Day Factor"])
    pre.inputs[USE].default_value = True
    return True


def remove(material):
    """Take the layer out and put back the links and the ten values."""
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    host = host_node(material)
    pre, _post = nodes_of(material)
    if pre is None:
        return
    try:
        record = json.loads(material.get(UNDO, "{}"))
    except ValueError:
        record = {}
    for socket in (AMOUNT, DARK):
        try:
            tree.driver_remove('nodes["%s"].inputs["%s"].default_value' % (PRE_NODE, socket))
        except (TypeError, RuntimeError, KeyError):
            pass
    if record:
        for link in list(host.inputs[MAIN].links):
            links.remove(link)
        src = record["main"]
        if src is not None:
            links.new(nodes[src[0]].outputs[src[1]], host.inputs[MAIN])
        for name in record["values"]:
            for link in list(host.inputs[name].links):
                links.remove(link)
            src = record["links"][name]
            if src is not None:
                links.new(nodes[src[0]].outputs[src[1]], host.inputs[name])
            host.inputs[name].default_value = record["values"][name]
        for key, socket_name in (("nmap", NMAP), ("nmap_alpha", NMAP_ALPHA)):
            src = record.get(key)
            if src is not None and host.inputs.get(socket_name) is not None:
                for link in list(host.inputs[socket_name].links):
                    links.remove(link)
                links.new(nodes[src[0]].outputs[src[1]], host.inputs[socket_name])
        for node in nodes:
            if node.type == "GROUP" and node.node_tree is not None and naming.strip_suffix(node.node_tree.name) == "NG_Translucency":
                for link in list(node.inputs["Color"].links):
                    links.remove(link)
                src = record["color"]
                links.new(nodes[src[0]].outputs[src[1]], node.inputs["Color"])
    for name in HELPERS + (PRE_NODE, POST_NODE, FRAME):
        node = nodes.get(name)
        if node is not None:
            nodes.remove(node)
    if UNDO in material:
        del material[UNDO]


def old_layout(material):
    """The look sits in the material the way an earlier version put it (the second group still has the separate position socket)."""
    _pre, post = nodes_of(material)
    return post is not None and post.inputs.get("Rest Position") is not None


def ensure_drivers(armature):
    """The Wet and Wet Darkness inputs follow the armature's Wetness and Wet Darkness properties, so keying a slider animates the look."""
    for material in materials_of(armature):
        pre, _post = nodes_of(material)
        if pre is None:
            continue
        tree = material.node_tree
        for socket, prop, name in ((AMOUNT, AMOUNT_PROPERTY, "wetness"), (DARK, DARK_PROPERTY, "darkness")):
            if pre.inputs.get(socket) is None:
                continue
            path = 'nodes["%s"].inputs["%s"].default_value' % (PRE_NODE, socket)
            try:
                tree.driver_remove(path)
            except (TypeError, RuntimeError, KeyError):
                pass
            driver = tree.driver_add(path).driver
            driver.type = "AVERAGE"
            variable = driver.variables.new()
            variable.name = name
            variable.type = "SINGLE_PROP"
            target = variable.targets[0]
            target.id_type = "OBJECT"
            target.id = armature
            target.data_path = prop


def _rest_flag(armature, on):
    flags = state(armature).get("rest", {})
    for obj in bpy.data.objects:
        if obj.type == "MESH" and obj.parent == armature and hasattr(obj, "add_rest_position_attribute"):
            if on:
                flags.setdefault(obj.name, bool(obj.add_rest_position_attribute))
                obj.add_rest_position_attribute = True
            elif obj.name in flags:
                obj.add_rest_position_attribute = flags.pop(obj.name)
    keep(armature, "rest", flags)


def _pres(armature):
    return [nodes_of(m)[0] for m in materials_of(armature)]


def is_on(armature):
    pres = _pres(armature)
    return bool(pres) and all(pre is not None and pre.inputs[USE].default_value for pre in pres)


def follows_rain(armature):
    pres = [pre for pre in _pres(armature) if pre is not None]
    return bool(pres) and all(pre.inputs[FOLLOW].default_value for pre in pres)


def set_follow(armature, value):
    for pre in _pres(armature):
        if pre is not None:
            pre.inputs[FOLLOW].default_value = bool(value)
    keep(armature, "follow", bool(value))


def set_on(armature, value):
    """Turn the look on or off. On needs the four textures and the compendium groups; without them nothing changes."""
    if not value:
        for material in materials_of(armature):
            remove(material)
        _rest_flag(armature, False)
        keep(armature, "on", False)
        return False
    if not applies(armature):
        return False
    if not textures_available(armature):
        print("Wet: the wet textures were not found in the export folder; the look stays off")
        return False
    groups = compendium_groups()
    if groups is None:
        print("Wet: the wet groups are not in the effect compendium; install them first. The look stays off")
        return False
    if not load_textures(armature, groups):
        print("Wet: a wet texture could not be loaded; the look stays off")
        return False
    done = [insert(armature, material, groups) for material in materials_of(armature)]
    if not all(done):
        print("Wet: a material does not have the expected nodes; the look was not put on it")
    for pre in _pres(armature):
        if pre is not None:
            pre.inputs[USE].default_value = True
            pre.inputs[FOLLOW].default_value = bool(state(armature).get("follow"))
    _rest_flag(armature, True)
    ensure_drivers(armature)
    keep(armature, "on", True)
    return is_on(armature)


def reapply(armature):
    """After a material swap or refill: the panel's values again. A material the look was put on by an earlier version is moved to today's layout."""
    if armature is None or STORED not in armature:
        return
    old = [m for m in materials_of(armature) if old_layout(m)]
    if old and state(armature).get("on"):
        for material in old:
            remove(material)
        set_on(armature, True)
        return
    if state(armature).get("on") and not is_on(armature):
        set_on(armature, True)
