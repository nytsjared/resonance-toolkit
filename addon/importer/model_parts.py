"""A character in two parts: checked before anything is touched, then merged.

Daniya, Zanni, Kmola, Kakaluo and others ship their model in pieces beside the whole one:
`R2T1KamolaMd10011.uemodel` is her default outfit complete, `_Body` and `_Hair1` are that
outfit in two, and `_Hair2` / `_Hair3` are the hairstyles the complete model does not have.
So a second part is only for an outfit the plain model is not.

⚠ **The parts share one skeleton**: the parts of one model have the same bones at the same rest
positions. So one armature is kept, the other part's mesh is put on
it, and the meshes are joined -- then the setup carries on as if one model had come in, under
the name the plain model would have had (`R2T1DaniyaMd10011_LOD0`), which is what every later
stage and the rig look for.

⚠ **Checked up front, through UEFormat's own reader.** Both parts are read without importing
them -- each `.uemodel`'s material slots say what that part wears. Refused before the scene is
replaced:

* parts of two different models (`Md10011` with `Md20011`), or the same file twice
* the plain model with a part: it is already a whole character, so anything added to it
  doubles something -- plain Kmola plus `_Hair2` is two hairstyles
* a part of the character worn by both -- compared **without the state number**, because
  Kmola's `_Hair1` wears `Hair` and `_Hair2` wears `Hair_2`: different materials, the same
  hair twice (`json_read.STATE_SUFFIX`)
* two skeletons that are not the same bones
* two parts of different states: both carry state numbers and share none. Daniya's
  `_Body` wears Up02 / Down2 / Hair02 / Bangs2 and `_Up1` wears Face1 / Eye1 -- the plain
  model is state 1 whole, `_Body` + `_Up2` is state 2. A part without state numbers passes
  with any other, and so does a pair that shares a number: Kmola `_Body` (none) + `_Hair2`
  and Zanni `_Up1` + `_Up3` (whose `Bangs1 Hair1 Up3` shares state 1) are real outfits.
"""

import re
from pathlib import Path

import bpy

from ..core import naming, paths
from ..shading import routing

# `R2T1DaniyaMd10011` from `R2T1DaniyaMd10011_Body`, `R2T1KakaluoMd10011_1` or the plain
# `R2T1KamolaMd10011`.
MODEL_STEM = re.compile(r"^(?P<model>R2T1[A-Za-z]+Md\d+)(?:_(?P<part>.+))?$")
MESH_SUFFIX = "_LOD0"
SKELETON_SUFFIX = "_LOD0_Skeleton"


def part_of(path):
    """`Body` from `R2T1DaniyaMd10011_Body`; "" for the plain model."""
    path = paths.to_path(path)
    match = MODEL_STEM.match(path.stem) if path is not None else None
    return (match.group("part") or "") if match else ""


def worn(material_name):
    """The part a material dresses, state number dropped: `Hair` for `..Hair_2`."""
    from ..core import json_read
    return json_read.STATE_SUFFIX.sub("", routing.part_of(material_name) or material_name)


def model_of(path):
    """The model a `.uemodel` belongs to, or "" when the name does not say."""
    path = paths.to_path(path)
    match = MODEL_STEM.match(path.stem) if path is not None else None
    return match.group("model") if match else ""


class Part:
    """What one `.uemodel` wears and what it is rigged to, read without importing it."""

    def __init__(self, path, materials, bones, all_materials=()):
        self.path = path
        self.materials = materials      # character materials on its mesh, by name
        self.bones = bones              # skeleton bone names
        self.all_materials = set(all_materials)     # every material on its mesh (a monster's too), by name

    def __repr__(self):
        return "<Part %s: %s>" % (self.path.name, ", ".join(sorted(self.materials)))


def read(path):
    """A `Part`, or (None, why not)."""
    from . import ueformat
    if ueformat.package() is None:
        return None, "UEFormat is not installed, so %s cannot be read" % Path(path).name
    try:
        model = ueformat.parse(path)
    except (OSError, ValueError) as error:
        return None, "%s could not be read: %s" % (Path(path).name, error)

    lods = getattr(model, "lods", None)
    if not lods:
        return None, "%s holds no mesh" % Path(path).name
    # Only the character's own: a shared instance such as `MI_5XingStar` in both parts is
    # two separate marks, not a doubled mesh.
    every = {naming.strip_suffix(m.material_name) for m in lods[0].materials}
    materials = {name for name in every if routing.PART_NAME.match(name)}
    skeleton = getattr(model, "skeleton", None)
    bones = tuple(b.name for b in skeleton.bones) if skeleton is not None else ()
    return Part(Path(path), materials, bones, every), ""


def check(first, second):
    """Why these two cannot be one character, or "" when they can."""
    first, second = paths.to_path(first), paths.to_path(second)
    if first is None:
        return "choose the first part in Model"
    if first.resolve() == second.resolve():
        return "the second part is the same file as the first"
    if not model_of(first) or model_of(first) != model_of(second) \
            or first.parent.resolve() != second.parent.resolve():
        return ("%s and %s are not parts of one model -- both have to come from the same "
                "model folder" % (first.name, second.name))
    plain = [path.name for path in (first, second) if not part_of(path)]
    if plain:
        return ("%s is the whole default outfit already, so it cannot take a second part "
                "-- use it alone, or choose two parts (_Body, _Up1 ...)" % plain[0])

    parts = []
    for path in (first, second):
        part, problem = read(path)
        if part is None:
            return problem
        parts.append(part)
    a, b = parts

    shared = sorted({worn(m) for m in a.materials} & {worn(m) for m in b.materials})
    if shared:
        return ("%s and %s both carry the %s, so the character would come out with it "
                "twice -- choose two parts that do not overlap"
                % (first.name, second.name, ", ".join(shared)))
    if set(a.bones) != set(b.bones):
        return ("%s and %s are not rigged to the same skeleton (%d and %d bones)"
                % (first.name, second.name, len(a.bones), len(b.bones)))
    states_a, states_b = states(a.materials), states(b.materials)
    if states_a and states_b and not states_a & states_b:
        return ("%s wears state %s (%s) and %s state %s (%s) -- the game does not mix "
                "them; choose two parts of one state"
                % (first.name, _listed(states_a), ", ".join(sorted(routing.part_of(m) for m in numbered(a.materials))),
                   second.name, _listed(states_b), ", ".join(sorted(routing.part_of(m) for m in numbered(b.materials)))))
    return ""


def check_many(first, others):
    """Why these parts cannot be one character, or "" when they can: every pair passes `check`, and the parts that
    carry state numbers share one number (Daniya `_Body` is state 2, so `_Up2` joins it and `_Up1` does not)."""
    every = [paths.to_path(first)] + [paths.to_path(p) for p in others]
    for i, a in enumerate(every):
        for b in every[i + 1:]:
            problem = check(a, b)
            if problem:
                return problem
    shared, named = None, []
    for path in every:
        part, _problem = read(path)
        numbers = states(part.materials) if part is not None else set()
        if numbers:
            shared = numbers if shared is None else shared & numbers
            named.append("%s (%s)" % (path.name, _listed(numbers)))
    if shared is not None and not shared:
        return ("the parts wear different states (%s) -- the game does not mix them; choose parts of one state"
                % ", ".join(named))
    return ""


def numbered(materials):
    """The materials whose part carries a state number: `Up02`, `Hair_2`, not `Cloth`."""
    from ..core import json_read
    return [m for m in materials
            if json_read.STATE_SUFFIX.search(routing.part_of(m) or "")]


def states(materials):
    """The state numbers a part's materials carry: {2} for Daniya `_Body`."""
    from ..core import json_read
    return {int(json_read.STATE_SUFFIX.search(routing.part_of(m)).group().lstrip("_"))
            for m in numbered(materials)}


def _listed(numbers):
    return "/".join(str(n) for n in sorted(numbers))


# ------------------------------------------------------------------------- the merge

def pick(new_objects):
    """(armature, mesh) out of one part's import, either None when it is missing.

    Not `model_import.identify`: a part's mesh is `R2T1DaniyaMd10011_Body_LOD0`, which that
    pattern rightly does not take for a character. The merged result goes through it.
    """
    armature = next((o for o in new_objects if o.type == "ARMATURE"), None)
    mesh = next((o for o in new_objects if o.type == "MESH"), None)
    return armature, mesh


def merge(ctx, kept, other, other_path=None):
    """Put `other`'s mesh on `kept`'s armature and join the meshes into `kept`'s.

    `kept` and `other` are (armature, mesh). Returns (armature, mesh) under the plain
    model's names. ⚠ Joining meshes has no data path; shape keys, vertex groups, UVs and
    material slots are merged by name, which is what the parts need -- they share the
    skeleton the groups are named after.
    """
    armature, mesh = kept
    join_onto(armature, mesh, *other)

    model = model_of(ctx.model_path)
    mesh.name = mesh.data.name = model + MESH_SUFFIX
    armature.name = armature.data.name = model + SKELETON_SUFFIX
    other_path = other_path if other_path is not None else ctx.second_model
    ctx.report.note("two parts merged into %s: %s and %s"
                    % (mesh.name, ctx.model_path.name, other_path.name if other_path is not None else other[1].name))
    return armature, mesh


def join_onto(armature, mesh, spare_armature, spare_mesh):
    """`spare_mesh` onto `armature` (parent and Armature modifier), `spare_armature` deleted,
    then the meshes joined into `mesh`. Shared with the NPC parts.

    A static mesh (no `spare_armature`) is joined as it is: its vertices carry no bone weights, so the model's Armature
    modifier leaves them where the export put them."""
    if spare_armature is not None:
        for child in list(spare_armature.children):
            world = child.matrix_world.copy()
            child.parent = armature
            child.matrix_world = world
        for modifier in spare_mesh.modifiers:
            if modifier.type == "ARMATURE" and modifier.object == spare_armature:
                modifier.object = armature
        data = spare_armature.data
        bpy.data.objects.remove(spare_armature, do_unlink=True)
        if data.users == 0:
            bpy.data.armatures.remove(data)

    view_layer = bpy.context.view_layer
    for obj in view_layer.objects:
        obj.select_set(False)
    mesh.select_set(True)
    spare_mesh.select_set(True)
    view_layer.objects.active = mesh
    with bpy.context.temp_override(active_object=mesh, object=mesh,
                                   selected_objects=[mesh, spare_mesh],
                                   selected_editable_objects=[mesh, spare_mesh]):
        bpy.ops.object.join()
    return armature, mesh
