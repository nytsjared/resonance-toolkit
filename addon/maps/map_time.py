"""The time of day: the sun, its colour, the sky light and the ambient light at a chosen hour, from the map's data.

The map's time-of-day config lists weather assets by hour range; between two ranges the values are blended linearly.
From the blended weather at the hour:
* the sun's colour is the main light's intensity x tint x the colour of the scene light's temperature (6500 K when
  the light uses temperature without setting one), divided by pi: the scene sun colour the shaders read;
* the sky light is the sky-light colour x intensity; the ambient light is the weather's six ambient-cube colours;
* the true sun follows the game's rule: a base rotation (the config's sun angles, else the defaults) whose forward
  axis turns 15 degrees an hour about its own up axis. The sky draws the sun there and the moon opposite it;
* the Sun lamp comes from the true sun: by day the sun, at night the moon (the opposite direction), raised to 30
  degrees up when it is lower than that but above the horizon. A config that fixes its sun uses its fixed angles at
  its fixed time, whatever the hour; a weather that fixes its sun points sun and lamp straight along its angles
  (elevation, azimuth);
* the sky light's colour alone (without its intensity) and the weather's sky picture, which the scene materials
  reflect;
* the sky's colours, sun and moon sizes and glows, the cloud layer's colours and the far fog colour come from each
  weather asset's settings. An asset that marks itself as a layer over the hour gives only the values it marks as its
  own; any other asset gives every value it stores, else the game's default. The hour's assets are blended by hour,
  and a volume's weather replaces the values it gives. The moon picture is the main weather's, else the one set last
  before it in the day, else the game's default moon. A config that swaps sun and moon in its polar night does so at
  night hours;
* the cloud layer's pictures, speeds and turn are the cloud preset of the weather in force (never blended);
* the fog's hour values (height fog and volumetric fog) come with the sky's (`map_fog` keeps the camera height and
  redraws the views);
* the stars' hour values come with the sky's; the newer-star switch and the star map are the weather in force's
  (never blended), and the world clock's hour goes to `ww_clock_hour`;
* the Milky Way's hour values come with the sky's (a weather that stores no Milky Way setting leaves them to the
  weathers around it); its on switch and pictures are the weather in force's (never blended, `map_milkyway`).
* the colour grading table is built again for the hour, the weather and the camera's place (`map_grading`).

When no weather gives the six ambient-cube colours, the level's own sky light gives them (the values it is saved
with; the game writes the weather's over them as it runs).

Interior Lighting (`map_interior`) takes the sun out (the lamp hidden, the sun colour black) and lights diffuse rays
with the ambient light.

Inside a post-process volume that carries a weather (the one with the highest priority holding the camera), that
weather's own settings replace the hour's: its main light, sky light, ambient light, sky and fixed sun.

The Weather switch (`ww_map_weather`) puts one of the weathers the map's area allows over all of that, as the game's
photo mode does (above every volume): each value the chosen weather marks as its own replaces the one below, the rest
stay. Normal adds nothing.

The values go to the scene: one Sun lamp (its +Z axis toward the light, colour and strength from the sun colour), the
sky world, and the scene properties the scene materials and the sky read by name (`ww_color_sun`, `ww_sun_dir`,
`ww_sky_light`, `ww_sky_sun_dir`, the `ww_sky_*` sky and cloud layer values, `ww_ambient_cube_0`..`_5`, the shadow edge colour and
point (`map_shadow_edge`), and the day / night factors when they follow the hour). Turning the lamp by hand moves the
sky's sun with it.
"""

import json
import math
import re
import zlib
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Quaternion, Vector

from ..core import json_read
from . import (map_charlight, map_chunks, map_cloud_layer, map_environment, map_fog, map_grading, map_interior,
               map_milkyway, map_shadow_edge, map_space, map_stars)

HOUR = "ww_map_hour"
WEATHER = "ww_map_weather"
NORMAL = "NORMAL"
# The game's photo weather names, in plain words.
PHOTO_NAMES = {"Camera_Weather_Sunny": "Sunny", "Camera_Weather_Rainy": "Rain", "Camera_Weather_Overcast": "Cloudy",
               "Camera_Weather_Snowy": "Snow", "Rainy": "Rain", "Snowy": "Snow"}
WEATHER_INDEX = "Client/Content/Aki/WW_Weathers.json"    # the export's list of the weathers photo mode offers
# The weather folders' regions by the game's English names of the areas that use them (a folder named after a game
# version holds a region of another country: Mengzhou is Huanglong's). Another folder: its own words.
REGION_NAMES = {"General": "General", "ChengXiao": "Huanglong: Mt. Firmament", "HuangLong/ZhongQu":
                "Huanglong: Central Plains", "LaHaiLuo/3_5Mengzhou": "Huanglong: Mengzhou", "Heihaian": "Black Shores",
                "Linaxita": "Rinascita", "Linaxita/2_4QiQiu": "Rinascita: Septimont",
                "Linaxita/2_6DiSiTaiDi": "Rinascita: Sanguis Plateaus",
                "Linaxita/HuShengBanDao": "Rinascita: Fagaceae Peninsula", "LaHaiLuo": "Lahai-Roi",
                "LaHaiLuo/3_0LaHaiLuo": "Lahai-Roi", "LaHaiLuo/3_1Luoyi": "Roya Frostlands"}
LEFT_OUT_REGIONS = ("Rogue_B",)                 # a game mode's own weathers, not a map's
SUN_STRENGTH = "ww_map_sun_strength"
STATE_FOLLOWS = "ww_map_state_follows_hour"
DAY_NIGHT_FOLLOWS = "ww_map_day_night_follows_hour"
TIME_PREFIX = "WW_Map_Time_"
SCENE_LIGHTING = "Scene Lighting"     # the name a scene without a map keeps its time-of-day data under
SUN_NAME = "WW Sun"
SUN_TAG = "ww_map_sun"
DEFAULT_PITCH, DEFAULT_YAW = 50.0, -130.0      # the engine's own sun angles, used when no asset sets them
DEFAULT_LIMIT = 330.0
DEFAULT_TEMPERATURE = 6500.0
SUN_ANGLE = 2.0 * 0.004674847                   # the sun disc's angular size, radians
DAY_START, DAY_END = 6.0, 18.0
SKY_SUN = "ww_sky_sun_dir"
POLAR_SWAP = "ww_sky_polar_swap"
LAMP_SET = "ww_map_lamp_dir"                    # the light direction the hour last gave the lamp
MOON_DEFAULT = "Client/Content/Aki/Render/RuntimeBP/GI/Skybox/Texture/T_Moon_02"
# The weathers' sky values: (game field, scene property, colour, the game's default; None: no default known).
SKY_FIELDS = (
    ("SunDiscColor", "ww_sky_sun_disc_color", True, None),
    ("SunScatterColor", "ww_sky_sun_scatter_color", True, None),
    ("SunScatterSize", "ww_sky_sun_scatter_size", False, 0.25),
    ("SunSize", "ww_sky_sun_size", False, 0.06),
    ("MoonDiscColor", "ww_sky_moon_disc_color", True, (1.0, 1.0, 1.0)),
    ("MoonScatterColor", "ww_sky_moon_scatter_color", True, (0.007, 0.07, 0.1)),
    ("MoonScatterSize", "ww_sky_moon_scatter_size", False, 0.25),
    ("MoonSize", "ww_sky_moon_size", False, 0.2),
    ("MoonPhase", "ww_sky_moon_phase", False, 0.0),
    ("ZenithColor", "ww_sky_zenith_color", True, None),
    ("NadirColor", "ww_sky_nadir_color", True, None),
    ("NadirFalloff", "ww_sky_nadir_falloff", False, 0.5),
    ("HorizonColor", "ww_sky_horizon_color", True, None),
    ("HorizonFalloff", "ww_sky_horizon_falloff", False, None),
    ("TopColor", "ww_sky_top_color", True, (0.0, 0.0, 0.0)),
    ("TopFalloff", "ww_sky_top_falloff", False, 0.1),
)
# The cloud layer's colours (the weathers' cloud settings) and the far fog colour, as for the sky.
CLOUD_FIELDS = (
    ("BaseColor", "ww_sky_cloud_base_color", True, None),
    ("DarkColor", "ww_sky_cloud_dark_color", True, None),
    ("LightColor", "ww_sky_cloud_light_color", True, None),
    ("Emissive", "ww_sky_cloud_emissive", True, None),
    ("AtmoLightScale", "ww_sky_cloud_atmo_light_scale", False, 0.88),
    ("Exp", "ww_sky_cloud_exp", False, 1.28),
    ("LitOffset", "ww_sky_cloud_lit_offset", False, 0.0),
    ("Translucency", "ww_sky_cloud_translucency", False, 1.0),
)
FOG_FIELDS = (
    ("FogFarColor", "ww_sky_fog_far_color", True, None),
    ("Fog1Density", "ww_fog_density", False, None),
    ("Fog1HeightOffset", "ww_fog_height_offset", False, None),
    ("LowHighOffset1", "ww_fog_low_height_offset", False, -2000.0),
    ("LowPoint1", "ww_fog_low_point", False, 5000.0),
    ("HighPoint1", "ww_fog_high_point", False, 25000.0),
    ("Fog1FalloffFarSky", "ww_fog_falloff_far_sky", False, None),
    ("LowSkyFalloff1", "ww_fog_low_sky_falloff", False, None),
    ("StartDistance", "ww_fog_start_distance", False, None),
    ("MaxOpacity", "ww_fog_max_opacity", False, 1.0),
    ("FogBaseColor", "ww_fog_base_color", True, None),
    ("DirectionalInscatteringColor", "ww_fog_inscatter_color", True, None),
    ("DirectionalInscatteringAmount", "ww_fog_inscatter_amount", False, 0.0),
    ("DirectionalInscatteringExponent", "ww_fog_inscatter_exponent", False, 0.5),
    ("Fog1Falloff", "ww_fog_falloff", False, None),
    ("LowFalloff1", "ww_fog_low_falloff", False, 0.35),
    ("FogNearColor", "ww_fog_near_color", True, None),
    ("FogNearColorDistance", "ww_fog_near_color_distance", False, 50000.0),
    ("FogFarColorDistance", "ww_fog_far_color_distance", False, 170000.0),
    ("FogNearFarColorRatio", "ww_fog_near_far_ratio", False, 1.0),
    ("FogMixDistance", "ww_fog_mix_distance", False, 35000.0),
    ("FogMixWidth", "ww_fog_mix_width", False, 80000.0),
    ("DirectionalInscatteringStartDistance", "ww_fog_inscatter_start", False, 10000.0),
)
# The hours the open world shares (their weather folder): where one of them lets the fog mix distance be set but
# stores no value, the fog mixes in at 22500; the other weather folders' unset value is 35000.
SHARED_HOURS = "/TOD/Common/"
SHARED_MIX_DISTANCE = 22500.0
# The volumetric fog's hour values; "alpha": the colour's alpha as one float. The switch is off unless stored.
VOLUME_FIELDS = (
    ("bEnableVolumetriFog", "ww_fog_volume_on", False, 0.0),
    ("VolumetricDensity", "ww_fog_volume_density", False, None),
    ("VolumetricScatteringIntensity", "ww_fog_volume_intensity", False, 0.0),
    ("VolumetricFogAlbedo", "ww_fog_volume_albedo", True, None),
    ("ScatteringDistribution", "ww_fog_volume_g", False, 0.0),
    ("ViewDistance", "ww_fog_volume_distance", False, None),
    ("VolumetricFogTransmittance", "ww_fog_volume_transmittance", "alpha", 0.0),
)
# Fields a layer cannot mark as its own: it gives them where it stores them.
UNMARKED = {"bEnableVolumetriFog", "VolumetricDensity"}
# The stars' hour values (the weathers' star settings), as for the sky.
STAR_FIELDS = (
    ("StarFieldColor", "ww_sky_star_color", True, None),
    ("StarSize", "ww_sky_star_size", False, None),
    ("StarSpeed", "ww_sky_star_speed", False, 0.01),
    ("StarSwitch", "ww_sky_star_switch", False, 1.0),
    ("NoiseSwitch", "ww_sky_star_noise_switch", False, None),
    ("UVTillingU", "ww_sky_star_tiling_u", False, None),
    ("UVTillingV", "ww_sky_star_tiling_v", False, None),
    ("StarCloudFogColor", "ww_sky_star_cloud_fog_color", True, (0.0, 0.0, 0.0)),
)
STAR_V2 = "ww_sky_star_v2"                      # the newer stars: 1 or 0, from the weather in force, never blended
CLOCK_HOUR = "ww_clock_hour"                    # the world clock in hours
# Fields whose override flag is not named "bOverride_" + the field.
OVERRIDE_NAMES = {"bUseStarV2": "bOverride_UseStarV2", "StarMap_PC": "bOverride_StarMapPC"}
TOP_ALPHA = "ww_sky_top_color_a"                # the top colour's strength: 0 (no top colour) unless the asset sets it
SKY_TINT = "ww_sky_light_tint"                  # the sky light's colour without its intensity


# ------------------------------------------------------------------- reading the map

def _rgb(value, default=(0.0, 0.0, 0.0)):
    if isinstance(value, dict):
        keys = ("R", "G", "B") if "R" in value else ("X", "Y", "Z")
        return tuple(float(value.get(k, 0.0)) for k in keys)
    return default


def _weather_properties(path, export_root):
    """A weather asset's properties, from its exported package JSON ({} when it is not exported)."""
    file = export_root / (json_read.clean_texture_path(path) + ".json")
    data = json_read.load(file) if file.is_file() else None
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                 None) if isinstance(data, list) else None
    return (entry or {}).get("Properties") or {}


def _weather_json(path, export_root):
    """The main-light, sky-light, other, character and sky settings of a weather asset, from its exported package
    JSON."""
    gi = _weather_properties(path, export_root).get("GISetting") or {}
    return (gi.get("MainLightSetting") or {}, gi.get("SkyLightSetting") or {}, gi.get("MiscSetting") or {},
            gi.get("CharacterSetting") or {}, gi.get("KuroSkybox") or {})


def sky_fields(block, layer=False, fields=SKY_FIELDS):
    """An asset's values of `fields` {scene property: [floats]}.

    An asset that is not a layer gives a complete set: every field it stores, whether or not it marks it as
    overridden, and the game's default for a field it does not store (None where the game has no default). A layer
    (`layer`) gives only the fields it marks as overridden (its stored value, else the default); the rest come from
    the hour. The top colour's strength rides with the top colour (0 by default: no top colour)."""
    found = {}
    for field, key, colour, default in fields:
        unmarked = field in UNMARKED
        if layer and not unmarked and not block.get(OVERRIDE_NAMES.get(field, "bOverride_" + field)):
            continue
        value = block.get(field)
        if layer and unmarked and value is None:
            continue
        if value is not None:
            found[key] = (list(_rgb(value)) if colour is True else
                          [float(value.get("A", 0.0)) if isinstance(value, dict) else 0.0] if colour == "alpha"
                          else [float(value)])
        else:
            found[key] = None if default is None else (list(default) if colour is True else [float(default)])
        if field == "TopColor":
            found[TOP_ALPHA] = [float(value.get("A", 1.0)) if isinstance(value, dict) else 0.0]
    return found


def _own(block, field, layer):
    """The value an asset gives for `field`: its stored value, when a layer only if it marks it as its own."""
    if layer and not block.get(OVERRIDE_NAMES.get(field, "bOverride_" + field)):
        return None
    return block.get(field)


def moon_of(block):
    """The moon picture a weather sets (its package path), or None."""
    texture = block.get("MoonTexture") if block.get("bOverride_MoonTexture") else None
    if isinstance(texture, dict) and texture.get("ObjectPath"):
        return json_read.clean_texture_path(texture["ObjectPath"])
    return None


def texture_settings(export_root, package):
    """{"clamp", "srgb"} of a texture package from its JSON: clamped at the edges, read as colour (the defaults:
    repeating, colour)."""
    file = export_root / (json_read.clean_texture_path(package) + ".json")
    data = json_read.load(file) if file.is_file() else None
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                 None) if isinstance(data, list) else None
    props = (entry or {}).get("Properties") or {}
    return {"clamp": props.get("AddressX") == "TA_Clamp", "srgb": props.get("SRGB", True) is not False}


def _own_only(block):
    """The fields a layer marks as its own (and their marks)."""
    return {k: v for k, v in block.items() if k.startswith("bOverride_") or block.get("bOverride_" + k)}


def region_name(folder):
    """A weather folder's region label: its name in `REGION_NAMES`, else the folder's own words ("Region: Sub", the
    sub-folder's numbers dropped; a sub-folder named as its region adds nothing)."""
    if folder in REGION_NAMES:
        return REGION_NAMES[folder]
    head, _, tail = (folder or "").partition("/")
    name = REGION_NAMES.get(head, head)
    tail = tail.lstrip("0123456789_")
    return "%s: %s" % (name, tail) if tail and tail != head else name


def weather_list(export_root):
    """The export's weather list as [{id, name, region, asset}], or [] when the export has none. A weather without a
    photo-mode kind goes by its own name."""
    file = Path(export_root) / WEATHER_INDEX
    data = json_read.load(file) if file.is_file() else None
    if not isinstance(data, dict) or data.get("format") != "wuwa.weathers":
        return []
    return [{"id": w.get("id"), "region": region_name(w.get("region")), "asset": w.get("asset"),
             "name": w.get("photo_name") if w.get("photo_weather") else _own_name(w.get("asset"))}
            for w in data.get("weathers") or () if w.get("file") and w.get("asset")
            and (w.get("region") or "").split("/", 1)[0] not in LEFT_OUT_REGIONS]


def weather_entry(path, info, export_root, strict=False):
    """One weather's values, JSON-ready. `info` is the manifest's digest of it ({} when the manifest has none).
    `strict`: a layer gives its main and sky light only where it marks them as its own (used for the chosen weather;
    the hour and volume weathers keep their reading)."""
    main, sky, misc, character, skybox = _weather_json(path, export_root)
    properties = _weather_properties(path, export_root)
    gi = properties.get("GISetting") or {}
    exported = (export_root / (json_read.clean_texture_path(path) + ".json")).is_file()
    flag = (info or {}).get("use_only_override_property")
    layer = bool(properties.get("UseOnlyOverrideProperty") if flag is None else flag)
    sky_setting = (info or {}).get("sky_setting") or {}
    fields = sky_setting.get("fields") or {}
    fog_block = gi.get("KuroFogSetting") or {}
    fog_defaults = {}
    if (SHARED_HOURS in path and "FogMixDistance" not in fog_block
            and (fog_block.get("bOverride_FogMixDistance") or not layer)):
        fog_defaults["ww_fog_mix_distance"] = [SHARED_MIX_DISTANCE]
    if strict and layer:
        ambient = [sky.get("KuroSkyLightSH%d" % i) for i in range(1, 7)]
        if (sky.get("bOverride_KuroSkyLightCubemap") and not sky_setting.get("ambient_cube")
                and all(isinstance(c, dict) for c in ambient)):
            sky_setting = dict(sky_setting, ambient_cube=[{"color": c} for c in ambient])    # the weather's own ambient light
        main, sky = _own_only(main), _own_only(sky)
        cube = sky.get("KuroSkyLightCubemap")
        if isinstance(cube, dict) and cube.get("ObjectPath") and not sky_setting.get("cubemap"):
            sky_setting = dict(sky_setting, cubemap=cube["ObjectPath"])
    sky_colour = _rgb(fields.get("SkyLightColor") or sky.get("SkyLightColor"), None)
    sky_intensity = fields.get("SkyLightIntensity", sky.get("SkyLightIntensity"))
    night_glow = bool((gi.get("GlobalLightSetting") or {}).get("bEnableGlobalEmssiveNight"))
    sun = (info or {}).get("sun_setting") or {}
    fixed = None
    if sun.get("use_fixed_sun_angle"):
        vertical, horizon = sun.get("fixed_sun_vertical_angle"), sun.get("fixed_sun_horizon_angle")
        if vertical is not None or horizon is not None:
            fixed = [float(vertical or 0.0), float(horizon or 0.0)]
    return {
        "main": [float(main.get("MainLightIntensity", 0.0)) * c for c in _rgb(main.get("MainLightTint"), (1, 1, 1))]
        if "MainLightIntensity" in main else None,
        "main_tint": list(_rgb(main.get("MainLightTint"))) if "MainLightIntensity" not in main
        and isinstance(main.get("MainLightTint"), dict) else None,      # a weather that sets only the sun's colour
        "sky": [float(sky_intensity) * c for c in sky_colour] if sky_colour and sky_intensity is not None else None,
        "sky_tint": list(sky_colour) if sky_colour else None,
        "cube": [list(_rgb(c.get("color"))) for c in sky_setting.get("ambient_cube") or []] or None,
        "fixed": fixed,
        "night_glow": True if night_glow else None,         # None: the weather does not turn it on
        "clouds": map_environment.weather_clouds(misc),
        "sky_cube": json_read.clean_texture_path(sky_setting["cubemap"]) if sky_setting.get("cubemap") else None,
        "character": map_charlight.character_fields((info or {}).get("character_setting") or character),
        "shadow": map_shadow_edge.fields(main if exported else None),
        "layer": layer,
        "skybox": {**sky_fields(skybox, layer), **sky_fields(gi.get("CloudCardSetting") or {}, layer, CLOUD_FIELDS),
                   **{**sky_fields(fog_block, layer, FOG_FIELDS), **fog_defaults},
                   **sky_fields(gi.get("VolumetricFogSetting") or {}, layer, VOLUME_FIELDS),
                   **sky_fields(gi.get("StarSetting") or {}, layer, STAR_FIELDS),
                   **map_milkyway.fields(gi.get("MilkyWaySetting"), layer)} if exported else None,
        "milky_pictures": map_milkyway.pictures(gi.get("MilkyWaySetting"), layer) if exported else None,
        "star_v2": (lambda v: None if v is None else float(bool(v)))(
            _own(gi.get("StarSetting") or {}, "bUseStarV2", layer)),
        "star_map": (lambda v: json_read.clean_texture_path(v["ObjectPath"]) if isinstance(v, dict)
                     and v.get("ObjectPath") else None)(_own(gi.get("StarSetting") or {}, "StarMap_PC", layer)),
        "cloud_type": misc.get("KuroDynamicCloudType") if (misc.get("bOverride_KuroDynamicCloudType")
                                                           or not layer) else None,
        "moon": moon_of(skybox),
        "grading": map_grading.weather_grading(gi.get("KuroPostProcess")),
    }


LEVEL_CUBE_KEYS = tuple("KuroLightProbeSH%d" % i for i in range(1, 7))


def level_cube(lighting):
    """The six ambient-cube colours the level's sky light is saved with, or None when no level gives all six."""
    for fixed in lighting.get("level_fixed") or ():
        sky = (fixed or {}).get("sky_light") if isinstance(fixed, dict) else None
        if isinstance(sky, dict) and all(isinstance(sky.get(k), dict) for k in LEVEL_CUBE_KEYS):
            return [list(_rgb(sky[k])) for k in LEVEL_CUBE_KEYS]
    return None


def collect(manifest, export_root):
    """The time-of-day data one chunk needs, as plain JSON-ready values; None when the map has no time of day."""
    environment = manifest.block("environment")
    lighting = environment.get("character_lighting") or {}
    time_of_day = environment.get("time_of_day") or {}
    entries = lighting.get("per_hour") or time_of_day.get("entries") or []
    if not entries:
        return None
    weathers = {path: weather_entry(path, info, export_root)
                for path, info in (lighting.get("weathers") or {}).items()}
    choices = []
    for choice in environment.get("weather_choices") or weather_list(export_root):
        path = json_read.clean_texture_path(choice.get("asset") or "")
        if path.startswith("/Game/"):                   # the game's own path form
            path = "Client/Content/" + path[len("/Game/"):]
        if not path or not _weather_properties(path, export_root).get("GISetting"):
            continue                                    # not in the export, or a weather that changes nothing
        if path not in weathers or not weathers[path].get("layer"):
            weathers["choice:" + path] = weather_entry(path, (lighting.get("weathers") or {}).get(path) or {},
                                                       export_root, strict=True)
        else:
            weathers["choice:" + path] = weathers[path]
        choices.append({"id": str(choice["id"]) if choice.get("id") is not None else path,    # ids stay unique
                        "asset": "choice:" + path, "region": choice.get("region") or "",
                        "name": PHOTO_NAMES.get(choice.get("name"), choice.get("name") or path.rsplit("/", 1)[-1])})
    tod_sun = lighting.get("tod_sun_setting") or time_of_day.get("sun_setting") or {}
    temperature = None
    for light in manifest.block("lights"):
        props = light.get("properties") or {}
        if light.get("type") == "directional" and isinstance(props, dict) and props.get("bIsMainDirectionalLight"):
            if props.get("bUseTemperature"):
                temperature = float(props.get("Temperature", DEFAULT_TEMPERATURE))
            break
    config_fixed = None
    if tod_sun.get("fixed_sun_vertical_angle") is not None and tod_sun.get("fixed_sun_horizon_angle") is not None:
        config_fixed = [float(tod_sun["fixed_sun_vertical_angle"]), float(tod_sun["fixed_sun_horizon_angle"]),
                        float(tod_sun["fixed_time"]) if tod_sun.get("fixed_time") is not None else None]
    volumes = []
    for volume in lighting.get("volumes") or ():
        box = volume_box(volume)
        if volume.get("weather") and box is not None:
            volumes.append({"weather": volume["weather"], "priority": float(volume.get("priority") or 0.0),
                            "min": box[0], "max": box[1], "unbound": bool(volume.get("unbound")),
                            "layers": list(volume.get("data_layers") or ())})
    files = {}
    wanted = {map_environment.CLOUD_DEFAULT}
    for info in weathers.values():
        wanted.update(p for p in (info["clouds"].get("texture"), info["sky_cube"]) if p)
    moons = {MOON_DEFAULT} | {info["moon"] for info in weathers.values() if info["moon"]}
    wanted.update(moons)
    stars = map_stars.material_values(export_root)
    wanted.update(stars["pictures"].values())
    presets = {}
    masks = set()          # the cloud masks: read at full size, the capped copy does not keep their values
    for kind in sorted({info["cloud_type"] for info in weathers.values() if info["cloud_type"]}):
        presets[kind] = map_cloud_layer.preset(export_root, kind)
        wanted.update(p for p in (presets[kind] or {}).get("images", {}).values() if p)
        masks.add((presets[kind] or {}).get("images", {}).get("mask"))
    for package in wanted:
        found = map_environment.texture_file(manifest, export_root, package, full=package in masks)
        if found is not None:
            files[package] = str(found)
    for package in {stars["star_map"]} | {info["star_map"] for info in weathers.values() if info["star_map"]}:
        found = map_stars.atlas_file(export_root, package)
        if found is not None:
            files[package] = str(found)
    for package in map_milkyway.wanted(weathers):
        found = map_milkyway.picture_file(export_root, package)
        if found is not None:
            files[package] = str(found)
    return {
        "moons": {package: texture_settings(export_root, package) for package in sorted(moons)},
        "polar_swap": bool(tod_sun.get("day_night_switch_in_polar_day_night")),
        "cloud_presets": presets,
        "stars": stars,
        "entries": [{"start": float(e["start"]), "end": float(e["end"]), "weather": e["weather"]} for e in entries],
        "files": files,
        "cloud_brightness": map_environment.scene_light_brightness(manifest),
        "config_fixed": config_fixed,
        "volumes": volumes,
        "weathers": weathers,
        "choices": choices,
        "angles": [tod_sun.get("tod_sun_vertical_angle"), tod_sun.get("tod_sun_horizon_angle")],
        "limit": float(time_of_day.get("main_light_angle_limit") or DEFAULT_LIMIT),
        "temperature": temperature,
        "level_cube": level_cube(lighting),
        "grading": map_grading.collect(environment, export_root, weathers),
    }


def volume_box(volume):
    """The volume's bounds in game space as ([min x, y, z], [max x, y, z]): its shape's vertices moved by its world
    transform (the volumes are not rotated in the maps read so far; a rotation is applied all the same)."""
    bounds = volume.get("bounds") or {}
    world = bounds.get("world") or {}
    shape = bounds.get("shape") or {}
    points = [v for element in shape.get("ConvexElems") or () for v in element.get("VertexData") or ()]
    if not points or not world:
        return None
    x, y, z, w = world.get("rotation") or (0.0, 0.0, 0.0, 1.0)
    rotation = Quaternion((w, x, y, z))
    location = Vector(world.get("location") or (0.0, 0.0, 0.0))
    scale = Vector(world.get("scale") or (1.0, 1.0, 1.0))
    moved = [location + rotation @ Vector((p["X"] * scale.x, p["Y"] * scale.y, p["Z"] * scale.z)) for p in points]
    return ([min(p[i] for p in moved) for i in range(3)], [max(p[i] for p in moved) for i in range(3)])


def volume_at(data, position):
    """The weather of the highest-priority volume holding `position` (game cm), or None."""
    if position is None:
        return None
    found = None
    for volume in data.get("volumes") or ():
        inside = volume["unbound"] or all(volume["min"][i] <= position[i] <= volume["max"][i] for i in range(3))
        if inside and (found is None or volume["priority"] > found["priority"]):
            found = volume
    return found


def _layered(below, over):
    """`below` with the values `over` gives put over it."""
    merged = dict(below)
    for key, value in over.items():
        if key in ("skybox", "character", "clouds", "milky_pictures", "grading"):
            merged[key] = {**(below.get(key) or {}), **{k: v for k, v in (value or {}).items() if v is not None}}
        elif key == "shadow" and value is not None and below.get("shadow") is not None:
            merged[key] = {k: value[k] if value.get(k) is not None else below["shadow"].get(k) for k in value}
        elif value is not None:
            merged[key] = value
    return merged


def night_glow_at(data, hour, position):
    """True when the weather in effect at `hour` and `position` turns the night glow on all day: the volume's or the
    chosen weather, else any time-of-day weather of the hour. The scene materials then glow as at night."""
    _name, over = override_at(data, position)
    if over.get("night_glow"):
        return True
    weathers = data.get("weathers") or {}
    return any(weight > 0.0 and (weathers.get(w) or {}).get("night_glow")
               for w, weight in blend_weights(data.get("entries") or (), hour))


def override_at(data, position):
    """(name, weather) over the hour at `position`: the volume's weather, with the chosen weather (`data["choice"]`)
    over it; (None, {}) when neither applies. The layered pair is added to `data["weathers"]` under its name."""
    volume = volume_at(data, position)
    weathers = data["weathers"]
    name = volume["weather"] if volume else None
    choice = data.get("choice")
    if not choice or choice not in weathers:
        return name, (weathers.get(name) or {}) if name else {}
    if not name or not weathers.get(name):
        return choice, weathers[choice]
    key = name + "|" + choice
    if key not in weathers:
        weathers[key] = _layered(weathers[name], weathers[choice])
    return key, weathers[key]


# The game's own names of weathers (its weather-control choices), by asset.
GAME_NAMES = {"DA_Weather_LHL_Fog": "Misty", "DA_Weather_LHL_SpcialNight": "Ethereal Starveil",
              "DA_Weather_LHL_Meteor": "Meteor Shower", "DA_Weather_LHL_RainBow": "Prismatic Glow"}
# Words of the asset names, in plain English.
PLAIN_WORDS = {"Spcial": "Special", "Spaciel": "Special", "huodong": "Event", "AfterNoon": "Afternoon",
               "Milkyway": "Milky Way", "RainBow": "Rainbow", "LieYang": "Blazing Sun", "Lizi": "Particles",
               "Migong": "Maze", "ERain": "Energy Rain"}
# Area codes the asset names start with: the game's English area names (to tell apart two weathers of one name).
AREA_CODES = {"LGN": "Ragunna City", "FFSP": "Whisperwind Haven", "AFLD": "Averardo Vault",
              "HSBD": "Fagaceae Peninsula", "LNXT": "Rinascita", "DSTD": "Sanguis Plateaus", "QiQiu": "Septimont",
              "HHA": "Black Shores", "LHL": "Lahai-Roi", "Luoyi": "Roya Frostlands", "MengZhou": "Mengzhou",
              "CXS": "Mt. Firmament"}


def _words(asset):
    """(area code or "", the rest of the words) of a weather asset's name."""
    leaf = asset.rsplit("/", 1)[-1]
    for prefix in ("choice:", "DA_Weather_", "DA_PPV_"):
        leaf = leaf[len(prefix):] if leaf.startswith(prefix) else leaf
    words = leaf.split("_")
    if len(words) > 1 and words[0] in AREA_CODES:
        return words[0], words[1:]
    return "", words


def _plain(word):
    """One asset-name word in plain words: "SpcialNight" -> "Special Night", "Spaciel01" -> "Special 1"."""
    for raw, plain in PLAIN_WORDS.items():
        word = word.replace(raw, plain)
    word = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=[0-9])", " ", word)
    word = re.sub(r"(?<![0-9])0+(?=[0-9])", "", word)
    return word[:1].upper() + word[1:]


def _own_name(asset):
    """A weather's own name: the game's where it has one, else its asset name in plain words
    (`DA_Weather_LNXT_Rainbow` -> "Rainbow", `DA_PPV_huodong_3` -> "Event 3")."""
    leaf = asset.rsplit("/", 1)[-1]
    if leaf in GAME_NAMES:
        return GAME_NAMES[leaf]
    _code, words = _words(asset)
    return " ".join(_plain(w) for w in words)


def _label(choice):
    """A weather's label: the game's own name, else its photo-mode name (Cloudy, Rain, Snow), else its own name (a
    sunny weather of its own too: Normal is the plain one)."""
    leaf = choice["asset"].rsplit("/", 1)[-1]
    name = choice.get("name") or ""
    if leaf in GAME_NAMES or not name or name == "Sunny" or name.startswith("DA_") or name == leaf:
        return _own_name(choice["asset"])
    return name


def choice_items(data):
    """[(identifier, label)] of the Weather switch: Normal, then the weathers by region, each region opened by a
    heading ("", region name). Two weathers of one region and label are told apart by their own name, else by the area
    their asset is named for."""
    choices = sorted((data or {}).get("choices") or [], key=lambda c: c.get("region") or "")
    labels = [_label(c) for c in choices]
    counts = {}
    for choice, label in zip(choices, labels):
        key = (choice.get("region") or "", label)
        counts[key] = counts.get(key, 0) + 1
    items = [(NORMAL, "Normal")]
    region = None
    for choice, label in zip(choices, labels):
        if (choice.get("region") or "") != region:
            region = choice.get("region") or ""
            if region:
                items.append(("", region))
        if counts[(region, label)] > 1:
            own = _own_name(choice["asset"])
            code, _words_ = _words(choice["asset"])
            if own != label:
                label += " (%s)" % own
            elif code and AREA_CODES[code] != region.rsplit(": ", 1)[-1]:
                label += " (%s)" % AREA_CODES[code]
        items.append((choice["id"], label))
    return items


def chosen(data, identifier):
    """The weathers key of the chosen weather, or None for Normal (or a weather this map does not have)."""
    return next((c["asset"] for c in (data or {}).get("choices") or () if c["id"] == identifier), None)


def store(collection, data):
    name = TIME_PREFIX + collection.name
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    text.from_string(json.dumps(data))
    return text


def stored(scene):
    """The time-of-day data of the scene's first chunk that has one, or None."""
    for chunk in map_chunks.chunks(scene):
        text = bpy.data.texts.get(TIME_PREFIX + chunk.name)
        if text is not None:
            try:
                return json.loads(text.as_string())
            except ValueError:
                continue
    text = bpy.data.texts.get(TIME_PREFIX + SCENE_LIGHTING)       # no map in the scene: its own lighting
    if text is not None:
        try:
            return json.loads(text.as_string())
        except ValueError:
            return None
    return None


# ------------------------------------------------------------------- the hour

def blend_weights(entries, hour):
    """[(weather, weight)] at `hour`: the entry that holds it, else the two entries around it, blended linearly in
    time (wrapping round midnight)."""
    for entry in entries:
        if entry["start"] <= hour <= entry["end"]:
            return [(entry["weather"], 1.0)]
    before = min(entries, key=lambda e: (hour - e["end"]) % 24.0)       # the range that ended last
    after = min(entries, key=lambda e: (e["start"] - hour) % 24.0)      # the range that starts next
    gap = (after["start"] - before["end"]) % 24.0
    t = ((hour - before["end"]) % 24.0) / gap if gap > 0 else 0.0
    return [(before["weather"], 1.0 - t), (after["weather"], t)]


def _mix(weights, weathers, key):
    found, total = None, 0.0
    for weather, weight in weights:
        value = (weathers.get(weather) or {}).get(key)
        if value is None or weight <= 0.0:
            continue
        flat = [c for v in value for c in (v if isinstance(v, list) else [v])]
        found = [weight * c for c in flat] if found is None else [a + weight * c for a, c in zip(found, flat)]
        total += weight
    if found is None:
        return None
    return [c / total for c in found]


def colour_of_temperature(kelvin):
    """The engine's colour for a light temperature (Planckian locus to linear BT.709)."""
    t = min(max(kelvin, 1000.0), 15000.0)
    u = (0.860117757 + 1.54118254e-4 * t + 1.28641212e-7 * t * t) / (1.0 + 8.42420235e-4 * t + 7.08145163e-7 * t * t)
    v = (0.317398726 + 4.22806245e-5 * t + 4.20481691e-8 * t * t) / (1.0 - 2.89741816e-5 * t + 1.61456053e-7 * t * t)
    x = 3.0 * u / (2.0 * u - 8.0 * v + 4.0)
    y = 2.0 * v / (2.0 * u - 8.0 * v + 4.0)
    big_x, big_z = x / y, (1.0 - x - y) / y
    return (3.2404542 * big_x - 1.5371385 - 0.4985314 * big_z,
            -0.9692660 * big_x + 1.8760108 + 0.0415560 * big_z,
            0.0556434 * big_x - 0.2040259 + 1.0572252 * big_z)


def is_night(hour):
    return not (DAY_START < hour % 24.0 < DAY_END)


def true_sun(hour, pitch=DEFAULT_PITCH, yaw=DEFAULT_YAW):
    """The direction toward the true sun in game axes at `hour` (the real hour, no limit): where the sky draws it."""
    p, y = math.radians(pitch), math.radians(yaw)
    forward = Vector((math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p)))
    up = Vector((-math.sin(p) * math.cos(y), -math.sin(p) * math.sin(y), math.cos(p)))
    angle = 90.0 + (18.0 - hour) * 15.0
    return -(Quaternion(up, math.radians(angle)) @ forward)


def lamp_of(sun, hour, limit=DEFAULT_LIMIT):
    """The lamp's direction (toward the light, game axes) from the true sun at `hour`: the sun by day, the moon (the
    opposite direction) at night, raised to the limit's height (30 degrees by default) when it is lower than that but
    above the horizon."""
    d = Vector(sun) if is_night(hour) else -Vector(sun)            # the direction the light travels
    d_pitch = math.degrees(math.asin(max(-1.0, min(1.0, d.z))))
    d_yaw = math.degrees(math.atan2(d.y, d.x))
    wrapped = min(max(d_pitch + 360.0 if d_pitch < 0.0 else d_pitch, 0.0), 360.0)
    if wrapped > limit:
        d_pitch = limit - 360.0
        d = Vector((math.cos(math.radians(d_pitch)) * math.cos(math.radians(d_yaw)),
                    math.cos(math.radians(d_pitch)) * math.sin(math.radians(d_yaw)), math.sin(math.radians(d_pitch))))
    return -d


def sun_direction(hour, pitch=DEFAULT_PITCH, yaw=DEFAULT_YAW, limit=DEFAULT_LIMIT):
    """The lamp's direction (toward the light, game axes) at `hour`, by the game's rule."""
    return lamp_of(true_sun(hour, pitch, yaw), hour, limit)


def direction_of(elevation, azimuth):
    e, a = math.radians(elevation), math.radians(azimuth)
    return Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)))


def evaluate(data, hour, position=None):
    """{"sun_dir" (game axes, toward the sun), "sun_color", "sky_light", "cube", "weights", "volume"} at `hour`, for
    a camera at `position` (game cm; None: no volume)."""
    weights = blend_weights(data["entries"], hour)
    weathers = data["weathers"]
    volume = volume_at(data, position)
    over, override = override_at(data, position)
    pitch, yaw = data.get("angles") or (None, None)
    pitch = DEFAULT_PITCH if pitch is None else float(pitch)
    yaw = DEFAULT_YAW if yaw is None else float(yaw)
    limit = data.get("limit", DEFAULT_LIMIT)
    main = max(weights, key=lambda w: w[1])[0]
    fixed = override.get("fixed") or (weathers.get(main) or {}).get("fixed")
    config_fixed = data.get("config_fixed")
    if fixed:
        sky_sun = sun_dir = direction_of(fixed[0], fixed[1])
    elif config_fixed:
        at = config_fixed[2] if config_fixed[2] is not None else hour
        sky_sun = true_sun(at, config_fixed[0], config_fixed[1])
        sun_dir = lamp_of(sky_sun, at, limit)
    else:
        sky_sun = true_sun(hour, pitch, yaw)
        sun_dir = lamp_of(sky_sun, hour, limit)
    main_light = override.get("main") or _mix(weights, weathers, "main")
    own_tint = override.get("main_tint")
    if main_light is not None and own_tint and not override.get("main"):
        # Only the colour is the weather's own: the hour's brightness with the weather's colour.
        top = max(own_tint) or 1.0
        main_light = [max(main_light) * c / top for c in own_tint]
    sun_color = None
    if main_light is not None:
        tint = colour_of_temperature(data["temperature"]) if data.get("temperature") else (1.0, 1.0, 1.0)
        sun_color = [c * k / math.pi for c, k in zip(main_light, tint)]
    cube = override.get("cube")
    cube = [c for colour in cube for c in colour] if cube else _mix(weights, weathers, "cube")
    sky = {}
    own = (override.get("skybox") if "layer" in override else override.get("skybox_layer")) or {}
    for key in [k for _f, k, _c, _d in SKY_FIELDS + CLOUD_FIELDS + FOG_FIELDS + VOLUME_FIELDS + STAR_FIELDS] + [TOP_ALPHA] + list(
            map_milkyway.KEYS):
        table = {w: {"v": ((weathers.get(w) or {}).get("skybox") or {}).get(key)} for w, _weight in weights}
        sky[key] = own[key] if own.get(key) is not None else _mix(weights, table, "v")
    milky_pictures, milky_on = map_milkyway.resolve((weathers.get(main) or {}).get("milky_pictures"),
                                                    override.get("milky_pictures"))
    return {
        "sun_dir": sun_dir,
        "sky_sun": sky_sun,
        "sky": sky,
        "polar_swap": 1.0 if data.get("polar_swap") and is_night(hour) else 0.0,
        "moon": moon_at(data, hour, over, main),
        "cloud_type": override.get("cloud_type") or (weathers.get(main) or {}).get("cloud_type"),
        "star_v2": next((v for v in (override.get("star_v2"), (weathers.get(main) or {}).get("star_v2"))
                         if v is not None), None),
        "milky_pictures": milky_pictures,
        "milky_on": milky_on,
        "star_map": override.get("star_map") or (weathers.get(main) or {}).get("star_map")
        or (data.get("stars") or {}).get("star_map"),
        "clock_hour": hour % 24.0,
        "sun_color": sun_color,
        "sky_light": override.get("sky") or _mix(weights, weathers, "sky"),
        "sky_tint": override.get("sky_tint") or _mix(weights, weathers, "sky_tint"),
        "cube": [cube[i:i + 3] for i in range(0, len(cube), 3)] if cube else None,
        "weights": weights,
        "volume": volume["weather"] if volume else None,
        "choice": data.get("choice"),
        "weather": over or main,
        "knee": map_shadow_edge.at(weights, weathers, over),
    }


def moon_at(data, hour, volume_weather, main):
    """The moon picture at `hour` (package path): the volume's weather's, else the main weather's, else the one set
    last before the hour in the day's order, else the game's default moon."""
    weathers = data["weathers"]
    for weather in (volume_weather, main):
        moon = (weathers.get(weather) or {}).get("moon") if weather else None
        if moon:
            return moon
    entries = sorted(data["entries"], key=lambda e: (hour - e["start"]) % 24.0)       # the latest start first
    for entry in entries:
        moon = (weathers.get(entry["weather"]) or {}).get("moon")
        if moon:
            return moon
    return MOON_DEFAULT


# ------------------------------------------------------------------- the scene

def sun_lamp(scene, create=True):
    for obj in scene.objects:
        if obj.type == "LIGHT" and obj.get(SUN_TAG):
            return obj
    if not create:
        return None
    light = bpy.data.lights.new(SUN_NAME, "SUN")
    obj = bpy.data.objects.new(SUN_NAME, light)
    obj[SUN_TAG] = True
    scene.collection.objects.link(obj)
    return obj


def write_sun_dir(scene, lamp=None):
    lamp = lamp or sun_lamp(scene, create=False)
    if lamp is None:
        return None
    toward = (lamp.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    scene["ww_sun_dir"] = tuple(toward)
    return toward


def apply(scene, hour=None):
    """Set the scene to `hour` (default: the scene's hour). Returns the values written, or None without map data."""
    data = stored(scene)
    if data is None:
        return None
    hour = float(getattr(scene, HOUR, 12.0)) if hour is None else hour
    camera = scene.camera
    position = None
    if camera is not None:
        position = map_space.game_position(camera.matrix_world.translation, scene.get(map_space.ORIGIN_TAG))
    data["choice"] = chosen(data, getattr(scene, WEATHER, NORMAL))
    values = evaluate(data, hour, position)
    if values["cube"] is None and data.get("level_cube"):
        values["cube"] = [list(c) for c in data["level_cube"]]
    interior = map_interior.on(scene)
    lamp = sun_lamp(scene)
    toward = Vector(map_space.direction(tuple(values["sun_dir"]))).normalized()
    rotation = Vector((0.0, 0.0, 1.0)).rotation_difference(toward)
    scene[LAMP_SET] = tuple(toward)                 # before the lamp moves: its handler must not take it as a hand turn
    lamp.matrix_world = Matrix.Translation(lamp.matrix_world.translation) @ rotation.to_matrix().to_4x4()
    light = lamp.data
    light.angle = SUN_ANGLE
    light.specular_factor = 0.0
    light.use_shadow = True
    if values["sun_color"] is not None:
        strength = float(getattr(scene, SUN_STRENGTH, 1.0))
        values["sun_color"] = [c * strength for c in values["sun_color"]]
        top = max(values["sun_color"]) or 1.0
        light.color = [c / top for c in values["sun_color"]] if top > 0 else (1.0, 1.0, 1.0)
        light.energy = math.pi * max(top, 0.0)
        scene["ww_color_sun"] = (0.0, 0.0, 0.0) if interior else tuple(values["sun_color"])
    if values["sky_light"] is not None:
        scene["ww_sky_light"] = tuple(values["sky_light"])
    if values["sky_tint"] is not None:
        scene[SKY_TINT] = tuple(values["sky_tint"])
    for i, colour in enumerate(values["cube"] or ()):
        scene["ww_ambient_cube_%d" % i] = tuple(colour)
    write_sky(scene, values)
    map_shadow_edge.write(scene, values["knee"])
    apply_surroundings(scene, data, values)
    values["interior"] = map_interior.apply(scene, lamp)
    from . import map_lights
    map_lights.update_shadows(scene)
    values["character"] = map_charlight.apply(scene, data, hour, values["sun_dir"])
    values["grading"] = map_grading.apply(scene, data, hour, position)
    map_fog.write_base_height(scene)
    map_fog.write_camera_height(scene)
    night = not (DAY_START < hour % 24.0 < DAY_END)
    values["night_glow"] = night_glow_at(data, hour, position)
    if getattr(scene, DAY_NIGHT_FOLLOWS, False):
        scene["ww_day_night"] = 1.0 if night or values["night_glow"] else 0.0
        scene["ww_day_night_smooth"] = scene["ww_day_night"]
    elif values["night_glow"]:
        scene["ww_day_night"] = 1.0
        scene["ww_day_night_smooth"] = 1.0
    bpy.context.view_layer.update()
    write_sun_dir(scene, lamp)
    map_fog.refresh(scene)
    if getattr(scene, STATE_FOLLOWS, True):
        from . import map_states
        want = "night" if night else "day"
        if getattr(scene, map_states.STATE, "default") != want:
            setattr(scene, map_states.STATE, want)
    return values


def write_sky(scene, values):
    """The sky's values for the scene: the true sun, the polar swap and the sky settings. A value no weather sets and
    the game has no default for is taken off the scene, so the sky's own noon value shows."""
    scene[SKY_SUN] = tuple(Vector(map_space.direction(tuple(values["sky_sun"]))).normalized())
    scene[POLAR_SWAP] = float(values["polar_swap"])
    scene[CLOCK_HOUR] = float(values["clock_hour"])
    if values.get("star_v2") is not None:
        scene[STAR_V2] = float(values["star_v2"])
    elif STAR_V2 in scene:
        del scene[STAR_V2]
    map_milkyway.write(scene, values.get("milky_on"))
    missing = []
    for key, value in values["sky"].items():
        if value is None:
            missing.append(key)
            if key in scene:
                del scene[key]
        else:
            scene[key] = tuple(value) if len(value) > 1 else float(value[0])
    values["sky_missing"] = missing
    return missing


def apply_surroundings(scene, data, values):
    """The clouds, the world and the moon of the weather in force: a volume's weather where it sets them, else the
    hour's."""
    weathers = data["weathers"]
    hourly = max(values["weights"], key=lambda w: w[1])[0]
    clouds = dict((weathers.get(hourly) or {}).get("clouds") or {})
    clouds.update((weathers.get(values["weather"]) or {}).get("clouds") or {})
    files = data.get("files") or {}
    texture = files.get(clouds.get("texture") or map_environment.CLOUD_DEFAULT)
    map_environment.apply_clouds(scene, clouds, data.get("cloud_brightness", map_environment.DISABLED_BRIGHTNESS),
                                 None, texture)
    moon = values.get("moon")
    settings = (data.get("moons") or {}).get(moon) or {}
    values["moon_image"] = map_environment.apply_moon(files.get(moon) if moon else None, settings)
    cube = (weathers.get(values["weather"]) or {}).get("sky_cube") or (weathers.get(hourly) or {}).get("sky_cube")
    values["sky_world"] = map_environment.apply_sky_world(scene) is not None
    values["sky_cube"] = map_environment.apply_sky_cube(scene, files.get(cube) if cube else None)
    kind = values.get("cloud_type")
    star_map = values.get("star_map")
    values["stars"] = map_stars.apply(star_map, files, data.get("stars")) if star_map else {}
    values["milky_way"] = map_milkyway.apply(values.get("milky_pictures"), files)
    values["cloud_layer"] = map_cloud_layer.apply(scene, (data.get("cloud_presets") or {}).get(kind) if kind else None,
                                                  files)
    if not values["sky_world"]:
        map_environment.apply_world(scene, files.get(cube) if cube else None,
                                    tuple(values["sky_light"]) if values.get("sky_light") else (0.3, 0.4, 0.5))


@persistent
def _follow_lamp(scene, depsgraph=None):
    """Keep `ww_sun_dir` on the Sun lamp when it is turned by hand, and the sky's sun with it."""
    for update in (depsgraph.updates if depsgraph is not None else ()):
        if update.is_updated_transform and getattr(update.id, "get", None) and update.id.get(SUN_TAG):
            toward = write_sun_dir(scene)
            given = scene.get(LAMP_SET)
            if toward is not None and (given is None or (Vector(given) - toward).length > 1e-5):
                scene[SKY_SUN] = tuple(toward)
            return


_ITEMS = []                                     # the switch's items, kept alive for Blender


def _weather_items(self, context):
    """The switch's items; each keeps its weather's number, so a saved choice survives a changed list."""
    items = choice_items(stored(self) if isinstance(self, bpy.types.Scene) else None)
    _ITEMS[:] = [("", label, "") if not identifier else
                 (identifier, label, "", 0 if identifier == NORMAL else int(identifier) if identifier.isdigit()
                  else zlib.crc32(identifier.encode("utf-8")) & 0x7FFFFFFF)
                 for identifier, label in items]
    return _ITEMS


def _hour_changed(self, context):
    apply(self)


def _weather_changed(self, context):
    from . import map_rain
    map_rain.set_for_weather(self, dict(choice_items(stored(self))).get(getattr(self, WEATHER, NORMAL)))
    apply(self)


def register():
    scene = bpy.types.Scene
    setattr(scene, HOUR, bpy.props.FloatProperty(
        name="Hour", default=12.0, min=0.0, max=24.0, step=25, precision=2, update=_hour_changed,
        description="Time of day the map's sun, sky, fog and ambient light are set to. The fog is worked out from the "
                    "scene camera's position, so a viewport far from the scene camera shows much thicker fog: look "
                    "through the scene camera or move the viewport near it. Blender-side control"))
    setattr(scene, WEATHER, bpy.props.EnumProperty(
        name="Weather", items=_weather_items, update=_weather_changed,
        description="Which of the weathers the map's area allows the hour is shown in: Normal is the map's own "
                    "weather; the others go over it, as in the game's photo mode. Blender-side control"))
    setattr(scene, SUN_STRENGTH, bpy.props.FloatProperty(
        name="Sun Strength", default=1.0, min=0.0, soft_max=4.0, update=_hour_changed,
        description="Multiplier on the map's sun: the Sun lamp and the sun colour the scene materials read. "
                    "Blender-side control"))
    setattr(scene, map_interior.USE, bpy.props.BoolProperty(
        name="Interior Lighting", default=False, update=_hour_changed,
        description="Light a closed room from its own light: no sun, the ambient light on every surface, more lamp "
                    "shadows (in the viewport too) and the reflection probes. Blender-side control"))
    setattr(scene, STATE_FOLLOWS, bpy.props.BoolProperty(
        name="Day and Night Layers Follow the Hour", default=True, update=_hour_changed,
        description="Switch the map's day and night layers with the hour (day 6:00-18:00). Blender-side control"))
    setattr(scene, DAY_NIGHT_FOLLOWS, bpy.props.BoolProperty(
        name="Night Lighting Follows the Hour", default=True, update=_hour_changed,
        description="Set the scene materials' day / night switch from the hour (lit windows and night glows). "
                    "On by default, so a night import also lights the windows and glows. Blender-side control"))
    if _follow_lamp not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_follow_lamp)


def unregister():
    if _follow_lamp in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_follow_lamp)
    for name in (HOUR, WEATHER, SUN_STRENGTH, map_interior.USE, STATE_FOLLOWS, DAY_NIGHT_FOLLOWS):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)

