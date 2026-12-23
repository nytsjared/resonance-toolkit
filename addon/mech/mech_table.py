"""The export's mech table `WW_MechDIY.json`: the mech, its five part categories, the parts, the paint colours, the
paint zones and the game's recommended presets. Paths in it are package paths under the export root. This is the only
file that knows the table's field names.

A colour is the four paint zones' value for one part: `linear_rgb` is the game's 8-bit colour divided by 255, used as
a linear value.
"""

from pathlib import Path

from ..core import kinds

FILE = "Client/Content/Aki/WW_MechDIY.json"
TYPE_KEYS = {1: "head", 2: "torso", 3: "legs", 4: "thrusters", 5: "weapon"}
TYPE_IDS = {v: k for k, v in TYPE_KEYS.items()}
WHITE = (1.0, 1.0, 1.0, 1.0)


def table(root):
    if root is None:
        return None
    return kinds.read_json(Path(root) / FILE)


def rows(root, key):
    return list((table(root) or {}).get(key) or [])


def mechs(root):
    return rows(root, "mechs")


def mech(root, mech_id=None):
    found = mechs(root)
    return next((m for m in found if mech_id is None or m.get("id") == mech_id), None)


def part_types(root):
    return sorted(rows(root, "part_types"), key=lambda r: r.get("id", 0))


def part_type(root, key):
    return next((r for r in part_types(root) if r.get("id") == TYPE_IDS.get(key)), None)


def zones(root):
    return sorted(rows(root, "zones"), key=lambda r: r.get("id", 0))


def parts(root, key=None, mech_id=None):
    """Part rows of one category (by key: head, torso, legs, thrusters, weapon), default part first."""
    want = TYPE_IDS.get(key)
    found = [r for r in rows(root, "parts") if (want is None or r.get("part_type") == want)
             and (mech_id is None or mech_id in (r.get("mechs") or ()))]
    defaults = set(((mech(root, mech_id) or {}).get("default_parts") or {}).values())
    return sorted(found, key=lambda r: (r.get("id") not in defaults, r.get("id", 0)))


def part(root, part_id):
    return next((r for r in rows(root, "parts") if r.get("id") == part_id), None)


def default_part(root, key, mech_id=None):
    row = mech(root, mech_id)
    wanted = ((row or {}).get("default_parts") or {}).get(str(TYPE_IDS.get(key)))
    return part(root, wanted) if wanted else None


def color(root, color_id):
    return next((r for r in rows(root, "colors") if r.get("id") == color_id), None)


def rgba(row):
    """A colour row as linear RGBA, or white."""
    value = (row or {}).get("linear_rgb")
    return (float(value[0]), float(value[1]), float(value[2]), 1.0) if value and len(value) >= 3 else WHITE


def default_colors(root, part_row):
    """The four default zone colours of a part (the game's "no change" colours), as linear RGBA."""
    return [rgba(color(root, c)) for c in (part_row or {}).get("default_colors") or ()][:4]


def presets(root, mech_id=None):
    found = [r for r in rows(root, "presets") if mech_id is None or r.get("mech") == mech_id]
    return sorted(found, key=lambda r: (r.get("sort", 0), r.get("id", 0)))


def preset(root, preset_id):
    return next((r for r in rows(root, "presets") if r.get("id") == preset_id), None)


def preset_choice(root, preset_row, key):
    """(part row, [four linear RGBA]) the preset sets for one category."""
    entry = next((p for p in (preset_row or {}).get("parts") or () if p.get("part_type") == TYPE_IDS.get(key)), None)
    if entry is None:
        return None, []
    colors = entry.get("zone_colors") or {}
    return part(root, entry.get("part")), [rgba(color(root, colors.get(str(z)))) for z in (1, 2, 3, 4)]


def fixed_attachments(root):
    return rows(root, "fixed_attachments")


def label(row):
    return (row or {}).get("name_en") or str((row or {}).get("id", ""))


def package_file(root, package, extension):
    if root is None or not package:
        return None
    path = Path(root) / (package + extension)
    return path if path.is_file() else None


def icon_file(root, row, size="icon_80"):
    """The row's icon `.png`; the given size first, then the other sizes the row names."""
    icons = (row or {}).get("icons") or {}
    for key in (size, "icon_160", "icon", "card", "avatar"):
        found = package_file(root, icons.get(key), ".png")
        if found is not None:
            return found
    return None


def slots_of(part_row):
    """[(mesh package, attach dict, [(slot index, slot name, material package)])] of one part."""
    return [(m.get("mesh"), m.get("attach") or {}, [(s.get("index"), s.get("slot"), s.get("material"))
                                                    for s in m.get("slots") or ()])
            for m in (part_row or {}).get("meshes") or ()]
