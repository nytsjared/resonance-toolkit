"""`M_FlashDiamond_MP` (Taidaonv's burst Ice and tree VAT; Younuo / Taidaonv stone chunks).

The tangent frame is read from the `.uemodel`; the VAT texture comes only as a float file beside the export, nothing
is shipped; every leaf is filled from its JSON chain; the chunks are not placed until a spawner value set exists. The
module has its own fill; the curve sets are in `data/niagara_curve_groups.json`.

* Template `WW_FlashDiamond_MP` (not a `WW_ES_Master` copy), node `FlashDiamond` (`NG_FlashDiamond`): every unlinked
  input to its interface default, then the chain by name; `UseTranslucent` from the blend mode, `UseMaskTex` /
  `UseNoise` from the statics. Images by slot (`Char_NormalMap`, `Structure_Light_Tex`, `Diamond_MainTex`,
  `StructureNormal_Tex`, `Mask` into the four mask taps, `NG_TexelQuad` sized to it), the colour table's colour space,
  the texture's own address mode. Four `NG_ES_ParticleInputs` links. Blended (overlap off with
  `bHasTranslucentPreDepth`) or Dithered (opaque); backface culling on.
* Permutations: A (Ice: `UseAllUV`, `UseWrappingUV`, `UseNoise`, `UseMaskTex`), A' (no Mask), B (tree: `UseAllUV`,
  `UseWrappingUV`), C (chunks: no statics, opaque). Only the leaf of each that was checked against the game is rebuilt;
  its siblings are reported `permutation_probable`, `MI_FlashDiamond_27002_MP1` `chunk_permutation_assumed`. Rigid-body
  VAT and the no-static translucent leaves are drawn with the placeholder.
* Geometry (A / A' / B): the tangent frame `ww_TangentZ` / `X` / `B` from the `.uemodel` (the `mesh_wpo` reader, X
  re-orthogonalised), UV0-UV3 (a missing set copied from the last), `LightVectors` first, the `GN_Niagara` curve group
  with the emitter's Curve Set, then `GN_ES_VAT` with the MI's `MorphTexture` as a signed float `.exr` beside the export
  (`vat_texture_float_required`: not placed without one). Shadow off. The triangle winding is UEFormat's: it already
  agrees with the imported normals, so it is not reversed.
"""

from pathlib import Path

import bpy

from ...core import json_read, modifiers, naming
from .. import model_effects, row_engine
from ...shading import textures, values

MASTER = "M_FlashDiamond_MP"
RULE = "flash_diamond"
GROUP, NODE = "NG_FlashDiamond", "FlashDiamond"
VAT_GROUP = "GN_ES_VAT"
VAT_KEY = "MorphTexture"
MASK_KEY = "Mask"
MASK_NODES = ("Image Mask 00", "Image Mask 10", "Image Mask 01", "Image Mask 11")
MASK_TAPS = "Mask Taps"
SLOTS = {"Char_NormalMap": ("Image Char",), "Structure_Light_Tex": ("Image Structure",),
         "Diamond_MainTex": ("Image Diamond",), "StructureNormal_Tex": ("Image StructureNormal",), MASK_KEY: MASK_NODES}
PARTICLE_GROUP = "NG_ES_ParticleInputs"
PARTICLE_LINKS = (("ParticleColor", "ParticleColor"), ("ParticleColor A", "ParticleColor A"), ("DP0.y", "DP0.y"),
                  ("DP0.z", "DP0.z"))
SET_HERE = ("UseTranslucent", "UseMaskTex", "UseNoise")
ADDRESS = {"TA_Wrap": "REPEAT", "TA_Clamp": "EXTEND", "TA_Mirror": "MIRROR"}
TRANSLUCENT = ("BLEND_Translucent", "BLEND_Additive", "BLEND_Modulate", "BLEND_AlphaComposite", "BLEND_AlphaHoldout")
PRE_DEPTH = "bHasTranslucentPreDepth"
# The permutations by their statics and the leaf of each that was checked against the game.
PERMUTATIONS = {"A": {"UseAllUV", "UseWrappingUV", "UseNoise", "UseMaskTex"}, "A'": {"UseAllUV", "UseWrappingUV", "UseNoise"},
                "B": {"UseAllUV", "UseWrappingUV"}, "C": set()}
CAPTURED = {"A": "MI_Ice_750002_MP", "B": "MI_Trans_Vertex_Feixue_TreeGrowth_15003_MP1", "C": "MI_FlashDiamond_27001_MP"}
ASSUMED_CHUNK = "MI_FlashDiamond_27002_MP1"
VAT_PERMUTATIONS = ("A", "A'", "B")
RIGID = "UseRigidbodyVAT"
# The master's own statics, on in all four checked leaves (the chain reports them with the leaf's): not a permutation.
BASE_ON = {"Render_FlashDiamond", "Render_FlashDiamond_In", "Render_FlashDiamond_Out", "Render_Structure",
           "UsedWithNiagaraParticle"}
UV_LAYERS = ("UV0", "UV1", "UV2", "UV3")
# The mesh-family fallback of the Curve Set (reported; the curves are verified per system and emitter only).
FAMILIES = (("Mod_Feixue_TreeGrowth_", "TreeGrowth"), ("Mod_Feixue_IceSpine_", "IceSpine"), ("Mod_Feixue_bingzhu_", "IceSpine"))
VAT_INPUTS = {"VertexAnim_Frame": 1.0, "VertexAnim_TimeDebug": 1.0, "VertexAnim_Strength": 1.0}
# Test-only: folders searched for `<texture>.exr` after the export's own folder (the tests point it at the build's EXRs).
TEST_FLOAT_DIRS = []


def handles(master):
    return master == MASTER or row_engine.has_rule(master, RULE)


# ---------------------------------------------------------------------- permutation

def on_switches(info):
    return {k for k, v in (getattr(info.json, "switches", {}) or {}).items() if v and not k.endswith("InMobile")}


def statics(info):
    """The statics on top of the master's own (`BASE_ON`, on in every checked leaf)."""
    return on_switches(info) - BASE_ON


def permutation(info):
    """'A' / "A'" / 'B' / 'C', 'rigid' (rigid-body VAT) or 'undecoded'."""
    found = statics(info)
    if RIGID in found:
        return "rigid"
    if BASE_ON - on_switches(info):
        return "undecoded"              # one of the master's own render passes switched off: never checked
    translucent = info.blend in TRANSLUCENT
    for name, wanted in PERMUTATIONS.items():
        if found == wanted and (translucent if name in VAT_PERMUTATIONS else not translucent):
            return name
    return "undecoded"


def vat_texture(ctx, info, key=VAT_KEY):
    """The MI's VAT (or another `key` float texture) as a signed float file: `<texture>.exr` beside the export's file
    (the extractor's float export), else the test folders; None when there is none."""
    from .. import effect_materials, effect_sources
    view = effect_materials.merged(info.json)
    written = view.textures.get(key)
    if not written or json_read.is_ignored(written):
        return None, None
    name = effect_sources.leaf(effect_sources.norm(written)).split(".")[0]
    path = info.json.resolved.get(key) or json_read.resolve_texture(written, effect_sources.root_of(ctx))
    places = ([Path(path).with_suffix(".exr")] if path else []) + [Path(d) / (name + ".exr") for d in TEST_FLOAT_DIRS]
    return next((p for p in places if p.is_file()), None), name


def refuse(ctx, plan, mis):
    """A renderer drawing a `M_FlashDiamond_MP` MI that cannot be placed, reported: drawn with the placeholder
    (rigid-body VAT, an undecoded permutation) or not placed (the chunks, no float VAT). Returns True when refused."""
    for mi in mis:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is None or not handles(info.master):
            continue
        perm, leaf = permutation(info), info.name
        why, undecoded = None, False
        if perm == "rigid":
            why, undecoded = "not supported: rigid-body VAT", True
            row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: %s (LocationTex / RotationTex)" % (leaf, why))
        elif perm == "undecoded":
            why = "permutation not supported (statics %s, %s)" % (sorted(statics(info)) or "none", info.blend)
            undecoded = True
            row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: %s; the PS, the pass and the alpha chain are "
                            "unverified, so it is drawn with the placeholder" % (leaf, why))
        elif perm == "C":
            why = "chunks need a GN_ParticleSpawn value set (none known)"
            row_engine.code(ctx, "warn", "chunks_not_placed", "%s: %s; the material is built only when one exists" % (leaf, why))
        else:
            path, name = vat_texture(ctx, info)
            if path is None:
                why = "no float VAT texture (%s.exr)" % name
                row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s is exported as .hdr only (positive "
                                "values; the VAT is signed); not placed until the float export exists" % (leaf, name))
        if why and undecoded:
            from .. import placeholder
            placeholder.mark(plan, why)
            return True
        if why:
            plan.update(placed=False, reason=why)
            return True
    return False


# ---------------------------------------------------------------------- material

def node_of(material):
    return material.node_tree.nodes.get(NODE) or next(
        (n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None
         and naming.strip_suffix(n.node_tree.name) == GROUP), None)


def address(path):
    """The texture's own address mode (its JSON beside the file), or None."""
    data = json_read.load(Path(path).with_suffix(".json")) if path else None
    for entry in data if isinstance(data, list) else []:
        props = entry.get("Properties") or {} if isinstance(entry, dict) else {}
        for key in ("AddressX", "AddressY"):
            if key in props:
                return ADDRESS.get(props[key])
        for key in ("AddressX", "AddressY"):
            if key in entry:
                return ADDRESS.get(entry[key])
    return None


def fill(ctx, material, info, obj):
    """The copy's `FlashDiamond` from the chain, its images, links and settings. Returns (written, missed)."""
    from .. import effect_materials, effect_sources
    where = "%s/%s" % (material.name, NODE)
    node = node_of(material)
    if node is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s has no %s node, so it keeps the template's values" % (material.name, NODE))
        return 0, 0
    perm = permutation(info)
    found = statics(info)
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and hasattr(item, "default_value"):
            socket = next((s for s in node.inputs if s.identifier == item.identifier), None)
            if socket is not None and not socket.is_linked and hasattr(socket, "default_value"):
                try:
                    socket.default_value = item.default_value
                except (TypeError, ValueError, AttributeError):
                    pass
    view = effect_materials.merged(info.json)
    translucent = info.blend in TRANSLUCENT
    switches = {"UseTranslucent": translucent, "UseMaskTex": "UseMaskTex" in found, "UseNoise": "UseNoise" in found}
    for name, value in switches.items():
        if name in node.inputs:
            node.inputs[name].default_value = value
    written, missed = values.write_matches(node, view, set(SET_HERE), report=ctx.report, where=where)
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    images(ctx, material, info, view, switches["UseMaskTex"], where)
    links = material.node_tree.links
    source = values.group_node(material, PARTICLE_GROUP)
    for output, socket_name in PARTICLE_LINKS:
        out = source.outputs.get(output) if source is not None else None
        into = node.inputs.get(socket_name)
        if out is None or into is None:
            row_engine.code(ctx, "warn", "particle_inputs_missing", "%s: %s.%s -> %s is missing"
                            % (where, PARTICLE_GROUP, output, socket_name))
            continue
        links.new(out, into)
    pre_depth = bool(json_read.base_property(info.json, PRE_DEPTH))
    if translucent:
        material.surface_render_method = "BLENDED"
        material.use_transparency_overlap = not pre_depth
    else:
        material.surface_render_method = "DITHERED"
    material.use_backface_culling = True
    if obj is not None:
        obj.visible_shadow = False
    report_permutation(ctx, info, perm, where)
    return len(written) + len(switches), len(missed)


def images(ctx, material, info, view, mask_on, where):
    """The slots' textures (the colour table's colour space, the texture's address mode); the mask taps only with
    `UseMaskTex`."""
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    for key, names in SLOTS.items():
        nodes = [n for n in (model_effects.image_node_named(material, name) for name in names) if n is not None]
        if not nodes:
            continue
        written = view.textures.get(key)
        if key == MASK_KEY and not mask_on:
            for image_node in nodes:
                image_node.image = None            # compiled out: empty, not the default white
            continue
        if not written or (json_read.is_ignored(written) and not textures.is_white_default(written)):
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keeps the template's"
                                       % (material.name, key, effect_sources.leaf(effect_sources.norm(written)), names[0]))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        mode = address(path)
        for image_node in nodes:
            image_node.image = image
            if mode and key != MASK_KEY:
                image_node.extension = mode
        if key == MASK_KEY:
            taps = material.node_tree.nodes.get(MASK_TAPS)
            width, height = image.size[:]
            if taps is not None and width and height:
                taps.inputs["Width"].default_value, taps.inputs["Height"].default_value = float(width), float(height)


def report_permutation(ctx, info, perm, where):
    if info.name == ASSUMED_CHUNK:
        row_engine.code(ctx, "warn", "chunk_permutation_assumed", "%s: never verified; built as the chunks (C)" % where)
    elif CAPTURED.get(perm) != info.name:
        row_engine.code(ctx, "warn", "permutation_probable", "%s: permutation %s by its statics; the checked leaf is %s"
                        % (where, perm, CAPTURED.get(perm, CAPTURED["A"] if perm == "A'" else "?")))


# ---------------------------------------------------------------------- geometry

def family_curve_set(mesh_name):
    leaf = naming.strip_suffix(mesh_name)
    return next((curve_set for prefix, curve_set in FAMILIES if leaf.startswith(prefix)), None)


def pad_uvs(ctx, obj, where):
    """UV0-UV3 present: a missing set is a copy of the last one (the game's vertex shader reads min(k, NumTexCoords - 1))."""
    layers = obj.data.uv_layers
    if not len(layers):
        return False
    padded = []
    for name in UV_LAYERS:
        if name in layers:
            continue
        last = layers[len(layers) - 1]
        source = [loop.uv[:] for loop in last.data]
        made = layers.new(name=name)
        if made is None:                # the mesh already has the most UV maps Blender allows
            row_engine.code(ctx, "warn", "uv_sets_padded", "%s: no room for %s, so it is not padded" % (where, name))
            break
        for loop, co in zip(made.data, source):
            loop.uv = co
        padded.append("%s = %s" % (name, last.name))
    if padded:
        row_engine.code(ctx, "note", "uv_sets_padded", "%s: %s" % (where, ", ".join(padded)))
    return True


def apply(ctx, mesh, step, where):
    """The VAT permutations (A / A' / B) on a placed mesh, after its materials and curve group: the tangent frame,
    UV0-UV3, `LightVectors` first, `GN_ES_VAT` last. Returns the VAT modifier or None."""
    from . import mesh_wpo, refraction_mp
    from .. import effect_materials, effect_sources
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    info = next((i for i in ctx.placer.materials.values() if i is not None and i.name in names and handles(i.master)),
                None)
    if info is None or permutation(info) not in VAT_PERMUTATIONS:
        return None
    mesh.visible_shadow = False
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".uemodel")
    if path is not None:
        mesh_wpo.write_tangents(ctx, mesh, path, orthogonal=True)
    pad_uvs(ctx, mesh, where)
    light = modifiers.add_modifier(ctx, mesh, "LightVectors", modifiers.LIGHT_VECTORS)
    if light is not None:
        modifiers.fill_light_vectors(ctx, light)
        mesh.modifiers.move(len(mesh.modifiers) - 1, 0)
    from .. import curve_tables
    if not curve_tables.has_curve_group(mesh):           # GN_Niagara or GN_NiagaraTable
        row_engine.code(ctx, "warn", "curve_set_missing", "%s: no GN_Niagara curve group, so the VAT phase stays 1 and the "
                        "colour white" % where)
    group = refraction_mp.groups_named(ctx, (VAT_GROUP,)).get(VAT_GROUP)
    exr, name = vat_texture(ctx, info)
    if group is None or exr is None:
        row_engine.code(ctx, "warn", "vat_texture_float_required" if exr is None else "vat_group_missing",
                        "%s: no %s; the mesh stays at rest" % (where, ("%s.exr" % name) if exr is None else VAT_GROUP))
        return None
    image = next((i for i in bpy.data.images if i.filepath and Path(bpy.path.abspath(i.filepath)) == exr), None) \
        or bpy.data.images.load(str(exr), check_existing=True)
    textures.set_colorspace(image, "Non-Color")
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    image.use_half_precision = False
    modifier = mesh.modifiers.new("VAT", "NODES")
    modifier.node_group = group
    ids = modifiers.input_identifiers(group)
    view = effect_materials.merged(info.json)
    settings = {VAT_KEY: image, "UV1 Attr": "UV1", "Unit Scale": 0.01}
    for key, default in VAT_INPUTS.items():
        settings[key] = float(view.scalars.get(key, default))
    for key, value in settings.items():
        if key in ids:
            modifiers.set_input(modifier, ids[key], value)
    row_engine.code(ctx, "note", "vat_frame_from_mi", "%s: GN_ES_VAT on %s, VertexAnim_Frame %g (the MI's), TimeDebug %g, "
                    "Strength %g" % (where, exr.name, settings["VertexAnim_Frame"], settings["VertexAnim_TimeDebug"],
                                     settings["VertexAnim_Strength"]))
    return modifier
