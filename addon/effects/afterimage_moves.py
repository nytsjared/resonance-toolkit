"""The Afterimage section's moves: per-move spawn schedules read from the user's own export at run time.

A move is an animation asset (montage `AM_*`, or a sequence) whose `Notifies` hold one or more `AnimNotifyStateGhost_C`
notify states. Each notify spawns copies from its start for as long as it lasts (the game's `K2_NotifyBegin` starts
the ghost effect, `K2_NotifyEnd` stops it), one every 1 / SpawnRate seconds (the game's ghost script:
`1 / max(SpawnRate, 1e-6)` when UseSpawnRate, else SpawnInterval). A property at its class default is not written in
the montage JSON, so a missing key means the default of `Default__AnimNotifyStateGhost_C` (`DEFAULTS`).

Spawn frames of a move: anchor + floor((notify start + k / SpawnRate) x fps + 0.5) for every notify of the move and
every k >= 0 with k / SpawnRate < the notify's duration, sorted, a frame taken once (a rate above the frame rate
spawns one copy per frame: the game spawns at most one per tick). The anchor is the frame at which the move starts
(montage time 0). `Name#n` is the n-th ghost notify alone (1-based, by start time) of a move that has several.

Nothing here touches Blender data and no game data ships with the addon: the moves are read from the export folder.
"""

import json
import math
import os

GHOST_CLASS = "AnimNotifyStateGhost_C"
ASSET_TYPES = ("AnimMontage", "AnimSequence")
# Default__AnimNotifyStateGhost_C (TypeScript/Game/Render/Effect/AnimNotify/AnimNotifyStateGhost.json).
DEFAULTS = {"SpawnRate": 20.0, "GhostLifeTime": 0.25, "UseSpawnRate": True, "SpawnInterval": -1.0,
            "UseBaseColorTex": False}
_CACHE = {}


def _link_time(n):
    """The notify's start in montage seconds (FAnimLinkableElement)."""
    method = str(n.get("LinkMethod", "EAnimLinkMethod::Absolute"))
    value = float(n.get("LinkValue", 0.0))
    if method.endswith("Relative"):
        return float(n.get("SegmentBeginTime", 0.0)) + value
    if method.endswith("Proportional"):
        return float(n.get("SegmentBeginTime", 0.0)) + value * float(n.get("SegmentLength", 0.0))
    return value


def interval_of(values):
    """Seconds between copies; None = the notify never spawns (UseSpawnRate off and SpawnInterval < 0)."""
    if values["UseSpawnRate"]:
        return 1.0 / max(float(values["SpawnRate"]), 1e-6)
    iv = float(values["SpawnInterval"])
    return None if iv < 0.0 else iv


def read_asset(path):
    """[notify] of one animation JSON, by start time; each {start, window, rate, interval, lifetime, data_asset,
    use_base_color_tex, current_time_length, explicit (keys written in the JSON)}. [] when it has no ghost notify."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if GHOST_CLASS.encode() not in raw:
        return None, []
    objs = json.loads(raw.decode("utf-8"))
    # An animation export is a list of objects; any other JSON in the folder (the folder's notifies file) is not one.
    if not isinstance(objs, list):
        return None, []
    asset = next((o for o in objs if isinstance(o, dict) and o.get("Type") in ASSET_TYPES), None)
    if asset is None:
        return None, []
    ghosts = {o.get("Name"): o for o in objs if isinstance(o, dict) and o.get("Type") == GHOST_CLASS}
    out = []
    for n in (asset.get("Properties") or {}).get("Notifies") or []:
        ref = (n.get("NotifyStateClass") or {}).get("ObjectName") or ""
        if GHOST_CLASS not in ref or n.get("bEnabled") is False:
            continue
        props = (ghosts.get(ref.rsplit(":", 1)[-1].rstrip("'")) or {}).get("Properties") or {}
        values = {k: props.get(k, v) for k, v in DEFAULTS.items()}
        da = ((props.get("EffectDataAssetRef") or {}).get("AssetPathName") or "").rsplit(".", 1)[-1]
        out.append({"start": _link_time(n), "window": float(n.get("Duration", 0.0)),
                    "rate": float(values["SpawnRate"]), "interval": interval_of(values),
                    "lifetime": float(values["GhostLifeTime"]), "data_asset": da,
                    "use_base_color_tex": bool(values["UseBaseColorTex"]),
                    "current_time_length": props.get("CurrentTimeLength"),
                    "explicit": sorted(k for k in DEFAULTS if k in props)})
    out.sort(key=lambda d: d["start"])
    return asset.get("Type"), out


def scan(content_root, folders):
    """{move name: {path, type, notifies}} for every animation JSON under content_root/folder (folders relative, '/'
    separated). A move with several ghost notifies is listed whole and as `Name#n` per notify."""
    key = (str(content_root), tuple(folders))
    if key in _CACHE:
        return _CACHE[key]
    moves = {}
    for folder in folders:
        top = os.path.join(str(content_root), *folder.split("/"))
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames.sort()
            for fn in sorted(filenames):
                if not fn.endswith(".json"):
                    continue
                path = os.path.join(dirpath, fn)
                try:
                    kind, notifies = read_asset(path)
                except (OSError, ValueError):
                    continue
                if not notifies:
                    continue
                name = fn[:-5]
                if name in moves:      # the same asset name in two folders: keep both, the folder tells them apart
                    name = "%s (%s)" % (name, os.path.basename(dirpath))
                moves[name] = {"path": path, "type": kind, "notifies": notifies}
                if len(notifies) > 1:
                    for i, n in enumerate(notifies):
                        moves["%s#%d" % (name, i + 1)] = {"path": path, "type": kind, "notifies": [n]}
    _CACHE[key] = moves
    return moves


def clear_cache():
    _CACHE.clear()


def spawn_times(notifies, fps=None):
    """Seconds from the move's start of every copy, sorted (notifies chained by their own starts). With `fps`, an
    interval below one frame steps one frame up to the finer step's last copy, then adds that copy: the same frames,
    and the step cap no longer cuts the window short."""
    times = []
    for n in notifies:
        iv = n["interval"]
        if iv is None:
            continue
        if iv <= 0.0:
            iv = 1e-9          # SpawnInterval 0: every tick; the frame rounding below keeps one per frame
        end = n["window"]
        if fps and iv < 1.0 / fps:
            if end <= 0.0:
                continue
            last = int(math.ceil(end / iv)) - 1     # the finer step's last copy
            while (last + 1) * iv < end:
                last += 1
            while last > 0 and last * iv >= end:
                last -= 1
            times.append(n["start"] + last * iv)
            end = last * iv
            iv = 1.0 / fps
        k = 0
        while k * iv < end:
            times.append(n["start"] + k * iv)
            k += 1
            if k > 100000:
                break
    return sorted(times)


def spawn_frames(anchor_frame, notifies, fps):
    """The move's spawn frames: anchor + the copies' times at fps, rounded half up, each frame once, sorted."""
    frames = []
    for t in spawn_times(notifies, fps):
        f = int(anchor_frame) + int(math.floor(t * fps + 0.5))
        if not frames or frames[-1] != f:
            frames.append(f)
    return frames


def data_assets(move):
    return sorted(set(n["data_asset"] for n in move["notifies"]))


def lifetime(notifies, fps):
    """(GhostLifeTime, notify # it comes from, mixed): the notify that spawns the most copies (ties: the earlier). The
    Carlotta modifier has one Curve Time Scale, so a move whose notifies differ in GhostLifeTime (mixed) uses that one
    for every copy; a per-copy life would need an attribute and a group change."""
    best = max(range(len(notifies)), key=lambda i: (len(spawn_frames(0, [notifies[i]], fps)), -i))
    return notifies[best]["lifetime"], best + 1, len(set(n["lifetime"] for n in notifies)) > 1


def table(moves, fps=60.0):
    """Rows for a report: (name, notify #, start s, window s, SpawnRate, GhostLifeTime, DataAsset, copies, path)."""
    rows = []
    for name in sorted(moves):
        if "#" in name:
            continue
        mv = moves[name]
        for i, n in enumerate(mv["notifies"]):
            rows.append((name, i + 1, n["start"], n["window"], n["rate"], n["lifetime"], n["data_asset"],
                         len(spawn_frames(0, [n], fps)), mv["path"]))
    return rows
