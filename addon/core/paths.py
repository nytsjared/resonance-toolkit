"""Path resolution. No Blender state is touched here.

The export root is the parent of the `Client` folder the model sits under, so that a JSON
path such as `Client/Content/Aki/Character/Role/...` joins straight onto it.
"""

import os
from pathlib import Path

CLIENT_DIR_NAME = "Client"
# The two folders at the top of an export, and what each of them holds.
TOP_DIR_NAMES, INNER_DIR_NAMES = ("client", "engine"), ("content", "plugins")


def to_path(value):
    """A `Path` for a user-entered string, or None for an empty one.

    Blender path fields hand back `//relative` paths and `~`; both are expanded.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        import bpy
        text = bpy.path.abspath(text)
    except (ImportError, AttributeError):
        pass
    return Path(os.path.abspath(os.path.expanduser(text)))


def find_export_root(model_path):
    """Walk up from the model file until a folder named `Client`; return its parent.

    None when there is no `Client` folder above the model.
    """
    model_path = to_path(model_path)
    if model_path is None:
        return None
    for parent in model_path.parents:
        if parent.name.lower() == CLIENT_DIR_NAME.lower():
            return parent.parent
    return None


def resolve_export_root(model_path, override=None):
    """The override if one is set, otherwise the auto-detected root.

    An override that does not exist is ignored, the same way a stored path that has gone
    missing is, so auto-detection still gets its turn.
    """
    override_path = to_path(override)
    if override_path is not None and override_path.is_dir():
        return override_path
    return find_export_root(model_path)


def split_export(path):
    """An exported file's path as (the folder holding `Client` and `Engine`, the rest from there on); (None, None) when
    it is in no export. A folder further up may be called Client too, so it is the last one that holds `Content`."""
    parts = path.parts if path is not None else ()
    names = [part.lower() for part in parts]
    for index in range(len(parts) - 2, 0, -1):
        if names[index] in TOP_DIR_NAMES and names[index + 1] in INNER_DIR_NAMES:
            return Path(*parts[:index]), Path(*parts[index:])
    return None, None


def relocate(stored, root):
    """A path a saved scene stored, as a Path: as it is while it exists; else the same file under `root` (the folder
    holding `Client`), when the stored path is in an export and the file is there; else as it is.

    This is how a scene keeps working after the export moved (another folder, another drive, another machine): the user
    picks the export folder again, and every stored model, clip and cues path is read from there.
    """
    path = to_path(stored)
    root = to_path(root)
    if path is None or root is None or path.exists():
        return path
    _old, inside = split_export(path)
    if inside is None:
        return path
    moved = root / inside
    return moved if moved.exists() else path


def exists(path):
    path = to_path(path)
    return path is not None and path.exists()


def display(path, missing="not set"):
    """A path for the panel, shortened from the left when it is long."""
    if not path:
        return missing
    text = str(path)
    return text if len(text) <= 48 else "..." + text[-45:]
