"""The scene effects of a map (window light beams, waterfalls, dust), built as plain meshes. Off by default.

A map export may carry a file beside the manifest, `<manifest name>_Effects.json`, listing each effect actor with the
meshes its effect draws, the materials those use and the actor's own values. With the switch on, each effect that
draws constant-size meshes gets those meshes, placed at the actor's place and sized by the actor's scale times the
effect's own mesh scale; the empty that marked the actor is then left out, so nothing is doubled. Effects the import
does not build (lightning, sprite-only effects, meshes whose size changes over time) are named in the report and keep
their hidden empties where the manifest lists them.

The looks are simple stand-ins made here, not the game's materials: one additive glow for beams and dust, one
translucent colour for waterfalls, tinted by the effect's colour values. They move nothing and read no pictures.

A mesh whose material chain ends in a master the add-on has built (`effects/masters/airwall.py`: the window light
beams) gets the real material instead: a copy of the master's template filled from the material instance chain and the
actor's own values, with its pictures read from the export. Other meshes keep the stand-in, but for a box of cards
(floating dust): `map_effect_cards` draws its small specks, or the effect is left out.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import json_read, prefs
from . import map_effect_cards, map_meshes, map_placeholders, map_space

USE = "ww_map_effects"              # the scene switch
FORMAT = "wuwa.map_effects"
VERSION = 1                          # the newest major version read
SUFFIX = "_Effects.json"
LABEL = "Effects"
KIND_TAG = "ww_map_effect_kind"

BEAM, WATERFALL, DUST = "beam", "waterfall", "dust"
OTHER = "other"
# The effect names (data asset or system) each kind is told by, lower case.
KINDS = ((BEAM, ("volumlight", "volumelight", "lightbeam")), (WATERFALL, ("waterfall",)), (DUST, ("dust",)))
SKIPPED_NAMES = ("lightning", "thunder")


class EffectsError(Exception):
    """The effects file cannot be read."""


def sidecar_path(manifest_path):
    """The effects file that goes with a manifest: same folder, `<manifest name>_Effects.json`."""
    path = Path(manifest_path)
    return path.with_name(path.stem + SUFFIX)


def read(path):
    """The effects file's rows, {actor: row}. Raises EffectsError when it is not an effects file of a version this
    reads."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise EffectsError("the effects file could not be read: %s" % error)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise EffectsError("%s is not an effects file" % Path(path).name)
    version = data.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise EffectsError("%s is a newer version (%s) than this add-on reads" % (Path(path).name, version))
    return {str(row.get("actor")): row for row in data.get("effects") or () if isinstance(row, dict)}


def kind_of(row):
    """beam / waterfall / dust, or OTHER, from the names of the effect's asset and system."""
    text = ("%s %s" % (row.get("data_asset") or "", row.get("system") or "")).lower()
    for name in SKIPPED_NAMES:
        if name in text:
            return OTHER
    for kind, words in KINDS:
        if any(word in text for word in words):
            return kind
    return OTHER


def mesh_jobs(row):
    """([(emitter name, renderer)] to build, reason for the rest): the enabled mesh renderers with a mesh file and a
    constant scale. The reason is "" when nothing is left out."""
    jobs, reasons = [], []
    for emitter in row.get("emitters") or ():
        if emitter.get("enabled") is False:
            continue
        for renderer in emitter.get("renderers") or ():
            if renderer.get("enabled") is False:
                continue
            if renderer.get("kind") != "mesh":
                reasons.append("sprites only" if not jobs else "a sprite renderer")
                continue
            scale = renderer.get("particle_scale")
            if not renderer.get("mesh_file"):
                reasons.append("a mesh without a file")
            elif not (isinstance(scale, (list, tuple)) and len(scale) == 3):
                reasons.append("a mesh whose size changes")
            else:
                jobs.append((str(emitter.get("name") or ""), renderer))
    return jobs, reasons[0] if reasons else ""


def _colour(row, key):
    """The effect's colour value `key` as (r, g, b, a), or None."""
    value = (row.get("parameters") or {}).get(key)
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(float(c) for c in value[:3]) + (float(value[3]) if len(value) > 3 else 1.0,)
    return None


def look_of(kind, emitter, row):
    """(look, colour) for a mesh: "glow" (additive) or "water" (translucent), and its colour with alpha."""
    if kind == WATERFALL:
        colour = _colour(row, "%s_Color" % emitter) or (0.2, 0.35, 0.5, 0.7)
        return "water", colour
    colour = _colour(row, "Color") or (1.0, 1.0, 1.0, 1.0)
    if kind == DUST:                 # a bright high-range tint: keep its hue at a small strength
        top = max(colour[:3]) or 1.0
        colour = tuple(c / top * 0.4 for c in colour[:3]) + (1.0,)
    return "glow", colour


# ------------------------------------------------------------------------------------------------ materials

def _material(name, look, colour):
    """A simple material by `look` and `colour`, shared by every mesh that asks for the same."""
    key = "%s %s" % (name, " ".join("%.3f" % c for c in colour))
    found = bpy.data.materials.get(key)
    if found is not None:
        return found
    material = bpy.data.materials.new(key)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    clear = nodes.new("ShaderNodeBsdfTransparent")
    emit = nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (colour[0], colour[1], colour[2], 1.0)
    emit.inputs["Strength"].default_value = 1.0
    if look == "glow":
        # Additive: the glow is added to what is behind; it fades toward the edges of the shape so a cylinder reads as
        # a soft beam, not a tube.
        weight = nodes.new("ShaderNodeLayerWeight")
        invert = nodes.new("ShaderNodeMath")
        invert.operation = "SUBTRACT"
        invert.inputs[0].default_value = 1.0
        links.new(weight.outputs["Facing"], invert.inputs[1])
        links.new(invert.outputs[0], emit.inputs["Strength"])
        add = nodes.new("ShaderNodeAddShader")
        links.new(clear.outputs[0], add.inputs[0])
        links.new(emit.outputs[0], add.inputs[1])
        links.new(add.outputs[0], out.inputs["Surface"])
    else:
        mix = nodes.new("ShaderNodeMixShader")
        mix.inputs["Fac"].default_value = min(max(colour[3], 0.0), 1.0)
        links.new(clear.outputs[0], mix.inputs[1])
        links.new(emit.outputs[0], mix.inputs[2])
        links.new(mix.outputs[0], out.inputs["Surface"])
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = False
    return material


# ------------------------------------------------------------------------------------------------ real materials

CATEGORY = "map"


def real_state(ctx):
    """What the real-material path shares across one import: a context for the effect material code (the scene, the
    report, the export, the shader file the templates come from), its plan, and the transforms files read."""
    state = getattr(ctx, "_real_effects", None)
    if state is None:
        helper = SimpleNamespace(scene=ctx.scene, report=ctx.report, export_root=Path(ctx.export_root),
                                 placer_root=Path(ctx.export_root), shader_blend=getattr(ctx, "world_blend", None) or prefs.shader_blend(),
                                 compendium_blend=prefs.compendium_blend(), armature=None,
                                 placer=SimpleNamespace(materials={}, templates={}, blueprint="", attachments=[],
                                                        cues=[]))
        state = ctx._real_effects = SimpleNamespace(helper=helper, transforms={}, objects=[], materials=[], built=0)
    return state


def transforms_of(state, row):
    """The system's transforms file for this actor's data asset, or None (read once)."""
    name = (row.get("files") or {}).get("transforms")
    if not name:
        return None
    if name not in state.transforms:
        data = json_read.load(Path(state.helper.export_root) / name)
        state.transforms[name] = data if isinstance(data, dict) and data.get("format") == "wuwa.niagara_transforms" else None
    return state.transforms[name]


def renderer_record(transforms, emitter_name, index):
    """The transforms file's `index`-th mesh renderer of the emitter called `emitter_name`, or None."""
    for emitter in (transforms or {}).get("emitters") or ():
        if emitter.get("name") == emitter_name:
            renderers = emitter.get("meshRenderers") or []
            return renderers[index] if index < len(renderers) else None
    return None


def mesh_index(row, emitter_name, renderer):
    """The place of `renderer` among the mesh renderers of its emitter, in file order."""
    for emitter in row.get("emitters") or ():
        if emitter.get("name") == emitter_name:
            meshes = [r for r in emitter.get("renderers") or () if r.get("kind") == "mesh"]
            return next((i for i, r in enumerate(meshes) if r is renderer), 0)
    return 0


def real_materials(ctx, row, actor, emitter, renderer, index, obj):
    """Give `obj` the real material of each of its slots when every material of the renderer is a master the add-on
    has built (the template is in the compendium, the system's transforms file has the renderer). Returns True when it
    did, False to leave the stand-in."""
    from ..effects import effect_materials, effect_sources
    from ..effects.masters import airwall
    from ..shading import heart
    packages = [effect_sources.norm(m) for m in renderer.get("materials") or ()]
    if not packages or not all(packages):
        return False
    state = real_state(ctx)
    helper, root = state.helper, Path(ctx.export_root)
    plan = helper.placer
    infos = []
    for package in packages:
        if package not in plan.materials:
            plan.materials[package] = effect_sources.material_info(root, package, ctx.report)
        infos.append(plan.materials[package])
    if not all(i.master and airwall.handles(i.master) and effect_sources.filled(i.status) and i.template
               for i in infos):
        return False
    transforms = transforms_of(state, row)
    record = renderer_record(transforms, emitter, index)
    if record is None:
        ctx.report.warn(CATEGORY, "%s: the system's transforms file has no renderer for %s; the stand-in is kept"
                        % (actor, emitter))
        return False
    for name in sorted({i.template for i in infos}):
        if name not in plan.templates:
            plan.templates[name] = heart.append_material(helper, name, CATEGORY,
                                                         "the beams keep the stand-in look")
    if any(plan.templates.get(i.template) is None for i in infos):
        return False
    parameters = row.get("parameters") or {}
    particle, extras, problems = airwall.placement_values(
        record, parameters, row.get("ambient_light_strength_override"), transforms.get("userDefaults"))
    where = "%s %s" % (actor.rsplit(":", 1)[-1], emitter)
    for name in airwall.missing_parameters(record, parameters):
        ctx.report.warn(CATEGORY, "[airwall_param_missing] %s: the placement gives no %s, so the system's own value "
                                  "stays" % (where, name))
    for line in problems:
        ctx.report.warn(CATEGORY, "[airwall_param_missing] %s: %s" % (where, line))
    made = []                   # kept only when every slot gets its copy: a stand-in replaces a partial set
    for slot, info in enumerate(infos):
        if slot >= len(obj.material_slots):
            break
        material = effect_materials.material_for(helper, info, obj, dict(particle, **extras),
                                                 label=where.replace(" ", "_"))
        if material is None:
            for _slot, left in made:
                if left.users == 0:
                    bpy.data.materials.remove(left)
            return False
        made.append((slot, material))
    for slot, material in made:
        obj.material_slots[slot].link = "OBJECT"
        obj.material_slots[slot].material = material
        state.materials.append(material)
    state.objects.append(obj)
    return True


# ------------------------------------------------------------------------------------------------ build

def wanted(ctx):
    """The effects file's rows for the effect actors the manifest (or the render area's share of it) lists, or None when the switch is off or
    there is no usable file (reported when the switch is on)."""
    from . import map_effect_sets
    if not (getattr(ctx.scene, USE, False) or getattr(ctx.scene, map_effect_sets.USE, False)):
        return None
    path = sidecar_path(ctx.manifest.path)
    if not path.is_file():
        ctx.report.note("Map Effects is on, but %s is not beside the manifest; no effects are built" % path.name)
        return None
    try:
        rows = read(path)
    except EffectsError as error:
        ctx.report.warn("map", str(error))
        return None
    present = {str(entry.get("actor")) for entry in ctx.manifest.block("effects") if isinstance(entry, dict)}
    return {actor: row for actor, row in rows.items() if actor in present}


def build(ctx):
    """Build the effects whose kind and meshes are handled. Returns {kind: effects built}; the actors built are in
    `ctx.effect_actors`, so the empties skip them."""
    from . import map_effect_sets
    rows = wanted(ctx)
    moving = map_effect_sets.build(ctx, rows) if rows else set()
    built, skipped, meshes, collection, real_built = {}, {}, {}, None, 0
    for actor, row in sorted((rows or {}).items()):
        if actor in ctx.known_ids or actor in moving or not getattr(ctx.scene, USE, False) \
                or not isinstance(row.get("world"), dict):
            continue
        kind = kind_of(row)
        jobs, reason = mesh_jobs(row)
        if kind == OTHER or not jobs:
            name = (row.get("data_asset") or row.get("system") or actor).rsplit("/", 1)[-1]
            skipped.setdefault((name, reason or ("not a beam, waterfall or dust effect" if kind == OTHER
                                                 else "no mesh to draw")), []).append(actor)
            continue
        location, rotation, scale = map_space.transform(row["world"])
        made = 0
        for emitter, renderer in jobs:
            path = Path(ctx.export_root) / renderer["mesh_file"]
            if not path.is_file():
                ctx.report.warn("map", "the mesh %s of an effect is not in the export" % path.name)
                continue
            mesh = meshes.get(path)
            if mesh is None and path not in meshes:
                mesh = meshes[path] = map_meshes._import_mesh(ctx, path, path.stem)
            if mesh is None:
                continue
            cards = None
            if map_effect_cards.handles(renderer):
                cards, why = map_effect_cards.build(ctx, real_state(ctx), row, actor, emitter, renderer,
                                                    mesh_index(row, emitter, renderer), mesh, path)
                if cards is None:
                    name = (row.get("data_asset") or row.get("system") or actor).rsplit("/", 1)[-1]
                    skipped.setdefault((name, why), []).append(actor)
                    continue
            if collection is None:
                collection = bpy.data.collections.new("%s %s" % (ctx.place, LABEL))
                ctx.collection.children.link(collection)
            obj = cards or bpy.data.objects.new("%s %s" % (actor.rsplit(":", 1)[-1], emitter), mesh)
            obj.location = location
            obj.rotation_mode = "QUATERNION"
            obj.rotation_quaternion = rotation
            # The cards carry their own size.
            obj.scale = tuple(scale) if cards else tuple(scale[i] * float(renderer["particle_scale"][i]) for i in range(3))
            real = cards or real_materials(ctx, row, actor, emitter, renderer, mesh_index(row, emitter, renderer), obj)
            if real:
                real_built += 1
            else:
                look, colour = look_of(kind, emitter, row)
                material = _material("Map Effect %s" % ("Glow" if look == "glow" else "Water"), look, colour)
                for slot in range(max(len(mesh.materials), 1)):
                    if slot >= len(obj.material_slots):
                        break
                    obj.material_slots[slot].link = "OBJECT"
                    obj.material_slots[slot].material = material
            obj.visible_shadow = False
            obj[map_placeholders.ACTOR_TAG] = actor
            obj[map_placeholders.SOURCE] = row.get("data_asset") or row.get("system") or ""
            obj[KIND_TAG] = kind
            collection.objects.link(obj)
            made += 1
        if made:
            ctx.effect_actors.add(actor)
            ctx.placed_ids.append(actor)
            built[kind] = built.get(kind, 0) + 1
    for mesh in meshes.values():
        if mesh is not None and mesh.users == 0:                      # the box the cards were copied from
            bpy.data.meshes.remove(mesh)
    if real_built:
        from ..effects.masters import airwall
        state = real_state(ctx)
        airwall.vertex_fog(state.helper, state.objects, state.materials)
        ctx.report.note("%d effect mesh(es) got the game's material (the master's template filled from the material "
                        "instance and the actor's own values), not the stand-in" % real_built)
    if built:
        ctx.report.note("%s built as plain meshes in the %s collection, with simple stand-in looks (a soft additive glow, a "
                        "translucent colour), not the game's materials; their empties, if the manifest has them, are left out"
                        % (", ".join("%d %s effect(s)" % (n, k) for k, n in sorted(built.items())), LABEL))
    for (name, reason), actors in sorted(skipped.items()):
        ctx.report.note("%d effect(s) of %s not built (%s)" % (len(actors), name, reason))
    return built


def register():
    from . import map_effect_sets
    map_effect_sets.register()
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Map Effects", default=False,
        description="At import, build the map's scene effects (window light beams, waterfalls, dust) as plain meshes "
                    "with simple stand-in looks, from the effects file beside the manifest. Off: the effects stay "
                    "hidden empties. Blender-side control"))


def unregister():
    from . import map_effect_sets
    map_effect_sets.unregister()
    if hasattr(bpy.types.Scene, USE):
        delattr(bpy.types.Scene, USE)
