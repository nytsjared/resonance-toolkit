"""Name handling. Blender's `.001` suffixes are stripped before every comparison."""

import re

_DUPLICATE_SUFFIX = re.compile(r"\.\d{3}$")

# The mesh the importer builds, e.g. R2T1LuhesiMd10011_LOD0.
MESH_NAME = re.compile(r"^R2T1(?P<char>[A-Za-z]+)Md\d+_LOD0$")


def strip_suffix(name):
    """`Sphere.001` -> `Sphere`."""
    return _DUPLICATE_SUFFIX.sub("", name or "")


def same(first, second):
    return strip_suffix(first) == strip_suffix(second)


def same_asset(first, second):
    """Two UE asset names, compared as UE does: case-insensitively. A mesh JSON may spell a material otherwise than
    the material calls itself (Baizhi's `MI_R2T1BaiLianMd10011Bangs` slot holds `MI_R2T1BailianMd10011Bangs`)."""
    return strip_suffix(first).lower() == strip_suffix(second).lower()


def find(collection, name):
    """The first datablock in `collection` whose stripped name is `name`, or None."""
    for item in collection:
        if same(item.name, name):
            return item
    return None


def character_from_mesh(mesh_name):
    """`R2T1LuhesiMd10011_LOD0` -> `Luhesi`. Empty string when the name does not match."""
    match = MESH_NAME.match(strip_suffix(mesh_name))
    return match.group("char") if match else ""
