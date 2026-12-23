"""Grass shadows: one scene setting for every chunk's grass (bushes and other foliage: `map_shadow_proxy`).

* Proxy (the default): a cheap copy of the grass casts its shadows, the visible grass casts none (`map_shadow_proxy`).
* Off: no grass casts a shadow.
* As Imported: each grass list casts a shadow when the game's list does; casting grass also shades itself.
* Without Self-Shadow: the game's flags, but grass never shades itself. It still shades the ground and takes every
  other object's shadow. The scene sun lights everything but the grass; a second sun, a child of the first with the
  same light, lights only the grass, and everything but the grass blocks it.

Grass point objects instance mesh copies of their own (shared mesh data), so the shadow flag is set on those copies:
set on a point object, it never reaches the instances. Light linking works on the point objects themselves. Far card
materials a row marks (`map.shadow`) cast see-through shadows while their grass casts and solid ones otherwise.
"""

import bpy

from . import map_chunks, map_time

GRASS_TAG = "ww_map_grass"              # on a grass point object
GAME_CAST = "ww_map_game_cast"          # on a grass point object: the game's shadow flag for its lists
SHADOWS = "ww_map_grass_shadows"        # the scene setting
SECOND_SUN_TAG = "ww_map_grass_sun"     # on the second sun
FOLLOWS_TAG = "ww_map_shadow_follows_grass"  # on a material: see-through shadows only while its grass casts
LIST_TAG = "ww_map_grass_list"          # on the two light-linking collections
ONLY_NAME = "Grass Only"
OTHERS_NAME = "Everything But Grass"

ITEMS = (
    ("PROXY", "Proxy", "A cheap copy of the grass casts its shadows where the game's foliage list does; the visible "
     "grass casts none. Fast", 3),
    ("GAME", "As Imported", "Grass casts a shadow where the game's foliage list does with its own material, and shades "
     "itself. Slow up close", 1),
    ("NO_SELF", "Without Self-Shadow",
     "Grass casts where the game's list does and takes other objects' shadows, but never shades itself. "
     "Adds a second sun that lights only the grass", 2),
    ("OFF", "Off", "No grass casts a shadow", 0),
)


def grass_objects(scene):
    """The grass point objects (not their shadow proxies)."""
    return [o for o in scene.objects if o.type == "MESH" and o.get(GRASS_TAG) and o.get("ww_map_shadow_proxy") is None]


def second_sun(scene):
    return next((o for o in scene.objects if o.type == "LIGHT" and o.get(SECOND_SUN_TAG)), None)


def _list(name, objects, state):
    """A light-linking collection holding `objects` with `state` (INCLUDE / EXCLUDE)."""
    collection = next((c for c in bpy.data.collections if c.get(LIST_TAG) == name), None)
    if collection is None:
        collection = bpy.data.collections.new(name)
        collection[LIST_TAG] = name
    for obj in list(collection.objects):
        collection.objects.unlink(obj)
    for obj in objects:
        collection.objects.link(obj)
    for _obj, entry in zip(collection.objects, collection.collection_objects):
        entry.light_linking.link_state = state
    return collection


def _unlink(scene):
    sun = map_time.sun_lamp(scene, create=False)
    if sun is not None:
        receivers = sun.light_linking.receiver_collection
        if receivers is not None and receivers.get(LIST_TAG):
            sun.light_linking.receiver_collection = None
    second = second_sun(scene)
    if second is not None:
        bpy.data.objects.remove(second)
    for collection in [c for c in bpy.data.collections if c.get(LIST_TAG)]:
        bpy.data.collections.remove(collection)


def _link(scene, grass):
    sun = map_time.sun_lamp(scene, create=False)
    if sun is None:
        _unlink(scene)
        return None
    others = _list(OTHERS_NAME, grass, "EXCLUDE")     # only exclusions: every other object, also ones added later
    only = _list(ONLY_NAME, grass, "INCLUDE")
    sun.light_linking.receiver_collection = others
    second = second_sun(scene)
    if second is None or second.data is not sun.data:
        if second is not None:
            bpy.data.objects.remove(second)
        second = bpy.data.objects.new(sun.name + " Grass", sun.data)
        second[SECOND_SUN_TAG] = True
        for collection in sun.users_collection:
            collection.objects.link(second)
        second.parent = sun                 # turns with the sun; same light, so the same colour and strength
    second.light_linking.receiver_collection = only
    second.light_linking.blocker_collection = others
    return second


def apply(scene):
    """Set every grass copy's shadow flag and the suns' light linking from the scene's setting."""
    from . import map_shadow_proxy
    mode = getattr(scene, SHADOWS, "PROXY")
    grass = grass_objects(scene)
    casting = set()
    for obj in grass:
        # Proxy: grass with a shadow proxy casts through it; grass without one (solid blades) casts as imported
        own = mode in ("GAME", "NO_SELF") or (mode == "PROXY" and "grass" not in map_shadow_proxy.point_kinds(obj))
        cast = own and bool(obj.get(GAME_CAST, True))
        copies = bpy.data.collections.get(obj.get(map_chunks.LOOK_MESHES_TAG, ""))
        for copy in copies.objects if copies is not None else ():
            if copy.visible_shadow != cast:
                copy.visible_shadow = cast
            if cast:
                casting.update(slot.material for slot in copy.material_slots if slot.material is not None)
    follow_shadows(casting)
    if mode == "NO_SELF" and grass:
        _link(scene, grass)
    else:
        _unlink(scene)
    map_shadow_proxy.apply(scene)


def follow_shadows(casting):
    """Materials marked to follow the grass (far cards, `map.shadow`): see-through shadows while grass wearing them
    casts, so the cut-out blades throw their shape; solid otherwise. Returns the materials changed."""
    changed = 0
    for material in bpy.data.materials:
        if not material.get(FOLLOWS_TAG) or material.get("ww_map_shadow_cutout") is not None:
            continue
        want = material in casting
        if material.use_transparent_shadow != want:
            material.use_transparent_shadow = want
            changed += 1
    return changed


def _changed(self, context):
    apply(self)


def register():
    setattr(bpy.types.Scene, SHADOWS, bpy.props.EnumProperty(
        name="Grass Casts Shadows", items=ITEMS, default="PROXY", update=_changed,
        description="How the map's grass casts shadows. Blender-side control"))


def unregister():
    for name in (SHADOWS,):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
