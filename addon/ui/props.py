"""The panel's checkboxes: properties whose get and set read and change the real state, so a box cannot go stale and
gets undo, right-click Reset and Copy to Selected for free.

They live on the imported armature (outlines, scene lights, the chains' physics, damage, the face's shadow and blush,
the character's own colours and light), the scene (its colours) or the window manager (this view's compositor). None can be keyed (`options=set()`): a keyed setter would run on every frame. A setter cannot
report, so what it could not do is printed.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty

PROPERTIES = ("ww_ui_outlines", "ww_ui_env_lights", "ww_ui_chain_physics", "ww_ui_damage", "ww_ui_face_shadow",
              "ww_ui_face_shadow_type", "ww_ui_blush_type", "ww_ui_blush", "ww_ui_wet", "ww_ui_wetness", "ww_ui_wet_dark", "ww_ui_wet_rain", "ww_ui_wet_face_rim", "ww_ui_own_colors", "ww_ui_world_colors", "ww_ui_own_light") + tuple(
    "ww_ui_color_" + c for c in ("ambient", "shadow", "light", "rim"))
SCENE_COLORS = tuple("ww_ui_scene_color_" + c for c in ("ambient", "shadow", "light", "rim"))
HIDE_EFFECTS = "ww_ui_hide_effects"
DRAFT = "ww_ui_draft_render"
COMPOSITOR = "ww_ui_compositor"


# ---------------------------------------------------------------------- outlines

def get_outlines(armature):
    from ..core import modifiers
    return any(m.show_viewport for m in modifiers.outline_modifiers(armature))


def set_outlines(armature, value):
    from ..core import modifiers
    from ..shading import drop_weights
    for modifier in modifiers.outline_modifiers(armature) + modifiers.placed_outline_modifiers(armature):
        modifier.show_viewport = value
        drop_weights.follow(modifier)


# ---------------------------------------------------------------------- environmental lights

def get_env_lights(armature):
    from ..shading import env_lights
    return env_lights.is_on(env_lights.character_of(armature))


def set_env_lights(armature, value):
    from ..shading import env_lights
    collection = env_lights.character_of(armature)
    if collection is not None and env_lights.is_on(collection) != value:
        env_lights.toggle(collection)


# ---------------------------------------------------------------------- the chains

def get_chain_physics(armature):
    """On when the hair, skirt and Piao chains do not follow the rig (a physics add-on or a physics bake drives them)."""
    from ..rig import modes
    return bool(modes.constraints(armature, (modes.CHAIN_GROUP,))) and not modes.chain_bind_live(armature)


def set_chain_physics(armature, value):
    from ..rig import modes
    if modes.constraints(armature, (modes.CHAIN_GROUP,)):
        modes.set_chain_bind(armature, not value)


# ---------------------------------------------------------------------- damage

def get_damage(armature):
    from ..shading import damage
    return damage.is_on(armature)


def set_damage(armature, value):
    from ..shading import damage
    if damage.is_on(armature) == value:
        return
    _moved, run_report, _switched = damage.toggle(armature)
    run_report.print()


# ---------------------------------------------------------------------- the face's look

# Blender keeps only a pointer to a dynamic enum's strings, so the items stay referenced here.
_shadow_items, _blush_items = [], []


def get_face_shadow(armature):
    from ..shading import face_look
    return bool(face_look.value(armature, face_look.SHADOW, False))


def set_face_shadow(armature, value):
    from ..shading import face_look
    face_look.set_value(armature, face_look.SHADOW, bool(value))


def shadow_items(armature, _context):
    """`Type 1` to `Type 7`: the shader's own range, each item numbered with its shadow."""
    from ..shading import face_look
    found = face_look.shadow_range(armature) if armature is not None else None
    low, high = found or (1, 1)
    _shadow_items[:] = [(str(n), "Type %d" % n, "The face shadow atlas's shadow %d" % n, n) for n in range(low, high + 1)]
    return _shadow_items


def get_shadow_type(armature):
    from ..shading import face_look
    return int(round(face_look.value(armature, face_look.SHADOW_TYPE, 1.0)))


def set_shadow_type(armature, value):
    from ..shading import face_look
    face_look.set_value(armature, face_look.SHADOW_TYPE, float(value))


def blush_items(armature, _context):
    """The shader's blush menu, `Blush Type 1` shown as `Type 1`."""
    from ..shading import face_look
    names = face_look.blush_types(armature) if armature is not None else []
    _blush_items[:] = [(name, name.replace("Blush ", "", 1), name, n) for n, name in enumerate(names)] \
        or [("", "None", "", 0)]
    return _blush_items


def get_blush_type(armature):
    from ..shading import face_look
    names = face_look.blush_types(armature)
    current = face_look.value(armature, face_look.BLUSH_TYPE, "")
    return names.index(current) if current in names else 0


def set_blush_type(armature, value):
    from ..shading import face_look
    names = face_look.blush_types(armature)
    if 0 <= value < len(names):
        face_look.set_value(armature, face_look.BLUSH_TYPE, names[value])


def get_blush(armature):
    from ..shading import face_look
    return float(face_look.value(armature, face_look.BLUSH, 0.0))


def set_blush(armature, value):
    from ..shading import face_look
    face_look.set_value(armature, face_look.BLUSH, float(value))


# ---------------------------------------------------------------------- the wet look

def refresh_drivers(self, _context):
    """The materials read the value through drivers: without this they keep the old value until the next refresh."""
    self.update_tag()


def get_wet(armature):
    from ..shading import wet
    return wet.is_on(armature)


def set_wet(armature, value):
    from ..shading import wet
    if wet.is_on(armature) != bool(value):
        wet.set_on(armature, bool(value))


def get_wet_rain(armature):
    from ..shading import wet
    return wet.follows_rain(armature)


def set_wet_rain(armature, value):
    from ..shading import wet
    wet.set_follow(armature, bool(value))


def get_wet_face_rim(armature):
    from ..shading import wet
    return wet.face_rim(armature)


def set_wet_face_rim(armature, value):
    from ..shading import wet
    wet.set_face_rim(armature, bool(value))


# ---------------------------------------------------------------------- the scene's colours

def scene_color_property(color, label):
    from ..shading import scene_colors

    def getter(scene):
        return scene_colors.scene_color(scene, color)

    def setter(scene, value):
        scene_colors.set_scene_color(scene, color, value)

    return FloatVectorProperty(
        name=label, size=4, subtype="COLOR", min=0.0, soft_max=1.0, options=set(), get=getter, set=setter,
        description="%s for every character that does not have its own; changing it rebuilds no material"
                    % label)


def own_color_property(color, label):
    from ..shading import scene_colors

    def getter(armature):
        return scene_colors.own_color(armature, color, bpy.context.scene)

    def setter(armature, value):
        scene_colors.set_own_color(armature, color, value)

    return FloatVectorProperty(
        name=label, size=4, subtype="COLOR", min=0.0, soft_max=1.0, options=set(), get=getter, set=setter,
        description="This character's own %s" % label.lower())


def get_own_colors(armature):
    from ..shading import scene_colors
    return scene_colors.has_own(armature)


def set_own_colors(armature, value):
    """Own and World are one switch: turning Own on turns World off, keeping the colours it wrote as the own ones."""
    from ..maps import map_charlight
    from ..shading import scene_colors
    if value and map_charlight.is_world(armature):
        map_charlight.set_world(armature, False, bpy.context.scene, keep=True)
    scene_colors.set_own(armature, bool(value), bpy.context.scene)


def get_world_colors(armature):
    from ..maps import map_charlight
    return map_charlight.is_world(armature)


def set_world_colors(armature, value):
    from ..maps import map_charlight
    from ..shading import scene_colors
    if value and scene_colors.has_own(armature):
        scene_colors.set_own(armature, False, bpy.context.scene)
    map_charlight.set_world(armature, bool(value), bpy.context.scene)


def get_own_light(armature):
    from ..shading import own_light
    return own_light.own(armature) is not None


def set_own_light(armature, value):
    from ..shading import own_light
    print("Resonance Toolkit: " + own_light.set_own(armature, bool(value), bpy.context.scene))


# ---------------------------------------------------------------------- the effects in the viewport

def effects_layer(scene):
    """The active view layer's entry for the scene's `Effects` collection, or None."""
    from ..core import naming
    from ..effects import placer
    layer = getattr(bpy.context, "view_layer", None)
    if layer is None or layer not in scene.view_layers.values():
        return None
    return next((c for c in layer.layer_collection.children if naming.same(c.name, placer.EFFECTS)), None)


def get_hide_effects(scene):
    found = effects_layer(scene)
    return found is not None and found.hide_viewport


def set_hide_effects(scene, value):
    found = effects_layer(scene)
    if found is not None:
        found.hide_viewport = bool(value)


def effect_collections(scene):
    """The collections the placed effects live in: the scene's `Effects`."""
    from ..core import naming
    from ..effects import placer
    return [c for c in scene.collection.children if naming.same(c.name, placer.EFFECTS)]


def get_draft(scene):
    found = effect_collections(scene)
    return bool(found) and all(c.hide_render for c in found)


def set_draft(scene, value):
    for collection in effect_collections(scene):
        collection.hide_render = bool(value)


# ---------------------------------------------------------------------- the compositor

def get_compositor(_wm):
    shading = getattr(getattr(bpy.context, "space_data", None), "shading", None)
    return shading is not None and getattr(shading, "use_compositor", "DISABLED") != "DISABLED"


def set_compositor(_wm, value):
    shading = getattr(getattr(bpy.context, "space_data", None), "shading", None)
    if shading is not None and hasattr(shading, "use_compositor"):
        shading.use_compositor = "ALWAYS" if value else "DISABLED"


def register():
    from . import ops_tears
    ops_tears.register_properties()
    obj = bpy.types.Object
    obj.ww_ui_outlines = BoolProperty(
        name="Outlines", options=set(), get=get_outlines, set=set_outlines,
        description="Show the outlines on every mesh of the character, in the viewport")
    obj.ww_ui_env_lights = BoolProperty(
        name="Scene Lights", options=set(), get=get_env_lights, set=set_env_lights,
        description="Use Environmental Lights: the character's materials take the scene's environment lights "
                    "(UseEnvLights, outlines included, kept through a state change)")
    obj.ww_ui_chain_physics = BoolProperty(
        name="Chain Physics", options=set(), get=get_chain_physics, set=set_chain_physics,
        description="The hair, skirt and Piao chains follow a physics add-on or a physics bake instead of the rig. "
                    "Bake Physics turns this on and Clear Physics turns it off; turned off after a bake, the rig "
                    "drives the chains over the baked keys")
    obj.ww_ui_damage = BoolProperty(
        name="Damage", options=set(), get=get_damage, set=set_damage,
        description="The character's damaged textures, and the new shaders' own damage")
    obj.ww_ui_face_shadow = BoolProperty(
        name="Custom Face Shadow", options=set(), get=get_face_shadow, set=set_face_shadow,
        description="Shade the face and eyes with one of the shader's own face shadows (UseFaceShadowAtlas) instead "
                    "of the character's")
    obj.ww_ui_face_shadow_type = EnumProperty(
        name="Face Shadow Type", options=set(), items=shadow_items, get=get_shadow_type, set=set_shadow_type,
        description="Which of the shader's face shadows (FaceShadowAtlasType)")
    obj.ww_ui_blush_type = EnumProperty(
        name="Blush Type", options=set(), items=blush_items, get=get_blush_type, set=set_blush_type,
        description="The blush's shape (FaceBlushType)")
    obj.ww_ui_blush = FloatProperty(
        name="Blush Amount", options=set(), min=0.0, max=1.0, subtype="FACTOR", get=get_blush, set=set_blush,
        description="How strong the blush is; 0 shows none (FaceBlushIntensity)")
    obj.ww_ui_wet = BoolProperty(
        name="Wet", options=set(), get=get_wet, set=set_wet,
        description="Make the character wet: darker, glossier, with streaks and drops. Needs the rain textures in the "
                    "export folder; without them it stays off")
    obj.ww_ui_wetness = FloatProperty(
        name="Wetness", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=refresh_drivers,
        description="How wet the character is, from dry to soaked. Can be keyed")
    obj.ww_ui_wet_dark = FloatProperty(
        name="Wet Darkness", min=0.0, max=1.0, default=1.0, subtype="FACTOR", update=refresh_drivers,
        description="How much of the wet darkening the colours take: 0 keeps the dry colours, 1 the full wet look. "
                    "The streaks, drops and highlights are not changed. Can be keyed")
    obj.ww_ui_wet_face_rim = BoolProperty(
        name="Face wet: rim only (game look)", options=set(), get=get_wet_face_rim, set=set_wet_face_rim,
        description="On: the face, hair and other parts whose wet look the game cuts keep that cut, so only their rims and edges get wet. Off: the whole part gets the wet look")
    obj.ww_ui_wet_rain = BoolProperty(
        name="Follow Scene Rain", options=set(), get=get_wet_rain, set=set_wet_rain,
        description="Also as wet as the scene's rain amount; the larger of this and Wetness counts")
    obj.ww_ui_own_colors = BoolProperty(
        name="Own Colors", options=set(), get=get_own_colors, set=set_own_colors,
        description="The character keeps its own ambient, shadow, light and rim colours; with neither Own nor "
                    "World it follows the scene's")
    obj.ww_ui_world_colors = BoolProperty(
        name="World Colors", options=set(), get=get_world_colors, set=set_world_colors,
        description="The character takes its shadow colour, light colour, rim tint and light direction from the "
                    "map's weather where it stands, following the hour; Ambient Color stays editable. With neither "
                    "Own nor World it follows the scene's")
    obj.ww_ui_own_light = BoolProperty(
        name="Own Light", options=set(), get=get_own_light, set=set_own_light,
        description="The character gets a light direction of its own, a copy of the scene's at its current "
                    "rotation, read by its body, outlines, weapon and the effects placed on it; off, it follows the "
                    "scene's Light Direction again")
    labels = (("ambient", "Ambient Color"), ("shadow", "Shadow Color"), ("light", "Light Color"),
              ("rim", "Rim Tint"))
    for color, label in labels:
        setattr(obj, "ww_ui_color_" + color, own_color_property(color, label))
        setattr(bpy.types.Scene, "ww_ui_scene_color_" + color, scene_color_property(color, label))
    setattr(bpy.types.Scene, HIDE_EFFECTS, BoolProperty(
        name="Hide Effects", options=set(), get=get_hide_effects, set=set_hide_effects,
        description="Hide the placed effects in the viewport, for smooth playback while you work on the motion. "
                    "Renders still show them. The same as the eye of the Effects collection in the Outliner"))
    setattr(bpy.types.Scene, DRAFT, BoolProperty(
        name="Draft Render", options=set(), get=get_draft, set=set_draft,
        description="Render without the placed effects, for a faster test render of the motion and the look. "
                    "Off for the final render. The viewport is not affected"))
    from ..effects import placeholder
    setattr(bpy.types.Scene, placeholder.HIDE_PROPERTY, BoolProperty(
        name="Hide Placeholders", options=set(), update=placeholder.hide_changed,
        description="Make the flat magenta stand-ins of the effects whose shaders are not recreated yet invisible, "
                    "in the viewport and in renders, and leave them out of Browse Effects"))
    setattr(bpy.types.WindowManager, COMPOSITOR, BoolProperty(
        name="Compositor", options=set(), get=get_compositor, set=set_compositor,
        description="The viewport compositor of this 3D view (the game's bloom, glass and distortion layers)"))


def unregister():
    from . import ops_tears
    ops_tears.unregister_properties()
    delattr(bpy.types.WindowManager, COMPOSITOR)
    delattr(bpy.types.Scene, HIDE_EFFECTS)
    delattr(bpy.types.Scene, DRAFT)
    from ..effects import placeholder
    delattr(bpy.types.Scene, placeholder.HIDE_PROPERTY)
    for name in SCENE_COLORS:
        delattr(bpy.types.Scene, name)
    for name in PROPERTIES:
        delattr(bpy.types.Object, name)
