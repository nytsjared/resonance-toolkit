"""Grass wind: the geometry stage of the grass masters whose row has a `map.wind` block.

A grass list whose material's master has such a row gets point objects of its own, one per material instance (its
values come from that instance: the list's first slot that routes to such a row). After the map instancer each gets
the row's `stack`: every group but the last is always on (it stores what the grass material reads per instance); the
last is the wind, which moves the grass near the camera and is shown only while the scene's Grass Wind switch is on
(Foliage panel, off by default). Its inputs: the group's defaults, the instance's values by name (or the block's
`renames`), the block's `force` values, its pictures (`images` {input: texture parameter}) from the user's export, the
scene's `WW_FoliageScene`, Use Near Only on and Near Radius from the scene's Grass Wind Near Radius. A block whose
`force` gives its own Near Radius keeps that share of the scene's radius (15 m of the default 30 m: half of any).

Bush masters use the same stage on their foliage lists. Two more keys of the block:
* `law_defaults` [{"on": switch, "values": {input: value}}]: a value the instance and its parents do not set comes from
  the first entry whose switch is on, instead of the master's own default (the game compiles other defaults for them);
* `skip_when` [switch] / `skip_unless_any` [switch]: no wind stage for an instance with any `skip_when` switch on, or
  with none of the `skip_unless_any` switches on (it does not move in the game);
* `variants` [{"when_any": [switch], ...}]: the first variant with one of its switches on gives this instance's stage
  (its keys over the block's); an instance matching none gets no stage;
* `float_images` {input: "only" | "preferred"}: the picture is the float EXR beside the texture package; "only" leaves
  the input empty without one (an 8-bit copy would give wrong values), "preferred" falls back to the usual picture;
* `fixed_images` {input: texture package}: a picture the master fixes (engine content), from the user's export;
* `standin_images` [input]: when the export has no picture for one of these inputs (no PNG or EXR, and no DDS
  Blender can read), a computed noise picture of the same statistics takes its place (one per scene, packed into the
  file). A DDS the export holds instead of a PNG is read as it is (not colour).
* `derived` {input: law}: an input set from a small formula of the instance's values (`map_laws`); a law whose names
  the instance lacks leaves the input as filled;
* `far_leans` {"inputs": [level 1, 2, 3 input], "switch", "value"}: each lighter level's input is that level's own
  instance's value while its switch is on, else 0 (0 for a level the list does not have);
* `instancer_inputs` {input: value}: written on the list's map instancer modifiers that have the input.
"""

from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

from ..core import json_read, modifiers, prefs
from . import map_files, map_laws, map_materials, map_meshes, map_scene_materials as scene_materials

TAG = "ww_map_grass_wind"               # on a point object: the instance package its wind values come from
USE = "ww_map_grass_wind_on"            # the scene's switch
NEAR = "ww_map_grass_wind_near"         # the scene's near radius, metres
FOLIAGE_SCENE_INPUT = "Foliage Scene"
NEAR_ONLY_INPUT, NEAR_INPUT = "Use Near Only", "Near Radius"
DEFAULT_NEAR = 30.0
NEAR_SHARE_TAG = "ww_map_grass_wind_near_share"  # on a wind point object: its near radius over the scene default


def rows_of(ctx):
    """{master package: row} for the routed rows with a wind stage (the scene material step's table)."""
    table = getattr(ctx, "row_table", None)
    if table is None:
        table = scene_materials.rows()
    return {master: row for master, (_name, row) in table.items() if isinstance(row["map"].get("wind"), dict)}


def source_of(entry, mesh_entry, materials, export_root, cache, wind_rows):
    """The package of the list's first slot material whose master has a wind stage, or ""."""
    for package in map_materials.slot_packages(entry, mesh_entry, materials):
        if not package:
            continue
        master = scene_materials.master_of(package, export_root, cache)
        if master in wind_rows:
            return json_read.clean_texture_path(package)
    return ""


def wind_objects(scene):
    return [o for o in scene.objects if o.type == "MESH" and o.get(TAG)]


def _foliage_scene(ctx):
    """The scene's `WW_FoliageScene` (made from the compendium the first time), or None."""
    from ..effects import foliage_scene
    helper = SimpleNamespace(scene=ctx.scene, report=ctx.report, shader_blend=ctx.world_blend,
                             compendium_blend=prefs.compendium_blend(), armature=None)
    return foliage_scene.scene_object(helper)


def law_values(block, values):
    """{value name: value} from the block's `law_defaults`: per name, the first entry whose switch is on."""
    found = {}
    for law in block.get("law_defaults") or ():
        if values.switches.get(law.get("on")):
            for name, value in (law.get("values") or {}).items():
                found.setdefault(name, value)
    return found


def block_for(row, values):
    """The row's wind block for this instance (its variant merged in), or None when it gets no wind stage."""
    block = row["map"].get("wind")
    if not isinstance(block, dict):
        return None
    variants = block.get("variants")
    if variants:
        chosen = next((v for v in variants if any(values.switches.get(s) for s in v.get("when_any") or ())), None)
        if chosen is None:
            return None
        block = dict({k: v for k, v in block.items() if k != "variants"}, **chosen)
    return None if skipped(block, values) else block


def stack_names(row):
    """Every group a row's wind stage can use (its variants' included)."""
    block = row["map"].get("wind") or {}
    names = set(block.get("stack") or ())
    for variant in block.get("variants") or ():
        names.update(variant.get("stack") or ())
    return names


def _float_picture(ctx, texture, fallback):
    """The float EXR beside a texture package (not colour, its alpha kept apart); without one, the usual picture
    when `fallback`, else None."""
    clean = json_read.clean_texture_path(texture)
    path = ctx.export_root / (clean + ".exr")
    if path.is_file():
        image = bpy.data.images.load(str(path), check_existing=True)
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        return image
    return scene_materials.picture(ctx.manifest, ctx.export_root, clean, False) if fallback else None


def dds_picture(export_root, texture):
    """The DDS beside a texture package, read by Blender as it is (not colour), or None when there is none or Blender
    cannot decode it."""
    path = Path(export_root) / (json_read.clean_texture_path(texture) + ".dds")
    if not path.is_file():
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    if min(image.size) == 0:                                # reading the size loads it: 0 when not decoded
        bpy.data.images.remove(image)
        return None
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    return image


# Computed noise pictures for wind inputs the export has no picture for: (image name, size, per channel r and g
# (seed, mean, deviation, spectrum width)). Tileable, matched to the game pictures' mean, spread and grain.
STANDINS = {
    "Wind Force Tex": ("WW_WindForceStandin", 256, ((3601, 0.534, 0.124, 3.05), (3602, 0.478, 0.158, 4.5))),
    "T_WindVectorNoise": ("WW_WindVectorNoiseStandin", 256, ((3603, 0.502, 0.205, 2.66), (3604, 0.493, 0.201, 2.85))),
}


def _noise(n, seed, mean, std, sigma):
    """One tileable noise channel: a random spectrum on the whole-number frequencies with a Gaussian falloff, made
    zero mean and unit spread, then `mean` + `std` x the field, clipped to 0..1."""
    rng = np.random.default_rng(seed)
    k = np.fft.fftfreq(n) * n
    kx, ky = np.meshgrid(k, k)
    spectrum = np.exp(-(kx ** 2 + ky ** 2) / (2.0 * sigma ** 2)) * (
        rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n)))
    spectrum[0, 0] = 0.0
    field = np.real(np.fft.ifft2(spectrum))
    field = (field - field.mean()) / field.std()
    return np.clip(mean + std * field, 0.0, 1.0)


def standin_picture(name):
    """The computed picture for wind input `name` (made once per file), or None when there is none for it."""
    if name not in STANDINS:
        return None
    image_name, n, channels = STANDINS[name]
    image = bpy.data.images.get(image_name)
    if image is not None:
        return image
    pixels = np.ones((n, n, 4))
    for c, args in enumerate(channels):
        pixels[..., c] = _noise(n, *args)
    image = bpy.data.images.new(image_name, n, n, alpha=True, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    image.pixels.foreach_set(pixels[::-1].astype(np.float32).ravel())
    image.file_format = "OPEN_EXR"
    image.pack()
    return image


def level_packages(ctx, obj, master, cache):
    """The instance package of each lighter level (1, 2, 3) of the point object's mesh whose master is `master`,
    None for a level it does not have. Read from the manifest's slots of the mesh, else the level's materials."""
    found = [None, None, None]
    meshes = None
    for modifier in obj.modifiers:
        if modifier.type == "NODES" and modifier.node_group is not None:
            ids = modifiers.input_identifiers(modifier.node_group)
            if "Meshes" in ids:
                meshes = modifiers.get_input(modifier, ids["Meshes"])
                break
    attributes = obj.data.attributes
    if meshes is None or "mesh_index" not in attributes or not len(obj.data.vertices):
        return found
    count = len(obj.data.vertices)
    index = np.empty(count, dtype=np.int32)
    attributes["mesh_index"].data.foreach_get("value", index)
    first = int(index.min())
    levels = 1
    if "lod_count" in attributes:
        counts = np.empty(count, dtype=np.int32)
        attributes["lod_count"].data.foreach_get("value", counts)
        levels = int(counts[index == first].max())
    ordered = map_meshes.natural_sorted(meshes.objects)
    listed_of = _manifest_slots(ctx)
    for level in range(1, min(levels, 4)):
        if first + level >= len(ordered):
            break
        level_obj = ordered[first + level]
        source = bpy.data.objects.get(level_obj.get("ww_map_look_source", "")) or level_obj
        listed = listed_of.get(source.name)
        candidates = []
        if listed:
            candidates = [listed[own].get("material") for own in map_materials.slot_order(source.data, listed)
                          if own is not None]
        candidates += [slot.material.get(scene_materials.TAG) for slot in level_obj.material_slots
                       if slot.material is not None]
        found[level - 1] = next((p for p in candidates if p and
                                 scene_materials.master_of(p, ctx.export_root, cache) == master), None)
    return found


def _manifest_slots(ctx):
    """{mesh object name: the manifest's slots of its mesh}, the levels of detail included."""
    found = getattr(ctx, "_wind_manifest_slots", None)
    if found is None:
        found = {}
        objects = getattr(ctx, "mesh_objects", None) or {}
        meshes = ctx.manifest.block("meshes") if objects else []
        for index, obj in objects.items():
            if not 0 <= index < len(meshes):
                continue
            slots = meshes[index].get("slots") or []
            for level in [obj] + list((getattr(ctx, "lod_objects", None) or {}).get(index, ())):
                found[level.name] = slots
        ctx._wind_manifest_slots = found
    return found


def _fill_leans(ctx, modifier, leans, packages, row):
    ids = modifiers.input_identifiers(modifier.node_group)
    for name, package in zip(leans.get("inputs") or (), packages):
        if name not in ids:
            continue
        value = 0.0
        if package:
            level_values = scene_materials.values_of(package, ctx.export_root, row)
            if level_values.switches.get(leans.get("switch")):
                value = float(level_values.scalars.get(leans.get("value"), 0.0))
        modifiers.set_input(modifier, ids[name], value)


def _instancer_inputs(obj, inputs, stage):
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None or modifier in stage:
            continue
        ids = modifiers.input_identifiers(modifier.node_group)
        for name, value in inputs.items():
            if name in ids:
                modifiers.set_input(modifier, ids[name], value)


def skipped(block, values):
    """True when the block's `skip_when` / `skip_unless_any` leave this instance without a wind stage."""
    if any(values.switches.get(name) for name in block.get("skip_when") or ()):
        return True
    unless = block.get("skip_unless_any") or ()
    return bool(unless) and not any(values.switches.get(name) for name in unless)


def _fill(ctx, modifier, block, values, foliage):
    group = modifier.node_group
    ids = modifiers.input_identifiers(group)
    renames = block.get("renames") or {}
    images = block.get("images") or {}
    floats = block.get("float_images") or {}
    fixed = block.get("fixed_images") or {}
    standins = set(block.get("standin_images") or ())
    own = getattr(values, "own_scalars", frozenset())
    law = law_values(block, values)
    missing = []
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" or item.name not in ids:
            continue
        name, kind = item.name, item.socket_type
        if name in fixed:
            image = scene_materials.picture(ctx.manifest, ctx.export_root, fixed[name], False)
            if image is None:
                missing.append((name, fixed[name]))
            else:
                modifiers.set_input(modifier, ids[name], image)
            continue
        if name in images:
            texture = values.textures.get(images[name])
            if texture and name in floats:
                image = _float_picture(ctx, texture, floats[name] == "preferred")
            else:
                image = scene_materials.picture(ctx.manifest, ctx.export_root, json_read.clean_texture_path(texture),
                                                False) if texture else None
            if image is None and texture and name in standins:
                image = dds_picture(ctx.export_root, texture)
            if image is None and name in standins:
                image = standin_picture(name)
            if image is None:
                missing.append((name, json_read.clean_texture_path(texture) if texture else None))
            else:
                modifiers.set_input(modifier, ids[name], image)
            continue
        if not hasattr(item, "default_value") or kind in ("NodeSocketObject", "NodeSocketImage",
                                                          "NodeSocketCollection", "NodeSocketMaterial"):
            continue
        source = renames.get(name, name)
        value = None
        if kind == "NodeSocketBool":
            value = values.switches.get(source)
        elif kind in ("NodeSocketFloat", "NodeSocketInt"):
            value = law.get(source) if source not in own else None
            if value is None:
                value = values.scalars.get(source)
        modifiers.set_input(modifier, ids[name], item.default_value if value is None else value)
    for name, text in (block.get("derived") or {}).items():             # inputs computed from the instance's values
        result = map_laws.law(text, values) if name in ids else None
        if isinstance(result, float):
            modifiers.set_input(modifier, ids[name], result)
    for name, value in (block.get("force") or {}).items():
        if name in ids:
            modifiers.set_input(modifier, ids[name], value)
    if FOLIAGE_SCENE_INPUT in ids and foliage is not None:
        modifiers.set_input(modifier, ids[FOLIAGE_SCENE_INPUT], foliage)
    return missing


def build(ctx, winds):
    """The wind stage on each (point object, instance package) of `winds`. Returns {"objects", "missing"}."""
    rows = rows_of(ctx)
    cache = {}
    stacks = {}
    for _obj, package in winds:
        master = scene_materials.master_of(package, ctx.export_root, cache)
        stacks[package] = rows.get(master)
    names = sorted({n for row in stacks.values() if row for n in stack_names(row)})
    found, lacking = map_files.append(ctx.world_blend, groups=names, materials=()) if names else ({}, [])
    if lacking:
        ctx.report.warn("setup", "the world .blend lacks %s; the grass keeps no wind stage" % ", ".join(lacking))
        return {"objects": 0, "missing": 0}
    foliage = _foliage_scene(ctx)
    made, missing = 0, 0
    with json_read.cache_scope():
        for obj, package in winds:
            row = stacks.get(package)
            if row is None:
                continue
            values = scene_materials.values_of(package, ctx.export_root, row)
            block = block_for(row, values)
            if block is None:
                continue
            stack = block.get("stack") or ()
            added = []
            for n, name in enumerate(stack):
                labels = block.get("names") or ()
                modifier = obj.modifiers.new(labels[n] if n < len(labels) else name, "NODES")
                modifier.node_group = found[name]
                added.append(modifier)
                if n == len(stack) - 1:
                    lost = _fill(ctx, modifier, block, values, foliage)
                    missing += len(lost)
                    scene_materials.count_missing(ctx, package.rsplit("/", 1)[-1], lost)
                    if block.get("far_leans"):
                        master = scene_materials.master_of(package, ctx.export_root, cache)
                        _fill_leans(ctx, modifier, block["far_leans"], level_packages(ctx, obj, master, cache), row)
            if block.get("instancer_inputs"):
                _instancer_inputs(obj, block["instancer_inputs"], added)
            near = (block.get("force") or {}).get(NEAR_INPUT)
            if near is not None:
                obj[NEAR_SHARE_TAG] = float(near) / DEFAULT_NEAR    # a row's own radius follows the scene's
            obj[TAG] = package
            made += 1
    apply(ctx.scene, objects=[obj for obj, _p in winds if obj.get(TAG)])
    if made:
        ctx.report.note("%d grass point object(s) have the wind stage; Grass Wind (Foliage panel) turns it on"
                        % made)
    return {"objects": made, "missing": missing}


def wind_modifier(obj):
    """The object's wind modifier (the last of its stage), or None."""
    return next((m for m in reversed(obj.modifiers) if m.type == "NODES" and m.node_group is not None
                 and NEAR_INPUT in modifiers.input_identifiers(m.node_group)), None)


def apply(scene, objects=None):
    """Show the wind on every wind point object (or `objects`) while the scene's switch is on, with its radius."""
    on = bool(getattr(scene, USE, False))
    radius = float(getattr(scene, NEAR, DEFAULT_NEAR))
    for obj in objects if objects is not None else wind_objects(scene):
        modifier = wind_modifier(obj)
        if modifier is None:
            continue
        ids = modifiers.input_identifiers(modifier.node_group)
        modifiers.set_input(modifier, ids[NEAR_INPUT], radius * float(obj.get(NEAR_SHARE_TAG, 1.0)))
        if NEAR_ONLY_INPUT in ids:
            modifiers.set_input(modifier, ids[NEAR_ONLY_INPUT], True)
        if modifier.show_viewport != on:
            modifier.show_viewport = on
        if modifier.show_render != on:
            modifier.show_render = on
        obj.update_tag()


def _changed(self, context):
    apply(self)


def register():
    setattr(bpy.types.Scene, USE, bpy.props.BoolProperty(
        name="Grass Wind", default=False, update=_changed,
        description="Moves the map's grass in the wind and under characters' feet, near the camera only. "
                    "Blender-side control"))
    setattr(bpy.types.Scene, NEAR, bpy.props.FloatProperty(
        name="Wind Near Radius", default=DEFAULT_NEAR, min=1.0, soft_max=200.0, unit="LENGTH", update=_changed,
        description="Grass within this distance of the camera moves; grass farther away stands still. "
                    "Blender-side control"))


def unregister():
    for name in (USE, NEAR):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)
