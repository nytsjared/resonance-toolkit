"""State blocks: a material controller's game timing as NLA strips the user owns (BuildingBlocksDesign slice 1a).

A block is one controller (a `KuroMaterialContainerDataCache` DataAsset) on one character. Adding it builds no new
material and bakes no keys on materials. Instead:

* **Values live on the part objects** as custom properties (`ww_blk_<param>`, `ww_blk_<param>_on`; a colour parameter
  as an RGB array plus `ww_blk_<param>_a` for its fourth component). The part's materials read them with Attribute
  (Object) nodes, mixed over the material's own value by the `_on` property (`wire`). So the materials stay shared, the
  values are per object and keyable, and with `_on` at 0 the material is exactly as before.
* **Timing is NLA strips** on each part object: tracks `Block <controller> Start / Loop / End` (Blender puts no two
  touching strips on one track) holding a **Start** strip (the Start curves
  over `RangeTime.Start`), a **Loop** strip (the Loop curves over `RangeTime.Loop`, Repeat until the hold ends) and an
  **End** strip (the End curves over `RangeTime.End`). Curves are F-curves on the properties at the phase factor
  (key time x phase length, or seconds with `bUseAbsoluteSpaceCurve`), with the game keys' interpolation (linear,
  constant; cubic as Bezier). Drag a strip to move it, scale it to change speed, change Repeat to hold longer, edit
  the curves in the Graph Editor. Strips of several parts move together when selected together in the NLA editor.
* Below them a **Blocks base** track holds every block property at "off" (HOLD both ways), so outside the strips the
  parts show their own material values.
* **Dissolve** (`bUseDissolve`, the character fire dissolve): the part's `GN_SharedValues` `UseDissolve` and
  `Dissolve Progress` modifier inputs are the animated values (the base holds their values before), and the other
  dissolve values are set to the controller's Loop values (`controller_states.apply_dissolve`), as Controller State does.

* **Material swaps** (ReplaceMaterial / ReplaceBaseMaterials, slice 1b): the state the import built for the
  controller on each part (`ww_buff_states`) shows through a `WW_StateSwap` modifier last in the part's stack (Replace
  Material body -> state, outline -> state outline, while the keyed `On`; faces deleted for a swap to M_Empty). No
  slot changes, so the outline's msgbus follow is not needed. A part on M_Empty is shown over the phases, a state's
  live modifier (the wing's Effect Shell) is shown over them, its outline input set is keyed as values, and the
  replacement's float curves reach the state material through the attributes.

Not in this slice (reported): the E rim and the other standard channels, the 1 mm camera offset and see-through mask
of a swap, controller groups (add their members one by one).

The registry (`ww_blocks` on the armature) lists each block's controller, objects, materials and timing, so Remove
State Block takes exactly its own tracks and actions away and unwires material inputs no block reads any more.
"""

import json

import bpy

from ..core import modifiers
from ..effects import effect_sources
from ..core import reroute

REGISTRY = "ww_blocks"
TRACK = "Block %s"
BASE_TRACK = "Blocks base"
BASE_ACTION = "WW Blocks base %s"
NODE_TAG = "ww_blk"                     # on a wired material node: the parameter it serves
PHASES = (("Start", "StartCurve"), ("Loop", "LoopCurve"), ("End", "EndCurve"))
INTERP = {"RCIM_Linear": "LINEAR", "RCIM_Constant": "CONSTANT", "RCIM_Cubic": "BEZIER", "RCIM_None": "CONSTANT"}
CUSTOM_LISTS = (("CustomFloatParameters", False), ("CustomColorParameters", True))
CHANNELS = ("R", "G", "B", "A")
DISSOLVE_USE, DISSOLVE_PROGRESS = "UseDissolve", "Dissolve Progress"


# ---------------------------------------------------------------------- names

def prop(param):
    return "ww_blk_" + param


def prop_on(param):
    return "ww_blk_%s_on" % param


def prop_alpha(param):
    return "ww_blk_%s_a" % param


def path(name):
    return '["%s"]' % name


def scene_rate(scene):
    return scene.render.fps / (scene.render.fps_base or 1.0)


# ---------------------------------------------------------------------- the game curves

def phase_keys(holder, span, absolute, channel=None):
    """[(seconds from the phase's start, value, interpolation)] of one phase of one channel, or [] when it has neither
    curve nor constant. `channel` (0-3): a colour parameter's R, G, B, A (`ColorCurves`, `ColorCurves[1]` ...)."""
    if not isinstance(holder, dict):
        return []
    curve = holder.get("Curve") or {}
    if channel is None:
        keys = (curve.get("EditorCurveData") or {}).get("Keys") or []
    else:
        keys = (curve.get("ColorCurves" if channel == 0 else "ColorCurves[%d]" % channel) or {}).get("Keys") or []
    if holder.get("bUseCurve") and keys:
        return [(float(k["Time"]) * (1.0 if absolute else span), float(k["Value"]),
                 INTERP.get(k.get("InterpMode"), "LINEAR")) for k in keys]
    constant = holder.get("Constant")
    if constant is None:
        return []
    if channel is not None:
        constant = constant.get(CHANNELS[channel]) if isinstance(constant, dict) else None
        if constant is None:
            return []
    return [(0.0, float(constant), "CONSTANT")]


def lengths(properties, rate):
    """(Start, Loop, End) phase lengths in frames from `RangeTime`."""
    span = properties.get("RangeTime") or {}
    return tuple(float(span.get(name) or 0.0) * rate for name in ("Start", "Loop", "End"))


# ---------------------------------------------------------------------- material wiring

def wire(material, param, color):
    """The material's unlinked group inputs named `param` (and `<param> A` for a colour) read the object's block
    properties: Mix(own value, Attribute, factor = the `_on` property). Idempotent. Returns the inputs wired."""
    tree = material.node_tree
    wired = []
    for node in [n for n in tree.nodes if n.type == "GROUP"]:
        for socket in node.inputs:
            if not hasattr(socket, "default_value"):
                continue
            if socket.is_linked:
                if socket.name in (param, param + " A") and (reroute.source_node(socket) is not None and reroute.source_node(socket).get(NODE_TAG) == param):
                    wired.append("%s.%s" % (node.name, socket.name))       # another block wired it already
                continue
            if socket.name == param:
                kind = "color" if color and len(getattr(socket, "default_value", ())) >= 3 else "float"
            elif color and socket.name == param + " A":
                kind = "alpha"
            else:
                continue
            x, y = node.location.x - 520, node.location.y - 40 * len(wired)
            value = tree.nodes.new("ShaderNodeAttribute")
            value.attribute_type = "OBJECT"
            value.attribute_name = prop_alpha(param) if kind == "alpha" else prop(param)
            switch = tree.nodes.new("ShaderNodeAttribute")
            switch.attribute_type = "OBJECT"
            switch.attribute_name = prop_on(param)
            mix = tree.nodes.new("ShaderNodeMix")
            if kind == "color":
                mix.data_type = "RGBA"
                own = tree.nodes.new("ShaderNodeRGB")
                own.outputs[0].default_value = tuple(socket.default_value)[:4] + (1.0,) * (4 - len(socket.default_value))
                tree.links.new(own.outputs[0], mix.inputs[6])
                tree.links.new(value.outputs["Color"], mix.inputs[7])
                result = mix.outputs[2]
            else:
                mix.data_type = "FLOAT"
                own = tree.nodes.new("ShaderNodeValue")
                own.outputs[0].default_value = float(socket.default_value)
                tree.links.new(own.outputs[0], mix.inputs[2])
                tree.links.new(value.outputs["Fac"], mix.inputs[3])
                result = mix.outputs[0]
            tree.links.new(switch.outputs["Fac"], mix.inputs[0])
            tree.links.new(result, socket)
            for i, made in enumerate((own, value, switch, mix)):
                made[NODE_TAG] = param
                made["ww_blk_socket"] = "%s|%s" % (node.name, socket.identifier)
                made.label = "Block %s" % param
                made.location = (x + (220 if made is mix else 0), y - 60 * i)
            wired.append("%s.%s" % (node.name, socket.name))
    return wired


def unwire(material, param):
    """Take a parameter's block nodes out: the input gets its own value back, unlinked."""
    tree = material.node_tree
    mine = [n for n in tree.nodes if n.get(NODE_TAG) == param]
    for node in [n for n in mine if n.type == "VALUE" or n.type == "RGB"]:
        group_name, identifier = node.get("ww_blk_socket", "|").split("|", 1)
        group = tree.nodes.get(group_name)
        socket = next((s for s in group.inputs if s.identifier == identifier), None) if group else None
        if socket is not None:
            reroute.unlink(tree, socket)
            value = node.outputs[0].default_value
            socket.default_value = value[:len(socket.default_value)] if hasattr(value, "__len__") else value
    for node in mine:
        tree.nodes.remove(node)


# ---------------------------------------------------------------------- actions and strips

def channel_specs(properties, objects):
    """[(data path, index, {phase: holder}, off value, label)] the block animates, plus the report lines."""
    specs, lines = [], []
    for key, color in CUSTOM_LISTS:
        for item in (properties.get("CustomParam") or {}).get(key) or []:
            name, group = item.get("Name"), item.get("Group") or {}
            if not name:
                continue
            if color:
                for c in range(3):
                    specs.append((path(prop(name)), c, group, 0.0, name, c))
                specs.append((path(prop_alpha(name)), None, group, 0.0, name, 3))
            else:
                specs.append((path(prop(name)), None, group, 0.0, name, None))
            specs.append((path(prop_on(name)), None, None, 0.0, name, "on"))
    return specs, lines


def ensure_props(obj, specs):
    for data_path, index, _group, off, _name, _channel in specs:
        key = data_path[2:-2]
        if key in obj:
            continue
        obj[key] = [off, off, off] if index is not None else off


def new_action(name, obj):
    action = bpy.data.actions.new(name)
    slot = action.slots.new(id_type="OBJECT", name=obj.name)
    return action, slot


def fill(action, slot, curves, length):
    """`curves`: {(data path, index): [(frame, value, interpolation)]}; the action's manual range 0..length."""
    from bpy_extras import anim_utils
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    for (data_path, index), keys in curves.items():
        if not keys:
            continue
        curve = bag.fcurves.new(data_path, index=index or 0)
        points = curve.keyframe_points
        points.add(len(keys))
        for point, (frame, value, interp) in zip(points, keys):
            point.co = (frame, value)
            point.interpolation = interp
            point.handle_left_type = point.handle_right_type = "AUTO_CLAMPED"
        curve.update()
    action.use_frame_range = True
    action.frame_start, action.frame_end = 0.0, max(1.0, float(length))


def add_strip(track, action, slot, frame, name, repeat=1.0, extrapolation="NOTHING"):
    strip = track.strips.new(name, int(round(frame)), action)
    strip.action_slot = slot
    strip.frame_start_ui = frame
    strip.repeat = max(0.01, repeat)
    strip.extrapolation = extrapolation
    strip.blend_type = "REPLACE"
    return strip


def base_track(obj, specs, offs):
    """The object's base track: every block property at its off value, held both ways."""
    data = obj.animation_data or obj.animation_data_create()
    track = next((t for t in data.nla_tracks if t.name == BASE_TRACK), None)
    name = BASE_ACTION % obj.name
    action = bpy.data.actions.get(name)
    if action is None:
        action, slot = new_action(name, obj)
    else:
        slot = action.slots[0]
    from bpy_extras import anim_utils
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    for data_path, index, *_rest in specs:
        if bag.fcurves.find(data_path, index=index or 0) is not None:
            continue
        curve = bag.fcurves.new(data_path, index=index or 0)
        curve.keyframe_points.add(1)
        curve.keyframe_points[0].co = (0.0, offs.get((data_path, index), 0.0))
        curve.keyframe_points[0].interpolation = "CONSTANT"
    action.use_frame_range = True
    action.frame_start, action.frame_end = 0.0, 1.0
    if track is None:
        track = data.nla_tracks.new()
        track.name = BASE_TRACK            # made before the object's first block track: it lies under them all
        add_strip(track, action, slot, 0, BASE_TRACK, extrapolation="HOLD")
    return track


# ---------------------------------------------------------------------- one block

def registry(armature):
    try:
        return json.loads(armature.get(REGISTRY, "{}"))
    except ValueError:
        return {}


def save(armature, found):
    armature[REGISTRY] = json.dumps(found)


def candidates(armature):
    """[(controller package, label)] of the character's controllers a block can animate (custom parameters or the
    fire dissolve)."""
    from ..states import controller_index, controller_states
    root, model = controller_states.export_root(armature)
    if root is None:
        return []
    found = []
    for item in controller_index.for_model(root, model):
        entry = controller_index.load(item)
        properties = (entry or {}).get("Properties") or {}
        custom = any((properties.get("CustomParam") or {}).get(k) for k, _c in CUSTOM_LISTS)
        swap = properties.get("MaterialApplyType") in SWAP_TYPES
        if not (custom or swap or properties.get("bUseDissolve")):
            continue
        package = effect_sources.norm(item.relative_to(root).with_suffix("").as_posix())
        found.append((package, item.stem))
    return sorted(found, key=lambda p: p[1].lower())


def add(armature, controller, start, hold_seconds, report, block_id=None, until=None, end_phase=True, extra=None):
    """Build one block for `controller` from frame `start`, its Loop held `hold_seconds` (0: one Loop pass) before
    the End phase. Returns the block id or None (reported).

    `block_id`: the block's name (default: the controller's; an existing block of that name is replaced).
    `until`: the game's window instead of a hold, as a clip plays it: the Start phase (cut at `until` when it is
    longer), the Loop repeated until frame `until`, the End phase from there. `end_phase` False: no End phase (a
    notify without an end plays the Start and one Loop pass). `extra`: fields kept in the block's registry row."""
    from . import clip_states
    from ..states import controller_states
    root, _model = controller_states.export_root(armature)
    name = effect_sources.leaf(controller)
    properties = clip_states.properties_of(root, controller) if root else None
    if properties is None or "RangeTime" not in properties:
        report.append("%s: not a controller in the export (a group? add its members)" % name)
        return None
    scene = bpy.context.scene
    rate = scene_rate(scene)
    start_len, loop_len, end_len = lengths(properties, rate)
    absolute = bool(properties.get("bUseAbsoluteSpaceCurve"))
    loop_from = start + start_len
    cut = None                                          # frames of the Start phase played, when cut short
    if until is not None:
        if until <= loop_from:
            cut, loop_from, repeat = max(0.0, until - start), until, 0.0
        else:
            repeat = (until - loop_from) / loop_len if loop_len > 0 else 0.0
        end_at = until
    else:
        repeat = max(1.0, hold_seconds * rate / loop_len) if loop_len > 0 else 0.0
        end_at = loop_from + (repeat * loop_len if loop_len > 0 else hold_seconds * rate)
    if not end_phase:
        end_len = 0.0
    block = {"controller": controller, "start": start, "end": end_at, "until": end_at, "end_phase": bool(end_phase),
             "objects": [], "materials": {}, "params": [], "dissolve": False}
    block.update(extra or {})
    targets = []                                        # (object, specs, offs)

    specs, _lines = channel_specs(properties, [])
    if specs:
        materials, why = clip_states.target_materials(armature, properties)
        if not materials:
            report.append("%s: %s; its custom parameters are not built" % (name, why or "no part reached"))
        from ..shading import see_through
        copies = see_through.copy_materials(armature)
        materials = list(materials) + [m.get(see_through.COPY_OF) for m in materials
                                       if m.get(see_through.COPY_OF) in copies]   # the see-through copies read the same values
        for material in materials:
            for key, color in CUSTOM_LISTS:
                for item in (properties.get("CustomParam") or {}).get(key) or []:
                    done = wire(material, item.get("Name"), color)
                    if done:
                        block["materials"].setdefault(material.name, []).append(item.get("Name"))
        params = sorted({p for ps in block["materials"].values() for p in ps})
        block["params"] = params
        used = [s for s in specs if s[4] in params]
        missing = sorted({s[4] for s in specs} - set(params))
        if missing:
            report.append("%s: no material input for %s" % (name, ", ".join(missing)))
        for obj in list(clip_states.target_objects(armature, None)) + see_through.copies_of(armature):
            worn = {slot.material for slot in obj.material_slots if slot.material is not None}
            for modifier in obj.modifiers:
                group = getattr(modifier, "node_group", None)
                if modifier.type == "NODES" and group is not None:
                    for item in group.interface.items_tree:
                        if getattr(item, "socket_type", "") == "NodeSocketMaterial" and item.in_out == "INPUT":
                            value = modifiers.get_input(modifier, item.identifier)
                            if value is not None:
                                worn.add(value)
            if used and any(m.name in block["materials"] for m in worn):
                ensure_props(obj, used)
                targets.append((obj, used, {}))
    block_id = block_id or name
    if properties.get("MaterialApplyType") in SWAP_TYPES:
        for obj, swap_specs_, offs in swap_targets(armature, controller, properties, report, block_id):
            targets.append((obj, swap_specs_, offs))
            block["swap"] = True
    if properties.get("bUseDissolve"):
        for obj, data_path_specs, offs in dissolve_specs(armature, properties, report, name):
            targets.append((obj, data_path_specs, offs))
            block["dissolve"] = True
    if not targets:
        report.append("%s: no part of the character to animate, no block" % name)
        return None
    merged = {}                                         # one target per object: custom values and dissolve together
    for obj, obj_specs, offs in targets:
        entry = merged.setdefault(obj.name, (obj, [], {}))
        entry[1].extend(s for s in obj_specs if s not in entry[1])
        entry[2].update(offs)
    targets = list(merged.values())

    found = registry(armature)
    if block_id in found:
        remove(armature, block_id, report, keep_wiring=True)
        found = registry(armature)
    for obj, obj_specs, offs in targets:
        base_track(obj, obj_specs, offs)
        data = obj.animation_data
        for (phase, key), length, at in zip(PHASES, (start_len, loop_len, end_len), (start, loop_from, end_at)):
            if length <= 0 or (phase == "Loop" and repeat <= 0.0):
                continue
            curves = curves_for(obj_specs, key, length, absolute, rate)
            if phase == "Loop":
                held = held_start(obj_specs, absolute, rate, start_len)
                for spot, keys in curves.items():
                    if not keys and held.get(spot) is not None:
                        curves[spot] = [(0.0, held[spot], "CONSTANT")]    # no Loop curve: the Start's last value
            if not any(curves.values()):
                continue
            # One track per phase: Blender puts no two touching strips on one track.
            track = data.nla_tracks.new()
            track.name = "%s %s" % (TRACK % block_id, phase)
            action, slot = new_action("Block %s %s %s" % (block_id, phase, obj.name), obj)
            fill(action, slot, curves, length)
            strip = add_strip(track, action, slot, at, "%s %s" % (block_id, phase),
                              repeat=repeat if phase == "Loop" else 1.0)
            if phase == "Start" and cut is not None and cut < length:
                strip.action_frame_end = max(0.01, cut)              # the window ends inside the Start phase
        block["objects"].append(obj.name)
        block.setdefault("paths", {})[obj.name] = sorted({"%s|%s" % (x[0], x[1] or 0) for x in obj_specs})
    block["marker"] = scene.timeline_markers.new(block_id, frame=int(round(start))).name   # the block's start
    found[block_id] = block
    save(armature, found)
    report.append("%s: block on %s from frame %.1f, Start %.1f / Loop %.1f x %.2f / End %.1f frames, End at %.1f" % (
        block_id, ", ".join(block["objects"]), start, start_len, loop_len, repeat, end_len, end_at))
    return block_id


def add_target(armature, block_id, obj, like):
    """Give `obj` (a see-through copy) the tracks of block `block_id` that `like` (the part it copies) has: the same
    properties and curves in actions of its own, and a place in the block's registry row. Returns True when done."""
    found = registry(armature)
    block = found.get(block_id)
    if block is None or like.name not in (block.get("objects") or []) or obj.name in block["objects"]:
        return False
    source = like.animation_data
    if source is None:
        return False
    for key in like.keys():
        if key.startswith("ww_blk_"):
            value = like[key]
            obj[key] = value.to_list() if hasattr(value, "to_list") else value
    data = obj.animation_data or obj.animation_data_create()
    for track in source.nla_tracks:
        if track.name != BASE_TRACK and not track.name.startswith(TRACK % block_id + " "):
            continue
        if track.name == BASE_TRACK and any(t.name == BASE_TRACK for t in data.nla_tracks):
            continue
        made = data.nla_tracks.new()
        made.name = track.name
        for strip in track.strips:
            if strip.action is None:
                continue
            action = strip.action.copy()
            action.name = strip.action.name.replace(like.name, obj.name) if like.name in strip.action.name \
                else "%s %s" % (strip.action.name, obj.name)
            slot = action.slots[0] if len(action.slots) else action.slots.new(id_type="OBJECT", name=obj.name)
            new = made.strips.new(strip.name, int(round(strip.frame_start)), action)
            new.action_slot = slot
            new.frame_start_ui = strip.frame_start
            new.repeat, new.extrapolation, new.blend_type = strip.repeat, strip.extrapolation, strip.blend_type
            new.action_frame_end = strip.action_frame_end
    block["objects"].append(obj.name)
    block.setdefault("paths", {})[obj.name] = list((block.get("paths") or {}).get(like.name, []))
    save(armature, found)
    return True


def from_clip(armature, controller, t0, end, label, report, extra=None, depth=0):
    """A controller a clip (or a buff) plays on the character as state blocks: from frame `t0` to the notify's end
    `end` (None: no end, so the Start and one Loop pass and no End phase), as the clip keys played it. A controller
    group gives one block per member from its delay. Block ids are `<label> <controller>`, numbered when the
    controller plays more than once. Returns the block ids made."""
    from . import clip_states
    from ..states import controller_index, controller_states
    root, model = controller_states.export_root(armature)
    if root is None:
        report.append("%s: the character's export folder is not found" % effect_sources.leaf(controller))
        return []
    rate = scene_rate(bpy.context.scene)
    members = clip_states.group_members(root, controller) if depth == 0 else None
    if members is not None:
        made = []
        report.append("%s: group of %d controller(s)" % (effect_sources.leaf(controller), len(members)))
        for member, delay in members:
            later = t0 + delay * rate
            stop = end if end is None or end > later else later
            made += from_clip(armature, member, later, stop, label, report, extra, depth=1)
        return made
    name = effect_sources.leaf(controller)
    properties = clip_states.properties_of(root, controller)
    if properties is None:
        report.append("%s is not in the export" % name)
        return []
    for _flag, kind in controller_index.unbuilt_kinds(properties, model):
        report.append("%s: %s not built (no add-on feature yet)" % (name, kind))
    found = registry(armature)
    base = "%s %s" % (label, name)
    block_id, n = base, 1
    while block_id in found:
        n += 1
        block_id = "%s.%d" % (base, n)
    end = end if end is not None and end > t0 else None
    made = add(armature, controller, t0, 0.0, report, block_id=block_id, until=end, end_phase=end is not None,
               extra=extra)
    return [made] if made else []


def held_start(specs, absolute, rate, start_len):
    """{(path, index): the Start phase's last value} of the value channels, for a phase without a Loop curve: the
    game holds the Start's last value until the End phase."""
    held = {}
    seconds = start_len / rate if rate else 0.0
    for data_path, index, group, _off, _name, channel in specs:
        if channel in ("on", "show") or (isinstance(channel, tuple) and channel[0] == "const"):
            continue
        keys = phase_keys((group or {}).get("StartCurve"), seconds, absolute,
                          channel if isinstance(channel, int) else None)
        if keys:
            held[(data_path, index)] = keys[-1][1]
    return held


def curves_for(specs, phase_key, length, absolute, rate):
    """{(path, index): [(frame, value, interpolation)]} of one phase. A colour channel reads its own curve (R, G, B on
    the RGB array, A on `_a`); the `_on` channels hold 1 over the phase; a dissolve channel its holder."""
    curves = {}
    seconds = length / rate if rate else 0.0
    for data_path, index, group, _off, _name, channel in specs:
        if channel == "on":
            curves[(data_path, index)] = [(0.0, 1.0, "CONSTANT")]
            continue
        if channel == "show":                           # hide_render / hide_viewport off over the phase
            curves[(data_path, index)] = [(0.0, 0.0, "CONSTANT")]
            continue
        if isinstance(channel, tuple) and channel[0] == "const":     # an outline input set's value over the phase
            curves[(data_path, index)] = [(0.0, float(channel[1]), "CONSTANT")]
            continue
        holder = (group or {}).get(phase_key)
        keys = phase_keys(holder, seconds, absolute, channel if isinstance(channel, int) else None)
        curves[(data_path, index)] = [(t * rate, v, i) for t, v, i in keys]
    return curves


SWAP_TYPES = ("EKuroCharacterControllerApplyType::ReplaceMaterial",
              "EKuroCharacterControllerApplyType::ReplaceBaseMaterials")
SWAP_GROUP = "WW_StateSwap"
SWAP_INPUTS = (("On", "NodeSocketBool"), ("Hide", "NodeSocketBool"), ("Body", "NodeSocketMaterial"),
               ("Body State", "NodeSocketMaterial"), ("Outline", "NodeSocketMaterial"),
               ("Outline State", "NodeSocketMaterial"))


def swap_group():
    """`WW_StateSwap` (made once): after the outline modifier, `Body` -> `Body State` and `Outline` -> `Outline State`
    (Replace Material) while `On`, the faces deleted while `On` and `Hide` (a swap to M_Empty). No material slot
    changes, so the outline's msgbus follow never fires and the file plays without the addon."""
    group = bpy.data.node_groups.get(SWAP_GROUP)
    if group is not None:
        return group
    group = bpy.data.node_groups.new(SWAP_GROUP, "GeometryNodeTree")
    face = group.interface
    face.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    for socket_name, socket_type in SWAP_INPUTS:
        face.new_socket(socket_name, in_out="INPUT", socket_type=socket_type)
    face.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = group.nodes, group.links
    source, out = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    last = source.outputs["Geometry"]
    for old, new in (("Body", "Body State"), ("Outline", "Outline State")):
        switch = nodes.new("GeometryNodeSwitch")
        switch.input_type = "MATERIAL"
        links.new(source.outputs["On"], switch.inputs["Switch"])
        links.new(source.outputs[old], switch.inputs["False"])
        links.new(source.outputs[new], switch.inputs["True"])
        replace = nodes.new("GeometryNodeReplaceMaterial")
        links.new(last, replace.inputs["Geometry"])
        links.new(source.outputs[old], replace.inputs["Old"])
        links.new(switch.outputs[0], replace.inputs["New"])
        last = replace.outputs["Geometry"]
    both = nodes.new("FunctionNodeBooleanMath")
    both.operation = "AND"
    links.new(source.outputs["On"], both.inputs[0])
    links.new(source.outputs["Hide"], both.inputs[1])
    drop = nodes.new("GeometryNodeDeleteGeometry")
    drop.domain = "FACE"
    links.new(last, drop.inputs["Geometry"])
    links.new(both.outputs[0], drop.inputs["Selection"])
    links.new(drop.outputs["Geometry"], out.inputs["Geometry"])
    return group


def swap_targets(armature, controller, properties, report, name):
    """[(object, specs, off values)] of a material swap: per part with a built state for the controller
    (`clip_swaps.state_entries`), a `WW_StateSwap` modifier last in its stack keyed `On`; a part on M_Empty shown over
    the phases; the state's live modifier shown over them; its outline input set as values over them; the
    replacement's float curves on the state material through the attributes (as custom parameters)."""
    from . import clip_swaps
    from ..shading import outlines, materials as materials_module
    from ..states import buff_states, controllers
    found, skipped = [], set()
    floats = (properties.get("MaterialReplaceParam") or {}).get("ReplaceMaterialFloatParameters") or []
    # Every mesh under the character with built states: its own parts and the placed components (the wing).
    holders = [o for o in armature.children_recursive if o.type == "MESH" and controllers.STATES_PROPERTY in o]
    entries = clip_swaps.state_entries(holders, controller)
    if not entries:
        report.append("%s: no part has a built state for it (the import builds one per part it reaches)" % name)
        return []
    for obj, entry, state in entries:
        specs, offs = [], {}
        outline = outlines.outline_modifiers(obj)
        body = obj.get(controllers.NONE_MATERIAL)
        if not isinstance(body, bpy.types.Material):
            body = obj.material_slots[0].material if obj.material_slots else None
        plain_outline = obj.get(buff_states.NONE_OUTLINE)
        if not isinstance(plain_outline, bpy.types.Material):
            plain_outline = None
            if outline:
                ids_ = outlines.by_name(outline[0].node_group)
                if "Outline Material" in ids_:
                    plain_outline = modifiers.get_input(outline[0], ids_["Outline Material"])
        state_outline = bpy.data.materials.get(entry.get("outline") or "") if entry.get("outline") else None
        group = swap_group()
        modifier = obj.modifiers.get(TRACK % name) or obj.modifiers.new(TRACK % name, "NODES")
        modifier.node_group = group
        ids = modifiers.input_identifiers(group)
        modifiers.set_input(modifier, ids["Body"], body)
        modifiers.set_input(modifier, ids["Body State"], state if state is not None else body)
        modifiers.set_input(modifier, ids["Outline"], plain_outline)
        modifiers.set_input(modifier, ids["Outline State"], state_outline or plain_outline)
        modifiers.set_input(modifier, ids["Hide"], bool(entry.get("hidden")))
        on_path = modifiers.input_path(modifier, ids["On"])
        specs.append((on_path, None, None, 0.0, "On", "on"))
        offs[(on_path, None)] = 0.0
        if obj.get(materials_module.EMPTY_PROPERTY):
            for hide in ("hide_render", "hide_viewport"):
                specs.append((hide, None, None, 1.0, hide, "show"))
                offs[(hide, None)] = 1.0
        if entry.get("live"):
            live = buff_states.live_modifier(obj, entry["live"], outline[0] if outline else None)
            if live is None:
                skipped.add("live modifier %s" % entry["live"].get("modifier"))
            else:
                items = {i.name: i for i in buff_states.input_items(live.node_group)}
                for key, value in (entry["live"].get("inputs") or {}).items():
                    if key in items:
                        modifiers.set_input(live, items[key].identifier,
                                            buff_states.typed(value, items[key].socket_type))
                for show in ("show_viewport", "show_render"):
                    show_path = 'modifiers["%s"].%s' % (live.name, show)
                    specs.append((show_path, None, None, 0.0, show, "on"))
                    offs[(show_path, None)] = 0.0
        for key, value in ((entry.get("outline_inputs") or {}).get("values") or {}).items():
            for modifier_ in outline:
                ids_ = outlines.by_name(modifier_.node_group)
                if key not in ids_:
                    continue
                current = modifiers.get_input(modifier_, ids_[key])
                if current is None or hasattr(current, "__len__") or hasattr(value, "__len__") \
                        or isinstance(current, bpy.types.ID):
                    skipped.add("outline input %s (not a single value)" % key)
                    continue
                input_path = modifiers.input_path(modifier_, ids_[key])
                specs.append((input_path, None, None, float(current), key, ("const", float(value))))
                offs[(input_path, None)] = float(current)
        if entry.get("offset"):
            skipped.add("the 1 mm camera offset")
        if entry.get("het_off"):
            skipped.add("the see-through mask")
        if state is not None and floats:
            for item in floats:
                if item.get("Name") and wire(state, item["Name"], False):
                    specs += [(path(prop(item["Name"])), None, item.get("Group") or {}, 0.0, item["Name"], None),
                              (path(prop_on(item["Name"])), None, None, 0.0, item["Name"], "on")]
            ensure_props(obj, [x for x in specs if x[0].startswith('["')])
        found.append((obj, specs, offs))
    if skipped:
        report.append("%s: not animated: %s" % (name, ", ".join(sorted(skipped))))
    return found


def dissolve_specs(armature, properties, report, name):
    """[(object, specs, off values)] of the fire-dissolve parts: their `GN_SharedValues` UseDissolve (1 over the
    phases) and Dissolve Progress (the `DissolveProgress` curves). The other dissolve values go to the controller's
    Loop values (`controller_states.apply_dissolve`)."""
    from ..states import controller_states
    from ..shading import fire_dissolve
    progress = (properties.get("DissolveParam") or {}).get("DissolveProgress") or {}
    found = []
    targets = controller_states.dissolve_parts(armature, properties)
    seen = set()
    for obj, _material in targets:
        if obj.name in seen:
            continue                                    # a part listed once per material: one target per object
        seen.add(obj.name)
        obj_specs, obj_offs = [], {}
        for modifier in obj.modifiers:
            if modifier.type != "NODES" or modifier.node_group is None \
                    or modifier.node_group.name.split(".")[0] != fire_dissolve.SHARED_VALUES:
                continue
            ids = modifiers.input_identifiers(modifier.node_group)
            if DISSOLVE_USE not in ids or DISSOLVE_PROGRESS not in ids:
                continue
            use_path = modifiers.input_path(modifier, ids[DISSOLVE_USE])
            progress_path = modifiers.input_path(modifier, ids[DISSOLVE_PROGRESS])
            offs = {(use_path, None): float(bool(modifiers.get_input(modifier, ids[DISSOLVE_USE]))),
                    (progress_path, None): float(modifiers.get_input(modifier, ids[DISSOLVE_PROGRESS]) or 0.0)}
            obj_specs += [(use_path, None, None, offs[(use_path, None)], DISSOLVE_USE, "on"),
                          (progress_path, None, progress, offs[(progress_path, None)], DISSOLVE_PROGRESS, None)]
            obj_offs.update(offs)
        if obj_specs:
            found.append((obj, obj_specs, obj_offs))
    if not found:
        report.append("%s: its dissolve reaches no part with the fire dissolve" % name)
        return []
    lines = []
    controller_states.apply_dissolve(armature, properties, True, lines, name)
    report.extend(lines)
    return found


def remove(armature, block_id, report, keep_wiring=False):
    """Block `block_id`'s tracks and actions off its objects; material inputs no block reads any more unwired."""
    found = registry(armature)
    block = found.pop(block_id, None)
    if block is None:
        return False
    for obj_name in block.get("objects") or []:
        obj = bpy.data.objects.get(obj_name)
        data = obj.animation_data if obj is not None else None
        if data is None:
            continue
        for track in [t for t in data.nla_tracks if t.name.startswith(TRACK % block_id + " ")]:
            actions = [s.action for s in track.strips if s.action is not None]
            data.nla_tracks.remove(track)
            for action in actions:
                if action.users == 0:
                    bpy.data.actions.remove(action)
    for obj_name, paths in (block.get("paths") or {}).items():
        obj = bpy.data.objects.get(obj_name)
        if obj is None:
            continue
        modifier = obj.modifiers.get(TRACK % block_id)
        if modifier is not None:
            modifiers.remove(obj, modifier)
        still = {x for b in found.values() for x in (b.get("paths") or {}).get(obj_name, [])}
        action = bpy.data.actions.get(BASE_ACTION % obj_name)
        if action is not None and action.slots:
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(action, action.slots[0])
            for curve in [c for c in (bag.fcurves if bag is not None else [])
                          if "%s|%s" % (c.data_path, c.array_index) in set(paths) - still]:
                bag.fcurves.remove(curve)       # the property keeps its own value again, no longer pinned
    if block.get("dissolve"):
        from . import clip_states
        from ..states import controller_states
        root, _model = controller_states.export_root(armature)
        properties = clip_states.properties_of(root, block["controller"]) if root else None
        if properties is not None and not any(b.get("dissolve") for b in found.values()):
            controller_states.apply_dissolve(armature, properties, False, report, block_id)
    from . import block_handle
    block_handle.remove_marker(block)
    if not keep_wiring:
        still = {(m, p) for b in found.values() for m, ps in (b.get("materials") or {}).items() for p in ps}
        for material_name, params in (block.get("materials") or {}).items():
            material = bpy.data.materials.get(material_name)
            for param in params:
                if material is not None and (material_name, param) not in still:
                    unwire(material, param)
    save(armature, found)
    report.append("%s: block removed" % block_id)
    return True
