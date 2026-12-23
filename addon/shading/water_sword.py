"""The water sword: the blade (`M_Char_Com_WaterSword_Sword`) and the water ribbon (`M_Char_Com_WaterSword_Water`) of
the Leviathan's sword, on copies of the old character template.

Both masters are the `M_Char_Com` core with a white `MainTex`: what makes them water is a colour computed from
textures, a clip mask and a vertex offset. The compendium's groups compute them; this module puts them into the
template copy the material stage made, and puts the offset modifiers on the part objects.

* The colour takes the `MainTex` sample's place: the colour group's `Main Color` into the core's `Main Color (_D)`,
  `Main Color Alpha` unlinked at 1.
* Its `Coverage` replaces the core's `Opacity` on `NG_Translucency ▸ Opacity Mask`, `UseTranslucent` on, Dithered:
  the core's `Opacity` would scale the mask by the chain's `OpacityIntensity` a second time.
* The ribbon glows: `NG_Shader_Character_V1 ▸ Final` plus the group's `Emission` (node `RT0 Add`) into
  `NG_Translucency ▸ Color`.
* The core draws both faces (`TwoSided`) without PBR, matcap or normal map: the masters compile none of them,
  whatever the chain's switches say.
* The offset along the skinned normal is a geometry-node modifier on the part's own object, after the Armature
  (and the position-free `GN_LightVectors`), last in the stack: these parts have no outline.

Values are the chain's over the master's own defaults, by input name (a vector's fourth value in `<name> A`). Images
are the chain's, else the master's default, else, for the ribbon's trail and flipbook, the files the master samples
without a parameter. The guard (`Bashou`, on `MI_Char_WP`) and its outline stay on their usual paths.

    stage 5  `prepare`        -- which materials, the groups from the compendium
    stage 6  `run`            -- after the value pass: the nodes, links, images, values and settings
    stage 7  `add_modifiers`  -- from `modifiers.add_modifiers`, before the outlines
"""

from pathlib import Path

import bpy

from ..core import json_read, modifiers, naming
from . import effect_compendium, fire_hair, fur, routing, textures, values
from ..core import reroute

JIAN, SHUI = "jian", "shui"
MASTERS = {"M_Char_Com_WaterSword_Sword": JIAN, "M_Char_Com_WaterSword_Water": SHUI}
CORE = "NG_Shader_Character_V1"
TEMPLATES = (routing.OLD_CHARACTER,)

# Group node name -> node group, per master, in the order the colour flows.
GROUPS = {
    JIAN: (("Jian UV", "NG_WaterSwordJian_UV"), ("Jian UV2", "NG_WaterSwordJian_UV2"),
           ("Jian", "NG_WaterSwordJian")),
    SHUI: (("Shui UV", "NG_WaterSwordShui_UV"), ("Shui Trail", "NG_WaterSwordShui_TrailUV"),
           ("Shui", "NG_WaterSwordShui")),
}
COLOUR_NODE = {JIAN: "Jian", SHUI: "Shui"}
UV_MAPS = {JIAN: ("UV0", "UV2", "UV3"), SHUI: ("UV0", "UV2")}

# Image node -> JSON key. Two nodes of one key share the image (two taps of one texture).
IMAGES = {
    JIAN: (("DisturbanceTex", "DisturbanceTex"), ("MainWaterTex A", "MainWaterTex"),
           ("MainWaterTex B", "MainWaterTex"), ("DispersionTex", "DispersionTex"),
           ("WaterNoiseTex 1", "WaterNoiseTex"), ("WaterNoiseTex 2", "WaterNoiseTex"),
           ("Main_Tex", "Main_Tex"), ("R_AlphaMask_G_FlowMask", "R_AlphaMask_G_FlowMask")),
    SHUI: (("DistortNoise", "DistortNoise"), ("DistortNoiseDetailed", "DistortNoiseDetailed"),
           ("Trail", "Trail"), ("Flipbook", "Flipbook")),
}
# Textures the ribbon's master samples with no parameter: no MI can name them.
HARD_WIRED = {
    "Trail": "Client/Content/Aki/Render/Common/WaterSword/T_CVFX_Trail04.T_CVFX_Trail04",
    "Flipbook": "Client/Content/Aki/Render/Common/WaterSword/T_WaterSword_Filpbook_01.T_WaterSword_Filpbook_01",
}

# Links: (from node, output) -> (to node, input). `UV0`..`UV3` are the UV Map nodes, `time` the template's Scene Time,
# `col0` its vertex colour node, `core` the main group.
TIME, COL0 = "time", "col0"
LINKS = {
    JIAN: (
        ("UV0", "UV", "Jian UV", "UV0"), ("UV0", "UV", "Jian UV2", "UV0"),
        ("UV2", "UV", "Jian UV", "UV2"), ("UV2", "UV", "Jian UV2", "UV2"),
        ("UV3", "UV", "Jian UV2", "UV3"), ("UV3", "UV", "Jian", "UV3"),
        (TIME, "Seconds", "Jian UV", "Time"), (TIME, "Seconds", "Jian UV2", "Time"), (TIME, "Seconds", "Jian", "Time"),
        ("Jian UV", "Disturbance UV", "DisturbanceTex", "Vector"),
        ("DisturbanceTex", "Color", "Jian UV2", "Disturbance"),
        ("Jian UV", "Dispersion UV", "DispersionTex", "Vector"),
        ("Jian UV", "Foam UV 1", "WaterNoiseTex 1", "Vector"),
        ("Jian UV", "Foam UV 2", "WaterNoiseTex 2", "Vector"),
        ("Jian UV2", "Water UV A", "MainWaterTex A", "Vector"),
        ("Jian UV2", "Water UV B", "MainWaterTex B", "Vector"),
        ("Jian UV2", "Main_Tex UV", "Main_Tex", "Vector"),
        ("Jian UV2", "AlphaMask UV", "R_AlphaMask_G_FlowMask", "Vector"),
        ("MainWaterTex A", "Color", "Jian", "Water A"), ("MainWaterTex B", "Color", "Jian", "Water B"),
        ("DispersionTex", "Color", "Jian", "Dispersion"),
        ("WaterNoiseTex 1", "Color", "Jian", "Foam 1"), ("WaterNoiseTex 2", "Color", "Jian", "Foam 2"),
        ("Main_Tex", "Color", "Jian", "Main_Tex"), ("R_AlphaMask_G_FlowMask", "Color", "Jian", "AlphaMask"),
        ("Jian UV2", "k", "Jian", "k"), ("Jian UV2", "h", "Jian", "h"),
        (COL0, "Color", "Jian", "Vertex Color"),
    ),
    SHUI: (
        ("UV0", "UV", "Shui UV", "UV0"), ("UV0", "UV", "Shui Trail", "UV0"), ("UV0", "UV", "Shui", "UV0"),
        ("UV2", "UV", "Shui", "UV2"),
        (TIME, "Seconds", "Shui UV", "Time"),
        ("Shui UV", "DistortNoise UV", "DistortNoise", "Vector"),
        ("Shui UV", "DistortNoiseDetailed UV", "DistortNoiseDetailed", "Vector"),
        ("Shui UV", "Flipbook UV", "Flipbook", "Vector"),
        ("DistortNoise", "Color", "Shui Trail", "DistortNoise"),
        ("DistortNoiseDetailed", "Color", "Shui Trail", "DistortNoiseDetailed"),
        ("Shui UV", "u", "Shui Trail", "u"), ("Shui UV", "v", "Shui Trail", "v"),
        ("Shui Trail", "Trail UV", "Trail", "Vector"),
        ("Trail", "Color", "Shui", "Trail"), ("Flipbook", "Color", "Shui", "Flipbook"),
    ),
}
# Inputs no JSON carries (the foam pans are constants of the master's graph). A note, not a warning.
INVENTED = ("FoamPan1", "FoamPan2")

# The core and the end of the chain.
MAIN_COLOR, MAIN_ALPHA, FINAL = "Main Color (_D)", "Main Color Alpha", "Final"
COVERAGE, EMISSION = "Coverage", "Emission"
OPACITY_MASK, TRANSLUCENCY_COLOR = "Opacity Mask", "Color"
USE_TRANSLUCENT = values.USE_TRANSLUCENT
RT0_ADD = "RT0 Add"
# The core's switches as the masters compile them.
CORE_SWITCHES = (("TwoSided", True), ("UsePBR", False), ("UseMatCap", False), ("UseNormalMap", False))
FRAME = "WaterSword"
FRAME_LABEL = "Water Sword"

# The modifiers.
WPO_GROUPS = {JIAN: "GN_WaterSwordJianWPO", SHUI: "GN_WaterSwordShuiWPO"}
HELPER_GROUPS = ("GN_WS_NormalOffset",)
WPO_IMAGES = {JIAN: "WPO_Tex", SHUI: "DistortNoise"}     # the modifier's image input, by JSON key
WPO_ATTRIBUTES = ("UV0 Attr", "UV3 Attr")
EXPECTED_MISSES = ("UnitScale",)
# The local-time pair is Blender-side: off here (the scene's time), turned on and keyed by an effect block.
LOCAL_TIME = ("Use Local Time", "Local Time")


# ------------------------------------------------------------------------------ which materials

def master_of(material_json):
    """`jian` or `shui` for a chain that reaches one of the two masters, else None."""
    for parent in getattr(material_json, "parents", ()) if material_json is not None else ():
        found = MASTERS.get(naming.strip_suffix(Path(parent).stem))
        if found is not None:
            return found
    return None


def sword_materials(ctx):
    """{material name: `jian` / `shui`} for the materials the import made on the two masters."""
    found = {}
    for name, material_json in ctx.json.items():
        kind = master_of(material_json)
        if kind is None or name not in ctx.materials:
            continue
        template = routing.template_for(name, ctx.generations.of(name), material_json)
        if template not in TEMPLATES:
            ctx.report.warn("effect", "%s is on %s, but its template %s has no wiring for the water sword"
                                      % (name, next(m for m, k in MASTERS.items() if k == kind), template))
            continue
        found[name] = kind
    return found


def prepare(ctx):
    """Which materials, and their groups from the compendium (the offset modifiers' too)."""
    ctx.water_sword = {}
    ctx.water_sword_groups = {}
    found = sword_materials(ctx)
    if not found:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so the water sword keeps the plain template: %s"
                                  % (effect_compendium.COMPENDIUM, ", ".join(found)))
        return {}
    wanted = set(HELPER_GROUPS)
    for kind in set(found.values()):
        wanted |= {group for _node, group in GROUPS[kind]}
        wanted.add(WPO_GROUPS[kind])
    from . import fx
    groups = fx.append_groups(ctx, compendium, wanted)
    lacking = [name for name, kind in found.items()
               if any(group not in groups for _node, group in GROUPS[kind])]
    if lacking:
        ctx.report.warn("effect", "%s lacks the water sword groups, so %s keep the "
                                  "plain template" % (effect_compendium.COMPENDIUM, ", ".join(lacking)))
    ctx.water_sword = {name: kind for name, kind in found.items() if name not in lacking}
    ctx.water_sword_groups = groups
    return ctx.water_sword


# ------------------------------------------------------------------------------ images

def texture_path(ctx, material_json, key, written):
    """The file for a written texture path, looked up as the chain's own textures are."""
    return json_read.resolve_texture(written, ctx.export_root, getattr(material_json, "model_dir", None),
                                     getattr(material_json, "home_dirs", ()))


def chain_image(ctx, material_json, key, where):
    """The image the chain names for `key`, else its master's default, else the file the master samples without a
    parameter; loaded with the texture rules (colour space from its own JSON, Channel Packed). None when nothing
    names one or the export lacks the file (reported)."""
    path = (getattr(material_json, "resolved", None) or {}).get(key)
    written = material_json.textures.get(key)
    if path is None and not written:
        written = ((json_read.master_defaults(material_json) or {}).get("textures") or {}).get(key) \
            or HARD_WIRED.get(key)
    if path is None and written:
        path = texture_path(ctx, material_json, key, written)
    if path is None or not Path(path).is_file():
        if written:
            ctx.report.warn("texture", "%s: no file for %s (%s), so it stays empty"
                                       % (where, key, routing.clean_stem(written)))
        else:
            ctx.report.warn("texture", "%s: neither the chain nor its master names %s, so it stays empty"
                                       % (where, key))
        return None
    loaded = {textures.key(bpy.path.abspath(image.filepath)) for image in bpy.data.images if image.filepath}
    existing = textures.key(path) in loaded
    image = textures.load_image(Path(path), ctx.report)
    if image is not None and not existing:
        textures.apply_settings(image, path, ctx.report)
    return image


# ------------------------------------------------------------------------------ the material

def relink(tree, output, socket):
    reroute.unlink(tree, socket)
    tree.links.new(output, socket)


def vertex_colour_node(tree):
    node = tree.nodes.get("Vertex COL0")
    if node is not None and node.bl_idname == "ShaderNodeVertexColor":
        return node
    return next((n for n in tree.nodes if n.bl_idname == "ShaderNodeVertexColor" and n.layer_name == "COL0"), None)


def build(ctx, name, material, kind):
    """The UV Map, image and group nodes and their links, the albedo, coverage and (ribbon) glow links into the
    template's chain. Returns {node name: node}, or None when the template lacks what they hook into."""
    from . import weapon_fx
    tree = material.node_tree
    core = values.group_node(material, CORE)
    translucency = values.group_node(material, values.TRANSLUCENCY)
    time = weapon_fx.scene_time(material)
    col0 = vertex_colour_node(tree)
    lacking = [what for what, node in ((CORE, core), (values.TRANSLUCENCY, translucency), ("Scene Time", time),
                                       ("Vertex COL0", col0 if kind == JIAN else True)) if node is None]
    if lacking:
        ctx.report.warn("effect", "%s has no %s, so it keeps the plain template" % (material.name, ", ".join(lacking)))
        return None
    where = material.name
    frame = tree.nodes.new("NodeFrame")
    frame.name, frame.label = FRAME, FRAME_LABEL
    x0, y0 = core.location.x - 2600, core.location.y - 1400
    made = {TIME: time, COL0: col0}

    def place(node, node_name, column, row):
        node.name = node.label = node_name
        node.parent = frame
        node.location = (x0 + 360 * column, y0 - 260 * row)
        made[node_name] = node
        return node

    for row, uv in enumerate(UV_MAPS[kind]):
        node = place(tree.nodes.new("ShaderNodeUVMap"), uv, 0, row)
        node.uv_map = uv
    for column, (node_name, group_name) in enumerate(GROUPS[kind]):
        node = place(tree.nodes.new("ShaderNodeGroup"), node_name, 1 + 2 * column, 0)
        node.node_tree = ctx.water_sword_groups[group_name]
    for row, (node_name, key) in enumerate(IMAGES[kind]):
        node = place(tree.nodes.new("ShaderNodeTexImage"), node_name, 2 + 2 * (row % 2), 2 + row)
        node.interpolation, node.extension = "Linear", "REPEAT"
        node.image = chain_image(ctx, ctx.json[name], key, "%s/%s" % (where, node_name))

    for source, output, target, socket in LINKS[kind]:
        from_node, to_node = made.get(source), made.get(target)
        out = from_node.outputs.get(output) if from_node is not None else None
        into = to_node.inputs.get(socket) if to_node is not None else None
        if out is None or into is None:
            ctx.report.warn("effect", "%s: no %s.%s or %s.%s, so that link was not made"
                                      % (where, source, output, target, socket))
            continue
        tree.links.new(out, into)

    colour = made[COLOUR_NODE[kind]]
    # The computed colour at the MainTex sample's place, its alpha 1.
    relink(tree, colour.outputs["Main Color"], core.inputs[MAIN_COLOR])
    reroute.unlink(tree, core.inputs[MAIN_ALPHA])
    values.write(core.inputs[MAIN_ALPHA], 1.0)
    # The effect's coverage instead of the core's Opacity.
    relink(tree, colour.outputs[COVERAGE], translucency.inputs[OPACITY_MASK])
    if kind == SHUI:
        add = tree.nodes.new("ShaderNodeVectorMath")
        add.operation = "ADD"
        add.name = add.label = RT0_ADD
        add.location = (translucency.location.x - 220, translucency.location.y + 220)
        tree.links.new(core.outputs[FINAL], add.inputs[0])
        tree.links.new(colour.outputs[EMISSION], add.inputs[1])
        relink(tree, add.outputs["Vector"], translucency.inputs[TRANSLUCENCY_COLOR])
        made[RT0_ADD] = add
    return made


def write_values(ctx, name, material, kind, made):
    """The chain over its master's defaults onto each group's unlinked inputs, by name."""
    view = json_read.with_master_defaults(ctx.json[name])
    for node_name, _group in GROUPS[kind]:
        where = "%s/%s" % (material.name, node_name)
        _written, missed = values.write_matches(made[node_name], view, report=ctx.report, where=where)
        invented = [m for m in missed if m in INVENTED]
        missed = [m for m in missed if m not in INVENTED]
        if invented:
            ctx.report.note("effect: %s -- no JSON carries %s, the group's values stay" % (where, ", ".join(invented)))
        if missed:
            ctx.report.warn("effect", "%s kept %d default(s): %s" % (where, len(missed), ", ".join(missed)))


def settings(material):
    """The core as the masters compile it, the transparent branch open, dithered, both faces drawn."""
    core = values.group_node(material, CORE)
    for switch, value in CORE_SWITCHES:
        if switch in core.inputs and not core.inputs[switch].is_linked:
            values.write(core.inputs[switch], value)
    translucency = values.group_node(material, values.TRANSLUCENCY)
    if USE_TRANSLUCENT in translucency.inputs:
        values.write(translucency.inputs[USE_TRANSLUCENT], True)
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = False
    material.use_backface_culling_shadow = False


def run(ctx):
    """Per water-sword material: the nodes, links, images, values and settings. After the value pass, which writes the
    chain's switches onto the core that this then sets as the masters compile them."""
    found = getattr(ctx, "water_sword", None) or {}
    built = {}
    for name, kind in found.items():
        material = ctx.materials[name]
        made = build(ctx, name, material, kind)
        if made is None:
            continue
        write_values(ctx, name, material, kind, made)
        settings(material)
        built[name] = kind
    if built:
        ctx.report.note("effect: water sword on %s" % ", ".join(
            "%s (%s)" % (routing.part_of(n) or n, k) for n, k in built.items()))
    ctx.water_sword = built
    return built


# ------------------------------------------------------------------------------ the modifiers

def fill_modifier(ctx, name, kind, modifier, obj):
    """The image, the attribute names checked, then the chain over its master's defaults by name."""
    material_json = ctx.json[name]
    view = json_read.with_master_defaults(material_json)
    where = "%s/%s" % (obj.name, modifier.name)
    missed = []
    for item in fur.input_items(modifier.node_group):
        key = item.identifier
        if item.socket_type == "NodeSocketGeometry" or item.name in LOCAL_TIME:
            continue
        if item.socket_type == "NodeSocketImage":
            image = chain_image(ctx, material_json, item.name, where)
            if image is not None:
                modifiers.set_input(modifier, key, image)
            else:
                ctx.report.warn("modifier", "%s: no %s image, so the offset is 0" % (where, item.name))
        elif item.name in WPO_ATTRIBUTES:
            attribute = modifiers.get_input(modifier, key)
            if attribute not in obj.data.uv_layers:
                ctx.report.warn("modifier", "%s.%s names %s, which %s does not have"
                                            % (where, item.name, attribute, obj.name))
        else:
            value = values.value_for(fire_hair._Socket(item), view, item.name)
            if value is values.MISSING:
                missed.append(item.name)
                continue
            if item.socket_type == "NodeSocketBool":
                written = bool(value)
            elif item.socket_type == "NodeSocketVector":
                written = tuple(float(v) for v in tuple(value)[:3])
            else:
                written = float(value)
            modifiers.set_input(modifier, key, written)
            got = modifiers.get_input(modifier, key)
            if not fire_hair.close(got, written):
                ctx.report.warn("modifier", "%s.%s would not take %s and holds %s" % (where, item.name, written, got))
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("modifier", "%s kept %d default(s): %s" % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("modifier: %s -- no JSON carries %s, as expected" % (where, ", ".join(expected)))


def add_modifiers(ctx):
    """One `GN_WaterSword*WPO_<part>` on each water-sword part's own object. Called by `modifiers.add_modifiers`
    before `GN_Outlines`; these parts have no outline, so it is the last of their stack."""
    found = getattr(ctx, "water_sword", None) or {}
    groups = getattr(ctx, "water_sword_groups", None) or {}
    from ..importer import mesh_split
    made = []
    for name, kind in found.items():
        group = groups.get(WPO_GROUPS[kind])
        if group is None:
            ctx.report.warn("modifier", "%s is not in the file, so %s has no vertex offset" % (WPO_GROUPS[kind], name))
            continue
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        modifier = obj.modifiers.new(name=WPO_GROUPS[kind] + "_" + (routing.part_of(name) or name), type="NODES")
        modifier.node_group = group
        fill_modifier(ctx, name, kind, modifier, obj)
        made.append(modifier)
    if made:
        ctx.report.note("modifier: water sword offsets on %s" % ", ".join(m.id_data.name for m in made))
    return made


def wpo_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) in WPO_GROUPS.values()]
