"""Import Face Curves, replacing UEFormat's for shape keys.

UEFormat's curve import corrupts the face. Its `create_anim` matches each curve to
a shape key with `utils.best()`: an exact match first, then **the first key whose name is
a substring of the curve name**. The game's body animations carry AnimBP control curves
that are not shape keys at all, and the single-letter vowel keys are substrings of almost
everything.

On Xuanling and her own `Stand1_Action01.ueanim`, UEFormat's own `best()` over her real
key blocks matches 85 curves, 61 of which are keys, and these 24 which are not but would
be written anyway:

    Foot_IK_l, Foot_IK_r    -> I      peak 1.00
    IK_LeftFootX/Y/Z        -> E      peak up to 27.89
    IK_RightFootX/Y/Z       -> I      peak up to 18.61
    LandingTimeL/R          -> A      peak up to 25.83
    UI_Eyes_Control         -> E      peak 1.00
    Mor_L_F_U               -> L_F    peak 22.42   (not even the matching corrective)
    morpher_ping/_F/_B      -> R_P/R_F/R_B
    ... 13 more of the same shape

Clamped to each key's range that is vowels `A`, `E` and `I` held at full across the whole
clip, on every body animation imported with curves on. It also reaches only the **first**
mesh child, and the import makes one object per material, so every other part with face
keys (the bangs, for one) gets nothing.

So this reads the curves itself and matches exact names only. Everything else is
skipped and named in the report.

It reuses UEFormat's deserializer, through `importer.ueformat`, rather than a parser of its
own. `parse_header` and `parse_body` in its `import_context` are the whole entry point and
neither touches the scene, so there is no operator, no active object and no mesh side effect
to work around. The extension's module name carries the repository it was installed into
(`bl_ext.user_default.io_scene_ueformat`, for one), so `importer.ueformat` finds it by trying,
not by naming.
"""

from pathlib import Path


from ..rig import skeleton

SUFFIX = ".ueanim"
DATA_PATH = "value"
IMPORTED = "ww_face_clip"       # on a mesh's shape-key action: the clip this module read it from

def read(path):
    """The `.ueanim`'s curves, through UEFormat's own deserializer."""
    from ..importer import ueformat
    if ueformat.package() is None:
        return None, "UEFormat is not installed, so the .ueanim cannot be read"
    try:
        return ueformat.parse(path), ""
    except (OSError, ValueError) as error:
        return None, "%s could not be read: %s" % (Path(path).name, error)


def meshes(armature):
    """Every mesh child carrying shape keys, not just the first."""
    return [child for child in armature.children
            if child.type == "MESH" and child.data.shape_keys is not None]


def matched(dto, blocks):
    """Exact name match only. Returns (curves that are keys, the rest)."""
    names = {block.name for block in blocks}
    hits = [curve for curve in dto.curves if curve.name in names]
    misses = [curve.name for curve in dto.curves if curve.name not in names]
    return hits, misses


def write(mesh, dto, name):
    """One action on this mesh's shape-key datablock, holding only the matched curves.

    The keys go in before the action is named. Letting `keyframe_insert` create the
    action means Blender makes whatever slot its own version wants, and that differs
    between Blender versions.
    """
    keys = mesh.data.shape_keys
    # Only the action goes: the face panel's and Build Face's drivers live on the same animation data.
    if keys.animation_data is not None:
        keys.animation_data.action = None

    hits, misses = matched(dto, keys.key_blocks)
    for curve in hits:
        block = keys.key_blocks[curve.name]
        for key in curve.keys:
            block.value = key.value
            block.keyframe_insert(data_path=DATA_PATH, frame=key.frame)

    action = keys.animation_data.action if keys.animation_data else None
    if action is not None:
        action.name = name
        action.use_fake_user = True
        action[IMPORTED] = str(name)
    return action, hits, misses


def run(armature, path, report=None):
    """Import the curves onto every mesh child with shape keys.

    Returns (actions written, number of curves matched, curve names skipped, problem text);
    the problem text is empty unless nothing could be imported.
    """
    dto, problem = read(path)
    if dto is None:
        return [], 0, [], problem

    targets = meshes(armature)
    if not targets:
        return [], 0, [], "%s has no mesh child with shape keys" % armature.name

    name = Path(path).stem
    # The import makes one object per material, each keeping only the keys that move it:
    # a curve is matched when some part has its key, skipped only when none does.
    actions, matched_names = [], set()
    for _index, mesh in enumerate(targets):
        action, found, _skipped = write(mesh, dto, "%s_%s" % (name, mesh.name))
        if action is not None:
            actions.append(action)
        matched_names.update(curve.name for curve in found)
    hits = len(matched_names)
    misses = [curve.name for curve in dto.curves if curve.name not in matched_names]

    if report is not None:
        report.note("%s -- %d of %d curve(s) matched a shape key exactly, on %d "
                    "mesh(es): %s"
                    % (name, hits, len(dto.curves), len(targets),
                       ", ".join(a.name for a in actions)))
        if misses:
            report.warn("rig", "%d curve(s) in %s match no shape key and were "
                               "skipped -- UEFormat would have written them onto the "
                               "nearest name it could find: %s"
                        % (len(misses), name, ", ".join(sorted(misses)[:8])))
    return actions, hits, misses, ""


def imported_actions(armature):
    """[(mesh, its shape-key action)] of the face animation on the character. An action made by an earlier version has
    no tag and is known by its name, `<clip>_<mesh>`; the user's own actions are not listed."""
    found = []
    for mesh in meshes(armature) if armature is not None else ():
        data = mesh.data.shape_keys.animation_data
        action = data.action if data is not None else None
        if action is not None and (action.get(IMPORTED) or (action.use_fake_user and ("_" + mesh.name) in action.name)):
            found.append((mesh, action))
    return found


def clear(armature):
    """Take the face animation off: its actions, and the keys they moved back to 0. Drivers stay. Returns how many
    meshes had one."""
    import bpy
    from bpy_extras import anim_utils
    found = imported_actions(armature)
    for mesh, action in found:
        keys = mesh.data.shape_keys
        slot = keys.animation_data.action_slot
        bag = anim_utils.action_get_channelbag_for_slot(action, slot) if slot is not None else None
        paths = {curve.data_path for curve in (bag.fcurves if bag is not None else ())}
        keys.animation_data.action = None
        for block in keys.key_blocks:
            if block.path_from_id(DATA_PATH) in paths:
                block.value = 0.0
        keys.update_tag()
        if action.users <= (1 if action.use_fake_user else 0):
            bpy.data.actions.remove(action)
    return len(found)


def armature_for():
    """The one armature a tool may act on (the selected character's when there are several), or None."""
    found = skeleton.chosen()
    return found[0] if len(found) == 1 else None
