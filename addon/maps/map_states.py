"""Data-layer states: which of a chunk's layer collections the scene shows.

Every placement and light sits in the collection of its set of data layers. A collection is shown when every layer of
its set is active. The active layers are the chosen state's (default, day or night, as the manifest lists them),
changed by the user's own choices for single layers; a layer in an exclusive group turns the others of its group off,
as the game's quests swap them.
"""

import json

import bpy

from . import map_chunks

STATE = "ww_map_state"                  # scene property: default / day / night
CHOICES = "ww_map_layer_choices"        # scene custom property: {layer: 1 on / 0 off}
STATES_TAG = "ww_map_states"            # on a chunk collection: {state: [active layers]}
GROUPS_TAG = "ww_map_groups"            # on a chunk collection: {layer: group}
NAMES_TAG = "ww_map_layer_names"        # on a chunk collection: {layer: short name}
LAYERS_TAG = "ww_map_layers"            # on a layer-set collection: its layers
REGION_KIND = "other"                   # a layer's `kind` when no quest, time of day, quality or start rule sets it
STATE_ITEMS = (("default", "Default", "The start state: the layers a new game starts with"),
               ("day", "Day", "The start state with the daytime layers"),
               ("night", "Night", "The start state with the night layers"))


def region_gates(data):
    """The layers a region's world sits behind, as the manifest's level instances list them. The open world shows a
    region once the player has reached it; a map shows it in every state. A layer the manifest knows as a quest's, a
    time of day's, a quality level's or a start layer follows the states instead. A region added by a game update
    comes with its own level instance, so nothing here names a region."""
    behind = {layer for entry in data.get("level_instances") or () if isinstance(entry, dict)
              for layer in entry.get("data_layers") or ()}
    return {layer["name"] for layer in (data.get("data_layers") or {}).get("layers") or ()
            if isinstance(layer, dict) and layer.get("name") in behind and layer.get("kind") == REGION_KIND}


def store(collection, manifest):
    """Keep the manifest's states, groups and layer names on the chunk's collection."""
    data = manifest.data
    states = {}
    gates = region_gates(data)
    for name, state in (data.get("states") or {}).items():
        if isinstance(state, dict):
            states[name] = sorted((set(state.get("include") or ()) - set(state.get("exclude") or ())) | gates)
    groups = {}
    for group, layers in ((data.get("data_layers") or {}).get("groups") or {}).items():
        if group:
            for layer in layers or ():
                groups[layer] = group
    from . import map_instancing            # here to avoid an import loop
    names = {map_instancing.GAMEPLAY_LAYER: map_instancing.GAMEPLAY_LABEL}
    for layer in (data.get("data_layers") or {}).get("layers") or ():
        if isinstance(layer, dict) and layer.get("name"):
            names[layer["name"]] = layer.get("short") or layer["name"]
    collection[STATES_TAG] = json.dumps(states)
    collection[GROUPS_TAG] = json.dumps(groups)
    collection[NAMES_TAG] = json.dumps(names)


def _read(collection, tag):
    try:
        return json.loads(collection.get(tag, "{}"))
    except (TypeError, ValueError):
        return {}


def choices(scene):
    found = scene.get(CHOICES)
    return dict(found) if found is not None else {}


def active_layers(scene, collection):
    """The layers active for one chunk: its state's layers, then the user's choices."""
    state = getattr(scene, STATE, "default")
    states = _read(collection, STATES_TAG)
    active = set(states.get(state) or states.get("default") or ())
    for layer, on in choices(scene).items():
        if on:
            active.add(layer)
        else:
            active.discard(layer)
    return active


def _layer_collections(layer_collection):
    if layer_collection is None:        # a view layer Blender has not built yet
        return
    yield layer_collection
    for child in layer_collection.children:
        yield from _layer_collections(child)


def apply(scene):
    """Show or exclude every layer-set collection of every chunk in each of the scene's view layers."""
    shown = {}
    for chunk in map_chunks.chunks(scene):
        active = active_layers(scene, chunk)
        for child in chunk.children_recursive:
            if LAYERS_TAG in child:
                shown[child.name] = set(child[LAYERS_TAG]) <= active
    from . import map_occluder              # imports this module; here to avoid a loop
    for view_layer in scene.view_layers:
        away = map_occluder.mode_of(scene, view_layer) != map_occluder.VISIBLE
        for layer_collection in _layer_collections(view_layer.layer_collection):
            want = shown.get(layer_collection.collection.name)
            if want and away and not map_occluder._only_lights(layer_collection.collection):
                want = False                # a layer that does not draw the map keeps its collections excluded
            if want is not None and layer_collection.exclude == want:
                layer_collection.exclude = not want
    return shown


def layers_in_scene(scene):
    """[(layer, short name, group, active)] for every layer some chunk's collections depend on, sorted by name."""
    found = {}
    for chunk in map_chunks.chunks(scene):
        active = active_layers(scene, chunk)
        names, groups = _read(chunk, NAMES_TAG), _read(chunk, GROUPS_TAG)
        for child in chunk.children_recursive:
            for layer in child.get(LAYERS_TAG, ()):
                if layer not in found:
                    found[layer] = (layer, names.get(layer, layer), groups.get(layer, ""), layer in active)
    return sorted(found.values(), key=lambda row: row[1].lower())


def set_layer(scene, layer, on):
    """Turn one layer on or off for the scene; turning one on turns the others of its group off."""
    current = choices(scene)
    current[layer] = 1 if on else 0
    if on:
        for chunk in map_chunks.chunks(scene):
            groups = _read(chunk, GROUPS_TAG)
            group = groups.get(layer)
            if group:
                for other, other_group in groups.items():
                    if other_group == group and other != layer:
                        current[other] = 0
    scene[CHOICES] = current
    return apply(scene)


def reset(scene):
    """Back to the state's own layers."""
    if CHOICES in scene:
        del scene[CHOICES]
    return apply(scene)


def _state_changed(self, context):
    apply(self)


def register():
    setattr(bpy.types.Scene, STATE, bpy.props.EnumProperty(
        name="State", items=STATE_ITEMS, default="default", update=_state_changed,
        description="Which of the map's data layers the scene shows. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, STATE):
        delattr(bpy.types.Scene, STATE)
