"""Import one map manifest into the current scene: the stages in order, on one context object.

Stages: read and check the manifest; find the world .blend and append the instancer and the stand-in material; import
each used mesh once; place every visible placement as points; make the lights; build the landscape; write the report. Only the pre-checks
stop an import (not a map manifest, a newer format, no world .blend); everything else is reported and the import
goes on.
"""

import time
from pathlib import Path

import bpy

from ..core import json_read
from ..core import report as report_module
from . import (map_animated, map_area, map_chunks, map_cloud_layer, map_display, map_environment, map_files,
               map_fog, map_foliage, map_grass,
               map_instancing, map_interior, map_landscape, map_lean_cleanup, map_lights, map_lods, map_manifest,
               map_effects, map_light_prints, map_materials, map_meshes, map_occluder, map_placeholders, map_reflection_boxes, map_report,
               map_grading, map_scene_effects, map_scene_materials, map_space, map_states, map_time,
               map_vertex_colors, map_water, map_water_offset, map_water_refraction)

ROOT_TAG = map_chunks.ROOT_TAG


class MapContext:
    """Everything one import works on."""

    def __init__(self, manifest, scene, world_blend, export_root):
        self.manifest = manifest
        self.scene = scene
        self.world_blend = world_blend
        self.export_root = export_root
        self.place = map_manifest.Listing(manifest.path).place
        self.prefix = "%s_M" % self.place
        self.report = report_module.Report()
        self.collection = None          # the chunk's collection in the scene
        self.meshes_collection = None   # the chunk's meshes, not linked to the scene
        self.layer_collections = {}     # {layer set: collection}
        self.see_through_collections = []   # hidden collections of see-through placements
        self.glow_collections = []          # visible collections of light glows (`map_glow`)
        self.foliage_collections = []       # collections of foliage placements
        self.counts_foliage = 0
        self.counts_see_through = 0
        self.mesh_objects = {}          # {manifest index: mesh object}
        self.lod_objects = {}           # {manifest index: [its lighter levels of detail]}
        self.share_levels = False       # lighter levels drawn with their nearest level's material (`map_lod_materials`)
        self.known_ids = frozenset()    # ids other chunks in the scene already placed
        self.placed_ids = []            # ids this import placed
        self.effects_built = {}         # {kind: effects built as meshes}
        self.effect_actors = set()      # effect actors built as meshes (`map_effects`), left out of the empties
        self.apart_ids = frozenset()    # placements made as objects of their own, not instanced
        self.instancer = None
        self.placeholder = None
        self.counts = {}
        self.landscape_counts = {}
        self.on_step = None             # on_step(label, fraction): the button's progress line, or None
        self.mesh_span = None           # (start, end): the share of the progress line a mesh import fills
        self._shown = 0.0

    def step(self, label, fraction, force=True):
        """Show `label` on the progress line, `fraction` of the way. A step that is not `force`d is skipped within
        half a second of the last one: each one redraws the window, and a map's viewport is slow to draw."""
        if self.on_step is None:
            return
        now = time.perf_counter()
        if not force and now - self._shown < 0.5:
            return
        self._shown = now
        self.on_step(label, fraction)

    def mark(self, label, fraction):
        """`step`, and (label, fraction) for a job (`core/steps.py`) to yield."""
        self.step(label, fraction)
        return label, fraction


def export_root_of(manifest_path):
    """The folder holding `Client`, found above the manifest; None when the manifest is not inside an export."""
    for parent in Path(manifest_path).resolve().parents:
        if parent.name.lower() == "client":
            return parent.parent
    return None


def origin_of(manifest):
    """The game place (cm, whole metres) a scene's first chunk puts at Blender's origin: the cell's centre, at the
    middle height of its placements (the ground, mostly); an interior without a cell box takes the middle of its
    placements."""
    xs, ys, zs = [], [], []
    for key, entry in map_meshes.placements(manifest):
        items = (entry.get("transforms") or ()) if key == "instances" else (entry.get("world"),)
        for item in items[::max(1, len(items) // 200)]:
            location = item.get("location") if isinstance(item, dict) else None
            if location:
                xs.append(float(location[0]))
                ys.append(float(location[1]))
                zs.append(float(location[2]))

    def middle(values):
        return sorted(values)[len(values) // 2] if values else 0.0
    box = manifest.data.get("box")
    if box and len(box) == 4:
        x, y = (box[0] + box[2]) * 0.5, (box[1] + box[3]) * 0.5
    else:
        x, y = middle(xs), middle(ys)
    return [round(c / 100.0) * 100.0 for c in (x, y, middle(zs))]


def use_origin(scene, manifest=None):
    """Measure places from the scene's origin; with `manifest` and no chunk in the scene yet, centre the scene on
    that chunk first."""
    if manifest is not None and (map_space.ORIGIN_TAG not in scene or not map_chunks.chunks(scene)):
        scene[map_space.ORIGIN_TAG] = origin_of(manifest)
    map_space.set_origin(scene.get(map_space.ORIGIN_TAG))
    map_water_offset.write(scene)


class _WorkOutAgain:
    """After a cancelled map job has been removed: the far rings, data layers, grass, levels of detail and time of
    day of the chunks still in the scene, worked out again from the settings put back. Nothing when no chunk is left.
    Equal for the same scene, so a job that calls another registers it once (`core/steps.py after_cancel`)."""

    def __init__(self, scene, world):
        self.scene, self.world = scene, world

    def __eq__(self, other):
        return isinstance(other, _WorkOutAgain) and other.scene == self.scene

    __hash__ = None

    def __call__(self):
        scene = self.scene
        if not map_chunks.chunks(scene):
            return
        from . import map_far
        map_far.refresh(scene, self.world)
        map_states.apply(scene)
        map_grass.apply(scene)
        map_lods.apply(scene)
        if map_time.stored(scene) is not None:
            map_time.apply(scene)


def keep_for_cancel(scene, world):
    """In steps, what a cancel puts back: the scene's settings as they are now, and then the state that follows from
    them (`_WorkOutAgain`). Nothing when run at once."""
    from ..core import scene_state, steps
    if not steps.stepping():
        return
    steps.on_cancel(scene_state.remember(scene))
    steps.after_cancel(_WorkOutAgain(scene, world))


def hide_while_building(scene, collection):
    """Hide the chunk's collection in the viewport of each view layer while it is built in steps, so the viewport
    doesn't draw it half made. Returns what `show_again` shows."""
    hidden = []
    for layer in scene.view_layers:
        found = layer.layer_collection.children.get(collection.name)
        if found is not None and not found.hide_viewport:
            found.hide_viewport = True
            hidden.append((layer, collection.name))
    return hidden


def show_again(hidden):
    """Show the chunk again, with every collection made inside it while it was hidden: Blender hides a collection
    made under a hidden one too. The chunk is new, so none of these switches were the user's."""
    for layer, name in hidden:
        try:
            todo = [layer.layer_collection.children.get(name)]
            while todo:
                found = todo.pop()
                if found is None:
                    continue
                if found.hide_viewport:
                    found.hide_viewport = False
                todo.extend(found.children)
        except ReferenceError:              # cancelled: the collection is gone
            continue


def place(ctx, context=None, whole=True):
    """`place_steps` run at once."""
    from ..core import steps
    return steps.run_through(place_steps(ctx, context, whole))


def place_steps(ctx, context=None, whole=True):
    """The chunk's own geometry from `ctx.manifest`: its meshes, their materials and levels of detail, the placements,
    the lights, the moving objects and the effect places. Returns {"imported", "used", "left", "lods", "placed",
    "lights", "animated", "effects"}. Without `whole` (a render area, `map_area`), water stays with the overview. A job
    (`core/steps.py`)."""
    manifest, scene, export_root = ctx.manifest, ctx.scene, ctx.export_root
    posed = map_animated.posed_components(manifest)
    used, left = map_meshes.used_meshes(manifest, skip=posed)
    ctx.mesh_span = (0.05, 0.6)
    imported = yield from map_meshes.import_meshes_steps(ctx, used)
    ctx.mesh_span = None                    # later imports (moving objects) are part of their own step
    yield ctx.mark("checking which faces the game draws", 0.6)
    order = map_meshes.order(ctx.mesh_objects, ctx.lod_objects)
    meshes = manifest.block("meshes")
    with json_read.cache_scope():
        one_sided = map_materials.one_sided_slots(map_meshes.placements(manifest), meshes, manifest.block("materials"),
                                                  export_root, {})
        culled = map_materials.apply_sides(ctx.mesh_objects, ctx.lod_objects, one_sided, ctx.placeholder,
                                             meshes)
        ctx.report.note("%d mesh slot(s) one-sided, as the game draws them: their back faces are hidden" % culled)
        yield ctx.mark("making the scene materials", 0.61)
        lacking = map_scene_materials.prepare(ctx)
        if lacking:
            ctx.report.warn("setup", "the world .blend lacks the material template(s) %s; their materials keep the "
                                     "flat stand-in" % ", ".join(lacking))
        yield from map_scene_materials.route_meshes_steps(ctx)
        lods = {index: map_lods.mesh_lods(meshes[index], export_root, 1 + len(ctx.lod_objects.get(index, ())))
                for index in ctx.mesh_objects}
    ctx.far_sea = frozenset(map_environment.unreached_sea(manifest, export_root)) if whole else frozenset()
    if ctx.far_sea:
        ctx.report.note("%d sea plane(s) left out: the area does not reach them or its ground stays above their sea level"
                        % len(ctx.far_sea))
    ctx.water_ids = map_water.placement_ids(
        ctx, skip=map_environment.doubled_sea(manifest) | ctx.far_sea) if whole else frozenset()
    ctx.apart_ids = map_animated.moving_components(manifest) | posed | ctx.water_ids
    painted = map_vertex_colors.make_copies(ctx, lods)
    if painted["placements"]:
        order = map_meshes.order(ctx.mesh_objects, ctx.lod_objects)
        ctx.report.note("%d placement(s) carry their own vertex colours: %d mesh copies hold them"
                        % (painted["placements"], painted["copies"]))
    if painted["mismatched"]:
        ctx.report.warn("map", "%d level(s) of detail with their own vertex colours do not match their mesh's vertex "
                               "count; they keep the mesh's colours" % painted["mismatched"])
    map_scene_materials.override_copies(ctx, lods)
    map_scene_materials.apply_object_flags(ctx)
    map_scene_materials.exact_colours(ctx)
    if ctx.material_meshes:
        order = map_meshes.order(ctx.mesh_objects, ctx.lod_objects)
    map_scene_materials.report(ctx)
    if ctx.material_counts.get("level_shared"):
        ctx.report.note("%d lighter-level material(s) drawn with their nearest level's material"
                        % ctx.material_counts["level_shared"])
    yield ctx.mark("placing the meshes", 0.65)
    placed = yield from map_instancing.build_steps(ctx, order, lods)
    camera = map_lods.make_camera(scene, context, map_lods.instancer_objects(scene))
    if camera is not None:
        map_lods.sync_camera(scene)
        ctx.report.note("the scene had no camera, so %s was added %s: distances, the levels of detail and the culls "
                        "are measured from the scene camera" % (camera.name, "at the current view"
                                                                 if context is not None and getattr(
                                                                     getattr(context, "space_data", None), "type",
                                                                     "") == "VIEW_3D" else "looking at the map"))
    yield ctx.mark("adding the lights", 0.75)
    lights = map_lights.build(ctx)
    probes = map_interior.build_probes(ctx) if whole else 0
    if probes:
        ctx.report.note("%d reflection probe(s) placed at the level's reflection captures, not baked; shown with "
                        "Interior Lighting on" % probes)
    yield ctx.mark("adding the moving objects", 0.78)
    animated = map_animated.build(ctx)
    built = map_effects.build(ctx)
    effects = map_placeholders.build(ctx)
    ctx.effects_built = built
    return {"imported": imported, "used": used, "left": left, "lods": lods, "placed": placed, "lights": lights,
            "animated": animated, "effects": effects}


GAME_LOOK = ((map_time.SUN_STRENGTH, 1.0), (map_lights.STRENGTH, 1.0), (map_lights.RANGE, 1.0),
             (map_interior.USE, False), (map_time.STATE_FOLLOWS, True))


def game_look(scene):
    """The scene's light settings as the game has them: sun and lamp strength 1, the lamps' own draw distances, no
    interior lighting switch (the sun reaches in through the windows), the data layers following the hour. The panel
    does not show these; an import sets them again."""
    for name, value in GAME_LOOK:
        if hasattr(scene, name) and getattr(scene, name) != value:
            setattr(scene, name, value)


def run(path, scene=None, world_blend=None, context=None, export_root=None, on_step=None):
    """`run_steps` run at once. `on_step(label, fraction)` is told how far the import is."""
    from ..core import steps
    return steps.run_through(run_steps(path, scene, world_blend, context, export_root, on_step))


def run_steps(path, scene=None, world_blend=None, context=None, export_root=None, on_step=None):
    """Import the manifest at `path`. Returns (MapContext or None, message). Raises nothing for a bad file: a failed
    pre-check comes back as (None, reason). `export_root` (the folder holding `Client`) defaults to the one above the
    manifest. A job (`core/steps.py`): yields a progress line between its parts. Run in steps, the chunk stays hidden
    in the viewport until it is complete, and a cancel puts the scene's settings back (`keep_for_cancel`)."""
    from ..core import steps
    scene = scene or bpy.context.scene
    start = time.perf_counter()
    try:
        manifest = map_manifest.load(path)
    except map_manifest.ManifestError as error:
        return None, str(error)
    world = world_blend or map_files.world_blend(context)
    reason = map_files.precheck(world)
    if reason:
        return None, reason
    export_root = Path(export_root) if export_root is not None else export_root_of(path)
    if export_root is None:
        return None, "the manifest is not inside an export folder (no Client folder above it)"
    for chunk in map_chunks.chunks(scene):
        if Path(chunk[ROOT_TAG]) == Path(manifest.path):
            return None, "%s is already in the scene; remove it first to import it again" % chunk.name
    keep_for_cancel(scene, world)
    use_origin(scene, manifest)
    views = None
    if map_area.active(scene):              # the overview for the whole chunk; the area, when a box is placed
        margin, landmark = map_area.settings(scene)
        with json_read.cache_scope():
            views = map_area.split(manifest, map_area.rect(scene), export_root, margin, landmark)

    ctx = MapContext(manifest if views is None else views.overview, scene, Path(world), export_root)
    ctx.on_step = on_step
    yield ctx.mark("reading the map", 0.02)
    line = map_files.version_line(world)
    if line:
        ctx.report.warn("setup", line)
    for note in manifest.notes:
        ctx.report.warn("map", note)
    found, missing = map_files.append(world, worlds=(map_files.SKY_WORLD,))
    no_sky = [n for n in missing if n == map_files.SKY_WORLD]
    missing = [n for n in missing if n != map_files.SKY_WORLD]
    if missing:
        return None, "the world .blend lacks %s; install the map groups into it" % ", ".join(missing)
    ctx.instancer = found[map_files.INSTANCER]
    ctx.placeholder = found[map_files.PLACEHOLDER]
    if no_sky:
        ctx.report.warn("setup", "the world .blend has no sky world (%s): the map keeps the older world, the weather's "
                                 "sky cube; install the sky into the world .blend" % map_files.SKY_WORLD)

    ctx.known_ids = frozenset(map_chunks.known_ids(scene))
    ctx.collection = bpy.data.collections.new(ctx.place)
    ctx.collection[ROOT_TAG] = str(manifest.path)
    scene.collection.children.link(ctx.collection)
    hidden = hide_while_building(scene, ctx.collection) if steps.stepping() else ()
    try:
        result = yield from _run_rest(ctx, scene, manifest, world, views, no_sky, export_root, context, on_step, start)
    finally:
        show_again(hidden)
    map_fog.update_camera_shade(scene)      # the time of day was set while the map was hidden: no wall stopped the sun
    return result


def _run_rest(ctx, scene, manifest, world, views, no_sky, export_root, context, on_step, start):
    """`run_steps` once the chunk's collection is in the scene."""
    ctx.meshes_collection = bpy.data.collections.new("%s Meshes" % ctx.collection.name)
    ctx.meshes_collection[ROOT_TAG] = str(manifest.path)
    ctx.collection[map_chunks.MESHES_TAG] = ctx.meshes_collection.name
    ctx.share_levels = views is not None and map_area.shares_levels(scene)
    map_states.store(ctx.collection, manifest)

    parts = yield from place_steps(ctx, context=context)
    imported, used, left, lods = parts["imported"], parts["used"], parts["left"], parts["lods"]
    placed, lights, animated, effects = parts["placed"], parts["lights"], parts["animated"], parts["effects"]
    yield ctx.mark("building the landscape", 0.82)
    landscape = map_landscape.build(ctx)
    ctx.landscape_counts = landscape
    ctx.water_counts = map_water.build(ctx, lods)
    if ctx.water_counts and ctx.water_counts.get("objects") and map_water_offset.write(scene):
        ctx.report.note(map_water_offset.LINE)
    map_water_refraction.apply(scene, ctx.report, water=bool(ctx.water_counts and ctx.water_counts.get("objects")))
    ctx.light_print_counts = None
    if getattr(scene, map_light_prints.USE, False):
        yield ctx.mark("laying the light prints", 0.84)
        ctx.light_print_counts = map_light_prints.build(ctx)
    ctx.occluder_counts = None
    if getattr(scene, map_occluder.USE, True):
        yield ctx.mark("making the occluder stand-in", 0.85)
        ctx.occluder_counts = map_occluder.build(ctx)
        if ctx.occluder_counts is not None:
            map_occluder.copy_properties(scene)
            map_occluder.apply_modes(scene, ctx.collection)
            ctx.report.note("the occluder stand-in: %(placements)d placement(s) and the landscape, %(polygons)d triangles, "
                            "made in %(seconds).1f s; held out in every view layer but the one named %(layer)s"
                            % dict(ctx.occluder_counts, layer=map_occluder.MAIN_LAYER))
    map_chunks.save_ids(ctx.collection, ctx.placed_ids)
    from . import map_far          # imports this module
    map_far.store_near_cells(ctx.collection, manifest)
    yield ctx.mark("updating the far rings", 0.88)
    if (yield from map_far.refresh_steps(scene, world)):
        ctx.report.note("the far rings of the chunks already in the scene leave out the cells this chunk now covers")
    yield ctx.mark("setting the time of day", 0.93)
    with json_read.cache_scope():
        layer, reason = map_cloud_layer.place(ctx, manifest, export_root, world)
    if layer is None:
        ctx.report.warn("map", "the cloud layer is not placed: %s" % reason)
    night = map_interior.apply_day_night(scene, ctx.place, getattr(scene, map_time.DAY_NIGHT_FOLLOWS, False))
    if night is not None:
        ctx.report.note("this interior runs its lighting at day / night value %g, as the game does; the window glass "
                        "glows by it (the scene's own day / night values can be set again by hand)" % night)
    sky_strength = map_reflection_boxes.apply(scene, manifest)
    if sky_strength < 1.0:
        ctx.report.note("the level's reflection volumes dim its sky reflection to %.2f, as the game does inside them"
                        % sky_strength)
    from ..core import prefs
    map_display.ensure(scene, prefs.shader_blend(context) or world, ctx.report)
    with json_read.cache_scope():
        time_data = map_time.collect(manifest, export_root)
    if time_data is not None:
        weathers = time_data["weathers"].values()
        clouds = {(w.get("clouds") or {}).get("texture") for w in weathers}
        absent = sorted(p.rsplit("/", 1)[-1] for p in clouds if p and p not in time_data["files"])
        if absent:
            ctx.report.warn("map", "the weathers' cloud images not in the export: %s; the clouds use the default "
                                   "image" % ", ".join(absent))
        cubes = {w.get("sky_cube") for w in weathers if w.get("sky_cube")}
        absent = sorted(p.rsplit("/", 1)[-1] for p in cubes if map_environment.cube_files(
            time_data["files"].get(p)) is None)
        if absent:
            ctx.report.warn("map", "the weathers' sky pictures (with their four smaller versions) not in the export: "
                                   "%s; %s at the hours that use them"
                            % (", ".join(absent), "the sky is a flat colour" if no_sky
                               else "the scene materials reflect no sky"))
        moons = sorted(p.rsplit("/", 1)[-1] for p in time_data["moons"] if p not in time_data["files"])
        if moons and not no_sky:
            ctx.report.warn("map", "the moon pictures not in the export: %s; the sky shows no moon at the hours that "
                                   "use them" % ", ".join(moons))
        map_time.store(ctx.collection, time_data)
        map_scene_effects.apply_level(scene, time_data)
        game_look(scene)
        scene[map_grading.FOLDER] = time_data["grading"]["folder"]
        values = map_time.apply(scene)
        if values is not None and values.get("grading") is not None:
            map_grading.warn(ctx.report, values["grading"])
        bounded = views is not None                                  # a Render Area bounds what is drawn at once
        if not map_scene_effects.apply_sun_loop(scene, manifest.header, bounded=bounded):
            ctx.report.note("the sun through the light loop and the lamps' light on the map are left off for this "
                            "whole chunk: lit that way it needs much more memory to render. Import it with Render Area "
                            "on to have them")
        if values is not None and values.get("sky_missing"):
            ctx.report.note("the sky values no weather sets: %s; the sky's noon values are used"
                            % ", ".join(sorted(k[len("ww_sky_"):] for k in values["sky_missing"])))
        stars = time_data.get("stars") or {}
        maps = {stars.get("star_map")} | {w.get("star_map") for w in weathers}
        absent = sorted(p.rsplit("/", 1)[-1] for p in maps if p and p not in time_data["files"])
        if absent:
            ctx.report.warn("map", "the star maps' six-face strips not in the export: %s; the sky shows no stars at "
                                   "the hours that use them (Essentials > Shader assets writes the strips)" % ", ".join(absent))
        absent = sorted(p.rsplit("/", 1)[-1] for p in (stars.get("pictures") or {}).values()
                        if p not in time_data["files"])
        if absent:
            ctx.report.warn("map", "the star pictures not in the export: %s; the stars go without them"
                            % ", ".join(absent))
        if stars.get("missing"):
            ctx.report.warn("map", "the star materials not in the export: %s; the sky's stars keep their own values"
                            % ", ".join(stars["missing"]))
        presets = time_data.get("cloud_presets") or {}
        absent = sorted(k for k, v in presets.items() if v is None)
        if absent:
            ctx.report.warn("map", "the cloud presets not in the export: %s; the cloud layer draws nothing at the hours "
                                   "that use them" % ", ".join(absent))
        other = sorted(k for k, v in presets.items() if v and v.get("override_material"))
        if other:
            ctx.report.warn("map", "the cloud presets drawn with another material: %s; the cloud layer keeps the last "
                                   "preset at the hours that use them" % ", ".join(other))
        pictures = sorted({p.rsplit("/", 1)[-1] for v in presets.values() if v
                           for p in v["images"].values() if p and p not in time_data["files"]})
        if pictures:
            ctx.report.warn("map", "the cloud layer's pictures not in the export: %s; the cloud layer goes without them"
                                   % ", ".join(pictures))
        if values is not None and values["sun_color"] is None:
            ctx.report.warn("map", "the time of day's weather assets are not in the export: the sun keeps its colour")
        missing = sorted(p.rsplit("/", 1)[-1] for p, w in time_data["weathers"].items() if w.get("shadow") is None)
        if missing:
            ctx.report.warn("map", "the weathers not in the export: %s; their shadow edge colour is skipped"
                            % ", ".join(missing))
        guessed = ((values or {}).get("knee") or {}).get("guess") or ()
        if guessed:
            ctx.report.note("the shadow edge colour of %s is not in the weather data; the sun colour rule is used"
                            % ", ".join(sorted(p.rsplit("/", 1)[-1] for p in guessed)))
    else:
        ctx.report.note("the map has no time of day; the sun is left as it is")
        map_grading.setup(scene, ctx.report, export_root, "map")
    limit, scale = map_environment.apply_engine(scene, manifest, map_time.sun_lamp(scene, create=False),
                                                map_lods.DISTANCE_SCALE)
    if scale is not None:
        map_lods.apply(scene)
    if limit is not None or scale is not None:
        ctx.report.note("the game's PC default quality: sun shadow detail down to %s, levels of detail at %s of the "
                        "mesh's switch distances" % ("%.1f mm" % (limit * 1000) if limit else "the default",
                                                     "%.2f" % scale if scale else "1"))
    map_states.apply(scene)
    map_grass.apply(scene)                  # after the sun: the grass shadow setting may link it
    map_environment.apply_far_clip(scene, manifest)
    if left.get("sky"):
        ctx.report.note("the level's sky dome is not placed: the map world shows the sky")
    if left.get("hidden"):
        ctx.report.note("%d hidden placement(s) left out (the game does not draw them)" % left["hidden"])
    if ctx.counts_foliage:
        ctx.report.note("%d foliage instance(s) placed; the viewport keeps those near the camera and renders one in "
                        "%d (Map panel, Foliage)" % (ctx.counts_foliage, map_foliage.settings(scene, True)[2]))
    if left.get("far"):
        ctx.report.note("%d far-ring placement(s) are left for the far-ring import (Map panel, the chunk's globe "
                        "button)" % left["far"])
    for level in manifest.block("levels"):
        if isinstance(level, dict) and level.get("included") is False:
            ctx.report.note("level left out by the export: %s" % level.get("path"))
    restored = map_lean_cleanup.restore_scene()
    if restored:
        ctx.report.note("%d lean material copy(ies) from an earlier version replaced by their originals" % restored)
    folded = map_scene_materials.merge_duplicates()
    if folded:
        ctx.report.note("%d scene material(s) draw the same as another and use it" % folded)

    ctx.counts = {
        "Meshes": "%d imported, %d used" % (imported, len(used)),
        "Levels of detail": "%d lighter mesh(es) for %d mesh(es); %d mesh(es) leave out when small on screen"
                            % (sum(len(v) for v in ctx.lod_objects.values()),
                               sum(1 for v in ctx.lod_objects.values() if v),
                               sum(1 for v in lods.values() if v[3] > 0)),
        "Placements": "%d (%d foliage)" % (placed, ctx.counts_foliage),
        "Lights": ", ".join("%d %s" % (n, k.lower()) for k, n in sorted(lights.items())) or "none",
        "Moving": "%d floating mesh(es), %d flickering lamp(s), %d posed skeletal mesh(es)"
                  % (animated["floating"], animated["flicker"], animated["posed"]),
        "Effects": "%d placeholder(s), hidden%s" % (sum(effects.values()), "".join(
            "; %d %s effect(s) built as meshes" % (n, k) for k, n in sorted(ctx.effects_built.items()))),
        "Landscape": "%d component(s), %d hole quad(s)" % (landscape["components"], landscape["holes"]),
        "Same-looking materials": "%d folded into one" % folded,
        "Occluder": ("%(placements)d placements, %(polygons)d triangles, %(seconds).1f s" % ctx.occluder_counts)
                    if ctx.occluder_counts else "none",
        "Time": "%.1f s" % (time.perf_counter() - start),
    }
    if getattr(ctx, "light_print_counts", None) is not None:
        ctx.counts["Light prints"] = map_light_prints.bake.report_line(ctx.light_print_counts)
    message = "%s: %d placements of %d meshes, %d lights" % (ctx.place, placed,
                                                             sum(1 for i in ctx.mesh_objects if i >= 0),
                                                             sum(lights.values()))
    if views is not None:
        ctx.collection[map_area.OVERVIEW_TAG] = True
        ctx.counts["Render area"] = "%d placement(s) kept for the whole chunk" % views.counts["overview"]
    map_report.write(ctx)
    if views is not None and views.area is None:
        centre = map_area.chunk_centre(manifest)
        if centre is not None:
            map_area.make_box(scene, centre, float(getattr(scene, map_area.SIZE, 200.0)))
        message += ("; the overview only (landscape, water, landmarks): move or scale the box %s, then press "
                    "Fill Area" % map_area.BOX_NAME)
    elif views is not None:
        area_placed, area_message = yield from map_area.fill_steps(scene, ctx.collection, world_blend=world,
                                                                   context=context, export_root=export_root,
                                                                   on_step=on_step, manifest=manifest, views=views)
        message += "; " + area_message
        ctx.counts["Render area"] += "; %s" % area_message
    return ctx, message
