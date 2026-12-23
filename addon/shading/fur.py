"""Fur -- `NG_FurAlpha` in each fur material, one `GN_FurFins` modifier per fur material.

A material is a fur material when its JSON says `UseFurry`, and nothing else decides. The two
groups come from the effect compendium, like XingHen.

Stage by stage:

    stage 4  `load_textures` -- each fur material's `Fur_Tex`, Non-Color and Channel Packed
    stage 5  `prepare`       -- append both groups; read the reference `FurTex` node
    stage 6  `run`           -- the three nodes, their links and values, material settings
    stage 7  `add_modifiers` -- from `modifiers.add_modifiers`, between the light vectors
                                and the outlines; then `set_base` on a shell with
                                no body of its own
"""

import bpy
import numpy
from mathutils.bvhtree import BVHTree

from . import effect_compendium, routing, textures, values
from ..core import linked, modifiers, naming
from ..core import reroute

ALPHA_GROUP = "NG_FurAlpha"
FINS_GROUP = "GN_FurFins"
USE_FURRY = "UseFurry"

# The only main groups that carry fur.
FUR_TEMPLATES = {
    routing.NEW_CHARACTER: "NG_Shader_Character_V2",
    routing.OLD_CHARACTER: "NG_Shader_Character_V1",
}

# The fur texture.
FUR_TEX_KEY = "Fur_Tex"
NON_COLOR = "Non-Color"
CHANNEL_PACKED = "CHANNEL_PACKED"

# The nodes, by name and label.
ALPHA_NODE = "NG_FurAlpha"
TEX_NODE = "FurTex"
UV_NODE = "FurUV"
FUR_UV = "UV2"

# Sockets.
OPACITY = "Opacity"
REGION_ID = "Region ID"
OPACITY_IN = "Opacity In"
FUR_TEX_INPUT = "FurTex"
OPACITY_MASK = "Opacity Mask"
MASK_USE_ID = "FurMaskUseID"

RENDER_METHOD = "DITHERED"

# Written by rule, not by name.
USE_TRANSLUCENT = "UseTranslucent"
CLIP_VALUE = "OpacityMaskClipValue"
# Invented by the group, carried by no JSON. A note, not a warning.
EXPECTED_MISSES = ("Unit Scale", "RootFadeEnd", "RootFadeStrength")

# The fins modifier.
MODIFIER_PREFIX = "GN_FurFins_"
FUR_MATERIAL = "Fur Material"
RGID = "RGID"
FTM = "FTM"
CAMERA = "Camera"
RGID_NODE = "RegionIDTex"
FTM_NODE = "TypeMask"
PLACEHOLDER = "Placeholder"

# The body a shell's fins measure their height from. With every material its own object, a
# dedicated fur shell (Daniya's and Zanni's `Fur`) has no body faces of its own, so `Proximity`
# would find nothing and every fur point would read height 0.
BASE_OBJECT = "Base Object"
BASE_MATERIAL = "Base Material"
HEIGHT = "wwfur_h"            # stored as distance + 1 on fur points, 0 elsewhere
NO_HEIGHT = 1e-7
BASE_SAMPLE = 7               # every 7th shell vertex is enough to find the part beneath


# ------------------------------------------------------------------------------ which materials

def is_fur(material_json):
    """The switch, after the parent chain is merged, and nothing else."""
    return bool(material_json.switches.get(USE_FURRY))


def fur_materials(ctx):
    """{material name: template} for every fur material that can carry fur, in slot order.

    One with `UseFurry` on a template that has no fur (`FUR_TEMPLATES`) is reported and left out.
    """
    found = {}
    for name in ctx.json:
        if name not in ctx.materials or not is_fur(ctx.json[name]):
            continue
        template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
        if template not in FUR_TEMPLATES:
            ctx.report.warn("fur", "%s says UseFurry, but its template %s carries no fur"
                                   % (name, template))
            continue
        found[name] = template
    return found


# ------------------------------------------------------------------------------ textures

def load_textures(ctx):
    """Each fur material's `Fur_Tex`, loaded once, Non-Color and Channel Packed."""
    ctx.fur_images = {}
    for name, material_json in ctx.json.items():
        if not is_fur(material_json):
            continue
        path = material_json.resolved.get(FUR_TEX_KEY)
        if path is None:
            ctx.report.warn("fur", "%s has no %s, so its FurTex node keeps no image"
                                   % (name, FUR_TEX_KEY))
            continue
        image = textures.load_image(path, ctx.report)
        if image is None:
            continue
        # Overrides the colour-space rule for this image, whatever the texture's own JSON says.
        textures.set_colorspace(image, NON_COLOR)
        textures.set_alpha_mode(image, CHANNEL_PACKED)
        ctx.fur_images[name] = image
    return ctx.fur_images


# ------------------------------------------------------------------------------ groups

def signature(group):
    """What has to match for two groups to be the same: every socket's name, type,
    direction and identifier, in order."""
    return tuple((item.in_out, item.name, item.socket_type, item.identifier)
                 for item in group.interface.items_tree
                 if getattr(item, "item_type", "") == "SOCKET")


_NODE_SETTINGS = ("operation", "blend_type", "data_type", "interpolation_type", "domain", "mode")


def _value(socket):
    value = getattr(socket, "default_value", None)
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    try:
        return tuple(round(float(v), 6) for v in value)
    except (TypeError, ValueError):
        return None


def contents(group):
    """What the group does: its nodes (type, the group they call, their main settings and unlinked input values) and
    its links between them. Node names, labels and frames are left out: two groups that compute the same thing match
    however their nodes are named. Two groups with the same sockets but other insides differ here."""
    described = {}
    for node in group.nodes:
        if node.bl_idname == "NodeFrame":
            continue
        tree = getattr(node, "node_tree", None)
        described[node.name] = repr((node.bl_idname, naming.strip_suffix(tree.name) if tree is not None else "",
                                     tuple(str(getattr(node, key, "")) for key in _NODE_SETTINGS),
                                     tuple((s.identifier, _value(s)) for s in node.inputs if not s.is_linked)))
    links = sorted((described.get(l.from_node.name, ""), l.from_socket.identifier,
                    described.get(l.to_node.name, ""), l.to_socket.identifier) for l in group.links)
    return tuple(sorted(described.values())), tuple(links)


def same(first, second):
    """True when two groups match in their sockets and their insides, so one may stand in for the other."""
    return signature(first) == signature(second) and contents(first) == contents(second)


def append_groups(ctx):
    """Both groups from the compendium, once per file. Returns {name: group}.

    A later character reuses the groups an earlier one brought (`multi.append_groups`);
    helpers fold onto identical copies only: a hand-built helper of the same name but
    different identifiers silently drops every link into it.
    """
    from ..core import multi
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("fur", "%s was not found, so no material gets fur" % effect_compendium.COMPENDIUM)
        return {}
    wanted = (ALPHA_GROUP, FINS_GROUP)
    found = multi.append_groups(compendium, wanted, ctx.report, "fur")
    absent = [name for name in wanted if name not in found]
    if absent:
        ctx.report.warn("fur", "%s holds no %s, so no material gets fur"
                               % (effect_compendium.COMPENDIUM, " or ".join(absent)))
        return {}
    return found


def reference_tex(ctx, compendium):
    """(interpolation, extension) of the compendium's own `FurTex` node, or None.

    Read by **linking** the compendium's materials and letting them go again: a link keeps
    its datablocks apart from the file's, so nothing lands under a local name.
    """
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            target.materials = list(source.materials)
        for material in target.materials:
            if material is None or material.node_tree is None:
                continue
            library = material.library
            for link in reroute.links(material.node_tree):
                node = link.to_node
                if (node.type == "GROUP" and node.node_tree is not None
                        and naming.strip_suffix(node.node_tree.name) == ALPHA_GROUP
                        and link.to_socket.name == FUR_TEX_INPUT
                        and link.from_node.type == "TEX_IMAGE"):
                    return (link.from_node.interpolation, link.from_node.extension)
        return None
    finally:
        linked.end(before)


def prepare(ctx):
    """The groups and the reference FurTex settings, between the material copies and the
    texture assignment, only when there is a fur material."""
    ctx.fur_groups = {}
    ctx.fur_tex_settings = None
    if not any(is_fur(material) for material in ctx.json.values()):
        return {}
    ctx.fur_groups = append_groups(ctx)
    if ctx.fur_groups:
        compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
        ctx.fur_tex_settings = reference_tex(ctx, compendium)
        if ctx.fur_tex_settings is None:
            ctx.report.warn("fur", "no reference FurTex node in %s, so FurTex keeps "
                                   "Blender's defaults" % effect_compendium.COMPENDIUM)
        else:
            ctx.report.note("fur: FurTex nodes take interpolation %s and extension %s "
                            "from the compendium's reference node" % ctx.fur_tex_settings)
    return ctx.fur_groups


# ------------------------------------------------------------------------------ the material

def build_nodes(ctx, name, material, template):
    """The three nodes, linked. Returns the NG_FurAlpha node or None."""
    tree = material.node_tree
    main = values.group_node(material, FUR_TEMPLATES[template])
    translucency = values.group_node(material, values.TRANSLUCENCY)
    if main is None or translucency is None:
        ctx.report.warn("fur", "%s has no %s node, so it got no fur"
                               % (material.name, FUR_TEMPLATES[template] if main is None
                                  else values.TRANSLUCENCY))
        return None

    group = ctx.fur_groups[ALPHA_GROUP]
    socket = next((s for s in group.interface.items_tree
                   if getattr(s, "item_type", "") == "SOCKET" and s.in_out == "INPUT"
                   and s.name == FUR_TEX_INPUT), None)
    if socket is None or socket.socket_type != "NodeSocketColor":
        # A Float socket would take the Color's luminance, not its Red.
        ctx.report.warn("fur", "%s.%s is %s, not a Color socket, so %s got no fur"
                               % (ALPHA_GROUP, FUR_TEX_INPUT,
                                  socket.socket_type if socket else "missing", material.name))
        return None

    colour_before = [(l.from_node.name, l.from_socket.identifier)
                     for l in reroute.links(tree) if l.to_node == translucency
                     and l.to_socket.name != OPACITY_MASK]

    x, y = translucency.location.x, translucency.location.y
    alpha = tree.nodes.new("ShaderNodeGroup")
    alpha.node_tree = group
    alpha.name = alpha.label = ALPHA_NODE
    alpha.location = (x - 250, y - 350)
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name = tex.label = TEX_NODE
    tex.location = (x - 550, y - 450)
    tex.image = ctx.fur_images.get(name)
    if ctx.fur_tex_settings is not None:
        tex.interpolation, tex.extension = ctx.fur_tex_settings
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.name = uv.label = UV_NODE
    uv.uv_map = FUR_UV
    uv.location = (x - 750, y - 450)

    tree.links.new(uv.outputs["UV"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], alpha.inputs[FUR_TEX_INPUT])
    if OPACITY in main.outputs:
        tree.links.new(main.outputs[OPACITY], alpha.inputs[OPACITY_IN])
    else:
        ctx.report.warn("fur", "%s has no %s output, so %s.%s reads nothing"
                               % (main.node_tree.name, OPACITY, ALPHA_NODE, OPACITY_IN))
    if REGION_ID in main.outputs:
        tree.links.new(main.outputs[REGION_ID], alpha.inputs[REGION_ID])
    elif ctx.json[name].switches.get(MASK_USE_ID):
        ctx.report.warn("fur", "%s has no %s output but %s says %s, so the ID gate reads 0"
                               % (main.node_tree.name, REGION_ID, name, MASK_USE_ID))

    # The last link replaces whatever fed Opacity Mask; say so if it was not the
    # main group's Opacity.
    mask = translucency.inputs[OPACITY_MASK]
    for link in reroute.links_into(mask):
        if not (link.from_node == main and link.from_socket.name == OPACITY):
            ctx.report.warn("fur", "%s: %s.%s was fed by %s.%s, now by %s"
                                   % (material.name, values.TRANSLUCENCY, OPACITY_MASK,
                                      link.from_node.name, link.from_socket.name, ALPHA_NODE))
    reroute.unlink(tree, mask)
    tree.links.new(alpha.outputs[OPACITY], mask)

    colour_after = [(l.from_node.name, l.from_socket.identifier)
                    for l in reroute.links(tree) if l.to_node == translucency
                    and l.to_socket.name != OPACITY_MASK]
    if colour_after != colour_before:
        ctx.report.warn("fur", "%s: the links into %s changed besides %s"
                               % (material.name, values.TRANSLUCENCY, OPACITY_MASK))
    return alpha


def material_settings(ctx, material):
    """Dithered, both sides."""
    changed = []
    if material.surface_render_method != RENDER_METHOD:
        changed.append("render method %s" % material.surface_render_method)
    if material.use_backface_culling:
        changed.append("backface culling on")
    if changed:
        ctx.report.note("fur: %s came as %s; set to Dithered, culling off"
                        % (material.name, ", ".join(changed)))
    material.surface_render_method = RENDER_METHOD
    material.use_backface_culling = False


def clip_value(material_json):
    """`OpacityMaskClipValue` from BasePropertyOverrides (merged from the parent chain)."""
    value = material_json.overrides.get(CLIP_VALUE)
    return float(value) if isinstance(value, (int, float)) else None


def write_alpha_values(ctx, name, material, node, translucent):
    """Name matches onto the node, then the two rule-driven inputs."""
    material_json = ctx.json[name]
    # The inputs `build_nodes` links are never JSON keys, linked or not: the old-generation main group may
    # have no `Region ID` output, and an unlinked input would otherwise be reported as a miss.
    handled = {USE_TRANSLUCENT, CLIP_VALUE, OPACITY_IN, FUR_TEX_INPUT, REGION_ID}
    where = "%s/%s" % (material.name, ALPHA_NODE)
    _written, missed = values.write_matches(node, material_json, handled,
                                            report=ctx.report, where=where)
    if USE_TRANSLUCENT in node.inputs:
        # The value the translucency rules wrote into this material's Translucency.
        node.inputs[USE_TRANSLUCENT].default_value = bool(translucent)
    if CLIP_VALUE in node.inputs:
        clip = clip_value(material_json)
        if clip is None:
            ctx.report.note("fur: %s has no %s, so the group default %.4f stays"
                            % (name, CLIP_VALUE, node.inputs[CLIP_VALUE].default_value))
        else:
            node.inputs[CLIP_VALUE].default_value = clip
    report_misses(ctx, where, missed)
    return missed


def report_misses(ctx, where, missed):
    """Expected misses are a note; anything else is a real gap."""
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("fur", "%s kept %d default(s): %s"
                               % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("fur: %s -- no JSON carries %s, as expected"
                        % (where, ", ".join(expected)))


def run(ctx, translucency):
    """Per fur material. `translucency` is what the translucency rules wrote, by material."""
    ctx.fur = fur_materials(ctx)
    if not ctx.fur:
        return {}
    ctx.report.note("fur: %s -- %s" % (ctx.character or "character", ", ".join(
        routing.part_of(name) or name for name in ctx.fur)))
    if not ctx.fur_groups:
        ctx.report.warn("fur", "the fur groups are not in the file, so %s got no fur"
                               % ", ".join(ctx.fur))
        ctx.fur = {}
        return {}

    built = {}
    for name, template in ctx.fur.items():
        material = ctx.materials[name]
        if not ctx.json[name].textures.get("MainTex"):
            ctx.report.warn("fur", "%s is a fur material with no body textures -- if its "
                                   "JSON is flat, export it raw so its Parent can be "
                                   "followed" % name)
        node = build_nodes(ctx, name, material, template)
        if node is None:
            continue
        material_settings(ctx, material)
        write_alpha_values(ctx, name, material, node, translucency.get(name, False))
        built[name] = node
    ctx.fur = {name: ctx.fur[name] for name in built}
    return built


# ------------------------------------------------------------------------------ the fins modifier

def input_items(group):
    return [item for item in group.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"]


class _Socket:
    """Enough of a socket for `values.value_for`, which reads only `.type`."""

    TYPES = {"NodeSocketBool": "BOOLEAN", "NodeSocketFloat": "VALUE",
             "NodeSocketInt": "INT"}

    def __init__(self, item):
        self.type = self.TYPES.get(item.socket_type, "")


def image_on(material, node_name):
    """The image a texture node holds, unless it is the template's placeholder."""
    node = material.node_tree.nodes.get(node_name) if material.node_tree else None
    image = getattr(node, "image", None)
    if image is None or naming.strip_suffix(image.name).startswith(PLACEHOLDER):
        return None
    return image


def fill_modifier(ctx, name, modifier, camera, obj):
    """The four fixed inputs, then name matches onto the modifier's inputs."""
    material = ctx.materials[name]
    material_json = ctx.json[name]
    where = "%s/%s" % (obj.name, modifier.name)
    missed = []
    for item in input_items(modifier.node_group):
        if item.socket_type == "NodeSocketGeometry":
            continue
        key = item.identifier
        if item.name == FUR_MATERIAL:
            modifiers.set_input(modifier, key, material)
        elif item.name in (RGID, FTM):
            image = image_on(material, RGID_NODE if item.name == RGID else FTM_NODE)
            if image is not None:
                modifiers.set_input(modifier, key, image)
            elif material_json.switches.get(MASK_USE_ID):
                ctx.report.warn("fur", "%s: no %s image while %s says %s, so the region "
                                       "gate reads 0" % (where, item.name, name, MASK_USE_ID))
        elif item.name == CAMERA:
            if camera is not None:
                modifiers.set_input(modifier, key, camera)
        elif item.name in (BASE_OBJECT, BASE_MATERIAL):
            continue                        # set by `set_base` once measured
        else:
            value = values.value_for(_Socket(item), material_json, item.name)
            if value is values.MISSING:
                missed.append(item.name)
                continue
            written = bool(value) if item.socket_type == "NodeSocketBool" else float(value)
            modifiers.set_input(modifier, key, written)
            got = modifiers.get_input(modifier, key)
            if (bool(got) != written if isinstance(written, bool)
                    else abs(float(got) - written) > 1e-5 * max(1.0, abs(written))):
                ctx.report.warn("fur", "%s.%s would not take %s and holds %s"
                                       % (where, item.name, written, got))
    report_misses(ctx, where, missed)


def fur_heights(obj, modifier):
    """The height above the body at every fur point of the evaluated object, the
    modifier shown for the read. None when the group stored no `wwfur_h`."""
    shown = modifier.show_viewport
    modifier.show_viewport = True
    try:
        # The object's own scene, not whichever is active: Run Setup can be called from
        # another scene than the one the character goes into.
        layer = next((layer for scene in obj.users_scene for layer in scene.view_layers
                      if obj.name in layer.objects), None)
        depsgraph = layer.depsgraph if layer is not None else bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            attribute = mesh.attributes.get(HEIGHT)
            if attribute is None:
                return None
            stored = numpy.zeros(len(attribute.data))
            attribute.data.foreach_get("value", stored)
        finally:
            evaluated.to_mesh_clear()
    finally:
        modifier.show_viewport = shown
    return stored[stored > 0] - 1.0


def nearest_part(obj, candidates):
    """The part whose surface lies nearest the shell (median over a vertex sample).
    The parts are copies of one imported object, so their mesh coordinates compare as they
    are. Returns (object, median distance) or (None, None)."""
    points = [v.co for v in obj.data.vertices][::BASE_SAMPLE]
    best = (None, None)
    for other in candidates:
        if other is obj or other.type != "MESH" or not other.data.polygons:
            continue
        tree = BVHTree.FromPolygons([v.co[:] for v in other.data.vertices],
                                    [p.vertices[:] for p in other.data.polygons])
        found = [tree.find_nearest(p)[3] for p in points]
        found = [d for d in found if d is not None]
        if not found:
            continue
        median = float(numpy.median(found))
        if best[1] is None or median < best[1]:
            best = (other, median)
    return best


def set_base(ctx, name, modifier, obj):
    """A fur object whose fur points all read height 0 holds no body of its own: its
    fins measure from the nearest other part instead (`Base Object`, `Base Material` = that
    part's material, which leaves the part's outline hull out). Returns the base or None."""
    from ..importer import mesh_split
    items = {item.name: item.identifier for item in input_items(modifier.node_group)}
    if BASE_OBJECT not in items or BASE_MATERIAL not in items:
        ctx.report.warn("fur", "%s has no %s / %s input, so a fur shell with no body of its "
                               "own fades to nothing" % (FINS_GROUP, BASE_OBJECT, BASE_MATERIAL))
        return None
    heights = fur_heights(obj, modifier)
    if heights is None or not len(heights) or float(heights.max()) > NO_HEIGHT:
        return None
    base, median = nearest_part(obj, mesh_split.objects(ctx))
    if base is None:
        ctx.report.warn("fur", "%s: no fur point has a body beneath it and no other part was "
                               "found, so its fur fades to nothing" % obj.name)
        return None
    modifiers.set_input(modifier, items[BASE_OBJECT], base)
    modifiers.set_input(modifier, items[BASE_MATERIAL], base.data.materials[0])
    after = fur_heights(obj, modifier)
    ctx.report.note("fur: %s has no body of its own (%s); its fins measure from %s (%.4f "
                    "beneath, in mesh units), heights now up to %.4f"
                    % (obj.name, name, base.name, median,
                       float(after.max()) if after is not None and len(after) else 0.0))
    return base


def add_modifiers(ctx, camera):
    """One `GN_FurFins_<part>` on each fur material's own object, off in the viewport.
    Called by `modifiers.add_modifiers` between `GN_LightVectors` and `GN_Outlines`. The
    camera is the scene's (the outline group holds none)."""
    from ..importer import mesh_split
    fur = getattr(ctx, "fur", None) or {}
    group = (getattr(ctx, "fur_groups", None) or {}).get(FINS_GROUP)
    if not fur or group is None:
        return []
    if camera is None:
        ctx.report.warn("fur", "no camera for the %s modifiers" % FINS_GROUP)
    made = []
    for name in fur:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        modifier = obj.modifiers.new(name=MODIFIER_PREFIX + (routing.part_of(name)
                                                             or name), type="NODES")
        modifier.node_group = group
        fill_modifier(ctx, name, modifier, camera, obj)
        modifier.show_viewport = False
        made.append((name, modifier, obj))
    # After every fur modifier is on, so a shell never takes another shell's fins
    # into account half-built.
    for name, modifier, obj in made:
        set_base(ctx, name, modifier, obj)
    made = [modifier for _name, modifier, _obj in made]
    if made:
        ctx.report.note("fur: %s is off in the viewport -- fins and fur fades show in "
                        "renders only" % FINS_GROUP)
    return made


def fur_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) == FINS_GROUP]
