"""Outlines and holograms follow the render resolution: a change of the render size sets every outline's and every
hologram node's view size again, as Update Scene does, so the line stays one pixel wide and the hologram's dither stays
on the pixel grid without a press.

A message-bus subscription on the render resolution and its percentage. Blender drops subscriptions when a file
loads, so they are made again after every load.
"""

import bpy
from bpy.app.handlers import persistent

OWNER = object()                    # the subscriptions' owner, cleared as one
WATCHED = ("resolution_x", "resolution_y", "resolution_percentage")


def changed():
    """The render size changed: the outlines' and the holograms' view size follows (nothing when the file has none)."""
    from . import hologram, outlines
    scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        outlines.refresh(scene)
        hologram.refresh_view(scene)


def subscribe():
    bpy.msgbus.clear_by_owner(OWNER)
    for name in WATCHED:
        bpy.msgbus.subscribe_rna(key=(bpy.types.RenderSettings, name), owner=OWNER, args=(), notify=changed,
                                 options={"PERSISTENT"})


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
    bpy.msgbus.clear_by_owner(OWNER)
