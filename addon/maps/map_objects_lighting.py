"""Lighting for a scene that holds imported objects but no map: the game's clear daytime weather at noon.

A map import fills the scene-wide pictures the scene materials read (the sky cube, the clouds, the shelter map) from
the map's time-of-day data, and sets the sun, the sky world, the fog and the hour. Objects imported alone need the
same, or those pictures stay empty and show as magenta. This module makes the same data from the export's own weather
files, without a map: one clear weather for the whole day, with the other general weathers in the Weather list, and
hands it to the map import's own stages. A scene that already holds a map keeps the map's lighting and is left alone.
"""

import bpy

from ..core import json_read
from . import (map_chunks, map_files, map_grading, map_import, map_manifest, map_scene_effects, map_time)

NEUTRAL_WEATHER = "Sunny"
GENERAL = "General"


def weather_choices(export_root):
    """([the general weathers photo mode offers], the clear one): rows of the export's weather list."""
    found = map_time.weather_list(export_root)
    general = [w for w in found if w["region"] == map_time.region_name(GENERAL) and w.get("name")]
    clear = next((w for w in general if w["name"] == NEUTRAL_WEATHER), None) or next(
        (w for w in found if w.get("name") == NEUTRAL_WEATHER), None)
    return general, clear


def neutral_manifest(export_root):
    """A manifest in memory whose environment has one clear weather all day, or None when the export has none."""
    general, clear = weather_choices(export_root)
    if clear is None:
        return None
    key = "choice:" + clear["asset"]
    choices = [w for w in general if w is not clear] + [clear]
    data = {"format": map_manifest.FORMAT, "version": map_manifest.MAJOR, "units": "cm",
            "environment": {"time_of_day": {"entries": [{"start": 0.0, "end": 24.0, "weather": key}]},
                            "weather_choices": [{"id": c["id"], "asset": c["asset"], "name": c["name"]}
                                                for c in choices]}}
    return map_manifest.Manifest(export_root / "Scene Lighting.json", data)


def clear_asset(export_root):
    return weather_choices(export_root)[1]["asset"]


def _complete(data, key, export_root):
    """The clear weather sets nothing of its own (the game's defaults apply), so it names no sky picture: it takes the
    one the other general weathers share, so the scene materials get their reflection pictures."""
    weathers = data["weathers"]
    if key not in weathers:
        weathers[key] = map_time.weather_entry(key[len("choice:"):], {}, export_root, strict=True)
    if not weathers[key].get("sky_cube"):
        weathers[key]["sky_cube"] = next((w["sky_cube"] for k, w in weathers.items()
                                          if k != key and w.get("sky_cube") in data["files"]), None)


def needed(scene):
    """Whether the scene has no map and no lighting of its own yet."""
    return not map_chunks.chunks(scene) and map_time.stored(scene) is None


def set_up(scene, world, export_root, report):
    """Make and apply the neutral lighting. Returns True when it was set; otherwise a line says why on `report`."""
    manifest = neutral_manifest(export_root)
    if manifest is None:
        report.warn("map", "the export has no clear daytime weather (WW_Weathers.json): the scene's lighting is not set")
        return False
    with json_read.cache_scope():
        data = map_time.collect(manifest, export_root)
    if data is None or not data.get("weathers"):
        report.warn("map", "the clear daytime weather is not in the export: the scene's lighting is not set")
        return False
    _complete(data, "choice:" + clear_asset(export_root), export_root)
    map_files.append(world, groups=(), materials=(), worlds=(map_files.SKY_WORLD,))

    class _Named:
        name = map_time.SCENE_LIGHTING

    map_time.store(_Named, data)
    map_scene_effects.apply_level(scene, data)
    map_import.game_look(scene)
    scene[map_grading.FOLDER] = data["grading"]["folder"]
    values = map_time.apply(scene)
    if values is not None and values.get("grading") is not None:
        map_grading.warn(report, values["grading"])
    report.note("no map in the scene, so its lighting is the game's clear daytime weather at noon (Hour and Weather "
                "below set it)")
    return True
