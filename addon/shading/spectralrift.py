"""`M_Char_Spectralrift`: the drifting stars and split colours over Aimoxishi's crystal flowers, on a copy of the
compendium's `WW_Spectralrift` template.

The mesh hangs the material on a section as an extra material, so it is drawn by a second object over that section's
part (`model_effects.extra_sections`), never by a part of its own.

* Every free input of the `Spectralrift` node goes back to its interface default, then the chain over the master
  JSON's own defaults fills it by name.
* Images by parameter (`SLOTS`): the mask and the ripple normal map, with the colour space from each texture's own
  JSON. `Surface Color` is the colour picture of the part underneath: the overlay shifts and splits that picture.
* The overlay object casts no shadow and gets its own `GN_LightVectors`, which the ripples' light direction reads.
"""

from ..core import json_read, naming
from . import routing

MASTER = "M_Char_Spectralrift"
TEMPLATE = routing.SPECTRALRIFT
GROUP, NODE = "NG_Spectralrift", "Spectralrift"
SLOTS = ("SpectralriftMask_Tex", "RefractNormal_Tex")
SURFACE, SURFACE_KEY = "Surface Color", "MainTex"
# Fed by the template's own nodes and closures.
LINKED = SLOTS + (SURFACE, "UV0", "UV1", "UV3", "Normal", "Tangent", "Bitangent", "Light Direction")
# No game material carries these: they keep the group's defaults.
BLENDER_SIDE = ("Tint", "Surface Scale", "Gain Limit", "Check Surface", "Surface Tolerance", "Shell Gap",
                "Use Local Time", "Local Time")


def wants(material_json):
    return routing.is_spectralrift(material_json)


def group_node(material):
    if material is None or material.node_tree is None:
        return None
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def template(ctx):
    """`WW_Spectralrift`, appended from the compendium once. None (reported) when the compendium lacks it."""
    from . import heart
    return heart.append_material(ctx, TEMPLATE, "effect", "the %s overlay is not built" % MASTER)


def set_image(ctx, material, node_name, material_json, key, where):
    """One image node from a texture parameter of `material_json`. Returns whether it was filled."""
    from . import textures, weapon_sp
    target = weapon_sp.image_node(material, node_name)
    if target is None:
        ctx.report.warn("texture", "%s has no %s node" % (material.name, node_name))
        return False
    written, path, _master = weapon_sp.texture_for(material_json, key, ctx.export_root)
    image = textures.load_image(path, ctx.report) if path is not None and path.is_file() else None
    if image is None:
        ctx.report.warn("texture", "%s: no file for %s (%s), so %s stays empty"
                                   % (where, key, routing.clean_stem(written) if written else "not named", node_name))
        return False
    textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    target.image = image
    return True


def fill(ctx, material, material_json, host_json):
    """The copy's values and images; `host_json` is the material of the part underneath. Returns (inputs written,
    inputs missed)."""
    from . import irid_hue, values
    node = group_node(material)
    if node is None:
        ctx.report.warn("effect", "%s has no %s node, so it keeps the template's values" % (material.name, GROUP))
        return [], []
    where = "%s/%s" % (material.name, NODE)
    irid_hue.reset_inputs(node)
    written, missed = values.write_matches(node, json_read.with_master_defaults(material_json),
                                           set(LINKED) | set(BLENDER_SIDE), report=ctx.report, where=where)
    if missed:
        ctx.report.warn("value", "%s: neither the chain nor the master names %s, so they keep the group's defaults"
                                 % (where, ", ".join(missed)))
    for key in SLOTS:
        set_image(ctx, material, key, material_json, key, where)
    if host_json is None:
        ctx.report.warn("effect", "%s: no part under it, so its surface picture stays empty" % where)
    else:
        set_image(ctx, material, SURFACE, host_json, SURFACE_KEY, where)
    return written, missed


def overlays(ctx):
    """[(name, material, overlay object or None)] of the model's materials on this master."""
    from ..importer import mesh_split
    return [(name, material, mesh_split.object_for(ctx, name))
            for name, material in (getattr(ctx, "materials", None) or {}).items()
            if material is not None and wants(ctx.json.get(name))]


def host_part(ctx, obj):
    """(material name, object) of the part `obj` is drawn over, (None, None) when there is none."""
    from ..effects import model_effects
    host = obj.get(model_effects.EXTRA_PROPERTY) if obj is not None else None
    return next(((name, part) for name, part in (getattr(ctx, "parts", None) or {}).items()
                 if host and part.name == host), (None, None))


def run(ctx):
    """Stage 6 -- every overlay filled from its chain and its host's colour picture."""
    done = []
    for name, material, obj in overlays(ctx):
        host = host_part(ctx, obj)[0]
        fill(ctx, material, ctx.json[name], next((j for n, j in ctx.json.items()
                                                  if host is not None and naming.same(n, host)), None))
        done.append(name)
    if done:
        ctx.report.note("effect: %s on %s, from %s" % (MASTER, ", ".join(done), TEMPLATE))
    return done


def finish(ctx):
    """Stage 7, after the parts are sorted into the character's collections -- the overlay's own light vectors, no
    shadow, and the collections of the part it is drawn over (Remove Character takes what is in them)."""
    from ..core import modifiers
    for _name, _material, obj in overlays(ctx):
        if obj is None:
            continue
        obj.visible_shadow = False
        host = host_part(ctx, obj)[1]
        if host is not None:
            for collection in [c for c in obj.users_collection if c not in tuple(host.users_collection)]:
                collection.objects.unlink(obj)
            for collection in host.users_collection:
                if obj.name not in collection.objects:
                    collection.objects.link(obj)
        if any(m.type == "NODES" and m.node_group is not None
               and naming.strip_suffix(m.node_group.name) == modifiers.LIGHT_VECTORS for m in obj.modifiers):
            continue
        light = modifiers.add_modifier(ctx, obj, modifiers.LIGHT_VECTORS, modifiers.LIGHT_VECTORS)
        if light is not None:
            modifiers.fill_light_vectors(ctx, light)
