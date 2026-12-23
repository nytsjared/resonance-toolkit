"""`M_Distortion_MP` mesh particles: a distortion-only object (Daniya's `R1Hold_Dg01` blade, `MI_Normal_790001_MP`).

One permutation is rebuilt: `UseMaskTex` + `UseNormal`. The template `WW_Distortion_MP` (compendium) carries
its inputs on three group nodes -- `NG_DistortionMP_UV` (UVs, rotations, clamp, screen UV,
`Dyn Mask Offset`, time), `NG_DistortionMP` (strength, mask, `ParticleColor`, intensity) and
`NG_DistortionOffset` (`HalfFOV`, `ViewSizeX`) -- filled by name, across all three. The map row's rules:

* `distortion_only_object` -- no colour copy: the placed object lives in the scene's `Distortion`
  collection only, shadow off. It keeps the
  name of the collection it was placed for (`HOME`), so a re-run or Remove Clip Effects
  removes it with that collection's objects.
* `permutation_masktex_normal` -- statics `UseMaskTex` and `UseNormal` on and no other static on:
  placed; otherwise the renderer is drawn with the placeholder and `permutation_not_decoded` is reported (with
  `noise_undecoded` / `flowmap_undecoded` where those are on). Never the nearest permutation.
* `mesh_dynamics_distortion_mp` -- `ParticleColor` / `A` = the Niagara colour (on `NG_DistortionMP`),
  `Dyn Mask Offset` = DP0.y (on `NG_DistortionMP_UV`), 0 when DP0 is unbound; nothing else read.
  The vertex factory's colour scale ((1, 1, 1, 1) in the game) is in no export: taken as 1,
  `vf_colour_scale_unsourced`.
* `refraction_depth_bias_global` -- `RefractionDepthBias` != 0 reported: the depth fade is not built.

`NG_ES_ParticleInputs` is not linked: the template has no such node and placed meshes carry no
per-vertex particle attributes (only `M_SimpleEffect_R` ribbons do).
"""

import bpy

from ...shading import distortion, textures, values
from ...core import json_read
from .. import model_effects, row_engine

MASTER = "M_Distortion_MP"
RULE_OBJECT = "distortion_only_object"
RULE_PERMUTATION = "permutation_masktex_normal"
RULE_DYNAMICS = "mesh_dynamics_distortion_mp"
RULE_DEPTH_BIAS = "refraction_depth_bias_global"
PERMUTATION = ("UseMaskTex", "UseNormal")
UNDECODED = {"UseNoise": "noise_undecoded", "UseFlowMap": "flowmap_undecoded"}
FX, UVS, OFFSET = "NG_DistortionMP", "NG_DistortionMP_UV", "NG_DistortionOffset"
GROUPS = (UVS, FX, OFFSET)
UV_SWITCHES = {"Normal_UVSwitch": "Normal_UVSwitch G", "Mask_UVSwitch": "Mask_UVSwitch G"}
IMAGES = {"Image Normal": "Normal", "Image Mask": "Mask"}
# The colour spaces the game's shader reads the images in; the colour-table lookup is checked against them.
EXPECTED_SPACE = {"Image Normal": textures.NON_COLOR, "Image Mask": textures.SRGB}
PARTICLE = {"ParticleColor": FX, "ParticleColor A": FX, "Dyn Mask Offset": UVS}
UNBOUND_DP0 = {"Dyn Mask Offset": 0.0}
HOME = "ww_home"                    # the collection the object was placed for
TAG = "ww_distortion_only"
DEPTH_BIAS = "RefractionDepthBias"


def handles(master):
    return row_engine.has_rule(master, RULE_OBJECT)


def nodes_of(material):
    return {name: values.group_node(material, name) for name in GROUPS}


# ------------------------------------------------------------------------- the rebuilt permutation

def refusal(info):
    """None when the MI is the rebuilt permutation, else [(code, message)]."""
    if info is None or not row_engine.has_rule(info.master, RULE_PERMUTATION):
        return None
    switches = dict(getattr(info.json, "switches", {}) or {})
    on = sorted(k for k, v in switches.items() if v)
    if all(switches.get(k) is True for k in PERMUTATION) and set(on) == set(PERMUTATION):
        return None
    found = [("permutation_not_decoded", "%s: statics on %s -- only %s is rebuilt, drawn with the placeholder"
              % (info.name, ", ".join(on) or "none", " + ".join(PERMUTATION)))]
    for switch, code in UNDECODED.items():
        if switches.get(switch):
            found.append((code, "%s: %s on, its wiring is not supported" % (info.name, switch)))
    return found


def refuse(ctx, plan, mis):
    """The permutation check on a planned renderer: drawn with the placeholder when any of its MIs is refused."""
    reasons = []
    for mi in mis:
        for code, message in refusal(ctx.placer.materials.get(mi)) or ():
            row_engine.code(ctx, "warn", code, message)
            reasons.append(code)
    if reasons and plan is not None:
        from .. import placeholder
        placeholder.mark(plan, "%s (%s)" % (", ".join(sorted(set(reasons))), MASTER))
    return bool(reasons)


# ------------------------------------------------------------------------- the fill

def fill(ctx, material, info, obj):
    """The copy's three groups from the chain, by name; its two images. Returns (written,
    kept)."""
    from . import m_distortion, refraction_mp
    from .. import effect_materials, effect_sources
    if m_distortion.handles(info.master):
        return m_distortion.fill(ctx, material, info, obj)             # legacy M_Distortion has its own map
    found = nodes_of(material)
    where = "%s/%s" % (material.name, FX)
    missing = [name for name, node in found.items() if node is None]
    if missing:
        ctx.report.warn(effect_sources.CATEGORY, "%s has no %s node, so it keeps the template's values"
                                         % (material.name, ", ".join(missing)))
        return 0, 0
    view = effect_materials.merged(info.json)
    for node in found.values():
        row_engine.reset_inputs(node, info.master)
    uvs = found[UVS]
    handled = set()
    for key, socket_name in UV_SWITCHES.items():
        value = view.colors.get(key)
        if value is None or socket_name not in uvs.inputs:
            continue
        hot = effect_materials.one_hot(value)
        handled.add(socket_name)
        if hot is None:
            ctx.report.warn(effect_sources.CATEGORY, "%s: %s %s is not one-hot, so %s keeps the template's"
                                             % (where, key, tuple(round(v, 4) for v in value),
                                                socket_name))
            continue
        values.set_socket(uvs.inputs[socket_name], hot[0])
        if hot[1]:
            # The game draws these with one UV set (NumTexCoords 1): the template feeds both UV inputs from UV0.
            row_engine.code(ctx, "warn", "uv_switch_second_set", "%s: %s reads TEXCOORD%d; the "
                            "template's UV1 is UV0" % (where, key, hot[1]))
    written, kept = 0, 0
    for name, node in found.items():
        done, missed = values.write_matches(node, view, handled, report=ctx.report,
                                            where="%s/%s" % (material.name, name))
        for socket_name in done:
            socket = node.inputs[socket_name]
            if socket.type == "RGBA":
                socket.default_value = tuple(socket.default_value)[:3] + (1.0,)
        written += len(done)
        kept += len(missed)
    fov, width = refraction_mp.camera_values(ctx)
    offset = found[OFFSET]
    for socket_name, value in (("HalfFOV", fov), ("ViewSizeX", width)):
        if value is not None and socket_name in offset.inputs:
            offset.inputs[socket_name].default_value = value
    ctx.report.note("effect: %s: HalfFOV %s, ViewSizeX %s from the scene camera at import; they "
                    "do not follow it" % (material.name, None if fov is None else round(fov, 4),
                                          width))
    if float(view.scalars.get(DEPTH_BIAS) or 0.0) and row_engine.has_rule(info.master,
                                                                         RULE_DEPTH_BIAS):
        row_engine.code(ctx, "warn", "refraction_depth_bias_global", "%s: %s %s: the depth fade is "
                        "not built" % (where, DEPTH_BIAS,
                                                       view.scalars.get(DEPTH_BIAS)))
    material.use_backface_culling = not json_read.base_property(info.json, "TwoSided")
    images(ctx, material, info, view)
    return written, kept


def images(ctx, material, info, view):
    from .. import effect_sources
    root = effect_sources.root_of(ctx)
    for node_name, key in IMAGES.items():
        node = model_effects.image_node_named(material, node_name)
        written = view.textures.get(key)
        if node is None or not written:
            continue
        path = info.json.resolved.get(key) or json_read.resolve_texture(written, root)
        image = model_effects.image_for(ctx, material, written, path)
        if image is None:
            ctx.report.warn("texture", "%s: no file for %s (%s), so %s keeps the template's"
                                       % (material.name, key, effect_sources.leaf(effect_sources.norm(written)),
                                          node_name))
            continue
        if path is not None:
            textures.set_colorspace(image, textures.colorspace_for(path, ctx.report))
            textures.set_alpha_mode(image, textures.ALPHA_MODE)
            if image.colorspace_settings.name != EXPECTED_SPACE[node_name]:
                row_engine.code(ctx, "warn", "colour_space_differs", "%s: %s is %s by the colour "
                                "table, the game reads it as %s" % (
                                    material.name, image.name, image.colorspace_settings.name,
                                    EXPECTED_SPACE[node_name]))
        node.image = image


# ------------------------------------------------------------------------- particle values

def write_particles(ctx, material, particle):
    """The particle values this permutation reads, on their own groups. Returns the socket names written."""
    found = nodes_of(material)
    written = []
    for socket_name, value in sorted((particle or {}).items()):
        node = found.get(PARTICLE.get(socket_name))
        socket = node.inputs.get(socket_name) if node is not None else None
        if socket is None or socket.is_linked:
            continue                        # not read by this permutation
        values.set_socket(socket, value)
        written.append(socket_name)
    colour_scale_note(ctx)
    return written


def colour_scale_note(ctx):
    if getattr(ctx, "_vf_colour_scale_noted", False):
        return
    ctx._vf_colour_scale_noted = True
    row_engine.code(ctx, "note", "vf_colour_scale_unsourced", "%s: ParticleColor is the Niagara "
                    "colour x the vertex factory's colour scale, which no export carries; taken "
                    "as 1 (the game renders with (1, 1, 1, 1))" % MASTER)


def unbound_inputs(ctx, material, master, unbound):
    """`Dyn Mask Offset` 0 when DP0 is unbound."""
    if not row_engine.has_rule(master, RULE_DYNAMICS) or "dynamic0" not in (unbound or ()):
        return []
    node = nodes_of(material)[UVS]
    done = []
    for socket_name, value in UNBOUND_DP0.items():
        socket = node.inputs.get(socket_name) if node is not None else None
        if socket is not None and not socket.is_linked:
            values.set_socket(socket, value)
            done.append(socket_name)
    return done


def key(material, series, keyed):
    """The keyed particle inputs on this template: each keyed input on the group that has it."""
    from .. import effect_keys
    found = nodes_of(material)
    done = []
    for group in GROUPS:
        part = {k: v for k, v in (series or {}).items() if PARTICLE.get(k[0]) == group}
        if part and found[group] is not None:
            done += effect_keys.key_sockets(material, found[group], part, keyed)
    return done


# ------------------------------------------------------------------------- the distortion-only object

def relocate(ctx, obj, target):
    """The object into the scene's `Distortion` collection only, when every material it draws
    is a distortion-only copy."""
    if obj.type != "MESH" or not obj.material_slots or not all(
            s.material is not None and handles(s.material.get("ww_master"))
            for s in obj.material_slots):
        return False
    home = distortion.scene_collection(ctx.scene)
    if home is None:
        ctx.report.warn("effect", "the scene has no %s collection, so %s stays in %s, drawn by "
                                  "every layer" % (distortion.COLLECTION, obj.name, target.name))
        return False
    for collection in list(obj.users_collection):
        collection.objects.unlink(obj)
    home.objects.link(obj)
    obj.visible_shadow = False
    obj[HOME] = target.name
    obj[TAG] = True
    ctx.report.note("effect: %s -> %s only (%s, distortion only)" % (
        obj.name, home.name, ", ".join(sorted({s.material.get("ww_master") or MASTER for s in obj.material_slots}))))
    return True


def placed_for(collection):
    """The objects placed for `collection` that live elsewhere: the distortion-only ones (in `Distortion`) and the
    depth-test-off ones (in `WW_AlwaysFront`)."""
    return [o for o in bpy.data.objects if o.get(HOME) == collection.name]


def present(scene):
    return any(o.get(TAG) for o in scene.objects)

