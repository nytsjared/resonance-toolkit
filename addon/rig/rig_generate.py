"""Rigify parameters, chain connection, and Generate.

⚠ **Snapping and generating pull against each other, and this is where it shows.**

Build Metarig snaps every metarig bone exactly onto its game counterpart, head, tail and
roll. Rigify needs its chains **connected** -- each bone's head at its parent's tail -- and
the game skeleton is not built that way: `Bip001LFoot` points wherever UEFormat's Reorient Bones
aimed it, which is not always at `Bip001LToe0`. Generating from an exactly-snapped metarig
fails outright ("Cannot connect chain - bone position is disjoint"), and generating from a
fully connected one moves bones away from the game rest.

The resolution keeps what the binding layer actually needs and gives up what it does not:

* **Every head stays exactly where Build Metarig put it.** Heads are what a Copy Transforms
  mostly has to reproduce, and they are what the binding's rest check measures first.
* **A parent's tail moves to its child's head** where a chain has to connect. That changes
  the parent's *direction*, so its rest orientation no longer matches the game bone's.

The damage is narrow: only the feet, the pelvis and the neck are affected, because
everywhere else the game already points a bone at the next joint. (`align_rolls` adds its
own offsets on the spine and the shoulders, and `mirror_rolls` turns the right arm, hand and
leg by half a turn.) The binding layer has to carry the difference; `rest_offsets` below
hands it the numbers.
"""

import math

import bpy

from ..core import naming
from . import skeleton

RIG_SUFFIX = "_Rig"
WIDGET_PREFIX = "WGT_"

# The rig types the sample is expected to carry, checked rather than written. All of
# these come configured on the full human metarig; writing over them blind would hide a
# Rigify version change instead of reporting it.
EXPECTED_TYPES = {
    "spine": "spines.basic_spine",
    "spine.004": "spines.super_head",
    "shoulder.L": "basic.super_copy", "shoulder.R": "basic.super_copy",
    "upper_arm.L": "limbs.arm", "upper_arm.R": "limbs.arm",
    "thigh.L": "limbs.leg", "thigh.R": "limbs.leg",
    "palm.01.L": "limbs.super_palm", "palm.01.R": "limbs.super_palm",
}
FINGER_ROOTS = tuple("%s.01.%s" % (base, side)
                     for base in ("thumb", "f_index", "f_middle", "f_ring", "f_pinky")
                     for side in ("L", "R"))
FINGER_TYPE = "limbs.super_finger"

# The limb bend plane, stated rather than left on `automatic`.
#
# ⚠ It is `'z'`, not `'x'`. On every body type checked, every elbow and every knee bends
# about **-Z in the bone's own frame**, both sides, never X.
#
# The cost of the wrong value is invisible until a pole target is switched on. Rigify's
# `compute_pole_angle` reads:
#
#     if self.params.rotation_axis == 'z': return 0
#     ... return -pi/2 or pi/2
#
# -- so `'x'` gives a pole angle of **±90 degrees by construction**, and every limb would
# spin 90 degrees at rest the moment the poles are turned on.
#
# ⚠ `'automatic'` is not a third option that works it out: it maps to the same main axis
# as `'x'` (`limb_rigs.py`: `if rot_axis in {'x', 'automatic'}`) and *additionally*
# re-rolls the ORG limb bones onto a computed axis. Stating `'x'` or `'z'` leaves the
# rolls alone, which is what keeps the binding's rest match exact.
ROTATION_AXIS = "rotation_axis"
ROTATION_AXIS_VALUE = "z"
AXIS_BONES = ("upper_arm.L", "upper_arm.R", "thigh.L", "thigh.R")

# And the same problem in the hand, which shows in the viewport: without a stated axis
# Xuanling's index finger curls backwards while her other four are right.
#
# `limbs.super_finger` reads its curl axis off the finger's **rest bend**, and a finger
# that is straight at rest has no bend to read -- the axis comes out of numerical noise,
# differently on each hand. Xuanling's index is straight to 0.00 degrees. FemaleZ is worse:
# every one of her fingers is under 3.3 degrees, and her middle finger reads -Z from noise
# where the other four read +Z.
#
# On every body type checked, every finger that bends readably bends about **+Z in the game
# bone's own frame**, on both hands, thumb included. So it is stated, exactly as
# the nearly straight knee's bend plane is stated above. `mirror_rolls` turns the right hand's
# bones by half a turn, so there the same curl is about -Z.
FINGER_AXIS = "primary_rotation_axis"
FINGER_AXIS_VALUE = {"L": "Z", "R": "-Z"}
# Toes -- **not** one value. The export rolls toe bones differently per
# character and per foot: Xin's bend about X (a curl about Z only moves her tips sideways),
# Younuo's about Z with her left and right feet opposite. So each toe's axis is read off its
# own rest pose (`toe_axis`): of +-X and +-Z, the one whose curl takes the tip toward the
# floor. `limbs.super_finger` curls by +(1-sy)*pi about the axis, negated for a `-` option.
TOE_AXES = (("X", 0, 1.0), ("-X", 0, -1.0), ("Z", 2, 1.0), ("-Z", 2, -1.0))
DOWN = (0.0, 0.0, -1.0)


def toe_axis(metarig, chain):
    """The `primary_rotation_axis` that curls this toe chain toward the floor."""
    from mathutils import Vector
    down = Vector(DOWN)
    bones = [metarig.data.bones[name] for name in chain]
    tip = metarig.matrix_world @ bones[-1].tail_local
    best, best_score = None, None
    for option, column, sign in TOE_AXES:
        score = 0.0
        for bone in bones:
            matrix = metarig.matrix_world @ bone.matrix_local
            axis = matrix.to_3x3().col[column].normalized() * sign
            score += axis.cross(tip - matrix.to_translation()).dot(down)
        if best_score is None or score > best_score:
            best, best_score = option, score
    return best

# The chains Rigify walks. Connecting within a chain is required; connecting across
# one -- shoulder to upper arm, say -- is not, and the sample leaves those apart on purpose.
CHAINS = (
    ("spine", "spine.001", "spine.002", "spine.003", "spine.004", "spine.005", "spine.006"),
    ("upper_arm.L", "forearm.L", "hand.L"),
    ("upper_arm.R", "forearm.R", "hand.R"),
    ("thigh.L", "shin.L", "foot.L", "toe.L"),
    ("thigh.R", "shin.R", "foot.R", "toe.R"),
) + tuple(("%s.01.%s" % (base, side), "%s.02.%s" % (base, side), "%s.03.%s" % (base, side))
          for base in ("thumb", "f_index", "f_middle", "f_ring", "f_pinky")
          for side in ("L", "R"))


# ----------------------------------------------------------------------- parameters

def check_types(metarig, report=None):
    """Read the rig types the sample set, and report anything unexpected."""
    wanted = dict(EXPECTED_TYPES)
    for name in FINGER_ROOTS:
        wanted[name] = FINGER_TYPE

    wrong = []
    for name, expected in sorted(wanted.items()):
        bone = metarig.pose.bones.get(name)
        if bone is None:
            continue                      # a body type without that bone; Build Metarig reported it
        actual = getattr(bone, "rigify_type", "")
        if actual != expected:
            wrong.append("%s is %r, expected %r" % (name, actual, expected))
    if wrong and report is not None:
        report.warn("rig", "%d Rigify type(s) are not what the addon expects, which usually "
                           "means Rigify changed: %s" % (len(wrong), "; ".join(wrong)))
    return wrong


def set_axes(metarig, report=None):
    """State the limb bend axis rather than letting Rigify infer it from a nearly straight limb."""
    done = []
    for name in AXIS_BONES:
        bone = metarig.pose.bones.get(name)
        params = getattr(bone, "rigify_parameters", None) if bone else None
        if params is None or not hasattr(params, ROTATION_AXIS):
            continue
        setattr(params, ROTATION_AXIS, ROTATION_AXIS_VALUE)
        done.append(name)
    if report is not None:
        missed = [n for n in AXIS_BONES if n not in done]
        if missed:
            report.warn("rig", "could not set %s on %s, so Rigify will infer the bend "
                               "plane from a nearly straight rest pose"
                               % (ROTATION_AXIS, ", ".join(missed)))
        else:
            report.note("%s = %r on all four limbs"
                        % (ROTATION_AXIS, ROTATION_AXIS_VALUE))
    return done


def set_finger_axes(metarig, report=None):
    """State the finger curl axis too, for the same reason as the knee.

    A finger that is straight at rest gives Rigify's `automatic` nothing to read, and the
    axis it invents is noise. That is how one finger ends up curling backwards while its
    four neighbours are right.
    """
    from . import metarig as metarig_module
    toes = {chain[0]: toe_axis(metarig, chain) for chain in metarig_module.toe_chains(metarig)
            if len(chain) > 1}
    done, refused = [], []
    for name in FINGER_ROOTS + tuple(toes):
        bone = metarig.pose.bones.get(name)
        params = getattr(bone, "rigify_parameters", None) if bone else None
        if params is None or not hasattr(params, FINGER_AXIS):
            continue
        try:
            setattr(params, FINGER_AXIS, toes.get(name) or FINGER_AXIS_VALUE[name[-1]])
        except TypeError:
            # The enum does not carry this value -- Rigify changed. Say so; do not
            # quietly leave the finger on `automatic` and let it curl backwards.
            refused.append(name)
            continue
        done.append(name)

    if report is not None:
        if refused:
            report.warn("rig", "%s would not take its value on %d finger or toe root(s), so Rigify will "
                               "infer the curl from the rest bend and a straight finger "
                               "will curl the wrong way: %s"
                               % (FINGER_AXIS, len(refused),
                                  ", ".join("%s (%r)" % (n, toes.get(n) or FINGER_AXIS_VALUE[n[-1]]) for n in refused)))
        elif done:
            fingers = [n for n in done if n not in toes]
            report.note("%s = %s on the left and %s on the right, %d finger root(s); %d toe root(s) on their own axis"
                        % (FINGER_AXIS, FINGER_AXIS_VALUE["L"], FINGER_AXIS_VALUE["R"], len(fingers),
                           len(done) - len(fingers)))
    return done


# ------------------------------------------------------------------ chain connection

def connect_chains(metarig, report=None):
    """Move each parent's tail onto its child's head, and connect them.

    ⚠ Heads are never moved. Setting `use_connect` on the child would snap the **child's
    head** onto the parent's tail, which would walk the neck 5.8 cm off `Bip001Neck`. The
    tail is moved instead, so every head stays exactly where Build Metarig put it and only the
    parent's direction changes.

    ⚠ **`use_connect` is left exactly as the sample had it.** Rigify marks a chain
    boundary by *disconnecting*: `spine.004` is deliberately disconnected from `spine.003`
    so that `spines.basic_spine` stops at the chest and `spines.super_head` starts at the
    neck. Connecting them makes the spine rig swallow the head chain, and Rigify then
    compares the wrong pair of bones and reports the chain as disjoint anyway. All it
    checks is that the two positions **coincide** -- `is_connected_position`, a 1e-5 test
    on parent tail against child head -- which moving the tail satisfies on its own.
    """
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")

    from . import metarig as metarig_module
    toes = metarig_module.toe_chains(metarig)
    joined = []
    for chain in CHAINS + tuple(toes):
        bones = [metarig.data.edit_bones.get(name) for name in chain]
        for parent, child in zip(bones, bones[1:]):
            if parent is None or child is None:
                continue
            if (parent.tail - child.head).length > 1e-6:
                parent.tail = child.head.copy()
                joined.append(parent.name)
    # Toes are new bones: Rigify walks a finger chain by its *connected* children, so
    # connect them once the positions coincide (the sample's fingers already are).
    for chain in toes:
        for name in chain[1:]:
            metarig.data.edit_bones[name].use_connect = True

    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    if joined and report is not None:
        report.note("%d parent tail(s) moved onto a child's head so Rigify can walk the "
                    "chain: %s" % (len(joined), ", ".join(sorted(set(joined)))))
    return joined


# Rigify builds a control's widget from the bone's own roll, and the game does not
# share its conventions. Each entry is (bones, the direction their Z axis should point),
# read off Rigify's own sample rather than invented.
SPINE_CHAIN = ("spine", "spine.001", "spine.002", "spine.003", "spine.004", "spine.005",
               "spine.006")
SHOULDERS = ("shoulder.L", "shoulder.R")

ROLL_TARGETS = (
    # The spine's Z points forward. On a character facing -Y that is this vector.
    # The game rolls the spine sideways and inconsistently -- the pelvis at -90 degrees
    # and the rest at +90 -- so the hips and chest widgets end up mirrored from each other.
    (SPINE_CHAIN, (0.0, -1.0, 0.0)),
    # The shoulders' Z points up, on both sides. ⚠ The game's **right** clavicle is rolled
    # a half turn from its left: on Luhesi, `shoulder.L` is at -8.6 degrees with Z up and
    # `shoulder.R` at -171.4 with Z **down**. That is what makes one shoulder
    # widget loop the opposite way from the other.
    (SHOULDERS, (0.0, 0.0, 1.0)),
)


def align_rolls(metarig, report=None):
    """Roll the bones whose widgets Rigify orients from the roll.

    ⚠ This is **not** purely cosmetic, whatever it looks like in the viewport: rolling a
    bone changes its rest orientation, so `ORG-spine.001` and `ORG-shoulder.R` go from
    matching the game exactly to being 90 and 171 degrees off it. That is affordable only
    because the binding layer has to carry a rest difference on the spine anyway (from
    connecting the chains) and a baked inverse carries 171 degrees no differently from 0.1.

    Deliberately confined to the spine and the shoulders -- the two places the game's roll
    is visibly wrong for Rigify. The limbs and fingers keep the game's roll, but for the half
    turn `mirror_rolls` gives the right side.
    """
    from mathutils import Vector

    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")

    rolled = []
    for names, target in ROLL_TARGETS:
        for name in names:
            bone = metarig.data.edit_bones.get(name)
            if bone is None:
                continue
            bone.align_roll(Vector(target))
            rolled.append(name)

    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    if rolled and report is not None:
        report.note("%d bone(s) rolled to Rigify's own convention so their widgets sit "
                    "square: %s" % (len(rolled), ", ".join(rolled)))
    return rolled


def mirror_rolls(metarig, report=None):
    """Turn each right arm, hand, finger, leg and toe bone that rests half a turn away from its left one's mirror
    image. Returns the names of the bones that carry the turn.

    The game rolls its right limbs like its left ones instead of mirroring them. Blender's X-Axis Mirror and Paste
    Flipped expect a mirrored roll: without it the other arm moves the opposite way. The turn is exactly half a turn,
    so a bone is either the game's rest or the game's rest turned round, and running this twice changes nothing.
    """
    from mathutils import Vector
    from . import metarig as metarig_module

    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")
    turned = []
    for chain in CHAINS + tuple(metarig_module.toe_chains(metarig)):
        for name in chain:
            left = metarig.data.edit_bones.get(name[:-1] + "L") if name.endswith(".R") else None
            right = metarig.data.edit_bones.get(name)
            if left is None or right is None:
                continue
            if right.z_axis.dot(Vector((-left.z_axis.x, left.z_axis.y, left.z_axis.z))) < 0.0:
                right.roll += math.pi
                turned.append(name)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    if turned and report is not None:
        report.note("%d right-side bone(s) turned by half a turn, so mirrored posing works" % len(turned))
    return turned


# The right foot's roll control and the four hidden bones that carry its roll; the second's limit has a direction.
HEEL_CONTROL = "foot_heel_ik.R"
HEEL_ROLL_BACK = "MCH-heel.02_roll2.R"
HEEL_BONES = (HEEL_CONTROL, "MCH-heel.02_roll1.R", HEEL_ROLL_BACK, "MCH-heel.02_rock1.R", "MCH-heel.02_rock2.R")


def mirror_heel_roll(rig, report=None):
    """Turn the right heel control by half a turn on the generated rig, so rolling both feet mirrored works.

    With `rotation_axis = 'z'` Rigify points both heel controls' roll axis to the same side of the world instead of
    mirroring it. The hidden bones copy the control's local rotation, so they turn with it, as does the toe's hidden
    parent, which copies one of them whole; the limit that lets the backward roll through swaps its sign.
    """
    from mathutils import Vector

    bones = rig.data.bones
    if any(name not in bones for name in HEEL_BONES) or HEEL_CONTROL[:-1] + "L" not in bones:
        return False
    left, right = (bones[n].matrix_local.to_3x3().col[2] for n in (HEEL_CONTROL[:-1] + "L", HEEL_CONTROL))
    if right.dot(Vector((-left.x, left.y, left.z))) >= 0.0:
        return False
    limits = [c for c in rig.pose.bones[HEEL_ROLL_BACK].constraints if c.type == "LIMIT_ROTATION"]
    if len(limits) != 1:
        if report is not None:
            report.warn("rig", "the right heel control is not set up as expected, so rolling both feet mirrored "
                               "turns them opposite ways")
        return False

    followers = [b.name for b in rig.pose.bones if b.name not in HEEL_BONES and any(
        c.type == "COPY_TRANSFORMS" and c.subtarget in HEEL_BONES for c in b.constraints)]
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name in HEEL_BONES + tuple(followers):
        rig.data.edit_bones[name].roll += math.pi
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    limit = limits[0]
    limit.min_z, limit.max_z = -limit.max_z, -limit.min_z
    flush(rig)
    return True


def rest_angle(theirs, ours, name):
    """Degrees between a rig bone's rest rotation and its game bone's, less the half turn `mirror_rolls` gives a
    right-side bone."""
    from mathutils import Quaternion

    if name.endswith(".R") and name not in SHOULDERS and (theirs.to_matrix().col[2]).dot(ours.to_matrix().col[2]) < 0.0:
        theirs = theirs @ Quaternion((0.0, 1.0, 0.0), math.pi)
    angle = math.degrees(theirs.rotation_difference(ours).angle)
    # `Quaternion.angle` runs to 2π; the rotation between two frames is never more
    # than half a turn, so fold the far half back.
    return min(angle, 360.0 - angle)


def rest_offsets(metarig, armature, features):
    """What the binding layer has to carry: each mapped bone's rest rotation difference, in degrees, beside the right
    side's half turn.

    Zero for everything the game already points at the next joint, which is most of it.
    """
    from . import metarig as metarig_module

    offsets = {}
    for metarig_name, game_name in metarig_module.name_map(features):
        bone = metarig.data.bones.get(metarig_name)
        game = armature.data.bones.get(game_name)
        if bone is None or game is None:
            continue
        theirs = (metarig.matrix_world @ bone.matrix_local).to_quaternion()
        ours = (armature.matrix_world @ game.matrix_local).to_quaternion()
        angle = rest_angle(theirs, ours, metarig_name)
        if angle > 1e-3:
            offsets[metarig_name] = angle
    return offsets


# The bones allowed to pull away from the game rest: the spine and the feet, whose tails
# `connect_chains` moves, and the spine and the shoulders, which `align_rolls` rolls.
# Everywhere else the game already points a bone at the next joint and shares Rigify's
# roll, so the rest match stays exact on every body type; anything else is a bug.
OFFSET_ALLOWED = SPINE_CHAIN + SHOULDERS + ("foot.L", "foot.R")


def unexpected_offsets(offsets):
    """Any rest offset outside the spine, the shoulders and the feet -- which is a bug."""
    return {name: angle for name, angle in offsets.items()
            if name not in OFFSET_ALLOWED}


# The elbow and knee pole targets. Rigify generates them and then hides them:
# `pole_vector` drives both the `hide` on the pole control and the `mute` on the two IK
# constraints, so with it off the limb is steered by rotating the IK control instead. It
# ships off, which reads as the controls being missing.
POLE_PROPERTY = "pole_vector"

# The four bones carrying each limb's animator switches -- the pole toggle and the stretch
# slider both live here.
LIMB_PARENTS = ("upper_arm_parent.L", "upper_arm_parent.R",
                "thigh_parent.L", "thigh_parent.R")
POLE_PARENTS = LIMB_PARENTS

# Rigify's stretchy IK, off by default.
#
# ⚠ `IK_Stretch = 0` can seem to change nothing, for the same reason as the pole mute: the
# property drives a constraint's `influence` through a driver, and a driver does not
# re-run on `view_layer.update()` alone. With the object tagged and the torso dragged
# 0.9 m from pinned IK hands:
#
#                        default   IK_Stretch = 0
#   upper_arm_ik.L scale    2.12          1.04
#   thigh_ik.L scale        1.55          1.04
#   ORG-hand.L from the
#   game hand             0.5170 m      0.0163 m
#
# Stretchy IK's two symptoms come from that first column: the IK control widgets balloon, and
# anything parented to the rig's hand -- Piao, sleeve accessories -- is dragged half a
# metre from where the game hand actually is, stretching the mesh between them.
#
# The residual 1.04 is Rigify's own `bias=1.035` in `rig_ik_mch_stretch_limit`: it allows
# 3.5% past full extension on purpose. The solver used that slack in every bent pose too,
# which put the feet 3 cm off their controls; `solid_limbs` takes it away while the switch is 0.
#
# It stays an animator switch. Turning it back up restores stretchy IK, and the binding's
# Copy Rotation and the chain roots' `inherit_scale` still keep the mesh from inflating
# when it is on.
IK_STRETCH_PROPERTY = "IK_Stretch"

# Each pole control, and the two ORG bones whose bend it has to sit in front of.
POLE_LIMBS = {
    "upper_arm_ik_target.L": ("ORG-upper_arm.L", "ORG-forearm.L"),
    "upper_arm_ik_target.R": ("ORG-upper_arm.R", "ORG-forearm.R"),
    "thigh_ik_target.L": ("ORG-thigh.L", "ORG-shin.L"),
    "thigh_ik_target.R": ("ORG-thigh.R", "ORG-shin.R"),
}


# How square the limb has to sit before the pole angle is called right. The binding's rest
# check uses the same 0.01 degrees.
POLE_TOLERANCE = math.radians(0.01)


def limb_error(rig, upper_name):
    """How far switching the pole on has twisted this limb off its own rest, in radians.

    The rig is in its rest *pose*, so this is zero on a limb whose pole angle is right:
    the IK is live either way and solves to the rest bend. Anything else is the pole
    pulling the chain round.
    """
    bone = rig.data.bones.get(upper_name)
    pose = rig.pose.bones.get(upper_name)
    if bone is None or pose is None:
        return 0.0
    rest = (rig.matrix_world @ bone.matrix_local).to_quaternion()
    now = (rig.matrix_world @ pose.matrix).to_quaternion()
    angle = rest.rotation_difference(now).angle
    return min(angle, 2.0 * math.pi - angle)


# Rigify generates the head holding its own world rotation (`head_follow` 0) and the
# neck half-way (`neck_follow` 0.5), so turning the torso leaves the head staring where it
# was. Both follow the torso fully instead; the sliders stay in the rig's own UI.
TORSO = "torso"
FOLLOW = {"neck_follow": 1.0, "head_follow": 1.0}


def follow_torso(rig, report=None):
    """Make the neck and head turn with the torso. Returns the properties set."""
    pose = rig.pose.bones.get(TORSO)
    if pose is None:
        if report is not None:
            report.warn("rig", "the rig has no %s bone, so the head does not follow it" % TORSO)
        return []
    done = []
    for name, value in FOLLOW.items():
        if name not in pose.keys():
            if report is not None:
                report.warn("rig", "%s has no %s property to set" % (TORSO, name))
            continue
        pose[name] = value
        done.append(name)
    rig.update_tag()
    return done


def enable_poles(rig, report=None):
    """Switch the pole targets on, which Rigify does not do by default.

    ⚠ Rigify's own toggle (`rig_ui`'s Toggle Pole) wraps this in an fk2ik/ik2fk bake. That
    is there to carry a **current pose** across the switch, because turning the pole on
    re-derives the elbow from `pole_angle`. Here the rig has just been generated and is in
    its rest pose, so there is no pose to carry -- but the re-derivation is still real, so
    the binding's rest check is what proves this did not bend anything.
    """
    done, missing = [], []
    for name in POLE_PARENTS:
        bone = rig.pose.bones.get(name)
        if bone is None or POLE_PROPERTY not in bone.keys():
            missing.append(name)
            continue
        bone[POLE_PROPERTY] = True
        done.append(name)

    flush(rig)          # the mute drivers, before anything measures the limbs
    turned = fix_pole_angles(rig, report)

    # The `hide` on each pole control is driven from the property, so it has to be
    # re-evaluated before the control actually appears.
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)

    if report is not None:
        if missing:
            report.warn("rig", "%d limb(s) have no %s switch, so their pole target stays "
                               "hidden and the elbow or knee is steered by rotating the "
                               "IK control: %s"
                               % (len(missing), POLE_PROPERTY, ", ".join(missing)))
        if done:
            report.note("pole targets on for %d limb(s), %d of them turned half a turn "
                        "to the side the elbow actually bends"
                        % (len(done), turned))
    return done


def flush(obj=None):
    """Re-evaluate drivers and the IK solve.

    ⚠ `view_layer.update()` is not enough, and neither is `frame_set` on its own.
    `pole_vector` drives the `mute` on the pole IK constraints; without tagging the object
    the constraint stays muted after the property is set, and anything that then measures
    the limb is measuring a rig whose poles are not live yet. That reads as "the poles are
    fine", and a solve pass then believes it has nothing to do.
    """
    if obj is not None:
        obj.update_tag()
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(bpy.context.scene.frame_current)
    bpy.context.view_layer.update()


def disable_ik_stretch(rig, report=None):
    """Clamp each limb's IK to its own length. See `IK_STRETCH_PROPERTY`."""
    done, missing = [], []
    for name in LIMB_PARENTS:
        bone = rig.pose.bones.get(name)
        if bone is None or IK_STRETCH_PROPERTY not in bone.keys():
            missing.append(name)
            continue
        bone[IK_STRETCH_PROPERTY] = 0.0
        done.append(name)

    flush(rig)          # ⚠ a driver, so the object has to be tagged

    if report is not None:
        if missing:
            report.warn("rig", "%d limb(s) have no %s slider, so an out-of-reach IK "
                               "target will stretch them and drag anything parented to "
                               "the hand or foot with it: %s"
                               % (len(missing), IK_STRETCH_PROPERTY, ", ".join(missing)))
        if done:
            report.note("%s = 0 on %d limb(s); stretchy IK is an animator switch, not a "
                        "default" % (IK_STRETCH_PROPERTY, len(done)))
    return done


def solid_limbs(rig, report=None):
    """Let the IK lengthen a limb only while that limb's `IK_Stretch` is up. Rigify leaves the solver a little stretch
    even at 0, which the model's own bones do not follow, so its feet and hands would miss their controls."""
    done = []
    for bone in rig.pose.bones:
        if bone.ik_stretch <= 0.0 or not any(c.type == "IK" for c in bone.constraints):
            continue
        side = bone.name[-2:]
        chain = [bone] + ([bone.parent] if bone.parent is not None and bone.parent.ik_stretch > 0.0 else [])
        switch = "thigh_parent" if "shin" in bone.name else "upper_arm_parent" if "forearm" in bone.name else None
        owner = rig.pose.bones.get((switch or "") + side)
        if owner is None or IK_STRETCH_PROPERTY not in owner.keys():
            continue
        for link in chain:
            curve = link.driver_add("ik_stretch")
            curve.driver.type = "SCRIPTED"
            variable = curve.driver.variables.new()
            variable.name = "stretch"
            variable.type = "SINGLE_PROP"
            variable.targets[0].id = rig
            variable.targets[0].data_path = '%s["%s"]' % (owner.path_from_id(), IK_STRETCH_PROPERTY)
            curve.driver.expression = "%g * stretch" % link.ik_stretch
            done.append(link.name)
    flush(rig)
    if report is not None:
        report.note("%d IK bone(s) keep their length while IK_Stretch is 0" % len(done))
    return done


def fix_pole_angles(rig, report=None):
    """Turn each pole until switching it on stops moving the limb.

    ⚠ Solved, not predicted. Rigify's `compute_pole_angle` returns 0 for
    `rotation_axis = 'z'`, and on these skeletons that is half a turn out -- every limb
    spins 180 degrees at rest the moment the poles come on. Predicting the correction from
    the bend geometry gets the arms right and the legs wrong, because what Blender's
    `pole_angle` is measured from is not what it looks like it is.

    So the criterion is the one actually wanted: **the limb must not move**. Measure how
    far it twisted, try that correction each way, and keep whichever lands it back on its
    rest. One step converges because pole angle maps straight onto the chain's roll.
    """
    stubborn, turned = [], 0
    for bone in rig.pose.bones:
        for constraint in bone.constraints:
            if constraint.type != "IK" or not constraint.pole_target:
                continue
            limb = POLE_LIMBS.get(constraint.pole_subtarget)
            if limb is None:
                continue

            upper = limb[0]
            error = limb_error(rig, upper)
            if error <= POLE_TOLERANCE:
                continue

            start = constraint.pole_angle
            best, best_error = start, error
            for candidate in (start + error, start - error):
                constraint.pole_angle = candidate
                flush(rig)
                now = limb_error(rig, upper)
                if now < best_error:
                    best, best_error = candidate, now
                if now <= POLE_TOLERANCE:
                    break
            constraint.pole_angle = best
            flush(rig)

            if best_error <= POLE_TOLERANCE:
                turned += 1
            else:
                stubborn.append("%s (%.1f deg)" % (constraint.pole_subtarget,
                                                   math.degrees(best_error)))

    if stubborn and report is not None:
        report.warn("rig", "%d pole target(s) could not be turned to leave their limb on "
                           "its rest, so that limb sits twisted with the pole on: "
                           "%s" % (len(stubborn), ", ".join(stubborn)))
    return turned


# --------------------------------------------------------------------------- the knees and elbows

LEGS = (("thigh.L", "shin.L"), ("thigh.R", "shin.R"))
KNEE_BEND = 0.001       # how far in front of the hip-ankle line a corrected knee sits, over the leg's length
ARMS = (("upper_arm.L", "forearm.L"), ("upper_arm.R", "forearm.R"))
ELBOW_BEND = 0.001      # the least an elbow sits off the shoulder-wrist line, over the arm's length


def knees_forward(metarig, report=None):
    """Give a leg that rests bent backward a slight forward bend. Returns the bones changed.

    Rigify puts the knee's pole on the side the leg already bends to and the IK keeps bending that way, so a
    knee resting a few millimetres behind the hip-ankle line gets its pole behind and folds backward. Only the metarig
    knee moves, along the front-back line; the binding carries the small rest difference. A knee already in front is
    left alone. The metarig is in the model's own space, where the front is -Y.
    """
    from mathutils import Vector

    def forward(knee, on_line, length):
        if (knee - on_line).y < 0.0:
            return None
        return Vector((knee.x, on_line.y - KNEE_BEND * length, knee.z))

    changed = _move_joints(metarig, LEGS, forward)
    if changed and report is not None:
        report.note("%s rested bent backward; the rig's knees sit slightly forward so their poles are in front"
                    % ", ".join(changed))
    return changed


def elbows_bent(metarig, report=None):
    """Give an arm that rests all but straight a slight bend, to the side it already leans. Returns the bones changed.

    The IK cannot start folding a straight arm: the hand control moves away and the arm stays put, then snaps. An
    elbow with a bend of its own is left alone, and one exactly on the line bends backward (+Y).
    """
    from mathutils import Vector

    def bent(elbow, on_line, length):
        lean = elbow - on_line
        if lean.length >= ELBOW_BEND * length:
            return None
        side = lean.normalized() if lean.length > 1e-6 else Vector((0.0, 1.0, 0.0))
        return on_line + side * (ELBOW_BEND * length)

    changed = _move_joints(metarig, ARMS, bent)
    if changed and report is not None:
        report.note("%s rested straight; the rig's elbows are slightly bent so the arms fold with their controls"
                    % ", ".join(changed))
    return changed


def _move_joints(metarig, limbs, place_of):
    """Move the middle joint of each limb to `place_of(joint, nearest point on the limb's line, limb length)`, which
    is None to leave it; the bones keep their roll. Returns the bones changed."""
    from mathutils.geometry import intersect_point_line

    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")
    changed = []
    for upper_name, lower_name in limbs:
        upper, lower = (metarig.data.edit_bones.get(n) for n in (upper_name, lower_name))
        if upper is None or lower is None:
            continue
        start, joint, end = upper.head.copy(), lower.head.copy(), lower.tail.copy()
        on_line, _factor = intersect_point_line(joint, start, end)
        place = place_of(joint, on_line, (end - start).length)
        if place is None:
            continue
        rolls = upper.z_axis.copy(), lower.z_axis.copy()
        upper.tail = place
        lower.head = place
        upper.align_roll(rolls[0])
        lower.align_roll(rolls[1])
        changed += [upper_name, lower_name]
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    return changed


# ------------------------------------------------------------------------- generate

def generate(metarig, character, report=None):
    """Run Rigify, then rename everything so two characters cannot collide."""
    before = set(bpy.data.objects.keys())
    collections_before = set(bpy.data.collections.keys())

    bpy.context.view_layer.objects.active = metarig
    metarig.select_set(True)
    try:
        bpy.ops.pose.rigify_generate()
    except RuntimeError as error:
        if report is not None:
            # Rigify's own errors, verbatim. They name the bone and the reason.
            report.warn("rig", "Rigify could not generate: %s"
                               % str(error).strip().splitlines()[0])
        return None

    made = [o for o in bpy.data.objects if o.name not in before]
    rig = next((o for o in made if o.type == "ARMATURE"), None)
    if rig is None:
        if report is not None:
            report.warn("rig", "Rigify generated no armature")
        return None

    # Never leave Rigify's default name. Two finished characters appended into one
    # scene would both be called `rig`.
    rig.name = character + RIG_SUFFIX
    rig.data.name = rig.name

    # Rigify leaves a new rig at the world's centre. On the metarig, which sits on the
    # character, the controls line up with their bones wherever the character was moved.
    rig.matrix_world = metarig.matrix_world.copy()
    bpy.context.view_layer.update()

    # Likewise the widget collection, which Rigify shares between rigs.
    widgets = [o for o in made if o.type == "MESH"]
    if widgets:
        move_widgets(widgets, character, collections_before)

    if report is not None:
        org = sum(1 for b in rig.data.bones if b.name.startswith("ORG-"))
        report.note("%s generated: %d bones, %d ORG, %d widget(s)"
                    % (rig.name, len(rig.data.bones), org, len(widgets)))
    return rig


def collect_chain_controls(rig, armature, report=None):
    """The chain controls into bone collections named after the skeleton's groups (`Hair`,
    `Skirt`, ...), then `insulate_chain_controls` on all of them. Returns {group: count}.

    ⚠ Rigify puts a `basic.raw_copy` control in **no collection at all**. When physics does
    the work the user just hides the controls, and that is per collection, so without this
    there is nothing to hide. Visible, unlike `Bind` and `ORG`: these are meant to be posed.
    """
    from . import metarig, skeleton

    grouped = skeleton.classify_all(armature)
    made, every = {}, []
    for group in metarig.CHAIN_COLLECTIONS:
        names = [n for n in grouped.get(group, ()) if n in rig.data.bones]
        if not names:
            continue
        collection = rig.data.collections_all.get(group)
        if collection is None:
            collection = rig.data.collections.new(group)
        for name in names:
            collection.assign(rig.data.bones[name])
        collection.is_visible = True
        made[group] = len(names)
        every.extend(names)

    insulate_chain_controls(rig, every, report)

    if made and report is not None:
        report.note("%d chain control(s) collected on the rig as %s, visible and "
                    "hideable per group"
                    % (sum(made.values()),
                       ", ".join("%s %d" % kv for kv in sorted(made.items()))))
    return made


def insulate_chain_controls(rig, names, report=None):
    """Stop a chain control inheriting the body's IK stretch.

    ⚠ This is the body's inflation arriving by another road. The body binding keeps the
    body from inflating by never copying scale; the chain binding uses Copy Transforms so
    hair can be scaled by hand, and a chain control hanging off a limb inherits whatever
    that limb is doing. Moving `torso` away from pinned IK targets stretches an upper arm
    to more than twice its length, and a cape hanging off the forearm inherits that scale
    and hands it to the mesh.

    `inherit_scale = 'NONE'` on each chain **root** fixes it at the boundary. Roots only:
    inside a chain the default is kept, so scaling a hair root still scales the whole
    strand, which is the thing the chain controls exist to allow.
    """
    chain = set(names)
    roots = []
    for name in names:
        bone = rig.data.bones.get(name)
        if bone is None:
            continue
        parent = bone.parent
        if parent is not None and parent.name in chain:
            continue                      # inside a chain, not at its boundary
        bone.inherit_scale = "NONE"
        roots.append(name)

    if roots and report is not None:
        report.note("%d chain root(s) set to inherit no scale, so a stretched limb or "
                    "spine cannot inflate the hair" % len(roots))
    return roots


def move_widgets(widgets, character, collections_before):
    """The generated widgets into `WGT_<Char>`, inside `<Char>`, hidden."""
    from ..importer import finish

    name = WIDGET_PREFIX + character
    scene = bpy.context.scene
    target = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if target not in scene.collection.children_recursive:
        scene.collection.children.link(target)
    finish.nest(scene, character, target)

    for widget in widgets:
        for collection in list(widget.users_collection):
            if collection != target:
                collection.objects.unlink(widget)
        if widget.name not in target.objects:
            target.objects.link(widget)

    for view_layer in scene.view_layers:
        layer = finish.layer_for(view_layer.layer_collection, target)
        if layer is not None:
            layer.exclude = True

    # Rigify's own widget collection is left behind empty; take it out again.
    for made in [c for c in bpy.data.collections if c.name not in collections_before]:
        if made is not target and not made.objects and not made.children:
            bpy.data.collections.remove(made)
    return target


# -------------------------------------------------------------------------------- the run

def existing(character):
    """The generated rig this character already has, or None."""
    return naming.find(bpy.data.objects, character + RIG_SUFFIX)


def run(metarig, armature, character, report=None):
    """Rigify parameters, chain connection and Generate end to end. Returns (rig, rest offsets).

    On the generated rig: IK stretch off, poles on, neck and head following the torso, and
    the chain controls collected.
    """
    features = skeleton.detect(armature)

    check_types(metarig, report)
    mirror_rolls(metarig, report)       # before the toes' axes are read off their rolls
    set_axes(metarig, report)
    set_finger_axes(metarig, report)
    connect_chains(metarig, report)
    align_rolls(metarig, report)
    bent = knees_forward(metarig, report) + elbows_bent(metarig, report)

    offsets = rest_offsets(metarig, armature, features)
    if offsets and report is not None:
        worst = sorted(offsets.items(), key=lambda kv: -kv[1])
        report.warn("rig", "%d bone(s) no longer match the game rest after connecting the "
                           "chains, worst %.1f deg on %s -- the binding layer has to carry this"
                           % (len(offsets), worst[0][1],
                              ", ".join("%s %.1f deg" % kv for kv in worst[:4])))
        stray = {n: a for n, a in unexpected_offsets(offsets).items() if n not in bent}
        if stray:
            report.warn("rig", "and %d of them are outside the spine, the shoulders and the feet, which "
                               "is not supposed to happen: %s"
                               % (len(stray), ", ".join("%s %.1f deg" % kv
                                                        for kv in sorted(stray.items()))))

    rig = generate(metarig, character, report)
    if rig is not None:
        mirror_heel_roll(rig, report)
        disable_ik_stretch(rig, report)
        solid_limbs(rig, report)
        enable_poles(rig, report)
        follow_torso(rig, report)
        collect_chain_controls(rig, armature, report)
    return rig, offsets
