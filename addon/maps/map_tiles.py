"""The game's map pictures for a map section: which tiles lie under it, the display levels (caves and other floors)
and which of them have drawn pixels inside a box.

A map's tiles file (`WW_MapTiles_<map>.json`, in the export's map-tile folder) lists square pictures of 850 m with
their place in game cm (`world_rect`: min X, min Y, max X, max Y; the picture's top edge is min Y, as the map's up is
the game's -Y). Display levels (`floors`) have their own pictures (`tile_entries`), drawn only where the level is: a
level picture covers a whole tile but is transparent outside its rooms. A level counts for a box only when its
picture has drawn pixels inside the box widened by the edge band. Each level group has a ground-level entry (floor 0)
whose name the menu uses for the surface.

Pictures are passed in as alpha arrays (rows from the picture's top, columns from its left), so this module needs
no Blender.

Pure Python (numpy for the pixel reads).
"""

import math

import numpy

SURFACE = "0"                       # the Map Level entry of the surface
SURFACE_NAME = "Surface"
DRAWN = 0.04                        # alpha above which a level pixel counts as drawn
NEARBY_CM = 20000.0                 # "Underground nearby" reaches this far from the box


def meets(a, b):
    """Two rectangles (min X, min Y, max X, max Y) overlap."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def widen(rect, by):
    return (rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by)


def base_tiles(tiles_data, rect):
    """The surface tiles meeting `rect` whose picture is in the export."""
    return [t for t in (tiles_data or {}).get("tiles") or ()
            if isinstance(t, dict) and t.get("world_rect") and not t.get("image_missing")
            and meets(rect, t["world_rect"])]


def around(section_box):
    """The rectangle the map window and the thumbnail draw: the section plus one section's width on each side."""
    width = max(section_box[2] - section_box[0], section_box[3] - section_box[1])
    return widen(section_box, width)


def floors(tiles_data):
    """The display levels other than ground level, as dicts with `id`, `group_id`, `floor`, `name`, `tiles`."""
    found = []
    for entry in (tiles_data or {}).get("floors") or ():
        if not isinstance(entry, dict) or int(entry.get("floor") or 0) == 0:
            continue
        tiles = [t for t in entry.get("tile_entries") or () if isinstance(t, dict) and t.get("world_rect")
                 and not t.get("image_missing")]
        if tiles:
            found.append({"id": str(entry.get("id")), "group_id": entry.get("group_id"),
                          "floor": int(entry.get("floor") or 0), "name": str(entry.get("name") or ""),
                          "tiles": tiles})
    return found


def ground_name(tiles_data, group_id):
    """The game's name for ground level in a level group, or None."""
    for entry in (tiles_data or {}).get("floors") or ():
        if isinstance(entry, dict) and entry.get("group_id") == group_id and int(entry.get("floor") or 0) == 0:
            name = str(entry.get("name") or "")
            if name:
                return name
    return None


def drawn_share(alpha, world_rect, rect):
    """Share of drawn pixels of a picture (alpha rows from the top) inside the game rectangle `rect`; 0 outside."""
    if alpha is None:
        return 0.0
    rows, columns = alpha.shape[:2]
    x0, y0, x1, y1 = world_rect
    c0 = max(0, int(math.floor((rect[0] - x0) / (x1 - x0) * columns)))
    c1 = min(columns, int(math.ceil((rect[2] - x0) / (x1 - x0) * columns)))
    r0 = max(0, int(math.floor((rect[1] - y0) / (y1 - y0) * rows)))
    r1 = min(rows, int(math.ceil((rect[3] - y0) / (y1 - y0) * rows)))
    if c1 <= c0 or r1 <= r0:
        return 0.0
    return float((alpha[r0:r1, c0:c1] > DRAWN).mean())


def level_drawn(level, rect, alpha_of):
    """The largest drawn share of a level's pictures inside `rect`; None while a picture it needs is not loaded.
    `alpha_of(tile)` gives the picture's alpha array, or None when not loaded yet."""
    best = 0.0
    for tile in level["tiles"]:
        if not meets(rect, tile["world_rect"]):
            continue
        alpha = alpha_of(tile)
        if alpha is None:
            return None
        best = max(best, drawn_share(alpha, tile["world_rect"], rect))
    return best


def needed(tiles_data, rect):
    """The level pictures to load to decide the menu and the underground lines for `rect` (box plus edge band)."""
    reach = widen(rect, NEARBY_CM)
    return [t for level in floors(tiles_data) for t in level["tiles"] if meets(reach, t["world_rect"])]


class Levels:
    """The Map Level menu and the underground lines for one box."""

    def __init__(self, entries, inside, nearby, ready):
        self.entries = entries          # [(identifier, name, floor)] top to bottom; empty: no menu
        self.inside = inside            # names of the levels below ground drawn inside the box
        self.nearby = nearby            # [(identifier, name)] below ground within NEARBY_CM, not inside
        self.ready = ready              # every picture needed was loaded

    def name_of(self, identifier):
        return next((name for i, name, _f in self.entries if i == identifier), None)

    def floor_of(self, identifier):
        return next((floor for i, _n, floor in self.entries if i == identifier), 0)

    @property
    def line(self):
        """'Includes underground: …' / 'No underground here'."""
        if self.inside:
            return "Includes underground: %s" % ", ".join(self.inside)
        return "No underground here"

    @property
    def nearby_line(self):
        return "Underground nearby: %s" % ", ".join(n for _i, n in self.nearby) if self.nearby else ""


def levels(tiles_data, rect, alpha_of):
    """The Levels for the box plus edge band `rect` (game cm)."""
    shown, inside, nearby, ready, groups = [], [], [], True, []
    reach = widen(rect, NEARBY_CM)
    for level in floors(tiles_data):
        share = level_drawn(level, rect, alpha_of)
        if share is None:
            ready = False
            continue
        if share > 0.0:
            shown.append(level)
            if level["group_id"] not in groups:
                groups.append(level["group_id"])
            if level["floor"] < 0:
                inside.append(level["name"])
            continue
        if level["floor"] < 0:
            near = level_drawn(level, reach, alpha_of)
            if near is None:
                ready = False
            elif near > 0.0:
                nearby.append((level["id"], level["name"]))
    if not shown:
        return Levels([], [], nearby, ready)
    ground = next((n for n in (ground_name(tiles_data, g) for g in groups) if n), SURFACE_NAME)
    above = sorted((lv for lv in shown if lv["floor"] > 0), key=lambda lv: -lv["floor"])
    below = sorted((lv for lv in shown if lv["floor"] < 0), key=lambda lv: -lv["floor"])
    entries = [(lv["id"], lv["name"], lv["floor"]) for lv in above] + [(SURFACE, ground, 0)] + [
        (lv["id"], lv["name"], lv["floor"]) for lv in below]
    return Levels(entries, inside, nearby, ready)


def level_by_id(tiles_data, identifier):
    return next((lv for lv in floors(tiles_data) if lv["id"] == identifier), None)


def drawn_centre(level, rect, alpha_of):
    """The middle (game cm) of a level's drawn pixels inside `rect`, or None."""
    xs, ys, weights = 0.0, 0.0, 0.0
    for tile in level["tiles"]:
        alpha = alpha_of(tile)
        if alpha is None or not meets(rect, tile["world_rect"]):
            continue
        rows, columns = alpha.shape[:2]
        x0, y0, x1, y1 = tile["world_rect"]
        r, c = numpy.nonzero(alpha > DRAWN)
        if not len(r):
            continue
        x = x0 + (c + 0.5) / columns * (x1 - x0)
        y = y0 + (r + 0.5) / rows * (y1 - y0)
        keep = (x >= rect[0]) & (x <= rect[2]) & (y >= rect[1]) & (y <= rect[3])
        if keep.any():
            xs += float(x[keep].sum())
            ys += float(y[keep].sum())
            weights += float(keep.sum())
    return (xs / weights, ys / weights) if weights else None
