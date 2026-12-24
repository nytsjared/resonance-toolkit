"""The scene fog's camera height and the viewport refresh after the fog values change.

* The fog reads the camera's height (`ww_camera_height`, game cm: the active camera's height plus the map's origin).
  It is written when it changes by more than half a centimetre, after any change in the scene (the viewport and a
  still render), before each frame of an animation and before a render. Without a camera nothing is written and the
  fog's own value shows.
* The fog's base height (`ww_fog_base_height`) is 0: the height fog sits at the world's true zero, the frame the
  camera height is measured in.
* The fog's sunlight follows how much of the camera's view sees the sun (`ww_fog_camera_shade`, 0 = all of it, 1 =
  none). The game lights its fog volume cell by cell with the sun's shadow, so a view across a shaded room adds almost
  no sunlit haze even when the far wall or a window is in the sun. Here a few points along the camera's central view,
  up to the first surface it meets, each look toward the sun; the share that is blocked is the value. A one-sided
  surface seen from its back lets the sun through, as in the shadows. Written with the camera height, when it changes
  by more than `SHADE_STEP`, after the camera or the sun moves, before each frame, and once at the end of a map
  import, when the whole map is shown.
* The fog's hour values are written with the sky's (`map_time`); after a write the scene, the sky world and the 3D
  views are told to draw again, so the viewport shows the new fog.
"""

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from . import map_environment, map_space, map_time

CAMERA_HEIGHT = "ww_camera_height"
BASE_HEIGHT = "ww_fog_base_height"
STEP = 0.5                                      # cm
CAMERA_SHADE = "ww_fog_camera_shade"
SHADE_STEP = 0.02
SHADE_POINTS = 6                                # points along the view, each looks toward the sun
VIEW_REACH = 200.0                              # m, the farthest view point when the view meets nothing
SUN_REACH = 2000.0                              # m
MAX_HITS = 8                                    # surfaces a sun ray may pass (one-sided backs) before it counts as blocked


def camera_height(scene):
    """The active camera's height in game cm, or None without a camera."""
    camera = scene.camera
    if camera is None:
        return None
    return map_space.game_position(camera.matrix_world.translation, scene.get(map_space.ORIGIN_TAG))[2]


def write_camera_height(scene):
    """Write the camera height when it changed by more than `STEP`; True when it was written."""
    height = camera_height(scene)
    if height is None:
        return False
    old = scene.get(CAMERA_HEIGHT)
    if isinstance(old, (int, float)) and abs(old - height) <= STEP:
        return False
    scene[CAMERA_HEIGHT] = float(height)
    scene.update_tag()
    return True


def _passes(obj, index, normal, toward, depsgraph):
    """True when the sun goes through this hit: the back of a one-sided surface (it casts no shadow from there), or an
    object that casts no shadow at all."""
    if not getattr(obj, "visible_shadow", True):
        return True
    if normal.dot(toward) <= 0.0:
        return False
    try:
        mesh = obj.evaluated_get(depsgraph).data if depsgraph is not None else obj.data
        slot = mesh.polygons[index].material_index
        material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
    except (AttributeError, IndexError, ReferenceError, RuntimeError):
        return False
    return material is not None and bool(getattr(material, "use_backface_culling_shadow", False))


def _first_block(scene, depsgraph, origin, direction, reach, skip_passing):
    """Distance to the first surface that stops a ray, or None. `skip_passing` lets one-sided backs through."""
    travelled, start = 0.0, origin
    for _ in range(MAX_HITS):
        hit, location, normal, index, obj, _matrix = scene.ray_cast(depsgraph, start, direction, distance=reach - travelled)
        if not hit:
            return None
        step = (location - start).length
        travelled += step
        if not skip_passing or not _passes(obj, index, normal, direction, depsgraph):
            return travelled
        start = location + direction * 1e-3
        travelled += 1e-3
    return travelled


def camera_shade(scene, depsgraph):
    """Share of the camera's central view that does not see the sun (0..1), or None without a camera, a sun or a
    depsgraph."""
    camera = scene.camera
    lamp = map_time.sun_lamp(scene, create=False)
    if camera is None or lamp is None or depsgraph is None:
        return None
    toward = (lamp.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    if toward.z <= 0.0:
        return 1.0                                                  # the sun is below the horizon
    seen = camera.evaluated_get(depsgraph).matrix_world         # this frame's camera
    eye = seen.translation.copy()
    forward = (seen.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
    depth = _first_block(scene, depsgraph, eye, forward, VIEW_REACH, False) or VIEW_REACH
    blocked = 0
    for i in range(SHADE_POINTS):
        point = eye + forward * (depth * (i + 0.5) / SHADE_POINTS)
        if _first_block(scene, depsgraph, point, toward, SUN_REACH, True) is not None:
            blocked += 1
    return blocked / SHADE_POINTS


def write_camera_shade(scene, depsgraph):
    """Write the camera shade when it changed by more than `SHADE_STEP`; True when it was written."""
    shade = camera_shade(scene, depsgraph)
    if shade is None:
        return False
    old = scene.get(CAMERA_SHADE)
    if isinstance(old, (int, float)) and abs(old - shade) <= SHADE_STEP:
        return False
    scene[CAMERA_SHADE] = float(shade)
    scene.update_tag()
    return True


def update_camera_shade(scene):
    """Work the camera shade out again on the scene as it is shown now, for when surfaces were added or shown without the
    camera or the sun moving (the end of a map import). True when it was written."""
    layer = bpy.context.view_layer if bpy.context.scene == scene else scene.view_layers[0]
    layer.update()
    if not write_camera_shade(scene, layer.depsgraph):
        return False
    refresh(scene)
    return True


def write_base_height(scene):
    """The fog's base height: the world's zero."""
    if scene.get(BASE_HEIGHT) != 0.0:
        scene[BASE_HEIGHT] = 0.0


def refresh(scene):
    """Tell the scene, the sky world and every 3D view to draw again."""
    scene.update_tag()
    world = bpy.data.worlds.get(map_environment.SKY_WORLD)
    if world is not None:
        world.update_tag()
    wm = getattr(bpy.context, "window_manager", None)
    for window in (wm.windows if wm is not None else ()):
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _is_map(scene):
    return scene is not None and map_space.ORIGIN_TAG in scene


def _moved(scene, depsgraph):
    """True when the update moved the scene's camera or the map's sun (the shade's rays cost a few tens of ms on a large
    map, so other edits do not recompute it; a frame change and a render always do)."""
    if depsgraph is None:
        return False
    watched = {obj for obj in (scene.camera, map_time.sun_lamp(scene, create=False)) if obj is not None}
    for update in depsgraph.updates:
        if update.is_updated_transform and getattr(update.id, "original", update.id) in watched:
            return True
    return False


@persistent
def _on_update(scene, depsgraph=None):
    if not _is_map(scene):
        return
    changed = write_camera_height(scene)
    if _moved(scene, depsgraph):
        changed = write_camera_shade(scene, depsgraph) or changed
    if changed:
        refresh(scene)


@persistent
def _before_frame(scene, depsgraph=None):
    """On a frame change, after the frame is evaluated (the camera already where this frame puts it), and before a
    render (the height only: a render gives no depsgraph; the frame change before it has written the shade)."""
    if _is_map(scene):
        write_camera_height(scene)
        write_camera_shade(scene, depsgraph)


HANDLERS = (("depsgraph_update_post", _on_update), ("frame_change_post", _before_frame),
            ("render_pre", _before_frame))


def register():
    for name, function in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if function not in handlers:
            handlers.append(function)


def unregister():
    for name, function in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if function in handlers:
            handlers.remove(function)
