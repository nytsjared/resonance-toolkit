"""Viewport culling: how much of a map the viewport and a render draw.

Every placement is a point instanced by `GN_MapInstancer`, which can leave out the instances beyond a radius around
the camera. Foliage sits on objects of its own: a chunk's grass alone can be hundreds of thousands of instances, so the
viewport keeps only those near the camera and a render keeps one in N everywhere instead. Each foliage list keeps the
game's own cull distance where the game gives one (Game Cull Distances); the radius covers the rest. The other placements
(buildings, rocks, props) are kept within a larger radius in the viewport and all of them in a render.

Each point object carries the instancer twice: one copy shown only in the viewport, one used only in renders, each with
its own settings. Blender picks the right one for a render by itself, so nothing is changed while a render runs (a
change from the render's thread can crash Blender).
"""

import bpy

from ..core import modifiers

TAG = "ww_map_foliage"          # on a foliage point object
STATIC_TAG = "ww_map_static"    # on a point object of the other placements
CULL = "ww_map_foliage_cull"
RADIUS = "ww_map_foliage_radius"
KEEP = "ww_map_foliage_keep"
RENDER_CULL = "ww_map_foliage_render_cull"
RENDER_KEEP = "ww_map_foliage_render_keep"
STATIC_CULL = "ww_map_static_cull"
STATIC_RADIUS = "ww_map_static_radius"
USE_GAME_CULL = "ww_map_foliage_game_cull"
UNCULLED_TAG = "ww_map_unculled"      # on a point object that is never left out for distance (the same mark `map_instancing` writes)
GAME_CULL = "ww_map_cull_distance"    # on a foliage point object: the game's cull distance for its lists, in metres


def foliage_objects(scene):
    return [o for o in scene.objects if o.type == "MESH" and o.get(TAG)]


def static_objects(scene):
    return [o for o in scene.objects if o.type == "MESH" and o.get(STATIC_TAG)]


def settings(scene, render=False):
    """Foliage: (use distance cull, radius in metres, keep one in) for the viewport or for a render."""
    if render:
        return bool(getattr(scene, RENDER_CULL, False)), float(getattr(scene, RADIUS, 60.0)), \
            max(1, int(getattr(scene, RENDER_KEEP, 4)))
    return bool(getattr(scene, CULL, True)), float(getattr(scene, RADIUS, 60.0)), max(1, int(getattr(scene, KEEP, 1)))


def static_settings(scene, render=False):
    """The other placements: (use distance cull, radius in metres, keep one in); renders keep everything."""
    if render:
        return False, float(getattr(scene, STATIC_RADIUS, 400.0)), 1
    return bool(getattr(scene, STATIC_CULL, True)), float(getattr(scene, STATIC_RADIUS, 400.0)), 1


def instancer_modifiers(obj, render):
    """The object's instancer modifiers used in renders (`render`) or in the viewport. A point object made before the
    instancer was split has one modifier for both."""
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and (m.show_render if render else m.show_viewport)]


def _write(scene, objects, cull, radius, keep, render):
    for obj in objects:
        for modifier in instancer_modifiers(obj, render):
            ids = modifiers.input_identifiers(modifier.node_group)
            if "Keep One In" not in ids:
                continue
            own = float(obj.get(GAME_CULL, 0.0)) if getattr(scene, USE_GAME_CULL, True) else 0.0
            modifiers.set_input(modifier, ids["Use Distance Cull"], cull)
            modifiers.set_input(modifier, ids["Cull Radius"], own or radius)
            modifiers.set_input(modifier, ids["Keep One In"], keep)
            if scene.camera is not None:
                modifiers.set_input(modifier, ids["Camera"], scene.camera)
        obj.update_tag()


def apply_unculled(scene, objects):
    """Point objects of meshes larger than the distance cull: nothing of them is left out for distance."""
    for render in (True, False):
        _write(scene, objects, False, 400.0, 1, render)


def apply(scene, objects=None):
    """Write the render and the viewport settings, and the scene camera, into the foliage instancers (or `objects`).
    The viewport settings go last, so a point object with one instancer for both keeps the viewport's."""
    objects = objects if objects is not None else foliage_objects(scene)
    objects = [o for o in objects if not o.get(UNCULLED_TAG)]
    for render in (True, False):
        _write(scene, objects, *settings(scene, render), render)


def apply_static(scene, objects=None):
    """Write the render and the viewport settings into the instancers of the other placements (or `objects`)."""
    objects = objects if objects is not None else static_objects(scene)
    objects = [o for o in objects if not o.get(UNCULLED_TAG)]
    for render in (True, False):
        _write(scene, objects, *static_settings(scene, render), render)


def _changed(self, context):
    apply(self)


def _static_changed(self, context):
    apply_static(self)


def register():
    scene = bpy.types.Scene
    setattr(scene, CULL, bpy.props.BoolProperty(
        name="Cull in Viewport", default=True, update=_changed,
        description="Show only the foliage within the radius of the camera in the viewport. Blender-side control"))
    setattr(scene, RADIUS, bpy.props.FloatProperty(
        name="Radius", default=60.0, min=0.0, soft_max=500.0, subtype="DISTANCE", unit="LENGTH", update=_changed,
        description="Distance from the camera within which foliage is kept when culling, for the foliage the game "
                    "gives no distance of its own (or all of it with Game Cull Distances off). Blender-side control"))
    setattr(scene, USE_GAME_CULL, bpy.props.BoolProperty(
        name="Game Cull Distances", default=True, update=_changed,
        description="When culling, each foliage list keeps its game cull distance. Blender-side control"))
    setattr(scene, KEEP, bpy.props.IntProperty(
        name="Keep One In", default=1, min=1, soft_max=16, update=_changed,
        description="Show one foliage instance in this many in the viewport, the same ones every time. "
                    "Blender-side control"))
    setattr(scene, RENDER_CULL, bpy.props.BoolProperty(
        name="Cull in Renders", default=False, update=_changed,
        description="Keep only the foliage within the radius of the camera in renders. Blender-side control"))
    setattr(scene, RENDER_KEEP, bpy.props.IntProperty(
        name="Render Keep One In", default=4, min=1, soft_max=16, update=_changed,
        description="Render one foliage instance in this many, the same ones every time. Blender-side control"))
    setattr(scene, STATIC_CULL, bpy.props.BoolProperty(
        name="Cull Placements in Viewport", default=True, update=_static_changed,
        description="Show only the buildings, rocks and props within the radius of the camera in the viewport; "
                    "renders show all of them. Blender-side control"))
    setattr(scene, STATIC_RADIUS, bpy.props.FloatProperty(
        name="Placement Radius", default=400.0, min=0.0, soft_max=5000.0, subtype="DISTANCE", unit="LENGTH",
        update=_static_changed,
        description="Distance from the camera within which buildings, rocks and props are kept in the viewport. "
                    "Blender-side control"))


def unregister():
    for name in (CULL, RADIUS, KEEP, RENDER_CULL, RENDER_KEEP, STATIC_CULL, STATIC_RADIUS, USE_GAME_CULL):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
