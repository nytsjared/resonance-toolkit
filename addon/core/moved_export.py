"""The pictures of a saved scene whose export folder was moved or renamed.

A saved scene holds the full path of every exported picture. The ones that are gone are read from the export folder
chosen in the Preferences: when a scene opens, and when a folder is chosen or typed there. A picture that is still where the
scene says is left alone, as is one that is packed, linked or not from an export.
"""

import bpy

from . import paths

SOURCES = ("FILE", "SEQUENCE", "MOVIE")
last = {"found": 0, "missing": 0}       # what the last look did, for Choose Export Folder's message


def find_pictures(root):
    """Read the open scene's missing exported pictures from `root` (the folder holding `Client`): (how many were found
    there, how many are still missing)."""
    found, missing = 0, 0
    last.update(found=0, missing=0)
    root = paths.to_path(root)
    if root is None or not root.is_dir():
        return found, missing
    there = {}      # whether an old export folder still exists: one look each, not one per picture (a lost network
    #                 drive takes seconds to answer)
    for image in bpy.data.images:
        if image.source not in SOURCES or image.library is not None or image.packed_file or not image.filepath:
            continue
        stored = paths.to_path(image.filepath)
        old, inside = paths.split_export(stored)
        if old is None:
            continue
        if old not in there:
            there[old] = old.is_dir()
        if there[old] and stored.is_file():
            continue
        moved = root / inside
        if moved.is_file():
            image.filepath = str(moved)
            found += 1
        else:
            missing += 1
    last.update(found=found, missing=missing)
    return found, missing


def sentence():
    """What the last `find_pictures` did, in words; empty when there was nothing to do."""
    found, missing = last["found"], last["missing"]
    parts = ["%d picture%s of this scene found there" % (found, "" if found == 1 else "s")] if found else []
    parts += ["%d still missing" % missing] if missing else []
    return ", ".join(parts)


@bpy.app.handlers.persistent
def _on_load(*_args):
    from . import prefs
    if find_pictures(prefs.current_export_root())[0]:
        print("Resonance Toolkit: the export folder was moved: " + sentence())


def register():
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
