"""The package: its name, its version, its own shader files, and the version those files carry.

The add-on, the shader .blend, the effect compendium .blend and the world .blend are released together under one
version number.
Each .blend carries that number in a small text block, `VERSION_TEXT`, which holds JSON:

    {"part": "shader", "version": "1.0.0"}

`part` is `shader`, `compendium` or `world` (the scene masters and map groups that map import appends). The add-on
reads the mark
to tell the user when a file is older than the add-on, and to find the compendium by what it is rather than by its
file name. A file without the mark still works; the report says that its version is not known.

The three files ship in the add-on's `shader` folder and are used from there (`shipped`), unless the Preferences name
others (`prefs.blend_choice`).
"""

import json
import tomllib
from pathlib import Path

import bpy

from . import paths

PRODUCT = "Resonance Toolkit"
LOG = "Resonance Toolkit: "           # the console prefix
SIDEBAR_TAB = "RK WuWa"               # the 3D Viewport sidebar tab every panel sits in
VERSION_TEXT = "ResonanceToolkit_Version"
SHADER, COMPENDIUM, WORLD = "shader", "compendium", "world"

# The oldest shader, compendium and world files this add-on works with. Raised when a release needs groups the older
# files lack; the same major version is required as well. At a release it is the release's version, and the three
# .blend files are marked with it.
FILES_NEED = (1, 0, 0)

# The file names the package ships with, then the older names, tried in that order beside the shader file.
FILE_NAMES = {
    SHADER: ("ResonanceToolkit_Shader.blend", "GustlingWaters_V2.blend"),
    COMPENDIUM: ("ResonanceToolkit_Compendium.blend", "GW_EffectCompendium.blend"),
    WORLD: ("ResonanceToolkit_World.blend",),
}
LABELS = {SHADER: "the shader .blend", COMPENDIUM: "the effect compendium", WORLD: "the world .blend"}

UPDATE_HINT = "install the shader files from the same package as this add-on"
# For a report line about a group or input the file lacks.
OLDER_COMPENDIUM = "the effect compendium is older than this add-on: " + UPDATE_HINT
OLDER_SHADER = "the shader .blend is older than this add-on: " + UPDATE_HINT

_MANIFEST = Path(__file__).resolve().parent.parent / "blender_manifest.toml"
SHADER_FOLDER = Path(__file__).resolve().parent.parent / "shader"
_marks = {}     # {path: (mtime, mark or None)}


def addon_version():
    """The add-on's version from its manifest, as text ("1.0.0"), or "" when it cannot be read."""
    try:
        with open(_MANIFEST, "rb") as handle:
            return str(tomllib.load(handle).get("version", ""))
    except (OSError, ValueError):
        return ""


def parse(version):
    """(major, minor, patch) for "1.2.3"; None for anything else."""
    try:
        numbers = tuple(int(n) for n in str(version).strip().split("."))
    except ValueError:
        return None
    return (numbers + (0, 0, 0))[:3] if numbers else None


def text_of(version):
    return ".".join(str(n) for n in version)


def mark(blend):
    """The file's version mark as a dict ({"part", "version"}), or None when it has none or cannot be read.

    Only the small text block is linked, read and removed again; the answer is kept until the file changes.
    """
    blend = paths.to_path(blend)
    if blend is None or not blend.is_file():
        return None
    key = str(blend)
    stamp = blend.stat().st_mtime
    cached = _marks.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    found = None
    try:
        with bpy.data.libraries.load(key, link=False) as (source, _target):
            present = VERSION_TEXT in source.texts
        if present:
            had = {lib.name for lib in bpy.data.libraries}
            had_texts = set(bpy.data.texts)     # a text the file already linked from there stays
            with bpy.data.libraries.load(key, link=True) as (_source, target):
                target.texts = [VERSION_TEXT]
            text = target.texts[0] if target.texts else None
            if text is not None:
                library = text.library
                try:
                    found = json.loads(text.as_string())
                except ValueError:
                    found = None
                if text not in had_texts:
                    bpy.data.texts.remove(text)
                if library is not None and library.name not in had:
                    bpy.data.libraries.remove(library)
    except Exception:
        found = None
    if not isinstance(found, dict):
        found = None
    _marks[key] = (stamp, found)
    return found


def is_part(blend, part):
    found = mark(blend)
    return found is not None and found.get("part") == part


def check(blend, part):
    """One report line when `blend` (the `part` file) is not one this add-on knows to work with; "" when it is."""
    blend = paths.to_path(blend)
    if blend is None:
        return ""
    label = "%s (%s)" % (LABELS[part], blend.name)
    found = mark(blend)
    if found is None:
        return ("%s carries no version, so it may be older than this add-on (%s); if effects or switches are "
                "missing, %s" % (label, addon_version() or "unknown version", UPDATE_HINT))
    if found.get("part") != part:
        return "%s is marked as the %s file of the package, not the %s file" % (label, found.get("part"), part)
    have = parse(found.get("version"))
    need = FILES_NEED
    if have is None:
        return "%s has an unreadable version (%s)" % (label, found.get("version"))
    if have[0] != need[0] or have < need:
        return ("%s is version %s; this add-on (%s) needs %s or later with the same first number: %s"
                % (label, text_of(have), addon_version() or "unknown version", text_of(need), UPDATE_HINT))
    return ""


def name_of(blend, part):
    """How a report line names the file: its label and, when known, its file name."""
    blend = paths.to_path(blend)
    return "%s (%s)" % (LABELS[part], blend.name) if blend is not None else LABELS[part]


def shipped(part):
    """The `part` file in the add-on's own `shader` folder, or None when this copy of the add-on has none."""
    path = SHADER_FOLDER / FILE_NAMES[part][0]
    return path if path.is_file() else None


def named_beside(shader_blend, part):
    """The `part` file in the shader file's folder under one of its known file names, or None. Opens no file."""
    shader_blend = paths.to_path(shader_blend)
    if shader_blend is None:
        return None
    for name in FILE_NAMES[part]:
        candidate = shader_blend.parent / name
        if candidate.is_file() and candidate != shader_blend:
            return candidate
    return None


def beside(shader_blend, part):
    """The `part` file in the shader file's folder: a known file name first, then any .blend marked as that part.
    None when there is none."""
    shader_blend = paths.to_path(shader_blend)
    if shader_blend is None:
        return None
    named = named_beside(shader_blend, part)
    if named is not None:
        return named
    try:
        others = sorted(p for p in shader_blend.parent.glob("*.blend") if p != shader_blend)
    except OSError:
        return None
    for candidate in others[:40]:
        if is_part(candidate, part):
            return candidate
    return None
