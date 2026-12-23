"""The game's own icons on the panel headers, in the theme's text colour.

The pictures are not part of the add-on: they are read from the user's export folder, where the FModel fork's Export
Shader Assets writes the `icons` of `data/shader_assets.json`. Each one is cropped, filled with the colour of the
theme's panel titles, and kept as a preview. Where the export has none, or Game Icons is off in the Preferences, the
panel's Blender icon is drawn.
"""

import json
import time
from pathlib import Path

import bpy
import bpy.utils.previews
import numpy as np

from ..core import prefs
from . import parts_list

SIZE = 64                       # pixels of the picture kept; Blender scales it to the header
SMALL = 32                      # pixels of the small picture Blender draws beside a label
WHITE = (0.9, 0.9, 0.9)         # when the theme's colour cannot be read
GLOW = 0.12                     # the glow's strength, taken off the whole picture
RETRY = 10.0                    # seconds before a missing picture is looked for again

_state = {"previews": None, "packages": None, "ids": {}, "missing": {}, "built": 0}


def packages():
    """{icon name: its path in the export, without the ending}, from the add-on's list."""
    if _state["packages"] is None:
        path = Path(__file__).resolve().parent.parent / "data" / "shader_assets.json"
        listed = json.loads(path.read_text(encoding="utf-8")).get("icons") or {}
        _state["packages"] = {package.rsplit("/", 1)[-1]: package for package in listed}
    return _state["packages"]


def text_colour(context):
    """The colour of the theme's panel titles, so the icons suit any theme."""
    try:
        return tuple(context.preferences.themes[0].user_interface.panel_title[:3])
    except (AttributeError, IndexError):
        return WHITE


def resized(alpha, size):
    """A square picture brought to size x size, each new pixel the mean of the area it covers."""
    count = alpha.shape[0]
    edges = np.linspace(0, count, size + 1)
    total = np.zeros((count + 1, count + 1))
    total[1:, 1:] = alpha.cumsum(0).cumsum(1)
    low = np.minimum(edges.astype(int), count - 1)
    part = edges - low
    rows = total[low] * (1 - part)[:, None] + total[low + 1] * part[:, None]
    both = rows[:, low] * (1 - part)[None] + rows[:, low + 1] * part[None]
    return np.clip(np.diff(np.diff(both, axis=0), axis=1) / (count / size) ** 2, 0, 1)


def cropped(alpha):
    """The drawn part of the picture, centred in a square with a thin empty border."""
    rows, columns = np.nonzero(alpha.max(1) > 0.05)[0], np.nonzero(alpha.max(0) > 0.05)[0]
    if not len(rows) or not len(columns):
        return None
    part = alpha[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]
    side = max(part.shape)
    side += 2 * max(1, side // 32)
    out = np.zeros((side, side))
    top, left = (side - part.shape[0]) // 2, (side - part.shape[1]) // 2
    out[top:top + part.shape[0], left:left + part.shape[1]] = part
    return out


def build(path, colour):
    """The icon id of the picture at `path` in `colour`, or 0 when it cannot be read."""
    previews = _state["previews"]
    _state["built"] += 1
    source_name = "source_%d" % _state["built"]
    source = previews.load(source_name, str(path), "IMAGE")
    try:
        width, height = source.image_size
        if not width or not height:
            return 0
        pixels = np.empty(width * height * 4, np.float32)
        source.image_pixels_float.foreach_get(pixels)
    finally:
        del previews[source_name]
    pixels = pixels.reshape(height, width, 4)
    # A preview's colour is already multiplied by its transparency, so the brightest channel of these white drawings is
    # the shape; darker parts of a drawing stay fainter, and the faint glow around some is left out.
    alpha = cropped(np.clip((pixels[..., :3].max(2) - GLOW) / (1 - GLOW), 0, 1))
    if alpha is None:
        return 0
    preview = previews.new("icon_%d" % _state["built"])
    for size, name in ((SIZE, "image"), (SMALL, "icon")):
        flat = np.empty((size, size, 4), np.float32)
        flat[..., 3] = resized(alpha, size)
        flat[..., :3] = flat[..., 3:] * np.float32(colour)
        setattr(preview, name + "_size", (size, size))
        getattr(preview, name + "_pixels_float").foreach_set(flat.ravel())
    return preview.icon_id


def icon_id(context, name):
    """The icon id of the game's icon `name`, or 0 when it is not to be shown or not in the export."""
    settings = prefs.get(context)
    if name is None or _state["previews"] is None or settings is None or not settings.game_icons:
        return 0
    root = parts_list.export_root(context.scene, settings.export_root_override)
    package = packages().get(name)
    if root is None or package is None:
        return 0
    colour = text_colour(context)
    key = (str(root), name, colour)
    found = _state["ids"].get(key)
    if found:
        return found
    now = time.monotonic()
    if now - _state["missing"].get(key, -RETRY) < RETRY:
        return 0
    path = root / (package + ".png")
    try:
        found = build(path, colour) if path.is_file() else 0
    except (OSError, RuntimeError, ValueError, KeyError):
        found = 0
    if found:
        _state["ids"][key] = found
    else:
        _state["missing"][key] = now
    return found


def draw(layout, context, name, fallback):
    """The game's icon `name`, or the Blender icon `fallback`."""
    found = icon_id(context, name)
    if found:
        layout.label(text="", icon_value=found)
    else:
        layout.label(text="", icon=fallback)


def register():
    _state["previews"] = bpy.utils.previews.new()


def unregister():
    if _state["previews"] is not None:
        bpy.utils.previews.remove(_state["previews"])
    _state.update(previews=None, packages=None, ids={}, missing={})
