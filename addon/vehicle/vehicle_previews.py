"""Icons for the vehicle panel: the frame cards and the wrap and accessory icons (with the quality bar the wrap library also bakes), loaded once from the export."""

import bpy
import bpy.utils.previews

from . import vehicle_table as catalog
from . import wrap_library

_collection = None


def collection():
    global _collection
    if _collection is None:
        _collection = bpy.utils.previews.new()
    return _collection


def _store(key, width, height, pixels):
    previews = collection()
    preview = previews.get(key) or previews.new(key)
    preview.image_size = (width, height)
    preview.image_pixels_float = pixels
    return preview.icon_id


def frame_icon(root, row):
    """The frame card's icon id, or 0 when the export has no card. Blender makes the thumbnail from the file itself,
    which keeps the wide card's proportions on the square tile."""
    key = "frame_%s" % row.get("id")
    found = collection().get(key)
    if found is not None:
        return found.icon_id
    skin = catalog.skin_for(root, row)
    path = catalog.icon_file(root, skin, "skin") if skin is not None else None
    path = path or catalog.icon_file(root, row, "frame")
    if path is None:
        return 0
    return collection().load(key, str(path), "IMAGE").icon_id


def item_icon(root, row, prefix):
    """A wrap's or an accessory's icon id with its quality bar, or 0."""
    key = "%s_%s" % (prefix, row.get("id"))
    found = collection().get(key)
    if found is not None:
        return found.icon_id
    path = catalog.icon_file(root, row)
    if path is None:
        return 0
    return _store(key, *wrap_library.icon_pixels(path, row.get("quality")))


def wrap_icon(root, wrap_id):
    row = catalog.wrap(root, wrap_id)
    return item_icon(root, row, "wrap") if row is not None else 0


def accessory_icon(root, accessory_id):
    row = catalog.accessory(root, accessory_id)
    return item_icon(root, row, "accessory") if row is not None else 0


def register():
    collection()


def unregister():
    global _collection
    if _collection is not None:
        bpy.utils.previews.remove(_collection)
        _collection = None
