"""Interior lighting: a switch that lights a closed room from the room's own light, with no sun.

With Interior Lighting on (`ww_map_interior`):
* the Sun lamp is hidden and the sun colour the scene materials read is black, so no sunlight enters the room;
* the world gives diffuse rays the scene's ambient light (the six ambient-cube colours, by direction), so every
  surface, not only the scene materials, gets the room's ambient light; other rays keep the world as it was;
* the map lamps cast shadows in the viewport too, and more of them (`map_lights.INTERIOR_SHADOWED`);
* the reflection probes made at the level's reflection captures are shown. EEVEE renders them from the scene.

With it off the scene is as before: the lamp and the probes as the import left them, the world the time of day sets.
"""

import json
from pathlib import Path

import bpy

DAY_NIGHT_FILE = Path(__file__).resolve().parents[1] / "data" / "interior_day_night.json"
USE = "ww_map_interior"                 # scene property: the switch
HID_TAG = "ww_map_interior_hid"         # on the Sun lamp: hidden by the switch (one hidden by hand stays so)
PROBE_TAG = "ww_map_reflection_probe"   # on a probe object: the id of the reflection capture it was made from
WORLD_NAME = "WW Map Interior World"
WORLD_TAG = "ww_map_interior_world"     # on the interior world: the name of the world it wraps
AMBIENT_GROUP = "NG_SceneAmbientCube"
EVAL_GROUP = "NG_SceneAmbientCubeEval"
CUBE_KEYS = tuple("ww_ambient_cube_%d" % i for i in range(6))


def on(scene):
    return bool(getattr(scene, USE, False))


# ------------------------------------------------------------------- day and night

def day_night_value(place, path=DAY_NIGHT_FILE):
    """The day / night value (0 day, 1 night) the table gives an interior place, or None when it lists none."""
    try:
        levels = json.loads(Path(path).read_text(encoding="utf-8")).get("levels") or {}
    except (OSError, ValueError):
        return None
    value = levels.get(place)
    return None if isinstance(value, bool) or not isinstance(value, (int, float)) else min(max(float(value), 0.0), 1.0)


def apply_day_night(scene, place, follows_hour=False):
    """Write the table's value for `place` into the scene's day / night values, which the scene materials read.
    Nothing is written for a place the table lacks, or while the night lighting follows the hour. Returns the value."""
    value = None if follows_hour else day_night_value(place)
    if value is not None:
        scene["ww_day_night"] = value
        scene["ww_day_night_smooth"] = value
    return value


# ------------------------------------------------------------------- the sun

def apply_sun(scene, lamp, interior):
    """Hide the Sun lamp while the switch is on; show it again when the switch hid it."""
    if lamp is None:
        return
    if interior:
        if not lamp.get(HID_TAG) and not lamp.hide_render:
            lamp[HID_TAG] = True
            lamp.hide_viewport = lamp.hide_render = True
    elif lamp.get(HID_TAG):
        del lamp[HID_TAG]
        lamp.hide_viewport = lamp.hide_render = False


# ------------------------------------------------------------------- the world

def _surface_link(world):
    tree = world.node_tree if world.use_nodes else None
    if tree is None:
        return None, None
    output = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputWorld" and n.is_active_output), None)
    output = output or next((n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputWorld"), None)
    if output is None:
        return None, None
    socket = output.inputs["Surface"]
    return output, (socket.links[0].from_socket if socket.links else None)


def _ambient_shader(tree, scene=None):
    """A Background node lit by the scene's ambient cube in the ray's direction; a flat mean of `scene`'s six colours
    (None: the active scene's) when the world file's ambient groups are not in this file."""
    background = tree.nodes.new("ShaderNodeBackground")
    background.name = background.label = "Room Ambient"
    cube_group, eval_group = bpy.data.node_groups.get(AMBIENT_GROUP), bpy.data.node_groups.get(EVAL_GROUP)
    if cube_group is None or eval_group is None:
        scene = scene or bpy.context.scene
        colours = [tuple(scene.get(k, (0.0, 0.0, 0.0)))[:3] for k in CUBE_KEYS]
        mean = [sum(c[i] for c in colours) / 6.0 for i in range(3)]
        background.inputs["Color"].default_value = tuple(mean) + (1.0,)
        return background
    coords = tree.nodes.new("ShaderNodeTexCoord")
    cube = tree.nodes.new("ShaderNodeGroup")
    cube.node_tree = cube_group
    cube.name = cube.label = "Scene Ambient"
    evaluate = tree.nodes.new("ShaderNodeGroup")
    evaluate.node_tree = eval_group
    evaluate.name = evaluate.label = "Ambient By Direction"
    tree.links.new(coords.outputs["Generated"], evaluate.inputs["Normal"])
    for i in range(6):
        name = "Ambient Cube %d" % i
        tree.links.new(cube.outputs[name], evaluate.inputs[name])
    tree.links.new(cube.outputs["Ambient Back Weight"], evaluate.inputs["Ambient Back Weight"])
    tree.links.new(evaluate.outputs["Ambient"], background.inputs["Color"])
    coords.location, cube.location, evaluate.location = (-900, -500), (-900, -700), (-600, -500)
    background.location = (-300, -500)
    return background


def interior_world(source, scene=None):
    """A copy of `source` whose diffuse rays see the scene's ambient light; every other ray sees `source` as it is."""
    old = bpy.data.worlds.get(WORLD_NAME)
    if old is not None:
        bpy.data.worlds.remove(old)
    world = source.copy() if source is not None else bpy.data.worlds.new(WORLD_NAME)
    world.name = WORLD_NAME
    world[WORLD_TAG] = source.name if source is not None else ""
    world.use_nodes = True
    tree = world.node_tree
    output, given = _surface_link(world)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputWorld")
    path = tree.nodes.new("ShaderNodeLightPath")
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = mix.label = "Room Ambient For Diffuse"
    ambient = _ambient_shader(tree, scene)
    if given is not None:
        tree.links.new(given, mix.inputs[1])
    tree.links.new(path.outputs["Is Diffuse Ray"], mix.inputs["Fac"])
    tree.links.new(ambient.outputs["Background"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    path.location, mix.location = (output.location.x - 500, output.location.y + 300), (output.location.x - 200,
                                                                                         output.location.y)
    return world


def apply_world(scene, interior):
    """With the switch on, the scene's world becomes the interior copy of the world the time of day set."""
    current = scene.world
    if not interior:
        if current is not None and current.get(WORLD_TAG) is not None:
            source = bpy.data.worlds.get(current[WORLD_TAG])
            if source is not None:
                scene.world = source
        return scene.world
    if current is not None and current.get(WORLD_TAG) is not None:
        current = bpy.data.worlds.get(current[WORLD_TAG])
    scene.world = interior_world(current, scene)
    return scene.world


# ------------------------------------------------------------------- the reflection probes

SPHERE_RADIUS = 3000.0         # a sphere reflection capture's default influence radius, game cm


def capture_radius(entry, scale_factor):
    """The Blender radius a reflection capture reaches: a sphere capture's influence radius; a box capture's largest
    half extent (the box is its scale, in game cm)."""
    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else {}
    radius = props.get("InfluenceRadius")
    if radius is None and entry.get("actor_class") == "SphereReflectionCapture":
        radius = SPHERE_RADIUS     # left out of the export at its class default
    if radius:
        return float(radius) * scale_factor
    scale = (entry.get("world") or {}).get("scale") or ()
    if len(scale) == 3 and entry.get("actor_class") == "BoxReflectionCapture":
        return max(abs(float(s)) for s in scale) * scale_factor
    return None


def build_probes(ctx, collection_name="Reflection Probes"):
    """One reflection probe (a sphere probe, not baked) at each of the level's reflection captures, in a collection of
    the chunk; shown only with the switch on. Returns the number made."""
    from . import map_space
    captures = [e for e in (ctx.manifest.block("environment").get("reflection_captures") or ())
                if isinstance(e, dict) and isinstance(e.get("world"), dict)]
    if not captures:
        return 0
    collection = bpy.data.collections.new("%s %s" % (ctx.place, collection_name))
    ctx.collection.children.link(collection)
    shown = on(ctx.scene)
    made = 0
    for entry in captures:
        radius = capture_radius(entry, map_space.SCALE)
        if not radius:
            continue
        name = str(entry.get("actor") or "Reflection").rsplit(":", 1)[-1]
        probe = bpy.data.lightprobes.new(name, "SPHERE")
        if hasattr(probe, "influence_distance"):
            probe.influence_distance = radius
        if hasattr(probe, "clip_end"):
            probe.clip_end = max(probe.clip_end, 2.0 * radius)
        obj = bpy.data.objects.new(name, probe)
        location, _rotation, _scale = map_space.transform(entry["world"], map_space.SCALE)
        obj.location = location
        obj[PROBE_TAG] = str(entry.get("id") or name)
        obj.hide_viewport = obj.hide_render = not shown
        collection.objects.link(obj)
        made += 1
    return made


def probes(scene):
    return [o for o in scene.objects if o.type == "LIGHT_PROBE" and o.get(PROBE_TAG)]


def apply_probes(scene, interior):
    for obj in probes(scene):
        if obj.hide_render == interior:
            obj.hide_viewport = obj.hide_render = not interior


def apply(scene, lamp):
    """The switch's state on the scene: the sun, the world and the probes (the lamps follow in `map_lights`)."""
    interior = on(scene)
    apply_sun(scene, lamp, interior)
    apply_world(scene, interior)
    apply_probes(scene, interior)
    return interior
