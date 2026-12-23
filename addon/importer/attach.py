"""Hanging one imported model on another the way the game does: on a bone with a relative transform given in the
game's bone frame, or following the other's skeleton bone for bone (the game's leader pose). Used by bike accessories
and character accessories.

Transforms are UE's: centimetres and a quaternion relative to the bone, which UEFormat's own conversion turns into
Blender's (Y mirrored, centimetres to metres), the same way it places skeleton sockets.
"""

import bpy
from mathutils import Matrix, Quaternion, Vector

UE_TO_METRES = 0.01
# On a follower's bone constraints, so they can be told from the user's own.
FOLLOW_CONSTRAINT = "WW Follow"
SOCKET = "is_socket"                   # UEFormat marks a skeleton socket's bone with this


def relative_matrix(transform):
    """A UE bone-relative transform as a Blender matrix in the bone's frame."""
    x, y, z = (transform.get("location") or (0.0, 0.0, 0.0))[:3]
    qx, qy, qz, qw = (transform.get("rotation_quat_xyzw") or (0.0, 0.0, 0.0, 1.0))[:4]
    sx, sy, sz = (transform.get("scale") or (1.0, 1.0, 1.0))[:3]
    location = Vector((x, -y, z)) * UE_TO_METRES
    rotation = Quaternion((-qw, qx, -qy, qz))          # UEFormat's mirror: (x, -y, z, -w)
    return Matrix.LocRotScale(location, rotation, Vector((sx, sy, sz)))


def game_frame(bone):
    """The bone's rest frame as the game has it, in armature space, or None. The import turns bones to point along
    their chains (UEFormat's Reorient Bones), so a Blender bone's own axes are not the game's; UEFormat keeps each
    bone's game transform relative to its parent (`orig_loc`, and `orig_quat` stored conjugated), and the chain of
    those is the frame the game's attach offsets are given in. A skeleton socket is its own rest matrix."""
    if bone.get(SOCKET):
        # UEFormat builds a socket before it turns the bones, so a socket's rest matrix is already the game's frame.
        return bone.matrix_local.copy()
    chain = []
    while bone is not None:
        if "orig_loc" not in bone or "orig_quat" not in bone:
            return None
        chain.append(bone)
        bone = bone.parent
    frame = Matrix.Identity(4)
    for link in reversed(chain):
        frame = frame @ Matrix.LocRotScale(Vector(link["orig_loc"]), Quaternion(link["orig_quat"]).conjugated(),
                                           None)
    return frame


def on_bone(owner, child, bone_name, transform, label, report):
    """Parent `child` (an armature or object) to `owner`'s bone `bone_name` with the game's relative `transform`.
    Without that bone it sits at the owner's origin. True when placed on the bone."""
    pose_bone = owner.pose.bones.get(bone_name) if bone_name and owner.pose is not None else None
    if pose_bone is None:
        report.warn("setup", "%s has no bone %s, so %s sits at its origin" % (owner.name, bone_name, label))
        child.parent = owner
        child.matrix_world = owner.matrix_world.copy()
        return False
    frame = game_frame(pose_bone.bone)
    if frame is None:
        report.warn("setup", "%s's bone %s has no game transform recorded (orig_loc / orig_quat), so %s is placed in "
                             "the Blender bone's frame and may sit turned" % (owner.name, bone_name, label))
        frame = pose_bone.bone.matrix_local
    world = owner.matrix_world @ frame @ relative_matrix(transform or {})
    child.parent = owner
    child.parent_type = "BONE"
    child.parent_bone = bone_name
    bpy.context.view_layer.update()
    child.matrix_world = world
    return True


def follow(owner, follower, label, report):
    """Make `follower`'s bones copy `owner`'s bones of the same name (the game's leader pose: a mesh skinned to the
    other's skeleton), the follower parented to the owner at its origin. Returns the number of bones following."""
    follower.parent = owner
    follower.parent_type = "OBJECT"
    follower.matrix_world = owner.matrix_world.copy()
    count = 0
    for pose_bone in follower.pose.bones:
        if pose_bone.name not in owner.pose.bones:
            continue
        constraint = pose_bone.constraints.get(FOLLOW_CONSTRAINT) or pose_bone.constraints.new("COPY_TRANSFORMS")
        constraint.name = FOLLOW_CONSTRAINT
        constraint.target = owner
        constraint.subtarget = pose_bone.name
        count += 1
    if not count:
        report.warn("setup", "%s shares no bone with %s, so it does not follow it" % (label, owner.name))
    return count


def idle(armature, path, label, report):
    """An idle animation `path` (a `.ueanim`, or None) on `armature`, cyclic. True when one was put on."""
    from ..animation import anim_import
    if path is None:
        report.warn("setup", "%s's idle animation is not in the export, so it keeps its rest pose" % label)
        return False
    action = anim_import.import_one(armature, path)
    if action is None:
        report.warn("setup", "UEFormat imported nothing from %s" % path.name)
        return False
    action.use_cyclic = True
    return True
