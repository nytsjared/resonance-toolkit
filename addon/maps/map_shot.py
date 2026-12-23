"""Shot culling: renders of a shot leave out the map placements its camera never sees.

What a render costs grows with the number of different materials it draws, and a shot sees only part of a chunk.
Prepare Shot samples the scene camera over the scene's frame range (every `STEP` frames, always the first and the
last) and marks each placement point of the map's point objects that the shot does not need. A point is needed when
the sphere around its placed mesh (the mesh's reach from its origin times the point's largest scale):
* meets the camera's view, widened by `OVERSCAN` and as far as the camera's clip end, at any sampled frame;
* or meets it once moved along the sun's light, up to `SUN_REACH` metres (a placement outside the frame that throws
  its shadow into it); the light comes from the scene's sun (`ww_sun_dir`, written from the sun lamp);
* or comes within `NEAR` metres of the camera at any sampled frame (shadows of the near lamps, things beside and
  behind the camera).
With Shot Culling on, a point object none of whose points the shot needs leaves renders altogether (`hide_render`,
noted so that turning Shot Culling off brings back exactly those), and in the others a render-only step before the
render instancer drops the marked points; the viewport, the landscape, the far rings and anything the map import did
not place are untouched. With it off the step is switched off and the objects are back, so renders are as without
it.

The marks are made once per shot, on the main thread, and nothing changes while a render runs. The shot they were
made for is stored on the scene; the Map panel warns when the camera, its lens or animation, the frame range, the
settings or the sun no longer match it, or when point objects were added since.
"""

import hashlib
import json
import time

import bpy
import numpy as np
from mathutils import Vector

from ..core import modifiers
from . import map_foliage, map_meshes

USE = "ww_map_shot_cull"
STEP = "ww_map_shot_step"
OVERSCAN = "ww_map_shot_overscan"
SUN_REACH = "ww_map_shot_sun_reach"
NEAR = "ww_map_shot_near"
KEY = "ww_map_shot_key"                 # on the scene: the shot the marks were made for
COUNTS = "ww_map_shot_counts"           # on the scene: [points kept, points in all] when the marks were made
DROP = "ww_shot_drop"                   # point attribute: True where the shot does not need the point
EMPTY = "ww_map_shot_empty"             # on the scene: the point objects with no point the shot needs
HIDDEN = "ww_map_shot_hidden"           # on the scene: the point objects Shot Culling took out of renders
GROUP = "WW_ShotCull"
MODIFIER = "Shot Cull"
SUN_DIR = "ww_sun_dir"                  # the scene's sun, toward the sun (written from the sun lamp)
SWEEP = (0.0, 0.25, 0.5, 1.0)           # the fractions of the sun reach tested


def point_objects(scene):
    """The map's placement point objects (foliage and the other placements; not the far rings)."""
    return map_foliage.foliage_objects(scene) + map_foliage.static_objects(scene)


# ----------------------------------------------------------------------------------------- the render-only step

def cull_group():
    """The geometry group that drops the points marked `DROP`, made once."""
    group = bpy.data.node_groups.get(GROUP)
    if group is not None and group.bl_idname == "GeometryNodeTree":
        return group
    group = bpy.data.node_groups.new(GROUP, "GeometryNodeTree")
    group.is_modifier = True
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = group.nodes.new("NodeGroupInput")
    out = group.nodes.new("NodeGroupOutput")
    marked = group.nodes.new("GeometryNodeInputNamedAttribute")
    marked.data_type = "BOOLEAN"
    marked.inputs["Name"].default_value = DROP
    drop = group.nodes.new("GeometryNodeDeleteGeometry")
    drop.domain = "POINT"
    source.location, marked.location, drop.location, out.location = (0, 0), (0, -160), (220, 0), (440, 0)
    group.links.new(source.outputs[0], drop.inputs["Geometry"])
    group.links.new(marked.outputs["Attribute"], drop.inputs["Selection"])
    group.links.new(drop.outputs["Geometry"], out.inputs[0])
    return group


def cull_modifier(obj, make=False):
    """The object's render-only cull step (first in its stack), made with `make`; else None when it has none."""
    found = obj.modifiers.get(MODIFIER)
    if found is not None or not make:
        return found
    found = obj.modifiers.new(MODIFIER, "NODES")
    found.node_group = cull_group()
    found.show_viewport = False
    found.show_in_editmode = False
    obj.modifiers.move(list(obj.modifiers).index(found), 0)
    return found


def _restore(scene):
    """Bring back into renders the point objects Shot Culling took out (only those it took out)."""
    for name in scene.get(HIDDEN, ()):
        obj = bpy.data.objects.get(name)
        if obj is not None:
            obj.hide_render = False
    if HIDDEN in scene:
        del scene[HIDDEN]


def apply(scene, objects=None):
    """Follow the scene's Shot Culling (on the main thread, never during a render): on, the point objects with no
    needed point leave renders altogether (a hidden object's materials are not prepared for the render, which a
    dropped point alone may not spare) and the others drop their marked points; off, both are undone exactly."""
    on = bool(getattr(scene, USE, False))
    for obj in objects if objects is not None else point_objects(scene):
        modifier = cull_modifier(obj)
        if modifier is not None and modifier.show_render != on:
            modifier.show_render = on
    _restore(scene)
    if on:
        hidden = []
        for name in scene.get(EMPTY, ()):
            obj = bpy.data.objects.get(name)
            if obj is not None and not obj.hide_render:
                obj.hide_render = True
                hidden.append(name)
        scene[HIDDEN] = hidden


# ------------------------------------------------------------------------------------------------- the shot

def _settings(scene):
    return (int(getattr(scene, STEP, 1)), float(getattr(scene, OVERSCAN, 0.05)),
            float(getattr(scene, SUN_REACH, 60.0)), float(getattr(scene, NEAR, 30.0)))


def _animation_print(id_data):
    animation = getattr(id_data, "animation_data", None)
    action = getattr(animation, "action", None) if animation is not None else None
    if action is None:
        return None
    curves = list(getattr(action, "fcurves", ()) or ())
    for layer in getattr(action, "layers", ()):                    # layered actions keep their curves in bags
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", ()):
                curves.extend(bag.fcurves)
    keys = []
    for curve in curves:
        keys.append((curve.data_path, curve.array_index, [tuple(k.co) for k in curve.keyframe_points]))
    return [action.name, sorted(keys)]


def shot_key(scene):
    """What the marks depend on, as one string: the camera, its lens, its animation (or its place when it has
    none), the frame range, the render size, the settings, the sun and the point objects."""
    camera = scene.camera
    render = scene.render
    parts = {"range": [scene.frame_start, scene.frame_end], "size": [render.resolution_x, render.resolution_y,
             render.pixel_aspect_x, render.pixel_aspect_y], "settings": list(_settings(scene)),
             "sun": [round(c, 4) for c in scene.get(SUN_DIR, (0.0, 0.0, 1.0))],
             "points": sorted(o.name for o in point_objects(scene))}
    if camera is not None:
        data = camera.data
        lens = [data.type, data.lens, data.ortho_scale, data.sensor_fit, data.sensor_width, data.sensor_height,
                data.shift_x, data.shift_y, data.clip_end] if camera.type == "CAMERA" else []
        chain, link = [], camera
        while link is not None:
            chain.append([link.name, _animation_print(link), [c.name for c in getattr(link, "constraints", ())]])
            link = link.parent
        moving = any(item[1] or item[2] for item in chain[:1]) or any(item[1] for item in chain[1:])
        parts["camera"] = {"chain": chain, "lens": [round(v, 5) if isinstance(v, float) else v for v in lens],
                           "data": _animation_print(data),
                           "place": None if moving else [round(v, 4) for row in camera.matrix_world for v in row]}
    text = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def is_stale(scene):
    """True when marks were made and no longer match the shot (see `shot_key`)."""
    return bool(scene.get(KEY)) and scene.get(KEY) != shot_key(scene)


def sampled_frames(scene):
    step = max(1, int(getattr(scene, STEP, 1)))
    frames = list(range(scene.frame_start, scene.frame_end + 1, step))
    if not frames or frames[-1] != scene.frame_end:
        frames.append(scene.frame_end)
    return frames


def _camera_samples(scene, frames):
    """[(camera matrix, frame corners in camera space, perspective, clip end)] at each of `frames`, worked out in a
    scene of their own holding only the camera and what places it, so the map is not evaluated for each frame."""
    camera = scene.camera
    holders = set()

    def hold(obj):
        while obj is not None and obj not in holders:
            holders.add(obj)
            for constraint in getattr(obj, "constraints", ()):
                target = getattr(constraint, "target", None)
                if isinstance(target, bpy.types.Object):
                    hold(target)
            obj = obj.parent
    hold(camera)
    temp = bpy.data.scenes.new("WW Shot Samples")
    try:
        for obj in holders:
            temp.collection.objects.link(obj)
        temp.render.resolution_x, temp.render.resolution_y = scene.render.resolution_x, scene.render.resolution_y
        temp.render.pixel_aspect_x, temp.render.pixel_aspect_y = (scene.render.pixel_aspect_x,
                                                                   scene.render.pixel_aspect_y)
        temp.camera = camera
        samples = []
        with bpy.context.temp_override(scene=temp, view_layer=temp.view_layers[0]):
            for frame in frames:
                temp.frame_set(frame)                    # evaluates the context's scene: the samples' own
                depsgraph = bpy.context.evaluated_depsgraph_get()
                evaluated = camera.evaluated_get(depsgraph)
                data = evaluated.data
                corners = [Vector(c) for c in data.view_frame(scene=temp)]
                samples.append((evaluated.matrix_world.copy(), corners, data.type != "ORTHO", data.clip_end))
        return samples
    finally:
        bpy.data.scenes.remove(temp)


def _planes(corners, perspective, overscan):
    """The four side planes of the view (camera space) as (normals, offsets): inside where n·p + d >= 0."""
    widened = [Vector((c.x * (1.0 + overscan), c.y * (1.0 + overscan), c.z)) for c in corners]
    centre = sum(widened, Vector()) / 4.0
    normals, offsets = [], []
    for a, b in zip(widened, widened[1:] + widened[:1]):
        if perspective:
            n = a.cross(b)
            d = 0.0
        else:
            n = (b - a).cross(Vector((0.0, 0.0, -1.0)))
            d = -n.dot(a)
        length = n.length
        if length < 1e-12:
            continue
        n, d = n / length, d / length
        if n.dot(centre) + d < 0.0:
            n, d = -n, -d
        normals.append(tuple(n))
        offsets.append(d)
    return np.array(normals), np.array(offsets)


def _reach(meshes_collection):
    """[the reach of each mesh from its origin], in the order the instancer indexes the collection."""
    ordered = map_meshes.natural_sorted(meshes_collection.objects)
    reach = []
    for obj in ordered:
        scale = max(abs(c) for c in obj.matrix_world.to_scale())
        reach.append(max((Vector(c).length for c in obj.bound_box), default=0.0) * scale)
    return np.array(reach or [0.0])


def _instancer_meshes(obj):
    for modifier in map_foliage.instancer_modifiers(obj, True):
        ids = modifiers.input_identifiers(modifier.node_group)
        if "Meshes" in ids:
            return modifiers.get_input(modifier, ids["Meshes"])
    return None


def _points(obj, reach_cache):
    """(world positions (n, 3), sphere radii (n,)) of a point object's points."""
    mesh = obj.data
    count = len(mesh.vertices)
    positions = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", positions)
    positions = positions.reshape(count, 3)
    matrix = np.array(obj.matrix_world)
    positions = positions @ matrix[:3, :3].T + matrix[:3, 3]
    radii = np.zeros(count)
    meshes = _instancer_meshes(obj)
    index = mesh.attributes.get("mesh_index")
    if meshes is not None and index is not None and count:
        if meshes.name not in reach_cache:
            reach_cache[meshes.name] = _reach(meshes)
        reach = reach_cache[meshes.name]
        indices = np.empty(count, dtype=np.int32)
        index.data.foreach_get("value", indices)
        radii = reach[np.clip(indices, 0, len(reach) - 1)]
        scale = mesh.attributes.get("scale")
        if scale is not None:
            scales = np.empty(count * 3)
            scale.data.foreach_get("vector", scales)
            radii = radii * np.abs(scales.reshape(count, 3)).max(axis=1)
    return positions, radii


def needed(positions, radii, samples, overscan, sun_reach, near, light):
    """Boolean per point: the shot needs it (see the module's description). `light` is the direction the sun's light
    travels (unit, world), or None."""
    keep = np.zeros(len(positions), dtype=bool)
    sweeps = [0.0] if light is None or sun_reach <= 0.0 else [f * sun_reach for f in SWEEP]
    for matrix, corners, perspective, clip_end in samples:
        inverse = np.array(matrix.inverted())
        origin = np.array(matrix.translation)
        keep |= np.linalg.norm(positions - origin, axis=1) <= near + radii
        normals, offsets = _planes(corners, perspective, overscan)
        for distance in sweeps:
            moved = positions if distance == 0.0 else positions + distance * light
            local = moved @ inverse[:3, :3].T + inverse[:3, 3]
            inside = (local[:, 2] <= radii) & (-local[:, 2] <= clip_end + radii)
            for n, d in zip(normals, offsets):
                inside &= local @ n + d >= -radii
            keep |= inside
    return keep


def prepare(scene):
    """Mark the points the shot does not need on every placement point object and give each its cull step; note the
    objects none of whose points it needs. Returns (points kept, points in all, frames sampled, seconds, objects with
    none kept)."""
    began = time.perf_counter()
    if scene.camera is None:
        raise ValueError("the scene has no camera")
    frames = sampled_frames(scene)
    current = scene.frame_current
    samples = _camera_samples(scene, frames)
    scene.frame_set(current)                     # the camera as the scene shows it again
    _step, overscan, sun_reach, near = _settings(scene)
    sun = scene.get(SUN_DIR)
    light = None
    if sun is not None and Vector(sun).length > 1e-9:
        light = -np.array(Vector(sun).normalized())
    kept = total = 0
    reach_cache = {}
    _restore(scene)
    empty = []
    objects = point_objects(scene)
    for obj in objects:
        positions, radii = _points(obj, reach_cache)
        keep = needed(positions, radii, samples, overscan, sun_reach, near, light)
        mesh = obj.data
        attribute = mesh.attributes.get(DROP)
        if attribute is None:
            attribute = mesh.attributes.new(DROP, "BOOLEAN", "POINT")
        attribute.data.foreach_set("value", (~keep).tolist())
        mesh.update()
        cull_modifier(obj, make=True)
        kept += int(keep.sum())
        total += len(keep)
        if len(keep) and not keep.any():
            empty.append(obj.name)
    scene[EMPTY] = empty
    apply(scene, objects)
    scene[KEY] = shot_key(scene)
    scene[COUNTS] = [kept, total]
    return kept, total, len(frames), time.perf_counter() - began, len(empty)


def clear(scene):
    """Remove the marks and the cull steps; renders show every placement again."""
    _restore(scene)
    for obj in point_objects(scene):
        modifier = cull_modifier(obj)
        if modifier is not None:
            obj.modifiers.remove(modifier)
        attribute = obj.data.attributes.get(DROP)
        if attribute is not None:
            obj.data.attributes.remove(attribute)
    for name in (KEY, COUNTS, EMPTY):
        if name in scene:
            del scene[name]


def _changed(self, context):
    apply(self)


def register():
    scene = bpy.types.Scene
    setattr(scene, USE, bpy.props.BoolProperty(
        name="Shot Culling", default=False, update=_changed,
        description="Renders leave out the map placements the prepared shot does not need (Prepare Shot); the "
                    "viewport shows them all. Blender-side control"))
    setattr(scene, STEP, bpy.props.IntProperty(
        name="Frame Step", default=1, min=1, soft_max=24,
        description="Prepare Shot looks through the camera at every this many frames, and always at the first and "
                    "the last. Blender-side control"))
    setattr(scene, OVERSCAN, bpy.props.FloatProperty(
        name="Overscan", default=0.05, min=0.0, soft_max=0.5, subtype="FACTOR",
        description="How much wider than the frame the kept view is, for motion blur and the pixel filter. "
                    "Blender-side control"))
    setattr(scene, SUN_REACH, bpy.props.FloatProperty(
        name="Shadow Reach", default=60.0, min=0.0, soft_max=500.0, subtype="DISTANCE", unit="LENGTH",
        description="Placements outside the frame are kept when they are within this distance of it toward the "
                    "sun, so their shadows still fall into the frame. Blender-side control"))
    setattr(scene, NEAR, bpy.props.FloatProperty(
        name="Near Margin", default=30.0, min=0.0, soft_max=200.0, subtype="DISTANCE", unit="LENGTH",
        description="Everything within this distance of the camera is kept, also beside and behind it. "
                    "Blender-side control"))


def unregister():
    for name in (USE, STEP, OVERSCAN, SUN_REACH, NEAR):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)

