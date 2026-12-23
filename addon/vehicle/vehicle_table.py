"""The export's vehicle tables: frames, wraps and accessories from `WW_VehicleDIY.json`, which the FModel fork's
Essentials > Model names writes beside the other name tables.

Every path in the table is a package path (`Client/Content/Aki/...`) under the export root. A wrap belongs to one
part of the bike: the left side (`AL`), the right side (`AR`) or the body (`B`); the two sides are picked on their
own, as in the game. An accessory belongs to one of two accessory parts, one item each.
"""

from pathlib import Path

from ..core import kinds

FILE = "Client/Content/Aki/WW_VehicleDIY.json"
PARTS = ("AL", "AR", "B")
PART_LABELS = {"AL": "Left side", "AR": "Right side", "B": "Body"}
PART_LETTERS = {"AL": "L", "AR": "R", "B": "B"}
ACCESSORY_PARTS = (1, 2)
QUALITY_NAMES = {4: "Purple", 5: "Orange"}
# The standard bike's own blueprint may store no model: it takes the model and parts of the blueprint it is built on.
STANDARD_FRAME = 89400001
STANDARD_MESH = "Client/Content/Aki/Character/Vehicle/Motor/Model/EMotorcycleMd10011"
STANDARD_BLUEPRINT = "Client/Content/Aki/Character/Vehicle/Motor/BP_Motor_BaseVehicle"
# Whose bike each frame is, for the tooltip.
FRAME_OWNERS = {89400002: "Aemeath", 89400003: "Hiyuki", 89400004: "Yangyang", 89400005: "Mengzhou"}


def table(root):
    """The parsed table, cached until the file changes; None when the export has none."""
    if root is None:
        return None
    return kinds.read_json(Path(root) / FILE)


def rows(root, key):
    return list((table(root) or {}).get(key) or [])


def frames(root):
    return sorted((_completed(root, r) for r in rows(root, "frames")), key=lambda r: (r.get("sort", 0), r.get("id", 0)))


def _completed(root, row):
    """The frame's row; the standard bike's with the model and blueprint its table row lacks (a copy, the loaded
    table stays as it is)."""
    if row.get("id") != STANDARD_FRAME or row.get("mesh"):
        return row
    row = dict(row, mesh=STANDARD_MESH)
    own = row.get("blueprint")
    if not own or not (Path(root) / (own + ".json")).is_file():
        row["blueprint"] = STANDARD_BLUEPRINT
    return row


def frame(root, frame_id):
    return next((r for r in frames(root) if r.get("id") == frame_id), None)


def skin_for(root, row):
    """The skin row that names this frame when the frame's own name is shared with another frame (the game's frame
    table calls both Hiyuki's and Yangyang's bike "Crystal Sky"; Yangyang's is the skin "Nightveil Piercer"), or
    None."""
    name = row.get("name_en")
    if not name or sum(1 for r in frames(root) if r.get("name_en") == name) < 2:
        return None
    return next((s for s in rows(root, "skins") if s.get("frame") == row.get("id") and s.get("name_en")), None)


def frame_label(row, root=None):
    """The bike's name as the game shows it: the frame's, or its skin's where two frames share a name."""
    skin = skin_for(root, row) if root is not None else None
    return (skin or row).get("name_en") or Path(row.get("mesh") or "").name


def frame_owner(row):
    return FRAME_OWNERS.get(row.get("id"), "")


def wraps(root, part=None):
    found = [r for r in rows(root, "wraps") if part is None or r.get("part_name") == part]
    return sorted(found, key=lambda r: (PARTS.index(r["part_name"]) if r.get("part_name") in PARTS else 9,
                                        r.get("sort", 0), r.get("id", 0)))


def wrap(root, wrap_id):
    return next((r for r in rows(root, "wraps") if r.get("id") == wrap_id), None)


def wrap_labels(root):
    """{wrap id: "L · Student Abby!"}: the part letter first, so it shows when a long name is cut off; a second
    wrap of one part with the same name gets its id after it."""
    labels, seen = {}, set()
    for row in wraps(root):
        label = "%s · %s" % (PART_LETTERS.get(row.get("part_name"), "?"), row.get("name_en") or row.get("id"))
        if label in seen:
            label = "%s #%s" % (label, row.get("id"))
        seen.add(label)
        labels[row["id"]] = label
    return labels


def accessories(root, part=None):
    found = [r for r in rows(root, "accessories") if part is None or r.get("part") == part]
    return sorted(found, key=lambda r: (r.get("sort", 0), r.get("id", 0)))


def accessory(root, accessory_id):
    return next((r for r in rows(root, "accessories") if r.get("id") == accessory_id), None)


def accessory_label(row):
    return (row.get("name_en") or str(row.get("id"))).strip('"')


def quality_name(row):
    return QUALITY_NAMES.get(row.get("quality"), "")


def package_file(root, package, extension):
    """The file of a package path, or None when it is not on disk."""
    if root is None or not package:
        return None
    path = Path(root) / (package + extension)
    return path if path.is_file() else None


def icon_file(root, row, size="icon_80"):
    """The row's icon `.png`, the given size first, then any other the row names."""
    icons = row.get("icons") or {}
    for key in (size, "icon_160", "icon", "frame", "skin", "large"):
        found = package_file(root, icons.get(key), ".png")
        if found is not None:
            return found
    return None


def frame_for_mesh(root, mesh_path):
    """The frame row whose mesh is this `.uemodel`, or None."""
    stem = Path(mesh_path).stem
    return next((r for r in frames(root) if Path(r.get("mesh") or "").name == stem), None)
