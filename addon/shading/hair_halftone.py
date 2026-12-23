"""The dotted highlight on V2 hair (`UseHlaftoneHighlight` in the game's files; only one character turns it on).

The shader group takes the switch, the dot values and the camera size as inputs on `NG_Shader_Character_V2`. The game
material spells the switch and the colours with a typo, so the sockets (named in plain words) are filled from those keys
here instead of by the generic name match. A material without the switch keeps the group's off value, which adds nothing.
"""

from . import values
from ..core import camera_view

GROUP = "NG_Shader_Character_V2"
SWITCH = ("UseHalftoneHighlight", "UseHlaftoneHighlight")
SCALARS = (("Halftone Angle", "HalftoneAngle"), ("Halftone Scale", "HalftoneScale"),
           ("Halftone Zoffset", "HalftoneZOffset"), ("Halftone Size", "HalftoneSize"),
           ("Halftone Step", "HalftoneStep"), ("Halftone ColorOffset", "HalftoneColorOffset"))
COLOURS = (("Halftone Color 0", "HlaftoneColor0"), ("Halftone Color 1", "HlaftoneColor1"),
           ("Halftone Offset", "PosOffset"))
CAMERA = ("HalfFOV", "ViewSizeX", "ViewSizeY")
# The grid hangs from the head: a driver per axis copies the head bone's world position, and Head Found turns that on.
HEAD_POSITION, HEAD_FOUND = "Halftone Head Position", "Halftone Head Found"


def names():
    """Every input this module fills, so the generic match leaves them alone."""
    return {SWITCH[0]} | {s for s, _ in SCALARS} | {s for s, _ in COLOURS} | set(CAMERA) | {HEAD_POSITION, HEAD_FOUND}


def apply(ctx, node, material_json):
    """Write the switch, the dot values and the camera size onto the `NG_Shader_Character_V2` node. Returns True when on."""
    if SWITCH[0] not in node.inputs:
        return False
    on = bool(material_json.switches.get(SWITCH[1]))
    values.write(node.inputs[SWITCH[0]], on)
    if on:
        for socket_name, key in SCALARS:
            if socket_name in node.inputs and key in material_json.scalars:
                values.set_socket(node.inputs[socket_name], material_json.scalars[key])
        for socket_name, key in COLOURS:
            value = material_json.colors.get(key)
            if socket_name in node.inputs and value is not None:
                values.set_socket(node.inputs[socket_name], tuple(value)[:3] if socket_name.endswith("Offset") else value)
    scene = getattr(ctx, "scene", None)
    if scene is not None:
        width, height = camera_view.pixels(scene)
        fov = camera_view.half_fov(scene)
        for socket_name, value in (("HalfFOV", fov), ("ViewSizeX", float(width)), ("ViewSizeY", float(height))):
            if value is not None and socket_name in node.inputs and not node.inputs[socket_name].is_linked:
                node.inputs[socket_name].default_value = value
    return on


def bind_head(ctx):
    """Drive the head position of every material with the highlight on from the character's head bone (its head empty in
    a file from an earlier version).

    Runs after the modifier stage, which finds the head. Without one the group anchors at the object origin (Head
    Found off). Returns the number of materials bound."""
    from ..core import modifiers
    bone = modifiers.HEAD_BONE if getattr(ctx, "head_bone", False) and modifiers.head_rest(ctx.armature) else ""
    head = ctx.armature if bone else (getattr(ctx, "head_objects", None) or {}).get(modifiers.HEAD_ORIGIN)
    count = 0
    for material in (getattr(ctx, "materials", None) or {}).values():
        node = values.group_node(material, GROUP) if material is not None else None
        if node is None or HEAD_POSITION not in node.inputs or not node.inputs[SWITCH[0]].default_value:
            continue
        socket = node.inputs[HEAD_POSITION]
        socket.driver_remove("default_value")
        node.inputs[HEAD_FOUND].default_value = head is not None
        if head is None:
            continue
        for axis, transform in enumerate(("LOC_X", "LOC_Y", "LOC_Z")):
            driver = socket.driver_add("default_value", axis).driver
            driver.type = "AVERAGE"
            variable = driver.variables.new()
            variable.name = "head"
            variable.type = "TRANSFORMS"
            target = variable.targets[0]
            target.id = head
            target.bone_target = bone
            target.transform_type = transform
            target.transform_space = "WORLD_SPACE"
        count += 1
    return count
