"""The scene colour map: the game's top-down ground colour, stitched from its tiles into one picture.

The export holds the map as square tiles of 128 pixels, one per 504 m of ground, listed per chunk (`tiles_near`). The
scene's landscape materials read one picture, so the tiles of every chunk in the scene are laid side by side in one
picture, and `ww_colormap_window` on every view layer says where it sits:

    (1 / size along X, 1 / size along Y, X of the picture's top edge, Y of its left edge), game centimetres,

so the shader's u runs along game +Y and v along game -X: the picture's columns follow +Y and its rows, top to bottom,
follow -X, as in the tiles. The size along X is stored negative: the shader reads the picture upside down relative to the
window (v = 1 - v), so this puts the largest X at the top. A tile the export lacks is filled with neutral grey (the
colour map leaves the layer colour as it is).

Tile `key` k covers grid index k - 1 when k > 0 and k when k < 0 (no key 0); index i spans i * 504 m to (i + 1) * 504 m.
"""

import numpy
import bpy

from . import map_environment, map_space

NAME = "WW Landscape Colour Map"
WINDOW = "ww_colormap_window"
TILE = 128
NEUTRAL = (0.5, 0.5, 0.5, 1.0)


def grid_index(key):
    return key - 1 if key > 0 else key


def tiles_of(manifest):
    """[(grid X index, grid Y index, texture package)] the manifest lists as near its landscape."""
    found = []
    for block in (manifest.block("environment").get("colour_map") or ()):
        for tile in block.get("tiles_near") or ():
            if isinstance(tile.get("key"), list) and len(tile["key"]) == 2 and tile.get("texture"):
                found.append((grid_index(int(tile["key"][0])), grid_index(int(tile["key"][1])), tile["texture"]))
    return found


def tile_size_cm(manifest):
    for block in (manifest.block("environment").get("colour_map") or ()):
        return float(block.get("tile_size_m") or 504) * 100.0
    return 50400.0


def layout(tiles, size_cm):
    """The picture's layout for tiles [(x index, y index, package)]: (columns, rows, first X index, first Y index,
    window) or None. Window as the module text says."""
    if not tiles:
        return None
    xs, ys = [t[0] for t in tiles], [t[1] for t in tiles]
    x_min, y_min = min(xs), min(ys)
    rows, columns = max(xs) - x_min + 1, max(ys) - y_min + 1
    x_max_cm = (max(xs) + 1) * size_cm
    window = (-1.0 / (rows * size_cm), 1.0 / (columns * size_cm), x_max_cm, y_min * size_cm)
    return columns, rows, x_min, y_min, window


def _read(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"            # the values as stored
        width, height = image.size
        pixels = numpy.empty(width * height * 4, dtype=numpy.float32)
        image.pixels.foreach_get(pixels)
        return pixels.reshape(height, width, 4)
    finally:
        bpy.data.images.remove(image)


def build(tiles, manifest, export_root, size_cm):
    """(image, window, missing tile count) for the scene's tiles, or None without any."""
    found = layout(tiles, size_cm)
    if found is None:
        return None
    columns, rows, x_min, y_min, window = found
    whole = numpy.empty((rows * TILE, columns * TILE, 4), dtype=numpy.float32)
    whole[:] = NEUTRAL
    missing = 0
    for x, y, package in tiles:
        path = map_environment.texture_file(manifest, export_root, package)
        pixels = _read(path) if path is not None else None
        if pixels is None or pixels.shape[:2] != (TILE, TILE):
            missing += 1
            continue
        # Blender's rows run bottom up: the lowest X is the bottom row.
        row, column = (x - x_min) * TILE, (y - y_min) * TILE
        whole[row:row + TILE, column:column + TILE] = pixels
    old = bpy.data.images.get(NAME)
    if old is not None:
        old.name = NAME + "~old"
    image = bpy.data.images.new(NAME, columns * TILE, rows * TILE, alpha=True)
    # sRGB before the pixels: the byte picture keeps the stored values as they are, and changing the colour space of
    # a generated picture afterwards makes Blender generate it again (all black).
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "CHANNEL_PACKED"
    image.pixels.foreach_set(whole.ravel())
    image.update()
    image.pack()
    return image, window, missing


def write_window(scene, window):
    shift = scene.get(map_space.ORIGIN_TAG) or (0.0, 0.0, 0.0)      # the shader's place is measured from the scene origin
    moved = (window[0], window[1], window[2] - float(shift[0]), window[3] - float(shift[1]))
    for layer in scene.view_layers:
        layer[WINDOW] = tuple(float(v) for v in moved)
