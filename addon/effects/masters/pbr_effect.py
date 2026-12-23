"""`M_PBRShadingEffect01_MP` (Xinyuehu's PBR trails and rings) and the `M_PBREffect_MP` family: `M_PBREffect_MP` and
the masters whose map row is `same_as` it (`M_PBREffect_InfiniteSpace_MP`).

The family fills the same template and group but reads its own texture keys (`DiffuseTexture`, `NormalTexture`,
`PBRMaskTexture`), maps the leaf key `PBRUVScale` onto the input `PBR_UVScale`, writes the row's forced inputs last,
turns `UseLitAlpha` on for a translucent leaf, and uses Dithered with culling by `TwoSided`; it reads no IBL and
skips the note about borrowed lighting values. Every row field is read from the leaf's own master, not from one constant.

The IBL cube is read as a float `<cube>.exr` beside the cube's JSON, else left empty (FModel and the extractor write
them, engine cubes included); the float textures only as `.exr`, never `.hdr`.

* Template `WW_PBRShadingEffect01_MP` (not a `WW_ES_Master` copy), node `PBR01` (`NG_PBRShadingEffect01`): every
  unlinked input to its interface default (`MI_PBREffect_a03_360002_MP`'s values in the game), then the chain by name
  (a 4-vector `X` -> `X` / `X A`). Switches: `UseAllUV`, `UseSecondTex`, `UsePBRNormalTex`, `UsePBRMask` direct (always written, off
  when the chain does not set them); `UsePathDeformNormal` = `UsePathDeform` and `UseSoftBodyNormalTex` (assumed);
  `UseDefaultLitReflection` = the resolved `ShadingModel` is DefaultLit (`bOverride_ShadingModel` with no value = the
  struct default). The Niagara-bound inputs (main and point lights, `IBLTint`) keep the group's (the same leaf's
  values), reported. Images Base / Second / PBR D / N / M by slot (the colour table's colour space, Repeat, Linear),
  the IBL on both environment nodes. `NG_ES_ParticleInputs` stays linked. Blended, culling on, overlap off, shadow off,
  for all.
* Geometry, after the materials and the curve group: `LightVectors` moved first; the `GN_Niagara` curve group when
  the table has the emitter (Curve Set `JzTrail02` / `XuliR2s`), else `ww_ParticleColor` = 1 written on the mesh (an
  absent attribute reads black); then `GN_ES_PathDeform` (`UsePathDeform` with real curve textures) or `GN_ES_VAT` ->
  `GN_ES_ParticleScale` -> `GN_ES_MeshFacing` (`UseVAT` with a real `MorphTexture`). A missing float `.exr` skips that
  stage (`vat_texture_float_required`); the shader stays. With the facing stage the object keeps the system's
  transform: no `_Facing` empty, no renderer rotation (`geometry_facing`, the placer's hook).

`M_PBR_AdvancedEffect_CM` (a `same_as` row of the family) is a character-mesh member: a ReplaceMaterial controller puts
it on a character's parts as a Buff State (`controllers.replace_material`, filled here by `fill_model`). Over the family it
reads the Noise / Mask / Dissolve textures, writes more switches and channel keys, turns the clip on for a Masked leaf
with the leaf's clip value, and keeps the object's shadow: the body casts it with the same clip in the game.
"""

from pathlib import Path

import bpy

from ...core import json_read, modifiers, naming
from .. import model_effects, row_engine
from ...shading import routing, textures, values

MASTER = "M_PBRShadingEffect01_MP"
EFFECT_MASTER = "M_PBREffect_MP"
FAMILY = (MASTER, EFFECT_MASTER)
GROUP, NODE = "NG_PBRShadingEffect01", "PBR01"
# The leaves verified against the game's pixels, by their value-set name; the others are built with the same rules.
# The family's second entry is built from the game's pixel shader only (no frame of it was recorded).
VERIFIED = {"MI_PBREffect_a03_360002_MP": "P1", "MI_PBREffect_Skill02_X09002a_MP1": "P2",
            "MI_PBREffect_Inf_A3_Ring_360002_MP": "P3", "MI_PBREffect_Inf_A3_Ring_360001_MP1": "P4",
            "MI_PBREffect_Inf_R2a_Ring_X050009_MP": "P5"}
VERIFIED_FAMILY = {"MI_PBREffect_Inf_R2a_Ring_X050001_MP": "X1", "MI_PBREffect_InfiniteSpace_360003_MP": "IS1"}
DIRECT = ("UseAllUV", "UseSecondTex", "UsePBRNormalTex", "UsePBRMask")
PATH_NORMAL, PATH_SWITCHES = "UsePathDeformNormal", ("UsePathDeform", "UseSoftBodyNormalTex")
LIT, DEFAULT_LIT, SHADING_MODEL = "UseDefaultLitReflection", "MSM_DefaultLit", "ShadingModel"
LIT_INPUTS = ("Lit Sky Color", "Lit Specular", "Lit Roughness")
# Statics with no input: they choose the GN stack, or the game's shader showed no effect of them, or never checked.
STACK_SWITCHES = ("UseVAT", "UsePathDeform", "UseWrappingUV", "Debug - AutoPlay", "UseSoftBodyNormalTex")
NIAGARA_BOUND = ("MainLightColor", "PointLight1Pos", "PointLight1Color", "PointLight1Radius", "PointLight1Att",
                 "PointLight2Pos", "PointLight2Color", "PointLight2Radius", "PointLight2Att", "IBLTint")
SLOTS = {"Base": "Image Base", "Second": "Image Second", "PBR_DiffuseTexture": "Image PBR Diffuse",
         "PBR_NormalTexture": "Image PBR Normal", "PBR_MaskTexture": "Image PBR Mask"}
SLOT_SWITCH = {"Second": "UseSecondTex", "PBR_NormalTexture": "UsePBRNormalTex", "PBR_MaskTexture": "UsePBRMask"}
FAMILY_SLOTS = {"Base": "Image Base", "Second": "Image Second", "DiffuseTexture": "Image PBR Diffuse",
                "NormalTexture": "Image PBR Normal", "PBRMaskTexture": "Image PBR Mask"}
FAMILY_SLOT_SWITCH = {"Second": "UseSecondTex", "NormalTexture": "UsePBRNormalTex", "PBRMaskTexture": "UsePBRMask"}
TEXTURE_GATED = ("UsePBRNormalTex", "UsePBRMask")
# The family's leaf key that fills an input of another name (the input keeps its name): input -> key; the key's first
# two channels fill the input's first two components, the third is zero.
FAMILY_KEY_MAP = {"PBR_UVScale": "PBRUVScale"}
FAMILY_NORMAL = "NormalTexture"
LIT_ALPHA, BLEND_MODE, TRANSLUCENT = "UseLitAlpha", "BlendMode", "BLEND_Translucent"
USE_BASE = "UseBase"
# Inputs fed by one channel of a JSON vector (not by name).
CHANNEL_INPUTS = {"Second_Desaturate": ("Second_Contorl", 0), "Second_Intensity": ("Second_Contorl", 1),
                  "Base_UVSwitch_UV1": ("Base_UVSwitch", 1), "Second_UVSwitch_UV1": ("Second_UVSwitch", 1)}
IMAGE_SETTINGS = dict(interpolation="Linear", extension="REPEAT")
IBL_KEY, IBL_NODES, CUBE_TYPE = "IBLTex", ("Env IBL Spec", "Env IBL Irr"), "TextureCube"
MULTI_MIP_LEVEL = 4                     # the game read level 4 of its seven-mip cube
CURVE_KEYS, VAT_KEY = ("CurveTex", "LUT"), "MorphTexture"
PATH_GROUP, VAT_GROUP, SCALE_GROUP, FACING_GROUP = ("GN_ES_PathDeform", "GN_ES_VAT", "GN_ES_ParticleScale",
                                                    "GN_ES_MeshFacing")
NIAGARA_GROUP = "GN_Niagara"
PATH_INPUTS = ("PathDeform_Reverse", "PathDeform_SizeZ", "PathDeform_Scale", "PathDeform_u0", "PathDeform_ut",
               "PathDeform_CurveScale", "PathDeform_r0", "PathDeform_rt")
VAT_INPUTS = ("VertexAnim_Frame", "VertexAnim_TimeDebug", "VertexAnim_Strength")
PARTICLE_COLOR = "ww_ParticleColor"
FACING_CAPTURE = "MI_PBREffect_Inf_R2a_Ring_X050009_MP"      # GN_ES_MeshFacing's defaults are this ring's
SCALE_TOLERANCE = 1e-4


# ---------------------------------------------------------------------- character mesh (`M_PBR_AdvancedEffect_CM`)
CM_MASTER = "M_PBR_AdvancedEffect_CM"
TEMPLATE = "WW_PBRShadingEffect01_MP"
CM_VERIFIED = {"MI_Mask_Luhesi_Suolian_72001_CM": "A", "MI_Mask_Luhesi_Suolian_72003_CM": "B",
               "MI_Mask_Luhesi_Suolian_72004_CM": "C", "MI_Mask_Luhesi_Suolian_72005_CM": "B"}
CM_DIRECT = ("UseBase", "UseDissolve", "UsePBRDiffuseTex", "UseNoise", "UseMaskTex")
CM_SLOTS = {"Noise": "Image Noise", "Mask": "Image Mask", "Dissolve": "Image Dissolve"}
CM_SLOT_SWITCH = {"Noise": "UseNoise", "Mask": "UseMaskTex", "Dissolve": "UseDissolve"}
CM_CHANNEL_INPUTS = {"Second_NoiseStrength": ("Second_Contorl", 2), "Mask_UVSwitch_UV1": ("Mask_UVSwitch", 1),
                     "Dissolve_UVSwitch_UV1": ("Dissolve_UVSwitch", 1)}
# `PBRUVScale`.BA is the PBR layer's pan: the group's `PBRUVOffset`.z and `PBRUVOffset A`.
CM_PAN_KEY, CM_PAN, CM_PAN_A = "PBRUVScale", "PBRUVOffset", "PBRUVOffset A"
CM_LAYERS, CM_MASKED_CLIP, CM_GBUFFER_AO, CLIP = "UseAllUVLayers", "UseMaskedClip", "UseGBufferAO", "OpacityMaskClipValue"
BLEND_MASKED = "BLEND_Masked"
# Keys the group has no input for: the copy is exact only while the chain holds these values.
CM_UNBUILT = {"PBR_UVSwitch": (1.0, 0.0, 0.0, 0.0), "PBR_bScreenUV": 0.0, "PBR_Rotation": 0.0, "PBR_NoiseScale": 0.0,
              "Mask_NoiseStrength": 0.0, "DIssolve_TimeOffset": 0.0, "UseSpecificTime": 0.0, "EffectTime": 0.0,
              "EffectTimeScale": 1.0, "E_Dither_UseDither": 0.0, "NiagaraShiftColorParam": 0.0}
# The group adds the Dissolve offsets before its clamp, the game after it: the same while the clamp is off.
CM_DISSOLVE_CLAMP, CM_DISSOLVE_OFFSETS = "Dissolve_bClamp", ("Dissolve_UOffset", "Dissolve_VOffset")
UNBUILT_TOLERANCE = 1e-6


def is_character_mesh(master):
    return master == CM_MASTER


def replaces(material_json):
    """The master when a ReplaceMaterial controller's MI is a character-mesh member of this family (a filled map row on
    this template that this module handles), else None."""
    master, row = routing.map_row(material_json)
    status = str((row or {}).get("status") or "")
    if master is None or row.get("template") != TEMPLATE or not status.startswith("decoded"):
        return None
    return master if handles(master) and is_character_mesh(master) else None


def fill_model(ctx, name, material):
    """A state material of a character part (`controllers.replace_material`): the chain under `name` in `ctx.json`,
    filled like a placed copy, with no object (the part keeps its shadow)."""
    from types import SimpleNamespace
    material_json = ctx.json[name]
    info = SimpleNamespace(name=material_json.material, package=None, json=material_json,
                           master=replaces(material_json))
    return fill(ctx, material, info, None)


def cm_switches(ctx, node, info, view, switches, where):
    """The character-mesh rules over the family's switches: the layers' UV pick follows `UseAllUV`, the clip is on for a
    Masked leaf, the material AO follows the PBR mask; a group without the install's inputs is reported."""
    blend = json_read.base_property(info.json, BLEND_MODE)
    found = {CM_LAYERS: switches.get("UseAllUV", False), CM_MASKED_CLIP: blend == BLEND_MASKED,
             CM_GBUFFER_AO: switches.get("UsePBRMask", False)}
    missing = [n for n in ("UseCharacterMesh", "UseNoiseAllUV") if n not in node.inputs]
    if missing:
        row_engine.code(ctx, "warn", "pbrcm_group_missing", "%s: %s has no %s input (the compendium lacks the "
                        "character-mesh install), so the body reads no frame or particle colour"
                        % (where, GROUP, ", ".join(missing)))
    return {k: v for k, v in found.items() if k in node.inputs}


def cm_values(ctx, node, info, view, where):
    """The character-mesh keys of other names: the extra channels, the PBR pan, the leaf's clip value. Returns the
    inputs written."""
    written = []
    for socket_name, (key, channel) in CM_CHANNEL_INPUTS.items():
        source = view.colors.get(key)
        if source is not None and socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            node.inputs[socket_name].default_value = float(tuple(source)[channel])
            written.append(socket_name)
    pan = view.colors.get(CM_PAN_KEY)
    if pan is not None and CM_PAN in node.inputs and not node.inputs[CM_PAN].is_linked:
        node.inputs[CM_PAN].default_value = (0.0, 0.0, float(tuple(pan)[2]))
        written.append(CM_PAN)
    if pan is not None and CM_PAN_A in node.inputs and not node.inputs[CM_PAN_A].is_linked:
        node.inputs[CM_PAN_A].default_value = float(tuple(pan)[3])
        written.append(CM_PAN_A)
    clipped = node.inputs.get(CM_MASKED_CLIP)
    if clipped is not None and clipped.default_value and CLIP in node.inputs:
        clip = json_read.base_property(info.json, CLIP)
        if clip is not None:
            values.set_socket(node.inputs[CLIP], float(clip))
            written.append(CLIP)
    return written


def cm_unbuilt(ctx, view, where):
    """`unbuilt_key` for a key the group has no input for that the chain sets off its built value, and for Dissolve
    offsets under a Dissolve clamp."""
    def held(key):
        if key in view.colors:
            return tuple(float(c) for c in view.colors[key])
        if key in view.scalars:
            return float(view.scalars[key])
        if key in view.switches:
            return 1.0 if view.switches[key] else 0.0
        return None

    for key, built in CM_UNBUILT.items():
        value = held(key)
        if value is None:
            continue
        a = value if isinstance(value, tuple) else (value,)
        b = built if isinstance(built, tuple) else (built,)
        if any(abs(x - y) > UNBUILT_TOLERANCE for x, y in zip(a, b)):
            row_engine.code(ctx, "warn", "unbuilt_key", "%s: %s is %s in the chain; the group has no input for it and "
                            "draws it as %s" % (where, key, value, built))
    clamp = held(CM_DISSOLVE_CLAMP)
    offsets = {k: held(k) for k in CM_DISSOLVE_OFFSETS}
    if clamp and any(offsets.values()):
        row_engine.code(ctx, "warn", "unbuilt_key", "%s: %s %s with %s; the group adds the offsets before the clamp, "
                        "the game after it" % (where, CM_DISSOLVE_CLAMP, clamp,
                                               ", ".join("%s %s" % (k, v) for k, v in offsets.items() if v)))


def handles(master):
    return routing.canonical_master(master) in FAMILY


def is_family(master):
    """The `M_PBREffect_MP` family (its own texture keys, key map and forced inputs), not `M_PBRShadingEffect01_MP`."""
    return routing.canonical_master(master) == EFFECT_MASTER


# ---------------------------------------------------------------------- Paint (`M_PBREffect_Paint_MP`)
# Its row is `same_as` M_PBREffect_MP, so it is a family master; every Paint rule below is keyed on the master's own name.
PAINT_MASTER = "M_PBREffect_Paint_MP"
PAINT_VERIFIED = ("MI_Trans_Aimisi_42052_MP", "MI_Trans_Aimisi_42053_MP", "MI_Trans_Aimisi_42054_MP", "MI_Trans_Aimisi_42055_MP")
PAINT_MASK_KEY, PAINT_STATIC, PAINT_ADDITIVE = "MeshPaintMask", "UsePaintingMask", "BLEND_Additive"
PAINT_OFF = ("UsePBRNormalTex", "UsePBRMask", "UseMaskTex", "UseDefaultLitReflection")
PAINT_TIME_KEYS = ("UseSpecificTime", "EffectTime", "EffectTimeScale")
PAINT_GROUPS = ("GN_NiagaraTable", "GN_ES_ParticleScale", "GN_ES_MeshPaint")


def is_paint(master):
    return master == PAINT_MASTER


def paint_switches(ctx, node, info, view, where):
    """Paint's switches over the family's: `UseMeshPaint` = the static `UsePaintingMask`; `UseLitAlpha` = BlendMode Translucent or
    Additive; `UseLitAdditive` = Additive; the normal / mask / mask-texture / reflection switches off (the leaf binds a default normal)."""
    blend = json_read.base_property(info.json, BLEND_MODE)
    found = {"UseMeshPaint": switch(info.master, view, PAINT_STATIC), LIT_ALPHA: blend in (TRANSLUCENT, PAINT_ADDITIVE),
             "UseLitAdditive": blend == PAINT_ADDITIVE}
    found.update({name: False for name in PAINT_OFF})
    for name in ("UseMeshPaint", "UseLitAdditive"):
        if name not in node.inputs:
            row_engine.code(ctx, "warn", "paint_group_missing", "%s: %s has no %s input (the compendium is older than the Paint inputs)" % (where, GROUP, name))
    return {k: v for k, v in found.items() if k in node.inputs}


def paint_settings(ctx, material, info, view, where):
    """Blended (an additive closure needs it), Backface Culling = not TwoSided, Transparency Overlap on, Specular IOR Level 0 on the
    Principled node (a pure Lambert lobe), `Image Mask` Extend; warnings for what the build does not carry."""
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = not json_read.two_sided(info.json)
    material.use_backface_culling_shadow = material.use_backface_culling
    material.use_transparency_overlap = True
    principled = material.node_tree.nodes.get("Principled BSDF")
    if principled is not None and "Specular IOR Level" in principled.inputs:
        principled.inputs["Specular IOR Level"].default_value = 0.0
    mask = model_effects.image_node_named(material, "Image Mask")
    if mask is not None:
        mask.extension = "EXTEND"
    unread = [k for k in PAINT_TIME_KEYS if view.switches.get(k) or (k == "EffectTime" and view.scalars.get(k))
              or (k == "EffectTimeScale" and view.scalars.get(k) not in (None, 1.0))]
    if unread:
        row_engine.code(ctx, "warn", "paint_time_unbuilt", "%s: %s set in the chain; the group has no socket for it (the master's 0 / 0 / 1 is built), "
                        "so it is not drawn" % (where, ", ".join(unread)))
    if info.name not in PAINT_VERIFIED:
        row_engine.code(ctx, "warn", "paint_unverified", "%s: %s is built with the checked permutation's rules, unverified (checked leaves: %s)"
                        % (where, info.name, ", ".join(PAINT_VERIFIED)))


def paint_stack(ctx, mesh, step, where):
    """The end of the Paint stack: the bindings' `GN_NiagaraTable` (`paint_bindings`), `GN_ES_ParticleScale` when the mesh's table carries a
    scale channel, then `GN_ES_MeshPaint` last (`UseMeshPaint` = the static, `MeshPaintScale` from the chain). Returns the modifiers added."""
    from . import paint_bindings
    from .. import curve_tables, effect_materials
    made = []
    info = info_of(ctx, mesh)
    if info is None or not is_paint(info.master):
        return made
    made += paint_bindings.apply(ctx, mesh, step, where, add_group)
    if any("ww_lut_scale" in table.data.attributes for table in curve_tables.tables_of(mesh)):
        modifier = add_group(ctx, mesh, PAINT_GROUPS[1], {}, where)
        if modifier is not None:
            made.append(modifier)
    view = effect_materials.merged(info.json)
    settings = {"UseMeshPaint": switch(info.master, view, PAINT_STATIC)}
    if "MeshPaintScale" in view.scalars:
        settings["MeshPaintScale"] = float(view.scalars["MeshPaintScale"])
    modifier = add_group(ctx, mesh, PAINT_GROUPS[2], settings, where)
    if modifier is not None:
        made.append(modifier)
    else:
        row_engine.code(ctx, "warn", "paint_projection_missing", "%s: %s is not in the compendium, so the pit is not projected" % (where, PAINT_GROUPS[2]))
    return made


def slots_of(master):
    if is_character_mesh(master):
        return dict(FAMILY_SLOTS, **CM_SLOTS)
    if is_paint(master):
        return dict(FAMILY_SLOTS, **{PAINT_MASK_KEY: "Image Mask"})
    return FAMILY_SLOTS if is_family(master) else SLOTS


def slot_switch_of(master):
    if is_character_mesh(master):
        return dict(FAMILY_SLOT_SWITCH, **CM_SLOT_SWITCH)
    return FAMILY_SLOT_SWITCH if is_family(master) else SLOT_SWITCH


def node_of(material):
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def switch(master, view, name):
    return row_engine.switch_value(master, view, name)


def default_lit(info):
    return json_read.base_property(info.json, SHADING_MODEL) == DEFAULT_LIT


# ---------------------------------------------------------------------- textures

def real(written):
    """A texture the MI binds that is not one of the engine's defaults."""
    return bool(written) and not json_read.is_ignored(written) and not textures.is_white_default(written)


def float_texture(ctx, info, key):
    """(the MI's `key` texture as a float `<name>.exr` beside its export, name) -- the FlashDiamond lookup."""
    from . import flash_diamond
    return flash_diamond.vat_texture(ctx, info, key)


def float_image(path, colorspace="Non-Color"):
    """A float data image: Non-Color, Channel Packed (a premultiply destroys the data), full float."""
    image = next((i for i in bpy.data.images if i.filepath and Path(bpy.path.abspath(i.filepath)) == path), None) \
        or bpy.data.images.load(str(path), check_existing=True)
    textures.set_colorspace(image, colorspace)
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    image.use_half_precision = False
    return image


def bound(written):
    """A slot that reads a texture: one the MI binds, or the white default; not another engine default."""
    return bool(written) and (not json_read.is_ignored(written) or textures.is_white_default(written))


def reads_engine_default(master, key):
    """The family's normal slot: its shader samples the normal texture even when the MI binds the engine's default
    normal, so that default is loaded from the export like any other texture and its switch stays as the row says."""
    return is_family(master) and key == FAMILY_NORMAL


def images(ctx, material, info, view, switches, where):
    """The five slots: the MI's texture (the colour table's colour space, Repeat, Linear); a slot whose switch is off,
    or an engine default other than the white (its switch drops it), stays empty; the white default reads white.
    The family's masters read no IBL, so its environment nodes stay empty without a report."""
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    slot_switch = slot_switch_of(info.master)
    for key, node_name in slots_of(info.master).items():
        image_node = model_effects.image_node_named(material, node_name)
        if image_node is None:
            continue
        image_node.image = None
        if key in slot_switch and not switches.get(slot_switch[key]):
            continue                            # compiled out: empty
        if is_paint(info.master) and key == FAMILY_NORMAL:
            continue                            # Paint: no normal map (the leaf binds the default normal)
        written = view.textures.get(key)
        if not written or (json_read.is_ignored(written) and not textures.is_white_default(written)
                           and not reads_engine_default(info.master, key)):
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            row_engine.code(ctx, "warn", "texture_missing", "%s: no file for %s (%s), so %s stays empty"
                            % (where, key, effect_sources.leaf(effect_sources.norm(written)), node_name))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        image_node.image = image
        for attribute, setting in IMAGE_SETTINGS.items():
            setattr(image_node, attribute, setting)
        if is_paint(info.master) and key == PAINT_MASK_KEY:
            image_node.extension = "EXTEND"             # UE Clamp; sRGB although it is data (the game's BC3_SRGB: Non-Color moves the 0.5 step)
            textures.set_colorspace(image, "sRGB")
    if is_family(info.master):
        for name in IBL_NODES:
            node = model_effects.image_node_named(material, name)
            if node is not None:
                node.image = None
        return
    ibl(ctx, material, info, view, where)


def cube_level(exr):
    """(the equirect file to read, its colour space, the mip, how) from the cube's `.exr.json`: mip 0 of a one-mip
    cube; level 4 of a mip chain (on the one seven-mip cube checked, KuroTetCubemapST_14, the game reads level 4;
    reported); `srgb` (DXT1 `DefaultTextureCube_Low`) -> sRGB, else Non-Color."""
    sidecar = json_read.load(Path(str(exr) + ".json"))
    if not isinstance(sidecar, dict):
        return exr, "Non-Color", 0, "no .exr.json beside it: mip 0, Non-Color"
    space = "sRGB" if sidecar.get("srgb") else "Non-Color"
    mips = sorted((m for m in sidecar.get("mips") or [] if isinstance(m, dict) and m.get("file")), key=lambda m: m.get("mip", 0))
    if len(mips) <= 1:
        return exr, space, 0, "mip 0 (one mip)"
    chosen = mips[min(MULTI_MIP_LEVEL, len(mips) - 1)]
    found = exr.with_name(chosen["file"])
    if not found.is_file():
        return exr, space, 0, "level %d's %s is missing: mip 0" % (chosen.get("mip", 0), chosen["file"])
    return found, space, chosen.get("mip", 0), "level %d of %d (the game's level 4 of a seven-mip cube, assumed)" % (
        chosen.get("mip", 0), len(mips))


def ibl(ctx, material, info, view, where):
    """The cube as one float equirect `<cube>.exr` beside its JSON (written by the extractor and FModel), at
    `cube_level`'s mip, read by both environment nodes; without one the nodes stay empty, reported."""
    from . import flash_diamond
    from .. import effect_sources
    nodes = [n for n in material.node_tree.nodes if n.type == "TEX_ENVIRONMENT" and naming.strip_suffix(n.name) in IBL_NODES]
    for node in nodes:
        node.image = None
    written = view.textures.get(IBL_KEY)
    if not nodes:
        return None
    if not written:
        row_engine.code(ctx, "warn", "ibl_texture_missing", "%s: the chain binds no IBLTex (the master's default is not in "
                        "the export), so the IBL reads black" % where)
        return None
    package = effect_sources.norm(written)
    name = effect_sources.leaf(package).split(".")[0]
    data = effect_sources.package_file(effect_sources.root_of(ctx), package, ".json")
    kind = next((e.get("Type") for e in json_read.load(data) or [] if isinstance(e, dict)), None) \
        if data is not None and data.is_file() else None
    if kind is not None and kind != CUBE_TYPE:
        row_engine.code(ctx, "warn", "ibl_not_cube", "%s: IBLTex %s is a %s, not a TextureCube; the environment nodes "
                        "stay empty" % (where, name, kind))
        return None
    places = ([data.with_suffix(".exr")] if data is not None else []) + [
        Path(d) / (name + ".exr") for d in flash_diamond.TEST_FLOAT_DIRS]
    exr = next((p for p in places if p.is_file()), None)
    if exr is None:
        row_engine.code(ctx, "warn", "ibl_texture_missing", "%s: IBLTex %s has no float equirect %s.exr beside its "
                        "export (re-export it), so the IBL reads black" % (where, name, name))
        return None
    path, space, mip, how = cube_level(exr)
    image = float_image(path, space)
    for node in nodes:
        node.image = image
        node.interpolation = "Linear"
    row_engine.code(ctx, "note" if mip == 0 else "warn", "ibl_level" if mip == 0 else "ibl_level_assumed",
                    "%s: IBL %s, %s, %s" % (where, path.name, how, space))
    return image


# ---------------------------------------------------------------------- material

def fill(ctx, material, info, obj):
    """The copy's `PBR01` from the chain, its switches, images and settings. Returns (written, missed)."""
    from .. import effect_materials, effect_sources
    where = "%s/%s" % (material.name, NODE)
    node = node_of(material)
    if node is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s has no %s node, so it keeps the template's values" % (material.name, NODE))
        return 0, 0
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and hasattr(item, "default_value"):
            socket = next((s for s in node.inputs if s.identifier == item.identifier), None)
            if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
                try:
                    socket.default_value = item.default_value
                except (TypeError, ValueError, AttributeError):
                    pass
    master = info.master
    family = is_family(master)
    neutral = {}
    if family:
        # The scene light: linked to the scene's colours. Then the map's and the row's own defaults.
        from ...shading import scene_colors
        scene_colors.wire_tree(node.id_data)
        neutral = dict(effect_sources.default_values(), **(row_engine.row_of(master).get("defaults") or {}))
        for socket_name, value in neutral.items():
            if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
                values.set_socket(node.inputs[socket_name], value)
    view = effect_materials.merged(info.json)
    if family and json_read.master_defaults(info.json) is None:
        row_engine.code(ctx, "warn", "master_defaults_missing", "%s: the master's defaults are not in the export, so an "
                        "input the chain leaves unset keeps the group's own value" % where)
    character_mesh = is_character_mesh(master)
    switches = {name: switch(master, view, name) for name in DIRECT + (CM_DIRECT if character_mesh else ())}
    # An engine-default normal or mask is "replaced by the switch": its switch off (identity), not an empty node (which
    # reads (0, 0, 0)). The X050009 ring leaf binds T_DefaultNormal_N / T_Default_SceneMask_M.
    for key, name in slot_switch_of(master).items():
        if name in TEXTURE_GATED and switches[name] and not (bound(view.textures.get(key)) or (
                reads_engine_default(master, key) and view.textures.get(key))):
            switches[name] = False
    switches[PATH_NORMAL] = all(switch(master, view, name) for name in PATH_SWITCHES)
    switches[LIT] = default_lit(info)
    if family:
        switches.update(lit_alpha(ctx, node, info, where))
    if is_paint(master):
        switches.update(paint_switches(ctx, node, info, view, where))
    if character_mesh:
        switches.update(cm_switches(ctx, node, info, view, switches, where))
    for name, value in switches.items():
        if name in node.inputs:
            node.inputs[name].default_value = value
    key_map = FAMILY_KEY_MAP if family else {}
    forced = set(row_engine.forced(master, "mesh"))
    handled = set(switches) | set(CHANNEL_INPUTS) | set(key_map) | forced | set(neutral)
    if character_mesh:
        handled |= set(CM_CHANNEL_INPUTS) | {CM_PAN, CM_PAN_A, CLIP}
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    for socket_name, (key, channel) in CHANNEL_INPUTS.items():
        source = view.colors.get(key)
        if source is not None and socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            node.inputs[socket_name].default_value = float(tuple(source)[channel])
            written.append(socket_name)
    for socket_name, key in key_map.items():
        source = view.colors.get(key)
        if source is not None and socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            node.inputs[socket_name].default_value = (float(source[0]), float(source[1]), 0.0)
            written.append(socket_name)
    if character_mesh:
        written += cm_values(ctx, node, info, view, where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    row_engine.force(ctx, node, master, "mesh", where)
    images(ctx, material, info, view, switches, where)
    if family:
        # Dithered keeps the depth write of the game's translucent pass; the game culls back faces unless the material
        # is two-sided.
        material.surface_render_method = "DITHERED"
        material.use_backface_culling = not json_read.two_sided(info.json)
        material.use_backface_culling_shadow = material.use_backface_culling
        if is_paint(master):
            paint_settings(ctx, material, info, view, where)
        if character_mesh:
            # The game draws the body's shadow with the same clip, from both sides.
            material.use_backface_culling_shadow = False
            material.use_transparent_shadow = True
    else:
        # For all leaves: the game's PSO culls back faces; the leaves carry bHasTranslucentPreDepth without its override
        # flag (the master has none), so the resolved property would say false where the game draws the pre-depth pass.
        material.surface_render_method = "BLENDED"
        material.use_backface_culling = True
        material.use_transparency_overlap = False
    if obj is not None and not character_mesh:
        obj.visible_shadow = False
    reports(ctx, info, view, node, switches, where)
    return len(written) + len(switches), len(missed)


def lit_alpha(ctx, node, info, where):
    """`{UseLitAlpha: on}` for a translucent leaf, off for an opaque one: the blend mode as the material chain resolves
    it (an instance's override flag with no value is opaque, a leaf without the flag takes the master's). Another blend
    mode is not supported for this family and stays off, reported; a group without the input is reported."""
    blend = json_read.base_property(info.json, BLEND_MODE)
    if blend not in (TRANSLUCENT, json_read.BASE_DEFAULTS[BLEND_MODE]) and not (is_paint(info.master) and blend == PAINT_ADDITIVE) \
            and not (is_character_mesh(info.master) and blend == BLEND_MASKED):
        row_engine.code(ctx, "warn", "pbreffect_blend_undecoded", "%s: BlendMode %s is not supported for this family, so %s "
                        "stays off" % (where, blend, LIT_ALPHA))
    if LIT_ALPHA not in node.inputs:
        row_engine.code(ctx, "warn", "lit_alpha_missing", "%s: %s has no %s input (the compendium lacks its install), so "
                        "the coverage stays 1" % (where, GROUP, LIT_ALPHA))
        return {}
    return {LIT_ALPHA: blend == TRANSLUCENT}


def reports(ctx, info, view, node, switches, where):
    family = is_family(info.master)
    known = CM_VERIFIED if is_character_mesh(info.master) else VERIFIED_FAMILY if family else VERIFIED
    verified = known.get(info.name)
    if verified is None:
        row_engine.code(ctx, "note", "value_set_unverified", "%s: built by the rules of the verified leaves "
                        "(%s); not checked against the game" % (where, ", ".join(sorted(known.values()))))
    not_built = STACK_SWITCHES + ((USE_BASE,) if family else ())
    unread = sorted(k for k, v in view.switches.items() if v and k not in node.inputs and k not in not_built
                    and not k.endswith("InMobile"))
    if unread:
        row_engine.code(ctx, "warn", "switch_not_in_group", "%s: %s on in the chain; %s has no input for it (no PS effect "
                        "seen or never checked), not drawn" % (where, ", ".join(unread), GROUP))
    if family and USE_BASE in view.switches and not view.switches[USE_BASE]:
        row_engine.code(ctx, "warn", "usebase_off_unbuilt", "%s: %s is off in the chain; %s has no such switch, so the Base "
                        "texture is still read" % (where, USE_BASE, GROUP))
    if is_character_mesh(info.master):
        cm_unbuilt(ctx, view, where)
        return
    row_engine.code(ctx, "note", "niagara_bound_default", "%s: MainLightColor, the point lights and IBLTint are Niagara "
                    "bindings: the group's (a verified leaf's; point lights world-space test inputs in m)" % where)
    if switches.get(LIT) and verified != "P5" and not family:
        row_engine.code(ctx, "note", "lit_values_capture", "%s: DefaultLit; %s are the group's (the R2a ring's flat "
                        "View constants)"
                        % (where, ", ".join(LIT_INPUTS)))


# ---------------------------------------------------------------------- geometry

def info_of(ctx, mesh):
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    return next((i for i in ctx.placer.materials.values() if i is not None and i.name in names and handles(i.master)),
                None)


def stage(ctx, info):
    """'path', 'path_no_curves' (UsePathDeform without real curve textures), 'vat' or None, from the statics and the
    textures (`MI_PBREffect_a03_360002_MP` and `MI_PBREffect_Skill02_X09002a_MP1` have UseVAT on as well)."""
    from .. import effect_materials
    view = effect_materials.merged(info.json)
    if switch(info.master, view, "UsePathDeform"):
        return "path" if all(real(view.textures.get(k)) for k in CURVE_KEYS) else "path_no_curves"
    if switch(info.master, view, "UseVAT") and real(view.textures.get(VAT_KEY)):
        return "vat"
    return None


def geometry_facing(ctx, item):
    """The placer's hook: a renderer whose PBR VAT ring gets `GN_ES_MeshFacing` keeps the system transform (no camera empty,
    no renderer rotation; orientation, pivot and camera offset are geometry)."""
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    for mi in item["materials"] or [m for _s, m in effect_sources.mesh_slots(root, item["mesh"])]:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is not None and handles(info.master) and stage(ctx, info) == "vat" \
                and float_texture(ctx, info, VAT_KEY)[0] is not None:
            return True
    return False


def particle_color(mesh):
    """`ww_ParticleColor` = (1, 1, 1, 1) on a mesh with no `GN_Niagara` (the template's link stays)."""
    data = mesh.data
    attribute = data.attributes.get(PARTICLE_COLOR)
    if attribute is not None and (attribute.domain != "POINT" or attribute.data_type != "FLOAT_COLOR"):
        data.attributes.remove(attribute)
        attribute = None
    if attribute is None:
        attribute = data.attributes.new(PARTICLE_COLOR, "FLOAT_COLOR", "POINT")
    attribute.data.foreach_set("color", [1.0] * (4 * len(attribute.data)))
    data.update()


def add_group(ctx, mesh, name, settings, where):
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (name,)).get(name)
    if group is None:
        row_engine.code(ctx, "warn", "group_missing", "%s: %s is not in the compendium" % (where, name))
        return None
    modifier = mesh.modifiers.new(name, "NODES")
    modifier.node_group = group
    ids = modifiers.input_identifiers(group)
    for key, value in settings.items():
        if key in ids:
            modifiers.set_input(modifier, ids[key], value)
    return modifier


def apply(ctx, mesh, step, where):
    """The geometry stack on a placed mesh, after its materials and curve group. Returns the modifiers added."""
    from . import flash_diamond, mesh_wpo
    from .. import effect_materials, effect_sources
    info = info_of(ctx, mesh)
    if info is None:
        return []
    mesh.visible_shadow = False
    scale = mesh.matrix_world.to_scale()
    if max(scale) - min(scale) > SCALE_TOLERANCE * max(1.0, max(scale)):
        row_engine.code(ctx, "warn", "non_uniform_scale", "%s: scale %s; the shader's Vector Transform needs a uniform "
                        "one" % (where, tuple(round(s, 4) for s in scale)))
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".uemodel")
    if path is not None:
        mesh_wpo.write_tangents(ctx, mesh, path, orthogonal=True)
    flash_diamond.pad_uvs(ctx, mesh, where)
    made = []
    light = modifiers.add_modifier(ctx, mesh, "LightVectors", modifiers.LIGHT_VECTORS)
    if light is not None:
        modifiers.fill_light_vectors(ctx, light)
        mesh.modifiers.move(len(mesh.modifiers) - 1, 0)
        made.append(light)
    from .. import curve_tables
    niagara = curve_tables.has_curve_group(mesh)         # GN_Niagara or GN_NiagaraTable
    if not niagara:
        particle_color(mesh)
    view = effect_materials.merged(info.json)
    kind = stage(ctx, info)
    if kind == "path_no_curves":
        row_engine.code(ctx, "note", "pathdeform_no_curves", "%s: UsePathDeform on, CurveTex / LUT the white default (no "
                        "curve data), so no %s" % (where, PATH_GROUP))
    elif kind == "path":
        found = {key: float_texture(ctx, info, key) for key in CURVE_KEYS}
        missing = [name for exr, name in found.values() if exr is None]
        if missing:
            row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s exported as .hdr only (RGBE drops the signs); "
                            "no %s, the trail undeformed" % (where, ", ".join("%s.exr" % n for n in missing), PATH_GROUP))
        else:
            settings = {key: float_image(exr) for key, (exr, _name) in found.items()}
            settings["UsePathDeform"] = True
            settings.update({k: float(view.scalars[k]) for k in PATH_INPUTS if k in view.scalars})
            modifier = add_group(ctx, mesh, PATH_GROUP, settings, where)
            if modifier is not None:
                made.append(modifier)
                if not niagara:
                    row_engine.code(ctx, "note", "pathdeform_static", "%s: no GN_Niagara Curve Set, so PathDeform_u0 / _r0 "
                                    "are the MI's static %s / %s (the game animates them from its system's curves)"
                                    % (where, settings.get("PathDeform_u0"), settings.get("PathDeform_r0")))
    elif kind == "vat":
        exr, name = float_texture(ctx, info, VAT_KEY)
        if exr is None:
            row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s.exr is missing (the VAT is signed); no VAT, "
                            "particle scale or facing stage, the mesh at rest" % (where, name))
        else:
            settings = {VAT_KEY: float_image(exr), "UV1 Attr": "UV1"}
            settings.update({k: float(view.scalars[k]) for k in VAT_INPUTS if k in view.scalars})
            for group_name, group_settings in ((VAT_GROUP, settings), (SCALE_GROUP, {}), (FACING_GROUP, {})):
                modifier = add_group(ctx, mesh, group_name, group_settings, where)
                if modifier is not None:
                    made.append(modifier)
            if not niagara:
                row_engine.code(ctx, "warn", "curve_set_missing", "%s: no GN_Niagara curve group, so the VAT phase and the "
                                "particle scale stay at rest" % where)
            if info.name != FACING_CAPTURE:
                row_engine.code(ctx, "note", "facing_values_capture", "%s: %s holds the R2a ring's values (orientation, "
                                "pivot, camera offset 46)" % (where, FACING_GROUP))
    if is_paint(info.master):
        made += paint_stack(ctx, mesh, step, where)         # [GN_NiagaraTable] -> GN_ES_ParticleScale -> GN_ES_MeshPaint last
    return made
