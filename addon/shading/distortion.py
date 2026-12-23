"""Fire distortion -- Zanni's `Hair1_FX` shell as the compendium's `WW - Distortion`, split off
into the scene's `Distortion` collection with a `GN_FireDistortionWPO` modifier, and the
scene switches that render it.

Stage by stage:

    stage 5  `prepare`      -- append `WW - Distortion`, the template the material stage copies
                               onto every distortion JSON (`routing.is_distortion`), and the GN group
    stage 6  `write_values` -- name matches onto the copy's two groups
    stage 7  `separate`     -- after the bangs split: the distortion faces into their own
                               object in `Distortion`, Armature + GN_FireDistortionWPO only
    stage 7  `scene_state`  -- from the whole scene, like glass: while any object writes the
                               `DistortionOffset` AOV, the `Distortion` collection renders in
                               `Complete`, ray tracing is on and the `WW_Distortion` entry runs
                               for the viewport and for rendering

Every writer draws through `NG_DistortionWriter`: a pass-through refraction (IOR 1) on a small share
of its samples (`Coverage`, 0.1), so what is behind it keeps nine tenths of its light and still
reaches the compositor, plus the `DistortionCoverage` AOV, which the compositor divides back out of
the offset. A file whose compositor still reads the `Distortion` view layer keeps the older route.
"""


import bpy

from . import fur, fx, heart, routing, values
from ..core import modifiers, naming

WPO_GROUP = "GN_FireDistortionWPO"
COLLECTION = "Distortion"
LAYER = "Distortion"
COMPLETE = "Complete"
OBJECT_SUFFIX = "_Distortion"
AOV = "DistortionOffset"
COVERAGE_AOV = "DistortionCoverage"
WRITER_GROUP = "NG_DistortionWriter"
WRITER_NODE = "Distortion Writer"
COVERAGE = 0.1
# Ray tracing for the writers' pass-through refraction, and the values it replaced (kept on the scene).
TRACE_THICKNESS = 2.0
PREVIOUS_TRACE = "ww_distortion_prev_trace"
COMPOSITOR_SWITCH = "UseDistortion"
COMPOSITOR_EFFECT = "WW_Distortion"      # the compositor stack entry (compositor.switch)
VALUE_GROUPS = ("NG_FireDistortion_UV", "NG_FireDistortion")
# Inputs no JSON carries: the camera's, the template's values kept. A note, not a warning.
EXPECTED_MISSES = ("HalfFOV", "ViewSizeX", "UnitScale")
# The modifier's inputs.
MATERIAL_INPUT = "Material"
FLOW_TEX = "FlowTex"
# The material copy's normal-map node and the JSON texture it takes.
NORMAL_NODE, NORMAL_KEY = "Normal Tex", "Normal"
# The modifier's UV attribute inputs, checked against the mesh's UV maps.
ATTRIBUTES = ("UV0 Attr", "UV2 Attr")


def sources(ctx):
    """The worn distortion JSONs, by material name."""
    return [name for name in ctx.json if routing.is_distortion(ctx.json[name])]


# ------------------------------------------------------------------------------ the template

def prepare(ctx):
    """The template and the GN group, once, before the material stage copies the template."""
    ctx.distortion_template = None
    ctx.distortion_groups = {}
    if not sources(ctx):
        return None
    ctx.distortion_template = heart.append_material(
        ctx, routing.DISTORTION, "effect", "the distortion material keeps the hair template")
    from . import effect_compendium
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is not None:
        ctx.distortion_groups = fx.append_groups(ctx, compendium, {WPO_GROUP})
    return ctx.distortion_template


# ------------------------------------------------------------------------------ values

def write_values(ctx):
    """Name matches onto the copy's groups; the rest keeps the template's values."""
    from . import fire_hair
    for name in sources(ctx):
        material = ctx.materials.get(name)
        if material is None:
            continue
        for group in VALUE_GROUPS:
            node = values.group_node(material, group)
            if node is None:
                ctx.report.warn("effect", "%s has no %s node" % (material.name, group))
                continue
            where = "%s/%s" % (material.name, group)
            _written, missed = values.write_matches(node, ctx.json[name], report=ctx.report,
                                                    where=where)
            # A model's recorded values (data/fire_values.json) where the JSON says nothing.
            taken = fire_hair.write_captured(
                ctx, node, fire_hair.captured(ctx, "distortion").get("groups", {}).get(group),
                where, only=missed)
            report_misses(ctx, where, [m for m in missed if m not in taken])
        normal_image(ctx, name, material)
        # And the recorded material settings (Lupa: backface culling).
        for setting, value in (fire_hair.captured(ctx, "distortion").get("settings")
                               or {}).items():
            if hasattr(material, setting):
                setattr(material, setting, value)


def table_entry(ctx):
    from . import fire_hair
    return fire_hair.entry_for(ctx).get("distortion") or {}


def json_image(ctx, path, like):
    """A JSON-named file, loaded with the colour space of the template image it replaces and
    Channel Packed alpha."""
    from . import materials, textures
    image = materials.image_at(ctx, path) or textures.load_image(path, ctx.report)
    if image is None:
        return None
    if like is not None:
        textures.set_colorspace(image, like.colorspace_settings.name)
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    ctx.images[textures.key(path)] = image
    return image


def normal_image(ctx, name, material):
    """The copy's `Normal Tex` from the JSON's `Normal` (Lupa's
    `T_Normal_12001`; Zani's names the template's own `T_Normal_001`)."""
    node = material.node_tree.nodes.get(NORMAL_NODE)
    path = ctx.json[name].resolved.get(NORMAL_KEY)
    if node is None or path is None:
        if ctx.json[name].textures.get(NORMAL_KEY):
            ctx.report.warn("effect", "%s: no %s node or no %s on disk; the template's "
                                      "normal stays" % (material.name, NORMAL_NODE, NORMAL_KEY))
        return None
    image = json_image(ctx, path, node.image)
    if image is not None:
        node.image = image
    return image


def report_misses(ctx, where, missed):
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("effect", "%s kept %d default(s): %s"
                                  % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("effect: %s -- no JSON carries %s, as expected"
                        % (where, ", ".join(expected)))


# ------------------------------------------------------------------------------ the shell object

def scene_collection(scene):
    """The scene's own `Distortion` collection, from the template scene, or None."""
    return next((c for c in scene.collection.children_recursive
                 if naming.strip_suffix(c.name) == COLLECTION), None)


def flow_image(ctx):
    """`T_Tile_21001`, the image in the fire hair's `FlowTex` closure."""
    from . import fire_hair
    for name in getattr(ctx, "fire_hair", None) or {}:
        image = fire_hair.flow_image(ctx.materials[name])
        if image is not None:
            return image
    return None


def fill_modifier(ctx, name, modifier, obj):
    """Material, FlowTex, the UV attributes checked, then name matches."""
    from . import fire_hair
    where = "%s/%s" % (obj.name, modifier.name)
    missed = []
    for item in fur.input_items(modifier.node_group):
        key = item.identifier
        if item.socket_type == "NodeSocketGeometry":
            continue
        if item.name == MATERIAL_INPUT:
            modifiers.set_input(modifier, key, ctx.materials[name])
        elif item.name == FLOW_TEX:
            # The JSON's FlowTex where the table says so (Lupa's T_Tile_20003);
            # otherwise the fire hair's, as Zani's distortion uses.
            path = ctx.json[name].resolved.get(FLOW_TEX)
            image = (json_image(ctx, path, flow_image(ctx)) if path is not None
                     and table_entry(ctx).get("flow_from_json") else None) or flow_image(ctx)
            if image is None:
                ctx.report.warn("effect", "%s: no fire-hair FlowTex image to give it" % where)
            else:
                modifiers.set_input(modifier, key, image)
        elif item.name in ATTRIBUTES:
            attribute = modifiers.get_input(modifier, key)
            if attribute not in obj.data.uv_layers:
                ctx.report.warn("effect", "%s.%s names %s, which %s does not have"
                                          % (where, item.name, attribute, obj.name))
        else:
            value = values.value_for(fire_hair._Socket(item), ctx.json[name], item.name)
            if value is values.MISSING:
                missed.append(item.name)
                continue
            written = (tuple(float(v) for v in value[:3])
                       if item.socket_type == "NodeSocketVector" else float(value))
            modifiers.set_input(modifier, key, written)
            got = modifiers.get_input(modifier, key)
            if not fire_hair.close(got, written):
                ctx.report.warn("effect", "%s.%s would not take %s and holds %s"
                                          % (where, item.name, written, got))
    taken = fire_hair.write_captured_modifier(
        ctx, modifier, fire_hair.captured(ctx, "distortion").get("modifier", {}).get(WPO_GROUP),
        where, only=missed)
    report_misses(ctx, where, [m for m in missed if m not in taken])


def separate(ctx):
    """After the bangs split: each distortion material's faces into an object of their own in the
    scene's `Distortion` collection. It keeps the Armature, loses every geometry-node modifier
    the mesh had (no light vectors, fur, fire hair or outline on a distortion shell), and gets
    one `GN_FireDistortionWPO`, off in the viewport. Returns the objects made."""
    from ..importer import finish, mesh_split
    made = []
    for name in sources(ctx):
        material = ctx.materials.get(name)
        # The per-material split has already made the material's faces an object of their own.
        obj = mesh_split.object_for(ctx, name) if material else None
        if obj is None:
            continue
        home = scene_collection(ctx.scene)
        if home is None:
            ctx.report.warn("effect", "the scene has no %s collection, so %s stays with the "
                                      "character" % (COLLECTION, obj.name))
            continue
        for modifier in [m for m in obj.modifiers if m.type == "NODES"]:
            modifiers.remove(obj, modifier)
        finish.move(obj, home)

        group = (getattr(ctx, "distortion_groups", None) or {}).get(WPO_GROUP)
        if group is None:
            ctx.report.warn("effect", "%s is not in the file, so %s has no %s"
                                      % (WPO_GROUP, obj.name, WPO_GROUP))
        else:
            modifier = obj.modifiers.new(name=WPO_GROUP, type="NODES")
            modifier.node_group = group
            fill_modifier(ctx, name, modifier, obj)
            modifier.show_viewport = False
        if not obj.data.polygons:
            ctx.report.warn("effect", "%s came out with no faces" % obj.name)
        made.append(obj)
        ctx.report.note("effect: %s split off into %s, in %s"
                        % (material.name, obj.name, home.name))
    ctx.distortion = made
    return made


# ------------------------------------------------------------------------------ the writer

WRITER_DESCRIPTIONS = {
    "Offset": "The screen offset this surface writes. Blender-side control.",
    "Coverage": "Share of the samples the writer draws on; the compositor divides it back out. Lower dims what "
                "is behind less but needs more samples. Blender-side control.",
}


def build_writer_group(name=WRITER_GROUP):
    """`NG_DistortionWriter`: Mix(Transparent, Refraction IOR 1) by Coverage where the offset is not zero, never
    in shadow rays, and the `DistortionCoverage` AOV (white). The same graph the compendium carries."""
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    group.description = ("Draws a distortion surface on a small share of its samples as a see-through refraction, "
                         "and marks where it drew, so the compositor can shift what is behind it.")
    face = group.interface
    offset = face.new_socket("Offset", in_out="INPUT", socket_type="NodeSocketVector")
    coverage = face.new_socket("Coverage", in_out="INPUT", socket_type="NodeSocketFloat")
    coverage.default_value, coverage.min_value, coverage.max_value = COVERAGE, 0.0, 1.0
    offset.description, coverage.description = WRITER_DESCRIPTIONS["Offset"], WRITER_DESCRIPTIONS["Coverage"]
    face.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    nodes, links = group.nodes, group.links

    def node(kind, label, x, y, **settings):
        made = nodes.new(kind)
        made.name = made.label = label
        made.location = (x, y)
        for key, value in settings.items():
            setattr(made, key, value)
        return made

    entry = node("NodeGroupInput", "Group Input", -900, 0)
    length = node("ShaderNodeVectorMath", "Offset Length", -680, 80, operation="LENGTH")
    has = node("ShaderNodeMath", "Has Offset", -480, 80, operation="GREATER_THAN")
    has.inputs[1].default_value = 1e-5
    share = node("ShaderNodeMath", "Drawn Share", -280, 40, operation="MULTIPLY")
    path = node("ShaderNodeLightPath", "Light Path", -680, -200)
    lit = node("ShaderNodeMath", "Not Shadow", -480, -160, operation="SUBTRACT")
    lit.inputs[0].default_value = 1.0
    weight = node("ShaderNodeMath", "Writer Weight", -80, 0, operation="MULTIPLY")
    clear = node("ShaderNodeBsdfTransparent", "See Through", -80, -180)
    bend = node("ShaderNodeBsdfRefraction", "Pass Through", -80, -320)
    bend.inputs["IOR"].default_value = 1.0
    bend.inputs["Roughness"].default_value = 0.0
    mix = node("ShaderNodeMixShader", "Writer Mix", 160, -100)
    mark = node("ShaderNodeOutputAOV", "AOV " + COVERAGE_AOV, 160, 120)
    mark.aov_name = COVERAGE_AOV
    mark.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    out = node("NodeGroupOutput", "Group Output", 380, -100)
    links.new(entry.outputs["Offset"], length.inputs[0])
    links.new(length.outputs["Value"], has.inputs[0])
    links.new(has.outputs[0], share.inputs[0])
    links.new(entry.outputs["Coverage"], share.inputs[1])
    links.new(path.outputs["Is Shadow Ray"], lit.inputs[1])
    links.new(share.outputs[0], weight.inputs[0])
    links.new(lit.outputs[0], weight.inputs[1])
    links.new(weight.outputs[0], mix.inputs[0])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(bend.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs["Shader"])
    return group


def writer_group():
    """The file's `NG_DistortionWriter` (a compendium material may have brought it), else one built here."""
    found = naming.find(bpy.data.node_groups, WRITER_GROUP)
    return found if found is not None else build_writer_group()


def add_writer(material, offset_socket, output, location=(0.0, 0.0), parent=None, name=WRITER_NODE):
    """The writer between `offset_socket` and the output's Surface; the material Dithered with raytraced
    refraction, as the pass-through needs. Returns the group node."""
    tree = material.node_tree
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = writer_group()
    node.name = node.label = name
    node.location = location
    if parent is not None:
        node.parent = parent
    tree.links.new(offset_socket, node.inputs["Offset"])
    tree.links.new(node.outputs["Shader"], output.inputs["Surface"])
    material.surface_render_method = "DITHERED"
    material.use_raytrace_refraction = True
    return node


def has_writer(material):
    """The material draws through `NG_DistortionWriter` (not the older black surface)."""
    tree = material.node_tree if material is not None else None
    return tree is not None and any(n.type == "GROUP" and n.node_tree is not None
                                    and naming.same(n.node_tree.name, WRITER_GROUP) for n in tree.nodes)


# ------------------------------------------------------------------------------ scene state

def writes_distortion(material):
    tree = material.node_tree if material is not None else None
    return tree is not None and any(n.type == "OUTPUT_AOV" and n.aov_name == AOV
                                    for n in tree.nodes)


def distortion_materials(scene):
    found = []
    for obj in scene.objects:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material not in found and writes_distortion(slot.material):
                found.append(slot.material)
    return found


def _reads_coverage(tree, seen):
    """A group in the tree takes a `DistortionCoverage` input. Read from the interface, not from the Render Layers
    socket, which is gone while the AOV is taken off (`compositor.follow_aovs`)."""
    if tree is None or tree.name in seen:
        return False
    seen.add(tree.name)
    if any(item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == COVERAGE_AOV
           for item in tree.interface.items_tree):
        return True
    return any(getattr(node, "node_tree", None) is not None and _reads_coverage(node.node_tree, seen)
               for node in tree.nodes)


def one_layer(scene):
    """The scene's `WW_Distortion` takes `DistortionCoverage`: the one-layer route. False on a file whose
    compositor still reads the `Distortion` view layer."""
    from ..importer import compositor
    found = compositor.entry(scene, COMPOSITOR_EFFECT)
    return found is not None and _reads_coverage(found.node_group, set())


def check_scene(scene, report, single=None):
    """Warn about missing scene parts; never create them."""
    from ..importer import compositor
    single = one_layer(scene) if single is None else single
    name = COMPLETE if single else LAYER
    layer = scene.view_layers.get(name)
    wanted = (AOV, COVERAGE_AOV) if single else (AOV,)
    if layer is None:
        report.warn("effect", "the scene has no %s view layer" % name)
    else:
        held = compositor.layer_aovs(scene, layer)
        for aov in wanted:
            if held.get(aov) is None:
                report.warn("effect", "%s has no AOV named %s" % (name, aov))
    if compositor.group_nodes(scene) and not compositor.has_switch(scene, COMPOSITOR_EFFECT, COMPOSITOR_SWITCH):
        report.warn("effect", "the compositor has no %s entry and no %s input" % (COMPOSITOR_EFFECT, COMPOSITOR_SWITCH))


def complete_renders_collection(scene):
    """The `Distortion` collection rendered in `Complete`. Returns True when it changed."""
    from ..importer import finish
    complete, home = scene.view_layers.get(COMPLETE), scene_collection(scene)
    if complete is None or home is None:
        return False
    layer = finish.layer_for(complete.layer_collection, home)
    if layer is None or not layer.exclude:
        return False
    layer.exclude = False
    return True


def trace_on(scene):
    """Ray tracing on, screen method, thickness 2, for the pass-through refraction; the values it replaced kept
    once on the scene. Returns True when something changed."""
    import json
    eevee = getattr(scene, "eevee", None)
    if eevee is None:
        return False
    options = getattr(eevee, "ray_tracing_options", None)
    if PREVIOUS_TRACE not in scene:
        scene[PREVIOUS_TRACE] = json.dumps({
            "use": bool(eevee.use_raytracing), "method": str(eevee.ray_tracing_method),
            "thickness": float(getattr(options, "screen_trace_thickness", TRACE_THICKNESS))})
    changed = False
    if not eevee.use_raytracing:
        eevee.use_raytracing, changed = True, True
    if eevee.ray_tracing_method != "SCREEN":
        eevee.ray_tracing_method, changed = "SCREEN", True
    if options is not None and abs(options.screen_trace_thickness - TRACE_THICKNESS) > 1e-6:
        options.screen_trace_thickness, changed = TRACE_THICKNESS, True
    return changed


def trace_back(scene):
    """The values `trace_on` replaced, back on the scene (ray tracing stays on while the map's water refraction
    holds it). Returns True when there was something to give back."""
    import json
    eevee = getattr(scene, "eevee", None)
    if eevee is None or PREVIOUS_TRACE not in scene:
        return False
    try:
        held = json.loads(scene[PREVIOUS_TRACE])
    except (TypeError, ValueError):
        held = {}
    del scene[PREVIOUS_TRACE]
    from ..maps import map_water_refraction
    if map_water_refraction.PREV_ON in scene:
        return True
    eevee.use_raytracing = bool(held.get("use", eevee.use_raytracing))
    eevee.ray_tracing_method = held.get("method", eevee.ray_tracing_method)
    options = getattr(eevee, "ray_tracing_options", None)
    if options is not None and "thickness" in held:
        options.screen_trace_thickness = float(held["thickness"])
    return True


def scene_state(scene, report):
    """The whole scene decides. One-layer route: the `Distortion` collection renders in `Complete`, the
    `Distortion` view layer is not used, ray tracing is on and the `WW_Distortion` entry runs for the
    viewport and for rendering while any writer is present. Older compositor: the `Distortion` view layer
    and the entry move together, for rendering only. The window stays on whichever layer it shows."""
    from ..importer import compositor
    single = one_layer(scene)
    check_scene(scene, report, single)
    materials = distortion_materials(scene)
    present = bool(materials)
    layer = scene.view_layers.get(LAYER)
    if not single:
        if layer is not None:
            layer.use = present
        how = compositor.switch(scene, COMPOSITOR_EFFECT, COMPOSITOR_SWITCH, present)
        report.note("distortion: %s -- %s %s for rendering, compositor %s %s"
                    % ("present" if present else "absent", LAYER, "used" if present else "not used",
                       COMPOSITOR_EFFECT if how == "entry" else COMPOSITOR_SWITCH,
                       ("on for render" if present else "off") if how == "entry" else "= %d" % int(present)))
        if any(has_writer(m) for m in materials):
            report.warn("effect", "the shader file's %s still reads the %s view layer, so the distortion "
                                  "writers show at a tenth of their strength; update the shader file"
                                  % (COMPOSITOR_EFFECT, LAYER))
        return present
    if layer is not None:
        layer.use = False
    if present:
        complete_renders_collection(scene)
        trace_on(scene)
    else:
        trace_back(scene)
    found = compositor.entry(scene, COMPOSITOR_EFFECT)
    found.enable_for_preview = present
    compositor.switch(scene, COMPOSITOR_EFFECT, COMPOSITOR_SWITCH, present)
    report.note("distortion: %s -- %s rendered in %s, %s %s, ray tracing %s"
                % ("present" if present else "absent", COLLECTION, COMPLETE, COMPOSITOR_EFFECT,
                   "on for the viewport and render" if present else "off",
                   "on (screen)" if present else "as it was"))
    old = sorted(m.name for m in materials if not has_writer(m))
    if old:
        report.warn("effect", "%s still draw(s) the older black distortion surface, which shows black in %s; "
                              "update the effect compendium and import again" % (", ".join(old), COMPLETE))
    return present
