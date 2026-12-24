"""Baked anchor paths for `GN_ParticleSpawn`: where a spawner's emitter is at every frame.

One bake function, `bake`, with three callers:

* the setup-time bake, `particle_spawn.bake`: a notify's attach target (bone or socket), offset and
  window in scene frames, `<spawner>_AnchorPath` out, bound to the spawner's modifier with
  `Spawn Time` = the scene time of the notify start.
* `bake_for_notify`: the same from one `notifies.json` notify and the clip's first scene frame (the
  tests use it).
* `WW_OT_bake_anchor_path` -- the manual button, RK WuWa tab > Particle Spawner: the active object
  is the spawner, the source is an object / empty or an armature + bone.

The path, in the form the node group reads: a mesh object `<spawner>_AnchorPath` of vertices only, identity transform,
`hide_render` on, in the collection `WW_AnchorPaths`. Vertex i = sample i at scene time
(frame0 + i) / fps; `position` is the anchor in world space, metres, Blender axes; `ww_anchor_time`
POINT FLOAT; `ww_anchor_rot` POINT QUATERNION (world rotation, w x y z); `ww_anchor_*` custom
properties are bookkeeping. A re-bake rewrites the same object and the same mesh datablock, so
every binding survives.

The offset is UE cm in the source frame and is converted by `ue_space.ue_local` (X, -Y, Z,
cm to m), against `ue_space.ue_bone_frame` for a bone: the same convention the socket
offsets of placed effects use. Nothing is changed unless the whole request is valid.
"""

import math
import time
from types import SimpleNamespace

import bpy
import numpy as np
from bpy.props import BoolProperty, FloatVectorProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Matrix

from ..core import modifiers, naming, package

GROUP = "GN_ParticleSpawn"
INPUT_PATH, INPUT_TIME = "Anchor Path", "Spawn Time"
COLLECTION = "WW_AnchorPaths"
PATH_SUFFIX = "_AnchorPath"
ATTR_TIME, ATTR_ROT = "ww_anchor_time", "ww_anchor_rot"
VERSION = 1
MIN_FPS = 24.0                  # the group samples at the scene fps, which it expects to be >= 24
EPSILON = 1e-6
NO_BONE = (None, "", "None")
SLICE = 1.0                     # seconds of frames evaluated between two progress lines


class AnchorError(Exception):
    """A refused request: nothing was changed."""


# ---------------------------------------------------------------------------- reading the request

def fps_of(scene):
    return scene.render.fps / scene.render.fps_base


def spawner_modifier(obj):
    """The object's `GN_ParticleSpawn` Nodes modifier, or None."""
    for modifier in getattr(obj, "modifiers", ()):
        group = getattr(modifier, "node_group", None)
        if modifier.type == "NODES" and group is not None \
                and naming.strip_suffix(group.name) == GROUP:
            return modifier
    return None


def sample_count(first, last):
    """Samples at frames first, first + 1, ... up to the first one on or after `last`, less than one frame past it (a
    window never ends short); 0 for an empty range. Whole-number `first` and `last` give exactly the frames
    first..last, last - first + 1 samples."""
    if last < first - EPSILON:
        return 0
    return int(math.ceil(last - first - EPSILON)) + 1


def check(scene, spawner, source, bone, first, last, set_spawn_time):
    """Validate the request. Returns (modifier, bone name or None, [warnings]); raises
    `AnchorError` for what is refused (no modifier, empty range, missing bone, ...)."""
    if spawner is None:
        raise AnchorError("no spawner object: select the object that carries %s" % GROUP)
    modifier = spawner_modifier(spawner)
    if modifier is None:
        raise AnchorError("%s has no %s modifier" % (spawner.name, GROUP))
    identifiers = modifiers.input_identifiers(modifier.node_group)
    for name in (INPUT_PATH,) + ((INPUT_TIME,) if set_spawn_time else ()):
        if name not in identifiers:
            raise AnchorError("the group %s has no '%s' input" % (modifier.node_group.name, name))
    if source is None:
        raise AnchorError("no source: choose an object / empty, or an armature and a bone")
    if source is spawner:
        raise AnchorError("the source is the spawner itself")
    bone_name = None if bone in NO_BONE else bone
    if bone_name is not None:
        from . import ue_space
        found = ue_space.find_bone(source, bone_name) if source.type == "ARMATURE" else None
        if found is None:
            raise AnchorError("%s has no bone '%s'" % (source.name, bone_name))
        bone_name = found.name
    if sample_count(first, last) < 1:
        raise AnchorError("empty frame range: %s to %s" % (_number(first), _number(last)))
    if fps_of(scene) <= 0:
        raise AnchorError("the scene frame rate is not positive")

    warnings = []
    if fps_of(scene) < MIN_FPS:
        warnings.append("scene fps %.3g is below %d (the spawner group expects >= 24)"
                        % (fps_of(scene), MIN_FPS))
    if spawner.parent is not None:
        warnings.append("%s has a parent (%s); the group needs the identity world transform and "
                        "no parent" % (spawner.name, spawner.parent.name))
    identity = Matrix.Identity(4)
    if max(abs(a - b) for row_a, row_b in zip(spawner.matrix_world, identity)
           for a, b in zip(row_a, row_b)) > 1e-5:
        warnings.append("%s's world transform is not the identity; the effect will be moved "
                        "with it" % spawner.name)
    if len(spawner.modifiers) != 1 or spawner.modifiers[-1].name != modifier.name:
        warnings.append("%s should carry %s as its only and last modifier"
                        % (spawner.name, GROUP))
    if bone_name is not None and source.data.pose_position == "REST":
        warnings.append("%s shows its rest pose (pose_position REST): the path will be static"
                        % source.name)
    return modifier, bone_name, warnings


def _number(value):
    return ("%d" % value) if float(value).is_integer() else ("%.3f" % value)


# ---------------------------------------------------------------------------------- sampling

def reads_a_mesh(source):
    """True when the source's place can depend on a mesh's shape: a constraint on a mesh, or a parent's vertices."""
    if source.parent is not None and source.parent.type == "MESH" and source.parent_type.startswith("VERTEX"):
        return True
    held = list(source.constraints)
    if source.type == "ARMATURE":
        held += [c for bone in source.pose.bones for c in bone.constraints]
    return any(getattr(getattr(c, "target", None), "type", "") == "MESH" for c in held)


class Poses:
    """Where a source and its bones are at scene frames, each frame evaluated once and shared by every path read from
    it: the spawners of one clip cover the same frames many times over.

    `meshes_off`: the meshes' modifiers are off while frames are evaluated. Only transforms are read here, and a
    character's evaluated meshes cost far more than its skeleton. Ignored when the source reads a mesh."""

    def __init__(self, scene, source, meshes_off=False):
        self.scene, self.source = scene, source
        self.meshes_off = meshes_off and not reads_a_mesh(source)
        self._worlds, self._bones = {}, {}

    @staticmethod
    def key(frame):
        return round(float(frame), 4)

    def world(self, frame):
        return self._worlds[self.key(frame)]

    def bone(self, frame, name):
        return self._bones[self.key(frame), name]

    def read_steps(self, wanted):
        """A job: evaluates the (frame, bone name or None) pairs not known yet. Yields (frames done, frames) about
        every `SLICE` seconds, with the scene's frame and the modifiers put back each time."""
        todo = {}
        for frame, bone in wanted:
            key = self.key(frame)
            if key not in self._worlds or (bone is not None and (key, bone) not in self._bones):
                todo.setdefault(key, (frame, set()))[1].add(bone)
        order, done = sorted(todo), 0
        while done < len(order):
            done = self._read([todo[key] for key in order], done)
            yield done, len(order)

    def read(self, wanted):
        for _done in self.read_steps(wanted):
            pass

    def _read(self, todo, done):
        scene, source = self.scene, self.source
        kept = (scene.frame_current, scene.frame_subframe)
        off = [m for obj in scene.objects if obj.type == "MESH" for m in obj.modifiers if m.show_viewport] \
            if self.meshes_off else []
        end = time.monotonic() + SLICE
        try:
            for modifier in off:
                modifier.show_viewport = False
            while done < len(todo):
                frame, names = todo[done]
                whole = math.floor(frame + EPSILON)
                scene.frame_set(whole, subframe=max(frame - whole, 0.0))
                evaluated = source.evaluated_get(bpy.context.evaluated_depsgraph_get())
                key = self.key(frame)
                self._worlds[key] = evaluated.matrix_world.copy()
                for name in names - {None}:
                    self._bones[key, name] = evaluated.pose.bones[name].matrix.copy()
                done += 1
                if time.monotonic() > end:
                    break
        finally:
            for modifier in off:
                modifier.show_viewport = True
            scene.frame_set(kept[0], subframe=kept[1])
        return done


def sample(scene, source, bone_name, offset_ue, first, count, local_matrix=None, poses=None):
    """(times s, positions m, quaternions wxyz) of the anchor at frames first + k, k < count.

    World matrix M = armature.matrix_world @ pose_bone.matrix @ rest_bone.matrix_local^-1 @
    ue_bone_frame (the pose change of the bone applied to its UE rest frame, which is what an
    effect placed on the bone follows); an object / empty gives its matrix_world.
    position = M @ offset_blender, rotation = M's rotation; `local_matrix` (Blender space, the effect's whole local
    transform: notify x group x DataAsset) replaces the offset; `poses`: a `Poses` of the source shared with other
    paths. Restores the frame."""
    from . import ue_space
    fps = fps_of(scene)
    local = local_matrix.copy() if local_matrix is not None else ue_space.ue_local(offset_ue)
    frame_ue = rest_inverse = None
    if bone_name is not None:
        frame_ue = ue_space.ue_bone_frame(source, bone_name)
        rest_inverse = source.data.bones[bone_name].matrix_local.inverted()
    poses = poses or Poses(scene, source)
    frames = [first + k for k in range(count)]
    poses.read((frame, bone_name) for frame in frames)
    times = np.zeros(count)
    positions = np.zeros((count, 3))
    rotations = np.zeros((count, 4))
    previous = None
    for k, frame in enumerate(frames):
        matrix = poses.world(frame)
        if bone_name is not None:
            matrix = matrix @ poses.bone(frame, bone_name) @ rest_inverse @ frame_ue
        matrix = matrix @ local
        quaternion = matrix.to_3x3().normalized().to_quaternion()
        if previous is not None and quaternion.dot(previous) < 0.0:
            quaternion.negate()                  # one hemisphere, so the slerp takes the short way
        previous = quaternion
        times[k] = frame / fps
        positions[k] = matrix.translation
        rotations[k] = tuple(quaternion)
    return times, positions, rotations


# ------------------------------------------------------------------------------------ writing

def path_name(spawner):
    return spawner.name + PATH_SUFFIX


def path_collection(scene):
    found = bpy.data.collections.get(COLLECTION)
    if found is None:
        found = bpy.data.collections.new(COLLECTION)
    if found.name not in scene.collection.children and \
            not any(found.name in c.children for c in bpy.data.collections):
        scene.collection.children.link(found)
    return found


def write_path(scene, spawner, times, positions, rotations, info):
    """Make or rewrite `<spawner>_AnchorPath` (same object, same mesh datablock). Returns it."""
    name = path_name(spawner)
    obj = bpy.data.objects.get(name)
    if obj is not None and obj.type != "MESH":
        raise AnchorError("an object named %s exists and is not a mesh" % name)
    if obj is None:
        mesh = bpy.data.meshes.get(name) or bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
    mesh = obj.data
    collection = path_collection(scene)
    if obj.name not in collection.objects:
        collection.objects.link(obj)
    obj.parent = None
    obj.matrix_basis = Matrix.Identity(4)
    obj.hide_render = True

    count = len(times)
    mesh.clear_geometry()
    for attribute in (ATTR_TIME, ATTR_ROT):
        if attribute in mesh.attributes:
            mesh.attributes.remove(mesh.attributes[attribute])
    mesh.vertices.add(count)
    mesh.vertices.foreach_set("co", positions.astype(np.float32).ravel())
    stamp = mesh.attributes.new(ATTR_TIME, "FLOAT", "POINT")
    stamp.data.foreach_set("value", times.astype(np.float32))
    rotation = mesh.attributes.new(ATTR_ROT, "QUATERNION", "POINT")
    rotation.data.foreach_set("value", rotations.astype(np.float32).ravel())
    mesh.update()

    obj["ww_anchor_version"] = VERSION
    obj["ww_anchor_spawner"] = spawner.name
    obj["ww_anchor_source"] = info["source"]
    obj["ww_anchor_offset"] = [float(v) for v in info["offset"]]
    obj["ww_anchor_fps"] = float(info["fps"])
    obj["ww_anchor_frame_start"] = info["first"]
    obj["ww_anchor_frame_end"] = info["last"]
    obj["ww_anchor_t0"] = float(times[0])
    obj["ww_anchor_t1"] = float(times[-1])
    return obj


def bind(spawner, modifier, path, spawn_time):
    """Anchor Path = the path object; Spawn Time = `spawn_time` unless None."""
    identifiers = modifiers.input_identifiers(modifier.node_group)
    modifiers.set_input(modifier, identifiers[INPUT_PATH], path)
    if spawn_time is not None:
        modifiers.set_input(modifier, identifiers[INPUT_TIME], float(spawn_time))
    spawner.update_tag()


def bake(scene, spawner, source, bone, offset_ue, first, last, set_spawn_time=True, local_matrix=None,
         poses=None):
    """Bake the anchor path of `source` (+ `bone`, + `offset_ue` cm) over scene frames
    first..last (floats allowed: the first sample sits exactly on `first`, the last on or after
    `last`, less than one frame past it); `local_matrix`: the effect's whole local transform in place of the
    offset; `poses`: frames already read (`Poses`); replace `<spawner>_AnchorPath` in place and bind it to the spawner's modifier.
    Returns SimpleNamespace(path, samples, t0, t1, fps, warnings). Raises `AnchorError` first,
    before anything is changed."""
    modifier, bone_name, warnings = check(scene, spawner, source, bone, first, last,
                                          set_spawn_time)
    offset_ue = tuple(float(v) for v in (offset_ue or (0.0, 0.0, 0.0)))
    count = sample_count(first, last)
    times, positions, rotations = sample(scene, source, bone_name, offset_ue, first, count, local_matrix, poses)
    info = {
        "source": ("ARMATURE:%s:%s" % (source.name, bone_name)) if bone_name is not None
        else "OBJECT:%s" % source.name,
        "offset": offset_ue, "fps": fps_of(scene),
        "first": _plain(first), "last": _plain(first + count - 1)}
    path = write_path(scene, spawner, times, positions, rotations, info)
    bind(spawner, modifier, path, times[0] if set_spawn_time else None)
    return SimpleNamespace(path=path, samples=count, t0=float(times[0]), t1=float(times[-1]),
                           fps=fps_of(scene), warnings=warnings)


def _plain(value):
    return int(value) if float(value).is_integer() else float(value)


def bake_for_notify(scene, spawner, armature, notify, clip_start, rate=None,
                    set_spawn_time=True):
    """The setup-time bake from one `notifies.json` notify of an effect.

    `notify["effect"]` gives `socket` (bone or socket name) and `location` (UE cm in the bone
    frame); `notify["frame"]` / `["endFrame"]` are clip frames at `rate` (the animation's
    `frameRate`, default the scene fps); `clip_start` is the scene frame the clip's first frame
    sits on (`notifies.run`'s `frames[0]`). Samples at scene fps over the window from the notify
    start; `Spawn Time` = the scene time of the notify start."""
    effect = notify.get("effect") or {}
    socket = effect.get("socket")
    socket = None if socket in NO_BONE else socket
    fps = fps_of(scene)
    scale = fps / float(rate or fps)
    first = clip_start + float(notify["frame"]) * scale
    end = notify.get("endFrame")
    last = clip_start + float(end) * scale if end is not None else first
    return bake(scene, spawner, armature, socket, effect.get("location") or (0.0, 0.0, 0.0),
                first, last, set_spawn_time)


# ------------------------------------------------------------------------------ button and panel

class WW_OT_bake_anchor_path(bpy.types.Operator):
    """Bake the chosen source's world position and rotation over the frame range into the active spawner's anchor path and bind it"""

    bl_idname = "ww.bake_anchor_path"
    bl_label = "Bake Anchor Path"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def execute(self, context):
        scene = context.scene
        first, last = ((scene.frame_start, scene.frame_end) if scene.ww_anchor_range_scene
                       else (scene.ww_anchor_start, scene.ww_anchor_end))
        try:
            result = bake(scene, context.active_object, scene.ww_anchor_source,
                          scene.ww_anchor_bone, tuple(scene.ww_anchor_offset), first, last,
                          scene.ww_anchor_spawn_time)
        except AnchorError as failure:
            self.report({"ERROR"}, str(failure))
            return {"CANCELLED"}
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        self.report({"INFO"}, "%s: %d samples, %.4g-%.4g s at %.4g fps%s" % (
            result.path.name, result.samples, result.t0, result.t1, result.fps,
            (", Spawn Time %.4g s" % result.t0) if scene.ww_anchor_spawn_time else ""))
        return {"FINISHED"}


class WW_PT_particle_spawner(bpy.types.Panel):
    bl_label = "Particle Spawner"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = package.SIDEBAR_TAB
    bl_options = {"DEFAULT_CLOSED"}
    bl_order = 13                   # last, after the addon's file-wide panels

    header_icon = "PARTICLES"
    game_icon = "SP_IconActivityDreamland"

    def draw_header(self, context):
        from ..ui import game_icons
        game_icons.draw(self.layout, context, self.game_icon, self.header_icon)

    def draw(self, context):
        layout, scene = self.layout, context.scene
        spawner = context.active_object
        if spawner is None or spawner_modifier(spawner) is None:
            layout.label(text="Select a spawner object in the viewport", icon="INFO")
        else:
            layout.label(text=spawner.name, icon="CHECKMARK")
        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(scene, "ww_anchor_source", text="Source")
        source = scene.ww_anchor_source
        if source is not None and source.type == "ARMATURE":
            column.prop_search(scene, "ww_anchor_bone", source.data, "bones", text="Bone")
        column.prop(scene, "ww_anchor_offset", text="Offset")
        frames = column.column(heading="Frames")
        frames.prop(scene, "ww_anchor_range_scene", text="Scene")
        if not scene.ww_anchor_range_scene:
            frames.prop(scene, "ww_anchor_start", text="Start")
            frames.prop(scene, "ww_anchor_end", text="End")
        split = column.split(factor=0.4)
        left = split.row()
        left.alignment = "RIGHT"
        left.label(text="FPS")
        split.label(text="%.4g" % fps_of(scene))
        column.column(heading="Spawn").prop(scene, "ww_anchor_spawn_time", text="Set Time")
        layout.operator("ww.bake_anchor_path", icon="CON_FOLLOWPATH")


CLASSES = (WW_OT_bake_anchor_path,)      # registered by `ops.CLASSES`, like the other modules' operators
PANELS = (WW_PT_particle_spawner,)


def register():
    scene = bpy.types.Scene
    scene.ww_anchor_source = PointerProperty(
        name="Source", type=bpy.types.Object,
        description="The object, empty or armature whose world position and rotation the "
                    "anchor path follows")
    scene.ww_anchor_bone = StringProperty(
        name="Bone", description="The armature's bone to follow; empty: the object itself")
    scene.ww_anchor_offset = FloatVectorProperty(
        name="Offset (UE cm)", size=3, default=(0.0, 0.0, 0.0), precision=3,
        description="Offset in the source's (bone's) own frame, in UE centimetres: converted "
                    "like the placed effects' socket offsets (X, -Y, Z, cm to m)")
    scene.ww_anchor_range_scene = BoolProperty(
        name="Use scene frame range", default=True,
        description="Bake from the scene's start frame to its end frame")
    scene.ww_anchor_start = IntProperty(name="Start", default=1, description="First frame")
    scene.ww_anchor_end = IntProperty(name="End", default=250, description="Last frame")
    scene.ww_anchor_spawn_time = BoolProperty(
        name="Set Spawn Time", default=True,
        description="Also set the modifier's Spawn Time to the scene time of the first sample")
    for cls in PANELS:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(PANELS):
        bpy.utils.unregister_class(cls)
    for name in ("ww_anchor_source", "ww_anchor_bone", "ww_anchor_offset",
                 "ww_anchor_range_scene", "ww_anchor_start", "ww_anchor_end",
                 "ww_anchor_spawn_time"):
        delattr(bpy.types.Scene, name)
