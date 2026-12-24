"""Build Metarig.

Adds Rigify's **full** human metarig, deletes the face, and snaps every remaining bone
onto its game counterpart head, tail and roll.

⚠ Not the basic sample, although it has no face rig to delete: it has no hands at all, so
twelve rows of the name map would have nothing to match. The full sample already carries
all 38 hand bones with `limbs.super_finger` and `limbs.super_palm` set on them, and
deleting the face is a loop.

This touches the imported armature only to **read** `matrix_local`. Edit mode is entered
on the metarig, which is a new object; the imported one never enters edit mode.
"""

import re

import bpy
from mathutils import Vector

from ..core import naming
from ..mech import mech_rig
from . import skeleton

METARIG_SUFFIX = "_Metarig"
RIG_COLLECTION_SUFFIX = "_Rig"

# Everything the face rig is made of. The full sample is 159 bones; this removes
# about 92 of them and leaves the biped plus the hands.
FACE_PREFIXES = ("face", "eye", "ear", "nose", "cheek", "brow", "lip", "jaw", "teeth",
                 "tongue", "chin", "temple", "forehead", "lid.")

# No game counterpart and nothing needs them.
DELETE_ALWAYS = ("breast.L", "breast.R", "pelvis.L", "pelvis.R")

# Metarig name -> game bone, for the bones that do not depend on a detected feature.
SPINE_MAP = (
    ("spine", "Bip001Pelvis"),
    ("spine.001", "Bip001Spine"),
    ("spine.002", "Bip001Spine1"),
    ("spine.003", "Bip001Spine2"),
    ("spine.004", "Bip001Neck"),
)

LIMB_MAP = (
    ("shoulder", "Clavicle"),
    ("upper_arm", "UpperArm"),
    ("forearm", "Forearm"),
    ("hand", "Hand"),
    ("thigh", "Thigh"),
    ("shin", "Calf"),
    ("foot", "Foot"),
    ("toe", "Toe0"),
)

# Finger number to the metarig's name for it. 0 is the thumb, which has no palm.
FINGERS = {0: "thumb", 1: "f_index", 2: "f_middle", 3: "f_ring", 4: "f_pinky"}

SIDE_SUFFIX = {"L": ".L", "R": ".R"}


# ------------------------------------------------------------------------ the map

def spine_pairs(features):
    """The spine, which is 6 links or 7 when `Bip001Neck1` is there.

    ⚠ The sample already has `spine` through `spine.006`, seven bones, so nothing is added
    for `Bip001Neck1`. Instead `spine.006` has to be **deleted** when there is no
    `Bip001Neck1` (`strip` does it), or Rigify rigs a neck link that no game bone drives.
    """
    pairs = list(SPINE_MAP)
    if features.extra_neck:
        pairs.append(("spine.005", "Bip001Neck1"))
        pairs.append(("spine.006", "Bip001Head"))
    else:
        pairs.append(("spine.005", "Bip001Head"))
    return pairs


def finger_pairs(side, features):
    """One side's fingers, which depends on whether metacarpals are there.

    Without a metacarpal a finger is `Finger{n}`, `Finger{n}1`, `Finger{n}2`; with one it
    is `Finger{n}`, `Finger{n}1`, `Finger{n}2`, `Finger{n}3`, and the first of those is
    the palm. FemaleZ has metacarpals on fingers 1-4 but **not** the thumb, so this is
    decided per finger and never per character.
    """
    suffix = SIDE_SUFFIX[side]
    stem = "Bip001%sFinger" % side
    metacarpals = features.metacarpals.get(side, [])
    pairs = []

    for number, base in sorted(FINGERS.items()):
        # `Finger0`, `Finger01`, `Finger02`, `Finger03` for the thumb; `Finger1`,
        # `Finger11`, `Finger12`, `Finger13` for the index, and so on.
        joints = ["%s%d" % (stem, number)]
        joints += ["%s%d%d" % (stem, number, j) for j in (1, 2, 3)]

        if number in metacarpals:
            # The first joint is the metacarpal. The thumb has no palm bone, so on a
            # four-bone thumb that joint is simply not mapped.
            if number:
                pairs.append(("palm.0%d%s" % (number, suffix), joints[0]))
            chain = joints[1:4]
        else:
            chain = joints[0:3]

        for index, joint in enumerate(chain, start=1):
            pairs.append(("%s.0%d%s" % (base, index, suffix), joint))
    return pairs


# Toes are rigged like fingers: each chain of `features.toe_chains` becomes
# `toe<n>.01.L`, `toe<n>.02.L`, ... (n from 1, in the chains' order), a `limbs.super_finger`
# hanging off `toe.L` or `foot.L`, whichever the game toe hangs off.
TOE_BONE = "toe%d.%02d%s"
SINGLE_TOE_TYPE = "basic.super_copy"
TOE_ROOT = re.compile(r"^toe\d+\.01\.[LR]$")


def toe_pairs(side, features):
    """(metarig toe bone, game bone) for one side's toe chains."""
    suffix = SIDE_SUFFIX[side]
    return [(TOE_BONE % (number, joint, suffix), game)
            for number, chain in enumerate(features.toe_chains.get(side, []), start=1)
            for joint, game in enumerate(chain, start=1)]


def toe_chains(metarig):
    """The metarig's toe chains by name, root first -- for the curl axes and the chain
    joining in `rig_generate`."""
    chains = []
    for root in sorted(b.name for b in metarig.data.bones if TOE_ROOT.match(b.name)):
        stem, side = root[:-len(".01.L")], root[-2:]
        chain, joint = [], 1
        while "%s.%02d%s" % (stem, joint, side) in metarig.data.bones:
            chain.append("%s.%02d%s" % (stem, joint, side))
            joint += 1
        chains.append(tuple(chain))
    return chains


def add_toe_bones(metarig, armature, features, report=None):
    """Toe chains into the metarig, before `snap` places them: new bones, parented to the
    leg's `toe` or `foot`, in the leg's collections, the root typed `limbs.super_finger`
    (`basic.super_copy` for a one-bone toe). Returns the bones added."""
    from . import rig_generate
    wanted = [(side, pairs) for side in skeleton.SIDES
              if (pairs := toe_pairs(side, features))]
    if not wanted:
        return []
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = metarig.data.edit_bones
    added, roots = [], []
    for side, pairs in wanted:
        suffix = SIDE_SUFFIX[side]
        for metarig_name, game_name in pairs:
            game = armature.data.bones[game_name]
            parent_game = naming.strip_suffix(game.parent.name)
            if metarig_name.endswith(".01" + suffix):
                leg = "toe" if parent_game == "Bip001%sToe0" % side else "foot"
                parent = edit_bones.get(leg + suffix)
                roots.append(metarig_name)
            else:
                parent = edit_bones.get(added[-1])
            edit = edit_bones.new(metarig_name)
            edit.head = (0.0, 0.0, 0.0)
            edit.tail = (0.0, 1.0, 0.0)
            edit.parent = parent
            edit.use_connect = False
            if parent is not None:
                for collection in parent.collections:
                    collection.assign(edit)
            added.append(metarig_name)
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in roots:
        bone = metarig.pose.bones[name]
        # A finger rig needs two bones; a one-bone toe (Fuludelisi's `Toe01`, Linnai's
        # `Toe001`) is a plain FK control.
        single = name.replace(".01.", ".02.") not in metarig.pose.bones
        bone.rigify_type = SINGLE_TOE_TYPE if single else rig_generate.FINGER_TYPE
        if single:
            continue
        # The leg's tweak collection, read off the sample's thigh: a finger rig with none
        # puts its tweaks nowhere ("empty tweak layer list").
        thigh = metarig.pose.bones.get("thigh" + name[-2:])
        for ref in (thigh.rigify_parameters.tweak_coll_refs if thigh is not None else ()):
            bone.rigify_parameters.tweak_coll_refs.add().name = ref.name
    if report is not None:
        report.note("%d toe bone(s) in %d chain(s) added to the metarig as %s (%s for a "
                    "one-bone toe)" % (len(added), len(roots), rig_generate.FINGER_TYPE,
                                       SINGLE_TOE_TYPE))
    return added


# The collections whose bones get a plain control of their own: Hair, Piao (`Clothes`),
# Skirt, Chest and Tail; `Other`, the escape hatch for Rig Selected Chain, the tongue among
# them; Prop and Weapon, which are poseable attachments; and `Mecha`, where AimisiGD's
# wings and plates get a control each (her mecha limbs follow the body instead, through
# `mecha_bind`, and are left out). Not here: `Body` (the binding layer drives it), `Twist`
# (the twist constraints drive it), `Facial` (the face rig's) and sockets (left alone
# entirely).
#
# `Corrective` **is** here. They are manual tweak bones, and without controls they could
# not be tweaked from the rig at all. They stay **undriven** -- a control is not a
# constraint on the joint angle.
CHAIN_COLLECTIONS = ("Hair", "Clothes", "Skirt", "Chest", "Tail", "Prop", "Weapon",
                     skeleton.CORRECTIVE, skeleton.OTHER, skeleton.MECHA)

# `basic.raw_copy`, against the alternatives, for 334 extra bones on a stock metarig:
#
#   no rigify_type      +334 bones,  +3.9 s   -- but only a hidden ORG-, nothing poseable
#   basic.super_copy   +1002 bones, +11.7 s   -- control plus ORG plus DEF
#   basic.raw_copy      +334 bones,  +4.7 s   -- the control itself, and nothing else
#
# raw_copy is the whole point: one bone in, one control out, keeping the game bone's name.
RAW_COPY = "basic.raw_copy"


def chain_bones(armature, grouped):
    """The game bones that get a control, parents before children.

    Hierarchy order matters: a bone's metarig parent has to exist before it does.
    """
    from . import mecha_bind
    limbs = mecha_bind.follows(armature)
    wanted = []
    for collection in CHAIN_COLLECTIONS:
        for name in grouped.get(collection, ()):
            bone = armature.data.bones.get(name)
            if bone is None or skeleton.is_socket(bone) or name in limbs:
                continue
            # ⚠ Under `Bip001` only. The loose `WeaponProp*` hang off `Root` instead and do
            # not follow the rig at all -- a control for them would be parented to nothing
            # and move nothing.
            if not skeleton.under_bip001(bone) or not mech_rig.wants_control(bone):
                continue
            wanted.append(bone)
    return [b.name for b in sorted(wanted, key=depth)]


def depth(bone):
    steps, node = 0, bone.parent
    while node is not None:
        steps, node = steps + 1, node.parent
    return steps


def name_map(features):
    """Every metarig bone that has a game counterpart, for this skeleton."""
    pairs = list(spine_pairs(features))
    for side in skeleton.SIDES:
        suffix = SIDE_SUFFIX[side]
        for metarig, game in LIMB_MAP:
            pairs.append((metarig + suffix, "Bip001%s%s" % (side, game)))
        pairs.extend(finger_pairs(side, features))
        pairs.extend(toe_pairs(side, features))
    return pairs


# ------------------------------------------------------------------- the operations

def add_sample(report=None):
    """Add the full human metarig. No data API adds a Rigify sample."""
    before = set(bpy.data.objects.keys())
    bpy.ops.object.armature_human_metarig_add()
    made = [o for o in bpy.data.objects if o.name not in before]
    if len(made) != 1:
        if report is not None:
            report.warn("rig", "adding the metarig produced %d object(s), expected 1"
                               % len(made))
        return made[0] if made else None
    return made[0]


def delete_bones(metarig, names):
    """Remove bones from the metarig in edit mode. Allowed: it is not the imported one."""
    if not names:
        return []
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")
    removed = []
    for name in names:
        bone = metarig.data.edit_bones.get(name)
        if bone is not None:
            metarig.data.edit_bones.remove(bone)
            removed.append(name)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    return removed


def face_bones(metarig):
    """Every bone of the sample's face rig."""
    return [b.name for b in metarig.data.bones
            if b.name.lower().startswith(FACE_PREFIXES)]


def strip(metarig, features, report=None):
    """Delete the face, the two unused pairs, and the spare spine link."""
    doomed = face_bones(metarig)
    doomed += [n for n in DELETE_ALWAYS if n in metarig.data.bones]
    if not features.extra_neck and "spine.006" in metarig.data.bones:
        doomed.append("spine.006")
    removed = delete_bones(metarig, doomed)
    if report is not None:
        report.note("metarig stripped to %d bones (%d face and spare bones removed)"
                    % (len(metarig.data.bones), len(removed)))
    return removed


def missing_fingers(armature):
    """(metarig bones to delete, metarig fingers that lose their palm) for the fingers this skeleton does not have.
    Rigify needs two joints for a finger, and a second palm beside the index finger's."""
    bones = armature.data.bones
    doomed, loose = [], []
    for side in skeleton.SIDES:
        suffix = SIDE_SUFFIX[side]
        joints = {}
        for number in FINGERS:
            stem = "Bip001%sFinger%d" % (side, number)
            names = [stem] + [stem + str(joint) for joint in (1, 2)]
            joints[number] = next((i for i, name in enumerate(names) if name not in bones), len(names))
        kept = [number for number, count in joints.items() if count >= 2]
        for number, base in FINGERS.items():
            first = joints[number] + 1 if number in kept else 1
            doomed += ["%s.%02d%s" % (base, joint, suffix) for joint in range(first, 4)]
        palms = [number for number in kept if number]
        if 1 not in palms or len(palms) < 2:
            palms = []
        doomed += ["palm.%02d%s" % (number, suffix) for number in FINGERS if number and number not in palms]
        # The thumb hangs off the index finger's palm.
        loose += [(FINGERS[number] + ".01" + suffix, "hand" + suffix) for number in kept if (number or 1) not in palms]
    return doomed, loose


def drop_missing_fingers(metarig, armature, report=None):
    """Delete the metarig's fingers that this skeleton does not have; a finger without its palm hangs off the hand."""
    doomed, loose = missing_fingers(armature)
    doomed = [name for name in doomed if name in metarig.data.bones]
    if not doomed:
        return []
    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")
    for finger, hand in loose:
        metarig.data.edit_bones[finger].parent = metarig.data.edit_bones[hand]
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = previous
    removed = delete_bones(metarig, doomed)
    if report is not None:
        report.note("%d finger bone(s) left out of the metarig, because this hand does not have them"
                    % len(removed))
    return removed


# -------------------------------------------------------------------- the snapping

def game_matrix(armature, metarig, bone):
    """A game bone's rest matrix, in the metarig's local space.

    Read from `matrix_local` in object mode -- the imported armature never enters edit
    mode. Both objects' world transforms are taken into account rather than
    assumed to be the identity.
    """
    world = armature.matrix_world @ bone.matrix_local
    return metarig.matrix_world.inverted() @ world


def snap(metarig, armature, features, report=None):
    """Head, tail and roll onto each game counterpart.

    `edit_bone.matrix` carries the roll with the orientation, which is why the matrix is
    assigned rather than head and tail being set separately. A roll mismatch does not fail
    loudly; it twists the mesh about the bone axis the moment the rest pose is left.
    """
    pairs = name_map(features)
    bones = armature.data.bones

    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")

    matched, no_game, no_metarig = [], [], []
    for metarig_name, game_name in pairs:
        edit = metarig.data.edit_bones.get(metarig_name)
        game = bones.get(game_name)
        if edit is None and game is None:
            continue                          # `drop_missing_fingers` took it out
        if edit is None:
            no_metarig.append("%s (wanted for %s)" % (metarig_name, game_name))
            continue
        if game is None:
            no_game.append("%s (wanted %s)" % (metarig_name, game_name))
            continue
        edit.matrix = game_matrix(armature, metarig, game)
        edit.length = max(game.length, 1e-4)
        matched.append(metarig_name)

    place_palms(metarig, armature, features)
    heels = place_heels(metarig, armature, report)
    toes = place_toes(metarig, armature, report)
    no_game = [line for line in no_game if line.split(" ", 1)[0] not in toes]

    bpy.ops.object.mode_set(mode="OBJECT")

    if report is not None:
        report.note("%d metarig bone(s) snapped to game bones" % len(matched))
        if no_game:
            report.warn("rig", "%d metarig bone(s) found no game counterpart: %s"
                               % (len(no_game), ", ".join(no_game)))
        if no_metarig:
            report.warn("rig", "%d game bone(s) found no metarig bone: %s"
                               % (len(no_metarig), ", ".join(no_metarig)))
        if not heels:
            report.warn("rig", "neither heel could be derived from the mesh, so the foot "
                               "roll pivot is wherever the sample left it")
    return matched, no_game, no_metarig


def add_chain_bones(metarig, armature, features, names, report=None):
    """A metarig bone per chain bone, snapped onto it, typed `basic.raw_copy`.

    Each one comes out of Rigify as a control with the game bone's own name, which is
    what the chain binding then follows. They are not connected and not deformers:
    nothing is weighted to the rig, and setting `use_connect` would snap every head onto
    its parent's tail and walk the hair off the mesh.
    """
    mapped = {game: meta for meta, game in name_map(features)}
    # A mecha limb bone is no control; what hangs below it hangs off the body bone
    # it follows (a wing on the arm off the upper arm).
    from . import mecha_bind
    for mecha, body in mecha_bind.follows(armature).items():
        if body in mapped:
            mapped[mecha] = mapped[body]

    bpy.context.view_layer.objects.active = metarig
    bpy.ops.object.mode_set(mode="EDIT")

    added, orphans = [], []
    for name in names:
        bone = armature.data.bones[name]
        edit = metarig.data.edit_bones.new(name)
        # ⚠ A new bone is zero length and `matrix` will not set an orientation on one --
        # the translation lands and the rotation is silently dropped. Seed a direction
        # first, exactly as the bind bones do.
        edit.head = (0.0, 0.0, 0.0)
        edit.tail = (0.0, 1.0, 0.0)
        edit.matrix = (metarig.matrix_world.inverted() @ armature.matrix_world
                       @ mech_rig.control_rest(armature, bone))
        edit.length = max(bone.length, 1e-4)
        edit.use_deform = False
        edit.use_connect = False

        parent = chain_parent(metarig, bone, set(added), mapped)
        if parent is None and name not in mech_rig.moved_carriers(armature):
            orphans.append(name)
        edit.parent = parent
        added.append(edit.name)

    bpy.ops.object.mode_set(mode="OBJECT")

    for name in added:
        bone = metarig.pose.bones.get(name)
        if bone is not None:
            bone.rigify_type = RAW_COPY
            if mech_rig.is_leader(armature) and name in mech_rig.WIDGETS:
                bone.rigify_parameters.optional_widget_type = mech_rig.WIDGETS[name]

    if report is not None:
        if added:
            report.note("%d chain bone(s) added to the metarig as %s, so hair, skirt and "
                        "Piao get controls of their own" % (len(added), RAW_COPY))
        if orphans:
            report.warn("rig", "%d chain bone(s) found no parent in the metarig, so their "
                               "control hangs off the rig root instead of off the body: "
                               "%s" % (len(orphans), ", ".join(sorted(orphans)[:8])))
    return added


def chain_parent(metarig, bone, added, mapped):
    """The metarig bone a chain bone should hang off: the nearest ancestor either the name
    map maps or this pass has already added. Twist bones and other unmapped links are stepped
    over, so a hair bone growing out of `Bip001_L_ForeTwist` lands on the forearm."""
    node = bone.parent
    while node is not None:
        plain = naming.strip_suffix(node.name)
        if plain in added:
            return metarig.data.edit_bones.get(plain)
        if plain in mapped:
            return metarig.data.edit_bones.get(mapped[plain])
        node = node.parent
    return None


def place_palms(metarig, armature, features):
    """A palm without a metacarpal runs from the hand's head to its finger's.

    Rigify's hand rig needs the four palm bones whether the game has metacarpals or not.
    Where the game has none they are placed geometrically and simply get no binding target.
    """
    placed = []
    for side in skeleton.SIDES:
        suffix = SIDE_SUFFIX[side]
        hand = armature.data.bones.get("Bip001%sHand" % side)
        if hand is None:
            continue
        metacarpals = features.metacarpals.get(side, [])
        for number in (1, 2, 3, 4):
            if number in metacarpals:
                continue                      # snapped to a real bone already
            edit = metarig.data.edit_bones.get("palm.0%d%s" % (number, suffix))
            finger = armature.data.bones.get("Bip001%sFinger%d" % (side, number))
            if edit is None or finger is None:
                continue
            edit.head = local_head(armature, metarig, hand)
            edit.tail = local_head(armature, metarig, finger)
            placed.append(edit.name)
    return placed


def local_head(armature, metarig, bone):
    """A game bone's head, in the metarig's local space."""
    return (metarig.matrix_world.inverted()
            @ armature.matrix_world @ bone.matrix_local).to_translation()


# The character faces -Y, so the back of the foot is the **largest** Y.
HEEL_BONE = "heel.02%s"

# How far above the lowest foot vertex still counts as the sole. 1 cm, and the
# scale is fixed at 1 unit = 1 m, so this does not vary with body type.
SOLE_BAND = 0.01


def descendants(bone):
    """A bone and everything parented beneath it."""
    found = [bone]
    for child in bone.children:
        found.extend(descendants(child))
    return found


def foot_vertices(armature, side):
    """Every vertex weighted to the foot bone **or anything under it**, in world space.

    ⚠ Not the foot bone alone. Fuludelisi has no weights on `Bip001LFoot` at all -- her
    foot is deformed by her toes and by `Bone_Other013/014_L`, which are foot deformers
    on her. Walking the hierarchy picks those up without naming them,
    and picks up the five-toe skeletons for free.

    From the mesh rather than an offset guess, so it stays right across body types and
    footwear. Every mesh parented to the armature is searched -- the foot is on the body,
    but nothing guarantees which object that is.
    """
    foot = armature.data.bones.get("Bip001%sFoot" % side)
    if foot is None:
        return []
    wanted = {bone.name for bone in descendants(foot)}

    found = []
    owners = mech_rig.body_armatures(armature)
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.parent not in owners:
            continue
        indices = {g.index for g in obj.vertex_groups if g.name in wanted}
        if not indices:
            continue
        for vertex in obj.data.vertices:
            if any(g.group in indices and g.weight > 0.0 for g in vertex.groups):
                found.append(obj.matrix_world @ vertex.co)
    return found


def sole_vertices(armature, side):
    """The foot's vertices that are within `SOLE_BAND` of the lowest one.

    The sole is what a foot-roll pivot is about. Taking the whole foot instead puts the
    pivot behind a boot's shaft rather than under its heel.
    """
    points = foot_vertices(armature, side)
    if not points:
        return []
    floor = min(point.z for point in points)
    return [point for point in points if point.z <= floor + SOLE_BAND]


def place_heels(metarig, armature, report=None):
    """Derive `heel.02.{L,R}` from the mesh: horizontal, at the armature's own z = 0, at the heel. The sums run in
    the armature's local space, so a character that was moved or turned gets its heels under its own feet.

    ⚠ **The bone points outward, away from the centre line**, which is what Rigify's own
    sample does: `heel.02.L` runs +X and `heel.02.R` runs −X. Running both from min X to
    max X mirrors the left one correctly and reverses the right one, and a backwards
    foot-roll pivot is the kind of thing that only shows up when someone rolls a foot.

    ⚠ **The rearmost point of the sole, not of the foot.** On a boot the rearmost vertex
    of the whole set is partway up the shaft, so a bone placed at that Y and at z = 0 hangs
    in the air behind the heel. Only the vertices within `SOLE_BAND` of the lowest one are
    considered, which is also what narrows the bone to the width of the heel rather than
    the width of the boot.
    """
    placed = []
    to_local = armature.matrix_world.inverted()
    to_metarig = metarig.matrix_world.inverted() @ armature.matrix_world
    for side in skeleton.SIDES:
        edit = metarig.data.edit_bones.get(HEEL_BONE % SIDE_SUFFIX[side])
        if edit is None:
            continue
        points = [to_local @ point for point in sole_vertices(armature, side)]
        if not points:
            continue
        back = max(point.y for point in points)
        low, high = min(p.x for p in points), max(p.x for p in points)
        # Inner edge first, outer edge second -- so the bone points away from x = 0.
        inner, outer = (low, high) if abs(low) < abs(high) else (high, low)
        edit.head = to_metarig @ Vector((inner, back, 0.0))
        edit.tail = to_metarig @ Vector((outer, back, 0.0))
        placed.append(edit.name)
    if report is not None and placed:
        report.note("%s derived from the mesh" % ", ".join(placed))
    return placed


# How far along the sole, from the heel, the toe joint sits on a foot that has no toe bone.
TOE_JOINT = 0.7


def place_toes(metarig, armature, report=None):
    """Derive `toe.{L,R}` from the mesh on a foot without a toe bone: Rigify's leg needs one. It drives nothing."""
    placed = []
    to_metarig = metarig.matrix_world.inverted()
    for side in skeleton.SIDES:
        edit = metarig.data.edit_bones.get("toe%s" % SIDE_SUFFIX[side])
        if edit is None or "Bip001%sToe0" % side in armature.data.bones:
            continue
        points = [to_metarig @ point for point in sole_vertices(armature, side)]
        if not points:
            continue
        back, front = max(point.y for point in points), min(point.y for point in points)
        middle = sum(point.x for point in points) / len(points)
        floor = min(point.z for point in points)
        height = floor + SOLE_BAND
        edit.head = Vector((middle, back + (front - back) * TOE_JOINT, height))
        edit.tail = Vector((middle, front, height))
        placed.append(edit.name)
    if report is not None and placed:
        report.note("%s derived from the mesh: this foot has no toe bone" % ", ".join(placed))
    return placed


# -------------------------------------------------------------------------- the operator

def existing(character):
    """The metarig this character already has, or None."""
    return naming.find(bpy.data.objects, character + METARIG_SUFFIX)


def rig_collection(character):
    """`<Char>_Rig`, made inside `<Char>` if it is not there yet."""
    from ..importer import finish

    name = character + RIG_COLLECTION_SUFFIX
    scene = bpy.context.scene
    found = naming.find(scene.collection.children_recursive, name)
    if found is None:
        found = bpy.data.collections.get(name) or bpy.data.collections.new(name)
        if found.name not in scene.collection.children:
            scene.collection.children.link(found)
    finish.nest(scene, character, found)
    return found


RIG_TEXT_NAME = "WW_Rig_Report"


def text_name(character):
    """`WW_Rig_Report_<Char>`: each character's rig report in a text of its own."""
    return "%s_%s" % (RIG_TEXT_NAME, character) if character else RIG_TEXT_NAME


def write_report(report, armature, metarig_object, name=RIG_TEXT_NAME, rig=None):
    """The rig report as its own text datablock, beside the setup's.

    ⚠ The summary block comes from `rig_report`, which reads the rig **as it is now**
    rather than replaying the notes below it. A note records what a stage believed at the
    time; the block records what is actually there when the report is written.
    """
    from . import rig_report

    text = bpy.data.texts.get(name)
    if text is None:
        text = bpy.data.texts.new(name)
    text.clear()
    header = [
        "WW Rig -- %s" % (armature.name if armature else "no armature"),
        "",
        "Armature      %s" % (armature.name if armature else "none"),
        "Metarig       %s" % (metarig_object.name if metarig_object else "not built"),
        "Rig           %s" % (rig.name if rig else "not generated"),
        "",
    ] + rig_report.lines(report, armature, rig) + [""]
    text.write("\n".join(header) + report.as_text())
    text.use_fake_user = True
    return text


def build(armature, character, report=None):
    """Build Metarig end to end. Returns the metarig, or None when it could not be built.

    ⚠ The skeleton analysis and the bone collections happen here too. The extra chains
    are a per-character choice that has to happen **between** fitting and generating --
    and the user cannot pick a hair or skirt chain out of 334 undriven bones until
    something has sorted them into `Hair`, `Skirt` and the rest. So the collections are
    made at Build Metarig, when the skeleton is first read, rather than after the rig
    already exists.
    """
    info = skeleton.analyse(armature, report)
    skeleton.assign_collections(armature, report, info["collections"])
    features = info["features"]

    metarig = add_sample(report)
    if metarig is None:
        return None
    metarig.name = character + METARIG_SUFFIX
    metarig.data.name = metarig.name

    # Rigify adds the sample with a world offset of its own -- (0, -0.048, 1.51) on a
    # default scene -- so the metarig would sit in a different space from the armature it
    # is about to be snapped onto. Every bone is repositioned below anyway, so matching
    # the transform up front costs nothing and makes local space and armature space the
    # same thing for everything that follows, the binding included.
    metarig.matrix_world = armature.matrix_world.copy()

    strip(metarig, features, report)
    drop_missing_fingers(metarig, armature, report)
    add_toe_bones(metarig, armature, features, report)
    snap(metarig, armature, features, report)
    add_chain_bones(metarig, armature, features,
                    chain_bones(armature, info["collections"]), report)

    target = rig_collection(character)
    for collection in list(metarig.users_collection):
        if collection != target:
            collection.objects.unlink(metarig)
    if metarig.name not in target.objects:
        target.objects.link(metarig)

    return metarig
