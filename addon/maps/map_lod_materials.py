"""Lighter levels share their nearest level's material: a game instance named `..._LOD1` (`_LOD2`, ...) that differs
from the instance without the suffix only in its level-of-detail switches is drawn with that instance's material, so a
render compiles and loads one material instead of two.

An instance whose level switch picks another template (far grass on its far template, with solid shadows) keeps its
own material.
"""

import re

from ..core import json_read
from . import map_materials

LEVEL = re.compile(r"^(?P<base>.+?)_LOD(?P<level>\d+)$", re.IGNORECASE)


def nearest_of(package):
    """The package path of the nearest level's instance for `package` named `..._LODn` (n >= 1), else None."""
    clean = json_read.clean_texture_path(package)
    head, separator, leaf = clean.rpartition("/")
    found = LEVEL.match(leaf)
    if found is None or int(found.group("level")) < 1:
        return None
    return head + separator + found.group("base")


def _level_switch(name):
    return "lod" in str(name).lower()


def same_but_levels(values, nearest_values):
    """True when two instances' values match in everything but their level-of-detail switches."""
    if (values.scalars != nearest_values.scalars or values.colors != nearest_values.colors
            or values.textures != nearest_values.textures):
        return False
    names = set(values.switches) | set(nearest_values.switches)
    return all(bool(values.switches.get(n)) == bool(nearest_values.switches.get(n))
               for n in names if not _level_switch(n))


def shared_package(ctx, package, row_of, values_of, template_of):
    """The nearest level's package whose material `package` draws with, or None to make its own. `row_of(package)` is
    the routing row (or None), `values_of(package, row)` its values, `template_of(row, values)` its template."""
    nearest = nearest_of(package)
    if nearest is None or map_materials.material_path(nearest, ctx.export_root) is None:
        return None
    row = row_of(package)
    if row is None or row_of(nearest) is not row:
        return None
    try:
        values, nearest_values = values_of(package, row), values_of(nearest, row)
    except Exception:
        return None
    if template_of(row, values) != template_of(row, nearest_values):
        return None
    return nearest if same_but_levels(values, nearest_values) else None
