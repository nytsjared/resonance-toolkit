"""The constraint groups this addon puts on the imported armature, and the chain-bind switch.

The binding layer, the twist bones, the correctives and the mecha limbs sit on the imported armature and
write to it (`BODY_GROUPS`); the chain IK sits on the rig and reaches the character only through the chain
bind. A new group of constraints on the armature belongs in `BODY_GROUPS`, so the rig report counts it.

⚠ **The chain bind is its own group, with its own switch.** The hair, skirt and Piao have their own
constraint name for a reason: a physics addon driving those bones is arguing with a live Copy Transforms
and loses. Choosing physics is a standing choice about one part of the character, so it is a switch of its
own.
"""

import bpy

from . import chain_rig, corrective, mecha_bind, rig_bind, twist

# Looked up, not spelled out, so renaming a group in its own module cannot leave a name here that
# does not exist.
BODY_GROUPS = frozenset((
    rig_bind.CONSTRAINT_NAME,
    rig_bind.LOCATION_CONSTRAINT_NAME,
    twist.CONSTRAINT_NAME,
    corrective.CONSTRAINT_NAME,
) + mecha_bind.NAMES)
CHAIN_GROUP = rig_bind.CHAIN_CONSTRAINT_NAME
# On the generated rig, so it never writes to the armature.
RIG_GROUPS = frozenset((chain_rig.IK_NAME,))

ALL_GROUPS = BODY_GROUPS | {CHAIN_GROUP} | RIG_GROUPS


def constraints(armature, groups=BODY_GROUPS):
    """Every constraint on `armature` belonging to one of `groups`."""
    return [(bone, constraint)
            for bone in armature.pose.bones
            for constraint in bone.constraints
            if constraint.name in groups]


def flush(armature):
    """⚠ `mute` is evaluated state, not just a flag: without the tag nothing re-reads it.

    A driven `mute` has the same trap, and so does `IK_Stretch = 0`, which seems to do
    nothing until the armature is tagged.
    """
    if armature is not None:
        armature.update_tag()
    bpy.context.view_layer.update()


def chain_bind_live(armature):
    """Are the hair, skirt and Piao following the rig, or left for physics?"""
    found = [c for _bone, c in constraints(armature, (CHAIN_GROUP,))]
    return bool(found) and not all(c.mute for c in found)


def set_chain_bind(armature, live, report=None):
    """Hand the chains to the rig, or release them for a physics addon."""
    changed = 0
    for _bone, constraint in constraints(armature, (CHAIN_GROUP,)):
        if constraint.mute == live:
            constraint.mute = not live
            changed += 1
    flush(armature)
    if report is not None:
        report.note("the chain bind is %s -- %d constraint(s) changed"
                    % ("live" if live else "released for physics", changed))
    return changed


def summary(armature):
    """What the modes are showing, per group, for the report."""
    lines = []
    for group in sorted(ALL_GROUPS):
        found = [c for _bone, c in constraints(armature, (group,))]
        if not found:
            continue
        lines.append("%s: %d constraint(s), %d muted"
                     % (group, len(found), sum(1 for c in found if c.mute)))
    return lines
