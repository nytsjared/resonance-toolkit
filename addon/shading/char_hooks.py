"""The crystal overlay, the region mask and the view-angle tint of a character material, on the hooks of its main group.

`NG_Shader_Character_V2` and `NG_Shader_Eye` call a closure in the middle of their own shading. Here the closure zones
are built in the material and filled from its JSON:

* `Use_FlashDiamond`  -> `NG_CrystalDiamond` on `Crystal Hook` (body and eye)
* `UseFresnel`        -> `NG_FresnelTint` on `Base Color Hook` (body only)
* `UseIDAlphaTex`     -> the red channel of `IDAlphaTex` on the main group's `ID Alpha`, on the crystal and on the
  sparkle, which all leave out what the picture has black

An eye's `TpyeMask` (the game's spelling) is one picture with four masks: green the sparkle, blue the strength of the
crystal, alpha the region ID. The eye reads it at the UV its depth effect shifted.

**States**: a zone is built when the worn material or one it can be swapped to turns the switch on; the hook's own
switch follows the material shown (`toggle`), and with it the values. A hook that is off changes nothing.
"""

from . import colorspace, effect_compendium, fx, textures, values
from ..core import json_read, paths

CRYSTAL, TINT = "NG_CrystalDiamond", "NG_FresnelTint"
USE = {CRYSTAL: "Use_FlashDiamond", TINT: "UseFresnel"}
HOOK = {CRYSTAL: "Crystal Hook", TINT: "Base Color Hook"}
HOOK_SWITCH = {CRYSTAL: "UseCrystalHook", TINT: "UseBaseColorHook"}
ITEMS = {
    CRYSTAL: (("RGBA", "Base Color"), ("VECTOR", "Normal"), ("FLOAT", "Region ID"), ("VECTOR", "Light Direction"),
              ("VECTOR", "UV Offset")),
    TINT: (("RGBA", "Base Color"), ("VECTOR", "Normal"), ("FLOAT", "Region ID"), ("FLOAT", "Damage Mask")),
}
LABEL = {CRYSTAL: "Crystal", TINT: "View Tint"}
OUT = "Color"
EYE_GROUP = "NG_Shader_Eye"

USE_ID_ALPHA, ID_ALPHA_KEY, ID_ALPHA = "UseIDAlphaTex", "IDAlphaTex", "ID Alpha"
TYPE_MASK, STRENGTH, REGION = "TpyeMask", "Strength Mask", "Region ID"
PARALLAX = "Parallax Offset"
EYE_UV_NODE = "EyeUV"
# The eye's region ID is its mask's alpha in fifths.
ID_STEPS = 5.0
ID_TOP = 0.99

BASE_TEX = "Crystal_Base_Tex"
CRYSTAL_TEXTURES = (BASE_TEX, "Crystal_Bump_Tex", "Diamond_MainTex")
# What the body master falls back to; an export older than the crystal names other pictures there.
_COMMON = "Client/Content/Aki/Character/Role/CommonTexture/"
BODY_TEXTURES = {
    BASE_TEX: _COMMON + "Normal/T_Normal_03_N.1",
    "Crystal_Bump_Tex": "Client/Content/Aki/Effect/Texture/Normal/T_Normal_Flowmap_230001.0",
    "Diamond_MainTex": _COMMON + "Special/T_Special_01_D.1",
}
TWO_CHANNEL, TWO_CHANNEL_FORMAT = "BaseTexTwoChannel", "PF_BC5"
UV_PICKS = ("DiamondNormal_UV", "DiamondColor_UV")
NORMAL_PICK = UV_PICKS[0]
PANNER = ("Diamond_PannerSpeed_X", "Diamond_PannerSpeed_Y")
TIME = "Time"
# Set or fed here, so not a missing value.
QUIET = (TIME, TWO_CHANNEL, STRENGTH, ID_ALPHA, "Base Color", "Normal", REGION, "Light Direction", "UV Offset",
         "Damage Mask", "UV0", "UV1", "UV2", "UV3")
PREFIX = "Hook "


def main_node(material):
    return values.group_node(material, values.V2_GROUP) or values.group_node(material, EYE_GROUP)


def is_eye(main):
    return values.naming.same(main.node_tree.name, EYE_GROUP)


def wants(material_json, group, eye):
    """The switch decides; the eye has no tint."""
    return bool(material_json is not None and material_json.switches.get(USE[group])) and not (eye and group == TINT)


def sources_for(ctx, name):
    """{group: the MaterialJson it takes its values from}: the worn one, else one it can be swapped to."""
    from ..states import state_switch
    states = [ctx.json[name]]
    model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
    if model_dir is not None:
        lent = getattr(ctx, "model_materials", None) or json_read.ModelMaterials()
        states += [json_read.read_material(other, model_dir, ctx.export_root, None, lent)
                   for other in state_switch.other_states(name, model_dir, lent, set(ctx.json), ctx.export_root,
                                                          ctx.model_path) if other != name]
    found = {}
    for group in USE:
        state = next((s for s in states if s.switches.get(USE[group])), None)
        if state is not None:
            found[group] = state
    return found


def prepare(ctx):
    """Who gets what, and the groups, once."""
    ctx.char_hooks, ctx.char_hook_groups = {}, {}
    for name in ctx.json:
        main = main_node(ctx.materials.get(name))
        found = sources_for(ctx, name) if main is not None else {}
        found = {g: s for g, s in found.items() if wants(s, g, is_eye(main))}
        lacking = [g for g in found if HOOK[g] not in main.inputs]
        if lacking:
            ctx.report.warn("effect", "%s: the shader file's %s has no %s, so %s is not built"
                                      % (name, main.node_tree.name, ", ".join(HOOK[g] for g in lacking),
                                         ", ".join(LABEL[g] for g in lacking)))
        found = {g: s for g, s in found.items() if g not in lacking}
        if found:
            ctx.char_hooks[name] = found
    needed = {g for found in ctx.char_hooks.values() for g in found}
    if not needed:
        return {}
    compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn("effect", "%s was not found, so %s were not built"
                                  % (effect_compendium.COMPENDIUM, ", ".join(sorted(needed))))
        ctx.char_hooks = {}
        return {}
    ctx.char_hook_groups = fx.append_groups(ctx, compendium, needed)
    return ctx.char_hooks


# ------------------------------------------------------------------------------- nodes

def add(tree, idname, name, at, frame=None):
    node = tree.nodes.new(idname)
    node.name = node.label = PREFIX + name
    node.location = at
    node.parent = frame
    return node


def zone(tree, name, ins, outs, at, frame, width):
    start = add(tree, "NodeClosureInput", name + " In", at, frame)
    end = add(tree, "NodeClosureOutput", name + " Out", (at[0] + width, at[1]), frame)
    start.pair_with_output(end)
    end.define_signature = False
    for kind, item in ins:
        end.input_items.new(kind, item)
    for kind, item in outs:
        end.output_items.new(kind, item)
    return start, end


def uv_node(tree, index, at, frame):
    node = add(tree, "ShaderNodeUVMap", "UV%d" % index, at, frame)
    node.uv_map = "UV%d" % index
    return node


def picture(ctx, material, material_json, key, fallback=None):
    """(image, path) of one texture parameter: the material's own, else `fallback`, else the master's. Reported when
    there is none."""
    written = material_json.textures.get(key)
    path = (getattr(material_json, "resolved", None) or {}).get(key) if written else None
    if not written:
        written = fallback or ((json_read.master_defaults(material_json) or {}).get("textures") or {}).get(key)
    if written and path is None:
        path = json_read.resolve_texture(written, ctx.export_root, getattr(material_json, "model_dir", None),
                                         getattr(material_json, "home_dirs", ()))
    image = textures.load_image(path, ctx.report) if path is not None and path.is_file() else None
    if image is None:
        ctx.report.warn("texture", "%s: no file for %s (%s)" % (material.name, key, written or "not named"))
        return None, None
    textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image, path


def two_channel(path):
    """Does the game store this picture in two channels (its blue then reads 0)?"""
    json_path = path.with_suffix(".json")
    entry = colorspace.texture_entry(json_read.load(json_path)) if json_path.is_file() else None
    return bool(entry) and entry.get("PixelFormat") == TWO_CHANNEL_FORMAT


def image_node(tree, name, image, at, frame):
    node = add(tree, "ShaderNodeTexImage", name, at, frame)
    node.image = image
    return node


def eye_uv(tree, at, frame):
    """The UV the eye itself reads."""
    found = tree.nodes.get(EYE_UV_NODE)
    return (found if found is not None else uv_node(tree, 0, at, frame)).outputs[0]


def type_mask(tree, image, offset, at, frame, tag):
    """The eye's packed mask at the shifted UV. Returns (red green blue node, region ID socket)."""
    shift = add(tree, "ShaderNodeVectorMath", tag + " Shifted UV", at, frame)
    shift.operation = "ADD"
    tree.links.new(eye_uv(tree, (at[0] - 220, at[1]), frame), shift.inputs[0])
    tree.links.new(offset, shift.inputs[1])
    mask = image_node(tree, tag + " Eye Mask", image, (at[0] + 180, at[1]), frame)
    tree.links.new(shift.outputs[0], mask.inputs[0])
    split = add(tree, "ShaderNodeSeparateColor", tag + " Mask Channels", (at[0] + 460, at[1]), frame)
    tree.links.new(mask.outputs["Color"], split.inputs[0])
    last = mask.outputs["Alpha"]
    for step, (title, operation, value) in enumerate((("Alpha Top", "MINIMUM", ID_TOP), ("Alpha Steps", "MULTIPLY", ID_STEPS),
                                                      ("Region ID", "FLOOR", None))):
        math = add(tree, "ShaderNodeMath", "%s %s" % (tag, title), (at[0] + 460 + 180 * step, at[1] - 180), frame)
        math.operation = operation
        tree.links.new(last, math.inputs[0])
        if value is not None:
            math.inputs[1].default_value = value
        last = math.outputs[0]
    return split, last


def id_alpha(ctx, material, main, material_json):
    """The region mask onto the main group. Returns its socket, or None when the material has none."""
    if not material_json.switches.get(USE_ID_ALPHA) or ID_ALPHA not in main.inputs:
        return None
    image, _path = picture(ctx, material, material_json, ID_ALPHA_KEY)
    if image is None:
        return None
    tree = material.node_tree
    x, y = main.location.x - 900, main.location.y - 1500
    node = image_node(tree, "Region Mask", image, (x, y), None)
    tree.links.new(uv_node(tree, 0, (x - 220, y), None).outputs[0], node.inputs[0])
    split = add(tree, "ShaderNodeSeparateColor", "Region Mask Red", (x + 300, y), None)
    tree.links.new(node.outputs["Color"], split.inputs[0])
    tree.links.new(split.outputs[0], main.inputs[ID_ALPHA])
    return split.outputs[0]


def region_mask(material):
    """The region mask's socket in a material that has one (the sparkle reads it too), else None."""
    node = material.node_tree.nodes.get(PREFIX + "Region Mask Red")
    return node.outputs[0] if node is not None else None


def hook_node(material, group):
    return values.group_node(material, group)


def build(ctx, material, main, group, tree_group):
    """One hook's zone with its group inside, linked into the main group. Returns (group node, frame, zone input)."""
    tree = material.node_tree
    x = main.location.x - 1500
    y = main.location.y - (2100 if group == CRYSTAL else 3900)
    frame = tree.nodes.new("NodeFrame")
    frame.name = frame.label = LABEL[group]
    start, end = zone(tree, LABEL[group], ITEMS[group], (("RGBA", OUT),), (x, y), frame, 800)
    node = add(tree, "ShaderNodeGroup", LABEL[group], (x + 400, y), frame)
    node.node_tree = tree_group
    for _kind, item in ITEMS[group]:
        tree.links.new(start.outputs[item], node.inputs[item])
    tree.links.new(node.outputs[0], end.inputs[OUT])
    tree.links.new(end.outputs[0], main.inputs[HOOK[group]])
    return node, frame, start


def crystal_inputs(ctx, material, main, node, frame, start, material_json, mask):
    """The crystal's pictures, UV maps, masks and clock."""
    tree = material.node_tree
    eye = is_eye(main)
    x, y = start.location.x, start.location.y
    for index, key in enumerate(CRYSTAL_TEXTURES):
        image, path = picture(ctx, material, material_json, key, None if eye else BODY_TEXTURES[key])
        zone_in, zone_out = zone(tree, key, (("VECTOR", "Vector"),), (("RGBA", OUT),), (x - 1300, y - 320 * index),
                                 frame, 560)
        tex = image_node(tree, key, image, (zone_in.location.x + 220, zone_in.location.y), frame)
        tree.links.new(zone_in.outputs[0], tex.inputs[0])
        tree.links.new(tex.outputs["Color"], zone_out.inputs[0])
        tree.links.new(zone_out.outputs[0], node.inputs[key])
        if key == BASE_TEX and path is not None:
            node.inputs[TWO_CHANNEL].default_value = two_channel(path)
    if eye:
        # The eye reads its facets at the shifted first UV and has no parameter for it.
        node.inputs[NORMAL_PICK].default_value = (1.0, 0.0, 0.0)
        node.inputs[NORMAL_PICK + "_A"].default_value = 0.0
        image, _path = picture(ctx, material, material_json, TYPE_MASK)
        if image is not None:
            split, region = type_mask(tree, image, start.outputs["UV Offset"], (x - 500, y - 1100), frame, "Crystal")
            tree.links.new(split.outputs[2], node.inputs[STRENGTH])
            tree.links.new(region, node.inputs[REGION])
    for index in range(4):
        weights = [tuple(node.inputs[k].default_value)[index] if index < 3 else node.inputs[k + "_A"].default_value
                   for k in UV_PICKS]
        if any(weights):
            tree.links.new(uv_node(tree, index, (x + 180, y - 260 - 120 * index), frame).outputs[0],
                           node.inputs["UV%d" % index])
    if any(node.inputs[key].default_value for key in PANNER):       # a still picture needs no clock
        clock = add(tree, "GeometryNodeInputSceneTime", "Scene Time", (x + 180, y - 740), frame)
        tree.links.new(clock.outputs["Seconds"], node.inputs[TIME])
    if mask is not None:
        tree.links.new(mask, node.inputs[ID_ALPHA])


def reset(node, skip):
    """The free inputs back to the group's defaults, so a value the next state does not name is not the last one's."""
    for item in node.node_tree.interface.items_tree:
        if item.item_type != "SOCKET" or item.in_out != "INPUT" or item.name in skip or item.name in QUIET:
            continue
        socket = next((s for s in node.inputs if s.identifier == item.identifier), None)
        if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
            values.write(socket, item.default_value)


def write_values(report, material, node, material_json, eye):
    skip = {NORMAL_PICK, NORMAL_PICK + "_A"} if eye else set()
    reset(node, skip)
    _written, missed = values.write_matches(node, material_json, skip, report=report,
                                            where="%s/%s" % (material.name, node.name))
    return [m for m in missed if m not in QUIET]


def run(ctx):
    """Every zone, after the value pass and before the sparkle, which reads the region mask."""
    built = {}
    for name, material in ctx.materials.items():
        main = main_node(material)
        if main is None or name not in ctx.json:
            continue
        mask = id_alpha(ctx, material, main, ctx.json[name])
        done = [ID_ALPHA] if mask is not None else []
        for group, source in getattr(ctx, "char_hooks", {}).get(name, {}).items():
            tree_group = getattr(ctx, "char_hook_groups", {}).get(group)
            if tree_group is None:
                continue
            node, frame, start = build(ctx, material, main, group, tree_group)
            write_values(ctx.report, material, node, source, is_eye(main))
            if group == CRYSTAL:
                crystal_inputs(ctx, material, main, node, frame, start, source, mask)
            main.inputs[HOOK_SWITCH[group]].default_value = wants(ctx.json[name], group, is_eye(main))
            done.append(LABEL[group])
        if done:
            built[name] = done
    if built:
        ctx.report.note("effect: " + "; ".join("%s: %s" % (n, ", ".join(d)) for n, d in sorted(built.items())))
    return built


def toggle(ctx, report):
    """Toggle State: each hook's switch and values follow the state shown. The value reset turned the switches off."""
    for name, material in ctx.materials.items():
        main = main_node(material)
        if main is None:
            continue
        for group in USE:
            node = hook_node(material, group)
            if node is None:
                continue
            on = wants(ctx.json.get(name), group, is_eye(main))
            if on:
                write_values(report, material, node, ctx.json[name], is_eye(main))
            main.inputs[HOOK_SWITCH[group]].default_value = on
