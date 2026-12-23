"""An NPC assembled from up to three parts, chosen in any order.

Each part is its own skeletal mesh on its own skeleton asset; the generic three
(`NH_FemaleM_Suit_Skeleton`, `FemaleM_Face_Skeleton`, `NH_FemaleM_Hair_Skeleton`) hold the same
94 bones, and in game the parts follow one another by bone name. So one part's armature is kept
(the base, `order`), a bone another part's skeleton has and the base's lacks is copied onto it
under its parent, the other meshes go on it and all are joined, as a second part is joined.

Any parts, in any order: there are no Suit / Face / Hair slots and no body-type check.
"""

from pathlib import Path

import bpy

from ..core import kinds
from . import model_parts

PART_FOLDERS = ("_Suit", "_Face", "_Hair")      # `FemaleM_Suit`, `FemaleM_Face`, `FemaleM_Hair`
SUIT_FOLDER = "_Suit"
MESH_SUFFIX = "_LOD0"
SKELETON_SUFFIX = "_LOD0_Skeleton"


def body_type(path):
    """`FemaleM` from `.../NPC/FemaleM/FemaleM_Hair/x.uemodel`; for a part outside such a folder (copied out of the
    export, or the parts in one folder) the body its skeleton names; None for anything else."""
    folder = Path(path).parent.name
    for suffix in PART_FOLDERS:
        if folder.endswith(suffix):
            return folder[:-len(suffix)]
    found = kinds.npc_part_of(path) if Path(path).suffix.lower() == ".uemodel" else None
    return found[0] if found else None


def holds_part(folder):
    """True when `folder` holds a generic NPC part's `.uemodel` (by its skeleton)."""
    try:
        models = sorted(Path(folder).glob("*.uemodel"))
    except OSError:
        return False
    return any(kinds.npc_part_of(model) is not None for model in models)


def is_suit(path):
    """True for a part in a `<Body>_Suit` folder, or one whose skeleton is a Suit's."""
    if Path(path).parent.name.endswith(SUIT_FOLDER):
        return True
    found = kinds.npc_part_of(path)
    return bool(found) and found[1] == "Suit"


def order(chosen):
    """(base, others) from the parts in the order they were chosen, empty ones skipped.
    The base is the first Suit (by its folder, else its skeleton), so the NPC keeps the Suit's armature
    and name whichever field it was put in; with no Suit, the first part. (None, []) for none."""
    found = [Path(p) for p in chosen if p]
    if not found:
        return None, []
    base = next((p for p in found if is_suit(p)), found[0])
    return base, [p for p in found if p != base]


def check(base, parts):
    """An empty string when the parts can be assembled, else what is wrong."""
    if base is None:
        return "no part chosen"
    paths = [Path(base)] + [Path(p) for p in parts]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        return "not found: %s" % ", ".join(missing)
    if len({p.resolve() for p in paths}) != len(paths):
        return "the same file is chosen twice"
    return ""


def add_missing_bones(armature, spare):
    """Copy the bones `spare` has and `armature` lacks onto `armature`, at their rest pose,
    parented by name. Returns the names added. Edit mode has no data path."""
    have = {b.name for b in armature.data.bones}
    wanted = [b for b in spare.data.bones if b.name not in have]
    if not wanted:
        return []
    # Read before the mode switches: they rebuild the bones, and a held Bone can then read garbage
    # (a UnicodeDecodeError on its name).
    names = [b.name for b in wanted]
    view_layer = bpy.context.view_layer
    view_layer.objects.active = armature
    with bpy.context.temp_override(active_object=armature, object=armature):
        bpy.ops.object.mode_set(mode="EDIT")
        edit = armature.data.edit_bones
        into_arm = armature.matrix_world.inverted() @ spare.matrix_world
        for bone in wanted:                      # bones come parents first
            new = edit.new(bone.name)
            new.matrix = into_arm @ bone.matrix_local
            new.length = bone.length
            if bone.parent is not None and bone.parent.name in edit:
                new.parent = edit[bone.parent.name]
            new.use_deform = bone.use_deform
        bpy.ops.object.mode_set(mode="OBJECT")
    return names


def merge(ctx, kept, others):
    """Every (armature, mesh) of `others` onto `kept`'s armature, the meshes joined into
    `kept`'s. Returns (armature, mesh) named `<NPC>_LOD0` / `_LOD0_Skeleton`."""
    armature, mesh = kept
    for spare_armature, spare_mesh in others:
        if spare_armature is None:
            # A static mesh part (a monster's gun, a loose plate): no skeleton of its own, joined unweighted.
            ctx.report.note("npc: %s is a static mesh, joined without bone weights where the export placed it"
                            % spare_mesh.name)
            model_parts.join_onto(armature, mesh, None, spare_mesh)
            continue
        added = add_missing_bones(armature, spare_armature)
        if added:
            ctx.report.note("npc: %d bone(s) of %s copied onto %s: %s"
                            % (len(added), spare_armature.name, armature.name,
                               ", ".join(added)))
        model_parts.join_onto(armature, mesh, spare_armature, spare_mesh)
    # A Role base keeps the plain model's names (`R2T1<Char>Md<n>_LOD0`), which `identify` and the rig read; an NPC or a
    # monster is named after itself, a picked NPC look after the look ("Sura").
    from ..states import npc_look
    model = model_parts.model_of(ctx.model_path)
    name = model if model else (npc_look.name_for(ctx) or kinds.character_name(ctx.model_path))
    mesh.name = mesh.data.name = name + (model_parts.MESH_SUFFIX if model else MESH_SUFFIX)
    armature.name = armature.data.name = name + (model_parts.SKELETON_SUFFIX if model else SKELETON_SUFFIX)
    ctx.report.note("npc: %s assembled from %s" % (mesh.name, ", ".join(
        Path(p).name for p in getattr(ctx, "part_paths", [ctx.model_path] + list(ctx.npc_parts)))))
    return armature, mesh
