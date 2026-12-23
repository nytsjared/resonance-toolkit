"""The landscape's data pictures: one texel per landscape vertex, over every landscape component in the scene.

The ground material finds everything it needs about the landscape from a world position, so the import writes the
per-component data into six pictures that share one grid (one texel per vertex, the vertex spacing of the landscape):

* `Weights A` (layers 2 to 5), `Weights B` (6 to 9), `Weights C` (10 to 12): each component's weightmap channels,
  found through its layer allocations. Layer 1 needs no channel: its weight is always 1.
* `Index Map`: which layers are painted, the component's index map read at the texel that holds the vertex. A
  component without an index map (one paint layer) gets that layer's slot in the first channel.
* `Heightmap Normal`: the surface normal worked out from the heights across the whole grid (so neighbouring
  components meet), stored in the blue and alpha channels as the game's heightmap does.
* `Height Atlas`: the height in game centimetres (a float picture).

Image row 0 is the lowest game Y. The pictures are generated and packed, so they travel with the saved .blend.
`ww_landscape_origin` and `ww_landscape_grid` on every view layer say where the grid sits.

A place can stack several landscapes (a cliff top above the valley floor, two at the same height over one footprint),
and landscapes can have different vertex spacings. One picture cannot hold two values for one place, so the components
are split into grids (`grids`): one per spacing, height and turn of the landscape, and a further one wherever a
landscape's components would cover another's. The grid with the most components keeps the plain names; every other
grid has its own pictures (`WW Landscape <n> Weights A`, ...) and view layer values (`ww_landscape_origin_<n>`, ...),
and its ground materials read those.
"""

import re
from types import SimpleNamespace

import bpy
import numpy

from . import map_landscape, map_space

PREFIX = "WW Landscape "
NAMES = ("Weights A", "Weights B", "Weights C", "Index Map", "Heightmap Normal", "Height Atlas")
ORIGIN, GRID = "ww_landscape_origin", "ww_landscape_grid"
MAIN_GRID = "ww_landscape_main_grid"            # on the scene: which grid keeps the plain names
LAYER_NAME = re.compile(r"Layer(\d+)_LayerInfo$")
LAST_LAYER = 12


# ------------------------------------------------------------------- reading the components

def layer_number(layer_info):
    """The n of a `LayerN_LayerInfo` name, or None (the visibility layer and anything else)."""
    found = LAYER_NAME.search(str(layer_info or ""))
    return int(found.group(1)) if found else None


def paint_layers(entry):
    """The paint layer numbers one component allocates (layer 1 included when it is listed)."""
    found = {layer_number(a.get("layer_info")) for a in entry.get("weightmap_layer_allocations") or ()}
    slot = _slot(entry)
    for name in (slot or {}).get("terrain_layers") or ():
        match = re.fullmatch(r"Layer(\d+)", str(name))
        if match:
            found.add(int(match.group(1)))
    found.discard(None)
    return found


def _slot(entry):
    slots = entry.get("material_slots") or []
    lod0 = (entry.get("lod_to_material") or [0])[0]
    slot = slots[lod0] if 0 <= lod0 < len(slots) else None
    return slot if isinstance(slot, dict) else None


def root_of(entry):
    """The package of the component's root material (its LOD0 slot), or None."""
    return (_slot(entry) or {}).get("root_material") or None


def _array(found):
    width, height, channels, _depth, rows = found
    return numpy.asarray(rows, dtype=numpy.int64).reshape(height, width, channels)


def _span(entry):
    quads = int(entry["component_size_quads"])
    sub, count = int(entry["subsection_size_quads"]), int(entry["num_subsections"])
    along = numpy.arange(quads + 1)
    return quads, along, numpy.minimum(along // sub, count - 1), (sub + 1) * count


def _texels(entry, found, bias_key, default_bias):
    """The rows and columns of a component's vertices in a picture laid out like the heightmap."""
    _quads, along, shift, _span_size = _span(entry)
    width, height = found[0], found[1]
    bias = entry.get(bias_key) or default_bias
    ox, oy = int(round(bias["Z"] * width)), int(round(bias["W"] * height))
    return oy + along + shift, ox + along + shift


def component_heights(entry, images):
    """Height above the world origin in game centimetres, an array [y, x], or None when the heightmap is missing."""
    found = images.get(entry.get("heightmap_file") or "")
    if found is None:
        return None
    rows, columns = _texels(entry, found, "heightmap_scale_bias", {"Z": 0.0, "W": 0.0})
    grey = _array(found)[:, :, 0].astype(numpy.float64)
    scale_z = float(entry["world"]["scale"][2])
    return float(entry["world"]["location"][2]) + (grey[numpy.ix_(rows, columns)] - 32768.0) / 128.0 * scale_z


def component_weights(entry, images):
    """{layer number: weights 0..255 as an array [y, x]} for the component's allocated paint layers."""
    files = entry.get("weightmap_files") or []
    found_weights = {}
    for allocation in entry.get("weightmap_layer_allocations") or ():
        n = layer_number(allocation.get("layer_info"))
        index = allocation.get("texture_index")
        if n is None or n < 2 or n > LAST_LAYER or index is None or not 0 <= index < len(files):
            continue
        found = images.get(files[index])
        if found is None:
            continue
        rows, columns = _texels(entry, found, "weightmap_scale_bias", {"Z": 0.0, "W": 0.0})
        top = 65535.0 if found[3] == 16 else 255.0
        data = _array(found)[:, :, min(int(allocation.get("channel", 0)), found[2] - 1)]
        found_weights[n] = numpy.rint(data[numpy.ix_(rows, columns)] / top * 255.0).astype(numpy.uint8)
    return found_weights


def component_index(entry, images):
    """The index map read at each vertex, an array [y, x, 4] of bytes, or None when the component has none."""
    found = images.get(entry.get("indexmap_file") or "")
    if found is None:
        return None
    _quads, along, shift, span_size = _span(entry)
    width, height = found[0], found[1]
    # The vertex's weightmap position (x + 0.5 + subsection) scaled to the index map's texels, rounded down.
    columns = numpy.minimum(((along + shift + 0.5) / span_size * width).astype(int), width - 1)
    rows = numpy.minimum(((along + shift + 0.5) / span_size * height).astype(int), height - 1)
    data = _array(found)
    if data.shape[2] < 4:
        data = numpy.concatenate([data, numpy.zeros(data.shape[:2] + (4 - data.shape[2],), dtype=data.dtype)], axis=2)
    top = 65535.0 if found[3] == 16 else 255.0
    return numpy.rint(data[numpy.ix_(rows, columns)][:, :, :4] / top * 255.0).astype(numpy.uint8)


# ------------------------------------------------------------------- the grid

def spacing_of(entry):
    scale = entry["world"]["scale"]
    return (round(float(scale[0]), 3), round(float(scale[1]), 3))


def main_spacing(entries):
    """The vertex spacing most components share, and the components that do not (left out of the grid)."""
    counts = {}
    for entry in entries:
        counts[spacing_of(entry)] = counts.get(spacing_of(entry), 0) + 1
    if not counts:
        return None, []
    best = max(sorted(counts), key=lambda key: counts[key])
    return best, [e for e in entries if spacing_of(e) != best]


def grid_key(entry):
    """What components of one grid share: vertex spacing, height scale, the landscape's height and turn."""
    world = entry["world"]
    return (spacing_of(entry), round(float(world["scale"][2]), 3), round(float(world["location"][2])),
            tuple(round(float(q), 4) for q in world["rotation"]))


def _owner(entry):
    """The landscape part a component belongs to (its streaming proxy): kept together in one grid."""
    return str(entry.get("actor") or entry.get("parent") or entry.get("id"))


def _covers(a, b):
    """Whether two components' quads cover a common place (a shared edge does not count)."""
    (ax, ay), aq = vertex_cell(a), int(a["component_size_quads"])
    (bx, by), bq = vertex_cell(b), int(b["component_size_quads"])
    return ax < bx + bq and bx < ax + aq and ay < by + bq and by < ay + aq


def grids(entries, main=None):
    """The components split into grids: [(label, identity, [entries])], the main grid first with label "".

    `main` is the identity the scene kept for its main grid; when that grid is still there it stays the main one, so
    adding a chunk does not rename the pictures the ground materials read. Otherwise the grid with the most components
    is the main one. The others are labelled "2", "3", ... in a fixed order."""
    by_key = {}
    for entry in entries:
        by_key.setdefault(grid_key(entry), {}).setdefault(_owner(entry), []).append(entry)
    found = []
    for key in sorted(by_key, key=repr):
        parts = []                                      # [[entries], ...] of one key, none covering another
        for owner in sorted(by_key[key]):
            members = by_key[key][owner]
            for part in parts:
                if not any(_covers(a, b) for a in members for b in part):
                    part.extend(members)
                    break
            else:
                parts.append(list(members))
        for n, part in enumerate(parts):
            found.append(("%r#%d" % (key, n), part))
    if not found:
        return []
    identities = [identity for identity, _part in found]
    if main not in identities:
        main = max(found, key=lambda item: len(item[1]))[0]
    out = [("", main, dict(found)[main])]
    number = 2
    for identity, part in found:
        if identity != main:
            out.append((str(number), identity, part))
            number += 1
    return out


def picture_name(label, name):
    return PREFIX + ("%s %s" % (label, name) if label else name)


def value_name(label, base):
    """The view layer value of a grid: `base` for the main grid, `base_<label>` for another."""
    return "%s_%s" % (base, label) if label else base


def vertex_cell(entry):
    """The component's first vertex as whole vertices of the grid: (x, y)."""
    location, scale = entry["world"]["location"], entry["world"]["scale"]
    return int(round(location[0] / scale[0])), int(round(location[1] / scale[1]))


def heightmap_normals(z_cm, spacing):
    """The surface normal at each vertex of the height grid [y, x] (NaN where there is no height), as bytes
    [y, x, 2]: the blue and alpha channels, `round(127.5 * (n + 1))`. Each quad adds the normals of its two triangles to
    its corners (the diagonal corners get both); a quad needs all four heights."""
    dx, dy = spacing
    height, width = z_cm.shape
    sums = numpy.zeros((height, width, 3))
    if height < 2 or width < 2:
        return numpy.full((height, width, 2), 128, dtype=numpy.uint8)
    z00, z10 = z_cm[:-1, :-1], z_cm[:-1, 1:]
    z01, z11 = z_cm[1:, :-1], z_cm[1:, 1:]
    valid = numpy.isfinite(z00 + z10 + z01 + z11)
    zero, ones = numpy.zeros_like(z00), numpy.ones_like(z00)

    def unit_cross(first, second):
        normal = numpy.cross(numpy.stack(first, axis=-1), numpy.stack(second, axis=-1))
        length = numpy.linalg.norm(normal, axis=-1, keepdims=True)
        return numpy.where(length > 0, normal / numpy.where(length > 0, length, 1.0), 0.0)

    with numpy.errstate(invalid="ignore"):
        # Triangle 00-10-11: (V00 - V10) x (V10 - V11); triangle 11-01-00: (V11 - V01) x (V01 - V00).
        f1 = unit_cross((-dx * ones, zero, z00 - z10), (zero, -dy * ones, z10 - z11))
        f2 = unit_cross((dx * ones, zero, z11 - z01), (zero, dy * ones, z01 - z00))
    f1 = numpy.where(valid[..., None], f1, 0.0)
    f2 = numpy.where(valid[..., None], f2, 0.0)
    both = f1 + f2
    sums[:-1, :-1] += both
    sums[1:, 1:] += both
    sums[:-1, 1:] += f1
    sums[1:, :-1] += f2
    length = numpy.linalg.norm(sums, axis=-1, keepdims=True)
    unit = numpy.where(length > 0, sums / numpy.where(length > 0, length, 1.0), numpy.array([0.0, 0.0, 1.0]))
    return numpy.rint(127.5 * (unit[:, :, :2] + 1.0)).astype(numpy.uint8)


def build_arrays(entries, images):
    """The grid and its data for the landscape components `entries`, or None when none has a heightmap.

    Returns a namespace: `origin` (game cm of texel (0, 0)), `spacing`, `width`, `height`, `weights` [y, x, 11]
    (layers 2 to 12), `index` [y, x, 4], `normal` [y, x, 2], `z` [y, x] (cm, 0 where no component reaches),
    `covered` (components placed), `left_out` (components of another spacing or without heights)."""
    spacing, other = main_spacing(entries)
    if spacing is None:
        return None
    chosen = [e for e in entries if spacing_of(e) == spacing]
    cells = {id(e): vertex_cell(e) for e in chosen}
    placed = []
    for entry in chosen:
        heights = component_heights(entry, images)
        if heights is not None:
            placed.append((entry, heights))
    left_out = len(other) + (len(chosen) - len(placed))
    if not placed:
        return None
    first_x = min(cells[id(e)][0] for e, _h in placed)
    first_y = min(cells[id(e)][1] for e, _h in placed)
    width = max(cells[id(e)][0] + int(e["component_size_quads"]) + 1 for e, _h in placed) - first_x
    height = max(cells[id(e)][1] + int(e["component_size_quads"]) + 1 for e, _h in placed) - first_y
    z = numpy.full((height, width), numpy.nan)
    weights = numpy.zeros((height, width, LAST_LAYER - 1), dtype=numpy.uint8)
    index = numpy.zeros((height, width, 4), dtype=numpy.uint8)
    for entry, heights in placed:
        x0, y0 = cells[id(entry)][0] - first_x, cells[id(entry)][1] - first_y
        side = int(entry["component_size_quads"]) + 1
        window = (slice(y0, y0 + side), slice(x0, x0 + side))
        z[window] = heights
        found = component_weights(entry, images)
        for n, data in found.items():
            weights[window + (n - 2,)] = data
        mapped = component_index(entry, images)
        if mapped is not None:
            index[window] = mapped
        else:
            # One paint layer: its weight is 1 and the index map holds its slot (layer - 1) first.
            layers = sorted(n for n in paint_layers(entry) if 1 <= n <= LAST_LAYER)
            layer = layers[0] if layers else 1
            if layer >= 2:
                weights[window + (layer - 2,)] = 255
            index[window] = numpy.array([layer - 1, 0, 0, 0], dtype=numpy.uint8)
    normal = heightmap_normals(z, spacing)
    return SimpleNamespace(
        origin=(min(float(e["world"]["location"][0]) for e, _h in placed),
                min(float(e["world"]["location"][1]) for e, _h in placed)), spacing=spacing, width=width, height=height,
        weights=weights, index=index, normal=normal, z=numpy.nan_to_num(z, nan=0.0), covered=len(placed),
        left_out=left_out)


# ------------------------------------------------------------------- pictures

def _flat(data, float_buffer):
    data = numpy.asarray(data)
    return data.astype(numpy.float32).ravel() if float_buffer else (data.astype(numpy.float32) / 255.0).ravel()


def make_image(name, width, height, data, float_buffer=False):
    """A packed generated picture of `data` [y, x, 4] (bytes, or floats for `float_buffer`), image data not colour."""
    old = bpy.data.images.get(name)
    if old is not None:
        old.name = name + "~old"
    image = bpy.data.images.new(name, width, height, alpha=True, float_buffer=float_buffer, is_data=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    image.pixels.foreach_set(_flat(data, float_buffer))
    image.update()
    image.pack()
    return image


def _four(parts, width, height, fill=0):
    out = numpy.full((height, width, 4), fill, dtype=numpy.uint8)
    for n in range(parts.shape[2]):
        out[:, :, n] = parts[:, :, n]
    return out


def make_images(arrays, label=""):
    """{picture name: image} for the six pictures of a grid (replacing the scene's older ones)."""
    w, h = arrays.width, arrays.height
    weights = arrays.weights
    a = _four(weights[:, :, 0:4], w, h)
    b = _four(weights[:, :, 4:8], w, h)
    c = _four(weights[:, :, 8:11], w, h)
    normal = numpy.zeros((h, w, 4), dtype=numpy.uint8)
    normal[:, :, 2], normal[:, :, 3] = arrays.normal[:, :, 0], arrays.normal[:, :, 1]
    height = numpy.zeros((h, w, 4), dtype=numpy.float32)
    height[:, :, 0], height[:, :, 3] = arrays.z, 1.0
    made = {
        "Weights A": make_image(picture_name(label, "Weights A"), w, h, a),
        "Weights B": make_image(picture_name(label, "Weights B"), w, h, b),
        "Weights C": make_image(picture_name(label, "Weights C"), w, h, c),
        "Index Map": make_image(picture_name(label, "Index Map"), w, h, arrays.index),
        "Heightmap Normal": make_image(picture_name(label, "Heightmap Normal"), w, h, normal),
        "Height Atlas": make_image(picture_name(label, "Height Atlas"), w, h, height, float_buffer=True),
    }
    return made


def write_attributes(scene, arrays, label=""):
    """Where the grid sits, on every view layer of the scene."""
    shift = scene.get(map_space.ORIGIN_TAG) or (0.0, 0.0, 0.0)      # the shader's place is measured from the scene origin
    for layer in scene.view_layers:
        layer[value_name(label, ORIGIN)] = (float(arrays.origin[0]) - float(shift[0]), float(arrays.origin[1]) - float(shift[1]), 0.0, 1.0)
        layer[value_name(label, GRID)] = (float(arrays.spacing[0]), float(arrays.spacing[1]), float(arrays.width), float(arrays.height))


OLD_NAME = re.compile(r"~old(\.\d+)?$")      # `~old`, or Blender's `~old.001` when an earlier one was still there


def clear_old():
    """Remove the pictures an earlier build left unused (renamed `~old` when a new one took their name)."""
    for image in list(bpy.data.images):
        if image.name.startswith(PREFIX) and OLD_NAME.search(image.name) and image.users == 0:
            bpy.data.images.remove(image)


def entries_of(manifests):
    """The near landscape components of some manifests, each id once."""
    seen, found = set(), []
    for manifest in manifests:
        for entry in map_landscape.near_components(manifest):
            key = str(entry.get("id"))
            if key not in seen:
                seen.add(key)
                found.append(entry)
    return found
