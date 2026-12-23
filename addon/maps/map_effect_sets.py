"""Moving scene effects of a map: the fountain and waterfall meshes drawn by the particle spawner.

With the switch `ww_map_effects_moving` on, each effect actor whose mesh emitters the converter
(`effects/scene_spawn.py`) accepts gets one pivot at the actor's place (location, rotation, scale from the manifest) and,
under it, one spawner per accepted mesh renderer: the same `GN_ParticleSpawn` object the character effects use, with the
inputs read from the system's file and the master's material filled from the material instance chain. The effect then
plays on a loop; a renderer the converter refuses is named in the report with the reason and, when the plain-mesh
switch is on, still gets its plain mesh. Off (the default): nothing here runs.

The spawner objects are children of the actor's pivot, as the buff streams are children of theirs. An actor is
"done" when at least one of its renderers was built; the plain-mesh route then skips that actor's meshes so nothing is
doubled.
"""

from pathlib import Path

import bpy
from mathutils import Matrix

from . import map_space

USE = "ww_map_effects_moving"
CATEGORY = "map"
LABEL = "Effects (moving)"
TAG = "ww_map_effect_set"


def _emitter_records(transforms):
    return {e.get("name"): e for e in (transforms or {}).get("emitters") or ()}


def plan(row, transforms):
    """([(emitter name, renderer index, result)], [(emitter name, renderer index, reason)]) for one actor's row: every
    enabled mesh renderer the file lists, converted or refused with its reason."""
    from ..effects import scene_spawn
    records = _emitter_records(transforms)
    built, refused = [], []
    for emitter in row.get("emitters") or ():
        if emitter.get("enabled") is False:
            continue
        name = str(emitter.get("name") or "")
        record = records.get(name)
        if record is None:
            refused.append((name, 0, "the system's file has no emitter of that name"))
            continue
        for index in range(len(record.get("meshRenderers") or ())):
            try:
                result = scene_spawn.convert(record, index)
                turned = any(abs(a - b) > 1e-6 for a, b in zip(result["orientation"], (1.0, 0.0, 0.0, 0.0)))
                if turned and any(abs(v) > 1e-9 for v in result["inputs"]["Shape Offset"]):
                    raise scene_spawn.Refused("the mesh is turned and the particle starts off the centre (not converted)")
                built.append((name, index, result))
            except scene_spawn.Refused as error:
                refused.append((name, index, str(error)))
    return built, refused


def _mesh_package(renderer):
    from ..effects import effect_sources
    return effect_sources.norm(renderer.get("mesh") or "")


def _step(ctx_state, row, transforms, record, index, result):
    """The marked step `particle_spawn.build` reads for one converted renderer, or (None, reason)."""
    from ..effects import effect_sources, row_engine
    renderer = record["meshRenderers"][index]
    packages = [effect_sources.norm(m) for m in renderer.get("overrideMaterials") or ()]
    packages = [p for p in packages if p]
    if not packages:
        return None, "the renderer lists no material"
    helper = ctx_state.helper
    plan_ = helper.placer
    infos = []
    for package in packages:
        if package not in plan_.materials:
            plan_.materials[package] = effect_sources.material_info(Path(helper.export_root), package, helper.report)
        infos.append(plan_.materials[package])
    if len({i.master for i in infos}) != 1:
        return None, "the slots use more than one master"
    info = infos[0]
    if not (info.master and effect_sources.filled(info.status) and info.template):
        return None, "the master %s has no filled template (%s)" % (info.master, info.status)
    mesh = _mesh_package(renderer)
    if not mesh:
        return None, "the renderer's mesh is not named in the file"
    found = {"emitter": record["name"], "particle_mesh": "renderer", "inputs": dict(result["inputs"]),
             "curve_table": result["curve_table"] or [], "kind": "mesh"}
    step = {"spawner": found, "kind": row_engine.MESH,
            "item": {"mesh": mesh, "materials": packages, "export": renderer.get("export")},
            "particle": {"material": packages[0], "record": renderer},
            "system": row.get("system")}
    return step, ""


def build(ctx, rows):
    """Build the moving effects of the actors in `rows`. Returns the set of actor ids built."""
    from ..effects import particle_spawn
    from ..shading import heart
    from . import map_effects
    done = set()
    if not getattr(ctx.scene, USE, False):
        return done
    state = map_effects.real_state(ctx)
    collection = None
    refused_report = {}
    for actor, row in sorted((rows or {}).items()):
        if actor in ctx.known_ids or not isinstance(row.get("world"), dict):
            continue
        transforms = map_effects.transforms_of(state, row)
        if transforms is None:
            continue
        built, refused = plan(row, transforms)
        for emitter, index, reason in refused:
            refused_report.setdefault((str(row.get("system") or "").rsplit("/", 1)[-1], emitter, reason), []).append(actor)
        if not built:
            continue
        records = _emitter_records(transforms)
        missing = particle_spawn.missing_groups(state.helper)
        if missing:
            ctx.report.warn(CATEGORY, "moving effects: the compendium lacks %s; the plain route is kept"
                            % ", ".join(sorted(missing)))
            return done
        location, rotation, scale = map_space.transform(row["world"])
        pivot = None
        for emitter, index, result in built:
            record = records[emitter]
            step, reason = _step(state, row, transforms, record, index, result)
            if step is None:
                refused_report.setdefault((str(row.get("system") or "").rsplit("/", 1)[-1], emitter, reason), []).append(actor)
                continue
            template = step["particle"] and state.helper.placer.materials[step["particle"]["material"]].template
            if template not in state.helper.placer.templates:
                state.helper.placer.templates[template] = heart.append_material(
                    state.helper, template, CATEGORY, "the moving effects keep the plain meshes")
            if state.helper.placer.templates.get(template) is None:
                refused_report.setdefault((str(row.get("system") or "").rsplit("/", 1)[-1], emitter,
                                           "the master's template is not in the compendium"), []).append(actor)
                continue
            if collection is None:
                collection = bpy.data.collections.new("%s %s" % (ctx.place, LABEL))
                ctx.collection.children.link(collection)
            stem = actor.rsplit(":", 1)[-1]
            made = particle_spawn.build(state.helper, step, collection, stem, "")
            if made is None:
                refused_report.setdefault((str(row.get("system") or "").rsplit("/", 1)[-1], emitter,
                                           "the spawner could not be built (see the report)"), []).append(actor)
                continue
            spawner, _spawners, objects = made
            if pivot is None:
                pivot = bpy.data.objects.new("%s_Pivot" % stem, None)
                pivot.empty_display_type = "PLAIN_AXES"
                pivot.location = location
                pivot.rotation_mode = "QUATERNION"
                pivot.rotation_quaternion = rotation
                pivot.scale = scale
                pivot[map_effects.map_placeholders.ACTOR_TAG] = actor
                pivot[TAG] = True
                collection.objects.link(pivot)
            for obj in objects:
                if obj.parent is None:
                    obj.parent = pivot
                    obj.matrix_parent_inverse = Matrix.Identity(4)
            spawner[TAG] = True
            spawner[particle_spawn.LOOP_PROPERTY] = float(result["inputs"]["Loop Duration"])
            # A constant turn of the mesh goes on the spawner (its particles share it); a start offset would turn
            # with it, so the plan refuses that pair (`plan`).
            spawner.rotation_mode = "QUATERNION"
            spawner.rotation_quaternion = tuple(result["orientation"])
            particle_spawn.sync_clock(spawner, ctx.scene)
        if pivot is not None:
            done.add(actor)
            ctx.effect_actors.add(actor)
            ctx.placed_ids.append(actor)
    for (system, emitter, reason), actors in sorted(refused_report.items()):
        ctx.report.note("%d effect(s) of %s: emitter %s not built as moving (%s)" % (len(actors), system, emitter, reason))
    if done:
        ctx.report.note("%d effect actor(s) built as moving effects (the particle spawner, one pivot each)" % len(done))
    return done


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Moving Map Effects", default=False,
        description="At import, build the map's fountains and waterfalls as moving effects drawn by the particle "
                    "spawner, from the effects file beside the manifest. Off: the effects stay as the Map Effects "
                    "switch sets them. Blender-side control"))


def unregister():
    if hasattr(bpy.types.Scene, USE):
        delattr(bpy.types.Scene, USE)
