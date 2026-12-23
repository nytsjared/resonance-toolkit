"""Falling rain: one spawner object, a box of streaks around the scene camera, short reach, hard cap of `CAP` drops alive.

* One `GN_ParticleSpawn` object with a single streak quad; no per-drop objects. It follows the scene camera, so the rain
  box is always around the view.
* Reach: 20 m x 20 m around the camera, 10 m of fall. The count never passes `CAP`; how many drops fall at once is the
  rain amount x `DENSITY` x `CAP` (the weather's rain density, 0.7, is the same for every rain weather).
* Each streak shows one of the four wavy, tapered strips of the game's rain picture (read from the export folder) at
  its own opacity, so no two lines look alike; without the picture the streaks are plain.
* At amount 0 the object is hidden in the viewport and the render, so nothing is built or drawn; the clock is a driver
  on the frame, not the scene time input, so a hidden rain does not rebuild.
"""

import math

import bpy

from . import map_rain

OBJECT = "WW Rain"
MARK = "ww_map_rain_fall"
MATERIAL = "WW Rain Streak"
GROUP = "GN_ParticleSpawn"
DENSITY = 0.7           # the rain weathers' own rain density
CAP = 600               # most drops alive at once
LIFE = 0.9              # seconds a drop falls
FALL = 1100.0           # cm/s
REACH = 2000.0          # cm, the box's width and depth
HEIGHT = 650.0          # cm above the camera where drops start
STREAK_MIN = (1.6, 1.6, 40.0)    # cm: width, width, length (the streak stands upright; the strip fills about a third
STREAK_MAX = (2.4, 2.4, 70.0)    # of the width), each drop picks its own size between the two
ANGLE = math.atan(0.15)   # default slant from straight down, radians (the scene's Rain Angle sets it); leans to +X
STREAK_MESH = "PS_RainStreak"
COLOUR = (0.99, 0.996, 1.0)  # the game rain material's streak colour
OPACITY = (0.2, 0.3)    # each drop's opacity, picked between the two (from the game material), times the picture
ALPHA = 1.0             # overall opacity on top of that
PICTURE = "Client/Content/Aki/Render/Common/Rain/T_RainSubTexture.png"   # four strips stacked, one per row
STRIPS = 4
NEAR_FADE = (0.5, 1.0)  # m from the camera: streaks fade in between the two
LOOK = 2                # material version: an older material is rebuilt
CLOCK_LOOP = 3.0        # seconds the pattern repeats after (the clock folds into it)


def slant(angle):
    """The fall velocity and the streak turn for a slant of `angle` radians from straight down (to +X)."""
    lean = math.tan(max(-1.2, min(1.2, angle)))
    return {"Velocity Box Min": [FALL * lean, 0.0, -FALL], "Velocity Box Max": [FALL * lean, 0.0, -FALL],
            "Mesh Orientation": [0.0, -math.atan(lean), 0.0]}


def inputs(amount, angle=ANGLE):
    """The spawner's input values for `amount` (0-1) and a slant of `angle` radians."""
    amount = min(max(float(amount), 0.0), 1.0)
    values = {
        "Unit Scale": 0.01, "Local Space": False, "Max Particles": int(2 * CAP * DENSITY * CLOCK_LOOP / LIFE) + 8,        # two loops of drops; at most CAP are alive
        "Burst Count": 0, "Spawn Rate": CAP * DENSITY * amount / LIFE, "Rate Start": 0.0, "Rate Phase": 0.0,
        "Emit Stop": 1000000000.0, "Loop Duration": CLOCK_LOOP, "Loop Count": 2,
        "Lifetime Min": LIFE, "Lifetime Max": LIFE, "Seed": 4417,
        "Shape": "Box", "Surface Only": False, "Box Size": [REACH, REACH, 0.0], "Shape Offset": [0.0, 0.0, HEIGHT],
        "Scale Min": list(STREAK_MIN), "Scale Max": list(STREAK_MAX), "Uniform Scale": False,
        "Color A": [0.0, 0.0, 0.0], "Color B": [1.0, 1.0, 1.0], "Alpha": ALPHA,   # the colour is each drop's own number
        "Facing": "Fixed", "Use Mesh Orientation": True,
        "Rotation Min": 0.0, "Rotation Max": 0.0, "Spin Rate": 0.0, "Pivot": [0.5, 0.5], "Mesh Scale": 0.01,
    }
    values.update(slant(angle))
    return values


def _streak_mesh(scene=None):
    """Two upright 1 x 1 m quads crossed at right angles, so a streak shows from every side; kept in `scene`'s path
    collection (None: the active scene's)."""
    obj = bpy.data.objects.get(STREAK_MESH)
    if obj is not None:
        return obj
    from ..effects import anchor_bake
    mesh = bpy.data.meshes.new(STREAK_MESH)
    mesh.from_pydata([(-0.5, 0, -0.5), (0.5, 0, -0.5), (0.5, 0, 0.5), (-0.5, 0, 0.5),
                      (0, -0.5, -0.5), (0, 0.5, -0.5), (0, 0.5, 0.5), (0, -0.5, 0.5)], [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    for layer in ("UV0", "UV1"):
        uv = mesh.uv_layers.new(name=layer)
        for loop, co in zip(uv.data, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)) * 2):
            loop.uv = co
    mesh.update()
    obj = bpy.data.objects.new(STREAK_MESH, mesh)
    obj.hide_render = obj.hide_viewport = True
    anchor_bake.path_collection(scene or bpy.context.scene).objects.link(obj)
    return obj


def _picture():
    from ..core import prefs
    root = prefs.current_export_root(bpy.context)
    path = root / PICTURE if root is not None else None
    if path is None or not path.is_file():
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    return image


def _material():
    """Emission at the streak colour over Transparent. Each drop's own number (its particle colour, 0-1) picks the strip
    of the rain picture it shows and its opacity; the streak fades in near the camera."""
    material = bpy.data.materials.get(MATERIAL)
    if material is not None and material.get("ww_rain_look") == LOOK:
        return material
    if material is None:
        material = bpy.data.materials.new(MATERIAL)
    material.use_nodes = True
    material["ww_rain_look"] = LOOK
    tree = material.node_tree
    nodes, links = tree.nodes, tree.links
    nodes.clear()

    def node(kind, x, y, **props):
        made = nodes.new(kind)
        made.location = (x, y)
        for key, value in props.items():
            setattr(made, key, value)
        return made

    def math_node(operation, x, y, a=None, b=None):
        made = node("ShaderNodeMath", x, y, operation=operation)
        for index, value in ((0, a), (1, b)):
            if isinstance(value, (int, float)):
                made.inputs[index].default_value = value
            elif value is not None:
                links.new(value, made.inputs[index])
        return made.outputs[0]

    out = node("ShaderNodeOutputMaterial", 1400, 0)
    emit = node("ShaderNodeEmission", 1000, 100)
    emit.inputs["Color"].default_value = (*COLOUR, 1.0)
    emit.inputs["Strength"].default_value = 1.0
    clear = node("ShaderNodeBsdfTransparent", 1000, -50)
    mix = node("ShaderNodeMixShader", 1200, 0)
    drop = node("ShaderNodeAttribute", -600, 0, attribute_type="GEOMETRY", attribute_name="ww_ParticleColor")
    own = drop.outputs["Fac"]
    opacity = math_node("MULTIPLY_ADD", -300, -200, own, OPACITY[1] - OPACITY[0])
    opacity.node.inputs[2].default_value = OPACITY[0]
    alpha = math_node("MULTIPLY", 400, -200, opacity, drop.outputs["Alpha"])
    camera = node("ShaderNodeCameraData", -300, -450)
    fade = node("ShaderNodeMapRange", 0, -450, interpolation_type="SMOOTHSTEP")
    fade.inputs["From Min"].default_value, fade.inputs["From Max"].default_value = NEAR_FADE
    links.new(camera.outputs["View Distance"], fade.inputs["Value"])
    alpha = math_node("MULTIPLY", 600, -250, alpha, fade.outputs["Result"])
    image = _picture()
    if image is not None:
        uv = node("ShaderNodeUVMap", -600, 300, uv_map="UV0")
        split = node("ShaderNodeSeparateXYZ", -400, 300)
        links.new(uv.outputs["UV"], split.inputs[0])
        strip = math_node("FLOOR", -100, 450, math_node("MULTIPLY", -300, 450,
                                                         math_node("FRACT", -450, 450, math_node("MULTIPLY", -600, 450, own, 7.0)),
                                                         STRIPS - 0.001))
        across = math_node("DIVIDE", 100, 350, math_node("ADD", -100, 300, strip, split.outputs["X"]), STRIPS)
        coord = node("ShaderNodeCombineXYZ", 250, 300)
        links.new(split.outputs["Y"], coord.inputs["X"])
        links.new(across, coord.inputs["Y"])
        picture = node("ShaderNodeTexImage", 400, 300, image=image, extension="EXTEND")
        links.new(coord.outputs[0], picture.inputs["Vector"])
        channels = node("ShaderNodeSeparateColor", 650, 300)
        links.new(picture.outputs["Color"], channels.inputs[0])
        alpha = math_node("MULTIPLY", 800, -150, alpha, channels.outputs["Red"])
    else:
        alpha = math_node("MULTIPLY", 800, -150, alpha, 0.5)
    links.new(alpha, mix.inputs["Fac"])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(emit.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs["Surface"])
    material.surface_render_method = "BLENDED"
    return material


def _group():
    group = bpy.data.node_groups.get(GROUP)
    if group is not None:
        return group
    from ..core import multi, prefs
    from ..effects import particle_spawn
    from ..shading import effect_compendium
    path = effect_compendium.compendium_path(prefs.shader_blend(bpy.context), prefs.compendium_blend(bpy.context))
    got = multi.append_groups(path, particle_spawn.GROUPS) if path is not None else {}
    return got.get(GROUP)


def _make(scene):
    from ..core import modifiers
    from ..effects import particle_spawn
    group = _group()
    if group is None:
        print("Map rain: the particle spawner group is not in this file and the compendium was not found; no falling rain.")
        return None
    mesh = bpy.data.meshes.new(OBJECT)
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    mesh.materials.append(_material())
    obj = bpy.data.objects.new(OBJECT, mesh)
    obj[MARK] = True
    obj[particle_spawn.LOOP_PROPERTY] = CLOCK_LOOP        # the spawner clock's loop (`sync_clock`)
    obj.visible_shadow = False
    scene.collection.objects.link(obj)
    constraint = obj.constraints.new("COPY_LOCATION")
    constraint.name = "Follow Camera"
    modifier = obj.modifiers.new(GROUP, "NODES")
    modifier.node_group = group
    fixed = dict(inputs(1.0))
    fixed.update({"Particle Mesh": _streak_mesh(scene), "Material": _material(), "Use Active Camera": True,
                  "UseSceneTimeAge": True, "Use Local Time": True})
    particle_spawn.set_inputs(_Quiet(), modifier, fixed, OBJECT)
    return obj


class _Silent:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _Quiet:
    """Stands in for the importer's context where `set_inputs` only reports."""
    report = _Silent()


def find(scene):
    return next((o for o in bpy.data.objects if o.get(MARK) and o.name in scene.objects), None)


def apply(scene):
    """Make the rain match the amount: nothing at 0 (the object hidden), else the streaks at the amount's density."""
    amount = float(getattr(scene, map_rain.AMOUNT, 0.0))
    obj = find(scene)
    if amount <= 0.0:
        if obj is not None:
            from ..effects import particle_spawn
            obj.hide_viewport = obj.hide_render = True
            particle_spawn.sync_clock(obj, scene)          # drops the driver: a hidden rain is not evaluated again
        return None
    if obj is None:
        obj = _make(scene)
        if obj is None:
            return None
    from ..core import modifiers
    modifier = obj.modifiers.get(GROUP)
    if modifier is None or modifier.node_group is None:
        return obj                      # the user removed the spawner: nothing to set (and no error every frame)
    identifiers = modifiers.input_identifiers(modifier.node_group)
    values = inputs(amount, float(getattr(scene, map_rain.ANGLE, ANGLE)))
    for name in ("Spawn Rate", "Velocity Box Min", "Velocity Box Max", "Mesh Orientation"):
        if name in identifiers:
            modifiers.set_input(modifier, identifiers[name], values[name])
    obj.constraints["Follow Camera"].target = scene.camera
    obj.hide_viewport = obj.hide_render = False
    from ..effects import particle_spawn
    particle_spawn.sync_clock(obj, scene)
    return obj
