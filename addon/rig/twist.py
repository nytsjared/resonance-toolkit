"""The twist bones.

Every twist bone gets **one Copy Rotation, Y axis only**, blending between following its
parent and following the joint above. The ratios below are fitted to the game's own
animations across the body types, and are not to be re-derived from theory.

⚠ The constraint's **space** changes the result completely. It is the one that matches
imported game animations (`OWNER_SPACE`, `TARGET_SPACE`), and the Euler order is the other
half of the same question (`EULER_ORDER`).

The chains, as the skeletons have them rather than as the names suggest:

    Bip001{S}UpArmTwist  .1 .2      child of Bip001{S}UpperArm    3 bones on both
    Bip001{S}ForeTwist   .1 [.2]    child of Bip001{S}Forearm     2, or 3 when detected
    Bip001{S}ThighTwist  .1 [.2]    child of Bip001{S}Thigh       2, or 3 when detected
    Bip001_{S}_CalfTwist             child of Bip001_{S}_Calf      always alone on a character

Index `i` runs from 0 at the chain root, which is the end nearest the joint above -- the
shoulder for the upper arm, the hip for the thigh. That is where the influence is highest,
and it is what makes the three upper-arm bones' exact 3:2:1 come out as `(N-i)/N` for
N = 3.
"""

from . import skeleton

# Named, so Remove Rig and the rig report find them as a group.
CONSTRAINT_NAME = "WW Twist"

# The chain stems. The first bone has no number, the rest count from 1.
UPPER_ARM_STEM = "Bip001%sUpArmTwist"
FOREARM_STEM = "Bip001%sForeTwist"
THIGH_STEM = "Bip001%sThighTwist"
CALF_TWIST = "Bip001_%s_CalfTwist"
CALF_STEM = "Bip001%sCalfTwist"
# A few monsters and NPCs spell every stem with underscores, `Bip001_L_ForeTwist`; `links` reads both.
JOINED, UNDERSCORED = "Bip001%s", "Bip001_%s_"

# What each chain follows. All of these are bones on the **imported armature**:
# these are relationships inside the game skeleton, not anything the rig owns.
# ⚠ Two kinds of row, which look alike and are not:
#
#   * The forearm follows the **hand** and the calf the **foot**. Those are children of
#     the twisting bone's parent, so their LOCAL rotation *is* the joint angle. Copy it;
#     against the game's animation that lands within a degree or two, where leaving the
#     bones alone is several degrees off.
#
#   * Following the **clavicle** for the upper arm and the **pelvis** for the thigh does
#     nothing. Those are ancestors, and an ancestor's LOCAL rotation says nothing about how
#     the limb below it is rolled -- so the constraint transfers nothing at all, whatever
#     the influence.
#
# What those rows need is influence `w` leaving the bone **counter-rotated** by `w`
# relative to its parent. The bone has to resist its own parent's roll, and that parent's
# roll relative to the joint above is exactly the parent's LOCAL rotation --
# `Bip001{S}UpperArm` is a child of the clavicle, `Bip001{S}Thigh` a child of the pelvis.
# So: target the **parent**, and invert.
UPPER_ARM_TARGET = "Bip001%sUpperArm"
FOREARM_TARGET = "Bip001%sHand"
THIGH_TARGET = "Bip001%sThigh"
CALF_TARGET = "Bip001%sFoot"

# The forearm is symmetric, so which end index 0 sits at does not matter here.
FOREARM_INFLUENCE = {2: (0.33, 0.33), 3: (0.25, 0.50, 0.25)}

# A model with none of the characters' body types: a monster. Two bones share the hand's whole turn (so on 10 of the
# 13 monsters measured on their own clips; the other three are as the characters), a single one takes all of it.
FOREARM_NO_BODY = {**FOREARM_INFLUENCE, 1: (1.00,), 2: (0.50, 0.50)}

# One bone, one number.
CALF_INFLUENCE = 0.50
# The calf bones that only monsters have (`Bip001LCalfTwist`, and a second one on some) take the foot's whole turn
# between them.
CALF_MONSTER = {1: (1.00,), 2: (0.50, 0.50)}

# The upper arm's scale factor, per body type, the median over sampled animations. ⚠ This
# one is **fitted, not exact**: the shape is exact (3:2:1 every time) but the scale wanders
# 0.54-1.33 between animations on one character, and its real driver is not known. Worst
# case is about 18 degrees on the shoulder-end bone at a 90 degree roll.
UPPER_ARM_K = {
    "FemaleS": 0.72, "FemaleZ": 0.76, "FemaleMS": 0.81, "FemaleM": 0.86,
    "FemaleXL": 0.88, "MaleXL": 0.91, "MaleM": 1.00, "MaleS": 1.09,
}

# The thigh is exact, and FemaleMS is the one body type that differs.
THIGH_K = 1.00
THIGH_K_BY_BODY = {"FemaleMS": 0.70}

# A model with none of these body types (a monster) uses this: the median over 12 monsters, which spread from 0.75
# to 1.38. Their thighs and calves are as the characters'.
UPPER_ARM_DEFAULT = 0.91

# Body types where the calf ratio is **provisional**: none of the sampled animations
# moved the ankle more than about ±20 degrees, so the samples contradict each other, even
# on the sign. 0.50 is used and reported rather than quietly trusted.
CALF_PROVISIONAL = ("FemaleZ", "MaleXL", "MaleS")

# The constraint's settings. The spaces and the Euler order are named rather than inline
# because they are what matches the game's animations, not what follows from theory;
# `constrain` takes overrides for them.
OWNER_SPACE = "LOCAL"
TARGET_SPACE = "LOCAL"
EULER_ORDER = "AUTO"
MIX_MODE = "REPLACE"


def links(armature, stem, side):
    """A twist chain, root first. `Foo`, `Foo1`, `Foo2`, ... while they exist, in either spelling of the stem."""
    for spelled in (stem, stem.replace(JOINED, UNDERSCORED)):
        found = []
        for index in range(0, 8):
            name = (spelled % side) + ("" if index == 0 else str(index))
            if name not in armature.data.bones:
                break
            found.append(name)
        if found:
            return found
    return []


# ⚠ Blender clamps a Copy Rotation's influence to 0-1, and the upper-arm k for MaleS is
# **1.09**. There is no way to ask for 109% of a rotation through this channel, so it is
# clamped and reported. The cost is about 8% of the roll -- some 7 degrees at a 90 degree
# roll -- which sits inside the wander this fitted number already has (0.54-1.33 between
# animations on one character).
MAX_INFLUENCE = 1.0


def clamped(value):
    return max(0.0, min(MAX_INFLUENCE, value))


def tapered(count, scale):
    """The measured `k · (N-i)/N` as **per-bone local** influences, root first.

    ⚠ The measured ratios are absolute -- each bone's counter-rotation as a fraction of the
    limb's roll. A `LOCAL` Copy Rotation is not absolute: the chain is a parent chain, so
    every link already inherits whatever its parent did and then adds its own. Feeding
    the ratios in directly stacks them, and that is worse than leaving the link alone:
    the second thigh twist bone ends up about twice as far off as with no constraint.

    So the root takes `k` and every link after it takes the **difference** from the bone
    above, `k(N-i)/N - k(N-i+1)/N = -k/N`. A negative counter-rotation is a positive
    follow, so the sign is carried by `invert` rather than by the influence, which keeps
    every value inside Blender's 0-1.
    """
    if count <= 0:
        return ()
    step = scale / count
    return (((clamped(scale), True),)
            + tuple((clamped(step), False) for _ in range(count - 1)))


def flat(count, influences):
    """The rows that have a ratio per bone already -- forearm and calf. Never inverted."""
    return tuple((clamped(w), False) for w in influences[:count])


def chains(armature, body_type, report=None):
    """The whole twist table, resolved for this skeleton.

    Each entry is (label, [bone names root first], target, [(influence, invert)]).
    """
    out = []
    missing_k = None
    for side in skeleton.SIDES:
        upper = links(armature, UPPER_ARM_STEM, side)
        if upper:
            scale = UPPER_ARM_K.get(body_type)
            if scale is None:
                missing_k = body_type
                scale = UPPER_ARM_DEFAULT
            out.append(("upper arm %s" % side, upper, UPPER_ARM_TARGET % side,
                        tapered(len(upper), scale)))

        fore = links(armature, FOREARM_STEM, side)
        if fore:
            influence = (FOREARM_INFLUENCE if body_type else FOREARM_NO_BODY).get(len(fore))
            if influence is None:
                if report is not None:
                    report.warn("rig", "the %s forearm has %d twist bone(s), which the twist table has "
                                       "no row for -- left unconstrained"
                                       % (side, len(fore)))
            else:
                out.append(("forearm %s" % side, fore, FOREARM_TARGET % side,
                            flat(len(fore), influence)))

        thigh = links(armature, THIGH_STEM, side)
        if thigh:
            scale = THIGH_K_BY_BODY.get(body_type, THIGH_K)
            out.append(("thigh %s" % side, thigh, THIGH_TARGET % side,
                        tapered(len(thigh), scale)))

        calf = links(armature, CALF_STEM, side)
        if calf:
            shares = (CALF_INFLUENCE,) if calf == [CALF_TWIST % side] else CALF_MONSTER.get(len(calf), ())
            out.append(("calf %s" % side, calf, CALF_TARGET % side, flat(len(calf), shares)))

    over = UPPER_ARM_K.get(body_type)
    if over is not None and over > MAX_INFLUENCE and report is not None:
        report.warn("rig", "the upper-arm k for %s is %.2f, and Blender clamps a Copy "
                           "Rotation influence to 1.00 -- so the shoulder-end twist "
                           "carries about %.0f%% less roll than measured"
                           % (body_type, over, 100.0 * (over - MAX_INFLUENCE) / over))

    if missing_k is not None and report is not None:
        report.warn("rig", "there is no upper-arm k for body type %r, so %.2f was used and "
                           "the upper-arm twist will be off by however far that is"
                           % (missing_k, UPPER_ARM_DEFAULT))
    return out


def constrain(armature, body_type, report=None, owner_space=None, target_space=None,
              euler_order=None):
    """One Copy Rotation, Y only, per twist bone.

    ⚠ `Bip001_{S}_Calf` gets **nothing**. It is in the `Corrective` collection and its
    twist is zero in the game's animations; it belongs to the correctives, not here.

    `owner_space`, `target_space` and `euler_order` override the module's settings.
    Returns the bones constrained.
    """
    owner_space = owner_space or OWNER_SPACE
    target_space = target_space or TARGET_SPACE
    euler_order = euler_order or EULER_ORDER

    done, missing = [], []
    for _label, names, target, influences in chains(armature, body_type, report):
        if target not in armature.pose.bones:
            missing.append("%s (no %s to follow)" % (names[0], target))
            continue
        for name, (influence, invert) in zip(names, influences):
            pose = armature.pose.bones[name]
            for constraint in list(pose.constraints):
                if constraint.name == CONSTRAINT_NAME:
                    pose.constraints.remove(constraint)

            constraint = pose.constraints.new("COPY_ROTATION")
            constraint.name = CONSTRAINT_NAME
            constraint.target = armature
            constraint.subtarget = target
            constraint.use_x = False
            constraint.use_y = True           # the roll, and only the roll
            constraint.use_z = False
            constraint.invert_y = invert
            constraint.owner_space = owner_space
            constraint.target_space = target_space
            constraint.euler_order = euler_order
            constraint.mix_mode = MIX_MODE
            constraint.influence = influence
            done.append(name)

    if report is not None:
        if missing:
            report.warn("rig", "%d twist chain(s) found no bone to follow, so they stay "
                               "undriven: %s" % (len(missing), ", ".join(missing)))
        if done:
            report.note("%d twist bone(s) constrained, Y only, %s/%s space"
                        % (len(done), target_space, owner_space))
        if body_type in CALF_PROVISIONAL:
            report.warn("rig", "the calf twist ratio of 0.50 is **provisional** on %s: "
                               "the measured samples contradict each other there because no "
                               "sampled animation moved the ankle more than about 20 "
                               "degrees" % body_type)
    return done


def run(armature, report=None):
    """The twist bones end to end."""
    body_type = skeleton.body_type(armature, report)
    return constrain(armature, body_type, report)
