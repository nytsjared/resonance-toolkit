"""FireHair -- Zanni's burning hair: the compendium's `FireHair` frame in the material, one
`GN_FireHairWPO` modifier per fire-hair material on the mesh.

A material gets it when its JSON says `UseFireHair` and its template is old hair -- on Zanni (`R2T1ZanniMd10011`,
`R2T1ZanniMd20011`, the `_Up3` part) that is `Bangs1` and `Hair1` and nothing else.

Stage by stage:

    stage 5  `prepare`        -- append NG_FireHair and GN_FireHairWPO; read the frame
    stage 6  `run`            -- before the value pass: the frame, its links into
                                 NG_Shader_Character_V1, the NG_Translucency it ends in, its values
    stage 7  `add_objects`    -- the character's compendium objects and tail-axis empties
                                 (Lupa), before the modifiers
    stage 7  `add_modifiers`  -- from `modifiers.add_modifiers`, after fur, before the
                                 outlines
    stage 7  `separate`       -- from `finish.run`: collects the fire-hair objects the
                                 per-material split made, all but the bangs object
"""

import functools
import json
from pathlib import Path

import bpy

from ..core import chain, linked, modifiers, naming, paths
from . import effect_compendium, fur, fx, glass, materials, routing, second_rim, textures, values
from ..core import reroute

USE_FIRE_HAIR = routing.USE_FIRE_HAIR
GROUP = "NG_FireHair"
WPO_GROUP = "GN_FireHairWPO"
FRAME = "FireHair"
# The only template the wiring is written for.
TEMPLATES = {routing.OLD_CHARACTER: "NG_Shader_Character_V1"}

# Groups the frame holds besides NG_FireHair, taken from the file when it has them.
HELPERS = ("NdotL", values.TRANSLUCENCY)

# The closure inputs: the character's two from its JSON, the shader's two as they are.
FROM_CHARACTER = ("MainTex", "TypeMask")
FROM_SHADER = ("DissolveTex", "FlowTex")

# Links into the main group.
ALBEDO, MAIN_COLOR = "Albedo", "Main Color (_D)"
RIM_DARKEN = "RimDarken"
EMISSION, ALPHA = "Emission", "Alpha"
OPACITY_MASK = "Opacity Mask"
TRANSLUCENCY_COLOR, TRANSLUCENCY_OUT = "Color", "Final"

# The modifier: its name prefix, then its inputs.
MODIFIER_PREFIX = WPO_GROUP + "_"
FIRE_MATERIAL = "FireHair Material"
FLOW_TEX = "FlowTex"
ATTRIBUTES = {"UV0 Attr": "uv", "UV2 Attr": "uv", "VCol Attr": "color"}
# Invented by the group, carried by no JSON. A note, not a warning.
EXPECTED_MISSES = ("UnitScale",)

# The per-character table (`data/fire_hair.json`), keyed by the model folder.
TABLE = Path(__file__).resolve().parents[1] / "data" / "fire_hair.json"
# Values recorded from a hand-built reference file.
VALUES = Path(__file__).resolve().parents[1] / "data" / "fire_values.json"
FIRE_RIM = "FireRimColor"
CORE_SWITCH = "UseFresnelFireCoreMask"
E_TEX = "E_Tex"
TAIL_ATTRIBUTES = {"Tail Axis A": ("tailAxisA", "TailAxisA"),
                   "Tail Axis B": ("tailAxisB", "TailAxisB")}   # modifier -> material
TAIL_ROLE = "ww_tail_axis"


def load_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=1)
def load_table(path=TABLE):
    return {k: v for k, v in load_json(path).items() if not k.startswith("_")}


def model_key(ctx):
    model = paths.to_path(getattr(ctx, "model_path", None))
    return model.parent.parent.name if model is not None else None


def entry_for(ctx):
    """This character's row of the table, or {}."""
    return load_table().get(model_key(ctx)) or {}


def captured(ctx, part):
    """This model's recorded values for `part` (`tail` or `distortion`), or {}."""
    return (load_values().get(model_key(ctx)) or {}).get(part) or {}


def captured_source(ctx):
    return (load_values().get(model_key(ctx)) or {}).get("source", "the recorded file")


@functools.lru_cache(maxsize=1)
def load_values(path=None):
    return {k: v for k, v in load_json(path or VALUES).items() if not k.startswith("_")}


# ------------------------------------------------------------------------------ which materials

def wants(material_json):
    return routing.is_fire_hair(material_json)


def fire_materials(ctx):
    """{material name: template} for the worn materials that get FireHair, in JSON order."""
    found = {}
    for name, material_json in ctx.json.items():
        if name not in ctx.materials or not wants(material_json):
            continue
        template = routing.template_for(name, ctx.generations.of(name), material_json)
        if template not in TEMPLATES:
            ctx.report.warn("effect", "%s says %s, but its template %s has no wiring for it"
                                      % (name, USE_FIRE_HAIR, template))
            continue
        found[name] = template
    return found


# ------------------------------------------------------------------------------ the frame

def read_recipe(ctx, compendium):
    """The compendium's `FireHair` frame, read through a link so nothing lands. None,
    reported, when it is not there."""
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            if glass.COMPENDIUM_MATERIAL not in source.materials:
                ctx.report.warn("effect", "%s holds no material %s, so no FireHair"
                                          % (effect_compendium.COMPENDIUM, glass.COMPENDIUM_MATERIAL))
                return None
            target.materials = [glass.COMPENDIUM_MATERIAL]
        material = target.materials[0]
        library = material.library
        tree = material.node_tree
        nodes = [n for n in tree.nodes if n.type != "FRAME"
                 and second_rim.root_frame(n) is not None
                 and (second_rim.root_frame(n).label or second_rim.root_frame(n).name) == FRAME]
        if not any(n.type == "GROUP" and n.node_tree is not None
                   and naming.strip_suffix(n.node_tree.name) == GROUP for n in nodes):
            ctx.report.warn("effect", "the compendium has no %s frame holding %s, so no "
                                      "FireHair" % (FRAME, GROUP))
            return None
        return second_rim.recipe_of(tree, nodes, FRAME, with_values=True)
    finally:
        linked.end(before)


def prepare(ctx):
    """The groups and the frame's recipe, once, only when a material wants them."""
    ctx.fire_hair = {}
    ctx.fire_hair_groups = {}
    ctx.fire_hair_recipe = None
    found = fire_materials(ctx)
    if not found:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so %s got no FireHair"
                                  % (effect_compendium.COMPENDIUM, ", ".join(found)))
        return {}
    wanted = {GROUP, WPO_GROUP}
    groups = {}
    for name in HELPERS:
        group = naming.find(bpy.data.node_groups, name)
        if group is None:
            wanted.add(name)
        else:
            groups[name] = group
    groups.update(fx.append_groups(ctx, compendium, wanted))
    if GROUP not in groups:
        return {}
    ctx.fire_hair_groups = groups
    ctx.fire_hair_recipe = read_recipe(ctx, compendium)
    if ctx.fire_hair_recipe is None:
        return {}
    ctx.fire_hair = found
    return found


# ------------------------------------------------------------------------------ the material

def feeding(node, input_name):
    """The image node inside the closure zone that feeds `node.<input_name>`, or None."""
    socket = node.inputs.get(input_name)
    if socket is None or not socket.is_linked:
        return None
    zone = reroute.source_node(socket)
    if zone is None:
        return None
    return next((link.from_node for s in zone.inputs for link in reroute.links_into(s)
                 if link.from_node.type == "TEX_IMAGE"), None)


def character_image(ctx, path):
    """The image the texture stage loaded for this file, or the file loaded now with its settings."""
    image = materials.image_at(ctx, path)
    if image is None:
        image = textures.load_image(path, ctx.report)
        if image is not None:
            textures.apply_settings(image, path, ctx.report)
            ctx.images[textures.key(path)] = image
    return image


def shader_image(ctx, entry):
    """The compendium's own image for a closure, with the compendium's settings."""
    path = entry.get("image_path")
    if not path:
        return None
    try:
        image = bpy.data.images.load(path, check_existing=True)
    except RuntimeError as error:
        ctx.report.warn("effect", "the compendium's %s could not be loaded: %s"
                                  % (path, error))
        return None
    textures.set_colorspace(image, entry["colorspace"])
    textures.set_alpha_mode(image, entry["alpha_mode"])
    return image


def json_shader_image(ctx, path, entry):
    """The JSON's own DissolveTex / FlowTex file, with the compendium image's colour
    space and Channel Packed alpha (the BC7 masks whose alpha is R)."""
    image = materials.image_at(ctx, path) or textures.load_image(path, ctx.report)
    if image is None:
        return None
    if entry.get("colorspace"):
        textures.set_colorspace(image, entry["colorspace"])
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    ctx.images[textures.key(path)] = image
    return image


def fill_images(ctx, name, material, made, node):
    """MainTex and TypeMask from the JSON; DissolveTex and FlowTex from the JSON too,
    the compendium's only when the JSON names none on disk."""
    material_json = ctx.json[name]
    entries = {e["name"]: e for e in ctx.fire_hair_recipe["nodes"]}
    by_node = {made_node: entries[recipe_name] for recipe_name, made_node in made.items()}
    images = {}
    for key in FROM_CHARACTER + FROM_SHADER:
        image_node = feeding(node, key)
        if image_node is None:
            ctx.report.warn("effect", "%s: nothing in the %s frame feeds %s.%s"
                                      % (material.name, FRAME, GROUP, key))
            continue
        if key in FROM_CHARACTER:
            path = material_json.resolved.get(key)
            image = character_image(ctx, path) if path is not None else None
            if image is None:
                ctx.report.warn("effect", "%s: no %s on disk, so %s's %s node keeps no image"
                                          % (name, key, FRAME, key))
        else:
            entry = by_node.get(image_node, {})
            path = material_json.resolved.get(key)
            image = json_shader_image(ctx, path, entry) if path is not None else None
            if image is None:
                image = shader_image(ctx, entry)
                written = material_json.textures.get(key)
                if written:
                    ctx.report.warn("effect", "%s names %s %s, not on disk; the compendium's "
                                              "%s is used" % (name, key, routing.clean_stem(
                                                  written), image.name if image else "none"))
        image_node.image = image
        images[key] = image
    images[E_TEX] = e_tex_zone(ctx, name, material, node)
    return images


def e_tex_zone(ctx, name, material, node):
    """`E_Tex`: a closure zone like the frame's DissolveTex one, holding the table's
    image (sRGB, Channel Packed). Only for a character whose row names one; the
    compendium's frame has no such zone. Returns the image, or None."""
    filename = entry_for(ctx).get("e_tex")
    if not filename or E_TEX not in node.inputs:
        return None
    source = node.inputs.get("DissolveTex")
    template_out = reroute.source_node(source)
    template_in = next((n for n in material.node_tree.nodes if n.type != "FRAME"
                        and getattr(n, "paired_output", None) == template_out), None)
    from ..core import json_read
    # The table names the texture by its game path; a name that is not a path is an image whose game texture is not
    # identified yet, and nothing in the export stands for it.
    path = json_read.resolve_texture(filename, ctx.export_root) if "/" in filename else None
    if template_out is None or template_in is None or path is None:
        ctx.report.warn("effect", "%s: no DissolveTex zone to copy or no %s in the export, so %s is empty"
                                  % (material.name, filename, E_TEX))
        return None
    tree = material.node_tree
    zone_in = tree.nodes.new("NodeClosureInput")
    zone_out = tree.nodes.new("NodeClosureOutput")
    zone_in.pair_with_output(zone_out)
    for kind in ("input_items", "output_items"):
        for item in getattr(template_out, kind):
            getattr(zone_out, kind).new(item.socket_type, item.name)
    image_node = tree.nodes.new("ShaderNodeTexImage")
    zone_in.name = zone_in.label = E_TEX + " Closure Input"
    zone_out.name = zone_out.label = E_TEX + " Closure"
    image_node.name = image_node.label = "Image " + E_TEX
    image = bpy.data.images.load(str(path), check_existing=True)
    textures.set_colorspace(image, "sRGB")
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    image_node.image = image
    for new, old in ((zone_in, template_in), (image_node, feeding(node, "DissolveTex")),
                     (zone_out, template_out)):
        new.parent = node.parent
        if old is not None:
            new.location = (old.location.x, old.location.y - 320)
    tree.links.new(zone_in.outputs["UV"], image_node.inputs["Vector"])
    tree.links.new(image_node.outputs["Color"], zone_out.inputs["Color"])
    tree.links.new(image_node.outputs["Alpha"], zone_out.inputs["Alpha"])
    tree.links.new(zone_out.outputs[0], node.inputs[E_TEX])
    return image


def chain_end(main):
    """The colour chain's last output (`chain.py`): main ▸ Final, member to member."""
    socket = chain.links_out(main)
    while socket is not None and socket.is_linked:
        ahead = next((link.to_node for link in reroute.links_from(socket)
                      if chain.member(link.to_node) is not None), None)
        if ahead is None:
            break
        socket = ahead.outputs[chain.member(ahead)[2]]
    return socket


def lowest(tree, nodes):
    """The bottom edge of the given top-level nodes (frames by their members)."""
    from ..core import layout
    return min((layout.box(n)[3] for n in nodes), default=0.0)


def build(ctx, name, material, template):
    """The frame, then its links into the main group and on to the Material Output.
    Returns the NG_FireHair node, or None."""
    from ..core import layout
    tree = material.node_tree
    main = values.group_node(material, TEMPLATES[template])
    if main is None or chain.links_out(main) is None or not chain.links_out(main).is_linked:
        ctx.report.warn("effect", "%s has no linked %s node, so it got no FireHair"
                                  % (material.name, TEMPLATES[template]))
        return None
    end = chain_end(main)
    targets = reroute.targets(end)
    if not targets:
        ctx.report.warn("effect", "%s: %s's colour goes nowhere, so it got no FireHair"
                                  % (material.name, TEMPLATES[template]))
        return None
    existing = values.group_node(material, values.TRANSLUCENCY)

    # Below everything the template has, NG_FireHair just left of the main group.
    tops = [n for n in tree.nodes if n.parent is None]
    group_entry = next(e for e in ctx.fire_hair_recipe["nodes"] if e.get("group") == GROUP)
    anchor = (main.location.x - group_entry["offset"][0] - group_entry["width"] - 120,
              lowest(tree, tops) - 200)
    made = second_rim.build_frame(ctx, material, ctx.fire_hair_recipe, anchor,
                                  groups=ctx.fire_hair_groups)
    node = second_rim.group_in(made, GROUP)
    built_translucency = second_rim.group_in(made, values.TRANSLUCENCY)
    add = next((link.to_node for link in reroute.links_from(node.outputs[EMISSION])), None) if node else None
    if node is None or add is None or built_translucency is None and existing is None:
        ctx.report.warn("effect", "%s: the %s frame came without %s, its Emission add or %s"
                                  % (material.name, FRAME, GROUP, values.TRANSLUCENCY))
        return node
    node.name = node.label = GROUP

    # The main group's colour into the add's free input (the compendium's lower one).
    free = next((s for s in add.inputs if s.enabled and not s.is_linked), None)
    if free is None:
        ctx.report.warn("effect", "%s: the %s frame's Emission add has no free input, so the fire hair is not "
                                  "joined to the colour" % (material.name, FRAME))
        return node
    reroute.unlink_out(tree, end)
    tree.links.new(end, free)

    # The material's own NG_Translucency when it has one, else the frame's.
    if existing is not None:
        if built_translucency is not None:
            tree.nodes.remove(built_translucency)
        translucency = existing
        tree.links.new(add.outputs[0], translucency.inputs[TRANSLUCENCY_COLOR])
        mask = translucency.inputs[OPACITY_MASK]
        for link in reroute.links_into(mask):
            # The template's own link (main ▸ Opacity) is the one replaced here; anything
            # else is unexpected and reported.
            if not (link.from_node == main and link.from_socket.name == "Opacity"):
                ctx.report.warn("effect", "%s: %s.%s was fed by %s.%s, now by %s.%s"
                                          % (material.name, values.TRANSLUCENCY, OPACITY_MASK,
                                             link.from_node.name, link.from_socket.name,
                                             GROUP, ALPHA))
        reroute.unlink(tree, mask)
        tree.links.new(node.outputs[ALPHA], mask)
        targets = [t for t in targets if t.node != translucency]
    else:
        translucency = built_translucency
    for target in targets:
        tree.links.new(translucency.outputs[TRANSLUCENCY_OUT], target)
        if target.node.type == "OUTPUT_MATERIAL":
            # Next to the end of the frame, not back where the template had it.
            x, y = layout.location(translucency)
            target.node.location = (x + translucency.width + 120, y)

    # Albedo replaces what fed Main Color (_D); RimDarken is new; FireRimColor
    # beside it (identity on Zani, whose JSON leaves it at the master's 0).
    for output, input_name in ((ALBEDO, MAIN_COLOR), (RIM_DARKEN, RIM_DARKEN),
                               (FIRE_RIM, FIRE_RIM)):
        into = main.inputs.get(input_name)
        if into is None or output not in node.outputs:
            ctx.report.warn("effect", "%s: no %s.%s or %s.%s, so that link was not made"
                                      % (material.name, main.node_tree.name, input_name,
                                         GROUP, output))
            continue
        reroute.unlink(tree, into)
        tree.links.new(node.outputs[output], into)

    fill_images(ctx, name, material, made, node)
    tail_attributes(ctx, name, material, node)
    return node


def wants_tail_axis(ctx, name):
    """The fire core is on and the table names the axis bones."""
    return bool(ctx.json[name].switches.get(CORE_SWITCH)) and bool(entry_for(ctx).get("tail_axis"))


def tail_attributes(ctx, name, material, node):
    """Two Attribute (Geometry) nodes, `tailAxisA` / `tailAxisB`, into
    NG_FireHair's TailAxisA / TailAxisB: the points GN_FireHairWPO writes from the empties."""
    if not wants_tail_axis(ctx, name):
        return []
    tree = material.node_tree
    made = []
    for offset, (attribute, socket) in enumerate(TAIL_ATTRIBUTES.values()):
        if socket not in node.inputs:
            ctx.report.warn("effect", "%s has no %s input" % (GROUP, socket))
            continue
        reader = tree.nodes.new("ShaderNodeAttribute")
        reader.attribute_type = "GEOMETRY"
        reader.attribute_name = attribute
        reader.name = reader.label = attribute
        reader.parent = node.parent
        reader.location = (node.location.x - 420, node.location.y - 600 - 160 * offset)
        tree.links.new(reader.outputs["Vector"], node.inputs[socket])
        made.append(reader)
    return made


def write_values(ctx, name, material, node):
    """Name matches, the `X A` rule included; then, for a model with recorded values
    (`data/fire_values.json`), those for what the JSON leaves unset -- the JSON wins.
    What neither carries keeps the frame's value, and is listed."""
    where = "%s/%s" % (material.name, GROUP)
    _written, missed = values.write_matches(node, ctx.json[name], report=ctx.report,
                                            where=where)
    taken = write_captured(ctx, node, captured(ctx, "tail").get("groups", {}).get(GROUP), where,
                           only=missed)
    missed = [m for m in missed if m not in taken]
    if missed:
        ctx.report.warn("effect", "%s kept the compendium's value for %d input(s): %s"
                                  % (where, len(missed), ", ".join(missed)))
    return missed


def write_captured(ctx, node, found, where, only):
    """Recorded values onto a group node's unlinked inputs, by name, for the inputs in
    `only` (what the JSON left unset). Returns the names written."""
    found = {k: v for k, v in (found or {}).items() if k in only}
    if not found:
        return []
    taken, absent = [], []
    for socket_name, value in found.items():
        socket = node.inputs.get(socket_name)
        if socket is None:
            absent.append(socket_name)
            continue
        if socket.is_linked:
            continue
        values.set_socket(socket, value)
        taken.append(socket_name)
    ctx.report.note("effect: %s took %d recorded value(s) from %s"
                    % (where, len(taken), captured_source(ctx)))
    if absent:
        ctx.report.warn("effect", "%s has no %s for the recorded values"
                                  % (where, ", ".join(absent)))
    return taken


def write_captured_modifier(ctx, modifier, found, where, only):
    """Recorded values onto a geometry-node modifier's inputs, by name, for the inputs
    in `only` (what the JSON left unset)."""
    found = {k: v for k, v in (found or {}).items() if k in only}
    if not found:
        return []
    by_name = {i.name: i.identifier for i in fur.input_items(modifier.node_group)}
    taken = []
    for input_name, value in found.items():
        identifier = by_name.get(input_name)
        if identifier is None:
            ctx.report.warn("effect", "%s has no input %s for the recorded value"
                                      % (where, input_name))
            continue
        modifiers.set_input(modifier, identifier,
                            tuple(value) if isinstance(value, list) else value)
        taken.append(input_name)
    ctx.report.note("effect: %s took %d recorded value(s) from %s"
                    % (where, len(taken), captured_source(ctx)))
    return taken


def run(ctx):
    """Per fire-hair material: the frame, its links and its values. Runs before the value
    pass, so that pass sets the new NG_Translucency's switches and its name matches cover
    the inputs linked here."""
    found = getattr(ctx, "fire_hair", None) or {}
    built = {}
    for name, template in found.items():
        node = build(ctx, name, ctx.materials[name], template)
        if node is None:
            continue
        write_values(ctx, name, ctx.materials[name], node)
        built[name] = node
    if built:
        ctx.report.note("effect: %s on %s" % (GROUP, ", ".join(
            routing.part_of(n) or n for n in built)))
    ctx.fire_hair = {name: found[name] for name in built}
    return built


# ------------------------------------------------------------------------------ the modifier

class _Socket:
    """Enough of a socket for `values.value_for`, which reads only `.type`."""

    TYPES = {"NodeSocketBool": "BOOLEAN", "NodeSocketFloat": "VALUE",
             "NodeSocketInt": "INT", "NodeSocketVector": "VECTOR",
             "NodeSocketColor": "RGBA"}

    def __init__(self, item):
        self.type = self.TYPES.get(item.socket_type, "")


def close(got, written):
    if isinstance(written, tuple):
        return all(abs(float(a) - float(b)) <= 1e-5 * max(1.0, abs(float(b)))
                   for a, b in zip(tuple(got), written))
    if isinstance(written, bool):
        return bool(got) == written
    return abs(float(got) - float(written)) <= 1e-5 * max(1.0, abs(float(written)))


def flow_image(material):
    """The image in the material's FireHair FlowTex closure (`build` put it there)."""
    node = values.group_node(material, GROUP)
    image_node = feeding(node, FLOW_TEX) if node is not None else None
    return getattr(image_node, "image", None)


def fill_modifier(ctx, name, modifier, obj):
    """Material, FlowTex, the attribute names checked, then name matches."""
    material = ctx.materials[name]
    where = "%s/%s" % (obj.name, modifier.name)
    missed = []
    axis = (getattr(ctx, "tail_axis", None) or {}) if wants_tail_axis(ctx, name) else {}
    for item in fur.input_items(modifier.node_group):
        key = item.identifier
        if item.socket_type == "NodeSocketGeometry":
            continue
        if item.name == FIRE_MATERIAL:
            modifiers.set_input(modifier, key, material)
        elif item.name == FLOW_TEX:
            image = flow_image(material)
            if image is None:
                ctx.report.warn("effect", "%s: no FlowTex image to give it" % where)
            else:
                modifiers.set_input(modifier, key, image)
        elif item.name in TAIL_ATTRIBUTES:
            # The empties, when this material's fire core wants them.
            if item.name in axis:
                modifiers.set_input(modifier, key, axis[item.name])
        elif item.name in ATTRIBUTES:
            attribute = modifiers.get_input(modifier, key)
            layers = (obj.data.uv_layers if ATTRIBUTES[item.name] == "uv"
                      else obj.data.color_attributes)
            if attribute not in layers:
                ctx.report.warn("effect", "%s.%s names %s, which %s does not have"
                                          % (where, item.name, attribute, obj.name))
        else:
            value = values.value_for(_Socket(item), ctx.json[name], item.name)
            if value is values.MISSING:
                missed.append(item.name)
                continue
            if item.socket_type == "NodeSocketBool":
                written = bool(value)
            elif item.socket_type == "NodeSocketVector":
                written = tuple(float(v) for v in value[:3])
            else:
                written = float(value)
            modifiers.set_input(modifier, key, written)
            got = modifiers.get_input(modifier, key)
            if not close(got, written):
                ctx.report.warn("effect", "%s.%s would not take %s and holds %s"
                                          % (where, item.name, written, got))
    taken = write_captured_modifier(
        ctx, modifier, captured(ctx, "tail").get("modifier", {}).get(WPO_GROUP), where,
        only=missed)
    missed = [m for m in missed if m not in taken]
    expected = [m for m in missed if m in EXPECTED_MISSES]
    real = [m for m in missed if m not in EXPECTED_MISSES]
    if real:
        ctx.report.warn("effect", "%s kept %d default(s): %s"
                                  % (where, len(real), ", ".join(real)))
    if expected:
        ctx.report.note("effect: %s -- no JSON carries %s, as expected"
                        % (where, ", ".join(expected)))


def add_modifiers(ctx):
    """One `GN_FireHairWPO_<part>` on each fire-hair material's own object
    (every material is its own object). Called by `modifiers.add_modifiers` after the fur modifiers, before
    `GN_Outlines`."""
    found = getattr(ctx, "fire_hair", None) or {}
    group = (getattr(ctx, "fire_hair_groups", None) or {}).get(WPO_GROUP)
    if not found:
        return []
    if group is None:
        ctx.report.warn("effect", "%s is not in the file, so %s got no %s"
                                  % (WPO_GROUP, ", ".join(found), WPO_GROUP))
        return []
    from ..importer import mesh_split
    made = []
    for name in found:
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        modifier = obj.modifiers.new(
            name=MODIFIER_PREFIX + (routing.part_of(name) or name), type="NODES")
        modifier.node_group = group
        fill_modifier(ctx, name, modifier, obj)
        # Off in the viewport, like the fur fins; on when it writes the tail axis, which an
        # off modifier does not.
        modifier.show_viewport = name_outputs(ctx, name, modifier)
        made.append(modifier)
    return made


def name_outputs(ctx, name, modifier):
    """The modifier's `Tail Axis A/B` outputs written as the point attributes
    `tailAxisA` / `tailAxisB` the material reads. True when they are."""
    if not wants_tail_axis(ctx, name) or not getattr(ctx, "tail_axis", None):
        return False
    outputs = getattr(getattr(modifier, "properties", None), "outputs", None)
    named = 0
    for item in modifier.node_group.interface.items_tree:
        if (item.item_type != "SOCKET" or item.in_out != "OUTPUT"
                or item.name not in TAIL_ATTRIBUTES):
            continue
        handle = getattr(outputs, item.identifier, None) if outputs is not None else None
        if handle is None:
            continue
        handle.attribute_name = TAIL_ATTRIBUTES[item.name][0]
        named += 1
    if named < len(TAIL_ATTRIBUTES):
        ctx.report.warn("effect", "%s: %d of %d tail-axis outputs named, so the fire core "
                                  "reads (0, 0, 0)" % (modifier.name, named,
                                                       len(TAIL_ATTRIBUTES)))
    return named == len(TAIL_ATTRIBUTES)


# ------------------------------------------------------------------------------ compendium objects

def add_objects(ctx):
    """Before the modifiers. The table's compendium collection (Lupa's `Lupa_Fire`:
    the arm and ear flames, the tail-axis empties) appended whole, its materials as they were
    built; its meshes bound to the character's armature; the empties' Child Of to their
    bones, made when the collection has none. Returns the collection, or None."""
    from ..core import multi
    entry = entry_for(ctx)
    ctx.fire_objects = None
    ctx.tail_axis = {}
    if not entry or ctx.armature is None:
        return None
    collection = None
    name = entry.get("objects")
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if name and compendium is not None:
        collection = multi.append_collection(compendium, name, ctx.report)
    elif name:
        ctx.report.warn("effect", "%s was not found, so %s was not added" % (effect_compendium.COMPENDIUM, name))
    if collection is not None:
        collection.name = "%s_%s" % (name, ctx.character)
        if collection.name not in ctx.scene.collection.children:
            ctx.scene.collection.children.link(collection)
        bind_meshes(ctx, collection)
        ctx.fire_objects = collection
        ctx.report.note("effect: %s added (%s)" % (collection.name, ", ".join(
            sorted(o.name for o in collection.all_objects))))
    ctx.tail_axis = tail_axis(ctx, entry.get("tail_axis") or {}, collection)
    return collection


def bind_meshes(ctx, collection):
    """The collection's meshes deform with the character: their Armature modifiers take its
    armature, and they are parented to it where they stand. Their materials stay as built."""
    from ..core import multi
    bpy.context.view_layer.update()
    for obj in collection.all_objects:
        if obj.type != "MESH":
            continue
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE":
                modifier.object = ctx.armature
        world = obj.matrix_world.copy()
        obj.parent = ctx.armature
        obj.matrix_parent_inverse = ctx.armature.matrix_world.inverted()
        obj.matrix_world = world
        obj[multi.CHARACTER_PROPERTY] = ctx.character


def tail_axis(ctx, bones, collection):
    """{GN input name: empty}, each held by a Child Of to its bone, snapped to the
    bone head with the inverse set as `modifiers.head_origin` does. The collection's own
    empty when it has one, else a new plain-axes empty."""
    from ..core import multi
    found = {}
    if not bones:
        return found
    if collection is None:
        # No collection of its own: the character's, so the empties go wherever the character goes.
        from ..importer import finish
        collection = finish.character_collection(ctx.scene, ctx.character)
    bpy.context.view_layer.update()
    for input_name, bone_name in bones.items():
        bone = ctx.armature.pose.bones.get(bone_name)
        if bone is None:
            ctx.report.warn("effect", "the armature has no %s, so %s is not set"
                                      % (bone_name, input_name))
            continue
        obj = next((o for o in collection.all_objects
                    if naming.strip_suffix(o.name) == input_name), None)
        if obj is None:
            obj = bpy.data.objects.new(input_name, None)
            obj.empty_display_type = "PLAIN_AXES"
            collection.objects.link(obj)
        obj.name = "%s %s" % (input_name, ctx.character)
        obj[multi.CHARACTER_PROPERTY] = ctx.character
        obj[TAIL_ROLE] = input_name
        constraint = next((c for c in obj.constraints if c.type == "CHILD_OF"), None)
        if constraint is None:
            constraint = obj.constraints.new("CHILD_OF")
        obj.matrix_world.translation = ctx.armature.matrix_world @ bone.head
        constraint.target = ctx.armature
        constraint.subtarget = bone_name
        bpy.context.view_layer.update()
        constraint.inverse_matrix = (ctx.armature.matrix_world @ bone.matrix).inverted()
        found[input_name] = obj
    return found


def separate(ctx):
    """Every fire-hair material on an object of its own, so `GN_FireHairWPO` works on the
    hair alone. Every material is its own object from the start (`mesh_split`); this only
    collects them. Returns the objects."""
    from ..importer import mesh_split
    # The bangs' fire hair (Zanni's `Bangs1`) is the bangs object, which stays in `Bangs`.
    bangs = getattr(ctx, "bangs", None)
    made = [obj for obj in (mesh_split.object_for(ctx, name)
                            for name in (getattr(ctx, "fire_hair", None) or {}))
            if obj is not None and obj is not bangs]
    ctx.fire_hair_objects = made
    return made


def wpo_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.strip_suffix(m.node_group.name) == WPO_GROUP]


