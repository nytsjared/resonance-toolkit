"""Bake Physics: the game's chain physics (KawaiiPhysics) simulated over a frame range and keyed on the chains.

**What it follows.** Whatever moves the body: the generated rig, or a game animation on the default rig. The chains'
own animated pose is what the springs pull back toward: on a rig, the chain controls as posed (the chain bind is
made live while the input is read); on the default rig, the clip's own chain keys.

**Where it goes.** The imported armature's active action, on the simulated bones' location, rotation and scale; a
new action when it has none (the rig's case). The keys the bake replaces are kept in a backup action and come back
with Clear Physics or the next bake, so a bake never reads its own result. On a rig the chain bind is then released,
as the "Hair and skirt: physics" switch does, so the keys show; Clear Physics makes it live again.

**How.** Each frame is read once (in a scene of its own holding only the armature and its rig, as Import
Animation's bake does). The simulation steps at the nodes' target frame rate, 60 per second: a 30 fps scene takes two
steps per frame, the second on the frame, with the poses between frames interpolated. It starts at rest in the
animated pose, as the game does when a node starts: on the first frame, or a pre-roll's frames earlier, which are
simulated and not keyed. Looped, the range runs twice and the second run is keyed, so the end leads into the start.
The node's weight blends the result with the animated pose in local space, as Unreal applies a skeletal control's
alpha: the clip's weight curve when the node reads one and the imported clip has it, else the node's `Alpha`.

**Collision** is the body mesh (`physics_collider`) or the nodes' own spheres and capsules. With the body mesh the
keyed, blended pose is kept out of the body too, since blending two poses bone by bone can cut into it where neither
does.

**Wind** comes from the scene's Wind force fields, by the open plugin's formula; the game's own wind settings are
its code's. **Per-group controls** (`physics_groups`) switch groups off and scale their weight and settings.

What the open plugin does not have, the game's own additions, is reported and not simulated: a planar collision
shape (simulated as the plugin's sphere), planar limits and limits data assets.
"""

import functools
import random
from pathlib import Path

import bpy
from bpy_extras import anim_utils
from mathutils import Matrix, Quaternion, Vector

from ..core import prefs
from ..effects import ue_space
from ..importer import finish
from . import kawaii, kawaii_sim, physics_collider, physics_groups, physics_source

RECORD = "ww_physics"               # on the imported armature: the bones baked, whether the action was made for it
MARGIN = "ww_physics_margin"        # on the imported armature: the collision margin of the last bake (cm)
BACKUP = "ww_physics_backup"        # the backup action of the keys the bake replaced
ROOT_BONE = "Root"
SAMPLE_SCENE = "WW_Physics"
CHANNELS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")
STEPS_PER_SECOND = 60


# ---------------------------------------------------------------------- the armature

def model_of(armature):
    return finish.model_of(armature)


def rig_of(armature):
    from ..rig import rig_generate, skeleton
    return rig_generate.existing(skeleton.character_of(armature))


def chain_constraints(armature):
    from ..rig import modes
    return modes.constraints(armature, (modes.CHAIN_GROUP,))


def ue_rest(armature):
    """{bone: its Unreal rest frame}, and {bone: the matrix from its Blender pose matrix to its Unreal frame}."""
    rest, to_ue = {}, {}
    for bone in armature.data.bones:
        frame = ue_space.ue_bone_frame(armature, bone.name)
        rest[bone.name] = frame
        to_ue[bone.name] = bone.matrix_local.inverted() @ frame
    return rest, to_ue


def root_delta(pose):
    """The `Root` bone's move from its rest, in armature space: the part of the motion the game gives the component."""
    root = pose.get(ROOT_BONE)
    if root is None:
        return Matrix.Identity(4)
    return root[0] @ root[1].inverted()


def wind_fields(scene):
    """The scene's Wind force fields shown in the viewport."""
    return [obj for obj in scene.objects
            if obj.field is not None and obj.field.type == "WIND" and not obj.hide_viewport]


def sample(armature, rig, names, frames, fields=()):
    """([(armature world, {bone: (pose matrix, rest matrix)})], [wind velocity in m/s, world]) per frame, read in a
    scene of its own. A Wind force field blows along its Z axis at its Strength in m/s."""
    scene = bpy.context.scene
    current = scene.frame_current
    sampling = bpy.data.scenes.new(SAMPLE_SCENE)
    found, winds = [], []
    try:
        for obj in (armature, rig) + tuple(fields):
            if obj is not None:
                sampling.collection.objects.link(obj)
        sampling.render.fps, sampling.render.fps_base = scene.render.fps, scene.render.fps_base
        bones = armature.data.bones
        for frame in frames:
            sampling.frame_set(frame)
            evaluated = armature.evaluated_get(sampling.view_layers[0].depsgraph)
            pose = {n: (evaluated.pose.bones[n].matrix.copy(), bones[n].matrix_local) for n in names
                    if n in evaluated.pose.bones}
            found.append((evaluated.matrix_world.copy(), pose))
            wind = Vector((0.0, 0.0, 0.0))
            for field in fields:
                blowing = field.evaluated_get(sampling.view_layers[0].depsgraph)
                wind += (blowing.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized() * blowing.field.strength
            winds.append(wind)
    finally:
        bpy.data.scenes.remove(sampling)
    scene.frame_set(current)
    return found, winds


# ---------------------------------------------------------------------- the clip's weight curves

def clip_curves(armature):
    """{curve: [(frame, value)]} of the imported clip and its ribbon clip (which carries the physics weights), on
    the scene's frames, or {}."""
    from ..animation import anim_import
    from ..face import face_curves
    data = armature.animation_data
    action = data.action if data is not None else None
    clip = action.get(anim_import.ANIM_PATH) if action is not None else None
    if clip:
        from ..core import prefs
        clip = str(prefs.relocated(clip))
    if not clip or not Path(clip).is_file():
        return {}
    start = float((action.get(anim_import.FRAMES) or [action.frame_range[0]])[0])
    found = {}
    for path in (clip, anim_import.ribbon_for(clip, armature)):
        dto, _problem = face_curves.read(path) if path is not None else (None, "")
        if dto is not None:
            found.update({c.name: [(start + k.frame, float(k.value)) for k in c.keys] for c in dto.curves if c.keys})
    return found


def curve_at(keys, frame):
    if frame <= keys[0][0]:
        return keys[0][1]
    for (f0, v0), (f1, v1) in zip(keys, keys[1:]):
        if f0 <= frame <= f1:
            return v0 if f1 <= f0 else v0 + (v1 - v0) * (frame - f0) / (f1 - f0)
    return keys[-1][1]


# ---------------------------------------------------------------------- component space

def component(pose, to_ue, names):
    """(component matrix in armature space, {bone: (location cm, rotation 3x3)}, {bone: Unreal frame in m}) for one
    sampled pose: each bone's Unreal frame with `Root`'s move taken out."""
    delta = root_delta(pose)
    inverse = delta.inverted_safe()
    frames, cs = {}, {}
    for name in names:
        if name not in pose:
            continue
        frame = inverse @ pose[name][0] @ to_ue[name]
        frames[name] = frame
        cs[name] = (frame.translation * 100.0, frame.to_3x3().normalized())
    return delta, cs, frames


def shapes(group, frames):
    """The node's collision spheres and capsules in component space, cm."""
    spheres, capsules = [], []
    for limit in group["spheres"]:
        frame = frames.get(limit["bone"]) if limit["bone"] else Matrix.Identity(4)
        if frame is None:
            continue
        shape = frame @ ue_space.ue_local(limit["offset"], limit["rotation"])
        spheres.append((shape.translation * 100.0, limit["radius"], limit["outer"]))
    for limit in group["capsules"]:
        frame = frames.get(limit["bone"]) if limit["bone"] else Matrix.Identity(4)
        if frame is None or limit["radius"] <= 0.0 or limit["length"] <= 0.0:
            continue
        shape = frame @ ue_space.ue_local(limit["offset"], limit["rotation"])
        centre = shape.translation * 100.0
        axis = shape.to_3x3().normalized().col[2]
        half = axis * (limit["length"] * 0.5)
        capsules.append((centre + half, centre - half, limit["radius"]))
    return spheres, capsules


def interpolate(a, b, t):
    """Two sampled frames blended at t: the armature world and every bone's pose matrix."""
    if t >= 1.0:
        return b
    world = a[0].lerp(b[0], t)
    pose = {n: (m.lerp(b[1][n][0], t), rest) for n, (m, rest) in a[1].items() if n in b[1]}
    return world, pose


# ---------------------------------------------------------------------- the bake

def plan(armature, overrides=None):
    """(groups, chains per group, problems) for an armature: the nodes read, each with its row of the per-group
    controls (`overrides`, {node: values}) applied, and the chains built on its skeleton."""
    model = model_of(armature)
    root = prefs.export_root(model) if model is not None else None
    if model is None or root is None:
        return [], [], ["%s is not an imported model with an export" % armature.name], set()
    groups, kind, path, missing = physics_source.groups(armature)
    if not groups:
        return [], [], ["%s has no chain physics%s" % (armature.name, " (%s)" % path.name if path else "")], missing
    groups = [physics_groups.apply(g, (overrides or {}).get(g["node"])) for g in groups]
    rest, _to_ue = ue_rest(armature)
    bones = armature.data.bones

    def children_of(name):
        return [c.name for c in bones[name].children]

    def rest_length(name):
        parent = bones[name].parent
        return (rest[name].translation - rest[parent.name].translation).length * 100.0 if parent else 0.0

    chains, problems = [], []
    for group in groups:
        built = []
        for root_bone in group["roots"]:
            found = ue_space.find_bone(armature, root_bone)
            if found is None:
                problems.append("%s: no bone %s" % (group["node"], root_bone))
                continue
            built.append(kawaii_sim.Chain(kawaii_sim.build(found.name, children_of, rest_length, group), group))
        chains.append(built)
    return groups, chains, problems, missing


def notes(groups, mesh=False):
    """What the open plugin does not have, by count. With the body mesh, the nodes' own shapes are not used."""
    found = []
    counts = (("planar collision shape, simulated as a sphere",
               lambda g: g["shape"] != kawaii.SPHERICAL and not mesh),
              ("planar limits, not simulated", lambda g: g["planes"]),
              ("a limits data asset, not read", lambda g: g["limits_asset"]),
              ("switched off in the game", lambda g: not g["enabled"]),
              ("switched off for this bake", lambda g: g.get("skipped")))
    for text, test in counts:
        n = sum(1 for g in groups if test(g))
        if n:
            found.append("%d group(s) with %s" % (n, text))
    return found


def schedule(samples, frames, order, steps, winds=None):
    """Every simulation step in order: [(sampled, frame, keyed, wind)]. `order` is [(sample index, keyed)] per frame;
    the first is where the simulation starts, each later one takes `steps` steps from the one before, the poses and
    the wind between interpolated. `keyed` marks the step whose result is keyed on that frame."""
    winds = winds or [Vector((0.0, 0.0, 0.0))] * len(samples)
    found = []
    previous = None
    for index, keyed in order:
        if previous is None:
            found.append((samples[index], frames[index], keyed, winds[index]))
        else:
            for s in range(1, steps + 1):
                found.append((interpolate(samples[previous], samples[index], s / steps), frames[index],
                              keyed and s == steps, winds[previous].lerp(winds[index], s / steps)))
        previous = index
    return found


def simulate(armature, groups, chains, timeline, fps, lines, collider=None, on_step=None):
    """{frame: {bone: (blended local matrix)}} for every keyed frame of `timeline` (from `schedule`), and the bones it
    keyed. With a `collider`, the body mesh takes the place of the nodes' collision shapes."""
    _rest, to_ue = ue_rest(armature)
    bones = armature.data.bones
    curves = clip_curves(armature)
    steps = max(1, round(STEPS_PER_SECOND / fps))
    dt = 1.0 / (fps * steps)
    out = {frame: {} for _sampled, frame, keyed, _wind in timeline if keyed}
    names = set()
    weights = {"curve": 0, "alpha": 0}
    progress = bpy.context.window_manager
    progress.progress_begin(0, len(groups))
    for number_of_group, (group, built) in enumerate(zip(groups, chains)):
        progress.progress_update(number_of_group)
        if on_step is not None:
            on_step("group %d/%d" % (number_of_group + 1, len(groups)), number_of_group / max(1, len(groups)))
        if not built or not group["enabled"] or group.get("skipped"):
            continue
        gust = functools.partial(random.Random(number_of_group).uniform, 0.0, 2.0)
        curve = curves.get(group["alpha_curve"]) if group["alpha_curve"] else None
        weights["curve" if curve else "alpha"] += 1
        wanted = {b["name"] for chain in built for b in chain.bones if b["name"]}
        wanted |= {limit["bone"] for limit in group["spheres"] + group["capsules"] if limit["bone"]}
        previous_world, dt_old = None, 1.0 / group["target_framerate"]
        for number, (sampled, frame, keyed, wind) in enumerate(timeline):
            world, pose = sampled
            delta, cs, shape_frames = component(pose, to_ue, wanted)
            current_world = world @ delta
            spheres, capsules = shapes(group, shape_frames) if collider is None else ([], [])
            placed = collider.at(number, pose, delta.inverted_safe()) if collider is not None else None
            for chain in built:
                poses = chain.pose(cs)
                if previous_world is None:
                    chain.start(poses)
                    continue
                move, turn = kawaii_sim.component_move(current_world, previous_world, group)
                gravity = kawaii_sim.gravity_in(current_world, group["gravity"])
                blowing = None
                if wind.length > 0.0 and group["wind_scale"] > 0.0:
                    blowing = current_world.to_quaternion().inverted() @ wind * (100.0 * group["wind_scale"])
                collide = None
                if placed is not None:
                    collide = collider.push(placed, placed.near(poses[0][0], chain.extent + physics_collider.REACH_CM))
                chain.step(poses, dt, dt_old, move, turn, gravity, spheres, capsules, collide, blowing,
                           gust)
            if previous_world is not None:
                dt_old = dt
            previous_world = current_world
            if not keyed:
                continue
            alpha = min(1.0, (curve_at(curve, frame) if curve else group["alpha"]) * group.get("strength", 1.0))
            for chain in built:
                animated = chain.pose(cs)
                simulated = posed(chain.result(animated), pose, delta, to_ue)
                keyed_locals = {}
                for name in chain_names(chain):
                    blender = bones[name]
                    parent = blender.parent
                    parent_in = pose[parent.name][0] if parent is not None and parent.name in pose else None
                    parent_sim = simulated.get(parent.name, parent_in) if parent is not None else None
                    local_in = local(blender, pose[name][0], parent, parent_in)
                    local_sim = local(blender, simulated[name], parent, parent_sim)
                    keyed_locals[name] = kawaii_sim.blend(local_in, local_sim, alpha)
                if placed is not None and alpha < 1.0:
                    candidates = placed.near(animated[0][0], chain.extent + physics_collider.REACH_CM)
                    keyed_locals = kept_out(chain, keyed_locals, animated, pose, delta, to_ue, bones,
                                            collider.push(placed, candidates))
                for name, matrix in keyed_locals.items():
                    out[frame][name] = matrix
                    names.add(name)
    progress.progress_end()
    if weights["curve"] or weights["alpha"]:
        lines.append("weights: %d group(s) from the clip's curve, %d from the node's Alpha"
                     % (weights["curve"], weights["alpha"]))
    return out, names


def local(bone, pose_matrix, parent, parent_pose, invert=True):
    """A pose matrix as the bone's local (basis) matrix, under its parent's pose; or, with `invert` off, a local
    matrix as the pose matrix."""
    if parent is None or parent_pose is None:
        return bone.convert_local_to_pose(pose_matrix, bone.matrix_local, invert=invert)
    return bone.convert_local_to_pose(pose_matrix, bone.matrix_local, parent_matrix=parent_pose,
                                      parent_matrix_local=parent.matrix_local, invert=invert)


def chain_names(chain):
    """The chain's real bones, parents first."""
    return [bone["name"] for bone in chain.bones if bone["name"]]


def posed(result, pose, delta, to_ue):
    """A chain result (component space, cm) as Blender pose matrices, each keeping its bone's scale in `pose`."""
    found = {}
    for name, (rotation, location) in result.items():
        frame_cs = Matrix.LocRotScale(location / 100.0, rotation.to_quaternion(), None)
        moved = delta @ frame_cs @ to_ue[name].inverted()
        found[name] = Matrix.LocRotScale(moved.translation, moved.to_quaternion(), pose[name][0].to_scale())
    return found


def kept_out(chain, keyed_locals, animated, pose, delta, to_ue, bones, collide):
    """The keyed chain kept out of the body mesh too: blending the animated and simulated poses bone by bone can cut
    into the body where neither pose does, so the blended chain is pushed out and turned to its new places."""
    inverse = delta.inverted_safe()
    blended, frames = {}, {}
    for name in chain_names(chain):
        blender = bones[name]
        parent = blender.parent
        parent_pose = None
        if parent is not None:
            parent_pose = blended.get(parent.name)
            if parent_pose is None and parent.name in pose:
                parent_pose = pose[parent.name][0]
        matrix = local(blender, keyed_locals[name], parent, parent_pose, invert=False)
        blended[name] = matrix
        frame = inverse @ matrix @ to_ue[name]
        frames[name] = (frame.translation * 100.0, frame.to_3x3().normalized())
    poses = chain.pose(frames)
    locations = kawaii_sim.settle(chain.bones, poses, animated, collide)
    if all((a - b[0]).length <= kawaii_sim.SMALL for a, b in zip(locations, poses)):
        return keyed_locals
    moved = posed(kawaii_sim.aim(chain.bones, poses, locations), {n: (m, None) for n, m in blended.items()},
                  delta, to_ue)
    found = {}
    for name in chain_names(chain):
        blender = bones[name]
        parent = blender.parent
        parent_pose = None
        if parent is not None:
            parent_pose = moved.get(parent.name)
            if parent_pose is None and parent.name in pose:
                parent_pose = pose[parent.name][0]
        found[name] = local(blender, moved[name], parent, parent_pose)
    return found


# ---------------------------------------------------------------------- keys

def bag_of(action, data):
    return anim_utils.action_ensure_channelbag_for_slot(action, data.action_slot)


def owned(path, names):
    """The bone a channel animates, when it is one of `names` and a transform channel."""
    if not path.startswith('pose.bones["'):
        return None
    name, _sep, rest = path[len('pose.bones["'):].partition('"].')
    return name if name in names and rest in CHANNELS else None


def copy_curve(curve, bag):
    new = bag.fcurves.new(curve.data_path, index=curve.array_index)
    points = curve.keyframe_points
    count = len(points)
    new.keyframe_points.add(count)
    for attribute, size in (("co", 2), ("handle_left", 2), ("handle_right", 2), ("interpolation", 1),
                            ("handle_left_type", 1), ("handle_right_type", 1), ("easing", 1)):
        values = [0] * (count * size) if attribute in ("interpolation", "handle_left_type", "handle_right_type",
                                                       "easing") else [0.0] * (count * size)
        points.foreach_get(attribute, values)
        new.keyframe_points.foreach_set(attribute, values)
    new.update()
    return new


def write(armature, baked, frames):
    """Key the baked local matrices on the armature's action, keeping the keys replaced in the backup action."""
    data = armature.animation_data_create()
    created = data.action is None
    if created:
        action = bpy.data.actions.new("%s Physics" % armature.name)
        slot = action.slots.new(id_type="OBJECT", name=armature.name)
        data.action = action
        data.action_slot = slot
    action = data.action
    bag = bag_of(action, data)
    names = set(baked)
    backup = bpy.data.actions.new("%s Physics Backup" % action.name)
    backup.use_fake_user = True
    backup_slot = backup.slots.new(id_type="OBJECT", name=armature.name)
    backup_bag = anim_utils.action_ensure_channelbag_for_slot(backup, backup_slot)
    original = {}
    for curve in list(bag.fcurves):
        if owned(curve.data_path, names):
            kept = copy_curve(curve, backup_bag)
            original[(kept.data_path, kept.array_index)] = kept
            bag.fcurves.remove(curve)
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    first, last = frames[0], frames[-1]
    for name in sorted(names):
        pose_bone = armature.pose.bones[name]
        mode = pose_bone.rotation_mode
        series = {}
        # The bake joins the clip's own keys outside its frames; a quaternion starts on the clip's sign so the join
        # does not turn the long way round.
        quaternion = [original.get(('pose.bones["%s"].rotation_quaternion' % name, i)) for i in range(4)]
        previous = Quaternion([c.evaluate(first) for c in quaternion]) if all(quaternion) else None
        for frame in frames:
            matrix = baked[name][frame]
            location, rotation, scale = matrix.decompose()
            if mode == "QUATERNION":
                if previous is not None and previous.dot(rotation) < 0.0:
                    rotation = -rotation
                previous = rotation
                values = (("rotation_quaternion", tuple(rotation)),)
            elif mode == "AXIS_ANGLE":
                axis, angle = rotation.to_axis_angle()
                values = (("rotation_axis_angle", (angle,) + tuple(axis)),)
            else:
                values = (("rotation_euler", tuple(rotation.to_euler(mode))),)
            for path, value in (("location", tuple(location)), ("scale", tuple(scale))) + values:
                series.setdefault(path, []).append(value)
        for path, values in series.items():
            for index in range(len(values[0])):
                data_path = 'pose.bones["%s"].%s' % (name, path)
                points = list(zip(frames, (v[index] for v in values)))
                kept = original.get((data_path, index))
                if kept is not None:
                    outside = [(p.co[0], p.co[1]) for p in kept.keyframe_points if not first <= p.co[0] <= last]
                    points = sorted(points + outside)
                curve = bag.fcurves.new(data_path, index=index, group_name=name)
                curve.keyframe_points.add(len(points))
                curve.keyframe_points.foreach_set("co", [c for point in points for c in point])
                curve.keyframe_points.foreach_set("interpolation", [linear] * len(points))
                curve.update()
    armature[RECORD] = {"bones": sorted(names), "created": created}
    armature[BACKUP] = backup


def clear(armature):
    """Take a bake off: its keys out, the keys it replaced back, the chain bind live again. False when none."""
    record = armature.get(RECORD)
    if record is None:
        return False
    names = set(record.get("bones") or [])
    data = armature.animation_data
    action = data.action if data is not None else None
    if action is not None:
        bag = bag_of(action, data)
        for curve in list(bag.fcurves):
            if owned(curve.data_path, names):
                bag.fcurves.remove(curve)
        backup = armature.get(BACKUP)
        if backup is not None:
            for layer in backup.layers:
                for strip in layer.strips:
                    for backup_bag in strip.channelbags:
                        for curve in backup_bag.fcurves:
                            copy_curve(curve, bag)
        if record.get("created") and not anim_utils.action_get_channelbag_for_slot(action, data.action_slot).fcurves:
            data.action = None
            if action.users == 0:
                bpy.data.actions.remove(action)
    backup = armature.get(BACKUP)
    del armature[RECORD]
    if BACKUP in armature:
        del armature[BACKUP]
    if backup is not None:
        bpy.data.actions.remove(backup)
    if chain_constraints(armature):
        from ..rig import modes
        modes.set_chain_bind(armature, True)
    for pose_bone in armature.pose.bones:
        if pose_bone.name in names:
            pose_bone.matrix_basis = Matrix.Identity(4)
    armature.update_tag()
    return True


GAME_SHAPES, BODY_MESH = "GAME", "MESH"


def order_of(count, preroll, loop):
    """[(sample index, keyed)]: the pre-roll frames unkeyed, then the baked frames; looped, the baked frames run twice
    and only the second run is keyed, so the end leads into the start."""
    baked = list(range(preroll, preroll + count))
    found = [(i, False) for i in range(preroll)]
    if loop:
        found += [(i, False) for i in baked]
    return found + [(i, True) for i in baked]


def body_collider(armature, chains, lines):
    """The body-mesh collider for the chains, or None (said in `lines`) when the armature deforms no mesh."""
    edited = physics_collider.collider_object(armature)
    if edited is not None:
        pieces = physics_collider.pieces_from_object(armature, edited)
        if pieces:
            lines.append("collision: %s, %d face(s) in %d piece(s)" % (edited.name, sum(p.faces for p in pieces),
                                                                         len(pieces)))
            return physics_collider.Collider(pieces)
        lines.append("%s has no face with a bone; the body mesh used instead" % edited.name)
    pieces = physics_collider.pieces(armature, physics_collider.excluded_bones(armature, chain_roots(chains)))
    if not pieces:
        lines.append("no mesh on %s to collide with; the game's collision shapes used" % armature.name)
        return None
    lines.append("collision: the body mesh, %d face(s) in %d piece(s), one per bone"
                 % (sum(p.faces for p in pieces), len(pieces)))
    return physics_collider.Collider(pieces)


def chain_roots(chains):
    return {chain.bones[0]["name"] for built in chains for chain in built}


def make_collider(armature):
    """Show Collider: the automatic split as `<Char>_PhysicsCollider`, made again when one exists. Returns
    (the object, a line)."""
    from ..core import multi, naming
    old = physics_collider.collider_object(armature)
    if old is not None:
        bpy.data.objects.remove(old)
    _groups, chains, _problems, _missing = plan(armature)
    name = (multi.character_of(armature) or naming.strip_suffix(armature.name)) + physics_collider.COLLIDER_SUFFIX
    obj = physics_collider.make_object(armature, physics_collider.excluded_bones(armature, chain_roots(chains)), name)
    return obj, "%s: %d face(s) on %d bone(s)" % (obj.name, len(obj.data.polygons), len(obj[physics_collider.BONES]))


def bake(armature, lines, start=None, end=None, preroll=0, loop=False, collision=BODY_MESH, wind=False,
         overrides=None, on_step=None, margin=0.0):
    """Bake Physics on the imported armature over frames `start`-`end` (the scene's range when not given). The
    simulation runs `preroll` frames before `start` unkeyed; `loop` runs the range twice and keys the second run;
    `collision` is the body mesh or the game's own shapes; `wind` reads the scene's Wind force fields; `overrides` is
    the per-group controls ({node: values}); `margin` (cm) is added to every chain bone's collision radius, to keep
    hair further off the body. Returns False when nothing was baked."""
    scene = bpy.context.scene
    start = scene.frame_start if start is None else int(start)
    end = scene.frame_end if end is None else int(end)
    if end < start:
        lines.append("the end frame %d is before the start frame %d" % (end, start))
        return False
    groups, chains, problems, missing = plan(armature, overrides)
    if not groups:
        lines.extend(problems)
        return False
    # The earlier bake comes off only once there is something to bake; the sampling below must not read its keys.
    clear(armature)
    margin = max(0.0, float(margin or 0.0))
    if margin:
        for built in chains:
            for chain in built:
                for bone in chain.bones:
                    # A copy per bone: the settings may be shared between bones of one group.
                    bone["settings"] = dict(bone["settings"], radius=bone["settings"]["radius"] + margin)
    rig = rig_of(armature)
    bound = chain_constraints(armature)
    try:
        if bound:
            from ..rig import modes
            modes.set_chain_bind(armature, True)
        collider = body_collider(armature, chains, lines) if collision == BODY_MESH else None
        needed = {b["name"] for built in chains for chain in built for b in chain.bones if b["name"]}
        if collider is None:
            needed |= {limit["bone"] for g in groups for limit in g["spheres"] + g["capsules"] if limit["bone"]}
        else:
            needed |= collider.bones()
        needed |= {armature.data.bones[n].parent.name for n in list(needed)
                   if n in armature.data.bones and armature.data.bones[n].parent is not None}
        if ROOT_BONE in armature.data.bones:
            needed.add(ROOT_BONE)
        preroll = max(0, int(preroll))
        frames = list(range(start - preroll, end + 1))
        fields = wind_fields(scene) if wind else []
        if wind and not fields:
            lines.append("wind: the scene has no Wind force field, so no wind")
        samples, winds = sample(armature, rig, needed, frames, fields)
        if fields:
            lines.append("wind: %d force field(s), up to %.2f m/s, blowing along their Z axis; their shape and falloff "
                         "are not used" % (len(fields), max(w.length for w in winds)))
        fps = scene.render.fps / scene.render.fps_base
        steps = max(1, round(STEPS_PER_SECOND / fps))
        timeline = schedule(samples, frames, order_of(end - start + 1, preroll, loop), steps, winds)
        baked_frames, names = simulate(armature, groups, chains, timeline, fps, lines, collider, on_step)
        frames = frames[preroll:]
        if not names:
            lines.append("no chain of %s could be simulated" % armature.name)
            lines.extend(problems)
            return False
        baked = {name: {frame: baked_frames[frame][name] for frame in frames} for name in names}
        write(armature, baked, frames)
        if bound:
            from ..rig import modes
            modes.set_chain_bind(armature, False)
    finally:
        bpy.context.window_manager.progress_end()
    held = sorted({b.name for b in armature.pose.bones if b.name in names for c in b.constraints if not c.mute})
    lines.insert(0, "%d chain bone(s) in %d group(s) baked over frames %d-%d%s%s%s%s" % (
        len(names), sum(1 for c in chains if c), frames[0], frames[-1],
        ", %d frame(s) of pre-roll" % preroll if preroll else "", ", looped" if loop else "",
        ", %.1f cm collision margin" % margin if margin else "",
        ", the chain bind released" if bound else ""))
    lines.extend(notes(groups, collider is not None))
    lines.extend(problems)
    if missing:
        lines.append("curve asset(s) not in the export, so those settings are not scaled along the chain: %s"
                     % ", ".join(sorted(Path(m).stem for m in missing)))
    if held:
        lines.append("constraints still move %d baked bone(s): %s" % (len(held), ", ".join(held[:8])))
    return True
