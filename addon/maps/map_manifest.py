"""Read a map manifest: its header for the picker, the whole file for an import, the checks and the fields present.

A manifest is `WW_Map_<place>.json`, format `wuwa.map`, written by the FModel fork under the export's `Map` folder.
Its header (place, box, data layers, states, counts) comes first and its large lists (meshes, placements, instances,
cells) after it, so the picker reads only the start of each file.

Fields were added to the format over time without a new version number. The reader therefore never requires them:
`features` says which of them the file carries, and `missing_lines` says what an import of an older file will lack.

Pure Python, no Blender.
"""

import codecs
import json
import os
import re
from pathlib import Path

FORMAT = "wuwa.map"
MAJOR = 1                                   # the format version this add-on reads
PREFIX, SUFFIX = "WW_Map_", ".json"
SIDECAR_SUFFIX = "_Effects.json"            # the effects file written beside a manifest: not a manifest
GRID_SUFFIX = "_Grid.json"                  # the counts grid written beside a manifest: not a manifest
OTHER_SUFFIXES = ("_Animated.json", "_Media.json")      # the animation and video files beside a manifest: not manifests
MAP_FOLDER = ("Client", "Content", "Aki", "Map")

# The first key of the large part of the file: the header ends where one of these begins.
BODY_KEYS = frozenset((
    "levels", "meshes", "materials", "actors", "components", "instances", "fastgeo", "lights", "decals",
    "environment", "engine", "effects", "animated", "cells", "cells_left_out", "landscape", "placeholders", "textures",
    "vertex_colors", "skipped", "errors", "limits",
))
NUMBER_TAIL = frozenset(".eE+-0123456789")
CHUNK = 256 * 1024
HEADER_LIMIT = 16 * 1024 * 1024             # a header larger than this is not a manifest header


class ManifestError(Exception):
    """The file is not a map manifest this add-on can read (the pre-check failed)."""


# ------------------------------------------------------------------- the checks

def problem(header):
    """Why `header` cannot be imported, or "" when it can. Only these abort an import."""
    if not isinstance(header, dict):
        return "the file does not hold a JSON object"
    if header.get("format") != FORMAT:
        return "not a map manifest (format %r, expected %r)" % (header.get("format"), FORMAT)
    version = header.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        return "the manifest's version is unreadable (%r)" % (version,)
    if version > MAJOR:
        return ("the manifest is format version %d, written by a newer exporter; this add-on reads version %d. "
                "Update the add-on, or export the map again with the matching exporter" % (version, MAJOR))
    if version < 1:
        return "the manifest's version %d is not one this add-on reads" % version
    return ""


def notes(header):
    """Warnings about a readable header: things that do not stop an import but should be known."""
    lines = []
    units = str(header.get("units") or "")
    if not units.startswith("cm"):
        lines.append("the manifest does not say its units are centimetres (%r); positions are read as centimetres"
                     % units[:60])
    return lines


# ------------------------------------------------------------------- the header

def read_header(path, limit=HEADER_LIMIT):
    """The manifest's header: every top-level field before the large lists, as a dict.

    Reads the file only as far as the first large list. Raises ManifestError for a file that is not a JSON object or
    whose header is cut off or larger than `limit`.
    """
    decoder = json.JSONDecoder()
    utf8 = codecs.getincrementaldecoder("utf-8")()
    header = {}
    with open(path, "rb") as handle:
        text, done, pos = "", False, 0

        def more():
            nonlocal text, done
            chunk = handle.read(CHUNK)
            if not chunk:
                done = True
                text += utf8.decode(b"", final=True)
                return False
            text += utf8.decode(chunk)
            if len(text) > limit:
                raise ManifestError("the header is larger than %d MB" % (limit // (1024 * 1024)))
            return True

        def skip(at):
            while True:
                while at < len(text) and text[at] in " \t\r\n":
                    at += 1
                if at < len(text) or not more():
                    return at

        def value(at):
            """The JSON value starting at `at`, reading more of the file until it is complete."""
            while True:
                try:
                    found, end = decoder.raw_decode(text, at)
                except json.JSONDecodeError:
                    if not more():
                        raise ManifestError("the file ends inside its header") from None
                    continue
                # A number read up to the end of what was read, or up to a "." or exponent that the next chunk
                # completes, may continue in the next chunk.
                number = isinstance(found, (int, float)) and not isinstance(found, bool)
                cut = end >= len(text) or (number and text[end] in NUMBER_TAIL)
                if cut and not done and more():
                    continue
                return found, end

        pos = skip(0)
        if pos >= len(text) or text[pos] != "{":
            raise ManifestError("the file does not start with a JSON object")
        pos += 1
        while True:
            pos = skip(pos)
            if pos < len(text) and text[pos] == ",":
                pos = skip(pos + 1)
            if pos >= len(text):
                raise ManifestError("the file ends inside its header")
            if text[pos] == "}":
                return header
            key, pos = value(pos)
            if not isinstance(key, str):
                raise ManifestError("the file is not a JSON object with named fields")
            if key in BODY_KEYS:
                return header
            pos = skip(pos)
            if pos >= len(text) or text[pos] != ":":
                raise ManifestError("the file is not valid JSON near its field %r" % key)
            header[key], pos = value(skip(pos + 1))


class Listing:
    """One manifest file as the picker shows it."""

    def __init__(self, path, header=None, problem_text=""):
        self.path = Path(path)
        self.header = header or {}
        self.problem = problem_text            # "" when the file can be imported
        try:
            self.size = self.path.stat().st_size
        except OSError:
            self.size = 0

    @property
    def place(self):
        """The place the file covers: its file name without the prefix and the extension."""
        name = self.path.name
        if name.startswith(PREFIX):
            name = name[len(PREFIX):]
        return name[:-len(SUFFIX)] if name.endswith(SUFFIX) else name

    @property
    def world(self):
        return str(self.header.get("world") or self.header.get("root_level") or "")

    @property
    def game_version(self):
        return str(self.header.get("game_version") or "")

    @property
    def generated(self):
        return str(self.header.get("generated") or "")

    @property
    def counts(self):
        counts = self.header.get("counts")
        return counts if isinstance(counts, dict) else {}

    def __repr__(self):
        return "<Listing %s%s>" % (self.place, " (%s)" % self.problem if self.problem else "")


def listing(path):
    """A Listing for one file; a file that cannot be read gets its reason, never an exception."""
    try:
        header = read_header(path)
    except (OSError, ValueError, ManifestError) as error:
        return Listing(path, None, str(error))
    return Listing(path, header, problem(header))


def map_folder(export_root):
    """The export's `Map` folder under the folder holding `Client`, or None when there is none."""
    if export_root is None:
        return None
    folder = Path(export_root).joinpath(*MAP_FOLDER)
    return folder if folder.is_dir() else None


def find(export_root):
    """Every manifest file under the export's `Map` folder, sorted by path (the effects and counts files beside them
    are not manifests)."""
    folder = map_folder(export_root)
    if folder is None:
        return []
    found = []
    for directory, _dirs, files in os.walk(folder):
        for name in files:
            if name.startswith(PREFIX) and name.endswith(SUFFIX) and not name.endswith((SIDECAR_SUFFIX, GRID_SUFFIX) + OTHER_SUFFIXES):
                found.append(Path(directory) / name)
    return sorted(found)


def folder_stamp(export_root):
    """What tells that a map file was added or removed: the change times of the `Map` folder and the folders in it."""
    folder = map_folder(export_root)
    if folder is None:
        return None
    try:
        with os.scandir(folder) as entries:
            inner = sorted((e.name, e.stat().st_mtime_ns) for e in entries if e.is_dir())
        return folder.stat().st_mtime_ns, tuple(inner)
    except OSError:
        return None


def scan(export_root):
    """A Listing for every manifest under the export root, sorted by path."""
    return [listing(path) for path in find(export_root)]


# ------------------------------------------------------------------- the whole file

# Fields added to the format after its first files, and what an import lacks without them. Each test returns True when
# the file carries the field, False when the parts that would carry it are there without it, and None when the file
# has none of those parts (so the field cannot be missed).

def _any_entry(entries, key):
    if not entries:
        return None
    return any(isinstance(entry, dict) and key in entry for entry in entries)


def _float_files(textures):
    """Float textures and cubes named in the texture list (`exr_json`); False when the list names none of them but
    has entries without a file, as older files did for every cube."""
    if _any_entry(textures, "exr_json"):
        return True
    if any(isinstance(entry, dict) and entry.get("file") is None for entry in textures or ()):
        return False
    return None


def _weathers(data):
    lighting = (data.get("environment") or {}).get("character_lighting") or {}
    weathers = lighting.get("weathers") or {}
    return list(weathers.values()) if isinstance(weathers, dict) else list(weathers)


FEATURES = (
    ("material_slots",
     lambda data: _any_entry(data.get("landscape"), "material_slots"),
     "the landscape components carry no material slots: their game materials and their holes are not known"),
    ("instance_value",
     lambda data: _any_entry(data.get("instances"), "instance_value"),
     "no instance list carries its per-instance value"),
    ("texture_files",
     lambda data: _float_files(data.get("textures")),
     "float textures and sky cubes are not named in the texture list; they are looked for beside their package"),
    ("height_map",
     lambda data: (("height_map" in data["environment"]) if isinstance(data.get("environment"), dict) else None),
     "the level's height-map settings are not listed: rain shelter is left off"),
    ("sky_setting",
     lambda data: _any_entry(_weathers(data), "sky_setting"),
     "the weather entries carry no sky settings: the ambient light and sky cube by hour are not known"),
    ("sun_setting",
     lambda data: _any_entry(_weathers(data), "sun_setting"),
     "the weather entries carry no sun settings: fixed sun angles are not known"),
)

OLDER_EXPORT = ("the manifest has no feature list, so it was written by an older exporter; export the map again for "
                "every field this add-on reads")


def exporter_features(data):
    """The `features` list the exporter wrote into the header, or None for a file from before that list."""
    listed = data.get("features")
    return [str(name) for name in listed] if isinstance(listed, list) else None


def features(data):
    """{feature: True / False / None} for the fields of `FEATURES`, read from the file's own blocks.

    When the exporter lists a feature, it writes that field wherever it applies, so a field it lists but this file
    lacks did not apply here (for example a per-instance value on instance lists that are not packed foliage): None,
    not missing.
    """
    listed = exporter_features(data)
    found = {}
    for name, test, _missing in FEATURES:
        value = test(data)
        if value is False and listed is not None and name in listed:
            value = None
        found[name] = value
    return found


def missing_lines(found):
    """Report lines for the features a file lacks (False), from the dict `features` returns."""
    return [text for name, _test, text in FEATURES if found.get(name) is False]


# ------------------------------------------------------------------- versions of one level

# A level the game reworked in a later update can come as two streamed sublevels whose names differ only by the update
# number after the first word (`Instance_SuShe_01_Light`, `Instance_3_2_SuShe_01_Light`). The game streams one of them,
# the later one; importing both would draw the room twice (every lamp at double strength, props on top of each other).
# A level that is always loaded is never swapped out, so it is kept whatever its name.
VERSION_TAG = re.compile(r"_(\d+)_(\d+)(?=_)")
STREAMED = "dynamic"


def level_versions(name):
    """(the level's name without its update number, the update number as a tuple; (0, 0) for none)."""
    found = VERSION_TAG.search(name)
    if found is None:
        return name, (0, 0)
    return name[:found.start()] + name[found.end():], (int(found.group(1)), int(found.group(2)))


def superseded_levels(data):
    """{level name: the later level the game streams in its place} for the streamed sublevels that an update replaces."""
    streamed = {}
    for level in data.get("levels") or ():
        if not isinstance(level, dict) or level.get("streaming") != STREAMED or level.get("included") is False:
            continue
        name = str(level.get("path") or "").rsplit("/", 1)[-1]
        if name:
            base, version = level_versions(name)
            streamed.setdefault(base, []).append((version, name))
    replaced = {}
    for versions in streamed.values():
        if len(versions) < 2:
            continue
        versions.sort()
        latest = versions[-1][1]
        for _version, name in versions[:-1]:
            replaced[name] = latest
    return replaced


def entry_level(entry):
    """The level an entry of a manifest list comes from: the part of its id (or actor) before the colon."""
    key = entry.get("id") or entry.get("actor") or ""
    return str(key).split(":", 1)[0] if ":" in str(key) else str(entry.get("level") or "").rsplit("/", 1)[-1]


def drop_superseded(data):
    """Take out of every list of the manifest the entries of the levels an update replaces. Returns {level: count}."""
    replaced = superseded_levels(data)
    dropped = {}
    if not replaced:
        return dropped
    for key, value in data.items():
        if key == "levels" or not isinstance(value, list):
            continue
        kept = []
        for entry in value:
            level = entry_level(entry) if isinstance(entry, dict) else ""
            if level in replaced:
                dropped[level] = dropped.get(level, 0) + 1
            else:
                kept.append(entry)
        if len(kept) != len(value):
            value[:] = kept
    return dropped


class Manifest:
    """A whole manifest, read and checked."""

    def __init__(self, path, data):
        self.path = Path(path)
        self.data = data
        replaced = superseded_levels(data)
        self.dropped_levels = drop_superseded(data)
        self.features = features(data)
        self.exporter_features = exporter_features(data)
        self.notes = notes(data) + missing_lines(self.features)
        for level, count in sorted(self.dropped_levels.items()):
            self.notes.append("level %s left out (%d entries): the game streams its later version %s in its place"
                              % (level, count, replaced[level]))
        if self.exporter_features is None and any(value is False for value in self.features.values()):
            self.notes.append(OLDER_EXPORT)

    @property
    def header(self):
        return {key: value for key, value in self.data.items() if key not in BODY_KEYS}

    def block(self, key):
        """A top-level list or object of the manifest; an empty one when the file lacks it."""
        value = self.data.get(key)
        if value is None:
            return {} if key == "environment" else []
        return value

    @property
    def counts(self):
        counts = self.data.get("counts")
        return counts if isinstance(counts, dict) else {}


def load(path):
    """The whole manifest as a Manifest. Raises ManifestError when the pre-check fails or the file is not JSON."""
    if Path(path).is_dir():
        raise ManifestError("this is a folder, not a map file: choose the map in the Map list, or a %s...%s file"
                            % (PREFIX, SUFFIX))
    try:
        with open(path, "rb") as handle:
            data = json.load(handle)
    except OSError as error:
        raise ManifestError("the manifest could not be read: %s" % error) from None
    except ValueError as error:
        raise ManifestError("the manifest is not valid JSON: %s" % error) from None
    reason = problem(data)
    if reason:
        raise ManifestError(reason)
    return Manifest(path, data)
