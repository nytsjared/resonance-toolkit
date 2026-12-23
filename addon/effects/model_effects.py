"""Effect materials worn by models (not placed effects): every material whose master is filled on
`WW_ES_Master` -- `M_Refraction_CM`, the ToonMask masters and the rest of the family -- gets a copy filled from its
chain, its images, and its objects' modifiers."""


from ..shading import heart, routing, textures, values
from ..core import json_read, modifiers, naming, paths
from ..importer import mesh_split
from . import effect_materials, effect_sources, row_engine
from ..core import reroute

ADDITIVE, BLEND_ADDITIVE = "Additive", "BLEND_Additive"
# node -> (JSON key, colour space)
IMAGES = {"Image Base": ("Base", textures.SRGB), "Image Second": ("Second", textures.SRGB),
          "Image Mask": ("Mask", textures.SRGB), "Image Noise": ("Noise", textures.NON_COLOR)}
IMAGE_DISSOLVE = ("Image Dissolve", "Dissolve")   # a Lupa copy has one; its colour space from the lookup
# Inputs no JSON carries -- the game's values and the assumed ones -- written whatever the template holds, so any
# `NG_ES_Master` material serves as the template. The scene light is the map's default (`fixed`).
FIXED = {"UseAddMix": True, "NoScreenFade": True,
         "ParticleColor": (1.0, 1.0, 1.0, 1.0), "ParticleColor A": 1.0, "Vertex Alpha": 1.0,
         "Opacity_bVertexAlphaToMask": 0.0, "ScreenFadeFrom": 12.0, "ScreenFadeDistance": 30.0,
         "Unit Scale": 0.01, "Offset": (0.0, 0.0, 0.0), "DynOffset": 0.0, "bClamp": 0.0,
         "ClampTime": 0.0, "PreAdd": (0.0, 0.0, 0.0), "PostAdd": (0.0, 0.0, 0.0),
         "Dyn Noise Mul": 1.0, "Dyn Second Offset": 1.0, "Dyn Base Offset": 0.0,
         "Dyn Mask Offset": 0.0, "Dyn Dissolve Offset": 0.0, "Dyn Dissolve Amount": 1.0,
         "Dyn Edge": 1.0, "Dissolve ClampTime": 0.0}
# The JSON's static switches on the group. The master's JSON carries no switch defaults, so an
# absent one is off (a Lupa copy holds UseDissolve on).
SWITCHES = ("UseNoise", "UseSecondTex", "UseMaskTex", "UseDissolve")
# The group's two UV inputs: mesh TEXCOORD0 and TEXCOORD2.
UV_INPUTS = {"UV0": "UV0", "UV1": "UV2"}
# A master's own values in place of FIXED (ToonMask: the screen fade is live).
MASTER_FIXED = {"M_AdvancedEffect_ToonMask": {"NoScreenFade": False}}
# Inputs no JSON carries and FIXED does not write (linked, or the template's). Not reported.
TEMPLATE_INPUTS = ("Time", "UseUVInputs", "UseAddMix", "NoScreenFade", "SceneLightColor",
                   "ParticleColor", "ParticleColor A", "Vertex Alpha", "Opacity_bVertexAlphaToMask",
                   "ScreenFadeFrom", "ScreenFadeDistance", "Unit Scale", "Offset", "DynOffset",
                   "bClamp", "ClampTime", "PreAdd", "PostAdd", "Dyn Noise Mul",
                   "Dyn Second Offset", "Dyn Base Offset", "Dyn Mask Offset",
                   "Dyn Dissolve Offset", "Dyn Dissolve Amount", "Dyn Edge",
                   "Dissolve ClampTime")


def sources(ctx):
    return [name for name in ctx.json if routing.is_es_master(ctx.json[name])]


def image_for(ctx, material, written, path):
    """The file, else the white stand-in for `T_DefaultColorWhite_D`, else None."""
    if path is not None:
        return textures.load_image(path, ctx.report)
    if textures.is_white_default(written):
        ctx.report.note("effect: %s: %s is not in the export; a 1x1 white image stands in"
                        % (material.name, textures.WHITE_DEFAULT))
        return textures.white_default()
    return None


def prepare(ctx):
    """Stage 5 -- the compendium's template, appended before the model's materials are copied from it."""
    ctx.refraction_template = None
    if sources(ctx):
        ctx.refraction_template = heart.append_material(
            ctx, routing.REFRACTION, "effect",
            "the M_Refraction_CM materials are left alone (the compendium needs %s)"
            % routing.REFRACTION)
    return ctx.refraction_template


def image_path(ctx, material_json, view, key):
    path = material_json.resolved.get(key)
    if path is None and view.textures.get(key):
        model_dir = paths.to_path(ctx.model_path).parent if ctx.model_path else None
        path = json_read.resolve_texture(view.textures[key], ctx.export_root,
                                         getattr(material_json, "model_dir", None) or model_dir)
    return path


def fill_one(ctx, name, material):
    material_json = ctx.json[name]
    where = "%s/%s" % (material.name, row_engine.GROUP)
    node = values.group_node(material, row_engine.GROUP)
    if node is None:
        ctx.report.warn("effect", "%s has no %s node" % (material.name, row_engine.GROUP))
        return
    view = effect_materials.merged(material_json)
    master = routing.effect_master(material_json)
    if row_engine.refused(ctx, node, master, where):
        return
    from .masters import base_ref
    view = base_ref.translate(ctx, view, material_json, master, where)
    row_engine.reset_inputs(node, master)                                     # the row's `reset_unset`
    from .masters import advanced_cm
    from .masters import fordragon
    # A `uvswitch_routing` row routes the switches in after_fill; ForDragon writes its four-way switches there.
    handled = set(row_engine.UV_SWITCHES.values()) if row_engine.has_rule(master, advanced_cm.RULE_UV) \
        or fordragon.handles(master) else row_engine.uv_switches(ctx, node, view, where)
    if ADDITIVE in node.inputs:
        values.set_socket(node.inputs[ADDITIVE],
                          (material_json.overrides.get("BlendMode")
                           or json_read.base_property(material_json, "BlendMode")) == BLEND_ADDITIVE)  # else the master's
        handled.add(ADDITIVE)
    handled |= set(effect_sources.renames())
    chain_wins = master is not None and master != routing.REFRACTION_MASTER
    fixed = dict(effect_sources.default_values())
    fixed.update(FIXED)
    fixed.update(MASTER_FIXED.get(master, {}))          # a master's own values win
    for socket_name, value in fixed.items():
        if chain_wins and (socket_name in view.scalars or socket_name in view.colors):
            continue            # the chain's, by name below
        if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            values.set_socket(node.inputs[socket_name], value)
            handled.add(socket_name)
    from .masters import simple_cm
    simple_cm.model_defaults(node, master, view)                              # the row's master defaults
    handled |= row_engine.alpha_test(ctx, material, node, material_json, where)
    uv_maps(ctx, material, node, where)
    for switch in SWITCHES:
        if switch in node.inputs and not node.inputs[switch].is_linked:
            values.set_socket(node.inputs[switch], row_engine.switch_value(master, view, switch))
            handled.add(switch)
    handled |= set(row_engine.forced(master, row_engine.MESH))           # written last, in after_fill
    written, missed = values.write_matches(node, view, handled, report=ctx.report, where=where)
    # A colour's RGB from the JSON, alpha 1, as the outline build does; the JSON's A is 0 on these
    # and the group reads RGB only.
    for socket_name in written:
        socket = node.inputs[socket_name]
        if socket.type == "RGBA":
            socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
    row_engine.after_fill(ctx, material, node, master, view, material_json, where, row_engine.MESH)
    real = [m for m in missed if m not in TEMPLATE_INPUTS]
    if real:
        ctx.report.warn("effect", "%s kept %d template value(s): %s"
                                  % (where, len(real), ", ".join(real)))
    if pre_depth(material_json) and material.use_transparency_overlap:
        # A pre-depth pass draws one layer per pixel: overlap off (EEVEE's only approximates it:
        # depth is written at A = 0 too). Hecate's FX2, the Lupa head copy (`M_*Effect_Depth_CM`).
        material.use_transparency_overlap = False
        ctx.report.note("effect: %s: pre-depth pass, so Transparency Overlap off" % material.name)
    images = dict(IMAGES)
    dissolve = image_node_named(material, IMAGE_DISSOLVE[0])
    if dissolve is not None and view.textures.get(IMAGE_DISSOLVE[1]):
        # The Dissolve image takes its colour space from the lookup (`T_Tile_30021` sRGB), not the template's.
        images[IMAGE_DISSOLVE[0]] = (IMAGE_DISSOLVE[1], None)
    for node_name, (key, space) in images.items():
        image_node = image_node_named(material, node_name)
        if image_node is None:
            ctx.report.warn("effect", "%s has no %s node" % (material.name, node_name))
            continue
        path = image_path(ctx, material_json, view, key)
        image = image_for(ctx, material, view.textures.get(key), path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s, so %s keeps the template's"
                                       % (material.name, key, node_name))
            continue
        if path is not None:
            textures.set_colorspace(image, space if space is not None else textures.colorspace_for(
                path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
        image_node.image = image
    advanced_cm.after_images(ctx, material, master, view, users_of(ctx, name), where)
    simple_cm.after_images(ctx, material, master, material_json, where)      # UseBase off: the white Base
    simple_cm.mask(ctx, material, master, material_json, where)              # the Mask at mip 0
    fordragon.after_images(ctx, material, master, view, material_json, where)  # the ForDragon frames (Nodes 9)


EXTRA_SECTIONS = "extra_sections"       # a map row field: its MIs on a section's extra material list are drawn
EXTRA_SUFFIX = "_Extra"
EXTRA_PROPERTY = "ww_extra_section"     # on an extra-material object: the host object's name
OUTLINE_SLOT = "OL_"


def extra_sections(ctx):
    """Stage 5, after the assignment -- an effect MI the mesh JSON hangs on a section as an extra material
    (`LODSectionExtraMaterialMap`; the snake's `Effect_1`..`4` over `MI_Snake`) has no faces of its own, so the split
    makes no object and stage 3 reads no JSON for it. When its master row sets `extra_sections`, its JSON is read, a
    `WW_ES_Master` copy made (filled in stage 6 with the others), and the host section's object copied (the same mesh
    data, Armature and parent, so it draws on the same surface) with that copy as its object-level material,
    registered as the material's part (`ctx.parts`): the Buff States and the clip keys find it like any part.
    `M_Char_Spectralrift` is drawn the same way on its own template (`shading/spectralrift.py`). Any other row's extra
    materials are left as they were. Returns the objects made."""
    from ..shading import face_shadow, heart, materials as materials_module, spectralrift
    made = []
    parts = getattr(ctx, "parts", None) or {}
    for model in face_shadow.model_paths(ctx):
        for host, extras in face_shadow.extra_slots(model).items():
            source = next((o for n, o in parts.items() if naming.same(n, host)), None)
            for slot, leaf in extras:
                if slot.startswith(OUTLINE_SLOT) or leaf in ctx.json or leaf in parts:
                    continue                    # an outline slot is the outline step's; a worn MI has its own part
                material_json = json_read.read_material(leaf, paths.to_path(model).parent, ctx.export_root, None,
                                                        getattr(ctx, "model_materials", None))
                own = material_json.raw is not None and spectralrift.wants(material_json)
                master = spectralrift.MASTER if own else (
                    routing.effect_master(material_json) if material_json.raw is not None else None)
                if master is None or not row_engine.row_of(master).get(EXTRA_SECTIONS):
                    continue
                if source is None:
                    ctx.report.warn("effect", "%s (%s): no %s object to draw it over" % (leaf, slot, host))
                    continue
                template = spectralrift.template(ctx) if own else (
                    getattr(ctx, "refraction_template", None) or heart.append_material(
                        ctx, routing.REFRACTION, "effect", "the extra section materials are not built"))
                if template is None:
                    continue
                if not own:
                    ctx.refraction_template = template
                material = template.copy()
                material.name = "WW_%s_%s" % (leaf, ctx.character)
                material[materials_module.TEMPLATE_IMAGES] = materials_module.template_images(material)
                material[values.TEMPLATE_VALUES] = values.template_values(
                    material, spectralrift.TEMPLATE if own else routing.REFRACTION)
                material[materials_module.SOURCE_PROPERTY] = leaf
                ctx.json[leaf], ctx.materials[leaf] = material_json, material
                overlay = source.copy()             # shares the mesh data: the same surface as the host
                overlay.name = "%s_%s%s" % (source.name, slot, EXTRA_SUFFIX)
                for collection in source.users_collection:
                    collection.objects.link(overlay)
                for slot_ref in overlay.material_slots:
                    slot_ref.link = "OBJECT"
                    slot_ref.material = material
                overlay[EXTRA_PROPERTY] = source.name
                ctx.parts[leaf] = overlay
                made.append(overlay)
                ctx.report.note("effect: %s (%s) drawn over %s as %s" % (leaf, slot, source.name, overlay.name))
    return made


PRE_DEPTH, MASTER_PRE_DEPTH = "bHasTranslucentPreDepth", "bHasPreDepthPass"


def pre_depth(material_json):
    """Whether the material draws a translucent pre-depth pass. The nearest MI
    that flags `bOverride_HasTranslucentPreDepth`, else the master's own `bHasPreDepthPass` (the name Kuro's master
    JSONs carry; the MIs' override struct copies it unflagged as `bHasTranslucentPreDepth`)."""
    for path in [getattr(material_json, "path", None)] + list(getattr(material_json, "parents", []) or []):
        data = json_read.load(path) if path is not None else None
        entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)), None) \
            if isinstance(data, list) else None
        if entry is None:
            continue
        properties = entry["Properties"]
        if entry.get("Type") == json_read.MATERIAL_TYPE:
            return bool(properties.get(PRE_DEPTH, properties.get(MASTER_PRE_DEPTH, False)))
        block = properties.get("BasePropertyOverrides") or {}
        if block.get("bOverride_HasTranslucentPreDepth") or block.get("bOverride_" + PRE_DEPTH):
            return bool(block.get(PRE_DEPTH, False))
    return False


def users_of(ctx, name):
    obj = mesh_split.object_for(ctx, name)
    return [obj] if obj is not None else []


def image_node_named(material, name):
    """A template image node by name, Blender's `.001` ignored (a Lupa copy has them)."""
    return next((n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"
                 and naming.strip_suffix(n.name) == name), None)


def uv_maps(ctx, material, node, where):
    """Point the UV Map nodes feeding the group's `UV0` / `UV1` at mesh `UV0` / `UV2`."""
    for socket_name, layer in UV_INPUTS.items():
        socket = node.inputs.get(socket_name)
        source = reroute.source_node(socket)
        if source is None or source.type != "UVMAP":
            ctx.report.warn("effect", "%s: %s is not fed by a UV Map node, so it reads no %s"
                                      % (where, socket_name, layer))
            continue
        source.uv_map = layer


def run(ctx):
    """Stage 6 -- the values and images of every material on `WW_ES_Master` (M_Refraction_CM and the other
    model effect masters). Returns the parts filled."""
    from .masters import fordragon
    fordragon.register_shells(ctx)                  # the `_Outline` shells outlines.prepare made
    done = []
    for name in sources(ctx):
        material = ctx.materials.get(name)
        if material is not None:
            fill_one(ctx, name, material)
            done.append(routing.part_of(name) or name)
    if done:
        ctx.report.note("effect: WW_ES_Master masters (M_Refraction_CM and the model effect masters) on %s, from %s"
                        % (", ".join(done), routing.REFRACTION))
    from .masters import pbr_effect
    for name in [n for n in ctx.json if pbr_effect.replaces(ctx.json[n])]:
        # A controller's state material on a master with its own template (`M_PBR_AdvancedEffect_CM`).
        material = ctx.materials.get(name)
        if material is not None:
            pbr_effect.fill_model(ctx, name, material)
            done.append(routing.part_of(name) or name)
    return done


def strip_modifiers(ctx):
    """Stage 7 -- an effect mesh loses its geometry-node modifiers and keeps the Armature; a ForDragon part keeps the
    outline shell its `_Outline` OL MI draws and gets `GN_ES_AdvScreenPivot` last (`fordragon.apply_object`)."""
    from ..shading import outlines
    from .masters import fordragon
    for name in sources(ctx):
        obj = mesh_split.object_for(ctx, name)
        if obj is None:
            continue
        shell = (getattr(ctx, "outlines", None) or {}).get(name)
        keep = shell is not None and bool(shell.get(fordragon.SHELL))
        for modifier in [m for m in obj.modifiers if m.type == "NODES"]:
            if keep and modifier in outlines.outline_modifiers(obj):
                continue
            modifiers.remove(obj, modifier)
        master = routing.effect_master(ctx.json[name])
        if fordragon.apply_object(ctx, obj, ctx.materials.get(name), master, ctx.json[name],
                                  "%s/%s" % (obj.name, name)):
            ctx.report.note("effect: %s: %s last (UseAdvancedScreenPosition)" % (obj.name, fordragon.PIVOT))
