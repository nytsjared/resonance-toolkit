"""Where the scene's origin lies in the game, for the sea's waves.

The sea reads its waves and shore map by position in the game's world. The scene's origin (the game position the first
chunk was centred on, centimetres) is written on every view layer as `ww_ocean_world_offset`, in metres, y mirrored:
(x / 100, -y / 100, z / 100). A scene without the value reads zero, which is the sea's own place.
"""

from . import map_space

NAME = "ww_ocean_world_offset"
LINE = "Sea wave offset set from the map origin."


def offset_of(origin):
    """The offset vector (metres) of a scene origin given in game centimetres."""
    x, y, z = (float(c) for c in (origin or (0.0, 0.0, 0.0)))
    return (x / 100.0, -y / 100.0, z / 100.0)


def write(scene, report=None):
    """Write the offset of the scene's origin on every view layer. Returns False when the scene has no origin."""
    origin = scene.get(map_space.ORIGIN_TAG)
    if origin is None:
        return False
    value = offset_of(origin)
    for layer in scene.view_layers:
        if tuple(layer.get(NAME, ())) != value:
            layer[NAME] = value
    if report is not None:
        report.note(LINE)
    return True


def clear(scene):
    """Take the value off every view layer."""
    for layer in scene.view_layers:
        if NAME in layer:
            del layer[NAME]
