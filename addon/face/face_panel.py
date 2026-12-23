"""Setup Face Panel -- merge the authored face panel into a character and drive its face.

The panel is the user's own, built by hand in the shader .blend as `ArmatureForFacePanel`
inside the `FacePanel` collection. This does five things with it:

    1. merge a **copy** of the loose `ArmatureForFacePanel` into the armature the user
       selected -- the original stays for the next character; with
       none in the file, the `FacePanel` collection is appended first and kept as the original
    2. split the combined brow/eye keys, and the global pupil keys, into the per-side
       halves the panel drives (`face_split`) -- skipping any already split
    3. rebuild every shape-key driver from `face_panel_drivers`, pointed at the merged
       armature, each with one more input, `preset`: the value an expression preset holds
       on that key, from the armature's `ww_face_preset` group, added to the slider's
    4. grey every control bone with no working key
    5. report

The drivers are a table, not something appended. They live on the reference
character's mesh, not on the panel armature, so appending the armature brings none of them.
`face_panel_drivers.py` holds them, read off that mesh; which key reads which bone is the author's and is copied exactly.

Placed where the panel is, at its size: moved, turned or resized before the setup, it stays so. Joining
armatures bakes an object's location and rotation into its bones correctly, but not its size: each widget's
offset from its bone, each slider's travel limits and the travel the drivers read stay at the authored size while
the bones move apart. So the panel is joined unscaled, under one new bone, `FacePanelRoot`, at the panel's origin,
and its size is that bone's pose scale: everything under it scales together, and the drivers, reading each slider in
its own space, read the same values at any size. Scaling `FacePanelRoot` later resizes the panel the same way. It is
not moved to the selected character's head.

"Doesn't deform the face" is the placeholder rule `face_keys` uses: a key moving fewer than 10
vertices by more than 1e-6. The game's empty `S_` slots move exactly 2, which is nothing
anyone can see, so a strict "zero vertices" test would miss every one of them.

Every part of the character the armature deforms is driven, except the bangs, which are
left alone as on the reference.
"""

import re

import bpy

from ..rig import chain_rig, skeleton
from . import face_keys, face_panel_drivers, face_split
from ..importer import finish
from ..core import naming

PANEL = "ArmatureForFacePanel"
COLLECTION = "FacePanel"
HIDDEN = ("FacePanelShapes", "FacePanelText")
# A bone only the panel has, so a second setup can be refused rather than duplicated.
MARKER = "FacePanel"
ROOT = "FacePanelRoot"              # the bone the merged panel hangs from; its pose scale is the panel's size
ROOT_LENGTH = 0.1
SLOT = re.compile(r"^S_\d+$")

# Grey, as normal / selected / active.
GREY = ((0.30, 0.30, 0.30), (0.55, 0.55, 0.55), (0.80, 0.80, 0.80))
SUCCESS = "Face Panel was set up successfully"

PRESET_GROUP = "ww_face_preset"     # on the panel armature: {key: the value a preset holds on it}
PRESET_VARIABLE = "preset"


# --------------------------------------------------------------------------- the mesh

def meshes_for(armature):
    """The character meshes with shape keys the selected armature deforms, bangs excluded.
    Returns (meshes, note), the note saying when they came from the fallback below.

    If the selected armature deforms nothing -- the Rigify rig, say -- fall back to the
    one imported skeleton's meshes, which is where the face keys are.
    """
    def deformed_by(owner):
        found = []
        for obj in bpy.data.objects:
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            if naming.strip_suffix(obj.name).endswith(finish.BANGS_SUFFIX):
                continue
            if obj.parent is owner or any(m.type == "ARMATURE" and m.object is owner
                                         for m in obj.modifiers):
                found.append(obj)
        return found

    found = deformed_by(armature)
    if found:
        return found, ""
    imported = skeleton.candidates()
    if len(imported) == 1 and imported[0] is not armature:
        found = deformed_by(imported[0])
        if found:
            return found, "the face keys are on %s's meshes" % imported[0].name
    return [], ""


def coordinates(block):
    import numpy
    flat = numpy.empty(len(block.data) * 3, dtype=numpy.float32)
    block.data.foreach_get("co", flat)
    return flat.reshape(-1, 3)


def working(mesh):
    """Every key that visibly moves the face: 10 vertices or more, by over 1e-6."""
    import numpy
    keys = mesh.data.shape_keys
    basis = coordinates(keys.reference_key)
    good = set()
    for block in keys.key_blocks:
        if block == keys.reference_key:
            continue
        delta = coordinates(block) - basis
        moved = numpy.einsum("ij,ij->i", delta, delta) > face_keys.MOVED ** 2
        if int(moved.sum()) >= face_keys.PLACEHOLDER_LIMIT:
            good.add(block.name)
    return good


# ------------------------------------------------------------------------ the append

def existing():
    """The panel already in this file, not yet merged. Returns (collection, panel).

    Run Setup already brings one. It appends the whole `WW_Scene` from the shader .blend,
    and the `FacePanel` collection lives in that scene -- so every imported character
    arrives with a loose `ArmatureForFacePanel`. Appending a second copy would leave that
    one floating in the scene; using it leaves nothing behind.
    """
    for obj in bpy.data.objects:
        if (obj.type == "ARMATURE" and naming.strip_suffix(obj.name) == PANEL
                and MARKER in obj.data.bones and obj.users_collection):
            home = next((c for c in obj.users_collection
                         if naming.strip_suffix(c.name) == COLLECTION),
                        obj.users_collection[0])
            if home not in bpy.context.scene.collection.children_recursive:
                if home.name not in bpy.context.scene.collection.children:
                    continue
            return home, obj
    return None, None


def append(path):
    """The `FacePanel` collection from the shader .blend. Returns (collection, panel)."""
    with bpy.data.libraries.load(str(path), link=False) as (data_from, data_to):
        if COLLECTION not in data_from.collections:
            return None, None
        data_to.collections = [COLLECTION]
    collection = data_to.collections[0]
    bpy.context.scene.collection.children.link(collection)
    panel = next((o for o in collection.all_objects
                  if o.type == "ARMATURE" and naming.strip_suffix(o.name) == PANEL), None)
    return collection, panel


def discard(collection):
    """Undo an append that is not going ahead, so nothing is left behind."""
    for obj in list(collection.all_objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for child in list(collection.children_recursive):
        bpy.data.collections.remove(child)
    bpy.data.collections.remove(collection)


def layer_for(layer, target):
    if layer.collection is target:
        return layer
    for child in layer.children:
        found = layer_for(child, target)
        if found is not None:
            return found
    return None


def hide_shapes(collection):
    """The text and widget objects are custom shapes, not scenery: excluded everywhere,
    the way the shader .blend itself has them."""
    for child in collection.children:
        if naming.strip_suffix(child.name) not in HIDDEN:
            continue
        for view_layer in bpy.context.scene.view_layers:
            layer = layer_for(view_layer.layer_collection, child)
            if layer is not None:
                layer.exclude = True


def duplicate(panel, collection):
    """A copy of the panel (object and armature data) in `collection`, for the merge.
    Its custom shapes are the original's widgets, shared."""
    copy = panel.copy()
    copy.data = panel.data.copy()
    collection.objects.link(copy)
    return copy


def unscale(target, copy):
    """Take the copy's size out of it before the join, and hang its bones from `ROOT` at its origin. Returns the size,
    relative to `target`, for `ROOT`'s pose scale."""
    from mathutils import Matrix
    relative = target.matrix_world.inverted() @ copy.matrix_world
    location, rotation, scale = relative.decompose()
    copy.matrix_world = target.matrix_world @ Matrix.LocRotScale(location, rotation, None)
    with chain_rig.editable(copy):
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            bones = copy.data.edit_bones
            root = bones.new(ROOT)
            root.head, root.tail, root.roll = (0.0, 0.0, 0.0), (0.0, ROOT_LENGTH, 0.0), 0.0
            root.use_deform = False
            for bone in bones:
                if bone.parent is None and bone != root:
                    bone.use_connect = False
                    bone.parent = root
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
    copy.data.bones[ROOT].hide = True
    return scale


def join(target, panel):
    """Merge the panel into `target`. No data path exists for joining armatures."""
    with chain_rig.editable(target):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        panel.select_set(True)
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
        bpy.ops.object.join()


# ----------------------------------------------------------------------- the drivers

def preset_group(target):
    """The armature's preset values, one per table key, made at 0 where missing."""
    group = target.get(PRESET_GROUP)
    if group is None:
        target[PRESET_GROUP] = {}
        group = target[PRESET_GROUP]
    for key, _kind, _expression, _variables in face_panel_drivers.DRIVERS:
        if key not in group:
            group[key] = 0.0
    return group


def preset_input(driver, target, key):
    """Add the preset input to a panel driver that has none: the key becomes the slider's value plus the preset's."""
    if PRESET_VARIABLE in driver.variables:
        return False
    variable = driver.variables.new()
    variable.name = PRESET_VARIABLE
    variable.type = "SINGLE_PROP"
    slot = variable.targets[0]
    slot.id_type = "OBJECT"
    slot.id = target
    slot.data_path = '["%s"]["%s"]' % (PRESET_GROUP, key)
    driver.expression = "(%s) + %s" % (driver.expression, PRESET_VARIABLE)
    return True


def rows_for(target):
    """The table rows whose bones this panel has. A panel with fewer sliders leaves the keys it has no control for
    undriven."""
    bones = target.data.bones
    return [row for row in face_panel_drivers.DRIVERS
            if all(bone in bones for _name, bone, _channel, _space in row[3])]


def drive(target, mesh):
    """Rebuild every table driver whose key this mesh has. Returns (made, missing keys)."""
    keys = mesh.data.shape_keys
    made, missing = 0, []
    for key, kind, expression, variables in rows_for(target):
        block = keys.key_blocks.get(key)
        if block is None:
            missing.append(key)
            continue
        block.driver_remove("value")
        driver = block.driver_add("value").driver
        driver.type = kind
        driver.expression = expression
        for stale in list(driver.variables):
            driver.variables.remove(stale)
        for name, bone, channel, space in variables:
            variable = driver.variables.new()
            variable.name = name
            variable.type = "TRANSFORMS"
            slot = variable.targets[0]
            slot.id = target
            slot.bone_target = bone
            slot.transform_type = channel
            slot.transform_space = space
        preset_input(driver, target, key)
        made += 1
    return made, missing


def controls():
    """{bone: [keys it drives]}, from the table."""
    found = {}
    for key, _kind, _expression, variables in face_panel_drivers.DRIVERS:
        for _name, bone, _channel, _space in variables:
            found.setdefault(bone, []).append(key)
    return found


def grey(target, good):
    """Grey every control bone with no working key. Returns the bones greyed.

    `S_` bones go by name: the `S_20` bone is grey when the `S_20` key does
    nothing, or when the table gives that key to a control that is not an `S_` bone (the
    mouth control). Every other control goes by the keys the table says it drives, and is
    grey only when none of them works.
    """
    greyed = []
    driven = controls()
    elsewhere = {key for key, _kind, _expression, variables in face_panel_drivers.DRIVERS
                 if SLOT.match(key) and not any(SLOT.match(bone) for _name, bone, _c, _s in variables)}
    for pose in target.pose.bones:
        name = pose.name
        if SLOT.match(name):
            dead = name not in good or name in elsewhere
        elif name in driven:
            dead = not any(key in good for key in driven[name])
        else:
            continue
        if dead:
            pose.color.palette = "CUSTOM"
            pose.color.custom.normal, pose.color.custom.select, \
                pose.color.custom.active = GREY
            greyed.append(name)
    return greyed


# ---------------------------------------------------------------------------- run

def run(target, shader_path, report=None):
    """Setup Face Panel end to end. Returns (summary lines, problem)."""
    if target is None or target.type != "ARMATURE":
        return [], "select an armature first"
    if MARKER in target.data.bones:
        return [], "%s already has the face panel" % target.name

    meshes, note = meshes_for(skeleton.imported_of(target) or target)   # a rig's own character, not the only one
    if not meshes:
        return [], "no character mesh with shape keys uses %s" % target.name
    collection, panel = existing()
    appended = collection is None
    if appended:
        if shader_path is None or not shader_path.is_file():
            return [], ("no face panel in this file, and the shader .blend is not set to "
                        "append one from")
        collection, panel = append(shader_path)
        if collection is None:
            return [], "%s has no %s collection" % (shader_path.name, COLLECTION)
        if panel is None:
            discard(collection)
            return [], ("%s's %s collection has no %s"
                        % (shader_path.name, COLLECTION, PANEL))

    # A clash would be renamed `.001` by the join, and every driver reading that bone
    # would then read the character's own bone instead.
    clash = sorted((set(panel.data.bones.keys()) | {ROOT}) & set(target.data.bones.keys()))
    if clash:
        if appended:
            discard(collection)
        return [], ("%d panel bone name(s) already exist on %s: %s"
                    % (len(clash), target.name, ", ".join(clash[:6])))

    panel_bones = len(panel.data.bones)
    hide_shapes(collection)
    copy = duplicate(panel, collection)
    try:
        size = unscale(target, copy)
        join(target, copy)
        target.pose.bones[ROOT].scale = size
    except RuntimeError as error:
        if copy.name in bpy.data.objects:
            data = copy.data
            bpy.data.objects.remove(copy, do_unlink=True)
            if data.users == 0:
                bpy.data.armatures.remove(data)
        return [], "could not merge the panel into %s: %s" % (target.name, error)

    split = face_split.run(meshes, report=report)
    preset_group(target)
    lines, good = [], set()
    for mesh in meshes:
        made, missing = drive(target, mesh)
        good |= working(mesh)
        lines.append("%s: %d driver(s), %d key(s) this character does not have"
                     % (mesh.name, made, len(missing)))
    greyed = grey(target, good)

    lines.insert(0, "%d panel bones merged into %s, a copy of %s; the original stays for the "
                    "next character" % (panel_bones, target.name,
                                        "the panel appended from the shader .blend" if appended
                                        else panel.name))
    lines.append("%d key(s) split into left and right halves"
                 % sum(1 for r in split if r[2] == "split"))
    lines.append("%d control(s) greyed, with no working key: %s"
                 % (len(greyed), ", ".join(sorted(greyed)[:10])
                    + (" ..." if len(greyed) > 10 else "")))
    if note:
        lines.append(note)

    if report is not None:
        for line in lines:
            report.note("Face panel: " + line)
    return lines, ""
