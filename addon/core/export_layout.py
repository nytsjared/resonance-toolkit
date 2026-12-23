"""Where the FModel fork writes its own files. Only this layout is read:

| What | Place |
|---|---|
| clip notifies | `<clip folder>/WW_Notifies.json` (that folder's clips only) |
| blueprint attachments | `<blueprint folder>/<BP>.ww_attachments.json`, listed in the index |
| blueprint cues | `<blueprint folder>/<BP>.ww_cues.json`, listed in the index |
| cue-id runs (no blueprint) | `Client/Content/Aki/WW_Cues/<ids>.ww_cues.json` |
| run manifests | `<root>/WW_Logs/manifest_<tag>.json` (the add-on reads none) |

An export written by an older version of the fork kept these in the export's top folder (`notifies.json`,
`attachments_<BP>.json`, `cues_<BP>.json`, `cues_<ids>.json`). Those files are not read: `old_layout` notices them, and
`OLD_LAYOUT_HINT` tells the user to export again. A path a saved scene stored under an old name is
still found again in the new layout by its blueprint (`relocate_cues`).

The index is `Client/Content/Aki/WW_Blueprints.json`, format `wuwa.blueprints` v1:
`{"blueprints": {"<bp package>": {"attachments", "cues", "body_mesh", "body_folder", "updated"}}}`, paths relative to
the export root. A blueprint is named by its tag, the blueprint's leaf (`BP_Lupa`), in both layouts.

The notifies' parsing stays in `animation/notifies.py`; this module only says where the files are.
"""

import os
import time
from pathlib import Path
from typing import NamedTuple

from . import json_read

# notifies
NOTIFIES_FOLDER_FILE = "WW_Notifies.json"
NOTIFIES_ROOT_FILE = "notifies.json"
# blueprint files
INDEX = "Client/Content/Aki/WW_Blueprints.json"
INDEX_FORMAT, INDEX_VERSION = "wuwa.blueprints", 1
ATTACHMENTS_SUFFIX, CUES_SUFFIX = ".ww_attachments.json", ".ww_cues.json"
ROOT_ATTACHMENTS, ROOT_CUES = "attachments_", "cues_"     # the old layout's names: recognised, never read
OLD_LAYOUT_HINT = ("this export keeps the effect files in the old layout, in its top folder (notifies.json, "
                   "attachments_*.json, cues_*.json), which this add-on no longer reads: export the character "
                   "again with the current Resonance Toolkit: Studio")
CUE_FOLDER = "Client/Content/Aki/WW_Cues"
LOGS = "WW_Logs"
CLIENT = "Client"
GAME_ROOT, PACKAGE_ROOT = "/Game/Aki/", "Client/Content/Aki/"


class Blueprint(NamedTuple):
    tag: str                 # `BP_Lupa`
    blueprint: str           # `Client/Content/Aki/.../BP_Lupa`
    attachments: Path        # or None
    cues: Path               # or None
    body_folder: str         # lower case, '' when the index does not say (parse the attachments file)
    source: str              # "index" or "root"


def package(ref):
    """`Client/Content/Aki/x` from `/Game/Aki/x.x`, `Client/Content/Aki/x.N` or `Class'...'`."""
    text = str(ref or "")
    if "'" in text:
        text = text.split("'")[-2] if text.count("'") >= 2 else text.replace("'", "")
    slash, dot = text.rfind("/"), text.rfind(".")
    if dot > slash:
        text = text[:dot]
    if text.startswith(GAME_ROOT):
        text = PACKAGE_ROOT + text[len(GAME_ROOT):]
    return text.strip("/")


def leaf(ref):
    return package(ref).rsplit("/", 1)[-1]


def tag_of(path):
    """The blueprint (or cue-id run) a blueprint file belongs to, from its name in either layout."""
    name = Path(path).name
    for suffix in (ATTACHMENTS_SUFFIX, CUES_SUFFIX):
        if name.lower().endswith(suffix):
            return name[:-len(suffix)]
    stem = Path(path).stem
    for prefix in (ROOT_ATTACHMENTS, ROOT_CUES):
        if stem.lower().startswith(prefix):
            return stem[len(prefix):]
    return stem


# ---------------------------------------------------------------------- notifies

def notifies_folder_file(root, key):
    """`<root>/<clip folder>/WW_Notifies.json` for clip package `key` (`Client/Content/Aki/.../Hold01`), or None."""
    key = package(key)
    if root is None or "/" not in key:
        return None
    return Path(root).joinpath(*key.split("/")[:-1]) / NOTIFIES_FOLDER_FILE


def old_layout(root):
    """True when the export's top folder holds the old layout's files (`notifies.json`, `attachments_*.json`,
    `cues_*.json`; not the latest-run copy `cues.json`). They are not read; the user should export again."""
    if root is None:
        return False
    root = Path(root)
    try:
        if (root / NOTIFIES_ROOT_FILE).is_file() or any(True for _ in root.glob(ROOT_ATTACHMENTS + "*.json")):
            return True
        return any(p.name.lower() != "cues.json" for p in root.glob(ROOT_CUES + "*.json"))
    except OSError:
        return False


_walks = {}
WALK_SECONDS = 2.0      # an enum callback asks on every redraw; the folder walk is reused that long


def notifies_files(root, under=None):
    """Every `WW_Notifies.json` below `under` (default: the export's `Client` folder), sorted. A walk is reused for
    `WALK_SECONDS` (the catalog's enum asks on every redraw)."""
    if root is None:
        return []
    top = Path(under) if under is not None else Path(root) / CLIENT
    key = str(top).lower()
    hit = _walks.get(key)
    if hit is not None and time.monotonic() - hit[0] < WALK_SECONDS:
        return hit[1]
    found = []
    if top.is_dir():
        for folder, _dirs, files in os.walk(top):
            if NOTIFIES_FOLDER_FILE in files:
                found.append(Path(folder) / NOTIFIES_FOLDER_FILE)
    found.sort(key=lambda p: str(p).lower())
    if len(_walks) > 32:
        _walks.clear()
    _walks[key] = (time.monotonic(), found)
    return found


def any_notifies(root, under=None):
    """Is there any `WW_Notifies.json` below `under`?"""
    return bool(notifies_files(root, under))


# ---------------------------------------------------------------------- blueprint files

def index(root):
    """{blueprint package: entry} of `WW_Blueprints.json`, {} without it or in another format."""
    if root is None:
        return {}
    data = json_read.load(Path(root) / INDEX)
    if not isinstance(data, dict) or data.get("format") != INDEX_FORMAT or data.get("version") != INDEX_VERSION:
        return {}
    found = data.get("blueprints")
    return {k: v for k, v in found.items() if isinstance(v, dict)} if isinstance(found, dict) else {}


def _under(root, relative):
    return Path(root).joinpath(*str(relative).replace("\\", "/").split("/")) if relative else None


def _existing(path):
    return path if path is not None and path.is_file() else None


def _folder_of(entry):
    folder = entry.get("body_folder")
    if not folder and entry.get("body_mesh"):
        folder = package(entry["body_mesh"]).rsplit("/", 1)[0]
    return package(folder).lower() if folder else ""


def blueprints(root):
    """[Blueprint] of the index whose files exist."""
    if root is None:
        return []
    root = Path(root)
    found = []
    for blueprint, entry in sorted(index(root).items()):
        attachments = _existing(_under(root, entry.get("attachments")))
        cues = _existing(_under(root, entry.get("cues")))
        if attachments is None and cues is None:
            continue
        found.append(Blueprint(leaf(blueprint), package(blueprint), attachments, cues, _folder_of(entry), "index"))
    return found


def attachments_files(root):
    """[(tag, path)] of every blueprint's attachments file, either layout."""
    return [(b.tag, b.attachments) for b in blueprints(root) if b.attachments is not None]


def find(root, blueprint):
    """The Blueprint of a blueprint package or tag (`BP_Lupa`), or None."""
    if root is None or not blueprint:
        return None
    wanted, tag = package(blueprint).lower(), leaf(blueprint).lower()
    found = blueprints(root)
    return next((b for b in found if b.blueprint and b.blueprint.lower() == wanted), None) or \
        next((b for b in found if b.tag.lower() == tag), None)


def attachments_of(root, blueprint):
    """The attachments file of a blueprint (package or tag), from the index; None when there is none."""
    found = find(root, blueprint)
    return found.attachments if found is not None else None


def cues_beside(root, attachments_path):
    """The cues file that goes with an attachments file: beside it (`<BP>.ww_cues.json`), else the index's; None
    when there is none."""
    if attachments_path is None:
        return None
    path, tag = Path(attachments_path), tag_of(attachments_path)
    if path.name.lower().endswith(ATTACHMENTS_SUFFIX):
        sibling = _existing(path.with_name(tag + CUES_SUFFIX))
        if sibling is not None:
            return sibling
    entry = find(root, tag)
    return entry.cues if entry is not None else None


def cue_run_file(root, ids):
    """The cues file of a cue-id run (`1102`, or a weapon's id): `WW_Cues/<ids>.ww_cues.json`; None when there is
    none."""
    if root is None or not ids:
        return None
    return _existing(_under(root, CUE_FOLDER) / (str(ids) + CUES_SUFFIX))


def cues_files(root):
    """[(tag, path)] of every cues file: the blueprints', then the cue-id runs' in `WW_Cues`."""
    if root is None:
        return []
    found = [(b.tag, b.cues) for b in blueprints(root) if b.cues is not None]
    tags = {t.lower() for t, _p in found}
    runs = _under(root, CUE_FOLDER)
    for path in sorted(runs.glob("*" + CUES_SUFFIX)) if runs.is_dir() else []:
        if tag_of(path).lower() not in tags:
            tags.add(tag_of(path).lower())
            found.append((tag_of(path), path))
    return found


def relocate_cues(root, stored):
    """A cues file path a saved scene stored, when it is gone (stored in the old layout, or the export moved): the
    same blueprint's or run's file in the current layout, or None. A path that still exists is returned as it is."""
    if not stored:
        return None
    path = Path(stored)
    if path.is_file():
        return path
    if root is None:
        return None
    tag = tag_of(path)
    entry = find(root, tag)
    if entry is not None and entry.cues is not None:
        return entry.cues
    return cue_run_file(root, tag)


def manifest(root, tag):
    """A run's manifest: `WW_Logs/manifest_<tag>.json`; None when there is none."""
    if root is None:
        return None
    return _existing(Path(root) / LOGS / ("manifest_%s.json" % tag))
