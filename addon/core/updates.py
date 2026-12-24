"""New versions of the add-on: look for one, download it, check it, and have Blender's own installer put it in place.

Every release of the add-on carries a small list (`INDEX`) with the newest version, its download address, size and
checksum: the same list Blender reads for an extension repository.

- `begin_check` and `begin_update` start a download in a thread (`Fetch`), which never touches Blender's data. The
  timer `tick` reads how far it is, and does the rest.
- The installer removes the add-on's modules and loads the new ones, so it can't run inside one of the add-on's own
  operators. `install` therefore runs from a timer of its own, after the button has ended.
- The installer answers "finished" when it failed, too. The version on disk decides: before the installation the
  versions are written to the add-on's user folder, and whichever version is loaded afterwards reads them (`settle`).

What the panels show is in `state`. Nothing goes online while Blender's online access is off.
"""

import functools
import hashlib
import io
import json
import os
import sys
import threading
import time
import tomllib
import traceback
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import bpy

from . import package

ADDON = __package__.rpartition(".")[0]      # "bl_ext.<repository>.ww_setup" when it is installed as an extension
PACKAGE_ID = "ww_setup"
RELEASES = "https://github.com/nytsjared/resonance-toolkit/releases/"
INDEX = RELEASES + "latest/download/index.json"

TIMEOUT = 15                                # seconds without an answer
INDEX_LIMIT, ZIP_LIMIT = 1 << 20, 300 << 20     # bytes; more than this is not ours
CHUNK = 1 << 16
TICK = 0.1
DAY = 24 * 60 * 60
AFTER_START = 15.0                          # the daily check waits this long after Blender starts
FOLDER, MEMORY = "update", "state.json"     # in the add-on's user folder, which updates leave alone

NO_CONNECTION = ("No connection to GitHub", "Try again later")
NO_LIST = ("No update information found", "Try again later")
DAMAGED = ("The download was damaged", "Nothing was changed")
LINKED = ("This copy is a linked folder", "Update it at its source")
NOT_OURS = ("Blender can't update this copy", "Install the new version by hand")

# phase: "" (not checked), "checking", "current", "available", "blender" (the new version needs another Blender),
# "downloading", "installing", "updated" (restart Blender) or "failed" (`lines` say why, `retry` what to do again:
# "check" or "update").
state = {"phase": "", "lines": (), "found": None, "progress": 0.0, "hidden": "", "version": "", "quiet": False,
         "retry": "check"}
_running = {"fetch": None}
_place = {"checked": False, "lines": ()}


class Problem(Exception):
    """Something the user is told, in short lines."""

    def __init__(self, *lines):
        super().__init__(". ".join(lines))
        self.lines = lines


# ---------------------------------------------------------------------- the download

class Fetch(threading.Thread):
    """One download, kept in memory until it is checked. `tick` reads its progress and its end."""

    def __init__(self, address, limit):
        super().__init__(daemon=True)
        self.address, self.limit = address, limit
        self.agent = "Blender/%d.%d.%d" % bpy.app.version
        self.size, self.data, self.problem, self.stop = 0, b"", None, False

    def run(self):
        try:
            self.read()
        except Problem as problem:
            self.problem = problem
        except urllib.error.HTTPError as error:
            self.problem = Problem(*(NO_LIST if error.code == 404 else NO_CONNECTION))
        except Exception as error:
            print("%sthe download failed: %s" % (package.LOG, error))
            self.problem = Problem(*NO_CONNECTION)

    def read(self):
        request = urllib.request.Request(self.address, headers={"User-Agent": self.agent})
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            if self.address.startswith("https:") and not answer.geturl().startswith("https:"):
                raise Problem("The address was not a safe one", "Nothing was changed")
            self.data = b"".join(self.chunks(answer))

    def chunks(self, answer):
        while not self.stop:
            chunk = answer.read(CHUNK)
            if not chunk:
                return
            self.size += len(chunk)
            if self.size > self.limit:
                raise Problem(*DAMAGED)
            yield chunk


# ---------------------------------------------------------------------- what was found

def read_index(data):
    """The newest version in the release's list: {version, address, size, hash, blender_min, blender_max}."""
    try:
        entry = next(e for e in json.loads(data)["data"] if e["id"] == PACKAGE_ID)
        found = {"version": str(entry["version"]), "address": str(entry["archive_url"]),
                 "size": int(entry["archive_size"]), "hash": str(entry["archive_hash"]),
                 "blender_min": str(entry.get("blender_version_min") or ""),
                 "blender_max": str(entry.get("blender_version_max") or "")}
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
        raise Problem(*NO_LIST) from None
    if not usable(found):
        raise Problem(*NO_LIST)
    return found


def usable(found):
    """Whether an entry is complete and its download is one of the add-on's own releases."""
    try:
        return (package.parse(found["version"]) is not None
                and found["address"].startswith(RELEASES + "download/") and ".." not in found["address"]
                and found["hash"].startswith("sha256:") and 0 < found["size"] <= ZIP_LIMIT)
    except (KeyError, TypeError, AttributeError):
        return False


def newer(found):
    here = package.parse(state["version"])
    return here is not None and package.parse(found["version"]) > here


def other_blender(found):
    """The Blender version the new version needs, as text, or "" when it runs in this one."""
    least, limit = package.parse(found.get("blender_min")), package.parse(found.get("blender_max"))
    if least is not None and tuple(bpy.app.version) < least:
        return "Blender %d.%d" % least[:2]
    if limit is not None and tuple(bpy.app.version) >= limit:
        return "a Blender before %d.%d" % limit[:2]
    return ""


def take(found):
    """Show what the check found."""
    state["found"] = found if newer(found) else None
    if state["found"] is None:
        state["phase"] = "current"
    else:
        state["phase"] = "blender" if other_blender(found) else "available"


def verify(data, found):
    """Raise when the downloaded zip is not exactly the announced version."""
    if len(data) != found["size"] or "sha256:" + hashlib.sha256(data).hexdigest() != found["hash"]:
        raise Problem(*DAMAGED)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            manifest = tomllib.loads(archive.read("blender_manifest.toml").decode("utf-8"))
    except (ValueError, KeyError, zipfile.BadZipFile):
        raise Problem(*DAMAGED) from None
    if manifest.get("id") != PACKAGE_ID or manifest.get("version") != found["version"]:
        raise Problem(*DAMAGED)


def release_page(found):
    return RELEASES + "tag/v" + found["version"]


# ---------------------------------------------------------------------- may it run

def repository():
    """The Blender repository the add-on is installed in, or None."""
    parts = ADDON.split(".")
    if len(parts) != 3 or parts[0] != "bl_ext":
        return None
    return next((r for r in bpy.context.preferences.extensions.repos if r.module == parts[1]), None)


def place_problem():
    """Why this copy can't be updated by Blender, as lines, or (). Looked up once.

    The installer puts a plain copy in place of a linked folder, which would cut a working copy off from Blender.
    """
    if not _place["checked"]:
        found = repository()
        if found is None or getattr(found, "source", "USER") == "SYSTEM":
            lines = NOT_OURS
        else:
            folder = Path(found.directory) / PACKAGE_ID
            linked = os.path.islink(folder) or os.path.isjunction(folder) or (folder / ".git").exists()
            lines = LINKED if linked else ()
        _place.update(checked=True, lines=lines)
    return _place["lines"]


def working():
    return state["phase"] in ("checking", "downloading", "installing")


# ---------------------------------------------------------------------- the memory between versions and sessions

def user_folder(create=False):
    try:
        folder = Path(bpy.utils.extension_path_user(ADDON, path=FOLDER, create=create))
    except (ValueError, OSError):           # not installed as an extension
        return None
    return folder


def recall():
    folder = user_folder()
    try:
        kept = json.loads((folder / MEMORY).read_text(encoding="utf-8")) if folder is not None else {}
    except (OSError, ValueError):
        kept = {}
    return kept if isinstance(kept, dict) else {}


def remember(**changes):
    folder = user_folder(create=True)
    if folder is None:
        return
    kept = {**recall(), **changes}
    try:
        (folder / MEMORY).write_text(json.dumps({k: v for k, v in kept.items() if v is not None}, indent=1),
                                     encoding="utf-8")
    except OSError as error:
        print("%sthe update's notes could not be saved: %s" % (package.LOG, error))


def clear_downloads():
    folder = user_folder()
    for path in (folder.glob("*.zip") if folder is not None and folder.is_dir() else ()):
        try:
            path.unlink()
        except OSError:
            pass


def settle():
    """Say how the installation ended. Runs in whichever version is loaded after it."""
    kept = recall()
    trying = kept.get("updating")
    if isinstance(trying, dict) and trying.get("process") == os.getpid():
        done = package.addon_version() == trying.get("to")
        remember(updating=None, updated={"to": trying.get("to"), "process": os.getpid()} if done else None)
        state["phase"] = "updated" if done else "failed"
    elif state["phase"] == "installing":
        state["phase"] = "failed"
    if state["phase"] == "failed":
        state["retry"] = "update"
        state["lines"] = ("The add-on's files are in use", "Close other Blender windows",
                          "%s still works" % state["version"])
    clear_downloads()


def load():
    """The state at the start of a session, or right after an update."""
    state.update(phase="", lines=(), found=None, progress=0.0, quiet=False, version=package.addon_version())
    _place["checked"] = False
    kept = recall()
    state["hidden"] = str(kept.get("hidden") or "")
    found, updated = kept.get("found"), kept.get("updated")
    if isinstance(found, dict) and usable(found) and newer(found):
        take(found)
    if isinstance(updated, dict) and updated.get("process") == os.getpid():
        state["phase"] = "updated"
    if kept.get("updating"):
        settle()


# ---------------------------------------------------------------------- the runs

def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type in {"VIEW_3D", "PREFERENCES"}:
                area.tag_redraw()


def start(fetch, phase):
    state.update(phase=phase, lines=(), progress=0.0)
    _running["fetch"] = fetch
    fetch.start()
    if not bpy.app.timers.is_registered(tick):
        bpy.app.timers.register(tick, first_interval=TICK, persistent=True)
    redraw()


def begin_check(quiet=False):
    """Look for a new version. `quiet`: nothing is said when there is no connection (the daily check)."""
    if working() or not bpy.app.online_access:
        return False
    state["quiet"] = quiet
    start(Fetch(INDEX, INDEX_LIMIT), "checking")
    return True


def begin_update():
    """Download the version that was found, then install it."""
    found = state["found"]
    if working() or found is None or other_blender(found) or place_problem() or not bpy.app.online_access:
        return False
    state["quiet"] = False
    start(Fetch(found["address"], found["size"]), "downloading")
    return True


def hide():
    """No notice in the Import panel until there is a newer version than this one."""
    if state["found"] is not None:
        state["hidden"] = state["found"]["version"]
        remember(hidden=state["hidden"])


def cancel():
    if _running["fetch"] is not None and state["phase"] == "downloading":
        _running["fetch"].stop = True


def tick():
    """The timer while a download runs. Returns the seconds to its next call, or None at the end."""
    fetch = _running["fetch"]
    if fetch is None:
        return None
    phase = state["phase"]
    if fetch.is_alive() and not fetch.stop:
        if phase == "downloading":
            state["progress"] = min(fetch.size / state["found"]["size"], 1.0)
            redraw()
        return TICK
    _running["fetch"] = None
    try:
        finish(fetch, phase)
    except Exception as error:
        if not isinstance(error, Problem):
            traceback.print_exc()
            error = Problem("The update stopped", "See the system console")
        state.update(phase="" if state["quiet"] else "failed", lines=error.lines,
                     retry="check" if phase == "checking" else "update")
        if state["quiet"] and state["found"] is not None:
            take(state["found"])
    redraw()
    return None


def finish(fetch, phase):
    """What follows a download: read the list, or check the zip and hand it to the installer."""
    if fetch.stop:
        take(state["found"])
        return
    if fetch.problem is not None:
        raise fetch.problem
    if phase == "checking":
        take(read_index(fetch.data))
        remember(checked=time.time(), found=state["found"])
        return
    found = state["found"]
    verify(fetch.data, found)
    path = user_folder(create=True) / ("resonance_toolkit-%s.zip" % found["version"])
    try:
        path.write_bytes(fetch.data)
    except OSError as error:
        raise Problem("The download could not be saved", error.strerror or str(error)) from None
    state.update(phase="installing", progress=1.0)
    bpy.app.timers.register(functools.partial(install, path, found["version"]), first_interval=0.3, persistent=True)


def install(path, version):
    """Blender's installer: it turns the add-on off, replaces its folder and turns it on again.

    This function outlives the module it is in, so after the installer it only uses what it holds itself and the
    modules loaded by then.
    """
    import addon_utils

    from ..ui import ops_update
    if ops_update.running(bpy.context):     # started during the download
        redraw()
        return 1.0
    addon = ADDON
    remember(updating={"from": state["version"], "to": version, "process": os.getpid()})
    windows = bpy.context.window_manager.windows
    try:
        with bpy.context.temp_override(window=windows[0]) if windows else bpy.context.temp_override():
            bpy.ops.extensions.package_install_files(filepath=str(path), repo=addon.split(".")[1],
                                                     enable_on_install=True)
    except RuntimeError as error:
        print("%sthe installer stopped: %s" % (package.LOG, error))
    if not addon_utils.check(addon)[1]:     # the installer gave up after it had turned the add-on off
        addon_utils.enable(addon, default_set=True)
    loaded = sys.modules.get(addon + ".core.updates")
    if loaded is not None and loaded.state["phase"] == "installing":
        loaded.settle()
        loaded.redraw()
    return None


def daily():
    """The check Blender's start brings with it, when the Preferences ask for it."""
    from . import prefs
    found = prefs.get()
    if found is not None and found.check_daily and state["phase"] != "updated":
        checked = recall().get("checked")
        if not isinstance(checked, (int, float)) or not 0 <= time.time() - checked < DAY:
            begin_check(quiet=True)
    return None


def register():
    load()
    if not bpy.app.background:
        bpy.app.timers.register(daily, first_interval=AFTER_START, persistent=True)


def unregister():
    if _running["fetch"] is not None:
        _running["fetch"].stop = True
        _running["fetch"] = None
    for timer in (tick, daily):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
