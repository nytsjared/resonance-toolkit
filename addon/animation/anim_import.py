"""Animation > Import Animation: a game animation and its ribbon, baked into one action on the
default rig.

A game animation arrives in two parts: the body (`CommonAnim/.../AM_X`,
`CommonAnim/UiAnim/Ui_X`, or `Role/<ModelType>/BaseAnim/...`) and the ribbon -- hair, Piao,
skirts -- in the character's own `RibbonAnim*` folder, named `Rib_` plus the body's name
without `AM_` (`AM_Attack01` -> `Rib_Attack01`, `Ui_Nature_Loop` -> `Rib_Ui_Nature_loop`;
case is not consistent, so it is matched without it).

1. Both are imported with UEFormat's Import Animation, Import Curves off.
2. Each goes on an NLA strip of its own, blending **Combine**.
3. The stack is baked into one action over **their** frame range, not the scene's.
4. `Root` is cleared: no keys, and no location, rotation or scale.
5. The scene is set to play at the clip's own frame rate.

Only on the default rig, the imported armature with no generated rig: with a rig, the binding
constraints would override every key. When there is no ribbon animation, the body is imported
alone, with a warning.
"""

from pathlib import Path

import bpy
from bpy_extras import anim_utils

RIBBON_DIR = "ribbonanim"       # RibbonAnim, RibbonAnim3, Ribbonanim -- lower case, a prefix
RIBBON_PREFIX = "Rib_"
BODY_PREFIX = "AM_"
ROOT_BONE = "Root"
CHANNELS = (("location", 3), ("rotation_quaternion", 4), ("rotation_euler", 3), ("scale", 3))


def model_folder(armature):
    """`.../R2T1LupaMd10011` -- the model's own folder, above `Model`."""
    from ..states import state_switch
    model = state_switch.model_path_of(armature)
    return model.parent.parent if model is not None else None


def common_anim_folder(armature):
    """Where the file browser opens: the character's `CommonAnim` (beside its model folders),
    a monster's (inside its model folder), else the folder above the model's."""
    folder = model_folder(armature)
    if folder is None:
        return None
    for common in (folder.parent / "CommonAnim", folder / "CommonAnim"):
        if common.is_dir():
            return common
    return folder.parent


def ribbon_folders(armature):
    """The character's `RibbonAnim*` folders: its own model's first, then its other models'."""
    folder = model_folder(armature)
    if folder is None or not folder.parent.is_dir():
        return []
    models = [folder] + sorted(p for p in folder.parent.iterdir() if p.is_dir() and p != folder)
    return [d for model in models if model.is_dir() for d in sorted(model.iterdir())
            if d.is_dir() and d.name.lower().startswith(RIBBON_DIR)]


def _put_back_on_cancel(armature, scene):
    """What a cancelled import puts back: the armature's action, its pose and the scene's frame rate
    (`core/steps.py`)."""
    from ..core import steps
    data = armature.animation_data
    action = data.action if data is not None else None
    fps, base = scene.render.fps, scene.render.fps_base
    pose = {bone.name: (bone.location.copy(), bone.rotation_quaternion.copy(), bone.rotation_euler.copy(),
                        bone.scale.copy()) for bone in armature.pose.bones}

    def undo():
        if armature.animation_data is not None:
            if data is None:
                armature.animation_data_clear()
            else:
                armature.animation_data.action = action
        for name, (location, quaternion, euler, scale) in pose.items():
            bone = armature.pose.bones.get(name)
            if bone is not None:
                bone.location, bone.rotation_quaternion, bone.rotation_euler, bone.scale = (location, quaternion,
                                                                                             euler, scale)
        scene.render.fps, scene.render.fps_base = fps, base
    steps.on_cancel(undo)


def ribbon_for(anim_path, armature):
    """The ribbon `.ueanim` for a body animation, or None."""
    stem = Path(anim_path).stem
    if stem.lower().startswith(BODY_PREFIX.lower()):
        stem = stem[len(BODY_PREFIX):]
    wanted = (RIBBON_PREFIX + stem + ".ueanim").lower()
    for folder in ribbon_folders(armature):
        for candidate in folder.iterdir():
            if candidate.name.lower() == wanted:
                return candidate
    return None


def clip_rate(path):
    """The `.ueanim`'s own frames per second (its METADATA), read with UEFormat's parser; None when
    it cannot be read. UEFormat keys one Blender frame per sample and leaves the scene's rate."""
    from ..importer import ueformat
    if ueformat.package() is None:
        return None
    try:
        metadata = getattr(ueformat.parse(path), "metadata", None)
        keys = int(metadata.num_frames) if metadata is not None else 0
        written = float(metadata.frames_per_second) if metadata is not None else 0.0
    except Exception:       # noqa: BLE001 -- a file UEFormat reads differently: rate unknown
        return None
    if keys < 2 or written <= 0.0:
        return None
    # The file's rate is keys / length (396 keys over 13.167 s reads 30.076), but the samples
    # are (keys - 1) / length apart, which is the clip's real rate (30.000 there).
    rate = written * (keys - 1) / keys
    return float(round(rate)) if abs(rate - round(rate)) < 1e-3 else rate


def set_scene_rate(scene, rate):
    """Set the scene to play at the clip's rate (a 30 fps clip in a 24 fps scene, say).
    Returns True when it changed."""
    if not rate:
        return False
    fps = int(round(rate))
    base = fps / rate
    if scene.render.fps == fps and abs(scene.render.fps_base - base) < 1e-6:
        return False
    scene.render.fps, scene.render.fps_base = fps, base
    return True


def import_one(armature, path):
    """UEFormat's Import Animation onto `armature`, Import Curves off. Returns the action."""
    scene = bpy.context.scene
    settings = getattr(scene, "uf_settings", None)
    curves = settings.import_curves if settings is not None else None
    if settings is not None:
        settings.import_curves = False
    view_layer = bpy.context.view_layer
    view_layer.objects.active = armature
    try:
        bpy.ops.uf.import_ueanim("EXEC_DEFAULT", directory=str(Path(path).parent),
                                 files=[{"name": Path(path).name}])
    finally:
        if settings is not None:
            settings.import_curves = curves
    data = armature.animation_data
    return data.action if data is not None else None


def channels_of(action):
    """{(data path, index)} an action keys."""
    found = set()
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                found |= {(curve.data_path, curve.array_index) for curve in bag.fcurves}
    return found


def bake(armature, actions, name):
    """Stack `actions` in the NLA, each Combine, and bake them into one new action over
    their own frame range, leaving `Root` out and cleared. The source actions and their
    tracks are removed. Returns (the baked action, (start, end))."""
    data = armature.animation_data_create()
    data.action = None
    tracks = []
    for action in actions:
        track = data.nla_tracks.new()
        track.name = action.name
        strip = track.strips.new(action.name, int(action.frame_range[0]), action)
        strip.blend_type = "COMBINE"
        tracks.append(track)
    start = int(min(a.frame_range[0] for a in actions))
    end = int(max(a.frame_range[1] for a in actions))

    paths = set()
    for action in actions:
        paths |= channels_of(action)
    root_prefix = 'pose.bones["%s"]' % ROOT_BONE
    paths = sorted(p for p in paths if not p[0].startswith(root_prefix))

    samples = {path: [] for path in paths}
    frames = list(range(start, end + 1))
    scene = bpy.context.scene
    frame = scene.frame_current
    # Sampled in a scene that holds the armature alone: moving the full scene to a frame also
    # deforms every mesh and runs every modifier, which the channels do not need. The
    # evaluated armature gives the same values.
    sampling = bpy.data.scenes.new(BAKE_SCENE)
    try:
        sampling.collection.objects.link(armature)
        sampling.render.fps, sampling.render.fps_base = scene.render.fps, scene.render.fps_base
        # Each property resolved once per frame and all its keyed components read from it: one `path_resolve` per
        # channel per frame cost seconds on a long clip with a full skeleton.
        by_path = {}
        for data_path, index in paths:
            by_path.setdefault(data_path, []).append(index)
        by_path = [(data_path, [(index, samples[(data_path, index)]) for index in indices])
                   for data_path, indices in by_path.items()]
        for f in range(start, end + 1):
            sampling.frame_set(f)
            evaluated = armature.evaluated_get(sampling.view_layers[0].depsgraph)
            for data_path, columns in by_path:
                values = evaluated.path_resolve(data_path)
                values = values[:] if hasattr(values, "__len__") else (values,)
                for index, column in columns:
                    column.append(values[index])
    finally:
        bpy.data.scenes.remove(sampling)
    scene.frame_set(frame)

    for track in tracks:
        data.nla_tracks.remove(track)
    for action in actions:
        bpy.data.actions.remove(action)

    baked = bpy.data.actions.new(name)
    slot = baked.slots.new(id_type="OBJECT", name=armature.name)
    bag = anim_utils.action_ensure_channelbag_for_slot(baked, slot)
    for (data_path, index), values in samples.items():
        curve = bag.fcurves.new(data_path, index=index)
        curve.keyframe_points.add(len(frames))
        coords = [c for pair in zip(frames, values) for c in pair]
        curve.keyframe_points.foreach_set("co", coords)
        curve.keyframe_points.foreach_set("interpolation",
                                          [bpy.types.Keyframe.bl_rna.properties["interpolation"]
                                           .enum_items["LINEAR"].value] * len(frames))
        curve.update()
    data.action = baked
    data.action_slot = slot
    clear_root(armature)
    return baked, (start, end)


def clear_root(armature):
    """Leave `Root` with no location, rotation or scale."""
    bone = armature.pose.bones.get(ROOT_BONE)
    if bone is not None:
        bone.matrix_basis.identity()
        bone.location = (0.0, 0.0, 0.0)
        bone.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        bone.rotation_euler = (0.0, 0.0, 0.0)
        bone.scale = (1.0, 1.0, 1.0)
    return bone


BAKE_SCENE = "WW_Bake"          # the scene a bake samples the armature in, removed afterwards
ANIM_PATH = "ww_anim_path"      # on the baked action: the .ueanim it came from
FRAMES = "ww_anim_frames"       # and its (start, end)


def run(armature, anim_path, shader_blend=None, effects=False, on_step=None):
    """`run_steps` run at once; `on_step(label, fraction)`: a progress line."""
    from ..core import steps
    from .notifies import _OnStep
    return steps.run_through(run_steps(armature, anim_path, shader_blend, effects),
                             _OnStep(on_step) if on_step is not None else None)


def run_steps(armature, anim_path, shader_blend=None, effects=False):
    """Import `anim_path` and its ribbon onto `armature` and bake them, then place the
    animation's notify effects when `effects` (off by default), and set the scene to the
    clip's frame rate. Returns (action, (start, end), ribbon path or None, warnings).
    `shader_blend`: where the compendium is, when not the stored one. A job (`core/steps.py`): yields a progress
    line before each part.
    """
    _put_back_on_cancel(armature, bpy.context.scene)
    warnings = []
    ribbon = ribbon_for(anim_path, armature)
    if ribbon is None:
        warnings.append("no ribbon animation for %s in %s -- imported the animation alone"
                        % (Path(anim_path).name,
                           ", ".join(f.name for f in ribbon_folders(armature)) or
                           "no RibbonAnim folder"))
    actions = []
    yield "reading the clip", 0.0
    for path in [Path(anim_path)] + ([ribbon] if ribbon is not None else []):
        action = import_one(armature, path)
        if action is None or action in actions:
            warnings.append("UEFormat imported nothing from %s" % path.name)
            continue
        actions.append(action)
    if not actions:
        return None, None, ribbon, warnings
    from ..core import timing
    timing.mark("UEFormat")
    yield "baking", 0.4
    baked, frames = bake(armature, actions, Path(anim_path).stem)
    timing.mark("bake")
    rate = clip_rate(anim_path)
    if rate is None:
        warnings.append("the frame rate of %s could not be read; the scene keeps %s fps"
                        % (Path(anim_path).name, bpy.context.scene.render.fps))
    elif set_scene_rate(bpy.context.scene, rate):
        warnings.append("the scene now plays at %s fps, %s's rate" % (round(rate, 3),
                                                                     Path(anim_path).name))
    # Import Effects can place them later from what the action remembers.
    baked[ANIM_PATH] = str(anim_path)
    baked[FRAMES] = list(frames)
    from . import notifies
    yield "placing the effects" if effects else "the props' clips", 0.7
    if effects:
        yield from notifies.run_steps(armature, anim_path, frames, shader_blend=shader_blend)
    else:
        notifies.follow_only(armature, anim_path, frames)       # the props' own clips: motion, no effects
    timing.mark("prop clips" if not effects else "effects")
    return baked, frames, ribbon, warnings
