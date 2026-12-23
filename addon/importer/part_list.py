"""One list of parts: which part is the base, how each other part joins it, and what is refused.

The Import panel holds one list of `.uemodel` files, whatever the model is. The first file is the base, except that an
NPC's Suit becomes the base when the list starts with an NPC part (the Suit carries the NPC's armature and name). Every
other file joins the base one of three ways (`core.context`):

* a **split part of the base's own Role model** (`R2T1<Char>Md<n>_<part>` in the same folder): one skeleton, joined as
  `model_parts.merge` joins two parts, under the model's own checks over all such parts together: nothing worn twice,
  the numbered parts sharing one state number, and the plain model never with a split part of its own;
* a part of the base's **own monster** (the same monster folder) or **own NPC body type** (the same `NPC/<Body>`): its
  missing bones are copied on by name, a static mesh joins where the export placed it (`npc_parts.merge`). Two of a
  monster's parts wearing one MI asset (read from the mesh JSON's slots) are a warning, not a refusal: the game draws
  one MI on two meshes often (a gun on the body's MI, a hair part, eight leaves), and the files cannot tell that from
  an alternative picked twice (Hecate's `_Sub01` re-wears her `Parts1` / `Parts2`). Two MIs of one name in different
  folders are two materials;
* a model of **another folder whose bones are all in the base**: a garment (Zani's `EZanniKaixiongMd10011`), joined
  the same way, with no bone added.

Anything else is refused before the scene is touched: in the game it hangs from a socket, and Blueprint Meshes places
it when a blueprint of the base attaches it. Find Model's monster rows leave such meshes out by the same rule
(`catalog.Catalog.socket_meshes`).
"""

import json
from pathlib import Path

from ..core import context, export_layout, json_read, kinds, naming, paths
from . import model_parts, npc_parts

NPC_DIR, MONSTER_DIR = "NPC", "Monster"


def _below(path, folder):
    """The folder names below `Character/<folder>` in `path`, or None when it is not there."""
    found = Path(path).parts
    if kinds.CHARACTER_DIR not in found:
        return None
    rest = found[found.index(kinds.CHARACTER_DIR) + 1:]
    return list(rest[1:]) if rest and rest[0] == folder else None


def monster_folder(path):
    """`Boss/MB1HecateMd00601` for a file anywhere below that monster's folder, else None."""
    rest = _below(path, MONSTER_DIR)
    return "/".join(rest[:2]) if rest and len(rest) >= 3 else None


def npc_body(path):
    """`FemaleM` for a file below `Character/NPC/FemaleM`, else None."""
    rest = _below(path, NPC_DIR)
    return rest[0] if rest and len(rest) >= 2 else None


def order(chosen):
    """(base, others) from the list as it stands, empty entries skipped. With an NPC part first, the list's Suit is
    the base; otherwise the first file is."""
    found = [Path(p) for p in chosen if p]
    if not found:
        return None, []
    if npc_parts.body_type(found[0]) is not None:
        return npc_parts.order(found)
    return found[0], found[1:]


def join_of(base, path):
    """The way `path` joins `base`, by where the files are: a split part of the same Role model, a part of the same
    monster or NPC body type, or None for a model of another folder (a garment if its bones allow; `check` decides)."""
    base, path = Path(base), Path(path)
    if model_parts.model_of(base) and model_parts.model_of(path) == model_parts.model_of(base) \
            and base.parent.resolve() == path.parent.resolve():
        return context.MODEL_PART
    folder = monster_folder(base)
    if folder is not None and monster_folder(path) == folder:
        return context.OWN_PART
    body = npc_body(base)
    if body is not None and npc_body(path) == body:
        return context.OWN_PART
    # Generic NPC parts outside the export's NPC folders: the same body type, by their skeletons.
    body = npc_parts.body_type(base) if body is None else None
    if body is not None and npc_parts.body_type(path) == body:
        return context.OWN_PART
    return None


def plan(chosen):
    """(base, [(path, join or None)]) for the list as it stands."""
    base, others = order(chosen)
    return base, [(path, join_of(base, path) if base is not None else None) for path in others]


def attached_by(export_root, base, path):
    """The blueprints (tags, `BP_x`) of the base's character whose attachments list `path`'s package (either layout,
    `export_layout.attachments_files`)."""
    if export_root is None:
        return []
    root = Path(export_root)
    package = paths.to_path(path)
    try:
        relative = package.relative_to(root).with_suffix("").as_posix()
    except ValueError:
        return []
    found = []
    for tag, entry in export_layout.attachments_files(root):
        if not tag.startswith("BP_"):
            continue
        try:
            text = entry.read_text("utf-8")
        except OSError:
            continue
        if relative not in text:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        mesh = ((data.get("characterMesh") or {}).get("mesh") or "")
        if mesh and model_parts.model_of(Path(mesh).name) == model_parts.model_of(base):
            found.append(tag)
    return found


def worn_materials(path, part):
    """({key: MI name}, by asset): the MIs a mesh wears, keyed by package (lower case) from its JSON's slots, else by
    name (lower case) when the JSON is missing."""
    found = {}
    entry_file = json_read.model_json_for(path)
    for entry in (json_read.load(entry_file) or []) if entry_file is not None else []:
        if not isinstance(entry, dict):
            continue
        for slot in json_read.material_slots(entry):
            reference = next((slot[k] for k in json_read.MATERIAL_KEYS if isinstance(slot.get(k), dict)), None)
            if isinstance(reference, dict) and reference.get("ObjectPath"):
                package = json_read.clean_texture_path(reference["ObjectPath"])
                found[package.lower()] = package.rsplit("/", 1)[-1]
        if found:
            return found, True
    return {name.lower(): name for name in part.all_materials}, False


def join_by_bones(base, path, part_of=model_parts.read):
    """How a file of another folder joins `base`, by its bones: (GARMENT, "") when they are all in the base's, (None,
    "") when they are not (in the game it hangs from a socket), (None, why) when the file cannot be read. `part_of`
    reads a file into a `Part` (`model_parts.read`, or a caching wrapper of it)."""
    found, why = part_of(Path(path))
    if found is None:
        return None, why
    base_part, _why = part_of(Path(base))
    base_bones = set(base_part.bones) if base_part is not None else set()
    return (context.GARMENT if found.bones and set(found.bones) <= base_bones else None), ""


def socket_problem(base, path, where=()):
    """Why a file of another folder is refused: it hangs from a socket; `where` names the blueprints that attach it."""
    return "%s is not part of %s's body: in game it hangs from a socket%s" % (
        naming.strip_suffix(Path(path).stem), naming.strip_suffix(Path(base).stem),
        " (Blueprint Meshes places it, %s)" % ", ".join(where) if where else "")


def check(base, joined, export_root=None, warnings=None):
    """([(path, join)] with every join decided, [problems]). `joined` is `plan`'s list; files are read through
    UEFormat's own parser where the rule needs their bones or materials. What does not refuse the list but belongs in
    the report is appended to `warnings`."""
    warnings = [] if warnings is None else warnings
    problems, decided = [], []
    base = Path(base) if base is not None else None
    if base is None:
        return [], ["no model chosen"]
    every = [base] + [Path(p) for p, _j in joined]
    missing = [str(p) for p in every if not p.is_file()]
    if missing:
        return [], ["not found: %s" % ", ".join(missing)]
    if len({p.resolve() for p in every}) != len(every):
        problems.append("the same file is chosen twice")

    read = {}

    def part_of(path):
        if path not in read:
            read[path] = model_parts.read(path)
        return read[path]

    own = [p for p, j in joined if j == context.MODEL_PART]
    if own:
        problem = model_parts.check_many(base, own)
        if problem:
            problems.append(problem)
    monster = monster_folder(base) is not None
    worn = {}
    if monster:
        found, why = part_of(base)
        if found is None:
            problems.append(why)
        else:
            worn[base] = worn_materials(base, found)
    for path, join in joined:
        path = Path(path)
        if join == context.OWN_PART and monster:
            found, why = part_of(path)
            if found is None:
                problems.append(why)
                continue
            materials, by_asset = worn_materials(path, found)
            for other, (earlier, earlier_by_asset) in worn.items():
                if by_asset == earlier_by_asset:
                    twice = sorted(materials[k] for k in materials.keys() & earlier.keys())
                else:
                    # One side has no JSON: compare names only.
                    names = {v.lower(): v for v in materials.values()}
                    twice = sorted(names[k] for k in names.keys() & {v.lower() for v in earlier.values()})
                if twice:
                    warnings.append("%s and %s both wear %s: fine when the game draws both meshes, doubled when one "
                                    "is the other's alternative" % (other.name, path.name, ", ".join(twice)))
            worn[path] = (materials, by_asset)
        if join is None:
            join, why = join_by_bones(base, path, part_of)
            if why:
                problems.append(why)
                continue
            if join is None:
                problems.append(socket_problem(base, path, attached_by(export_root, base, path)))
                continue
        decided.append((path, join))
    return decided, problems
