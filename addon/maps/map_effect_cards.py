"""Card particles of a scene effect (floating dust), drawn as one still object per mesh renderer.

The mesh of such an effect is a box of large square cards. The game's shader turns each card to the camera, shrinks it to
the particle's size and hides most of them, so the plain mesh would show as big floating squares. Here the copies of the
mesh that are alive at one moment, as the system's file lists them, are joined into one mesh. Each copy keeps its own
place, turn, size and density as point values, and the compendium's `GN_ES_BatchBillboard` turns and sizes the cards from
them. The material is a copy of the master's template filled from the material instance chain, with the effect's colour.

The placement's own values (density, particle size, colour, the size of the box) scale what the file lists for the
system's values. The dust stands still. Without the particle list, the master's template or the group, nothing is built and
the reason is returned: these meshes never get a stand-in look.
"""

from pathlib import Path

import bpy
import numpy as np

CATEGORY = "map"
CM = 0.01
USER = "User."
DENSITY, SIZE, COLOUR, BOX = "Density", "Particle_size", "Color", "Spawn_location"


def handles(renderer):
    """True for a mesh renderer whose mesh is a box of cards."""
    from ..effects.masters import batch_mp
    return batch_mp.under_folder(renderer.get("mesh") or renderer.get("mesh_file"))


# ------------------------------------------------------------------------------------------------ the particles

def alive(listed):
    """[(particle, its age from 0 to 1)] of the listed particles that live at the last listed spawn time."""
    moment = max((float(p["spawnTime"]) for p in listed), default=0.0)
    found = []
    for particle in listed:
        age, life = moment - float(particle["spawnTime"]), float(particle["lifetime"])
        if life > 0.0 and 0.0 <= age < life:
            found.append((particle, age / life))
    return found


def at_age(channel, age):
    """The channel's value at `age`: the file lists it at evenly spaced ages from 0 to 1."""
    rows = np.asarray(channel["values"], np.float64)
    place = np.linspace(0.0, 1.0, len(rows))
    return np.array([np.interp(age, place, rows[:, i]) for i in range(rows.shape[1])])


def _ratios(parameters, defaults, name, count):
    """What the placement's value of `name` is times the system's own, per component; 1 where either is missing."""
    placed = parameters.get(name)
    if placed is None:
        return np.ones(count)
    placed = list(placed) if isinstance(placed, (list, tuple)) else [placed] * count
    suffixes = [""] * count if count == 1 or USER + name in defaults else \
        ["." + c for c in ("rgba" if name == COLOUR else "xyzw")]
    out = []
    for i in range(count):
        own = defaults.get(USER + name + suffixes[i])
        out.append(float(placed[i]) / float(own) if own else 1.0)
    return np.array(out)


def copies(emitter, export, parameters, defaults):
    """The mesh copies to draw: {channel: array, one row per copy}, or None when the file lists none. Places are
    in centimetres in the game's axes, turns as x, y, z, w."""
    listed = (emitter.get("particles") or {}).get("list") or []
    density, size = _ratios(parameters, defaults, DENSITY, 1)[0], _ratios(parameters, defaults, SIZE, 1)[0]
    colour, box = _ratios(parameters, defaults, COLOUR, 3), _ratios(parameters, defaults, BOX, 3)
    rows = {"position": [], "turn": [], "scale": [], "dynamic2": [], "dynamic3": [], "color": []}
    for particle, age in alive(listed):
        channels = (particle.get("renderers") or {}).get(str(export))
        if not channels or any(k not in channels for k in ("position", "dynamic2", "dynamic3")):
            continue
        start = np.asarray(channels["position"]["spawn"], np.float64)
        drift = at_age(channels["position"], age) - start
        rows["position"].append(start * box + drift)                  # the box is the placement's, the drift the file's
        rows["turn"].append(at_age(channels["meshOrientation"], age) if "meshOrientation" in channels else (0, 0, 0, 1))
        rows["scale"].append(at_age(channels["scale"], age) if "scale" in channels else (1, 1, 1))
        seed = at_age(channels["dynamic2"], age)                      # seed, share of the cards shown, turn
        rows["dynamic2"].append(seed * (1.0, density, 1.0, 1.0))
        spread = at_age(channels["dynamic3"], age)                    # card size in x and y, spread in the plane and up
        rows["dynamic3"].append(spread * (size, size, 1.0, 1.0))
        tint = at_age(channels["color"], age) if "color" in channels else np.ones(4)
        rows["color"].append(np.append(tint[:3] * colour, tint[3]))
    return {k: np.asarray(v, np.float64) for k, v in rows.items()} if rows["position"] else None


# ------------------------------------------------------------------------------------------------ the object

def joined(source, name, found):
    """One mesh with a copy of `source` per row of `found`, each copy's values on its points."""
    count, points, corners = len(found["position"]), len(source.vertices), len(source.loops)
    place = np.empty(points * 3, np.float32)
    source.vertices.foreach_get("co", place)
    faces = [[v + points * c for v in p.vertices] for c in range(count) for p in source.polygons]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(np.tile(place.reshape(-1, 3), (count, 1)).tolist(), [], faces)
    for layer in source.uv_layers:
        uv = np.empty(corners * 2, np.float32)
        layer.uv.foreach_get("vector", uv)
        mesh.uv_layers.new(name=layer.name, do_init=False).uv.foreach_set("vector", np.tile(uv, count))
    for layer in source.color_attributes:
        values = np.empty(len(layer.data) * 4, np.float32)
        layer.data.foreach_get("color", values)
        mesh.color_attributes.new(layer.name, layer.data_type, layer.domain).data.foreach_set("color", np.tile(values, count))
    metres = found["position"] * (CM, -CM, CM)
    for key, kind, field, values in (
            ("ww_ParticlePosition", "FLOAT_VECTOR", "vector", metres), ("ww_ParticleScale", "FLOAT_VECTOR", "vector", found["scale"]),
            ("ww_MeshOrientation", "FLOAT_COLOR", "color", found["turn"]),
            ("ww_DynParam2", "FLOAT_COLOR", "color", found["dynamic2"]), ("ww_DynParam3", "FLOAT_COLOR", "color", found["dynamic3"])):
        mesh.attributes.new(key, kind, "POINT").data.foreach_set(
            field, np.repeat(values, points, axis=0).astype(np.float32).ravel())
    mesh.materials.append(None)
    mesh.update()
    return mesh


def _material_info(state, ctx, package):
    from ..effects import effect_sources
    known = state.helper.placer.materials
    if package not in known:
        known[package] = effect_sources.material_info(Path(ctx.export_root), package, ctx.report)
    return known[package]


def _group_inputs(helper, obj, tree, info):
    """The card group on the object, last in its stack, with the material chain's values."""
    from ..core import modifiers
    from ..effects.masters import batch_mp
    values, switches = batch_mp.chain_values(info)
    values.update({"UseBatch": True, "UV0 Attr": batch_mp.UV0, "VCol Attr": batch_mp.VERTEX_COLOUR, "Unit Scale": CM,
                   "Velocity": (0.0, 0.0, 1.0), "MaterialRandom": batch_mp.MATERIAL_RANDOM, "Use Camera Override": False,
                   batch_mp.CAMERA_SWITCH: bool(switches.get(batch_mp.CAMERA_SWITCH))})
    modifier = obj.modifiers.new(batch_mp.GROUP, "NODES")
    modifier.node_group = tree
    known = modifiers.input_identifiers(tree)
    lost = [n for n, v in values.items() if n not in known or not modifiers.set_input(modifier, known[n], v)]
    if lost:
        helper.report.warn(CATEGORY, "%s has no %s" % (batch_mp.GROUP, ", ".join(sorted(lost))))


def build(ctx, state, row, actor, emitter_name, renderer, index, source, path):
    """(the object, "") for one mesh renderer of the effect in `row`, or (None, why not). `source`: its imported mesh,
    read from `path`; `state`: what the effects share across one import."""
    from ..effects import effect_materials, effect_sources, niagara_values
    from ..effects.masters import batch_mp
    from ..shading import heart
    from . import map_effects
    helper = state.helper
    packages = [effect_sources.norm(m) for m in renderer.get("materials") or ()]
    info = _material_info(state, ctx, packages[0]) if packages and packages[0] else None
    if info is None or not batch_mp.handles(info.master) or not effect_sources.filled(info.status) or not info.template:
        return None, "its card material is not recreated yet"
    transforms = map_effects.transforms_of(state, row)
    record = map_effects.renderer_record(transforms, emitter_name, index)
    emitter = next((e for e in (transforms or {}).get("emitters") or () if e.get("name") == emitter_name), None)
    found = copies(emitter, record.get("export"), row.get("parameters") or {}, transforms.get("userDefaults") or {}) \
        if record else None
    if found is None:
        return None, "the system's file lists no particles"
    templates = helper.placer.templates
    if info.template not in templates:
        templates[info.template] = heart.append_material(helper, info.template, CATEGORY, "the dust is left out")
    tree = batch_mp.group(helper)
    if templates.get(info.template) is None or tree is None:
        return None, "the compendium file lacks its material or its card group"
    where = "%s %s" % (actor.rsplit(":", 1)[-1], emitter_name)
    probe = bpy.data.objects.new("Cards", source)
    batch_mp.col0_exact(helper, probe, path, where)                   # each card's random number, exact
    obj = bpy.data.objects.new(where, joined(source, "%s Cards" % where, found))
    bpy.data.objects.remove(probe)
    colour = found["color"].mean(axis=0)
    material = effect_materials.material_for(
        helper, info, obj, {niagara_values.PARTICLE_COLOR: tuple(float(c) for c in colour[:3]) + (1.0,),
                            niagara_values.PARTICLE_ALPHA: float(colour[3])}, label=where.replace(" ", "_"))
    if material is None:
        mesh = obj.data
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)
        return None, "its material could not be made"
    obj.data.materials[0] = material
    _group_inputs(helper, obj, tree, info)
    return obj, ""
