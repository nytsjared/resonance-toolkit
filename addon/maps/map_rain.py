"""Rain on the map: one amount, 0 (dry) to 1 (the game's rain), that wets the scene materials and the characters.

* The scene materials read their rain values (ripples, wet roughness, wet darkening) from scene properties that nothing
  else writes, so a map is dry. The amount scales the values of the game's rain frame: ripple strength 1.5, ripple
  normal 1, wet roughness density 0.82 and mix 0.18, the wetting terms (0.82, 0.18). At 0 the properties are removed,
  so the map is exactly as it is without rain.
* The same amount is the characters' scene rain (`ww_rain_intensity`), so a character with Follow scene rain is as wet
  as the ground.
* Picking a rainy weather sets the amount to 1, any other weather to 0; after that the amount is free (a slider, keys,
  a driver). The wetting that builds up after the rain starts is not part of it: the game's value for it is not known.
"""

import bpy
from bpy.app.handlers import persistent

AMOUNT = "ww_map_rain"
ANGLE = "ww_map_rain_angle"
CHARACTER = "ww_rain_intensity"
MARK = "ww_map_rain_written"
# the values of the game's rain frame, by scene property; the amount multiplies them
FULL = {
    "ww_rain_ripple_intensity": 1.5,
    "ww_rain_ripple_normal_intensity": 1.0,
    "ww_rain_gradual_x": 1.0,
    "ww_rain_lerp_z": 0.82,
    "ww_rain_lerp_w": 0.18,
    "ww_roughness_density": 0.82,
    "ww_mix_roughness": 0.18,
}
NOT_RAIN = ("rainbow", "energy", "prismatic", "black")


def values(amount):
    """{property: value} for `amount`; empty at 0 (the properties are left off)."""
    amount = min(max(float(amount), 0.0), 1.0)
    if amount <= 0.0:
        return {}
    result = {name: full * amount for name, full in FULL.items()}
    result[CHARACTER] = amount
    return result


def is_rainy(label):
    """Whether a weather's name is a rain (not a rainbow, energy rain or black rain)."""
    text = (label or "").lower()
    return "rain" in text and not any(word in text for word in NOT_RAIN)


def apply(scene):
    """Write the amount's values to the scene; remove them again at 0. Returns the values."""
    wanted = values(getattr(scene, AMOUNT, 0.0))
    if wanted:
        for name, value in wanted.items():
            if scene.get(name) != value:
                scene[name] = value
        scene[MARK] = True
    elif scene.get(MARK):
        for name in list(FULL) + [CHARACTER, MARK]:
            if name in scene:
                del scene[name]
    from . import map_rain_fall
    map_rain_fall.apply(scene)
    return wanted


def set_for_weather(scene, label):
    """A weather was picked: 1 for a rain, 0 for the others."""
    setattr(scene, AMOUNT, 1.0 if is_rainy(label) else 0.0)


def _changed(self, context):
    apply(self)


@persistent
def _follow_keys(*_args):
    """Keys and drivers do not run the property's update: write the values again on each frame."""
    for scene in bpy.data.scenes:
        if hasattr(scene, AMOUNT) and (scene.get(MARK) or getattr(scene, AMOUNT, 0.0) > 0.0):
            apply(scene)


def _angle_changed(self, context):
    from . import map_rain_fall
    map_rain_fall.apply(self)


def register():
    setattr(bpy.types.Scene, AMOUNT, bpy.props.FloatProperty(
        name="Rain", default=0.0, min=0.0, max=1.0, update=_changed,
        description="How much it rains on the map: the scene materials show ripples and wet ground, and characters "
                    "that follow the scene rain get wet. 0 is dry; picking a rainy weather sets it to 1. Can be "
                    "keyed. Blender-side control"))
    from . import map_rain_fall
    setattr(bpy.types.Scene, ANGLE, bpy.props.FloatProperty(
        name="Rain Angle", subtype="ANGLE", default=map_rain_fall.ANGLE, min=-1.2, max=1.2, update=_angle_changed,
        description="How far the falling rain slants from straight down; a negative angle slants it the other way. "
                    "Blender-side control"))
    for handlers in (bpy.app.handlers.frame_change_post, bpy.app.handlers.load_post):
        if _follow_keys not in handlers:
            handlers.append(_follow_keys)


def unregister():
    for handlers in (bpy.app.handlers.frame_change_post, bpy.app.handlers.load_post):
        if _follow_keys in handlers:
            handlers.remove(_follow_keys)
    for name in (AMOUNT, ANGLE):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
