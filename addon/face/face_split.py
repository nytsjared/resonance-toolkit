"""Split a combined shape key into its left and right halves.

Generation 3 ships every brow and eye expression both combined and split; generations 1
and 2 ship only the combined key. This makes the halves for them, so the face panel's
per-side controls work on every generation.

A hard split on the sign of the basis X is exactly what the game does. On Xuanling, which
ships both, splitting her combined `B_Anger`, `B_Cheerful`, `B_Down_Add`,
`B_Flat`, `B_Happy`, `B_Sad`, `B_Up_Add`, `E_Anger`, `E_Blephar`, `E_Close`, `E_Sad` and
`E_Stare` at `x = 0` reproduces the game's own `_L` and `_R` to 0.000000 on all twelve.
`+X` is the character's left, so `x >= 0` is the left half.

Neither half moves the midline, as the game's own halves don't. On most characters none
of these keys moves a vertex within 1e-4 of `x = 0` -- the brows and eyes are separate
islands. Some do: Rover (`PlayerFemaleMd20011`) has two forehead vertices at x = 3e-6 that
move 0.83 mm in *every* key, mouth keys included, so refusing such keys would cost the
panel its per-side controls. The game's own split halves on Jingran leave 3-5 midline
vertices of each brow key that neither half moves. `split()` does the same, and says how
much it left out.

The pupils split into differently named halves. `Pupil_R` moves both pupils toward
the character's right, which is *out* for the right eye and *in* for the left, so its
halves are `Pupil_Out_R` and `Pupil_In_L`, not `Pupil_R_R` and `Pupil_R_L`. Generation 3
ships both, and the identities hold exactly (`Pupil_R = Pupil_Out_R + Pupil_In_L`).

The combined key is kept, as generation 3 keeps it. Left + right reproduces it exactly
everywhere but the midline (`recombined_error`).
"""

MIDLINE = 1e-4
MOVED = 1e-6

# The expressions the face panel drives per side. Some are split already on generation 3,
# which is left alone.
KEYS = (
    "B_Anger", "B_Happy", "B_Cheerful", "B_Sad", "B_Flat", "B_Up_Add", "B_Down_Add",
    "B_Inside_Add", "E_Close", "E_Anger", "E_Sad", "E_Focus", "E_Insipid", "E_Stare",
    "E_Blephar",
    # One scale for both pupils in the game; the panel scales each eye on its own
    # (`Pupil_Scale_L` / `Pupil_Scale_R` bones).
    "Pupil_Scale",
)

# Source: (left-eye half, right-eye half). The left eye is at +X.
PUPILS = {
    "Pupil_Up": ("Pupil_Up_L", "Pupil_Up_R"),
    "Pupil_Down": ("Pupil_Down_L", "Pupil_Down_R"),
    "Pupil_R": ("Pupil_In_L", "Pupil_Out_R"),
    "Pupil_L": ("Pupil_Out_L", "Pupil_In_R"),
}


def halves(name):
    """(left name, right name) for a key: the pupil table, or `_L` / `_R`."""
    return PUPILS.get(name, (name + "_L", name + "_R"))


def coordinates(block):
    flat = [0.0] * (len(block.data) * 3)
    block.data.foreach_get("co", flat)
    return flat


def on_midline(basis, source):
    """How far this key moves each vertex within `MIDLINE` of x = 0: {index: distance}."""
    found = {}
    for i in range(0, len(basis), 3):
        if abs(basis[i]) > MIDLINE:
            continue
        dx = source[i] - basis[i]
        dy = source[i + 1] - basis[i + 1]
        dz = source[i + 2] - basis[i + 2]
        moved = dx * dx + dy * dy + dz * dz
        if moved > MOVED * MOVED:
            found[i // 3] = moved ** 0.5
    return found


def split(mesh, name):
    """Make the left and right halves of `name` on one mesh. Returns (status, detail).

    The detail is empty unless midline vertices were left out of both halves.
    """
    keys = mesh.data.shape_keys
    left_name, right_name = halves(name)
    if keys is None or name not in keys.key_blocks:
        return "absent", ""
    if left_name in keys.key_blocks and right_name in keys.key_blocks:
        return "already split", ""

    basis_block = keys.reference_key
    source_block = keys.key_blocks[name]
    basis = coordinates(basis_block)
    source = coordinates(source_block)

    crossing = on_midline(basis, source)

    made = {}
    for side_name in (left_name, right_name):
        block = keys.key_blocks.get(side_name)
        if block is None:
            block = mesh.shape_key_add(name=side_name, from_mix=False)
        block.relative_key = basis_block
        block.slider_min = source_block.slider_min
        block.slider_max = source_block.slider_max
        made[side_name] = block

    left, right = list(basis), list(basis)
    for i in range(0, len(basis), 3):
        if i // 3 in crossing:
            continue                                    # neither half, as the game does
        target = left if basis[i] >= 0.0 else right
        target[i] = source[i]
        target[i + 1] = source[i + 1]
        target[i + 2] = source[i + 2]
    made[left_name].data.foreach_set("co", left)
    made[right_name].data.foreach_set("co", right)
    mesh.data.update()
    if crossing:
        return "split", "%d midline vertex(es) left out, up to %.2f mm" % (
            len(crossing), max(crossing.values()) * 1000.0)
    return "split", ""


def recombined_error(mesh, name):
    """How far left + right is from the combined key off the midline. 0 is lossless.

    The midline is left out on purpose -- `split()` gives it to neither half.
    """
    keys = mesh.data.shape_keys
    left_name, right_name = halves(name)
    basis = coordinates(keys.reference_key)
    whole = coordinates(keys.key_blocks[name])
    left = coordinates(keys.key_blocks[left_name])
    right = coordinates(keys.key_blocks[right_name])
    worst = 0.0
    for i in range(len(basis)):
        if abs(basis[i - i % 3]) <= MIDLINE:
            continue
        joined = basis[i] + (left[i] - basis[i]) + (right[i] - basis[i])
        worst = max(worst, abs(joined - whole[i]))
    return worst


def wrong_side(mesh, name):
    """Vertices a half moves on the other side of the face. Should be none."""
    keys = mesh.data.shape_keys
    left_name, right_name = halves(name)
    basis = coordinates(keys.reference_key)
    wrong = 0
    for side_name, keep in ((left_name, lambda x: x >= 0.0),
                            (right_name, lambda x: x < 0.0)):
        half = coordinates(keys.key_blocks[side_name])
        for i in range(0, len(basis), 3):
            moved = sum((half[i + k] - basis[i + k]) ** 2 for k in range(3))
            if moved > MOVED * MOVED and not keep(basis[i]):
                wrong += 1
    return wrong


def run(meshes, names=KEYS + tuple(PUPILS), report=None):
    """Split every listed key on each mesh that carries it.
    Returns [(mesh name, key name, status, detail)], one row per mesh and key."""
    results = []
    for mesh in meshes:
        if mesh.type != "MESH" or mesh.data.shape_keys is None:
            continue
        for name in names:
            status, detail = split(mesh, name)
            results.append((mesh.name, name, status, detail))
    if report is not None:
        done = sum(1 for r in results if r[2] == "split")
        report.note("%d shape key(s) split into left and right halves" % done)
        # Reported, not hidden: the halves recombine to the key everywhere but here.
        trimmed = [r for r in results if r[2] == "split" and r[3]]
        if trimmed:
            report.warn("rig", "%d split key(s) move the midline, which neither half "
                               "moves, as in the game's own halves: %s"
                        % (len(trimmed), ", ".join("%s (%s)" % (r[1], r[3])
                                                    for r in trimmed[:4])))
    return results
