"""The binding layer: the generated rig drives the imported armature.

⚠ **The two obvious bindings do not work in Blender.**

**One Copy Transforms, World space, targeting ORG is wrong at rest.** Connecting the
metarig's chains before Generate moves the rest of the spine and the feet away from the
game's: the feet land 171.6 degrees out, the right clavicle 170.3, the pelvis 116.6. That
is the character deformed before anything has been posed.

⚠ The fingers would join them if Rigify were left to guess: with `primary_rotation_axis`
on `automatic`, `limbs.super_finger` re-rolls each finger onto a bend plane it guesses
from the rest curl. The Rigify parameters state the axis, so Rigify leaves the rolls alone
and the fingers' ORG bones keep the game's rest (turned half round on the right hand, so mirrored posing works). Do not rely on "ORG keeps the metarig's
rest" beyond that -- it holds for the fingers only because the stated axis stops Rigify
guessing.

⚠ **And a `Child Of` with a baked inverse -- the obvious fix -- is worse.** It is right at
rest and wrong the moment the rig moves: 51 of 52 bones off, by up to 105 degrees and 1.08
metres. A `Child Of` *composes* with the incoming matrix, and on a game skeleton the
incoming matrix already carries the motion of every constrained ancestor, so each bone
applies its parents' rotation a second time. Copy Transforms replaces the matrix instead,
which is why it is immune.

What actually works, measured at 0 of 52 off both at rest and posed: **bake the rest
difference into a bone** rather than into a constraint. Each driven game bone gets a
`BIND-` bone parented to its `ORG-` counterpart and sat exactly on the game bone's rest,
which is `(ORG rest)⁻¹ · (game rest)` expressed as parenting. It reduces to a bone sitting
on top of ORG wherever the rests already agree, so there is one code path rather than a
threshold.

⚠ And the constraint is a **Copy Rotation**, not a Copy Transforms -- plus a Copy Location
on the torso side only. `constrain` below says why: copying scale inflates the mesh, and
copying a limb's position stretches it. Both show in the viewport.
"""

import math

import bpy

from ..mech import mech_rig
from . import metarig, rig_generate, skeleton

# One bone per driven game bone, named after it so the mapping reads off the
# outliner. `BIND-` is ours; Rigify owns `ORG-`, `DEF-`, `MCH-` and `WGT-`.
BIND_PREFIX = "BIND-"
BIND_COLLECTION = "Bind"
ORG_PREFIX = "ORG-"

# The root row of the table. Everything else comes from the metarig's name map.
ROOT_CONTROL = "root"
ROOT_BONE = skeleton.CORE_BONES[0]

# Named, so Remove Rig and the rig report find them as a group, rather than Blender's
# default "Copy Rotation".
CONSTRAINT_NAME = "WW Bind"
LOCATION_CONSTRAINT_NAME = "WW Bind Location"

# The bones whose **position** the rig dictates as well as their rotation. Ticking
# these off one at a time: the root, so the character can be moved and turned; the pelvis
# and the spine, so the torso controls translate and the spine can stretch the way Rigify
# means it to; the clavicles, which move with the torso and never stretch.
#
# Everything else -- the arms, the legs, the fingers -- takes its rotation only, and its
# position from the game skeleton's own bone lengths. That is what stops an over-extended
# IK from pulling a limb apart. Measured: with the position copied too, pulling `hand_ik.L`
# 1.2 m out of reach gives a shoulder-to-hand span of 1.55 m against a rest 0.41 m.
LOCATION_TARGETS = frozenset(rig_generate.SPINE_CHAIN + rig_generate.SHOULDERS)

# The rest check's tolerance. A mismatch reads later as a subtle twist, not an error.
REST_TOLERANCE = 1e-4
MECHA_REST_TOLERANCE = 1e-3     # below a mecha limb -- see `rest_mismatch`
ANGLE_TOLERANCE = 0.01

# The hair, skirt and Piao binding, kept apart from the body's on purpose.
#
# ⚠ Its own constraint name so it can be muted **separately**. A physics addon driving the
# hair on the imported armature is arguing with a live Copy Transforms and loses silently;
# without a separate group, choosing physics would mean deleting hundreds of constraints
# by hand.
CHAIN_CONSTRAINT_NAME = "WW Bind Chain"


# ------------------------------------------------------------------------ the table

def pairs(armature, rig, features):
    """(game bone, the rig bone it follows), for every bone the rig drives.

    Twists, correctives, chains, sockets and `Facial_*` are not here.
    They inherit through the imported armature's own parenting, which is why this is
    about 45 constraints and not 330.
    """
    wanted = [(ROOT_BONE, ROOT_CONTROL)]
    wanted += [(game, ORG_PREFIX + name) for name, game in metarig.name_map(features)]

    found, missing = [], []
    for game, target in wanted:
        if game not in armature.pose.bones and target not in rig.pose.bones:
            continue            # a finger or toe this skeleton does not have; Build Metarig left it out
        if game not in armature.pose.bones:
            missing.append("%s (no such game bone)" % game)
        elif target not in rig.pose.bones:
            missing.append("%s (the rig has no %s)" % (game, target))
        else:
            found.append((game, target))
    return found, missing


# ------------------------------------------------------------------- the bind bones

def bind_bones(rig, armature, mapped, report=None):
    """A bone per pair, parented to its rig bone and sat on the game bone's rest.

    Edit mode on the **generated rig**, which is ours. The imported armature never enters
    edit mode, and it is only read here, through `matrix_local` in object mode.
    """
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")

    made = []
    for game, target in mapped:
        name = BIND_PREFIX + game
        existing = rig.data.edit_bones.get(name)
        if existing is not None:
            rig.data.edit_bones.remove(existing)

        bone = armature.data.bones[game]
        rest = rig.matrix_world.inverted() @ armature.matrix_world @ bone.matrix_local

        edit = rig.data.edit_bones.new(name)
        # A new bone is zero length, and `matrix` will not take on one. Seed it with any
        # non-degenerate head and tail first; the matrix then sets head, direction and
        # roll together, the way Build Metarig snaps the metarig.
        edit.head = (0.0, 0.0, 0.0)
        edit.tail = (0.0, 1.0, 0.0)
        edit.matrix = rest
        edit.length = max(bone.length, 1e-4)
        edit.parent = rig.data.edit_bones[target]
        edit.use_connect = False
        edit.use_deform = False           # deformation is the imported armature's job
        made.append(edit.name)

    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous

    collect(rig, made)
    if report is not None:
        report.note("%d bind bone(s) added to %s, each parented to the rig bone it "
                    "passes on and sat on the game bone's rest" % (len(made), rig.name))
    return made


def collect(rig, names):
    """The bind bones into their own collection, hidden. They are plumbing."""
    collection = rig.data.collections_all.get(BIND_COLLECTION)
    if collection is None:
        collection = rig.data.collections.new(BIND_COLLECTION)
    for name in names:
        bone = rig.data.bones.get(name)
        if bone is not None:
            collection.assign(bone)
    collection.is_visible = False
    return collection


# ------------------------------------------------------------------- the constraints

def copies_location(game, target):
    """Whether the rig dictates this bone's position as well as its rotation."""
    return game == ROOT_BONE or target[len(ORG_PREFIX):] in LOCATION_TARGETS


def constrain(armature, rig, mapped, report=None):
    """Copy Rotation, World space, per driven game bone, and Copy Location on the
    torso side of the `LOCATION_TARGETS` split.

    ⚠ **Not Copy Transforms**, which copies scale as well. Rigify's IK chain carries a
    *uniform* scale once the target is out of reach -- measured at 3.81 on `ORG-upper_arm`
    with `hand_ik` pulled 1.2 m out -- and passing that to a game bone inflates everything
    weighted to it. `DEF-upper_arm` carries the proper volume-preserving
    (0.51, 3.81, 0.51) at the same moment, so ORG is simply the wrong place to read a
    deformation scale from.

    ⚠ The scale is Rigify's stretch feature, and the generated rig turns the stretch off
    at the source. Not copying scale still matters: the stretch remains an animator switch,
    and with it back on, not copying scale is what keeps the mesh intact.

    ⚠ Copy Rotation and not `Child Of`: see the module docstring. World space and not
    local, because replacing the channel outright is what makes a driven bone immune to
    the motion its own driven parent already applied to it.
    """
    done, located = [], []
    for game, target in mapped:
        pose = armature.pose.bones[game]
        for constraint in list(pose.constraints):
            if constraint.name in (CONSTRAINT_NAME, LOCATION_CONSTRAINT_NAME):
                pose.constraints.remove(constraint)

        rotation = pose.constraints.new("COPY_ROTATION")
        rotation.name = CONSTRAINT_NAME
        rotation.target = rig
        rotation.subtarget = BIND_PREFIX + game
        done.append(game)

        if copies_location(game, target):
            location = pose.constraints.new("COPY_LOCATION")
            location.name = LOCATION_CONSTRAINT_NAME
            location.target = rig
            location.subtarget = BIND_PREFIX + game
            located.append(game)

    if report is not None:
        report.note("%d game bone(s) take their rotation from %s, %d of them their "
                    "position too; the limbs and fingers keep their own lengths so an "
                    "out-of-reach IK points at the target instead of stretching to it"
                    % (len(done), rig.name, len(located)))
    return done


# ------------------------------------------------------------------ the chains

def chain_pairs(armature, rig):
    """(game bone, its control), for every bone that got a `raw_copy`.

    The control carries the game bone's own name, so the mapping is the identity. No
    `BIND-` bone: Build Metarig snapped the metarig bone exactly onto the game bone and `raw_copy`
    does not re-roll it, so there is no rest difference to carry -- and a bind bone per
    hair link would double a 287-bone chain set for nothing. `carried` is what proves that
    per character rather than assuming it.
    """
    grouped = skeleton.classify_all(armature)
    found = []
    for name in metarig.chain_bones(armature, grouped):
        if name not in armature.pose.bones:
            continue
        # Once a chain is promoted to a tentacle it gains an `ORG-` bone, and
        # that is what carries the whole rig: the FK control of the same name misses
        # everything the tweak controls do. A `raw_copy` chain has no ORG, so it follows
        # the control itself.
        organ = ORG_PREFIX + name
        if organ in rig.pose.bones:
            found.append((name, organ))
        elif name in rig.pose.bones:
            found.append((name, name))
    return found


def constrain_chains(armature, rig, chains, report=None):
    """One Copy Transforms per chain bone, World space.

    ⚠ Copy **Transforms**, where the body deliberately uses Copy Rotation. What the body's
    binding is avoiding is Rigify's IK: an out-of-reach target scales `ORG-` by 3.81 and drags the
    elbow out of place. Nothing near these controls has an IK chain, a stretch or a pole --
    a `raw_copy` is a bare bone -- so neither mechanism exists here, and hair that can only
    be rotated is not enough: for a still render these get rotated, moved and
    scaled by hand, one at a time.
    """
    from . import mecha_bind
    limbs = set(mecha_bind.follows(armature))
    done = []
    for game, target in chains:
        pose = armature.pose.bones[game]
        for constraint in list(pose.constraints):
            if constraint.name == CHAIN_CONSTRAINT_NAME:
                pose.constraints.remove(constraint)

        constraint = pose.constraints.new("COPY_TRANSFORMS")
        constraint.name = CHAIN_CONSTRAINT_NAME
        constraint.target = rig
        constraint.subtarget = target
        if limbs and mecha_bind.under_limb(armature.data.bones[game], limbs):
            # Below a mecha limb (a wing on the arm): its game parent is bound to
            # the body by a blend, not by its control's parent, so only the pose the user
            # gives the control is passed on, in Local space, and the bone keeps riding
            # its own parent.
            constraint.owner_space = "LOCAL"
            constraint.target_space = "LOCAL"
        done.append(game)

    if done and report is not None:
        report.note("%d hair, skirt and Piao bone(s) follow controls of their own, mutable "
                    "apart from the body so a physics addon can take them back"
                    % len(done))
    return done


# --------------------------------------------------------------------- the two checks

def carried(armature, rig, mapped):
    """How far each rig bone's rest is from the game bone it drives, in degrees.

    This is what the bind bones absorb, beside the half turn that makes the right limbs mirror the left ones
    (`rig_generate.mirror_rolls`). Unlike `rig_generate.rest_offsets` it measures the
    **ORG** bone rather than the metarig bone, so it also sees what Generate changes: the
    spine and feet it moves, and any finger Rigify re-rolls because it guessed the axis.
    """
    out = {}
    for game, target in mapped:
        theirs = (rig.matrix_world @ rig.data.bones[target].matrix_local).to_quaternion()
        ours = (armature.matrix_world
                @ armature.data.bones[game].matrix_local).to_quaternion()
        angle = rig_generate.rest_angle(theirs, ours, target.removeprefix(ORG_PREFIX))
        if angle > 1e-3:
            out[game] = angle
    return out


def at_rest(rig):
    """Whether the rig is in its rest pose, which the check below depends on.

    A posed rig would make `rest_mismatch` report every bone as wrong, which is the sort
    of check that cries wolf until someone stops reading it.
    """
    from mathutils import Matrix

    identity = Matrix()
    return all(abs(got - want) < 1e-6
               for bone in rig.pose.bones
               for row_got, row_want in zip(bone.matrix_basis, identity)
               for got, want in zip(row_got, row_want))


def rest_mismatch(armature, rig, mapped):
    """The rest check: with the rig at rest, every bound bone lands back on its own rest.

    True by construction, which is exactly why it is worth evaluating rather than
    deriving -- it is the constraint stack Blender actually ran, so it catches a wrong
    subtarget, a lost parent, or an assumption about how a constraint composes. The last
    of those is what rules `Child Of` out.
    """
    from . import mecha_bind
    limbs = set(mecha_bind.follows(armature))
    bpy.context.view_layer.update()
    off = {}
    moved = mech_rig.moved_carriers(armature)
    for game, _target in mapped:
        if game in moved:       # a mech's sword and thruster controls rest away from their bones on purpose
            continue
        want = armature.matrix_world @ armature.data.bones[game].matrix_local
        got = armature.matrix_world @ armature.pose.bones[game].matrix
        location = (got.to_translation() - want.to_translation()).length
        angle = math.degrees(got.to_quaternion().rotation_difference(
            want.to_quaternion()).angle)
        angle = min(angle, 360.0 - angle)
        # Below a mecha limb, Blender's float recomposition of its Copy Rotation
        # leaves a 0.999999 scale that the long wing chains carry out to 0.19 mm at the tip
        # (AimisiGD's right wing; rotation exact). Measured noise, not a misplacement.
        tolerance = (MECHA_REST_TOLERANCE if limbs and mecha_bind.under_limb(
            armature.data.bones[game], limbs) else REST_TOLERANCE)
        if location > tolerance or angle > ANGLE_TOLERANCE:
            off[game] = (location, angle)
    return off


# -------------------------------------------------------------------------------- the run

def run(armature, rig, report=None):
    """The body and chain binding end to end. Returns (every pair bound, the rest mismatches found).

    The 53 body bones go through a `BIND-` bone, because their rig counterpart's rest
    does not match theirs. The several hundred chain bones do not: their control was
    snapped onto them and `raw_copy` leaves it there, so they are constrained straight to
    it. `carried` covers both, and would say so if that ever stopped being true.
    """
    features = skeleton.detect(armature)
    mapped, missing = pairs(armature, rig, features)
    if missing and report is not None:
        report.warn("rig", "%d bone(s) in the binding table could not be bound, so they will "
                           "not follow the rig: %s" % (len(missing), ", ".join(missing)))

    bind_bones(rig, armature, mapped, report)
    constrain(armature, rig, mapped, report)
    # AimisiGD's mecha limbs, which carry her arm and leg mesh, follow the body.
    from . import mecha_bind
    mecha_bind.bind(armature, rig, mapped, report)

    # And the hair, skirt and Piao bones onto controls of their own. Kept out
    # of what is returned, because they are bound by a different mechanism; folded into
    # the checks below, because they have to hold for every bone the rig drives.
    chains = chain_pairs(armature, rig)
    constrain_chains(armature, rig, chains, report)
    checked = mapped + chains

    if report is not None:
        absorbed = carried(armature, rig, checked)
        if absorbed:
            worst = sorted(absorbed.items(), key=lambda kv: -kv[1])
            report.note("%d of %d bind bone(s) carry a rest difference, worst %s. "
                        "Rigify re-rolls a finger whose axis it guesses and Generate moves the spine and "
                        "the feet; a bind bone absorbs either the same way."
                        % (len(absorbed), len(checked),
                           ", ".join("%s %.1f deg" % kv for kv in worst[:4])))

    if not at_rest(rig):
        if report is not None:
            report.warn("rig", "the rig is not in its rest pose, so the rest-match check "
                               "was skipped rather than reporting every bone as wrong")
        return mapped, {}

    off = rest_mismatch(armature, rig, checked)
    if off and report is not None:
        worst = sorted(off.items(), key=lambda kv: -kv[1][1])
        report.warn("rig", "%d bound bone(s) do not sit on their own rest with the rig "
                           "at rest, worst %s -- the check wants under %g m and %g deg"
                           % (len(off),
                              ", ".join("%s %.1f deg %.5f m" % (n, a, l)
                                        for n, (l, a) in worst[:4]),
                              REST_TOLERANCE, ANGLE_TOLERANCE))
    return mapped, off
