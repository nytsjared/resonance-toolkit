"""Recipes: one action that adds several blocks with their timing, which the user then owns.

* **As in game (clip)**: Import Effects. Every system the clip's notifies start is an effect block (one per notify
  collection, `effect_blocks.from_clip`), each material controller the clip plays on the character is a state block
  timed on its notify's window (`state_blocks.from_clip`). What has no block kind yet stays as the clip's keys: the
  visibility notifies of blueprint parts, the weapon's hides and socket changes, prop clips and their controllers.
  Remove Clip Effects removes the whole recipe.
* **As in game (state)**: a buff's cues as blocks from a chosen frame: its material controllers as state blocks
  (held for the chosen time, or to the end of the scene), its effect cues as effect blocks on the cue's bone.
* **Starter look**: the character as a plain import shows it: no look, buff, mode or variant, the blueprint parts at
  their own visibility, the weapon drawn on its socket. Blocks are left as they are.
* **User presets**: the character's blocks (and, when asked, the scene's colours and light) saved as a file, applied
  again later to the same character or to one with the same game data. A preset holds scene entries as well as
  character blocks, so a light set or a time of day can be a preset of its own.

Each recipe is recorded on the armature (`ww_recipes`) with the blocks it made, so it can be removed as a whole; the
blocks still stand alone and can be removed one by one. Running a recipe again either replaces its earlier blocks or
adds a second set, the user's choice.
"""

import json
from pathlib import Path

import bpy

REGISTRY = "ww_recipes"
CLIP, STATE, STARTER, PRESET = "clip", "state", "starter", "preset"
KIND_LABELS = {CLIP: "As in game (clip)", STATE: "As in game (state)", STARTER: "Starter look", PRESET: "Preset"}
PRESET_FORMAT, PRESET_VERSION = "ww.preset", 1
PRESET_FOLDER = "presets"
PRESET_SUFFIX = ".json"


# ---------------------------------------------------------------------- the registry

def registry(armature):
    try:
        return json.loads(armature.get(REGISTRY, "{}")) if armature is not None else {}
    except ValueError:
        return {}


def save(armature, found):
    armature[REGISTRY] = json.dumps(found)


def unique(found, base):
    name, n = base, 1
    while name in found:
        n += 1
        name = "%s.%d" % (base, n)
    return name


def record(armature, recipe_id, kind, label, effects, states, **extra):
    """Write the recipe's row: what made it and the blocks it made."""
    found = registry(armature)
    found[recipe_id] = dict(extra, kind=kind, label=label, effects=list(effects), states=list(states))
    save(armature, found)
    tag_blocks(armature, recipe_id, effects, states)
    return recipe_id


def tag_blocks(armature, recipe_id, effects, states):
    """Each block made by a recipe names it (`recipe` in its registry row)."""
    from . import effect_blocks, state_blocks
    for module, names in ((effect_blocks, effects), (state_blocks, states)):
        rows = module.registry(armature)
        for name in names:
            if name in rows:
                rows[name]["recipe"] = recipe_id
        module.save(armature, rows)


def blocks_of(armature, recipe_id):
    """(effect block ids, state block ids) of the recipe that still exist."""
    from . import effect_blocks, state_blocks
    row = registry(armature).get(recipe_id) or {}
    effects = effect_blocks.registry(armature)
    states = state_blocks.registry(armature)
    return ([b for b in row.get("effects") or [] if b in effects], [b for b in row.get("states") or [] if b in states])


def remove(armature, recipe_id, report):
    """The recipe and every block it made. A clip recipe is Remove Clip Effects (its keys go too)."""
    from . import effect_blocks, notifies, state_blocks
    found = registry(armature)
    row = found.get(recipe_id)
    if row is None:
        return 0
    count = 0
    if row.get("kind") == CLIP:
        count = notifies.remove(bpy.context.scene, armature, row["clip"])
    else:
        effects, states = blocks_of(armature, recipe_id)
        for block_id in effects:
            count += bool(effect_blocks.remove(armature, block_id, report))
        for block_id in states:
            count += bool(state_blocks.remove(armature, block_id, report))
    found = registry(armature)
    found.pop(recipe_id, None)
    save(armature, found)
    report.append("%s removed (%d)" % (row.get("label") or recipe_id, count))
    return count


def forget_clip(armature, anim):
    """Remove Clip Effects took the clip's blocks away: its recipe row goes too."""
    found = registry(armature)
    if found.pop(CLIP + ":" + anim, None) is not None:
        save(armature, found)


# ---------------------------------------------------------------------- as in game (clip)

def clip_recorded(armature, anim):
    """Record the clip recipe after Import Effects: the clip's effect and state blocks."""
    from . import effect_blocks, state_blocks
    effects = [b for b, e in effect_blocks.registry(armature).items() if e.get("clip") == anim]
    states = [b for b, e in state_blocks.registry(armature).items() if e.get("clip") == anim]
    return record(armature, CLIP + ":" + anim, CLIP, "%s (as in game)" % anim, effects, states, clip=anim)


# ---------------------------------------------------------------------- as in game (state)

def buff_items(armature):
    """[(buff id, label, description)] of the character's buffs that play a material controller or an effect."""
    from ..states import state_list
    return [(str(entry["buff"]), entry["label"], entry["description"]) for entry in state_list.buffs(armature)]


def state(armature, buff, start, hold_seconds, report, replace=True):
    """The buff's cues as blocks from frame `start`: its controllers as state blocks held `hold_seconds` (their
    Start, the Loop repeated until then, their End), its effect cues as effect blocks on the cue's bone. Returns the
    recipe id or None."""
    from . import effect_blocks, state_blocks
    from ..effects import effect_sources
    from ..states import state_list
    entry = next((e for e in state_list.buffs(armature) if str(e["buff"]) == str(buff)), None)
    if entry is None:
        report.append("buff %s: not in the character's cues file" % buff)
        return None
    recipe_id = "%s:%s" % (STATE, entry["label"])
    found = registry(armature)
    if replace and recipe_id in found:
        remove(armature, recipe_id, report)
    elif recipe_id in found:
        recipe_id = unique(found, recipe_id)
    rate = state_blocks.scene_rate(bpy.context.scene)
    until = start + max(0.0, float(hold_seconds)) * rate
    data = state_list.cues_of(armature) or {}
    by_id = {str(c.get("id")): c for c in data.get("cues") or []}
    root, _under = effect_blocks.export_of(armature)
    rows = {(c["group"], c.get("bone")): cue_id for cue_id, c, _b in effect_blocks.cue_rows(armature, root)} \
        if root is not None else {}
    effects, states = [], []
    label = entry["label"].split(",")[0].strip() or str(buff)
    for cue_id in entry["cues"]:
        cue = by_id.get(str(cue_id))
        group = effect_sources.norm((cue or {}).get("group") or "")
        if not group:
            continue
        if (cue.get("contents") or {}).get("places") == "material":
            states += state_blocks.from_clip(armature, group, start, until, label, report, extra={"recipe": recipe_id})
            continue
        row_id = rows.get((group, cue.get("bone")))
        if row_id is None:
            report.append("%s: draws no effect of its own" % effect_sources.leaf(group))
            continue
        for index, _system in enumerate(effect_sources.resolve_group(root, group) or []):
            made = effect_blocks.add(armature, "%s|%s|0|%d" % (effect_blocks.CUE, row_id, index), start, None, report)
            if made:
                effects.append(made)
    if not (effects or states):
        report.append("%s: nothing to place as blocks" % entry["label"])
        return None
    return record(armature, recipe_id, STATE, "%s (as in game)" % entry["label"], effects, states,
                  buff=str(buff), start=start, hold=float(hold_seconds))


# ---------------------------------------------------------------------- the starter look

def starter(armature, report):
    """The character as a plain import shows it (module docstring). Returns the report lines' count."""
    from ..rig import weapons
    from ..states import state_list
    lines = state_list.apply(armature, state_list.DEFAULT)
    report.extend(lines)
    report.append("no look, buff, mode or variant shown; blueprint parts at their own visibility")
    data, entry = weapons.entry_of(armature)
    pieces = (entry or {}).get("pieces") or []
    relative = weapons.table_transform((entry or {}).get("transform")) if entry else None
    for root in weapons.attached(armature):
        if root.get(weapons.WEAPON) == weapons.HULU:
            continue
        if root.get(weapons.CLIP):
            report.append("%s keeps the clip's weapon keys" % weapons.label(root))
            continue
        index = int(root.get(weapons.PIECE, 0))
        socket = pieces[index].get("battle_socket") if index < len(pieces) else None
        if socket and relative is not None and weapons.attach_root(root, armature, socket, relative,
                                                                   root[weapons.WEAPON], index):
            report.append("%s drawn on %s" % (weapons.label(root), socket))
    report.append("no effect is on by default in the game data, so none is added")
    found = registry(armature)
    found[STARTER] = {"kind": STARTER, "label": KIND_LABELS[STARTER], "effects": [], "states": []}
    save(armature, found)
    return len(report)


# ---------------------------------------------------------------------- user presets

def preset_folder(create=True):
    """`presets` in the model library's folder (the add-on's own data folder when no library is set up)."""
    from ..library import asset_library
    base = asset_library.folder(create=create)
    if base is None:
        return None
    path = Path(base) / PRESET_FOLDER
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def clean_name(name):
    return "".join(c if c.isalnum() or c in " -_()." else "_" for c in name).strip() or "Preset"


def preset_files():
    folder = preset_folder(create=False)
    if folder is None or not folder.is_dir():
        return []
    return sorted(folder.glob("*" + PRESET_SUFFIX), key=lambda p: p.stem.lower())


def scene_entries(scene, armature=None):
    """The scene's colours and light as preset entries."""
    from ..shading import own_light, scene_colors
    colours = {c: list(scene_colors.scene_color(scene, c)) for c in scene_colors.COLORS}
    entries = [{"kind": "scene", "what": "colors", "values": colours}]
    light = own_light.shared(scene)
    if light is not None:
        entries.append({"kind": "scene", "what": "light", "rotation": list(light.rotation_euler)})
    return entries


def block_entries(armature):
    """The character's blocks as preset entries: effect blocks by their catalog key (a clip's by its clip), state
    blocks by controller and window, relative to the first block's start."""
    from . import block_handle, effect_blocks, state_blocks
    entries, clips = [], set()
    for block_id, row in sorted(effect_blocks.registry(armature).items()):
        if row.get("clip"):
            clips.add(row["clip"])
            continue
        if not row.get("key"):
            continue
        handle = bpy.data.objects.get(row.get("handle") or "")
        strip = block_handle.handle_strip(handle) if handle is not None else None
        speed = 1.0 / strip.scale if strip is not None and strip.scale > 0 else 1.0
        entries.append({"kind": "effect", "key": row["key"], "start": float(row.get("start") or 0.0),
                        "socket": row.get("socket"), "visible": bool(row.get("visible", True)),
                        "look": row.get("look"), "speed": speed, "name": block_id})
    for clip in sorted(clips):
        entries.append({"kind": "clip", "clip": clip})
    for block_id, row in sorted(state_blocks.registry(armature).items()):
        if row.get("clip"):
            continue
        entries.append({"kind": "state", "controller": row["controller"], "start": float(row["start"]),
                        "until": float(row.get("until") or row.get("end") or row["start"]),
                        "end_phase": bool(row.get("end_phase", True)), "name": block_id})
    return entries


def save_preset(armature, name, with_blocks=True, with_scene=False, folder=None):
    """Write a preset file. Returns its path, or None when it would hold nothing."""
    from ..library import block_catalog
    entries = (block_entries(armature) if with_blocks and armature is not None else []) + \
        (scene_entries(bpy.context.scene) if with_scene else [])
    if not entries:
        return None
    data = {"format": PRESET_FORMAT, "version": PRESET_VERSION, "name": name,
            "owner": block_catalog.owner_of(armature) if armature is not None and with_blocks else None,
            "entries": entries}
    folder = Path(folder) if folder is not None else preset_folder()
    path = folder / (clean_name(name) + PRESET_SUFFIX)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def load_preset(path):
    from ..core import json_read
    try:
        data = json_read.load(Path(path))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("format") != PRESET_FORMAT or data.get("version") != PRESET_VERSION:
        return None
    return data


def apply_preset(armature, path, start, report, replace=True):
    """The preset's entries on the character (blocks moved so the first starts at frame `start`) and the scene.
    Returns the recipe id or None."""
    from . import block_handle, effect_blocks, notifies, state_blocks
    data = load_preset(path)
    if data is None:
        report.append("%s is not a preset file" % Path(path).name)
        return None
    entries = data.get("entries") or []
    timed = [e for e in entries if e.get("kind") in ("effect", "state")]
    offset = start - min(float(e["start"]) for e in timed) if timed else 0.0
    recipe_id = "%s:%s" % (PRESET, data.get("name") or Path(path).stem)
    found = registry(armature) if armature is not None else {}
    if replace and recipe_id in found:
        remove(armature, recipe_id, report)
    elif recipe_id in found:
        recipe_id = unique(found, recipe_id)
    effects, states = [], []
    for entry in entries:
        kind = entry.get("kind")
        if kind == "scene":
            report.append(apply_scene(entry))
            continue
        if armature is None:
            continue
        if kind == "effect":
            made = effect_blocks.add(armature, entry["key"], float(entry["start"]) + offset, entry.get("socket"),
                                     report)
            if made is None:
                continue
            if abs(float(entry.get("speed") or 1.0) - 1.0) > 1e-6:
                effect_blocks.retime(armature, made, 0.0, float(entry["speed"]), report)
            if entry.get("look"):
                effect_blocks.set_look(armature, made, entry["look"], report)
            if not entry.get("visible", True):
                effect_blocks.set_visible(armature, made, False)
            effects.append(made)
        elif kind == "state":
            base = float(entry["start"]) + offset
            made = state_blocks.add(armature, entry["controller"], base, 0.0, report,
                                    block_id=unique(state_blocks.registry(armature), entry.get("name")
                                                    or entry["controller"].rsplit("/", 1)[-1]),
                                    until=float(entry["until"]) + offset, end_phase=entry.get("end_phase", True),
                                    extra={"until": float(entry["until"]) + offset,
                                           "end_phase": entry.get("end_phase", True)})
            if made:
                states.append(made)
        elif kind == "clip":
            from . import anim_import
            action = notifies.baked_action(armature)
            stem = Path(action.get(anim_import.ANIM_PATH, "")).stem if action is not None else None
            if stem != entry["clip"]:
                report.append("%s: import that clip first, then Import Effects places its effects" % entry["clip"])
    block_handle.forget()
    if armature is None:
        return None
    return record(armature, recipe_id, PRESET, data.get("name") or Path(path).stem, effects, states,
                  file=str(path))


def apply_scene(entry):
    """One scene entry of a preset: the scene's colours, the light's rotation."""
    from ..shading import own_light, scene_colors
    scene = bpy.context.scene
    if entry.get("what") == "colors":
        for colour, value in (entry.get("values") or {}).items():
            if colour in scene_colors.COLORS:
                scene_colors.set_scene_color(scene, colour, tuple(value))
        return "scene colours set"
    if entry.get("what") == "light":
        light = own_light.shared(scene)
        if light is None:
            return "the scene has no light to turn"
        light.rotation_euler = entry.get("rotation") or light.rotation_euler
        return "scene light turned"
    return "scene entry %s: not known to this version" % entry.get("what")
