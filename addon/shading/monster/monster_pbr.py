"""PBR monsters: `M_TitanMonster_Com` (the Voidworm, `MT1ShaChongMd00601`).

The master compiles UE DefaultLit, not the toon monster path, so its materials are copies of the
saved `WW_Shader_MonsterPBR` (V2): images -> `NG_Shader_MonsterPBR` -> `RT0 Floor` -> Principled.
What the template does not hold, the addon adds:

* the Second layer (`second_rim` builds it; `chain.py` puts it between the core's `Emission` and
  `RT0 Floor`), here given `UseCustomTime` with Scene Time, `UseUV1Weight`, and its
  `EffectMaskPower` = 1 - `Effect_Progress` through a Value node of that name. The template has
  none, so the addon adds it; the MI JSONs carry `Effect_Progress` (-0.5 on the bodies, -1 on
  Head1), so the node takes the chain's value;
* `COL0` as a FLOAT_COLOR attribute (UEFormat makes it Byte Color; the copy keeps the values
  Blender reads from it);
* `GN_MachineWaveBodyWPO` on every part whose chain turns `Use_MachineWaveWPO` on, after the
  Armature, inputs by name from the chain, else the master's defaults;
* the SDF term: `NG_MonsterSDFFlow` -> `NG_SDFEmissiveAdd` between whatever fed `RT0 Floor`
  and `RT0 Floor`, purely additive, the core group's interface untouched. The saved template
  carries the frame already, with `UseSDFEffect` on: its nodes are used, found by group, and on
  **every** part `UseSDFEffect` / `UseXingHenEffect` are written from the chain (off on the
  bodies: an exact identity) and `UseOutSideSDF` on the flow, absent = on, and the SDF values from the chain over the master. A template
  without them gets the frame inserted on a `UseSDFEffect` part. Core's values: `EmissionColor`
  0 over the JSON's 12 (the game renders it with 0), `UseAOBaseColor` off (AO is 0 on Core, and
  the template's 0.45 would darken the orb), the images the JSON leaves unset stay empty.

Every PBR part: a static switch of the core the chain does not name is off (Core's
`Use_Detail_Base` / `_Dust`), not the template's on (`values.ABSENT_OFF`). No outlines on any of
them (too large). Built: the Body1 / Body6 and Core permutations. Every switch outside them
(Head1/2's flow edge and rim, `UseExtraMask`) is reported, not built. Lighting is the scene's,
left to the user.
"""

import bpy

from .. import heart, routing, textures, values
from ...core import json_read, multi, naming
from . import monster
from ...core import reroute

TEMPLATE = routing.MONSTER_PBR
MAIN = "NG_Shader_MonsterPBR"
CATEGORY = "material"
# The switches the built permutation (Body1 / Body6) answers; any other on is reported.
BUILT_SWITCHES = {
    "UsePBRMask", "UseEffectMaterial", "UseNoise", "UseSecond", "Use_RimLight",
    "Use_Detail_Base", "Use_Detail_Base_NormalBlend", "Use_NormalBlend_Detail", "Use_Detail_Dust",
    "Use_Detail_Dust_ColorBlend", "Use_Detail_Dust_MetallicBlend",
    "Use_Detail_Dust_NormalBlend", "Use_Detail_Dust_RoughnessBlend", "Use_NormalBlend_Dust",
    "Use_MachineWaveWPO", "UseSDFEffect", "UseXingHenEffect", "UseOutSideSDF",
}

# Core: the SDF term.
SDF_SWITCH, XINGHEN_SWITCH = "UseSDFEffect", "UseXingHenEffect"
OUTSIDE_SWITCH = "UseOutSideSDF"     # the flow group only; absent = on
SDF_FLOW, SDF_ADD = "NG_MonsterSDFFlow", "NG_SDFEmissiveAdd"
SDF_FRAME = "SDF flow (Core)"
CORE_VALUES = {"EmissionColor": (0.0, 0.0, 0.0, 1.0), "UseAOBaseColor": False}
SDF_ADD_FIXED = {"SDFFlowIntensity": 1.0}          # a name of the addon's own; the game's constant has none
# Compiled into the master, not an MI parameter.
COMMON_NOISE = "Client/Content/Aki/Character/Role/CommonTexture/Monster/CommonNoise"
FLOW_LINKS = (("MainTex", "Alpha", "Main Color Alpha"), ("Normal_Tex", "Color", "Normal Map (_N)"),
              ("Normal_Tex", "Alpha", "Normal Map Alpha"))

# The Second's Titan rules.
SECOND_ON = ("UseCustomTime", "UseUV1Weight")
TIME_NODE, TIME_OUT, TIME_IN = "GeometryNodeInputSceneTime", "Seconds", "Time"
PROGRESS, PROGRESS_KEY = "Effect_Progress", "Effect_Progress"
PROGRESS_INVENTED = -0.5        # the template's value when no JSON carries one
MASK_POWER = "EffectMaskPower"
MASK_POWER_NODE = "1 - Effect_Progress"
RT0 = "RT0 Floor"

# The body WPO.
WPO_GROUP = "GN_MachineWaveBodyWPO"
WPO_SWITCH = "Use_MachineWaveWPO"
COLOR_ATTRIBUTE = "COL0"
WPO_FIXED = {"Color Attribute": COLOR_ATTRIBUTE, "UnitScale": 0.01}


def names(ctx):
    return [name for name in ctx.json if routing.is_monster_pbr(ctx.json[name])]


# ------------------------------------------------------------------------- stage 5

def prepare(ctx):
    """The template from the shader .blend, before the materials are copied from it; the permutations not built."""
    ctx.monster_pbr_template = None
    found = names(ctx)
    if not found:
        return None
    template = naming.find(bpy.data.materials, TEMPLATE) or heart.append_material(
        ctx, TEMPLATE, CATEGORY, "the PBR monster parts are left alone", source=ctx.shader_blend)
    ctx.monster_pbr_template = template
    ctx.monster_pbr_groups = {}
    if any(ctx.json[name].switches.get(SDF_SWITCH) for name in found):
        groups = {g: naming.find(bpy.data.node_groups, g) for g in (SDF_FLOW, SDF_ADD)}
        wanted = [g for g, found_group in groups.items() if found_group is None]
        if wanted:
            groups.update(multi.append_groups(ctx.shader_blend, wanted, ctx.report, "effect"))
        ctx.monster_pbr_groups = {g: v for g, v in groups.items() if v is not None}
    for name in found:
        switches = ctx.json[name].switches
        # A Second without `UseEffectMaterial` is already reported by second_rim.
        extra = sorted(k for k, on in switches.items() if on and k not in BUILT_SWITCHES)
        if extra:
            ctx.report.warn(CATEGORY, "%s: permutation not built: %s"
                                      % (name, ", ".join(extra)))
    return template


# ------------------------------------------------------------------------- stage 6

def scene_time(ctx, material, anchor):
    tree = material.node_tree
    node = next((n for n in tree.nodes if n.bl_idname == TIME_NODE), None)
    if node is None:
        node = tree.nodes.new(TIME_NODE)
        node.location = (anchor.location.x - 300, anchor.location.y - 400)
    return node


def progress_value(material_json):
    """`Effect_Progress` from the chain, else the master's default, else the template's -0.5
    (reported)."""
    value = material_json.scalars.get(PROGRESS_KEY)
    if value is not None:
        return float(value), "json"
    master = json_read.master_defaults(material_json) or {}
    if PROGRESS_KEY in master.get("scalars", {}):
        return float(master["scalars"][PROGRESS_KEY]), "master"
    return PROGRESS_INVENTED, None


def second(ctx, name, material, node):
    """The Titan rules on one built `NG_SecondEffect`."""
    tree = material.node_tree
    where = "%s/%s" % (material.name, node.node_tree.name)
    for socket in SECOND_ON:
        if socket in node.inputs:
            node.inputs[socket].default_value = True
        else:
            ctx.report.warn("effect", "%s has no %s" % (where, socket))
    if TIME_IN in node.inputs:
        tree.links.new(scene_time(ctx, material, node).outputs[TIME_OUT], node.inputs[TIME_IN])
    if MASK_POWER not in node.inputs:
        ctx.report.warn("effect", "%s has no %s, so %s drives nothing"
                                  % (where, MASK_POWER, PROGRESS))
        return
    value, source = progress_value(ctx.json[name])
    if source is None:
        ctx.report.warn("effect", "%s: no %s in the chain or the master; the template's %s"
                                  % (where, PROGRESS, PROGRESS_INVENTED))
    progress = tree.nodes.get(PROGRESS) or tree.nodes.new("ShaderNodeValue")
    progress.name = progress.label = PROGRESS
    progress.outputs[0].default_value = value
    progress.location = (node.location.x - 500, node.location.y - 200)
    invert = tree.nodes.get(MASK_POWER_NODE) or tree.nodes.new("ShaderNodeMath")
    invert.name = invert.label = MASK_POWER_NODE
    invert.operation = "SUBTRACT"
    invert.inputs[0].default_value = 1.0
    invert.location = (node.location.x - 300, node.location.y - 200)
    tree.links.new(progress.outputs[0], invert.inputs[1])
    tree.links.new(invert.outputs[0], node.inputs[MASK_POWER])


def core_values(ctx, name, material, main):
    """Core's values over the chain's."""
    colour = ctx.json[name].colors.get("EmissionColor")
    for socket_name, value in CORE_VALUES.items():
        if socket_name in main.inputs:
            values.set_socket(main.inputs[socket_name], value)
    if colour is not None and any(float(c) for c in tuple(colour)[:3]):
        ctx.report.warn("value", "%s: EmissionColor %s in the JSON, written 0 -- the game renders "
                                 "it with 0 and the band is not compiled on Core"
                        % (material.name, tuple(round(float(c), 3) for c in tuple(colour)[:3])))


def noise_zone(ctx, tree, frame):
    """The CommonNoise closure zone (Color + Alpha), its image the master's compiled one."""
    path = json_read.resolve_texture(COMMON_NOISE, ctx.export_root)
    image = textures.load_image(path, ctx.report) if path is not None else None
    if image is None:
        ctx.report.warn("texture", "no %s.png in the export, so the Core SDF has no noise"
                                   % COMMON_NOISE.rsplit("/", 1)[-1])
    else:
        textures.set_colorspace(image, textures.SRGB)
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    closure_in = tree.nodes.new("NodeClosureInput")
    closure_out = tree.nodes.new("NodeClosureOutput")
    closure_in.pair_with_output(closure_out)
    closure_out.define_signature = False
    closure_out.input_items.new("VECTOR", "Vector")
    closure_out.output_items.new("RGBA", "Color")
    closure_out.output_items.new("FLOAT", "Alpha")
    tex = tree.nodes.new("ShaderNodeTexImage")
    closure_in.name = closure_in.label = "CommonNoise Closure Input"
    tex.name = tex.label = "CommonNoise"
    closure_out.name = closure_out.label = "CommonNoise Closure"
    tex.image = image
    tex.interpolation, tex.extension, tex.projection = "Linear", "REPEAT", "FLAT"
    tree.links.new(closure_in.outputs["Vector"], tex.inputs["Vector"])
    tree.links.new(tex.outputs["Color"], closure_out.inputs["Color"])
    tree.links.new(tex.outputs["Alpha"], closure_out.inputs["Alpha"])
    for node in (closure_in, tex, closure_out):
        node.parent = frame
    return closure_out


def group_of(ctx, tree, name, frame):
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = ctx.monster_pbr_groups[name]
    node.name = node.label = name
    node.parent = frame
    return node


def write_view(ctx, node, view, handled, where):
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    if missed:
        ctx.report.warn("effect", "%s kept %d default(s): %s" % (where, len(missed),
                                                                ", ".join(missed)))


def sdf_nodes(material):
    """The template's own `NG_MonsterSDFFlow` / `NG_SDFEmissiveAdd` nodes, or (None, None)."""
    found = {}
    for node in material.node_tree.nodes:
        if node.type == "GROUP" and node.node_tree is not None:
            found.setdefault(naming.strip_suffix(node.node_tree.name), node)
    return found.get(SDF_FLOW), found.get(SDF_ADD)


def sdf_values(ctx, name, material, flow, add):
    """The switches from the chain either way, the rest by name over the master."""
    switches = ctx.json[name].switches
    handled = set()
    for node in (flow, add):
        for switch in (SDF_SWITCH, XINGHEN_SWITCH):
            if switch in node.inputs:
                node.inputs[switch].default_value = bool(switches.get(switch))
                handled.add(switch)
    if OUTSIDE_SWITCH in flow.inputs:
        flow.inputs[OUTSIDE_SWITCH].default_value = bool(switches.get(OUTSIDE_SWITCH, True))
        handled.add(OUTSIDE_SWITCH)
    for socket_name, value in SDF_ADD_FIXED.items():
        values.set_socket(add.inputs[socket_name], value)
    view = json_read.with_master_defaults(ctx.json[name])
    write_view(ctx, flow, view, handled, "%s/%s" % (material.name, SDF_FLOW))
    write_view(ctx, add, view, handled | set(SDF_ADD_FIXED), "%s/%s" % (material.name, SDF_ADD))


def sdf(ctx, name, material, main):
    """The SDF flow frame and the relink of `RT0 Floor`."""
    missing = [g for g in (SDF_FLOW, SDF_ADD) if g not in ctx.monster_pbr_groups]
    if missing:
        ctx.report.warn("effect", "%s: %s not in %s, so Core has no SDF term"
                                  % (material.name, ", ".join(missing), ctx.shader_blend.name))
        return False
    tree = material.node_tree
    rt0 = tree.nodes.get(RT0)
    target = rt0.inputs[0] if rt0 is not None else None
    if target is None or not target.is_linked:
        ctx.report.warn("effect", "%s has no linked %s, so Core has no SDF term"
                                  % (material.name, RT0))
        return False
    source = reroute.source(target)
    frame = tree.nodes.new("NodeFrame")
    frame.name = frame.label = SDF_FRAME
    closure = noise_zone(ctx, tree, frame)
    flow = group_of(ctx, tree, SDF_FLOW, frame)
    add = group_of(ctx, tree, SDF_ADD, frame)
    time = scene_time(ctx, material, main)
    for node_name, output, socket in FLOW_LINKS:
        image = tree.nodes.get(node_name)
        if image is not None and socket in flow.inputs:
            tree.links.new(image.outputs[output], flow.inputs[socket])
    tree.links.new(time.outputs[TIME_OUT], flow.inputs[TIME_IN])
    tree.links.new(closure.outputs[0], flow.inputs["CommonNoise"])
    tree.links.new(source, add.inputs["Emission"])
    for output in ("SDF Weight", "SDF Flow"):
        tree.links.new(flow.outputs[output], add.inputs[output])
    tree.links.new(add.outputs["Emission"], target)
    x, y = main.location.x, main.location.y
    for node, dx, dy in ((closure, -100, -900), (flow, 300, -700), (add, 600, -500),
                         (tree.nodes.get("CommonNoise"), -350, -900),
                         (tree.nodes.get("CommonNoise Closure Input"), -600, -900)):
        if node is not None:
            node.location = (x + dx, y + dy)
    return True


def run(ctx):
    """Stage 6, after `second_rim.run` -- material settings, the Second's Titan rules, Core's
    values and SDF term. The absent static switches are set off by `values.run`."""
    from .. import second_rim
    done = []
    for name in names(ctx):
        material = ctx.materials.get(name)
        if material is None or material.node_tree is None:
            continue
        # One-sided (the draw culls back faces), opaque, Dithered.
        material.use_backface_culling = True
        material.surface_render_method = "DITHERED"
        node = second_rim.nodes_of(material).get(second_rim.SECOND)
        if node is not None:
            second(ctx, name, material, node)
        main = values.group_node(material, MAIN)
        core = ctx.json[name].switches.get(SDF_SWITCH)
        if main is not None and core:
            core_values(ctx, name, material, main)
        flow, add = sdf_nodes(material)
        if (flow is None or add is None) and main is not None and core \
                and sdf(ctx, name, material, main):
            flow, add = sdf_nodes(material)
            ctx.report.note("effect: %s inserted on %s" % (SDF_FRAME, material.name))
        if flow is not None and add is not None:
            sdf_values(ctx, name, material, flow, add)
        elif core:
            ctx.report.warn("effect", "%s turns UseSDFEffect on, but no SDF term was built"
                                      % material.name)
        done.append(routing.part_of(name) or name)
    if done:
        ctx.report.note("material: %s on %s" % (TEMPLATE, ", ".join(done)))
    return done


# ------------------------------------------------------------------------- stage 7

def float_col0(ctx, obj):
    """`COL0` as FLOAT_COLOR holding the values Blender reads from the byte one."""
    mesh = obj.data
    attribute = mesh.color_attributes.get(COLOR_ATTRIBUTE)
    if attribute is None:
        return False
    if attribute.data_type == "FLOAT_COLOR":
        return True
    domain = attribute.domain
    count = len(attribute.data)
    colours = [0.0] * (count * 4)
    attribute.data.foreach_get("color", colours)
    active = mesh.color_attributes.active_color_name == COLOR_ATTRIBUTE
    render = mesh.color_attributes.render_color_index == list(mesh.color_attributes).index(
        attribute)
    mesh.color_attributes.remove(attribute)
    made = mesh.color_attributes.new(COLOR_ATTRIBUTE, "FLOAT_COLOR", domain)
    made.data.foreach_set("color", colours)
    if active:
        mesh.color_attributes.active_color = made
    if render:
        mesh.color_attributes.render_color_index = list(mesh.color_attributes).index(made)
    return True


def wpo_group(ctx):
    found = naming.find(bpy.data.node_groups, WPO_GROUP)
    if found is not None:
        return found
    return multi.append_groups(ctx.shader_blend, [WPO_GROUP], ctx.report,
                               "modifier").get(WPO_GROUP)


def add_modifiers(ctx):
    """Stage 7, from `modifiers.add_modifiers` before the outlines: `COL0` float on every PBR
    part, then `GN_MachineWaveBodyWPO` where the chain turns `Use_MachineWaveWPO` on."""
    made = []
    found = names(ctx)
    for name in found:
        obj = mesh_split_object(ctx, name)
        if obj is None:
            continue
        has_col0 = float_col0(ctx, obj)
        if not ctx.json[name].switches.get(WPO_SWITCH):
            continue
        if not has_col0:
            ctx.report.warn("modifier", "%s turns %s on, but %s has no %s"
                                        % (name, WPO_SWITCH, obj.name, COLOR_ATTRIBUTE))
            continue
        group = wpo_group(ctx)
        if group is None:
            ctx.report.warn("modifier", "%s is not in %s, so %s does not move"
                                        % (WPO_GROUP, ctx.shader_blend.name, obj.name))
            continue
        modifier = obj.modifiers.new(name=WPO_GROUP, type="NODES")
        modifier.node_group = group
        monster.fill(ctx, modifier, ctx.json[name], "%s/%s" % (obj.name, WPO_GROUP),
                     fixed=WPO_FIXED)
        made.append(modifier)
    if made:
        ctx.report.note("modifier: %s on %s" % (WPO_GROUP,
                                                 ", ".join(m.id_data.name for m in made)))
    return made


def mesh_split_object(ctx, name):
    from ...importer import mesh_split
    return mesh_split.object_for(ctx, name)
