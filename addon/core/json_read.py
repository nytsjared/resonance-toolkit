"""Read the material JSONs and resolve their texture paths.

Pure data: nothing in here touches Blender. The two export formats are normalised to one
structure, so no later stage has to know which one a character came in.
"""

import contextlib
import functools
import json
import os
import re
from collections import OrderedDict
from pathlib import Path

from . import naming

MATERIAL_PREFIX = "MI_"
HET_SUFFIX = "_HET"
HETA_SUFFIX = "_HETA"

# Tried in this order. CharacterCubeMaps holds .hdr files.
TEXTURE_EXTENSIONS = (".png", ".tga", ".hdr")

# Not exported, and never routed to a node, so they are passed over in silence.
IGNORED_PATH = "Aki/Render/Common/"

# A character is new-generation if any main JSON references one of these.
NEW_GENERATION_SUFFIXES = ("_HN", "_FTM")

OLD = "old"
NEW = "new"


class MaterialJson:
    """One material's JSONs, normalised.

    `textures` holds the paths as written; `resolved` holds the ones that were found on
    disk. A parameter in `textures` but not in `resolved` was not found, or was ignored.
    """

    def __init__(self, material_name):
        self.material = material_name       # MI_R2T1LuhesiMd10011Hair, suffix stripped
        self.path = None                    # the main JSON, or None when it is missing
        self.parents = []                   # the parent chain above it, nearest first
        self.het_path = None                # the _HET JSON, or None
        self.heta = None                    # the _HETA companion as its own MaterialJson (its chain), or None
        self.textures = {}                  # parameter -> path as written
        self.scalars = {}                   # parameter -> float
        self.colors = {}                    # parameter -> (R, G, B, A)
        self.switches = {}                  # parameter -> bool
        self.masks = {}                     # static component mask -> (R, G, B, A) as 0/1
        self.overrides = {}                 # BasePropertyOverrides: BlendMode, OpacityMaskClipValue...
        self.het_mask = None                # the _HET file's Mask path, as written
        self.resolved = {}                  # parameter -> Path on disk
        self.het_mask_file = None           # Path on disk for het_mask
        self.default_part = None            # a skin part with no JSON of its own: the default model's
        self.model_dir = None               # the folder its textures are looked for in first
        self.home_dirs = ()                 # the importing part's folder, then the model's: searched last
        self.raw = None                     # True raw (a parent chain), False flat, None no JSON

    def __repr__(self):
        return "<MaterialJson %s %d textures>" % (self.material, len(self.textures))


# ------------------------------------------------------------------- reading and format

# Inside `cache_scope()` each file is parsed once. One import reads the same effect files many times (a Niagara
# system's transforms file once per renderer and particle), which cost more time than anything else in it.
CACHE_LIMIT = 32 * 1000 * 1000      # bytes of file text kept parsed at most; the least recently used goes first
check_changes = False               # tests: on leaving the scope, fail when a caller changed a cached value
_cache = None                       # OrderedDict {(path, size, mtime): (size, value)} while a scope is open
_held = 0


@contextlib.contextmanager
def cache_scope():
    """Parse each JSON file once while the block runs. A file is known by its path, size and modification time, so
    a file written again is read again. Callers must not change what `load` returns: the next caller gets the same
    object. A scope inside another one uses the outer cache."""
    global _cache, _held
    if _cache is not None:
        yield
        return
    _cache, _held = OrderedDict(), 0
    try:
        yield
    finally:
        cache, _cache, _held = _cache, None, 0
        if check_changes:
            changed = [key[0] for key, (_size, value) in cache.items()
                       if json.dumps(_parse(key[0]), sort_keys=True) != json.dumps(value, sort_keys=True)]
            if changed:
                raise AssertionError("a caller changed the loaded JSON of %s" % ", ".join(changed[:5]))


def cached(func):
    """Run `func` inside `cache_scope()`."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with cache_scope():
            return func(*args, **kwargs)
    return wrapper


def cached_steps(func):
    """Run the job (`core/steps.py`) `func` makes inside `cache_scope()`, from its first step to its last."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with cache_scope():
            return (yield from func(*args, **kwargs))
    return wrapper


def _parse(path):
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def load(path):
    """The parsed JSON at `path`, or None when it cannot be read."""
    global _held
    if _cache is None:
        return _parse(path)
    try:
        stat = os.stat(str(path))
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return hit[1]
    value = _parse(path)
    if value is not None:
        _cache[key] = (stat.st_size, value)
        _held += stat.st_size
        while _held > CACHE_LIMIT and len(_cache) > 1 and not check_changes:
            _key, (size, _value) = _cache.popitem(last=False)
            _held -= size
    return value


def is_raw(data):
    """A list at the top level is the raw format, a dict is the flat one."""
    return isinstance(data, list)


def raw_properties(data):
    """The `Properties` of the raw format's MaterialInstanceConstant object."""
    for entry in data:
        if isinstance(entry, dict) and entry.get("Type") == "MaterialInstanceConstant":
            return entry.get("Properties") or {}
    return {}


def _color(value):
    """A colour parameter as (R, G, B, A). Anything but the four components is ignored."""
    if not isinstance(value, dict):
        return None
    return tuple(float(value.get(key, 0.0)) for key in ("R", "G", "B", "A"))


def _named(entries, value_key):
    """Raw-format `[{ParameterInfo: {Name}, <value_key>: ...}]` -> {name: value}."""
    result = {}
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        info = entry.get("ParameterInfo") or {}
        name = info.get("Name")
        if name is None or value_key not in entry:
            continue
        result[name] = entry[value_key]
    return result


def plain_overrides(block):
    """`BasePropertyOverrides` -> {name: value}, the plain values only."""
    if not isinstance(block, dict):
        return {}
    return {name: value for name, value in block.items()
            if isinstance(value, (bool, int, float, str))}


def normalise(data):
    """Either format -> {textures, scalars, colors, switches, overrides}.

    `overrides` is `BasePropertyOverrides` -- the material-level settings (`BlendMode`,
    `OpacityMaskClipValue`, `TwoSided`). Raw keeps it in `Properties`; the flat format in
    `Parameters.Properties`.
    """
    textures, scalars, colors, switches = {}, {}, {}, {}

    if is_raw(data):
        properties = raw_properties(data)
        for name, value in _named(properties.get("TextureParameterValues"),
                                  "ParameterValue").items():
            if isinstance(value, dict) and value.get("ObjectPath"):
                textures[name] = value["ObjectPath"]
        for name, value in _named(properties.get("ScalarParameterValues"),
                                  "ParameterValue").items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                scalars[name] = float(value)
        for name, value in _named(properties.get("VectorParameterValues"),
                                  "ParameterValue").items():
            color = _color(value)
            if color is not None:
                colors[name] = color
        # Switches carry their value under `Value`, not `ParameterValue`.
        static = properties.get("StaticParameters") or {}
        for name, value in _named(static.get("StaticSwitchParameters"), "Value").items():
            switches[name] = bool(value)
        # A static component mask (`EffectMaskChannel`) is four booleans on the entry itself, not a value.
        masks = {}
        for entry in static.get("StaticComponentMaskParameters") or []:
            name = ((entry or {}).get("ParameterInfo") or {}).get("Name")
            if name:
                masks[name] = tuple(int(bool(entry.get(key))) for key in "RGBA")
        return {"textures": textures, "scalars": scalars, "colors": colors,
                "switches": switches, "masks": masks,
                "overrides": plain_overrides(properties.get("BasePropertyOverrides"))}

    if not isinstance(data, dict):
        return {"textures": {}, "scalars": {}, "colors": {}, "switches": {}, "masks": {},
                "overrides": {}}

    for name, value in (data.get("Textures") or {}).items():
        if isinstance(value, str) and value:
            textures[name] = value
        elif isinstance(value, dict) and value.get("ObjectPath"):
            # One flat layout (Xinyuehu's) writes a texture as {ObjectName, ObjectPath}.
            textures[name] = value["ObjectPath"]
    # One flat layout nests the values under `Parameters`; the other (Xinyuehu's) has
    # `Scalars`, `Colors`, `Switches` and `Properties` at the top level.
    parameters = data.get("Parameters") if "Parameters" in data else data
    parameters = parameters or {}
    for name, value in (parameters.get("Scalars") or {}).items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            scalars[name] = float(value)
    for name, value in (parameters.get("Colors") or {}).items():
        color = _color(value)
        if color is not None:
            colors[name] = color
    for name, value in (parameters.get("Switches") or {}).items():
        switches[name] = bool(value)
    flat_properties = parameters.get("Properties") or {}
    return {"textures": textures, "scalars": scalars, "colors": colors,
            "switches": switches, "masks": {},
            "overrides": plain_overrides(flat_properties.get("BasePropertyOverrides"))}


# ----------------------------------------------------------------------- texture paths

def clean_texture_path(written):
    """`.../T_X.T_X` and `.../T_X.0` both become `.../T_X`."""
    path = str(written).replace("\\", "/")
    head, separator, tail = path.rpartition("/")
    tail = tail.rsplit(".", 1)[0]
    return head + separator + tail if separator else tail


def is_ignored(written):
    """`Aki/Render/Common/` textures are not exported and never routed."""
    return IGNORED_PATH in str(written).replace("\\", "/")


def resolve_texture(written, export_root, model_dir=None, home_dirs=()):
    """The file on disk for a path as written, or None: `find_texture`'s file, or, when the export left two textures
    of that name in its folder, the one that is this texture (`same_name_twin`)."""
    found = find_texture(written, export_root, model_dir, home_dirs)
    if found is None:
        # A package can hold a texture of another name (`T_X_M` holding `T_X0_M`); FModel then writes the file under
        # the texture's name, in a folder named after the package and beside the material. The package's JSON says
        # which name that is.
        held = held_texture(written, export_root)
        if held:
            found = find_texture(clean_texture_path(written) + "/" + held, export_root, model_dir, home_dirs)
    return same_name_twin(found) if found is not None else None


def held_texture(written, export_root):
    """The name of the texture a package holds when it differs from the package's own name, from the package's JSON
    in the export; else None."""
    if export_root is None:
        return None
    cleaned = clean_texture_path(written)
    path = Path(export_root) / (cleaned + ".json")
    data = load(path) if path.is_file() else None
    for entry in data if isinstance(data, list) else []:
        if isinstance(entry, dict) and str(entry.get("Type", "")).startswith("Texture") and entry.get("Name"):
            name = str(entry["Name"])
            return name if name.lower() != cleaned.rsplit("/", 1)[-1].lower() else None
    return None


def find_texture(written, export_root, model_dir=None, home_dirs=()):
    """The file on disk for a path as written, or None.

    ⚠ **The character's folder first.** The FModel fork exports every texture a JSON names
    into the model's folder -- `T_FemaleMFace_SDF`, `T_HDMF_EM`, `T_MC_premake07_D` beside
    Suoming's own -- so the file there, by name, wins. Only a texture that is not there is
    looked for where the path says, from the export root: that is what makes a borrowed
    texture work in an export that did not copy it (Yangyang's TypeMask lives in Luosela's
    folder, Aimisi's eye Mask in the male player's).

    Last, the imported folders (`home_dirs`: the folder of the part whose mesh uses the
    material, then the imported model's): each one itself, then the sub-folders of the
    material's folder and of these, nearest first. A monster's weapon or extra part is a model
    of its own in a sub-folder (`Model/Weapon/`), and the export puts its textures beside that
    model while the material JSON stays in `Model/` and still names `Model/` as the texture's
    place. A borrowed material (a prop's) can have its textures only under the borrower's
    folder. The part's own folder goes first so a skin's sub-folder (`Model/SP1/`) holding a
    copy by the same name is not picked over it; coming last, nothing found here shadows a
    file by the same name in `Model/` itself.
    """
    cleaned = clean_texture_path(written)
    if model_dir is not None:
        name = cleaned.rsplit("/", 1)[-1]
        for extension in TEXTURE_EXTENSIONS:
            candidate = Path(model_dir) / (name + extension)
            if candidate.is_file():
                return candidate
    if export_root is not None:
        base = Path(export_root) / cleaned
        for extension in TEXTURE_EXTENSIONS:
            candidate = base.parent / (base.name + extension)
            if candidate.is_file():
                return candidate
    name = cleaned.rsplit("/", 1)[-1]
    homes = [Path(folder) for folder in home_dirs if folder is not None]
    for folder in homes:
        for extension in TEXTURE_EXTENSIONS:
            candidate = folder / (name + extension)
            if candidate.is_file():
                return candidate
    searched = []
    for folder in ([Path(model_dir)] if model_dir is not None else []) + homes:
        if folder not in searched:
            searched.append(folder)
            found = in_sub_folders(name, folder)
            if found is not None:
                return found
    return None


# FModel writes a second texture of the same name into one folder as `<name>_1.png` (`_2` ...) and keeps one
# `<name>.json`. Which file that JSON describes is decided by content: a file identical to another folder's own
# texture of that name (its JSON naming a different package) is that texture, not this one.
TWIN_SUFFIX = "_%d"
_twin_cache = {}


def package_of(json_path):
    """The `Package` a texture JSON describes (its Texture2D entry), or None."""
    data = load(json_path) if Path(json_path).is_file() else None
    for entry in data if isinstance(data, list) else []:
        if isinstance(entry, dict) and str(entry.get("Type", "")).startswith("Texture") and entry.get("Package"):
            return str(entry["Package"]).lower()
    return None


def _digest(path):
    import hashlib
    with open(path, "rb") as handle:
        return hashlib.md5(handle.read()).hexdigest()


def same_name_twin(found):
    """`found`, or its `_1` / `_2` twin in the same folder when content shows `found` is another package's texture.

    The other copies are looked for in the folder and its sub-folders, each with its own JSON. A copy of a different
    package that is byte-identical to a candidate rules that candidate out; a copy of the same package picks the
    candidate it matches. One candidate left is the texture; otherwise `found` stands."""
    found = Path(found)
    twins = []
    number = 1
    while True:
        twin = found.with_name(found.stem + TWIN_SUFFIX % number + found.suffix)
        if not twin.is_file():
            break
        twins.append(twin)
        number += 1
    if not twins:
        return found
    key = (str(found).lower(), tuple(c.stat().st_mtime for c in [found] + twins))
    if key in _twin_cache:
        return _twin_cache[key]
    own = package_of(found.with_suffix(".json"))
    candidates = [found] + twins
    chosen = found
    if own is not None:
        digests = {c: _digest(c) for c in candidates}
        left = list(candidates)
        picked = None
        level = sorted(_sub_dirs(found.parent))
        others = []
        while level:
            others += [d / found.name for d in level if (d / found.name).is_file()]
            level = sorted(g for d in level for g in _sub_dirs(d))
        for other in others:
            package = package_of(other.with_suffix(".json"))
            if package is None:
                continue
            digest = _digest(other)
            matching = [c for c in candidates if digests[c] == digest]
            if package == own and len(matching) == 1:
                picked = matching[0]
                break
            if package != own:
                left = [c for c in left if c not in matching]
        if picked is not None:
            chosen = picked
        elif len(left) == 1:
            chosen = left[0]
    _twin_cache[key] = chosen
    return chosen


def in_sub_folders(name, folder):
    """The texture `name` in a sub-folder of `folder`, the shallowest first, or None.

    Folders at one depth are tried in name order, so the result does not depend on the order
    the file system lists them in. `folder` itself is not looked in: the caller already has.
    """
    level = sorted(child for child in _sub_dirs(folder))
    while level:
        for child in level:
            for extension in TEXTURE_EXTENSIONS:
                candidate = child / (name + extension)
                if candidate.is_file():
                    return candidate
        level = sorted(grandchild for child in level for grandchild in _sub_dirs(child))
    return None


MODEL_FOLDER = "Model"


def in_parent_folders(file_name, folder):
    """`file_name` in a folder above `folder`, the nearest first, up to the model's `Model` folder; None when it is not
    there or `folder` is not inside a `Model` folder."""
    folder = Path(folder)
    above = [p for p in folder.parents]
    if not any(p.name.lower() == MODEL_FOLDER.lower() for p in above):
        return None
    for parent in above:
        candidate = parent / file_name
        if candidate.is_file():
            return candidate
        if parent.name.lower() == MODEL_FOLDER.lower():
            return None
    return None


def _sub_dirs(folder):
    try:
        return [Path(entry.path) for entry in os.scandir(folder) if entry.is_dir()]
    except OSError:
        return []


# ------------------------------------------------------------------ borrowed materials

# The two spellings the model JSON uses for the material of a slot.
MATERIAL_KEYS = ("Material", "MaterialInterface")
# A skeletal mesh writes `SkeletalMaterials` beside `Properties` rather than inside it;
# a static one writes `StaticMaterials`, and older exports write `Materials`.
MODEL_MATERIALS = ("SkeletalMaterials", "StaticMaterials", "Materials")
SLOT_NAME = "MaterialSlotName"
# `MaterialInstanceConstant'MI_R2T1QianXiaMd10011Eye'` -> the name inside the quotes.
OBJECT_NAME = re.compile(r"'(?P<name>[^']+)'\s*$")
# The slot prefixes that pair up: `MI_Face` is shaded by `HET_Face`'s mask.
MAIN_SLOT = "MI_"
HET_SLOT = "HET_"


class ModelMaterials:
    """What the model's own JSON says about the materials the model uses.

    A skin reuses whole materials from the base model rather than copying them: Linnaea's
    `R2T1LinnaeaMd20011` carries `MI_R2T1LinnaeaMd10011Eye`, `..Eye_HET`, `..Face_HET` and
    `..Face_FS`, none of which are in the skin's own folder. The model JSON names the
    folder for every material it uses, so nothing has to guess -- which matters, because
    the folder name need not match: LinNai's base model sits in `R2T1LinnaiMd10011` while
    every material in it is spelled `Linnaea`.

    Empty when the model JSON is missing -- Aimisi has no `.json` beside her `.uemodel` --
    or when the export root is unknown. Everything then falls back to the model's own
    folder.
    """

    def __init__(self):
        self.folders = {}   # material name -> the folder holding its JSON
        self.slots = {}     # slot name (MI_Face, HET_Face) -> material name (the first)
        # Every (slot name, material name) in slot order: a model may give one slot name to two materials
        # (R5Knife507's `MI_Knife` holds the blade and `Effect_01`), which `slots` keeps only the first of.
        self.slot_pairs = []
        self.part_dirs = {}  # material name -> the folder of the first imported part whose model names it

        # A twin's Blender name -> the MI it reads (`MI_..Hair@Hair02` -> `MI_..Hair`), see `twin_packages`.
        self.aliases = {}

    def __bool__(self):
        return bool(self.folders)

    def file_stem(self, material_name):
        """The JSON's stem for a material's Blender name: a twin's real MI name, else the name."""
        return self.aliases.get(material_name, material_name)

    def dir_for(self, material_name, model_dir):
        """The folder a material's JSON is in: its own model's, or the lender's.

        The model's own folder is tried first, so a character that borrows nothing reads
        only its own folder.
        """
        model_dir = Path(model_dir)
        if material_name not in self.aliases and (model_dir / (material_name + ".json")).is_file():
            return model_dir
        borrowed = self.folders.get(material_name)
        return Path(borrowed) if borrowed is not None else model_dir

    def het_for(self, material_name):
        """(the `_HET` material paired with this one, its folder), or None.

        The pairing is by slot, not by name: QianXia's skin wears
        `MI_R2T1QianXiaMd20011Face` in slot `MI_Face` and the base model's
        `MI_R2T1QianXiaMd10011Face_HET` in slot `HET_Face`, so no amount of renaming
        gets from one to the other.
        """
        for slot, name in self.slots.items():
            if name != material_name or not slot.startswith(MAIN_SLOT):
                continue
            het = self.slots.get(HET_SLOT + slot[len(MAIN_SLOT):])
            if het is not None and het in self.folders:
                return het, self.folders[het]
        return None


# The deepest chain in the export is two, and it stops at a parent that was not
# exported. The cap is only there so a malformed export cannot loop forever.
MAX_PARENTS = 8
PARENT_KEY = "Parent"
SECTIONS = ("textures", "scalars", "colors", "switches", "masks", "overrides")


# A master material's own defaults: `CachedExpressionData ▸ Parameters`, names in each
# `RuntimeEntries*` block's `ParameterInfos`, values at the same index in `ScalarValues` /
# `VectorValues` / `TextureValues`. Read only where a stage asks for the master default by
# name; nothing else falls back to it.
MASTER_BLOCKS = (("RuntimeEntries", "ScalarValues", "scalars"),
                 ("RuntimeEntries[1]", "VectorValues", "colors"),
                 ("RuntimeEntries[2]", "TextureValues", "textures"))


@functools.lru_cache(maxsize=8)
def _master_defaults_cached(path):
    return master_defaults_at_uncached(path)


def master_defaults_at(path):
    """Cached: a master JSON is about 1 MB and every material of a generation shares it."""
    return _master_defaults_cached(str(path))


def master_defaults_at_uncached(path):
    """{scalars, colors, textures} from one master JSON, or None when it carries none."""
    data = load(path)
    if not is_raw(data):
        return None
    for entry in data:
        if not isinstance(entry, dict):
            continue
        cached = entry.get("CachedExpressionData") or (
            entry.get("Properties") or {}).get("CachedExpressionData")
        parameters = (cached or {}).get("Parameters")
        if not parameters:
            continue
        found = {"scalars": {}, "colors": {}, "textures": {}}
        for block, values_key, section in MASTER_BLOCKS:
            infos = (parameters.get(block) or {}).get("ParameterInfos") or []
            values = parameters.get(values_key) or []
            for info, value in zip(infos, values):
                if not isinstance(info, dict) or not info.get("Name"):
                    continue
                if section == "scalars" and isinstance(value, (int, float)):
                    found[section][info["Name"]] = float(value)
                elif section == "colors":
                    color = _color(value)
                    if color is not None:
                        found[section][info["Name"]] = color
                elif section == "textures" and isinstance(value, dict) and value.get("ObjectPath"):
                    found[section][info["Name"]] = value["ObjectPath"]
        return found
    return None


def master_defaults(material):
    """The defaults of the master at the top of `material`'s parent chain, or None."""
    for path in reversed(getattr(material, "parents", []) or []):
        found = master_defaults_at(path)
        if found is not None:
            return found
    return None


def with_master_defaults(material):
    """A view `values.write_matches` reads: the master's `CachedExpressionData` defaults under
    the chain (child wins), for the materials whose stages ask for it (`M_Char_Com_Special`,
    the PBR monsters)."""
    from types import SimpleNamespace
    master = master_defaults(material) or {}
    return SimpleNamespace(
        material=getattr(material, "material", None),
        scalars=dict(master.get("scalars", {}), **material.scalars),
        colors=dict(master.get("colors", {}), **material.colors),
        switches=dict(material.switches),
        textures=dict(master.get("textures", {}), **material.textures))


# A material setting resolved the way UE resolves it: the nearest instance whose `BasePropertyOverrides` flags
# `bOverride_<key>`, else the master's own property, else UE's default. A flagged key with no value is the default
# (FModel leaves a default unwritten: the left pistol's `bOverride_TwoSided` alone means one-sided).
BASE_DEFAULTS = {"BlendMode": "BLEND_Opaque", "TwoSided": False, "OpacityMaskClipValue": 0.3333,
                 "ShadingModel": "MSM_DefaultLit"}           # UE's FMaterialInstanceBasePropertyOverrides defaults
MATERIAL_TYPE = "Material"


def base_property(material, key):
    """`key` (`BlendMode`, `TwoSided`, `OpacityMaskClipValue`) for one MaterialJson."""
    default = BASE_DEFAULTS.get(key)
    for path in [getattr(material, "path", None)] + list(getattr(material, "parents", []) or []):
        data = load(path) if path is not None else None
        entry = next((e for e in data if isinstance(e, dict) and isinstance(
            e.get("Properties"), dict)), None) if isinstance(data, list) else None
        if entry is None:
            continue
        properties = entry["Properties"]
        if entry.get("Type") == MATERIAL_TYPE:
            return properties.get(key, default)
        block = properties.get("BasePropertyOverrides") or {}
        # UE drops a bool's `b` in the override's name: `bHasTranslucentPreDepth` -> `bOverride_HasTranslucentPreDepth`.
        bare = key[1:] if len(key) > 1 and key[0] == "b" and key[1].isupper() else key
        if block.get("bOverride_" + key) or block.get("bOverride_" + bare):
            return block.get(key, default)
    return default


def two_sided(material):
    """`TwoSided` for one MaterialJson: up the parent chain for the raw format. The flat format has no parent;
    its `BasePropertyOverrides` already hold the resolved value, and an absent value means one-sided."""
    if getattr(material, "raw", None) is False:
        return bool((material.overrides or {}).get("TwoSided", False))
    return bool(base_property(material, "TwoSided"))


def parent_json_for(data, export_root):
    """The `Parent` material's JSON, when the export has it.

    ⚠ **Only the raw format has a parent.** It is UE's own dump, where a material instance
    lists the parameters it *overrides* and inherits the rest. The flat format carries no
    `Parent` key at all: that exporter writes the whole resolved set, commons included, so
    there is nothing above it to read.
    """
    if export_root is None or not is_raw(data):
        return None
    parent = raw_properties(data).get(PARENT_KEY)
    if not isinstance(parent, dict) or not parent.get("ObjectPath"):
        return None
    candidate = Path(export_root) / (clean_texture_path(parent["ObjectPath"]) + ".json")
    return candidate if candidate.is_file() else None


def read_chain(path, export_root, report=None):
    """One JSON merged with everything it inherits. Returns (parsed, chain, ok).

    The child always wins, key by key and section by section, which is what a UE material
    instance does. Most parents are the shared library instances -- `MI_Char_Body`,
    `MI_CharV2_Face`, `MI_Char_Eye` -- under `Character/MaterialInstance`. They are followed
    like any other parent and fill the values a character's JSON leaves out. The master
    `Material`s above them carry no instance parameters.

    What it is for: Mone's skin overrides two texture parameters on her `Eye` and takes
    `MainTex` from the base model's `Eye` above it. It also fills in the long tail of hair
    values that a `Hair` inherits from its own `Bangs` -- Luhesi, QianXia, TaiDaoNv and
    Xuanling all do that.
    """
    data = load(path)
    if data is None:
        if report is not None:
            report.warn("json", "%s could not be parsed" % Path(path).name)
        return normalise(None), [], False

    parsed = normalise(data)
    parsed["raw"] = is_raw(data)
    seen = {Path(path).resolve()}
    chain = []
    while len(chain) < MAX_PARENTS:
        parent_path = parent_json_for(data, export_root)
        if parent_path is None:
            break
        resolved = parent_path.resolve()
        if resolved in seen:
            # A cycle, or a parent already merged. Either way there is nothing new above.
            break
        seen.add(resolved)
        data = load(parent_path)
        if data is None:
            if report is not None:
                report.warn("json", "%s, the parent of %s, could not be parsed"
                                    % (parent_path.name, Path(path).name))
            break
        chain.append(parent_path)
        above = normalise(data)
        for section in SECTIONS:
            for key, value in above[section].items():
                parsed[section].setdefault(key, value)
    return parsed, chain, True


def material_slots(entry):
    """The material slots of one object in the model JSON, wherever it keeps them."""
    for holder in (entry, entry.get("Properties") or {}):
        if not isinstance(holder, dict):
            continue
        for key in MODEL_MATERIALS:
            slots = holder.get(key)
            if isinstance(slots, list):
                return [slot for slot in slots if isinstance(slot, dict)]
    return []


def model_json_for(model_path):
    """The `.json` the exporter writes beside a `.uemodel`, or None.

    A variant mesh in a folder of its own may have it one level up, named after that folder: Kronaclaw's
    `Model\\SP1\\MP1YingSunMd10401\\MP1YingSunMd00401.uemodel` has `Model\\SP1\\MP1YingSunMd10401.json`. That one
    counts only when the mesh it describes has the `.uemodel`'s name.
    """
    path = Path(model_path)
    sibling = path.with_suffix(".json")
    if sibling.is_file():
        return sibling
    above = path.parent.parent / (path.parent.name + ".json")
    if above.is_file() and any(isinstance(e, dict) and naming.same_asset(str(e.get("Name") or ""), path.stem)
                               and material_slots(e) for e in load(above) or []):
        return above
    return None


# Two MIs of one name in one import (Suhsin `MB1TianyanhuanxinMd00311`: `Model\MI_..Hair` on slot `MI_Hair01`,
# `Model\.._Hair02\MI_..Hair` on slot `MI_Hair02` and on the `_Hair02` mesh) are two materials in game. UEFormat names
# a Blender material by the MI's name alone and reuses one of that name, so both slots would wear one material. The
# one outside the base model's folder takes the name `<MI>@<folder>` (`MI_..Hair@Hair02`); `ModelMaterials.aliases`
# reads it back to its own JSON.
TWIN_MARK = "@"


def twin_name(leaf, folder, base_dir):
    """`MI_..Hair@Hair02` for `MI_..Hair` in `Model\\MB1TianyanhuanxinMd00311_Hair02\\`: the folder's name, less the
    model's name in front of it."""
    tail = Path(folder).name
    model = Path(base_dir).parent.name if Path(base_dir).name.lower() == "model" else Path(base_dir).name
    if model and tail.lower().startswith(model.lower() + "_"):
        tail = tail[len(model) + 1:]
    return leaf + TWIN_MARK + tail


def real_name(name):
    """The MI a material's Blender name reads: `MI_..Hair` for `MI_..Hair@Hair02.001`."""
    return naming.strip_suffix(name).split(TWIN_MARK, 1)[0]


def twin_packages(model_paths, export_root, blueprint=None):
    """{cleaned MI package, lower case: its twin name} for the MIs of one name that this import's models (the base
    first) put on their slots from more than one package. The one in the base model's folder keeps its name (with
    none there, the first met); the others are twins. {} when every name has one package."""
    from ..importer import bp_overrides
    paths = [Path(p) for p in model_paths if p]
    if export_root is None or not paths:
        return {}
    by_leaf = OrderedDict()
    for index, path in enumerate(paths):
        for _slot, reference in bp_overrides.overridden_slots(path, export_root, blueprint if index == 0 else None):
            if not isinstance(reference, dict) or not reference.get("ObjectPath"):
                continue
            cleaned = clean_texture_path(reference["ObjectPath"])
            leaf = cleaned.rsplit("/", 1)[-1]
            packages = by_leaf.setdefault(leaf.lower(), [])
            if cleaned.lower() not in [p.lower() for p in packages]:
                packages.append(cleaned)
    base_dir = paths[0].parent.resolve()
    found = {}
    for packages in by_leaf.values():
        if len(packages) < 2:
            continue
        home = next((p for p in packages if (Path(export_root) / p).parent.resolve() == base_dir), packages[0])
        for package in packages:
            if package != home:
                found[package.lower()] = twin_name(package.rsplit("/", 1)[-1], (Path(export_root) / package).parent,
                                                   paths[0].parent)
    return found


def model_materials(model_path, export_root, blueprint=None, twins=None):
    """Read the model's own JSON for where its materials live, with the blueprint's material overrides in place
    (`bp_overrides`; `blueprint` the (package, component) that placed it, else found from the model).

    Only the model's own materials are recorded: for a Role model the ones named
    `MI_R2T1<character>Md<nnnnn><part>` or sitting in the model's own folder; for an NPC, weapon or prop every
    one outside the shared library. The shared instances a model also names, `MI_Eye_OL`, `MI_6XingStar` and
    `MI_Empty`, have folders of their own in the export, and following those would start reading JSONs the
    material setup deliberately ignores. The XingStar ones are read from the library by `read_material`
    instead.
    """
    from . import kinds
    from ..shading import routing

    found = ModelMaterials()
    if export_root is None and kinds.kind_of(model_path) != kinds.NPC:
        return found
    role = kinds.kind_of(model_path) == kinds.ROLE
    model_json = model_json_for(model_path)
    if model_json is None:
        return found
    data = load(model_json)
    if not is_raw(data):
        return found

    from ..importer import bp_overrides
    overrides, _missing = bp_overrides.by_index(model_path, export_root, blueprint) if export_root is not None         else ({}, [])
    for entry in data:
        if not isinstance(entry, dict):
            continue
        slots = material_slots(entry)
        for index, slot in enumerate(slots):
            material = next((slot[key] for key in MATERIAL_KEYS
                             if isinstance(slot.get(key), dict)), None)
            slot_name = slot.get(SLOT_NAME)
            if index in overrides:
                material = bp_overrides.reference(overrides[index])
            if material is None or not material.get("ObjectPath"):
                continue
            cleaned = clean_texture_path(material["ObjectPath"])
            match = OBJECT_NAME.search(str(material.get("ObjectName") or ""))
            name = match.group("name") if match else cleaned.rsplit("/", 1)[-1]
            # An NPC's material whose JSON sits beside its own part (always, in the export; also a part copied out of
            # it, or read without an export root) is read there; anything else from its package's folder.
            # A twin (one MI name, two packages: Suhsin's `Model/` and `_Hair02/` `MI_..Hair`) is read from its own
            # package, never from the JSON of that name beside the part, which is the other package's.
            beside = Path(model_path).parent
            twin = (twins or {}).get(cleaned.lower())
            own_json = not role and not twin and (beside / (name + ".json")).is_file()
            folder = beside if own_json or export_root is None else (Path(export_root) / cleaned).parent
            # An NPC, weapon or prop names its own materials by no pattern; anything outside
            # the shared library is its own. A Role model's own are `MI_R2T1<Char>Md<n><part>`,
            # or -- Phrolova's `NHT1FuluoluoLifu` outfit, whose are `MI_NHT1FuluoluoLifuUp` --
            # any material in the model's own folder.
            library = "MaterialInstance" in Path(cleaned).parts
            own = (routing.PART_NAME.match(name) or (not library and folder.resolve()
                                                     == Path(model_path).parent.resolve())
                   if role else not library)
            if not folder.is_dir() or not (own or (not library and bp_overrides.is_forced(model_path))):
                continue
            if twin:
                found.aliases[twin] = name
                name = twin
            found.folders[name] = folder
            found.part_dirs.setdefault(name, Path(model_path).parent)
            if index in overrides and slot_name:
                slot_name = bp_overrides.part_slot(slot_name, name)
            if slot_name:
                found.slots.setdefault(str(slot_name), name)
                found.slot_pairs.append((str(slot_name), name))
        if overrides and slots:
            break       # the overrides index the mesh's own slots, the first entry that has them
    return found


def character_materials(model_path, others, export_root, blueprint=None):
    """`model_materials` for a model and its other parts (a second part, an NPC's Face and
    Hair): one ModelMaterials, the model's own first. For an NPC, weapon or prop, each
    material's part is registered from its slot -- again by every tool, since the registry
    does not outlive Blender."""
    from . import kinds
    from ..shading import routing
    twins = twin_packages([model_path] + [o for o in others if o is not None], export_root, blueprint)
    found = model_materials(model_path, export_root, blueprint, twins)
    for other in others:
        if other is None:
            continue
        more = model_materials(other, export_root, twins=twins)
        found.aliases.update(more.aliases)
        for name, folder in more.folders.items():
            found.folders.setdefault(name, folder)
        for slot, name in more.slots.items():
            found.slots.setdefault(slot, name)
        for name, folder in more.part_dirs.items():
            found.part_dirs.setdefault(name, folder)
        found.slot_pairs += more.slot_pairs
    if model_path is not None and kinds.kind_of(model_path) != kinds.ROLE:
        routing.register_parts(found.slot_pairs)
    elif model_path is not None:
        # A Role material its name gives no part (`MI_NHT1FuluoluoLifuUp`) takes its
        # slot's (`MI_Up`); the `MI_R2T1...` ones keep the part their name gives.
        routing.register_parts([(slot, name) for slot, name in found.slot_pairs
                                if not routing.PART_NAME.match(name)])
    for name, folder in found.folders.items():
        if on_xinhen(Path(folder) / (name + ".json"), export_root):
            routing.register_xingstar(name)
    if model_path is not None and kinds.kind_of(model_path) == kinds.NPC:
        for name, folder in found.folders.items():
            if routing.part_kind(name) == "Face" and not is_real_face(Path(folder) / (name + ".json"), export_root):
                routing.register_not_face(name)
    return found


def is_real_face(path, export_root):
    """Does this face material have what a face needs: a face SDF in its chain, or a `Face` instance as its parent?
    A cube's face (parent `MI_Char_Body`) and a robot's have neither. True when the JSON is missing or not raw."""
    seen = set()
    first = True
    while path is not None and path.is_file() and len(seen) < MAX_PARENTS:
        resolved = path.resolve()
        if resolved in seen:
            break
        seen.add(resolved)
        data = load(path)
        if data is None or not is_raw(data):
            return True
        properties = raw_properties(data)
        if "_SDF" in json.dumps(properties.get("TextureParameterValues") or []):
            return True
        parent = properties.get(PARENT_KEY)
        if not isinstance(parent, dict) or not parent.get("ObjectPath"):
            break
        if "Face" in clean_texture_path(parent["ObjectPath"]).rsplit("/", 1)[-1]:
            return True
        first = False
        path = parent_json_for(data, export_root)
    return first and not seen


def on_xinhen(path, export_root):
    """Does this material JSON sit on `M_Char_XinHen`, the Tacet Mark master? Read by
    the `Parent` names up its chain, so the master need not be exported."""
    from ..shading import routing
    seen = set()
    while path is not None and path.is_file() and len(seen) < MAX_PARENTS:
        resolved = path.resolve()
        if resolved in seen:
            return False
        seen.add(resolved)
        data = load(path)
        if data is None or not is_raw(data):
            return False
        parent = raw_properties(data).get(PARENT_KEY)
        if not isinstance(parent, dict) or not parent.get("ObjectPath"):
            return False
        if clean_texture_path(parent["ObjectPath"]).rsplit("/", 1)[-1] == routing.XINHEN_MASTER:
            return True
        path = parent_json_for(data, export_root)
    return False


# ------------------------------------------------------------------------ the whole set

# A state number on the end of a part: Eye01, Hair_2, Up3.
STATE_SUFFIX = re.compile(r"_?\d+$")


def het_json_for(material_name, model_dir, model=None):
    """The `_HET` file for a material, or None.

    `MI_<stem>_HET.json` first. A character with more than one state numbers its parts but
    keeps one `_HET` between them: TaiDaoNv has `Eye01` and `Eye02` and a single
    `Eye_HET`, so the state number comes off and the base name is tried as well.

    Only when neither is beside the material does the model JSON get a say. It pairs the
    two by slot, which is the one thing that reaches a borrowed `_HET`: a skin's own
    `Face` sits in slot `MI_Face` next to the base model's `Face_HET` in `HET_Face`, and
    the names share nothing to match on.
    """
    model_dir = Path(model_dir)
    direct = model_dir / (material_name + HET_SUFFIX + ".json")
    if direct.is_file():
        return direct

    base = STATE_SUFFIX.sub("", material_name)
    if base != material_name:
        shared = model_dir / (base + HET_SUFFIX + ".json")
        if shared.is_file():
            return shared

    paired = model.het_for(material_name) if model is not None else None
    if paired is not None:
        borrowed = Path(paired[1]) / (paired[0] + ".json")
        if borrowed.is_file():
            return borrowed
    return None


# A skin part with no JSON of its own: a JSON in the skin's folder (or wherever the model JSON
# points) is used whole, textures and values, hair included; only a part with none anywhere
# reads the default model's same part, `MI_R2T1<character>Md10011<part>`.
DEFAULT_MODEL = "10011"
MODEL_NAME = re.compile(r"^(?P<head>MI_R2T1[A-Za-z]+Md)(?P<number>\d+)(?P<part>[A-Za-z].*)$")


def default_part_json(material_name, model_dir):
    """The default model's JSON for a skin's part, or None (a default model's own material, or none found).

    Searched for by name inside the character's folder, because the default model's folder
    need not be spelled like its materials (LinNai's is `R2T1LinnaiMd10011`). Rover keeps a
    second, different copy under `NewVersion`, and the male Rover under `NewModel`; the
    model folder proper (`R2T1...Md10011`) wins, which is the one Nanzhu's skin names for
    its skeleton.
    """
    match = MODEL_NAME.match(material_name)
    if match is None or match.group("number") == DEFAULT_MODEL:
        return None
    wanted = match.group("head") + DEFAULT_MODEL + match.group("part") + ".json"
    character_dir = Path(model_dir).parent.parent
    found = sorted(set(character_dir.glob("*/Model/" + wanted))
                   | set(character_dir.glob("*/*/Model/" + wanted)))
    found.sort(key=lambda path: not (path.parent.parent.name.startswith("R2T1")
                                     and path.parent.parent.name.endswith(DEFAULT_MODEL)))
    return found[0] if found else None


# The shared Tacet Mark instances (`MI_3XingStar`, `MI_5XingStar`, `MI_6XingStar`)
# live here, relative to the export root. Every model JSON that names one points here; Jinxi
# has no model JSON, so the folder is looked in by name.
LIBRARY_MATERIALS = "Client/Content/Aki/Character/MaterialInstance/Material"


def library_json_for(material_name, export_root):
    """A XingStar material's JSON in the library, or None."""
    from ..shading import routing
    if export_root is None or not routing.is_xingstar(material_name):
        return None
    candidate = Path(export_root) / LIBRARY_MATERIALS / (material_name + ".json")
    return candidate if candidate.is_file() else None


def is_library(path, export_root):
    """True when `path` is a JSON in the shared library folder."""
    return (export_root is not None and path is not None
            and Path(path).parent == Path(export_root) / LIBRARY_MATERIALS)


def read_material(material_name, model_dir, export_root, report=None, model=None):
    """One material's main JSON and the parent chain above it, plus the `Mask` of
    its `_HET` file if there is one.

    Nothing else is read: not `_OL`, `_HETA`, `_FS`. The model JSON is read once, by
    `model_materials`, for where borrowed materials live and which slots pair up.
    A missing main JSON is a warning; the material is still replaced by its template.
    """
    material = MaterialJson(naming.strip_suffix(material_name))
    model = model if model is not None else ModelMaterials()
    home_dirs = (model.part_dirs.get(material.material), Path(model_dir))
    model_dir = model.dir_for(material.material, model_dir)
    # A twin (`MI_..Hair@Hair02`) reads its own MI's JSON, in its own folder (`twin_packages`).
    stem = model.file_stem(material.material)

    main_path = model_dir / (stem + ".json")
    if not main_path.is_file():
        main_path = library_json_for(material.material, export_root) or main_path
    if not main_path.is_file():
        # A variant mesh in a sub-folder of its own wears the MIs one level up (a monster's `Model\SP1\<variant>\`
        # mesh and the `Model\SP1\` MIs).
        found = in_parent_folders(stem + ".json", model_dir)
        if found is not None:
            main_path, model_dir = found, found.parent
    if not main_path.is_file():
        # A skin part with no JSON of its own: the default model's same part, its _HET beside it.
        default = default_part_json(material.material, model_dir)
        if default is not None:
            main_path, model_dir, material.default_part = default, default.parent, default
    if main_path.is_file():
        parsed, chain, ok = read_chain(main_path, export_root, report)
        if not ok:
            pass  # already reported; the material is still replaced by its template
        else:
            material.path = main_path
            material.parents = chain
            material.textures = parsed["textures"]
            material.scalars = parsed["scalars"]
            material.colors = parsed["colors"]
            material.switches = parsed["switches"]
            material.masks = parsed["masks"]
            material.overrides = parsed["overrides"]
            material.raw = parsed["raw"]
    elif report is not None:
        report.warn("json", "no JSON for %s (%s)" % (material.material, main_path.name))

    het_path = het_json_for(stem, model_dir, model)
    if het_path is None:
        # A missing _HET is worth a line of its own for Face and Eye. Everywhere else the
        # node keeps its placeholder in silence.
        from ..shading import routing
        if report is not None and routing.het_expected(material.material):
            report.warn("json", "no %s JSON for %s, so MaskHET keeps its placeholder"
                                % (HET_SUFFIX.strip("_"), material.material))
    else:
        # Only the Mask. The _HET file's own parameters belong to the see-through pass
        # and must never reach the eye. It inherits like any other instance: a
        # skin's `_HET` can override nothing at all and carry only a parent.
        het_parsed, _chain, ok = read_chain(het_path, export_root, report)
        if ok:
            material.het_path = het_path
            material.het_mask = het_parsed["textures"].get("Mask")

    # The _HETA companion redraws the part over a body that stamps the stencil. Only its values are read; its
    # parent is the part itself, so the chain gives the values the game uses for that pass.
    heta_path = model_dir / (stem + HETA_SUFFIX + ".json")
    if heta_path.is_file():
        heta_parsed, heta_chain, ok = read_chain(heta_path, export_root, report)
        if ok:
            heta = MaterialJson(material.material + HETA_SUFFIX)
            heta.path, heta.parents = heta_path, heta_chain
            heta.scalars, heta.colors = heta_parsed["scalars"], heta_parsed["colors"]
            heta.switches, heta.overrides = heta_parsed["switches"], heta_parsed["overrides"]
            heta.raw = heta_parsed["raw"]
            material.heta = heta

    material.model_dir = model_dir
    material.home_dirs = home_dirs
    resolve_all(material, export_root, model_dir, report)
    return material


def resolve_all(material, export_root, model_dir, report=None):
    """Fill `resolved` from `textures`, reporting the ones that are not on disk."""
    for parameter, written in material.textures.items():
        if is_ignored(written):
            continue
        found = resolve_texture(written, export_root, model_dir, material.home_dirs)
        if found is not None:
            material.resolved[parameter] = found
        elif report is not None:
            stem = clean_texture_path(written).rsplit("/", 1)[-1]
            report.warn("texture", "%s.%s: no file for %s"
                                   % (material.material, parameter,
                                      clean_texture_path(written)))
            report.missing_file(stem, "%s.%s" % (material.material, parameter))

    if material.het_mask and not is_ignored(material.het_mask):
        found = resolve_texture(material.het_mask, export_root, model_dir, material.home_dirs)
        if found is not None:
            material.het_mask_file = found
        elif report is not None:
            cleaned = clean_texture_path(material.het_mask)
            report.warn("texture", "%s _HET Mask: no file for %s"
                                   % (material.material, cleaned))
            report.missing_file(cleaned.rsplit("/", 1)[-1],
                                "%s _HET Mask" % material.material)
    return material.resolved


HAIR_KINDS = ("Hair", "Bangs")


class Generations:
    """A character's shading, decided separately for the hair and for the body.

    Most characters are one or the other throughout. QianXia is not: her `Hair` and
    `Bangs` name `_HN` and `_FTM` textures while her `Face`, `Up`, `Down` and `Alpha` name
    none, so her hair is new-generation and the rest of her is old.
    """

    def __init__(self, hair=OLD, body=OLD):
        self.hair = hair
        self.body = body
        # An NPC, weapon or prop decides per material, by its chain.
        self.by_material = {}

    def of(self, material_name):
        """The generation a material is shaded with."""
        from . import naming
        from ..shading import routing
        own = self.by_material.get(naming.strip_suffix(material_name))
        if own is not None:
            return own
        return self.hair if routing.part_kind(material_name) in HAIR_KINDS else self.body

    @property
    def split(self):
        return self.hair != self.body

    def __str__(self):
        if not self.split:
            return self.body
        return "hair %s, body %s" % (self.hair, self.body)

    def __repr__(self):
        return "<Generations %s>" % self


def is_new(material):
    """One material names a `_HN` or `_FTM` texture.

    Only the presence of one proves anything. A `Face` never carries either -- its type
    mask is an `_ID` -- so absence cannot be read as old, which is why the decision is
    taken over a group of materials rather than one at a time.
    """
    for written in material.textures.values():
        if clean_texture_path(written).endswith(NEW_GENERATION_SUFFIXES):
            return True
    return False


# A chain through these is new-generation (`M_CharV2_Com`).
V2_CHAIN = ("M_CharV2", "MI_CharV2")


def chain_generation(material):
    """NEW when the material's chain reaches `M_CharV2_Com`, else OLD."""
    chain = [material.path] + list(getattr(material, "parents", []) or [])
    return NEW if any(p is not None and Path(p).stem.startswith(V2_CHAIN) for p in chain) else OLD


def decide_generations(materials, per_material=False):
    """New for the hair if any Hair or Bangs material names one, likewise the body.
    `per_material` (an NPC, weapon or prop): each by its own chain."""
    from ..shading import routing
    generations = Generations()
    if per_material:
        generations.by_material = {name: chain_generation(m) for name, m in materials.items()}
        return generations
    for name, material in materials.items():
        if not is_new(material):
            continue
        if routing.part_kind(name) in HAIR_KINDS:
            generations.hair = NEW
        else:
            generations.body = NEW
    return generations


def material_names(mesh):
    """The mesh's material names, suffixes stripped, in slot order and without repeats."""
    names = []
    for slot in mesh.material_slots:
        if slot.material is None:
            continue
        name = naming.strip_suffix(slot.material.name)
        if name not in names:
            names.append(name)
    return names


def run(ctx, names=None):
    """Read every material's JSON. Stores {material name: MaterialJson} and the generation on the context."""
    if names is None:
        if ctx.mesh is None:
            raise ValueError("no mesh on the context and no material names given")
        names = material_names(ctx.mesh)

    model_dir = Path(ctx.model_path).parent
    # A second part has a model JSON of its own, naming its own materials' folders; so do an
    # NPC's Face and Hair. An NPC, weapon or prop takes its parts from the slots.
    from . import kinds
    ctx.model_materials = character_materials(
        ctx.model_path, list(getattr(ctx, "part_paths", [None, None])[1:]), ctx.export_root,
        getattr(ctx, "blueprint_component", None))
    if model_json_for(ctx.model_path) is None and kinds.kind_of(ctx.model_path) != kinds.ROLE:
        # No slots to name the parts: a monster material's own name gives its part.
        from ..shading import routing
        named = [n for n in names if not routing.part_of(n) and routing.part_from_name(n)]
        for name in named:
            routing.register_part(name, routing.part_from_name(name))
        if named:
            ctx.report.note("json: %s has no model JSON; parts from the material names: %s"
                            % (Path(ctx.model_path).name, ", ".join(named)))
    ctx.json = {}
    for name in names:
        if not name.startswith(MATERIAL_PREFIX):
            # The material setup decides what to do with a name like this; here only what can be read is read.
            ctx.report.warn("material", "%s is not named MI_..., so it has no JSON" % name)
        ctx.json[name] = read_material(name, model_dir, ctx.export_root, ctx.report,
                                       ctx.model_materials)

    # Worth a line: a skin wears some of the base character's materials, so what
    # those parts look like is decided by another model's folder.
    borrowed = sorted(name for name, material in ctx.json.items()
                      if any(found is not None and found.parent != model_dir
                             and not is_library(found, ctx.export_root)
                             for found in (material.path, material.het_path)))
    if borrowed:
        ctx.report.warn("json", "%d material(s) read from another model's folder: %s"
                                % (len(borrowed), ", ".join(borrowed)))
    library = sorted(name for name, material in ctx.json.items()
                     if is_library(material.path, ctx.export_root))
    if library:
        ctx.report.note("json: read from the library: %s" % ", ".join(library))

    # A skin part with no JSON of its own reads the default model's.
    lent = sorted("%s <- %s" % (name, material.default_part.stem)
                  for name, material in ctx.json.items() if material.default_part)
    if lent:
        ctx.report.warn("json", "skin: %d part(s) have no JSON of their own and read the default model's: %s"
                                % (len(lent), "; ".join(lent)))

    # A raw JSON overrides its parent and inherits the rest, so what these
    # materials hold is partly another material's.
    inherited = sorted("%s <- %s" % (name, material.parents[0].stem)
                       for name, material in ctx.json.items() if material.parents)
    if inherited:
        ctx.report.warn("json", "%d material(s) inherit from a parent: %s"
                                % (len(inherited), "; ".join(inherited)))

    ctx.generations = decide_generations(
        ctx.json, per_material=kinds.kind_of(ctx.model_path) != kinds.ROLE)
    # A lining mesh keeps the generation of its own chain: Linnaea's is old (`M_Char_Com`) under a new outfit.
    for name in getattr(ctx, "lining_materials", None) or ():
        if name in ctx.json:
            ctx.generations.by_material[name] = chain_generation(ctx.json[name])
    return ctx.json
