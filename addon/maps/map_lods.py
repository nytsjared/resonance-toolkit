"""Levels of detail: lighter meshes further from the camera, by the game's own rule.

Each static mesh lists, per level, the screen size below which the next lighter level takes over, and the radius of
its bounding sphere. A placement's screen size is the camera's magnification × its radius × its largest scale /
its distance from the camera. A mesh may also give a screen size below which it is left out. `GN_MapInstancer` applies
both; the add-on imports the lighter levels beside each mesh and writes the sizes onto every point. The instancer reads
the camera's magnification from the camera itself (Screen Factor 0); a scene that holds the earlier instancer, which
cannot, gets a driver on Screen Factor that follows the scene camera instead.

Distances, the cull and the levels are measured from the scene camera, so the instancers always read the scene's
current camera (a handler follows a camera change), and an import into a scene with no camera makes one: at the 3D
view's current view, else looking at the chunk.
"""

import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from ..core import json_read, modifiers
from . import map_foliage

MAX_LODS = 4                    # the instancer reads the switch sizes of levels 1 to 3
SUFFIX = "_L%d"                 # a lighter level's object: the mesh object's name + this
USE = "ww_map_lod"
USE_CULL = "ww_map_lod_cull"
BIAS = "ww_map_lod_bias"
RENDER_FULL = "ww_map_lod_render_full"
DISTANCE_SCALE = "ww_map_lod_distance_scale"   # scene: the game's level-of-detail distance scale (below 1: later)
NONE = (1, (0.0, 0.0, 0.0), 0.0, 0.0)  # (levels, switch sizes of levels 1-3, radius in metres, cull size)
FACTOR_INPUT = "Screen Factor"


def static_mesh(data):
    """The StaticMesh export in a mesh package's JSON, or None."""
    for item in data if isinstance(data, list) else (data,):
        if isinstance(item, dict) and item.get("Type") == "StaticMesh":
            return item
    return None


def mesh_lods(entry, export_root, levels=None, first=0):
    """(levels, (switch size of level 1, 2, 3), bounding radius in metres, cull size) for a manifest mesh; `NONE` when
    its JSON is missing. `levels` caps the levels counted (the ones imported); the switch sizes never grow from one
    level to the next, so the lightest level the instancer picks is the one the game draws. `first` is the game level
    the first imported object is (the far ring starts its real meshes at a lighter one): switch k is then the game's
    switch into level `first + k + 1`."""
    package = entry.get("package")
    if not package:
        return NONE
    path = export_root / (json_read.clean_texture_path(package) + ".json")
    if not path.is_file():
        return NONE
    try:
        mesh = static_mesh(json_read.load(path))
    except (OSError, ValueError):
        return NONE
    if mesh is None:
        return NONE
    render = mesh.get("RenderData") or {}
    properties = mesh.get("Properties") or {}
    bounds = properties.get("ExtendedBounds") or render.get("Bounds") or {}
    radius = float(bounds.get("SphereRadius") or 0.0) * 0.01
    cull = float(properties.get("ScreenSizeCullRatio") or 0.0)
    sizes = [float(s or 0.0) for s in render.get("ScreenSize") or ()]
    count = min(int(entry.get("lod_count") or 1), len(render.get("LODs") or ()) or 1, len(sizes) or 1, MAX_LODS)
    first = max(0, min(int(first or 0), count - 1))
    count -= first
    if levels is not None:
        count = min(count, levels)
    switch, last = [0.0, 0.0, 0.0], sizes[first] if sizes else 0.0
    for k in range(1, count):
        last = min(sizes[k + first], last)
        switch[k - 1] = last
    return count, tuple(switch), radius, cull


def lod_name(name, level):
    return name + SUFFIX % level


FAR_TAG = "ww_map_far_points"      # on a far-ring point object


def instancer_objects(scene):
    return (map_foliage.foliage_objects(scene) + map_foliage.static_objects(scene)
            + [o for o in scene.objects if o.type == "MESH" and o.get(FAR_TAG)])


def settings(scene, render=False):
    """(use LOD, use the small-object cull, LOD bias) for the viewport or for a render. The bias is the scene's
    Detail Bias over the game's distance scale: the game keeps a level until the screen size over its scale falls
    below the switch size."""
    use = bool(getattr(scene, USE, True))
    bias = float(getattr(scene, BIAS, 1.0)) / max(float(scene.get(DISTANCE_SCALE, 1.0)), 0.01)
    if render and getattr(scene, RENDER_FULL, False):
        return False, bool(getattr(scene, USE_CULL, True)), bias
    return use, bool(getattr(scene, USE_CULL, True)), bias


def apply(scene, objects=None):
    """Write the LOD settings into the render and the viewport instancers of the map (or `objects`); the viewport's
    last, for a point object with one instancer for both."""
    objects = objects if objects is not None else instancer_objects(scene)
    for render in (True, False):
        use, cull, bias = settings(scene, render)
        for obj in objects:
            for modifier in map_foliage.instancer_modifiers(obj, render):
                ids = modifiers.input_identifiers(modifier.node_group)
                if "Use LOD" not in ids:
                    continue
                modifiers.set_input(modifier, ids["Use LOD"], use)
                modifiers.set_input(modifier, ids["Use Small Object Cull"], cull)
                modifiers.set_input(modifier, ids["LOD Bias"], bias)
    for obj in objects:
        obj.update_tag()


# The camera's magnification, the larger of its two projection scales: 2 × focal length / sensor size on the fitted
# side, times the frame's long side over its short side on the other. Sensor fit: 0 auto (the longer side), 1
# horizontal, 2 vertical.
FACTOR = ("2 * lens / (height if fit == 2 else width) * "
          "(max(x, y) / min(x, y) if fit == 0 else (max(1, x / y) if fit == 1 else max(1, y / x)))")
_VARIABLES = (("lens", "camera.data.lens"), ("width", "camera.data.sensor_width"),
              ("height", "camera.data.sensor_height"), ("fit", "camera.data.sensor_fit"),
              ("x", "render.resolution_x"), ("y", "render.resolution_y"))


def factor_path(modifier, ids=None):
    """The data path of the modifier's Screen Factor value, from its object, or None."""
    ids = ids if ids is not None else modifiers.input_identifiers(modifier.node_group)
    return modifiers.input_path(modifier, ids[FACTOR_INPUT]) if FACTOR_INPUT in ids else None


def drive_factor(obj, scene):
    """A driver on the instancer's Screen Factor that follows `scene`'s camera and frame size."""
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None:
            continue
        ids = modifiers.input_identifiers(modifier.node_group)
        if FACTOR_INPUT not in ids:
            continue
        path = factor_path(modifier, ids)
        if path is None:
            continue
        obj.driver_remove(path)
        driver = obj.driver_add(path).driver
        driver.type = "SCRIPTED"
        for name, data_path in _VARIABLES:
            variable = driver.variables.new()
            variable.name = name
            variable.type = "SINGLE_PROP"
            variable.targets[0].id_type = "SCENE"
            variable.targets[0].id = scene
            variable.targets[0].data_path = data_path
        driver.expression = FACTOR


def reads_camera(group):
    """True when the instancer works out the camera's magnification itself (its Screen Factor defaults to 0)."""
    for item in group.interface.items_tree:
        if getattr(item, "in_out", None) == "INPUT" and item.name == FACTOR_INPUT:
            return float(getattr(item, "default_value", 1.0)) <= 0.0
    return False


def follow_camera(obj, scene):
    """Make the instancer follow `scene`'s camera: Screen Factor 0 and no driver where the instancer reads the camera
    itself, else the driver. Returns the number of drivers removed."""
    removed = 0
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None:
            continue
        ids = modifiers.input_identifiers(modifier.node_group)
        if FACTOR_INPUT not in ids:
            continue
        if not reads_camera(modifier.node_group):
            drive_factor(obj, scene)
            continue
        path = factor_path(modifier, ids)
        if obj.animation_data is not None and obj.animation_data.drivers.find(path) is not None:
            obj.driver_remove(path)
            removed += 1
        modifiers.set_input(modifier, ids[FACTOR_INPUT], 0.0)
    return removed


CAMERA_NAME = "Map Camera"


def make_camera(scene, context=None, objects=()):
    """A camera for a scene that has none, made the scene camera: at the 3D view's current view when `context` has
    one, else above the centre of `objects`' points looking at it. Returns the camera, or None when the scene had one."""
    if scene.camera is not None:
        return None
    camera = bpy.data.objects.new(CAMERA_NAME, bpy.data.cameras.new(CAMERA_NAME))
    camera.data.clip_end = 20000.0
    scene.collection.objects.link(camera)
    scene.camera = camera
    space = getattr(context, "space_data", None) if context is not None else None
    view = getattr(space, "region_3d", None) if getattr(space, "type", "") == "VIEW_3D" else None
    if view is not None:
        camera.matrix_world = view.view_matrix.inverted()
        camera.data.lens = space.lens
        return camera
    total, count = Vector(), 0
    for obj in objects:
        n = len(obj.data.vertices)
        if not n:
            continue
        coords = [0.0] * (3 * n)
        obj.data.vertices.foreach_get("co", coords)
        total += Vector((sum(coords[0::3]), sum(coords[1::3]), sum(coords[2::3])))  # point objects sit at the origin
        count += n
    centre = total / count if count else Vector()
    camera.location = centre + Vector((0.0, -150.0, 80.0))
    camera.rotation_euler = (centre - camera.location).to_track_quat("-Z", "Y").to_euler()
    return camera


def sync_camera(scene):
    """Point every map instancer of `scene` at the scene camera where it reads another. Returns how many changed."""
    changed = 0
    for obj in instancer_objects(scene):
        for modifier in obj.modifiers:
            if modifier.type != "NODES" or modifier.node_group is None:
                continue
            ids = modifiers.input_identifiers(modifier.node_group)
            if "Camera" in ids and modifiers.get_input(modifier, ids["Camera"]) != scene.camera:
                modifiers.set_input(modifier, ids["Camera"], scene.camera)
                obj.update_tag()
                changed += 1
    return changed


_cameras = {}                   # scene name -> the camera the instancers were last pointed at


@persistent
def _on_update(scene, _depsgraph=None):
    """A camera change reaches the instancers (cheap: compares one pointer per scene before looking further)."""
    if _cameras.get(scene.name, False) is scene.camera:
        return
    _cameras[scene.name] = scene.camera
    sync_camera(scene)


@persistent
def _on_load(_dummy=None):
    _cameras.clear()
    for scene in bpy.data.scenes:
        for obj in instancer_objects(scene):
            follow_camera(obj, scene)
        sync_camera(scene)


def _changed(self, context):
    apply(self)


def register():
    scene = bpy.types.Scene
    setattr(scene, USE, bpy.props.BoolProperty(
        name="Levels of Detail", default=True, update=_changed,
        description="Draw lighter meshes further from the camera, at the distances the game switches them. "
                    "Blender-side control"))
    setattr(scene, USE_CULL, bpy.props.BoolProperty(
        name="Small Object Cull", default=True, update=_changed,
        description="Leave out meshes once they are as small on screen as the game leaves them out. "
                    "Blender-side control"))
    setattr(scene, BIAS, bpy.props.FloatProperty(
        name="Detail Bias", default=1.0, min=0.0, soft_max=4.0, update=_changed,
        description="Keeps detailed meshes further out above 1, switches sooner below 1. Blender-side control"))
    setattr(scene, RENDER_FULL, bpy.props.BoolProperty(
        name="Full Detail in Renders", default=False, update=_changed,
        description="Render every mesh at its most detailed level, however far away. Blender-side control"))
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)
    if _on_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_update)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    for name in (USE, USE_CULL, BIAS, RENDER_FULL):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
