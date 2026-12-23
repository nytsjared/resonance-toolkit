"""Units and axes: the game's space to Blender's, in one place.

The manifest is in the game engine's space: centimetres, X forward, Y right, Z up (a left-handed frame), with
rotations as quaternions [x, y, z, w]. Blender is right-handed with Z up. Flipping Y turns one into the other, and a
rotation follows the same mirror: the quaternion (x, y, z, w) becomes (x, -y, z, -w). That is a reflection through
the XZ plane, so it holds for whole placements as well as for attached parts. Lengths are scaled by the factor the
mesh import uses, so placements and meshes agree.

A scene keeps the game position its first chunk was centred on (`ORIGIN_TAG`, game cm) at Blender's origin, as the
game itself moves its world origin near the player: places (`position`, `transform`) are measured from it, directions
and offsets (`location`, `direction`) are not. `game_position` turns a Blender place back into the game's.

Pure Python, no Blender: Blender quaternions are returned as (w, x, y, z) tuples, ready for `mathutils.Quaternion`.
"""

import math

# The mesh import's default scale: game centimetres to Blender metres.
SCALE = 0.01
ORIGIN_TAG = "ww_map_origin"    # on a scene: the game position (cm) at Blender's origin

_origin = (0.0, 0.0, 0.0)        # the origin places are measured from now, game cm


def set_origin(value):
    """Measure places from `value` (game cm; None: the game's own origin) until set again."""
    global _origin
    _origin = tuple(float(c) for c in value) if value else (0.0, 0.0, 0.0)


def origin():
    return _origin


def position(value, scale=SCALE):
    """A game place [x, y, z] in cm -> its Blender place in metres, measured from the scene's origin."""
    return location((value[0] - _origin[0], value[1] - _origin[1], value[2] - _origin[2]), scale)


def game_position(value, origin_cm=None, scale=SCALE):
    """A Blender place (x, y, z) in metres -> the game place in cm, for a scene whose origin is `origin_cm`."""
    o = origin_cm or (0.0, 0.0, 0.0)
    return (value[0] / scale + o[0], -value[1] / scale + o[1], value[2] / scale + o[2])


def location(value, scale=SCALE):
    """A game position [x, y, z] in cm -> a Blender position (x, -y, z) in metres."""
    return (value[0] * scale, -value[1] * scale, value[2] * scale)


def direction(value):
    """A game direction [x, y, z] -> the same direction in Blender's axes, unscaled."""
    return (value[0], -value[1], value[2])


def rotation(value):
    """A game quaternion [x, y, z, w] -> a Blender quaternion (w, x, y, z), mirrored through the XZ plane."""
    x, y, z, w = value
    return (-w, x, -y, z)


def scale(value):
    """A game scale [x, y, z]: the same in Blender (negative values mirror, as in the game)."""
    return (value[0], value[1], value[2])


def rotator(pitch, yaw, roll):
    """Game Euler angles in degrees (pitch about Y, yaw about Z, roll about X) -> the game's quaternion [x, y, z, w],
    by the engine's own formula. Pass the result to `rotation` for Blender."""
    half = math.pi / 360.0
    sp, cp = math.sin(pitch * half), math.cos(pitch * half)
    sy, cy = math.sin(yaw * half), math.cos(yaw * half)
    sr, cr = math.sin(roll * half), math.cos(roll * half)
    return (cr * sp * sy - sr * cp * cy,
            -cr * sp * cy - sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy)


def transform(world, scale_factor=SCALE):
    """A manifest `world` block ({"location", "rotation", "scale"}) -> (location, rotation, scale) for Blender, the
    location measured from the scene's origin."""
    return (position(world["location"], scale_factor), rotation(world["rotation"]), scale(world["scale"]))
