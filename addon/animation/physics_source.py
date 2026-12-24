"""Where a model's physics groups come from: the game's blueprint, or an estimate from its bones.

**The game's.** A playable character's blueprint has a fixed place (`kawaii.blueprint_path`). A monster, NPC, weapon or
prop has physics in the game only sometimes, and its blueprint may be named after something else, so it is looked for:
in the export's `WW_Physics.json` (the models the Studio looked at, each with its blueprints, best first), in the
weapon table, then in the folders above the model and above its skeleton. A blueprint counts when at least one of its
chains starts at a bone of this model.

**The estimate.** Any other model with hair or cloth bones gets groups made here: bones are known by their names, a
chain starts a little below its topmost bone (as the game's do), and the settings are typical values, sized to the
model. Loose single cloth bones are often armour or buttons; their group starts switched off. A playable character
is never estimated: a missing file there means the export is incomplete.
"""

import re
from pathlib import Path

from ..core import kinds, naming
from . import kawaii

GAME, ESTIMATED = "GAME", "ESTIMATED"
TABLE, TABLE_FORMAT = "Client/Content/Aki/WW_Physics.json", "wuwa.physics"
# Not a model's own physics: the role screen's, a cutscene's and a sequence's blueprints.
OTHER_BLUEPRINTS = ("ABP_Team_", "ABP_Performance_", "ABP_Seq_")
LEVELS = 4                      # folders looked in, from the model's own upwards
# Folders that hold many models: the search stops below them.
SHARED_FOLDERS = frozenset(("character", "monster", "controlmonster", "npc", "weapon", "prop", "vehicle", "boss", "lord",
                            "elite", "elitepro", "ordinary", "ordinarypro", "summon", "interaction", "aliennpc", "rolenpc",
                            "tuanzi", "sword", "knife", "gun", "device", "knuckles", "role", "roleprop", "shipin",
                            "motorprop"))

_found = {}                     # (model, bones) -> (stamp, blueprint or None)
_parts = {}                     # (armature data, bones) -> has it bones to estimate from?


# ---------------------------------------------------------------------- the game's blueprint

def is_playable(model):
    return kinds.kind_of(model) == kinds.ROLE


def export_root(model):
    from ..core import prefs
    return prefs.export_root(model) if model is not None else None


def package(model, root):
    """The model's path in the export without its suffix, or None outside it."""
    try:
        return Path(model).relative_to(root).with_suffix("").as_posix()
    except ValueError:
        return None


def table_entry(model, root):
    """The blueprints the export's table lists for the model, [] when the game has none, None when it was not
    looked for."""
    data = kinds.read_json(Path(root) / TABLE)
    name = package(model, root)
    if name is None or not isinstance(data, dict) or data.get("format") != TABLE_FORMAT:
        return None
    models = data.get("models") or {}
    listed = models.get(name)
    if listed is None:
        listed = next((v for k, v in models.items() if k.lower() == name.lower()), None)
    return [str(p) for p in listed] if isinstance(listed, list) else None


def weapon_blueprints(model, root):
    """The animation blueprints the weapon table gives for this mesh."""
    from ..rig import weapons
    data, name, found = weapons.load(model), package(model, root), []
    if data is None or name is None:
        return found
    for section in ("weapons", "weapon_skins"):
        for record in (data.get(section) or {}).values():
            for piece in record.get("pieces") or []:
                listed = piece.get("anim_blueprint")
                if listed and (piece.get("mesh") or "").lower() == name.lower() and listed not in found:
                    found.append(listed)
    return found


def own_folders(folder):
    """`folder` and those above it that belong to this model."""
    found = []
    for candidate in (folder, *folder.parents):
        if len(found) == LEVELS or candidate.name.lower() in SHARED_FOLDERS:
            break
        found.append(candidate)
    return found


def folders(model, root):
    """The folders a blueprint may be in: above the model, then above its skeleton."""
    found = own_folders(Path(model).parent)
    skeleton = kinds.skeleton_package(model)
    if skeleton:
        found += [f for f in own_folders((Path(root) / skeleton).parent) if f not in found]
    return found


def candidates(model, root):
    """Files that may be the model's physics blueprint, best first."""
    found = [Path(root) / (p + ".json") for p in table_entry(model, root) or []]
    if kinds.kind_of(model) == kinds.WEAPON:
        found += [Path(root) / (p + ".json") for p in weapon_blueprints(model, root)]
    for folder in folders(model, root):
        here = [p for p in folder.glob("ABP_*.json") if not p.name.startswith(OTHER_BLUEPRINTS)]
        found += sorted(here, key=lambda p: (not p.stem.endswith("_PC"), p.name))
    unique = []
    for path in found:
        if path not in unique:
            unique.append(path)
    return unique


def stamp(model, root):
    """Changes when a file the search reads is added, removed or written."""
    from ..rig import weapons
    times = []
    for path in [Path(root) / TABLE, Path(root) / weapons.FILE, *folders(model, root)]:
        try:
            times.append(path.stat().st_mtime_ns)
        except OSError:
            times.append(0)
    return tuple(times)


def starts_on(path, names):
    """How many of the blueprint's chains start at one of `names` (lower case)."""
    data = kinds.read_json(path)
    return sum(1 for _key, node in kawaii.nodes(data or []) for root in kawaii.root_bones(node) if root.lower() in names)


def game_blueprint(armature, model):
    """The game's physics blueprint in the export for this model, or None."""
    if is_playable(model):
        path = kawaii.blueprint_path(model)
        return path if path.is_file() else None
    root = export_root(model)
    if root is None:
        return None
    bones = armature.data.bones
    key, now = (str(model), len(bones)), stamp(model, root)
    known = _found.get(key)
    if known is None or known[0] != now:
        names = {naming.strip_suffix(b.name).lower() for b in bones}
        counted = [(starts_on(path, names), path) for path in candidates(model, root)]
        best = max((count for count, _path in counted), default=0)
        known = (now, next((path for count, path in counted if count == best and count), None))
        _found[key] = known
    return known[1]


# ---------------------------------------------------------------------- the estimate

HAIR, SKIRT, CLOTHES, TAIL, CHEST = "Hair", "Skirt", "Clothes", "Tail", "Chest"
LOOSE = "Single Cloth Bones"
PART_NAMES = ((HAIR, re.compile(r"hair|hiar|fadai|toufa", re.I)),
              (SKIRT, re.compile(r"skirt|skrit|qun(?![a-z])", re.I)),
              (CLOTHES, re.compile(r"piao|cape|pifeng|sleeve|xiuzi|cloth|ribbon|scarf", re.I)),
              (TAIL, re.compile(r"tail|weiba", re.I)),
              (CHEST, re.compile(r"^(?:Bone_Chest\w*_[LR]$|[LR]_ChestBone)", re.I)))
BODY_NAME = re.compile(r"^bip", re.I)
AREAS = (("Arms", re.compile(r"Clavicle|UpperArm|Forearm|Hand|Finger")), ("Legs", re.compile(r"Thigh|Calf|Foot|Toe")))
# Typical settings per part: damping, stiffness, collision radius in cm, limit angle in degrees.
TYPICAL = {HAIR: (0.2, 0.15, 1.5, 30.0), SKIRT: (0.2, 0.2, 1.5, 35.0), CLOTHES: (0.2, 0.15, 1.8, 30.0),
           TAIL: (0.2, 0.1, 2.0, 50.0), CHEST: (0.45, 0.2, 1.0, 15.0), LOOSE: (0.2, 0.2, 1.5, 20.0)}
WORLD_DAMPING = 0.8
WEIGHT = 0.5
TIP = 0.85                      # the dummy tip, as a share of the chain's last bone
RADIUS_SHARE = 0.5              # the radius is never more than this share of it
PERSON = 1.5                    # the height in metres the radii above are for
TELEPORT = 300.0
AXES = ("X", "Y", "Z")


def part_of(bone):
    """The part a bone belongs to by its name, or None. The body's own bones belong to none."""
    from ..rig import skeleton
    name = naming.strip_suffix(bone.name)
    if BODY_NAME.match(name) or skeleton.is_socket(bone):
        return None
    return next((part for part, words in PART_NAMES if words.search(name)), None)


def can_estimate(armature):
    """Does the model have hair or cloth bones? Kept per skeleton: the panel asks at every redraw."""
    data = armature.data
    key = (data.session_uid, len(data.bones))
    if key not in _parts:
        _parts[key] = any(part_of(b) for b in data.bones)
    return _parts[key]


def same_part(bone, parts):
    return [c for c in bone.children if parts.get(c.name) == parts[bone.name]]


def links(bone, parts):
    """The bones in the longest run of the same part from here down."""
    return 1 + max((links(c, parts) for c in same_part(bone, parts)), default=0)


def chain_starts(armature):
    """[(part, bones in the chain, start bone)]. The upper bones of a longer chain keep the animated pose."""
    parts = {b.name: part_of(b) for b in armature.data.bones}
    found = []
    for bone in armature.data.bones:
        part = parts[bone.name]
        if part is None or (bone.parent is not None and parts.get(bone.parent.name) == part):
            continue
        count = links(bone, parts)
        layer = [bone]
        for _step in range(2 if count >= 6 else 1 if count >= 3 else 0):
            layer = [child for b in layer for child in same_part(b, parts)]
        found += [(part, count, b) for b in layer]
    return found


def area_of(bone):
    """`Arms`, `Legs` or "" by the body bone the chain hangs on."""
    node = bone.parent
    while node is not None and not BODY_NAME.match(node.name):
        node = node.parent
    return next((area for area, words in AREAS if node is not None and words.search(node.name)), "")


def height(armature):
    """The skeleton's height at rest, in metres."""
    levels = [b.head_local.z for b in armature.data.bones]
    return (max(levels) - min(levels)) if levels else PERSON


def forward_axis(bones, rest):
    """The axis of the bones' own frames that points to their children, as the blueprint names it."""
    votes = {}
    for bone in bones:
        for child in bone.children:
            way = rest[bone.name].inverted_safe() @ rest[child.name].translation
            index = max(range(3), key=lambda i: abs(way[i]))
            if abs(way[index]) < 1e-6:
                continue
            positive = way[index] > 0.0
            if index == 1:
                positive = not positive             # the game's Y axis is mirrored here
            name = "%s_%s" % (AXES[index], "Positive" if positive else "Negative")
            votes[name] = votes.get(name, 0) + 1
    return max(sorted(votes), key=votes.get) if votes else "X_Positive"


def estimated_nodes(armature, rest):
    """[(title, starts switched on, node)]: the estimate written like the blueprint's nodes, so everything after this
    reads both the same way. `rest` is each bone's Unreal rest frame."""
    model_scale = 1.0
    if kinds.kind_of(armature_model(armature)) in (kinds.MONSTER, kinds.NPC):
        model_scale = min(max(height(armature) / PERSON, 0.25), 10.0)
    grouped = {}
    for part, count, bone in chain_starts(armature):
        title = part
        if part == CLOTHES:
            area = area_of(bone)
            title = LOOSE if count == 1 else "%s, %s" % (part, area) if area else part
        grouped.setdefault(title, []).append(bone)
    found = []
    for title in sorted(grouped, key=lambda t: (t == LOOSE, t)):
        roots = grouped[title]
        damping, stiffness, radius, limit = TYPICAL[title.split(",")[0]]
        below = [b for r in roots for b in (r, *r.children_recursive)]
        lasts = sorted((rest[b.name].translation - rest[b.parent.name].translation).length * 100.0
                       for b in below if not b.children and b.parent is not None)
        last = lasts[len(lasts) // 2] if lasts else 5.0
        found.append((title, title != LOOSE, {
            "RootBones": [{"BoneName": b.name} for b in roots],
            "PhysicsSettings": {"Damping": damping, "WorldDampingLocation": WORLD_DAMPING,
                                "WorldDampingRotation": WORLD_DAMPING, "Stiffness": stiffness,
                                "Radius": min(radius * model_scale, max(last * RADIUS_SHARE, 0.1)), "LimitAngle": limit},
            "DummyBoneLength": max(last * TIP, 0.5), "BoneForwardAxis": "EBoneForwardAxis::" + forward_axis(below, rest),
            "TeleportDistanceThreshold": TELEPORT * max(model_scale, 1.0), "Alpha": WEIGHT}))
    return found


# ---------------------------------------------------------------------- what the bake and the panel ask

def armature_model(armature):
    from ..importer import finish
    return finish.model_of(armature)


def source(armature):
    """(GAME, blueprint), (ESTIMATED, None), or (None, None) when the model has no physics to bake."""
    model = armature_model(armature) if armature is not None else None
    if model is None or armature.type != "ARMATURE":
        return None, None
    path = game_blueprint(armature, model)
    if path is not None:
        return GAME, path
    if not is_playable(model) and can_estimate(armature):
        return ESTIMATED, None
    return None, None


def why_estimated(armature):
    """The panel's line under an estimate: what is known about the game's own physics for this model."""
    model = armature_model(armature)
    root = export_root(model)
    listed = table_entry(model, root) if root is not None else None
    if listed is None:
        return "No physics file in the export"
    return "Export it again for the game's" if listed else "The game has none for this model"


def groups(armature):
    """(groups, GAME / ESTIMATED / None, blueprint or None, curve files missing) for an imported armature."""
    kind, path = source(armature)
    if kind == GAME:
        found, missing = kawaii.read(path, export_root(armature_model(armature)))
        return found, kind, path, missing
    if kind == ESTIMATED:
        from .physics_bake import ue_rest
        rest, _to_ue = ue_rest(armature)
        found = [dict(kawaii.group("Estimated " + title, node, None, set()), title=title, use=use)
                 for title, use, node in estimated_nodes(armature, rest)]
        return found, kind, None, set()
    return [], None, None, set()
