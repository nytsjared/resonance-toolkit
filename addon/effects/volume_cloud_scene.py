"""The volume cloud's viewport / render switch: three scene custom properties the `WW_VolumeCloud` template reads
through View Layer Attribute nodes, so changing them never rebuilds the shader.

* `ww_cloud_fast`: 1.0 = the fast mode (one pass, one light sample, no jitter) for the viewport, 0.0 = the full
  march. Set to 1.0 when the first cloud is placed; a render sets it to 0.0 before it starts and back to 1.0 when it
  ends or is cancelled. A missing property reads 0, the full march.
* `ww_cloud_resolution`: the render size in pixels (resolution x percentage), the pixel grid the start jitter's
  pattern lands on. Written at setup and before each render.
* `ww_cloud_jitter_frame`: the frame number, through a driver (`frame`), so the jitter pattern moves every frame.

The handlers are persistent (they survive a file load) and registered once: a reload of the add-on removes the old
module's handlers by name before adding its own.
"""

import bpy
from bpy.app.handlers import persistent

FAST, RESOLUTION, JITTER_FRAME = "ww_cloud_fast", "ww_cloud_resolution", "ww_cloud_jitter_frame"
PROPERTIES = (FAST, RESOLUTION, JITTER_FRAME)
VIEWPORT, RENDER = 1.0, 0.0
DRIVER_EXPRESSION = "frame"


def render_size(scene):
    """(width, height, 0) in pixels, the render's own grid."""
    render = scene.render
    scale = render.resolution_percentage / 100.0
    return (float(round(render.resolution_x * scale)), float(round(render.resolution_y * scale)), 0.0)


def path(name):
    return '["%s"]' % name


def has_cloud(scene):
    return FAST in scene.keys()


def setup(scene):
    """The three properties on `scene`, viewport mode, the frame driver. Returns True when it set them up now."""
    if scene is None:
        return False
    made = not has_cloud(scene)
    if made:
        scene[FAST] = VIEWPORT
    scene[RESOLUTION] = render_size(scene)
    if JITTER_FRAME not in scene.keys():
        scene[JITTER_FRAME] = float(scene.frame_current)
    if frame_driver(scene) is None:
        curve = scene.driver_add(path(JITTER_FRAME))
        curve.driver.type = "SCRIPTED"
        curve.driver.expression = DRIVER_EXPRESSION
    scene.update_tag()
    return made


def frame_driver(scene):
    animation = scene.animation_data
    if animation is None:
        return None
    return next((d for d in animation.drivers if d.data_path == path(JITTER_FRAME)), None)


def drop(scene):
    """The properties and the driver off `scene` (the last cloud is gone). Returns the names removed."""
    if scene is None:
        return []
    if frame_driver(scene) is not None:
        scene.driver_remove(path(JITTER_FRAME))
    removed = [name for name in PROPERTIES if name in scene.keys()]
    for name in removed:
        del scene[name]
    if removed:
        scene.update_tag()
    return removed


def set_mode(scene, value):
    if scene is not None and has_cloud(scene):
        scene[FAST] = value
        scene.update_tag()


@persistent
def render_pre(scene, _depsgraph=None):
    """The full march on the render's own pixel grid."""
    if scene is None or not has_cloud(scene):
        return
    scene[RESOLUTION] = render_size(scene)
    set_mode(scene, RENDER)


@persistent
def render_post(scene, _depsgraph=None):
    """Back to the fast viewport mode (a render that ends or is cancelled)."""
    set_mode(scene, VIEWPORT)


HANDLERS = (("render_pre", render_pre), ("render_post", render_post), ("render_cancel", render_post))


def _drop_handlers():
    """Every handler of this module, this load's or an earlier one's (a reload makes new function objects)."""
    for list_name, function in HANDLERS:
        handlers = getattr(bpy.app.handlers, list_name)
        for handler in list(handlers):
            if getattr(handler, "__module__", None) == __name__ and getattr(handler, "__name__", None) \
                    == function.__name__:
                handlers.remove(handler)


def register():
    _drop_handlers()
    for list_name, function in HANDLERS:
        getattr(bpy.app.handlers, list_name).append(function)


def unregister():
    _drop_handlers()
