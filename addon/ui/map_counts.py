"""The Map panel's estimate: what the box holds and what the first render will need, counted again whenever the box
moves (in the map window's timer steps, from the counts grid in memory; no file is read while the box moves).

The grid is the exporter's file beside the manifest; for an older export without one, Count From the Section File
builds it from the manifest once and keeps it in the add-on's cache folder.
"""

import hashlib
import json
from pathlib import Path

import bpy

from ..maps import map_area, map_estimate, map_manifest, map_tiles
from . import map_window

_state = {"key": None, "counts": None, "grid": None, "covers": [], "clamped": 0}


def cached_grid_path(manifest_path):
    from . import ops_map
    path = Path(manifest_path)
    try:
        stat = path.stat()
    except OSError:
        return None
    stamp = "%s|%d|%d" % (str(path.resolve()).lower(), stat.st_size, int(stat.st_mtime))
    return ops_map.cache_folder() / ("map_counts_%s.json" % hashlib.sha1(stamp.encode()).hexdigest()[:16])


def grid_for(section):
    """The counts grid of a section: the exporter's file, else one built here before; None without either."""
    found = map_estimate.load_grid(map_estimate.grid_path(section.path))
    if found is None:
        cached = cached_grid_path(section.path)
        found = map_estimate.load_grid(cached) if cached is not None else None
    return found


def counting_origin(scene, cur, grid):
    """The game place (cm) Blender's origin stands for: the planned one, else (an interior not imported yet) the
    middle of its placements, as the import will set it."""
    if cur.origin is not None:
        return cur.origin
    middle = grid.middle() if grid is not None else None
    return (middle[0], middle[1], 0.0) if middle is not None else None


def step(scene, cur):
    """Count again when the box, the edge band or the section changed. Returns True when the lines changed."""
    section = cur.section
    if section is None or not map_area.active(scene):
        changed = _state["counts"] is not None
        _state.update(key=None, counts=None, grid=None, covers=[])
        return changed
    grid = grid_for(section)
    origin = counting_origin(scene, cur, grid)
    found = map_area.rect(scene, origin=origin) if origin is not None else None
    margin, _landmark = map_area.settings(scene)
    key = (section.key, id(grid), tuple(round(v) for v in found) if found else None, round(margin))
    if key == _state["key"]:
        return False
    _state["key"] = key
    _state["grid"] = grid
    if grid is None or found is None:
        _state["counts"] = None
        _state["covers"] = []
        return True
    band = map_tiles.widen(found, margin)
    _state["counts"] = map_estimate.count(grid, band)
    _state["clamped"] = grid.clamped
    from . import ops_map
    _state["covers"] = [s.label for s in ops_map.sections() if s.key != section.key and s.map_id == section.map_id
                        and s.box is not None and map_tiles.meets(found, s.box)]
    return True


def lines():
    """(counts line, memory line, dot icon, covers line); empty strings while there is nothing to show."""
    counts = _state["counts"]
    covers = _state["covers"]
    cover = ("The box also covers: %s. Import that section too to fill its part." % ", ".join(covers)) if covers \
        else ""
    if counts is None:
        return "", "", "", cover
    first, second, colour = map_estimate.lines(counts)
    icon = {"green": "STRIP_COLOR_04", "yellow": "STRIP_COLOR_03", "red": "STRIP_COLOR_01"}.get(colour, "")
    return first, second, icon, cover


def has_grid():
    return _state["grid"] is not None


class WW_OT_map_count_section(bpy.types.Operator):
    bl_idname = "ww.map_count_section"
    bl_label = "Count From the Section File"
    bl_description = ("Reads the whole section file once to count what the box holds, for an export made without a "
                      "counts file. This takes a while and much memory for a large section; the counts are kept for "
                      "next time. Blender-side control")

    def execute(self, context):
        from . import ops_map
        section = ops_map.section_of(context.scene, context)
        if section is None:
            self.report({"WARNING"}, "Choose a map section first")
            return {"CANCELLED"}
        try:
            manifest = map_manifest.load(section.path)
        except map_manifest.ManifestError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        data = map_estimate.from_manifest(manifest)
        del manifest
        path = cached_grid_path(section.path)
        if path is None:
            self.report({"WARNING"}, "The section's manifest file could not be read; choose the section again")
            return {"CANCELLED"}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        _state["key"] = None
        map_window.ensure_running()
        self.report({"INFO"}, "Counted %d placement(s)" % sum(c["placements"] for c in data["cells"]))
        return {"FINISHED"}


class WW_OT_map_memory_note(bpy.types.Operator):
    bl_idname = "ww.map_memory_note"
    bl_label = "Memory at the First Render"
    bl_description = ("Rough guide. 8 GB is about what a computer with 16 GB of memory can render with Blender open. "
                      "Wide shots that see more of the map need more. Green below 7 GB, yellow up to 10 GB, red "
                      "above. Blender-side control")

    def execute(self, context):
        return {"FINISHED"}


CLASSES = (WW_OT_map_count_section, WW_OT_map_memory_note)


def register():
    if step not in map_window.STEP_HOOKS:
        map_window.STEP_HOOKS.append(step)
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    if step in map_window.STEP_HOOKS:
        map_window.STEP_HOOKS.remove(step)
    _state.update(key=None, counts=None, grid=None, covers=[])
