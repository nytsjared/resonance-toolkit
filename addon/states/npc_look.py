"""An NPC look's own materials: a picked look starts in them, as states of its parts.

The game keeps an NPC's look in a setup DataAsset (`PD_NpcSetupData`): its meshes and the materials each wears, main
first, then the extras. Many looks wear a colour variant of a part (`MI_NH_FemaleM_133_02Suit` where the mesh's slot
names `MI_NH_FemaleM_133_Suit`). After the import, each such part moves to the look's material the way Switch State
moves it, so Switch State can still go back to the mesh's defaults.

A variant found by its file name counts as a state only with a texture of its own (`state_switch.npc_variants`); a
material the look names counts whatever its textures, since the look's list is the game's own and most of these
variants reuse their part's textures with other values. The armature keeps the look's materials
(`STATES_PROPERTY`), so Switch State finds them after a reload.

The look is read from the FModel fork's catalog (`WW_Catalog.json`), else from the DataAsset when the export holds it.
"""

import json
from pathlib import Path

from ..core import json_read, naming, npc_faces
from ..shading import routing

LOOK_PROPERTY = "ww_look"                   # on the armature: the look's DataAsset package
STATES_PROPERTY = "ww_look_states"          # on the armature: {default MI: [[look MI, its folder]]} as JSON
CATALOG = "Client/Content/Aki/WW_Catalog.json"
LOOK_TYPE = "PD_NpcSetupData_C"
# The DataAsset's mesh properties; `Skel_Main` is the low-detail stand-in, never imported.
MESH_PROPERTIES = ("Skel_Body", "Skel_BodyUp", "Skel_Face", "Skel_Hair")
MATERIAL_SUFFIX, EXTRA_SUFFIX = "_Mat", "_Mat_Extra"
LOW_ROLE = "body_low"
FACE_ROLE, FACE_PROPERTY = "face", "Skel_Face"
OUTLINE_SUFFIX = "_OL"


def name_of(package_path):
    return naming.strip_suffix(str(package_path).rsplit("/", 1)[-1])


def read(export_root, setup):
    """[(mesh package, [MI packages, main first])] of a look; [] when neither the catalog nor the DataAsset has it."""
    root = Path(export_root)
    catalog = json_read.load(root / CATALOG)
    entries = catalog.get("entries") if isinstance(catalog, dict) else None
    for entry in entries or []:
        if entry.get("type") == "NpcLook" and (entry.get("setup") or "").lower() == setup.lower():
            return [face_part(root, m["mesh"], [x for x in m.get("materials") or [] if x])
                    if m.get("role") == FACE_ROLE else (m["mesh"], [x for x in m.get("materials") or [] if x])
                    for m in (entry.get("look") or {}).get("meshes") or []
                    if m.get("role") != LOW_ROLE and m.get("mesh")]
    found = []
    for export in json_read.load(root / (setup + ".json")) or []:
        if not isinstance(export, dict) or export.get("Type") != LOOK_TYPE:
            continue
        properties = export.get("Properties") or {}
        for key in MESH_PROPERTIES:
            mesh = clean(properties.get(key))
            if not mesh:
                continue
            extras = properties.get(key + EXTRA_SUFFIX) or []
            materials = [clean(properties.get(key + MATERIAL_SUFFIX))] + [clean(x) for x in extras]
            materials = [m for m in materials if m]
            found.append(face_part(root, mesh, materials) if key == FACE_PROPERTY else (mesh, materials))
    return found


def face_part(root, mesh, materials):
    """A look's face as the import takes it: its `_Seq` model when the export holds it, with each material moved to
    its `_Seq` twin (one without a twin is left to the face's own); else the flat face as the look names it."""
    seq = npc_faces.seq_face(root, mesh)
    if seq is None:
        return mesh, materials
    return seq, [twin for twin in (npc_faces.seq_material(root, m) for m in materials) if twin]


def look_name(export_root, setup):
    """The name a named look goes by in the scene ("Sura"; `"King"` -> King: no spaces or punctuation, as every
    character's name), or "" for an unnamed look or one the catalog does not list."""
    from ..core import kinds
    catalog = json_read.load(Path(export_root) / CATALOG)
    entries = catalog.get("entries") if isinstance(catalog, dict) else None
    for entry in entries or []:
        if entry.get("type") == "NpcLook" and (entry.get("setup") or "").lower() == setup.lower():
            return kinds.NOT_A_NAME.sub("", entry.get("name") or "") if entry.get("named") else ""
    return ""


def name_for(ctx):
    """The look's scene name for this run, or ""."""
    setup = getattr(ctx, "look", None)
    if not setup or getattr(ctx, "export_root", None) is None:
        return ""
    return look_name(ctx.export_root, setup)


def clean(reference):
    if not isinstance(reference, dict) or not reference.get("ObjectPath"):
        return ""
    return json_read.clean_texture_path(reference["ObjectPath"])


def slot_materials(export_root, mesh):
    """[(slot part, MI package)] of a mesh's own slots, outlines left out."""
    entry_file = json_read.model_json_for(Path(export_root) / (mesh + ".uemodel"))
    for entry in (json_read.load(entry_file) or []) if entry_file is not None else []:
        if not isinstance(entry, dict):
            continue
        found = []
        for slot in json_read.material_slots(entry):
            reference = next((slot[k] for k in json_read.MATERIAL_KEYS if isinstance(slot.get(k), dict)), None)
            if not reference or not reference.get("ObjectPath"):
                continue
            package = json_read.clean_texture_path(reference["ObjectPath"])
            if name_of(package).endswith(OUTLINE_SUFFIX):
                continue
            found.append((routing.slot_part(slot.get(json_read.SLOT_NAME)), package))
        if found:
            return found
    return []


def plan(export_root, setup):
    """{default MI name: look MI package} for every part whose look names another MI than its slot. A look MI goes
    to the slot whose part ends its name (`…_02Suit` to the `Suit` slot), else to the slot in the same place."""
    changes = {}
    for mesh, wanted in read(export_root, setup):
        slots = slot_materials(export_root, mesh)
        defaults = {name_of(p) for _part, p in slots}
        for index, package in enumerate(wanted):
            name = name_of(package)
            if name in defaults:
                continue
            by_part = [p for part, p in slots if part and name.endswith(part)]
            target = by_part[0] if len(by_part) == 1 else (slots[index][1] if index < len(slots) else None)
            if target is not None:
                changes[name_of(target)] = package
    return changes


def states_of(armature):
    """{default MI: [(look MI, its folder)]} the armature keeps, for the variant rule."""
    try:
        stored = json.loads(armature.get(STATES_PROPERTY, "{}")) if armature is not None else {}
    except (TypeError, ValueError):
        return {}
    return {base: [(name, Path(folder)) for name, folder in names] for base, names in stored.items()}


def apply(ctx):
    """Start the imported NPC in its look's own materials. Returns [(old source, new source)]."""
    setup = getattr(ctx, "look", None)
    armature = getattr(ctx, "armature", None)
    if not setup or armature is None or ctx.export_root is None:
        return []
    changes = plan(ctx.export_root, setup)
    armature[LOOK_PROPERTY] = setup
    if not changes:
        ctx.report.note("look: %s wears its meshes' own materials" % name_of(setup))
        return []
    root = Path(ctx.export_root)
    states = {base: [[name_of(p), str((root / p).parent)]] for base, p in changes.items()}
    armature[STATES_PROPERTY] = json.dumps(states)

    from . import state_switch
    wanted, folders = {}, {}
    for material, source in state_switch.materials_on(armature):
        package = changes.get(naming.strip_suffix(source))
        if package is None:
            continue
        target = name_of(package)
        if not (root / (package + ".json")).is_file():
            ctx.report.warn("json", "look %s: %s is not in the export, so %s keeps %s"
                            % (name_of(setup), target, material.name, source))
            continue
        wanted[target] = state_switch.Switchable(material, source, [source, target], 0)
        folders[target] = ((root / package).parent, source)
    if not wanted:
        return []
    model = state_switch.model_path_of(armature)
    moved = state_switch.apply_moves(armature, model, wanted, ctx.report, folders)
    ctx.report.note("look: %s starts in %s" % (name_of(setup), ", ".join(new for _old, new in moved)))
    return moved

