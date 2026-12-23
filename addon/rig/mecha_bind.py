"""AimisiGD's mecha limbs follow the body.

FemaleZ2's arm and leg mesh is weighted to none of `Bip001{S}UpperArm`, `Forearm`, `Thigh`,
`Calf` (0 vertices each): it deforms from `Bone_ADIarm001-003` and `Bone_ADIleg001-003`, chains
that run **beside** the body bones -- the arm off the Clavicle, the leg off the Pelvis -- and that
the game animates with tracks of their own. Rigging only the `Bip001` limbs would move the
hands and feet and leave the limbs where they are.

What each segment follows, and its worst error against the game's own clips, arm / leg:

    001 (upper)   follows UpperArm / Thigh                                 6.5 / 13.1 deg
    002 (plate)   40 % of the way from the upper to the lower bone         3.2 /  5.2 deg
    003 (lower)   follows Forearm / Calf, its tip turned onto the Hand /    3.1 /  0.1 deg
                  Foot head (it points there at rest)

The residual is pure swing, with next to no twist about the bone: the game solves these chains
with an IK of its own, which this does not reproduce -- it keeps the ends on the hand and foot
exactly, which is what shows. The constraints belong to the binding layer (`modes.BODY_GROUPS`).

Built like the binding layer: a `BIND-` bone on the rig under the rig bone the body bone
follows, sat on the mecha bone's rest; the mecha bone copies its rotation (World), a second one
under the lower bone blends the plate, a Damped Track aims the lower segment.
"""

import bpy

from ..core import naming
from . import rig_bind

ROTATION_NAME = "WW Bind Mecha"
BLEND_NAME = "WW Bind Mecha Blend"
AIM_NAME = "WW Bind Mecha Aim"
NAMES = (ROTATION_NAME, BLEND_NAME, AIM_NAME)
BLEND_SUFFIX = ".blend"
PLATE_BLEND = 0.4


def rules(side):
    """(mecha bone, body bone it follows, second body bone, blend toward it, aim bone)."""
    upper, lower, hand = ("Bip001%s%s" % (side, n) for n in ("UpperArm", "Forearm", "Hand"))
    thigh, calf, foot = ("Bip001%s%s" % (side, n) for n in ("Thigh", "Calf", "Foot"))
    return (
        ("Bone_ADIarm001_" + side, upper, None, 0.0, None),
        ("Bone_ADIarm002_" + side, upper, lower, PLATE_BLEND, None),
        ("Bone_ADIarm003_" + side, lower, None, 0.0, hand),
        ("Bone_ADIleg001_" + side, thigh, None, 0.0, None),
        ("Bone_ADIleg002_" + side, thigh, calf, PLATE_BLEND, None),
        ("Bone_ADIleg003_" + side, calf, None, 0.0, foot),
    )


def present(armature):
    """The rules whose bones all exist on this skeleton (only FemaleZ2 has them)."""
    if armature is None:
        return []
    bones = armature.data.bones
    found = []
    for side in ("L", "R"):
        for rule in rules(side):
            if all(n is None or n in bones for n in (rule[0], rule[1], rule[2], rule[4])):
                found.append(rule)
    return found


def follows(armature):
    """{mecha limb bone: the body bone it follows} -- what the chain controls' parenting treats it as."""
    return {rule[0]: rule[1] for rule in present(armature)}


def under_limb(bone, limbs):
    """Is `bone` below one of the mecha limb bones (a wing on the arm, a knee plate)?"""
    node = bone.parent
    while node is not None:
        if naming.strip_suffix(node.name) in limbs:
            return True
        node = node.parent
    return False


def bind_bones(rig, armature, wanted):
    """[(bind bone name, rig parent, mecha bone)] made on the rig, each on the mecha rest."""
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    made = []
    try:
        for name, parent, mecha in wanted:
            existing = rig.data.edit_bones.get(name)
            if existing is not None:
                rig.data.edit_bones.remove(existing)
            bone = armature.data.bones[mecha]
            edit = rig.data.edit_bones.new(name)
            edit.head = (0.0, 0.0, 0.0)
            edit.tail = (0.0, 1.0, 0.0)
            edit.matrix = rig.matrix_world.inverted() @ armature.matrix_world @ bone.matrix_local
            edit.length = max(bone.length, 1e-4)
            edit.parent = rig.data.edit_bones[parent]
            edit.use_connect = False
            edit.use_deform = False
            made.append(name)
    finally:                    # a missing bone still leaves the rig in Object Mode and the selection as it was
        bpy.ops.object.mode_set(mode="OBJECT")
        bpy.context.view_layer.objects.active = previous
    rig_bind.collect(rig, made)
    return made


def bind(armature, rig, mapped, report=None):
    """Constrain the mecha limbs to the rig. `mapped` is the binding layer's [(game, rig bone)].

    Returns the mecha bones constrained.
    """
    found = present(armature)
    if not found:
        return []
    target = dict(mapped)
    wanted, missing = [], []
    for mecha, source, second, _blend, _aim in found:
        for body, suffix in ((source, ""), (second, BLEND_SUFFIX)):
            if body is None:
                continue
            if body not in target:
                missing.append("%s (%s is not bound)" % (mecha, body))
                continue
            wanted.append((rig_bind.BIND_PREFIX + mecha + suffix, target[body], mecha))
    bind_bones(rig, armature, wanted)

    done = []
    for mecha, source, second, blend, aim in found:
        if source not in target or (second is not None and second not in target):
            continue
        pose = armature.pose.bones[mecha]
        for constraint in list(pose.constraints):
            if constraint.name in NAMES:
                pose.constraints.remove(constraint)
        rotation = pose.constraints.new("COPY_ROTATION")
        rotation.name = ROTATION_NAME
        rotation.target = rig
        rotation.subtarget = rig_bind.BIND_PREFIX + mecha
        if second is not None:
            mix = pose.constraints.new("COPY_ROTATION")
            mix.name = BLEND_NAME
            mix.target = rig
            mix.subtarget = rig_bind.BIND_PREFIX + mecha + BLEND_SUFFIX
            mix.influence = blend
        if aim is not None:
            track = pose.constraints.new("DAMPED_TRACK")
            track.name = AIM_NAME
            track.target = armature
            track.subtarget = aim
            track.track_axis = "TRACK_Y"
        done.append(mecha)

    if report is not None:
        if missing:
            report.warn("rig", "%d mecha limb bone(s) could not follow the body: %s"
                               % (len(missing), ", ".join(missing)))
        if done:
            report.note("%d mecha limb bone(s) follow the body's arms and legs: the "
                        "upper segment its upper bone, the plate 40%% of the bend, the lower "
                        "segment its lower bone with the tip on the hand or foot"
                        % len(done))
    return done
