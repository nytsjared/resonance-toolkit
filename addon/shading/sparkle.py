"""Sparkle and StarrySky -- two compendium effects the material's own JSON switches on.

Both sit in the colour chain at the place `chain.py` gives them: StarrySky in the
character-specific slot, Sparkle after it, before NG_FresnelRim.

* `NG_SparkleEffect` on every material whose JSON has `UseSparkle` true. `Final` comes
  through the chain; `Albedo`, `Region ID`, `Spec NdotH`, `Spec Core`, `Spec Light Mask`,
  `Damage Mask` and `Spec RGB` come from the main group, each only where the main group has
  that output.
* `NG_StarrySkyFX_Final` on every material whose JSON has `UseStarrySky` true and whose main
  group is `NG_Shader_Character_V1` (Shorekeeper's `Up02`); others are reported.
  ⚠ The main group's output is `TypeMask_Blue`; it feeds the effect's `TypeMask_B`.
* Values are the JSON's matching parameters (a StarrySky on `M_Char_Com_Special` takes its
  own from `com_special`). The compendium's images are kept.
* **States**: Sparkle is built when **either** state of a material's Toggle State pair has
  `UseSparkle` true -- TaiDaoNv's `Down01` has it off, `Down02` on. Its values come from the
  state that has it on (the worn one when both do), and its `UseSparkle` input follows the state
  the material is showing; Toggle State flips it (`toggle`).
* **One spark colour**: the game's `LegacyMode` switch gives every spark `SparkleColor` instead of the surface's
  colour and the hue settings.
* **Eye**: an eye that names a packed mask (`TpyeMask`) sparkles where its green is, in the region its alpha gives.
"""

from . import char_hooks, com_special, effect_compendium, fx, routing, values
from ..core import json_read, naming, paths
from ..core import reroute

USE_SPARKLE = "UseSparkle"

SPARKLE = "NG_SparkleEffect"
STARRY = "NG_StarrySkyFX_Final"
SWITCHES = ((STARRY, "UseStarrySky"), (SPARKLE, "UseSparkle"))
FINAL, OUT = "Final", "Color"
SPARKLE_FROM_MAIN = ("Albedo", "Region ID", "Spec NdotH", "Spec Core", "Spec Light Mask",
                     "Damage Mask", "Spec RGB")
# Sparkle carries the opacity: the main group's `Opacity` (or what fur / glass already put on
# `Opacity Mask`) goes in, Sparkle's `Opacity` goes on to NG_Translucency's `Opacity Mask`.
OPACITY = "Opacity"
OPACITY_MASK = "Opacity Mask"
STARRY_MAIN = "NG_Shader_Character_V1"
# main group output -> StarrySky input
# The stars read V1's `Base Color Raw`, not `Albedo`: with the lit albedo the result is far from
# the game's.
STARRY_LINKS = (("Final", "Final"), ("Base Color Raw", "Albedo"), ("NormalMap", "NormalMap"),
                ("TypeMask_Blue", "TypeMask_B"))
TRANSLUCENCY_COLOR = "Color"
# `LegacyMode` in the game: every spark in `SparkleColor` (white where the JSON names none).
USE_COLOR, COLOR_MODE = "UseSparkleColor", "LegacyMode"
QUIET = ("Time", USE_COLOR, "SparkleColor")
# Hair sparkles through its HN alpha: `UseSparkleMask` on, the main group's `HN Alpha` (else
# the `HairUVMap` image's alpha) into `SparkleMask`, and the master's range and softness where
# the JSON has none. Body and face: the mask off.
USE_SPARKLE_MASK = "UseSparkleMask"
SPARKLE_MASK = "SparkleMask"
HN_ALPHA = "HN Alpha"
HAIR_UV_NODE = "HairUVMap"
HAIR_MASTER = {"SparkleRange": 0.5, "SparkleSoft": 0.5}


def wanted(material_json):
    """The effect groups this material's JSON switches on, StarrySky first."""
    return [group for group, key in SWITCHES if material_json.switches.get(key)]


def sparkle_sources(ctx):
    """{worn material: the MaterialJson Sparkle takes its values from}.

    The worn JSON when it has `UseSparkle` on; otherwise a material it can be swapped to (its
    Toggle State partner, or a material controller's replacement), when that one has it on. A material in neither case gets no Sparkle.
    """
    from ..states import state_switch
    model_dir = paths.to_path(ctx.model_path).parent
    lent = getattr(ctx, "model_materials", None) or json_read.ModelMaterials()
    in_use = set(ctx.json)
    found = {}
    for name, material_json in ctx.json.items():
        if material_json.switches.get(USE_SPARKLE):
            found[name] = material_json
            continue
        for other in state_switch.other_states(name, model_dir, lent, in_use,
                                               ctx.export_root, ctx.model_path):
            other_json = json_read.read_material(other, model_dir, ctx.export_root, None, lent)
            if other_json.switches.get(USE_SPARKLE):
                found[name] = other_json
                ctx.report.note("effect: %s wears %s off; %s is built from %s, which has it on"
                                % (name, USE_SPARKLE, SPARKLE, other))
                break
    return found


def groups_for(ctx, name):
    """The groups a worn material gets: StarrySky from its own JSON, Sparkle from the pair."""
    groups = [g for g in wanted(ctx.json[name]) if g != SPARKLE]
    if name in getattr(ctx, "sparkle_sources", {}):
        groups.append(SPARKLE)
    return groups


def prepare(ctx):
    """Append the groups any material asks for, helpers folded only onto identical ones."""
    ctx.sparkle_groups = {}
    ctx.sparkle_sources = sparkle_sources(ctx) if ctx.model_path is not None else {}
    needed = {group for name in ctx.json for group in groups_for(ctx, name)}
    if not needed:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so %s were not built"
                                  % (effect_compendium.COMPENDIUM, ", ".join(sorted(needed))))
        return {}
    ctx.sparkle_groups = fx.append_groups(ctx, compendium, needed)
    return ctx.sparkle_groups


def new_node(material, group, anchor, offset):
    node = material.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.name = node.label = naming.strip_suffix(group.name)
    node.location = (anchor.location.x + offset[0], anchor.location.y + offset[1])
    return node


def chained(ctx, material, main, node):
    """Into the colour chain at the node's rank (`chain.py`), or removed and reported."""
    from ..core import chain
    if chain.insert(material, main, node):
        return True
    ctx.report.warn("effect", "%s's main group has no linked %s, so %s was not built"
                              % (material.name, chain.MAIN_OUTPUT, node.name))
    material.node_tree.nodes.remove(node)
    return False


def insert_starry(ctx, material, main, group):
    """The character-specific slot of the chain, on `NG_Shader_Character_V1` only."""
    if naming.strip_suffix(main.node_tree.name) != STARRY_MAIN:
        ctx.report.warn("effect", "%s asks for %s but its main group is %s, not %s; not built"
                                  % (material.name, STARRY, main.node_tree.name, STARRY_MAIN))
        return None
    tree = material.node_tree
    node = new_node(material, group, main, (260, -200))
    if not chained(ctx, material, main, node):
        return None
    for out_name, in_name in STARRY_LINKS:
        if out_name == FINAL:
            continue            # the chain's link
        if out_name in main.outputs and in_name in node.inputs:
            tree.links.new(main.outputs[out_name], node.inputs[in_name])
        else:
            ctx.report.warn("effect", "%s: no %s -> %s link to make for %s"
                                      % (material.name, out_name, in_name, STARRY))
    return node


def chain_end(material):
    """The socket the colour chain ends in: `NG_Translucency`'s Color, else the Surface of
    the active Material Output."""
    translucency = values.group_node(material, values.TRANSLUCENCY)
    if translucency is not None and TRANSLUCENCY_COLOR in translucency.inputs:
        return translucency.inputs[TRANSLUCENCY_COLOR]
    output = next((n for n in material.node_tree.nodes
                   if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    return output.inputs["Surface"] if output is not None else None


def insert_sparkle(ctx, material, main, group, material_json):
    """After the character-specific effects, before NG_FresnelRim (`chain.py`)."""
    tree = material.node_tree
    node = new_node(material, group, main, (520, 200))
    if not chained(ctx, material, main, node):
        return None
    if eye_mask(ctx, material, main, node, material_json):
        link_opacity(ctx, material, main, node)
        return node
    missing = []
    for name in SPARKLE_FROM_MAIN:
        if name in main.outputs and name in node.inputs:
            tree.links.new(main.outputs[name], node.inputs[name])
        else:
            missing.append(name)
    if missing:
        ctx.report.warn("effect", "%s/%s: the main group has no %s, left unconnected"
                                  % (material.name, SPARKLE, ", ".join(missing)))
    link_opacity(ctx, material, main, node)
    return node


def link_opacity(ctx, material, main, node):
    """Opacity through Sparkle: into its `Opacity`, out of its `Opacity` into
    `NG_Translucency`'s `Opacity Mask`. The source is whatever already feeds the mask -- the
    main group's `Opacity`, or `NG_FurAlpha` / `NG_GlassAOV`'s when those ran first -- else
    the main group's `Opacity`. With no `Opacity Mask` to feed (the material ends in the
    Material Output) the input is fed and the output left unused."""
    if OPACITY not in node.inputs:
        return
    translucency = values.group_node(material, values.TRANSLUCENCY)
    mask = translucency.inputs.get(OPACITY_MASK) if translucency is not None else None
    source = reroute.source(mask)
    if source is None and OPACITY in main.outputs:
        source = main.outputs[OPACITY]
    if source is None:
        ctx.report.warn("effect", "%s/%s: nothing supplies an %s, left unconnected"
                                  % (material.name, SPARKLE, OPACITY))
        return
    tree = material.node_tree
    tree.links.new(source, node.inputs[OPACITY])
    if mask is not None and OPACITY in node.outputs:
        tree.links.new(node.outputs[OPACITY], mask)


def hair_mask(ctx, name, material, main, node, material_json):
    """The hair's sparkle mask; on body and face `UseSparkleMask` is set off."""
    hair = routing.role_of(name) == "hair"
    socket = node.inputs.get(USE_SPARKLE_MASK)
    if socket is None:
        ctx.report.warn("effect", "%s/%s has no %s input"
                                  % (material.name, SPARKLE, USE_SPARKLE_MASK))
        return False
    socket.default_value = hair
    if not hair:
        return False
    source = main.outputs.get(HN_ALPHA)
    if source is None:
        image = material.node_tree.nodes.get(HAIR_UV_NODE)
        source = image.outputs.get("Alpha") if image is not None else None
    if source is None or SPARKLE_MASK not in node.inputs:
        ctx.report.warn("effect", "%s/%s: no %s or %s image to mask the sparkle with"
                                  % (material.name, SPARKLE, HN_ALPHA, HAIR_UV_NODE))
    else:
        material.node_tree.links.new(source, node.inputs[SPARKLE_MASK])
    for key, value in HAIR_MASTER.items():
        if key in node.inputs and not values.has_key(material_json, key):
            node.inputs[key].default_value = value
    return True


def eye_mask(ctx, material, main, node, material_json):
    """An eye with a packed mask: the green channel in place of the highlight, the region from the alpha, the iris
    picture as the colour. False for every other material."""
    if not char_hooks.is_eye(main) or char_hooks.TYPE_MASK not in material_json.textures:
        return False
    if char_hooks.PARALLAX not in main.outputs:
        return False
    image, _path = char_hooks.picture(ctx, material, material_json, char_hooks.TYPE_MASK)
    if image is None:
        return False
    tree = material.node_tree
    split, region = char_hooks.type_mask(tree, image, main.outputs[char_hooks.PARALLAX],
                                         (node.location.x - 1100, node.location.y + 500), None, "Sparkle")
    for name in ("Spec NdotH", "Spec Core"):
        tree.links.new(split.outputs[1], node.inputs[name])
    node.inputs["Spec Light Mask"].default_value = 1.0
    tree.links.new(region, node.inputs["Region ID"])
    tree.links.new(main.outputs["Iris"], node.inputs["Albedo"])
    return True


def region_mask(material, node):
    """A material's region mask also bounds its sparkle."""
    source = char_hooks.region_mask(material)
    if source is None or SPARKLE_MASK not in node.inputs or node.inputs[SPARKLE_MASK].is_linked:
        return False
    node.inputs[USE_SPARKLE_MASK].default_value = True
    material.node_tree.links.new(source, node.inputs[SPARKLE_MASK])
    return True


def set_color_mode(node, material_json):
    """One colour for every spark, or the surface's colour with the hue settings."""
    socket = node.inputs.get(USE_COLOR)
    if socket is not None:
        socket.default_value = bool(material_json.switches.get(COLOR_MODE))


def write_values(report, material, node, material_json):
    _written, missed = values.write_matches(node, material_json, report=report,
                                            where="%s/%s" % (material.name, node.name))
    missed = [m for m in missed if m not in QUIET]
    if missed:
        report.warn("effect", "%s/%s kept %d default(s): %s"
                              % (material.name, node.name, len(missed), ", ".join(missed)))


def set_use_sparkle(node, on):
    """The node's own switch, set explicitly: the state shown decides, not the values' JSON."""
    socket = node.inputs.get(USE_SPARKLE)
    if socket is not None:
        socket.default_value = bool(on)
    return socket is not None


def run(ctx):
    """Per material: StarrySky, then Sparkle, each at its place in the colour chain
    (`chain.py`), whatever order the effects are built in."""
    built = {}
    for name, material in ctx.materials.items():
        groups = groups_for(ctx, name)
        if not groups:
            continue
        template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
        main = effect_compendium.main_group(material, template)
        if main is None:
            ctx.report.warn("effect", "%s has no main group, so %s were not built"
                                      % (material.name, ", ".join(groups)))
            continue
        for group_name in groups:
            group = getattr(ctx, "sparkle_groups", {}).get(group_name)
            if group is None:
                ctx.report.warn("effect", "%s asks for %s, which is not in the file"
                                          % (name, group_name))
                continue
            node = (insert_starry(ctx, material, main, group) if group_name == STARRY else
                    insert_sparkle(ctx, material, main, group, ctx.sparkle_sources[name]))
            if node is None:
                continue
            if group_name == SPARKLE:
                write_values(ctx.report, material, node, ctx.sparkle_sources[name])
                set_use_sparkle(node, ctx.json[name].switches.get(USE_SPARKLE))
                set_color_mode(node, ctx.sparkle_sources[name])
                hair_mask(ctx, name, material, main, node, ctx.sparkle_sources[name])
                region_mask(material, node)
            elif not com_special.apply(ctx, name, material, main, node):
                write_values(ctx.report, material, node, ctx.json[name])
            built.setdefault(name, []).append(node.name)
    ctx.sparkle_nodes = built
    return built


def sparkle_node(material):
    return next((n for n in material.node_tree.nodes
                 if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == SPARKLE), None)


def toggle(ctx, report):
    """Toggle State: every moving material's Sparkle follows its new state.

    `ctx` is the switch's own context -- `materials` and `json` keyed by the **new** state.
    A state with `UseSparkle` on also brings its values (when both states have it on, each
    shows its own); a state with it off only turns the node off.
    """
    moved = []
    for new_source, material in ctx.materials.items():
        node = sparkle_node(material) if material.node_tree else None
        if node is None:
            continue
        material_json = ctx.json.get(new_source)
        on = bool(material_json is not None and material_json.switches.get(USE_SPARKLE))
        if on:
            write_values(report, material, node, material_json)
            set_color_mode(node, material_json)
        set_use_sparkle(node, on)
        moved.append((new_source, on))
    for name, on in moved:
        report.note("effect: %s %s on %s" % (SPARKLE, "on" if on else "off", name))
    return moved
