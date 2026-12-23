"""An animation's visibility notifies and material controllers, keyed on its frames.

**Visibility** (`notifies.json` kind `visibility`):

* `TsAnimNotifyStateSubMeshControl_C` -- the blueprint component `MeshName` (a placed attachment) shown or hidden
  (`开始是否可见`) from the notify's start, back to its blueprint visibility at the notify's end; at the end its
  `结束特效` group is placed on the component's bone (one pass of the group's lifetime) and its `结束材质` controller is
  keyed from that frame (below). Without Import Blueprint Meshes the component is not in the scene: reported.

**Weapon notifies** (`TsAnimNotifyWeaponHide_C`, `TsAnimNotifyStateWeaponHang_C`) are keyed on the weapon attached to
the character (`rig/weapons.py`: shown and hidden pieces, socket changes); without one they are reported.

**Material controllers** (kind `materialController`, and a sub-mesh control's end material): the controller's `Filter`
picks the character's parts (`controller_index.target_slots`); on their materials (body and outline copies, by
`ww_source`; also an outline shell's `Outline Material`, the ForDragon `_Outline` copies) every custom parameter
(`CustomParam`) whose name is an input of a node group in the material is keyed (a colour's fourth component into
`<name> A` too): each curve at the phase factor 0-1 (key times x the phase's `RangeTime`, or seconds with
`bUseAbsoluteSpaceCurve`), as the game's controller runtime reads it. The Start curve from the notify; then, when the notify is a state
with an end, the Loop curve repeated (the factor wraps) until the notify's end, the End curve over `RangeTime.End` from
there, then the material's own value back. A controller without a notify end plays the Loop once over `RangeTime.Loop`
and its End curves are not played (reported). A controller group plays each member from its delay (`DataMap` value).
`ReplaceMaterial` / `ReplaceBaseMaterials` controllers show their built Buff State over the same window, and
`bUseDissolve` keys the fire dissolve (`clip_swaps.py`). A prop clip the character clip started (`follow_clips.py`)
keys its controllers on the prop's parts (`target`). A parameter no material has an input for, a controller on a
blueprint component this model is not, and the kinds the addon does not build (`controller_index.UNBUILT_KINDS`) are
reported. Remove Clip Effects deletes the keys and puts the values and visibility back, the weapon's too.
"""

import json

import bpy

from ..core import kinds, naming
from ..effects import placer, effect_sources, effect_materials

SUB_MESH = "TsAnimNotifyStateSubMeshControl_C"
MESH_NAME = "MeshName"
START_VISIBLE = "开始是否可见"
END_MATERIAL = "结束材质"
END_EFFECT = "结束特效"
VISIBILITY_PROPERTY = "ww_clip_visibility"     # on a keyed part mesh: the clip
KEYS_PROPERTY = "ww_clip_keys"                 # on a keyed material: {clip: {data path: value before}}
FRAMES_PROPERTY = "ww_clip_key_frames"         # on a keyed material: {clip: {data path: [frames it keyed]}}
CUSTOM_LISTS = ("CustomFloatParameters", "CustomColorParameters")
PHASES = ("StartCurve", "LoopCurve", "EndCurve")


# ---------------------------------------------------------------------- visibility

def key_hidden(obj, keys):
    """`hide_render` and `hide_viewport` keyed at each (frame, hidden), with constant interpolation."""
    for frame, hidden in keys:
        obj.hide_render = obj.hide_viewport = hidden
        obj.keyframe_insert("hide_render", frame=frame)
        obj.keyframe_insert("hide_viewport", frame=frame)
    data = obj.animation_data
    if data is None or data.action is None:
        return
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    for curve in (bag.fcurves if bag is not None else []):
        if curve.data_path in ("hide_render", "hide_viewport"):
            for point in curve.keyframe_points:
                point.interpolation = "CONSTANT"


def visibility(ctx, armature, notify, start, rate, anim, root):
    """(report lines, [effect notifies to place], [(controller package, frame)]) for one visibility notify."""
    from . import bullets
    from ..states import state_list
    properties = notify.get("properties") or {}
    if notify.get("class") == "TsAnimNotifyStateHideMesh_C":
        return ["keyed with the clip's motion (follow_clips.key_windows)"], [], []
    if notify.get("class") != SUB_MESH:
        return ["visibility notify %s not supported" % notify.get("class")], [], []
    component = properties.get(MESH_NAME)
    meshes = state_list.part_meshes(armature, component) if component else []
    if not meshes:
        return ["%s is not in the scene (Import Blueprint Meshes places it), not keyed" % component], [], []
    default = state_list.parts(armature).get(component, ("", True))[1]
    shown = bool(properties.get(START_VISIBLE, True))
    on = start + (notify.get("frame") or 0.0)
    off = start + notify["endFrame"] if notify.get("state") and notify.get("endFrame") is not None else None
    keys = ([(start, not default)] if on > start else []) + [(on, not shown)] + \
        ([(off, not default)] if off is not None else [])
    for mesh in meshes:
        key_hidden(mesh, keys)
        mesh[VISIBILITY_PROPERTY] = anim
    lines = ["%s %s from %.2f%s" % (component, "shown" if shown else "hidden", on,
                                    " to %.2f, then as its blueprint says (%s)" % (off, "shown" if default else "hidden")
                                    if off is not None else "")]
    effects, controllers = [], []
    end = notify.get("endFrame") if notify.get("state") else notify.get("frame")
    group = effect_sources.norm(properties.get(END_EFFECT)) if properties.get(END_EFFECT) else None
    if group and not group.endswith("/None"):
        start_time, loop, end_time = bullets.group_times(root, group)
        lifetime = sum(v for v in (start_time, loop, end_time) if v)
        bone = next((m.get("ww_bone") for m in meshes if m.get("ww_bone")), None)
        effects.append(dict(notify, kind="effect", state=False, frame=end, endFrame=None,
                            index="%s.e" % notify.get("index"),
                            effect={"group": group, "socket": bone or None, "attachToSocket": True, "location": None,
                                    "rotation": None, "scale": None,
                                    "timing": {"loops": False, "lifetime": lifetime} if lifetime else None,
                                    "shortName": "End_%s" % effect_sources.leaf(group)}))
        lines.append("its end effect %s at %.2f on %s" % (effect_sources.leaf(group), start + (end or 0.0), bone or "the root"))
    material = effect_sources.norm(properties.get(END_MATERIAL)) if properties.get(END_MATERIAL) else None
    if material:
        controllers.append((material, end))
    return lines, effects, controllers


# ---------------------------------------------------------------------- the weapon

def is_weapon_notify(notify):
    from ..rig import weapons
    return notify.get("class") in weapons.CLASSES


def weapon(armature, items, start, rate, anim):
    """[(where, line)] for the clip's weapon notifies `items` ((notify, where)): keyed on the attached weapon, or
    reported when none is attached."""
    from ..rig import weapons
    lines = weapons.key_clip(armature, items, start, rate, anim) if items else []
    if lines is not None:
        return lines
    return [(where, "the equipped weapon is not placed, nothing to %s"
             % ("hide" if notify.get("class") == weapons.WEAPON_HIDE else "move")) for notify, where in items]


# ---------------------------------------------------------------------- material controllers

def properties_of(root, package):
    data = effect_sources.load_package(root, package) or []
    return next((e.get("Properties") for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                None)


def target_objects(armature, target):
    """The part objects a controller may reach: the character's own parts, or a prop clip's prop (`target`)."""
    if target:
        return [o for o in target.get("meshes") or [] if o is not None and o.type == "MESH"]
    return [o for o in armature.children_recursive if o.type == "MESH" and not o.get(placer.PLACED)]


def target_materials(armature, properties, target=None):
    """([materials the controller reaches], why none): the parts' slot materials and the outline shells' materials
    (`GN_Outlines` > `Outline Material`: the ForDragon `OL_Snake` copy) whose `ww_source` is a reached slot's MI.
    `target` (a prop clip, `follow_clips.nested`): the prop's slots (`model`), its placed meshes and, for a blueprint
    component, `(blueprint, component)` so a filter naming the component reaches it."""
    from ..core import modifiers
    from ..shading import outlines
    from ..states import controller_index, controllers, state_switch
    model = target.get("model") if target else state_switch.model_path_of(armature)
    slots = controllers.mesh_parts(model) if model else {}
    chosen, why = controller_index.target_slots(properties, slots, (target or {}).get("component"), model)
    leaves = {slots.get(p) for p in chosen if slots.get(p)}
    found = []
    for obj in target_objects(armature, target):
        worn = [slot.material for slot in obj.material_slots]
        for modifier in outlines.outline_modifiers(obj):
            ids = outlines.by_name(modifier.node_group)
            if "Outline Material" in ids:
                worn.append(modifiers.get_input(modifier, ids["Outline Material"]))
        for material in worn:
            # A model's own material names its MI in `ww_source`; a placer effect copy (a placed prop) in `ww_mi`.
            source = (material.get("ww_source") or material.get(effect_materials.MI_PROPERTY)) \
                if isinstance(material, bpy.types.Material) else None
            if source and any(naming.same_asset(source, leaf) for leaf in leaves) and material not in found:
                found.append(material)
    return found, why


def curve_points(holder, span, absolute):
    """[(seconds from the phase's start, value)] of one phase, or [] when it has neither curve nor constant."""
    if not isinstance(holder, dict):
        return []
    curve = holder.get("Curve") or {}
    keys = (curve.get("EditorCurveData") or {}).get("Keys") or []
    if holder.get("bUseCurve") and keys:
        return [(float(k["Time"]) * (1.0 if absolute else span), k["Value"]) for k in keys]
    if holder.get("bUseCurve") and "ColorCurves" in curve:
        # A colour parameter: one curve per channel (`ColorCurves`, `ColorCurves[1]` ...). Sampled at every channel's
        # key times, a channel without keys at the phase's constant. Reading only EditorCurveData would drop
        # a colour's curves back to its constant.
        channels = [(curve.get("ColorCurves" if c == 0 else "ColorCurves[%d]" % c) or {}).get("Keys") or []
                    for c in range(4)]
        if any(channels):
            constant = holder.get("Constant") if isinstance(holder.get("Constant"), dict) else {}
            times = sorted({float(k["Time"]) for ks in channels for k in ks})

            def at(ks, c, t):
                if not ks:
                    return float(constant.get("RGBA"[c], 0.0))
                if t <= ks[0]["Time"]:
                    return float(ks[0]["Value"])
                for a, b in zip(ks, ks[1:]):
                    if a["Time"] <= t <= b["Time"]:
                        f = (t - a["Time"]) / (b["Time"] - a["Time"]) if b["Time"] > a["Time"] else 0.0
                        return float(a["Value"]) + f * (float(b["Value"]) - float(a["Value"]))
                return float(ks[-1]["Value"])
            return [(t * (1.0 if absolute else span), {"RGBA"[c]: at(channels[c], c, t) for c in range(4)})
                    for t in times]
    if holder.get("Constant") is not None:
        return [(0.0, holder["Constant"])]
    return []


def as_value(value, socket):
    if isinstance(value, dict):
        value = [float(value.get(c, 0.0)) for c in "RGBA"]
    current = socket.default_value
    if hasattr(current, "__len__"):
        value = list(value) if isinstance(value, (list, tuple)) else [float(value)] * len(current)
        return (value + [1.0] * len(current))[:len(current)]
    return float(value[0]) if isinstance(value, (list, tuple)) else float(value)


def sockets_named(material, name):
    return [s for n in material.node_tree.nodes if n.type == "GROUP" for s in n.inputs
            if s.name == name and not s.is_linked and hasattr(s, "default_value")]


COMPONENT = " A"        # `<name> A`: the fourth component of the colour parameter `<name>`
MAX_LOOPS = 200         # Loop repeats keyed per notify, at most


def component_points(points):
    """A colour parameter's points as its fourth component (`<name> A`), or [] for a float parameter."""
    return [(t, float(v.get("A", 0.0))) for t, v in points if isinstance(v, dict)]


def phase_points(group, t0, rate, start_span, loop_span, end_span, absolute, end):
    """([(frame, value)] of one parameter over its phases, the frame its own value comes back) (module docstring).
    `end` None: the Start, one Loop pass, back at the Loop's end; otherwise the Start until `end`, the Loop repeated
    until `end`, the End phase from `end`."""
    start_points = curve_points(group.get("StartCurve"), start_span, absolute)
    loop_points = curve_points(group.get("LoopCurve"), loop_span, absolute) if loop_span > 0 else []
    if end is None:
        points = [(t0 + t * rate, v) for t, v in start_points]
        points += [(t0 + (start_span + t) * rate, v) for t, v in loop_points]
        back = t0 + (start_span + loop_span) * rate
        return [(min(at, back), v) for at, v in points], back
    points = [(t0 + t * rate, v) for t, v in start_points if t0 + t * rate <= end]
    loop_from = t0 + start_span * rate
    if loop_points and loop_from < end:
        cycle = loop_span * rate
        timed = len(loop_points) > 1 and cycle > 0
        count = min(MAX_LOOPS, int((end - loop_from) / cycle) + 1) if timed else 1
        for k in range(count):
            points += [(loop_from + k * cycle + t * rate, v) for t, v in loop_points
                       if loop_from + k * cycle + t * rate <= end]
        if not timed:
            points.append((end, loop_points[0][1]))             # a constant holds the whole phase
    elif points and points[-1][0] < end:
        points.append((end, points[-1][1]))                     # no Loop phase: the Start's last value holds
    end_points = curve_points(group.get("EndCurve"), end_span, absolute) if end_span > 0 else []
    points += [(end + t * rate, v) for t, v in end_points]
    return points, end + end_span * rate


def remember(material, anim, socket):
    found = json.loads(material.get(KEYS_PROPERTY, "{}"))
    path = socket.path_from_id("default_value")
    value = socket.default_value
    found.setdefault(anim, {}).setdefault(path, list(value) if hasattr(value, "__len__") else value)
    material[KEYS_PROPERTY] = json.dumps(found)


def remember_frames(material, anim, socket, frames):
    """The frames the clip `anim` keyed on `socket`, so removing it leaves another clip's keys on the same input."""
    found = json.loads(material.get(FRAMES_PROPERTY, "{}"))
    path = socket.path_from_id("default_value")
    found.setdefault(anim, {}).setdefault(path, []).extend(float(f) for f in frames)
    material[FRAMES_PROPERTY] = json.dumps(found)


GROUP_TYPE = "PD_CharacterControllerDataGroup_C"


def group_members(root, package):
    """[(member controller package, delay s)] of a controller group (`DataMap`: Key = member, Value = its delay), or
    None when `package` is not a group."""
    exports = effect_sources.load_package(root, package) or []
    group = next((e for e in exports if isinstance(e, dict) and e.get("Type") == GROUP_TYPE), None)
    if group is None:
        return None
    return [(effect_sources.norm(str(item.get("Key") or "")), float(item.get("Value") or 0.0))
            for item in (group.get("Properties") or {}).get("DataMap") or [] if item.get("Key")]


def controller(ctx, armature, package, frame, start, rate, anim, root, end_frame=None, target=None, depth=0):
    """One controller keyed from `frame` (the clip's) to the notify's `end_frame` (None: no end known). Returns report
    lines. A controller group plays each member from its delay (`DataMap` value). `target`: a prop clip's prop
    (`follow_clips.nested`), whose parts the controller reaches instead of the character's."""
    from ..states import controller_index, state_switch
    from . import clip_swaps
    name = effect_sources.leaf(package)
    members = group_members(root, package) if depth == 0 else None
    if members is not None:
        lines = ["%s: group of %d controller(s)" % (name, len(members))]
        for member, delay in members:
            later = frame + delay * rate
            end = end_frame if end_frame is None or float(end_frame) > later else later
            lines += ["  " + line for line in controller(ctx, armature, member, later, start, rate, anim, root,
                                                         end_frame=end, target=target, depth=1)]
        return lines
    properties = properties_of(root, package)
    if properties is None:
        return ["%s is not in the export" % name]
    model = target.get("model") if target else state_switch.model_path_of(armature)
    lines = ["%s: %s not built (no addon feature yet)" % (name, label)
             for _flag, label in controller_index.unbuilt_kinds(properties, model)]
    if properties.get("bUseRim") and kinds.kind_of(model) in (kinds.MONSTER, kinds.ROLE):
        lines.append("%s: its E rim is a Loop Buff State, not keyed over time" % name)
    span = properties.get("RangeTime") or {}
    start_span, loop_span = float(span.get("Start") or 0.0), float(span.get("Loop") or 0.0)
    end_span = float(span.get("End") or 0.0)
    absolute = bool(properties.get("bUseAbsoluteSpaceCurve"))
    t0 = start + frame
    end = start + float(end_frame) if end_frame is not None and float(end_frame) > frame else None
    off = end + end_span * rate if end is not None else t0 + (start_span + loop_span) * rate

    def keys_of(group):
        return phase_points(group, t0, rate, start_span, loop_span, end_span, absolute, end)[0]

    mode = properties.get("MaterialApplyType")
    if mode in (clip_swaps.REPLACE, clip_swaps.REPLACE_BASE):
        lines += clip_swaps.replacement(ctx, armature, target_objects(armature, target), package, properties,
                                        start, t0, off, anim, keys_of)
    if properties.get("bUseDissolve"):
        if target:
            lines.append("%s: its dissolve on a prop is not keyed (the fire dissolve is a character feature)" % name)
        else:
            lines += clip_swaps.dissolve(ctx, armature, properties, package, start, t0, off, anim, keys_of)
    materials, why = target_materials(armature, properties, target)
    custom = [item for key in CUSTOM_LISTS for item in (properties.get("CustomParam") or {}).get(key) or []]
    if not custom:
        return lines + ([] if lines else ["%s: nothing the addon keys" % name])
    if not materials:
        return lines + ["%s: %s, not keyed" % (name, why or "no part of the character")]
    keyed, missing, ends = [], [], 0
    back = t0
    for item in custom:
        group = item.get("Group") or {}
        name_of = item.get("Name")
        sockets = [(m, s, False) for m in materials for s in sockets_named(m, name_of)]
        sockets += [(m, s, True) for m in materials for s in sockets_named(m, (name_of or "") + COMPONENT)]
        if not sockets:
            missing.append(name_of)
            continue
        points, back = phase_points(group, t0, rate, start_span, loop_span, end_span, absolute, end)
        if end is None and curve_points(group.get("EndCurve"), 1.0, absolute) and properties.get("bHasEndCurve", True):
            ends += 1
        if not points:
            continue
        for material, socket, component in sockets:
            wanted = component_points(points) if component else points
            if not wanted:
                continue
            remember(material, anim, socket)
            before = socket.default_value
            before = list(before) if hasattr(before, "__len__") else before
            for at, value in wanted:
                socket.default_value = as_value(value, socket)
                socket.keyframe_insert("default_value", frame=at)
            socket.default_value = before
            socket.keyframe_insert("default_value", frame=back)          # the material's own value again
            remember_frames(material, anim, socket, [at for at, _value in wanted] + [back])
        keyed.append(name_of)
    if keyed:
        lines.append("%s: %s keyed on %d material(s) from %.2f for %.2f s" % (
            name, ", ".join(keyed), len(materials), t0, (back - t0) / rate if rate else 0.0))
    if missing:
        lines.append("%s: no input for %s on %s, not keyed" % (name, ", ".join(missing),
                                                                  ", ".join(m.name for m in materials)))
    if ends:
        lines.append("%s: %d End curve(s) not played (the data has no End duration)" % (name, ends))
    return lines


# ---------------------------------------------------------------------- removal

def remove(armature, anim):
    """The clip's keys off: part visibility back to the blueprint's, keyed inputs back to their values before."""
    from . import notifies
    from ..rig import weapons
    from ..states import state_list
    weapons.remove_clip(armature, anim)
    from . import clip_swaps
    clip_swaps.remove(armature, anim)                    # replacement modifiers, keyed dissolve
    for obj in [o for o in armature.children_recursive if o.get(VISIBILITY_PROPERTY) == anim]:
        notifies.clear_visibility_keys(obj)
        del obj[VISIBILITY_PROPERTY]
    state_list.show_parts(armature, state_list.switched_parts(armature))
    # Only this character's materials: another character with the same clip keeps its keys.
    family = set(armature.children_recursive)
    mine = {s.material for o in family for s in getattr(o, "material_slots", ()) if s.material is not None}
    from ..importer import finish
    others = {s.material for a in bpy.data.objects if a.type == "ARMATURE" and a != armature and a not in family
              and finish.MODEL_PROPERTY in a
              for o in a.children_recursive for s in getattr(o, "material_slots", ()) if s.material is not None}
    for material in [m for m in bpy.data.materials if KEYS_PROPERTY in m and (m in mine or m not in others)]:
        found = json.loads(material[KEYS_PROPERTY])
        paths = found.pop(anim, None)
        if paths is None:
            continue
        frames = json.loads(material.get(FRAMES_PROPERTY, "{}"))
        own_frames = frames.pop(anim, {})
        shared = {path for other in found.values() for path in other}      # keyed by another clip as well
        data = material.node_tree.animation_data
        if data is not None and data.action is not None:
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
            for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path in paths]:
                if curve.data_path not in shared:
                    bag.fcurves.remove(curve)
                    continue
                # The other clip's keys stay: only this clip's frames come off.
                drop = own_frames.get(curve.data_path) or []
                points = curve.keyframe_points
                for index in range(len(points) - 1, -1, -1):
                    if any(abs(points[index].co[0] - frame) < 1e-3 for frame in drop):
                        points.remove(points[index])
                if not len(points):
                    bag.fcurves.remove(curve)
        for path, value in paths.items():
            if path in shared:
                continue                                                # still driven by the other clip's keys
            socket = material.node_tree.path_resolve(path.rsplit(".", 1)[0])
            socket.default_value = value
        if found:
            material[KEYS_PROPERTY] = json.dumps(found)
        else:
            del material[KEYS_PROPERTY]
        if frames:
            material[FRAMES_PROPERTY] = json.dumps(frames)
        elif FRAMES_PROPERTY in material:
            del material[FRAMES_PROPERTY]
