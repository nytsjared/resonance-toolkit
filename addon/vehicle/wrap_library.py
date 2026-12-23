"""The wrap library: one small material per wrap, marked as an asset with the game's icon as its preview, so the
viewport's asset shelf can show every wrap as a picture to click.

The materials only carry the wrap: name ("L · Student Abby!", the part letter first), id (the asset description),
quality (a tag, and a coloured bar along the bottom of the preview), part (the catalog). They have no node tree; a
click fills the part's own material from the wrap's game material (`wraps.apply_wrap`), nothing is appended.

The library is a `.blend` written to the add-on's user folder, which survives add-on updates, and registered in
Preferences > File Paths > Asset Libraries only when the user asks (Set Up Wrap Library). Once the model asset library
is set up, the wraps are `wraps.blend` in its folder, under its catalogs file and Preferences entry; the old file,
folder and entry are removed then (`move_to_model_library`), never at start-up.
"""

import shutil

import uuid
from pathlib import Path

import bpy

from . import vehicle_table as catalog

LIBRARY_NAME = "WuWa Vehicle Wraps"
FILE_NAME = "ww_vehicle_wraps.blend"
SHARED_FILE = "wraps.blend"
SHARED_TOP = "Wuthering Waves/Vehicle wraps"        # under the model library's root catalog
CATALOG_FILE = "blender_assets.cats.txt"
FOLDER = "wrap_library"
ADDON_FOLDER = "ww_setup"
# Set by a test to keep its library out of the user's folder.
folder_override = None
# Stable catalog ids, one per part: the same on every machine and every rebuild.
NAMESPACE = uuid.UUID("6f1c2a52-8f8e-4c55-9a57-5d4b9d2f7a10")
QUALITY_BAR = {4: (0.627, 0.439, 0.910, 1.0), 5: (0.910, 0.635, 0.235, 1.0)}
BAR_ROWS = 5


def catalog_id(part):
    return str(uuid.uuid5(NAMESPACE, "wraps/" + part))


def folder(create=True):
    """The old library's own folder (made when missing and `create`)."""
    if folder_override is not None:
        if create:
            Path(folder_override).mkdir(parents=True, exist_ok=True)
        return Path(folder_override)
    package = __package__.rsplit(".", 1)[0]
    try:
        return Path(bpy.utils.extension_path_user(package, path=FOLDER, create=create))
    except (ValueError, KeyError, TypeError):
        return Path(bpy.utils.user_resource("DATAFILES", path="%s/%s" % (ADDON_FOLDER, FOLDER), create=create))


def shared():
    """The model asset library module when the wraps live in its folder, else None."""
    if folder_override is not None:
        return None                     # a test's own library of its own
    from ..library import asset_library
    return asset_library if (asset_library.folder(create=False) / SHARED_FILE).is_file() else None


def in_use():
    """(the wrap file the shelf reads, its Preferences entry or None). The model library's `wraps.blend` when that
    library is registered; else the old library when its own entry is there (Preferences not saved after the model
    library's Set Up, or set up before it); else whichever file exists, unregistered."""
    found = shared()
    if found is not None and found.registered() is not None:
        return found.folder(create=False) / SHARED_FILE, found.registered()
    old = legacy_entry()
    if old is not None:
        return folder(create=False) / FILE_NAME, old
    if found is not None:
        return found.folder(create=False) / SHARED_FILE, None
    return folder(create=False) / FILE_NAME, None


def library_file():
    return in_use()[0]


def registered():
    """The Preferences entry of the wrap file in use, or None."""
    return in_use()[1]


def legacy_entries():
    """Every Preferences entry pointing at the old library's own folder ("WuWa Vehicle Wraps", ".001", ...)."""
    target = str(folder(create=False)).replace("\\", "/").rstrip("/").lower()
    return [library for library in bpy.context.preferences.filepaths.asset_libraries
            if str(library.path).replace("\\", "/").rstrip("/").lower() == target]


def legacy_entry():
    """The old entry of its own, or None."""
    found = legacy_entries()
    return found[0] if found else None


def tidy_entries():
    """Remove the old folder's extra entries (an earlier Set Up Wrap Library added one per click), and all of them
    once the wraps are read from the registered model library. Returns how many were removed."""
    found = legacy_entries()
    model = shared()
    keep = 0 if model is not None and model.registered() is not None else 1
    libraries = bpy.context.preferences.filepaths.asset_libraries
    for entry in found[keep:]:
        libraries.remove(entry)
    return max(0, len(found) - keep)


def state():
    """`ready`, `not_set_up` (no file or no entry) or `missing` (an entry whose file is gone)."""
    entry = registered()
    if entry is None:
        return "not_set_up"
    return "ready" if library_file().is_file() else "missing"


def is_library_asset(asset):
    """Whether a shelf asset comes from this library."""
    path = str(getattr(asset, "full_library_path", "") or "").replace("\\", "/").rstrip("/").lower()
    # Only the wrap file in use, so the wraps never show twice while both libraries are registered.
    return path == str(library_file()).replace("\\", "/").lower()


def wrap_id_of(asset):
    """The wrap id an asset carries, or None."""
    text = str(getattr(getattr(asset, "metadata", None), "description", "") or "").strip()
    return int(text) if text.isdigit() else None


def wrap_id_named(root, relative_identifier):
    """The wrap id of an asset given by its identifier in the library (`.../Material/L · Student Abby!`), or None."""
    name = str(relative_identifier).replace("\\", "/").rsplit("/", 1)[-1]
    return next((wrap_id for wrap_id, label in catalog.wrap_labels(root).items() if label == name), None)


def icon_pixels(path, quality=None):
    """(width, height, RGBA floats) of a `.png`, with the quality bar painted along its bottom rows."""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    colour = QUALITY_BAR.get(quality)
    if colour is not None:
        for y in range(min(BAR_ROWS, height)):            # row 0 is the bottom
            for x in range(width):
                start = (y * width + x) * 4
                pixels[start:start + 4] = colour
    return width, height, pixels


def write_catalogs(path):
    lines = ["# This is an Asset Catalog Definition file for Blender.", "", "VERSION 1", ""]
    for part in catalog.PARTS:
        label = catalog.PART_LABELS[part]
        lines.append("%s:%s:%s" % (catalog_id(part), label, label))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def build(root, report, into_model_library=False):
    """Write the library file and its catalogs (with `into_model_library`, `wraps.blend` in the model library's
    folder, its catalogs merged into the shared file under "Vehicle wraps"). Returns the number of wraps written."""
    rows = catalog.wraps(root)
    if not rows:
        report.warn("setup", "the export has no vehicle table (%s), so there is no wrap to put in the library"
                             % catalog.FILE)
        return 0
    labels = catalog.wrap_labels(root)
    made = []
    try:
        for row in rows:
            material = bpy.data.materials.new(labels[row["id"]])
            material.asset_mark()
            data = material.asset_data
            data.description = str(row["id"])
            data.catalog_id = catalog_id(row["part_name"])
            quality = catalog.quality_name(row)
            if quality:
                data.tags.new(quality.lower())
            icon = catalog.icon_file(root, row, "icon_160")
            if icon is not None:
                width, height, pixels = icon_pixels(icon, row.get("quality"))
                preview = material.preview_ensure()
                preview.image_size = (width, height)
                preview.image_pixels_float = pixels
            else:
                report.warn("texture", "no icon for wrap %s, so its tile is blank" % row["id"])
            made.append(material)
        if into_model_library:
            from ..library import asset_library
            target = asset_library.folder() / SHARED_FILE
            bpy.data.libraries.write(str(target), set(made), fake_user=True, compress=True)
            write_shared_catalogs()
        else:
            target = folder() / FILE_NAME
            bpy.data.libraries.write(str(target), set(made), fake_user=True)
            write_catalogs(target.parent / CATALOG_FILE)
    finally:
        for material in made:
            bpy.data.materials.remove(material)
    return len(made)


def register_library():
    """The Preferences entry, added when missing: the model library's when the wraps live there. Returns it."""
    found = shared()
    if found is not None:
        return found.register_library()
    entry = legacy_entry()
    if entry is None:
        entry = bpy.context.preferences.filepaths.asset_libraries.new(name=LIBRARY_NAME, directory=str(folder()))
    return entry


def shared_catalog_paths():
    """{catalog path: id} of the wrap parts in the model library ("Wuthering Waves/Vehicle wraps/Left side", ...), the
    ids the parts always had."""
    return {"%s/%s" % (SHARED_TOP, catalog.PART_LABELS[part]): catalog_id(part) for part in catalog.PARTS}


def write_shared_catalogs():
    from ..library import asset_library
    paths = shared_catalog_paths()
    asset_library.write_catalogs(SHARED_TOP, list(paths), paths)


def ensure_shared_catalogs():
    """Write the wrap parts' catalogs into the model library's catalogs file when its `wraps.blend` is there and they
    are missing (a library moved under the root catalog lost them: the wraps showed only under All). Returns whether
    it wrote them."""
    found = shared()
    if found is None:
        return False
    have = found.read_catalogs()
    if all(have.get(cat_id) == path for path, cat_id in shared_catalog_paths().items()):
        return False
    write_shared_catalogs()
    return True


def move_to_model_library():
    """Remove the old library of its own: its Preferences entry and its folder's two files (the folder too when
    nothing else is in it). Called after the wraps were written into the model library."""
    libraries = bpy.context.preferences.filepaths.asset_libraries
    for entry in legacy_entries():
        libraries.remove(entry)
    old = folder(create=False)
    for name in (FILE_NAME, CATALOG_FILE, CATALOG_FILE + "~"):
        if (old / name).is_file():
            (old / name).unlink()
    if old.is_dir() and not any(old.iterdir()):
        shutil.rmtree(old, ignore_errors=True)
