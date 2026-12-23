"""The fire dissolve on ChangLi's Cloth and Up and Jingran's Up.

`NG_FireDissolve` (compendium) cuts and glows a part away; `NG_ELayerApply` applies it as the
last node before the material's `NG_Translucency`.

    stage 5  `prepare`        -- which materials, append the groups and `GN_SharedValues`
    stage 6  `run`            -- the body nodes, then the outline copy's
    stage 7  `add_modifier`   -- a `GN_SharedValues` per dissolving part, before `GN_Outlines`
    Switch State  `on_switch` -- Jingran's dissolve on in his second state

`E_Dissolve_Progress` is read from the point attribute `e_diss` in the body **and** its outline,
which `GN_SharedValues` writes from its `Dissolve Progress` input -- one value drives both, in
place of drivers. Disconnecting the attribute leaves the preset value in the socket, for a
material that should dissolve on its own. `E_Dissolve_UseDissolve` is read the same way from
`e_usediss` (the compendium frame's second attribute node), which `GN_SharedValues` writes from
its `UseDissolve` input: **off** (an exact identity); only Switch State turns it on, on the
modifier (and the socket under the link).
"""

import json
from pathlib import Path

import bpy

from ..core import linked, naming
from . import routing, textures, values
from ..core import reroute

DATA = Path(__file__).resolve().parents[1] / "data" / "fire_dissolve.json"

GROUP = "NG_FireDissolve"
APPLY = "NG_ELayerApply"
TRANSLUCENCY = "NG_Translucency"
SHARED_VALUES = "GN_SharedValues"
# The outline copy's shader group; its `Shader` feeds the output.
OUTLINE_SHADER = "NG_Outline"
GROUPS = (GROUP, APPLY)
OTHER_ELAYERS = ("NG_ELayer", APPLY, GROUP)
ATTRIBUTE = "e_diss"
SHARED_INPUT = "Dissolve Progress"   # GN_SharedValues' input and output of the same name
# `E_Dissolve_UseDissolve` from the point attribute `e_usediss` too, written by GN_SharedValues'
# `UseDissolve` (off; Switch State turns the modifier input on).
USE_ATTRIBUTE = "e_usediss"
SHARED_USE = "UseDissolve"
USE_DISSOLVE = "E_Dissolve_UseDissolve"
PROGRESS = "E_Dissolve_Progress"
CHANNEL = "E_Dissolve_Channel"
CHANNEL_RGB, CHANNEL_A = "E_Dissolve_Channel RGB", "E_Dissolve_Channel A"
# MI keys that are not sockets: reported when they are not 0.
NOT_SOCKETS = ("UseDitherDissolve", "E_Tex_Rotation")
UV3 = "UV3"
OUTLINE_PREFIX = "OL "


def load():
    try:
        return json.loads(DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def preset_for(data, source):
    name = data.get("materials", {}).get(naming.strip_suffix(source))
    return name, data.get("presets", {}).get(name) if name else None


def group_nodes(tree, name):
    return [n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
            and naming.strip_suffix(n.node_tree.name) == name]


# ----------------------------------------------------------------------------- stage 5

def controller_parts(export_root, model_path, report=None):
    """{MI leaf: [(controller name, dissolve_data.sockets)]} -- the model's own FIRE controllers (custom
    `E_FlowEffectEdgeSwitch` 1, `dissolve_data.kind`) that show a glow, by the body slots their filter reaches
    (the game data picks the parts, no hand list)."""
    from . import dissolve_data
    from ..states import controller_index, controllers
    if not export_root or not model_path:
        return {}
    slots = controllers.mesh_parts(model_path)
    found = {}
    for path in controller_index.for_model(export_root, model_path):
        entry = controller_index.load(path)
        if entry is None or entry.get("Type") != dissolve_data.CONTAINER:
            continue
        properties = entry.get("Properties") or {}
        which, _why = dissolve_data.kind(properties)
        if which != dissolve_data.FIRE or not dissolve_data.glows(properties):
            continue
        chosen, _why = controller_index.target_slots(properties, slots)
        for slot in chosen:
            if slot.startswith(controller_index.MAIN) and slots.get(slot):
                found.setdefault(slots[slot], []).append((Path(path).stem, dissolve_data.sockets(properties)))
    return found


def preset_from(entries):
    """The resting preset of a part from its controllers (`dissolve_data.default_of`)."""
    from . import dissolve_data
    name, found = dissolve_data.default_of(entries)
    return name, dict(sockets=dissolve_data.group_values(found), noise_uv=found["noise_uv"] or UV3,
                      image=found["image"], controllers=[n for n, _s in entries])


def prepare(ctx):
    """Which of the character's materials dissolve, and the groups they need.

    A body part a FIRE controller of this model reaches (`controller_parts`), at the values of its default
    controller (the dissolve itself stays off: Controller State turns it on), or a material still listed in
    `data/fire_dissolve.json` `materials` (Kamola's hair, a texture dissolve the controllers do not mark). A JSON
    that names `E_Dissolve_UseDissolve` with neither is reported and left alone.
    """
    data = load()
    ctx.fire_dissolve = {}
    ctx.fire_dissolve_presets = {}
    model_path = getattr(ctx, "model_path", None)
    by_leaf = controller_parts(getattr(ctx, "export_root", None), model_path, ctx.report)
    for name, material_json in ctx.json.items():
        leaf = naming.strip_suffix(name)
        in_json = USE_DISSOLVE in material_json.scalars or USE_DISSOLVE in material_json.switches
        entries = next((e for mi, e in by_leaf.items() if naming.same_asset(mi, leaf)), None)
        if entries:
            source, preset = preset_from(entries)
            ctx.fire_dissolve[name] = source
            ctx.fire_dissolve_presets[name] = preset
            ctx.report.note("effect: %s -- fire dissolve from the controller %s (of %s), off until a "
                            "Controller State" % (name, source, ", ".join(preset["controllers"])))
            continue
        preset_name, preset = preset_for(data, name)
        if preset is None:
            if in_json:
                ctx.report.warn("effect", "%s names %s but no controller or preset gives its values, so no "
                                          "dissolve was built" % (name, USE_DISSOLVE))
            continue
        ctx.fire_dissolve[name] = preset_name
        ctx.fire_dissolve_presets[name] = dict(preset, image=data.get("images", {}).get(preset_name))
        ctx.report.note("effect: %s -- dissolve from the hand preset %s" % (name, preset_name))
    if not ctx.fire_dissolve:
        return {}
    from . import effect_compendium
    from ..core import multi
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "no compendium, so %s got no fire dissolve"
                                  % ", ".join(ctx.fire_dissolve))
        ctx.fire_dissolve_groups = {}
        return {}
    ctx.fire_dissolve_groups = multi.append_groups(compendium, GROUPS + (SHARED_VALUES,),
                                                   ctx.report)
    ctx.fire_dissolve_layout = read_layout(ctx, compendium)
    return ctx.fire_dissolve_groups


# ----------------------------------------------------------------------------- stage 6

def refusals(ctx, name, material, preset):
    """The checks: the reasons a material cannot take the module ([] = fine)."""
    tree = material.node_tree
    groups = getattr(ctx, "fire_dissolve_groups", {}) or {}
    found = []
    if len([n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and
            naming.strip_suffix(n.node_tree.name) in (values.V1_GROUP, values.V2_GROUP)]) != 1:
        found.append("not exactly one main group node")
    if len(group_nodes(tree, TRANSLUCENCY)) != 1:
        found.append("not exactly one %s" % TRANSLUCENCY)
    if any(group_nodes(tree, g) for g in OTHER_ELAYERS):
        found.append("an E_ layer is already there")
    for group in GROUPS:
        if groups.get(group) is None:
            found.append("%s is not in the file" % group)
    return found


def missing_uvs(obj, preset):
    """The UV maps the module reads that the mesh lacks (reported, not refused: the UV map node is the user's to
    repoint)."""
    layers = {uv.name for uv in obj.data.uv_layers} if obj is not None else set()
    return sorted({UV3, preset.get("noise_uv") or UV3} - layers)


def image_for(ctx, preset):
    """The preset's E_ image (`image`, export-relative), sRGB and Channel Packed, or None (reported)."""
    relative = preset.get("image")
    path = Path(ctx.export_root) / relative if ctx.export_root and relative else None
    if path is None or not path.is_file():
        ctx.report.warn("effect", "dissolve: the E_ image %s is not in the export, so "
                                  "E_Tex is empty -- assign it by hand" % (relative,))
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    textures.set_colorspace(image, "sRGB")
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    return image


def write_preset(node, preset, material_json, report, where):
    """The preset's values, the JSON's `E_Dissolve_Channel` over them, and
    `E_Dissolve_UseDissolve` off whatever either says."""
    sockets = dict(preset["sockets"])
    # A controller sets the channel at run time, so only a hand preset takes the MI's.
    channel = material_json.colors.get(CHANNEL) if material_json is not None and not preset.get("controllers")         else None
    if channel is not None:
        sockets[CHANNEL_RGB] = list(channel[:3])
        sockets[CHANNEL_A] = channel[3]
    sockets[USE_DISSOLVE] = False
    for key, value in sockets.items():
        socket = node.inputs.get(key)
        if socket is None:
            report.warn("effect", "%s: %s has no input %s" % (where, GROUP, key))
            continue
        values.set_socket(socket, fit(socket, value))
    if material_json is not None:
        for key in NOT_SOCKETS:
            value = material_json.scalars.get(key)
            if value:
                report.warn("effect", "%s: %s is %s, which the module does not build"
                                      % (where, key, value))


def fit(socket, value):
    """A preset colour is RGB; a colour socket wants RGBA (alpha 1)."""
    size = len(socket.default_value) if hasattr(socket.default_value, "__len__") else 0
    if isinstance(value, (list, tuple)) and size == len(value) + 1:
        return tuple(value) + (1.0,)
    return value


# The compendium's own arrangement of its `Fire Dissolve` frame, read at stage 5 (`read_layout`);
# these are the same offsets, measured from it, for a compendium whose frame cannot be read.
# Role -> (x right of the frame's left edge, y below its top).
LAYOUT = {
    "closure_in": (0, -8), "tex": (283, -10), "closure_out": (635, 0),
    "noise": (677, -265), "uv3": (675, -389), "time": (680, -508), "attribute": (680, -714),
    "use_attribute": (661, -362), "dissolve": (944, -259), "apply": (1469, -105),
}
FRAME_LABEL = "Fire Dissolve"


def role_of(node):
    if node.type == "GROUP" and node.node_tree is not None:
        return {GROUP: "dissolve", APPLY: "apply"}.get(naming.strip_suffix(node.node_tree.name))
    if node.type == "UVMAP":
        return "uv3" if node.uv_map == UV3 else "noise"
    if node.bl_idname == "ShaderNodeAttribute":
        return "use_attribute" if node.attribute_name == USE_ATTRIBUTE else "attribute"
    return {"ShaderNodeTexImage": "tex", "NodeClosureInput": "closure_in",
            "NodeClosureOutput": "closure_out", "GeometryNodeInputSceneTime": "time"}.get(node.bl_idname)


def read_layout(ctx, compendium):
    """The compendium frame's node offsets by role (through a link, so nothing lands), or
    `LAYOUT` when it has no frame around a `NG_FireDissolve`."""
    from . import second_rim
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            target.materials = list(source.materials)
        for material in target.materials:
            if material is None or material.node_tree is None:
                continue
            library = library or material.library
            node = next(iter(group_nodes(material.node_tree, GROUP)), None)
            frame = second_rim.root_frame(node) if node is not None and node.parent else None
            if frame is None:
                continue
            inside = [n for n in material.node_tree.nodes if n.type != "FRAME"
                      and second_rim.root_frame(n) == frame]
            left = min(n.location_absolute[0] for n in inside)
            top = max(n.location_absolute[1] for n in inside)
            found = {role_of(n): (n.location_absolute[0] - left, n.location_absolute[1] - top)
                     for n in inside if role_of(n)}
            return {role: found.get(role, offset) for role, offset in LAYOUT.items()}
        ctx.report.note("effect: the compendium has no frame around %s; the fire dissolve is "
                        "laid out from the addon's own offsets" % GROUP)
        return dict(LAYOUT)
    finally:
        linked.end(before)


def framed(frame, node, layout, role, origin):
    """Put `node` in `frame` at the layout's offset for `role` from `origin`."""
    node.parent = frame
    dx, dy = layout.get(role, LAYOUT[role])
    node.location_absolute = (origin[0] + dx, origin[1] + dy)
    return node


def build_module(tree, preset, image, prefix, origin, group, layout, scene_time=None):
    """The shared half, body or outline, in a `Fire Dissolve` frame laid out as the
    compendium's: the E_Tex closure zone, the UV maps, the `e_diss` and `e_usediss` attributes,
    Scene Time and `NG_FireDissolve`. A reused Scene Time stays where it is. Returns (dissolve node, Scene
    Time created, the frame)."""
    frame = tree.nodes.new("NodeFrame")
    frame.name = frame.label = prefix + FRAME_LABEL
    uv3 = framed(frame, new_uv(tree, prefix + "E_ UV3", UV3), layout, "uv3", origin)
    noise = framed(frame, new_uv(tree, prefix + "E_ Noise UV", preset["noise_uv"]),
                   layout, "noise", origin)
    closure_in = tree.nodes.new("NodeClosureInput")
    closure_out = tree.nodes.new("NodeClosureOutput")
    closure_in.pair_with_output(closure_out)
    closure_out.define_signature = False
    closure_out.input_items.new("VECTOR", "Vector")
    closure_out.output_items.new("RGBA", "Color")
    closure_out.output_items.new("FLOAT", "Alpha")
    tex = tree.nodes.new("ShaderNodeTexImage")
    closure_in.name = closure_in.label = prefix + "E_ Closure In"
    tex.name = tex.label = prefix + "E_Tex"
    closure_out.name = closure_out.label = prefix + "E_Tex Closure"
    tex.image = image
    tex.interpolation, tex.extension, tex.projection = "Linear", "REPEAT", "FLAT"
    for node, role in ((closure_in, "closure_in"), (tex, "tex"), (closure_out, "closure_out")):
        framed(frame, node, layout, role, origin)
    tree.links.new(closure_in.outputs["Vector"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], closure_out.inputs["Color"])
    tree.links.new(tex.outputs["Alpha"], closure_out.inputs["Alpha"])

    made = scene_time is None
    if made:
        scene_time = tree.nodes.new("GeometryNodeInputSceneTime")
        scene_time.name = scene_time.label = prefix + "Scene Time"
        framed(frame, scene_time, layout, "time", origin)
    attribute = tree.nodes.new("ShaderNodeAttribute")
    attribute.name = attribute.label = prefix + "Dissolve Attribute"
    attribute.attribute_type = "GEOMETRY"
    attribute.attribute_name = ATTRIBUTE
    framed(frame, attribute, layout, "attribute", origin)
    use = tree.nodes.new("ShaderNodeAttribute")
    use.name = use.label = prefix + "Dissolve Use Attribute"
    use.attribute_type = "GEOMETRY"
    use.attribute_name = USE_ATTRIBUTE
    framed(frame, use, layout, "use_attribute", origin)

    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.name = node.label = prefix + GROUP
    node.width = 300
    framed(frame, node, layout, "dissolve", origin)
    tree.links.new(closure_out.outputs["Closure"], node.inputs["E_Tex"])
    tree.links.new(noise.outputs["UV"], node.inputs["Noise UV"])
    tree.links.new(uv3.outputs["UV"], node.inputs["UV3"])
    tree.links.new(scene_time.outputs["Seconds"], node.inputs["Time"])
    tree.links.new(attribute.outputs["Fac"], node.inputs[PROGRESS])
    tree.links.new(use.outputs["Fac"], node.inputs[USE_DISSOLVE])
    return node, made, frame


def new_uv(tree, name, uv_map):
    node = tree.nodes.new("ShaderNodeUVMap")
    node.name = node.label = name
    node.uv_map = uv_map
    node.from_instancer = False
    return node


def feeder(socket):
    """(linked socket or None, constant or None) -- read before anything relinks it."""
    if reroute.source(socket) is not None:
        return reroute.source(socket), None
    value = socket.default_value
    return None, (tuple(value) if hasattr(value, "__len__") else value)


def carry(tree, target, source, constant):
    if source is not None:
        tree.links.new(source, target)
    elif constant is not None:
        values.set_socket(target, constant)


def insert_body(ctx, name, material, preset_name, preset):
    """The module, and `NG_ELayerApply` last before `NG_Translucency`."""
    tree = material.node_tree
    translucency = group_nodes(tree, TRANSLUCENCY)[0]
    # Read the current feeders first: a new link into an occupied input frees the old link.
    color = feeder(translucency.inputs["Color"])
    opacity = feeder(translucency.inputs["Opacity Mask"])
    use_translucent = feeder(translucency.inputs["UseTranslucent"])
    furry = translucency.inputs.get("UseFurry")
    furry_on = (None if furry is not None and furry.is_linked
                else bool(furry.default_value) if furry is not None else False)

    times = [n for n in tree.nodes if n.bl_idname == "GeometryNodeInputSceneTime"]
    groups = ctx.fire_dissolve_groups
    layout = getattr(ctx, "fire_dissolve_layout", None) or LAYOUT
    # Left of NG_Translucency for now; `layout.py` later moves the frame into the colour
    # chain's row, NG_ELayerApply being the chain's last member.
    x, y = translucency.location
    origin = (x - layout["apply"][0] - 300, y - layout["apply"][1])
    node, made, frame = build_module(tree, preset, image_for(ctx, preset), "", origin,
                                     groups[GROUP], layout, times[0] if times else None)
    write_preset(node, preset, ctx.json.get(name), ctx.report, material.name)

    apply = tree.nodes.new("ShaderNodeGroup")
    apply.node_tree = groups[APPLY]
    apply.name = apply.label = APPLY
    framed(frame, apply, layout, "apply", origin)
    carry(tree, apply.inputs["Final"], *color)
    carry(tree, apply.inputs["Opacity"], *opacity)
    if use_translucent[0] is not None:
        tree.links.new(use_translucent[0], apply.inputs["UseTranslucent"])
        if furry_on or furry_on is None:
            ctx.report.warn("effect", "%s: UseTranslucent is linked and UseFurry is on, so the "
                                      "dissolve's UseTranslucent was not set; check "
                                      "by hand" % material.name)
    else:
        values.set_socket(apply.inputs["UseTranslucent"],
                          bool(use_translucent[1]) or bool(furry_on))
    for socket in ("Add", "Keep", "UseELayer"):
        tree.links.new(node.outputs[socket], apply.inputs[socket])
    tree.links.new(apply.outputs["Final"], translucency.inputs["Color"])
    tree.links.new(apply.outputs["Opacity"], translucency.inputs["Opacity Mask"])
    tree.links.new(apply.outputs["UseTranslucent"], translucency.inputs["UseTranslucent"])
    if material.surface_render_method != "DITHERED":
        ctx.report.warn("effect", "%s renders %s; the dissolve's cut needs Dithered (left as "
                                  "it is)" % (material.name, material.surface_render_method))
    ctx.report.note("effect: %s -- fire dissolve %s inserted (Time from %s, Progress from "
                    "the %s attribute)" % (material.name, preset_name,
                                           "a new Scene Time" if made else "its Scene Time",
                                           ATTRIBUTE))
    return node


def upstream(node):
    """The node behind any reroutes (the outline template routes `NGO ▸ Shader` through
    them)."""
    while node is not None and node.type == "REROUTE" and node.inputs[0].is_linked:
        node = node.inputs[0].links[0].from_node
    return node


def insert_outline(ctx, name, body_node, preset_name, preset):
    """The outline dissolves with the body: the module again, `Keep`
    mixing the outline shader with a Transparent BSDF. Progress from the same `e_diss`."""
    outline = ctx.outlines.get(name)
    if outline is None or outline.node_tree is None:
        return None
    tree = outline.node_tree
    shaders = group_nodes(tree, OUTLINE_SHADER)
    outputs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    output = next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)
    surface = output.inputs["Surface"] if output is not None else None
    if (len(shaders) != 1 or surface is None or not surface.is_linked
            or upstream(surface.links[0].from_node) != shaders[0]):
        ctx.report.warn("effect", "%s: %s does not feed the Material Output, so the outline "
                                  "does not dissolve" % (outline.name, OUTLINE_SHADER))
        return None
    if any(group_nodes(tree, g) for g in OTHER_ELAYERS):
        ctx.report.warn("effect", "%s already holds an E_ layer; outline left alone"
                        % outline.name)
        return None
    # The frame below everything the outline copy already holds, from its leftmost node; the
    # Keep mix where the output was, the output moved right to make room.
    from ..core import layout as layout_module
    layout = getattr(ctx, "fire_dissolve_layout", None) or LAYOUT
    boxes = [layout_module.box(n) for n in tree.nodes if n.parent is None]
    origin = (min(b[0] for b in boxes), min(b[3] for b in boxes) - layout_module.GAP)
    x, y = output.location
    output.location = (x + 300, y)
    node, _made, _frame = build_module(
        tree, preset, image_for(ctx, preset), OUTLINE_PREFIX, origin,
        ctx.fire_dissolve_groups[GROUP], layout)
    for socket in body_node.inputs:
        if socket.is_linked or not hasattr(socket, "default_value") or not socket.name:
            continue
        target = node.inputs.get(socket.name)
        if target is not None:
            values.set_socket(target, socket.default_value)
    burnt = tree.nodes.new("ShaderNodeBsdfTransparent")
    burnt.name = burnt.label = OUTLINE_PREFIX + "Burnt"
    burnt.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    burnt.location = (x, y - 180)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = mix.label = OUTLINE_PREFIX + "Keep"
    mix.location = (x, y)
    tree.links.new(node.outputs["Keep"], mix.inputs[0])
    tree.links.new(burnt.outputs["BSDF"], mix.inputs[1])
    tree.links.new(shaders[0].outputs["Shader"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], surface)
    return node


def run(ctx):
    """Stage 6 -- after every colour effect, so `NG_ELayerApply` ends the chain."""
    built = {}
    from ..importer import mesh_split
    presets = getattr(ctx, "fire_dissolve_presets", None) or {}
    for name, preset_name in (getattr(ctx, "fire_dissolve", None) or {}).items():
        material = ctx.materials.get(name)
        preset = presets.get(name)
        if material is None or material.node_tree is None or preset is None:
            continue
        why = refusals(ctx, name, material, preset)
        if why:
            ctx.report.warn("effect", "%s: no fire dissolve -- %s" % (name, "; ".join(why)))
            continue
        missing = missing_uvs(mesh_split.object_for(ctx, name) or ctx.mesh, preset)
        if missing:
            ctx.report.warn("effect", "%s: the mesh has no UV map %s; the dissolve's UV Map nodes name it anyway -- "
                                      "pick another map on them" % (name, ", ".join(missing)))
        body = insert_body(ctx, name, material, preset_name, preset)
        outline = insert_outline(ctx, name, body, preset_name, preset)
        built[name] = (body, outline)
    ctx.fire_dissolve_nodes = built
    return built


# ----------------------------------------------------------------------------- stage 7

def add_modifier(ctx):
    """A `GN_SharedValues` on each dissolving part's object, writing `e_diss` and `e_usediss`
    -- before `GN_Outlines`, so the outline shell carries the attributes too. Its Progress
    starts at that part's preset, its UseDissolve off. Returns the last modifier made."""
    from ..importer import mesh_split
    built = getattr(ctx, "fire_dissolve_nodes", None) or {}
    group = (getattr(ctx, "fire_dissolve_groups", None) or {}).get(SHARED_VALUES)
    if not built:
        return None
    if group is None:
        ctx.report.warn("effect", "%s is not in the file, so the dissolve reads no %s"
                                  % (SHARED_VALUES, ATTRIBUTE))
        return None
    modifier = None
    for name in built:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        # Every part is its own object, so each dissolving part has its
        # own modifier and starts at its own preset's Progress.
        modifier = obj.modifiers.new(name=SHARED_VALUES, type="NODES")
        modifier.node_group = group
        progress = ctx.fire_dissolve_presets[name]["sockets"].get(PROGRESS, 0.0)
        properties = modifier.properties
        written = set()
        for item in group.interface.items_tree:
            if item.item_type != "SOCKET" or item.name not in (SHARED_INPUT, SHARED_USE):
                continue
            if item.in_out == "INPUT":
                getattr(properties.inputs, item.identifier).value = (
                    progress if item.name == SHARED_INPUT else False)      # UseDissolve off: an identity
            else:
                getattr(properties.outputs, item.identifier).attribute_name = (
                    ATTRIBUTE if item.name == SHARED_INPUT else USE_ATTRIBUTE)
                written.add(item.name)
        if SHARED_USE not in written:
            ctx.report.warn("effect", "%s has no %s output, so %s reads no %s and the dissolve stays off"
                                      % (SHARED_VALUES, SHARED_USE, USE_DISSOLVE, USE_ATTRIBUTE))
        ctx.report.note("effect: %s on %s writes %s = %s (the %s preset) and %s = off"
                        % (SHARED_VALUES, obj.name, ATTRIBUTE, round(progress, 4),
                           ctx.fire_dissolve[name], USE_ATTRIBUTE))
    return modifier


# ------------------------------------------------------------------------- on demand

class _Lines:
    """A report that keeps its lines (warn / note as `core.report.Report`)."""

    def __init__(self):
        self.lines = []

    def warn(self, _category, message):
        self.lines.append(message)

    def note(self, message):
        self.lines.append(message)


def shared_modifier(obj):
    return next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
                 and naming.strip_suffix(m.node_group.name) == SHARED_VALUES), None)


def groups_for(context=None, report=None):
    """{group name: group} -- NG_FireDissolve, NG_ELayerApply and GN_SharedValues, from the file or appended from
    the compendium the add-on's preferences name."""
    found = {g: next((t for t in bpy.data.node_groups if naming.strip_suffix(t.name) == g), None)
             for g in GROUPS + (SHARED_VALUES,)}
    if all(found.values()):
        return found
    from . import effect_compendium
    from ..core import multi, prefs
    compendium = effect_compendium.compendium_path(prefs.shader_blend(context), prefs.compendium_blend(context))
    if compendium is None:
        return found
    appended = multi.append_groups(compendium, tuple(g for g, t in found.items() if t is None), report)
    found.update({g: t for g, t in (appended or {}).items() if t is not None})
    return found


def attach(obj, material, outline, values, export_root, context=None):
    """Insert the module into one part's body material (and its outline copy) after import, the dissolve off;
    a `GN_SharedValues` before the outline modifier. `values` = {"sockets", "noise_uv", "image"}. Returns
    (body node or None, [report lines])."""
    report = _Lines()
    if material is None or material.node_tree is None:
        return None, ["no material"]
    existing = material.node_tree.nodes.get(GROUP)
    if existing is not None:
        return existing, []
    from types import SimpleNamespace
    groups = groups_for(context, report)
    name = material.get("ww_source") or material.name
    shim = SimpleNamespace(fire_dissolve_groups=groups, fire_dissolve_layout=LAYOUT, json={}, report=report,
                           export_root=export_root, outlines={name: outline} if outline is not None else {},
                           materials={name: material})
    why = refusals(shim, name, material, values)
    if why:
        return None, ["%s: no dissolve -- %s" % (material.name, "; ".join(why))]
    missing = missing_uvs(obj, values)
    if missing:
        report.note("%s: the mesh has no UV map %s; pick another map on the dissolve's UV Map nodes"
                    % (obj.name, ", ".join(missing)))
    preset = dict(values, sockets=dict(values["sockets"]), controllers=["on demand"])
    body = insert_body(shim, name, material, "on demand", preset)
    insert_outline(shim, name, body, "on demand", preset)
    if shared_modifier(obj) is None and groups.get(SHARED_VALUES) is not None:
        modifier = obj.modifiers.new(name=SHARED_VALUES, type="NODES")
        modifier.node_group = groups[SHARED_VALUES]
        for item in modifier.node_group.interface.items_tree:
            if item.item_type != "SOCKET" or item.name not in (SHARED_INPUT, SHARED_USE):
                continue
            if item.in_out == "INPUT":
                getattr(modifier.properties.inputs, item.identifier).value = (
                    float(values["sockets"].get(PROGRESS, 0.0)) if item.name == SHARED_INPUT else False)
            else:
                getattr(modifier.properties.outputs, item.identifier).attribute_name = (
                    ATTRIBUTE if item.name == SHARED_INPUT else USE_ATTRIBUTE)
        # Before the outline modifier, so the shell carries the attributes too.
        from . import outlines as outlines_module
        names = [m.name for m in obj.modifiers]
        first_outline = next((i for i, m in enumerate(obj.modifiers) if m.type == "NODES" and m.node_group
                              is not None and naming.strip_suffix(m.node_group.name) == outlines_module.GN_GROUP),
                             None) if hasattr(outlines_module, "GN_GROUP") else None
        if first_outline is not None:
            obj.modifiers.move(names.index(modifier.name), first_outline)
    return body, report.lines


def set_noise_uv(material, uv_map):
    """Point the body's and its outline's `E_ Noise UV` (and, for a part without UV3, nothing else) at `uv_map`."""
    for prefix in ("", OUTLINE_PREFIX):
        node = material.node_tree.nodes.get(prefix + "E_ Noise UV") if material and material.node_tree else None
        if node is not None:
            node.uv_map = uv_map


# ------------------------------------------------------------------------- Switch State

def set_shared(modifier, name, value):
    """A GN_SharedValues input by name. True when it was there."""
    for item in modifier.node_group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            getattr(modifier.properties.inputs, item.identifier).value = value
            return True
    return False


def state_number(source):
    """1 for an unnumbered part, else its state number."""
    from ..states import state_switch
    split = state_switch.split_state(source)
    return int(split[2]) if split else 1


def on_switch(armature, moved, report):
    """Switch State turns a listed material's dissolve on in its state
    (Jingran: on in state 2, off in state 1), body and outline together."""
    from ..states import state_switch
    wanted = load().get("on_in_state", {})
    if not wanted or not moved:
        return []
    state = max(state_number(new) for _old, new in moved)
    changed = []
    for material, source in state_switch.materials_on(armature):
        on_state = wanted.get(naming.strip_suffix(source))
        if on_state is None:
            continue
        on = state == on_state
        # The switch is the `e_usediss` attribute, written by the part's GN_SharedValues for body
        # and outline at once; the socket (under the link) is set too, for a copy whose attribute is disconnected.
        for obj in [o for o in bpy.data.objects if o.type == "MESH"
                    and any(s.material == material for s in o.material_slots)]:
            for modifier in obj.modifiers:
                if modifier.type == "NODES" and modifier.node_group is not None \
                        and naming.strip_suffix(modifier.node_group.name) == SHARED_VALUES:
                    if set_shared(modifier, SHARED_USE, on):
                        obj.update_tag()
                        changed.append(obj.name)
        for target, prefix in ((material, ""),
                               (state_switch.outline_for(armature, source), OUTLINE_PREFIX)):
            node = target.node_tree.nodes.get(prefix + GROUP) if target and target.node_tree \
                else None
            if node is None or USE_DISSOLVE not in node.inputs:
                continue
            node.inputs[USE_DISSOLVE].default_value = on
            changed.append(target.name)
        report.note("state %d: fire dissolve %s for %s" % (state, "on" if on else "off",
                                                          routing.part_of(source) or source))
    return changed
