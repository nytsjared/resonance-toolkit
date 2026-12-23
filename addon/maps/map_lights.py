"""The map's lights: point, spot and rect lights as Blender lights, in the collection of their data layers.

The level's directional and sky lights are not made: the scene has one sun, set by the time of day; nor are lamps
the game marks as lighting nothing (`bAffectsWorld` off).

Shadows: in the viewport no lamp casts one (a shadowed lamp costs several times an unshadowed one; the sun keeps its
shadow). In a render a lamp casts one as the game does: only lamps the game sets to cast shadows, and only within the
game's shadow distance of the camera (its spot shadow distance, else its movable-light shadow distance, else
`FALLBACK_SHADOW` metres, counted in the report), at most `SHADOWED` of them, the nearest. Render handlers switch the
shadows on for the render and off after it; a frame-change handler keeps the choice current while the camera moves.
With Interior Lighting on (`map_interior`) the sun is out, so up to `INTERIOR_SHADOWED` lamps cast shadows, in the
viewport as well as in a render.

Like the game, each lamp is drawn only within its draw distance of the camera, at any hour: the game sorts its lamps
into five distance classes (50, 130, 200, 700 and 900 m), and a lamp with its own maximum draw distance uses that. A
lamp farther away is hidden (in the viewport and the render); Lamp Range scales every distance. This keeps the lamps
of a large map within EEVEE's light and shadow budget.

Strength: the game stores a unitless intensity; its lamps fade as (1 - (d/R)^2)^e out to their radius R, with no
inverse square. A Blender lamp fades with the inverse square, so it can match the game at one distance only: with Sun
Through the Light Loop on, each point and spot lamp gets the watts that match the game at half its radius,
4 pi I (R/2)^2 (3/4)^e (`game_watts_per_unit`), so characters and props are lit by the lamps as strongly as in the game
there (more inside a quarter of the radius, less near its edge). With the loop off every lamp keeps the one older
factor, `WATTS_PER_UNIT` (the scene surfaces would otherwise count the brighter lamps as sunlight). Both are scaled by
the scene's Map Light Strength. The scene surfaces' own lamp light follows the game's fade exactly either way.
A rect light is an area light of the game's width and height; the game gives its intensity in candelas over that face,
and it gets `RECT_WATTS_PER_CANDELA` per candela, sun loop on or off.

Highlights: a lamp's highlight on the surfaces is scaled by its own specular scale (`SpecularScale`, the engine's
default 1 where the export stores none), as in the game, where many indoor lamps light the surfaces but leave only a
faint highlight. The scene surfaces take a lamp's highlight from Blender's own lamps, so while the game watts are on,
the highlight is scaled back by the older factor over the game one (`specular_factor`): the highlight stays as bright as
with the older watts, and the scene's lamp light does not turn into a bright sheen on the floors and walls.
"""

import math
import threading

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix, Quaternion, Vector

from . import map_instancing, map_interior, map_scene_effects, map_space

TAG = "ww_map_light"
ID_TAG = "ww_map_id"                 # on a map lamp object: the light's id in the manifest
SHADOWED = 6                         # at most this many lamps cast shadows in a render, the nearest (more overfill
#                                      EEVEE's shadow pool with the sun)
INTERIOR_SHADOWED = 16               # with Interior Lighting on (no sun shadow): this many, in the viewport too
SHADOW_TAG = "ww_map_shadow_distance"   # on a map lamp object: the game's shadow distance (m); none = casts none
FALLBACK_TAG = "ww_map_shadow_fallback"  # on a map lamp object: its shadow distance is `FALLBACK_SHADOW`
FALLBACK_SHADOW = 50.0               # metres: the shadow distance of a shadowed lamp the game gives none for
STRENGTH = "ww_map_light_strength"   # scene property: a multiplier on every map light
RANGE = "ww_map_light_range"         # scene property: a multiplier on every lamp's draw distance
DRAW_TAG = "ww_map_draw_distance"    # on a map lamp object: its draw distance (m); none = always drawn
CULLED_TAG = "ww_map_culled"         # on a map lamp object: hidden for its distance (so a hand-hidden lamp stays so)
# On a map lamp object with the game's custom distance cull: (nearest draw distance, near fade range, draw distance,
# far fade range) in metres. The game hides such a lamp nearer than its nearest draw distance and fades it in over the
# near range beyond it, and fades it out over the far range before its draw distance (0: no ramp on that side).
FADE_TAG = "ww_map_distance_fade"
BASE_TAG = "ww_map_light_full"       # on the light data of a faded lamp: its intensity before the fade (`TAG` holds the
#                                      faded value the scene materials read)
CUSTOM_CULL = "CustomDistanceCullType"
# The game's draw distance of each lamp distance class, in game cm.
CLASS_DISTANCE = {"DistanceCullType1": 5000.0, "DistanceCullType2": 13000.0, "DistanceCullType3": 20000.0,
                  "DistanceCullType4": 70000.0, "DistanceCullType5": 90000.0}
# Watts per unit of the game's intensity: 4 pi^2 k with k = 1/3, the ratio of the scene's sun colour to the weather's
# sun intensity, so a value is read as candela in the sun's units.
WATTS_PER_UNIT = 4.0 * math.pi * math.pi / 3.0
KINDS = {"point": "POINT", "spot": "SPOT", "rect": "AREA"}
# Rect lights: the game gives their intensity in candelas and spreads it evenly over the light's face (its width x
# height). Matched against the game's point lamps through their factor and Blender's area-light rule (straight ahead,
# P / (pi^2 d^2)), a candela is about 6.3 W on an area light of the game's size.
RECT_WATTS_PER_CANDELA = 6.3
RECT_DEFAULT_SIZE = 64.0             # game cm: the engine's default width and height of a rect light
# A rect light's intensity read as candelas, by the unit the export gives (the engine's own conversions).
RECT_UNITS = {"ELightUnits::Candelas": 1.0, "ELightUnits::Lumens": 1.0 / math.pi, "ELightUnits::Unitless": 1.0 / 625.0,
              "unitless": 1.0 / 625.0}
# What the scene lamp term reads, per lamp (on the light data unless said): the falloff exponent, the attenuation radius
# (scene units), the spot cone's cosine and scale; on the object, the unit vector from the lit side back toward the lamp.
FALLOFF_TAG = "ww_map_falloff"
SPECULAR_TAG = "ww_map_specular"     # on the light data: the lamp's own specular scale
WATTS_TAG = "ww_map_watts_per_unit"  # on the light data: the watts per unit of intensity that match the game at R/2
RADIUS_TAG = "ww_map_radius"
COS_TAG = "ww_map_spot_cos"
SCALE_TAG = "ww_map_spot_scale"
AXIS_TAG = "ww_map_spot_axis"
# The game's lamp shapes (a dark pyramid or cone around the lamp's axis, with a soft edge): the lamp's forward, up and side
# unit vectors on the object, and (size, blur, mode) of the pyramid and of the cone on the light data, mode 0 none, 1 the
# lamp's front side only, 2 both sides. Written only for a lamp the game gives a shape.
SHAPE_FWD_TAG = "ww_map_shape_fwd"
SHAPE_UP_TAG = "ww_map_shape_up"
SHAPE_SIDE_TAG = "ww_map_shape_side"
SHAPE_RECT_TAG = "ww_map_shape_rect"
SHAPE_CONE_TAG = "ww_map_shape_cone"
DEFAULT_RECT_SIZE = 1.0              # the pyramid's size when the export has none
DEFAULT_RECT_BLUR = 0.5              # and its blur
DEFAULT_CONE_BLUR = 0.5              # the cone's blur when the export has none
DEFAULT_FALLOFF = 8.0                # the engine's default falloff exponent
DEFAULT_RADIUS = 1000.0              # game cm: the engine's default attenuation radius
# A light's beam runs along its local +X in the game and along -Z in Blender.
_BEAM = Matrix.Rotation(math.radians(-90.0), 4, "Y")


def srgb_to_linear(value):
    value = value / 255.0
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def colour(entry):
    found = entry.get("color")
    if not isinstance(found, dict):
        return (1.0, 1.0, 1.0)
    return tuple(srgb_to_linear(float(found.get(channel, 255))) for channel in ("R", "G", "B"))


def cone_values(inner, outer):
    """(cosine of the outer cone, 1 / (cosine of the inner - cosine of the outer)); inner clamped to 0-89 degrees,
    outer to inner + 0.001 - 89."""
    inner = min(max(float(inner or 0.0), 0.0), 89.0)
    outer = min(max(float(outer if outer is not None else 44.0), inner + 0.001), 89.0)
    cos_outer = math.cos(math.radians(outer))
    return cos_outer, 1.0 / (math.cos(math.radians(inner)) - cos_outer)


def axis_of(matrix):
    """A spot's axis for the lamp term: its local +Z in the world (Blender's light shines along -Z)."""
    z = (matrix.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    return [float(z.x), float(z.y), float(z.z)]


def write_axis(obj):
    """Write the axis of a map spot on its object (a point gets zero); True when it changed."""
    want = axis_of(obj.matrix_world) if obj.data.type == "SPOT" else [0.0, 0.0, 0.0]
    old = obj.get(AXIS_TAG)
    if old is not None and all(abs(a - b) < 1e-6 for a, b in zip(old, want)):
        return False
    obj[AXIS_TAG] = want
    return True


def shape_kind(props):
    """'pyramid', 'cone' or None: the lamp's shape from the game's `KuroLightAttenuationShape` (a name like
    "Pyramid" or "EKuroLightAttenuationShape::Pyramid"). A cone size without a shape name does nothing, as in the game."""
    found = props.get("KuroLightAttenuationShape") if isinstance(props, dict) else None
    name = str(found).rsplit("::", 1)[-1].strip().lower() if found is not None else ""
    return name if name in ("pyramid", "cone") else None


def _number(props, key, default):
    value = props.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else float(default)


def shape_values(props, kind):
    """(rect, cone): the (size, blur, mode) triples of a lamp's pyramid and cone, from its game properties. A spot has no
    cone and never mirrors (the game gives a spot a one-sided pyramid only)."""
    none = (0.0, 0.0, 0.0)
    shape = shape_kind(props)
    if shape is None:
        return none, none
    mode = 2.0 if props.get("bKuroMirrorAttenuation") is True and kind != "SPOT" else 1.0
    if shape == "pyramid":
        return (_number(props, "KuroRectSize", DEFAULT_RECT_SIZE), _number(props, "KuroRectBlurSize", DEFAULT_RECT_BLUR), mode), none
    if kind == "SPOT" or not isinstance(props.get("KuroConeSize"), (int, float)):
        return none, none                                    # no cone size: its default is not known, so no cone
    return none, (_number(props, "KuroConeSize", 0.0), _number(props, "KuroConeBlurSize", DEFAULT_CONE_BLUR), mode)


def shape_axes(matrix):
    """The shape's (forward, up, side) unit vectors in the world for a map lamp's world matrix: the game's +X and +Z of the
    lamp's component and the side, normalize(up x forward). The lamp's matrix is the game rotation times the beam turn."""
    basis = matrix.to_3x3().normalized() @ _BEAM.to_3x3().inverted()
    fwd = (basis @ Vector((1.0, 0.0, 0.0))).normalized()
    up = (basis @ Vector((0.0, 0.0, 1.0))).normalized()
    side = up.cross(fwd).normalized()
    return [[float(v.x), float(v.y), float(v.z)] for v in (fwd, up, side)]


def write_shape_axes(obj):
    """Write the shape vectors on a map lamp that has a shape; True when one changed."""
    if obj.data.get(SHAPE_RECT_TAG) is None:
        return False
    changed = False
    for tag, want in zip((SHAPE_FWD_TAG, SHAPE_UP_TAG, SHAPE_SIDE_TAG), shape_axes(obj.matrix_world)):
        old = obj.get(tag)
        if old is None or any(abs(a - b) >= 1e-6 for a, b in zip(old, want)):
            obj[tag] = want
            changed = True
    return changed


def specular_scale(props):
    """The lamp's highlight scale: the game's `SpecularScale`, 1 (the engine default) where the export has none."""
    value = props.get("SpecularScale") if isinstance(props, dict) else None
    return max(float(value), 0.0) if isinstance(value, (int, float)) else 1.0


def game_watts_per_unit(radius_m, exponent):
    """Blender watts per unit of the game's intensity for a lamp that matches the game's fade at half its radius:
    4 pi d^2 (1 - (d/R)^2)^e with d = R/2 (metres)."""
    half = max(float(radius_m), 0.0) * 0.5
    return 4.0 * math.pi * half * half * 0.75 ** max(float(exponent), 0.0)


def watts_per_unit(light, scene):
    """The factor a lamp's energy uses: a rect light's watts per candela; for a point or spot lamp the game match while
    the scene's sun loop is on, else `WATTS_PER_UNIT`."""
    if light.type == "AREA":
        return RECT_WATTS_PER_CANDELA
    if light.get(WATTS_TAG) is not None and bool(getattr(scene, map_scene_effects.SUN, False)):
        return float(light[WATTS_TAG])
    return WATTS_PER_UNIT


def highlight(light, scene):
    """The lamp's `specular_factor`: its own specular scale, times the older watts over the watts it is given."""
    own = float(light.get(SPECULAR_TAG, light.specular_factor))
    if SPECULAR_TAG not in light:
        light[SPECULAR_TAG] = own
    if light.type == "AREA":
        return own                   # its watts are the game's own match, not scaled from the older factor
    watts = watts_per_unit(light, scene)
    return own * (WATTS_PER_UNIT / watts if watts > 0.0 else 1.0)


# A spot lamp actor's light points straight down unless the level turns it: the class default the export leaves out.
# As a game rotation (x, y, z, w): a quarter turn about Y, the forward axis +X onto -Z.
SPOT_DEFAULT_ROTATION = (0.0, math.sqrt(0.5), 0.0, math.sqrt(0.5))


def world_of(entry):
    """The lamp's world transform as exported, with a plain spot lamp actor that carries no rotation of its own (no
    `RelativeRotation`, no parent) turned to the class default: pointing straight down."""
    world = entry["world"]
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    rotation = world.get("rotation") or (0.0, 0.0, 0.0, 1.0)
    if (entry.get("type") == "spot" and entry.get("actor_class") == "SpotLight" and not entry.get("parent")
            and "RelativeRotation" not in props
            and all(abs(a - b) < 1e-6 for a, b in zip(rotation, (0.0, 0.0, 0.0, 1.0)))):
        world = dict(world)
        world["rotation"] = list(SPOT_DEFAULT_ROTATION)
    return world


def rect_unit(entry):
    """The unit a rect light's intensity is given in: its `IntensityUnits`, else the export's field, else candelas."""
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    return str(props.get("IntensityUnits") or entry.get("intensity_units") or "ELightUnits::Candelas")


def make_light(entry, scale_factor=map_space.SCALE):
    """A light datablock and its world matrix for one manifest light, or (None, None) for a kind not made here."""
    kind = KINDS.get(entry.get("type"))
    if kind is None or not isinstance(entry.get("world"), dict):
        return None, None
    light = bpy.data.lights.new(entry.get("actor", "Light").rsplit(":", 1)[-1], kind)
    light.color = colour(entry)
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    intensity = float(entry.get("intensity") or 0.0)
    if kind == "AREA":
        intensity *= RECT_UNITS.get(rect_unit(entry), 1.0)
        light.shape = "RECTANGLE"
        # the game's rect light faces along its +X, its width along +Y and its height along +Z: after the beam turn
        # Blender's X is the game's height and Y its width
        light.size = _number(props, "SourceHeight", RECT_DEFAULT_SIZE) * scale_factor
        light.size_y = _number(props, "SourceWidth", RECT_DEFAULT_SIZE) * scale_factor
        light.energy = intensity * RECT_WATTS_PER_CANDELA
    else:
        light.energy = intensity * WATTS_PER_UNIT
    light[TAG] = intensity
    light.use_shadow = False
    radius = entry.get("attenuation_radius")
    light.specular_factor = specular_scale(props)
    light[SPECULAR_TAG] = light.specular_factor
    falloff = props.get("LightFalloffExponent")
    if kind != "AREA":
        light[FALLOFF_TAG] = float(DEFAULT_FALLOFF if falloff is None else falloff)
        light[RADIUS_TAG] = float(radius or DEFAULT_RADIUS) * scale_factor
        light[COS_TAG], light[SCALE_TAG] = -2.0, 1.0
        light[WATTS_TAG] = game_watts_per_unit(light[RADIUS_TAG], light[FALLOFF_TAG])
    if radius:
        light.use_custom_distance = True
        light.cutoff_distance = float(radius) * scale_factor
    source = entry.get("source_radius")
    if source and kind != "AREA":
        light.shadow_soft_size = float(source) * scale_factor
    temperature = entry.get("temperature")
    if temperature and hasattr(light, "use_temperature"):
        light.use_temperature = True
        light.temperature = float(temperature)
    if kind != "AREA" and shape_kind(props) is not None:
        light[SHAPE_RECT_TAG], light[SHAPE_CONE_TAG] = shape_values(props, kind)
    if kind == "SPOT":
        outer = float(entry.get("outer_cone_angle") or 44.0)
        inner = float(entry.get("inner_cone_angle") or 0.0)
        light.spot_size = math.radians(min(2.0 * outer, 180.0))
        light.spot_blend = max(0.0, min(1.0, 1.0 - inner / outer)) if outer > 0 else 0.0
        light[COS_TAG], light[SCALE_TAG] = cone_values(inner, outer)
    location, rotation, _scale = map_space.transform(world_of(entry), scale_factor)
    matrix = Matrix.Translation(Vector(location)) @ Quaternion(rotation).normalized().to_matrix().to_4x4() @ _BEAM
    return light, matrix


def draw_distance(entry, scale_factor=map_space.SCALE):
    """A lamp's draw distance in Blender units: its own maximum draw distance, else its class's; None: always drawn."""
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    own = props.get("MaxDrawDistance")
    if own:
        return float(own) * scale_factor
    found = CLASS_DISTANCE.get(props.get("LightDistanceCullType"))
    return found * scale_factor if found else None


def distance_fade(entry, scale_factor=map_space.SCALE):
    """(nearest draw distance, near fade range, draw distance, far fade range) in Blender units for a lamp with the
    game's custom distance cull and a nearest distance or a fade range; None for any other lamp (drawn at full strength
    within its draw distance)."""
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    if props.get("LightDistanceCullType") != CUSTOM_CULL:
        return None
    values = [float(props.get(key) or 0.0) for key in ("MinDrawDistance", "MinDistanceFadeRange", "MaxDrawDistance",
                                                       "MaxDistanceFadeRange")]
    if not (values[0] or values[1] or (values[2] and values[3])):
        return None
    return tuple(v * scale_factor for v in values)


def fade_factor(fade, distance):
    """The share of a lamp's strength the game keeps at `distance` from the view, for `distance_fade`'s four values
    (already scaled by the scene's Lamp Range): 0 nearer than the nearest draw distance, a straight ramp up over the near
    range and down over the far range, 1 between."""
    if fade is None:
        return 1.0
    nearest, near_range, farthest, far_range = (float(v) for v in fade)
    if distance < nearest:
        return 0.0
    factor = 1.0
    if near_range > 0.0:
        factor = min(factor, (distance - nearest) / near_range)
    if farthest > 0.0 and far_range > 0.0:
        factor = min(factor, (farthest - distance) / far_range)
    return max(0.0, min(1.0, factor))


def lamp_fade(obj, origin, scale):
    """The share of a map lamp's strength kept at the camera position `origin` (1 for a lamp without a fade)."""
    fade = obj.get(FADE_TAG)
    if fade is None:
        return 1.0
    return fade_factor([float(v) * scale for v in fade], (obj.matrix_world.translation - origin).length)


def intensity_keyed(light):
    """True when the light's intensity `TAG` is animated (through the action's layered channels)."""
    animation = light.animation_data
    action = animation.action if animation else None
    if action is None:
        return False
    path = '["%s"]' % TAG
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            bag = strip.channelbag(animation.action_slot) if animation.action_slot is not None else None
            if bag is not None and bag.fcurves.find(path) is not None:
                return True
    return False


def apply_fade(light, fade):
    """Write the faded intensity into the light's `TAG` (what the scene materials read), keeping the full one in
    `BASE_TAG`; a lamp whose intensity is animated (a flicker) keeps its keys and fades through its watts only.
    Returns the full intensity."""
    full = float(light.get(BASE_TAG, light[TAG]))
    if intensity_keyed(light):
        return float(light[TAG])
    if fade >= 1.0 and BASE_TAG not in light:
        return full
    if BASE_TAG not in light:
        light[BASE_TAG] = full
    want = full * fade
    if abs(float(light[TAG]) - want) > 1e-9:
        light[TAG] = want
    return full


def shadow_distance(entry, scale_factor=map_space.SCALE):
    """(the lamp's shadow distance in Blender units, whether it is the fallback), or (None, False) for a lamp the
    game does not let cast shadows (only lamps with `CastShadows` set on: the game sets it on the few that cast)."""
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    if props.get("CastShadows") is not True:
        return None, False
    for key in ("SpotLightShadowDistance", "DynamicShadowDistanceMovableLight"):
        if props.get(key):
            return float(props[key]) * scale_factor, False
    return FALLBACK_SHADOW, True


def build(ctx):
    """The map's lights. Returns {kind: count made}; reports the kinds left out."""
    made, left, fallbacks = {}, {}, []
    for entry in ctx.manifest.block("lights"):
        if entry.get("visible") is False:
            left["hidden"] = left.get("hidden", 0) + 1
            continue
        if (entry.get("properties") or {}).get("bAffectsWorld") is False:
            left["lighting nothing in the game"] = left.get("lighting nothing in the game", 0) + 1
            continue
        if entry.get("ring") == "far":
            left["far ring"] = left.get("far ring", 0) + 1
            continue
        light_id = str(entry.get("id"))
        if light_id in ctx.known_ids:
            left["already in the scene"] = left.get("already in the scene", 0) + 1
            continue
        light, matrix = make_light(entry)
        if light is None:
            kind = entry.get("type") or "unknown"
            left[kind] = left.get(kind, 0) + 1
            continue
        if light.type == "AREA" and rect_unit(entry) not in RECT_UNITS:
            ctx.report.warn("map", "rect light %s gives its intensity in %s; it is read as candelas"
                            % (light.name, rect_unit(entry)))
        elif light.type != "AREA" and entry.get("intensity_units") not in (None, "unitless"):
            ctx.report.warn("map", "light %s gives its intensity in %s; it is read as unitless"
                            % (light.name, entry.get("intensity_units")))
        key = map_instancing.layer_key(entry)
        collection = ctx.layer_collections.get(key)
        if collection is None:
            collection = bpy.data.collections.new("%s %s" % (ctx.place, map_instancing.layer_label(key, {})))
            ctx.collection.children.link(collection)
            collection["ww_map_layers"] = list(key)
            ctx.layer_collections[key] = collection
        obj = bpy.data.objects.new(light.name, light)
        obj.matrix_world = matrix
        write_axis(obj)
        write_shape_axes(obj)
        obj[ID_TAG] = light_id
        distance = draw_distance(entry)
        if distance is not None:
            obj[DRAW_TAG] = distance
        fade = distance_fade(entry)
        if fade is not None:
            obj[FADE_TAG] = fade
        shadow, fallback = shadow_distance(entry)
        if shadow is not None:
            obj[SHADOW_TAG] = shadow
            if fallback:
                obj[FALLBACK_TAG] = True
                fallbacks.append(light.name)
        collection.objects.link(obj)
        ctx.placed_ids.append(light_id)
        made[light.type] = made.get(light.type, 0) + 1
    if left:
        ctx.report.note("lights not made: %s (the scene's sun and sky come from the time of day; the far ring "
                        "comes with the far-ring import)"
                        % ", ".join("%d %s" % (n, k) for k, n in sorted(left.items())))
    shadowed = sum(1 for o in map_lights(ctx.scene) if o.get(SHADOW_TAG) is not None)
    if shadowed:
        ctx.report.note("%d lamp(s) cast shadows in renders within their shadow distance (none in the viewport)%s"
                        % (shadowed, "; %d of them have no shadow distance in the game and use %.0f m: %s"
                           % (len(fallbacks), FALLBACK_SHADOW, ", ".join(fallbacks[:12])
                              + (", ..." if len(fallbacks) > 12 else "")) if fallbacks else ""))
    if made:
        if lock_interface(ctx.scene):
            ctx.report.note("Lock Interface is on for this scene (Render menu): the lamps switch their shadows when a "
                            "render starts, which is safe only while the interface is locked")
        update_shadows(ctx.scene)
        ensure_handler()
    return made


def lock_interface(scene):
    """Turn the scene's Lock Interface on, so the lamp choice a render makes as it starts cannot run while the
    window updates the scene. Returns True when it was off."""
    if scene.render.use_lock_interface:
        return False
    scene.render.use_lock_interface = True
    return True


def map_lights(scene):
    return [o for o in scene.objects if o.type == "LIGHT" and TAG in o.data]


def cull(lights, origin, scale):
    """Hide the lamps farther from `origin` than their draw distance x `scale`, and those the game's distance fade
    turns fully off there; show the rest the cull hid. Returns the lamps drawn."""
    drawn = []
    for obj in lights:
        limit = obj.get(DRAW_TAG)
        far = limit is not None and (obj.matrix_world.translation - origin).length > float(limit) * scale
        far = far or lamp_fade(obj, origin, scale) <= 0.0
        if far:
            if not obj.get(CULLED_TAG) and not obj.hide_render:      # one hidden by hand is left to the user
                obj[CULLED_TAG] = True
                obj.hide_viewport = obj.hide_render = True
            continue
        if obj.get(CULLED_TAG):
            del obj[CULLED_TAG]
            obj.hide_viewport = obj.hide_render = False
        drawn.append(obj)
    return drawn


def update_shadows(scene, render=None):
    """The lamps within their draw distance of the scene camera drawn, the rest hidden; shadows off in the viewport,
    and in a render (`render`, default: while one runs) on for the drawn lamps within their shadow distance, at most
    the `SHADOWED` nearest; the strength follows the scene's multiplier. With Interior Lighting on, the
    `INTERIOR_SHADOWED` nearest cast shadows in the viewport too."""
    lights = map_lights(scene)
    if not lights:
        return
    strength = float(getattr(scene, STRENGTH, 1.0))
    if scene.get(map_scene_effects.GAIN_KEY) != strength:
        scene[map_scene_effects.GAIN_KEY] = strength
    camera = scene.camera
    origin = camera.matrix_world.translation.copy() if camera is not None else Vector()
    _last[scene.name] = tuple(origin)
    drawn = cull(lights, origin, float(getattr(scene, RANGE, 1.0)))
    render = _rendering if render is None else render
    interior = map_interior.on(scene)
    scale = float(getattr(scene, RANGE, 1.0))
    near = [o for o in drawn if (render or interior) and o.get(SHADOW_TAG) is not None
            and (o.matrix_world.translation - origin).length <= float(o[SHADOW_TAG]) * scale]
    count = INTERIOR_SHADOWED if interior else SHADOWED
    nearest = set(sorted(near, key=lambda o: (o.matrix_world.translation - origin).length)[:count])
    for obj in lights:
        want = obj in nearest
        if obj.data.use_shadow != want:
            obj.data.use_shadow = want
        if obj.data.type == "SPOT" and (render or interior):
            write_axis(obj)
        if render or interior:
            write_shape_axes(obj)
        fade = lamp_fade(obj, origin, scale)
        energy = apply_fade(obj.data, fade) * watts_per_unit(obj.data, scene) * strength * fade
        if abs(obj.data.energy - energy) > 1e-6:
            obj.data.energy = energy
        spec = highlight(obj.data, scene)
        if abs(obj.data.specular_factor - spec) > 1e-9:
            obj.data.specular_factor = spec


_last = {}                           # scene name: the camera position the lamps were last chosen for
_rendering = False                   # a render is running: lamps cast their shadows
MOVE = 5.0                           # how far (m) the camera moves before the choice is made again


_warned = set()                      # scene names already told that a render left the lamps as they were


def safe_to_write(scene):
    """True when the lamps may be changed now: on Blender's main thread, or while the scene's interface is locked.
    A render started from the window runs its handlers on a render thread while the window can still update the
    scene; changing the lamps then can crash Blender."""
    return threading.current_thread() is threading.main_thread() or bool(scene.render.use_lock_interface)


def _update_if_safe(scene):
    if safe_to_write(scene):
        update_shadows(scene)
    elif scene.name not in _warned and map_lights(scene):
        _warned.add(scene.name)
        print("Map lamps: the render keeps the lamps as they are (no render shadows): turn on Render > Lock Interface "
              "for scene '%s'" % scene.name)


@persistent
def _on_frame(scene, depsgraph=None):
    _update_if_safe(scene)


@persistent
def _on_render_start(scene, depsgraph=None):
    global _rendering
    _rendering = True
    _update_if_safe(scene)


@persistent
def _on_render_end(scene, depsgraph=None):
    global _rendering
    _rendering = False
    _update_if_safe(scene)


_RENDER_HANDLERS = (("render_init", _on_render_start), ("render_pre", _on_render_start),
                    ("render_complete", _on_render_end), ("render_cancel", _on_render_end))


@persistent
def _on_update(scene, depsgraph=None):
    """Make the choice again once the scene camera has moved `MOVE` from where it was last made."""
    camera = scene.camera
    if camera is None:
        return
    if scene.name not in _last:                 # a file just opened: the lamps keep the choice it was saved with
        _last[scene.name] = tuple(camera.matrix_world.translation)
        return
    if (camera.matrix_world.translation - Vector(_last[scene.name])).length > MOVE:
        update_shadows(scene)


def ensure_handler():
    if _on_frame not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_on_frame)
    if _on_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_update)
    for name, handler in _RENDER_HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if handler not in handlers:
            handlers.append(handler)


def _strength_changed(self, context):
    update_shadows(self)


def register():
    setattr(bpy.types.Scene, STRENGTH, bpy.props.FloatProperty(
        name="Lamp Strength", default=1.0, min=0.0, soft_max=10.0,
        description="Multiplier on the strength of the map's lamps (point, spot and area lights); the sun has its "
                    "own. Blender-side control",
        update=_strength_changed))
    setattr(bpy.types.Scene, RANGE, bpy.props.FloatProperty(
        name="Lamp Range", default=1.0, min=0.0, soft_max=4.0,
        description="Multiplier on the distance from the camera within which the map's lamps are drawn (each lamp "
                    "has the game's own); farther lamps are hidden at any hour. Blender-side control",
        update=_strength_changed))
    ensure_handler()


def unregister():
    if _on_frame in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_frame)
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    for name, handler in _RENDER_HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if handler in handlers:
            handlers.remove(handler)
    for name in (STRENGTH, RANGE):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
