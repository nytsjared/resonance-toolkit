"""Placing and removing a floor trail (`M_Effect_CurveTrailDecal`): the ribbon a character's skates draw on the floor.

Per socket the placement makes one trail object, an empty mesh with the `GN_CurveTrailDecal` modifier that records the
socket's path in a simulation and draws it as a ribbon, and, for a bone socket, one anchor Empty parented to that bone
at its head, which the modifier follows (moving the Empty moves the trail). An Object anchor is used as it is. All
trails of one material instance share one material copy `WW_CurveTrailDecal__<MI>`, filled from the material
instance chain over the master's defaults, with its images from the export.

`Lift`: the socket sits above the floor (a skate's socket is at the wheel's axle). The placement measures, in the rest
pose, the socket's height above the lowest character vertex within the contact radius (x / y) of it and lowers the
ribbon by that much, so it lies `target_m` above the floor. The floor drop stays in the modifier, world-down, so an
offset the user gives the Empty is kept.

`Emit` is keyed constant from the move's notify windows (`curvetrail_moves`) or the Start / End frames.

Everything placed carries the armature's name (`OWNER`); the trail objects also the DataAsset (`DATA_ASSET`) and the
socket (`SOCKET`), the anchors their bone (`ANCHOR`), the material copies their material instance (`MI`). Placing again
replaces the character's trail of that DataAsset on that socket and keeps its anchor. Nothing here saves the file.
"""

import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from ..core import json_read, naming, package
from ..shading import textures
from . import curvetrail_moves, effect_sources

MASTER = "M_Effect_CurveTrailDecal"
OWNER = "ww_curvetrail_owner"
DATA_ASSET = "ww_curvetrail"
SOCKET = "ww_curvetrail_socket"
ANCHOR = "ww_curvetrail_anchor"
MI = "ww_curvetrail_mi"
CATEGORY = "effect"
CONTENT = ("Client", "Content", "Aki")

# The Socket menu.
BOTH, LEFT, RIGHT, BONE, OBJECT = "BOTH", "LEFT", "RIGHT", "BONE", "OBJECT"
CUSTOM = "CUSTOM"
# A texture read only when its permutation switch is on (off: the node stays empty and the group ignores it).
TEXTURE_SWITCH = {"Mask": "UseMaskTex"}


class TrailError(Exception):
    """A precondition the placement cannot go on without; the message says what to change."""


@dataclass
class Settings:
    """One placement. A value left at None takes the DataAsset's or the row's."""

    data_asset: str
    socket: str = BOTH
    bone: str = None                    # Bone...: the bone of the character's armature
    anchor_object: object = None        # Object...: used as the anchor
    move: str = CUSTOM                  # a move of `curvetrail_moves`, or CUSTOM
    move_start: int = None              # the frame the move starts (None: the scene's start)
    start: int = 1                      # CUSTOM: the first frame Emit is on
    end: int = 60                       # CUSTOM: the last frame Emit is on
    lifetime: float = None              # seconds; None: the DataAsset's CurveLifeTime
    character: str = None               # the objects' name prefix
    compendium: str = None
    content_root: str = None            # the export's `Client/Content/Aki` folder


# ---------------------------------------------------------------------- data

def row():
    block = ((effect_sources.master_map().get("masters") or {}).get(MASTER) or {}).get("curve_trail")
    if not block:
        raise TrailError("the master row %s in master_map.json has no curve_trail field" % MASTER)
    return block


def export_root_of(content_root):
    """The folder holding `Client`, from the `Client/Content/Aki` folder."""
    return Path(content_root).parents[len(CONTENT) - 1]


def character_folder(model_path):
    """The character's folder in the export: the one above its model folders."""
    model_path = Path(model_path)
    return model_path.parents[2] if model_path.parent.name.lower() == "model" else model_path.parents[1]


def _data_asset_dir(content_root):
    return Path(content_root).joinpath(*row().get("data_asset_dir", "Effect/DataAsset/CurveTrailDecal").split("/"))


# The panel's menus ask for the DataAssets on every redraw, so the export is read once and kept here (the export does
# not change while Blender runs; `clear_cache` drops it, e.g. after a new export).
_DA_INDEX = {}      # DataAsset folder -> {name: first JSON path (sorted)}
_DA_PROPS = {}      # JSON path -> properties
_DA_NAMES = {}      # (content root, model path) -> sorted names


def clear_cache():
    """Forget the export reads (DataAsset folder index, DataAsset properties, the per-character lists, the moves)."""
    _DA_INDEX.clear()
    _DA_PROPS.clear()
    _DA_NAMES.clear()
    curvetrail_moves.clear_cache()


def _da_index(content_root):
    top = _data_asset_dir(content_root)
    key = str(top)
    index = _DA_INDEX.get(key)
    if index is None:
        index = {}
        if top.is_dir():
            for path in sorted(top.rglob("*.json")):
                index.setdefault(path.stem, path)
        _DA_INDEX[key] = index
    return index


def data_asset_file(content_root, name):
    """The DataAsset's JSON in the export, or None."""
    return _da_index(content_root).get(name)


def read_data_asset(path):
    """The DataAsset's properties: {Material (path as written), CurveLifeTime, SpawnThreshold, ...}."""
    key = str(path)
    if key in _DA_PROPS:
        return _DA_PROPS[key]
    data = json_read.load(path)
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)), None) \
        if isinstance(data, list) else None
    if entry is None:
        raise TrailError("%s holds no properties" % Path(path).name)
    _DA_PROPS[key] = entry["Properties"]
    return entry["Properties"]


def data_assets_for(content_root, model_path):
    """The trail DataAssets the character's export has: those in the DataAsset folder named after its model, and
    those its moves play. Sorted names."""
    if content_root is None or model_path is None:
        return []
    key = (str(content_root), str(model_path))
    if key in _DA_NAMES:
        return list(_DA_NAMES[key])
    model_path = Path(model_path)
    names = set()
    top = _data_asset_dir(content_root)
    for folder in {model_path.stem, model_path.parent.parent.name, model_path.parent.name}:
        if folder and (top / folder).is_dir():
            names |= {p.stem for p in (top / folder).glob("*.json")}
    for move in moves_of(model_path).values():
        names |= set(curvetrail_moves.data_assets(move))
    _DA_NAMES[key] = sorted(n for n in names if data_asset_file(content_root, n) is not None)
    return list(_DA_NAMES[key])


def moves_of(model_path):
    """{move name: move} of the character's animations in the export ({} without a model)."""
    if model_path is None:
        return {}
    folder = character_folder(model_path)
    return curvetrail_moves.scan(folder) if folder.is_dir() else {}


def mi_leaf(name):
    return name.replace("MI_Trans_CurveTrailDecal_", "").replace("MI_", "")


# ---------------------------------------------------------------------- the compendium

def ensure_items(block, compendium, report):
    """The trail's groups and template, appended from the compendium when the file lacks them. A dependency already in
    the file arrives as NAME.001 and is folded onto the one here."""
    items, materials = block["append"], set(block.get("append_materials") or ())

    def present(name):
        return (bpy.data.materials if name in materials else bpy.data.node_groups).get(name) is not None

    missing = [n for n in items if not present(n)]
    if not missing:
        return
    if not compendium or not os.path.isfile(str(compendium)):
        raise TrailError("%s are not in this file and the effect compendium was not found (%s): choose it under "
                         "Paths" % (", ".join(missing), compendium or "not set"))
    before = {"g": set(g.name for g in bpy.data.node_groups), "m": set(m.name for m in bpy.data.materials)}
    with bpy.data.libraries.load(str(compendium), link=False) as (src, dst):
        for n in missing:
            pool, target = (src.materials, dst.materials) if n in materials else (src.node_groups, dst.node_groups)
            if n not in pool:
                raise TrailError("%s is not in the compendium: %s" % (n, package.OLDER_COMPENDIUM))
            target.append(n)
    for coll, key in ((bpy.data.node_groups, "g"), (bpy.data.materials, "m")):
        for it in list(coll):
            if it.name in before[key]:
                continue
            found = re.match(r"^(.*)\.\d{3}$", it.name)
            if found and found.group(1) in before[key] and found.group(1) not in missing:
                it.user_remap(coll[found.group(1)])
                coll.remove(it)
    report.note("trail: appended from the compendium: %s" % ", ".join(missing))
    for n in missing:
        if not present(n):
            raise TrailError("the append did not bring " + n)


# ---------------------------------------------------------------------- the material copy

def merged_values(block, chain):
    """{parameter: value} of the material instance chain over the row's master defaults; colours as 4-tuples."""
    values = {}
    for name, (value, _label) in (block.get("defaults") or {}).items():
        values[name] = tuple(float(v) for v in value) if isinstance(value, list) else float(value)
    values.update(chain["scalars"])
    values.update(chain["colors"])
    return values


def _put(socket, value):
    """One group input from a scalar or a colour; False when the shapes do not fit."""
    kind = socket.type
    if kind == "BOOLEAN":
        socket.default_value = bool(value)
    elif kind in ("VALUE", "INT"):
        if isinstance(value, tuple):
            return False
        socket.default_value = value
    elif kind == "VECTOR":
        if not isinstance(value, tuple):
            return False
        socket.default_value = value[:3]
    elif kind == "RGBA":
        if not isinstance(value, tuple):
            return False
        socket.default_value = tuple(value[:3]) + (1.0,)
    else:
        return False
    return True


def write_inputs(node, values, report, where):
    """Every unlinked input of `node` whose name is a parameter, or `<parameter> A` for a vector's fourth value."""
    for socket in node.inputs:
        if socket.is_linked or not socket.enabled:
            continue
        name = socket.name
        if name in values:
            value = values[name]
        elif name.endswith(" A") and isinstance(values.get(name[:-2]), tuple):
            value = float(values[name[:-2]][3])
        else:
            continue
        if not _put(socket, value):
            report.warn(CATEGORY, "%s: %s.%s does not take %r; the template's value stays"
                        % (where, node.name, name, value))


def load_texture(written, export_root, colorspace, report, where):
    path = json_read.resolve_texture(written, export_root)
    image = textures.load_image(path, report) if path is not None else None
    if image is None:
        report.warn(CATEGORY, "%s: texture %s not found in the export; its node stays empty" % (where, written))
        return None
    textures.set_colorspace(image, colorspace)
    textures.set_alpha_mode(image, row().get("alpha_mode", textures.ALPHA_MODE))
    return image


def template_name():
    return effect_sources.master_map()["masters"][MASTER]["template"]


def material_copy(block, mi_path, chain, export_root, report):
    """The copy `WW_CurveTrailDecal__<MI>` for one material instance, `chain` its merged JSON chain; one already in
    the file is reused."""
    leaf = Path(mi_path).stem
    name = block["copy_name"].format(mi=mi_leaf(leaf))
    found = bpy.data.materials.get(name)
    if found is not None and found.get(MI) == leaf:
        return found
    template = bpy.data.materials[template_name()]
    material = template.copy()
    material.name = name
    material.use_fake_user = False
    material[MI] = leaf
    nodes = material.node_tree.nodes
    values = merged_values(block, chain)
    # The map's defaults; the scene light is linked to the scene's colours below.
    values.update({k: tuple(v) if isinstance(v, list) else v for k, v in effect_sources.default_values().items()})
    from ..shading import scene_colors
    scene_colors.wire_tree(material.node_tree)
    switches = {}
    for parameter, (input_name, default) in (block.get("statics") or {}).items():
        switches[input_name] = bool(chain["switches"].get(parameter, default))
    for node_name in block["nodes"]:
        node = nodes.get(node_name)
        if node is None:
            raise TrailError("the template %s has no node %s" % (template.name, node_name))
        write_inputs(node, dict(values, **switches), report, name)
    for parameter, spec in block["textures"].items():
        node_names, colorspace = spec[:-1], spec[-1]
        switch = TEXTURE_SWITCH.get(parameter)
        if switch is not None and not switches.get(switch, True):
            continue                       # the permutation has no sampler for it
        written = chain["textures"].get(parameter)
        if not written:
            report.note("%s: %s is not set in the chain; its node stays empty" % (name, parameter))
            continue
        image = load_texture(written, export_root, colorspace, report, name)
        if image is None:
            continue
        for node_name in node_names:
            nodes[node_name].image = image
        quad = block.get("mask_quad") or {}
        if quad.get("size_from") == parameter and image.size[0] and image.size[1]:
            nodes[quad["node"]].inputs["Width"].default_value = float(image.size[0])
            nodes[quad["node"]].inputs["Height"].default_value = float(image.size[1])
    unbuilt = sorted(k for k in set(chain["scalars"]) | set(chain["colors"]) | set(chain["textures"])
                     if any(fnmatch.fnmatchcase(k, p) for p in block.get("warn_unbuilt") or ()))
    if unbuilt:
        report.note("%s: set in %s but not built: %s" % (name, leaf, ", ".join(unbuilt)))
    return material


# ---------------------------------------------------------------------- anchors and the floor offset

def character_meshes(armature):
    """The character's meshes: parented to the armature or deformed by it, none of the placed effects."""
    out = []
    for ob in bpy.data.objects:
        if ob.type != "MESH" or ob.get(OWNER) or ob.get("ww_afterimage_owner"):
            continue
        if ob.parent is armature or any(m.type == "ARMATURE" and m.object is armature for m in ob.modifiers):
            out.append(ob)
    return out


def floor_offset(armature, bone_name, radius, meshes):
    """(d, socket head z, floor z, vertices counted): the socket's height above the lowest character vertex within
    `radius` (x / y) of it, in the rest pose. The rest pose is the meshes' own coordinates, so the meshes' other
    modifiers (outline hulls and the like, which are not the floor contact) do not count."""
    head = armature.matrix_world @ armature.data.bones[bone_name].head_local
    lowest, count = None, 0
    for ob in meshes:
        n = len(ob.data.vertices)
        if not n:
            continue
        co = np.empty(n * 3, np.float64)
        ob.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mw = np.array(ob.matrix_world, np.float64)
        world = co @ mw[:3, :3].T + mw[:3, 3]
        near = np.hypot(world[:, 0] - head.x, world[:, 1] - head.y) <= radius
        if near.any():
            z = float(world[near, 2].min())
            lowest = z if lowest is None else min(lowest, z)
            count += int(near.sum())
    if lowest is None:
        raise TrailError("no character vertex within %.2f m of %s to measure the floor from" % (radius, bone_name))
    return head.z - lowest, head.z, lowest, count


def anchor_for(armature, bone_name, name, collection):
    """The armature's anchor Empty on `bone_name`: the one placed before (its offset kept), else a new one parented to
    the bone at its head."""
    for ob in bpy.data.objects:
        if ob.get(OWNER) == armature.name and ob.get(ANCHOR) == bone_name and ob.parent is armature:
            return ob
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "PLAIN_AXES"
    empty.empty_display_size = 0.05
    empty[OWNER] = armature.name
    empty[ANCHOR] = bone_name
    collection.objects.link(empty)
    empty.parent = armature
    empty.parent_type = "BONE"
    empty.parent_bone = bone_name
    # A bone child sits at the bone's tail; this inverse puts the Empty's origin on the head, its own transform zero.
    empty.matrix_parent_inverse = Matrix.Translation((0.0, -armature.data.bones[bone_name].length, 0.0))
    return empty


def collection_of(block, scene):
    name = block.get("collection", "WW_CurveTrails")
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
    if col.name not in scene.collection.children and col not in scene.collection.children_recursive:
        scene.collection.children.link(col)
    return col


# ---------------------------------------------------------------------- the trail object

def mod_input(md, name):
    for it in md.node_group.interface.items_tree:
        if it.item_type == "SOCKET" and it.in_out == "INPUT" and it.name == name:
            return getattr(md.properties.inputs, it.identifier)
    raise TrailError("%s has no input %r" % (md.node_group.name, name))


def fcurves_of(action):
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    return [fc for layer in action.layers for strip in layer.strips for bag in strip.channelbags
            for fc in bag.fcurves]


def key_emit(ob, md, keys, armature, data_asset):
    """`Emit` keyed at `keys` [(frame, on)], constant."""
    inp = mod_input(md, "Emit")
    for frame, on in keys:
        inp.value = bool(on)
        inp.keyframe_insert("value", frame=frame)
    action = ob.animation_data.action
    action[OWNER] = armature.name
    action[DATA_ASSET] = data_asset
    for fc in fcurves_of(action):
        for kp in fc.keyframe_points:
            kp.interpolation = "CONSTANT"


def sockets_of(settings, armature, block):
    """[(side, bone name or None, target object or None)] the placement makes a trail for."""
    pair = block["sockets"]
    if settings.socket in (BOTH, LEFT, RIGHT):
        sides = {BOTH: ("L", "R"), LEFT: ("L",), RIGHT: ("R",)}[settings.socket]
        missing = [pair[s] for s in sides if pair[s] not in armature.data.bones]
        if missing:
            raise TrailError("%s has no %s: choose Bone... or Object... under Socket"
                             % (naming.strip_suffix(armature.name), ", ".join(missing)))
        return [(s, pair[s], None) for s in sides]
    if settings.socket == BONE:
        if not settings.bone or settings.bone not in armature.data.bones:
            raise TrailError("choose a bone of %s" % naming.strip_suffix(armature.name))
        return [(settings.bone, settings.bone, None)]
    if settings.socket == OBJECT:
        if settings.anchor_object is None:
            raise TrailError("choose the anchor object")
        return [(naming.strip_suffix(settings.anchor_object.name), None, settings.anchor_object)]
    raise TrailError("unknown socket choice %r" % settings.socket)


def spans_for(scene, settings, bone, model_path):
    """The Emit windows of one trail: the move's notifies of the DataAsset on that socket (any socket for a bone or
    object other than the skates), or Start to End."""
    if settings.move and settings.move != CUSTOM:
        move = moves_of(model_path).get(settings.move)
        if move is None:
            raise TrailError("the move %s has no trail notify in the export" % settings.move)
        if settings.data_asset not in curvetrail_moves.data_assets(move):
            raise TrailError("the move %s plays %s, not %s" % (settings.move, ", ".join(
                curvetrail_moves.data_assets(move)), settings.data_asset))
        skate = bone in row()["sockets"].values()
        start = settings.move_start if settings.move_start is not None else scene.frame_start
        return curvetrail_moves.windows(move, settings.data_asset, bone if skate else None,
                                        scene.render.fps / scene.render.fps_base, start)
    if int(settings.end) < int(settings.start):
        raise TrailError("the End frame is before the Start frame")
    return [(int(settings.start), int(settings.end))]


def remove_objects(objects):
    """Trail objects, their meshes and their Emit actions; returns the count removed."""
    removed = 0
    for ob in list(objects):
        action = ob.animation_data.action if ob.animation_data else None
        me = ob.data if ob.type == "MESH" else None
        bpy.data.objects.remove(ob)
        removed += 1
        if me is not None and me.users == 0:
            bpy.data.meshes.remove(me)
            removed += 1
        if action is not None and action.users == 0:
            bpy.data.actions.remove(action)
            removed += 1
    return removed


def trails_of(armature, data_asset=None):
    return [o for o in bpy.data.objects if o.get(OWNER) == armature.name and o.get(DATA_ASSET)
            and (data_asset is None or o.get(DATA_ASSET) == data_asset)]


def anchors_of(armature):
    return [o for o in bpy.data.objects if o.get(OWNER) == armature.name and o.get(ANCHOR)]


def place(scene, armature, settings, report, model_path=None):
    """Place `settings`' trail on `armature`; returns [{side, socket, trail, anchor, d, lift, keys, ...}] per trail."""
    block = row()
    ensure_items(block, settings.compendium, report)
    if not settings.content_root or not os.path.isdir(str(settings.content_root)):
        raise TrailError("the export's Client/Content/Aki folder was not found (%s)" % (settings.content_root or "not set"))
    da_path = data_asset_file(settings.content_root, settings.data_asset)
    if da_path is None:
        raise TrailError("%s is not in the export" % settings.data_asset)
    da = read_data_asset(da_path)
    export_root = export_root_of(settings.content_root)
    written = (da.get("Material") or {}).get("ObjectPath")
    mi_path = export_root / (json_read.clean_texture_path(written) + ".json") if written else None
    if mi_path is None or not mi_path.is_file():
        raise TrailError("%s: its material instance %s is not in the export" % (settings.data_asset, written))
    sockets = sockets_of(settings, armature, block)
    spans = {side: spans_for(scene, settings, bone, model_path) for side, bone, _target in sockets}
    chain, _parents, ok = json_read.read_chain(mi_path, export_root, report)
    if not ok:
        raise TrailError("%s could not be read" % mi_path.name)
    material = material_copy(block, mi_path, chain, export_root, report)
    unused = [k for k in ("DoTrace", "TraceCorrect", "MinRecycleTime") if k in da]
    if unused:
        report.note("trail: %s sets %s, not built" % (settings.data_asset, ", ".join(unused)))
    gn_values = {}
    for gn_input, (key, default) in (block.get("gn_from_da") or {}).items():
        gn_values[gn_input] = float(da.get(key, default))
    if settings.lifetime is not None and settings.lifetime > 0.0:
        gn_values["Lifetime"] = float(settings.lifetime)
    chain_values = merged_values(block, chain)
    for gn_input, key in (block.get("gn_from_mi") or {}).items():
        if key in chain_values:
            gn_values[gn_input] = float(chain_values[key])
    col = collection_of(block, scene)
    group = bpy.data.node_groups[block["gn_group"]]
    character = settings.character or naming.strip_suffix(armature.name)
    lift_cfg = block.get("lift") or {}
    target_m, radius = float(lift_cfg.get("target_m", 0.005)), float(lift_cfg.get("contact_radius_m", 0.15))
    meshes = None
    rows = []
    for side, bone, target in sockets:
        socket_name = bone or target.name
        remove_objects([o for o in trails_of(armature, settings.data_asset) if o.get(SOCKET) == socket_name])
        info = {"side": side, "socket": socket_name, "d": None, "lift": target_m}
        if bone is not None:
            if meshes is None:
                meshes = character_meshes(armature)
            d, head_z, floor_z, count = floor_offset(armature, bone, radius, meshes)
            info.update(d=d, socket_head_z=head_z, floor_z=floor_z, contact_vertices=count, lift=target_m - d)
            target = anchor_for(armature, bone, character + block["anchor"]["suffix"].format(side=side), col)
            info["anchor"] = target.name
        else:
            report.note("trail: the object anchor %s is used as it is, Lift %g m (no floor measured)"
                        % (target.name, target_m))
        name = block["object_name"].format(character=character, da=settings.data_asset, side=side)
        me = bpy.data.meshes.new(name)
        ob = bpy.data.objects.new(name, me)
        ob[OWNER] = armature.name
        ob[DATA_ASSET] = settings.data_asset
        ob[SOCKET] = socket_name
        col.objects.link(ob)
        md = ob.modifiers.new(group.name, "NODES")
        md.node_group = group
        mod_input(md, "Target").value = target
        for gn_input, value in gn_values.items():
            mod_input(md, gn_input).value = value
        mod_input(md, "Lift").value = float(info["lift"])
        mod_input(md, "Material").value = material
        keys = curvetrail_moves.emit_keys(spans[side], scene.frame_start)
        key_emit(ob, md, keys, armature, settings.data_asset)
        info.update(trail=ob.name, keys=keys, windows=spans[side])
        if info["d"] is not None:
            report.note("trail: %s: socket head z %.4f m, floor z %.4f m (%d vertices within %.2f m), d %.4f m, "
                        "Lift %.4f m" % (socket_name, info["socket_head_z"], info["floor_z"], info["contact_vertices"],
                                         radius, info["d"], info["lift"]))
        if not spans[side]:
            report.note("trail: %s has no %s window on %s in %s; Emit stays off"
                        % (name, settings.data_asset, socket_name, settings.move))
        rows.append(info)
    return rows


def remove(armature, data_asset=None):
    """The armature's trails (of `data_asset`, or all), the anchors no remaining trail follows, the material copies
    nothing uses any more and an emptied trail collection. Returns the number of datablocks removed."""
    removed = remove_objects(trails_of(armature, data_asset))
    followed = set()
    for ob in bpy.data.objects:
        for md in ob.modifiers if ob.get(DATA_ASSET) else ():
            if md.type == "NODES" and md.node_group is not None:
                try:
                    followed.add(mod_input(md, "Target").value)
                except TrailError:
                    pass
    for anchor in [a for a in anchors_of(armature) if a not in followed]:
        bpy.data.objects.remove(anchor)
        removed += 1
    for action in [a for a in bpy.data.actions if a.get(OWNER) == armature.name and a.users == 0
                   and (data_asset is None or a.get(DATA_ASSET) == data_asset)]:
        bpy.data.actions.remove(action)
        removed += 1
    for material in [m for m in bpy.data.materials if m.get(MI) and m.users == 0]:
        bpy.data.materials.remove(material)
        removed += 1
    try:
        name = row().get("collection", "WW_CurveTrails")
    except TrailError:
        name = "WW_CurveTrails"
    col = bpy.data.collections.get(name)
    if col is not None and not col.objects and not col.children:
        bpy.data.collections.remove(col)
    return removed
