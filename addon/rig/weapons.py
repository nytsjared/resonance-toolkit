"""A character's weapon and Hulu: read from the export's `WW_Weapons.json`, hung on the character's sockets, and moved
and shown by a clip's weapon notifies.

The file lists the playable characters by model folder (lower case): their weapon type, the socket pair of each weapon
piece (put away, drawn), the weapon scale and the Hulu (Terminal) model with its socket. Weapons are listed once, each
with its pieces in order: piece i goes into the character's i-th weapon case.

**Attach.** A weapon is attached drawn and shown, as the role screen shows it: each piece's armature is parented to the
character's armature bone `battle_socket[i]`, at the bone's game frame, scaled by the character's weapon scale, placed
by the effect placer's own bone-attachment code (`placer.place_on`). The Hulu goes on its socket the same way. Attaching again replaces what is attached; Detach
unparents a piece and keeps it where it is in the world.

**Clip keys.** `TsAnimNotifyWeaponHide` shows or hides a piece (all of them for index -1) by keyed visibility on its
meshes. `TsAnimNotifyStateWeaponHang` moves every piece to the notify's sockets and shows it at its begin; at its end,
state 0 puts the weapon away (put-away sockets, shown, hidden after the weapon's hidden time), 1 draws it, any other
value leaves it. No data path keys a parent, so a piece that changes socket is moved by one Child Of constraint per
socket with keyed influence; while it carries them its parent is the armature object, not a bone, since a Child Of
multiplies onto the owner's parent. Removing the clip's keys puts it back on its bone.
"""

import math
from pathlib import Path

import bpy
from mathutils import Matrix

from ..core import kinds
from ..importer import finish

FILE = "Client/Content/Aki/WW_Weapons.json"
FORMAT = "wuwa.weapons"
MISSING = "the export has no WW_Weapons.json: run Essentials > Model names"
HULU_FOLDER = "/weapon/prop/hulu/"
MODEL_SUFFIX = ".uemodel"

# On an attached piece's root object (its armature).
WEAPON = "ww_weapon"                 # the weapon's id in the file, or HULU
PIECE = "ww_weapon_piece"            # the piece's index (its weapon case)
SOCKET = "ww_weapon_socket"          # the bone it is attached to
TRANSFORM = "ww_weapon_transform"    # its relative transform on the socket, a flat 4x4
OWNER = "ww_weapon_owner"            # the character's armature, by name
CLIP = "ww_weapon_clip"              # the clip whose keys it carries
HULU = "hulu"

CLIP_CONSTRAINT = "WW Clip "         # the clip's Child Of constraints, one per socket
HIDE_PATHS = ("hide_viewport", "hide_render")

WEAPON_HIDE = "TsAnimNotifyWeaponHide_C"
WEAPON_HANG = "TsAnimNotifyStateWeaponHang_C"
CLASSES = (WEAPON_HIDE, WEAPON_HANG)
HANG_SOCKETS = "新的挂载点名"
HANG_TRANSFORMS = "挂载相对位置"
HANG_AFTER = "结束后状态"
HANG_BLEND = "缓冲时间"
PUT_AWAY, DRAWN = 0, 1
DEFAULT_HANG_ID = 10
DEFAULT_HIDDEN_TIME = 10.0


# ---------------------------------------------------------------------- the file

def table_path(model_path):
    """`WW_Weapons.json` under the export root of the model, or None outside an export."""
    from ..core import prefs
    root = prefs.export_root(model_path) if model_path is not None else None
    return Path(root) / FILE if root is not None else None


def load(model_path):
    """The parsed file for this model's export (cached until the file changes), or None."""
    path = table_path(model_path)
    data = kinds.read_json(path) if path is not None else None
    return data if isinstance(data, dict) and data.get("format") == FORMAT else None


def model_of(obj):
    """The `.uemodel` an imported model's root object remembers, or None."""
    return finish.model_of(obj)


def package_of(model_path):
    """`client/content/aki/.../r5sword507md20001`: the model's path under the export root, lower case, no suffix."""
    from ..core import prefs
    root = prefs.export_root(model_path)
    if root is None:
        return None
    try:
        relative = Path(model_path).relative_to(root)
    except ValueError:
        return None
    return relative.with_suffix("").as_posix().lower()


def entry_of(armature):
    """(file, the character's entry) for an imported character's armature, or (file or None, None). Found by its model
    folder, then the model's own name, then the entry's mesh path."""
    model = model_of(armature)
    data = load(model) if model is not None else None
    if data is None:
        return data, None
    characters = data.get("characters") or {}
    keys = [model.parent.parent.name.lower(), model.stem.lower()]
    for key in keys:
        if key in characters:
            return data, characters[key]
    package = package_of(model)
    found = next((e for e in characters.values() if (e.get("mesh") or "").lower() == package), None)
    return data, found


def weapon_record(data, weapon_id):
    """A weapon's record, from the weapons or the weapon skins."""
    key = str(weapon_id)
    return (data.get("weapons") or {}).get(key) or (data.get("weapon_skins") or {}).get(key)


def weapon_list(data, entry):
    """[(id, English name, trial, default)] of the character's weapon type: the trial weapons first, in the file's
    order (most given first), then the rest."""
    order = [str(t.get("id")) for t in entry.get("trial_weapons") or []]
    trial = set(order)
    order += [str(i) for i in entry.get("weapons") or [] if str(i) not in trial]
    default = str(entry.get("default_weapon"))
    found = []
    for key in order:
        record = weapon_record(data, key)
        if record is not None:
            found.append((key, record.get("name") or key, key in trial, key == default))
    return found


def matches_of(data, root):
    """[(weapon id, piece index, record)] whose piece is this imported model (by its mesh path)."""
    package = package_of(model_of(root)) if model_of(root) is not None else None
    if not package:
        return []
    found = []
    for table in ("weapons", "weapon_skins"):
        for key, record in (data.get(table) or {}).items():
            for index, piece in enumerate(record.get("pieces") or []):
                if (piece.get("mesh") or "").lower() == package:
                    found.append((key, index, record))
    return found


def type_name(data, type_id):
    """The weapon type's English name (`Sword`, `Pistols`, ...) from any weapon of it."""
    record = next((r for r in (data.get("weapons") or {}).values() if r.get("type_id") == type_id), None)
    return record.get("type") if record else str(type_id)


def refusal(data, entry, root, character):
    """Why `root` cannot be attached to the character as its weapon, or None."""
    matches = matches_of(data, root)
    name = label(root)
    if not matches:
        return "%s is not a character weapon in WW_Weapons.json" % name
    if not any(r.get("type_id") == entry.get("weapon_type_id") for _k, _i, r in matches):
        return "%s is a %s; %s uses a %s" % (name, matches[0][2].get("type"), character,
                                              entry.get("weapon_type") or type_name(data, entry.get("weapon_type_id")))
    return None


def character_name(armature):
    """The character's name as Run Setup gave it."""
    from ..core import multi
    from . import skeleton
    return multi.character_of(armature) or skeleton.character_of(armature)


def hulu_note(entry, character):
    """The report line for a character whose game hides the Hulu, or None."""
    if (entry.get("hulu") or {}).get("visible") is False:
        return "%s's Terminal is hidden in game; attached anyway" % character
    return None


# ---------------------------------------------------------------------- what is selected

def model_root(obj):
    """The imported model `obj` belongs to: the object carrying the model path (its armature), reached through a
    mesh's Armature modifier or its parents; None for anything else."""
    for _step in range(4):
        if obj is None:
            return None
        if finish.MODEL_PROPERTY in obj:
            return obj
        if obj.type == "MESH":
            obj = next((m.object for m in obj.modifiers if m.type == "ARMATURE" and m.object is not None),
                       None) or obj.parent
        else:
            obj = obj.parent
    return None


def is_hulu(root):
    model = model_of(root)
    return model is not None and HULU_FOLDER in model.as_posix().lower()


def is_weapon(root):
    model = model_of(root)
    return model is not None and kinds.kind_of(model) == kinds.WEAPON


def sort_selection(objects, fallback=None):
    """(the character's armature or None, [weapon roots], [Hulu roots]) among `objects`. The character is an imported
    armature the file has an entry for (its generated rig counts as it); without one selected, `fallback`."""
    from . import skeleton
    character, weapons, hulus = None, [], []
    for obj in objects:
        if obj is None:
            continue
        root = model_root(obj)
        if root is not None and is_hulu(root):
            if root not in hulus:
                hulus.append(root)
            continue
        if root is not None and is_weapon(root):
            if root not in weapons:
                weapons.append(root)
            continue
        armature = skeleton.imported_of(obj) or root
        if armature is not None and character is None and entry_of(armature)[1] is not None:
            character = armature
    if character is None and fallback is not None and entry_of(fallback)[1] is not None:
        character = fallback
    return character, weapons, hulus


def attached(armature):
    """The weapon pieces and Hulu attached to `armature`."""
    return [o for o in bpy.data.objects if o.get(WEAPON) is not None and o.parent == armature]


def label(root):
    """The imported model's name as Run Setup gave it (`EverbrightPolestar`), else the object's."""
    from ..core import multi
    return multi.character_of(root) or root.name


def meshes_of(root):
    return [o for o in [root] + list(root.children_recursive) if o.type == "MESH"]


# ---------------------------------------------------------------------- attach and detach

def table_transform(transform):
    """The file's relative transform (UE cm, quaternion x y z w, scale) in Blender's space."""
    from ..effects import ue_space
    transform = transform or {}
    return ue_space.quat_local(transform.get("location"), transform.get("rotation"), transform.get("scale"))


def flat(matrix):
    return [value for row in matrix for value in row]


def unflat(values):
    return Matrix([values[i:i + 4] for i in range(0, 16, 4)])


def place_on_bone(root, armature, socket, relative):
    """Parent `root` to the bone `socket` the way the effect placer hangs a blueprint attachment on a bone: the
    armature's world, the socket's game frame and the relative transform, set in the rest pose (the frame is the
    rest frame) and kept by the bone parent from then on. False when the armature has no such bone."""
    from ..effects import placer, ue_space
    bone = ue_space.find_bone(armature, socket)
    if bone is None:
        return False
    pose = armature.data.pose_position
    armature.data.pose_position = "REST"
    try:
        root.matrix_parent_inverse = Matrix.Identity(4)
        placer.place_on(root, armature, bone.name, ue_space.ue_bone_frame(armature, bone.name), relative)
    finally:
        armature.data.pose_position = pose
        bpy.context.view_layer.update()
    return True


def attach_root(root, armature, socket, relative, weapon, index):
    """One piece (or the Hulu) onto the character's socket, remembered on the piece. False without the bone."""
    clear_clip(root)
    if not place_on_bone(root, armature, socket, relative):
        return False
    root[WEAPON], root[PIECE], root[SOCKET] = str(weapon), int(index), socket
    root[TRANSFORM] = flat(relative)
    root[OWNER] = armature.name
    return True


def detach(root):
    """Off the character, where it is in the world now. Its clip keys go with it."""
    bpy.context.view_layer.update()
    world = root.matrix_world.copy()
    clear_clip(root)
    clear_pose(root)
    root.parent = None
    root.parent_type, root.parent_bone = "OBJECT", ""
    root.matrix_world = world
    for key in (WEAPON, PIECE, SOCKET, TRANSFORM, OWNER):
        if key in root:
            del root[key]


def choose(data, entry, root, taken):
    """(weapon id, piece index) for an imported piece: a weapon of the character's type, the first of its indices with
    this mesh that no other piece of that weapon holds (a pistol's second copy goes to the second socket)."""
    matches = [(k, i) for k, i, r in matches_of(data, root) if r.get("type_id") == entry.get("weapon_type_id")]
    own = {str(i) for i in entry.get("weapons") or []}
    matches.sort(key=lambda m: m[0] not in own)
    key = matches[0][0]
    indices = [i for k, i in matches if k == key]
    free = [i for i in indices if (key, i) not in taken]
    return key, (free or indices)[0]


def attach_weapon(armature, roots, character, report_lines, chosen=None):
    """Attach weapon pieces to the character, drawn: each on its piece's drawn socket at the character's weapon scale.
    `chosen` gives (weapon id, index) per root when known (a picked weapon's imports); otherwise each root's own weapon
    and piece is found by its mesh. What is attached already and is not part of this weapon is detached. Returns the
    roots attached."""
    data, entry = entry_of(armature)
    pieces = entry.get("pieces") or []
    relative = table_transform(entry.get("transform"))
    present = [o for o in attached(armature) if o.get(WEAPON) != HULU and o not in roots]
    taken = {(o[WEAPON], o[PIECE]) for o in present}
    plan = []
    for n, root in enumerate(roots):
        key, index = chosen[n] if chosen else choose(data, entry, root, taken)
        taken.add((key, index))
        plan.append((root, key, index))
    weapons = {key for _r, key, _i in plan}
    for other in present:
        if other[WEAPON] not in weapons or any(other[WEAPON] == k and other[PIECE] == i for _r, k, i in plan):
            detach(other)
            report_lines.append("%s detached (replaced)" % label(other))
    done = []
    for root, key, index in plan:
        record = weapon_record(data, key) or {}
        if index >= len(pieces):
            report_lines.append("%s is piece %d of %s, and %s has %d weapon case(s): not attached"
                                % (label(root), index, record.get("name"), character, len(pieces)))
            continue
        socket = pieces[index].get("battle_socket")
        if not attach_root(root, armature, socket, relative, key, index):
            report_lines.append("%s has no bone %s: %s not attached" % (armature.name, socket, label(root)))
            continue
        report_lines.append("%s (%s, piece %d) on %s at scale %s" % (
            label(root), record.get("name"), index, socket,
            ", ".join("%.3g" % s for s in (entry.get("transform") or {}).get("scale") or (1, 1, 1))))
        piece = (record.get("pieces") or [])[index] if index < len(record.get("pieces") or []) else {}
        report_lines.append(drawn_pose(root, piece.get("anim_blueprint")))
        done.append(root)
    return done


# ---------------------------------------------------------------------- the weapon's own pose

POSE = "ww_weapon_pose"              # on a piece: the clip of its own that holds its drawn pose
POSE_TRACK = "WW Weapon Pose"
POSE_REPEAT = 1000                   # the strip's repeats: the pose holds over any scene length
CLIP_SUFFIX = ".ueanim"


def blueprint_clips(model_path, blueprint, seen=None):
    """The clips a piece's animation blueprint plays (its sequence players), following the blueprints it links (a
    `_PC` blueprint runs another one as a linked graph). Package paths, without the object index."""
    from ..core import prefs
    root = prefs.export_root(model_path)
    seen = set() if seen is None else seen
    if root is None or not blueprint or blueprint in seen:
        return []
    seen.add(blueprint)
    data = kinds.read_json(Path(root) / (blueprint + ".json"))
    clips, linked = [], []

    def walk(value):
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value.startswith("Client/Content/"):
            package = value.rsplit(".", 1)[0]
            leaf = package.rsplit("/", 1)[-1]
            if leaf.startswith("ABP_") and package != blueprint:
                linked.append(package)
            elif "Loop" in leaf and package not in clips:
                clips.append(package)
    walk(data or [])
    for package in linked:
        clips += [c for c in blueprint_clips(model_path, package, seen) if c not in clips]
    return clips


def pose_clip(clips, drawn=True):
    """The loop a piece holds while drawn (the role screen's `UI ... Open_Loop` first, else the gameplay
    `Open_Loop`) or put away (`Close_Loop`); the blueprint's composite (`AC_`) before a bare sequence."""
    state = "Open_Loop" if drawn else "Close_Loop"

    def words(package):
        return package.rsplit("/", 1)[-1].split("_")
    loops = [c for c in clips if c.endswith(state)]
    ui = [c for c in loops if "UI" in words(c)]
    plain = [c for c in loops if "UI" not in words(c)]
    for group in ((ui, plain) if drawn else (plain,)):
        if group:
            return sorted(group, key=lambda c: words(c)[0] != "AC")[0]
    return None


def drawn_pose(root, blueprint):
    """Pose a piece's own skeleton as the game shows it drawn: its blueprint's drawn loop, held by an NLA strip that
    repeats. Returns the report line."""
    clear_pose(root)
    model = model_of(root)
    clip = pose_clip(blueprint_clips(model, blueprint)) if blueprint else None
    if clip is None:
        return "%s: its animation blueprint %s names no drawn loop, so it keeps its bind pose" % (
            label(root), (blueprint or "(none)").rsplit("/", 1)[-1])
    from ..core import prefs
    path = Path(prefs.export_root(model)) / (clip + CLIP_SUFFIX)
    if not path.is_file():
        return "%s: its drawn loop %s is not in the export, so it keeps its bind pose" % (label(root), path.name)
    from ..animation import anim_import
    scene, view_layer = bpy.context.scene, bpy.context.view_layer
    start, end, current = scene.frame_start, scene.frame_end, scene.frame_current
    fps, base, active = scene.render.fps, scene.render.fps_base, view_layer.objects.active
    try:
        action = anim_import.import_one(root, path)
    finally:
        scene.frame_start, scene.frame_end = start, end
        scene.render.fps, scene.render.fps_base = fps, base
        scene.frame_set(current)
        view_layer.objects.active = active
    if action is None:
        return "%s: UEFormat imported nothing from %s, so it keeps its bind pose" % (label(root), path.name)
    data = root.animation_data
    data.action = None
    track = data.nla_tracks.new()
    track.name = POSE_TRACK
    strip = track.strips.new(action.name, int(action.frame_range[0]), action)
    strip.repeat = POSE_REPEAT
    strip.extrapolation = "HOLD"
    root[POSE] = path.stem
    return "%s posed by its drawn loop %s" % (label(root), path.stem)


def clear_pose(root):
    """The piece's own pose off: back to its bind pose."""
    data = root.animation_data
    for track in [t for t in (data.nla_tracks if data is not None else []) if t.name == POSE_TRACK]:
        actions = [s.action for s in track.strips if s.action is not None]
        data.nla_tracks.remove(track)
        for action in actions:
            if action.users == 0:
                bpy.data.actions.remove(action)
    if POSE in root:
        del root[POSE]
    if root.type == "ARMATURE":
        for bone in root.pose.bones:
            bone.matrix_basis = Matrix.Identity(4)


def attach_hulu(armature, root, character, report_lines):
    """The Hulu on the character's Hulu socket; any other Hulu on it is detached. Attached even where the game hides
    it, with a note."""
    data, entry = entry_of(armature)
    hulu = entry.get("hulu") or {}
    for other in attached(armature):
        if other.get(WEAPON) == HULU and other != root:
            detach(other)
            report_lines.append("%s detached (replaced)" % label(other))
    socket = hulu.get("socket") or "HuluProp01"
    if not attach_root(root, armature, socket, table_transform(hulu.get("transform")), HULU, 0):
        report_lines.append("%s has no bone %s: %s not attached" % (armature.name, socket, label(root)))
        return False
    report_lines.append("%s on %s" % (label(root), socket))
    own = (hulu.get("mesh") or "").lower()
    if own and package_of(model_of(root)) != own:
        report_lines.append("%s is not %s's faction model (%s)" % (label(root), character, own.rsplit("/", 1)[-1]))
    note = hulu_note(entry, character)
    if note:
        report_lines.append(note)
    return True


def model_file(armature, package):
    """The `.uemodel` of a mesh path the file names, under the character's export root."""
    from ..core import prefs
    root = prefs.export_root(model_of(armature))
    return Path(root) / (package + MODEL_SUFFIX) if root is not None and package else None


# ---------------------------------------------------------------------- clip keys

def notify_frame(notify, rate, end=False):
    """The notify's frame (or end frame) in the clip; from the montage time when the file gives no frame (a notify
    the export did not place in a segment). (frame or None, taken from the time)."""
    frame = notify.get("endFrame" if end else "frame")
    if frame is not None:
        return float(frame), False
    seconds = notify.get("endTime" if end else "time")
    if seconds is None:
        return (None, False) if end else (0.0, False)
    return max(0.0, float(seconds)) * rate, True


def hang_transform(value):
    """A notify's relative transform (`Translation`, `Rotation` quaternion, `Scale3D`) in Blender's space."""
    from ..effects import ue_space
    value = value or {}

    def xyz(block, default):
        return [float((block or {}).get(c, default)) for c in "XYZ"]
    rotation = value.get("Rotation") or {}
    quat = [float(rotation.get(c, 0.0)) for c in "XYZ"] + [float(rotation.get("W", 1.0))]
    return ue_space.quat_local(xyz(value.get("Translation"), 0.0), quat, xyz(value.get("Scale3D"), 1.0))


def same_matrix(a, b):
    return all(math.isclose(x, y, abs_tol=1e-6) for x, y in zip(flat(a), flat(b)))


def key_clip(armature, items, start, rate, anim):
    """Key a clip's weapon notifies on the weapon attached to `armature`. `items` are (notify, where). Returns
    [(where, line)], or None when no weapon is attached."""
    pieces = dict(sorted((o[PIECE], o) for o in attached(armature) if o.get(WEAPON) not in (None, HULU)))
    if not pieces:
        return None
    for root in pieces.values():
        clear_clip(root)
    data, entry = entry_of(armature)
    sockets = entry.get("pieces") or []
    weapon = weapon_record(data, next(iter(pieces.values()))[WEAPON]) or {}
    hidden_time = weapon.get("hidden_time")
    hidden_time = DEFAULT_HIDDEN_TIME if hidden_time is None else float(hidden_time)
    identity = Matrix.Identity(4)
    state = {i: (r[SOCKET], identity, False) for i, r in pieces.items()}     # socket, relative, hidden
    timeline = {i: [(float(start), state[i])] for i in pieces}
    pending = {}            # piece -> frame its delayed hide falls on
    lines = []

    def put(i, frame, socket=None, relative=None, hidden=None):
        socket0, relative0, hidden0 = state[i]
        state[i] = (socket0 if socket is None else socket, relative0 if relative is None else relative,
                    hidden0 if hidden is None else hidden)
        timeline[i].append((frame, state[i]))

    def flush(until):
        for i, at in sorted(pending.items(), key=lambda p: p[1]):
            if until is None or at <= until:
                put(i, at, hidden=True)
                del pending[i]

    events = []
    for order, (notify, where) in enumerate(items):
        frame, timed = notify_frame(notify, rate)
        events.append((frame, 1, order, "begin", notify, where, timed))
        if notify.get("class") == WEAPON_HANG and notify.get("state"):
            end, timed_end = notify_frame(notify, rate, end=True)
            if end is not None:
                events.append((end, 0, order, "end", notify, where, timed_end))
    hang = None
    for frame, _first, _order, phase, notify, where, timed in sorted(events, key=lambda e: e[:3]):
        at = start + frame
        flush(at)
        properties = notify.get("properties") or {}
        when = " (frame from the montage time)" if timed else ""
        if notify.get("class") == WEAPON_HIDE:
            index = int(properties.get("WeaponIndex", -1))
            hide = bool(properties.get("Hide", True))
            targets = list(pieces) if index == -1 else [index] if index in pieces else []
            if not targets:
                lines.append((where, "piece %d is not attached, not keyed" % index))
                continue
            for i in targets:
                pending.pop(i, None)
                put(i, at, hidden=hide)
            extra = "; its hide effect is not placed" if hide and properties.get("HideEffect", True) else ""
            lines.append((where, "%s %s at %.2f%s%s" % ("every piece" if index == -1 else "piece %d" % index,
                                                       "hidden" if hide else "shown", at, when, extra)))
            continue
        names = properties.get(HANG_SOCKETS) or []
        transforms = properties.get(HANG_TRANSFORMS) or []
        hang_id = properties.get("Id", DEFAULT_HANG_ID)
        if len(names) != len(sockets) or len(transforms) != len(sockets):
            if phase == "begin":
                lines.append((where, "%d socket(s) and %d transform(s) for %d piece(s): the game does nothing, "
                                     "not keyed" % (len(names), len(transforms), len(sockets))))
            continue
        if phase == "begin":
            hang = hang_id
            for i in pieces:
                pending.pop(i, None)
                put(i, at, socket=names[i], relative=hang_transform(transforms[i]), hidden=False)
            blend = properties.get(HANG_BLEND)
            lines.append((where, "hang %s: %s from %.2f%s, shown%s" % (
                hang_id, ", ".join(names), at, when,
                "; its %.2f s blend keyed as a cut" % blend if blend else "")))
            continue
        if hang != hang_id:
            lines.append((where, "hang %s ends at %.2f in another hang state: no change" % (hang_id, at)))
            continue
        after = properties.get(HANG_AFTER, DRAWN)
        if after == PUT_AWAY:
            for i in pieces:
                put(i, at, socket=sockets[i].get("normal_socket"), relative=identity, hidden=False)
                pending[i] = at + hidden_time * rate
            hang = PUT_AWAY
            lines.append((where, "hang %s ends at %.2f%s: put away on %s, hidden %.2f s later (frame %.2f)" % (
                hang_id, at, when, ", ".join(sockets[i].get("normal_socket") for i in pieces), hidden_time,
                at + hidden_time * rate)))
        elif after == DRAWN:
            for i, root in pieces.items():
                put(i, at, socket=root[SOCKET], relative=identity, hidden=False)
            hang = DRAWN
            lines.append((where, "hang %s ends at %.2f%s: drawn" % (hang_id, at, when)))
        else:
            lines.append((where, "hang %s ends at %.2f%s with state %s: stays where it is" % (hang_id, at, when,
                                                                                           after)))
    flush(None)
    for i, root in pieces.items():
        apply_timeline(armature, root, timeline[i])
        root[CLIP] = anim
    return lines


def apply_timeline(armature, root, timeline):
    """Key a piece's [(frame, (socket, relative, hidden))]: visibility on its meshes, and its socket through Child Of
    constraints when it leaves its own socket."""
    meshes = meshes_of(root)
    for mesh in meshes:
        key_constant(mesh, [(f, s[2]) for f, s in timeline], HIDE_PATHS)
    identity = Matrix.Identity(4)
    places = []
    for _frame, (socket, relative, _hidden) in timeline:
        if not any(p[0] == socket and same_matrix(p[1], relative) for p in places):
            places.append((socket, relative))
    if all(p[0] == root[SOCKET] and same_matrix(p[1], identity) for p in places):
        return
    from ..effects import placer, ue_space
    table = unflat(root[TRANSFORM])
    # Parented to the armature object, so the constraints' own frames hold the whole socket step.
    root.parent, root.parent_type, root.parent_bone = armature, "OBJECT", ""
    root.matrix_parent_inverse = Matrix.Identity(4)
    root.matrix_basis = table
    world = armature.matrix_world
    for socket, relative in places:
        bone = ue_space.find_bone(armature, socket)
        if bone is None:
            continue
        constraint = root.constraints.new("CHILD_OF")
        constraint.name = CLIP_CONSTRAINT + socket        # a second place on one socket gets Blender's `.001`
        constraint.target, constraint.subtarget = armature, bone.name
        constraint.set_inverse_pending = False
        # At rest the constraint gives (armature world @ bone rest) @ inverse @ (armature world @ table), which has
        # to be where the placer hangs an attachment on that socket; the bone's motion is carried on from there.
        rest = world @ bone.matrix_local
        placed = placer.socket_world(armature, ue_space.ue_bone_frame(armature, bone.name), relative @ table)
        constraint.inverse_matrix = rest.inverted() @ placed @ (world @ table).inverted()
        keys = [(frame, 1.0 if s[0] == socket and same_matrix(s[1], relative) else 0.0) for frame, s in timeline]
        key_constant(root, keys, [constraint.path_from_id("influence")])


def key_constant(obj, keys, data_paths):
    """Each data path keyed at each (frame, value), constant."""
    for frame, value in keys:
        for path in data_paths:
            owner, _dot, prop = path.rpartition(".")
            target = obj.path_resolve(owner) if owner else obj
            setattr(target, prop, value)
            obj.keyframe_insert(path, frame=frame)
    for curve in curves_of(obj, data_paths):
        for point in curve.keyframe_points:
            point.interpolation = "CONSTANT"


def curves_of(obj, data_paths):
    data = obj.animation_data
    if data is None or data.action is None:
        return []
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    return [c for c in (bag.fcurves if bag is not None else []) if c.data_path in data_paths]


def remove_curves(obj, predicate):
    data = obj.animation_data
    if data is None or data.action is None:
        return
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    for curve in [c for c in (bag.fcurves if bag is not None else []) if predicate(c.data_path)]:
        bag.fcurves.remove(curve)


def clear_clip(root):
    """A piece's clip keys off: its meshes shown, its Child Of constraints gone, and back on its bone when it is still
    on its character."""
    if CLIP not in root:
        return
    for mesh in meshes_of(root):
        remove_curves(mesh, lambda path: path in HIDE_PATHS)
        mesh.hide_viewport = mesh.hide_render = False
    remove_curves(root, lambda path: path.startswith('constraints["' + CLIP_CONSTRAINT))
    for constraint in [c for c in root.constraints if c.name.startswith(CLIP_CONSTRAINT)]:
        root.constraints.remove(constraint)
    armature = root.parent
    if armature is not None and armature.type == "ARMATURE" and root.get(SOCKET) and root.get(TRANSFORM):
        place_on_bone(root, armature, root[SOCKET], unflat(root[TRANSFORM]))
    del root[CLIP]


def remove_clip(armature, anim):
    """The clip's weapon keys off every piece of the character's that carries them (attached, or let go by Remove
    Character)."""
    for root in [o for o in bpy.data.objects if o.get(CLIP) == anim
                 and (o.parent == armature or o.get(OWNER) == armature.name)]:
        clear_clip(root)
