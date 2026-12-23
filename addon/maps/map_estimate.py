"""What an area import will cost, before it runs: placements, materials and a memory range for the first render.

The exporter writes a counts grid beside each manifest (`WW_Map_<place>_Grid.json`, format `wuwa.map_grid`): square
cells in game cm from `origin_cm`, each with its placements counted at their pivot, how many of them are always kept
(landmarks, water), its landscape pieces, the largest reach of a placement in it, and the material and mesh tables'
indices used by the placements that are not kept. The estimate counts the cells whose middle lies inside the box
widened by the edge band. A cell's reach is clamped to REACH_CAP_CM when read (one broken mesh bound can claim
kilometres); the cells that hit it are counted.

The grid counts the game's material packages; an import makes fewer Blender materials (duplicates merged, detail
levels sharing one), so the estimate shows the grid's count times MATERIAL_SCALE.

Without a grid file the add-on can build the same grid from the manifest itself (`from_manifest`): it reads the
whole file once, so it is only done when asked for.

The memory model and its terms are in MODEL; every term rests on measured runs of one section, so the estimate is a
range (LOW .. HIGH around the model) and is shown only while the model reproduces the second measured run
(`model_check`).

Pure Python (numpy for the counting).
"""

import json
import math
import os
from pathlib import Path

import numpy

GRID_FORMAT = "wuwa.map_grid"
GRID_SUFFIX = "_Grid.json"
REACH_CAP_CM = 10000.0
MATERIAL_SCALE = 0.62               # Blender materials per game material package in an area import
LOW, HIGH = 0.8, 1.3                # the range shown around the model
GREEN_BELOW, RED_ABOVE = 7.0, 10.0  # GB: the dot beside the memory line

# The memory model (GB). Measured on one 252 m section with a 200 m box and a 20 m edge band. The four terms add up
# to the first render's peak.
MODEL = {
    "import_end": 3.23,             # memory at the end of the import ...
    "import_area": 81780,           # ... for this many area placements ...
    "import_overview": 1000,        # ... and this many kept for the whole section (held, not scaled)
    "geometry_floor": 0.3,          # geometry at the first render: floor ...
    "geometry_share": 2.9,          # ... plus this times the share of the section's placements imported
    "per_material": 0.0047,         # each material in the file
    "overview_materials": 384,      # materials the placements kept for the whole section bring; added to every box
    "pictures": 1.3,                # the materials' pictures ...
    "pictures_materials": 686,      # ... for this many materials in the file
}
# The second measured run (Shot Culling on): what the render held and the peak it reached.
CHECK_RUN = {"area": 81780, "share": 0.35, "materials": 380, "peak_gb": 9.01}

_grids = {}                         # {path: (modified time, size, Grid)}


class Grid:
    """A counts grid in memory: one row per non-empty cell."""

    def __init__(self, data):
        if not isinstance(data, dict) or data.get("format") != GRID_FORMAT:
            raise ValueError("not a counts grid")
        self.origin = [float(v) for v in data.get("origin_cm") or (0.0, 0.0)]
        self.cell = float(data.get("cell_cm") or 1600.0)
        self.material_count = len(data.get("materials") or ())
        cells = [c for c in data.get("cells") or () if isinstance(c, dict)]
        self.columns = numpy.array([int(c.get("c", 0)) for c in cells], numpy.int64)
        self.rows = numpy.array([int(c.get("r", 0)) for c in cells], numpy.int64)
        self.placements = numpy.array([int(c.get("placements", 0)) for c in cells], numpy.int64)
        self.kept = numpy.array([int(c.get("kept", 0)) for c in cells], numpy.int64)
        self.landscape = numpy.array([int(c.get("landscape", 0)) for c in cells], numpy.int64)
        reach = numpy.array([float(c.get("reach_cm", 0.0)) for c in cells], numpy.float64)
        self.clamped = int((reach > REACH_CAP_CM).sum())
        self.reach = numpy.minimum(reach, REACH_CAP_CM)
        lists = [c.get("materials") or () for c in cells]
        self.material_cells = numpy.repeat(numpy.arange(len(cells)), [len(m) for m in lists])
        self.material_ids = numpy.array([int(m) for ms in lists for m in ms], numpy.int64)
        self.x = self.origin[0] + (self.columns + 0.5) * self.cell
        self.y = self.origin[1] + (self.rows + 0.5) * self.cell

    @property
    def total(self):
        return int(self.placements.sum())

    @property
    def total_kept(self):
        return int(self.kept.sum())

    def middle(self):
        """The middle of the placements (game cm), weighted by count: where an interior's import puts Blender's
        origin."""
        if not self.total:
            return None
        order = numpy.argsort(self.x)
        half = self.total / 2.0
        x = float(self.x[order][numpy.searchsorted(numpy.cumsum(self.placements[order]), half)])
        order = numpy.argsort(self.y)
        y = float(self.y[order][numpy.searchsorted(numpy.cumsum(self.placements[order]), half)])
        return (x, y)


def grid_path(manifest_path):
    path = Path(manifest_path)
    return path.with_name(path.stem + GRID_SUFFIX)


def load_grid(path):
    """The Grid at `path`, read once per change of the file; None when there is none or it cannot be read."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = str(path)
    found = _grids.get(key)
    if found is not None and found[0] == stat.st_mtime and found[1] == stat.st_size:
        return found[2]
    try:
        with open(path, "rb") as handle:
            grid = Grid(json.load(handle))
    except (OSError, ValueError, TypeError):
        grid = None
    _grids[key] = (stat.st_mtime, stat.st_size, grid)
    return grid


def forget():
    _grids.clear()


class Counts:
    """What the box holds, from a grid."""

    def __init__(self, area, kept, total, materials, cells):
        self.area = area                    # placements imported for the box (not the always-kept ones)
        self.kept = kept                    # placements kept for the whole section
        self.total = total                  # placements of the whole section
        self.game_materials = materials     # material packages used inside the box
        self.cells = cells

    @property
    def materials(self):
        """Blender materials the import is expected to make for the box."""
        return int(round(self.game_materials * MATERIAL_SCALE))


def count(grid, rect):
    """Counts for the box plus edge band `rect` (game cm): cells by their middle inside it."""
    inside = (grid.x >= rect[0]) & (grid.x <= rect[2]) & (grid.y >= rect[1]) & (grid.y <= rect[3])
    area = int((grid.placements[inside] - grid.kept[inside]).sum())
    chosen = inside[grid.material_cells] if len(grid.material_cells) else numpy.zeros(0, bool)
    materials = int(len(numpy.unique(grid.material_ids[chosen]))) if chosen.any() else 0
    return Counts(area, grid.total_kept, grid.total, materials, int(inside.sum()))


# ------------------------------------------------------------------- memory

def memory(area, share, materials):
    """The model's first-render peak in GB for `area` placements imported for the box, `share` of the section's
    placements imported, and `materials` in the file."""
    m = MODEL
    overview = m["import_overview"]
    import_end = m["import_end"] * (area + overview) / float(m["import_area"] + overview)
    return (import_end + m["geometry_floor"] + m["geometry_share"] * share
            + m["per_material"] * materials + m["pictures"] * materials / float(m["pictures_materials"]))


def model_check():
    """(model's figure, measured figure, passes) for the second measured run: the model passes when the measured
    peak lies inside the range the panel would show."""
    run = CHECK_RUN
    figure = memory(run["area"], run["share"], run["materials"])
    return figure, run["peak_gb"], figure * LOW <= run["peak_gb"] <= figure * HIGH


def memory_range(counts):
    """(low, high, model) GB for a box; None when the model does not pass its check."""
    if not model_check()[2]:
        return None
    imported = counts.area + counts.kept
    share = imported / float(counts.total) if counts.total else 1.0
    figure = memory(counts.area, min(1.0, share), counts.materials + MODEL["overview_materials"])
    return figure * LOW, figure * HIGH, figure


def dot(figure):
    """'green', 'yellow' or 'red' for a model figure in GB."""
    return "green" if figure < GREEN_BELOW else ("red" if figure > RED_ABOVE else "yellow")


def rounded_range(low, high):
    """'25,000-35,000' with two significant figures."""
    def r(v):
        if v <= 0:
            return 0
        step = 10 ** max(0, int(math.floor(math.log10(v))) - 1)
        return int(round(v / step) * step)
    a, b = r(low), r(high)
    return "{:,}".format(a) if a == b else "{:,}-{:,}".format(a, b)


def lines(counts, show_memory=True):
    """The panel's lines: (counts line, memory line or '', dot or '')."""
    first = "About %s placements · %s materials" % (rounded_range(counts.area * LOW, counts.area * HIGH),
                                                    rounded_range(counts.materials * LOW, counts.materials * HIGH))
    found = memory_range(counts) if show_memory else None
    if found is None:
        return first, "", ""
    low, high, figure = found
    second = "About %.0f-%.0f GB at the first render" % (math.floor(low), math.ceil(high))
    return first, second, dot(figure)


# ------------------------------------------------------------------- a grid from the manifest itself

def from_manifest(manifest, landmark_grid="WP_Grid_CustomSuperFar", landmark_cm=2500.0, cell_cm=1600.0):
    """A grid dict (the exporter's format) built from a loaded manifest, for exports made before the grid file.
    Kept placements here are the very-far grid's and the large single meshes (water is not told apart without the
    material files, so it counts as area)."""
    from . import map_meshes
    from . import map_materials
    meshes, material_table = manifest.block("meshes"), manifest.block("materials")
    points = []
    for key, entry in map_meshes.placements(manifest):
        items = (entry.get("transforms") or ()) if key == "instances" else (entry.get("world"),)
        kept = str(entry.get("cell") or "").startswith(landmark_grid)
        if key == "fastgeo":
            radius = (entry.get("world_bounds") or {}).get("SphereRadius")
            kept = kept or (radius is not None and float(radius) >= landmark_cm)
        try:
            index = int(entry["mesh"])
            packages = list(map_materials.slot_packages(entry, meshes[index], material_table)) \
                if 0 <= index < len(meshes) else []
        except (KeyError, TypeError, ValueError, IndexError):
            packages = []
        for item in items:
            location = item.get("location") if isinstance(item, dict) else None
            if location:
                points.append((float(location[0]), float(location[1]), kept, packages))
    if not points:
        return {"format": GRID_FORMAT, "version": 1, "origin_cm": [0.0, 0.0], "cell_cm": cell_cm, "materials": [],
                "cells": []}
    x0 = min(p[0] for p in points)
    y0 = min(p[1] for p in points)
    names, cells = {}, {}
    for x, y, kept, packages in points:
        key = (int((x - x0) // cell_cm), int((y - y0) // cell_cm))
        cell = cells.setdefault(key, {"c": key[0], "r": key[1], "placements": 0, "kept": 0, "materials": set()})
        cell["placements"] += 1
        if kept:
            cell["kept"] += 1
        else:
            for package in packages:
                if package:
                    cell["materials"].add(names.setdefault(package, len(names)))
    for cell in cells.values():
        cell["materials"] = sorted(cell["materials"])
    return {"format": GRID_FORMAT, "version": 1, "origin_cm": [x0, y0], "cell_cm": cell_cm,
            "materials": sorted(names, key=names.get), "cells": list(cells.values())}
