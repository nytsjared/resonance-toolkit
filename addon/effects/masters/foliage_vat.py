"""`M_SpecularFoliageEffect_GrowingVAT_MP` (Lili's growing grass and flowers): lit, masked foliage on Niagara mesh
particles, with a wind stage and a vertex-animation (VAT) growth.

The material is the row's ordinary fill of a `WW_SpecularFoliageEffect_GrowingVAT_MP` copy (group
`NG_SpecularFoliageEffect`, node `Foliage`), then:

* `UseTwoSidedFoliage` on when the chain's ShadingModel is `MSM_TwoSidedFoliage` (the flower leaves override the
  master's `MSM_SpecularFoliage`); `Normal TwoSidedSign` is a static of the chain, filled by name.
* Masked: Dithered, backface culling off for a TwoSided chain (colour and shadow), transparent shadow on; the clip
  value from the chain (the group clips by itself).
* The particle colour reaches the group through the template's own `Particle Inputs` link.

Per placed object (after its materials and its curve table), the stack, in this order:

1. `LightVectors` (`GN_LightVectors`) first: the light direction the flower's back-light reads.
2. `GN_NiagaraTable` (the renderer's curve table, else one with no table): `Write Particle Color` on, `Write DP2` on
   with DP2.x the VAT phase, `Write DP3` off, `Write Position` off without a table; `Scale Mode` `Attribute` (the
   table step, since a VAT stage follows).
3. `GN_FoliageWind`: `Foliage Scene` = the scene's `WW_FoliageScene` (`foliage_scene`), `UsePPWS` / `GPUInteraction`
   from the chain's statics, the wind and push values by their JSON names over the master's defaults (a name neither
   sets keeps the group's default, reported), `Wind Field Tex` the chain's texture (Non-Color).
4. `GN_ES_VAT`: the chain's `MorphTexture` as a float `.exr` (Non-Color), `VertexAnim_Frame` / `_TimeDebug` /
   `_Strength` from the chain, `UseMorphTargetRows` on, `Unit Scale` 0.01, `UV1`.
5. `GN_ES_ParticleScale` last.

`COL0` becomes exact FLOAT_COLOR POINT from the `.uemodel` (the flower's bend weight), UV0-UV3 are kept, and the
object casts shadows.

DP2.x, the growth phase, in this order: the table's own channel; else the renderer's DynamicMaterialParameter2 when it
is a constant of the transforms file: a DataAsset parameter (`User.*`) that the DataAsset drives with a curve is read
over the DataAsset's lifetime clock (`effect_light.pass_time`) and keyed on the table modifier for a notify, held at
its loop for a gameplay cue (no timeline); a plain constant as it is. Anything else (a per-particle curve the table
does not carry) draws full grown, DP2 = (1, 0, 0, 0), reported.
"""

from ...core import json_read, modifiers, naming
from .. import row_engine
from ...core import reroute

MASTER = "M_SpecularFoliageEffect_GrowingVAT_MP"
RULE = "foliage_growing_vat"
GROUP_NODE = "Foliage"
PARTICLE_NODE = "Particle Inputs"
TWO_SIDED_FOLIAGE, SHADING_MODEL, TWO_SIDED_MODEL = "UseTwoSidedFoliage", "ShadingModel", "MSM_TwoSidedFoliage"
CLIP = "OpacityMaskClipValue"
WIND_GROUP, VAT_GROUP, SCALE_GROUP, TABLE_GROUP = "GN_FoliageWind", "GN_ES_VAT", "GN_ES_ParticleScale", \
    "GN_NiagaraTable"
SCENE_INPUT = "Foliage Scene"
WIND_SWITCHES = ("UsePPWS", "GPUInteraction")
WIND_FLOATS = ("WindStrength", "WindTimeBias", "Phase Difference", "WindForceTexUVScale", "GrassToughness",
               "GrassInteractionLowest", "GrassInteractionHighest", "GrassInteractionSmooth",
               "GrassInteractionRTIntensity", "WindFieldPeriod", "WindFieldIntensity", "WindFieldWeight")
WIND_TEXTURE = "Wind Field Tex"
VAT_KEY = "MorphTexture"
VAT_FLOATS = ("VertexAnim_Frame", "VertexAnim_TimeDebug", "VertexAnim_Strength")
VAT_SETTINGS = {"UseMorphTargetRows": True, "Unit Scale": 0.01, "UV1 Attr": "UV1"}
UV_LAYERS = ("UV0", "UV1", "UV2", "UV3")
FULL_GROWN = (1.0, 0.0, 0.0, 0.0)
DP2_INPUT, DP2_WRITE = "DP2", "Write DP2"
DP2_KEY = "dynamic2"
DP2_ATTRIBUTE = "ww_lut_dyn2"
DP2_SOURCE = "ww_dp2_source"             # on the placed object: how DP2.x was set
USER = "User."


def handles(master):
    return master == MASTER


def honoured(master):
    """The statics the wind stage answers for (not `switches_not_in_group`)."""
    return WIND_SWITCHES if handles(master) else ()


def particle_values(info, particle, curves):
    """With a curve table the colour reaches the copy as the table's attribute (the template's link): no particle
    values on the copy, so one copy serves every renderer of the leaf."""
    return {} if handles(info.master) and curves else particle


def info_of(ctx, mesh):
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    return next((i for i in ctx.placer.materials.values() if i is not None and i.name in names and handles(i.master)),
                None)


# ---------------------------------------------------------------------- the material

def after_fill(ctx, material, node, master, view, material_json, where):
    """The shading model's switch and the masked material settings."""
    if not handles(master):
        return
    model = json_read.base_property(material_json, SHADING_MODEL)
    if TWO_SIDED_FOLIAGE in node.inputs:
        node.inputs[TWO_SIDED_FOLIAGE].default_value = model == TWO_SIDED_MODEL
    two_sided = bool(json_read.base_property(material_json, "TwoSided"))
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = not two_sided
    if hasattr(material, "use_backface_culling_shadow"):
        material.use_backface_culling_shadow = not two_sided
    material.use_transparent_shadow = True
    row_engine.code(ctx, "note", RULE, "%s: %s %s (ShadingModel %s), Normal TwoSidedSign %s, TwoSided %s, clip %s"
                    % (where, TWO_SIDED_FOLIAGE, model == TWO_SIDED_MODEL, model,
                       bool(node.inputs["Normal TwoSidedSign"].default_value)
                       if "Normal TwoSidedSign" in node.inputs else "?", two_sided,
                       round(float(node.inputs[CLIP].default_value), 4) if CLIP in node.inputs else "?"))


def engine_texture(ctx, written):
    """The export's file for a texture as written, engine defaults (`Render/Common`, from the export's shader assets)
    included; None when there is none."""
    from .. import effect_sources
    return json_read.resolve_texture(written, effect_sources.root_of(ctx)) if written else None


def after_images(ctx, material, info, view, where):
    """A row image node the chain leaves to an engine default (the master's `T_DefaultMaskWhite_M`,
    `T_DefaultNormal_N`): that texture from the export, as the game reads it; reported when the export lacks it."""
    if not handles(info.master):
        return
    from .. import effect_sources, model_effects
    from ...shading import textures
    for node_name, key in (row_engine.row_of(info.master).get("images") or {}).items():
        node = model_effects.image_node_named(material, node_name)
        written = view.textures.get(key)
        if node is None or node.image is not None or not written or not json_read.is_ignored(written):
            continue
        path = engine_texture(ctx, written)
        image = textures.load_image(path, ctx.report) if path is not None else None
        if image is None:
            row_engine.code(ctx, "warn", "foliage_engine_texture", "%s: %s (%s) is not in the export (Essentials > "
                            "Shader assets); %s stays empty" % (where, key, effect_sources.leaf(effect_sources.norm(written)),
                                                        node_name))
            continue
        textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
        node.image = image


def link_particles(ctx, material, where):
    """The template links the particle colour itself: checked, nothing added. Returns the links found."""
    tree = material.node_tree
    found = [link for link in reroute.links(tree) if link.from_node.name == PARTICLE_NODE and link.to_node.name == GROUP_NODE
             and link.to_socket.name == "ParticleColor"]
    if not found:
        row_engine.code(ctx, "warn", "particle_links", "%s: the template's %s -> %s.ParticleColor link is missing"
                        % (where, PARTICLE_NODE, GROUP_NODE))
    return len(found)


# ---------------------------------------------------------------------- the stack

def _add(ctx, mesh, group_name, where):
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (group_name,)).get(group_name)
    if group is None:
        row_engine.code(ctx, "warn", "foliage_group_missing", "%s: %s is not in the compendium" % (where, group_name))
        return None
    modifier = mesh.modifiers.new(group_name, "NODES")
    modifier.node_group = group
    return modifier


def _set(ctx, modifier, settings, where):
    ids = modifiers.input_identifiers(modifier.node_group)
    lost = [k for k, v in settings.items() if k not in ids or not modifiers.set_input(modifier, ids[k], v)]
    if lost:
        row_engine.code(ctx, "warn", "foliage_input_missing", "%s: %s has no %s" % (
            where, modifier.node_group.name, ", ".join(lost)))
    return lost


def _image(path, colour_space="Non-Color", report=None):
    from ...shading import textures
    image = textures.load_image(path, report)
    if image is not None:
        textures.set_colorspace(image, colour_space)
    return image


def wind_settings(ctx, info, view, where):
    """{input: value} for `GN_FoliageWind` from the chain over the master's defaults, and the names left at the
    group's default."""
    from .. import effect_sources
    settings, unset = {}, []
    for name in WIND_SWITCHES:
        settings[name] = bool(view.switches.get(name, False))
    for name in WIND_FLOATS:
        if name in view.scalars:
            settings[name] = float(view.scalars[name])
        else:
            unset.append(name)
    written = view.textures.get(WIND_TEXTURE)
    if written:
        path = info.json.resolved.get(WIND_TEXTURE) or engine_texture(ctx, written)
        image = _image(path, report=ctx.report) if path is not None else None
        if image is None:
            row_engine.code(ctx, "warn", "foliage_wind_texture", "%s: no file for %s (%s); the wind reads no texture"
                            % (where, WIND_TEXTURE, effect_sources.leaf(effect_sources.norm(written))))
        else:
            settings[WIND_TEXTURE] = image
    else:
        unset.append(WIND_TEXTURE)
    return settings, unset


def vat_settings(ctx, info, view, where):
    from . import flash_diamond
    exr, name = flash_diamond.vat_texture(ctx, info, VAT_KEY)
    if exr is None:
        row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s.exr is missing (the VAT is signed); no "
                        "VAT stage, the mesh at rest" % (where, name))
        return None
    from ...shading import textures
    image = _image(exr, report=ctx.report)
    if image is None:
        return None
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    image.use_half_precision = False
    settings = dict(VAT_SETTINGS, MorphTexture=image)
    for key in VAT_FLOATS:
        if key in view.scalars:
            settings[key] = float(view.scalars[key])
    return settings


def no_table(ctx, mesh, where):
    """`GN_NiagaraTable` with no table (the renderer has none): the constants only, the object keeps its scale."""
    modifier = _add(ctx, mesh, TABLE_GROUP, where)
    if modifier is None:
        return None
    _set(ctx, modifier, {"Table": None, "Life Gate": False, "Write Particle Color": True, "Write Position": False,
                         "Scale": (1.0, 1.0, 1.0)}, where)
    row_engine.code(ctx, "note", "foliage_no_table", "%s: no curve table for this renderer: %s with constants only"
                    % (where, TABLE_GROUP))
    return modifier


def dp2_record(step):
    record = ((step.get("particle") or {}).get("record") or {})
    inputs = record.get("materialInputs") if isinstance(record.get("materialInputs"), dict) else {}
    found = inputs.get(DP2_KEY)
    return found if isinstance(found, dict) else None


def user_curve(ctx, step, names):
    """(keys, lifetime) of the DataAsset's curve for the one `User.*` parameter in `names`, else (None, None)."""
    from .. import effect_light, effect_sources, niagara_values
    users = [n for n in names or () if str(n).startswith(USER)]
    if len(users) != 1 or not step.get("system"):
        return None, None
    data, _note = niagara_values.load_transforms(effect_sources.root_of(ctx), step["system"], step.get("user_asset"))
    block = (data or {}).get("userParameters") or {}
    entry = next((p for p in block.get("parameters") or [] if p.get("name") == users[0]
                  and p.get("source") == "curve" and isinstance(p.get("curve"), list)), None)
    life = block.get("lifeTime") or {}
    if entry is None or not isinstance(life.get("StartTime"), (int, float)):
        return None, None
    keys = effect_light.user_keys(entry["curve"])
    return (keys or None), effect_light.lifetime_of(life)


def table_attributes(modifier):
    """The attributes of the table object a `GN_NiagaraTable` modifier reads (empty without one)."""
    import json
    from .. import curve_tables
    if modifier is None:
        return []
    ids = modifiers.input_identifiers(modifier.node_group)
    obj = modifiers.get_input(modifier, ids["Table"]) if "Table" in ids else None
    try:
        return json.loads(obj.get(curve_tables.ATTRIBUTES_PROPERTY) or "[]") if obj is not None else []
    except ValueError:
        return []


def dp2_plan(ctx, step, attributes, where):
    """How DP2 is set: ("table" | "keyed" | "held" | "constant" | "full", value, keys, lifetime, note)."""
    if DP2_ATTRIBUTE in attributes:
        return "table", None, None, None, "from the curve table"
    record = dp2_record(step)
    value = record.get("value") if record else None
    if isinstance(value, list) and value and None not in value:
        constant = tuple((list(map(float, value)) + [0.0] * 4)[:4])
        keys, life = user_curve(ctx, step, record.get("userDefaults"))
        if keys is not None:
            from .. import effect_light
            timing = step.get("notify_frames")
            if timing is not None:
                return "keyed", constant, keys, life, "%s over the DataAsset's clock (%s)" % (
                    record["userDefaults"][0], "StartTime %g, LoopTime %g, EndTime %g" % life)
            start, loop, end = life
            held = effect_light.evaluate(keys, max(start, 0.0) if effect_light.loops(start, loop) else start + loop
                                         + end)
            return "held", (held,) + constant[1:], keys, life, "%s held at its loop (PassTime %g)" % (
                record["userDefaults"][0], max(start, 0.0))
        return "constant", constant, None, None, "the transforms file's constant %s" % (constant,)
    row_engine.code(ctx, "warn", "foliage_dp2_full_grown", "%s: DynamicMaterialParameter2 is not a constant of the "
                    "transforms file and the table has no %s; DP2 = %s, the VAT drawn full grown" % (
                        where, DP2_ATTRIBUTE, FULL_GROWN))
    return "full", FULL_GROWN, None, None, "full grown (no value in the export)"


def key_dp2(ctx, mesh, modifier, keys, life, constant, step):
    """DP2.x keyed on the table modifier over the DataAsset's clock, from its start on the clip. Returns the keys."""
    from .. import effect_light
    timing = step["notify_frames"]
    rate = timing["rate"]
    started = timing["on"] - float(step.get("particle_spawn") or 0.0) * rate
    stop = (timing["stop"] - started) / rate if timing.get("stop") is not None else None
    last = (timing["last"] - started) / rate if timing.get("last") is not None else None
    ids = modifiers.input_identifiers(modifier.node_group)
    identifier = ids[DP2_INPUT]
    path = modifiers.input_path(modifier, identifier)
    made = 0
    for tau, value in effect_light.timeline(life, stop, rate, lambda p: effect_light.evaluate(keys, p), last):
        modifiers.set_input(modifier, identifier, (value,) + tuple(constant[1:]))
        mesh.keyframe_insert(path, index=0, frame=started + tau * rate)
        made += 1
    effect_light.linear(mesh)
    return made


def apply(ctx, mesh, step, where):
    """The foliage stack on a placed object, after its materials and curve table. Returns the modifiers added."""
    from . import batch_mp
    from .. import curve_tables, effect_sources, foliage_scene
    info = info_of(ctx, mesh)
    if info is None:
        return []
    mesh.visible_shadow = True
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".uemodel")
    exact = batch_mp.col0_exact(ctx, mesh, path, where) if path is not None else False
    missing = [n for n in UV_LAYERS if n not in mesh.data.uv_layers]
    if missing:
        row_engine.code(ctx, "warn", "uv_layer_missing", "%s: no %s (the wind reads UV2 / UV3, the VAT UV1)"
                        % (where, ", ".join(missing)))
    view = json_read.with_master_defaults(info.json)
    made = []
    light = modifiers.add_modifier(ctx, mesh, "LightVectors", modifiers.LIGHT_VECTORS)
    if light is not None:
        modifiers.fill_light_vectors(ctx, light)
        mesh.modifiers.move(len(mesh.modifiers) - 1, 0)
        made.append(light)
    table = curve_tables.table_modifier(mesh)
    if table is None:
        table = no_table(ctx, mesh, where)
        if table is not None:
            made.append(table)
    kind, value, keys, life, how = dp2_plan(ctx, step, table_attributes(table), where)
    if table is not None:
        settings = {DP2_WRITE: True, "Write DP3": False, "Write Particle Color": True}
        if kind != "table":
            settings[DP2_INPUT] = value
        _set(ctx, table, settings, where)
        if kind == "keyed":
            how += ", %d keys" % key_dp2(ctx, mesh, table, keys, life, value, step)
    mesh[DP2_SOURCE] = kind
    scene_object = foliage_scene.scene_object(ctx)
    wind = _add(ctx, mesh, WIND_GROUP, where)
    unset = []
    if wind is not None:
        settings, unset = wind_settings(ctx, info, view, where)
        settings[SCENE_INPUT] = scene_object
        _set(ctx, wind, settings, where)
        made.append(wind)
    vat = vat_settings(ctx, info, view, where)
    if vat is not None:
        modifier = _add(ctx, mesh, VAT_GROUP, where)
        if modifier is not None:
            _set(ctx, modifier, vat, where)
            made.append(modifier)
        scale = _add(ctx, mesh, SCALE_GROUP, where)
        if scale is not None:
            made.append(scale)
    if unset:
        row_engine.code(ctx, "note", "foliage_group_default", "%s: %s not in the chain or the master's defaults; "
                        "%s keeps its own default" % (where, ", ".join(unset), WIND_GROUP))
    row_engine.code(ctx, "note", RULE, "%s: %s; COL0 %s; DP2 %s; %s %s, UsePPWS %s, GPUInteraction %s; %s frame %s" % (
        where, " -> ".join(naming.strip_suffix(m.node_group.name) for m in mesh.modifiers
                           if m.type == "NODES" and m.node_group is not None),
        "exact" if exact else "as imported", how, SCENE_INPUT,
        scene_object.name if scene_object is not None else "none",
        view.switches.get("UsePPWS", False), view.switches.get("GPUInteraction", False), VAT_GROUP,
        vat.get("VertexAnim_Frame") if vat else None))
    return made


def merge_blockers(mesh):
    """The modifiers of this stack that read the object's own frame without the merge's patch (for a report)."""
    from .. import particle_merge
    found = []
    for modifier in mesh.modifiers:
        group = getattr(modifier, "node_group", None)
        for tree, what in particle_merge.group_reads(group) if group is not None else ():
            if not tree.get(particle_merge.MARK):
                found.append("%s (%s in %s)" % (group.name, what, tree.name))
    return found

