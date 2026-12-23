"""What this character's face is made of.

Classification only: which shape keys exist, which section each belongs to, which `S_`
slots are real, which keys have no home, and which `Facial_*` bones sit in which region.
Nothing is built here.

The inventory is a static table, matched by exact name. Within a generation the key names
are identical on every character, and each generation is a strict superset of the one
before. So the panel is *table ∩ this character's keys*, never pattern matching, and it
cannot be anything else:

* `E` is a vowel and `E_Close` is an eye key; `A` is a vowel and `M_A` is a mouth shape.
  Anything classifying by prefix gets these wrong.
* `P_M_L_Add`, `P_M_ZL_Add` and `C_ZL_Face` carry the side **inside** the name, not as a
  `_L` suffix.

A key is matched as its bare name, or as that name plus `_L` / `_R` -- generation 3's
per-side split. Nothing else.

`L_*` and `R_*` are the body rig's shoulder correctives, not face keys.
"""

import re

from ..core import naming

# The three generations, by key count excluding Basis.
GENERATIONS = {86: 1, 105: 2, 161: 3}

# A slot moving fewer than this many vertices is a placeholder.
PLACEHOLDER_LIMIT = 10
MOVED = 1e-6

BROWS = (
    "B_Anger", "B_Happy", "B_Cheerful", "B_Sad", "B_Flat", "B_Puzzled",
    "B_Up_Add", "B_Down_Add", "B_AH", "B_Inside_Add",
)
EYES = (
    "E_Close", "E_Anger", "E_Sad", "E_Stare", "E_Blephar",
    "E_Smile", "E_Squint", "E_Focus", "E_Insipid",
)
PUPILS = (
    "Pupil_Up", "Pupil_Down", "Pupil_L", "Pupil_R",
    "Pupil_In", "Pupil_Out", "Pupil_Scale",
)
MOUTH = (
    "M_Smile", "M_Ennui", "M_Squint", "M_Scared_Up", "M_Scared_Down", "M_meow",
    "M_OpenSmall", "M_Laugh", "M_Scared", "M_ScaredTooth", "M_Anger", "M_Puff",
    "M_Trapezoid", "M_O", "M_A", "M_Nutcracker", "M_Close", "M_pout_Up", "M_pout_Down",
)
# Exact names. `A` and `E` are vowels; `M_A` and `E_Close` are not.
VOWELS = ("Aa", "A", "E", "I", "O", "U", "UTooth")
POSITION = (
    "P_M_LMove_Add", "P_M_RMove_Add", "P_M_Up_Add", "P_M_Down_Add",
    "P_M_jawLeft", "P_M_jawRight", "P_Nose_Up", "P_Nose_Down",
    "P_M_L_Add", "P_M_R_Add", "P_M_ZL_Add", "P_M_ZR_Add", "P_M_Stretch",
    "P_M_Forward", "P_M_MidPoint_Up", "P_M_MidPoint_Down", "P_M_MidPoint_Add",
    "P_M_UpDownView_Add", "P_M_Scale_Add",
)
CONTOUR = ("C_ZL_Face", "C_ZR_Face", "C_Up_Face", "C_Down_Face", "C_M_Distant")

# The sections, in table order. The panel's bone collections are `Face <section>`.
SECTIONS = (
    ("Brows", BROWS),
    ("Eyes", EYES),
    ("Pupils", PUPILS),
    ("Mouth", MOUTH),
    ("Vowels", VOWELS),
    ("Position", POSITION),
    ("Contour", CONTOUR),
)
SPECIAL = "Special"
UNASSIGNED = "Unassigned"
CORRECTIVE = "Shoulder correctives"

SIDES = ("_L", "_R")
SLOT = re.compile(r"^S_\d+$")
SHOULDER = re.compile(r"^[LR]_")
BASIS = "Basis"

# Two naming schemes are in use, so regions come from keywords, matched as substrings and
# tested in this order: `Brow` comes before `Eye` because `Eyebrow` contains `Eye`.
# `Facial_Elbow_*` is the **brow**, sitting at brow height -- a translation slip in the
# game's own names, and the reason this is an explicit keyword list.
REGIONS = (
    ("Brow", ("EyebrowLine", "Eyebrow", "Elbow")),
    ("Eye", ("EyeLine", "Eye")),
    ("Cheek", ("CheekLine", "Cheek")),
    ("Jaw", ("FaceLine",)),
    ("Mouth", ("MouthLine", "Mouth")),
)
FACIAL_PREFIX = "Facial_"


def key_blocks(mesh):
    keys = mesh.data.shape_keys if mesh and mesh.type == "MESH" else None
    return list(keys.key_blocks) if keys else []


def face_keys(mesh):
    """Every shape key that is not the Basis."""
    return [b.name for b in key_blocks(mesh) if b.name != BASIS]


def generation(names):
    """1, 2 or 3, or None when the count matches no known generation."""
    return GENERATIONS.get(len(names))


def section_of(name):
    """The section this key belongs to, or None.

    Exact name, or exact name plus `_L`/`_R`. Never a prefix: `E` is a vowel.
    """
    for section, bases in SECTIONS:
        if name in bases:
            return section
        for side in SIDES:
            if name.endswith(side) and name[:-len(side)] in bases:
                return section
    return None


def moved_vertices(mesh, name, limit=MOVED):
    """How many vertices this key actually moves. Measured, not guessed."""
    keys = mesh.data.shape_keys
    block = keys.key_blocks.get(name)
    basis = keys.key_blocks.get(BASIS) or keys.reference_key
    if block is None or basis is None:
        return 0
    moved = 0
    for here, there in zip(block.data, basis.data):
        if (here.co - there.co).length > limit:
            moved += 1
    return moved


def character_keys(mesh):
    """Every key name across the character's parts. The import splits one object per material
    and drops from each the keys that move nothing on it, so the generation is counted over
    the mesh and its siblings under the same armature."""
    parent = mesh.parent if mesh is not None else None
    if parent is None or parent.type != "ARMATURE":
        return face_keys(mesh)
    found = set()
    for child in parent.children:
        if child.type == "MESH":
            found.update(face_keys(child))
    return sorted(found)


def classify(mesh):
    """{section: [key names]} plus the placeholder and generation findings.
    The sections are this mesh's keys; the generation is the character's (`character_keys`)."""
    names = face_keys(mesh)
    every = character_keys(mesh)
    grouped = {name: [] for name, _bases in SECTIONS}
    grouped[SPECIAL] = []
    grouped[UNASSIGNED] = []
    grouped[CORRECTIVE] = []
    placeholders = {}

    for name in names:
        if SHOULDER.match(name):
            grouped[CORRECTIVE].append(name)
            continue
        if SLOT.match(name):
            count = moved_vertices(mesh, name)
            if count < PLACEHOLDER_LIMIT:
                placeholders[name] = count
            else:
                grouped[SPECIAL].append(name)
            continue
        section = section_of(name)
        grouped[section or UNASSIGNED].append(name)

    return {
        "keys": names,
        "character_keys": every,
        "generation": generation(every),
        "sections": grouped,
        "placeholders": placeholders,
    }


def region_of(name):
    """Which region a `Facial_*` bone belongs to, by keyword. None if no match."""
    bare = naming.strip_suffix(name)
    for region, keywords in REGIONS:
        for keyword in keywords:
            if keyword.lower() in bare.lower():
                return region
    return None


def side_of(name):
    """From the trailing `_L` / `_R` / `_M`. Never by swapping L for R in the
    whole name: Aimisi has `Facial_Elbow_a_01_L` against `Facial_Elbow_a_02_R`."""
    bare = naming.strip_suffix(name)
    for side in ("_L", "_R", "_M"):
        if bare.endswith(side):
            return side[1:]
    return ""


def facial_bones(armature):
    """{region: [bone names]}, plus anything that matched no keyword."""
    found = {region: [] for region, _keywords in REGIONS}
    found[UNASSIGNED] = []
    for bone in armature.data.bones:
        if not naming.strip_suffix(bone.name).startswith(FACIAL_PREFIX):
            continue
        found[region_of(bone.name) or UNASSIGNED].append(bone.name)
    return found


def leaf_children(armature, names, parent="Bip001Head"):
    """Every `Facial_*` bone should be a leaf child of the head. Returns a line for each that is not."""
    wrong = []
    for name in names:
        bone = armature.data.bones.get(name)
        if bone is None:
            continue
        if bone.parent is None or naming.strip_suffix(bone.parent.name) != parent:
            wrong.append("%s hangs off %s"
                         % (name, bone.parent.name if bone.parent else "nothing"))
        elif bone.children:
            wrong.append("%s has %d child(ren)" % (name, len(bone.children)))
    return wrong


def lines(mesh, armature):
    """The face report's summary block."""
    found = classify(mesh)
    out = []

    keys, every = found["keys"], found["character_keys"]
    generation_ = found["generation"]
    out.append("Face keys     %d (%d across the parts), generation %s"
               % (len(keys), len(every),
                  generation_ if generation_ else
                  "unknown -- %d matches none of %s" % (len(every), sorted(GENERATIONS))))

    for section, _bases in SECTIONS:
        members = found["sections"][section]
        if members:
            out.append("  %-11s %d" % (section, len(members)))
    for section in (SPECIAL, CORRECTIVE):
        members = found["sections"][section]
        if members:
            out.append("  %-11s %d" % (section, len(members)))

    placeholders = found["placeholders"]
    out.append("  %-11s %d skipped, moving under %d vertices%s"
               % ("Placeholder", len(placeholders), PLACEHOLDER_LIMIT,
                  "" if not placeholders else ": " + ", ".join(
                      "%s(%d)" % (n, c) for n, c in sorted(placeholders.items())[:6])))

    unassigned = found["sections"][UNASSIGNED]
    out.append("  %-11s %d%s"
               % (UNASSIGNED, len(unassigned),
                  "" if not unassigned else ": " + ", ".join(sorted(unassigned)[:8])))

    regions = facial_bones(armature)
    total = sum(len(v) for v in regions.values())
    out.append("Facial bones  %d%s"
               % (total,
                  "" if not total else " -- " + ", ".join(
                      "%s %d" % (r, len(regions[r]))
                      for r, _k in REGIONS if regions[r])))
    stray = regions[UNASSIGNED]
    if stray:
        out.append("  %-11s %d matched no keyword: %s"
                   % (UNASSIGNED, len(stray), ", ".join(sorted(stray)[:6])))
    return out


def report(mesh, armature, run_report):
    """The same findings as warnings and notes, for the run report."""
    found = classify(mesh)
    for line in lines(mesh, armature):
        run_report.note(line)

    if found["generation"] is None:
        run_report.warn("rig", "%d face keys match no known generation (%s); the "
                               "inventory is a static table, so a new generation needs "
                               "the table extended" % (len(found["character_keys"]),
                                                sorted(GENERATIONS)))
    unassigned = found["sections"][UNASSIGNED]
    if unassigned:
        run_report.warn("rig", "%d face key(s) are not in the face key table and get a "
                               "slider in Face Unassigned: %s"
                        % (len(unassigned), ", ".join(sorted(unassigned))))
    stray = facial_bones(armature)[UNASSIGNED]
    if stray:
        run_report.warn("rig", "%d Facial_* bone(s) matched no region keyword: %s"
                        % (len(stray), ", ".join(sorted(stray))))
    return found
