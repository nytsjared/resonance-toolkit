"""Afterimage family `AbsorbedClone`: copies of the whole character that a move spawns as skeletal-mesh effects
(Xiakong's Vision clones: `AM_Skill03_Rogue` plays `AnimNotifyEffect` -> `DA_Fx_Group_R2s_Vision_Attack03_L` -> an
`EffectModelSkeletalMesh` of her own model playing `Attack03_L`).

For each such notify of the move whose mesh is the character's own model:

* an armature copy `<Char>_Vision_<group>_Arm` (`Xiakong_Vision_Attack03_L_Arm`) at the notify frame's actor transform (the armature x the root bone's pose
  offset) x the notify's Location, uniform scale the notify's Scale; the Location is in the actor's axes, which are the
  model's (-y, -x, z) (the mesh is yawed -90 degrees to the actor); `Attached` false leaves it in the world, else it is
  parented to the character's armature;
* its own action: the mesh's animation through the addon's animation importer, its keys moved to the spawn frame and
  retimed to the scene's rate;
* linked-data copies of the character's parts on it (Armature modifier on the copy, no outline), each slot a copy of
  the Absorbed template with the clip's controller MI chain, the layer rule of its slot, and the live modifier (actor
  and anchor = the clone armature, the toon hull dropped);
* `Mask Alpha Multiply` keyed every frame of the controller's window from its Start curve; the clone shown during
  that window only;
* the ghost copies of the clip's own ghost notifies (`afterimage_absorbed` on the clone).

Everything carries the owner tags (Remove Afterimage takes the clones, their actions and ghosts away).
"""

import json
import math
import os
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from . import afterimage_absorbed, afterimage_moves
from . import afterimage_shared as shared
from .afterimage_shared import AfterimageError

EFFECT_NOTIFY = "AnimNotifyEffect_C"
MESH_EFFECT = "EffectModelSkeletalMesh_C"
CONTROLLER_NOTIFY = "AddMaterialControllerData"
CONTAINER = "KuroMaterialContainerDataCache"
OPACITY = "Mask Alpha Multiply"
CLONE_INFIX = "_Vision_"


def read(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def root_of(cfg):
    content = Path(cfg["TEXTURE_ROOT"])
    return content.parents[2] if len(content.parents) > 2 else content


def move_path(cfg, move):
    for folder in cfg["TYPE"].get("montage_dirs") or []:
        top = os.path.join(cfg["TEXTURE_ROOT"], *folder.split("/"))
        for dirpath, _dirs, files in os.walk(top):
            if move + ".json" in files:
                return os.path.join(dirpath, move + ".json")
    return None


def moves(cfg):
    """{move name: {"path", "notifies": []}} of the type's listed moves that are in the export."""
    found = {}
    for move in cfg["TYPE"].get("moves") or []:
        path = move_path(cfg, move)
        if path is not None:
            found[move] = {"path": path, "type": "AnimMontage", "notifies": []}
    return found


def spawn_notifies(path):
    """[{time, group, location (cm), scale, attached, socket}] of the move's effect notifies, by time."""
    from . import effect_sources
    exports = read(path)
    by_name = {e.get("Name"): e for e in exports if isinstance(e, dict)}
    asset = next((e for e in exports if isinstance(e, dict) and e.get("Type") in afterimage_moves.ASSET_TYPES), None)
    found = []
    for notify in ((asset or {}).get("Properties") or {}).get("Notifies") or []:
        if notify.get("bEnabled") is False:
            continue
        ref = ((notify.get("Notify") or {}).get("ObjectName") or "")
        if EFFECT_NOTIFY not in ref:
            continue
        properties = (by_name.get(ref.rsplit(":", 1)[-1].rstrip("'")) or {}).get("Properties") or {}
        group = effect_sources.norm(properties.get("EffectDataAssetRef") or "")
        if not group:
            continue
        location = properties.get("Location") or {}
        scale = properties.get("Scale") or {}
        found.append({"time": afterimage_moves._link_time(notify) + float(notify.get("TriggerTimeOffset", 0.0)),
                      "group": group, "location": [float(location.get(a, 0.0)) for a in "XYZ"],
                      "scale": float(scale.get("X", 1.0)), "attached": bool(properties.get("Attached", True)),
                      "socket": properties.get("SocketName")})
    return sorted(found, key=lambda n: n["time"])


def clone_chain(root, group):
    """The group's skeletal-mesh effect: {mesh_model, clip package, controller notify, ghost notifies, length} or
    None when the group holds none."""
    from . import effect_sources
    data = effect_sources.load_package(root, group) or []
    for item in ((data[:1] or [{}])[0].get("Properties") or {}).get("EffectData") or []:
        key = str(item.get("Key") or "")
        if not key.startswith(MESH_EFFECT):
            continue
        mesh = ((effect_sources.load_package(root, effect_sources.norm(key)) or [{}])[0].get("Properties") or {})
        clip = effect_sources.norm(mesh.get("AnimationRef") or "")
        model = effect_sources.leaf(effect_sources.norm(mesh.get("SkeletalMeshRef") or ""))
        if not clip:
            continue
        clip_json = effect_sources.package_file(root, clip, ".json")
        exports = read(clip_json) if clip_json.is_file() else []
        by_name = {e.get("Name"): e for e in exports if isinstance(e, dict)}
        sequence = next((e.get("Properties") or {} for e in exports if isinstance(e, dict)
                         and e.get("Type") in afterimage_moves.ASSET_TYPES), {})
        controller = None
        for notify in sequence.get("Notifies") or []:
            ref = (notify.get("NotifyStateClass") or {}).get("ObjectName") or ""
            if CONTROLLER_NOTIFY in ref:
                properties = (by_name.get(ref.rsplit(":", 1)[-1].rstrip("'")) or {}).get("Properties") or {}
                package = effect_sources.norm(properties.get("MaterialAssetData") or "")
                if package:
                    controller = {"package": package, "duration": float(notify.get("Duration", 0.0)),
                                  "start": afterimage_moves._link_time(notify) + float(notify.get("TriggerTimeOffset",
                                                                                                    0.0))}
        ghosts = afterimage_moves.read_asset(str(clip_json))[1] if clip_json.is_file() else []
        return {"model": model, "clip": clip, "clip_json": clip_json,
                "ueanim": effect_sources.package_file(root, clip, ".ueanim"), "controller": controller,
                "ghosts": ghosts, "length": float(sequence.get("SequenceLength", 0.0))}
    return None


def controller_of(root, package):
    """(properties, MI package, the opacity's Start curve entry or None) of a material controller."""
    from . import effect_sources
    exports = effect_sources.load_package(root, package) or []
    properties = next((e.get("Properties") for e in exports if isinstance(e, dict) and e.get("Type") == CONTAINER), None)
    if properties is None:
        raise AfterimageError("the controller %s is not in the export" % effect_sources.leaf(package))
    param = properties.get("MaterialReplaceParam") or {}
    entry = next((e for e in param.get("ReplaceMaterialFloatParameters") or [] if e.get("Name") == OPACITY), None)
    return properties, effect_sources.norm(param.get("ReplaceMaterial") or ""), entry


def root_matrix(arm):
    """The armature's world matrix x the root bone's pose offset now (the actor transform, root motion included)."""
    bone = next((b for b in arm.data.bones if b.parent is None), None)
    if bone is None:
        return arm.matrix_world.copy()
    return arm.matrix_world @ (arm.pose.bones[bone.name].matrix @ bone.matrix_local.inverted())


def fcurves_of(action):
    if hasattr(action, "fcurves"):
        yield from action.fcurves
        return
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves


def import_clip(carm, path, scene):
    """The clip on the clone armature through the addon's importer; the scene keeps its own frame rate."""
    from ..animation import anim_import
    keep = (scene.render.fps, scene.render.fps_base)
    try:
        action, _frames, _ribbon, warnings = anim_import.run(carm, str(path))
    finally:
        scene.render.fps, scene.render.fps_base = keep
    return action, warnings


def material_info(cfg, package):
    from . import effect_sources
    info = effect_sources.material_info(root_of(cfg), package)
    if info.json is None or not afterimage_absorbed.block_of(info):
        raise AfterimageError("%s has no Absorbed master row" % effect_sources.leaf(package))
    return info


def place(scene, cfg, report, owner=None):
    """Every clone of the move `cfg["SPAWN_PRESET"]`; returns the first clone armature."""
    from . import afterimage_new as new
    from . import effect_sources
    from ..states import absorbed_state, controllers
    T = cfg["TYPE"]
    row = T["row"]
    report.note("afterimage: %s, scene %s, fps %s / %s" % (T["id"], scene.name, scene.render.fps, scene.render.fps_base))
    shared.ensure_items(cfg, list(row["append"]), row["append_materials"], report)
    if owner is not None:
        shared.remove_tagged(owner, T["id"])
    move = cfg.get("SPAWN_PRESET")
    if not move:
        raise AfterimageError("choose a move: the clones come from its effect notifies")
    path = move_path(cfg, move)
    if path is None:
        raise AfterimageError("the move %s is not in the export (looked in %s)" % (move, ", ".join(
            T.get("montage_dirs") or [])))
    arm = new.find_armature(cfg, scene, report)
    tagged_to = owner if owner is not None else arm
    char = cfg["CHARACTER"] or arm.name
    model = Path(str(arm.get("ww_model", ""))).stem
    parts, _weapons, _skipped = new.find_parts(cfg, scene, arm, [char + CLONE_INFIX], report)
    parts = [p for p in parts if CLONE_INFIX not in p.name]
    if not parts:
        raise AfterimageError("no mesh with an Armature modifier targeting %s" % arm.name)
    root = root_of(cfg)
    fps = scene.render.fps / scene.render.fps_base
    start = cfg["SPAWN_START_FRAME"] if cfg["SPAWN_START_FRAME"] is not None else scene.frame_start
    slots = afterimage_absorbed.model_slots(arm)
    made = []
    for notify in spawn_notifies(path):
        chain = clone_chain(root, notify["group"])
        if chain is None:
            continue
        if chain["model"] != model:
            report.note("afterimage: %s spawns %s, not this character's model %s; not placed" % (
                effect_sources.leaf(notify["group"]), chain["model"], model))
            continue
        if chain["controller"] is None:
            report.warn(shared.CATEGORY, "afterimage: %s has no material controller notify; not placed"
                        % effect_sources.leaf(chain["clip"]))
            continue
        # `Attack03_L` from `DA_Fx_Group_R2s_Vision_Attack03_L`: a move can spawn two groups' left clones.
        group_leaf = effect_sources.leaf(notify["group"])
        side = group_leaf.split(CLONE_INFIX, 1)[-1] if CLONE_INFIX in group_leaf else group_leaf.rsplit("_", 1)[-1]
        leaf = effect_sources.leaf(chain["controller"]["package"])
        properties, mi, opacity = controller_of(root, chain["controller"]["package"])
        info = material_info(cfg, mi)
        block = afterimage_absorbed.block_of(info)
        view = absorbed_state.view_of(info.json)
        spawn = start + int(math.floor(notify["time"] * fps + 0.5))
        window_s = chain["controller"]["duration"] or float((properties.get("RangeTime") or {}).get("Start", 0.0))
        window = int(math.floor(window_s * fps + 0.5))
        scene.frame_set(spawn)
        bpy.context.view_layer.update()
        x, y, z = notify["location"]
        local = Vector((-y, -x, z)) / 100.0
        actor = root_matrix(arm) if notify["socket"] else arm.matrix_world.copy()
        prefix = "%s%s%s" % (char, CLONE_INFIX, side)
        carm = arm.copy()
        carm.name = prefix + "_Arm"
        carm.animation_data_clear()
        home = (list(arm.users_collection) or [scene.collection])[0]
        home.objects.link(carm)
        carm.parent = None
        carm.matrix_world = actor @ Matrix.Translation(local) @ Matrix.Scale(notify["scale"], 4)
        if notify["attached"]:
            world = carm.matrix_world.copy()
            carm.parent = arm
            carm.matrix_parent_inverse = arm.matrix_world.inverted()
            carm.matrix_world = world
        bpy.context.view_layer.update()
        shared.tag(carm, tagged_to, T["id"])
        if not chain["ueanim"].is_file():
            raise AfterimageError("the clip %s is not in the export" % chain["ueanim"])
        action, warnings = import_clip(carm, chain["ueanim"], scene)
        for w in warnings:
            report.note("afterimage: %s: %s" % (carm.name, w))
        if action is None:
            raise AfterimageError("the clip %s imported nothing" % chain["ueanim"].name)
        curves = list(fcurves_of(action))
        first = min(c.range()[0] for c in curves) if curves else 0.0
        last = max(c.range()[1] for c in curves) if curves else 0.0
        rate = (fps * chain["length"]) / max(1.0, last - first) if chain["length"] > 0 else 1.0
        for curve in curves:
            for key in curve.keyframe_points:
                for point in (key.co, key.handle_left, key.handle_right):
                    point.x = spawn + (point.x - first) * rate
            curve.update()
        action.name = "%s_%s" % (prefix, effect_sources.leaf(chain["clip"]))
        shared.tag(action, tagged_to, T["id"])
        objects = []
        for part in parts:
            copy = part.copy()
            name = part.name.split("_", 1)[-1]
            copy.name = "%s_%s" % (prefix, name)
            for modifier in list(copy.modifiers):
                if modifier.type == "ARMATURE":
                    modifier.object = carm
                elif modifier.type == "NODES" and modifier.node_group is not None and (
                        modifier.node_group.name.startswith("GN_Outlines")
                        or modifier.node_group.name == block["gn_group"]):
                    copy.modifiers.remove(modifier)
            copy.parent = carm
            copy.matrix_parent_inverse = Matrix.Identity(4)
            home.objects.link(copy)
            counts = afterimage_absorbed.layer_counts(part, slots, block.get("layer_rule") or {})
            copy[afterimage_absorbed.LAYER_PROPERTY] = counts[0]
            material = bpy.data.materials[row["ghost_material"]].copy()
            material.name = "WW_Absorbed_%s_%s%s%s__%s" % (name, char, CLONE_INFIX.rstrip("_"), "_" + side,
                                                           absorbed_state.short_leaf(leaf))
            for item in absorbed_state.fill(material, view, block, root, report, info.json):
                report.warn(shared.CATEGORY, "afterimage: %s: %s not written" % (material.name, item))
            node = material.node_tree.nodes["Absorbed"]
            absorbed_state.put_input(node, "Layer Count", counts[0])
            absorbed_state.put_input(node, "UseGhostTable", False)
            material[controllers.CONTROLLER_PROPERTY] = leaf
            material.use_fake_user = False
            for slot in copy.material_slots:
                slot.link = "OBJECT"
                slot.material = material
            afterimage_absorbed.live_modifier(copy, view, block, cfg, report, actor=carm, anchor=carm)
            # The controller's opacity over its window, one key per frame.
            socket = node.inputs[OPACITY]
            for k in range(window + 1):
                value = controllers.value_at(opacity, "Start", k / fps) if opacity is not None else None
                if value is not None:
                    socket.default_value = float(value)
                    socket.keyframe_insert("default_value", frame=spawn + k)
            shared.tag(copy, tagged_to, T["id"])
            shared.tag(material, tagged_to, T["id"])
            objects.append(copy)
        for ob in objects + [carm]:
            for prop in ("hide_viewport", "hide_render"):
                for frame, hidden in ((spawn - 1, True), (spawn, False), (spawn + window + 1, True)):
                    setattr(ob, prop, hidden)
                    ob.keyframe_insert(prop, frame=frame)
        report.note("afterimage: clone %s: spawn frame %d (move %.4f s), location %s cm x the actor, scale %g, %s; clip %s "
                    "(x%.3f); controller %s window %.4f s = %d frames, MI %s" % (
                        side, spawn, notify["time"], notify["location"], notify["scale"],
                        "attached to %s" % arm.name if notify["attached"] else "world-fixed",
                        effect_sources.leaf(chain["clip"]), rate, leaf, window_s, window, info.name))
        made.append(carm)
        ghosts = chain["ghosts"]
        if ghosts:
            frames = afterimage_moves.spawn_frames(spawn, ghosts, fps)
            life = afterimage_moves.lifetime(ghosts, fps)[0]
            das = sorted(set(n["data_asset"] for n in ghosts))
            if life <= 0.0 or len(das) != 1:
                report.warn(shared.CATEGORY, "afterimage: clone %s: ghost notifies %s / GhostLifeTime %g; no ghost "
                            "copies" % (side, das, life))
                continue
            scene.frame_set(spawn)
            afterimage_absorbed.place(scene, cfg, report, owner=tagged_to, arm=carm, parts=objects, frames=frames,
                                      cts=1.0 / life, gname=prefix + row["object_suffix"], dname=das[0])
    scene.frame_set(start)
    if not made:
        raise AfterimageError("the move %s spawns no clone of %s" % (move, model))
    return made[0]
