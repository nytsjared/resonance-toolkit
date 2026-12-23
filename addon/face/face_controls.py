"""Which controls this character gets, and what each one drives.

The face key table turned into control descriptions. No Blender data is touched here; the
result is a plain list that `face_layout` lays out and `face_build` drives.

"Per side" is resolved by what exists, not by generation number. A per-side entry uses
`<base>_L` and `<base>_R` when both are present and the bare `<base>` otherwise, and
`pupils` picks the per-eye pads the same way. That one rule covers combined keys and the
global pupil keys at once:

* on generation 3 the halves exist, so the halves are driven and the combined key is
  deliberately left undriven -- driving both double-transforms the region, and the game's
  own body animations key only the halves
* on generations 1 and 2 only the combined key exists, so it is driven

The keys that end up undriven for this reason are returned, not silently dropped: the build
reports them, and baking an expression clip onto the panel has to fold them into the halves.
"""

from . import face_keys

ONE_SIDED = "one"
TWO_SIDED = "two"
PAD = "pad"

VERTICAL = "LOC_Y"
HORIZONTAL = "LOC_X"


class Control:
    """One slider, and the (key, sign, channel) rows it drives."""

    def __init__(self, section, name, kind, drives):
        self.section = section
        self.name = name
        self.kind = kind
        self.drives = drives            # [(key name, +1.0/-1.0, channel)]

    @property
    def keys(self):
        return [key for key, _sign, _channel in self.drives]

    def __repr__(self):
        return "<%s %s %s -> %s>" % (self.kind, self.section, self.name,
                                     ", ".join(self.keys))


# The face key table, in order, one tuple of rows per section. Each row is (kind, spec,
# per_side), where spec is read per kind:
#   one   -> (base,)                      per_side decides _L/_R
#   two   -> (positive base, negative base)
#   pad   -> (+X, -X, +Y, -Y)
PER_SIDE = "per_side"

BROWS = (
    (ONE_SIDED, ("B_Anger",), PER_SIDE),
    (ONE_SIDED, ("B_Happy",), PER_SIDE),
    (ONE_SIDED, ("B_Cheerful",), PER_SIDE),
    (ONE_SIDED, ("B_Sad",), PER_SIDE),
    (ONE_SIDED, ("B_Flat",), PER_SIDE),
    (ONE_SIDED, ("B_Puzzled",), PER_SIDE),
    (TWO_SIDED, ("B_Up_Add", "B_Down_Add"), PER_SIDE),
    # `B_AH_R` raises the character's left brow, `B_AH_L` lowers it. One control,
    # and + is the one whose name says R.
    (TWO_SIDED, ("B_AH_R", "B_AH_L"), None),
    (ONE_SIDED, ("B_Inside_Add",), None),
)
EYES = (
    (ONE_SIDED, ("E_Close",), PER_SIDE),
    (ONE_SIDED, ("E_Anger",), PER_SIDE),
    (ONE_SIDED, ("E_Sad",), PER_SIDE),
    (ONE_SIDED, ("E_Stare",), PER_SIDE),
    (ONE_SIDED, ("E_Blephar",), PER_SIDE),
    (ONE_SIDED, ("E_Smile",), PER_SIDE),
    (ONE_SIDED, ("E_Squint",), PER_SIDE),
    (ONE_SIDED, ("E_Focus",), None),
    (ONE_SIDED, ("E_Insipid",), None),
)
MOUTH = (
    (ONE_SIDED, ("M_Smile",), PER_SIDE),
    (ONE_SIDED, ("M_Ennui",), PER_SIDE),
    (ONE_SIDED, ("M_Squint",), PER_SIDE),
    (ONE_SIDED, ("M_Scared_Up",), PER_SIDE),
    (ONE_SIDED, ("M_Scared_Down",), PER_SIDE),
    (ONE_SIDED, ("M_meow",), PER_SIDE),
) + tuple((ONE_SIDED, (name,), None) for name in (
    "M_OpenSmall", "M_Laugh", "M_Scared", "M_ScaredTooth", "M_Anger", "M_Puff",
    "M_Trapezoid", "M_O", "M_A", "M_Nutcracker", "M_Close",
    # Their deltas are at cosine 0.00 and share no vertex -- upper lip against
    # lower lip. The names suggest they oppose; they do not, so two controls.
    "M_pout_Up", "M_pout_Down"))
VOWELS = tuple((ONE_SIDED, (name,), None) for name in face_keys.VOWELS)
POSITION = (
    (PAD, ("P_M_LMove_Add", "P_M_RMove_Add", "P_M_Up_Add", "P_M_Down_Add"), None),
    (TWO_SIDED, ("P_M_jawLeft", "P_M_jawRight"), None),
    (TWO_SIDED, ("P_Nose_Up", "P_Nose_Down"), None),
    (ONE_SIDED, ("P_M_L_Add",), None),
    (ONE_SIDED, ("P_M_R_Add",), None),
    (ONE_SIDED, ("P_M_ZL_Add",), None),
    (ONE_SIDED, ("P_M_ZR_Add",), None),
    (ONE_SIDED, ("P_M_Stretch",), PER_SIDE),
) + tuple((ONE_SIDED, (name,), None) for name in (
    "P_M_Forward",
    # MidPoint_Up and _Down are upper and lower lip, cosine 0.00, so they do not oppose either.
    "P_M_MidPoint_Up", "P_M_MidPoint_Down", "P_M_MidPoint_Add",
    "P_M_UpDownView_Add", "P_M_Scale_Add"))
CONTOUR = (
    (ONE_SIDED, ("C_ZL_Face",), None),
    (ONE_SIDED, ("C_ZR_Face",), None),
    # Their deltas are at cosine +0.21 / +0.38 and only partly share vertices. They do not oppose.
    (ONE_SIDED, ("C_Up_Face",), None),
    (ONE_SIDED, ("C_Down_Face",), None),
    (ONE_SIDED, ("C_M_Distant",), None),
)

TABLE = (
    ("Brows", BROWS),
    ("Eyes", EYES),
    ("Mouth", MOUTH),
    ("Vowels", VOWELS),
    ("Position", POSITION),
    ("Contour", CONTOUR),
)

# The pupil pads, which are the one place the control shape depends on what split
# exists rather than on the table.
PUPIL_PER_EYE = (
    ("L", ("Pupil_Out_L", "Pupil_In_L", "Pupil_Up_L", "Pupil_Down_L")),
    ("R", ("Pupil_In_R", "Pupil_Out_R", "Pupil_Up_R", "Pupil_Down_R")),
)
PUPIL_GLOBAL = ("Pupil_L", "Pupil_R", "Pupil_Up", "Pupil_Down")
PUPIL_BOTH = "Pupil_Both"
PUPIL_SCALE = "Pupil_Scale"

SIDES = ("_L", "_R")


def resolve(base, present):
    """[(control suffix, key name)] for a per-side entry, by what exists."""
    split = [base + side for side in SIDES]
    if all(name in present for name in split):
        return [(side.lstrip("_"), name) for side, name in zip(SIDES, split)]
    if base in present:
        return [("", base)]
    return []


def pad_rows(names):
    """(+X, -X, +Y, -Y) -> the four driver rows."""
    x_positive, x_negative, y_positive, y_negative = names
    return [(x_positive, +1.0, HORIZONTAL), (x_negative, -1.0, HORIZONTAL),
            (y_positive, +1.0, VERTICAL), (y_negative, -1.0, VERTICAL)]


def pupils(present):
    """Per-eye pads plus a both-eyes pad when the split exists, else one pad."""
    out = []
    per_eye = [(side, names) for side, names in PUPIL_PER_EYE
               if all(name in present for name in names)]
    if len(per_eye) == len(PUPIL_PER_EYE):
        for side, names in per_eye:
            out.append(Control("Pupils", "Pupil_" + side, PAD, pad_rows(names)))
        # Drives nothing of its own: it adds into each per-eye driver, so either pad
        # works and they combine; driving the global keys as well would
        # double-transform.
        out.append(Control("Pupils", PUPIL_BOTH, PAD, []))
    elif all(name in present for name in PUPIL_GLOBAL):
        out.append(Control("Pupils", "Pupil", PAD, pad_rows(PUPIL_GLOBAL)))

    if PUPIL_SCALE in present:
        out.append(Control("Pupils", PUPIL_SCALE, ONE_SIDED,
                           [(PUPIL_SCALE, +1.0, VERTICAL)]))
    return out


def plan(mesh):
    """Every control this character gets, and what stays undriven."""
    found = face_keys.classify(mesh)
    present = set(found["keys"])
    controls, driven = [], set()

    for section, rows in TABLE:
        for kind, spec, per_side in rows:
            if kind == ONE_SIDED:
                base = spec[0]
                pairs = resolve(base, present) if per_side else (
                    [("", base)] if base in present else [])
                for _suffix, name in pairs:
                    controls.append(Control(
                        section, name, ONE_SIDED, [(name, +1.0, VERTICAL)]))
            elif kind == TWO_SIDED:
                positive, negative = spec
                if per_side:
                    ups = dict(resolve(positive, present))
                    downs = dict(resolve(negative, present))
                    for suffix in sorted(set(ups) & set(downs)):
                        name = "%s%s" % (positive, "_" + suffix if suffix else "")
                        controls.append(Control(section, name, TWO_SIDED, [
                            (ups[suffix], +1.0, VERTICAL),
                            (downs[suffix], -1.0, VERTICAL)]))
                elif positive in present and negative in present:
                    controls.append(Control(section, positive, TWO_SIDED, [
                        (positive, +1.0, VERTICAL), (negative, -1.0, VERTICAL)]))
            elif kind == PAD and all(name in present for name in spec):
                controls.append(Control(section, spec[0], PAD, pad_rows(spec)))

    controls.extend(pupils(present))

    for name in sorted(found["sections"][face_keys.SPECIAL]):
        controls.append(Control(face_keys.SPECIAL, name, ONE_SIDED,
                                [(name, +1.0, VERTICAL)]))
    for name in sorted(found["sections"][face_keys.UNASSIGNED]):
        controls.append(Control(face_keys.UNASSIGNED, name, ONE_SIDED,
                                [(name, +1.0, VERTICAL)]))

    for control in controls:
        driven.update(control.keys)

    # What is left, and why: `combined` keys are reported, not driven.
    correctives = set(found["sections"][face_keys.CORRECTIVE])
    placeholders = set(found["placeholders"])
    combined = sorted(present - driven - correctives - placeholders)
    return {
        "controls": controls,
        "driven": driven,
        "combined": combined,
        "correctives": sorted(correctives),
        "placeholders": sorted(placeholders),
        "classified": found,
    }
