"""A clip's material controllers beyond the custom parameters: replacements and dissolve over the notify's window.

`clip_states.controller` keys a controller's custom parameters (`CustomParam`) itself. This module adds what the cooked
cache does in its other modes, on the same Start / Loop / End window and phase law (`clip_states.phase_points`; curves
at the phase factor 0..1, End from factor 0 at the notify's end):

* **ReplaceMaterial / ReplaceBaseMaterials** -- the import already built each controller's state material on the parts
  it reaches (`states/controllers.py`, recorded in `ww_buff_states`; a folder state is keyed by the DataAsset's name, a
  cue's by its buff, its material tagged `ww_controller`). Over the window the part shows that state:
  - a material: a `WW_ClipMaterial` modifier first in the part's stack (`Set Material`, Selection = the keyed `On`), so
    the outline and the other modifiers run after it as they do on a shown Buff State;
  - `M_Empty` (`hidden`): the same modifier with `Hide`, which deletes the part's faces while `On`;
  - a live modifier (the Calbrena wing's `Effect Shell`): that modifier (`buff_states.live_modifier`) with the state's
    inputs, its `show_viewport` / `show_render` keyed on over the window;
  - the replacement's own float curves (`MaterialReplaceParam.ReplaceMaterialFloatParameters`) keyed on the state
    material's group inputs, as the custom parameters are on the part's.
  Not keyed (reported): an outline copy or outline input set (`outline`, `outline_inputs`), the 1 mm camera offset.
* **Dissolve** (`bUseDissolve`) -- on the parts that carry the fire dissolve (`controller_states.dissolve_parts`):
  `GN_SharedValues` `UseDissolve` keyed on over the window and `Dissolve Progress` keyed from the `DissolveProgress`
  curves; the other dissolve values at their Loop value (`controller_states.dissolve_values`) for the window. The
  controller's mask image and noise UV map are set on the part's material and its outline (neither can be keyed:
  they only show while `UseDissolve` is on), the ones before recorded on the material (`ww_clip_dissolve_maps`).

Every key and modifier is recorded per clip (`ww_clip_swaps` on the object) so Remove Clip Effects (`remove`) takes
them away and puts the values back.
"""

import json

import bpy

from ..core import modifiers
from ..effects import effect_sources

REPLACE = "EKuroCharacterControllerApplyType::ReplaceMaterial"
REPLACE_BASE = "EKuroCharacterControllerApplyType::ReplaceBaseMaterials"
GROUP_NAME = "WW_ClipMaterial"
MODIFIER_PREFIX = "Clip "
RECORD = "ww_clip_swaps"        # on an object: {clip: {"modifiers": [names], "paths": {data path: value before}}}
MAPS = "ww_clip_dissolve_maps"  # on a material: {clip: {"image": name or None, "uv": map or None}}
ON, HIDE, MATERIAL = "On", "Hide", "Material"


# ---------------------------------------------------------------------- the node group

def clip_group():
    """`WW_ClipMaterial` (made once): Set Material on the selection `On`, faces deleted where `On` and `Hide`."""
    group = bpy.data.node_groups.get(GROUP_NAME)
    if group is not None:
        return group
    group = bpy.data.node_groups.new(GROUP_NAME, "GeometryNodeTree")
    face = group.interface
    face.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    face.new_socket(MATERIAL, in_out="INPUT", socket_type="NodeSocketMaterial")
    face.new_socket(ON, in_out="INPUT", socket_type="NodeSocketBool")
    face.new_socket(HIDE, in_out="INPUT", socket_type="NodeSocketBool")
    face.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = group.nodes, group.links
    source = nodes.new("NodeGroupInput")
    out = nodes.new("NodeGroupOutput")
    setter = nodes.new("GeometryNodeSetMaterial")
    both = nodes.new("FunctionNodeBooleanMath")
    both.operation = "AND"
    drop = nodes.new("GeometryNodeDeleteGeometry")
    drop.domain = "FACE"
    links.new(source.outputs["Geometry"], setter.inputs["Geometry"])
    links.new(source.outputs[ON], setter.inputs["Selection"])
    links.new(source.outputs[MATERIAL], setter.inputs["Material"])
    links.new(source.outputs[ON], both.inputs[0])
    links.new(source.outputs[HIDE], both.inputs[1])
    links.new(setter.outputs["Geometry"], drop.inputs["Geometry"])
    links.new(both.outputs[0], drop.inputs["Selection"])
    links.new(drop.outputs["Geometry"], out.inputs["Geometry"])
    return group


# ---------------------------------------------------------------------- keys

def remember(obj, anim, modifier=None, path=None, value=None):
    found = json.loads(obj.get(RECORD, "{}"))
    entry = found.setdefault(anim, {"modifiers": [], "paths": {}})
    if modifier is not None and modifier not in entry["modifiers"]:
        entry["modifiers"].append(modifier)
    if path is not None and path not in entry["paths"]:
        entry["paths"][path] = value
    obj[RECORD] = json.dumps(found)


def constant_keys(obj, path, keys):
    """`path` on `obj` keyed at each (frame, value), constant interpolation."""
    for frame, value in keys:
        holder, prop = obj.path_resolve(path.rsplit(".", 1)[0]), path.rsplit(".", 1)[1]
        setattr(holder, prop, value)
        obj.keyframe_insert(path, frame=frame)
    data = obj.animation_data
    if data is None or data.action is None:
        return
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    for curve in (bag.fcurves if bag is not None else []):
        if curve.data_path == path:
            for point in curve.keyframe_points:
                point.interpolation = "CONSTANT"


def window_keys(start, on, off):
    """Off at the clip's start (when the window opens later), on at `on`, off at `off`."""
    return ([(start, False)] if on > start else []) + [(on, True), (off, False)]


# ---------------------------------------------------------------------- replacements

def state_entries(objects, controller):
    """[(object, its state entry, the state material or None)] of the controller's built states on `objects`."""
    leaf = effect_sources.leaf(controller)
    found = []
    for obj in objects:
        try:
            states = json.loads(obj.get("ww_buff_states", "{}"))
        except ValueError:
            continue
        for key, entry in states.items():
            material = bpy.data.materials.get(entry.get("material") or "")
            if key == leaf or (material is not None and material.get("ww_controller") == leaf):
                found.append((obj, entry, material))
                break
    return found


def swap_modifier(obj, name, material, hide):
    group = clip_group()
    modifier = obj.modifiers.get(name) or obj.modifiers.new(name, "NODES")
    modifier.node_group = group
    ids = modifiers.input_identifiers(group)
    if material is not None:
        modifiers.set_input(modifier, ids[MATERIAL], material)
    modifiers.set_input(modifier, ids[HIDE], bool(hide))
    index = list(obj.modifiers).index(modifier)
    if index:
        obj.modifiers.move(index, 0)        # first: the outline and the rest run on the swapped part
    return modifier, ids


def replacement(ctx, armature, objects, controller, properties, start, on, off, anim, keys_of):
    """Report lines; keys the controller's built states on `objects` over [on, off]. `keys_of(group)`: the
    [(frame, value)] of one parameter group over the window (`clip_states.phase_points`)."""
    from ..states import buff_states
    from ..shading import outlines
    name = effect_sources.leaf(controller)
    entries = state_entries(objects, controller)
    if not entries:
        return ["%s: its replacement is not built on this model (no Buff State for it), not keyed" % name]
    lines, shown, skipped = [], [], set()
    floats = (properties.get("MaterialReplaceParam") or {}).get("ReplaceMaterialFloatParameters") or []
    keyed_floats = set()
    for obj, entry, material in entries:
        if entry.get("live"):
            found = outlines.outline_modifiers(obj)
            live = buff_states.live_modifier(obj, entry["live"], found[0] if found else None)
            if live is None:
                skipped.add("live modifier %s" % entry["live"].get("modifier"))
                continue
            items = {i.name: i for i in buff_states.input_items(live.node_group)}
            for key, value in (entry["live"].get("inputs") or {}).items():
                if key in items:
                    modifiers.set_input(live, items[key].identifier,
                                        buff_states.typed(value, items[key].socket_type))
            for prop in ("show_viewport", "show_render"):
                path = 'modifiers["%s"].%s' % (live.name, prop)
                remember(obj, anim, path=path, value=getattr(live, prop))
                constant_keys(obj, path, window_keys(start, on, off))
            shown.append("%s (%s)" % (obj.name, live.name))
        if entry.get("material") and material is None and not entry.get("hidden"):
            skipped.add("the state material %s (not in the file)" % entry["material"])
        elif entry.get("material") or entry.get("hidden"):
            modifier, ids = swap_modifier(obj, MODIFIER_PREFIX + name, material, entry.get("hidden"))
            remember(obj, anim, modifier=modifier.name)
            constant_keys(obj, modifiers.input_path(modifier, ids[ON]), window_keys(start, on, off))
            shown.append("%s %s" % (obj.name, "hidden" if entry.get("hidden") else "-> " + material.name))
        for key in ("outline", "outline_inputs"):
            if entry.get(key):
                skipped.add("its %s" % key.replace("_", " "))
        if entry.get("offset"):
            skipped.add("the 1 mm camera offset")
        if material is not None and floats and material.name not in keyed_floats:
            keyed_floats.add(material.name)
            from . import clip_states
            for item in floats:
                points = keys_of(item.get("Group") or {})
                for socket in clip_states.sockets_named(material, item.get("Name")):
                    clip_states.remember(material, anim, socket)
                    before = socket.default_value
                    for at, value in points:
                        socket.default_value = clip_states.as_value(value, socket)
                        socket.keyframe_insert("default_value", frame=at)
                    socket.default_value = before
    if shown:
        lines.append("%s: replacement shown from %.2f to %.2f on %s%s" % (
            name, on, off, ", ".join(shown),
            "; its float curves keyed (%s)" % ", ".join(str(i.get("Name")) for i in floats) if floats else ""))
    if skipped:
        lines.append("%s: not keyed over time: %s" % (name, ", ".join(sorted(skipped))))
    return lines


# ---------------------------------------------------------------------- dissolve

def dissolve(ctx, armature, properties, controller, start, on, off, anim, keys_of):
    """Report lines; `UseDissolve` and `Dissolve Progress` keyed on the fire-dissolve parts over [on, off]."""
    from ..states import controller_states
    from ..shading import fire_dissolve
    name = effect_sources.leaf(controller)
    targets = controller_states.dissolve_parts(armature, properties)
    if not targets:
        return ["%s: its dissolve reaches no part with the fire dissolve, not keyed" % name]
    progress = keys_of((properties.get("DissolveParam") or {}).get("DissolveProgress") or {})
    values, _loop, image_path, noise_uv = controller_states.dissolve_values(properties)
    root, _model = controller_states.export_root(armature)
    image = dissolve_image(root, image_path) if image_path else None
    missing = image_path and image is None
    done = []
    for obj, material in targets:
        for modifier in obj.modifiers:
            if modifier.type != "NODES" or modifier.node_group is None \
                    or modifier.node_group.name.split(".")[0] != fire_dissolve.SHARED_VALUES:
                continue
            ids = modifiers.input_identifiers(modifier.node_group)
            if fire_dissolve.SHARED_USE in ids:
                path = modifiers.input_path(modifier, ids[fire_dissolve.SHARED_USE])
                remember(obj, anim, path=path, value=bool(modifiers.get_input(modifier, ids[fire_dissolve.SHARED_USE])))
                constant_keys(obj, path, window_keys(start, on, off))
            if fire_dissolve.SHARED_INPUT in ids and progress:
                path = modifiers.input_path(modifier, ids[fire_dissolve.SHARED_INPUT])
                remember(obj, anim, path=path, value=float(modifiers.get_input(modifier, ids[fire_dissolve.SHARED_INPUT])))
                for at, value in progress:
                    modifiers.set_input(modifier, ids[fire_dissolve.SHARED_INPUT], float(value))
                    obj.keyframe_insert(path, frame=at)
        node = material.node_tree.nodes.get(fire_dissolve.GROUP)
        if node is not None and values:
            from . import clip_states
            for key, value in values.items():
                socket = node.inputs.get(key)
                if socket is None or socket.is_linked:
                    continue
                clip_states.remember(material, anim, socket)
                before = socket.default_value
                before = tuple(before) if hasattr(before, "__len__") else before
                for at, held in ((on, value), (off, before)):
                    socket.default_value = fire_dissolve.fit(socket, list(held) if isinstance(held, tuple) else held)
                    socket.keyframe_insert("default_value", frame=at)
                socket.default_value = fire_dissolve.fit(socket, list(before) if isinstance(before, tuple) else before)
        from ..states import state_switch
        outline = state_switch.outline_for(armature, material.get("ww_source"))
        for target, prefix in ((material, ""), (outline, fire_dissolve.OUTLINE_PREFIX)):
            if target is not None and target.node_tree is not None:
                set_maps(target, anim, prefix, image, noise_uv)
        done.append(obj.name)
    lines = ["%s: dissolve keyed from %.2f to %.2f on %s (progress %s; other values at Loop%s%s)" % (
        name, on, off, ", ".join(done), "keyed" if progress else "not in the data",
        "; image %s" % image.name if image is not None else "", "; noise UV %s" % noise_uv if noise_uv else "")]
    if missing:
        lines.append("%s: its dissolve image %s is not in the export; the material's own stays"
                     % (name, effect_sources.leaf(image_path)))
    return lines


def dissolve_image(root, image_path):
    """The controller's dissolve mask from the export, or None."""
    from pathlib import Path
    if root is None:
        return None
    stem = image_path[:-4] if image_path.endswith(".png") else image_path.rsplit(".", 1)[0]
    path = Path(root) / (stem + ".png")
    return bpy.data.images.load(str(path), check_existing=True) if path.is_file() else None


def set_maps(material, anim, prefix, image, noise_uv):
    """The dissolve's mask image and noise UV map on `material` (its `E_Tex` / `E_ Noise UV` nodes), the ones before
    kept per clip for `remove`."""
    nodes = material.node_tree.nodes
    tex, noise = nodes.get(prefix + "E_Tex"), nodes.get(prefix + "E_ Noise UV")
    if (tex is None or image is None) and (noise is None or not noise_uv):
        return
    found = json.loads(material.get(MAPS, "{}"))
    found.setdefault(anim, {"image": tex.image.name if tex is not None and tex.image is not None else None,
                            "uv": noise.uv_map if noise is not None else None})
    material[MAPS] = json.dumps(found)
    if tex is not None and image is not None:
        tex.image = image
    if noise is not None and noise_uv:
        noise.uv_map = noise_uv


def restore_maps(anim):
    from ..shading import fire_dissolve
    for material in [m for m in bpy.data.materials if MAPS in m]:
        found = json.loads(material[MAPS])
        before = found.pop(anim, None)
        if before is not None and material.node_tree is not None:
            prefix = fire_dissolve.OUTLINE_PREFIX if material.node_tree.nodes.get(
                fire_dissolve.OUTLINE_PREFIX + "E_Tex") is not None else ""
            tex, noise = material.node_tree.nodes.get(prefix + "E_Tex"), material.node_tree.nodes.get(prefix + "E_ Noise UV")
            if tex is not None and before.get("image") in bpy.data.images:
                tex.image = bpy.data.images[before["image"]]
            if noise is not None and before.get("uv"):
                noise.uv_map = before["uv"]
        if found:
            material[MAPS] = json.dumps(found)
        else:
            del material[MAPS]


# ---------------------------------------------------------------------- removal

def remove(armature, anim):
    """The clip's swap modifiers and keyed modifier values off, the values before back."""
    restore_maps(anim)
    for obj in [o for o in armature.children_recursive if RECORD in o]:
        found = json.loads(obj[RECORD])
        entry = found.pop(anim, None)
        if entry is None:
            continue
        data = obj.animation_data
        paths = set(entry.get("paths") or {})
        names = set(entry.get("modifiers") or [])
        if data is not None and data.action is not None:
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
            for curve in [c for c in (bag.fcurves if bag is not None else [])
                          if c.data_path in paths or any('modifiers["%s"]' % n in c.data_path for n in names)]:
                bag.fcurves.remove(curve)
        for path, value in (entry.get("paths") or {}).items():
            try:
                holder = obj.path_resolve(path.rsplit(".", 1)[0])
                setattr(holder, path.rsplit(".", 1)[1], value)
            except (ValueError, AttributeError, TypeError):
                pass
        for name in names:
            modifier = obj.modifiers.get(name)
            if modifier is not None:
                modifiers.remove(obj, modifier)
        if found:
            obj[RECORD] = json.dumps(found)
        else:
            del obj[RECORD]
