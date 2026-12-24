"""The bullets an animation's notifies spawn.

A skill-event notify (`TsAnimNotifyReSkillEvent_C`, its bullet id) or a skill-behavior notify
(`TsAnimNotifySkillBehavior_C`, an action's `Bullets` list) spawns bullets: rows of the character's
`Data/DT_ReBulletDataMain*.json`. Each row brings, as notify effects placed like any other:

* **its effect** (`子弹特效DA`): from the notify's time, at the character (spawn base `EPositionStandard` 0, the attacker,
  assumed) with the row's spawn offset (`出生位置偏移`, cm) and rotation, not attached (the bullet is left where it
  spawns), stopped after the bullet's duration (`持续时间`) and hidden after the group's end phase (`EndTime`). Daniya's
  sky (1211100001, 14 s) so stops at 14 s and its effect fog with it.
* **its hit effects** (`命中特效DA`): on the character as the target (an assumption: the data does not say whom a bullet
  hits), at its origin, from the bullet's spawn time for one pass of the group's lifetime (`StartTime` + `LoopTime` +
  `EndTime`). Younuo's healing bullet 1410900900, for one, brings `DA_Fx_Group_Zhiliao2` (the ring
  `MI_Add_Ring_20011`).

Reported, not modelled: another spawn base, a random spawn spread, movement (speed or curve), the follow type, a count
above one (one placed), child bullets, a skill behavior's conditions, a row missing from the table.
"""

import functools
from pathlib import Path

from ..core import json_read
from ..effects import effect_sources

SKILL_EVENT = "TsAnimNotifyReSkillEvent_C"
SKILL_BEHAVIOR = "TsAnimNotifySkillBehavior_C"
CLASSES = (SKILL_EVENT, SKILL_BEHAVIOR)
TABLE = "DT_ReBulletDataMain"
ROLE_FOLDER = ("Client", "Content", "Aki", "Character", "Role")
BULLET_NAME = "子弹数据名"          # a skill event's bullet id
BULLETS = "Bullets_"                # a skill behavior action's list
ROW_NAME, COUNT = "bulletRowName_", "bulletCount_"
CONDITIONS = "SkillBehaviorConditionGroup_"
# Row sections and fields (key prefixes; the keys carry generated suffixes).
BASIC, MOVE, LOOK, CHILDREN = "基础设置", "移动设置", "表现效果设置", \
    "子子弹设置"
DURATION = "持续时间"               # s
SPAWN_BASE = "出生位置基准"
SPAWN_OFFSET = "出生位置偏移"       # cm, the attacker's frame
SPAWN_RANDOM = "出生位置随机"
ROTATION = "初始旋转"
EFFECT = "子弹特效DA_"              # not `子弹特效DA参数`
HIT = "命中特效DA_"
SPEED, SPEED_CURVE = "移动速度_", "移动速度曲线"
FOLLOW = "子弹跟随类型"
ATTACKER = "EPositionStandard::NewEnumerator0"


def section(row, prefix):
    return next((v for k, v in row.items() if k.startswith(prefix) and isinstance(v, dict)), {})


def field(holder, prefix):
    return next((v for k, v in holder.items() if k.startswith(prefix)), None)


def ids_of(notify):
    """[(bullet id, count)] the notify spawns, and whether a skill behavior has conditions."""
    properties = notify.get("properties") or {}
    if notify.get("class") == SKILL_EVENT:
        found = properties.get(BULLET_NAME)
        return ([(str(found), 1)] if found else []), False
    found, conditional = [], False

    def walk(value):
        nonlocal conditional
        if isinstance(value, dict):
            for key, item in value.items():
                if key.startswith(CONDITIONS) and item:
                    conditional = True
                if key.startswith(BULLETS) and isinstance(item, list):
                    for entry in item:
                        name = field(entry, ROW_NAME) if isinstance(entry, dict) else None
                        if name and str(name) not in ("", "None"):
                            count = field(entry, COUNT)
                            found.append((str(name), int(count) if isinstance(count, (int, float)) else 1))
                else:
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(properties)
    return found, conditional


def table_files(character):
    """The bullet table files of a character's folder: those in `Data` first, then those of the game modes' folders
    beside it (`RougeData`, `Data_RoleTower`)."""
    if not character.is_dir():
        return []
    folders = [f for f in character.iterdir() if f.is_dir() and "data" in f.name.lower()]
    folders.sort(key=lambda f: (f.name.lower() != "data", f.name.lower()))
    return [path for folder in folders for path in sorted(folder.rglob(TABLE + "*.json"))]


def stamped(files):
    return tuple((str(p), p.stat().st_mtime) for p in files)


@functools.lru_cache(maxsize=16)
def _rows(files):
    rows = {}
    for path, _time in files:
        data = json_read.load(Path(path))
        found = data[0].get("Rows") if isinstance(data, list) and data and isinstance(data[0], dict) else None
        for key, row in (found or {}).items():
            rows.setdefault(str(key), row)
    return rows


def table(root, animation_key):
    """{bullet id: row} of the character the animation belongs to: the nearest folder above the animation's with bullet
    tables, since clips also lie deeper (`<character>/CommonAnim/AimAttack/AimShot_Attack`)."""
    if root is None or animation_key.count("/") < 2:
        return {}
    parts = animation_key.split("/")
    for count in range(len(parts) - 2, 4, -1):
        found = table_files(Path(root).joinpath(*parts[:count]))
        if found:
            return _rows(stamped(found))
    return {}


@functools.lru_cache(maxsize=256)
def _file_with(files, bullet):
    """The file that has a row named `bullet`, looked for in the text, since reading every table takes long."""
    name = ('"%s":' % bullet).encode()
    return next((entry for entry in files if name in Path(entry[0]).read_bytes()), None)


def row_elsewhere(root, bullet):
    """A row of another playable character's tables, or None: a character with a second form uses that form's rows."""
    roles = Path(root).joinpath(*ROLE_FOLDER)
    files = [path for character in sorted(roles.glob("*/*")) for path in table_files(character)]
    found = _file_with(stamped(files), bullet)
    return _rows((found,)).get(bullet) if found else None


def group_times(root, package):
    """(StartTime, LoopTime, EndTime) of an effect group, each None when absent."""
    data = effect_sources.load_package(root, package) or []
    properties = (data[0].get("Properties") or {}) if data and isinstance(data[0], dict) else {}
    return tuple(float(properties[k]) if isinstance(properties.get(k), (int, float)) else None
                 for k in ("StartTime", "LoopTime", "EndTime"))


def vector(value, keys):
    return [float(value.get(k, 0.0)) for k in keys] if isinstance(value, dict) else None


def notifies_for(root, animation_key, notify, rate):
    """(the effect notifies the bullets bring, [report lines]); ([], []) for a notify that spawns none."""
    found, conditional = ids_of(notify)
    if not found:
        return [], []
    rows = table(root, animation_key)
    made, lines = [], []
    for number, (bullet, count) in enumerate(found):
        row = rows.get(bullet) or row_elsewhere(root, bullet)
        if row is None:
            lines.append("bullet %s: no row in %s, not placed" % (bullet, TABLE))
            continue
        basic, move, look = section(row, BASIC), section(row, MOVE), section(row, LOOK)
        notes = []
        duration = field(basic, DURATION)
        duration = float(duration) if isinstance(duration, (int, float)) else None
        base = field(basic, SPAWN_BASE)
        if base not in (None, ATTACKER):
            notes.append("spawn base %s not modelled, placed at the character" % str(base).rsplit("::", 1)[-1])
        spread = vector(field(basic, SPAWN_RANDOM), "XYZ")
        if spread and any(abs(v) > 1e-6 for v in spread):
            notes.append("spawn spread %s cm not modelled" % [round(v, 1) for v in spread])
        speed = field(move, SPEED)
        if (isinstance(speed, (int, float)) and abs(speed) > 1e-6) or field(move, SPEED_CURVE):
            notes.append("moves (speed %s), placed where it spawns" % speed)
        follow = field(move, FOLLOW)
        if follow:
            notes.append("follow type %s not modelled, left where it spawns" % str(follow).rsplit("::", 1)[-1])
        if count > 1:
            notes.append("count %d, one placed" % count)
        if field(row, CHILDREN):
            notes.append("child bullets not followed")
        if conditional:
            notes.append("the skill behavior has conditions")
        offset = vector(field(basic, SPAWN_OFFSET), "XYZ")
        rotation = vector(field(basic, ROTATION), ("Pitch", "Yaw", "Roll"))
        common = dict(notify, kind="effect", bullet=bullet)
        common.pop("link", None)
        group = effect_sources.norm(field(look, EFFECT)) if field(look, EFFECT) else None
        group = group if group and not group.endswith("/None") and group != "None" else None
        parts = []
        if group:
            start, _loop, end = group_times(root, group)
            on = notify.get("frame") or 0.0
            effect = {"group": group, "socket": None, "attachToSocket": False, "location": offset,
                      "rotation": rotation, "scale": None, "timing": None, "conditional": conditional,
                      "shortName": "B%s_%s" % (bullet, effect_sources.leaf(group))}
            if duration is not None and duration > 0:
                stop = on + duration * rate
                made.append(dict(common, index="%s.b%d" % (notify.get("index"), number), effect=effect, state=True,
                                 stopFrame=stop, endFrame=stop + (end or 0.0) * rate))
                parts.append("%s for %.2f s%s" % (effect_sources.leaf(group), duration,
                                                  " + its %.2f s end" % end if end else ""))
            else:
                made.append(dict(common, index="%s.b%d" % (notify.get("index"), number), effect=effect, state=False,
                                 endFrame=None))
                parts.append("%s (duration %s: to the end of the clip)" % (effect_sources.leaf(group), duration))
        for hit_number, hit in enumerate(field(look, HIT) or []):
            hit_group = effect_sources.norm((hit or {}).get("Value")) if isinstance(hit, dict) else None
            if not hit_group or hit_group.endswith("/None"):
                continue
            start, loop, end = group_times(root, hit_group)
            lifetime = sum(v for v in (start, loop, end) if v)
            effect = {"group": hit_group, "socket": None, "attachToSocket": False, "location": None,
                      "rotation": None, "scale": None, "conditional": conditional,
                      "timing": {"loops": False, "lifetime": lifetime} if lifetime else None,
                      "shortName": "H%s_%s" % (bullet, effect_sources.leaf(hit_group))}
            made.append(dict(common, index="%s.h%d%d" % (notify.get("index"), number, hit_number), effect=effect,
                             state=False, endFrame=None))
            parts.append("hit effect %s on the character (the assumed target) for %.2f s"
                         % (effect_sources.leaf(hit_group), lifetime))
        if not parts:
            parts.append("no effect")
        lines.append("bullet %s: %s%s%s" % (
            bullet, ", ".join(parts), " at %s cm" % [round(v, 1) for v in offset] if offset and any(offset) else "",
            ("; " + "; ".join(notes)) if notes else ""))
    return made, lines
