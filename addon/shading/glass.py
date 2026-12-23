"""Glass refraction -- `NG_BlurGlass` and `NG_BlurGlassSurface` on every `UseBlurTranslucentGlass`
material, and the scene's glass state. The lens half (`WW_Glass`) is routing, in `routing.is_lens`, and
needs nothing here.

The refraction is drawn inside the material by EEVEE's raytraced refraction: `NG_BlurGlass` makes the
refraction weight, colour and normal and the opacity, `NG_BlurGlassSurface` sits between the finished
surface and the Material Output and draws the refraction (and the colour fringe at glass edges). This only
appends, links, fills values and switches the scene state; it never builds a group.

    stage 5  `prepare`     -- append `NG_BlurGlass` and `NG_BlurGlassSurface`
    stage 6  `run`         -- the two nodes, the thickness value and the material settings per material
    stage 7  `scene_state` -- from the whole scene (and Refresh Scene Effects): glass objects invisible to
                              rays, the outline materials of the glass parts drawn in the refraction layer,
                              the camera's focal length for the fringe; what is left of the old compositor route goes
    handlers               -- keep the focal length current (frame change, camera change, render start and end)

The old compositor route (the compositor's `WW_Glass` entry and its groups, the four glass AOVs, the second
view layer `NoGlass` that rendered the scene without the glass) is removed where a file still has it
(`drop_old_route`).
"""

import bpy
from bpy.app.handlers import persistent

from . import effect_compendium, fur, routing, values
from ..core import naming
from ..core import reroute

GLASS_GROUP = "NG_BlurGlass"
SURFACE_GROUP = "NG_BlurGlassSurface"
GROUPS = (GLASS_GROUP, SURFACE_GROUP)
GLASS_NODE = "NG_BlurGlass"
SURFACE_NODE = "Glass Surface"
THICKNESS_NODE = "Glass Slab Thickness"
BLUR_GLASS = routing.BLUR_GLASS
BODY_GROUP = "NG_Shader_Character_V2"

# The compendium's reference material.
COMPENDIUM_MATERIAL = "Compendium"

# Main group output -> NG_BlurGlass input.
BODY_LINKS = (("Opacity", "Opacity In"), ("Region ID", "Region ID"), ("Normal", "Normal"))
GLASS_TO_SURFACE = ("Refraction Weight", "Refraction Color", "Refraction Normal")
OPACITY = "Opacity"
OPACITY_MASK = "Opacity Mask"

# Inputs no JSON carries.
EXPECTED_MISSES = ("GlassEdgeOpacity", "Unit Scale", "Bend Gain", "Bend Limit")

# Blender-side values of the surface node: the refraction index, and the colour fringe on in the viewport and in
# renders alike (its cost is inside the render noise).
IOR = 1.33
COLOUR_SPLIT = 1.0
# The glass slab's thickness in metres: the Material Output's `Thickness` reads it (an unlinked socket is ignored).
SLAB = 0.146

# The view layer property the surface node reads to size the fringe in pixels.
FOCAL_PROPERTY = "ww_focal_px"

COMPLETE = "Complete"
# The old compositor route, removed where a file still has it: its stack entry and groups, its second view layer
# (the template marked it with the property), its AOVs, and the glass switch of an older one-group compositor.
OLD_ENTRY = "WW_Glass"
OLD_GROUPS = ("WW_Glass", "CMP_GlassRefraction")
NO_GLASS = "NoGlass"
NO_GLASS_PROPERTY = "ww_noglass"
GLASS_AOVS = ("GlassMask", "GlassOffset", "GlassParams", "GlassTint")
OLD_SWITCH = "UseBlurTranslucentGlass"

# A group this addon appended from the compendium. Lets a second run reuse it instead of
# appending a copy beside it.
APPENDED = "ww_compendium"


# ------------------------------------------------------------------------------ which materials

def wants_refraction(material_json):
    """The resolved switch, and never the name."""
    return bool(material_json.switches.get(BLUR_GLASS))


def refraction_materials(ctx):
    """{material name: template} for every material that asks, on the body template."""
    found = {}
    for name in ctx.json:
        if name not in ctx.materials or not wants_refraction(ctx.json[name]):
            continue
        template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
        if template != routing.NEW_CHARACTER:
            ctx.report.warn("glass", "%s says %s, but its template %s has no glass outputs"
                                     % (name, BLUR_GLASS, template))
            continue
        found[name] = template
    return found


# ------------------------------------------------------------------------------ the groups

def append_groups(ctx, compendium):
    """`{name: group}` for `NG_BlurGlass` and `NG_BlurGlassSurface` from the compendium; a second run reuses
    what the first brought. Empty when either is missing.

    Dependencies fold onto same-named groups only when their interfaces and insides match, as
    fur does -- `WW_IDInRange` is shared with fur and is identical.
    """
    found = {}
    for group in bpy.data.node_groups:
        base = naming.strip_suffix(group.name)
        if base in GROUPS and group.get(APPENDED):
            found[base] = group
    if len(found) == len(GROUPS):
        return found
    found = {}

    before = {group.name: group for group in bpy.data.node_groups}
    with bpy.data.libraries.load(str(compendium), link=False) as (source, target):
        missing = [name for name in GROUPS if name not in source.node_groups]
        if missing:
            ctx.report.warn("glass", "%s holds no %s, so no material gets the refraction"
                                     % (effect_compendium.COMPENDIUM, ", ".join(missing)))
            return {}
        target.node_groups = list(GROUPS)

    arrived = [g for g in bpy.data.node_groups if g.name not in before]
    for name in GROUPS:
        group = next((g for g in arrived if naming.strip_suffix(g.name) == name), None)
        if group is None:
            ctx.report.warn("glass", "%s did not arrive from %s" % (name, effect_compendium.COMPENDIUM))
            return {}
        group[APPENDED] = True
        found[name] = group
        older = naming.find(list(before.values()), name)
        if older is not None:
            ctx.report.note("glass: the file already held %s; the compendium's arrived as %s and "
                            "is the one used" % (older.name, group.name))

    folded, kept = [], []
    for other in arrived:
        if other in found.values():
            continue
        original = before.get(naming.strip_suffix(other.name))
        if original is None:
            continue
        if fur.same(original, other):
            other.user_remap(original)
            folded.append(other.name)
            bpy.data.node_groups.remove(other)
        else:
            kept.append("%s (not %s)" % (other.name, original.name))
    if folded:
        ctx.report.note("glass: %s folded onto the identical copies already in the file"
                        % ", ".join(sorted(folded)))
    if kept:
        ctx.report.warn("glass", "kept the compendium's own helpers, because the file's "
                                 "same-named ones differ: %s" % ", ".join(sorted(kept)))
    return found


def prepare(ctx):
    """The two groups, only when some material asks for the refraction."""
    ctx.glass_group = None
    ctx.glass_surface = None
    if not any(wants_refraction(m) for m in ctx.json.values()):
        return None
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("glass", "%s was not found, so no material gets the refraction"
                                 % effect_compendium.COMPENDIUM)
        return None
    groups = append_groups(ctx, compendium)
    ctx.glass_group = groups.get(GLASS_GROUP)
    ctx.glass_surface = groups.get(SURFACE_GROUP)
    return ctx.glass_group


# ------------------------------------------------------------------------------ the material

def relink(tree, source, target):
    """`source` is the only thing feeding `target` -- a second run replaces, never adds."""
    reroute.unlink(tree, target)
    tree.links.new(source, target)


def interface_defaults(node):
    """The group's own defaults onto the node's unlinked inputs: the sockets of a node made in a script can arrive as 0."""
    defaults = {item.name: item.default_value for item in node.node_tree.interface.items_tree
                if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
                and hasattr(item, "default_value")}
    for socket in node.inputs:
        if socket.is_linked or socket.name not in defaults:
            continue
        try:
            socket.default_value = defaults[socket.name]
        except (TypeError, ValueError):
            pass


def active_output(tree):
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
    return next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)


def link_thickness(tree, output):
    """The Value node `Glass Slab Thickness` into the Material Output's `Thickness`."""
    node = tree.nodes.get(THICKNESS_NODE)
    if node is None:
        node = tree.nodes.new("ShaderNodeValue")
        node.name = THICKNESS_NODE
        node.label = "Glass slab thickness"
        node.outputs[0].default_value = SLAB
        node.location = (output.location.x - 220, output.location.y - 260)
    reroute.unlink(tree, output.inputs["Thickness"])
    tree.links.new(node.outputs[0], output.inputs["Thickness"])
    return node


def insert(ctx, name, material):
    """The two nodes and the thickness, linked, and the material's refraction settings. Returns the glass node."""
    tree = material.node_tree
    main = values.group_node(material, BODY_GROUP)
    translucency = values.group_node(material, values.TRANSLUCENCY)
    output = active_output(tree)
    if main is None or translucency is None or output is None:
        ctx.report.warn("glass", "%s has no %s node, so it got no refraction"
                                 % (material.name, BODY_GROUP if main is None
                                    else values.TRANSLUCENCY if translucency is None else "Material Output"))
        return None

    colour_before = [(l.from_node.name, l.from_socket.identifier) for l in reroute.links(tree)
                     if l.to_node == translucency and l.to_socket.name != OPACITY_MASK]

    node = tree.nodes.get(GLASS_NODE)
    fresh = node is None
    if fresh:
        node = tree.nodes.new("ShaderNodeGroup")
        node.name = node.label = GLASS_NODE
        node.location = (translucency.location.x - 250, translucency.location.y - 700)
    node.node_tree = ctx.glass_group
    if fresh:
        interface_defaults(node)

    # The opacity comes through NG_FurAlpha when the material has fur.
    fur_node = tree.nodes.get(fur.ALPHA_NODE)
    for source_name, target in BODY_LINKS:
        if source_name not in main.outputs or target not in node.inputs:
            ctx.report.warn("glass", "%s: no %s.%s or %s.%s to link"
                                     % (material.name, BODY_GROUP, source_name, GLASS_NODE, target))
            continue
        source = main.outputs[source_name]
        if source_name == OPACITY and fur_node is not None:
            source = fur_node.outputs[OPACITY]
            ctx.report.warn("glass", "%s has fur and glass: the opacity runs %s > %s > %s > "
                                     "%s" % (material.name, BODY_GROUP, fur.ALPHA_NODE,
                                             GLASS_NODE, values.TRANSLUCENCY))
        relink(tree, source, node.inputs[target])

    mask = translucency.inputs[OPACITY_MASK]
    expected = {(main.name, OPACITY), (GLASS_NODE, OPACITY)}
    if fur_node is not None:
        expected.add((fur_node.name, OPACITY))
    for link in reroute.links_into(mask):
        if (link.from_node.name, link.from_socket.name) not in expected:
            ctx.report.warn("glass", "%s: %s.%s was fed by %s.%s, now by %s"
                                     % (material.name, values.TRANSLUCENCY, OPACITY_MASK,
                                        link.from_node.name, link.from_socket.name, GLASS_NODE))
    relink(tree, node.outputs[OPACITY], mask)

    surface = surface_node(ctx, material, node, output)
    if surface is None:
        return node
    link_thickness(tree, output)
    # Raytraced refraction needs the dithered render method, a thickness and the switch.
    material.surface_render_method = "DITHERED"
    material.thickness_mode = "SLAB"
    material.use_raytrace_refraction = True

    colour_after = [(l.from_node.name, l.from_socket.identifier) for l in reroute.links(tree)
                    if l.to_node == translucency and l.to_socket.name != OPACITY_MASK]
    if colour_after != colour_before:
        ctx.report.warn("glass", "%s: the links into %s changed besides %s"
                                 % (material.name, values.TRANSLUCENCY, OPACITY_MASK))
    return node


def surface_node(ctx, material, glass_node, output):
    """`Glass Surface` between what feeds the Material Output and the Output, fed by the three refraction outputs."""
    tree = material.node_tree
    if ctx.glass_surface is None:
        ctx.report.warn("glass", "%s is not in the file, so %s got no refraction surface"
                                 % (SURFACE_GROUP, material.name))
        return None
    node = tree.nodes.get(SURFACE_NODE)
    if node is None:
        feeder = reroute.source(output.inputs["Surface"])
        if feeder is None:
            ctx.report.warn("glass", "%s: nothing feeds the Material Output's Surface, so it got no "
                                     "refraction surface" % material.name)
            return None
        node = tree.nodes.new("ShaderNodeGroup")
        node.name = node.label = SURFACE_NODE
        node.node_tree = ctx.glass_surface
        node.location = (output.location.x - 220, output.location.y)
        interface_defaults(node)
        reroute.unlink(tree, output.inputs["Surface"])
        tree.links.new(feeder, node.inputs["Surface"])
        tree.links.new(node.outputs["Surface"], output.inputs["Surface"])
    node.node_tree = ctx.glass_surface
    node.inputs["IOR"].default_value = IOR
    node.inputs["Colour Split"].default_value = COLOUR_SPLIT
    for socket_name in GLASS_TO_SURFACE:
        relink(tree, glass_node.outputs[socket_name], node.inputs[socket_name])
    return node


def write_values(ctx, name, material, node):
    """Name matches; the link targets never take part."""
    handled = {target for _output, target in BODY_LINKS}
    where = "%s/%s" % (material.name, GLASS_NODE)
    _written, missed = values.write_matches(node, ctx.json[name], handled,
                                            report=ctx.report, where=where)
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("glass", "%s kept %d default(s): %s"
                                 % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("glass: %s -- no JSON carries %s, as expected"
                        % (where, ", ".join(expected)))


def run(ctx):
    """Per refraction material. Safe to run twice: nodes and links are reused."""
    ctx.glass = refraction_materials(ctx)
    if not ctx.glass:
        return {}
    ctx.report.note("glass: refraction on %s" % ", ".join(ctx.glass))
    if getattr(ctx, "glass_group", None) is None:
        ctx.report.warn("glass", "%s is not in the file, so %s got no refraction"
                                 % (GLASS_GROUP, ", ".join(ctx.glass)))
        ctx.glass = {}
        return {}
    built = {}
    for name in ctx.glass:
        material = ctx.materials[name]
        node = insert(ctx, name, material)
        if node is None:
            continue
        write_values(ctx, name, material, node)
        built[name] = node
    ctx.glass = {name: ctx.glass[name] for name in built}
    return built


# ------------------------------------------------------------------------------ scene state

def glass_materials(scene):
    """Every material on an object in `scene` with a glass node that is switched on."""
    found = []
    for obj in scene.objects:
        for slot in getattr(obj, "material_slots", ()):
            material = slot.material
            if material is None or material.node_tree is None or material in found:
                continue
            node = values.group_node(material, GLASS_GROUP)
            if (node is not None and BLUR_GLASS in node.inputs
                    and node.inputs[BLUR_GLASS].default_value):
                found.append(material)
    return found


def glass_objects(scene, materials=None):
    """The mesh objects in `scene` that carry one of the glass materials."""
    materials = glass_materials(scene) if materials is None else materials
    return [obj for obj in scene.objects if obj.type == "MESH"
            and any(slot.material in materials for slot in obj.material_slots if slot.material is not None)]


def hide_from_rays(objects):
    """Raycast visibility off, so the glass's depth ray measures what is behind the glass and not the glass.
    Returns the number changed."""
    changed = 0
    for obj in objects:
        if obj.visible_raycast:
            obj.visible_raycast = False
            changed += 1
    return changed


def outline_materials(objects):
    """The outline materials of the glass parts: each object's outline modifiers' `Outline Material`, nothing else."""
    from ..core import modifiers
    from . import outlines
    found = []
    for obj in objects:
        for modifier in outlines.outline_modifiers(obj):
            ident = outlines.by_name(modifier.node_group).get("Outline Material")
            material = modifiers.get_input(modifier, ident) if ident else None
            if material is not None and material not in found:
                found.append(material)
    return found


def outline_refraction(objects):
    """Raytraced refraction on the glass parts' outline materials, so the outline is drawn in the glass's own layer
    and the glass neither shows nor refracts the outline behind it. Returns (materials, number changed)."""
    materials = outline_materials(objects)
    changed = 0
    for material in materials:
        if not material.use_raytrace_refraction:
            material.use_raytrace_refraction = True
            changed += 1
    return materials, changed


# ---------------------------------------------------------------- the camera's focal length

def focal_px(scene, camera):
    """The camera's focal length in rendered pixels: lens * pixels / sensor, along the side the sensor fit uses.
    Orthographic and panoramic cameras (and no camera): 0, which the surface node reads as its own default."""
    if camera is None or camera.type != "CAMERA" or camera.data.type != "PERSP":
        return 0.0
    data = camera.data
    render = scene.render
    x = render.resolution_x * render.resolution_percentage / 100.0
    y = render.resolution_y * render.resolution_percentage / 100.0
    fit = data.sensor_fit
    if fit == "AUTO":
        return data.lens * (x if x >= y else y) / data.sensor_width
    if fit == "HORIZONTAL":
        return data.lens * x / data.sensor_width
    return data.lens * y / data.sensor_height


def write_focal(scene):
    """`FOCAL_PROPERTY` on every view layer of `scene`, written only when it differs. Returns the value."""
    value = float(focal_px(scene, scene.camera))
    for layer in scene.view_layers:
        held = layer.get(FOCAL_PROPERTY)
        if held is None or abs(float(held) - value) > 1e-6:
            layer[FOCAL_PROPERTY] = value
    return value


def drop_focal(scene):
    for layer in scene.view_layers:
        if FOCAL_PROPERTY in layer.keys():
            del layer[FOCAL_PROPERTY]


def has_focal(scene):
    """True when the scene holds glass (scene state wrote the property); the handlers do nothing otherwise."""
    return any(FOCAL_PROPERTY in layer.keys() for layer in scene.view_layers)


@persistent
def on_change(scene, _depsgraph=None):
    """Frame change, camera or lens change, render start and end: the property follows the active camera."""
    if scene is not None and has_focal(scene):
        write_focal(scene)


HANDLERS = (("frame_change_post", on_change), ("depsgraph_update_post", on_change), ("render_pre", on_change),
            ("render_post", on_change), ("render_cancel", on_change))


def _drop_handlers():
    """Every handler of this module, this load's or an earlier one's (a reload makes new function objects)."""
    for list_name, function in HANDLERS:
        handlers = getattr(bpy.app.handlers, list_name)
        for handler in list(handlers):
            if getattr(handler, "__module__", None) == __name__ and getattr(handler, "__name__", None) \
                    == function.__name__:
                handlers.remove(handler)


def register():
    _drop_handlers()
    for list_name, function in HANDLERS:
        getattr(bpy.app.handlers, list_name).append(function)


def unregister():
    _drop_handlers()


# ---------------------------------------------------------------- the old compositor route (removed)

def _old_groups():
    return [g for g in bpy.data.node_groups if g.library is None and g.bl_idname == "CompositorNodeTree"
            and any(naming.same(g.name, name) for name in OLD_GROUPS)]


def drop_old_route(scene, report=None):
    """What is left of the old compositor glass route goes; glass is drawn in the material now and nothing reads any
    of it, so the render and the viewport stay as they are:

    * the `WW_Glass` stack entry, and the groups `WW_Glass` and `CMP_GlassRefraction` once nothing else uses them;
    * the view layer `NoGlass`, only the template's (it carries `ww_noglass` = 1; a layer of that name without it is
      the user's, reported and left), with any Render Layers node still reading it;
    * the four glass AOVs on every view layer and in the record of AOVs taken off for now, once no entry reads them;
    * an older file whose compositor is one group keeps it, with its glass switch at 0.

    Returns the list of what was removed; a second call finds nothing."""
    import json
    from ..importer import compositor
    removed = []
    entries = scene.compositor_effects
    for effect in [e for e in entries if naming.same(e.name, OLD_ENTRY)
                   or (e.node_group is not None and e.node_group.bl_idname == "CompositorNodeTree"
                       and naming.same(e.node_group.name, OLD_ENTRY))]:
        entries.remove(effect)
        removed.append("compositor entry %s" % OLD_ENTRY)
    for wanted in OLD_GROUPS:                      # the entry's group first, then the one it nests
        for group in [g for g in _old_groups() if naming.same(g.name, wanted)]:
            olds = set(_old_groups())
            users = bpy.data.user_map(subset=[group]).get(group, set())
            if all(u in olds for u in users):
                name = group.name
                bpy.data.node_groups.remove(group)
                removed.append("group %s" % name)

    layer = scene.view_layers.get(NO_GLASS)
    if layer is not None and (layer.get(NO_GLASS_PROPERTY) != 1 or len(scene.view_layers) < 2):
        if report is not None:
            report.warn("glass", "the view layer %s is not the old glass layer; left as it is" % NO_GLASS)
    elif layer is not None:
        for group in bpy.data.node_groups:
            if group.library is not None or group.bl_idname != "CompositorNodeTree":
                continue
            for node in [n for n in group.nodes if n.bl_idname == "CompositorNodeRLayers" and n.scene == scene
                         and n.layer == NO_GLASS]:
                removed.append("Render Layers node %s in %s" % (node.name, group.name))
                group.nodes.remove(node)
        scene.view_layers.remove(layer)
        removed.append("view layer %s" % NO_GLASS)

    read = {aov for (_layer, aov) in compositor.aov_readers(scene)}
    gone = [n for n in GLASS_AOVS if n not in read]
    for view_layer in scene.view_layers:
        for aov in [a for a in view_layer.aovs if a.name in gone]:
            removed.append("AOV %s on %s" % (aov.name, view_layer.name))
            view_layer.aovs.remove(aov)
    held = compositor.parked(scene)
    changed = False
    for name in list(held):
        for aov in [a for a in held[name] if a in gone]:
            del held[name][aov]
            removed.append("AOV %s of %s (taken off for now)" % (aov, name))
            changed = True
        if not held[name]:
            del held[name]
    if changed:
        scene[compositor.PARKED_AOVS] = json.dumps(held)

    if compositor.has_input(scene, OLD_SWITCH):
        compositor.set_input(scene, OLD_SWITCH, 0.0)
    if removed and report is not None:
        report.note("glass: the old compositor glass route removed: %s" % ", ".join(removed))
    return removed


def scene_state(scene, report):
    """The whole scene decides: any glass material on any object makes the scene's glass.

    Glass objects become invisible to rays, their outline materials draw in the refraction layer, and the
    view layers carry the camera's focal length. With no glass left the focal length property goes.
    Returns whether glass is present.
    """
    materials = glass_materials(scene)
    present = bool(materials)
    drop_old_route(scene, report)
    if not present:
        drop_focal(scene)
        return False
    objects = glass_objects(scene, materials)
    changed = hide_from_rays(objects)
    report.note("glass: Raycast visibility off on %d glass object(s) (%d changed): %s"
                % (len(objects), changed, ", ".join(sorted(o.name for o in objects))))
    outlines_on, outline_changed = outline_refraction(objects)
    report.note("glass: %d outline material(s) of the glass parts drawn in the refraction layer (%d changed)"
                % (len(outlines_on), outline_changed))
    focal = write_focal(scene)
    report.note("glass: %s = %.2f on the view layers" % (FOCAL_PROPERTY, focal))
    return True
