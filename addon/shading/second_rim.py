"""Second (cosmic layer) and FresnelRim -- `UseSecond` / `UseRim` materials.

Both are built by hand in `GW_EffectCompendium.blend`, material `Compendium`, as two frames:

* **SecondEffect** -- `NG_SecondEffect`, fed two closures: one samples `Second_RGB`, the other
  `R_Noise_A_Mask` (the noise in R, the effect mask by `EffectMaskChannel`). The mask, the noise
  (`NG_SecondNoiseAdd`), the bump offset, the flow edge and the UV switch are inside the group;
  its `Mask` output is the effect mask
* **Rim Effect**   -- `NG_FresnelRim`; `Normal` from the main group, `Mask` from
  `NG_SecondEffect ▸ Mask` (the game computes the mask once for both)

A material that turns on `UseRim` alone still gets `NG_SecondEffect`, with `UseSecond` off, for
its mask.

The frames are read once through a library link into a plain recipe and rebuilt in each
material that needs them -- nodes, settings, closure items and the links inside. The two
effects go into the colour chain (`chain.py`): `NG_SecondEffect` after `NG_XingHen`,
`NG_FresnelRim` last before `NG_Translucency`.

**States** (as for Sparkle): a group is built when **either** state of a material's
Toggle State pair turns it on, with that state's values; `UseSecond` / `UseRim` follow the state
shown, and Toggle State moves them -- and the values and textures -- to the next one (`toggle`).
"""

import bpy

from . import effect_compendium, fx, routing, textures
from ..core import json_read, linked, naming, paths

SECOND = "NG_SecondEffect"
RIM = "NG_FresnelRim"
FRAMES = {SECOND: "SecondEffect", RIM: "Rim Effect"}
USE = {SECOND: "UseSecond", RIM: "UseRim"}
# Where each rebuilt frame sits, from the main group.
OFFSETS = {SECOND: (300, 1100), RIM: (900, 700)}

# The image nodes inside the closures, named as their JSON keys.
SECOND_IMAGE = "Second_RGB"
MASK_KEY = "R_Noise_A_Mask"
MASK_IMAGE = MASK_KEY
IMAGES = (SECOND_IMAGE, MASK_IMAGE)
MASK_CHANNEL = "EffectMaskChannel"
MAIN_NORMAL = "Normal"
MASK_OUT = "Mask"
# The 12-input rim's monster mode: on when the chain reaches a monster master, off otherwise
# (characters keep `FresnelRim_Mul` 1). With it on the group derives `1 - Smooth` and clamps
# against `Emission + Second`, so both are linked.
IS_MONSTER = "IsMonster"
# `EffectMaskChannel` when the chain names none: A, the master's static default.
UNSET_MASK_CHANNEL = (0.0, 0.0, 0.0, 1.0)
MAIN_EMISSION = "Emission"          # NG_Shader_Monster ▸ Emission (Socket_10)
SECOND_OUT = "Second"               # NG_SecondEffect ▸ Second (Socket_34)

# JSON parameter, kind, socket, socket for A. A `vector` parameter's R, G, B go into a
# vector socket and its A into the "<socket> A" one (or nowhere); a `color` keeps all four,
# linear and unclamped; a `scalar` is one float.
SECOND_VALUES = (
    ("Second_UV", "vector", "UVParam", "UVParam A"),
    ("Second_UseScreenUV", "scalar", "Second_UseScreenUV", None),
    # The mesh-UV weights: R, G, B into the vector, A into its `_A` -- (0, 0, 1, 0)
    # weights UV2. Master default (1, 0, 0, 0), plain UV0.
    ("SecondTex_UVSwitch", "vector", "SecondTex_UVSwitch", "SecondTex_UVSwitch_A"),
    ("Second_Rotation", "scalar", "Rotation", None),
    ("Second_UV_Offset", "vector", "Offset", None),
    ("Second_BumpHeight", "scalar", "Second_BumpHeight", None),
    ("Second_BumpHeightRadio", "scalar", "Second_BumpHeightRadio", None),
    ("Second_Refine", "vector", "Second_Refine", "Second_Refine A"),
    ("Second_ColorTint", "color", "Second_ColorTint", None),
    # The group's noise and flow edge.
    ("NoiseStrength", "scalar", "NoiseStrength", None),
    ("Second_NoiseStrength", "scalar", "Second_NoiseStrength", None),
    ("FlowEffectEdge_Strength", "scalar", "FlowEffectEdge_Strength", None),
    ("EffectMaskTexUV2Switch", "scalar", "EffectMaskTexUV2Switch", None),
)
# Static switches, read like `UseSecond`: set either way, off when no state names them.
BUMP_SWITCH = "UseBumpOffset"
SECOND_SWITCHES = (BUMP_SWITCH, "UseNoise", "UseFlowEffectEdge", "UseUV1Weight")
# Not JSON values: always these.
SECOND_FIXED = {"DynOffset": 0.0, "bClamp": 0.0, "ClampTime": 0.0}
# JSON keys the group has no input for: reported when they differ from the master.
UNBUILT = (("colors", "NoiseUV"), ("colors", "Noise_UVSwitch"), ("scalars", "Noise_UseScreenUV"),
           ("colors", "EffectMaskChannel_Vector"))
# The group's `NoiseUV` panel, on every material.
# `UseNoiseUV` is on when the chain's noise UV is not the default (tiling (1, 1), no pan, UV0,
# screen weight 0); off it is an exact identity. A group without the panel keeps reporting them.
USE_NOISE_UV = "UseNoiseUV"
NOISE_UV_VALUES = (
    ("NoiseUV", "vector", "NoiseUV", "NoiseUV A"),
    ("Noise_UVSwitch", "vector", "Noise_UVSwitch", "Noise_UVSwitch A"),
    ("Noise_UseScreenUV", "scalar", "Noise_UseScreenUV", None),
)
NOISE_UV_DEFAULTS = {"NoiseUV": (1.0, 1.0, 0.0, 0.0), "Noise_UVSwitch": (1.0, 0.0, 0.0, 0.0),
                     "Noise_UseScreenUV": 0.0}
RIM_VALUES = (
    ("FresnelRim_RimRange", "scalar", "FresnelRim_RimRange", None),
    ("FresnelRim_Smooth", "scalar", "FresnelRim_Smooth", None),
    ("FresnelRim_Reverse", "scalar", "FresnelRim_Reverse", None),
    ("FresnelRim_RimColor", "color", "FresnelRim_RimColor", None),
)
# Unnamed rows in the game's constant buffer, always 1 in the game: the groups' own 1 stands.
INVENTED = ("FresnelRim_Mul", "EffectMaskPower")


# ------------------------------------------------------------------------------ when

# `UseSecond` / `UseRim` only act inside `UseEffectMaterial`: the game draws Aimisi's `Item`
# with no Second term at all without it, and every one of the 20 worn materials that lack it
# names nothing but the default textures.
EFFECT_MATERIAL = "UseEffectMaterial"


def asks(material_json):
    """Which of `UseSecond` / `UseRim` the JSON turns on, whatever `UseEffectMaterial` says."""
    return [key for key in USE.values() if material_json.switches.get(key)]


def switches_of(material_json):
    """{group: on} -- a group is on when its switch **and** `UseEffectMaterial` are, monsters
    included (Md00301's Hair, `UseRim` without `UseEffectMaterial`, draws no FresnelRim and no
    Second layer in the game)."""
    effect = bool(material_json.switches.get(EFFECT_MATERIAL))
    return {group: effect and bool(material_json.switches.get(key))
            for group, key in USE.items()}


def sources_for(ctx, name):
    """{group: the MaterialJson it takes its values from} for one worn material.

    The worn JSON first, then the materials it can be swapped to (its Toggle State partner, a
    material controller's replacement) -- for each of `NG_SecondEffect` and `NG_FresnelRim`
    separately. A rim without a Second still gets
    `NG_SecondEffect`, for its mask, from the state that turns the rim on.
    """
    from ..states import state_switch
    worn = ctx.json[name]
    states = [worn]
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    if model_dir is not None:
        lent = getattr(ctx, "model_materials", None) or json_read.ModelMaterials()
        for other in state_switch.other_states(name, model_dir, lent, set(ctx.json),
                                               ctx.export_root, ctx.model_path):
            if other != name:
                states.append(json_read.read_material(other, model_dir, ctx.export_root,
                                                      None, lent))
    found = {}
    for group in USE:
        state = next((s for s in states if switches_of(s)[group]), None)
        if state is not None:
            found[group] = state
    if RIM in found and SECOND not in found:
        found[SECOND] = found[RIM]
    return found


def prepare(ctx):
    """Who gets what, then the groups and the frames' recipe, once."""
    ctx.second_rim = {}
    ctx.second_rim_groups = {}
    ctx.second_rim_recipe = {}
    skipped = []
    for name in ctx.json:
        if routing.is_es_master(ctx.json[name]):
            continue            # NG_ES_Master has its own Rim panel
        if routing.is_motor(ctx.json[name]):
            continue            # NG_Shader_Motor builds its own Second and rim
        found = sources_for(ctx, name)
        dropped = RIM in found and routing.is_monster_pbr(ctx.json[name])
        if dropped:
            # The PBR template's rim is a permutation not built (Head1/2).
            ctx.report.warn("effect", "%s turns UseRim on; a PBR monster's rim is not built"
                                      % name)
            del found[RIM]
            if found.get(SECOND) is not None and not switches_of(found[SECOND])[SECOND]:
                del found[SECOND]       # it was there only to mask the rim
        if not found and asks(ctx.json[name]) and not dropped:
            skipped.append("%s (%s)" % (name, "+".join(asks(ctx.json[name]))))
        if found:
            ctx.second_rim[name] = found
            for group, state in found.items():
                if state is not ctx.json[name]:
                    ctx.report.note("effect: %s wears %s off; %s is built from %s, which has "
                                    "it on" % (name, USE[group], group, state.material))
    if skipped:
        ctx.report.warn("effect", "%d material(s) turn on UseSecond/UseRim without %s, so no "
                                  "Second/Rim was built: %s"
                                  % (len(skipped), EFFECT_MATERIAL, ", ".join(sorted(skipped))))
    if not ctx.second_rim:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so %d material(s) got no Second/Rim effect"
                                  % (effect_compendium.COMPENDIUM, len(ctx.second_rim)))
        ctx.second_rim = {}
        return {}
    needed = {group for found in ctx.second_rim.values() for group in found}
    ctx.second_rim_groups = fx.append_groups(ctx, compendium, needed)
    ctx.second_rim_recipe = read_recipe(ctx, compendium, needed)
    return ctx.second_rim


# ------------------------------------------------------------------------------ frames

def root_frame(node):
    frame = node.parent
    while frame is not None and frame.parent is not None:
        frame = frame.parent
    return frame


def location_of(node):
    return tuple(getattr(node, "location_absolute", node.location))


def read_recipe(ctx, compendium, groups):
    """{group: recipe} from the compendium's frames, through a link, so nothing lands."""
    from . import glass
    recipes = {}
    library = None
    before = linked.begin(compendium)       # what the file links already stays
    try:
        with bpy.data.libraries.load(str(compendium), link=True) as (source, target):
            if glass.COMPENDIUM_MATERIAL not in source.materials:
                ctx.report.warn("effect", "%s holds no material %s, so the Second/Rim frames "
                                          "could not be read" % (effect_compendium.COMPENDIUM,
                                                                 glass.COMPENDIUM_MATERIAL))
                return {}
            target.materials = [glass.COMPENDIUM_MATERIAL]
        material = target.materials[0]
        library = material.library
        tree = material.node_tree
        for group in groups:
            label = FRAMES[group]
            nodes = [n for n in tree.nodes if n.type != "FRAME" and root_frame(n) is not None
                     and (root_frame(n).label or root_frame(n).name) == label]
            if not any(n.type == "GROUP" and n.node_tree is not None
                       and naming.strip_suffix(n.node_tree.name) == group for n in nodes):
                ctx.report.warn("effect", "the compendium's %s frame holds no %s node"
                                          % (label, group))
                continue
            recipes[group] = recipe_of(tree, nodes, label)
        return recipes
    finally:
        linked.end(before)


def recipe_of(tree, nodes, label, with_values=False):
    """A frame's nodes and inner links, to rebuild in another material. `with_values`: the
    unlinked inputs' values too, and each image's file and settings (the FireHair frame
    keeps the compendium's own)."""
    origin = min(location_of(n)[0] for n in nodes), max(location_of(n)[1] for n in nodes)
    names = {n.name for n in nodes}
    entries = []
    for node in nodes:
        entry = {"name": node.name, "label": node.label, "idname": node.bl_idname,
                 "type": node.type, "width": node.width,
                 "offset": (location_of(node)[0] - origin[0], location_of(node)[1] - origin[1])}
        if node.type == "TEX_IMAGE":
            entry.update(interpolation=node.interpolation, extension=node.extension,
                         projection=node.projection)
        elif node.type == "UVMAP":
            entry.update(uv_map=node.uv_map, from_instancer=node.from_instancer)
        elif node.type == "GROUP" and node.node_tree is not None:
            entry["group"] = naming.strip_suffix(node.node_tree.name)
        elif node.type == "VERTEX_COLOR":
            entry["layer_name"] = node.layer_name
        if hasattr(node, "operation"):
            entry["operation"] = node.operation
        if with_values:
            entry["values"] = {s.identifier: _plain(s.default_value) for s in node.inputs
                               if not s.is_linked and hasattr(s, "default_value")
                               and _plain(s.default_value) is not None}
            image = getattr(node, "image", None)
            if image is not None:
                entry.update(image_path=bpy.path.abspath(image.filepath, library=image.library),
                             colorspace=image.colorspace_settings.name,
                             alpha_mode=image.alpha_mode)
        if hasattr(node, "input_items") and hasattr(node, "output_items"):
            entry["input_items"] = [(i.socket_type, i.name) for i in node.input_items]
            entry["output_items"] = [(i.socket_type, i.name) for i in node.output_items]
        paired = getattr(node, "paired_output", None)
        if paired is not None:
            entry["paired"] = paired.name
        entries.append(entry)
    links = [(l.from_node.name, l.from_socket.identifier, l.from_socket.name,
              l.to_node.name, l.to_socket.identifier, l.to_socket.name)
             for l in tree.links if l.from_node.name in names and l.to_node.name in names]
    return {"label": label, "nodes": entries, "links": links}


def _plain(value):
    """A socket value as a number, a bool or a tuple; None for what cannot be copied."""
    if isinstance(value, (bool, int, float)):
        return value
    try:
        return tuple(float(v) for v in value)
    except (TypeError, ValueError):
        return None


def socket_by(sockets, identifier, name):
    found = next((s for s in sockets if s.identifier == identifier), None)
    return found if found is not None else sockets.get(name)


def build_frame(ctx, material, recipe, anchor, groups=None):
    """Rebuild one frame in `material`. Returns {recipe node name: new node}. `groups`
    ({name: node group}) defaults to the Second/Rim groups."""
    if groups is None:
        groups = ctx.second_rim_groups
    tree = material.node_tree
    frame = tree.nodes.new("NodeFrame")
    frame.label = frame.name = recipe["label"]
    made = {}
    for entry in recipe["nodes"]:
        node = tree.nodes.new(entry["idname"])
        node.label = entry["label"]
        if entry.get("width"):
            node.width = entry["width"]
        if entry["type"] == "GROUP":
            group = groups.get(entry.get("group"))
            if group is None:
                ctx.report.warn("effect", "%s: %s is not in the file" % (material.name,
                                                                         entry.get("group")))
                tree.nodes.remove(node)
                continue
            node.node_tree = group
            node.name = entry["group"]
        else:
            node.name = entry["name"]
        if entry["type"] == "TEX_IMAGE":
            node.interpolation = entry["interpolation"]
            node.extension = entry["extension"]
            node.projection = entry["projection"]
        elif entry["type"] == "UVMAP":
            node.uv_map = entry["uv_map"]
            node.from_instancer = entry["from_instancer"]
        elif "layer_name" in entry:
            node.layer_name = entry["layer_name"]
        if "operation" in entry:
            node.operation = entry["operation"]
        for identifier, value in entry.get("values", {}).items():
            socket = next((s for s in node.inputs if s.identifier == identifier), None)
            if socket is not None:
                socket.default_value = value
        for kind in ("input_items", "output_items"):
            for socket_type, name in entry.get(kind, ()):
                getattr(node, kind).new(socket_type, name)
        node.parent = frame
        where = (anchor[0] + entry["offset"][0], anchor[1] + entry["offset"][1])
        if hasattr(node, "location_absolute"):
            node.location_absolute = where
        else:
            node.location = where
        made[entry["name"]] = node
    for entry in recipe["nodes"]:
        if entry.get("paired") and entry["name"] in made and entry["paired"] in made:
            made[entry["name"]].pair_with_output(made[entry["paired"]])
    for from_name, from_id, from_label, to_name, to_id, to_label in recipe["links"]:
        if from_name not in made or to_name not in made:
            continue
        out = socket_by(made[from_name].outputs, from_id, from_label)
        into = socket_by(made[to_name].inputs, to_id, to_label)
        if out is None or into is None:
            ctx.report.warn("effect", "%s: the %s frame's link %s.%s -> %s.%s could not be "
                                      "made" % (material.name, recipe["label"], from_name,
                                                from_label, to_name, to_label))
            continue
        tree.links.new(out, into)
    return made


def group_in(made, group):
    return next((n for n in made.values() if n.type == "GROUP" and n.node_tree is not None
                 and naming.strip_suffix(n.node_tree.name) == group), None)


# ------------------------------------------------------------------------------ values

def resolve(material_json, section, key):
    """The JSON (its parent chain included), then the master's default, else None."""
    value = getattr(material_json, section).get(key)
    if value is not None:
        return value, "json"
    master = json_read.master_defaults(material_json)
    if master is not None and key in master.get(section, {}):
        return master[section][key], "master"
    return None, None


def put(node, socket_name, value):
    """Write one unlinked input; vector sockets take three components. False if absent."""
    socket = node.inputs.get(socket_name)
    if socket is None or socket.is_linked:
        return False
    current = socket.default_value
    if hasattr(current, "__len__"):
        values = tuple(value) if hasattr(value, "__len__") else (value,) * len(current)
        socket.default_value = (tuple(values[:len(current)])
                                + tuple(current)[len(values):])
    else:
        socket.default_value = (bool(value) if isinstance(current, bool)
                                else float(value[0] if hasattr(value, "__len__") else value))
    return True


def write_table(node, material_json, table, missed):
    """Each row from the JSON, else the master default, else kept and listed."""
    for key, kind, socket_name, alpha_socket in table:
        section = "scalars" if kind == "scalar" else "colors"
        value, _source = resolve(material_json, section, key)
        if value is None:
            missed.append(key)
            continue
        written = value[:3] if kind == "vector" else value
        if not put(node, socket_name, written):
            missed.append(socket_name)
            continue
        if kind == "vector" and alpha_socket:
            put(node, alpha_socket, value[3])


def load_texture(ctx_report, export_root, model_dir, material_json, key):
    """The JSON's texture, else the master's default; colour space by the texture lookup,
    which warns when only the name rule knew it."""
    written, _source = resolve(material_json, "textures", key)
    if not written:
        return None, None
    path = json_read.resolve_texture(written, export_root, model_dir)
    if path is None:
        return None, json_read.clean_texture_path(written)
    image = textures.load_image(path, ctx_report)
    if image is not None:
        textures.apply_settings(image, path, ctx_report)
    return image, path.name


def noise_uv(node, material_json):
    """The `NoiseUV` panel's values, and `UseNoiseUV` on when any is not the default.
    Returns whether the group has the panel."""
    if USE_NOISE_UV not in node.inputs:
        return False
    write_table(node, material_json, NOISE_UV_VALUES, [])   # absent = the default, unsaid
    on = False
    for key, default in NOISE_UV_DEFAULTS.items():
        value, _source = resolve(material_json, "scalars" if key == "Noise_UseScreenUV"
                                 else "colors", key)
        if value is None:
            continue
        given = tuple(value) if hasattr(value, "__len__") else (value,)
        wanted = default if hasattr(default, "__len__") else (default,)
        if any(abs(float(a) - float(b)) > 1e-6 for a, b in zip(given, wanted)):
            on = True
    put(node, USE_NOISE_UV, on)
    return True


def warnings_for(material_json, noise_built=False):
    """The paths that are not built: imported anyway, and said."""
    found = []
    screen, _s = resolve(material_json, "scalars", "Second_UseScreenUV")
    screen = 0.0 if screen is None else screen
    # The `SecondTex_UVSwitch` weights are the group's inputs, so the weighted mesh-UV path
    # is not a gap to report.
    if 0 < screen < 1:
        found.append("Second_UseScreenUV %s, between 0 and 1 (not built)" % screen)
    master = json_read.master_defaults(material_json) or {}
    for section, key in UNBUILT:
        if noise_built and key in NOISE_UV_DEFAULTS:
            continue
        value = getattr(material_json, section).get(key)
        if value is not None and value != master.get(section, {}).get(key):
            found.append("%s %s (no input)" % (key, tuple(round(v, 4) for v in value)
                                               if hasattr(value, "__len__") else value))
    if (material_json.scalars.get("E_Tex_UseSecondNoiseMask")
            or material_json.switches.get("E_Tex_UseSecondNoiseMask")):
        found.append("E_Tex_UseSecondNoiseMask")
    array = material_json.textures.get("Second_RGB_Array")
    if array and array != master.get("textures", {}).get("Second_RGB_Array"):
        found.append("Second_RGB_Array")
    return found


def fill_second(ctx_report, export_root, model_dir, material, nodes, material_json):
    node = nodes.get(SECOND)
    if node is None:
        return
    where = "%s/%s" % (material.name, SECOND)
    missed = []
    write_table(node, material_json, SECOND_VALUES, missed)
    for switch in SECOND_SWITCHES:
        if not put(node, switch, bool(material_json.switches.get(switch))):
            missed.append(switch)
    for socket_name, value in SECOND_FIXED.items():
        put(node, socket_name, value)
    noise_built = noise_uv(node, material_json)
    fill_mask(ctx_report, node, material_json, where)
    for key, what in ((SECOND_IMAGE, "the closure samples nothing"),
                      (MASK_KEY, "an empty mask is 0, so the effect is gone")):
        image_node = nodes.get(key)
        image, name = load_texture(ctx_report, export_root, model_dir, material_json, key)
        if image_node is not None and image is not None:
            image_node.image = image
        elif image_node is not None:
            ctx_report.warn("effect", "%s: no file for %s (%s); %s"
                                      % (where, key, name or "none named", what))
    if missed:
        ctx_report.warn("effect", "%s kept %d default(s): %s" % (where, len(missed),
                                                                  ", ".join(missed)))
    unbuilt = warnings_for(material_json, noise_built)
    if unbuilt:
        ctx_report.warn("effect", "%s (%s): %s" % (where, material_json.material,
                                                   "; ".join(unbuilt)))


def fill_rim(ctx_report, material, nodes, material_json):
    node = nodes.get(RIM)
    if node is None:
        return
    missed = []
    write_table(node, material_json, RIM_VALUES, missed)
    if missed:
        ctx_report.warn("effect", "%s/%s kept %d default(s): %s"
                                  % (material.name, RIM, len(missed), ", ".join(missed)))


def fill_mask(ctx_report, node, material_json, where):
    """The effect mask's channel, from the static component mask: RGB into the vector,
    A into `EffectMaskChannel A`. The mask texture is `R_Noise_A_Mask`, in its closure."""
    channel = material_json.masks.get(MASK_CHANNEL)
    from ..core import kinds
    if channel is None and kinds.rules_of(material_json) == kinds.WP_RULES:
        pass                    # A for a weapon, set by `weapon_fx.run`
    elif channel is None:
        # Characters and monsters: an unset channel is A, as the master's static default (and
        # as a weapon's), whatever the group's own default.
        put(node, MASK_CHANNEL, UNSET_MASK_CHANNEL[:3])
        put(node, MASK_CHANNEL + " A", UNSET_MASK_CHANNEL[3])
    else:
        put(node, MASK_CHANNEL, channel[:3])
        put(node, MASK_CHANNEL + " A", channel[3])


def set_switches(nodes, shown):
    """`UseSecond` / `UseRim` follow the state shown, set explicitly either way."""
    for group, on in switches_of(shown).items():
        node = nodes.get(group)
        if node is not None:
            put(node, USE[group], on)


# ------------------------------------------------------------------------------ build

def nodes_of(material):
    """{group or image node name: node} for the effect nodes already in `material`."""
    found = {}
    for node in material.node_tree.nodes:
        if node.type == "GROUP" and node.node_tree is not None:
            group = naming.strip_suffix(node.node_tree.name)
            if group in FRAMES:
                found[group] = node
        elif node.type == "TEX_IMAGE" and naming.strip_suffix(node.name) in IMAGES:
            found[naming.strip_suffix(node.name)] = node
    return found


def build(ctx, name, material, found):
    from ..core import chain
    template = routing.template_for(name, ctx.generations.of(name), ctx.json[name])
    main = effect_compendium.main_group(material, template)
    if main is None or chain.links_out(main) is None or not chain.links_out(main).is_linked:
        ctx.report.warn("effect", "%s asks for %s, but its main group has no linked %s; "
                                  "not built" % (material.name, ", ".join(found),
                                                 chain.MAIN_OUTPUT))
        return None
    anchor = main.location
    made = {}
    for group in (SECOND, RIM):
        if group not in found or group not in ctx.second_rim_recipe:
            continue
        offset = OFFSETS[group]
        made[group] = build_frame(ctx, material, ctx.second_rim_recipe[group],
                                  (anchor.x + offset[0], anchor.y + offset[1]))
    tree = material.node_tree
    second = group_in(made.get(SECOND, {}), SECOND)
    for group in (SECOND, RIM):
        node = group_in(made.get(group, {}), group)
        if node is None:
            continue
        if not chain.insert(material, main, node):
            ctx.report.warn("effect", "%s: %s could not join the chain" % (material.name,
                                                                          group))
            continue
        if group == RIM:
            if second is not None and MASK_OUT in second.outputs and MASK_OUT in node.inputs:
                tree.links.new(second.outputs[MASK_OUT], node.inputs[MASK_OUT])
            elif second is not None:
                ctx.report.warn("effect", "%s: %s has no %s output, so the rim is unmasked"
                                          % (material.name, SECOND, MASK_OUT))
            if MAIN_NORMAL in main.outputs:
                tree.links.new(main.outputs[MAIN_NORMAL], node.inputs[MAIN_NORMAL])
            else:
                ctx.report.warn("effect", "%s: %s has no %s output, so the rim faces nothing"
                                          % (material.name, main.node_tree.name, MAIN_NORMAL))
            monster_rim(ctx, material, main, second, node, template == routing.MONSTER)
    return nodes_of(material)


def monster_rim(ctx, material, main, second, rim, monster):
    """`IsMonster`, explicitly either way; on a monster, `Emission` from the core and
    `Second` from `NG_SecondEffect` (unlinked = black = no Second chain)."""
    if IS_MONSTER not in rim.inputs:
        if monster:
            ctx.report.warn("effect", "%s: %s has no %s input -- the compendium's group is "
                                      "older than the monster rim" % (material.name, RIM,
                                                                      IS_MONSTER))
        return
    rim.inputs[IS_MONSTER].default_value = monster
    if not monster:
        return
    tree = material.node_tree
    for source, output, target in ((main, MAIN_EMISSION, MAIN_EMISSION),
                                   (second, SECOND_OUT, SECOND_OUT)):
        if source is None:
            continue
        if output in source.outputs and target in rim.inputs:
            tree.links.new(source.outputs[output], rim.inputs[target])
        else:
            ctx.report.warn("effect", "%s: no %s.%s -> %s.%s link (a socket is missing)"
                                      % (material.name, source.node_tree.name, output, RIM,
                                         target))


def fill(report, export_root, model_dir, material, nodes, found, shown):
    if SECOND in found:
        fill_second(report, export_root, model_dir, material, nodes, found[SECOND])
    if RIM in found:
        fill_rim(report, material, nodes, found[RIM])
    set_switches(nodes, shown)


def run(ctx):
    """Per material that asks: frames, chain, values, textures."""
    built = {}
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    for name, found in getattr(ctx, "second_rim", {}).items():
        material = ctx.materials.get(name)
        if material is None:
            continue
        nodes = build(ctx, name, material, found)
        if not nodes:
            continue
        fill(ctx.report, ctx.export_root, model_dir, material, nodes, found, ctx.json[name])
        built[name] = sorted(g for g in nodes if g in FRAMES)
    ctx.second_rim_nodes = built
    if built:
        ctx.report.note("effect: Second/Rim on %d material(s): %s"
                        % (len(built), "; ".join("%s %s" % (routing.part_of(n) or n,
                                                           "+".join(g for g in groups))
                                                  for n, groups in sorted(built.items()))))
    return built


# ------------------------------------------------------------------------------ states

def toggle(ctx, report):
    """Toggle State: every moving material's Second/Rim follows its new state. A state that
    turns a group on brings its values and textures; one that turns it off only switches
    it off. `ctx` is the switch's own -- `materials` and `json` keyed by the new state."""
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    moved = []
    for new_source, material in ctx.materials.items():
        nodes = nodes_of(material) if material.node_tree else {}
        if not any(g in nodes for g in USE):
            continue
        shown = ctx.json.get(new_source)
        if shown is None:
            continue
        on = switches_of(shown)
        found = {group: shown for group in USE if on[group] and group in nodes}
        if RIM in found and SECOND in nodes:
            found[SECOND] = shown       # the rim's mask
        fill(report, ctx.export_root, model_dir, material, nodes, found, shown)
        moved.append("%s %s" % (new_source, "+".join(g for g in USE if on[g]) or "off"))
    for line in moved:
        report.note("effect: Second/Rim -> %s" % line)
    return moved
