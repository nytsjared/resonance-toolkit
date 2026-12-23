"""`M_AdvancedEffect_Depth_CM_ForDragon` and `M_AdvancedEffect_Depth_CM_ForDragon_Outline` on `WW_ES_Master`.

Jinxi's dragon (`EJinxiLongMd10011` / `Md20011`, checked against the game), and from the game files only, unverified:
Lucy's veils (`MI_Tran_Lucy_HeiRu_Snake_810031_CM` / `_CM2`, ReplaceMaterial controllers), Bulante's anchor, Calbrena's
snake and wing rim. The map rows' `recipe` `fordragon` names this module. The compendium needs
the newer `NG_ES_Master` panels, `NG_ES_UVSwitch4`, `NG_ES_DepthDither` and
`GN_ES_AdvScreenPivot`, the shader file `GN_Outlines` > `UseVertexNormal`; without them the
copy stays the legacy `NG_ES_Master` (`fordragon_not_installed`).

* `after_fill` (`row_engine.after_fill`) -- the socket rules: the four-way UV switches (`UseAllUV`: the vectors into
  `<block>_UVSwitch` / ` A`, the two-way `G` selectors 0), `UseSecondTex` on with `Second_Contorl` (0, 1, 0) where the MI
  has no Second (the colour is then (E + `Base_bAddSecond`) x tint), `UseNormalMap` = Masked on the ForDragon master (not
  `_Outline`), `Rim_EffectAsEmissiveColor` as its absolute value, `Dissolve ClampTime` from `DIssolve_TimeOffset`, the
  depth dither on with `DepthDitherFactorDay`, `Rim Normal Flip` on an outline-shell copy; the render settings (Masked:
  Dithered, `AlphaTestOffset` 0, culling = not `TwoSided`; Translucent / Additive: Blended, culling on; a Translucent
  copy with `UseAdvancedScreenPosition` and a translucent pre-depth pass: Dithered, so the body writes depth and hides
  the outline shell inside its silhouette).
* `after_images` (`model_effects.fill_one`, `after_copy` on a placed copy) -- the material-side frames:
  `Frame Extra UV` (mesh `UV1` into the group's `UV1`; `UV2` / `UV3` linked only on an older compendium whose group
  takes them as inputs, else read by the noise mask alone), `Frame Normal Texture` (the
  `BaseNormalTexture` closure), `Frame Dither Noise` (`NG_DitherCell` + the engine's 64 x 64 noise, UE's
  `Good64x64TilingNoiseHighFreq`, Closest; the render size at import), `Frame Noise Mask` (`UseNoiseMask`: N x m into
  `Dyn Noise Mul`); a white Second where the MI has none.
* `apply_object` (`model_effects.strip_modifiers`) -- `GN_ES_AdvScreenPivot` last on an object wearing a
  `UseAdvancedScreenPosition` copy.
* `outline_*` (`shading/outlines.py`) -- an OL MI on the `_Outline` master (the snake's `OL_Snake`) outlines its body
  with a `WW_ES_Master` copy of that MI as `GN_Outlines` > `Outline Material` (`Rim Normal Flip` on), filled in stage 6
  like the model's other effect copies; `UseVertexNormal` on for the models the row lists (`vertex_normal_models`: the
  Calbrena wing, whose UV1 is a copy of UV0 rather than an encoded normal).
"""

import bpy

from .. import row_engine
from ...core import json_read, naming, package
from ...shading import textures, values
from ...core import reroute

MASTER = "M_AdvancedEffect_Depth_CM_ForDragon"
OUTLINE_MASTER = MASTER + "_Outline"
RECIPE = "fordragon"
BLEND_ADDITIVE, BLEND_TRANSLUCENT = "BLEND_Additive", "BLEND_Translucent"
# The five texture blocks: the JSON's four-way switch and the group's two-way UV0 / UV1 selector.
BLOCKS = {"Noise": "UVSwitch", "Second": "Second_UVSwitch G", "Base": "Base_UVSwitch G",
          "Mask": "Mask_UVSwitch G", "Dissolve": "Dissolve_UVSwitch G"}
# Statics the rebuild covers without a group input of that name: the mobile ones, the LOD switch, the outline VS's
# `UseOutlineMax` (not compiled), `UseCharacterDither` (identity at the MI values), `UseNoiseMask`
# (the material frame), `UseBase` (always drawn).
HONOURED_STATICS = ("UseSecondInMobile", "UseNoiseInMobile", "UseLod", "UseOutlineMax", "UseCharacterDither",
                    "UseNoiseMask", "UseBase")
KNOWN_STATICS = ("UseNoise", "UseSecondTex", "UseMaskTex", "UseDissolve", "UseRim", "UseAllUV",
                 "UseAdvancedScreenPosition") + HONOURED_STATICS
SHELL = "ww_fordragon_shell"            # on a copy drawn as an outline shell: `Rim Normal Flip` on
FRAME_EXTRA_UV, FRAME_NORMAL = "Frame Extra UV", "Frame Normal Texture"
FRAME_DITHER, FRAME_NOISE_MASK = "Frame Dither Noise", "Frame Noise Mask"
UVSWITCH4, DITHER_CELL, PIVOT = "NG_ES_UVSwitch4", "NG_DitherCell", "GN_ES_AdvScreenPivot"
NORMAL_KEY, NOISE_MASK_KEY = "BaseNormalTexture", "NoiseMask"
DITHER_IMAGE = "Image Dither64"
NORMAL_ITEM, UV_ITEM = "Normal Tex", "UV"
DITHER_PERIOD, DITHER_STEPS = 64.0, 5.0
FINAL_GAIN = 0.2


def handles(master):
    return bool(master) and row_engine.row_of(master).get("recipe") == RECIPE


def block(master):
    """The row's `fordragon` block."""
    return row_engine.row_of(master).get(RECIPE) or {}


def honoured(master):
    return HONOURED_STATICS if handles(master) else ()


def installed(node, master):
    """The compendium's `NG_ES_Master` has the ForDragon panels."""
    return node is not None and all(name in node.inputs for name in block(master).get("requires") or ())


def put(node, name, value):
    socket = node.inputs.get(name)
    if socket is not None and not socket.is_linked:
        values.set_socket(socket, value)


def blend_of(material_json):
    return json_read.base_property(material_json, "BlendMode")


def pre_depth_dithered(material_json, view):
    """A Translucent copy with the object-centred screen UV and a translucent pre-depth pass (the snake's body slots):
    Dithered, so the body writes depth and the outline shell shows only beyond its silhouette."""
    from .. import model_effects
    return (blend_of(material_json) == BLEND_TRANSLUCENT and bool(view.switches.get("UseAdvancedScreenPosition"))
            and model_effects.pre_depth(material_json))


# ------------------------------------------------------------------------------ values and settings

def after_fill(ctx, material, node, master, view, material_json, where):
    """The socket rules and the render settings (module docstring). Returns True for a copy of this master."""
    if not handles(master):
        return False
    if not installed(node, master):
        row_engine.code(ctx, "warn", "fordragon_not_installed", "%s: NG_ES_Master has no ForDragon inputs (%s); "
                        "%s. The copy is the legacy NG_ES_Master, without depth dither, "
                        "four-way UVs or the normal map" % (where, ", ".join(
                            n for n in block(master).get("requires") or () if n not in node.inputs),
                            package.OLDER_COMPENDIUM))
        return True
    switches, scalars, colors = view.switches, view.scalars, view.colors
    all_uv = bool(switches.get("UseAllUV"))
    put(node, "UseAllUV", all_uv)
    for name, selector in BLOCKS.items():
        switch = tuple(float(c) for c in tuple(colors.get(name + "_UVSwitch") or (1.0, 0.0, 0.0, 0.0))[:4])
        switch = (switch + (0.0,) * 4)[:4]
        put(node, name + "_UVSwitch", switch[:3])
        put(node, name + "_UVSwitch A", switch[3])
        put(node, selector, 0.0 if all_uv else switch[1])           # without UseAllUV: lerp(UV0, UV1, .y)
    if not switches.get("UseSecondTex"):
        put(node, "Second_Contorl", (0.0, 1.0, 0.0))               # colour = (E + Base_bAddSecond) x tint
    blend = blend_of(material_json)
    masked = blend == row_engine.BLEND_MASKED
    put(node, "UseNormalMap", masked and bool(block(master).get("normal_map")))
    put(node, "Normal UV0 Or UV1", float(scalars.get("Normal UV0 Or UV1", 0.0)))
    put(node, "NormalTili", float(scalars.get("NormalTili", 1.0)))
    if "Rim_EffectAsEmissiveColor" in scalars:
        put(node, "Rim_EffectAsEmissiveColor", abs(float(scalars["Rim_EffectAsEmissiveColor"])))
    put(node, "Dissolve ClampTime", float(scalars.get("DIssolve_TimeOffset", 0.0)))
    put(node, "UseDepthDither", True)                                 # every permutation of the master
    put(node, "DepthDitherFactorDay", float(scalars.get("DepthDitherFactorDay", 4.0)))
    put(node, "Final Color Gain", FINAL_GAIN)                          # the x 1.2 after the BumpNoise lerp
    put(node, "Rim Normal Flip", bool(material.get(SHELL)))
    put(node, "UseAdvancedScreenPosition", bool(switches.get("UseAdvancedScreenPosition")))
    put(node, "UseRim", bool(switches.get("UseRim")))
    put(node, "Additive", blend == BLEND_ADDITIVE)
    if masked:
        put(node, row_engine.USE_ALPHA_TEST, True)
        put(node, row_engine.CLIP, float(json_read.base_property(material_json, row_engine.CLIP)))
        put(node, row_engine.CLIP_OFFSET, 0.0)                    # the clip is on the dither value v
        material.surface_render_method = "DITHERED"
        material.use_backface_culling = not json_read.base_property(material_json, "TwoSided")
    else:
        put(node, row_engine.USE_ALPHA_TEST, False)
        put(node, row_engine.CLIP_OFFSET, 0.0)                    # inert with the test off; this master's value
        material.surface_render_method = "DITHERED" if pre_depth_dithered(material_json, view) else "BLENDED"
        material.use_backface_culling = True
    unknown = sorted(k for k, on in switches.items() if on and k not in KNOWN_STATICS)
    if unknown:
        row_engine.code(ctx, "warn", "unsupported_static", "%s: %s on -- not a static the rebuild of %s covers; not "
                        "built" % (where, ", ".join(unknown), master))
    if switches.get("UseCharacterDither"):
        row_engine.code(ctx, "note", "character_dither_identity", "%s: UseCharacterDither -- identity at the MI's "
                        "values (E_Dither_UseDither 0), not built" % where)
    return True


# ------------------------------------------------------------------------------ material-side frames

def _new(tree, kind, name, frame=None, location=(0.0, 0.0)):
    node = tree.nodes.new(kind)
    node.name = node.label = name
    node.location = location
    if frame is not None:
        node.parent = frame
    return node


def _frame(tree, name, label):
    old = tree.nodes.get(name)
    if old is not None:
        for child in [n for n in tree.nodes if n.parent == old]:
            tree.nodes.remove(child)
        tree.nodes.remove(old)
    frame = tree.nodes.new("NodeFrame")
    frame.name, frame.label = name, label
    return frame


def _out(node, name):
    return next((s for s in node.outputs if s.name == name and s.enabled), None)


def _in(node, name):
    return next((s for s in node.inputs if s.name == name and s.enabled), None)


def groups(ctx, names):
    from . import refraction_mp
    return refraction_mp.groups_named(ctx, names)


def uv_map(tree, node, socket_name, layer, frame, location):
    """A `UV Map` node reading mesh `layer` into the group's `socket_name` (the template's when it has one); left
    unlinked where the group has no such input (it reads the mesh's UV2 / UV3 itself)."""
    socket = node.inputs.get(socket_name)
    source = reroute.source_node(socket) if socket is not None else None
    if source is None or source.type != "UVMAP":
        source = _new(tree, "ShaderNodeUVMap", "UV Map " + layer, frame, location)
        if socket is not None:
            tree.links.new(source.outputs["UV"], socket)
    source.uv_map = layer
    return source


def after_images(ctx, material, master, view, material_json, where):
    """The material-side frames on a filled copy (module docstring). Returns True when built."""
    node = values.group_node(material, row_engine.GROUP)
    if not handles(master) or not installed(node, master):
        return False
    tree = material.node_tree
    x = min((n.location.x for n in tree.nodes), default=0.0)
    y = min((n.location.y for n in tree.nodes), default=0.0) - 400.0
    frame = _frame(tree, FRAME_EXTRA_UV, "Extra UV maps (TEXCOORD1 / 2 / 3)")
    maps = {layer: uv_map(tree, node, layer, layer, frame, (x + 250.0 * i, y))
            for i, layer in enumerate(("UV0", "UV1", "UV2", "UV3")) if layer in uv_layers_read(view)}
    maps["UV1"].uv_map = "UV1"                  # this master's UV1 is mesh TEXCOORD1 (the family's UV1 input reads UV2)
    if not view.switches.get("UseSecondTex"):
        second = _image_node(material, "Image Second")
        if second is not None:
            second.image = textures.white_default()            # no Second compiled: a white item
    if node.inputs["UseNormalMap"].default_value:
        normal_frame(ctx, material, node, view, material_json, (x, y - 300.0), where)
    dither_frame(ctx, material, node, master, (x, y - 600.0), where)
    if view.switches.get("UseNoiseMask"):
        noise_mask_frame(ctx, material, node, maps, view, material_json, (x, y - 1000.0), where)
    return True


def uv_layers_read(view):
    """The mesh UV layers the copy reads: UV0 / UV1 always, UV2 / UV3 only where a four-way switch weights them (an
    unweighted layer stays unlinked, 0 x 0; a mesh without it is then not reported)."""
    found = ["UV0", "UV1"]
    if view.switches.get("UseAllUV"):
        weights = [tuple(v)[:4] for k, v in view.colors.items() if k.endswith("_UVSwitch")]
        found += [layer for index, layer in ((2, "UV2"), (3, "UV3"))
                  if any(len(w) > index and abs(float(w[index])) > 1e-9 for w in weights)]
    return found


def _image_node(material, name):
    from .. import model_effects
    return model_effects.image_node_named(material, name)


def texture(ctx, material_json, view, key, colorspace, where):
    from .. import model_effects
    path = model_effects.image_path(ctx, material_json, view, key) if view.textures.get(key) else None
    image = textures.load_image(path, ctx.report) if path is not None else None
    if image is None:
        row_engine.code(ctx, "warn", "fordragon_texture_missing", "%s: no file for %s (%s)"
                        % (where, key, view.textures.get(key)))
        return None
    textures.set_colorspace(image, colorspace if colorspace is not None else textures.colorspace_for(path, ctx.report))
    textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def normal_frame(ctx, material, node, view, material_json, at, where):
    """`BaseNormalTexture` in a closure zone (`UV` -> `Normal Tex`), Non-Color, into `Normal Texture`."""
    tree = material.node_tree
    frame = _frame(tree, FRAME_NORMAL, "Normal texture closure (BaseNormalTexture)")
    zone_in = _new(tree, "NodeClosureInput", "Closure Input Normal", frame, at)
    zone_out = _new(tree, "NodeClosureOutput", "Closure Output Normal", frame, (at[0] + 500.0, at[1]))
    zone_in.pair_with_output(zone_out)
    zone_out.define_signature = False
    zone_out.input_items.new("VECTOR", UV_ITEM)
    zone_out.output_items.new("RGBA", NORMAL_ITEM)
    image_node = _new(tree, "ShaderNodeTexImage", "Image Normal", frame, (at[0] + 250.0, at[1]))
    image_node.interpolation, image_node.extension = "Linear", "REPEAT"
    image_node.image = texture(ctx, material_json, view, NORMAL_KEY, textures.NON_COLOR, where)
    tree.links.new(_out(zone_in, UV_ITEM), image_node.inputs["Vector"])
    tree.links.new(image_node.outputs["Color"], _in(zone_out, NORMAL_ITEM))
    tree.links.new(_out(zone_out, "Closure"), node.inputs["Normal Texture"])


def dither_image(ctx, master):
    """The engine's 64 x 64 dither noise from the export (`data/shader_assets.json` lists it), Non-Color, or None."""
    package = block(master).get("dither_texture")
    root = getattr(ctx, "export_root", None) or getattr(ctx, "placer_root", None)
    path = json_read.resolve_texture(package, root) if package and root is not None else None
    image = textures.load_image(path, ctx.report) if path is not None else None
    if image is not None:
        textures.set_colorspace(image, textures.NON_COLOR)
    return image


def dither_frame(ctx, material, node, master, at, where):
    """n = (noise[px mod 64, py mod 64] + (2 py + px) mod 5) / 6 into `Dither Noise` (pixel from the top left; the
    game's per-frame offset is 0 here, so the pattern is static)."""
    tree = material.node_tree
    found = groups(ctx, (DITHER_CELL,))
    if found.get(DITHER_CELL) is None:
        row_engine.code(ctx, "warn", "fordragon_groups_missing", "%s: no %s in the compendium; the depth dither has "
                        "no per-pixel noise (n = 0)" % (where, DITHER_CELL))
        return False
    image = dither_image(ctx, master)
    if image is None:
        row_engine.code(ctx, "warn", "fordragon_dither_missing", "%s: the engine dither noise %s is not in the "
                        "export (Essentials > Shader assets brings it); the depth dither has no per-pixel noise (n = 0)"
                        % (where, block(master).get("dither_texture")))
        return False
    frame = _frame(tree, FRAME_DITHER, "Dither noise n (64 x 64 engine texture + 5-step pattern)")
    x, y = at
    window = _new(tree, "ShaderNodeTexCoord", "Dither Win", frame, (x, y))
    cell = _new(tree, "ShaderNodeGroup", "Dither Cell", frame, (x + 200.0, y))
    cell.node_tree = found[DITHER_CELL]
    width, height = view_size(ctx)
    for name, value in (("ViewSizeX", width), ("ViewSizeY", height), ("Dither Pixel Scale", 1.0),
                        ("Period", DITHER_PERIOD)):
        cell.inputs[name].default_value = value
    tree.links.new(window.outputs["Window"], cell.inputs["Window"])

    def math(name, operation, first, second, third=None, location=(0.0, 0.0)):
        made = _new(tree, "ShaderNodeMath", name, frame, location)
        made.operation, made.use_clamp = operation, False
        for index, value in enumerate((first, second, third)[:3 if third is not None else 2]):
            if isinstance(value, bpy.types.NodeSocket):
                tree.links.new(value, made.inputs[index])
            else:
                made.inputs[index].default_value = value
        return made

    step = 1.0 / DITHER_PERIOD
    cell_u = math("Cell U", "MULTIPLY_ADD", cell.outputs["Cell X"], step, step / 2.0, (x + 400.0, y))
    cell_v = math("Cell V", "MULTIPLY_ADD", cell.outputs["Cell Y"], -step, 1.0 - step / 2.0, (x + 400.0, y - 180.0))
    uv = _new(tree, "ShaderNodeCombineXYZ", "Cell UV", frame, (x + 600.0, y))
    tree.links.new(cell_u.outputs[0], uv.inputs["X"])
    tree.links.new(cell_v.outputs[0], uv.inputs["Y"])
    sample = _new(tree, "ShaderNodeTexImage", DITHER_IMAGE, frame, (x + 800.0, y))
    sample.interpolation, sample.extension, sample.image = "Closest", "REPEAT", image
    tree.links.new(uv.outputs["Vector"], sample.inputs["Vector"])
    red = _new(tree, "ShaderNodeSeparateColor", "Dither R", frame, (x + 1100.0, y))
    red.mode = "RGB"
    tree.links.new(sample.outputs["Color"], red.inputs["Color"])
    walk = math("2Py + Px", "MULTIPLY_ADD", cell.outputs["Pixel Y"], 2.0, cell.outputs["Pixel X"], (x + 400.0, y - 360.0))
    pattern = math("pat", "FLOORED_MODULO", walk.outputs[0], DITHER_STEPS, location=(x + 600.0, y - 360.0))
    summed = math("R + pat", "ADD", red.outputs["Red"], pattern.outputs[0], location=(x + 1300.0, y))
    noise = math("n", "MULTIPLY", summed.outputs[0], 1.0 / (DITHER_STEPS + 1.0), location=(x + 1500.0, y))
    tree.links.new(noise.outputs[0], node.inputs["Dither Noise"])
    row_engine.code(ctx, "note", "fordragon_dither_view", "%s: the dither cell uses the render size %d x %d at import; "
                    "it does not follow a later change" % (where, width, height))
    return True


def view_size(ctx):
    from ...shading import outlines
    scene = getattr(ctx, "scene", None) or bpy.context.scene
    return outlines.view_size(scene)


def noise_mask_frame(ctx, material, node, maps, view, material_json, at, where):
    """`UseNoiseMask`: m = lerp(r, 1 - r, bInvertNoiseMask) of the NoiseMask texture on its own four-way UV, into
    `Dyn Noise Mul` (N x m for every noise consumer)."""
    tree = material.node_tree
    found = groups(ctx, (UVSWITCH4, "NG_ES_UV"))
    missing = [n for n, g in found.items() if g is None]
    if missing:
        row_engine.code(ctx, "warn", "fordragon_groups_missing", "%s: %s not in the compendium; the noise mask is not "
                        "built" % (where, ", ".join(missing)))
        return False
    scalars, colors = view.scalars, view.colors
    frame = _frame(tree, FRAME_NOISE_MASK, "Noise mask (N x m)")
    x, y = at
    switch = tuple(float(c) for c in tuple(colors.get("NoiseMask_UVSwitch") or (1.0, 0.0, 0.0, 0.0))[:4])
    tile = tuple(float(c) for c in tuple(colors.get("NoiseMask_UV") or (1.0, 1.0, 0.0, 0.0))[:4])
    four = _new(tree, "ShaderNodeGroup", "NM UV4", frame, (x, y))
    four.node_tree = found[UVSWITCH4]
    for layer, source in maps.items():
        tree.links.new(source.outputs["UV"], four.inputs[layer])
    four.inputs["Switch"].default_value = switch[:3]
    four.inputs["Switch A"].default_value = switch[3]
    uv = _new(tree, "ShaderNodeGroup", "NM UV", frame, (x + 250.0, y))
    uv.node_tree = found["NG_ES_UV"]
    tree.links.new(four.outputs["UV"], uv.inputs["UV"])
    tree.links.new(four.outputs["UV"], uv.inputs["UV1"])
    for name, value in (("UVSwitch", 0.0), ("bScreenUV", float(scalars.get("NoiseMask_bScreenUV", 0.0))),
                        ("Rotation", float(scalars.get("NoiseMask_Rotation", 0.0))), ("UVParam", tile[:3]),
                        ("UVParam A", tile[3]), ("Offset", (0.0, 0.0, 0.0)), ("DynOffset", 0.0), ("bClamp", 0.0),
                        ("ClampTime", 0.0), ("PreAdd", (0.0, 0.0, 0.0)), ("PostAdd", (0.0, 0.0, 0.0)),
                        ("UseScreenUVInput", False)):
        uv.inputs[name].default_value = value
    clock = reroute.source(node.inputs["Time"])
    if clock is not None:
        tree.links.new(clock, uv.inputs["Time"])                 # pan x the effect clock
    sample = _new(tree, "ShaderNodeTexImage", "Image NoiseMask", frame, (x + 500.0, y))
    sample.interpolation, sample.extension = "Linear", "REPEAT"
    sample.image = texture(ctx, material_json, view, NOISE_MASK_KEY, None, where)
    tree.links.new(uv.outputs["UV"], sample.inputs["Vector"])
    red = _new(tree, "ShaderNodeSeparateColor", "NM R", frame, (x + 800.0, y))
    red.mode = "RGB"
    tree.links.new(sample.outputs["Color"], red.inputs["Color"])
    inverse = _new(tree, "ShaderNodeMath", "1 - m", frame, (x + 1000.0, y - 150.0))
    inverse.operation = "SUBTRACT"
    inverse.inputs[0].default_value = 1.0
    tree.links.new(red.outputs["Red"], inverse.inputs[1])
    pick = _new(tree, "ShaderNodeMix", "Invert Pick", frame, (x + 1200.0, y))
    pick.data_type, pick.clamp_factor = "FLOAT", False
    _in(pick, "Factor").default_value = float(scalars.get("bInvertNoiseMask", 0.0))
    float_ins = [s for s in pick.inputs if s.type == "VALUE" and s.name in ("A", "B")]
    tree.links.new(red.outputs["Red"], float_ins[0])
    tree.links.new(inverse.outputs[0], float_ins[1])
    result = next(s for s in pick.outputs if s.type == "VALUE")
    tree.links.new(result, node.inputs["Dyn Noise Mul"])
    return True


# ------------------------------------------------------------------------------ objects

def apply_object(ctx, obj, material, master, material_json, where):
    """`GN_ES_AdvScreenPivot` last on an object wearing a `UseAdvancedScreenPosition` copy. Returns True when
    added. Without it the object-centred screen UV reads 0 and the Second layer sticks to the screen corner."""
    if not handles(master) or not bool((getattr(material_json, "switches", {}) or {}).get("UseAdvancedScreenPosition")):
        return False
    found = groups(ctx, (PIVOT,)).get(PIVOT)
    if found is None:
        row_engine.code(ctx, "warn", "fordragon_groups_missing", "%s: no %s in the compendium; the Second layer reads "
                        "the screen corner" % (where, PIVOT))
        return False
    if any(m.type == "NODES" and m.node_group is not None and naming.same(m.node_group.name, PIVOT)
           for m in obj.modifiers):
        return False
    modifier = obj.modifiers.new(PIVOT, "NODES")
    modifier.node_group = found
    return True


# ------------------------------------------------------------------------------ outline shell

def outline_row(material_json):
    """(master, row block `outline_slot`) when the OL MI's chain reaches a ForDragon row that draws as an outline
    shell, else (None, None)."""
    from ...shading import routing
    master, row = routing.map_row(material_json)
    found = (row or {}).get("outline_slot") if handles(master) else None
    return (master, found) if isinstance(found, dict) else (None, None)


def vertex_normal(master, model_path):
    """`GN_Outlines` > `UseVertexNormal` for this model (the wing's UV1 is a UV0 copy, not an encoded normal)."""
    from pathlib import Path
    stem = Path(str(model_path or "")).stem.lower()
    models = {m.lower() for m in (outline_row_block(master).get("vertex_normal_models") or ())}
    return stem in models


def outline_row_block(master):
    return row_engine.row_of(master).get("outline_slot") or {}


SHELL_KEY = "@outline"                  # ctx.json / ctx.materials key of a shell copy: `<OL MI>@outline`


def outline_copy(ctx, source, name, material_json, master):
    """The `WW_ES_Master` copy an `_Outline` OL MI draws as `GN_Outlines` > `Outline Material` for `source`, made once
    per OL MI and kept for the stage-6 fill (`register_shells`). The copy or None (reported)."""
    from ...shading import heart, materials, routing
    shells = ctx.__dict__.setdefault("fordragon_shells", {})
    key = name + SHELL_KEY
    if key in shells:
        return shells[key][1]
    template = getattr(ctx, "refraction_template", None) or heart.append_material(
        ctx, routing.REFRACTION, "effect", "the ForDragon outline shells are not built")
    if template is None:
        return None
    ctx.refraction_template = template
    copy = template.copy()
    copy.name = "WW_%s_%s" % (name, ctx.character)
    copy[materials.TEMPLATE_IMAGES] = materials.template_images(copy)
    copy[values.TEMPLATE_VALUES] = values.template_values(copy, routing.REFRACTION)
    copy[materials.SOURCE_PROPERTY] = name
    copy["ww_master"] = master
    copy[SHELL] = True
    shells[key] = (material_json, copy)
    return copy


def register_shells(ctx):
    """Stage 6, before the effect fill: the shell copies join `ctx.json` / `ctx.materials` under `<OL MI>@outline`,
    so `model_effects.run` fills them like the model's other effect copies."""
    for key, (material_json, copy) in (getattr(ctx, "fordragon_shells", None) or {}).items():
        ctx.json[key], ctx.materials[key] = material_json, copy


def after_copy(ctx, material, info, where):
    """A placed copy (`effect_materials.material_for`): the Nodes 9 frames. Returns True when built."""
    if not handles(info.master):
        return False
    from .. import effect_materials
    return after_images(ctx, material, info.master, effect_materials.merged(info.json), info.json, where)
