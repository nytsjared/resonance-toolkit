"""The compositor's inputs and effect switches, wherever the file keeps them.

The compositor's inputs are in the Properties editor's "Compositor & Effects" tab: a scene holds
`compositor_effects`, each a node group with its inputs set like a geometry-nodes modifier's
(`effect.properties.inputs.<identifier>.value`). A shader file can feed `CompositorWuwa`'s inputs (the
`DepthMask*` values, and in older files the `Use*` switches) from `WW_Compositor`'s own interface, so a value
written on the `CompositorWuwa` node does nothing there.

An input is found by **name** and written in every place that has it:

* each compositor effect whose group has an input of that name;
* an **unlinked** input of that name on a `CompositorWuwa` group node (older shader files).

An effect with a stack entry of its own (distortion, effect space) is switched by that entry instead
(`switch`).
"""

import json

from ..core import naming

GROUP = "CompositorWuwa"
MAIN = "WW_Compositor"
# The split stack: `WW_Compositor` / `CompositorWuwa` are gone from the stack; the entries WW_HETACloth and WW_Rim
# (in this order) took their place. An older file has the one entry `WW_Compositor` instead.
SPLIT_ENTRIES = ("WW_HETACloth", "WW_Rim")


def compositor_tree(scene):
    """The scene's main compositing group, `WW_Compositor`, found in the stack by name. `compositing_node_group` is
    the *active* effect's group (the one last selected in Compositor & Effects, `WW_AlwaysFront` in the saved shader
    .blend) and setting it replaces that entry's group, so it is not used to find the main one."""
    return next((e.node_group for e in scene.compositor_effects if e.node_group is not None
                 and naming.same(e.node_group.name, MAIN)), None)


def is_split_stack(scene):
    """The stack holds the split entries (`WW_HETACloth` / `WW_Rim`, by their groups) and no `WW_Compositor`."""
    names = [naming.strip_suffix(e.node_group.name) for e in scene.compositor_effects if e.node_group is not None]
    return MAIN not in names and any(n in names for n in ("WW_HETACloth", "WW_Rim"))


def group_nodes(scene):
    """The `CompositorWuwa` group nodes of the scene's compositing tree (none in the split stack: its switches and
    values are the entries' own inputs, which `set_input` writes)."""
    tree = compositor_tree(scene)
    if tree is None:
        return []
    return [n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
            and naming.strip_suffix(n.node_tree.name) == GROUP]


def interface_inputs(tree, name):
    return [i for i in tree.interface.items_tree if getattr(i, "item_type", "") == "SOCKET"
            and i.in_out == "INPUT" and i.name == name] if tree is not None else []


def _effect_inputs(scene, name):
    found = []
    for effect in scene.compositor_effects:
        for item in interface_inputs(effect.node_group, name):
            slot = getattr(effect.properties.inputs, item.identifier, None)
            if slot is not None:
                found.append(slot)
    return found


def has_input(scene, name):
    """Does the compositor have an input called `name` anywhere?"""
    return bool(_effect_inputs(scene, name)) or any(name in n.inputs for n in group_nodes(scene))


def values(scene, name):
    """Every value `name` holds, in the places `set_input` writes (for checks and reports)."""
    found = [float(slot.value) for slot in _effect_inputs(scene, name)]
    for node in group_nodes(scene):
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            found.append(float(socket.default_value))
    return found


# In GustlingWaters_V2's compositor the distortion block is a stack entry of its own
# (`WW_Distortion`), off by default; an effect is on when its entry is enabled for
# render, in place of a `Use*` input at 1. `Bloom` is the entry `WW_Bloom`, `Cutscene Letterbox`
# `WW_CutsceneLetterbox` (their groups are named `Bloom` and `Cutscene Letterbox`).

def entry(scene, name):
    """The compositor stack entry called `name` (Blender's suffix stripped), else the one whose group is, or None."""
    effects = list(scene.compositor_effects)
    return next((e for e in effects if naming.same(e.name, name)), None) or next(
        (e for e in effects if e.node_group is not None and naming.same(e.node_group.name, name)), None)


def has_switch(scene, entry_name, input_name):
    """The effect can be switched: its own stack entry, or the `Use*` input of an older file."""
    return entry(scene, entry_name) is not None or has_input(scene, input_name)


def switch(scene, entry_name, input_name, on):
    """An effect on or off: its stack entry's `enable_for_render` when the file has one (the preview is left as the
    file has it), else the `Use*` input at 1 / 0 (older files). Returns how: 'entry', 'input' or None."""
    found = entry(scene, entry_name)
    if found is not None:
        found.enable_for_render = bool(on)
        follow_aovs(scene)
        return "entry"
    return "input" if set_input(scene, input_name, 1.0 if on else 0.0) else None


def is_on(scene, entry_name, input_name):
    """The effect's state where `switch` writes it: the entry's render flag, else the input's values (all 1)."""
    found = entry(scene, entry_name)
    if found is not None:
        return bool(found.enable_for_render)
    held = values(scene, input_name)
    return bool(held) and all(v == 1.0 for v in held)


def set_input(scene, name, value):
    """Write `value` to the compositor input `name` everywhere it is set. Returns the number of places."""
    written = 0
    for slot in _effect_inputs(scene, name):
        slot.value = value
        written += 1
    for node in group_nodes(scene):
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked:
            socket.default_value = value
            written += 1
    return written


# ---------------------------------------------------------------------- AOVs

# On the scene: {view layer: {AOV: type}} taken off while no enabled stack entry reads them.
PARKED_AOVS = "ww_parked_aovs"
RENDER_LAYERS = "CompositorNodeRLayers"


def aov_readers(scene):
    """{(view layer, AOV): [(stack entry, enabled)]}: which entries read each AOV, from their Render Layers nodes."""
    found = {}
    for effect in scene.compositor_effects:
        group = effect.node_group
        if group is None:
            continue
        on = bool(effect.enable_for_render or effect.enable_for_preview)
        for node in group.nodes:
            if node.bl_idname != RENDER_LAYERS or not node.layer:
                continue
            for socket in node.outputs:
                if socket.is_linked:
                    found.setdefault((node.layer, socket.name), []).append((effect.name, on))
    return found


def parked(scene):
    """{view layer: {AOV: type}} taken off for now (`follow_aovs`)."""
    try:
        return json.loads(scene.get(PARKED_AOVS, "{}"))
    except (TypeError, ValueError):
        return {}


def layer_aovs(scene, layer):
    """{AOV: type} of a view layer, the ones taken off for now included: what the layer collects when its effects are
    on."""
    found = dict(parked(scene).get(layer.name, {}))
    found.update({a.name: a.type for a in layer.aovs})
    return found


def follow_aovs(scene):
    """Collect an AOV only while a stack entry that reads it is on, for render or the viewport. Every AOV a view layer
    collects costs shading and a copy off the GPU on every rendered frame, the effects' ones too on a scene without
    those effects (three for the HETA cloth). An AOV taken off is remembered with its type and put back
    when an entry reading it is switched on; the compositor's links to it survive in between. An AOV no entry reads
    is left alone."""
    readers = aov_readers(scene)
    held = parked(scene)
    for layer in scene.view_layers:
        mine = held.setdefault(layer.name, {})
        for aov in list(layer.aovs):
            entries = readers.get((layer.name, aov.name))
            if entries and not any(on for _name, on in entries):
                mine[aov.name] = aov.type
                layer.aovs.remove(aov)
        present = {a.name for a in layer.aovs}
        for name, kind in list(mine.items()):
            entries = readers.get((layer.name, name), [])
            if any(on for _name, on in entries) or not entries:
                if name not in present:
                    added = layer.aovs.add()
                    added.name, added.type = name, kind
                del mine[name]
        if not mine:
            del held[layer.name]
    scene[PARKED_AOVS] = json.dumps(held)
