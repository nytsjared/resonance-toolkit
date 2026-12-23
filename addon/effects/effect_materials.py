"""The `WW_<MI>` material copies of placed effects: filled from the material instance chain, shared between objects
with the same values, and put in the objects' slots."""

from types import SimpleNamespace

import bpy

from . import placeholder, model_effects, row_engine
from ..importer import finish
from ..shading import textures, values
from ..core import json_read, multi, naming
from . import effect_sources, niagara_values
from ..core import reroute

PARTICLE_PROPERTY = "ww_particle"    # on a copy: the particle values it holds
MATERIAL_PREFIX = "WW_"
MI_PROPERTY = "ww_mi"


def merged(material_json):
    """Master defaults, then the chain (child wins), with the map's renames."""
    renames = effect_sources.renames()
    master = json_read.master_defaults(material_json) or {}
    scalars = dict(master.get("scalars", {}), **material_json.scalars)
    colors = dict(master.get("colors", {}), **material_json.colors)
    for old, new in renames.items():
        if old in scalars:
            scalars.setdefault(new, scalars[old])
        if old in colors:
            colors.setdefault(new, colors[old])
    return SimpleNamespace(scalars=scalars, colors=colors, switches=dict(material_json.switches),
                           textures=dict(master.get("textures", {}), **material_json.textures))


def one_hot(value):
    """A `*_UVSwitch` over TEXCOORD0..3 -> (socket value, TEXCOORD index), or None when it is not
    one-hot."""
    hot = [i for i, v in enumerate(tuple(value)[:4]) if abs(v) > 1e-6]
    if len(hot) != 1 or abs(value[hot[0]] - 1.0) > 1e-6:
        return None
    return (0.0 if hot[0] == 0 else 1.0), hot[0]


def group_node(material):
    """The copy's master group node: its row's own `group` first, then the default group and its aliases."""
    own = row_engine.row_of(material.get("ww_master")).get("group") if material is not None else None
    for name in ((own,) if own else ()) + effect_sources.group_names():
        node = values.group_node(material, name) if name else None
        if node is not None:
            return node
    return None


def modifier_uv_layers(obj):
    """The UV layers a geometry-nodes modifier on `obj` writes into its evaluated mesh: a `GN_RibbonStrip` spine is a
    vertex-only mesh, and the group stores the strip's UV0 / UV1 (CORNER FLOAT2), so the material reads them."""
    from . import ribbon_group
    found = set()
    for modifier in obj.modifiers:
        group = getattr(modifier, "node_group", None) if modifier.type == "NODES" else None
        if group is not None and group.name.split(".")[0] == ribbon_group.GROUP:
            found.update(ribbon_group.UV_LAYERS)
    return found


def missing_uv_layers(ctx, material, node, obj, where):
    """Report a linked UV Map node of the copy that reads a layer the object lacks, since it reads
    (0, 0). The node feeding the group's `UV1` belongs to the UV switches and is checked by `fill`
    only when they read it."""
    if obj is None or obj.type != "MESH":
        return
    written = modifier_uv_layers(obj)
    socket = node.inputs.get("UV1")
    owned = reroute.source_node(socket)
    for uv in material.node_tree.nodes:
        if uv.type == "UVMAP" and uv != owned and uv.uv_map and any(o.links for o in uv.outputs) \
                and uv.uv_map not in obj.data.uv_layers and uv.uv_map not in written:
            row_engine.code(ctx, "warn", "uv_layer_missing", "%s: %s has no %s (%s reads (0, 0))"
                            % (where, obj.name, uv.uv_map, uv.name))


_last = {"layer": None}     # the second UV layer the last `fill` set on its copy's UV1 node (None: none)


def object_checks(ctx, material, node, info, obj, where, layer):
    """The part of `fill` that reads the object, not the material: what the object's mesh lacks, reported. `layer`:
    the second UV layer the copy's switches read (None: none)."""
    if layer is not None and obj is not None and obj.type == "MESH" and layer not in obj.data.uv_layers:
        ctx.report.warn(effect_sources.CATEGORY, "%s: %s has no %s" % (where, obj.name, layer))
    missing_uv_layers(ctx, material, node, obj, where)
    from .masters import ray_s, screen_capture
    screen_capture.uv_switch(ctx, info, obj, where)
    if obj is not None and ray_s.handles(info.master):
        obj.visible_shadow = False          # every flare quad, not only the one the copy was filled on


def filled_copy(ctx, template, info, obj, kind, prepare):
    """`template`'s copy, filled for `info` and `kind` (`fill`), with `prepare(copy)` (its name and properties) done
    before the fill. The first fill of an (MI, kind) is kept as a pristine copy and later ones copy it, with only the
    object checks run again: every socket write sends an update through the whole file, so filling a few hundred
    copies of one MI one by one cost most of a clip's placement. A master with its own fill is filled each time.
    `release_fill_cache` removes the pristine copies once the run is placed."""
    from . import masters as hooks
    if hooks.first_handling(hooks.OWN_FILL, info.master) is not None:
        copy = template.copy()
        prepare(copy)
        fill(ctx, copy, info, obj, kind)
        return copy
    cache = getattr(ctx, "fill_cache", None)
    if cache is None:
        cache = ctx.fill_cache = {}
    key = (info.name, info.template, kind)
    entry = cache.get(key)
    if entry is not None:
        try:
            entry[0].name                                   # noqa: B018 -- still in the file
        except ReferenceError:
            entry = None
    if entry is None:
        copy = template.copy()
        prepare(copy)
        fill(ctx, copy, info, obj, kind)
        pristine = copy.copy()
        pristine.use_fake_user = False
        cache[key] = (pristine, _last["layer"])
        return copy
    pristine, layer = entry
    copy = pristine.copy()
    prepare(copy)
    node = group_node(copy)
    where = "%s/%s" % (copy.name, node.node_tree.name if node is not None and node.node_tree is not None
                       else effect_sources.group_names()[0])
    if node is not None:
        object_checks(ctx, copy, node, info, obj, where, layer)
    return copy


def release_fill_cache(ctx):
    """Remove the pristine copies `filled_copy` kept: they have no user once the run is placed."""
    cache = getattr(ctx, "fill_cache", None) or {}
    gone = []
    for pristine, _layer in cache.values():
        try:
            if pristine.users == 0:
                gone.append(pristine)
        except ReferenceError:
            pass
    if gone:
        bpy.data.batch_remove(gone)
    ctx.fill_cache = {}


def fill(ctx, material, info, obj, kind="mesh"):
    """Fill the template copy's group from the chain, by name, then its images. `kind`: the
    renderer drawing it (the row's `kinds`, `ribbon.force`). Returns (inputs written, inputs that
    kept the template's value)."""
    from . import masters as hooks
    _last["layer"] = None
    own = hooks.first_handling(hooks.OWN_FILL, info.master)
    if own is not None:
        return own.fill(ctx, material, info, obj)                  # a master with its own template and groups
    defaults = effect_sources.master_map().get("defaults") or {}
    node = group_node(material)
    where = "%s/%s" % (material.name, node.node_tree.name if node is not None and node.node_tree is not None
                       else effect_sources.group_names()[0])
    if node is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s has no %s node, so it keeps the template's values"
                                  % (material.name, " or ".join(n for n in effect_sources.group_names() if n)))
        return 0, 0
    if row_engine.refused(ctx, node, info.master, where):
        return 0, 0
    view = merged(info.json)
    from .masters import base_ref
    view = base_ref.translate(ctx, view, info.json, info.master, where)    # parameters named with spaces
    from .masters import sky_effect
    view = sky_effect.translate(ctx, view, info, where)                     # the sky path's names
    row_engine.reset_inputs(node, info.master)
    # The map's and the row's `defaults`: written before the JSON, which wins (unlike `force`).
    for socket_name, value in dict(effect_sources.default_values(),
                                   **(row_engine.row_of(info.master).get("defaults") or {})).items():
        if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            values.set_socket(node.inputs[socket_name], value)
    handled = set(defaults.get("renames") or {})

    second = set()
    from .masters import advanced_cm
    routed = row_engine.has_rule(info.master, advanced_cm.RULE_UV)     # routed in after_fill
    for key, socket_name in (defaults.get("uv_switches") or {}).items():
        value = view.colors.get(key)
        if value is None or socket_name not in node.inputs:
            continue
        if routed:
            handled.add(socket_name)
            continue
        found = one_hot(value)
        if found is None:
            ctx.report.warn(effect_sources.CATEGORY, "%s: %s %s is not one-hot, so %s keeps the template's"
                                      % (where, key, tuple(round(v, 4) for v in value),
                                         socket_name))
        else:
            values.set_socket(node.inputs[socket_name], found[0])
            if found[1]:
                second.add(found[1])
        handled.add(socket_name)
    if second:
        layer = "UV%d" % min(second)
        if len(second) > 1:
            ctx.report.warn(effect_sources.CATEGORY, "%s: the switches read several second UV sets %s; UV1 "
                                      "reads %s" % (where, sorted(second), layer))
        socket = node.inputs.get("UV1")
        source = reroute.source_node(socket)
        if source is None or source.type != "UVMAP":
            ctx.report.warn(effect_sources.CATEGORY, "%s: UV1 is not fed by a UV Map node, so it reads no %s"
                                      % (where, layer))
        else:
            source.uv_map = layer
            _last["layer"] = layer
    object_checks(ctx, material, node, info, obj, where, _last["layer"])

    additive = defaults.get("additive_input")
    if additive and additive in node.inputs and not node.inputs[additive].is_linked:
        values.set_socket(node.inputs[additive], info.blend == effect_sources.BLEND_ADDITIVE)
        handled.add(additive)
    # The Alpha Test panel and the material settings from the resolved BlendMode.
    handled |= row_engine.alpha_test(ctx, material, node, info.json, where)
    # Static switches by name, the chain's value first; the masters' JSONs carry no switch
    # defaults, so an absent one takes the row's `switch_defaults`, else off, as in
    # `model_effects.fill_one`.
    if defaults.get("switches_from_json"):
        for socket in node.inputs:
            if socket.type == "BOOLEAN" and not socket.is_linked and socket.name not in handled:
                if socket.name in view.switches or socket.name in model_effects.SWITCHES:
                    values.write(socket, row_engine.switch_value(info.master, view,
                                                                   socket.name))
                    handled.add(socket.name)
    handled |= set(row_engine.forced(info.master, kind))     # written last
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            values.write(socket, tuple(socket.default_value)[:3] + (1.0,))
    row_engine.after_fill(ctx, material, node, info.master, view, info.json, where, kind)
    sky_effect.after_fill(ctx, material, node, info, view, where)            # the path's forced inputs, Noise x BaseUV

    root = effect_sources.root_of(ctx)
    images = dict(defaults.get("images") or {})
    images.update(row_engine.row_of(info.master).get("images") or {})     # a row's own image nodes
    for node_name, key in images.items():
        image_node = model_effects.image_node_named(material, node_name)
        written_path = view.textures.get(key)
        # `Render/Common` is never exported, but its white default is still white.
        if image_node is None or not written_path or (
                json_read.is_ignored(written_path)
                and not textures.is_white_default(written_path)):
            continue
        if volume_image(ctx, material, image_node, key, written_path, root):
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written_path, root)
        image = model_effects.image_for(ctx, material, written_path, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keeps the template's"
                                       % (material.name, key, effect_sources.leaf(effect_sources.norm(written_path)),
                                          node_name))
            continue
        if path is not None:
            # Colour space: the texture's own JSON, then the shipped table.
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        image_node.image = image
    for node_name, extension in (row_engine.row_of(info.master).get("image_extension") or {}).items():
        # A row's sampler address the template's node does not have (M_SpLineOffset_Base's Base: ClampEdge).
        image_node = model_effects.image_node_named(material, node_name)
        if image_node is None:
            row_engine.code(ctx, "warn", "image_extension_missing", "%s: no image node %s for the row's %s"
                            % (where, node_name, extension))
        else:
            image_node.extension = extension
    fixed_images(ctx, material, info.master, root, where)
    sky_effect.after_images(ctx, material, info, view, where)         # CloudMask, NoiseTex
    row_engine.clamped_mask(ctx, material, info.master, where)
    advanced_cm.after_images(ctx, material, info.master, view, [], where)
    from .masters import depth_mp
    depth_mp.after_images(ctx, material, node, info, view, where)
    from .masters import mesh_select
    mesh_select.after_images(ctx, material, info, view, where)          # the variant-selection node
    from .masters import simple_cm
    simple_cm.after_images(ctx, material, info.master, info.json, where)  # UseBase off: the white Base
    from .masters import foliage_vat
    foliage_vat.after_images(ctx, material, info, view, where)              # the master's engine defaults
    from .masters import ray_s
    ray_s.fill(ctx, material, node, info, view, obj, where)                  # front end and taps
    return len(written) + len(handled & {s.name for s in node.inputs}), len(missed)


def volume_image(ctx, material, image_node, key, written, root):
    """A `VolumeTexture` slot: the export's 2D slice atlas `<tex>_atlas.png` (Essentials > Shader assets writes it beside the
    texture's JSON) into the node, colour space from the texture's JSON, read texel by texel (Closest, Repeat: the
    template's atlas reader does its own filtering and wrap). False when the texture is not a volume texture; a missing
    atlas leaves the node as it is, reported."""
    found = textures.volume_atlas(written, root)
    if found is None:
        return False
    path, colour_space = found
    image = textures.load_image(path, ctx.report) if path.is_file() else None
    if image is None:
        row_engine.code(ctx, "warn", "volume_atlas_missing", "%s: %s is a volume texture and %s is not in the export "
                        "(Essentials > Shader assets writes it); %s keeps the template's"
                        % (material.name, key, path.name, image_node.name))
        return True
    textures.set_colorspace(image, colour_space)
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    image_node.image = image
    image_node.interpolation = "Closest"
    image_node.extension = "REPEAT"
    return True


def fixed_images(ctx, material, master, root, where):
    """A row's `images_fixed` {image node: texture package}: a texture the master reads with no parameter (an engine
    noise), loaded from the export with its JSON's colour space."""
    for node_name, package in (row_engine.row_of(master).get("images_fixed") or {}).items():
        image_node = model_effects.image_node_named(material, node_name)
        if image_node is None:
            row_engine.code(ctx, "warn", "image_node_missing", "%s: no image node %s for %s" % (where, node_name, package))
            continue
        path = json_read.resolve_texture(package, root)
        image = textures.load_image(path, ctx.report) if path is not None else None
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s, so %s keeps the template's"
                                       % (material.name, package, node_name))
            continue
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
        image_node.image = image


def material_for(ctx, info, obj, particle=None, label=None, series=None, keyed=None,
                 ages=None, unbound=None, bound=None, curves=None, spawn_delay=0.0):
    """The `WW_<MI>` copy for one material instance, shared, or None. Copies are told apart by
    the particle values they hold; a renderer whose values differ from every copy's gets its own,
    `WW_<MI>__<label>` (label `<NS>_<export>`)."""
    plan = ctx.placer
    if info is None or not effect_sources.filled(info.status):
        return None
    from .masters import airwall, dispersion, mesh_select
    from . import effect_keys
    particle, extras = airwall.split(info, particle)         # the beam's tiling add and ambient strength
    # The variant-selection value stays only for the master that reads it, and sets its copies apart.
    particle = mesh_select.particle_values(info, particle)
    if dispersion.handles(info.master):
        # DP0.x / y are Refraction / Density; System Age from the spawn (in the signature).
        particle, series, ages = dispersion.particle_values(ctx, particle, series, ages, keyed)
    from .masters import vat_tools
    particle = vat_tools.particle_values(ctx, info, particle, keyed, curves, spawn_delay)   # System Age
    from .masters import foliage_vat
    particle = foliage_vat.particle_values(info, particle, curves)       # the table writes the colour
    from .masters import volume_cloud
    particle = volume_cloud.particle_values(info, particle)              # the table writes them all
    from .masters import sky_effect
    if sky_effect.handles(info.master):
        # The sky path reads DP0.x as ParticleColor A; its bound Color is Base_ColorTint.
        particle, series, ages, bound = sky_effect.particle_values(ctx, info, particle, series, ages, bound)
    animated = bool(series) and keyed is not None and effect_keys.animate(ctx)
    signature = niagara_values.particle_signature(particle)
    signature += airwall.signature(extras)
    if unbound:
        # Copies of renderers that leave other dynamic parameters unbound differ.
        signature += "|unbound:" + ",".join(sorted(unbound))
    signature += niagara_values.bound_signature(bound)        # and so do those with other bound values
    if curves:
        signature += "|curves:" + curves       # the copy whose particle inputs are linked
    from .masters import cloud_card
    own_key, own_label = cloud_card.copy_key(info, obj)     # a PC cloud copy per mesh (its bounds)
    signature += own_key
    label = label or own_label
    copies = [m for m in bpy.data.materials if m.get(MI_PROPERTY) == info.name]
    existing = None if animated else next(
        (m for m in copies if m.get(PARTICLE_PROPERTY, "") == signature
         and not m.get(effect_keys.KEYED)), None)
    if existing is not None:
        return existing
    template = plan.templates.get(info.template)
    if template is None:
        return None
    base = MATERIAL_PREFIX + info.name
    if animated:
        # Keys start at this object's on frame, so it gets a copy of its own.
        name = "%s__%s" % (base, obj.name)
    else:
        name = base if not any(naming.same(m.name, base) for m in copies) else \
            "%s__%s" % (base, label or "particle")
    material = template.copy()
    material.name = name
    material.use_fake_user = False
    if multi.APPENDED in material:
        del material[multi.APPENDED]
    material[MI_PROPERTY] = info.name
    material["ww_master"] = info.master
    material["ww_master_status"] = info.status
    material[PARTICLE_PROPERTY] = signature
    written, kept = fill(ctx, material, info, obj)
    particle, select = mesh_select.split(particle)
    mesh_select.write(ctx, material, info, select, material.name)
    from . import masters as hooks
    if hooks.any_handles(hooks.OWN_PARTICLES, info.master):
        # The particle values reach it as GN_Niagara's ww_* attributes (its template's links), not as socket
        # values.
        ctx.report.note("effect: %s (%s, %s) from %s: %d input(s) written, %d kept the template's"
                        % (material.name, info.master, info.status, info.template, written, kept))
        return material
    apply_bound(ctx, material, bound, info.master, row_engine.MESH)
    if curves:
        from .masters import base_ref
        base_ref.link_particles(ctx, material, material.name)
    for master in hooks.modules(hooks.AFTER_COPY):
        master.after_copy(ctx, material, info, material.name)
    if label is None and not particle and group_node(material) is not None:
        # A mesh no Niagara renderer draws has no particle colour: the group's default (10, 10, 10)
        # would make it ten times too bright.
        node = group_node(material)
        for socket_name, value in ((niagara_values.PARTICLE_COLOR, (1.0, 1.0, 1.0, 1.0)), (niagara_values.PARTICLE_ALPHA, 1.0)):
            if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
                values.set_socket(node.inputs[socket_name], value)
    ctx.report.note("effect: %s (%s, %s) from %s: %d input(s) written, %d kept the template's"
                    % (material.name, info.master, info.status, info.template, written, kept))
    if particle or series:
        # The master's particle rules, on copies of the values and keys.
        particle, series, ages = dict(particle or {}), dict(series or {}), dict(ages or {})
        row_engine.particle_rules(group_node(material), info.master, row_engine.MESH,
                                  particle, series, ages)
    from .masters import distortion_mp
    if distortion_mp.handles(info.master):
        # The values this permutation reads, on the groups that have them.
        if particle:
            distortion_mp.write_particles(ctx, material, particle)
        distortion_mp.unbound_inputs(ctx, material, info.master, unbound)
    elif particle:
        if curves:
            # The curve group's attributes feed the linked inputs; only the unlinked ones take a value.
            node = group_node(material)
            particle = {k: v for k, v in particle.items()
                        if node is None or k not in node.inputs or not node.inputs[k].is_linked}
        write_particles(ctx, material, particle)
    if dispersion.handles(info.master):
        dispersion.after_copy(ctx, material, info, unbound, material.name)
    from .masters import clampy, depth_mp
    clampy.static_frame(ctx, info.master, particle, label, material.name)
    depth_mp.particle_note(ctx, info.master, particle, label, material.name)
    node = group_node(material)
    if node is not None:
        # A mesh renderer's unbound dynamic parameters, then the colour-floor gap.
        row_engine.unbound_inputs(ctx, node, info.master, unbound, row_engine.MESH, material.name)
        row_engine.colour_floor(ctx, node, info.master, row_engine.MESH, unbound, material.name)
        from .masters import refraction_mp
        refraction_mp.dynamics(ctx, node, info.master, unbound, particle, series, material.name)
    from .masters import vafog
    vafog.finish(ctx, material, info)                       # the rim colour times the particle colour
    airwall.finish(ctx, material, info, extras)             # the tiling bake and the ambient strength
    if animated:
        material["ww_own_material"] = True
        if distortion_mp.handles(info.master):
            distortion_mp.key(material, series, keyed)
        else:
            effect_keys.key_sockets(material, group_node(material), series, keyed)
        effect_keys.store(material, ages or {})
        return material
    if name != base:
        ctx.report.note("effect: %s is its own copy: %s carries particle values no other copy "
                        "of %s has" % (name, label, info.name))
    return material


def assign_materials(ctx, obj, slots, overrides=None, particle=None, label=None, series=None,
                     keyed=None, ages=None, unbound=None, bound=None, curves=None, spawn_delay=0.0):
    """Give each Blender slot its MI's copy: the MI by the slot's material name or slot name, then
    by index; a Niagara renderer's override materials by index. `particle`: the renderer's particle
    values, for every slot it draws."""
    plan = ctx.placer
    by_name = {}
    for slot, mi in slots:
        if mi:
            by_name[naming.strip_suffix(effect_sources.leaf(mi)).lower()] = mi
            if slot:
                by_name[slot.lower()] = mi
    for index, material_slot in enumerate(obj.material_slots):
        if overrides is not None:
            mi = overrides[index] if index < len(overrides) else None
        else:
            current = material_slot.material
            mi = by_name.get(naming.strip_suffix(current.name).lower()) if current else None
            if mi is None and index < len(slots):
                mi = slots[index][1]
        if mi is None:
            ctx.report.warn(effect_sources.CATEGORY, "%s slot %d: no material instance found" % (obj.name, index))
            continue
        info = plan.materials.get(mi)
        material = material_for(ctx, info, obj, particle, label, series, keyed, ages, unbound,
                                bound, curves, spawn_delay)
        if material is None and effect_sources.skipped(info):
            placeholder.skip_slot(obj, material_slot, effect_sources.skipped(info))
            continue
        if material is None and placeholder.unbuilt(info):
            placeholder.apply_slot(obj, material_slot, placeholder.unbuilt(info))
            continue
        from .masters import vertex_anim
        if material is not None and info is not None and info.master is not None \
                and (row_engine.has_rule(info.master, "base_ref") or vertex_anim.handles(info.master)
                     or row_engine.row_of(info.master).get("rules") and "dp2_links" in row_engine.row_of(
                         info.master)["rules"]):
            obj.visible_shadow = False                      # these masters cast no shadow
        if material is not None:
            finish.swap_material(material_slot, material)
            row_engine.second_uv(obj, info.master)
            from .masters import depth_mp
            depth_mp.check_mesh(ctx, obj, material)         # COL0 for the vertex alpha
            from .masters import vafog
            vafog.check_mesh(ctx, obj, material)            # the same, from the template's Mesh Select COL0
            from .masters import advanced_cm
            advanced_cm.check_layers(ctx, material, info.master, [obj], material.name)
            from .masters import cloud_card
            cloud_card.setup(ctx, obj, material, info)       # rest_position, GN_LightVectors, the billboard
    placeholder.hide_if_all_skipped(obj)                    # only skipped masters: nothing to show


def write_particles(ctx, material, particle):
    """Write the particle values into the copy's group. Returns the sockets written."""
    node = group_node(material)
    written = []
    for socket_name, value in sorted(particle.items()):
        socket = node.inputs.get(socket_name) if node is not None else None
        if socket is None or socket.is_linked:
            ctx.report.warn(effect_sources.CATEGORY, "%s has no free %s input, so its particle value %s is "
                                      "not written" % (material.name, socket_name, value))
            continue
        values.set_socket(socket, value)
        written.append(socket_name)
    return written


def apply_bound(ctx, material, bound, master, kind):
    """The bound values on the copy's groups, after the fill; the row's `force` still wins.
    Returns the inputs written."""
    if not bound:
        return []
    from .masters import distortion_mp, ray_s
    if distortion_mp.handles(master):
        nodes = [n for n in distortion_mp.nodes_of(material).values() if n is not None]
    else:
        nodes = ray_s.nodes_to_fill(material, master)        # the Ray node's bound values too
    view = niagara_values.bound_view(bound)
    forced = set(row_engine.forced(master, kind))
    written = []
    for node in [n for n in nodes if n is not None]:
        done, _missed = values.write_matches(node, view, forced, report=ctx.report,
                                             where="%s/%s" % (material.name, node.name))
        if row_engine.route_prerot(ctx, node, master, view.colors.get(row_engine.PREROT_FROM),
                                   material.name):
            done.append(row_engine.PREROT_TO)               # a bound offset too
        if row_engine.OPACITY in view.scalars and row_engine.fade_node(node) is not None:
            row_engine.write_opacity(node, view.scalars[row_engine.OPACITY])
            done.append(row_engine.OPACITY)
        for socket_name in done:
            socket = node.inputs[socket_name]
            if socket.type == "RGBA":
                values.write(socket, tuple(socket.default_value)[:3] + (1.0,))
        written += done
    lost = sorted(k for k in bound if not any(w == k or w.startswith(k + " ") for w in written))
    if lost:
        row_engine.code(ctx, "warn", "niagara_bound_param", "%s: bound %s has no input on the "
                        "template, not written" % (material.name, ", ".join(lost)))
    return written
