"""Unreal space to Blender space: rotators and quaternions, UE local transforms, bone frames."""

import math

from mathutils import Matrix, Quaternion, Vector



UE_SCALE = 0.01                        # UEFormat's cm -> m
MIRROR = Matrix.Diagonal((1.0, -1.0, 1.0)).to_4x4()   # S, UEFormat's Y flip


# ---------------------------------------------------------------------- rotations and frames

def rotator_quat(pitch_yaw_roll):
    """UE FRotator (Pitch, Yaw, Roll degrees) -> FQuat (x, y, z, w), UE's own formula."""
    p, y, r = (math.radians(a) / 2.0 for a in pitch_yaw_roll)
    sp, cp, sy, cy, sr, cr = (math.sin(p), math.cos(p), math.sin(y), math.cos(y),
                              math.sin(r), math.cos(r))
    return (cr * sp * sy - sr * cp * cy, -cr * sp * cy - sr * cp * sy,
            cr * cp * sy - sr * sp * cy, cr * cp * cy + sr * sp * sy)


def ue_local(location=None, rotation=None, scale=None):
    """A UE local transform (cm, Pitch/Yaw/Roll, scale) in UEFormat's Blender space: m, Y
    mirrored, the quaternion mirrored as UEFormat does ((x, y, z, w) -> (-w, x, -y, z))."""
    location = location or (0.0, 0.0, 0.0)
    x, y, z, w = rotator_quat(rotation or (0.0, 0.0, 0.0))
    return Matrix.LocRotScale(Vector((location[0], -location[1], location[2])) * UE_SCALE,
                              Quaternion((-w, x, -y, z)), Vector(scale or (1.0, 1.0, 1.0)))


def quat_local(location=None, quat=None, scale=None):
    """A local transform whose rotation is a UE quaternion (x, y, z, w) (the Kpose actor's
    `Transform`), mirrored as `ue_local` does."""
    location = location or (0.0, 0.0, 0.0)
    x, y, z, w = quat or (0.0, 0.0, 0.0, 1.0)
    return Matrix.LocRotScale(Vector((location[0], -location[1], location[2])) * UE_SCALE,
                              Quaternion((-w, x, -y, z)), Vector(scale or (1.0, 1.0, 1.0)))


def euler_local(location=None, euler=None, scale=None):
    """A cue's or DataAsset's location / rotation vector / scale. The vector is X Roll, Y Pitch,
    Z Yaw (FRotator::MakeFromEuler), the location in the bone frame."""
    euler = euler or (0.0, 0.0, 0.0)
    return ue_local(location, (euler[1], euler[2], euler[0]), scale)


def vector3(value):
    """`{X, Y, Z}`, `{Constant: {...}}` or a list -> [x, y, z]; None for anything else."""
    if isinstance(value, dict) and "Constant" in value:
        value = value["Constant"]
    if isinstance(value, dict) and all(k in value for k in ("X", "Y", "Z")):
        return [float(value[k]) for k in ("X", "Y", "Z")]
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return [float(v) for v in value]
    return None


def ue_vector(value):
    """A UE vector in cm as a Blender vector in metres, Y mirrored as UEFormat imports meshes; None for anything
    `vector3` does not read."""
    found = vector3(value)
    return None if found is None else Vector((found[0], -found[1], found[2])) * UE_SCALE


def find_bone(armature, name):
    """The armature's bone of that name, case ignored (UE's are), or None."""
    if armature is None or armature.type != "ARMATURE" or not name:
        return None
    bones = armature.data.bones
    found = bones.get(name)
    if found is None:
        found = next((b for b in bones if b.name.lower() == name.lower()), None)
    return found


def ue_bone_frame(armature, name):
    """The bone's UE rest frame in armature space, rebuilt from UEFormat's `orig_loc` /
    `orig_quat` (right with Reorient Bones on, which the addon imports with). A socket has
    none: UEFormat builds it before reorienting, so its rest matrix is the UE frame."""
    bone = find_bone(armature, name)
    if bone is None:
        return None
    if "orig_quat" not in bone:
        return bone.matrix_local.copy()
    local = (Matrix.Translation(Vector(bone["orig_loc"]))
             @ Quaternion(bone["orig_quat"]).conjugated().to_matrix().to_4x4())
    return ue_bone_frame(armature, bone.parent.name) @ local if bone.parent else local


def particle_rotation(quaternion):
    """A UE quaternion (x, y, z, w) as `S . Q . S`, S = diag(1, -1, 1)."""
    if quaternion is None:
        return Matrix.Identity(4)
    x, y, z, w = quaternion
    rotation = Quaternion((w, x, y, z))
    rotation.normalize()
    return MIRROR @ rotation.to_matrix().to_4x4() @ MIRROR
