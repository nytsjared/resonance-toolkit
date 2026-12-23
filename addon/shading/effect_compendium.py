"""The effects compendium, and the effect wired up from it here: XingHen.

The compendium is a second `.blend` of per-character and per-effect node groups. Its groups
attach **between the main shader group and whatever that group feeds**, which on a body is
`Translucency` and on a new-generation face is the Material Output directly. `Translucency`
is found by its node tree's name and never by its position in the chain, which is what makes
that safe: the chain grows here.

`XingHen` is the new-generation Tacet Mark, drawn inside the body shader rather than as the
separate `XingStar` material. A material gets it when its JSON says `UseXingHen` (on an eye,
`UseCharXingHen`) is true, and nothing else does.
"""

import bpy

from ..core import json_read, linked, naming, package, paths
from . import routing, values

# How report lines name the compendium. Its file is found by `compendium_path`, not by a fixed name.
COMPENDIUM = "the effect compendium"

XINGHEN_GROUP = "NG_XingHen"
XINGHEN_INPUT = "Albedo"     # the shaded colour goes in here
XINGHEN_OUTPUT = "Output"    # and comes back out with the mark on it
XINGHEN_NODE = "NG_XingHen"  # what the node is called in the material
# The star reaches NG_XingHen through a closure input of this name,
# from a closure zone around an image node; the zone is rebuilt from the compendium's own.
XINGHEN_STAR_INPUT = "XingStar"
STAR_FRAME = "Tacet Mark Star"  # the frame; its image node is `XingStar`
XINGHEN_ROTATION = "Rotation Angle (0-1) (S)"
XINGHEN_ROTATE_SWITCH = "UseRotate180UV"  # the static switch that compiles the mark's rotation in


def compendium_path(shader_blend, chosen=None):
    """The compendium the user confirmed, or the one in the shader `.blend`'s folder.

    Run Setup asks for it once, like the shader `.blend`, and remembers it. A script that
    passes none -- the headless tests -- gets the one beside the shader: the package's file name, the older
    file name, or else any `.blend` there that is marked as the compendium (`core/package.py`), so a renamed
    compendium is still found.
    """
    chosen = paths.to_path(chosen)
    if chosen is not None and chosen.is_file():
        return chosen
    return package.beside(shader_blend, package.COMPENDIUM)


def wants_xinghen(material_json):
    """The switch, and nothing else, decides (`UseCharXingHen` on an eye)."""
    return routing.uses_xinghen(material_json)


def append_group(ctx):
    """The compendium's `XingHen`, its dependencies folded in.

    ⚠ **Always from the compendium, never the one already in the file.** The shader
    `.blend` carries a `XingHen` of its own, inside `WW_XingStar` -- a different version: its output
    is `Color`/`Mask` where the compendium's is `Output`, and its rotation input is `Rotation`
    where the compendium spells it `Rotation Angle (0-1) (S)`, the name the JSONs use. Its
    interface differs, so `multi.append_groups` never folds the compendium's onto it; it
    arrives as `.001` and is tagged. A later character reuses the tagged one.
    The star comes in through the `XingStar` closure input, from `build_star`.
    """
    from ..core import multi
    compendium = compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("setup", "%s was not found, so the Tacet Mark was "
                                 "not built on any material" % COMPENDIUM)
        return None
    group = multi.append_groups(compendium, (XINGHEN_GROUP,), ctx.report).get(XINGHEN_GROUP)
    if group is None:
        ctx.report.warn("setup", "%s holds no node group named %s"
                                 % (COMPENDIUM, XINGHEN_GROUP))
    return group


# ----------------------------------------------------------------------------- the node

def main_group(material, template):
    """The material's own shader group -- the node XingHen goes straight after."""
    trees = values.VALUE_GROUPS.get(template, ())
    return values.group_node(material, trees[0]) if trees else None


def star_recipe(ctx, compendium):
    """The compendium's star zone: the closure zone that feeds `NG_XingHen`'s
    `XingStar` in any of its materials, with the frame it sits in. Read through a link, so
    nothing lands. None, reported, when there is none."""
    from . import second_rim
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            target.materials = list(source.materials)
        for material in target.materials:
            if material is None:
                continue
            library = library or material.library
            tree = material.node_tree
            if tree is None:
                continue
            for node in tree.nodes:
                if not (node.type == "GROUP" and node.node_tree is not None
                        and naming.strip_suffix(node.node_tree.name) == XINGHEN_GROUP):
                    continue
                socket = node.inputs.get(XINGHEN_STAR_INPUT)
                if socket is None or not socket.is_linked:
                    continue
                zone_out = socket.links[0].from_node
                frame = second_rim.root_frame(zone_out) if zone_out.parent else None
                nodes = ([n for n in tree.nodes if n.type != "FRAME" and n != node
                          and second_rim.root_frame(n) == frame] if frame is not None
                         else zone_nodes(tree, zone_out))
                recipe = second_rim.recipe_of(tree, nodes, STAR_FRAME)
                for entry, source_node in zip(recipe["nodes"], nodes):
                    image = getattr(source_node, "image", None)
                    if image is not None:
                        entry["image_path"] = bpy.path.abspath(image.filepath,
                                                               library=image.library)
                return recipe
        ctx.report.warn("effect", "no material in %s feeds %s's %s, so the Tacet Mark has "
                                  "no star" % (COMPENDIUM, XINGHEN_GROUP, XINGHEN_STAR_INPUT))
        return None
    finally:
        linked.end(before)


def zone_nodes(tree, zone_out):
    """A closure zone without a frame: its output, its input and what links them."""
    found, todo = [], [zone_out]
    while todo:
        node = todo.pop()
        if node in found:
            continue
        found.append(node)
        if node.bl_idname == "NodeClosureInput":
            continue
        for socket in node.inputs:
            todo.extend(link.from_node for link in socket.links)
    return found


def build_star(ctx, name, material, node, anchor):
    """The star's zone in this material, its image node named `XingStar`, its
    closure into `NG_XingHen`. The image is the JSON's `D` (the texture plan loaded it), else
    the compendium's own star."""
    from . import materials, second_rim, textures
    recipe = getattr(ctx, "xingstar_recipe", None)
    if recipe is None:
        return None
    made = second_rim.build_frame(ctx, material, recipe, anchor)
    tree = material.node_tree
    image_node = next((n for n in made.values() if n.type == "TEX_IMAGE"), None)
    closure = next((n for n in made.values() if n.bl_idname == "NodeClosureOutput"), None)
    if image_node is None or closure is None:
        ctx.report.warn("effect", "%s: the compendium's star zone has no image node or no "
                                  "closure output" % material.name)
        return None
    image_node.name = image_node.label = routing.XINGSTAR_NODE
    tree.links.new(closure.outputs[0], node.inputs[XINGHEN_STAR_INPUT])

    path = routing.plan_for(ctx).local.get(name, {}).get(routing.XINGSTAR_NODE)
    image = materials.image_at(ctx, path) if path is not None else None
    if image is None:
        entry = next((e for e in recipe["nodes"] if e["type"] == "TEX_IMAGE"), {})
        fallback = entry.get("image_path")
        image = bpy.data.images.load(fallback, check_existing=True) if fallback else None
        ctx.report.warn("effect", "%s names no %s star, so the mark keeps the compendium's "
                                  "(%s)" % (name, routing.XINGHEN_STAR_KEY,
                                            image.name if image else "none"))
        if image is not None and fallback:
            from pathlib import Path
            textures.apply_settings(image, Path(fallback), ctx.report)
    image_node.image = image
    return image_node


def insert(ctx, material, template, group):
    """Put a NG_XingHen node first in the colour chain (`chain.py`): straight
    after the main group's `Final`, before every other effect and `NG_Translucency`."""
    from ..core import chain
    shader = main_group(material, template)
    if shader is None:
        ctx.report.warn("effect", "%s has no shader group node, so %s was not inserted"
                                  % (material.name, XINGHEN_GROUP))
        return None

    tree = material.node_tree
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.name = XINGHEN_NODE
    node.label = XINGHEN_GROUP
    node.location = (shader.location.x + 260, shader.location.y)
    if not chain.insert(material, shader, node):
        tree.nodes.remove(node)
        ctx.report.warn("effect", "%s's shader group has no linked %s, so %s was not "
                                  "inserted" % (material.name, chain.MAIN_OUTPUT, XINGHEN_GROUP))
        return None
    return node


def rotation_for(view):
    """The mark's rotation in turns, or None when neither the chain nor its master names one.

    The game rotates the mark only with `UseRotate180UV` on. With it off or unset the rotation is
    compiled out, whatever value the chain sets, so the node gets 0."""
    if not view.switches.get(XINGHEN_ROTATE_SWITCH):
        return 0.0
    return view.scalars.get(XINGHEN_ROTATION)


def write_values(ctx, name, material, node):
    """Every input is a name match against the chain over its master's defaults (a parameter no
    instance sets is the master's value, as in the game), the rotation by its switch, then the
    eye's switch and the `runtime_values` rows. Missing ones are reported."""
    chain = ctx.json[name]
    view = json_read.with_master_defaults(chain)
    _written, missed = values.write_matches(
        node, view, handled=(XINGHEN_ROTATION,), report=ctx.report,
        where="%s/%s" % (material.name, XINGHEN_GROUP))
    rotation = node.inputs.get(XINGHEN_ROTATION)
    if rotation is not None and not rotation.is_linked:
        turns = rotation_for(view)
        if turns is None:
            missed.append(XINGHEN_ROTATION)
        else:
            values.set_socket(rotation, turns)
            own = chain.scalars.get(XINGHEN_ROTATION)
            if own and not view.switches.get(XINGHEN_ROTATE_SWITCH):
                ctx.report.note("%s/%s: %s %g in the JSON is not used, because %s is off and the game "
                                "compiles the rotation out; 0 written"
                                % (name, XINGHEN_GROUP, XINGHEN_ROTATION, own, XINGHEN_ROTATE_SWITCH))
    # The eye's `UseCharXingHen` is the node's `UseXingHen`.
    switch = node.inputs.get(routing.USE_XINGHEN)
    if switch is not None and routing.USE_XINGHEN not in chain.switches:
        switch.default_value = routing.uses_xinghen(chain)
        missed = [m for m in missed if m != routing.USE_XINGHEN]
    # The manual adjustments for this material's mark (`runtime_values`), over the JSON.
    from . import runtime_values
    over = runtime_values.effect_rows(name, XINGHEN_GROUP)
    runtime_values.apply_effect(ctx, name, material, node)
    missed = [m for m in missed if m not in over]
    if missed:
        ctx.report.warn("effect", "%s/%s kept %d default(s): %s"
                                  % (material.name, XINGHEN_GROUP, len(missed),
                                     ", ".join(missed)))
    return missed


# -------------------------------------------------------------------------------- the run

def prepare(ctx):
    """Append the group, and read the star zone it takes its star from."""
    if not any(wants_xinghen(material) for material in ctx.json.values()):
        return None
    ctx.xinghen = append_group(ctx)
    compendium = compendium_path(ctx.shader_blend, ctx.compendium_blend)
    ctx.xingstar_recipe = star_recipe(ctx, compendium) if ctx.xinghen and compendium else None
    return ctx.xinghen


def run(ctx):
    """Insert a node per material that asks for it, and fill it in."""
    group = getattr(ctx, "xinghen", None)
    built = {}
    for name, material in ctx.materials.items():
        if not wants_xinghen(ctx.json[name]):
            continue
        if group is None:
            ctx.report.warn("effect", "%s asks for %s, which is not in the file"
                                      % (name, XINGHEN_GROUP))
            continue
        template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
        node = insert(ctx, material, template, group)
        if node is None:
            continue
        build_star(ctx, name, material, node, (node.location.x - 700, node.location.y - 400))
        write_values(ctx, name, material, node)
        built[name] = node
    ctx.xinghen_nodes = built
    return built
