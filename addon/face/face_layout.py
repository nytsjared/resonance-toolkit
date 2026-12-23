"""Where each control sits, in units of the head height `H`.

Over the face, not beside it. Columns of sliders in a bank beside the head read as a wall
of text. So the panel sits on the face, each control placed where it acts --
brows above the eyes, an arc of expressions around each eye, the mouth below, and only
the things that have no place on a face in rows underneath.

Origin is eye level, centre of the face. `+x` is the character's left, which is the
viewer's right, so the panel is read the way the face is.

No tracks and no frames. The widget *is* the handle and the
`Limit Location` bounds it; drawing the range as well doubles the line count for nothing.

There are more than a hundred keys. So the face regions take
what belongs on a face and everything else -- vowels, mouth position, contour, the `S_`
slots -- goes in rows below it, still on the panel.
"""

import math

from mathutils import Vector

from . import face_controls, face_keys

# Anchors, in units of H.
EYE_X = 0.23
EYE_Y = 0.0
EYE_RADIUS = 0.17
BROW_Y = 0.30
BROW_STEP = 0.085
MOUTH_Y = -0.34
MOUTH_X = 0.13
ROW_STEP = 0.10
COLUMN_STEP = 0.075
CONTOUR_X = 0.60
SPREAD = 1.05

# Where each banked section starts: below the face, except Contour, which runs down its sides.
BANK_Y = {
    "Mouth": -0.46,
    "Vowels": -0.66,
    "Position": -0.80,
    "Contour": -0.30,
    face_keys.SPECIAL: -1.06,
    face_keys.UNASSIGNED: -1.30,
}
PER_ROW = 12


def side_of(name):
    for side in ("_L", "_R"):
        if name.endswith(side):
            return name[:-len(side)], side[1:]
    return name, ""


def row(names, y, step=COLUMN_STEP, centre=0.0):
    """A centred row. Returns {name: (x, y)}."""
    if not names:
        return {}
    width = (len(names) - 1) * step
    return {name: Vector((centre - width * 0.5 + index * step, y))
            for index, name in enumerate(names)}


def mirrored(names):
    """A per-side pair goes R then L, so `L` ends up at the greater +x.

    Rows run left to right in increasing x and +x is the character's left, so table order
    would put `L` on the wrong side, `P_M_Stretch_L` among them.
    """
    out, seen = [], set()
    for name in names:
        if name in seen:
            continue
        base, side = side_of(name)
        if side == "L" and base + "_R" in names:
            out.extend([base + "_R", base + "_L"])
            seen.update(out[-2:])
        elif side == "R" and base + "_L" in names:
            out.extend([base + "_R", base + "_L"])
            seen.update(out[-2:])
        else:
            out.append(name)
            seen.add(name)
    return out


def rows(names, y, per_row=PER_ROW, step=COLUMN_STEP, drop=ROW_STEP):
    names = mirrored(names)
    out = {}
    for line in range(0, len(names), per_row):
        out.update(row(names[line:line + per_row], y - (line // per_row) * drop, step))
    return out


def arc(names, centre, radius, start, end, mirrored=False):
    """An arc of controls around a point -- the reference's fan around each eye."""
    if not names:
        return {}
    out = {}
    for index, name in enumerate(names):
        fraction = index / max(len(names) - 1, 1)
        angle = math.radians(start + (end - start) * fraction)
        x = math.cos(angle) * radius * (-1.0 if mirrored else 1.0)
        out[name] = centre + Vector((x, math.sin(angle) * radius))
    return out


def by_side(controls):
    """{base: {side: control name}} for one section, in table order."""
    grouped, order = {}, []
    for control in controls:
        base, side = side_of(control.name)
        if base not in grouped:
            grouped[base] = {}
            order.append(base)
        grouped[base][side] = control.name
    return grouped, order


def place(controls):
    """{control name: (x, y) in units of H}."""
    sections = {}
    for control in controls:
        sections.setdefault(control.section, []).append(control)

    spots = {}
    spots.update(place_pupils(sections.get("Pupils", ())))
    spots.update(place_eyes(sections.get("Eyes", ())))
    spots.update(place_brows(sections.get("Brows", ())))
    spots.update(place_mouth(sections.get("Mouth", ())))
    spots.update(place_contour(sections.get("Contour", ())))

    for section in ("Vowels", "Position", face_keys.SPECIAL, face_keys.UNASSIGNED):
        members = [c.name for c in sections.get(section, ())]
        spots.update(rows(members, BANK_Y[section]))
    return spots


def place_pupils(controls):
    """A pad at each eye, the both-eyes pad between them, size below."""
    spots = {}
    for control in controls:
        if control.name == face_controls.PUPIL_BOTH:
            spots[control.name] = Vector((0.0, EYE_Y))
        elif control.name == face_controls.PUPIL_SCALE:
            spots[control.name] = Vector((0.0, EYE_Y - 0.15))
        else:
            _base, side = side_of(control.name)
            spots[control.name] = Vector(
                (EYE_X if side == "L" else -EYE_X if side == "R" else 0.0, EYE_Y))
    return spots


def place_eyes(controls):
    """The reference's fan: an arc of expressions around each eye."""
    grouped, order = by_side(controls)
    spots = {}
    for side, mirrored in (("L", False), ("R", True)):
        names = [grouped[base][side] for base in order if side in grouped[base]]
        centre = Vector((EYE_X if side == "L" else -EYE_X, EYE_Y))
        spots.update(arc(names, centre, EYE_RADIUS, -70.0, 70.0, mirrored))
    shared = [grouped[base][""] for base in order if "" in grouped[base]]
    spots.update(row(shared, EYE_Y - 0.26))
    return spots


def place_brows(controls):
    """A row above each eye, mirrored, so a brow control sits over its own brow."""
    grouped, order = by_side(controls)
    spots = {}
    for side in ("L", "R"):
        names = [grouped[base][side] for base in order if side in grouped[base]]
        direction = 1.0 if side == "L" else -1.0
        for index, name in enumerate(names):
            spots[name] = Vector((direction * (EYE_X - 0.09 + index * BROW_STEP * 0.45),
                                  BROW_Y + (index % 2) * 0.055))
    shared = [grouped[base][""] for base in order if "" in grouped[base]]
    spots.update(row(shared, BROW_Y + 0.14))
    return spots


def place_mouth(controls):
    """Per-side controls beside the mouth, the rest in rows under it."""
    grouped, order = by_side(controls)
    spots = {}
    for side in ("L", "R"):
        names = [grouped[base][side] for base in order if side in grouped[base]]
        direction = 1.0 if side == "L" else -1.0
        for index, name in enumerate(names):
            spots[name] = Vector((direction * (MOUTH_X + (index // 3) * 0.075),
                                  MOUTH_Y + (index % 3) * 0.07))
    shared = [grouped[base][""] for base in order if "" in grouped[base]]
    spots.update(rows(shared, BANK_Y["Mouth"]))
    return spots


def place_contour(controls):
    """Down the outside of the face, where the jawline is."""
    spots = {}
    for index, control in enumerate(controls):
        base, side = side_of(control.name)
        left = base.endswith("ZL_Face") or side == "L"
        right = base.endswith("ZR_Face") or side == "R"
        direction = 1.0 if left else -1.0 if right else 0.0
        if direction:
            spots[control.name] = Vector((direction * CONTOUR_X,
                                          BANK_Y["Contour"] - (index // 2) * ROW_STEP))
        else:
            spots[control.name] = Vector((0.0, BANK_Y["Contour"] - 0.42
                                          - index * ROW_STEP * 0.6))
    return spots


def widget_for(control):
    """The widget for a control's kind, as the reference draws them: a square for a pad, a
    diamond for a two-sided slider, a triangle for a one-sided one."""
    if control.kind == face_controls.PAD:
        return "square"
    if control.kind == face_controls.TWO_SIDED:
        return "diamond"
    return "triangle"
