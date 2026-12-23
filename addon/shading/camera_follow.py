"""Everything that follows the camera follows a new one by itself: setting another scene camera, or changing the
camera's lens or sensor, retargets the face-shadow light pair, the camera-facing empties, the fur fins and the
camera-derived values (HalfFOV, ViewSizeX) as Update Scene does, without a press.

A message-bus subscription on the scene camera and the camera lens. A lens drag sends many changes, so the work
waits for a short pause (a timer that restarts on each change). Blender drops subscriptions when a file loads, so
they are made again after every load. A camera switched by timeline markers during playback is not followed: Update
Scene still covers it.
"""

import bpy
from bpy.app.handlers import persistent

OWNER = object()                    # the subscriptions' owner, cleared as one
WATCHED = ((bpy.types.Scene, "camera"), (bpy.types.Camera, "lens"), (bpy.types.Camera, "sensor_width"),
           (bpy.types.Camera, "sensor_fit"))
PAUSE = 0.3                         # seconds without a change before the retarget runs


def run():
    from . import scene_deps
    scene = getattr(bpy.context, "scene", None)
    if scene is not None and scene.camera is not None:
        scene_deps.retarget(scene)
    return None                     # a one-shot timer


def changed():
    if bpy.app.timers.is_registered(run):
        bpy.app.timers.unregister(run)
    bpy.app.timers.register(run, first_interval=PAUSE)


def subscribe():
    bpy.msgbus.clear_by_owner(OWNER)
    for key in WATCHED:
        bpy.msgbus.subscribe_rna(key=key, owner=OWNER, args=(), notify=changed, options={"PERSISTENT"})


@persistent
def _on_load(_dummy=None):
    subscribe()


def register():
    subscribe()
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(run):
        bpy.app.timers.unregister(run)
    bpy.msgbus.clear_by_owner(OWNER)
