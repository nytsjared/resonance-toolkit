"""The KawaiiPhysics simulation, step for step as the plugin runs it, on poses read from Blender.

Everything here is in the character's component space: the armature with its `Root` bone's motion taken out, in cm,
with the Unreal bone frames (`ue_space`) carried in Blender's axes. The plugin's operations (distances, projections,
cross products, rotations about an axis) give the same result in Blender's mirrored axes as in Unreal's, so nothing
is converted back and forth inside a step.

**A chain** is a root bone and every bone under it in the skeleton, parents first, minus the excluded bones and
everything under them. A bone with no child in the skeleton gets a dummy tip `DummyBoneLength` along its forward
axis. Each bone keeps its length from the root (summed rest lengths), and its settings are the node's, multiplied by
the node's curve at (length from root / longest length) where a curve is given, then clamped as the plugin does.

**A step**, per bone after the root (the root stays on its animated pose):

1. velocity = (location - previous) / previous step time, times (1 - damping); location += velocity * step time;
   the wind, when there is one, moves it by its velocity times a random 0-2 per step;
2. the component's own move since the last step (`Root` and the armature object) is carried at (1 - world damping)
   for location and rotation; a move over the teleport thresholds is not carried;
3. gravity adds 0.5 * g * dt^2;
4. stiffness pulls toward the bone's animated place relative to its simulated parent, by
   1 - (1 - stiffness)^(target framerate * dt);
5. collision spheres, then capsules, push the bone (its radius plus the shape's) out; or, when the bake collides with
   the body mesh instead, the mesh does (`physics_collider`);
6. the angle from the animated direction is held to the limit angle, rotating by the plugin's own formula (its
   axis is the cross product, not normalised, as the plugin leaves it);
7. a planar constraint, when set, keeps it in its parent's animated plane;
8. its animated length to its parent is restored.

**The result**: each parent with a single child turns by the shortest rotation from its animated direction to the
simulated one; every real bone takes its simulated location. The node's weight is applied by the caller.
"""

import math

from mathutils import Quaternion, Vector

from .kawaii import evaluate

SMALL = 1e-8
CLAMPED = ("damping", "world_location", "world_rotation", "stiffness")
SETTLE_TURNS = 3        # turns of mesh collision and length restore after the plugin's own step


def forward_axis(rotation, axis):
    """The bone's forward direction from its Unreal frame (columns are its X, mirrored Y and Z axes)."""
    columns = rotation.col
    found = {"X_Positive": Vector(columns[0]), "X_Negative": -Vector(columns[0]),
             "Y_Positive": -Vector(columns[1]), "Y_Negative": Vector(columns[1]),
             "Z_Positive": Vector(columns[2]), "Z_Negative": -Vector(columns[2])}
    return found.get(axis, Vector(columns[0]))


def safe_normal(vector):
    length = vector.length
    return vector / length if length > SMALL else Vector((0.0, 0.0, 0.0))


# ---------------------------------------------------------------------- the chain

def build(root, children_of, rest_length, group):
    """The chain under `root`: [{name, parent, children, dummy, length}], parents first.

    `children_of(name)` lists a bone's skeleton children in order; `rest_length(name)` is its rest distance to its
    parent in cm. A bone that has no child in the skeleton gets the dummy tip."""
    exclude = group["exclude"]
    bones = []

    def add(name, parent):
        if name in exclude:
            return
        index = len(bones)
        length = 0.0 if parent < 0 else bones[parent]["length"] + rest_length(name)
        bones.append({"name": name, "parent": parent, "children": [], "dummy": False, "length": length})
        if parent >= 0:
            bones[parent]["children"].append(index)
        children = children_of(name)
        for child in children:
            add(child, index)
        if not children and group["dummy_length"] > 0.0:
            tip = len(bones)
            bones.append({"name": None, "parent": index, "children": [], "dummy": True,
                          "length": bones[index]["length"] + group["dummy_length"]})
            bones[index]["children"].append(tip)

    add(root, -1)
    total = max([b["length"] for b in bones[1:]] or [0.0])
    for bone in bones:
        rate = bone["length"] / total if total > 0.0 else 0.0
        values = {}
        for name, base in group["settings"].items():
            value = base
            curve = group["curves"].get(name)
            if curve and total > 0.0:
                value = base * evaluate(curve, rate)
            if name in CLAMPED:
                value = min(max(value, 0.0), 1.0)
            elif name in ("radius", "limit_angle"):
                value = max(value, 0.0)
            values[name] = value
        bone["settings"] = values
    return bones


# ---------------------------------------------------------------------- one step

def rotate_angle_axis(vector, degrees, axis):
    """Unreal's `RotateAngleAxis`, with the axis as given (it does not normalise it)."""
    s, c = math.sin(math.radians(degrees)), math.cos(math.radians(degrees))
    return c * vector + s * axis.cross(vector) + (1.0 - c) * axis.dot(vector) * axis


def push_spheres(location, radius, spheres):
    for centre, sphere_radius, outer in spheres:
        if sphere_radius <= 0.0:
            continue
        offset = location - centre
        distance = offset.length
        if outer:
            limit = radius + sphere_radius
            if distance > limit:
                continue
            location = location + (limit - distance) * safe_normal(offset)
        else:
            if distance < radius + sphere_radius:
                continue
            location = centre + (sphere_radius - radius) * safe_normal(offset)
    return location


def push_capsules(location, radius, capsules):
    for start, end, capsule_radius in capsules:
        segment = end - start
        span = segment.dot(segment)
        t = 0.0 if span <= SMALL else min(max((location - start).dot(segment) / span, 0.0), 1.0)
        closest = start + segment * t
        offset = location - closest
        limit = radius + capsule_radius
        if offset.length < limit:
            location = closest + safe_normal(offset) * limit
    return location


class Chain:
    """One root's chain and its state between steps."""

    def __init__(self, bones, group):
        self.bones = bones
        self.group = group
        self.location = [None] * len(bones)
        self.previous = [None] * len(bones)
        self.extent = max([b["length"] for b in bones] or [0.0])     # cm from the root to its furthest bone

    def pose(self, frame):
        """Animated (location, rotation) per bone this step; dummies along their parent's forward axis."""
        poses = []
        for bone in self.bones:
            if bone["dummy"]:
                parent_location, parent_rotation = poses[bone["parent"]]
                tip = parent_location + forward_axis(parent_rotation, self.group["forward"]) * self.group["dummy_length"]
                poses.append((tip, parent_rotation))
            else:
                poses.append(frame[bone["name"]])
        return poses

    def start(self, poses):
        for i, (location, _rotation) in enumerate(poses):
            self.location[i] = location.copy()
            self.previous[i] = location.copy()

    def step(self, poses, dt, dt_old, move, turn, gravity, spheres, capsules, collide=None, wind=None, gust=None):
        """One step. `collide(location, radius, animated location, location before)`, when given, takes the place of
        the node's spheres and capsules. `wind` is a velocity (cm/s, component space) that moves every bone by
        itself times `gust()` (a random factor from 0 to 2, as the plugin draws) per step."""
        group = self.group
        exponent = group["target_framerate"] * dt
        for i, bone in enumerate(self.bones):
            pose_location = poses[i][0]
            if bone["parent"] < 0:
                self.previous[i] = self.location[i]
                self.location[i] = pose_location.copy()
                continue
            p = bone["parent"]
            values = bone["settings"]
            location = self.location[i]
            velocity = (location - self.previous[i]) / dt_old
            self.previous[i] = location.copy()
            velocity *= 1.0 - values["damping"]
            location = location + velocity * dt
            if wind is not None:
                location = location + wind * (gust() * dt)
            location = location + move * (1.0 - values["world_location"])
            location = location + (turn @ self.previous[i] - self.previous[i]) * (1.0 - values["world_rotation"])
            location = location + 0.5 * gravity * dt * dt
            target = self.location[p] + (pose_location - poses[p][0])
            location = location + (target - location) * (1.0 - (1.0 - values["stiffness"]) ** exponent)
            if collide is not None:
                location = collide(location, values["radius"], pose_location, self.previous[i])
            else:
                location = push_spheres(location, values["radius"], spheres)
                location = push_capsules(location, values["radius"], capsules)
            if values["limit_angle"] > 0.0:
                offset = location - self.location[p]
                simulated = safe_normal(offset)
                animated = safe_normal(pose_location - poses[p][0])
                axis = animated.cross(simulated)
                angle = math.degrees(math.atan2(axis.length, animated.dot(simulated)))
                over = angle - values["limit_angle"]
                if over > 0.0:
                    simulated = rotate_angle_axis(simulated, -over, axis)
                    location = self.location[p] + simulated * offset.length
            if group["planar"] in ("X", "Y", "Z"):
                normal = {"X": Vector(poses[p][1].col[0]), "Y": Vector(poses[p][1].col[1]),
                          "Z": Vector(poses[p][1].col[2])}[group["planar"]]
                normal = safe_normal(normal)
                location = location - normal * (location - self.location[p]).dot(normal)
            length = (pose_location - poses[p][0]).length
            location = safe_normal(location - self.location[p]) * length + self.location[p]
            if collide is not None:
                # Restoring the length can pull the bone back under the surface it was pushed out of; the mesh and
                # the length are settled together by taking turns.
                for _turn in range(SETTLE_TURNS):
                    pushed = collide(location, values["radius"], pose_location, self.previous[i])
                    if pushed is location:
                        break
                    location = safe_normal(pushed - self.location[p]) * length + self.location[p]
            self.location[i] = location

    def result(self, poses):
        """{bone name: (rotation, location)} in component space, for every real bone of the chain."""
        return aim(self.bones, poses, self.location)


def aim(bones, poses, locations):
    """{bone name: (rotation, location)}: each parent with a single child turned by the shortest rotation from its
    posed direction to the one `locations` give, every real bone after the root at its location."""
    rotations = [rotation.copy() for _location, rotation in poses]
    for i, bone in enumerate(bones):
        p = bone["parent"]
        if p < 0:
            continue
        parent = bones[p]
        if len(parent["children"]) > 1 or parent["dummy"]:
            continue
        posed = poses[i][0] - poses[p][0]
        moved = locations[i] - locations[p]
        if posed.length <= SMALL or moved.length <= SMALL:
            continue
        if (posed.normalized() - moved.normalized()).length <= 0.0:
            continue
        delta = posed.rotation_difference(moved).to_matrix()
        rotations[p] = delta @ poses[p][1]
    found = {}
    for i, bone in enumerate(bones):
        if bone["dummy"]:
            continue
        location = poses[i][0] if bone["parent"] < 0 else locations[i]
        found[bone["name"]] = (rotations[i], location)
    return found


def settle(bones, poses, animated, collide):
    """Locations for a posed chain kept out of the body: each bone after the root follows its parent's correction,
    then takes turns of `collide` and its posed length to the parent. `animated` is the chain's animated pose, which
    sets how deep a bone may be."""
    locations = [location.copy() for location, _rotation in poses]
    for i, bone in enumerate(bones):
        p = bone["parent"]
        if p < 0:
            continue
        offset = poses[i][0] - poses[p][0]
        length = offset.length
        location = locations[p] + offset
        for _turn in range(SETTLE_TURNS + 1):
            pushed = collide(location, bone["settings"]["radius"], animated[i][0])
            if pushed is location:
                break
            location = safe_normal(pushed - locations[p]) * length + locations[p]
        locations[i] = location
    return locations


# ---------------------------------------------------------------------- the component's move

def component_move(current, previous, group):
    """(translation in cm, rotation as a 3x3) of the component since the last step, in its current space; zero over the
    teleport thresholds."""
    inverse = current.inverted_safe()
    move = (inverse @ previous.translation) * 100.0
    if move.length > group["teleport_distance"]:
        move = Vector((0.0, 0.0, 0.0))
    turn = current.to_quaternion().inverted() @ previous.to_quaternion()
    threshold = group["teleport_rotation"]
    if threshold >= 0.0 and math.degrees(turn.angle) > threshold:
        turn = Quaternion()
    return move, turn.to_matrix()


def gravity_in(current, gravity):
    """The node's gravity (Unreal world, cm/s^2) in component space, Blender's axes."""
    return current.to_quaternion().inverted() @ Vector((gravity[0], -gravity[1], gravity[2]))


def blend(a, b, alpha):
    """Two 4x4 local transforms blended as Unreal blends a node's output with its input."""
    if alpha >= 1.0:
        return b.copy()
    if alpha <= 0.0:
        return a.copy()
    return a.lerp(b, alpha)

