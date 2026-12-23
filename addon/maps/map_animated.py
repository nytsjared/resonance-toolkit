"""The map's moving objects: floating meshes, flickering lamps and posed skeletal meshes.

* **Floating meshes** that move or turn are taken out of the instancer and placed as objects of their own, sharing the
  chunk's mesh. Drivers on the scene frame move them: an offset of `movement` x sin(2 pi x `frequency` x t) in the
  actor's frame, and a steady turn of `rotation` degrees per second about the mesh's own axes. Floating meshes that
  neither move nor turn stay in the instancer.
* **Flickering lamps** key the strength of their map lamp from the preset's intensity curve: base x (base scale + curve
  scale x curve(t x flick speed x flick speed scale)), looping, never below zero. A lamp whose preset is not in the
  export stays steady.
* **Posed skeletal meshes** are imported once per model (armature and mesh) and copied to each actor's place, posed
  at the saved position of the actor's clip, or in the reference pose when the map gives no clip. A posed weapon goes
  in the right hand of the nearest figure, on its model's battle socket there, as a character's weapon is attached.
* Other moving actors (timelines and the like) are listed in the report.

The floating and flicker rules run in the game's native code, so both are inferred, and the report says so.
"""

import math
import re
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..core import json_read
from ..importer import ueformat
from . import map_instancing, map_lights, map_media, map_meshes, map_space

ACTOR_TAG = "ww_map_actor"         # on an object made here: the map actor it stands for
KIND_TAG = "ww_map_animated"       # on an object made here: its kind ("floating", "posed")
STEP = 1.0e-3                      # seconds: the turn per second is read from a rotator this small
DEFAULT_SCALE = 1.0                # a flicker scale the map leaves empty


# ---------------------------------------------------------------- floating meshes

def _vector(value):
    if not isinstance(value, dict):
        return (0.0, 0.0, 0.0)
    return tuple(float(value.get(axis) or 0.0) for axis in ("X", "Y", "Z"))


def _rotator(value):
    if not isinstance(value, dict):
        return (0.0, 0.0, 0.0)
    return tuple(float(value.get(axis) or 0.0) for axis in ("Pitch", "Yaw", "Roll"))


def moves(entry):
    """True when a floating entry moves (a movement and a frequency) or turns."""
    moving = any(_vector(entry.get("movement"))) and float(entry.get("frequency") or 0.0) > 0.0
    return moving or any(_rotator(entry.get("rotation")))


def floating(manifest):
    return [a for a in manifest.block("animated") if isinstance(a, dict) and a.get("kind") == "floating"]


def placed_here(component):
    """True when this import places the component (a mesh, drawn, not left for the far-ring import)."""
    return (component is not None and component.get("mesh") is not None and not map_meshes.is_hidden(component)
            and not map_meshes.left_for_later(component))


def moving_components(manifest):
    """The ids of the mesh components this import places for every floating actor that moves or turns: objects of
    their own, not instanced."""
    components = {str(c.get("id")): c for c in manifest.block("components") if isinstance(c, dict)}
    ids = set()
    if not map_media.enabled():                  # Animated Environment off: floating meshes stay in the instancer
        return frozenset(ids)
    for entry in floating(manifest):
        if moves(entry):
            ids.update(str(c) for c in entry.get("mesh_components") or () if placed_here(components.get(str(c))))
    return frozenset(ids)


def turn(rotation_rate, component_rotation):
    """(axis in Blender world space, radians per second) of a steady turn of `rotation_rate` (pitch, yaw, roll in
    degrees per second, about the mesh's own axes), for a mesh at `component_rotation` (Blender (w, x, y, z))."""
    w, x, y, z = map_space.rotation(map_space.rotator(*(r * STEP for r in rotation_rate)))
    if w < 0.0:                    # the shorter way round (mathutils is single precision: read the angle here)
        w, x, y, z = -w, -x, -y, -z
    sine = math.sqrt(x * x + y * y + z * z)
    if sine < 1.0e-15:
        return Vector((0.0, 0.0, 1.0)), 0.0
    angle = 2.0 * math.atan2(sine, w)
    axis = Quaternion(component_rotation).normalized() @ Vector((x / sine, y / sine, z / sine))
    return axis, angle / STEP


def offset(movement, actor_world, scale_factor=map_space.SCALE):
    """The floating offset's full swing in Blender world space: `movement` (game cm, in the actor's frame) turned and
    scaled by the actor."""
    x, y, z, w = actor_world["rotation"]
    sx, sy, sz = actor_world.get("scale") or (1.0, 1.0, 1.0)
    local = Vector((movement[0] * sx, movement[1] * sy, movement[2] * sz))
    world = Quaternion((w, x, y, z)) @ local
    return Vector(map_space.location(world, scale_factor))


def floating_at(entry, component_world, t):
    """(offset, turn quaternion (w, x, y, z)) of a floating mesh at `t` seconds: what the drivers give."""
    swing = offset(_vector(entry.get("movement")), entry["world"])
    frequency = float(entry.get("frequency") or 0.0)
    shift = swing * math.sin(2.0 * math.pi * frequency * t)
    axis, rate = turn(_rotator(entry.get("rotation")), map_space.rotation(component_world["rotation"]))
    return shift, tuple(Quaternion(axis, rate * t))


def _seconds_driver(obj, scene, path, index, expression):
    """A driver on `obj.path[index]`; `T` in `expression` is the scene time in seconds (frame x fps base / fps)."""
    curve = obj.driver_add(path, index)
    driver = curve.driver
    driver.type = "SCRIPTED"
    for name, prop in (("fps", "render.fps"), ("fb", "render.fps_base")):
        var = driver.variables.new()
        var.name = name
        var.type = "SINGLE_PROP"
        var.targets[0].id_type = "SCENE"
        var.targets[0].id = scene
        var.targets[0].data_path = prop
    driver.expression = expression.replace("T", "(frame*fb/fps)")
    return curve


def _collection_for(ctx, entry):
    key = map_instancing.layer_key(entry)
    collection = ctx.layer_collections.get(key)
    if collection is None:
        collection = bpy.data.collections.new("%s %s" % (ctx.place, map_instancing.layer_label(key, {})))
        ctx.collection.children.link(collection)
        collection["ww_map_layers"] = list(key)
        ctx.layer_collections[key] = collection
    return collection


def _drive_floating(obj, scene, entry, component_world):
    swing = offset(_vector(entry.get("movement")), entry["world"])
    frequency = float(entry.get("frequency") or 0.0)
    if frequency > 0.0 and swing.length > 0.0:
        w = 2.0 * math.pi * frequency
        for i in range(3):
            if abs(swing[i]) > 1.0e-9:
                _seconds_driver(obj, scene, "delta_location", i, "%.9g*sin(%.9g*T)" % (swing[i], w))
    axis, rate = turn(_rotator(entry.get("rotation")), map_space.rotation(component_world["rotation"]))
    if rate > 0.0:
        half = 0.5 * rate
        _seconds_driver(obj, scene, "delta_rotation_quaternion", 0, "cos(%.9g*T)" % half)
        for i in range(3):
            if abs(axis[i]) > 1.0e-9:
                _seconds_driver(obj, scene, "delta_rotation_quaternion", i + 1, "%.9g*sin(%.9g*T)" % (axis[i], half))


def build_floating(ctx):
    """An object per mesh component of each moving floating actor. Returns the number of objects made."""
    components = {str(c.get("id")): c for c in ctx.manifest.block("components") if isinstance(c, dict)}
    made = 0
    for entry in floating(ctx.manifest):
        if not moves(entry) or not isinstance(entry.get("world"), dict):
            continue
        for component_id in entry.get("mesh_components") or ():
            component = components.get(str(component_id))
            if not placed_here(component):
                continue
            if str(component_id) in ctx.known_ids:
                continue
            source = ctx.mesh_objects.get(int(component["mesh"]))
            if source is None:
                continue
            name = str(entry.get("actor", "Floating")).rsplit(":", 1)[-1]
            obj = bpy.data.objects.new(name, source.data)
            location, rotation, scale = map_space.transform(component["world"])
            obj.location = location
            obj.rotation_mode = "QUATERNION"
            obj.rotation_quaternion = rotation
            obj.scale = scale
            obj[ACTOR_TAG] = str(entry.get("actor"))
            obj[KIND_TAG] = "floating"
            _collection_for(ctx, component).objects.link(obj)
            _drive_floating(obj, ctx.scene, entry, component["world"])
            ctx.placed_ids.append(str(component_id))
            made += 1
    return made


# ---------------------------------------------------------------- flickering lamps

def curve_keys(preset_data):
    """[(time, value)] of a flicker preset's intensity curve, in time order; [] when there is none."""
    if not isinstance(preset_data, dict):
        return []
    curve = ((preset_data.get("properties") or {}).get("IntensityCurve") or {})
    if curve.get("bUseCurve") is False:
        return []
    keys = ((curve.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or ()
    return sorted((float(k.get("Time") or 0.0), float(k.get("Value") or 0.0)) for k in keys if isinstance(k, dict))


def flick_speed(preset_data):
    properties = (preset_data or {}).get("properties") or {}
    return float(properties.get("FlickSpeed") or 1.0)


def _scale(value):
    return DEFAULT_SCALE if value is None else float(value)


def flicker_curve(entry):
    """[(seconds, intensity)] of one loop of a flickering lamp (linear between points, never below zero), or [] when
    the lamp has no curve or does not move."""
    keys = curve_keys(entry.get("preset_data"))
    speed = flick_speed(entry.get("preset_data")) * _scale(entry.get("flick_speed_scale"))
    if len(keys) < 2 or speed <= 0.0 or keys[-1][0] <= keys[0][0]:
        return []
    base = float(entry.get("current_base_intensity") or 0.0)
    base_scale, curve_scale = _scale(entry.get("base_intensity_scale")), _scale(entry.get("intensity_curve_scale"))
    points = [(t / speed, base * (base_scale + curve_scale * v)) for t, v in keys]
    out = [points[0]]
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if (v0 < 0.0) != (v1 < 0.0) and v1 != v0:
            cross = t0 + (t1 - t0) * (0.0 - v0) / (v1 - v0)
            out.append((cross, 0.0))
        out.append((t1, v1))
    return [(t, max(0.0, v)) for t, v in out]


def intensity_at(entry, seconds):
    """A flickering lamp's intensity at `seconds` (looping), by `flicker_curve`."""
    points = flicker_curve(entry)
    if not points:
        return float(entry.get("current_base_intensity") or 0.0)
    start, length = points[0][0], points[-1][0] - points[0][0]
    t = start + (seconds - start) % length
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return points[-1][1]


def _lamps(scene):
    return {o.get(map_lights.ID_TAG): o for o in map_lights.map_lights(scene) if o.get(map_lights.ID_TAG)}


def build_flicker(ctx):
    """Key each flickering lamp's strength. Returns (lamps keyed, lamps left steady)."""
    lamps = _lamps(ctx.scene)
    fps = ctx.scene.render.fps / ctx.scene.render.fps_base
    keyed = steady = 0
    for entry in ctx.manifest.block("animated"):
        if not isinstance(entry, dict) or entry.get("kind") != "flicker":
            continue
        obj = lamps.get(str(entry.get("light")))
        if obj is None:
            continue
        points = flicker_curve(entry)
        if not points:
            steady += 1
            continue
        light = obj.data
        path = '["%s"]' % map_lights.TAG
        for seconds, value in points:
            light[map_lights.TAG] = value
            light.keyframe_insert(path, frame=seconds * fps)
        curve = _fcurve(light, path)
        if curve is not None:
            for point in curve.keyframe_points:
                point.interpolation = "LINEAR"
            if not any(m.type == "CYCLES" for m in curve.modifiers):     # an overlapping chunk keys it again
                curve.modifiers.new("CYCLES")
        obj[KIND_TAG] = "flicker"
        keyed += 1
    if keyed:
        map_lights.update_shadows(ctx.scene)
    return keyed, steady


def _fcurve(idblock, path):
    """The F-curve animating `path` on `idblock`, through the action's layered channels when it has them."""
    action = idblock.animation_data.action if idblock.animation_data else None
    if action is None:
        return None
    slot = idblock.animation_data.action_slot
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            bag = strip.channelbag(slot) if slot is not None else None
            if bag is not None:
                found = bag.fcurves.find(path)
                if found is not None:
                    return found
    return None


# ---------------------------------------------------------------- posed skeletal meshes

POSE_RATE = 30.0                   # samples per second of a clip whose own rate cannot be read


def posed_components(manifest):
    """The ids of the posed skeletal mesh components: imported whole as figures, so neither instanced nor imported
    as plain meshes."""
    return frozenset(str(e.get("component")) for e in manifest.block("animated")
                     if isinstance(e, dict) and e.get("kind") == "posed_skeletal" and e.get("component"))


def model_file(package, export_root):
    path = Path(export_root) / (package + ".uemodel")
    return path if path.is_file() else None


def _import_template(ctx, path, label):
    """The model's objects as imported (armature and meshes, with the placeholder material), or [] when it fails."""
    before = set(bpy.data.objects)
    try:
        ueformat.import_model(path, ctx.report, scene=ctx.scene)
    except Exception as error:     # one broken file must not stop the map
        ctx.report.warn("map", "%s could not be imported: %s" % (label, error))
        return []
    new = [o for o in bpy.data.objects if o not in before]
    if not new:
        ctx.report.warn("map", "%s imported nothing" % label)
    for obj in new:
        if obj.type == "MESH":
            obj.data.materials.clear()
            obj.data.materials.append(ctx.placeholder)
    return new


def _channels(action):
    """[(data path, index, F-curve)] of an action, through its layered channels."""
    found = []
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            for bag in strip.channelbags:
                found.extend((c.data_path, c.array_index, c) for c in bag.fcurves)
    return found


def _read_clip(armature, path, scene):
    """The clip at `path` imported onto `armature`, as (channels, first frame, samples per second); the action is
    taken off the armature again. None when it cannot be imported."""
    from ..animation import anim_import
    kept = (scene.frame_start, scene.frame_end, scene.frame_current, scene.render.fps, scene.render.fps_base)
    try:
        action = anim_import.import_one(armature, path)
    except Exception:              # noqa: BLE001 -- a clip UEFormat cannot read: the reference pose stays
        action = None
    finally:
        scene.frame_start, scene.frame_end = kept[0], kept[1]
        scene.render.fps, scene.render.fps_base = kept[3], kept[4]
        scene.frame_set(kept[2])
    if armature.animation_data is not None:
        armature.animation_data_clear()
    if action is None:
        return None
    rate = anim_import.clip_rate(path) or POSE_RATE
    channels = [(p, i, c) for p, i, c in _channels(action) if p.startswith("pose.bones")]
    return channels, float(action.frame_range[0]), rate, action


def pose_at(armature, clip, seconds):
    """Set `armature`'s pose to `clip` at `seconds` (a fixed pose: no action stays on it). Returns the channels set."""
    channels, first, rate, _action = clip
    frame = first + seconds * rate
    done = 0
    for data_path, index, curve in channels:
        try:
            values = armature.path_resolve(data_path)
        except ValueError:          # a bone this skeleton does not have
            continue
        values[index] = curve.evaluate(frame)
        done += 1
    return done


def _place_copy(template, matrix, collection, actor):
    """A copy of the template's objects (sharing their mesh and armature data) at `matrix`. Returns the copies."""
    copies = {o: o.copy() for o in template}
    for source, obj in copies.items():
        if source.parent in copies:
            obj.parent = copies[source.parent]
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object in copies:
                modifier.object = copies[modifier.object]
        collection.objects.link(obj)
        obj[ACTOR_TAG] = actor
        obj[KIND_TAG] = "posed"
    for source, obj in copies.items():
        if source.parent is None:
            obj.matrix_world = matrix @ source.matrix_world
    return list(copies.values())


WEAPON_FOLDER = "/Character/Weapon/"
DEFAULT_SOCKETS = ("WeaponProp01", "WeaponProp02")     # a monster's drawn-weapon sockets when its blueprint is missing


def is_weapon(entry):
    return WEAPON_FOLDER in "/" + str(entry.get("mesh") or "")


def battle_sockets(package, export_root):
    """The drawn-weapon sockets of a figure's model: `BattleSockets` of a blueprint beside the model folder (the
    `_NPC` model's blueprint has none, so its base model's is read), else the monsters' usual pair."""
    folder = Path(export_root) / package
    model = folder.parent.parent if folder.parent.name == "Model" else folder.parent
    stems = [model.name]
    if model.name.endswith("_NPC"):
        stems.append(model.name[:-len("_NPC")])
    for stem in stems:
        for root in {model.parent, Path(export_root) / "Client/Content/Aki/Character/Monster/Ordinary"}:
            path = root / stem / ("BP_%s.json" % stem)
            data = json_read.load(path) if path.is_file() else None
            for item in data or ():
                sockets = ((item or {}).get("Properties") or {}).get("BattleSockets") if isinstance(item, dict)                     else None
                if sockets:
                    return tuple(str(s) for s in sockets)
    return DEFAULT_SOCKETS


RIGHT_HAND = re.compile(r"(^|[^a-z])(r ?hand|hand_?r)([^a-z]|$)", re.IGNORECASE)


def hand_socket(armature, sockets):
    """The battle socket held in the right hand: the one whose bone hangs under a right-hand bone (`Bip001RHand`),
    else the first one."""
    for socket in sockets:
        bone = armature.data.bones.get(socket)
        while bone is not None:
            if RIGHT_HAND.search(bone.name):
                return socket
            bone = bone.parent
    return sockets[0]


def attach_weapons(ctx, placed):
    """Hang each posed weapon in the right hand of the nearest posed figure that holds none yet (its battle socket
    under the right hand), the way a character's weapon is attached drawn. Returns the number attached."""
    from ..rig import weapons
    weapon_items = [(e, a) for e, a in placed if is_weapon(e)]
    figures = [(e, a) for e, a in placed if not is_weapon(e)]
    if not weapon_items or not figures:
        return 0
    bpy.context.view_layer.update()
    pairs = sorted(((w.matrix_world.translation - f.matrix_world.translation).length, i, j)
                   for i, (_we, w) in enumerate(weapon_items) for j, (_fe, f) in enumerate(figures))
    done, taken, held = set(), set(), 0
    for _distance, i, j in pairs:
        if i in done or j in taken:
            continue
        done.add(i)
        taken.add(j)
        entry, weapon = weapon_items[i]
        figure_entry, figure = figures[j]
        socket = hand_socket(figure, battle_sockets(figure_entry.get("mesh") or "", ctx.export_root))
        if weapons.place_on_bone(weapon, figure, socket, Matrix.Identity(4)):
            weapon[weapons.SOCKET] = socket
            weapon[weapons.OWNER] = figure.name
            held += 1
        else:
            ctx.report.warn("map", "%s has no bone %s: its weapon %s stays where the map puts it"
                            % (figure.name, socket, str(entry.get("mesh")).rsplit("/", 1)[-1]))
    return held


def build_posed(ctx):
    """Each posed skeletal mesh at its actor's place: every model imported once and copied, posed at its clip's saved
    position, or in the reference pose when the map gives no clip. Returns the number placed."""
    made = 0
    templates, clips = {}, {}
    placed = []                    # (entry, figure armature)
    for entry in ctx.manifest.block("animated"):
        if not isinstance(entry, dict) or entry.get("kind") != "posed_skeletal":
            continue
        key = str(entry.get("component") or entry.get("actor"))
        if key in ctx.known_ids or not isinstance(entry.get("world"), dict):
            continue
        package = entry.get("mesh") or ""
        label = package.rsplit("/", 1)[-1] or "skeletal mesh"
        if package not in templates:
            path = model_file(package, ctx.export_root)
            if path is None:
                ctx.report.warn("map", "%s (posed skeletal mesh) is not in the export; it is left out" % label)
            templates[package] = _import_template(ctx, path, label) if path is not None else []
        template = templates[package]
        if not template:
            continue
        location, rotation, scale = map_space.transform(entry["world"])
        matrix = Matrix.LocRotScale(Vector(location), Quaternion(rotation), Vector(scale))
        copies = _place_copy(template, matrix, _collection_for(ctx, entry), str(entry.get("actor")))
        clip_file = entry.get("animation_file")
        armature = next((o for o in copies if o.type == "ARMATURE"), None)
        if clip_file and armature is not None:
            clip_path = Path(ctx.export_root) / clip_file
            if clip_file not in clips:
                source = next((o for o in template if o.type == "ARMATURE"), None)
                clips[clip_file] = _read_clip(source, clip_path, ctx.scene) if clip_path.is_file() else None
                if clips[clip_file] is None:
                    ctx.report.warn("map", "%s: its pose clip %s could not be read; it stands in the reference pose"
                                    % (label, clip_file.rsplit("/", 1)[-1]))
            if clips[clip_file] is not None:
                pose_at(armature, clips[clip_file], float(entry.get("saved_position") or 0.0))
        if armature is not None:
            placed.append((entry, armature))
        ctx.placed_ids.append(key)
        made += 1
    held = attach_weapons(ctx, placed)
    if held:
        ctx.report.note("%d weapon(s) put in the right hand of the nearest posed figure (its battle socket there)" % held)
    for template in templates.values():
        for obj in template:
            bpy.data.objects.remove(obj)
    for clip in clips.values():
        if clip is not None and clip[3].users == 0:
            bpy.data.actions.remove(clip[3])
    return made


# ---------------------------------------------------------------- the step

def build(ctx):
    """Floating meshes, flickering lamps and posed skeletal meshes; the rest reported. Returns {kind: count}."""
    if not map_media.enabled(ctx.scene):
        ctx.report.note("Animated Environment is off: floating meshes stay still, lamps steady and screens on their "
                        "first frame")
        return {"floating": 0, "flicker": 0, "posed": build_posed(ctx)}
    floating_made = build_floating(ctx)
    keyed, steady = build_flicker(ctx)
    posed = build_posed(ctx)
    others = {}
    for entry in ctx.manifest.block("animated"):
        if isinstance(entry, dict) and entry.get("kind") not in ("floating", "flicker", "posed_skeletal"):
            name = "%s %s" % (entry.get("kind"), entry.get("class"))
            others[name] = others.get(name, 0) + 1
    if floating_made or keyed:
        ctx.report.note("floating meshes and flickering lamps move by an inferred rule (the game's own code is not "
                        "readable): treat their speed and timing as approximate")
    if steady:
        ctx.report.note("%d flickering lamp(s) have no intensity curve in the export and stay steady" % steady)
    if others:
        ctx.report.note("moving actors not made: %s" % ", ".join("%d %s" % (n, k) for k, n in sorted(others.items())))
    return {"floating": floating_made, "flicker": keyed, "posed": posed}
