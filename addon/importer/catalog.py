"""The Find Model list: every importable thing of the export by its game name, grouped as FModel's picker groups it.

Built from the export alone (no Blender data): a walk of `Client/Content/Aki/Character` for `.uemodel` files, the name
tables the FModel fork writes (`WW_ModelNames.json`, `WW_MonsterNames.json`, `WW_Weapons.json`, with the addon's
`data/name_overrides.json` over the model names), the monsters' blueprints, the NPC setup DataAssets and the
blueprint attachments files (`<BP>.ww_attachments.json` through `WW_Blueprints.json`).

* **Groups and folders**: Characters (sorted by name, no folder), Monsters (by class, under the labels of
  `CLASS_LABELS`), NPCs (by the folder an NPC sits in, then "Unnamed looks", then "NPC parts"), Weapons & Props (the
  weapon types by their English name, Terminal, one folder per prop owner, Accessories, the other prop folders,
  Monster weapons), Miscellaneous (anything else).
* **A row** is one importable thing with its files, the first the base: a character's plain model or a skin (its split
  parts are offered by `parts_of` instead), a monster's blueprint meshes (`CharacterMesh0` first, then its other mesh
  components, without helpers and without the meshes the import's part check refuses: those hang from a socket and
  are left to Import Blueprint Meshes, the row saying so), a one-file NPC, an NPC look from its setup DataAsset, an NPC part, a weapon piece, a
  Terminal, a prop.
* **Hidden**: test and helper models, sequencer and ghost copies, a monster's low-detail and effect helpers and
  variant folders, a LOD file beside its base.
* **Names**: the game's English name; two rows that would read the same are told apart by what differs (a monster's
  number and file count, a character's or NPC's folder, a weapon's id), then by the file name. A row with no name
  keeps its file name and is greyed.
* **A prop folder's owner**: the character whose name key is the folder's token, else the playable characters whose
  blueprints attach a model of it, else the owner of the folder of the same name under another root; every Rover is
  one owner, "Rover".
"""

import collections
import concurrent.futures
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from ..core import export_layout, json_read, kinds, naming, npc_faces

AKI = Path("Client/Content/Aki")
CHARACTER = AKI / "Character"
ALL, CHARACTERS, MONSTERS, NPCS, WEAPONS, MISC = "All", "Characters", "Monsters", "NPCs", "Weapons & Props", \
    "Miscellaneous"
GROUPS = (ALL, CHARACTERS, MONSTERS, NPCS, WEAPONS, MISC)
GROUP_OF = {"Role": CHARACTERS, "Monster": MONSTERS, "NPC": NPCS, "Weapon": WEAPONS, "Prop": WEAPONS}
CLASS_LABELS = {"Ordinary": "Common", "OrdinaryPro": "Common+", "Elite": "Elite", "ElitePro": "Elite+",
                "Lord": "Overlord", "Boss": "Calamity", "Titan": "Titan", "Summon": "Summons", "NPC": "Monster NPCs",
                "quest": "Quest"}
WEAPON_TYPES = {"Knife": "Broadblade", "Gun": "Pistols", "Knuckles": "Gauntlets", "Device": "Rectifier",
                "Sword": "Sword"}
TERMINAL, ACCESSORIES, MONSTER_WEAPONS = "Terminal", "Accessories", "Monster Weapons"
# Prop folders shown by a readable name.
FOLDER_NAMES = {"ComonProp": "Common Props", "MotorProp": "Motor Props", "SceneProps": "Scene Props",
                "Huaxiangsan": "Gliders", "AoxiangWing": "Wings"}
# The character prop folders no character owns (story characters' props, the plain `Prop`) go into one subfolder,
# each folder a type of it.
MISC_PROPS = "Miscellaneous"
# NPC folders shown by a readable name.
NPC_FOLDER_NAMES = {"Tuanzi": "Cubes"}
# A cube is `HYtuanzi_<key>`, the key a character's name key: "Cube: <character>".
CUBE = re.compile(r"^HYtuanzi_(?P<key>.+)$", re.IGNORECASE)
CUBE_TEXT = "Cube: %s"
# The owned prop folders sit one level down, one per character, so new characters do not crowd the Subfolder menu.
CHARACTER_PROPS = "Character Props"
UNNAMED_LOOKS, NPC_PARTS = "Unnamed looks", "NPC parts"
FOLDER_ALL = "All"
PROP_ROOTS = ("Weapon/Prop/Role", "Prop/RoleProp", "Prop/Shipin", "Weapon/Prop/Shipin")
OWNED_ROOTS = ("Role", "RoleProp", "Shipin")
SHIPIN = "Shipin"
ROVER = "Rover"
PROP_SUFFIX = "prop"
NPC_PART_FOLDERS = ("_Suit", "_Face", "_Hair")
# Never listed: test and helper models, sequencer and ghost copies.
HIDDEN_FOLDERS = re.compile(r"^(TestModel.*|NewModel|NewVersion|Seq)$", re.IGNORECASE)
HIDDEN_STEMS = re.compile(r"(^r0.*test)|(_seq\d*(_low)?$)|(_ghost)", re.IGNORECASE)     # `_Seq_Low`: its low-detail copy
# A monster's helpers: low-detail, walking planes, effect and break meshes; its variant folders.
MONSTER_HELPERS = re.compile(r"(^|_)Low($|_)|Walkingplane|EffectModel|Break", re.IGNORECASE)
MONSTER_VARIANT = re.compile(r"^SP\d+$", re.IGNORECASE)
NOT_A_ROW_BLUEPRINT = re.compile(r"SP\d+$|_Code$|_Helper$|_Heple$", re.IGNORECASE)
LOD = re.compile(r"_LOD\d*$", re.IGNORECASE)
NUMBER = re.compile(r"Md?(\d{5})", re.IGNORECASE)
MD_DIGITS = re.compile(r"Md\d+", re.IGNORECASE)
# A character's split part: its model name, then `_<part>` (`R2T1DaniyaMd10011_Body`).
SPLIT_PART = re.compile(r"Md\d+_", re.IGNORECASE)
SKIN = re.compile(r"Md[2-9]\d{4}$", re.IGNORECASE)
SCENE_SHOT = "sceneshot"
COMPONENT = "CharacterMesh0"
# An NPC look's meshes in its setup DataAsset, base first; `Skel_Main` is the low-detail stand-in and never imported.
LOOK_TYPE = "PD_NpcSetupData_C"
LOOK_MESHES = ("Skel_Body", "Skel_BodyUp", "Skel_Face", "Skel_Hair")
LOOK_ROLES = {"Skel_Body": "Suit", "Skel_BodyUp": "Up", "Skel_Face": "Face", "Skel_Hair": "Hair"}
LOOK_HOOKS = "Hook_"
LOOK_PREFIX = "DA_"
# The FModel fork's catalog of the game, written into the export by Essentials > Model names.
CATALOG_FILE = "WW_Catalog.json"
LOOKS = "Looks"
# A look's parts by role, in the order they join: the body (the base) first; `body_low` is never imported.
FACE_ROLE = "face"
LOOK_ROLE_NAMES = {"body": "Suit", "body_up": "Up", "body_down": "Down", "face": "Face", "hair": "Hair",
                   "part": "Part"}
# The catalog's other kinds, under Miscellaneous.
MISC_KINDS = {"Vision": "Echoes", "ControlMonster": "Controlled Monsters", "Vehicle": "Vehicles", "Item": "Items",
              "RaritySummon": "Rarity Summons", "MobilityKit": "Mechs"}
VISION_TYPES = {"Role": "Characters", "Tuanzi": "Cubes"}
# Files a mesh list names that are not models.
# A catalog entry's `meshes` also list its materials, textures, physics, skeleton, animation blueprints and clips and
# morph-target assets, some before the model: none of those is a row's file (the rule the FModel fork keys its
# thumbnails by, so a row's first file is the key its picture is found under).
NOT_A_MODEL = re.compile(r"^MI_|_PhysicsAsset$|_Skeleton$|^T_|^ABP_|^AM_|_Anim$|MorphTargets$", re.IGNORECASE)
NOT_A_MODEL_FOLDER = re.compile(r"(^|/)(CommonAnim|MorphTargetAsset)/", re.IGNORECASE)
MISSING_NOTE = "export it in the Studio"
# A catalog name that is an internal label rather than game text: no space, and an underscore or a digit.
# The fork's picker tells same-named entries apart with a bracketed file name or number ("Mourning Aix
# (ML1AiShengGuYuanMd00502)", "Mourning Aix (2)"); Find Model does that itself, so it comes off.
PICKER_SUFFIX = re.compile(r"\s*\((?=[^)]*[_\d])[^\s)]+\)$")
IDENTIFIER = re.compile(r"^(?=\S*[_\d])\S+$")


def is_model_package(package_path):
    """Whether a package of an entry's `meshes` is a model (not a material, texture, animation or helper asset)."""
    return not NOT_A_MODEL.search(package_path.rsplit("/", 1)[-1]) and not NOT_A_MODEL_FOLDER.search(package_path)


def read_json(path):
    try:
        return json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None


def stem_of(path):
    return naming.strip_suffix(Path(path).stem)


def package(root, path):
    """`Client/Content/Aki/...` of a file below the export root, without its suffix; None outside it."""
    try:
        return Path(path).relative_to(root).with_suffix("").as_posix()
    except ValueError:
        try:
            return Path(path).resolve().relative_to(Path(root).resolve()).with_suffix("").as_posix()
        except ValueError:
            return None


def library_key(row, root):
    """The row's key in the model asset library: the file it is read from (a look's setup DataAsset, a monster's
    blueprint), else its first file, as a package path below the export root, lower case, without extension
    (`client/content/aki/character/...`). Relative, so a moved export folder keeps every key."""
    path = getattr(row, "source", None) or row.files[0]
    found = package(root, path)
    return (found or Path(path).with_suffix("").as_posix()).lower()


def plural(count):
    return "%d file%s" % (count, "" if count == 1 else "s")


class Catalog:
    """Every row of the export, with the facts the dialog shows. `rows` in the dialog's order (by name in a group)."""

    def __init__(self, root):
        self.root = Path(root)
        self.rows = []
        self.walked = []
        self.present = set()        # every file below `Character`, lower case
        self.walked_root = ""
        self.look_jsons = []
        self.names = self._model_names()
        monsters = read_json(self.root / AKI / "WW_MonsterNames.json") or {}
        self.monster_names = {k.lower(): v for k, v in (monsters.get("names") or {}).items()}
        self.monster_blueprints = {k.lower(): v for k, v in (monsters.get("blueprints") or {}).items()}
        self.weapons = read_json(self.root / AKI / "WW_Weapons.json") or {}
        self.has_catalog = False
        self.parts_read = {}        # path: model_parts.read's (Part, why), for `socket_meshes`

    def file_of(self, package_path):
        """The `.uemodel` of a package, when the export holds it with its JSON; else None. Below `Character` the walk's
        list of files answers without asking the disk."""
        path = self.root / (package_path + ".uemodel")
        key = str(path).lower()
        if self.present and key.startswith(self.walked_root):
            if key not in self.present:
                return None
            if key[:-len(".uemodel")] + ".json" in self.present:
                return path
        return path if path.is_file() and json_read.model_json_for(path) is not None else None

    # ------------------------------------------------------------------ names

    def _model_names(self):
        table = read_json(self.root / AKI / "WW_ModelNames.json") or {}
        names = {k.lower(): list(v) for k, v in (table.get("names") or {}).items()}
        overrides = read_json(kinds.OVERRIDES) or {}
        names.update({k.lower(): list(v) for k, v in (overrides.get("models") or {}).items()})
        self.cube_names = {k.lower(): v for k, v in (overrides.get("cubes") or {}).items()}
        return names

    def cube_name(self, key):
        """A cube's character: the addon's own name for its key, else the character the key names (a key whose
        text before `_` matches counts, as for prop folders); None when nothing names it."""
        key = key.lower()
        if key in self.cube_names:
            return self.cube_names[key]
        found = self.names.get(key) or next((v for k, v in self.names.items() if k.split("_")[0] == key), None)
        return found[0] if found else None

    def model_names(self, path):
        """The names of a Role / NPC model: by its own name, then each folder above it."""
        for key in [stem_of(path)] + [p.name for p in Path(path).parents]:
            if key == kinds.CHARACTER_DIR:
                break
            found = self.names.get(key.lower())
            if found:
                return list(found)
        return []

    @staticmethod
    def rover(path):
        for part in Path(path).parts:
            if "nanzhu" in part.lower():
                return "Rover (M)"
            if "nvzhu" in part.lower():
                return "Rover (F)"
        return None

    def character_name(self, path):
        """A character's display name: Rover (M) / (F), else the table's first name, else None."""
        rover = self.rover(path)
        if rover:
            return rover
        names = self.model_names(path)
        return names[0] if names else None

    # ------------------------------------------------------------------ the walk

    def walk(self):
        """One pass over `Character`: the models, every file name (so later checks need no disk access) and the NPC
        setup DataAssets."""
        base = self.root / CHARACTER
        self.walked_root = str(base).lower()
        for folder, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not HIDDEN_FOLDERS.match(d)]
            lowered = folder.lower()
            parts = Path(lowered).parts
            looks = "npc" in parts and "data" in parts
            for name in files:
                low = name.lower()
                self.present.add(os.path.join(lowered, low))
                if low.endswith(".uemodel"):
                    self.walked.append(Path(folder) / name)
                elif looks and name.startswith(LOOK_PREFIX) and low.endswith(".json"):
                    self.look_jsons.append(Path(folder) / name)
        self.walked.sort()
        self.look_jsons.sort()

    @staticmethod
    def below(path):
        parts = Path(path).parts
        return list(parts[parts.index(kinds.CHARACTER_DIR) + 1:]) if kinds.CHARACTER_DIR in parts else []

    def build(self):
        self.walk()
        files = [p for p in self.walked if not HIDDEN_STEMS.search(stem_of(p))]
        # A LOD file is hidden only when its folder holds the base file.
        files = [p for p in files if not (LOD.search(stem_of(p))
                                          and (p.parent / (LOD.sub("", p.stem) + p.suffix)).is_file())]
        by_group = collections.defaultdict(list)
        for path in files:
            below = self.below(path)
            by_group[GROUP_OF.get(below[0] if below else "", MISC)].append(path)
        self.characters(by_group[CHARACTERS])
        self.monsters(by_group[MONSTERS])
        self.npcs(by_group[NPCS])
        self.npc_looks()
        self.weapons_and_props(by_group[WEAPONS])
        for path in by_group[MISC]:
            folder = (self.below(path) or ["Other"])[0]
            # The readable name the catalog's own entries of that kind use (`Vehicle` -> Vehicles).
            self.add(MISC, MISC_KINDS.get(folder, folder), stem_of(path), [path], grey=True)
        self.apply_catalog()
        self.tell_apart()
        self.rows.sort(key=lambda r: (GROUPS.index(r.group), r.text.lower(), r.internal.lower()))
        return self

    def add(self, group, folder, text, files, grey=False, note="", names=(), clash="", source=None, labels=None):
        """A row. `clash` is what tells it apart from a row reading the same; `note` the active-row line's extra;
        `source` the file the row is read from when it is not its first model (a look's DataAsset); `labels` a name
        per file for the parts list (a look's Suit, Face, Hair), else the first file takes the row's name."""
        internal = stem_of(files[0])
        search = " ".join([text, internal, folder] + list(names)).lower()
        row = SimpleNamespace(group=group, folder=folder, text=text, name=text, labels=list(labels or []),
                              internal=internal,
                              files=[Path(f) for f in files], grey=grey, note=note, clash=clash, search=search,
                              owned=False, sub="", missing=False, icon="", look="", by_file=False, left={},
                              source=Path(source) if source else None,
                              key="%s|%s" % (group, Path(source or files[0]).as_posix().lower()))
        self.rows.append(row)
        return row

    # ------------------------------------------------------------------ Characters

    def characters(self, files):
        for path in files:
            stem = stem_of(path)
            if SPLIT_PART.search(stem):
                continue        # split parts are offered by `parts_of`
            own = path.parent.parent if path.parent.name.lower() == "model" else path.parent
            home = own.parent if path.parent.name.lower() == "model" else own
            name = self.character_name(path)
            if SKIN.search(stem) and name:
                owner = name if self.rover(path) else (self.names.get(home.name.lower()) or [name])[0]
                text = "%s – %s" % (owner, MD_DIGITS.search(stem).group(0))
            else:
                text = name or stem
            body = (self.below(path)[1:2] or [""])[0]           # FemaleXL, MaleM ...
            self.add(CHARACTERS, body, text, [path], grey=not name, names=self.model_names(path), clash=home.name)

    @staticmethod
    def parts_of(base):
        """A model's split parts beside it (`R2T1DaniyaMd10011_Body`, `ML1HaiYaoMd00601_Body`), for "Parts of".
        Reads only the model's folder, so it needs no built catalog."""
        base = Path(base)
        model = NUMBER.search(stem_of(base))
        if model is None:
            return []
        prefix = stem_of(base)[:model.end()]
        return sorted(p for p in base.parent.glob(prefix + "*.uemodel")
                      if p != base and stem_of(p) != prefix and not MONSTER_HELPERS.search(stem_of(p))
                      and not LOD.search(stem_of(p)))

    # ------------------------------------------------------------------ Monsters

    @staticmethod
    def worn(path):
        """{MI package (lower case)} a mesh's JSON slots name."""
        found = set()
        entry_file = json_read.model_json_for(path)
        for entry in (json_read.load(entry_file) or []) if entry_file is not None else []:
            if not isinstance(entry, dict):
                continue
            for slot in json_read.material_slots(entry):
                reference = next((slot[k] for k in json_read.MATERIAL_KEYS if isinstance(slot.get(k), dict)), None)
                if isinstance(reference, dict) and reference.get("ObjectPath"):
                    found.add(json_read.clean_texture_path(reference["ObjectPath"]).lower())
        return found

    def monster_files_from_blueprint(self, blueprint_json):
        """[.uemodel] of a monster blueprint's meshes, `CharacterMesh0` first, then the other mesh components in file
        order; without components the blueprint hides, helpers, meshes of a variant folder, scene-shot meshes and a
        component re-wearing some of an earlier component's own MIs (those of the monster's folder): an alternative,
        offered through "Parts of" (Hyvatia's `_2` beside `_1`). One wearing exactly an earlier one's set is another
        copy of the same piece and stays (the Pavilion's eight leaves)."""
        data = read_json(blueprint_json)
        if not data:
            return []
        from . import bp_overrides
        ordered = []
        for export in data if isinstance(data, list) else [data]:
            properties = export.get("Properties") if isinstance(export, dict) else None
            if not isinstance(properties, dict):
                continue
            mesh = next((bp_overrides.norm(properties[k]) for k in bp_overrides.MESH_KEYS if properties.get(k)), None)
            if not mesh or properties.get("bVisible") is False or properties.get("bHiddenInGame") is True:
                continue
            component = str(export.get("Name") or "").replace(bp_overrides.COMPONENT_SUFFIX, "")
            ordered.append((component != COMPONENT, mesh))
        ordered.sort(key=lambda item: item[0])          # CharacterMesh0 first, the rest in file order
        home = (package(self.root, Path(blueprint_json).parent) or "").lower() + "/"
        found, own_sets = [], []
        for _rest, mesh in ordered:
            path = self.file_of(mesh)
            if path is None or path in found or MONSTER_HELPERS.search(stem_of(path)) \
                    or any(MONSTER_VARIANT.match(x) for x in path.parent.parts[-3:]):
                continue
            materials = self.worn(path)
            if any(SCENE_SHOT in m for m in materials):
                continue
            own = {m for m in materials if m.startswith(home)}
            if any(own & earlier and own != earlier for earlier in own_sets):
                continue
            found.append(path)
            own_sets.append(own)
        return found

    def socket_meshes(self, found, blueprint_json):
        """(kept, {path: why}): a monster row's files without the meshes the import's part check refuses
        (`part_list`: neither a part of the base's own monster or Role model nor a garment whose bones are all in the
        base's). In the game those hang from a socket, and Import Blueprint Meshes places them (Fleurdelys's three
        swords from `Weapon/Prop` and another monster's folder). A file that cannot be read stays: the import says
        why."""
        from . import model_parts, part_list
        base, joined = part_list.plan(found)
        kept, left = [base], {}
        stem = Path(blueprint_json).stem

        def part_of(path):
            key = Path(path)
            if key not in self.parts_read:
                self.parts_read[key] = model_parts.read(key)
            return self.parts_read[key]

        for path, join in joined:
            if join is None:
                join, why = part_list.join_by_bones(base, path, part_of)
                if join is None and not why:
                    left[path] = part_list.socket_problem(base, path, [stem])
                    continue
            kept.append(path)
        return kept, left

    def monster_names_of(self, blueprint=None, model=None):
        """Every name of a monster, the shown one first: the blueprint's, else the model's. A blueprint with several
        names shows the one its model also goes by (`BP_MB1FuludelisiMd00411`: Fleurdelys and Threnodian: Leviathan,
        its model Threnodian: Leviathan)."""
        by_blueprint = list(self.monster_blueprints.get((blueprint or "").lower()) or [])
        by_model = list(self.monster_names.get((model or "").lower()) or [])
        shared = [n for n in by_blueprint if n in by_model]
        if len(by_blueprint) > 1 and shared:
            by_blueprint.remove(shared[0])
            by_blueprint.insert(0, shared[0])
        return by_blueprint + [n for n in by_model if n not in by_blueprint]

    def monster_name(self, blueprint=None, model=None):
        names = self.monster_names_of(blueprint, model)
        return names[0] if names else None

    def monster_row(self, label, names, fallback, number, files, source=None, left=None):
        name = names[0] if names else None
        row = self.add(MONSTERS, label, name or fallback, files, grey=not name, note=label, names=names,
                       source=source, clash="%s · %s" % (number, plural(len(files))) if number else plural(len(files)))
        row.left = dict(left or {})
        return row

    def monsters(self, files):
        by_folder = collections.defaultdict(list)
        for path in files:
            below = self.below(path)
            if len(below) >= 3:
                by_folder[(below[1], below[2])].append(path)
        for (cls, folder), paths in sorted(by_folder.items()):
            label = CLASS_LABELS.get(cls, cls)
            home = self.root / CHARACTER / "Monster" / cls / folder
            rows, listed = 0, set()
            for blueprint_json in sorted(home.glob("BP_*.json")):
                if NOT_A_ROW_BLUEPRINT.search(blueprint_json.stem):
                    continue
                found = self.monster_files_from_blueprint(blueprint_json)
                if found:
                    found, left = self.socket_meshes(found, blueprint_json)
                if not found or tuple(found) in listed:
                    continue            # a second blueprint drawing the same meshes is one row
                listed.add(tuple(found))
                number = NUMBER.search(blueprint_json.stem) or NUMBER.search(stem_of(found[0]))
                names = self.monster_names_of(package(self.root, blueprint_json), stem_of(found[0]))
                self.monster_row(label, names, blueprint_json.stem[3:], number.group(1) if number else "", found,
                                 blueprint_json, left)
                rows += 1
            if not rows:
                self.monster_folder_rows(label, home, folder, paths)

    def monster_folder_rows(self, label, home, folder, paths):
        """Without a blueprint: the plain model in `Model/` and the files of its number in `Model/`'s sub-folders; a
        file with no number a greyed row of its own."""
        rest = [p for p in paths
                if not MONSTER_HELPERS.search(stem_of(p))
                and not any(MONSTER_HELPERS.search(x) or MONSTER_VARIANT.match(x)
                            for x in p.relative_to(home).parts[:-1])]
        numbers = collections.defaultdict(list)
        for path in rest:
            match = NUMBER.search(stem_of(path))
            numbers[match.group(1) if match else None].append(path)
        for number, group in sorted(numbers.items(), key=lambda kv: kv[0] or ""):
            if number is None:
                for path in group:
                    owner = self.monster_name(None, folder) or folder
                    self.add(MONSTERS, label, "%s · %s" % (owner, stem_of(path)), [path], grey=True, note=label)
                continue
            plain = [p for p in group if p.parent.name.lower() == "model" and p.parent.parent == home
                     and stem_of(p).lower().endswith(NUMBER.search(stem_of(p)).group(0).lower())]
            if not plain and all(p.parent.name.lower() == "weapon" for p in group):
                continue            # a folder of weapons for several numbers gives no rows of its own
            base = (plain or sorted(group))[0]
            nested = [p for p in group if p != base and (p.parent.name.lower() != "model" or p.parent.parent != home)]
            names = self.monster_names_of(None, stem_of(base)) or self.monster_names_of(None, folder)
            self.monster_row(label, names, stem_of(base), number, [base] + nested)

    # ------------------------------------------------------------------ NPCs

    @staticmethod
    def npc_part_text(path):
        stem = stem_of(path)
        for kind in ("Hair", "Suit", "Face"):
            match = re.search(r"_(\d+)_%s$" % kind, stem) or re.search(r"%s(\d+)$" % kind, stem)
            if match:
                age = " (Mid)" if "_Mid_" in stem else " (Old)" if "_Old_" in stem else ""
                return "%s %s%s" % (kind, match.group(1), age)
        return stem

    @staticmethod
    def npc_folder(path, below):
        """The folder an NPC sits in: the one below its body type (`Function`, `Special`), else the body type
        (`MaleXL`, `Tuanzi`) when the NPC's own folder is right below it."""
        own = path.parent.parent if path.parent.name.lower() == "model" else path.parent
        if len(below) > 3 and below[2] != own.name:
            return below[2]
        return below[1] if len(below) > 1 else ""

    def npcs(self, files):
        for path in files:
            below = self.below(path)
            body = below[1] if len(below) > 1 else ""
            if any(path.parent.name.endswith(s) for s in NPC_PART_FOLDERS):
                text = self.npc_part_text(path)
                row = self.add(NPCS, NPC_PARTS, text, [path], grey=True, clash=body)
                row.sub = text.split(" ", 1)[0]
                continue
            names = self.model_names(path)
            folder = self.npc_folder(path, below)
            folder = NPC_FOLDER_NAMES.get(folder, folder)
            cube = CUBE.match(stem_of(path))
            if cube and self.cube_name(cube.group("key")):
                names = [CUBE_TEXT % self.cube_name(cube.group("key"))]
            row = self.add(NPCS, folder, names[0] if names else stem_of(path), [path], grey=not names, names=names,
                           clash=folder)
            row.sub = row.name

    def npc_looks(self):
        """A row per NPC setup DataAsset the export holds whose meshes it all holds: "<folder> · <DataAsset>",
        greyed (the export does not name them), the body first."""
        if (self.root / AKI / CATALOG_FILE).is_file():
            return          # the fork's catalog lists every look of the game (`catalog_looks`)
        npc = self.root / CHARACTER / "NPC"
        wanted = []         # the DataAssets below `NPC/<body>/Data/`
        for path in self.look_jsons:
            rest = path.relative_to(npc).parts if path.is_relative_to(npc) else ()
            if len(rest) > 2 and rest[1].lower() == "data":
                wanted.append((path, npc / rest[0] / rest[1]))
        # Thousands of small files: read side by side, the disk being the slow part.
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            contents = list(pool.map(read_json, [path for path, _data in wanted]))
        for (path, data), content in zip(wanted, contents):
            entry = next((e for e in content if isinstance(e, dict) and e.get("Type") == LOOK_TYPE), None) \
                if isinstance(content, list) else None
            if entry is None:
                continue
            found = self.look_files(entry.get("Properties") or {})
            if not found:
                continue
            files, labels = [f for f, _l in found], [label for _f, label in found]
            folder = path.parent.name if path.parent != data else data.parent.name
            look = path.stem[len(LOOK_PREFIX):]
            row = self.add(NPCS, UNNAMED_LOOKS, "%s · %s" % (folder, look), files, grey=True,
                           clash=data.parent.name, source=path, labels=labels)
            row.sub, row.look = folder, package(self.root, path) or ""

    def look_files(self, properties):
        """[(.uemodel, role)] of a look, base first, each file once; [] when one is not in the export or is a hidden
        kind (a sequencer look wears `_Seq` copies)."""
        from . import bp_overrides
        references = [(properties.get(k), LOOK_ROLES[k]) for k in LOOK_MESHES]
        for key, value in properties.items():
            if key.startswith(LOOK_HOOKS) and isinstance(value, list):
                references += [(v, key[len(LOOK_HOOKS):]) for v in value]
        found = []
        for reference, role in references:
            mesh = bp_overrides.norm(reference) if reference else None
            if not mesh:
                continue
            path = self.file_of(mesh)
            if path is None or HIDDEN_STEMS.search(stem_of(path)):
                return []
            if role == LOOK_ROLES["Skel_Face"]:
                seq = npc_faces.seq_face(self.root, mesh)      # the full face when the export holds it
                path = self.file_of(seq) if seq else path
            if path not in [f for f, _r in found]:
                found.append((path, role))
        return found

    # ------------------------------------------------------------------ Weapons & Props

    def weapon_table(self):
        """{mesh package (lower): (names, part, id)} from WW_Weapons.json's weapons, skins and Terminals; a mesh
        listed twice keeps its first name and every name stays searchable."""
        found = {}
        for table in ("weapons", "weapon_skins"):
            for ident, weapon in (self.weapons.get(table) or {}).items():
                for piece in weapon.get("pieces") or []:
                    mesh = (piece.get("mesh") or "").lower()
                    if not mesh:
                        continue
                    leaf = mesh.rsplit("/", 1)[-1]
                    part = "scabbard" if "scabbard" in leaf else "right" if leaf.endswith("_r") else \
                        "left" if leaf.endswith("_l") else ""
                    names, _part, _id = found.setdefault(mesh, ([], part, ident))
                    if weapon.get("name") and weapon["name"] not in names:
                        names.append(weapon["name"])
        for ident, skin in (self.weapons.get("hulu_skins") or {}).items():
            mesh = (skin.get("mesh") or "").lower()
            if mesh and skin.get("name"):
                found.setdefault(mesh, ([skin["name"]], "", ident))
        return found

    def attached_owners(self):
        """{prop folder name (lower): {owner}} from the playable blueprints' attachments."""
        attached = collections.defaultdict(set)
        for _tag, entry in export_layout.attachments_files(self.root):
            data = read_json(entry) or {}
            blueprint = data.get("blueprint") or ""
            if "/Character/Role/" not in "/" + blueprint + "/":
                continue
            mesh = (data.get("characterMesh") or {}).get("mesh") or ""
            owner = (self.character_name(self.root / (mesh + ".uemodel")) if mesh else None) or \
                self.character_name(self.root / blueprint)
            if owner is None:
                continue
            text = json.dumps(data.get("attachments") or [])
            for match in re.finditer(r"Character/(?:Weapon/)?Prop/(?:Role|RoleProp|Shipin)/([^/\"]+)/", text):
                attached[match.group(1).lower()].add(owner)
        return attached

    def owners(self):
        """{prop folder name (lower): owner} by the owner rule; folders of one name under several roots are one."""
        attached = self.attached_owners()
        found = {}
        for root in PROP_ROOTS:
            folder_root = self.root / CHARACTER / root
            if not folder_root.is_dir():
                continue
            for folder in sorted(folder_root.iterdir()):
                if not folder.is_dir() or folder.name.lower() in found:
                    continue
                owner = None
                if folder.name.lower().endswith(PROP_SUFFIX):
                    token = folder.name[:-len(PROP_SUFFIX)].lower()
                    names = self.names.get(token) or next(
                        (v for k, v in self.names.items() if k.split("_")[0] == token), None)
                    owner = self.rover(folder) or (names[0] if names else None)
                if owner is None:
                    owners = sorted({ROVER if o.startswith(ROVER) else o for o in attached.get(folder.name.lower(), ())})
                    owner = " & ".join(owners) if owners else None
                if owner is not None:
                    found[folder.name.lower()] = ROVER if owner.startswith(ROVER) else owner
        return found

    @staticmethod
    def props_label(owner):
        return "%s' Props" % owner if owner.endswith("s") else "%s's Props" % owner

    def weapons_and_props(self, files):
        table = self.weapon_table()
        owners = self.owners()
        props = {}          # stem (lower) -> row, so one file in two prop folders is one row, in the owned folder
        for path in files:
            below = self.below(path)
            key = (package(self.root, path) or "").lower()
            if below[0] == "Weapon" and len(below) > 1 and below[1] != "Prop":
                names, part, ident = table.get(key, ([], "", ""))
                folder = MONSTER_WEAPONS if below[1] == "Liufangzhe" else WEAPON_TYPES.get(below[1], below[1])
                name = names[0] if names else ""
                text = "%s (%s)" % (name, part) if name and part else name or stem_of(path)
                self.add(WEAPONS, folder, text, [path], grey=not name, names=names, clash=ident)
                continue
            rest = below[2:] if below[0] == "Weapon" else below[1:]
            if not rest:
                continue
            root, folder_name = rest[0], (rest[1] if len(rest) > 1 else "")
            if root == "Hulu":
                names, _part, ident = table.get(key, ([], "", ""))
                self.add(WEAPONS, TERMINAL, names[0] if names else stem_of(path), [path], grey=not names,
                         clash=ident)
                continue
            owner = owners.get(folder_name.lower()) if root in OWNED_ROOTS else None
            if owner is not None:
                folder = CHARACTER_PROPS
                token = folder_name[:-len(PROP_SUFFIX)] if folder_name.lower().endswith(PROP_SUFFIX) else ""
            elif root == SHIPIN:
                folder, token = ACCESSORIES, ""
            elif root in OWNED_ROOTS:
                folder, token = MISC_PROPS, ""
            else:
                folder, token = FOLDER_NAMES.get(folder_name if root in OWNED_ROOTS else root,
                                                 folder_name if root in OWNED_ROOTS else root), ""
            stem = stem_of(path).lower()
            earlier = props.get(stem)
            if earlier is not None:
                if owner is None or earlier.owned:
                    continue
                self.rows.remove(earlier)
            row = self.add(WEAPONS, folder, self.item_name(stem_of(path), token), [path], clash=folder_name or root)
            row.owned = owner is not None
            row.by_file = True          # named from its file name, until the catalog names it
            if folder == MISC_PROPS:
                row.sub = folder_name
            if owner is not None:
                row.sub = owner
                row.search += " %s %s" % (owner.lower(), self.props_label(owner).lower())
            props[stem] = row

    @staticmethod
    def item_name(stem, token):
        """`EBulanteGunMd10011` -> "Gun": the `E`, the owner's token and `Md<digits>` off."""
        name = MD_DIGITS.sub("", stem)
        if name.startswith("E") and len(name) > 1 and name[1].isupper():
            name = name[1:]
        if token and name.lower().startswith(token.lower()) and len(name) > len(token):
            name = name[len(token):]
        return name.strip("_") or stem

    # ------------------------------------------------------------------ the fork's catalog

    def read_catalog(self):
        """The FModel fork's `WW_Catalog.json` entries, or [] when the export has none."""
        data = read_json(self.root / AKI / CATALOG_FILE)
        entries = data.get("entries") if isinstance(data, dict) else None
        return entries if isinstance(entries, list) else []

    def icon_of(self, entry):
        """The `.png` an entry's icon was written to, or ""."""
        icon = entry.get("icon")
        if not icon:
            return ""
        path = self.root / (icon + ".png")
        return str(path) if path.is_file() else ""

    def source_of(self, entry):
        """The file a catalog entry stands for (its blueprint, setup or folder), to key its row by."""
        package_path = entry.get("blueprint") or entry.get("setup") or entry.get("folder") or ""
        return self.root / (package_path + ".json") if package_path else None

    @staticmethod
    def hidden(package_path):
        """Whether a package is one of the kinds never listed (test models, sequencer and ghost copies)."""
        parts = package_path.split("/")
        return any(HIDDEN_FOLDERS.match(part) for part in parts[:-1]) or bool(HIDDEN_STEMS.search(parts[-1]))

    def is_exported(self, package_path):
        return self.file_of(package_path) is not None

    def missing_row(self, group, folder, text, packages, sub="", names=(), clash="", icon="", entry=None):
        """A greyed row for an entry the export does not hold: its files are where the export would put them."""
        files = [self.root / (package_path + ".uemodel") for package_path in packages] or [self.root / "missing"]
        row = self.add(group, folder, text, files, grey=True, names=names, clash=clash,
                       source=self.source_of(entry) if entry else None)
        row.sub, row.missing, row.icon = sub, True, icon
        return row

    def entry_files(self, entry):
        """(packages of the models an entry needs, base first, all in the export): a blueprint's visible components
        (`CharacterMesh0` first), else the entry's meshes that are models."""
        components = [c for c in entry.get("components") or [] if c.get("visible", True) and c.get("mesh")]
        if components:
            components.sort(key=lambda c: c.get("component") != COMPONENT)
            packages = [c["mesh"] for c in components]
        else:
            packages = [m for m in entry.get("meshes") or [] if is_model_package(m)]
        packages = list(dict.fromkeys(p for p in packages if not MONSTER_HELPERS.search(p.rsplit("/", 1)[-1])))
        if any(self.hidden(p) for p in packages):
            return [], False
        ready = bool(packages) and all(self.file_of(p) is not None for p in packages)
        return packages, ready

    def apply_catalog(self):
        """With the fork's catalog: skin names, icons, every NPC look of the game, and greyed rows for what the
        export does not hold yet. Without it, the rows stay as the export alone gives them."""
        entries = self.read_catalog()
        if not entries:
            return
        self.has_catalog = True
        by_file = {r.files[0].as_posix().lower(): r for r in self.rows}
        by_source = {r.key.split("|", 1)[1]: r for r in self.rows}

        def row_of(package_path, source=None):
            if source:
                found = by_source.get((self.root / (source + ".json")).as_posix().lower())
                if found is not None:
                    return found
            return by_file.get((self.root / (package_path + ".uemodel")).as_posix().lower()) if package_path else None

        looks = []
        for entry in entries:
            kind, entry_type = entry.get("kind"), entry.get("type")
            icon = self.icon_of(entry)
            if entry_type == "NpcLook":
                looks.append(entry)
                continue
            if entry.get("group") == MISC:
                self.misc_entry(entry, icon)
                continue
            packages, ready = self.entry_files(entry)
            if entry_type == "Skin" or (entry_type == "Blueprint" and kind == "Role"):
                models = [p for p in packages if "/Character/Role/" in p]
                row = self.role_row(entry, models)
                if row is not None:
                    row.icon = row.icon or icon
                    if entry_type == "Skin" and entry.get("name"):
                        self.name_skin(row, entry["name"])
                elif models and not self.is_exported(models[0]) and entry.get("name"):
                    body = (Path(models[0]).parts[4:5] or [""])[0]
                    self.missing_row(CHARACTERS, body, entry["name"], models[:1], icon=icon, entry=entry)
                continue
            if entry_type == "Blueprint" and kind == "Monster":
                row = row_of(None, entry.get("blueprint"))
                if row is not None:
                    self.name_row(row, entry.get("name") or "", icon)
                elif packages and not self.is_exported(packages[0]):
                    label = CLASS_LABELS.get(entry.get("category"), entry.get("category") or "")
                    self.missing_row(MONSTERS, label, self.entry_text(entry, packages), packages,
                                     icon=icon, entry=entry)
                continue
            if entry_type == "Weapon":
                for package_path in packages:
                    row = row_of(package_path)
                    if row is not None:
                        self.name_row(row, entry.get("name") or "", icon)
                if packages and not self.is_exported(packages[0]):
                    folder = WEAPON_TYPES.get(entry.get("category"), entry.get("category") or "")
                    self.missing_row(WEAPONS, folder, self.entry_text(entry, packages), packages[:1], icon=icon,
                                     entry=entry)
                continue
            if entry_type == "Prop":
                for package_path in packages:
                    row = row_of(package_path)
                    if row is not None:
                        self.name_row(row, entry.get("name") or "", icon)
                if packages and not self.is_exported(packages[0]):
                    owners = sorted({ROVER if (o.get("name") or "").startswith(ROVER) else o.get("name") or ""
                                     for o in entry.get("owner") or []} - {""})
                    owner = " & ".join(owners)
                    stem = Path(packages[0]).name
                    if owner:
                        self.missing_row(WEAPONS, CHARACTER_PROPS, self.item_name(stem, ""), packages[:1], sub=owner,
                                         icon=icon, entry=entry)
                    else:
                        self.missing_row(WEAPONS, MISC_PROPS, self.item_name(stem, ""), packages[:1],
                                         sub=Path(packages[0]).parts[-3] if len(Path(packages[0]).parts) > 3 else "",
                                         icon=icon, entry=entry)
                continue
            if entry_type == "Blueprint" and kind == "NPC" and packages and "/Character/NPC/" in packages[0]:
                row = row_of(packages[0])
                if row is not None:
                    self.name_row(row, entry.get("name") or "", icon, typed=True)
                elif not self.is_exported(packages[0]):
                    path = self.root / (packages[0] + ".uemodel")
                    folder = NPC_FOLDER_NAMES.get(self.npc_folder(path, self.below(path)),
                                                  self.npc_folder(path, self.below(path)))
                    name = self.entry_text(entry, packages)
                    self.missing_row(NPCS, folder, name, packages, sub=name, icon=icon, entry=entry)
        if looks:
            self.rows = [r for r in self.rows if r.folder != UNNAMED_LOOKS]
            self.catalog_looks(looks)
        # The catalog lists some blueprints twice, and several blueprints can draw one unexported mesh: one row each.
        seen, kept = set(), []
        for row in self.rows:
            marks = [row.key] + ([(row.group, row.text, tuple(row.files))] if row.missing else [])
            if any(mark in seen for mark in marks):
                continue
            seen.update(marks)
            kept.append(row)
        self.rows = kept

    def role_row(self, entry, models):
        """The character row of a skin or a playable blueprint: the one whose model sits in the entry's folder."""
        folder = (self.root / (entry.get("folder") or "")).as_posix().lower() + "/"
        for row in self.rows:
            if row.group == CHARACTERS and row.files[0].as_posix().lower().startswith(folder):
                return row
        for package_path in models[:1]:
            path = (self.root / (package_path + ".uemodel")).as_posix().lower()
            found = next((r for r in self.rows if r.group == CHARACTERS and r.files[0].as_posix().lower() == path),
                         None)
            if found is not None:
                return found
        return None

    def name_skin(self, row, name):
        """A skin row takes the catalog's "<character> – <skin>"; a Rover's keeps "Rover (F)" / "Rover (M)" before
        the dash (the catalog writes one of the five game names)."""
        rover = self.rover(row.files[0])
        if rover and " – " in name:
            name = "%s – %s" % (rover, name.split(" – ", 1)[1])
        row.text = row.name = name

    @staticmethod
    def name_row(row, name, icon, typed=False):
        """A catalog entry's icon and name on its row. The name names a row nothing else names (an NPC's blueprint:
        Avidius for `NH_MaleM_136`; a prop or monster the tables leave to its file name); a named row keeps its
        name, the entry's searchable too. `typed`: the name is the row's Type as well (an NPC's)."""
        row.icon = row.icon or icon
        name = PICKER_SUFFIX.sub("", name or "")
        if not name or IDENTIFIER.match(name) or name.lower() == row.internal.lower():
            return          # an internal label (`Luxiya_NPC`, `SA1Shouwawngjiu`, a file name), not game text
        row.search += " " + name.lower()
        unnamed = row.grey and not row.missing and row.text == row.name
        if (unnamed or row.by_file) and row.text == row.name:
            row.text = row.name = name
            row.grey = row.by_file = False
            if typed:
                row.sub = name

    @staticmethod
    def entry_text(entry, packages):
        """A catalog entry's row text: its name; for an unnamed one (`name: null`) its `label`, else its file name."""
        return PICKER_SUFFIX.sub("", entry.get("name") or "") or entry.get("label") or (Path(packages[0]).name if packages else "")

    def misc_entry(self, entry, icon):
        """An Echo, a controlled monster, a vehicle, an item or a rarity summon: Miscellaneous by its kind; an Echo's
        type its class."""
        packages, ready = self.entry_files(entry)
        if not packages:
            return
        kind = entry.get("kind") or ""
        folder = MISC_KINDS.get(kind, kind)
        sub = ""
        if kind == "Vision":
            category = re.sub(r"^VM_", "", entry.get("category") or "")
            sub = CLASS_LABELS.get(category, VISION_TYPES.get(category, category))
        name = self.entry_text(entry, packages)
        clash = (entry.get("blueprint") or entry.get("folder") or "").rsplit("/", 1)[-1]
        if ready:
            # A model the walk already listed: that row takes the entry's name and icon, not a second row.
            base = self.file_of(packages[0]).as_posix().lower()
            walked = next((r for r in self.rows if r.group == MISC and r.files[0].as_posix().lower() == base), None)
            if walked is not None:
                self.name_row(walked, entry.get("name") or "", icon)
                walked.sub = walked.sub or sub
                return
            files = [self.file_of(p) for p in packages]
            row = self.add(MISC, folder, name, files, clash=clash, source=self.source_of(entry),
                           grey=not entry.get("name"))
            row.sub, row.icon = sub, icon
        else:
            self.missing_row(MISC, folder, name, packages, sub=sub, clash=clash, icon=icon, entry=entry)

    def catalog_looks(self, looks):
        """Every NPC look of the game: the named ones under Looks, the others under Unnamed looks, each typed by its
        body; the body first, then its other parts, never the low-detail stand-in. A look the export does not hold
        is greyed."""
        counts = collections.Counter(e.get("name") for e in looks if e.get("named"))
        seen = collections.Counter()
        for entry in looks:
            parts = [m for m in (entry.get("look") or {}).get("meshes") or [] if m.get("role") in LOOK_ROLE_NAMES]
            parts.sort(key=lambda m: list(LOOK_ROLE_NAMES).index(m["role"]))
            packages = list(dict.fromkeys(m["mesh"] for m in parts))
            if not packages or any(self.hidden(p) for p in packages):
                continue
            # The face: its `_Seq` model when the export holds it (`npc_faces`).
            parts = [dict(m, mesh=npc_faces.seq_face(self.root, m["mesh"]) or m["mesh"]) if m["role"] == FACE_ROLE
                     else m for m in parts]
            packages = list(dict.fromkeys(m["mesh"] for m in parts))
            labels = []
            for package_path in packages:
                role = next(m["role"] for m in parts if m["mesh"] == package_path)
                labels.append(LOOK_ROLE_NAMES[role])
            setup = entry.get("setup") or ""
            body = entry.get("category") or ""
            if entry.get("named"):
                name = entry.get("name") or ""
                seen[name] += 1
                text = "%s · %d" % (name, seen[name]) if counts[name] > 1 else name
                folder = LOOKS
            else:
                text = setup.rsplit("/", 1)[-1][len(LOOK_PREFIX):] if setup else Path(packages[0]).name
                folder = UNNAMED_LOOKS
            ready = all(self.file_of(p) is not None for p in packages)
            files = [self.root / (p + ".uemodel") for p in packages]
            row = self.add(NPCS, folder, text, files, grey=not ready or folder == UNNAMED_LOOKS,
                           names=[entry.get("name") or ""], clash=body,
                           source=self.root / (setup + ".json") if setup else None, labels=labels)
            row.name = entry.get("name") if entry.get("named") else text
            row.sub, row.missing, row.look = body, not ready, setup

    # ------------------------------------------------------------------ clashes

    def tell_apart(self):
        """Rows of one group that read the same get what tells them apart, then their file name, then a number if
        that is not enough."""
        for attribute in ("clash", "internal", None):
            seen = collections.defaultdict(list)
            for row in self.rows:
                seen[(row.group, row.text.lower())].append(row)
            for rows in seen.values():
                if len(rows) < 2:
                    continue
                if attribute and len({str(getattr(r, attribute)).lower() for r in rows}) < 2:
                    continue        # the same on every one of them: it tells nothing apart
                for number, row in enumerate(rows, start=1):
                    extra = getattr(row, attribute) if attribute else str(number)
                    if extra and (attribute is None or extra.lower() not in row.text.lower()):
                        row.text = "%s · %s" % (row.text, extra)

    # ------------------------------------------------------------------ queries

    def groups(self):
        """The groups with rows, All first (Miscellaneous is left out while it has none)."""
        used = {r.group for r in self.rows}
        return [ALL] + [g for g in GROUPS[1:] if g in used]

    def folder_order(self, group):
        """The folder labels of one group, in the dialog's order."""
        found = {r.folder for r in self.rows if r.group == group and r.folder}
        if group == MONSTERS:
            known = [label for label in CLASS_LABELS.values() if label in found]
            return known + sorted(found - set(known), key=str.lower)
        if group == NPCS:
            tail = [f for f in (LOOKS, UNNAMED_LOOKS, NPC_PARTS) if f in found]
            return sorted(found - set(tail), key=str.lower) + tail
        if group == WEAPONS:
            types = [t for t in WEAPON_TYPES.values() if t in found] + ([TERMINAL] if TERMINAL in found else [])
            owned = [CHARACTER_PROPS] if CHARACTER_PROPS in found else []
            tail = [f for f in (ACCESSORIES, MISC_PROPS) if f in found]
            last = [f for f in (MONSTER_WEAPONS,) if f in found]
            other = sorted(found - set(types) - set(owned) - set(tail) - set(last), key=str.lower)
            return types + owned + tail + other + last
        return sorted(found, key=str.lower)

    def folders(self, group):
        """[(key, label)] for the Subfolder dropdown: "All" first, then the group's own folders; at All, "All" only
        (every group's folders in one menu is a wall of entries)."""
        if group == ALL:
            return [(FOLDER_ALL, FOLDER_ALL)]
        return [(FOLDER_ALL, FOLDER_ALL)] + [("%s|%s" % (group, f), f) for f in self.folder_order(group)]

    def subfolders(self, folder):
        """[(key, label)] for the Type dropdown under the folder key `folder`: "All", then the types its rows carry
        (a character under Character Props, a story character under Miscellaneous, an NPC's name); "All" only where
        the rows carry none."""
        if "|" not in folder:           # All, or a part row's "Parts of"
            return [(FOLDER_ALL, FOLDER_ALL)]
        group, label = folder.split("|", 1)
        types = sorted({r.sub for r in self.rows if r.group == group and r.folder == label and r.sub}, key=str.lower)
        return [(FOLDER_ALL, FOLDER_ALL)] + [("%s|%s" % (folder, sub), sub) for sub in types]

    def find(self, text="", group=ALL, folder=FOLDER_ALL, sub=FOLDER_ALL):
        """The rows matching every word of `text`, in `group`, the folder key `folder` and the subfolder key `sub`."""
        words = text.lower().split()
        wanted = None if folder == FOLDER_ALL else tuple(folder.split("|", 1))
        owner = None if sub == FOLDER_ALL else sub.rsplit("|", 1)[-1]
        return [r for r in self.rows
                if (group == ALL or r.group == group) and (wanted is None or (r.group, r.folder) == wanted)
                and (owner is None or r.sub == owner) and all(w in r.search for w in words)]

    def row(self, key):
        return next((r for r in self.rows if r.key == key), None)


_cache = {}


def _stamp(root):
    return tuple(os.path.getmtime(root / AKI / name) if (root / AKI / name).is_file() else 0
                 for name in ("WW_ModelNames.json", "WW_MonsterNames.json", "WW_Weapons.json", CATALOG_FILE))


def is_built(root):
    """Whether `load` would answer at once (the catalog is built and its name tables have not changed)."""
    root = Path(root)
    found = _cache.get(str(root.resolve()))
    return found is not None and found[0] == _stamp(root)


def load(root):
    """The catalog of an export, built once per session and again when its name tables change."""
    root = Path(root)
    stamp = _stamp(root)
    key = str(root.resolve())
    if key not in _cache or _cache[key][0] != stamp:
        _cache[key] = (stamp, Catalog(root).build())
    return _cache[key][1]


def forget():
    """Drop every built catalog, so the next `load` walks the export again (Refresh)."""
    _cache.clear()
