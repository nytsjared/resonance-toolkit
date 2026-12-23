"""The map sections the picker lists: a name a person recognises, the size, the map a file belongs to.

A map section is one exported manifest: a square of an open-world map, or one interior or instance. Its name comes,
first rule that gives one, from:

1. the name the user typed for the file;
2. the name the exporter wrote into the header (`place_name`);
3. an interior or instance: the English title of its level in the export's location list;
4. an open world: the game's place marks on the map's tiles file (`object_type` 1, a position, a title without a
   placeholder, the ground floor). Close-up place marks are used when there are any, else the region marks; the one
   nearest the middle of the section wins. A title that several kept marks share gets North / South / East / West in
   front, from that mark to the mean of the marks with the same title (the map's Y grows south). With no marks at
   all: the map's name;
5. "Section at X m, Y m", the middle of the section in game metres.

Two sections with the same name are told apart by their size on the row; only when name and size are both equal does
the list add a compass word, from the shared mark to the middle of each section.

The size is the header's `place_size_m` when there is one, else the header's `box`. The map of a file is the header's
`map_ids`, else the world's index file beside the `Map` folder.

The Map list follows the game's Switch Map, as FModel's map export shows it: the countries, in the game's order, each
with its regions (Jinzhou, Mengzhou, Ragunna, ...). A section of the main map belongs to the region of the place mark
it is named by (or the nearest one), up the mark's area to the region; a section of a map of its own belongs to the
region that lists that map, or holds its area. A map the Switch Map does not list goes under "Other maps"; an
interior or instance (no tiles file) under "Locations".

The location list and the tiles file are written once per game build, apart from the manifests. When the map's tiles
file comes from an older build than a section and no place mark there carries the section's name, the section's place
is likely new to the game: it goes under "Other maps" instead of the region of a far-away mark, and the row says the
export's map list is older.

Pure Python, no Blender.
"""

import json
import math
import os
from pathlib import Path

TILES_FOLDER = ("Client", "Content", "Aki", "UI", "UIResources", "UiWorldMap", "Image", "MapTiles")
MAP_FOLDER = ("Client", "Content", "Aki", "Map")
LOCATIONS_NAME = "WW_MapLocations.json"
INTERIORS = "Locations"
INTERIORS_ID = -1
OTHER_MAPS = "Other maps"
MAIN_MAP = 8                            # the open world's map: every country's regions lie on it
PLACE_MARK = 1                          # the marks' object type of named regions and towns
CLOSE_UP = 9999                         # show range end of the marks shown when the map is zoomed in
INDEX_HEAD = 256 * 1024                 # the part of a world's index file read for its map ids

_cache = {}                             # {(path, reader): (modified time, size, value)}


def _cached(path, read):
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (str(path), read.__code__)         # one file can be read two ways (the location list)
    found = _cache.get(key)
    if found is not None and found[0] == stat.st_mtime and found[1] == stat.st_size:
        return found[2]
    try:
        value = read(path)
    except (OSError, ValueError):
        value = None
    _cache[key] = (stat.st_mtime, stat.st_size, value)
    return value


def _read_json(path):
    with open(path, "rb") as handle:
        return json.load(handle)


def clear_cache():
    _cache.clear()


# ------------------------------------------------------------------- files of the export

def tiles_folder(export_root):
    return Path(export_root).joinpath(*TILES_FOLDER)


def tiles_path(export_root, map_id):
    return tiles_folder(export_root) / ("WW_MapTiles_%d.json" % int(map_id))


def tiles(export_root, map_id):
    """The map's tiles file (pictures, place marks, display floors) as a dict, or None when the export lacks it."""
    if export_root is None or map_id is None:
        return None
    return _cached(tiles_path(export_root, map_id), _read_json)


def locations(export_root):
    """{level path: English title} from the export's location list; empty without one."""
    if export_root is None:
        return {}

    def read(path):
        data = _read_json(path)
        return {str(entry.get("level")): str(entry.get("title")) for entry in data.get("locations") or ()
                if isinstance(entry, dict) and entry.get("title")}
    return _cached(Path(export_root).joinpath(*MAP_FOLDER) / LOCATIONS_NAME, read) or {}


def _index_map_id(path):
    """The first map id in a world's index file, read from its start only (the file is large)."""
    with open(path, "rb") as handle:
        text = handle.read(INDEX_HEAD).decode("utf-8", errors="replace")
    at = text.find('"map_ids"')
    if at < 0:
        return None
    start = text.find("[", at)
    if start < 0:
        return None
    found, _end = json.JSONDecoder().raw_decode(text, start)
    for entry in found or ():
        if isinstance(entry, dict) and entry.get("map_id") is not None:
            return int(entry["map_id"])
    return None


def map_id_of(header, export_root):
    """The game map a manifest belongs to, or None (an interior, or a world the export has no index for)."""
    for entry in header.get("map_ids") or ():
        if isinstance(entry, dict) and entry.get("map_id") is not None:
            return int(entry["map_id"])
    world = str(header.get("world") or "")
    if not world or export_root is None:
        return None
    stem = world.rsplit("/", 1)[-1]
    folder = Path(export_root).joinpath(*MAP_FOLDER)
    for candidate in (folder / ("WW_MapIndex_%s.json" % stem),
                      Path(export_root) / (world.rsplit("/", 1)[0]) / ("WW_MapIndex_%s.json" % stem)):
        found = _cached(candidate, _index_map_id)
        if found is not None:
            return found
    return None


def navigation(export_root):
    """The Switch Map's countries from the export's location list: [(country, [(region key, region name)])], in the
    game's order, with {area id: (region key, country, region name)} for the regions' own areas."""
    if export_root is None:
        return [], {}

    def read(path):
        data = _read_json(path)
        countries, regions = [], {}
        found = ((data.get("navigation") or {}).get("countries")) or ()
        for country in sorted((c for c in found if isinstance(c, dict)), key=lambda c: c.get("sort") or 0):
            title = str(country.get("title") or "")
            listed = []
            for group in country.get("groups") or ():
                if not isinstance(group, dict):
                    continue
                name = str(group.get("title") or title)
                key = "%s / %s" % (title, name)
                if (key, name) not in listed:
                    listed.append((key, name))
                if group.get("parent_area") is not None:
                    regions[int(group["parent_area"])] = (key, title, name)
                for area in group.get("areas") or ():
                    if isinstance(area, dict) and area.get("map_id") is not None:
                        regions.setdefault(("map", int(area["map_id"])), (key, title, name))
            if title and listed:
                countries.append((title, listed))
        return countries, regions
    return _cached(Path(export_root).joinpath(*MAP_FOLDER) / LOCATIONS_NAME, read) or ([], {})


def region_of(export_root, map_id, mark_title):
    """(region key, country, region name) of a section, or None: from the main map's area named `mark_title`, else the
    region listing map `map_id`, else the region holding that map's area (see the module's text)."""
    _countries, regions = navigation(export_root)
    if not regions:
        return None
    main = tiles(export_root, MAIN_MAP) or {}
    areas = {a.get("id"): a for a in main.get("areas") or () if isinstance(a, dict)}
    start = None
    if map_id == MAIN_MAP and mark_title:
        start = next((a for a in areas.values() if a.get("title") == mark_title), None)
    elif map_id is not None:
        if ("map", map_id) in regions:
            return regions[("map", map_id)]
        start = next((a for a in areas.values() if a.get("map_config_id") == map_id), None)
    for _hop in range(10):
        if start is None:
            return None
        if start.get("id") in regions:
            return regions[start["id"]]
        start = areas.get(start.get("father")) if start.get("father") != start.get("id") else None
    return None


# ------------------------------------------------------------------- one header

def box_of(header):
    """The section's box [min X, min Y, max X, max Y] in game cm, or None."""
    box = header.get("box")
    if isinstance(box, (list, tuple)) and len(box) == 4:
        try:
            return [float(v) for v in box]
        except (TypeError, ValueError):
            return None
    return None


def size_of(header):
    """(width, depth) in metres: the header's `place_size_m`, else its box; None for neither."""
    size = header.get("place_size_m")
    if isinstance(size, (list, tuple)) and len(size) == 2:
        try:
            return (float(size[0]), float(size[1]))
        except (TypeError, ValueError):
            pass
    box = box_of(header)
    if box is None:
        return None
    return ((box[2] - box[0]) / 100.0, (box[3] - box[1]) / 100.0)


def centre_of(box):
    return ((box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5)


def size_text(size):
    """'504 × 504 m'."""
    return "%d × %d m" % (round(size[0]), round(size[1])) if size else ""


def short_size(size):
    """'504 m', the larger side."""
    return "%d m" % round(max(size)) if size else ""


def build_number(game_version):
    """The build number at the end of a header's `game_version` ('steam build 27588263' -> 27588263), or None."""
    digits = ""
    for char in reversed(str(game_version or "").strip()):
        if not char.isdigit():
            break
        digits = char + digits
    return int(digits) if digits else None


def map_list_older(tiles_data, header):
    """True when the map's tiles file was written for an older game build than the manifest `header`."""
    listed, made = build_number((tiles_data or {}).get("game_version")), build_number(header.get("game_version"))
    return listed is not None and made is not None and listed < made


def date_text(generated):
    """'15 Dec' from the header's ISO time; '' when unreadable."""
    try:
        month = int(generated[5:7])
        day = int(generated[8:10])
    except (TypeError, ValueError):
        return ""
    names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return "%d %s" % (day, names[month - 1]) if 1 <= month <= 12 else ""


# ------------------------------------------------------------------- the naming rule

def place_marks(tiles_data):
    """The marks the naming rule looks at: (title, x, y), close-up place marks when there are any, else the region
    marks."""
    close, regions = [], []
    for mark in (tiles_data or {}).get("marks") or ():
        if not isinstance(mark, dict) or mark.get("object_type") != PLACE_MARK:
            continue
        title = str(mark.get("title") or "")
        position = mark.get("position") or ()
        if not title or "{0}" in title or len(position) < 2 or int(mark.get("multi_map_floor_id") or 0) != 0:
            continue
        x, y = float(position[0]), float(position[1])
        if x == 0.0 and y == 0.0:
            continue
        shown = mark.get("show_range")
        if not shown or (len(shown) > 1 and float(shown[1]) >= CLOSE_UP):
            close.append((title, x, y))
        else:
            regions.append((title, x, y))
    return close or regions


def _side(dx, dy):
    """North / South / East / West of a step (game X east, game Y south)."""
    if abs(dx) > abs(dy):
        return "East" if dx > 0 else "West"
    return "South" if dy > 0 else "North"


def mark_name(marks, centre):
    """(name, mark) by the rule above for a section whose middle is `centre` (game cm), or (None, None)."""
    if not marks:
        return None, None
    best = min(marks, key=lambda m: math.hypot(m[1] - centre[0], m[2] - centre[1]))
    same = [m for m in marks if m[0] == best[0]]
    if len(same) < 2:
        return best[0], best
    mean_x = sum(m[1] for m in same) / len(same)
    mean_y = sum(m[2] for m in same) / len(same)
    return "%s %s" % (_side(best[1] - mean_x, best[2] - mean_y), best[0]), best


def compass(dx, dy):
    """'north', 'south-east' ... of a step in game X (east) and Y (south)."""
    angle = math.degrees(math.atan2(-dy, dx)) % 360.0          # 0 east, 90 north
    words = ("east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east")
    return words[int((angle + 22.5) // 45.0) % 8]


# ------------------------------------------------------------------- the list

class Section:
    """One manifest as the picker lists it."""

    def __init__(self, listing):
        self.listing = listing
        self.path = listing.path
        self.header = listing.header
        self.box = box_of(self.header)
        self.size = size_of(self.header)
        self.map_id = None                  # the game map, when the export has its tiles file
        self.map_name = INTERIORS
        self.country = ""                   # the Switch Map country the section is listed under, when known
        self.region = INTERIORS             # the Map list entry: the region, "Other maps" or "Locations"
        self.region_key = INTERIORS
        self.name = ""
        self.mark = None                    # (title, x, y) the name came from, when it came from a mark
        self.typed = False
        self.extra = ""                     # a compass word when name and size equal another section's
        self.older = False                  # made with an older game version than the newest file
        self.map_list_older = False         # the export's map list (tiles file) is from an older game build

    @property
    def key(self):
        return str(self.path)

    @property
    def label(self):
        """'Tranquil Ruins · 252 m' (with ', north' only when needed)."""
        name = self.name + (", %s" % self.extra if self.extra else "")
        return "%s · %s" % (name, short_size(self.size)) if self.size else name

    @property
    def details(self):
        """The grey line: '504 × 504 m · exported 2 Dec · 312 MB'."""
        parts = [size_text(self.size), "exported %s" % date_text(self.listing.generated)
                 if date_text(self.listing.generated) else "", "%.0f MB" % (self.listing.size / 1e6)]
        return " · ".join(p for p in parts if p)

    def __repr__(self):
        return "<Section %s>" % self.label


def readable_place(place):
    """A place's file name as words, for one the game gives no name: `InstanceTree_Sushe` -> `Sushe`."""
    words = [w for w in str(place).split("_") if w]
    if len(words) > 1 and words[0] == "InstanceTree":
        words = words[1:]
    return " ".join(words) or str(place)


def name_section(section, export_root, typed=None):
    """Fill in the section's map and name (see the module's text)."""
    header = section.header
    map_id = map_id_of(header, export_root)
    tiles_data = tiles(export_root, map_id) if map_id is not None else None
    if tiles_data is not None:
        section.map_id = map_id
        section.map_name = str(tiles_data.get("map_name") or "Map %d" % map_id)
    typed_name = (typed or {}).get(section.key)
    place_name = header.get("place_name")
    if typed_name:
        section.name, section.typed = str(typed_name), True
    elif isinstance(place_name, str) and place_name:
        section.name = place_name
    nearest = None
    if section.box is not None and tiles_data is not None:
        found, mark = mark_name(place_marks(tiles_data), centre_of(section.box))
        nearest = mark
        if section.name:
            same = [m for m in place_marks(tiles_data) if m[0] == section.name]
            if same:
                centre = centre_of(section.box)
                section.mark = min(same, key=lambda m: math.hypot(m[1] - centre[0], m[2] - centre[1]))
        else:
            section.name, section.mark = found or section.map_name, mark
    if not section.name:
        title = locations(export_root).get(str(header.get("root_level") or header.get("world") or ""))
        if title:
            section.name = title
    if tiles_data is not None:
        section.map_list_older = map_list_older(tiles_data, header)
        named_by = section.mark or nearest
        if section.map_list_older and section.mark is None:
            named_by = None                     # a place the older map list does not know: no far-away mark's region
        found = region_of(export_root, map_id, named_by[0] if named_by else None) \
            if named_by is not None or map_id != MAIN_MAP else None
        if found is not None:
            section.region_key, section.country, section.region = found
        else:
            section.region_key = section.region = OTHER_MAPS
    if not section.name:
        if section.box is not None:
            x, y = centre_of(section.box)
            section.name = "Section at %d m, %d m" % (round(x / 100.0), round(y / 100.0))
        else:
            section.name = readable_place(section.listing.place)
    return section


def build(listings, export_root, typed=None):
    """Sections for the readable listings, named, sorted by map and name, equal names told apart."""
    sections = [name_section(Section(listing), export_root, typed) for listing in listings if not listing.problem]
    newest = max(sections, key=lambda s: s.listing.generated, default=None)
    for section in sections:
        section.older = bool(newest and section.listing.game_version and newest.listing.game_version
                             and section.listing.game_version != newest.listing.game_version)
    groups = {}
    for section in sections:
        groups.setdefault((section.region_key, section.name, short_size(section.size)), []).append(section)
    for group in groups.values():
        if len(group) < 2:
            continue
        used = {}
        for section in group:
            if section.box is not None and section.mark is not None:
                x, y = centre_of(section.box)
                word = compass(x - section.mark[1], y - section.mark[2])
            else:
                word = ""
            used[word] = used.get(word, 0) + 1
            section.extra = word if used[word] == 1 else ("%s (%d)" % (word, used[word])).strip()
    order = {}
    for _country, listed in navigation(export_root)[0]:
        for key, _name in listed:
            order.setdefault(key, len(order))
    order[OTHER_MAPS], order[INTERIORS] = len(order), len(order) + 1
    sections.sort(key=lambda s: (order.get(s.region_key, len(order)), s.name.lower(), s.size or (0, 0)))
    return sections


def maps_of(sections):
    """The Map list: [(region key, region name, country)] in list order (countries in the game's order, then "Other
    maps", then "Locations"); only entries with sections. The country is "" for the last two."""
    seen = []
    for section in sections:
        entry = (section.region_key, section.region, section.country)
        if entry not in seen:
            seen.append(entry)
    return seen
