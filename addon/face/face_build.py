"""Build the face panel and drive the shape keys from it.

The panel sits on the face, parented to whatever rig bone `Bip001Head` is bound to, with
every control placed where it acts (`face_layout`). A control is one bone: a small widget
whose travel a `Limit Location` constraint bounds, driving its key or keys through
`face_driver`.

Everything scales from the head, measured off the mesh rather than set by hand: `H` is the
bounding-box height of the vertices weighted to `Bip001Head`, travel `T = 0.08 H`, and
the panel is placed and sized off the same box, so it stays right across body types and
chibi proportions.

The panel is small uniform widgets on the face, with no drawn track frames, and labels
only where position cannot say what a control is. With over a hundred controls, a frame
and a label on every slider would bury the face in lines and text.

Build Face is idempotent. Every bone it makes carries `ww_face`, and a driver is this
addon's when one of its variables points at a bone in one of the panel's named
collections -- where it points, not a list of bone names, the same rule `modes.py` uses.

Ownership goes by exact collection name, not a `Face *` prefix. Rigify makes its own
`Face (Primary)` and `Face (Secondary)`, which match the prefix. On these characters both
are empty, because the metarig's face bones are stripped, but they exist, and on a
character that did have a Rigify face rig the prefix rule would hand it to this addon and
a rebuild would clear its drivers.
"""

import bpy
from mathutils import Matrix, Vector

from ..rig import chain_rig, rig_bind
from . import face_controls, face_driver, face_keys, face_labels, face_layout, face_names, face_widgets
from ..core import naming

HEAD_BONE = "Bip001Head"
TAG = "ww_face"
COLLECTION_PREFIX = "Face "
LABEL_SUFFIX = "_Label"
ROOT = "Face_Panel"

# Measured off the head rather than chosen.
TRAVEL_OF_HEAD = 0.08
# Where the panel plane sits: in front of the face by this much of `H`, and at this
# height up the head's own box, which is about eye level on every body type.
PANEL_FORWARD = 0.18
PANEL_EYE_LEVEL = 0.62
PANEL_HALF_WIDTH = 0.85
PANEL_TOP = 0.55
PANEL_BOTTOM = -1.45

SECTION_ORDER = ("Brows", "Eyes", "Pupils", "Mouth", "Vowels", "Position", "Contour",
                 face_keys.SPECIAL, face_keys.UNASSIGNED)
BOARD_SECTION = "Panel"
TWEAKS_SECTION = "Tweaks"

# Exact names, not a `Face *` prefix -- see the module docstring.
OWNED_COLLECTIONS = frozenset(
    [COLLECTION_PREFIX + name for name in SECTION_ORDER]
    + [COLLECTION_PREFIX + BOARD_SECTION, COLLECTION_PREFIX + TWEAKS_SECTION])

# Sections whose controls sit where they act need no label; the rest are rows
# and would be unreadable without one.
LABELLED = ("Vowels", "Position", face_keys.SPECIAL, face_keys.UNASSIGNED)


# ----------------------------------------------------------------------------- the size

def head_box(armature, mesh, into=None):
    """The bounding box of the vertices actually weighted to the head, in world space, or in the space the matrix
    `into` maps world space to."""
    group = mesh.vertex_groups.get(HEAD_BONE)
    if group is None:
        return None
    index = group.index
    to_space = mesh.matrix_world if into is None else into @ mesh.matrix_world
    low = high = None
    for vertex in mesh.data.vertices:
        if not any(g.group == index and g.weight > 0.0 for g in vertex.groups):
            continue
        point = to_space @ vertex.co
        low = point.copy() if low is None else Vector(map(min, low, point))
        high = point.copy() if high is None else Vector(map(max, high, point))
    return None if low is None else (low, high)


def head_height(armature, mesh):
    box = head_box(armature, mesh)
    return None if box is None else (box[1].z - box[0].z)


def panel_origin(box, height):
    """Eye level, in front of the face, on the character's centre line."""
    low, _high = box
    return Vector((0.0,
                   low.y - PANEL_FORWARD * height,
                   low.z + PANEL_EYE_LEVEL * height))


def head_control(armature, rig):
    """The rig bone `Bip001Head` is bound to. Looked up, never hardcoded."""
    from ..rig import skeleton
    mapped, _missing = rig_bind.pairs(armature, rig, skeleton.detect(armature))
    for game, target in mapped:
        if naming.strip_suffix(game) == HEAD_BONE:
            return target
    return None


# ---------------------------------------------------------------------------- the bones

def make_bone(edits, name, where, length, matrix):
    bone = edits.new(name)
    bone.head = (0.0, 0.0, 0.0)
    bone.tail = (0.0, 0.0, 1.0)
    bone.matrix = matrix @ Matrix.Translation(where)
    bone.length = max(length, 1e-4)
    bone.use_deform = False
    bone.use_connect = False
    return bone


def panel_matrix():
    """Pointing world +Z, rolled so local X is world +X.

    Local Y is then up the panel and local X toward the character's left, which is what
    every driver channel and every mirrored placement assumes.
    """
    return Matrix(((1.0, 0.0, 0.0, 0.0),
                   (0.0, 0.0, -1.0, 0.0),
                   (0.0, 1.0, 0.0, 0.0),
                   (0.0, 0.0, 0.0, 1.0)))


def ours(rig):
    return [b.name for b in rig.data.bones if b.get(TAG)]


def collections(rig):
    """This addon's face collections, by exact name -- see `OWNED_COLLECTIONS`."""
    return [c for c in rig.data.collections_all if c.name in OWNED_COLLECTIONS]


def face_bone_names(rig):
    names = set()
    for collection in collections(rig):
        names.update(b.name for b in collection.bones)
    return names


def driver_of(keys, name):
    data = keys.animation_data
    if data is None:
        return None
    for fcurve in data.drivers:
        if fcurve.data_path == 'key_blocks["%s"].value' % name:
            return fcurve.driver
    return None


def clear(rig, armature, report=None, bones=True):
    """Remove this addon's drivers and bones, leaving anything user-made. `bones` False: the drivers only (the rig
    itself is about to go)."""
    owned = face_bone_names(rig) | set(ours(rig))
    removed = 0
    for mesh in armature.children:
        if mesh.type != "MESH" or mesh.data.shape_keys is None:
            continue
        keys = mesh.data.shape_keys
        for block in keys.key_blocks:
            driver = driver_of(keys, block.name)
            if driver is None:
                continue
            if any(v.targets and v.targets[0].bone_target in owned
                   for v in driver.variables):
                block.driver_remove(face_driver.DATA_PATH)
                removed += 1

    made = ours(rig) if bones else []
    if made:
        try:
            with chain_rig.editable(rig):
                bpy.ops.object.mode_set(mode="EDIT")
                for name in made:
                    bone = rig.data.edit_bones.get(name)
                    if bone is not None:
                        rig.data.edit_bones.remove(bone)
                bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError as error:
            if report is not None:
                report.warn("rig", "could not clear the old face bones: %s" % error)

    if report is not None and (removed or made):
        report.note("cleared %d face driver(s) and %d face bone(s) before rebuilding"
                    % (removed, len(made)))
    return removed, len(made)


def character_of(rig):
    name = naming.strip_suffix(rig.name)
    return name[:-len("_Rig")] if name.endswith("_Rig") else name


# ---------------------------------------------------------------------------------- run

def build(armature, rig, report=None):
    """Build the panel and its drivers end to end. Returns (controls built, problem)."""
    meshes = [c for c in armature.children
              if c.type == "MESH" and c.data.shape_keys is not None]
    if not meshes:
        return 0, "%s has no mesh with shape keys" % armature.name

    # The import makes one object per material, so the face keys sit on the face part:
    # the plan reads the part with the most keys; every part is still driven.
    main = max(meshes, key=lambda c: len(c.data.shape_keys.key_blocks))
    box = head_box(armature, main, rig.matrix_world.inverted())    # the rig's own space, where its bones are made
    if box is None:
        return 0, ("no vertices are weighted to %s, so the panel has no size to work from"
                   % HEAD_BONE)
    height = box[1].z - box[0].z
    if height <= 0.0:
        return 0, "the head's own vertices have no height, so the panel has no size"
    travel = height * TRAVEL_OF_HEAD

    parent = head_control(armature, rig)
    if parent is None:
        return 0, ("%s is not bound to any rig bone, so there is nothing to hang the "
                   "panel off" % HEAD_BONE)

    plan = face_controls.plan(main)
    controls = plan["controls"]
    if not controls:
        return 0, "no face keys on %s matched the face key table" % main.name

    clear(rig, armature, report)

    spots = face_layout.place(controls)
    origin = panel_origin(box, height)
    head = rig.data.bones.get(parent)
    if head is not None:
        origin.x = head.head_local.x            # the head bone's centre line, wherever the rig's origin is
    matrix = Matrix.Translation(origin) @ panel_matrix()

    made, labels = [], {}
    try:
        with chain_rig.editable(rig):
            bpy.ops.object.mode_set(mode="EDIT")
            edits = rig.data.edit_bones

            root = make_bone(edits, ROOT, Vector((0.0, 0.0, 0.0)), travel, matrix)
            root.parent = edits.get(parent)
            made.append(root.name)

            for control in controls:
                spot = spots.get(control.name)
                if spot is None:
                    continue
                where = Vector((spot.x * height, 0.0, spot.y * height))
                bone = make_bone(edits, control.name, where, travel * 0.5, matrix)
                bone.parent = root
                made.append(bone.name)

                if control.section in LABELLED:
                    name = control.name + LABEL_SUFFIX
                    label = make_bone(edits, name,
                                      where + Vector((0.0, 0.0, travel * 0.8)),
                                      travel * 0.4, matrix)
                    label.parent = root
                    made.append(name)
                    labels[name] = face_names.label_for(
                        face_layout.side_of(control.name)[0])
            bpy.ops.object.mode_set(mode="OBJECT")
    except RuntimeError as error:
        return 0, "could not edit %s: %s" % (rig.name, error)

    for name in made:
        bone = rig.data.bones.get(name)
        if bone is not None:
            bone[TAG] = True

    assign(rig, controls, made)
    limits(rig, controls, travel)
    lock(rig, controls)
    decorate(rig, controls, travel, height)
    count = drive(rig, meshes, controls, travel, report)
    face_labels.apply(rig, character_of(rig), labels,
                      travel * face_labels.TEXT_SIZE, report)

    if report is not None:
        report.note("panel built from H = %.4f m, travel %.4f m, %d control(s) on "
                    "the face, hanging off %s" % (height, travel, len(controls), parent))
        report.note("%d driver(s) across %d mesh(es)" % (count, len(meshes)))
        undriven = plan["combined"]
        if undriven:
            report.note("%d combined key(s) left undriven because their "
                        "halves are driven instead: %s"
                        % (len(undriven), ", ".join(undriven[:6])))
    return len(controls), ""


def assign(rig, controls, made):
    """One bone collection per section, plus the panel root."""
    wanted = {ROOT: COLLECTION_PREFIX + BOARD_SECTION}
    for control in controls:
        target = COLLECTION_PREFIX + control.section
        wanted[control.name] = target
        wanted[control.name + LABEL_SUFFIX] = target

    for name in made:
        bone = rig.data.bones.get(name)
        target = wanted.get(name)
        if bone is None or target is None:
            continue
        collection = rig.data.collections_all.get(target)
        if collection is None:
            collection = rig.data.collections.new(target)
        collection.assign(bone)
        collection.is_visible = True
        if name.endswith(LABEL_SUFFIX) or name == ROOT:
            bone.hide_select = True


def limits(rig, controls, travel):
    """The track limit, two-sided for anything that is not one-sided."""
    for control in controls:
        pose = rig.pose.bones.get(control.name)
        if pose is None:
            continue
        two_sided = control.kind != face_controls.ONE_SIDED
        face_driver.track(pose, travel, two_sided)
        if control.kind == face_controls.PAD:
            limit = pose.constraints[face_driver.LIMIT_NAME]
            limit.use_min_x = limit.use_max_x = True
            limit.min_x, limit.max_x = -travel, travel


def lock(rig, controls):
    """Locked on every axis the control does not use."""
    for control in controls:
        pose = rig.pose.bones.get(control.name)
        if pose is None:
            continue
        pose.lock_location[1] = True
        pose.lock_location[0] = control.kind != face_controls.PAD
        pose.lock_rotation = (True, True, True)
        pose.lock_rotation_w = True
        pose.lock_scale = (True, True, True)


def decorate(rig, controls, travel, height):
    """The custom shapes: a triangle, diamond or square per control by its kind, and one
    outline behind the whole panel on the root."""
    character = character_of(rig)
    target = face_labels.collection(character)
    shapes = face_widgets.build(target, travel, height, character)
    for control in controls:
        pose = rig.pose.bones.get(control.name)
        if pose is not None:
            face_widgets.apply(pose, shapes[face_layout.widget_for(control)])

    root = rig.pose.bones.get(ROOT)
    if root is not None:
        face_widgets.apply(root, face_widgets.panel(
            target, PANEL_HALF_WIDTH * height,
            (PANEL_TOP - PANEL_BOTTOM) * height * 0.5, character))
        root.custom_shape_translation = (
            0.0, (PANEL_TOP + PANEL_BOTTOM) * height * 0.5, 0.0)


def drive(rig, meshes, controls, travel, report=None):
    """A driver per key on every mesh that carries it."""
    both = face_controls.PUPIL_BOTH in {c.name for c in controls}
    count, awkward = 0, []
    for mesh in meshes:
        blocks = mesh.data.shape_keys.key_blocks
        for control in controls:
            for key, sign, channel in control.drives:
                block = blocks.get(key)
                if block is None:
                    continue
                # The both-eyes pad adds into each per-eye driver, so either pad
                # works and the two combine. It never drives the global keys.
                extra = ([face_controls.PUPIL_BOTH]
                         if both and control.name.startswith("Pupil_")
                         and control.kind == face_controls.PAD
                         and control.name != face_controls.PUPIL_BOTH else ())
                driver = face_driver.add(block, rig, control.name, travel,
                                         sign, channel, extra)
                if not face_driver.simple(driver):
                    awkward.append("%s on %s" % (key, mesh.name))
                count += 1

    if awkward and report is not None:
        report.warn("rig", "%d driver(s) are not simple expressions and will go "
                           "dead without Auto Run Python Scripts: %s"
                    % (len(awkward), ", ".join(awkward[:4])))
    return count
