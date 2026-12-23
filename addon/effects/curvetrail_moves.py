"""The Trail section's moves: the floor-trail notify windows of a character's animations, read from the export.

A move is an animation asset (montage or sequence) whose `Notifies` hold `KuroANSCurveTrailDecal` notify states. Each
one draws a trail on its `AttachSocketName` socket with its `Config` DataAsset from its start for as long as it lasts.
A placed trail keys its modifier's `Emit` from those windows: on at a window's first frame, off one frame after its
last, so the trail stops recording points and fades out. Animations without the notify (jumps, air attacks) are not
moves; a socket without a window of its own keeps `Emit` off.

The moves are the animation JSONs under the character's folder in the export (the folder above its model folders);
nothing here touches Blender data and no game data ships with the addon.
"""

import json
import math
import os

NOTIFY_CLASS = "KuroANSCurveTrailDecal"
ASSET_TYPES = ("AnimMontage", "AnimSequence")
_CACHE = {}


def _link_time(n):
    """The notify's start in the asset's seconds (an animation-linkable element)."""
    method = str(n.get("LinkMethod", "EAnimLinkMethod::Absolute"))
    value = float(n.get("LinkValue", 0.0))
    if method.endswith("Relative"):
        return float(n.get("SegmentBeginTime", 0.0)) + value
    if method.endswith("Proportional"):
        return float(n.get("SegmentBeginTime", 0.0)) + value * float(n.get("SegmentLength", 0.0))
    return value


def _leaf(reference):
    """`Class'Name'` or `.../Name.0` -> `Name`."""
    text = str(reference or "")
    if "'" in text:
        text = text.split("'")[1]
    text = text.rsplit("/", 1)[-1]
    return text.split(".")[0].split(":")[-1]


def read_asset(path):
    """(asset type, [notify]) of one animation JSON, by start time; each notify {start, duration, socket, data_asset,
    data_asset_path}. No notify: (None, [])."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if NOTIFY_CLASS.encode() not in raw:
        return None, []
    objs = json.loads(raw.decode("utf-8"))
    # An animation export is a list of objects; any other JSON in the folder (the folder's notifies file) is not one.
    if not isinstance(objs, list):
        return None, []
    asset = next((o for o in objs if isinstance(o, dict) and o.get("Type") in ASSET_TYPES), None)
    if asset is None:
        return None, []
    states = {o.get("Name"): o for o in objs if isinstance(o, dict) and o.get("Type") == NOTIFY_CLASS}
    out = []
    for n in (asset.get("Properties") or {}).get("Notifies") or []:
        ref = (n.get("NotifyStateClass") or {}).get("ObjectName") or ""
        if NOTIFY_CLASS not in ref or n.get("bEnabled") is False:
            continue
        props = (states.get(ref.rsplit(":", 1)[-1].rstrip("'")) or {}).get("Properties") or {}
        config = props.get("Config") or {}
        out.append({"start": _link_time(n), "duration": float(n.get("Duration", 0.0)),
                    "socket": str(props.get("AttachSocketName") or ""),
                    "data_asset": _leaf(config.get("ObjectName") or config.get("ObjectPath")),
                    "data_asset_path": str(config.get("ObjectPath") or "")})
    out.sort(key=lambda d: (d["start"], d["socket"]))
    return asset.get("Type"), out


def scan(folder):
    """{move name: {path, type, notifies}} for every animation JSON under `folder` with a trail notify. The same asset
    name in two folders keeps both, the folder telling them apart."""
    key = str(folder)
    if key in _CACHE:
        return _CACHE[key]
    moves = {}
    for dirpath, dirnames, filenames in os.walk(key):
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
            if name in moves:
                name = "%s (%s)" % (name, os.path.basename(dirpath))
            moves[name] = {"path": path, "type": kind, "notifies": notifies}
    _CACHE[key] = moves
    return moves


def clear_cache():
    _CACHE.clear()


def data_assets(move):
    return sorted(set(n["data_asset"] for n in move["notifies"]))


def windows(move, data_asset, socket, fps, start_frame=0):
    """[(first frame, last frame)] of the move's notifies of `data_asset` on `socket` (None: every socket), the move's
    time 0 at `start_frame`, rounded half up at `fps`. Windows that touch or overlap are joined, since the trail
    never stops between them."""
    out = []
    for n in move["notifies"]:
        if n["data_asset"] != data_asset or (socket is not None and n["socket"] != socket):
            continue
        a = int(start_frame) + int(math.floor(n["start"] * fps + 0.5))
        b = int(start_frame) + int(math.floor((n["start"] + n["duration"]) * fps + 0.5))
        out.append((a, max(a, b)))
    out.sort()
    joined = []
    for a, b in out:
        if joined and a <= joined[-1][1] + 1:
            joined[-1] = (joined[-1][0], max(joined[-1][1], b))
        else:
            joined.append((a, b))
    return joined


def emit_keys(spans, frame_start):
    """[(frame, on)] for `Emit`: on at each window's first frame, off one frame after its last, and off at the scene's
    start when the first window starts later. No window: off at the scene's start."""
    if not spans:
        return [(int(frame_start), False)]
    keys = [(int(frame_start), False)] if spans[0][0] > frame_start else []
    for a, b in spans:
        keys += [(a, True), (b + 1, False)]
    return keys
