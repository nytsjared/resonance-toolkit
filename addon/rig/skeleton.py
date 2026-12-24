"""Read the imported armature and say what is in it: the armature, its body type, its
features, and the bone collections its bones belong in.

Nothing here writes to the armature's edit data. The imported armature never enters edit
mode at all: the face shading stores `Bip001Head`'s rest rotation, and a bone that moves in
edit mode turns the face shadow away from the face, silently. Rest transforms are read from `armature.data.bones[name].matrix_local` in object
mode.

Bone collections are the one thing this module does write, and they are not edit data.
"""

import re
from pathlib import Path

import bpy

from ..importer import finish
from ..core import kinds, naming
from ..mech import mech_rig

# What the import leaves behind.
ARMATURE_PATTERN = re.compile(r"^R2T1.*_LOD0_Skeleton$")

# Absent any of these, it is not a character skeleton.
CORE_BONES = ("Bip001", "Bip001Pelvis", "Bip001Head", "Bip001LUpperArm", "Bip001LThigh")

SIDES = ("L", "R")

# A monster or an NPC is rigged like a character when it has a human body: these bones, standing upright.
RIG_KINDS = (kinds.MONSTER, kinds.NPC)
BODY_BONES = CORE_BONES[:3] + ("Bip001Spine", "Bip001Spine1", "Bip001Spine2", "Bip001Neck") + tuple(
    "Bip001%s%s" % (side, part) for side in SIDES
    for part in ("Clavicle", "UpperArm", "Forearm", "Hand", "Thigh", "Calf", "Foot"))
# How much of the way from the feet to the pelvis, and from the pelvis to the neck, has to go straight up at rest.
# Animals share the bone names, but their back or their legs lie flatter than this.
UPRIGHT = 0.75

# Bones in this collection are attachment points, not deformers, and are never
# constrained or reclassified.
SOCKET_COLLECTION = "Sockets"
SOCKET_PROPERTY = "is_socket"


# ---------------------------------------------------------------------- the armature

def candidates():
    """Every object in the file that looks like an imported WW skeleton."""
    return [obj for obj in bpy.data.objects
            if obj.type == "ARMATURE"
            and (ARMATURE_PATTERN.match(naming.strip_suffix(obj.name)) or mech_rig.is_leader(obj))]


def is_rig_kind(obj):
    """Is this the imported armature of a monster or an NPC?"""
    if obj is None or obj.type != "ARMATURE" or not obj.get(finish.MODEL_PROPERTY) or mech_rig.is_leader(obj):
        return False
    return kinds.kind_of(Path(str(obj[finish.MODEL_PROPERTY]))) in RIG_KINDS


def has_human_body(armature):
    """Two arms, two legs, a spine and a neck, standing upright at rest."""
    bones = armature.data.bones
    if any(name not in bones for name in BODY_BONES):
        return False
    pelvis, neck = bones["Bip001Pelvis"].head_local, bones["Bip001Neck"].head_local
    feet = (bones["Bip001LFoot"].head_local + bones["Bip001RFoot"].head_local) / 2.0
    return all(way.length > 1e-6 and way.normalized().z >= UPRIGHT for way in (neck - pelvis, pelvis - feet))


def is_person(obj):
    """A monster or an NPC with a human body, which the rig fits like a character."""
    return is_rig_kind(obj) and has_human_body(obj)


def is_refused(obj):
    """A monster or an NPC the rig does not fit: it has no human body."""
    return is_rig_kind(obj) and not has_human_body(obj)


def people():
    """Every imported monster and NPC with a human body."""
    return [obj for obj in bpy.data.objects if is_person(obj)]


def imported_of(obj, depth=0):
    """The imported armature `obj` belongs to, or None: the armature itself, a mesh's
    (Armature modifier, else parent), or the one a `<Char>_Rig` / `<Char>_Metarig` was
    built for. A character's, a mech's, or that of a monster or an NPC with a human body."""
    if obj is None or depth > 3:
        return None
    mech = mech_rig.leader_of(obj)
    if mech is not None:
        return mech
    if obj.type == "ARMATURE" and ARMATURE_PATTERN.match(naming.strip_suffix(obj.name)):
        return obj
    if is_person(obj):
        return obj
    if obj.type == "MESH":
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object is not None:
                return imported_of(modifier.object, depth + 1)
        return imported_of(obj.parent, depth + 1)
    if obj.type == "ARMATURE":
        name = naming.strip_suffix(obj.name)
        for suffix in ("_Rig", "_Metarig"):
            if name.endswith(suffix):
                character = name[:-len(suffix)]
                return next((a for a in candidates() + people() if character_of(a) == character),
                            None)
    return None


def chosen():
    """The armatures a tool may act on: the selected character's when the active
    object belongs to one, else every imported armature (so "exactly one" still means the
    file has one character). With two characters in the scene a tool needs a selection."""
    found = candidates()
    if len(found) <= 1:
        return found
    picked = imported_of(getattr(bpy.context, "active_object", None))
    return [picked] if picked in found else found


def imported_armature(obj):
    """The armature with a model on it that `obj` belongs to, whatever the model is, or None."""
    while obj is not None:
        if obj.type == "ARMATURE" and obj.get(finish.MODEL_PROPERTY):
            return obj
        obj = obj.parent
    return None


def chosen_for_rig():
    """The armatures the rig tools may act on: the selection's own, be it a character, a mech, or a monster or an
    NPC with a human body; none when the selection is a monster or an NPC without one. With nothing of the kind
    selected, the file's characters, else its monsters and NPCs with a human body."""
    active = getattr(bpy.context, "active_object", None)
    picked = imported_of(active)
    if picked is not None:
        return [picked]
    if is_refused(imported_armature(active)):
        return []
    return chosen() or people()


def find_armature(report=None):
    """The one imported armature to rig, or None when there is not exactly one (the
    selected model's, when several are in the file)."""
    found = chosen_for_rig()
    if len(found) == 1:
        return found[0]
    if report is not None:
        report.warn("rig", "expected exactly one model with a human body, found %d%s"
                           % (len(found),
                              ": " + ", ".join(o.name for o in found) if found else ""))
    return None


def missing_core(armature):
    """The core bones that are not there. Empty means it is a character."""
    if armature is None:
        return list(CORE_BONES)
    present = armature.data.bones
    return [name for name in CORE_BONES if name not in present]


def model_path_of(armature):
    """The `.uemodel` the setup remembered on the armature."""
    return finish.model_of(armature) if armature else None


# ------------------------------------------------------------------ the body type

# The nine body types, as the export spells them under `Role/`. The twist
# constants are per body type, so this has to be right.
BODY_TYPES = ("FemaleM", "FemaleMS", "FemaleS", "FemaleXL", "FemaleZ", "FemaleZ2",
              "MaleM", "MaleS", "MaleXL")

# The `Bip001*` count each body type should have, for cross-checking the folder.
CORE_COUNTS = {
    "FemaleM": 91, "FemaleS": 91, "FemaleXL": 91, "MaleM": 91, "MaleS": 91, "MaleXL": 91,
    "FemaleMS": 105, "FemaleZ": 121, "FemaleZ2": 60,
}


def body_type(armature, report=None):
    """The body type, from the export folder, cross-checked against the bones.

    The folder is the only place the body type is written down; the bone count is a
    sanity check on it, not a substitute, because six of the nine types share a count.
    A disagreement is reported and the folder still wins -- a character with an unusual
    extra bone is likelier than a character in the wrong folder.
    """
    if mech_rig.is_leader(armature):
        return None         # a mech has no twist bones for the constants to serve
    model = model_path_of(armature)
    found = None
    if model is not None:
        for part in model.parts:
            if part in BODY_TYPES:
                found = part
                break
    if found is None:
        if report is not None and is_rig_kind(armature):
            report.note("this model has none of the characters' body types, so the twist bones use the shares that "
                        "fit most monsters")
        elif report is not None:
            report.warn("rig", "no body type in the model path, so the twist constants "
                               "cannot be chosen; %s"
                               % (model or "the armature remembers no model"))
        return None

    wanted = CORE_COUNTS.get(found)
    actual = len(core_bones(armature))
    if report is not None and wanted is not None and actual != wanted and not is_rig_kind(armature):
        report.warn("rig", "%s should have %d Bip001* bones and this one has %d; the "
                           "folder still decides the body type"
                           % (found, wanted, actual))
    return found


def core_bones(armature):
    """Every `Bip001*` bone, which is the part the body-type check counts."""
    if armature is None:
        return []
    return [b.name for b in armature.data.bones if b.name.startswith("Bip001")]


# ------------------------------------------------------------- feature detection

class Features:
    """What this particular skeleton has. Detected, never assumed."""

    def __init__(self):
        self.metacarpals = {}      # side -> [finger numbers that have four bones]
        self.third_twist = {}      # side -> bool, ForeTwist2 / ThighTwist2
        self.extra_neck = False    # Bip001Neck1, so the spine chain is 7 links
        self.full_toes = {}        # side -> bool, five toes each with a second bone
        self.toe_chains = {}       # side -> [[game bones, root to tip]], the toes off Toe0/Foot
        self.correctives = False   # Bip001_{S}_Elbow_F and friends

    @property
    def spine_links(self):
        return 7 if self.extra_neck else 6

    def summary(self):
        metacarpals = sorted({n for fingers in self.metacarpals.values() for n in fingers})
        return ("metacarpals on %s, third twist %s, %d spine links, full toes %s, "
                "%d toe chain(s), correctives %s"
                % (metacarpals or "no finger",
                   "yes" if any(self.third_twist.values()) else "no",
                   self.spine_links,
                   "yes" if any(self.full_toes.values()) else "no",
                   sum(len(c) for c in self.toe_chains.values()),
                   "yes" if self.correctives else "no"))

    def __repr__(self):
        return "<Features %s>" % self.summary()


def detect(armature):
    """Run every detection test against the armature."""
    features = Features()
    if armature is None:
        return features
    bones = armature.data.bones

    for side in SIDES:
        # A finger with a metacarpal has four bones, so a third numbered joint exists.
        features.metacarpals[side] = [n for n in range(5)
                                      if "Bip001%sFinger%d3" % (side, n) in bones]
        features.third_twist[side] = ("Bip001%sForeTwist2" % side in bones
                                      or "Bip001%sThighTwist2" % side in bones)
        features.full_toes[side] = "Bip001%sToe1" % side in bones
        features.toe_chains[side] = toe_chains(bones, side)

    features.extra_neck = "Bip001Neck1" in bones
    features.correctives = any("Bip001_%s_Elbow_F" % side in bones for side in SIDES)
    return features


TOE_WORD = "Toe"


def toe_chains(bones, side):
    """One side's toes, each a chain of game bones from root to tip (toes are rigged
    like fingers).

    A toe is any bone with `Toe` in its name hanging off `Bip001{S}Toe0` or `Bip001{S}Foot`
    -- the leg's own `Toe0` excepted -- followed down through the children whose names say
    `Toe` too. Read off the hierarchy, because the export names them four ways:
    `Bone_Toe11_L` (Xin, Shen Xin), `Bone_Toe011_L` (Younuo), a lone `Bone_Toe001_L`
    (Linnai), and `Bip001LToe1`, `Bip001LToe11` straight off the foot (Fuludelisi, whose
    `Toe01` hangs off `Toe0`).
    """
    toe0, foot = "Bip001%sToe0" % side, "Bip001%sFoot" % side
    chains = []
    for bone in bones:
        name = naming.strip_suffix(bone.name)
        if (bone.parent is None or TOE_WORD not in name or name == toe0
                or naming.strip_suffix(bone.parent.name) not in (toe0, foot)):
            continue
        chain, node = [bone.name], bone
        while True:
            children = [c for c in node.children if TOE_WORD in naming.strip_suffix(c.name)]
            if len(children) != 1:
                break
            node = children[0]
            chain.append(node.name)
        chains.append(chain)
    return sorted(chains)


# ----------------------------------------------------------------- classification

BODY = "Body"
OTHER = "Other"
MECHA = "Mecha"

# By prefix, first match winning. Order matters: the twist and corrective tests
# below run before this, because they match inside a `Bip001*` name rather than at its
# start.
PREFIXES = (
    ("Bone_Hair", "Hair"),
    ("Bone_Piao", "Clothes"),
    ("Bone_Skirt", "Skirt"),
    ("Bone_Chest", "Chest"),
    ("Bone_Tail", "Tail"),
    ("Bone_Prop", "Prop"),
    ("Bone_Other", OTHER),
    ("WeaponProp", "Weapon"),
    ("HuluProp", "Weapon"),
    ("Facial_", "Facial"),
    # AimisiGD's mecha, a second body of its own hanging off the character's, collected
    # on its own (`mecha_bind` binds its limbs). Without a row here the hierarchy
    # fallback sweeps all 183 of them into `Body`, where they would be invisible.
    ("Bone_ADI", MECHA),
    ("Bone_Wing", MECHA),
)

# The older skeletons' names for the same chains, without the `Bone_` prefix: about 20 Role
# models carry `L_ChestBone01/02` and `R_ChestBone01/02` instead of `Bone_Chest*`
# (R2T1PlayerFemaleMd10011 among them), and many have `Hair_*`, `Piao_*`, `Skirt_*` chains.
# With no row they would fall into `Body` and get no control. Matched at the start,
# **case-insensitive** (`skirt_M_B`, `Skirt_L_A`), after `PREFIXES`; the export's own typos
# (`Hiar_`, `skrit_`) are listed as they are spelled.
LEGACY_PREFIXES = (
    ("l_chestbone", "Chest"),
    ("r_chestbone", "Chest"),
    ("hair", "Hair"),               # Hair_*, HairLong_Bone*, HairF_Bone*
    ("hiar_", "Hair"),
    ("fadai_", "Hair"),             # Yangyang's hair band
    ("piao", "Clothes"),
    ("skirt", "Skirt"),
    ("skrit_", "Skirt"),
    ("l_skirt_", "Skirt"),
    ("r_skirt_", "Skirt"),
)

# These match anywhere in a `Bip001*` name, not at the start.
TWIST_MARKERS = ("Twist",)
CORRECTIVE_MARKERS = ("_Elbow_", "_Knee_", "_Shoulder_", "_Leg_")

TWIST = "Twist"
CORRECTIVE = "Corrective"

# `Bip001_{S}_Calf` has no corrective marker in its name, but it is a corrective: its
# twist is always zero while it carries several degrees of swing.
CALF_CORRECTIVE = re.compile(r"^Bip001_[LR]_Calf$")

# Every collection this module can produce, in the order they should appear.
COLLECTIONS = (BODY, TWIST, CORRECTIVE, "Chest", "Skirt", "Clothes", "Hair", "Tail",
               "Prop", "Weapon", "Facial", MECHA, OTHER)


def under_bip001(bone):
    """Is this bone a descendant of `Bip001`? The last classification row is about the hierarchy."""
    node = bone
    while node is not None:
        if naming.strip_suffix(node.name) == "Bip001":
            return True
        node = node.parent
    return False


def classify(bone_name, bone=None):
    """Which bone collection a bone belongs in.

    ⚠ The last row is "everything else **under** `Bip001`", which is a question
    about the hierarchy and not about the name. Two deformers prove it: `Bone_Pelvis_M`,
    which hangs off `Bip001Pelvis`, and `Bone_HandTwist_{L,R}`.
    Neither starts with `Bip001` and neither matches a `Bone_*` prefix in the table, so a
    name-only test drops them. Pass the bone and they land in `Body`.

    Returns "" for a bone that is in none of them -- `Root`, and anything a future export
    adds outside the `Bip001` tree with an unknown prefix. Those are reported rather than
    swept into `Body`, because they are a sign the export gained something.
    """
    name = naming.strip_suffix(bone_name)

    if CALF_CORRECTIVE.match(name):
        return CORRECTIVE
    if name.startswith("Bip001"):
        if any(marker in name for marker in CORRECTIVE_MARKERS):
            return CORRECTIVE
        if any(marker in name for marker in TWIST_MARKERS):
            return TWIST
        return BODY

    for prefix, collection in PREFIXES:
        if name.startswith(prefix):
            return collection
    lower = name.lower()
    for prefix, collection in LEGACY_PREFIXES:
        if lower.startswith(prefix):
            return collection

    if mech_rig.is_mech_bone(bone) and name.startswith("Bone_") and not name.startswith("Bone_Case"):
        return MECHA            # armour plates; `Bone_Case*` only carry the launchers
    return BODY if bone is not None and under_bip001(bone) else ""


def is_socket(bone):
    """A socket is an attachment point and is left alone entirely."""
    if bone.get(SOCKET_PROPERTY):
        return True
    return any(naming.same(c.name, SOCKET_COLLECTION) for c in bone.collections)


def classify_all(armature, report=None):
    """{collection: [bone names]} for every bone, sockets and strays excluded."""
    found = {}
    strays = []
    if armature is None:
        return found
    for bone in armature.data.bones:
        if is_socket(bone):
            continue
        collection = classify(bone.name, bone)
        if not collection:
            strays.append(bone.name)
            continue
        found.setdefault(collection, []).append(bone.name)

    if strays and report is not None:
        # `Root` is expected here and is not worth a line on its own.
        unexpected = [n for n in strays if naming.strip_suffix(n) != "Root"]
        if unexpected:
            report.warn("rig", "%d bone(s) matched no known prefix and are under no "
                               "Bip001, so they are in no collection: %s"
                               % (len(unexpected), ", ".join(sorted(unexpected)[:12])))

    # The twist pass drives `Bip001*Twist*` and nothing else, so a twist-looking bone
    # outside that naming is worth a line -- it will end up in `Body`, undriven.
    # `Bone_HandTwist_{L,R}` on FemaleM is the case; the twist table has no row for it.
    if report is not None:
        loose = sorted(n for n in found.get(BODY, ()) if "Twist" in naming.strip_suffix(n))
        if loose:
            report.warn("rig", "%d twist-looking bone(s) outside the `Bip001*Twist*` "
                               "naming, so nothing drives them: %s"
                               % (len(loose), ", ".join(loose)))
    return found


# ------------------------------------------------------------- bone collections

def assign_collections(armature, report=None, grouped=None):
    """Make the bone collections and put each bone in its own.

    Bone collections are armature data, not edit data, so this needs no edit mode. An
    existing collection of the same name is reused rather than duplicated, so running
    twice is harmless.

    `grouped` is the result of `classify_all`, passed in when the caller has already run
    it -- classifying twice would report the same strays twice.
    """
    if grouped is None:
        grouped = classify_all(armature, report)
    if armature is None:
        return {}

    existing = {naming.strip_suffix(c.name): c for c in armature.data.collections_all}
    made = {}
    for name in COLLECTIONS:
        members = grouped.get(name)
        if not members:
            continue
        collection = existing.get(name)
        if collection is None:
            collection = armature.data.collections.new(name)
        for bone_name in members:
            bone = armature.data.bones.get(bone_name)
            if bone is not None:
                collection.assign(bone)
        made[name] = collection
    return made


# -------------------------------------------------------------------------- the report

def analyse(armature, report=None):
    """Everything this step knows about one skeleton, as a dict (armature, missing core
    bones, body type, features, collections), noted in the report."""
    result = {
        "armature": armature,
        "missing_core": missing_core(armature),
        "body_type": body_type(armature, report),
        "features": detect(armature),
        "collections": classify_all(armature, report),
    }
    if report is None:
        return result

    features = result["features"]
    report.note("body type %s, %d Bip001* bones, %s"
                % (result["body_type"] or "unknown", len(core_bones(armature)),
                   features.summary()))
    for name in COLLECTIONS:
        members = result["collections"].get(name)
        if members:
            report.note("%-10s %3d bone(s)" % (name, len(members)))

    # What was detected as absent is as worth saying as what was found.
    if not features.correctives:
        report.note("no corrective bones on this skeleton (nothing to collect)")
    if not any(features.third_twist.values()):
        report.note("no third forearm/thigh twist (the twist chains are two bones)")
    if features.extra_neck:
        report.note("Bip001Neck1 is present, so the spine chain is 7 links")

    # The mecha is a second body: collected on its own, its limbs bound by `mecha_bind`.
    mecha = result["collections"].get(MECHA)
    if mecha:
        report.note("%d mecha bone(s) (Bone_ADI*, Bone_Wing*) collected: the arm and leg "
                    "chains follow the body, the rest get a control each" % len(mecha))

    # The user has to triage these by hand, so they are named, not counted.
    others = result["collections"].get(OTHER)
    if others:
        report.warn("rig", "%d Bone_Other* bone(s), which cannot be classified "
                           "automatically -- triage with Rig Selected Chain: %s"
                           % (len(others), ", ".join(sorted(others))))
    return result


ARMATURE_TAIL = "_Skeleton"



def character_of(armature):
    """`Xuanling` from `R2T1XuanlingMd10011_LOD0_Skeleton`.

    The armature is the mesh's name plus `_Skeleton`, so the import's own parser does the
    work once that is off. Falls back to the object's name, which keeps the metarig's name
    unique even for a skeleton that does not match the pattern.
    """
    if armature is None:
        return "WW"
    # Run Setup's own name for it (`Zanni_2`), when it has one.
    from ..core import multi
    if multi.character_of(armature):
        return multi.character_of(armature)
    name = naming.strip_suffix(armature.name)
    if name.endswith(ARMATURE_TAIL):
        name = name[:-len(ARMATURE_TAIL)]
    return naming.character_from_mesh(name) or name
