"""Ray tracing for the water's refraction: the water shows the bed (and what lies behind it) only with EEVEE's ray
tracing on and the screen method. The switch turns that on when the scene has water, keeps the values it replaced on
the scene, and gives them back when it is turned off."""

import bpy

USE = "ww_map_water_refraction"
PREV_ON = "ww_prev_raytracing"
PREV_METHOD = "ww_prev_rt_method"
METHOD = "SCREEN"
GROUPS = ("NG_SceneWater", "NG_SceneOcean")
LINE = "Ray tracing turned on for water refraction."


def has_water():
    """True when a material that is in use holds one of the water shader groups."""
    for material in bpy.data.materials:
        tree = material.node_tree
        if tree is None or not material.users:
            continue
        for node in tree.nodes:
            if node.type == "GROUP" and node.node_tree is not None and node.node_tree.name.split(".")[0] in GROUPS:
                return True
    return False


def turn_on(scene):
    """Ray tracing on with the screen method, the earlier values kept (once) on the scene. Returns True when
    something changed."""
    eevee = getattr(scene, "eevee", None)
    if eevee is None:
        return False
    if PREV_ON not in scene:
        scene[PREV_ON] = bool(eevee.use_raytracing)
        scene[PREV_METHOD] = str(eevee.ray_tracing_method)
    changed = False
    if not eevee.use_raytracing:
        eevee.use_raytracing = True
        changed = True
    if eevee.ray_tracing_method != METHOD:
        eevee.ray_tracing_method = METHOD
        changed = True
    return changed


def turn_off(scene):
    """The values `turn_on` replaced, back on the scene. Returns True when there was something to give back."""
    eevee = getattr(scene, "eevee", None)
    if eevee is None or PREV_ON not in scene:
        return False
    eevee.use_raytracing = bool(scene[PREV_ON])
    if PREV_METHOD in scene:
        eevee.ray_tracing_method = str(scene[PREV_METHOD])
    for key in (PREV_ON, PREV_METHOD):
        if key in scene:
            del scene[key]
    return True


def apply(scene, report=None, water=None):
    """Follow the switch: on and there is water -> ray tracing on (one report line the first time); off -> restore."""
    if getattr(scene, USE, True):
        if (has_water() if water is None else water) and turn_on(scene) and report is not None:
            report.note(LINE)
    else:
        turn_off(scene)


def _changed(scene, _context):
    apply(scene)


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Water refraction (Ray Tracing)", default=True, update=_changed,
        description="Turn on ray tracing (screen method) so the water shows the bed and what lies behind it. Off: "
                    "the render settings it replaced come back. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, USE):
        delattr(bpy.types.Scene, USE)
