"""Characters lit from the map: the character light colours and direction of the weather in force.

Behind the World option of the Colors sections, off by default: on the scene (every character without colours of its
own) or on one character. The game turns the blended weather into the
character light in three steps:

1. **Blend.** The hour's weathers are blended, and a weather volume holding the character goes over them. Only the
   fields a weather marks replace what is there; the rest keep the value so far, which starts at the field's default.
2. **Time-of-day colours.** From the blended main light and sky light:
   - back = the sky light / pi, its perceived brightness kept within 0.4..1, then moved 40 % toward its grey;
   - front = the main light / pi, its perceived brightness kept within 0..0.57, plus back.
3. **The weather's own colours.** They replace those by the character weight w:
   - shadow colour = lerp(back, ambient colour, w);
   - light colour = lerp(front, main light colour, w);
   - rim tint = lerp(main light, rim colour, w);
   - light yaw = lerp(the sun's yaw, the weather's angle, w), with the light 30 degrees up. A weather that sets no
     angle (the open world's) leaves the light on the sun's yaw; interiors set one.
4. **The mix.** Each colour is then multiplied by lerp(1, its time-of-day value, m), m the weather's
   `MixCharacterLightingIntensity` (0 when unmarked, which leaves step 3 as it is): the shadow colour by back, the light
   colour by front, the rim tint by the main light. Interiors use it (0.9, 1.0) to dim the character with the room.

Scene World on: the scene's Shadow Color, Light Color and Rim Tint and the `Light Direction` object follow the hour;
off, they go back to what they were. A character with its own colours keeps them. Character World on: the same three
colours are written on the character's meshes (its own colours, from the weather volume where it stands) and it gets a
light direction of its own that follows the hour; off, both go and it follows the scene again. Follow the Sun off (scene
or character) keeps the colours coming from the map and leaves the light direction where the user puts it. Ambient Color stays the
user's in both. The weather's skin scattering intensity is reported, not written: it is a value of each character
material.

Exact (read from the game): steps 2 and 3, the luminance grey and the yaw. Measured, step 4: in game values of two
interiors the rim tint and the direction match exactly, the shadow and light colours within 7 % (the rule's are a
little brighter; the part left is not known). Inferred:
- the perceived brightness measure (sqrt(0.299 R² + 0.587 G² + 0.114 B²));
- the field defaults (weight 0, mix 0, colours white, scattering 1; the main light colour, the rim colour
  and the scattering are confirmed in game);
- the linear blend over the hour and the volume pick (the highest-priority volume holding the character, no blend
  radius).
"""

import json
import math

import bpy
from mathutils import Vector

from ..core import multi
from ..shading import scene_colors
from . import map_space

SWITCH = "ww_colors_world"              # scene: the scene's colours from the map
CHARACTER = scene_colors.WORLD          # armature: this character's colours from the map
MADE_LIGHT = "ww_colors_world_light"    # armature: its own light was made by World
SAVED = "ww_map_charlight_saved"        # scene: what the switch replaced, as JSON
VALUES = "ww_map_charlight_values"      # scene: what the switch wrote and where it came from, as JSON
FOLLOW = "ww_map_light_follows_sun"     # scene and armature: World turns the light direction too
INV_PI = 0.318317
ELEVATION = 30.0
FIELDS = {                              # weather field -> (key, default)
    "CustomCharacterLightingIntensity": ("weight", 0.0),
    "LightHorizontalAngle": ("yaw", 0.0),
    "CharacterAmbientColor": ("ambient", (1.0, 1.0, 1.0)),
    "CharacterMainLightColor": ("main", (1.0, 1.0, 1.0)),
    "CharacterRimColor": ("rim", (1.0, 1.0, 1.0)),
    "CharacterSSSIntensity": ("sss", 1.0),
    "MixCharacterLightingIntensity": ("mix", 0.0),
}
DEFAULTS = {key: default for key, default in FIELDS.values()}
COLOURS = ("shadow", "light", "rim")


# ------------------------------------------------------------------- the rule

def character_fields(setting):
    """{key: value} of the fields a weather's character setting marks (a marked field without a value has its
    default); unmarked fields are left out."""
    found = {}
    for field, (key, default) in FIELDS.items():
        if not (setting or {}).get("bOverride_" + field):
            continue
        value = setting.get(field)
        if isinstance(value, dict):
            value = (float(value.get("R", 0.0)), float(value.get("G", 0.0)), float(value.get("B", 0.0)))
        elif value is not None:
            value = float(value)
        found[key] = list(value) if isinstance(value, tuple) else (value if value is not None else default)
    return found


def blend(weights, weathers, override=None):
    """The character fields at the hour: each entry's marked fields over the defaults, blended by the entries'
    weights, then the volume weather's marked fields over them."""
    blended = {}
    for key, default in DEFAULTS.items():
        total, value = 0.0, None
        for weather, weight in weights:
            own = ((weathers.get(weather) or {}).get("character") or {}).get(key, default)
            own = list(own) if isinstance(own, (list, tuple)) else [own]
            value = [weight * c for c in own] if value is None else [v + weight * c for v, c in zip(value, own)]
            total += weight
        if value is None or total <= 0.0:
            value = list(default) if isinstance(default, tuple) else [default]
        else:
            value = [c / total for c in value]
        blended[key] = value if isinstance(default, tuple) else value[0]
    # The angle: a weather that does not set one leaves the light on the sun's yaw. `yaw_share` is the weight of the
    # weathers that set one; `yaw` their blended angle (None when none does).
    total = sum(weight for _w, weight in weights)
    marked = [(weight, (weathers.get(w) or {}).get("character") or {}) for w, weight in weights]
    marked = [(weight, own["yaw"]) for weight, own in marked if "yaw" in own]
    share = sum(weight for weight, _y in marked)
    blended["yaw"] = sum(weight * y for weight, y in marked) / share if share > 0.0 else None
    blended["yaw_share"] = share / total if total > 0.0 else 0.0
    for key, value in ((override or {}).get("character") or {}).items():
        blended[key] = value
        if key == "yaw":
            blended["yaw_share"] = 1.0
    return blended


def perceived(colour):
    r, g, b = colour
    return math.sqrt(0.299 * r * r + 0.587 * g * g + 0.114 * b * b)


def clamp_brightness(colour, low, high):
    """The colour with its perceived brightness kept within low..high, its hue and saturation kept (black becomes the
    grey of the clamped brightness)."""
    p = perceived(colour)
    q = min(max(p, low), high)
    if p <= 0.0:
        return [q, q, q]
    return [c * q / p for c in colour]


def desaturate(colour, amount):
    """Moved `amount` toward its luminance grey (0.3 / 0.59 / 0.11)."""
    grey = 0.3 * colour[0] + 0.59 * colour[1] + 0.11 * colour[2]
    return [c + amount * (grey - c) for c in colour]


def lerp(a, b, t):
    if isinstance(a, (list, tuple)):
        return [x + t * (y - x) for x, y in zip(a, b)]
    return a + t * (b - a)


def yaw_of(toward_sun):
    """The yaw of a toward-the-sun vector in game axes, degrees in -180..180."""
    return math.degrees(math.atan2(toward_sun[1], toward_sun[0]))


def direction(yaw, elevation=ELEVATION):
    """The toward-the-light vector in game axes for a yaw and an elevation in degrees."""
    y, e = math.radians(yaw), math.radians(elevation)
    return [math.cos(e) * math.cos(y), math.cos(e) * math.sin(y), math.sin(e)]


def character_light(main, sky, fields, sun_yaw):
    """{"shadow", "light", "rim" (linear RGB), "yaw" (degrees), "direction" (game axes, toward the light), "sss"}
    from the blended main light (tint x intensity), sky light (colour x intensity) and character fields."""
    main = list(main or (0.0, 0.0, 0.0))
    sky = list(sky or (0.0, 0.0, 0.0))
    back = desaturate(clamp_brightness([c * INV_PI for c in sky], 0.4, 1.0), 0.4)
    front = [f + b for f, b in zip(clamp_brightness([c * INV_PI for c in main], 0.0, 0.57), back)]
    w, m = fields["weight"], fields.get("mix", 0.0)
    angle = fields.get("yaw")
    target = sun_yaw if angle is None else lerp(sun_yaw, angle, fields.get("yaw_share", 1.0))
    yaw = lerp(sun_yaw, target, w)

    def mixed(colour, time_of_day):
        return [c * lerp(1.0, t, m) for c, t in zip(colour, time_of_day)]

    return {
        "shadow": mixed(lerp(back, fields["ambient"], w), back),
        "light": mixed(lerp(front, fields["main"], w), front),
        "rim": mixed(lerp(main, fields["rim"], w), main),
        "yaw": yaw,
        "direction": direction(yaw),
        "sss": lerp(1.0, fields["sss"], w),
    }


# ------------------------------------------------------------------- the scene

def game_position(obj):
    """An object's place in game cm."""
    scene = obj.users_scene[0] if obj.users_scene else None
    return map_space.game_position(obj.matrix_world.translation, scene.get(map_space.ORIGIN_TAG) if scene else None)


def character_position(scene):
    """Where the character stands, in game cm: the active object's character, else the first character in the scene,
    else the camera; None without any."""
    layer = bpy.context.view_layer if bpy.context.scene == scene else (scene.view_layers[0] if scene.view_layers
                                                                      else None)
    active = layer.objects.active if layer else None      # the passed scene's own, not the active scene's
    while active is not None and not (active.type == "ARMATURE" and multi.character_of(active)):
        active = active.parent
    armature = active or next((o for o in scene.objects if o.type == "ARMATURE" and multi.character_of(o)), None)
    holder = armature or scene.camera
    return game_position(holder) if holder is not None else None


def evaluate(data, hour, scene, sun_dir, position=None):
    """The character light at `hour` for a character at `position` (default: the character in `scene`), or None when
    the map's data has no character fields (imported before they were read)."""
    from . import map_time
    weathers = data["weathers"]
    if not any("character" in w for w in weathers.values()):
        return None
    weights = map_time.blend_weights(data["entries"], hour)
    over, override = map_time.override_at(data, position if position is not None else character_position(scene))
    main = override.get("main") or map_time._mix(weights, weathers, "main")
    sky = override.get("sky") or map_time._mix(weights, weathers, "sky")
    found = character_light(main, sky, blend(weights, weathers, override), yaw_of(sun_dir))
    found["volume"] = over
    return found


def _save(scene):
    """Keep what the switch replaces: the scene colours (None where unset) and the light object's rotation."""
    light = multi.light_direction(scene)
    saved = {"colours": {c: list(scene[scene_colors.prop_name(c)]) if scene_colors.prop_name(c) in scene else None
                         for c in COLOURS},
             "rotation": list(light.rotation_euler) if light is not None else None}
    scene[SAVED] = json.dumps(saved)


def restore(scene):
    """Put back what the switch replaced."""
    if SAVED not in scene:
        return
    saved = json.loads(scene[SAVED])
    for colour, value in saved["colours"].items():
        name = scene_colors.prop_name(colour)
        if value is None:
            if name in scene:
                del scene[name]
        else:
            scene[name] = value
    light = multi.light_direction(scene)
    if light is not None and saved.get("rotation"):
        light.rotation_euler = saved["rotation"]
    del scene[SAVED]
    if VALUES in scene:
        del scene[VALUES]
    scene.update_tag()


def aim(light, found):
    """Turn a light empty so its -Z points toward the character light."""
    toward = Vector(map_space.direction(tuple(found["direction"]))).normalized()
    light.rotation_euler = Vector((0.0, 0.0, -1.0)).rotation_difference(toward).to_euler()


def world_characters(scene):
    return [o for o in scene.objects if o.type == "ARMATURE" and o.get(CHARACTER)]


def apply(scene, data, hour, sun_dir):
    """Write the character light at `hour` for the scene when its World option is on, and for each character whose
    World option is on. Returns what the scene got (else the first character's), or None."""
    from ..shading import own_light
    scene_found = None
    if getattr(scene, SWITCH, False):
        scene_found = evaluate(data, hour, scene, sun_dir)
        if scene_found is not None:
            if SAVED not in scene:
                _save(scene)
            for colour in COLOURS:
                scene_colors.set_scene_color(scene, colour, scene_found[colour])
            light = multi.light_direction(scene)
            if light is not None and getattr(scene, FOLLOW, True):
                aim(light, scene_found)
            scene[VALUES] = json.dumps({"hour": hour, "volume": scene_found["volume"], "yaw": scene_found["yaw"],
                                        "sss": scene_found["sss"], "light_object": light is not None})
    first = None
    for armature in world_characters(scene):
        found = evaluate(data, hour, scene, sun_dir, game_position(armature))
        if found is None:
            continue
        for colour in COLOURS:
            scene_colors.set_own_color(armature, colour, found[colour])
        light = own_light.own(armature)
        if light is not None and getattr(armature, FOLLOW, True):
            aim(light, found)
        armature[VALUES] = json.dumps({"hour": hour, "volume": found["volume"], "yaw": found["yaw"],
                                       "sss": found["sss"]})
        first = first or found
    return scene_found or first


def _switched(self, context):
    if getattr(self, SWITCH, False):
        from . import map_time
        map_time.apply(self)
    else:
        restore(self)


def is_world(armature):
    return bool(armature is not None and armature.get(CHARACTER))


def set_world(armature, on, scene, keep=False):
    """A character's World option. On: it gets a light direction of its own (unless it has one) and its shadow
    colour, light colour and rim tint follow the map. Off: the light made for it goes; its colours go too, or with
    `keep` they stay as its own colours."""
    from ..shading import own_light
    from . import map_time
    if on:
        if is_world(armature):
            return
        armature[CHARACTER] = True
        if own_light.own(armature) is None:
            own_light.set_own(armature, True, scene)
            if own_light.own(armature) is not None:
                armature[MADE_LIGHT] = True
        map_time.apply(scene)
        return
    if not is_world(armature):
        return
    for key in (CHARACTER, VALUES):
        if key in armature:
            del armature[key]
    if armature.get(MADE_LIGHT):
        del armature[MADE_LIGHT]
        own_light.set_own(armature, False, scene)
    if not keep:
        scene_colors.set_own(armature, False, scene)


def register():
    setattr(bpy.types.Scene, SWITCH, bpy.props.BoolProperty(
        name="World Colors", default=False, update=_switched,
        description="Every character without colours of its own takes its shadow colour, light colour, rim tint and "
                    "light direction from the map's weather at the hour, as in the game; Ambient Color stays yours. "
                    "Off puts back the colours and direction set before. Blender-side control"))
    for owner in (bpy.types.Scene, bpy.types.Object):
        setattr(owner, FOLLOW, bpy.props.BoolProperty(
            name="Follow the Sun", default=True, update=_follow_changed,
            description="With World colours, the light direction turns with the sun (or holds the angle a weather "
                        "sets, as indoors). Off keeps the colours from the map and leaves the light direction to you. "
                        "Blender-side control"))


def _follow_changed(self, context):
    from . import map_time
    map_time.apply(context.scene)


def unregister():
    for owner in (bpy.types.Scene, bpy.types.Object):
        if hasattr(owner, FOLLOW):
            delattr(owner, FOLLOW)
    if hasattr(bpy.types.Scene, SWITCH):
        delattr(bpy.types.Scene, SWITCH)
