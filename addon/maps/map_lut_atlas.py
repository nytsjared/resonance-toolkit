"""The colour-table pictures of the map's bushes: one picture per colour table, built by Essentials > Shader assets.

A bush leaf takes its colour from a small table with one row of colours per placement. The game keeps the tables as
texture arrays; Essentials > Shader assets writes each as one picture (`<array>_LutAtlas.png`, every layer in a grid cell
with one repeated row above and below it) and a small file beside it (`<array>_LutAtlas.json`) that names the grid.
This module reads that pair from the user's export and gives it to the template: the picture on the two table image
nodes (linear, extended: the cells carry their own padding) and the grid on the three value nodes.

A row's `map.lut_atlas`:

    {"images": [image node, ...], "parameter": the material's table texture parameter,
     "columns": value node, "rows": value node, "count": value node}

A row's `map.clip_value_node` names a value node that takes the material's own alpha clip value (`clip_value`).

Everything here works on plain objects (a material's `node_tree.nodes`, a values record with `textures` and `chain`),
and the picture loader is passed in, so it is tested without Blender.
"""

from pathlib import Path

from ..core import json_read

SUFFIX = "_LutAtlas"
FORMAT = "wuwa.lut_atlas"
LAYER_HEIGHT = 6                  # the rows of one table layer the template's coordinates are built for
PAD_ROWS = 1                      # repeated rows above and below each layer
DEFAULT_CLIP = 0.3333             # the template's clip value when the material gives none

OK, MISSING, UNUSABLE, UNNAMED = "ok", "missing", "unusable", "unnamed"


def atlas_package(texture):
    """The package path of the picture built for a table texture."""
    return json_read.clean_texture_path(texture) + SUFFIX


def atlas_file(export_root, texture):
    """The table's picture in the export, or None."""
    path = Path(export_root) / (atlas_package(texture) + ".png")
    return path if path.is_file() else None


def read_layout(path):
    """(layout, reason) of the picture's sidecar: layout {columns, rows, layers, srgb}, or None and why not."""
    sidecar = Path(path).with_suffix(".json")
    data = json_read.load(sidecar) if sidecar.is_file() else None
    if not isinstance(data, dict):
        return None, "its description file is missing"
    if data.get("format") != FORMAT:
        return None, "its description file is not a colour table description"
    try:
        columns, rows, layers = int(data["columns"]), int(data["rows"]), int(data["layers"])
        height, pad = int(data["layerHeight"]), int(data["padRows"])
    except (KeyError, TypeError, ValueError):
        return None, "its description file lacks the grid"
    if (height, pad) != (LAYER_HEIGHT, PAD_ROWS):
        return None, "its layers are %d rows high with %d padding rows; the template expects %d and %d" % (
            height, pad, LAYER_HEIGHT, PAD_ROWS)
    if min(columns, rows, layers) < 1 or columns * rows < layers:
        return None, "its grid does not hold its layers"
    return {"columns": columns, "rows": rows, "layers": layers, "srgb": bool(data.get("srgb", True))}, ""


def _nodes(material, names):
    found = []
    for name in names:
        node = material.node_tree.nodes.get(name)
        if node is not None:
            found.append(node)
    return found


def fill(material, block, values, export_root, load_image):
    """Put the table picture and its grid on the template. `load_image(path, srgb)` returns the loaded image.
    Returns (status, detail): `OK`; `UNNAMED` (the material names no table); `MISSING` (the picture is not in the
    export; detail is its package path); `UNUSABLE` (detail says why). Anything but `OK` leaves the picture nodes
    empty and the grid values as they were: an empty picture reads black, never a stand-in."""
    spec = (block or {}).get("lut_atlas") or {}
    if not spec:
        return OK, ""
    images = _nodes(material, spec.get("images") or ())
    texture = (values.textures or {}).get(spec.get("parameter", ""))
    status, detail, layout, path = OK, "", None, None
    if not texture:
        status = UNNAMED
    else:
        path = atlas_file(export_root, texture)
        if path is None:
            status, detail = MISSING, atlas_package(texture)
        else:
            layout, detail = read_layout(path)
            if layout is None:
                status, detail = UNUSABLE, "%s: %s" % (atlas_package(texture), detail)
    if status != OK:
        for node in images:
            if node.image is not None:
                node.image = None
        return status, detail
    image = load_image(path, layout["srgb"])
    for node in images:
        node.image = image
        node.interpolation = "Linear"
        node.extension = "EXTEND"
    for key, value in (("columns", layout["columns"]), ("rows", layout["rows"]), ("count", layout["layers"])):
        for node in _nodes(material, (spec.get(key),) if spec.get(key) else ()):
            node.outputs[0].default_value = float(value)
    return OK, ""


def clip_value(material, block, values):
    """Write the material's alpha clip value on the row's `clip_value_node`; the template keeps its own where the
    row has no such node. Returns whether a value was written."""
    name = (block or {}).get("clip_value_node")
    node = material.node_tree.nodes.get(name) if name else None
    if node is None or node.type != "VALUE":
        return False
    chain = list(getattr(values, "chain", None) or ())
    if not chain:
        return False
    owner = type("Chain", (), {"path": chain[0], "parents": chain[1:]})()
    value = json_read.base_property(owner, "OpacityMaskClipValue")
    node.outputs[0].default_value = float(DEFAULT_CLIP if value is None else value)
    return True


def report_lines(problems):
    """Plain report lines for {status: sorted set of details} collected over an import."""
    lines = []
    if problems.get(MISSING):
        lines.append("Colour table picture missing: run Essentials > Shader assets (%s). The bushes that use it show "
                     "black." % ", ".join(sorted(problems[MISSING])))
    if problems.get(UNUSABLE):
        lines.append("Colour table picture not used (%s). The bushes that use it show black."
                     % "; ".join(sorted(problems[UNUSABLE])))
    if problems.get(UNNAMED):
        lines.append("%d bush material(s) name no colour table; they show black." % len(problems[UNNAMED]))
    return lines
