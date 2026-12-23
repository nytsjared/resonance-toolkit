"""MilkWay -- the starry nebula some new-generation hair draws (`UseMilkWay`), from the compendium.

`NG_MilkWay` joins the colour chain at the character-specific place (`chain.py`): after
`NG_SecondEffect`, before `NG_SparkleEffect`. It adds the nebula and the rim stars to the colour,
reads the main group's `Albedo` and the material's scene time, and takes the hair's UV3, view and
vertex colour from `NG_MilkWay_Geo`, which comes with it in the frame copied from the compendium.

* Built on a material when it, or a material it can be swapped to (Toggle State, a material
  controller), turns `UseMilkWay` on. Values and textures come from that one; `UseMilkWay` follows
  the material shown, so the other state draws exactly what it drew before.
* Values are name matches over the master's defaults. `UseMilkWayWithStar` stays off where the
  chain does not set it.
* The two textures go into the frame's image nodes of the same names (or labels).
"""

import bpy

from . import effect_compendium, fx, routing, second_rim, values
from ..core import json_read, linked, naming, paths
from ..core import reroute

GROUP = "NG_MilkWay"
GEO = "NG_MilkWay_Geo"
FRAME = "MilkWay"
USE = "UseMilkWay"
WITH_STAR = "UseMilkWayWithStar"
MAIN = "NG_Shader_Character_V2"         # only new-generation hair compiles the nebula
ALBEDO = "Albedo"
TIME = "Time"
SCENE_TIME = "GeometryNodeInputSceneTime"
TEXTURES = ("MilkWay_Tex", "DisturebanceNoise_Tex")
QUIET = (WITH_STAR,)                    # most chains leave it unset; off is what the game draws
OFFSET = (300, 1800)                    # where the frame sits, from the main group


def sources_for(ctx):
    """{worn material: the MaterialJson MilkWay takes its values from}: the worn JSON when it
    turns `UseMilkWay` on, else the first material it can be swapped to that does."""
    from ..states import state_switch
    if ctx.model_path is None:
        return {}
    model_dir = paths.to_path(ctx.model_path).parent
    lent = getattr(ctx, "model_materials", None) or json_read.ModelMaterials()
    in_use = set(ctx.json)
    found = {}
    for name, material_json in ctx.json.items():
        if material_json.switches.get(USE):
            found[name] = material_json
            continue
        for other in state_switch.other_states(name, model_dir, lent, in_use,
                                               ctx.export_root, ctx.model_path):
            other_json = json_read.read_material(other, model_dir, ctx.export_root, None, lent)
            if other_json.switches.get(USE):
                found[name] = other_json
                ctx.report.note("effect: %s wears %s off; %s is built from %s, which has it on"
                                % (name, USE, GROUP, other))
                break
    return found


def prepare(ctx):
    """Who gets MilkWay, then the two groups and the frame's recipe, once."""
    ctx.milkway = sources_for(ctx)
    ctx.milkway_groups, ctx.milkway_recipe = {}, None
    if not ctx.milkway:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so %d material(s) got no %s"
                                  % (effect_compendium.COMPENDIUM, len(ctx.milkway), GROUP))
        ctx.milkway = {}
        return {}
    ctx.milkway_groups = fx.append_groups(ctx, compendium, {GROUP, GEO})
    ctx.milkway_recipe = read_recipe(ctx, compendium)
    return ctx.milkway


def read_recipe(ctx, compendium):
    """The compendium's `MilkWay` frame, read through a link, so nothing lands."""
    from . import glass
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            if glass.COMPENDIUM_MATERIAL not in source.materials:
                ctx.report.warn("effect", "%s holds no material %s, so %s was not built"
                                          % (effect_compendium.COMPENDIUM,
                                             glass.COMPENDIUM_MATERIAL, GROUP))
                return None
            target.materials = [glass.COMPENDIUM_MATERIAL]
        material = target.materials[0]
        library = material.library
        tree = material.node_tree
        frame = one_frame(tree)
        nodes = [n for n in tree.nodes if n.type != "FRAME"
                 and frame is not None and second_rim.root_frame(n) == frame]
        if second_rim.group_in({n.name: n for n in nodes}, GROUP) is None:
            ctx.report.warn("effect", "the compendium's %s frame holds no %s node (is the "
                                      "compendium older than the MilkWay groups?)" % (FRAME, GROUP))
            return None
        return second_rim.recipe_of(tree, nodes, FRAME)
    finally:
        linked.end(before)


def one_frame(tree):
    """The compendium's MilkWay frame: the top-level frame labelled (or named) `MilkWay` that
    holds an `NG_MilkWay` node; the one named exactly `MilkWay` first. One frame only, so a
    second copy left in the compendium is never rebuilt twice."""
    frames = [f for f in tree.nodes if f.type == "FRAME" and f.parent is None
              and (f.label or f.name) == FRAME]
    frames.sort(key=lambda f: f.name != FRAME)
    for frame in frames:
        if any(n.type == "GROUP" and n.node_tree is not None
               and naming.strip_suffix(n.node_tree.name) == GROUP
               and second_rim.root_frame(n) == frame for n in tree.nodes):
            return frame
    return None


def image_node(material, key):
    """The frame's image node for `key`, by name or label (a copied node may carry `.001`)."""
    return next((n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"
                 and key in (naming.strip_suffix(n.name), n.label)), None)


def scene_time(material, main, node):
    """The material's scene time: the socket that already feeds the main group's `Time`; else the
    Scene Time node the frame brought (already linked to `node`); else a new Scene Time node."""
    socket = main.inputs.get(TIME)
    if socket is not None and reroute.source(socket) is not None:
        return reroute.source(socket)
    if reroute.source(node.inputs[TIME]) is not None:
        return reroute.source(node.inputs[TIME])
    node = material.node_tree.nodes.new(SCENE_TIME)
    node.location = (main.location.x - 300, main.location.y - 600)
    return node.outputs[0]


def build(ctx, name, material):
    """The frame, `NG_MilkWay` in the colour chain, `Albedo` and `Time` linked. None, reported,
    when the material cannot take it."""
    from ..core import chain
    template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
    main = effect_compendium.main_group(material, template)
    if main is None or naming.strip_suffix(main.node_tree.name) != MAIN:
        ctx.report.warn("effect", "%s asks for %s, but its main group is %s, not %s; not built"
                                  % (material.name, GROUP,
                                     main.node_tree.name if main is not None else "missing", MAIN))
        return None
    anchor = (main.location.x + OFFSET[0], main.location.y + OFFSET[1])
    made = second_rim.build_frame(ctx, material, ctx.milkway_recipe, anchor,
                                  groups=ctx.milkway_groups)
    node = second_rim.group_in(made, GROUP)
    tree = material.node_tree
    if node is None or not chain.insert(material, main, node):
        ctx.report.warn("effect", "%s: %s could not join the colour chain; not built"
                                  % (material.name, GROUP))
        for made_node in made.values():
            tree.nodes.remove(made_node)
        return None
    if ALBEDO in main.outputs:
        tree.links.new(main.outputs[ALBEDO], node.inputs[ALBEDO])
    else:
        ctx.report.warn("effect", "%s: %s has no %s output, so the nebula is black"
                                  % (material.name, main.node_tree.name, ALBEDO))
    time = scene_time(material, main, node)
    tree.links.new(time, node.inputs[TIME])
    for spare in [n for n in made.values() if n.bl_idname == SCENE_TIME and not n.outputs[0].is_linked]:
        tree.nodes.remove(spare)        # the frame's own Scene Time, when the main group's is used
    return node


def fill(report, export_root, model_dir, material, node, source, on):
    """Values (the chain over its master's defaults) and textures from `source`; `UseMilkWay` from
    the material shown (`on`)."""
    where = "%s/%s" % (material.name, GROUP)
    view = json_read.with_master_defaults(source)
    _written, missed = values.write_matches(node, view, handled=(USE,), report=report, where=where)
    values.write(node.inputs[USE], bool(on))
    for key in TEXTURES:
        target = image_node(material, key)
        image, file_name = second_rim.load_texture(report, export_root, model_dir, source, key)
        if target is not None and image is not None:
            target.image = image
        elif target is not None:
            report.warn("effect", "%s: no file for %s (%s); that texture reads black"
                                  % (where, key, file_name or "none named"))
    missed = [m for m in missed if m not in QUIET]
    if missed:
        report.warn("effect", "%s kept %d default(s): %s" % (where, len(missed), ", ".join(missed)))


def run(ctx):
    """Per material that asks: frame, chain, links, values, textures."""
    built = {}
    if not getattr(ctx, "milkway", None) or getattr(ctx, "milkway_recipe", None) is None:
        ctx.milkway_nodes = built
        return built
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    for name, source in ctx.milkway.items():
        material = ctx.materials.get(name)
        if material is None:
            continue
        node = build(ctx, name, material)
        if node is None:
            continue
        on = bool(ctx.json[name].switches.get(USE))
        fill(ctx.report, ctx.export_root, model_dir, material, node, source, on)
        built[name] = on
    ctx.milkway_nodes = built
    if built:
        ctx.report.note("effect: %s on %s" % (GROUP, ", ".join(
            "%s (%s)" % (routing.part_of(n) or n, "on" if on else "off, the other state's")
            for n, on in sorted(built.items()))))
    return built


def node_of(material):
    return next((n for n in material.node_tree.nodes
                 if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def toggle(ctx, report):
    """A swap (Toggle State, Controller State): the moving material's MilkWay follows its new
    state. A state that turns it on brings its values and textures; one that does not only turns
    it off. `ctx` is the swap's own -- `materials` and `json` keyed by the new state."""
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    moved = []
    for new_source, material in ctx.materials.items():
        node = node_of(material) if material.node_tree else None
        if node is None:
            continue
        shown = ctx.json.get(new_source)
        on = bool(shown is not None and shown.switches.get(USE))
        if on:
            fill(report, ctx.export_root, model_dir, material, node, shown, True)
        else:
            values.write(node.inputs[USE], False)
        moved.append((new_source, on))
    for name, on in moved:
        report.note("effect: %s %s on %s" % (GROUP, "on" if on else "off", name))
    return moved
