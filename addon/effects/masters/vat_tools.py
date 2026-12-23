"""`M_VertexAnimationTools_001`: family B, the true VAT (Buling's `Attack03` streak, `MI_Trans_Vertex_002`), and
family A, the lightning WPO (Aogusita's bolts, `MI_Trans_Ligjtning_12001`).

The families are told apart by the MI: family B carries a real vertex-animation texture in `Vertex`; family A leaves
it at `T_DefaultColorWhite_Linear_D` and turns `Use WPO` on. Anything else is not supported: drawn with the placeholder
(`permutation_not_decoded`).

Family B, per placed renderer:

* Geometry -- `ww_TangentZ` / `ww_TangentX` from the `.uemodel` (the distortion normal reads `ww_TangentZ` turned by
  the object: the stored triangle order is the opposite of it on every face, so the face side cannot be used), shadow
  off. The stack ends `GN_Niagara` (the emitter's Curve Set, from the curve-group table) -> `GN_ES_VAT` ->
  `GN_ES_ParticleScale`: the game scales the VAT offset by the particle scale, so the scale comes after the VAT and
  stays out of the object matrix. `GN_ES_VAT` takes the MI's `Vertex` as a signed float `.exr` (Non-Color, Channel
  Packed), the MI's own frame count (never the texture's height, which holds more rows than frames), `TimeDebug` 1,
  `Strength` 1, `Unit Scale` 0.01, `UV1` and `UseMorphTargetRows` on (off, V would come from UV1.y).
* An emitter with no curve set (every user of the MI but the one checked) keeps no `GN_Niagara`: white
  `ww_ParticleColor`, the VAT at its end pose; the curve-group lookup reports `curve_group_missing`.
* The colour copy links only the particle colour and alpha; the dynamic parameters stay unbound.
* The distortion twin (the row's `distortion_copy`; the colour copy's `Refraction` is 0, so every family B copy
  gets one) takes the master's `Ref` as `Refraction`, and two changes: its normal from `NG_FD_TangentFrame` (no
  Geometry normal, no facing sign), and `Alpha Fold`, the particle alpha times `Base_Alpha_Multiply` into
  `Base_Alpha_Multiply`, with `ParticleColor A` at 1 (linked into `ParticleColor A` the distortion is up to four
  times too strong). UV1 is linked into the group as in the colour path's build.

Family A, one object per particle of the emitter's list:

* The curve group (`GN_Niagara`, the emitter's Curve Set) applies the uniform curve scale times `Particle Scale Base`;
  the particle's own initial scale (three random axes) and its orientation stay in the object matrix, because the
  curve group's transform does not turn `ww_TangentZ` and `GN_ES_MeshWPO` divides its offset by the object scale. The
  list stores results, not the draws, so the per-particle inputs are read back from the particle's values at age 0
  with the curve values the table entry gives: `Color Random Scale` = its red / the curve's red at age 0 (rounded to
  the law's steps), `DynParam1 Z` = its DP1.z, the initial scale = its scale / the curve's scale at age 0.
* `GN_ES_MeshWPO` comes last (the mesh WPO stage), with its `System Age` minus the system start.
* The colour copy links the particle colour and alpha and DP1.x / y / z (dissolve amount, edge, offset). No twin: the
  MI's `Ref` is 0, so it draws no distortion.

`System Age` on the copies is minus the system start: the spawn frame less the particle's own spawn delay (a rate
particle spawns after the system). The Base pan and the dissolve run on the system age, not on Scene Time.
"""

from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from ...core import modifiers, naming
from .. import row_engine
from ...shading import textures
from ...core import reroute

MASTER = "M_VertexAnimationTools_001"
VAT_KEY, WPO_SWITCH = "Vertex", "Use WPO"
FAMILY_A_TEXTURE = "T_DefaultColorWhite_Linear_D"
FRAMES_KEY = "变形帧数"          # the MI's frame-count scalar, as the game names it
NIAGARA_GROUP, VAT_GROUP, SCALE_GROUP = "GN_Niagara", "GN_ES_VAT", "GN_ES_ParticleScale"
TANGENT_GROUP = "NG_FD_TangentFrame"
VAT_SETTINGS = {"VertexAnim_TimeDebug": 1.0, "VertexAnim_Strength": 1.0, "Unit Scale": 0.01, "UV1 Attr": "UV1",
                "UseMorphTargetRows": True}
AGE = "System Age"
COLOUR_INPUTS = ("ParticleColor", "ParticleColor A")
FAMILY_PROPERTY = "ww_vat_family"
# Family A's dynamic-parameter links: NG_ES_ParticleInputs output -> group input.
DISSOLVE_LINKS = (("DP1.x", "Dyn Dissolve Amount"), ("DP1.y", "Dyn Edge"), ("DP1.z", "Dyn Dissolve Offset"))
# The twin's nodes, named as the distortion copy names them.
GEOMETRY, FACING, OFFSET = "Geometry", "Facing Sign", "Distortion Offset"
TANGENT_NODE, FOLD_NODE, UV1_NODE = "Tangent Frame", "Alpha Fold", "UV Map UV1"
ALPHA, ALPHA_MULTIPLY = "ParticleColor A", "Base_Alpha_Multiply"
REF, REFRACTION = "Ref", "Refraction"            # the master's distortion strength, on the twin only
PARTICLE_GROUP = "NG_ES_ParticleInputs"


def handles(master):
    return master == MASTER


def family(info):
    """'B' when the MI's `Vertex` is a real VAT texture, 'A' when it is the default and `Use WPO` is on, else None."""
    from .. import effect_materials, effect_sources
    view = effect_materials.merged(info.json)
    written = view.textures.get(VAT_KEY)
    leaf = effect_sources.leaf(effect_sources.norm(written) or "").split(".")[0] if written else ""
    if leaf and leaf != FAMILY_A_TEXTURE:
        return "B"
    return "A" if info.json.switches.get(WPO_SWITCH) else None


def info_named(ctx, mi):
    return next((i for i in ctx.placer.materials.values() if i is not None and i.name == mi), None)


def refuse(ctx, plan, mis):
    """A renderer of this master in neither family: drawn with the placeholder, reported. Returns True when refused."""
    for mi in mis:
        info = ctx.placer.materials.get(mi) if mi else None
        if info is None or not handles(info.master) or family(info) is not None:
            continue
        from .. import placeholder
        why = "%s is a permutation of %s that is not supported (no VAT texture and %s off)" % (info.name, info.master,
                                                                                            WPO_SWITCH)
        placeholder.mark(plan, why)
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s; drawn with the placeholder" % why)
        return True
    return False


def system_start(ctx, keyed, spawn_delay=0.0):
    """The system's start in the scene (s): the particle's spawn frame less its own spawn delay; None without one."""
    if keyed is None or ctx.scene is None:
        return None
    fps = ctx.scene.render.fps / (ctx.scene.render.fps_base or 1.0)
    return float(keyed(0.0)) / fps - float(spawn_delay or 0.0)


def particle_values(ctx, info, particle, keyed, curves=None, spawn_delay=0.0):
    """The renderer's particle values plus `System Age` for a placement with a timeline (it sets the copy apart). With
    a curve group the particle values reach the copy as the group's attributes (colour, DP1) or are unbound, so the
    transforms file's are left out: one copy serves every particle of a placement."""
    if not handles(info.master):
        return particle
    particle = {} if curves else dict(particle or {})
    start = system_start(ctx, keyed, spawn_delay)
    if start is not None:
        particle[AGE] = -start
    return particle


def wpo_system_age(ctx, info, keyed, spawn_delay=0.0):
    """`GN_ES_MeshWPO`'s `System Age` for a family A placement (minus the system start), else None."""
    if info is None or not handles(info.master) or family(info) != "A":
        return None
    start = system_start(ctx, keyed, spawn_delay)
    return None if start is None else -start


def after_copy(ctx, material, info, where):
    """The copy remembers its family (the twin and the links ask)."""
    if handles(info.master):
        material[FAMILY_PROPERTY] = family(info) or ""


def wants_twin(material):
    """Family B copies only: family A's `Ref` is 0."""
    return material.get(FAMILY_PROPERTY) == "B"


def link_particles(ctx, material, where):
    """The colour links; family A also DP1.x / y / z into the dissolve inputs. Returns the links made."""
    from . import m_effect
    from .. import effect_materials
    made = m_effect.link_colour(ctx, material, where)
    info = info_named(ctx, material.get(effect_materials.MI_PROPERTY))
    if info is None or family(info) != "A":
        return made
    from ...shading import values
    group, source = effect_materials.group_node(material), values.group_node(material, PARTICLE_GROUP)
    for output, socket_name in DISSOLVE_LINKS:
        out = source.outputs.get(output) if source is not None else None
        into = group.inputs.get(socket_name) if group is not None else None
        if out is None or into is None:
            row_engine.code(ctx, "warn", "particle_links", "%s: %s.%s -> %s is missing" % (where, PARTICLE_GROUP, output,
                                                                                         socket_name))
            continue
        material.node_tree.links.new(out, into)
        made += 1
    return made


def info_of(ctx, mesh):
    from .. import effect_materials
    names = {s.material.get(effect_materials.MI_PROPERTY) for s in mesh.material_slots if s.material}
    return next((i for i in ctx.placer.materials.values() if i is not None and i.name in names and handles(i.master)),
                None)


def _image(exr):
    image = next((i for i in bpy.data.images if i.filepath and Path(bpy.path.abspath(i.filepath)) == exr), None) \
        or bpy.data.images.load(str(exr), check_existing=True)
    textures.set_colorspace(image, "Non-Color")
    textures.set_alpha_mode(image, "CHANNEL_PACKED")
    image.use_half_precision = False
    return image


def _add(ctx, mesh, group_name, settings, where):
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (group_name,)).get(group_name)
    if group is None:
        row_engine.code(ctx, "warn", "vat_group_missing", "%s: %s is not in the compendium" % (where, group_name))
        return None
    modifier = mesh.modifiers.new(group_name, "NODES")
    modifier.node_group = group
    ids = modifiers.input_identifiers(group)
    for key, value in settings.items():
        if key not in ids or not modifiers.set_input(modifier, ids[key], value):
            row_engine.code(ctx, "warn", "vat_input_missing", "%s: %s has no input %s" % (where, group_name, key))
    return modifier


# ---------------------------------------------------------------------- per particle (family A)

def age0(record, key):
    """A record's value at age 0 for one attribute (the particle's), from its values over age, else its spawn value."""
    from .. import niagara_values
    holder = record.get(key) if isinstance(record.get(key), dict) else \
        (record.get("materialInputs") or {}).get(key) if isinstance(record.get("materialInputs"), dict) else None
    if not isinstance(holder, dict):
        return None
    at = holder.get("atAge") or {}
    values = at.get("values") or []
    first = values[0] if values else at.get("spawn")
    if first is None or None in first:
        first = niagara_values.constant(holder)
    return [float(v) for v in first] if first is not None and None not in first else None


def object_scale(step, curves):
    """Family A: the particle's initial scale, kept in the object matrix (its age-0 scale over the entry's
    `object_scale.divide`, the curve scale at age 0 times `Particle Scale Base`); None for every other renderer."""
    rule = (curves or {}).get("object_scale")
    record = (step.get("particle") or {}).get("record") or {}
    if not rule or not record:
        return None
    scale = age0(record, "scale")
    if scale is None:
        return None
    return Matrix.Diagonal(Vector(scale) / float(rule["divide"])).to_4x4()


def particle_inputs(ctx, mesh, step, curves, where):
    """The curve group's per-particle inputs from the entry's `per_particle` (values read back from the particle's age 0)."""
    rules = (curves or {}).get("per_particle") or {}
    record = (step.get("particle") or {}).get("record") or {}
    modifier = next((m for m in mesh.modifiers if m.type == "NODES" and m.node_group
                     and naming.strip_suffix(m.node_group.name) == NIAGARA_GROUP), None)
    if not rules or not record or modifier is None:
        return {}
    ids = modifiers.input_identifiers(modifier.node_group)
    written = {}
    for name, rule in rules.items():
        values = age0(record, rule["from"])
        if values is None or name not in ids:
            row_engine.code(ctx, "warn", "particle_input_missing", "%s: %s is not written (%s)" % (
                where, name, "no %s at age 0" % rule["from"] if values is None else "%s has no such input" % NIAGARA_GROUP))
            continue
        value = values[rule.get("channel", 0)] / float(rule.get("divide", 1.0))
        if rule.get("round"):
            value = round(value / float(rule["round"])) * float(rule["round"])
        modifiers.set_input(modifier, ids[name], value)
        written[name] = value
    return written


def apply(ctx, mesh, step, where):
    """After the materials and the curve group: family B's VAT stack, family A's per-particle inputs. Returns the
    modifiers added."""
    from . import flash_diamond, mesh_wpo, pbr_effect
    from .. import effect_materials, effect_sources
    info = info_of(ctx, mesh)
    found = family(info) if info is not None else None
    if found is None:
        return []
    mesh.visible_shadow = False
    if found == "A":
        flash_diamond.pad_uvs(ctx, mesh, where)                     # UV1 = UV0 on a one-set mesh
        from . import base_ref
        entry, _emitter = base_ref.lookup(ctx, step)
        written = particle_inputs(ctx, mesh, step, entry, where)
        if written:
            row_engine.code(ctx, "note", "particle_inputs", "%s: %s from the particle's age 0" % (
                where, ", ".join("%s %s" % (k, round(v, 4)) for k, v in written.items())))
        return []
    path = effect_sources.package_file(effect_sources.root_of(ctx), step["item"]["mesh"], ".uemodel")
    if path is not None:
        mesh_wpo.write_tangents(ctx, mesh, path)
    from .. import curve_tables
    if not curve_tables.has_curve_group(mesh):           # GN_Niagara or GN_NiagaraTable
        pbr_effect.particle_color(mesh)                 # white; the VAT stays at its end pose
    exr, name = flash_diamond.vat_texture(ctx, info, VAT_KEY)
    if exr is None:
        row_engine.code(ctx, "warn", "vat_texture_float_required", "%s: %s.exr is missing (the VAT is signed); no "
                        "VAT or particle scale stage, the mesh at rest" % (where, name))
        return []
    view = effect_materials.merged(info.json)
    settings = dict(VAT_SETTINGS, MorphTexture=_image(exr))
    if FRAMES_KEY in view.scalars:
        settings["VertexAnim_Frame"] = float(view.scalars[FRAMES_KEY])
    else:
        row_engine.code(ctx, "warn", "vat_frame_missing", "%s: %s sets no frame count, so %s's default stands (the "
                        "texture's height holds more rows than frames)" % (where, info.name, VAT_GROUP))
    made = [m for m in (_add(ctx, mesh, VAT_GROUP, settings, where), _add(ctx, mesh, SCALE_GROUP, {}, where))
            if m is not None]
    row_engine.code(ctx, "note", "vat_frame_from_mi", "%s: %s on %s, VertexAnim_Frame %s (the MI's), "
                    "UseMorphTargetRows on" % (where, VAT_GROUP, exr.name, settings.get("VertexAnim_Frame")))
    return made


# ---------------------------------------------------------------------- the distortion twin (family B)

def after_twin(ctx, material, where):
    """The twin's normal from the tangent frame, `Alpha Fold`, and UV1 into the group."""
    if not handles(material.get("ww_master")):
        return
    from . import refraction_mp
    from .. import effect_materials
    tree = material.node_tree
    nodes = tree.nodes
    group = effect_materials.group_node(material)
    offset = nodes.get(OFFSET)
    tangent_group = refraction_mp.groups_named(ctx, (TANGENT_GROUP,)).get(TANGENT_GROUP)
    if group is None or offset is None or tangent_group is None:
        row_engine.code(ctx, "warn", "vat_twin_incomplete", "%s: no %s" % (where, "group node" if group is None else
                                                                           OFFSET if offset is None else TANGENT_GROUP))
        return
    frame = offset.parent
    info = info_named(ctx, material.get(effect_materials.MI_PROPERTY))
    ref = effect_materials.merged(info.json).scalars.get(REF) if info is not None else None
    if REFRACTION in group.inputs:
        if ref is None:
            row_engine.code(ctx, "warn", "vat_twin_incomplete", "%s: no %s in the chain, so %s keeps %s"
                            % (where, REF, REFRACTION, group.inputs[REFRACTION].default_value))
        else:
            group.inputs[REFRACTION].default_value = float(ref)
    for name in (GEOMETRY, FACING):
        if nodes.get(name) is not None:
            nodes.remove(nodes[name])
    tangent = nodes.new("ShaderNodeGroup")
    tangent.node_tree = tangent_group
    tangent.name = tangent.label = TANGENT_NODE
    tangent.parent, tangent.location = frame, (offset.location.x - 250, offset.location.y)
    tree.links.new(tangent.outputs["Normal"], offset.inputs["Normal"])
    particles = next((n for n in nodes if n.type == "GROUP" and n.node_tree is not None
                      and naming.strip_suffix(n.node_tree.name) == PARTICLE_GROUP), None)
    target = group.inputs.get(ALPHA_MULTIPLY)
    if particles is None or target is None or ALPHA not in particles.outputs:
        row_engine.code(ctx, "warn", "vat_twin_incomplete", "%s: no %s or %s, so no %s" % (where, PARTICLE_GROUP,
                                                                                         ALPHA_MULTIPLY, FOLD_NODE))
    else:
        fold = nodes.new("ShaderNodeMath")
        fold.operation = "MULTIPLY"
        fold.name = fold.label = FOLD_NODE
        fold.parent, fold.location = frame, (group.location.x - 250, group.location.y + 200)
        fold.inputs[1].default_value = float(target.default_value)
        tree.links.new(particles.outputs[ALPHA], fold.inputs[0])
        tree.links.new(fold.outputs[0], target)
        for name, value in ((ALPHA, 1.0), ("ParticleColor", (1.0, 1.0, 1.0, 1.0))):
            socket = group.inputs.get(name)
            if socket is not None:
                reroute.unlink(tree, socket)
                socket.default_value = value
    if "UV1" in group.inputs and not group.inputs["UV1"].is_linked:
        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = "UV1"
        uv.name = uv.label = UV1_NODE
        uv.location = (group.location.x - 450, group.location.y - 400)
        tree.links.new(uv.outputs["UV"], group.inputs["UV1"])
