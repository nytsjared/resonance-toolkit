"""The corrective bones: which side of the joint each one is on, and the ones that can be driven.

`sides` leaves them **unconstrained**. What it does is work out, per bone, whether it
sits on the crease of the joint or on the point, because getting that backwards is a
silent error and whatever drives them needs the answer.

⚠ **The rest head cannot tell them apart.** Testing which side of the joint the
corrective bone's rest **head** falls on does not work:

  * their heads sit **on the joint**
  * their directions are **perpendicular to the bend plane**, on every body type: the
    dot against the crease bisector is zero

So the rest transform carries no front/back information at all. The weight paint does,
and the weights separate the two cleanly: the weighted centroid of each bone's vertices
lies well to one side of the bend plane.

⚠ The knee only looks "reversed" if `_F` is read as the anatomical front. `_F` is the
crease and `_B` is the point on **both** joints, on every body type and both sides; the
elbow's crease is on the front of the arm and the knee's is behind the leg. So the suffix
is a reliable crease/point indicator on every body type checked -- but the side is still
derived from the weights here, and a disagreement is reported, because other characters
may differ and the check is cheap to keep.
"""

from mathutils import Vector

from . import skeleton

CREASE = "crease"
POINT = "point"

# The joints, their two chain bones, and the correctives hanging off each.
# `_Shoulder_*` and `_Leg_*` are left out: they hang off the clavicle and the pelvis,
# which are not two-bone joints, so there is no bend plane to measure them against.
JOINTS = (
    ("elbow", "Bip001%sUpperArm", "Bip001%sForearm",
     ("Bip001_%s_Elbow_F", "Bip001_%s_Elbow_B")),
    ("knee", "Bip001%sThigh", "Bip001%sCalf",
     ("Bip001_%s_Knee_F", "Bip001_%s_Knee_B")),
)

# Below this the weighted centroid is too close to the bend plane to call.
CONFIDENT = 0.4


def direction(armature, name):
    bone = armature.data.bones.get(name)
    if bone is None:
        return None
    return (armature.matrix_world @ bone.matrix_local).to_3x3().col[1].normalized()


def crease_of(armature, upper_name, lower_name):
    """Which way the joint folds: the bisector of (-upper) and (lower)."""
    upper, lower = direction(armature, upper_name), direction(armature, lower_name)
    if upper is None or lower is None:
        return None
    bisector = -upper + lower
    if bisector.length < 1e-9:
        return None                       # dead straight: no bend to read
    return bisector.normalized()


def weighted_centre(armature, group_name):
    """Where the vertices this bone actually moves are, in world space.

    ⚠ This, and not the bone's own rest transform, is what tells the two apart -- see the
    module docstring.
    """
    total, weight = Vector((0.0, 0.0, 0.0)), 0.0
    for obj in armature.children:
        if obj.type != "MESH":
            continue
        group = obj.vertex_groups.get(group_name)
        if group is None:
            continue
        for vertex in obj.data.vertices:
            for element in vertex.groups:
                if element.group == group.index and element.weight > 0.0:
                    total += (obj.matrix_world @ vertex.co) * element.weight
                    weight += element.weight
    return total / weight if weight > 0.0 else None


def sides(armature, report=None):
    """{bone name: 'crease' | 'point'} for every corrective that can be read."""
    found, unread, disagreed = {}, [], []
    for _label, upper_stem, lower_stem, correctives in JOINTS:
        for side in skeleton.SIDES:
            crease = crease_of(armature, upper_stem % side, lower_stem % side)
            lower = armature.data.bones.get(lower_stem % side)
            if crease is None or lower is None:
                continue
            joint = (armature.matrix_world @ lower.matrix_local).to_translation()

            for stem in correctives:
                name = stem % side
                if name not in armature.data.bones:
                    continue
                centre = weighted_centre(armature, name)
                if centre is None:
                    unread.append("%s (nothing weighted to it)" % name)
                    continue
                offset = centre - joint
                dot = offset.normalized().dot(crease) if offset.length > 1e-9 else 0.0
                if abs(dot) < CONFIDENT:
                    unread.append("%s (%.2f, too near the bend plane)" % (name, dot))
                    continue

                found[name] = CREASE if dot > 0 else POINT
                # The suffix agrees with the weights on every body type checked, but
                # a character could differ -- so say so when one disagrees rather than
                # assuming either way.
                by_name = CREASE if name.endswith("_F") else POINT
                if by_name != found[name]:
                    disagreed.append("%s is named _%s but its weights are on the %s"
                                     % (name, name[-1], found[name]))

    if report is not None:
        if found:
            report.note("%d corrective bone(s) placed by their weights: %d on a crease, "
                        "%d on a point."
                        % (len(found),
                           sum(1 for v in found.values() if v == CREASE),
                           sum(1 for v in found.values() if v == POINT)))
        if disagreed:
            report.warn("rig", "%d corrective bone(s) sit on the opposite side to what "
                               "their name says: %s"
                               % (len(disagreed), "; ".join(disagreed)))
        if unread:
            report.warn("rig", "%d corrective bone(s) could not be placed, so whatever "
                               "drives them later has to ask: %s"
                               % (len(unread), ", ".join(unread)))
    return found


def run(armature, report=None):
    """The side pass end to end. It measures and reports; it constrains nothing."""
    return sides(armature, report)


# ---------------------------------------------------------------- driving them

# Named, so Remove Rig and the rig report find them as a group.
CONSTRAINT_NAME = "WW Corrective"

# In the game's animations each corrective bone's own local rotation, read against its
# joint's angle, is a straight line through the origin across body types and clips:
#
#   corrective        target (the bone below the joint)   slope
#   _Elbow_F/_B       Bip001{S}Forearm                    0.49-0.50
#   _Knee_F/_B        Bip001{S}Calf                       0.467-0.480
#   _Leg_{S}_F/B/M    Bip001{S}Thigh                      0.496-0.524
#   Bip001_{S}_Calf   Bip001{S}Calf                       0.040-0.067
#
# The elbow and knee are half the joint angle, which is the classic bisector corrective.
#
# ⚠ `_Shoulder_{S}_F/B/M` get **nothing**: their rotation does not follow the
# clavicle-to-upper-arm angle at all, and its axis wanders.
#
# ⚠ These bones **translate** as well as rotate, the `_F` ones much more than the `_B`.
# A Copy Rotation does not reproduce that, and this does not try to: the slide is left to
# the hand tweak the controls allow.
ELBOW = 0.50
KNEE = 0.47

# The calf's swing is small and body-type dependent, like the twist bones' upper-arm k.
CALF_BY_BODY = {"FemaleM": 0.047, "FemaleMS": 0.051, "FemaleS": 0.066,
                "MaleXL": 0.040, "MaleS": 0.053}
CALF_DEFAULT = 0.05

# ⚠ Each corrective turns about its **own** axis: `_F` about its local X and `_B` about
# its local Z, at the same gain. That asymmetry is the whole reason a Copy Rotation cannot
# do this job. The fourth column of `DRIVEN` below is that axis.
#
# ⚠ `Bip001_Leg_{S}_F/B/M` are **not driven**. They hold the hip's volume as the leg
# bends, and their slope is as solid as the elbow's, so a driver is what to expect; what
# is open is the axis. The left settles near a 37 degree blend of its own X and Z and the
# right near plain Z, which are not mirror images and need explaining first. A
# Transformation constraint can write two output axes, so it is expressible.
#
# ⚠ **The `_F` bones are not driven either.** They are the crease bones, and the game
# **slides** them as well as turning them: rotation alone leaves them up to 14.5 cm out of
# place, while the `_B` bones barely move. A crease bone turned 40 degrees into the joint
# without the slide that goes with it digs into the mesh: the elbow and the knee collapse.
#
# ⚠ An error metric that compares **quaternions only** cannot see the slide, so it is no
# check for these bones.
#
# ⚠ The slide does **not** reduce to a constant: `Knee_F`'s slide per degree differs by a
# factor of three between characters and sides, and normalising by bone length cannot help
# because every corrective is the same length on every body type. A slide constant wrong by
# 3x puts the bone centimetres out, the same failure as no slide, so no table is written.
SLIDE_PENDING = ("Bip001_%s_Elbow_F", "Bip001_%s_Knee_F")

DRIVEN = (
    ("Bip001_%s_Elbow_B", "Bip001%sForearm", ELBOW, "Z"),
    ("Bip001_%s_Knee_B", "Bip001%sCalf", KNEE, "Z"),
)

OWNER_SPACE = "LOCAL"
TARGET_SPACE = "LOCAL"

# ⚠ The slopes above are fitted on unsigned angles, so the sign comes from the built
# result: with -1 the driven bones land on the game's pose, while +1 turns them the wrong
# way, further off than leaving them alone.
GAIN_SIGN = -1.0


def drive(armature, body_type, report=None, gain_sign=None):
    """One Transformation constraint per corrective, from its joint.

    ⚠ **Not a Copy Rotation.** Each corrective turns about **its own** axis, and the two
    bones of one joint do not share it: `_F` turns about its local **X** and `_B` about its
    local **Z**, both by about half the joint angle. A Copy Rotation copies a rotation whole
    and cannot map one axis onto another, so built that way the correctives end up further
    from the game's pose than with no constraint at all.

    A Transformation constraint maps the joint bone's local rotation about the bend axis
    (the limbs bend about local Z) onto the corrective's own axis, with a gain. Only the
    `_B` bones and `Bip001_{S}_Calf` are driven; the `_F` ones are listed in the report.
    `gain_sign` overrides `GAIN_SIGN`. Returns the names of the bones constrained.
    """
    import math

    if gain_sign is None:
        gain_sign = GAIN_SIGN
    rows = []
    calf = CALF_BY_BODY.get(body_type)
    if calf is None:
        calf = CALF_DEFAULT
        if report is not None and body_type:
            report.warn("rig", "there is no measured calf swing for body type %r, so "
                               "%.3f was used" % (body_type, CALF_DEFAULT))
    for stem, target_stem, weight, axis in DRIVEN:
        rows.append((stem, target_stem, weight, axis))
    rows.append(("Bip001_%s_Calf", "Bip001%sCalf", calf, "Z"))

    done = []
    for stem, target_stem, weight, axis in rows:
        for side in skeleton.SIDES:
            name, target = stem % side, target_stem % side
            if name not in armature.pose.bones or target not in armature.pose.bones:
                continue
            pose = armature.pose.bones[name]
            for constraint in list(pose.constraints):
                if constraint.name == CONSTRAINT_NAME:
                    pose.constraints.remove(constraint)

            constraint = pose.constraints.new("TRANSFORM")
            constraint.name = CONSTRAINT_NAME
            constraint.target = armature
            constraint.subtarget = target
            constraint.owner_space = OWNER_SPACE
            constraint.target_space = TARGET_SPACE
            constraint.map_from = "ROTATION"
            constraint.map_to = "ROTATION"

            # The limbs bend about their own Z, so that is what is read.
            constraint.from_min_z_rot = -math.pi
            constraint.from_max_z_rot = math.pi
            setattr(constraint, "map_to_%s_from" % axis.lower(), "Z")
            span = math.pi * weight * gain_sign
            setattr(constraint, "to_min_%s_rot" % axis.lower(), -span)
            setattr(constraint, "to_max_%s_rot" % axis.lower(), span)
            done.append(name)

    if report is not None and done:
        waiting = [stem % side for stem in SLIDE_PENDING for side in skeleton.SIDES
                   if (stem % side) in armature.pose.bones]
        report.note("%d corrective bone(s) driven from their joint by a Transformation "
                    "constraint." % len(done))
        if waiting:
            report.warn("rig", "%d crease bone(s) are left undriven: the game slides them "
                               "as well as turning them, and turning them alone puts them "
                               "up to 14 cm out and digs into the mesh. They stay "
                               "hand tweaks: %s" % (len(waiting), ", ".join(waiting)))
    return done
