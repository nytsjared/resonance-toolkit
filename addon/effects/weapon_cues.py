"""A weapon's clip states: the effects its own clips place, as entries of the State list's Buffs.

A weapon has no blueprint and no cues file. The game shows its effects through the weapon's own state clips (drawn,
sheathed, the showcase loops, level-up): each clip's effect notifies hang effect groups on the weapon's bones, and
some clips also play a material controller. This builds, from the clip folder files below the weapon's folder
(`Character/Weapon/<Type>/<Weapon>`), a table in the cues file's shape that the Buffs list and its placement read
unchanged (`state_list.cues_of`, `placer.place_cues_later`):

* `cues` -- one per distinct effect notify (its group, socket and transform), placed on the weapon's own armature
  (component `Mesh`) with the notify's transform (`local`); one per material controller a clip plays, marked
  `contents.places = "material"` (its state material is the controller's own, built at import: `controllers.py`).
* `states` -- one per clip that places at least one effect, the clips that place the same effects folded into one
  entry, named after its first loop clip by name, else its first clip (`AC_UI_Sword_Open_Loop` -> `UI Sword Open
  Loop`, `..._Loop2` -> `... Loop 2`), with the number of clips folded into it.

Only the clips of this model's skeleton count: a sword and its scabbard share the folder, each with its own clips.
Picking a state also poses the weapon with its clip (`pose_on`): the effects hang on the root bone and are made for the
shape the clip gives the weapon. The effects themselves are placed static, as a buff's are: the clip's timing
(one-shot bursts, the level-up flash) is not played.
"""

import functools
import re
from pathlib import Path

from ..core import kinds
from . import effect_sources, ue_space

HOME_SUFFIX = "_Clips"          # the collection the clip states' effects go in: `<weapon>_Clips`
FIRST_CUE = 1
WORDS = re.compile(r"^(?:AC_)?(?P<name>.+?)(?P<number>\d*)$")


def clip_label(package):
    """`UI Sword Open Loop 2` from `.../AC_UI_Sword_Open_Loop2`: the clip's own words, its number kept (the game's
    `_Loop` and `_Loop2` place different effects)."""
    match = WORDS.match(effect_sources.leaf(package))
    if match is None:
        return effect_sources.leaf(package).replace("_", " ").strip()
    return ("%s %s" % (match.group("name").replace("_", " ").strip(), match.group("number"))).strip()


def named_by(clips):
    """The clip a folded entry is named after: its first loop clip by name (`Open_Loop` before `Chouka`), else its first
    clip."""
    return next((c for c in clips if "loop" in effect_sources.leaf(c).lower()), clips[0])


def weapon_folder(model):
    """The weapon's folder (`.../Character/Weapon/Sword/R5Sword507`), or None."""
    path = Path(str(model))
    lowered = [p.lower() for p in path.parts]
    if "weapon" not in lowered:
        return None
    at = len(lowered) - 1 - lowered[::-1].index("weapon")
    return Path(*path.parts[:at + 3]) if len(path.parts) > at + 3 else None


def own_skeleton(model, skeleton):
    """The clip's skeleton is this model's (`<model>_Skeleton` beside it, or the model folder's)."""
    if not skeleton:
        return False
    leaf = effect_sources.leaf(effect_sources.norm(skeleton) or "").lower()
    stem = Path(str(model)).stem.lower()
    folder = Path(str(model)).parent.parent.name.lower()
    return leaf in (stem + "_skeleton", folder + "_skeleton")


def table(root, model):
    """{"cues": [...], "states": [...]} for the weapon at `model` (module docstring), or None for another kind or a
    weapon whose clips place nothing. Cached by the clip files' times."""
    if not root or not model or kinds.kind_of(model) != kinds.WEAPON:
        return None
    under = weapon_folder(model)
    if under is None or not under.is_dir():
        return None
    from ..animation import notifies
    return _table(str(root), str(model), str(under), notifies.stamp(Path(root), under))


@functools.lru_cache(maxsize=8)
def _table(root, model, under, _stamp):
    from ..animation import notifies
    cues, by_key, clips = [], {}, []

    def cue_id(key, cue):
        if key not in by_key:
            by_key[key] = FIRST_CUE + len(cues)
            cues.append(dict(cue, id=by_key[key]))
        return by_key[key]

    for package, animation in sorted(notifies.all_animations(Path(root), Path(under)), key=lambda a: a[0].lower()):
        if not own_skeleton(model, animation.get("skeleton")):
            continue
        effects, controllers = [], []
        for notify in animation.get("notifies") or []:
            if not isinstance(notify, dict) or notify.get("enabled") is False:
                continue
            if notify.get("kind") == notifies.EFFECT:
                effect = notify.get("effect") or {}
                group = effect_sources.norm(effect.get("group") or "")
                if not group:
                    continue
                key = (group, str(effect.get("socket")), repr(effect.get("location")), repr(effect.get("rotation")),
                       repr(effect.get("scale")))
                effects.append(cue_id(key, {
                    "group": group, "component": effect_sources.BODY_COMPONENTS[0], "bone": effect.get("socket"),
                    "local": ue_space.ue_local(effect.get("location"), effect.get("rotation"), effect.get("scale"))}))
            elif notify.get("kind") == notifies.MATERIAL_CONTROLLER and notify.get("materialController"):
                group = effect_sources.norm(notify["materialController"])
                controllers.append(cue_id(("material", group), {
                    "group": group, "component": effect_sources.BODY_COMPONENTS[0], "bone": None,
                    "contents": {"places": "material"}}))
        if effects:
            own = [u for u in animation.get("ueanim") or [] if isinstance(u, str)] if isinstance(
                animation.get("ueanim"), list) else []
            clips.append((package, tuple(sorted(set(effects))), tuple(dict.fromkeys(controllers)),
                          own[0] if own else None))
    if not clips:
        return None
    folded = {}
    poses = {}
    for package, effects, controllers, pose in clips:
        entry = folded.setdefault(effects, {"clips": [], "controllers": []})
        entry["clips"].append(package)
        poses[package] = pose
        entry["controllers"] += [c for c in controllers if c not in entry["controllers"]]
    states = []
    for entry in folded.values():
        entry["label"] = clip_label(named_by(entry["clips"]))
    for number, (effects, entry) in enumerate(sorted(folded.items(), key=lambda f: f[1]["label"]), 1):
        more = len(entry["clips"]) - 1
        states.append({"buff": number, "name": entry["label"] + (
            " (+%d clip%s)" % (more, "s" if more > 1 else "") if more else ""),
            "cues": list(effects) + entry["controllers"],
            "places": ["effect"] + (["material"] if entry["controllers"] else []),
            "clips": [effect_sources.leaf(c) for c in entry["clips"]],
            "pose": poses.get(named_by(entry["clips"]))})
    return {"cues": cues, "states": states}


POSE_BEFORE = "ww_clip_pose_before"      # on the armature: the action it had before a clip state posed it ("" none)
POSE_OF = "ww_clip_pose"                 # on an action a clip state imported: the clip file it came from


def pose_on(armature, pose, lines):
    """The weapon posed with the clip its state names: the effects are made for the shape the clip gives it (the
    open loop folds the blade away and closes the fins; its effect blade stands in). The clip plays as the armature's
    action; the action it had before comes back with `pose_off`."""
    from ..states import controller_states
    root = controller_states.export_root(armature)[0]
    path = Path(root) / (pose + ".ueanim" if not pose.endswith(".ueanim") else pose) if root and pose else None
    if path is None or not path.is_file():
        lines.append("the clip %s is not in the export, so the weapon keeps its pose" % effect_sources.leaf(pose or ""))
        return
    import bpy
    data = armature.animation_data
    if POSE_BEFORE not in armature:
        armature[POSE_BEFORE] = data.action.name if data is not None and data.action is not None else ""
    action = next((a for a in bpy.data.actions if a.get(POSE_OF) == str(path)), None)
    if action is None:
        from ..animation import anim_import
        action = anim_import.import_one(armature, path)
        if action is None:
            lines.append("the clip %s could not be read, so the weapon keeps its pose" % path.stem)
            return
        action[POSE_OF] = str(path)
    else:
        armature.animation_data_create().action = action


def pose_off(armature):
    """The action the armature had before a clip state posed it, or its rest pose."""
    if POSE_BEFORE not in armature:
        return
    import bpy
    before = bpy.data.actions.get(armature[POSE_BEFORE]) if armature[POSE_BEFORE] else None
    del armature[POSE_BEFORE]
    data = armature.animation_data
    if data is not None:
        data.action = before
    if before is None:
        for bone in armature.pose.bones:
            bone.matrix_basis.identity()


def for_armature(armature):
    """The clip-state table of an imported weapon (`table`), or None."""
    from ..states import controller_states
    root, model = controller_states.export_root(armature) if armature is not None else (None, None)
    return table(root, model) if root and model else None


def home_name(armature):
    """`<weapon>_Clips`: the collection the clip states' effects go in."""
    from ..states import state_switch
    model = state_switch.model_path_of(armature)
    name = kinds.character_name(model) if model else None
    return "%s%s" % (name or armature.name, HOME_SUFFIX)
