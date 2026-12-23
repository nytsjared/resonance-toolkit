"""What goes into the model asset library: the Find Model rows sorted into kinds, each with its key, name, tags,
catalog and picture, and the digests that tell when the export has changed.

* **Kinds**: Characters, Monsters, NPCs, Weapons (the five weapon types, Terminal, monster weapons), Character props
  (props owned by a character, the unowned character props), Character accessories (the items a character wears,
  by owner; imported on their own until the export gives their sockets), Other props (every other prop folder),
  Miscellaneous (Echoes, items, controlled monsters, anything else, without its vehicles) and Vehicles (the bike
  frames of the vehicle table, imported through Import Vehicle). Each kind is one `.blend` and one top catalog.
* **Rows**: the Find Model catalog's rows the export holds (rows it only lists, greyed in Find Model, are left out
  and counted), so a tile imports exactly what the Find Model row imports.
* **Key**: `catalog.library_key`, the row's source or first file as a package path below the export root.
* **Picture**: the row's game icon; else the FModel thumbnail index's entry for the key; else, for a row keyed by its
  first file, the index entry whose `mesh` is that file; else a plain tile in the kind's colour.
"""

import hashlib
import json
import re
from pathlib import Path

from ..importer import catalog
from . import asset_library

THUMBNAIL_INDEX = Path("Client/Content/Aki/UI/Thumbnails/WW_Thumbnails.json")
THUMBNAIL_FOLDER = "client/content/aki/ui/thumbnails"
KEY_PREFIX = "client/content/aki/"
VEHICLE_PREFIX = "vehicle:"
ACCESSORY_PREFIX = "accessory:"
GAME, GENERATED, NONE = "game-icon", "generated", ""


class Kind:
    def __init__(self, name, label, single, default, colour, thumbnails=None):
        self.name, self.label, self.single, self.default, self.colour = name, label, single, default, colour
        self.thumbnails = label if thumbnails is None else thumbnails        # the FModel group that renders it

    @property
    def file_stem(self):
        return self.name

    @property
    def top(self):
        return "%s/%s" % (asset_library.ROOT_CATALOG, self.label)


KINDS = (
    Kind("characters", "Characters", "Character", True, (0.55, 0.42, 0.20, 1.0)),
    Kind("monsters", "Monsters", "Monster", True, (0.45, 0.18, 0.18, 1.0)),
    Kind("npcs", "NPCs", "NPC", False, (0.20, 0.38, 0.45, 1.0)),
    Kind("weapons", "Weapons", "Weapon", True, (0.35, 0.35, 0.42, 1.0)),
    Kind("character_props", "Character props", "Character prop", False, (0.40, 0.30, 0.45, 1.0)),
    Kind("character_accessories", "Character accessories", "Accessory", False, (0.48, 0.32, 0.38, 1.0),
         thumbnails="Character props"),
    Kind("other_props", "Other props", "Prop", False, (0.30, 0.40, 0.28, 1.0)),
    Kind("miscellaneous", "Miscellaneous", "", False, (0.33, 0.33, 0.33, 1.0)),
    Kind("vehicles", "Vehicles", "Vehicle", True, (0.22, 0.30, 0.50, 1.0), thumbnails=""),
)
BY_NAME = {kind.name: kind for kind in KINDS}


def kind_of_file(file_name):
    """The kind a library file holds (`characters.blend`: characters), or ""."""
    return next((kind.name for kind in KINDS if kind.file_stem + ".blend" == str(file_name).lower()), "")


WEAPON_FOLDERS = set(catalog.WEAPON_TYPES.values()) | {catalog.TERMINAL, catalog.MONSTER_WEAPONS}
CHARACTER_PROP_FOLDERS = {catalog.CHARACTER_PROPS, catalog.MISC_PROPS}
# A split part's name after the model's: `Up1` and `Up2` differ only by the number, so they are alternatives.
PART_NUMBER = re.compile(r"\d+$")
BASE_PART = "body"
MISC_VEHICLES = catalog.MISC_KINDS.get("Vehicle", "Vehicles")
# Measured on this export (Blender 5.3, 128 px previews, uncompressed files): about 0.086 MB per tile, picture or
# not (the preview's pixels are stored either way); 0.004 s per tile with a picture, 0.0004 s per plain one.
MB_PER_TILE = 0.086
# What a build writes, beyond the rows: a library built to an older layout (catalogs outside the root catalog, no
# per-catalog counts) counts as changed at the next Check, so Update rebuilds it.
LAYOUT = 2
# The shelf shows one view at a time: a kind, or for a kind of more tiles than this one sub-catalog of it (Blender
# lays out every tile of the Browse pop-over at once, about half a megabyte each). Sub-catalogs of fewer tiles than
# GROUP_UNDER share one view, "Other".
SPLIT_OVER, GROUP_UNDER = 800, 50
SECONDS_PICTURED, SECONDS_PLAIN = 0.004, 0.0004


def kind_of(row):
    """The kind a Find Model row belongs to, or None (a Miscellaneous vehicle, imported through Import Vehicle)."""
    if row.group == catalog.CHARACTERS:
        return "characters"
    if row.group == catalog.MONSTERS:
        return "monsters"
    if row.group == catalog.NPCS:
        return "npcs"
    if row.group == catalog.WEAPONS:
        if row.folder in WEAPON_FOLDERS:
            return "weapons"
        if row.folder == catalog.ACCESSORIES:
            return "character_accessories"
        return "character_props" if row.folder in CHARACTER_PROP_FOLDERS else "other_props"
    if row.group == catalog.MISC and row.folder == MISC_VEHICLES:
        return None
    return "miscellaneous"


def sub_catalog(row, kind):
    """The catalog below the kind's own: the monster class, the NPC folder, the weapon type, the prop owner or
    folder; none for characters (their folders are body types, not something a user looks for)."""
    if kind == "characters":
        return ""
    if (kind == "character_props" and row.folder == catalog.CHARACTER_PROPS) or kind == "character_accessories":
        return row.sub or row.folder
    return row.folder


# ---------------------------------------------------------------------- pictures

def thumbnail_file(root, key, entry=None):
    """The thumbnail `.png` for a key (from the index entry's `file` when given, else the fixed path), or None."""
    root = Path(root)
    candidates = []
    if entry and entry.get("file"):
        name = str(entry["file"]).replace("\\", "/")
        candidates += [root / name, root / (name + ".png")]
    if key.startswith(KEY_PREFIX):
        candidates.append(root / THUMBNAIL_FOLDER / (key[len(KEY_PREFIX):] + ".png"))
    return next((path for path in candidates if path.is_file()), None)


class Pictures:
    """The FModel thumbnail index of an export: by key and by first mesh, case ignored."""

    def __init__(self, root):
        self.root = Path(root)
        self.by_key, self.by_mesh = {}, {}
        data = catalog.read_json(self.root / THUMBNAIL_INDEX)
        entries = data.get("entries") if isinstance(data, dict) else None
        for key, entry in (entries or {}).items():
            if not isinstance(entry, dict):
                continue
            key = str(key).lower()
            self.by_key[key] = entry
            if entry.get("mesh"):
                self.by_mesh.setdefault(str(entry["mesh"]).lower(), (key, entry))

    def thumbnail(self, key, first_file_key=None):
        """The generated picture for a library key (by key, then by the first file against `mesh`), or None."""
        entry = self.by_key.get(key)
        if entry is not None or key in self.by_key:
            found = thumbnail_file(self.root, key, entry)
            if found is not None:
                return found
        if first_file_key:
            hit = self.by_mesh.get(first_file_key)
            if hit is not None:
                return thumbnail_file(self.root, hit[0], hit[1])
        return None

    def of_row(self, row, key):
        """(picture file or None, GAME / GENERATED / NONE). The game icon wins over a generated thumbnail."""
        icon = getattr(row, "icon", "") or ""
        if icon and Path(icon).is_file():
            return Path(icon), GAME
        keyed_by_file = getattr(row, "source", None) is None
        found = self.thumbnail(key, key if keyed_by_file else None)
        return (found, GENERATED) if found is not None else (None, NONE)


# ---------------------------------------------------------------------- items

def files_text(row):
    return catalog.plural(len(row.files))


def description(kind, row):
    parts = [BY_NAME[kind].single or row.folder, row.name]
    if row.sub and row.sub != row.name:
        parts.append(row.sub)
    parts.append(files_text(row))
    return " · ".join(p for p in parts if p)


def model_items(root, rows=None, pictures=None):
    """{kind: [item]} for the model kinds (not Vehicles), and {kind: missing count}: the rows the export only lists."""
    root = Path(root)
    rows = catalog.load(root).rows if rows is None else rows
    pictures = pictures or Pictures(root)
    items = {kind.name: [] for kind in KINDS if kind.name != "vehicles"}
    missing = {name: 0 for name in items}
    for row in rows:
        kind = kind_of(row)
        if kind is None:
            continue
        if getattr(row, "missing", False):
            missing[kind] += 1
            continue
        key = catalog.library_key(row, root)
        picture, source = pictures.of_row(row, key)
        sub = sub_catalog(row, kind)
        items[kind].append({
            "key": key, "name": row.text, "description": description(kind, row),
            "tags": [BY_NAME[kind].label, row.sub, row.folder, source],
            "catalog": "/".join(p for p in (BY_NAME[kind].top, catalog_name(sub)) if p),
            "picture": str(picture) if picture else "", "generated": source == GENERATED,
            "colour": BY_NAME[kind].colour,
            "files": [catalog.package(root, f) or str(f) for f in row.files]})
    return items, missing


def catalog_name(name):
    return asset_library.clean(name) if name else ""


def vehicle_items(root):
    """The bike frames of the vehicle table whose mesh the export holds, with their frame (or skin) card."""
    from ..vehicle import vehicle_table
    items = []
    for row in vehicle_table.frames(root):
        mesh = vehicle_table.package_file(root, row.get("mesh"), ".uemodel")
        if mesh is None:
            continue
        skin = vehicle_table.skin_for(root, row)
        picture = (vehicle_table.icon_file(root, skin, "skin") if skin is not None else None) \
            or vehicle_table.icon_file(root, row, "frame")
        owner = vehicle_table.frame_owner(row)
        label = vehicle_table.frame_label(row, root)
        items.append({
            "key": "%s%s" % (VEHICLE_PREFIX, row.get("id")), "name": label,
            "description": " · ".join(p for p in ("Vehicle", label, ("%s's bike" % owner) if owner else "") if p),
            "tags": ["Vehicles", owner, GAME if picture else NONE], "catalog": BY_NAME["vehicles"].top,
            "picture": str(picture) if picture else "", "generated": False, "colour": BY_NAME["vehicles"].colour,
            "files": [row.get("mesh") or ""]})
    return items


def accessory_items(root):
    """The character accessories of the export's accessory table whose mesh is exported, with their game icon; two
    of one name are told apart by the one the game wears by default."""
    from ..importer import character_accessories as table
    found = [row for row in table.rows(root)
             if table.package_file(root, table.variant_of(row).get("mesh"), ".uemodel") is not None]
    names = [table.label(row) for row in found]
    items = []
    for row, name in zip(found, names):
        if names.count(name) > 1 and row.get("default"):
            name += " (worn by default)"
        icons = row.get("icons") or {}
        picture = next((table.package_file(root, icons.get(k), ".png") for k in ("icon", "icon_middle", "icon_small")
                        if table.package_file(root, icons.get(k), ".png") is not None), None)
        owner = table.owner_name(row)
        items.append({
            "key": "%s%s" % (ACCESSORY_PREFIX, row.get("id")), "name": name,
            "description": " · ".join(p for p in ("Accessory", name, owner) if p),
            "tags": ["Character accessories", owner, GAME if picture else NONE],
            "catalog": "/".join(p for p in (BY_NAME["character_accessories"].top, catalog_name(owner)) if p),
            "picture": str(picture) if picture else "", "generated": False,
            "colour": BY_NAME["character_accessories"].colour,
            "files": [str(v.get("mesh") or "").lower() for v in row.get("variants") or []]})
    return items


def all_items(root):
    """({kind: [item]} for every kind, {kind: missing count}). The accessory table's rows stand for the Find Model
    rows of the same meshes (they bring the game's names, owners and icons); Accessories rows it does not list stay."""
    items, missing = model_items(root)
    items["vehicles"] = vehicle_items(root)
    missing["vehicles"] = 0
    table = accessory_items(root)
    if table:
        listed = {f for item in table for f in item["files"]}
        items["character_accessories"] = table + [i for i in items["character_accessories"]
                                                  if i["files"][0].lower() not in listed]
    return items, missing


# ---------------------------------------------------------------------- digests and Check

def item_hash(item):
    picture = Path(item["picture"]) if item["picture"] else None
    mtime = int(picture.stat().st_mtime) if picture is not None and picture.is_file() else 0
    text = json.dumps([item["key"], item["name"], item["files"], item["picture"].lower(), mtime])
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def entries(items):
    """{key: hash} of a kind's items, the per-row part of the state the next Check compares with."""
    return {item["key"]: item_hash(item) for item in items}


def digest(found):
    return hashlib.sha1(json.dumps(sorted(found.items())).encode("utf-8")).hexdigest()


def summary(items, missing):
    """{kind: (tiles, pictured, missing, estimated MB, estimated seconds)} for the Set Up dialog."""
    found = {}
    for kind in KINDS:
        rows = items.get(kind.name, [])
        pictured = sum(1 for item in rows if item["picture"])
        plain = len(rows) - pictured
        found[kind.name] = (len(rows), pictured, missing.get(kind.name, 0),
                            len(rows) * MB_PER_TILE,
                            pictured * SECONDS_PICTURED + plain * SECONDS_PLAIN)
    return found


def check(items, state):
    """{kind: (new, changed, removed)} for the kinds built before whose rows differ from the export's now."""
    found = {}
    for name, built in state.get("kinds", {}).items():
        if name not in items:
            continue
        if built.get("layout") != LAYOUT:
            found[name] = (0, len(items[name]), 0)
            continue
        old = built.get("entries") or {}
        now = entries(items[name])
        new = sum(1 for key in now if key not in old)
        changed = sum(1 for key in now if key in old and old[key] != now[key])
        removed = sum(1 for key in old if key not in now)
        if new or changed or removed:
            found[name] = (new, changed, removed)
    return found


# ---------------------------------------------------------------------- from a key back to the row

_by_key = {"catalog": None, "rows": {}}


def row_for_key(root, key):
    """The Find Model row a library key stands for, or None."""
    loaded = catalog.load(root)
    if _by_key["catalog"] is not loaded:
        _by_key["rows"] = {catalog.library_key(row, root): row for row in loaded.rows if not row.missing}
        _by_key["catalog"] = loaded
    return _by_key["rows"].get(key)


def pick_of(row):
    """([(path, label)], look) as Find Model puts the row in the parts list."""
    labels = row.labels or [row.name] + [""] * (len(row.files) - 1)
    return [(str(f), label) for f, label in zip(row.files, labels)], getattr(row, "look", "") or ""


def make_build(kind_name, items):
    """The `asset_library.Build` writing one kind, its digest and per-row entries kept for the next Check."""
    kind = BY_NAME[kind_name]
    found = entries(items)
    counts = {}
    for item in items:
        counts[item["catalog"]] = counts.get(item["catalog"], 0) + 1
    return asset_library.Build(kind.name, kind.file_stem, kind.top, items, digest(found),
                               extra={"entries": found, "catalogs": counts, "layout": LAYOUT})


def build_kinds(root, names):
    """Write the named kinds at once (no timer). Returns {kind: file}."""
    items, _missing = all_items(root)
    written = {name: make_build(name, items[name]).finish() for name in names if name in items}
    from ..vehicle import wrap_library
    wrap_library.ensure_shared_catalogs()
    return written


# ---------------------------------------------------------------------- a character's split parts

def part_name(base, path):
    """A split part's own name, after its model's (`Up1` of `R2T1DaniyaMd10011_Up1`)."""
    stem, model = catalog.stem_of(path), catalog.stem_of(base)
    return stem[len(model):].lstrip("_") if stem.lower().startswith(model.lower()) else stem


def split_choices(row):
    """The Parts choice of a character row, or None when the model has no split parts with a `Body`: see
    `choices_of`."""
    if kind_of(row) != "characters" or len(row.files) != 1:
        return None
    return choices_of(row.files[0])


def character_model(root, key):
    """The model file of a character tile, read from its key alone (a character's key is its model's package path),
    in the export's own letter case; None when the export does not hold it. Needs no built catalog, so the click's
    dialog opens at once."""
    root = Path(root)
    path = root / (key + ".uemodel")
    if not path.is_file():
        return None
    try:
        return root / path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return path


def choices_of(model):
    """The Parts choice of a character model file, or None when it has no split parts with a `Body`:
    {"base": the Body part, "groups": [(name, [paths])] alternatives that differ only by a trailing number (one of
    each is imported), "others": [paths] each its own choice, off by default}."""
    found = catalog.Catalog.parts_of(model)
    base = next((p for p in found if part_name(model, p).lower() == BASE_PART), None)
    if base is None:
        return None
    groups = {}
    for path in found:
        if path != base:
            groups.setdefault(PART_NUMBER.sub("", part_name(model, path)), []).append(path)
    return {"base": base, "groups": [(g, paths) for g, paths in sorted(groups.items()) if len(paths) > 1],
            "others": [paths[0] for _g, paths in sorted(groups.items()) if len(paths) == 1]}


def parts_pick(choices, alternatives=(), others=()):
    """The files the Parts choice imports: the Body part, the chosen file of each alternative group (its first when
    none is given), then the chosen other parts."""
    chosen = {Path(p) for p in alternatives}
    picked = [choices["base"]]
    for _name, paths in choices["groups"]:
        picked.append(next((p for p in paths if p in chosen), paths[0]))
    picked += [p for p in choices["others"] if p in {Path(o) for o in others}]
    return picked


# ---------------------------------------------------------------------- the shelf's views

def views(state):
    """[(identifier, label, tiles)] the shelf can show, one at a time: each built kind, a big kind per sub-catalog.
    An identifier is the kind's name, or `<kind>|<catalog id>[;<catalog id>...]`."""
    found = []
    for kind in KINDS:
        built = state.get("kinds", {}).get(kind.name)
        if not built:
            continue
        count = built.get("count", 0)
        per = built.get("catalogs") or {}
        if count <= SPLIT_OVER or len(per) < 2:
            found.append((kind.name, kind.label, count))
            continue
        small = []
        for path, tiles in sorted(per.items(), key=lambda kv: (-kv[1], kv[0].lower())):
            if tiles < GROUP_UNDER:
                small.append(path)
                continue
            found.append(("%s|%s" % (kind.name, asset_library.catalog_id(path)),
                          "%s · %s" % (kind.label, path.rsplit("/", 1)[-1]), tiles))
        if small:
            found.append(("%s|%s" % (kind.name, ";".join(asset_library.catalog_id(p) for p in small)),
                          "%s · Other" % kind.label, sum(per[p] for p in small)))
    return found


def view_filter(identifier, state):
    """The catalog ids a view shows: a sub-catalog view's own, a kind's every catalog (its top one for a kind built
    before per-catalog counts were kept). The shelf filters by catalog id alone: Blender hands it the id cheaply,
    while an asset's file path costs about 70 times as much to read, and the ids are uuid5s of this library's own
    catalog paths, so no other library's asset has one."""
    kind, _sep, ids = str(identifier).partition("|")
    if ids:
        return set(ids.split(";"))
    if kind not in BY_NAME:
        return set()
    paths = (state.get("kinds", {}).get(kind) or {}).get("catalogs") or {BY_NAME[kind].top: 0}
    return {asset_library.catalog_id(path) for path in paths}
