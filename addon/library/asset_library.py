"""The asset library's files: its folder, the Preferences entry, the shared catalogs file, the state file, the
previews, and the writing of one kind's `.blend`.

An asset is a small material with no node tree, marked as an asset: its name is what the shelf prints under the
tile, its preview the picture, its catalog the shelf tab. A click is answered by our own operator (it reads the
asset's file and name), so the material itself is never used.

One `.blend` per kind, written or deleted on its own. The catalogs file is shared by every kind: a build reads it,
replaces only its own kind's lines and writes it back, so another kind's tabs survive. Catalog ids are a uuid5 of
the cleaned catalog path, so they are the same on every machine and every rebuild (the shelf stores which tabs are
on by id).

A kind is written by a `Build`, a few hundred assets per step (the panel's operator runs the steps from a timer, so
Blender stays responsive and Cancel works); the file is written beside the old one and swapped in only when complete,
so a cancelled build or a closed Blender keeps the previous file.
"""

import json
import os
import time
import uuid
from pathlib import Path

import bpy
import numpy as np

LIBRARY_NAME = "WuWa Models"
# Every catalog of the library sits under this one, so in Blender's "All Libraries" view the library's tabs never
# merge with catalogs of the same name the user keeps in their own libraries.
ROOT_CATALOG = "Wuthering Waves"
FOLDER = "asset_library"
ADDON_FOLDER = "ww_setup"
CATALOG_FILE = "blender_assets.cats.txt"
STATE_FILE = "library_state.json"
NAMESPACE = uuid.UUID("0b8f6a3e-41d2-4f61-9d0a-2f3c5e7a9b14")
PREVIEW_SIZE = 128
PER_STEP = 200
# Uncompressed: Blender reads each preview from the file on its own, and from a big compressed file that takes
# several times longer (the 1,182 tiles of the largest view: about 48 s compressed, 12-15 s not). The price is
# disk: about 0.086 MB per tile, against 0.013.
COMPRESS = False
# The triangle in a tile's corner that marks a generated (not game) picture.
MARK_SIZE = 18
MARK_COLOUR = (1.0, 1.0, 1.0, 0.85)
# Set by a test to keep its library out of the user's folder.
folder_override = None


# ---------------------------------------------------------------------- folder and Preferences

def folder(create=True):
    """The library's folder (made when missing and `create`)."""
    if folder_override is not None:
        path = Path(folder_override)
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path
    package = __package__.rsplit(".", 1)[0]
    try:
        return Path(bpy.utils.extension_path_user(package, path=FOLDER, create=create))
    except (ValueError, KeyError, TypeError):
        return Path(bpy.utils.user_resource("DATAFILES", path="%s/%s" % (ADDON_FOLDER, FOLDER), create=create))


def same_folder(a, b):
    return str(a).replace("\\", "/").rstrip("/").lower() == str(b).replace("\\", "/").rstrip("/").lower()


def entry_for(path):
    """The Preferences asset-library entry pointing at `path`, or None."""
    for library in bpy.context.preferences.filepaths.asset_libraries:
        if same_folder(library.path, path):
            return library
    return None


def registered():
    return entry_for(folder(create=False))


def register_library():
    """The Preferences entry, added when missing. Returns it."""
    entry = registered()
    if entry is None:
        entry = bpy.context.preferences.filepaths.asset_libraries.new(name=LIBRARY_NAME, directory=str(folder()))
    return entry


def kind_file(file_stem):
    return folder(create=False) / (file_stem + ".blend")


def files_present(state_file=STATE_FILE):
    """Whether a build has run here (cheap enough for a shelf's poll: one file test). `state_file`: the model
    library's, or the block catalog's (`block_catalog.STATE_FILE`)."""
    return (folder(create=False) / state_file).is_file()


def state():
    """The model library's state: `ready` (entry and files), `unregistered` (files but no entry: Preferences not
    saved, or reset), `missing` (an entry whose files are gone) or `not_set_up`. An entry the block catalog added
    before any model was built is `not_set_up`, not `missing`."""
    entry = registered()
    present = files_present()
    if entry is not None:
        if present:
            return "ready"
        from . import block_catalog
        return "not_set_up" if files_present(block_catalog.STATE_FILE) else "missing"
    return "unregistered" if present else "not_set_up"


def is_library_asset(asset, exclude=()):
    """Whether a shelf asset comes from a file of this library (not one of `exclude`, file names)."""
    path = Path(str(getattr(asset, "full_library_path", "") or ""))
    if not path.name or path.name.lower() in {name.lower() for name in exclude}:
        return False
    return same_folder(path.parent, folder(create=False))


def asset_reference(relative_identifier):
    """(file name, asset name) of an asset given by its identifier in the library (`weapons.blend/Material/Name`)."""
    parts = str(relative_identifier).replace("\\", "/").split("/")
    if len(parts) < 3:
        return "", parts[-1] if parts else ""
    return parts[0], "/".join(parts[2:])


# ---------------------------------------------------------------------- catalogs

def clean(name):
    """A catalog name as the catalogs file can hold it: `:` and `/` inside a name become `-`."""
    return str(name).replace(":", "-").replace("/", "-").replace("\\", "-").strip() or "-"


def catalog_path(parts):
    return "/".join(clean(p) for p in parts if p)


def catalog_id(path):
    return str(uuid.uuid5(NAMESPACE, path))


def read_catalogs(path=None):
    """{catalog id: catalog path} of the shared catalogs file."""
    path = path or folder(create=False) / CATALOG_FILE
    found = {}
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.count(":") < 2:
            continue
        cat_id, cat_path = line.split(":", 2)[:2]
        found[cat_id] = cat_path
    return found


def under_root(cat_path):
    return cat_path == ROOT_CATALOG or cat_path.startswith(ROOT_CATALOG + "/")


def write_catalogs(top, paths, ids=None):
    """Replace the catalogs under `top` (a kind's own top catalog) with `paths` and write the file back, keeping
    every other kind's lines. `ids` may give a path its own id (the wrap parts keep theirs). Lines outside the root
    catalog are dropped: the file is the library's own, and only an older build wrote such lines."""
    target = folder() / CATALOG_FILE
    kept = {cat_id: cat_path for cat_id, cat_path in read_catalogs(target).items()
            if under_root(cat_path) and cat_path != ROOT_CATALOG
            and cat_path != top and not cat_path.startswith(top + "/")}
    kept[catalog_id(ROOT_CATALOG)] = ROOT_CATALOG
    ids = ids or {}
    for cat_path in sorted(set(paths)):
        cat_path = cat_path.replace(":", "-")              # a `:` would end the line's path field
        kept[ids.get(cat_path) or catalog_id(cat_path)] = cat_path
    lines = ["# This is an Asset Catalog Definition file for Blender.", "", "VERSION 1", ""]
    for cat_id, cat_path in sorted(kept.items(), key=lambda kv: kv[1].lower()):
        lines.append("%s:%s:%s" % (cat_id, cat_path, cat_path.replace("/", "-")))
    target.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------- the state file

def load_state(state_file=STATE_FILE):
    """{"kinds": {kind: {digest, count, pictured, built, seconds, version}}, "names": {file: {name: key}}}."""
    path = folder(create=False) / state_file
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("kinds", {})
    data.setdefault("names", {})
    return data


def save_state(data, state_file=STATE_FILE):
    target = folder() / state_file
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temp, target)


def addon_version():
    try:
        import addon_utils
        package = __package__.rsplit(".", 1)[0]
        module = next((m for m in addon_utils.modules() if m.__name__ == package), None)
        info = addon_utils.module_bl_info(module) if module is not None else {}
        return ".".join(str(n) for n in info.get("version", ()))
    except Exception:
        return ""


# ---------------------------------------------------------------------- previews

def plain_tile(colour):
    """A square tile in one colour (RGBA floats, row 0 the bottom), for a model with no picture."""
    tile = np.empty((PREVIEW_SIZE, PREVIEW_SIZE, 4), np.float32)
    tile[:] = colour
    return tile


def picture_tile(path):
    """The picture of an image file scaled to fit the tile, letterboxed on transparent; None when it cannot be read."""
    try:
        image = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError:
        return None
    try:
        width, height = image.size
        if not width or not height:
            return None
        scale = PREVIEW_SIZE / max(width, height)
        new_width, new_height = max(1, round(width * scale)), max(1, round(height * scale))
        if (new_width, new_height) != (width, height):
            image.scale(new_width, new_height)
        pixels = np.empty(new_width * new_height * 4, np.float32)
        image.pixels.foreach_get(pixels)
    finally:
        bpy.data.images.remove(image)
    tile = np.zeros((PREVIEW_SIZE, PREVIEW_SIZE, 4), np.float32)
    left, bottom = (PREVIEW_SIZE - new_width) // 2, (PREVIEW_SIZE - new_height) // 2
    tile[bottom:bottom + new_height, left:left + new_width] = pixels.reshape(new_height, new_width, 4)
    return tile


def mark_generated(tile):
    """Paint the small triangle in the top-right corner that tells a generated picture from a game icon."""
    size = PREVIEW_SIZE
    for step in range(MARK_SIZE):
        row = size - 1 - step                   # row 0 is the bottom
        tile[row, size - MARK_SIZE + step:size] = MARK_COLOUR
    return tile


def set_preview(material, tile):
    preview = material.preview_ensure()
    preview.image_size = (PREVIEW_SIZE, PREVIEW_SIZE)
    preview.image_pixels_float.foreach_set(tile.ravel())


# ---------------------------------------------------------------------- writing a kind

class Build:
    """One kind's file written in steps. `items` are dicts: name, description, tags, catalog (path), picture (file
    or ""), generated (bool), colour (the plain tile's), key, and optionally tile (a ready preview, an RGBA float
    array of PREVIEW_SIZE squared, used before picture and colour). `step()` makes up to `PER_STEP` assets and returns
    whether more remain; `finish()` writes the file, the kind's catalogs and its state (`state_file`: the model
    library's, or the block catalog's); `cancel()` drops it all and keeps the old file."""

    def __init__(self, kind, file_stem, top, items, digest="", catalog_ids=None, extra=None, state_file=STATE_FILE):
        self.kind, self.file_stem, self.top, self.items = kind, file_stem, top, list(items)
        self.digest, self.catalog_ids, self.extra = digest, dict(catalog_ids or {}), dict(extra or {})
        self.state_file = state_file
        self.made, self.names, self.done, self.pictured = [], {}, 0, 0
        self.started = time.perf_counter()

    @property
    def total(self):
        return len(self.items)

    def unique_name(self, name):
        found, number = name, 2
        while found in self.names:
            found = "%s #%d" % (name, number)
            number += 1
        return found

    def step(self, count=PER_STEP):
        for item in self.items[self.done:self.done + count]:
            name = self.unique_name(item["name"])
            material = bpy.data.materials.new(name)
            material.asset_mark()
            data = material.asset_data
            data.description = item.get("description", "")
            data.catalog_id = self.catalog_ids.get(item["catalog"]) or catalog_id(item["catalog"])
            for tag in item.get("tags", ()):
                if tag:
                    data.tags.new(str(tag), skip_if_exists=True)
            tile = item.get("tile")
            if tile is not None:
                tile = tile.copy()
            elif item.get("picture"):
                tile = picture_tile(item["picture"])
            if tile is None:
                tile = plain_tile(item.get("colour", (0.3, 0.3, 0.3, 1.0)))
            else:
                self.pictured += 1
                if item.get("generated"):
                    mark_generated(tile)
            set_preview(material, tile)
            self.made.append(material)
            self.names[material.name] = item.get("key", "")
            self.done += 1
        return self.done < self.total

    def finish(self):
        """Write the file (beside the old one, then swapped in), the catalogs and the state. Returns the file."""
        while self.step():
            pass
        target = folder() / (self.file_stem + ".blend")
        temp = target.with_name(target.stem + ".building.blend")
        try:
            bpy.data.libraries.write(str(temp), set(self.made), fake_user=True, compress=COMPRESS)
        finally:
            self.drop()
        os.replace(temp, target)
        write_catalogs(self.top, [item["catalog"] for item in self.items], self.catalog_ids)
        data = load_state(self.state_file)
        data["kinds"][self.kind] = {"digest": self.digest, "count": self.total, "pictured": self.pictured,
                                    "built": time.strftime("%Y-%m-%d %H:%M"), "version": addon_version(),
                                    "seconds": round(time.perf_counter() - self.started, 2),
                                    "size": target.stat().st_size, **self.extra}
        data["names"][target.name] = self.names
        save_state(data, self.state_file)
        return target

    def drop(self):
        for material in self.made:
            if material.name in bpy.data.materials:
                bpy.data.materials.remove(material)
        self.made = []

    def cancel(self):
        self.drop()
        stale = folder(create=False) / (self.file_stem + ".building.blend")
        if stale.is_file():
            stale.unlink()


def key_of(file_name, asset_name, state_file=STATE_FILE):
    """The library key the state file holds for an asset, or ""."""
    return load_state(state_file)["names"].get(file_name, {}).get(asset_name, "")
