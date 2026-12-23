"""A map moved to another scene: the character setup opens its own scene and links the user's collections into it.

The map's settings live on the scene it was imported into (the layer choices, the hour, the origin, the grass, the
level-of-detail and foliage settings, the sun and sky values the materials and the sky read, the shadow steps).
`carry` copies them to the new scene and applies them there, so the map looks the same: the same layers shown, the
same hour, the same sky, the same soft shadows.
"""

from . import map_chunks, map_grass, map_grass_wind, map_occluder, map_states, map_time

PREFIXES = ("ww_map_", "ww_cloud_", "ww_shadow_knee", "ww_ambient_cube_", "ww_sky_", "ww_derived_")
VALUES = ("ww_sun_dir", "ww_color_sun", "ww_day_night", "ww_day_night_smooth", "ww_scene_value_sources")
LEFT = ("ww_map_charlight_saved", "ww_map_charlight_values")    # belong to the old scene's own World colours switch
EEVEE = ("shadow_step_count", "shadow_ray_count")                # raised, never lowered


def carried_keys(previous):
    """The values the map wrote on the scene for its materials and its own use."""
    return [key for key in previous.keys()
            if (key.startswith(PREFIXES) or key in VALUES) and key not in LEFT]


def carried_settings(scene):
    """The map's settings on the scene's panel (the hour, the layer state, the grass, the culling and detail)."""
    return [p.identifier for p in scene.bl_rna.properties
            if p.identifier.startswith(PREFIXES) and not p.is_readonly and p.identifier not in LEFT]


def carry(previous, scene):
    """Copy the map settings of `previous` to `scene` and apply them there. Returns the number of settings copied,
    0 when `scene` holds no map."""
    if not map_chunks.chunks(scene):
        return 0
    keys = carried_keys(previous)
    for key in keys:
        value = previous[key]
        scene[key] = value.to_dict() if hasattr(value, "to_dict") else (
            value.to_list() if hasattr(value, "to_list") else value)
    settings = 0
    for name in carried_settings(previous):
        value = getattr(previous, name)
        if getattr(scene, name) != value:
            setattr(scene, name, value)
            settings += 1
    old, new = getattr(previous, "eevee", None), getattr(scene, "eevee", None)
    if old is not None and new is not None:
        for name in EEVEE:
            if getattr(new, name) < getattr(old, name):
                setattr(new, name, getattr(old, name))
    map_states.apply(scene)
    map_occluder.refresh(scene)           # the new scene's layers: the stand-in excluded where the map is drawn
    map_grass.apply(scene)
    map_grass_wind.apply(scene)
    map_time.apply(scene)
    return len(keys) + settings
