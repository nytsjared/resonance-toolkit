"""What a model is, and the name it goes by.

A model's kind comes from where it sits under `Aki/Character/`: `role`, `npc`, `weapon`, `prop`, `monster` or `vehicle`.
A material's PartC rule set comes from its own material chain (`rules_of`).
"""

import functools
import json
import re
from pathlib import Path

ROLE, NPC, WEAPON, PROP, MONSTER, VEHICLE = "role", "npc", "weapon", "prop", "monster", "vehicle"
CHARACTER_DIR = "Character"
# The folder under `Aki/Character/` decides; `Weapon/Prop/` is a prop and `Monster/` is a monster.
FOLDERS = (("Role", ROLE), ("NPC", NPC), ("Prop", PROP), ("Weapon", WEAPON),
           ("Monster", MONSTER), ("Vehicle", VEHICLE))
# Only these kinds have a head the shading reads.
WITH_HEAD = (ROLE, NPC)
# `R5Sword509Md20001` -> `R5Sword509`; `NH_FemaleM_185_Suit` -> `NH_FemaleM_185`.
MD_SUFFIX = re.compile(r"Md\d+$")
SUIT_SUFFIX = "_Suit"
# The material-chain markers that pick the PartC rule set.
WP_PARENT = "MI_Char_WP"
NPC_PATH = "/Character/NPC/"
# A generic NPC part's skeleton names its body type and its part (`NH_FemaleM_Suit_Skeleton`,
# `FemaleM_Face_Seq_Skeleton`, `NH_FemaleM_103_Hair_Skeleton`), and its materials descend from the NPC dye parents
# (`MI_Char_NPCDyeBody`, `MI_CharNPCDyeFace`, `MI_Char_NPCDyeHair`). Both survive a model moved out of the export's
# `<Body>_Suit` / `_Face` / `_Hair` folders, which the folder rules need.
NPC_PART_SKELETON = re.compile(r"^(?:NH_)?(?P<body>(?:Female|Male)[A-Z]{1,2})(?:_\d+)?_(?P<part>Suit|Face|Hair)"
                               r"(?:_Seq)?_Skeleton$")
NPC_PARENT = re.compile(r"^MI_Char_?NPC")
SKELETON_KEY = "Skeleton"
NPC_RULES, WP_RULES = "npc", "wp"
# A monster's `M_Char_Com` parts (`is_monster_char_com`).
MONSTER_PATH, CHAR_COM = "/Character/Monster/", "M_Char_Com"


def kind_of(model_path):
    """`role`, `npc`, `weapon`, `prop`, `monster` or `vehicle` from the model's folder. A model outside any
    `Character` folder (copied out of an export) is an NPC when its skeleton is a generic NPC part's
    (`npc_part_of`), else `role`."""
    if model_path is None:
        return ROLE
    parts = Path(model_path).parts
    if CHARACTER_DIR not in parts:
        return NPC if npc_part_of(model_path) is not None else ROLE
    below = parts[parts.index(CHARACTER_DIR) + 1:]
    if len(below) >= 2 and below[0] == "Weapon" and below[1] == "Prop":
        return PROP
    for folder, kind in FOLDERS:
        if below and below[0] == folder:
            return kind
    return ROLE


# English names, keyed by model or folder, lower case: the export's tables (the FModel fork's Essentials > Model names writes
# them on every export), with the addon's own names laid over them.
NAME_TABLES = {"model": "Client/Content/Aki/WW_ModelNames.json", "monster": "Client/Content/Aki/WW_MonsterNames.json"}
OVERRIDES = Path(__file__).resolve().parents[1] / "data" / "name_overrides.json"
NOT_A_NAME = re.compile(r"[^0-9A-Za-z]+")


@functools.lru_cache(maxsize=8)
def _read(path, stamp):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def read_json(path):
    """A JSON file, cached until the file changes; None when it cannot be read."""
    try:
        stamp = Path(path).stat().st_mtime_ns
    except OSError:
        return None
    return _read(str(path), stamp)


def skeleton_reference(model_path):
    """The `Skeleton` reference in the model's JSON (beside the `.uemodel`), or None."""
    from . import json_read
    found = json_read.model_json_for(model_path) if model_path is not None else None
    for entry in (read_json(found) or []) if found is not None else []:
        reference = entry.get(SKELETON_KEY) if isinstance(entry, dict) else None
        reference = reference or ((entry.get("Properties") or {}).get(SKELETON_KEY) if isinstance(entry, dict)
                                  else None)
        if isinstance(reference, dict):
            return reference
    return None


def skeleton_of(model_path):
    """The skeleton asset's name the model's JSON names, or None."""
    reference = skeleton_reference(model_path) or {}
    name = str(reference.get("ObjectName") or reference.get("ObjectPath") or "")
    return re.split(r"[.:/'\s]", name.rstrip("'"))[-1] or None


def skeleton_package(model_path):
    """The skeleton's path in the export without its suffix (`Client/Content/...`), or None."""
    path = str((skeleton_reference(model_path) or {}).get("ObjectPath") or "")
    return path.rsplit(".", 1)[0] or None


def npc_part_of(model_path):
    """(body type, part) of a generic NPC part (`("FemaleM", "Suit")`) by its skeleton, or None."""
    name = skeleton_of(model_path)
    match = NPC_PART_SKELETON.match(name) if name else None
    return (match.group("body"), match.group("part")) if match else None


def npc_chain(material_json):
    """True when the material's chain passes an NPC dye parent (`MI_Char_NPCDyeBody`, `MI_CharNPCDyeFace`)."""
    chain = [Path(p) for p in list(getattr(material_json, "parents", []) or []) if p]
    return any(NPC_PARENT.match(p.stem) for p in chain)


def name_table_path(model_path):
    """The export's name table for this model's kind, or None outside an export."""
    from . import paths
    root = paths.find_export_root(model_path)
    if root is None:
        return None
    return Path(root) / NAME_TABLES["monster" if kind_of(model_path) == MONSTER else "model"]


def load_names(model_path):
    """{key: [names]} for this model's kind: the export's table with the overrides over it. Only the overrides when
    the export has no table."""
    path = name_table_path(model_path)
    table = dict(((read_json(path) or {}).get("names") or {}) if path is not None else {})
    overrides = read_json(OVERRIDES) or {}
    table.update(overrides.get("monsters" if kind_of(model_path) == MONSTER else "models") or {})
    return table


def names_missing(model_path):
    """The name table's file name when the export has none, else None."""
    path = name_table_path(model_path)
    return path.name if path is not None and read_json(path) is None else None


def english_names(model_path):
    """The table's names for this model: by the model's own name, then by each folder above it (Role NPCs are keyed
    by folder: `Aimisi` -> Aemeath). [] when it has none."""
    path = Path(model_path)
    kind = kind_of(path)
    table = load_names(path)
    # Folders only for a character (Role, NPC, monster), and a monster's part in a subfolder (`Model/Weapon/`) finds
    # its monster by walking up; a prop under `Weapon/Prop/Role/<Char>` is not that character.
    folders = [p.name for p in path.parents] if kind in (ROLE, NPC, MONSTER) else []
    for key in [path.stem] + folders:
        if key == CHARACTER_DIR:
            break
        found = table.get(key.lower())
        if found:
            return list(found)
    return []


def character_name(model_path):
    """A model's name: its English name with spaces and punctuation removed (Role models too);
    else the file name without `Md<digits>` and `_Suit`."""
    names = english_names(model_path)
    if names and NOT_A_NAME.sub("", names[0]):
        return NOT_A_NAME.sub("", names[0])
    stem = Path(model_path).stem
    if stem.endswith(SUIT_SUFFIX):
        stem = stem[:-len(SUIT_SUFFIX)]
    return MD_SUFFIX.sub("", stem) or stem


def rules_of(material_json):
    """`wp` for a chain through `MI_Char_WP`, `npc` for a material whose own JSON is under
    `Character/NPC/` or whose chain passes an NPC dye parent, None otherwise (a Role material). The master is not
    checked."""
    if material_json is None:
        return None
    chain = [Path(p) for p in ([getattr(material_json, "path", None)]
                               + list(getattr(material_json, "parents", []) or [])) if p]
    if any(p.stem == WP_PARENT for p in chain):
        return WP_RULES
    own = getattr(material_json, "path", None)
    if own is not None and NPC_PATH in str(own).replace("\\", "/"):
        return NPC_RULES
    if npc_chain(material_json):
        return NPC_RULES                # an NPC part's material moved out of the export's NPC folders
    return None


def is_monster_char_com(material_json):
    """A chain under `Character/Monster/` that reaches `M_Char_Com` itself (not
    `_Special`, not a weapon's `MI_Char_WP`). Kept out of `rules_of`: these keep the Role rules otherwise."""
    if material_json is None or rules_of(material_json) is not None:
        return False
    own = getattr(material_json, "path", None)
    chain = [Path(p) for p in list(getattr(material_json, "parents", []) or []) if p]
    return (own is not None and MONSTER_PATH in str(own).replace("\\", "/")
            and any(p.stem == CHAR_COM for p in chain))
