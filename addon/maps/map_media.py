"""The map's video screens: signs and screens that play a clip in the game.

A screen is a mesh whose screen slot wears the game's unlit media material (`M_MediaPlayMat`); the picture is the clip
a media player plays, looped from the moment the area loads. The clip is a file in the game's own data, not a texture,
and the map file names it per screen (`media.source` on the actor, or a `<manifest>_Media.json` beside the manifest:
the exporter's `screens` rows, or {actor id: clip path} under the export root).

* `attach` writes each screen's clip path into the picture slot of its material override, so the instancer makes one
  mesh copy per clip (the same route as any other picture a placement names).
* `material_for` builds the screen's material: the clip on an Emission shader (an unlit surface), read from the user's
  export (never copied or bundled). A screen with no clip, or whose clip is not in the export, gets a dark "off"
  screen and the report says which.
* With the Animated Environment switch on, the clip plays on the scene's frames, looped, at the clip's own speed
  whatever the scene's frame rate. Off, the screen shows the clip's first frame.
"""

import json

import bpy

USE = "ww_map_animated_environment"        # the scene's switch: on = the map's moving parts are built
PARAMETER = "MediaTexture"                 # the picture parameter of the screen material
MASTER = "M_MediaPlayMat"
SIDECAR_SUFFIX = "_Media.json"
CLIP_FPS = 30.0                            # the game's clips run at 30 frames a second
SCREEN_TAG = "ww_map_screen"
OFF_NAME = "Screen Off"
OFF_COLOUR = (0.015, 0.016, 0.02, 1.0)


def enabled(scene=None):
    """True when the scene builds the map's animated parts (the default)."""
    scene = scene or bpy.context.scene
    return bool(getattr(scene, USE, True))


# ------------------------------------------------------------------- the clip of each screen

def clip_of(value):
    """The clip path of a sidecar entry or an actor's `media` block: a path, or an object with `source` (else the first
    of its `sources` / `variants`); None when it names none (`unresolved`)."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict) and not value.get("unresolved"):
        clip = value.get("source")
        for name in ("sources", "variants"):                  # a pair of clips (quest screens): the first one
            if not clip and isinstance(value.get(name), dict):
                clip = next((v for v in value[name].values() if isinstance(v, str) and v), None)
        return str(clip) if clip else None
    return None


def sources(manifest):
    """{actor id: clip path} from the actors' `media.source` and the sidecar file beside the manifest."""
    found = {}
    path = getattr(manifest, "path", None)
    if path is not None:
        sidecar = path.with_name(path.stem + SIDECAR_SUFFIX)
        if sidecar.is_file():
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if isinstance(data, dict) and isinstance(data.get("screens"), list):      # the exporter's own file
                rows = [(row.get("actor"), row) for row in data["screens"] if isinstance(row, dict)]
            elif isinstance(data, dict):                                              # {actor id: path or object}
                rows = list(data.items())
            else:
                rows = []
            for key, value in rows:
                clip = clip_of(value)
                if clip and key:
                    found[str(key)] = clip
    for actor in manifest.block("actors"):
        clip = clip_of(actor.get("media")) if isinstance(actor, dict) else None
        if clip:
            found[str(actor.get("id"))] = clip
    return found


def _picture_entry(override):
    """The `MediaTexture` texture entry of a dynamic material override, or None."""
    if not isinstance(override, dict) or not str(override.get("parent_path") or "").endswith(MASTER):
        return None
    for item in override.get("texture") or ():
        if isinstance(item, dict) and (item.get("ParameterInfo") or {}).get("Name") == PARAMETER:
            return item
    return None


def attach(manifest):
    """Put each screen's clip path in the picture entry of its material override. Returns (with clip, without)."""
    clips = sources(manifest)
    with_clip = without = 0
    for component in manifest.block("components"):
        if not isinstance(component, dict):
            continue
        for override in component.get("override_materials") or ():
            entry = _picture_entry(override)
            if entry is None:
                continue
            clip = clips.get(str(component.get("actor")))
            if clip:
                entry["ParameterValue"] = {"ObjectName": "FileMediaSource", "ObjectPath": clip.replace("\\", "/")}
                with_clip += 1
            else:
                without += 1
    return with_clip, without


# ------------------------------------------------------------------- the material

def _clip_file(ctx, picture):
    """The clip file for a picture path (its extension was cut by `clean_texture_path`), or None."""
    if not picture:
        return None
    stem = ctx.export_root / (picture.replace("\\", "/"))
    for suffix in (".mp4", ".mov", ".webm"):
        candidate = stem.with_name(stem.name + suffix)
        if candidate.is_file():
            return candidate
    return None


def _fresh(name, colour):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.name = "Screen"
    emission.inputs["Color"].default_value = colour
    emission.inputs["Strength"].default_value = 1.0
    tree.links.new(emission.outputs["Emission"], out.inputs["Surface"])
    out.location = (300, 0)
    material.use_backface_culling = False
    material[SCREEN_TAG] = True
    return material, tree, emission


def _off(ctx):
    cache = ctx.__dict__.setdefault("screen_materials", {})
    if OFF_NAME not in cache:
        cache[OFF_NAME] = _fresh(OFF_NAME, OFF_COLOUR)[0]
    return cache[OFF_NAME]


def _drive(tree, node_name, scene, duration):
    """The clip's frame follows the scene's frame at the clip's own speed, whatever the scene's frame rate.

    Blender wraps a cyclic clip's frame first and adds the offset after, so the offset is worked out between the
    two wrapped frames: the one wanted and the one Blender's own wrap gives."""
    path = 'nodes["%s"].image_user.frame_offset' % node_name
    curve = tree.driver_add(path)
    driver = curve.driver
    driver.type = "SCRIPTED"
    variable = driver.variables.new()
    variable.name = "fps"
    variable.type = "SINGLE_PROP"
    variable.targets[0].id_type = "SCENE"
    variable.targets[0].id = scene
    variable.targets[0].data_path = "render.fps"
    # a mod d written as a - d * floor(a / d): the simple-expression evaluator has no `%`, and a driver it cannot
    # evaluate itself needs Python scripts to be trusted.
    want = "round((frame - 1) * %.1f / fps)" % CLIP_FPS
    driver.expression = "(%s - %d * floor(%s / %d)) - ((frame - 1) - %d * floor((frame - 1) / %d))" % (
        want, duration, want, duration, duration, duration)


def material_for(ctx, package, pictures=None, key=None):
    """The material of one screen: the clip named in `pictures` {parameter: path}, else the dark "off" screen."""
    counts = ctx.__dict__.setdefault("screen_counts", {"playing": 0, "still": 0, "no_clip": 0, "missing": {}})
    clip = (pictures or {}).get(PARAMETER)
    if not clip:
        counts["no_clip"] += 1
        return _off(ctx)
    cache = ctx.__dict__.setdefault("screen_materials", {})
    if clip in cache:
        return cache[clip]
    path = _clip_file(ctx, clip)
    if path is None:
        counts["missing"][clip] = counts["missing"].get(clip, 0) + 1
        cache[clip] = _off(ctx)
        return cache[clip]
    leaf = clip.rsplit("/", 1)[-1]
    material, tree, emission = _fresh("Screen %s" % leaf, (1.0, 1.0, 1.0, 1.0))
    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = "Clip"
    node.location = (-300, 0)
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "sRGB"
    node.image = image
    node.interpolation = "Linear"
    node.extension = "EXTEND"
    user = node.image_user
    user.frame_start = 1
    play = enabled(ctx.scene)
    if play:
        user.frame_duration = max(int(image.frame_duration or 1), 1)
        user.use_cyclic = True
        user.use_auto_refresh = True
        _drive(tree, node.name, ctx.scene, user.frame_duration)
        counts["playing"] += 1
    else:
        user.frame_duration = 1
        user.use_auto_refresh = False
        counts["still"] += 1
    tree.links.new(node.outputs["Color"], emission.inputs["Color"])
    cache[clip] = material
    return material


def report(ctx):
    counts = getattr(ctx, "screen_counts", None)
    if not counts:
        return
    if counts["playing"] or counts["still"]:
        ctx.report.note("%d video screen clip(s) read from the export: %d playing on the scene's frames, %d held on "
                        "their first frame" % (counts["playing"] + counts["still"], counts["playing"], counts["still"]))
    if counts["missing"]:
        ctx.report.warn("map", "%d video clip(s) are not in the export, their screens stay dark (clip, screens): %s"
                        % (len(counts["missing"]), "; ".join("%s %d" % kv for kv in sorted(counts["missing"].items()))))
    if counts["no_clip"]:
        ctx.report.note("%d video screen(s) have no clip named in the map file and stay dark" % counts["no_clip"])


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Animated Environment", default=True,
        description="At import, build the map's moving parts: video screens that play their clip, floating objects "
                    "and flickering lamps. Off: screens show their first frame, floating objects stay still and "
                    "lamps steady, which saves memory. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, USE):
        delattr(bpy.types.Scene, USE)
