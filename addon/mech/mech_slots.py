"""Which material goes on which slot of the mech's meshes, and which part category every mesh and material is.

The meshes ship with empty slots; the mech table names the material of each slot, including the fixed launchers that
hang on the torso. Everything here reads the table and nothing else, so it runs without Blender.
"""

from . import mech_dye, mech_table

FOLDER = "Client/Content/Aki/Character/MobilityKit/Mech/EMechaMd10011/Model/"
OUTLINE = "MI_EMechaMd10011_OL"
FALLBACK = "MI_EMechaMd10011Body01"         # the shoulder launchers' material when nothing names one
EMPTY = ("", "m_empty", "mi_empty", "m_raytrace_empty")


def leaf(package):
    return str(package or "").replace("\\", "/").rsplit("/", 1)[-1]


def name_rule(slot_name):
    """The mech material package for a slot name: `MI_Body01` -> `MI_EMechaMd10011Body01`, `OL_Body01` -> the
    outline material. None when the name follows neither pattern."""
    name = str(slot_name or "")
    if name.startswith("OL_"):
        return FOLDER + OUTLINE
    if name.startswith("MI_") and len(name) > 3:
        return FOLDER + "MI_EMechaMd10011" + name[3:]
    return None


def has_material(package):
    return leaf(package).lower() not in EMPTY


def _fixed_slots(row):
    """[(index, slot name, material package, guessed)] of a fixed attachment row."""
    found = []
    for slot in row.get("slots") or ():
        package, guessed = slot.get("material"), False
        if not has_material(package):
            package, guessed = (name_rule(slot.get("slot")) or FOLDER + FALLBACK), True
        found.append((slot.get("index"), slot.get("slot"), package, guessed))
    return found


def _all_entries(root):
    """[(mesh package, category, [(index, slot, package, guessed)], attach dict)] for every mesh of the table."""
    found = []
    for part_row in mech_table.rows(root, "parts"):
        category = mech_table.TYPE_KEYS.get(part_row.get("part_type"))
        for mesh, attach, slots in mech_table.slots_of(part_row):
            if mesh:
                found.append((mesh, category, [(i, s, m, False) for i, s, m in slots], attach))
    for row in mech_table.fixed_attachments(root):
        if row.get("mesh"):
            guess = "slot name" in str(row.get("materials_from") or "")
            slots = [(i, s, m, g or guess) for i, s, m, g in _fixed_slots(row)]
            attach = {"component": row.get("component"), "parent": row.get("parent"), "bone": row.get("bone")}
            found.append((row["mesh"], category_of_name(leaf(row["mesh"])) or "torso", slots, attach))
    return found


def slot_map(root):
    """{mesh package: [(slot index, slot name, material package)]} for every part mesh and launcher of the table."""
    return {mesh: [s[:3] for s in slots] for mesh, _c, slots, _a in _all_entries(root)}


def guessed(root):
    """The mesh packages with at least one slot whose material the table did not name outright."""
    return {mesh for mesh, _c, slots, _a in _all_entries(root) if any(s[3] for s in slots)}


def slot_override(root, mesh_package):
    """{slot index: material package} for one mesh, in the form `ctx.slot_override` takes. {} for an unknown mesh."""
    for mesh, _category, slots, _attach in _all_entries(root):
        if mesh == mesh_package:
            return {i: m for i, _s, m, _g in slots if i is not None and m}
    return {}


def category_of_name(name):
    """The part category a mech mesh or material name belongs to (`mech_dye.part_of_slot`), or None."""
    return mech_dye.part_of_slot(name or "")


def categories(root):
    """{mesh package: part category} for every mesh of the table; launchers hang on the torso."""
    return {mesh: category for mesh, category, _s, _a in _all_entries(root)}


def category_of(root, mesh_package=None, material_package=None):
    """The part category of a mesh, else of a material; None when neither is known (an outline material alone)."""
    if mesh_package is not None:
        found = categories(root).get(mesh_package)
        if found:
            return found
        found = category_of_name(leaf(mesh_package))
        if found:
            return found
    return category_of_name(leaf(material_package)) if material_package else None


def attach_of(root, mesh_package):
    """{component, parent, bone} the table gives for a mesh, or {}."""
    for mesh, _c, _s, attach in _all_entries(root):
        if mesh == mesh_package:
            return dict(attach or {})
    return {}


def closed_clip(mesh_package):
    """The clip a launcher holds while it is not firing (`<mesh>_Close`), from its mesh package, or None."""
    folder, _, name = str(mesh_package or "").rpartition("/Model/")
    return "%s/CommonAnim/%s_Close" % (folder, name) if folder else None


def part_meshes(root, part_row):
    """[mesh package] of a part row, in table order."""
    return [m.get("mesh") for m in (part_row or {}).get("meshes") or () if m.get("mesh")]


def launchers(root):
    """[mesh package] of the fixed launchers (they hang on the torso and have no variants)."""
    return [r["mesh"] for r in mech_table.fixed_attachments(root) if r.get("mesh")]


def preset_plan(root, preset_row):
    """{category: (part id, [four linear RGBA])} for a preset. A zone the preset names no colour for takes the part's
    default colour; a category the preset does not name is left out."""
    plan = {}
    for key in mech_table.TYPE_IDS:
        entry = next((p for p in (preset_row or {}).get("parts") or ()
                      if p.get("part_type") == mech_table.TYPE_IDS[key]), None)
        if entry is None:
            continue
        row = mech_table.part(root, entry.get("part"))
        defaults = mech_table.default_colors(root, row)
        named = entry.get("zone_colors") or {}
        colors = []
        for zone in (1, 2, 3, 4):
            found = mech_table.color(root, named.get(str(zone))) if named.get(str(zone)) else None
            fallback = defaults[zone - 1] if zone - 1 < len(defaults) else mech_table.WHITE
            colors.append(mech_table.rgba(found) if found is not None else fallback)
        plan[key] = (entry.get("part"), colors)
    return plan
