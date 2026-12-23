"""Solid view: the see-through helpers and the face-shadow caster draw nothing there.

Solid shading ignores ray visibility, so a caster that is hidden from the camera in a render still shows in Solid view, and
a see-through copy would be drawn with its texture. Every such object carries the property `ww_solid_hide`; its generator
(the first geometry-node modifier, or the one the property names) is switched off in the viewport while no open 3D view shows the scene lit (Rendered, or
Material Preview with scene lights), and on again when one does. The render setting of the modifier is never touched, so a
render is the same either way, and neither is the object's own visibility.

The wanted state is compared with the real state of every tagged modifier each time, not with a remembered one, so undo,
redo, saving and loading cannot leave it wrong. A redraw only compares; a one-shot timer does the change. While a render
job runs nothing is changed. A file that is saved has every generator on, so it is complete without the add-on.
"""

import bpy
from bpy.app.handlers import persistent

TAG = "ww_solid_hide"
_cache = {"count": -1, "names": []}
_state = {"handle": None, "scheduled": False}


def tagged():
    """The tagged objects, found again only when the object names of the file change (an object added, deleted or
    renamed)."""
    count = hash(tuple(bpy.data.objects.keys()))
    if _cache["count"] != count:
        _cache["names"] = [o.name for o in bpy.data.objects if o.get(TAG)]
        _cache["count"] = count
    return [bpy.data.objects[n] for n in _cache["names"] if n in bpy.data.objects]


def generator(obj):
    """The modifier that builds the object's geometry: the first one, when it is a geometry-node modifier. A tag that
    holds a name (a text, not 1) points at the modifier of that name instead, for a mesh whose effect modifier is not
    first in its stack."""
    mark = obj.get(TAG)
    if isinstance(mark, str):
        named = obj.modifiers.get(mark)
        return named if named is not None and named.type == "NODES" else None
    first = obj.modifiers[0] if len(obj.modifiers) else None
    return first if first is not None and first.type == "NODES" else None


def wanted(window_manager=None):
    """True when a 3D view shows the scene lit, False when every visible 3D view does not, None when no 3D view is visible
    (always None in a background run, so the watcher changes nothing there; `apply_now(False)` still sets a state by hand)."""
    if bpy.app.background:
        return None
    manager = window_manager or bpy.context.window_manager
    if manager is None:
        return None
    seen = False
    for window in manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            space = area.spaces.active
            if space is None or not hasattr(space, "shading"):
                continue
            seen = True
            shading = space.shading
            if shading.type == "RENDERED" or (shading.type == "MATERIAL" and getattr(shading, "use_scene_lights", False)):
                return True
    return False if seen else None


def differs(want):
    return any(generator(o) is not None and generator(o).show_viewport != want for o in tagged())


def apply_now(want=None):
    """Set every tagged generator to the wanted state. Returns how many were changed."""
    _cache["count"] = -1
    if bpy.app.is_job_running("RENDER"):
        return 0
    want = wanted() if want is None else want
    if want is None:
        return 0
    changed = 0
    for obj in tagged():
        md = generator(obj)
        if md is not None and md.show_viewport != want:
            md.show_viewport = want
            changed += 1
    return changed


def _timer():
    _state["scheduled"] = False
    apply_now()
    return None


def schedule():
    if not _state["scheduled"]:
        _state["scheduled"] = True
        bpy.app.timers.register(_timer, first_interval=0.05)


def draw():
    """A redraw of any 3D view: compare only."""
    if _state["scheduled"] or bpy.app.is_job_running("RENDER"):
        return
    want = wanted()
    if want is not None and differs(want):
        schedule()


@persistent
def _on_change(_dummy=None, *_args):
    schedule()


@persistent
def _before_save(_dummy=None, *_args):
    for obj in tagged():
        md = generator(obj)
        if md is not None and not md.show_viewport:
            md.show_viewport = True


HANDLERS = ("load_post", "undo_post", "redo_post", "save_post")


def register():
    for name in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if _on_change not in handlers:
            handlers.append(_on_change)
    if _before_save not in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.append(_before_save)
    if _state["handle"] is None and not bpy.app.background:
        _state["handle"] = bpy.types.SpaceView3D.draw_handler_add(draw, (), "WINDOW", "POST_PIXEL")


def unregister():
    for name in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if _on_change in handlers:
            handlers.remove(_on_change)
    if _before_save in bpy.app.handlers.save_pre:
        bpy.app.handlers.save_pre.remove(_before_save)
    if _state["handle"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_state["handle"], "WINDOW")
        _state["handle"] = None
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    _state["scheduled"] = False
