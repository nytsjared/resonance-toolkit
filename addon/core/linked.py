"""Reading another .blend through a link that is taken away again.

`begin(path)` before `bpy.data.libraries.load(path, link=True)`, `end(state)` in the `finally`. Everything the read
linked goes, and nothing the file had before: a library the file already linked keeps its own data, and a new
library is removed whole.
"""

from pathlib import Path

import bpy

KINDS = ("materials", "node_groups", "images", "textures", "texts", "objects", "meshes", "collections", "scenes",
         "worlds", "curves", "lights", "cameras")


def _same_file(library, path):
    try:
        return Path(bpy.path.abspath(library.filepath)).resolve() == Path(str(path)).resolve()
    except (OSError, ValueError):
        return False


def _linked():
    for kind in KINDS:
        for block in getattr(bpy.data, kind, ()):
            if block.library is not None:
                yield block


def drop_empty_libraries(path):
    """A library entry for `path` that holds nothing: an append leaves one, and a later link would land in it and
    stay. A library the file still uses is left alone."""
    held = {block.library for block in _linked()}
    for library in [lib for lib in bpy.data.libraries if _same_file(lib, path) and lib not in held]:
        bpy.data.libraries.remove(library)


def begin(path):
    """What the file links before a read of `path`."""
    drop_empty_libraries(path)
    return set(bpy.data.libraries), {block.as_pointer() for block in _linked()}


def end(state):
    """Remove what was linked since `begin`."""
    libraries, blocks = state
    added = [block for block in _linked() if block.as_pointer() not in blocks and block.library in libraries]
    if added:
        bpy.data.batch_remove(added)
    for library in [lib for lib in bpy.data.libraries if lib not in libraries]:
        bpy.data.libraries.remove(library)
