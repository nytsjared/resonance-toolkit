"""The mech as one character for the Rig button.

The mech's mesh is split over three copies of one skeleton: the head's is the leader, the torso's and the legs' follow
it bone for bone. The rig drives the leader only. Its body bones are the characters' own (`Bip001*`), with the arm and
leg mesh weighted straight to them, so the ordinary rig fits.

What the mech needs on top:

* the bones that carry the sword and the thrusters rest beside the hand and on the ground in the skeleton, so they
  have a place of their own here (sword in the hand, thrusters behind the back). The import poses them there and
  their controls rest there, so the mech looks the same before and after rigging;
* a thruster is a separate control under the rig's root: it goes where the root goes and ignores the body.
"""

LEADER = "ww_mech_leader"               # on the head's armature and its data
ROOT_MARK = "ww_mech_root"
# Where each carrier stands while the body is at rest, in armature space: location in metres, rotation (w, x, y, z).
# The thrusters are each other's mirror image.
PLACES = {
    "WeaponProp02": ((-0.42433, 0.038, 0.98541), (0.653994, 0.125548, 0.243219, -0.705247)),
    "WeaponProp05": ((-0.31701, 0.27156, 1.46241), (0.052166, 0.057523, 0.69327, -0.716483)),
    "WeaponProp06": ((0.31701, 0.27156, 1.46241), (0.052166, 0.057523, -0.69327, 0.716483)),
}
CARRIERS = tuple(PLACES)
CHEST = "Bip001Spine2"                  # only the body's own armatures have it, the props do not
THRUSTERS = ("WeaponProp05", "WeaponProp06")
WIDGETS = {"WeaponProp02": "sphere", "WeaponProp05": "cube", "WeaponProp06": "cube"}
WIDGET_SCALE = {"WeaponProp02": 3.0, "WeaponProp05": 8.0, "WeaponProp06": 8.0}


# ---------------------------------------------------------------------- whose

def is_leader(obj):
    return obj is not None and bool(obj.get(LEADER))


def root_of(obj):
    while obj is not None and not obj.get(ROOT_MARK):
        obj = obj.parent
    return obj


def leader_of(obj):
    """The leader armature of the mech any of its parts belongs to (its root, a part, a prop, its rig), or None."""
    root = root_of(obj)
    return next((o for o in root.children if is_leader(o)), None) if root is not None else None


def is_mech_bone(bone):
    return bone is not None and bool(bone.id_data.get(LEADER))


def armatures(leader):
    """The mech's other imported armatures: the followers and the props. Its rig and metarig are not among them."""
    root = root_of(leader)
    if root is None:
        return []
    from ..importer import finish
    return [o for o in root.children_recursive
            if o.type == "ARMATURE" and o is not leader and finish.MODEL_PROPERTY in o]


def body_armatures(armature):
    """The armatures whose meshes the skeleton's bones move: itself, and for a mech its followers."""
    if not is_leader(armature):
        return [armature]
    return [armature] + [o for o in armatures(armature) if CHEST in o.data.bones]


def mark(leader, name):
    """Make `leader` the armature the rig tools see, under the mech's own name."""
    from ..core import multi
    leader[LEADER] = 1
    leader.data[LEADER] = 1
    leader[multi.CHARACTER_PROPERTY] = name


# ---------------------------------------------------------------------- the carriers' places

def control_rest(armature, bone):
    """The rest matrix, in armature space, of a bone's control: a carrier's own place, any other bone's rest."""
    if not is_leader(armature) or bone.name not in PLACES:
        return bone.matrix_local
    from mathutils import Matrix, Quaternion
    location, rotation = PLACES[bone.name]
    return Matrix.LocRotScale(location, Quaternion(rotation), None)


def moved_carriers(armature):
    """The carriers whose control does not rest on the bone's own rest."""
    return {n for n in CARRIERS if n in armature.data.bones} if is_leader(armature) else set()


def pose_carriers(leader):
    """Put the sword and the thrusters in their places on a mech without a rig."""
    for name in moved_carriers(leader):
        bone = leader.pose.bones[name]
        if bone.parent is not None:         # follow the parent, so a posed body takes the sword along
            place = bone.parent.matrix @ bone.parent.bone.matrix_local.inverted() @ control_rest(leader, bone.bone)
        else:
            place = control_rest(leader, bone.bone)
        bone.matrix = place


def rest_carriers(leader):
    """Take the places off again: the rig's own controls hold them."""
    for name in moved_carriers(leader):
        leader.pose.bones[name].matrix_basis.identity()


def wants_control(bone):
    """Whether a mech bone of the Weapon group gets a control: only the ones that carry a prop."""
    return not is_mech_bone(bone) or bone.name in CARRIERS or not bone.name.startswith("WeaponProp")


# ---------------------------------------------------------------------- the rig

def place(leader, rig):
    """Before the binding: the rig under the mech's root, still exactly on the leader."""
    import bpy
    root = root_of(leader)
    if root is not None:
        rig.parent = root
    bpy.context.view_layer.update()
    rig.matrix_world = leader.matrix_world.copy()
    bpy.context.view_layer.update()


def adopt(leader, rig, report=None):
    """After the binding: the sizes of the props' controls, and the other armatures out of sight."""
    from ..rig import rig_remove
    for name in WIDGETS:
        control = rig.pose.bones.get(name)
        if control is not None and control.custom_shape is not None:
            control.custom_shape_scale_xyz = (WIDGET_SCALE[name],) * 3
    rig_remove.show(armatures(leader), hidden=True)
    if report is not None:
        report.note("%s hang off the rig's root, apart from the body" % ", ".join(THRUSTERS))


def restore(leader):
    """After Remove Rig: the props in their places again and the armatures shown, props of hidden parts excepted."""
    from ..rig import rig_remove
    pose_carriers(leader)
    rig_remove.show([o for o in armatures(leader) if not o.hide_viewport], hidden=False)
