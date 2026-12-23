"""Environmental lights (`NG_EnvLights` in the shader .blend).

* **Use Environmental Lights** (Character Shading Tools) -- `UseEnvLights` on or off on every material of the selected
  model that has it (the character, V1 / V2 / Eye / Monster shaders and the `GN_Outlines` outline copies; a weapon, a prop
  or a monster the same), parts placed on its armature included. The state is kept on the model's `<Char>` collection
  and applied again after Switch State, Buff State, Toggle Damage and Nightmare Mode, which swap or refill materials.
* **Shadow linking** -- an env light must not be blocked by
  the face-shadow casters, or a bangs-shaped shadow lands on the hair. Every `*_FS` caster is set to Exclude inside
  `WW_FaceShadowMesh` when it is built; Update Scene Dependencies gives every scene light but the FSM pair, with no
  blocker of its own, `WW_FaceShadowMesh` as its blocker collection. A collection holding only Exclude entries leaves
  every other object blocking as normal, and the Exclude does not reach the FSM pair's blocker (`Characters`, which
  holds `WW_FaceShadowMesh`).
"""

import bpy

from ..importer import finish
from ..core import modifiers, naming

INPUT = "UseEnvLights"
PROPERTY = "ww_env_lights"              # on the model's <Char> collection
CASTERS = "WW_FaceShadowMesh"
CASTER_SUFFIX = "_FS"
FSM_LIGHTS = ("WW_FSM_Ref", "WW_FSM_Shadow")
EXCLUDE = "EXCLUDE"
BLOCKERS = "WW_LightBlockers"           # link-only: "everything but the casters" for every light of the scene


# ---------------------------------------------------------------------- the model

def character_of(obj):
    """The `<Char>` collection the object belongs to: its own, else its armature's (a part the placer hung on a
    bone lives under `Effects`). None for anything that is not an imported model's."""
    if obj is None:
        return None
    tagged = [c for c in bpy.data.collections if c.get(finish.CHARACTER_TAG)]
    probe = obj
    while probe is not None:
        found = next((c for c in tagged if probe.name in c.all_objects), None)
        if found is not None:
            return found
        probe = probe.parent
    return None


def objects_of(collection):
    """Every object of the model: its collections' and everything parented under its armatures."""
    found = list(collection.all_objects)
    for obj in list(found):
        if obj.type == "ARMATURE":
            found.extend(o for o in obj.children_recursive if o not in found)
    return found


def materials_of(collection):
    """The model's materials: slots, and materials the geometry-node modifiers carry (the outline copies)."""
    found = []
    for obj in objects_of(collection):
        for slot in getattr(obj, "material_slots", ()):
            if slot.material is not None and slot.material not in found:
                found.append(slot.material)
        for modifier in getattr(obj, "modifiers", ()):
            group = getattr(modifier, "node_group", None)
            if modifier.type != "NODES" or group is None:
                continue
            for item in group.interface.items_tree:
                if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" \
                        and item.socket_type == "NodeSocketMaterial":
                    material = modifiers.get_input(modifier, item.identifier)
                    if material is not None and material not in found:
                        found.append(material)
    return found


def set_materials(collection, on):
    """`UseEnvLights` on every free input of the model's materials. Returns every material with a free
    `UseEnvLights` input, whether its value changed or not."""
    changed = []
    for material in materials_of(collection):
        if material.node_tree is None:
            continue
        touched = False
        for node in material.node_tree.nodes:
            if node.type != "GROUP" or node.node_tree is None:
                continue
            socket = node.inputs.get(INPUT)
            if socket is None or socket.is_linked or socket.type != "BOOLEAN":
                continue
            if bool(socket.default_value) != on:
                socket.default_value = on
            touched = True
        if touched:
            changed.append(material)
    return changed


def is_on(collection):
    return bool(collection is not None and collection.get(PROPERTY))


def toggle(collection):
    """The button: flip the model's state and write it. Returns (on, materials)."""
    on = not is_on(collection)
    collection[PROPERTY] = on
    return on, set_materials(collection, on)


def reapply(obj):
    """After a material swap or refill: the model's state again, the face's look set from the panel with it. `obj`
    is any of its objects (or the collection). Returns the materials written, or [] when the toggle is off."""
    if isinstance(obj, bpy.types.Object) and obj.type == "ARMATURE":
        from . import face_look, scene_colors
        face_look.reapply(obj)
        scene_colors.wire_character(obj)
    collection = obj if isinstance(obj, bpy.types.Collection) else character_of(obj)
    if not is_on(collection):
        return []
    return set_materials(collection, True)


# ---------------------------------------------------------------------- shadow linking

def exclude_casters():
    """Every `*_FS` caster Exclude inside `WW_FaceShadowMesh`. Returns the casters set."""
    home = naming.find(bpy.data.collections, CASTERS)
    if home is None:
        return []
    done = []
    # `objects` and `collection_objects` run in the same order (a CollectionObject has no .object).
    for obj, entry in zip(home.objects, home.collection_objects):
        if obj.type == "MESH" and naming.strip_suffix(obj.name).endswith(CASTER_SUFFIX):
            if entry.light_linking.link_state != EXCLUDE:
                entry.light_linking.link_state = EXCLUDE
            done.append(obj.name)
    return done


def caster_objects():
    """Every object a light must not be blocked by: the `*_FS` face-shadow casters and the see-through casters."""
    from . import see_through
    found = []
    home = naming.find(bpy.data.collections, CASTERS)
    for obj in home.objects if home is not None else ():
        if obj.type == "MESH" and naming.strip_suffix(obj.name).endswith(CASTER_SUFFIX) and obj not in found:
            found.append(obj)
    for obj in see_through.helpers(None, see_through.CASTERS):
        if obj not in found:
            found.append(obj)
    return found


def sync_blockers(scene):
    """`WW_LightBlockers` holds every caster, each set to Exclude: a light with this blocker set is blocked by everything
    but them. Lights an older version pointed at `WW_FaceShadowMesh` move over. Returns the casters' names."""
    casters = caster_objects()
    home = bpy.data.collections.get(BLOCKERS)
    if home is None:
        if not casters:
            return []
        home = bpy.data.collections.new(BLOCKERS)
    home.use_fake_user = True
    for obj in list(home.objects):
        if obj not in casters:
            home.objects.unlink(obj)
    for obj in casters:
        if obj.name not in home.objects:
            home.objects.link(obj)
    # `objects` and `collection_objects` run in the same order (a CollectionObject has no .object).
    for obj, entry in zip(home.objects, home.collection_objects):
        if entry.light_linking.link_state != EXCLUDE:
            entry.light_linking.link_state = EXCLUDE
    older = naming.find(bpy.data.collections, CASTERS)
    if older is not None:
        for obj in scene.objects:
            if obj.type == "LIGHT" and obj.light_linking.blocker_collection is older:
                obj.light_linking.blocker_collection = home
    return [o.name for o in casters]


def is_own_light(obj):
    """The face-shadow pair and the see-through lamps are lit by nothing the env lights decide."""
    from . import see_through
    return naming.strip_suffix(obj.name) in FSM_LIGHTS or bool(obj.get(see_through.LAMP))


def link_lights(scene):
    """Update Scene Dependencies -- every light of the scene but the FSM pair and the see-through lamps, with no
    blocker of its own, gets `WW_LightBlockers`. Returns ({light: what happened}, casters excluded)."""
    exclude_casters()
    casters = sync_blockers(scene)
    home = bpy.data.collections.get(BLOCKERS)
    if home is None:
        return {}, []
    result = {}
    for obj in scene.objects:
        if obj.type != "LIGHT" or is_own_light(obj):
            continue
        current = obj.light_linking.blocker_collection
        if current is None:
            obj.light_linking.blocker_collection = home
            result[obj.name] = "set"
        elif current is home:
            result[obj.name] = "already"
        else:
            result[obj.name] = "kept its own blocker %s" % current.name
    return result, casters
