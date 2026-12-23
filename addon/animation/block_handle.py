"""An effect block's handle, visibility and timing, shared by Add Effect Block and a clip's effects placed as blocks.

A block is one placed notify system: the objects of one notify collection (`Effects/<BP>_Anim/<clip>/<frame>_<group>`
for a clip, `Effects/<BP>_Blocks/<system>` for one added on its own).

* **The handle** is an empty `<block> Handle` in the block's collection, on the bone the effect sits on. It carries the
  block's identity (`ww_block`: kind, group, system), and one NLA track `<block>` with one strip of the same name whose
  action keys `Block Time` (seconds since the block started, linear) over the block's span. With the handle selected,
  the NLA editor and the Graph Editor show that one track and that one curve (their Only Show Selected filter).
  Dragging or scaling the handle's strip retimes the whole block (`sync`).
* **Visibility stays keyed**, constant keys in each object's own action, so they move and scale with its strip. An
  object never shown (a zero-length window) is hidden without keys, out of every depsgraph. The block's Visible control
  is a last `Block Visible` modifier (`WW_BlockVisible`: the geometry, or nothing while Visible is off), added the first
  time it is turned off. It reads no time, so it is evaluated once, not on every frame: a window read from the scene
  time in geometry nodes re-evaluated every object's whole stack on every frame (Lupa's Burst01 stepped 55% slower)
  and saved no memory over the keys.
* **Timing is NLA strips**: each object's action, and a material's action when only the block's objects use it, is
  pushed into a strip on a track named after the block, held both ways, at its own frames (nothing moves).
* **A timeline marker** per block start, named after the block.
* **Local time for the materials.** A material that reads Scene Time at its top level (`WW_ES_Master` and the other
  effect templates feed their master group's Time from a Scene Time node) reads it through a switch: where the object
  has `ww_block_time_on`, its own `ww_block_time` (seconds), else Scene Time as before. Each block object keys
  `ww_block_time` linearly over the scene's frame range in its own action, so the clock moves and scales with the
  object's strip: panners, flipbooks and other time reads follow a retime exactly, speed included.
* **Local time for the geometry nodes.** A geometry-node group that reads Scene Time has the input pair `Use Local
  Time` / `Local Time` (from the compendium's install). Each block object turns it on and keys `Local Time` the same
  way, in its own action, so particle ages, ribbons, decals and mesh offsets follow a retime, speed included.
* **A retime** moves every strip of the block and, with them, the frames baked into its static values: merged
  particles' per-point windows (`ww_ParticleShow`) and the `Spawn Time` of modifiers that age with the scene
  (`UseSceneTimeAge`) but have no local time. Those run at the scene's speed: a block played faster or slower moves
  their start only (`scene_time_systems` names them).
"""

import json

import bpy
from bpy.app.handlers import persistent

from ..core import modifiers
from ..core import naming
from ..core import reroute

GROUP = "WW_BlockVisible"
GROUP_MARK = "ww_block_visible"
MODIFIER = "Block Visible"
VISIBLE = "Visible"
NEVER = 1.0e9                               # a window open on one side
HIDE_PATHS = ("hide_viewport", "hide_render")
HANDLE_SUFFIX = " Handle"
HANDLE = "ww_block_handle"                  # on the handle: its block id
OWNER = "ww_block_owner"                    # on the handle: the character's armature
SYNC = "ww_block_sync"                      # on the handle: [strip start, strip scale] as last applied
IDENTITY = "ww_block"
CLOCK = "Block Time"
PARTICLE_SHOW = "ww_ParticleShow"
LOCAL_TIME, LOCAL_ON = "ww_block_time", "ww_block_time_on"
TIME_TAG = "ww_block_time_node"             # on a material node this module added: what it is
SCENE_AGE, SPAWN_TIME = "UseSceneTimeAge", "Spawn Time"
GN_USE, GN_TIME = "Use Local Time", "Local Time"    # a geometry-node group's local-time pair
# Scene Time reads that test the scene frame against the merged particles' windows: a retime moves those windows.
WINDOW_READS = ("GN_ApplyParticleMatrix", "Show window time")


# ---------------------------------------------------------------------- visibility

def visibility_group():
    """`WW_BlockVisible`, made in the file when missing: the geometry while Visible is on, nothing otherwise. It reads
    no time, so a modifier on it is evaluated once."""
    group = bpy.data.node_groups.get(GROUP)
    if group is not None and group.get(GROUP_MARK):
        return group
    group = bpy.data.node_groups.new(GROUP, "GeometryNodeTree")
    group[GROUP_MARK] = 1
    group.description = "Shows the geometry while Visible is on"
    face = group.interface
    face.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    visible = face.new_socket(VISIBLE, in_out="INPUT", socket_type="NodeSocketBool")
    visible.default_value = True
    visible.description = "Blender-side control."
    face.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = group.nodes, group.links
    given = nodes.new("NodeGroupInput")
    given.location = (-400, 0)
    out = nodes.new("NodeGroupOutput")
    out.location = (200, 0)
    switch = nodes.new("GeometryNodeSwitch")
    switch.input_type = "GEOMETRY"
    links.new(given.outputs[VISIBLE], switch.inputs["Switch"])
    links.new(given.outputs["Geometry"], switch.inputs["True"])
    links.new(switch.outputs[0], out.inputs["Geometry"])
    return group


def channelbag(holder):
    from bpy_extras import anim_utils
    data = getattr(holder, "animation_data", None)
    if data is None or data.action is None:
        return None
    return anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)


def hide_window(obj):
    """(shown from, shown until) of an object's constant hide keys, `NEVER` for an open side; None when it has no hide
    keys, when hide_viewport and hide_render differ, or when it is shown over more than one window."""
    bag = channelbag(obj)
    if bag is None:
        return None
    curves = {c.data_path: c for c in bag.fcurves if c.data_path in HIDE_PATHS}
    if set(curves) != set(HIDE_PATHS):
        return None
    keys = []
    for path in HIDE_PATHS:
        points = curves[path].keyframe_points
        coords = [0.0] * (2 * len(points))
        points.foreach_get("co", coords)
        keys.append([(coords[i], coords[i + 1] > 0.5) for i in range(0, len(coords), 2)])
    if keys[0] != keys[1] or not keys[0]:
        return None
    hidden = keys[0][0][1]
    windows, start = [], (None if hidden else -NEVER)   # shown before its first key: constant extrapolation
    for frame, value in keys[0]:
        if value == hidden:
            continue
        hidden = value
        if not hidden:
            start = frame
        else:
            windows.append((start, frame))
            start = None
    if start is not None:
        windows.append((start, NEVER))
    if not windows:
        return (NEVER, NEVER)                   # hidden throughout
    if len(windows) != 1:
        return None
    return windows[0]


def set_visible(obj, visible):
    """The block's Visible control on one object: a last `Block Visible` modifier, added when first turned off."""
    if obj.type not in ("MESH", "CURVE", "CURVES", "POINTCLOUD", "VOLUME"):
        return False
    modifier = obj.modifiers.get(MODIFIER)
    if modifier is None:
        if visible:
            return True
        modifier = obj.modifiers.new(MODIFIER, "NODES")
        modifier.node_group = visibility_group()
    names = modifiers.input_identifiers(modifier.node_group)
    return modifiers.set_input(modifier, names[VISIBLE], bool(visible))


def hide_statically(obj):
    """Hidden throughout: no keys, the flags on, so the object leaves every depsgraph."""
    bag = channelbag(obj)
    for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path in HIDE_PATHS]:
        bag.fcurves.remove(curve)
    obj.hide_viewport = obj.hide_render = True


# ---------------------------------------------------------------------- strips

def push_down(holder, name):
    """The holder's action into an NLA strip on track `name`, held both ways, at its own frames (nothing moves)."""
    data = holder.animation_data
    action = data.action if data is not None else None
    if action is None:
        return None
    slot = data.action_slot
    first = float(action.frame_range[0])
    track = data.nla_tracks.new()
    track.name = name
    strip = track.strips.new(name, int(first), action)
    if slot is not None:
        strip.action_slot = slot
    strip.frame_start_ui = first
    strip.extrapolation = "HOLD"
    data.action = None
    return strip


LEGACY_TRACK = "Block %s"                    # blocks made before handles: one track `Block <id>` per object


def tracks_of(holder, name):
    data = getattr(holder, "animation_data", None)
    return [t for t in (data.nla_tracks if data else []) if t.name in (name, LEGACY_TRACK % name)]


# ---------------------------------------------------------------------- the block

def fps(scene):
    return scene.render.fps / (scene.render.fps_base or 1.0)


def make_handle(block_id, collection, armature, socket, start, end, identity):
    """The block's handle: an empty on the socket's bone, its `Block Time` clock in one strip."""
    from bpy_extras import anim_utils
    handle = bpy.data.objects.new(block_id + HANDLE_SUFFIX, None)
    handle.empty_display_type = "SPHERE"
    handle.empty_display_size = 0.05
    handle.hide_render = True
    collection.objects.link(handle)
    bone = armature.data.bones.get(socket or "") if armature is not None else None
    if armature is not None:
        handle.parent = armature
        if bone is not None:
            handle.parent_type, handle.parent_bone = "BONE", bone.name
            handle.location = (0.0, -bone.length, 0.0)      # at the bone's head, where the effect sits
    handle[HANDLE] = block_id
    handle[OWNER] = armature.name if armature is not None else ""
    handle[IDENTITY] = json.dumps(identity)
    handle[CLOCK] = 0.0
    handle.id_properties_ui(CLOCK).update(description="Seconds since the block started", subtype="TIME_ABSOLUTE")
    end = max(float(end), float(start) + 1.0)
    action = bpy.data.actions.new(block_id)
    slot = action.slots.new(id_type="OBJECT", name=handle.name)
    data = handle.animation_data_create()
    data.action, data.action_slot = action, slot
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    curve = bag.fcurves.new('["%s"]' % CLOCK)
    curve.keyframe_points.add(2)
    rate = fps(bpy.context.scene)
    coords = [float(start), 0.0, end, (end - float(start)) / rate]
    curve.keyframe_points.foreach_set("co", coords)
    for point in curve.keyframe_points:
        point.interpolation = "LINEAR"
    curve.update()
    strip = push_down(handle, block_id)
    handle[SYNC] = [float(strip.frame_start), float(strip.scale)]
    return handle


def transforming(entry):
    """True while a drag or scale in the NLA editor holds any strip of the block: Blender wraps the strips it moves
    in temporary meta strips until the drag ends, and moving the others meanwhile fights it."""
    for holder in holders_of(entry):
        data = getattr(holder, "animation_data", None)
        for track in (data.nla_tracks if data else []):
            if any(strip.type == "META" for strip in track.strips):
                return True
    return False


def select_handle_strip(entry):
    """The handle's strip alone selected in the NLA editor (the block's other strips deselected), so a drag or scale
    moves it once and `sync` moves the rest."""
    handle = bpy.data.objects.get(entry.get("handle") or "")
    mine = handle_strip(handle) if handle is not None else None
    for holder in holders_of(entry):
        data = getattr(holder, "animation_data", None)
        for track in (data.nla_tracks if data else []):
            track.select = holder is handle
            for strip in track.strips:
                strip.select = strip == mine
    return mine is not None


def handle_strip(handle):
    track = next(iter(tracks_of(handle, handle.get(HANDLE, ""))), None)
    return track.strips[0] if track is not None and len(track.strips) else None


# ---------------------------------------------------------------------- local time

def is_scene_time(node):
    return node.bl_idname.endswith("SceneTime") and not node.get(TIME_TAG)


def wire_local_time(tree):
    """Route each top-level Scene Time output of `tree` through the object's local time (`ww_block_time` where
    `ww_block_time_on` is 1). Idempotent. Returns True when the tree reads Scene Time at its top level."""
    clocks = [n for n in tree.nodes if is_scene_time(n)]
    done = any(n.get(TIME_TAG) == "mix" for n in tree.nodes)
    if not clocks:
        return done
    rate = fps(bpy.context.scene)
    for clock in clocks:
        for output in clock.outputs:
            links = [link for link in reroute.links_from(output) if not link.to_node.get(TIME_TAG)]
            if not links:
                continue
            switch = tree.nodes.new("ShaderNodeAttribute")
            switch.attribute_type, switch.attribute_name = "OBJECT", LOCAL_ON
            local = tree.nodes.new("ShaderNodeAttribute")
            local.attribute_type, local.attribute_name = "OBJECT", LOCAL_TIME
            mix = tree.nodes.new("ShaderNodeMix")
            mix.data_type = "FLOAT"
            value = local.outputs["Fac"]
            made = [switch, local, mix]
            if output.name != "Seconds":                # Frame: the seconds times the scene's rate
                scale = tree.nodes.new("ShaderNodeMath")
                scale.operation = "MULTIPLY"
                scale.inputs[1].default_value = rate
                tree.links.new(value, scale.inputs[0])
                value = scale.outputs[0]
                made.append(scale)
            tree.links.new(switch.outputs["Fac"], mix.inputs[0])
            tree.links.new(output, mix.inputs[2])
            tree.links.new(value, mix.inputs[3])
            for link in links:
                tree.links.new(mix.outputs[0], link.to_socket)
            for i, node in enumerate(made):
                node[TIME_TAG] = "mix" if node is mix else "input"
                node.label = "Block local time"
                node.location = (clock.location.x + 200 + 160 * (i % 2), clock.location.y - 140 * (i // 2 + 1))
            done = True
    return done


def key_local_time(obj, first, last):
    """`ww_block_time` on `obj`: scene seconds keyed linearly from `first` to `last` (extrapolated linearly), in the
    object's own action; `ww_block_time_on` 1."""
    obj[LOCAL_TIME] = float(first) / fps(bpy.context.scene)
    obj[LOCAL_ON] = 1.0
    key_seconds(obj, '["%s"]' % LOCAL_TIME, first, last)


def key_seconds(obj, path, first, last):
    """`path` on `obj` keyed with the scene seconds, linearly from `first` to `last` (extrapolated linearly), in the
    object's own action."""
    from bpy_extras import anim_utils
    rate = fps(bpy.context.scene)
    data = obj.animation_data or obj.animation_data_create()
    if data.action is None:
        data.action = bpy.data.actions.new(obj.name)
    if data.action_slot is None:
        data.action_slot = data.action.slots.new(id_type="OBJECT", name=obj.name)
    bag = anim_utils.action_ensure_channelbag_for_slot(data.action, data.action_slot)
    curve = bag.fcurves.find(path) or bag.fcurves.new(path)
    curve.keyframe_points.clear()
    curve.keyframe_points.add(2)
    curve.keyframe_points.foreach_set("co", [float(first), float(first) / rate, float(last), float(last) / rate])
    for point in curve.keyframe_points:
        point.interpolation = "LINEAR"
    curve.extrapolation = "LINEAR"
    curve.update()


def local_time_inputs(modifier):
    """(Use Local Time, Local Time) identifiers of a geometry-node modifier whose group has the pair, else None."""
    if modifier.type != "NODES" or modifier.node_group is None:
        return None
    names = modifiers.input_identifiers(modifier.node_group)
    if GN_USE in names and GN_TIME in names:
        return names[GN_USE], names[GN_TIME]
    return None


def follows_local_time(modifier):
    pair = local_time_inputs(modifier)
    return pair is not None and bool(modifiers.get_input(modifier, pair[0]))


def key_local_time_gn(obj, first, last):
    """Every geometry-node modifier of `obj` with the local-time pair: Use Local Time on, Local Time keyed with the
    scene seconds from `first` to `last` in the object's own action (so the block's strip moves and scales it). A group
    that ages with the scene only while `UseSceneTimeAge` is on is left alone while it is off (it reads no time then).
    Returns the number of modifiers keyed."""
    keyed = 0
    for modifier in obj.modifiers:
        pair = local_time_inputs(modifier)
        if pair is None:
            continue
        names = modifiers.input_identifiers(modifier.node_group)
        if SCENE_AGE in names and not modifiers.get_input(modifier, names[SCENE_AGE]):
            continue
        modifiers.set_input(modifier, pair[0], True)
        modifiers.set_input(modifier, pair[1], float(first) / fps(bpy.context.scene))
        key_seconds(obj, modifiers.input_path(modifier, pair[1]), first, last)
        keyed += 1
    return keyed


def reads_scene_time(group, known=None):
    """True when the geometry-node `group` reads Scene Time (nested groups included), other than the particle
    windows, which a retime moves (`WINDOW_READS`)."""
    known = {} if known is None else known
    if group is None or naming.strip_suffix(group.name) in WINDOW_READS:
        return False
    if group.name in known:
        return known[group.name]
    known[group.name] = False                   # a loop reads nothing more
    found = False
    for node in group.nodes:
        if node.bl_idname == "GeometryNodeInputSceneTime" and node.name not in WINDOW_READS:
            found = True
            break
        if node.bl_idname == "GeometryNodeGroup" and reads_scene_time(node.node_tree, known):
            found = True
            break
    known[group.name] = found
    return found


def unwire_local_time(tree):
    """The local-time switch out of `tree`: Scene Time feeds what it fed before."""
    for mix in [n for n in tree.nodes if n.get(TIME_TAG) == "mix"]:
        source = reroute.source(mix.inputs[2])
        targets = reroute.targets(mix.outputs[0])
        if source is not None:
            for socket in targets:
                tree.links.new(source, socket)
    for node in [n for n in tree.nodes if n.get(TIME_TAG)]:
        tree.nodes.remove(node)
    reroute.prune(tree)


def make_block(armature, block_id, collection, objects, socket, identity, start=None):
    """`objects` (placed, keyed) as the block `block_id`: hide windows to geometry nodes, actions to strips, a handle
    and a marker. Returns the registry entry (without its id) and the counts for the report."""
    windows, never = [], 0
    for obj in objects:
        window = hide_window(obj)
        if window is None:
            continue
        if window == (NEVER, NEVER):
            hide_statically(obj)
            never += 1
            continue
        windows.append(window)
    finite = [w[0] for w in windows if w[0] > -NEVER]
    begin = float(start) if start is not None else (min(finite) if finite else float(bpy.context.scene.frame_start))
    ends = [w[1] for w in windows if w[1] < NEVER]
    scene = bpy.context.scene
    timed = timed_gn = 0
    clocked = {}                                # material tree: reads Scene Time at its top level
    for obj in objects:
        trees = {s.material.node_tree for s in getattr(obj, "material_slots", [])
                 if s.material is not None and s.material.node_tree is not None}
        reads = False
        for tree in trees:
            if tree not in clocked:
                clocked[tree] = wire_local_time(tree)
            reads = reads or clocked[tree]
        if reads:
            key_local_time(obj, scene.frame_start, scene.frame_end)
            timed += 1
        if key_local_time_gn(obj, scene.frame_start, scene.frame_end):
            timed_gn += 1
    strips = 0
    for obj in objects:
        strips += push_down(obj, block_id) is not None
    mine = set(objects)
    shared_trees = 0
    trees = {s.material.node_tree for o in objects for s in getattr(o, "material_slots", [])
             if s.material is not None and s.material.node_tree is not None}
    for tree in trees:
        if tree.animation_data is None or tree.animation_data.action is None:
            continue
        users = {o for o in bpy.data.objects for s in getattr(o, "material_slots", [])
                 if s.material is not None and s.material.node_tree is tree}
        if users <= mine:
            strips += push_down(tree, block_id) is not None
        else:
            shared_trees += 1                   # other effects use it too: its keys keep the clip's timing
    for obj in objects:
        data = obj.animation_data
        for track in (data.nla_tracks if data else []):
            for strip in track.strips:
                ends.append(float(strip.frame_end))
    end = max(ends) if ends else begin + fps(bpy.context.scene)
    handle = make_handle(block_id, collection, armature, socket, begin, end, identity)
    marker = scene.timeline_markers.new(block_id, frame=int(round(begin)))
    entry = {"start": begin, "socket": socket, "collection": collection.name, "handle": handle.name,
             "marker": marker.name, "objects": [o.name for o in objects]}
    return entry, {"windows": len(windows), "strips": strips, "shared trees": shared_trees, "never shown": never,
                   "local time": timed, "local time gn": timed_gn}


def objects_of(entry):
    found = []
    for name in entry.get("objects") or []:
        obj = bpy.data.objects.get(name)
        if obj is not None:
            found.append(obj)
    return found


def holders_of(entry):
    """Every object and material node tree that may hold the block's strips, the handle first."""
    handle = bpy.data.objects.get(entry.get("handle") or "")
    objects = objects_of(entry)
    trees = {s.material.node_tree for o in objects for s in getattr(o, "material_slots", [])
             if s.material is not None and s.material.node_tree is not None}
    return ([handle] if handle is not None else []) + objects + list(trees)


def scene_time_systems(entry, objects=None):
    """The block's objects with a geometry-node modifier that reads Scene Time and not the block's local time (its
    group has no local-time pair, or the pair is off): their start moves with a retime, their speed does not. A group
    with `UseSceneTimeAge` off reads no time. `objects`: the block's objects when the caller has them."""
    found, known = [], {}
    for obj in objects if objects is not None else objects_of(entry):
        for modifier in obj.modifiers:
            if modifier.type != "NODES" or modifier.node_group is None or follows_local_time(modifier):
                continue
            names = modifiers.input_identifiers(modifier.node_group)
            if SCENE_AGE in names and not modifiers.get_input(modifier, names[SCENE_AGE]):
                continue
            if reads_scene_time(modifier.node_group, known):
                found.append(obj)
                break
    return found


def retime(block_id, entry, old_start, new_start, factor, skip=None):
    """Move the block from `old_start` to `new_start` and stretch it by `factor` (2: half the speed) around its start:
    every strip but `skip`, the visibility windows, the merged particles' windows, the scene-time ages' start,
    the marker. Returns the number of strips moved."""
    def frame(value):
        if abs(value) >= NEVER:
            return value
        return new_start + (value - old_start) * factor

    moved = 0
    for holder in holders_of(entry):
        for track in tracks_of(holder, block_id):
            for strip in track.strips:
                if skip is not None and strip == skip:
                    continue
                begin = frame(strip.frame_start)
                if factor != 1.0:
                    strip.scale = strip.scale * factor
                strip.frame_start_ui = begin
                moved += 1
    rate = fps(bpy.context.scene)
    for obj in objects_of(entry):
        mesh = obj.data if obj.type == "MESH" else None
        shows = mesh.attributes.get(PARTICLE_SHOW) if mesh is not None else None
        if shows is not None and len(shows.data):
            import numpy as np
            values = np.zeros(len(shows.data) * 3, dtype=np.float32)
            shows.data.foreach_get("vector", values)
            values = values.reshape(-1, 3)
            for column in (0, 1):
                inside = np.abs(values[:, column]) < 3.0e38
                values[inside, column] = new_start + (values[inside, column] - old_start) * factor
            shows.data.foreach_set("vector", values.ravel())
            mesh.update()
        for modifier in obj.modifiers:
            if modifier.type != "NODES" or modifier.node_group is None or follows_local_time(modifier):
                continue                        # on the block's local time: its strip carries the retime
            names = modifiers.input_identifiers(modifier.node_group)
            if SCENE_AGE in names and SPAWN_TIME in names and modifiers.get_input(modifier, names[SCENE_AGE]):
                spawn = modifiers.get_input(modifier, names[SPAWN_TIME])
                modifiers.set_input(modifier, names[SPAWN_TIME], frame(spawn * rate) / rate)
    marker = bpy.context.scene.timeline_markers.get(entry.get("marker") or "")
    if marker is not None:
        marker.frame = int(round(new_start))
    entry["start"] = new_start
    handle = bpy.data.objects.get(entry.get("handle") or "")
    strip = handle_strip(handle) if handle is not None else None
    if handle is not None and strip is not None:
        handle[SYNC] = [float(strip.frame_start), float(strip.scale)]
    return moved


def remove_marker(entry):
    scene = bpy.context.scene
    marker = scene.timeline_markers.get(entry.get("marker") or "")
    if marker is not None:
        scene.timeline_markers.remove(marker)


# ---------------------------------------------------------------------- the handle's strip drives the block

_state = {"busy": False, "handles": None, "count": -1}


def handles():
    """The file's block handles, cached until the object names change (an object added, deleted or renamed)."""
    count = hash(tuple(bpy.data.objects.keys()))
    if _state["handles"] is None or _state["count"] != count:
        _state["handles"] = [o.name for o in bpy.data.objects if o.get(HANDLE)]
        _state["count"] = count
    return _state["handles"]


def forget():
    _state["handles"] = None


def sync(_scene=None, _depsgraph=None):
    """A handle strip moved or scaled in the NLA editor: the rest of its block follows."""
    if _state["busy"]:
        return 0
    done = 0
    for name in handles():
        handle = bpy.data.objects.get(name)
        if handle is None:
            continue
        strip = handle_strip(handle)
        last = handle.get(SYNC)
        if strip is None or last is None or strip.type != "CLIP":
            continue                            # a drag in progress wraps the strip in a temporary meta strip
        start, scale = float(strip.frame_start), float(strip.scale)
        if abs(start - last[0]) < 1e-6 and abs(scale - last[1]) < 1e-9:
            continue
        armature = bpy.data.objects.get(handle.get(OWNER) or "")
        if armature is None and handle.parent is not None and handle.parent.type == "ARMATURE":
            armature = handle.parent            # the armature was renamed: the handle is parented to it
        if armature is None:
            continue
        from . import effect_blocks
        found = effect_blocks.registry(armature)
        block_id = handle[HANDLE]
        entry = found.get(block_id)
        if entry is None or transforming(entry):
            continue
        old = float(entry.get("start") or last[0])
        # The block's start sits `old - last start` after the strip's start, scaled with the strip.
        factor = scale / last[1] if last[1] else 1.0
        new = start + (old - last[0]) * factor
        _state["busy"] = True
        try:
            retime(block_id, entry, old, new, factor, skip=strip)
        finally:
            _state["busy"] = False
        effect_blocks.save(armature, found)
        done += 1
    return done


@persistent
def _on_update(scene, depsgraph):
    if depsgraph is not None and not depsgraph.id_type_updated("OBJECT") and not depsgraph.id_type_updated("ACTION"):
        return
    sync(scene, depsgraph)


@persistent
def _on_load(_dummy=None):
    forget()


def register():
    if _on_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_update)
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
