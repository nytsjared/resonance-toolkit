"""Which material controllers a character has, and which of its slots each one acts on.

Shared by `controllers.py` (state materials at import), `controller_states.py` (Controller State), the State list
(`state_list.py`) and the clip states (`animation/clip_states.py`).

* **Whose** (`for_model`) -- a controller in `Effect/MaterialController/DA_Character` belongs to a Role character (its
  folder under `Role`, or its model token `R2T1<Token>Md...`, any case) when it sits in a folder of that name, or at
  the root named `DA_Fx_[Group_]<name>_...`; `data/controller_folders.json` adds the folders and tokens spelled
  otherwise (Qianxiao, Rebeeca, the Rover forms), the characters whose controllers sit in another's folder
  (AimisiGD's in Aimisi's, told apart by name), and a character's files outside `DA_Character` (`extra_files`:
  Buling's Stylized outline in `Common/Shouji/Buling`).
* **Where** (`target_slots`) -- the controller's `Filter` on the model's mesh slots: `BodySpecifiedType` other than
  Body (Weapon, Other, ExtraBody, External: a blueprint component, not the character) -> not this model;
  `CustomParts` -> those slots, main or outline (a bare part name, `Wing`, with no slot of that name -> that part's
  kept slots, as `SpecifiedParts`); otherwise `SlotSpecifiedType` keeps the main slots (Body, the default), the
  outline slots (Outline) or both, and `SpecifiedParts` (`EKuroCharMeshPart::Up`) -> those of that part (`MI_Up`, or
  when no slot is exactly that, the ones starting with it, `MI_UpStar`, or the part singular / plural, `Wings` ->
  `MI_Wing`); neither -> every kept slot;
  `CustomExcludeParts` take slots or parts out. `OtherCases` / `WeaponCases` name blueprint components (not built
  here).
* **Monsters** (`for_model` on a model under `Character/Monster`) -- the controllers in
  `Effect/MaterialController/DA_Lord/<model folder>` (the folder named as the model's folder, any case; the rule
  `shading/hologram_controller.py` already used for hologram DAs), plus the folders and root files
  `data/controller_folders.json` maps under `lord_folders` / `lord_files` (the DA folders not named as a model).
  The same `Filter` rules then apply. `unbuilt_kinds` lists the kinds a controller turns on that the addon does not
  build for that model: the E rim (`bUseRim`) is built on a monster (`MONSTER_BUILT`) and on a Role character or a
  weapon (`ROLE_BUILT`).
* **Weapons** (`for_model` on a model under `Character/Weapon`, not `Weapon/Prop`) -- the controllers the weapon's
  own clips play (the `materialController` of every notify in the clip folder files below the weapon's folder,
  `Weapon/Sword/R5Sword505`, whatever folder the controller sits in: Daniya's `DA_Fx_Daniya_WeaponLight` is in
  `DA_Character`), plus the controllers in `Effect/MaterialController/Weapon` whose folder is named as the weapon's
  folder (`Knife/R5Knife501`), and the folders `data/controller_folders.json` maps under `weapon_folders` (spelled
  otherwise, `Sowrd/R5Sowrd502`, or one folder for a family: `Gun/R5Gun004` holds the drawn controller of all five
  `*004` weapons). A filter's `BodySpecifiedType` Weapon is the weapon itself (`target_slots` with `model`).
"""

import functools
import json
import re
from pathlib import Path

from ..core import json_read

DA_CHARACTER = "Client/Content/Aki/Effect/MaterialController/DA_Character"
DA_LORD = "Client/Content/Aki/Effect/MaterialController/DA_Lord"
MATERIAL_CONTROLLER = "Client/Content/Aki/Effect/MaterialController"
WEAPON_CONTROLLERS = MATERIAL_CONTROLLER + "/Weapon"
TABLE = Path(__file__).resolve().parents[1] / "data" / "controller_folders.json"
CONTAINER, GROUP_TYPE = "KuroMaterialContainerDataCache", "PD_CharacterControllerDataGroup_C"
TOKEN = re.compile(r"^R2T1([A-Za-z]+)Md\d+")
ROOT_TOKEN = re.compile(r"^DA_Fx_(?:Group_)?([A-Za-z0-9]+)")
MAIN, OUTLINE = "MI_", "OL_"
BODY = "EKuroCharBodySpecifiedType::Body"
WEAPON_BODY = "EKuroCharBodySpecifiedType::Weapon"     # the weapon itself, on a weapon model
SLOT_BODY, SLOT_OUTLINE, SLOT_BOTH = ("EKuroCharSlotSpecifiedType::Body", "EKuroCharSlotSpecifiedType::Outline",
                                      "EKuroCharSlotSpecifiedType::BodyAndOutline")
PART_PREFIX = "EKuroCharMeshPart::"
# See-through side slots (`HET_Face`, `HETA_Bangs`): no parts of their own, their mask sits on the main part.
HET_PREFIXES = ("HET_", "HETA_")
# A skin's table of the controllers it plays instead of the base model's (Changli 20011: `DA_Fx_Empty` ->
# `DA_Fx_HideEyeHET`), read by the game's `GetReplaceEffect`; beside the skin's `Model` folder.
REPLACE_TABLE = "DT_ReplaceEffect.json"
NEW_EFFECT = "NewEffect"
# The controller kinds the addon does not build (the coverage scans, Controller State, the State list and the clip
# states report them by name).
UNBUILT_KINDS = {"bUseRim": "E rim", "bUseDither": "E dither", "bUseColor": "E colour", "bUseOutline": "outline effect",
                 "bUseBodyOpacity": "body opacity", "bUseMotionOffset": "motion offset"}
# Built as a Buff State (shading/monster/e_rim.py): on monster toon / PBR parts, and on Role characters' (and weapons')
# body, eye and outline parts.
MONSTER_BUILT = {"bUseRim": "E rim (Loop, Buff State)"}
ROLE_BUILT = {"bUseRim": "E rim (Loop, Buff State)"}


def unbuilt_kinds(properties, model_path):
    """[(flag, label)] of the controller's kinds the addon does not build for this model."""
    from ..core import kinds
    kind = kinds.kind_of(model_path)
    return [(flag, label) for flag, label in UNBUILT_KINDS.items()
            if properties.get(flag) and not (flag in MONSTER_BUILT and kind == kinds.MONSTER)
            and not (flag in ROLE_BUILT and kind in (kinds.ROLE, kinds.WEAPON))]


@functools.lru_cache(maxsize=1)
def table():
    try:
        return json.loads(TABLE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def names_of(model_path):
    """{character folder, model token} of a Role model, lower case."""
    path = Path(str(model_path))
    names = set()
    parts = [p.lower() for p in path.parts]
    if "role" in parts and len(parts) > parts.index("role") + 2:
        names.add(path.parts[parts.index("role") + 2].lower())
    match = TOKEN.match(path.stem)
    if match:
        names.add(match.group(1).lower())
    return names


def model_folder(model_path):
    """`ML1GuLongMd00101` from `.../ML1GuLongMd00101/Model/x.uemodel`: the folder above `Model`, else the model's
    name up to its first underscore."""
    parts = Path(str(model_path)).parts
    lowered = [p.lower() for p in parts]
    if "model" in lowered and lowered.index("model") > 0:
        return parts[lowered.index("model") - 1]
    return Path(str(model_path)).stem.split("_")[0]


def _lord_for_model(root, model):
    """A monster's controllers and groups in `DA_Lord` (module docstring)."""
    base = Path(root) / DA_LORD
    if not base.is_dir():
        return ()
    wanted = model_folder(model).lower()
    data = table()
    mapped = {k.lower() for k, v in (data.get("lord_folders") or {}).items() if wanted in {m.lower() for m in v}}
    files = {k.lower() for k, v in (data.get("lord_files") or {}).items() if wanted in {m.lower() for m in v}}
    found = []
    for path in sorted(base.rglob("*.json")):
        relative = path.relative_to(base).parts
        if len(relative) == 1:
            if path.stem.lower() in files:
                found.append(path)
        elif relative[0].lower() == wanted or relative[0].lower() in mapped:
            found.append(path)
    return tuple(found)


def weapon_folder(model_path):
    """`R5Sword505` from `.../Character/Weapon/Sword/R5Sword505/R5Sword505Md20001/Model/x.uemodel`: the folder two
    below `Weapon`, else None."""
    path = Path(str(model_path))
    lowered = [p.lower() for p in path.parts]
    if "weapon" not in lowered:
        return None
    at = len(lowered) - 1 - lowered[::-1].index("weapon")
    return path.parts[at + 2] if len(path.parts) > at + 3 else None


def _weapon_for_model(root, model):
    """A weapon's controllers (module docstring): its clips' first, then its `Weapon` folders'."""
    from ..effects import effect_sources
    family = weapon_folder(model)
    if not family:
        return ()
    path = Path(str(model))
    lowered = [p.lower() for p in path.parts]
    at = len(lowered) - 1 - lowered[::-1].index("weapon")
    under = Path(*path.parts[:at + 3])
    found = []
    if under.is_dir():
        from ..animation import notifies
        for _package, animation in notifies.all_animations(Path(root), under):
            for notify in animation.get("notifies") or []:
                package = effect_sources.norm(notify.get("materialController")) \
                    if isinstance(notify, dict) and notify.get("materialController") else None
                file = effect_sources.package_file(root, package, ".json") if package else None
                if file is not None and file.is_file() and file not in found:
                    found.append(file)
    base = Path(root) / WEAPON_CONTROLLERS
    if base.is_dir():
        mapped = {k.replace("\\", "/").lower() for k, v in (table().get("weapon_folders") or {}).items()
                  if family.lower() in {m.lower() for m in v}}
        for file in sorted(base.rglob("*.json")):
            folder = file.parent.relative_to(base)
            if (file.parent.name.lower() == family.lower() or folder.as_posix().lower() in mapped) \
                    and file not in found:
                found.append(file)
    return tuple(found)


def _stamp(*paths):
    """The modification times of `paths` (None for one that is missing), so a cache keyed on them misses after the
    user exports the character again."""
    found = []
    for path in paths:
        try:
            found.append(Path(path).stat().st_mtime)
        except OSError:
            found.append(None)
    return tuple(found)


@functools.lru_cache(maxsize=32)
def _for_model(root, model, stamp=None):
    """`for_model`'s search; `stamp` (`_stamp`) is only part of the cache key."""
    from ..core import kinds
    if kinds.kind_of(model) == kinds.MONSTER:
        return _lord_for_model(root, model)
    if kinds.kind_of(model) == kinds.WEAPON:
        return _weapon_for_model(root, model)
    base = Path(root) / DA_CHARACTER
    if not base.is_dir():
        return ()
    names = names_of(model)
    data = table()
    folders = {k.lower(): {c.lower() for c in v} for k, v in (data.get("folders") or {}).items()}
    tokens = {k.lower(): {c.lower() for c in v} for k, v in (data.get("root_tokens") or {}).items()}
    named = {k.lower(): v for k, v in (data.get("named_in") or {}).items()}
    mine = [v for k, v in named.items() if k in names]
    others = [v for k, v in named.items() if k not in names]
    found = []
    for path in sorted(base.rglob("*.json")):
        relative = path.relative_to(base).parts
        stem = path.stem.lower()
        if len(relative) == 1:
            match = ROOT_TOKEN.match(path.stem)
            token = match.group(1).lower() if match else ""
            if token in names or names & tokens.get(token, set()):
                found.append(path)
            continue
        folder = relative[0].lower()
        if any(folder == v["folder"].lower() and v["contains"].lower() in stem for v in mine):
            found.append(path)
        elif (folder in names or names & folders.get(folder, set())) and not any(
                folder == v["folder"].lower() and v["contains"].lower() in stem for v in others):
            found.append(path)
    found += [p for p in replaced_for(root, model) if p not in found]
    found += [p for p in extra_files(root, names, data) if p not in found]
    return tuple(found)


def extra_files(root, names, data):
    """The character's controllers outside `DA_Character` the table's `extra_files` lists (Buling's Stylized outline
    in `Common/Shouji/Buling`), the ones in the export."""
    base = Path(root) / MATERIAL_CONTROLLER
    found = []
    for character, files in (data.get("extra_files") or {}).items():
        if character.lower() not in names:
            continue
        for relative in files or []:
            path = base / (relative + ".json")
            if path.is_file():
                found.append(path)
    return found


def replaced_for(root, model):
    """The `DA_Character` controllers the model's `DT_ReplaceEffect` plays instead of the base model's."""
    from ..effects import effect_sources
    model = Path(str(model))
    swaps = effect_sources.replace_map(model)
    if swaps:
        # The skin's swap file lists the same rows: it is the one source when the export has it.
        found = []
        for _row, _old, new in swaps.values():
            path = effect_sources.package_file(root, new, ".json")
            if new.startswith(DA_CHARACTER) and path.is_file() and path not in found:
                found.append(path)
        return found
    table_path = model.parent.parent / REPLACE_TABLE
    rows = ((json_read.load(table_path) or [{}])[0] or {}).get("Rows") if table_path.is_file() else None
    found = []
    for row in (rows or {}).values():
        for key, ref in (row or {}).items():
            package = effect_sources.norm(ref) if key.startswith(NEW_EFFECT) else None
            path = effect_sources.package_file(root, package, ".json") if package else None
            if package and package.startswith(DA_CHARACTER) and path.is_file() and path not in found:
                found.append(path)
    return found


def het_slots(properties, slots):
    """The see-through side slots of `slots` the controller's `Filter.CustomParts` names exactly (`HET_Face`)."""
    named = {str(p) for p in ((properties or {}).get("Filter") or {}).get("CustomParts") or [] if p}
    return [s for s in slots if s in named and s.startswith(HET_PREFIXES)]


def for_model(export_root, model_path):
    """The JSON paths of the character's (or monster's) controllers and groups (cached per model). For a playable
    character (Role) the controllers only mesh notifies play (`mesh_only`) are left out: they act on the prop that
    plays the clip, not on her (ChangLi's `DA_Fx_Changli_Yanzhao_Diss_End`, filter empty, would dissolve all her Up)."""
    if not export_root or not model_path:
        return []
    found = list(_for_model(str(export_root), str(model_path),
                            _stamp(model_path, Path(str(export_root)) / DA_CHARACTER)))
    from ..core import kinds
    if kinds.kind_of(model_path) != kinds.ROLE:
        return found
    skip = mesh_only(model_path)
    return [p for p in found if Path(p).stem.lower() not in skip] if skip else found


MESH_CLASSES = ("AnimNotifyAddMeshMaterialControllerData_C", "AnimNotifyAddMeshMaterialControllerDataGroup_C")


def mesh_only(model_path):
    """{controller DataAsset name, lower case} that only mesh notifies play (`AnimNotifyAddMeshMaterialController*`:
    the controller acts on the mesh playing the clip, a summoned prop), read from the notifies files below the
    character's folder (the model folder's grandparent) and from the clips her props play (`prop_clips`); empty
    when there is none."""
    from ..core import paths
    from ..animation import notifies
    root = paths.find_export_root(model_path)
    if root is None:
        return frozenset()
    under = Path(model_path).parent.parent.parent
    files = notifies.stamp(root, under)
    return _mesh_only(str(root), str(under), str(Path(model_path).parent), files) if files else frozenset()


@functools.lru_cache(maxsize=2)
def _mesh_only(root, under, model_folder, _files):
    from ..animation import notifies
    mesh, other = set(), set()
    animations = notifies.all_animations(Path(root), Path(under))
    for _package, animation in animations + prop_clips(Path(root), Path(model_folder), animations):
        for notify in animation.get("notifies") or []:
            package = notify.get("materialController")
            if not package:
                continue
            name = str(package).rsplit("/", 1)[-1].split(".")[0].lower()
            (mesh if notify.get("class") in MESH_CLASSES else other).add(name)
    return frozenset(mesh - other)


def prop_clips(root, model_folder, animations):
    """[(clip package, notifies entry)] of the clips the character's props play, wherever the props sit (ChangLi's
    Yanzhao mask under `Character/Weapon/Prop/Role/ChangLiProp`): the `AnimationRef` of each skeletal-mesh DataAsset
    in the effect groups her blueprints' cues place (the blueprints whose body is this model folder) and her own
    clips' effect notifies place."""
    from ..animation import notifies
    from ..core import export_layout
    from ..effects import effect_sources
    try:
        folder = model_folder.relative_to(root).as_posix().lower()
    except ValueError:
        return []
    groups = []
    for blueprint in export_layout.blueprints(root):
        if blueprint.cues is None or blueprint.body_folder != folder:
            continue
        data = json_read.load(blueprint.cues)
        for cue in (data.get("cues") or []) if isinstance(data, dict) else []:
            groups.append(cue.get("group") if isinstance(cue, dict) else None)
    for _package, animation in animations:
        for notify in animation.get("notifies") or []:
            if notify.get("kind") == notifies.EFFECT:
                groups.append((notify.get("effect") or {}).get("group"))
    clips, seen = [], set()
    for group in dict.fromkeys(effect_sources.norm(g) for g in groups if g):
        if not group or effect_sources.EFFECT_FOLDER not in group:
            continue
        for entry in effect_sources.resolve_group(root, group) or []:
            for item in entry.get("items") or []:
                clip = item.get("animation")
                if not clip or clip.lower() in seen:
                    continue
                seen.add(clip.lower())
                data, _note = notifies.read(root, clip)
                animation = notifies.animation_of(data, clip) if data else None
                if isinstance(animation, dict):
                    clips.append((clip, animation))
    return clips


def load(path):
    exports = json_read.load(path)
    return next((e for e in exports if isinstance(e, dict) and isinstance(e.get("Properties"), dict)), None) \
        if isinstance(exports, list) else None


def slot_part(slot):
    """`Up` from `MI_Up` / `OL_Up`."""
    for prefix in (MAIN, OUTLINE):
        if slot.startswith(prefix):
            return slot[len(prefix):]
    return slot


def _singular(part):
    return part[:-1] if len(part) > 1 and part.endswith("s") else part


def part_slots(candidates, parts):
    """The slots of `candidates` of the parts named (`Up` -> `MI_Up`): the exact part; else a slot whose part starts
    with the name (`MI_UpStar`); else the same part singular / plural (`Wings` -> `MI_Wing`)."""
    parts = [p.lower() for p in parts if p]
    for same in (lambda s, p: s == p, lambda s, p: s.startswith(p), lambda s, p: _singular(s) == _singular(p)):
        chosen = [s for s in candidates if any(same(slot_part(s).lower(), p) for p in parts)]
        if chosen:
            return chosen
    return []


def outline_slots(properties, slots, chosen):
    """The outline slots a controller acts on: the `OL_` slots of `chosen` (what `target_slots` gave), and, for a
    `BodyAndOutline` filter, the outline beside each chosen `MI_` slot (`MI_Cloth` -> `OL_Cloth`) that `slots` has."""
    found = [s for s in chosen if s.startswith(OUTLINE)]
    if ((properties or {}).get("Filter") or {}).get("SlotSpecifiedType") == SLOT_BOTH:
        for slot in chosen:
            beside = OUTLINE + slot[len(MAIN):]
            if slot.startswith(MAIN) and beside in slots and beside not in found:
                found.append(beside)
    return found


OTHER, EXTRA_BODY = "EKuroCharBodySpecifiedType::Other", "EKuroCharBodySpecifiedType::ExtraBody"


def component_reached(properties, component):
    """The model in hand is the blueprint component `component` = (blueprint package, component name) a related
    import placed, `data/controller_folders.json` `components` lists it for that blueprint (Calbrena's wing), and the
    controller's `Filter` names it: `Other` with the component in `OtherCases`, or `ExtraBody`."""
    if not component or len(component) < 2 or not component[1]:
        return False
    blueprint = str(component[0]).replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].lower()
    listed = {k.lower(): v for k, v in (table().get("components") or {}).items()}
    if component[1] not in (listed.get(blueprint) or []):
        return False
    found = (properties or {}).get("Filter") or {}
    body = found.get("BodySpecifiedType")
    if body == OTHER:
        return component[1] in [str(c) for c in found.get("OtherCases") or []]
    return body == EXTRA_BODY


def own_body(model):
    """The `BodySpecifiedType` that names the model itself: Weapon on a weapon, else Body."""
    from ..core import kinds
    return WEAPON_BODY if model and kinds.kind_of(model) == kinds.WEAPON else BODY


def target_slots(properties, slots, component=None, model=None):
    """(the slot names of `slots` the controller acts on, why none) for its `Filter` (module docstring). `component`:
    the blueprint component this model is (a related import), so a filter naming that component reaches it; `model`:
    the model's path, so a weapon's own body (`BodySpecifiedType` Weapon) reaches its slots."""
    found = (properties or {}).get("Filter") or {}
    body = found.get("BodySpecifiedType")
    if body and body not in (BODY, own_body(model)) and not component_reached(properties, component):
        return [], "acts on %s (a blueprint component), not the character" % body.rsplit("::", 1)[-1]
    kind = found.get("SlotSpecifiedType") or SLOT_BODY
    prefixes = {SLOT_BODY: (MAIN,), SLOT_OUTLINE: (OUTLINE,), SLOT_BOTH: (MAIN, OUTLINE)}.get(kind, (MAIN,))
    candidates = [s for s in slots if s.startswith(prefixes)]
    custom = found.get("CustomParts")
    specified = [str(p).rsplit("::", 1)[-1] for p in found.get("SpecifiedParts") or [] if str(p).startswith(PART_PREFIX)]
    if custom:
        # A slot named exactly; a bare part name (`Wing`, no `MI_` / `OL_`) -> that part's kept slots.
        picked = set()
        for name in (str(c) for c in custom if c):
            exact = [s for s in slots if s.lower() == name.lower()]
            if not exact and not name.startswith((MAIN, OUTLINE)):
                exact = part_slots(candidates, [name])
            picked.update(exact)
        chosen = [s for s in slots if s in picked]
    elif specified:
        chosen = part_slots(candidates, specified)
    elif found.get("OtherCases") or found.get("WeaponCases"):
        return [], "acts on blueprint components %s" % ", ".join(
            str(c) for c in (found.get("OtherCases") or []) + (found.get("WeaponCases") or []))
    else:
        chosen = candidates
    excluded = {str(e).lower() for e in found.get("CustomExcludeParts") or [] if e}
    chosen = [s for s in chosen if s.lower() not in excluded and slot_part(s).lower() not in excluded]
    return chosen, None if chosen else "no slot of this model matches %s" % (
        ", ".join(str(c) for c in custom or specified if c) or "its filter")
