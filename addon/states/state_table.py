"""Characters whose states the naming rules cannot find, from a shipped table.

Chun changes `Hair_D` to `Hair_Change_D` and then `Hair_03_D` with no JSON for either;
Kanteleila goes wet (`_Switch02_D`) and has a damage of her own for each state; Qingxiao's
states are JSONs in a `Seq` folder; Aimisi's looks swap single parts (`materials`: `Up01` -> `Up02`, her Heart
`Fx01` -> `Fx03` or `Fx02`) and carry her hair effect (`fx_states`). No naming rule finds these, so `data/states.json`
writes them down, one entry per model, every state against the import. An entry governs its
character: State Switch's own detection is not run for it.

The state index lives on the armature (`ww_state`); texture-only states rename nothing, so
there is nothing else to read it back from.
"""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import paths
from ..shading import textures

TABLE = Path(__file__).resolve().parents[1] / "data" / "states.json"
TABLE_FORMAT = 1
STATE_PROPERTY = "ww_state"
# `R2T1KamolaMd10011` from `R2T1KamolaMd10011_Body` -- a part's model is the plain one's.
MODEL_STEM = re.compile(r"^(?P<model>R2T1[A-Za-z]+Md\d+)")
TEXTURE_PREFIX = "T_"

_cache = {}


def load(path=TABLE):
    """{model: entry} from the table, re-read when the file changes. {} when it is missing."""
    path = Path(path)
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    cached = _cache.get(str(path))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        with open(str(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    models = data.get("models") if data.get("format") == TABLE_FORMAT else None
    models = {key: entry for key, entry in (models or {}).items()
              if isinstance(entry, dict) and entry.get("states")}
    _cache[str(path)] = (stamp, models)
    return models


def model_key(model_path):
    match = MODEL_STEM.match(Path(model_path).stem) if model_path else None
    return match.group("model") if match else None


def entry_for(armature):
    """This character's table entry, or None."""
    from . import state_switch
    return load().get(model_key(state_switch.model_path_of(armature)))


def index_of(armature, entry):
    return int(armature.get(STATE_PROPERTY, 0)) % len(entry["states"])


def label(entry, index):
    state = entry["states"][index]
    return "%s (%d of %d)" % (state.get("name", index + 1), index + 1, len(entry["states"]))


# ------------------------------------------------------------------------ texture stems

def _short(stem, key):
    prefix = TEXTURE_PREFIX + key
    return stem[len(prefix):] if stem.startswith(prefix) else None


def import_stem(short, state):
    """The import stem behind a node's current texture in `state`: its damage undone (the
    state's map, else the damage markers `damage` knows), then the state's own texture undone."""
    from ..shading import damage
    damaged = {v: k for k, v in (state.get("damage") or {}).items()}
    if short in damaged:
        return damaged[short]
    ordinary = damage.undamaged_name(short)
    if ordinary is not None:
        short = ordinary
    undone = {v: k for k, v in (state.get("textures") or {}).items()}
    return undone.get(short, short)


def find(folders, key, short):
    from ..shading import damage
    return damage.find_file(folders, TEXTURE_PREFIX + key + short)


def folders_for(image, model_dir):
    """The image's own folder first, then the model's."""
    here = paths.to_path(bpy.path.abspath(image.filepath)) if image.filepath else None
    found = [here.parent] if here is not None and here.parent != model_dir else []
    found.append(model_dir)
    return found


# ---------------------------------------------------------------------------- the switch

def json_moves(armature, model_dir, entry, current, target):
    """The moves for a JSON state: ({new source: SimpleNamespace(material=, source=old source)},
    {new source: (folder, origin)})."""
    from . import state_switch
    was, now = entry["states"][current], entry["states"][target]
    prefix = "MI_" + (model_key(state_switch.model_path_of(armature)) or "")
    moves, folders = {}, {}
    for material, source in state_switch.materials_on(armature):
        origin = source
        suffix = was.get("json")
        if suffix and source.endswith(suffix):
            origin = source[:-len(suffix)]
        # A state that swaps single parts (`materials`, names after `MI_<model>`): back to the import's part first.
        undone = {prefix + v: prefix + k for k, v in (was.get("materials") or {}).items()}
        origin = undone.get(origin, origin)
        wanted = prefix + now["materials"][origin[len(prefix):]] if origin.startswith(prefix) and             origin[len(prefix):] in (now.get("materials") or {}) else origin
        if now.get("json"):
            folder = model_dir / now.get("folder", "")
            candidate = origin + now["json"]
            if (folder / (candidate + ".json")).is_file():
                wanted = candidate
                folders[candidate] = (folder, origin)
        if wanted != source:
            moves[wanted] = SimpleNamespace(material=material, source=source)
    return moves, folders


def texture_moves(armature, model_dir, key, was, now, report):
    """Every image node to the target state's texture for its import stem."""
    from ..shading import damage
    moved = []
    for material in damage.character_materials(armature):
        for node in damage.texture_nodes(material):
            image = node.image
            if image is None or not image.filepath:
                continue
            stem = Path(bpy.path.abspath(image.filepath)).stem
            short = _short(stem, key)
            if short is None:
                continue
            origin = import_stem(short, was)
            wanted = (now.get("textures") or {}).get(origin, origin)
            if wanted == short:
                continue
            path = find(folders_for(image, model_dir), key, wanted)
            if path is None:
                report.warn("texture", "%s/%s: %s%s%s is not in the export; the node keeps %s"
                                       % (material.name, node.name, TEXTURE_PREFIX, key,
                                          wanted, image.name))
                continue
            new = textures.load_image(path, report)
            if new is None:
                continue
            textures.apply_settings(new, path, report)
            node.image = new
            moved.append((material.name, node.name, image.name, new.name))
    return moved


def switch(armature, report):
    """One press: the next state in the row, after the last the first."""
    from ..shading import fx
    from . import state_switch
    entry = entry_for(armature)
    model = state_switch.model_path_of(armature)
    key = model_key(model)
    states = entry["states"]
    if len(states) < 2:
        return []
    current = index_of(armature, entry)
    target = (current + 1) % len(states)
    was, now = states[current], states[target]
    model_dir = model.parent

    moved = []
    moves, folders = json_moves(armature, model_dir, entry, current, target)
    if moves:
        moved += state_switch.apply_moves(armature, model, moves, report, folders)
    moved += [("%s/%s" % (m, n), new) for m, n, _old, new in
              texture_moves(armature, model_dir, key, was, now, report)]
    # Companion effects a table ties to the looks go to this look's; the others take their next state.
    from ..shading import fx_states
    for material, _source in fx_states.tabled(armature):
        fx.go_to(armature, material, target, report)
    fx.cycle(armature, report, tabled=False)

    armature[STATE_PROPERTY] = target
    report.state_label = label(entry, target)
    report.note("state %s: %d change(s)" % (report.state_label, len(moved)))
    return moved


# ------------------------------------------------------------------------- Toggle Damage

NO_OPINION = object()


def damage_counterpart(armature, entry, model_dir, image):
    """(path, to_damaged), None when the state's map names it but the file is missing, or
    NO_OPINION when the map does not name it (the damage markers decide)."""
    state = entry["states"][index_of(armature, entry)]
    damage_map = state.get("damage") or {}
    if not damage_map or image is None or not image.filepath:
        return NO_OPINION
    from . import state_switch
    key = model_key(state_switch.model_path_of(armature))
    short = _short(Path(bpy.path.abspath(image.filepath)).stem, key)
    if short is None:
        return NO_OPINION
    folders = folders_for(image, model_dir)
    damaged = {v: k for k, v in damage_map.items()}
    if short in damaged:
        origin = damaged[short]
        ordinary = (state.get("textures") or {}).get(origin, origin)
        path = find(folders, key, ordinary)
        return (path, False) if path else None
    undone = {v: k for k, v in (state.get("textures") or {}).items()}
    origin = undone.get(short, short)
    if origin not in damage_map:
        return NO_OPINION
    path = find(folders, key, damage_map[origin])
    return (path, True) if path else None


# ---------------------------------------------------------------------------- the check

def missing_files(export_root):
    """Every stem the table names that is not in its model folder: [(model, stem)]."""
    role = Path(export_root) / "Client" / "Content" / "Aki" / "Character" / "Role"
    found = []
    for key, entry in load().items():
        folder = next(iter(role.glob("*/*/%s/Model" % key)), None)
        if folder is None:
            found.append((key, "(no model folder)"))
            continue
        for state in entry["states"]:
            for section in ("textures", "damage"):
                for origin, stem in (state.get(section) or {}).items():
                    for short in (origin, stem):
                        if find([folder], key, short) is None:
                            found.append((key, TEXTURE_PREFIX + key + short))
            for origin, short in (state.get("materials") or {}).items():
                for name in (origin, short):
                    if not (folder / ("MI_%s%s.json" % (key, name))).is_file():
                        found.append((key, "MI_%s%s.json" % (key, name)))
            if state.get("json"):
                seq = folder / state.get("folder", "")
                if not any(seq.glob("MI_%s*%s.json" % (key, state["json"]))):
                    found.append((key, "%s\\MI_*%s.json" % (state.get("folder", ""),
                                                            state["json"])))
    return sorted(set(found))
